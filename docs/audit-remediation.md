# Audit remediation (Codex readiness audit of 6d5f581, scored 62/100)

Source of truth: the Codex "revised audit and fix backlog" (62/100) and the earlier production audit (41/100).
Scope respected: no standalone authentication, no Supabase, no Salam identity integration (Salam supplies identity), no redesign of working features.

A finding is marked **Resolved** only when a test or a check run in this repository demonstrates it.
Everything else says exactly what is still open. Nothing here has been pushed or deployed.

## Verification results

| Check | Result |
|---|---|
| `python -m pytest -q tests` | **1127 passed** on Python 3.9 and 3.12 (boundary fixes: 1044 → 1127; performance hotfix: 949 → 1044; targeted Phase 5B remediation: 779 → 949; Phase 5B: 644 → 779; 75/100 round: 576 → 644). First round: 301 → 349 → 421 → 448 → 492 |
| `pip-audit -r requirements.txt` | No known vulnerabilities (was 8 advisories on pypdf 5.9.0) |
| `python scripts/check_vendor_advisories.py` | PDF.js 4.10.38, docx-preview 0.3.5, JSZip 3.10.1: no advisories (GitHub advisory database) |
| `python scripts/browser_smoke.py` (Chrome, `PW_CHANNEL=chrome`) | PDF.js draws a PDF, a Word file renders, no console errors, `/welcome/`, library, job match, admin **and the job-match results page** fit 320 px |
| `python -m app.matching_engine.check builtin` / `template` | PASS |
| `python -m compileall app run.py scripts` | Clean |
| `.github/workflows/ci.yml` | Written but **not run on GitHub**; its steps were run locally as above |

## Phase 5B boundary fixes (F1 and F2 of the independent audit of 4cb7cdd)

Regression tests: `tests/test_phase5b_boundary.py`. Developer testing only, **not** an independent verification.

- **F1, text of engine exceptions.** Pages show a standard sentence for the engine's code and never the engine's own text. This
  covers `EngineOutputError` and subclasses, which skipped the old check, and also errors from an engine's constructor,
  factory or result objects. It replaces the pattern check on `MatchEngineError` messages, which could not
  recognise an unlabelled name. The framework's own validation messages are still shown.
- **F2, identity.** `subject` must be a non-empty string, otherwise the answer counts as not signed in (401) whatever its role.

## Phase 5B performance hotfix (after the self-audit of 06b654a)

Regression tests: `tests/test_phase5b_hotfix.py`. Developer testing only, **not** an independent verification.

- **Slow redaction on blank runs.** Several patterns took time proportional to the square or cube of a run of tabs, spaces or
  blank lines: the "Name:" rule (added in the fourth round), the IBAN rule (same), the passport / ID rule, job-text cleanup and
  upload field extraction (older). Blank runs of 20 or more are now shortened before any of these patterns run, the "Name:" rule
  starts once per run, and job-text cleanup collapses blanks first. This was found by sweeping labels and separators through
  redaction, uploads and matching. It is a tested bound for those inputs, not a proof that every pattern is linear.
- **Labelled names:** `Candidate:`, `Applicant:`, `Manager:`, `Line manager:`, `Talent Partner:`, `Recruiter name:`,
  `Hiring manager: Surname, First` (and in lower case), and `Twitter/X: name`.
- **Kept requirements:** `GitHub:` / `GitLab:` / `Signal:` followed by a known skill or a common feature word, and the code
  annotations found in the audit.
- **Identity:** an answer from `RESUMEDB_IDENTITY` that is not a dict counts as not signed in (401) instead of a 500 page.

## Fourth round (targeted Phase 5B remediation of 7f04b6c)

Regression tests: `tests/test_phase5b_remediation.py`. This is the author's own testing, **not** an independent verification.

