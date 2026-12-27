"""Best-effort extraction of basic structured fields from resume text.

Everything here is deliberately simple (regular expressions plus a built-in
skills dictionary) and never raises: when a field can't be found it comes
back blank ("" / [] / None). The full text is always stored as well, so
search and matching don't depend on these fields being perfect.

Main entry point: `extract_fields(text, headline="", name="")`.
"""
from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left
from dataclasses import dataclass, field
from datetime import date
from itertools import takewhile
from typing import Dict, Iterable, Iterator, List, NamedTuple, Optional, Tuple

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
    "Next.js": ("NextJS",),
    "Django": (),
    "Flask": (),
    "FastAPI": (),
    "Spring Boot": (),
    ".NET": ("dotnet", "ASP.NET"),
    "Ruby on Rails": ("Rails",),
    "GraphQL": (),
    "REST APIs": ("REST API", "RESTful"),
    # Data / ML
    "PostgreSQL": ("Postgres",),
    "MySQL": (),
    "SQL Server": ("MSSQL",),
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
    "GitHub Actions": (),
    "Prometheus": (),
    "Grafana": (),
    "Microservices": (),
    # Software engineering
    "Jest": (),
    "pytest": (),
    "MLOps": (),
    "Accessibility": ("WCAG", "a11y"),
    "Data Structures": ("Data Structure",),
    "Algorithms": ("Algorithm", "Algorithmic"),
    "Object-Oriented Design": ("Object Oriented Design", "Object-Oriented Programming", "Object Oriented Programming",
                               "Object-Oriented", "Object Oriented", "OOP", "OOD"),
    "Distributed Systems": ("Distributed System", "Distributed Computing"),
    "Databases": ("Database", "RDBMS", "NoSQL", "Relational Databases"),
    "Networking": ("Computer Networking", "Network Protocols", "TCP/IP"),
    # Security
    "SIEM": (),
    "Splunk": (),
    "Incident Response": (),
    "Network Security": (),
    "Threat Hunting": (),
    "Penetration Testing": ("Pen Testing", "Pentesting"),
    "Vulnerability Management": (),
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
    "Forecasting": ("Forecasts",),
    "Risk Management": (),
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
_STATES = {   # and the provinces of Canada, except "PE", which after a name or title is an engineer's licence
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID",
    "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO",
    "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA",
    "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
    "AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "QC", "SK", "YT",
}
# "Location: Austin, TX" / "Address - London, UK"
_LOCATION_LABEL_RE = re.compile(
    r"^\s*(?:location|address|based in|city)\s*[:\-]\s*(.+?)\s*$",
    re.IGNORECASE | re.MULTILINE)
# "Austin, TX", "San José, CA" (city words in Title Case, then a 2-letter code). Words have a maximum length: "A.A.A.A."
# can start a word at every letter, and each start would read the rest of the line.
_CITY_WORD = r"[A-ZÀ-ÖØ-Þ](?:[^\W\d_]|[.'’]){1,40}"
_CITY_STATE_RE = re.compile(rf"\b({_CITY_WORD}(?:[ -]{_CITY_WORD}){{0,3}}),\s*([A-Z]{{2}})\b")
# How many lines from the top we look at for an unlabelled "City, ST".
_HEADER_LINES = 15


def find_location(text: str) -> str:
    """Best-effort location (e.g. "Austin, TX"), or ""."""
    text = text or ""
    m = _LOCATION_LABEL_RE.search(text)
    if m:
        return m.group(1)[:100]
    header = unicodedata.normalize("NFC", "\n".join(text.splitlines()[:_HEADER_LINES]))
    for m in _CITY_STATE_RE.finditer(header):
        if m.group(2) in _STATES:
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
# Before the first year only a real month is taken, or "Officer 2018 - 2022" would lose the end of its title.
_CALENDAR_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|"
                   r"nov(?:ember)?|dec(?:ember)?)")
