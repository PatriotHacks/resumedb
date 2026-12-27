"""Uploader view: candidates upload their resume (PDF or Word .docx).

Flow (POST/redirect/GET):
  GET  /upload/       -> the form
  POST /upload/       -> validate, extract text + fields, store, redirect
  GET  /upload/done   -> confirmation of what was stored
  GET  /upload/bulk   -> the form for up to MAX_BATCH_FILES files
  POST /upload/bulk   -> the same steps for each file, then a result per file

Uploading again simply adds another resume record (a newer version).
"""
from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from dataclasses import replace

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for

from app import safelog
from app.auth import context, current_role, require_role
from app.data import DuplicateFile, NotFound, get_store
from app.data.models import Resume, Role, StoredFile
from app.services import parsing
from app.services.document_reader import ReaderBusy, read_document
from app.services.duplicates import is_version_of, possible_duplicates
from app.services.matching.redact import hide_contact_details, own_skills
from app.validation import MAX_BATCH_FILES, MAX_HEADLINE, email_error, filename_error, name_error, size_text

bp = Blueprint("uploader", __name__, url_prefix="/upload")

# Session key holding the id of the resume just uploaded and who uploaded it, so the
# confirmation page only ever shows people their own upload.
_LAST_UPLOAD_KEY = "uploader_last_resume_id"

# Uploaders get the same answer for a known file whatever details they typed: whether those match the stored
# record must not show. Only an admin may store the file again with corrected details.
_ALREADY_STORED = ("This exact file was uploaded before, so it was not stored again. If its details need correcting, "
                   "please contact Salam Consulting.")
_ALREADY_STORED_ADMIN = ("This exact file was uploaded before, so it was not stored again. To correct the name or email it "
                         "was stored with, use the single upload.")

_SAME_DETAILS = "This exact resume is already stored with the same details, so nothing was added."
_BUSY = "Too many files are being read at the moment, so nothing was stored. Please try again in a minute."
_BATCH_TOO_LONG = "Not processed: this batch took too long. Please upload this file again."

UPLOAD_TYPES = {"pdf", "docx"}  # file types candidates may upload


def _validate(name: str, email: str, headline: str, upload) -> dict:
    """User-readable error messages by the name of their field (empty if all good)."""
    errors = {
        "name": name_error(name, required_message="Please enter your full name."),
        "email": email_error(email, required_message="Please enter your email address."),
        "headline": f"Headline is too long (max {MAX_HEADLINE} characters)." if len(headline) > MAX_HEADLINE else None,
        "resume": filename_error(upload.filename) if upload and upload.filename else "Please choose a PDF or Word (.docx) file to upload.",
    }
    return {field: message for field, message in errors.items() if message}


def _file_limit() -> dict:
    limit = current_app.config["MAX_CONTENT_LENGTH"]
    return {"max_file_bytes": limit, "max_file_size": size_text(limit)}


@bp.route("/home")
@require_role(Role.UPLOADER)
def home():
    return render_template("uploader/home.html", title="Welcome", form={}, problems={}, **_file_limit())


@bp.route("/", methods=["GET", "POST"])
@require_role(Role.UPLOADER)
def index():
    if request.method == "GET":
        return render_template("uploader/index.html", form={}, problems={}, **_file_limit())

    form = {
        "name": request.form.get("name", "").strip(),
        "email": request.form.get("email", "").strip(),
        "headline": request.form.get("headline", "").strip(),
    }
    upload = request.files.get("resume")

    def show_form_again(problems=None):
        # 400 so clients/tests can tell the upload didn't go through; the
        # entered values are kept (the file input can't be pre-filled).
        for message in (problems or {}).values():
            flash(message, "error")
        return render_template("uploader/index.html", form=form, problems=problems or {}, **_file_limit()), 400

    errors = _validate(form["name"], form["email"], form["headline"], upload)
    if errors:
        return show_form_again(errors)

    filename = upload.filename
    data = upload.read()
    store = get_store()
    is_admin = current_role() == Role.ADMIN
    try:
        copies = store.resumes_with_file(hashlib.sha256(data).hexdigest())
        if copies and not is_admin:
            raise DuplicateFile
        resume = _read_resume(form, filename, data)
        _store_resume(store, resume, data, unique_file=not is_admin, headline_typed=bool(form["headline"]))
    except DuplicateFile:                        # also when the other copy was stored since the check above
        flash(_SAME_DETAILS if is_admin else _ALREADY_STORED, "info")
        return show_form_again()[0], 409
    except parsing.UnsupportedFile as exc:
        return show_form_again({"resume": str(exc)})
    except ReaderBusy:
        flash(_BUSY, "error")
        return show_form_again()[0], 503
    except Exception as exc:
        safelog.event("upload_save_failed", error=type(exc).__name__, at=safelog.error_at(exc))
        flash("We couldn't save your resume because of a problem on our side. Nothing was stored; please try again.", "error")
        return show_form_again()[0], 503

    session[_LAST_UPLOAD_KEY] = {"id": resume.id, "by": context()}
    flash("Thanks! Your resume was uploaded.", "success")
    if copies:
        # Admins only: this is how a mistyped name or email is corrected.
        flash("The same file was uploaded before with different details. Both records are kept.", "info")
    return redirect(url_for("uploader.done"))


