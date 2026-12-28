"""The findings of the two audits of the QA remediation: contact details in guessed headlines, short names joined to the next
word, deletes and uploads that overlap, the memory limit at the end of a read, certificates that are not held, ties and months.
Synthetic people only."""
import io
import stat
import sys

import pytest

from app import processes
from app.data import DuplicateFile
from app.data.models import Resume, StoredFile
from app.matching_engine import CandidateResult, EngineResponse, MatchEngine
from app.services.matching import match_job
from app.services.matching.redact import build_profile, identity_values, privacy_findings
from app.services.matching.requirements import Requirement
from app.services.matching.scoring import _check
from app.services.resume_fields import find_headline, find_years_experience
from app.views import uploader
from tests.conftest import as_role
from tests.fixtures_util import make_docx
from tests.test_phase8e_reader_memory import LIMIT, heavy  # noqa: F401  (fixture)
from tests.test_qa_search_and_upload import app, client, page, store  # noqa: F401  (fixtures)

FORM = {"name": "Pat Fakename", "email": "pat@mail.example", "headline": ""}


def upload(c, content, **fields):
    return c.post("/upload/", data={**FORM, **fields, "resume": (io.BytesIO(content), "cv.docx")})


# ---- A headline read from the file --------------------------------------------------------------------------------

def _below_the_first_lines(first):
    """A resume whose only job title begins the first position, past the lines where a headline is looked for first."""
    notes = ["Notes about the work done there and elsewhere, at some length."] * 8
    return "\n".join(["Pat Fakename", *notes, "Experience", first, "Cedar Ltd", "2019 - 2024"])


@pytest.mark.parametrize("first, kept", [
    ("Technician contact@example.test", ""),
    ("Technician +1 202-555-0108", ""),
    ("Technician 202 55 50 10 88", ""),
    ("Technician patfake.dev", ""),
    ("Technician", "Technician"),
    ("ASP.NET Developer", "ASP.NET Developer"),
])
def test_a_guessed_headline_holds_no_contact_details(app, store, first, kept):
    body = _below_the_first_lines(first)
    assert upload(as_role(app.test_client(), "uploader"), make_docx(body)).status_code == 302
    [resume] = store.list_resumes()
    assert resume.headline == kept


def test_the_fallback_headline_has_the_exclusions_of_the_first_lines():
    assert find_headline(_below_the_first_lines("Technician pat@mail.example")) == ""


# ---- Short names joined to the next word --------------------------------------------------------------------------

@pytest.mark.parametrize("name, written", [
    ("Bo Lin", "Bo LinEngineer"), ("Li Wu", "Li WuEngineer"), ("Bo Lin", "BO LINSenior Developer"), ("Bo Lin", "Lin BoEngineer")])
def test_a_short_name_joined_to_the_next_word_is_removed(name, written):
    resume = Resume(name, f"{written}\nPython developer", headline=written)
    profile = build_profile(resume)
    for part in name.split():
        assert part.lower() not in (profile.text + profile.headline).lower().split("\n")[0]
    assert "Python developer" in profile.text
    assert privacy_findings(written, identity_values(resume)) == ["name or contact value"]


@pytest.mark.parametrize("text", ["Bo Linux administration", "Bo lines up the work", "a LiDAR survey"])
def test_words_that_only_begin_like_a_short_name_stay(text):
    name, word = ("A Li", "LiDAR") if "LiDAR" in text else ("Bo Lin", text.split()[1])
    assert word in build_profile(Resume(name, f"Python developer\n{text}")).text


# ---- Things that happen at the same time --------------------------------------------------------------------------

def test_the_library_stands_a_version_deleted_while_it_is_read(app, store, monkeypatch):
    kept = [store.add_resume(Resume("Pat Fakename", "x", email="pat@mail.example")) for _ in range(3)]
    real = type(store).get_resumes_named

    def delete_first(self, names):
        self.delete_resume(kept[0].id)
        return real(self, names)
    monkeypatch.setattr(type(store), "get_resumes_named", delete_first)
    text = page(client(app, "recruiter"), "/recruiter/")
    assert "Version 1 of 2" in text and "Version 2 of 2" in text


