# Shared development status

Check this file, the latest remote main, open PRs and local worktree status
before starting a task. This is a coordination note, not a live process monitor.
Use a separate branch for each writer. Record ownership, scope and next step
when changing assignments. Reconcile with main and run tests before merging.

| Owner | Scope | Last observed state on 2026-12-22 | Next step |
|---|---|---|---|
| OpenCode | V3 integrity validation + V4 catalyst reaction research | V2 dataset secured at checkpoint/v2-9500-2026-12-22 (9,500 filings, 19 quarters, SHA-256 verified). V3 replay running in an isolated worktree. Historical-data left untouched at 089d806 (no content conflict). | Collect V3 audit results, then taxonomy/materiality/reaction study |
| Codex | strategy-v3-data-integrity | Separate opt-in replay implemented | Validate coverage before any production change |
| OpenCode | dilution-proximity-watchlist | Research-only watchlist implemented on branch `dilution-proximity-watchlist`; appended to daily scanner webhook with failure isolation and `.catalyst-state` cache; 140 unittest tests OK; final live dry run displayed 2/19 evaluated with 15 snapshots and no feed/market errors (HANDOFF) | Open PR, merge after green checks, publish research export on `catalyst-data`, accumulate forward snapshots, evaluate predictive value |

Do not switch the running ingestion checkout, modify another agent's local edits,
or share writable checkpoint directories. Keep v2 and v3 result sets separate.
Use HANDOFF.md for replay instructions. No autonomous promotion to live scoring.
