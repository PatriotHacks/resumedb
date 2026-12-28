"""What a resume file is read as: lines below large type, periods over two lines, months, columns, places, titles and skills
(QA-01, 02, 04, 08, 15 and 18). Synthetic people only."""
import io
from datetime import date

import pytest

from app.data.models import Resume
from app.services import resume_fields
from app.services.matching.redact import build_profile, identity_values, privacy_findings
from app.services.matching.skills import SKILLS as MATCHER_SKILLS
from app.services.parsing import extract_text
from app.services.resume_fields import (extract_fields, find_headline, find_location, find_roles, find_skills,
                                        find_years_experience, join_periods, resume_sections, section_lines)


def pdf(*lines):
    """A page with each (text, x, y, size) where it says."""
    from reportlab.pdfgen import canvas
    out = io.BytesIO()
    page = canvas.Canvas(out)
    for text, x, y, size in lines:
        page.setFont("Helvetica", size)
        page.drawString(x, y, text)
    page.save()
    return out.getvalue()


# ---- PDF lines -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("x", [50, 90, 300], ids=["at the edge", "centred", "right"])
@pytest.mark.parametrize("size, step", [(17, 13), (25, 14), (32, 12)])
def test_a_line_set_close_under_a_large_name_is_a_line_of_its_own(size, step, x):
    data = pdf(("Ada Synthwell", 50, 750, size), ("Staff Nurse", x, 750 - step, 10), ("Leeds", 50, 735 - step, 10))
    assert extract_text("cv.pdf", data).split("\n") == ["Ada Synthwell", "Staff Nurse", "Leeds"]


@pytest.mark.parametrize("lines, text", [
    ([("Ada Synthwell", 50, 750, 20), ("Leeds", 250, 750, 10)], "Ada Synthwell Leeds"),                # the same line
    ([("H", 50, 750, 20), ("2", 64.5, 746, 10), ("O", 70, 750, 20)], "H2O"),                             # a lowered sign
    ([("x", 50, 750, 20), ("2", 60, 757, 10)], "x2"),                                                    # a raised one
], ids=["same line", "subscript", "superscript"])
def test_smaller_type_on_the_same_line_stays_there(lines, text):
    assert extract_text("cv.pdf", pdf(*lines)) == text


# ---- Names that a file joined to the next word ------------------------------------------------------------------

@pytest.mark.parametrize("name, line", [
    ("Maya Synthchen", "Maya SynthchenSenior Python Engineer"), ("Ann Lee", "Ann LeeSenior Nurse"), ("Viktor Nov\u00e1k", "Viktor Nov\u00e1kSystems Engineer"),
    ("Mary Ann Smith-Jones", "MARY ANN SMITH-JONESNurse"), ("Sora Takasynth", "Sora  TakasynthPrincipal Engineer")])
def test_no_part_of_a_name_joined_to_a_title_is_left(name, line):
    """Records stored before the PDF fix still hold such text."""
    resume = Resume(name, f"{line}\nPython", email="person@example.com", headline=line)
    profile = build_profile(resume)
    for text in (profile.text, profile.headline):
        assert not any(part.lower() in text.lower() for part in name.replace("-", " ").split())
        assert text.split("\n")[0].startswith("[redacted]") and text.split("\n")[0].endswith(line.split()[-1][-5:])
    assert privacy_findings(line, identity_values(resume)) and not privacy_findings(profile.text, identity_values(resume))


# ---- Periods ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("period, years", [
    ("Mar 2021 - Dec\n2026", 5.8), ("Jan 2021 -\nDec 2026", 6.0), ("Mar\n2021 - Dec 2026", 5.8), ("Jan 2021\n\u2013 Present", 6.0),
    ("2012 to\n2016", 4.0), ("2018\n\u2013 2022)", 4.0), ("03/2021 -  \n  12/2026", 5.8)])
def test_a_period_over_two_lines_counts_and_shows_as_one(period, years):
    body = f"Experience\nSecurity Engineer, Cedar Works | {period}\n- Ran audits\nEducation\nBSc, Elm University, 2010 - 2014"
    assert find_years_experience(body, 2026) == years
    assert find_roles(resume_sections(body)) == [f"Security Engineer, Cedar Works | {' '.join(period.split())}"]


@pytest.mark.parametrize("text", ["Engineer, Cedar Works, 2018\n- 2020 award winner", "Engineer since 2018\n- Dec 2020 release lead", "2018 -\n\n2020", "Budget 2018\n2020"])
def test_a_bullet_or_another_paragraph_is_not_the_end_of_a_period(text):
    assert join_periods(text) == text


@pytest.mark.parametrize("jobs, years", [
    ("Dev, A, Jan 2023 - Dec 2026\nDev, B, Jun 2020 - Dec 2022", 6.5),          # rounded down once, not for each job
    ("Dev, A, Jan 2026 - Dec 2026", 1.0), ("Dev, A, Jun 2026 - Dec 2026", 0.5), ("Dev, A, 2026 - 2026", None),
    ("Dev, A, Jan 2020 - Jun 2022\nDev, B, Mar 2021 - Dec 2022", 3.0),          # an overlap counts once
    ("Dev, A, 2018 - 2022", 4.0), ("Dev, A, 2018 - Mar 2022", 4.0), ("Dev, A, Dec 2022 - Jan 2022", None),
    ("Dev, A, 13/2020 - 06/2022", 2.0), ("Dev, A, Spring 2020 - Fall 2022", 2.0), ("Dev, A, 01/2024 - 03/2025", 1.2)])
