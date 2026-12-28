# Security, reliability and testing

How the app protects candidate data, handles untrusted input and stays available, which tests cover each area, and what is
still open. Setup and configuration are in the [README](../README.md); the engine interface is in the
[matching engine integration guide](matcher-integration.md); planned work is in the [roadmap](../ROADMAP.md).

The app is a prototype on mock data. **Do not load real resumes** until the README's "Before real resumes are used"
checklist is complete.

## Design principles

- **Fail closed.** External AI is off unless switched on, an invalid identity is not signed in, and production refuses to start on
  development defaults.
- **Least data.** Engines get redacted text and opaque ids, never the stored name and contact fields or database ids. Redaction is best effort,
  so the text can still hold personal details.
- **Untrusted input.** Uploaded files, job text, engine output and engine exceptions are all treated as untrusted.
- **Honest labels.** The results page says which method scored each candidate, and why a fallback was used.

## Privacy and redaction

| Control | Where |
|---|---|
| Redaction of job text and resumes before any engine, built-in or replacement | `app/services/matching/redact.py`, `sensitive.py`, `contacts.py` |
| Privacy gate: a resume in which a second check still finds something personal, or reads like instructions to an AI, is not given to a replacement engine or to AI; the built-in rules score it locally | `pipeline.py`, `safety.py` |
| Job text that still looks personal goes to no engine and no AI | `pipeline.sanitise_job_text()` |
| Candidate pages and files are sent as `private, no-store` | `app/__init__.py` |
| Structured logs hold only identifiers, error classes, counts and timings | `app/safelog.py` |

