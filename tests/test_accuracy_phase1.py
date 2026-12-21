"""Phase 1 regression tests: negation, employment vs education dates, and
unrelated numbers. Resumes are fake. Affirmative cases are here too, so credit
for real qualifications is proven to survive."""
import pytest

from app.data.models import Resume
from app.services.matching import match_job
from app.services.matching.redact import build_profile
from app.services.matching.requirements import extract_requirements
from app.services.matching.scoring import score_candidate
from app.services.negation import is_negated
from app.services.resume_fields import extract_fields, find_skills, find_years_experience
from tests.conftest import as_role


@pytest.fixture(autouse=True)
def no_ai(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def credit(requirement_text, resume_text, skills=None, headline="", **kw):
    """Score one fake resume against a job line; return the skill/cert/education Reason credit (0..1)."""
    items = [i for i in extract_requirements(requirement_text).items() if i.kind != "title"]
    profile = build_profile(Resume(id="x", candidate_name="Fake Person", text=resume_text, skills=skills or [],
                                   headline=headline, **kw))
    return score_candidate(profile, items).raw_score / 100


# ---- negated skills earn nothing ---------------------------------------------------

@pytest.mark.parametrize("text", [
    "No professional AWS experience.",
    "I have no experience with AWS",
    "Never used AWS in production",
    "Worked on web apps without AWS",
    "Lacks AWS experience",
    "Haven't worked with AWS",
    "Not familiar with AWS",
    "Has not used AWS.",
    "Python developer, no AWS",
    "Skills: Python. AWS: none",
    "Zero exposure to AWS",
    "No experience with Docker, Kubernetes or AWS",         # negation covers the whole list
    "Unable to use AWS",
])
def test_negated_mentions_are_not_skills(text):
    assert "AWS" not in find_skills(text)
    assert credit("Required: AWS", text) == 0


@pytest.mark.parametrize("text", [
    "Built services on AWS.",
    "Experienced with AWS and Docker",
    "AWS, Docker, Python",
    "Not only AWS but also GCP",                  # "not only" isn't a negation
    "No longer on-prem: migrated everything to AWS",
    "No downtime migration to AWS",
    "Zero-downtime deploys on AWS",
    "Python developer; strong AWS skills",
    "Learned AWS at work",
])
def test_affirmative_mentions_keep_their_credit(text):
    assert "AWS" in find_skills(text)
    assert credit("Required: AWS", text) == 1.0


def test_negation_is_scoped_to_its_own_clause():
    text = "No professional AWS experience, but strong Docker and Kubernetes skills."
    assert find_skills(text) == ["Docker", "Kubernetes"]
    assert credit("Required: Docker", text) == 1.0
    mixed = "Experienced in Python and Docker. No AWS experience. Worked with Kubernetes."
    assert find_skills(mixed) == ["Python", "Docker", "Kubernetes"]
    assert is_negated("Python, no AWS", 11, 14) and not is_negated("Python, no AWS", 0, 6)


def test_a_stale_skill_tag_cannot_override_a_negating_resume():
    # A resume stored before this fix may carry an AWS tag created from "No AWS experience".
    assert credit("Required: AWS", "No professional AWS experience.", skills=["AWS"]) == 0
    # But a tag with no contradicting text is trusted, as before.
    assert credit("Required: AWS", "Cloud engineer.", skills=["AWS"]) == 1.0


def test_negated_certifications_and_degrees_earn_nothing():
    assert credit("Required: PMP certification", "No PMP certification yet.") == 0
    assert credit("Required: PMP certification", "PMP certified project manager.") == 1.0
    assert credit("Bachelor's degree required", "No bachelor's degree; self-taught.") == 0
    assert credit("Bachelor's degree required", "Bachelor's degree in Computer Science.") == 1.0


def test_either_of_and_at_least_n_groups_ignore_negated_options():
    one_of = "Required: at least one of AWS, Docker or Kubernetes"
    assert credit(one_of, "No AWS, no Docker, no Kubernetes experience.") == 0
    assert credit(one_of, "No AWS experience, but built Docker images.") == 1.0
    two_of = "Experience with at least two of the following: AWS, Docker, Kubernetes, Terraform."
    assert credit(two_of, "Used Docker and Terraform. No AWS experience. No Kubernetes.") == 1.0
    assert credit(two_of, "Used Docker. No AWS experience; no Kubernetes; never Terraform.") == 0.5


def test_evidence_decides_rank_between_paired_candidates():
    jd = "Backend Engineer\nBasic Qualifications\n- AWS\n- Python\n"
    yes = Resume(id="y", candidate_name="Yara Fake", headline="Backend Engineer", skills=find_skills("Python, AWS"),
                 text="Backend Engineer. Built Python services on AWS.")
    no = Resume(id="n", candidate_name="Nia Fake", headline="Backend Engineer",
                skills=find_skills("Python. No professional AWS experience."),
                text="Backend Engineer. Python services. No professional AWS experience.")
    report = match_job(jd, [no, yes])
    names = [m.candidate_name for m in report.matches]
    assert names == ["Yara Fake", "Nia Fake"]
    assert report.matches[0].score > report.matches[1].score
    assert any(r.requirement == "AWS" for r in report.matches[1].missing)


# ---- employment vs education dates ---------------------------------------------------------

EDU_ONLY = """Jordan Fake
Education
B.S. Computer Science, State University, 2020 - 2024
Skills
Python, SQL
"""

WORK_AND_SCHOOL = """Jordan Fake
Education
B.S. Computer Science, State University, 2016 - 2020
Experience
Software Engineer, Acme Corp, 2020 - 2024
"""


def test_education_dates_are_not_employment():
    assert find_years_experience(EDU_ONLY, current_year=2026) is None          # unknown, not 4
    assert extract_fields(EDU_ONLY, current_year=2026).years_experience is None
    assert find_years_experience(WORK_AND_SCHOOL, current_year=2026) == 4.0    # only the job
    assert find_years_experience("Education: M.S. Data Science, University of Fake, 2018 - 2020", current_year=2026) is None


def test_headingless_resumes_use_the_school_words_around_a_range():
    assert find_years_experience("B.S. Computer Science\nState University 2018 - 2022", current_year=2026) is None
    assert find_years_experience("Engineer at Acme, 2018 - 2022", current_year=2026) == 4.0


def test_sections_other_than_experience_do_not_count_when_headings_exist():
    text = "Projects\nHome lab 2019 - 2025\nExperience\nDeveloper, Acme, 2022 - 2024\n"
    assert find_years_experience(text, current_year=2026) == 2.0
    assert find_years_experience("Volunteer\nFood bank 2015 - 2020\n", current_year=2026) is None


def test_overlapping_jobs_are_merged():
    text = "Experience\nDeveloper, A, 2018 - 2022\nConsultant, B, 2020 - 2024\n"
    assert find_years_experience(text, current_year=2026) == 6.0                # not 8
    assert find_years_experience("Experience\nDev, A, 2015 - 2016\nDev, B, 2020 - 2022\n", current_year=2026) == 3.0


def test_present_ranges_use_the_current_year():
    assert find_years_experience("Experience\nEngineer, Acme, 2023 - present\n", current_year=2026) == 3.0


# ---- unrelated numbers --------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "Migrated 10 years of archival data to a new platform.",
    "Archived 12 years of customer data.",
    "Built a tool that processes 5 years of logs.",
    "Completed a 4 year degree in biology.",
    "Warranty of 3 years on all products.",
    "Mentored interns for 2 years.",
])
def test_unrelated_numbers_are_not_experience(text):
    assert find_years_experience(text, current_year=2026) is None


