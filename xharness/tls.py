"""HTTPS for the web UI: certificate import, checks, CSR, hot swap, rollback, expiry.

The node speaks TLS itself (no proxy in front), so a fresh install answers on
https:// with a temporary self-signed certificate, and an administrator replaces
it on the web page: upload (PFX/P12, PEM, DER, P7B, any order) -> checks in plain
words -> apply without a restart -> automatic rollback if the new one is not the
one being served.

Needs `cryptography` (the `secure` extra, always in the container image). Private
keys, PFX passwords and CSR keys never reach a log or an API response; the CSR key
is sealed with the same AES-256-GCM key as the notification channels.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import threading
import time
from http.server import ThreadingHTTPServer
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import pkcs7, pkcs12
from cryptography.x509.oid import ExtensionOID, NameOID

from . import channels
from .config import harness_home

TPE = dt.timezone(dt.timedelta(hours=8))
WARN_DAYS = (30, 14, 7, 1)
TOKEN_TTL = 600
MAX_FILE = 1024 * 1024
HISTORY_KEEP = 10
CSR_AAD = b"xharness-tls-csr"
#: Always in the temporary certificate for the container healthcheck and local tools,
#: never required of an imported one.
LOCAL_ONLY = frozenset({"localhost", "127.0.0.1"})
HOSTS_ENV = "XHARNESS_TLS_HOSTS"
MAX_HOSTS = 20
HOST_RE = re.compile(r"^(\*\.)?[A-Za-z0-9]([A-Za-z0-9-]{0,62}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,62}[A-Za-z0-9])?)*$")


class TLSError(ValueError):
    """A problem the administrator can fix, worded for the page."""


# ----- time and names ----------------------------------------------------------------

def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def taipei(when: dt.datetime) -> str:
    return when.astimezone(TPE).strftime("%Y/%m/%d %H:%M")


def fingerprint256(cert: x509.Certificate) -> str:
    return cert.fingerprint(hashes.SHA256()).hex(":").upper()


def _attr(name: x509.Name, oid: x509.ObjectIdentifier) -> str:
    values = name.get_attributes_for_oid(oid)
    return str(values[0].value) if values else ""


def sans(cert: x509.Certificate) -> tuple[list[str], list[str]]:
    try:
        ext = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
    except x509.ExtensionNotFound:
        return [], []
    return list(ext.get_values_for_type(x509.DNSName)), [str(ip) for ip in ext.get_values_for_type(x509.IPAddress)]


def is_self_signed(cert: x509.Certificate) -> bool:
    return cert.issuer == cert.subject and _issued_by(cert, cert)


def _issued_by(child: x509.Certificate, parent: x509.Certificate) -> bool:
    try:
        child.verify_directly_issued_by(parent)
    except Exception:  # noqa: BLE001 - same subject name, different key: not the issuer
        return False
    return True


def _is_ca(cert: x509.Certificate) -> bool:
    try:
        return bool(cert.extensions.get_extension_for_oid(ExtensionOID.BASIC_CONSTRAINTS).value.ca)
    except x509.ExtensionNotFound:
        return False


def _spki(obj: Any) -> bytes:
    return obj.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def _key_desc(public_key: Any) -> tuple[str, int]:
    if isinstance(public_key, rsa.RSAPublicKey):
        return "RSA", public_key.key_size
    if isinstance(public_key, ec.EllipticCurvePublicKey):
        return "ECC", public_key.curve.key_size
    return type(public_key).__name__, 0


def summary(cert: x509.Certificate, now: dt.datetime | None = None) -> dict[str, Any]:
    now = now or _now()
    dns, ips = sans(cert)
    kind, size = _key_desc(cert.public_key())
    days = int((cert.not_valid_after_utc - now).total_seconds() // 86400)
    return {
        "subject": _attr(cert.subject, NameOID.COMMON_NAME) or cert.subject.rfc4514_string(),
        "issuer": _attr(cert.issuer, NameOID.ORGANIZATION_NAME) or _attr(cert.issuer, NameOID.COMMON_NAME)
                  or cert.issuer.rfc4514_string(),
        "dns": dns,
        "ips": ips,
        "validFromTaipei": taipei(cert.not_valid_before_utc),
        "validToTaipei": taipei(cert.not_valid_after_utc),
        "daysLeft": days,
        "fingerprint256": fingerprint256(cert),
        "key": f"{kind} {size}",
        "selfSigned": is_self_signed(cert),
    }


def clean_hosts(raw: Any) -> list[str]:
    """The addresses users type, validated: DNS names (one wildcard level) or IP literals."""
    items = raw if isinstance(raw, list) else re.split(r"[\s,，、]+", str(raw or ""))
    out: list[str] = []
    for item in items:
        host = str(item).strip().lower().rstrip(".")
        if not host or host in out:
            continue
        try:
            host = str(ipaddress.ip_address(host.strip("[]")))
        except ValueError:
            if len(host) > 253 or not HOST_RE.match(host):
                raise TLSError(f"「{host[:60]}」不是有效的主機名稱或IP位址。") from None
        out.append(host)
    if len(out) > MAX_HOSTS:
        raise TLSError(f"網址最多{MAX_HOSTS}個。")
    return out


def covers(dns: list[str], ips: list[str], host: str) -> bool:
    """A wildcard covers exactly one label: *.a.tw covers b.a.tw, not c.b.a.tw."""
    try:
        return str(ipaddress.ip_address(host)) in ips
    except ValueError:
        pass
    host = host.lower().rstrip(".")
    for name in dns:
        name = name.lower().rstrip(".")
        if name == host:
            return True
        if name.startswith("*.") and host.endswith(name[1:]) and host.count(".") == name.count("."):
            return True
    return False


# ----- reading what the administrator uploads -------------------------------------------

def _quiet(fn: Any, *args: Any) -> Any:
    try:
        return fn(*args)
    except Exception:  # noqa: BLE001 - a format probe: wrong format is the expected failure
        return None


def _pem_blocks(text: str) -> list[str]:
    return re.findall(r"-----BEGIN [^-]+-----.*?-----END [^-]+-----", text, re.DOTALL)


def classify(files: list[tuple[str, bytes]], password: str | None = None, key_password: str | None = None) -> tuple[list[Any], list[Any], dict[str, Any]]:
    """Split uploads, in any order, into certificates and private keys.

    PFX/P12 (Windows exports with RC2/3DES included), PEM bundles or single
    blocks, DER .cer/.crt/.key, and P7B in PEM or DER.
    """
    certs: list[Any] = []
    keys: list[Any] = []
    notes: dict[str, Any] = {"pfx_locked": False, "pfx_wrong": False,
                             "key_locked": False, "key_wrong": False, "unknown": []}
    pfx_pw = password.encode() if password else None
    key_pw = key_password.encode() if key_password else None
    for name, data in files:
        if len(data) > MAX_FILE:
            notes["unknown"].append(f"{name}超過1 MB，不像憑證檔，已略過")
            continue
        if b"-----BEGIN" in data:
            for block in _pem_blocks(data.decode("utf-8", "replace")):
                raw = block.encode()
                if "CERTIFICATE REQUEST" in block:
                    notes["unknown"].append(f"{name}是CSR（憑證申請檔），不是憑證；請上傳廠商簽回來的憑證")
                elif "PKCS7" in block:
                    certs.extend(_quiet(pkcs7.load_pem_pkcs7_certificates, raw) or [])
                elif "CERTIFICATE" in block:
                    cert = _quiet(x509.load_pem_x509_certificate, raw)
                    if cert is not None:
                        certs.append(cert)
                elif "PRIVATE KEY" in block:
                    encrypted = "ENCRYPTED" in block
                    if encrypted and key_pw is None:
                        notes["key_locked"] = True
                        continue
                    key = _quiet(serialization.load_pem_private_key, raw, key_pw if encrypted else None)
                    if key is not None:
                        keys.append(key)
                    elif encrypted:
                        notes["key_wrong"] = True
                    else:
                        notes["unknown"].append(f"{name}裡的私鑰讀不出來")
            continue
        cert = _quiet(x509.load_der_x509_certificate, data)
        if cert is not None:
            certs.append(cert)
            continue
        key = _quiet(serialization.load_der_private_key, data, None)
        if key is not None:
            keys.append(key)
            continue
        bundle = _quiet(pkcs7.load_der_pkcs7_certificates, data)
        if bundle:
            certs.extend(bundle)
            continue
        loaded = _quiet(pkcs12.load_key_and_certificates, data, pfx_pw)
        if loaded is None:
            if pfx_pw is None:
                notes["pfx_locked"] = True
            else:
                notes["pfx_wrong"] = True
            continue
        key, cert, extra = loaded
        if key is not None:
            keys.append(key)
        if cert is not None:
            certs.append(cert)
        certs.extend(extra or [])
    seen: set[str] = set()
    unique = []
    for cert in certs:
        fp = fingerprint256(cert)
        if fp not in seen:
            seen.add(fp)
            unique.append(cert)
    return unique, keys, notes


def build_chain(leaf: Any, pool: list[Any]) -> tuple[list[Any], list[Any]]:
    """Order leaf -> intermediates by following issuers; returns (chain, unrelated)."""
    chain, rest, cur = [leaf], [c for c in pool if c is not leaf], leaf
    while not is_self_signed(cur):
        issuer = None
        for cand in rest:
            if cand.subject == cur.issuer and _issued_by(cur, cand):
                issuer = cand
                break
        if issuer is None:
            break
        chain.append(issuer)
        rest.remove(issuer)
        cur = issuer
    return chain, rest


def inspect_upload(files: list[tuple[str, bytes]], password: str | None = None, key_password: str | None = None,
                   hosts: list[str] | tuple[str, ...] = (), csr_key: Any = None,
                   now: dt.datetime | None = None) -> tuple[dict[str, Any], tuple[Any, list[Any], bool] | None]:
    """Check an upload before anything changes. The bundle is for apply only and never serialised."""
    now = now or _now()
    errors: list[str] = []
    warns: list[str] = []
    passes: list[str] = []
    certs, keys, notes = classify(files, password, key_password)
    if notes["pfx_locked"]:
        errors.append("這是PFX／P12檔，請輸入匯出時設定的密碼")
    if notes["pfx_wrong"]:
        errors.append("PFX密碼不對。請確認是匯出這個檔案時設定的密碼，不是電腦或帳號的密碼")
    if notes["key_locked"]:
        errors.append("私鑰有加密，請輸入私鑰的密碼")
    if notes["key_wrong"]:
        errors.append("私鑰的密碼不對")
    warns.extend(notes["unknown"])
    base = {"needPassword": notes["pfx_locked"] or notes["pfx_wrong"],
            "needKeyPassword": notes["key_locked"] or notes["key_wrong"]}
    if not certs:
        if not errors:
            errors.append("沒有找到憑證。請上傳.pfx／.p12，或.cer／.crt／.pem加上私鑰")
        return {**base, "ok": False, "errors": errors, "warnings": warns, "passes": passes}, None

    pool = list(keys) + ([csr_key] if csr_key is not None else [])
    leaf = key = None
    for cert in certs:
        spki = _spki(cert)
        key = next((k for k in pool if _spki(k) == spki), None)
        if key is not None:
            leaf = cert
            break
    if leaf is None:
        leaf = ([c for c in certs if not _is_ca(c)] or certs)[0]
        if keys:
            errors.append("私鑰和憑證不是同一對。請確認私鑰就是當初申請這張憑證時產生的那一把")
        elif csr_key is not None:
            errors.append("這張憑證不是用本系統產生的CSR申請的，請一併上傳私鑰")
        else:
            errors.append("缺少私鑰。請一併上傳.key檔，或改傳含私鑰的.pfx；若要用本系統產生的CSR，請先在「取得憑證」產生CSR")
    else:
        passes.append("私鑰和憑證成對" + ("（對上本系統產生的CSR）" if key is csr_key else ""))

    chain, unused = build_chain(leaf, certs)
    if unused:
        warns.append(f"有{len(unused)}張憑證跟這張網站憑證無關，已略過")
    info = summary(leaf, now)
    if leaf.not_valid_before_utc > now:
        errors.append(f"憑證還沒生效，{taipei(leaf.not_valid_before_utc)}（台北時間）才開始有效")
    if leaf.not_valid_after_utc < now:
        errors.append(f"憑證已在{info['validToTaipei']}（台北時間）過期")
    elif info["daysLeft"] <= 30:
        warns.append(f"憑證只剩{info['daysLeft']}天，{info['validToTaipei']}（台北時間）到期，請盡快向廠商續約")
    else:
        passes.append(f"效期內，剩{info['daysLeft']}天，{info['validToTaipei']}（台北時間）到期")
    if not info["dns"] and not info["ips"]:
        errors.append("憑證沒有主體別名（SAN）。現在的瀏覽器只看SAN，這張會被瀏覽器拒絕")
    wanted = [h for h in hosts if h not in LOCAL_ONLY]
    missing = [h for h in wanted if not covers(info["dns"], info["ips"], h)]
    if missing:
        errors.append("憑證沒有涵蓋這些網址：" + "、".join(missing) + "。使用者用這些網址連線會看到憑證錯誤")
    elif wanted:
        passes.append("涵蓋所有使用者會打的網址：" + "、".join(wanted))
    if info["selfSigned"]:
        warns.append("這是自簽憑證，瀏覽器會出現安全警告；正式上線請改用憑證廠商或貴單位CA簽發的憑證")
    elif len(chain) == 1:
        warns.append("沒有附上中繼憑證。電腦瀏覽器通常會自己補，但手機、Java、curl可能連不上；請向憑證廠商下載中繼憑證一起上傳")
    else:
        passes.append(f"憑證鏈完整（{len(chain)}張）")
    kind, size = _key_desc(leaf.public_key())
    if (kind == "RSA" and size < 2048) or (kind == "ECC" and size < 256):
        errors.append(f"金鑰強度不足（{kind} {size}），至少要RSA 2048或ECC 256")
    else:
        passes.append(f"金鑰強度足夠（{kind} {size}）")
    algorithm = leaf.signature_hash_algorithm
    if algorithm is not None and algorithm.name in ("sha1", "md5"):
        errors.append(f"簽章演算法是{algorithm.name.upper()}，已被瀏覽器淘汰")

    ok = not errors and key is not None
    result = {**base, "ok": ok, "errors": errors, "warnings": warns, "passes": passes,
              "summary": info, "chainLength": len(chain)}
    return result, ((key, chain, key is csr_key) if ok else None)


def inspect_trusted_ca(pem: str) -> tuple[list[dict[str, Any]], str]:
    """A peer's own CA, for connecting to it with verification on; returns (summaries, normalised PEM)."""
    certs, _, _ = classify([("ca", pem.encode("utf-8"))])
    if not certs:
        raise TLSError("沒有找到憑證。請貼上對方CA憑證的PEM內容（-----BEGIN CERTIFICATE-----開頭）。")
    return [summary(c) for c in certs], b"".join(c.public_bytes(serialization.Encoding.PEM) for c in certs).decode()


