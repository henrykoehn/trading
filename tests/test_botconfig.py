from pathlib import Path

import pytest

from qqqbot.config import MAX_CONTRACTS, BotConfig, ConfigError, load_bot_config


def write(tmp_path, text):
    p = tmp_path / "config.toml"
    p.write_text(text)
    return p


def test_loads_values(tmp_path):
    cfg = load_bot_config(write(tmp_path, 'contracts = 3\nkill_switch = true\nlog_dir = "out"\n'))
    assert cfg == BotConfig(contracts=3, kill_switch=True, log_dir=Path("out"))


def test_defaults_for_optional_keys(tmp_path):
    cfg = load_bot_config(write(tmp_path, "contracts = 1\n"))
    assert cfg.kill_switch is False and cfg.log_dir == Path("logs")


def test_repo_config_file_is_valid():
    assert load_bot_config(Path(__file__).parent.parent / "config.toml").contracts >= 1


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_bot_config(tmp_path / "nope.toml")


@pytest.mark.parametrize("value", ["0", "-1", "1.5", '"2"', "true", str(MAX_CONTRACTS + 1)])
def test_rejects_bad_contracts(tmp_path, value):
    with pytest.raises(ConfigError, match="contracts"):
        load_bot_config(write(tmp_path, f"contracts = {value}\n"))


def test_requires_contracts(tmp_path):
    with pytest.raises(ConfigError, match="contracts"):
        load_bot_config(write(tmp_path, "kill_switch = false\n"))


def test_rejects_non_bool_kill_switch(tmp_path):
    with pytest.raises(ConfigError, match="kill_switch"):
        load_bot_config(write(tmp_path, 'contracts = 1\nkill_switch = "yes"\n'))


def test_rejects_unknown_keys(tmp_path):
    with pytest.raises(ConfigError, match="contrcts"):
        load_bot_config(write(tmp_path, "contracts = 1\ncontrcts = 5\n"))


def test_rejects_invalid_toml(tmp_path):
    with pytest.raises(ConfigError):
        load_bot_config(write(tmp_path, "contracts = = 1\n"))