@pytest.mark.parametrize("text,years", [
    ("8 years of experience in software", 8),
    ("Over 7 years of professional experience", 7),
    ("5+ years of hands-on Python experience", 5),
    ("Experience: 6 years", 6),
    ("10+ years in IT, 3 years managing teams", 10),
    ("Engineer with 9 years building APIs", 9),
])
def test_stated_experience_still_counts(text, years):
    assert find_years_experience(text, current_year=2026) == years


def test_unrelated_numbers_do_not_override_real_history():
    text = ("Experience\nEngineer, Acme, 2021 - 2024\n"
            "- Migrated 10 years of archival data to the cloud\n")
    assert find_years_experience(text, current_year=2026) == 3.0


def test_education_only_resume_scores_nothing_for_years_and_is_not_penalised_as_having_years():
    jd = "Software Engineer\nBasic Qualifications\n- 3+ years of experience\n- Python"
    candidate = Resume(id="e", candidate_name="Edu Fake", headline="Software Engineer", skills=["Python"],
                       text=EDU_ONLY, **{"years_experience": extract_fields(EDU_ONLY, current_year=2026).years_experience})
    report = match_job(jd, [candidate])
    m = report.matches[0]
    years = next(r for r in m.missing if "years" in r.requirement)
    assert years.credit == 0 and "not stated" in years.detail


def test_affirmative_qualifications_keep_full_credit_end_to_end():
    jd = "Backend Engineer\nBasic Qualifications\n- 5+ years of experience\n- AWS and Docker\n- Bachelor's degree"
    text = ("Backend Engineer\nSummary\nBackend engineer with 8 years of experience.\n"
            "Experience\nBackend Engineer, Acme, 2018 - present\n- Deployed on AWS and Docker\n"
            "Education\nBachelor of Science in Computer Science, State University, 2014 - 2018\n")
    fields = extract_fields(text, current_year=2026)
    c = Resume(id="a", candidate_name="Ada Fake", headline="Backend Engineer", text=text, skills=fields.skills,
               years_experience=fields.years_experience)
    report = match_job(jd, [c])
    assert report.matches[0].score == 100


def test_upload_with_a_negated_skill_does_not_tag_it(client):
    import io
    from tests.fixtures_util import make_docx
    as_role(client, "uploader")
    data = make_docx("Neg Fake\nSoftware Engineer\nExperience\nEngineer, Acme, 2020 - 2024\n"
                     "No professional AWS experience. Strong Python.\nEducation\nB.S., State University, 2016 - 2020\n")
    resp = client.post("/upload/", data={"name": "Neg Fake", "email": "neg@example.com", "headline": "",
                                         "resume": (io.BytesIO(data), "neg.docx")},
                       content_type="multipart/form-data", follow_redirects=True)
    page = resp.get_data(as_text=True)
    assert "Python" in page and "AWS" not in page
    assert "About 4 years" in page            # the job, not the degree
