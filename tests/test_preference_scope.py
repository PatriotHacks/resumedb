"""Preference wording ("preferred", "a plus", "optional") makes optional only what it is about, not its whole line."""
import json
import re
import time

import pytest

from app.data.models import Resume
from app.services.matching import ai, match_job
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


# ---- skills the job doesn't need (F5a) -------------------------------------------------
WAIVER_JOB = "Python required; Docker and Kubernetes are not required; Terraform is a plus"


@pytest.mark.parametrize("line, must, nice", [
    (WAIVER_JOB, ["Python"], ["Terraform"]),
    ("Python required; Docker is not preferred", ["Python"], []),
    ("Python required; Docker is neither required nor preferred", ["Python"], []),
    # one "not" or "neither" covers every marker linked to it
    ("Python required; Docker is neither mandatory nor preferred", ["Python"], []),
    ("Python required; Docker is not required or preferred", ["Python"], []),
    ("Python required; Docker is not required, nor is it preferred", ["Python"], []),
    ("Python required; Docker is neither required, preferred nor desirable", ["Python"], []),
    ("Python required; Docker is not mandatory/preferred; Terraform preferred", ["Python"], ["Terraform"]),
    ("Python required; no Docker or Kubernetes required or preferred", ["Python"], []),
    # a leading label covers its own clause only
    ("Not required: Docker; Python required", ["Python"], []),
    ("Not required: Docker, but Python is required", ["Python"], []),
    ("Not required: Docker but Python is required", ["Python"], []),
    ("Not required:Docker,Kubernetes;Python required;Terraform preferred", ["Python"], ["Terraform"]),
    ("Not required: Docker, Kubernetes. Python and SQL", ["Python", "SQL"], []),
    ("Not required or preferred: Docker; Python required", ["Python"], []),
    ("Not required: Docker, but a plus", [], ["Docker"]),
    ("Python or Docker required; Docker is not required", ["Python"], []),
    ("Docker is not required", [], []),
    ("Python required, Docker not required", ["Python"], []),
    ("Python is required but Kubernetes is not", ["Python"], []),
    ("Python required, Docker isn't needed and Terraform preferred", ["Python"], ["Terraform"]),
    ("Docker, Kubernetes, and Terraform are not required", [], []),
    ("No Docker, Kubernetes or Terraform required; Python required", ["Python"], []),
    ("You don't need Docker or Kubernetes; Python is a must", ["Python"], []),
    ("Not required: Docker, Kubernetes", [], []),
    ("Docker (not required), Python", ["Python"], []),
    # the waiver stays with its own skill
    ("5+ years of Python, Docker is not required", ["Python"], []),
    ("Must have: Python, Docker not required", ["Python"], []),
    ("At least two of AWS, Docker, Kubernetes; Terraform not required", ["At least 2 of: AWS, Docker, Kubernetes"], []),
    # still a preference, or still required
    ("Docker preferred, not required", [], ["Docker"]),
    ("Docker, Kubernetes, not required but preferred", [], ["Docker", "Kubernetes"]),
    ("Docker isn't required but would be a plus", [], ["Docker"]),
    ("Python required, not preferred", ["Python"], []),
])
def test_a_waived_skill_is_not_a_requirement(line, must, nice):
    found = read(line)
    assert (sorted(found[0]), sorted(found[1])) == (must, nice)


ASKED = ["required", "needed", "necessary", "mandatory", "essential", "expected", "strictly mandatory", "a must", "preferred"]


@pytest.mark.parametrize("asked", ASKED)
@pytest.mark.parametrize("linked", ["", " or preferred", ", nor is it preferred"])
@pytest.mark.parametrize("names", ["neither Docker nor Kubernetes", "no Docker or Kubernetes", "neither Docker, Kubernetes nor Terraform"])
def test_a_waived_list_covers_every_word_for_required(names, asked, linked):
    assert read(f"Python required; {names} is {asked}{linked}") == (["Python"], [])
    assert read(f"{names} is {asked}{linked}, but Python is essential") == (["Python"], [])


