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
    assert client.get("/").headers["Location"].endswith("/upload/home")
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


def test_welcome_is_default_for_staff_and_highlights_home_only(client):
    import re
    for role in ("recruiter", "admin"):
        as_role(client, role)
        assert client.get("/").headers["Location"].endswith("/welcome/")
        page = client.get("/welcome/").get_data(as_text=True)
        assert "Browse library" in page and "Start a job match" in page
        assert "Menu" not in page
        current = re.findall(r'<a class="nav-item"[^>]*aria-current="page"[^>]*>\s*<svg[^>]*icon-(\w+)', page)
        assert current == ["home"]
        assert 'href="/welcome/"' in page  # logo + Home link
        lib = client.get("/recruiter/").get_data(as_text=True)
        assert re.findall(r'aria-current="page"[^>]*>\s*<svg[^>]*icon-(\w+)', lib) == ["library"]
    as_role(client, "uploader")
    assert client.get("/welcome/").status_code == 403


def test_uploader_home_has_no_staff_links_and_upload_links_back(client):
    as_role(client, "uploader")
    page = client.get("/upload/home").get_data(as_text=True)
    assert "Upload your resume" in page and 'action="/upload/"' in page and 'name="resume"' in page
    assert "Salam Consulting" in page and "Get Hired Faster" in page
    assert page.count("Upload your resume") == 1  # only the form heading; no extra button
    assert page.index("How it works") < page.index('action="/upload/"')
    assert 'class="sidebar"' not in page
    for bad in ("/recruiter", "href=\"/welcome", "Job match", "Library"):
        assert bad not in page
    assert 'href="/upload/home"' in client.get("/upload/").get_data(as_text=True)
    as_role(client, "recruiter")
    assert client.get("/upload/home").status_code == 403


def test_recruiter_home_story_order_and_skip_link(client):
    as_role(client, "recruiter")
    page = client.get("/welcome/").get_data(as_text=True)
    order = [page.index(t) for t in ("Get Hired Faster", "Every client resume", "What it does", "How it works", "Browse library", "Start a job match")]
    assert order == sorted(order)
    assert "Skip intro" in page and 'href="#story-end"' in page
    # The head script that hides the sidebar until the end: before first paint, so not deferred.
    assert '<script src="/static/story.js" data-staff></script>' in page
    assert 'classList.add("story-pending")' in client.get("/static/story.js").get_data(as_text=True)
    # Other pages never hide the sidebar.
    assert "story" not in client.get("/recruiter/").get_data(as_text=True).split("</head>")[0]
