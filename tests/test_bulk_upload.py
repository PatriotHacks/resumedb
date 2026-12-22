"""Phase 6C: several resumes in one upload, and duplicate detection. Synthetic data only."""
import hashlib
import io
import json
import logging
import os

import pytest

from app import create_app
from app.data import DuplicateFile
from app.data.models import Resume, Role, StoredFile
from app.services.duplicates import possible_duplicates
from tests.conftest import as_role
from tests.fixtures_util import make_docx, make_pdf

URL = "/upload/bulk"


def pdf(name, phone="", extra=""):
    return make_pdf(f"{name}\nBackend Developer\n{phone}\nPython and Docker, 4 years of experience.\n{extra}")


def entry(name, content=None, filename=None, email=None):
    """(filename, content, name, email) of one file in a batch."""
    slug = name.lower().replace(" ", ".")
    return (filename or f"{slug}.pdf", pdf(name) if content is None else content, name,
            f"{slug}@example.com" if email is None else email)


def post(client, *entries, **extra):
    return client.post(URL, content_type="multipart/form-data", data={
        "resumes": [(io.BytesIO(content), filename) for filename, content, _, _ in entries],
        "name": [e[2] for e in entries], "email": [e[3] for e in entries], **extra})


def statuses(resp):
    import re
    return re.findall(r'class="up-result up-(\w+)"', resp.get_data(as_text=True))


def uploaded(store):
    return [r for r in store.list_resumes() if r.source == "upload"]


@pytest.fixture
def uploader(client):
    return as_role(client, "uploader")


# ---- batches ----------------------------------------------------------------
def test_every_file_is_stored_with_its_own_details(uploader, store):
    word = entry("Bo Fake", make_docx("Bo Fake\nData Analyst\nSQL and Python"), "bo.docx")
    resp = post(uploader, entry("Ann Fake"), word)
    assert resp.status_code == 200 and statuses(resp) == ["stored", "stored"]
    by_name = {r.candidate_name: r for r in uploaded(store)}
    assert set(by_name) == {"Ann Fake", "Bo Fake"}
    assert by_name["Bo Fake"].email == "bo.fake@example.com" and by_name["Bo Fake"].file_type == "docx"
    assert by_name["Ann Fake"].headline == "Backend Developer" and "Python" in by_name["Ann Fake"].skills
    for r in by_name.values():
        assert store.get_person(r.person_id).email == r.email and store.get_person(r.person_id).role == Role.UPLOADER
    assert store.get_resume_file(by_name["Bo Fake"].id).data == word[1]


def test_bad_files_do_not_stop_good_ones_and_leave_nothing(uploader, store):
    resp = post(uploader, entry("Ann Fake"), entry("Bad Fake", b"not a pdf"), entry("Txt Fake", b"text", "a.txt"),
                entry("Mislabelled Fake", make_docx("x"), "m.pdf"), entry("", pdf("No Name"), "n.pdf", "n@example.com"),
                entry("Mail Fake", email="nope"), entry("Zed Fake"))
    assert statuses(resp) == ["stored"] + ["rejected"] * 5 + ["stored"]
    html = resp.get_data(as_text=True)
    assert "isn&#39;t a PDF" in html and "PDF or Word" in html and "full name" in html and "valid email" in html
    assert "2 stored, 5 rejected" in html
    assert {r.candidate_name for r in uploaded(store)} == {"Ann Fake", "Zed Fake"}
    assert store.find_person_by_email("bad.fake@example.com") is None


def test_one_save_failure_is_rolled_back_and_the_rest_continue(uploader, store, monkeypatch, caplog):
    real = type(store).add_resume

    def flaky(self, resume, *args, **kwargs):
        if resume.candidate_name == "Fail Fake":
            raise OSError("disk full for fail.fake@example.com")
        return real(self, resume, *args, **kwargs)
    monkeypatch.setattr(type(store), "add_resume", flaky)
    with caplog.at_level(logging.DEBUG):
        resp = post(uploader, entry("Ann Fake"), entry("Fail Fake"), entry("Zed Fake"))
    assert statuses(resp) == ["stored", "error", "stored"] and "disk full" not in resp.get_data(as_text=True)
    assert store.find_person_by_email("fail.fake@example.com") is None
    ours = "\n".join(r.getMessage() for r in caplog.records)
    assert "batch_file_failed" in ours
    for private in ("Fake", "fake", "example.com", "Python", "disk full"):
        assert private not in ours
    monkeypatch.undo()
    # The same batch again: only the failed file is new.
    assert statuses(post(uploader, entry("Fail Fake"))) == ["stored"]