@pytest.mark.parametrize("line, must", [
    ("Python required; no Docker, Kubernetes or Terraform is mandatory or preferred", ["Python"]),
    ("Python required; no Docker or Kubernetes mandatory", ["Python"]),
    ("Python required; no Docker, Kubernetes nor Terraform is required", ["Python"]),
    ("Python required; neither Docker, Kubernetes or Terraform is mandatory", ["Python"]),
    # names with a full stop
    ("Python required; no Node.js required", ["Python"]),
    ("Python required; no .NET or ASP.NET required", ["Python"]),
    ("Python required; no Node.js, Vue.js or Docker is essential", ["Python"]),
    ("Python required; neither Docker, Node.js nor Vue.js is a must", ["Python"]),
    ("No Python 3.12 required, SQL essential", ["SQL"]),
    ("No travel. Python is essential", ["Python"]),
    ("No travel.Python is essential", ["Python"]),
    ("No travel. Python or SQL is a must", ["Python or SQL"]),
    ("No travel, Python or SQL is a must", ["Python or SQL"]),
    ("Python required; no Docker, Kubernetes or Terraform mandatory", ["Python"]),
    ("Python required; Docker or Kubernetes, neither is mandatory", ["Python"]),
    # a waiver that names its own subject says nothing about the items around it
    ("Python, no degree required", ["Python"]),
    ("Python, no degree essential", ["Python"]),
    ("Python and SQL skills. No degree required.", ["Python", "SQL"]),
    ("Python (no degree required), SQL", ["Python", "SQL"]),
    ("Python, neither Docker nor Kubernetes is mandatory", ["Python"]),
    ("No Docker needed, Python, SQL", ["Python", "SQL"]),
    ("Python, no need for Docker", ["Python"]),
    ("Python, no experience required", ["Python"]),
    ("Python and SQL, no qualifications required", ["Python", "SQL"]),
    ("Python, neither relocation nor travel is required", ["Python"]),
    ("Python, neither of these Docker or Kubernetes skills is required", ["Python"]),
    ("Python, SQL, PMP, AWS Certified, neither of these certifications is required", ["Python", "SQL"]),
    ("Python, no such degree required", ["Python"]),
    # without one of its own it is still about the items before it
    ("Python, SQL, neither is required", []),
    ("Python, SQL (neither of these skills is required)", []),
    ("Python and SQL. Neither of these skills is required.", []),
    ("Python and SQL (neither of these skills is required)", []),
    ("Python and SQL, but neither of these skills is required", []),
    ("Python and SQL, neither of these skills is required to apply", []),
    ("Python and SQL, neither of these skills is required, Docker essential", ["Docker"]),
    ("Docker required; Python and SQL, neither of these skills is required", ["Docker"]),
    ("Python, Docker or Kubernetes, neither is required", ["Python"]),
    ("Python, Docker, which is neither required nor preferred", ["Python"]),
    ("Python, SQL, neither required", []),
    ("Python, SQL, no longer required", []),
    ("Python, Docker not required", []),
    # "no" that waives nothing
    ("Ability to write Python with no supervision is essential", ["Python"]),
    ("Ability to write Python with little to no supervision is mandatory", ["Python"]),
    ("There is no doubt that Python is essential", ["Python"]),
    ("No less than 3 years of Python is mandatory", ["Python"]),
    ("No fewer than 3 years of Python, Java or SQL is a must", ["Python", "Java or SQL"]),
    ("No matter the team Python is a must", ["Python"]),
    ("Python, SQL and Docker (in no particular order) are essential", ["Python", "SQL", "Docker"]),
    ("Working under no supervision in Python is essential", ["Python"]),
    ("There are no other mandatory skills beyond Python", ["Python"]),
    ("There is no substitute for essential Python skills", ["Python"]),
    ("No sponsorship: Python is essential", ["Python"]),
    ("There is no dress code here so Python is essential", ["Python"]),
    ("No travel, Python or SQL essential", ["Python or SQL"]),
    ("No travel, Python or SQL is essential", ["Python or SQL"]),
    ("Neither remote nor hybrid, Python or SQL is essential", ["Python or SQL"]),
    ("Neither role is remote, Python or SQL is a must", ["Python or SQL"]),
    ("No laptop is provided, Python or SQL is required", ["Python or SQL"]),
    ("No less than 3 years of Python, Java or SQL is required", ["Python", "Java or SQL"]),
    ("Python with no supervision is required", ["Python"]),
    ("Python required; no IT support, Docker or Kubernetes is required", ["Python"]),
    ("Python required; no Amazon Web Services, Docker or Kubernetes is a must", ["Python"]),
    ("Python required; no prior Docker experience, Kubernetes or Terraform is a must", ["Python"]),
    ("Python required; neither Docker, nor Kubernetes, nor Terraform is a must", ["Python"]),
    ("Python required; there is no Docker, Kubernetes or Terraform required", ["Python"]),
    ("Python required; there is no Docker, Kubernetes or Terraform skill that is mandatory", ["Python"]),
    ("Python required; Docker is no longer mandatory", ["Python"]),
    ("Python 3, SQL, neither of these skills is required", []),
    ("Python required; no SQL access with no Kubernetes access is expected", ["Python"]),
    ("Python required; no Docker or no Kubernetes is mandatory", ["Python"]),
    ("Python required; no Docker training, degree or certification is required", ["Python"]),
])
def test_a_waiver_covers_only_what_it_names(line, must):
    assert read(line) == (must, [])


