"""Cross-site request forgery protection for every state-changing request.

A random token is kept in the (signed) session cookie and must come back in a hidden
`csrf_token` form field (or the `X-CSRF-Token` header) on every POST/PUT/PATCH/DELETE.
Another site can make a browser send the cookie, but cannot read the token.

A token belongs to one authorization context: the preview role, or the verified subject and role in
integrated mode. When that changes the old token stops working and a new one is issued, so a form opened
as one role (or person) can't be submitted as another.

This is NOT authentication: who the user is still comes from the preview switcher or Salam's
identity function (auth.py). It works with either.

On by default. `app.config["CSRF_ENABLED"] = False` turns it off; if unset it is off only when
TESTING is true, and production refuses to start in that case (app/__init__.py).
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

from flask import Flask, current_app, render_template, request, session, url_for
from markupsafe import Markup

from . import auth

FIELD = "csrf_token"
HEADER = "X-CSRF-Token"
_SESSION_KEY = "_csrf"
_CONTEXT_KEY = "_csrf_ctx"
_SAFE_METHODS = ("GET", "HEAD", "OPTIONS", "TRACE")


def enabled(app=None) -> bool:
    app = app or current_app
    value = app.config.get("CSRF_ENABLED")
    return not app.config.get("TESTING") if value is None else bool(value)


def _context() -> str:
    """A keyed digest of who the caller is and their role. The session cookie is readable by its owner's
    browser, so the subject itself is not stored in it."""
    role = auth.current_role()
    subject = (auth.current_identity() or {}).get("subject", "")
    raw = repr(("integrated" if auth.integrated() else "preview", str(subject), role.value if role else ""))
    return hmac.new(str(current_app.secret_key).encode(), raw.encode(), hashlib.sha256).hexdigest()[:32]


def rotate() -> None:
    """Forget the current token; the next form gets a new one."""
    session.pop(_SESSION_KEY, None)
    session.pop(_CONTEXT_KEY, None)


def _current() -> str:
    """The session's token if it was issued for the present context, else ""."""
    if not hmac.compare_digest(str(session.get(_CONTEXT_KEY, "")), _context()):
        return ""
    return session.get(_SESSION_KEY, "")


def token() -> str:
    if not _current():
        session[_SESSION_KEY] = secrets.token_urlsafe(32)
        session[_CONTEXT_KEY] = _context()
    return session[_SESSION_KEY]


def field() -> Markup:
    return Markup('<input type="hidden" name="{}" value="{}">').format(FIELD, token())


def init_app(app: Flask) -> None:
    app.context_processor(lambda: {"csrf_field": field})

    @app.before_request
    def check_csrf():
        if request.method in _SAFE_METHODS or not enabled():
            return None
        expected = _current()
        sent = request.headers.get(HEADER) or request.form.get(FIELD, "")
        if expected and hmac.compare_digest(expected.encode(), sent.encode()):
            return None
        return render_template(
            "error.html", heading="That form has expired",
            message="For your security the request wasn't accepted and nothing was changed. Go back, reload the "
                    "page and try again. Make sure your browser allows cookies for this site.",
            back_url=url_for("home"), back_label="Go to my home page"), 400
