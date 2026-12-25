"""Candidate profiles and matching results, with full-length resumes from eight lines of work (tests/cross_industry.py)."""
import html
import io
import re

import pytest

from app import create_app
from app.data.models import Resume, SavedJob
from app.matching_engine import MatchEngine
from app.matching_engine.types import CandidateResult, Criterion, EngineResponse, MatchReason
from app.services.matching import requirements
from app.services.matching.redact import hide_contact_details
from app.services.resume_fields import extract_fields, find_education, find_roles, resume_sections, section_lines, section_of, unwrap
from app.views.recruiter import excerpt, place, reading_text, row_skills
from tests.cross_industry import JOBS, RESUMES
from tests.fixtures_util import make_docx

ROLES = {   # how many positions each resume has, the first of them, and the years they span up to 2026
    "nurse.pdf": (3, "Charge Nurse", 14), "electrician.pdf": (3, "Lead Electrician", 15), "chef.docx": (3, "Executive Chef", 17),
    "teacher.docx": (3, "Head of Year 10", 17), "lawyer.pdf": (3, "Senior Employment Counsel", 14),
    "logistics.pdf": (3, "Operations Manager", 11), "accountant.pdf": (3, "Finance Manager", 9), "site-manager.docx": (3, "Site Manager", 20),
}
CREDENTIAL = {"nurse.pdf": "CCRN", "electrician.pdf": "ECS Gold Card", "chef.docx": "ServSafe", "teacher.docx": "Qualified Teacher Status",
              "lawyer.pdf": "Illinois, 2011", "logistics.pdf": "OSHA 30", "accountant.pdf": "CPA", "site-manager.docx": "SMSTS"}
SKILL = {"nurse.pdf": "Ventilator management", "electrician.pdf": "Three-phase", "chef.docx": "butchery", "teacher.docx": "safeguarding",
         "lawyer.pdf": "mediation", "logistics.pdf": "cold chain", "accountant.pdf": "payroll", "site-manager.docx": "scaffold inspection"}


@pytest.fixture
def app():
    return create_app({"TESTING": True, "SECRET_KEY": "test"})


@pytest.fixture
def store(app):
    return app.extensions["resumedb_store"]


@pytest.fixture
def c(app):
    client = app.test_client()
    client.post("/preview-role", data={"role": "recruiter"})
    return client


def text(response):
    assert response.status_code == 200
    return html.unescape(response.get_data(as_text=True))


def add(store, name="Synth Person", body="", **fields):
    return store.add_resume(Resume(candidate_name=name, text=body, **fields))


# ---- What a resume says, whatever the profession -------------------------------------------------------------

@pytest.mark.parametrize("file", RESUMES)
def test_qualifications_are_found_for_every_line_of_work(file):
    name, _, body = RESUMES[file]
    count, first, years = ROLES[file]
    sections = resume_sections(body)
    roles = find_roles(sections)
    assert len(roles) == count and roles[0].startswith(first)
    assert extract_fields(body, name=name, current_year=2026).years_experience == years
    assert any(CREDENTIAL[file] in line for line in section_lines(sections, "credentials"))
    assert any(SKILL[file] in line for line in section_lines(sections, "skills"))
    # A section ends where the next one starts, so a certificate is not a degree.
    assert 1 <= len(find_education(body)) <= 3 and not any(CREDENTIAL[file] in line for line in find_education(body))


def test_the_headline_is_never_a_section_heading():
    assert extract_fields("Rukmini Synth\nEXECUTIVE SUMMARY\nEmployment lawyer for food companies.", name="Rukmini Synth").headline != "EXECUTIVE SUMMARY"


@pytest.mark.parametrize("line, kind", [
    ("CLINICAL EXPERIENCE", "experience"), ("Employment History:", "experience"), ("Education & Training", "education"),
    ("Licenses/Certifications", "credentials"), ("Bar Admissions", "credentials"), ("Areas of Expertise", "skills"), ("Volunteer Experience", "other"),
    ("experience", ""), ("Experience with budgets, forecasting and suppliers", ""), ("Managed the skills lab.", ""), ("- Education", ""),
    ("Skills training for 40 new employees across three regional sites", ""), ("", ""),
])
def test_headings_stand_alone(line, kind):
    assert section_of(line) == kind


def test_a_position_keeps_the_lines_that_name_it():
    title_above = "Experience\nWard Sister\nCedar Basin Hospital\n2018 - 2022\n- Ran nights"
    employer_only = "Experience\nStaff Nurse\nCedar Basin Hospital, 2015 - 2018\n- Ran days 2016 - 2017"
    assert find_roles(resume_sections(title_above)) == ["Ward Sister, Cedar Basin Hospital, 2018 - 2022"]
    assert find_roles(resume_sections(employer_only)) == ["Staff Nurse, Cedar Basin Hospital, 2015 - 2018"]


