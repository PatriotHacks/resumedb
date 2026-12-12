"""Admin tab (inside the recruiter view): manage people and roles. PLACEHOLDER."""
from flask import Blueprint, render_template

from app.auth import require_role

bp = Blueprint("admin", __name__, url_prefix="/recruiter/admin")


@bp.route("/", methods=["GET"])
@require_role()  # admin only
def index():
    return render_template("placeholder.html", title="People & roles")
