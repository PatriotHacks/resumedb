"""Privacy-safe, structured log lines.

Only identifiers, error classes, counts and timings are ever logged. NEVER pass resume text, job
descriptions, names, contact details, keys or an exception's message: `event()` accepts only
numbers, booleans and short identifier-like strings, and replaces anything else with "?".
"""
from __future__ import annotations

import json
import logging
import re
import traceback

logger = logging.getLogger("resumedb")
_SAFE = re.compile(r"[A-Za-z0-9_.:\-]{1,64}")


def _clean(value):
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return value if isinstance(value, str) and _SAFE.fullmatch(value) else "?"


def event(name: str, level: int = logging.WARNING, **fields) -> None:
    record = {"event": _clean(name)}
    record.update({k: _clean(v) for k, v in fields.items() if v is not None})
    logger.log(level, json.dumps(record, sort_keys=True))


def error_type(exc) -> str:
    """The exception's class name (of the original error when one was wrapped). Never its message."""
    cause = getattr(exc, "__context__", None) if exc is not None else None
    target = cause if cause is not None else exc
    return type(target).__name__ if target is not None else None


def error_at(exc) -> str:
    """"file.py:123" of the innermost frame: enough to find a bug, with no data in it."""
    cause = getattr(exc, "__context__", None) or exc
    frames = traceback.extract_tb(getattr(cause, "__traceback__", None))
    return f"{frames[-1].filename.rsplit('/', 1)[-1]}:{frames[-1].lineno}" if frames else None
