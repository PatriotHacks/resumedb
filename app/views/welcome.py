"""Welcome page: the default landing page for recruiters and admins."""
from __future__ import annotations

from flask import Blueprint, render_template

from app.auth import require_role
from app.data.models import Role

bp = Blueprint("welcome", __name__, url_prefix="/welcome")


@bp.route("/")
@require_role(Role.RECRUITER)
def index():
    return render_template("welcome/index.html", title="Welcome")
