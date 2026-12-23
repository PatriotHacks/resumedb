"""AI-assisted matching, with the HTTP call mocked. Never touches the network."""
import json
import urllib.error

import pytest

from app.data.models import Resume
from app.seed.sample_resumes import SAMPLE_RESUMES
from app.services.matching import ai, match_job

JD = "Senior Python backend engineer, Django/PostgreSQL/AWS, 5+ years. Fintech experience required."

AI_REQUIREMENTS = {
    "title": "Senior Python Backend Engineer",
    "must_have_skills": ["Python", "Django", "postgres", "AWS"],
    "nice_to_have_skills": ["Redis"],
    "min_years": 5,
    "years_required": True,
    "education": "bachelor",
    "education_required": False,
    "certifications": [],
    "other_requirements": ["Fintech experience"],
    "other_nice_to_have": [],
}


@pytest.fixture
def resumes():
    return [Resume(**d, id=f"r{i:02d}") for i, d in enumerate(SAMPLE_RESUMES)]


@pytest.fixture
def fake_api(monkeypatch):
    """Enable AI with a fake key and capture every request; responses are queued."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)
    calls, responses = [], []

    def fake_post(url, headers, payload, timeout):
        calls.append({"url": url, "headers": headers, "payload": payload, "timeout": timeout})
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        if callable(r):
            r = r(payload)
        return r

    monkeypatch.setattr(ai, "_post_json", fake_post)
    return calls, responses


def text_reply(obj, stop="end_turn"):
    body = obj if isinstance(obj, str) else json.dumps(obj)
    return {"type": "message", "stop_reason": stop, "content": [{"type": "text", "text": body}]}


def assessment_reply(payload):
    """Fake assessor: full credit on everything for C1, half for the rest."""
    user = payload["messages"][0]["content"]
    reqs = json.loads(user.split("Requirements:\n", 1)[1].split("\n\nCandidates", 1)[0])
    cands = json.loads(user.split("Candidates (anonymised):\n", 1)[1])
    return text_reply({"candidates": [
        {"label": c["label"],
         "assessments": [{"id": r["id"], "credit": 1 if c["label"] == "C1" else 0.5, "evidence": "seen"}
                         for r in reqs]}
        for c in cands]})


def test_no_key_means_rules(monkeypatch, resumes):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(ai, "_post_json", lambda *a, **k: pytest.fail("network call without key"))
    report = match_job(JD, resumes)
    assert report.mode == "rules"
    assert "ANTHROPIC_API_KEY" in report.notice


def test_ai_path_and_request_format(fake_api, resumes):
    calls, responses = fake_api
    responses += [text_reply(AI_REQUIREMENTS), assessment_reply]
    report = match_job(JD, resumes)

    assert report.mode == "ai" and not report.warning
    assert report.requirements.source == "ai"
    assert "PostgreSQL" in report.requirements.must_have_skills       # canonicalised
    assert report.requirements.other == ["Fintech experience"]
    assert len(report.matches) == 5
    assert report.matches[0].score == 100

    first = calls[0]
    assert first["url"] == "https://api.anthropic.com/v1/messages"
    assert first["headers"]["x-api-key"] == "test-key-not-real"
    assert first["headers"]["anthropic-version"]
    assert first["payload"]["model"] == "claude-opus-5-5"
    assert first["payload"]["output_config"]["format"]["type"] == "json_schema"
    assert first["timeout"] > 0
    # Shortlist of at most 15 candidates sent for assessment.
    cands = json.loads(calls[1]["payload"]["messages"][0]["content"].split("Candidates (anonymised):\n", 1)[1])
    assert 0 < len(cands) <= 15


def test_ai_payload_contains_no_identity(fake_api, resumes):
    calls, responses = fake_api
    responses += [text_reply(AI_REQUIREMENTS), assessment_reply]
    match_job(JD, resumes)
    sent = json.dumps([c["payload"] for c in calls])
    for r in resumes:
        for part in r.candidate_name.replace("-", " ").split():
            assert part not in sent, part
        assert r.email not in sent
        assert r.phone not in sent
        assert r.location not in sent
        for loc_part in r.location.split(","):
            assert loc_part.strip() not in sent, loc_part
        assert r.id not in sent       # candidates are sent under anonymous labels


def test_model_from_env(fake_api, monkeypatch, resumes):
    calls, responses = fake_api
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-haiku-5-5")
    responses += [text_reply(AI_REQUIREMENTS), assessment_reply]
    match_job(JD, resumes)
    assert calls[0]["payload"]["model"] == "claude-haiku-5-5"


@pytest.mark.parametrize("failure", [
    urllib.error.URLError("timed out"),
    TimeoutError("timed out"),
    text_reply("this is not json"),
    text_reply({"unexpected": True}),
    text_reply("{}", stop="refusal"),
])
def test_requirement_extraction_failure_falls_back(fake_api, resumes, failure):
    calls, responses = fake_api
    responses.append(failure)
    report = match_job(JD, resumes)
    assert report.mode == "rules"
    assert "rule-based" in report.warning
    assert report.matches[0].candidate_name == "Avery Quinlan"
    assert len(calls) == 1


def test_a_matching_warning_is_announced_as_an_alert(client, monkeypatch):
    from app.views import matching

    def warned(*args, **kw):
        report = match_job(*args, **kw)
        report.warning, report.fallback_code = "Something went wrong.", ""
        return report
    monkeypatch.setattr(matching, "match_job", warned)
    client.post("/preview-role", data={"role": "recruiter"})
    page = client.post("/recruiter/match/", data={"job_text": JD}).get_data(as_text=True)
    assert '<div class="flash flash-error" role="alert">Something went wrong.</div>' in page


def test_assessment_failure_falls_back(fake_api, resumes):
    calls, responses = fake_api
    responses += [text_reply(AI_REQUIREMENTS), text_reply("{not json")]
    report = match_job(JD, resumes)
    assert report.mode == "rules"
    assert "rule-based" in report.warning
    assert report.requirements.source == "ai"
    assert report.matches[0].candidate_name == "Avery Quinlan"
    assert "not scored without AI" in report.notice   # "Fintech experience"


def test_real_urlopen_error_is_caught(monkeypatch, resumes):
    """Exercise the real _post_json with urlopen patched to fail (no network)."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")

    def boom(*a, **k):
        raise urllib.error.URLError("no network in tests")

    monkeypatch.setattr(ai.urllib.request, "urlopen", boom)
    report = match_job(JD, resumes)
    assert report.mode == "rules" and report.warning
