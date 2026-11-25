"""Settings from .env / environment. Paper trading only."""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    api_key: str = field(repr=False)
    secret_key: str = field(repr=False)
    paper: bool = True


def load_settings(env_file: Path | str = ".env") -> Settings:
    """Real environment variables override values in `env_file`."""
    path = Path(env_file)
    values = {**(dotenv_values(path) if path.exists() else {}), **os.environ}
    key, secret = values.get("ALPACA_API_KEY"), values.get("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise ConfigError(
            "Missing ALPACA_API_KEY / ALPACA_SECRET_KEY. Copy .env.example to .env and fill in your paper keys."
        )
    if str(values.get("ALPACA_PAPER", "true")).strip().lower() not in ("true", "1", "yes"):
        raise ConfigError("Live trading is disabled: set ALPACA_PAPER=true (paper only).")
    return Settings(api_key=key, secret_key=secret, paper=True)
