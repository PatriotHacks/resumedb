"""Nothing kept in the browser's session for one account reaches the next one (synthetic people only)."""
import html
import io
import json
import re

import pytest
from flask.sessions import SecureCookieSessionInterface

from app import auth, create_app
from app.data import get_store
from app.data.models import Resume, Role
from tests.conftest import as_role
from tests.fixtures_util import make_pdf

NAME, EMAIL = "Casey Synth", "casey.synth@example.com"
ADMIN, MATCH = "/recruiter/admin/", "/recruiter/match/"
A, B = ("user-a", "uploader"), ("user-b", "uploader")
# Who asks next in the same browser: someone else, someone else after a sign-out, the same person in another role.
CHANGES = {"switch": [("user-b", None)], "sign-out": [None, ("user-b", None)], "role": [("user-a", "admin")]}


class Browser:
    """One browser in front of a gateway; `who` is the account the gateway reports, or None when signed out."""

    def __init__(self, tmp_path, **config):
        self.who = None
        self.app = create_app({"SECRET_KEY": "test", "RESUMEDB_DATA_DIR": str(tmp_path / "data"), "CSRF_ENABLED": True,
                               "RESUMEDB_IDENTITY": lambda request: self.who and dict(zip(("subject", "role"), self.who)),
                               **config})
        self.c = self.app.test_client()
        with self.app.app_context():
            self.store = get_store()

    def page(self, path, status=200):
        r = self.c.get(path)
        assert r.status_code == status, r.status_code
        return html.unescape(r.get_data(as_text=True))

    def post(self, path, form_page, client=None, **data):
        client = client or self.c
        token = re.search(r'name="csrf_token" value="([^"]+)"', client.get(form_page).get_data(as_text=True))[1]
        return client.post(path, data={**data, "csrf_token": token}, content_type="multipart/form-data")

    def upload(self):
        pdf = make_pdf(f"{NAME}\nPython developer")
        r = self.post("/upload/", "/upload/", name=NAME, email=EMAIL, headline="", resume=(io.BytesIO(pdf), "casey.pdf"))
        assert r.headers["Location"] == "/upload/done"

    def session(self):
        with self.c.session_transaction() as s:
            return dict(s)

    def cookie(self):
        return self.c.get_cookie("session").value


@pytest.fixture
def browser(tmp_path):
    return Browser(tmp_path)


def shown_token(browser):
    r = browser.post(MATCH, MATCH, job_text="Python required")
    return html.unescape(re.search(r'name="result" value="([^"]+)"', r.get_data(as_text=True))[1])


def saved(browser):
    return browser.store.saved_match_page("", 1, 9)[0]


# ---- the four places where one account's data reached the next ------------------------------------------------

@pytest.mark.parametrize("change", CHANGES)
def test_an_upload_receipt_is_only_for_its_uploader(browser, change):
    browser.who = A
    browser.upload()
    for _ in range(2):                                                    # a reload still works
        page = browser.page("/upload/done")
        assert NAME in page and EMAIL in page and "casey.pdf" in page
    for who in CHANGES[change]:
        browser.who = who and (who[0], who[1] or "uploader")
        page = browser.page("/upload/done", 302 if who else 401)
        assert NAME not in page and EMAIL not in page
    assert "uploader_last_resume_id" not in browser.session()
    browser.who = A                                                       # and it doesn't come back
    browser.page("/upload/done", 302)


def test_the_receipt_checks_its_owner_by_itself(browser, monkeypatch):
    browser.who = A
    browser.upload()
    monkeypatch.setattr(auth, "bind_session", lambda: None, raising=False)
    assert NAME in browser.page("/upload/done")
    browser.who = B
    browser.page("/upload/done", 302)


def test_a_rejected_person_is_not_kept_for_the_next_admin(browser):
    browser.who = ("user-a", "admin")
    r = browser.post(ADMIN + "people?role=recruiter&q=zz", ADMIN, name=NAME, email="casey.synth", role="recruiter")
    page = html.unescape(r.get_data(as_text=True))
    assert r.status_code == 400 and "Email doesn't look valid" in page
    assert f'value="{NAME}"' in page and 'value="casey.synth"' in page    # still there to correct
    assert '<option value="recruiter" selected>' in page and 'value="zz"' in page     # and so are the filters
    assert "Casey" not in json.dumps(browser.session()) and "casey" not in json.dumps(browser.session())
    assert NAME not in browser.page(ADMIN)
    browser.who = ("user-b", "admin")
    page = browser.page(ADMIN)
    assert NAME not in page and "casey.synth" not in page and "doesn't look valid" not in page