QUALIFIED = ["expertise", "proficiency", "training", "experience", "background", "production experience"]


@pytest.mark.parametrize("asked", ["is mandatory", "is a must", "is essential", "is preferred", "is required", "required"])
@pytest.mark.parametrize("noun", QUALIFIED)
def test_a_waived_list_may_say_what_it_is_about(noun, asked):
    for rest in ("Kubernetes experience or Terraform knowledge", "Kubernetes experience, or knowledge of Terraform", f"Kubernetes {noun} or Terraform {noun}",
                 "Kubernetes or Terraform knowledge", "degree or certification"):
        assert read(f"Python required; no Docker {noun}, {rest} {asked}") == (["Python"], [])


@pytest.mark.parametrize("line, kept", [
    ("No Docker access, Python experience or SQL knowledge is a must", ["Python", "SQL"]),
    ("No Docker access, experience with Python or knowledge of SQL is a must", ["Python", "SQL"]),
    ("No Docker access, Python programming or SQL scripting is a must", ["Python", "SQL"]),
    ("No Docker support, Python or SQL skills are a must", ["Python or SQL"]),
    ("No Docker expertise here, Python or SQL is a must", ["Python or SQL"]),
    ("No Docker expertise, meaning that Python or SQL is a must", ["Python or SQL"]),
    ("There is no Docker expertise, Python experience or SQL knowledge is a must", ["Python", "SQL"]),
    ("We provide no Docker training, Python or SQL is a must", ["Python or SQL"]),
    ("No Docker certification budget, Python or SQL is a must", ["Python or SQL"]),
])
def test_a_statement_with_a_noun_is_still_its_own_clause(line, kept):
    assert set(kept) <= set(read(line)[0])


def test_a_waived_list_with_nouns_never_outranks_the_real_requirement():
    job = "Python required; no Docker expertise, Kubernetes experience or Terraform knowledge is mandatory"
    assert ranked(job, "Docker, Kubernetes, Terraform", "Python") == [("Python", 100.0)]
    fixed = ai._apply_rule_structure(ai.JobRequirements(must_have_skills=["Python", "Docker", "Kubernetes", "Terraform"]), job)
    assert fixed.must_have_skills == ["Python"]
    assert read("Python required; no Docker access, Kubernetes access or AWS access is a must") == (["Python"], [])


# ---- a finished "no ..." clause does not waive the requirement after it -------------------
@pytest.mark.parametrize("asked", ["a must", "required", "essential", "expected", "preferred"])
@pytest.mark.parametrize("link", [", meaning that", ", which means that", ", which is why", ", so", ",", ", because", ", just", ";", " because", " which means"])
@pytest.mark.parametrize("start", ["There is no", "No", "We have no"])
def test_a_statement_is_not_joined_to_the_requirement_after_it(start, link, asked):
    if (start, link, asked) == ("No", ",", "required"):
        link = ";"                        # with a comma it reads like the waiver "no Docker training, degree or certification is required"
    must, nice = read(f"{start} Docker access{link} Python or SQL is {asked}")
    assert "Python or SQL" in (nice if asked == "preferred" else must)