| Finding | Status | What changed |
|---|---|---|
| P1 contact details passed redaction | Addressed for the listed formats | `sensitive.py`: 5+5 and other phone groupings, look-alike dashes and digits, second-level country domains, usernames, labelled names in any case, IBANs, cards, more ID labels. `contacts.py` (new): usernames, site names, phones and a matching name in the resume header are removed from the whole document. Same detectors for resumes, job text and the gate. |
| P2 "Job ID" label protected phone numbers | Addressed | Recognisable phone shapes are removed whatever the label. Kept: unseparated digits, year-prefixed and short ids. |
| P3 requirements removed by mistake | Addressed | Exact-name list for products and employers; noun phrases such as "Contact Lens"; hyphenated words ("Mobile-first") no longer read as labels; "Job ID 62704" and "to 10000 users" no longer read as postcodes. |
| P4 overstated documentation | Addressed | README and docs/matcher-integration.md 6.0 say what is covered and what is not. |
| P4 `RESUMEDB_ENV=prod` ran as development | Addressed | `prod` means production; unknown values stop the app; production set in app config is honoured. |
| P4 engine could change the fallback's input | Addressed | A replacement engine gets a deep copy; validation and the fallback use the original. |
| P4 CSRF token survived a role change | Addressed | The token is tied to the role and verified subject, and replaced when they change. |

One earlier test changed: `test_every_post_form_carries_the_token_and_works` now fetches a new token after switching role,
because reusing the old one is what must be refused. Its assertions are the same.

Built-in results were compared with 7f04b6c on the 10 sample resumes and 60 job descriptions: order, scores and reasons are
identical. Results can differ for text the old patterns wrongly removed ("Salesforce.com" now counts as Salesforce) or missed.

**Remaining limits:** patterns do not make text anonymous. Still missed: unlabelled names of other people, less common labels, usernames with no
label or "@" or in brackets (`GitHub (name)`), unlabelled 7 to 8 digit local numbers, unlisted web endings, other alphabets, details split across lines, and a
phone number typed as plain digits straight after a "Job ID" label. Some harmless text can still be removed (an "@word" that
is not a known annotation, or three groups of digits shaped like a phone number). The word lists need upkeep.

## Third round (Phase 5B): the 84/100 self-audit

Regression tests: `tests/test_phase5b.py`. "Addressed" means tests and checks in this repository pass; it is the
author's own verification, **not** an independent one.

| Audit item | Status | What changed |
|---|---|---|
| H1 contact formats passed redaction and the gate | Addressed for the listed formats | `matching/sensitive.py`: international, national and unseparated phones, bare domains, handles, written-out emails, SSN / NI / labelled ID numbers, labelled person names; shared by redaction and the gate, for resumes and job text. Not anonymisation: see docs/matcher-integration.md 6.0. |
| H2 no CSRF, weak cookie flags | Addressed | `app/csrf.py` on every state-changing method; HttpOnly, SameSite=Lax, Secure in production; production refuses CSRF off or insecure cookies. |
| M1 engine failures not logged | Addressed | `app/safelog.py`: identifier-only JSON events. Existing traceback logging in auth, upload and matching replaced by type and line. |
| M2 withheld candidates could vanish | Addressed | Listed separately for replacement engines and AI runs; a rules-only built-in run keeps one ranking (same rules, nothing sent anywhere). |
| M3 `[redacted]` in job text | Addressed | Markers stripped before any engine or AI; input contract documented. |
| L1, L2 spoofed labels, `builtin` id | Addressed | Reserved ids and labels. |
| L3 properties re-read | Addressed | Engine attributes read once into `EngineInfo`. |
| L4 rounding and weight format | Addressed | Never shows 100 below 100; weights to 3 decimals. |
| L5 over-redaction | Reduced | Requisition numbers, round quantities and a job's `Location:` line are kept. |
| L6 execution limits | Documented only | Per-process caps, stuck threads, isolation: docs/matcher-integration.md 6.1. No architecture change. |

Found and fixed during this round: several older redaction patterns (email, and the `Location:`, contact and
personal-characteristic line rules) took minutes on large hostile input, such as many blank lines. Those rules were
fixed; other patterns still slowed down on long blank runs until the hotfix below, so this round's timing test was not enough.

