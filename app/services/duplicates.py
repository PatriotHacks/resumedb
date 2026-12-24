"""Records that may belong to the same candidate. Only a warning: nothing is merged or changed.

A name alone is never a reason, because different people share names. The phone number is read from the resume
text and can belong to someone else (a referee, a shared line), so a match is "possible", not proof.
"""
from __future__ import annotations

import re
from typing import List, Tuple

from app.data.models import Resume, email_key


def _name(resume: Resume) -> str:
    return " ".join(resume.candidate_name.casefold().split())


def _phone(resume: Resume) -> str:
    digits = re.sub(r"\D", "", resume.phone)
    if len(digits) == 11 and digits.startswith("1"):       # +1 555 010 1234 is 555 010 1234
        digits = digits[1:]
    return digits if len(digits) >= 9 else ""


def _same_contact(resume: Resume, other: Resume) -> bool:
    # Uploads are linked to a person by email, so a shared person means a shared email.
    return (bool(email_key(resume.email)) and email_key(resume.email) == email_key(other.email)
            or bool(resume.person_id) and resume.person_id == other.person_id)


def is_version_of(resume: Resume, other: Resume) -> bool:
    """Same email and name: another version from the same candidate. This is the only rule for that, so a pair
    is never called a version in one place and a possible duplicate in another."""
    return _same_contact(resume, other) and _name(resume) == _name(other)


def is_same_upload(resume: Resume, other: Resume) -> bool:
    """For two records with the same file: were the same details typed? An admin may store a file again to correct them."""
    return is_version_of(resume, other) and resume.headline == other.headline


def possible_duplicates(resume: Resume, others: List[Resume]) -> List[Tuple[Resume, str]]:
    """(record, reason) pairs, in the order of `others`, once per candidate."""
    found = {}
    for other in others:
        if other.id == resume.id or is_version_of(resume, other):
            continue
        if _same_contact(resume, other):
            reason = "same email address, different name"
        elif _phone(resume) and _phone(resume) == _phone(other):
            reason = "same phone number, different email address"
        else:
            continue
        found.setdefault((email_key(other.email), _name(other)), (other, reason))
    return list(found.values())
