"""Phase 8E, privacy: details that a line break cuts in two, and names that are also skills. Synthetic data only. Passing
shows that these written forms are handled, not that a text is anonymous."""
import json
import re
import textwrap
import time

import pytest

from app.data.models import Resume
from app.seed.sample_resumes import SAMPLE_RESUMES
from app.services.matching import match_job
from app.services.matching.contacts import contact_values, header_names
from app.services.matching.redact import build_profile, identity_values, privacy_findings, redact_text
from tests.engines import Recorder

JD = "Backend Engineer\nBasic Qualifications\n- Python\n- Docker\n- 3+ years of experience\n"


@pytest.fixture(autouse=True)
def clean_recorder():
    Recorder.requests = []


def resume(text, **values):
    return Resume(**{"id": "r1", "candidate_name": "Pat Fakename", "email": "pat.fakename@mail.example", "text": text, **values})


def words(text):
    """The text without its line breaks, and markers that follow each other as one."""
    text = " ".join(re.sub(r"(?<=\w)-\n", "-", text).split())
    return re.sub(r"\[redacted\](?:[ ,]*\[redacted\])*", "[redacted]", text)


# ---- a detail in two lines ----------------------------------------------------------------------------------------------

SPLIT = [
    # email addresses
    ("Mail jo.referee@exam\nple.com today", "referee ple"), ("Mail jo.ref\neree@mail.example", "jo.ref eree"),
    ("Mail jo.referee@\nmail.example", "referee"), ("Mail jo-\nreferee@mail.example", "jo- referee"),
    # phone numbers
    ("Call (555) 010-\n4477 today", "555 010 4477"), ("Call 555-\n010-4477", "555 010 4477"), ("Call (555)\n010-4477", "555 4477"),
    ("Call +44 20 7946\n0958 after six", "7946 0958"), ("Call +44\n20 7946 0958", "7946 0958"), ("Ring 020\n7946 0958", "020 7946 0958"),
    ("Mobile: 98765\n43210", "98765 43210"), ("Mobile:\n7946 0958", "7946 0958"), ("Call 555-010\n-4477", "555 010 4477"),
    # profile links and usernames
    ("Profile linkedin.com/in/\njoreferee and more", "joreferee"), ("See https://github.com/\njoreferee", "joreferee"),
    ("linkedin.com/\nin/jo-referee-42", "referee 42"), ("linkedin.com/in/jo-\nreferee-42", "referee"), ("GitHub: jo-\nreferee", "referee"),
    ("Telegram\nhandle jo_referee", "jo_referee"), ("Skype\nID: live:joreferee", "joreferee"), ("synth-\nperson.dev", "synth person"),
    # addresses
    ("Lives at 12\nBaker Street, Springfield", "12 Baker Springfield"), ("Lives at 12 Baker\nStreet", "12 Baker"),
    ("Address: 12\nBaker Street", "Baker"), ("12 Baker Street,\nSpringfield, IL 62704", "Baker Springfield 62704"),
    ("Residence:\nSpringfield, Oldshire", "Springfield"),
    # personal characteristics
    ("Date of birth:\n12 March 1990", "March 1990"), ("Date of birth: 12 March\n1990", "March 1990"), ("DOB: 12/03/\n1990", "12/03 1990"),
    ("Born 12\nMarch 1990 in Springfield", "March 1990"), ("Nationality:\nBritish", "British"), ("Gender:\nFemale", "Female"),
    ("Age:\n34", "34"), ("Marital status:\nmarried", "married"),
    # identity, bank and card numbers
    ("Passport number:\nX1234567", "1234567"), ("National Insurance: AB 12 34\n56 C", "34 56"), ("SSN: 123-\n45-6789", "45 6789"),
    ("SSN:\n123-45-6789", "123 6789"), ("Aadhaar: 1234 5678\n9012", "5678 9012"), ("IBAN: GB82 WEST 1234\n5698 7654 32", "5698 7654"),
    ("Card 4111 1111 1111\n1111", "1111"), ("NHS number\n943 476 5919", "943 5919"),
    # names of other people
    ("Hiring manager:\nJordan Referee", "Jordan Referee"), ("Hiring manager: Jordan\nReferee, Head of Data", "Jordan Referee"),
    ("Hiring\nmanager: Jordan Referee", "Jordan Referee"), ("Reports to\nCasey Referee", "Casey Referee"),
    ("Reports to Casey\nReferee and trains juniors", "Casey Referee"), ("Mentored by Dr.\nAlex Referee", "Alex Referee"),
    ("Mentored by Dr. Alex\nReferee at Acme", "Alex Referee"), ("Contact person:\nreferee, jordan", "referee jordan"),
    ("Contact Jordan Smith-\nReferee for details", "Smith Referee"),
]


