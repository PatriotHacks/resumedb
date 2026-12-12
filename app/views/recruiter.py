"""Recruiter view: search the library and open resumes. PLACEHOLDER."""
from flask import Blueprint, abort, render_template

from app.auth import require_role
from app.data import NotFound, get_store
from app.data.models import Role

bp = Blueprint("recruiter", __name__, url_prefix="/recruiter")


@bp.route("/", methods=["GET"])
@require_role(Role.RECRUITER)
def library():
    return render_template("placeholder.html", title="Resume library")


@bp.route("/resumes/<resume_id>", methods=["GET"])
@require_role(Role.RECRUITER)
def resume_detail(resume_id):
    try:
        resume = get_store().get_resume(resume_id)
    except NotFound:
        abort(404)
    return render_template("placeholder.html", title=resume.candidate_name)


@bp.route("/resumes/<resume_id>/file", methods=["GET"])
@require_role(Role.RECRUITER)
def resume_file(resume_id):
    abort(404)