_MONTH_NAME = rf"(?:{_CALENDAR_MONTH}|spring|summer|fall|autumn|winter)\.?"
_FIRST_MONTH = rf"(?:\b{_MONTH_NAME}\s+|\b\d{{1,2}}/)?"
_RANGE_RE = re.compile(
    rf"{_FIRST_MONTH}({_YEAR})\s*(?:-|–|—|to)\s*{_MONTH}({_YEAR}|present|current|now|today)\b",
    re.IGNORECASE)
# The same period where the edge of a page or column broke it: "Mar 2021 - Dec / 2026". A line that begins with the dash belongs to
# it only if nothing but the end of the period follows, because "- 2020 award" is a bullet.
_BREAK = r"[^\S\n]*\n[^\S\n]*"
_GAP = rf"(?:{_BREAK}|[^\S\n]*)"
_BROKEN_RANGE_RE = re.compile(
    rf"(?:\b{_MONTH_NAME}{_GAP}|\b\d{{1,2}}/)?\b{_YEAR}"
    rf"(?:[^\S\n]*(?:[-–—]|to\b){_GAP}|{_BREAK}[-–—][^\S\n]*(?=[^\s\d]*[^\S\n]*\w+[).,]*[^\S\n]*$))"
    rf"(?:{_MONTH_NAME}{_GAP}|\d{{1,2}}/)?(?:{_YEAR}|present|current|now|today)\b", re.I | re.M)
_MAX_YEARS = 60  # anything above this is surely a parsing mistake


def join_periods(text: str) -> str:
    """The text with each period that a file broke over two lines in one piece, so that everything that reads lines finds it."""
    return _BROKEN_RANGE_RE.sub(lambda m: re.sub(_BREAK, " ", m[0]), text)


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
    r"^(?:[a-z]+\s+){0,3}(?:skills|experience|expertise|achievements|accomplishments|competenc(?:y|ies)|capabilities|"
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
    for raw in join_periods(text).splitlines():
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


# Time that is not paid work, even if the heading says "experience" or "work".
_UNPAID = (r"(?:[a-z]+ ){0,3}(?:volunteer\w*|voluntary|unpaid|charity|student|academic|educational|extracurricular|placement)"
           r"(?: [a-z]+){0,3} (?:experience|work|roles|positions|service|activities|involvement)")
# Headings of any profession's resume, by what follows them. Used to show a resume, and to end the employment section
# when years are added up; the latter ignores the headings that belong to one job (_WITHIN_JOB).
_SECTIONS = [(kind, re.compile(rf"^(?:{pattern})$", re.I)) for kind, pattern in (
    ("summary", r"(?:[a-z]+ ){0,2}(?:summary|profile|objective|statement|overview)|about(?: me)?"),
    ("other", _UNPAID + r"|(?:[a-z]+ ){0,2}(?:community|research|project|personal|life) (?:experience|work)"),
    # Not a job title ("Head of Guest Experience") or a skill ("Customer experience").
    ("experience", r"(?!(?:head|director|vp|lead|manager|chief) |.*\b(?:customer|user|guest|patient|client|employee) experience$)"
                   r"(?:[a-z]+ ){0,3}(?:experience|employment|(?:work|employment|career|job|professional) (?:history|background|record))"
                   r"|career|employment|positions held|appointments|military service"),
    ("education", r"(?!.*\b(?:experience|employment)\b)(?:[a-z]+ )?education(?: [a-z]+){0,3}|"
                  r"academic (?:background|history|record|studies|qualifications?)|qualifications?|degrees?"),
    ("credentials", r"(?:[a-z]+ ){0,2}(?:certifications?|certificates?|licen[sc]es?|licensure|registrations?|credentials|accreditations?|"
                    r"admissions?|tickets)(?: (?:and )?[a-z]+){0,2}|professional qualifications?|qualifications? and (?:certificat\w+|licen[sc]es?|tickets)"),
    ("skills", r"(?:[a-z]+ ){0,3}(?:skills|competenc(?:y|ies)|capabilities|strengths|expertise|proficiencies)(?: and [a-z]+)?|technologies|tools"),
    ("other", r"(?:[a-z]+ ){0,2}(?:projects|engagements|achievements|accomplishments|memberships|affiliations|publications|awards|training|courses|"
              r"placements|conferences|patents|scholarships|professional development|community (?:service|involvement|engagement)|"
              r"interests|activities|responsibilities|matters|committees|highlights)(?: and [a-z]+)?|hono(?:u)?rs(?: and awards)?|languages|"
              r"referees|references|hobbies(?: and interests)?|volunteer(?:ing)?|pro bono|additional information"))]