@pytest.mark.parametrize("path, status", [("/recruiter/", 200), ("/no-such-page", 404)])
@pytest.mark.parametrize("change", CHANGES)
def test_queued_messages_are_only_for_whoever_caused_them(browser, change, path, status):
    message = "Deleted the resume"
    for who in CHANGES[change]:
        browser.who = ("user-a", "recruiter")
        rid = browser.store.list_resumes()[0].id
        assert browser.post(f"/recruiter/resumes/{rid}/delete", f"/recruiter/resumes/{rid}").status_code == 302
        assert message in json.dumps(browser.session())                   # waiting for the next page
        browser.who = who and (who[0], who[1] or "recruiter")
        assert message not in browser.page(path, 401 if who is None and status == 200 else status)
        assert "_flashes" not in browser.session()


@pytest.mark.parametrize("who", [("user-b", "recruiter"), ("user-a", "admin")])
def test_a_result_can_only_be_saved_by_whoever_ran_the_match(browser, who):
    browser.who = ("user-a", "recruiter")
    token = shown_token(browser)
    browser.who = who
    other_browser = browser.app.test_client()
    for client in (browser.c, other_browser):
        r = browser.post(MATCH + "history", MATCH, client=client, result=token)
        assert r.headers["Location"] == MATCH
        assert "can't be saved any more" in html.unescape(client.get(MATCH).get_data(as_text=True))
    assert saved(browser) == []
    browser.who = ("user-a", "recruiter")
    assert "/history/" in browser.post(MATCH + "history", MATCH, result=token).headers["Location"]
    assert [m.saved_by for m in saved(browser)] == ["user-a"]


# ---- old cookies, sign-out and role changes --------------------------------------------------------------------

def test_an_old_cookie_shows_nothing_to_someone_else(browser):
    browser.who = A
    browser.upload()                                                      # receipt and message both waiting
    old = browser.cookie()
    for who in (B, None, ("user-a", "admin"), ("user-b", "admin")):
        for path in ("/upload/done", "/upload/", "/"):
            browser.c.set_cookie("session", old)                          # as a late reply would put it back
            browser.who = who
            page = html.unescape(browser.c.get(path, follow_redirects=True).get_data(as_text=True))
            assert NAME not in page and EMAIL not in page and "Your resume was uploaded" not in page
            assert "uploader_last_resume_id" not in browser.session()
    browser.c.set_cookie("session", old)
    browser.who = A
    assert NAME in browser.page("/upload/done")


def test_an_old_cookies_form_token_is_refused_for_someone_else(browser):
    browser.who = ("user-a", "recruiter")
    browser.page(MATCH)
    old, token = browser.cookie(), browser.session()["_csrf"]
    browser.who = ("user-b", "recruiter")
    browser.c.set_cookie("session", old)
    assert browser.c.post(MATCH, data={"job_text": "Python required", "csrf_token": token}).status_code == 400


def test_a_session_from_before_the_update_is_emptied(browser):
    rid = browser.store.add_resume(Resume(NAME, "synthetic", email=EMAIL)).id
    signer = SecureCookieSessionInterface().get_signing_serializer(browser.app)
    browser.c.set_cookie("session", signer.dumps({
        "uploader_last_resume_id": rid, "_flashes": [("success", f"Deleted {NAME}.")],
        "admin_add_person_form": {"name": NAME, "email": EMAIL, "role": "uploader"}}))
    browser.who = ("user-b", "admin")
    assert NAME not in html.unescape(browser.c.get("/upload/done", follow_redirects=True).get_data(as_text=True))
    assert set(browser.session()) == {"_ctx", "_csrf", "_csrf_ctx"}


def test_preview_roles_do_not_share_what_is_kept(tmp_path):
    b = Browser(tmp_path, RESUMEDB_IDENTITY=None, CSRF_ENABLED=False)
    as_role(b.c, "uploader").post("/upload/", data={"name": NAME, "email": EMAIL, "headline": "",
                                                    "resume": (io.BytesIO(make_pdf(f"{NAME}\nPython")), "casey.pdf")})
    as_role(b.c, "uploader")                                              # the same role again: nothing is lost
    assert NAME in b.page("/upload/done")
    as_role(b.c, "recruiter")
    assert "uploader_last_resume_id" not in b.session()
    as_role(b.c, "uploader")
    b.page("/upload/done", 302)
    assert b.session()["preview_role"] == "uploader"


# ---- what must keep working ------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", ["/static/app.js", "/favicon.ico"])
def test_a_file_fetched_without_an_identity_does_not_end_the_session(browser, path):
    browser.who = A
    browser.upload()
    browser.who = None
    assert browser.c.get(path).status_code == 200
    browser.who = A
    page = browser.page("/upload/done")
    assert NAME in page and "Your resume was uploaded" in page


MISSING = ["/static/no-such-file.css", "/static/vendor/pdfjs-4.10.38/no-such-file.js"]


