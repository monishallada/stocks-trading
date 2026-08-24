"""Layered configuration and secret handling.

Load order, lowest precedence first::

    config/base.yaml  ->  config/modes/{mode}.yaml  ->  environment  ->  CLI

Secrets never take part in that stack. They come only from the process
environment (optionally populated from a ``.env`` file) and are held as
:class:`~pydantic.SecretStr`, so a stray ``repr`` or log line cannot leak them.
Putting a credential in a yaml file is therefore not merely discouraged, it has
nowhere to land.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from functools import cache
from pathlib import Path
from typing import Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

__all__ = [
    "AppConfig",
    "ConfigError",
    "DataConfig",
    "LoggingConfig",
    "MissingSecretsError",
    "ModeConfig",
    "PathsConfig",
    "ProjectConfig",
    "Secrets",
    "Settings",
    "get_settings",
    "load_config",
    "parse_cli_overrides",
    "required_secret_names",
    "reset_settings_cache",
    "validate_startup",
]

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_DIR = PROJECT_ROOT / "config"

ENV_PREFIX = "QUANT_"
ENV_NESTED_DELIMITER = "__"
MODE_ENV_VAR = "QUANT_ENGINE_MODE"
FALLBACK_MODE = "backtest"

_NULL_TOKENS = frozenset({"", "null", "none", "~"})
_TRUE_TOKENS = frozenset({"true", "yes", "on"})
_FALSE_TOKENS = frozenset({"false", "no", "off"})


class ConfigError(RuntimeError):
    """Raised when configuration is missing, malformed, or self-contradictory."""


class MissingSecretsError(RuntimeError):
    """Raised at startup when required credentials are absent from the environment.

    Carries only variable *names*. Values are never read, formatted, or logged.
    """

    def __init__(self, mode_name: str, missing: Sequence[str]) -> None:
        self.mode_name = mode_name
        self.missing = tuple(missing)
        listed = "\n".join(f"  - {name}" for name in self.missing)
        super().__init__(
            f"Cannot start in mode {mode_name!r}: "
            f"{len(self.missing)} required environment variable(s) are unset:\n"
            f"{listed}\n\n"
            f"Copy .env.example to .env and fill these in, or export them in your shell. "
            f"Values are never read or printed by this check."
        )


# --------------------------------------------------------------------------- #
# Config models                                                                #
# --------------------------------------------------------------------------- #
class ConfigModel(BaseModel):
    """Base for every config section: frozen, and loud about unknown keys.

    ``extra="forbid"`` turns a typo in a yaml key into a startup failure rather
    than a setting that silently does nothing.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", validate_default=True)


class ProjectConfig(ConfigModel):
    """Identity and calendar settings for the engine as a whole."""

    name: str = Field(min_length=1)
    exchange_timezone: str = Field(min_length=1)


class PathsConfig(ConfigModel):
    """On-disk locations. Relative paths resolve against the project root."""

    artifacts_dir: Path
    logs_dir: Path
    data_dir: Path
    duckdb_path: Path


class DataConfig(ConfigModel):
    """Endpoints and transport policy for external data providers.

    URLs live here because they are not secrets; the keys that authenticate
    against them live in :class:`Secrets`.
    """

    thetadata_base_url: str = Field(min_length=1)
    fmp_base_url: str = Field(min_length=1)
    alpaca_data_base_url: str = Field(min_length=1)
    request_timeout_seconds: float = Field(gt=0)
    max_retries: int = Field(ge=0)
    retry_backoff_seconds: float = Field(gt=0)


class LoggingConfig(ConfigModel):
    """Structured-logging sinks and rotation policy."""

    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
    console_format: Literal["human", "json"]
    file_enabled: bool
    file_name: str = Field(min_length=1)
    max_bytes: int = Field(gt=0)
    backup_count: int = Field(ge=0)
    redact_secrets: bool


