"""Contact values a resume states in its header, so redaction can remove them everywhere else in the document.

Patterns catch "github.com/synthcoder" at the top of a resume; they can't know that "synthcoder" in a project
line further down is the same person. These helpers read the header once and return the values to look for.
Conservative on purpose: skills, job words and generic mailbox names are never returned, because removing them
would change what the candidate is scored on.
"""
from __future__ import annotations

import re
from typing import List, Optional

from app.data.models import Resume

from .line_breaks import usernames
from .sensitive import (AT_HANDLE_RE, BARE_DOMAIN_RE, HANDLE_RE, HANDLE_SPACED_RE, at_handle_exempt, domain_exempt,
                        drop_invisible, handle_exempt, is_ordinary_word, named_people, shadow)

HEADER_LINES = 12
_EMAIL = re.compile(r"(?<![\w.+-])([\w.+-]+)@[\w-]+(?:\.[\w-]+)+")
_PROFILE_URL = re.compile(r"\b(?:linkedin\.com/(?:in|pub)|(?:github|gitlab|bitbucket|twitter|x|facebook|instagram|medium|"
                          r"behance|dribbble|kaggle|t)\.(?:com|org|net|me))/@?([\w.-]+)", re.I)
_PHONE = re.compile(r"(?<![\w.])(?<!\d[ \t().-])[+(]{0,2}\d(?:[ \t().-]{0,3}\d){8,14}(?!\w|[ \t().-]{0,3}\d)")
_YEAR_RANGE = re.compile(r"(?:19|20)\d\d[ \t.-]{1,3}(?:19|20)\d\d")


def _header(resume: Resume) -> str:
    lines = [line for line in shadow(drop_invisible(resume.text or "")).splitlines() if line.strip()]
    return "\n".join(line[:500] for line in lines[:HEADER_LINES])


def _name_parts(resume: Resume) -> List[str]:
    return [p.lower() for p in re.split(r"[\s,-]+", drop_invisible(resume.candidate_name or "")) if len(p) >= 3]


def _mailboxes(resume: Resume, header: str) -> List[str]:
    return [m.group(1) for m in _EMAIL.finditer(f"{header}\n{resume.email or ''}")]


def contact_values(resume: Resume) -> List[str]:
    """Usernames, personal site names and email user names from the header (and the email on file)."""
    header = _header(resume)
    found = [m.group(1) for m in _PROFILE_URL.finditer(header)] + usernames(header, _PROFILE_URL)
    for rx, exempt in ((HANDLE_RE, handle_exempt), (HANDLE_SPACED_RE, handle_exempt), (AT_HANDLE_RE, at_handle_exempt)):
        found += [m.group("user") for m in rx.finditer(header) if not exempt(m)]
    for m in BARE_DOMAIN_RE.finditer(header):
        labels = m.group().split("/")[0].lower().split(".")
        if not domain_exempt(m) and len(labels) == 2 and labels[0] not in _SITES:
            found.append(labels[0])                                  # jordansynth.dev -> jordansynth
    for box in _mailboxes(resume, header):
        # An all-letters mailbox may be an ordinary word, so it counts only if it contains the person's name.
        if not box.isalpha() or any(p in box.lower() for p in _name_parts(resume)):
            found.append(box)
    out = []
    for value in found:
        value = value.strip("._-#")
        if len(value) >= 4 and not value.isdigit() and not is_ordinary_word(value) and value not in out:
            out.append(value)
    return out


_SITES = {"linkedin", "github", "gitlab", "bitbucket", "twitter", "facebook", "instagram", "medium", "behance", "dribbble",
          "kaggle", "gmail", "outlook", "yahoo", "hotmail", "icloud"}


def header_names(resume: Resume) -> List[str]:
    """Names in the header that belong to the candidate but differ from the name on file: a "Name:" line, or
    a line near the top that is only a name AND shares a word with the name or email on file."""
    header = _header(resume)
    names = [n for line in header.splitlines() if re.match(r"\W*(?:\w+[ \t]+)?(?:sur|fore)?name\b", line, re.I)
             for n in named_people(line)]
    known = _name_parts(resume)
    boxes = " ".join(_mailboxes(resume, header)).lower()
    top = [line.strip() for line in header.splitlines()[:5]]
    top += [f"{a} {b}" for a, b in zip(top, top[1:]) if " " not in a + b]                     # first name and surname in two lines
    for line in top:
        words = line.split()
        if not 2 <= len(words) <= 4 or not all(re.fullmatch(r"[^\W\d_][^\W\d_.'’-]*[.'’\w-]*", w) and w[0].isupper()
                                               and not is_ordinary_word(w) for w in words):
            continue
        if any(len(w) >= 3 and (w.lower() in known or w.lower() in boxes) for w in words):
            names.append(" ".join(words))
    return [n for n in names if n.lower() != (resume.candidate_name or "").lower()]


def phone_pattern(resume: Resume) -> Optional["re.Pattern"]:
    """Matches the header's phone numbers however they are grouped, with or without the country code."""
    tails = []
    for m in _PHONE.finditer(_header(resume) + "\n" + shadow(resume.phone or "")):
        digits = re.sub(r"\D", "", m.group())
        if not _YEAR_RANGE.match(m.group()) and digits[-9:] not in tails:
            tails.append(digits[-9:])
    if not tails:
        return None
    body = "|".join(r"[\s().-]{0,3}".join(t) for t in tails)                    # also over a line break
    return re.compile(rf"(?<!\w)[+(]{{0,2}}(?:\d[\s().-]{{0,3}}){{0,5}}(?:{body})(?!\w)")