def test_months_count_where_both_ends_have_one(jobs, years):
    assert find_years_experience(f"Experience\n{jobs}", 2026) == years


def test_a_job_counts_until_today_at_most(monkeypatch):
    class Today(date):
        @classmethod
        def today(cls):
            return cls(2026, 3, 15)
    monkeypatch.setattr(resume_fields, "date", Today)
    for end in ("Present", "Dec 2026", "Mar 2026"):
        assert find_years_experience(f"Experience\nDev, A, Jan 2025 - {end}") == 1.2


@pytest.mark.parametrize("job, study, years", [
    ("Sep 2019 - May 2022", "2018 - 2022", None),                               # the month of graduation isn't known
    ("Sep 2019 - May 2022", "Aug 2018 - May 2021", 1.0), ("2019 - 2024", "Aug 2018 - May 2022", 2.0)])
def test_a_students_job_leaves_out_the_months_of_study(job, study, years):
    assert find_years_experience(f"Experience\nLab Assistant, Alder University, {job}\nEducation\nAlder University, {study}", 2026) == years


# ---- Sections, places, titles and skills --------------------------------------------------------------------------

def test_headings_of_engagements_and_capabilities_start_a_section():
    body = "Certifications\nPMP\nSELECTED ENGAGEMENTS\nPort merger (2024)\nCORE CAPABILITIES\nCalendar planning, QuickBooks\nPUBLICATIONS & SPEAKING\nA talk"
    sections = resume_sections(body)
    assert section_lines(sections, "credentials") == ["PMP"] and section_lines(sections, "skills") == ["Calendar planning, QuickBooks"]
    # Within the work section they belong to one job, whose dates still count.
    assert find_years_experience("Experience\nConsultant, A, 2016 - 2020\nKey Engagements\n- Port\nAnalyst, B, 2012 - 2016", 2026) == 8


def test_the_columns_of_a_word_table_are_not_one_line():
    import docx
    document = docx.Document()
    cells = document.add_table(1, 2).rows[0].cells
    cells[0].text, cells[1].text = "EDUCATION", "SUMMARY"
    cells[0].add_paragraph("BA, Elm University (2018 - 2022)")
    cells[1].add_paragraph("Analyst.")
    row = document.add_table(1, 2).rows[0].cells
    row[0].text, row[1].text = "Excel", "Advanced"
    out = io.BytesIO()
    document.save(out)
    assert extract_text("cv.docx", out.getvalue()).split("\n") == [
        "EDUCATION", "BA, Elm University (2018 - 2022)", "SUMMARY", "Analyst.", "Excel | Advanced"]


@pytest.mark.parametrize("line, place", [
    ("San Jos\u00e9, CA | a@example.com", "San Jos\u00e9, CA"), ("San Jose\u0301, CA", "San Jos\u00e9, CA"), ("Montr\u00e9al, QC", "Montr\u00e9al, QC"),
    ("\u00c9vry Sud, ON", "\u00c9vry Sud, ON"), ("Ada Synth, PE", "")])
def test_towns_with_accents_and_in_canada_are_places(line, place):
    assert find_location(f"Ada Synth\n{line}") == place


@pytest.mark.parametrize("body, title", [
    ("HR Operations Manager | Cedar Group | Mar 2020 - Dec 2026", "HR Operations Manager"), ("Welder, Cedar Yard, 2018 - 2026\nClerk, Elm, 2010 - 2012", "Welder"),
    ("Mar 2019 \u2013 Present\nCharge Nurse\nElm Hospital", "Charge Nurse"), ("Volunteer tutor, Civic Centre, 2018 - 2020", ""), ("Tutor (unpaid), Civic Centre, 2018 - 2020", "")])
def test_without_a_headline_the_first_position_gives_the_title(body, title):
    assert find_headline(f"Ada Synth\nLeeds\nExperience\n{body}", name="Ada Synth") == title


def test_every_skill_the_matcher_knows_can_be_used_in_the_skills_filter():
    """The filter accepts the matcher's spellings, so a skill missing from the resume's list could never be found with it."""
    missing = [name for name, spellings in MATCHER_SKILLS.items()
               if not {s.lower() for s in find_skills(name)} & {name.lower(), *spellings}]
    assert missing == []


def test_a_tight_header_gives_the_right_fields_from_start_to_end():
    data = pdf(("Ada Synthwell", 50, 750, 17), ("Staff Nurse", 50, 737, 10), ("Montr\u00e9al, QC | ada@example.com", 50, 725, 9))
    fields = extract_fields(extract_text("cv.pdf", data), name="Ada Synthwell")
    assert (fields.headline, fields.location) == ("Staff Nurse", "Montr\u00e9al, QC")
