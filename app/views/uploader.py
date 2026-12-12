"""Uploader view: candidates upload their resume (PDF or Word). PLACEHOLDER."""
from flask import Blueprint, render_template

from app.auth import require_role
from app.data.models import Role

bp = Blueprint("uploader", __name__, url_prefix="/upload")


@bp.route("/", methods=["GET"])
@require_role(Role.UPLOADER)
def index():
    return render_template("placeholder.html", title="Upload your resume")
