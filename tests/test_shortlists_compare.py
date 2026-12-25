"""Shortlists and side-by-side comparison. All data is synthetic."""
import json
import re

import pytest

from app import create_app
from app.data import NotFound
from app.data.mock_store import MockStore
from app.data.models import Resume
from app.services.resume_fields import find_education
from app.validation import MAX_COMPARE, MAX_SHORTLIST, MAX_SHORTLIST_NAME
from tests.conftest import as_role, without_save_token
from tests.engines import Recorder

LISTS, COMPARE = "/recruiter/shortlists", "/recruiter/compare"


def make_app(path, **config):
    return create_app({"TESTING": True, "SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(path), "RESUMEDB_SEED": False, **config})


@pytest.fixture
def app(tmp_path):
    app = make_app(tmp_path)
    store = app.extensions["resumedb_store"]
    for i in range(5):
        store.add_resume(Resume(candidate_name=f"Cand{i} Synth", text=f"Cand{i}\nEDUCATION\nB.S. Topic{i}, Example College\n\nSKILLS\nPython",
                                headline=f"Engineer {i}", location=f"Port {i}", skills=["Python", f"Skill{i}"], years_experience=i, id=f"r{i}"))
    store.add_resume(Resume(candidate_name="Blank Synth", text="nothing here", id="blank"))
    return app


@pytest.fixture
def store(app):
    return app.extensions["resumedb_store"]


@pytest.fixture
def c(app):
    return as_role(app.test_client(), "recruiter")


def text(resp):
    return resp.get_data(as_text=True)


def add(c, sid, rid="r0"):
    return c.post(f"/recruiter/resumes/{rid}/shortlists", data={"shortlist": sid})


# ---- shortlists ------------------------------------------------------------------------------------------------

def test_shortlists_are_created_renamed_and_deleted(c, store):
    assert "No shortlists yet" in text(c.get(LISTS))
    r = c.post(LISTS, data={"name": "  First   round "}, follow_redirects=True)
    assert "First round" in text(r) and "This shortlist is empty" in text(r)
    s = store.list_shortlists()[0]
    assert c.post(f"{LISTS}/{s.id}/rename", data={"name": "FIRST round"}).status_code == 302      # its own name is free
    assert store.get_shortlist(s.id).name == "FIRST round"
    add(c, s.id)
    assert ">1 candidate<" in text(c.get(LISTS))
    assert "still in the library" in text(c.post(f"{LISTS}/{s.id}/delete", follow_redirects=True))
    assert store.list_shortlists() == [] and store.get_resume("r0")


@pytest.mark.parametrize("name,why", [("", "Enter a shortlist name"), (" ", "Enter a"), ("x" * (MAX_SHORTLIST_NAME + 1), "too long"),
                                      ("a\u200bb", "be shown"), ("tAKEN", "already a shortlist"), ("\uff34aken", "already a shortlist")])
def test_bad_and_duplicate_names_are_refused(c, store, name, why):
    store.add_shortlist("Taken")
    other = store.add_shortlist("Other")
    for url in (LISTS, f"{LISTS}/{other.id}/rename"):
        r = c.post(url, data={"name": name})
        assert r.status_code == 400 and why in text(r)
    assert [s.name for s in store.list_shortlists()] == ["Other", "Taken"]


def test_a_candidate_can_be_in_several_lists_but_only_once_in_each(c, store):
    a, b = store.add_shortlist("A"), store.add_shortlist("B")
    assert add(c, a.id).status_code == 302 and add(c, b.id).status_code == 302 and add(c, a.id, "r1").status_code == 302
    r = add(c, a.id)
    assert r.status_code == 400 and "already in that shortlist" in text(r)
    assert store.get_shortlist(a.id).resume_ids == ["r0", "r1"] and store.get_shortlist(b.id).resume_ids == ["r0"]
    page = text(c.get(f"{LISTS}/{a.id}"))
    assert "2 candidates" in page and all(f'href="/recruiter/resumes/{r}?shortlist={a.id}"' in page for r in ("r0", "r1"))
    r = c.post("/recruiter/resumes/r0/shortlists/remove", data={"shortlist": a.id, "stay": "1"})
    assert r.headers["Location"].endswith(f"{LISTS}/{a.id}")
    r = c.post("/recruiter/resumes/r0/shortlists/remove?q=x", data={"shortlist": b.id})
    assert "/recruiter/resumes/r0?q=x" in r.headers["Location"]
    assert store.get_shortlist(a.id).resume_ids == ["r1"] and store.get_shortlist(b.id).resume_ids == []


def test_the_overview_names_the_first_candidates_of_each_list(c, store):
    full, one, none = (store.add_shortlist(n) for n in ("Full", "One", "None"))
    for i in range(5):
        store.add_to_shortlist(full.id, f"r{i}")
    store.add_to_shortlist(one.id, "r4")
    page = text(c.get(LISTS))
    assert "Cand0 Synth, Cand1 Synth, Cand2 Synth and 2 more<" in page and ">Cand4 Synth<" in page and "Nobody added yet" in page
    store.delete_resume("r1")
    assert "Cand0 Synth, Cand2 Synth, Cand3 Synth and 1 more<" in text(c.get(LISTS))


def test_removing_from_a_list_is_confirmed_and_keeps_the_selection(c, store):
    s = store.add_shortlist("A")
    add(c, s.id)
    page = text(c.post("/recruiter/resumes/r0/shortlists/remove?compare=r0", data={"shortlist": s.id, "stay": "1"}, follow_redirects=True))
    assert "Removed from this shortlist. The resume is still in the library." in page and tray(page)[0] == ("r0", "Cand0 Synth")


def test_a_refused_name_is_shown_where_it_was_typed(c, store):
    s = store.add_shortlist("Other")
    assert '<details class="disclosure" >' in text(c.get(f"{LISTS}/{s.id}"))
    page = text(c.post(f"{LISTS}/{s.id}/rename", data={"name": ""}))
    assert '<details class="disclosure" open>' in page and 'aria-describedby="name-error"' in page and 'id="name-error"' in page


def test_a_list_has_a_limited_size(store):
    s, db = store.add_shortlist("Full"), store._read()
    db["shortlists"][0]["resume_ids"] = [f"x{i}" for i in range(MAX_SHORTLIST)]
    store._write(db)
    with pytest.raises(ValueError, match="at most"):
        store.add_to_shortlist(s.id, "r0")


def test_unknown_ids_are_404_and_change_nothing(c, store):
    s = store.add_shortlist("A")
    assert add(c, s.id, "nope").status_code == 404 and add(c, "nope").status_code == 404 and add(c, "").status_code == 404
    assert c.post("/recruiter/resumes/r0/shortlists/remove", data={"shortlist": s.id}).status_code == 404
    assert c.get(f"{LISTS}/nope").status_code == 404
    assert c.post(f"{LISTS}/nope/rename", data={"name": "x"}).status_code == 404 and c.post(f"{LISTS}/nope/delete").status_code == 404
    assert store.get_shortlist(s.id).resume_ids == []
    with pytest.raises(NotFound):
        store.add_to_shortlist(s.id, "nope")


def test_shortlists_survive_a_restart_and_lose_only_deleted_resumes(tmp_path, app, store, c):
    s = store.add_shortlist("Keep")
    add(c, s.id, "r0")
    add(c, s.id, "r1")
    assert c.post("/recruiter/resumes/r0/delete").status_code == 302
    again = MockStore(str(tmp_path), seed=False)
    assert [(x.name, x.resume_ids) for x in again.list_shortlists()] == [("Keep", ["r1"])]
    c.post("/recruiter/resumes/r1/delete")
    assert "This shortlist is empty" in text(c.get(f"{LISTS}/{s.id}"))


def test_a_database_from_before_shortlists_still_works(tmp_path):
    record = Resume(candidate_name="Old Synth", text="x", id="r0").to_dict()
    (tmp_path / "mockdb.json").write_text(json.dumps({"people": [], "resumes": [record], "resume_tags": [], "resume_notes": []}))
    c = as_role(make_app(tmp_path).test_client(), "recruiter")
    assert "No shortlists yet" in text(c.get("/recruiter/resumes/r0")) and c.post(LISTS, data={"name": "New"}).status_code == 302


# ---- who, and where it goes ------------------------------------------------------------------------------------

def requests_for(sid):
    return [("GET", LISTS, {}), ("GET", f"{LISTS}/{sid}", {}), ("GET", COMPARE + "?compare=r0", {}), ("POST", LISTS, {"name": "x"}),
            ("POST", f"{LISTS}/{sid}/rename", {"name": "x"}), ("POST", f"{LISTS}/{sid}/delete", {}),
            ("POST", "/recruiter/resumes/r1/shortlists", {"shortlist": sid}),
            ("POST", "/recruiter/resumes/r0/shortlists/remove", {"shortlist": sid})]


def test_only_recruiters_and_admins_have_access(app, store):
    s = store.add_shortlist("Keep")
    store.add_to_shortlist(s.id, "r0")
    uploader = as_role(app.test_client(), "uploader")
    assert [uploader.open(u, method=m, data=d).status_code for m, u, d in requests_for(s.id)] == [403] * 8
    assert store.get_shortlist(s.id) == s.__class__("Keep", ["r0"], s.id, s.created_at)
    admin = as_role(app.test_client(), "admin")
    assert [admin.open(u, method=m, data=d).status_code for m, u, d in requests_for(s.id)[:4]] == [200, 200, 200, 302]


def test_no_identity_is_401_and_a_missing_token_is_refused(tmp_path):
    who = {}
    app = make_app(tmp_path, CSRF_ENABLED=True, RESUMEDB_IDENTITY=lambda request: dict(who) or None)
    store = app.extensions["resumedb_store"]
    for rid in ("r0", "r1"):
        store.add_resume(Resume(candidate_name="A Synth", text="x", id=rid))
    s, c = store.add_shortlist("Keep"), app.test_client()
    store.add_to_shortlist(s.id, "r0")
    app.config["CSRF_ENABLED"] = False
    assert {c.open(u, method=m, data=d).status_code for m, u, d in requests_for(s.id)} == {401}
    app.config["CSRF_ENABLED"] = True
    who.update(subject="user-1", role="recruiter")
    for method, url, data in requests_for(s.id):
        r = c.open(url, method=method, data=data)
        assert r.status_code == (200 if method == "GET" else 400) and "no-store" in r.headers["Cache-Control"]
    assert store.get_shortlist(s.id).resume_ids == ["r0"] and len(store.list_shortlists()) == 1


def test_names_are_escaped(c, store):
    s = store.add_shortlist("<b>'\"x")
    add(c, s.id)
    for path in (LISTS, f"{LISTS}/{s.id}", "/recruiter/resumes/r0"):
        page = text(c.get(path))
        assert "<b>'" not in page and "&lt;b&gt;" in page


def test_no_engine_receives_shortlists_and_they_do_not_change_results(app, store, c):
    def results():
        Recorder.requests = []
        pages = []
        for engine in (Recorder(), "builtin"):
            app.config["MATCH_ENGINE"] = engine
            pages.append(text(c.post("/recruiter/match/", data={"job_text": "Engineer\nRequirements\n- Python\n"})))
        return repr(Recorder.requests), without_save_token(pages[1])
    before = results()
    add(c, store.add_shortlist("Zebrafish").id)
    assert "Python" in before[0] and results() == before and "Zebrafish" not in "".join(before)
    assert "Zebrafish" not in json.dumps([r.to_dict() for r in store.list_resumes()])


# ---- comparison ------------------------------------------------------------------------------------------------

def pick(c, *ids, **args):
    return c.get(COMPARE, query_string={"compare": ids, **args})


def test_facts_are_shown_side_by_side_in_the_order_picked(c):
    r = pick(c, "r3", "r1")
    page = text(r)
    assert r.status_code == 200 and page.index("Cand3 Synth") < page.index("Cand1 Synth")
    for i in (3, 1):
        for fact in (f"Engineer {i}", f"Skill{i}", f"B.S. Topic{i}, Example College", f"Port {i}"):
            assert fact in page
    assert "3 years" in page and "1 year<" in page and "Cand0" not in page and "not a ranking" in page
    assert "/recruiter/resumes/r3?" in page and "#resume-heading" in page


def test_missing_facts_are_said_to_be_missing(c):
    page = text(pick(c, "r1", "blank"))
    assert page.count(">Not found<") == 3 and "None recognised" in page and "No education section found" in page


def test_up_to_four_are_compared_and_five_are_refused(c):
    ids = [f"r{i}" for i in range(MAX_COMPARE + 1)]
    r = pick(c, *ids[:4])
    assert r.status_code == 200 and text(r).count('role="columnheader"') == 5
    assert pick(c, *ids[:4], "r0", "").status_code == 200                       # a repeat is one candidate
    r = pick(c, *ids)
    page = text(r)
    assert r.status_code == 400 and "at most 4" in page and "Remove 1 to continue" in page and "<table" not in page
    assert all(f"Cand{i} Synth" in page for i in range(5))                      # nobody is silently dropped


def test_a_candidate_can_be_removed_and_the_rest_and_filters_stay(c):
    page = text(pick(c, "r0", "r1", "r2", sort="name", tag="T"))
    url = re.search(r'href="([^"]+)">Remove<span class="visually-hidden"> Cand1 Synth from', page).group(1).replace("&amp;", "&")
    page = text(c.get(url))
    assert "Cand0" in page and "Cand2" in page and "Cand1" not in page and "sort=name" in page and "tag=T" in page


def test_unknown_and_deleted_candidates_are_reported(c, store):
    store.delete_resume("r1")
    page = text(pick(c, "r0", "r1", "<nope>"))
    assert "2 picked resumes no longer exist" in page and "Only one candidate" in page and "<nope>" not in page
    assert "No candidates picked" in text(pick(c)) and "No candidates picked" in text(pick(c, "nope"))


def tray(page):
    """The (id, name) in each filled slot of the comparison tray; the last, empty one is the script's template."""
    return re.findall(r'data-id="([^"]+)"><span class="tray-name">([^<]*)<', page)


def test_the_tray_shows_the_picks_the_room_left_and_how_to_remove_them(c, store):
    page = text(c.get("/recruiter/?sort=name"))
    assert ">0</span> of 4 selected" in page and "Tick up to 4 candidates" in page and page.count('class="tray-empty"') == 4
    page = text(c.get("/recruiter/?sort=name&compare=r3&compare=r1"))
    assert tray(page) == [("r3", "Cand3 Synth"), ("r1", "Cand1 Synth")] and page.count('class="tray-empty"') == 2
    assert ">2</span> of 4 selected" in page and "Room for 2 more." in page
    href, = re.findall(r'class="tray-x" href="([^"]*)" aria-label="Remove Cand3 Synth from the selection"', page)
    assert "compare=r1" in href and "compare=r3" not in href and "sort=name" in href
    href, = re.findall(r'class="tray-clear" href="([^"]*)" >Deselect all', page)
    assert "compare=" not in href and "sort=name" in href
    full = text(c.get("/recruiter/?" + "&".join(f"compare=r{i}" for i in range(4))))
    assert "That is the most. Remove one to add another." in full and 'class="tray-empty"' not in full
    add(c, sid := store.add_shortlist("L").id, "r1")
    page = text(c.get(f"{LISTS}/{sid}?compare=r3&compare=r1"))
    href, = re.findall(r'class="tray-x" href="([^"]*)" aria-label="Remove Cand1 Synth from the selection"', page)
    assert href == f"{LISTS}/{sid}?compare=r3" and tray(page)[0] == ("r3", "Cand3 Synth")


def test_the_tray_stays_when_the_list_is_empty(c, store):
    """The picks were invisible, though still in the address, after a search without results or on an empty shortlist."""
    for url in ("/recruiter/?q=zzzz&", "/recruiter/?min_years=x&", f"{LISTS}/{store.add_shortlist('Empty').id}?"):
        assert tray(text(c.get(url + "compare=r1"))) == [("r1", "Cand1 Synth")], url
        assert 'id="compare-form"' not in text(c.get(url)), url


def test_skills_in_common_line_up_and_the_rest_are_listed_apart(c, store):
    for rid, skills in (("s1", ["Go", "python", "Excel"]), ("s2", ["Python", "Rust", "Go"]), ("s3", ["Python"]), ("s4", [])):
        store.add_resume(Resume(candidate_name=rid, text="x", id=rid, skills=skills))
    page = text(pick(c, "s1", "s2", "s3", "s4"))
    cells = [re.sub(r"<svg.*?</svg>", "+", cell, flags=re.S) for cell in re.findall(r'<ul class="cmp-shared">(.*?)</ul>', page, re.S)]
    cells = [re.findall(r"<li[^>]*>(?:<span[^>]*>)?([+–])(?:</span>)?(\w+)", cell) for cell in cells]
    assert cells == [[("+", "python"), ("+", "Go")], [("+", "python"), ("+", "Go")], [("+", "python"), ("–", "Go")], [("–", "python"), ("–", "Go")]]
    other = page[page.index("Other skills"):]
    assert re.findall(r'class="badge">(\w+)<', other) == ["Excel", "Rust"] and "No others" in other and "None recognised" in other
    page = text(pick(c, "s1", "s4"))
    assert "Skills in common" not in page and "Other skills" not in page and page.count('class="badge">') == 3


def test_picks_survive_searching_and_paging_in_the_library(c):
    page = text(c.get("/recruiter/?compare=r0&compare=r1&q=Cand1"))
    assert tray(page) == [("r0", "Cand0 Synth"), ("r1", "Cand1 Synth")]          # r0 is not on this page
    assert re.search(r'value="r1" checked', page) and page.count('<input type="hidden" name="compare" value="r0">') == 2     # search, tray
    assert "compare=r0" in re.search(r'<a class="btn btn-secondary" href="([^"]+)">Clear<', page).group(1)
    detail = text(c.get("/recruiter/resumes/r0?compare=r0&compare=r1"))
    assert "/recruiter/compare?compare=r0&amp;compare=r1" in detail


@pytest.mark.parametrize("resume,expected", [
    ("EDUCATION\nB.S. X, Y College\n\nMinor in Z\nSKILLS\nPython", ["B.S. X, Y College", "Minor in Z"]),
    ("Education & Training:\nDiploma\nKEY ACHIEVEMENTS\nWon a prize", ["Diploma"]),
    ("Education: BSc Maths, 2010\nExperience\nWork", ["BSc Maths, 2010"]),
    ("Education: BSc Example College\nSkills: Python, Docker\nExperience\nEngineer", ["BSc Example College"]),       # 6B-3
    ("Education\nExample College\nCOMPUTER SCIENCE\nBSc, 2024\nExperience\nEngineer", ["Example College", "COMPUTER SCIENCE", "BSc, 2024"]),
    ("Education\nBSc\nCore Competencies\nIncident triage", ["BSc"]), ("Education\nBSc\nTechnical Skills - Python\nx", ["BSc"]),
    ("Education\nBSc\nHonors: Dean's List\nCoursework: Algorithms\nWork Experience: Acme", ["BSc", "Honors: Dean's List", "Coursework: Algorithms"]),
    ("Summary\nBachelor of Science holder", []), ("Education\nSkills\nPython", []), ("", []),
    ("Education\n" + "Module\n" * 20, ["Module"] * 8 + ["…"]), ("Education\n" + "x" * 500, ["x" * 200 + "…"])])
def test_education_is_copied_from_its_own_section_only(resume, expected):
    assert find_education(resume) == expected


def test_education_is_shown_as_an_approximate_excerpt_with_a_way_to_check(c, store):
    store.add_resume(Resume(candidate_name="Inline Synth", id="e1", skills=[],
                            text="Education: BSc Example College\nSkills: Python, Docker\nExperience\nEngineer"))
    store.add_resume(Resume(candidate_name="Caps Synth", id="e2",
                            text="Education\nExample College\nCOMPUTER SCIENCE\nBSc, 2024\nExperience\nEngineer"))
    page = text(pick(c, "e1", "e2"))
    assert "BSc Example College" in page and "Skills: Python" not in page
    assert "COMPUTER SCIENCE" in page and "BSc, 2024" in page and "Approximate excerpt" in page
    for rid in ("e1", "e2"):
        assert re.search(rf'href="/recruiter/resumes/{rid}\?[^"]*#resume-heading">Check resume<span class="visually-hidden"> of [^<]+ for education</span></a>', page)


STATE = "q=Python&sort=name&page=2&location=Port&tag=T&compare=r3&compare=r1"


def links(page, path):
    """The query strings of every link and form on the page that goes to `path`."""
    return [m.replace("&amp;", "&") for m in re.findall(rf'(?:href|action)="{re.escape(path)}(?:\?([^"#]*))?(?:#[^"]*)?"', page)]


def carries_state(query):
    return all(part in query for part in STATE.split("&")) and query.index("compare=r3") < query.index("compare=r1")


def test_every_recruiter_page_passes_the_picks_and_filters_on(c, store):
    """6B-2: library, shortlist, comparison and profile links, including the navigation bar."""
    s = store.add_shortlist("Origin")
    add(c, s.id, "r3")
    here, origin = f"{LISTS}/{s.id}", f"shortlist={s.id}"
    for path in (here, LISTS, "/recruiter/resumes/r3", COMPARE):
        page = text(c.get(f"{path}?{STATE}"))
        for target in ("/recruiter/", LISTS):
            assert links(page, target) and all(carries_state(q) and origin not in q for q in links(page, target)), (path, target)
    page = text(c.get(f"{here}?{STATE}"))
    assert all(carries_state(q) and origin in q for q in links(page, "/recruiter/resumes/r3"))
    assert f'name="shortlist" value="{s.id}"' in page and 'name="location" value="Port"' in page       # the compare form
    assert tray(page) == [("r3", "Cand3 Synth"), ("r1", "Cand1 Synth")] and re.search(r'value="r3" checked', page)
    for path in ("/recruiter/resumes/r3", COMPARE):                                                    # and back again
        page = text(c.get(f"{path}?{STATE}&{origin}"))
        assert "Back to shortlist “Origin”" in page and all(carries_state(q) for q in links(page, here))
        assert all(carries_state(q) and origin not in q for q in links(page, "/recruiter/"))
    assert "Back to shortlist" not in text(c.get(f"{COMPARE}?{STATE}&shortlist=gone"))


def test_changes_on_the_shortlist_pages_keep_the_state(c, store):
    s = store.add_shortlist("A")
    add(c, s.id, "r3")
    for url, data in ((f"{LISTS}/{s.id}/rename", {"name": "B"}), (LISTS, {"name": "C"}),
                      ("/recruiter/resumes/r3/shortlists/remove", {"shortlist": s.id, "stay": "1"}), (f"{LISTS}/{s.id}/delete", {})):
        r = c.post(f"{url}?{STATE}", data=data)
        assert r.status_code == 302 and carries_state(r.headers["Location"].split("?", 1)[1]), url
    r = c.post(f"/recruiter/resumes/r3/delete?{STATE}")
    assert "compare=r1" in r.headers["Location"] and "compare=r3" not in r.headers["Location"] and "location=Port" in r.headers["Location"]


def test_empty_picks_do_not_read_the_whole_library(c, store, monkeypatch):
    """6B-4"""
    scans, original = [], store.list_resumes
    monkeypatch.setattr(store, "list_resumes", lambda: scans.append(1) or original())
    c.get(COMPARE)
    assert scans == []
    c.get("/recruiter/")
    assert len(scans) == 1                                                       # its own search only
    monkeypatch.setattr(store, "_read", lambda: pytest.fail("read the store"))
    assert store.get_resumes([]) == []


def test_requested_order_is_kept_and_missing_ids_are_left_out(store):
    assert [r.id for r in store.get_resumes(["r3", "nope", "r0", "r2"])] == ["r3", "r0", "r2"]
