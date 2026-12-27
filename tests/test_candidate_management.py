"""Library filters and sorting, candidate tags and recruiter notes. All data is synthetic."""
import json
import os
import re

import pytest

from app import create_app
from app.data import NotFound
from app.data.mock_store import MockStore
from app.data.models import SORTS, Resume, ResumeFilters
from app.validation import MAX_NOTE, MAX_QUERY, MAX_TAG, MAX_TAGS
from tests.conftest import as_role, without_save_token
from tests.engines import Recorder

LIB = "/recruiter/"
PEOPLE = [("Ada Synth", "Senior Backend Engineer", "Port Example", ["Python", "PostgreSQL"], 8),
          ("Ben Synth", "Backend Engineer", "Lake Example", ["Python", "Apache Spark"], 3),
          ("cyd Synth", "Data Analyst", "Port Example", ["SQL"], 3),
          ("Dee Synth", "Designer", "", ["Figma"], None)]


def make_app(path, **config):
    return create_app({"TESTING": True, "SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(path), "RESUMEDB_SEED": False, **config})


@pytest.fixture
def app(tmp_path):
    app = make_app(tmp_path)
    for i, (name, headline, location, skills, years) in enumerate(PEOPLE):
        app.extensions["resumedb_store"].add_resume(Resume(
            candidate_name=name, headline=headline, location=location, skills=skills, years_experience=years,
            text=f"{name} worked on python systems", id=f"r{i}", uploaded_at=f"2026-01-0{i + 1}T00:00:00+00:00"))
    return app


@pytest.fixture
def store(app):
    return app.extensions["resumedb_store"]


@pytest.fixture
def c(app):
    return as_role(app.test_client(), "recruiter")


def names(page):
    return re.findall(r'class="rec-name stretched"[^>]*>(\w+) Synth', page)


def shown(client, **args):
    r = client.get(LIB, query_string=args)
    assert r.status_code == 200
    page = r.get_data(as_text=True)
    found = names(page)
    assert re.search(rf"\b{len(found)} resumes? (matching|in the library)", page)      # the count agrees
    return found


# ---- filters and sorting ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("args,expected", [
    ({"title": "backend"}, ["Ben", "Ada"]), ({"location": "port"}, ["cyd", "Ada"]),
    ({"skills": "python"}, ["Ben", "Ada"]), ({"skills": "postgres"}, ["Ada"]), ({"skills": "Spark, Python"}, ["Ben"]),
    ({"skills": "pyth"}, []), ({"skills": " , "}, ["Dee", "cyd", "Ben", "Ada"]),
    ({"min_years": "3"}, ["cyd", "Ben", "Ada"]), ({"max_years": "3"}, ["cyd", "Ben"]), ({"min_years": "3.5", "max_years": "8"}, ["Ada"]),
    ({"min_years": "0"}, ["cyd", "Ben", "Ada"]),
    ({"q": "ada", "title": "engineer", "location": "PORT", "skills": "Python", "min_years": "5"}, ["Ada"]),
    ({"q": "ada", "location": "lake"}, [])])
def test_filters_combine(c, args, expected):
    assert shown(c, **args) == expected


@pytest.mark.parametrize("sort,expected", [
    ("", ["Dee", "cyd", "Ben", "Ada"]), ("newest", ["Dee", "cyd", "Ben", "Ada"]), ("oldest", ["Ada", "Ben", "cyd", "Dee"]),
    ("name", ["Ada", "Ben", "cyd", "Dee"]), ("most_experience", ["Ada", "cyd", "Ben", "Dee"]),
    ("least_experience", ["cyd", "Ben", "Ada", "Dee"]), ("'; drop table", ["Dee", "cyd", "Ben", "Ada"])])
def test_sorting(c, sort, expected):
    assert shown(c, sort=sort) == expected
    if sort in SORTS[1:]:                                  # otherwise a search ranks by keyword hits
        assert shown(c, sort=sort, q="python") == expected


@pytest.mark.parametrize("args", [{"min_years": "abc"}, {"min_years": "-1"}, {"max_years": "81"}, {"min_years": "nan"},
                                  {"max_years": "inf"}, {"min_years": "5", "max_years": "2"}])
def test_bad_years_are_refused_with_a_reason_and_no_results(c, args):
    r = c.get(LIB, query_string={"title": "engineer", **args})
    page = r.get_data(as_text=True)
    assert r.status_code == 400 and 'role="alert"' in page and "ears " in page and names(page) == []
    assert 'value="engineer"' in page                                                   # the form keeps its values


