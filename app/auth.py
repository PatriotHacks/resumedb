"""PREVIEW-ONLY role switching. THIS IS NOT AUTHENTICATION.

Anyone can pick any role from the header dropdown. It exists so the client
can preview the uploader, recruiter and admin views before real auth exists.

To replace with real auth (e.g. Supabase Auth):
  - make `current_role()` read the signed-in user's role from the session /
    JWT (look the user up with `get_store().find_person_by_email(...)`),
  - delete the `/preview-role` route and the switcher in templates/base.html.
`require_role` and every view that uses it can stay as-is.
"""
from __future__ import annotations

from functools import wraps

from flask import abort, redirect, render_template, request, session, url_for

from .data.models import Role

_SESSION_KEY = "preview_role"
DEFAULT_ROLE = Role.RECRUITER


def current_role() -> Role:
    try:
        return Role(session.get(_SESSION_KEY, DEFAULT_ROLE.value))
    except ValueError:
        return DEFAULT_ROLE


def require_role(*roles: Role):
    """Allow the view only for the given roles (admin is always allowed)."""
    allowed = set(roles) | {Role.ADMIN}

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if current_role() not in allowed:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def init_app(app) -> None:
    @app.route("/preview-role", methods=["POST"])
    def set_preview_role():
        try:
            session[_SESSION_KEY] = Role(request.form.get("role", "")).value
        except ValueError:
            abort(400)
        return redirect(url_for("home"))

    @app.context_processor
    def inject_role():
        return {"preview_role": current_role().value, "all_roles": [r.value for r in Role]}

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template("403.html"), 403
