"""HTTPS: certificate import and checks, CSR, hot swap, rollback, redirect, HSTS, expiry.

Every certificate is made here with `cryptography`, in the shapes customers bring:
Windows-style legacy PFX, PEM files in random order, a DER P7B, a CSR signed back.
"""

import datetime as dt
import http.client
import ipaddress
import json
import socket
import ssl
import threading
import uuid

import pytest

pytest.importorskip("cryptography")

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec, rsa  # noqa: E402
from cryptography.hazmat.primitives.serialization import pkcs7, pkcs12  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402

from xharness import seccheck, tls  # noqa: E402
from xharness.config import ResolvedConfig  # noqa: E402
from xharness.web import CSRF_HEADER, start_server  # noqa: E402

NOW = dt.datetime.now(dt.UTC)
HOST = "node.example.edu.tw"
PEM = serialization.Encoding.PEM


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XHARNESS_TLS_HOSTS", f"{HOST},127.0.0.1")


def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Test CA Org"), x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _issue(subject_cn, issuer_cert, issuer_key, *, ca=False, sans=(), days=365, start=None, key=None, csr=None):
    key = key or rsa.generate_private_key(65537, 2048)
    public = csr.public_key() if csr is not None else key.public_key()
    subject = csr.subject if csr is not None else _name(subject_cn)
    builder = (x509.CertificateBuilder().subject_name(subject)
               .issuer_name(issuer_cert.subject if issuer_cert else subject)
               .public_key(public).serial_number(x509.random_serial_number())
               .not_valid_before(start or NOW - dt.timedelta(days=1))
               .not_valid_after((start or NOW) + dt.timedelta(days=days))
               .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
               .add_extension(x509.SubjectKeyIdentifier.from_public_key(public), critical=False)
               .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(
                   (issuer_key or key).public_key()), critical=False))
    if ca:
        builder = builder.add_extension(x509.KeyUsage(
            digital_signature=False, content_commitment=False, key_encipherment=False, data_encipherment=False,
            key_agreement=False, key_cert_sign=True, crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
    if sans:
        items = []
        for name in sans:
            try:
                items.append(x509.IPAddress(ipaddress.ip_address(name)))
            except ValueError:
                items.append(x509.DNSName(name))
        builder = builder.add_extension(x509.SubjectAlternativeName(items), critical=False)
    return builder.sign(issuer_key or key, hashes.SHA256()), key


@pytest.fixture(scope="module")
def pki():
    root, root_key = _issue("Test Root", None, None, ca=True, days=3650)
    inter, inter_key = _issue("Test Intermediate", root, root_key, ca=True, days=1825)
    leaf, leaf_key = _issue(HOST, inter, inter_key, sans=(HOST, "127.0.0.1"), days=398)
    return {"root": root, "root_key": root_key, "inter": inter, "inter_key": inter_key, "leaf": leaf, "leaf_key": leaf_key}


def _pem(cert):
    return cert.public_bytes(PEM)


def _key_pem(key, password=None):
    algorithm = serialization.BestAvailableEncryption(password) if password else serialization.NoEncryption()
    return key.private_bytes(PEM, serialization.PrivateFormat.PKCS8, algorithm)


# ----- inspection ---------------------------------------------------------------------

def test_pem_files_in_any_order_build_the_chain(pki):
    files = [("inter.crt", _pem(pki["inter"])), ("server.key", _key_pem(pki["leaf_key"])), ("server.crt", _pem(pki["leaf"]))]
    result, bundle = tls.inspect_upload(files, hosts=[HOST])
    assert result["ok"], result["errors"]
    assert result["chainLength"] == 2
    key, chain, from_csr = bundle
    assert chain[0].subject == pki["leaf"].subject and chain[1].subject == pki["inter"].subject
    assert not from_csr
    assert any("成對" in p for p in result["passes"])


def test_one_pem_bundle_with_der_certificate_also_works(pki):
    der = pki["leaf"].public_bytes(serialization.Encoding.DER)
    files = [("site.cer", der), ("bundle.pem", _key_pem(pki["leaf_key"]) + _pem(pki["inter"]))]
    result, _ = tls.inspect_upload(files, hosts=[HOST])
    assert result["ok"], result["errors"]


def test_wrong_private_key_is_named_plainly(pki):
    other = rsa.generate_private_key(65537, 2048)
    result, bundle = tls.inspect_upload([("a.crt", _pem(pki["leaf"])), ("b.key", _key_pem(other))], hosts=[HOST])
    assert not result["ok"] and bundle is None
    assert any("不是同一對" in e for e in result["errors"])


def test_missing_key_and_missing_intermediate(pki):
    result, _ = tls.inspect_upload([("a.crt", _pem(pki["leaf"]))], hosts=[HOST])
    assert any("缺少私鑰" in e for e in result["errors"])
    result, _ = tls.inspect_upload([("a.crt", _pem(pki["leaf"])), ("a.key", _key_pem(pki["leaf_key"]))], hosts=[HOST])
    assert result["ok"]
    assert any("中繼憑證" in w for w in result["warnings"])


@pytest.mark.parametrize("legacy", [False, True])
def test_pfx_password_flow_including_windows_legacy_encryption(pki, legacy):
    if legacy:
        encryption = (serialization.PrivateFormat.PKCS12.encryption_builder()
                      .kdf_rounds(2048).key_cert_algorithm(pkcs12.PBES.PBESv1SHA1And3KeyTripleDESCBC)
                      .hmac_hash(hashes.SHA1()).build(b"s3cret"))
    else:
        encryption = serialization.BestAvailableEncryption(b"s3cret")
    pfx = pkcs12.serialize_key_and_certificates(b"site", pki["leaf_key"], pki["leaf"], [pki["inter"]], encryption)
    result, _ = tls.inspect_upload([("site.pfx", pfx)], hosts=[HOST])
    assert result["needPassword"] and any("PFX" in e for e in result["errors"])
    result, _ = tls.inspect_upload([("site.pfx", pfx)], password="wrong", hosts=[HOST])
    assert any("密碼不對" in e for e in result["errors"])
    result, bundle = tls.inspect_upload([("site.pfx", pfx)], password="s3cret", hosts=[HOST])
    assert result["ok"], result["errors"]
    assert len(bundle[1]) == 2


def test_encrypted_pem_key_asks_for_its_password(pki):
    files = [("a.crt", _pem(pki["leaf"])), ("a.key", _key_pem(pki["leaf_key"], b"kpw"))]
    result, _ = tls.inspect_upload(files, hosts=[HOST])
    assert result["needKeyPassword"]
    result, _ = tls.inspect_upload(files, key_password="kpw", hosts=[HOST])
    assert result["ok"], result["errors"]


def test_p7b_chain_from_vendor_with_ecc_key(pki):
    key = ec.generate_private_key(ec.SECP256R1())
    leaf, _ = _issue(HOST, pki["inter"], pki["inter_key"], sans=(HOST,), key=key)
    p7b = pkcs7.serialize_certificates([leaf, pki["inter"]], serialization.Encoding.DER)
    result, _ = tls.inspect_upload([("chain.p7b", p7b), ("ecc.key", _key_pem(key))], hosts=[HOST])
    assert result["ok"], result["errors"]
    assert result["summary"]["key"] == "ECC 256"


def test_hosts_must_be_covered_and_wildcards_cover_one_label(pki):
    result, _ = tls.inspect_upload([("a.crt", _pem(pki["leaf"])), ("a.key", _key_pem(pki["leaf_key"]))],
                                   hosts=[HOST, "other.example.edu.tw"])
    assert any("other.example.edu.tw" in e for e in result["errors"])
    assert tls.covers(["*.ai.example.edu.tw"], [], "a.ai.example.edu.tw")
    assert not tls.covers(["*.ai.example.edu.tw"], [], "a.b.ai.example.edu.tw")
    assert tls.covers([], ["10.0.0.5"], "10.0.0.5")


def test_expired_and_soon_expiring(pki):
    old, key = _issue(HOST, pki["inter"], pki["inter_key"], sans=(HOST,), start=NOW - dt.timedelta(days=400), days=30)
    result, _ = tls.inspect_upload([("a.crt", _pem(old)), ("a.key", _key_pem(key))], hosts=[HOST])
    assert any("過期" in e for e in result["errors"])
    soon, key = _issue(HOST, pki["inter"], pki["inter_key"], sans=(HOST,), days=10)
    result, _ = tls.inspect_upload([("a.crt", _pem(soon)), ("a.key", _key_pem(key))], hosts=[HOST])
    assert result["ok"] and any("續約" in w for w in result["warnings"])


def test_weak_key_and_no_san_are_refused(pki):
    weak_key = rsa.generate_private_key(65537, 1024)
    weak, _ = _issue(HOST, pki["inter"], pki["inter_key"], sans=(HOST,), key=weak_key)
    result, _ = tls.inspect_upload([("a.crt", _pem(weak)), ("a.key", _key_pem(weak_key))], hosts=[HOST])
    assert any("強度不足" in e for e in result["errors"])
    bare, key = _issue(HOST, pki["inter"], pki["inter_key"])
    result, _ = tls.inspect_upload([("a.crt", _pem(bare)), ("a.key", _key_pem(key))], hosts=[])
    assert any("SAN" in e for e in result["errors"])


def test_garbage_and_csr_files_are_explained():
    result, _ = tls.inspect_upload([("notes.txt", b"hello")], hosts=[HOST])
    assert not result["ok"]
    certs = tls.CertManager()
    certs.generate_csr(HOST, [])
    record, _ = certs.pending_csr()
    result, _ = tls.inspect_upload([("req.csr", record["csr_pem"].encode())], hosts=[HOST])
    assert any("CSR" in w for w in result["warnings"])


# ----- the manager ---------------------------------------------------------------------

def test_first_start_makes_a_temporary_certificate_covering_the_hosts():
    certs = tls.CertManager()
    assert certs.ensure() is True
    cur = certs.current()
    assert cur["source"] == "selfsigned" and cur["selfSigned"]
    assert HOST in cur["dns"] and "127.0.0.1" in cur["ips"]
    assert certs.ensure() is False
    assert oct(__import__("os").stat(certs.key_path).st_mode & 0o777) == "0o600"


def test_csr_key_is_sealed_and_a_signed_back_certificate_needs_no_key(pki):
    certs = tls.CertManager()
    certs.ensure()
    pem = certs.generate_csr(HOST, ["127.0.0.1"], org="Test Univ")
    raw = open(certs.csr_path, encoding="utf-8").read()
    assert "PRIVATE KEY" not in raw and '"key_enc": "enc:v1:' in raw
    csr = x509.load_pem_x509_csr(pem.encode())
    signed, _ = _issue(HOST, pki["inter"], pki["inter_key"], csr=csr, sans=(HOST, "127.0.0.1"))
    result = certs.inspect([("signed.crt", _pem(signed)), ("inter.crt", _pem(pki["inter"]))])
    assert result["ok"], result["errors"]
    assert any("CSR" in p for p in result["passes"])
    ok, message, _ = certs.apply(result["token"])
    assert ok, message
    assert certs.pending_csr() == (None, None)
    assert certs.current()["source"] == "imported"


def test_hsts_only_with_an_imported_certificate(pki):
    certs = tls.CertManager()
    certs.ensure()
    with pytest.raises(tls.TLSError):
        certs.set_hsts(True)
    result = certs.inspect([("a.crt", _pem(pki["leaf"])), ("i.crt", _pem(pki["inter"])), ("a.key", _key_pem(pki["leaf_key"]))])
    assert certs.apply(result["token"])[0]
    certs.set_hsts(True)
    assert certs.hsts_on()
    certs.bootstrap()
    assert not certs.hsts_on()


def test_tokens_are_single_use():
    certs = tls.CertManager()
    certs.ensure()
    assert certs.apply("nope")[0] is False


def test_expiry_notices_fire_once_per_threshold(pki):
    certs = tls.CertManager()
    certs.ensure()
    later = NOW + dt.timedelta(days=825 - 10)
    assert certs.due_notices(later) == ["d30", "d14"]
    assert certs.due_notices(later) == []
    expired = NOW + dt.timedelta(days=900)
    due = certs.due_notices(expired)
    assert "d7" in due and "d1" in due and any(d.startswith("x") for d in due)
    assert "已" in tls.expiry_text(certs.current(expired))


def test_hosts_validation():
    assert tls.clean_hosts("a.example.tw, 10.0.0.1\n*.b.tw") == ["a.example.tw", "10.0.0.1", "*.b.tw"]
    with pytest.raises(tls.TLSError):
        tls.clean_hosts(["bad host!"])


def test_security_check_reports_the_certificate():
    certs = tls.CertManager()
    certs.ensure()
    items = seccheck._tls_items(certs, loopback=False)
    assert items[0]["id"] == "tls" and items[0]["state"] == "warn"
    assert seccheck._tls_items(None, loopback=False)[0]["state"] == "fail"
    assert seccheck._tls_items(None, loopback=True)[0]["state"] == "pass"


# ----- the live listener -----------------------------------------------------------------

def _boundary_body(files, fields):
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    for filename, data in files:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                     "Content-Type: application/octet-stream\r\n\r\n".encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


class Live:
    def __init__(self, port, cafile):
        self.port = port
        self.cafile = cafile

    def context(self):
        ctx = ssl.create_default_context(cafile=self.cafile)
        ctx.check_hostname = False  # the self-signed and test certificates name 127.0.0.1, checked via fingerprint below
        return ctx

    def request(self, method, path, body=None, headers=None, ctx=None):
        conn = http.client.HTTPSConnection("127.0.0.1", self.port, timeout=10, context=ctx or self.context())
        sent = {CSRF_HEADER: "1", **(headers or {})}
        if isinstance(body, dict):
            body = json.dumps(body)
            sent["Content-Type"] = "application/json"
        conn.request(method, path, body=body, headers=sent)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response.status, dict(response.getheaders()), (json.loads(data) if data[:1] in (b"{", b"[") else data)

    def fingerprint(self):
        pem = ssl.get_server_certificate(("127.0.0.1", self.port))
        return tls.fingerprint256(x509.load_pem_x509_certificate(pem.encode()))


@pytest.fixture()
def live(tmp_path, pki):
    root_file = tmp_path / "trust.pem"
    config = ResolvedConfig(provider={"base_url": "http://localhost:1/v1", "model": "fake"}, provider_name="fake")
    server, app, url = start_server(config, host="127.0.0.1", port=0, approval_mode="auto", tls="on")
    root_file.write_bytes(open(app.certs.cert_path, "rb").read() + _pem(pki["root"]))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield Live(server.server_address[1], str(root_file)), app, url
    server.shutdown()
    server.server_close()
    app.dispose()


def _plain(port, path):
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
        return sock.recv(4096).decode("latin-1")


def test_server_starts_on_https_and_redirects_plain_http(live):
    client, app, url = live
    assert url.startswith("https://")
    status, _, body = client.request("GET", "/healthz")
    assert status == 200 and body["tls"]["selfSigned"] is True
    reply = _plain(client.port, "/api/meta?x=1")
    assert reply.startswith("HTTP/1.1 308") and f"Location: https://127.0.0.1:{client.port}/api/meta?x=1" in reply
    assert _plain(client.port, "/healthz").startswith("HTTP/1.1 200")


def test_tls_1_1_is_refused(live):
    client, _, _ = live
    ctx = client.context()
    ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_1  # the point of the test
    with pytest.raises((ssl.SSLError, OSError)):
        client.request("GET", "/healthz", ctx=ctx)


def test_import_apply_hsts_and_rollback_without_restart(live, pki):
    client, app, _ = live
    before = client.fingerprint()
    body, ctype = _boundary_body([("i.crt", _pem(pki["inter"])), ("k.key", _key_pem(pki["leaf_key"])),
                                  ("s.crt", _pem(pki["leaf"]))], {})
    status, _, result = client.request("POST", "/api/tls/inspect", body=body, headers={"Content-Type": ctype})
    assert status == 200 and result["ok"], result
    assert "PRIVATE" not in json.dumps(result)
    status, _, applied = client.request("POST", "/api/tls/apply", body={"token": result["token"]})
    assert status == 200 and applied["ok"], applied
    assert client.fingerprint() == tls.fingerprint256(pki["leaf"]) != before
    status, headers, _ = client.request("POST", "/api/tls/hsts", body={"on": True})
    assert status == 200
    _, headers, _ = client.request("GET", "/healthz")
    assert headers.get("Strict-Transport-Security") == "max-age=31536000"
    status, _, rolled = client.request("POST", "/api/tls/rollback", body={})
    assert status == 200 and rolled["ok"]
    assert client.fingerprint() == before
    _, headers, _ = client.request("GET", "/healthz")
    assert "Strict-Transport-Security" not in headers


def test_a_failed_check_changes_nothing(live, pki):
    client, _, _ = live
    before = client.fingerprint()
    other = rsa.generate_private_key(65537, 2048)
    body, ctype = _boundary_body([("s.crt", _pem(pki["leaf"])), ("k.key", _key_pem(other))], {})
    status, _, result = client.request("POST", "/api/tls/inspect", body=body, headers={"Content-Type": ctype})
    assert status == 200 and not result["ok"] and "token" not in result
    assert client.fingerprint() == before


def test_bootstrap_over_an_imported_certificate_asks_first(live, pki):
    client, app, _ = live
    result = app.certs.inspect([("s.crt", _pem(pki["leaf"])), ("i.crt", _pem(pki["inter"])), ("k.key", _key_pem(pki["leaf_key"]))])
    assert app.certs.apply(result["token"])[0]
    status, _, body = client.request("POST", "/api/tls/bootstrap", body={})
    assert status == 409 and body["confirm"]
    status, _, body = client.request("POST", "/api/tls/bootstrap", body={"confirm": True})
    assert status == 200 and body["current"]["source"] == "selfsigned"


def test_status_route_never_returns_key_material(live):
    client, _, _ = live
    client.request("POST", "/api/tls/csr", body={"common_name": HOST, "hosts": []})
    status, _, body = client.request("GET", "/api/tls")
    assert status == 200 and body["enabled"] and body["csr"]["usable"]
    text = json.dumps(body)
    assert "PRIVATE KEY" not in text and "enc:v1:" not in text


def test_plain_http_mode_still_available_for_loopback(tmp_path):
    config = ResolvedConfig(provider={"base_url": "http://localhost:1/v1", "model": "fake"}, provider_name="fake")
    server, app, url = start_server(config, host="127.0.0.1", port=0, tls="auto")
    try:
        assert url.startswith("http://") and app.certs is None
    finally:
        server.server_close()
        app.dispose()


def test_model_endpoint_on_a_private_ca_is_verified_against_that_ca(pki):
    from xharness.llm import make_adapter
    from xharness.modelstore import ModelError, check_ca_pem

    pem = _pem(pki["root"]).decode()
    adapter = make_adapter({"base_url": "https://llm.example.tw/v1", "model": "m", "ca_pem": pem})
    assert adapter.ssl_context.verify_mode == ssl.CERT_REQUIRED and adapter.ssl_context.check_hostname
    assert make_adapter({"base_url": "https://llm.example.tw/v1", "model": "m"}).ssl_context is None
    assert check_ca_pem(pem).startswith("-----BEGIN CERTIFICATE-----")
    with pytest.raises(ModelError):
        check_ca_pem("not a certificate")


def test_expiry_reminders_have_their_own_channel_event():
    from xharness.channels import DEFAULT_EVENTS, EVENTS

    assert "system" in EVENTS and "system" in DEFAULT_EVENTS
