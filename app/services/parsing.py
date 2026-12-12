"""Extract plain text from uploaded PDF / Word / text files.

Used for both resumes and job descriptions.
"""
from __future__ import annotations

import io
import os

ALLOWED_EXTENSIONS = {".pdf": "pdf", ".docx": "docx", ".txt": "text"}
CONTENT_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "text": "text/plain",
}


class UnsupportedFile(ValueError):
    """The file type isn't supported or the file can't be read."""


def file_type_for(filename: str) -> str:
    """'pdf' | 'docx' | 'text'. Raises UnsupportedFile."""
    ext = os.path.splitext(filename or "")[1].lower()
    if ext == ".doc":
        raise UnsupportedFile("Old .doc files aren't supported. Please save as .docx or PDF.")
    if ext not in ALLOWED_EXTENSIONS:
        raise UnsupportedFile("Please upload a PDF or Word (.docx) file.")
    return ALLOWED_EXTENSIONS[ext]


def extract_text(filename: str, data: bytes) -> str:
    """Plain text of the file. Raises UnsupportedFile if unreadable or empty."""
    kind = file_type_for(filename)
    try:
        if kind == "pdf":
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
        elif kind == "docx":
            import docx
            doc = docx.Document(io.BytesIO(data))
            parts = [p.text for p in doc.paragraphs]
            for table in doc.tables:
                for row in table.rows:
                    parts.append(" | ".join(cell.text for cell in row.cells))
            text = "\n".join(parts)
        else:
            text = data.decode("utf-8", errors="replace")
    except UnsupportedFile:
        raise
    except Exception as exc:  # corrupt / encrypted / not really that type
        raise UnsupportedFile(f"Couldn't read this {kind.upper()} file.") from exc
    text = text.replace("\x00", "").strip()
    if not text:
        raise UnsupportedFile("No text found in the file. Scanned image PDFs aren't supported yet.")
    return text