@pytest.mark.parametrize("start", ["since there is no QA team", "as there's no QA team", "there are no testers", "we have no testers", "the team has no testers"])
@pytest.mark.parametrize("asked", ["expected", "required", "needed", "mandatory", "essential", "a must"])
def test_a_run_on_statement_keeps_the_requirement_after_it(start, asked):
    assert read(f"{start} Python testing is {asked}") == (["Python"], [])
    assert read(f"{start} Python testing is {asked}; Docker preferred") == (["Python"], ["Docker"])
    assert read(f"{start} Kubernetes knowledge is a plus") == ([], ["Kubernetes"])


@pytest.mark.parametrize("line, title", [
    ("Node.js and Docker, neither of these skills is required", ""),
    ("ASP.NET and Docker, neither is required", ""),
    ("Python 3.12 and SQL, neither is required", ""),
    ("No Python 3.12 required, SQL essential", ""),
    ("no Docker, Kubernetes or Terraform is a must", ""),
    ("Node.js Developer, SQL required", "Node.js Developer"),
    ("NODE.JS Developer. No degree required", "NODE.JS Developer"),
    ("Python 3.12 Developer. SQL required", "Python 3.12 Developer"),
    ("Backend Engineer.5+ years of Python", "Backend Engineer"),
    ("No-code Developer, SQL required", "No-code Developer"),
    ("No Code Developer", "No Code Developer"),
    ("No code experience required, SQL essential", ""),
])
def test_a_title_keeps_its_dots_and_is_never_a_waived_skill(line, title):
    assert extract_requirements(line).title == title


def test_statements_and_dotted_titles_in_the_ranking():
    for job in ("There is no Docker access, meaning that Python or SQL is a must", "since there is no QA team Python testing is expected"):
        assert "Python" in [n for n, _ in ranked(job, "Excel", "Python")]
        fixed = ai._apply_rule_structure(ai.JobRequirements(must_have_skills=["Python"]), job)
        assert "Python" in " ".join(fixed.must_have_skills)
    for job, headline in (("Node.js and Docker, neither of these skills is required", "Node.js Developer"), ("No Python 3.12 required, SQL essential", "Python Developer")):
        person = Resume("Synthetic Person", f"Synthetic Person\n{headline}\nSKILLS\n{headline.split()[0]}\n", id="r1", skills=[headline.split()[0]])
        assert match_job(job, [person]).matches == []


def test_no_problem_is_not_a_waiver():
    assert read("Python required, no problem if Docker or SQL is a plus") == (["Python"], ["Docker or SQL"])


BACK = ["neither", "neither one", "neither skill", "neither language", "neither of them", "neither of these", "neither of these skills",
        "neither of the two", "neither of the above", "neither of those programming languages", "neither the former nor the latter"]


@pytest.mark.parametrize("asked", ["required", "mandatory", "a must", "preferred"])
@pytest.mark.parametrize("subject", BACK)
def test_a_waiver_that_refers_back_covers_the_skills_before_it(subject, asked):
    assert read(f"Python and SQL, {subject} is {asked}") == ([], [])
    assert read(f"Docker required; Python, SQL, {subject} is {asked}") == (["Docker"], [])


@pytest.mark.parametrize("asked", ["required", "mandatory", "a must", "a requirement", "preferred", "desirable", "a plus", "nice to have"])
@pytest.mark.parametrize("names", ["no Docker, Kubernetes or Terraform", "no Docker or Node.js", "neither Node.js nor Docker", "neither Docker, Node.js nor .NET"])
def test_a_waived_list_never_earns_credit(names, asked):
    assert read(f"Python required; {names} is {asked}") == (["Python"], [])


