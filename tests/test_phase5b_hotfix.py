"""Regressions for the Phase 5B performance hotfix: blank runs that made redaction take minutes, a few labelled
names and requirements, and malformed identity answers. All data is synthetic."""
import io
import time

import pytest

from app import create_app
from app.services.matching.redact import privacy_findings, redact_text
from app.services.matching.sensitive import drop_invisible
from app.services.matching.text import clean_job_text
from app.services.resume_fields import extract_fields
from tests.conftest import as_role
from tests.engines import Recorder
from tests.fixtures_util import make_docx

JD = "Backend Engineer\nRequirements\n- Python\n- Docker\n"


def seconds(call):
    started = time.monotonic()
    call()
    return time.monotonic() - started


# "passport" and "iban" are followed by several optional gaps, so blanks after them used to cost n^3.
@pytest.mark.parametrize("label", ["", "passport", "iban", "contact", "name", "call me"])
@pytest.mark.parametrize("gap", ["\t", " ", "\n", "\t ", "\n\t", " \r\n", "\u00a0", "\u200b\t"])
def test_long_blank_runs_are_fast(label, gap):
    text = label + gap * (100_000 // len(gap)) + "z"
    assert seconds(lambda: privacy_findings(redact_text(text, job=True), job=True)) < 3


@pytest.mark.parametrize("unit", ["passport" + " " * 19, "iban" + "\t" * 19, "\t" * 19 + "|", "name:" + "\n" * 19])
def test_many_shorter_blank_runs_are_fast_too(unit):
    text = unit * (100_000 // len(unit))
    assert seconds(lambda: privacy_findings(redact_text(text))) < 5


@pytest.mark.parametrize("gap", ["\t", " ", "\n", "\n\t"])
def test_upload_fields_and_job_cleanup_are_fast_on_blank_runs(gap):
    text = "Python 5" + gap * (100_000 // len(gap)) + "z"
    assert seconds(lambda: extract_fields(text)) < 3 and seconds(lambda: clean_job_text(text)) < 3
    assert extract_fields(text).skills == ["Python"]


def test_shortening_blanks_keeps_lines_and_ordinary_spacing():
    columns = "Python" + " " * 15 + "Docker\n\n\n\tAWS"
    assert drop_invisible(columns) == columns
    # Joined lines would let "Contact: ..." take the requirement below it away.
    clean = redact_text("Contact: jo@mail.example" + " " * 50 + "\n" + "\t" * 50 + "Python", job=True)
    assert clean.splitlines()[-1] == "Python" and "jo@" not in clean


def test_a_blank_filled_resume_and_job_do_not_slow_the_site_down(tmp_path):
    Recorder.requests = []
    app = create_app({"TESTING": True, "SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(tmp_path), "RESUMEDB_SEED": False,
                      "MATCH_ENGINE": Recorder()})
    c = app.test_client()
    as_role(c, "uploader")
    text = "Quinta Synth\nPython" + "\t" * 40_000 + "Docker\npassport" + " " * 30_000 + "\niban" + "\t " * 10_000 + "x"
    data = {"name": "Quinta Synth", "email": "q@mail.example", "resume": (io.BytesIO(make_docx(text)), "cv.docx")}
    pages = []
    assert seconds(lambda: pages.append(c.post("/upload/", data=data))) < 5 and pages.pop().status_code == 302
    as_role(c, "recruiter")
    job = JD + "passport" + "\t" * 90_000 + "\n" + " " * 90_000 + "- AWS"
    assert seconds(lambda: pages.append(c.post("/recruiter/match/", data={"job_text": job}))) < 5
    assert pages[0].status_code == 200 and "Quinta Synth" in pages[0].get_data(as_text=True)
    sent = Recorder.requests[0]
    assert "Python" in sent.candidates[0].text and "Docker" in sent.candidates[0].text and "AWS" in sent.job.text


@pytest.mark.parametrize("line", [
    "Manager: Jenkins Synth", "Candidate: Quinta Synth", "APPLICANT: QUINTA SYNTH", "Manager: Quinta Synth", "Line manager: Quinta Synth",
    "Talent Partner: Quinta Synth", "Recruiter name: Quinta Synth", "Hiring Manager: Synth, Quinta",
    "Hiring manager: quinta synth", "Twitter/X: quintasynth", "col\tName: Quinta Synth"])
def test_labelled_names_found_by_the_audit_are_removed(line):
    assert "synth" not in redact_text(line, job=True).lower() and privacy_findings(line, job=True)


@pytest.mark.parametrize("line", [
    "GitLab: pipelines", "GitHub: pull requests", "GitHub: Copilot, GitLab: Runner", "Signal: MATLAB", "Python @lru_cache",
    "Django @login_required", "Kotlin @Composable", "JUnit @BeforeEach", "Swift @State @Binding", "Jira @mentions",
    "Signed Language Interpreting", "Candidate: Strong Communication", "Candidate: must have good references",
    "Project Manager: Agile Delivery", "Recruiter: candidate screening", "Hiring Manager: Head Office"])
def test_requirements_found_by_the_audit_are_kept(line):
    assert redact_text(line, job=True) == line and privacy_findings(line, job=True) == []


@pytest.mark.parametrize("answer", ["recruiter", ["recruiter"], 7, True, ("subject", "role"), object()])
def test_a_malformed_identity_is_treated_as_not_signed_in(tmp_path, answer):
    app = create_app({"SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(tmp_path), "RESUMEDB_SEED": False,
                      "RESUMEDB_IDENTITY": lambda request: answer})
    c = app.test_client()
    for path in ("/", "/recruiter/", "/upload/", "/recruiter/admin/"):
        r = c.get(path)
        assert r.status_code == 401 and "Sign-in required" in r.get_data(as_text=True)
    assert c.post("/recruiter/match/", data={"job_text": JD}).status_code == 400      # no session: refused by CSRF


@pytest.mark.parametrize("answer", [{}, {"role": None}, {"role": "root"}, {"role": ["admin"]}])
def test_an_identity_without_a_known_role_is_forbidden(tmp_path, answer):
    app = create_app({"SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(tmp_path), "RESUMEDB_SEED": False,
                      "RESUMEDB_IDENTITY": lambda request: {"subject": "u", **answer}})
    assert app.test_client().get("/recruiter/").status_code == 403
