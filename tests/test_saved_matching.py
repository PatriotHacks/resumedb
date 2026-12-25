"""Saved jobs and matching history. All data is synthetic."""
import html
import json
import re
import threading

import pytest
from itsdangerous import URLSafeTimedSerializer

from app import create_app
from app.data import NotFound, ResultDeleted
from app.data.mock_store import MockStore
from app.data.models import Resume, SavedCandidate, SavedJob, SavedMatch
from app.services.matching import ai, keep_erasable
from app.validation import MAX_JOB_CHARS, MAX_JOB_TITLE
from app.views import matching
from tests.conftest import as_role
from tests.engines import LabelLeak, Recorder, SkillCountEngine

MATCH, JOBS, HISTORY = "/recruiter/match/", "/recruiter/match/jobs", "/recruiter/match/history"
JOB_TEXT = "Backend Engineer\nMust have: Python, Docker"


def make_app(path, **config):
    return create_app({"TESTING": True, "SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(path), "RESUMEDB_SEED": False, **config})


@pytest.fixture(autouse=True)
def _no_ai(monkeypatch):
    monkeypatch.setenv("RESUMEDB_AI_ENABLED", "false")


@pytest.fixture
def app(tmp_path):
    app = make_app(tmp_path)
    store = app.extensions["resumedb_store"]
    store.add_resume(Resume(candidate_name="Ada Synth", headline="Backend Engineer", skills=["Python", "Docker"], id="ada",
                            text="Ada Synth\nEXPERIENCE\nBuilt quokka pipelines with Python and Docker"))
    store.add_resume(Resume(candidate_name="Bo Synth", headline="Engineer", skills=["Python"], id="bo", text="Bo Synth\nWrote Python tools"))
    return app


@pytest.fixture
def store(app):
    return app.extensions["resumedb_store"]


@pytest.fixture
def c(app):
    return as_role(app.test_client(), "recruiter")


def text(resp):
    return html.unescape(resp.get_data(as_text=True))


def token(page):
    return re.search(r'name="result" value="([^"]+)"', page).group(1)


def run(c, job_text=JOB_TEXT, **form):
    return text(c.post(MATCH, data={"job_text": job_text, **form}))


def save(c, page):
    """Press "Save this result" on a results page; the path of the saved result."""
    r = c.post(HISTORY, data={"result": token(page)})
    assert r.status_code == 302
    return r.location


def raw(store):
    return open(store.db_path, encoding="utf-8").read()


# ---- saved jobs ------------------------------------------------------------------------------------------------

def test_jobs_are_created_viewed_edited_and_deleted(c, store):
    assert "No saved jobs yet" in text(c.get(JOBS))
    r = c.post(JOBS + "/new", data={"title": "  Backend   role ", "description": JOB_TEXT.replace("\n", "\r\n") + "\r\n"}, follow_redirects=True)
    assert "Backend role" in text(r) and "Must have: Python, Docker" in text(r)
    job = store.job_page("", 1, 9)[0][0]
    assert (job.title, job.description, job.updated_at, job.created_by) == ("Backend role", JOB_TEXT, "", "") and job.created_at
    assert JOB_TEXT in text(c.get(f"{JOBS}/{job.id}/edit"))
    assert c.post(f"{JOBS}/{job.id}/edit", data={"title": "New title", "description": "Go developer"}).status_code == 302
    edited = store.get_job(job.id)
    assert (edited.title, edited.description, edited.created_at) == ("New title", "Go developer", job.created_at)
    assert edited.updated_at > job.created_at and "edited" in text(c.get(f"{JOBS}/{job.id}"))
    assert "Deleted the job" in text(c.post(f"{JOBS}/{job.id}/delete", follow_redirects=True))
    assert store.job_page("", 1, 9) == ([], 0, 1)
    for r in (c.get(f"{JOBS}/{job.id}"), c.get(f"{JOBS}/{job.id}/edit"), c.post(f"{JOBS}/{job.id}/edit", data={}),
              c.post(f"{JOBS}/{job.id}/delete"), c.get(MATCH, query_string={"job": job.id})):
        assert r.status_code == 404


@pytest.mark.parametrize("title, description, message", [
    ("", JOB_TEXT, "Enter a job title"),
    ("x" * (MAX_JOB_TITLE + 1), JOB_TEXT, "too long (max 120"),
    ("Zero\u200bwidth", JOB_TEXT, "can't be shown"),
    ("Title", " \n ", "Paste the job description"),
    ("Title", "[1] https://example.com/jobs", "no readable job description"),
    ("Title", "x" * (MAX_JOB_CHARS + 1), "too long (200,001"),
])
def test_invalid_jobs_are_refused_and_the_input_kept(c, store, title, description, message):
    good = store.add_job(SavedJob("Good", JOB_TEXT))
    for url in (JOBS + "/new", f"{JOBS}/{good.id}/edit"):
        r = c.post(url, data={"title": title, "description": description}, content_type="multipart/form-data")
        assert r.status_code == 400 and message in text(r) and 'role="alert"' in text(r)
        assert f'value="{title}"' in text(r) and description.strip() in text(r)
    assert store.job_page("", 1, 9)[1] == 1 and store.get_job(good.id) == good


def test_the_longest_job_text_fits_in_any_script(c, store):
    longest = ("Python " + "職" * MAX_JOB_CHARS)[:MAX_JOB_CHARS]
    assert c.post(JOBS + "/new", data={"title": "Long", "description": longest}).status_code == 302       # 9 bytes per character
    assert store.job_page("", 1, 1)[0][0].description == longest


def test_a_saved_job_is_reused_for_matching(c, store):
    job = store.add_job(SavedJob("Backend role", JOB_TEXT))
    page = text(c.get(MATCH, query_string={"job": job.id}))
    assert JOB_TEXT in page and "Using the saved job" in page
    path = save(c, run(c, JOB_TEXT.replace("\n", "\r\n"), job=job.id))
    saved = store.get_saved_match(path.rsplit("/", 1)[1])
    assert (saved.job_id, saved.title) == (job.id, "Backend role") and f"{JOBS}/{job.id}" in text(c.get(path))
    # Edited before matching: the result is not that job's, and the job itself is untouched.
    page = run(c, JOB_TEXT + ", AWS", job=job.id)
    assert "Using the saved job" not in page
    other = store.get_saved_match(save(c, page).rsplit("/", 1)[1])
    assert other.job_id == "" and other.title == "Backend Engineer" and store.get_job(job.id) == job


# ---- saving results --------------------------------------------------------------------------------------------

def test_nothing_is_kept_until_a_result_is_saved(c, store):
    before = raw(store)
    page = run(c)
    assert "Current result, not saved" in page and raw(store) == before
    assert "No saved results yet" in text(c.get(HISTORY))
    assert "Save this result" not in text(c.get(MATCH)) and "Save this result" not in run(c, "")


def test_a_saved_result_records_what_was_shown(c, store):
    page = run(c)
    saved = store.get_saved_match(save(c, page).rsplit("/", 1)[1])
    assert (saved.engine_id, saved.engine_label, saved.method, saved.considered) == ("builtin", "Built-in matcher", "Rule-based", 2)
    assert saved.engine_version and saved.matched_at <= saved.saved_at and saved.saved_by == ""
    ada, bo = saved.candidates
    assert (ada.resume_id, ada.rank, bo.resume_id, bo.rank) == ("ada", 1, "bo", 2)
    assert "Docker" in [m["requirement"] for m in bo.missing] and "Python" in [m["requirement"] for m in bo.met]
    assert {"label": "Docker", "importance": "must", "weight": 3.0} in saved.criteria
    past = text(c.get(f"{HISTORY}/{saved.id}"))
    for shown in (f"{ada.display_score}%", f"{bo.display_score}%", *(m["detail"] for m in ada.met)):
        assert shown in page and shown in past
    assert "Past result from" in past and "not a current ranking" in past and "Current result, not saved" not in past
    assert "Ada Synth" in past and "Ada Synth" not in json.dumps(saved.to_dict())          # names are looked up, never copied


def test_a_saved_result_does_not_change_with_the_library_or_the_job(c, store):
    job = store.add_job(SavedJob("Backend role", JOB_TEXT))
    path = save(c, run(c, job=job.id))
    before = store.get_saved_match(path.rsplit("/", 1)[1])
    store.add_resume(Resume(candidate_name="Cy Synth", skills=["Python", "Docker"], text="Python Docker", id="cy"))
    store.update_job(job.id, "Other title", "Accountant")
    assert store.get_saved_match(before.id) == before
    page = text(c.get(path))
    assert "The saved job was edited after this result" in page and "Backend role" in page and "Cy Synth" not in page


def test_a_result_that_was_changed_or_is_too_old_is_not_saved(app, c, store, monkeypatch):
    good = token(run(c))
    with app.test_request_context():
        signer = matching._signer()
        payload = signer.loads(good)
        payload["candidates"][0]["display_score"] = "100"
        forged = URLSafeTimedSerializer("guess", salt=signer.salt).dumps(payload)
        other_use = URLSafeTimedSerializer("t", salt="something else").dumps(payload)
        other_version = signer.dumps({"title": "x"})
    for bad in ("", "junk", good[:-2], good[1:], forged, other_use, other_version):
        r = c.post(HISTORY, data={"result": bad}, follow_redirects=True)
        assert "can't be saved any more" in text(r)
    monkeypatch.setattr(matching, "SAVE_WITHIN", -1)
    assert "can't be saved any more" in text(c.post(HISTORY, data={"result": good}, follow_redirects=True))
    assert store.saved_match_page("", 1, 9)[1] == 0


def test_saving_twice_stores_one_result(c, store):
    page = run(c)
    assert save(c, page) == save(c, page) and store.saved_match_page("", 1, 9)[1] == 1
    save(c, run(c))
    assert store.saved_match_page("", 1, 9)[1] == 2                          # a new run is a new result


def test_contact_details_in_the_job_text_are_not_kept(c, store):
    saved = store.get_saved_match(save(c, run(c, JOB_TEXT + "\nContact hiring.synth@example.com or (555) 010-4477")).rsplit("/", 1)[1])
    assert "Python" in saved.job_text and "hiring.synth" not in raw(store) and "010-4477" not in raw(store)


def test_job_text_that_still_looks_personal_is_not_kept(c, store, monkeypatch):
    page = run(c)
    monkeypatch.setattr(matching, "sanitise_job_text", lambda t: (t, ["name"]))
    path = save(c, page)
    assert store.get_saved_match(path.rsplit("/", 1)[1]).job_text == "" and "may have contained personal details" in text(c.get(path))


def test_a_replacement_engine_is_named_and_its_own_notes_are_not_kept(app, c, store):
    app.config["MATCH_ENGINE"] = SkillCountEngine()
    path = save(c, run(c))
    saved = store.get_saved_match(path.rsplit("/", 1)[1])
    assert (saved.engine_id, saved.engine_label, saved.engine_version, saved.method) == ("skill-count", "Skill counter", "9.9", "Replacement engine")
    assert [x.display_score for x in saved.candidates] == ["40", "20"] and saved.title == "Backend Engineer"
    assert "demo engine" not in raw(store) and "Counts skills." not in raw(store)
    assert "Skill counter" in text(c.get(path)) and "Skill counter" in text(c.get(HISTORY))


def test_scores_on_different_scales_stay_in_separate_groups(c, store):
    def one(rank, group):
        return SavedCandidate(rank=rank, display_score="50", meter_value=50, resume_id="ada", group=group, group_note=f"About {group}")
    m = store.add_saved_match(SavedMatch("Mixed", candidates=[one(1, "Scored by AI"), one(2, "Scored by the rules")]))
    page = text(c.get(f"{HISTORY}/{m.id}"))
    assert "About Scored by AI" in page and "About Scored by the rules" in page and '<ol class="match-list" start="2"' in page


def test_engines_never_receive_saved_jobs_or_results(app, c, store):
    app.config["MATCH_ENGINE"] = Recorder()

    def requests():
        Recorder.requests = []
        run(c)
        return repr(Recorder.requests)
    before = requests()
    job = store.add_job(SavedJob("Zebrafish title", JOB_TEXT))
    save(c, run(c, job=job.id))
    assert "Python" in before and requests() == before
    run(c, job=job.id)
    assert "Zebrafish" not in repr(Recorder.requests)


# ---- deleting --------------------------------------------------------------------------------------------------

def test_deleting_a_resume_erases_it_from_saved_results(c, store):
    path = save(c, run(c))
    match_id = path.rsplit("/", 1)[1]
    score = store.get_saved_match(match_id).candidates[0].display_score
    assert "quokka" in raw(store)
    c.post("/recruiter/resumes/ada/delete", follow_redirects=True)          # shows the "Deleted" message
    ada, bo = store.get_saved_match(match_id).candidates
    assert (ada.resume_id, ada.met, ada.missing, ada.note, ada.display_score, ada.rank) == ("", [], [], "", score, 1)
    assert bo.resume_id == "bo" and bo.met
    assert not any(x in raw(store) for x in ('"ada"', "Ada Synth", "quokka"))
    page = text(c.get(path))
    assert "Deleted candidate" in page and "Ada Synth" not in page and "/recruiter/resumes/ada" not in page and "Bo Synth" in page


def test_a_resume_or_job_deleted_before_saving_stays_deleted(c, store):
    job = store.add_job(SavedJob("Backend role", JOB_TEXT))
    page = run(c, job=job.id)
    store.delete_resume("ada")
    store.delete_job(job.id)
    path = save(c, page)
    saved = store.get_saved_match(path.rsplit("/", 1)[1])
    assert saved.job_id == "" and saved.candidates[0].resume_id == "" and saved.candidates[0].met == []
    assert '"ada"' not in raw(store) and "quokka" not in raw(store) and c.get(path).status_code == 200


def test_deleting_a_job_keeps_its_results(c, store):
    job = store.add_job(SavedJob("Backend role", JOB_TEXT))
    path = save(c, run(c, job=job.id))
    c.post(f"{JOBS}/{job.id}/delete")
    page = text(c.get(path))
    assert "Backend role" in page and "or the job was deleted" in page and JOB_TEXT in page and job.id not in page


def test_saved_results_can_be_deleted(c, store):
    job = store.add_job(SavedJob("Backend role", JOB_TEXT))
    path, kept = save(c, run(c, job=job.id)), save(c, run(c))
    assert "Deleted the saved result" in text(c.post(path + "/delete", follow_redirects=True))
    assert c.get(path).status_code == 404 and c.post(path + "/delete").status_code == 404
    assert c.get(kept).status_code == 200 and store.get_job(job.id) == job and len(store.list_resumes()) == 2


def test_a_deleted_result_cannot_be_saved_again(c, store, tmp_path):
    page = run(c)
    path = save(c, page)
    assert save(c, page) == path                               # still harmless before the delete
    c.post(path + "/delete")
    for _ in range(2):
        r = c.post(HISTORY, data={"result": token(page)}, follow_redirects=True)
        assert "saved and then deleted" in text(r) and 'role="alert"' in text(r)
    assert c.get(path).status_code == 404 and store.saved_match_page("", 1, 9)[1] == 0
    match_id = path.rsplit("/", 1)[1]
    assert json.loads(raw(store))["deleted_matches"] == [match_id] and "quokka" not in raw(store).split('"saved_matches"')[1]
    with pytest.raises(ResultDeleted):                          # also after a restart
        MockStore(str(tmp_path), seed=False).add_saved_match(SavedMatch("x", id=match_id))
    assert save(c, run(c)) != path                              # a new run is a new result


def test_saves_racing_a_delete_never_bring_the_result_back(store):
    for i in range(15):
        match = store.add_saved_match(SavedMatch("Role", id=f"m{i}"))
        start, returned = threading.Barrier(5), []

        def save_again():
            start.wait()
            try:
                returned.append(store.add_saved_match(match).id)
            except ResultDeleted:
                pass

        def delete():
            start.wait()
            store.delete_saved_match(match.id)
        threads = [threading.Thread(target=t) for t in (save_again, save_again, delete, save_again, save_again)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert set(returned) <= {match.id} and store.saved_match_page("", 1, 9)[1] == 0


@pytest.mark.parametrize("delete_first", [True, False])
@pytest.mark.parametrize("ranked", [True, False])
def test_labels_an_engine_took_from_a_resume_do_not_outlive_it(app, c, store, delete_first, ranked):
    """The phrase is in the criteria, the score badge and every candidate's explanation, whoever's resume it was."""
    store.add_resume(Resume(candidate_name="Cy Synth", id="cy", text="Python folio-heron", skills=["Python", "Docker"] if ranked else []))
    app.config["MATCH_ENGINE"] = LabelLeak()
    page = run(c)
    assert "folio-heron" in page and "Checks folio-heron" in page                    # the current result shows the engine's words
    if delete_first:
        store.delete_resume("cy")
    path = save(c, page)
    if not delete_first:
        store.delete_resume("cy")
    past = text(c.get(path))
    assert "folio-heron" not in raw(store) and "folio-heron" not in past
    saved = store.get_saved_match(path.rsplit("/", 1)[1])
    assert {x.source_label for x in saved.candidates} == {"Scored by Leaky labels"} and "Scored by Leaky labels" in past
    assert [x.resume_id for x in saved.candidates] == ["ada", "", "bo"] if ranked else ["ada", "bo"]
    # What stays of the explanations: the verdicts, on requirements the job names.
    bo = saved.candidates[-1]
    assert bo.met == [{"requirement": "Python", "detail": "", "importance": "must", "partial": True}] and bo.note == ""
    assert [(m["requirement"], m["detail"], m["importance"]) for m in bo.missing] == [("Other requirement", "", "nice"), ("Docker", "", "must")]
    assert "not what Leaky labels wrote" in past and "don't quote the job description" in past and 'aria-label="Requirements partly met"' in past


def test_words_from_a_candidates_own_resume_cannot_carry_a_label(app, c, store):
    """The phrase is also in Bo's resume, so it can't be told whose it is."""
    store.add_resume(Resume(candidate_name="Cy Synth", id="cy", text="Python folio-heron", skills=["Python", "Docker"]))
    store.add_resume(Resume(candidate_name="Di Synth", id="di", text="Python folio-heron", skills=["Python"]))
    app.config["MATCH_ENGINE"] = LabelLeak()
    path = save(c, run(c))
    store.delete_resume("cy")
    assert "folio-heron" not in raw(store).split('"saved_matches"')[1] and "folio-heron" not in text(c.get(path))


@pytest.mark.parametrize("delete_first", [True, False])
def test_what_the_ai_wrote_about_one_candidate_is_not_kept_under_another(c, store, monkeypatch, delete_first):
    monkeypatch.setenv("RESUMEDB_AI_ENABLED", "true")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")

    def answer(system, user, schema, **kw):                     # both resumes are in one request; no network
        if schema is ai.ASSESS_SCHEMA:
            ids = re.findall(r'"id": "([^"]+)"', user)
            return {"candidates": [{"label": label, "assessments": [
                {"id": i, "credit": 0.5, "evidence": "less than the quokka builder"} for i in ids]} for label in ("C1", "C2")]}
        return {"title": "", "must_have_skills": ["Python", "Docker"], "nice_to_have_skills": [], "min_years": 0, "years_required": False,
                "education_level": "none", "education_required": False, "certifications": [], "other_must_have": [], "other_nice_to_have": []}
    monkeypatch.setattr(ai, "call_json", answer)
    page = run(c)
    assert "less than the quokka builder" in page and "written explanations are not kept" in page
    if delete_first:
        store.delete_resume("ada")
    path = save(c, page)
    if not delete_first:
        store.delete_resume("ada")
    assert "quokka" not in raw(store) and "quokka" not in text(c.get(path)) and "not what the AI wrote" in text(c.get(path))
    saved = store.get_saved_match(path.rsplit("/", 1)[1])
    bo = next(x for x in saved.candidates if x.resume_id == "bo")
    assert saved.method.startswith("AI-assisted") and bo.source_label == "Scored by AI" and bo.display_score == "50"
    assert {(m["requirement"], m["partial"]) for m in bo.met} == {("Python", True), ("Docker", True)}


def test_weights_and_fractional_scores_are_kept_as_shown(app, c, store):
    store.add_resume(Resume(candidate_name="Cy Synth", id="cy", text="Python folio-heron", skills=["Python", "Docker"]))
    app.config["MATCH_ENGINE"] = LabelLeak()
    page = run(c)
    path = save(c, page)
    app.config["MATCH_ENGINE"] = "builtin"                      # reopening asks no engine
    saved, past = store.get_saved_match(path.rsplit("/", 1)[1]), text(c.get(path))
    assert saved.criteria == [{"label": "Python", "importance": "must", "weight": 12.5}] and saved.candidates[0].display_score == "39.25"
    for shown in ("weight 12.5", "39.25%"):
        assert shown in page and shown in past
    rules = store.get_saved_match(save(c, run(c)).rsplit("/", 1)[1])
    assert {"label": "Docker", "importance": "must", "weight": 3.0} in rules.criteria


def test_only_labels_that_quote_the_job_are_kept():
    labels = {"PostgreSQL": True, "(C++)": True, "5+ years of experience": True, "REST APIs": True,           # as written, or the app's name for it
              "Heron": False, "": False, "()": False, "C++ APIs": False, "apis lisbon": False, "Rest": True, "isbon": False}
    m = SavedMatch("x", "Must have: postgres, C++, REST APIs.\nLisbon office. 5+ years of experience", engine_id="other", engine_label="Other",
                   criteria=[{"label": label, "importance": "", "weight": None} for label in labels])
    keep_erasable(m)
    assert [x["label"] for x in m.criteria] == [label for label, kept in labels.items() if kept]


# ---- search, pages, access, storage ----------------------------------------------------------------------------

@pytest.mark.parametrize("url, label", [(JOBS, "job"), (HISTORY, "saved result")])
def test_lists_are_searched_and_paged(c, store, url, label):
    for i in range(45):
        body = "Python and Go" if i % 2 else "Google Sheets <b>"
        store.add_job(SavedJob(f"Role {i:02}", body, created_at=f"2026-01-01T00:00:{i:02}.000000+00:00"))
        store.add_saved_match(SavedMatch(f"Role {i:02}", body, matched_at=f"2026-01-01T00:00:{i:02}.000000+00:00"))

    def titles(**args):
        return re.findall(r'stretched" href="[^"]+">(Role \d\d)', text(c.get(url, query_string=args)))
    pages = [titles(page=n) for n in (1, 2, 3)]
    assert [len(p) for p in pages] == [20, 20, 5] and sum(pages, []) == [f"Role {i:02}" for i in reversed(range(45))]
    assert titles(page=99) == pages[2] and titles(page=-1) == titles(page="x") == pages[0]
    assert titles(q="role 07") == ["Role 07"] and len(titles(q="GO python")) == 20                     # "go" is not "Google"
    second = c.get(url, query_string={"q": "go", "page": 2}).get_data(as_text=True)
    assert f"22 {label}s matching “go”" in second and "Page 2 of 2" in second and "q=go&amp;page=1" in second
    none = c.get(url, query_string={"q": "<script>"}).get_data(as_text=True)
    assert "match “&lt;script&gt;”" in none and "<script>”" not in none


def test_an_edited_job_moves_to_the_top(store):
    first, second = store.add_job(SavedJob("First", "x")), store.add_job(SavedJob("Second", "x"))
    assert [j.title for j in store.job_page("", 1, 9)[0]] == ["Second", "First"]
    store.update_job(first.id, "First", "y")
    assert [j.title for j in store.job_page("", 1, 9)[0]] == ["First", "Second"]


def test_uploaders_have_no_access(app, store):
    job = store.add_job(SavedJob("Backend role", JOB_TEXT))
    m = store.add_saved_match(SavedMatch("Backend role", JOB_TEXT))
    signed = token(run(as_role(app.test_client(), "recruiter")))
    up = as_role(app.test_client(), "uploader")
    for url in (JOBS, JOBS + "/new", f"{JOBS}/{job.id}", f"{JOBS}/{job.id}/edit", HISTORY, f"{HISTORY}/{m.id}", f"{MATCH}?job={job.id}"):
        r = up.get(url)
        assert r.status_code == 403 and "Backend role" not in text(r)
    form = {"title": "x", "description": "Python", "result": signed}
    for url in (JOBS + "/new", f"{JOBS}/{job.id}/edit", f"{JOBS}/{job.id}/delete", HISTORY, f"{HISTORY}/{m.id}/delete"):
        assert up.post(url, data=form).status_code == 403
    assert store.get_job(job.id) == job and store.get_saved_match(m.id) == m and store.saved_match_page("", 1, 9)[1] == 1
    admin = as_role(app.test_client(), "admin")
    assert admin.get(f"{HISTORY}/{m.id}").status_code == 200 and admin.post(f"{HISTORY}/{m.id}/delete").status_code == 302


def test_changes_need_a_csrf_token(tmp_path):
    app = make_app(tmp_path, CSRF_ENABLED=True)
    store = app.extensions["resumedb_store"]
    job, m = store.add_job(SavedJob("Role", JOB_TEXT)), store.add_saved_match(SavedMatch("Role"))
    c = app.test_client()                                     # the default role is recruiter
    for url in (JOBS + "/new", f"{JOBS}/{job.id}/edit", f"{JOBS}/{job.id}/delete", HISTORY, f"{HISTORY}/{m.id}/delete"):
        assert c.post(url, data={"title": "x", "description": "Python"}).status_code == 400
    assert store.get_job(job.id) == job and store.get_saved_match(m.id) == m


def test_the_verified_user_is_recorded_not_a_form_field(tmp_path):
    who = {"subject": "user-17", "role": "recruiter"}
    app = make_app(tmp_path, RESUMEDB_IDENTITY=lambda request: dict(who))
    store, c = app.extensions["resumedb_store"], app.test_client()
    store.add_resume(Resume(candidate_name="Ada Synth", skills=["Python"], text="Python", id="ada"))
    c.post(JOBS + "/new", data={"title": "Role", "description": JOB_TEXT, "created_by": "someone-else"})
    path = c.post(HISTORY, data={"result": token(run(c)), "saved_by": "someone-else"}).location
    assert store.job_page("", 1, 1)[0][0].created_by == "user-17" and store.saved_match_page("", 1, 1)[0][0].saved_by == "user-17"
    assert "by user-17" in text(c.get(path))
    who["role"] = "uploader"
    assert c.get(path).status_code == 403


def test_everything_survives_a_restart(c, store, tmp_path):
    job = store.add_job(SavedJob("Backend role", JOB_TEXT))
    match = store.get_saved_match(save(c, run(c, job=job.id)).rsplit("/", 1)[1])
    again = MockStore(str(tmp_path), seed=False)
    assert again.get_job(job.id) == job and again.get_saved_match(match.id) == match and match.candidates[0].met


def test_a_database_from_before_this_feature_still_works(tmp_path):
    record = Resume(candidate_name="Ada Synth", text="Python", skills=["Python"], id="r0").to_dict()
    (tmp_path / "mockdb.json").write_text(json.dumps({"people": [], "resumes": [record]}))
    app = make_app(tmp_path)
    store, c = app.extensions["resumedb_store"], as_role(app.test_client(), "recruiter")
    assert c.get(JOBS).status_code == c.get(HISTORY).status_code == 200
    path = save(c, run(c))
    store.delete_resume("r0")
    assert "Deleted candidate" in text(c.get(path))
    for missing in (lambda: store.get_job("nope"), lambda: store.update_job("nope", "x", "y"), lambda: store.delete_job("nope"),
                    lambda: store.get_saved_match("nope"), lambda: store.delete_saved_match("nope")):
        with pytest.raises(NotFound):
            missing()
