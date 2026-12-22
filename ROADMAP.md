# Roadmap

Phases and their status. Test results belong in `HANDOFF.md`, audit findings in `AUDIT.md` (both local files).

## Current phase

**Phase 5B: privacy and security hardening.** Implementation, the targeted remediation (`0cf076f`) and the performance
hotfix (`ef9d4ed`) are finished, tested by the developer only. **Awaiting independent verification.** Phase 6A has not started.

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

There is no phase named "5A" in the repository history.

## Upcoming

1. **Independent verification of Phase 5B** at the commit named in `HANDOFF.md`.
2. **Phase 6A: scope not defined in this repository.** To be written here by the project owner before work starts.

### Deferred, not assigned to a phase

- Salam identity integration, a stable user id on people, and the permission matrix
- Supabase backend with row-level security, and private file storage
- File scanning / quarantine of uploads
- Production infrastructure: hosting, HTTPS, secrets, backups, access audit log
- Candidate consent, retention and deletion policy; privacy review before external AI is enabled
- Background matching, and process isolation for replacement engines
- Recruiter-reviewed evaluation set; screen-reader check

The full checklist is in `README.md`, "Before real resumes are used".