def test_failed_duplicate_check_after_saving_still_reports_success(client, store, monkeypatch):
    as_role(client, "admin")
    monkeypatch.setattr(type(store), "list_resumes", lambda self: (_ for _ in ()).throw(OSError("down")))
    resp = post(client, entry("Ann Fake"))
    assert statuses(resp) == ["stored"] and "couldn't check" in resp.get_data(as_text=True)


# ---- limits -----------------------------------------------------------------
def test_twenty_files_pass_and_twenty_one_store_nothing(uploader, store):
    entries = [entry(f"Many {i:02}") for i in range(21)]
    resp = post(uploader, *entries)
    assert resp.status_code == 400 and "at most 20" in resp.get_data(as_text=True) and uploaded(store) == []
    assert statuses(post(uploader, *entries[:20])) == ["stored"] * 20


def test_file_limit_rejects_only_that_file(app, uploader, store):
    small = pdf("Ann Fake")
    app.config["MAX_CONTENT_LENGTH"] = len(small)            # exactly at the limit is allowed
    resp = post(uploader, entry("Ann Fake", small), entry("Big Fake", small + b"x"))
    assert statuses(resp) == ["stored", "rejected"] and "too large" in resp.get_data(as_text=True)


def test_batch_limit_refuses_the_whole_batch(app, uploader, store):
    app.config["BATCH_MAX_BYTES"] = 1024 * 1024
    big = b"%PDF-" + b"x" * (600 * 1024)
    resp = post(uploader, entry("Ann Fake", big), entry("Bo Fake", big))
    assert resp.status_code == 413 and "1 MB together" in resp.get_data(as_text=True) and uploaded(store) == []


def test_larger_body_is_only_for_the_bulk_page_and_its_roles(app, client):
    app.config["MAX_CONTENT_LENGTH"] = 100 * 1024
    body = b"x" * (200 * 1024)
    as_role(client, "uploader")
    assert client.post("/upload/", data={"resume": (io.BytesIO(body), "a.pdf")}).status_code == 413
    assert statuses(post(client, entry("Ann Fake", body))) == ["rejected"]
    as_role(client, "recruiter")
    app.config["CSRF_ENABLED"] = True                        # the check that reads the body before the role is refused
    assert post(client, entry("Ann Fake", body)).status_code == 413


def test_files_after_the_time_limit_are_reported_not_dropped(app, uploader, store):
    app.config["BATCH_MAX_SECONDS"] = -1
    resp = post(uploader, entry("Ann Fake"), entry("Bo Fake"))
    assert statuses(resp) == ["error", "error"] and "took too long" in resp.get_data(as_text=True) and uploaded(store) == []


@pytest.mark.parametrize("data", [
    {}, {"resumes": (io.BytesIO(b""), "")},
    {"resumes": [(io.BytesIO(b"a"), "a.pdf"), (io.BytesIO(b"b"), "b.pdf")], "name": ["Ann Fake"], "email": ["a@example.com"]},
])
def test_missing_files_or_unmatched_details_store_nothing(uploader, store, data):
    resp = uploader.post(URL, data=data, content_type="multipart/form-data")
    assert resp.status_code == 400 and uploaded(store) == []


# ---- access -----------------------------------------------------------------
def test_roles_and_csrf(tmp_path):
    app = create_app({"TESTING": True, "CSRF_ENABLED": True, "RESUMEDB_DATA_DIR": str(tmp_path)})
    client = app.test_client()
    store = app.extensions["resumedb_store"]
    with client.session_transaction() as s:
        s["preview_role"] = "uploader"
    page = client.get(URL)
    assert page.status_code == 200 and 'name="csrf_token"' in page.get_data(as_text=True)
    assert post(client, entry("Ann Fake")).status_code == 400 and uploaded(store) == []
    with client.session_transaction() as s:
        token = next(v for k, v in s.items() if "csrf" in k and "context" not in k)
    assert statuses(post(client, entry("Ann Fake"), csrf_token=token)) == ["stored"]


def test_recruiters_are_refused_and_admins_allowed(client, store):
    as_role(client, "recruiter")
    assert client.get(URL).status_code == 403 and post(client, entry("Ann Fake")).status_code == 403
    assert uploaded(store) == []
    as_role(client, "admin")
    assert client.get(URL).status_code == 200 and statuses(post(client, entry("Ann Fake"))) == ["stored"]


