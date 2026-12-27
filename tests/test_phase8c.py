"""Phase 8C: broken Unicode, bounded document reading, linear text work and names in every Unicode spelling.
Synthetic people and small generated files; limits are lowered and faults injected, so nothing here is heavy."""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
import zipfile
from types import SimpleNamespace

import docx
import pytest

from app import create_app
from app.data.models import Resume, StoredFile
from app.matching_engine import CandidateResult, EngineResponse, MatchEngine
from app.services import document_reader, resume_fields
from app.services.document_reader import ReaderFailed, read_document
from app.services.matching import EngineFailure, match_job, pipeline
from app.services.matching.redact import MAX_MATCH_CHARS, build_profile, identity_values, matched_part, privacy_findings
from app.services.matching.sensitive import drop_invisible, simple_letters
from app.services.parsing import ParseLimits, UnsupportedFile, extract_text
from app.services.resume_fields import extract_fields, find_location, find_years_experience
from app.views import recruiter
from tests.conftest import as_role
from tests.fixtures_util import make_docx, make_pdf

LONE, MENDED = "\ud800", "\ufffd"


def seconds(work):
    start = time.perf_counter()
    work()
    return time.perf_counter() - start


def saved(document):
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


def upload(client, data, name="Pat Fake", filename="cv.docx"):
    return client.post("/upload/", data={"name": name, "email": "pat.fake@example.com", "headline": "",
                                         "resume": (io.BytesIO(data), filename)})


def stored(app):
    store = app.extensions["resumedb_store"]
    return len(store.list_resumes()), len(store.list_people()), sorted(os.listdir(store.files_dir))


# ---- H1: text that can't be sent in a page --------------------------------------------------------------------

def test_lone_surrogates_are_replaced_and_real_characters_kept(monkeypatch):
    pages = f"Pat {LONE}Fake", "\ud83d\ude00 \U0001F680 naïve 名前", "\udc00"
    monkeypatch.setattr("pypdf.PageObject.extract_text", lambda self, **_: next(texts))
    texts = iter(["\n".join(pages)])
    text = extract_text("a.pdf", make_pdf("x"))
    assert text == f"Pat {MENDED}Fake\n\U0001F600 \U0001F680 naïve 名前\n{MENDED}"
    text.encode("utf-8")


def test_an_upload_with_broken_text_leaves_every_page_working(app, client, monkeypatch):
    # In this process, so that the fault can be injected; the reader process runs the same two functions.
    def here(filename, data, limits, allowed, fields_for):
        text = extract_text(filename, data, limits, allowed)
        return text, extract_fields(text, **fields_for)
    monkeypatch.setattr("app.views.uploader.read_document", here)
    monkeypatch.setattr("pypdf.PageObject.extract_text", lambda self, **_: f"Location: Fake{LONE}ville\nData Engineer {LONE}\nPython")
    as_role(client, "uploader")
    assert upload(client, make_pdf("x"), filename="cv.pdf").status_code == 302
    assert client.get("/upload/done").status_code == 200
    resume = app.extensions["resumedb_store"].list_resumes()[0]
    assert (resume.location, resume.headline) == (f"Fake{MENDED}ville", f"Data Engineer {MENDED}")
    as_role(client, "recruiter")
    for page in ("/recruiter/", "/recruiter/?q=python", f"/recruiter/resumes/{resume.id}?q=python"):
        assert client.get(page).status_code == 200


