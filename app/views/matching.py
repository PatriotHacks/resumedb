"""Job matching (inside the recruiter view).

Recruiters paste and/or upload a job description and get the top candidates
from the library. All matching logic lives in app.services.matching; this
view only collects input and renders the MatchReport.
"""
from flask import Blueprint, current_app, render_template, request

from app.auth import require_role
from app.data import get_store
from app.data.models import Role
from app.services.matching import match_job
from app.services.parsing import ParseLimits, UnsupportedFile, extract_text

bp = Blueprint("matching", __name__, url_prefix="/recruiter/match")

TOP_N = 5


@bp.route("/", methods=["GET", "POST"])
@require_role(Role.RECRUITER)
def index():
    job_text = ""
    error = ""
    report = None

    if request.method == "POST":
        job_text = request.form.get("job_text", "").strip()
        upload = request.files.get("job_file")
        parts = [job_text] if job_text else []
        if upload and upload.filename:
            try:
                parts.append(extract_text(upload.filename, upload.read(),
                                          limits=ParseLimits.from_config(current_app.config)))
            except UnsupportedFile as exc:
                error = str(exc)
        if not error:
            full_text = "\n\n".join(parts)
            if not full_text.strip():
                error = "Please paste a job description or upload a PDF, Word (.docx) or .txt file."
            else:
                report = match_job(full_text, get_store().list_resumes(), top_n=TOP_N)
                # Keep exactly what was matched (pasted text + any uploaded file's
                # text) in the textarea so the recruiter can tweak and re-run.
                job_text = full_text

    status = 400 if error else 200
    return render_template("matching/index.html", title="Job match", job_text=job_text,
                           error=error, report=report), status
