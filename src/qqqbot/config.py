"""Settings from .env / environment. Paper trading only."""

import os
import tomllib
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


MAX_CONTRACTS = 10
_BOT_KEYS = {"contracts", "kill_switch", "log_dir"}


@dataclass(frozen=True)
class BotConfig:
    contracts: int
    kill_switch: bool = False
    log_dir: Path = Path("logs")


def load_bot_config(path: Path | str = "config.toml") -> BotConfig:
    """Read and validate config.toml. Strict: typos and bad types are errors."""
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"config file not found: {p}")
    try:
        data = tomllib.loads(p.read_text())
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"invalid TOML in {p}: {e}") from e
    unknown = sorted(set(data) - _BOT_KEYS)
    if unknown:
        raise ConfigError(f"unknown config keys in {p}: {unknown}")
    contracts = data.get("contracts")
    if type(contracts) is not int or not 1 <= contracts <= MAX_CONTRACTS:
        raise ConfigError(f"contracts must be a whole number from 1 to {MAX_CONTRACTS}, got {contracts!r}")
    kill = data.get("kill_switch", False)
    if type(kill) is not bool:
        raise ConfigError(f"kill_switch must be true or false, got {kill!r}")
    return BotConfig(contracts=contracts, kill_switch=kill, log_dir=Path(str(data.get("log_dir", "logs"))))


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
