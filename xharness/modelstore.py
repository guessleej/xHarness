"""Models an administrator adds on the web page.

They live in providers.json under the harness home (0600), next to the [providers] of
xharness.toml but never mixed with them: the file is written by the page, the toml by the
operator. A key is sealed with AES-256-GCM before it touches the disk and stays sealed in
memory; only the adapter opens it, at the moment it sends a request.

Two policies decide which stored models are usable:
- cloud models (an endpoint outside this network) are off until an administrator turns them on;
- models from a denied country of origin ("cn" by default) are never offered.
[models] in xharness.toml may pin either policy, and then the page cannot change it.
"""

from __future__ import annotations

import json
import os
import re
import ssl
import threading
import time
import urllib.parse
from typing import Any, Iterable

from . import channels
from .llm import endpoint_host, hosting_of
from .providers import CN_MODEL, ORIGINS, PRESETS, apply_preset, origin_of
from .session import harness_home

STORE_FILE = "providers.json"
AAD = b"xharness-provider"
SEALED = channels.PREFIX
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
#: The previous key can be put back for a day: long enough to notice a wrong paste, short
#: enough that a leaked old key does not linger.
KEY_GRACE_SECONDS = 24 * 3600
MAX_KEY = 4096
MAX_TEXT = 200
DEFAULT_DENY = ("cn",)


class ModelError(ValueError):
    """A problem the administrator can fix, in words the page can show as is."""


def store_path() -> str:
    return os.environ.get("XHARNESS_MODELS_FILE") or os.path.join(harness_home(), STORE_FILE)


def check_ca_pem(value: Any) -> str:
    """The server's own CA, for an endpoint on a private CA: verification stays on and trusts it as well."""
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) > 64 * 1024 or "-----BEGIN CERTIFICATE-----" not in text:
        raise ModelError("CA憑證請貼PEM格式（-----BEGIN CERTIFICATE-----開頭），不超過64 KB。")
    try:
        ssl.create_default_context().load_verify_locations(cadata=text)
    except (ssl.SSLError, ValueError) as error:
        raise ModelError(f"CA憑證讀不出來：{error}") from error
    return text + "\n"


def unseal(value: str) -> str:
    try:
        return channels.decrypt(value, aad=AAD)
    except channels.ChannelError as error:
        raise ModelError("模型金鑰解不開：加密金鑰檔換過或被改過。請管理者到「模型」頁重新輸入這個模型的金鑰。") from error


def where_of(base_url: Any) -> str:
    """local: this machine; private: this network; public: someone else's servers."""
    host = endpoint_host(base_url)
    if host in ("localhost", "127.0.0.1", "::1"):
        return "local"
    return "private" if hosting_of(base_url) == "self-hosted" else "public"


def clean_url(value: Any) -> str:
    url = str(value or "").strip().rstrip("/")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ModelError("網址要以http:// 或https:// 開頭，例如https://api.anthropic.com/v1。")
    if parts.username or parts.password:
        raise ModelError("網址裡不能放帳號密碼；金鑰請填在「金鑰」欄位。")
    if parts.query or parts.fragment:
        raise ModelError("網址不能帶 ? 之後的參數：金鑰放在網址會被記錄檔留下，請填在「金鑰」欄位。")
    if "YOUR-" in url:
        raise ModelError("網址還是範例值，請換成你自己的服務網址。")
    return url


def _clean_key(value: Any) -> str:
    key = str(value or "").strip()
    if len(key) > MAX_KEY:
        raise ModelError("金鑰太長，請確認貼上的內容。")
    if any(ord(ch) < 33 or ord(ch) == 127 for ch in key):
        raise ModelError("金鑰裡有空白或換行，請只貼金鑰本身。")
    if key.startswith(SEALED):
        raise ModelError("這是加密後的內容，請貼原始金鑰。")
    return key


def _number(value: Any, label: str, *, integer: bool = False, low: float = 0, high: float = 1e9) -> Any:
    if value in (None, ""):
        return None
    try:
        number = int(value) if integer else float(value)
    except (TypeError, ValueError):
        raise ModelError(f"{label}要填數字。") from None
    if not low <= number <= high:
        raise ModelError(f"{label}超出範圍。")
    return number


