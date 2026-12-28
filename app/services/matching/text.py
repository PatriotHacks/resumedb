"""Small text helpers shared by requirement extraction and scoring."""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Dict, Iterable, List, Optional, Tuple

from ..negation import first_affirmed, is_negated
from .skills import CERTIFICATIONS, SKILLS

# Characters that count as "part of a word" for whole-word matching. "+" and
# "#" are included so "C" never matches inside "C++" or "C#".
_WORD_CHARS = r"A-Za-z0-9+#"


@lru_cache(maxsize=2048)
def term_pattern(term: str) -> "re.Pattern[str]":
    """Case-insensitive, whole-word regex for a term (spaces match any whitespace)."""
    body = r"\s+".join(re.escape(part) for part in term.strip().split())
    return re.compile(rf"(?<![{_WORD_CHARS}]){body}(?![{_WORD_CHARS}])", re.IGNORECASE)


def find_any(text: str, terms: Iterable[str]) -> Optional[re.Match]:
    """First match of any of the terms in text, or None."""
    for term in terms:
        if term:
            m = term_pattern(term).search(text)
            if m:
                return m
    return None


def find_affirmed(text: str, terms: Iterable[str]) -> Optional[re.Match]:
    """Like find_any, but skips mentions that are negated ("No AWS experience")."""
    for term in terms:
        if term:
            m = first_affirmed(term_pattern(term), text)
            if m:
                return m
    return None


def only_negated(text: str, terms: Iterable[str]) -> bool:
    """True if the terms appear in the text but every mention is negated."""
    seen = False
    for term in terms:
        if term:
            for m in term_pattern(term).finditer(text or ""):
                seen = True
                if not is_negated(text, m.start(), m.end()):
                    return False
    return seen


def snippet(text: str, match: re.Match, width: int = 45) -> str:
    """A short, single-line excerpt around a regex match, of whole words. What redaction took out shows as "…": the text
    given here is already redacted, and this only shows less of it."""
    start = max(0, match.start() - width)
    end = min(len(text), match.end() + width)
    while 0 < start < match.start() and not text[start - 1].isspace():
        start += 1
    while match.end() < end < len(text) and not text[end].isspace():
        end -= 1
    s = " ".join(text[start:end].replace("[redacted]", "…").split())
    s = re.sub(r"…(?:\s*…)+", "…", s).strip("… ")
    return ("…" if start > 0 else "") + s + ("…" if end < len(text) else "")


def _index(table: Dict[str, List[str]]) -> Dict[str, str]:
    idx = {}
    for canonical, aliases in table.items():
        idx[canonical.lower()] = canonical
        for a in aliases:
            idx.setdefault(a.lower(), canonical)
    return idx


# "Go" is too common an English word to be a dictionary alias (it would match
# everywhere), but as a capitalised skill name it means the language.
_CASE_SENSITIVE_ALIASES = {"Go": "Golang"}


def canonical_skill(name: str) -> str:
    """Dictionary name for a skill (e.g. "postgres" -> "PostgreSQL"); unknown names pass through."""
    name = name.strip()
    return _CASE_SENSITIVE_ALIASES.get(name) or _index(SKILLS).get(name.lower(), name)


# The language Go, found only where it is clearly meant: "Go programming",
# "written in Go", "Languages: Python, Go, Rust". Case-sensitive.
GO_LANGUAGE_RE = re.compile(
    r"(?<![A-Za-z0-9+#.])Go\s+(?:programming|language|developer|engineer|backend|services?|microservices?)\b"
    r"|\b(?:written in|built in|developed in|using|in)\s+Go(?=\s*(?:[,.;)/]|and\b|or\b|$))"
    r"|[,:/(]\s*Go\s*(?=[,;/)]|$)",
    re.M)


# ---- Cleaning pasted job descriptions ---------------------------------------

_MD_LINK = re.compile(r"\[([^\]\n]+)\]\(\s*(?:https?://|www\.)[^)\s]*\s*\)")
_CITATION = re.compile(r"\[\^?\d{1,3}\](?:\s*\(\s*(?:https?://|www\.)[^)\n]*\))?")
_PAREN_URL = re.compile(r"\(\s*(?:https?://|www\.)[^)\n]*\)")
_BARE_URL = re.compile(r"(?:https?://|www\.)[^\s)\]>]+", re.I)


