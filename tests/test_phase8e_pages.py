"""Phase 8E: error pages, names for screen readers, and people removed by two admins at once. Synthetic data only.
The PDF viewer's redrawing is checked in scripts/browser_smoke.py."""
import html
import re

import pytest

from app import create_app
from app.data.models import Role
from tests.conftest import as_role


def text(resp):
    return html.unescape(resp.get_data(as_text=True))


def test_an_address_that_only_takes_forms_answers_with_a_page_and_a_way_back(client):
    """After a refused note or tag the address bar holds such an address; opening it again gave a bare English error."""
    as_role(client, "recruiter")
    r = client.get("/recruiter/resumes/nope/notes")
    assert r.status_code == 405 and "This page can't be opened directly" in text(r) and 'href="/"' in text(r)


def test_a_text_over_the_form_limit_is_not_called_a_file(client):
    as_role(client, "recruiter")
    r = client.post("/recruiter/match/", data={"job_text": "x" * 2_200_000}, content_type="multipart/form-data")
    assert r.status_code == 413 and "That text is too long" in text(r) and "file" not in re.search(r"<main.*</main>", text(r), re.S)[0]
    r = client.post("/recruiter/match/", data={"job_text": "x" * 11_000_000}, content_type="multipart/form-data")
    assert r.status_code == 413 and "That file is too large" in text(r)


def test_the_role_page_mentions_the_switcher_only_where_there_is_one(app, client, tmp_path):
    as_role(client, "uploader")
    assert '"Viewing as" switcher' in text(client.get("/recruiter/"))
    real = create_app({"TESTING": True, "SECRET_KEY": "s" * 40, "RESUMEDB_DATA_DIR": str(tmp_path / "i"), "RESUMEDB_SEED": False,
                       "RESUMEDB_IDENTITY": lambda request: {"subject": "u", "role": "uploader"}}).test_client()
    r = real.get("/recruiter/")
    assert r.status_code == 403 and "Viewing as" not in text(r) and "Your account doesn't have access" in text(r)


@pytest.mark.parametrize("action, method", [("role", "set_role"), ("delete", "remove_person")])
def test_a_person_removed_by_another_admin_meanwhile_is_a_404(client, store, monkeypatch, action, method):
    person, real, remove = store.add_person("Pat Fakename", "pat@mail.example", Role.UPLOADER), getattr(type(store), method), type(store).remove_person

    def late(self, *args):
        remove(self, person.id)                                        # the other admin is a moment earlier
        return real(self, *args)
    monkeypatch.setattr(type(store), method, late)
    r = as_role(client, "admin").post(f"/recruiter/admin/people/{person.id}/{action}", data={"role": "recruiter"})
    assert r.status_code == 404


def test_controls_that_look_alike_have_names_of_their_own(client, store):
    as_role(client, "admin")
    page = text(client.get("/recruiter/admin/"))
    people = store.list_people()
    for p in people:
        assert f'Save<span class="visually-hidden"> the role of {p.name}</span>' in page
    assert page.count('<th scope="col">') == 6
    ids = [r.id for r in store.list_resumes()[:2]]
    page = text(client.get("/recruiter/compare", query_string={"compare": ids}))
    for r in store.get_resumes(ids):                                   # what is seen is part of what is read out
        assert f'>View resume<span class="visually-hidden"> of {r.candidate_name}</span></a>' in page


def test_the_rank_is_read_out_with_its_number(client):
    """aria-label="Rank" on the number replaced it, or was ignored."""
    page = text(as_role(client, "recruiter").post("/recruiter/match/", data={"job_text": "Must have: Python"}))
    assert '<span class="visually-hidden">Rank </span>1</span>' in page and 'aria-label="Rank"' not in page


def test_tests_never_open_the_folder_of_the_running_app(tmp_path):
    assert create_app({"TESTING": True}).config["RESUMEDB_DATA_DIR"].startswith(str(tmp_path))
