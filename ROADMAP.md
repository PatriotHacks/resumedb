# Roadmap

## Status

A working prototype on mock data. Phases 5B (privacy and security hardening), 6A (advanced candidate management), 6B (shortlists and
comparisons), 6C (bulk uploads and duplicate detection) and 7A (saved jobs and matching history) are complete. Phase 7B (recruiter feedback
and descriptive analytics) is implemented but not released yet. The app is not ready for real candidate data; see "Before real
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

## Upcoming

**Phase 7B, recruiter feedback and descriptive analytics:** implemented, not released yet. Scope:

- One shared, structured assessment per candidate in a saved result: appropriate match, overrated, underrated or uncertain. No free text.
- Feedback is erased with its resume or result; stale and simultaneous changes are refused.
- Analytics page: totals, coverage, feedback by type and by job, saved scores by scorer, engine, version and AI model, saved runs by month. Opinions, not accuracy.
- No change to matching, scores or engine input. Mock backend and proposed Supabase table.

Later phases are not defined.

### Maintenance

- Job text: "preferred" (or a similar word) in an unrelated clause makes its whole line optional, for example "Must have: Python, AWS. Note:
  preferred location is remote." Fix before ranking is used for real decisions (`app/services/matching/requirements.py`).
- Development tools with advisories, not part of the production requirements: `pytest` 8.4.2 (PYSEC-2026-1845, fixed in 9.0.3) and `Pillow`
  13.0.0 (CVE-2026-137940, used by ReportLab for test files; update when a fixed release is available).
- With JavaScript off, the profile's Document / Text tab buttons are visible but do nothing; the content is still shown
  (`app/static/recruiter.css`).
- Email comparison differs: people are looked up by lowercase email, versions and duplicate warnings by Unicode case folding. Two addresses
  that differ only in a letter such as "ß" and "ss" are separate people but can be linked as versions (`app/data/mock_store.py`,
  `app/services/duplicates.py`). Use one rule in both places.
- Two identical single uploads by admins at the same moment can both be stored (`app/views/uploader.py`).
- Contract checker: its edge checks treat invalid output as an acceptable refusal, for example an unknown id returned for zero
  candidates (`app/matching_engine/testing.py`). The website itself does validate.
- `max_text_chars` is not applied to decoded TXT files, only four times that many bytes (`app/services/parsing.py`).
- `SystemExit` raised while an engine is constructed, or while its result is read, is not contained.
- Redaction misses some formats and removes some real requirements. Prefer structural fixes to longer word lists.
- Redaction and parsing have no hard time limit; an engine that overruns is abandoned, not stopped.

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
