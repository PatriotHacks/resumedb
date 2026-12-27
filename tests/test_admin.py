"""Tests for the Admin tab (people & roles)."""
import re

import pytest

from app.data import NotFound
from app.data.models import Resume, Role
from tests.conftest import as_role

INDEX = "/recruiter/admin/"


@pytest.fixture
def admin(client):
    return as_role(client, "admin")


def _seed_admin(store):
    return store.find_person_by_email("admin@example.com")


# ---- access control ---------------------------------------------------------

@pytest.mark.parametrize("role", ["recruiter", "uploader"])
def test_non_admins_get_403_everywhere(client, store, role):
    as_role(client, role)
    pid = _seed_admin(store).id
    assert client.get(INDEX).status_code == 403
    assert client.post("/recruiter/admin/people",
                       data={"name": "X", "email": "x@example.com", "role": "admin"}).status_code == 403
    assert client.post(f"/recruiter/admin/people/{pid}/role", data={"role": "uploader"}).status_code == 403
    assert client.post(f"/recruiter/admin/people/{pid}/delete").status_code == 403
    # Nothing changed.
    assert store.find_person_by_email("x@example.com") is None
    assert store.get_person(pid).role == Role.ADMIN


# ---- list -------------------------------------------------------------------

def test_list_shows_people_with_resume_counts(admin, store):
    p = store.add_person("Riley Example", "riley@example.com", Role.UPLOADER)
    store.add_resume(Resume(candidate_name="Riley", text="a", person_id=p.id))
    store.add_resume(Resume(candidate_name="Riley", text="b", person_id=p.id))
    html = admin.get(INDEX).get_data(as_text=True)
    assert "admin@example.com" in html
    assert "riley@example.com" in html
    assert "<td>2</td>" in html
    assert "preview" in html.lower()  # note about the preview-only switcher


def test_filters(admin, store):
    store.add_person("Riley Example", "riley@example.com", Role.UPLOADER)
    html = admin.get(INDEX + "?role=uploader").get_data(as_text=True)
    assert "riley@example.com" in html and "admin@example.com" not in html
    html = admin.get(INDEX + "?q=RILEY").get_data(as_text=True)
    assert "riley@example.com" in html and "admin@example.com" not in html


# ---- add --------------------------------------------------------------------

def test_add_person(admin, store):
    resp = admin.post("/recruiter/admin/people",
                      data={"name": "Sam Example", "email": "sam@example.com", "role": "recruiter"})
    assert resp.status_code == 302 and resp.headers["Location"].endswith(INDEX)
    assert store.find_person_by_email("sam@example.com").role == Role.RECRUITER
    html = admin.get(INDEX).get_data(as_text=True)
    assert "Person added as recruiter." in html


def test_add_duplicate_email_keeps_values(admin, store):
    before = len(store.list_people())
    resp = admin.post("/recruiter/admin/people",
                      data={"name": "Dupe Person", "email": "ADMIN@example.com", "role": "uploader"},
                      follow_redirects=True)
    html = resp.get_data(as_text=True)
    assert "already exists" in html
    assert 'value="Dupe Person"' in html and 'value="ADMIN@example.com"' in html
    assert len(store.list_people()) == before


@pytest.mark.parametrize("data, message", [
    ({"name": "", "email": "a@example.com", "role": "uploader"}, "Name is required."),
    ({"name": "A", "email": "", "role": "uploader"}, "Email is required."),
    ({"name": "A", "email": "not-an-email", "role": "uploader"}, "valid"),
    ({"name": "A", "email": "a@example.com", "role": "superuser"}, "valid role"),
])
def test_add_invalid_input(admin, store, data, message):
    before = len(store.list_people())
    resp = admin.post("/recruiter/admin/people", data=data, follow_redirects=True)
    html = resp.get_data(as_text=True)
    assert message in html and "flash-error" in html
    assert len(store.list_people()) == before


# ---- change role ------------------------------------------------------------

def test_change_role(admin, store):
    p = store.add_person("Sam Example", "sam@example.com", Role.UPLOADER)
    resp = admin.post(f"/recruiter/admin/people/{p.id}/role", data={"role": "admin"})
    assert resp.status_code == 302
    assert store.get_person(p.id).role == Role.ADMIN
    # With two admins, the original one can now be demoted.
    seed = _seed_admin(store)
    admin.post(f"/recruiter/admin/people/{seed.id}/role", data={"role": "recruiter"})
    assert store.get_person(seed.id).role == Role.RECRUITER


def test_cannot_demote_last_admin(admin, store):
    seed = _seed_admin(store)
    resp = admin.post(f"/recruiter/admin/people/{seed.id}/role",
                      data={"role": "recruiter"}, follow_redirects=True)
    assert "last admin" in resp.get_data(as_text=True)
    assert store.get_person(seed.id).role == Role.ADMIN


# ---- remove -----------------------------------------------------------------

def test_remove_person_keeps_resumes(admin, store):
    p = store.add_person("Riley Example", "riley@example.com", Role.UPLOADER)
    r = store.add_resume(Resume(candidate_name="Riley", text="python", person_id=p.id))
    resp = admin.post(f"/recruiter/admin/people/{p.id}/delete", follow_redirects=True)
    assert "still in the library" in resp.get_data(as_text=True)
    with pytest.raises(NotFound):
        store.get_person(p.id)
    assert store.get_resume(r.id).person_id is None


def test_cannot_remove_last_admin(admin, store):
    seed = _seed_admin(store)
    resp = admin.post(f"/recruiter/admin/people/{seed.id}/delete", follow_redirects=True)
    assert "last admin" in resp.get_data(as_text=True)
    assert store.get_person(seed.id).role == Role.ADMIN


def test_can_remove_admin_when_another_exists(admin, store):
    other = store.add_person("Second Admin", "admin2@example.com", Role.ADMIN)
    admin.post(f"/recruiter/admin/people/{other.id}/delete")
    with pytest.raises(NotFound):
        store.get_person(other.id)


# ---- unknown ids ------------------------------------------------------------

def test_unknown_person_is_404(admin):
    assert admin.post("/recruiter/admin/people/nope/role", data={"role": "admin"}).status_code == 404
    assert admin.post("/recruiter/admin/people/nope/delete").status_code == 404


def test_the_form_for_a_new_person_opens_by_itself_only_after_a_refusal(admin):
    def is_open(resp):
        return re.search(r'<details class="disclosure"([^>]*)>', resp.get_data(as_text=True))[1].strip() == "open"
    assert not is_open(admin.get(INDEX)) and not is_open(admin.get(INDEX + "?q=zzz"))
    assert is_open(admin.post("/recruiter/admin/people", data={"name": "", "email": "", "role": "uploader"}))
