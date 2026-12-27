"""Phase 6C: several resumes in one upload, and duplicate detection. Synthetic data only."""
import hashlib
import io
import json
import logging
import os
import re
import threading

import pytest

from app import create_app
from app.data import DuplicateFile
from app.data.models import Resume, Role, StoredFile
from app.services.duplicates import is_version_of, possible_duplicates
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
    return re.findall(r'class="up-result up-(\w+)"', resp.get_data(as_text=True))


def text_of(resp):
    """The page without the visitor's random CSRF token."""
    return re.sub(r'(name="csrf_token" value=")[^"]+', r"\1", resp.get_data(as_text=True))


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
    real = type(store).add_upload

    def flaky(self, resume, *args, **kwargs):
        if resume.candidate_name == "Fail Fake":
            raise OSError("disk full for fail.fake@example.com")
        return real(self, resume, *args, **kwargs)
    monkeypatch.setattr(type(store), "add_upload", flaky)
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


@pytest.mark.parametrize("cap,text,batch,batch_text", [
    (100 * 1024, "100 KB", 250 * 1024, "250 KB"),
    (1536 * 1024, "1.5 MB", 2560 * 1024, "2.5 MB"),
    (10 * 1024 * 1024, "10 MB", 50 * 1024 * 1024, "50 MB"),
])
def test_bulk_page_and_messages_give_the_exact_limits(app, uploader, cap, text, batch, batch_text):
    app.config.update(MAX_CONTENT_LENGTH=cap, BATCH_MAX_BYTES=batch)
    html = uploader.get(URL).get_data(as_text=True)
    assert f'data-max-file-bytes="{cap}"' in html and f'data-max-batch-bytes="{batch}"' in html
    assert f"{text} each" in html and f"under {batch_text} together" in html
    assert f"(max {text})." in post(uploader, entry("Big Fake", b"x" * (cap + 1))).get_data(as_text=True)
    resp = post(uploader, entry("Big Fake", b"x" * batch))
    assert resp.status_code == 413 and f"under {batch_text} together" in resp.get_data(as_text=True)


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
    second = Resume("Bo Fake", "text", email="bo.fake@example.com")
    with pytest.raises(DuplicateFile):
        store.add_upload(second, file, unique_file=True)
    assert [r.id for r in store.resumes_with_file(hashlib.sha256(b"same").hexdigest())] == [first.id]
    assert not os.path.exists(os.path.join(store.files_dir, second.id))
    assert store.find_person_by_email("bo.fake@example.com") is None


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


def test_admin_single_upload_skips_an_exact_repeat_but_allows_corrections(client, store):
    uploader = as_role(client, "admin")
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
    monkeypatch.setattr("app.views.uploader.read_document", lambda *a, **k: 1 / 0)
    assert single(uploader, pdf("Ann Fake")).status_code == 503 and uploaded(store) == []


def test_bulk_resumes_are_searchable_and_matched(client, store):
    as_role(client, "uploader")
    post(client, entry("Ann Fake", pdf("Ann Fake", extra="Cobol and Fortran expert.")))
    as_role(client, "recruiter")
    assert "Ann Fake" in client.get("/recruiter/?q=Fortran").get_data(as_text=True)
    page = client.post("/recruiter/match/", data={"job_text": "Backend Developer. Must have Python and Docker."})
    assert page.status_code == 200 and "Ann Fake" in page.get_data(as_text=True)


# ---- what an uploader may learn (audit finding 6C-2) ------------------------------
@pytest.mark.parametrize("url", ["single", "bulk"])
def test_uploader_answer_for_a_known_file_does_not_depend_on_the_details(app, store, url):
    same = pdf("Ann Fake")
    store.add_upload(Resume("Ann Fake", "text", email="ann.fake@example.com", headline="Backend Developer"),
                     StoredFile("a.pdf", "application/pdf", same))
    before = open(store.db_path, "rb").read()
    seen = set()
    for name, email, headline in (("Ann Fake", "ann.fake@example.com", ""), ("Ann Fake", "ann.fake@example.com", "Backend Developer"),
                                  ("Ann Fake", "ann.fake@example.com", "Other"), ("Ann Fake", "new@example.com", ""),
                                  ("Bo Fake", "ann.fake@example.com", ""), ("Bo Fake", "new@example.com", "")):
        c = as_role(app.test_client(), "uploader")
        resp = (single(c, same, name, email, headline) if url == "single"
                else post(c, entry(name, same, "a.pdf", email)))
        page = text_of(resp)
        assert "uploaded before" in page and "use the single upload" not in page
        # The single form repeats what this visitor typed; nothing else may differ.
        page = re.sub(r'(<input[^>]* name="(?:name|email|headline)"[^>]* value=")[^"]*', r"\1", page)
        done = c.get("/upload/done")
        with c.session_transaction() as s:
            state = sorted(s)
        seen.add((resp.status_code, resp.headers.get("Location"), page, done.status_code, done.headers.get("Location"), tuple(state)))
    assert len(seen) == 1
    assert open(store.db_path, "rb").read() == before


