"""'At least N of the following' requirements (partial credit) and role fit for
software titles. Candidates are fake."""
import json

import pytest

from app.data.models import Resume
from app.services.matching import ai, match_job
from app.services.matching.redact import build_profile
from app.services.matching.requirements import extract_requirements, skill_spec
from app.services.matching.scoring import score_candidate

TWO_OF = "Experience with at least two of the following: AWS, Docker, Kubernetes, Terraform."
GROUP = "At least 2 of: AWS, Docker, Kubernetes, Terraform"
DEGREE_LINE = "Bachelor's degree in computer science or equivalent practical experience"


@pytest.fixture(autouse=True)
def no_ai(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def must(text):
    return extract_requirements(text).must_have_skills


def candidate(skills, text="Engineer.", **kw):
    return build_profile(Resume(id="c", candidate_name="Fake Person", text=text, skills=skills, **kw))


def skill_items(text):
    return [i for i in extract_requirements(text).items() if i.kind == "skill"]


# ---- 1. "at least N of": one requirement, partial credit ---------------------------

def test_the_reported_line_is_one_requirement():
    assert must(TWO_OF) == [GROUP]
    items = skill_items(TWO_OF)
    assert len(items) == 1 and items[0].weight == 3.0 and items[0].label == GROUP
    assert skill_spec(GROUP) == (2, ["AWS", "Docker", "Kubernetes", "Terraform"])


def test_two_or_more_met_one_partly_met_none_missing():
    items = skill_items(TWO_OF)
    both = score_candidate(candidate(["AWS", "Docker"]), items)
    assert both.score == 100 and not both.missing
    r = both.met[0]
    assert r.credit == 1.0 and "AWS and Docker" in r.detail       # shows which ones

    three = score_candidate(candidate(["AWS", "Docker", "Terraform"]), items)
    assert three.score == 100 and "AWS, Docker and Terraform" in three.met[0].detail

    one = score_candidate(candidate(["Docker"]), items)
    r = one.met[0]
    assert r.credit == 0.5 and r.partial and one.score == 50
    assert r.detail == "has Docker (1 of 2 needed); missing AWS, Kubernetes, Terraform"

    none = score_candidate(candidate(["Excel"]), items)
    assert none.score == 0 and not none.met and none.missing[0].requirement == GROUP
    assert "none of AWS, Docker, Kubernetes, Terraform" in none.missing[0].detail


def test_skills_found_in_resume_text_count_too():
    m = score_candidate(candidate([], "Deployed services on Kubernetes using Terraform modules."),
                        skill_items(TWO_OF))
    assert m.score == 100 and "Kubernetes and Terraform" in m.met[0].detail


@pytest.mark.parametrize("line,needed,names", [
    ("Experience with at least two of the following: AWS, Docker, Kubernetes, Terraform.", 2, 4),
    ("At least 2 of: AWS, Docker, Kubernetes, Terraform", 2, 4),
    ("At least three of the following: AWS, Docker, Kubernetes, Terraform", 3, 4),
    ("At least 3 of AWS, Docker, Kubernetes or Terraform", 3, 4),
    ("Two or more of AWS, Docker, Kubernetes, Terraform", 2, 4),
    ("3 or more of the following: AWS, Docker, Kubernetes, Terraform", 3, 4),
    ("Any two of: Docker, Kubernetes, Terraform", 2, 3),
    ("Any 3 of Docker, Kubernetes, Terraform, AWS", 3, 4),
    ("Four of the following: AWS, Docker, Kubernetes, Terraform, Ansible", 4, 5),
    ("A minimum of two of AWS, Docker, Kubernetes", 2, 3),
    ("2 of the following: AWS, Docker, Kubernetes", 2, 3),
    ("Familiarity with at least five of Python, Java, Go, Rust, Ruby, PHP", 5, 6),
])
def test_any_count_written_as_words_or_digits(line, needed, names):
    out = must(line)
    assert len(out) == 1, out
    n, options = skill_spec(out[0])
    assert (n, len(options)) == (needed, names)


def test_bulleted_lists_work_like_inline_ones():
    jd = """Basic Qualifications
- Experience with at least two of the following:
  - AWS
  - Docker;
  - Kubernetes
  - Terraform.
- Python
"""
    assert must(jd) == ["Python", GROUP]
    flat = "Basic Qualifications\n- At least two of the following:\n- AWS\n- Docker\n- Kubernetes\n- Terraform\n\nPreferred Qualifications\n- Redis\n"
    assert extract_requirements(flat).must_have_skills == [GROUP]
    assert extract_requirements(flat).nice_to_have_skills == ["Redis"]
    named = "Qualifications\n- Experience with at least three of the following:\n- Amazon Web Services (AWS)\n- Docker containers\n- Go\n- Rust\n- Strong communication skills\n"
    req = extract_requirements(named)
    assert req.must_have_skills == ["At least 3 of: AWS, Docker, Golang, Rust"]
    assert req.other == ["Strong communication skills"]      # the next bullet is its own requirement


def test_asking_for_all_of_them_means_each_is_required():
    assert set(must("At least 3 of AWS, Docker, Kubernetes")) == {"AWS", "Docker", "Kubernetes"}
    assert must("At least one of AWS, Docker") == ["AWS or Docker"]      # N=1 stays an either-of


def test_years_are_not_counts_of_skills():
    req = extract_requirements("At least 2 years of experience with Docker and AWS")
    assert set(req.must_have_skills) == {"Docker", "AWS"} and req.min_years == 2
    assert must("At least three years of experience with Python") == ["Python"]


def test_a_count_group_survives_a_duplicate_single_skill():
    out = must(TWO_OF + "\nDocker experience is required.")
    assert GROUP in out and "Docker" in out         # Docker alone doesn't satisfy "two of"


# ---- 2. Role fit for software titles ---------------------------------------------------

JD_TITLE = "Senior Software Engineer"


def role(job_title, headline="", text=""):
    req = extract_requirements(f"Job Title: {job_title}\nBasic Qualifications\n- Python")
    item = next(i for i in req.items() if i.kind == "title")
    resume = Resume(id="r", candidate_name="Fake", headline=headline, text=text or headline)
    return score_candidate(build_profile(resume), [item])


@pytest.mark.parametrize("title,credit", [
    ("Software Engineer", 1.0), ("Senior Software Engineer", 1.0), ("Software Developer", 1.0),
    ("Software Development Engineer II", 1.0),
    ("Backend Developer", 0.75), ("Back-End Engineer", 0.75), ("Frontend Developer", 0.75),
    ("Front End Engineer", 0.75), ("Full-Stack Developer", 0.75), ("Full Stack Engineer", 0.75),
    ("Lead Backend Engineer", 0.75), ("Python Developer", 0.75), ("Web Developer", 0.75),
    ("Mobile Developer", 0.75), ("DevOps Engineer", 0.75), ("Data Engineer", 0.75), ("Developer", 0.75),
    ("Software Tester", 0.5),
    ("Mechanical Engineer", 0), ("Civil Engineer", 0), ("Electrical Engineer", 0),
    ("Chemical Engineer", 0), ("Sales Engineer", 0), ("Engineering Manager", 0), ("Project Manager", 0),
    ("Marketing Manager", 0), ("Product Manager", 0), ("Business Development Manager", 0),
    ("Real Estate Developer", 0), ("Accountant", 0),
])
def test_related_software_titles_count_and_unrelated_ones_do_not(title, credit):
    assert role(JD_TITLE, headline=title).raw_score == pytest.approx(100 * credit)


def test_titles_in_the_work_history_count():
    text = "Experience\nLead Backend Engineer, Northwind Widgets (2020 - present)\n- Built APIs\n"
    m = role(JD_TITLE, headline="", text=text)
    assert m.raw_score == 75 and "Lead Backend Engineer" in m.met[0].detail


def test_words_mentioned_in_passing_are_not_titles():
    text = ("Mechanical Engineer\n- Partnered with software engineers and backend developers\n"
            "Worked with frontend developers on dashboards for the plant\n")
    assert role(JD_TITLE, headline="Mechanical Engineer", text=text).raw_score == 0


def test_backend_job_prefers_the_same_specialty():
    assert role("Backend Engineer", headline="Backend Developer").raw_score == 100
    assert role("Backend Engineer", headline="Frontend Developer").raw_score == 75
    assert role("Backend Engineer", headline="Software Engineer").raw_score == 75
    assert role("Backend Engineer", headline="Mechanical Engineer").raw_score == 0
    assert role("Senior Python backend engineer", headline="Senior Python Backend Engineer").raw_score == 100


def test_non_software_job_titles_keep_the_old_word_matching():
    req = extract_requirements("Job Title: Data Analyst\nSQL")
    item = next(i for i in req.items() if i.kind == "title")
    m = score_candidate(build_profile(Resume(id="x", candidate_name="F", text="Data analyst at a bank")), [item])
    assert m.raw_score == 100


# ---- Whole job: both fixes together, with a no-degree candidate ---------------------------

JD = f"""Role Summary
Join Acme as a Senior Software Engineer and build services our customers rely on.

Basic Qualifications
- 3+ years of non-internship professional software development experience
- {TWO_OF}
- {DEGREE_LINE}

Preferred Qualifications
- Experience with Redis
"""


def test_whole_job_with_a_candidate_who_has_no_degree():
    candidates = [
        Resume(id="a", candidate_name="Ada Fake", headline="Backend Developer",
               text="Backend Developer. 6 years of experience.\n- Built services on AWS and Docker.",
               skills=["AWS", "Docker", "Python"], years_experience=6),                    # no degree
        Resume(id="b", candidate_name="Bo Fake", headline="Backend Developer",
               text="Backend Developer. 6 years of experience.\nBachelor of Science in Computer Science.",
               skills=["Docker"], years_experience=6),
        Resume(id="m", candidate_name="Max Fake", headline="Mechanical Engineer",
               text="Mechanical Engineer. 8 years of experience.", skills=["Excel"], years_experience=8),
    ]
    report = match_job(JD, candidates, top_n=5)
    assert report.requirements.title == "Senior Software Engineer"
    by = {m.candidate_name: m for m in report.matches}
    ada = {r.requirement: r for r in by["Ada Fake"].met}
    assert ada[GROUP].credit == 1.0 and "AWS and Docker" in ada[GROUP].detail
    edu = next(r for r in by["Ada Fake"].met if r.requirement.startswith("Bachelor"))
    assert edu.credit == 1.0 and "no degree listed" in edu.detail and "6 years" in edu.detail
    assert ada["Role fit: Senior Software Engineer"].credit == 0.75
    bo = {r.requirement: r for r in by["Bo Fake"].met}
    assert bo[GROUP].credit == 0.5 and bo[GROUP].partial
    assert by["Ada Fake"].score > by["Bo Fake"].score > by["Max Fake"].score
    # Eight years as a mechanical engineer is not *relevant* experience: no degree credit.
    max_edu = next(r for r in by["Max Fake"].missing if r.requirement.startswith("Bachelor"))
    assert max_edu.credit == 0 and by["Max Fake"].score < 30


# ---- AI mode ------------------------------------------------------------------------------------

def test_ai_gets_the_same_count_rule(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    sloppy = {
        "title": "Senior Software Engineer",
        "must_have_skills": ["AWS", "Docker", "Kubernetes", "Terraform"],     # split the list
        "nice_to_have_skills": [], "min_years": 3, "years_required": True,
        "education": "bachelor", "education_required": True, "education_equivalent": True,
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
    report = match_job(JD, [Resume(id="a", candidate_name="Ada Fake", text="Backend Developer", skills=["AWS"])])
    assert report.requirements.must_have_skills == [GROUP]
    assert "At least N of: A, B, C" in seen[0]["system"]
    assessor = next(p for p in seen if "Candidates" in p["messages"][0]["content"])
    assert "(how many of the listed items" in assessor["system"] and "Role fit" in assessor["system"]