def test_the_form_shows_what_is_applied_and_can_be_cleared(c, store):
    store.add_tag("r0", "Shortlist")
    page = c.get(LIB, query_string={"title": '"><script>x', "sort": "name", "tag": "shortlist"}).get_data(as_text=True)
    assert "<script>x" not in page and '<option value="name" selected>' in page and "checked" in page
    assert f'<a class="btn btn-secondary" href="{LIB}">Clear all</a>' in page
    assert "Clear" not in c.get(LIB).get_data(as_text=True)


def test_a_search_puts_people_with_that_name_first(app, store):
    """A resume that mentioned a name often came before the person."""
    store.add_resume(Resume(candidate_name="Eve Synth", text="ada ada ada ada", id="e0"))
    c = as_role(app.test_client(), "recruiter")
    assert shown(c, q="ada") == ["Ada", "Eve"] and shown(c, q="synth ada") == ["Ada", "Eve"]
    assert shown(c, q="ada", sort="newest")[0] == "Eve"                          # a chosen order is kept


def test_each_result_says_why_it_was_found_unless_its_row_shows_it(c, store):
    store.add_resume(Resume(candidate_name="Eve Synth", headline="Racer", skills=[f"S{i}" for i in range(9)], id="e0",
                            text="intro " * 40 + "led the <b>Zebra</b>\n\n programme " + "outro " * 40 + "zebra S8"))
    page = c.get(LIB, query_string={"q": "zebra"}).get_data(as_text=True)
    line, = re.findall(r'class="rr-excerpt[^>]*>(.*?)</p>', page)
    assert "led the &lt;b&gt;<mark>Zebra</mark>&lt;/b&gt; programme" in line and "…intro" in line and line.endswith("outro…") and len(line) < 400
    assert "rr-excerpt" in c.get(LIB, query_string={"q": "s8 racer"}).get_data(as_text=True)          # a skill the row leaves out
    for q in ("racer", "eve s1", ""):
        assert "rr-excerpt" not in c.get(LIB, query_string={"q": q}).get_data(as_text=True)


def test_applied_filters_are_listed_and_each_can_be_removed(c, store):
    store.add_tag("r0", "Top"), store.add_tag("r0", "Remote")
    url = LIB + "?q=ada&location=port&skills=python,+postgres&min_years=2&tag=Top&tag=Remote&sort=name&compare=r1&page=1"
    page = c.get(url).get_data(as_text=True)
    found = {label: href.replace("&amp;", "&") for href, label in
             re.findall(r'<a href="([^"]+)"><span class="visually-hidden">Remove filter </span>([^<]+)<', page)}
    assert list(found) == ["Location: port", "Minimum years: 2", "Skill: python", "Skill: postgres", "Tag: Top", "Tag: Remote"]
    for label, gone in (("Location: port", "location="), ("Skill: python", "python"), ("Tag: Top", "tag=Top")):
        href = found[label]
        assert gone not in href and all(part in href for part in ("q=ada", "min_years=2", "postgres", "tag=Remote", "sort=name", "compare=r1"))
        assert names(c.get(href).get_data(as_text=True)) == ["Ada"]
    assert "Remove filter" not in c.get(LIB + "?q=ada&sort=name").get_data(as_text=True)
    assert '<details class="disclosure rec-filters" >' in page                              # closed, so the results are in view
    assert '<details class="disclosure rec-filters" open>' in c.get(LIB + "?min_years=x").get_data(as_text=True)


def test_orders_are_offered_once_and_not_called_a_match(c):
    def options(**args):
        page = c.get(LIB, query_string=args).get_data(as_text=True)
        assert "Best match" not in page
        return re.findall(r'<option value="(\w*)" (selected)?>([^<]+)', page[page.index('id="sort"'):])
    assert options()[0] == ("", "selected", "Newest first") and len(options()) == len(SORTS) - 1
    assert options(sort="newest")[0] == ("newest", "selected", "Newest first")
    assert options(q="ada")[:2] == [("", "selected", "Name matches first"), ("newest", "", "Newest first")]


@pytest.mark.parametrize("sort", SORTS)
def test_paging_reaches_every_filtered_match_once_and_keeps_the_filters(app, store, sort):
    db = store._read()
    for i in range(120):
        db["resumes"].append(Resume(candidate_name=f"P{i % 7} Synth", text="x", headline="Paged", id=f"p{i:03}",
                                    years_experience=i % 5, uploaded_at="2026-01-01T00:00:00+00:00").to_dict())
        if i % 2:
            db["resume_tags"].append({"resume_id": f"p{i:03}", "tag": "Odd", "created_at": ""})
    store._write(db)
    c, url, seen = as_role(app.test_client(), "recruiter"), LIB + f"?title=paged&tag=Odd&max_years=4&sort={sort}", []
    for _ in range(2):
        page = c.get(url).get_data(as_text=True)
        assert "60 resumes matching your filters" in page
        seen += re.findall(r"/recruiter/resumes/(p\d+)", page)
        nxt = re.search(r'rel="next" href="([^"]+)"', page)
        url = nxt and nxt.group(1).replace("&amp;", "&")
    assert url is None and len(seen) == 60 and len(set(seen)) == 60


