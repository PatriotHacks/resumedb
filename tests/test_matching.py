"""Rule-based job matching (no AI, no network)."""
import dataclasses

import pytest

from app.data.models import Resume
from app.seed.sample_resumes import SAMPLE_RESUMES
from app.services.matching import match_job
from app.services.matching.redact import build_profile, redact_resume
from app.services.matching.requirements import extract_requirements
from app.services.matching.text import find_any

PY_JD = "Senior Python backend engineer, Django/PostgreSQL/AWS, 5+ years"

STRUCTURED_JD = """Job Title: Senior Backend Engineer
About us: we make Excel plugins.
Requirements:
- 5+ years of experience with Python
- Django and PostgreSQL
- Bachelor's degree in Computer Science
Nice to have:
- Kubernetes, Redis
- AWS Certified a plus
Benefits: free lunch
"""


@pytest.fixture(autouse=True)
def no_ai(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


@pytest.fixture
def resumes():
    return [Resume(**d, id=f"r{i:02d}") for i, d in enumerate(SAMPLE_RESUMES)]


def by_name(report):
    return [m.candidate_name for m in report.matches]


# ---- Requirement extraction -------------------------------------------------

def test_extracts_one_line_jd():
    req = extract_requirements(PY_JD)
    assert req.title == "Senior Python backend engineer"
    assert req.must_have_skills == ["Python", "Django", "PostgreSQL", "AWS"]
    assert req.min_years == 5


def test_extracts_sections_years_degree_and_certs():
    req = extract_requirements(STRUCTURED_JD)
    assert req.title == "Senior Backend Engineer"
    assert set(req.must_have_skills) == {"Python", "Django", "PostgreSQL"}
    assert set(req.nice_to_have_skills) == {"Kubernetes", "Redis"}   # not "AWS" from "AWS Certified"
    assert "Excel" not in req.must_have_skills + req.nice_to_have_skills  # "About us" ignored
    assert req.min_years == 5 and req.years_required
    assert req.education_level == 1 and req.education_required
    assert [(c.name, c.required) for c in req.certifications] == [("AWS Certified", False)]


def test_inline_preferred_marks_nice_to_have():
    req = extract_requirements("Data role\nMust have: SQL, Python\nTableau experience preferred\n3-5 years")
    assert req.must_have_skills == ["Python", "SQL"]
    assert req.nice_to_have_skills == ["Tableau"]
    assert req.min_years == 3


def test_whole_word_and_synonyms():
    assert find_any("JavaScript developer", ["java"]) is None
    assert find_any("We use Postgres daily", ["postgres"])
    req = extract_requirements("Engineer\nRequired: JS, k8s, Postgres")
    assert set(req.must_have_skills) == {"JavaScript", "Kubernetes", "PostgreSQL"}


# ---- Ranking on the sample library -----------------------------------------

def test_python_jd_ranks_avery_first(resumes):
    report = match_job(PY_JD, resumes)
    names = by_name(report)
    assert report.mode == "rules"
    assert names[0] == "Avery Quinlan"
    assert report.matches[0].score == 100
    assert len(names) == 5
    assert "Jamie Westbrook" not in names          # financial analyst
    assert [m.rank for m in report.matches] == [1, 2, 3, 4, 5]


def test_junior_scores_lower_because_of_years(resumes):
    report = match_job(PY_JD, resumes, top_n=10)
    scores = {m.candidate_name: m for m in report.matches}
    riley = scores["Riley Fontaine"]
    assert riley.score < scores["Avery Quinlan"].score
    years = next(r for r in riley.met if "years" in r.requirement)
    assert years.partial and years.credit == pytest.approx(1.5 / 5)


def test_reasons_list_met_and_missing(resumes):
    report = match_job(PY_JD, resumes)
    drew = next(m for m in report.matches if m.candidate_name == "Drew Abernathy")
    assert "AWS" in [r.requirement for r in drew.missing]
    assert "Django" in [r.requirement for r in drew.met]


def test_zero_scores_excluded_and_fewer_than_five(resumes):
    report = match_job("Must have: CISSP, Splunk", resumes)
    assert by_name(report) == ["Casey Delacroix-Ito"]
    assert all(m.score > 0 for m in report.matches)


def test_deterministic_tie_breaking():
    twins = [Resume(candidate_name=n, text="Python developer, 3 years of experience", id=i)
             for n, i in (("Zed", "b"), ("Amy", "a"), ("Kim", "c"))]
    first = match_job("Python developer", twins)
    second = match_job("Python developer", list(reversed(twins)))
    assert [m.resume_id for m in first.matches] == ["a", "b", "c"]
    assert [m.resume_id for m in second.matches] == ["a", "b", "c"]


def test_empty_job_text_rejected(resumes):
    with pytest.raises(ValueError):
        match_job("   ", resumes)


def test_no_requirements_warns(resumes):
    report = match_job("We are a friendly company.", resumes)
    assert report.matches == []
    assert report.no_requirements and not report.requirements.title


# ---- Fairness: identity is ignored -----------------------------------------

def test_redaction_removes_identity(resumes):
    for r in resumes:
        text = redact_resume(r)
        for part in r.candidate_name.replace("-", " ").split():
            assert part.lower() not in text.lower(), (part, text[:200])
        assert r.email not in text
        assert r.phone not in text
        assert r.location not in text
        assert r.location.split(",")[-1].strip() not in text


def test_redaction_patterns():
    r = Resume(candidate_name="Lee Park", text=(
        "Lee Park\nlee@example.org | +1 555-010-2222 | https://linkedin.com/in/leepark\n"
        "Address: 42 Some Place\n7 Oak Street, Townsville\nPython developer. Park led the team."))
    text = redact_resume(r)
    for secret in ("Lee", "Park", "lee@example.org", "555-010-2222", "linkedin", "42 Some", "Oak Street",
                   "Townsville"):
        assert secret not in text
    assert "Python developer" in text


def test_profile_has_no_identity_fields(resumes):
    fields = {f.name for f in dataclasses.fields(build_profile(resumes[0]))}
    assert not fields & {"candidate_name", "email", "phone", "location"}


def test_changing_name_and_location_does_not_change_score(resumes):
    avery = resumes[0]
    renamed = dataclasses.replace(
        avery,
        candidate_name="Maria Gonzalez-Okafor",
        location="99 Different Road, Faraway City",
        email="m.go@example.net",
        phone="(555) 999-0000",
        text=avery.text.replace("Avery Quinlan", "Maria Gonzalez-Okafor")
                       .replace("12 Maple Court, Springfield", "99 Different Road, Faraway City")
                       .replace("avery.quinlan@example.com", "m.go@example.net")
                       .replace("(555) 010-1001", "(555) 999-0000"),
    )
    for jd in (PY_JD, STRUCTURED_JD):
        a = match_job(jd, [avery]).matches[0]
        b = match_job(jd, [renamed]).matches[0]
        assert a.raw_score == b.raw_score
        assert [(r.requirement, r.detail) for r in a.met] == [(r.requirement, r.detail) for r in b.met]
        assert b.candidate_name == "Maria Gonzalez-Okafor"   # still shown to the recruiter


# ---- Either-of skills ("Django or Flask") ---------------------------------

def test_or_skills_become_one_either_of_requirement():
    from app.services.matching.requirements import extract_requirements
    req = extract_requirements("Requirements:\n- Django or Flask\n- Java, Kotlin or Scala\n- Docker, Kubernetes")
    assert "Django or Flask" in req.must_have_skills
    # Commas separate requirements: Java stays required on its own.
    assert "Java" in req.must_have_skills and "Kotlin or Scala" in req.must_have_skills
    assert {"Docker", "Kubernetes"} <= set(req.must_have_skills)
    assert "Django" not in req.must_have_skills and "Flask" not in req.must_have_skills


def test_or_group_in_comma_list_keeps_other_items():
    from app.services.matching.requirements import extract_requirements
    req = extract_requirements("Senior Python Backend Engineer\n"
                               "Requirements: 5+ years, Python, Django or Flask, PostgreSQL, AWS")
    assert req.must_have_skills == ["Python", "PostgreSQL", "AWS", "Django or Flask"]


def test_either_of_requirement_met_by_any_option(store):
    from app.services.matching import match_job
    jd = "Python Developer\nRequirements:\n- Python\n- Django or Flask"
    report = match_job(jd, store.list_resumes())
    by_name = {m.candidate_name: m for m in report.matches}
    # Riley only has Flask, Drew only has Django: both fully meet the requirement.
    for name in ("Riley Fontaine", "Drew Abernathy"):
        reasons = {r.requirement: r for r in by_name[name].met}
        assert reasons["Django or Flask"].credit == 1.0


def test_ai_either_of_skill_is_normalised():
    from app.services.matching.requirements import JobRequirements, normalise
    req = normalise(JobRequirements(must_have_skills=["postgres OR mysql", "Python"]))
    assert req.must_have_skills[0].startswith("PostgreSQL or ")