@pytest.mark.parametrize("path", MISSING)
@pytest.mark.parametrize("who", [A, B, None])
def test_a_missing_static_file_neither_shows_nor_changes_the_session(browser, path, who):
    browser.who = A
    browser.upload()                                                      # a message and a receipt are waiting
    before = browser.cookie()
    browser.who = who
    r = browser.c.get(path, headers={"Referer": f"http://localhost/recruiter/?q={NAME}"})
    assert (r.status_code, r.get_data(as_text=True)) == (404, "Page not found\n")
    assert r.headers["Cache-Control"] == "private, no-store"
    assert "Set-Cookie" not in r.headers and "Vary" not in r.headers and browser.cookie() == before
    browser.who = A
    page = browser.page("/upload/done")
    assert NAME in page and "Your resume was uploaded" in page


@pytest.mark.parametrize("path", ["/static/vendor/pdfjs-4.10.38/pdf.min.mjs", "/favicon.ico"])
def test_a_static_file_that_fails_is_not_cached_and_leaves_the_session(browser, monkeypatch, path):
    def broken(*args, **kwargs):
        raise OSError("disk")
    browser.who = A
    browser.upload()
    before = browser.cookie()
    monkeypatch.setattr("app.send_from_directory", broken)
    monkeypatch.setitem(browser.app.view_functions, "static", broken)
    browser.who = None
    r = browser.c.get(path)
    assert r.status_code == 500 and r.mimetype == "text/plain" and r.headers["Cache-Control"] == "private, no-store"
    assert browser.cookie() == before


def test_only_files_that_were_found_are_cached(browser):
    path, kept = "/static/vendor/pdfjs-4.10.38/pdf.min.mjs", "public, max-age=31536000, immutable"
    found = browser.c.get(path)
    assert (found.status_code, found.headers["Cache-Control"]) == (200, kept)
    unchanged = browser.c.get(path, headers={"If-None-Match": found.headers["ETag"]})
    assert (unchanged.status_code, unchanged.headers["Cache-Control"]) == (304, kept)
    part = browser.c.get(path, headers={"Range": "bytes=0-9"})
    assert (part.status_code, part.headers["Cache-Control"]) == (206, kept)
    bad = browser.c.get(path, headers={"Range": "bytes=999999999-"})
    assert (bad.status_code, bad.headers["Cache-Control"]) == (416, "private, no-store")
    assert "max-age=86400" in browser.c.get("/favicon.ico").headers["Cache-Control"]
    for who, url, status in ((None, "/recruiter/", 401), (A, "/recruiter/", 403), (A, "/no-such-page", 404)):
        browser.who = who
        r = browser.c.get(url)
        assert (r.status_code, r.headers["Cache-Control"]) == (status, "private, no-store")
    r = browser.c.post(path)                                              # not a file request: an ordinary page
    assert (r.status_code, r.headers["Cache-Control"]) == (400, "private, no-store")


def test_messages_after_a_redirect_name_nobody(browser):
    """They wait in the session cookie, which is signed but readable. Every action that leaves one is here."""
    browser.who = ("user-a", "admin")
    store = browser.store

    def after(path, next_page, message, **data):
        assert browser.post(path, ADMIN, **data).status_code == 302
        kept = json.dumps(browser.session()["_flashes"], ensure_ascii=False)
        assert message in kept
        assert not re.search("synth|@", kept, re.I), kept
        assert message in browser.page(next_page)                         # shown once
        assert "_flashes" not in browser.session()

    after(ADMIN + "people", ADMIN, "Person added as recruiter.", name=NAME, email=EMAIL, role="recruiter")
    person = ADMIN + "people/" + store.find_person_by_email(EMAIL).id
    after(person + "/role", ADMIN, "already recruiter", role="recruiter")
    after(person + "/role", ADMIN, "Please choose a valid role.", role="Synth")
    after(person + "/role", ADMIN, "Role changed to admin.", role="admin")
    for p in store.list_people():                                         # leave Casey as the only admin
        if p.role == Role.ADMIN and p.email != EMAIL:
            store.remove_person(p.id)
    after(person + "/role", ADMIN, "The last admin can't be demoted.", role="uploader")
    after(person + "/delete", ADMIN, "The last admin can't be removed.")
    store.add_person("Avery Synth", "avery.synth@example.com", Role.ADMIN)
    after(person + "/delete", ADMIN, "Person removed.")

    resume = store.add_resume(Resume(NAME, "synthetic", email=EMAIL))
    after(f"/recruiter/resumes/{resume.id}/delete", "/recruiter/", "Deleted the resume.")
    shortlist = store.add_shortlist(f"For {NAME}")
    after(f"/recruiter/shortlists/{shortlist.id}/delete", "/recruiter/shortlists", "Deleted the shortlist.")
    after(MATCH + "jobs/new", MATCH + "jobs", "Job saved.", title=f"Cover for {NAME}", description="Python required")
    job = store.job_page("", 1, 9)[0][0]
    after(MATCH + f"jobs/{job.id}/delete", MATCH + "jobs", "Deleted the job.")