def test_records_stored_with_broken_text_are_mended_at_startup(tmp_path):
    config = {"TESTING": True, "SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(tmp_path)}
    old = create_app(config).extensions["resumedb_store"]
    bad = old.add_resume(Resume(candidate_name="Pat Fake", text=f"Python {LONE} \U0001F600", headline=f"Engineer {LONE}",
                                location=LONE), StoredFile("a.pdf", "application/pdf", b"%PDF-1.4 same bytes"))
    others = [r for r in old.list_resumes() if r.id != bad.id]

    app = create_app(config)
    store = app.extensions["resumedb_store"]
    mended = store.get_resume(bad.id)
    assert (mended.text, mended.headline, mended.location) == (f"Python {MENDED} \U0001F600", f"Engineer {MENDED}", MENDED)
    assert [r for r in store.list_resumes() if r.id != bad.id] == others
    assert store.get_resume_file(bad.id).data == b"%PDF-1.4 same bytes"
    client = as_role(app.test_client(), "recruiter")
    assert client.get("/recruiter/").status_code == client.get(f"/recruiter/resumes/{bad.id}").status_code == 200

    before = os.stat(store.db_path).st_mtime_ns
    create_app(config)                                   # nothing left to mend, nothing written
    assert os.stat(store.db_path).st_mtime_ns == before


def test_text_from_an_engine_is_mended_too(app, client, monkeypatch):
    class Broken(MatchEngine):
        engine_id, display_name, version, external = "broken", "Broken text", "1", False

        def match(self, request):
            return EngineResponse(results=[CandidateResult(request.candidates[0].candidate_id, 50.0, note=f"Note {LONE}")],
                                  summary=f"Summary {LONE}")
    monkeypatch.setattr(pipeline, "load_engine", lambda *a, **k: Broken())
    as_role(client, "recruiter")
    r = client.post("/recruiter/match/", data={"job_text": "Python developer required"})
    page = r.get_data(as_text=True)
    assert r.status_code == 200 and f"Summary {MENDED}" in page and f"Note {MENDED}" in page


# ---- H2: Word files ---------------------------------------------------------------------------------------------

def table_docx(rows=2, columns=3):
    document = docx.Document()
    table = document.add_table(rows, columns)
    for r, row in enumerate(table.rows):
        for c, cell in enumerate(row.cells):
            cell.text = f"r{r}c{c}"
    return document, table


def test_table_cells_are_read_in_order_and_merged_ones_once():
    document, table = table_docx()
    assert extract_text("a.docx", saved(document)) == "r0c0 | r0c1 | r0c2\nr1c0 | r1c1 | r1c2"
    document, table = table_docx(1, 3)
    table.cell(0, 0).merge(table.cell(0, 2)).text = "wide"
    assert extract_text("a.docx", saved(document)) == "wide"
    document, table = table_docx(3, 1)
    table.cell(0, 0).merge(table.cell(2, 0)).text = "tall"
    assert extract_text("a.docx", saved(document)).split() == ["tall"]


def test_the_width_a_cell_claims_costs_nothing():
    document, table = table_docx(1, 1)
    table.cell(0, 0)._tc.grid_span = 300_000            # took seconds, and the limit was no protection
    data = saved(document)
    assert seconds(lambda: extract_text("a.docx", data)) < 1
    assert extract_text("a.docx", data) == "r0c0"


def test_the_text_limit_stops_within_a_row(monkeypatch):
    from docx.table import _Cell
    data, real, reads = saved(table_docx(1, 6)[0]), _Cell.text, []
    monkeypatch.setattr(_Cell, "text", property(lambda self: reads.append(1) or real.fget(self)))
    with pytest.raises(UnsupportedFile, match="too much text"):
        extract_text("a.docx", data, ParseLimits(max_text_chars=6))
    assert len(reads) == 2


@pytest.mark.parametrize("name,data,text", [
    ("a.docx", saved(table_docx(1, 2)[0]), "r0c0 | r0c1"), ("a.docx", saved(table_docx(2, 1)[0]), "r0c0\nr1c0"),
    ("a.docx", make_docx("ab\ncd\nef"), "ab\ncd\nef"), ("a.pdf", make_pdf("\n" * 60 + "second page"), None)])
def test_the_text_limit_counts_separators(name, data, text, monkeypatch):
    if name == "a.pdf":
        monkeypatch.setattr("pypdf.PageObject.extract_text", lambda self, **_: "ab")
        text = "ab\nab"
    assert extract_text(name, data, ParseLimits(max_text_chars=len(text))) == text
    with pytest.raises(UnsupportedFile, match="too much text"):
        extract_text(name, data, ParseLimits(max_text_chars=len(text) - 1))


def mixed_docx(*before, blank_end=False):
    """Paragraphs, then a table of one row, then the empty paragraph Word itself puts after a table."""
    document = docx.Document()
    for text in before:
        document.add_paragraph(text)
    table = document.add_table(1, 3)
    for cell, text in zip(table.rows[0].cells, ("a", "", "c")):
        cell.text = text
    if blank_end:
        document.add_paragraph("")
    return saved(document)


@pytest.mark.parametrize("data,text", [
    (make_docx("a"), "a"), (make_docx("ab\n\ncd"), "ab\n\ncd"), (make_docx("  ab\n \n"), "ab"),
    (mixed_docx(), "a |  | c"), (mixed_docx(blank_end=True), "a |  | c"), (mixed_docx("", " "), "a |  | c"),
    (mixed_docx("Skills", "", blank_end=True), "Skills\n\n\na |  | c")])
def test_a_word_file_of_exactly_the_limit_is_accepted(data, text):
    assert extract_text("a.docx", data, ParseLimits(max_text_chars=len(text))) == text
    with pytest.raises(UnsupportedFile, match="too much text"):
        extract_text("a.docx", data, ParseLimits(max_text_chars=len(text) - 1))


def test_blanks_alone_can_still_be_too_much():
    with pytest.raises(UnsupportedFile, match="too much text"):
        extract_text("a.docx", make_docx("a\n" + " " * 50), ParseLimits(max_text_chars=20))


@pytest.mark.parametrize("pages,text", [(["", "ab", "c"], "ab\nc"), (["ab ", "", " c"], "ab \n\n c"), (["ab", "", ""], "ab")])
def test_a_pdf_of_exactly_the_limit_is_accepted(pages, text, monkeypatch):
    data = make_pdf("\n" * 110 + "x")                                              # three pages
    for limit in (len(text), len(text) - 1):
        texts = iter(pages)
        monkeypatch.setattr("pypdf.PageObject.extract_text", lambda self, **_: next(texts))
        if limit == len(text):
            assert extract_text("a.pdf", data, ParseLimits(max_text_chars=limit)) == text
        else:
            with pytest.raises(UnsupportedFile, match="too much text"):
                extract_text("a.pdf", data, ParseLimits(max_text_chars=limit))


@pytest.mark.parametrize("name,data", [("a.docx", saved(table_docx(1, 1)[0])), ("a.pdf", make_pdf("one page"))])
def test_a_slow_last_step_counts(name, data, monkeypatch):
    from docx.table import _Cell
    now, cell, page = [0.0], _Cell.text, "one page"
    monkeypatch.setattr(_Cell, "text", property(lambda self: now.__setitem__(0, 9.0) or cell.fget(self)))
    monkeypatch.setattr("pypdf.PageObject.extract_text", lambda self, **_: now.__setitem__(0, 9.0) or page)
    with pytest.raises(UnsupportedFile, match="took too long"):
        extract_text(name, data, ParseLimits(max_seconds=1), clock=lambda: now[0])


@pytest.mark.parametrize("part", ["word/notes.xml", "word/media/image9.png"])
@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_xml_has_its_own_limit_whatever_a_part_is_called(part, encoding):
    def with_part(content):
        buf = io.BytesIO(make_docx("Python"))
        with zipfile.ZipFile(buf, "a") as z:
            z.writestr(part, content)
        return buf.getvalue()
    with zipfile.ZipFile(io.BytesIO(make_docx("Python"))) as z:
        limits = ParseLimits(max_xml_bytes=sum(i.file_size for i in z.infolist() if not i.filename.endswith(".jpeg")) + 1000)
    with pytest.raises(UnsupportedFile, match="too complex"):
        extract_text("a.docx", with_part(("  <a>" + "b" * 3000 + "</a>").encode(encoding)), limits)
    assert extract_text("a.docx", with_part(b"\x89PNG\r\n" + os.urandom(3000)), limits) == "Python"       # a photo is fine


# ---- H2 and H3: the reader process --------------------------------------------------------------------------------

def test_the_reader_returns_what_reading_here_would():
    text = "Pat Fake\nData Engineer\nAustin, TX\n8 years of experience\nPython 名前 \U0001F600"
    got, fields = read_document("a.docx", make_docx(text), ParseLimits(), fields_for={"headline": "", "name": "Pat Fake"})
    assert got == text and fields == extract_fields(text, name="Pat Fake") and fields.location == "Austin, TX"
    assert read_document("a.txt", text.encode(), ParseLimits()) == (text, None)
    with pytest.raises(UnsupportedFile, match="isn't a PDF"):
        read_document("a.pdf", b"plain", ParseLimits())


@pytest.fixture
def slots(monkeypatch):
    """Two reader slots; checks afterwards that both were given back."""
    s = threading.BoundedSemaphore(2)
    monkeypatch.setattr(document_reader, "_slots", s)
    yield s
    assert s.acquire(blocking=False) and s.acquire(blocking=False)


def test_a_reader_is_stopped_when_its_time_or_memory_is_up(slots, monkeypatch):
    with pytest.raises(UnsupportedFile, match="too complex to read"):
        read_document("a.txt", b"Python", ParseLimits(max_memory_bytes=1))
    monkeypatch.setattr(document_reader, "_STARTUP_SECONDS", 0)
    with pytest.raises(UnsupportedFile, match="took too long"):
        read_document("a.txt", b"Python", ParseLimits(max_seconds=0.01))


def in_a_process(code):
    """Runs code that changes the limits of its own process."""
    return subprocess.run([sys.executable, "-c", "import resource\nfrom app.services import document_reader as reader\n"
                           "from app.services.parsing import ParseLimits\n" + code], capture_output=True, text=True, timeout=30)


def test_a_lower_limit_the_server_runs_under_is_kept():
    done = in_a_process("resource.setrlimit(resource.RLIMIT_CPU, (8, 8))\n"
                        "print(reader.read_document('a.txt', b'Python', ParseLimits()))\n"
                        "reader._enforce(ParseLimits())\nprint(resource.getrlimit(resource.RLIMIT_CPU))")
    assert done.stdout.splitlines() == ["('Python', None)", "(8, 8)"], done.stderr


@pytest.mark.parametrize("inherited,expected", [("5, 8", "(5, 8)"), ("5, 5", "(5, 5)"), ("9, 60", "(9, 25)"), ("40, 60", "(25, 25)")])
def test_the_lower_soft_and_hard_limits_are_both_kept(inherited, expected):
    done = in_a_process(f"resource.setrlimit(resource.RLIMIT_CPU, ({inherited}))\n"
                        "print(reader.read_document('a.txt', b'Python', ParseLimits()))\n"
                        "reader._enforce(ParseLimits())\nprint(resource.getrlimit(resource.RLIMIT_CPU))")
    assert done.stdout.splitlines() == ["('Python', None)", expected], done.stderr


@pytest.mark.parametrize("inherited,expected", [
    ((-1, -1), (300, 300)), ((100, 100), (100, 100)), ((900, 900), (300, 300)), ((100, 200), (100, 200)), ((100, -1), (100, 300)),
    ((200, 900), (200, 300))])
def test_on_linux_the_system_is_told_the_memory_limit(inherited, expected, monkeypatch):
    told = {}
    monkeypatch.setitem(sys.modules, "resource", SimpleNamespace(
        RLIMIT_CPU="cpu", RLIMIT_DATA="data", RLIM_INFINITY=-1, getrlimit=lambda kind: inherited,
        setrlimit=told.__setitem__))
    monkeypatch.setattr(document_reader.threading, "Thread", lambda **kw: SimpleNamespace(start=lambda: None))
    monkeypatch.setattr(sys, "platform", "linux")
    document_reader._enforce(ParseLimits(max_memory_bytes=300))
    assert told["data"] == expected


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux has this limit")
def test_linux_refuses_memory_over_the_limit_without_the_watching_thread():
    done = in_a_process("reader._memory_used = lambda: 0\nreader._enforce(ParseLimits(max_memory_bytes=200 << 20))\n"
                        "kept = bytearray(50 << 20)\ntry:\n    bytearray(400 << 20)\nexcept MemoryError:\n    print('refused')")
    assert done.stdout.strip() == "refused", done.stderr


@pytest.mark.parametrize("function", ["extract_text", "extract_fields"])
def test_running_out_of_memory_is_never_reported_as_a_corrupt_file(function, monkeypatch):
    def full(*args, **kwargs):
        raise MemoryError
    job = json.dumps({"filename": "a.docx", "limits": vars(ParseLimits()), "allowed": ["docx"],
                      "fields_for": {"headline": "", "name": ""}}).encode() + b"\n" + make_docx("Python")
    monkeypatch.setattr(document_reader, "_enforce", lambda limits: None)              # not on the test process
    monkeypatch.setattr(document_reader.sys, "stdin", io.TextIOWrapper(io.BytesIO(job)))
    monkeypatch.setattr("docx.Document" if function == "extract_text" else "app.services.document_reader.extract_fields", full)
    with pytest.raises(MemoryError):                                                   # exit code 77, "too complex"
        document_reader._main()


def test_a_reader_that_cannot_work_is_not_blamed_on_the_file(slots, monkeypatch):
    monkeypatch.setenv("RESUMEDB_PYTHON", shutil.which("false"))
    with pytest.raises(ReaderFailed):
        read_document("a.txt", b"Python", ParseLimits())


def test_only_so_many_readers_run_at_once(slots):
    slots.acquire(), slots.acquire()
    with pytest.raises(ReaderFailed, match="too many"):
        read_document("a.txt", b"Python", ParseLimits(max_seconds=0.01))
    slots.release(), slots.release()


def test_the_reader_gets_no_secrets_and_its_output_is_not_logged(monkeypatch):
    calls, run = [], document_reader.subprocess.run
    monkeypatch.setattr(document_reader.subprocess, "run", lambda *a, **k: calls.append((a, k)) or run(*a, **k))
    for name in ("SECRET_KEY", "ANTHROPIC_API_KEY", "SUPABASE_SERVICE_ROLE_KEY"):
        monkeypatch.setenv(name, "synthetic-secret")
    read_document("a.txt", b"Python", ParseLimits())
    (_, options), = calls
    assert "synthetic-secret" not in str(options["env"]) and options["stderr"] == document_reader.subprocess.DEVNULL


@pytest.mark.parametrize("setting,value,message", [("PARSE_MAX_MEMORY_BYTES", 1, "too complex to read"),
                                                   ("PARSE_MAX_SECONDS", 0, "took too long")])
def test_a_stopped_upload_leaves_nothing_behind(app, client, setting, value, message):
    app.config[setting] = value
    as_role(client, "uploader")
    before = stored(app)
    single = upload(client, make_docx("Python"))
    assert single.status_code == 400 and message in single.get_data(as_text=True)
    batch = client.post("/upload/bulk", data={"name": ["Pat Fake"], "email": ["pat.fake@example.com"],
                                              "resumes": [(io.BytesIO(make_docx("Python")), "cv.docx")]})
    assert message in batch.get_data(as_text=True)
    assert stored(app) == before


@pytest.mark.parametrize("error", [ReaderFailed("x"), OSError("x")])
def test_a_failing_reader_is_a_503_on_both_forms(app, client, monkeypatch, error):
    def fail(*a, **k):
        raise error
    monkeypatch.setattr("app.views.uploader.read_document", fail)
    monkeypatch.setattr("app.views.matching.read_document", fail)
    as_role(client, "uploader")
    before = stored(app)
    assert upload(client, make_docx("Python")).status_code == 503 and stored(app) == before
    as_role(client, "recruiter")
    r = client.post("/recruiter/match/", data={"job_text": "Python kept", "job_file": (io.BytesIO(b"SQL"), "job.txt")})
    assert r.status_code == 503 and "Python kept" in r.get_data(as_text=True)


# ---- H3: work on long lines ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("piece", ["A.", "Aa ", "P.O.", "Jan 2018 - ", "2018-", "5 years experience ", "5 years in ",
                                   "University 2018-2019 ", "no 5 years experience "])
