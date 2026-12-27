"""Resume DB — Flask application factory."""
from __future__ import annotations

import mimetypes
import os
import re

from flask import Flask, abort, redirect, render_template, request, send_from_directory, url_for
from werkzeug.exceptions import SecurityError

from . import auth
from . import csrf
from .data import build_store
from .data.models import Role
from .validation import size_text


def _load_dotenv(path: str) -> None:
    """Minimal .env loader (KEY=VALUE lines) so we don't need python-dotenv.
    Real environment variables win; one that is set but empty counts as unset."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export "):]
            key, value = line.split("=", 1)
            key = key.strip()
            if not os.environ.get(key):
                os.environ[key] = value.strip().strip('"').strip("'")


# Browsers refuse ES module scripts served with the wrong type (PDF.js is a .mjs bundle).
mimetypes.add_type("text/javascript", ".mjs")


_ENVIRONMENTS = {"": "development", "development": "development", "dev": "development", "local": "development",
                 "test": "development", "testing": "development", "production": "production", "prod": "production"}


def _environment(value=None) -> str:
    """"development" or "production" (`prod` counts). Any other value stops the app from starting: a typo
    must not quietly run a production server with development settings."""
    raw = os.environ.get("RESUMEDB_ENV", "") if value is None else value
    env = _ENVIRONMENTS.get(str(raw).strip().lower())
    if env is None:
        raise RuntimeError("RESUMEDB_ENV must be 'development' or 'production' (or 'prod'). "
                           "Refusing to guess what any other value means.")
    return env


def _cookie_settings() -> dict:
    """Session cookie flags. HttpOnly and SameSite=Lax always by default; Secure in production.
    Local development over plain http keeps working (Secure is off unless asked for)."""
    env = _environment()
    secure = os.environ.get("RESUMEDB_COOKIE_SECURE", "").strip().lower()
    samesite = os.environ.get("RESUMEDB_COOKIE_SAMESITE", "Lax").strip().capitalize()
    if samesite not in ("Lax", "Strict", "None"):
        samesite = "Lax"
    return {
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": samesite,
        # Browsers require Secure with SameSite=None.
        "SESSION_COOKIE_SECURE": samesite == "None" or (secure in ("1", "true", "yes", "on") if secure
                                                        else env == "production"),
    }


# Scripts only from our own static files (no inline scripts), no plugins, and no other site may show a page in a frame.
# Resume documents are drawn by PDF.js / docx-preview, so nothing from inside a file can execute.
PAGE_CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "worker-src 'self'",
    "style-src 'self' 'unsafe-inline'",   # style attributes, and docx-preview injects <style> for document formatting
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    "connect-src 'self'",
    "frame-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
])


def _frame_ancestors() -> str:
    """Which sites may show the app in a frame: RESUMEDB_FRAME_ANCESTORS, such as "https://portal.example", else none."""
    sites = os.environ.get("RESUMEDB_FRAME_ANCESTORS", "").split()
    if not all(re.fullmatch(r"https?://[\w.*-]+(?::\d+)?", site) for site in sites):
        raise RuntimeError("RESUMEDB_FRAME_ANCESTORS must be site addresses separated by blanks, like https://portal.example")
    return " ".join(sites) or "'none'"


_DEFAULT_KEYS = ("", "dev-only-not-secret", "change-me")
MIN_KEY_LENGTH = 32


def _trusted_hosts(app: Flask):
    """Host names the site answers to: RESUMEDB_TRUSTED_HOSTS (comma separated), else only this computer's own names in
    preview mode, where anyone who reaches the site can act as an admin. With real identity and no setting: any, except in
    production, which needs the setting."""
    names = [name.strip() for name in os.environ.get("RESUMEDB_TRUSTED_HOSTS", "").split(",") if name.strip()]
    return names or (None if callable(app.config.get("RESUMEDB_IDENTITY")) else ["localhost", "127.0.0.1"])


def _check_production(app: Flask) -> None:
    """With RESUMEDB_ENV=production, refuse to start on development defaults rather than
    run insecurely. Unset is development. If the environment variable and the app config disagree,
    production wins."""
    envs = {_environment(), _environment(app.config.get("RESUMEDB_ENV") or "")}
    env = "production" if "production" in envs else "development"
    app.config["RESUMEDB_ENV"] = env
    key = app.config["SECRET_KEY"] or ""
    if key in _DEFAULT_KEYS and callable(app.config.get("RESUMEDB_IDENTITY")):
        raise RuntimeError("SECRET_KEY is the development default, which anyone can use to forge a session. Set a long "
                           "random SECRET_KEY before using real identities.")
    if env != "production":
        return
    problems = []
    if key in _DEFAULT_KEYS or len(key) < MIN_KEY_LENGTH:
        problems.append(f"SECRET_KEY is the development default or shorter than {MIN_KEY_LENGTH} characters; set a long "
                        "random SECRET_KEY")
    if app.config["RESUMEDB_BACKEND"] == "mock":
        problems.append("RESUMEDB_BACKEND=mock is a local JSON file for development; use the real backend")
    if app.config.get("RESUMEDB_SEED"):
        problems.append("sample data would be seeded; set RESUMEDB_SEED to false")
    if not callable(app.config.get("RESUMEDB_IDENTITY")):
        problems.append("no RESUMEDB_IDENTITY function: the preview role switcher lets anyone act as an admin")
    if not csrf.enabled(app):
        problems.append("CSRF protection is off (CSRF_ENABLED is false, or TESTING is set)")
    if not app.config.get("SESSION_COOKIE_SECURE"):
        problems.append("session cookies would be sent over plain http; unset RESUMEDB_COOKIE_SECURE")
    if not (app.config["TRUSTED_HOSTS"] or os.environ.get("RESUMEDB_TRUSTED_HOSTS", "").replace(",", " ").strip()):
        problems.append("the site would answer to any host name; set RESUMEDB_TRUSTED_HOSTS to its public name")
    if problems:
        raise RuntimeError("Refusing to start in production: " + "; ".join(problems) + ".")


def create_app(test_config: dict = None) -> Flask:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _load_dotenv(os.path.join(root, ".env"))

    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-not-secret"),
        RESUMEDB_BACKEND=os.environ.get("RESUMEDB_BACKEND", "mock"),
        RESUMEDB_DATA_DIR=os.environ.get("RESUMEDB_DATA_DIR", os.path.join(root, "instance")),
        RESUMEDB_SEED=os.environ.get("RESUMEDB_SEED", "true").strip().lower() not in ("0", "false", "no", "off"),
        MAX_CONTENT_LENGTH=10 * 1024 * 1024,  # 10 MB upload limit
        # Text fields of one form. MAX_JOB_CHARS characters can need this much once encoded; Flask's 500 kB is too little.
        MAX_FORM_MEMORY_SIZE=2 * 1024 * 1024,
        BATCH_MAX_BYTES=50 * 1024 * 1024,     # one bulk upload; each file in it is still held to the limit above
        BATCH_MAX_SECONDS=60,                 # for all files of a batch; the one being read then is stopped
        **_cookie_settings(),
    )
    if test_config:
        app.config.update(test_config)
    _check_production(app)
    if app.config["TRUSTED_HOSTS"] is None:
        app.config["TRUSTED_HOSTS"] = _trusted_hosts(app)

    app.extensions["resumedb_store"] = build_store(app.config)
    if app.config["RESUMEDB_BACKEND"] == "mock" and app.config.get("RESUMEDB_SEED"):
        # Older local data: give the built-in FAKE sample candidates a PDF.
        from .seed import backfill_sample_files
        backfill_sample_files(app.extensions["resumedb_store"])

    @app.before_request
    def refuse_unknown_host():
        if isinstance(request.routing_exception, SecurityError):       # nothing below can build a link without a host
            return ("This site doesn't answer to that address. The person who runs it can allow the address with "
                    "RESUMEDB_TRUSTED_HOSTS.\n", 400, {"Content-Type": "text/plain; charset=utf-8"})

    @app.before_request
    def allow_batch_size():
        # Before the CSRF check, which reads the body. Only for roles that may use the page.
        if request.endpoint == "uploader.bulk" and auth.current_role() in (Role.UPLOADER, Role.ADMIN):
            request.max_content_length = app.config["BATCH_MAX_BYTES"]

    auth.init_app(app)                        # first: it empties another user's session before anything reads it
    csrf.init_app(app)

    from .views.uploader import bp as uploader_bp
    from .views.recruiter import bp as recruiter_bp
    from .views.admin import bp as admin_bp
    from .views.matching import bp as matching_bp
    from .views.analytics import bp as analytics_bp
    app.register_blueprint(uploader_bp)
    app.register_blueprint(recruiter_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(matching_bp)
    app.register_blueprint(analytics_bp)
    from .views.welcome import bp as welcome_bp
    app.register_blueprint(welcome_bp)

    @app.route("/")
    def home():
        role = auth.current_role()
        if role is None:
            abort(401 if auth.current_identity() is None else 403)
        if role.value == "uploader":
            return redirect(url_for("uploader.home"))
        return redirect(url_for("welcome.index"))

    @app.route("/favicon.ico")
    def favicon():
        # Browsers request /favicon.ico on their own; serve the SVG brand mark.
        return send_from_directory(app.static_folder, "favicon.svg", mimetype="image/svg+xml",
                                   max_age=86400)

    def _error_page(status, heading, message):
        if request.endpoint in auth.STATIC_ENDPOINTS:      # any template would read the session
            return f"{heading}\n", status, {"Content-Type": "text/plain; charset=utf-8"}
        # Every error offers a way back: the page they came from if it is on this site, else home.
        here = f"http://{request.host}/", f"https://{request.host}/"           # a proxy may hide which of the two it is
        back = request.referrer if (request.referrer or "").startswith(here) else None
        return render_template("error.html", heading=heading, message=message, back_url=back or url_for("home"),
                               back_label="Go back" if back else "Go to my home page"), status

    @app.errorhandler(413)
    def too_large(_e):
        limit = size_text(request.max_content_length)
        if request.endpoint == "uploader.bulk":
            return _error_page(413, "That batch is too large",
                               f"The files in one batch must be under {limit} together. Nothing was stored. "
                               "Please upload them in smaller batches.")
        if (request.content_length or 0) <= request.max_content_length:       # so it is the text (MAX_FORM_MEMORY_SIZE)
            return _error_page(413, "That text is too long",
                               "Nothing was changed. Go back in your browser to get your text, and send a shorter one.")
        return _error_page(413, "That file is too large",
                           f"Files can be at most {limit}. Please choose a smaller file, or save it as a "
                           "smaller PDF, and try again.")

    @app.errorhandler(404)
    def not_found(_e):
        return _error_page(404, "Page not found", "That page or record doesn't exist (it may have been deleted).")

    @app.errorhandler(405)
    def wrong_method(_e):
        # Such as the address of a refused form, opened again from the address bar.
        return _error_page(405, "This page can't be opened directly", "Its address only receives forms. Nothing was changed.")

    @app.errorhandler(500)
    def server_error(_e):
        return _error_page(500, "Something went wrong",
                           "The request couldn't be completed and nothing was changed. Please try again; "
                           "if it keeps happening, tell the person who runs this app.")

    @app.after_request
    def keep_candidate_data_private(resp):
        """Pages and files here contain candidate data (or session state), so shared
        caches and browsers must not keep them. Static assets are exempt, but not their errors."""
        if resp.status_code >= 400 or (request.endpoint != "static" and "Cache-Control" not in resp.headers):
            resp.headers["Cache-Control"] = "private, no-store"
        elif request.path.startswith("/static/vendor/"):
            # Third-party libraries live in folders named after their version, so a
            # changed file always has a new URL and these can be cached for a year.
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp

    framed_by = _frame_ancestors()

    @app.after_request
    def protect_in_the_browser(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")      # page addresses hold searches and record ids
        if request.endpoint != "static":
            resp.headers.setdefault("Content-Security-Policy", f"{PAGE_CSP}; frame-ancestors {framed_by}")
            if framed_by == "'none'":                                       # it can't name another site
                resp.headers.setdefault("X-Frame-Options", "DENY")
        return resp

    return app
