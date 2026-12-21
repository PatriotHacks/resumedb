"""Phase 2: personal information must not reach either external AI request
(job extraction and candidate assessment). Synthetic people only; the provider is
stubbed, so nothing is sent anywhere."""
import json

import pytest

from app.data.models import Resume
from app.services.matching import ai, match_job
from app.services.matching import redact as redact_mod
from app.services.matching.redact import (compact_redacted, identity_values, privacy_findings,
                                          redact_text)
from tests.conftest import as_role

KEY = "sk-ant-api03-FAKE-privacy-test-key-000000"
JD = "Backend Engineer\nBasic Qualifications\n- Python\n- Docker\n- 3+ years of experience\n"


# ---- address and personal-detail patterns ----------------------------------------------

@pytest.mark.parametrize("text,gone", [
    ("Lives at 42 Wallaby Way, Sydney NSW 2000", ["Wallaby", "2000"]),
    ("Flat 3B, 22 Baker Street, London NW1 6XE", ["Baker", "NW1", "6XE", "Flat 3B"]),
    ("350 5th Avenue, New York, NY 10118", ["5th", "10118"]),
    ("1600 Pennsylvania Ave NW Apt 4", ["Pennsylvania"]),
    ("7 Elm Street, Springfield, IL 62704", ["Elm", "62704"]),
    ("15 maple court", ["maple"]),
    ("Baker Street 221B", ["221B"]),
    ("PO Box 1234, Springfield", ["1234"]),
    ("Postal code: K1A 0B1", ["K1A"]),
    ("ZIP 90210", ["90210"]),
    ("Gender: female\nPython", ["female"]),
    ("Date of birth: 3 March 1990\nPython", ["1990"]),
    ("DOB 01/02/1990", ["1990"]),
    ("Nationality - French", ["French"]),
    ("Marital status: single\nPython", ["single"]),
    ("Email: pat@example.org", ["pat@example.org"]),
    ("Phone: +44 20 7946 0958", ["7946"]),
    ("Mailing address: somewhere secret", ["secret"]),
])
def test_addresses_and_personal_details_are_removed(text, gone):
    out = redact_text(text)
    for item in gone:
        assert item not in out, (item, out)
    assert privacy_findings(out) == []


@pytest.mark.parametrize("text", [
    "Led a team of 5 years on the way to a launch",
    "Managed 12 projects over 3 years",
    "Handled 1200 customers per day with 10 users online",
    "Built 3 microservices in Python and Docker",
    "Experienced engineer: 8 years of Python",
    "Improved latency by 40 percent across 15 services",
    "Worked at Park Systems on Main projects",
])
def test_ordinary_sentences_are_left_alone(text):
    assert redact_text(text) == text


def test_compact_drops_empty_headers_but_keeps_content():
    out = compact_redacted("[redacted]\n[redacted] | [redacted]\n\nPython developer\n[redacted]\nBuilt APIs")
    assert out == "Python developer\nBuilt APIs"


def test_identity_gate_finds_leftovers():
    r = Resume(candidate_name="Pat Fake", email="pat@example.org", phone="(555) 010-7777", location="Springfield, IL",
               text="x")
    ids = identity_values(r)
    assert privacy_findings("Worked with Pat Fake on APIs", ids) == ["name or contact value"]
    assert privacy_findings("Based in Springfield", ids) == ["name or contact value"]
    assert privacy_findings("Python and Docker, 5 years", ids) == []


# ---- the two outbound requests ------------------------------------------------------------

SENTINELS = {
    "name": "Quentin Zzyzx",
    "email": "quentin.zzyzx@example.org",
    "phone": "(555) 013-7777",
    "street": "9137 Quillfeather Boulevard",
    "city": "Zorbaville",
    "postal": "ZB1 9XY",
    "dob": "Date of birth: 4 April 1987",
}


def sentinel_resume(**over):
    s = SENTINELS
    text = (f"{s['name']}\n{s['email']} | {s['phone']}\n{s['street']}, {s['city']} {s['postal']}\n"
            f"{s['dob']}\nGender: male\nNationality: Zorbavian\n\n"
            "Backend Engineer\nSkills\nPython, Docker, PostgreSQL\n"
            "Experience\nBackend Engineer, Acme, 2019 - 2024\n- Built Python services in Docker.\n"
            f"Referee: {s['name']}'s manager, reachable at {s['email']}\n")
    base = dict(id="q1", candidate_name=s["name"], email=s["email"], phone=s["phone"], location="",
                headline="Backend Engineer", skills=["Python", "Docker", "PostgreSQL"], years_experience=5, text=text)
    base.update(over)
    return Resume(**base)


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setenv("RESUMEDB_AI_ENABLED", "true")       # external AI is opt-in (fail-closed)
    calls = []

    def fake_post(url, headers, payload, timeout):
        calls.append(payload)
        user = payload["messages"][0]["content"]
        if "Job description:" in user:
            return {"stop_reason": "end_turn", "content": [{"type": "text", "text": json.dumps({
                "title": "Backend Engineer", "must_have_skills": ["Python", "Docker"], "nice_to_have_skills": [],
                "min_years": 3, "years_required": True, "education": "none", "education_required": False,
                "education_equivalent": False, "certifications": [], "other_requirements": [],
                "other_nice_to_have": []})}]}
        reqs = json.loads(user.split("Requirements:\n", 1)[1].split("\n\nCandidates", 1)[0])
        cands = json.loads(user.split("Candidates (anonymised):\n", 1)[1])
        return {"stop_reason": "end_turn", "content": [{"type": "text", "text": json.dumps({"candidates": [
            {"label": c["label"], "assessments": [{"id": r["id"], "credit": 1, "evidence": "seen"} for r in reqs]}
            for c in cands]})}]}

    monkeypatch.setattr(ai, "_post_json", fake_post)
    return calls


