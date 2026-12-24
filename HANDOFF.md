# HANDOFF.md

# SEC Warrant Alerts — Catalyst Intelligence & Options Backtesting

Repository: https://github.com/sveli5/sec-warrant-alerts
Owner: sveli5
Last known deployment: December 21, 2026
Last known merged PR: #13
Last known main commit (watchlist feature base): c1a39b2
Phase 1 base on main: 23f4380
Runtime: Python 3.11
Infrastructure: GitHub Actions, GitHub data branches, Discord webhooks

## Phase 1 · Historical integrity replay · 2026-12-22

Read AGENT_STATUS.md before switching branches. OpenCode owns its local v2
ingestion and uncommitted files. Keep its historical worktree untouched.
This section supersedes earlier plans for the covered diagnostics.

- Default `python3 backtest.py` retains v2 selection and sampling. It now keeps
  new quote errors and truncation flags even when stock data was observed.
  An error from an earlier attempt clears on successful retry. No backfill
  or correction of existing marks is performed.
- To run v3, use a separate checkout of this code with a **private copy of
  frozen quarter JSONs** under history/results in a separate historical-data
  worktree. An unfetched local v2 sample may differ from origin. Set
  SEC_USER_AGENT in the environment, install the existing calendar dependencies
  and use a trusted CA bundle. Run `python3 -u backtest.py --integrity`.
  Never use the active ingestion worktree as the destination.
- The replay reads the existing sample and checks up to ten new directional
  filings per invocation. Rerun until no audit_pending or retryable entries
  remain. Audit and price requests allow three attempts. The replay does
  not sample more filings. Progress goes to stdout. Versioned checkpoints
  under history/results/v3_integrity_7_45 contain audit.json, decisions.json
  and marks.json. Publish final research only under catalyst-data/research/
  on catalyst-data. Keep forward data separate.
- integrity.audit uses the contemporaneous filing cover's unique common
  equity symbol. Ambiguous or unsupported rows abstain. There is no current
  ticker fallback. It checks the extracted evidence for local prior-disclosure,
  exchange, and date cues and requires explicit dating for share issuances.
  Dates before the preceding weekday or after acceptance are excluded.
  The 90-day sample duplicate check remains. Absence of a cue cannot prove
  novelty outside the sampled filings. Ticker changes during a position,
  splits, nonstandard cover tables, holiday gaps and incomplete text remain risks.
- v3_integrity_7_45 keeps v2 expiration ordering and 20% spread cap. ATM
  requires absolute strike distance within 2.5% of entry spot. OTM stays
  strictly out of the money through 5%. Both use entry information only.
  The optional minute evaluator honors a supplied v3 strategy_version.
  The automatic daily scanner, scheduled v2 study and Discord thresholds
  have not switched to v3.
- historical_marks.load_market queries DoltHub post-no-preference/stocks
  (ohlcv) and post-no-preference/options (option_chain). A 5,000-row response
  is rejected as potentially truncated. v3 selection records rows, side_dte,
  near, quoted and wide counts when nonzero. missing_reason is keyed by style,
  style plus horizon, market or options. coverage distinguishes entry_rows,
  no_entry_side_dte, symbol_absent, date_absent and probe errors. A date probe
  checks for any row in this provider, not exchange-wide listing status.
  Probes cannot generate fills. Diagnostics can overlap and must not be summed
  as mutually exclusive funnel stages. Missing outcomes stay unpriced.
- Validate the final priced sample independently. Correcting a ticker cannot
  recover a missing market date. A partial run cannot establish profitability.

## Dilution Proximity Watchlist · 2026-12-23

Research-only proactive screen appended to the existing daily pre-market
Discord webhook. It does not change live T1/T2/T3 alert selection, scoring, or
formatting. Deterministic scores are unvalidated heuristics, not probabilities
or a trade signal.

### Files and workflows

- `dilution_watchlist.py` — discovery, SEC/XBRL analysis, deterministic score,
  Discord embed, point-in-time store, outcome resolver, CLI, and research
  export. It reuses `catalyst_scanner.fetch`/`Page`/`sec_events` and
  `prices.query`; it makes no Gemini/LLM calls and adds no dependencies.
- `scanner.py` — existing pre-market scan is unchanged. `send_discord` now
  accepts optional `embeds`; `watchlist_embeds_safe()` catches all watchlist
  failures and returns `[]` so live alerts always send. The daily webhook still
  posts one payload even when there are no new live alerts, now appending the
  watchlist embed. If Discord rejects the embed, the content alert is retried
  without embeds.
- `.github/workflows/morning_scan.yml` — passes `SEC_USER_AGENT` to
  `scanner.py`, restores/saves `.catalyst-state` cache under prefix
  `dilution-watchlist-v1-`, and has a separate failure-isolated
  `archive-watchlist` job that exports snapshots/outcomes to
  `research/dilution_watchlist/` on `catalyst-data` only.
- `test_dilution_watchlist.py` — unittest coverage (run without pytest via
  `python3 -m unittest discover -q`; full suite 140 tests OK as of this
  change).
- `.gitignore` — ignores runtime `.catalyst-state/`.

Default persistent store: `.catalyst-state/dilution_watchlist.json`
(override with `DILUTION_WATCHLIST_FILE` or `--store`). Runtime state never
goes on `catalyst-data`; only exported point-in-time research does.

### Screening rules (`DEFAULT_CONFIG`)

- Default minimum market cap `$500M` (`DILUTION_WATCHLIST_MIN_MARKET_CAP`,
  `--min-market-cap`). Watchlist-only; live alerts are unaffected.
- Estimated cash runway below `9` months (`DILUTION_WATCHLIST_MAX_RUNWAY_MONTHS`,
  `--max-runway-months`). Runway = unrestricted cash + liquid short-term
  investments / average monthly operating cash burn. It prefers the latest two
  standalone fiscal quarters, derives standalone quarters from YTD differences,
  handles alternative XBRL tags, amendments and fiscal-year starts without
  mixing years, never double-counts overlapping cash/investment tags, and
  classifies positive OCF separately (not as burn). Reliable post-balance-sheet
  gross proceeds from priced/completed primary offerings are added with source
  and date; announced-only, "up to", debt, and ambiguous figures are excluded.
  Missing values remain missing with machine-readable reasons; incomplete
  companies are flagged and retained rather than permanently excluded.
- Registration intelligence parses S-1/S-1/A/S-3/S-3/A/S-3ASR/S-3ASR/A,
  EFFECT, RW, 424B variants and financing 8-Ks. EFFECT is matched to a
  registration strictly by SEC file number; S-3ASR is marked auto-effective on
  filing; withdrawals, expiry estimates, likely exhaustion from reliable
  offering sizes, amendments, primary vs resale, ATM/registered direct/equity
  line/convertible/warrant/public equity/private placement, and announced vs
  priced/completed stages are tracked with uncertainty fields. Recent resale
  only prospectuses are distinguished from primary new-share dilution.
- Existing 8-K debt-only financings and debt-only 424B2 prospectuses are
  excluded after document inspection. At least one active/pending equity
  registration or recent non-debt financing/prospectus filing is required for
  watchlist eligibility, alongside market cap, runway, and score thresholds.

### Score (0–100, configurable weights)

Components: financial urgency 30, financing capacity 25, financing intent 35,
market conditions 10. Each component scales linearly if weights change.
Correlated signals (e.g. offering 424B5 plus financing 8-K plus related shelf)
are grouped/limited rather than added without bound. Bands: `HOT / IMMINENT`
80–100, `WARMING UP` 50–79, `ON RADAR` 25–49, `LOW PRIORITY` 0–24. Output
includes component points/factors and a deterministic `next_trigger`.
Candidates are labelled `PREDICTIVE` (pre-announcement setup) or
`ALREADY ANNOUNCED` (recent offering/financing filing); both remain separable
in the store/export.

### Discovery, caching, and efficiency

- Discovers CIKs from recent SEC current-filing Atom feeds (`S-1/S-3/424B/
  EFFECT/RW/8-K` forms) over `discovery_hours=96`; no whole-market financial
  scan. A cheap `dei:EntityCommonStockSharesOutstanding` companyconcept check
  pre-filters small caps before larger calls; rough below-half-cap names are
  skipped.
- Persistent store caches submissions (12h), shares (7d), companyfacts (7d or
  when a new 10-K/10-Q appears), parsed document metadata (14d, not full text),
  market closes (12h), sparse market history, and snapshots/outcomes.
  Third-party JSON cache stores only trimmed submissions fields and parsed text
  metadata. Existing non-feed candidates are carried forward and refreshed
  every 72h (`existing_refresh_hours`) rather than fetched daily; new filings
  re-enter through the feeds immediately. A bounded discovery backlog keeps
  deferred CIKs for up to 14 days (`backlog_max_age_days`) and processes up to
  60 profiles per run (`max_profiles_per_run`), rotating transient failures by
  attempt count.
- Bounded per-run budgets: `max_companyfacts_per_run=35`,
  `max_doc_inspections=40`, `max_runtime_seconds=540`, and a submission
  circuit breaker after 5 consecutive errors. Deferred financial/data requests
  stay flagged `financials_pending` for the next run. Market closes/history and
  outcome bars use batched exact-date queries (avoiding DoltHub range-scan
  timeouts) with graceful stale-cache/no-data degradation; market failures never
  block the run or live alerts.
