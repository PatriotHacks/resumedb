# Salam Consulting Resume DB

Resume DB is a Flask app for maintaining a searchable resume library and
screening candidates against job requirements. Recruiters can paste or upload
a job description and see a ranked list with percentage scores and supporting
evidence. The built-in matcher returns up to five results.

The app runs as a local prototype with synthetic data. Use synthetic resumes
only. See [production readiness](#production-readiness) before planning a deployment.

## Run it

Use Python 3.11 or 3.12. From the repository root on macOS or Linux:

```bash
python3 --version
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r locks/requirements-dev.txt
flask --app run run --debug --port 5050
```

Open [http://127.0.0.1:5050](http://127.0.0.1:5050). On first start with the
default settings, the app creates `instance/mockdb.json` and seeds ten
synthetic resumes plus demo recruiter and admin entries.

Use **Viewing as** to switch roles in the local preview.

| Role | Starting page | Access |
|---|---|---|
| Uploader | `/upload/home` | Submit individual or bulk resumes and review what the app extracted. |
| Recruiter | `/welcome/` | Search the library, manage shortlists, run matches, and review saved results and analytics. |
| Admin | `/welcome/` | Recruiter access plus uploads and management of people and roles. |

## Core features

- **Uploads and versions.** Upload PDF or DOCX resumes singly or in batches.
  The app detects identical files, tracks new versions, and flags potential
  duplicates for review. Open the original document or its extracted text
  from the profile. See the [supported inputs and limits](docs/security-and-reliability.md#input-limits).
- **Library.** Search by name or resume content and filter by title, location,
  skills, experience, and tags. Recruiters can add tags and notes to a resume,
  maintain shared shortlists, and compare up to four resumes side by side.
- **Job matching.** Paste a description, upload a PDF, DOCX, or text file,
  or reuse a saved job. The results show the requirements assessed, each
  candidate’s evidence, and which method produced the score.
- **History and feedback.** Save a match to keep a snapshot of its results.
  Recruiters can record structured feedback on candidates in that snapshot.
  Analytics summarizes saved activity and feedback. These counts describe
  what recruiters chose to save and review.
- **People and roles.** Admins can add or remove people and change their
  roles. The store prevents removal or demotion of the last admin.

See the [storage and scale notes](docs/security-and-reliability.md#storage-and-scale)
for sharing, revision checks, and deletion behavior.

## Architecture

| Path | Responsibility |
|---|---|
| `run.py`, `app/__init__.py` | Local entry point, app factory, configuration, and request handling. |
| `app/views/`, `app/templates/`, `app/static/` | Flask routes, server-rendered pages, styles, and local document viewers. |
| `app/data/` | Shared store interface, data models, local JSON and file storage, and a Supabase stub. |
| `app/services/` | Document parsing, extracted fields, duplicate detection, and analytics. |
| `app/services/matching/` | Requirement extraction, redaction, scoring, optional Anthropic calls, and result history. |
| `app/matching_engine/`, `matchers/` | Engine contract, validation, execution, and custom engine modules. |
| `supabase/schema.sql` | Proposed PostgreSQL schema. |
| `tests/`, `scripts/`, `locks/` | Automated checks and pinned dependencies. |

Uploads pass through a bounded document reader process before the store saves
the original file and extracted data. Job matching prepares redacted job and
resume text, calls the configured engine, and validates its response. The
built-in rules calculate a weighted share of requirements met, with partial
credit where applicable. The matching guide documents [built-in scoring](docs/matcher-integration.md#built-in-scoring-and-optional-ai).

## Configuration

Defaults are sufficient for local development. Copy [.env.example](.env.example)
to `.env` to override them, then restart the app. Keep secrets in the ignored
`.env` file locally and in the server’s secret store when deployed.

| Setting | Local default or behavior |
|---|---|
| `RESUMEDB_BACKEND` | `mock`, a local JSON file plus original uploads. |
| `RESUMEDB_DATA_DIR` | `./instance`. Use a separate directory for disposable experiments. |
| `RESUMEDB_SEED` | Seeds synthetic data into an empty mock store. Set `false` to start empty. |
| `RESUMEDB_ENV` | `development`. Production mode enforces stricter startup requirements. |
| `SECRET_KEY` | Local development value. Use a long random key for any shared environment. |
| `RESUMEDB_MATCH_ENGINE` | `builtin`. See the integration guide for engine and fallback settings. |
| `RESUMEDB_AI_ENABLED` | Off. See [Anthropic configuration](docs/matcher-integration.md#anthropic-configuration) for opt-in setup. |

For trusted hosts, cookies, framing, and verified identity configuration,
see [identity, roles and requests](docs/security-and-reliability.md#identity-roles-and-requests).

## Running the checks

With the development dependencies installed and the virtual environment
active, run the suite and the two engine contract checks:

```bash
python -m compileall -q app run.py
python -m pytest -q tests
python -m app.matching_engine.check builtin
python -m app.matching_engine.check template
```

For the browser smoke test, install Chromium once:

```bash
playwright install chromium
python scripts/browser_smoke.py
```

Set `PW_CHANNEL=chrome` to use an installed Chrome. The smoke test uses a
temporary data directory.

For dependency and vendored library checks:

```bash
python -m pip install --require-hashes -r locks/requirements-audit.txt
pip-audit --require-hashes --disable-pip -r locks/requirements.txt
python scripts/check_vendor_advisories.py
```

[CI](.github/workflows/ci.yml) runs the suite and engine checks on Python 3.11
and 3.12, and runs the browser smoke test and dependency audits on 3.12.

## Custom matcher integration

Implement the `MatchEngine` interface using the
[template](app/matching_engine/template_engine.py). The [integration guide](docs/matcher-integration.md)
contains a complete example, the input and output types, and the validation
and fallback behavior.

Configure the engine and check its contract before selecting it in the app:

```bash
python -m app.matching_engine.check matchers.my_engine:MyEngine
RESUMEDB_MATCH_ENGINE=matchers.my_engine:MyEngine flask --app run run --port 5050
```

Job match uses the engine selected at startup. The app prepares inputs,
validates output, and labels the results with the scoring method.

## Production readiness

- **Identity and access.** The preview role switcher grants any visitor access
  to every role. The verified identity hook can replace it. Access is currently
  role-based, with shared recruiter records and typed email used for uploads.
- **Storage.** The mock store is intended for local, single-process use.
  The Supabase adapter is a stub, so production mode cannot start with
  either backend. The [Supabase integration notes](docs/security-and-reliability.md#switching-to-supabase)
  describe the storage work required.
- **Personal data.** Redaction is pattern-based and can leave identifying
  details. Real use requires approved access rules, private file storage,
  malware scanning, retention and erasure procedures, and access auditing.
- **Ranking quality.** Parsing and matching are approximate. PDF uploads need
  a text layer, the rules rely on a limited skills dictionary, and the
  evaluation fixtures are synthetic. Use results as a screening aid with
  human review.

See the full [requirements before using real resumes](docs/security-and-reliability.md#before-real-resumes-are-used).