def test_uploader_answer_for_a_new_file_does_not_depend_on_known_details(app, store):
    store.add_upload(Resume("Ann Fake", "text", email="ann.fake@example.com"), StoredFile("a.pdf", "application/pdf", b"old"))
    seen = set()
    for i, (name, email) in enumerate((("Ann Fake", "ann.fake@example.com"), ("Bo Fake", "ann.fake@example.com"), ("Bo Fake", "new@example.com"))):
        c = as_role(app.test_client(), "uploader")
        resp = single(c, pdf("Resume", extra=f"Version {i}"), name, email)
        done = text_of(c.get("/upload/done")).replace(name, "NAME").replace(email, "EMAIL")
        c = as_role(app.test_client(), "uploader")
        bulk = text_of(post(c, entry(name, pdf("Resume", extra=f"Bulk {i}"), "a.pdf", email)))
        seen.add((resp.status_code, resp.headers["Location"], done, bulk.replace(name, "NAME").replace(email, "EMAIL")))
    assert len(seen) == 1


def test_only_admins_are_pointed_to_the_correction_workflow(client, store):
    same = pdf("Ann Fake")
    as_role(client, "admin")
    post(client, entry("Ann Fake", same))
    assert "use the single upload" in post(client, entry("Ann Fake", same)).get_data(as_text=True)
    as_role(client, "recruiter")
    assert single(client, same).status_code == 403


# ---- one identity rule for versions and warnings (6C-3) ---------------------------------
@pytest.mark.parametrize("a,b,same", [
    ("pat@example.com", " PAT@Example.com ", True),
    ("élan@example.com", "ÉLAN@example.com", True),
    ("strasse@example.com", "straße@example.com", False),          # equal under casefold()
    ("elan@example.com", "élan@example.com", False),
])
def test_lookup_versions_and_warnings_agree_on_the_same_email(uploader, store, a, b, same):   # 6C-4
    assert statuses(post(uploader, entry("Ann Fake", email=a), entry("Ann Fake", pdf("Ann Fake", extra="Kubernetes"), email=b),
                         entry("Bo Fake", email=b))) == ["stored"] * 3
    bo, new, old = uploaded(store)
    assert (old.person_id == new.person_id) == same and is_version_of(new, old) == same
    assert bool(possible_duplicates(bo, [old])) == same
    assert (store.find_person_by_email(b).id == old.person_id) == same


def test_conflicting_names_on_one_email_are_a_warning_not_a_version(client, store):
    as_role(client, "admin")
    html = post(client, entry("Ann Fake", email="shared@example.com"), entry("Bo Fake", email="shared@example.com")).get_data(as_text=True)
    assert "newer version" not in html and html.count("same email address, different name") == 2
    first, second = sorted(uploaded(store), key=lambda r: r.uploaded_at)
    for shown, other in ((first, second), (second, first)):
        page = client.get(f"/recruiter/resumes/{shown.id}").get_data(as_text=True)
        assert "same email address, different name" in page and other.id in page
        assert "newer version" not in page and "latest version" not in page
    # A genuine update of the first is still linked, although someone else shares the email.
    assert statuses(post(client, entry("ann  FAKE", pdf("Ann Fake", extra="Kubernetes"), email="Shared@example.com"))) == ["stored"]
    update = uploaded(store)[0]
    page = client.get(f"/recruiter/resumes/{first.id}").get_data(as_text=True)
    link = page[page.index("A newer version"):page.index("view the latest version")]
    assert update.id in link and second.id not in link
    assert "latest version" not in client.get(f"/recruiter/resumes/{second.id}").get_data(as_text=True)


def test_admin_correction_of_the_headline_is_a_version_only(client, store):
    same = pdf("Ann Fake")
    as_role(client, "admin")
    single(client, same)
    single(client, same, headline="Platform Engineer")
    new, old = uploaded(store)
    page = client.get(f"/recruiter/resumes/{old.id}").get_data(as_text=True)
    assert "view the latest version" in page and new.id in page and "Possible duplicate" not in page


# ---- simultaneous uploads (6C-1) ------------------------------------------------------
def run_pair(app, monkeypatch, method, first, second, held):
    """Send two batches from two clients. The first stops on entering MockStore.`method`. With `held` it is inside
    the store's lock there, so the second must wait for it; otherwise the second finishes before the first goes on."""
    store = app.extensions["resumedb_store"]
    real, entered, go_on, answers = getattr(type(store), method), threading.Event(), threading.Event(), {}

    def paused(self, *args, **kwargs):
        if threading.current_thread().name == "first" and not entered.is_set():
            entered.set()
            assert go_on.wait(10)
        return real(self, *args, **kwargs)
    monkeypatch.setattr(type(store), method, paused)
    clients = {n: as_role(app.test_client(), "uploader") for n in ("first", "second")}

    def send(item):
        name = threading.current_thread().name
        answers[name] = statuses(post(clients[name], item))
    a = threading.Thread(target=send, args=(first,), name="first")
    b = threading.Thread(target=send, args=(second,), name="second")
    a.start()
    assert entered.wait(10)
    b.start()
    b.join(0.3 if held else 10)
    waiting = b.is_alive()
    go_on.set()
    a.join(10)
    b.join(10)
    assert waiting == held and not a.is_alive() and not b.is_alive()
    return answers["first"], answers["second"]


