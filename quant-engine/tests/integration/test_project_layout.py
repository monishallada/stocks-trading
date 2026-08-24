"""The scaffold itself: directory tree, packaging, and secret hygiene on disk.

Layout is load-bearing here. Later phases assume `src/<domain>/` exists and is
importable, and the whole secrets story assumes `.gitignore` and `.env.example`
say exactly what they are supposed to say. These are cheap tests that catch an
expensive class of mistake -- a package silently missing its `__init__.py`, or
`.env` quietly dropping out of `.gitignore`.
"""

from __future__ import annotations

import ast
import tomllib

import pytest

from src.config import PROJECT_ROOT

pytestmark = pytest.mark.integration

SRC_SUBPACKAGES = [
    "data",
    "universe",
    "features",
    "labeling",
    "models",
    "regime",
    "signals",
    "portfolio",
    "execution",
    "risk",
    "options",
    "backtest",
    "validation",
    "monitoring",
]

REQUIRED_DIRECTORIES = [
    "config",
    "config/modes",
    "config/universes",
    "config/strategies",
    "src",
    *(f"src/{name}" for name in SRC_SUBPACKAGES),
    "research",
    "tests",
    "tests/unit",
    "tests/integration",
    "tests/leakage",
    "scripts",
    "docs",
    "docs/adr",
    "artifacts",
]

#: Directories that carry no source of their own and so need a placeholder.
PLACEHOLDER_DIRECTORIES = [
    "config/universes",
    "config/strategies",
    "research",
    "artifacts",
]

REQUIRED_GITIGNORE_ENTRIES = [
    ".env",
    "artifacts/",
    "__pycache__/",
    ".venv/",
    "*.pyc",
    ".pytest_cache/",
    ".mypy_cache/",
    ".ruff_cache/",
]

REQUIRED_ENV_VARS = [
    "ALPACA_API_KEY_ID",
    "ALPACA_SECRET_KEY",
    "ALPACA_BASE_URL",
    "THETADATA_KEY",
    "FMP_API_KEY",
]

REQUIRED_RUNTIME_DEPS = [
    "pandas",
    "numpy",
    "scipy",
    "scikit-learn",
    "lightgbm",
    "duckdb",
    "pyarrow",
    "pydantic",
    "pydantic-settings",
    "python-dotenv",
    "pyyaml",
    "structlog",
    "httpx",
    "tenacity",
]

REQUIRED_DEV_DEPS = ["pytest", "pytest-cov", "hypothesis", "ruff", "mypy", "pre-commit"]

MODE_FILES = ["backtest", "paper", "competition", "live_real"]


@pytest.fixture(scope="module")
def pyproject() -> dict:
    return tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def _requirement_names(specs: list[str]) -> set[str]:
    return {spec.split(">")[0].split("=")[0].split("[")[0].strip().lower() for spec in specs}


# --------------------------------------------------------------------------- #
# Tree                                                                         #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("relative", REQUIRED_DIRECTORIES)
def test_required_directory_exists(relative):
    assert (PROJECT_ROOT / relative).is_dir()


@pytest.mark.parametrize("package", ["", *SRC_SUBPACKAGES])
def test_src_package_is_importable_and_documented(package):
    init = PROJECT_ROOT / "src" / package / "__init__.py"
    assert init.is_file()
    assert ast.get_docstring(ast.parse(init.read_text(encoding="utf-8"))), (
        f"src/{package} has no package docstring"
    )


@pytest.mark.parametrize("relative", PLACEHOLDER_DIRECTORIES)
def test_placeholder_directory_is_tracked(relative):
    assert (PROJECT_ROOT / relative / ".gitkeep").is_file()


