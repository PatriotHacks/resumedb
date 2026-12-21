"""Phase 3: job-input errors, AI/rules provenance, version consistency, caching."""
import hashlib
import io
import json

import pytest

from app import create_app
from app.data.models import Resume, StoredFile
from app.services.matching import ai, match_job
from tests.conftest import as_role

URL = "/recruiter/match/"
KEY = "sk-ant-api03-FAKE-phase3-key-0000000000"
JD = "Backend Engineer\nBasic Qualifications\n- Python\n- Docker\n- 3+ years of experience\n"


@pytest.fixture
def rec(client):
    return as_role(client, "recruiter")


# ---- job input errors are 400s with the text preserved, never 500s ------------------------------------

@pytest.mark.parametrize("pasted", [
    "https://example.com", "[1]", "[1] (https://example.com/jobs/1)", "www.example.com/job [2] [3]",
    "[docs](https://example.com)\n\n   \n[4]",
])
def test_url_or_citation_only_text_is_a_field_error_not_a_500(rec, pasted):
    resp = rec.post(URL, data={"job_text": pasted})
    page = resp.get_data(as_text=True)
    assert resp.status_code in (400,) or "docs" in pasted      # "[docs](url)" keeps its text "docs": valid input
    if resp.status_code == 400:
        assert "no readable job description" in page
        assert 'aria-invalid="true"' in page and 'aria-describedby="job-error"' in page and 'id="job-error"' in page
        assert pasted.split("\n")[0] in page.replace("&amp;", "&").replace("&#34;", '"')   # pasted text is kept


def test_a_citation_next_to_real_text_is_fine(rec):
    resp = rec.post(URL, data={"job_text": JD + "See [1] (https://example.com/ref).\n"})
    assert resp.status_code == 200 and "Python" in resp.get_data(as_text=True)


def test_uploaded_url_only_job_file_is_a_400_too(rec):
    resp = rec.post(URL, data={"job_text": "", "job_file": (io.BytesIO(b"https://example.com/job [1]"), "jd.txt")},
                    content_type="multipart/form-data")
    assert resp.status_code == 400 and "no readable job description" in resp.get_data(as_text=True)


def test_unsupported_job_file_message_lists_every_accepted_format(rec):
    resp = rec.post(URL, data={"job_text": "", "job_file": (io.BytesIO(b"x"), "jd.png")}, content_type="multipart/form-data")
    page = resp.get_data(as_text=True)
    assert resp.status_code == 400 and "PDF, Word (.docx) or text (.txt)" in page


def test_resume_upload_message_matches_its_accepted_formats(client):
    as_role(client, "uploader")
    resp = client.post("/upload/", data={"name": "A B", "email": "a@example.com", "headline": "",
                                         "resume": (io.BytesIO(b"x"), "r.txt")}, content_type="multipart/form-data")
    assert "PDF or Word (.docx)" in resp.get_data(as_text=True) and resp.status_code == 400


def test_an_unrecognised_requirement_gets_a_clear_state_and_no_made_up_title(rec):
    resp = rec.post(URL, data={"job_text": "Required: Quux!"})
    page = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "No scoreable requirements were found" in page and "no candidates were scored" in page
    assert "<dd>Required</dd>" not in page and "Role fit: Required" not in page
    assert "match-card" not in page


def test_a_store_failure_is_an_actionable_503_with_the_text_kept(rec, app, monkeypatch):
    store = app.extensions["resumedb_store"]
    monkeypatch.setattr(type(store), "list_resumes", lambda self: (_ for _ in ()).throw(OSError("db down")))
    resp = rec.post(URL, data={"job_text": JD})
    page = resp.get_data(as_text=True)
    assert resp.status_code == 503 and "couldn&#39;t be read right now" in page and "Python" in page


def test_oversized_uploads_get_a_page_with_a_way_back(tmp_path):
    app = create_app({"TESTING": True, "SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(tmp_path / "d"),
                      "MAX_CONTENT_LENGTH": 2000})
    c = app.test_client()
    as_role(c, "uploader")
    resp = c.post("/upload/", data={"name": "A B", "email": "a@example.com", "resume": (io.BytesIO(b"x" * 5000), "r.pdf")},
                  content_type="multipart/form-data", headers={"Referer": "http://localhost/upload/"})
    page = resp.get_data(as_text=True)
    assert resp.status_code == 413 and "That file is too large" in page and 'href="http://localhost/upload/"' in page


