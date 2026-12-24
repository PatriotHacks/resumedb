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
from .titles import classify_title
from .text import (EDUCATION_LEVELS, YEARS_RE, canonical_cert, canonical_skill, clean_job_text,
                   education_level, find_terms, term_pattern, to_number)

MUST, NICE = "must", "nice"

# A skill requirement can list alternatives ("Django or Flask"): any one of
# them earns full credit. They're stored as one string joined by OR_SEP.
OR_SEP = " or "
_OR_SPLIT = re.compile(r"\s+or\s+", re.I)


# "At least two of AWS, Docker, Kubernetes, Terraform" is stored as
# "At least 2 of: AWS, Docker, Kubernetes, Terraform" (still ONE requirement).
_AT_LEAST_VALUE = re.compile(r"^\s*at\s+least\s+(\d+)\s+of:\s*(.+)$", re.I)


def skill_spec(value: str):
    """(how many are needed, options) for a skill requirement:
    "Python" -> (1, ["Python"]); "Django or Flask" -> (1, ["Django", "Flask"]);
    "At least 2 of: AWS, Docker, Terraform" -> (2, ["AWS", "Docker", "Terraform"])."""
    m = _AT_LEAST_VALUE.match(value or "")
    if m:
        options = [p.strip() for p in m.group(2).split(",") if p.strip()]
        return max(1, min(int(m.group(1)), len(options))), options
    return 1, [p.strip() for p in _OR_SPLIT.split(value or "") if p.strip()]


def skill_options(value: str) -> List[str]:
    """["Django", "Flask"] for "Django or Flask"; [value] for a single skill."""
    return skill_spec(value)[1]


def format_skill_group(needed: int, names: List[str]) -> str:
    """The stored text for a group where `needed` of `names` are required."""
    names = list(dict.fromkeys(names))
    if needed <= 1 or len(names) < 2:
        return OR_SEP.join(names)
    return f"At least {min(needed, len(names))} of: " + ", ".join(names)


def without_skills(names: List[str], unwanted) -> List[str]:
    """The skill requirements without the (lowercase) unwanted options; a group left with none is dropped."""
    out = []
    for name in names:
        needed, options = skill_spec(name)
        kept = [o for o in options if o.lower() not in unwanted]
        if kept:
            out.append(name if kept == options else format_skill_group(needed, kept))
    return list(dict.fromkeys(out))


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
            # (topic words, role nouns, "software" for software developer/engineer titles)
            family = "software" if classify_title(self.title)[0] in ("exact", "related") else ""
            out.append(Requirement("title", "title", f"Role fit: {self.title}", MUST,
                                   WEIGHTS[("title", MUST)],
                                   (title_words, title_role_nouns(self.title), family)))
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
# Wording about working conditions or pay, not about a skill: "remote work optional", "preferred start date", "required
# travel", "signing bonus". "Not optional" isn't a preference at all.
_CONDITION = (r"(?:remote(?:ly)?|hybrid|on-?site|in-office|relocation|travel|locations?|start(?:ing)?(?:\s+dates?)?|"
              r"schedules?|shifts?|working\s+hours|weekends?|time\s?zones?|"
              r"(?:work(?:ing|place)?|employment|contract|job|office|shift)\s+(?:arrangements?|models?|patterns?|modes?|styles?|"
              r"set-?ups?|types?|hours|days|weeks?|environments?|polic(?:y|ies)|lengths?|durations?|terms|status|eligibility|"
              r"authori[sz]ation|sites?))(?![\w-])")
# These only count right after the marker: "preferred city", but not "payroll in one city preferred".
_CONDITION_AFTER = (rf"(?:{_CONDITION}|(?:hours|days|availability|notice\s+periods?|commut(?:e|ing)|cit(?:y|ies)|countr(?:y|ies)|"
                    r"salary|pay|compensation|pronouns|interview\s+(?:times?|dates?|slots?|formats?)|contact\s+(?:methods?|times?))(?![\w-]))")