def test_a_title_the_app_has_never_heard_of_is_found_by_its_place():
    body = "Experience\nFoxfield Services Jun 2022 - Present\nPeople Generalist\n• Ran onboarding\nHillside Advisory May 2018 - Aug 2019\nPaid internally"
    assert find_roles(resume_sections(body)) == ["People Generalist, Foxfield Services Jun 2022 - Present", "Hillside Advisory May 2018 - Aug 2019"]


def test_a_teacher_works_at_a_school_and_a_student_studies_there():
    years = lambda line: extract_fields(f"Ann Synth\nExperience\n{line}\n", name="Ann Synth", current_year=2026).years_experience   # noqa: E731
    assert years("Teacher of Mathematics, Moorcroft High School, 2016 - present") == 10
    assert years("Student teacher, Moorcroft High School, 2016 - present") is None


def test_only_sentences_broken_by_the_page_are_joined():
    long = "Assign patients by acuity, cover breaks and deployments, and step in"
    assert unwrap(f"{long}\nat the bedside.\nNew line\nlower") == f"{long} at the bedside.\nNew line\nlower"


# ---- Reading the text ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("file", RESUMES)
def test_the_reading_view_leaves_nothing_out(file):
    body = RESUMES[file][2]
    parts = reading_text(body, "")
    shown = "\n".join(html.unescape(str(part)) for pair in parts for part in pair)
    assert shown.split() == body.split() and len(parts) > 5


def test_the_reading_view_escapes_the_resume_and_marks_the_search():
    parts = reading_text("Ann <script>\nSkills\n<b>Python</b> & care", "python")
    assert parts == [("", "Ann &lt;script&gt;"), ("Skills", "&lt;b&gt;<mark>Python</mark>&lt;/b&gt; &amp; care")]


def test_a_text_full_of_headings_is_still_shown_whole():
    parts = reading_text("\n".join(f"Skills\nline{i}" for i in range(500)), "")
    assert len(parts) == 61 and "line499" in parts[-1][1]


def test_a_profile_shows_the_facts_in_the_resumes_own_words(app, c, store):
    body = RESUMES["nurse.pdf"][2]
    r = add(store, "Marisol Ferreira-Okafor", body, email="marisol.fo@example.com", years_experience=14.0, skills=["Communication"])
    page = text(c.get(f"/recruiter/resumes/{r.id}"))
    facts = page[page.index('id="qualifications"'):page.index('id="contact"')]
    for words in ("14 years", "Charge Nurse, Medical ICU", "Puget Valley University", "CCRN", "Ventilator management", "Recognised for the skills filter: Communication"):
        assert words in facts, words
    assert page.index('id="qualifications"') < page.index('id="contact"') < page.index('id="resume"') < page.index('id="notes"')
    assert '<h3 id="part-2">CLINICAL EXPERIENCE</h3>' in page and 'href="#part-2"' in page


def test_missing_facts_are_named_not_hidden(c, store):
    page = text(c.get(f"/recruiter/resumes/{add(store, body='A short note.').id}"))
    for words in ("Not found", "No education section found", "No separate section found", "None recognised", "not that the candidate lacks it"):
        assert words in page


# ---- Lists show no more contact details than they need ---------------------------------------------------------

@pytest.mark.parametrize("location, shown", [
    ("48 Larkspur Lane, Tacoma, WA 98402", "Tacoma, WA"), ("Flat 4, 22 Beacon Hill, Leeds LS6 2AB", "Leeds"), ("Tacoma, WA", "Tacoma, WA"),
    ("London SW1A 1AA, UK", "London, UK"), ("12 Elm St", "See profile"), ("Menlo Park, CA", "Menlo Park, CA"), ("Remote", "Remote"), ("", ""),
])
def test_a_list_shows_the_town_not_the_street(location, shown):
    assert place(location) == shown


def test_library_rows_leave_out_the_address(c, store):
    add(store, "Anneliese Varga", "Teacher", location="Flat 4, 22 Beacon Hill, Leeds LS6 2AB")
    page = text(c.get("/recruiter/?q=anneliese"))
    assert "Leeds" in page and "Beacon Hill" not in page and "LS6" not in page


def test_excerpts_hide_contact_details_around_the_word_that_was_found():
    r = Resume(candidate_name="Ann Synth", text="Referee: Hollis Brandt, hollis@example.org, (555) 010-7788, 9 Quarry Road, Leeds. "
                                                "For ten years she led bakery audits with hollis@example.org and others.")
    shown = html.unescape(str(excerpt(r, "bakery", [])))
    assert "she led bakery audits with … and others." in shown.replace("<mark>", "").replace("</mark>", "")
    assert not re.search(r"example\.org|010-7788|Quarry", shown)
    assert excerpt(r, "7788", []) == "Only in the contact details"


def test_hiding_contact_details_keeps_ordinary_words():
    line = "Led 12 nurses in 2019 – 2023, cut costs by 14% and wrote the 24-hour rota."
    assert hide_contact_details(line) == line


