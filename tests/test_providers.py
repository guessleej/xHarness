import io
import json
import urllib.error
import urllib.request

import pytest

from xharness.config import load_config
from xharness.providers import PRESETS, apply_preset, probe_provider


def test_preset_fills_defaults_and_explicit_keys_win():
    merged = apply_preset({"preset": "ollama", "model": "m"})
    assert merged["base_url"] == PRESETS["ollama"]["base_url"] and merged["model"] == "m"
    assert "preset" not in merged and "local" not in merged and "notes" not in merged
    merged = apply_preset({"preset": "openai", "model": "m", "base_url": "https://proxy.example/v1", "api_key_env": "MY_KEY"})
    assert merged["base_url"] == "https://proxy.example/v1" and merged["api_key_env"] == "MY_KEY"
    with pytest.raises(KeyError, match="unknown provider preset"):
        apply_preset({"preset": "nope", "model": "m"})


def test_no_preset_passes_through_known_keys_only():
    merged = apply_preset({"base_url": "http://x/v1", "model": "m", "junk": 1})
    assert merged == {"base_url": "http://x/v1", "model": "m"}


def test_load_config_applies_presets_and_requires_model(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "xharness.toml").write_text('default_provider = "farm"\n[providers.farm]\npreset = "llama-cpp"\nmodel = "taide"\n[providers.cloud]\npreset = "groq"\nmodel = "x"\n', encoding="utf-8")
    config = load_config()
    assert config.provider["base_url"] == "http://127.0.0.1:8080/v1" and config.provider["model"] == "taide"
    assert config.providers["cloud"]["api_key_env"] == "GROQ_API_KEY"
    (tmp_path / "xharness.toml").write_text('[providers.bad]\npreset = "ollama"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="no model"):
        load_config()


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_probe_lists_models_and_reports_failures(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout=None):
        captured["url"] = request.full_url
        captured["auth"] = request.get_header("Authorization")
        return FakeResponse(json.dumps({"data": [{"id": "m1"}, {"id": "m2"}]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("K", "secret")
    result = probe_provider("p", {"base_url": "http://h/v1/", "api_key_env": "K"})
    assert result.ok and result.models == ["m1", "m2"] and captured["url"] == "http://h/v1/models"
    assert captured["auth"] == "Bearer secret"

    def failing(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 401, "nope", hdrs=None, fp=io.BytesIO(b""))

    monkeypatch.setattr(urllib.request, "urlopen", failing)
    result = probe_provider("p", {"base_url": "http://h/v1"})
    assert not result.ok and "401" in result.detail
    assert not probe_provider("p", {"base_url": "file:///etc"}).ok
    assert not probe_provider("p", {}).ok


def test_cli_presets_needs_no_config(tmp_path, monkeypatch, capsys):
    from xharness.cli import main

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("XHARNESS_BASE_URL", raising=False)
    assert main(["providers", "presets"]) == 0
    out = capsys.readouterr().out
    assert "ollama" in out and "hosted" in out and "OPENAI_API_KEY" in out


def test_provider_keys_match_adapter_parameters():
    """A key the adapter takes but the whitelist lacks is silently dropped at load time (1.7.0's extra_body)."""
    import inspect

    from xharness.llm import OpenAIAdapter
    from xharness.providers import PROVIDER_KEYS

    assert PROVIDER_KEYS == set(inspect.signature(OpenAIAdapter.__init__).parameters) - {"self"}


def test_extra_body_from_toml_reaches_the_request(tmp_path, monkeypatch):
    from xharness.llm import OpenAIAdapter

    monkeypatch.chdir(tmp_path)
    (tmp_path / "xharness.toml").write_text(
        '[providers.x]\nbase_url = "http://127.0.0.1:1/v1"\nmodel = "m"\nextra_body = { reasoning_budget_tokens = 1024 }\n',
        encoding="utf-8",
    )
    captured = {}

    def fake_urlopen(request, timeout=None):
        captured["body"] = json.loads(request.data)
        return FakeResponse(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    OpenAIAdapter(**load_config().provider).stream([{"role": "user", "content": "hi"}], [])
    assert captured["body"]["reasoning_budget_tokens"] == 1024


def test_azure_openai_preset_needs_your_resource():
    import pytest
    from xharness.providers import apply_preset
    with pytest.raises(ValueError, match="your own resource"):
        apply_preset({"preset": "azure-openai", "model": "gpt-4o-deploy"})
    merged = apply_preset({"preset": "azure-openai", "model": "gpt-4o-deploy",
                           "base_url": "https://xcloud.openai.azure.com/openai/v1"})
    assert merged == {"base_url": "https://xcloud.openai.azure.com/openai/v1", "api_key_env": "AZURE_OPENAI_API_KEY",
                      "model": "gpt-4o-deploy"}


def test_failed_tests_are_explained():
    from xharness.providers import explain

    assert explain("LLM request failed: 401 Unauthorized {...}").startswith("金鑰不對或已失效（服務回401）")
    assert explain("LLM request failed: 503 Service Unavailable").startswith("服務端出錯（503）")
    assert explain("LLM request failed: cannot reach http://x (refused)").startswith("連不到服務")