_UNRELATED = re.compile(
    r"\b(?:preferred|optional|required|mandatory|essential)\s+(?:(?:work(?:ing)?|office|job|primary|main|base)\s+){0,2}"
    rf"{_CONDITION_AFTER}(?!\s+(?:qualif|skill|experience))|"
    rf"\b{_CONDITION}(?:\s+(?:work(?:ing)?|is|are|days?|options?|in\s+\w+)){{0,3}}\s+"
    r"(?:preferred|optional|desirable|a\s+plus|a\s+bonus|required|mandatory|essential|requirements?)\b|"
    r"\b(?:signing|sign-on|annual|yearly|quarterly|year-end|performance|referral|retention|relocation|cash)\s+bonus(?:es)?\b|"
    r"\bbonus(?:es)?\s+(?:plan|scheme|program|eligib|pay)\w*|\b(?:not|non)[\s-]optional\b", re.I)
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
    text = _WAIVER.sub(" ", _UNRELATED.sub(" ", text))
    if IGNORE_MARKERS.search(text):
        return "ignore"
    if NICE_MARKERS.search(text):
        return NICE
    if MUST_MARKERS.search(text):
        return MUST
    if RESPONSIBILITY_MARKERS.search(text):
        return "resp"
    return None


def _is_condition(text: str) -> bool:
    """True for "Preferred location", "Relocation bonus": not a title, and not a heading for skills."""
    return bool(_UNRELATED.search(text)) and _classify_heading(text) is None


def _has_requirement_content(line: str) -> bool:
    """True for a short line that states something ("Bachelor's degree required",
    "5+ years required", "PMP required") rather than naming a section."""
    return bool(education_level(line, allow_generic=True) or YEARS_RE.search(line)
                or find_terms(line, CERTIFICATIONS) or re.search(r"\d", line))


def _heading(line: str):
    """(kind, rest of line) if `line` starts a section, else None. kind is
    "ignore", "must", "nice", "resp" or "other" (a heading we don't classify,
    which returns to the default section)."""
    head, sep, rest = line.partition(":")
    if _own_mark(head) == (WAIVED, "alone"):
        return (WAIVED, rest.strip()) if sep else None                 # "Not required: Docker"
    if _is_condition(head):
        return None                                                    # "Preferred work arrangement: hybrid"
    if rest[:1].strip() and _recognised(head) and _own_mark(head)[1] == "after":
        return None                                                    # "Python required:Docker preferred"
    if sep and len(head) <= 50:
        kind = _classify_heading(head)
        if kind:
            return kind, rest.strip()
    if len(line) <= 50 and line.endswith(":"):
        return "other", ""
    if len(line) <= 40 and not find_terms(line, SKILLS) and not _has_requirement_content(line):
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
_NOT_TITLE_WORDS = re.compile(r"^(?:no|neither)\s(?!code\b)|\b(?:you|we|our|us|your|will|are|is)\b", re.I)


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
        first = re.split(rf"(?!{_DOT})[,.;:|(–—]| - ", line, maxsplit=1, flags=re.I)[0]
        first = _TITLE_PREFIX.sub("", first).strip()
        if (first and not is_section_heading(first) and not is_section_heading(line)
                and not _classify_heading(first) and not _is_condition(first) and _own_mark(first)[0] != WAIVED
                and len(first.split()) <= 8 and not _NOT_TITLE_WORDS.search(first)
                # "Python and SQL, neither is required": skills the line itself waives
                and not (_is_skill_item(first, 0) and _split_preferences(line, False, False)[0][0] == WAIVED)):
            return first[:80]
        if not is_section_heading(line):
            break  # the first real line isn't a title: don't go hunting further down
    return ""


def _is_choice_intro(line: str) -> bool:
    """A line like "Experience with at least two of the following:" that ends
    before its list starts (the options follow as bullets)."""
    if not (line.endswith(":") or re.search(r"\bfollowing\W*$", line, re.I)):
        return False
    quants = _quantifier_matches(line)
    return bool(quants) and not _skill_spans(line[quants[-1][0]:], with_go=True)


def _is_skill_item(line: str, extra_words: int = 2) -> bool:
    """A bullet that is just a skill ("Docker", "Terraform;", "Amazon Web Services (AWS)")."""
    if not line or len(line) > 60:
        return False
    spans = _skill_spans(line, with_go=True)
    if not spans:
        return False
    rest = line
    for start, end, _ in sorted(spans, reverse=True):
        rest = rest[:start] + " " + rest[end:]
    rest = re.sub(r"\([^)]*\)", " ", rest)
    rest = _LIST_WORDS.sub(" ", rest)
    return len(re.findall(r"[A-Za-z0-9]+", rest)) <= extra_words or not re.search(r"[A-Za-z]", rest)      # "Python 3.12"


