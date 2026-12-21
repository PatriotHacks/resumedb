"""Is a mention in a resume actually a claim?

"No professional AWS experience" mentions AWS but claims nothing. Skill and
certificate matching must not treat such mentions as evidence, so every
mention is checked against the words around it.

A mention is negated when a negation cue ("no", "not", "never", "without",
"lack of", "haven't used", ...) comes before it in the same clause. Clauses end
at sentence punctuation, line breaks and "but / however / although / except",
so "No AWS experience, but strong Docker" negates AWS only, and a cue after a
mention ("Python, no AWS") never affects it. A trailing "AWS: none" also counts.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional, Pattern

_CUE = re.compile(
    r"\b(?:no|not|never|none|nothing|nor|without|lacks?|lacking|lacked|zero|"
    r"(?:have|has|had|do|does|did|am|is|are|was|were|could|would|can|cannot)n?'?t|cannot|can't|"
    r"unfamiliar|inexperienced|unable)\b", re.I)
# Phrases that contain a cue but don't negate anything.
_NOT_A_CUE = re.compile(
    r"\bnot\s+only\b|\bnot\s+just\b|\bnot\s+limited\s+to\b|\bno\s+longer\b|\bno\s+later\b|"
    r"\bno\s+less\s+than\b|\bno\s+fewer\s+than\b|\bno\s+more\s+than\b|\bnot\s+to\s+mention\b|"
    r"\bnothing\s+but\b|\bno\s+downtime\b|\bzero[-\s]downtime\b|\bzero[-\s]defect|\bno-code\b", re.I)
_CLAUSE_BREAK = re.compile(r"[.;!?\n]|\b(?:but|however|although|though|except|yet|while)\b|—|–\s", re.I)
_TRAILING_NONE = re.compile(r"^\s*(?:[:\-–(]\s*)?(?:none|nil|n/a|no\b|not\b|never\b)", re.I)
_WINDOW = 160


def is_negated(text: str, start: int, end: int) -> bool:
    """True if the mention text[start:end] is negated (see module docstring)."""
    before = text[max(0, start - _WINDOW):start]
    breaks = list(_CLAUSE_BREAK.finditer(before))
    clause = before[breaks[-1].end():] if breaks else before
    clause = _NOT_A_CUE.sub(" ", clause)
    if _CUE.search(clause):
        return True
    return bool(_TRAILING_NONE.match(text[end:end + 24]))


def first_affirmed(pattern: Pattern, text: str) -> Optional["re.Match"]:
    """First match of `pattern` in text that isn't negated, or None."""
    for m in pattern.finditer(text or ""):
        if not is_negated(text, m.start(), m.end()):
            return m
    return None


def mentions(pattern: Pattern, text: str) -> list:
    """All matches of pattern, each paired with whether it is negated: [(match, negated)]."""
    return [(m, is_negated(text, m.start(), m.end())) for m in pattern.finditer(text or "")]
