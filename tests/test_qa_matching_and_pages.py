"""Matching evidence and what pages show (QA-03, 07, 10 to 14, 16, 17). Synthetic people only."""
import pytest

from app.data.models import Resume
from app.services.matching import match_job
from app.services.matching.redact import build_profile
from app.services.matching.requirements import Requirement
from app.services.matching.scoring import _check
from app.services.matching.titles import role_fit
from tests.test_qa_search_and_upload import app, client, page, store, words  # noqa: F401  (fixtures)


def test_a_degree_is_not_a_job_title():
    body = "Experience\nData Clerk, Elm, 2019 - 2024\nEducation\nB.S. in Software Engineering, Alder University (2015 - 2019)"
    assert role_fit("Software Engineer", "", body)[0] == 0
    assert role_fit("Software Engineer", "", body + "\nExperience\nSoftware Engineer, Cedar, 2024 - 2025")[0] == 1


@pytest.mark.parametrize("body, met", [
    ("Certifications\nAWS Solutions Architect - Professional", 1.0),
    ("Certifications\nAWS D1.1 structural steel", 0.0),
    ("Certifications\nStudying for AWS Solutions Architect", 0.0),
    ("Experience\nAWS Solutions Architect, Cedar, 2019 - 2024", 0.0),     # a job, not a certificate
])
def test_an_aws_certificate_listed_without_the_word_certified(body, met):
    requirement = Requirement("cert:aws certified", "certification", "AWS Certified", "must", 3.0, "AWS Certified")
    assert _check(build_profile(Resume("Ada Synth", body)), requirement)[0] == met


@pytest.mark.parametrize("people, note", [(5, ""), (6, "1 more candidate has"), (8, "3 more candidates have")])
def test_equal_scores_left_out_of_the_list_are_said(app, store, people, note):
    for i in range(people):
        store.add_resume(Resume(f"Person {chr(65 + i)} Synth", "Skills\nPython"))
    assert match_job("Developer\nRequired: Python", store.list_resumes()).tied_beyond == max(0, people - 5)
    text = words(client(app, "recruiter").post("/recruiter/match/", data={"job_text": "Developer\nRequired: Python"}).get_data(as_text=True))
    assert note in text if note else "the same score as the last one" not in text


def test_an_empty_library_says_so_and_offers_nothing_to_save(app):
    text = client(app, "recruiter").post("/recruiter/match/", data={"job_text": "Developer\nRequired: Python"}).get_data(as_text=True)
    assert "The library is empty" in text and "Save this result" not in text
    assert "Nobody has been added yet" not in page(client(app, "admin"), "/recruiter/admin/?q=zz")


def test_one_year_is_singular_and_versions_are_numbered(app, store):
    old = store.add_resume(Resume("Ada Synth", "x", email="ada@example.com", years_experience=1.0, uploaded_at="2026-01-01T00:00:00+00:00"))
    new = store.add_resume(Resume("ada  synth", "y", email="ada@example.com", years_experience=2.5, uploaded_at="2026-02-01T00:00:00+00:00"))
    store.add_resume(Resume("Ada Synth", "z", email="other@example.com"))       # a namesake is not a version
    recruiter = client(app, "recruiter")
    text = words(page(recruiter, "/recruiter/?q=x"))
    assert "Version 1 of 2" in text and "1 year " in text and "1 yrs" not in text
    text = words(page(recruiter, "/recruiter/"))
    assert "Version 2 of 2" in text and "2.5 years" in text and text.count("Version ") == 2
    assert "<wbr>example.com</a>" in page(recruiter, f"/recruiter/resumes/{old.id}")
    assert "1 year " in words(page(recruiter, f"/recruiter/compare?compare={old.id}&compare={new.id}"))
    assert "Tick 2 to 4" in page(recruiter, "/recruiter/compare")


def test_the_job_file_can_be_dropped_and_word_bullets_are_drawn(app):
    text = page(client(app, "recruiter"), "/recruiter/match/")
    assert 'data-dropzone' in text and 'accept=".pdf,.docx,.txt"' in text
    script = client(app, "recruiter").get("/static/viewer.js").get_data(as_text=True)
    assert "plainBullets(doc)" in script
