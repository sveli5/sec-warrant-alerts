# V2 vs V3 historical integrity comparison · 2026-12-22

Source code `main` @ `258fb80`. V2 data: `historical-data` checkpoint `dcf06f5` (9,500 filings, 19 quarters).
V3: isolated replay checkpoint `v3_integrity_7_45` (copied into this directory). No production ranking change.

## Disposition of the 75 directional V2 rows

| Disposition | Count |
|---|---:|
| excluded:audit_error | 1 |
| excluded:no_unique_stock_symbol | 3 |
| excluded:non_cash_exchange | 3 |
| excluded:previously_disclosed | 5 |
| excluded:stale_date | 11 |
| excluded:undated_issuance | 13 |
| priced_both | 2 |
| priced_removed | 2 |
| ticker_corrected | 3 |
| unresolved_no_option_outcome | 32 |

All 75 rows were audited. Exclusions are V3 integrity findings, not deletions of V2 data:
the V2 checkpoint remains intact.

## Option outcomes (3-session ATM)

| Version | Marks | Observed | ATM3 trades | Win rate | Mean | Median |
|---|---:|---:|---:|---|---|---|
| v2 | 47 | 28 | 7 | 14.3% | -0.336 | -0.519 |
| v3 | 23 | 16 | 2 | 50.0% | 0.232 | 0.232 |

These are not comparable estimates: V3 has only two priced ATM3 trades and is an integrity replay, not a strategy evaluation.

## Named examples

| Accession | V2 ticker | V3 as-filed | V3 exclusion | V2 status | V3 status | V2 atm3 | V3 atm3 |
|---|---|---|---|---|---|---|---|
| 0000888491-22-000003 | OHI | OHI | undated_issuance | observed | — | — | — |
| 0000912242-24-000128 | MAC | MAC | previously_disclosed | observed | — | -70.7% | — |
| 0000947871-24-000984 | CHEF | CHEF | undated_issuance | observed | — | -34.9% | — |
| 0000950170-23-039107 | MTW | MTW | none | observed | observed | — | — |
| 0001104659-22-113967 | GPGI | CMPO | none | missing entry | unknown cap | — | — |
| 0001104659-25-036553 | GPN | GPN | undated_issuance | observed | — | -67.5% | — |
| 0001558370-24-013100 | HUT | HUT | non_cash_exchange | observed | — | — | — |
| 0001564590-22-004009 | CRNC | CRNC | none | observed | observed | — | — |
| 0001663577-26-000311 | SWRD | — | stale_date | observed | — | — | — |
| 0001764013-22-000139 | IMVT | IMVT | stale_date | observed | — | — | — |
| 0001928446-23-000033 | GRNT | GRNT | non_cash_exchange | observed | — | — | — |

## Limitations

- V3 marks cover only rows that survived the audit; 32 audited rows have no option outcome.
- The replay is a daily/EOD proxy. It cannot validate intraday execution.
- `audit_error` (1) and provider quote errors remain unresolved.
- The V3 checkpoints are not pushed to `historical-data`; this directory is the preserved copy.
- Not expectancy evidence. The sample is far too small and selected.