@pytest.mark.parametrize("lines,secrets", SPLIT)
@pytest.mark.parametrize("job", [False, True])
def test_a_detail_in_two_lines_is_removed_and_noticed(lines, secrets, job):
    if job and lines.startswith("Residence"):
        lines = lines.replace("Residence", "Home")
    text = f"Python developer\n{lines}\nDocker and SQL"
    clean = redact_text(text, job=job)
    for secret in secrets.split():
        assert not re.search(rf"(?<!\w){re.escape(secret)}", clean), clean
    assert clean.startswith("Python developer\n") and clean.endswith("\nDocker and SQL") and clean.count("\n") == text.count("\n")
    assert privacy_findings(text, job=job) and not privacy_findings(clean, job=job)            # the gate sees it unaided


@pytest.mark.parametrize("lines,secrets", SPLIT[::6])
def test_no_engine_receives_a_detail_in_two_lines(lines, secrets):
    report = match_job(f"{JD}{lines}\n", [resume(f"Backend Engineer. Python.\n{lines}\n5 years.")], engine=Recorder())
    sent = json.dumps([r.to_dict() for r in Recorder.requests])
    assert Recorder.requests and not report.separate and not report.job_withheld and "Python" in sent
    assert not [s for s in secrets.split() if re.search(rf"(?<!\w){re.escape(s)}", sent)]


STRESS = """Lives at 12 Baker Street, Springfield, IL 62704. Call +44 20 7946 0958 or (555) 010-4477, mail pat.fake@mail.example.
Profile https://www.linkedin.com/in/pat-fake-42 and github.com/patfake for code samples; see also synth-person.example/work today.
Passport number X1234567 and National Insurance AB 12 34 56 C, IBAN GB82 WEST 1234 5698 7654 32 for payments, card 4111 1111 1111 1111.
Hiring manager: Jordan Synthetic, reports to Casey Referee and mentored by Dr. Alex Placeholder at Acme Widgets.
Contact person: Quentin Specimen. Reach out to Robin Mockup or send your CV to Taylor Dummy.
Built data pipelines with Python, Apache Spark, Airflow and Kafka on AWS for 12 teams in 2019 - 2023, cutting costs by 40 percent.
Led a cross-functional team of 5-10 engineers, moved the monolith to micro-services on Kubernetes and trained full-stack developers.
Applicant data. Date of birth: 12 March 1990. Follow me on Telegram handle jo_synth or Skype ID: live:jo_synth."""
STRESS_SECRETS = """Baker 62704 7946 0958 4477 555 fake@ patfake pat-fake linkedin synth-person X1234567 34 56 WEST 5698 7654 4111 1111 Jordan
Synthetic Casey Referee Alex Placeholder Quentin Specimen Robin Mockup Taylor Dummy March 1990 jo_synth""".split()


def wrap(text, width, hyphens=True):
    return "\n".join("\n".join(textwrap.wrap(line, width, break_long_words=False, break_on_hyphens=hyphens) or [""])
                     for line in text.split("\n"))


@pytest.mark.parametrize("width", range(24, 121, 4))                       # narrower columns split details over three lines
def test_it_does_not_matter_where_the_lines_break(width):
    for hyphens in (True, False):
        text = wrap(STRESS, width, hyphens)
        clean = redact_text(text)
        assert not [s for s in STRESS_SECRETS if re.search(rf"(?<!\w){re.escape(s)}", clean)], clean
        for kept in ("Built data pipelines with Python, Apache Spark, Airflow and Kafka on AWS for 12 teams in 2019 - 2023, cutting costs",
                     "cross-functional team of 5-10 engineers, moved the monolith to micro-services on Kubernetes", "at Acme Widgets."):
            assert kept in words(clean), clean
        assert privacy_findings(clean) == []