def _read_resume(form, filename, data, max_seconds=float("inf")) -> Resume:
    """The parsed upload, not yet stored. Raises UnsupportedFile. `max_seconds` can only shorten the time for one file.

    Resumes must be a real document (PDF or .docx), checked from the file's own bytes, and within
    the parsing limits. Nothing is stored until this passes."""
    file_type = parsing.file_type_for(filename, allowed=tuple(UPLOAD_TYPES))
    limits = parsing.ParseLimits.from_config(current_app.config)
    text, fields = read_document(filename, data, replace(limits, max_seconds=min(limits.max_seconds, max_seconds)),
                                 allowed=tuple(UPLOAD_TYPES), fields_for={"headline": form["headline"], "name": form["name"]})
    # A headline read from the file is shown in lists, so it is kept only if it holds no contact details.
    if not form["headline"] and hide_contact_details(fields.headline) != fields.headline:
        fields.headline = ""
    resume = Resume(
        candidate_name=form["name"],
        email=form["email"],
        text=text,
        phone=fields.phone,
        location=fields.location,
        headline=fields.headline,
        skills=fields.skills,
        years_experience=fields.years_experience,
        filename=filename,
        file_type=file_type,
        source="upload",
    )
    resume.skills = own_skills(resume)
    return resume


def _store_resume(store, resume: Resume, data: bytes, unique_file: bool, headline_typed: bool = True) -> None:
    store.add_upload(resume, StoredFile(resume.filename, parsing.CONTENT_TYPES[resume.file_type], data),
                     unique_file=unique_file, headline_typed=headline_typed)


