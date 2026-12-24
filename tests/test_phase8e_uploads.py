"""Phase 8E: simultaneous, waiting and refused uploads. Synthetic data only."""
import html
import io
import json
import re
import sys
import threading
import time

import pytest

from app.data import DuplicateFile
from app.data.models import Resume, StoredFile
from app.services import document_reader
from app.services.document_reader import ReaderBusy, read_document
from app.services.parsing import ParseLimits, UnsupportedFile
from app.views import uploader
from tests.conftest import as_role
from tests.fixtures_util import make_docx

FORM = {"name": "Pat Fakename", "email": "pat@mail.example", "headline": "Engineer"}


def single(client, content, **form):
    return client.post("/upload/", data={**FORM, **form, "resume": (content, "cv.docx")})


def docx(text="Python"):
    return io.BytesIO(make_docx(text))


def batch(client, *entries):
    """entries: (file name, content, name, email)"""
    return client.post("/upload/bulk", data={"resumes": [(content, filename) for filename, content, _, _ in entries],
                                             "name": [e[2] for e in entries], "email": [e[3] for e in entries]})


def rows(resp):
    return re.findall(r'<strong class="up-status">(\w+)</strong>.*?</p>\s*<p>(.*?)</p>', resp.get_data(as_text=True), re.S)


@pytest.mark.parametrize("change, expected", [({}, (409, 302)), ({"headline": "Lead"}, (302, 302)), ({"name": "Pat Other"}, (302, 302))])
def test_two_admins_storing_the_same_file_at_once(app, store, monkeypatch, change, expected):
    """The check for an exact copy came before the store's lock, so both were stored. Corrected details may still be."""
    real, entered, go_on, codes = type(store).add_upload, threading.Event(), threading.Event(), {}
    before = len(store.list_resumes())
    content = make_docx("Python")

    def paused(self, *args, **kwargs):
        if threading.current_thread().name == "first":
            entered.set()
            assert go_on.wait(10)
        return real(self, *args, **kwargs)
    monkeypatch.setattr(type(store), "add_upload", paused)

    def send(form):
            codes[threading.current_thread().name] = single(as_role(app.test_client(), "admin"), io.BytesIO(content), **form).status_code
    first, second = threading.Thread(target=send, args=(change,), name="first"), threading.Thread(target=send, args=({},), name="second")
    first.start()
    assert entered.wait(10)
    second.start()
    second.join(10)
    go_on.set()
    first.join(10)
    assert (codes["first"], codes["second"]) == expected
    assert len(store.list_resumes()) - before == expected.count(302)


def test_the_store_itself_refuses_an_exact_copy(store):
    file = StoredFile("a.docx", "application/octet-stream", b"synthetic")
    store.add_upload(Resume("Pat Fakename", "text", email="pat@mail.example"), file)
    with pytest.raises(DuplicateFile):
        store.add_upload(Resume("pat  fakename", "text", email="PAT@mail.example"), file)
    store.add_upload(Resume("Pat Fakename", "text", email="pat@mail.example", headline="Lead"), file)


@pytest.fixture
def crowded(monkeypatch):
    """No place left in the queue for a reader."""
    monkeypatch.setattr(document_reader, "_admitted", threading.BoundedSemaphore(1))
    assert document_reader._admitted.acquire(blocking=False)
    yield
    document_reader._admitted.release()


def test_only_so_many_uploads_wait_for_a_reader(crowded):
    start = time.monotonic()
    with pytest.raises(ReaderBusy):
        read_document("a.txt", b"Python", ParseLimits())
    assert time.monotonic() - start < 1                                         # at once, not after 20 seconds


def test_an_upload_at_a_busy_moment_says_so_and_stores_nothing(app, client, store, crowded):
    before = store.list_resumes()
    as_role(client, "uploader")
    resp = single(client, docx())
    assert resp.status_code == 503 and "Please try again in a minute." in resp.get_data(as_text=True) and "Pat Fakename" in resp.get_data(as_text=True)
    [(status, message)] = rows(batch(client, ("a.docx", docx(), "Pat Fakename", "pat@mail.example")))
    assert status == "Error" and "Please try again in a minute." in message
    assert store.list_resumes() == before


def test_places_in_the_queue_are_given_back(monkeypatch):
    monkeypatch.setattr(document_reader, "_admitted", threading.BoundedSemaphore(1))
    for _ in range(3):
        assert read_document("a.txt", b"Python", ParseLimits())[0] == "Python"
        with pytest.raises(UnsupportedFile):
            read_document("a.pdf", b"Python", ParseLimits())


def test_a_batch_has_one_time_limit_that_the_last_file_can_not_exceed(app, client, store, monkeypatch):
    """A file started just before the limit had 20 more seconds to wait for a reader and 25 to be read."""
    app.config["BATCH_MAX_SECONDS"] = 1
    given = []

    def slow(filename, data, limits, **kwargs):
        given.append(limits.max_seconds)
        if len(given) == 1:
            return read_document(filename, data, ParseLimits(), **kwargs)
        time.sleep(limits.max_seconds + 0.05)
        raise UnsupportedFile("This file took too long to read, so it was rejected.")
    monkeypatch.setattr(uploader, "read_document", slow)
    start = time.monotonic()
    got = rows(batch(as_role(client, "uploader"), *((f"{i}.docx", docx(f"Python {i}"), f"Pat Fakename{i}", f"p{i}@mail.example") for i in range(4))))
    assert time.monotonic() - start < 2.5
    assert [status for status, _ in got] == ["Stored", "Error", "Error", "Error"] and all("this batch took too long" in m for _, m in got[1:])
    assert len(given) == 2 and given[1] < given[0] <= 1


def test_a_file_that_is_too_slow_by_itself_is_still_rejected(app, client, monkeypatch):
    def slow(*args, **kwargs):
        raise UnsupportedFile("This file took too long to read, so it was rejected.")
    monkeypatch.setattr(uploader, "read_document", slow)
    assert rows(batch(as_role(client, "uploader"), ("a.docx", docx(), "Pat Fakename", "pat@mail.example")))[0][0] == "Rejected"


def test_what_was_typed_for_a_refused_batch_comes_back(client, monkeypatch):
    monkeypatch.setattr(uploader, "MAX_BATCH_FILES", 1)
    as_role(client, "uploader")
    resp = batch(client, ("a & b's.docx", docx(), "Pat <Fakename>", "pat@mail.example"), ("b.docx", docx(), "", ""))
    typed = re.search(r'data-typed="([^"]*)"', resp.get_data(as_text=True)).group(1)
    assert resp.status_code == 400 and json.loads(html.unescape(typed)) == [["a & b's.docx", "Pat <Fakename>", "pat@mail.example"], ["b.docx", "", ""]]
    assert 'data-typed="[]"' in client.get("/upload/bulk").get_data(as_text=True)


def test_names_are_never_matched_to_files_by_guessing(client):
    resp = as_role(client, "uploader").post("/upload/bulk", data={"resumes": [(docx(), "a.docx"), (docx(), "b.docx")], "name": ["Pat Fakename"], "email": ["p@mail.example"]})
    assert resp.status_code == 400 and 'data-typed="[]"' in resp.get_data(as_text=True)


def test_a_server_that_embeds_python_can_read_documents(monkeypatch):
    """Such a server (uWSGI) is `sys.executable` itself; starting that as a reader failed for every upload."""
    monkeypatch.delenv("RESUMEDB_PYTHON", raising=False)
    monkeypatch.setattr(sys, "executable", "/usr/sbin/uwsgi-synthetic")
    assert read_document("a.txt", b"Python", ParseLimits())[0] == "Python"
