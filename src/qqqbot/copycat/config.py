"""copycat.toml: the copycat bot's settings. Strict, like config.toml."""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from qqqbot.config import ConfigError

BERKSHIRE = "0001067983"
_KEYS = {"cik", "invest_fraction", "min_pct", "min_trade", "kill_switch", "log_dir"}


@dataclass(frozen=True)
class CopycatConfig:
    cik: str = BERKSHIRE          # whose 13F to copy
    invest_fraction: float = 0.98  # share of account equity to invest
    min_pct: float = 0.5           # skip holdings under this % of the 13F
    min_trade: float = 10.0        # dollars; smaller differences are left alone
    kill_switch: bool = False      # true: no new orders
    log_dir: Path = Path("logs")


def _number(data: dict, key: str, default: float, ok, rule: str) -> float:
    v = data.get(key, default)
    if type(v) not in (int, float) or not ok(v):
        raise ConfigError(f"{key} must be {rule}, got {v!r}")
    return float(v)


def load_copycat_config(path: Path | str = "copycat.toml") -> CopycatConfig:
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"config file not found: {p}")
    try:
        data = tomllib.loads(p.read_text())
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"invalid TOML in {p}: {e}") from e
    unknown = sorted(set(data) - _KEYS)
    if unknown:
        raise ConfigError(f"unknown config keys in {p}: {unknown}")
    d = CopycatConfig()
    cik = data.get("cik", d.cik)
    if not isinstance(cik, str) or not re.fullmatch(r"\d{1,10}", cik):
        raise ConfigError(f"cik must be the filer's SEC number in quotes, e.g. \"{BERKSHIRE}\", got {cik!r}")
    kill = data.get("kill_switch", d.kill_switch)
    if type(kill) is not bool:
        raise ConfigError(f"kill_switch must be true or false, got {kill!r}")
    return CopycatConfig(
        cik=cik.zfill(10),
        invest_fraction=_number(data, "invest_fraction", d.invest_fraction, lambda v: 0 < v <= 1,
                                "a number above 0 and at most 1"),
        min_pct=_number(data, "min_pct", d.min_pct, lambda v: 0 <= v < 100, "a percent from 0 to under 100"),
        min_trade=_number(data, "min_trade", d.min_trade, lambda v: v >= 1, "at least 1 (dollars)"),
        kill_switch=kill,
        log_dir=Path(str(data.get("log_dir", d.log_dir))),
    )
