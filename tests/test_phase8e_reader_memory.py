"""Phase 8E: an upload that needs too much memory, from the form to the reader process and back. Synthetic data only.

On Linux the system enforces the limit (RLIMIT_DATA). Elsewhere, and on Linux as well, a thread in the reader watches it.
"""
import io
import os
import random
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from http.cookiejar import CookieJar

import pytest
from werkzeug.datastructures import FileStorage
from werkzeug.test import encode_multipart

from app import processes
from app.services import document_reader
from app.services.parsing import UnsupportedFile, extract_text
from tests.conftest import as_role
from tests.fixtures_util import make_docx

LIMIT = 130 * 1024 * 1024                                   # enough for a reader with an ordinary file, not for the heavy one
FORM = {"name": "Pat Fakename", "email": "pat@mail.example", "headline": ""}


@pytest.fixture(scope="module")
def heavy():
    """A small, valid Word file within every other limit, whose 4 MB of XML take some 200 MB once parsed."""
    pick, out = random.Random(1), io.BytesIO()
    runs = b"".join(b"<i/>%c" % pick.randrange(97, 123) for _ in range(750_000))
    with zipfile.ZipFile(io.BytesIO(make_docx("Pat Fakename\nPython"))) as old, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as new:
        for item in old.infolist():
            data = old.read(item)
            if item.filename == "word/document.xml":
                data = data.replace(b"<w:sectPr", b"<w:p><w:pPr>" + runs + b"</w:pPr></w:p><w:sectPr", 1)
            new.writestr(item.filename, data)
    return out.getvalue()


def upload(client, content):
    return client.post("/upload/", data={**FORM, "resume": (io.BytesIO(content), "cv.docx")})


def stored(app):
    store = app.extensions["resumedb_store"]
    return sorted(r.id for r in store.list_resumes()), sorted(os.listdir(store.files_dir))


@pytest.fixture(params=["as it runs", "only the system's limit"])
def reader(request, tmp_path, monkeypatch):
    """The reader as it is, and on Linux also without its watching thread, so that only the system can stop it."""
    if request.param == "as it runs":
        return
    if sys.platform != "linux":
        pytest.skip("only Linux has this limit")
    script = tmp_path / "reader-python"
    script.write_text(f"#!{sys.executable}\nimport sys\nfrom app.services import document_reader as r\nr._memory_used = lambda: 0\n"
                      f"try:\n    r._main()\nexcept MemoryError:\n    r.os._exit(r._TOO_MUCH_MEMORY)\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("RESUMEDB_PYTHON", str(script))
    monkeypatch.setenv("PYTHONPATH", processes.ROOT)


def test_an_upload_over_the_memory_limit_is_rejected(app, client, heavy, reader, caplog):
    as_role(client, "uploader")
    before = stored(app)
    app.config["PARSE_MAX_MEMORY_BYTES"] = LIMIT
    resp = upload(client, heavy)
    assert resp.status_code == 400 and "too complex to read" in resp.get_data(as_text=True)
    assert stored(app) == before
    assert '"code": 77' in caplog.text and '"reason": "memory"' in caplog.text       # stopped by its own limit, not killed
    assert upload(client, make_docx("Pat Fakename\nPython")).status_code == 302       # an ordinary file fits in the same limit


def test_the_same_file_is_read_with_the_usual_limit(app, client, heavy):
    """So the test above is about memory, and not about another rule for Word files."""
    assert upload(as_role(client, "uploader"), heavy).status_code == 302


SERVER = """
import sys
from werkzeug.serving import make_server
from app import create_app
app = create_app({"TESTING": True, "SECRET_KEY": "synthetic", "RESUMEDB_BACKEND": "mock", "RESUMEDB_DATA_DIR": sys.argv[1],
                  "PARSE_MAX_MEMORY_BYTES": int(sys.argv[2])})
server = make_server("127.0.0.1", 0, app, threaded=True)
print(server.server_port, flush=True)
server.serve_forever()
"""


class Visitor:
    def __init__(self, base, role):
        self.base, self.opener = base, urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        self.send("/preview-role", {"role": role})

    def send(self, path, data=None):
        body, kind = (None, "") if data is None else (lambda b, c: (c, f"multipart/form-data; boundary={b}"))(*encode_multipart(data))
        try:
            with self.opener.open(urllib.request.Request(self.base + path, body, {"Content-Type": kind}), timeout=60) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()


def test_the_server_goes_on_while_every_reader_is_at_its_limit(tmp_path, heavy):
    """A real server process. More uploads than readers, all too big: each is rejected, other pages are answered meanwhile,
    and afterwards the server takes uploads as before."""
    server = subprocess.Popen([sys.executable, "-c", SERVER, str(tmp_path / "data"), str(LIMIT)], cwd=processes.ROOT, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True)
    try:
        base = f"http://127.0.0.1:{int(server.stdout.readline())}"
        answers, slowest = [], 0.0
        visitors = [Visitor(base, "uploader") for _ in range(document_reader.MAX_READERS + 2)]
        threads = [threading.Thread(target=lambda v=v: answers.append(v.send("/upload/", {**FORM, "resume": FileStorage(io.BytesIO(heavy), "cv.docx")})))
                   for v in visitors]
        other = Visitor(base, "recruiter")
        for t in threads:
            t.start()
        while any(t.is_alive() for t in threads):
            start = time.monotonic()
            assert other.send("/recruiter/")[0] == 200
            slowest = max(slowest, time.monotonic() - start)
        assert [code for code, _ in answers] == [400] * len(visitors) and all("too complex to read" in page for _, page in answers)
        assert slowest < 5 and server.poll() is None
        status, page = visitors[0].send("/upload/", {**FORM, "resume": FileStorage(io.BytesIO(make_docx("Pat Fakename\nPython")), "cv.docx")})
        assert status == 200 and "Resume received" in page
        assert "Pat Fakename" in other.send("/recruiter/?q=Fakename")[1]
    finally:
        server.kill()
        server.wait()
        server.stdout.close()


@pytest.mark.parametrize("code, expected", [(2, MemoryError), (4, UnsupportedFile)])
def test_the_xml_library_running_out_of_memory_is_not_a_corrupt_file(monkeypatch, code, expected):
    """Found on Linux: the library reports refused memory as a syntax error, so the person was told the file can't be read."""
    from lxml import etree

    def refused(*args):
        raise etree.XMLSyntaxError("unknown error", code, 0, 0)
    content = make_docx("Python")
    assert etree.ErrorTypes.ERR_NO_MEMORY == 2
    monkeypatch.setattr("docx.Document", refused)
    with pytest.raises(expected):
        extract_text("a.docx", content)