- Snapshot outcome tracking skips snapshots younger than 12h, processes pending
  snapshots incrementally, and uses events strictly after the snapshot
  timestamp (same-day date-only filings ignored conservatively). Tracks
  qualifying primary equity offerings within 7/14/30 days, lead time, financing
  type/size and size-to-market-cap (when available), plus underlying stock
  returns at 1/3/5 trading days using only daily closes whose session close is
  strictly after the snapshot timestamp and entry price date (even when the
  snapshot price is stale). A no-offering final decision requires submissions
  fetched after the window closed. Returns are descriptive only; no options
  expectancy claim is made.

### Discord embed

One embed appended to the daily scanner payload; all candidates sorted by
score and deduped by ticker. Displays up to 10 eligible candidates with
ticker, market cap, score/status, predictive/already-announced flag, runway,
registration stage, top factors, next trigger, and SEC links. Enforces content
≤2,000 chars, field name/value limits, ≤25 fields, description ≤4,096 chars,
and ≤6,000 aggregate embed chars; lower-priority entries are trimmed (compact
form first, then dropped) and never padded with ineligible/low-quality names.
If there are no eligible candidates, the embed says so explicitly.

### Final real-data dry run (2026-12-23/24 UTC, no Discord post)

Dry run against live SEC feeds and DoltHub with a fresh store:
213 feed events, 178 feed CIKs, 60 profiles selected (47 relevant profiles),
118 deferred to backlog, 19 candidates evaluated/stored, 2 eligible/displayed,
15 point-in-time snapshots, 0 outcome records (all snapshots fresh <12h).
No feed, market, or history errors. Pending evaluation budget: 23/35
companyfacts requests and 40 document inspections used. Runtime ~269s total
(discovery 17.3s, submissions 32.0s, market latest 104.9s, profile evaluation
71.0s, market history 44.4s) within the 540s budget.

Example output (embed 1,478 chars / 2 fields): SWRD — HOT / IMMINENT (87/100)
[ALREADY ANNOUNCED], MCap $527.6M, runway 2.1 mo, S-1 pending, 8-K
public_equity factor; ETH — HOT / IMMINENT (82.5/100) [PREDICTIVE], MCap
$1.40B, estimated runway 0.0 mo (stale financials flagged), S-3/A pending.
Both have SEC links and next triggers. Other stored names were ineligible due
to high runway, positive OCF, or missing market cap; incomplete names (e.g.
EVOH, RACC, AVAC) were retained with missing reasons instead of dropped.

### Known limitations / next evaluation

- Scores, runway, shelf capacity, expiry/exhaustion estimates and financing
  stage are heuristic/text-derived and unvalidated. Shelf capacity is only
  populated when reliably stated; many effective shelves show "capacity
  unknown".
- SEC text parsing is deterministic keyword/context based; unusual filings,
  exhibits, foreign issuers, multi-class shares, fiscal calendars and amended
  documents may require review and appear as uncertainty/missing flags.
- DoltHub coverage/timing can be stale or unavailable; missing prices/history
  are flagged and can make a candidate ineligible for display rather than
  imputed.
- Production promotion is not warranted. After accumulating forward snapshots
  on `catalyst-data`, evaluate predictive (pre-announcement) candidates
  separately from already-announced detections: offering hit rates at 7/14/30
  days, lead time, size-to-market-cap, and descriptive 1/3/5-day stock returns,
  eventually with a proper event study; do not infer options expectancy from
  stock returns alone.

Documentation accuracy

This handoff is reconstructed from the preceding development session without
a fresh repository inspection. Confirmed implementation details are identified
below. Exact filenames, schemas, API parameters, or function names that were
not retained in the session are explicitly marked UNVERIFIED. Do not treat
those entries as a complete repository inventory.

---

# 1. REPOSITORY MAP

## 1.1 Branch architecture

| Branch | Purpose |
|---|---|
| main | Production scanner, research code, backtesting, workflows and tests |
| catalyst-data | Persistent live catalyst research and signal tracking |
| historical-data | Independent historical backtest observations and results |
| research | Standalone branch existence UNVERIFIED |

The previously accessed GitHub location was:

https://github.com/sveli5/sec-warrant-alerts/tree/catalyst-data/research

This identifies `research/` as a directory on the `catalyst-data` branch.
It does not establish that a separate branch named `research` exists.

Keep historical research independent from production scanner state.

## 1.2 Main branch — confirmed relevant files

### catalyst_scanner.py

Production SEC catalyst scanner.

Responsibilities:

- Discover fresh SEC filings.
- Inspect filing indexes, primary documents and selected exhibits.
- Extract potential catalysts.
- Map SEC company identifiers to listed ticker symbols.
- Prioritize candidates within the available processing budget.
- Request Gemini analysis for selected candidates.
- Apply deterministic and AI-assisted scoring.
- Send qualifying alerts to Discord.
- Maintain scanner state and research observations.

Known interfaces:

    fetch(...)
    Page(...)
    filing_documents(...)
    ticker_maps(...)
    safe_error(...)

Known usage:

    page = c.Page(c.fetch(row["url"]).decode("utf8", "replace"))

    body = c.filing_documents(
        row["url"],
        page,
        exhibits_only=row["form"] == "10-Q"
    )

    mapping = c.ticker_maps()[0]

The complete production scoring function names and scoring weights require
source verification.

### magnitude.py

Deterministic numeric catalyst extraction and materiality enrichment.

Responsibilities:

- Extract quantified financing and corporate events.
- Extract share issuance quantities.
- Extract contract amounts.
- Extract debt principal amounts.
- Extract comparable guidance revisions.
- Retrieve historical SEC company facts.
- Compare extracted amounts against previously available financial baselines.

Confirmed interfaces:

    extract(body)
    facts_for(cik, fetch)
    enrich(extracted, facts, filing_date)
    baseline(facts, metric, filing_date)

Known usage:

    extracted = magnitude.extract(body)
    facts = magnitude.facts_for(row["cik"], c.fetch)
    magnitude.enrich(extracted, facts, stamp.date())
    shares = magnitude.baseline(facts, "shares", stamp.date())

### study.py

Shared research utilities and option-selection logic.

Responsibilities include:

- Trading-calendar handling.
- Symbol validation.
- Option contract selection.
- Research observation calculations.

Confirmed interfaces and constants:

    choose(chain, spot, side, entry, version="v2_daily_7_45")
    NY
    SYMBOL

The historical backtest delegates final option selection to `study.choose()`.

This is the primary location to inspect before changing DTE, expiry,
spread or strike-selection rules.

### prices.py

Historical market-data access layer.

Responsibilities:

- Query public historical market databases.
- Retrieve daily option-chain snapshots.
- Retrieve market observations used by the research pipeline.
- Detect oversized result sets.

Confirmed provider base URL:

    https://www.dolthub.com/api/v1alpha1/post-no-preference/{db}/master?

Confirmed SQL projection:

    SELECT act_symbol, date, expiration, strike, call_put, bid, ask
    FROM option_chain

Exact database argument values, request helper names, query limits and
pagination behavior require verification.

### replay.py

Manual single-issuer retrospective SEC catalyst replay.

Responsibilities:

- Retrieve historical SEC submissions for a specified issuer.
- Filter by filing date and supported forms.
- Apply deterministic catalyst extraction.
- Assign historical directional assumptions.
- Deduplicate events.
- Calculate historical stock and options outcomes.
- Generate a research artifact.

Confirmed interface:

    signal(extracted)

Example:

    python replay.py \
        --cik 1326380 \
        --ticker GME \
        --start 2024-06-11 \
        --end 2024-06-11

Known artifact:

    replay.json

This workflow is intended for targeted investigations and integration tests.

### cohort.py

Historical multi-company SEC filing ingestion.

Responsibilities:

- Obtain quarterly EDGAR master indexes.
- Select reproducible samples of historical filings.
- Retrieve filing acceptance timestamps.
- Extract relevant documents and exhibits.
- Apply numeric and textual catalyst detection.
- Map historical issuers to ticker symbols.
- Obtain issuer SIC codes.
- Retrieve historical company-fact baselines.
- Track failed requests and retry attempts.

Confirmed interfaces:

    quarter(year, q)
    revision_text(body)
    inspect(row, mapping)
    scan(rows, done, limit, deadline)

Confirmed constant:

    GUIDE

### historical_marks.py

Historical event eligibility, option selection and performance measurement.

Responsibilities:

- Construct trading-session schedules.
- Assign historical discovery, validation and evaluation periods.
- Remove duplicate and ambiguous events.
- Apply historical market-cap eligibility.
- Select ATM and OTM contracts.
- Calculate stock and option returns.
- Retrieve benchmark observations.
- Generate statistical diagnostics.

Confirmed interfaces:

    plan(records, calendar, today)
    strategy(chain, spot, side, entry, style)
    option_return(contract, chain)
    diagnostics(jobs, marks)

Confirmed constants:

    HORIZONS
    FEE

Market-loading function name requires verification.

### backtest.py

Production historical backtest orchestration.

Responsibilities:

- Select the next historical quarter.
- Restore existing checkpoints.
- Process a bounded filing sample.
- Resolve outstanding market observations.
- Persist historical decisions and returns.
- Generate the Markdown performance report.
- Write a GitHub Actions step summary.

Confirmed interfaces:

    save(path, data)
    read(path)
    batch(root, now)
    resolve(...)
    report(records, marks)
    main()

