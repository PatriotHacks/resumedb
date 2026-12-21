"""Shared input limits for every live route (forms and search boxes).

The same numbers are documented in README.md ("Input limits") and enforced by the routes, not only
by helper functions; tests/test_input_limits.py posts over-limit input to each route."""
from __future__ import annotations

import re

# Deliberately loose: something@something.something, no spaces.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_NAME = 120
MAX_EMAIL = 254
MAX_HEADLINE = 120
MAX_QUERY = 200            # search boxes (library, resume highlight, admin filter): longer input is cut
MAX_FILENAME = 255         # uploaded file names
MAX_JOB_CHARS = 200_000    # job descriptions (pasted + uploaded text); the engine contract's limit too


def clamp_query(value: str) -> str:
    """A search box value, trimmed and cut to MAX_QUERY characters."""
    return (value or "").strip()[:MAX_QUERY]


def filename_error(filename: str) -> str:
    if filename and len(filename) > MAX_FILENAME:
        return f"The file name is too long (max {MAX_FILENAME} characters). Rename the file and try again."
    return ""


def name_error(name: str, label: str = "Name", required_message: str = "Name is required.") -> str:
    if not name:
        return required_message
    if len(name) > MAX_NAME:
        return f"{label} is too long (max {MAX_NAME} characters)."
    return ""


def email_error(email: str, required_message: str = "Email is required.",
                invalid_message: str = "Please enter a valid email address.") -> str:
    if not email:
        return required_message
    if len(email) > MAX_EMAIL or not EMAIL_RE.match(email):
        return invalid_message
    return ""