def _merge_choice_lists(raw_lines):
    """Stripped lines, with a bulleted "at least N of the following:" list joined
    onto its intro line ("... following: AWS, Docker, Kubernetes") so it is read
    like the inline version. The list ends at the first line that isn't just a
    skill, or at a blank line. If the options are indented under the intro,
    a following bullet at the intro's own level is a separate requirement."""
    indent = lambda raw: len(raw) - len(raw.lstrip(" \t"))  # noqa: E731
    out, i = [], 0
    while i < len(raw_lines):
        line = raw_lines[i].strip(_BULLET)
        if line and _is_choice_intro(line):
            base = indent(raw_lines[i])
            items, j, nested = [], i + 1, None
            while j < len(raw_lines) and raw_lines[j].strip():
                item = raw_lines[j].strip(_BULLET)
                if not _is_skill_item(item):
                    break
                deeper = indent(raw_lines[j]) > base
                if nested is None:
                    nested = deeper
                if nested and not deeper:
                    break
                items += [sp[2] for sp in _skill_spans(item, with_go=True)]
                j += 1
            if items:
                out.append(line.rstrip(": ") + ": " + ", ".join(dict.fromkeys(items)))
                i = j
                continue
        out.append(line)
        i += 1
    return out


# "Must have: Django. Nice to have: Kubernetes." on one line: a label later in the line starts a new section.
_INLINE_LABEL = re.compile(
    r"(?<=[.;,|!?)—])[^\S\n]*(?=(?:must[ -]have|nice[ -]to[ -]have|good[ -]to[ -]have|required|preferred|minimum|basic|"
    r"essential|mandatory|desirable|optional|bonus)s?(?:[ -](?:skills?|qualifications?|requirements?|experience|points?))?[ ]?:)", re.I)


# "Docker is not required", "no Docker or Kubernetes needed", "you don't need Docker", "Python is required but Docker is not".
WAIVED = "waived"
_ASKED = (r"(?:(?:strictly|absolutely|necessarily|currently|really|even)\s+)?(?:required?|mandatory|essential|necessary|needed|expected|"
          r"a\s+must(?:[\s-]have)?|a\s+requirement|preferred|desirable|a\s+plus|a\s+bonus|nice\s+to\s+have)\b")
# One "not" or "neither" covers the markers linked to it: "not required, expected or preferred", "nor is it preferred".
_LINKED = rf"(?:(?:\s*,\s*{_ASKED})*\s*(?:/|,?\s*\b(?:or|nor)\s+(?:(?:is|are)\s+(?:it|they)\s+)?){_ASKED})*"
_LINK_MARK = re.compile(rf"\s*(?:,|/(?=\s*{_ASKED}))\s*(?:n?or\b\s*)?", re.I)
_DOT = r"(?:\.(?=(?:js|net)\b)|(?<=\d)\.(?=\d))"       # "Node.js", ".NET", "Python 3.12": not the end of a sentence
_LISTED = rf"(?:(?!(?:but|and|while|so)\b)(?:[^\s,;.:]|{_DOT})+\s+)"
# "no" that waives nothing: "no less than 3 years of Python is a must", "no doubt Python is essential".
_NOT_A_WAIVER = r"(?:(?:doubt|question|matter|problem|limit)\b|(?:less|fewer|more)\s+than\b)"
# These start a new clause: "no Docker access, meaning that Python is a must". After a comma, so do "just", "we" and "that".
_LINKS_CLAUSE = r"(?:which|meaning|so|hence|thus|therefore|then|because|since|although|though|while|whereas|where|however|instead)\b"
_NEW_CLAUSE = rf"(?:{_LINKS_CLAUSE}|(?:just|only|we|you|they|there|this|that)\b)"
# Not "Python with no supervision is essential", "(in no particular order) are essential" or "no other essential skills".
# "no no no ..." starts at its last "no": trying each one is slow.
_NO = rf"(?<!\bwith )(?<!\bto )(?<!\bin )(?<!\bunder )\bno\s+(?!no\s|{_NOT_A_WAIVER})(?:(?!{_LINKS_CLAUSE}){_LISTED}){{1,20}}?"
_NOT_IS = r"(?<!\bis )(?<!\bare )"
_WAIVER = re.compile(
    rf"(?:\bnot|n['’]t)\s+{_ASKED}{_LINKED}|\bneither\s+{_LISTED}{{0,20}}?{_ASKED}{_LINKED}|\bunnecessary\b|"
    rf"\bno\s+{_LISTED}{{1,20}}?{_NOT_IS}(?:required|needed|necessary)\b{_LINKED}|"
    rf"{_NO}(?:(?:that|which)\s+(?:is|are)\s+{_ASKED}|{_NOT_IS}(?:mandatory|essential)(?=\s*(?:n?or\b|[,;.)]|$))){_LINKED}|"
    # "There is no QA team" is complete, so what follows it is not waived: "there is no QA team Python testing is expected".
    rf"{_NOT_IS}(?<!['’]s )(?<!\bhave )(?<!\bhas ){_NO}(?:is|are)\s+{_ASKED}{_LINKED}|"
    r"\b(?:do(?:es)?\s+not|don['’]t|doesn['’]t|no)\s+need(?:\s+(?:for|to))?\b|"
    r"\b(?:is|are)(?:\s+not|n['’]t)(?:\s+either)?(?=\s*(?:[,.;)—]|$))", re.I)