def client_context(ca_pem: str | None) -> ssl.SSLContext | None:
    """Verification stays on: a peer's own CA is trusted in addition to the system's, never instead of checking."""
    if not ca_pem:
        return None
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(cadata=ca_pem)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def to_pem(key: Any, chain: list[Any]) -> tuple[bytes, bytes]:
    cert_pem = b"".join(c.public_bytes(serialization.Encoding.PEM) for c in chain)
    key_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return cert_pem, key_pem


def _san(hosts: list[str]) -> x509.SubjectAlternativeName:
    items: list[x509.GeneralName] = []
    for host in hosts:
        try:
            items.append(x509.IPAddress(ipaddress.ip_address(host)))
        except ValueError:
            items.append(x509.DNSName(host))
    return x509.SubjectAlternativeName(items)


def generate_self_signed(hosts: list[str], days: int = 825) -> tuple[bytes, bytes]:
    names = sorted(set(hosts) | LOCAL_ONLY)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COUNTRY_NAME, "TW"),
                         x509.NameAttribute(NameOID.ORGANIZATION_NAME, "xHarness"),
                         x509.NameAttribute(NameOID.COMMON_NAME, (hosts or ["xharness"])[0])])
    now = _now()
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=days))
            .add_extension(_san(names), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    return to_pem(key, [cert])


def default_hosts() -> list[str]:
    """XHARNESS_TLS_HOSTS when set (a container cannot see the host's address), else the outbound interface."""
    env = os.environ.get(HOSTS_ENV, "").strip()
    if env:
        return clean_hosts(env)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 80))  # UDP connect sends nothing; it only picks the source address
            return [probe.getsockname()[0]]
    except OSError:
        return []


