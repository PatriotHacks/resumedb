"""Job matching (inside the recruiter view), saved jobs and matching history.

Recruiters paste and/or upload a job description, or pick a saved one, and get the top candidates
from the library. All matching logic lives in app.services.matching; this
view only collects input and renders the MatchReport.

A result is stored only when someone presses "Save this result". Until then the server keeps nothing: the
page carries the result as a signed token, which the save sends back. So what is saved is exactly what was
shown, scores can't be made up, and nothing is matched a second time.
"""
from itertools import groupby

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from itsdangerous import BadData, URLSafeTimedSerializer

from app import safelog
from app.auth import context, current_author, require_role
from app.data import EditedMeanwhile, FeedbackChanged, NotFound, ResultDeleted, get_store
from app.data.models import ASSESSMENTS, Role, SavedCandidate, SavedJob, SavedMatch
from app.services.matching import EngineFailure, keep_erasable, match_job, normalise_job_text, sanitise_job_text
from app.validation import MAX_COMPARE, MAX_JOB_CHARS, MAX_JOB_TITLE, clamp_query, clean_label, clean_note, filename_error, job_title_error, size_text
from app.services.document_reader import ReaderFailed, read_document
from app.services.parsing import ParseLimits, UnsupportedFile

bp = Blueprint("matching", __name__, url_prefix="/recruiter/match")

TOP_N = 5
PAGE_SIZE = 20                        # saved jobs or results per page
RECENT_JOBS = 5                       # saved jobs offered beside the form
SAVE_WITHIN = 12 * 60 * 60            # seconds a shown result can still be saved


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
    job = None
    save_token = ""
    if request.method == "GET" and request.args.get("job"):
        job = _get_or_404(get_store().get_job, request.args["job"])
        job_text = job.description

    if request.method == "POST":
        picked = request.form.get("job", "")          # outside the try: a form that is too large has its own message
        try:
            job = get_store().get_job(picked)
        except NotFound:                              # none was picked, or it was deleted meanwhile
            pass
        except Exception as exc:                      # the match itself reads the store again, and says so if it can't
            safelog.event("job_read_failed", error=type(exc).__name__, at=safelog.error_at(exc))
        pasted = request.form.get("job_text", "")
        job_text = pasted.strip()                     # shown again whatever happens next
        upload = request.files.get("job_file")
        parts = [job_text] if job_text else []
        if upload and upload.filename:
            try:
                if filename_error(upload.filename):
                    raise UnsupportedFile(filename_error(upload.filename))
                parts.append(read_document(upload.filename, upload.read(),
                                           ParseLimits.from_config(current_app.config))[0])
            except UnsupportedFile as exc:
                error, status = str(exc), 400
            except (ReaderFailed, OSError):               # OSError: no process could be started
                error, status = ("The file couldn't be read because of a problem on our side. Your job description is "
                                 "kept below; please try again in a moment."), 503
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
                    if job and clean_note(full_text) != job.description:
                        job = None                    # the text was changed: this is not that job's result
                    if report and report.candidates_considered:         # with an empty library there is no result to keep
                        save_token = _signer().dumps(_snapshot(report, full_text, job).to_dict())
                    # Keep exactly what was matched (pasted text + any uploaded file's
                    # text) in the textarea so the recruiter can tweak and re-run.
                    job_text = full_text

    recent_jobs = []
    if not report:
        try:
            recent_jobs = get_store().job_page("", 1, RECENT_JOBS)[0]
        except Exception as exc:                      # only a shortcut: without it the page still keeps the pasted text
            safelog.event("recent_jobs_failed", error=type(exc).__name__, at=safelog.error_at(exc))
    limit = current_app.config["MAX_CONTENT_LENGTH"]
    return render_template("matching/index.html", title="Job match", job_text=job_text, max_compare=MAX_COMPARE,
                           max_file_bytes=limit, max_file_size=size_text(limit),
                           recent_jobs=recent_jobs,
                           error=error, report=report, job=job, save_token=save_token), status


def _get_or_404(get, record_id: str):
    try:
        return get(record_id)
    except NotFound:
        abort(404)


def _page_args() -> tuple:
    """(search words, page number) of a list page."""
    try:
        return clamp_query(request.args.get("q", "")), int(request.args.get("page", "1"))
    except ValueError:
        return clamp_query(request.args.get("q", "")), 1


# ---- Saved jobs: shared by every recruiter and admin, like shortlists ----------------------------------------