def test_no_directory_is_left_empty():
    """Every tracked directory carries content or a .gitkeep, so git preserves it."""
    skip = {".git", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
    for directory in PROJECT_ROOT.rglob("*"):
        if not directory.is_dir() or skip & set(directory.parts):
            continue
        # artifacts/ is generated output and gitignored; only its root is tracked.
        if directory.relative_to(PROJECT_ROOT).parts[:1] == ("artifacts",) and directory != (
            PROJECT_ROOT / "artifacts"
        ):
            continue
        if not any(directory.iterdir()):
            pytest.fail(f"{directory.relative_to(PROJECT_ROOT)} is empty and has no .gitkeep")


# --------------------------------------------------------------------------- #
# Configuration files                                                          #
# --------------------------------------------------------------------------- #
def test_exactly_the_four_modes_are_shipped():
    shipped = sorted(p.stem for p in (PROJECT_ROOT / "config/modes").glob("*.yaml"))
    assert shipped == sorted(MODE_FILES)


def test_base_config_exists():
    assert (PROJECT_ROOT / "config/base.yaml").is_file()


# --------------------------------------------------------------------------- #
# Secret hygiene                                                               #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("entry", REQUIRED_GITIGNORE_ENTRIES)
def test_gitignore_covers_required_entry(entry):
    lines = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert entry in [line.strip() for line in lines]


def test_env_file_is_not_present_in_the_repository():
    """A committed .env is the failure this whole design exists to prevent."""
    env = PROJECT_ROOT / ".env"
    if env.exists():
        gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
        assert ".env" in gitignore


@pytest.mark.parametrize("name", REQUIRED_ENV_VARS)
def test_env_example_declares_variable_with_no_value(name):
    lines = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    assignments = [line for line in lines if line.startswith(f"{name}=")]
    assert assignments == [f"{name}="], f"{name} must be listed with an empty value"


def test_env_example_declares_nothing_else():
    lines = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    declared = [line.split("=")[0] for line in lines if "=" in line and not line.startswith("#")]
    assert sorted(declared) == sorted(REQUIRED_ENV_VARS)


def test_no_yaml_config_declares_a_credential_field():
    """Secrets must have nowhere to land in configuration."""
    import yaml

    for path in (PROJECT_ROOT / "config").rglob("*.yaml"):
        content = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        flat = str(content).lower()
        for forbidden in ("api_key", "secret_key", "_token", "password"):
            assert forbidden not in flat, f"{path} mentions {forbidden}"


# --------------------------------------------------------------------------- #
# Packaging and tooling                                                        #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("dependency", REQUIRED_RUNTIME_DEPS)
def test_runtime_dependency_is_declared(pyproject, dependency):
    assert dependency.lower() in _requirement_names(pyproject["project"]["dependencies"])


@pytest.mark.parametrize("dependency", REQUIRED_DEV_DEPS)
def test_dev_dependency_is_declared(pyproject, dependency):
    assert dependency.lower() in _requirement_names(pyproject["dependency-groups"]["dev"])


def test_project_targets_python_311_or_newer(pyproject):
    assert pyproject["project"]["requires-python"] == ">=3.11"


def test_mypy_runs_strict_over_src(pyproject):
    mypy = pyproject["tool"]["mypy"]
    assert mypy["strict"] is True
    assert mypy["files"] == ["src"]


def test_ruff_is_configured_for_lint_and_format(pyproject):
    ruff = pyproject["tool"]["ruff"]
    assert ruff["target-version"] == "py311"
    assert "ANN" in ruff["lint"]["select"]


def test_pre_commit_config_declares_the_secret_scanner():
    import yaml

    config = yaml.safe_load((PROJECT_ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    hook_ids = {hook["id"] for repo in config["repos"] for hook in repo["hooks"]}
    assert {"secret-scan", "mypy-strict", "ruff-check", "ruff-format"} <= hook_ids


def test_makefile_exposes_the_documented_targets():
    makefile = (PROJECT_ROOT / "Makefile").read_text(encoding="utf-8")
    for target in ("install:", "test:", "lint:", "typecheck:", "all:"):
        assert f"\n{target}" in makefile or makefile.startswith(target)


def test_readme_and_adr_convention_exist():
    assert (PROJECT_ROOT / "README.md").is_file()
    assert (PROJECT_ROOT / "docs/adr/README.md").is_file()
