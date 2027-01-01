"""The pages for plugins, other machines and common services: who may do what, and what reaches a conversation."""
import base64
import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest
from test_plugins import package
from test_web_continue import answers, app_with, say
from test_web_work import config, home  # noqa: F401 - home is a fixture

from xharness import web
from xharness.web import CSRF_HEADER, INDEX_HTML, make_handler


@pytest.fixture
def site(tmp_path):
    app = app_with(answers("一", "二"), config(auth={"enabled": True}, sessions={"auto_title": False}))
    for name, role in (("root", "admin"), ("amy", "user")):
        app.users.add(name, "a-long-password", role)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, None))
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(who, method, path, body=None):
        link = http.client.HTTPConnection(*server.server_address, timeout=20)
        token = app.users.issue(app.users.profile(who)) if who else ""
        link.request(method, path, json.dumps(body) if body is not None else None,
                     {"Authorization": f"Bearer {token}", "Content-Type": "application/json", CSRF_HEADER: "1"})
        answer = link.getresponse()
        return answer.status, json.loads(answer.read() or "null")

    call.app, call.address = app, server.server_address
    yield call
    server.shutdown()
    server.server_close()


def upload(call, data, who="root"):
    return call(who, "POST", "/api/plugins", {"action": "upload", "name": "h.zip", "data": base64.b64encode(data).decode()})


def test_only_an_administrator_reaches_plugins_and_what_was_done_is_on_record(site):
    for who, status in (("amy", 403), (None, 401)):
        assert site(who, "GET", "/api/plugins")[0] == status
        assert upload(site, package(), who)[0] == status
    assert upload(site, package())[1]["plugin"]["enabled"] is False
    assert site("root", "POST", "/api/plugins", {"action": "enable", "id": "helper"})[0] == 200
    assert upload(site, b"nonsense")[0] == 400
    assert site("root", "POST", "/api/plugins", {"action": "upload", "data": "***"})[0] == 400
    assert site("root", "POST", "/api/plugins", {"action": "nothing"})[0] == 400
    assert site("root", "GET", "/api/plugins")[1]["plugins"][0]["enabled"]
    assert {"plugin-upload", "plugin-enable"} <= {row["action"] for row in site.app.users.audit_tail()}


def test_the_page_cannot_switch_on_code(site):
    upload(site, package(code=True))
    status, answer = site("root", "POST", "/api/plugins", {"action": "enable", "id": "helper"})
    assert status == 400 and "xharness plugin enable helper" in answer["error"]
    assert not site.app.plugin_store.list()[0]["enabled"]


def test_a_plugin_switched_on_reaches_an_open_conversation(site):
    conv = say(site.app, site.app.create(user=site.app.users.profile("amy")), "第一題")
    assert "letter" not in conv.agent.messages[0]["content"]
    upload(site, package())
    site("root", "POST", "/api/plugins", {"action": "enable", "id": "helper"})
    say(site.app, conv, "第二題")
    assert "letter" in conv.agent.messages[0]["content"]


def test_machines_are_opened_by_an_administrator_and_ticked_by_the_named_people(site, monkeypatch):
    machine = {"name": "build", "host": "me@far", "dir": "/srv", "users": ["amy"]}
    assert site("amy", "POST", "/api/machines", {"action": "save", "machine": machine})[0] == 403
    assert site("root", "POST", "/api/machines", {"action": "save", "machine": machine})[0] == 200
    assert site("root", "POST", "/api/machines", {"action": "save", "machine": {**machine, "name": "x", "host": "-oProxyCommand=id"}})[0] == 400
    assert site("amy", "GET", "/api/machines")[1] == {"usable": [{"name": "build", "write": False}], "admin": False, "all": []}
    assert site("root", "GET", "/api/machines")[1]["usable"] == []
    conv = say(site.app, site.app.create(user=site.app.users.profile("amy")), "第一題")
    assert site("amy", "POST", f"/api/conversations/{conv.id}/machines", {"names": ["build"]})[1]["names"] == ["build"]
    assert conv.summary()["machines"] == ["build"] and "/srv" in conv.agent.messages[0]["content"]
    assert app_with().create(conv.session_id, user=site.app.users.profile("amy")).summary()["machines"] == ["build"]

    trusted = []
    monkeypatch.setattr(web, "host_keys", lambda m: {"entry": "far", "lines": [], "known": False, "changed": False,
                                                     "fingerprints": [{"kind": "ED25519", "print": "SHA256:x"}]})
    monkeypatch.setattr(web, "trust_host", lambda m, prints: trusted.append((m.host, prints)))
    for action in ("keys", "trust", "test"):
        assert site("amy", "POST", "/api/machines", {"action": action, "name": "build"})[0] == 403
    keys = site("root", "POST", "/api/machines", {"action": "keys", "name": "build"})[1]
    assert keys["fingerprints"][0]["print"] == "SHA256:x" and "lines" not in keys
    site("root", "POST", "/api/machines", {"action": "trust", "name": "build", "fingerprints": ["SHA256:x"]})
    assert trusted == [("me@far", ["SHA256:x"])]
    assert site("root", "POST", "/api/machines", {"action": "delete", "name": "build"})[0] == 200
    assert conv.summary()["machines"] == []


def test_common_services_are_offered_to_administrators_and_added_without_retyping(site):
    offers = {c["id"]: c for c in site("root", "GET", "/api/mcp")[1]["connectors"]}
    assert site("amy", "GET", "/api/mcp")[1]["connectors"] == []
    assert all(c["url"].startswith("https://") for c in offers.values())
    site.app.mcp_store.save("learn", {k: offers["microsoft-learn"][k] for k in ("url", "label", "auth")}, "root", create=True)
    assert [c["id"] for c in site("root", "GET", "/api/mcp")[1]["connectors"] if c["added"]] == ["microsoft-learn"]
    assert site("amy", "POST", "/api/mcp", {"action": "connect", "name": "linear"})[0] == 403
    assert site("root", "POST", "/api/mcp", {"action": "connect", "name": "github"})[0] == 400    # wants a token first
    assert site("root", "POST", "/api/mcp", {"action": "connect", "name": "unknown"})[0] == 400


def test_tools_that_cannot_be_used_yet_are_not_listed(site):
    assert not {"hand_over", "remote_run"} & {t["name"] for t in site("root", "GET", "/api/tools")[1]["tools"]}


def test_every_element_the_new_pages_use_is_on_the_page():
    for name in ("ssh-list", "ssh-form", "ssh-add", "plg-list", "plg-form", "plg-bar", "plg-up", "plg-src", "plg-file", "mcp-offers",
                 "btn-machines", "adm-ssh", "adm-plg"):
        assert f'id="{name}"' in INDEX_HTML and f"#{name}" in INDEX_HTML or name.startswith(("adm-", "btn-machines"))