**Remaining limits of this round:** redaction misses unlabelled names and formats not listed; bare 10 to 13 digit
quantities that are not round may be removed; the CSRF token was not bound to a user id (since fixed, see the fourth round); no login rate limiting or security headers beyond those already present.

## Second round: the 75/100 audit (seven findings)

Commits after `0efec61`, all local (not pushed). Regression tests: `tests/test_audit75_findings.py` (68 tests).
"Resolved" means a test in this repository demonstrates it; this is **not** an independent verification.

| # | Finding | Status | What changed | Tests (in `test_audit75_findings.py`) |
|---|---|---|---|---|
| 1 | Job-text privacy only in the built-in AI path | **Resolved** | `pipeline.sanitise_job_text()` redacts the job text once, before any engine (built-in, replacement, fallback). If anything still looks personal, no engine and no AI receives it; everyone is scored by local rules and the page says so. | `test_a_custom_engine_receives_the_job_text_without_contact_details`, `test_the_fallback_engine_receives_...`, `test_the_builtin_engine_and_its_ai_receive_...`, `test_a_job_text_that_stays_personal_...`, `test_the_residual_job_check_also_applies_...` |
| 2 | Engine faults became HTTP 500 | **Resolved** | `_number` accepts any `numbers.Real` and rejects overflow; `load_engine`/`check_engine` turn any factory, constructor, import or property exception into `not_configured`; validation of an unreadable object becomes `invalid_output`; `BaseException` (e.g. `SystemExit`) inside `match()` becomes `engine_failed`; engine error messages with personal data are replaced; the route turns any remaining error into a 503 page. | `test_engine_contract_violations_fall_back_instead_of_500` and `..._with_fallback_off_are_a_controlled_503` (14 cases each), `test_a_registered_factory_that_raises_...`, `test_an_engine_error_message_with_personal_data_...`, `test_an_unexpected_error_inside_matching_is_a_503_not_a_500` |
| 3 | Unbounded timed-out work; separate fallback time | **Resolved, with a documented limit** | Engines run in daemon threads; at most `MATCH_ENGINE_MAX_CONCURRENT` (default 4) can be alive, timed-out ones included, so a new search answers `busy` (fallback) instead of starting more threads. One deadline (default 150 s, capped at 600) covers the engine and the fallback; the fallback starts no AI call without time left. **Limit:** Python can't kill a thread, so an abandoned engine keeps its CPU and slot until it returns (docs/matcher-integration.md, section 6.1). | `test_a_slow_engine_is_abandoned_on_time_...`, `test_timed_out_engine_calls_keep_their_slot_...`, `test_engine_threads_are_daemons`, `test_the_engine_and_the_fallback_share_one_deadline`, timeout-parsing tests |
| 4 | External AI could run unintentionally | **Resolved in-process; network enforcement documented** | `RESUMEDB_AI_ENABLED` is now **fail-closed** (off unless true/1/yes/on). The fallback uses no AI unless `RESUMEDB_MATCH_FALLBACK_AI=true` as well. The built-in engine's `external` is true only when it may really call out, and a non-bool `external` is refused. Egress controls are in docs/matcher-integration.md, section 6.2. | `test_by_default_nothing_is_sent_to_anthropic_even_with_a_key`, `test_by_default_an_external_engine_is_refused`, `test_the_fallback_never_uses_external_ai_...`, `test_fallback_ai_is_used_only_when_both_switches_are_on`, `test_the_builtin_engine_declares_external_honestly`, `test_phase2_privacy::test_switch_defaults_to_off_fail_closed` |
| 5 | Incomparable scores shown as one list | **Resolved** | Results are grouped by scoring method (`MatchReport.tiers`: AI / rules / engine / local rules). With more than one group, each has a heading and an explanation that the scales differ, each card says what kind of score it shows, and numbering continues with `<ol start>`. | `test_ai_and_rules_scores_are_shown_as_separate_groups`, `test_the_page_shows_group_headings_and_score_kinds`, `test_engine_and_locally_scored_resumes_are_separate_groups`, `test_a_single_method_has_no_group_headings` |
| 6 | Limits only in helpers | **Resolved** | The routes enforce them: job description up to 200,000 characters (pasted and uploaded together, 400, text kept; `match_job` also refuses longer text); search boxes in the library, highlight and admin filter cut to 200; uploaded file names up to 255. `validate_request` runs before every replacement engine. All numbers are in `app/validation.py` and the README's "Input limits". | `test_an_oversized_pasted_job_description_is_a_400_...`, `test_pasted_plus_uploaded_text_over_the_limit_...`, `test_match_job_itself_refuses_oversized_text`, `test_the_route_limit_matches_the_engine_contract`, three search-box tests, `test_an_overlong_upload_file_name_is_refused` |
| 7 | Fractional scores rounded or dropped | **Resolved** | `raw_score` keeps the exact value; the "above 0" filter uses it (0.4 is kept); the page shows up to two decimals (`72.25%`), with `aria-valuenow` and the bar exact; half-up rounding replaces banker's rounding for the legacy whole-number field. | `test_fractional_scores_survive_validation_and_ranking`, `..._are_shown_exactly_on_the_page`, `test_a_fraction_object_is_accepted_and_kept`, `..._survive_json_serialisation`, `test_close_fractional_scores_must_still_be_in_order` |