[Section 6.0 of the integration guide](matcher-integration.md#60-the-sanitised-input-contract) lists what is removed and kept.

**What the gate can miss.** It is a separate pass with its own list of detectors, but shares many of them with the redaction. A format that both
miss can reach a matching engine, and also the AI provider if external AI is on and the match sends that resume.

**Limits.** Redaction is pattern based and **is not anonymisation**. It misses, among others, unlabelled names of other people, less
common labels, usernames with no label or "@" or in brackets (`GitHub (name)`), numbers written as words, unusual
separators and ID formats, unlisted web endings and other alphabets. It can also remove harmless text, such as some company domains.
Ten plain digits straight after a "Job ID" label are kept.

**The candidate's name.** The name on file is also recognised without its accents or with their usual spellings ("Mueller" for "Müller"), joined
or reversed ("JordanSynth", "synth_jordan"), with separated letters, and with the common Cyrillic and Greek look-alike letters. A different
name at the top of the resume, such as a nickname or a maiden name, is removed too if it shares a word with the name on file or stands above contact details.
What stays: a nickname the header doesn't state, a different name in a header without contact details, a name in another alphabet than on file (except in the header), and
look-alikes from other alphabets or digits for letters.

A name of two words or more that a file has joined to what follows is removed where the casing shows the break ("Bo LinEngineer", "BoLinEngineer",
"Bo LinQA", "BO LINENGINEER"), however short the name is. A break that leaves no trace in the casing ("Bo Linengineer") is not found.

**Headlines read from the file** are shown in lists, so one that holds an email address, web address, phone number or other contact detail is not
kept. Lists of several people also show contact details in any headline as "…", which covers records stored earlier. The profile shows the
headline as stored.

**Names that are also skills.** Someone called Ruby or Scála can know Ruby or Scala. Such a word is removed as a name next to the other name, a title or an
initial, or where the sentence speaks of a person ("Ruby led the team"), and kept in a list of skills or with words about the skill ("Ruby on Rails"). Where the
sentence fits both ("I worked with Ruby"), a wrong guess is possible either way. The gate doesn't look for parts of a name with fewer than three letters
("Go", "An"), which would hold back too many resumes; the redaction does.

**Line breaks.** PDFs often break lines in the middle of a detail. Two neighbouring lines, and three narrow ones, are therefore also read as one
(`app/services/matching/line_breaks.py`), by the redaction and the gate alike. These still stay, wholly or in part:

| Split | What stays |
|---|---|
| A detail over four or more lines, or over three when they are wide | all of it, or its last part |
| A column of labels that is read before the column of values (`Phone` / `Email` / ...) | values that are not recognised without their label, such as a birth date |
| Someone else's name, broken inside a word without a hyphen (`Hiring manager: Jordan Syn` / `thetic`) | the last part |
| Someone else's name below a label without a colon (`Manager` / `Jordan Synth`) | the name; after a colon, and below "Reports to", it is removed |
| A link broken inside a word (`https://portfolio.exam` / `ple/pat-fake`) | the part on the second line |
| A street address in lower case (`12 baker` / `street`) | all of it |

The table lists tested examples, not every case.

**Performance.** The patterns run on up to 200,000 characters. Runs of 20 or more blanks are shortened first, because patterns with
several optional gaps become very slow on long blank runs. Timing tests cover known hostile inputs; they do not prove a bound for
every input. Only about the first 100,000 characters of a resume (some 30 full pages) are matched, and the result says so; the rest is kept,
shown and searched as before. Skills and years of experience were read from the whole text at upload, and still count. Preparing one resume of that length takes about 0.4 to 1.2 seconds on a development machine. The result is kept in memory, as redacted text for up to
20 million characters in all, until the resume changes or is deleted, so only the first search after a start, and new resumes, take that time: 1,000 resumes of about 3,000 characters took 16 seconds at
first and 0.1 seconds after that on a development machine. A search stops with an error page when its time is up before all resumes are prepared; the next one goes on from there.
With several server processes, a resume deleted in one leaves the memory of the others at their next search or restart.

**Instructions in resumes.** Text that reads like instructions to an AI is kept from engines, also over line breaks: text that speaks to a machine, that takes back what
it was told, or that asks for a result for this candidate. This is a list of known
phrasings, so other wordings get through. Engine output is validated, the result marks each skill that only the AI found and the resume doesn't name, and a person has to read it.

Tests: `tests/test_phase2_privacy.py`, `tests/test_phase5b.py`, `tests/test_phase5b_remediation.py`, `tests/test_phase5b_hotfix.py`, `tests/test_phase8c.py`,
`tests/test_phase8c_low.py`, `tests/test_phase8e_privacy.py`, `tests/test_phase8e_names.py`, `tests/test_phase8e_instructions.py`, `tests/test_phase8e_preparation.py`.

## Identity, roles and requests

- **Identity.** The app has no sign-in of its own. `RESUMEDB_IDENTITY` supplies a verified `subject` (a non-empty string) and `role`.
  A missing or malformed identity gets 401 and an unknown role 403. Client-supplied fields never affect the role.
- **CSRF.** Every state-changing request needs a token tied to the current role and, with an integrated identity, the subject. The token
  is replaced when either changes.
- **Session.** Emptied before anything reads it when the subject or role differs from the one that filled it, or there is no identity
  (`bind_session` in `app/auth.py`). The upload confirmation also checks who uploaded. Queued messages carry no names or emails.
  Static files, their errors included, neither read nor change the session; their errors are plain text and `no-store`.
- **Limit: no sign-out revocation.** Contexts are a user and a role, not one sign-in. An unexpired save token, or an old session cookie,
  works again once the same user is back in the same role. Ending that needs a sign-in id from the gateway or sessions kept on the server.
- **Cookies.** `HttpOnly` and `SameSite=Lax`, plus `Secure` in production.
- **Browser headers.** Every page: a Content-Security-Policy with scripts only from the app's own files, no framing unless
  `RESUMEDB_FRAME_ANCESTORS` names a site, `nosniff`, and a same-origin referrer policy.
- **Host names.** Preview mode answers only to `localhost` and `127.0.0.1`, so another site can't reach it by pointing its own name here.
  `RESUMEDB_TRUSTED_HOSTS` changes that. With an identity function and no setting any name is accepted in development; in production the app doesn't start without it.
  IPv6 addresses can't be listed.
- **Production guard.** `RESUMEDB_ENV=production` refuses a default or short `SECRET_KEY`, the mock backend, sample data, a missing identity
  function, disabled CSRF or insecure cookies. Unknown values stop the app. The mock
  backend can't pass this check. The Supabase setting can, but the app then stops because that backend is a stub, so production mode can't start yet.

Code: `app/auth.py`, `app/csrf.py`, `app/__init__.py`.
Tests: `tests/test_phase4_findings.py`, `tests/test_phase5b.py`, `tests/test_phase5b_boundary.py`,
`tests/test_session_identity.py`, `tests/test_phase8c_low.py`.

## Uploads and document viewing

- File type is checked from the bytes. Encrypted, image-only, corrupt and mislabelled files are rejected.
- Pages, text length, unpacked Word size, its XML, compression ratio and zip entries are bounded (`app/services/parsing.py`). Table
  cells are read once each, so the width a cell claims costs nothing.
- Text and fields are read in a separate process (`app/services/document_reader.py`) that is stopped at a time or memory limit,
  whatever it is doing, so one file can't hold up other requests. It gets no keys, and what the PDF library prints about a file is dropped.
- Text that can't be sent in a page (lone surrogates) is replaced before anything is stored. The mock store mends older records at startup.
- A failed save leaves no file, record or new person behind. Files without records are never served and are removed at
  startup.
- PDF.js runs with `isEvalSupported: false`. Word output is cleaned and shown in a sandboxed frame. The detail page has a strict
  Content-Security-Policy.

- Bulk uploads go through the same checks, one file at a time. The larger request limit applies to that page only, and only for roles
  allowed to use it. Each file is stored completely or not at all, whatever happens to the others.
- Identical files are found by SHA-256, kept apart from the resume record so engines never receive it. The duplicate
  check, finding or creating the person, and saving the file and record are one store operation, so simultaneous uploads can't undo each other
  or store one file twice. A headline left blank is not a detail that was typed: the same file for the same name and email is then refused.
- Possible-duplicate warnings about the library are shown to recruiters and admins only. An uploader who submits a file that is already
  stored learns that the exact file is known, but not whether the details they typed match the record. Storing it again with corrected
  details is for admins only.

- "The same email" has one rule everywhere (`email_key`): letter case and outer spaces are ignored, nothing else. `straße@…` and `strasse@…`,
  or `é` and `e`, are different addresses, so unrelated people are not merged.

**Limit.** A phone number is read from the resume text, so a shared or referee's number can cause a false warning, and a person with a new
email and phone number is not recognised. A re-saved copy of the same document has different bytes and is stored as a new version.
A batch runs inside one request and has 60 seconds for all its files; what isn't read by then is reported as not processed. With starting a reader, and waiting
for one, it can occupy a worker for up to about 85 seconds.

**Limit.** At most four files are read at once per server process and eight more may wait; further uploads are asked to try again in a minute. Nothing limits how many a person uploads. On Linux the
system refuses the reader memory over its limit. Lower soft or hard limits the server itself runs under are kept. On macOS the reader checks itself every 20 ms and once more before it answers, so a file whose reading
went over the limit is refused, but the memory is used until the next check: a single large allocation can pass the limit
briefly. On Windows only the time limit applies. In production add a container limit for the server and its readers together.

Tests: `tests/test_phase2_parsing.py`, `tests/test_viewer.py`, `tests/test_uploader.py`, `tests/test_bulk_upload.py`,
`tests/test_phase8c.py`, `tests/test_phase8e_uploads.py`, `tests/test_phase8e_reader_memory.py`.

## Matching engines

- Output is validated: known and unique ids, finite scores from 0 to 100, order, and text length.
- Engine failures become a diagnostic code and a standard sentence, followed by the built-in fallback or a 503 page. The text of an
  exception raised by an engine is never shown or logged, because it may hold candidate data.
- An engine named in the configuration runs in a process of its own. It gets the environment variables that Python needs and those named in
  `RESUMEDB_MATCH_ENGINE_ENVIRONMENT`, never the app's secrets. The process is ended, with those it started, when a search runs out of time and
  no other search is waiting for it.
- One deadline covers loading the engine, its answer and the fallback. At most `RESUMEDB_MATCH_ENGINE_MAX_CONCURRENT` calls run at once, including
  timed-out ones. An engine gets its own copy of the request, so it cannot change the fallback's input.
- Scores from different methods are shown in separate groups, and decimals are kept.
- External AI needs `RESUMEDB_AI_ENABLED=true`. The fallback also needs `RESUMEDB_MATCH_FALLBACK_AI=true`.

- `SystemExit` counts as an engine failure wherever engine code raises it. The validated copy of a result holds only the framework's own
  values, so an engine's objects can't change or fail after the check.

**Limits.** The engine's process has no memory limit of its own and is not a sandbox: it runs as the same system user. Engines given as Python objects or registered
under a short name run in a thread, which Python cannot stop, so one that overruns keeps its CPU and slot until it returns. The `external` flag is a declaration. Run
untrusted engines in a separate service and enforce outbound network rules (integration guide, 6.1 and 6.2).

Tests: `tests/test_engine_contract.py`, `tests/test_engine_integration.py`, `tests/test_audit75_findings.py`,
`tests/test_phase5b_boundary.py`, `tests/test_phase8e_engines.py`.

## Matching accuracy

- Negated skills, certificates and degrees earn no credit, judged clause by clause.
- Years of experience come only from statements about experience or from employment dates. Overlapping jobs are merged, and education
  dates never count.
- A certifications section that lists an AWS certificate without the word "Certified" ("AWS Solutions Architect") counts for
  "AWS Certified". Elsewhere in a resume those words are a job title.
- A certificate that its own item of a line calls expired, lapsed, scheduled, booked, expected, planned, in progress or being studied for earns
  nothing, and neither does one under a heading such as "Certifications in progress". A renewal counts only for the certificate in the same item.
  Letter case makes no difference. A status after the name counts when it opens a bracket or only a date or other statuses follow it in that item.
  "Not expired", "has not yet lapsed", a renewal that is expected, pending or booked, and "as planned", "as scheduled" or "as expected" do not count. A heading for pending certificates ends at the next heading, such as "Earned Certifications".
  A status on another line, a past "expires" or "valid until" date and other wordings are not read, and a sentence about work that ends in one
  of these words ("… before the contract expired") is read as the certificate's status.
- An AI assessment counts only if it is complete, with known ids and finite numbers. Other candidates are scored by the rules and
  labelled so.

- What a job waives or denies is read clause by clause (`waivers.py`), so "No Docker access, Python or SQL is a must" keeps Python and SQL. A required
  and a preferred degree in one job are both scored.

**Limit.** The rules know word order and word lists, not grammar. "Docker: no", "Not a Java shop", "Never use Docker", "None of our clients use Docker" and "Without Docker
experience you can still apply" still count the skill, and "someone who does not need help with Python" and "Not using Python daily is a problem" drop it. Only a
degree, not years, can have a second, preferred value. The results page lists what was scored.

**Limits of the built-in scorer**, a stand-in that a replacement engine is expected to take over from:

- It knows mostly technology and business skills. For other work (pharmacy, clinical, legal) most requirements are listed as not
  scored, and the score rests on the job title, years and degree, so unrelated people can tie above a specialist.
- "Doctor of Pharmacy" and "Pharm.D." are not read as the particular degree a job asks for.
- Years and degrees have no upper bound: a principal engineer can rank first for an internship.
- Role fit for a job that isn't in software counts the words of its title, including words such as "Specialized".
- A job whose requirements nobody meets still gives partial scores for part of the years asked for.
- Each resume is ranked, so several versions of one candidate can take several places.

When candidates tie at the last place shown, the results say above the list how many more have that score. A saved result doesn't keep that note.

**Limit.** `tests/test_eval_rules.py` is a small stand-in evaluation, not a benchmark reviewed by recruiters. Launch thresholds have not
been agreed, and AI quality has not been measured.

Tests: `tests/test_accuracy_phase1.py`, `tests/test_eval_rules.py`, `tests/test_phase3_reliability.py`, `tests/test_phase8e_requirements.py`.

## Storage and scale

- **Tags, notes and shortlists** are stored apart from the resume record, which is all that engine input is built from, so they can't reach an
  engine or AI. They are not logged. Only recruiters and admins can see or change them, and any of them can change any note.
- **Shortlists** have no owner: any recruiter or admin can change or delete any list, and no creator or change history is kept. Decide on
  ownership, visibility and logging before real use. A shortlist's name can itself say something about its candidates.
- **Matching history** is saved only on request. The results page carries the result as a token signed with `SECRET_KEY` and valid for 12 hours,
  only for the user and role that ran the match, so the server keeps nothing until it is saved and a changed score is refused. The token is not encrypted; it holds what the page shows, record
  ids and the job text. Saving the same page twice stores one result. After a delete, the store remembers the result's random id and nothing
  else, and refuses that copy.
- **Deletion wins over history.** Saved results hold record ids, not names. The store erases a deleted resume's id and explanations from all of
  them in the same write as the delete, and checks again when a result is saved, so a page opened earlier can't bring a resume back. The rank
  and score stay. A replacement engine or an AI sees many resumes at once and can put text from one into another's
  explanation, which no check can detect. So nothing they write about candidates is saved: only which requirements were met, the scores and the
  weights. A replacement engine's labels are saved only if they quote the job (or the app's own name for something in it), and its score
  badge is "Scored by" and the engine's configured name. The built-in rules explain each candidate from that resume alone, so their explanations are
  saved and erased with it. The app's own notices, that only the start of a very long resume was matched and that only the AI found a skill, are saved as well. Code: `app/services/matching/history.py`. A deleted job only loses its link.