class ModeConfig(ConfigModel):
    """Risk, sizing, and contract-selection knobs for one deployment mode.

    A mode changes *only* these numbers. It never changes strategy logic: the
    same alpha engine runs in competition and in live_real, and the difference
    between them is entirely visible in this object.
    """

    mode_name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")

    # --- sizing -----------------------------------------------------------
    kelly_fraction: float = Field(gt=0, le=1.0)
    max_position_pct: float = Field(gt=0, le=1.0)
    max_gross_exposure: float = Field(gt=0, le=10.0)
    max_cluster_exposure_pct: float = Field(gt=0, le=1.0)
    drawdown_halt_pct: float | None = Field(default=None, gt=0, lt=1.0)
    rank_adaptive_sizing: bool

    # --- contract selection ----------------------------------------------
    target_delta: float = Field(gt=0, lt=1.0)
    dte_multiplier: float = Field(gt=0)
    min_dte_exit: int = Field(ge=0)
    max_spread_pct: float = Field(gt=0, le=1.0)
    ladder_strikes: bool

    @model_validator(mode="after")
    def _validate_exposure_hierarchy(self) -> Self:
        if self.max_position_pct > self.max_gross_exposure:
            raise ValueError(
                f"max_position_pct ({self.max_position_pct}) exceeds "
                f"max_gross_exposure ({self.max_gross_exposure}): a single position "
                f"cannot be allowed more than the whole book"
            )
        if self.max_position_pct > self.max_cluster_exposure_pct:
            raise ValueError(
                f"max_position_pct ({self.max_position_pct}) exceeds "
                f"max_cluster_exposure_pct ({self.max_cluster_exposure_pct}): a position "
                f"cannot be allowed more than the correlated bloc that contains it"
            )
        return self


class AppConfig(ConfigModel):
    """The fully resolved, validated configuration for one process."""

    project_root: Path
    project: ProjectConfig
    paths: PathsConfig
    data: DataConfig
    logging: LoggingConfig
    mode: ModeConfig

    def resolve(self, path: Path) -> Path:
        """Resolve a configured path against the project root if it is relative."""
        return path if path.is_absolute() else self.project_root / path

    @property
    def log_file_path(self) -> Path:
        """Absolute path of the rotating JSON log file."""
        return self.resolve(self.paths.logs_dir) / self.logging.file_name


