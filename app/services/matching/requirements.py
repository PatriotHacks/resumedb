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
from .text import (EDUCATION_LEVELS, YEARS_RE, canonical_cert, canonical_skill, clean_job_text,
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
    value: object = None   # skill/cert name, min years, education level, (title topic words, role nouns)
    equivalent: bool = False   # education only: "or equivalent (practical) experience" is accepted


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
    education_equivalent: bool = False   # degree line ends "...or equivalent (practical) experience"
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
                                   WEIGHTS[("title", MUST)], (title_words, title_role_nouns(self.title))))
        for imp, skills in ((MUST, self.must_have_skills), (NICE, self.nice_to_have_skills)):
            for s in skills:
                out.append(Requirement(f"skill:{s.lower()}", "skill", s, imp, WEIGHTS[("skill", imp)], s))
        if self.min_years:
            imp = MUST if self.years_required else NICE
            out.append(Requirement("years", "years", f"{_fmt_years(self.min_years)}+ years of experience",
                                   imp, WEIGHTS[("years", imp)], float(self.min_years)))
        if self.education_level:
            imp = MUST if self.education_required else NICE
            label = f"{self.education_label} (or higher)"
            if self.education_equivalent:
                label += " or equivalent experience"
            out.append(Requirement("education", "education", label, imp, WEIGHTS[("education", imp)],
                                   self.education_level, equivalent=self.education_equivalent))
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


# Job-title words that name a kind of position but not the kind of work
# ("Engineer" fits almost any technical resume), so on their own they don't
# count as a match for the role.
GENERIC_TITLE_WORDS = {
    "engineer", "engineers", "developer", "developers", "manager", "analyst", "specialist",
    "consultant", "coordinator", "administrator", "officer", "assistant", "director",
    "executive", "representative", "technician", "programmer", "professional",
    # forms of "engineer"/"developer" that appear inside titles
    "development", "engineering", "programming",
}

# "Software Development Engineer", "Software Engineer" and "Software Developer"
# are the same job: any of these words satisfies the role-noun part of such a title.
DEV_ROLE_WORDS = {"engineer", "engineers", "engineering", "developer", "developers",
                  "development", "programmer", "programmers", "programming"}

_HEADING_PHRASES = {
    "summary", "overview", "description", "responsibilities", "requirements", "qualifications",
    "skills", "benefits", "perks", "duties", "details", "opportunity", "the role", "the job",
    "the opportunity", "about", "about us", "about the role", "about the job", "about the team",
    "about the company", "what you will do", "what youll do", "what you will need",
    "what youll need", "what you bring", "who you are", "what we offer", "why join us",
    "how to apply", "key responsibilities", "equal opportunity employer",
}
_HEADING_RE = re.compile(
    r"(?:(?:basic|preferred|minimum|required|key|core|desired|additional|job|role|position|"
    r"team|company|project|work)\s+)*"
    r"(?:summary|overview|description|responsibilities|requirements|qualifications|skills|"
    r"benefits|perks|duties|details|opportunity|information)")


def is_section_heading(text: str) -> bool:
    """True for section headings such as "Role Summary" or "Preferred Qualifications"
    (they describe the page, not the job)."""
    n = re.sub(r"[^a-z0-9 ]+", "", (text or "").lower().replace("’", "").replace("'", "")).strip()
    if not n:
        return False
    return (n in _HEADING_PHRASES or bool(_HEADING_RE.fullmatch(n))
            or n.startswith(("about ", "what you", "who you", "why ", "how to ", "we offer",
                             "equal opportunity")))


def title_role_nouns(title: str) -> List[str]:
    """The generic role words in a title ("Development", "Engineer"), lowercased."""
    if is_section_heading(title):
        return []
    seen, out = set(), []
    for w in re.findall(r"[A-Za-z][A-Za-z0-9+#.]*", title or ""):
        lw = w.strip(".").lower()
        if lw in GENERIC_TITLE_WORDS and lw not in seen:
            seen.add(lw)
            out.append(lw)
    return out


def title_keywords(title: str) -> List[str]:
    """Words of a job title that say what kind of work it is: no seniority or
    filler words, no generic position words ("Engineer"), and nothing at all
    for a section heading. Empty means role fit can't be judged, so it is left
    out of the score."""
    if is_section_heading(title):
        return []
    words = re.findall(r"[A-Za-z][A-Za-z0-9+#.]*", title or "")
    seen, out = set(), []
    for w in words:
        w = w.strip(".")
        lw = w.lower()
        if len(w) < 2 or lw in _TITLE_STOPWORDS or lw in GENERIC_TITLE_WORDS or lw in seen:
            continue
        seen.add(lw)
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