def test_a_blank_headline_is_decided_when_the_file_is_stored(app, store, monkeypatch):
    content = make_docx("Pat Fakename\nSenior Developer\nPython")
    real = uploader._read_resume

    def while_it_is_read(form, filename, data, **kwargs):
        resume = real(form, filename, data, **kwargs)
        store.add_upload(Resume("Pat Fakename", "x", email="pat@mail.example", headline="Typed by hand"),
                         StoredFile("cv.docx", "application/octet-stream", data))
        return resume
    monkeypatch.setattr(uploader, "_read_resume", while_it_is_read)
    assert upload(client(app, "admin"), content).status_code == 409
    assert [r.headline for r in store.list_resumes()] == ["Typed by hand"]


def test_the_store_takes_a_typed_headline_as_a_detail_and_a_guessed_one_not(store):
    file = StoredFile("cv.docx", "application/octet-stream", b"the same bytes")
    person = dict(candidate_name="Pat Fakename", text="x", email="pat@mail.example")
    store.add_upload(Resume(**person, headline="Developer"), file)
    with pytest.raises(DuplicateFile):
        store.add_upload(Resume(**person, headline="Read from the file"), file, headline_typed=False)
    store.add_upload(Resume(**person, headline="Lead"), file)


# ---- Memory -------------------------------------------------------------------------------------------------------