@bp.route("/jobs", methods=["GET"])
@require_role(Role.RECRUITER)
def jobs():
    q, page = _page_args()
    rows, total, page = get_store().job_page(q, page, PAGE_SIZE)
    return render_template("matching/jobs.html", title="Saved jobs", jobs=rows, total=total, page=page,
                           pages=max(1, -(-total // PAGE_SIZE)), q=q)


def _job_form(job=None):
    """Show or save the form for a new job (`job` is None) or an existing one."""
    title, description, version = (job.title, job.description, job.updated_at) if job else ("", "", "")
    errors, status = {}, 400
    if request.method == "POST":
        title, description = clean_label(request.form.get("title", "")), clean_note(request.form.get("description", ""))
        version = request.form.get("version")             # None: a page without it, such as one opened before an update
        if job_title_error(title):
            errors["title"] = job_title_error(title)
        if len(description) > MAX_JOB_CHARS:
            errors["description"] = (f"The job description is too long ({len(description):,} characters; the limit is "
                                     f"{MAX_JOB_CHARS:,}).")
        elif not normalise_job_text(description).strip():
            errors["description"] = EMPTY_JOB_MESSAGE if description else "Paste the job description."
        if not errors:
            store = get_store()
            if job:
                try:
                    store.update_job(job.id, title, description, seen=version)
                except EditedMeanwhile:
                    # Saving again is then a choice: the page now carries the version that would be replaced.
                    errors["changed"], status = True, 409
                    version = _get_or_404(store.get_job, job.id).updated_at
                except NotFound:                      # deleted by someone else a moment ago
                    abort(404)
            else:
                job = store.add_job(SavedJob(title=title, description=description, created_by=current_author()))
            if not errors:
                flash("Job saved.", "success")
                return redirect(url_for("matching.job", job_id=job.id))
    return render_template("matching/job_form.html", title="Edit job" if job else "New job", job=job, job_title=title,
                           description=description, version=version, errors=errors, max_title=MAX_JOB_TITLE), status if errors else 200


@bp.route("/jobs/new", methods=["GET", "POST"])
@require_role(Role.RECRUITER)
def job_new():
    return _job_form()


@bp.route("/jobs/<job_id>", methods=["GET"])
@require_role(Role.RECRUITER)
def job(job_id):
    job = _get_or_404(get_store().get_job, job_id)
    return render_template("matching/job.html", title=job.title, job=job)


@bp.route("/jobs/<job_id>/edit", methods=["GET", "POST"])
@require_role(Role.RECRUITER)
def job_edit(job_id):
    return _job_form(_get_or_404(get_store().get_job, job_id))


@bp.route("/jobs/<job_id>/delete", methods=["POST"])
@require_role(Role.RECRUITER)
def job_delete(job_id):
    _get_or_404(get_store().delete_job, job_id)
    flash("Deleted the job. Results saved from it are still in the matching history.", "success")
    return redirect(url_for("matching.jobs"))


# ---- Matching history ----------------------------------------------------------------------------------------

def _signer() -> URLSafeTimedSerializer:
    # The salt ties a shown result to whoever ran the match: nobody else can save it, even with the token.
    return URLSafeTimedSerializer(current_app.secret_key, salt=f"matching-result:{context()}")


def _snapshot(report, job_text: str, job) -> SavedMatch:
    """What saving `report` would keep. Free text from an engine about the run as a whole (its summary and
    notes) is left out: it could mention candidates and couldn't be erased with them."""
    notes = []
    if report.engine_error:
        notes.append(f"{report.engine_error['engine']} could not be used ({report.engine_error['message']}). "
                     "The built-in matcher was used instead.")
    if report.job_withheld:
        notes.append("The job description may have contained personal details, so no engine or AI saw it.")
    elif report.fallback_code:
        notes.append(f"AI matching was not used because {report.fallback_reason}.")
    if report.engine_id != "builtin":
        method = "Replacement engine"
    elif report.mode == "ai":
        method = f"AI-assisted ({report.model})"
        notes.append(report.notice)
    else:
        method = "Rule-based"
        left_out = len(report.requirements.other + report.requirements.other_nice) if report.requirements else 0
        if left_out:
            notes.append(f"The scores leave out {left_out} {'requirement' if left_out == 1 else 'requirements'} of the job, which rules can't judge.")
    notes.append(report.ranking_note)

    def reasons(items):
        return [{"requirement": r.requirement, "detail": r.detail, "importance": r.importance, "partial": r.partial}
                for r in items]
    return SavedMatch(
        title=job.title if job else (report.requirements.title if report.requirements else ""),
        job_text=job_text, job_id=job.id if job else "", method=method, notes=[n for n in notes if n],
        engine_id=report.engine_id, engine_label=report.engine_label, engine_version=report.engine_version,
        criteria=[{"label": c.label, "importance": c.importance or "", "weight": c.weight}
                  for c in report.scored_requirements or report.engine_criteria],
        considered=report.candidates_considered, held_back=len(report.separate),
        candidates=[SavedCandidate(
            rank=m.rank, display_score=m.display_score, meter_value=m.meter_value, resume_id=m.resume_id,
            group=tier.title, group_note=tier.explanation, score_kind=m.score_kind, source=m.source,
            source_label=m.source_label, note=m.note, met=reasons(m.met), missing=reasons(m.missing))
            for tier in report.tiers for m in tier.matches])


@bp.route("/history", methods=["GET"])
@require_role(Role.RECRUITER)
def history():
    q, page = _page_args()
    rows, total, page = get_store().saved_match_page(q, page, PAGE_SIZE)
    return render_template("matching/history.html", title="Matching history", results=rows, total=total, page=page,
                           pages=max(1, -(-total // PAGE_SIZE)), q=q)


@bp.route("/history", methods=["POST"])
@require_role(Role.RECRUITER)
def history_save():
    try:
        match = SavedMatch.from_dict(_signer().loads(request.form.get("result", ""), max_age=SAVE_WITHIN))
    except (BadData, TypeError, KeyError):            # altered, too old, someone else's, or from another version of the app
        flash(f"That result can't be saved any more. Results can be saved for {SAVE_WITHIN // 3600} hours, by the account "
              "and role that ran the match. Nothing was stored; run the match again.", "error")
        return redirect(url_for("matching.index"))
    # Keep the text the engines were given, not what was typed: contact details are gone from it.
    match.job_text, personal = sanitise_job_text(match.job_text)
    if personal:
        match.job_text = ""
    first_line = next((line.strip() for line in match.job_text.splitlines() if line.strip()), "")
    match.title = match.title or first_line[:MAX_JOB_TITLE] or "Untitled job"
    match.saved_by = current_author()
    store = get_store()
    keep_erasable(match)
    try:
        match = store.add_saved_match(match)
    except ResultDeleted:
        flash("That result was saved and then deleted, so it can't be saved again. Run the match again for a new result.", "error")
        return redirect(url_for("matching.history"))
    flash("Result saved to the matching history.", "success")
    return redirect(url_for("matching.saved_result", match_id=match.id))


@bp.route("/history/<match_id>", methods=["GET"])
@require_role(Role.RECRUITER)
def saved_result(match_id):
    store = get_store()
    match = _get_or_404(store.get_saved_match, match_id)
    try:
        job = store.get_job(match.job_id)
    except NotFound:
        job = None
    return render_template(
        "matching/saved_result.html", title=f"Saved result: {match.title}", match=match, job=job, max_compare=MAX_COMPARE,
        job_edited=bool(job and job.updated_at > match.matched_at),
        feedback=store.get_feedback(match.id), assessments=ASSESSMENTS,
        groups=[list(g) for _, g in groupby(match.candidates, key=lambda c: c.group)],
        resumes={r.id: r for r in store.get_resumes([c.resume_id for c in match.candidates if c.resume_id])})


@bp.route("/history/<match_id>/delete", methods=["POST"])
@require_role(Role.RECRUITER)
def saved_result_delete(match_id):
    _get_or_404(get_store().delete_saved_match, match_id)
    flash("Deleted the saved result and its feedback. Resumes and jobs were not changed.", "success")
    return redirect(url_for("matching.history"))


# ---- Recruiter feedback --------------------------------------------------------------------------------------

def _set_feedback(match_id: str, rank: int, assessment: str, done: str):
    store = get_store()
    match = _get_or_404(store.get_saved_match, match_id)
    if not any(c.rank == rank for c in match.candidates):
        abort(404)
    try:
        store.set_feedback(match_id, rank, assessment, request.form.get("revision", type=int), current_author())
    except NotFound:
        flash("That candidate's resume was deleted, and feedback on it with it. Nothing was saved.", "error")
    except FeedbackChanged:
        flash(f"Someone changed or removed the feedback on candidate #{rank} after you opened the page, so yours was not saved. "
              "The current state is shown below.", "error")
    else:
        flash(done, "success")
        return redirect(url_for("matching.saved_result", match_id=match_id, _anchor=f"candidate-{rank}"))
    return redirect(url_for("matching.saved_result", match_id=match_id))


@bp.route("/history/<match_id>/feedback/<int:rank>", methods=["POST"])
@require_role(Role.RECRUITER)
def feedback_save(match_id, rank):
    assessment = request.form.get("assessment", "")
    if assessment not in ASSESSMENTS:
        _get_or_404(get_store().get_saved_match, match_id)
        flash("Choose one of the assessments. Nothing was saved.", "error")
        return redirect(url_for("matching.saved_result", match_id=match_id))
    return _set_feedback(match_id, rank, assessment, f"Feedback on candidate #{rank} saved: {ASSESSMENTS[assessment]}.")


@bp.route("/history/<match_id>/feedback/<int:rank>/delete", methods=["POST"])
@require_role(Role.RECRUITER)
def feedback_delete(match_id, rank):
    return _set_feedback(match_id, rank, "", f"Removed the feedback on candidate #{rank}.")
