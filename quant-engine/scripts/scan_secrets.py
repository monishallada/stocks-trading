#!/usr/bin/env python3
"""Pre-commit hook: refuse commits that contain credential-shaped strings.

Runs under the *system* interpreter inside a git hook, where the project
virtualenv may not be active, so it imports nothing outside the standard library
beyond ``src.monitoring.patterns`` -- which is itself stdlib-only, and is the
same module the log redactor uses.

Findings are reported as ``path:line: [pattern] masked`` and never print the
matched credential, because a scanner that echoes secrets to a terminal (and
into scrollback, and into CI logs) has simply moved the leak.

Exit codes: ``0`` clean, ``1`` findings, ``2`` usage error.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.monitoring.patterns import ALLOWLIST_PRAGMA, iter_matches, mask

#: Files that legitimately contain the patterns themselves.
SELF_REFERENTIAL = (
    "src/monitoring/patterns.py",
    "scripts/scan_secrets.py",
)

#: Extensions that are never worth scanning as text.
BINARY_SUFFIXES = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".zip", ".gz", ".parquet", ".duckdb", ".so", ".dylib"}
)

MAX_BYTES = 2_000_000


def is_allowlisted_path(path: Path) -> bool:
    """Return whether ``path`` is one of the files that defines the patterns."""
    normalised = path.as_posix()
    return any(normalised.endswith(suffix) for suffix in SELF_REFERENTIAL)


def scan_file(path: Path) -> list[str]:
    """Return one formatted finding per credential-shaped line in ``path``."""
    if path.suffix.lower() in BINARY_SUFFIXES or not path.is_file():
        return []
    if is_allowlisted_path(path):
        return []
    try:
        if path.stat().st_size > MAX_BYTES:
            return []
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return []

    findings: list[str] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if ALLOWLIST_PRAGMA in line:
            continue
        for pattern_name, matched in iter_matches(line):
            findings.append(f"{path}:{lineno}: [{pattern_name}] {mask(matched)}")
    return findings


def main(argv: list[str] | None = None) -> int:
    """Scan the given files; return 1 if any credential-shaped string is found."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("filenames", nargs="*", type=Path, help="files to scan")
    args = parser.parse_args(argv)

    findings: list[str] = []
    for filename in args.filenames:
        findings.extend(scan_file(filename))

    if not findings:
        return 0

    print("BLOCKED: credential-shaped strings detected", file=sys.stderr)
    for finding in findings:
        print(f"  {finding}", file=sys.stderr)
    print(
        "\nSecrets belong in .env (gitignored) and are read via src/config.py::Secrets.\n"
        f"If a match is a genuine false positive, append '# {ALLOWLIST_PRAGMA}' to that line.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
