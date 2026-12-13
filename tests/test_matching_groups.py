"""Either-of skill lists, job-title detection, preferred skills, and cleaned
job text. Uses lines from a real job description; the candidates are fake."""
import json

import pytest

from app.data.models import Resume
from app.services.matching import ai, match_job
from app.services.matching.redact import build_profile
from app.services.matching.requirements import (extract_requirements, is_section_heading,
                                                skill_options, title_keywords)
from app.services.matching.scoring import score_candidate
from app.services.matching.text import clean_job_text

LANG_LINE = ("Proficiency in at least one modern programming language such as "
             "Java, Python, C++, C#, Go, Rust, or TypeScript.")
LANG_GROUP = "Java or Python or C++ or C# or Golang or Rust or TypeScript"

REAL_JD = f"""Role Summary
Join Amazon as a Software Development Engineer and help build services our customers use. [1] (https://www.example.com/jobs/software-development-engineer-java)

Basic Qualifications
- {LANG_LINE}
- 3+ years of non-internship professional software development experience [2] (https://example.com/refs?lang=go)
- Bachelor's degree in computer science or equivalent
- Experience with Docker and Kubernetes

Preferred Qualifications
- Experience with AWS, Terraform and Redis
"""


@pytest.fixture(autouse=True)
def no_ai(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def must(text):
    return extract_requirements(text).must_have_skills


# ---- Bug 1: "at least one ... such as A, B or C" is ONE requirement ----------

def test_language_line_is_one_either_of_requirement():
    req = extract_requirements(LANG_LINE)
    assert req.must_have_skills == [LANG_GROUP]
    assert skill_options(req.must_have_skills[0]) == ["Java", "Python", "C++", "C#", "Golang", "Rust", "TypeScript"]
    items = [i for i in req.items() if i.kind == "skill"]
    assert len(items) == 1 and items[0].weight == 3.0      # one must-have, not seven


def _candidate(skills, text="Software engineer."):
    return build_profile(Resume(id="x", candidate_name="Fake Person", text=text, skills=skills))


@pytest.mark.parametrize("skills,text,expected", [
    (["Rust"], "Rust developer.", 1.0),
    (["Go"], "Systems work.", 1.0),                         # "Go" in the skills list = Golang
    ([], "Services written in Go, deployed on Linux.", 1.0),
    (["TypeScript"], "Frontend.", 1.0),
    ([], "Experienced in Go programming and APIs.", 1.0),
    (["Excel"], "I like to go to market quickly.", 0.0),    # ordinary word "go" is not the language
    (["Ruby"], "Ruby on Rails.", 0.0),                      # not one of the listed languages
])
def test_any_one_language_fully_meets_it(skills, text, expected):
    req = extract_requirements(LANG_LINE)
    match = score_candidate(_candidate(skills, text), [i for i in req.items() if i.kind == "skill"])
    assert match.raw_score == pytest.approx(100 * expected)


def test_listing_several_languages_is_still_just_one_full_credit():
    req = extract_requirements(LANG_LINE)
    items = [i for i in req.items() if i.kind == "skill"]
    many = score_candidate(_candidate(["Java", "Python", "Rust"]), items)
    one = score_candidate(_candidate(["Java"]), items)
    assert many.score == one.score == 100


@pytest.mark.parametrize("line,expected", [
    ("Experience with at least one of Python, Java and Go.", ["Python or Java or Golang"]),
    ("One or more of: Django, Flask, FastAPI.", ["Django or Flask or FastAPI"]),
    ("Knowledge of any of Docker, Kubernetes, or Terraform", ["Docker or Kubernetes or Terraform"]),
    ("Any one of AWS, Azure or GCP is required.", ["AWS or Azure or GCP"]),
    ("Languages such as Python, Java or Ruby.", ["Python or Java or Ruby"]),
    ("Experience with tools like Jenkins, Git or Ansible", ["Jenkins or Git or Ansible"]),
    ("Django or Flask", ["Django or Flask"]),
])
def test_either_of_phrasings_make_one_group(line, expected):
    assert must(line) == expected


@pytest.mark.parametrize("line,expected", [
    ("Experience with Docker, Kubernetes and Terraform", ["Docker", "Kubernetes", "Terraform"]),
    ("Tools such as Docker, Kubernetes and AWS", ["Docker", "Kubernetes", "AWS"]),
    ("Must have Python and Java", ["Python", "Java"]),
    ("Django/PostgreSQL/AWS", ["Django", "PostgreSQL", "AWS"]),
])
def test_plain_and_lists_still_require_each_item(line, expected):
    assert set(must(line)) == set(expected) and len(must(line)) == len(expected)


def test_group_only_covers_its_own_list():
    out = must("At least one language such as Java or Python, and experience with Docker and Kubernetes.")
    assert out == ["Docker", "Kubernetes", "Java or Python"]


def test_comma_then_or_keeps_the_earlier_skill_required():
    assert must("Python, Django or Flask") == ["Python", "Django or Flask"]


# ---- Bug 2: titles ------------------------------------------------------------

def test_title_comes_from_join_as_sentence_not_the_heading():
    req = extract_requirements(REAL_JD)
    assert req.title == "Software Development Engineer"
    labels = [i.label for i in req.items()]
    assert "Role fit: Software Development Engineer" in labels
    assert not any("Role Summary" in label for label in labels)


@pytest.mark.parametrize("heading", [
    "Role Summary", "Job Summary", "Summary", "Overview", "Job Description", "About the role",
    "Basic Qualifications", "Preferred Qualifications", "Responsibilities", "Requirements",
    "What you'll do", "Benefits",
])
def test_headings_are_not_titles(heading):
    assert is_section_heading(heading)
    assert title_keywords(heading) == []


def test_no_title_means_no_role_fit_in_the_score():
    req = extract_requirements("Role Summary\nBasic Qualifications\n- Python and Docker\n")
    assert req.title == ""
    assert [i.kind for i in req.items()] == ["skill", "skill"]


def test_summary_in_a_resume_no_longer_earns_role_fit():
    resume = Resume(id="s", candidate_name="Fake", text="Summary\nSeasoned cook.", skills=[])
    req = extract_requirements("Role Summary\n- Python")
    assert not any(i.kind == "title" for i in req.items())
    match = score_candidate(build_profile(resume), req.items())
    assert match.score == 0


def test_generic_words_alone_are_not_a_match():
    assert title_keywords("Software Development Engineer") == ["Software", "Development"]
    assert title_keywords("Engineer") == [] and title_keywords("Senior Manager") == []
    req = extract_requirements("Engineer\nMust have: Python")
    assert not any(i.kind == "title" for i in req.items())
    # A resume that only shares "Engineer" gets nothing for role fit.
    req = extract_requirements("Join Acme as a Software Development Engineer.")
    item = next(i for i in req.items() if i.kind == "title")
    resume = Resume(id="e", candidate_name="Fake", headline="Mechanical Engineer", text="Mechanical Engineer", skills=[])
    assert score_candidate(build_profile(resume), [item]).raw_score == 0


def test_other_title_sources_still_work():
    assert extract_requirements("Job Title: Data Analyst II\nSQL").title == "Data Analyst II"
    assert extract_requirements("We are hiring a Python Developer to join our team.\nPython").title == "Python Developer"
    assert extract_requirements("Backend Python Engineer\nRequirements: Python").title == "Backend Python Engineer"


# ---- Preferred Qualifications, citations, links -------------------------------

def test_preferred_qualifications_skills_are_nice_to_have():
    req = extract_requirements(REAL_JD)
    assert req.nice_to_have_skills == ["Redis", "AWS", "Terraform"] or set(req.nice_to_have_skills) == {"AWS", "Terraform", "Redis"}
    assert set(req.must_have_skills) == {"Docker", "Kubernetes", LANG_GROUP}
    weights = {i.label: i.weight for i in req.items() if i.kind == "skill"}
    assert weights["AWS"] == weights["Redis"] == 1.0 and weights["Docker"] == 3.0


def test_citation_markers_and_links_are_ignored():
    text = "Python required [1] (https://example.com/java-go-rust-kotlin)\nSee [2] and www.example.org/scala"
    assert clean_job_text(text).strip().splitlines()[0] == "Python required"
    assert must(text) == ["Python"]
    assert extract_requirements(REAL_JD).min_years == 3      # "[2] (https://...)" didn't disturb years
    assert clean_job_text("[docs](https://example.com/x) matter") == "docs matter"


def test_whole_job_description_end_to_end():
    candidates = [
        Resume(id="a", candidate_name="Ada Fake", headline="Software Development Engineer",
               text="Software Development Engineer. 5 years of experience. Bachelor of Science. Docker, Kubernetes.",
               skills=["Rust", "Docker", "Kubernetes", "AWS"], years_experience=5),
        Resume(id="b", candidate_name="Bo Fake", headline="Accountant",
               text="Summary\nAccountant with 9 years of experience.", skills=["Excel"], years_experience=9),
    ]
    report = match_job(REAL_JD, candidates)
    assert report.requirements.title == "Software Development Engineer"
    top = report.matches[0]
    assert top.candidate_name == "Ada Fake"
    met = {r.requirement: r.credit for r in top.met}
    assert met[LANG_GROUP] == 1.0 and met["Docker"] == 1.0
    assert all(m.candidate_name != "Bo Fake" or m.score < 30 for m in report.matches)


# ---- AI mode gets the same fixes --------------------------------------------

def _fake_ai(monkeypatch, requirements_reply):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    seen = []

    def fake_post(url, headers, payload, timeout):
        seen.append(payload)
        user = payload["messages"][0]["content"]
        if "Job description:" in user:
            return {"stop_reason": "end_turn", "content": [{"type": "text", "text": json.dumps(requirements_reply)}]}
        reqs = json.loads(user.split("Requirements:\n", 1)[1].split("\n\nCandidates", 1)[0])
        cands = json.loads(user.split("Candidates (anonymised):\n", 1)[1])
        out = {"candidates": [{"label": c["label"], "assessments": [
            {"id": r["id"], "credit": 1, "evidence": "seen"} for r in reqs]} for c in cands]}
        return {"stop_reason": "end_turn", "content": [{"type": "text", "text": json.dumps(out)}]}

    monkeypatch.setattr(ai, "_post_json", fake_post)
    return seen


def test_ai_split_list_heading_title_and_preferred_are_corrected(monkeypatch):
    # A sloppy model reply: splits the language list, drops Go, uses a heading as
    # the title, and promotes a preferred skill to must-have.
    seen = _fake_ai(monkeypatch, {
        "title": "Role Summary",
        "must_have_skills": ["Java", "Python", "C++", "C#", "Rust or TypeScript", "AWS", "Docker"],
        "nice_to_have_skills": [],
        "min_years": 3, "years_required": True, "education": "bachelor", "education_required": True,
        "certifications": [], "other_requirements": [], "other_nice_to_have": [],
    })
    resume = Resume(id="a", candidate_name="Ada Fake", text="Rust developer with Docker and AWS.", skills=["Rust", "Docker"])
    report = match_job(REAL_JD, [resume])
    req = report.requirements
    assert req.source == "ai"
    assert req.title == "" and not any(i.kind == "title" for i in report.scored_requirements)
    assert LANG_GROUP in req.must_have_skills
    assert not any(s in req.must_have_skills for s in ("Java", "Python", "C++", "C#", "Rust or TypeScript"))
    assert "AWS" in req.nice_to_have_skills and "AWS" not in req.must_have_skills
    # The text the AI saw has no citation markers or links.
    sent = seen[0]["messages"][0]["content"]
    assert "[1]" not in sent and "https://" not in sent and "example.com" not in sent
    # ...and the prompt spells out the rules.
    assert "ONE entry" in seen[0]["system"] and "never a section heading" in seen[0]["system"].lower() or "section heading" in seen[0]["system"]


def test_ai_title_found_in_text_is_kept(monkeypatch):
    _fake_ai(monkeypatch, {
        "title": "Software Development Engineer", "must_have_skills": ["Python"], "nice_to_have_skills": [],
        "min_years": None, "years_required": True, "education": "none", "education_required": False,
        "certifications": [], "other_requirements": [], "other_nice_to_have": [],
    })
    report = match_job("Join Amazon as a Software Development Engineer. Python required.",
                       [Resume(id="a", candidate_name="Ada Fake", text="Python software development.", skills=["Python"])])
    assert report.requirements.title == "Software Development Engineer"
    assert any(i.kind == "title" for i in report.scored_requirements)