**Visible changes from this round:**
- Built-in scores now show decimals (for example `66.67%` instead of `67%`).
- AI is off until `RESUMEDB_AI_ENABLED=true` is set. Earlier tests that exercise the AI path opt in through `tests/conftest.py`; tests marked `ai_default` check the unset default.
- Found during browser checks and fixed: result cards were 2 px too wide at 320 px. This was there before this round. `scripts/browser_smoke.py` now checks the results page too.

**Still open after this round:**
- Hard cancellation of a runaway engine needs a separate process or service.
- `external` is a declaration: only network egress rules can enforce it against a dishonest engine or library.
- Matching is still synchronous.
- The open items listed below (recruiter-reviewed benchmark, verified-user ownership, Supabase adapter, screen-reader check, CI run on GitHub, Python 3.10+) are unchanged.

## Findings (first round, 62/100 audit)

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
- **Open:** ownership by a stable verified user id (needs a user-id field on `Person` agreed with Salam; uploads still link by the typed email), the permission matrix, audit logging.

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
- H5 production configuration: `RESUMEDB_ENV=production` now refuses to start on development defaults and turns off debug in `run.py` (tested). CSRF tokens were added in Phase 5B.
- L2 asset caching: done for vendored libraries; no compression.
- L3 messages: done. L4 validation: the admin and uploader forms share limits and the admin form no longer puts oversized input in the cookie; the placeholder page was left alone.
- L1 SEO metadata and public discovery: out of scope per the audit.

## Files changed
New: `app/services/negation.py`, `app/validation.py`, `app/services/matching/safety.py` (earlier), `app/templates/error.html`, `app/static/vendor/pdfjs-4.10.38/{bridge.mjs,pdf.min.mjs,pdf.worker.min.mjs}`, `scripts/*`, `.github/workflows/ci.yml`, `docs/audit-remediation.md`, tests `test_accuracy_phase1.py`, `test_phase2_parsing.py`, `test_phase2_privacy.py`, `test_phase3_reliability.py`, `test_phase4_findings.py`, `test_eval_rules.py`.
Changed: `app/__init__.py`, `app/auth.py`, `app/data/*`, `app/services/{parsing,resume_fields}.py`, `app/services/matching/*`, `app/views/{admin,matching,recruiter,uploader}.py`, templates (`base`, `matching/index`, `recruiter/{detail,library}`, `admin/index`), `app/static/{app.js,viewer.js,style.css,admin.css,matching.css,recruiter.css}`, `supabase/schema.sql`, `requirements.txt`, `.env.example`, `README.md`, `run.py`.
Vendored folders were renamed to include their version (`pdfjs-4.10.38`, `docx-preview-0.3.5`, `jszip-3.10.1`).
