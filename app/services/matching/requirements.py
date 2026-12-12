"""Structured job requirements, and rule-based extraction from a job description.

A job description is turned into a `JobRequirements` (title, must-have and
nice-to-have skills, minimum years, education, certifications, other). Its
`items()` method flattens that into weighted `Requirement`s, which is what
candidates are scored against.

WEIGHTS (edit here to rebalance scoring). A candidate's % is
    sum(weight x credit) / sum(weight)   over the job's requirements,
where credit is 0..1 per requirement (partial credit allowed).
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import List, Optional

from .skills import CERTIFICATIONS, SKILLS
from .text import (EDUCATION_LEVELS, YEARS_RE, canonical_cert, canonical_skill,
                   education_level, find_terms, term_pattern, to_number)

MUST, NICE = "must", "nice"

# A skill requirement can list alternatives ("Django or Flask"): any one of
# them earns full credit. They're stored as one string joined by OR_SEP.
OR_SEP = " or "
_OR_SPLIT = re.compile(r"\s+or\s+", re.I)


def skill_options(value: str) -> List[str]:
    """["Django", "Flask"] for "Django or Flask"; [value] for a single skill."""
    return [p.strip() for p in _OR_SPLIT.split(value or "") if p.strip()]

WEIGHTS = {
    ("skill", MUST): 3.0,
    ("skill", NICE): 1.0,
    ("years", MUST): 3.0,
    ("years", NICE): 1.0,
    ("certification", MUST): 3.0,
    ("certification", NICE): 1.0,
    ("education", MUST): 2.0,
    ("education", NICE): 1.0,
    ("title", MUST): 2.0,      # how well the candidate's background fits the role title
    ("other", MUST): 2.0,      # free-text requirements (AI mode only)
    ("other", NICE): 1.0,
}


@dataclass
class Requirement:
    """One scorable requirement."""
    id: str            # stable id, e.g. "skill:python", "years", "title"
    kind: str          # skill | years | education | certification | title | other
    label: str         # human-readable, e.g. "Python" or "5+ years of experience"
    importance: str    # "must" | "nice"
    weight: float
    value: object = None   # skill/cert name, min years, education level, title keywords


@dataclass
class Certification:
    name: str
    required: bool = True


@dataclass
class JobRequirements:
    title: str = ""
    must_have_skills: List[str] = field(default_factory=list)
    nice_to_have_skills: List[str] = field(default_factory=list)
    min_years: Optional[float] = None
    years_required: bool = True
    education_level: int = 0          # 0 none, 1 bachelor, 2 master, 3 PhD
    education_required: bool = True
    certifications: List[Certification] = field(default_factory=list)
    other: List[str] = field(default_factory=list)          # must-have, free text
    other_nice: List[str] = field(default_factory=list)     # nice-to-have, free text
    source: str = "rules"             # "rules" | "ai"

    @property
    def education_label(self) -> str:
        return EDUCATION_LEVELS.get(self.education_level, "")

    @property
    def min_years_label(self) -> str:
        return _fmt_years(self.min_years) if self.min_years else ""

    def is_empty(self) -> bool:
        return not self.items()

    def items(self, include_other: bool = True) -> List[Requirement]:
        """Flatten into weighted requirements. `include_other=False` drops the
        free-text requirements (rule scoring can't judge them)."""
        out: List[Requirement] = []
        title_words = title_keywords(self.title)
        if title_words:
            out.append(Requirement("title", "title", f"Role fit: {self.title}", MUST,
                                   WEIGHTS[("title", MUST)], title_words))
        for imp, skills in ((MUST, self.must_have_skills), (NICE, self.nice_to_have_skills)):
            for s in skills:
                out.append(Requirement(f"skill:{s.lower()}", "skill", s, imp, WEIGHTS[("skill", imp)], s))
        if self.min_years:
            imp = MUST if self.years_required else NICE
            out.append(Requirement("years", "years", f"{_fmt_years(self.min_years)}+ years of experience",
                                   imp, WEIGHTS[("years", imp)], float(self.min_years)))
        if self.education_level:
            imp = MUST if self.education_required else NICE
            out.append(Requirement("education", "education", f"{self.education_label} (or higher)",
                                   imp, WEIGHTS[("education", imp)], self.education_level))
        for c in self.certifications:
            imp = MUST if c.required else NICE
            out.append(Requirement(f"cert:{c.name.lower()}", "certification", c.name, imp,
                                   WEIGHTS[("certification", imp)], c.name))
        if include_other:
            for imp, texts in ((MUST, self.other), (NICE, self.other_nice)):
                for i, t in enumerate(texts):
                    out.append(Requirement(f"other:{imp}:{i}", "other", t, imp, WEIGHTS[("other", imp)], t))
        return out

    def to_dict(self) -> dict:
        return asdict(self)


def _fmt_years(y: float) -> str:
    return str(int(y)) if float(y).is_integer() else str(y)


# ---- Role title keywords ---------------------------------------------------

# Words that don't describe the kind of work (seniority, filler).
_TITLE_STOPWORDS = {
    "senior", "sr", "junior", "jr", "lead", "principal", "staff", "head", "mid", "level",
    "associate", "intern", "the", "a", "an", "of", "and", "or", "for", "with", "to", "in",
    "at", "on", "remote", "hybrid", "onsite", "full", "part", "time", "contract", "position",
    "role", "job", "title", "we", "are", "hiring", "looking", "seeking", "i", "ii", "iii", "iv",
}


def title_keywords(title: str) -> List[str]:
    words = re.findall(r"[A-Za-z][A-Za-z0-9+#.]*", title or "")
    seen, out = set(), []
    for w in words:
        w = w.strip(".")
        if len(w) < 2 or w.lower() in _TITLE_STOPWORDS or w.lower() in seen:
            continue
        seen.add(w.lower())
        out.append(w)
    return out


# ---- Rule-based extraction -------------------------------------------------

NICE_MARKERS = re.compile(
    r"nice[\s-]+to[\s-]+have|preferred|preferably|bonus|a plus|desirable|optional|"
    r"advantageous|an advantage|ideally|good to have", re.I)
MUST_MARKERS = re.compile(
    r"must[\s-]+have|\bmust\b|required|requirements?|essential|mandatory|qualifications|"
    r"what you(?:'ll| will)? need|you have|you bring", re.I)
# Sections whose content isn't a requirement (company blurb, perks...).
IGNORE_MARKERS = re.compile(
    r"about (?:us|the company|the team)|benefits|perks|what we offer|compensation|salary|"
    r"how to apply|equal opportunity", re.I)
_TITLE_LINE = re.compile(r"^\s*(?:job\s*title|position|role|title)\s*[:\-–]\s*(.+)$", re.I | re.M)
_TITLE_PREFIX = re.compile(
    r"^(?:we(?:'re| are)\s+(?:hiring|looking for|seeking)|hiring|job opening|now hiring)\s*:?\s*(?:an?\s+)?",
    re.I)
_BULLET = " \t•*·>-–—"


def _classify_heading(text: str) -> Optional[str]:
    if IGNORE_MARKERS.search(text):
        return "ignore"
    if NICE_MARKERS.search(text):
        return NICE
    if MUST_MARKERS.search(text):
        return MUST
    return None


def _guess_title(job_text: str) -> str:
    m = _TITLE_LINE.search(job_text)
    if m:
        return m.group(1).strip()[:80]
    for line in job_text.splitlines():
        line = line.strip(_BULLET)
        if line:
            first = re.split(r"[,.;:|(–—]| - ", line, maxsplit=1)[0]
            return _TITLE_PREFIX.sub("", first).strip()[:80]
    return ""


def _split_contexts(job_text: str):
    """Yield (context, line) where context is "must", "nice" or "ignore".

    Lines follow the section they're in ("Requirements:", "Nice to have:"...).
    A line that itself says "preferred" / "a plus" is nice-to-have wherever it
    is; text outside any section counts as must-have.
    """
    section = MUST
    for raw in job_text.splitlines():
        line = raw.strip(_BULLET)
        if not line:
            continue
        head, sep, rest = line.partition(":")
        head_kind = _classify_heading(head) if sep and len(head) <= 50 else None
        if head_kind:
            section = head_kind
            line = rest.strip()
            if not line:
                continue
        elif len(line) <= 50 and line.endswith(":"):
            # A heading we don't recognise ("Responsibilities:") -> general text.
            section = MUST
            continue
        elif len(line) <= 40 and _classify_heading(line) and not find_terms(line, SKILLS):
            # Heading without a colon, e.g. "Nice to have"
            section = _classify_heading(line)
            continue
        ctx = section
        if ctx != "ignore":
            if NICE_MARKERS.search(line):
                ctx = NICE
            elif ctx == NICE and re.search(r"\brequired\b|\bmust\b", line, re.I):
                ctx = MUST
        yield ctx, line


def _mask_certs(text: str) -> str:
    for name, aliases in CERTIFICATIONS.items():
        for term in [name] + aliases:
            text = term_pattern(term).sub(" ", text)
    return text


_OR_BETWEEN = re.compile(r"^\s*,?\s*(?:or|either)\s*$", re.I)


def _skill_spans(line: str):
    """(start, end, canonical) for every skill mention in a line, no overlaps."""
    spans = []
    for name, aliases in SKILLS.items():
        for term in [name] + aliases:
            for m in term_pattern(term).finditer(line):
                spans.append((m.start(), m.end(), name))
    spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))  # earliest, then longest
    out, last_end = [], -1
    for s in spans:
        if s[0] >= last_end:
            out.append(s)
            last_end = s[1]
    return out


