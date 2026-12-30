"""Environment settings. Refuses missing, empty or `.env.example`-equal required secrets."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse, urlsplit

from pydantic import AliasChoices, BeforeValidator, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Role = Literal["validator", "miner"]

# Wallets (and every piece of local state) live here; `.wallets/` is mounted at this path.
WALLETS_DIR = str(Path.home() / ".bittensor" / "wallets")

# The public documents (index.json, rounds/<id>.json) as the site proxies them: `quantsnare
# verify` reads here by default, so it never needs the Blob store origin.
SITE_DATA_URL = "https://quantsnare.vercel.app/data"

# Required settings per role: settings field -> env var name.
REQUIRED_SECRETS: dict[str, dict[str, str]] = {
    "validator": {
        "openrouter_api_key": "OPENROUTER_API_KEY",
        "blob_rw_token": "BLOB_READ_WRITE_TOKEN",
        "blob_base_url": "BLOB_BASE_URL",
    },
    "miner": {},
}

_PLACEHOLDER_MARKER = "REPLACE-ME"


class ConfigError(RuntimeError):
    """A required setting is missing, empty or still the `.env.example` placeholder."""


def _env(name: str) -> AliasChoices:
    return AliasChoices(name)


def _empty_is_false(value):
    """An empty env value (`QS_ALLOW_PRIVATE_AXONS=` copied from .env.example) means off."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return False
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", populate_by_name=True
    )

    network: str = Field("ws://chain:9944", validation_alias=_env("QS_NETWORK"))
    netuid: int = Field(2, validation_alias=_env("QS_NETUID"))
    wallet_name: str = Field("qs-validator", validation_alias=_env("QS_WALLET_NAME"))
    hotkey: str = Field("default", validation_alias=_env("QS_HOTKEY"))
    openrouter_api_key: str | None = Field(None, validation_alias=_env("OPENROUTER_API_KEY"))
    blob_rw_token: str | None = Field(None, validation_alias=_env("BLOB_READ_WRITE_TOKEN"))
    blob_base_url: str | None = Field(None, validation_alias=_env("BLOB_BASE_URL"))
    # verify: where the public documents are read (unset = SITE_DATA_URL, the site proxy)
    verify_base_url: str | None = Field(None, validation_alias=_env("QS_VERIFY_BASE_URL"))
    round_seconds: int = Field(7200, gt=0, validation_alias=_env("QS_ROUND_SECONDS"))
    # validator: wait this long after a start before the first round, so miners booting at the same
    # moment are serving (compose sets 150 for the testnet validator)
    startup_grace_s: int = Field(0, ge=0, validation_alias=_env("QS_STARTUP_GRACE_SECONDS"))
    # validator spend cap (security review L-1). Each unique probe set (identical suites are one
    # set) gets a fixed OpenRouter budget; at most floor(round / set) sets are probed per round,
    # picked by fair rotation when there are more, so the round total never passes the round cap.
    # $0.18 covers a whole reference suite reserved at once (two needles: <= $0.176 at the
    # snapshot prices); measured spend is about $0.025 per round.
    round_spend_cap_usd: float = Field(
        0.54, gt=0, validation_alias=_env("QS_ROUND_SPEND_CAP_USD"))
    set_spend_cap_usd: float = Field(0.18, gt=0, validation_alias=_env("QS_SET_SPEND_CAP_USD"))
    # USD per 1k tokens: every reservation is priced at the higher of this and the top price the
    # registry lists (uniform_prices). $1/M is above every prompt price listed for the 27b
    # ($0.99/M) and every price for the sibling flash model ($0.5/M).
    fallback_price_per_1k_usd: float = Field(
        0.001, gt=0, validation_alias=_env("QS_FALLBACK_PRICE_PER_1K_USD"))
    # validator: per-call timeout of the pre-round provider health check (one max_tokens-1 call
    # per registry endpoint before the plan is drawn; a failing endpoint sits the round out)
    health_timeout_s: float = Field(20, gt=0, validation_alias=_env("QS_HEALTH_TIMEOUT_S"))
    # validator: comma-separated provider slugs taken out of the control AND plant-base pools
    # (both, so a provider's name never hints at its role); they stay eligible as targets and can
    # never be the reference. wafer/fp8 declares fp8 but its output reads as degraded (detector
    # v2 report), so as a control it would be a known-clean label the detector rightly flags.
    excluded_clean_providers: str = Field(
        "wafer/fp8", validation_alias=_env("QS_EXCLUDED_CLEAN_PROVIDERS"))
    # validator: on a public network only globally routable miner axons are dialled (SSRF guard);
    # these exact `ip:port` / `ip:lo-hi` pairs (comma-separated) are dialled even when private,
    # e.g. this host's own demo miners. The private local chain allows any address.
    axon_allow: str = Field("", validation_alias=_env("QS_AXON_ALLOW"))
    # validator: dial private axons too. Explicit opt-in for the private local chain only (its RPC
    # is loopback-only); refused on test and finney (and their public endpoints).
    allow_private_axons: Annotated[bool, BeforeValidator(_empty_is_false)] = Field(
        False, validation_alias=_env("QS_ALLOW_PRIVATE_AXONS"))
    public_ip: str | None = Field(None, validation_alias=_env("QS_PUBLIC_IP"))
    port: int = Field(8091, validation_alias=_env("QS_PORT"))
    # miners: callers need validator_permit and at least this much stake (alpha)
    min_validator_stake: float = Field(1000, validation_alias=_env("QS_MIN_VALIDATOR_STAKE"))
    # validator: hard cap on Blob API calls per rolling 30 days (Hobby plan: 2,000 advanced ops)
    blob_max_writes_30d: int = Field(
        1500, ge=0, validation_alias=_env("QS_BLOB_MAX_WRITES_30D")
    )
    # validator: best-effort POST here after a round's Blob writes (unset = no ping)
    web_revalidate_url: str | None = Field(None, validation_alias=_env("QS_WEB_REVALIDATE_URL"))
    # validator: sent as x-revalidate-secret; required once QS_WEB_REVALIDATE_URL is set
    revalidate_secret: str | None = Field(None, validation_alias=_env("QS_REVALIDATE_SECRET"))
    # validator: JSON {hotkey_ss58: kind} written by scripts/localnet_bootstrap.py
    miner_kinds_path: str = Field(
        f"{WALLETS_DIR}/miner_kinds.json", validation_alias=_env("QS_MINER_KINDS_PATH")
    )
    # miner: strategy kind (reference | always_clean | copier | sybil | lookup)
    miner_kind: str | None = Field(None, validation_alias=_env("QS_MINER_KIND"))
    # miner (copier): public store to replay from; defaults to BLOB_BASE_URL
    copier_source_url: str | None = Field(None, validation_alias=_env("QS_COPIER_SOURCE_URL"))
    # miner: file holding the persistent reference-suite secret (created on first start, 0600)
    reference_secret_path: str = Field(
        f"{WALLETS_DIR}/reference.secret", validation_alias=_env("QS_REFERENCE_SECRET_PATH")
    )
    # miner (sybil): the one secret every Sybil shares; must differ from the reference's
    sybil_secret_path: str = Field(
        f"{WALLETS_DIR}/sybil.secret", validation_alias=_env("QS_SYBIL_SECRET_PATH")
    )

    @model_validator(mode="after")
    def _copier_default(self) -> Settings:
        if not self.copier_source_url:
            self.copier_source_url = self.blob_base_url
        if self.set_spend_cap_usd > self.round_spend_cap_usd:
            raise ValueError("QS_SET_SPEND_CAP_USD must not exceed QS_ROUND_SPEND_CAP_USD")
        from .axon_policy import parse_allow

        parse_allow(self.axon_allow)  # refuse a malformed allowlist at start-up
        if self.allow_private_axons and not is_local_chain_endpoint(self.network):
            raise ValueError("QS_ALLOW_PRIVATE_AXONS is for the private local chain only "
                             "(ws://chain:9944, or ws:// on loopback); it is refused on "
                             f"{self.network!r} (use QS_AXON_ALLOW for own miners)")
        return self

    @property
    def excluded_clean_slugs(self) -> frozenset[str]:
        return frozenset(s.strip() for s in self.excluded_clean_providers.split(",") if s.strip())

    @property
    def max_probed_sets(self) -> int:
        """floor(round cap / set cap), with a tolerance so 0.06 / 0.03 is 2, not 1."""
        return math.floor(self.round_spend_cap_usd / self.set_spend_cap_usd + 1e-9)


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def is_local_chain_endpoint(network: str) -> bool:
    """Allowlist, not a denylist: only the compose chain service `ws://chain:9944`, a plain ws://
    endpoint on loopback (any port), or the SDK name `local` (ws://127.0.0.1:9944). Everything else,
    including test / finney, any other host, a scheme-less host:port or a trailing-dot host, is not
    the private local chain."""
    if network == "local":
        return True
    try:
        u = urlsplit(network)
        host, port = u.hostname, u.port
    except ValueError:
        return False
    if u.scheme != "ws" or u.username or u.password or u.path not in ("", "/") or u.query:
        return False
    return (host == "chain" and port == 9944) or host in _LOOPBACK_HOSTS


