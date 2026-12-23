"""Phase 2: document parsing limits, type checks and clean rejection. Fixtures are
generated fakes; limits are lowered per test so nothing needs to be huge."""
import hashlib
import io
import os
import zipfile

import pytest

from app import create_app
from app.data import get_store
from app.services.parsing import ParseLimits, UnsupportedFile, extract_text
from tests.conftest import as_role
from tests.fixtures_util import make_docx, make_pdf

TEXT = "Pat Fake\nSoftware Engineer\nPython and Docker.\n"


def pdf_pages(n, text="Page text"):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    for i in range(n):
        c.drawString(50, 700, f"{text} {i + 1}")
        c.showPage()
    c.save()
    return buf.getvalue()


def encrypted_pdf():
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.pdfencrypt import StandardEncryption
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter, encrypt=StandardEncryption("userpw", ownerPassword="ownerpw"))
    c.drawString(50, 700, "secret resume text")
    c.save()
    return buf.getvalue()


def image_only_pdf():
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.rect(50, 50, 200, 200, fill=1)           # drawing only, no text at all
    c.save()
    return buf.getvalue()


def zip_with(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


# ---- valid files still work ----------------------------------------------------------

def test_valid_files_are_read():
    assert "Python" in extract_text("a.pdf", make_pdf(TEXT))
    assert "Python" in extract_text("a.docx", make_docx(TEXT))
    assert "Python" in extract_text("a.txt", TEXT.encode())


# ---- type is checked from the bytes, not the name -----------------------------------------

@pytest.mark.parametrize("name,data,message", [
    ("a.pdf", make_docx(TEXT), "isn't a PDF"),
    ("a.pdf", b"plain text pretending to be a pdf", "isn't a PDF"),
    ("a.docx", make_pdf(TEXT), "isn't a Word"),
    ("a.docx", b"not a zip at all", "isn't a Word"),
    ("a.docx", zip_with({"hello.txt": b"just a zip"}), "isn't a Word"),
    ("a.txt", b"\x00" * 200 + b"binary", "doesn't look like a text file"),
])
def test_mislabelled_files_are_rejected(name, data, message):
    with pytest.raises(UnsupportedFile) as err:
        extract_text(name, data)
    assert message in str(err.value)


def test_encrypted_and_image_only_pdfs_are_rejected():
    with pytest.raises(UnsupportedFile, match="password-protected"):
        extract_text("a.pdf", encrypted_pdf())
    with pytest.raises(UnsupportedFile, match="No text found"):
        extract_text("a.pdf", image_only_pdf())


def test_corrupt_pdf_and_docx_are_rejected():
    with pytest.raises(UnsupportedFile):
        extract_text("a.pdf", b"%PDF-1.4\nthis is garbage\n%%EOF")
    broken = make_docx(TEXT)[:-60]                      # truncated zip
    with pytest.raises(UnsupportedFile):
        extract_text("a.docx", broken)


# ---- resource limits ---------------------------------------------------------------------------

def test_page_limit():
    assert extract_text("a.pdf", pdf_pages(3), ParseLimits(max_pages=3))
    with pytest.raises(UnsupportedFile, match="3 pages; the limit is 2"):
        extract_text("a.pdf", pdf_pages(3), ParseLimits(max_pages=2))


def test_extracted_text_limit():
    with pytest.raises(UnsupportedFile, match="too much text"):
        extract_text("a.pdf", pdf_pages(2, "x" * 80), ParseLimits(max_text_chars=60))
    with pytest.raises(UnsupportedFile, match="too much text"):
        extract_text("a.docx", make_docx("word " * 400), ParseLimits(max_text_chars=100))
    # Text files: characters count, not bytes, so 100 characters of 1 to 4 bytes pass and 101 don't.
    for char in "aé😀":
        assert extract_text("a.txt", (char * 100).encode(), ParseLimits(max_text_chars=100)) == char * 100
        with pytest.raises(UnsupportedFile, match="too much text|too large"):      # over the byte limit: not even decoded
            extract_text("a.txt", (char * 101).encode(), ParseLimits(max_text_chars=100))


def test_a_text_file_over_the_limit_is_refused_on_the_match_page(app, client):
    app.config["PARSE_MAX_TEXT_CHARS"] = 100
    as_role(client, "recruiter")
    r = client.post("/recruiter/match/", data={"job_file": (io.BytesIO(b"Python " * 20), "job.txt")})
    assert r.status_code == 400 and "contains too much text" in r.get_data(as_text=True)


def test_processing_time_limit_with_a_fake_clock():
    ticks = iter(range(0, 1000, 10))                     # every check, 10 "seconds" pass
    with pytest.raises(UnsupportedFile, match="took too long"):
        extract_text("a.pdf", pdf_pages(3), ParseLimits(max_seconds=15), clock=lambda: next(ticks))
    ticks = iter(range(0, 1000, 10))
    with pytest.raises(UnsupportedFile, match="took too long"):
        extract_text("a.docx", make_docx("one\ntwo\nthree\nfour"), ParseLimits(max_seconds=15), clock=lambda: next(ticks))


def test_zip_bomb_and_oversized_docx_are_rejected_before_parsing():
    base = make_docx(TEXT)
    with zipfile.ZipFile(io.BytesIO(base)) as src:
        entries = {i.filename: src.read(i.filename) for i in src.infolist()}
    bomb = zip_with({**entries, "word/media/huge.bin": b"\x00" * 5_000_000})        # ratio ~1000:1
    with pytest.raises(UnsupportedFile, match="expands abnormally"):
        extract_text("a.docx", bomb)
    with pytest.raises(UnsupportedFile, match="too large once unpacked"):
        extract_text("a.docx", base, ParseLimits(max_uncompressed_bytes=1000))
    with pytest.raises(UnsupportedFile, match="too many parts"):
        extract_text("a.docx", base, ParseLimits(max_zip_entries=2))


def test_limits_come_from_app_config():
    limits = ParseLimits.from_config({"PARSE_MAX_PAGES": 7, "PARSE_MAX_SECONDS": "3.5"})
    assert limits.max_pages == 7 and limits.max_seconds == 3.5 and limits.max_text_chars == ParseLimits().max_text_chars


# ---- the same limits apply through both upload forms -------------------------------------------------

@pytest.fixture
def small_app(tmp_path):
    return create_app({"TESTING": True, "SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(tmp_path / "d"),
                       "PARSE_MAX_PAGES": 2})


def _snapshot(app):
    with app.app_context():
        store = get_store()
        files = os.path.join(store.files_dir, "")
        return (sorted(r.id for r in store.list_resumes()), sorted(p.id for p in store.list_people()),
                sorted(os.listdir(files)))


def _upload(client, name, data, email="pat@example.com"):
    return client.post("/upload/", data={"name": "Pat Fake", "email": email, "headline": "",
                                         "resume": (io.BytesIO(data), name)},
                       content_type="multipart/form-data")


@pytest.mark.parametrize("name,data", [
    ("r.pdf", b"garbage not a pdf"),
    ("r.pdf", make_docx(TEXT)),
    ("r.docx", make_pdf(TEXT)),
    ("r.pdf", encrypted_pdf()),
    ("r.pdf", image_only_pdf()),
    ("r.pdf", pdf_pages(3)),                            # over the app's 2-page limit
    ("r.txt", TEXT.encode()),
    ("r.docx", b"PK\x03\x04 broken"),
])
def test_rejected_uploads_leave_no_record_person_or_file(small_app, name, data):
    client = small_app.test_client()
    as_role(client, "uploader")
    before = _snapshot(small_app)
    resp = _upload(client, name, data, email="brand.new@example.com")
    assert resp.status_code == 400
    assert _snapshot(small_app) == before                 # no resume, no new person, no file folder
    with small_app.app_context():
        assert get_store().find_person_by_email("brand.new@example.com") is None


def test_the_job_form_uses_the_same_checks(small_app):
    client = small_app.test_client()
    as_role(client, "recruiter")
    for name, data, text in [("jd.pdf", pdf_pages(3), "3 pages"), ("jd.pdf", make_docx(TEXT), "isn&#39;t a PDF"),
                             ("jd.docx", b"nope", "isn&#39;t a Word")]:
        resp = client.post("/recruiter/match/", data={"job_text": "", "job_file": (io.BytesIO(data), name)},
                           content_type="multipart/form-data")
        assert resp.status_code == 400 and text in resp.get_data(as_text=True)


def test_a_good_upload_is_stored_byte_identical(client):
    as_role(client, "uploader")
    data = make_pdf(TEXT)
    resp = client.post("/upload/", data={"name": "Pat Fake", "email": "pat@example.com", "headline": "",
                                         "resume": (io.BytesIO(data), "pat.pdf")}, content_type="multipart/form-data")
    assert resp.status_code == 302
    as_role(client, "recruiter")
    rid = next(r.id for r in client.application.extensions["resumedb_store"].list_resumes() if r.candidate_name == "Pat Fake")
    got = client.get(f"/recruiter/resumes/{rid}/file").data
    assert hashlib.sha256(got).hexdigest() == hashlib.sha256(data).hexdigest()


# ---- failures while saving leave nothing behind ------------------------------------------------------

def test_a_failed_save_removes_the_file_and_the_new_person(app, client, monkeypatch):
    store = app.extensions["resumedb_store"]
    real_write = type(store)._write
    state = {"n": 0}

    def flaky_write(self, db):
        # people/resume writes: fail the one that stores the resume record.
        if any(r.get("candidate_name") == "Pat Fake" for r in db["resumes"]):
            raise OSError("disk full")
        return real_write(self, db)

    monkeypatch.setattr(type(store), "_write", flaky_write)
    as_role(client, "uploader")
    before = _snapshot(app)
    resp = _upload(client, "pat.pdf", make_pdf(TEXT), email="pat.new@example.com")
    assert resp.status_code == 503 and "Nothing was stored" in resp.get_data(as_text=True)
    assert _snapshot(app) == before
    assert store.find_person_by_email("pat.new@example.com") is None


def test_files_without_records_are_never_served_and_are_purged(app):
    from app.data.models import Resume, StoredFile
    store = app.extensions["resumedb_store"]
    r = store.add_resume(Resume(candidate_name="Temp Fake", text="t"), StoredFile("t.pdf", "application/pdf", b"%PDF-"))
    assert store.get_resume_file(r.id) is not None and store.get_resume_file_info(r.id) == ("t.pdf", "application/pdf")
    # Simulate a crash: the record disappears but the folder stays.
    db = store._read()
    db["resumes"] = [x for x in db["resumes"] if x["id"] != r.id]
    store._write(db)
    assert os.path.isdir(os.path.join(store.files_dir, r.id))
    assert store.get_resume_file(r.id) is None and store.get_resume_file_info(r.id) is None
    assert store.purge_orphans() == 1 and not os.path.exists(os.path.join(store.files_dir, r.id))


def test_delete_removes_the_record_first(app, monkeypatch):
    from app.data.models import Resume, StoredFile
    import shutil
    store = app.extensions["resumedb_store"]
    r = store.add_resume(Resume(candidate_name="Del Fake", text="t"), StoredFile("d.pdf", "application/pdf", b"%PDF-"))
    monkeypatch.setattr(shutil, "rmtree", lambda *a, **k: (_ for _ in ()).throw(OSError("busy")))
    store.delete_resume(r.id)                                   # file removal fails, delete still succeeds
    assert store.get_resume_file(r.id) is None                  # and the leftover is unreachable
    monkeypatch.undo()
    assert store.purge_orphans() == 1                           # cleaned up on the next retry