_WITHIN_JOB = re.compile(r"^(?:[a-z]+ ){0,2}(?:achievements|accomplishments|responsibilities|matters|highlights|tools|technologies)\b"
                         r"|^(?:key|selected|main|major|notable|client) (?:projects|engagements)$", re.I)
# "Licences" and "Board Certifications" name a section. "Tower crane certification" below it is one of its entries.
_GENERIC_HEADING = re.compile(
    r"^(?:(?:professional|technical|soft|hard|key|core|industry|board|state|current|relevant|additional|other|personal|computer|"
    r"language|management|and|education|academic|further|higher|continuing|formal|vocational|"
    r"selected|recent|research|projects|activities|certifications|certificates|licen[sc]es|licensure|registrations|credentials|accreditations|admissions|tickets|areas|of|clinical|"
    r"training|courses|skills|competenc(?:y|ies)|capabilities|strengths|expertise|proficiencies|tools|technologies)(?: |$))+$", re.I)
_EMPLOYER_NOUN = re.compile(r"\b(?:education|training|courses|projects|activities)\b", re.I)
_BULLET = re.compile(r"^[-–—*•·▪◦‣●○■□➢✓]\s")


def _heading_words(line: str) -> str:
    return " ".join(re.sub(r"[^A-Za-z ]", " ", re.sub(r"[&/+]", " and ", _RANGE_RE.sub(" ", line))).split())


def section_of(line: str) -> str:
    """The kind of section this line is the heading of, or "". A heading stands alone, starts with a capital and is short."""
    line = line.strip()
    if not line or len(line) > 60 or line[0].islower() or line[-1] in ".,;" or _BULLET.match(line):
        return ""
    words = _heading_words(line)
    if len(words.split()) > 6:
        return ""
    kind = next((kind for kind, pattern in _SECTIONS if pattern.match(words)), "")
    if not kind:
        return ""
    # "Admissions Officer", "Education Consultant, Cedar Works" and "Head of Training" are positions.
    title, dated = list(_TITLE_WORDS.finditer(words)), _RANGE_RE.search(line)
    if title and (dated or "," in line or title[-1].end() == len(words) or re.match(r"(?:head|director|vp|manager) ", words, re.I)):
        return ""
    # "Northside Training 2016 - 2019" is an employer. With dates, only the plain headings of one section are taken for one.
    if dated and not (_heading_kind(words) or _EDUCATION_HEADING.match(words) or _GENERIC_HEADING.match(words) or re.match(_UNPAID, words, re.I)):
        return ""
    return kind


def section_kinds(lines: List[str]) -> Iterator[str]:
    """section_of() each line, except for two things that only look like the next heading: an entry of a list ("Tower crane
    certification" below "Licences", "Communication skills" below "Skills"), and an employer beside a job's title ("Cedar Training")."""
    current = ""
    for i, line in enumerate(lines):
        kind = section_of(line)
        words = _heading_words(line) if kind else ""
        if kind and not _GENERIC_HEADING.match(words):
            if current in ("credentials", "skills") and (kind == current or current == "credentials" and re.search(r"\b(?:training|courses?)$", words, re.I)):
                kind = ""
            elif current == "experience" and _EMPLOYER_NOUN.search(words) and not (_heading_kind(words) or re.match(_UNPAID, words, re.I)) \
                    and any(len(near) <= 80 and not _BULLET.match(near) and _names_job(near)
                            for near in [above for above in lines[max(0, i - 1):i] if not _RANGE_RE.search(above)] + lines[i + 1:i + 2]):
                kind = ""
        if not _WITHIN_JOB.match(words):
            current = kind or current
        yield kind