def clean_job_text(text: str) -> str:
    """Drop citation markers and links from a pasted job description.

    "[1]", "[2] (https://example.com/page)", "[text](https://...)" and bare
    URLs carry no requirements, but their words (a URL with "java" or "go" in
    it) could otherwise be read as skills. Markdown link text is kept."""
    text = text or ""
    text = _MD_LINK.sub(r"\1", text)
    text = _CITATION.sub("", text)
    text = _PAREN_URL.sub("", text)
    text = _BARE_URL.sub("", text)
    text = re.sub(r"[ \t]{2,}", " ", text)            # first, so the next step never rescans a long run
    text = re.sub(r"(?i)[ \t]+([,;:]|\.(?!net\b))", r"\1", text)      # "word ." left behind by a removed marker, not " .NET"
    return re.sub(r"[ \t]+(?=\n|$)", "", text)


def skill_aliases(name: str) -> List[str]:
    """All spellings that count as this skill (just the name itself if not in the dictionary)."""
    canonical = canonical_skill(name)
    return [canonical] + SKILLS.get(canonical, [])


def canonical_cert(name: str) -> str:
    return _index(CERTIFICATIONS).get(name.strip().lower(), name.strip())


def cert_aliases(name: str) -> List[str]:
    canonical = canonical_cert(name)
    return [canonical] + CERTIFICATIONS.get(canonical, [])


def find_terms(text: str, table: Dict[str, List[str]]) -> List[str]:
    """Canonical names from `table` that occur (whole-word) in text, in table order."""
    return [name for name, aliases in table.items() if find_any(text, [name] + aliases)]


# ---- Education -------------------------------------------------------------

EDUCATION_LEVELS = {1: "Bachelor's degree", 2: "Master's degree", 3: "PhD"}

# (level, pattern). Abbreviations are case-sensitive to avoid matching ordinary words.
_DEGREE_PATTERNS: List[Tuple[int, "re.Pattern[str]"]] = [
    (3, re.compile(r"\b(ph\.?\s?d|doctorate|doctoral)\b", re.I)),
    (2, re.compile(r"\bmaster'?s?\b|\bmba\b|\bmsc\b", re.I)),
    (2, re.compile(r"\bM\.S\.?|\bM\.Sc\b|\bM\.Eng\b|\bMEng\b|\bM\.A\.")),
    (1, re.compile(r"\bbachelor'?s?\b|\bbsc\b|\bundergraduate degree\b", re.I)),
    (1, re.compile(r"\bB\.S\.?|\bB\.A\.|\bB\.Sc\b|\bBEng\b|\bB\.Eng\b|\bBS\b|\bBA\b")),
]
# A bare "degree in X" with no level is treated as a bachelor's.
_GENERIC_DEGREE = re.compile(r"\bdegree\b", re.I)


def education_level(text: str, allow_generic: bool = False, affirmed: bool = False) -> int:
    """Highest degree level mentioned: 0 none, 1 bachelor, 2 master, 3 PhD.
    With affirmed=True, negated mentions ("no bachelor's degree") are ignored
    (used on resumes; job descriptions are read as written)."""
    find = (lambda pat: first_affirmed(pat, text)) if affirmed else (lambda pat: pat.search(text))
    best = 0
    for level, pat in _DEGREE_PATTERNS:
        if level > best and find(pat):
            best = level
    if not best and allow_generic and find(_GENERIC_DEGREE):
        best = 1
    return best


# ---- Years -----------------------------------------------------------------

_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                 "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15}
_NUM = r"(\d{1,2}(?:\.\d+)?|" + "|".join(_NUMBER_WORDS) + r")"
# "5+ years", "5 plus years", "3-5 years", "3 to 5 yrs", "five years"
YEARS_RE = re.compile(
    _NUM + r"\s*(?:\+|plus)?\s*(?:(?:-|–|to)\s*\d{1,2}\s*)?\+?\s*(?:years?|yrs?)\b", re.I)
# Stricter version for resumes: must be followed by "experience".
YEARS_EXPERIENCE_RE = re.compile(
    _NUM + r"\s*\+?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:\w+\s+){0,2}?experience", re.I)


def to_number(s: str) -> float:
    return float(_NUMBER_WORDS.get(s.lower(), s))
