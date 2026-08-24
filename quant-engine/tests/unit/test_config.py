"""Layered configuration loading and mode validation.

Two things are being protected. First, that the layer order really is
base -> mode -> environment -> CLI, since a silently ignored override is worse
than a crash. Second, that a mode file containing economic nonsense -- a
position cap larger than the whole book, a delta target outside (0, 1) -- fails
at load time rather than at 09:31.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.config import (
    AppConfig,
    ConfigError,
    ModeConfig,
    get_settings,
    load_config,
    parse_cli_overrides,
    reset_settings_cache,
)

ALL_MODES = ["backtest", "paper", "competition", "live_real"]

VALID_MODE_FIELDS = {
    "mode_name": "backtest",
    "kelly_fraction": 0.3,
    "max_position_pct": 0.08,
    "max_gross_exposure": 1.0,
    "max_cluster_exposure_pct": 0.25,
    "drawdown_halt_pct": 0.15,
    "rank_adaptive_sizing": False,
    "target_delta": 0.45,
    "dte_multiplier": 4.5,
    "min_dte_exit": 7,
    "max_spread_pct": 0.03,
    "ladder_strikes": False,
}

#: Exactly the fields every mode file must declare.
REQUIRED_MODE_FIELDS = frozenset(VALID_MODE_FIELDS)


@pytest.fixture
def temp_config_dir(config_dir: Path, tmp_path: Path) -> Path:
    """A writable copy of the real config tree, for mutation tests."""
    destination = tmp_path / "config"
    shutil.copytree(config_dir, destination)
    return destination


def _write_mode(config_dir: Path, name: str, **overrides: object) -> None:
    fields = {**VALID_MODE_FIELDS, "mode_name": name, **overrides}
    lines = [f"{key}: {'null' if value is None else value}" for key, value in fields.items()]
    (config_dir / "modes" / f"{name}.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- #
# The shipped mode files                                                       #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("mode", ALL_MODES)
def test_every_shipped_mode_loads(config_dir, mode):
    config = load_config(mode, config_dir=config_dir, env={})
    assert config.mode.mode_name == mode


@pytest.mark.parametrize("mode", ALL_MODES)
def test_mode_files_declare_exactly_the_required_fields(config_dir, mode):
    import yaml

    raw = yaml.safe_load((config_dir / "modes" / f"{mode}.yaml").read_text())
    assert set(raw) == REQUIRED_MODE_FIELDS


def test_competition_mode_is_aggressive(config_dir):
    mode = load_config("competition", config_dir=config_dir, env={}).mode
    assert mode.kelly_fraction == 1.0
    assert mode.max_position_pct == 0.25
    assert mode.max_gross_exposure == 2.0
    assert mode.max_cluster_exposure_pct == 0.30
    assert mode.drawdown_halt_pct is None
    assert mode.rank_adaptive_sizing is True
    assert mode.max_spread_pct == 0.05


def test_live_real_mode_is_conservative(config_dir):
    mode = load_config("live_real", config_dir=config_dir, env={}).mode
    assert mode.kelly_fraction == 0.3
    assert mode.max_position_pct == 0.08
    assert mode.max_gross_exposure == 1.0
    assert mode.drawdown_halt_pct == 0.15
    assert mode.rank_adaptive_sizing is False
    assert mode.max_spread_pct == 0.03


@pytest.mark.parametrize("mode", ALL_MODES)
def test_option_selection_parameters_are_identical_across_modes(config_dir, mode):
    """Modes change risk and sizing only; strike and expiry targeting is strategy."""
    selection = load_config(mode, config_dir=config_dir, env={}).mode
    assert selection.target_delta == 0.45
    assert selection.dte_multiplier == 4.5
    assert selection.min_dte_exit == 7


# --------------------------------------------------------------------------- #
# Layering                                                                     #
# --------------------------------------------------------------------------- #
def test_mode_layer_overrides_base_defaults(config_dir):
    """base.yaml ships a conservative 0.05 position cap; competition raises it."""
    assert load_config("competition", config_dir=config_dir, env={}).mode.max_position_pct == 0.25


def test_base_layer_supplies_non_mode_sections(config_dir):
    config = load_config("backtest", config_dir=config_dir, env={})
    assert config.project.name == "quant-engine"
    assert config.data.thetadata_base_url == "http://127.0.0.1:25510"
    assert config.logging.level == "INFO"


def test_environment_overrides_the_mode_layer(config_dir):
    config = load_config(
        "live_real",
        config_dir=config_dir,
        env={"QUANT_LOGGING__LEVEL": "DEBUG", "QUANT_MODE__KELLY_FRACTION": "0.5"},
    )
    assert config.logging.level == "DEBUG"
    assert config.mode.kelly_fraction == 0.5


def test_cli_overrides_beat_the_environment(config_dir):
    config = load_config(
        "live_real",
        config_dir=config_dir,
        env={"QUANT_MODE__KELLY_FRACTION": "0.5"},
        cli_overrides={"mode.kelly_fraction": "0.9"},
    )
    assert config.mode.kelly_fraction == 0.9


def test_environment_null_token_clears_an_optional_value(config_dir):
    config = load_config(
        "live_real", config_dir=config_dir, env={"QUANT_MODE__DRAWDOWN_HALT_PCT": "null"}
    )
    assert config.mode.drawdown_halt_pct is None


def test_environment_boolean_tokens_are_coerced(config_dir):
    config = load_config(
        "live_real", config_dir=config_dir, env={"QUANT_MODE__LADDER_STRIKES": "true"}
    )
    assert config.mode.ladder_strikes is True


def test_unrelated_environment_variables_are_ignored(config_dir):
    config = load_config("backtest", config_dir=config_dir, env={"PATH": "/usr/bin", "HOME": "/x"})
    assert config.mode.mode_name == "backtest"


def test_parse_cli_overrides_splits_on_the_first_equals():
    assert parse_cli_overrides(["mode.kelly_fraction=0.5", "data.fmp_base_url=https://a?b=c"]) == {
        "mode.kelly_fraction": "0.5",
        "data.fmp_base_url": "https://a?b=c",
    }


@pytest.mark.parametrize("bad", ["no-equals-sign", "=value"])
def test_parse_cli_overrides_rejects_malformed_input(bad):
    with pytest.raises(ConfigError, match="key=value"):
        parse_cli_overrides([bad])


# --------------------------------------------------------------------------- #
# Mode resolution                                                              #
# --------------------------------------------------------------------------- #
def test_mode_defaults_to_base_yaml_when_unspecified(config_dir):
    assert load_config(config_dir=config_dir, env={}).mode.mode_name == "backtest"


def test_environment_selects_the_mode(config_dir):
    config = load_config(config_dir=config_dir, env={"QUANT_ENGINE_MODE": "competition"})
    assert config.mode.mode_name == "competition"


def test_explicit_argument_beats_the_environment(config_dir):
    config = load_config("paper", config_dir=config_dir, env={"QUANT_ENGINE_MODE": "competition"})
    assert config.mode.mode_name == "paper"


def test_missing_mode_file_is_reported_clearly(config_dir):
    with pytest.raises(ConfigError, match="config file not found"):
        load_config("does_not_exist", config_dir=config_dir, env={})


def test_mode_file_must_agree_with_its_filename(temp_config_dir):
    _write_mode(temp_config_dir, "paper", mode_name="competition")
    with pytest.raises(ConfigError, match="does not match the file it lives in"):
        load_config("paper", config_dir=temp_config_dir, env={})


def test_unknown_yaml_key_is_rejected(temp_config_dir):
    _write_mode(temp_config_dir, "backtest")
    path = temp_config_dir / "modes" / "backtest.yaml"
    path.write_text(path.read_text() + "kelly_fractoin: 0.9\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="invalid configuration"):
        load_config("backtest", config_dir=temp_config_dir, env={})


# --------------------------------------------------------------------------- #
# ModeConfig validation                                                        #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("kelly_fraction", -0.1),
        ("kelly_fraction", 0.0),
        ("kelly_fraction", 1.5),
        ("max_position_pct", -0.05),
        ("max_position_pct", 0.0),
        ("max_gross_exposure", -1.0),
        ("max_cluster_exposure_pct", -0.2),
        ("max_spread_pct", -0.01),
        ("dte_multiplier", -4.5),
        ("dte_multiplier", 0.0),
    ],
)
def test_rejects_non_positive_fractions(field, value):
    with pytest.raises(ValidationError):
        ModeConfig(**{**VALID_MODE_FIELDS, field: value})


@pytest.mark.parametrize("target_delta", [-0.1, 0.0, 1.0, 1.5])
def test_rejects_target_delta_outside_the_open_unit_interval(target_delta):
    with pytest.raises(ValidationError):
        ModeConfig(**{**VALID_MODE_FIELDS, "target_delta": target_delta})


def test_accepts_target_delta_inside_the_open_unit_interval():
    assert ModeConfig(**{**VALID_MODE_FIELDS, "target_delta": 0.45}).target_delta == 0.45


@pytest.mark.parametrize("min_dte_exit", [-1, -7])
def test_rejects_negative_exit_floor(min_dte_exit):
    with pytest.raises(ValidationError):
        ModeConfig(**{**VALID_MODE_FIELDS, "min_dte_exit": min_dte_exit})


def test_rejects_position_cap_larger_than_gross_exposure():
    with pytest.raises(ValidationError, match="cannot be allowed more than the whole book"):
        ModeConfig(
            **{
                **VALID_MODE_FIELDS,
                "max_position_pct": 0.9,
                "max_gross_exposure": 0.5,
                "max_cluster_exposure_pct": 0.95,
            }
        )


def test_rejects_position_cap_larger_than_its_cluster_cap():
    with pytest.raises(ValidationError, match="correlated bloc"):
        ModeConfig(
            **{**VALID_MODE_FIELDS, "max_position_pct": 0.4, "max_cluster_exposure_pct": 0.3}
        )


@pytest.mark.parametrize("drawdown_halt_pct", [-0.1, 0.0, 1.0, 2.0])
def test_rejects_impossible_drawdown_halt(drawdown_halt_pct):
    with pytest.raises(ValidationError):
        ModeConfig(**{**VALID_MODE_FIELDS, "drawdown_halt_pct": drawdown_halt_pct})


def test_allows_null_drawdown_halt():
    assert ModeConfig(**{**VALID_MODE_FIELDS, "drawdown_halt_pct": None}).drawdown_halt_pct is None


@pytest.mark.parametrize("mode_name", ["", "Backtest", "live-real", "9lives", "live real"])
def test_rejects_malformed_mode_names(mode_name):
    with pytest.raises(ValidationError):
        ModeConfig(**{**VALID_MODE_FIELDS, "mode_name": mode_name})


def test_mode_config_is_frozen():
    mode = ModeConfig(**VALID_MODE_FIELDS)
    with pytest.raises(ValidationError):
        mode.kelly_fraction = 1.0


# --------------------------------------------------------------------------- #
# Paths and the settings singleton                                             #
# --------------------------------------------------------------------------- #
def test_relative_paths_resolve_against_the_project_root(config_dir, project_root):
    config = load_config("backtest", config_dir=config_dir, env={})
    assert config.log_file_path == project_root / "artifacts/logs/quant-engine.jsonl"


def test_absolute_paths_are_left_alone(config_dir):
    config = load_config("backtest", config_dir=config_dir, env={})
    assert config.resolve(Path("/var/log/x")) == Path("/var/log/x")


def test_get_settings_is_cached(clean_settings_cache):
    assert get_settings("backtest") is get_settings("backtest")


def test_get_settings_distinguishes_modes(clean_settings_cache):
    assert get_settings("backtest") is not get_settings("competition")


def test_reset_settings_cache_forces_a_reload(clean_settings_cache):
    first = get_settings("backtest")
    reset_settings_cache()
    assert get_settings("backtest") is not first


def test_settings_expose_mode_and_config(clean_settings_cache):
    settings = get_settings("competition")
    assert settings.mode_name == "competition"
    assert isinstance(settings.config, AppConfig)
    assert settings.config.mode.kelly_fraction == 1.0
