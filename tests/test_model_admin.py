import dataclasses
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from xharness import web
from xharness.web import WebApp, make_handler

from test_e2e_report import CONFIG as AUTH_CONFIG, Client, factory

KEY = "canary-CANARYVALUE-7777"
LOCAL = {"preset": "vllm", "base_url": "http://192.168.10.70:8091/v1", "model": "gemma-4-31b-xvita-zhtw", "label": "xVITA"}
CLOUD = {"preset": "anthropic", "model": "claude-opus-5-5", "label": "Claude"}


@pytest.fixture()
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path))
    monkeypatch.delenv("XHARNESS_CHANNELS_KEY_FILE", raising=False)
    monkeypatch.setattr(web, "chat_test", lambda entry: (True, "OK", 321))
    config = dataclasses.replace(AUTH_CONFIG, providers={}, managed=set())
    app = WebApp(config, approval_mode="auto", harness_factory=factory)
    app.users.add("admin1", "a-long-password", role="admin")
    app.users.add("teacher1", "a-long-password", role="user")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, None))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    client = Client(httpd.server_address[1])
    yield client, app, tmp_path
    httpd.shutdown()
    httpd.server_close()
    app.dispose()


def picker(client):
    return [row["name"] for row in client.call("GET", "/api/models")[1]["providers"]]


def test_only_admins_manage_models(server):
    client, _, _ = server
    client.sign_in("teacher1", "a-long-password")
    assert client.call("GET", "/api/model-providers")[0] == 403
    assert client.call("POST", "/api/model-providers", {"action": "create", "name": "x", "model": LOCAL})[0] == 403


def test_key_never_leaves_the_server(server):
    client, app, home = server
    client.sign_in("admin1", "a-long-password")
    status, saved = client.call("POST", "/api/model-providers", {"action": "create", "name": "claude", "model": CLOUD, "key": KEY})
    assert status == 200 and saved["key_last4"] == "7777"
    status, page = client.call("GET", "/api/model-providers")
    assert status == 200 and page["models"][0]["name"] == "claude" and page["available"]
    assert KEY not in json.dumps(page) and "enc:v1:" not in json.dumps(page)
    status, tested = client.call("POST", "/api/model-providers", {"action": "test", "name": "claude"})
    assert tested["ok"] and tested["model"]["last_test"]["ms"] == 321
    audit = (home / "access-audit.jsonl").read_text(encoding="utf-8")
    assert "model-create" in audit and "model-test" in audit and KEY not in audit
    assert KEY not in (home / "providers.json").read_text()


def test_cloud_models_reach_people_only_after_the_switch(server):
    client, app, home = server
    client.sign_in("admin1", "a-long-password")
    client.call("POST", "/api/model-providers", {"action": "create", "name": "xvita", "model": LOCAL})
    client.call("POST", "/api/model-providers", {"action": "create", "name": "claude", "model": CLOUD, "key": KEY})
    client.sign_in("teacher1", "a-long-password")
    assert picker(client) == ["xvita"]
    client.sign_in("admin1", "a-long-password")
    status, settings = client.call("POST", "/api/model-providers", {"action": "settings", "cloud_enabled": True})
    assert status == 200 and settings["cloud_enabled"]
    client.sign_in("teacher1", "a-long-password")
    assert picker(client) == ["xvita", "claude"]
    assert "model-settings" in (home / "access-audit.jsonl").read_text(encoding="utf-8")


def test_a_conversation_leaves_a_model_that_was_taken_away(server):
    client, app, _ = server
    client.sign_in("admin1", "a-long-password")
    client.call("POST", "/api/model-providers", {"action": "create", "name": "xvita", "model": LOCAL})
    client.call("POST", "/api/model-providers", {"action": "create", "name": "claude", "model": CLOUD, "key": KEY})
    client.call("POST", "/api/model-providers", {"action": "settings", "cloud_enabled": True})
    admin = app.users.profile("admin1")
    conv = app.create(user=admin, provider="claude")
    assert conv.provider == "claude" and conv.harness.ctx.get("llm").model == "claude-opus-5-5"
    client.call("POST", "/api/model-providers", {"action": "key", "name": "claude", "key": "canary-OTHER-8888"})
    assert conv.harness.ctx.get("llm").api_key == app.config.providers["claude"]["api_key"]
    client.call("POST", "/api/model-providers", {"action": "settings", "cloud_enabled": False})
    assert conv.provider == "fake" and "claude" not in app.config.providers
    assert any(e.get("type") == "model" and "claude" in e.get("note", "") for e in conv.events)


def test_bad_input_is_explained(server):
    client, _, _ = server
    client.sign_in("admin1", "a-long-password")
    status, refused = client.call("POST", "/api/model-providers",
                                  {"action": "create", "name": "q", "model": {**LOCAL, "model": "deepseek-v4-flash"}})
    assert status == 400 and "中國" in refused["error"]
    status, refused = client.call("POST", "/api/model-providers", {"action": "fly"})
    assert status == 400


def test_the_last_model_cannot_be_switched_off(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path))
    config = dataclasses.replace(AUTH_CONFIG, providers={}, managed=set())
    app = WebApp(config, approval_mode="auto", harness_factory=factory)
    app.model_store.save("xvita", LOCAL, "admin1", create=True)
    app.reload_models()
    assert app.models_would_remain(without="xvita")    # the default from the config file still answers
    app.config.provider_name = "xvita"
    assert not app.models_would_remain(without="xvita")
    assert not app.models_would_remain({**app.model_store.settings(), "deny_origins": ["tw"]})
    app.dispose()


def test_the_page_says_when_routing_hides_its_models(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path))
    config = dataclasses.replace(AUTH_CONFIG, providers={}, managed=set(),
                                 routing={"enabled": True, "models": {"fake": {"where": "local"}}})
    app = WebApp(config, approval_mode="auto", harness_factory=factory)
    assert app.model_overview()["routed"] == ["fake"]
    app.dispose()