Confirmed constants:

    ROOT = Path("history/results")

    PERIODS = [
        (y, q)
        for y in range(2022, 2027)
        for q in range(1, 5)
    ]

    PRIMARY = "atm3"

Entrypoint:

    python backtest.py

### intraday_replay.py

Optional minute-by-minute options simulation.

Confirmed interface:

    evaluate(event, calendar, quotes, style, eod=None)

Responsibilities:

- Simulate a 09:45 ET entry.
- Select an eligible option.
- Monitor regular-session bids.
- Simulate a 20% premium stop.
- Calculate fixed-horizon exits.
- Invalidate incomplete quote paths.

No production historical intraday quote provider has been integrated.

The module has been tested using synthetic quote data.

### comparison.py

Present in the prior development workspace.

Its exact deployed status, function names and responsibilities are
UNVERIFIED. Inspect the main branch before modifying or removing it.

### RESEARCH.md

Research methodology and operating documentation.

Covers:

- Live signal tracking.
- Filing evidence.
- Numeric materiality.
- Manual historical replay.
- Multi-company historical research.
- Statistical limitations.
- Data coverage limitations.
- Intraday replay requirements.

Update this document whenever strategy definitions or data sources change.

### AGENTS.md

Repository-level agent rules. Enforces HANDOFF.md continuity, research outputs under catalyst-data/research/ on the catalyst-data branch, marks.json protection, 100% passing tests before any commit/PR/merge, and blocks .env commits and force-pushes to main.

Global agent configuration lives outside the repository at ~/.config/opencode/opencode.jsonc and defines the lead, architect, coder and reviewer agents.

## 1.3 Tests

Confirmed test files:

    test_catalyst_scanner.py
    test_replay.py
    test_study.py
    test_backtest.py

Run:

    python -m unittest discover -v

Last verified production execution:

    57 tests passed (1 platform-conditional skip)

The exact distribution of tests across modules requires verification.

## 1.4 GitHub Actions files

Confirmed paths:

    .github/workflows/catalyst_scan.yml
    .github/workflows/cohort.yml

Additional known workflow purposes:

    Historical catalyst replay
    Repository CI / unit testing
    Original SEC warrant dilution scanning

The exact remaining workflow filenames are UNVERIFIED.

## 1.5 Historical-data branch

Confirmed output structure:

    historical-data/
    └── results/
        ├── README.md
        ├── 2022Q1.json
        ├── 2022Q2.json
        ├── ...
        ├── 2026Q4.json
        ├── decisions.json
        └── marks.json

Quarter files are created incrementally.

Only completed, processed quarters should be expected to exist.

The first verified production run created and populated the Q1 2022
research checkpoint.

Results URL:

https://github.com/sveli5/sec-warrant-alerts/tree/historical-data/results

## 1.6 Catalyst-data branch

Confirmed directory:

    research/

Purpose:

- Persist live research observations.
- Preserve historical scanner evaluations.
- Support future calibration of heuristic and Gemini scores.
- Track outcomes independently of Discord delivery.

Exact filenames, CSV headers, JSON keys and retention behavior are
UNVERIFIED from retained session context.

Do not assume that the live research schema matches historical-data.

## 1.7 Files that must not be assumed to exist

There is no confirmed deployed implementation of:

    train.py
    model.py
    features.py
    lightgbm_model.txt
    feature_schema.json
    model_registry.json
    intraday_provider.py

These are potential additions for the next development phase.

---

# 2. DATA PIPELINE & SCHEMAS

## 2.1 Data flow

    SEC EDGAR
        |
        v
    Filing discovery
        |
        v
    Primary documents / EX-99 exhibits
        |
        v
    Deterministic catalyst extraction
        |
        v
    SEC Company Facts enrichment
        |
        v
    Direction, eligibility and deduplication
        |
        +------> Live scanner -> Gemini -> Discord
        |
        +------> Historical study
                     |
                     v
                 Daily stock prices
                     |
                     v
                 Historical market cap
                     |
                     v
                 Historical option chains
                     |
                     v
                 Contract selection
                     |
                     v
                 1/3/5-session outcomes
                     |
                     v
                 Historical-data branch
                     |
                     v
                 Statistical reporting
                     |
                     v
                 Future model training

## 2.2 SEC EDGAR quarterly master indexes

Provider:

    U.S. Securities and Exchange Commission

Public endpoint pattern:

    https://www.sec.gov/Archives/edgar/full-index/{YEAR}/QTR{QUARTER}/master.idx

Example:

    https://www.sec.gov/Archives/edgar/full-index/2024/QTR2/master.idx

Standard source fields:

    CIK
    Company Name
    Form Type
    Date Filed
    Filename

Historical sampling universe:

    8-K
    10-Q

Sampling implementation:

    cohort.quarter(year, q)

Selection:

- Reproducible SHA-256 ordering of filing accession identifiers.
- Fixed sampling prefix.
- Up to 500 filings per completed quarter.
- Sample manifest frozen after first creation.

The exact hash-prefix string must be recovered from source.

Do not change the sampling prefix for an existing study without assigning
a new study version.

## 2.3 SEC filing documents

Provider:

    SEC EDGAR Archives

Standard archive structure:

    https://www.sec.gov/Archives/edgar/data/{CIK}/{ACCESSION_WITHOUT_DASHES}/

Filing-index pattern:

    https://www.sec.gov/Archives/edgar/data/{CIK}/{ACCESSION_WITHOUT_DASHES}/{ACCESSION}-index.html

Known retrieval implementation:

    catalyst_scanner.fetch()
    catalyst_scanner.Page()
    catalyst_scanner.filing_documents()

Acceptance timestamp extraction:

    re.search(
        r"Accepted\s+(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)",
        page.text
    )

Timestamp conversion:

    datetime.fromisoformat(match[1]).replace(tzinfo=study.NY)

SIC extraction:

    re.search(r"\bSIC:\s*(\d{4})", page.text, re.I)

The acceptance timestamp determines when information became available
for the study.

## 2.4 SEC company submissions

Standard public endpoint:

    https://data.sec.gov/submissions/CIK{CIK_PADDED_TO_10_DIGITS}.json

Example:

    https://data.sec.gov/submissions/CIK0001326380.json

Used by the manual historical replay.

Relevant standard source fields include:

    filings.recent.accessionNumber
    filings.recent.filingDate
    filings.recent.acceptanceDateTime
    filings.recent.form
    filings.recent.primaryDocument

The targeted replay is limited to the recent submissions array.

Older submissions may require separate historical files.

## 2.5 SEC Company Facts

Standard public endpoint:

    https://data.sec.gov/api/xbrl/companyfacts/CIK{CIK_PADDED_TO_10_DIGITS}.json

Example:

    https://data.sec.gov/api/xbrl/companyfacts/CIK0001326380.json

Implementation:

    magnitude.facts_for(cik, fetch)
    magnitude.baseline(facts, metric, filing_date)
    magnitude.enrich(extracted, facts, filing_date)

Relevant financial concepts include:

- Outstanding common shares.
- Annual revenue.
- Total assets.
- Historical reporting periods.
- Filing dates.

Only financial information filed strictly before the catalyst's Eastern
acceptance date qualifies for historical materiality calculations.

Exact XBRL taxonomy fallback lists and freshness thresholds require source
verification.

## 2.6 Ticker mapping

Implementation:

    catalyst_scanner.ticker_maps()

Known behavior:

    symbols = mapping.get(row["cik"], [])

    ticker = (
        symbols[0]
        if len(symbols) == 1
        and study.SYMBOL.fullmatch(symbols[0])
        else None
    )

Public SEC ticker mapping endpoints commonly associated with this data:

    https://www.sec.gov/files/company_tickers.json
    https://www.sec.gov/files/company_tickers_exchange.json

Which endpoint or combination is currently requested by `ticker_maps()`
is UNVERIFIED.

Known limitation:

Current ticker mappings can introduce survivorship bias, historical symbol
errors, merger-related errors and delisting exclusions.

## 2.7 Historical stock prices and market capitalization

Historical market capitalization is calculated rather than obtained from
a dedicated current-market-cap API.

Formula:

    historical_market_cap =
        prior_adjusted_or_raw_reference_close
        * previously_available_outstanding_shares

The current study uses the prior stock close and an earlier SEC share-count
observation.

Whether each provider price has been adjusted for corporate actions must
be verified before interpreting historical market capitalization.

Minimum eligible market capitalization:

    $500,000,000

Relevant code:

    magnitude.baseline()
    historical_marks.py
    prices.py

Market prices are retrieved through the historical market-data layer.

Confirmed public API base:

    https://www.dolthub.com/api/v1alpha1/post-no-preference/{db}/master?

The exact stock database slug, stock table name, SQL projection and price
fallback behavior must be recovered from source.

Benchmarks include:

    SPY
    Selected sector ETFs derived from issuer SIC classifications

## 2.8 Historical options chains

Provider:

    DoltHub public SQL API

Confirmed base URL:

    https://www.dolthub.com/api/v1alpha1/post-no-preference/{db}/master?

Confirmed table:

    option_chain

Confirmed columns:

    act_symbol
    date
    expiration
    strike
    call_put
    bid
    ask

Known SQL projection in prices.py:

    SELECT act_symbol, date, expiration, strike, call_put, bid, ask
    FROM option_chain