@pytest.mark.skipif(sys.platform == "win32", reason="no memory limit on Windows")
def test_a_peak_the_watching_thread_missed_is_still_refused(app, store, heavy, tmp_path, monkeypatch, caplog):
    script = tmp_path / "reader-python"          # the reader, with a watching thread that sees nothing
    script.write_text(f"#!{sys.executable}\nimport threading\nfrom app.services import document_reader as r\n"
                      "real = r._memory_used\n"
                      "r._memory_used = lambda: real() if threading.current_thread() is threading.main_thread() else 0\n"
                      "try:\n    r._main()\nexcept MemoryError:\n    r.os._exit(r._TOO_MUCH_MEMORY)\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("RESUMEDB_PYTHON", str(script))
    monkeypatch.setenv("PYTHONPATH", processes.ROOT)
    app.config["PARSE_MAX_MEMORY_BYTES"] = LIMIT
    response = upload(client(app, "uploader"), heavy)
    assert response.status_code == 400 and "too complex to read" in response.get_data(as_text=True)
    assert store.list_resumes() == [] and '"code": 77' in caplog.text


# ---- Certificates -------------------------------------------------------------------------------------------------

AWS = Requirement("cert:aws certified", "certification", "AWS Certified", "must", 3.0, "AWS Certified")


@pytest.mark.parametrize("line", [
    "AWS Solutions Architect exam scheduled", "AWS Solutions Architect — expired", "AWS Certified Solutions Architect in progress",
    "AWS Solutions Architect (expired 2021)", "AWS Solutions Architect, expired", "AWS Certified Developer - exam scheduled for March 2027",
    "AWS Certified Cloud Practitioner (expected June 2027)", "Studying for the AWS Certified Developer exam", "Expired: AWS Certified Developer",
    "AWS Certified Developer, issued 2019, expired 2022", "Currently working towards AWS Solutions Architect",
])
def test_a_certificate_that_is_not_held_earns_nothing(line):
    resume = Resume("Ada Synth", f"Certifications\n{line}", skills=["AWS Certified"])
    assert _check(build_profile(resume), AWS)[0] == 0


@pytest.mark.parametrize("text", [
    "Certifications\nAWS Certified Solutions Architect",
    "Certifications\nAWS Certified Solutions Architect (expires 2029)",
    "Certifications\nAWS Certified Solutions Architect, PMP (expired)",
    "Certifications\nAWS Certified Cloud Practitioner; studying for Solutions Architect",
    "Certifications\nAWS Certified Developer expired 2019, renewed 2023",
    "Certifications\nAWS Certified Developer (expired)\nAWS Certified Solutions Architect",
    "Experience\nAWS Certified engineer who planned and scheduled the migration",
    "Experience\nAWS Certified engineer who delivered every stage of the large data migration as planned",
    "Experience\nPlanned AWS Certified training for the team\nSummary\nAWS Certified.",
])
def test_a_held_certificate_still_counts(text):
    assert _check(build_profile(Resume("Ada Synth", text)), AWS)[0] == 1


def test_other_certificates_are_read_the_same_way():
    pmp = Requirement("cert:pmp", "certification", "PMP", "must", 3.0, "PMP")
    assert _check(build_profile(Resume("Ada Synth", "Certifications\nPMP exam scheduled")), pmp)[0] == 0
    assert _check(build_profile(Resume("Ada Synth", "Certifications\nPMP")), pmp)[0] == 1


# ---- Ties and months ----------------------------------------------------------------------------------------------

class AsGiven(MatchEngine):
    engine_id, display_name, version, external = "as-given", "As given", "1", False

    def __init__(self, scores):
        self.scores = scores

    def match(self, request):
        return EngineResponse(results=[CandidateResult(c.candidate_id, score) for c, score in zip(request.candidates, self.scores)],
                              ranking="as_given")


@pytest.mark.parametrize("scores, tied", [((90, 0, 80, 70, 60, 50), 0), ((90, 0, 80, 70, 60, 50, 50), 1), ((50, 50, 50, 50, 50, 0), 0)])
def test_only_candidates_that_did_not_fit_count_as_tied(scores, tied):
    resumes = [Resume(f"Person {chr(65 + i)} Synth", "Python", id=str(i)) for i in range(len(scores))]
    report = match_job("Python developer required", resumes, engine=AsGiven(scores), top_n=5)
    assert len(report.matches) == 5 and report.tied_beyond == tied


def test_the_tie_note_comes_before_the_list(app, store):
    for i in range(6):
        store.add_resume(Resume(f"Person {chr(65 + i)} Synth", "Skills\nPython"))
    text = client(app, "recruiter").post("/recruiter/match/", data={"job_text": "Developer\nRequired: Python"}).get_data(as_text=True)
    assert 0 < text.index("have the same score") < text.index('class="match-list"') if "have the same score" in text \
        else 0 < text.index("has the same score") < text.index('class="match-list"')


@pytest.mark.parametrize("period, years", [
    ("Jan 2019 - Decoy 2020", 1.0), ("Jan 2019 - Marchand 2020", 1.0), ("Jan 2019 - Dec 2020", 2.0),
    ("January 2019 - December 2020", 2.0), ("Sept. 2019 - Dec 2020", 1.3),
])
def test_only_a_whole_month_name_counts(period, years):
    assert find_years_experience(f"Experience\nClerk, Elm\n{period}") == years


def test_the_job_file_is_measured_in_the_browser_too(app):
    text = page(client(app, "recruiter"), "/recruiter/match/")
    assert 'data-max-file-bytes="' in text.split('id="job_file"')[1].split(">")[0]


# ---- Headlines stored before they were checked --------------------------------------------------------------------

@pytest.mark.parametrize("detail", ["pat@mail.example", "+1 202-555-0108", "patfake.dev", "12 Example Street"])
def test_lists_hide_contact_details_in_a_stored_headline(app, store, detail):
    kept = store.add_resume(Resume("Pat Fakename", "Python", headline=f"Technician {detail}"))
    other = store.add_resume(Resume("Sam Fakename", "Python", headline="ASP.NET Developer"))
    shortlist = store.add_shortlist("Both")
    for r in (kept, other):
        store.add_to_shortlist(shortlist.id, r.id)
    recruiter = client(app, "recruiter")
    shown = [page(recruiter, url) for url in ("/recruiter/", f"/recruiter/shortlists/{shortlist.id}",
                                              f"/recruiter/compare?compare={kept.id}&compare={other.id}")]
    shown.append(recruiter.post("/recruiter/match/", data={"job_text": "Developer\nRequired: Python"}).get_data(as_text=True))
    for text in shown:
        assert detail not in text and "Technician …" in text and "ASP.NET Developer" in text
    assert store.get_resume(kept.id).headline == f"Technician {detail}"          # what is stored stays


# ---- Each certificate has its own status --------------------------------------------------------------------------

PMP = Requirement("cert:pmp", "certification", "PMP", "must", 3.0, "PMP")


@pytest.mark.parametrize("requirement, line, met", [
    (AWS, "AWS Certified Developer expired; PMP renewed 2023", 0), (PMP, "AWS Certified Developer expired; PMP renewed 2023", 1),
    (PMP, "PMP expired; AWS Certified Developer renewed 2023", 0), (AWS, "PMP expired; AWS Certified Developer renewed 2023", 1),
    (PMP, "PMP expired, AWS Certified Developer renewed 2023", 0), (AWS, "AWS Certified Developer expired and PMP renewed 2023", 0),
    (PMP, "AWS Certified Developer and PMP (expired)", 0), (AWS, "AWS Certified Developer and PMP (expired)", 1),
    (AWS, "AWS Certified Developer, January 2019 - expired", 0), (AWS, "AWS Certified Developer expired 2019; renewed 2023", 1),
    (AWS, "AWS Certified Developer. Expired 2020", 0), (AWS, "AWS Certified Developer – status: expired", 0),
    (AWS, "AWS Certified Developer (in progress, expected June)", 0), (AWS, "AWS Certified Developer (lapsed, not renewing)", 0),
    (AWS, "AWS Certified Developer, expired last year", 0), (AWS, "AWS Certification expired two years ago", 0),
    (AWS, "AWS Certified Developer (expected completion 2027)", 0), (AWS, "AWS Certified Developer - exam scheduled for next month", 0),
    (AWS, "AWS Certified Developer exam booked for 3 May 2027", 0), (AWS, "AWS Certified Developer (valid; renewal planned)", 1),
])
def test_a_status_belongs_to_the_certificate_in_its_own_item(requirement, line, met):
    assert _check(build_profile(Resume("Ada Synth", f"Certifications\n{line}")), requirement)[0] == met


@pytest.mark.parametrize("line", [
    "AWS Certified architect who delivered the service as planned", "AWS Certified engineer whose migrations finished as scheduled",
    "AWS Certified, delivered the service as planned"])
def test_work_that_went_as_planned_leaves_the_certificate(line):
    assert _check(build_profile(Resume("Ada Synth", f"Experience\n{line}")), AWS)[0] == 1


@pytest.mark.parametrize("heading", ["Certifications in progress", "Planned certifications", "Pursuing Licenses and Certifications"])
def test_a_heading_says_it_for_what_is_below(heading):
    for requirement, line in ((AWS, "AWS Certified Developer"), (AWS, "AWS Solutions Architect"), (PMP, "PMP")):
        body = f"Certifications\nScrum Master\n{heading}\n{line}\nExperience\nClerk, Elm, 2019 - 2024"
        assert _check(build_profile(Resume("Ada Synth", body, skills=["AWS Certified"])), requirement)[0] == 0
        assert _check(build_profile(Resume("Ada Synth", f"{body}\nCertifications\n{line}")), requirement)[0] == 1


# ---- Names written together ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("name, written", [
    ("Bo Lin", "Bo LinQA Engineer"), ("Bo Lin", "BoLinEngineer"), ("Bo Lin", "BO LINENGINEER"), ("Bo Lin", "BOLINENGINEER"),
    ("Li Wu", "LiWuEngineer"), ("Bo Lin", "BoLin"), ("Bo Lín", "BoLinEngineer")])
