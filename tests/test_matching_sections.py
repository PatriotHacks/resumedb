"""Section weighting, role-fit equivalence, computer-science fundamentals,
"not scored" requirements and "or equivalent practical experience".

The job text mirrors the structure of the Amazon posting these were reported
against (Key Job Responsibilities, Basic and Preferred Qualifications). Lines
other than the ones quoted in the bug report are paraphrased; candidates are fake.
"""
import json

import pytest

from app.data.models import Resume
from app.services.matching import ai, match_job
from app.services.matching.redact import build_profile
from app.services.matching.requirements import extract_requirements
from app.services.matching.scoring import score_candidate
from tests.conftest import as_role

DEGREE_LINE = "Bachelor's degree in computer science or equivalent practical experience"
FUNDAMENTALS_LINE = ("Knowledge of computer science fundamentals such as data structures, algorithms, "
                     "object-oriented design, distributed systems, databases and networking")

JD = f"""Role Summary
Join Amazon as a Software Development Engineer and build services our customers rely on.

Key Job Responsibilities
- Work in an Agile team to design, build and operate production services
- Break monolithic systems into Microservices
- Partner with product managers on priorities

Basic Qualifications
- 3+ years of non-internship professional software development experience
- Experience programming with at least one software programming language such as Java, Python or C++
- {FUNDAMENTALS_LINE}
- {DEGREE_LINE}
- Strong written and verbal communication skills

Preferred Qualifications
- Experience with AWS and Docker
- Knowledge of professional software engineering best practices for the full lifecycle
"""


