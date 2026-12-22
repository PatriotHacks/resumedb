"""Phase 4: pagination, narrow screens, deadlines, identity hook, production guard, store
consistency and form validation. Synthetic data only."""
import json
import re
import threading

import pytest

from app import create_app
from app.data import LastAdminError, NotFound
from app.data.models import Resume, Role, StoredFile
from app.services.matching import ai, match_job
from tests.conftest import as_role


# ---- library pagination --------------------------------------------------------------------

def bulk_store(tmp_path, n, same_timestamp=True):
    app = create_app({"TESTING": True, "SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(tmp_path / "d"), "RESUMEDB_SEED": False})
    store = app.extensions["resumedb_store"]
    db = store._read()
    for i in range(n):
        r = Resume(id=f"id{i:05d}", candidate_name=f"Person {i:05d}", headline="Engineer", skills=["Python"],
                   text=f"Python engineer number {i}" + (" rareword" if i % 100 == 0 else ""),
                   uploaded_at="2026-01-01T00:00:00Z" if same_timestamp else f"2026-01-{1 + i % 28:02d}T00:00:00Z")
        db["resumes"].append(r.to_dict())
    store._write(db)
    c = app.test_client()
    as_role(c, "recruiter")
    return app, c


def ids_on(page_html):
    return re.findall(r"/recruiter/resumes/(id\d{5})", page_html)


def test_1001_resumes_are_all_reachable_exactly_once_even_with_tied_dates(tmp_path):
    app, c = bulk_store(tmp_path, 1001)
    first = c.get("/recruiter/").get_data(as_text=True)
    assert "1001 resumes in the library" in first and "showing 1–50" in first and "Page 1 of 21" in first
    seen = []
    for page in range(1, 22):
        got = ids_on(c.get(f"/recruiter/?page={page}").get_data(as_text=True))
        assert len(got) == (50 if page < 21 else 1), page
        seen += got
    assert len(seen) == 1001 and len(set(seen)) == 1001               # none missing, none repeated
    assert seen == [f"id{i:05d}" for i in range(1000, -1, -1)]         # stable, deterministic order
    assert ids_on(c.get("/recruiter/?page=7").get_data(as_text=True)) == ids_on(c.get("/recruiter/?page=7").get_data(as_text=True))


def test_filtered_paging_keeps_the_filter_and_reports_the_real_total(tmp_path):
    app, c = bulk_store(tmp_path, 1001)
    html = c.get("/recruiter/?q=rareword").get_data(as_text=True)
    assert "11 resumes matching" in html and "Page 1 of" not in html            # 11 matches fit on one page
    html = c.get("/recruiter/?q=python").get_data(as_text=True)
    assert "1001 resumes matching" in html and "q=python&amp;page=2" in html
    got = []
    for page in range(1, 22):
        got += ids_on(c.get(f"/recruiter/?q=python&page={page}").get_data(as_text=True))
    assert len(got) == len(set(got)) == 1001


@pytest.mark.parametrize("page,expected", [("0", 1), ("-5", 1), ("abc", 1), ("999", 21), ("", 1)])
def test_odd_page_numbers_are_clamped(tmp_path, page, expected):
    app, c = bulk_store(tmp_path, 1001)
    assert f"Page {expected} of 21" in c.get(f"/recruiter/?page={page}").get_data(as_text=True)


def test_search_and_count_agree_through_the_store_interface(tmp_path):
    app, c = bulk_store(tmp_path, 120, same_timestamp=False)
    store = app.extensions["resumedb_store"]
    assert store.count_resumes() == 120 and store.count_resumes("rareword") == 2
    pages = [store.search_resumes("python", limit=50, offset=o) for o in (0, 50, 100)]
    assert [len(p) for p in pages] == [50, 50, 20]
    assert len({r.id for p in pages for r in p}) == 120


# ---- the detail page does not read file bytes ------------------------------------------------------

def test_detail_page_uses_file_metadata_only(app, client, monkeypatch):
    store = app.extensions["resumedb_store"]
    r = store.add_resume(Resume(candidate_name="Meta Only", text="t"), StoredFile("m.pdf", "application/pdf", b"%PDF-1.4 big"))

    def boom(self, rid):
        raise AssertionError("read the bytes")

    monkeypatch.setattr(type(store), "get_resume_file", boom)
    as_role(client, "recruiter")
    assert client.get(f"/recruiter/resumes/{r.id}").status_code == 200


# ---- one deadline for a whole AI match --------------------------------------------------------------

def _deadline_run(monkeypatch, seconds_per_call):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-FAKE-deadline-key-00000")
    clock = {"t": 1000.0}
    monkeypatch.setattr(ai, "_now", lambda: clock["t"])
    timeouts = []

    def fake_post(url, headers, payload, t):
        timeouts.append(t)
        clock["t"] += seconds_per_call
        if len(timeouts) == 1:
            return {"stop_reason": "end_turn", "content": [{"type": "text", "text": json.dumps({
                "title": "Backend Engineer", "must_have_skills": ["Python"], "nice_to_have_skills": [], "min_years": None,
                "years_required": True, "education": "none", "education_required": False, "education_equivalent": False,
                "certifications": [], "other_requirements": [], "other_nice_to_have": []})}]}
        raise TimeoutError("slow")

    monkeypatch.setattr(ai, "_post_json", fake_post)
    people = [Resume(id="a", candidate_name="Ada Fake", skills=["Python"], text="Python developer.")]
    return match_job("Backend Engineer\nRequired: Python", people), timeouts


def test_the_second_ai_call_gets_only_the_time_that_is_left(monkeypatch):
    report, timeouts = _deadline_run(monkeypatch, seconds_per_call=70)
    assert timeouts == [ai.TIMEOUT_SECONDS, 30.0]                  # 100 s total, 70 already used
    assert report.mode == "rules" and report.matches               # the rules still answer


def test_no_second_call_is_made_when_the_time_has_run_out(monkeypatch):
    report, timeouts = _deadline_run(monkeypatch, seconds_per_call=99)
    assert timeouts == [ai.TIMEOUT_SECONDS]                        # 1 s left: not worth a call
    assert report.fallback_code == "timeout" and report.fallback_stage == "assessment" and report.matches


def test_the_deadline_is_cleared_after_each_match(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    match_job("Required: Python", [Resume(id="a", candidate_name="Ada", text="Python")])
    assert getattr(ai._local, "end", None) is None


def test_the_match_form_shows_progress_and_blocks_double_submits(client):
    as_role(client, "recruiter")
    html = client.get("/recruiter/match/").get_data(as_text=True)
    assert "data-busy-submit" in html and "data-busy-status" in html
    js = open("app/static/app.js").read()
    assert 'form.getAttribute("aria-busy") === "true"' in js and "preventDefault" in js


# ---- narrow screens (Chrome checks the real layout: scripts/browser_smoke.py) -----------------------------

def test_admin_table_scrolls_inside_a_labelled_focusable_region(client):
    as_role(client, "admin")
    html = client.get("/recruiter/admin/").get_data(as_text=True)
    assert 'class="table-wrap" role="region" tabindex="0" aria-label="People and roles table' in html
    css = open("app/static/style.css").read()
    assert "position: relative; max-width: 100%; overflow-x: auto" in css


# ---- vendored libraries are cached by version -------------------------------------------------------------

def test_vendor_assets_are_cached_for_a_year_but_app_assets_revalidate(client):
    resp = client.get("/static/vendor/pdfjs-4.10.38/pdf.min.mjs")
    assert resp.status_code == 200 and "immutable" in resp.headers["Cache-Control"] and "max-age=31536000" in resp.headers["Cache-Control"]
    assert "immutable" not in client.get("/static/style.css").headers.get("Cache-Control", "")
    assert client.get("/static/vendor/pdfjs-4.10.38/bridge.mjs").mimetype in ("text/javascript", "application/javascript")


# ---- Salam's identity function (integrated mode) ------------------------------------------------------------

def integrated_app(tmp_path, identity):
    return create_app({"TESTING": True, "SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(tmp_path / "d"),
                       "RESUMEDB_IDENTITY": identity})


def header_identity(request):
    role = request.headers.get("X-Verified-Role")
    return {"subject": request.headers.get("X-Verified-User", "u1"), "role": role} if role else None


ROUTES = [("GET", "/"), ("GET", "/welcome/"), ("GET", "/recruiter/"), ("GET", "/recruiter/match/"), ("POST", "/recruiter/match/"),
          ("GET", "/recruiter/shortlists"), ("POST", "/recruiter/shortlists"), ("GET", "/recruiter/compare"),
          ("GET", "/recruiter/admin/"), ("POST", "/recruiter/admin/people"), ("GET", "/upload/"), ("GET", "/upload/home"),
          ("GET", "/upload/done"), ("POST", "/upload/")]


@pytest.mark.parametrize("method,path", ROUTES)
def test_no_verified_identity_means_401_everywhere(tmp_path, method, path):
    app = integrated_app(tmp_path, header_identity)
    resp = app.test_client().open(path, method=method)
    assert resp.status_code == 401 and "no-store" in resp.headers["Cache-Control"]


def test_file_and_delete_routes_also_need_an_identity(tmp_path):
    app = integrated_app(tmp_path, header_identity)
    store = app.extensions["resumedb_store"]
    rid = store.list_resumes()[0].id
    c = app.test_client()
    assert c.get(f"/recruiter/resumes/{rid}").status_code == 401
    assert c.get(f"/recruiter/resumes/{rid}/file").status_code == 401
    assert c.post(f"/recruiter/resumes/{rid}/delete").status_code == 401
    assert store.get_resume(rid)                                       # nothing was deleted


def test_roles_come_only_from_the_verified_identity(tmp_path):
    c = integrated_app(tmp_path, header_identity).test_client()
    as_recruiter = {"X-Verified-Role": "recruiter"}
    assert c.get("/recruiter/", headers=as_recruiter).status_code == 200
    assert c.get("/recruiter/admin/", headers=as_recruiter).status_code == 403
    assert c.get("/upload/", headers=as_recruiter).status_code == 403
    assert c.get("/recruiter/admin/", headers={"X-Verified-Role": "admin"}).status_code == 200
    assert c.get("/upload/", headers={"X-Verified-Role": "uploader"}).status_code == 200
    assert c.get("/recruiter/", headers={"X-Verified-Role": "uploader"}).status_code == 403
    assert c.get("/recruiter/", headers={"X-Verified-Role": "superuser"}).status_code == 403    # unknown role


def test_client_supplied_values_cannot_override_the_identity(tmp_path):
    c = integrated_app(tmp_path, header_identity).test_client()
    resp = c.get("/recruiter/admin/?role=admin", headers={"X-Verified-Role": "recruiter"})
    assert resp.status_code == 403
    assert c.post("/recruiter/admin/people", data={"role": "admin", "name": "X Y", "email": "xy@example.com"},
                  headers={"X-Verified-Role": "recruiter"}).status_code == 403
    assert c.post("/preview-role", data={"role": "admin"}, headers={"X-Verified-Role": "recruiter"}).status_code == 404
    page = c.get("/recruiter/", headers={"X-Verified-Role": "recruiter"}).get_data(as_text=True)
    assert "Viewing as" not in page and "Preview mode" not in page         # no role switcher in integrated mode


def test_a_failing_identity_function_fails_closed(tmp_path):
    def broken(request):
        raise RuntimeError("gateway down")

    assert integrated_app(tmp_path, broken).test_client().get("/recruiter/").status_code == 401


def test_preview_mode_is_unchanged_without_an_identity_function(client):
    as_role(client, "admin")
    page = client.get("/recruiter/admin/").get_data(as_text=True)
    assert "Viewing as" in page and "Preview mode" in page


# ---- production guard -----------------------------------------------------------------------------------------

def test_production_refuses_development_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("RESUMEDB_ENV", "production")
    with pytest.raises(RuntimeError) as err:
        create_app({"RESUMEDB_DATA_DIR": str(tmp_path / "d")})
    msg = str(err.value)
    for expected in ("SECRET_KEY", "mock", "sample data", "RESUMEDB_IDENTITY"):
        assert expected in msg
    monkeypatch.setenv("RESUMEDB_ENV", "development")
    assert create_app({"TESTING": True, "RESUMEDB_DATA_DIR": str(tmp_path / "e")}).config["RESUMEDB_ENV"] == "development"


def test_seeding_can_be_switched_off_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("RESUMEDB_SEED", "false")
    app = create_app({"TESTING": True, "RESUMEDB_DATA_DIR": str(tmp_path / "d")})
    assert app.extensions["resumedb_store"].list_resumes() == []


# ---- store consistency -----------------------------------------------------------------------------------------

def test_the_last_admin_guard_lives_in_the_store(app):
    store = app.extensions["resumedb_store"]
    admins = [p for p in store.list_people() if p.role == Role.ADMIN]
    assert len(admins) == 1
    with pytest.raises(LastAdminError):
        store.set_role(admins[0].id, Role.RECRUITER)
    with pytest.raises(LastAdminError):
        store.remove_person(admins[0].id)
    assert store.get_person(admins[0].id).role == Role.ADMIN


def test_two_admins_removing_each_other_at_once_leave_one(app):
    store = app.extensions["resumedb_store"]
    second = store.add_person("Second Admin", "second.admin@example.com", Role.ADMIN)
    first = next(p for p in store.list_people() if p.role == Role.ADMIN and p.id != second.id)
    results = []

    def remove(pid):
        try:
            store.remove_person(pid)
            results.append("removed")
        except LastAdminError:
            results.append("refused")

    threads = [threading.Thread(target=remove, args=(pid,)) for pid in (first.id, second.id)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["refused", "removed"]
    assert sum(1 for p in store.list_people() if p.role == Role.ADMIN) == 1


def test_repeated_and_unknown_deletes_are_safe(app):
    store = app.extensions["resumedb_store"]
    r = store.add_resume(Resume(candidate_name="Twice Deleted", text="t"))
    store.delete_resume(r.id)
    with pytest.raises(NotFound):
        store.delete_resume(r.id)
    with pytest.raises(NotFound):
        store.get_resume(r.id)


def test_replacing_a_file_keeps_one_current_version(app):
    store = app.extensions["resumedb_store"]
    r = store.add_resume(Resume(candidate_name="Replace Me", text="t"), StoredFile("a.pdf", "application/pdf", b"%PDF-1"))
    store.set_resume_file(r.id, StoredFile("b.pdf", "application/pdf", b"%PDF-2"))
    assert store.get_resume_file(r.id).data == b"%PDF-2" and store.get_resume_file_info(r.id)[0] == "b.pdf"


# ---- form validation shared by the uploader and admin forms ------------------------------------------------------

def test_admin_form_has_the_same_length_limits_and_keeps_the_cookie_small(client):
    as_role(client, "admin")
    resp = client.post("/recruiter/admin/people", data={"name": "N" * 5000, "email": "e" * 5000 + "@example.com", "role": "recruiter"})
    assert resp.status_code == 302
    page = client.get(resp.headers["Location"]).get_data(as_text=True)
    assert "too long (max 120 characters)" in page and "doesn&#39;t look valid" in page
    assert max(len(m) for m in re.findall(r'value="([^"]*)"', page)) <= 254
    assert len(resp.headers.get("Set-Cookie", "")) < 3500


def test_admin_requires_a_name(client):
    as_role(client, "admin")
    resp = client.post("/recruiter/admin/people", data={"name": "", "email": "ok@example.com", "role": "recruiter"}, follow_redirects=True)
    assert "Name is required" in resp.get_data(as_text=True)


@pytest.mark.parametrize("title,credit", [
    ("Software Engineering Student", 0.5), ("Aspiring Software Developer", 0.5), ("Backend Developer Trainee", 0.5),
    ("Software Engineer", 1.0),
])
def test_students_and_trainees_are_not_counted_as_holding_the_job(title, credit):
    from app.services.matching.redact import build_profile
    from app.services.matching.requirements import extract_requirements
    from app.services.matching.scoring import score_candidate
    item = next(i for i in extract_requirements("Job Title: Senior Software Engineer\nBasic Qualifications\n- Python").items() if i.kind == "title")
    resume = Resume(id="s", candidate_name="Fake", headline=title, text=title)
    assert score_candidate(build_profile(resume), [item]).raw_score == pytest.approx(100 * credit)
