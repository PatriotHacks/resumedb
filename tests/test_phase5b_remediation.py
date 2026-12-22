"""Regressions for the targeted Phase 5B audit: privacy leaks, requisition numbers, requirements removed by
mistake, environment names, mutation isolation and CSRF rotation. All data is synthetic. Passing shows that
these written forms are handled, not that text is anonymous."""
import io
import json
import re
import time

import pytest

from app import create_app
from app.data.models import Resume
from app.matching_engine import EngineResponse
from app.services.matching import match_job, pipeline
from app.services.matching.contacts import contact_values, header_names
from app.services.matching.redact import build_profile, privacy_findings, redact_text, strip_markers
from tests.conftest import as_role
from tests.engines import Recorder, SkillCountEngine
from tests.fixtures_util import make_docx, make_pdf

URL = "/recruiter/match/"
JD = "Backend Engineer\nBasic Qualifications\n- Python\n- Docker\n- 3+ years of experience\n"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in ("ANTHROPIC_API_KEY", "RESUMEDB_AI_ENABLED", "RESUMEDB_MATCH_ENGINE", "RESUMEDB_MATCH_ENGINE_FALLBACK",
                "RESUMEDB_ENV", "RESUMEDB_COOKIE_SECURE", "RESUMEDB_COOKIE_SAMESITE"):
        monkeypatch.delenv(var, raising=False)
    Recorder.requests = []