# "No Docker, Kubernetes or Terraform required", "neither Docker, Kubernetes nor Terraform": one waiver, so its commas don't end it.
_LIST_ITEMS = (r"\s(?:(?!\b(?:required|needed|necessary|mandatory|essential|expected|preferred|optional|but)\b)"
               rf"(?:[^,;.\n]|,(?!\s*{_NEW_CLAUSE})|{_DOT})){{0,200}}?\s")
_WAIVED_LIST = re.compile(
    rf"\b(?:no|neither){_LIST_ITEMS}n?or\s(?:(?!\b(?:preferred|optional|but)\b)(?:[^,;.\n]|{_DOT})){{0,80}}?"
    rf"\b(?:required|needed|necessary|mandatory|essential|expected|(?:is|are)\s+{_ASKED})\b|\bneither{_LIST_ITEMS}nor\b", re.I)


# What a waiver is usually about, unlike "access" or "support".
_ABILITY = re.compile(r"\b(?:experience|expertise|knowledge|skills?|proficiency|familiarity|exposure|background|understanding|fluency|"
                      r"competenc(?:e|y)|qualifications?|certifications?|degrees?)\b", re.I)


def _join_waived(m) -> str:
    """One waived list as one item, unless its first item is a statement of its own: "no Docker access, Python or SQL is essential".
    After another noun it is a list only if the last item matches: "no Docker access, Kubernetes access or AWS access"."""
    first, joined = m[0].split(",")[0], m[0].replace(",", " or ")
    if re.search(r"\b(?:is|are)\b|^neither\b.*\bnor\b", first, re.I) and not re.search(r",\s*n?or\b", m[0], re.I):
        return m[0]                                                   # "neither remote nor hybrid, Python or SQL is essential"
    if first.lower().startswith("neither"):
        return joined
    if not _WAIVER.search(m.string[max(0, m.start() - 9):m.start()] + joined):
        return m[0]                                                   # "there is no Docker, Python or SQL is essential"
    spans = _skill_spans(first, with_go=True)
    noun = re.search(r"([a-z]\w*)\W*$", first[spans[-1][1]:], re.I) if spans else None      # "expertise" in "no Docker expertise"
    if not noun or _ABILITY.match(noun[1]):
        one_list = _recognised(first)
    else:
        last = re.split(r"\bn?or\s", m[0])[-1]
        one_list = re.search(rf"\b{noun[1]}\b", last, re.I) or noun[1].lower() == "training" and _ABILITY.search(last)
    return joined if one_list or re.search(r"(?:required|needed|necessary)$", m[0], re.I) else m[0]


# "no degree required" names what it waives. These have no subject of their own, so they are about the items before them, as
# "Docker, not required" is: "neither is required", "neither of these skills", "neither language", "no such tools".
_KIND = r"(?:skill|tool|language|framework|platform|certification|qualification|requirement)s?|technolog(?:y|ies)"
_REFERS_BACK = re.compile(
    rf"no\s+(?:need\b|such\s+(?:{_KIND})\b|(?:(?:is|are|longer)\s+)*{_ASKED})|neither\s+(?:of\s+(?:these|those|them|which)\b|"
    rf"(?:(?:is|are|of|the|two|above|former|latter|first|second|one|nor|degree|{_KIND})\s+)*{_ASKED})", re.I)
# "neither" about two items, unlike "Docker, which is neither required nor preferred".
_NEITHER_ITEM = re.compile(rf"\bneither\s+(?!{_ASKED})", re.I)
_MUST_WORD = re.compile(r"\b(?:required|must|mandatory|essential)\b", re.I)
# Words that leave a clause without content of its own: "(strongly preferred)", "This is a plus."
_FILLER = re.compile(
    rf"{_WAIVER.pattern}|\b(?:a|an|is|are|be|would|will|have|this|that|these|it|which|also|but|and|very|highly|strongly|big|huge|strong|"
    r"you|we|the|candidates?|should|experience|knowledge|skills?|with|of|in|if|has|having|for|role|points?)\b|\W+", re.I)