def test_nobody_is_ranked_on_skills_that_a_later_reference_waives():
    job = "Python and SQL, neither of these skills is required"
    assert ranked(job, "Python", "SQL") == []
    for one_line in (job, "Python, SQL. Neither is required.", "Python, Docker not required"):       # nor as the guessed job title
        assert extract_requirements(one_line).title == ""
    for titled in ("Python Developer, no degree required", "Python Developer. Neither Docker nor SQL is required",
                   "Data Analyst, SQL not required", "Data Analyst: Python, neither required nor preferred"):
        assert extract_requirements(titled).title == re.split("[,.:]", titled)[0]
    fixed = ai._apply_rule_structure(ai.JobRequirements(must_have_skills=["Python", "SQL"]), job)
    assert (fixed.must_have_skills, fixed.nice_to_have_skills) == ([], [])


def test_waivers_reach_only_their_own_lines():
    text = "Engineer\nRequirements\n- Excel\n{}\n- Python"
    for label in ("Not required: Docker", "Cover letter not required", "- Docker is not required"):
        assert sorted(extract_requirements(text.format(label)).must_have_skills) == ["Excel", "Python"]
    assert extract_requirements("Engineer\nRequirements\n- Excel\nNot required:\n- Docker\n- Python").must_have_skills == ["Excel"]
    # In a preferred section "(not required)" only repeats the heading.
    r = extract_requirements("Engineer\nRequirements\n- Excel\nPreferred\n- Python (not required)\n- Kubernetes, not required\n- Docker is not required")
    assert (r.must_have_skills, sorted(r.nice_to_have_skills)) == (["Excel"], ["Kubernetes", "Python"])


def test_an_explicit_requirement_ends_a_waived_section():
    r = extract_requirements("Engineer\nNot required:\n- Docker\n- Kubernetes\nPython required\nTerraform preferred")
    assert (r.must_have_skills, r.nice_to_have_skills) == (["Python"], ["Terraform"])


@pytest.mark.parametrize("line", ["Not required: Docker; Python required", "No Docker required. Python required", "Bachelor's degree not required. Python"])
def test_a_waiver_is_not_the_job_title(line):
    r = extract_requirements(line)
    assert (r.title, r.must_have_skills) == ("", ["Python"])


def test_waived_certifications_and_degrees_are_not_requirements():
    r = extract_requirements("Engineer\nRequirements\n- PMP and a degree are not required; Python required")
    assert (r.must_have_skills, r.certifications, r.education_level) == (["Python"], [], 0)
    assert extract_requirements("Requirements\n- Master's degree not required; Bachelor's degree required").education_level == 1


# ---- separators and headings (F5b) ------------------------------------------------------
@pytest.mark.parametrize("sep", ["; ", ";", ", ", ",", " \u2014 ", "\u2014", "\u2013", " - ", "-", ". ", ".", "/", " | ", "|", ":", "\u2026", "&", "+"])
def test_any_separator_keeps_required_and_preferred_apart(sep):
    assert read(f"Python required{sep}Docker preferred") == (["Python"], ["Docker"])
    assert read(f"Docker preferred{sep}Python required")[0] == ["Python"] or sep == ":"
    assert read(f"Docker not required{sep}Python required") == (["Python"], []) or sep == ":"


def test_punctuation_inside_words_and_numbers_is_not_a_separator():
    assert read("Node.js required,Vue.js preferred") == (["Node.js"], ["Vue"])
    assert read("CI/CD,Python preferred")[0] == [] and read("Python,SQL preferred") == ([], ["Python", "SQL"])
    r = extract_requirements("Engineer\nRequirements\n- 3\u20135 years of Python,Docker preferred")
    assert (r.min_years, r.years_required, r.must_have_skills, r.nice_to_have_skills) == (3, True, ["Python"], ["Docker"])


@pytest.mark.parametrize("condition", ["work arrangement: hybrid", "work model: hybrid", "office location: north", "start date: June", "schedule",
                                       "employment type: contract", "working hours: 9 to 5", "city: Austin", "work arrangement:\n- Hybrid"])
def test_condition_headings_never_change_importance(condition):
    text = "Requirements\n- Excel\n{}\n- Python"
    for marker in ("Preferred", "Optional", "Required"):
        r = extract_requirements(f"Engineer\n{text.format(f'{marker} {condition}')}")
        assert (sorted(r.must_have_skills), r.nice_to_have_skills) == (["Excel", "Python"], [])
        r = extract_requirements(f"Engineer\nRequirements\n- Excel\nPreferred\n{marker} {condition}\n- Python")
        assert (r.must_have_skills, r.nice_to_have_skills) == (["Excel"], ["Python"])
        assert extract_requirements(f"{marker} {condition}\nRequirements\n- Python").title == ""
    for heading in ("Preferred work experience", "Preferred Technical Skills", "Optional tools"):
        assert extract_requirements(f"Engineer\n{text.format(heading)}").nice_to_have_skills == ["Python"]


