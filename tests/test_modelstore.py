import json
import os
import stat
import time

import pytest

from xharness import channels, modelstore
from xharness.config import load_config
from xharness.llm import resolve_key
from xharness.modelstore import ModelError, ModelStore

KEY = "canary-CANARYVALUE-1234"
LOCAL = {"preset": "vllm", "base_url": "http://192.168.10.70:8091/v1", "model": "gemma-4-31b-xvita-zhtw"}
CLOUD = {"preset": "anthropic", "model": "claude-opus-5-5"}


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path))
    monkeypatch.delenv("XHARNESS_CHANNELS_KEY_FILE", raising=False)
    return ModelStore(reserved=["fromtoml"], path=str(tmp_path / "providers.json"))


def test_key_is_sealed_on_disk_and_never_listed(store, tmp_path):
    saved = store.save("claude", CLOUD, "admin1", create=True, key=KEY)
    assert saved["key_set"] and saved["key_last4"] == "1234" and saved["origin"] == "us"
    raw = (tmp_path / "providers.json").read_text()
    assert KEY not in raw and "enc:v1:" in raw
    assert stat.S_IMODE(os.stat(tmp_path / "providers.json").st_mode) == 0o600
    assert KEY not in json.dumps(store.list())
    entry = store.entry("claude")
    assert entry["api"] == "anthropic" and entry["api_key"].startswith("enc:v1:")
    assert resolve_key(entry["api_key"], None) == KEY


def test_channel_ciphertext_does_not_open_as_a_model_key(store):
    with pytest.raises(ModelError):
        modelstore.unseal(channels.encrypt(KEY))


def test_cloud_models_wait_for_the_switch(store):
    store.save("claude", CLOUD, "admin1", create=True, key=KEY)
    store.save("xvita", LOCAL, "admin1", create=True)
    assert set(store.active()) == {"xvita"}
    assert store.list()[0]["blocked"] == "雲端模型尚未開放"
    store.set_settings(cloud_enabled=True)
    assert set(store.active()) == {"claude", "xvita"}
    store.set_enabled("xvita", False)
    assert set(store.active()) == {"claude"}


def test_chinese_models_are_marked_and_refused(store):
    with pytest.raises(ModelError, match="中國"):
        store.save("qwen", {**LOCAL, "model": "Qwen3.8-Flash-Next", "origin": "us"}, "admin1", create=True)
    store.set_settings(deny_origins=[])
    saved = store.save("qwen", {**LOCAL, "model": "Qwen3.8-Flash-Next", "origin": "us"}, "admin1", create=True)
    assert saved["origin"] == "cn"
    store.set_settings(deny_origins=["cn"])
    assert "qwen" not in store.active()


def test_unknown_origin_must_be_chosen(store):
    with pytest.raises(ModelError, match="來源國"):
        store.save("mine", {**LOCAL, "model": "house-model"}, "admin1", create=True)
    assert store.save("mine", {**LOCAL, "model": "house-model", "origin": "tw"}, "admin1", create=True)["origin"] == "tw"


@pytest.mark.parametrize("url, words", [
    ("ftp://x/v1", "http"),
    ("https://user:pw@api.example.com/v1", "帳號密碼"),
    ("https://api.example.com/v1?key=abc", "參數"),
    ("https://YOUR-RESOURCE.openai.azure.com/openai/v1", "範例"),
])
def test_urls_that_would_leak_or_mislead_are_refused(store, url, words):
    with pytest.raises(ModelError, match=words):
        store.save("x", {**LOCAL, "base_url": url}, "admin1", create=True)


def test_names_keys_and_duplicates_are_checked(store):
    with pytest.raises(ModelError, match="小寫"):
        store.save("Bad Name", LOCAL, "admin1", create=True)
    with pytest.raises(ModelError, match="xharness.toml"):
        store.save("fromtoml", LOCAL, "admin1", create=True)
    with pytest.raises(ModelError, match="換行"):
        store.save("x", LOCAL, "admin1", create=True, key="abc\r\nX-Injected: 1")
    store.save("x", LOCAL, "admin1", create=True)
    with pytest.raises(ModelError, match="已經有了"):
        store.save("x", LOCAL, "admin1", create=True)


def test_previous_key_can_be_restored_for_a_day(store, monkeypatch):
    store.save("claude", CLOUD, "admin1", create=True, key=KEY)
    store.record_test("claude", True, 900, "OK")
    changed = store.set_key("claude", "canary-NEWVALUE-9999")
    assert changed["key_last4"] == "9999" and changed["key_restorable_until"] and changed["last_test"] is None
    assert store.restore_key("claude")["key_last4"] == "1234"
    assert resolve_key(store.entry("claude")["api_key"], None) == KEY
    with pytest.raises(ModelError, match="24"):
        store.restore_key("claude")
    store.set_key("claude", "canary-NEWVALUE-9999")
    later = time.time() + modelstore.KEY_GRACE_SECONDS + 1
    monkeypatch.setattr(modelstore.time, "time", lambda: later)
    with pytest.raises(ModelError, match="24"):
        store.restore_key("claude")