# ---- Several resumes at once ------------------------------------------------
@bp.route("/bulk", methods=["GET", "POST"])
@require_role(Role.UPLOADER)
def bulk():
    """Each file comes with its own name and email, in the same order. Files are handled one at a time,
    exactly like a single upload, and one that fails doesn't affect the others."""
    batch = current_app.config["BATCH_MAX_BYTES"]
    limits = {"max_files": MAX_BATCH_FILES, **_file_limit(), "max_batch_bytes": batch, "max_batch_size": size_text(batch)}
    if request.method == "GET":
        return render_template("uploader/bulk.html", title="Bulk upload", **limits)

    uploads = request.files.getlist("resumes")
    names, emails = request.form.getlist("name"), request.form.getlist("email")
    problem = ""
    if not any(f.filename for f in uploads):
        problem = "Please choose at least one PDF or Word (.docx) file."
    elif len(uploads) > MAX_BATCH_FILES:
        problem = (f"You chose {len(uploads)} files; one batch can have at most {MAX_BATCH_FILES}. "
                   "Nothing was stored. Please upload them in smaller batches.")
    elif not len(uploads) == len(names) == len(emails):
        # Never guess which name belongs to which file.
        problem = "Every file needs its own name and email. Nothing was stored. Please choose the files again."
    if problem:
        flash(problem, "error")
        # The browser doesn't send the files back, but what was typed for them returns when they are chosen again.
        typed = [[f.filename, *fields] for f, *fields in zip(uploads, names, emails)] if len(uploads) == len(names) == len(emails) else []
        return render_template("uploader/bulk.html", title="Bulk upload", typed=json.dumps(typed), **limits), 400

    store = get_store()
    stop_at = time.monotonic() + current_app.config["BATCH_MAX_SECONDS"]
    results, stored = [], []
    for upload, name, email in zip(uploads, names, emails):
        form = {"name": name.strip(), "email": email.strip(), "headline": ""}
        if time.monotonic() > stop_at:
            status, message, resume = "error", _BATCH_TOO_LONG, None
        else:
            status, message, resume = _process_file(store, form, upload, stored, stop_at)
        results.append({"filename": upload.filename, "name": form["name"], "status": status, "message": message,
                        "resume": resume, "duplicates": []})
        if resume is not None:
            stored.append(resume)

    is_admin = current_role() == Role.ADMIN
    check_failed = False
    if stored:
        try:
            # Uploaders are only warned about records within their own batch. A warning about the library would
            # tell anyone who types an email or phone number whether that person is in it.
            pool = store.list_resumes() if is_admin else stored
            for row in results:
                if row["resume"] is not None:
                    row["duplicates"] = possible_duplicates(row["resume"], pool)
                    row["newer_version"] = any(is_version_of(row["resume"], r) and r.uploaded_at < row["resume"].uploaded_at
                                               for r in pool)
        except Exception as exc:                 # the files are stored: say so rather than fail the page
            safelog.event("duplicate_check_failed", error=type(exc).__name__, at=safelog.error_at(exc))
            check_failed = True
    # Shown directly, not after a redirect: the results hold names that don't belong in the session cookie,
    # and sending the same batch again stores nothing new.
    counts = Counter(row["status"] for row in results)
    return render_template("uploader/bulk_done.html", title="Upload results", results=results, counts=counts,
                           is_admin=is_admin, check_failed=check_failed)


def _process_file(store, form, upload, stored, stop_at):
    """(status, message, resume or None) for one file of a batch. Never raises."""
    already_stored = _ALREADY_STORED_ADMIN if current_role() == Role.ADMIN else _ALREADY_STORED
    try:
        errors = [e for e in (
            name_error(form["name"], required_message="Please enter this candidate's full name."),
            email_error(form["email"], required_message="Please enter this candidate's email address."),
            filename_error(upload.filename) if upload.filename else "No file was chosen.",
        ) if e]
        limit = current_app.config["MAX_CONTENT_LENGTH"]
        data = upload.read(limit + 1)
        if len(data) > limit:
            errors.append(f"This file is too large (max {size_text(limit)}).")
        if errors:
            return "rejected", " ".join(errors), None
        sha256 = hashlib.sha256(data).hexdigest()
        copies = {r.id for r in store.resumes_with_file(sha256)}
        if copies:                               # before parsing, which is the slow part
            twin = next((r for r in stored if r.id in copies), None)
            if twin is not None:
                return "duplicate", f"Same file as “{twin.filename}” in this batch, so it was stored only once.", None
            return "duplicate", already_stored, None
        resume = _read_resume(form, upload.filename, data, max_seconds=max(0.0, stop_at - time.monotonic()))
        _store_resume(store, resume, data, unique_file=True)       # any copy is refused, so the headline doesn't matter
        return "stored", "", resume
    except (parsing.UnsupportedFile, ReaderBusy) as exc:
        if time.monotonic() > stop_at:           # the batch ran out of time, not this file
            return "error", _BATCH_TOO_LONG, None
        return ("error", _BUSY, None) if isinstance(exc, ReaderBusy) else ("rejected", str(exc), None)
    except DuplicateFile:                        # stored by someone else since the check above
        return "duplicate", already_stored, None
    except Exception as exc:
        safelog.event("batch_file_failed", error=type(exc).__name__, at=safelog.error_at(exc))
        return "error", "This file couldn't be saved because of a problem on our side. Please try it again.", None


@bp.route("/done", methods=["GET"])
@require_role(Role.UPLOADER)
def done():
    last = session.get(_LAST_UPLOAD_KEY)
    resume = None
    if last and last["by"] == context():
        try:
            resume = get_store().get_resume(last["id"])
        except NotFound:
            resume = None
    if resume is None:
        return redirect(url_for("uploader.index"))
    return render_template("uploader/done.html", resume=resume)
