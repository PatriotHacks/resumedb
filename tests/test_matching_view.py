"""Job match page (/recruiter/match/)."""
import io

import pytest

from tests.conftest import as_role
from tests.fixtures_util import make_docx, make_pdf

URL = "/recruiter/match/"
JD = "Senior Python backend engineer, Django/PostgreSQL/AWS, 5+ years"


@pytest.fixture(autouse=True)
def no_ai(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def test_access_by_role(client):
    as_role(client, "uploader")
    assert client.get(URL).status_code == 403
    assert client.post(URL, data={"job_text": JD}).status_code == 403
    for role in ("recruiter", "admin"):
        as_role(client, role)
        assert client.get(URL).status_code == 200


def test_form_renders(client):
    html = client.get(URL).get_data(as_text=True)
    assert 'name="job_text"' in html and 'name="job_file"' in html
    assert "matching.css" in html


def test_paste_and_match(client, store):
    resp = client.post(URL, data={"job_text": JD})
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert html.index("Avery Quinlan") < html.index("Drew Abernathy")
    assert "Jamie Westbrook" not in html
    assert "Rule-based" in html
    assert "100%" in html
    assert "PostgreSQL" in html and "5+ years" in html          # requirements shown
    assert "✓" in html and "✗" in html
    assert JD in html                                           # textarea keeps input
    avery = next(r for r in store.list_resumes() if r.candidate_name == "Avery Quinlan")
    assert f"/recruiter/resumes/{avery.id}" in html
    assert html.count('class="card match-card"') == 5


def test_empty_input_friendly_error(client):
    resp = client.post(URL, data={"job_text": "   "})
    assert resp.status_code == 400
    assert "Please paste a job description" in resp.get_data(as_text=True)


@pytest.mark.parametrize("name,maker", [("jd.pdf", make_pdf), ("jd.docx", make_docx),
                                        ("jd.txt", lambda t: t.encode())])
def test_upload_job_description(client, name, maker):
    data = {"job_text": "", "job_file": (io.BytesIO(maker(JD)), name)}
    resp = client.post(URL, data=data, content_type="multipart/form-data")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "Avery Quinlan" in html


def test_unsupported_upload(client):
    data = {"job_text": JD, "job_file": (io.BytesIO(b"x"), "jd.doc")}
    resp = client.post(URL, data=data, content_type="multipart/form-data")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 400
    assert ".doc files" in html
    assert JD in html


def test_ai_failure_shown_in_ui(client, monkeypatch):
    from app.services.matching import ai
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")

    def fail(*a, **k):
        raise TimeoutError("timed out")

    monkeypatch.setattr(ai, "_post_json", fail)
    html = client.post(URL, data={"job_text": JD}).get_data(as_text=True)
    assert "AI matching unavailable" in html
    assert "Rule-based" in html
    assert "Avery Quinlan" in html
