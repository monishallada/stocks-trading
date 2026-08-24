"""Layering guard: ``src/`` must never import from ``research/``.

Research code is exploratory, unreviewed, and frequently look-ahead biased. The
moment production code can import it, a notebook's convenience helper can end up
inside a live sizing decision. This is enforced statically by ruff's banned-api
rule and dynamically here, because a lint rule can be silenced with a noqa.
"""

from __future__ import annotations

import ast
import tomllib
from pathlib import Path

import pytest

from src.config import PROJECT_ROOT

pytestmark = pytest.mark.leakage

SRC_ROOT = PROJECT_ROOT / "src"
FORBIDDEN_ROOTS = {"research"}


def _src_modules() -> list[Path]:
    return sorted(SRC_ROOT.rglob("*.py"))


def _imported_roots(tree: ast.AST) -> set[str]:
    """Return the top-level package name of every import in a module."""
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import; cannot escape src/
                continue
            if node.module:
                roots.add(node.module.split(".")[0])
    return roots


def test_there_is_source_to_check():
    """Guard against this whole file passing vacuously."""
    assert len(_src_modules()) >= 10


@pytest.mark.parametrize("module", _src_modules(), ids=lambda p: str(p.relative_to(PROJECT_ROOT)))
def test_src_module_does_not_import_research(module):
    tree = ast.parse(module.read_text(encoding="utf-8"))
    offending = _imported_roots(tree) & FORBIDDEN_ROOTS
    assert not offending, (
        f"{module.relative_to(PROJECT_ROOT)} imports {sorted(offending)}; "
        f"move the shared code into src/ instead"
    )


@pytest.mark.parametrize("module", _src_modules(), ids=lambda p: str(p.relative_to(PROJECT_ROOT)))
def test_src_module_does_not_manipulate_sys_path(module):
    """sys.path surgery would route around the layering rule entirely."""
    source = module.read_text(encoding="utf-8")
    assert "sys.path" not in source, f"{module.relative_to(PROJECT_ROOT)} manipulates sys.path"


def test_ruff_bans_the_import_statically():
    pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    banned = pyproject["tool"]["ruff"]["lint"]["flake8-tidy-imports"]["banned-api"]
    assert "research" in banned
    assert "TID" in pyproject["tool"]["ruff"]["lint"]["select"]


def test_research_directory_exists_and_is_outside_the_package():
    """research/ is deliberately not a package, so it is not importable from src/."""
    research = PROJECT_ROOT / "research"
    assert research.is_dir()
    assert not (research / "__init__.py").exists()
