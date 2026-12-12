"""Recruiter view: search the resume library, open, download and delete resumes.

All routes require the recruiter role (admins are always allowed, see
`app.auth.require_role`). Data access goes through `get_store()` only.
"""
from __future__ import annotations

import io
import re
from typing import List

from flask import (Blueprint, abort, flash, redirect, render_template, request,
                   send_file, url_for)
from markupsafe import Markup, escape

from app.auth import require_role
from app.data import NotFound, get_store
from app.data.models import Resume, Role

bp = Blueprint("recruiter", __name__, url_prefix="/recruiter")

# Upper bound on library results. The store's default (50) is fine for
# searches, but the "list everything" view should show the whole library.
LIBRARY_LIMIT = 1000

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
    q = request.args.get("q", "").strip()
    resumes = get_store().search_resumes(q, limit=LIBRARY_LIMIT)
    return render_template("recruiter/library.html", title="Resume library",
                           q=q, resumes=resumes, top_skills=TOP_SKILLS)


@bp.route("/resumes/<resume_id>", methods=["GET"])
@require_role(Role.RECRUITER)
def resume_detail(resume_id):
    resume = _get_resume_or_404(resume_id)
    # `q` is carried over from the library link so matches can be highlighted.
    q = request.args.get("q", "").strip()
    has_file = get_store().get_resume_file(resume.id) is not None
    return render_template("recruiter/detail.html", title=resume.candidate_name,
                           resume=resume, q=q, has_file=has_file,
                           highlighted_text=highlight(resume.text, q))


@bp.route("/resumes/<resume_id>/file", methods=["GET"])
@require_role(Role.RECRUITER)
def resume_file(resume_id):
    stored = get_store().get_resume_file(resume_id)
    if stored is None:
        abort(404)
    return send_file(io.BytesIO(stored.data),
                     mimetype=stored.content_type or "application/octet-stream",
                     as_attachment=True,
                     download_name=stored.filename or "resume")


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
