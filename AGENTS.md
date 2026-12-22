# Standing instructions for coding agents (Codex, Claude Code)

This file is the single source of these rules. `CLAUDE.md` imports it; change them here.

## Shared documents

| File | Holds | Tracked in git |
|---|---|---|
| `HANDOFF.md` | Latest implementation report: commit, test results, limitations, next steps | No, local |
| `AUDIT.md` | Latest independent audit findings and readiness verdict | No, local |
| `ROADMAP.md` | Current, completed and upcoming phases | Yes |

`HANDOFF.md` and `AUDIT.md` live in the root of the **main checkout** (the first entry of `git worktree list`).
A git worktree does not contain them: read and update the main checkout's copies, never a second copy.
If one is missing (for example in a fresh clone), say so and recreate it from what can be verified.

## Before starting work

1. Read `HANDOFF.md`, `AUDIT.md` and `ROADMAP.md`.
2. Compare the commit they name with `git rev-parse HEAD`. If they differ, check what changed since
   (`git log <commit>..HEAD`) before relying on them.
3. Consult Graphify before implementing: read `graphify-out/GRAPH_REPORT.md`, then use `graphify query "..."`,
   `graphify callers NAME` or `graphify tests NAME` to find the modules, dependencies and tests affected.
   The graph is a navigation aid, not proof: confirm against the source.
4. Stay within the phase or task the user asked for.

## After completing a task

1. Regenerate the graph if source code or architecture changed (`/graphify . --update`, or `graphify update .` for code
   only) and check it matches the final commit. Wording-only document changes don't need it.
   `graphify-out/` stays git-ignored.
2. Update the right document:
   - implementation or remediation work: `HANDOFF.md`
   - an independent audit: `AUDIT.md`
   - a phase started, finished or re-planned: `ROADMAP.md`
3. Record the full hash of the exact commit that was tested or audited. If later commits exist, say what they changed.
   Note any uncommitted changes that were present.

## Reporting rules

- **Developer self-testing is not independent verification.** The implementer reports its own checks in `HANDOFF.md`,
  labelled as self-testing. It never writes audit findings, approval or a readiness score for its own work.
- Only a reviewer that did not implement the work under review writes a verdict in `AUDIT.md`, stating who audited,
  which commit, and what was and wasn't checked.
- Never invent results. Write "not run", "not audited" or "unknown".
- **No secrets and no real candidate information** in any of these documents: no keys, tokens, `.env` values, real names,
  contact details, resume text or anything from `instance/`. Use synthetic examples only.
- Don't push, deploy or enable external AI unless the user asks.
