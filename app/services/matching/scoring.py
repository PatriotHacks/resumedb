"""Rule-based scoring of one candidate against weighted job requirements.

Each requirement gets a credit from 0 to 1 plus a short reason. The score is
the weighted share of requirements met:

    score = 100 x sum(weight x credit) / sum(weight)

Scoring only ever sees a redacted `CandidateProfile` (no name, contact
details or address), so identity can't influence the result.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .redact import CandidateProfile
from .requirements import DEV_ROLE_WORDS, Requirement, skill_spec
from .titles import role_fit
from .skills import IMPLIES
from ..negation import first_affirmed, is_negated
from ..resume_fields import resume_sections, section_kinds, unwrap, years_text
from .text import (EDUCATION_LEVELS, GO_LANGUAGE_RE, YEARS_EXPERIENCE_RE, canonical_skill,
                   cert_aliases, education_level, find_affirmed, find_any, only_negated, skill_aliases, snippet,
                   term_pattern, to_number)

# A requirement counts as "met" (✓) at or above this credit; below it but
# above zero it is shown as partially met.
FULL_CREDIT = 0.999

# "...or equivalent practical experience" stands in for a missing degree when the
# candidate shows at least this many years of experience.
EQUIVALENT_EXPERIENCE_YEARS = 2


@dataclass
class Reason:
    requirement: str        # requirement label, e.g. "Python"
    detail: str             # short evidence or what's missing
    credit: float           # 0..1
    importance: str         # "must" | "nice" | "" if a replacement engine doesn't say

    @property
    def partial(self) -> bool:
        return 0 < self.credit < FULL_CREDIT


def whole_score(raw: float) -> int:
    """Whole-number copy of a score, rounded half up, but never 100 unless the score really is 100."""
    value = int(raw + 0.5)
    return 99 if value >= 100 and raw < 100 else value


@dataclass
class CandidateMatch:
    resume_id: str
    score: int                                  # 0-100, rounded for display
    raw_score: float                            # unrounded, used for ranking
    met: List[Reason] = field(default_factory=list)       # full or partial credit
    missing: List[Reason] = field(default_factory=list)   # no credit
    must_met: int = 0                           # must-haves fully met (tie-breaker)
    # Display-only fields, filled in AFTER scoring for the recruiter's
    # convenience. They are never read by scoring.
    candidate_name: str = ""
    headline: str = ""
    rank: int = 0
    note: str = ""      # shown with the result, e.g. why the AI wasn't used for this resume
    source: str = "rules"   # "ai" or "rules" (built-in engine), "engine" (any other engine)
    source_label: str = ""  # the badge text on the result card, e.g. "Scored by AI"
    tier: str = ""          # scoring-method group on the page ("ai", "rules", "engine", "local")
    score_kind: str = ""    # what scale the score is on, e.g. "AI score" (scores of different kinds don't compare)

    @property
    def display_score(self) -> str:
        """The score as shown, to at most two decimal places with trailing zeros dropped ("72.25",
        "72.5", "88"). Never rounded to a whole number, so a valid fractional score is shown as
        given, a 0.4 is not shown as 0 and 99.999 is not shown as 100."""
        value = round(float(self.raw_score), 2)
        if value == 0 and self.raw_score > 0:
            return "<0.01"
        if value >= 100 and self.raw_score < 100:
            value = 99.99
        return f"{value:.2f}".rstrip("0").rstrip(".")

    @property
    def meter_value(self) -> float:
        value = round(max(0.0, min(100.0, float(self.raw_score))), 2)
        return 99.99 if value >= 100 and self.raw_score < 100 else value


# ---- Per-requirement checks -----------------------------------------------

def candidate_years(profile: CandidateProfile) -> Tuple[Optional[float], str]:
    """Years of experience from the structured field, else from the text."""
    if profile.years_experience is not None:
        return float(profile.years_experience), "from profile"
    m = YEARS_EXPERIENCE_RE.search(profile.text)
    if m:
        return to_number(m.group(1)), snippet(profile.text, m, 30)
    return None, ""


def _skill_evidence(profile: CandidateProfile, skill: str) -> Optional[str]:
    """Evidence string if the candidate has this skill, else None.

    A mention only counts if it is a claim: "No professional AWS experience" is
    not evidence of AWS, and neither is an AWS tag on a resume whose text only
    mentions it negatively."""
    canonical = canonical_skill(skill)
    aliases = skill_aliases(canonical)
    if only_negated(profile.text, aliases):
        return None                                   # the text denies it; ignore any stale tag
    listed = {canonical_skill(s).lower() for s in profile.skills}
    if canonical.lower() in listed:
        return "listed in skills"
    m = find_affirmed(profile.text, aliases)
    if m:
        return f"“{snippet(profile.text, m)}”"
    if canonical == "Golang":
        m = first_affirmed(GO_LANGUAGE_RE, profile.text)
        if m:
            return f"“{snippet(profile.text, m)}”"
    # Implied by a related skill (e.g. PostgreSQL implies SQL).
    for parent, implied in IMPLIES.items():
        if canonical in implied and (parent.lower() in listed or find_affirmed(profile.text, skill_aliases(parent))):
            if not only_negated(profile.text, skill_aliases(parent)):
                return f"implied by {parent}"
    return None


def _join(names: List[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


# AWS's certificates as a certifications section lists them, often without "Certified". Only there: elsewhere these are job titles.
_AWS_CERTIFICATES = ["AWS " + name for name in ("Solutions Architect", "Developer", "SysOps Administrator", "DevOps Engineer", "Cloud Practitioner")]


# Whether a resume says a certificate is held, read one item of a line at a time: a status or a renewal belongs to the
# certificate in its own item. A status counts right before the name ("Studying for the …"), or after it when only dates and
# other statuses follow ("… - exam scheduled on 03/20/2027", not "… scheduled backups") or when it opens a bracket.
# Letter case means nothing. A heading such as "Certifications in progress" covers what is below it, up to the next heading.
# shortcut: a status on another line, and a past "valid until" date, are not read. A sentence about work that ends in a
# status ("… before the contract expired") reads as the certificate's.
_UNHELD = r"(?:expired|lapsed|scheduled|booked|pending|planned|expected|in\s+progress|under\s*way|preparing|studying|pursuing)"
_UNHELD_BEFORE = re.compile(rf"\b(?:{_UNHELD}|working\s+(?:towards?|on))(?:\s*:|\s+(?:for|to\s+(?:take|sit|earn|obtain)))?"
                            r"(?:\s+(?:the|my|an?))?\s*$", re.I)
_STATUS = re.compile(rf"\b(?:{_UNHELD}|not\s+yet(?:\s+\w+)?)\b", re.I)
# Wording that holds a status word and yet says nothing against the certificate: an expiry that is denied and a renewal that
# is still to come. It is taken out before a status is read.
_LAPSE = r"(?:expired|lapsed)"
_TO_COME = r"(?:scheduled|booked|pending|planned|expected|due|in\s+progress|under\s*way|preparing|studying|pursuing)"
_STILL_HELD = re.compile(rf"\b(?:(?:not|never|non|(?:has|have|is|was)n['’]t)(?:[\s-]+(?:yet|currently))?[\s-]+{_LAPSE}(?:\s+(?:or|nor)\s+{_LAPSE})?"
                         rf"|renewal(?:\s+(?:exam|date|is|has\s+been|currently|now))*(?:\s*[:–-])?\s*{_TO_COME}"
                         rf"|{_TO_COME}(?:\s+(?:for|on|of))?(?:\s+(?:the|my|its|an?))?\s+renewal)\b", re.I)
# "as planned" says how work went. It stays in the text: without it "booked as planned" would end in "booked".
_AS_PLANNED = re.compile(r"\bas\s+(?:\w+\s+)?(?:planned|scheduled|expected)$", re.I)
# The words a date is written with after a status; numbers and punctuation need none.
_DATE_WORDS = set("""a an the and or for on in by at of from since until now currently yet exam renewal completion date last next this
early mid late end spring summer autumn fall winter week weeks month months year years ago one two three four five six few couple
january february march april may june july august september october november december jan feb mar apr jun jul aug sep sept oct
nov dec""".split())
_RENEWED = re.compile(r"\b(?:renewed|re-?certified)\b", re.I)
_MONTHS = r"(?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)"
# Where one item of a line ends: not where the next words are a date or a status, which go on about the same certificate.
_ITEM_END = re.compile(rf"[|•·]|(?:[;,&+]|\.(?=\s)|\s/\s|\band\b)(?!\s*\(?\s*(?:\d|{_MONTHS}\.?\s+\d|"
                       rf"(?:issued|earned|awarded|obtained|valid|exam|then|renewed|re-?certified|not\s+yet|{_UNHELD})\b))", re.I)
_UNHELD_HEADING = re.compile(rf"\W*(?:{_UNHELD}\W+)?(?:(?:professional\s+)?(?:certifications?|certificates?|licen[cs]es?|credentials?)"
                             rf"\W*(?:and\W+)?)+(?:{_UNHELD})?\W*", re.I)


# Any other heading for certificates ("Earned Certifications") ends the part that is not held.
_CERTIFICATES_HEADING = re.compile(r"(?:[\w&/-]+\s+){0,4}(?:certifications|certificates|licen[cs]es|credentials)(?:\s+[\w&/-]+){0,2}\s*:?", re.I)


def _stated(text: str) -> str:
    """The resume without what stands under a heading for certificates that are not held."""
    lines = unwrap(text).split("\n")
    kept, skip = [], False
    for line, kind in zip(lines, section_kinds(lines)):
        plain = _STILL_HELD.sub("", line).replace("()", "").strip()     # "Certifications (not expired)" is a plain heading
        if _UNHELD_HEADING.fullmatch(line) and re.search(_UNHELD, line, re.I):
            skip = True
        elif kind or _CERTIFICATES_HEADING.fullmatch(plain) and not _STATUS.search(plain):
            skip = False
        if not skip:
            kept.append(line)
    return "\n".join(kept)


def _status_after(after: str) -> bool:
    """Does the rest of the certificate's item, after its name, give it a status: one that opens a bracket or ends the item?"""
    return any(not _AS_PLANNED.search(after[:status.end()])
               and (after[:status.start()].rstrip().endswith(("(", "["))
                    or all(word in _DATE_WORDS for word in re.findall(r"\b[a-z]+\b", _STATUS.sub(" ", after[status.end():]).lower())))
               for status in _STATUS.finditer(after))


