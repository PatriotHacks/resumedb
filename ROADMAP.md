# Roadmap

## Status

A working prototype on mock data. Phase 5B, privacy and security hardening, is complete. Phase 6A is implemented and
awaits independent verification. The app is not ready for real candidate data; see "Before real resumes are used" in the [README](README.md).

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

## Upcoming

**Phase 6A, advanced candidate management** (implemented on the mock store, awaiting independent verification)

- Library filters on job title, location, skills, years of experience and tags, combined with the keyword search; six sort orders;
  counts, paging and links keep the filters.
- Tags: recruiters and admins add and remove them; no duplicates in any letter case.
- Notes: recruiters and admins create, edit and delete them, with creation and edit times.
- Tags and notes are never given to a matching engine.

Not part of 6A: the live Supabase backend, per-author permissions on notes, note history, tag renaming, bulk actions.

**Phase 6B:** not defined. It starts only after 6A has been verified.

### Maintenance

- Contract checker: its edge checks treat invalid output as an acceptable refusal, for example an unknown id returned for zero
  candidates (`app/matching_engine/testing.py`). The website itself does validate.
- Two uploads by one person within the same second get no "latest version" link (`app/data/models.py`, `app/views/recruiter.py`).
- `max_text_chars` is not applied to decoded TXT files, only four times that many bytes (`app/services/parsing.py`).
- `SystemExit` raised while an engine is constructed, or while its result is read, is not contained.
- Redaction misses some formats and removes some real requirements. Prefer structural fixes to longer word lists.
- Redaction and parsing have no hard time limit; an engine that overruns is abandoned, not stopped.

### Deferred

- Salam identity integration, a stable user id on people, and the permission matrix
- Supabase backend with row-level security, and private file storage
- File scanning / quarantine of uploads
- Production infrastructure: hosting, HTTPS, secrets, backups, access audit log
- Candidate consent, retention and deletion policy, including recruiter notes; privacy review before external AI is enabled
- Background matching, and process isolation for replacement engines
- Recruiter-reviewed evaluation set; screen-reader check

Known limits by area are in [docs/security-and-reliability.md](docs/security-and-reliability.md).
