"""Job matching (inside the recruiter view). PLACEHOLDER."""
from flask import Blueprint, render_template

from app.auth import require_role
from app.data.models import Role

bp = Blueprint("matching", __name__, url_prefix="/recruiter/match")


@bp.route("/", methods=["GET"])
@require_role(Role.RECRUITER)
def index():
    return render_template("placeholder.html", title="Job match")
