"""Best-effort extraction of basic structured fields from resume text.

Everything here is deliberately simple (regular expressions plus a built-in
skills dictionary) and never raises: when a field can't be found it comes
back blank ("" / [] / None). The full text is always stored as well, so
search and matching don't depend on these fields being perfect.

Main entry point: `extract_fields(text, headline="", name="")`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, Iterable, List, Optional, Tuple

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
    """Canonical skill names found in `text`, in dictionary order, no dupes."""
    return [name for name, rx in _SKILL_REGEXES if rx.search(text or "")]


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
# "Austin, TX" (city words in Title Case, then a 2-letter US state code)
_CITY_STATE_RE = re.compile(r"\b([A-Z][a-zA-Z.']+(?:[ -][A-Z][a-zA-Z.']+){0,3}),\s*([A-Z]{2})\b")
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
# "7 years", "10+ years", "5.5 yrs" (optionally "of experience")
_EXPLICIT_YEARS_RE = re.compile(r"\b(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:years?|yrs?)\b", re.IGNORECASE)
_YEAR = r"(?:19|20)\d{2}"
# Optional month in front of a year: "Jan 2018", "January 2018", "03/2018"
_MONTH = r"(?:[A-Za-z]{3,9}\.?\s+|\d{1,2}/)?"
# "2018 - present", "Jan 2015 – Mar 2019", "2012 to 2016"
_RANGE_RE = re.compile(
    rf"{_MONTH}({_YEAR})\s*(?:-|–|—|to)\s*{_MONTH}({_YEAR}|present|current|now|today)\b",
    re.IGNORECASE)
_MAX_YEARS = 60  # anything above this is surely a parsing mistake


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


def find_years_experience(text: str, current_year: Optional[int] = None) -> Optional[float]:
    """Years of experience, or None if unknown.

    1. If the text states it ("8 years of experience"), use the largest such
       number (summaries usually state the overall total).
    2. Otherwise add up the date ranges in the text ("2018 - present"),
       counting overlapping jobs only once.
    Note: education date ranges are counted too; this is only an estimate.
    """
    text = text or ""
    explicit = [float(n) for n in _EXPLICIT_YEARS_RE.findall(text)]
    explicit = [n for n in explicit if 0 < n <= _MAX_YEARS]
    if explicit:
        return max(explicit)

    now = current_year or date.today().year
    ranges = []
    for start, end in _RANGE_RE.findall(text):
        start_year = int(start)
        end_year = int(end) if end.isdigit() else now
        if start_year <= end_year <= now:
            ranges.append((start_year, end_year))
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
    r"intern|assistant|representative|advisor|nurse|teacher|attorney)s?\b",
    re.IGNORECASE)
_SKIP_LINE = re.compile(r"@|https?://|www\.|resume|curriculum vitae|\d{3}", re.IGNORECASE)


def find_headline(text: str, name: str = "") -> str:
    """First short line near the top that looks like a job title, or ""."""
    lines = [ln.strip(" \t|•-–") for ln in (text or "").splitlines()]
    lines = [ln for ln in lines if ln][:8]
    for line in lines:
        if name and line.lower() == name.strip().lower():
            continue
        if _SKIP_LINE.search(line) or len(line) > 60 or len(line.split()) > 8:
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
    return ResumeFields(
        phone=find_phone(text),
        location=find_location(text),
        headline=(headline or "").strip() or find_headline(text, name=name),
        skills=find_skills(text),
        years_experience=find_years_experience(text, current_year=current_year),
    )
