import pytest


@pytest.fixture(autouse=True)
def _models_file(tmp_path, monkeypatch):
    """Keep the developer's own web-added models out of every test."""
    monkeypatch.setenv("XHARNESS_MODELS_FILE", str(tmp_path / "providers.json"))
