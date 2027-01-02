"""Speaking to xHarness and having answers read aloud, over OpenAI-compatible audio endpoints.

An administrator gives two services on the web page, either or both: one that turns speech into
text and one that turns text into speech. Recordings go to that service and nowhere else, and are
not kept here. Keys are sealed with AES-256-GCM before they are stored.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from . import channels
from .llm import hosting_of, peer_context
from .modelstore import ModelError, check_ca_pem
from .providers import origin_of
from .redact import scrub
from .session import harness_home

STORE_FILE = "speech.json"
AAD = b"xharness-speech"
PARTS = ("listen", "speak")
MAX_AUDIO = 12 * 2**20
MAX_ANSWER = 30 * 2**20
MAX_CHARACTERS = 1200
TIMEOUT_SECONDS = 120
#: The services share a GPU with the models; a queue here is kinder than a pile-up there.
SLOTS = threading.BoundedSemaphore(3)
_lock = threading.RLock()


class SpeechError(ValueError):
    """A problem in words the page can show as is."""


class SpeechStore:
    def __init__(self, denied: Callable[[], list[str]], path: str | None = None) -> None:
        #: The model page's countries of origin that may not be used; asked each time, they can change.
        self.denied = denied
        self.path = path or os.path.join(harness_home(), STORE_FILE)

    def _load(self) -> dict[str, Any]:
        try:
            with open(self.path, encoding="utf-8") as handle:
                return dict(json.load(handle))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:
            raise SpeechError("語音的設定檔讀不出來，請檢查檔案或從備份還原。") from error

    def _save(self, data: dict[str, Any]) -> None:
        channels._write_private(self.path, json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))

    def offered(self) -> dict[str, bool]:
        data = self._load()
        return {part: part in data for part in PARTS}

    def public(self) -> dict[str, Any]:
        data = self._load()
        return {part: {**{k: v for k, v in data[part].items() if k not in ("key", "ca")}, "has_key": bool(data[part].get("key")),
                       "has_ca": bool(data[part].get("ca")), "outside": hosting_of(data[part]["url"]) != "self-hosted"} if part in data else None
                for part in PARTS}

    def save(self, part: str, form: dict[str, Any]) -> None:
        if part not in PARTS:
            raise SpeechError("沒有這種語音服務。")
        url, model = str(form.get("url") or "").strip().rstrip("/"), str(form.get("model") or "").strip()[:200]
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.query or parts.fragment:
            raise SpeechError("網址要以http:// 或https:// 開頭，通常以/v1結尾，例如http://192.168.1.10:8978/v1。")
        if parts.scheme == "http" and hosting_of(url) != "self-hosted":
            raise SpeechError("外部的服務一定要用https://，否則聲音和金鑰會被聽到、看到。")
        if not model:
            raise SpeechError("請填模型名稱。")
        if origin_of(None, model) in self.denied():
            raise SpeechError("這個模型的來源國在不允許的清單裡，不能使用。")
        try:
            ca = check_ca_pem(form.get("ca"))
        except ModelError as error:
            raise SpeechError(str(error)) from error
        key = str(form.get("key") or "").strip()
        if len(key) > 4096 or any(ord(ch) < 33 or ord(ch) > 126 for ch in key):
            raise SpeechError("金鑰格式不正確。")
        if key and not channels.crypto_available():
            raise SpeechError("這台伺服器少裝了cryptography套件，不能安全保存金鑰；請安裝xharness[secure]。")
        row = {"url": url, "model": model, "option": str(form.get("option") or "").strip()[:80]}
        with _lock:
            data = self._load()
            was = data.get(part) or {}
            # A saved key belongs to the address it was given for.
            same = was.get("url") == url
            sealed = channels.encrypt(key, aad=AAD) if key else was.get("key") if same and not form.get("drop_key") else ""
            ca = ca or (was.get("ca", "") if same and not form.get("drop_ca") else "")
            data[part] = {**row, **({"key": sealed} if sealed else {}), **({"ca": ca} if ca else {})}
            self._save(data)

    def remove(self, part: str) -> None:
        with _lock:
            data = self._load()
            data.pop(part, None)
            self._save(data)

    def _send(self, part: str, path: str, body: bytes, kind: str) -> tuple[bytes, str]:
        row = self._load().get(part)
        if not row:
            raise SpeechError("管理者還沒有接上這項語音服務。")
        headers = {"Content-Type": kind, "User-Agent": "xharness"}
        if row.get("key"):
            try:
                headers["Authorization"] = "Bearer " + channels.decrypt(row["key"], aad=AAD)
            except channels.ChannelError as error:
                raise SpeechError("保存的金鑰解不開，請管理者重新輸入。") from error
        request = urllib.request.Request(row["url"] + path, data=body, headers=headers, method="POST")
        if not SLOTS.acquire(timeout=20):
            raise SpeechError("語音服務正在忙，請稍後再試。")
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS, context=peer_context(ca_pem=row.get("ca"))) as answer:  # nosec B310
                return answer.read(MAX_ANSWER), (answer.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        except urllib.error.HTTPError as error:
            detail = scrub(error.read(2000).decode("utf-8", "replace"))[:200]
            raise SpeechError(f"語音服務回應HTTP {error.code}：{detail}") from error
        except (urllib.error.URLError, OSError) as error:
            raise SpeechError(f"連不上語音服務：{scrub(str(getattr(error, 'reason', error)))[:200]}") from error
        finally:
            SLOTS.release()

    def listen(self, audio: bytes) -> str:
        """The words in one WAV recording."""
        if len(audio) > MAX_AUDIO:
            raise SpeechError("錄音太長，請分段說。")
        if audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
            raise SpeechError("沒有收到聲音，請再錄一次。")
        row = self._load().get("listen") or {}
        edge = secrets.token_hex(16)
        fields = {"model": row.get("model", ""), "response_format": "json", **({"language": row["option"]} if row.get("option") else {})}
        body = b"".join(f'--{edge}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items())
        body += f'--{edge}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode()
        raw, _ = self._send("listen", "/audio/transcriptions", body + audio + f"\r\n--{edge}--\r\n".encode(), f"multipart/form-data; boundary={edge}")
        try:
            return str(json.loads(raw)["text"]).strip()
        except (ValueError, KeyError, TypeError) as error:
            raise SpeechError("語音服務回的內容看不懂，請確認網址與模型。") from error

    def speak(self, text: str) -> tuple[bytes, str]:
        """(audio, its type) for a passage short enough to come back quickly."""
        text = text.strip()
        if not text or len(text) > MAX_CHARACTERS:
            raise SpeechError("沒有可以朗讀的文字，或一次太長。")
        row = self._load().get("speak") or {}
        body = {"model": row.get("model", ""), "input": text, "response_format": "mp3", **({"voice": row["option"]} if row.get("option") else {})}
        audio, kind = self._send("speak", "/audio/speech", json.dumps(body).encode(), "application/json")
        if not audio or not kind.startswith("audio/"):
            raise SpeechError("語音服務沒有回傳聲音，請確認網址、模型與聲音名稱。")
        return audio, kind
