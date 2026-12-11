"""Environment settings. Refuses missing, empty or `.env.example`-equal required secrets."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

Role = Literal["validator", "miner"]

# Required secrets per role: settings field -> env var name.
REQUIRED_SECRETS: dict[str, dict[str, str]] = {
    "validator": {
        "openrouter_api_key": "OPENROUTER_API_KEY",
        "blob_rw_token": "BLOB_READ_WRITE_TOKEN",
    },
    "miner": {},
}

_PLACEHOLDER_MARKER = "REPLACE-ME"


class ConfigError(RuntimeError):
    """A required setting is missing, empty or still the `.env.example` placeholder."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", populate_by_name=True
    )

    network: str = Field("ws://chain:9944", validation_alias=AliasChoices("QS_NETWORK"))
    netuid: int = Field(2, validation_alias=AliasChoices("QS_NETUID"))
    wallet_name: str = Field("qs-validator", validation_alias=AliasChoices("QS_WALLET_NAME"))
    hotkey: str = Field("default", validation_alias=AliasChoices("QS_HOTKEY"))
    openrouter_api_key: Optional[str] = Field(
        None, validation_alias=AliasChoices("OPENROUTER_API_KEY")
    )
    blob_rw_token: Optional[str] = Field(
        None, validation_alias=AliasChoices("BLOB_READ_WRITE_TOKEN")
    )
    blob_base_url: Optional[str] = Field(None, validation_alias=AliasChoices("BLOB_BASE_URL"))
    round_seconds: int = Field(300, gt=0, validation_alias=AliasChoices("QS_ROUND_SECONDS"))
    public_ip: Optional[str] = Field(None, validation_alias=AliasChoices("QS_PUBLIC_IP"))
    port: int = Field(8091, validation_alias=AliasChoices("QS_PORT"))
    # miner: file holding the persistent reference-suite secret (created on first start, 0600)
    reference_secret_path: Optional[str] = Field(
        None, validation_alias=AliasChoices("QS_REFERENCE_SECRET_PATH")
    )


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


def load_settings(role: Role) -> Settings:
    """Load settings and validate the secrets `role` needs. Never echoes secret values."""
    if role not in REQUIRED_SECRETS:
        raise ConfigError(f"unknown role {role!r}")
    settings = Settings()
    examples = _example_values()
    for field, env_name in REQUIRED_SECRETS[role].items():
        value = getattr(settings, field)
        if value is None or not value.strip():
            raise ConfigError(f"{env_name} is required for the {role} role but is missing or empty")
        if value.strip() in examples or _PLACEHOLDER_MARKER in value:
            raise ConfigError(f"{env_name} still has its .env.example placeholder value")
    return settings