def prepare_job_text(job_text: str) -> str:
    """Pasted job text -> plain text: no citation markers or links, no markdown
    heading hashes or bold markers. Safe to apply more than once."""
    text = clean_job_text(job_text)
    text = re.sub(r"(?m)^[ \t]*#{1,6}[ \t]+", "", text)
    return re.sub(r"\*\*|__", "", text)


RESPONSIBILITY_MARKERS = re.compile(
    r"responsibilit|what you(?:'ll| will) do|\bduties\b|day[- ]to[- ]day|your role", re.I)


def _classify_heading(text: str) -> Optional[str]:
    """"ignore", NICE, MUST, "resp" (responsibilities) or None."""
    if IGNORE_MARKERS.search(text):
        return "ignore"
    if NICE_MARKERS.search(text):
        return NICE
    if MUST_MARKERS.search(text):
        return MUST
    if RESPONSIBILITY_MARKERS.search(text):
        return "resp"
    return None


def _heading(line: str):
    """(kind, rest of line) if `line` starts a section, else None. kind is
    "ignore", "must", "nice", "resp" or "other" (a heading we don't classify,
    which returns to the default section)."""
    head, sep, rest = line.partition(":")
    if sep and len(head) <= 50:
        kind = _classify_heading(head)
        if kind:
            return kind, rest.strip()
    if len(line) <= 50 and line.endswith(":"):
        return "other", ""
    if len(line) <= 40 and not find_terms(line, SKILLS):
        kind = _classify_heading(line)
        if kind:
            return kind, ""              # heading without a colon, e.g. "Nice to have"
        if is_section_heading(line):
            return "other", ""           # "Role Summary", "Overview", ...
    return None


# A title is a run of Capitalised words ("Software Development Engineer II");
# it ends at the first lowercase word, so "... Engineer in our Seattle office"
# stops at "in".
_T = r"([A-Z][\w+#/&.'-]*(?:\s+(?:(?:of|and|for)\s+)?[A-Z0-9][\w+#/&.'-]*){0,6})"
_TITLE_PATTERNS = [
    re.compile(r"(?i:\bjoin(?:ing)?\b)[^.\n]{0,60}?(?i:\bas\s+(?:an?|the)\s+)" + _T),
    re.compile(r"(?i:\b(?:hiring|looking\s+for|seeking|recruiting)\s+(?:for\s+)?(?:an?|the)\s+)" + _T),
    re.compile(r"(?i:\b(?:position|role|opening|vacancy)\s+(?:of|as)\s+(?:an?\s+|the\s+)?)" + _T),
]
_NOT_TITLE_WORDS = re.compile(r"\b(?:you|we|our|us|your|will|are|is)\b", re.I)


def _guess_title(job_text: str) -> str:
    """The job title, or "" if none can be found (then role fit isn't scored).

    In order: a "Job title: ..." line; a sentence like "Join Amazon as a
    Software Development Engineer" or "We are hiring a Python Developer"; the
    first short line near the top that isn't a section heading."""
    m = _TITLE_LINE.search(job_text)
    if m and not is_section_heading(m.group(1)):
        return m.group(1).strip()[:80]
    for pat in _TITLE_PATTERNS:
        m = pat.search(job_text)
        if m:
            title = m.group(1).strip(" .,;:-")
            if title and not is_section_heading(title):
                return title[:80]
    seen = 0
    for raw in job_text.splitlines():
        line = raw.strip(_BULLET)
        if not line:
            continue
        if raw.lstrip()[:1] in "•*·>-–—":
            break  # a bullet is a requirement, not a title
        seen += 1
        if seen > 3:
            break
        first = re.split(r"[,.;:|(–—]| - ", line, maxsplit=1)[0]
        first = _TITLE_PREFIX.sub("", first).strip()
        if (first and not is_section_heading(first) and not is_section_heading(line)
                and len(first.split()) <= 8 and not _NOT_TITLE_WORDS.search(first)):
            return first[:80]
        if not is_section_heading(line):
            break  # the first real line isn't a title: don't go hunting further down
    return ""