def server_context(cert_path: str, key_path: str) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert_path, key_path)
    return ctx


def _write(path: str, data: bytes | str) -> None:
    channels._write_private(path, data if isinstance(data, bytes) else data.encode("utf-8"))


def _read_json(path: str, default: Any) -> Any:
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


# ----- the certificate this server presents ------------------------------------------------

class CertManager:
    """Owns $XHARNESS_HOME/tls; swapping `ctx` is all a hot apply takes."""

    def __init__(self, home: str | None = None, probe: tuple[str, int] | None = None) -> None:
        self.root = os.path.join(home or harness_home(), "tls")
        self.cert_path = os.path.join(self.root, "cert.pem")
        self.key_path = os.path.join(self.root, "key.pem")
        self.meta_path = os.path.join(self.root, "meta.json")
        self.csr_path = os.path.join(self.root, "csr.json")
        self.history_dir = os.path.join(self.root, "history")
        for path in (self.root, self.history_dir):
            os.makedirs(path, mode=0o700, exist_ok=True)
        self.probe = probe
        self.lock = threading.Lock()
        self.ctx: ssl.SSLContext | None = None
        self._tokens: dict[str, tuple[float, tuple[Any, list[Any], bool], dict[str, Any]]] = {}

    # state
    def meta(self) -> dict[str, Any]:
        return _read_json(self.meta_path, {"source": "selfsigned", "hsts": False, "notified": [], "hosts": []})

    def _save_meta(self, meta: dict[str, Any]) -> None:
        _write(self.meta_path, json.dumps(meta, ensure_ascii=False))

    def hosts(self) -> list[str]:
        return self.meta().get("hosts") or default_hosts()

    def current(self, now: dt.datetime | None = None) -> dict[str, Any] | None:
        try:
            with open(self.cert_path, "rb") as handle:
                chain = x509.load_pem_x509_certificates(handle.read())
        except (OSError, ValueError):
            return None
        info = summary(chain[0], now)
        meta = self.meta()
        days = info["daysLeft"]
        info.update({
            "source": meta.get("source", "selfsigned"),
            "appliedAtTaipei": meta.get("applied_at_taipei"),
            "chainLength": len(chain),
            "hsts": bool(meta.get("hsts")) and self.hsts_allowed(info),
            "level": "expired" if days < 0 else "urgent" if days <= 7 else "warn" if days <= 30 else "ok",
        })
        return info

    def hsts_allowed(self, info: dict[str, Any] | None = None) -> bool:
        info = info or self.current()
        return bool(info) and not info["selfSigned"] and self.meta().get("source") == "imported" and info["daysLeft"] >= 0

    def hsts_on(self) -> bool:
        return bool(self.meta().get("hsts")) and self.hsts_allowed()

    def set_hsts(self, on: bool) -> None:
        if on and not self.hsts_allowed():
            raise TLSError("目前是暫用自簽或憑證已過期，不能開HSTS；開了之後使用者連「略過警告」都沒有。")
        meta = self.meta()
        meta["hsts"] = bool(on)
        self._save_meta(meta)

    # startup
    def ensure(self) -> bool:
        """Make a temporary certificate when there is none, or when the temporary one misses an address."""
        hosts = self.hosts()
        cur = self.current()
        need = cur is None or (cur["source"] == "selfsigned" and not set(hosts) <= set(cur["dns"]) | set(cur["ips"]))
        if need:
            cert_pem, key_pem = generate_self_signed(hosts)
            _write(self.cert_path, cert_pem)
            _write(self.key_path, key_pem)
            meta = self.meta()
            meta.update({"source": "selfsigned", "applied_at_taipei": taipei(_now()), "hsts": False, "notified": []})
            self._save_meta(meta)
        self.ctx = server_context(self.cert_path, self.key_path)
        return need

    def set_hosts(self, hosts: list[str]) -> bool:
        """Saves the addresses; regenerates a temporary certificate that no longer covers them."""
        hosts = clean_hosts(hosts)
        if not hosts:
            raise TLSError("至少要填一個使用者會打的網址（主機名稱或IP）。")
        meta = self.meta()
        meta["hosts"] = hosts
        self._save_meta(meta)
        cur = self.current()
        if cur and cur["source"] == "selfsigned" and not set(hosts) <= set(cur["dns"]) | set(cur["ips"]):
            ok, message = self.bootstrap()
            if not ok:
                raise TLSError(message)
            return True
        return False

    # inspect and apply
    def inspect(self, files: list[tuple[str, bytes]], password: str | None = None, key_password: str | None = None,
                now: dt.datetime | None = None) -> dict[str, Any]:
        _, csr_key = self.pending_csr()
        result, bundle = inspect_upload(files, password, key_password, self.hosts(), csr_key, now)
        if bundle is not None:
            token = secrets.token_urlsafe(24)
            stamp = time.time()
            with self.lock:
                self._tokens = {k: v for k, v in self._tokens.items() if v[0] > stamp}
                self._tokens[token] = (stamp + TOKEN_TTL, bundle, result["summary"])
            result["token"] = token
        return result

    def apply(self, token: str) -> tuple[bool, str, dict[str, Any] | None]:
        with self.lock:
            entry = self._tokens.pop(token, None)
        if entry is None or entry[0] < time.time():
            return False, "檢查結果已過期（10分鐘），請重新上傳檢查。", None
        _, (key, chain, from_csr), info = entry
        ok, message = self.reload_cert(*to_pem(key, chain), "imported")
        if ok and from_csr:
            self.clear_csr()
        return ok, message, info

    def bootstrap(self) -> tuple[bool, str]:
        return self.reload_cert(*generate_self_signed(self.hosts()), "selfsigned")

    def rollback(self) -> tuple[bool, str]:
        entries = sorted(os.listdir(self.history_dir), reverse=True)
        if not entries:
            return False, "沒有上一張可以還原。"
        folder = os.path.join(self.history_dir, entries[0])
        with open(os.path.join(folder, "cert.pem"), "rb") as handle:
            cert_pem = handle.read()
        with open(os.path.join(folder, "key.pem"), "rb") as handle:
            key_pem = handle.read()
        source = _read_json(os.path.join(folder, "meta.json"), {}).get("source", "imported")
        ok, message = self.reload_cert(cert_pem, key_pem, source)
        if not ok:
            return False, message
        # The one restored from is spent; the one just replaced is now the newest history entry.
        shutil.rmtree(folder, ignore_errors=True)
        return True, "已還原上一張憑證，新連線立即使用。"

    def history(self) -> list[dict[str, Any]]:
        out = []
        for entry in sorted(os.listdir(self.history_dir), reverse=True):
            try:
                with open(os.path.join(self.history_dir, entry, "cert.pem"), "rb") as handle:
                    info = summary(x509.load_pem_x509_certificates(handle.read())[0])
            except (OSError, ValueError):
                continue
            source = _read_json(os.path.join(self.history_dir, entry, "meta.json"), {}).get("source")
            out.append({"id": entry, "source": source, "subject": info["subject"], "issuer": info["issuer"],
                        "validToTaipei": info["validToTaipei"], "fingerprint256": info["fingerprint256"]})
        return out

    def reload_cert(self, cert_pem: bytes, key_pem: bytes, source: str) -> tuple[bool, str]:
        """Test-load, swap, then confirm by handshake that the new one is what is served; otherwise swap back."""
        with self.lock:
            stage_cert, stage_key = self.cert_path + ".new", self.key_path + ".new"
            _write(stage_cert, cert_pem)
            _write(stage_key, key_pem)
            try:
                new_ctx = server_context(stage_cert, stage_key)
            except (ssl.SSLError, OSError) as error:
                for path in (stage_cert, stage_key):
                    os.remove(path)
                return False, f"新憑證載入測試失敗，沒有更換：{error}"
            want = fingerprint256(x509.load_pem_x509_certificates(cert_pem)[0])
            backup = self._backup()
            old_ctx = self.ctx
            os.replace(stage_cert, self.cert_path)
            os.replace(stage_key, self.key_path)
            self.ctx = new_ctx
            served = self._served_fingerprint()
            if self.probe is not None and served != want:
                # Say why before restoring: restoring and re-testing would overwrite the reason.
                reason = f"套用後實際送出的憑證不是新的這張（送出{served[:23] if served else '無'}），已換回原本那張。"
                shutil.copy2(os.path.join(backup, "cert.pem"), self.cert_path)
                shutil.copy2(os.path.join(backup, "key.pem"), self.key_path)
                os.chmod(self.key_path, 0o600)
                shutil.rmtree(backup, ignore_errors=True)
                self.ctx = old_ctx
                return False, reason
            meta = self.meta()
            meta.update({"source": source, "applied_at_taipei": taipei(_now()), "notified": []})
            if source != "imported":
                meta["hsts"] = False
            self._save_meta(meta)
            return True, "已套用，新連線立即使用新憑證，不必重新啟動。"

    def _backup(self) -> str:
        folder = os.path.join(self.history_dir, dt.datetime.now(TPE).strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2))
        os.makedirs(folder, mode=0o700)
        shutil.copy2(self.cert_path, os.path.join(folder, "cert.pem"))
        shutil.copy2(self.key_path, os.path.join(folder, "key.pem"))
        os.chmod(os.path.join(folder, "key.pem"), 0o600)
        _write(os.path.join(folder, "meta.json"), json.dumps({"source": self.meta().get("source")}))
        for old in sorted(os.listdir(self.history_dir))[:-HISTORY_KEEP]:
            shutil.rmtree(os.path.join(self.history_dir, old), ignore_errors=True)
        return folder

    def _served_fingerprint(self) -> str | None:
        """Only compares fingerprints of what the listener sends; nothing is trusted on the strength of it."""
        if self.probe is None:
            return None
        try:
            pem = ssl.get_server_certificate(self.probe, timeout=5)
            return fingerprint256(x509.load_pem_x509_certificate(pem.encode()))
        except (OSError, ValueError, ssl.SSLError):
            return None

    # CSR: the private key is made here and never leaves the server
    def generate_csr(self, common_name: str, extra_hosts: list[str], org: str = "", key_type: str = "rsa2048") -> str:
        names = clean_hosts([common_name] + list(extra_hosts))
        if not names:
            raise TLSError("請填主要網址（Common Name）。")
        key = ec.generate_private_key(ec.SECP256R1()) if key_type == "ec256" else rsa.generate_private_key(65537, 2048)
        attrs = [x509.NameAttribute(NameOID.COUNTRY_NAME, "TW"), x509.NameAttribute(NameOID.COMMON_NAME, names[0])]
        if org.strip():
            attrs.insert(1, x509.NameAttribute(NameOID.ORGANIZATION_NAME, org.strip()[:64]))
        csr = (x509.CertificateSigningRequestBuilder().subject_name(x509.Name(attrs))
               .add_extension(_san(names), critical=False).sign(key, hashes.SHA256()))
        der = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        record = {"csr_pem": csr.public_bytes(serialization.Encoding.PEM).decode(),
                  "key_enc": channels.encrypt(der.hex(), CSR_AAD), "hosts": names,
                  "key_type": key_type, "created_taipei": taipei(_now())}
        _write(self.csr_path, json.dumps(record, ensure_ascii=False))
        return record["csr_pem"]

    def pending_csr(self) -> tuple[dict[str, Any] | None, Any]:
        record = _read_json(self.csr_path, None)
        if not record:
            return None, None
        try:
            key = serialization.load_der_private_key(bytes.fromhex(channels.decrypt(record["key_enc"], CSR_AAD)), None)
        except (channels.ChannelError, ValueError, KeyError):
            return record, None
        return record, key

    def clear_csr(self) -> None:
        if os.path.exists(self.csr_path):
            os.remove(self.csr_path)

    # expiry reminders: 30/14/7/1 days once each, then daily once expired
    def due_notices(self, now: dt.datetime | None = None) -> list[str]:
        cur = self.current(now)
        if not cur:
            return []
        meta = self.meta()
        sent = set(meta.get("notified") or [])
        due = [f"d{d}" for d in WARN_DAYS if cur["daysLeft"] <= d and f"d{d}" not in sent]
        if cur["daysLeft"] < 0:
            today = "x" + (now or _now()).astimezone(TPE).strftime("%Y%m%d")
            if today not in sent:
                due.append(today)
        if due:
            meta["notified"] = sorted(sent | set(due))
            self._save_meta(meta)
        return due

    def status(self) -> dict[str, Any]:
        record, key = self.pending_csr()
        return {
            "current": self.current(),
            "hosts": self.hosts(),
            "hstsAllowed": self.hsts_allowed(),
            "history": self.history(),
            "csr": ({"pem": record["csr_pem"], "hosts": record.get("hosts", []),
                     "createdTaipei": record.get("created_taipei"), "usable": key is not None} if record else None),
        }


