"""Recruiter view: search the library and open resumes. PLACEHOLDER."""
from flask import Blueprint, render_template

from app.auth import require_role
from app.data.models import Role

bp = Blueprint("recruiter", __name__, url_prefix="/recruiter")


@bp.route("/", methods=["GET"])
@require_role(Role.RECRUITER)
def library():
    return render_template("placeholder.html", title="Resume library")