# --------------------------------------------------------------------------- #
# Secrets                                                                      #
# --------------------------------------------------------------------------- #
class Secrets(BaseSettings):
    """Credentials sourced exclusively from the environment or a ``.env`` file.

    Every credential is optional at *load* time so that a backtest can run
    without live-trading keys; :func:`validate_startup` decides what a given
    mode actually requires.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        frozen=True,
        secrets_dir=None,
    )

    alpaca_api_key_id: SecretStr | None = None
    alpaca_secret_key: SecretStr | None = None
    # Not a credential: an endpoint. Kept here because it travels with the keys
    # and differs between paper and live, which is exactly the pairing we want
    # to be impossible to get half-right.
    alpaca_base_url: str | None = None
    thetadata_key: SecretStr | None = None
    fmp_api_key: SecretStr | None = None

    def _raw(self, env_var_name: str) -> str | None:
        value = getattr(self, env_var_name.lower(), None)
        if value is None:
            return None
        return value.get_secret_value() if isinstance(value, SecretStr) else value

    def has(self, env_var_name: str) -> bool:
        """Return whether the credential behind ``env_var_name`` is populated.

        Reads presence only. Blank and whitespace-only values count as missing,
        because an empty ``.env`` line is a common and silent way to half-configure
        a deployment.
        """
        raw = self._raw(env_var_name)
        return bool(raw and raw.strip())

    def reveal(self, env_var_name: str) -> str:
        """Return a credential's value for use in an outbound request.

        The only sanctioned way to read a secret. Never log, format, or store
        the result. Raises if the credential is absent, so a missing key fails
        at the call site rather than sending an unauthenticated request.
        """
        raw = self._raw(env_var_name)
        if not raw or not raw.strip():
            raise MissingSecretsError("unknown", [env_var_name.upper()])
        return raw


# Which environment variables each mode genuinely needs. Backtests read history
# but never reach a broker, so they do not require Alpaca credentials.
_ALPACA_VARS = ("ALPACA_API_KEY_ID", "ALPACA_SECRET_KEY", "ALPACA_BASE_URL")
_HISTORY_VARS = ("THETADATA_KEY", "FMP_API_KEY")
_REQUIRED_SECRETS: dict[str, tuple[str, ...]] = {
    "backtest": _HISTORY_VARS,
    "paper": _ALPACA_VARS + _HISTORY_VARS,
    "competition": _ALPACA_VARS + _HISTORY_VARS,
    "live_real": _ALPACA_VARS + _HISTORY_VARS,
}


def required_secret_names(mode_name: str) -> tuple[str, ...]:
    """Return the environment variable names required to start in ``mode_name``."""
    try:
        return _REQUIRED_SECRETS[mode_name]
    except KeyError:
        raise ConfigError(
            f"unknown mode {mode_name!r}; known modes: {sorted(_REQUIRED_SECRETS)}"
        ) from None


def validate_startup(settings: Settings) -> None:
    """Fail fast if the mode's required credentials are missing.

    Raises :class:`MissingSecretsError` naming the absent variables. It never
    reads, formats, or logs a credential's value -- only whether one is present.
    """
    missing = [
        name for name in required_secret_names(settings.mode_name) if not settings.secrets.has(name)
    ]
    if missing:
        raise MissingSecretsError(settings.mode_name, missing)


class Settings(ConfigModel):
    """Everything a process needs: validated config plus resolved secrets."""

    mode_name: str
    config: AppConfig
    secrets: Secrets


# --------------------------------------------------------------------------- #
# Layered loading                                                              #
# --------------------------------------------------------------------------- #
def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ConfigError(f"config file not found: {path}")
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise ConfigError(f"{path} must contain a yaml mapping, got {type(loaded).__name__}")
    return dict(loaded)


def _deep_merge(base: Mapping[str, Any], overlay: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively overlay ``overlay`` onto ``base``; scalars replace, dicts merge."""
    merged: dict[str, Any] = dict(base)
    for key, value in overlay.items():
        existing = merged.get(key)
        if isinstance(value, Mapping) and isinstance(existing, Mapping):
            merged[key] = _deep_merge(existing, value)
        else:
            merged[key] = value
    return merged


def _coerce_scalar(raw: str) -> Any:
    """Turn an environment/CLI string into the yaml-equivalent scalar."""
    lowered = raw.strip().lower()
    if lowered in _NULL_TOKENS:
        return None
    if lowered in _TRUE_TOKENS:
        return True
    if lowered in _FALSE_TOKENS:
        return False
    return raw


def _assign(target: dict[str, Any], path: Sequence[str], value: Any) -> None:
    cursor = target
    for part in path[:-1]:
        nxt = cursor.setdefault(part, {})
        if not isinstance(nxt, dict):
            raise ConfigError(
                f"override path {'.'.join(path)!r} conflicts with a scalar at {part!r}"
            )
        cursor = nxt
    cursor[path[-1]] = value


def _env_overlay(env: Mapping[str, str]) -> dict[str, Any]:
    """Build a nested overlay from ``QUANT_SECTION__KEY`` environment variables."""
    overlay: dict[str, Any] = {}
    for raw_key, raw_value in env.items():
        if raw_key == MODE_ENV_VAR or not raw_key.startswith(ENV_PREFIX):
            continue
        path = raw_key[len(ENV_PREFIX) :].lower().split(ENV_NESTED_DELIMITER)
        if not all(path):
            raise ConfigError(f"malformed config environment variable: {raw_key}")
        _assign(overlay, path, _coerce_scalar(raw_value))
    return overlay