def _last4(key: str) -> str:
    return key[-4:] if len(key) >= 12 else ""


class ModelStore:
    def __init__(self, policy: dict[str, Any] | None = None, reserved: Iterable[str] = (),
                 path: str | None = None) -> None:
        #: [models] in xharness.toml: cloud_enabled / deny_origins set there cannot be changed here.
        self.policy = dict(policy or {})
        #: Names taken by xharness.toml.
        self.reserved = set(reserved)
        self.path = path or store_path()
        self.lock = threading.Lock()

    # ----- file ---------------------------------------------------------------------

    def _load(self) -> dict[str, Any]:
        try:
            with open(self.path, encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError:
            data = {}
        except (OSError, json.JSONDecodeError) as error:
            raise ModelError(f"模型設定檔{self.path}讀不出來，請檢查檔案或從備份還原。") from error
        data.setdefault("settings", {})
        data.setdefault("providers", {})
        return data

    def _save(self, data: dict[str, Any]) -> None:
        channels._write_private(self.path, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))

    # ----- policy -------------------------------------------------------------------

    def settings(self) -> dict[str, Any]:
        stored = self._load()["settings"]
        cloud_locked = "cloud_enabled" in self.policy
        deny_locked = "deny_origins" in self.policy
        cloud = self.policy["cloud_enabled"] if cloud_locked else stored.get("cloud_enabled", False)
        deny = self.policy["deny_origins"] if deny_locked else stored.get("deny_origins", list(DEFAULT_DENY))
        return {"cloud_enabled": bool(cloud), "deny_origins": [str(code) for code in deny],
                "cloud_locked": cloud_locked, "deny_locked": deny_locked}

    def set_settings(self, cloud_enabled: bool | None = None, deny_origins: list[str] | None = None) -> dict[str, Any]:
        if cloud_enabled is not None and "cloud_enabled" in self.policy:
            raise ModelError("雲端模型開關由設定檔[models] cloud_enabled決定，網頁上不能改。")
        if deny_origins is not None:
            if "deny_origins" in self.policy:
                raise ModelError("來源國限制由設定檔[models] deny_origins決定，網頁上不能改。")
            unknown = [code for code in deny_origins if code not in ORIGINS]
            if unknown:
                raise ModelError(f"不認得的來源國代碼：{'、'.join(unknown)}")
        with self.lock:
            data = self._load()
            if cloud_enabled is not None:
                data["settings"]["cloud_enabled"] = bool(cloud_enabled)
            if deny_origins is not None:
                data["settings"]["deny_origins"] = sorted(set(deny_origins))
            self._save(data)
        return self.settings()

    def auxiliary(self) -> dict[str, str]:
        """Side job -> model name, as chosen on the page (see auxiliary.py)."""
        return dict(self._load()["settings"].get("auxiliary") or {})

    def set_auxiliary(self, slot: str, name: str) -> dict[str, str]:
        with self.lock:
            data = self._load()
            chosen = data["settings"].setdefault("auxiliary", {})
            if name:
                chosen[slot] = name
            else:
                chosen.pop(slot, None)
            self._save(data)
        return self.auxiliary()

    def blocked(self, row: dict[str, Any], settings: dict[str, Any] | None = None) -> str:
        """Why a stored model cannot be used right now, or "" when it can."""
        settings = settings or self.settings()
        if not row.get("enabled", True):
            return "已停用"
        if row.get("origin") in settings["deny_origins"]:
            return f"來源國（{ORIGINS.get(row['origin'], row['origin'])}）不在允許範圍"
        if where_of(row.get("base_url")) == "public" and not settings["cloud_enabled"]:
            return "雲端模型尚未開放"
        return ""

    # ----- reading ------------------------------------------------------------------

    def names(self) -> list[str]:
        return list(self._load()["providers"])

    def public(self, name: str, row: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
        """What the page may see: never the key, only its last four characters."""
        now = time.time()
        restorable = bool(row.get("key_prev")) and now - float(row.get("key_changed_at") or 0) < KEY_GRACE_SECONDS
        return {
            "name": name,
            "label": row.get("label") or name,
            "preset": row.get("preset") or "",
            "base_url": row.get("base_url") or "",
            "endpoint": endpoint_host(row.get("base_url")),
            "model": row.get("model") or "",
            "api": row.get("api") or "openai",
            "where": where_of(row.get("base_url")),
            "origin": row.get("origin") or "",
            "origin_label": ORIGINS.get(row.get("origin") or "", "未設定"),
            "context_tokens": row.get("context_tokens"),
            "parallel": row.get("parallel"),
            "thinking_budget": row.get("thinking_budget"),
            "vision": bool(row.get("vision")),
            "ca_pem": row.get("ca_pem") or "",
            "price_in": row.get("price_in"),
            "price_out": row.get("price_out"),
            "enabled": bool(row.get("enabled", True)),
            "blocked": self.blocked(row, settings),
            "key_set": bool(row.get("key")),
            "key_last4": row.get("key_last4") or "",
            "key_restorable_until": float(row.get("key_changed_at") or 0) + KEY_GRACE_SECONDS if restorable else None,
            "last_test": row.get("last_test"),
            "created": row.get("created"),
            "updated": row.get("updated"),
            "created_by": row.get("created_by") or "",
        }

    def list(self) -> list[dict[str, Any]]:
        data = self._load()
        settings = self.settings()
        return [self.public(name, row, settings) for name, row in data["providers"].items()]

    def entry(self, name: str) -> dict[str, Any]:
        """Adapter keywords for one stored model, key still sealed (resolve_key opens it)."""
        row = self._load()["providers"].get(name)
        if row is None:
            raise ModelError(f"沒有這個模型：{name}")
        return self._entry(row)

    @staticmethod
    def _entry(row: dict[str, Any]) -> dict[str, Any]:
        entry = {key: row[key] for key in ("base_url", "model", "api", "context_tokens", "parallel", "thinking_budget", "vision",
                                        "ca_pem") if row.get(key) not in (None, "")}
        if row.get("key"):
            entry["api_key"] = row["key"]
        return apply_preset(entry)

    def active(self, settings: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
        """Usable stored models as provider entries, for config.providers; settings tries a policy before saving it."""
        data = self._load()
        settings = settings or self.settings()
        return {name: self._entry(row) for name, row in data["providers"].items()
                if name not in self.reserved and not self.blocked(row, settings)}

    # ----- writing ------------------------------------------------------------------

    def save(self, name: str, fields: dict[str, Any], who: str, *, create: bool, key: str | None = None) -> dict[str, Any]:
        """Add (create) or change one model. key=None keeps the stored key; "" removes it."""
        name = str(name or "").strip().lower()
        if not NAME.match(name):
            raise ModelError("代號只能用小寫英文、數字、- 與_，最多40字，例如claude-opus。")
        if name in self.reserved:
            raise ModelError(f"代號{name}已經用在設定檔xharness.toml，請換一個。")
        preset = str(fields.get("preset") or "")
        if preset and preset not in PRESETS:
            raise ModelError(f"不認得的服務類型：{preset}")
        base = PRESETS.get(preset, {})
        model = str(fields.get("model") or "").strip()
        if not model or len(model) > MAX_TEXT or any(ord(ch) < 32 for ch in model):
            raise ModelError("請填模型名稱（服務端認得的名稱，Azure OpenAI填部署名稱）。")
        api = str(fields.get("api") or base.get("api") or "openai")
        if api not in ("openai", "anthropic"):
            raise ModelError("介面只能是openai或anthropic。")
        row = {
            "label": str(fields.get("label") or "").strip()[:MAX_TEXT],
            "preset": preset,
            "base_url": clean_url(fields.get("base_url") or base.get("base_url")),
            "model": model,
            "api": api,
            "context_tokens": _number(fields.get("context_tokens"), "上下文長度", integer=True, low=1024, high=10_000_000),
            "parallel": _number(fields.get("parallel"), "同時處理幾個請求", integer=True, low=1, high=256),
            "thinking_budget": _number(fields.get("thinking_budget"), "思考上限", integer=True, low=256, high=1_000_000),
            "vision": bool(fields.get("vision")),
            "price_in": _number(fields.get("price_in"), "輸入價格", high=1e6),
            "price_out": _number(fields.get("price_out"), "輸出價格", high=1e6),
            "ca_pem": check_ca_pem(fields.get("ca_pem")),
        }
        detected = origin_of(preset, model)
        chosen = str(fields.get("origin") or "")
        if chosen and chosen not in ORIGINS:
            raise ModelError(f"不認得的來源國代碼：{chosen}")
        # A Chinese model name is never relabelled: that is the one mistake the policy exists to stop.
        row["origin"] = "cn" if CN_MODEL.search(model) else (chosen or detected)
        if not row["origin"]:
            raise ModelError("認不出這個模型是哪一國做的，請在「來源國」選一個。")
        settings = self.settings()
        if row["origin"] in settings["deny_origins"]:
            raise ModelError(f"{ORIGINS[row['origin']]}來源的模型不在允許範圍，不能加入。")
        plain = _clean_key(key) if key else ""
        sealed = channels.encrypt(plain, aad=AAD) if plain else None
        now = time.time()
        with self.lock:
            data = self._load()
            stored = data["providers"]
            if create and name in stored:
                raise ModelError(f"代號{name}已經有了，請換一個或改用「編輯」。")
            if not create and name not in stored:
                raise ModelError(f"沒有這個模型：{name}")
            old = stored.get(name, {})
            merged = {**old, **row, "updated": now}
            if create:
                merged.update({"created": now, "created_by": who, "enabled": True})
            if key is not None:
                self._replace_key(merged, sealed, plain, now)
            if old and (old.get("base_url"), old.get("model"), old.get("api")) != (row["base_url"], row["model"], row["api"]):
                merged.pop("last_test", None)   # a test of the old endpoint says nothing about the new one
            stored[name] = merged
            self._save(data)
        return self.public(name, merged, settings)

    @staticmethod
    def _replace_key(row: dict[str, Any], sealed: str | None, plain: str, now: float) -> None:
        if row.get("key"):
            row["key_prev"], row["key_prev_last4"] = row["key"], row.get("key_last4", "")
            row["key_changed_at"] = now
        row["key"] = sealed or ""
        row["key_last4"] = _last4(plain)
        row.pop("last_test", None)

    def set_key(self, name: str, key: str) -> dict[str, Any]:
        plain = _clean_key(key)
        sealed = channels.encrypt(plain, aad=AAD) if plain else None
        return self._update(name, lambda row, now: self._replace_key(row, sealed, plain, now))

    def restore_key(self, name: str) -> dict[str, Any]:
        def swap(row: dict[str, Any], now: float) -> None:
            if not row.get("key_prev") or now - float(row.get("key_changed_at") or 0) >= KEY_GRACE_SECONDS:
                raise ModelError("沒有可以還原的舊金鑰（換金鑰後24小時內才能還原）。")
            row["key"], row["key_last4"] = row.pop("key_prev"), row.pop("key_prev_last4", "")
            row.pop("key_changed_at", None)
            row.pop("last_test", None)
        return self._update(name, swap)

    def set_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        return self._update(name, lambda row, now: row.__setitem__("enabled", bool(enabled)))

    def record_test(self, name: str, ok: bool, ms: int, note: str) -> dict[str, Any]:
        result = {"ok": bool(ok), "ms": int(ms), "at": time.time(), "note": str(note)[:300]}
        return self._update(name, lambda row, now: row.__setitem__("last_test", result), touch=False)

    def delete(self, name: str) -> None:
        with self.lock:
            data = self._load()
            if data["providers"].pop(name, None) is None:
                raise ModelError(f"沒有這個模型：{name}")
            self._save(data)

    def _update(self, name: str, change: Any, *, touch: bool = True) -> dict[str, Any]:
        with self.lock:
            data = self._load()
            row = data["providers"].get(name)
            if row is None:
                raise ModelError(f"沒有這個模型：{name}")
            now = time.time()
            change(row, now)
            if touch:
                row["updated"] = now
            self._save(data)
        return self.public(name, row, self.settings())
