"""Phase 8E: saved results keep the app's own warnings, edits by two people are not lost, and production needs its host names.
Synthetic data only; the AI is mocked."""
import html
import os
import re

import pytest

from app import create_app
from app.data import EditedMeanwhile
from app.data.models import Resume, SavedJob
from app.services.matching.builtin_engine import AI_ONLY
from app.services.matching.pipeline import LONG_RESUME_NOTE, MAX_MATCH_CHARS
from tests.conftest import as_role
from tests.engines import SkillCountEngine
from tests.test_ai_main import api, assessing, requirements_reply                      # noqa: F401  (api is a fixture)
from tests.test_saved_matching import JOBS, MATCH, save, text


@pytest.fixture
def c(client):
    return as_role(client, "recruiter")


# ---- saved results ------------------------------------------------------------------------------------------------------

class Talkative(SkillCountEngine):
    def match(self, request):
        answer = super().match(request)
        for r in answer.results:
            r.note = "Better than PRIVATE-SENTINEL"
        return answer


@pytest.mark.parametrize("engine", ["builtin", Talkative])
def test_the_long_resume_notice_stays_in_a_saved_result(app, store, c, engine):
    """It was dropped with the engine's own wording, so a saved ranking hid that only part of a resume was matched."""
    app.config["MATCH_ENGINE"] = engine
    for sample in store.list_resumes():
        store.delete_resume(sample.id)
    store.add_resume(Resume("Pat Fakename", "Kotlin developer\n" * (MAX_MATCH_CHARS // 15), skills=["Kotlin"]))
    page = text(c.post(MATCH, data={"job_text": "Must have: Kotlin"}))
    assert LONG_RESUME_NOTE in page
    saved = text(c.get(save(c, page)))
    assert saved.count(LONG_RESUME_NOTE) == page.count(LONG_RESUME_NOTE) == 1 and "PRIVATE-SENTINEL" not in saved


def test_what_only_the_ai_credits_is_still_marked_in_a_saved_result(app, store, c, api):         # noqa: F811
    store.add_resume(Resume("Pat Fakename", "Python developer", skills=["Python"]))
    calls, queue = api
    queue += [requirements_reply(must_have_skills=["Python", "Kafka"], nice_to_have_skills=[], min_years=0, years_required=False), assessing()]
    page = text(c.post(MATCH, data={"job_text": "Must have: Python and Kafka"}))
    assert f"seen {AI_ONLY}" in page
    saved = text(c.get(save(c, page)))
    assert AI_ONLY in saved and "seen" not in re.sub(r"after\w*", "", saved.split("Ranking at that time")[1].split("</ol>")[0])


# ---- two people edit the same thing ----------------------------------------------------------------------------------------

def version(page):
    return html.unescape(re.search(r'name="version" value="([^"]*)"', page).group(1))


def test_the_second_of_two_edits_of_a_job_is_not_saved_unseen(store, c):
    job = store.add_job(SavedJob("Engineer", "Must have: Python"))
    url = f"{JOBS}/{job.id}/edit"
    mine = {"title": "Engineer", "description": "Must have: Rust", "version": version(text(c.get(url)))}
    store.update_job(job.id, "Engineer", "Must have: Go")                        # someone else, meanwhile
    r = c.post(url, data=mine)
    page = text(r)
    assert r.status_code == 409 and "Someone else changed this job" in page and "Must have: Rust" in page
    assert store.get_job(job.id).description == "Must have: Go"
    assert c.post(url, data={**mine, "version": version(page)}).status_code == 302       # saving again is a choice
    assert store.get_job(job.id).description == "Must have: Rust"
    assert c.post(url, data=mine).status_code == 302                              # the same form twice is no conflict


def test_a_refused_job_form_keeps_the_version_it_was_opened_with(store, c):
    job = store.add_job(SavedJob("Engineer", "Must have: Python"))
    url = f"{JOBS}/{job.id}/edit"
    seen = version(text(c.get(url)))
    store.update_job(job.id, "Engineer", "Must have: Go")
    r = c.post(url, data={"title": "", "description": "Must have: Rust", "version": seen})
    assert r.status_code == 400 and version(text(r)) == seen


def test_the_second_of_two_edits_of_a_note_is_not_saved_unseen(store, c):
    resume = store.add_resume(Resume("Pat Fakename", "Python"))
    note = store.add_note(resume.id, "Call on Monday")
    url, page_url = f"/recruiter/resumes/{resume.id}/notes/{note.id}", f"/recruiter/resumes/{resume.id}"
    seen = version(text(c.get(page_url)))
    store.update_note(resume.id, note.id, "Called, no answer")
    refused = c.post(url, data={"body": "", "version": seen})
    assert refused.status_code == 400 and version(text(refused)) == seen
    r = c.post(url, data={"body": "Call on Friday", "version": seen})
    page = text(r)
    assert r.status_code == 409 and "Someone else changed this note" in page and "Call on Friday" in page and "Called, no answer" in page
    assert store.list_notes(resume.id)[0].body == "Called, no answer"
    assert c.post(url, data={"body": "Call on Friday", "version": version(page)}).status_code == 302
    assert store.list_notes(resume.id)[0].body == "Call on Friday"


def test_the_store_checks_the_version_in_the_step_that_writes(store):
    job = store.add_job(SavedJob("Engineer", "Python"))
    store.update_job(job.id, "Engineer", "Go", seen="")
    with pytest.raises(EditedMeanwhile):
        store.update_job(job.id, "Engineer", "Rust", seen="")
    before = store.get_job(job.id)
    store.update_job(job.id, "Engineer", "Go", seen="")
    assert store.get_job(job.id) == before and before.description == "Go"


# ---- files, wording and hosts ----------------------------------------------------------------------------------------------

def test_a_stored_file_that_is_gone_from_the_disk_is_a_404_and_not_a_crash(store, c):
    resume = next(r for r in store.list_resumes() if store.get_resume_file_info(r.id))
    os.remove(os.path.join(store.files_dir, resume.id, store.get_resume_file_info(resume.id)[0]))
    assert c.get(f"/recruiter/resumes/{resume.id}/file").status_code == 404
    assert c.get(f"/recruiter/resumes/{resume.id}").status_code == 200


def test_a_newer_version_is_not_said_to_be_from_the_same_person(store, c):
    """Name and email are typed, not proven (security review, section B)."""
    old, _ = (store.add_resume(Resume("Pat Fakename", "Python", email="pat@mail.example", uploaded_at=f"2026-01-0{d}T00:00:00+00:00")) for d in (1, 2))
    page = text(c.get(f"/recruiter/resumes/{old.id}"))
    assert "with the same name and email" in page and "same person" not in page


@pytest.mark.parametrize("setting, refused", [("", True), (" , ", True), ("resumes.example", False)])
def test_production_needs_the_host_names_it_answers_to(tmp_path, monkeypatch, setting, refused):
    monkeypatch.setenv("RESUMEDB_TRUSTED_HOSTS", setting)
    with pytest.raises(RuntimeError) as err:                    # other problems remain on purpose: this is the mock store
        create_app({"SECRET_KEY": "x" * 40, "RESUMEDB_ENV": "production", "RESUMEDB_DATA_DIR": str(tmp_path), "RESUMEDB_SEED": False,
                    "RESUMEDB_IDENTITY": lambda request: {"subject": "u", "role": "recruiter"}})
    assert ("RESUMEDB_TRUSTED_HOSTS" in str(err.value)) == refused
