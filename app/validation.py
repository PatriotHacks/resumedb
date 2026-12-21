"""Shared checks for names and email addresses typed into forms (uploader and admin)."""
from __future__ import annotations

import re

# Deliberately loose: something@something.something, no spaces.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_NAME = 120
MAX_EMAIL = 254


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