def check_intact(store, count):
    """Every upload has its person, its own bytes and hash, and there is nothing left over."""
    resumes = uploaded(store)
    assert len(resumes) == count
    for r in resumes:
        assert store.get_person(r.person_id).email.lower() == r.email.lower()
        assert store.file_hash(r.id) == hashlib.sha256(store.get_resume_file(r.id).data).hexdigest()
    db = json.load(open(store.db_path))
    ids = {r["id"] for r in db["resumes"]}
    assert set(db["file_hashes"]) == ids == set(os.listdir(store.files_dir))
    emails = [p["email"].lower() for p in db["people"]]
    assert len(emails) == len(set(emails))
    return resumes


@pytest.mark.parametrize("email", ["shared@example.com", "other@example.com"])
def test_losing_a_duplicate_race_does_not_touch_the_winner(app, store, monkeypatch, email):
    same = pdf("Ann Fake")
    answers = run_pair(app, monkeypatch, "add_upload", entry("Ann Fake", same, email=email),
                       entry("Ann Fake", same, email="shared@example.com"), held=False)
    assert answers == (["duplicate"], ["stored"])
    [kept] = check_intact(store, 1)
    assert kept.email == "shared@example.com" and store.get_resume_file(kept.id).data == same
    assert email == kept.email or store.find_person_by_email(email) is None


def test_identical_bytes_while_the_first_is_being_saved(app, store, monkeypatch):
    same = pdf("Ann Fake")
    answers = run_pair(app, monkeypatch, "_write_file", entry("Ann Fake", same), entry("Ann Fake", same), held=True)
    assert answers == (["stored"], ["duplicate"])
    check_intact(store, 1)


@pytest.mark.parametrize("method,held", [("add_upload", False), ("_write_file", True)])
def test_simultaneous_changed_files_of_one_person_are_two_versions(app, client, store, monkeypatch, method, held):
    answers = run_pair(app, monkeypatch, method, entry("Ann Fake", pdf("Ann Fake", extra="One")),
                       entry("Ann Fake", pdf("Ann Fake", extra="Two")), held)
    assert answers == (["stored"], ["stored"])
    new, old = check_intact(store, 2)
    assert new.person_id == old.person_id and new.uploaded_at > old.uploaded_at
    as_role(client, "recruiter")
    page = client.get(f"/recruiter/resumes/{old.id}").get_data(as_text=True)
    assert "view the latest version" in page and new.id in page and "Possible duplicate" not in page


@pytest.mark.parametrize("method,held", [("add_upload", False), ("_write_file", True)])
def test_failed_save_leaves_the_other_upload_and_its_person_alone(app, store, monkeypatch, method, held):
    real_write, same = type(store)._write, pdf("Ann Fake")

    def write(self, db):                                     # a full disk, after this upload's file was written
        if any(r["filename"] == "fails.pdf" for r in db["resumes"]):
            raise OSError("disk full")
        real_write(self, db)
    monkeypatch.setattr(type(store), "_write", write)
    answers = run_pair(app, monkeypatch, method, entry("Ann Fake", filename="fails.pdf"), entry("Ann Fake", same), held)
    assert answers == (["error"], ["stored"])
    [kept] = check_intact(store, 1)
    assert store.get_resume_file(kept.id).data == same


@pytest.mark.parametrize("known", [False, True])
def test_file_or_record_failure_changes_nothing(uploader, store, monkeypatch, known):
    if known:
        post(uploader, entry("Ann Fake"))
    before, folders = open(store.db_path, "rb").read(), set(os.listdir(store.files_dir))
    real = type(store)._write_file
    broken = {"_write_file": lambda self, *a: (real(self, *a), 1 / 0), "_write": lambda self, db: 1 / 0}
    for method, replacement in broken.items():
        with monkeypatch.context() as m:
            m.setattr(type(store), method, replacement)
            assert statuses(post(uploader, entry("Ann Fake", pdf("Ann Fake", extra="Changed")))) == ["error"]
            assert single(uploader, pdf("Ann Fake", extra="Changed")).status_code == 503
        assert open(store.db_path, "rb").read() == before and set(os.listdir(store.files_dir)) == folders


def test_simultaneous_identical_single_uploads_are_stored_once(app, store, monkeypatch):
    same = pdf("Ann Fake")
    real = type(store).resumes_with_file
    calls = []
    # Both requests look before either has stored: the answer has to come from the store's own check.
    monkeypatch.setattr(type(store), "resumes_with_file", lambda self, sha: calls.append(1) or ([] if len(calls) in (1, 3) else real(self, sha)))
    codes = [single(as_role(app.test_client(), "uploader"), same).status_code for _ in range(2)]
    assert codes == [302, 409]
    check_intact(store, 1)