_AFTER_MARKER = (r"(?:(?<=required)|(?<=mandatory)|(?<=essential)|(?<=needed)|(?<=necessary)|(?<=preferred)|(?<=desirable)|"
                 r"(?<=optional)|(?<=a plus))")
# A full stop without a space only counts next to a marker: "Node.js" and "ASP.NET" are single words.
_CLAUSE_END = re.compile(rf"\n|;\s*|(?<!\be\.g)(?<!\bi\.e)(?<!\bincl)(?<!\betc)[.!?]\s+|{_AFTER_MARKER}[.!?]+(?=\w)|"
                         r"[.!?](?=(?:preferred|optional|nice\s+to\s+have|bonus|preferably|ideally|not\s+required)\b)", re.I)
# Commas and dashes, with or without spaces but not inside numbers; "and" after a marker ("Python required and Docker
# preferred"); and before "preferably", which is about what follows it.
_PIECE_END = re.compile(
    r"\s*(?:(?<!\d),|,(?!\d))\s*|(?<![\d\s])\s*[–—]\s*(?![\d\s])|(?<!\d)\s+-\s+(?!\d)|\s*[|•·]\s*|"
    rf"{_AFTER_MARKER}(?:\s+(?:and|but|while|with|though)\s+(?!not\b)|\s*[-/&+…:]+\s*(?=\w))|"
    r"(?<!would)\s+(?:(?:and|but|or)\s+)?(?=(?:preferably|ideally)\s+\w)", re.I)


def _names_skill(text: str) -> bool:
    return bool(_skill_spans(text, with_go=True) or find_terms(text, CERTIFICATIONS))


def _own_mark(piece: str):
    """(NICE, MUST, WAIVED or None, position) from the words of this piece. position is "before" when the marker comes before what
    it is about ("must have Django"), "whole" when it includes it ("no Docker needed"), "alone" when there is nothing else
    ("a plus"), otherwise "after"."""
    piece = _UNRELATED.sub(" ", piece)
    asked = _WAIVER.sub(lambda m: " " * len(m[0]), piece)             # "preferred but not required" is a preference
    m, mark = NICE_MARKERS.search(asked), NICE
    if not m:
        m, mark = _MUST_WORD.search(asked), MUST
    if not m:
        m, mark = _WAIVER.search(piece), WAIVED
    if not m:
        return None, ""
    before, after = (_FILLER.sub("", NICE_MARKERS.sub(" ", part)) for part in (piece[:m.start()], piece[m.end():]))
    if mark == WAIVED and not before and re.match(r"(?:no|neither)\b", m[0], re.I):
        if not _REFERS_BACK.match(m[0]) or _names_skill(m[0]):
            return mark, "whole"
        if _NEITHER_ITEM.match(m[0]) and not _names_skill(piece[m.end():]):
            return mark, "alone"                                      # "neither of these skills is required to apply"
    return mark, "after" if before else "before" if after else "alone"


def _about_two(text: str, pieces) -> bool:
    """True for "Python, SQL, neither is required": it is about both. After "Python, Docker or Kubernetes" the last item already
    holds both, and "neither certification" says nothing about the skills listed before."""
    return bool(_NEITHER_ITEM.search(text)) and not re.search(r"\b(?:degree|certification)", text, re.I) and not (
        len(_skill_spans(pieces[-1][1], with_go=True)) > 1 or find_terms(pieces[-1][1], CERTIFICATIONS))


def _mark_before(pieces, mark, undecided):
    """Give `mark` to the last of `pieces` and to the listed items before it, up to one that is decided or not just an item."""
    for piece in reversed(pieces):
        if piece[0] not in undecided and piece is not pieces[-1] or piece[2] or \
                mark == WAIVED and not (_is_skill_item(piece[1], 0) or find_terms(piece[1], CERTIFICATIONS)):
            break
        piece[0] = mark if piece[0] in undecided else piece[0]