def test_a_name_is_removed_however_the_break_was_lost(name, written):
    resume = Resume(name, f"{written}\nPython developer", headline=written)
    profile = build_profile(resume)
    first = (profile.text.split("\n")[0] + profile.headline).lower()
    assert "lin" not in first and "wu" not in first
    assert privacy_findings(written, identity_values(resume)) == ["name or contact value"]


@pytest.mark.parametrize("word", ["Linux", "LINUX-based", "Linengineer", "bolin"])
def test_ordinary_words_stay(word):
    text = f"Python developer\nWorked with {word} daily"
    assert word.split("-")[0] in build_profile(Resume("Bolt Ng" if word == "bolin" else "Zed Lin", text)).text


# ---- One rule, whatever the case of the letters -------------------------------------------------------------------

@pytest.mark.parametrize("case", [str, str.lower, str.upper, str.title])
@pytest.mark.parametrize("line, met", [
    ("AWS Certified architect who delivered the cloud service rollout as planned", 1),
    ("AWS Certified engineer whose work finished as originally scheduled", 1),
    ("AWS Certified engineer running scheduled backups", 1),
    ("AWS Certified Cloud Practitioner exam scheduled on 03/20/2027", 0),
    ("AWS Certified Developer (Professional, in progress, exam scheduled)", 0),
    ("AWS Certified Machine Learning Specialty expected Q3 2027", 0),
    ("AWS Certified Developer, expired in summer 2023", 0),
    ("AWS Certified Developer (expired) - see appendix", 0), ("AWS Certified Developer (lapsed - not renewing)", 0),
    ("AWS Certified Developer (renewal pending)", 1), ("AWS Certified Developer - renewal exam scheduled", 1),
    ("AWS Certified Developer (expired - renewal pending)", 0)])