def expiry_text(cur: dict[str, Any]) -> str:
    days = cur["daysLeft"]
    if days < 0:
        return f"xHarness的HTTPS憑證已在{cur['validToTaipei']}（台北時間）過期，使用者連線會看到憑證錯誤，請到「管理 → HTTPS與憑證」換一張。"
    return f"xHarness的HTTPS憑證剩{days}天，{cur['validToTaipei']}（台北時間）到期，請向憑證廠商續約後到「管理 → HTTPS與憑證」上傳。"


# ----- the listener: TLS on the request thread, http redirected on the same port ----------------

class HTTPSRedirect:
    """Plain http on the https port: 308 to https (a POST stays a POST). A loopback /healthz is answered,
    so the container healthcheck needs no certificate trust."""

    @staticmethod
    def handle(sock: socket.socket, port: int, loopback: bool) -> None:
        try:
            sock.settimeout(5)
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 8192:
                chunk = sock.recv(2048)
                if not chunk:
                    break
                data += chunk
            line, _, rest = data.partition(b"\r\n")
            parts = line.decode("latin-1", "replace").split()
            path = parts[1] if len(parts) >= 2 and parts[1].startswith("/") else "/"
            if any(ord(ch) < 0x21 or ord(ch) > 0x7E for ch in path):
                path = "/"
            if loopback and path == "/healthz":
                body = b'{"status": "ok"}'
                sock.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                             + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
                return
            host = ""
            for header in rest.split(b"\r\n"):
                if header.lower().startswith(b"host:"):
                    host = header[5:].strip().decode("latin-1", "replace")
            if not re.fullmatch(r"[A-Za-z0-9.\-\[\]:]{1,255}", host):
                host = f"localhost:{port}"
            sock.sendall(("HTTP/1.1 308 Permanent Redirect\r\n"
                          f"Location: https://{host}{path}\r\n"
                          "Content-Length: 0\r\nConnection: close\r\n\r\n").encode("latin-1"))
        except OSError:
            pass


