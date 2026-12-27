"""Tests for the uploader view (/upload/). Files are generated in memory."""
import io
import re

import pytest

from app.data.models import Role
from app.validation import size_text
from tests.conftest import as_role
from tests.fixtures_util import make_docx, make_pdf

RESUME_TEXT = """Casey Example
Backend Developer
Denver, CO | (555) 010-2222
Python and Django developer with 6 years of experience. Docker, PostgreSQL, AWS.
"""


@pytest.fixture
def uploader(client):
    return as_role(client, "uploader")


def post_upload(client, data=None, filename="casey.pdf", content=None, **overrides):
    form = {"name": "Casey Example", "email": "casey@example.com", "headline": ""}
    form.update(overrides)
    if data is not False:
        body = content if content is not None else make_pdf(RESUME_TEXT)
        form["resume"] = (io.BytesIO(body), filename)
    return client.post("/upload/", data=form, content_type="multipart/form-data")


def uploads_for(store, email):
    return [r for r in store.list_resumes() if r.email == email]


# ---- happy paths ------------------------------------------------------------
def test_form_renders(uploader):
    resp = uploader.get("/upload/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'name="resume"' in html and 'accept=".pdf,.docx' in html
    assert "10 MB" in html


def test_pdf_upload_stores_resume_and_file(uploader, store):
    resp = post_upload(uploader)
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/upload/done")

    [r] = uploads_for(store, "casey@example.com")
    assert r.candidate_name == "Casey Example"
    assert r.source == "upload" and r.file_type == "pdf" and r.filename == "casey.pdf"
    assert "Django" in r.text
    assert r.headline == "Backend Developer"         # picked from the file
    assert r.years_experience == 6.0
    assert r.phone == "(555) 010-2222"
    assert r.location == "Denver, CO"
    assert {"Python", "Django", "Docker", "PostgreSQL", "AWS"} <= set(r.skills)

    f = store.get_resume_file(r.id)
    assert f.filename == "casey.pdf" and f.content_type == "application/pdf"
    assert f.data.startswith(b"%PDF")

    person = store.find_person_by_email("casey@example.com")
    assert r.person_id == person.id and person.role == Role.UPLOADER


def test_confirmation_page_shows_stored_fields(uploader):
    resp = post_upload(uploader, headline="Platform Engineer")
    page = uploader.get(resp.headers["Location"]).get_data(as_text=True)
    assert "Casey Example" in page
    assert "Platform Engineer" in page            # form headline wins
    assert "About 6 years" in page
    assert "Django" in page
    assert "recruiter" in page.lower()
    assert "Upload another version" in page


def test_docx_upload(uploader, store):
    resp = post_upload(uploader, filename="casey.docx", content=make_docx(RESUME_TEXT))
    assert resp.status_code == 302
    [r] = uploads_for(store, "casey@example.com")
    assert r.file_type == "docx"
    assert "Django" in r.skills
    f = store.get_resume_file(r.id)
    assert f.content_type.endswith("wordprocessingml.document")
    assert f.data[:2] == b"PK"  # .docx is a zip


def test_same_email_reuses_person_and_adds_version(uploader, store):
    post_upload(uploader)
    post_upload(uploader, name="Casey E.", email="CASEY@example.com")
    people = [p for p in store.list_people() if p.email.lower() == "casey@example.com"]
    assert len(people) == 1
    versions = [r for r in store.list_resumes() if r.person_id == people[0].id]
    assert len(versions) == 2


def test_existing_person_role_is_not_changed(uploader, store):
    recruiter = store.add_person("Riley Example", "riley@example.com", Role.RECRUITER)
    post_upload(uploader, name="Riley Example", email="riley@example.com")
    assert store.get_person(recruiter.id).role == Role.RECRUITER
    [r] = uploads_for(store, "riley@example.com")
    assert r.person_id == recruiter.id


# ---- errors -----------------------------------------------------------------
@pytest.mark.parametrize("filename,content,message", [
    ("casey.txt", b"plain text resume", "PDF or Word"),
    ("casey.doc", b"old word file", "Old .doc files"),
    ("casey.png", b"\x89PNG", "PDF or Word"),
    ("casey.pdf", b"this is not really a pdf", "isn&#39;t a PDF"),
    ("casey.docx", b"not a zip", "isn&#39;t a Word"),
])
def test_unsupported_or_corrupt_file(uploader, store, filename, content, message):
    before = len(store.list_resumes())
    resp = post_upload(uploader, filename=filename, content=content)
    assert resp.status_code == 400
    html = resp.get_data(as_text=True)
    assert message in html
    assert 'value="Casey Example"' in html and 'value="casey@example.com"' in html
    assert len(store.list_resumes()) == before
    assert store.find_person_by_email("casey@example.com") is None


@pytest.mark.parametrize("overrides,message", [
    ({"name": ""}, "enter your full name"),
    ({"email": ""}, "enter your email"),
    ({"email": "not-an-email"}, "valid email"),
    ({"headline": "x" * 200}, "Headline is too long"),
])
def test_missing_or_invalid_fields(uploader, store, overrides, message):
    before = len(store.list_resumes())
    resp = post_upload(uploader, **overrides)
    assert resp.status_code == 400
    assert message in resp.get_data(as_text=True)
    assert len(store.list_resumes()) == before


def test_missing_file(uploader, store):
    before = len(store.list_resumes())
    resp = post_upload(uploader, data=False)
    assert resp.status_code == 400
    assert "choose a PDF or Word" in resp.get_data(as_text=True)
    assert len(store.list_resumes()) == before


def test_done_without_upload_redirects_to_form(uploader):
    resp = uploader.get("/upload/done")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/upload/")


# ---- role access ------------------------------------------------------------
def test_recruiter_is_forbidden(client):
    as_role(client, "recruiter")
    assert client.get("/upload/").status_code == 403
    assert post_upload(client).status_code == 403
    assert client.get("/upload/done").status_code == 403


def test_admin_is_allowed(client, store):
    as_role(client, "admin")
    assert client.get("/upload/").status_code == 200
    assert post_upload(client).status_code == 302
    assert uploads_for(store, "casey@example.com")


def test_error_messages_are_announced_as_alerts_and_others_politely(uploader):
    page = post_upload(uploader, email="not-an-email").get_data(as_text=True)
    assert '<div class="flash flash-error" role="alert">' in page
    page = uploader.get(post_upload(uploader).location).get_data(as_text=True)
    assert '<div class="flash flash-success" role="status">' in page


@pytest.mark.parametrize("field, sent", [
    ("name", {"name": ""}), ("email", {"email": "not-an-email"}), ("headline", {"headline": "x" * 200}),
    ("resume", {"data": False}), ("resume", {"content": b"not a pdf"}), ("resume", {"filename": "casey.txt"}),
])
def test_a_problem_is_marked_and_said_at_its_field(uploader, field, sent):
    page = post_upload(uploader, **sent).get_data(as_text=True)
    [control] = re.findall(r'<input[^>]*aria-invalid="true"[^>]*>', page)
    assert f'id="{field}"' in control
    described = [re.search(rf'<(\w+)[^>]*id="{i}"[^>]*>(.*?)</\1>', page, re.S) for i in re.search(r'aria-describedby="([^"]+)"', control)[1].split()]
    assert all(described)                                     # every id it names exists
    flashed = re.search(r'<div class="flash flash-error" role="alert">(.*?)</div>', page, re.S)[1]
    assert flashed and any(flashed == d[2].strip() for d in described)
    assert "aria-invalid" not in uploader.get("/upload/").get_data(as_text=True)


@pytest.mark.parametrize("name", ["履歴書" * 80 + ".pdf", "\U0001F600" * 200 + ".pdf", "é" * 251 + ".pdf", "a" * 251 + ".pdf"])
def test_a_long_file_name_in_any_alphabet_is_stored_and_opens(app, uploader, store, name):
    data = make_pdf(RESUME_TEXT)
    assert post_upload(uploader, filename=name, content=data).status_code == 302
    resume = next(r for r in store.list_resumes() if r.filename == name)
    kept = store.get_resume_file(resume.id)
    assert kept.data == data and kept.filename.endswith(".pdf") and len(kept.filename.encode()) <= 255


# ---- limits in words --------------------------------------------------------
@pytest.mark.parametrize("size,text", [
    (10 * 1024 * 1024, "10 MB"), (50 * 1024 * 1024, "50 MB"), (1536 * 1024, "1.5 MB"), (100 * 1024, "100 KB"),
    (1024 * 1024 - 1, "1023.9 KB"), (2 * 1024 * 1024 - 1, "1.9 MB"), (1023, "1023 bytes"),
])
def test_size_text_never_overstates(size, text):
    assert size_text(size) == text


@pytest.mark.parametrize("cap,text", [(100 * 1024, "100 KB"), (1536 * 1024, "1.5 MB"), (10 * 1024 * 1024, "10 MB")])
def test_hints_and_413_page_give_the_exact_limit(app, uploader, cap, text):
    app.config["MAX_CONTENT_LENGTH"] = cap
    for url in ("/upload/", "/upload/home"):
        html = uploader.get(url).get_data(as_text=True)
        assert f'data-max-file-bytes="{cap}"' in html and f'data-max-file-size="{text}"' in html
        assert f"up to {text}." in html and f"max {text}." in html
    resp = post_upload(uploader, content=b"x" * cap)
    assert resp.status_code == 413 and f"at most {text}." in resp.get_data(as_text=True)
