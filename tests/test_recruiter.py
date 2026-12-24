"""Tests for the recruiter resume library (list, search, detail, download, delete)."""
import pytest

from app.data import NotFound
from app.data.models import Resume, StoredFile
from app.views.recruiter import highlight
from tests.conftest import as_role


@pytest.fixture
def rclient(client):
    return as_role(client, "recruiter")


def _page(resp):
    return resp.get_data(as_text=True)


def _id_for(store, name):
    return next(r.id for r in store.list_resumes() if r.candidate_name == name)


def test_library_lists_all(rclient, store):
    resp = rclient.get("/recruiter/")
    assert resp.status_code == 200
    page = _page(resp)
    for r in store.list_resumes():
        assert r.candidate_name in page
    assert "10 resumes in the library" in page
    assert "Job match" in page


def test_search_narrows_results(rclient):
    page = _page(rclient.get("/recruiter/?q=kubernetes"))
    assert "Morgan Okonkwo" in page
    assert "Avery Quinlan" not in page
    assert "matching" in page


def test_search_empty_result(rclient):
    page = _page(rclient.get("/recruiter/?q=zzqxnotaword"))
    assert "0 resumes matching" in page
    assert "No resumes match" in page


def test_library_links_to_detail(rclient, store):
    rid = _id_for(store, "Morgan Okonkwo")
    page = _page(rclient.get("/recruiter/?q=kubernetes"))
    assert f"/recruiter/resumes/{rid}?q=kubernetes" in page


def test_detail_page_content(rclient, store):
    r = store.get_resume(_id_for(store, "Morgan Okonkwo"))
    page = _page(rclient.get(f"/recruiter/resumes/{r.id}"))
    assert r.candidate_name in page
    assert r.headline in page
    assert r.email in page
    assert "Kubernetes" in page
    assert "Yes, delete" in page            # in-page confirmation step
    assert "Download original" in page       # seeded samples get a generated FAKE PDF


def test_detail_highlights_query(rclient, store):
    rid = _id_for(store, "Morgan Okonkwo")
    page = _page(rclient.get(f"/recruiter/resumes/{rid}?q=kubernetes"))
    assert "<mark>Kubernetes</mark>" in page


def test_unknown_ids_404(rclient):
    assert rclient.get("/recruiter/resumes/nope").status_code == 404
    assert rclient.get("/recruiter/resumes/nope/file").status_code == 404
    assert rclient.post("/recruiter/resumes/nope/delete").status_code == 404


def test_file_download(rclient, store):
    r = store.add_resume(Resume(candidate_name="Lee Example", text="Go developer"),
                         StoredFile("lee.pdf", "application/pdf", b"%PDF-1.4 fake"))
    page = _page(rclient.get(f"/recruiter/resumes/{r.id}"))
    assert "Download original" in page
    resp = rclient.get(f"/recruiter/resumes/{r.id}/file")
    assert resp.status_code == 200
    assert resp.data == b"%PDF-1.4 fake"
    assert resp.mimetype == "application/pdf"
    assert "attachment" in resp.headers["Content-Disposition"]
    assert "lee.pdf" in resp.headers["Content-Disposition"]


def test_file_404_when_no_file(rclient, store):
    r = store.add_resume(Resume(candidate_name="Text Only", text="Plain text resume"))
    assert rclient.get(f"/recruiter/resumes/{r.id}/file").status_code == 404


def test_delete_flow(rclient, store):
    rid = _id_for(store, "Morgan Okonkwo")
    resp = rclient.post(f"/recruiter/resumes/{rid}/delete")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/recruiter/")
    page = _page(rclient.get("/recruiter/"))
    assert "Deleted the resume." in page and "Morgan Okonkwo" not in page
    assert "9 resumes in the library" in page
    with pytest.raises(NotFound):
        store.get_resume(rid)


def test_delete_requires_post(rclient, store):
    rid = _id_for(store, "Morgan Okonkwo")
    assert rclient.get(f"/recruiter/resumes/{rid}/delete").status_code == 405


def test_resume_text_is_escaped(rclient, store):
    evil = '<script>alert("x")</script> Kubernetes <b>bold</b>'
    r = store.add_resume(Resume(candidate_name="<i>Evil</i> Name", text=evil,
                                headline="<img src=x onerror=1>", skills=["<u>s</u>"]))
    page = _page(rclient.get(f"/recruiter/resumes/{r.id}?q=kubernetes"))
    assert "<script>alert" not in page
    assert "&lt;script&gt;" in page
    assert "<i>Evil</i>" not in page
    assert "<img src=x" not in page
    assert "<mark>Kubernetes</mark>" in page
    lib = _page(rclient.get("/recruiter/?q=<script>"))
    assert "<script>" not in lib.split("<main", 1)[1]


def test_highlight_escapes_and_marks():
    out = str(highlight("a<b> & CI/CD c++ x <b>", "ci/cd <b>"))
    assert out == ("a&lt;b&gt; &amp; <mark>CI/CD</mark> c++ x "
                   "<mark>&lt;b&gt;</mark>")
    assert str(highlight("<x>", "")) == "&lt;x&gt;"
    # whole words only
    assert "<mark>" not in str(highlight("javascript", "java"))


def test_uploader_gets_403(client, store):
    as_role(client, "uploader")
    rid = _id_for(store, "Morgan Okonkwo")
    assert client.get("/recruiter/").status_code == 403
    assert client.get(f"/recruiter/resumes/{rid}").status_code == 403
    assert client.get(f"/recruiter/resumes/{rid}/file").status_code == 403
    assert client.post(f"/recruiter/resumes/{rid}/delete").status_code == 403
    store.get_resume(rid)  # still there


def test_admin_allowed(client):
    as_role(client, "admin")
    assert client.get("/recruiter/").status_code == 200
