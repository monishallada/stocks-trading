"""Credential-shaped string patterns, shared by the log redactor and the commit hook.

Standard library only, and importable without any third-party package, because
``scripts/scan_secrets.py`` runs under the system interpreter inside a git hook
where the project virtualenv may not exist.

One definition, two consumers: if a pattern is good enough to block a commit it
is good enough to strip from a log line, and keeping them in one place means the
two can never drift apart.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Final

__all__ = [
    "ALLOWLIST_PRAGMA",
    "REDACTION_PLACEHOLDER",
    "SECRET_PATTERNS",
    "SENSITIVE_KEY_PATTERN",
    "iter_matches",
    "mask",
    "redact_text",
]

REDACTION_PLACEHOLDER: Final = "***REDACTED***"
ALLOWLIST_PRAGMA: Final = "pragma: allowlist secret"

#: Named credential patterns. Order is irrelevant; every pattern is tried.
SECRET_PATTERNS: Final[dict[str, re.Pattern[str]]] = {
    # Alpaca publishable / account key ids.
    "alpaca_key_id": re.compile(r"\bPK[A-Z0-9]{18,}\b"),
    # Alpaca live and AWS-style access key ids.
    "access_key_id": re.compile(r"\bAK[A-Z0-9]{18,}\b"),
    # ThetaData production tokens.
    "thetadata_token": re.compile(r"\btd1_prod_[a-f0-9]{32}\b"),
    # PEM private key blocks.
    "private_key_block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    # A long hex/base64 blob assigned to a credential-shaped name. This is the
    # catch-all that covers vendors we have not enumerated, including FMP.
    "assigned_credential": re.compile(
        r"""
        \b[A-Za-z0-9_.\-]*
        (?: api[_\-]?key | secret | token | password | passwd
          | access[_\-]?key | credential | authorization )
        [A-Za-z0-9_.\-]*
        \s* [:=] \s*
        ["']?
        (?: Bearer \s+ )?
        (?P<value> [A-Fa-f0-9]{32,} | [A-Za-z0-9+/_\-]{32,}={0,2} )
        ["']?
        """,
        re.IGNORECASE | re.VERBOSE,
    ),
}

#: Log/config keys whose *value* is redacted regardless of what it looks like.
SENSITIVE_KEY_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"(api[_\-]?key|secret|token|password|passwd|credential|authorization|auth[_\-]?header)",
    re.IGNORECASE,
)


def iter_matches(text: str) -> Iterator[tuple[str, str]]:
    """Yield ``(pattern_name, matched_text)`` for every credential-shaped hit."""
    for name, pattern in SECRET_PATTERNS.items():
        for match in pattern.finditer(text):
            yield name, match.group("value") if "value" in match.groupdict() else match.group(0)


def redact_text(text: str) -> str:
    """Replace every credential-shaped substring with :data:`REDACTION_PLACEHOLDER`.

    For patterns that capture a ``value`` group only the credential itself is
    replaced, so ``api_key=<secret>`` stays readable as
    ``api_key=***REDACTED***``.
    """
    redacted = text
    for pattern in SECRET_PATTERNS.values():
        if "value" in (pattern.groupindex or {}):
            redacted = pattern.sub(_replace_value_group, redacted)
        else:
            redacted = pattern.sub(REDACTION_PLACEHOLDER, redacted)
    return redacted


def _replace_value_group(match: re.Match[str]) -> str:
    whole = match.group(0)
    value = match.group("value")
    start = match.start("value") - match.start(0)
    return whole[:start] + REDACTION_PLACEHOLDER + whole[start + len(value) :]


def mask(value: str) -> str:
    """Render a credential for human display without disclosing it."""
    return f"{REDACTION_PLACEHOLDER} ({len(value)} chars)"
