"""Phase 8E: what a job says it does not need, and where that statement ends (matching/waivers.py). Synthetic text only."""
import time

import pytest

from app.services.matching import ai
from app.services.matching.requirements import extract_requirements, waived
from app.services.matching.waivers import take_out
from tests.conftest import as_role


def read(line):
    req = extract_requirements(f"Engineer\nRequirements\n- {line}\n- Excel")
    return [s for s in req.must_have_skills if s != "Excel"], [s for s in req.nice_to_have_skills if s != "Excel"]


@pytest.mark.parametrize("line", [
    # A statement, then a requirement: reported by the reviewers as losing the requirement.
    "No Docker access, Python or SQL is required", "No Docker access, Python or SQL is needed", "No Docker access, Python or SQL is necessary",
    "No Docker access, Python OR SQL is a must", "No Docker expertise, Python or SQL is a must", "No degree, Python or SQL is a must",
    "We provide no Docker training, Python or SQL experience is a must", "You don't need Docker, Python or SQL is a must"])
def test_the_requirement_after_a_statement_is_kept(line):
    assert read(line) == (["Python or SQL"], [])


@pytest.mark.parametrize("line", [
    "No QA team Python testing is expected", "(No Docker) Python is a must", "No Docker access / Python is a must",
    "There is no Docker access; Python is a must", "There is no Docker access, Python is a must", "No Docker, Python required", "NO DOCKER, PYTHON REQUIRED",
    "No Docker and Python is required", "No Docker; Python", "Python, no no Docker mandatory", "Python (no Docker)", "Python - no Docker",
    "Python required, no Docker", "We do not use Docker. Python is required", "We can't use Docker; Python required",
    "You will not need Docker, but Python is essential", "We don't expect Docker knowledge, but Python is a must",
    "You are not required to know Docker, Python is", "Docker is not used here. Python required", "Docker is no longer used; Python required",
    "Python, not Docker", "Python required, not Docker or SQL", "Candidates without Docker are welcome; Python is a must",
    "Applicants without Docker may apply. Python required", "No Docker experience? No problem. Python is a must",
    "There is no legacy Docker, only Python", "No Docker or SQL, no Terraform, just Python", "No previous Docker experience but Python needed",
    "No Docker experience is fine; Python needed", "No knowledge of Docker needed for this Python role",
    "Python required. Not needed: Docker, SQL", "Python required, neither Docker nor SQL",
    "Python required; no Docker administration, SQL operations or Terraform automation is mandatory",
    "Python required; no Docker, SQL or Terraform is preferred", "Python required; this role requires no Docker and SQL",
    "Python required; you don't need Docker, SQL and Terraform", "No Docker and SQL required; Python required"])
def test_only_the_wanted_skill_is_scored(line):
    assert read(line) == (["Python"], [])


@pytest.mark.parametrize("line", [
    "Python and SQL, none of these is required", "Python, SQL and Java, none is required", "Docker and SQL are no longer a must",
    "Python and SQL, though neither is required", "Neither of the following is required: Docker", "None of the following are required: Docker, SQL",
    "no Docker, SQL or Terraform is preferred", "Little or no Python experience required", "No prior experience needed in Python or SQL",
    "Python: no experience needed", "You don't need Docker, SQL", "No Docker, SQL or Terraform", "There's no need to know Docker"])
def test_nothing_is_scored_that_the_line_waives(line):
    assert read(line) == ([], [])


@pytest.mark.parametrize("line", [
    "There is no substitute for Python experience", "No less than 3 years of Python", "No doubt you know Python", "No matter what, Python is a must",
    "Python with no supervision", "You work with no supervision, using Python", "No other mandatory skills beyond Python", "No language other than Python required",
    "Not only Python", "Python is not optional", "Python isn't optional", "Why not Python?", "If you have no Python experience, do not apply",
    "Do not apply if you do not have Python experience", "Candidates without Python will not be considered", "No Python, no job", "No Python, no interview",
    "Python required (no exceptions)", "No visa sponsorship for this Python role", "No agencies. Python required", "No nonsense Python developer",
    "Strong Python, no degree", "No frameworks except Python", "You must know Python, not just have heard of it"])
def test_a_no_that_waives_nothing_keeps_the_skill(line):
    assert read(line) == (["Python"], [])
    assert extract_requirements(f"Engineer\nRequirements\n- {line}").education_level == 0


def test_a_waived_skill_is_recorded_so_that_an_ai_reply_can_be_corrected():
    out = waived("Requirements\n- No Docker access, Python is a must\n- Kubernetes, not Terraform")
    assert out.must_have_skills == ["Docker", "Terraform"]


def test_a_degree_that_is_only_preferred_is_kept_next_to_the_required_one():
    req = extract_requirements("Engineer\nRequirements\n- Bachelor's required, Master's preferred\n- Python")
    assert (req.education_level, req.education_required, req.preferred_education_level) == (1, True, 2)
    assert [(r.id, r.importance, r.weight) for r in req.items() if r.kind == "education"] == [("education", "must", 2.0), ("education:preferred", "nice", 1.0)]


@pytest.mark.parametrize("text", ["Bachelor's required", "Master's preferred", "Master's required, Bachelor's preferred", "No degree required"])
def test_one_degree_stays_one_requirement(text):
    req = extract_requirements(f"Engineer\nRequirements\n- {text}\n- Python")
    assert req.preferred_education_level == 0 and len([r for r in req.items() if r.kind == "education"]) <= 1


def test_the_preferred_degree_is_added_to_an_ai_reply_which_has_room_for_one():
    job = "Requirements\n- Bachelor's required, Master's preferred"
    fixed = ai._apply_rule_structure(ai.JobRequirements(education_level=2, education_required=False), job)
    assert (fixed.education_level, fixed.education_required, fixed.preferred_education_level) == (1, True, 2)


def test_the_preferred_degree_is_shown(client):
    page = as_role(client, "recruiter").post("/recruiter/match/", data={"job_text": "Engineer\nRequirements\n- Bachelor's required, Master's preferred\n- Python"})
    page = page.get_data(as_text=True)
    required, preferred = page.index("<dt>Required</dt>"), page.index("<dt>Preferred</dt>")
    assert required < page.index("<li>Bachelor&#39;s degree (or higher)") < preferred < page.index("<li>Master&#39;s degree (or higher)")


def test_the_rest_of_the_line_is_left_alone():
    find = lambda line: [(i, i + 6) for i in range(len(line)) if line.startswith(("Docker", "Python"), i)]  # noqa: E731
    assert take_out("Python is required", find) == ("Python is required", [])
    assert take_out("Python (no Docker needed), SQL", find) == ("Python , SQL", ["no Docker needed"])
    assert take_out("no", find) == ("no", [])


@pytest.mark.parametrize("unit", ["no Docker ", "no a ", "no ", "no Docker, ", "(no Docker ", "no Docker access Python ", "without Docker ", "don't need Docker ",
                                  "no a needed ", "no (", "none of ", "no prior ", "Python: no experience needed ", "no Docker or "])
def test_long_lines_of_waivers_are_read_in_linear_time(unit):
    start = time.perf_counter()
    extract_requirements("Requirements\n" + (unit * 100_000)[:180_000])
    assert time.perf_counter() - start < 10                                     # about 1 s; "no Docker" took 2.6 s and "no a" 3.4 s before
