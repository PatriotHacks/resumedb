"""Roles for the app: a PREVIEW switcher now, Salam's identity later. THIS IS NOT AUTHENTICATION.

Preview mode (the default): anyone can pick any role from the header dropdown. It
exists so the client can preview the uploader, recruiter and admin views.

Integrated mode: set `app.config["RESUMEDB_IDENTITY"]` to a function
`identity(request) -> {"subject": "<stable user id>", "role": "uploader|recruiter|admin"} | None`
that reads the identity Salam's gateway has already verified (a signed header or
session). Then:
  - the role comes ONLY from that function; the preview switcher and the
    /preview-role route are gone (404);
  - `subject` must be a non-empty string that stays the same for that user;
  - a request with no identity, or one without such a subject, gets 401, an unknown role gets 403, and
    `require_role` works exactly as before;
  - client-supplied form fields never influence the role.
The app does not log anyone in; Salam's infrastructure does. `require_role` and every
view that uses it stay as they are.
"""
from __future__ import annotations

import hashlib
import hmac
from functools import wraps

from flask import abort, current_app, g, redirect, render_template, request, session, url_for

from . import safelog
from .data.models import Role

_SESSION_KEY = "preview_role"
_CONTEXT_KEY = "_ctx"
DEFAULT_ROLE = Role.RECRUITER


def integrated() -> bool:
    """True when Salam's identity function is configured (preview mode is off)."""
    return callable(current_app.config.get("RESUMEDB_IDENTITY"))


def current_identity():
    """The verified identity dict in integrated mode (cached per request), else None."""
    if not integrated():
        return None
    if not hasattr(g, "_identity"):
        try:
            g._identity = current_app.config["RESUMEDB_IDENTITY"](request)
        except Exception as exc:               # a broken identity function must fail closed
            safelog.event("identity_lookup_failed", error=type(exc).__name__, at=safelog.error_at(exc))
            g._identity = None
        if g._identity is not None:                # accept nothing from it unless it names a user
            subject = g._identity.get("subject") if isinstance(g._identity, dict) else None
            if not isinstance(subject, str) or not subject.strip():
                safelog.event("identity_malformed", error=type(g._identity).__name__, subject_type=type(subject).__name__)
                g._identity = None
    return g._identity


def current_author() -> str:
    """The verified user id, or "" in preview mode: nobody is signed in there, so no author is recorded."""
    return (current_identity() or {}).get("subject", "")


def current_role():
    """The caller's Role, or None if integrated mode found no valid identity/role."""
    if integrated():
        identity = current_identity() or {}
        try:
            return Role(str(identity.get("role", "")))
        except ValueError:
            return None
    try:
        return Role(session.get(_SESSION_KEY, DEFAULT_ROLE.value))
    except ValueError:
        return DEFAULT_ROLE


def context() -> str:
    """A keyed digest of who the caller is and their role. The session cookie is readable by its owner's
    browser, so the subject itself is not stored in it."""
    role = current_role()
    raw = repr(("integrated" if integrated() else "preview", current_author(), role.value if role else ""))
    return hmac.new(str(current_app.secret_key).encode(), raw.encode(), hashlib.sha256).hexdigest()[:32]


def bind_session() -> None:
    """Empty the session unless it was filled by the present user in their present role, so nothing kept in
    it (messages, the last upload, form tokens) reaches the next user of this browser."""
    present = context()
    if hmac.compare_digest(str(session.get(_CONTEXT_KEY, "")), present):
        return
    preview_role = session.get(_SESSION_KEY)
    session.clear()
    if preview_role and not integrated():
        session[_SESSION_KEY] = preview_role
    session[_CONTEXT_KEY] = present


def require_role(*roles: Role):
    """Allow the view only for the given roles (admin is always allowed)."""
    allowed = set(roles) | {Role.ADMIN}

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            role = current_role()
            if role is None:
                abort(401 if current_identity() is None else 403)
            if role not in allowed:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def init_app(app) -> None:
    @app.before_request
    def check_session_owner():
        # These may arrive without an identity, which must not end the session of the page that uses them.
        # They don't read it either, except on an error page, which makes this check itself.
        if request.endpoint not in ("static", "favicon"):
            bind_session()

    @app.route("/preview-role", methods=["POST"])
    def set_preview_role():
        if integrated():
            abort(404)                         # no role switching once real identity is in charge
        try:
            role = Role(request.form.get("role", ""))
        except ValueError:
            abort(400)
        session[_SESSION_KEY] = role.value
        bind_session()                         # forms opened under the old role stop working
        return redirect(url_for("home"))

    @app.context_processor
    def inject_role():
        role = current_role()
        return {"preview_role": role.value if role else "none", "all_roles": [r.value for r in Role],
                "preview_mode": not integrated()}

    @app.errorhandler(401)
    def unauthenticated(_e):
        return render_template("error.html", heading="Sign-in required",
                               message="This page needs a signed-in Salam Consulting account. "
                                       "Sign in through Salam Consulting and try again.",
                               back_url="/", back_label="Try again"), 401

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template("403.html"), 403
