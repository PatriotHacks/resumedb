"""Fixes from the product acceptance review: Word tables in page order, readable excerpts, one upload page for uploaders."""
import io
import re

import docx

from app.data.models import Resume
from app.services.matching.redact import build_profile
from app.services.matching.text import snippet, term_pattern
from app.services.parsing import extract_text
from app.services.resume_fields import extract_fields, resume_sections

from tests.test_qa_search_and_upload import app, client, page, store  # noqa: F401  (fixtures and helpers)


def word(*blocks):
    """A Word file of paragraphs (strings) and tables (lists of rows), in the order given."""
    document = docx.Document()
    for block in blocks:
        if isinstance(block, str):
            document.add_paragraph(block)
            continue
        table = document.add_table(len(block), len(block[0]))
        for row, cells in zip(table.rows, block):
            for cell, value in zip(row.cells, cells):
                cell.text = value
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def test_a_table_stays_under_its_own_heading():
    data = word("Ada Synth", "Experience", [["Role", "Organization", "Dates"],
                                           ["Accountant", "Fake Ledger Ltd", "Jan 2015 - Dec 2020"]],
                "Education", [["Degree", "School", "Year"], ["BSc Accounting", "Example University", "2014"]],
                "Skills", "Excel")
    text = extract_text("a.docx", data)
    order = ["Experience", "Fake Ledger", "Education", "Example University", "Skills", "Excel"]
    assert [text.index(part) for part in order] == sorted(text.index(part) for part in order)
    found = {kind: "\n".join(body) for kind, _, body in resume_sections(text) if kind}
    assert "Fake Ledger" in found["experience"] and "Example University" in found["education"]
    assert "Fake Ledger" not in found["skills"] and "Example University" not in found["skills"]
    fields = extract_fields(text)
    assert fields.years_experience == 6.0 and "Excel" in fields.skills


def evidence(text, term, width=45):
    return snippet(text, term_pattern(term).search(text), width)


def test_an_excerpt_is_whole_words_and_shows_what_was_removed_as_dots():
    text = "Studied mathematics at [redacted] (2011 - 2013) Certifications AWS Certified Engineer Certifications renewed yearly"
    shown = evidence(text, "AWS Certified", 60)
    words = set(text.replace("[redacted]", "…").split())
    assert "[redacted]" not in shown and "AWS Certified" in shown and "at … (2011" in shown
    assert all(part in words for part in shown.strip("… ").split())
    assert evidence("[redacted] [redacted] | Python [redacted]", "Python") == "| Python"
    assert evidence("x" * 80 + " Python " + "y" * 80, "Python") == "…Python…"


def test_an_excerpt_shows_no_more_than_redaction_left():
    profile = build_profile(Resume("Ada Synth", "Ada Synth ada@example.com +1 202-555-0108 Python developer",
                                   email="ada@example.com"))
    shown = evidence(profile.text, "Python")
    assert not re.search(r"Ada|Synth|example\.com|555", shown) and "Python developer" in shown


def test_uploaders_have_one_upload_entry_and_admins_keep_theirs(app):
    uploader = page(client(app, "uploader"), "/upload/home")
    nav = re.search(r'<nav [^>]*aria-label="Main">.*?</nav>', uploader, re.S)[0]
    assert re.findall(r'href="([^"]+)"', nav) == ["/upload/home", "/upload/bulk"]
    assert 'href="/upload/"' not in page(client(app, "uploader"), "/upload/bulk")
    assert 'href="/upload/"' in page(client(app, "admin"), "/upload/bulk")
