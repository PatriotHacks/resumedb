"""Run the app locally:  .venv/bin/python run.py  -> http://127.0.0.1:5000

Debug mode (auto-reload and the interactive debugger) is for development only and
is off whenever RESUMEDB_ENV=production.
"""

from app import create_app

app = create_app()

if __name__ == "__main__":
    app.run(debug=app.config["RESUMEDB_ENV"] != "production")