def unwrap(text: str) -> str:
    """The text with sentences and periods that a file broke at the edge of its page in one piece again: a line that starts in
    lower case after a long one goes on from it. Other line breaks stay."""
    lines: List[str] = []
    last = 0                                                    # how long the line above was in the file
    for line in join_periods(text).split("\n"):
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
    lines = unwrap(text).split("\n")
    for line, kind in zip(lines, section_kinds(lines)):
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
        rest, entry = (line[:dates.start()] + line[dates.end():]).strip(" ,|·•-–—"), [line]
        if len(re.findall(r"[^\W\d_]{2,}", rest)) < 2:                      # the dates stand alone
            before = [j for j in (i - 2, i - 1) if beside(j) and (j == i - 1 or beside(i - 1))]
            entry = [lines[j] for j in before] + entry if before else entry + ([lines[i + 1]] if beside(i + 1) else [])
        elif not _TITLE_WORDS.search(rest):
            # The line with a known title; for any other title, the one between a lone employer and the first bullet.
            named = [j for j in (i - 1, i + 1) if beside(j) and _TITLE_WORDS.search(lines[j])]
            if not named and not re.search(r"[,|·•–—]|\s-\s", rest) and beside(i + 1) and i + 2 < len(lines) and _BULLET.match(lines[i + 2]):
                named = [i + 1]
            entry = [lines[j] for j in named[:1]] + entry
        roles.append(", ".join(part.strip(" ,|·-–—") for part in entry))
    return roles


def _merged_span(ranges: Iterable[Tuple[int, int]]) -> int:
    """What possibly-overlapping (start, end) ranges cover, each time once."""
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
_STUDENT_JOBS = (r"(?:nurse|teacher|midwife|paramedic|therapist|pharmacist|counsell?or|assistant|worker|technician|tutor|"
                 r"ambassador)\b")
# What says that a line in the work section is not a job: a degree, a student's place or volunteering.
_STUDY = re.compile(
    r"\b(?:volunteer(?!\s+(?:coordinator|manager|services|support)\b)|student(?=\s*(?:$|[,|(]|\s(?:at|of|in)\b|\s"
    + _STUDENT_JOBS + r"))|undergraduate|graduated|post-?graduate|"
    r"graduate\s+(?:student|certificate|diploma|degree|program\w*|studies)|bachelor\w*|(?:associate|doctor)(?:'?s)?\s+(?:of|in|degree)|juris|"
    r"doctorate|ph\.?d|diploma|degree|certificate|gpa|coursework|b\.s\.?c?|bsc|b\.a|m\.s\.?c?|msc|m\.?b\.?a|[bm]\.\s?ed|(?:ba|bs|ma|ms)\s+(?:in|of)|"
    r"(?-i:[BM]Ed|EdD|PGCE|BSN|MSN|LLB|LLM|MPhil)|major(?:ed)?\s+in|minor\s+in|dean'?s\s+list|cum\s+laude|"
    r"(?<!scrum )master(?:'?s)?(?!\s+(?:teacher|electrician|plumber|carpenter|joiner|welder|mechanic|machinist|technician|chef|baker)\b))\b", re.I)
_SCHOOL_TITLE = re.compile(r"\b(?:headmaster|headmistress|caretaker|registrar|bursar|scrum\s+master)\b", re.I)
_STUDY_SUBJECT = re.compile(r"\s+(?:training|education|leadership|preparation|studies|certification|development)\b", re.I)


_SCHOOL_NAME = re.compile(r"(?:\b[A-Z][\w'&.-]{0,30}\s+){1,5}(?i:University|College|School|Institute|Academy)\b|\b(?i:University\s+of)(?:\s+[A-Z][\w'-]{1,30}){1,3}")
# Jobs that students do at their own school, unless the resume says it was a regular one.
_CAMPUS_JOB = re.compile(r"\b(?:student|campus|tutor|trainee|intern|(?:lab|laboratory|teaching|research|library|support|services)\s+assistant)\b", re.I)
_STUDENT_TITLE = re.compile(r"\bstudent\s+(?=" + _STUDENT_JOBS + ")", re.I)
# How a resume says that a job was a regular or an unpaid one: _status.
_NO_PAY = re.compile(r"\b(?:un-?(?:paid|salaried)|(?:not|non|never|no|without|isn['’]t|wasn['’]t)[\s-]+(?:\w+\s+)?(?:paid|pay|salary|salaried|wages?)"
                     r"|(?:paid|salaried)\s?[:-]\s?(?:no|none|never|not)(?!\s?\w))\b")
