import re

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
    for bad in ("/recruiter", "href=\"/welcome", "Job match", "Library"):
        assert bad not in page
    assert 'href="/upload/home"' in client.get("/upload/").get_data(as_text=True)
    as_role(client, "recruiter")
    assert client.get("/upload/home").status_code == 403


def test_home_pages_have_an_order_and_need_no_script(client):
    """The actions come first. Nothing on a home page, nor the navigation, waits for a script or fades
    (scripts/browser_smoke.py checks that in Chrome)."""
    homes = {"recruiter": ("/welcome/", ("Get Hired Faster", "Every client resume", "Browse library", "Start a job match", "What it does", "How it works", "<footer")),
             "admin": ("/welcome/", ("Get Hired Faster", "Browse library", "What it does", ">Administration<", "How it works", "<footer")),
             "uploader": ("/upload/home", ("Get Hired Faster", "Add your resume", "How it works", "Upload your resume", "<footer"))}
    for role, (url, parts) in homes.items():
        page = as_role(client, role).get(url).get_data(as_text=True)
        order = [page.index(t) for t in parts]
        assert order == sorted(order)
        assert page.count("<h1") == 1 and re.findall(r"<script[^>]*>", page) == ['<script src="/static/app.js" defer>']
        assert all(f'id="{target}"' in page for target in re.findall(r'href="#([^"]+)"', page))
        assert (">Administration<" in page) == (role == "admin")
    assert "opacity" not in client.get("/static/welcome.css").get_data(as_text=True)


def test_navigation_offers_each_role_its_own_pages(client):
    def links(page):
        nav = re.search(r'<nav [^>]*aria-label="Main">.*?</nav>', page, re.S)[0]
        assert nav.count('aria-current="page"') <= 1
        return re.findall(r'href="([^"]+)"', nav), (re.findall(r'href="([^"]+)"[^>]*aria-current="page"', nav) or [None])[0]

    staff = ["/welcome/", "/recruiter/", "/recruiter/shortlists", "/recruiter/match/"]
    own = {"recruiter": staff, "admin": staff + ["/upload/", "/recruiter/admin/"], "uploader": ["/upload/home", "/upload/", "/upload/bulk"]}
    for role, expected in own.items():
        as_role(client, role)
        for url in dict.fromkeys(expected):
            resp = client.get(url)
            assert resp.status_code == 200 and links(resp.get_data(as_text=True)) == (expected, url)
    # Pages below an entry keep it marked; an error page marks none.
    assert links(as_role(client, "admin").get("/upload/bulk").get_data(as_text=True))[1] == "/upload/"
    assert links(client.get("/recruiter/match/analytics").get_data(as_text=True))[1] == "/recruiter/match/"
    assert links(client.get("/nope").get_data(as_text=True))[1] is None


def test_every_role_has_the_same_sidebar_with_the_preview_notice(client):
    for role, url in (("uploader", "/upload/home"), ("recruiter", "/recruiter/"), ("admin", "/recruiter/admin/")):
        page = as_role(client, role).get(url).get_data(as_text=True)
        sidebar = page[page.index('<header class="sidebar">'):page.index("</header>")]
        assert 'aria-label="Main"' in sidebar
        for part in ("Preview mode", 'id="role-select"'):
            assert part in sidebar and page.count(part) == 1
    assert re.findall(r'title="([^"]+)"', as_role(client, "uploader").get("/upload/").get_data(as_text=True)) == ["Home", "Upload", "Bulk upload"]