# ---- identical files ----------------------------------------------------------
def test_same_file_twice_in_a_batch_is_stored_once(uploader, store):
    same = pdf("Ann Fake")
    resp = post(uploader, entry("Ann Fake", same, "one.pdf"), entry("Other Fake", same, "two.pdf"))
    assert statuses(resp) == ["stored", "duplicate"] and "“one.pdf” in this batch" in resp.get_data(as_text=True)
    assert len(uploaded(store)) == 1 and store.find_person_by_email("other.fake@example.com") is None


def test_a_rejected_first_copy_does_not_block_the_second(uploader, store):
    same = pdf("Ann Fake")
    assert statuses(post(uploader, entry("", same, "a.pdf", "a@example.com"), entry("Ann Fake", same))) == ["rejected", "stored"]


def test_same_file_in_a_later_batch_changes_nothing(uploader, store, tmp_path):
    same = pdf("Ann Fake")
    post(uploader, entry("Ann Fake", same))
    before = (tmp_path / "data" / "mockdb.json").read_bytes()
    resp = post(uploader, entry("Renamed Fake", same, "other.pdf"))
    assert statuses(resp) == ["duplicate"] and "Ann" not in resp.get_data(as_text=True)
    assert (tmp_path / "data" / "mockdb.json").read_bytes() == before


def test_store_check_and_write_are_one_step(store):
    file = StoredFile("a.pdf", "application/pdf", b"same")
    first = store.add_resume(Resume("Ann Fake", "text"), file)
    second = Resume("Bo Fake", "text")
    with pytest.raises(DuplicateFile):
        store.add_resume(second, file, unique_file=True)
    assert [r.id for r in store.resumes_with_file(hashlib.sha256(b"same").hexdigest())] == [first.id]
    assert not os.path.exists(os.path.join(store.files_dir, second.id))


def test_race_between_check_and_save_rolls_back_the_person(uploader, store, monkeypatch):
    same = pdf("Ann Fake")
    post(uploader, entry("Ann Fake", same))
    real, calls = type(store).resumes_with_file, []
    monkeypatch.setattr(type(store), "resumes_with_file",
                        lambda self, sha: calls.append(1) or ([] if len(calls) == 1 else real(self, sha)))
    assert statuses(post(uploader, entry("Bo Fake", same))) == ["duplicate"]
    assert store.find_person_by_email("bo.fake@example.com") is None


def test_hashes_survive_restart_follow_the_file_and_cover_older_data(store, tmp_path):
    from app.data.mock_store import MockStore
    r = store.add_resume(Resume("Ann Fake", "text"), StoredFile("a.pdf", "application/pdf", b"one"))
    store.set_resume_file(r.id, StoredFile("a.pdf", "application/pdf", b"two"))
    want = hashlib.sha256(b"two").hexdigest()
    assert store.file_hash(r.id) == want
    # A data file written before hashes were kept; its resume records had no new field and still have none.
    db = json.load(open(store.db_path))
    del db["file_hashes"]
    assert all("sha" not in key and "hash" not in key for key in db["resumes"][0])
    json.dump(db, open(store.db_path, "w"))
    again = MockStore(store.data_dir)
    assert again.file_hash(r.id) == want and [x.id for x in again.resumes_with_file(want)] == [r.id]
    again.delete_resume(r.id)
    assert again.resumes_with_file(want) == [] and again.file_hash(r.id) == ""
    assert again.resumes_with_file("") == []


# ---- versions and possible duplicates -------------------------------------------
def test_updated_resume_becomes_a_newer_version_even_within_one_batch(uploader, client, store):
    resp = post(uploader, entry("Ann Fake"), entry("Ann Fake", pdf("Ann Fake", extra="Now also Kubernetes.")))
    assert statuses(resp) == ["stored", "stored"]
    html = resp.get_data(as_text=True)
    assert html.count("newer version") == 1 and "Possible duplicate" not in html
    new, old = uploaded(store)
    assert "Kubernetes" in new.text and new.person_id == old.person_id and new.uploaded_at > old.uploaded_at
    as_role(client, "recruiter")
    page = client.get(f"/recruiter/resumes/{old.id}").get_data(as_text=True)
    assert "view the latest version" in page and new.id in page and "Possible duplicate" not in page


def person(name, email, phone=""):
    return Resume(name, "text", email=email, phone=phone)


