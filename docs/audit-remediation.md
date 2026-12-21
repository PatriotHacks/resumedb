# Audit remediation (Codex readiness audit of 6d5f581, scored 62/100)

Source of truth: the Codex "revised audit and fix backlog" (62/100) and the earlier production audit (41/100).
Scope respected: no standalone authentication (Salam supplies identity), no redesign of working features.

A finding is marked **Resolved** only when a test or a check run in this repository demonstrates it.
Everything else says exactly what is still open. Nothing here has been pushed or deployed.

## Verification results

| Check | Result |
|---|---|
| `python -m pytest -q tests` | **492 passed** (was 301). Run after each phase: 349 → 421 → 448 → 492 |
| `pip-audit -r requirements.txt` | No known vulnerabilities (was 8 advisories on pypdf 5.9.0) |
| `python scripts/check_vendor_advisories.py` | PDF.js 4.10.38, docx-preview 0.3.5, JSZip 3.10.1: no advisories (GitHub advisory database) |
| `python scripts/browser_smoke.py` (Chrome) | PDF.js draws a PDF, a Word file renders, no console errors, `/welcome/`, library, job match and admin fit 320 px |
| `python -m compileall app run.py scripts` | Clean |
| `.github/workflows/ci.yml` | Written but **not run on GitHub**; its steps were run locally as above |

## Findings

### P0-1 Evidence before credit: Resolved (with a caveat)
- Negated skills, certificates and degrees earn nothing, scoped by clause ("No AWS experience, but strong Docker" keeps Docker). A stale tag can't override a negating resume.
  Files: `app/services/negation.py` (new), `resume_fields.py`, `matching/text.py`, `matching/scoring.py`. Tests: `tests/test_accuracy_phase1.py`.
- Experience years come only from statements about experience or employment date ranges; education, projects and "10 years of archival data" never count; overlapping jobs merge; an education-only resume reports unknown.
- Also fixed on the way: short requirement lines such as "Bachelor's degree required" were swallowed as section headings (`requirements.py`).
- **Open:** the audit asks for a *recruiter-reviewed* evaluation set and agreed launch thresholds. `tests/test_eval_rules.py` is a small developer-written stand-in (0 required-skill false positives, recall 1.0, top agreement) and says so. The AI path can't be measured offline. Records stored before this change keep their old years until re-uploaded.

### P0-2 Parsing: Resolved except where noted
- `pypdf >=6.21.4,<7` (pip-audit clean); PDF.js 4.10.38 (module build via `vendor/pdfjs-4.10.38/bridge.mjs`; `isEvalSupported:false` and the CSP are kept). Files: `requirements.txt`, `app/static/vendor/*`, `detail.html`, `viewer.js`.
- `app/services/parsing.py`: type checked from bytes; encrypted, image-only, corrupt and mislabelled files rejected; limits on pages, text, unpacked Word size and compression ratio (zip bombs), zip entries and time. Tests: `tests/test_phase2_parsing.py`.
- **Open:** the time limit is checked between pages and paragraphs, so a single pathological page can still run long (a hard limit would need a worker process). The Python runtime in use (3.9) is end of life; production should use 3.10+ (pypdf 7.x needs it and was not tested). Salam's scan/quarantine decision isn't wired in (no such service yet).

### P0-3 Minimising data sent to the AI: Resolved, with one decision for you
- Broader redaction: street addresses (any case, ordinals, units, directions), PO boxes, postal codes, lines about birth date, age, gender, nationality and similar; empty contact header dropped; only headline, skills, years and redacted text are sent. A privacy gate keeps any candidate or job text that still looks personal from being sent (they are scored by the rules). Files: `matching/redact.py`, `ai.py`, `matching/__init__.py`.
- Both outbound requests (job extraction and candidate assessment) are tested for sentinel names, addresses, phones and emails: `tests/test_phase2_privacy.py`.
- New switch `RESUMEDB_AI_ENABLED`, independent of the key.
- **Decision for you:** the switch defaults to **on**, to keep the AI-first behaviour you asked for. The audit says to keep real-data AI off until Salam approves the provider; set `RESUMEDB_AI_ENABLED=false` in `.env` for real data until then.

### P0-4 Ownership, versions and caching: Partly resolved
- Resolved: a record's text, preview and download always come from the same submission; a labelled link goes to the newest. Every HTML and file response is `private, no-store`. Tests: `tests/test_viewer.py`, `tests/test_phase3_reliability.py`.
- Resolved (hook only): `RESUMEDB_IDENTITY` lets Salam's verified identity decide the role (401 with none, 403 for an unknown role, no preview switcher, client fields ignored, fail-closed). Tests: `tests/test_phase4_findings.py`.
- **Open:** ownership by a stable verified user id (needs a user-id field on `Person` agreed with Salam; uploads still link by the typed email), the permission matrix, CSRF protection for cookie-backed forms, audit logging.