def _unheld(text: str, m: "re.Match") -> bool:
    """Does the item that mentions the certificate say that it is not held?"""
    start, end = text.rfind("\n", 0, m.start()) + 1, text.find("\n", m.end())
    start, end = max(start, m.start() - 80), min(len(text) if end < 0 else end, m.end() + 120)
    for cut in _ITEM_END.finditer(text, start, end):
        if cut.end() <= m.start():
            start = cut.end()
        elif cut.start() >= m.end():
            end = cut.start()
            break
    if _RENEWED.search(text, start, end):
        return False
    before, after = (_STILL_HELD.sub(" ", part) for part in (text[start:m.start()], text[m.end():end]))
    return bool(_status_after(after) or _UNHELD_BEFORE.search(before) and not _AS_PLANNED.search(before.rstrip()))


def _held(text: str, aliases: List[str]) -> Optional["re.Match"]:
    """First mention of the certificate that is neither negated nor said to be not held, or None."""
    return next((m for alias in aliases for m in term_pattern(alias).finditer(text)
                 if not is_negated(text, m.start(), m.end()) and not _unheld(text, m)), None)


def _check(profile: CandidateProfile, req: Requirement, relevant: bool = True) -> Tuple[float, str]:
    """(credit, detail) for one requirement."""
    if req.kind == "skill":
        needed, options = skill_spec(req.value)
        if needed > 1:  # "at least two of AWS, Docker, ...": partial credit for fewer
            have = []
            for opt in options:
                if _skill_evidence(profile, opt):
                    have.append(opt)
            missing = [o for o in options if o not in have]
            credit = min(1.0, len(have) / needed)
            if not have:
                return 0.0, f"none of {', '.join(options)} found (needs {needed})"
            if credit >= 1.0:
                detail = f"has {_join(have)} (needs {needed})"
            else:
                detail = f"has {_join(have)} ({len(have)} of {needed} needed); missing {', '.join(missing)}"
            return credit, detail
        if len(options) > 1:  # either-of requirement, e.g. "Django or Flask"
            for opt in options:
                ev = _skill_evidence(profile, opt)
                if ev:
                    return 1.0, f"{opt}: {ev}"
            return 0.0, "none of these found in resume"
        ev = _skill_evidence(profile, req.value)
        return (1.0, ev) if ev else (0.0, "not found in resume")

    if req.kind == "certification":
        aliases = cert_aliases(req.value)
        text = _stated(profile.text)
        m = _held(text, aliases)                          # "No AWS certification" and "… (expired)" earn nothing
        if not m:
            # A tag counts only if the text says nothing at all about the certificate.
            bare = _AWS_CERTIFICATES if req.value == "AWS Certified" else []
            if not find_any(profile.text, aliases + bare) and find_affirmed(" ; ".join(profile.skills), aliases):
                return 1.0, "listed in skills"
            listed = "\n".join(line for kind, _, body in resume_sections(text) if kind == "credentials" for line in body)
            m = _held(listed, bare)
            return (1.0, f"“{snippet(listed, m)}”") if m else (0.0, "not found in resume")
        return 1.0, f"“{snippet(text, m)}”"

    if req.kind == "years":
        years, source = candidate_years(profile)
        need = float(req.value)
        if years is None:
            return 0.0, "years of experience not stated"
        if years >= need:
            return 1.0, f"{years_text(years)} (estimated from the resume)"
        return max(0.0, years / need), f"{years_text(years)}, estimated (below the {req.label.split()[0]} asked for)"

    if req.kind == "education":
        have = education_level(profile.text, affirmed=True)
        need = int(req.value)
        if have >= need:
            return 1.0, EDUCATION_LEVELS[have]
        if req.equivalent and relevant:
            # "...or equivalent practical experience": enough relevant work
            # experience stands in for the degree.
            years, _ = candidate_years(profile)
            if years is not None and years >= EQUIVALENT_EXPERIENCE_YEARS:
                have_txt = f"{EDUCATION_LEVELS[have]}, and " if have else "no degree listed, but "
                return 1.0, f"{have_txt}{years_text(years)} of experience counts as equivalent"
        if have >= 1 and have == need - 1:   # (level 0 = no degree found: no credit)
            return 0.5, f"{EDUCATION_LEVELS[have]} (one level below)"
        return 0.0, "no matching degree found"

    if req.kind == "title":
        topic, nouns, *rest = req.value
        if rest and rest[0] == "software":
            # Software developer/engineer titles: backend, frontend, full-stack and
            # other software developer or engineer titles are related; other
            # engineering or manager titles are not.
            return role_fit(req.label.split(": ", 1)[-1], profile.headline, profile.text)
        haystack = f"{profile.headline}\n{profile.text}"
        found = [w for w in topic if term_pattern(w).search(haystack)]
        if not found:
            return 0.0, "background doesn't mention " + ", ".join(topic)
        credit = len(found) / len(topic)
        # The role noun ("Development Engineer") must match too: any of
        # engineer / developer / development counts for any other of them, so
        # "Software Engineer" and "Software Developer" fully match "Software
        # Development Engineer". Other nouns ("Analyst") must appear as written.
        have_noun = True
        if nouns:
            accepted = DEV_ROLE_WORDS if set(nouns) <= DEV_ROLE_WORDS else set(nouns)
            have_noun = any(term_pattern(n).search(haystack) for n in accepted)
        if not have_noun:
            credit *= 0.5
        detail = "mentions " + ", ".join(found)
        if len(found) < len(topic):
            detail += "; not " + ", ".join(w for w in topic if w not in found)
        if not have_noun:
            detail += "; no matching role title"
        return credit, detail

    # "other" free-text requirements can only be judged by the AI.
    return 0.0, "not assessed"