Known SQL projection in historical_marks.py:

    SELECT date, expiration, strike, call_put, bid, ask
    FROM option_chain

The dynamic database slug and complete WHERE clauses require source
verification.

Data characteristics:

- Historical daily snapshots.
- Incomplete ticker coverage.
- Incomplete expiration coverage.
- Incomplete strike coverage.
- Missing dates and missing bid/ask observations.
- No confirmed production minute-level history.

The existing historical backtest already uses daily/EOD-style observations.

Coverage gaps are currently the largest obstacle to producing a sufficiently
large options training dataset.

## 2.9 Historical quarterly JSON schema

Path:

    results/{YEAR}Q{QUARTER}.json

Confirmed top-level keys:

    manifest
    rows
    finished

Logical structure:

    {
      "manifest": [
        {
          "acc": "...",
          "cik": "...",
          "form": "...",
          "url": "..."
        }
      ],
      "rows": {
        "<accession>": {
          "acc": "...",
          "cik": "...",
          "form": "...",
          "url": "...",
          "accepted": "...",
          "metrics": [],
          "ticker": null,
          "side": null,
          "sic": null,
          "shares": null
        }
      },
      "finished": false
    }

Confirmed successful record fields:

    acc
    cik
    form
    url
    accepted
    metrics
    ticker
    side
    sic

Conditional fields:

    shares
    facts_error

Failed retrieval fields:

    error
    attempts

Additional source-row fields may be preserved through:

    return dict(row, ...)

The complete manifest field list requires verification.

## 2.10 Extracted catalyst metrics

Confirmed extracted-object fields include:

    kind
    value
    evidence

Confirmed exploratory guidance example:

    {
      "kind": "guidance_text",
      "value": "lowers fy2022 guidance",
      "evidence": "Lowers FY2022 Guidance"
    }

Numeric extraction can introduce additional metric fields through
`magnitude.extract()` and `magnitude.enrich()`.

Their exact complete field list must be inspected before creating a
training feature schema.

## 2.11 Decisions JSON schema

Path:

    results/decisions.json

Confirmed generation logic:

    {
        r["acc"]: {
            k: r[k]
            for k in ("group", "reason", "period", "days")
            if k in r
        }
        for r in records
        if r.get("side")
    }

Confirmed field names:

    group
    reason
    period
    days

Logical example:

    {
      "<accession>": {
        "group": "guidance_text bearish",
        "reason": "eligible",
        "period": "discovery",
        "days": {}
      }
    }

The detailed `days` structure must be verified against
`historical_marks.plan()`.

## 2.12 Market observations JSON schema

Path:

    results/marks.json

Top-level key:

    SEC accession identifier

Confirmed fields:

    cap
    complete
    entry
    option_rows
    status
    tries

Confirmed performance fields:

    stock1
    stock3
    stock5

    market1
    market3
    market5

    sector1
    sector3
    sector5

    atm1
    atm3
    atm5

    otm1
    otm3
    otm5

Conditional error fields:

    request_error
    quote_error

Actual observation from the first verified production run:

    {
      "0001564590-22-004009": {
        "cap": 2450249219.0,
        "complete": false,
        "entry": 43.61,
        "market1": -0.04176065833675158,
        "market3": -0.015114425532732234,
        "market5": -0.002601229815787287,
        "option_rows": {
          "2022-02-04": 9,
          "2022-02-07": 5,
          "2022-02-14": 6
        },
        "status": "observed",
        "stock1": -0.04998853473973863,
        "stock3": -0.01972024764962166,
        "stock5": 0.015822059160742863,
        "tries": 1
      }
    }

Note: The retained market5 value from the actual production observation
was -0.002601229815787287 only if confirmed against the saved file.
The full marks.json file is authoritative for numerical reproduction.

Returns are decimal returns:

    0.10 = +10%
    -0.20 = -20%

Missing option-return fields indicate unavailable observations.

Never convert absent option-return fields to zero or classify them as losses.

## 2.13 Markdown report

Path:

    results/README.md

Confirmed table columns:

    Period
    Setup
    Series
    Priced / eligible
    Positive
    Mean
    Median

Confirmed report counters include:

    read
    filing errors
    no direction
    awaiting prices
    request errors
    observed
    ambiguous
    unmapped

Additional counters are dynamically generated from eligibility reasons and
market-observation status values.

## 2.14 CSV outputs

No exact saved CSV schema is confirmed for the historical-data workflow.

The historical workflow currently persists JSON and Markdown.

The live `catalyst-data/research/` CSV and JSON filenames and headers must
be inspected before attempting to merge historical and forward datasets.

Do not silently invent column names or assume positional compatibility.

---

# 3. BACKTEST & FILTER RULES

## 3.1 Research objective

Determine whether publicly disclosed SEC catalysts produce exploitable
directional price movement and positive options expectancy after realistic
execution costs.

The production scanner and historical backtest have different purposes.

Production:

- Detect new events.
- Interpret materiality.
- Rank potential opportunities.
- Send Discord alerts.
- Record prospective signal performance.

Historical research:

- Reconstruct deterministic catalyst events.
- Measure historical outcomes.
- Compare catalyst families.
- Estimate whether the directional assumptions are useful.
- Avoid retrospective Gemini scoring and unavailable historical information.

Historical findings must not automatically modify production ranking.

## 3.2 Historical sampling

Research period:

    2022 Q1 through 2026 Q4

Quarter count:

    20

Target observations per quarter:

    500

Total target:

    10,000 filings

This is a filing target, not a trade target.

Historical ingestion limits:

    Maximum filings attempted per run: 100
    Filing collection soft budget: 230 seconds
    Market resolution budget: 100 seconds
    Maximum attempts per unresolved observation: 3

Quarter scheduling:

    queue.append(
        (
            len(data.get("rows", {})),
            year,
            q,
            path,
            data
        )
    )

    selected = min(
        queue,
        key=lambda x: (x[0], x[1], x[2])
    )

Current and future quarters are excluded until completed.

Finished quarter condition:

    all(
        v["acc"] in rows
        and (
            "accepted" in rows[v["acc"]]
            or rows[v["acc"]].get("attempts", 0) >= 3
        )
        for v in data["manifest"]
    )

A batch with no newly accepted records raises an error.

## 3.3 Filing detection

Supported historical filing forms:

    8-K
    10-Q

Document handling:

    8-K:
        Primary filing and selected exhibits.

    10-Q:
        Selected EX-99 press-release exhibits only.

The scanner avoids applying general catalyst keyword matching to the full
quarterly financial statements.

Known extraction logic:

    body = c.filing_documents(
        row["url"],
        page,
        exhibits_only=row["form"] == "10-Q"
    )

    extracted = magnitude.extract(body)
    side = replay.signal(extracted)

    if not extracted:
        guide = revision_text(body)
        if guide:
            side, quote = guide
            extracted = [
                dict(
                    kind="guidance_text",
                    value=quote.lower(),
                    evidence=quote
                )
            ]

Important:

The exploratory textual guidance detector is only attempted when the numeric
extractor returns no extracted metrics.

## 3.4 Directional assumptions

| Catalyst | Historical assumption |
|---|---|
| Completed share issuance | Bearish |
| Downward guidance revision | Bearish |
| Awarded contract | Bullish |
| Upward guidance revision | Bullish |
| Explicit textual guidance increase | Bullish, exploratory |
| Explicit textual guidance cut | Bearish, exploratory |
| Debt issuance alone | Abstain |
| Conflicting directional catalysts | Abstain |
| Ambiguous multiple metrics | Exclude or abstain |
| No recognized catalyst | No direction |

The authoritative directional implementation is:

    replay.signal(extracted)

The authoritative numeric pattern implementation is:

    magnitude.extract(body)

The complete regex patterns were not retained and should be copied from
source before attempting exact strategy replication.

## 3.5 Textual guidance revisions

Implementation:

    cohort.revision_text(body)

Confirmed logic:

    matches = []

    for hit in GUIDE.finditer(" ".join(body.split())):
        if re.search(
            r"(?i)\b(?:prior|previously|if|may|could|might|would|assuming|unless)\b",
            hit.string[max(0, hit.start() - 75):hit.start()].split(".")[-1]
        ):
            continue

        side = (
            "bullish"
            if hit[1].lower() in ("raises", "increases", "lifts")
            else "bearish"
        )

        matches.append((side, hit[0]))

    if len({x[0] for x in matches}) == 1:
        return matches[0]

    return None

Confirmed recognized guidance terminology includes:

    guidance
    outlook
    forecast

Confirmed metric terminology includes:

    EPS
    revenue
    net sales
    sales
    profit
    EBITDA
    operating income
    fiscal-year references

The complete `GUIDE` regex must be recovered from cohort.py.

## 3.6 Materiality calculations

Share issuance:

    issuance_ratio =
        newly_issued_shares / prior_outstanding_shares

Contract materiality:

    contract_ratio =
        contract_face_value / prior_annual_GAAP_revenue

Debt materiality:

    debt_ratio =
        debt_principal / prior_total_assets

Guidance revisions:

    guidance_change =
        (new_guidance - old_guidance) / old_guidance

Guidance calculations require comparable units and supported positive
numeric values.

Materiality limitations:

