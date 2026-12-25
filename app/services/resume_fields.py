"""Best-effort extraction of basic structured fields from resume text.

Everything here is deliberately simple (regular expressions plus a built-in
skills dictionary) and never raises: when a field can't be found it comes
back blank ("" / [] / None). The full text is always stored as well, so
search and matching don't depend on these fields being perfect.

Main entry point: `extract_fields(text, headline="", name="")`.
"""
from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, Iterable, List, Optional, Tuple

from .negation import first_affirmed, is_negated

_LONG_BLANK = re.compile(r"\s{20,}")


def _shorten(match: "re.Match") -> str:
    run = match.group()
    return "\n\n" if run.splitlines()[0] != run else run[:20]        # a line break must stay a line break


def shorten_blanks(text: str) -> str:
    """Cut blank runs of 20 or more. Patterns with several optional gaps get far too slow on thousands of blanks."""
    return _LONG_BLANK.sub(_shorten, text)

# ---------------------------------------------------------------------------
# Skills dictionary
# ---------------------------------------------------------------------------
# Canonical name -> extra spellings to look for (the canonical name itself is
# always matched too). Matching is case-insensitive and whole-word.
# Very short or ambiguous words ("Go", "R", "C") are left out on purpose
# because they cause many false positives in normal English text.
SKILLS: Dict[str, Tuple[str, ...]] = {
    # Programming languages
    "Python": (),
    "Java": (),
    "JavaScript": ("JS", "ECMAScript"),
    "TypeScript": (),
    "C++": ("CPP",),
    "C#": ("C Sharp",),
    "Golang": (),
    "Rust": (),
    "Ruby": (),
    "PHP": (),
    "Kotlin": (),
    "Swift": (),
    "Scala": (),
    "SQL": (),
    "Bash": ("Shell scripting",),
    "MATLAB": (),
    # Web / frameworks
    "HTML": ("HTML5",),
    "CSS": ("CSS3",),
    "React": ("React.js", "ReactJS"),
    "Angular": ("AngularJS",),
    "Vue.js": ("Vue", "VueJS"),
    "Node.js": ("NodeJS",),
    "Django": (),
    "Flask": (),
    "Spring Boot": (),
    ".NET": ("dotnet", "ASP.NET"),
    "Ruby on Rails": ("Rails",),
    "GraphQL": (),
    "REST APIs": ("REST API", "RESTful"),
    # Data / ML
    "PostgreSQL": ("Postgres",),
    "MySQL": (),
    "MongoDB": ("Mongo",),
    "Redis": (),
    "Elasticsearch": (),
    "Snowflake": (),
    "Spark": ("Apache Spark", "PySpark"),
    "Hadoop": (),
    "Kafka": ("Apache Kafka",),
    "Airflow": ("Apache Airflow",),
    "dbt": (),
    "ETL": ("ELT",),
    "Data Warehousing": ("Data Warehouse",),
    "Pandas": (),
    "NumPy": (),
    "Machine Learning": ("ML",),
    "Deep Learning": (),
    "TensorFlow": (),
    "PyTorch": (),
    "scikit-learn": ("sklearn",),
    "NLP": ("Natural Language Processing",),
    "Data Analysis": ("Data Analytics",),
    "Statistics": (),
    "Tableau": (),
    "Power BI": ("PowerBI",),
    "Excel": ("Microsoft Excel", "MS Excel"),
    # Cloud / DevOps
    "AWS": ("Amazon Web Services",),
    "Azure": ("Microsoft Azure",),
    "GCP": ("Google Cloud", "Google Cloud Platform"),
    "Docker": (),
    "Kubernetes": ("K8s",),
    "Terraform": (),
    "Ansible": (),
    "Jenkins": (),
    "CI/CD": ("CI CD", "Continuous Integration"),
    "Git": ("GitHub", "GitLab"),
    "Linux": (),
    "DevOps": (),
    "Microservices": (),
    # Design / product / business
    "Figma": (),
    "UX Design": ("UX", "User Experience"),
    "UI Design": ("UI",),
    "Agile": (),
    "Scrum": (),
    "Jira": (),
    "Project Management": (),
    "Product Management": (),
    "Stakeholder Management": (),
    "Business Analysis": (),
    "Salesforce": (),
    "SAP": (),
    "Accounting": (),
    "Financial Modeling": ("Financial Modelling",),
    "Budgeting": (),
    "Marketing": (),
    "SEO": (),
    "Sales": (),
    "Customer Service": (),
    "Recruiting": ("Recruitment",),
    "Communication": (),
    "Leadership": (),
}