def _split_preferences(line: str, labelled: bool, optional: bool):
    """[(NICE, MUST, WAIVED or None, text)] for a line with such wording, so that "Python required; AWS preferred" is one of
    each. None: the wording isn't about this part, so its section decides. `labelled`: the line began "Must have:".
    `optional`: it is in a preferred section, where "Docker (not required)" only repeats that.

    A marker covers its own clause, or its own item where a list says both. A plain list keeps one reading:
    "SQL, Tableau preferred" prefers both. shortcut: punctuation and word order, no grammar; use AI extraction for more."""
    line = re.sub(r"\(([^()]*)\)", lambda m: f"\n({m[1]}\n" if NICE_MARKERS.search(m[1]) or _WAIVER.search(m[1]) else m[0], line)
    clauses = []
    for raw in _CLAUSE_END.split(line):
        text = raw.strip(" ,(")
        if not text:
            continue
        mark, position = _own_mark(text)
        if clauses and mark in (NICE, WAIVED) and position == "alone":    # "Kubernetes (preferred)", "Kubernetes. A plus."
            if mark == WAIVED and not optional and _about_two(text, clauses[-1]):
                _mark_before(clauses[-1], WAIVED, (None, WAIVED))
            for piece in clauses[-1][-1:] if raw.startswith("(") else clauses[-1]:
                if piece[0] is None and not (mark == WAIVED and optional) or piece[0] == WAIVED:
                    piece[0] = mark
            continue
        pieces, carried = [], MUST if labelled and not clauses else None
        for part in _PIECE_END.split(text):
            mark, position = _own_mark(part)
            separate = bool(YEARS_RE.search(part) or education_level(part, allow_generic=True))   # a requirement of its own
            if not mark:
                pieces.append([None if separate and carried in (NICE, WAIVED) else carried, part, separate])
                continue
            if mark == WAIVED and position == "alone" and pieces and (optional or pieces[-1][0]):
                continue                                              # "Docker preferred, not required"
            if position == "alone" and pieces:
                pieces[-1][0] = mark
            one = mark == WAIVED and re.search(r"\bis\b|\bisn", part, re.I) and not (        # "Python, Docker is not required"
                position == "alone" and pieces and _about_two(part, pieces))
            if position not in ("before", "whole") and not one:           # also about the items listed before it
                _mark_before(pieces, mark, (None, WAIVED) if position == "alone" else (None,))   # "Docker, not required but preferred"
            if position != "alone" or not pieces:
                pieces.append([mark, part, separate])
            carried = mark if position == "before" or mark == NICE else None
        clauses.append(pieces)
    out = []
    for pieces in clauses:
        for i, (mark, part, _) in enumerate(pieces):
            if i and mark == out[-1][0]:
                out[-1] = (mark, f"{out[-1][1]}, {part}")
            else:
                out.append((mark, part))
    return [(None, line)] if all(mark is None for mark, _ in out) else out


def _split_contexts(job_text: str):
    """Yield (context, line, source) for each line of the job text.

    context is "must", "nice" or "ignore". source is "waived" for what the job says it doesn't need; otherwise it says where the line came from:
    "must" (a Basic/Required qualifications section), "preferred" (Preferred /
    Nice to have), "resp" (Key Responsibilities), "default" (anywhere else) or
    "ignore".

    Only qualification/requirement sections make must-haves. If the job text
    has such a section, everything outside it (intro text, responsibilities,
    unrecognised headings) is low weight, like nice-to-have. If it has none,
    text outside any section counts as must-have, so a one-line job
    description still works. What a line itself calls "preferred" / "a plus" is
    nice-to-have wherever it is (see _split_preferences).
    """
    lines = _merge_choice_lists(_INLINE_LABEL.sub("\n", job_text).splitlines())
    has_must_section = any((h := _heading(l)) and h[0] == MUST for l in lines if l)
    default = NICE if has_must_section else MUST
    section, source = default, "default"
    for line in lines:
        if not line:
            continue
        h = _heading(line)
        labelled = bool(h) and h[0] == MUST
        if h and h[0] == WAIVED and h[1]:
            # A label for its own clause only: read "Not required: X, but Y is" as "not required X; Y is".
            line, h = "not required " + re.sub(r"[,\s]+(?:but|while|whereas|however|though)\b,?\s*", "; ", h[1]), None
        if h:
            kind, rest = h
            section, source = {
                "ignore": ("ignore", "ignore"), MUST: (MUST, "must"), NICE: (NICE, "preferred"),
                "resp": (NICE, "resp"), "other": (default, "default"), WAIVED: ("ignore", WAIVED),
            }[kind]
            line = rest
            if not line:
                continue
        parts, line = [(None, line)], _WAIVED_LIST.sub(_join_waived, line)
        line = _WAIVER.sub(lambda m: _LINK_MARK.sub(" or ", m[0]), line)              # these don't end an item
        wording = _MUST_WORD if source == WAIVED else _WAIVER
        if (section != "ignore" or source == WAIVED) and (NICE_MARKERS.search(line) or wording.search(line)):
            if NICE_MARKERS.search(_WAIVER.sub(" ", line)) and not _recognised(line):
                parts = [(NICE, line)]
            else:
                parts = _split_preferences(line, labelled, source == "preferred")
        for mark, text in parts:
            ctx, src = section, source
            if mark == WAIVED:
                ctx, src = "ignore", WAIVED
            elif src == WAIVED and mark:                               # an explicit requirement below "Not required:"
                ctx, src = mark, "must" if mark == MUST else "preferred"
            elif ctx != "ignore":
                if mark == NICE or not mark and NICE_MARKERS.search(text) and not _recognised(text):
                    ctx, src = NICE, "preferred"
                elif src == "preferred" and (mark == MUST or _MUST_WORD.search(_WAIVER.sub(" ", text))):
                    ctx, src = MUST, "must"
            yield ctx, text, src


