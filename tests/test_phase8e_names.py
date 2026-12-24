"""Phase 8E: names that are also skills, names spelled another way or missing from the form, and requirements that only look
like contact details."""
import io
import re

import pytest

from app.data.models import Resume
from app.services.matching import match_job
from app.services.matching.contacts import contact_values, header_names
from app.services.matching.redact import build_profile, identity_values, own_skills, privacy_findings, redact_text
from tests.conftest import as_role
from tests.engines import Recorder
from tests.fixtures_util import make_docx
from tests.test_phase8c import seconds


def resume(text, name="Ruby Marsh", **other):
    return Resume(**{"id": "1", "candidate_name": name, "email": "x@mail.example", "text": text, **other})


def is_clean(r, text):
    return privacy_findings(text, identity_values(r)) == []


# ---- a name that is also a skill ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("line", [
    "Built APIs in Ruby", "Python, Ruby, Go", "Ruby/Rails and SQL", "Ruby on Rails", "Ruby 3.2 and Rails", "ruby scripts", "Senior Ruby Developer",
    "Experience with Ruby", "5 years of Ruby and SQL", "Languages: English, Ruby", "Skills: Ruby", "Python\nRuby\nSQL", "SKILLS\nRuby",
    "- Python\n- Ruby", "Ruby (5 years)", "Ruby: 4 years", "Ruby and Python expert", "using Ruby", "Ruby | Python | SQL", "Ruby programming",
    "Backend: Ruby, Rails", "Python, Ruby. Led a team", "Ruby • Docker", "Learned Ruby at work"])
def test_a_skill_that_is_also_the_name_stays_where_the_words_around_it_show_the_skill(line):
    r = resume(f"Ruby Marsh\nBackend work\n{line}")
    text = build_profile(r).text
    assert text == f"[redacted]\nBackend work\n{line}" and is_clean(r, text)


@pytest.mark.parametrize("line", [
    "Ruby", "Ruby Marsh", "Marsh, Ruby", "RUBY\nMARSH\nBackend Engineer", "Ms. Ruby", "Ruby led the team", "Ruby is an experienced engineer",
    "Signed, Ruby", "Contact Ruby for details", "Colleagues say Ruby works hard", "Ruby's team won", "Dear Ruby,", "Ruby Marsh, Python developer",
    "Kind regards\nRuby", "Name: Ruby", "Ruby and her team", "Ruby joined in 2019", "Mentored by Ruby", "Ruby 2019", "Ruby 555"])
def test_everywhere_else_it_is_removed_as_the_name(line):
    r = resume(f"Backend work\n{line}")
    text = build_profile(r).text
    assert "ruby" not in text.lower() and "Backend work" in text and is_clean(r, text)
    assert not is_clean(r, f"Backend work\n{line}")                      # and the gate says so if redaction is skipped


@pytest.mark.parametrize("name,line", [
    ("Sam Sales", "Sales Manager, Head of Sales"), ("Ali Jenkins", "Jenkins pipelines, Docker"), ("Ana Swift", "Swift, Kotlin and Java"),
    ("Zoe Scala", "Scala Engineer")])
def test_other_names_that_are_skills(name, line):
    r = resume(f"{name}\n{line}\n{name.split()[1]} said so", name=name)
    assert build_profile(r).text == f"[redacted]\n{line}\n[redacted] said so"


@pytest.mark.parametrize("above,below", [("Ms.", "Scala"), ("Z.", "Scala"), ("Dr.", "Scala"), ("Scala,", "Z.")])
def test_a_title_or_initial_at_the_end_of_a_line_belongs_to_the_name_below_it(above, below):
    r = resume(f"Led by {above}\n{below}\nBuilt in Scala", name="Zoe Scála")
    text = build_profile(r).text
    assert "Built in Scala" in text and text.count("Scala") == 1 and is_clean(r, text)
    # Without the "." it is a list of skills, or a degree above one.
    r = resume(f"Python, {above.rstrip('.,')}\nScala, Java" if above != "Scala," else "Scala\nZ", name="Zoe Scála")
    assert "Scala" in build_profile(r).text


