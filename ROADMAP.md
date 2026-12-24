# Roadmap

## Status

A working prototype on mock data. Phases 5B (privacy and security hardening), 6A (advanced candidate management), 6B (shortlists and
comparisons), 6C (bulk uploads and duplicate detection), 7A (saved jobs and matching history), 7B (recruiter feedback and descriptive
analytics), 8A (matcher integration hardening) and 8C (bounded document reading) are complete. The app is not ready for real candidate data; see "Before real
resumes are used" in the [README](README.md).

## Completed

| Phase | Scope | Commits |
|---|---|---|
| Foundation | Data layer with mock backend, uploader / recruiter / admin views, job matching, redesign | up to `6d5f581` |
| 1 | Evidence required for skills; experience years from employment only | `d600f1a` |
| 2 | Patched and bounded document parsing, stronger redaction | `d8c2b11` |
| 3 | Input errors, honest AI / rules labels, record versions, private caching | `381df18` |
| 4 | Pagination, narrow screens, identity hook, production guard, store fixes | `6792a11` |
| Replaceable engine | Matching engine behind a documented interface | `0efec61` |
| Engine hardening | Shared job redaction, bounded engine calls, AI off by default, score groups, input limits | `9c993c2` to `1362d7c` |
| 5B | Stronger redaction, CSRF and cookies, safe logging, withheld candidates listed separately | `ef6a0b2` to `7f04b6c` |
| 5B follow-up | Privacy and requirement fixes, engine input isolation, CSRF rotation, redaction speed, engine error text, identity validation | `0cf076f`, `ef9d4ed`, `21421a3` |
| 6A | Library filters and sorting, candidate tags, recruiter notes | `824f16e`, `d5b6f6b` |
| 6B | Shared candidate shortlists, side-by-side comparison of up to four candidates | `16d4ee5`, `f00f982` |
| 6C | Bulk resume uploads, identical-file detection, possible-duplicate warnings, atomic upload storage | `9a9cd76`, `e6126e5` |
| 7A | Saved jobs, matching history saved on request, erasure of deleted resumes from saved results | `54fb278`, `72a5b6c`, `3f930df` |
| 7B | Recruiter feedback on saved results, descriptive analytics | `6ff8d37`, `dd6d813` |
| 8A | Matcher integration hardening: job text that waives a list of skills, `SystemExit` from engines, stricter contract checker, integration guide checked end to end | `2927acc`, `7e1948d`, `2647459`, `dc12c09`, `8ddb8d7`, `fdf7fda`, `7a7d436`, `cf43b84` |
| Session isolation | What one account leaves in the browser session no longer reaches the next user or role; no names or emails in queued messages | `f70dad7`, `b44ee13` |
| 8C | Documents read in a separate process with time and memory limits, broken Unicode mended, long lines read in linear time, names redacted however they are spelled in Unicode, browser headers, trusted hosts, pinned dependencies | `2149735`, `e6e3bed`, `c2ab870`, `ef72f02`, `8166055`, `3f5fe85`, `33042d4`, `a2cd972`, `20bdec0`, `9da33e1`, `50ca244` |

## Upcoming

The custom scoring algorithm itself is not part of 8A. Later phases are not defined.

### Maintenance

- `Pillow` 13.0.0 has an advisory (CVE-2026-137940) and no fixed release yet. Only ReportLab uses it, to make test files; it is not part of the
  production requirements.
- Two identical single uploads by admins at the same moment can both be stored (`app/views/uploader.py`).
- Importing and constructing a replacement engine has no time limit (`app/matching_engine/registry.py`).
- Job text is read by punctuation and word lists, so some waivers are misread: "Neither of the following is required: Docker" keeps Docker, and
  "No QA team Python testing is expected" does not count Python (`app/services/matching/requirements.py`).
- Redaction misses some formats and removes some real requirements. Prefer structural fixes to longer word lists.
- Hundreds of very long resumes can use up a search's time, because redacted text is not stored; an engine that overruns is abandoned, not stopped.
- Nothing limits how many files one person uploads.

### Deferred

- Salam identity integration, a stable user id on people, and the permission matrix (including who owns shortlists, tags, notes, saved jobs, results and feedback)
- Supabase backend with row-level security, and private file storage
- File scanning / quarantine of uploads
- Production infrastructure: hosting, HTTPS, secrets, backups, access audit log
- Candidate consent, retention and deletion policy, including recruiter notes, shortlists, matching history and feedback; privacy review before external AI is enabled
- Private or per-owner shortlists, sharing rules, change history, bulk adding, exporting and saved comparisons
- Saving pasted text as a job from the results page, naming or comparing saved results, matching history per job
- Feedback per recruiter, review progress in the history list, analytics filters and export
- Merging duplicate records, near-identical documents, reading names or emails from the file, ZIP archives
- Background matching and batch uploads, and process isolation for replacement engines
- Recruiter-reviewed evaluation set; screen-reader check

Known limits by area are in [docs/security-and-reliability.md](docs/security-and-reliability.md).