def _mask_certs(text: str) -> str:
    for name, aliases in CERTIFICATIONS.items():
        for term in [name] + aliases:
            text = term_pattern(term).sub(" ", text)
    return text


_OR_BETWEEN = re.compile(r"^\s*,?\s*(?:or|either)\s*$", re.I)

# Words that say how many of a list are needed: "at least one", "one or more",
# "any of", "at least two of", "3 or more of", "any two of", "two of the following".
_NUMBER_WORDS_Q = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                   "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
_COUNT = r"(\d{1,2}|" + "|".join(_NUMBER_WORDS_Q) + r")"
# Not a count of skills: "at least 2 years of ...", "3 months", "5%".
_NOT_UNIT = r"(?!\s*\+?\s*(?:years?|yrs?|months?|weeks?|days?|hours?|%|percent|degrees?)\b)"
_QUANTIFIERS = [
    re.compile(r"\bat\s+least\s+" + _COUNT + r"\b" + _NOT_UNIT, re.I),
    re.compile(r"\b(?:a\s+)?minimum\s+of\s+" + _COUNT + r"\b" + _NOT_UNIT, re.I),
    re.compile(r"\b" + _COUNT + r"\s+or\s+more\b" + _NOT_UNIT, re.I),
    re.compile(r"\bany\s+" + _COUNT + r"\s+of\b", re.I),
    re.compile(r"\b" + _COUNT + r"\s+of\s+the\s+following\b", re.I),
    re.compile(r"\b" + _COUNT + r"\s+of\b" + _NOT_UNIT, re.I),
    re.compile(r"\b(?:any\s+(?:one\s+)?of|either)\b", re.I),     # no number: any one is enough
]


def _count(word: str) -> int:
    word = word.lower()
    return int(word) if word.isdigit() else _NUMBER_WORDS_Q[word]


def _quantifier_matches(text: str):
    """[(end_position, needed)] for every count phrase in text, in order."""
    found = {}
    for pat in _QUANTIFIERS:
        for m in pat.finditer(text):
            needed = _count(m.group(1)) if m.groups() else 1
            # Drop a trailing "of" from the span so it stays inside the phrase.
            tail = re.match(r"\s+of\b", text[m.end():])
            end = m.end() + (tail.end() if tail else 0)
            if m.start() not in found or end > found[m.start()][0]:
                found[m.start()] = (end, max(1, needed))
    return [found[k] for k in sorted(found)]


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
    """Yield (needed, names) for each list of skills in one sentence.

    needed is how many of the names are required. A plain skill is (1, [name]).
    An either-of group is (1, [a, b, ...]): any one is enough. A count group,
    "at least two of AWS, Docker, Kubernetes, Terraform", is (2, [...]).
    A group of N names that needs N is not a group: each name is required.

    Groups come from:
      * a count phrase ("at least N", "N or more", "any of", "any N of", "N of
        the following", "one of", "either") followed by a list (commas, "and",
        "or", "/"): the whole list is one requirement;
      * "such as", "e.g.", "including", "like" followed by a list that
        contains "or": the examples are alternatives;
      * two skills joined directly by "or" ("Django or Flask").
    Everything else, including a plain "and" list or "such as A, B and C",
    stays one requirement per skill. Commas alone never merge skills, so in
    "Python, Django or Flask" Python is still required on its own."""
    quants = _quantifier_matches(clause)
    intro = _INTRO.search(clause)
    spans = _skill_spans(clause, with_go=bool(quants or intro))
    runs = _runs(clause, spans)
    # A stray capitalised "Go" outside a list is just a word.
    runs = [r for r in runs if len(r) > 1 or r[0][2] != "Golang"]
    prev_end = 0
    for run in runs:
        start, end = run[0][0], run[-1][1]
        names = list(dict.fromkeys(sp[2] for sp in run))
        before = clause[prev_end:start]
        offset = prev_end
        prev_end = end
        q = [(e - offset, n) for e, n in quants if offset <= e - 0 <= start and e - offset <= len(before)]
        i = [m for m in _INTRO.finditer(before)]
        has_or = any(_OR_WORD.search(clause[a[1]:b[0]]) for a, b in zip(run, run[1:]))
        if q and len(before) - q[-1][0] <= 120:
            needed = q[-1][1]
            if needed >= len(names):
                for name in names:                    # "at least 3 of A, B, C": all of them
                    yield 1, [name]
            else:
                yield needed, names                   # "at least two of ..."
        elif i and has_or and not before[i[-1].end():].strip(" :(,"):
            yield 1, names                            # "such as A, B or C"
        else:
            group = run[:1]                           # legacy: "A or B" next to each other
            for prev, cur in zip(run, run[1:]):
                if _OR_BETWEEN.match(clause[prev[1]:cur[0]]):
                    group.append(cur)
                else:
                    yield 1, list(dict.fromkeys(g[2] for g in group))
                    group = [cur]
            yield 1, list(dict.fromkeys(g[2] for g in group))