### P1-5 AI vs rules provenance: Resolved
Assessments count as AI only if complete, with unique known ids and finite numbers; others are scored by rules and labelled per candidate; the page reports how many of the shortlist were AI-assessed and out of how many in the library; AI-assessed rank first; a failure after a good extraction says so. Tests: `tests/test_phase3_reliability.py`. Policy: rules-only candidates in an AI run are ranked after AI-assessed ones.

### P1-6 Job-input and upload errors: Resolved
URL-only and citation-only text (pasted or uploaded) is a field-associated 400 with the text kept; unknown requirements don't invent a title and show a clear state; messages match the accepted formats; 413, 404, 500 and a library read failure (503) use one page with a way back. Tests: `tests/test_phase3_reliability.py`.

### P1-7 Storage contract: Partly resolved
- Resolved: failed saves remove the file and any person created for the upload; files without records are never served and are purged at startup; deleting removes the record first; the last-admin rule is enforced inside the store and verified with two concurrent removals; failed deletes and repeats are safe. Tests: `tests/test_phase2_parsing.py`, `tests/test_phase4_findings.py`.
- **Open:** the Supabase adapter is still a stub. `supabase/schema.sql` now wraps the generated search column in an immutable function (the audit's likely migration failure), but it has **not been run** (no PostgreSQL here). Contract tests exist only for the mock store; there are no staging tests.

### P2-8 Narrow screens and accessibility: Resolved for layout, unverified for screen readers
A grid/overflow problem made the admin page 377 px wide at 320 px; it now fits (verified in Chrome, also in `scripts/browser_smoke.py`). The people table scrolls inside a labelled, keyboard-focusable region. The PDF viewer offers a "read the text version" control. **Not verified:** any screen reader session.

### P2-9 Pagination and scale: Mostly resolved
- Resolved: library pages of 50 with exact totals, stable ordering (ties broken by id) and filters kept; 1,001 rows paged with no loss or duplicates (test). The detail page reads only file metadata. One shared deadline for all AI calls, a progress message and double-submit guard on the match form. Versioned vendor folders cached for a year.
- **Open:** matching is still synchronous (no background task); no compression; latency, throughput and search targets need real data and a staging environment.

### P2-10 CI: Added, not run on GitHub
`.github/workflows/ci.yml` (tests on Python 3.9 and 3.12, dependency audit, vendor advisory check, browser smoke) and `scripts/`. The README lists the one-command local equivalents. The reverted-fix check ("CI catches ticket 1-9 regressions") was not done.

### Other findings from the first audit
- H5 production configuration: `RESUMEDB_ENV=production` now refuses to start on development defaults and turns off debug in `run.py` (tested). CSRF tokens are **not** added.
- L2 asset caching: done for vendored libraries; no compression.
- L3 messages: done. L4 validation: the admin and uploader forms share limits and the admin form no longer puts oversized input in the cookie; the placeholder page was left alone.
- L1 SEO metadata and public discovery: out of scope per the audit.

## Files changed
New: `app/services/negation.py`, `app/validation.py`, `app/services/matching/safety.py` (earlier), `app/templates/error.html`, `app/static/vendor/pdfjs-4.10.38/{bridge.mjs,pdf.min.mjs,pdf.worker.min.mjs}`, `scripts/*`, `.github/workflows/ci.yml`, `docs/audit-remediation.md`, tests `test_accuracy_phase1.py`, `test_phase2_parsing.py`, `test_phase2_privacy.py`, `test_phase3_reliability.py`, `test_phase4_findings.py`, `test_eval_rules.py`.
Changed: `app/__init__.py`, `app/auth.py`, `app/data/*`, `app/services/{parsing,resume_fields}.py`, `app/services/matching/*`, `app/views/{admin,matching,recruiter,uploader}.py`, templates (`base`, `matching/index`, `recruiter/{detail,library}`, `admin/index`), `app/static/{app.js,viewer.js,style.css,admin.css,matching.css,recruiter.css}`, `supabase/schema.sql`, `requirements.txt`, `.env.example`, `README.md`, `run.py`.
Vendored folders were renamed to include their version (`pdfjs-4.10.38`, `docx-preview-0.3.5`, `jszip-3.10.1`).