- Prior SEC share counts may not reflect the immediate pre-issuance count.
- Contract face value does not equal recognized revenue.
- Debt principal does not equal net borrowing.
- Extracted figures may describe historical transactions.
- Ambiguous share classes can invalidate the baseline.
- Financial statement reporting dates can lag economic reality.

## 3.7 Live scanner resource limits

Last known operating configuration:

    Candidate events per scheduled scan: 8
    Gemini requests per scheduled scan: 2
    Daily Gemini request cap: 60
    Additional 10-Q indexes inspected per scan: up to 2
    SEC company facts responses per scan: up to 4

Known prioritization adjustments:

    Exact repeated issuer evidence: -5 priority points
    New quantified change: +5 priority points
    Measured change of at least 5%: +2 priority points

Candidate selection preserves filing-source and form diversity.

The model queue prioritizes distinct source/form pairs before filling
remaining capacity.

When oversubscribed and the model budget is at least four, one lower-ranked
candidate can be selected by deterministic hashing.

These are candidate-processing priorities.

They are not calibrated probabilities of profitable trades.

Exact environment overrides and complete scoring logic require verification.

## 3.8 Historical eligibility

Known eligibility requirements:

- Recognized directional catalyst.
- Single sufficiently clear direction.
- Valid mapped ticker.
- Historical market capitalization of at least $500 million.
- Sufficient historical data.
- Valid exchange trading session.
- No disallowed duplicate disclosure.
- No overlap across research-period boundaries.

Intraday SEC acceptance events are excluded from this historical study.

Duplicate controls include:

- One event per issuer and entry session.
- Repeated extracted amounts or text within 90 days in the sampled universe.

Relevant implementation:

    historical_marks.plan()

Quote availability is tracked independently from stock eligibility.

## 3.9 Trading calendar

Calendar package:

    exchange_calendars

Calendar:

    XNYS

Known invocation:

    exchange_calendars.get_calendar("XNYS")

Workflow dependency:

    exchange-calendars==4.11
    pandas<3

All holding periods use trading sessions.

The historical daily study uses the first eligible session following
availability of the filing.

Daily reference observations do not reproduce a 09:45 ET execution.

Manual replay uses the first exchange open strictly after SEC acceptance,
followed by the corresponding daily reference observations.

## 3.10 Current option selection

Current strategy parameters (v2_daily_7_45):

    Minimum DTE: 7 calendar days
    Maximum DTE: 45 calendar days
    DTE buckets: 7-14, 15-30, 31-45 (earliest bucket first)
    Maximum entry spread: 20% of midpoint
    Maximum OTM distance: 5%
    Contract multiplier: 100
    Contract quantity: 1

Preserved v1 baseline (v1_daily_7_14):

    Minimum DTE: 7 calendar days
    Maximum DTE: 14 calendar days
    Maximum entry spread: 10% of midpoint
    Expiration order: earliest eligible

`study.choose(chain, spot, side, entry, version=...)` selects v2 by default;
passing `study.LEGACY_VERSION` reproduces v1 for baseline comparison.

Direction mapping:

    bullish -> call
    bearish -> put

Contract styles:

    atm
    otm

Selection hierarchy:

1. Identify eligible option side.
2. Restrict expiration to the configured DTE range.
3. Apply quote eligibility and entry spread rules.
4. Select the earliest eligible expiration.
5. Select the nearest eligible strike for the requested style.

The exact ordering of filters, tie-breaking rules and quote validation
must be verified inside `study.choose()`.

Confirmed OTM prefilter:

    def strategy(chain, spot, side, entry, style):
        if style == "otm":
            chain = [
                q for q in chain
                if 0 < (
                    (float(q["strike"]) / spot - 1)
                    * (1 if side == "call" else -1)
                ) <= .05
            ]

        return study.choose(chain, spot, side, entry)

OTM call eligibility:

    spot < strike <= spot * 1.05

OTM put eligibility:

    spot * 0.95 <= strike < spot

Spread baseline to verify in study.choose():

    midpoint = (ask + bid) / 2
    spread_pct = (ask - bid) / midpoint

The current v2 entry cap is 20% and the selected contract records `spread_pct`.
The preserved v1 baseline used a 10% cap.

The denominator is the midpoint, matching `study.choose()`:
`2*(ask-bid)/(ask+bid)`.

## 3.11 Trade execution assumptions

Entry:

    Buy one option at the observed ask.

Exit:

    Sell the same option contract at the observed bid.

Round-trip modeled fees:

    $1.30 per contract

Multiplier:

    100

Holding periods:

    1 trading session
    3 trading sessions
    5 trading sessions

Primary research outcome:

    atm3

Secondary outcomes:

    atm1
    atm5
    otm1
    otm3
    otm5

A valid exit must refer to the same underlying, expiration, strike and
option side.

Known exit quote validation:

    bid, ask = float(q["bid"]), float(q["ask"])

    if 0 <= bid <= ask < math.inf and ask > 0:
        return (
            bid - contract["ask"] - FEE / 100
        ) / contract["ask"]

Confirmed option-return formula:

    option_return =
        (exit_bid - entry_ask - 1.30 / 100)
        / entry_ask

Dollar P&L:

    pnl_usd =
        (exit_bid - entry_ask) * 100 - 1.30

Example:

    Entry ask = $1.00
    Exit bid = $1.30

    Initial premium = $100.00
    Gross profit = $30.00
    Net profit = $28.70
    Net return = 28.70%

The return denominator is entry premium.

No premium-based stop is applied to the existing daily-snapshot study.

## 3.12 Stock and benchmark returns

Direction:

    bullish = +1
    bearish = -1

Directional stock-return definition:

    stock_return =
        direction * (exit_stock_price / entry_stock_price - 1)

Directional excess-return definition:

    market_excess =
        direction * (stock_raw_return - SPY_raw_return)

    sector_excess =
        direction * (stock_raw_return - sector_ETF_raw_return)

Verify exact price source and corporate-action treatment before relying
on numerical comparisons.

Raw price changes can be distorted by splits and dividends.

## 3.13 Missing data

Confirmed behavior:

- Missing option quotes remain missing.
- Eligible stock observations can exist without option observations.
- Failed queries are tracked.
- Missing quotes can be retried.
- Below-cap and unknown-cap observations are separately classified.

Known observation completion logic:

    result["complete"] = (
        new["status"] in ("below cap", "unknown cap")
        or all(
            k + str(n) in new
            for k in ("stock", "atm", "otm")
            for n in hm.HORIZONS
        )
    )

Known retry tracking:

    result["tries"] = old.get("tries", 0) + 1

Never fill unavailable option outcomes using:

    0
    previous closing price
    underlying stock return
    estimated delta alone
    midpoint-only assumptions presented as executable returns

## 3.14 Intraday simulation

Implementation:

    intraday_replay.evaluate(event, calendar, quotes, style)

Input:

    event:
        Eligible record produced by historical_marks.plan()

    calendar:
        XNYS exchange calendar

    quotes:
        Mapping of timezone-aware observation timestamps to:
            (spot, chain)

    style:
        "atm" or "otm"

Current intended behavior:

    Entry time: 09:45 America/New_York
    Stop trigger: observed bid at or below 80% of entry premium
    Exit monitoring: regular-session minute observations
    End boundary: penultimate minute boundary
    Missing required bid: invalidate affected path

A triggered stop must use the observed executable bid.

The realized loss can exceed 20% when quotes gap through the threshold.

The intraday module has no confirmed historical minute-data integration.

## 3.15 Statistical evaluation

Research periods:

    Discovery: 2022–2024
    Validation: 2025
    Reserved evaluation: 2026

The Q2 2024 engineering pilot is exploratory.

Report metrics:

    priced observations
    eligible observations
    positive-return frequency
    mean return
    median return
    issuer-weighted estimates
    approximate uncertainty intervals

Minimum distinct issuer count for interval display:

    30

This threshold is a display threshold, not proof of statistical
significance or sufficient model-training data.

Primary outcome:

    Three-session ATM option return after quoted spread and modeled fees.

Current limitations:

- Multiple comparisons.
- Correlated market observations.
- Repeated issuer exposure.
- Current-symbol survivorship bias.
- Incomplete options data.
- Delistings and symbol changes.
- Corporate actions.
- Historical SEC-document availability.
- Unobserved earlier news announcements.
- Repeated inspection of the intended evaluation period.

## 3.16 Last verified production results

Historical workflow run:

    https://github.com/sveli5/sec-warrant-alerts/actions/runs/50973710507

Results:

    Filing quarter: 2022 Q1
    Attempted filings: 100
    Successfully read: 100
    Directional signals: 3
    No direction: 97
    Ambiguous: 1
    Unmapped: 1
    Eligible observed stock events: 1
    Priced options trades: 0

Eligible example:

    Ticker: CRNC
    Catalyst: Lowered FY2022 guidance
    Direction: Bearish
    Market cap: Approximately $2.45 billion
    Entry stock reference: $43.61

Directional returns:

    1 session: -5.00%
    3 sessions: -1.97%
    5 sessions: +1.58%

No qualifying option-return observation was available for that event.

Earlier engineering pilot:

    100 Q2 2024 filings successfully read
    0 strict directional matches before textual guidance expansion

Separate GME integration control:

    Filing date: 2024-06-11
    Entry reference date: 2024-06-12
    Entry stock reference: $25.46
    Stock and SPY observations available
    No qualifying option return

These results do not establish positive expectancy.

---

# 4. WORKFLOW & SECRETS

