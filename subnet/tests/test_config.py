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


def test_task10_settings_defaults(monkeypatch):
    for k in ("QS_MIN_VALIDATOR_STAKE", "QS_MINER_KINDS_PATH", "QS_MINER_KIND",
              "QS_COPIER_SOURCE_URL", "QS_REFERENCE_SECRET_PATH", "QS_SYBIL_SECRET_PATH"):
        monkeypatch.delenv(k, raising=False)
    s = load_settings("miner")
    assert s.min_validator_stake == 1000
    assert s.miner_kind is None
    assert s.round_seconds == 7200
    assert s.reference_secret_path.endswith("/.bittensor/wallets/reference.secret")
    assert s.sybil_secret_path.endswith("/.bittensor/wallets/sybil.secret")
    assert s.miner_kinds_path.endswith("/.bittensor/wallets/miner_kinds.json")


def test_copier_source_defaults_to_blob_base_url(monkeypatch):
    monkeypatch.delenv("QS_COPIER_SOURCE_URL", raising=False)
    monkeypatch.setenv("BLOB_BASE_URL", "https://abc.public.blob.vercel-storage.com")
    assert load_settings("miner").copier_source_url == "https://abc.public.blob.vercel-storage.com"
    monkeypatch.setenv("QS_COPIER_SOURCE_URL", "http://elsewhere")
    assert load_settings("miner").copier_source_url == "http://elsewhere"


def test_validator_needs_blob_base_url(monkeypatch):
    for k, v in GOOD.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("BLOB_BASE_URL", "https://REPLACE-ME.public.blob.vercel-storage.com")
    with pytest.raises(ConfigError, match="BLOB_BASE_URL"):
        load_settings("validator")


def test_revalidate_ping_settings(monkeypatch):
    for k, v in GOOD.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("QS_WEB_REVALIDATE_URL", raising=False)
    monkeypatch.delenv("QS_REVALIDATE_SECRET", raising=False)
    s = load_settings("validator")
    assert s.web_revalidate_url is None and s.revalidate_secret is None
    monkeypatch.setenv("QS_WEB_REVALIDATE_URL", "https://qs.example/api/revalidate")
    with pytest.raises(ConfigError, match="QS_REVALIDATE_SECRET"):
        load_settings("validator")  # a ping URL without its secret refuses to start
    monkeypatch.setenv("QS_REVALIDATE_SECRET", "REPLACE-ME")
    with pytest.raises(ConfigError, match="QS_REVALIDATE_SECRET"):
        load_settings("validator")
    monkeypatch.setenv("QS_REVALIDATE_SECRET", "x" * 64)
    s = load_settings("validator")
    assert s.web_revalidate_url == "https://qs.example/api/revalidate"
    assert s.revalidate_secret == "x" * 64


@pytest.mark.parametrize("url,ok", [
    ("https://quantsnare.vercel.app/api/revalidate", True),
    ("http://localhost:3000/api/revalidate", True),
    ("http://127.0.0.1:3000/api/revalidate", True),
    ("http://quantsnare.vercel.app/api/revalidate", False),
    ("ftp://quantsnare.vercel.app/api/revalidate", False),
    ("https://", False),
    ("not a url", False),
])
def test_revalidate_url_must_be_https_except_localhost(monkeypatch, url, ok):
    for k, v in GOOD.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("QS_REVALIDATE_SECRET", "x" * 64)
    monkeypatch.setenv("QS_WEB_REVALIDATE_URL", url)
    if ok:
        assert load_settings("validator").web_revalidate_url == url
    else:
        with pytest.raises(ConfigError, match="QS_WEB_REVALIDATE_URL"):
            load_settings("validator")


def test_round_spend_cap_setting(monkeypatch):
    monkeypatch.delenv("QS_ROUND_SPEND_CAP_USD", raising=False)
    assert Settings().round_spend_cap_usd == 0.54
    monkeypatch.setenv("QS_ROUND_SPEND_CAP_USD", "0.4")
    assert Settings().round_spend_cap_usd == 0.4
    monkeypatch.setenv("QS_ROUND_SPEND_CAP_USD", "0")
    with pytest.raises(ValueError):
        Settings()


def test_set_spend_cap_settings(monkeypatch):
    for k in ("QS_ROUND_SPEND_CAP_USD", "QS_SET_SPEND_CAP_USD", "QS_FALLBACK_PRICE_PER_1K_USD"):
        monkeypatch.delenv(k, raising=False)
    s = Settings()
    assert s.set_spend_cap_usd == 0.18
    assert s.fallback_price_per_1k_usd == 0.001  # $1/M: above every listed prompt price
    assert s.max_probed_sets == 3  # floor(0.54 / 0.18)
    monkeypatch.setenv("QS_SET_SPEND_CAP_USD", "0.05")
    assert Settings().max_probed_sets == 10  # floor(0.54 / 0.05)
    monkeypatch.setenv("QS_SET_SPEND_CAP_USD", "0.03")
    monkeypatch.setenv("QS_ROUND_SPEND_CAP_USD", "0.06")
    assert Settings().max_probed_sets == 2  # 0.06 / 0.03 must not floor to 1
    monkeypatch.setenv("QS_SET_SPEND_CAP_USD", "0.2")
    with pytest.raises(ValueError, match="QS_SET_SPEND_CAP_USD"):
        Settings()


def test_health_timeout_setting(monkeypatch):
    monkeypatch.delenv("QS_HEALTH_TIMEOUT_S", raising=False)
    assert Settings().health_timeout_s == 20
    monkeypatch.setenv("QS_HEALTH_TIMEOUT_S", "5.5")
    assert Settings().health_timeout_s == 5.5
    monkeypatch.setenv("QS_HEALTH_TIMEOUT_S", "0")
    with pytest.raises(ValueError):
        Settings()


def test_excluded_clean_providers_default_and_parsing(monkeypatch):
    monkeypatch.delenv("QS_EXCLUDED_CLEAN_PROVIDERS", raising=False)
    s = load_settings("miner")
    assert s.excluded_clean_providers == "wafer/fp8"
    assert s.excluded_clean_slugs == frozenset({"wafer/fp8"})
    monkeypatch.setenv("QS_EXCLUDED_CLEAN_PROVIDERS", " wafer/fp8, odd/fp8 ,,")
    assert load_settings("miner").excluded_clean_slugs == frozenset({"wafer/fp8", "odd/fp8"})
    monkeypatch.setenv("QS_EXCLUDED_CLEAN_PROVIDERS", "")
    assert load_settings("miner").excluded_clean_slugs == frozenset()


def test_startup_grace_is_off_by_default_and_never_negative(monkeypatch):
    monkeypatch.delenv("QS_STARTUP_GRACE_SECONDS", raising=False)
    assert Settings().startup_grace_s == 0
    monkeypatch.setenv("QS_STARTUP_GRACE_SECONDS", "150")
    assert Settings().startup_grace_s == 150
    monkeypatch.setenv("QS_STARTUP_GRACE_SECONDS", "-1")
    with pytest.raises(ValueError, match="QS_STARTUP_GRACE_SECONDS"):
        Settings()