def make_app(tmp_path, engine=None, **config):
    cfg = {"TESTING": True, "SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(tmp_path / "d"), **config}
    if engine is not None:
        cfg["MATCH_ENGINE"] = engine
    return create_app(cfg)


def resume(i=1, **kw):
    base = dict(id=f"r{i}", candidate_name=f"Synth Person{i}", headline="Backend Engineer", skills=["Python", "Docker"],
                years_experience=5, text="Backend Engineer. Python and Docker. 5 years of experience.")
    base.update(kw)
    return Resume(**base)


def sent():
    return json.dumps([r.to_dict() for r in Recorder.requests], ensure_ascii=False)


# ---- Priority 1: privacy leaks ---------------------------------------------------------------------------------

LEAKS = [
    # telephone formats
    ("Call 98765 43210", "43210"), ("Ring 98765-43210 today", "43210"), ("98765.43210", "43210"),
    ("(98765) 43210 mobile, call 98765 43210", "98765 43210"), ("+91 98765 43210", "43210"),
    ("44 20 7946 0958", "7946"), ("20 7946 0958", "7946"), ("Tel: 7946 0958", "7946"), ("+49 (0)30 1234 5678", "1234"),
    ("+971 50 123 4567", "4567"),
    # Unicode dashes, spaces, digits and invisible characters
    ("Call 555\u2010010\u20104477", "4477"), ("Call 555\u2011010\u20114477", "4477"), ("Call 555\u2013010\u20134477", "4477"),
    ("Call 555\u2014010\u20144477", "4477"), ("Call +44 20\u22127946\u22120958", "7946"), ("98765\u201343210", "43210"),
    ("Call 555\u00a0010\u00a04477", "4477"), ("Call 555 \u2013 010 \u2013 4477", "4477"), ("Call 555\u200b-010-\u200b4477", "4477"),
    ("Call \uff15\uff15\uff15\uff0d\uff10\uff11\uff10\uff0d\uff14\uff14\uff17\uff17", "\uff14\uff14\uff17\uff17"),
    # personal domains with a country code
    ("janesynth.co.nz", "janesynth"), ("synthperson.co.in/cv", "synthperson"), ("synthperson.org.za", "synthperson"),
    ("synthperson.com.sg", "synthperson"), ("me.synthperson.in", "synthperson"), ("synth-person.co.ke/work", "synth-person"),
    # usernames
    ("Twitter @synthy", "synthy"), ("IG: synthy", "synthy"), ("Signal: synthy99", "synthy99"), ("Skype ID: live:synthy", "synthy"),
    ("Discord username: synth#1234", "synth"), ("Telegram handle synthy", "synthy"), ("Telegram: t.me/synthy", "synthy"),
    ("Follow me @synth_coder", "synth_coder"), ("LinkedIn: /in/synth-jordan", "synth-jordan"), ("WeChat ID: synthy", "synthy"),
    ("LINE ID: synthy", "synthy"), ("Username: synthcoder", "synthcoder"),
    # labelled names
    ("Name: JORDAN SYNTHETIC", "SYNTHETIC"), ("Full Name - jordan synthetic", "synthetic"), ("Surname: SYNTHETIC", "SYNTHETIC"),
    ("HIRING MANAGER: JORDAN SYNTHETIC", "JORDAN"), ("Reports to CASEY PLACEHOLDER", "CASEY"),
    ("Recruiter - JORDAN O'SYNTH", "SYNTH"), ("Point of contact: Jos\u00e9 N\u00fa\u00f1ez", "N\u00fa\u00f1ez"),
    ("Hiring manager: Jordan Synthetic Director", "Synthetic"), ("Contact Jordan Synthetic for details", "Synthetic"),
    ("Contact Jordan Synthetic Manufacturing", "Synthetic"), ("Dr. JORDAN SYNTHETIC", "SYNTHETIC"),
    ("Emergency contact: Jordan de la Synth", "Synth"),
    # bank and identity numbers
    ("GB82 WEST 1234 5698 7654 32", "5698"), ("DE89370400440532013000", "3704"), ("fr1420041010050500013m02606", "2004"),
    ("GB82\u2013WEST\u20131234\u20135698\u20137654\u201332", "5698"), ("IBAN number: GB82 WEST 1234 5698 7654 3", "5698"),
    ("Card 4111 1111 1111 1111", "1111"), ("Emirates ID 784-1990-1234567-1", "1234567"), ("Aadhaar: 1234 5678 9012", "5678"),
    ("Driving licence SYNTH901010", "901010"),
]


@pytest.mark.parametrize("line,secret", LEAKS)
def test_leaks_are_closed_in_jobs_resumes_the_gate_and_what_an_engine_receives(line, secret):
    clean = redact_text("Python developer\n" + line, job=True)
    assert secret not in clean and "Python developer" in clean and not privacy_findings(clean, job=True)
    assert privacy_findings(line, job=True) and privacy_findings(line)            # the gate sees it unaided
    report = match_job(JD + line + "\n", [resume(text=f"Backend Engineer. Python.\n{line}\n5 years.")], engine=Recorder())
    assert not report.separate and not report.job_withheld and Recorder.requests
    assert secret not in sent() and "Python" in sent()


HEADER = ("JORDAN Q SYNTHETIC\nBackend Engineer\njsynth.dev | github.com/synthcoder | 98765\u201143210\n"
          "jordan.synthetic77@mail.example\n\nEXPERIENCE\nPython and Docker. 5 years of experience.\n")
BODY = ("Maintainer of the synthcoder/queue package on PyPI.\nRing 9 8 7 6 5 4 3 2 1 0 after six.\n"
        "Forum user jordan.synthetic77.\nTalk by Quentin Synthetic.\nSigned, JORDAN\n")


def test_contact_values_from_the_header_are_removed_everywhere():
    r = resume(candidate_name="Jordan S", email="other@mail.example", text=HEADER + BODY, headline="Engineer (synthcoder)")
    profile = build_profile(r)
    out = profile.text + profile.headline
    for secret in ("synthcoder", "jsynth", "synthetic77", "9 8 7", "43210", "JORDAN", "SYNTHETIC", "Synthetic"):
        assert secret not in out, secret
    for kept in ("Backend Engineer", "Python and Docker", "5 years of experience", "PyPI"):
        assert kept in out, kept


def test_header_values_that_are_skills_or_job_words_are_not_removed_from_the_document():
    r = resume(email="python@mail.example", text="github.com/docker | contact@marketing.dev | sales.example\nBackend Engineer\n"
               "Python and Docker, sales and marketing. 2019-2024")
    assert contact_values(r) == []
    assert "Python and Docker, sales and marketing. 2019-2024" in build_profile(r).text


def test_a_job_title_at_the_top_is_not_taken_for_a_name():
    for title in ("Senior Data Engineer", "Curriculum Vitae", "Clinical Nurse", "Machine Learning"):
        assert header_names(resume(text=title + "\nPython", email="data.engineer@mail.example")) == []


@pytest.mark.parametrize("name,build", [("cv.pdf", make_pdf), ("cv.docx", make_docx)])
def test_an_uploaded_resume_reaches_a_replacement_engine_without_personal_details(tmp_path, name, build):
    app = make_app(tmp_path, Recorder(), RESUMEDB_SEED=False)
    c = app.test_client()
    as_role(c, "uploader")
    text = ("JORDAN SYNTHETIC\nBackend Engineer\n98765 43210 | janesynth.co.nz | Skype ID: live:synthy\n"
            "github.com/synthcoder\nIBAN: GB82 WEST 1234 5698 7654 32\nSKILLS\nPython, Docker\nEXPERIENCE\n"
            "Engineer, Salesforce.com, 2019 - 2024\nAuthor of synthcoder tools\nReports to CASEY PLACEHOLDER\n")
    r = c.post("/upload/", data={"name": "Jordan Synthetic", "email": "jo@mail.example",
                                 "resume": (io.BytesIO(build(text)), name)}, content_type="multipart/form-data")
    assert r.status_code == 302
    as_role(c, "recruiter")
    jd = JD + "- Booking.com experience\nHIRING MANAGER: MORGAN SPECIMEN\nJob ID 555-010-4477\n"
    page = c.post(URL, data={"job_text": jd}).get_data(as_text=True)
    assert "Jordan Synthetic" in page                                              # the recruiter still sees who it is
    payload = sent()
    assert Recorder.requests and Recorder.requests[0].candidates
    for secret in ("JORDAN", "SYNTHETIC", "43210", "janesynth", "synthy", "synthcoder", "5698", "CASEY", "MORGAN", "4477"):
        assert secret not in payload, secret
    for kept in ("Python", "Docker", "Salesforce.com", "Booking.com", "2019 - 2024"):
        assert kept in payload, kept


# ---- Priority 2: requisition numbers ---------------------------------------------------------------------------

@pytest.mark.parametrize("line", ["Requisition ID 555-010-4477", "Job ID: (555) 010-4477", "Req # 020 7946 0958",
                                  "Job ID 98765 43210", "Req: +44 20 7946 0958", "Job number 0044 20 7946 0958",
                                  "Posting number 555\u2011010\u20114477", "Job ID 971 50 123 4567", "Job ID 07700900123",
                                  "Vacancy no. 555.010.4477", "Req # 2024-555-010-4477", "Job ID 20 7946 0958"])
def test_a_job_id_label_does_not_protect_a_phone_number(line):
    clean = redact_text(line, job=True)
    assert "[redacted]" in clean and not re.search(r"4477|0958|43210|4567|0900", clean)
    assert "phone number" in privacy_findings(line, job=True)


@pytest.mark.parametrize("line", ["Requisition ID 2024-555-1234", "Req #5552014477", "Job number: 4455667788", "Job ID 62704",
                                  "Requisition ID: REQ-2024-00123", "Req JR-0012345", "Req #0000123456"])
def test_real_requisition_ids_are_kept(line):
    assert redact_text(line, job=True) == line and privacy_findings(line, job=True) == []


# ---- Priority 3: requirements that must survive ----------------------------------------------------------------

REQUIREMENTS = [
    "Salesforce.com administration", "Booking.com experience", "web.dev performance audits", "Contact Lens Manufacturing",
    "CONTACT LENS MANUFACTURING", "Contact-lens fitting", "Contact Center Operations", "Attention Based Models",
    "Reference Data Management", "Mobile-first design and Email-marketing campaigns", "Home-based care visits",
    "Mobile: Swift, Kotlin", "GitHub: Actions, Copilot", "LinkedIn: Recruiter, Sales Navigator", "Signal processing",
    "Handle: customer escalations", "drive-in/walk-in clinics", "Spring @Autowired and @Transactional", "@angular/core packages",
    "ISO 13485 14971 27001", "ISO 9001 14001 45001", "Salary 50000-75000", "Scale to 10000 users", "06/2019 - 03/2021",
    "Mobile 2019 - 2024", "Reports to Regional Sales Director", "Reports to: Clinical Lab Manager",
    "REPORTS TO CLINICAL NURSE SUPERVISOR", "REFERENCES AVAILABLE ON REQUEST", "ATTENTION TO DETAIL", "MR Imaging Technologist",
    "DR Failover Testing", "Company name: Acme Widgets", "Name: Platform Engineer", "Node.js, Vue.js, D3.js, schema.org",
    "teams.In addition you will lead", "IP 192.168.10.100", "Jan 2019\u2013Mar 2021", "PCI DSS 4.0, SOC 2 Type II",
]


@pytest.mark.parametrize("line", REQUIREMENTS)
def test_requirements_are_left_alone(line):
    assert strip_markers(redact_text(line, job=True)) == line
    assert privacy_findings(line, job=True) == []


@pytest.mark.parametrize("line,secret", [
    ("salesforce.com/synthperson", "synthperson"), ("synthperson.salesforce.com", "synthperson"),
    ("booking.com/synthperson", "synthperson"), ("jo@salesforce.com", "jo@"), ("synthperson.web.dev", "synthperson"),
    ("Contact: Lens Jordan", "Jordan"), ("GitHub: synthcoder", "synthcoder"), ("Contact Jordan Lens", "Jordan")])
def test_the_exceptions_are_not_a_way_around_the_checks(line, secret):
    assert secret not in redact_text(line, job=True)


def test_kept_requirements_are_scored_by_the_builtin_matcher():
    report = match_job("CRM Administrator\nRequirements\n- Salesforce.com administration\n",
                       [resume(1, skills=["Salesforce"], text="CRM Administrator. Salesforce.")])
    assert [m.requirement for m in report.matches[0].met if "Salesforce" in m.requirement]


# ---- Priority 4: environment names ----------------------------------------------------------------------------

@pytest.mark.parametrize("value", ["prod", " PROD ", "Production"])
def test_prod_gets_the_production_checks(tmp_path, monkeypatch, value):
    monkeypatch.setenv("RESUMEDB_ENV", value)
    from app import _cookie_settings
    assert _cookie_settings()["SESSION_COOKIE_SECURE"] is True
    with pytest.raises(RuntimeError, match="Refusing to start in production"):
        create_app({"RESUMEDB_DATA_DIR": str(tmp_path)})


@pytest.mark.parametrize("value", ["prd", "live", "staging", "productoin", "1"])
def test_an_unknown_environment_refuses_to_start(tmp_path, monkeypatch, value):
    monkeypatch.setenv("RESUMEDB_ENV", value)
    with pytest.raises(RuntimeError, match="RESUMEDB_ENV must be"):
        create_app({"RESUMEDB_DATA_DIR": str(tmp_path)})


def test_production_asked_for_in_app_config_is_not_ignored(tmp_path):
    with pytest.raises(RuntimeError, match="Refusing to start in production"):
        make_app(tmp_path, RESUMEDB_ENV="prod")


@pytest.mark.parametrize("value", ["", "dev", "development"])
def test_development_names_still_work(tmp_path, monkeypatch, value):
    monkeypatch.setenv("RESUMEDB_ENV", value)
    assert make_app(tmp_path).config["RESUMEDB_ENV"] == "development"


# ---- Priority 4: an engine that changes its input --------------------------------------------------------------

class Vandal(SkillCountEngine):
    """Rewrites everything it was given, then fails in the chosen way."""
    engine_id, display_name = "vandal", "Vandal"

    def __init__(self, how):
        self.how = how

    def match(self, request):
        for c in request.candidates:
            object.__setattr__(c, "text", "nothing")
            object.__setattr__(c, "skills", ())
            object.__setattr__(c, "years_experience", 0)
            object.__setattr__(c, "candidate_id", "cand-9999")
        object.__setattr__(request.job, "text", "Astronaut\nRequirements\n- Welding")
        object.__setattr__(request, "candidates", request.candidates[:1])
        object.__setattr__(request, "top_n", 1)
        if self.how == "raise":
            raise RuntimeError("boom")
        if self.how == "slow":
            time.sleep(0.6)
        return "not a response" if self.how == "invalid" else EngineResponse(results=[])


def ranking(report):
    return [(m.resume_id, m.raw_score, [r.requirement for r in m.met]) for m in report.matches]


@pytest.mark.parametrize("how", ["raise", "invalid", "slow"])
def test_the_fallback_gets_an_unmodified_request(monkeypatch, how):
    rs = [resume(1), resume(2, skills=["Python"], text="Backend Engineer. Python. 5 years of experience.")]
    if how == "slow":
        monkeypatch.setattr(pipeline, "_timeout", lambda: 0.2)
    report = match_job(JD, rs, engine=Vandal(how))
    assert report.engine_error and report.engine_id == "builtin"
    monkeypatch.undo()
    assert ranking(report) == ranking(match_job(JD, rs)) and len(report.matches) == 2


def test_an_engine_cannot_invent_ids_by_changing_the_request():
    class Renamer(SkillCountEngine):
        def match(self, request):
            object.__setattr__(request.candidates[0], "candidate_id", "cand-9999")
            return super().match(request)
    report = match_job(JD, [resume(1), resume(2)], engine=Renamer())
    assert report.engine_error["code"] == "invalid_output" and len(report.matches) == 2


# ---- Priority 4: CSRF tokens follow the authorization context --------------------------------------------------

def token_of(client, path="/welcome/"):
    return re.search(r'name="csrf_token" value="([^"]+)"', client.get(path).get_data(as_text=True)).group(1)


def test_the_token_changes_with_the_preview_role(tmp_path):
    c = make_app(tmp_path, CSRF_ENABLED=True).test_client()
    old = token_of(c)
    assert token_of(c) == old                                                       # stable while nothing changes
    c.post("/preview-role", data={"role": "recruiter", "csrf_token": old})
    assert token_of(c) == old                                                       # same role: not a change
    assert c.post("/preview-role", data={"role": "admin", "csrf_token": old}).status_code == 302
    assert c.post(URL, data={"job_text": JD, "csrf_token": old}).status_code == 400
    new = token_of(c)
    assert new != old and c.post(URL, data={"job_text": JD, "csrf_token": new}).status_code == 200
    c.post("/preview-role", data={"role": "recruiter", "csrf_token": new})
    assert token_of(c) not in (old, new)                                            # going back doesn't revive it


@pytest.mark.parametrize("change", [{"role": "admin"}, {"subject": "user-2"}])
def test_the_token_changes_with_the_verified_identity(tmp_path, change):
    who = {"subject": "user-1", "role": "recruiter"}
    c = make_app(tmp_path, CSRF_ENABLED=True, RESUMEDB_IDENTITY=lambda request: dict(who)).test_client()
    old = token_of(c, URL)
    assert c.post(URL, data={"job_text": JD, "csrf_token": old}).status_code == 200
    who.update(change)
    assert c.post(URL, data={"job_text": JD, "csrf_token": old}).status_code == 400
    assert c.post(URL, data={"job_text": JD, "csrf_token": token_of(c, URL)}).status_code == 200


def test_the_session_does_not_hold_the_subject(tmp_path):
    c = make_app(tmp_path, CSRF_ENABLED=True,
                 RESUMEDB_IDENTITY=lambda request: {"subject": "user-1", "role": "recruiter"}).test_client()
    token_of(c, URL)
    with c.session_transaction() as s:
        assert s["_csrf_ctx"] and "user-1" not in json.dumps(dict(s))


# ---- new patterns must stay fast on hostile input --------------------------------------------------------------

@pytest.mark.parametrize("unit", ["@a", "@a ", "GB82", "GB82 ", "iban ", "Name: ", "name\t", "contact Aa ", "CONTACT: AA ",
                                  "skype id ", "1234 ", "12345-", "call 1", "a.co.", "/in/", "\u2011", "O'", "0-", "tel me "])
def test_the_new_patterns_are_fast_on_hostile_input(unit):
    text = unit * (200_000 // len(unit))
    started = time.monotonic()
    privacy_findings(redact_text(text, job=True), job=True)
    build_profile(resume(text=text))
    assert time.monotonic() - started < 10