def test_editing_keeps_the_key_and_a_changed_endpoint_drops_the_old_test(store):
    store.save("xvita", LOCAL, "admin1", create=True, key="local-key-123456")
    store.record_test("xvita", True, 500, "OK")
    kept = store.save("xvita", {**LOCAL, "label": "正式"}, "admin1", create=False)
    assert kept["key_last4"] == "3456" and kept["last_test"]["ok"]
    moved = store.save("xvita", {**LOCAL, "base_url": "http://192.168.10.70:8086/v1"}, "admin1", create=False)
    assert moved["last_test"] is None and moved["key_set"]


def test_the_config_file_can_pin_the_policies(tmp_path):
    pinned = ModelStore({"cloud_enabled": True, "deny_origins": ["cn", "other"]}, path=str(tmp_path / "p.json"))
    assert pinned.settings()["cloud_enabled"] and pinned.settings()["cloud_locked"]
    with pytest.raises(ModelError, match="設定檔"):
        pinned.set_settings(cloud_enabled=False)
    with pytest.raises(ModelError, match="設定檔"):
        pinned.set_settings(deny_origins=[])


def test_load_config_merges_page_models_after_the_file(tmp_path, monkeypatch, store):
    store.save("xvita", LOCAL, "admin1", create=True)
    monkeypatch.setenv("XHARNESS_MODELS_FILE", store.path)
    toml = tmp_path / "x.toml"
    toml.write_text('default_provider = "fromtoml"\n[providers.fromtoml]\nbase_url = "http://127.0.0.1:8080/v1"\nmodel = "m"\n')
    config = load_config(str(toml))
    assert list(config.providers) == ["fromtoml", "xvita"] and config.managed == {"xvita"}
    (tmp_path / "providers.json").write_text("{broken")
    config = load_config(str(toml))
    assert list(config.providers) == ["fromtoml"] and config.managed == set()


def test_a_page_model_can_be_the_only_model(tmp_path, monkeypatch, store):
    store.save("xvita", LOCAL, "admin1", create=True)
    monkeypatch.setenv("XHARNESS_MODELS_FILE", store.path)
    for name in ("XHARNESS_BASE_URL", "XHARNESS_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    config = load_config()
    assert config.provider_name == "xvita" and config.provider["model"] == LOCAL["model"]


def test_security_check_flags_model_keys_in_the_environment(monkeypatch):
    from xharness import seccheck
    from xharness.config import ResolvedConfig

    monkeypatch.setenv("TEST_VENDOR_KEY", "sk-test")
    config = ResolvedConfig(provider={"base_url": "http://127.0.0.1:1/v1", "model": "m"}, provider_name="vendor",
                            providers={"vendor": {"base_url": "https://api.example.com/v1?key=abc", "model": "m",
                                                  "api_key_env": "TEST_VENDOR_KEY"}})
    items = {item["id"]: item for item in seccheck.run(config)["items"]}
    assert items["model-keys"]["state"] == "warn" and "vendor" in items["model-keys"]["detail"]
    assert items["secret-in-url"]["state"] == "fail" and "vendor" in items["secret-in-url"]["detail"]


def test_a_one_request_server_is_marked_so_members_take_turns(store):
    saved = store.save("engine", {**LOCAL, "parallel": "1"}, "admin1", create=True)
    assert saved["parallel"] == 1 and store.entry("engine")["parallel"] == 1
    assert "parallel" not in store.entry(store.save("other", LOCAL, "admin1", create=True)["name"])
    with pytest.raises(ModelError):
        store.save("bad", {**LOCAL, "parallel": "0"}, "admin1", create=True)


def test_a_thinking_budget_travels_to_the_request(store):
    saved = store.save("engine", {**LOCAL, "thinking_budget": "6144"}, "admin1", create=True)
    entry = store.entry("engine")
    assert saved["thinking_budget"] == 6144 and entry["thinking_budget"] == 6144
    with pytest.raises(ModelError):
        store.save("bad", {**LOCAL, "thinking_budget": "10"}, "admin1", create=True)
    from xharness.llm import make_adapter
    from xharness.providers import PROVIDER_KEYS

    assert make_adapter({k: v for k, v in entry.items() if k in PROVIDER_KEYS}).thinking_budget == 6144