_VOLUNTEERS_STAFF = re.compile(r"\bvolunteer(?=\s+(?:coordinator|manager|services|support)\b)")
_PART_BREAK = re.compile(r"[,;|/()\[\]]|:(?!\s?no)|\s[-–—]+(?=\s)|\b(?:as|but|became|to)\b")
_UNPAID_WORDS = {"unpaid", "volunteer", "voluntary"}
_REGULAR_WORDS = {"paid", "salaried", "full-time", "permanent", "staff"}
_POSTS = set("work position placement role post job internship traineeship employment apprenticeship residency fellowship practicum rotation "
             "secondment assistantship co-op".split())
_STATUS_WORDS = _UNPAID_WORDS | _REGULAR_WORDS | _POSTS | set(
    "part-time temporary summer seasonal casual hourly fully a an and employee contract basis".split())
_AFTER_POST = {"year", "program", "programme", "scheme", "experience"}          # "placement year", "work experience"
_WHERE = set("at in with within on for of by per under during through from".split())
_PAID_FOR = set("and tuition fees leave travel expenses".split())               # "paid tuition and placement" pays for something else
_JOB_TITLE_END = re.compile(rf"(?:{_TITLE_WORDS.pattern}|\b{_STUDENT_JOBS})(?<!s)$", re.I)


def _post(words: List[str]) -> List[str]:
    """The words up to the first "at", "in", ... without what describes the post: "paid clinical placement at Elm" is "paid placement".
    Empty where they name no post or title, so that nothing more can be told from them."""
    all_words, title = words, list(takewhile(lambda w: w not in _WHERE, words))
    more = words[len(title) + 1:]
    if more and words[len(title)] in ("on", "in") and {"paid", "salaried", "unpaid"}.intersection(more[:2]) and _JOB_TITLE_END.search(" ".join(title)):
        title += takewhile(lambda w: w not in _WHERE, more)                     # "Student Nurse on paid clinical placement"
    words = title
    while len(words) > 1 and words[-1] in _AFTER_POST and words[-2].removesuffix("s") in _POSTS:
        words.pop()
    if not words or words[-1] in ("paid", "salaried") and more and all_words[len(words)] in ("by", "per"):      # "paid by the hospital"
        return words if set(words) <= _STATUS_WORDS else []
    post = words[-1].removesuffix("s")
    if post not in _POSTS or post != words[-1] and "unpaid" in words:           # "Coordinator, unpaid placements" arranges them
        return words if words[0] != "staff" and _JOB_TITLE_END.search(" ".join(words[-2:])) else []       # "staff supervisor on site"
    paid = next((n for n in range(len(words) - 2, -1, -1) if words[n] in ("paid", "salaried", "permanent", "unpaid")), None)
    return [] if paid is None or _PAID_FOR.intersection(takewhile(lambda w: w not in _POSTS, words[paid + 1:])) else words[:paid + 1] + [post]


def years_text(years: float) -> str:
    """"1 year", "2.5 years"."""
    return f"{years:g} year{'' if years == 1 else 's'}"


