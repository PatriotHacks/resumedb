"""Extract plain text from uploaded PDF / Word / text files.

Used for both resumes and job descriptions. Files are untrusted, so parsing is
bounded (see ParseLimits): the type is checked from the file's own bytes, not
just its name; page count, expanded size, extracted text and processing time
are capped; and encrypted or unreadable files are rejected with a clear
message. A rejected file leaves nothing behind (the caller stores nothing).

The checks here run between steps, so one slow step can overrun them. The website
therefore calls this through document_reader.py, which runs it in a process it can stop.
"""
from __future__ import annotations

import io
import os
import time
import zipfile
from dataclasses import dataclass
from typing import List

from app.validation import valid_unicode

ALLOWED_EXTENSIONS = {".pdf": "pdf", ".docx": "docx", ".txt": "text"}
CONTENT_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "text": "text/plain",
}
SUPPORTED_MESSAGE = "Please upload a PDF, Word (.docx) or text (.txt) file."
RESUME_SUPPORTED_MESSAGE = "Please upload a PDF or Word (.docx) file."


class UnsupportedFile(ValueError):
    """The file type isn't supported or the file can't be read."""


@dataclass
class ParseLimits:
    """Resource caps for reading one uploaded document. Override per app with
    config keys PARSE_MAX_PAGES, PARSE_MAX_TEXT_CHARS, PARSE_MAX_SECONDS,
    PARSE_MAX_UNCOMPRESSED_BYTES (DOCX), PARSE_MAX_XML_BYTES (DOCX),
    PARSE_MAX_ZIP_ENTRIES, PARSE_MAX_MEMORY_BYTES."""
    max_pages: int = 60                       # a resume is a few pages; this is generous
    max_text_chars: int = 400_000
    max_seconds: float = 20.0                 # checked between pages / paragraphs
    max_uncompressed_bytes: int = 60 * 1024 * 1024   # whole .docx once unzipped
    max_xml_bytes: int = 5 * 1024 * 1024      # its XML parts alone: they take some 60 times their size in memory
    max_zip_entries: int = 3000
    max_compression_ratio: int = 200          # one entry larger than this ratio looks like a zip bomb
    max_memory_bytes: int = 512 * 1024 * 1024 # of the reader process (document_reader.py)

    @classmethod
    def from_config(cls, config) -> "ParseLimits":
        base = cls()
        return cls(
            max_pages=int(config.get("PARSE_MAX_PAGES", base.max_pages)),
            max_text_chars=int(config.get("PARSE_MAX_TEXT_CHARS", base.max_text_chars)),
            max_seconds=float(config.get("PARSE_MAX_SECONDS", base.max_seconds)),
            max_uncompressed_bytes=int(config.get("PARSE_MAX_UNCOMPRESSED_BYTES", base.max_uncompressed_bytes)),
            max_xml_bytes=int(config.get("PARSE_MAX_XML_BYTES", base.max_xml_bytes)),
            max_zip_entries=int(config.get("PARSE_MAX_ZIP_ENTRIES", base.max_zip_entries)),
            max_memory_bytes=int(config.get("PARSE_MAX_MEMORY_BYTES", base.max_memory_bytes)),
        )


DEFAULT_LIMITS = ParseLimits()
_XML_NO_MEMORY = 2                        # lxml.etree.ErrorTypes.ERR_NO_MEMORY


def file_type_for(filename: str, allowed=("pdf", "docx", "text")) -> str:
    """'pdf' | 'docx' | 'text'. Raises UnsupportedFile."""
    ext = os.path.splitext(filename or "")[1].lower()
    if ext == ".doc":
        raise UnsupportedFile("Old .doc files aren't supported. Please save as .docx or PDF.")
    kind = ALLOWED_EXTENSIONS.get(ext)
    if kind is None or kind not in allowed:
        raise UnsupportedFile(SUPPORTED_MESSAGE if "text" in allowed else RESUME_SUPPORTED_MESSAGE)
    return kind


