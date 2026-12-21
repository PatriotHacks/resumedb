"""Job matching (inside the recruiter view).

Recruiters paste and/or upload a job description and get the top candidates
from the library. All matching logic lives in app.services.matching; this
view only collects input and renders the MatchReport.
"""
from flask import Blueprint, current_app, render_template, request

from app import safelog
from app.auth import require_role
from app.data import get_store
from app.data.models import Role
from app.services.matching import EngineFailure, match_job, normalise_job_text
from app.validation import MAX_JOB_CHARS
from app.services.parsing import ParseLimits, UnsupportedFile, extract_text

bp = Blueprint("matching", __name__, url_prefix="/recruiter/match")

TOP_N = 5


EMPTY_JOB_MESSAGE = ("There is no readable job description in that input. Links and citation markers such as "
                     "[1] are ignored, so paste the requirements themselves, or upload a PDF, Word (.docx) or .txt file.")


@bp.app_template_filter("weight")
def format_weight(value) -> str:
    """An engine's criterion weight, short: 0.0888888 -> "0.089", 3.0 -> "3"."""
    value = float(value)
    if value and abs(value) < 0.001:
        return "<0.001" if value > 0 else ">-0.001"
    return f"{value:.3f}".rstrip("0").rstrip(".")


@bp.route("/", methods=["GET", "POST"])
@require_role(Role.RECRUITER)
def index():
    job_text = ""
    error = ""
    report = None
    status = 200

    if request.method == "POST":
        pasted = request.form.get("job_text", "")
        job_text = pasted.strip()                     # shown again whatever happens next
        upload = request.files.get("job_file")
        parts = [job_text] if job_text else []
        if upload and upload.filename:
            try:
                parts.append(extract_text(upload.filename, upload.read(),
                                          limits=ParseLimits.from_config(current_app.config)))
            except UnsupportedFile as exc:
                error, status = str(exc), 400
        if not error:
            full_text = "\n\n".join(parts)
            # Validate what will actually be matched (after links and citation markers are
            # stripped), not the raw input, so URL-only or citation-only text is a normal
            # validation error, never a server error.
            if not full_text.strip():
                error, status = "Please paste a job description or upload a PDF, Word (.docx) or .txt file.", 400
            elif len(full_text) > MAX_JOB_CHARS:
                # Checked on the live route (pasted + uploaded text together) before any processing.
                error, status = (f"The job description is too long ({len(full_text):,} characters; the limit is "
                                 f"{MAX_JOB_CHARS:,}). Paste only the role and its requirements."), 400
                full_text = full_text[:MAX_JOB_CHARS]
                job_text = full_text
            elif not normalise_job_text(full_text).strip():
                error, status = EMPTY_JOB_MESSAGE, 400
            else:
                try:
                    resumes = get_store().list_resumes()
                except Exception as exc:
                    safelog.event("library_read_failed", error=type(exc).__name__, at=safelog.error_at(exc))
                    error, status = ("The resume library couldn't be read right now, so nothing was matched. "
                                     "Your job description is kept below; please try again in a moment."), 503
                else:
                    try:
                        report = match_job(full_text, resumes, top_n=TOP_N)
                    except ValueError:
                        error, status = EMPTY_JOB_MESSAGE, 400
                    except EngineFailure as exc:
                        error, status = (f"The matching engine could not produce results ({exc.message}). "
                                         "Nothing was changed. Your job description is kept below; try again, "
                                         "or ask the person who runs this app to check the engine setting."), 503
                    except Exception as exc:          # never a bare 500 for a matching problem
                        safelog.event("matching_failed", error=type(exc).__name__, at=safelog.error_at(exc))
                        error, status = ("Matching could not be completed because of an internal problem. Nothing "
                                         "was changed. Your job description is kept below; please try again."), 503
                    # Keep exactly what was matched (pasted text + any uploaded file's
                    # text) in the textarea so the recruiter can tweak and re-run.
                    job_text = full_text

    return render_template("matching/index.html", title="Job match", job_text=job_text,
                           error=error, report=report), status