## 4.1 Historical study workflow

Path:

    .github/workflows/cohort.yml

Confirmed deployed configuration:

    name: Historical SEC study

    on:
      workflow_dispatch:
      schedule:
        - cron: '43 7 * * *'

    permissions:
      contents: read

    concurrency:
      group: historical-research
      cancel-in-progress: false

    jobs:
      research:
        if: github.ref == 'refs/heads/main' && vars.CATALYST_LIVE_ENABLED == 'true' && vars.HISTORY_PAUSED != 'true'
        runs-on: ubuntu-latest
        timeout-minutes: 12

        permissions:
          contents: write

        steps:
          - uses: actions/checkout@v4

          - uses: actions/setup-python@v5
            with:
              python-version: '3.11'

          - run: python -m pip install --quiet exchange-calendars==4.11 'pandas<3'

          - run: python -m unittest discover -q

          - name: Restore independent study branch
            run: |
              if git ls-remote --exit-code origin refs/heads/historical-data; then
                git fetch --depth=1 origin refs/heads/historical-data
                git worktree add --detach history FETCH_HEAD
              else
                git worktree add --detach history HEAD
                git -C history switch --orphan historical-data
              fi

          - name: Evaluate the next sample
            env:
              SEC_USER_AGENT: ${{ secrets.SEC_USER_AGENT }}
            run: python backtest.py

          - name: Save research checkpoints
            if: always()
            run: |
              test -d history/results || exit 0
              cd history
              git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
              git config user.name 'github-actions[bot]'
              git add -- results
              if ! git diff --cached --quiet; then
                git commit -m "Record historical filing sample and daily marks"
                git push origin HEAD:refs/heads/historical-data
              fi

Schedule:

    07:43 UTC daily

Chicago local equivalent:

    01:43 CST
    02:43 CDT

Manual execution:

    GitHub repository
    -> Actions
    -> Historical SEC study
    -> Run workflow
    -> main
    -> Run workflow

Workflow URL:

https://github.com/sveli5/sec-warrant-alerts/actions/workflows/cohort.yml

## 4.2 Historical-data branch persistence

Main code is checked out separately from the historical results.

Existing data branch:

    git fetch --depth=1 origin refs/heads/historical-data
    git worktree add --detach history FETCH_HEAD

First run:

    git worktree add --detach history HEAD
    git -C history switch --orphan historical-data

Output directory during execution:

    history/results/

Push destination:

    HEAD:refs/heads/historical-data

Persistence characteristics:

- Independent Git history for historical results.
- No history modification on main.
- No force-push.
- No commit if staged results are unchanged.
- Checkpoint step runs even after an earlier workflow failure.
- Serialized research executions through the concurrency group.

A failed study can still preserve partial quarterly progress.

## 4.3 Production catalyst workflow

Path:

    .github/workflows/catalyst_scan.yml

URL:

https://github.com/sveli5/sec-warrant-alerts/actions/workflows/catalyst_scan.yml

Purpose:

- Run the scheduled SEC catalyst scanner.
- Apply bounded Gemini analysis.
- Publish qualifying Discord alerts.
- Persist scanner state.
- Maintain prospective research data.

Known live feature flag:

    CATALYST_LIVE_ENABLED

Data branch:

    catalyst-data

Research directory:

    research/

Exact schedules, job names, state filenames, environment-variable mappings,
retry behavior and branch-push commands must be verified from the workflow.

Do not replace the live branch-push implementation based solely on the
historical-data workflow.

## 4.4 Manual historical replay workflow

Known display name:

    Historical catalyst replay

Inputs:

    CIK
    Historical ticker
    Start filing date
    End filing date

Known processing bound:

    1–12 matching historical reports

Output:

    replay.json
    GitHub Actions job summary

The exact `.yml` filename and input identifiers require source verification.

## 4.5 Continuous integration

Confirmed test command:

    python -m unittest discover -q

Known successful CI run:

https://github.com/sveli5/sec-warrant-alerts/actions/runs/50973457141

Known merged implementation:

https://github.com/sveli5/sec-warrant-alerts/pull/7

The standalone CI workflow filename and full trigger conditions are
UNVERIFIED.

## 4.6 Secrets and repository variables

Confirmed secret:

| Name | Type | Purpose |
|---|---|---|
| SEC_USER_AGENT | GitHub Actions secret | SEC HTTP user-agent identification |

Confirmed repository variables:

| Name | Type | Purpose |
|---|---|---|
| CATALYST_LIVE_ENABLED | Repository variable | Enables live behavior and historical workflow eligibility |
| HISTORY_PAUSED | Repository variable | Pauses historical study when set to true |

Workflow condition:

    github.ref == 'refs/heads/main'
    && vars.CATALYST_LIVE_ENABLED == 'true'
    && vars.HISTORY_PAUSED != 'true'

GitHub-provided authentication:

    GITHUB_TOKEN

GitHub-provided summary destination:

    GITHUB_STEP_SUMMARY

Other required production credentials:

    Gemini API credential
    Discord webhook credential(s)

The exact deployed secret names for Gemini and Discord were not retained.

Common names such as `GEMINI_API_KEY` and `DISCORD_WEBHOOK_URL` must be
treated as UNVERIFIED until confirmed in the production workflow.

Never print credentials, include them in research output, commit them to
Git, or embed them in model artifacts.

The historical study does not require Gemini or Discord credentials.

## 4.7 Local development setup

Suggested clean environment:

    git clone https://github.com/sveli5/sec-warrant-alerts.git
    cd sec-warrant-alerts

    python3.11 -m venv .venv
    source .venv/bin/activate

    python -m pip install --upgrade pip
    python -m pip install exchange-calendars==4.11 'pandas<3'

    python -m unittest discover -v

Before running the historical study locally:

- Set SEC_USER_AGENT through the local environment.
- Restore the historical-data worktree.
- Use the existing results directory.
- Avoid accidental duplicate historical sampling.
- Keep outbound Discord delivery disabled during development.

Suggested worktree restoration:

    git fetch origin historical-data
    git worktree add --detach history origin/historical-data

Run:

    python backtest.py

## 4.8 Initial verification commands for the next environment

Run these before treating this handoff as an exact source-code specification.

    git fetch --all --prune

    git branch -a

    git ls-tree -r --name-only origin/main

    git ls-tree -r --name-only origin/catalyst-data

    git ls-tree -r --name-only origin/historical-data

    git ls-tree -r --name-only origin/main .github/workflows

    git grep -n -E '^(def|class) ' origin/main -- '*.py'

    git grep -n -E 'secrets\.|vars\.|os\.getenv|os\.environ' \
        origin/main -- '*.py' '*.yml'

    git grep -n -E 'https://|option_chain|SELECT ' \
        origin/main -- '*.py'

    git grep -n -E 'DTE|spread|expiration|strike|FEE|HORIZONS' \
        origin/main -- '*.py'

Inspect environment-variable references without displaying actual
credential values.

Use the checked-out source to complete all UNVERIFIED entries.

---

# 5. NEXT PENDING TASKS

Implementation priority:

    P0 — Verify the exact existing implementation and data coverage.
    P1 — Widen expiration eligibility to 7–45 DTE.
    P2 — Improve historical EOD quote availability and diagnostics.
    P3 — Construct a reliable event-level training dataset.
    P4 — Train and validate a simple LightGBM model.
    P5 — Shadow-score live alerts.
    P6 — Consider model-assisted Discord ranking after validation.

The objective is positive out-of-sample expectancy after trading costs.

Do not optimize exclusively for win rate or the number of Discord alerts.

## 5.1 P0 — Audit historical option coverage

Primary files:

    prices.py
    study.py
    historical_marks.py
    backtest.py

Functions to inspect:

    study.choose()
    historical_marks.strategy()
    historical_marks.option_return()
    historical_marks.plan()
    backtest.resolve()
    backtest.report()

Additional inspection:

- Locate the SQL-loading function in historical_marks.py.
- Locate the shared SQL request helper in prices.py.
- Determine the exact database slugs.
- Determine current query size and truncation limits.
- Identify expiration restrictions applied before contract selection.
- Identify strike restrictions applied at SQL level.
- Check whether option side identifiers use Call/Put, C/P or another format.
- Compare available expiration dates against the requested holding periods.
- Confirm that option identifiers are matched consistently across dates.
- Confirm raw versus adjusted stock prices.
- Check historical split-related strike mismatches.

Add explicit coverage counters.

Proposed new diagnostic fields:

    option_source
    option_snapshot_type
    entry_chain_rows
    exit_chain_rows
    available_expirations
    available_strikes
    available_dte_min
    available_dte_max
    rejected_no_chain
    rejected_no_expiration
    rejected_no_strike
    rejected_invalid_quote
    rejected_wide_spread
    rejected_missing_exit
    rejected_truncated_query
    rejected_symbol_mapping
    rejected_corporate_action

These are proposed additions.

They are not existing confirmed fields.

Acceptance criteria:

- Every missing option observation has a machine-readable reason.
- Query failures are distinguishable from genuinely empty chains.
- Poor liquidity is distinguishable from provider coverage gaps.
- All existing tests continue to pass.

## 5.2 P1 — Widen DTE from 7–14 to 7–45

Status: implemented as `v2_daily_7_45`. The `v1_daily_7_14` baseline is
preserved through `study.LEGACY_VERSION`, and report groups are segmented by
`strategy_version` so observations from different rules are never combined.