def _word_pattern(term: str) -> str:
    """Regex for `term` as a whole word.

    We can't use plain \\b because skills like "C++", "C#" and ".NET" start or
    end with punctuation. Instead, the term must not be glued to another
    letter/digit (or to + / # so "C" never matches inside "C++"). A leading
    "." also blocks a match, so "JS" doesn't fire inside "Node.js".
    """
    body = r"\s+".join(re.escape(part) for part in term.split())
    return rf"(?<![A-Za-z0-9_+#.]){body}(?![A-Za-z0-9_+#])"


# One compiled regex per canonical skill, built once at import time.
_SKILL_REGEXES = [
    (canonical, re.compile("|".join(_word_pattern(t) for t in (canonical, *aliases)),
                           re.IGNORECASE))
    for canonical, aliases in SKILLS.items()
]


def find_skills(text: str) -> List[str]:
    """Canonical skill names found in `text`, in dictionary order, no dupes.
    A skill only mentioned in a negated way ("No professional AWS experience")
    is not a skill the candidate has."""
    return [name for name, rx in _SKILL_REGEXES if first_affirmed(rx, text or "")]


# ---------------------------------------------------------------------------
# Phone
# ---------------------------------------------------------------------------
_PHONE_RES = [
    # International: +44 20 7946 0958, +1-555-010-1234 ...
    re.compile(r"(?<![\w+])\+\d[\d\s().-]{7,18}\d(?!\d)"),
    # North American: (555) 010-1234, 555.010.1234, 555 010 1234, 5550101234
    re.compile(r"(?<![\d\w])\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)"),
]


def find_phone(text: str) -> str:
    """First thing that looks like a phone number, or ""."""
    for rx in _PHONE_RES:
        m = rx.search(text or "")
        if m:
            return m.group(0).strip()
    return ""


# ---------------------------------------------------------------------------
# Location
# ---------------------------------------------------------------------------
_US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID",
    "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO",
    "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA",
    "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
}
# "Location: Austin, TX" / "Address - London, UK"
_LOCATION_LABEL_RE = re.compile(
    r"^\s*(?:location|address|based in|city)\s*[:\-]\s*(.+?)\s*$",
    re.IGNORECASE | re.MULTILINE)
# "Austin, TX" (city words in Title Case, then a 2-letter US state code). Words have a maximum length: "A.A.A.A."
# can start a word at every letter, and each start would read the rest of the line.
_CITY_STATE_RE = re.compile(r"\b([A-Z][a-zA-Z.']{1,40}(?:[ -][A-Z][a-zA-Z.']{1,40}){0,3}),\s*([A-Z]{2})\b")
# How many lines from the top we look at for an unlabelled "City, ST".
_HEADER_LINES = 15


def find_location(text: str) -> str:
    """Best-effort location (e.g. "Austin, TX"), or ""."""
    text = text or ""
    m = _LOCATION_LABEL_RE.search(text)
    if m:
        return m.group(1)[:100]
    header = "\n".join(text.splitlines()[:_HEADER_LINES])
    for m in _CITY_STATE_RE.finditer(header):
        if m.group(2) in _US_STATES:
            return f"{m.group(1)}, {m.group(2)}"
    return ""


# ---------------------------------------------------------------------------
# Years of experience
# ---------------------------------------------------------------------------
# Only a number of years that is *about experience* counts:
#   "8 years of experience", "5+ years of hands-on Python experience",
#   "Experience: 8 years", "with 7 years building APIs".
# "migrated ten years of archival data" or "a 4-year degree" do not.
_NUM = r"(\d{1,2}(?:\.\d)?)"
_YEARS = r"\s*\+?\s*(?:years?|yrs?)\b"
_EXPERIENCE_WORDS = (r"(?:experience|expertise|background|track\s+record|working|building|developing|designing|"
                     r"leading|managing|delivering|programming|engineering|practice)")
