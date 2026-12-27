"""Is this a software developer / engineer job title, and how close is it?

Used for role fit when the job title is a software title ("Senior Software
Engineer", "Backend Engineer", "Python Developer"). Backend, frontend,
full-stack and other developer or engineer titles in software count as related
to each other; mechanical/civil/sales engineers and managers do not.

kind:
  "exact"    a software engineer / developer / programmer / architect title
  "related"  a software-flavoured developer or engineer title (backend,
             frontend, full-stack, web, mobile, devops, data, "Python
             developer", or a bare "developer")
  "field"    mentions software but isn't an engineer/developer role
             ("Software Tester")
  ""         unrelated
"""
from __future__ import annotations

import re
from typing import List, Set, Tuple

from ..resume_fields import resume_sections

_REPLACEMENTS = [
    (r"back[\s-]?end", "backend"), (r"front[\s-]?end", "frontend"), (r"full[\s-]?stack", "fullstack"),
    (r"dev[\s-]?ops", "devops"), (r"site\s+reliability", "sre"), (r"machine\s+learning", "ml"),
    (r"\.net", "dotnet"), (r"c#", "csharp"), (r"c\+\+", "cpp"), (r"node\.?js", "nodejs"),
]

# Role nouns, and words after them that turn the title into something else
# ("Engineering Manager", "Developer Relations", "Sales Engineer").
_NOUNS = {"developer", "developers", "programmer", "programmers", "engineer", "engineers",
          "engineering", "architect", "architects", "development", "dev"}
_BARE_OK = {"developer", "developers", "programmer", "programmers"}
_NOT_AFTER = {"manager", "managers", "director", "recruiter", "recruiting", "relations", "advocate",
              "evangelist", "sales"}
# Qualifiers that make a "<qualifier> developer/engineer" a software role.
SOFTWARE_QUALIFIERS = {
    "software", "backend", "frontend", "fullstack", "web", "mobile", "ios", "android", "application",
    "applications", "platform", "devops", "sre", "cloud", "api", "data", "ml", "ai", "game",
    "python", "java", "javascript", "typescript", "golang", "ruby", "php", "kotlin", "swift", "rust",
    "scala", "csharp", "cpp", "dotnet", "nodejs", "node", "react", "angular", "vue", "django",
    "flask", "spring",
}
# "<x> developer" where x makes it something else.
_NON_SOFTWARE_DEVELOPER = {"business", "product", "property", "real", "estate", "talent", "curriculum",
                           "community", "sales", "leadership", "career", "fundraising", "film", "photo"}

# Words that show a resume line is a sentence about work, not a job title.
_SENTENCE_WORDS = re.compile(
    r"\b(?:worked|work|working|collaborat\w*|managed|managing|partner\w*|mentor\w*|reported|"
    r"supervis\w*|with|using|for|by|our|the|a|an|to|of)\b", re.I)


# Words that mean the person is learning the field or only aspiring to it.
_NOT_A_JOB = {"student", "students", "trainee", "apprentice", "aspiring", "bootcamp", "seeking", "looking"}


def _tokens(line: str) -> List[str]:
    text = (line or "").lower()
    for pattern, repl in _REPLACEMENTS:
        text = re.sub(pattern, repl, text)
    return re.findall(r"[a-z0-9]+", text)


def classify_title(line: str) -> Tuple[str, Set[str]]:
    """(kind, qualifiers) for one title-like string. qualifiers are the
    software specialties named in it (e.g. {"backend", "python"})."""
    tokens = _tokens(line)
    best, quals = "", set()
    for i, tok in enumerate(tokens):
        if tok not in _NOUNS:
            continue
        if i + 1 < len(tokens) and tokens[i + 1] in _NOT_AFTER:
            continue
        window = tokens[max(0, i - 3):i]
        found = {w for w in window if w in SOFTWARE_QUALIFIERS}
        if "software" in window:
            return ("field", found) if _NOT_A_JOB.intersection(tokens) else ("exact", found)
        if found:
            if best != "related":
                best, quals = "related", found
            else:
                quals |= found
        elif tok in _BARE_OK and (not window or window[-1] not in _NON_SOFTWARE_DEVELOPER):
            if best != "related":
                best, quals = "related", set()
    if best and _NOT_A_JOB.intersection(tokens):
        return "field", quals              # "Software Engineering Student": studying it, not doing the job
    if best:
        return best, quals
    if "software" in tokens:
        return "field", {"software"}
    return "", set()


def title_lines(headline: str, text: str) -> List[str]:
    """Places a candidate's job titles can be: the headline plus short,
    non-bullet lines of the resume that read like titles rather than sentences
    ("Lead Backend Engineer, Northwind Widgets (2020 - present)")."""
    lines = [headline] if headline else []
    # "B.S. in Software Engineering" under Education is a degree, not a job held.
    for raw in [line for kind, _, body in resume_sections(text or "") if kind != "education" for line in body]:
        line = raw.strip()
        if not line or len(line) > 80 or line[0] in "•*·-–—>":
            continue
        if _SENTENCE_WORDS.search(line):
            continue
        lines.append(line)
    return lines


# Credit for role fit when the job title is a software title.
EXACT_CREDIT, SAME_SPECIALTY_CREDIT, RELATED_CREDIT, FIELD_CREDIT = 1.0, 1.0, 0.75, 0.5


def role_fit(job_title: str, headline: str, text: str) -> Tuple[float, str]:
    """(credit, detail) for a software job title against a candidate."""
    job_kind, job_quals = classify_title(job_title)
    best, why = 0.0, "no software developer or engineer title found"
    for line in title_lines(headline, text):
        kind, quals = classify_title(line)
        if not kind:
            continue
        if kind == "exact":
            credit = EXACT_CREDIT if job_kind == "exact" or job_quals <= quals else RELATED_CREDIT
        elif kind == "related":
            credit = SAME_SPECIALTY_CREDIT if job_quals and job_quals <= quals else RELATED_CREDIT
        else:
            credit = FIELD_CREDIT
        if credit > best:
            best = credit
            label = {"exact": "software title", "related": "related software title",
                     "field": "software field, different role"}[kind]
            why = f"{label}: “{line[:60]}”"
    return best, why