Primary modification:

    study.py -> choose(chain, spot, side, entry)

Secondary verification:

    historical_marks.py -> strategy(...)
    historical_marks.py -> market-data SQL-loading function
    prices.py -> historical option-chain retrieval function
    replay.py -> shared contract-selection call sites
    intraday_replay.py -> evaluate(...)

Search all hardcoded expiration restrictions.

Do not modify only the final Python selection function if the SQL query
already excludes expirations beyond 14 days.

Proposed configuration:

    MIN_DTE = 7
    MAX_DTE = 45
    MAX_SPREAD_PCT = 0.10
    MAX_OTM_PCT = 0.05

Proposed eligibility logic:

    dte = (expiration_date - entry_date).days

    if not MIN_DTE <= dte <= MAX_DTE:
        continue

Preserve:

- One-contract simulation.
- Ask entry.
- Bid exit.
- 100-share multiplier.
- $1.30 round-trip modeled fees.
- Maximum 10% entry spread.
- ATM and OTM separation.
- Maximum 5% OTM distance.
- Matching expiration and strike at exit.

Proposed expiration hierarchy:

    First preference: 7–14 DTE
    Second preference: 15–30 DTE
    Third preference: 31–45 DTE

Choose the earliest eligible expiration within the selected bucket,
subject to valid entry liquidity.

Do not select contracts using future exit-quote availability.

Add output fields:

    selected_expiration
    selected_dte
    dte_bucket
    selected_strike
    option_side
    entry_bid
    entry_ask
    entry_spread_pct
    contract_multiplier
    strategy_version

Suggested DTE labels:

    07_14
    15_30
    31_45

Suggested historical versions:

    v1_daily_7_14
    v2_daily_7_45

Preserve existing observations.

Do not silently combine observations generated under different selection
rules.

Add regression tests to test_backtest.py and test_study.py:

- Reject 6 DTE.
- Accept 7 DTE.
- Accept 14 DTE.
- Accept 15 DTE.
- Accept 30 DTE.
- Accept 45 DTE.
- Reject 46 DTE.
- Prefer eligible nearer expiration.
- Fall back when nearer expiration fails entry liquidity.
- Reject invalid bid/ask values.
- Preserve maximum OTM distance.
- Reject look-ahead selection based on future quotes.

Acceptance criteria:

- Existing baseline can still be reproduced.
- Expanded DTE coverage is reported separately.
- Additional observations are attributable to identified rule changes.
- Validation data is not used to opportunistically tune the expiration range.

## 5.3 P2 — Improve EOD fallback and historical quote ingestion

Status 2026-12-22: a `v2_daily_7_45` run completed over 19 finished quarters
(9,500 of 10,000 sampled filings; 2026Q4 is the current quarter). 75
directional decisions produced 28 observed marks, 8 ATM and 5 OTM contracts,
and 7 ATM / 3 OTM three-session option outcomes. All marks are `eod_proxy`
(no minute data). ATM3: 14% win rate, -33.6% mean, -52.0% median. Results are
recorded in `catalyst-data/research/v2_daily_7_45_results_2026-12-22.md` on the
`catalyst-data` branch. The sample is far too small for expectancy conclusions
and does not change production ranking.

Important existing behavior:

The current production historical backtest already uses daily option-chain
snapshots.

There is no confirmed active intraday historical data provider.

Therefore the required improvement is robust daily quote retrieval and
explicit fallback labeling.

Primary files:

    prices.py
    historical_marks.py
    intraday_replay.py
    backtest.py

Existing functions requiring modification or integration:

    historical_marks.strategy()
    historical_marks.option_return()
    backtest.resolve()
    backtest.report()
    intraday_replay.evaluate()

The exact existing market-loader function names must be inspected.

Suggested new interfaces:

    prices.fetch_eod_chain(symbol, session, min_dte, max_dte)

    prices.fetch_contract_quote(
        symbol,
        session,
        expiration,
        strike,
        side
    )

    prices.fetch_intraday_chain(symbol, timestamp)

    prices.get_snapshot(
        symbol,
        session,
        requested_mode
    )

    historical_marks.resolve_quote_source(...)

These are proposed functions, not confirmed deployed interfaces.

Proposed source policy:

    If valid supported intraday data exists:
        Run intraday simulation.
        Label execution_mode = "intraday_0945".

    Otherwise, if valid EOD data exists:
        Run independent daily-snapshot simulation.
        Label execution_mode = "eod_proxy".

    Otherwise:
        Record missing_reason.
        Leave option return unavailable.

Never use an EOD observation as if it were available at 09:45.

Never mix an intraday entry with an unlabelled EOD substitute.

Never simulate an intraday 20% stop using only a daily closing quote.

Never select an alternative contract after discovering that the original
contract performed poorly or lacked a future quote.

Recommended fallback priority:

1. Exact historical contract bid and ask on the required session.
2. An independently verified historical EOD provider for that same contract.
3. Missing observation.

Do not substitute the next trading day's price without separately defining
and testing a delayed-exit strategy.

Additional ingestion improvements:

- Parameterized SQL query construction.
- Query pagination.
- Safe request retries with backoff.
- Cache immutable historical snapshots.
- Detect incomplete responses.
- Restrict SQL retrieval to the relevant symbol and dates.
- Retrieve full eligible expiration coverage.
- Store observation timestamps and provenance.
- Separate vendor failures from actual no-quote observations.
- Add corporate-action checks.

Potential additional free providers require independent verification of
historical coverage, licensing, bid/ask availability and rate limits.

Do not assume a provider offering current option chains also supplies
historical expired-option quotes.

## 5.4 P3 — Create a model-ready research dataset

Suggested new files:

    features.py
    dataset.py
    test_features.py
    test_dataset.py

Existing data inputs:

    historical-data/results/20??Q?.json
    historical-data/results/decisions.json
    historical-data/results/marks.json
    catalyst-data/research/

Suggested functions:

    features.extract_event_features(record)
    features.extract_market_features(event, observations)
    features.extract_option_features(contract)
    features.validate_feature_timestamps(row)
    dataset.build_training_rows(...)
    dataset.write_dataset(...)
    dataset.validate_schema(...)

Proposed dataset grain:

    One row per:
        accession
        issuer
        strategy version
        contract style
        entry timestamp
        holding period
        execution mode

Suggested unique identifier:

    event_id = (
        accession
        + strategy_version
        + contract_style
        + holding_period
        + execution_mode
    )

Proposed dataset columns:

    event_id
    accession
    cik
    ticker
    form
    sic
    accepted_at
    entry_date
    entry_timestamp
    catalyst_type
    catalyst_direction
    catalyst_group
    evidence_type
    has_numeric_evidence
    guidance_change_pct
    issuance_ratio
    contract_revenue_ratio
    debt_assets_ratio
    market_cap
    log_market_cap
    prior_close
    entry_spot
    heuristic_score
    gemini_score
    gemini_available
    option_side
    expiration
    dte
    dte_bucket
    strike
    moneyness_pct
    entry_bid
    entry_ask
    entry_spread_pct
    contract_style
    execution_mode
    quote_source
    holding_sessions
    strategy_version
    research_period
    stock_return
    market_excess_return
    sector_excess_return
    option_return
    option_pnl_usd
    option_win
    missing_reason
    feature_timestamp
    outcome_timestamp

Proposed modeling targets:

    option_win = int(option_return > 0)

    option_return = realized net premium return

    stock_direction_correct = int(stock_return > 0)

Maintain separate datasets for:

    Historical deterministic catalyst observations.
    Prospective Gemini-scored observations.
    Intraday executions.
    Daily-snapshot executions.

Do not reconstruct historical Gemini scores using current-model knowledge
and then treat them as contemporaneous observations.

Do not set unavailable historical Gemini scores to zero.

Features allowed at entry must be known at or before the simulated
decision timestamp.

Prohibited training features for the same trade:

    stock1
    stock3
    stock5
    atm1
    atm3
    atm5
    otm1
    otm3
    otm5
    exit_bid
    exit_price
    realized_return
    future_volume
    future_high
    future_low
    future_quote_availability

These fields may be labels or diagnostics, never same-event predictors.

## 5.5 P4 — Add LightGBM training

No LightGBM training implementation is confirmed in the current repository.

Suggested new files:

    train.py
    model.py
    evaluate_model.py
    test_model.py
    requirements-research.txt

Suggested dependencies:

    lightgbm
    scikit-learn
    pandas
    numpy
    joblib

Pin tested compatible package versions before deployment.

Suggested functions:

    train.load_dataset(path)
    train.prepare_features(frame)
    train.temporal_split(frame)
    train.fit_classifier(X, y)
    train.fit_regressor(X, y)
    train.calibrate_probabilities(...)
    train.evaluate(...)
    train.save_artifacts(...)

    model.load_model(...)
    model.validate_schema(...)
    model.predict_win_probability(...)
    model.predict_expected_return(...)
    model.score_event(...)

    evaluate_model.walk_forward(...)
    evaluate_model.compare_baselines(...)
    evaluate_model.bootstrap_by_issuer(...)

Initial modeling objective:

    Predict whether a qualifying ATM option trade produces a positive
    three-session return after entry spread and modeled fees.

Primary target:

    option_win = int(atm3 > 0)

Secondary target:

    expected_net_return = atm3

Use one consistent execution mode and strategy version per initial model.