def _status(entry: str) -> str:
    """What the entry says about its job: "unpaid", "regular" or "" (nothing, or not clear).

    The entry is read in its parts ("Nurse", "unpaid staff placement"). A status is about the job where the part holds status words
    only, or status words before or after a job's title, or names a paid or unpaid post ("paid clinical placement at Elm", _post);
    elsewhere it is about something else ("trained paid staff", "Unpaid Carers Trust"). Unpaid also counts where the entry begins
    with it or a part ends with it, and wins over any other status."""
    text = re.sub(r"\b(full|part) time\b", r"\1-time", " ".join(_RANGE_RE.sub(" , ", entry).lower().split()))
    text = _NO_PAY.sub("unpaid", re.sub(r"\b(fully|hourly)-paid\b", r"\1 paid", text))
    text = _VOLUNTEERS_STAFF.sub("volunteers", text.replace("from unpaid", "from"))
    regular, first = False, True
    for part in _PART_BREAK.split(text):
        words = [w for w in re.findall(r"[^\W_][\w'’&.-]*", part) if not w[0].isdigit()]
        if not words:
            continue
        for phrase in (words, _post(words)):
            before = list(takewhile(_STATUS_WORDS.__contains__, phrase))
            after = list(takewhile(_STATUS_WORDS.__contains__, reversed(phrase[len(before):])))
            rest = phrase[len(before):len(phrase) - len(after)]
            of_job = not rest or bool(_JOB_TITLE_END.search(" ".join(rest[-2:])))
            if _UNPAID_WORDS.intersection(after) and (of_job or phrase is words) or (of_job or first) and _UNPAID_WORDS.intersection(before):
                return "unpaid"
            regular = regular or of_job and bool(_REGULAR_WORDS.intersection(before + after))
        first = False
    return "regular" if regular and "unpaid" not in text else ""


def _school(line: str) -> str:
    """The first school the line names, in lower case, or ""."""
    m = _SCHOOL_NAME.search(line[:_EDUCATION_LINE_CHARS])
    return " ".join(m.group().lower().split()).removeprefix("the ") if m else ""


class _Period(NamedTuple):
    """A period in the resume. `start` and `end` count months, and `end` is the month after the last. Where the resume gives only
    years, or a month at one end only, both are the Januaries, so that "2018 - 2022" is four years."""
    start: int
    end: int
    years: Tuple[int, int]
    exact: bool                                                 # are both months known?


# The whole word: "Decoy 2020" names no month.
_MONTH_NUMBER = re.compile(rf"\b(?:({_CALENDAR_MONTH})(?![a-z])|(\d{{1,2}})/)", re.I)


def _month(text: str) -> int:
    """1 to 12, or 0 if the text names no month."""
    m = _MONTH_NUMBER.search(text)
    number = 0 if not m else int(m[2]) if m[2] else "janfebmaraprmayjunjulaugsepoctnovdec".index(m[1][:3].lower()) // 3 + 1
    return number if number <= 12 else 0


def _periods(line: str, today: date) -> List[_Period]:
    found = []
    for m in _RANGE_RE.finditer(line):
        years = first, last = int(m[1]), int(m[2]) if m[2].isdigit() else today.year
        months = _month(line[m.start():m.start(1)]), _month(line[m.end(1):m.start(2)]) if m[2].isdigit() else today.month
        if not first <= last <= today.year:
            continue
        if all(months):
            # A job can't have lasted longer than until today, whatever end it gives.
            start, end = first * 12 + months[0] - 1, min(last * 12 + months[1], today.year * 12 + today.month)
            if start < end:
                found.append(_Period(start, end, years, True))
        else:
            found.append(_Period(first * 12, last * 12, years, False))
    return found


def _enrolments(lines: List[str], sections: List[str], today: date) -> Dict[str, List[_Period]]:
    """When the person studied at each school, by the education section. Only a period with a start and an end counts, on the
    line of the school or on the next line that has one."""
    enrolled: Dict[str, List[_Period]] = {}
    school, periods, section = "", [], ""
    for line, kind in zip(lines, sections):
        section = kind or section
        if kind or section != "education":
            school, periods = "", []
            continue
        named, dated = _school(line), _periods(line, today)
        school, periods = named or school, dated or periods
        if school and periods:
            enrolled.setdefault(school, []).extend(periods)
            school, periods = "", []
    return enrolled


def _without(period: _Period, others: List[_Period]) -> List[Tuple[int, int]]:
    """What is left of the period outside the others. Months are compared where the period has them; another that ends in "2020"
    then goes on to the end of that year, because its month isn't known."""
    left = [period[:2]]
    for other in others:
        start, end = other[:2] if period.exact and other.exact else (other.years[0] * 12, (other.years[1] + period.exact) * 12)
        left = [part for a, b in left for part in ((a, min(b, start)), (max(a, end), b)) if part[0] < part[1]]
    return left


