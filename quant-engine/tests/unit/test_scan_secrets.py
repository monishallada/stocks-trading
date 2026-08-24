"""The pre-commit credential scanner.

Every fake credential below is assembled at runtime from fragments, so this
file contains no key-shaped literal and the scanner does not flag its own tests.

The scanner is exercised as a subprocess because that is exactly how git runs
it: system interpreter, no virtualenv, exit code as the contract.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from src.config import PROJECT_ROOT
from src.monitoring.patterns import ALLOWLIST_PRAGMA

SCANNER = PROJECT_ROOT / "scripts" / "scan_secrets.py"

FAKE_ALPACA_KEY = "PK" + "7QWERTYUIOPASDFGHJKL"
FAKE_ACCESS_KEY = "AK" + "IA1B2C3D4E5F6G7H8J9K"
FAKE_THETA_TOKEN = "td1_prod_" + "0123456789abcdef" * 2
FAKE_HEX_CREDENTIAL = "9f8e7d6c5b4a39281706" + "f5e4d3c2b1a09876"
# Split so this file carries no contiguous PEM header of its own.
FAKE_PEM_HEADER = "-----BEGIN RSA PRIVATE" + " KEY-----"


def run_scanner(*paths: Path) -> subprocess.CompletedProcess[str]:
    """Invoke the scanner exactly as the git hook does."""
    return subprocess.run(
        [sys.executable, str(SCANNER), *(str(p) for p in paths)],
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
        check=False,
    )


@pytest.fixture
def write(tmp_path: Path):
    def _write(name: str, content: str) -> Path:
        path = tmp_path / name
        path.write_text(content, encoding="utf-8")
        return path

    return _write


# --------------------------------------------------------------------------- #
# Clean input                                                                  #
# --------------------------------------------------------------------------- #
def test_accepts_a_clean_file(write):
    path = write("clean.py", "TARGET_DELTA = 0.45\nSYMBOL = 'AAPL  240119C00150000'\n")
    result = run_scanner(path)
    assert result.returncode == 0
    assert result.stderr == ""


def test_accepts_no_arguments():
    assert run_scanner().returncode == 0


def test_ignores_paths_that_do_not_exist(tmp_path):
    assert run_scanner(tmp_path / "gone.py").returncode == 0


def test_accepts_the_projects_own_env_example():
    """A regression guard: the template must list names with empty values only."""
    assert run_scanner(PROJECT_ROOT / ".env.example").returncode == 0


def test_accepts_the_projects_own_config_files():
    yaml_files = sorted((PROJECT_ROOT / "config").rglob("*.yaml"))
    assert yaml_files
    assert run_scanner(*yaml_files).returncode == 0


def test_skips_the_files_that_define_the_patterns():
    """Otherwise the scanner would permanently block its own source."""
    assert run_scanner(PROJECT_ROOT / "src/monitoring/patterns.py", SCANNER).returncode == 0


# --------------------------------------------------------------------------- #
# Detection                                                                    #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("name", "content", "pattern"),
    [
        ("alpaca.py", f'KEY_ID = "{FAKE_ALPACA_KEY}"\n', "alpaca_key_id"),
        ("aws.py", f'ACCESS = "{FAKE_ACCESS_KEY}"\n', "access_key_id"),
        ("theta.env", f"THETADATA_KEY={FAKE_THETA_TOKEN}\n", "thetadata_token"),
        ("generic.yaml", f"fmp_api_key: {FAKE_HEX_CREDENTIAL}\n", "assigned_credential"),
        ("id_rsa", f"{FAKE_PEM_HEADER}\nabc\n", "private_key_block"),
    ],
)
def test_blocks_credential_shaped_strings(write, name, content, pattern):
    path = write(name, content)
    result = run_scanner(path)
    assert result.returncode == 1
    assert "BLOCKED" in result.stderr
    assert pattern in result.stderr


def test_reports_the_offending_line_number(write):
    path = write("multi.py", f"a = 1\nb = 2\nkey = '{FAKE_ALPACA_KEY}'\n")
    result = run_scanner(path)
    assert f"{path}:3:" in result.stderr


def test_never_prints_the_credential_it_found(write):
    """A scanner that echoes secrets into CI logs has only moved the leak."""
    path = write("leak.py", f'KEY_ID = "{FAKE_ALPACA_KEY}"\n')
    result = run_scanner(path)
    assert result.returncode == 1
    assert FAKE_ALPACA_KEY not in result.stdout + result.stderr
    assert "22 chars" in result.stderr


def test_blocks_the_whole_commit_when_any_file_is_dirty(write):
    clean = write("clean.py", "x = 1\n")
    dirty = write("dirty.py", f'token = "{FAKE_THETA_TOKEN}"\n')
    result = run_scanner(clean, dirty)
    assert result.returncode == 1
    assert "dirty.py" in result.stderr
    assert "clean.py" not in result.stderr


def test_explains_where_secrets_belong(write):
    path = write("leak.py", f'KEY_ID = "{FAKE_ALPACA_KEY}"\n')
    assert ".env" in run_scanner(path).stderr


# --------------------------------------------------------------------------- #
# Escape hatches                                                               #
# --------------------------------------------------------------------------- #
def test_pragma_suppresses_a_false_positive(write):
    path = write("doc.py", f'EXAMPLE = "{FAKE_ALPACA_KEY}"  # {ALLOWLIST_PRAGMA}\n')
    assert run_scanner(path).returncode == 0


def test_pragma_only_suppresses_its_own_line(write):
    path = write(
        "doc.py",
        f'EXAMPLE = "{FAKE_ALPACA_KEY}"  # {ALLOWLIST_PRAGMA}\nREAL = "{FAKE_ACCESS_KEY}"\n',
    )
    result = run_scanner(path)
    assert result.returncode == 1
    assert "access_key_id" in result.stderr
    assert "alpaca_key_id" not in result.stderr


def test_skips_binary_file_extensions(write):
    path = write("data.parquet", f'KEY_ID = "{FAKE_ALPACA_KEY}"\n')
    assert run_scanner(path).returncode == 0


def test_the_projects_own_source_passes_the_scanner():
    """The repository must be able to commit itself.

    This is the test that catches a key-shaped literal accidentally written into
    a fixture or a doc example -- the failure mode that makes the hook
    unusable and tempts people to pass --no-verify.
    """
    skip = {
        ".venv",
        ".git",
        "artifacts",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
    }
    files = [
        path
        for path in PROJECT_ROOT.rglob("*")
        if path.is_file()
        and not skip & set(path.relative_to(PROJECT_ROOT).parts)
        and path.name != "uv.lock"  # excluded by the hook config too
    ]
    assert len(files) > 30, "expected the scaffold's files to be discovered"
    result = run_scanner(*files)
    assert result.returncode == 0, result.stderr
