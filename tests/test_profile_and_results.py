"""Candidate profiles and matching results, with full-length resumes from eight lines of work (tests/cross_industry.py)."""
import html
import io
import re
import time

import pytest

from app import create_app
from app.data.models import Resume, SavedJob
from app.matching_engine import MatchEngine
from app.matching_engine.types import CandidateResult, Criterion, EngineResponse, MatchReason
from app.services.matching import match_job, requirements
from app.services.matching.redact import hide_contact_details, hide_personal_lines
from app.services.resume_fields import (extract_fields, find_education, find_roles, find_years_experience, resume_sections, section_lines,
                                        section_of, unwrap)
from app.views.recruiter import excerpt, place, reading_text, row_skills
from tests.cross_industry import JOBS, RESUMES
from tests.fixtures_util import make_docx

ROLES = {   # how many positions each resume has, the first of them, and the years they span up to the end of 2026
    "nurse.pdf": (3, "Charge Nurse", 14.3), "electrician.pdf": (3, "Lead Electrician", 15.3), "chef.docx": (3, "Executive Chef", 17),
    "teacher.docx": (3, "Head of Year 10", 17.2), "lawyer.pdf": (3, "Senior Employment Counsel", 14),
    "logistics.pdf": (3, "Operations Manager", 11), "accountant.pdf": (3, "Finance Manager", 9), "site-manager.docx": (3, "Site Manager", 20.4),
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


PAID = "Work Experience\nCoordinator, Cedar Works 2020 - 2023\n"


@pytest.mark.parametrize("heading", [
    "Academic Qualifications", "ACADEMIC QUALIFICATIONS:", "Volunteer Experience", "Volunteer Experience (2011 - 2015)", "Volunteer and Community Experience",
    "Unpaid Volunteer Experience", "Voluntary Work", "Community Service", "Licences and Certifications", "Professional Qualifications", "Professional Development",
    "Professional Memberships", "Clinical Placements", "Student Experience", "Research Projects", "Culinary Training", "Selected Publications", "Technical Proficiencies"])
def test_dates_below_another_heading_are_not_employment(heading):
    assert find_years_experience(f"{PAID}{heading}\nCedar programme 2011 - 2015", current_year=2026) == 3


@pytest.mark.parametrize("line", [
    "Master of Education in Teacher Leadership 2011 - 2015", "Master of Education, Teacher Leadership, 2011 - 2015", "Teacher Training, Lime College 2011 - 2015",
    "Doctor of Nursing Practice, Lime University 2011 - 2015", "Student Nurse, Lime School of Nursing 2011 - 2015", "Lime University 2011 - 2015",
    "Volunteer teacher, Lime School 2011 - 2015", "Master of Education in Teacher Leadership\nLime University, 2011 - 2015", "Volunteer work: Food bank 2011 - 2015"])
def test_studying_and_volunteering_in_the_work_section_are_not_employment(line):
    assert find_years_experience(PAID + line, current_year=2026) == 3


@pytest.mark.parametrize("body, years", [
    ("Teacher of Mathematics\nMoorcroft Academy, 2017 - present", 9), ("Moorcroft Academy, 2017 - present\nTeacher of Mathematics\n- Taught", 9),
    ("Teaching Assistant\nBasalt University 2017 - 2021", 4), ("Data Analyst, University of Lime 2018 - 2022", 4), ("Special Education Teacher\nOak School 2017 - present", 9),
    ("Teacher\nOak Academy 2017 - 2020\nLibrarian\nElm School 2012 - 2016", 7), ("Master Electrician, Acme 2015 - 2020", 5),
    ("Cedar Works 2020 - 2023\nTraining Coordinator\nLime University 2011 - 2015", 3),                     # the title is the first employer's
    ("Head of Customer Experience 2018 - 2022\nHead of Training 2014 - 2018", 8), ("Admissions Officer 2018 - 2022\nEducation Consultant, Acme 2014 - 2018", 8),
    ("Northside Training 2016 - 2019\nAcme 2012 - 2016", 7), ("Cedar Training\nInstructor\n2015 - 2018\nCook, Lime Cafe 2010 - 2012", 5),
    ("Teacher of Maths\nOakwood Education Trust\n2015 - 2018\nCook, Lime Cafe 2010 - 2012", 5), ("Developer, A 2018 - 2020\nKey Achievements\n- Fast\nEngineer, B 2010 - 2014", 6)])
def test_jobs_at_schools_and_jobs_that_sound_like_headings_are_employment(body, years):
    assert find_years_experience("Experience\n" + body, current_year=2026) == years


@pytest.mark.parametrize("heading", ["CLINICAL NURSING EXPERIENCE", "Positions Held", "Military Service", "Education and Work Experience"])
def test_more_headings_start_employment(heading):
    assert find_years_experience(f"{heading}\nCook, Cedar Works 2015 - 2020\nEducation\nDiploma 2010 - 2014", current_year=2026) == 5


def layout(work, study, heading="Education"):
    return f"Work Experience\n{work}\n{heading}\n{study}\nSkills\nPython"


STUDIED = "Alder University, 2018 - 2022"
AT_A_SCHOOL = [   # the years each resume shows, whoever the employer is
    ("before studying there", layout("Systems Administrator, Alder University, 2012 - 2020", "Alder University, 2021 - 2024"), 8),
    ("before studying there, a student's title", layout("Research Assistant, Alder University, 2012 - 2020", "Alder University, 2021 - 2024"), 8),
    ("after graduating", layout("Lab Manager, Alder University, 2022 - 2025", STUDIED), 3),
    ("from the year of graduation", layout("Law Librarian, Alder University, 2021 - 2025", "Alder University 2017 - 2021", "Academic Qualifications"), 4),
    ("regular job while studying", layout("Full-time Mathematics Teacher, Alder University, 2018 - 2024", "Part-time Master of Education, Alder University, 2017 - 2022"), 6),
    ("lecturer taking a doctorate", layout("Lecturer, Alder University, 2017 - 2022", "PhD, Alder University, 2020 - 2024"), 5),
    ("permanent assistant while studying", layout("Research Assistant (permanent), Alder University, 2019 - 2021", STUDIED), 2),
    ("student's job", layout("Computer Lab Assistant, Alder University, 2019 - 2021", STUDIED), None),
    ("student's job, school in capitals", layout("Computer Lab Assistant, Alder University, 2019 - 2021", "ALDER UNIVERSITY, 2018 - 2022"), None),
    ("student's job, a line for each part", layout("Computer Lab Assistant\nAlder University\n2019 - 2021", STUDIED), None),
    ("student's job, dates beside the title", layout("Computer Lab Assistant 2019 - 2021\nAlder University", STUDIED), None),
    ("student's job, dates first", layout("2019 - 2021\nComputer Lab Assistant\nAlder University", STUDIED), None),
    ("student's job, study on three lines", layout("Peer Tutor, Alder University, 2019 - 2021", "Alder University\nBSc Economics\n2018 - 2022"), None),
    ("student's job with a dated bullet", layout("Lab Assistant, Alder University, 2017 - 2023\n- Maintained systems during 2020 - 2021", "Alder University, 2016 - 2024"), None),
    ("student's job kept after graduating", layout("Campus Lab Assistant, Alder University, 2019 - 2025", STUDIED), 3),
    ("student's job and another", layout("Computer Lab Assistant, Alder University, 2019 - 2021\nDeveloper, Pine Works, 2023 - 2025", STUDIED), 2),
    ("other school", layout("Lab Assistant, Birch University, 2019 - 2025", STUDIED), 6),
    ("school with a longer name", layout("Library Assistant, North Alder University, 2019 - 2025", STUDIED), 6),
    ("university of", layout("Library Assistant, University of Alder, 2019 - 2025", "University of Birch, 2018 - 2022"), 6),
    ("only a year of graduation", layout("Lab Assistant, Alder University, 2016 - 2018", "BSc, Alder University, 2019"), 2),
    ("study elsewhere in the same section", layout("Lab Assistant, Alder University, 2019 - 2025", "Alder University\nGraduated 2018\nPhD, Birch University 2019 - 2025"), 6),
    ("volunteering there", layout("Lab Assistant, Alder University, 2017 - 2022", "Volunteer mentor, Alder University, 2016 - 2025", "Volunteer Experience"), 5),
    ("an award from there", layout("Library Assistant, Alder University, 2017 - 2023", "Prize of Alder University 2016 - 2024", "Awards"), 6),
    ("paid internship at another school", layout("Paid Engineering Intern, Alder University, 2019 - 2021", "Birch University, 2018 - 2022"), 2),
    ("jobs that overlap study", layout("Supervisor, Fir Works, 2014 - 2021\nManager, Larch Works, 2018 - 2023", STUDIED), 9),
    ("unpaid tutor", layout("Coordinator, Cedar Works 2020 - 2023\nUnpaid volunteer tutor, Civic Centre 2014 - 2018", STUDIED), 3),
    ("paid student title", layout("Paid Student Nurse, Alder University, 2019 - 2021", STUDIED), 2),
    ("paid student title, a line for each part", layout("Paid Student Nurse\nAlder University\n2019 - 2021", STUDIED), 2),
    ("student title, paid beside the employer", layout("Student Nurse\nAlder University (paid placement) 2019 - 2021", STUDIED), 2),
    ("student title, not paid", layout("Student Nurse (not paid), Alder University, 2019 - 2021", STUDIED), None),
    ("full-time student", layout("Full-time student, Alder University, 2019 - 2021", STUDIED), None),
    ("student's job, bullet naming a job", layout("Lab Assistant, Alder University 2018 - 2022\n- Worked as lab technician 2020 - 2022", STUDIED), None),
    ("student's job kept after graduating, bullet", layout("Lab Assistant, Alder University 2019 - 2025\n- Worked as technician 2020 - 2025", STUDIED), 3),
    ("student's job, promoted", layout("Lab Assistant, Alder University 2018 - 2022\n- Promoted to full-time technician 2020 - 2022", STUDIED), 2),
    ("student's job, paid staff in a bullet", layout("Lab Assistant, Alder University 2018 - 2022\n- Trained paid staff as technician 2020 - 2022", STUDIED), None),
    ("unpaid, bullet naming a job", layout("Unpaid Larch Works 2018 - 2023\n- Worked as technician 2020 - 2022", STUDIED), None),
    ("unpaid, then a bullet from another time", layout("Unpaid tutor, Civic Centre 2014 - 2018\n- Manager, Pine Works 2019 - 2024", STUDIED), 5),
    ("unpaid, then a job with dated bullets only", layout("Unpaid tutor, Civic Centre 2014 - 2020\nDeveloper, Pine Works\n- Lead developer 2015 - 2018", STUDIED), 3),
    ("a list of jobs, one unpaid", layout("- Unpaid tutor, Civic Centre 2014 - 2018\n- Nurse, Elm Hospital 2015 - 2017", STUDIED), 2),
    *((f"student nurse, {status}", layout(f"Student Nurse ({status}), Alder University, 2019 - 2021", STUDIED), years) for status, years in (
        ("unpaid staff placement", None), ("not  paid", None), ("not-paid", None), ("non-paid", None), ("without pay", None), ("full-time, unpaid", None),
        ("full-time unpaid", None), ("not a paid position", None), ("not full-time", None), ("paid: no", None), ("supervised by paid staff", None),
        ("staff training", None), ("full-time student", None), ("paid and permanent", 2), ("permanent staff", 2), ("paid part-time", 2), ("full-time", 2),
        ("paid staff position", 2), ("paid, not full-time", 2))),
    *((f"{status} {post}", layout(entry.format(f"{status} {post}"), STUDIED), years) for status, years in (("paid", 2), ("unpaid", None), ("not  paid", None))
      for post, entry in (
        ("clinical placement", "Student Nurse ({}), Alder University, 2019 - 2021"),
        ("placement at Alder University", "Student Nurse, {}, 2019 - 2021"),
        ("internship in cardiology", "Student Nurse ({}), Alder University, 2019 - 2021"),
        ("six-month research internship", "Lab Assistant\nAlder University ({})\n2019 - 2021"),
        ("industrial placement year", "Research Assistant - {}, Alder University, 2019 - 2021"),
        ("clinical placement and internship", "Student Nurse ({}), Alder University, 2019 - 2021"),
        ("clinical rotation on the ward", "Student Nurse on {}, Alder University, 2019 - 2021"),
        ("by the hospital", "Student Nurse ({}), Alder University, 2019 - 2021"))),
    *((f"about something else: {words}", layout(f"Student Nurse ({words}), Alder University, 2019 - 2021", STUDIED), None) for words in (
        "clinical placement", "paid tuition and placement", "paid leave during placement", "arranged paid clinical placement",
        "paid clinical placement: no", "paid clinical placement, later unpaid", "not in a paid clinical placement", "staff supervisor on site")),
    ("paid title at the school", layout("Paid Student Nurse at Alder University, 2019 - 2021", STUDIED), 2),
    ("unpaid placement, not a student's", layout("Technician (unpaid clinical placement), Elm Works, 2019 - 2021", STUDIED), None),
    ("paid placement, not a student's", layout("Technician (paid clinical placement), Elm Works, 2019 - 2021", STUDIED), 2),
    ("arranging unpaid placements", layout("Coordinator, unpaid clinical placements, Elm Works, 2019 - 2021", STUDIED), 2),
    ("unpaid, after the title", layout("Technician (unpaid staff placement), Elm Works, 2019 - 2021", STUDIED), None),
    ("an employer named for unpaid carers", layout("Manager, Unpaid Carers Trust, 2019 - 2021", STUDIED), 2),
    ("unpaid, indented bullet with the same mark", layout("- Unpaid tutor, Civic Centre 2018 - 2023\n  - Worked as Technician 2020 - 2022", STUDIED), None),
    ("unpaid, bullet two levels down", layout("- Unpaid tutor, Civic Centre 2018 - 2023\n  - Ran groups 2019 - 2020\n    - Worked as Technician 2020 - 2022", STUDIED), None),
    ("student's job, indented bullet with the same mark", layout("- Lab Assistant, Alder University 2018 - 2022\n  - Technician 2020 - 2022", STUDIED), None),
    ("unpaid, indented promotion", layout("- Unpaid tutor, Civic Centre 2018 - 2023\n  - Promoted to full-time technician 2020 - 2022", STUDIED), 2),
    ("unpaid, then a peer after an indented bullet", layout("- Unpaid tutor, Civic Centre 2018 - 2023\n  - Helped 2019 - 2020\n- Nurse, Elm Hospital 2020 - 2022", STUDIED), 2),
    ("an indented list of jobs, one unpaid", layout("  - Unpaid tutor, Civic Centre 2018 - 2023\n  - Nurse, Elm Hospital 2020 - 2022", STUDIED), 2),
    ("jobs in bullets under the school", layout("Alder University 2016 - 2024\n- Research Manager 2016 - 2020\n- Laboratory Director 2020 - 2024", STUDIED), 8),
]


class Listener(MatchEngine):
    """Records what a replacement engine is given."""
    engine_id, display_name, version, external = "listener", "Listener", "1", False

    def match(self, request):
        self.years = [p.years_experience for p in request.candidates]
        return EngineResponse([CandidateResult(p.candidate_id, 71.25) for p in request.candidates])


@pytest.mark.parametrize("body, years", [case[1:] for case in AT_A_SCHOOL], ids=[case[0] for case in AT_A_SCHOOL])
def test_work_at_a_school_counts_but_for_a_students_job_while_enrolled_there(app, store, body, years):
    """The same in the stored record, the built-in score and what another engine receives."""
    up = app.test_client()
    up.post("/preview-role", data={"role": "uploader"})
    up.post("/upload/", data={"name": "Campus Synth", "email": "campus@example.com", "resume": (io.BytesIO(make_docx("Campus Synth\n" + body)), "cv.docx")},
            content_type="multipart/form-data")
    person = next(r for r in store.list_resumes() if r.candidate_name == "Campus Synth")
    assert person.years_experience == years
    job = "Required: Python.\n8+ years of experience."
    assert match_job(job, [person]).matches[0].raw_score == pytest.approx(50 + 50 * min((years or 0) / 8, 1))
    app.config["MATCH_ENGINE"] = engine = Listener()
    with app.app_context():
        match_job(job, [person])
    assert engine.years == [years]


def test_a_course_for_a_job_is_not_the_job():
    assert find_years_experience(f"{PAID}Professional Training\nInstructor course 2011 - 2015", current_year=2026) == 3


def test_positions_after_an_employer_that_sounds_like_a_heading_are_listed():
    body = "Experience\nInstructor\nCedar Training\n2015 - 2018\n- Taught\nCook, Lime Cafe 2010 - 2012"
    assert find_roles(resume_sections(body)) == ["Instructor, Cedar Training, 2015 - 2018", "Cook, Lime Cafe 2010 - 2012"]


def test_a_skill_named_experience_starts_no_employment():
    assert find_years_experience("Skills\nUser Experience\nPython 2015 - present", current_year=2026) is None


def test_dates_outside_employment_change_neither_the_stored_years_nor_the_score(app, c, store):
    """From the uploaded Word file to the score: three years at work are half of the six asked for, with or without a degree."""
    up = app.test_client()
    up.post("/preview-role", data={"role": "uploader"})
    job = "Required: Python.\n6+ years of experience."
    bodies = {"Paid Synth": PAID + "Skills\nPython", "Degree Synth": PAID + "Academic Qualifications\nMaster of Education in Teacher Leadership 2011 - 2015\nSkills\nPython",
              "Garden Synth": PAID.replace("2020 - 2023", "2017 - 2023") + "Volunteer Experience\nCommunity garden 2011 - 2017\nSkills\nPython"}
    for name, body in bodies.items():
        up.post("/upload/", data={"name": name, "email": name.split()[0] + "@example.com", "resume": (io.BytesIO(make_docx(f"{name}\nCoordinator\n{body}")), "cv.docx")},
                content_type="multipart/form-data")
    people = [r for r in store.list_resumes() if r.candidate_name in bodies]
    assert {r.candidate_name: r.years_experience for r in people} == {"Paid Synth": 3, "Degree Synth": 3, "Garden Synth": 6}
    found = {m.candidate_name: m for m in match_job(job, people).matches}
    assert {name: m.display_score for name, m in found.items()} == {"Paid Synth": "75", "Degree Synth": "75", "Garden Synth": "100"}
    assert [r.requirement for r in found["Degree Synth"].met if r.partial] == ["6+ years of experience"] and not any(r.partial for r in found["Garden Synth"].met)


def test_a_resume_that_ends_with_a_date_still_opens(c, store):
    body = "Work Experience\n2019 - 2023"
    assert find_roles(resume_sections(body)) == ["2019 - 2023"]
    assert "2019 - 2023" in text(c.get(f"/recruiter/resumes/{add(store, body=body, years_experience=4).id}"))


@pytest.mark.parametrize("body, role", [
    ("North Basin Hospital, 2018 - 2021\nChief Perfusionist\n- Ran bypass", "Chief Perfusionist, North Basin Hospital, 2018 - 2021"),
    ("Foxfield Services · People Generalist Jun 2022 - Present\nHillside House\n- Ran", "Foxfield Services · People Generalist Jun 2022 - Present"),
    ("Foxfield Services – People Generalist – Jun 2022 – Present\nHillside House\n- Ran", "Foxfield Services – People Generalist – Jun 2022 – Present"),
    ("Cedar Hospital\nWard Sister 2018 - 2022\n- Ran nights", "Ward Sister 2018 - 2022")])
def test_titles_are_found_after_a_comma_and_after_other_separators(body, role):
    assert find_roles(resume_sections("Experience\n" + body)) == [role]


def test_entries_of_a_list_are_not_taken_for_the_next_heading(c, store):
    body = ("Licences\nSLS archival certificate\nTower crane certification\nManual handling training\nCertifications\nMerchandise planning certificate\n"
            "Skills\nCommunication skills\nWelding\nEducation\nDiploma")
    sections = resume_sections(body)
    assert section_lines(sections, "credentials") == ["SLS archival certificate", "Tower crane certification", "Manual handling training", "Merchandise planning certificate"]
    assert section_lines(sections, "skills") == ["Communication skills", "Welding"]
    assert [heading for heading, _ in reading_text(body, "")] == ["", "Licences", "Certifications", "Skills", "Education"]
    page = text(c.get(f"/recruiter/resumes/{add(store, body=body).id}"))
    assert "Tower crane certification" in page[page.index('id="qualifications"'):page.index('id="contact"')]


def test_every_jump_link_has_its_heading(c, store):
    page = text(c.get(f"/recruiter/resumes/{add(store, body=RESUMES['nurse.pdf'][2]).id}"))
    links = re.findall(r'<a href="#(part-\d+)">([^<]+)</a>', page)
    assert len(links) > 4 and links == re.findall(r'<h3 id="(part-\d+)">([^<]+)</h3>', page)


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
    ("London SW1A 1AA, UK", "London, UK"),
    ("10115 Berlin, Germany", "Berlin, Germany"), ("75001 Paris, France", "Paris, France"), ("D-10115 Berlin", "Berlin"), ("Singapore 238823", "Singapore"),
    ("10115 Berlin Road, Leeds", "Leeds"), ("12 Elm St", "See profile"), ("Menlo Park, CA", "Menlo Park, CA"), ("Remote", "Remote"), ("", ""),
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


def test_an_excerpt_goes_on_to_a_place_that_can_be_shown():
    r = Resume(candidate_name="Ann Synth", text="Write to bakery@example.org. " + "word " * 100 + "She led the bakery for ten years.")
    assert "She led the <mark>bakery</mark> for ten years." in excerpt(r, "bakery", [])


def test_an_excerpt_keeps_what_follows_a_contact_on_the_same_line():
    r = Resume(candidate_name="Ann Synth", text="Email: london@example.test | London branch manager for ten years.")
    shown = str(excerpt(r, "london", []))
    assert "<mark>London</mark> branch manager for ten years." in shown and "example.test" not in shown


@pytest.mark.parametrize("line, skills", [
    ("See www.example.com/cv, Plumbing, Location: Leeds, Nationality: British", ["Plumbing"]), ("Plumbing; Address: Oakhouse, Veilton", ["Plumbing"]),
    ("Plumbing | Date of birth - 1988 | Welding", ["Plumbing"]), ("Tools: lathe, Plumbing, Welding: MIG", ["Tools: lathe", "Plumbing", "Welding: MIG"])])
def test_a_personal_label_inside_a_line_of_skills_is_hidden(line, skills):
    assert row_skills(Resume(candidate_name="Ann Synth", text=f"Skills\n{line}")) == skills


@pytest.mark.parametrize("line", ["Plumbing, Location: Leeds, Nationality: Exampleland", "Plumbing | Nationality: Exampleland",
                                  "Plumbing (Location: Leeds)", "Plumbing. Nationality: Exampleland", "Plumbing\tCity: Leeds",
                                  "Plumbing, Phone: 555, Location: Leeds", "- Nationality: Exampleland"])
def test_a_personal_label_inside_a_line_is_in_neither_the_skills_nor_the_quote(app, store, line):
    r = store.add_resume(Resume(candidate_name="Ann Synth", text=f"Skills\nWelding\n{line}\nExperience\nYork branch manager, home visits, for ten years"))
    c = app.test_client()
    c.post("/preview-role", data={"role": "recruiter"})
    page = c.get("/recruiter/?q=york").get_data(as_text=True)
    assert "<mark>York</mark> branch manager, home visits, for ten years" in page and "Welding" in page
    assert not re.search("Leeds|Exampleland|Nationality", page)
    assert line.split("\t")[-1] in html.unescape(c.get(f"/recruiter/resumes/{r.id}").get_data(as_text=True))


def test_looking_for_labels_in_long_lines_stays_fast():
    began = time.perf_counter()
    for text in (" " * 400_000, "a, " * 130_000, "a - " * 100_000):
        assert hide_personal_lines(text) == text
    assert time.perf_counter() - began < 5


def test_an_exact_day_is_hidden_in_lists():
    assert hide_contact_details("Born in Leeds on 1988-05-12, at work since 2019-20") == "Born in Leeds on …, at work since 2019-20"


def test_lists_show_no_contact_detail_from_the_skills_section(c, store):
    body = ("Quillon Synth\nSkills\nWelding, https://portfolio.example.org, www.example.com/cv, 555-01-23, 12 Oak Lane, NVQ Level 3\n"
            "Mailing address: 8 Quill Road\nLocation: Oakhouse, Veilton\nNationality: Synthetic\nExperience\nReached at www.example.com/cv in 2020.")
    r = add(store, "Quillon Synth", body)
    assert row_skills(r) == ["Welding", "NVQ Level 3"]
    shortlist = store.add_shortlist("Welders")
    store.add_to_shortlist(shortlist.id, r.id)
    for url in ("/recruiter/?q=quillon", "/recruiter/?q=portfolio", "/recruiter/?location=&q=reached", f"/recruiter/shortlists/{shortlist.id}"):
        page = text(c.get(url))
        row = page[page.index('class="resume-row"'):]
        assert "Welding, NVQ Level 3" in row, url
        for detail in ("example.org", "example.com", "555-01", "Oak Lane", "Quill Road", "Veilton", "Synthetic"):
            assert detail not in row, (url, detail)
    for word in ("portfolio", "oakhouse"):
        assert "Only in the contact details" in text(c.get(f"/recruiter/?q={word}"))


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
    for words in ("weight", "Rule-based", "rules can't judge", "Required</dt>", "partly met", "AI matching", "<dl", ">required<", ">preferred<"):
        assert words not in shown, words


class Mixed(Plain):
    """States the importance of some requirements only, and grades one as half met."""
    def match(self, request):
        return EngineResponse([CandidateResult(c.candidate_id, 62.5, [MatchReason("Night shifts", "", 1.0), MatchReason("Weekend cover", "", 0.5, "nice")],
                                               [MatchReason("Paediatric licence", "", 0.0, "must")]) for c in request.candidates[:1]],
                              criteria=[Criterion("Night shifts"), Criterion("Weekend cover", "nice"), Criterion("Paediatric licence", "must")])


def saved(c, page):
    r = c.post("/recruiter/match/history", data={"result": html.unescape(re.search(r'name="result" value="([^"]+)"', page)[1])})
    return text(c.get(r.location))


def said_of(page, requirement):
    """What the cards say about how important a requirement is."""
    return set(re.findall(rf'<strong>{requirement}</strong>(?: <span class="muted">(\w+)</span>)?</span>', page))


def test_an_importance_the_engine_did_not_state_is_not_made_up(app, c):
    page = result(app, c, Plain())
    assert said_of(page, "Night shifts") == said_of(page, "Paediatric licence") == {""}
    kept = saved(c, page)
    assert said_of(kept, "Other requirement") == {""}                         # saved labels are only those that quote the job
    for shown in (page, kept):
        assert re.findall(r'aria-valuenow="([\d.]+)"', shown) == ["80.0", "70.0", "60.0"]
    page = result(app, c, Mixed())
    assert (said_of(page, "Night shifts"), said_of(page, "Weekend cover"), said_of(page, "Paediatric licence")) == ({""}, {"preferred"}, {"required"})
    assert [t for t in re.findall(r"<dt>([^<]+)</dt>", page) if t in ("Required", "Preferred", "Importance not stated")] == ["Required", "Preferred", "Importance not stated"]


def test_a_list_of_criteria_is_valid_with_and_without_importance(app, c):
    for engine in (Plain(), Mixed()):
        page = result(app, c, engine)
        for shown in (page, saved(c, page)):
            for part in re.findall(r"<dl class=\"criteria\">.*?</dl>", shown, re.S):
                assert part.count("<dt>") == part.count("<dd>") > 0
    assert '<div class="criteria">' in result(app, c, Plain())


def test_a_saved_result_says_that_requirements_were_left_out(c):
    page = saved(c, text(c.post("/recruiter/match/", data={"job_text": JOBS["ICU charge nurse"]})))
    assert "The scores leave out 4 requirements of the job, which rules can't judge." in page
    assert "The scores leave out" not in saved(c, text(c.post("/recruiter/match/", data={"job_text": "Must have: Excel, budgeting"})))


@pytest.mark.parametrize("reads", [0, 1])
def test_a_store_that_fails_while_matching_keeps_the_pasted_text(app, c, store, monkeypatch, reads):
    """It failed from the first read on, or after the saved job was looked up."""
    app.config["PROPAGATE_EXCEPTIONS"] = False
    real, left = store._read, [reads]

    def failing():
        left[0] -= 1
        if left[0] < 0:
            raise OSError("synthetic")
        return real()
    monkeypatch.setattr(store, "_read", failing)
    r = c.post("/recruiter/match/", data={"job_text": "Must have: tower cranes"})
    assert r.status_code == 503 and "Must have: tower cranes" in r.get_data(as_text=True) and "couldn't be read right now" in html.unescape(r.get_data(as_text=True))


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