- **Recruiter feedback** is one of four fixed answers per candidate in a saved result, stored apart from the result, which never changes. Free text is
  not accepted. Every change states the revision it was based on, and the store compares and writes under the same lock as the deletes, so a
  stale or simultaneous change is refused, never merged. A removal keeps the revision but not who, when or what, so an older page can't bring the
  answer back. The store erases feedback in the same write as its resume or result. No engine or AI receives it.
- **Analytics** is computed on request from one read of the store and saves nothing. It is descriptive: it covers only what someone chose to save and
  review, says so on the page, and gives each share with its total. It has no demographic figures. **Limit:** it reads every saved result on each view.
- **Saved jobs, results and feedback** have no owner limits: any recruiter or admin can delete all of them and change saved jobs and feedback (a saved result is never edited), there is no change history or retention
  period, and preview mode records no author. Someone who saves a job or note that another person has changed since they opened it is told so, keeps their text, and can save it again to replace the
  other version. A shortlist's name has no such check.
- **Comparison** is read-only and stores nothing. Its address holds random record and shortlist ids and the
  library's current search and filters.
- **Limit.** Notes are free text about a person, with no retention period, edit history or, in preview mode, author. Agree on a policy
  before real use. Search words, filters and tags are part of the library's address, so a web server's access log would hold them.
