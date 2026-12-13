"""Tiny, dependency-free PDF writer for the FAKE sample resumes.

Only used to give the built-in sample candidates a document to show in the
viewer. Real uploads are always stored exactly as submitted and never pass
through here. Output is deterministic (same text -> same bytes).
"""
from __future__ import annotations

import textwrap
from typing import List, Tuple

PAGE_W, PAGE_H = 612, 792          # US Letter, points
MARGIN = 64
BODY_SIZE, TITLE_SIZE, HEAD_SIZE = 10.5, 20, 11.5
LEADING = 1.45
WRAP = 92                          # characters per body line


def _esc(s: str) -> str:
    s = s.encode("latin-1", "replace").decode("latin-1")
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _layout(text: str) -> List[List[Tuple[str, float, str, float]]]:
    """Return pages of (font, size, text, gap_before) lines."""
    lines: List[Tuple[str, float, str, float]] = []
    raw = text.strip("\n").splitlines()
    for n, line in enumerate(raw):
        stripped = line.strip()
        if n == 0:
            lines.append(("F2", TITLE_SIZE, stripped, 0))
        elif n == 1:
            lines.append(("F1", HEAD_SIZE + 1, stripped, 4))
        elif stripped and stripped.isupper() and len(stripped) < 40:
            lines.append(("F2", HEAD_SIZE, stripped, 10))
        elif not stripped:
            lines.append(("F1", BODY_SIZE, "", 0))
        else:
            indent = "    " if stripped.startswith("- ") else ""
            for k, part in enumerate(textwrap.wrap(stripped, WRAP - len(indent)) or [""]):
                lines.append(("F1", BODY_SIZE, (indent if k else "") + part, 0))
    pages, page, y = [], [], PAGE_H - MARGIN
    for font, size, s, gap in lines:
        step = size * LEADING + gap
        if y - step < MARGIN and page:
            pages.append(page)
            page, y = [], PAGE_H - MARGIN
        page.append((font, size, s, step))
        y -= step
    if page:
        pages.append(page)
    return pages


def make_pdf(text: str, title: str = "Resume") -> bytes:
    pages = _layout(text)
    objects: List[bytes] = []

    def add(obj: bytes) -> int:
        objects.append(obj)
        return len(objects)

    catalog = add(b"")             # filled in below
    pages_id = add(b"")
    f1 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    f2 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    kids = []
    for page in pages:
        ops = ["0.25 g"]
        y = PAGE_H - MARGIN
        for font, size, s, step in page:
            y -= step
            colour = "0.11 0.25 0.31 rg" if font == "F2" else "0.25 g"
            ops.append(f"BT {colour} /{font} {size} Tf {MARGIN} {y:.2f} Td ({_esc(s)}) Tj ET")
        stream = "\n".join(ops).encode("latin-1")
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        kids.append(add(
            (f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] "
             f"/Resources << /Font << /F1 {f1} 0 R /F2 {f2} 0 R >> >> /Contents {content} 0 R >>").encode()))
    objects[catalog - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode()
    objects[pages_id - 1] = (f"<< /Type /Pages /Count {len(kids)} /Kids ["
                             + " ".join(f"{k} 0 R" for k in kids) + "] >>").encode()
    info = add(f"<< /Title ({_esc(title)}) /Producer (Resume DB sample generator) >>".encode("latin-1"))

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += (b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, catalog, info, xref))
    return bytes(out)