class TLSServer(ThreadingHTTPServer):
    """The listening socket stays plain: the handshake runs on the request thread (a slow client cannot
    stall accept), each connection takes the context current at that moment (hot swap), and a first byte
    that is not a TLS handshake gets the redirect instead of garbage."""

    daemon_threads = True
    MAX_CONNS, MAX_PER_IP = 512, 64

    def __init__(self, address: tuple[str, int], handler: Any, certs: CertManager) -> None:
        self.certs = certs
        self._conns = 0
        self._per_ip: dict[str, int] = {}
        self._conn_lock = threading.Lock()
        super().__init__(address, handler)

    def process_request(self, request: Any, client_address: Any) -> None:
        ip = client_address[0] if client_address else ""
        with self._conn_lock:
            if self._conns >= self.MAX_CONNS or self._per_ip.get(ip, 0) >= self.MAX_PER_IP:
                self.shutdown_request(request)
                return
            self._conns += 1
            self._per_ip[ip] = self._per_ip.get(ip, 0) + 1
        try:
            super().process_request(request, client_address)
        except Exception:
            self._release(ip)
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._release(client_address[0] if client_address else "")

    def _release(self, ip: str) -> None:
        with self._conn_lock:
            self._conns -= 1
            left = self._per_ip.get(ip, 1) - 1
            if left:
                self._per_ip[ip] = left
            else:
                self._per_ip.pop(ip, None)

    def finish_request(self, request: Any, client_address: Any) -> None:
        try:
            request.settimeout(15)
            first = request.recv(1, socket.MSG_PEEK)
        except OSError:
            return
        if not first:
            return
        if first[0] != 0x16:  # 0x16: TLS handshake record
            ip = client_address[0] if client_address else ""
            HTTPSRedirect.handle(request, self.server_address[1], ip in ("127.0.0.1", "::1"))
            return
        ctx = self.certs.ctx
        if ctx is None:
            return
        try:
            tls_sock = ctx.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            return
        try:
            tls_sock.settimeout(120)
            self.RequestHandlerClass(tls_sock, client_address, self)
        finally:
            try:
                tls_sock.close()
            except OSError:
                pass