- Deleting a resume removes its record, tags, notes, shortlist memberships, and explanations and feedback in saved results first, then its files, and repeated deletes are safe. The store itself enforces the last-admin rule.
- The library is paged (50 per page) with exact totals and a stable order; rows and total come from one read of the
  store, so they agree while others make changes. A filter that is over a limit is refused, never shortened. Matching runs inside the request.
- The Supabase adapter is a stub, and `supabase/schema.sql` has not been run on Supabase; `tests/test_schema.py` applies it to a
  temporary PostgreSQL. Contract tests cover the mock store only.
- Uploads are linked to a person by the typed email, not by a verified user id.

Tests: `tests/test_foundation.py`, `tests/test_phase4_findings.py`, `tests/test_candidate_management.py`,
`tests/test_shortlists_compare.py`, `tests/test_saved_matching.py`, `tests/test_feedback_analytics.py`, `tests/test_schema.py`, `tests/test_phase8e_saved.py`.

## Verification

| Check | Command |
|---|---|
| Test suite (synthetic data, stubbed AI) | `python -m pytest -q tests` |
| Engine contract | `python -m app.matching_engine.check builtin` (and `template`) |
| Browser smoke test: viewer and 320 px layouts | `python scripts/browser_smoke.py` |
| Python dependencies | `pip-audit --require-hashes --disable-pip -r locks/requirements.txt` |
| Vendored browser libraries | `python scripts/check_vendor_advisories.py` |

`.github/workflows/ci.yml` runs all of these on every push to `main` and `first-build` and on pull requests, with the suite on Python 3.11
and 3.12.

**Not covered:** screen readers, sustained load, a live AI provider, a live identity provider, and PostgreSQL.

## Maintaining this

- Installations use the hashed files in `locks/`. After changing a requirements file or `constraints.txt`, run `scripts/lock.sh` (needs `uv`) and commit the result.
- A bug fix comes with a test that fails without it. Use synthetic data only.
- Before growing a redaction word list, check that real job requirements still survive (`tests/test_phase5b_remediation.py`).
- Vendored libraries live in versioned folders under `app/static/vendor/`. When upgrading one, rename its folder, update the templates and
  rerun the advisory check and the browser test.
- `pypdf` is held at 7.4.2 or newer: 6.x has CVE-2026-150312 (a crafted PDF can use a lot of memory). Python 3.11 is the oldest supported version.
