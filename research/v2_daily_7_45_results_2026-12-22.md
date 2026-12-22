# v2_daily_7_45 backtest results · 2026-12-22

Code `main` @ `23f4380` · `historical-data` worktree (local ingestion) · strategy `v2_daily_7_45`.
Daily/EOD snapshots only; no minute-level provider. Returns are net of the $1.30 round trip.

## Coverage

| Item | Value |
|---|---:|
| Quarter files finished | 19 / 19 available |
| Filings read | 9,500 / 10,000 (2026Q4 is the current quarter) |
| Marks | 47 (46 v2, 1 legacy v1) |
| Observed | 27 |

## Funnel

| Stage | Count |
|---|---:|
| Total filings scanned | 9,500 |
| Directional decisions | 75 |
| Matched options (ATM contracts selected) | 8 |
| Matched options (OTM contracts selected) | 5 |
| Spread-rejected | not instrumented |
| rejected_truncated_query | 0 |
| Final priced trades (ATM, 3 sessions) | 7 |
| Final priced trades (OTM, 3 sessions) | 3 |

## Execution split (ATM, 3 sessions)

| Mode | Observations | Trades | Win rate | Avg return | Median return |
|---|---:|---:|---|---|---|
| intraday_0945 | 0 | 0 | n/a | n/a | n/a |
| eod_proxy | 27 | 7 | 14% | -33.56% | -51.95% |

## Performance by DTE bucket (ATM, 3 sessions)

| dte_bucket | Trades | Win rate | Avg return | Median return |
|---|---:|---|---|---|
| 07_14 | 2 | 0% | -45.54% | -45.54% |
| 15_30 | 3 | 33% | -7.05% | -23.29% |
| 31_45 | 2 | 0% | -61.32% | -61.32% |

## Performance by DTE bucket (OTM, 3 sessions)

| dte_bucket | Trades | Win rate | Avg return | Median return |
|---|---:|---|---|---|
| 07_14 | 0 | n/a | n/a | n/a |
| 15_30 | 2 | 50% | +28.08% | +28.08% |
| 31_45 | 1 | 0% | -77.17% | -77.17% |

## Performance by catalyst group (ATM, 3 sessions)

| Catalyst group | Trades | Win rate | Avg return | Median return |
|---|---:|---|---|---|
| guidance_text bullish | 4 | 25% | -15.43% | -37.62% |
| shares bearish | 3 | 0% | -57.72% | -67.53% |

## Performance by filing type (ATM, 3 sessions)

| Form | Trades | Win rate | Avg return | Median return |
|---|---:|---|---|---|
| 8-K | 7 | 14% | -33.56% | -51.95% |

## Limitations

- 9,500 sampled filings, 75 directional decisions and 7 priced ATM trades: far too few for expectancy conclusions.
- All trades use end-of-day proxy quotes; no intraday minute data exists.
- Spread rejections are not counted, so liquidity losses are invisible in the funnel.
- One legacy v1 mark is excluded from the v2 statistics.
- No automated promotion: this does not change production ranking.