Recommended initial baselines:

    Baseline A: Unfiltered eligible opportunities.
    Baseline B: Existing deterministic heuristic ranking.
    Baseline C: Regularized logistic regression.
    Candidate D: LightGBM classifier.
    Candidate E: LightGBM return regressor.

Start with simple numerical and categorical features.

Potential first feature set:

    catalyst_type
    catalyst_direction
    has_numeric_evidence
    log_market_cap
    guidance_change_pct
    issuance_ratio
    contract_revenue_ratio
    debt_assets_ratio
    dte
    moneyness_pct
    entry_spread_pct

Add additional market features only after demonstrating incremental value.

Suggested initial LightGBM configuration:

    objective = "binary"
    learning_rate = 0.03
    n_estimators = 300
    num_leaves = 7
    max_depth = 3
    min_child_samples = 40
    subsample = 0.8
    subsample_freq = 1
    colsample_bytree = 0.8
    reg_alpha = 1.0
    reg_lambda = 2.0
    random_state = 42
    verbosity = -1

These parameters are proposed conservative starting values.

They have not been validated against this dataset.

Training-period policy:

    2022–2024:
        Training and internal walk-forward development.

    2025:
        Validation, calibration and threshold selection.

    2026:
        Reserved evaluation, subject to prior inspection limitations.

Do not randomly shuffle observations across dates.

Purge overlapping label windows across temporal boundaries.

Group correlated rows from the same event.

Prevent the same filing from entering both training and validation through
different option styles or holding periods.

Use issuer-clustered uncertainty estimates.

Treat the previously viewed historical evaluation data as partially exposed.
A future untouched forward-test interval may be necessary for a clean final
assessment.

Suggested minimum research gates:

    500 usable options observations before exploratory tree training.
    100 distinct issuers where feasible.
    Both positive and negative labels adequately represented.
    Meaningful coverage across multiple market regimes.
    Enough independent validation observations to estimate uncertainty.

These are proposed development safeguards.

They do not guarantee statistical sufficiency.

If insufficient data exists, remain on transparent descriptive statistics
and simple baseline models.

## 5.6 Expected-value scoring

The desired production objective is expected net return.

A high win probability alone is insufficient.

Expected-value formula:

    EV =
        P(win) * average_net_win
        - P(loss) * average_absolute_net_loss

Example:

    P(win) = 0.60
    Average net win = 0.30
    Average absolute net loss = 0.20

    EV = 0.60 * 0.30 - 0.40 * 0.20
       = 0.10

Expected net return:

    +10% per trade under those hypothetical assumptions.

Alternative:

    Directly estimate expected net return using a regressor.

Evaluate both approaches independently.

Avoid subtracting spread and fees twice when training targets already
include execution costs.

Recommended evaluation metrics:

    Net expectancy
    Median net return
    Win rate
    Average winning return
    Average losing return
    Profit factor
    Maximum drawdown
    Brier score
    Log loss
    Probability calibration
    Precision at top K
    Coverage
    Distinct issuers
    Performance by catalyst family
    Performance by market regime
    Performance by DTE bucket
    Performance by calendar quarter

Compare all models against the same eligible opportunity universe.

## 5.7 P5 — Add shadow scoring

Primary existing integration file:

    catalyst_scanner.py

The exact production ranking and Discord-rendering function names must
be located before modification.

Suggested new integration functions:

    build_live_features(candidate)
    score_candidate_shadow(candidate, model)
    record_shadow_prediction(candidate, prediction)
    compare_shadow_to_baseline(...)
    render_research_context(...)

Recommended repository variables:

    MODEL_ENABLED=false
    MODEL_SHADOW_MODE=true
    MODEL_VERSION=...
    MODEL_MIN_EV=...
    MODEL_MIN_PROBABILITY=...

These are proposed variables and do not currently exist unless separately
verified.

Shadow mode behavior:

- Preserve existing alert eligibility.
- Preserve existing Discord delivery.
- Preserve existing Gemini request budgets.
- Calculate model predictions independently.
- Save every score with its model version.
- Record whether the candidate was ultimately alerted.
- Record future outcomes without modifying earlier predictions.
- Track opportunities the existing heuristic rejected when data permits.

Suggested prospective prediction fields:

    event_id
    prediction_timestamp
    model_version
    feature_schema_version
    heuristic_score
    gemini_score
    predicted_win_probability
    predicted_net_return
    decision_threshold
    baseline_alerted
    model_would_alert
    realized_net_return
    outcome_timestamp

The model should remain in shadow mode until its out-of-sample and
prospective performance supports a production change.

## 5.8 P6 — Discord integration

Potential future alert format:

    TICKER | CATALYST TYPE

    Direction: Bullish / Bearish
    Catalyst: Brief factual description
    Materiality: Quantified issuer-relative impact
    Heuristic score: Existing scanner score

    Historical sample: N independent observations
    Historical win rate: X%
    Median net return: X%
    Historical expectancy: X%

    Model probability: X%
    Estimated net expectancy: X%
    Model version: vX

    Contract characteristics:
    DTE range
    Maximum spread
    Entry reference
    Execution mode

    Evidence:
    SEC filing URL
    Supporting disclosure

Only populate numerical historical or model estimates when the supporting
data exists and passes predefined validation requirements.

Otherwise display:

    Insufficient historical evidence.

Premarket alerts cannot rely on a future regular-session option quote.

A future two-stage architecture may use:

    Stage 1:
        Premarket catalyst discovery and issuer-level ranking.

    Stage 2:
        Regular-session option liquidity and execution validation.

Keep both stages independently measurable.

## 5.9 Model workflow proposal

Suggested new workflow:

    .github/workflows/train_model.yml

Initially:

    workflow_dispatch only

Proposed sequence:

1. Check out main.
2. Restore historical-data in a separate worktree.
3. Restore catalyst-data research observations.
4. Install pinned research dependencies.
5. Validate schemas and feature timestamps.
6. Validate sample-size gates.
7. Build versioned training datasets.
8. Train baseline models.
9. Train LightGBM candidate.
10. Run temporal validation.
11. Generate evaluation reports.
12. Save versioned artifacts.
13. Require explicit model-promotion logic.

Suggested artifact structure:

    model-data/
    └── models/
        └── {MODEL_VERSION}/
            ├── classifier.txt
            ├── regressor.txt
            ├── feature_schema.json
            ├── training_metadata.json
            ├── validation_metrics.json
            ├── calibration.json
            └── report.md

Track:

    model_version
    training_commit
    dataset_version
    strategy_version
    feature_schema_version
    training_start
    training_end
    validation_start
    validation_end
    observation_count
    issuer_count
    dependency_versions
    random_seed

Do not allow an unsuccessful training run to overwrite the last validated
production model.

## 5.10 Immediate development checklist

[ ] Inspect actual main and data-branch trees.
[ ] Recover all workflow filenames.
[ ] Recover exact live research filenames and column names.
[ ] Recover exact Gemini and Discord environment-variable names.
[ ] Recover exact DoltHub database names and SQL queries.
[x] Audit existing study.choose() implementation. (Phase 1 historical replay)
[x] Audit historical_marks.py market-data loading. (Phase 1 historical replay)
[x] Add machine-readable missing-quote diagnostics. (Phase 1 historical replay)
[x] Preserve and version the original 7–14 DTE baseline.
[x] Expand SQL and Python eligibility to 7–45 DTE.
[ ] Add expiration-bucket reporting.
[x] Add regression tests for expiration boundaries.
[ ] Add exact-contract EOD quote retrieval.
[x] Separate EOD and intraday execution modes.
[ ] Verify splits and within-position symbol changes. Phase 1 uses as-filed entry symbols.
[ ] Reprocess eligible historical observations under the new version.
[ ] Measure actual contract coverage improvement.
[ ] Build an event-level research dataset.
[ ] Validate features for temporal leakage.
[ ] Compare deterministic and logistic-regression baselines.
[ ] Train LightGBM only when sufficient usable labels exist.
[ ] Validate and calibrate predictions.
[ ] Implement prospective shadow scoring.
[ ] Compare shadow performance against production alerts.
[ ] Modify live ranking only after evidence supports promotion.
[x] Document AGENTS.md agent rules and the global agent configuration.

## 5.11 Development constraints

Preserve the existing architecture where practical.

Prioritize:

    Simplicity
    Reproducibility
    Point-in-time correctness
    Realistic transaction costs
    Data coverage
    Expected value
    Forward validation
    Low infrastructure cost

Avoid:

    Excessive technical indicators
    Unnecessary AI calls
    Retrospective model knowledge
    Fabricated option prices
    Missing-data imputation as realized returns
    Training on future information
    Random temporal splits
    Automatic production model promotion
    Unversioned changes to historical strategy definitions
    Optimizing win rate at the expense of profitability

Current development status:

    Production SEC scanner: Deployed
    Discord alert pipeline: Deployed
    Prospective research tracking: Deployed
    Historical filing ingestion: Deployed
    Historical daily market observations: Deployed
    Historical options simulation: Deployed with limited coverage
    Intraday simulation engine: Implemented, synthetic tests only
    Historical minute-level provider: Pending
    7–45 DTE expansion: Pending
    Improved EOD quote coverage: Pending
    LightGBM training: Pending
    Calibrated model-assisted ranking: Pending
    Demonstrated profitable trading edge: Unproven
