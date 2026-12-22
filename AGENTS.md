# Standing instructions for coding agents (Codex, Claude Code)

The single source of permanent rules. `CLAUDE.md` only imports it. Keep status, results and history out of this file.

## What to read, and when

Read only what the task needs, and don't reread what is already in context.

| Source | Read it when |
|---|---|
| `HANDOFF.md`: latest implementation, results, limits, next steps | Continuing or checking recent work; every phase transition |
| `AUDIT.md`: latest audit, unresolved findings, evidence | Fixing or re-checking a finding (that finding only); touching security or privacy code (open findings); every phase transition |
| `ROADMAP.md`: phases and status | Scope or phase is in question; every phase transition |
| `README.md`: setup, configuration, checks, limits | On demand, by section (`grep -n '^#' README.md`) |
| `docs/matcher-integration.md`: engine contract | Changing engines, or what engines receive or return |
| `docs/audit-remediation.md`: history of earlier rounds | Only to learn why a past fix exists |

**Phase transition** = starting, finishing or re-planning a phase, a remediation round, or an audit. Then read `HANDOFF.md`,
`AUDIT.md` and `ROADMAP.md` in full, and compare the commits they name with `git rev-parse HEAD`; if they differ, check
`git log <commit>..HEAD` before relying on them. For a small task, start from the code.

`HANDOFF.md` and `AUDIT.md` are git-ignored and live only in the root of the **main checkout** (first entry of
`git worktree list`). Use those copies, never a second one. If one is missing, say so and recreate it from what can be verified.

## Finding code: Graphify

- Ask narrow questions first: `graphify def|callers|callees|tests NAME`, `graphify outline FILE`; `graphify query "..."` for how a
  feature spans files. Then read only the lines they point to. Don't read `graph.json`, and open `graphify-out/GRAPH_REPORT.md`
  only for an architecture overview.
- The graph is a navigation aid, not proof. Confirm against the source, and `grep` before concluding that nothing uses a name.
- After material code changes, once committed: `graphify update .` (code only, no model cost). Use `/graphify . --update` when
  documents changed in substance, at phase transitions. Skip it for wording-only edits. Check that `built_at_commit` in
  `graph.json` is the final commit. `graphify-out/` stays git-ignored.

## Writing code: smallest complete change

- Stay within the task or phase asked for. Name useful extras instead of building them.
- Reuse what exists: this codebase, then the standard library or platform, then an installed dependency. Add a dependency only
  when nothing else reasonably works.
- Prefer the simplest correct solution. No abstraction, option or "for later" code nobody asked for.
- Fix the root cause once, in shared code, after checking every caller. Finish the callers, tests and docs the change affects.
- Comment only the why. Mark a deliberate limit `shortcut: <limit>, <when to upgrade>`.
- Simple never means dropping input validation, error handling that prevents data loss, security, privacy, accessibility or tests.

## Testing

- New non-trivial logic and every bug fix get a test that fails without the change. Never weaken an assertion to make it pass.
- While working, run the affected tests. Before handing over a code change, run the full suite on Python 3.9 and 3.12, plus the
  browser smoke test and engine contract checks when pages or matching are affected (`README.md`, "Running the checks").
- Never invent results. Write "not run", "not audited" or "unknown".

## Security and privacy

- **No secrets and no real candidate information** in code, tests, logs or documents: no keys, tokens, `.env` values, real names,
  contact details, resume text or anything from `instance/`. Use synthetic data only.
- Don't push, deploy or enable external AI unless the user asks.

## Recording work

| Work done | Update |
|---|---|
| Implementation or remediation | `HANDOFF.md`: replace it with the latest work, don't append history; keep limits that still apply |
| Independent audit | `AUDIT.md`: carry over every finding still unresolved, with its evidence |
| Phase started, finished or re-planned | `ROADMAP.md` |

Record the full hash of the exact commit tested or audited, what any later commits changed, and any uncommitted changes.

**Developer self-testing is not independent verification.** The implementer reports its own checks in `HANDOFF.md`, labelled as
self-testing, and never writes audit findings, approval or a readiness score for its own work. Only a reviewer that did not
implement the work writes a verdict or closes a finding in `AUDIT.md`, stating who audited, which commit, and what was and
wasn't checked.
