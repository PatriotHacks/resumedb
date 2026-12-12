"""End-to-end flow across all three views, through the real HTTP routes:

uploader uploads a PDF -> recruiter finds it, opens it, downloads it ->
recruiter runs a job match and it ranks first -> admin manages people ->
recruiter deletes the resume.

Uses only fake data; the AI is disabled so the rule-based matcher runs.
"""
import io
import re

from tests.conftest import as_role
from tests.fixtures_util import make_pdf

FAKE_RESUME = """Robin Testcase
Senior Mobile Engineer
Location: 1 Example Way, Faketown
robin.testcase@example.com | (555) 010-9999

SUMMARY
Mobile engineer with 7 years of experience building iOS and Android apps.

EXPERIENCE
Lead Mobile Engineer, Example Apps Co (2019 - present)
- Built Android apps in Kotlin and iOS apps in Swift for 3M users.
- Set up CI/CD with GitHub Actions; wrote REST APIs integrations.

EDUCATION
B.S. Computer Science, Example State University

SKILLS
Kotlin, Swift, Git, CI/CD, REST APIs
"""

JOB = """Senior Mobile Engineer
Requirements:
- 5+ years of mobile development experience
- Kotlin and Swift
- Bachelor's degree in Computer Science
Nice to have: GitHub Actions, GraphQL
"""


def _resume_id_from(html):
    m = re.search(r"/recruiter/resumes/([0-9a-f]{32})", html)
    assert m, "no resume link found"
    return m.group(1)


def test_full_flow(client, store, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    # 1. Uploader uploads a PDF resume.
    as_role(client, "uploader")
    resp = client.post("/upload/", data={
        "name": "Robin Testcase", "email": "robin.testcase@example.com",
        "headline": "Senior Mobile Engineer",
        "resume": (io.BytesIO(make_pdf(FAKE_RESUME)), "robin.pdf"),
    }, content_type="multipart/form-data", follow_redirects=True)
    assert resp.status_code == 200
    page = resp.get_data(as_text=True)
    assert "Kotlin" in page and "Swift" in page          # detected skills shown
    assert client.get("/recruiter/").status_code == 403   # uploader can't see library

    # 2. Recruiter searches the library and opens the resume.
    as_role(client, "recruiter")
    page = client.get("/recruiter/?q=kotlin swift").get_data(as_text=True)
    assert "Robin Testcase" in page
    resume_id = _resume_id_from(page)
    detail = client.get(f"/recruiter/resumes/{resume_id}").get_data(as_text=True)
    assert "Example Apps Co" in detail

    # 3. Recruiter downloads the original file.
    dl = client.get(f"/recruiter/resumes/{resume_id}/file")
    assert dl.status_code == 200
    assert dl.mimetype == "application/pdf" and dl.data.startswith(b"%PDF")

    # 4. Recruiter runs a job match: the uploaded candidate ranks first.
    page = client.post("/recruiter/match/", data={"job_text": JOB}).get_data(as_text=True)
    cards = re.findall(r"/recruiter/resumes/([0-9a-f]{32})", page)
    assert cards and cards[0] == resume_id
    assert "%" in page and "Kotlin" in page
    assert client.get("/recruiter/admin/").status_code == 403  # recruiter isn't admin

    # 5. Admin adds a recruiter and promotes them to admin.
    as_role(client, "admin")
    client.post("/recruiter/admin/people", data={
        "name": "New Recruiter", "email": "new.recruiter@example.com", "role": "recruiter"})
    person = store.find_person_by_email("new.recruiter@example.com")
    assert person is not None and person.role.value == "recruiter"
    client.post(f"/recruiter/admin/people/{person.id}/role", data={"role": "admin"})
    assert store.get_person(person.id).role.value == "admin"

    # 6. Admin removes the candidate's person record; the resume stays.
    robin = store.find_person_by_email("robin.testcase@example.com")
    client.post(f"/recruiter/admin/people/{robin.id}/delete")
    assert store.find_person_by_email("robin.testcase@example.com") is None
    assert store.get_resume(resume_id).person_id is None

    # 7. Recruiter deletes the resume; it's gone from search and matching.
    as_role(client, "recruiter")
    resp = client.post(f"/recruiter/resumes/{resume_id}/delete", follow_redirects=True)
    assert resp.status_code == 200
    assert "Robin Testcase" not in client.get("/recruiter/?q=kotlin").get_data(as_text=True)
    assert store.get_resume_file(resume_id) is None


def test_matching_is_name_and_address_blind(client, store, monkeypatch):
    """Same resume under a different name and address scores identically."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    as_role(client, "uploader")
    for name, email, addr in [("Robin Testcase", "r1@example.com", "1 Example Way, Faketown"),
                              ("Kim Otherperson", "r2@example.com", "99 Sample Rd, Elsewhere")]:
        text = FAKE_RESUME.replace("Robin Testcase", name).replace(
            "1 Example Way, Faketown", addr).replace("robin.testcase@example.com", email)
        client.post("/upload/", data={
            "name": name, "email": email,
            "resume": (io.BytesIO(make_pdf(text)), "cv.pdf"),
        }, content_type="multipart/form-data")

    from app.services.matching import match_job
    report = match_job(JOB, store.list_resumes())
    scores = {m.candidate_name: m.raw_score for m in report.matches}
    assert scores["Robin Testcase"] == scores["Kim Otherperson"]
