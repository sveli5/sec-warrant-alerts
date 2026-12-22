# AGENTS.md

Binding working rules for this repository. They apply to every agent and to
every human-assisted session. When in doubt, stop and ask rather than guessing.

## Core Strategy Thesis & Guardrails

- **Thesis.** Public SEC filings disclose catalysts. The question under study is whether they produce exploitable directional price movement and positive options expectancy after realistic execution costs (HANDOFF §3.1).
- **Optimize expectancy, not win rate or volume.** A high win probability alone is insufficient; do not optimize for win rate or Discord alert count. The objective is positive out-of-sample expectancy after trading costs, and the trading edge is currently unproven (HANDOFF §5, §5.6, §5.11).
- **Research is not production.** Historical findings must not automatically modify production ranking; promotion requires shadow-mode evidence, not a backtest result (HANDOFF §3.1, §5.7).
- **Contract mechanics.** One contract, entry at the observed ask, exit at the observed bid, 100 multiplier, $1.30 round-trip modeled fee (HANDOFF §3.11).
- **DTE range.** Current strategy (v2_daily_7_45): 7-45 calendar days, with bucket preference 7-14, then 15-30, then 31-45. Within the earliest applicable bucket: standard monthlies before weeklies, then earliest expiration, then nearest strike, keeping only contracts that pass entry liquidity. The preserved v1 baseline was 7-14 days and earliest eligible expiration (HANDOFF §3.10, §5.2). Never select a contract using future exit-quote availability.
- **Entry spread.** Current v2 cap: 20% relative to midpoint (`MAX_SPREAD_PCT = .20`). The preserved v1 baseline was a 10% cap (HANDOFF §3.10, §5.2).
- **Record the spread.** The selected contract persists `bid`, `ask`, `spread` and `spread_pct` (the proposed dataset fields `entry_bid`, `entry_ask`, `entry_spread_pct`) alongside expiration, strike and side (HANDOFF §5.2).
- **Expirations.** Current v2 prefers standard monthly expirations (third Friday) over weeklies within the earliest DTE bucket, provided liquidity/spread checks pass. The v1 baseline took the earliest eligible expiration (HANDOFF §3.10, §5.2).
- **EOD proxy labeling.** Every observation must carry `execution_mode` (`intraday_0945` vs `eod_proxy`) and `quote_source` (HANDOFF §5.3).
- **EOD limits.** EOD closes may fill fixed-horizon marks only. They must **never** drive the 20% premium stop, never stand in for a 09:45 entry, and never be mixed with an intraday entry unlabelled (HANDOFF §5.3, §3.14).
- **Missing stays missing.** Never fabricate or impute option prices (no 0, prior close, underlying return, delta estimate, or midpoint-as-executable). Unavailable observations keep a machine-readable `missing_reason` (HANDOFF §3.13, §5.3).
- **catalyst-data branch.** Research outputs belong under `catalyst-data/research/` on the `catalyst-data` branch only, never on `main`, `historical-data`, or the working-tree root (§2; HANDOFF §1.6).
- **marks.json is authoritative.** Append-only through `backtest.py`; never hand-edit, delete, truncate, regenerate or overwrite it. Corrections require a versioned migration (§3).
- **Do not mix datasets.** Forward research data and historical backtest data stay separate; merging requires an explicit schema mapping and a documented version (§2; HANDOFF §1.6).

## 1. Continuity: HANDOFF.md is the source of context

- Read `HANDOFF.md` before starting any task. It maps the architecture, data
  schemas, workflows, and pending work, and it marks unverified claims.
- Update `HANDOFF.md` in the **same** change whenever you alter architecture,
  file layout, data schemas, workflows, strategy rules, secrets/variables, or
  the pending-task list. Remove or re-scope items you completed.
- Never promote an `UNVERIFIED` claim to fact without checking the source.
  Keep uncertainty explicit.
- Do not silently change historical research semantics. If a rule change
  affects prior observations, version it and say so.

## 2. Research outputs

- All research artifacts belong under `catalyst-data/research/` on the
  `catalyst-data` branch. Do not write research output to `main`, to
  `historical-data`, or to the working tree's root.
- `historical-data/results/` holds historical backtest checkpoints. Do not mix
  the two datasets or assume their schemas match.
- Never merge forward research data and historical data without an explicit
  schema mapping and a documented version.

## 3. marks.json is authoritative

- `marks.json` (under the historical results directory, and any copy on the
  `historical-data` branch) is the authoritative record of market
  observations.
- Never hand-edit, delete, truncate, regenerate, or overwrite it. Only the
  production pipeline (`backtest.py`) may append to it.
- If a correction is required, stop and ask. Use a versioned migration that
  preserves the original values; never rewrite history in place.

## 4. Tests gate every commit, PR, and merge

- 100% of the test suite must pass before any commit, pull request, or merge.
  Zero failures, zero errors.
- Run the suite with the repository's runner:

  ```sh
  python3 -m unittest discover -q
  ```

  Confirm it ends in `OK`. A skipped test must be a pre-existing,
  platform-conditional skip, not a way to hide a failure.
- Do not bypass the gate: no `--no-verify`, no deleting or weakening tests, no
  `xfail`/`skip` just to get green. Fix the cause.
- Do not merge with failing or pending required checks.

## 5. Hard blocks

- **Never commit secrets.** `.env`, `.env.*`, key files, tokens, and
  credentials are forbidden in commits and PRs. Reference secrets through
  environment variables (for example `{env:NAME}`), and keep them out of logs,
  reports, and research artifacts.
- **Never force-push `main`.** No `git push --force`, `-f`,
  `--force-with-lease`, or history rewrites on `main` or any shared branch.

## 6. Standard workflow

1. Read `AGENT_STATUS.md`, `HANDOFF.md` and the relevant source. Check open PRs and coordinate changes in separate worktrees.
2. Create a feature branch from `main`.
3. Make the smallest correct change, with tests.
4. Run the full suite and confirm `OK`.
5. Commit with a specific message; open a PR with `gh`.
6. Wait for green checks and review, then merge.
7. Update `HANDOFF.md` as part of the same PR.

## 7. Definition of done

- The change works and the full suite passes.
- New behavior has regression tests.
- `HANDOFF.md` reflects the new state.
- No secrets, no force-push, no unprotected edits to `marks.json`.