RUBY_JOB = "Ruby developer\nRequirements\n- Ruby\n"


def test_a_candidate_called_ruby_reaches_the_engine_and_counts_as_a_ruby_developer_only_if_they_are_one():
    knows = resume("Ruby Marsh\nBackend Engineer\nBuilt APIs in Ruby and Python.", skills=["Python", "Ruby"], id="knows")
    not_at_all = resume("Ruby Marsh\nMarketing Manager\nLed campaigns.", skills=["Marketing", "Ruby"], id="not")
    Recorder.requests = []
    report = match_job(RUBY_JOB, [knows, not_at_all], engine=Recorder())
    assert report.withheld == 0 and [(c.text, c.skills) for c in Recorder.requests[0].candidates] == [
        ("[redacted]\nBackend Engineer\nBuilt APIs in Ruby and Python.", ("Python", "Ruby")),
        ("[redacted]\nMarketing Manager\nLed campaigns.", ("Marketing",))]
    assert [m.resume_id for m in match_job(RUBY_JOB, [knows, not_at_all]).matches] == ["knows"]


@pytest.mark.parametrize("name,text,skills,kept", [
    ("Ruby Marsh", "Ruby Marsh\nWaiter", ["Ruby"], []), ("Ruby Marsh", "Waiter", ["Ruby"], ["Ruby"]),                      # not from the text
    ("Ruby Marsh", "Ruby Marsh\nRails and Ruby", ["Ruby"], ["Ruby"]), ("Pat Fake", "Pat Fake\nRuby", ["Ruby", "SQL"], ["Ruby", "SQL"])])
def test_only_a_skill_that_is_nothing_but_the_name_is_dropped(name, text, skills, kept):
    assert own_skills(resume(text, name=name, skills=skills)) == kept


def test_a_place_that_is_also_a_skill_is_no_skill():
    r = resume("Pat Fake\nJava, Indonesia\nWaiter", name="Pat Fake", location="Java, Indonesia", skills=["Java"])
    assert own_skills(r) == [] and build_profile(r).text == "[redacted]\n[redacted]\nWaiter"


def test_an_uploaded_resume_is_stored_without_a_skill_that_is_only_the_name(client, store):
    as_role(client, "uploader")
    for name, line in (("Ruby Marsh", "Waiter in a cafe"), ("Ruby Marsh-Low", "Built sites in Ruby")):
        client.post("/upload/", data={"name": name, "email": "r@mail.example", "headline": "",
                                      "resume": (io.BytesIO(make_docx(f"{name}\n{line}\nDocker")), "r.docx")})
    skills = {r.candidate_name: r.skills for r in store.list_resumes()}
    assert skills["Ruby Marsh"] == ["Docker"] and sorted(skills["Ruby Marsh-Low"]) == ["Docker", "Ruby"]


# ---- other ways to write a name -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("name,written", [
    ("Jörg Müller", "Joerg Mueller"), ("Joerg Mueller", "JÖRG MÜLLER"), ("Jörg Müller", "Jorg Muller"), ("Ana Weiß", "Ana Weiss"),
    ("Ana Weiss", "Weiß"), ("Søren Ærø", "Soeren Aeroe"), ("Åse Strøm", "Aase Stroem"), ("Zoë Núñez-Ångström", "Nunez-Aangstroem"),
    ("Jordan Synth", "J0rdan Synth"), ("Jordan Synth", "J0RDAN 5YNTH"), ("Jordan Synth", "JordanSynthCV"),
    ("Jordan Synth", "resume_jordansynth_2024"), ("Jordan Synth", "SynthJordan2024"), ("Иван Петров", "ИВАН ПЕТРОВ"), ("王小明", "王小明负责后端")])
def test_a_name_is_found_in_its_other_spellings(name, written):
    r = resume(f"Backend work\nBy {written} in Python", name=name)
    assert not is_clean(r, r.text)
    text = build_profile(r).text
    assert re.fullmatch(r"Backend work\nBy \W*(?:\w*_?\[redacted\]\W*)+(?:CV|_?\d+|负责后端)? in Python", text), text
    assert is_clean(r, text)