@pytest.mark.parametrize("sample", SAMPLE_RESUMES, ids=lambda s: s["candidate_name"])
def test_wrapping_a_resume_changes_nothing_in_what_is_matched(sample):
    def profile(text):
        r = resume(text, candidate_name=sample["candidate_name"], email=sample["email"], phone=sample["phone"], location=sample["location"])
        found = build_profile(r)
        assert privacy_findings(found.text, identity_values(r)) == []
        return words(found.text)
    whole = profile(sample["text"])
    for width in (24, 33, 47, 60, 78, 95):
        assert profile(wrap(sample["text"], width)) == whole


# ---- lines that only follow each other ------------------------------------------------------------------------------------

ORDINARY = """Professional Summary|Work Experience|Education|Certifications|References|Contact|Supervisor|Technical Recruiter|Acme Widgets
Globex Corporation, Springfield|Northwind Traders (2016 - 2020)|2019 - 2023|Jan 2019 - Mar 2021|06/2019 - 03/2021|2017|May 2020
Senior Python Developer|Nurse, NHS|Led a team of 12|Grew revenue by 40% to 1 200 000|Processed 5000000000 events per day|120|2000|1,500 users
GPA 3.8|10+ years of experience|Python, Django, Flask, PostgreSQL|Java 17|C++|Node.js|ASP.NET|.NET 8|Kubernetes 1.29|Scrum Master
AWS Certified Solutions Architect - Associate|Boolean Search|Lean Manufacturing|Built REST APIs in Django, serving 2M requests/day.
Experience with cloud platforms such as AWS and|Reports to the Head of Data|Reported to CTO|Migrated the monolith to micro-|front-
services on Kubernetes|end development|full-stack developer|cross-functional teams of 5-10|B.Sc. Computer Science|MS|Ph.D. in Statistics
CI/CD pipelines with Jenkins and|CI/CD|ISO 27001 Lead Auditor|ISO 9001 14001 45001|https://example.com/projects/|English (native)
Driving licence: full, clean|Salary 50000-75000|Version 2.3.1|SAP S/4HANA|Attention to detail|Contact center operations|GitHub Actions
GitHub: Actions, Copilot|Mobile: Swift, Kotlin|Phone support for 200 customers|Call center agent|Page 2 of 3|Hyde Park Office|Drive|Way
Fluent in German and French|New York|Requirements|- Python and SQL|1. Plan the work""".replace("\n", "|").split("|")


@pytest.mark.parametrize("job", [False, True])
def test_lines_that_only_follow_each_other_stay(job):
    alone = {line: redact_text(line, job=job) for line in ORDINARY}
    for first in ORDINARY:
        text = "\n=====\n".join(f"{first}\n{second}" for second in ORDINARY)
        assert redact_text(text, job=job) == "\n=====\n".join(f"{alone[first]}\n{alone[second]}" for second in ORDINARY)


@pytest.mark.parametrize("text", [
    "Portfolio: https://example.com/projects/\nPython developer", "Hiring manager: Jordan Referee\nAcme Widgets", "Elm Dr\nKubernetes",
    "Supervised by Dr. Referee\nBuilt and shipped APIs", "Nationality:\nPython, SQL", "Contact:\nProfessional Summary",
    "Call 555-010-4477\n2019 - 2023 Acme", "Call +44 20 7946 0958\n2019 - 2023 Acme", "Worked there until 2019\nHyde Park, London",
    "Passport number: X1234567\n2019 - 2023 Acme", "Mail jo@mail.example\nNode.js developer", "Python, SQL.\njo@mail.example"])
def test_the_next_line_stays_when_the_detail_is_complete(text):
    second = text.split("\n")[1]
    left = redact_text(text).split("\n")
    if second == "jo@mail.example":
        assert left == ["Python, SQL.", "[redacted]"]
    else:
        assert left[1] == second


def test_a_detail_that_is_whole_in_its_line_is_never_cut_by_a_neighbour():
    """The house number below a phone number looks like the rest of it."""
    text = "Python developer | (555) 013-7777\n9137 Quillfeather Boulevard, Zorbaville\nDocker"
    clean = redact_text(text)
    assert not re.search(r"555|013|7777|9137|Quillfeather", clean) and clean.startswith("Python developer") and clean.endswith("\nDocker")
    whole = resume("Morgan\n77 Hilltop\nAve, Granite\nFalls\nPython", location="77 Hilltop Ave, Granite Falls")        # in three lines
    assert words(build_profile(whole).text) == "Morgan [redacted] Python"


