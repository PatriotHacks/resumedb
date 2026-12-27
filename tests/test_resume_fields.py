"""Unit tests for app/services/resume_fields.py (fake data only)."""
from app.services.resume_fields import (
    extract_fields, find_headline, find_location, find_phone, find_skills,
    find_years_experience,
)

SAMPLE = """Jordan Example
Senior Data Engineer
Austin, TX | jordan@example.com | (555) 010-1234

Summary
Data engineer with 8 years of experience building pipelines in Python and SQL.

Experience
Acme Corp, Data Engineer, Jan 2019 - present
Built Spark and Airflow jobs on AWS; containerised services with Docker.
Initech, Analyst, 2015 - 2018
Reporting in Tableau and Excel.
"""


# ---- skills -----------------------------------------------------------------
def test_skills_canonical_case_insensitive():
    assert find_skills("python, POSTGRES and k8s") == ["Python", "PostgreSQL", "Kubernetes"]


def test_skills_whole_word_only():
    # "Java" must not match inside "JavaScript"; "SQL" not inside "MySQL".
    assert find_skills("JavaScript and MySQL") == ["JavaScript", "MySQL"]
    assert find_skills("Scalability and rusty spreadsheets") == []


def test_skills_with_punctuation():
    assert find_skills("C++, C# and .NET; Node.js.") == ["C++", "C#", "Node.js", ".NET"]


def test_skills_no_duplicates_and_empty():
    assert find_skills("AWS aws Amazon Web Services") == ["AWS"]
    assert find_skills("") == []


def test_skills_ignore_common_words():
    assert find_skills("I rested in spring; the rest of the graph node") == []


# ---- phone ------------------------------------------------------------------
def test_phone_formats():
    assert find_phone("Call (555) 010-1234 today") == "(555) 010-1234"
    assert find_phone("tel 555.010.1234") == "555.010.1234"
    assert find_phone("Phone: +1 555 010 1234") == "+1 555 010 1234"


def test_phone_absent_and_not_years():
    assert find_phone("Worked 2015 - 2018 and 2019 - 2021") == ""
    assert find_phone("") == ""


# ---- location ---------------------------------------------------------------
def test_location_city_state():
    assert find_location("Pat\nAustin, TX | pat@example.com") == "Austin, TX"
    assert find_location("Pat\nSan Francisco, CA") == "San Francisco, CA"


def test_location_label():
    assert find_location("Location: London, UK") == "London, UK"


def test_location_unknown():
    assert find_location("Pat Example\nSkills: Python") == ""
    # Two capital letters that aren't a US state are ignored.
    assert find_location("Pat\nAcme, XY") == ""


# ---- years ------------------------------------------------------------------
def test_years_explicit_takes_largest():
    assert find_years_experience("10+ years in IT, 3 years managing teams") == 10.0


def test_years_from_ranges_merges_overlaps():
    text = "Acme 2018 - present\nInitech 2012 to 2016\nSide project 2014 - 2015"
    # 2012-2016 (4) + 2018-2024 (6) = 10; 2014-2015 is inside 2012-2016.
    assert find_years_experience(text, current_year=2024) == 10.0


def test_years_ranges_with_months():
    assert find_years_experience("Jan 2015 – Mar 2019", current_year=2024) == 4.2
    assert find_years_experience("03/2020 - 06/2022", current_year=2024) == 2.3


def test_years_unknown():
    assert find_years_experience("No dates here") is None
    assert find_years_experience("") is None
    # A range ending in the future is ignored.
    assert find_years_experience("2020 - 2099", current_year=2024) is None


# ---- headline ---------------------------------------------------------------
def test_headline_first_title_line_skips_name():
    assert find_headline(SAMPLE, name="Jordan Example") == "Senior Data Engineer"


def test_headline_unknown():
    assert find_headline("Pat Example\npat@example.com\nHobbies: chess") == ""


# ---- all together -----------------------------------------------------------
def test_extract_fields_sample():
    f = extract_fields(SAMPLE, name="Jordan Example", current_year=2024)
    assert f.phone == "(555) 010-1234"
    assert f.location == "Austin, TX"
    assert f.headline == "Senior Data Engineer"
    assert f.years_experience == 8.0
    for skill in ("Python", "SQL", "Spark", "Airflow", "AWS", "Docker", "Tableau", "Excel"):
        assert skill in f.skills


def test_extract_fields_form_headline_wins():
    f = extract_fields(SAMPLE, headline="  Data Platform Lead ")
    assert f.headline == "Data Platform Lead"


def test_extract_fields_blank_text():
    f = extract_fields("")
    assert (f.phone, f.location, f.headline, f.skills, f.years_experience) == ("", "", "", [], None)