def test_the_case_of_the_letters_changes_nothing(line, met, case):
    assert _check(build_profile(Resume("Ada Synth", f"Certifications\n{case(line)}")), AWS)[0] == met


@pytest.mark.parametrize("heading", ["Earned Certifications", "Active Certifications", "Certifications Earned", "COMPLETED LICENCES:"])
def test_a_later_heading_ends_the_pending_part(heading):
    body = f"Pending Certifications\nAWS Certified Developer\n{heading}\nPMP"
    profile = build_profile(Resume("Ada Synth", body))
    assert _check(profile, PMP)[0] == 1 and _check(profile, AWS)[0] == 0


# ---- A denied expiry and a renewal still to come leave the certificate held ----------------------------------------

@pytest.mark.parametrize("case", [str, str.upper])
@pytest.mark.parametrize("wording", [
    "(not expired)", "(not yet expired)", "- has not expired", ", never lapsed", "(hasn't expired)", "(non-expired)",
    "(not currently expired)", "(not expired or lapsed)", "(renewal expected in May)", "(renewal is expected 2027)",
    "(renewal pending)", "- renewal: scheduled", "(renewal currently in progress)", "(renewal due 2027)", "(renewal exam booked)",
    "(pending renewal)", ", expected renewal May 2027", ", due for renewal", "- exam scheduled for renewal", "(not expired; renewal planned)"])
def test_wording_about_a_held_certificate_takes_nothing_away(wording, case):
    assert _check(build_profile(Resume("Ada Synth", f"Certifications\n{case('AWS Certified Developer ' + wording)}")), AWS)[0] == 1


@pytest.mark.parametrize("wording", [
    "(expired)", "(expired, renewal pending)", "(lapsed - renewal expected in May)", "expired - pending renewal",
    "(renewal lapsed)", "(not expired, exam scheduled)", "(not yet earned)", "exam not yet scheduled",
    "(expected in May)"])
def test_the_same_words_still_count_when_they_are_about_the_certificate(wording):
    assert _check(build_profile(Resume("Ada Synth", f"Certifications\nAWS Certified Developer {wording}")), AWS)[0] == 0


@pytest.mark.parametrize("line", ["Renewal pending: AWS Certified Developer", "AWS Certified Developer"])
@pytest.mark.parametrize("heading", ["Certifications (not expired)", "Certifications pending renewal"])
def test_such_a_heading_ends_the_pending_part(heading, line):
    body = f"Pending Certifications\nScrum Master\n{heading}\n{line}"
    assert _check(build_profile(Resume("Ada Synth", body)), AWS)[0] == 1


# ---- "as planned" keeps the work verb before it from ending the entry ---------------------------------------------

@pytest.mark.parametrize("case", [str, str.upper])
@pytest.mark.parametrize("work", [
    "ensured the maintenance window was booked as planned", "made sure the migration was scheduled as planned",
    "saw the upgrade scheduled as expected", "kept the training booked as originally scheduled",
    "had the review pending as expected", "got the cutover planned as scheduled", "finished the rollout as planned"])
def test_work_done_as_planned_is_not_a_status(work, case):
    line = case(f"AWS Certified engineer who {work}")
    assert _check(build_profile(Resume("Ada Synth", f"Experience\n{line}")), AWS)[0] == 1