def test_back_to_library_returns_to_the_same_list_even_after_a_change(c, store):
    store.add_tag("r0", "Shortlist")
    link = re.search(r'class="rec-name stretched" href="([^"]+)"',
                     c.get(LIB + "?location=port&tag=Shortlist&sort=name").get_data(as_text=True)).group(1).replace("&amp;", "&")
    r = c.post(link.replace("?", "/notes?"), data={"body": "hello"}, follow_redirects=True)
    back = re.search(r'class="rec-back"><a href="([^"]+)"', r.get_data(as_text=True)).group(1)
    assert all(part in back for part in ("location=port", "tag=Shortlist", "sort=name"))


def test_twenty_tags_are_applied_and_twenty_one_are_refused(c, store):
    tags = [f"T{i:02}" for i in range(MAX_TAGS + 1)]
    for t in tags[:MAX_TAGS]:
        store.add_tag("r0", t)
    store.add_tag("r1", tags[-1])
    assert "20 at most" in c.get(LIB).get_data(as_text=True)
    assert shown(c, tag=tags[:MAX_TAGS]) == ["Ada"]
    assert shown(c, tag=tags[1:]) == []                                       # the last one counts too
    assert shown(c, tag=tags[:MAX_TAGS] + ["t00", " T01 ", "\uff3402"]) == ["Ada"]    # repeats are one selection
    r = c.get(LIB, query_string={"tag": tags})
    page = r.get_data(as_text=True)
    assert r.status_code == 400 and "Choose at most 20 tags. 21 are ticked." in page and names(page) == []
    assert page.count(" checked>") == 21                                      # nothing is silently unticked


@pytest.mark.parametrize("field", ["title", "location", "skills"])
def test_a_long_filter_is_refused_instead_of_cut(c, field):
    value = ("Python," * MAX_QUERY)[:MAX_QUERY - 1] + "x"
    assert c.get(LIB, query_string={field: value}).status_code == 200
    r = c.get(LIB, query_string={field: value + "y"})
    page = r.get_data(as_text=True)
    assert r.status_code == 400 and "at most 200 characters" in page and names(page) == [] and value + "y" in page


@pytest.mark.parametrize("matches,page,rows", [(1, 1, 1), (51, 2, 1), (51, 9, 1)])
def test_a_deletion_during_the_request_keeps_count_page_and_rows_consistent(c, store, monkeypatch, matches, page, rows):
    for i in range(matches):
        store.add_resume(Resume(candidate_name="Eve Synth", headline="Racer", text="x", id=f"e{i:02}"))
    original, deleted = store._matching, []

    def then_delete(*args, **kwargs):                # another recruiter deletes right after the first read
        found = original(*args, **kwargs)
        if not deleted:
            deleted.append("e00")
            store.delete_resume("e00")
        return found
    monkeypatch.setattr(store, "_matching", then_delete)
    html = c.get(LIB, query_string={"title": "racer", "page": page}).get_data(as_text=True)
    assert deleted and f"{matches} resume" in html and len(names(html)) == rows and "No resumes match" not in html
    assert ("51–51" in html) == (matches == 51)


# ---- tags ------------------------------------------------------------------------------------------------------

def add_tag(c, tag, rid="r0"):
    return c.post(f"/recruiter/resumes/{rid}/tags", data={"tag": tag})


def test_tags_are_added_filtered_and_removed(c, store):
    assert add_tag(c, "  Top   pick ").status_code == 302 and add_tag(c, "TOP PICK", "r1").status_code == 302
    assert store.list_tags() == ["Top pick"]                          # one spelling across candidates
    add_tag(c, "Remote", "r1")
    assert shown(c, tag="top pick") == ["Ben", "Ada"] and shown(c, tag=["Top pick", "remote"]) == ["Ben"]
    assert shown(c, tag="Top pick", title="senior") == ["Ada"] and shown(c, tag="gone") == []
    assert c.post("/recruiter/resumes/r1/tags/remove", data={"tag": "remote"}).status_code == 302
    assert store.get_tags(["r0", "r1", "r2"]) == {"r0": ["Top pick"], "r1": ["Top pick"], "r2": []}
    assert store.list_tags() == ["Top pick"]                          # an unused tag disappears
    assert c.post("/recruiter/resumes/r1/tags/remove", data={"tag": "remote"}).status_code == 404