class _Deadline:
    def __init__(self, seconds: float, clock=time.monotonic):
        self._clock, self._end = clock, clock() + seconds

    def check(self) -> None:
        if self._clock() > self._end:
            raise UnsupportedFile("This file took too long to read, so it was rejected. Please upload a simpler file.")


class _TextLimit:
    """Counts the text that will be returned while it is read. extract_text() strips blanks from both ends, and Word
    ends every table with an empty paragraph, so blanks count only once there is other text on both sides."""

    def __init__(self, limit: int, kind: str):
        self._limit, self._kind, self._total, self._blanks = limit, kind, 0, 0

    def add(self, text: str) -> None:
        body = text.rstrip()
        if body:
            self._total += self._blanks + len(body) if self._total else len(body.lstrip())
            self._blanks = len(text) - len(body)
        else:
            self._blanks += len(text)
        if max(self._total, self._blanks) > self._limit:
            raise UnsupportedFile(f"This {self._kind} contains too much text to process.")


def _page_text(page) -> str:
    """The page's text, with the line breaks that pypdf misses below larger type. It compares the step down to the next text
    with the size of the text above, so a line set close under a large name was joined to it: "Ada SynthEngineer"."""
    pieces: List[str] = []
    breaks: List[int] = []                        # which pieces start a line that pypdf joined to the one above
    above = None                                  # (height on the page, size) of the text before, None where nothing can be told

    def visit(text, page, line, _font, size) -> None:                  # two PDF matrices: where the page's and the line's origin is
        nonlocal above
        if text.strip():
            upright = not (page[1] or page[2] or line[1] or line[2])
            here = (line[5] * page[3] + page[5], size * abs(line[3] * page[3])) if upright else None
            if here and above and not pieces[-1].endswith("\n") and here[1] < above[1] and above[0] - here[0] > 0.8 * here[1]:
                breaks.append(len(pieces))
            above = here
        if text:
            pieces.append(text)
    whole = page.extract_text(visitor_text=visit) or ""
    if breaks and "".join(pieces) == whole:
        for i in breaks:
            pieces[i - 1], pieces[i] = pieces[i - 1].rstrip(" "), "\n" + pieces[i].lstrip(" ")
        whole = "".join(pieces)
    return whole


def _read_pdf(data: bytes, limits: ParseLimits, deadline: _Deadline) -> str:
    if b"%PDF-" not in data[:1024]:
        raise UnsupportedFile("This file isn't a PDF, even though its name says so.")
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        raise UnsupportedFile("This PDF is password-protected. Please upload an unprotected copy.")
    pages = len(reader.pages)
    if pages > limits.max_pages:
        raise UnsupportedFile(f"This PDF has {pages} pages; the limit is {limits.max_pages}.")
    parts, length = [], _TextLimit(limits.max_text_chars, "PDF")
    for page in reader.pages:
        deadline.check()
        chunk = _page_text(page)
        length.add("\n" + chunk if parts else chunk)
        parts.append(chunk)
    return "\n".join(parts)


def _looks_like_xml(head: bytes) -> bool:
    """Judged by content: a part's name doesn't decide whether it is parsed as XML. Anything doubtful counts."""
    head = head.replace(b"\x00", b"").lstrip(b"\xef\xbb\xbf\xfe\xff \t\r\n")          # UTF-16, byte order marks, blanks
    return not head or head.startswith((b"<", b"\x4c\x6f\xa7\x94"))                  # the latter is EBCDIC


