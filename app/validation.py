"""Shared input limits for every live route (forms and search boxes).

The same numbers are documented in README.md ("Input limits") and enforced by the routes, not only
by helper functions; tests/test_input_limits.py posts over-limit input to each route."""
from __future__ import annotations

import re
import unicodedata

# Deliberately loose: something@something.something, no spaces.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_NAME = 120
MAX_EMAIL = 254
MAX_HEADLINE = 120
MAX_QUERY = 200            # search boxes (library, resume highlight, admin filter): longer input is cut
MAX_FILENAME = 255         # uploaded file names
MAX_TAG = 40               # one candidate tag
MAX_TAGS = 20              # tags on one candidate, and tags in one library filter
MAX_NOTE = 4000            # one recruiter note
MAX_YEARS = 80             # experience filter
MAX_JOB_CHARS = 200_000    # job descriptions (pasted + uploaded text); the engine contract's limit too


def clamp_query(value: str) -> str:
    """A search box value, trimmed and cut to MAX_QUERY characters."""
    return (value or "").strip()[:MAX_QUERY]


def clean_tag(value: str) -> str:
    """One spelling for look-alike input: full-width letters become plain, blanks become single spaces."""
    return " ".join(unicodedata.normalize("NFKC", value or "").split())


def tag_error(tag: str) -> str:
    if not tag:
        return "Enter a tag."
    if len(tag) > MAX_TAG:
        return f"The tag is too long (max {MAX_TAG} characters)."
    if not tag.isprintable():             # includes zero-width characters, which would hide a duplicate
        return "The tag contains characters that can't be shown."
    return ""


def clean_note(value: str) -> str:
    """Note text with plain line breaks and no control characters."""
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", re.sub(r"\r\n?", "\n", value or "")).strip()


def note_error(body: str) -> str:
    if not body:
        return "Write something in the note first."
    if len(body) > MAX_NOTE:
        return f"The note is too long ({len(body):,} characters; the limit is {MAX_NOTE:,})."
    return ""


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