@pytest.mark.parametrize("name,text", [
    ("Jordan Synth", "Jordanian synthesis, J 0 r d"), ("Ana Lee", "Analysis, 4na lees"), ("Joe Bauer", "Bauhaus and bower"),
    ("Ross Moss", "Gross mossy cross"), ("Al Sue", "also sued, 41 5ue")])
def test_words_that_only_resemble_a_name_stay(name, text):
    assert build_profile(resume(text, name=name)).text == text


@pytest.mark.parametrize("header,gone,stays", [
    ('William "Bill" Synth', "Bill", ""), ("William (Bill) Synth", "Bill", ""), ("William ‘Bill’ Synth", "Bill", ""),
    ("Will Synth-Lee", "Lee", ""), ("William Synth\nВильям Синт", "Вильям", ""), ("William Synth 威廉", "威廉", "")])
def test_other_names_in_the_header_are_removed_everywhere(header, gone, stays):
    r = resume(f"{header}\nBackend Engineer\n{gone} led the team\nPython", name="William Synth")
    text = build_profile(r).text
    assert gone not in text and "led the team\nPython" in text and is_clean(r, text)
    assert not is_clean(r, f"{gone} led the team")


def test_a_header_with_contact_details_but_another_name_gives_the_name_away():
    text = "Curriculum Vitae\nJordan Synth\nBackend Engineer\n555-013-7777\nJordan led the team in Python"
    r = resume(text, name="Pat Fake")
    assert header_names(r) == ["Jordan Synth"]
    assert build_profile(r).text == "Curriculum Vitae\n[redacted]\nBackend Engineer\n[redacted]\n[redacted] led the team in Python"


@pytest.mark.parametrize("text", [
    "Truck Driver\npat@mail.example\nTruck Driver since 2019",                       # the address has the name on file
    "Pat Fake\nTruck Driver\n555-013-7777", "Truck Driver\nDrove trucks", "Backend Engineer. Python.\n555-013-7777",
    "Python Docker\n555-013-7777", "Personal Details\n555-013-7777"])
def test_a_title_or_heading_at_the_top_is_not_a_name(text):
    assert header_names(resume(text, name="Pat Fake")) == []


@pytest.mark.parametrize("typed,header,names", [
    ("R. Marsh", "Ruby Marsh", ["Ruby Marsh"]), ("R. Marsh", "Marsh Ruby", []), ("Ina Fakename", "Python\nFakename", []),
    ("Ina Fakename", "Fakename\nPython", []), ("Marsh Low", "Marsh Sales Team", [])])
def test_a_skill_beside_the_surname_is_a_first_name_only_in_front_of_it_in_the_same_line(typed, header, names):
    assert header_names(resume(f"{header}\nBuilt sites", name=typed)) == names


def test_a_resume_in_another_alphabet_is_not_all_names():
    r = resume("Инженер-программист\nОпыт работы: десять лет\nПроекты на Python", name="Ivan Petrov")
    assert header_names(r) == []


# ---- requirements that look like contact details ------------------------------------------------------------------------

@pytest.mark.parametrize("line", [
    "GitHub: Issues and code review", "GitHub: Reviews of pull requests", "GitLab: Wiki", "Slack: Channels and bots", "GitLab (self-hosted)",
    "Shopify.com integrations", "Worked at Cars.com and Zapier.com"])
def test_products_and_companies_are_not_contact_details(line):
    assert redact_text(line, job=True) == line and privacy_findings(line, job=True) == []
    r = resume("Pat Fake\nBackend work\nBuilt sites\n" + line, name="Pat Fake")
    assert build_profile(r).text == "[redacted]\nBackend work\nBuilt sites\n" + line


@pytest.mark.parametrize("line", [
    "GitHub: Synthcoder", "GitHub: Synthcoder and LinkedIn: jsynth", "GitHub: synthcoder for samples", "synthcoder.com", "SynthCoder.com",
    "Synth-coder.com", "Shopify.com/jordan", "jo.Shopify.com"])