def test_fields_of_a_full_length_line_are_read_quickly(piece):
    text = (piece * (400_000 // len(piece) + 1))[:400_000]
    assert seconds(lambda: extract_fields(text)) < 5


class Counting:
    def __init__(self, pattern):
        self.pattern, self.calls = pattern, 0

    def search(self, *args):
        self.calls += 1
        return self.pattern.search(*args)


@pytest.mark.parametrize("line", ["5 years of Python experience, ", "2010 - 2012, "])
def test_a_line_is_checked_for_school_once(line, monkeypatch):
    counts = []
    for times in (5, 50):
        counting = Counting(re.compile(resume_fields._SCHOOL_WORDS.pattern, re.I))
        monkeypatch.setattr(resume_fields, "_SCHOOL_WORDS", counting)
        find_years_experience("Experience\n" + line * times, current_year=2026)
        counts.append(counting.calls)
        monkeypatch.undo()
    assert counts[0] == counts[1] <= 2


@pytest.mark.parametrize("text,years", [
    ("5 years of Python experience, 9 years of SQL experience", 9.0),
    ("9 years of university teaching experience\n5 years of Python experience", 5.0),
    ("5 years\nof Python experience\nState University", 5.0),              # a match over two lines, school after them
    ("5 years\nof university lab experience", None),                       # school on its second line
    ("no 9 years of Java experience, but 4 years of Python experience", 4.0),
    ("\n10+ years in IT", 10.0),
    ("Experience\nDev 2010 - 2012, 2014 - 2015\nEducation\nState University 2004 - 2008", 3.0),
    ("Dev 2010 - 2012\nState University 2004 - 2008", None),               # no headings, next to a school line
])
def test_years_keep_their_meaning(text, years):
    assert find_years_experience(text, current_year=2026) == years


def test_ordinary_places_are_still_found():
    assert find_location("Pat Fake\nWinston-Salem, NC") == "Winston-Salem, NC"
    assert find_location("Pat | St. Petersburg, FL | pat@example.com") == "St. Petersburg, FL"
    assert find_location("x " * 1000 + "Salt Lake City, UT") == "Salt Lake City, UT"


# ---- M1: showing and matching long resumes ------------------------------------------------------------------------------

def test_only_so_many_words_are_marked_and_all_text_is_shown(monkeypatch):
    monkeypatch.setattr(recruiter, "MAX_MARKS", 2)
    assert recruiter.highlight("<go> go going go &", "go") == "&lt;<mark>go</mark>&gt; <mark>go</mark> going go &amp;"


def test_a_long_text_is_marked_in_one_pass():
    text = "a " * 200_000
    assert seconds(lambda: recruiter.highlight(text, "a")) < 1
    assert recruiter.highlight(text, "a").count("<mark>") == recruiter.MAX_MARKS
    assert recruiter.highlight(text, "a").striptags() == text.strip()


def test_preparing_resumes_ends_with_the_time_of_the_search(app, client, monkeypatch):
    built = []
    monkeypatch.setattr(pipeline, "build_profile", lambda r: built.append(r) or build_profile(r))
    resumes = [Resume(candidate_name=f"Fake {i}", text="Python") for i in range(3)]
    with pytest.raises(EngineFailure) as err:
        pipeline._prepare(resumes, time.monotonic() - 1)
    assert err.value.code == "timeout" and built == []
    assert len(pipeline._prepare(resumes, time.monotonic() + 60)[0]) == len(built) == 3
    app.config["MATCH_ENGINE_TIMEOUT_SECONDS"] = 1e-9
    as_role(client, "recruiter")
    r = client.post("/recruiter/match/", data={"job_text": "Python developer kept"})
    page = r.get_data(as_text=True)
    assert r.status_code == 503 and "preparing the resumes took too long" in page and "Python developer kept" in page


def test_the_last_resume_counts_towards_the_time_too(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(pipeline.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(pipeline, "build_profile", lambda r: now.__setitem__(0, 9.0) or build_profile(r))
    with pytest.raises(EngineFailure, match="took too long"):
        pipeline._prepare([Resume(candidate_name="Pat Fake", text="Python")], deadline=5.0)


def test_only_the_first_part_of_a_very_long_resume_is_matched():
    engine = Recorder()
    line = "Python developer, call 555 010 4477 or Pat Fake\n"
    long = Resume(id="long", candidate_name="Pat Fake", text=line * (2 * MAX_MATCH_CHARS // len(line)) + "Kubernetes")
    short = Resume(id="short", candidate_name="Lee Fake", text="Python developer")
    match_job("Python developer required", [long, short], engine=engine)
    text = max((text for _, text in engine.seen), key=len)
    assert len(text) <= MAX_MATCH_CHARS and "Kubernetes" not in text and "developer" in text
    assert not any(part in text for part in ("Pat", "555", "4477"))              # nothing is cut in half and missed
    report = match_job("Python developer required", [long, short])
    notes = {m.resume_id: m.note for m in report.matches}
    assert notes["short"] == ""
    for part in ("The text of this resume is very long", f"first {MAX_MATCH_CHARS:,} characters", "skills and years of experience",
                 "from the whole resume"):
        assert part in notes["long"]


def test_a_shortened_resume_is_still_matched_on_its_whole_profile(app, client):
    app.extensions["resumedb_store"].add_resume(Resume(
        candidate_name="Pat Fake", skills=["Kubernetes"], years_experience=9.0, text="Python developer\n" * 8000 + "Kubernetes, 9 years of experience"))
    engine = Recorder()
    engine.match = lambda request: setattr(engine, "request", request) or EngineResponse(results=[])
    match_job("Kubernetes required", app.extensions["resumedb_store"].list_resumes(), engine=engine)
    sent = next(c for c in engine.request.candidates if c.years_experience == 9.0)
    assert sent.skills == ("Kubernetes",) and "Kubernetes" not in sent.text                     # what the notice says
    page = as_role(client, "recruiter").post("/recruiter/match/", data={"job_text": "Kubernetes required\n9 years of experience"})
    assert "skills and years of experience on its profile were read from the whole resume" in page.get_data(as_text=True)


@pytest.mark.parametrize("text", ["a" * 5 + " " + "word " * 40_000, "\ufb03 " * 60_000, "\ufdfa" * 100_000 + "\nPython", "x" * 200_000, "", None])
def test_the_matched_part_is_never_longer_than_the_limit(text):
    part = matched_part(text)
    assert len(part) <= MAX_MATCH_CHARS and not part.endswith("wor") and drop_invisible(part) == part


@pytest.mark.parametrize("line", ["word " * 40_000, "\u540d\u524d" * 80_000])                     # the second has no blanks
def test_a_heading_above_one_very_long_line_is_not_all_that_is_matched(line):
    assert len(matched_part("Python\n" + line)) > MAX_MATCH_CHARS - 1010


@pytest.mark.parametrize("piece", ["1 ", "J o ", "A.", "12 Aa ", "jo", "a@", "\ufdfa"])
def test_one_resume_can_not_take_long_to_prepare(piece):
    resume = Resume(candidate_name="Jo Synth", location="Austin, TX", text="Python\n" + (piece * 400_000)[:400_000])
    assert len(matched_part(resume.text)) > MAX_MATCH_CHARS - 1010                         # so it is measured on a full part
    assert seconds(lambda: pipeline._prepare([resume], time.monotonic() + 60)) < 4


# ---- M2: names in every spelling -----------------------------------------------------------------------------------------

class Recorder(MatchEngine):
    engine_id, display_name, version, external = "recorder", "Recorder", "1", False

    def match(self, request):
        self.seen = [(c.headline, c.text) for c in request.candidates]
        return EngineResponse(results=[])


NAME = "Zoë Núñez-Ångström"
SPELLINGS = [unicodedata.normalize(form, NAME) for form in ("NFC", "NFD")]


@pytest.mark.parametrize("typed", SPELLINGS)
@pytest.mark.parametrize("written", SPELLINGS)
def test_a_name_is_removed_in_either_spelling(typed, written):
    engine = Recorder()
    resume = Resume(candidate_name=typed, headline=f"{written} Engineer",
                    text=f"{written}\nPython developer. {written.split()[1]} led the SQL work. Résumé of Zoë\u0308.")
    match_job("Python developer required", [resume], engine=engine)
    (headline, text), = engine.seen
    for part in ("Zoë", "Núñez", "Ångström"):
        assert part not in unicodedata.normalize("NFC", headline + text)
    assert "Python developer" in text and "SQL work" in text and "Engineer" in headline
    assert resume.candidate_name == typed and written in resume.text                    # what is stored and shown stays


@pytest.mark.parametrize("typed", SPELLINGS)
@pytest.mark.parametrize("written", SPELLINGS)
def test_the_gate_sees_a_name_in_either_spelling(typed, written):
    values = identity_values(Resume(candidate_name=typed, text=""))
    assert privacy_findings(f"Led by {written}", values) == ["name or contact value"]


def test_other_identity_values_are_compared_the_same_way():
    nfc, nfd = (unicodedata.normalize(form, "Zoë Núñez") for form in ("NFC", "NFD"))
    resume = Resume(candidate_name="Z. " + nfc.split()[1], location=unicodedata.normalize("NFC", "Málaga, Spain"),
                    text=f"{nfd}\nPython\nMoved to {unicodedata.normalize('NFD', 'Málaga')} with Zoe\u0308")
    text = unicodedata.normalize("NFC", build_profile(resume).text)
    assert "Málaga" not in text and "Zoë" not in text and "Python" in text       # "Zoë" is known from the header only


@pytest.mark.parametrize("name,written", [
    ("Zoë Núñez", "Zoe Nunez"), ("Zoe Nunez", "ZOË NÚÑEZ"), ("Łukasz Sørby", "Lukasz Sorby"),
    ("Jordan Synth", "JordanSynth"), ("Jordan Synth", "jordan_synth"), ("Jordan Synth", "SynthJordan"),
    ("Jordan Synth", "J o r d a n   S y n t h"), ("Jordan Synth", "J.O.R.D.A.N. S.Y.N.T.H."), ("Jordan Synth", "J O R D A N"),
    ("Jordan Q. Synth", "jordansynth92"), ("Zoë Núñez", "zoenunez"),
    ("Anna Synth", "\u0410nn\u0430 S\u0443nth"), ("Иван Петров", "ИВАН ПЕТРОВ"), ("Παύλος Synth", "ΠΑΥΛΟΣ Synth")])
def test_a_name_is_removed_and_noticed_in_other_forms(name, written):
    resume = Resume(candidate_name=name, headline=f"{written} Engineer", text=f"Python developer\nLed by {written}: SQL")
    assert privacy_findings(resume.text, identity_values(resume)) == ["name or contact value"]
    profile = build_profile(resume)
    left = re.sub(r"\[redacted\]|Python developer|Led by|SQL|Engineer|[\W\d_]", "", profile.text + profile.headline)
    assert left == "" and "Python developer" in profile.text and "SQL" in profile.text
    assert privacy_findings(profile.text, identity_values(resume)) == []


@pytest.mark.parametrize("name,text", [
    ("Al In", "Al-Insights analytics, online calling"), ("Ann Otto", "annotation of planned data"),
    ("Dev Rao", "DevOps and development"), ("Jordan Synth", "Synthesis, Jordanian market, J2EE, S y n c"),
    ("Art Mark", "smart marketing, art-directed market"), ("Zoë Núñez", "Zoom, naïve café Müller")])
def test_ordinary_words_that_contain_part_of_a_name_stay(name, text):
    resume = Resume(candidate_name=name, text=text)
    kept = [w for w in text.split() if w.lower().strip(",") not in {p.lower() for p in name.split()}]
    assert all(word in build_profile(resume).text for word in kept if not word.lower().startswith(("al-", "art-")))


@pytest.mark.parametrize("name,skill,line", [
    ("Zoe Scála", "Scala", "Built services in Scala, and SCALA tests"), ("Rúby Marsh", "Ruby", "Ruby on Rails, ruby"),
    ("Ana Pówer", "Power BI", "Power BI dashboards"), ("Ana Maria Lee Scála", "Scala", "Scala. Then R, Scala"),
    ("Rita Scála", "Scala", "R, Scala, Python"), ("Ana Sw\u0456ft", "Swift", "Swift for iOS")])           # a Cyrillic letter in the name
def test_a_skill_spelled_almost_like_the_name_still_counts(name, skill, line):
    written = simple_letters(name).title()
    cases = [(f"{name}\n{line}", ["R", skill, "Python"])]
    if " " not in skill:                                 # "Ana Power" as a heading would make "Power" a name as it is on file
        cases.append((f"{written}\n{line}", []))
    for text, skills in cases:
        resume = Resume(id="1", candidate_name=name, headline=f"{skill} Engineer", text=text, skills=skills)
        engine = Recorder()
        report = match_job(f"{skill} required", [resume], engine=engine)
        assert engine.seen == [(f"{skill} Engineer", f"[redacted]\n{line}")] and report.withheld == 0       # the engine gets the candidate
        report = match_job(f"{skill} required", [resume])
        assert [m.score for m in report.matches] == [100] and report.withheld == 0                 # and so do the rules


@pytest.mark.parametrize("written", [
    "Scála", "SCÁLA", "Sca\u0301la", "Zoe Scala", "ZOE SCALA", "Scala, Zoe", "zoe_scala", "ZoeScala", "S c a l a", "Sc\u0430la",
    "Z. Scala", "Z Scala", "Scala, Z.", "Ms. Scala", "Dr Scala"])
def test_next_to_a_skill_the_name_itself_is_still_removed(written):
    resume = Resume(candidate_name="Zoe Scála", text=f"Backend work\nLed by {written}\nBuilt in Scala")
    assert "name or contact value" in privacy_findings(resume.text, identity_values(resume))
    text = build_profile(resume).text
    assert "Built in Scala" in text and "scala" not in simple_letters(text.replace("Built in Scala", ""))
    assert "zoe" not in simple_letters(text) and privacy_findings(text, identity_values(resume)) == []


@pytest.mark.parametrize("written", ["Ana Maria Scala", "Ana Maria Lee Scala", "Maria Lee Scala", "Lee Scala", "Scala, Ana Maria"])
def test_no_part_of_a_longer_name_is_left_as_a_skill(written):
    resume = Resume(candidate_name="Ana Maria Lee Scála", text=f"Led by {written}: Scala tests")
    text = build_profile(resume).text
    assert re.fullmatch(r"Led by (?:\[redacted\],? ?)+: Scala tests", text), text


def test_a_name_spelled_exactly_like_a_skill_is_removed_where_nothing_shows_the_skill():
    """Until Phase 8E every mention went, and the candidate lost the skill. tests/test_phase8e_names.py has the rest."""
    resume = Resume(candidate_name="Zoe Scala", text="Zoe Scala\nScala led the team\nBuilt in Scala")
    assert build_profile(resume).text == "[redacted]\n[redacted] led the team\nBuilt in Scala"
    assert privacy_findings("Scala", identity_values(resume)) == ["name or contact value"]


def test_a_place_spelled_almost_like_a_skill_is_removed_only_as_a_place():
    resume = Resume(candidate_name="Pat Fake", location="Jáva, Indonesia", text="Lives in Java, Indonesia\nJava developer, moved to Jáva")
    assert build_profile(resume).text == "Lives in [redacted]\nJava developer, moved to [redacted]"


def test_many_skill_mentions_are_checked_quickly():
    resume = Resume(candidate_name="Zoe Scála", text="Scala " * 60_000)
    assert seconds(lambda: pipeline._prepare([resume], time.monotonic() + 60)) < 4


def test_only_names_are_found_in_reverse():
    resume = Resume(candidate_name="Pat Fake", location="Remote Python Team", text="Team Python, Python remote work\nPython remote")
    assert build_profile(resume).text == resume.text


def test_simple_letters_keep_every_position():
    text = "İstanbul ß ﬁ Ǆ \U0001D400 한글 が é e\u0301 naïve–x"
    assert len(simple_letters(text)) == len(text) and "naive-x" in simple_letters(text)


def test_ligatures_and_letter_variants_are_one_spelling_and_signs_stay():
    resume = Resume(candidate_name="Griffin Offley", text="Gri\ufb03n O\ufb04ey\nPython")
    assert build_profile(resume).text == "[redacted]\nPython"
    assert drop_invisible("\uff30\uff59thon \U0001D412\U0001D410\U0001D40B") == "Python SQL"
    for unchanged in ("Java\u2122 m\u00b2 \u00bd \u2026 C# caf\u00e9 \u540d\u524d \u041f\u0440\u0438\u0432\u0435\u0442", "plain ASCII"):
        assert drop_invisible(unchanged) == unchanged