# ---- the resulting order, with rules and with a simulated AI -----------------------------
def ranked(job, *skills):
    return [(m.candidate_name, round(m.raw_score, 2)) for m in match_job(
        job, [Resume(s, f"Synthetic Person\nSKILLS\n{s}\n", id=f"r{i}", skills=s.split(", ")) for i, s in enumerate(skills)]).matches]


def test_only_the_actual_requirement_decides_the_order():
    for job in (WAIVER_JOB, "Python required; neither Docker nor Kubernetes is mandatory or preferred", "Python, no Docker or Kubernetes essential",
                "Python required; no Docker, Kubernetes or Terraform is a must", "Python required; no Docker, Kubernetes or Terraform is preferred"):
        assert [n for n, _ in ranked(job, "Docker, Kubernetes", "Python")] == ["Python"]
    assert [n for n, _ in ranked("Python required; neither Node.js nor Docker is mandatory", "Node.js, Docker", "Python")] == ["Python"]
    for sep in (";", ",", "\u2014"):
        assert ranked(f"Python required{sep}Docker preferred", "Docker", "Python") == [("Python", 75.0), ("Docker", 25.0)]


def simulate_ai(monkeypatch, returned):
    """An AI that calls every skill in `returned` mandatory and credits a candidate for any option of a requirement they have."""
    monkeypatch.setenv("RESUMEDB_AI_ENABLED", "true")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")

    def answer(system, user, schema, **kw):                               # no network
        if schema is ai.ASSESS_SCHEMA:
            asked, people = (json.loads(part) for part in re.search(r"Requirements:\n(.*)\n\nCandidates \(anonymised\):\n(.*)", user, re.S).groups())
            return {"candidates": [{"label": p["label"], "assessments": [
                {"id": q["id"], "credit": float(any(s in p["resume_text"] for s in re.split(" or |, ", q["requirement"]))), "evidence": "x"} for q in asked]} for p in people]}
        return {"title": "", "must_have_skills": returned, "nice_to_have_skills": [],
                "min_years": 0, "years_required": False, "education_level": "none", "education_required": False, "certifications": [],
                "other_must_have": [], "other_nice_to_have": []}
    monkeypatch.setattr(ai, "call_json", answer)


@pytest.mark.parametrize("job, must, nice, order", [
    (WAIVER_JOB, ["Python"], ["Terraform"], ["Python"]),
    ("Python required; Docker preferred", ["Python"], ["Docker"], ["Python", "Docker, Kubernetes"]),
    ("Python required,Docker preferred", ["Python"], ["Docker"], ["Python", "Docker, Kubernetes"]),
    ("Python required\u2014Docker preferred", ["Python"], ["Docker"], ["Python", "Docker, Kubernetes"]),
    ("Requirements\n- Docker is not preferred\nPreferred work model: hybrid\n- Python", ["Python"], [], ["Python"]),
])
def test_ai_requirements_are_corrected_the_same_way(monkeypatch, job, must, nice, order):
    simulate_ai(monkeypatch, [s for s in ("Python", "Docker", "Kubernetes", "Terraform") if s in job])
    people = [Resume(name, f"{name}\nSKILLS\n{s}\n", id=s, skills=s.split(", "))
              for name, s in (("Avery Fake", "Docker, Kubernetes"), ("Blake Fake", "Python"))]
    report = match_job(job, people)
    assert report.mode == "ai", report.fallback_reason
    assert all(m.source == "ai" for m in report.matches)
    assert (report.requirements.must_have_skills, report.requirements.nice_to_have_skills) == (must, nice)
    assert [m.resume_id for m in report.matches] == order