_EXPLICIT_RES = [
    re.compile(rf"\b{_NUM}{_YEARS}\s+(?:of\s+)?(?:[\w+#./&-]+\s+){{0,4}}?{_EXPERIENCE_WORDS}\b", re.I),
    re.compile(rf"\bexperience\s*(?:of|:|-|–)\s*(?:over\s+|more\s+than\s+|about\s+)?{_NUM}{_YEARS}", re.I),
    re.compile(rf"\b(?:with|over|nearly|almost|more\s+than|about)\s+{_NUM}{_YEARS}\s+(?:of\s+)?"
               rf"(?:[\w+#./&-]+\s+){{0,2}}?{_EXPERIENCE_WORDS}\b", re.I),
]
_EXPLICIT_RES.append(   # "10+ years in IT", "8 years as a developer" (at the start of a clause)
    re.compile(rf"(?:^|[,;(\n]|\b(?:with|over|nearly|almost|about|than)\s)\s*{_NUM}{_YEARS}\s+(?:in|as)\b",
               re.I | re.M))
_YEAR = r"(?:19|20)\d{2}"
# Optional month in front of a year: "Jan 2018", "January 2018", "03/2018"
_MONTH = r"(?:[A-Za-z]{3,9}\.?\s+|\d{1,2}/)?"
# "2018 - present", "Jan 2015 – Mar 2019", "2012 to 2016"
_RANGE_RE = re.compile(
    rf"{_MONTH}({_YEAR})\s*(?:-|–|—|to)\s*{_MONTH}({_YEAR}|present|current|now|today)\b",
    re.IGNORECASE)
_MAX_YEARS = 60  # anything above this is surely a parsing mistake

# Section headings, to tell jobs from school. Only date ranges in an employment
# section (or in a resume with no headings, outside any school line) count.
_EMPLOYMENT_HEADING = re.compile(
    r"^(?:(?:professional|relevant|work|employment|career|industry|clinical|nursing|medical|teaching|legal|culinary|"
    r"hospitality|retail|sales|trade|construction|site|field|management|military)\s+)?"
    r"(?:experience|history|background|employment)(?:\s+(?:history|summary))?$"
    r"|^(?:work|employment|career)\s+history$|^experience$|^professional\s+(?:experience|background)$", re.I)
_OTHER_HEADING = re.compile(
    r"^(?:education|academic\w*|qualifications?|degrees?|training|courses?|coursework|certifications?|"
    r"licen[sc]es?|projects?|personal\s+projects?|volunteer\w*|publications?|awards?|honou?rs|"
    r"skills|technical\s+skills|summary|profile|objective|interests|references|activities|"
    r"extracurricular\w*|languages)$", re.I)
_SCHOOL_WORDS = re.compile(
    r"\b(?:universit\w*|college|school|institute|academy|bachelor\w*|master\w*|ph\.?d|doctorate|"
    r"b\.?s\.?c?|b\.?a\.?|m\.?s\.?c?|m\.?b\.?a|diploma|degree|gpa|graduat\w*|undergraduate|"
    r"coursework|major(?:ed)?\s+in|minor\s+in|dean'?s\s+list|cum\s+laude|student)\b", re.I)

# A school is also a place to work: "Teacher of Mathematics, Moorcroft Academy, 2017 to present".
_SCHOOL_JOB = re.compile(r"^(?!.*\b(?:student|undergraduate|trainee|intern)\b).*\b(?:teacher|head\s+teacher|head\s+of|headmaster|headmistress|"
                         r"principal|professor|lecturer|librarian|nurse|counsell?or|caretaker|registrar|bursar)\b", re.I)


def _heading_kind(line: str) -> str:
    text = re.sub(r"[^A-Za-z ]", "", line).strip()
    if not text or len(text) > 40:
        return ""
    if _EMPLOYMENT_HEADING.match(text):
        return "work"
    if _OTHER_HEADING.match(text):
        return "other"
    return ""


_EDUCATION_HEADING = re.compile(
    r"^(?:education\w*|academics?|academic\s+(?:background|history|qualifications?)|degrees?)"
    r"(?:\s+(?:background|history|qualifications?|and\s+\w+|\w*training|certifications?))?$", re.I)
_EDUCATION_INLINE = re.compile(r"^\s*education\s*[:\-–]\s*(\S.*)$", re.I)
_EDUCATION_LINES, _EDUCATION_LINE_CHARS = 8, 200         # also the limits of the other excerpts
# "Skills: Python" starts another section, but these labels are normal inside an education section.
_ACADEMIC_LABEL = re.compile(r"^(?:academic\w*|qualifications?|degrees?|courses?|coursework|awards?|honou?rs)$", re.I)
# Section names _heading_kind doesn't know, by their last word: "Key Achievements", "Core Competencies".
_NEXT_SECTION = re.compile(
    r"^(?:[a-z]+\s+){0,3}(?:skills|experience|expertise|achievements|accomplishments|competenc(?:y|ies)|"
    r"strengths|highlights|projects)$", re.I)


