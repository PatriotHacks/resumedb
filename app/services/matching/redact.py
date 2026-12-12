"""Remove personal identifiers from resume text before scoring or AI calls.

Matching must ignore who the candidate is. Everything that scores a
candidate (rules or AI) works from a `CandidateProfile`, which is built only
from redacted text plus non-identifying fields (headline, skills, years).
`Resume.candidate_name / email / phone / location` are used here solely to
know what to remove; they are never passed on.

Photos: resumes are stored as extracted plain text (see
app/services/parsing.py), and text extraction drops images, so photos never
reach matching at all.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

from app.data.models import Resume

REDACTED = "[redacted]"

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Phone numbers: 7+ digits with common separators, optional +country code.
PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)\s?|\d{2,4}[\s.-])\d{3}[\s.-]?\d{3,4}(?!\w)")
URL_RE = re.compile(
    r"(?:https?://|www\.)\S+"
    r"|\b(?:linkedin\.com|github\.com|gitlab\.com|twitter\.com|x\.com|facebook\.com|instagram\.com)/\S*",
    re.I)
# Street addresses: a house number, 1-4 Capitalised words and a street suffix
# (e.g. "12 Maple Court, Springfield"). Words must be capitalised so ordinary
# sentences like "5 years on the way" don't match.
STREET_RE = re.compile(
    r"\b\d{1,6}\s+(?:[A-Z][\w'.-]*\s+){1,4}"
    r"(?i:St|Street|Rd|Road|Ave|Avenue|Blvd|Boulevard|Ln|Lane|Dr|Drive|Ct|Court|Way|Pl|Place|"
    r"Sq|Square|Path|Terrace|Ter|Hwy|Highway|Pkwy|Parkway|Cres|Crescent|Close)\b\.?"
    r"(?:,\s*[A-Z][\w'. -]*)?")  # optional ", City"
# Lines like "Address: ..." or "Location: ..." are dropped entirely.
LOCATION_LINE_RE = re.compile(r"^\s*(?:address|location|home|residence)\s*:.*$", re.I | re.M)


def _redact_literal(text: str, value: str) -> str:
    """Remove an exact value (case-insensitive, whole-word) if present."""
    value = (value or "").strip()
    if len(value) < 2:
        return text
    body = r"\s+".join(re.escape(p) for p in value.split())
    return re.sub(rf"(?<!\w){body}(?!\w)", REDACTED, text, flags=re.I)


def redact_text(text: str, names: Optional[List[str]] = None,
                literals: Optional[List[str]] = None) -> str:
    """Generic redaction: emails, URLs, phones, street addresses, plus the given
    names (each part removed as a whole word) and literal values."""
    text = text or ""
    text = EMAIL_RE.sub(REDACTED, text)
    text = URL_RE.sub(REDACTED, text)
    text = LOCATION_LINE_RE.sub(REDACTED, text)
    for value in literals or []:
        text = _redact_literal(text, value)
    text = STREET_RE.sub(REDACTED, text)
    text = PHONE_RE.sub(REDACTED, text)
    for name in names or []:
        text = _redact_literal(text, name)  # full name first
        for part in re.split(r"[\s,]+", name or ""):
            # Each name part on its own (e.g. a surname used later in the text).
            # Hyphenated surnames are also split so "Mbeki" alone is caught.
            for sub in {part, *part.split("-")}:
                if len(sub) >= 2:
                    text = _redact_literal(text, sub)
    return text


def redact_resume(resume: Resume) -> str:
    """The resume's text with its candidate's identity removed."""
    location = resume.location or ""
    # The full location string plus each comma-separated part (street, city…).
    literals = [resume.email, resume.phone, location] + [p for p in location.split(",") if p.strip()]
    return redact_text(resume.text, names=[resume.candidate_name], literals=literals)


@dataclass
class CandidateProfile:
    """What scoring is allowed to see about a candidate. No identity fields."""
    resume_id: str
    text: str                      # redacted resume text
    headline: str = ""             # redacted
    skills: List[str] = field(default_factory=list)
    years_experience: Optional[float] = None


def build_profile(resume: Resume) -> CandidateProfile:
    names = [resume.candidate_name]
    literals = [resume.email, resume.phone, resume.location]
    return CandidateProfile(
        resume_id=resume.id,
        text=redact_resume(resume),
        headline=redact_text(resume.headline, names=names, literals=literals),
        skills=list(resume.skills or []),
        years_experience=resume.years_experience,
    )
