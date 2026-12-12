import pytest

from app.services.parsing import UnsupportedFile, extract_text
from tests.fixtures_util import make_docx, make_pdf

SAMPLE = "Casey Example\nPython developer with Django experience"


def test_pdf_text():
    assert "Django" in extract_text("cv.pdf", make_pdf(SAMPLE))


def test_docx_text():
    assert "Django" in extract_text("cv.DOCX", make_docx(SAMPLE))


def test_txt_text():
    assert extract_text("jd.txt", SAMPLE.encode()) == SAMPLE


@pytest.mark.parametrize("name,data", [
    ("cv.doc", b"x"), ("cv.png", b"x"), ("cv.pdf", b"not a pdf"), ("cv.txt", b"   "),
])
def test_rejects_bad_files(name, data):
    with pytest.raises(UnsupportedFile):
        extract_text(name, data)