def _check_docx_zip(data: bytes, limits: ParseLimits) -> None:
    if not data.startswith(b"PK"):
        raise UnsupportedFile("This file isn't a Word (.docx) document, even though its name says so.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise UnsupportedFile("This file isn't a valid Word (.docx) document.") from exc
    with zf:
        infos = zf.infolist()
        names = {i.filename for i in infos}
        if "word/document.xml" not in names or "[Content_Types].xml" not in names:
            raise UnsupportedFile("This file isn't a Word (.docx) document, even though its name says so.")
        if len(infos) > limits.max_zip_entries:
            raise UnsupportedFile("This Word file contains too many parts to process.")
        total = 0
        for info in infos:
            total += info.file_size
            if info.compress_size and info.file_size > 1_000_000 and \
                    info.file_size / info.compress_size > limits.max_compression_ratio:
                raise UnsupportedFile("This Word file expands abnormally and was rejected.")
        if total > limits.max_uncompressed_bytes:
            raise UnsupportedFile("This Word file is too large once unpacked.")
        if total > limits.max_xml_bytes:
            xml = 0
            for info in infos:
                with zf.open(info) as part:
                    xml += info.file_size if _looks_like_xml(part.read(64)) else 0
            if xml > limits.max_xml_bytes:
                raise UnsupportedFile("This Word file is too complex to process. Please save it as a PDF and upload that.")


def _read_docx(data: bytes, limits: ParseLimits, deadline: _Deadline) -> str:
    _check_docx_zip(data, limits)
    import docx
    from docx.table import _Cell
    doc = docx.Document(io.BytesIO(data))
    parts, length = [], _TextLimit(limits.max_text_chars, "Word file")

    def read(item, separator: str) -> str:
        deadline.check()
        text = item.text
        length.add(separator + text)
        return text

    # Paragraphs and tables in the order of the page, so what a table holds stays under its own heading.
    for table in doc.iter_inner_content():
        if not hasattr(table, "rows"):
            parts.append(read(table, "\n" if parts else ""))
            continue
        for row in table.rows:
            # The cells really in the file, each once. row.cells repeats a merged cell for every column it says it
            # spans, and that number is up to the file.
            length.add("\n" if parts else "")
            cells = row._tr.tc_lst
            # A cell of several paragraphs is a column of the page, so what it ends with and the next cell are not one line.
            between = "\n" if any(len(tc.p_lst) > 1 for tc in cells) else " | "
            parts.append(between.join([read(_Cell(tc, table), between if i else "") for i, tc in enumerate(cells)]))
    return "\n".join(parts)


def _read_text(data: bytes, limits: ParseLimits) -> str:
    if len(data) > limits.max_text_chars * 4:          # a character is at most 4 bytes, so this can be refused undecoded
        raise UnsupportedFile("This text file is too large to process.")
    if data[:1024].count(b"\x00") > 8:
        raise UnsupportedFile("This doesn't look like a text file.")
    text = data.decode("utf-8", errors="replace")
    if len(text) > limits.max_text_chars:
        raise UnsupportedFile("This text file contains too much text to process.")
    return text


def extract_text(filename: str, data: bytes, limits: ParseLimits = None, allowed=("pdf", "docx", "text"),
                 clock=time.monotonic) -> str:
    """Plain text of the file. Raises UnsupportedFile if unreadable, empty,
    protected, mislabelled or over the resource limits."""
    limits = limits or DEFAULT_LIMITS
    kind = file_type_for(filename, allowed)
    deadline = _Deadline(limits.max_seconds, clock)
    try:
        if kind == "pdf":
            text = _read_pdf(data, limits, deadline)
        elif kind == "docx":
            text = _read_docx(data, limits, deadline)
        else:
            text = _read_text(data, limits)
    except (UnsupportedFile, MemoryError):            # out of memory says nothing about the file being corrupt
        raise
    except Exception as exc:  # corrupt / not really that type
        if getattr(exc, "code", None) == _XML_NO_MEMORY and type(exc).__name__ == "XMLSyntaxError":
            raise MemoryError from exc                # how the XML library says it was refused memory (Linux)
        raise UnsupportedFile(f"Couldn't read this {kind.upper()} file.") from exc
    deadline.check()                              # the last page or cell can be the slow one
    text = valid_unicode(text).replace("\x00", "").strip()
    if not text:
        raise UnsupportedFile("No text found in the file. Scanned image PDFs aren't supported yet.")
    return text
