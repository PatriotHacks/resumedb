# Roadmap

## Status

A working prototype on mock data. Phases 5B (privacy and security hardening), 6A (advanced candidate management), 6B (shortlists and
comparisons), 6C (bulk uploads and duplicate detection), 7A (saved jobs and matching history), 7B (recruiter feedback and descriptive
analytics), 8A (matcher integration hardening), 8C (bounded document reading), 8D (documentation) and 8E (maintenance and
hardening) are complete. So is phase 9A (visual redesign, 9A.1 to 9A.6). Phase 8B (identity, permissions and storage) has not started: it waits for the
decisions below. The app is not ready for real candidate data; see "Before real resumes are used" in the [README](README.md).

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
| 8C | Documents read in a separate process with time and memory limits, broken Unicode mended, long lines read in linear time, names also redacted without accents or with common look-alike letters, browser headers, trusted hosts, pinned dependencies | `2149735`, `e6e3bed`, `c2ab870`, `ef72f02`, `8166055`, `3f5fe85`, `33042d4`, `a2cd972`, `20bdec0`, `9da33e1`, `50ca244` |
| 8D | Documentation checked against the code and by following it, limits of redaction stated plainly, a complete example engine in the integration guide | `efbdc7a`, `144199e` |
| 8E | Details split over lines and names that are also skills in redaction, waivers read clause by clause, prepared resumes kept in memory, replacement engines in a process of their own, duplicate and batch uploads, document reader on Linux, hashed lock files, edit conflicts, accessibility and error pages | `81f7f0c` to `a7a6cf8` |

### Phase 9A

**9A: visual redesign.** One design for the whole app: a strict grid, one type family, hairline rules and Salam's teal and navy. No new
features, frameworks or dependencies. The rules are in [DESIGN.md](DESIGN.md).

| Part | Scope | Status |
|---|---|---|
| 9A.1 | Design tokens and shared components, navigation, all home pages | Complete: `b1db153`, `e1467c0` |
| 9A.2 | Candidate library, selecting candidates and the comparison tray, comparison page, `DESIGN.md` | Complete: `2650fa5`, `700da2f` |
| 9A.3 | Library search apart from job matching, filters, sorting and denser results, shortlist overview and management | Complete: `172c259`, `5675629` |
| 9A.4 | Candidate profiles and resume viewer, job match, results, saved jobs, matching history; facts and examples from any line of work | Complete: `e88827e` to `aa57638` |
| 9A.5 | One sidebar for every role, single and bulk uploads, analytics, administration, error pages | Complete: `93136cb` to `99e5441` |
| 9A.6 | Exact upload limits, last notes on accessibility and narrow screens, long file names, testing of all roles from end to end, guide and setup checked for the hand-over | Complete: `e642d1e` to `6fb7ea0` |

### Fixes after 9A

Testing with a wider set of resumes led to fixes in PDF reading, redaction, duplicate detection, experience estimates, search, large-text
layout and the built-in matcher's reading of certificates: `b8d4650` to `9b5aeb9`.

## Upcoming

- **8B: identity, permissions and storage.** Needs the decisions below.
- **Custom scoring algorithm.** Can start now, without 8B, from the [integration guide](docs/matcher-integration.md).

### Phase 8B: decisions needed first

Nothing here has been decided. Salam has to answer each before the work that depends on it starts.

| Decision | What has to be settled | Needed before |
|---|---|---|
| Trust path | Gateway or token, which provider, who is accountable for it, and which systems may reach the app | Identity |
| User id | Which id identifies a user for good, which name may be shown, and which id may be logged | Identity |
| Role authority | Salam's groups or this app, which group wins, who creates the first admin, how fast a removal takes effect | Identity |
| Tenants | One shared library, or separation by client, team or office | Identity and any table |
| Uploaders | Candidates, staff acting for them, or both; whether they see more than a receipt | Permissions |
| Permissions and ownership | Who may read, change, delete and transfer each kind of record. Today every recruiter shares all candidate records, and only admins manage people ([what each role can do now](README.md#salam-integration-identity-versions-checks)) | Permissions |
| Database | Project, region, connection path, and who holds and rotates the credentials. The service-role key bypasses row-level security | Database |
| Browser access to the database | Supabase's Data API off, for the server only, or open to users on purpose | Database |
| Duplicates | Checked across the library or one tenant; whether an outside uploader may learn that a file is already stored | Uploads |
| File scanning | Scanner, region and operator; what happens on a timeout; who handles quarantine; whether job files are scanned | Uploads |
| Hosting | Server, number of processes, scheduler, secret store and monitoring, with an owner for each | Uploads |
| Retention and holds | How long each copy is kept, from when, and who can place a hold | Real data |
| Erasure, export and consent | Who approves, how a requester is identified, the deadline, whether scores and copied job text may stay, who informs candidates | Real data |
| Audit log, backups and leavers | Who reads the log and how long it is kept, who restores backups, who takes over a leaver's records | Real data |

### Maintenance

- `Pillow` 13.0.0 has an advisory (CVE-2026-137940) and no fixed release yet. Only ReportLab uses it, to make test files; it is not part of the
  production requirements. CI ignores this one advisory; remove the exception (`.github/workflows/ci.yml`) once a fixed release is out.
- Redaction is pattern based. What it still misses is listed with tested examples in [docs/security-and-reliability.md](docs/security-and-reliability.md#privacy-and-redaction):
  above all unlabelled names of other people, and columns of labels read before their values.
- Job text is read by word order and word lists, so some sentences are misread: "Never use Docker" and "Docker: no" keep Docker, and "Not using Python daily is a problem"
  drops Python (`app/services/matching/waivers.py`). A better reading needs AI extraction, not longer lists.
- The process of a replacement engine has no memory limit of its own; set one for the server's container.
- Prepared resumes are kept in each server process, up to 20 million characters. A larger library prepares the rest for every search (`app/services/matching/pipeline.py`).
- Matching and batch uploads run inside the request. Analytics and the mock store read everything on each request.
- Nothing limits how many files one person uploads.

### Deferred

- Salam identity integration, linking verified users to uploads, and the permission matrix (including who owns shortlists, tags, notes, saved jobs, results and feedback)
- Supabase backend that enforces the approved permissions, and private file storage
- File scanning / quarantine of uploads
- Production infrastructure: hosting, HTTPS, secrets, backups, access audit log
- Candidate consent, retention and deletion policy, including recruiter notes, shortlists, matching history and feedback; privacy review before external AI is enabled
- Private or per-owner shortlists, sharing rules, change history, bulk adding, exporting and saved comparisons
- Saving pasted text as a job from the results page, naming or comparing saved results, matching history per job
- Feedback per recruiter, review progress in the history list, analytics filters and export
- Merging duplicate records, near-identical documents, reading names or emails from the file, ZIP archives
- Background matching and batch uploads
- Recruiter-reviewed evaluation set; screen-reader check

Known limits by area are in [docs/security-and-reliability.md](docs/security-and-reliability.md).
