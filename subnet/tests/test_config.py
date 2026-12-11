import pytest

from quantsnare.config import ConfigError, Settings, load_settings

EXAMPLE_OPENROUTER = "sk-or-REPLACE-ME"
GOOD = {
    "OPENROUTER_API_KEY": "sk-or-real-key",
    "BLOB_READ_WRITE_TOKEN": "vercel_blob_rw_real",
    "BLOB_BASE_URL": "https://abc.public.blob.vercel-storage.com",
}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in list(GOOD) + [
        "QS_NETWORK", "QS_NETUID", "QS_WALLET_NAME", "QS_HOTKEY",
        "QS_ROUND_SECONDS", "QS_PUBLIC_IP", "QS_PORT",
    ]:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.chdir("/tmp")  # no stray .env


def test_load_settings_refuses_example_secret(monkeypatch):
    for k, v in GOOD.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("OPENROUTER_API_KEY", EXAMPLE_OPENROUTER)
    with pytest.raises(ConfigError, match="OPENROUTER_API_KEY"):
        load_settings("validator")


def test_load_settings_miner_needs_no_openrouter():
    s = load_settings("miner")
    assert isinstance(s, Settings)
    assert s.openrouter_api_key is None and s.blob_rw_token is None


def test_validator_refuses_missing_and_empty(monkeypatch):
    with pytest.raises(ConfigError, match="OPENROUTER_API_KEY"):
        load_settings("validator")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-real")
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "   ")
    with pytest.raises(ConfigError, match="BLOB_READ_WRITE_TOKEN"):
        load_settings("validator")


def test_validator_loads_with_good_secrets(monkeypatch):
    for k, v in GOOD.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("QS_NETUID", "7")
    s = load_settings("validator")
    assert s.netuid == 7 and s.openrouter_api_key == "sk-or-real-key"
    assert s.blob_rw_token == "vercel_blob_rw_real"
    assert s.round_seconds > 0 and s.port == 8091


def test_error_never_leaks_secret_value(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", EXAMPLE_OPENROUTER)
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "vercel_blob_rw_real")
    with pytest.raises(ConfigError) as e:
        load_settings("validator")
    assert "vercel_blob_rw_real" not in str(e.value)
