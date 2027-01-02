# Historical SEC study

1,300 / 10,000 sampled filings attempted.
ambiguous 2 · duplicate 1 · intraday 1 · missing entry 2 · no direction 1284 · observed 4 · period boundary 1 · read 1300 · unknown cap 1 · unmapped 4

Daily snapshots only. Primary test = three-session ATM return after spread and modeled fees.
Stock results are directional and include stocks without option quotes. No live ranking changes.

| Period | Setup | Series | Priced / eligible | Positive | Mean | Median |
|---|---|---|---:|---:|---:|---:|
| discovery | guidance_text bearish · v1_daily_7_14 | atm3 | 0/1 | — | — | — |
| discovery | guidance_text bearish · v1_daily_7_14 | atm1 | 0/1 | — | — | — |
| discovery | guidance_text bearish · v1_daily_7_14 | atm5 | 0/1 | — | — | — |
| discovery | guidance_text bearish · v1_daily_7_14 | otm3 | 0/1 | — | — | — |
| discovery | guidance_text bearish · v1_daily_7_14 | otm1 | 0/1 | — | — | — |
| discovery | guidance_text bearish · v1_daily_7_14 | otm5 | 0/1 | — | — | — |
| discovery | guidance_text bearish · v1_daily_7_14 | stock3 | 1/1 | 0.0% | -1.97% | -1.97% |
| discovery | guidance_text bearish · v1_daily_7_14 | stock1 | 1/1 | 0.0% | -5.00% | -5.00% |
| discovery | guidance_text bearish · v1_daily_7_14 | stock5 | 1/1 | 100.0% | +1.58% | +1.58% |
| discovery | guidance_text bearish · v1_daily_7_14 | market3 | 1/1 | 0.0% | -1.51% | -1.51% |
| discovery | guidance_text bearish · v1_daily_7_14 | market1 | 1/1 | 0.0% | -4.18% | -4.18% |
| discovery | guidance_text bearish · v1_daily_7_14 | market5 | 1/1 | 0.0% | -0.26% | -0.26% |
| discovery | guidance_text bearish · v1_daily_7_14 | sector3 | 0/1 | — | — | — |
| discovery | guidance_text bearish · v1_daily_7_14 | sector1 | 0/1 | — | — | — |
| discovery | guidance_text bearish · v1_daily_7_14 | sector5 | 0/1 | — | — | — |
| discovery | guidance_text bullish · v2_daily_7_45 | atm3 | 0/1 | — | — | — |
| discovery | guidance_text bullish · v2_daily_7_45 | atm1 | 0/1 | — | — | — |
| discovery | guidance_text bullish · v2_daily_7_45 | atm5 | 0/1 | — | — | — |
| discovery | guidance_text bullish · v2_daily_7_45 | otm3 | 0/1 | — | — | — |
| discovery | guidance_text bullish · v2_daily_7_45 | otm1 | 0/1 | — | — | — |
| discovery | guidance_text bullish · v2_daily_7_45 | otm5 | 0/1 | — | — | — |
| discovery | guidance_text bullish · v2_daily_7_45 | stock3 | 1/1 | 0.0% | -2.18% | -2.18% |
| discovery | guidance_text bullish · v2_daily_7_45 | stock1 | 1/1 | 0.0% | -5.67% | -5.67% |
| discovery | guidance_text bullish · v2_daily_7_45 | stock5 | 1/1 | 0.0% | -4.58% | -4.58% |
| discovery | guidance_text bullish · v2_daily_7_45 | market3 | 1/1 | 0.0% | -1.49% | -1.49% |
| discovery | guidance_text bullish · v2_daily_7_45 | market1 | 1/1 | 0.0% | -5.00% | -5.00% |
| discovery | guidance_text bullish · v2_daily_7_45 | market5 | 1/1 | 0.0% | -3.28% | -3.28% |
| discovery | guidance_text bullish · v2_daily_7_45 | sector3 | 0/1 | — | — | — |
| discovery | guidance_text bullish · v2_daily_7_45 | sector1 | 0/1 | — | — | — |
| discovery | guidance_text bullish · v2_daily_7_45 | sector5 | 0/1 | — | — | — |
| discovery | shares bearish · v2_daily_7_45 | atm3 | 0/2 | — | — | — |
| discovery | shares bearish · v2_daily_7_45 | atm1 | 0/2 | — | — | — |
| discovery | shares bearish · v2_daily_7_45 | atm5 | 0/2 | — | — | — |
| discovery | shares bearish · v2_daily_7_45 | otm3 | 0/2 | — | — | — |
| discovery | shares bearish · v2_daily_7_45 | otm1 | 0/2 | — | — | — |
| discovery | shares bearish · v2_daily_7_45 | otm5 | 0/2 | — | — | — |
| discovery | shares bearish · v2_daily_7_45 | stock3 | 2/2 | 50.0% | +1.00% | +1.00% |
| discovery | shares bearish · v2_daily_7_45 | stock1 | 2/2 | 0.0% | -1.96% | -1.96% |
| discovery | shares bearish · v2_daily_7_45 | stock5 | 2/2 | 100.0% | +1.70% | +1.70% |
| discovery | shares bearish · v2_daily_7_45 | market3 | 2/2 | 50.0% | +0.71% | +0.71% |
| discovery | shares bearish · v2_daily_7_45 | market1 | 2/2 | 50.0% | -1.67% | -1.67% |
| discovery | shares bearish · v2_daily_7_45 | market5 | 2/2 | 50.0% | +1.08% | +1.08% |
| discovery | shares bearish · v2_daily_7_45 | sector3 | 0/2 | — | — | — |
| discovery | shares bearish · v2_daily_7_45 | sector1 | 0/2 | — | — | — |
| discovery | shares bearish · v2_daily_7_45 | sector5 | 0/2 | — | — | — |

No automated promotion. Missing quotes, ticker changes, splits and repeated disclosures can bias estimates.

## Primary test by distinct issuer

Each issuer has equal weight. Approximate 95% intervals ignore common market shocks.
Discovery covers 2022–24, validation 2025, holdout 2026. No live score updates.
