"""The analytics page of the job match section. Read-only and apart from matching, which must not depend on it."""
from datetime import datetime, timezone

from flask import Blueprint, render_template, request

from app.auth import require_role
from app.data import get_store
from app.data.models import ASSESSMENTS, Role
from app.services.analytics import summarise
from app.views.matching import PAGE_SIZE, TOP_N

bp = Blueprint("analytics", __name__, url_prefix="/recruiter/match/analytics")


@bp.route("", methods=["GET"])
@require_role(Role.RECRUITER)
def index():
    # shortcut: reads all saved results on every view, count in the database once there are thousands
    stats = summarise(*get_store().history_snapshot(), now=datetime.now(timezone.utc))
    pages = max(1, -(-len(stats["by_job"]) // PAGE_SIZE))
    page = min(max(1, request.args.get("page", 1, type=int)), pages)
    return render_template("matching/analytics.html", title="Matching analytics", s=stats, assessments=ASSESSMENTS, top_n=TOP_N,
                           rows=stats["by_job"][(page - 1) * PAGE_SIZE:page * PAGE_SIZE], page=page, pages=pages)