def test_missing_pages_and_server_errors_use_the_same_friendly_page(tmp_path):
    app = create_app({"TESTING": False, "SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(tmp_path / "d")})

    @app.route("/boom")
    def boom():
        raise RuntimeError("boom")

    c = app.test_client()
    as_role(c, "recruiter")
    assert "Page not found" in c.get("/recruiter/resumes/nope").get_data(as_text=True)
    resp = c.get("/boom")
    assert resp.status_code == 500 and "Something went wrong" in resp.get_data(as_text=True)


# ---- AI vs rules provenance --------------------------------------------------------------------------------

@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setenv("RESUMEDB_AI_ENABLED", "true")       # external AI is opt-in (fail-closed)
    queue, calls = [], []

    def fake_post(url, headers, payload, timeout):
        calls.append(payload)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item(payload) if callable(item) else item

    monkeypatch.setattr(ai, "_post_json", fake_post)
    return queue, calls


def reply(obj):
    return {"stop_reason": "end_turn", "content": [{"type": "text", "text": json.dumps(obj)}]}


EXTRACTION = reply({"title": "Backend Engineer", "must_have_skills": ["Python", "Docker"], "nice_to_have_skills": [],
                    "min_years": 3, "years_required": True, "education": "none", "education_required": False,
                    "education_equivalent": False, "certifications": [], "other_requirements": [],
                    "other_nice_to_have": []})


def assessment(per_label):
    """per_label: {"C1": spec} where spec is "complete", "empty", "partial", "nan", "dup", "text" or None (omitted)."""
    def handler(payload):
        user = payload["messages"][0]["content"]
        reqs = json.loads(user.split("Requirements:\n", 1)[1].split("\n\nCandidates", 1)[0])
        cands = json.loads(user.split("Candidates (anonymised):\n", 1)[1])
        out = []
        for c in cands:
            spec = per_label.get(c["label"], "complete")
            if spec is None:
                continue
            rows = [{"id": r["id"], "credit": 1, "evidence": "seen"} for r in reqs]
            if spec == "empty":
                rows = []
            elif spec == "partial":
                rows = rows[:-1]
            elif spec == "nan":
                rows[0]["credit"] = float("nan")
            elif spec == "text":
                rows[0]["credit"] = "high"
            elif spec == "dup":
                rows.append(dict(rows[0]))
            out.append({"label": c["label"], "assessments": rows})
            if spec == "dup-label":
                out.append({"label": c["label"], "assessments": rows})
        return reply({"candidates": out})
    return handler


def two_candidates():
    return [Resume(id="a", candidate_name="Ada Fake", headline="Backend Engineer", skills=["Python", "Docker"],
                   years_experience=5, text="Backend Engineer. Python and Docker. 5 years of experience."),
            Resume(id="b", candidate_name="Bo Fake", headline="Backend Engineer", skills=["Python"],
                   years_experience=2, text="Backend Engineer. Python. 2 years of experience.")]


def test_a_known_candidate_with_no_assessments_is_not_labelled_ai(api):
    queue, _ = api
    queue += [EXTRACTION, assessment({"C1": "empty", "C2": "empty"})]
    report = match_job(JD, two_candidates())
    assert report.mode == "rules" and report.ai_assessed == 0
    assert report.fallback_code == "bad_response" and report.fallback_stage == "assessment"
    assert all(m.source == "rules" for m in report.matches)


@pytest.mark.parametrize("bad", ["partial", "nan", "text", "dup"])
def test_incomplete_or_invalid_assessments_are_scored_by_rules_and_labelled(api, bad):
    queue, _ = api
    # candidates are labelled in rule-rank order: Ada (C1) first, Bo (C2) second
    queue += [EXTRACTION, assessment({"C1": "complete", "C2": bad})]
    report = match_job(JD, two_candidates())
    assert report.mode == "ai" and report.ai_assessed == 1 and report.rules_only == 1
    by = {m.candidate_name: m for m in report.matches}
    assert by["Ada Fake"].source == "ai" and by["Bo Fake"].source == "rules"
    assert "did not return a complete assessment" in by["Bo Fake"].note
    assert [m.candidate_name for m in report.matches][0] == "Ada Fake"          # AI-assessed rank first


def test_the_same_candidate_twice_is_rejected(api):
    queue, _ = api
    queue += [EXTRACTION, assessment({"C1": "complete", "C2": "dup-label"})]
    report = match_job(JD, two_candidates())
    assert {m.candidate_name: m.source for m in report.matches} == {"Ada Fake": "ai", "Bo Fake": "rules"}


def test_a_candidate_the_ai_skipped_entirely_is_scored_by_rules(api):
    queue, _ = api
    queue += [EXTRACTION, assessment({"C1": "complete", "C2": None})]
    report = match_job(JD, two_candidates())
    assert report.ai_assessed == 1 and report.rules_only == 1


def bare_client(tmp_path, candidates):
    app = create_app({"TESTING": True, "SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(tmp_path / "d"), "RESUMEDB_SEED": False})
    for r in candidates:
        app.extensions["resumedb_store"].add_resume(r)
    c = app.test_client()
    as_role(c, "recruiter")
    return c


def test_page_labels_each_score_and_counts_who_was_assessed(tmp_path, api):
    queue, _ = api
    queue += [EXTRACTION, assessment({"C1": "complete", "C2": "partial"})]
    rec = bare_client(tmp_path, two_candidates())
    page = rec.post(URL, data={"job_text": JD}).get_data(as_text=True)
    assert "Partly matched with AI" in page
    assert "Scored by AI" in page and "Scored by rules" in page
    assert "The AI assessed 1 of the" in page and "scored by the rules only" in page


def test_provider_failure_after_successful_extraction_is_reported_as_rules(tmp_path, api):
    queue, _ = api
    queue += [EXTRACTION, TimeoutError("slow")]
    rec = bare_client(tmp_path, two_candidates())
    page = rec.post(URL, data={"job_text": JD}).get_data(as_text=True)
    assert "AI matching unavailable" in page and "took too long" in page
    assert "had already read the job description" in page and "every score below comes from the rules" in page
    assert "Scored by AI" not in page and "Matched with AI" not in page


def test_no_sendable_candidates_means_no_assessment_call_and_an_honest_label(api, monkeypatch):
    queue, calls = api
    from app.services.matching import redact as redact_mod
    monkeypatch.setattr(redact_mod, "redact_resume", lambda r: r.text + "\nContact: a@example.com")   # redaction "fails"
    queue.append(EXTRACTION)
    report = match_job(JD, two_candidates())
    assert len(calls) == 0       # nothing can be sent, so not even the job description leaves (changed from 1)
    assert report.mode == "rules" and report.fallback_code == "privacy_check"


def test_libraries_above_the_shortlist_say_how_many_were_assessed(api):
    queue, _ = api
    people = [Resume(id=f"r{i:02d}", candidate_name=f"Person Number{i}", headline="Backend Engineer", skills=["Python", "Docker"],
                     years_experience=5, text="Backend Engineer. Python and Docker. 5 years of experience.") for i in range(20)]
    queue += [EXTRACTION, assessment({})]
    report = match_job(JD, people)
    assert report.library_size == 20 and report.shortlist_size == 15 and report.ai_assessed == 15
    assert "15 of the 15 shortlisted" in report.notice and "of 20 in the library" in report.notice


def test_ranking_is_stable_and_ai_candidates_rank_first(api):
    queue, _ = api
    queue += [EXTRACTION, assessment({"C1": "partial", "C2": "complete"})]
    report = match_job(JD, two_candidates())
    assert [(m.candidate_name, m.source) for m in report.matches][0][1] == "ai"
    queue += [EXTRACTION, assessment({"C1": "partial", "C2": "complete"})]
    assert [m.resume_id for m in match_job(JD, two_candidates()).matches] == [m.resume_id for m in report.matches]


# ---- caching ------------------------------------------------------------------------------------------------------

def test_pages_with_candidate_data_are_not_cacheable(client, store):
    r = store.add_resume(Resume(candidate_name="Cache Check", text="t"), StoredFile("c.pdf", "application/pdf", b"%PDF-"))
    as_role(client, "recruiter")
    paths = ["/recruiter/", f"/recruiter/resumes/{r.id}", f"/recruiter/resumes/{r.id}/file", URL, "/welcome/",
             "/recruiter/resumes/nope"]
    for path in paths:
        assert "no-store" in client.get(path).headers.get("Cache-Control", ""), path
    assert "no-store" in client.post(URL, data={"job_text": JD}).headers["Cache-Control"]
    as_role(client, "admin")
    assert "no-store" in client.get("/recruiter/admin/").headers["Cache-Control"]
    as_role(client, "uploader")
    resp = client.post("/upload/", data={"name": "A B", "email": "ab@example.com", "headline": "",
                                         "resume": (io.BytesIO(__import__("tests.fixtures_util", fromlist=["x"]).make_pdf("A B\nPython")), "r.pdf")},
                       content_type="multipart/form-data")
    assert resp.status_code == 302 and "no-store" in resp.headers["Cache-Control"]
    assert "no-store" in client.get("/upload/done").headers["Cache-Control"]


def test_static_assets_stay_cacheable(client):
    resp = client.get("/static/style.css")
    assert "no-store" not in resp.headers.get("Cache-Control", "")