def _split_contexts(job_text: str):
    """Yield (context, line, source) for each line of the job text.

    context is "must", "nice" or "ignore". source says where the line came from:
    "must" (a Basic/Required qualifications section), "preferred" (Preferred /
    Nice to have), "resp" (Key Responsibilities), "default" (anywhere else) or
    "ignore".

    Only qualification/requirement sections make must-haves. If the job text
    has such a section, everything outside it (intro text, responsibilities,
    unrecognised headings) is low weight, like nice-to-have. If it has none,
    text outside any section counts as must-have, so a one-line job
    description still works. A line that itself says "preferred" / "a plus" is
    nice-to-have wherever it is.
    """
    lines = [raw.strip(_BULLET) for raw in job_text.splitlines()]
    has_must_section = any((h := _heading(l)) and h[0] == MUST for l in lines if l)
    default = NICE if has_must_section else MUST
    section, source = default, "default"
    for line in lines:
        if not line:
            continue
        h = _heading(line)
        if h:
            kind, rest = h
            section, source = {
                "ignore": ("ignore", "ignore"), MUST: (MUST, "must"), NICE: (NICE, "preferred"),
                "resp": (NICE, "resp"), "other": (default, "default"),
            }[kind]
            line = rest
            if not line:
                continue
        ctx, src = section, source
        if ctx != "ignore":
            if NICE_MARKERS.search(line):
                ctx, src = NICE, "preferred"
            elif src == "preferred" and re.search(r"\brequired\b|\bmust\b", line, re.I):
                ctx, src = MUST, "must"
        yield ctx, line, src


def _mask_certs(text: str) -> str:
    for name, aliases in CERTIFICATIONS.items():
        for term in [name] + aliases:
            text = term_pattern(term).sub(" ", text)
    return text


_OR_BETWEEN = re.compile(r"^\s*,?\s*(?:or|either)\s*$", re.I)

# Words that say "any one of these is enough".
_QUANTIFIER = re.compile(
    r"\b(?:at\s+least\s+(?:one|1)|one\s+or\s+more|any\s+(?:one\s+)?of|one\s+of|either)\b", re.I)
# Words that introduce a list of examples.
_INTRO = re.compile(r"\b(?:such\s+as|e\.g\.?|i\.e\.|including|for\s+(?:example|instance)|like)\b", re.I)
_LIST_WORDS = re.compile(r"\b(?:and/or|and|or|as\s+well\s+as)\b|[,/&]", re.I)
_OR_WORD = re.compile(r"\b(?:or|and/or)\b", re.I)
_SENTENCE_SPLIT = re.compile(r"(?<=[.;!?])\s+(?=[A-Z0-9(])")
_GO_SPAN = re.compile(r"(?<![A-Za-z0-9+#.])Go(?![A-Za-z0-9+#])")


def _skill_spans(line: str, with_go: bool = False):
    """(start, end, canonical) for every skill mention in a line, no overlaps.
    `with_go` also reads a capitalised "Go" as the language (only done inside
    skill lists, since "go" is an ordinary word elsewhere)."""
    spans = []
    for name, aliases in SKILLS.items():
        for term in [name] + aliases:
            for m in term_pattern(term).finditer(line):
                spans.append((m.start(), m.end(), name))
    if with_go:
        spans += [(m.start(), m.end(), "Golang") for m in _GO_SPAN.finditer(line)]
    spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))  # earliest, then longest
    out, last_end = [], -1
    for s in spans:
        if s[0] >= last_end:
            out.append(s)
            last_end = s[1]
    return out


def _runs(clause: str, spans):
    """Split spans into runs: skills separated only by list words (commas,
    "and", "or", "/"), e.g. "Java, Python, C++ or Go"."""
    runs, run = [], []
    for sp in spans:
        if run and not _LIST_WORDS.sub("", clause[run[-1][1]:sp[0]]).strip():
            run.append(sp)
        else:
            if run:
                runs.append(run)
            run = [sp]
    if run:
        runs.append(run)
    return runs


