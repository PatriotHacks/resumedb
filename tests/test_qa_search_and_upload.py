"""Search without accents, the same file uploaded again, and what several records of one person show (QA-05, 09, 11 to 13, 16, 17).
Synthetic people only."""
import html
import io
import re

import pytest

from app import create_app
from app.data.models import Resume, Role, ResumeFilters
from tests.fixtures_util import make_docx, make_pdf


@pytest.fixture
def app(tmp_path):
    """An app without the sample people."""
    return create_app({"TESTING": True, "SECRET_KEY": "test", "RESUMEDB_BACKEND": "mock", "RESUMEDB_SEED": False,
                       "RESUMEDB_DATA_DIR": str(tmp_path / "data")})


@pytest.fixture
def store(app):
    return app.extensions["resumedb_store"]


def client(app, role):
    c = app.test_client()
    c.post("/preview-role", data={"role": role})
    return c


def page(c, url, status=200):
    response = c.get(url)
    assert response.status_code == status
    return html.unescape(response.get_data(as_text=True))


def words(text):
    return " ".join(re.sub(r"<[^>]+>", " ", text).split())


# ---- Search ------------------------------------------------------------------------------------------------------

GARCIA, FRANCOIS = "Elena Garc\u00eda-Synth", "Franc\u0327ois Lef\u00e8vresynth"            # the second with an accent of its own


@pytest.mark.parametrize("query, name", [
    ("Garcia", GARCIA), ("garc\u00eda", GARCIA), ("GARCI\u0301A", GARCIA), ("Francois", FRANCOIS), ("fran\u00e7ois lefevresynth", FRANCOIS), ("Zurich", FRANCOIS), ("resume", GARCIA)])
def test_accents_make_no_difference_in_a_search(app, store, query, name):
    store.add_resume(Resume(GARCIA, "Data scientist\nR\u00e9sum\u00e9 of work", location="San Jos\u00e9, CA"))
    store.add_resume(Resume(FRANCOIS, "Consultant in Z\u00fcrich, port projects"))
    assert [r.candidate_name for r in store.search_resumes(query)] == [name]
    recruiter = client(app, "recruiter")
    text = page(recruiter, f"/recruiter/?q={query}")
    assert "1 resume matching" in words(text) and "Only in the contact details" not in text
    person = store.search_resumes(query)[0]
    if query in ("Zurich", "resume"):
        assert "<mark>" in text and "<mark>" in page(recruiter, f"/recruiter/resumes/{person.id}?q={query}")


def test_a_word_does_not_end_at_an_accent(store):
    store.add_resume(Resume(GARCIA, "x"))
    assert store.search_resumes("garc") == []


def test_accents_make_no_difference_in_filters_order_jobs_and_people(app, store):
    store.add_resume(Resume("Zoe Synth", "x"))
    store.add_resume(Resume("\u00c9lodie Synth", "x", location="San Jos\u00e9, CA", headline="Ing\u00e9nieur"))
    assert [r.candidate_name for r in store.search_resumes("", sort="name")] == ["\u00c9lodie Synth", "Zoe Synth"]
    assert store.count_resumes(filters=ResumeFilters(location="san jose", title="INGENIEUR")) == 1
    store.add_person("Ren\u00e9e Synth", "renee@example.com", Role.RECRUITER)
    assert "Ren\u00e9e Synth" in page(client(app, "admin"), "/recruiter/admin/?q=renee+s")


def test_marked_text_is_still_escaped(app, store):
    r = store.add_resume(Resume("Ada Synth", "<b>caf\u00e9</b> <script>caf\u00e9</script>"))
    text = client(app, "recruiter").get(f"/recruiter/resumes/{r.id}?q=cafe").get_data(as_text=True)
    assert "&lt;b&gt;<mark>caf\u00e9</mark>&lt;/b&gt; &lt;script&gt;<mark>caf\u00e9</mark>" in text


# ---- The same file again -------------------------------------------------------------------------------------------

def upload(c, headline="", name="Ada Synthwell", data=make_pdf("Ada Synthwell\nStaff Nurse\nLeeds")):
    return c.post("/upload/", data={"name": name, "email": "ada@example.com", "headline": headline, "resume": (io.BytesIO(data), "cv.pdf")},
                  content_type="multipart/form-data")


def test_a_headline_left_blank_is_no_other_detail(app, store):
    admin = client(app, "admin")
    assert upload(admin, "Ward nurse").status_code == 302
    again = upload(admin)
    assert again.status_code == 409 and "already stored with the same details" in again.get_data(as_text=True)
    assert len(store.list_resumes()) == 1
    # A name or headline that was typed differently still corrects the record.
    assert upload(admin, "Senior ward nurse").status_code == 302 and upload(admin, name="Ada Synthwel").status_code == 302
    assert len(store.list_resumes()) == 3


def test_a_blank_headline_first_and_the_same_file_again(app, store):
    admin = client(app, "admin")
    assert [upload(admin).status_code, upload(admin).status_code, upload(admin, "Staff Nurse").status_code] == [302, 409, 409]
    assert len(store.list_resumes()) == 1