# ---- the candidate's own details -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("value,line", [
    ("name", "Signed by Fakena-\nme for the team"), ("name", "Signed by Fake\nname for the team"), ("name", "F-\nakename wrote it"),
    ("email", "Write to pat.fake\nname@mail.example"), ("email", "Write to pat.fakename@ma\nil.example"),
    ("phone", "Call 555 01\n0 4477"), ("phone", "Call 5550\n104477 now"), ("username", "Maintainer of patbuilds\n77 on PyPI"),
    ("username", "Maintainer of patbui-\nlds77 on PyPI")])
def test_the_candidates_own_details_are_found_wherever_the_line_breaks(value, line):
    r = resume(f"Pat Fakename\nBackend Engineer\ngithub.com/patbuilds77 | (555) 010-4477\n\nEXPERIENCE\nPython\n{line}\nDocker", phone="(555) 010-4477")
    body = "\n".join(build_profile(r).text.split("\n")[5:])
    assert not re.search(r"(?<!\w)(?:F-|Fake|name@?|me|akename|il|5550?|4477|104477|patbui|lds77|77)(?!\w)", body), body
    assert "Python\n" in body and body.endswith("\nDocker")
    assert privacy_findings(line, identity_values(r))
    assert privacy_findings(build_profile(r).text, identity_values(r)) == []


def test_a_header_that_is_broken_still_tells_the_username_and_the_name():
    r = resume("Backend Engineer\nlinkedin.com/in/\npatbuilds-77\n\nMaintainer of patbuilds-77 tools\nPython")
    assert contact_values(r)[0] == "patbuilds-77"
    assert "patbuilds" not in build_profile(r).text and "Python" in build_profile(r).text
    # The first name and the surname below each other, and only one of them typed at upload.
    r = resume("Jordan\nReferee\nBackend Engineer\nPython by Referee", candidate_name="Jordan R", email="jr@mail.example")
    assert header_names(r) == ["Jordan Referee"] and "Referee" not in build_profile(r).text


@pytest.mark.parametrize("text", ["worked in\na team", "Ann\nOtto wrote plan\nnotto", "Fakename\nPython"])
def test_two_words_that_happen_to_form_a_name_stay(text):
    r = resume(f"Python\n{text}", candidate_name="Ina Fakename")
    assert build_profile(r).text == f"Python\n{text}".replace("Fakename", "[redacted]")


# ---- speed --------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("unit", ["1\n", "Dr.\n", "Name:\n", "555-010-\n4477\n", "linkedin.com/in/\n", "a@b\n", "12 Aa\n", "Hiring manager: Jo\n"])
def test_a_text_of_very_many_short_lines_is_read_quickly(unit):
    started = time.monotonic()
    redact_text((unit * 100_000)[:100_000], names=["Jo Synth"])
    assert time.monotonic() - started < 6                                                    # 18 s before each part was read only once


# ---- three narrow lines ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("above", ["", "Python\n"])                       # the lines are joined two by two from the top
@pytest.mark.parametrize("lines, secret", [
    ("Hiring manager:\nJordan\nSynthetic, Leeds", ["Jordan", "Synthetic"]),
    ("Contact person:\nQuentin\nSpecimen. Reach", ["Quentin", "Specimen"]),
    ("Applicant. Date\nof birth: 12 March\n1990. Python", ["1990", "12 March"]),
    ("or Skype\nID:\nlive:jo_synth.", ["jo_synth"]),
    ("send\nyour CV to\nTaylor Dummy.", ["Taylor", "Dummy"]),
    ("Card 4111 1111\n1111\n1111 Visa", ["4111", "1111"])])
def test_a_detail_over_three_narrow_lines_is_removed(above, lines, secret):
    out = redact_text(above + lines)
    assert not any(s in out for s in secret) and out.startswith(above)
    assert privacy_findings(above + lines)


@pytest.mark.parametrize("lines", [
    "Recruiter\nPython\nAttention to detail", "Contact\nCertifications\nClass of 2016", "Mobile: Swift, Kotlin\nC#\nGPA 3.8",
    "Staff Nurse, NHS\nSQL\n200 beds", "2015 - 2019\nAcme Widgets\nSpringfield", "Education\nBSc\nPhysics", "Kubernetes 1.29\nDocker\nTerraform"])
def test_three_ordinary_narrow_lines_stay(lines):
    for text in (lines, "Python\n" + lines):
        assert redact_text(text) == text and not privacy_findings(text)
