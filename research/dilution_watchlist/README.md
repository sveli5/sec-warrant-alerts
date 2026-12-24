# Dilution Proximity Watchlist — forward research

Research-only proactive screen appended to the daily pre-market Discord webhook
on `main` (PR #14). Scores, runway, shelf capacity, and stage estimates are
deterministic heuristics and are **not** probabilities or a trade signal. This
dataset is separate from `historical-data` and is never merged with
`marks.json`.

## Files

- `snapshots.json` — immutable point-in-time observations (one per CIK per UTC
  day) with ticker, CIK, market cap, price, score/components, runway,
  registration stage, filing IDs, reasons, freshness, missing flags, and
  detection type.
- `outcomes.json` — resolved forward outcomes (populated as snapshots age and
  post-snapshot SEC filings/market bars become available).
- `latest.json` — latest scored candidate records from the live dry run.
- `metadata.json` — export counts/version.

## Live dry run (2026-12-23/24 UTC, no Discord post)

213 SEC feed events -> 178 feed CIKs -> 60 profiles selected (47 relevant) ->
19 evaluated/stored -> 2 eligible/displayed -> 15 snapshots -> 0 outcomes
(all snapshots fresh <12h). No feed, market, or history errors. Runtime ~269s.

Displayed (research-only, heuristic):

1. SWRD — HOT / IMMINENT (87/100) [ALREADY ANNOUNCED] — MCap $527.6M,
   estimated runway 2.1 mo, S-1 pending effectiveness, recent 8-K
   public-equity financing and resale prospectus.
2. ETH — HOT / IMMINENT (82.5/100) [PREDICTIVE] — MCap $1.40B, estimated
   runway 0.0 mo from stale financials (flagged; penalty applied), S-3/A
   pending effectiveness, prior S-3ASR auto-effective.

Incomplete names (missing market cap/financials/document text) were retained
with machine-readable missing reasons, not dropped.

## Future evaluation

After accumulating forward snapshots, evaluate predictive candidates
separately from already-announced detections: qualifying primary equity
offering hit rates at 7/14/30 days, lead time, financing type/size,
size-to-market-cap, and descriptive underlying stock returns at 1/3/5 trading
days. Do not infer options trading expectancy from stock returns alone.