def _skill_groups(clause: str):
    """Yield skill-name lists found in one sentence: a list with more than one
    name is an either-of requirement (any one is enough), a one-name list is a
    plain requirement.

    Either-of groups come from:
      * "at least one", "one or more", "any of", "one of", "either" followed
        by a list (and / or / commas): the whole list is one requirement;
      * "such as", "e.g.", "including", "like" followed by a list that
        contains "or": the examples are alternatives;
      * two skills joined directly by "or" ("Django or Flask").
    Everything else, including a plain "and" list or "such as A, B and C",
    stays one requirement per skill. Commas alone never merge skills, so in
    "Python, Django or Flask" Python is still required on its own."""
    quant = _QUANTIFIER.search(clause)
    intro = _INTRO.search(clause)
    spans = _skill_spans(clause, with_go=bool(quant or intro))
    runs = _runs(clause, spans)
    # A stray capitalised "Go" outside a list is just a word.
    runs = [r for r in runs if len(r) > 1 or r[0][2] != "Golang"]
    prev_end = 0
    for run in runs:
        start, end = run[0][0], run[-1][1]
        names = [sp[2] for sp in run]
        before = clause[prev_end:start]
        prev_end = end
        q = [m for m in _QUANTIFIER.finditer(before)]
        i = [m for m in _INTRO.finditer(before)]
        has_or = any(_OR_WORD.search(clause[a[1]:b[0]]) for a, b in zip(run, run[1:]))
        if q and len(before) - q[-1].end() <= 120:
            yield list(dict.fromkeys(names))          # "at least one of ..."
        elif i and has_or and not before[i[-1].end():].strip(" :(,"):
            yield list(dict.fromkeys(names))          # "such as A, B or C"
        else:
            group = run[:1]                           # legacy: "A or B" next to each other
            for prev, cur in zip(run, run[1:]):
                if _OR_BETWEEN.match(clause[prev[1]:cur[0]]):
                    group.append(cur)
                else:
                    yield list(dict.fromkeys(g[2] for g in group))
                    group = [cur]
            yield list(dict.fromkeys(g[2] for g in group))


def _find_skills(text: str) -> List[str]:
    """Skill requirements in text, as single names or either-of groups joined
    with OR_SEP (see `_skill_groups` for what makes a group)."""
    singles, groups = set(), []
    for line in text.splitlines():
        for clause in _SENTENCE_SPLIT.split(line):
            for names in _skill_groups(clause):
                if len(names) == 1:
                    singles.add(names[0])
                else:
                    joined = OR_SEP.join(names)
                    if joined not in groups:
                        groups.append(joined)
    # Keep single skills in dictionary order (stable, readable), then groups.
    return [s for s in SKILLS if s in singles] + [g for g in groups
                                                  if not any(o in singles for o in skill_options(g))]


_EQUIVALENT_EXPERIENCE = re.compile(
    r"\bor\s+(?:\w+\s+){0,3}?experience\b|\bor\s+equivalent\b(?!\s+(?:degree|qualification|education))", re.I)

# Free-text lines are only collected from real qualification sections, and only
# if they are sentence-like.
_MIN_FREE_TEXT, _MAX_FREE_TEXT, _MAX_FREE_ITEMS = 15, 220, 8


def _recognised(line: str) -> bool:
    """True if rule-based extraction can score something from this line."""
    return bool(_skill_spans(line, with_go=True) or YEARS_RE.search(line)
                or education_level(line, allow_generic=True) or find_terms(line, CERTIFICATIONS))


def extract_requirements(job_text: str) -> JobRequirements:
    """Rule-based requirement extraction (used when AI is off or fails)."""
    job_text = prepare_job_text(job_text)
    req = JobRequirements(title=_guess_title(job_text), source="rules")
    must_lines, nice_lines, other, other_nice = [], [], [], []
    for ctx, line, src in _split_contexts(job_text):
        if ctx == MUST:
            must_lines.append(line)
        elif ctx == NICE:
            nice_lines.append(line)
        # Requirement-like lines we can't score (no skill, years, degree or
        # certification in them) are kept to show as "not scored".
        if src in ("must", "preferred") and not _recognised(line) and not is_section_heading(line) \
                and _MIN_FREE_TEXT <= len(line) <= _MAX_FREE_TEXT:
            target = other if ctx == MUST else other_nice
            text = line.rstrip(" .;")
            if text not in target and len(other) + len(other_nice) < _MAX_FREE_ITEMS:
                target.append(text)
    must_text, nice_text = "\n".join(must_lines), "\n".join(nice_lines)
    req.other, req.other_nice = other, other_nice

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
            # "Bachelor's degree ... or equivalent practical experience": work
            # experience can stand in for the degree.
            req.education_equivalent = any(
                education_level(l, allow_generic=True) and _EQUIVALENT_EXPERIENCE.search(l)
                for l in text.splitlines())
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
    if is_section_heading(req.title):
        req.title = ""
    if req.min_years is not None and req.min_years <= 0:
        req.min_years = None
    req.education_level = max(0, min(3, int(req.education_level or 0)))
    return req