def _find_skills(text: str) -> List[str]:
    """Skill requirements in text. Mentions joined by "or" on the same line
    ("Django or Flask", "Java, Go or Rust") become one either-of requirement;
    everything else is a single-skill requirement."""
    singles, groups = set(), []
    for line in text.splitlines():
        spans = _skill_spans(line)
        group = spans[:1]
        for prev, cur in zip(spans, spans[1:]):
            between = line[prev[1]:cur[0]]
            # Lists like "Java, Go or Rust": commas inside a group that ends in "or".
            if _OR_BETWEEN.match(between) or (between.strip() == "," and _or_follows(line, spans, cur)):
                group.append(cur)
            else:
                groups.append(group)
                group = [cur]
        if group:
            groups.append(group)
    out = []
    for g in groups:
        names = list(dict.fromkeys(s[2] for s in g))
        if len(names) == 1:
            singles.add(names[0])
        else:
            joined = OR_SEP.join(names)
            if joined not in out:
                out.append(joined)
    # Keep single skills in dictionary order (stable, readable), then groups.
    return [s for s in SKILLS if s in singles] + [g for g in out
                                                  if not any(o in singles for o in skill_options(g))]


def _or_follows(line: str, spans, cur) -> bool:
    """True if `cur` is followed (via commas) by an "or" link to a later skill."""
    i = spans.index(cur)
    for a, b in zip(spans[i:], spans[i + 1:]):
        between = line[a[1]:b[0]]
        if _OR_BETWEEN.match(between):
            return True
        if between.strip() != ",":
            return False
    return False


