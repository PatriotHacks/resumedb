"""Recruiter view: search the resume library, open, download and delete resumes.

All routes require the recruiter role (admins are always allowed, see
`app.auth.require_role`). Data access goes through `get_store()` only.
"""
from __future__ import annotations

import io
import re
from typing import List

from flask import (Blueprint, abort, flash, make_response, redirect, render_template,
                   request, send_file, url_for)
from markupsafe import Markup, escape

from app.auth import require_role
from app.data import NotFound, get_store
from app.data.models import Resume, Role
from app.validation import clamp_query

bp = Blueprint("recruiter", __name__, url_prefix="/recruiter")

# Resumes per library page. Every match is reachable through the pager.
PAGE_SIZE = 50

# How many skills to show as badges in the library table.
TOP_SKILLS = 5


def _query_terms(query: str) -> List[str]:
    """Split a search query into distinct, non-empty words."""
    seen, terms = set(), []
    for word in query.split():
        key = word.lower()
        if key not in seen:
            seen.add(key)
            terms.append(word)
    return terms


def highlight(text: str, query: str) -> Markup:
    """Return `text` HTML-escaped, with whole-word query matches in <mark>.

    Safety: the text is split around matches and every piece (matched or not)
    is passed through `escape()` before being joined, so resume content can
    never inject HTML. Only our own <mark> tags are left unescaped.
    """
    terms = _query_terms(query)
    if not terms:
        return escape(text)
    # Mirror the store's whole-word, case-insensitive matching. (?<!\w)/(?!\w)
    # are used instead of \b so terms like "c++" or "ci/cd" still match.
    pattern = re.compile(
        r"(?<!\w)(" + "|".join(re.escape(t) for t in terms) + r")(?!\w)",
        re.IGNORECASE,
    )
    out = Markup("")
    last = 0
    for m in pattern.finditer(text):
        out += escape(text[last:m.start()])
        out += Markup("<mark>") + escape(m.group(0)) + Markup("</mark>")
        last = m.end()
    out += escape(text[last:])
    return out


def _get_resume_or_404(resume_id: str) -> Resume:
    try:
        return get_store().get_resume(resume_id)
    except NotFound:
        abort(404)


@bp.route("/", methods=["GET"])
@require_role(Role.RECRUITER)
def library():
    q = clamp_query(request.args.get("q", ""))
    store = get_store()
    total = store.count_resumes(q)
    pages = max(1, -(-total // PAGE_SIZE))
    try:
        page = int(request.args.get("page", "1"))
    except ValueError:
        page = 1
    page = min(max(1, page), pages)
    resumes = store.search_resumes(q, limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE)
    first = (page - 1) * PAGE_SIZE + 1 if resumes else 0
    return render_template("recruiter/library.html", title="Resume library", q=q, resumes=resumes,
                           top_skills=TOP_SKILLS, total=total, page=page, pages=pages,
                           first=first, last=first + len(resumes) - 1 if resumes else 0)


# Content-Security-Policy for the resume detail page. Scripts only from our
# own static files (no inline scripts), no plugins, and resume documents are
# drawn by PDF.js / docx-preview, so nothing from inside a file can execute.
DETAIL_CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "worker-src 'self'",
    "style-src 'self' 'unsafe-inline'",   # docx-preview injects <style> for document formatting
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    "connect-src 'self'",
    "frame-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
])
# The raw file is only ever downloaded or fetched as bytes by the viewer; if a
# browser is ever tricked into rendering it, it gets no scripts and no origin.
FILE_CSP = "default-src 'none'; sandbox"

VIEWABLE = {"pdf": "pdf", "docx": "docx"}


def _newer_version(resume: Resume):
    """The newest *other* record from the same person that was uploaded after this
    one, or None. Used only to offer a clearly labelled link: a record's text,
    preview and download always belong to that record's own submission."""
    if not resume.person_id:
        return None
    newer = [r for r in get_store().list_resumes()
             if r.person_id == resume.person_id and r.id != resume.id and r.uploaded_at > resume.uploaded_at]
    return max(newer, key=lambda r: r.uploaded_at) if newer else None


def _viewer_kind(filename: str, content_type: str) -> str:
    name = (filename or "").lower()
    ext = name.rsplit(".", 1)[-1] if "." in name else ""
    if ext in VIEWABLE:
        return VIEWABLE[ext]
    if content_type == "application/pdf":
        return "pdf"
    return ""


@bp.route("/resumes/<resume_id>", methods=["GET"])
@require_role(Role.RECRUITER)
def resume_detail(resume_id):
    resume = _get_resume_or_404(resume_id)
    # `q` is carried over from the library link so matches can be highlighted.
    q = clamp_query(request.args.get("q", ""))
    # Only the file's name and type are needed to render this page; the viewer
    # fetches the bytes on demand from the file route.
    info = get_store().get_resume_file_info(resume.id)
    doc_kind, doc_reason = "", ""
    if info is None:
        doc_reason = "No original file was stored for this resume, so its text is shown instead."
    else:
        doc_kind = _viewer_kind(*info)
        if not doc_kind:
            doc_reason = (f"“{info[0]}” can't be shown in the browser (only PDF and Word .docx "
                          "files can), so its text is shown instead. You can still download it.")
    resp = make_response(render_template(
        "recruiter/detail.html", title=resume.candidate_name,
        resume=resume, q=q, has_file=info is not None,
        doc_file={"filename": info[0]} if info else None, doc_kind=doc_kind, doc_reason=doc_reason,
        newer_version=_newer_version(resume),
        highlighted_text=highlight(resume.text, q)))
    resp.headers["Content-Security-Policy"] = DETAIL_CSP
    return resp


@bp.route("/resumes/<resume_id>/file", methods=["GET"])
@require_role(Role.RECRUITER)
def resume_file(resume_id):
    """The stored file, byte for byte as it was submitted (always a download)."""
    stored = get_store().get_resume_file(resume_id)
    if stored is None:
        abort(404)
    resp = send_file(io.BytesIO(stored.data),
                     mimetype=stored.content_type or "application/octet-stream",
                     as_attachment=True,
                     download_name=stored.filename or "resume")
    resp.headers["Content-Security-Policy"] = FILE_CSP
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


@bp.route("/resumes/<resume_id>/delete", methods=["POST"])
@require_role(Role.RECRUITER)
def resume_delete(resume_id):
    store = get_store()
    try:
        resume = store.get_resume(resume_id)
        store.delete_resume(resume_id)
    except NotFound:
        abort(404)
    flash(f"Deleted the resume for {resume.candidate_name}.", "success")
    return redirect(url_for("recruiter.library"))