def _ends_education(line: str) -> bool:
    """True if the line is, or starts with, the heading of another section."""
    head, *rest = re.split(r"\s*:\s*|\s+[-–—]\s+", line, maxsplit=1)
    if rest and rest[0] and _ACADEMIC_LABEL.match(head):
        return False
    return bool(_heading_kind(head) or _NEXT_SECTION.match(head) or section_of(line) not in ("", "education"))


def find_education(text: str) -> List[str]:
    """The lines of the resume's education section, as written; [] if it has no such section. Nothing is
    interpreted or guessed: a degree mentioned elsewhere is not picked up. Long sections end with "…".

    shortcut: sections are told apart by known heading names, so an unusual heading lets the lines after it
    through. Callers must present this as an approximate excerpt; a stored education field would replace it."""
    found, inside = [], False
    for raw in text.splitlines():
        line = raw.strip()
        letters = re.sub(r"[^A-Za-z ]", "", line).strip() if len(line) <= 60 else ""
        inline = _EDUCATION_INLINE.match(line)
        if inline:
            inside, line = True, inline.group(1)
        elif _EDUCATION_HEADING.match(letters):
            inside = True
            continue
        elif _ends_education(line):
            inside = False
        if inside and line:
            if len(found) == _EDUCATION_LINES:
                return found + ["…"]
            found.append(line if len(line) <= _EDUCATION_LINE_CHARS else line[:_EDUCATION_LINE_CHARS] + "…")
    return found


# Headings of any profession's resume, by what follows them. For showing a resume, not for reading fields: a wrong guess
# here only puts a line in bold or in an excerpt that is called approximate.
_SECTIONS = [(kind, re.compile(rf"^(?:{pattern})$", re.I)) for kind, pattern in (
    ("summary", r"(?:[a-z]+ ){0,2}(?:summary|profile|objective|statement|overview)|about(?: me)?"),
    ("other", r"(?:volunteer\w*|voluntary|community|research|project|personal|life)(?: [a-z]+)? (?:experience|work)"),
    ("experience", r"(?:[a-z]+ ){0,3}(?:experience|employment|(?:work|employment|career|job|professional) (?:history|background|record))"
                   r"|career|employment|positions held|appointments"),
    ("education", r"(?:[a-z]+ )?education(?: [a-z]+){0,3}|academic (?:background|history|record|qualifications?)|qualifications?|degrees?"),
    ("credentials", r"(?:[a-z]+ ){0,2}(?:certifications?|certificates?|licen[sc]es?|licensure|registrations?|credentials|accreditations?|"
                    r"admissions?|tickets)(?: (?:and )?[a-z]+){0,2}|qualifications? and (?:certificat\w+|licen[sc]es?|tickets)"),
    ("skills", r"(?:[a-z]+ ){0,3}(?:skills|competenc(?:y|ies)|strengths|expertise|proficiencies)(?: and [a-z]+)?|technologies|tools"),
    ("other", r"(?:[a-z]+ ){0,2}(?:projects|achievements|accomplishments|memberships|affiliations|publications|awards|training|courses|"
              r"interests|activities|responsibilities|matters|committees|highlights)(?: and [a-z]+)?|hono(?:u)?rs(?: and awards)?|languages|"
              r"referees|references|hobbies(?: and interests)?|volunteer(?:ing)?|pro bono|additional information|military service"))]
_BULLET = re.compile(r"^[-–—*•·▪◦‣●○■□➢✓]\s")


def section_of(line: str) -> str:
    """The kind of section this line is the heading of, or "". A heading stands alone, starts with a capital and is short."""
    line = line.strip()
    if not line or len(line) > 60 or line[0].islower() or line[-1] in ".,;" or _BULLET.match(line):
        return ""
    words = " ".join(re.sub(r"[^A-Za-z ]", " ", re.sub(r"[&/+]", " and ", line)).split())
    return next((kind for kind, pattern in _SECTIONS if pattern.match(words)), "") if len(words.split()) <= 6 else ""


def unwrap(text: str) -> str:
    """The text with sentences that a file broke at the edge of its page in one piece again: a line that starts in lower
    case after a long one goes on from it. Other line breaks stay."""
    lines: List[str] = []
    last = 0                                                    # how long the line above was in the file
    for line in text.split("\n"):
        if last >= 60 and line[:1].islower():
            lines[-1] += " " + line
        else:
            lines.append(line)
        last = len(line)
    return "\n".join(lines)


