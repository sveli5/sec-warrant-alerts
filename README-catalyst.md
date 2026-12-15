# Catalyst intelligence (pilot)

A separate scanner alongside the original warrant scanner. The original scheduled workflow is intentionally unchanged.

## Channels and sources

| Channel | Initial source coverage |
|---|---|
| warrant-alerts | EDGAR offering, EFFECT, registration and 8-K/6-K filings |
| material-events | Material 8-K/6-K agreements, acquisitions, terminations |
| earnings-guidance | New quantified revisions and unscheduled financial updates in filings/exhibits |
| financing-alerts | SEC debt/convertible financing, defaults and terms |
| sympathy-plays | Gemini's labeled second-order hypotheses, grounded in source evidence; human review needed |
| upcoming-catalysts | Explicit confirmed dates from filings (next 14 days); BLS calendar optional when accessible |
| fda-catalysts | SEC filings plus official Drugs@FDA approval records |
| macro-alerts | BLS public API observation changes, Fed monetary policy releases |
| government-contracts | SEC disclosures and USAspending large contract records matched conservatively to SEC issuer names |
| regulatory-alerts | Material SEC developments and Federal Register publications, FDA/Fed feeds |

## Setup and operation

- The repository's existing GEMINI_API_KEY and new SEC_USER_AGENT secret are used. Default model: gemini-3.5-flash-lite. SEC_USER_AGENT must include a genuine contact email, sent only to SEC hosts.
- Each channel requires an encrypted repository secret DISCORD_WEBHOOK_<CHANNEL_UPPER_SNAKE_CASE>.
- No credentials belong in source, logs, caches, or Discord.
- Actions → Catalyst Intelligence Scanner → Run workflow. **verify** confirms each configured webhook matches its expected channel and sends one clearly labeled test. **dry-run** evaluates the sources without sending messages. **live** enables posting.
- The scheduled 30-minute weekday scan is paused until the repository variable CATALYST_LIVE_ENABLED is set to true. Each scheduled run defaults to a maximum of 8 shortlisted events (four per request, at most two Gemini HTTP attempts). Actual allowed calls are gated by a best-effort 60-request Pacific-day budget: 40% before 11 AM Chicago time, 70% before 2 PM, full budget thereafter. Unused allowance carries into the later windows. Quota/429 errors pause AI analysis until the indicated cooldown, or midnight Pacific for a daily quota error. Other applications and manual dry-runs can consume project quota outside the live cache. Scheduled Actions may be delayed and use plan minutes and Gemini quota.
- Deterministic catalyst keyword filtering precedes AI; each source excerpt is at most 8,000 characters. Unknown or missing model result IDs are deferred, not misrouted. Routine filings may still be missed by the conservative filter. BLS data is checked hourly, FDA approvals and federal contracts every two hours, Federal Register hourly, and ticker mappings daily; cached records are considered between refreshes. Unit tests run on pull requests and manual launches, not every scheduled scan.
- The historical cache is best-effort; a lost cache or ambiguous network delivery may cause duplicates. A fresh run considers up to 24 hours of SEC/RSS events and up to 72 hours of federal award/regulatory records.
- Unit tests: python -m unittest -v test_catalyst_scanner.py

## Important limitations

This is an initial pilot, not a validated trading edge or a complete market-data terminal. No live options, quote, consensus, earnings-calendar, market cap, or borrow-fee service is connected. The score is a heuristic for research prioritization, not the chance of profit. Government awards are record start dates and aggregate award amounts, not necessarily new announcement times or incremental revenue; subsidiaries may be missed. SEC filing coverage is bounded by the feed window, event cap and text limits; some filings are missed. FDA records are submission status dates, not real-time press announcements; BLS data alerts compare observations after an initial baseline, not release timestamps. FDA calendar coverage is limited to reported dates, not a complete PDUFA calendar. Regulatory notices include proposals, not only final rules. External sources can block GitHub Actions runner IPs or change format. Validate actual sources and generated claims before trading. The existing warrant scanner keeps its existing schedule and channel until a deliberate cutover.

Official source docs: https://www.sec.gov/about/rss-feeds, https://www.fda.gov/about-fda/contact-fda/subscribe-podcasts-and-news-feeds, https://www.bls.gov/help/hlp_rss.htm, https://www.federalreserve.gov/feeds/feeds.htm, https://api.usaspending.gov/docs/intro-tutorial, https://www.federalregister.gov/developers/documentation/api/v1.