def test_usernames_and_personal_sites_still_are(line):
    assert "ynth" not in redact_text(line, job=True) and "jo" not in redact_text(line, job=True)
    assert privacy_findings(line)


def test_a_site_with_a_capital_at_the_top_of_a_resume_is_the_candidates_own():
    for top in ("Synthcoder.com", "555-013-7777 | Synthcoder.com"):
        r = resume(f"Pat Fake\n{top}\nEngineer at Shopify.com\nMore on synthcoder", name="Pat Fake")
        assert contact_values(r) == ["synthcoder"]
        text = build_profile(r).text
        assert "ynthcoder" not in text and "Engineer at Shopify.com" in text


# ---- edge cases from the independent review -----------------------------------------------------------------------------

@pytest.mark.parametrize("line", ["S. Scala", "By S. Scala, Leeds", "S.\nScala", "S. Scala led it", "V. Scala", "Dr. Scala"])
def test_a_first_name_with_an_accent_is_removed_after_its_own_initial(line):
    text = build_profile(resume("Scála Vance\n" + line, name="Scála Vance")).text
    assert "Scala" not in text and "[redacted]" in text


@pytest.mark.parametrize("name,line", [
    ("Scála Vance", "Built in Scala"), ("Scála Vance", "Python, S. Scala developer"), ("Scála Vance", "S\nScala\nPython"),
    ("Rúby Vance", "Java, R. Ruby on Rails too."), ("Rúby Vance", "Python, Ruby, R."), ("Rúby Vance", "Python R Ruby")])
def test_the_skill_stays_next_to_a_letter_that_is_also_the_initial(name, line):
    r = resume(f"{name}\n{line}", name=name)
    assert build_profile(r).text.split("\n", 1)[1] == line and is_clean(r, line)


@pytest.mark.parametrize("name,line", [
    ("Alex Go", "Go developer"), ("Alex Go", "Go 1.22"), ("Alex Go", "Python, Go"), ("Alex Go", "Services in Go and Python"), ("Alex Go", "Python\nGo\nSQL"),
    ("Alex Go", "Skills: Go"), ("Taylor Swift", "iOS, Swift"), ("Taylor Swift", "Swift, iOS"), ("Taylor Swift", "iOS\nSwift"),
    ("Taylor Swift", "SwiftUI, Swift"), ("Taylor Swift", "Swift and Objective-C")])
def test_go_and_swift_stay_where_the_skill_is_meant(name, line):
    r = resume(f"{name}\n{line}", name=name)
    assert build_profile(r).text.split("\n", 1)[1] == line and is_clean(r, line)


@pytest.mark.parametrize("name,line", [
    ("Alex Go", "Go led the team"), ("Alex Go", "I am Go"), ("Alex Go", "Mr. Go"), ("Alex Go", "A. Go"), ("Alex Go", "Referred by Go"),
    ("Alex Go", "Contact Go"), ("Taylor Swift", "Swift led the app"), ("Taylor Swift", "T. Swift"), ("Taylor Swift", "Contact: Swift"),
    ("Taylor Swift", "Swift, Leeds")])
def test_go_and_swift_are_removed_where_the_person_is_meant(name, line):
    r = resume(f"{name}\n{line}", name=name)
    assert not re.search(r"\b(Go|Swift)\b", build_profile(r).text)
    assert name == "Alex Go" or not is_clean(r, line)                   # the gate leaves out parts of two letters: "An", "Jo"


# ---- speed --------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("unit", ["Ruby ", "Ruby, ", "Ruby\n", "R. ", "Ruby and ", "J0rdan", "MüllerMueller "])
def test_a_name_that_is_a_skill_is_judged_quickly(unit):
    text = (unit * 30_000)[:100_000]
    r = resume(f"Ruby Marsh\n{text}", name="Ruby Marsh Müller")
    assert seconds(lambda: build_profile(r)) < 4 and seconds(lambda: privacy_findings(text, identity_values(r))) < 4
