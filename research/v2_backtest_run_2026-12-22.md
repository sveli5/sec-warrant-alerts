# v2_daily_7_45 backtest run · 2026-12-22

**Status: BLOCKED · no v2 option results produced.**

This file records an attempted run, not performance results. No option return,
win rate or expectancy is reported because none was observed.

## Provenance

| Item | Value |
|---|---|
| Code | `main` @ `258fb80` (PR #8 merged) |
| Historical dataset | `historical-data` @ `d078404` |
| Research branch base | `catalyst-data` @ `477cafb` |
| Strategy | `v2_daily_7_45` (`study.choose`, 7–45 DTE, 20% spread) |
| Runtime | Python 3.12.10 · exchange-calendars 4.11 |

## Dataset coverage

The requested "2022–2026 SEC filings dataset" does not exist on the
`historical-data` branch. It currently contains only `2022Q1.json`:

| Item | Count |
|---|---|
| Manifest filings (2022Q1) | 500 |
| Filings ingested / read | 100 |
| Quarter finished | No |
| Quarter files present | 1 (`2022Q1.json`) |

## Environment blockers

Market and filing retrieval failed from this environment, so no v2 contract
could be selected or re-priced:

| Attempt | Result |
|---|---|
| DoltHub stocks query (`prices.daily("stocks", ["AAPL"], "2024-06-12")`) | `URLError: [SSL: CERTIFICATE_VERIFY_FAILED]` |
| SEC EDGAR master index (with a truthful repo user-agent) | HTTP 403 |
| `SEC_USER_AGENT` | Not set in this environment |
| `exchange_calendars` | Installed (4.11) during this run |

No `SEC_USER_AGENT` credential was available, and neither provider was
reachable. Per the repository rules, missing quotes are left missing rather
than imputed.

## Funnel metrics

| Stage | Count | Note |
|---|---:|---|
| Total filings scanned | 100 | of 500 in the 2022Q1 manifest |
| Matched options (chain returned) | 1 mark / 20 chain rows | 9 + 5 + 6 rows over 3 dates |
| Spread-rejected | n/a | v1 marks do not record rejections |
| rejected_truncated_query | 0 recorded | field did not exist in v1 marks |
| Final priced trades | 0 | no `atm*` / `otm*` returns |

## Execution split

| Mode | Observations | Option outcomes | Win rate |
|---|---:|---:|---|
| Intraday (minute) | 0 | 0 | n/a |
| `eod_proxy` | 1 legacy mark (no `execution_mode` field) | 0 | n/a |

## Performance by DTE bucket

| dte_bucket | Trades | Win rate | Avg return | Median return |
|---|---:|---|---|---|
| 07_14 | 0 | n/a | n/a | n/a |
| 15_30 | 0 | n/a | n/a | n/a |
| 31_45 | 0 | n/a | n/a | n/a |

## Performance by catalyst / filing type

| Type | Directional filings | Trades | Win rate | Avg return | Median return |
|---|---:|---:|---|---|---|
| 8-K | 3 | 0 | n/a | n/a | n/a |
| 10-Q | 0 | 0 | n/a | n/a | n/a |

All 3 directional filings have no assigned `group` in the stored rows, and
none produced a priced option outcome.

## What is reproducible locally

The single existing mark (`0001564590-22-004009`) has entry `43.61`, market cap
`$2.45B`, and directional stock returns of `-5.00%` (1 session), `-1.97%`
(3 sessions) and `+1.58%` (5 sessions). Its option chain was returned but no
contract cleared selection, so it contributes no option statistics.

## Next steps to unblock

1. Provide `SEC_USER_AGENT` and network access to SEC EDGAR and DoltHub.
2. Run the ingestion long enough to populate 2022–2026 (100 filings per batch).
3. Re-run this study under `v2_daily_7_45`, then regenerate this report with
   real funnel counters and per-bucket results.

Do not treat this file as evidence of positive or negative expectancy.
