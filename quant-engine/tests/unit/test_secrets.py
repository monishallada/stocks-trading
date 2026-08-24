"""Secret loading and the fail-fast startup check.

The load path is deliberately narrow: environment or ``.env``, nothing else.
The most important assertion in this file is the negative one -- that the error
raised when a credential is missing contains its NAME and never its VALUE, since
that message is the one most likely to end up in a CI log or a pasted traceback.
"""

from __future__ import annotations

import pytest

from src.config import (
    ConfigError,
    MissingSecretsError,
    Secrets,
    Settings,
    load_config,
    required_secret_names,
    validate_startup,
)

ALPACA_VARS = ("ALPACA_API_KEY_ID", "ALPACA_SECRET_KEY", "ALPACA_BASE_URL")
HISTORY_VARS = ("THETADATA_KEY", "FMP_API_KEY")


def _settings(config_dir, mode, **secret_values):
    config = load_config(mode, config_dir=config_dir, env={})
    secrets = Secrets(_env_file=None, **secret_values)
    return Settings(mode_name=mode, config=config, secrets=secrets)


# --------------------------------------------------------------------------- #
# Which variables each mode needs                                              #
# --------------------------------------------------------------------------- #
def test_backtest_needs_history_but_not_a_broker():
    assert set(required_secret_names("backtest")) == set(HISTORY_VARS)


@pytest.mark.parametrize("mode", ["paper", "competition", "live_real"])
def test_trading_modes_need_broker_credentials(mode):
    assert set(required_secret_names(mode)) == set(ALPACA_VARS) | set(HISTORY_VARS)


def test_unknown_mode_is_reported_clearly():
    with pytest.raises(ConfigError, match="unknown mode"):
        required_secret_names("not_a_mode")


# --------------------------------------------------------------------------- #
# validate_startup                                                             #
# --------------------------------------------------------------------------- #
def test_passes_when_every_required_variable_is_present(config_dir, no_secret_env):
    settings = _settings(
        config_dir,
        "live_real",
        alpaca_api_key_id="id",
        alpaca_secret_key="sk",
        alpaca_base_url="https://paper-api.alpaca.markets",
        thetadata_key="td",
        fmp_api_key="fmp",
    )
    validate_startup(settings)


def test_names_every_missing_variable(config_dir, no_secret_env):
    settings = _settings(config_dir, "live_real", thetadata_key="td")
    with pytest.raises(MissingSecretsError) as excinfo:
        validate_startup(settings)

    assert set(excinfo.value.missing) == set(ALPACA_VARS) | {"FMP_API_KEY"}
    message = str(excinfo.value)
    for name in excinfo.value.missing:
        assert name in message
    assert "THETADATA_KEY" not in message


def test_error_message_never_contains_a_secret_value(config_dir, no_secret_env):
    """The whole point of the check is that it reads presence, not content."""
    canary = "canary-value-that-must-never-be-printed"
    settings = _settings(config_dir, "live_real", alpaca_api_key_id=canary)
    with pytest.raises(MissingSecretsError) as excinfo:
        validate_startup(settings)
    assert canary not in str(excinfo.value)


def test_error_message_tells_the_user_what_to_do(config_dir, no_secret_env):
    settings = _settings(config_dir, "live_real")
    with pytest.raises(MissingSecretsError, match=r"\.env\.example"):
        validate_startup(settings)


def test_backtest_starts_without_broker_credentials(config_dir, no_secret_env):
    settings = _settings(config_dir, "backtest", thetadata_key="td", fmp_api_key="fmp")
    validate_startup(settings)


def test_blank_and_whitespace_values_count_as_missing(config_dir, no_secret_env):
    settings = _settings(config_dir, "backtest", thetadata_key="   ", fmp_api_key="")
    with pytest.raises(MissingSecretsError) as excinfo:
        validate_startup(settings)
    assert set(excinfo.value.missing) == set(HISTORY_VARS)


# --------------------------------------------------------------------------- #
# Secrets loading                                                              #
# --------------------------------------------------------------------------- #
def test_reads_from_the_environment(monkeypatch, no_secret_env):
    monkeypatch.setenv("FMP_API_KEY", "from-env")
    assert Secrets(_env_file=None).reveal("FMP_API_KEY") == "from-env"


def test_reads_from_a_dotenv_file(tmp_path, no_secret_env):
    env_file = tmp_path / ".env"
    env_file.write_text("THETADATA_KEY=from-file\nFMP_API_KEY=also-from-file\n", encoding="utf-8")
    secrets = Secrets(_env_file=env_file)
    assert secrets.reveal("THETADATA_KEY") == "from-file"
    assert secrets.reveal("FMP_API_KEY") == "also-from-file"


def test_environment_wins_over_the_dotenv_file(tmp_path, monkeypatch, no_secret_env):
    env_file = tmp_path / ".env"
    env_file.write_text("FMP_API_KEY=from-file\n", encoding="utf-8")
    monkeypatch.setenv("FMP_API_KEY", "from-env")
    assert Secrets(_env_file=env_file).reveal("FMP_API_KEY") == "from-env"


def test_all_credentials_are_optional_at_load_time(no_secret_env):
    secrets = Secrets(_env_file=None)
    assert secrets.alpaca_api_key_id is None
    assert secrets.thetadata_key is None


def test_unrelated_environment_variables_are_ignored(monkeypatch, no_secret_env):
    monkeypatch.setenv("SOME_OTHER_KEY", "value")
    assert not hasattr(Secrets(_env_file=None), "some_other_key")


def test_has_reports_presence_without_returning_the_value(no_secret_env):
    secrets = Secrets(_env_file=None, fmp_api_key="value")
    assert secrets.has("FMP_API_KEY") is True
    assert secrets.has("THETADATA_KEY") is False


def test_secrets_are_immutable(no_secret_env):
    secrets = Secrets(_env_file=None, fmp_api_key="value")
    with pytest.raises(Exception, match=r"frozen|immutable"):
        secrets.fmp_api_key = "other"


def test_credentials_are_masked_in_repr(no_secret_env):
    """An accidental print or traceback must not disclose the key."""
    canary = "canary-value-that-must-never-be-printed"
    secrets = Secrets(_env_file=None, fmp_api_key=canary, thetadata_key=canary)
    assert canary not in repr(secrets)
    assert canary not in str(secrets)
    assert canary not in str(secrets.model_dump())


def test_reveal_is_the_only_way_to_read_a_credential(no_secret_env):
    secrets = Secrets(_env_file=None, fmp_api_key="deliberately-distinctive")
    assert secrets.reveal("FMP_API_KEY") == "deliberately-distinctive"
    assert "deliberately-distinctive" not in repr(secrets)


def test_reveal_refuses_a_missing_credential(no_secret_env):
    with pytest.raises(MissingSecretsError, match="FMP_API_KEY"):
        Secrets(_env_file=None).reveal("FMP_API_KEY")


def test_no_credential_appears_in_any_config_file(config_dir):
    """Credentials have nowhere to land in yaml, and this proves none were added."""
    from src.monitoring.patterns import iter_matches

    for path in config_dir.rglob("*.yaml"):
        assert not list(iter_matches(path.read_text(encoding="utf-8"))), path