def resume_sections(text: str) -> List[Tuple[str, str, List[str]]]:
    """The resume's lines, all of them and as written, as (kind, heading, lines) in order. What comes before the first
    heading has the kind and heading ""."""
    sections: List[Tuple[str, str, List[str]]] = [("", "", [])]
    for line in unwrap(text).split("\n"):
        kind = section_of(line)
        if kind:
            sections.append((kind, line, []))
        else:
            sections[-1][2].append(line)
    return sections


def section_lines(sections, kind: str) -> List[str]:
    """What the sections of this kind say, as written but without blank lines and bullets; long ones end with "…"."""
    lines = [_BULLET.sub("", line.strip()) for k, _, body in sections if k == kind for line in body if line.strip()]
    return [line[:_EDUCATION_LINE_CHARS] + "…" * (len(line) > _EDUCATION_LINE_CHARS) for line in lines[:_EDUCATION_LINES]] \
        + ["…"] * (len(lines) > _EDUCATION_LINES)


def find_roles(sections) -> List[str]:
    """The positions in the experience sections, in the resume's own words: each line with a period ("2018 - present") and,
    where that line doesn't name the job, the lines beside it that do. Nothing is interpreted.

    shortcut: goes by the usual places of title, employer and dates, so an unusual layout can miss one or add a line.
    Callers must present this as approximate; stored positions would replace it."""
    lines = [line.strip() for kind, _, body in sections if kind == "experience" for line in body if line.strip()]

    def beside(i: int) -> bool:
        """Is line i there, and could it be the title or the employer?"""
        line = lines[i] if 0 <= i < len(lines) else ""
        return bool(line and len(line) <= 80 and line[0].isupper() and line[-1] not in ".:;" and not _BULLET.match(line)
                    and not _RANGE_RE.search(line))
    roles = []
    for i, line in enumerate(lines):
        dates = None if len(line) > 160 or _BULLET.match(line) else _RANGE_RE.search(line)
        if not dates:
            continue
        rest, entry = line[:dates.start()] + line[dates.end():], [line]
        if len(re.findall(r"[^\W\d_]{2,}", rest)) < 2:                      # the dates stand alone
            before = [j for j in (i - 2, i - 1) if beside(j) and (j == i - 1 or beside(i - 1))]
            entry = [lines[j] for j in before] + entry if before else entry + [lines[i + 1]] * beside(i + 1)
        elif not _TITLE_WORDS.search(rest):
            # The line with a known title; for any other title, the one between a lone employer and the first bullet.
            named = [j for j in (i - 1, i + 1) if beside(j) and _TITLE_WORDS.search(lines[j])]
            if not named and not re.search("[,|]", rest) and beside(i + 1) and i + 2 < len(lines) and _BULLET.match(lines[i + 2]):
                named = [i + 1]
            entry = [lines[j] for j in named[:1]] + entry
        roles.append(", ".join(part.strip(" ,|·-–—") for part in entry))
    return roles


def _merged_span(ranges: Iterable[Tuple[int, int]]) -> int:
    """Total years covered by possibly-overlapping (start, end) ranges."""
    total, cur_start, cur_end = 0, None, None
    for start, end in sorted(ranges):
        if cur_end is None or start > cur_end:
            if cur_end is not None:
                total += cur_end - cur_start
            cur_start, cur_end = start, end
        else:
            cur_end = max(cur_end, end)
    if cur_end is not None:
        total += cur_end - cur_start
    return total


def _employment_ranges(text: str, now: int) -> List[Tuple[int, int]]:
    """(start_year, end_year) of each date range that is employment: inside an
    experience section, or (when the resume has no section headings at all) not
    near a school word."""
    lines = text.splitlines()
    kinds = [_heading_kind(ln) for ln in lines]
    has_headings = any(kinds)
    section, ranges = "", []
    for i, line in enumerate(lines):
        if kinds[i]:
            section = kinds[i]
            continue
        if has_headings and section != "work":
            continue                                 # education, projects, skills, ...
        found = _RANGE_RE.findall(line)
        # Once per line, not per range: one line can hold thousands of ranges.
        if not found or _SCHOOL_WORDS.search(line if section == "work" else " ".join(lines[max(0, i - 1):i + 2])) \
                and not (section == "work" and _SCHOOL_JOB.search(line)):
            continue
        for start, end in found:
            start_year = int(start)
            end_year = int(end) if end.isdigit() else now
            if start_year <= end_year <= now:
                ranges.append((start_year, end_year))
    return ranges