def _find_skills(text: str) -> List[str]:
    """Skill requirements in text: single names, either-of groups ("A or B") and
    count groups ("At least 2 of: A, B, C, D"); see `_skill_groups`."""
    singles, groups = set(), []
    for line in text.splitlines():
        for clause in _SENTENCE_SPLIT.split(line):
            for needed, names in _skill_groups(clause):
                if len(names) == 1:
                    singles.add(names[0])
                else:
                    joined = format_skill_group(needed, names)
                    if joined not in groups:
                        groups.append(joined)
    # Keep single skills in dictionary order (stable, readable), then groups.
    # An either-of group is redundant if one of its options is required on its
    # own (anyone meeting that already meets the group); a count group is not.
    keep = [g for g in groups
            if skill_spec(g)[0] > 1 or not any(o in singles for o in skill_options(g))]
    return [s for s in SKILLS if s in singles] + keep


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
    must_lines, nice_lines, waived_lines, other, other_nice = [], [], [], [], []
    for ctx, line, src in _split_contexts(job_text):
        if ctx == MUST:
            must_lines.append(line)
        elif ctx == NICE:
            nice_lines.append(line)
        elif src == WAIVED:
            waived_lines.append(line)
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
    # "Python or Docker" next to "Docker is not required" leaves Python.
    single = {s for s in must + req.nice_to_have_skills if len(skill_options(s)) == 1}
    gone = {o.lower() for s in _find_skills(_mask_certs("\n".join(waived_lines))) for o in skill_options(s) if o not in single}
    req.must_have_skills = without_skills(must, gone)
    req.nice_to_have_skills = [s for s in without_skills(req.nice_to_have_skills, gone) if s not in req.must_have_skills]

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


def waived(job_text: str) -> JobRequirements:
    """The skills, certifications and degree that the job text only mentions as not needed."""
    asked = extract_requirements(job_text)
    text = "\n".join(line for _, line, src in _split_contexts(prepare_job_text(job_text)) if src == WAIVED)
    kept = {o.lower() for s in asked.must_have_skills + asked.nice_to_have_skills for o in skill_spec(s)[1]}
    return JobRequirements(
        must_have_skills=[o for s in _find_skills(_mask_certs(text)) for o in skill_spec(s)[1] if o.lower() not in kept],
        certifications=[Certification(c) for c in find_terms(text, CERTIFICATIONS) if c not in {a.name for a in asked.certifications}],
        education_level=0 if asked.education_level else education_level(text, allow_generic=True) or 0)


def normalise(req: JobRequirements) -> JobRequirements:
    """Clean up requirements (e.g. from the AI): canonical skill names, no duplicates."""
    def dedupe(names, exclude=()):
        seen, out = {e.lower() for e in exclude}, []
        for n in names:
            # "Django or Flask" stays an either-of requirement, each option canonicalised.
            needed, options = skill_spec(n)
            c = format_skill_group(needed, [canonical_skill(p) for p in options])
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
