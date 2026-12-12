import pytest

from app.data import NotFound
from app.data.models import Resume, Role, StoredFile
from tests.conftest import as_role


def test_seeded_with_fake_samples(store):
    resumes = store.list_resumes()
    assert len(resumes) == 10
    assert all(r.email.endswith("@example.com") for r in resumes)


def test_people_crud(store):
    p = store.add_person("Pat Example", "pat@example.com", Role.RECRUITER)
    assert store.find_person_by_email("PAT@example.com").id == p.id
    assert store.set_role(p.id, Role.ADMIN).role == Role.ADMIN
    with pytest.raises(ValueError):
        store.add_person("Dup", "pat@example.com")
    store.remove_person(p.id)
    with pytest.raises(NotFound):
        store.get_person(p.id)


def test_resume_with_file_roundtrip(store):
    r = store.add_resume(Resume(candidate_name="Lee", text="Go developer"),
                         StoredFile("lee.pdf", "application/pdf", b"%PDF-1.4"))
    assert store.get_resume_file(r.id).data == b"%PDF-1.4"
    assert store.search_resumes("go developer")[0].id == r.id
    store.delete_resume(r.id)
    assert store.get_resume_file(r.id) is None


def test_search_requires_all_words(store):
    names = {r.candidate_name for r in store.search_resumes("kubernetes terraform")}
    assert names == {"Morgan Okonkwo"}


def test_role_switcher_and_access(client):
    as_role(client, "uploader")
    assert client.get("/").headers["Location"].endswith("/upload/")
    assert client.get("/recruiter/").status_code == 403
    as_role(client, "recruiter")
    assert client.get("/recruiter/").status_code == 200
    assert client.get("/recruiter/admin/").status_code == 403
    as_role(client, "admin")
    page = client.get("/recruiter/").get_data(as_text=True)
    assert "Admin" in page and "Job match" in page
    assert client.get("/recruiter/admin/").status_code == 200


def test_bad_role_rejected(client):
    assert client.post("/preview-role", data={"role": "superuser"}).status_code == 400


def test_favicon_served(client):
    resp = client.get("/favicon.ico")
    assert resp.status_code == 200
    assert resp.mimetype == "image/svg+xml"
    assert b"<svg" in resp.data