@pytest.mark.parametrize("tag,why", [("", "Enter a tag"), ("  ", "Enter a tag"), ("x" * (MAX_TAG + 1), "too long"),
                                     ("top\u200bpick", "shown"), ("a\x00b", "shown"), ("Existing", "already has"),
                                     ("eXISTING ", "already has"), ("\uff25xisting", "already has")])
def test_bad_and_duplicate_tags_are_refused(c, store, tag, why):
    add_tag(c, "Existing")
    r = add_tag(c, tag)
    assert r.status_code == 400 and why in r.get_data(as_text=True) and store.get_tags(["r0"])["r0"] == ["Existing"]


def test_a_candidate_has_a_limited_number_of_tags(c, store):
    for i in range(MAX_TAGS):
        assert add_tag(c, f"t{i}").status_code == 302
    r = add_tag(c, "one more")
    assert r.status_code == 400 and "at most" in r.get_data(as_text=True) and len(store.get_tags(["r0"])["r0"]) == MAX_TAGS


# ---- notes -----------------------------------------------------------------------------------------------------

NOTES = "/recruiter/resumes/r0/notes"


def test_notes_are_created_edited_and_deleted(c, store):
    assert c.post(NOTES, data={"body": " First\r\nline "}).status_code == 302
    note = store.list_notes("r0")[0]
    assert (note.body, note.author, note.updated_at) == ("First\nline", "", "") and note.created_at.startswith("20")
    assert c.post(f"{NOTES}/{note.id}", data={"body": "Changed"}).status_code == 302
    edited = store.list_notes("r0")[0]
    assert edited.body == "Changed" and edited.created_at == note.created_at and edited.updated_at > note.created_at
    c.post(NOTES, data={"body": "Second"})
    assert [n.body for n in store.list_notes("r0")] == ["Second", "Changed"]
    page = c.get("/recruiter/resumes/r0").get_data(as_text=True)
    assert "edited" in page and "Author not recorded" in page and "Preview mode has no sign-in" in page
    assert c.post(f"{NOTES}/{note.id}/delete").status_code == 302
    assert [n.body for n in store.list_notes("r0")] == ["Second"]


def test_bad_notes_are_refused_and_the_text_is_kept(c, store):
    kept = store.add_note("r0", "Original")
    for url in (NOTES, f"{NOTES}/{kept.id}"):
        assert c.post(url, data={"body": " \r\n "}).status_code == 400
        r = c.post(url, data={"body": "long" * MAX_NOTE})
        assert r.status_code == 400 and "too long" in r.get_data(as_text=True) and "longlong" in r.get_data(as_text=True)
    assert [n.body for n in store.list_notes("r0")] == ["Original"]


def test_notes_and_tags_are_escaped(c):
    c.post(NOTES, data={"body": "<script>alert(1)</script></textarea>"})
    add_tag(c, "<b>'\"x")
    for path in ("/recruiter/resumes/r0", LIB):
        page = c.get(path).get_data(as_text=True)
        assert "<script>alert" not in page and "<b>'" not in page and "&lt;b&gt;" in page


def test_a_note_is_only_reachable_through_its_own_resume(c, store):
    note = store.add_note("r0", "Original")
    for url in (f"/recruiter/resumes/r1/notes/{note.id}", f"{NOTES}/nope", "/recruiter/resumes/nope/notes"):
        assert c.post(url, data={"body": "x"}).status_code == 404
    assert c.post(f"/recruiter/resumes/r1/notes/{note.id}/delete").status_code == 404
    assert add_tag(c, "x", "nope").status_code == 404
    assert [n.body for n in store.list_notes("r0")] == ["Original"]
    for call in (lambda: store.add_note("nope", "x"), lambda: store.add_tag("nope", "x"), lambda: store.delete_note("r1", note.id)):
        with pytest.raises(NotFound):
            call()


# ---- who, how long, and where it goes --------------------------------------------------------------------------

def test_only_recruiters_and_admins_can_change_tags_and_notes(app, store):
    note = store.add_note("r0", "Original")
    store.add_tag("r0", "Keep")
    calls = [("tags", {"tag": "x"}), ("tags/remove", {"tag": "Keep"}), ("notes", {"body": "x"}), (f"notes/{note.id}", {"body": "x"}),
             (f"notes/{note.id}/delete", {})]
    uploader = as_role(app.test_client(), "uploader")
    assert [uploader.post(f"/recruiter/resumes/r0/{p}", data=d).status_code for p, d in calls] == [403] * 5
    assert uploader.get(LIB + "?tag=Keep").status_code == 403
    assert store.get_tags(["r0"])["r0"] == ["Keep"] and [n.body for n in store.list_notes("r0")] == ["Original"]
    assert add_tag(as_role(app.test_client(), "admin"), "By admin").status_code == 302


