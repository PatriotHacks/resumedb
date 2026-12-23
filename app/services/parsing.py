"""Extract plain text from uploaded PDF / Word / text files.

Used for both resumes and job descriptions. Files are untrusted, so parsing is
bounded (see ParseLimits): the type is checked from the file's own bytes, not
just its name; page count, expanded size, extracted text and processing time
are capped; and encrypted or unreadable files are rejected with a clear
message. A rejected file leaves nothing behind (the caller stores nothing).
"""
from __future__ import annotations

import io
import os
import re
import time
import zipfile
from dataclasses import dataclass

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
    PARSE_MAX_UNCOMPRESSED_BYTES (DOCX), PARSE_MAX_ZIP_ENTRIES."""
    max_pages: int = 60                       # a resume is a few pages; this is generous
    max_text_chars: int = 400_000
    max_seconds: float = 20.0                 # checked between pages / paragraphs
    max_uncompressed_bytes: int = 60 * 1024 * 1024   # whole .docx once unzipped
    max_zip_entries: int = 3000
    max_compression_ratio: int = 200          # one entry larger than this ratio looks like a zip bomb

    @classmethod
    def from_config(cls, config) -> "ParseLimits":
        base = cls()
        return cls(
            max_pages=int(config.get("PARSE_MAX_PAGES", base.max_pages)),
            max_text_chars=int(config.get("PARSE_MAX_TEXT_CHARS", base.max_text_chars)),
            max_seconds=float(config.get("PARSE_MAX_SECONDS", base.max_seconds)),
            max_uncompressed_bytes=int(config.get("PARSE_MAX_UNCOMPRESSED_BYTES", base.max_uncompressed_bytes)),
            max_zip_entries=int(config.get("PARSE_MAX_ZIP_ENTRIES", base.max_zip_entries)),
        )


DEFAULT_LIMITS = ParseLimits()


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
    parts, total = [], 0
    for page in reader.pages:
        deadline.check()
        chunk = page.extract_text() or ""
        total += len(chunk)
        if total > limits.max_text_chars:
            raise UnsupportedFile("This PDF contains too much text to process.")
        parts.append(chunk)
    return "\n".join(parts)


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


def _read_docx(data: bytes, limits: ParseLimits, deadline: _Deadline) -> str:
    _check_docx_zip(data, limits)
    import docx
    doc = docx.Document(io.BytesIO(data))
    parts, total = [], 0
    for paragraph in doc.paragraphs:
        deadline.check()
        parts.append(paragraph.text)
        total += len(paragraph.text)
        if total > limits.max_text_chars:
            raise UnsupportedFile("This Word file contains too much text to process.")
    for table in doc.tables:
        for row in table.rows:
            deadline.check()
            line = " | ".join(cell.text for cell in row.cells)
            parts.append(line)
            total += len(line)
            if total > limits.max_text_chars:
                raise UnsupportedFile("This Word file contains too much text to process.")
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
    except UnsupportedFile:
        raise
    except Exception as exc:  # corrupt / not really that type
        raise UnsupportedFile(f"Couldn't read this {kind.upper()} file.") from exc
    text = text.replace("\x00", "").strip()
    if not text:
        raise UnsupportedFile("No text found in the file. Scanned image PDFs aren't supported yet.")
    return text