def _studies(line: str, entry: str) -> bool:
    """Is this line of the entry about study or volunteering? "Paid Student Nurse" is a job, "Full-time student" is not."""
    return bool(_STUDY.search(_STUDENT_TITLE.sub("", line) if _status(entry) == "regular" else line))


def _names_job(line: str, employer: str = "") -> bool:
    """Is this the title of a job, not a degree ("Master of Education in Teacher Leadership") or a student's place?
    `employer` is the line beside it, which may say that the job is paid."""
    titled = any(not _STUDY_SUBJECT.match(line, m.end()) for m in _TITLE_WORDS.finditer(line)) or _SCHOOL_TITLE.search(line)
    return bool(titled) and not _studies(line, f"{line} {employer}")


def _employment_ranges(text: str, today: date) -> List[Tuple[int, int]]:
    """(start, end) in months (_Period) of each date range that is employment: inside an
    experience section, or (when the resume has no section headings at all) not
    near a school word. In an experience section a school is an employer where the line, or the title beside it, names a job.
    Only for a student's job (_CAMPUS_JOB) at a school are the years left out in which the education section says the
    person was enrolled at that same school."""
    lines = text.splitlines()
    sections = list(section_kinds(lines))
    kinds = [_heading_kind(ln) for ln in lines]
    for i, kind in enumerate(sections):
        if kind not in ("", "summary") and not kinds[i] and not _WITHIN_JOB.match(_heading_words(lines[i])):
            kinds[i] = "work" if kind == "experience" else "other"
        sections[i] = kind or kinds[i]
    has_headings = any(kinds)
    section, ranges, taken, enrolled = "", [], -1, _enrolments(lines, sections, today)
    outline: List[tuple] = []                        # the entries a bullet can stand under: (level, periods, skipped, not a job, studying)

    def plain(j: int) -> bool:
        """Can line j be the title or the employer of the dates beside it, and is it of no other entry?"""
        line = lines[j].strip() if taken < j < len(lines) else ""
        return bool(line) and len(line) <= 80 and not kinds[j] and not _BULLET.match(line) and not _RANGE_RE.search(line)

    def title_beside(i: int) -> int:
        """The line above or below that names the job at the employer in line i, or -1."""
        return next((j for j in (i - 1, i + 1) if plain(j) and _names_job(lines[j], lines[i])
                     and not (j > i and _RANGE_RE.fullmatch("".join(lines[j + 1:j + 2]).strip()))), -1)
    for i, line in enumerate(lines):
        if kinds[i]:
            section, outline = kinds[i], []
            continue
        if has_headings and section != "work":
            continue                                 # education, projects, skills, ...
        # Once per line, not per range: one line can hold thousands of ranges.
        if not _RANGE_RE.search(line):
            if outline and plain(i) and line.strip()[0].isupper() and ":" not in line and _names_job(line):
                outline = []                         # the title of another job, without dates
            continue
        if section != "work":
            if not _SCHOOL_WORDS.search(" ".join(lines[max(0, i - 1):i + 2])):
                ranges += [period[:2] for period in _periods(line, today)]
            continue
        if section_of(line.partition(":")[0]) in ("education", "credentials", "other"):
            continue                                 # "Volunteer work: Food bank 2015 - 2020"
        named, periods = _names_job(line), _periods(line, today)
        text = line.strip()
        bullet = text[0] if _BULLET.match(text) else ""
        # Deeper is below, and so is another mark at the same depth. Any other bullet, or a line without one, ends the entries before it.
        level = (len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip()), bullet) if bullet else (-1, "")
        peer = next((n for n, (other, *_) in enumerate(outline) if other[0] > level[0] or other == level), len(outline))
        outline = outline[:peer] if bullet else []
        _, span, skipped, not_a_job, studying = outline[-1] if outline else ((), [], False, False, [])
        # A bullet belongs to the entry above it. One that names a job is a job of its own, unless the one above is unpaid or a
        # student's, covers its years, and the bullet doesn't say that it was a regular job.
        own = not outline or named and not ((not_a_job or studying) and _status(text) != "regular" and all(
            any(it.years[0] <= p.years[0] and p.years[1] <= it.years[1] for it in span) for p in periods))
        if own:
            alone = not re.search(r"[^\W\d_]{2}", _RANGE_RE.sub("", line))
            if alone:                                # title and employer have lines of their own, above the dates or below
                beside = [j for j in (i - 2, i - 1) if plain(j) and plain(i - 1)] or [j for j in (i + 1, i + 2) if plain(i + 1) and plain(j)]
            else:
                beside = [j for j in [-1 if named else title_beside(i)] if j >= 0]
            entry = [text, *(lines[j].strip() for j in beside)]
            whole = ", ".join(entry)
            school = _SCHOOL_WORDS.search(whole)
            not_a_job = any(_status(part) == "unpaid" or school and _studies(part, whole) for part in entry)
            skipped = not_a_job or bool(school and not (named or beside))
            student = _CAMPUS_JOB.search(whole) and _status(whole) != "regular"
            near = entry + [lines[j] for j in (i + 1, i - 1) if plain(j)] if student else []        # "Lab Assistant 2019 - 2021", then the school
            studying = enrolled.get(next(filter(None, map(_school, near)), ""), [])
            taken = max([taken, i, *beside])
            outline.append((level, periods, skipped, not_a_job, studying))
        if not skipped:
            ranges += [part for period in periods for part in (_without(period, studying) if studying else [period[:2]])]
    return ranges