def test_a_synthetic_address_with_no_structured_location_never_reaches_either_request(api):
    job = JD + f"Contact the recruiter: {SENTINELS['email']} or {SENTINELS['phone']}, 1 Hiring Street, Zorbaville\n"
    report = match_job(job, [sentinel_resume()])
    assert report.mode == "ai" and len(api) == 2
    for label, payload in zip(("job extraction", "candidate assessment"), api):
        body = json.dumps(payload)
        for what, value in SENTINELS.items():
            for piece in value.replace("Date of birth: ", "").split():
                if len(piece) >= 4 and piece not in ("born", "April"):
                    assert piece not in body, f"{what} leaked in {label}: {piece}"
        for word in ("Zorbavian", "Gender", "Nationality", "Hiring Street"):
            assert word not in body, f"{word} leaked in {label}"


def test_skill_evidence_survives_redaction_in_the_request(api):
    match_job(JD, [sentinel_resume()])
    cand = json.loads(api[1]["messages"][0]["content"].split("Candidates (anonymised):\n", 1)[1])[0]
    assert set(cand) == {"label", "headline", "skills", "years_experience", "resume_text"}   # nothing else is sent
    assert cand["label"] == "C1" and cand["skills"] == ["Python", "Docker", "PostgreSQL"]
    assert "Built Python services in Docker" in cand["resume_text"] and "Backend Engineer, Acme" in cand["resume_text"]
    assert not cand["resume_text"].startswith("[redacted]")             # the empty header block is dropped
    reqs = json.loads(api[1]["messages"][0]["content"].split("Requirements:\n", 1)[1].split("\n\nCandidates", 1)[0])
    assert {k for r in reqs for k in r} == {"id", "requirement", "importance"}


def test_conflicting_or_missing_structured_identity_is_still_safe(api):
    # Structured fields disagree with the text (wrong name/email recorded, empty phone).
    r = sentinel_resume(candidate_name="Someone Else", email="other@example.com", phone="")
    report = match_job(JD, [r])
    body = json.dumps(api)
    assert "quentin.zzyzx" not in body and "9137" not in body and "Quillfeather" not in body
    assert "013-7777" not in body and "ZB1 9XY" not in body


def test_the_privacy_gate_withholds_a_candidate_when_redaction_fails(api, monkeypatch):
    # If redaction ever failed to remove identifying text, that candidate must not be sent.
    monkeypatch.setattr(redact_mod, "redact_resume", lambda resume: resume.text)
    report = match_job(JD, [sentinel_resume(), sentinel_resume(id="q2", candidate_name="Clean Person", email="c@example.com",
                                                                phone="", text="Backend Engineer. Python and Docker. 5 years of experience.")])
    sent = json.dumps(api)
    assert "Zzyzx" not in sent and "Quillfeather" not in sent
    by = {m.candidate_name: m for m in report.matches}
    assert "Quentin Zzyzx" in by and by["Quentin Zzyzx"].note and "not sent to the AI" in by["Quentin Zzyzx"].note
    assert report.flagged >= 1 and report.mode == "ai"


def test_job_text_that_still_looks_personal_fails_closed_to_rules(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setattr(ai, "_post_json", lambda *a, **k: pytest.fail("sent text that failed the privacy check"))
    monkeypatch.setattr(ai, "redact_text", lambda text, **k: text + "\nGender: male")   # a redactor that misses a line
    report = match_job(JD, [sentinel_resume()])
    assert report.mode == "rules" and report.fallback_code == "privacy_check"


# ---- the explicit switch ------------------------------------------------------------------------

@pytest.mark.parametrize("value", ["false", "0", "off", "no", "FALSE"])
def test_the_switch_turns_external_ai_off_even_with_a_key(client, monkeypatch, value):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setenv("RESUMEDB_AI_ENABLED", value)
    monkeypatch.setattr(ai, "_post_json", lambda *a, **k: pytest.fail("called Anthropic while the switch was off"))
    as_role(client, "recruiter")
    page = client.post("/recruiter/match/", data={"job_text": JD}).get_data(as_text=True)
    assert "Rule-based matching" in page and "external AI is switched off" in page
    assert "Matched with AI" not in page and KEY not in page


def test_with_no_key_there_are_zero_outbound_calls(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(ai, "_post_json", lambda *a, **k: pytest.fail("outbound call without a key"))
    assert match_job(JD, [sentinel_resume()]).mode == "rules"


@pytest.mark.ai_default
def test_switch_defaults_to_off_fail_closed(monkeypatch):
    # Changed in the 75/100 remediation: external AI is opt-in. (Was "defaults to on".)
    monkeypatch.delenv("RESUMEDB_AI_ENABLED", raising=False)
    assert not ai.switch_on()
    for value in ("", "maybe", "ture", "enabled?"):
        monkeypatch.setenv("RESUMEDB_AI_ENABLED", value)
        assert not ai.switch_on()
    for value in ("true", "TRUE", "1", "yes", "on"):
        monkeypatch.setenv("RESUMEDB_AI_ENABLED", value)
        assert ai.switch_on()


@pytest.mark.parametrize("line", [
    "Race condition debugging in Python threads",
    "Health information systems engineer",
    "Photo editing pipeline built with OpenCV",
    "Age of Empires modding community moderator",
    "Passport integration service for airline APIs",
    "Sex-disaggregated data analysis in R",
])
def test_lines_that_merely_start_with_a_sensitive_word_are_kept(line):
    assert redact_text(line) == line