def extract_requirements(job_text: str) -> JobRequirements:
    """Rule-based requirement extraction (used when AI is off or fails)."""
    req = JobRequirements(title=_guess_title(job_text), source="rules")
    must_lines, nice_lines = [], []
    for ctx, line in _split_contexts(job_text):
        if ctx == MUST:
            must_lines.append(line)
        elif ctx == NICE:
            nice_lines.append(line)
    must_text, nice_text = "\n".join(must_lines), "\n".join(nice_lines)

    # Skills are searched with certification names blanked out, so
    # "AWS Certified" counts as a certification rather than the skill "AWS".
    must = _find_skills(_mask_certs(must_text))
    req.must_have_skills = must
    req.nice_to_have_skills = [s for s in _find_skills(_mask_certs(nice_text)) if s not in must]

    for text, required in ((must_text, True), (nice_text, False)):
        years = [to_number(m.group(1)) for m in YEARS_RE.finditer(text)]
        years = [y for y in years if 0 < y <= 30]
        if years:
            req.min_years, req.years_required = max(years), required
            break

    for text, required in ((must_text, True), (nice_text, False)):
        level = education_level(text, allow_generic=True)
        if level:
            req.education_level, req.education_required = level, required
            break

    must_certs = find_terms(must_text, CERTIFICATIONS)
    req.certifications = [Certification(c, True) for c in must_certs]
    req.certifications += [Certification(c, False) for c in find_terms(nice_text, CERTIFICATIONS)
                           if c not in must_certs]
    return req


def normalise(req: JobRequirements) -> JobRequirements:
    """Clean up requirements (e.g. from the AI): canonical skill names, no duplicates."""
    def dedupe(names, exclude=()):
        seen, out = {e.lower() for e in exclude}, []
        for n in names:
            # "Django or Flask" stays an either-of requirement, each option canonicalised.
            c = OR_SEP.join(dict.fromkeys(canonical_skill(p) for p in skill_options(n)))
            if c and c.lower() not in seen:
                seen.add(c.lower())
                out.append(c)
        return out
    req.must_have_skills = dedupe(req.must_have_skills)
    req.nice_to_have_skills = dedupe(req.nice_to_have_skills, req.must_have_skills)
    certs, seen = [], set()
    for c in sorted(req.certifications, key=lambda c: not c.required):
        name = canonical_cert(c.name)
        if name and name.lower() not in seen:
            seen.add(name.lower())
            certs.append(Certification(name, c.required))
    req.certifications = certs
    if req.min_years is not None and req.min_years <= 0:
        req.min_years = None
    req.education_level = max(0, min(3, int(req.education_level or 0)))
    return req