def find_years_experience(text: str, current_year: Optional[int] = None) -> Optional[float]:
    """Years of professional experience, or None if the resume doesn't say.

    1. If the text states it ("8 years of experience"), use the largest such
       number (summaries usually state the overall total). Numbers that aren't
       about experience ("ten years of archival data") and negated or school
       statements don't count.
    2. Otherwise add up the *employment* date ranges ("2018 - present"),
       counting overlapping jobs once, in months where both ends of a period
       name one ("Jan 2023 - Dec 2026" is four years, "Jun 2020 - Dec 2022" 2.5)
       and in whole years otherwise. The total is rounded down to a tenth of a
       year, once and not for each job. Education dates never count, so an
       education-only resume reports None (unknown), not a number of years.
    """
    text = join_periods(text or "")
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

    # A given year is taken as a whole one. shortcut: only tests give one; pass a date once anything needs the month.
    years = _merged_span(_employment_ranges(text, date(current_year, 12, 31) if current_year else date.today())) * 10 // 12 / 10
    return years if 0 < years <= _MAX_YEARS else None


# ---------------------------------------------------------------------------
# Headline (job title)
# ---------------------------------------------------------------------------
_SKIP_LINE = re.compile(r"@|https?://|www\.|resume|curriculum vitae|\d{3}", re.IGNORECASE)


def _fits_headline(line: str) -> bool:
    """Short, and without what a contact line or a document title has. A guessed headline is shown in lists."""
    return not _SKIP_LINE.search(line) and len(line) <= 60 and len(line.split()) <= 8


def find_headline(text: str, name: str = "") -> str:
    """First short line near the top that looks like a job title, else the title of the first position under "Experience",
    which is usually the current one; or ""."""
    lines = [ln.strip(" \t|•-–") for ln in (text or "").splitlines()]
    lines = [ln for ln in lines if ln][:8]
    for line in lines:
        if name and line.lower() == name.strip().lower():
            continue
        if not _fits_headline(line) or section_of(line):
            continue
        if _TITLE_WORDS.search(line):
            return line
    first = next(iter(find_roles(resume_sections(text or ""))), "")
    if _status(first) == "unpaid":
        return ""
    parts = (part.strip() for part in re.split(r"[|·•,()]|\s[-–—]\s", _RANGE_RE.sub(",", first)))
    return next((part for part in parts if _fits_headline(part) and _names_job(part, first)), "")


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