@pytest.fixture(autouse=True)
def no_ai(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def weights(req):
    return {i.label: (i.importance, i.weight) for i in req.items() if i.kind == "skill"}


# ---- 1. Only qualifications make must-haves ----------------------------------

def test_responsibility_skills_have_low_weight():
    req = extract_requirements(JD)
    w = weights(req)
    assert w["Agile"] == ("nice", 1.0) and w["Microservices"] == ("nice", 1.0)
    assert "Agile" in req.nice_to_have_skills and "Agile" not in req.must_have_skills


def test_basic_qualification_skills_are_must_have_and_preferred_stay_nice():
    req = extract_requirements(JD)
    w = weights(req)
    assert w["Java or Python or C++"] == ("must", 3.0)
    for fundamental in ("Data Structures", "Algorithms", "Object-Oriented Design",
                        "Distributed Systems", "Databases", "Networking"):
        assert w[fundamental] == ("must", 3.0), fundamental
    assert w["AWS"] == ("nice", 1.0) and w["Docker"] == ("nice", 1.0)


def test_a_skill_in_both_basic_and_responsibilities_stays_must_have():
    req = extract_requirements("Key Responsibilities\n- Build services in Python\nBasic Qualifications\n- Python\n")
    assert req.must_have_skills == ["Python"] and req.nice_to_have_skills == []


def test_intro_text_outside_the_requirements_section_is_low_weight():
    req = extract_requirements("Our stack is Kafka and Redis.\nBasic Qualifications\n- Python\n")
    assert req.must_have_skills == ["Python"]
    assert set(req.nice_to_have_skills) == {"Kafka", "Redis"}


def test_jobs_without_any_requirements_section_are_unchanged():
    req = extract_requirements("Senior Python backend engineer, Django/PostgreSQL/AWS, 5+ years")
    assert set(req.must_have_skills) == {"Python", "Django", "PostgreSQL", "AWS"}
    # ...and "Responsibilities" alone doesn't turn everything into must-haves
    req = extract_requirements("Responsibilities\n- Build with Python\n")
    assert req.must_have_skills == [] and req.nice_to_have_skills == ["Python"]


# ---- 2. Role fit ---------------------------------------------------------------

@pytest.mark.parametrize("headline,expected", [
    ("Software Engineer", 1.0),
    ("Software Developer", 1.0),
    ("Software Development Engineer", 1.0),
    ("Software Engineering Lead", 1.0),
    ("Mechanical Engineer", 0.0),         # "Engineer" alone is not a match
    ("Software Tester", 0.5),             # right field, different role
])
def test_software_engineer_and_developer_fully_match_software_development_engineer(headline, expected):
    req = extract_requirements(JD)
    item = next(i for i in req.items() if i.kind == "title")
    resume = Resume(id="t", candidate_name="Fake", headline=headline, text=headline + ".", skills=[])
    assert score_candidate(build_profile(resume), [item]).raw_score == pytest.approx(100 * expected)


def test_other_role_nouns_must_appear_as_written():
    req = extract_requirements("Job Title: Data Analyst\nSQL")
    item = next(i for i in req.items() if i.kind == "title")
    def credit(text):
        return score_candidate(build_profile(Resume(id="t", candidate_name="F", text=text)), [item]).raw_score
    assert credit("Data analyst at a bank") == 100
    assert credit("Data engineer at a bank") == 50     # topic matches, role noun doesn't


# ---- 3. Computer-science fundamentals and "not scored" -----------------------------

def test_fundamentals_line_becomes_six_separate_requirements():
    assert set(extract_requirements(FUNDAMENTALS_LINE).must_have_skills) == {
        "Data Structures", "Algorithms", "Object-Oriented Design", "Distributed Systems",
        "Databases", "Networking"}


def test_fundamentals_are_scored_from_resumes():
    req = extract_requirements(FUNDAMENTALS_LINE)
    items = req.items()
    strong = Resume(id="s", candidate_name="Fake", skills=["PostgreSQL", "Kafka"],
                    text="Designed distributed systems and algorithms with strong data structures. "
                         "Object-oriented design. TCP/IP networking.")
    weak = Resume(id="w", candidate_name="Fake", text="Wrote marketing copy.")
    assert score_candidate(build_profile(strong), items).score == 100
    assert score_candidate(build_profile(weak), items).score == 0
    # PostgreSQL implies databases; Kafka implies distributed systems.
    implied = Resume(id="i", candidate_name="Fake", skills=["PostgreSQL", "Kafka"], text="Engineer.")
    got = {r.requirement for r in score_candidate(build_profile(implied), items).met}
    assert got == {"Databases", "Distributed Systems"}


def test_unscorable_lines_are_listed_as_not_scored():
    req = extract_requirements(JD)
    assert req.other == ["Strong written and verbal communication skills"]
    assert req.other_nice == ["Knowledge of professional software engineering best practices for the full lifecycle"]
    # They never enter the rule-based score.
    assert not any(i.kind == "other" for i in req.items(include_other=False))
    # Lines with something scoreable are not listed.
    assert not any("years" in o or "Bachelor" in o or "data structures" in o for o in req.other + req.other_nice)
    # Responsibilities are not requirements, so they aren't listed either.
    assert not any("product managers" in o for o in req.other + req.other_nice)


def test_results_page_shows_not_scored(client):
    as_role(client, "recruiter")
    page = client.post("/recruiter/match/", data={"job_text": JD}).get_data(as_text=True)
    assert "<dt>Not scored</dt>" in page
    assert "Strong written and verbal communication skills" in page
    assert "Data Structures" in page and "Networking" in page


# ---- 4. "or equivalent practical experience" -------------------------------------------

def test_equivalent_experience_flag_is_read_from_the_degree_line():
    req = extract_requirements(DEGREE_LINE)
    assert req.education_level == 1 and req.education_equivalent
    assert "or equivalent experience" in next(i.label for i in req.items() if i.kind == "education")
    for line in ("Bachelor's degree in computer science or a related field",
                 "Bachelor's degree or equivalent degree"):
        assert not extract_requirements(line).education_equivalent, line
    assert extract_requirements("BS in CS or 5 years of experience").education_equivalent


def _education(resume_text, years=None, line=DEGREE_LINE):
    item = next(i for i in extract_requirements(line).items() if i.kind == "education")
    resume = Resume(id="e", candidate_name="Fake", text=resume_text, years_experience=years)
    return score_candidate(build_profile(resume), [item])


def test_no_degree_but_work_experience_is_not_penalised():
    m = _education("Software engineer. Built payment services.", years=7)
    assert m.score == 100 and "equivalent" in m.met[0].detail


def test_too_little_experience_is_still_penalised():
    assert _education("Intern.", years=1).score == 0
    assert _education("Intern.", years=None).score == 0


def test_without_the_equivalent_clause_a_missing_degree_still_costs():
    m = _education("Software engineer.", years=9, line="Bachelor's degree in computer science")
    assert m.score == 0
    assert _education("BS in Computer Science.", years=0, line=DEGREE_LINE).score == 100


def test_whole_job_end_to_end():
    candidates = [
        Resume(id="a", candidate_name="Ada Fake", headline="Software Engineer",
               text="Software Engineer, 6 years of experience. Python. Data structures, algorithms, "
                    "object-oriented design, distributed systems, databases, networking.",
               skills=["Python", "AWS"], years_experience=6),
        Resume(id="b", candidate_name="Bo Fake", headline="Barista", text="Barista. 6 years of experience.",
               years_experience=6),
    ]
    report = match_job(JD, candidates)
    top = report.matches[0]
    assert top.candidate_name == "Ada Fake" and top.score > 70
    met = {r.requirement: r for r in top.met}
    assert met["Role fit: Software Development Engineer"].credit == 1.0
    assert met[DEGREE_LINE.split(" in ")[0] + " (or higher) or equivalent experience"].credit == 1.0
    assert all(m.candidate_name != "Bo Fake" or m.score < 35 for m in report.matches)


# ---- AI mode ------------------------------------------------------------------------------

def test_ai_gets_the_same_section_and_degree_rules(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    sloppy = {
        "title": "Software Development Engineer",
        "must_have_skills": ["Agile", "Microservices", "Data Structures", "AWS"],
        "nice_to_have_skills": [], "min_years": 3, "years_required": True,
        "education": "bachelor", "education_required": True,   # (no education_equivalent in the reply)
        "certifications": [], "other_requirements": [], "other_nice_to_have": [],
    }
    seen = []

    def fake_post(url, headers, payload, timeout):
        seen.append(payload)
        user = payload["messages"][0]["content"]
        if "Job description:" in user:
            return {"stop_reason": "end_turn", "content": [{"type": "text", "text": json.dumps(sloppy)}]}
        reqs = json.loads(user.split("Requirements:\n", 1)[1].split("\n\nCandidates", 1)[0])
        cands = json.loads(user.split("Candidates (anonymised):\n", 1)[1])
        out = {"candidates": [{"label": c["label"], "assessments": [
            {"id": r["id"], "credit": 1, "evidence": "seen"} for r in reqs]} for c in cands]}
        return {"stop_reason": "end_turn", "content": [{"type": "text", "text": json.dumps(out)}]}

    monkeypatch.setattr(ai, "_post_json", fake_post)
    report = match_job(JD, [Resume(id="a", candidate_name="Ada Fake", text="Software engineer.", skills=[])])
    req = report.requirements
    assert req.source == "ai"
    assert {"Agile", "Microservices", "AWS"} <= set(req.nice_to_have_skills)      # demoted
    assert "Data Structures" in req.must_have_skills                               # Basic Qualifications
    assert req.education_equivalent
    assert any("or equivalent experience" in i.label for i in report.scored_requirements if i.kind == "education")
    system = seen[0]["system"]
    assert "responsibilities" in system and "education_equivalent" in system
    assert "equivalent experience" in next(p for p in seen if "Candidates" in p["messages"][0]["content"])["system"]


ONE_LINE = "Senior Python backend engineer. Must have: Django, PostgreSQL, AWS. 5+ years of experience. Nice to have: Kubernetes."


def test_labels_on_one_line_are_read_like_separate_sections():
    one = extract_requirements(ONE_LINE)
    split = extract_requirements(ONE_LINE.replace(" Must", "\nMust").replace(" Nice", "\nNice"))
    assert one == split
    assert one.must_have_skills == ["Django", "PostgreSQL", "AWS"] and "Kubernetes" in one.nice_to_have_skills
    assert one.min_years == 5 and one.years_required


@pytest.mark.parametrize("text, must, nice", [
    ("Nice to have: Kubernetes. Must have: Django", ["Django"], ["Kubernetes"]),
    ("Required skills: Django, Docker; preferred skills: Kubernetes", ["Django", "Docker"], ["Kubernetes"]),
    ("Must-have: Django, nice-to-have: Kubernetes", ["Django"], ["Kubernetes"]),
    # Without a label and a colon the words are part of the sentence, as before.
    ("Must have: Django", ["Django"], []),
    ("Django, preferred", [], ["Django"]),
])
def test_inline_label_boundaries(text, must, nice):
    req = extract_requirements(text)
    assert (req.must_have_skills, req.nice_to_have_skills) == (must, nice)


def test_the_example_in_the_job_box_can_be_read(client):
    as_role(client, "recruiter")
    example = "Finance manager. Required: 5+ years of experience, bachelor's degree, budgeting, CPA. Preferred: Power BI"
    assert f'placeholder="e.g. {example}…"' in client.get("/recruiter/match/").get_data(as_text=True)
    r = extract_requirements(example)
    assert r.title == "Finance manager" and r.min_years == 5 and r.years_required and r.education_level == 1 and r.must_have_skills == ["Budgeting"]
    assert [(c.name, c.required) for c in r.certifications] == [("CPA", True)] and r.nice_to_have_skills == ["Power BI"]