def _example_values() -> set[str]:
    """Values in the repo's `.env.example`, found by walking up from this file or the cwd."""
    values: set[str] = set()
    for base in (Path(__file__).resolve(), Path.cwd().resolve()):
        for parent in [base, *base.parents]:
            candidate = parent / ".env.example"
            if candidate.is_file():
                for line in candidate.read_text(encoding="utf-8").splitlines():
                    if "=" in line and not line.lstrip().startswith("#"):
                        v = line.split("=", 1)[1].strip()
                        if v:
                            values.add(v)
                break
    return values


_LOCAL_HTTP_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _check_revalidate_url(url: str) -> None:
    """https only; plain http only for a local web dev server."""
    parsed = urlparse(url.strip())
    ok = bool(parsed.hostname) and (
        parsed.scheme == "https"
        or (parsed.scheme == "http" and parsed.hostname in _LOCAL_HTTP_HOSTS))
    if not ok:
        raise ConfigError("QS_WEB_REVALIDATE_URL must be an https URL (http only for localhost)")


def load_settings(role: Role) -> Settings:
    """Load settings and validate the secrets `role` needs. Never echoes secret values."""
    if role not in REQUIRED_SECRETS:
        raise ConfigError(f"unknown role {role!r}")
    settings = Settings()
    examples = _example_values()
    required = dict(REQUIRED_SECRETS[role])
    if role == "validator" and settings.web_revalidate_url:
        _check_revalidate_url(settings.web_revalidate_url)
        required["revalidate_secret"] = "QS_REVALIDATE_SECRET"
    for field, env_name in required.items():
        value = getattr(settings, field)
        if value is None or not value.strip():
            raise ConfigError(f"{env_name} is required for the {role} role but is missing or empty")
        if value.strip() in examples or _PLACEHOLDER_MARKER in value:
            raise ConfigError(f"{env_name} still has its .env.example placeholder value")
    return settings
