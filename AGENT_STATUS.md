# Shared development status

Check this file, the latest remote main, open PRs and local worktree status
before starting a task. This is a coordination note, not a live process monitor.
Use a separate branch for each writer. Record ownership, scope and next step
when changing assignments. Reconcile with main and run tests before merging.

| Owner | Scope | Last observed state on 2026-12-22 | Next step |
|---|---|---|---|
| OpenCode | v2 ingestion and its existing historical worktree | In progress at handoff | Finish the frozen v2 run and publish coverage on catalyst-data |
| Codex | strategy-v3-data-integrity | Separate opt-in replay implemented | Validate coverage before any production change |

Do not switch the running ingestion checkout, modify another agent's local edits,
or share writable checkpoint directories. Keep v2 and v3 result sets separate.
Use HANDOFF.md for replay instructions. No autonomous promotion to live scoring.