def combine(req_items: List[Requirement], credits: Dict[str, Tuple[float, str]],
            resume_id: str) -> CandidateMatch:
    """Build a CandidateMatch from per-requirement (credit, detail) values."""
    total = sum(r.weight for r in req_items)
    earned, met, missing, must_met = 0.0, [], [], 0
    for r in req_items:
        credit, detail = credits.get(r.id, (0.0, "not assessed"))
        credit = max(0.0, min(1.0, float(credit)))
        earned += r.weight * credit
        reason = Reason(r.label, detail, credit, r.importance)
        (met if credit > 0 else missing).append(reason)
        if credit >= FULL_CREDIT and r.importance == "must":
            must_met += 1
    raw = 100.0 * earned / total if total else 0.0
    return CandidateMatch(resume_id=resume_id, score=whole_score(raw), raw_score=raw,
                          met=met, missing=missing, must_met=must_met)


def score_candidate(profile: CandidateProfile, req_items: List[Requirement]) -> CandidateMatch:
    """Rule-based score for one candidate."""
    # Experience only stands in for a degree if it is relevant: the candidate
    # must also match at least one skill or the role (when the job has any).
    credits = {r.id: _check(profile, r) for r in req_items if r.kind != "education"}
    judged = [credits[r.id][0] for r in req_items if r.kind in ("skill", "title")]
    relevant = not judged or any(c > 0 for c in judged)
    for r in req_items:
        if r.kind == "education":
            credits[r.id] = _check(profile, r, relevant)
    return combine(req_items, credits, profile.resume_id)


def rank_key(m: CandidateMatch):
    """Deterministic ordering: score, then must-haves met, then resume id.
    (Never the candidate's name: identity must not affect ranking.)"""
    return (-round(m.raw_score, 6), -m.must_met, m.resume_id)
