"""A small labelled evaluation of the rule-based matcher (no AI, no network).

IMPORTANT: these labels were written by the developer as a stand-in. They are NOT a
recruiter-reviewed benchmark. Salam's recruiters should review and extend this set,
and agree launch thresholds, before the ranking is relied on (see docs/audit-remediation.md).
The AI path cannot be measured offline and is not covered here.
"""
import pytest

from app.data.models import Resume
from app.services.matching import match_job
from app.services.resume_fields import extract_fields

JOB = """Senior Backend Engineer
Basic Qualifications
- 5+ years of experience
- Python and PostgreSQL
- Experience with at least two of the following: AWS, Docker, Kubernetes, Terraform.
- Bachelor's degree in computer science or equivalent practical experience
Preferred Qualifications
- Redis
"""

# (name, headline, resume text, relevant to this job?, required skills they truly LACK)
CANDIDATES = [
    ("Ada Strong", "Senior Backend Engineer", "Senior Backend Engineer with 9 years of experience.\nPython, PostgreSQL, AWS, Docker, Redis.\nEducation\nB.S. Computer Science, 2012 - 2016\nExperience\nBackend Engineer, Acme, 2016 - 2025", True, []),
    ("Ben Good", "Backend Developer", "Backend Developer. 6 years of experience in Python and PostgreSQL. Docker, Kubernetes.\nB.S. Computer Science.", True, []),
    ("Cy Negated", "Backend Engineer", "Backend Engineer, 7 years of experience.\nPython and PostgreSQL. No professional AWS experience. No Docker, Kubernetes or Terraform.\nB.S. Computer Science.", True, ["cloud"]),
    ("Di NoDegree", "Backend Engineer", "Backend Engineer with 8 years of experience.\nPython, PostgreSQL, Docker, Terraform.", True, []),
    ("Eve Junior", "Junior Python Developer", "Junior Python Developer, 1 year of experience. Python, SQL. B.S. Computer Science.", False, ["years", "postgres", "cloud"]),
    ("Fay Student", "Software Engineering Student", "Education\nB.S. Computer Science, State University, 2022 - 2026\nProjects\nPython, PostgreSQL, AWS, Docker course projects.", False, ["years"]),
    ("Gus Mechanical", "Mechanical Engineer", "Mechanical Engineer with 12 years of experience.\nCAD, thermodynamics, Excel. No programming experience.", False, ["python"]),
    ("Hal Manager", "Engineering Manager", "Engineering Manager, 10 years of experience leading teams. Agile, Jira.", False, ["python"]),
    ("Ivy Frontend", "Frontend Developer", "Frontend Developer, 6 years of experience. JavaScript, TypeScript, React, CSS. B.S. Computer Science.", False, ["python", "postgres"]),
    ("Jo Accountant", "Accountant", "Accountant, 8 years of experience. Excel, budgeting, forecasting.", False, ["python"]),
]


@pytest.fixture(autouse=True)
def no_ai(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def build():
    out = []
    for i, (name, headline, text, *_rest) in enumerate(CANDIDATES):
        fields = extract_fields(text, headline=headline, name=name, current_year=2026)
        out.append(Resume(id=f"c{i}", candidate_name=name, headline=headline, text=text, skills=fields.skills,
                          years_experience=fields.years_experience))
    return out


def test_measured_quality_of_the_rules():
    resumes = build()
    report = match_job(JOB, resumes, top_n=10)
    ranked = [m.candidate_name for m in report.matches]
    relevant = {c[0] for c in CANDIDATES if c[3]}

    # 1. Required-skill false positives: credit for a required skill the label says they lack.
    false_positives = []
    for m in report.matches:
        lacks = dict((c[0], c[4]) for c in CANDIDATES)[m.candidate_name]
        credited = {r.requirement for r in m.met}
        if "cloud" in lacks and any(r.requirement.startswith("At least 2 of") and r.credit == 1.0 for r in m.met):
            false_positives.append((m.candidate_name, "cloud"))
        if "python" in lacks and "Python" in credited:
            false_positives.append((m.candidate_name, "python"))
        if "postgres" in lacks and "PostgreSQL" in credited:
            false_positives.append((m.candidate_name, "postgres"))
    assert false_positives == []

    # 2. Shortlist recall: every relevant candidate is inside the top 5.
    top5 = set(ranked[:5])
    recall = len(relevant & top5) / len(relevant)
    assert recall == 1.0, (recall, ranked)

    # 3. Top agreement: the best candidates, in order, are exactly the labelled-relevant ones.
    assert set(ranked[:len(relevant)]) == relevant, ranked
    # 4. Negation decides rank: the candidate who denies the cloud tools ranks below the one who has them.
    assert ranked.index("Cy Negated") > ranked.index("Ada Strong")
    assert ranked.index("Cy Negated") > ranked.index("Ben Good")
    # 5. Unrelated roles never reach the top (an accountant and a mechanical engineer score at the bottom).
    assert set(ranked[-3:]) & {"Jo Accountant", "Gus Mechanical", "Hal Manager"}