def _cli_overlay(overrides: Mapping[str, Any]) -> dict[str, Any]:
    """Build a nested overlay from dotted ``section.key`` CLI overrides."""
    overlay: dict[str, Any] = {}
    for dotted, value in overrides.items():
        path = dotted.split(".")
        if not all(path):
            raise ConfigError(f"malformed CLI override key: {dotted!r}")
        _assign(overlay, path, _coerce_scalar(value) if isinstance(value, str) else value)
    return overlay


def parse_cli_overrides(items: Sequence[str]) -> dict[str, str]:
    """Parse ``--set section.key=value`` style strings into a mapping.

    Splits on the first ``=`` only, so values may themselves contain ``=``.
    """
    parsed: dict[str, str] = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key.strip():
            raise ConfigError(f"CLI override must be key=value, got {item!r}")
        parsed[key.strip()] = value
    return parsed


def resolve_mode_name(
    mode: str | None,
    base: Mapping[str, Any],
    env: Mapping[str, str],
) -> str:
    """Pick the active mode: explicit argument, then environment, then base.yaml."""
    if mode:
        return mode
    from_env = env.get(MODE_ENV_VAR, "").strip()
    if from_env:
        return from_env
    from_base = base.get("default_mode")
    if isinstance(from_base, str) and from_base.strip():
        return from_base.strip()
    return FALLBACK_MODE


def load_config(
    mode: str | None = None,
    *,
    config_dir: Path | None = None,
    project_root: Path | None = None,
    env: Mapping[str, str] | None = None,
    cli_overrides: Mapping[str, Any] | None = None,
) -> AppConfig:
    """Load, layer, and validate configuration.

    Args:
        mode: Mode name to load. Falls back to ``QUANT_ENGINE_MODE``, then to
            ``default_mode`` in base.yaml, then to ``backtest``.
        config_dir: Directory holding ``base.yaml`` and ``modes/``.
        project_root: Root that relative configured paths resolve against.
        env: Environment mapping to read overrides from. Defaults to ``os.environ``.
        cli_overrides: Highest-precedence dotted-key overrides.

    Raises:
        ConfigError: if a file is missing, a key is unknown, or the mode file
            disagrees with the requested mode.
    """
    import os

    env = os.environ if env is None else env
    config_dir = config_dir or DEFAULT_CONFIG_DIR
    project_root = project_root or config_dir.parent

    base = _read_yaml(config_dir / "base.yaml")
    mode_name = resolve_mode_name(mode, base, env)
    base.pop("default_mode", None)

    mode_layer = _read_yaml(config_dir / "modes" / f"{mode_name}.yaml")
    declared = mode_layer.get("mode_name")
    if declared != mode_name:
        raise ConfigError(
            f"modes/{mode_name}.yaml declares mode_name={declared!r}, "
            f"which does not match the file it lives in"
        )

    merged = _deep_merge(base, {"mode": mode_layer})
    merged = _deep_merge(merged, _env_overlay(env))
    if cli_overrides:
        merged = _deep_merge(merged, _cli_overlay(cli_overrides))
    merged["project_root"] = project_root

    try:
        return AppConfig.model_validate(merged)
    except Exception as exc:
        raise ConfigError(f"invalid configuration for mode {mode_name!r}: {exc}") from exc


@cache
def get_settings(
    mode: str | None = None,
    *,
    config_dir: Path | None = None,
    env_file: Path | None = None,
) -> Settings:
    """Return the cached :class:`Settings` singleton for this process.

    Cached per argument tuple, so the common no-argument call is a true
    singleton. Tests that mutate the environment must call
    :func:`reset_settings_cache` first.
    """
    config = load_config(mode, config_dir=config_dir)
    resolved_env_file = env_file or (config.project_root / ".env")
    secrets = Secrets(_env_file=resolved_env_file)
    return Settings(mode_name=config.mode.mode_name, config=config, secrets=secrets)


def reset_settings_cache() -> None:
    """Clear the :func:`get_settings` cache. Intended for tests and CLI reloads."""
    get_settings.cache_clear()
