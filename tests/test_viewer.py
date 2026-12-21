"""Resume detail: document viewer data, raw file safety, and sample PDFs."""
import io

from pypdf import PdfReader

from app.data.models import Resume, StoredFile
from app.seed import backfill_sample_files, sample_pdf
from tests.conftest import as_role


def _page(resp):
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def _rec(client):
    return as_role(client, "recruiter")


def test_file_is_served_unchanged_with_no_script_headers(client, store):
    data = b"%PDF-1.4 exact bytes \x00\x01\x02"
    r = store.add_resume(Resume(candidate_name="Byte Check", text="x"), StoredFile("b.pdf", "application/pdf", data))
    resp = _rec(client).get(f"/recruiter/resumes/{r.id}/file")
    assert resp.data == data
    assert "attachment" in resp.headers["Content-Disposition"]
    assert "sandbox" in resp.headers["Content-Security-Policy"]
    assert resp.headers["X-Content-Type-Options"] == "nosniff"


def test_detail_has_tabs_viewer_and_csp(client, store):
    r = store.add_resume(Resume(candidate_name="Doc Kind", text="Python developer"),
                         StoredFile("cv.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", b"PK"))
    resp = _rec(client).get(f"/recruiter/resumes/{r.id}?q=python")
    page = _page(resp)
    assert 'data-kind="docx"' in page and "docx-preview.min.js" in page and "jszip.min.js" in page
    assert ">Document</button>" in page and ">Text</button>" in page
    assert 'id="tab-doc"' in page and 'aria-selected="true"' in page.split('id="tab-doc"')[1][:200]
    assert "<mark>Python</mark>" in page          # Text tab keeps highlighting
    assert "Download original" in page
    csp = resp.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "object-src 'none'" in csp
    assert "onchange=" not in page                # no inline handlers (CSP blocks them)


def test_pdf_uses_pdfjs(client, store):
    r = store.add_resume(Resume(candidate_name="Pdf Kind", text="x"), StoredFile("cv.pdf", "application/pdf", b"%PDF"))
    page = _page(_rec(client).get(f"/recruiter/resumes/{r.id}"))
    assert 'data-kind="pdf"' in page and "vendor/pdfjs-4.10.38/bridge.mjs" in page and "pdf.worker.min.mjs" in page


def test_no_file_shows_text_with_reason(client, store):
    r = store.add_resume(Resume(candidate_name="Text Only", text="Plain resume text"))
    page = _page(_rec(client).get(f"/recruiter/resumes/{r.id}"))
    assert "No original file was stored" in page
    assert "data-doc-viewer" not in page and "Download original" not in page
    assert 'id="tab-text"' in page and 'aria-selected="true"' in page.split('id="tab-text"')[1][:200]


def test_unviewable_file_type_explains_and_keeps_download(client, store):
    r = store.add_resume(Resume(candidate_name="Old Doc", text="Some text"),
                         StoredFile("cv.doc", "application/msword", b"\xd0\xcf"))
    page = _page(_rec(client).get(f"/recruiter/resumes/{r.id}"))
    assert "can&#39;t be shown in the browser" in page or "can't be shown in the browser" in page
    assert "Download original" in page and "data-doc-viewer" not in page


def test_a_historical_record_shows_its_own_version_and_links_to_the_latest(client, store):
    person = store.add_person("Vee Version", "vee@example.com")
    old = store.add_resume(Resume(candidate_name="Vee Version", text="v1 text", person_id=person.id, uploaded_at="2026-01-01T00:00:00Z"),
                           StoredFile("v1.pdf", "application/pdf", b"%PDF v1"))
    new = store.add_resume(Resume(candidate_name="Vee Version", text="v2 text", person_id=person.id, uploaded_at="2026-06-01T00:00:00Z"),
                           StoredFile("v2.pdf", "application/pdf", b"%PDF v2"))
    page = _page(_rec(client).get(f"/recruiter/resumes/{old.id}"))
    assert "v1 text" in page and "v2 text" not in page
    assert f"/recruiter/resumes/{old.id}/file" in page and f"/recruiter/resumes/{new.id}/file" not in page   # preview + download
    assert "v1.pdf" in page and "v2.pdf" not in page
    assert "view the latest version" in page and f'href="/recruiter/resumes/{new.id}"' in page
    latest = _page(client.get(f"/recruiter/resumes/{new.id}"))
    assert "v2 text" in latest and "view the latest version" not in latest


def test_samples_get_valid_generated_pdfs(store):
    for r in store.list_resumes():
        f = store.get_resume_file(r.id)
        assert f is not None and f.content_type == "application/pdf" and f.filename.endswith("-sample-resume.pdf")
        text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(f.data)).pages)
        assert r.candidate_name in text
    one = store.list_resumes()[0]
    assert sample_pdf(one).data == sample_pdf(one).data   # deterministic


def test_backfill_only_touches_samples_without_files(store):
    upload = store.add_resume(Resume(candidate_name="Real Upload", text="t", source="upload"))
    sample = store.list_resumes()[0]
    store.delete_resume(sample.id)
    store.add_resume(Resume(candidate_name=sample.candidate_name, text=sample.text, source="sample"))
    assert backfill_sample_files(store) == 1
    assert store.get_resume_file(upload.id) is None      # uploads are never given a generated file
    assert backfill_sample_files(store) == 0