@pytest.mark.parametrize("a,b,reason", [
    (person("Sam Fake", "a@example.com"), person("Sam Fake", "b@example.com"), None),                 # name only
    (person("Sam Fake", "", ""), person("Sam Fake", "", ""), None),
    (person("Sam Fake", "a@example.com"), person("sam  fake", "A@example.com"), None),                # a version
    (person("Sam Fake", "a@example.com"), person("Kim Fake", "A@example.com "), "same email"),
    (person("Sam Fake", "a@example.com", "+1 (555) 010-1234"), person("S. Fake", "b@example.com", "555.010.1234"), "same phone"),
    (person("Sam Fake", "a@example.com", "123"), person("Kim Fake", "b@example.com", "123"), None),  # not a phone number
])
def test_what_counts_as_a_possible_duplicate(a, b, reason):
    for x, y in ((a, b), (b, a)):
        found = possible_duplicates(x, [x, y])
        assert (reason is None and found == []) or (found[0][0] is y and found[0][1].startswith(reason))


def test_identical_names_are_separate_candidates(uploader, store):
    resp = post(uploader, entry("Sam Fake", pdf("Sam Fake", "(555) 010-3001"), email="sam1@example.com"),
                entry("Sam Fake", pdf("Sam Fake", "(555) 010-3002"), email="sam2@example.com"))
    assert statuses(resp) == ["stored", "stored"] and "Possible duplicate" not in resp.get_data(as_text=True)
    assert len({r.person_id for r in uploaded(store)}) == 2


def test_library_matches_are_shown_to_staff_but_not_to_uploaders(client, store):
    known = store.add_resume(Resume("Known Fake", "text", email="known@example.com", phone="(555) 010-4000"))
    as_role(client, "uploader")
    html = post(client, entry("New Fake", pdf("New Fake", "555 010 4000"))).get_data(as_text=True)
    assert "Known" not in html and known.id not in html and "Possible duplicate" not in html
    [new] = uploaded(store)[:1]
    as_role(client, "recruiter")
    page = client.get(f"/recruiter/resumes/{new.id}").get_data(as_text=True)
    assert "Possible duplicate" in page and known.id in page and "same phone number" in page
    as_role(client, "admin")
    html = post(client, entry("Third Fake", pdf("Third Fake", "+1 555 010 4000"))).get_data(as_text=True)
    assert "Possible duplicate" in html and known.id in html and new.id in html
    assert store.get_resume(known.id) == known               # nothing merged or changed


def test_warning_within_a_batch_is_shown_to_the_uploader(uploader):
    html = post(uploader, entry("Ann Fake", pdf("Ann Fake", "555 010 5000")),
                entry("Bo Fake", pdf("Bo Fake", "555 010 5000"))).get_data(as_text=True)
    assert html.count("Possible duplicate") == 2 and "ann.fake.pdf" in html


# ---- single upload ------------------------------------------------------------
def single(client, content, name="Ann Fake", email="ann.fake@example.com", headline=""):
    return client.post("/upload/", data={"name": name, "email": email, "headline": headline,
                                         "resume": (io.BytesIO(content), "a.pdf")})


def test_single_upload_skips_an_exact_repeat_but_allows_corrections(uploader, client, store):
    same = pdf("Ann Fake")
    assert single(uploader, same).status_code == 302
    repeat = single(uploader, same)
    assert repeat.status_code == 409 and "already stored" in repeat.get_data(as_text=True) and len(uploaded(store)) == 1
    fixed = single(uploader, same, email="ann.correct@example.com")
    assert fixed.status_code == 302 and "Both records are kept" in uploader.get("/upload/done").get_data(as_text=True)
    assert single(uploader, same, headline="Platform Engineer").status_code == 302
    assert single(uploader, pdf("Ann Fake", extra="Now also Kubernetes.")).status_code == 302
    assert len(uploaded(store)) == 4
    as_role(client, "recruiter")
    corrected = next(r for r in uploaded(store) if r.email == "ann.correct@example.com")
    assert "identical file" in client.get(f"/recruiter/resumes/{corrected.id}").get_data(as_text=True)


def test_single_upload_unexpected_error_is_a_503(uploader, store, monkeypatch):
    monkeypatch.setattr("app.views.uploader.extract_fields", lambda *a, **k: 1 / 0)
    assert single(uploader, pdf("Ann Fake")).status_code == 503 and uploaded(store) == []


def test_bulk_resumes_are_searchable_and_matched(client, store):
    as_role(client, "uploader")
    post(client, entry("Ann Fake", pdf("Ann Fake", extra="Cobol and Fortran expert.")))
    as_role(client, "recruiter")
    assert "Ann Fake" in client.get("/recruiter/?q=Fortran").get_data(as_text=True)
    page = client.post("/recruiter/match/", data={"job_text": "Backend Developer. Must have Python and Docker."})
    assert page.status_code == 200 and "Ann Fake" in page.get_data(as_text=True)
