"""Resume DB — Flask application factory."""
from __future__ import annotations

import mimetypes
import os

from flask import Flask, redirect, render_template, request, send_from_directory, url_for

from . import auth
from .data import build_store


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


def create_app(test_config: dict = None) -> Flask:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _load_dotenv(os.path.join(root, ".env"))

    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-not-secret"),
        RESUMEDB_BACKEND=os.environ.get("RESUMEDB_BACKEND", "mock"),
        RESUMEDB_DATA_DIR=os.environ.get("RESUMEDB_DATA_DIR", os.path.join(root, "instance")),
        RESUMEDB_SEED=True,
        MAX_CONTENT_LENGTH=10 * 1024 * 1024,  # 10 MB upload limit
    )
    if test_config:
        app.config.update(test_config)

    app.extensions["resumedb_store"] = build_store(app.config)
    if app.config["RESUMEDB_BACKEND"] == "mock" and app.config.get("RESUMEDB_SEED"):
        # Older local data: give the built-in FAKE sample candidates a PDF.
        from .seed import backfill_sample_files
        backfill_sample_files(app.extensions["resumedb_store"])

    auth.init_app(app)

    from .views.uploader import bp as uploader_bp
    from .views.recruiter import bp as recruiter_bp
    from .views.admin import bp as admin_bp
    from .views.matching import bp as matching_bp
    app.register_blueprint(uploader_bp)
    app.register_blueprint(recruiter_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(matching_bp)
    from .views.welcome import bp as welcome_bp
    app.register_blueprint(welcome_bp)

    @app.route("/")
    def home():
        if auth.current_role().value == "uploader":
            return redirect(url_for("uploader.home"))
        return redirect(url_for("welcome.index"))

    @app.route("/favicon.ico")
    def favicon():
        # Browsers request /favicon.ico on their own; serve the SVG brand mark.
        return send_from_directory(app.static_folder, "favicon.svg", mimetype="image/svg+xml",
                                   max_age=86400)

    def _error_page(status, heading, message):
        # Every error offers a way back: the page they came from if it is on this site, else home.
        back = request.referrer if request.referrer and request.host in request.referrer else None
        return render_template("error.html", heading=heading, message=message, back_url=back or url_for("home"),
                               back_label="Go back" if back else "Go to my home page"), status

    @app.errorhandler(413)
    def too_large(_e):
        limit = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
        return _error_page(413, "That file is too large",
                           f"Files can be at most {limit} MB. Please choose a smaller file, or save it as a "
                           "smaller PDF, and try again.")

    @app.errorhandler(404)
    def not_found(_e):
        return _error_page(404, "Page not found", "That page or record doesn't exist (it may have been deleted).")

    @app.errorhandler(500)
    def server_error(_e):
        return _error_page(500, "Something went wrong",
                           "The request couldn't be completed and nothing was changed. Please try again; "
                           "if it keeps happening, tell the person who runs this app.")

    @app.after_request
    def keep_candidate_data_private(resp):
        """Pages and files here contain candidate data (or session state), so shared
        caches and browsers must not keep them. Static assets are exempt."""
        if request.endpoint != "static" and "Cache-Control" not in resp.headers:
            resp.headers["Cache-Control"] = "private, no-store"
        return resp

    return app
