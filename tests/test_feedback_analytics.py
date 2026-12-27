"""Recruiter feedback on saved results, and the analytics page. All data is synthetic."""
import html
import json
import re
import threading
from datetime import datetime, timezone

import pytest

from app import create_app
from app.data import FeedbackChanged, NotFound
from app.data.mock_store import MockStore
from app.data.models import ASSESSMENTS, Feedback, Resume, SavedCandidate, SavedJob, SavedMatch
from app.services.analytics import share, summarise
from app.services.matching import ai
from tests.conftest import as_role, without_save_token
from tests.engines import Recorder, SkillCountEngine

MATCH, HISTORY, ANALYTICS = "/recruiter/match/", "/recruiter/match/history", "/recruiter/match/analytics"
JOB_TEXT = "Backend Engineer\nMust have: Python, Docker"
NOW = datetime(2026, 3, 15, tzinfo=timezone.utc)


def make_app(path, **config):
    return create_app({"TESTING": True, "SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(path), "RESUMEDB_SEED": False, **config})


@pytest.fixture(autouse=True)
def _no_ai(monkeypatch):
    monkeypatch.setenv("RESUMEDB_AI_ENABLED", "false")


@pytest.fixture
def app(tmp_path):
    app = make_app(tmp_path)
    store = app.extensions["resumedb_store"]
    for i, name in (("ada", "Ada Synth"), ("bo", "Bo Synth")):
        store.add_resume(Resume(candidate_name=name, skills=["Python"], id=i, text=f"{name}\nWrote Python tools"))
    return app


@pytest.fixture
def store(app):
    return app.extensions["resumedb_store"]


@pytest.fixture
def c(app):
    return as_role(app.test_client(), "recruiter")


def text(resp):
    return html.unescape(resp.get_data(as_text=True))


def words(resp):
    return " ".join(re.sub(r"<[^>]+>", " ", text(resp)).split())


def result(store, id="m", **fields):
    """A saved result with Ada first and Bo second."""
    return store.add_saved_match(SavedMatch(fields.pop("title", "Role"), id=id, engine_label="Built-in matcher", engine_version="1", candidates=[
        SavedCandidate(rank=1, display_score="90", meter_value=90, resume_id="ada", source="rules", source_label="Scored by rules"),
        SavedCandidate(rank=2, display_score="40", meter_value=40, resume_id="bo", source="rules", source_label="Scored by rules")], **fields))


def give(c, assessment, rank=1, revision=0, match_id="m", **form):
    return c.post(f"{HISTORY}/{match_id}/feedback/{rank}", data={"assessment": assessment, "revision": revision, **form}, follow_redirects=True)


def remove(c, rank=1, revision=1, match_id="m"):
    return c.post(f"{HISTORY}/{match_id}/feedback/{rank}/delete", data={"revision": revision}, follow_redirects=True)


def rows(store):
    return json.load(open(store.db_path, encoding="utf-8")).get("match_feedback", [])


def at_once(*jobs):
    start = threading.Barrier(len(jobs))

    def go(job):
        start.wait()
        job()
    threads = [threading.Thread(target=go, args=(j,)) for j in jobs]
    [t.start() for t in threads]
    [t.join() for t in threads]


# ---- giving, changing and removing -----------------------------------------------------------------------------

def test_feedback_is_given_changed_and_removed(c, store):
    before = result(store)
    page = text(c.get(f"{HISTORY}/m"))
    assert page.count("None yet") == 2 and "checked" not in page and all(label in page for label in ASSESSMENTS.values())
    r = give(c, "overrated")
    assert "Feedback on candidate #1 saved: Overrated" in text(r) and 'value="overrated" required checked' in text(r)
    first = store.get_feedback("m")[1]
    assert (first.assessment, first.revision, first.updated_by) == ("overrated", 1, "") and first.updated_at
    give(c, "underrated", revision=1)
    give(c, "uncertain", rank=2)
    assert {k: (f.assessment, f.revision) for k, f in store.get_feedback("m").items()} == {1: ("underrated", 2), 2: ("uncertain", 1)}
    r = remove(c, revision=2)
    assert "Removed the feedback on candidate #1" in text(r) and text(r).count("None yet") == 1
    assert store.get_feedback("m")[1] == Feedback("m", 1, "", 3) and store.get_feedback("m")[2].assessment == "uncertain"
    give(c, "appropriate", revision=3)                                   # it can be given again from the current page
    assert store.get_feedback("m")[1].label == "Appropriate match" and store.get_saved_match("m") == before


def test_a_candidate_has_one_feedback_however_often_it_is_sent(c, store):
    result(store)
    for _ in range(3):
        assert "saved: Overrated" in text(give(c, "overrated"))          # the same form, sent again
    assert len(rows(store)) == 1 and rows(store)[0]["revision"] == 1


def test_a_page_opened_earlier_cannot_overwrite_or_bring_back_feedback(c, store):
    result(store)
    give(c, "overrated")
    r = give(c, "underrated")                                             # opened before the first feedback
    assert "yours was not saved" in text(r) and 'role="alert"' in text(r) and store.get_feedback("m")[1].assessment == "overrated"
    remove(c)
    for revision in (0, 1):                                               # opened before it was given, or before it was removed
        assert "yours was not saved" in text(give(c, "overrated", revision=revision))
    assert store.get_feedback("m")[1].assessment == ""
    give(c, "uncertain", revision=2)
    assert "yours was not saved" in text(remove(c, revision=1)) and store.get_feedback("m")[1].assessment == "uncertain"


@pytest.mark.parametrize("revision", ["", "x", "-1", "0.0", "1e0", "9" * 5000, None])
def test_a_missing_or_made_up_revision_is_refused(c, store, revision):
    result(store)
    form = {"assessment": "overrated"} if revision is None else {"assessment": "overrated", "revision": revision}
    assert "yours was not saved" in text(c.post(f"{HISTORY}/m/feedback/1", data=form, follow_redirects=True)) and rows(store) == []


@pytest.mark.parametrize("value", ["", "Overrated", "great", "overrated ", "<script>"])
def test_only_the_four_assessments_are_accepted(c, store, value):
    result(store)
    r = give(c, value, comment="Free text about Ada")
    assert "Choose one of the assessments" in text(r) and "<script>" not in r.get_data(as_text=True).split("<main")[1] and rows(store) == []
    if value:
        with pytest.raises(ValueError):
            store.set_feedback("m", 1, value, 0)


def test_there_is_no_free_text(c, store):
    result(store)
    give(c, "overrated", comment="Free text", note="Free text")
    assert "Free text" not in open(store.db_path, encoding="utf-8").read() and "<textarea" not in text(c.get(f"{HISTORY}/m"))


def test_feedback_needs_a_result_and_a_candidate_in_it(c, store):
    result(store)
    store.add_saved_match(SavedMatch("Empty", id="empty"))
    for match_id, rank in (("nope", 1), ("m", 3), ("m", 0), ("m", "x"), ("m", -1), ("empty", 1), ("m", "9" * 40)):
        assert give(c, "overrated", rank=rank, match_id=match_id).status_code == 404
        assert remove(c, rank=rank, match_id=match_id).status_code == 404
    assert give(c, "bad", match_id="nope").status_code == 404 and rows(store) == []
    for args in (("nope", 1), ("m", 3)):
        with pytest.raises(NotFound):
            store.set_feedback(*args, "overrated", 0)


# ---- deleting ----------------------------------------------------------------------------------------------------

def test_deleting_a_resume_erases_feedback_on_it_everywhere(c, store):
    result(store, "m")
    result(store, "n")
    for match_id in ("m", "n"):
        give(c, "overrated", match_id=match_id)
        give(c, "uncertain", rank=2, match_id=match_id)
    remove(c, match_id="n")                                               # what is left of a removal goes too
    store.delete_resume("ada")
    assert [(f["match_id"], f["rank"]) for f in rows(store)] == [("m", 2), ("n", 2)]
    for r in (give(c, "overrated"), give(c, "underrated", revision=1), remove(c)):      # pages opened before the delete
        assert "resume was deleted" in text(r) and "Nothing was saved" in text(r)
    assert len(rows(store)) == 2 and store.get_saved_match("m").candidates[0].display_score == "90"
    page = text(c.get(f"{HISTORY}/m"))
    assert "Deleted candidate" in page and "/feedback/1" not in page and "/feedback/2" in page


def test_deleting_a_result_erases_its_feedback_for_good(c, store):
    match = result(store)
    result(store, "n")
    give(c, "overrated")
    give(c, "overrated", match_id="n")
    c.post(f"{HISTORY}/m/delete")
    assert [f["match_id"] for f in rows(store)] == ["n"]
    assert give(c, "overrated", revision=1).status_code == remove(c).status_code == 404
    with pytest.raises(ValueError):
        store.add_saved_match(match)
    assert [f["match_id"] for f in rows(store)] == ["n"]


def test_deleting_a_job_keeps_the_feedback(c, store):
    job = store.add_job(SavedJob("Backend role", JOB_TEXT))
    result(store, job_id=job.id)
    give(c, "overrated")
    store.delete_job(job.id)
    assert store.get_feedback("m")[1].assessment == "overrated"


# ---- at the same time ----------------------------------------------------------------------------------------------

def test_of_different_answers_sent_at_once_exactly_one_is_kept(app, store):
    for i in range(10):
        result(store, f"m{i}")
        pages = []
        clients = [(as_role(app.test_client(), "recruiter"), a) for a in ASSESSMENTS]
        at_once(*[lambda c=c, a=a: pages.append((a, text(give(c, a, match_id=f"m{i}")))) for c, a in clients])
        kept = store.get_feedback(f"m{i}")[1]
        assert [a for a, page in pages if "saved: " in page] == [kept.assessment] and kept.revision == 1
        assert sum("yours was not saved" in page for _, page in pages) == 3
    assert len(rows(store)) == 10


def test_the_same_answer_sent_at_once_is_stored_once(store):
    result(store)
    at_once(*[lambda: store.set_feedback("m", 1, "uncertain", 0)] * 6)
    assert len(rows(store)) == 1 and store.get_feedback("m")[1].revision == 1


@pytest.mark.parametrize("what", ["resume", "result"])
def test_feedback_racing_a_delete_never_outlives_it(store, what):
    for i in range(12):
        store.add_resume(Resume(candidate_name="Cy Synth", id=f"cy{i}", text="x"))
        store.add_saved_match(SavedMatch("Role", id=f"r{i}", candidates=[SavedCandidate(1, "50", 50, resume_id=f"cy{i}")]))
        errors = []

        def send(a):
            try:
                store.set_feedback(f"r{i}", 1, a, 0)
            except (NotFound, FeedbackChanged) as exc:
                errors.append(exc)
        delete = (lambda: store.delete_resume(f"cy{i}")) if what == "resume" else (lambda: store.delete_saved_match(f"r{i}"))
        at_once(lambda: send("overrated"), delete, lambda: send("underrated"), lambda: send("overrated"))
        assert rows(store) == [] and store.get_feedback(f"r{i}") == {}


# ---- access ----------------------------------------------------------------------------------------------------------

def test_uploaders_have_no_access(app, store):
    result(store, title="Secret role")
    up = as_role(app.test_client(), "uploader")
    r = up.get(ANALYTICS)
    assert r.status_code == 403 and "Secret role" not in text(r)
    assert give(up, "overrated").status_code == remove(up).status_code == 403 and rows(store) == []
    admin = as_role(app.test_client(), "admin")
    assert admin.get(ANALYTICS).status_code == 200 and "saved: Overrated" in text(give(admin, "overrated"))
    assert admin.get(f"{HISTORY}/m/feedback/1").status_code == admin.get(f"{HISTORY}/m/feedback/1/delete").status_code == 405


def test_changes_need_a_csrf_token(tmp_path):
    app = make_app(tmp_path, CSRF_ENABLED=True)
    store, c = app.extensions["resumedb_store"], app.test_client()
    store.add_resume(Resume(candidate_name="Ada Synth", id="ada", text="x"))
    result(store)
    assert give(c, "overrated").status_code == remove(c).status_code == 400 and rows(store) == []
    token = re.search(r'name="(\w+)" value="([^"]+)"', text(c.get(f"{HISTORY}/m")).split('id="feedback-1"')[1]).groups()
    assert "saved: Overrated" in text(give(c, "overrated", **{token[0]: token[1]}))


def test_the_verified_user_is_recorded_and_forgotten_with_the_feedback(tmp_path):
    who = {"subject": "user-17", "role": "recruiter"}
    app = make_app(tmp_path, RESUMEDB_IDENTITY=lambda request: dict(who))
    store, c = app.extensions["resumedb_store"], app.test_client()
    store.add_resume(Resume(candidate_name="Ada Synth", id="ada", text="x"))
    result(store)
    assert "by user-17" in text(give(c, "overrated", updated_by="someone-else")) and store.get_feedback("m")[1].updated_by == "user-17"
    who["subject"] = "user-18"
    give(c, "underrated", revision=1)
    assert store.get_feedback("m")[1].updated_by == "user-18"
    remove(c, revision=2)
    assert "user-1" not in json.dumps(rows(store))
    who.update(subject="", role="recruiter")
    assert c.get(ANALYTICS).status_code == give(c, "overrated", revision=3).status_code == 401


def test_pages_are_not_cached(c, store):
    result(store)
    for r in (c.get(ANALYTICS), c.get(f"{HISTORY}/m"), c.post(f"{HISTORY}/m/feedback/1", data={"assessment": "overrated", "revision": 0})):
        assert r.headers["Cache-Control"] == "private, no-store"


# ---- matching is untouched ----------------------------------------------------------------------------------------------

def test_feedback_changes_no_ranking_and_reaches_no_engine(app, c, store):
    def run():
        Recorder.requests = []
        shown = []
        for engine in ("builtin", Recorder()):
            app.config["MATCH_ENGINE"] = engine
            shown.append(without_save_token(c.post(MATCH, data={"job_text": JOB_TEXT}).get_data(as_text=True)))
        return shown, repr(Recorder.requests)
    before = run()
    saved = result(store)
    give(c, "underrated", rank=2)
    give(c, "overrated")
    c.get(ANALYTICS)
    assert run() == before and "Python" in before[1] and store.get_saved_match("m") == saved
    page = text(c.get(f"{HISTORY}/m"))
    assert re.findall(r"<strong>([\d.]+)%</strong>", page) == ["90", "40"] and "underrated" not in before[1]


# ---- analytics ------------------------------------------------------------------------------------------------------------

def test_shares_are_honest_at_the_ends():
    assert [share(*x) for x in ((0, 0), (0, 9), (9, 9), (1, 3), (1, 8), (1, 1000), (999, 1000), (1, 200))] == \
        ["", "0%", "100%", "33%", "13%", "<1%", ">99%", "<1%"]


def test_the_figures_add_up():
    def cand(rank, score, resume="r", source="rules"):
        return SavedCandidate(rank=rank, display_score=str(score), meter_value=score, resume_id=resume, source=source)
    jobs = [SavedJob("Alpha", "x", id="a"), SavedJob("Beta", "x", id="b"), SavedJob("Unused", "x", id="u")]
    base = {"engine_label": "Built-in matcher", "engine_version": "1"}
    matches = [
        SavedMatch("t", id="1", job_id="a", matched_at="2026-03-01T00:00:00.000000+00:00", candidates=[cand(1, 100), cand(2, 80), cand(3, 79.99)], **base),
        SavedMatch("t", id="2", job_id="a", matched_at="2025-04-01T00:00:00.000000+00:00", candidates=[cand(1, 0), cand(2, 19.9, resume="")], **base),
        SavedMatch("t", id="3", job_id="b", matched_at="2025-03-31T23:59:59.999999+00:00", candidates=[cand(1, 20, source="ai")], **base),
        SavedMatch("t", id="4", job_id="gone", matched_at="2026-03-02T00:00:00.000000+00:00", candidates=[], **base)]
    feedback = [Feedback("1", 1, "overrated", 1), Feedback("1", 2, "overrated", 4), Feedback("1", 3, "", 2), Feedback("3", 1, "appropriate", 1)]
    s = summarise(jobs, matches, feedback, NOW)
    assert {k: s[k] for k in ("jobs", "jobs_used", "results", "candidates", "reviewed", "deleted", "coverage", "outside")} == \
        {"jobs": 3, "jobs_used": 2, "results": 4, "candidates": 5, "reviewed": 3, "deleted": 1, "coverage": "60%", "outside": 1}
    assert [(r["label"], r["count"], r["share"]) for r in s["feedback"]] == \
        [("Appropriate match", 1, "33%"), ("Overrated", 2, "67%"), ("Underrated", 0, "0%"), ("Uncertain", 0, "0%")]
    assert [r["width"] for r in s["feedback"]] == [50, 100, 0, 0]
    months = [(r["label"], r["count"]) for r in s["activity"]]
    assert months[0] == ("2025-04", 1) and months[-1] == ("2026-03", 2) and len(months) == 12 and sum(n for _, n in months) == 3
    assert [(x["scorer"], x["total"], [r["count"] for r in x["ranges"]]) for x in s["scales"]] == \
        [("Scored by AI", 1, [0, 1, 0, 0, 0]), ("Scored by rules", 5, [2, 0, 0, 1, 2])]
    assert [(r["title"], r["results"], r["candidates"], r["reviewed"]) for r in s["by_job"]] == [("Alpha", 2, 4, 2), ("Beta", 1, 1, 1), ("", 1, 0, 0)]
    assert sum(r["reviewed"] for r in s["by_job"]) == s["reviewed"]


def test_scores_of_different_versions_are_not_mixed():
    one = [SavedCandidate(rank=1, display_score="50", meter_value=50, source="engine")]
    s = summarise([], [SavedMatch("t", engine_id="x", engine_label="X", engine_version=v, candidates=one) for v in "121"], [], NOW)
    assert [(x["details"], x["total"]) for x in s["scales"]] == [("X, ID x, version 1", 2), ("X, ID x, version 2", 1)]


def tables(c):
    """heading -> counts per score range, for each score table on the analytics page"""
    page = text(c.get(ANALYTICS)).split('id="scores-heading"')[1].split('id="by-job"')[0]
    found = {}
    for part in page.split('<section class="an-scale"')[1:]:
        heading = " ".join(re.sub(r"<[^>]+>", " ", re.search(r"<h3.*?</h3>", part, re.S)[0]).split())
        assert heading not in found                                       # no two tables look the same
        found[heading] = [int(n) for n in re.findall(r'match-count"><span>(\d+)', part)]
    return found


def save_run(app, c):
    r = c.post(MATCH, data={"job_text": JOB_TEXT})
    return c.post(HISTORY, data={"result": re.search(r'name="result" value="([^"]+)"', text(r))[1]}).location.rsplit("/", 1)[1]


def test_engines_with_the_same_name_and_version_have_separate_score_tables(app, c, store):
    class High(SkillCountEngine):
        engine_id, display_name, version, scores = "acme-high", "Acme", "1", (100.0, 80.0)

        def match(self, request):
            response = super().match(request)
            for r, score in zip(response.results, self.scores):
                r.score = score
            return response

    class Low(High):
        engine_id, scores = "acme-low", (35.0, 20.0)
    shown = {}
    for engine in (High(), Low()):
        app.config["MATCH_ENGINE"] = engine
        match = store.get_saved_match(save_run(app, c))
        shown[match.engine_id] = [x.display_score for x in match.candidates]
    assert shown == {"acme-high": ["100", "80"], "acme-low": ["35", "20"]}
    assert tables(c) == {"Scored by Acme Acme, ID acme-high, version 1": [0, 0, 0, 0, 2], "Scored by Acme Acme, ID acme-low, version 1": [0, 2, 0, 0, 0]}


def test_ai_models_have_separate_score_tables(app, c, store, monkeypatch):
    monkeypatch.setenv("RESUMEDB_AI_ENABLED", "true")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    credit = {"model-a": 1.0, "model-b": 0.25}

    def answer(system, user, schema, **kw):                               # no network
        if schema is ai.ASSESS_SCHEMA:
            ids = re.findall(r'"id": "([^"]+)"', user)
            return {"candidates": [{"label": label, "assessments": [{"id": i, "credit": credit[ai.model_name()], "evidence": "x"} for i in ids]}
                                   for label in ("C1", "C2")]}
        return {"title": "", "must_have_skills": ["Python", "Docker"], "nice_to_have_skills": [], "min_years": 0, "years_required": False,
                "education_level": "none", "education_required": False, "certifications": [], "other_must_have": [], "other_nice_to_have": []}
    monkeypatch.setattr(ai, "call_json", answer)
    for model in credit:
        monkeypatch.setenv("ANTHROPIC_MODEL", model)
        assert store.get_saved_match(save_run(app, c)).method == f"AI-assisted ({model})"
    version = store.history_snapshot()[1][0].engine_version
    monkeypatch.setenv("RESUMEDB_AI_ENABLED", "false")
    save_run(app, c)
    found = tables(c)
    name = f"Built-in matcher, ID builtin, version {version}"
    assert found.pop(f"Scored by rules {name}") and found == {
        f"Scored by AI {name}, AI model model-a": [0, 0, 0, 0, 2], f"Scored by AI {name}, AI model model-b": [0, 2, 0, 0, 0]}


def test_missing_provenance_is_named_not_guessed(c, store):
    def old(source, method="", **fields):
        store.add_saved_match(SavedMatch("t", method=method, candidates=[SavedCandidate(1, "50", 50, source=source, source_label="Scored by X")], **fields))
    built_in = {"engine_id": "builtin", "engine_label": "Built-in matcher", "engine_version": "1"}
    old("ai", "AI-assisted", **built_in)
    old("ai", "AI-assisted (model-a)", **built_in)
    old("rules", "AI-assisted (model-a)", **built_in)                      # scored by the rules in an AI run: no model
    old("engine", engine_label="X")
    old("")
    assert set(tables(c)) == {
        "Scored by AI Built-in matcher, ID builtin, version 1, AI model not recorded", "Scored by AI Built-in matcher, ID builtin, version 1, AI model model-a",
        "Scored by rules Built-in matcher, ID builtin, version 1", "Scored by X X, ID not recorded, version not recorded",
        "Scorer not recorded Engine not recorded, ID not recorded, version not recorded"}


def test_a_renamed_engine_stays_one_table_under_its_latest_name():
    def run(label, day):
        return SavedMatch("t", engine_id="e", engine_label=label, engine_version="1", matched_at=f"2026-03-{day}T00:00:00+00:00",
                          candidates=[SavedCandidate(1, "50", 50, source="engine")])
    s = summarise([], [run("New", "02"), run("Old", "01")], [], NOW)
    assert [(x["scorer"], x["total"]) for x in s["scales"]] == [("Scored by New", 2)]


def test_the_analytics_page_shows_figures_with_their_denominators(c, store):
    job = store.add_job(SavedJob("Backend <b>role</b>", JOB_TEXT))
    result(store, "m", job_id=job.id)
    result(store, "n")
    give(c, "overrated")
    r = c.get(ANALYTICS)
    page = words(r)
    for shown in ("Saved jobs 1 1 of 1 with a saved result", "Saved matching runs 2", "Candidates reviewed 1 of 4 that can be reviewed", "Feedback coverage 25% 1 of 4 candidates",
                  "Shares of the 1 reviewed", "Overrated 1 (100%)", "Underrated 0", "don't measure accuracy", "Shares of 4 scored candidates", "80 to 100 2 (50%)",
                  "Not linked to a saved job", "1 of 2", "0 of 2"):
        assert shown in page, shown
    assert "Backend &lt;b&gt;role" in r.get_data(as_text=True) and f'/jobs/{job.id}"' in text(r) and 'aria-current="page">Analytics' in text(r)
    assert re.search(r'title="Job match"\s+aria-current="page"', text(r))              # also marked in the main menu
    store.delete_resume("ada")
    page = words(c.get(ANALYTICS))
    assert "0 of 2 that can be reviewed" in page and "2 more candidates in saved results can't be reviewed" in page and "No feedback yet" in page
    assert "80 to 100 2 (50%)" in page                                      # history keeps the scores


def test_empty_states(c, store):
    page = words(c.get(ANALYTICS))
    assert "No saved results yet" in page and "Saved jobs 0 none yet" in page and "– no candidates to review" in page and "%" not in page
    store.add_saved_match(SavedMatch("Nobody matched"))
    page = words(c.get(ANALYTICS))
    assert "No feedback yet" in page and "No scores" in page and "none to review" in page and "No candidate in a saved result can be reviewed" in page
    result(store)
    assert "saved result and assess its candidates" in words(c.get(ANALYTICS))


def test_jobs_are_paged_and_out_of_range_pages_work(c, store):
    for i in range(23):
        store.add_job(SavedJob(f"Role {i:02}", "x", id=f"j{i}"))
        store.add_saved_match(SavedMatch("t", id=f"m{i}", job_id=f"j{i}"))
    store.add_saved_match(SavedMatch("t"))

    def titles(page):
        return re.findall(r">(Role \d\d|Not linked)", text(c.get(ANALYTICS, query_string={"page": page})))
    assert titles(1) == titles(-4) == titles("x") == [f"Role {i:02}" for i in range(20)]
    assert titles(2) == titles(99) == ["Role 20", "Role 21", "Role 22", "Not linked"]
    assert "analytics?page=2#by-job" in text(c.get(ANALYTICS))


# ---- storage ---------------------------------------------------------------------------------------------------------------

def test_feedback_survives_a_restart_and_older_databases_still_open(c, store, tmp_path):
    result(store)
    give(c, "overrated")
    again = MockStore(str(tmp_path), seed=False)
    assert again.get_feedback("m") == store.get_feedback("m") and again.history_snapshot()[2][0].assessment == "overrated"
    db = json.load(open(store.db_path, encoding="utf-8"))
    del db["match_feedback"]
    json.dump(db, open(store.db_path, "w", encoding="utf-8"))
    assert c.get(ANALYTICS).status_code == 200 and "saved: Uncertain" in text(give(c, "uncertain"))