@pytest.mark.parametrize("groups, kept", [
    (["Python or Docker"], ["Python"]),
    (["Python", "Python or Docker"], ["Python"]),
    (["At least 2 of: Python, SQL, Docker"], ["At least 2 of: Python, SQL"]),
    (["At least 2 of: Python, Docker"], ["Python"]),
    (["Docker or Docker"], []),
])
def test_ai_groups_lose_their_waived_options(groups, kept):
    for importance in ("must_have_skills", "nice_to_have_skills"):
        fixed = ai._apply_rule_structure(ai.JobRequirements(**{importance: groups}), "Engineer\nDocker is not required")
        assert getattr(fixed, importance) == kept


@pytest.mark.parametrize("job, returned", [
    ("Python required; Docker is not required", ["Python or Docker"]),                    # F5d
    ("Python required; Docker is neither mandatory nor preferred", ["Python", "Docker"]),  # F5a
    ("Not required: Docker; Python required", ["Python", "Docker"]),                       # F5c
    ("Python required; neither Docker nor Kubernetes is mandatory or preferred", ["Python", "Docker", "Kubernetes"]),
    ("Python required; no Docker or Kubernetes is essential or preferred", ["Python", "Docker or Kubernetes"]),
    ("Python, no Docker mandatory", ["Python", "Docker"]),
])
def test_ai_gives_no_credit_for_a_waived_skill(monkeypatch, job, returned):
    simulate_ai(monkeypatch, returned)
    people = [Resume(name, f"{name}\nSKILLS\n{s}\n", id=s, skills=[s]) for name, s in (("Avery Fake", "Docker"), ("Blake Fake", "Python"))]
    report = match_job(job, people)
    assert report.mode == "ai", report.fallback_reason
    assert (report.requirements.must_have_skills, report.requirements.nice_to_have_skills) == (["Python"], [])
    assert [(m.resume_id, m.raw_score) for m in report.matches] == [("Python", 100.0)]


@pytest.mark.parametrize("name", ["AWS Certified Solutions Architect", "AWS Certified", "aws certified solutions architect - associate"])
def test_ai_does_not_bring_back_a_waived_certification_under_a_longer_name(name):
    def fixed(job):
        return [c.name for c in ai._apply_rule_structure(ai.JobRequirements(certifications=[ai.Certification(name), ai.Certification("PMP")]), job).certifications]
    assert fixed("Python and PMP required; AWS Certified Solutions Architect not required") == ["PMP"]
    assert len(fixed("Python, PMP and AWS Certified Solutions Architect required")) == 2


def test_ai_does_not_bring_back_a_waived_certification_or_degree():
    req = ai.JobRequirements(must_have_skills=["Python", "Docker or Kubernetes"], education_level=1, certifications=[ai.Certification("PMP")])
    fixed = ai._apply_rule_structure(req, "Requirements\n- Python\n- PMP, Docker, Kubernetes and a degree are not required")
    assert (fixed.must_have_skills, fixed.nice_to_have_skills, fixed.certifications, fixed.education_level) == (["Python"], [], [], 0)


@pytest.mark.parametrize("line", ["Python preferred, " * 11_000, "Python (a plus) " * 12_000, "remote is " * 20_000 + "Python preferred",
                                  "Python preferred; " * 11_000, "not " * 45_000 + "required Python optional", "(" * 190_000 + "Python optional",
                                  "Docker not required," * 9_000, "no Docker, " * 18_000 + "or Python", "no " * 60_000 + "required", "not " * 45_000,
                                  "preferred work " * 13_000, "Python required\u2014" * 12_000, "required-" * 20_000 + "Python",
                                  "not required" + ", required" * 18_000, "neither required or " * 10_000, "Not required: " + "Docker, but " * 16_000,
                                  "neither Docker, " * 12_000 + "nor Python is mandatory", "no Docker is " * 14_000 + "essential", "neither " * 24_000,
                                  "no Node.js, " * 16_000 + "or Docker is a must", "neither Node.js or " * 10_000 + "nor .NET is required",
                                  "Python, " * 20_000 + "neither of these skills is required", "neither of these " * 11_000])
def test_long_lines_stay_fast(line):
    start = time.perf_counter()
    extract_requirements("Requirements\n" + line[:200_000])
    assert time.perf_counter() - start < 15