def test_changes_need_a_csrf_token_and_a_get_changes_nothing(tmp_path):
    app = make_app(tmp_path, CSRF_ENABLED=True)
    store = app.extensions["resumedb_store"]
    store.add_resume(Resume(candidate_name="Ada Synth", text="x", id="r0"))
    note = store.add_note("r0", "Original")
    c = app.test_client()
    for path in ("tags", "tags/remove", "notes", f"notes/{note.id}", f"notes/{note.id}/delete"):
        url = "/recruiter/resumes/r0/" + path
        assert c.post(url, data={"tag": "x", "body": "x"}).status_code == 400 and c.get(url).status_code == 405
    assert store.list_tags() == [] and [n.body for n in store.list_notes("r0")] == ["Original"]


def test_a_verified_identity_is_recorded_as_author_and_editor(tmp_path):
    who = {"subject": "user-1", "role": "recruiter"}
    app = make_app(tmp_path, RESUMEDB_IDENTITY=lambda request: dict(who))
    store = app.extensions["resumedb_store"]
    store.add_resume(Resume(candidate_name="Ada Synth", text="x", id="r0"))
    c = app.test_client()
    c.post(NOTES, data={"body": "Mine", "author": "someone-else"})
    note = store.list_notes("r0")[0]
    who["subject"] = "user-2"
    c.post(f"{NOTES}/{note.id}", data={"body": "Ours"})
    note = store.list_notes("r0")[0]
    assert (note.author, note.updated_by) == ("user-1", "user-2")
    page = c.get("/recruiter/resumes/r0").get_data(as_text=True)
    assert "user-1" in page and "by user-2" in page and "Preview mode has no sign-in" not in page


def test_tags_and_notes_survive_a_restart_and_go_with_the_resume(tmp_path, app, store, c):
    add_tag(c, "Keep")
    add_tag(c, "Keep", "r1")
    c.post(NOTES, data={"body": "Remember"})
    again = MockStore(str(tmp_path), seed=False)
    assert again.get_tags(["r0"])["r0"] == ["Keep"] and again.list_notes("r0")[0].body == "Remember"
    assert c.post("/recruiter/resumes/r0/delete").status_code == 302
    raw = open(os.path.join(str(tmp_path), "mockdb.json")).read()
    assert "Remember" not in raw and json.loads(raw)["resume_notes"] == []
    assert [t["resume_id"] for t in json.loads(raw)["resume_tags"]] == ["r1"]


def test_a_database_from_before_this_feature_still_works(tmp_path):
    record = Resume(candidate_name="Ada Synth", text="x", id="r0").to_dict()
    (tmp_path / "mockdb.json").write_text(json.dumps({"people": [], "resumes": [record]}))
    c = as_role(make_app(tmp_path).test_client(), "recruiter")
    assert shown(c) == ["Ada"] and c.get("/recruiter/resumes/r0").status_code == 200
    assert add_tag(c, "New").status_code == 302 and shown(c, tag="New") == ["Ada"]


def test_no_engine_receives_tags_or_notes_and_they_do_not_change_results(tmp_path, app, store, c):
    def results():
        Recorder.requests = []
        app.config["MATCH_ENGINE"] = Recorder()
        c.post("/recruiter/match/", data={"job_text": "Backend Engineer\nRequirements\n- Python\n"})
        app.config["MATCH_ENGINE"] = "builtin"
        page = c.post("/recruiter/match/", data={"job_text": "Backend Engineer\nRequirements\n- Python\n"}).get_data(as_text=True)
        return repr(Recorder.requests), without_save_token(page)
    before = results()
    add_tag(c, "Zebrafish")
    c.post(NOTES, data={"body": "Zebrafish expert in Kubernetes"})
    after = results()
    assert "Python" in after[0] and after == before and "Zebrafish" not in "".join(after)
    assert "Zebrafish" not in json.dumps([r.to_dict() for r in store.list_resumes()])


def test_store_filters_and_counts_agree(store):
    for f in (ResumeFilters(), ResumeFilters(min_years=3), ResumeFilters(title="ENGINEER"), ResumeFilters(skills=(("sql",),))):
        for q in ("", "python"):
            assert store.count_resumes(q, f) == len(store.search_resumes(q, filters=f))