def test_a_row_shows_skills_the_app_does_not_know():
    nurse = Resume(candidate_name="M", text=RESUMES["nurse.pdf"][2], skills=["Communication"])
    assert row_skills(nurse)[0] == "Ventilator management" and row_skills(nurse)[-1] == "Communication"
    known = Resume(candidate_name="M", text=RESUMES["nurse.pdf"][2], skills=["Excel", "SAP", "Budgeting"])
    assert row_skills(known) == ["Excel", "SAP", "Budgeting"]
    assert row_skills(Resume(candidate_name="M", text="Skills\ncall me: ann@example.com, Welding", skills=[])) == ["Welding"]


def test_only_commas_are_no_filter(c):
    assert "Clear all" not in text(c.get("/recruiter/?skills=%2C+%2C"))


def test_there_is_nothing_to_sort_when_a_filter_is_wrong(c):
    page = c.get("/recruiter/?min_years=x&sort=name").get_data(as_text=True)
    assert "Sort by" not in page and '<input type="hidden" name="sort" value="name"' in page


# ---- Results come from the engine's contract, not from the built-in matcher ------------------------------------

class Plain(MatchEngine):
    """The least a replacement returns: scores, some reasons, no weights and no importance."""
    engine_id, display_name, version, external = "plain", "Salam ranking", "1.0", False
    explains = True

    def match(self, request):
        reasons = [MatchReason("Night shifts", "worked nights since 2019")] if self.explains else []
        missing = [MatchReason("Paediatric licence", "no mention")] if self.explains else []
        return EngineResponse([CandidateResult(c.candidate_id, 80 - i * 10, reasons, missing) for i, c in enumerate(request.candidates[:3])],
                              criteria=[Criterion("Night shifts"), Criterion("Paediatric licence")] if self.explains else [])


def result(app, c, engine):
    app.config["MATCH_ENGINE"] = engine
    return text(c.post("/recruiter/match/", data={"job_text": JOBS["ICU charge nurse"]}))


def test_a_replacement_engine_is_shown_without_any_built_in_assumption(app, c):
    page = result(app, c, Plain())
    shown = page[page.index('id="results-heading"'):]
    assert "Matched with Salam ranking" in page and "worked nights since 2019" in page and "Paediatric licence" in page
    assert shown.index("no mention") < shown.index("worked nights since 2019")                       # the gap comes first
    assert "1 met · 1 missing" in page and "What was scored" in page
    for words in ("weight", "Rule-based", "rules can't judge", "Required</dt>", "partly met", "AI matching"):
        assert words not in shown, words


def test_an_engine_without_explanations_is_not_shown_as_no_match(app, c):
    engine = Plain()
    engine.explains = False
    page = result(app, c, engine)
    assert page.count("The requirements were not explained.") == 3 and "0 met" not in page and "What was scored" not in page


def test_the_page_states_the_built_in_weights_from_the_matcher(c, monkeypatch):
    monkeypatch.setitem(requirements.WEIGHTS, ("skill", requirements.MUST), 9.0)
    assert "weight 9<" in text(c.post("/recruiter/match/", data={"job_text": "Must have: Excel, budgeting"}))


def test_requirements_that_were_not_scored_are_said_before_the_ranking(app, c):
    """A nursing licence can't be judged by the rules, so somebody without one can score high."""
    page = text(c.post("/recruiter/match/", data={"job_text": JOBS["ICU charge nurse"]}))
    said = page.index("The scores leave out 4 requirements of this job, such as “Registered nurse licence”.")
    assert said < page.index('id="results-heading"') < page.index('id="not-scored"')
    assert "The scores leave out" not in text(c.post("/recruiter/match/", data={"job_text": "Must have: Excel, budgeting"}))
    assert "The scores leave out" not in result(app, c, Plain())


def test_the_job_form_offers_recent_saved_jobs(c, store):
    for i in range(7):
        store.add_job(SavedJob(title=f"Ward manager {i}", description="Nurse"))
    page = text(c.get("/recruiter/match/"))
    assert page.count("Ward manager") == 5 and "All saved jobs" in page


def test_every_resume_goes_through_upload_profile_and_matching(app, c, store):
    """The whole way with the Word files, whose text has the least structure."""
    up = app.test_client()
    up.post("/preview-role", data={"role": "uploader"})
    for file, (name, email, body) in RESUMES.items():
        r = up.post("/upload/", data={"name": name, "email": email, "resume": (io.BytesIO(make_docx(body)), file.replace(".pdf", ".docx"))},
                    content_type="multipart/form-data")
        assert r.status_code == 302, file
    people = {r.candidate_name: r for r in store.list_resumes()}
    for file, (name, _, _) in RESUMES.items():
        assert CREDENTIAL[file] in text(c.get(f"/recruiter/resumes/{people[name].id}")), file
    page = text(c.post("/recruiter/match/", data={"job_text": JOBS["Finance manager"]}))
    assert page.index("Henrike Vossberg") < page.index("Kwabena Osei-Lindqvist")
