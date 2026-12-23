"""Preference wording ("preferred", "a plus", "optional") makes optional only what it is about, not its whole line."""
import time

import pytest

from app.data.models import Resume
from app.services.matching import match_job
from app.services.matching.requirements import extract_requirements


def read(line, section="Requirements\n"):
    r = extract_requirements(f"Engineer\n{section}- {line}\n- Excel")
    return [s for s in r.must_have_skills if s != "Excel"], r.nice_to_have_skills


@pytest.mark.parametrize("line, must, nice", [
    # about something else entirely
    ("Python, AWS. Note: preferred location is remote.", ["AWS", "Python"], []),
    ("Python (remote work optional)", ["Python"], []),
    ("Python, remote work is a plus", ["Python"], []),
    ("Python with a signing bonus", ["Python"], []),
    ("Python is not optional", ["Python"], []),
    # about another part of the line
    ("Python and Docker required; Kubernetes preferred", ["Docker", "Python"], ["Kubernetes"]),
    ("Python is required and Kubernetes is preferred", ["Python"], ["Kubernetes"]),
    ("Python required, Kubernetes and Terraform preferred", ["Python"], ["Kubernetes", "Terraform"]),
    ("Kubernetes, Terraform preferred, Python required", ["Python"], ["Kubernetes", "Terraform"]),
    ("Must have Django, PostgreSQL and AWS, Kubernetes preferred", ["AWS", "Django", "PostgreSQL"], ["Kubernetes"]),
    ("Must have: Django, PostgreSQL, Kubernetes preferred", ["Django", "PostgreSQL"], ["Kubernetes"]),
    ("Experience with Python, preferably with Django", ["Python"], ["Django"]),
    ("Python (Django preferred), Docker", ["Docker", "Python"], ["Django"]),
    ("Python experience. Kubernetes. This is a plus.", ["Python"], ["Kubernetes"]),
    ("5+ years of Python, AWS a plus", ["Python"], ["AWS"]),
    # as before: the wording is about the whole line
    ("Python and SQL preferred", [], ["Python", "SQL"]),
    ("Python, SQL preferred", [], ["Python", "SQL"]),
    ("Django, preferred", [], ["Django"]),
    ("Kubernetes (strongly preferred)", [], ["Kubernetes"]),
    ("Kubernetes preferred but not required", [], ["Kubernetes"]),
    ("Kubernetes, not required but preferred", [], ["Kubernetes"]),
    ("Kubernetes is a plus, especially with Terraform", [], ["Kubernetes", "Terraform"]),
    ("Amazon Web Services (AWS) preferred", [], ["AWS"]),
    ("Cloud platforms, e.g. AWS, Azure preferred", [], ["AWS", "Azure"]),
    ("Hybrid cloud experience with AWS preferred", [], ["AWS"]),
    ("At least two of AWS, Docker, Kubernetes preferred", [], ["At least 2 of: AWS, Docker, Kubernetes"]),
])
def test_a_preference_covers_only_what_it_is_about(line, must, nice):
    found = read(line)
    assert (sorted(found[0]), sorted(found[1])) == (must, nice)


def test_years_degree_and_certifications_follow_the_same_rule():
    r = extract_requirements("Engineer\nRequirements\n- 5+ years of experience. Preferred start: June\n- Bachelor's degree, PMP preferred")
    assert (r.min_years, r.years_required, r.education_level, r.education_required) == (5, True, 1, True)
    assert [(c.name, c.required) for c in r.certifications] == [("PMP", False)]
    r = extract_requirements("Engineer\nRequirements\n- Python required, preferably 5 years")
    assert r.must_have_skills == ["Python"] and (r.min_years, r.years_required) == (5, False)


@pytest.mark.parametrize("line", ["Preferred start date: June", "Preferred location: Austin", "Relocation bonus"])
def test_a_line_about_conditions_does_not_start_a_nice_to_have_section(line):
    assert extract_requirements(f"Engineer\nRequirements\n{line}\n- Python").must_have_skills == ["Python"]
    assert extract_requirements("Engineer\nRequirements\n- Excel\nPreferred\n- Python").nice_to_have_skills == ["Python"]


def test_a_required_item_in_a_preferred_section_does_not_promote_the_rest():
    assert read("Python required, AWS optional", "Preferred\n")[0] == ["Python"]
    assert read("Kubernetes, not required", "Preferred\n")[0] == []


def test_ranking_puts_the_candidate_with_the_mandatory_skills_first():
    def person(name, skills):
        return Resume(name, f"{name}\nSKILLS\n{skills}\n", id=name)
    has_must, has_nice = person("Ada", "Python, Docker"), person("Bea", "Kubernetes, Terraform")
    job = "Requirements\n- Python and Docker required; Kubernetes, Terraform and Redis preferred"
    first, second = match_job(job, [has_nice, has_must]).matches
    assert (first.candidate_name, second.candidate_name) == ("Ada", "Bea") and first.raw_score > 60 > second.raw_score


@pytest.mark.parametrize("line", ["Python preferred, " * 11_000, "Python (a plus) " * 12_000, "remote is " * 20_000 + "Python preferred",
                                  "Python preferred; " * 11_000, "not " * 45_000 + "required Python optional", "(" * 190_000 + "Python optional"])
def test_long_lines_stay_fast(line):
    start = time.perf_counter()
    extract_requirements("Requirements\n" + line[:200_000])
    assert time.perf_counter() - start < 15
