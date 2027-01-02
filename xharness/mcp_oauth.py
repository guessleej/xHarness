"""Sign-in to a remote MCP server: OAuth 2.1 authorization code with PKCE.

The server's 401 leads to its authorization server (RFC 9728, then RFC 8414 or OpenID
discovery); this client registers itself there (RFC 7591) unless the administrator gave a client
id, and every token is bound to the one MCP server it was asked for (RFC 8707). Nothing here
stores anything: mcpstore.py seals what these functions return.

Every address in the chain is named by the server before it, so each is checked: https (plain
http only inside this network), never an internal address on the word of a public server, and
redirects are refused.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import ipaddress
import json
import re
import secrets
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .llm import hosting_of
from .mcp import HttpMcpClient, McpAuthRequired, McpError, http_opener

TIMEOUT_SECONDS = 15
MAX_BYTES = 1_000_000
CLIENT_NAME = "xHarness"


class OAuthError(McpError):
    """A sign-in problem, in words the page can show as is."""


class GrantRefused(OAuthError):
    """The refresh token no longer works: the person has to sign in again."""


def _origin(url: str) -> tuple[str, str, int | None]:
    parts = urllib.parse.urlsplit(url)
    return parts.scheme, (parts.hostname or "").lower(), parts.port or {"https": 443, "http": 80}.get(parts.scheme)


def check_url(url: Any, server_url: str) -> str:
    """An address learned from a server, or an OAuthError saying why it is not used."""
    text = str(url or "")
    parts = urllib.parse.urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise OAuthError(f"登入服務給的網址不正確：{text[:120]}")
    inside = hosting_of(server_url) == "self-hosted"
    if parts.scheme == "http" and not (inside and hosting_of(text) == "self-hosted"):
        raise OAuthError(f"登入服務的網址不是https，為了安全不使用：{parts.hostname}")
    if not inside:
        try:
            found = {info[4][0] for info in socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)}
        except OSError as error:
            raise OAuthError(f"找不到登入服務的主機{parts.hostname}：{error}") from None
        if not all(ipaddress.ip_address(address.split("%")[0]).is_global for address in found):
            raise OAuthError(f"外部的MCP伺服器把登入指到內部位址（{parts.hostname}），已擋下。")
    return text


def _http(url: str, context: ssl.SSLContext | None, form: dict[str, str] | None = None, body: dict[str, Any] | None = None,
          headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    data, sent = None, {"Accept": "application/json", **(headers or {})}
    if form is not None:
        data, sent["Content-Type"] = urllib.parse.urlencode(form).encode(), "application/x-www-form-urlencoded"
    elif body is not None:
        data, sent["Content-Type"] = json.dumps(body).encode(), "application/json"
    request = urllib.request.Request(url, data=data, headers=sent)
    try:
        with http_opener(context).open(request, timeout=TIMEOUT_SECONDS) as response:  # nosec B310 - checked by check_url
            status, raw = response.status, response.read(MAX_BYTES)
    except urllib.error.HTTPError as error:
        with error:
            status, raw = error.code, error.read(MAX_BYTES)
    except (OSError, http.client.HTTPException) as error:
        raise OAuthError(f"連不到登入服務{urllib.parse.urlsplit(url).hostname}：{getattr(error, 'reason', None) or error}") from None
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = None
    return status, parsed if isinstance(parsed, dict) else {}


def _challenge(header: str) -> dict[str, str]:
    """The parameters of a `Bearer` WWW-Authenticate header."""
    return {name.lower(): quoted or plain for name, quoted, plain in
            re.findall(r'([A-Za-z_]+)=(?:"([^"]*)"|([^\s,"]+))', header)}


def _well_known(url: str, name: str) -> list[str]:
    """Where metadata about `url` may live: with its path first, then at the root."""
    parts = urllib.parse.urlsplit(url)
    root, path = f"{parts.scheme}://{parts.netloc}", parts.path.rstrip("/")
    return [f"{root}/.well-known/{name}{path}"] + ([f"{root}/.well-known/{name}"] if path else [])


def _first(urls: list[str], server_url: str, context: ssl.SSLContext | None) -> dict[str, Any]:
    for url in urls:
        status, found = _http(check_url(url, server_url), context)
        if status == 200 and found:
            return found
    return {}


def _covers(resource: str, server_url: str) -> bool:
    """A resource identifier stands for this server when it has its origin and a leading part of its path."""
    ours, theirs = urllib.parse.urlsplit(server_url).path.rstrip("/") + "/", urllib.parse.urlsplit(resource).path.rstrip("/") + "/"
    return _origin(resource) == _origin(server_url) and ours.startswith(theirs)


def discover(server_url: str, context: ssl.SSLContext | None = None) -> dict[str, Any]:
    """Ask the server how to sign in. Returns the endpoints, the resource to name, and the scope to ask for."""
    client = HttpMcpClient("login", server_url, context=context, timeout=TIMEOUT_SECONDS)
    try:
        client.start()
    except McpAuthRequired as needed:
        challenge = _challenge(needed.challenge)
    else:
        client.close()
        raise OAuthError("這台伺服器不需要登入就能用，請把登入方式改成「不用登入」。")
    places = [challenge["resource_metadata"]] if challenge.get("resource_metadata") else \
        _well_known(server_url, "oauth-protected-resource")
    about = _first(places, server_url, context)
    resource = str(about.get("resource") or server_url)
    if not _covers(resource, server_url):
        raise OAuthError(f"伺服器說明自己是{resource[:120]}，和設定的網址不同，為了安全停止登入。")
    parts = urllib.parse.urlsplit(server_url)
    listed = about.get("authorization_servers")
    issuer = str(listed[0]) if isinstance(listed, list) and listed else f"{parts.scheme}://{parts.netloc}"
    where = _well_known(issuer, "oauth-authorization-server")[:1] + _well_known(issuer, "openid-configuration")[:1] + \
        [issuer.rstrip("/") + "/.well-known/openid-configuration"]
    meta = _first(list(dict.fromkeys(where)), server_url, context)
    if not meta:
        raise OAuthError("這台伺服器要登入，但沒有提供標準的登入說明，只能改用金鑰連接。")
    if str(meta.get("issuer") or "").rstrip("/") != issuer.rstrip("/"):
        raise OAuthError("登入服務的身分和伺服器說的不一致，為了安全停止登入。")
    if "S256" not in (meta.get("code_challenge_methods_supported") or []):
        raise OAuthError("這個登入服務不支援PKCE保護，為了安全不使用，請改用金鑰連接。")
    supported = [str(s) for s in about.get("scopes_supported") or []]
    scope = challenge.get("scope") or " ".join(supported)
    if scope and "offline_access" in (meta.get("scopes_supported") or []) and "offline_access" not in scope.split():
        scope += " offline_access"      # what makes some services hand out a refresh token
    registration = meta.get("registration_endpoint")
    return {
        "issuer": str(meta["issuer"]), "resource": resource, "scope": scope,
        "authorization_endpoint": check_url(meta.get("authorization_endpoint"), server_url),
        "token_endpoint": check_url(meta.get("token_endpoint"), server_url),
        "registration_endpoint": check_url(registration, server_url) if registration else "",
        "auth_methods": [str(m) for m in meta.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]],
        "iss_in_answer": bool(meta.get("authorization_response_iss_parameter_supported")),
    }


def register(meta: dict[str, Any], redirect_uri: str, context: ssl.SSLContext | None = None) -> dict[str, str]:
    if not meta["registration_endpoint"]:
        raise OAuthError("這個登入服務不開放自動註冊。請先到該服務的開發者頁面建立應用程式，"
                         f"回呼網址填{redirect_uri}，再把用戶端ID填到這台伺服器的設定。")
    status, answer = _http(meta["registration_endpoint"], context, body={
        "client_name": CLIENT_NAME, "redirect_uris": [redirect_uri], "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"], "token_endpoint_auth_method": "none",  # nosec B105 - a public client, PKCE stands in for a secret
        **({"scope": meta["scope"]} if meta["scope"] else {})})
    if status not in (200, 201) or not answer.get("client_id"):
        raise OAuthError(f"向登入服務註冊失敗（HTTP {status}）：{_why(answer)}")
    return {"client_id": str(answer["client_id"]), "client_secret": str(answer.get("client_secret") or ""),
            "method": str(answer.get("token_endpoint_auth_method") or "")}


def begin(meta: dict[str, Any], client: dict[str, str], redirect_uri: str) -> tuple[str, str, str]:
    """(address to open, state, verifier) for one sign-in."""
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = {"response_type": "code", "client_id": client["client_id"], "redirect_uri": redirect_uri, "state": state,
             "code_challenge": challenge, "code_challenge_method": "S256", "resource": meta["resource"],
             **({"scope": meta["scope"]} if meta["scope"] else {})}
    joiner = "&" if "?" in meta["authorization_endpoint"] else "?"
    return meta["authorization_endpoint"] + joiner + urllib.parse.urlencode(query), state, verifier


def _why(answer: dict[str, Any]) -> str:
    return str(answer.get("error_description") or answer.get("error") or "沒有說明原因")[:200]


def _token_request(grant: dict[str, str], tokens: dict[str, Any], context: ssl.SSLContext | None) -> dict[str, Any]:
    form, headers = {**grant, "resource": tokens["resource"]}, {}
    secret, methods = tokens["client_secret"], tokens["auth_methods"]
    if secret and "client_secret_basic" in methods:
        pair = f"{urllib.parse.quote(tokens['client_id'], safe='')}:{urllib.parse.quote(secret, safe='')}"
        headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
    else:
        form["client_id"] = tokens["client_id"]
        if secret:
            form["client_secret"] = secret
    status, answer = _http(tokens["token_endpoint"], context, form=form, headers=headers)
    if status != 200 or not answer.get("access_token"):
        kind = GrantRefused if answer.get("error") in ("invalid_grant", "invalid_client") else OAuthError
        raise kind(f"登入服務沒有發出權杖（HTTP {status}）：{_why(answer)}")
    if str(answer.get("token_type") or "bearer").lower() != "bearer":
        raise OAuthError("登入服務發出的權杖類型不支援。")
    try:
        expires_at = time.time() + max(60.0, float(answer["expires_in"]))
    except (KeyError, TypeError, ValueError):
        expires_at = None       # unstated: used until the server refuses it
    return {**tokens, "access_token": str(answer["access_token"]), "expires_at": expires_at,
            # A service that does not rotate refresh tokens leaves the field out: the old one stays valid.
            "refresh_token": str(answer.get("refresh_token") or tokens.get("refresh_token") or "")}


def exchange(code: str, verifier: str, redirect_uri: str, meta: dict[str, Any], client: dict[str, str],
             context: ssl.SSLContext | None = None) -> dict[str, Any]:
    """Trade the code from the sign-in page for tokens, with what a later refresh needs."""
    methods = [client["method"]] if client.get("method") else meta["auth_methods"]
    return _token_request({"grant_type": "authorization_code", "code": code, "code_verifier": verifier, "redirect_uri": redirect_uri},
                          {"token_endpoint": meta["token_endpoint"], "resource": meta["resource"], "client_id": client["client_id"],
                           "client_secret": client.get("client_secret") or "", "auth_methods": methods}, context)


def refresh(tokens: dict[str, Any], context: ssl.SSLContext | None = None) -> dict[str, Any]:
    if not tokens.get("refresh_token"):
        raise GrantRefused("登入已經過期。")
    return _token_request({"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]}, tokens, context)
