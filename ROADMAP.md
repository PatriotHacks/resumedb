# Roadmap

Phases and their status. Test results belong in `HANDOFF.md`, audit findings in `AUDIT.md` (both local files).

## Current phase

**Phase 5B: privacy and security hardening.** Implementation, the targeted remediation (`0cf076f`) and the performance
hotfix (`ef9d4ed`) are finished. An independent audit of `4cb7cdd` found two boundary defects (F1, F2); their fixes are done and
tested by the developer only. **Awaiting independent verification of F1 and F2.** Phase 6A has not started.

## Completed (implementation; not a statement of audit approval)

| Phase | Scope | Commits |
|---|---|---|
| Foundation | Data layer with mock backend, uploader / recruiter / admin views, job matching, redesign | up to `6d5f581` |
| 1 | Evidence required for skills; experience years from employment only | `d600f1a` |
| 2 | Patched and bounded document parsing, stronger redaction | `d8c2b11` |
| 3 | Input errors, honest AI / rules labels, record versions, private caching | `381df18` |
| 4 | Pagination, narrow screens, identity hook, production guard, store fixes | `6792a11` |
| Replaceable engine | Matching engine behind a documented interface | `0efec61` |
| 75/100 audit round | Shared job redaction, bounded engine calls, AI off by default, score groups, input limits | `9c993c2` to `1362d7c` |
| 5B | Stronger redaction, CSRF and cookies, safe logging, withheld candidates listed separately | `ef6a0b2` to `7f04b6c` |
| 5B remediation | Audited privacy leaks, requisition numbers, kept requirements, `prod` alias, input isolation, CSRF rotation | `0cf076f` |
| 5B hotfix | Slow redaction and parsing on blank runs, more labelled names, kept requirements, malformed identity | `ef9d4ed` |
| 5B boundary fixes | Engine exception text never shown (F1), identity subject required (F2) | commit in `HANDOFF.md` |

There is no phase named "5A" in the repository history.

## Upcoming

1. **Independent verification of F1 and F2** at the commit named in `HANDOFF.md`.
2. **Phase 6A: scope not defined in this repository.** To be written here by the project owner before work starts.

### Phase 5B maintenance (nonblocking audit findings, not assigned to a phase)

- Contract checker: its edge checks treat invalid output as an acceptable refusal, for example an unknown id returned for zero
  candidates (`app/matching_engine/testing.py`). The website itself does validate.
- Two uploads by one person within the same second get no "latest version" link (`app/data/models.py`, `app/views/recruiter.py`).
- `max_text_chars` is not applied to decoded TXT files, only four times that many bytes (`app/services/parsing.py`).
- Redaction limits: unlisted labels, unusual ID and phone formats, `GitHub (name)`, details split across lines. Some real
  requirements are still removed, for example "GitHub: Issues and code review". Don't fix these by growing word lists.
- Redaction and parsing have no hard time limit; an engine that overruns is abandoned, not stopped.

### Deferred, not assigned to a phase

- Salam identity integration, a stable user id on people, and the permission matrix
- Supabase backend with row-level security, and private file storage
- File scanning / quarantine of uploads
- Production infrastructure: hosting, HTTPS, secrets, backups, access audit log
- Candidate consent, retention and deletion policy; privacy review before external AI is enabled
- Background matching, and process isolation for replacement engines
- Recruiter-reviewed evaluation set; screen-reader check

The full checklist is in `README.md`, "Before real resumes are used".
