"""Uploader view: candidates upload their resume (PDF or Word .docx).

Flow (POST/redirect/GET):
  GET  /upload/       -> the form
  POST /upload/       -> validate, extract text + fields, store, redirect
  GET  /upload/done   -> confirmation of what was stored

Uploading again simply adds another resume record (a newer version).
"""
from __future__ import annotations


from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for

from app import safelog
from app.auth import require_role
from app.data import NotFound, get_store
from app.data.models import Resume, Role, StoredFile
from app.services import parsing
from app.services.resume_fields import extract_fields
from app.validation import MAX_HEADLINE, email_error, filename_error, name_error

bp = Blueprint("uploader", __name__, url_prefix="/upload")

# Session key holding the id of the resume this browser just uploaded, so the
# confirmation page only ever shows the visitor their own upload.
_LAST_UPLOAD_KEY = "uploader_last_resume_id"

UPLOAD_TYPES = {"pdf", "docx"}  # file types candidates may upload


def _validate(name: str, email: str, headline: str, upload) -> list:
    """Return a list of user-readable error messages (empty if all good)."""
    errors = [e for e in (
        name_error(name, required_message="Please enter your full name."),
        email_error(email, required_message="Please enter your email address."),
    ) if e]
    if len(headline) > MAX_HEADLINE:
        errors.append(f"Headline is too long (max {MAX_HEADLINE} characters).")
    if upload is None or not upload.filename:
        errors.append("Please choose a PDF or Word (.docx) file to upload.")
    elif filename_error(upload.filename):
        errors.append(filename_error(upload.filename))
    return errors


@bp.route("/home")
@require_role(Role.UPLOADER)
def home():
    return render_template("uploader/home.html", title="Welcome", form={})


@bp.route("/", methods=["GET", "POST"])
@require_role(Role.UPLOADER)
def index():
    if request.method == "GET":
        return render_template("uploader/index.html", form={})

    form = {
        "name": request.form.get("name", "").strip(),
        "email": request.form.get("email", "").strip(),
        "headline": request.form.get("headline", "").strip(),
    }
    upload = request.files.get("resume")

    def show_form_again():
        # 400 so clients/tests can tell the upload didn't go through; the
        # entered values are kept (the file input can't be pre-filled).
        return render_template("uploader/index.html", form=form), 400

    errors = _validate(form["name"], form["email"], form["headline"], upload)
    if errors:
        for message in errors:
            flash(message, "error")
        return show_form_again()

    filename = upload.filename
    data = upload.read()
    try:
        # Resumes must be a real document (PDF or .docx), checked from the file's own
        # bytes, and within the parsing limits. Nothing is stored until this passes.
        file_type = parsing.file_type_for(filename, allowed=tuple(UPLOAD_TYPES))
        text = parsing.extract_text(filename, data, limits=parsing.ParseLimits.from_config(current_app.config),
                                    allowed=tuple(UPLOAD_TYPES))
    except parsing.UnsupportedFile as exc:
        flash(str(exc), "error")
        return show_form_again()

    store = get_store()
    # Reuse the existing person for this email (never change their role).
    person = store.find_person_by_email(form["email"])
    created_person = person is None
    try:
        if created_person:
            person = store.add_person(form["name"], form["email"], Role.UPLOADER)
        resume = _save_resume(store, person, form, filename, file_type, text, data)
    except Exception as exc:
        # Leave nothing half-saved: a person created just for this upload goes too.
        if created_person and person is not None:
            try:
                store.remove_person(person.id)
            except Exception as rollback:
                safelog.event("upload_rollback_failed", error=type(rollback).__name__, at=safelog.error_at(rollback))
        safelog.event("upload_save_failed", error=type(exc).__name__, at=safelog.error_at(exc))
        flash("We couldn't save your resume because of a problem on our side. Nothing was stored; please try again.", "error")
        return show_form_again()[0], 503

    session[_LAST_UPLOAD_KEY] = resume.id
    flash("Thanks! Your resume was uploaded.", "success")
    return redirect(url_for("uploader.done"))


def _save_resume(store, person, form, filename, file_type, text, data):
    fields = extract_fields(text, headline=form["headline"], name=form["name"])
    resume = Resume(
        candidate_name=form["name"],
        email=form["email"],
        text=text,
        phone=fields.phone,
        location=fields.location,
        headline=fields.headline,
        skills=fields.skills,
        years_experience=fields.years_experience,
        person_id=person.id,
        filename=filename,
        file_type=file_type,
        source="upload",
    )
    return store.add_resume(resume, StoredFile(filename, parsing.CONTENT_TYPES[file_type], data))




@bp.route("/done", methods=["GET"])
@require_role(Role.UPLOADER)
def done():
    resume_id = session.get(_LAST_UPLOAD_KEY)
    resume = None
    if resume_id:
        try:
            resume = get_store().get_resume(resume_id)
        except NotFound:
            resume = None
    if resume is None:
        return redirect(url_for("uploader.index"))
    return render_template("uploader/done.html", resume=resume)