def find_years_experience(text: str, current_year: Optional[int] = None) -> Optional[float]:
    """Years of professional experience, or None if the resume doesn't say.

    1. If the text states it ("8 years of experience"), use the largest such
       number (summaries usually state the overall total). Numbers that aren't
       about experience ("ten years of archival data") and negated or school
       statements don't count.
    2. Otherwise add up the *employment* date ranges ("2018 - present"),
       counting overlapping jobs once. Education dates never count, so an
       education-only resume reports None (unknown), not a number of years.
    """
    text = text or ""
    explicit = []
    breaks = [i for i, c in enumerate(text) if c == "\n"]
    school = {}                                      # (first, last) line of a match -> is school mentioned there?
    for rx in _EXPLICIT_RES:
        for m in rx.finditer(text):
            lines = first, last = bisect_left(breaks, m.start()), bisect_left(breaks, m.end())
            if lines not in school:                  # one line can hold thousands of matches
                school[lines] = bool(_SCHOOL_WORDS.search(
                    text, breaks[first - 1] + 1 if first else 0, breaks[last] if last < len(breaks) else len(text)))
            if school[lines] or is_negated(text, m.start(), m.end()):
                continue
            n = float(m.group(1))
            if 0 < n <= _MAX_YEARS:
                explicit.append(n)
    if explicit:
        return max(explicit)

    now = current_year or date.today().year
    ranges = _employment_ranges(text, now)
    if not ranges:
        return None
    years = _merged_span(ranges)
    return float(years) if 0 < years <= _MAX_YEARS else None


# ---------------------------------------------------------------------------
# Headline (job title)
# ---------------------------------------------------------------------------
_TITLE_WORDS = re.compile(
    r"\b(engineer|developer|programmer|architect|analyst|scientist|designer|"
    r"manager|director|consultant|specialist|administrator|lead|officer|"
    r"coordinator|accountant|recruiter|executive|associate|technician|"
    r"strategist|marketer|writer|editor|owner|founder|head|vp|president|"
    r"intern|assistant|representative|advisor|nurse|teacher|attorney|counsel|lawyer|solicitor|paralegal|clerk|chef|cook|"
    r"baker|server|bartender|electrician|plumber|carpenter|joiner|welder|mechanic|machinist|operator|driver|dispatcher|"
    r"supervisor|foreman|surveyor|inspector|therapist|pharmacist|physician|doctor|paramedic|dentist|veterinarian|caregiver|"
    r"carer|professor|lecturer|instructor|tutor|principal|librarian|counsell?or|social\s+worker|firefighter|guard|"
    r"receptionist|secretary|bookkeeper|auditor|buyer|planner|cashier|agent|broker|journalist|photographer|translator)s?\b",
    re.IGNORECASE)
_SKIP_LINE = re.compile(r"@|https?://|www\.|resume|curriculum vitae|\d{3}", re.IGNORECASE)


def find_headline(text: str, name: str = "") -> str:
    """First short line near the top that looks like a job title, or ""."""
    lines = [ln.strip(" \t|•-–") for ln in (text or "").splitlines()]
    lines = [ln for ln in lines if ln][:8]
    for line in lines:
        if name and line.lower() == name.strip().lower():
            continue
        if _SKIP_LINE.search(line) or len(line) > 60 or len(line.split()) > 8 or section_of(line):
            continue
        if _TITLE_WORDS.search(line):
            return line
    return ""


# ---------------------------------------------------------------------------
# All together
# ---------------------------------------------------------------------------
@dataclass
class ResumeFields:
    phone: str = ""
    location: str = ""
    headline: str = ""
    skills: List[str] = field(default_factory=list)
    years_experience: Optional[float] = None


def extract_fields(text: str, headline: str = "", name: str = "",
                   current_year: Optional[int] = None) -> ResumeFields:
    """All basic fields from resume text.

    `headline` is what the candidate typed in the form; if given it wins over
    anything guessed from the text. `name` is used only to avoid mistaking the
    candidate's name line for a headline.
    """
    text = shorten_blanks(text or "")
    return ResumeFields(
        phone=find_phone(text),
        location=find_location(text),
        headline=(headline or "").strip() or find_headline(text, name=name),
        skills=find_skills(text),
        years_experience=find_years_experience(text, current_year=current_year),
    )
