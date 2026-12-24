"""Proactive Dilution Proximity Watchlist (research screen).

Deterministic, source-grounded screen for companies that may announce equity
financing before the dilution event. It reuses ``catalyst_scanner.fetch`` for
SEC requests, ``prices`` for DoltHub daily stock observations, and the existing
daily Discord webhook in ``scanner.py``. It makes no LLM calls, trades, or live
ranking changes.

Scores are unvalidated heuristics, not probabilities. Cash runway is an
estimate from public XBRL facts. Missing values are flagged, never fabricated;
incomplete candidates are retained for later re-evaluation. Point-in-time
snapshots are only updated by outcome tracking, using events strictly after the
snapshot timestamp (no look-ahead).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

import catalyst_scanner as c
import prices

UTC = timezone.utc
NY = ZoneInfo("America/New_York")
DEFAULT_STORE = Path(os.environ.get(
    "DILUTION_WATCHLIST_FILE", ".catalyst-state/dilution_watchlist.json"))
WATCHLIST_VERSION = 1
SYMBOL_RE = re.compile(r"^[A-Z]{1,5}$")

DEFAULT_CONFIG = {
    "min_market_cap": 500_000_000.0,
    "max_runway_months": 9.0,
    "weights": {
        "financial_urgency": 30,
        "financing_capacity": 25,
        "financing_intent": 35,
        "market_conditions": 10,
    },
    "status_bands": [
        [80, "HOT / IMMINENT"],
        [50, "WARMING UP"],
        [25, "ON RADAR"],
        [0, "LOW PRIORITY"],
    ],
    "min_display_score": 25,
    "max_display": 10,
    "discovery_hours": 96,
    "intent_lookback_days": 120,
    "offering_lookback_days": 90,
    "shelf_life_days": 3 * 365,
    "recent_effectiveness_days": 45,
    "stale_financial_days": 180,
    "stale_financial_penalty": 0.75,
    "refresh_hours": 12,
    "existing_refresh_hours": 72,
    "fact_cache_days": 7,
    "doc_cache_days": 14,
    "market_cache_hours": 12,
    "max_doc_inspections": 40,
    "max_companyfacts_per_run": 35,
    "max_profiles_per_run": 60,
    "backlog_max_age_days": 14,
    "max_runtime_seconds": 540,
    "max_consecutive_submission_errors": 5,
    "market_history_days": 45,
    "outcome_window_days": 30,
    "outcome_retry_hours": 12,
    "outcome_min_age_hours": 12,
    "retention_days": 365,
    "max_snapshots": 5000,
}

# SEC filing forms
REGISTRATION_FORMS = ("S-1", "S-1/A", "S-3", "S-3/A", "S-3ASR", "S-3ASR/A")
PROSPECTUS_FORMS = ("424B5", "424B4", "424B3", "424B1", "424B2")
OTHER_INTENT_FORMS = ("EFFECT", "RW")
# Primary registration/offering forms plus financing 8-Ks. Resale/debt
# prospectus forms (424B2/424B3) are still parsed for discovered companies but
# are not high-signal feed triggers by default (they would add ~80 CIKs/day).
DISCOVERY_FORMS = REGISTRATION_FORMS + ("424B5", "424B4", "EFFECT", "RW", "8-K")
FINANCING_8K_ITEMS = {"1.01", "2.03", "3.02", "7.01", "8.01"}
EQUITY_FINANCING_ITEMS = {"1.01", "3.02"}
EQUITY_KEYWORDS = re.compile(
    r"\b(?:common stock|shares of common|at[- ]the[- ]market|equity line|"
    r"registered direct|public offering|underwritten offering|private placement|"
    r"securities purchase agreement|equity purchase agreement|warrant[s]?|"
    r"pre[- ]funded|convertible notes?|convertible debentures?|"
    r"issuance of shares|sale of shares|offering of shares|equity securities)\b",
    re.I)
DEBT_ONLY = re.compile(
    r"\b(?:senior notes?|promissory note|credit agreement|revolving credit|"
    r"term loan|indenture|debt securities|commercial paper)\b", re.I)
RESALE_CUES = re.compile(
    r"\b(?:selling stockholders?|selling shareholders?|resale of|resale prospectus|"
    r"shares being offered by the selling)\b", re.I)
PRIMARY_CUES = re.compile(
    r"\b(?:we are offering|we may offer|we have agreed to sell|we have sold|"
    r"we are selling|issuer is offering|primary offering|we will issue)\b", re.I)
ATM_CUES = re.compile(r"\b(?:at[- ]the[- ]market|atm program|atm offering|sales agreement)\b", re.I)
PROCEEDS_RE = re.compile(
    r"(?:gross proceeds|net proceeds|aggregate offering price|offering of)\s*"
    r"(?:of|to the company of|approximately|up to)?\s*\$\s*"
    r"([\d][\d,]*(?:\.\d+)?)\s*(thousand|million|billion)?",
    re.I)
SHELF_CAPACITY_RE = re.compile(
    r"(?:maximum aggregate offering price|aggregate offering price)\s*(?:of|up to)?\s*"
    r"\$?\s*([\d][\d,]*(?:\.\d+)?)\s*(thousand|million|billion)?",
    re.I)
EQUITY_FINANCING_TYPE_CUES = (
    ("atm", ATM_CUES),
    ("registered_direct", re.compile(r"\bregistered direct\b", re.I)),
    ("equity_line", re.compile(r"\b(?:equity line|equity purchase agreement|committed equity facility)\b", re.I)),
    ("convertible", re.compile(r"\bconvertible (?:notes?|debentures?|senior notes?)\b", re.I)),
    ("warrant", re.compile(r"\b(?:warrant inducement|exercise of warrants?|warrant purchase agreement)\b", re.I)),
    ("public_equity", re.compile(r"\b(?:underwritten public offering|public offering of common stock|firm commitment offering)\b", re.I)),
    ("private_placement", re.compile(r"\b(?:private placement|securities purchase agreement)\b", re.I)),
)

# Financial XBRL tags, in priority order. Alternatives represent the same
# economic item, so only the first available tag is used (never summed).
COMBINED_LIQUIDITY_TAGS = (
    "CashCashEquivalentsAndShortTermInvestments",
    "CashAndCashEquivalentsAndShortTermInvestments",
)
CASH_TAGS = (
    "CashAndCashEquivalentsAtCarryingValue",
    "Cash",
    "CashAndDueFromBanks",
)
INVESTMENT_TAGS = (
    "ShortTermInvestments",
    "MarketableSecuritiesCurrent",
    "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
    "HeldToMaturitySecuritiesCurrent",
)
OCF_TAGS = (
    "NetCashProvidedByUsedInOperatingActivities",
    "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
)
PERIODIC_FORMS = {"10-Q", "10-K", "10-Q/A", "10-K/A"}


# ---------------------------------------------------------------------------
# Basic helpers


def iso(value=None):
    if value is None:
        value = datetime.now(UTC)
    if isinstance(value, str):
        return value
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def parse_ts(value):
    if isinstance(value, datetime):
        dt = value
    else:
        if not value:
            return None
        text = str(value)
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                dt = datetime.fromisoformat(text[:10])
            except ValueError:
                return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def parse_day(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.astimezone(UTC).date()
    if value:
        try:
            return date.fromisoformat(str(value)[:10])
        except ValueError:
            return None
    return None


def load_config(overrides=None):
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    env_map = {
        "DILUTION_WATCHLIST_MIN_MARKET_CAP": ("min_market_cap", float),
        "DILUTION_WATCHLIST_MAX_RUNWAY_MONTHS": ("max_runway_months", float),
        "DILUTION_WATCHLIST_MIN_SCORE": ("min_display_score", float),
        "DILUTION_WATCHLIST_MAX_DISPLAY": ("max_display", int),
    }
    for env_key, (key, cast) in env_map.items():
        if os.environ.get(env_key):
            try:
                cfg[key] = cast(os.environ[env_key])
            except ValueError:
                pass
    for source in (overrides or {},):
        for key, value in source.items():
            if key == "weights" and isinstance(value, dict):
                cfg["weights"].update(value)
            elif key == "status_bands":
                cfg[key] = value
            else:
                cfg[key] = value
    return cfg


def fetch_json(url, *, limit=12_000_000):
    raw = c.fetch(url, limit=limit)
    return json.loads(raw.decode("utf-8"))


def empty_store():
    return {
        "version": WATCHLIST_VERSION,
        "updated_at": None,
        "candidates": {},
        "snapshots": {},
        "submissions_cache": {},
        "facts_cache": {},
        "shares_cache": {},
        "doc_cache": {},
        "market_cache": {},
        "price_history_cache": {},
        "pending_facts": {},
        "discovery_backlog": {},
        "stats": {},
    }


def load_store(path=None):
    path = Path(path or DEFAULT_STORE)
    try:
        data = json.loads(path.read_text())
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except (FileNotFoundError, ValueError, OSError, json.JSONDecodeError):
        return empty_store()
    base = empty_store()
    for key, value in base.items():
        data.setdefault(key, value)
    for key, value in base.items():
        if isinstance(value, dict) and not isinstance(data.get(key), dict):
            data[key] = value
        elif isinstance(value, list) and not isinstance(data.get(key), list):
            data[key] = value
    if data.get("version") != WATCHLIST_VERSION:
        # Preserve unknown future/old data under a versioned backup key.
        data.setdefault("legacy_versions", {})[str(data.get("version"))] = {
            "updated_at": data.get("updated_at"),
        }
        data["version"] = WATCHLIST_VERSION
    return data


def save_store(store, path=None):
    path = Path(path or DEFAULT_STORE)
    path.parent.mkdir(parents=True, exist_ok=True)
    store["updated_at"] = iso()
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(store, separators=(",", ":"), sort_keys=True, default=str))
    tmp.replace(path)


def _safe_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_float(value):
    try:
        v = float(value)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _accession_dashes(accession):
    text = str(accession or "").replace("-", "")
    if len(text) == 18:
        return f"{text[:10]}-{text[10:12]}-{text[12:]}"
    return str(accession or "")


def _sec_archive_base(cik, accession):
    return (f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
            f"{str(accession).replace('-', '')}/")


def index_url_for(cik, accession):
    acc = _accession_dashes(accession)
    return _sec_archive_base(cik, accession) + acc + "-index.htm"


def document_url_for(cik, accession, primary_document):
    if not primary_document:
        return index_url_for(cik, accession)
    if re.match(r"^https?://", primary_document):
        return primary_document if c.sec_url(primary_document) else index_url_for(cik, accession)
    return urllib.parse.urljoin(_sec_archive_base(cik, accession), primary_document)


def edgar_company_url(cik):
    return ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK="
            f"{int(cik):010d}&type=&dateb=&owner=include&count=40")


# ---------------------------------------------------------------------------
# Submissions and filing metadata


def trim_submissions(raw):
    """Keep the fields needed for filing/registration/outcome analysis."""
    filings = raw.get("filings", {})
    recent = filings.get("recent", {}) if isinstance(filings, dict) else {}
    keys = ("accessionNumber", "filingDate", "acceptanceDateTime", "form",
            "fileNumber", "items", "primaryDocument", "reportDate")
    rows = []
    n = max((len(recent.get(k, [])) for k in keys), default=0)
    for i in range(n):
        row = {k: (recent.get(k, [""] * n)[i] if i < len(recent.get(k, [])) else "")
               for k in keys}
        if row.get("accessionNumber"):
            rows.append(row)
    return {
        "cik": str(_safe_int(raw.get("cik")) or raw.get("cik") or ""),
        "name": raw.get("name") or "",
        "tickers": raw.get("tickers") or [],
        "exchanges": raw.get("exchanges") or [],
        "sic": raw.get("sic") or "",
        "sicDescription": raw.get("sicDescription") or "",
        "fiscalYearEnd": raw.get("fiscalYearEnd") or "",
        "filings": rows,
    }


def submissions_url(cik):
    return f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json"


def companyfacts_url(cik):
    return f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json"


def companyconcept_url(cik, taxonomy, tag):
    return (f"https://data.sec.gov/api/xbrl/companyconcept/CIK{int(cik):010d}/"
            f"{taxonomy}/{tag}.json")


def get_submissions(cik, store, now, config, *, force=False):
    cik = str(_safe_int(cik) or cik)
    cache = store["submissions_cache"].get(cik) or {}
    fetched = parse_ts(cache.get("fetched_at"))
    ttl = timedelta(hours=float(config.get("refresh_hours", 12)))
    if not force and cache.get("data") and fetched and now - fetched < ttl:
        return cache["data"], True
    data = trim_submissions(fetch_json(submissions_url(cik)))
    store["submissions_cache"][cik] = {"fetched_at": iso(now), "data": data}
    return data, False


def get_shares_from_concept(cik, store, now, config):
    """Cheap share-count prefilter using the small companyconcept endpoint."""
    cik = str(_safe_int(cik) or cik)
    cache = store["shares_cache"].get(cik) or {}
    fetched = parse_ts(cache.get("fetched_at"))
    ttl = timedelta(days=float(config.get("fact_cache_days", 7)))
    if cache.get("shares") is not None and fetched and now - fetched < ttl:
        return cache.get("shares")
    try:
        raw = fetch_json(companyconcept_url(cik, "dei", "EntityCommonStockSharesOutstanding"),
                         limit=2_000_000)
        rows = raw.get("units", {}).get("shares", [])
    except Exception:
        # Do not cache a transient failure for the full financial TTL.
        store["shares_cache"][cik] = {"fetched_at": iso(now), "shares": None,
                                      "error": True}
        return None
    shares = None
    best = None
    for row in rows:
        try:
            val = float(row.get("val"))
            filed = date.fromisoformat(row.get("filed", ""))
            end = date.fromisoformat(row.get("end", ""))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(val) or val <= 0 or filed > now.date():
            continue
        key = (end, filed)
        if best is None or key >= best:
            best = key
            shares = val
    store["shares_cache"][cik] = {"fetched_at": iso(now), "shares": shares}
    return shares


def filing_records(submissions, cik):
    out = []
    for row in submissions.get("filings", []):
        acc = str(row.get("accessionNumber") or "")
        form = str(row.get("form") or "").strip()
        if not acc or not form:
            continue
        filing_date = parse_day(row.get("filingDate"))
        acceptance = parse_ts(row.get("acceptanceDateTime"))
        acceptance_estimated = False
        if acceptance is None and filing_date is not None:
            # Date-only metadata: retain an end-of-day marker but flag it so
            # point-in-time logic can exclude same-day ordering ambiguity.
            acceptance = datetime.combine(filing_date, datetime.max.time().replace(
                microsecond=0), tzinfo=UTC)
            acceptance_estimated = True
        out.append({
            "accession": acc,
            "form": form,
            "filing_date": filing_date.isoformat() if filing_date else None,
            "acceptance": iso(acceptance) if acceptance else None,
            "acceptance_estimated": acceptance_estimated,
            "file_number": str(row.get("fileNumber") or ""),
            "items": [x.strip() for x in str(row.get("items") or "").split(",") if x.strip()],
            "primary_document": str(row.get("primaryDocument") or ""),
            "report_date": str(row.get("reportDate") or ""),
            "cik": str(int(cik)),
            "index_url": index_url_for(cik, acc),
            "document_url": document_url_for(cik, acc, row.get("primaryDocument")),
        })
    return out


def _filing_available(filing, now):
    """True only when a filing is known to exist at the supplied time.

    Date-only filings on the current UTC day are excluded because their
    intraday acceptance order is unknown; this prevents same-day look-ahead.
    """
    day = parse_day(filing.get("filing_date"))
    if day is None or day > now.date():
        return False
    if filing.get("acceptance_estimated"):
        return day < now.date()
    ts = parse_ts(filing.get("acceptance"))
    if ts is None:
        return day < now.date()
    return ts <= now


# ---------------------------------------------------------------------------
# XBRL financial extraction and cash runway


def _fact_base_ok(row, now):
    if not isinstance(row, dict):
        return False
    try:
        filed = date.fromisoformat(str(row.get("filed") or "")[:10])
    except ValueError:
        return False
    if filed > now.date():
        return False
    if row.get("form") not in PERIODIC_FORMS:
        return False
    val = _parse_float(row.get("val"))
    if val is None:
        return False
    return True


def _unit_rows(facts, group, tag, unit="USD"):
    try:
        return facts.get("facts", {}).get(group, {}).get(tag, {}).get("units", {}).get(unit, [])
    except AttributeError:
        return []


def _resolved_instant_map(facts, tag, now):
    """Resolve balance-sheet facts by end date; later filings/amendments win.

    If two different values for the same end date share the latest filed date,
    that period is ambiguous and omitted rather than guessed.
    """
    buckets = {}
    for row in _unit_rows(facts, "us-gaap", tag):
        if not _fact_base_ok(row, now):
            continue
        start = row.get("start")
        end = parse_day(row.get("end"))
        filed = parse_day(row.get("filed"))
        if end is None or filed is None or end > now.date():
            continue
        if start and parse_day(start) != end:
            continue
        val = _parse_float(row.get("val"))
        buckets.setdefault(end, []).append({
            "value": val, "filed": filed, "form": row.get("form"),
            "accn": row.get("accn"), "tag": tag,
        })
    out = {}
    for end, rows in buckets.items():
        max_filed = max(r["filed"] for r in rows)
        latest = [r for r in rows if r["filed"] == max_filed]
        values = {round(r["value"], 2) for r in latest}
        if len(values) > 1:
            continue
        out[end] = dict(latest[0])
    return out


def extract_balance_sheet(facts, now):
    """Extract unrestricted cash + at most one liquid-investment tag.

    Returns a dict with dates/sources/methods and an explicit missing list.
    Alternatives are selected by priority, never summed, to avoid double
    counting cash and short-term investments.
    """
    combined_maps = {tag: _resolved_instant_map(facts, tag, now)
                     for tag in COMBINED_LIQUIDITY_TAGS}
    cash_maps = {tag: _resolved_instant_map(facts, tag, now) for tag in CASH_TAGS}
    inv_maps = {tag: _resolved_instant_map(facts, tag, now) for tag in INVESTMENT_TAGS}

    combined_ends = [e for m in combined_maps.values() for e in m]
    cash_ends = [e for m in cash_maps.values() for e in m]
    candidate_ends = combined_ends + cash_ends
    if not candidate_ends:
        return {
            "balance_date": None, "balance_filed": None, "balance_form": None,
            "balance_accession": None, "cash": None, "investments": None,
            "liquidity": None, "tags": [], "method": None,
            "missing": ["cash"], "notes": ["No balance-sheet cash fact found"],
        }
    balance_date = max(candidate_ends)
    notes = []
    chosen = None
    for tag in COMBINED_LIQUIDITY_TAGS:
        row = combined_maps[tag].get(balance_date)
        if row:
            chosen = {"method": "combined_tag", "tag": tag, **row}
            break
    if chosen is None:
        cash_row, cash_tag = None, None
        for tag in CASH_TAGS:
            row = cash_maps[tag].get(balance_date)
            if row:
                cash_row, cash_tag = row, tag
                break
        if cash_row is None:
            # Latest combined date may not have cash; fall back to latest cash end.
            latest_cash_end = max(cash_ends) if cash_ends else None
            if latest_cash_end is not None:
                balance_date = latest_cash_end
                for tag in CASH_TAGS:
                    row = cash_maps[tag].get(balance_date)
                    if row:
                        cash_row, cash_tag = row, tag
                        break
        if cash_row is None:
            return {
                "balance_date": balance_date.isoformat(),
                "balance_filed": None, "balance_form": None,
                "balance_accession": None, "cash": None, "investments": None,
                "liquidity": None, "tags": [], "method": None,
                "missing": ["cash"],
                "notes": ["Cash tag missing at latest balance date"],
            }
        inv_row, inv_tag = None, None
        for tag in INVESTMENT_TAGS:
            row = inv_maps[tag].get(balance_date)
            if row:
                inv_row, inv_tag = row, tag
                break
        cash = max(0.0, cash_row["value"])
        investments = max(0.0, inv_row["value"]) if inv_row else 0.0
        tags = [{"tag": cash_tag, **{k: str(v) if isinstance(v, date) else v
                                     for k, v in cash_row.items() if k != "tag"}}]
        if inv_row:
            tags.append({"tag": inv_tag, **{k: str(v) if isinstance(v, date) else v
                                            for k, v in inv_row.items() if k != "tag"}})
        return {
            "balance_date": balance_date.isoformat(),
            "balance_filed": cash_row["filed"].isoformat(),
            "balance_form": cash_row["form"],
            "balance_accession": cash_row["accn"],
            "cash": cash,
            "investments": investments,
            "liquidity": cash + investments,
            "tags": tags,
            "method": "cash_plus_selected_short_term_investments",
            "missing": [],
            "notes": notes,
        }
    balance_date = max(e for e in combined_ends if e in combined_maps.get(chosen["tag"], {}))
    value = max(0.0, chosen["value"])
    return {
        "balance_date": balance_date.isoformat(),
        "balance_filed": chosen["filed"].isoformat(),
        "balance_form": chosen["form"],
        "balance_accession": chosen["accn"],
        "cash": None,
        "investments": None,
        "liquidity": value,
        "tags": [{"tag": chosen["tag"], "value": chosen["value"],
                  "filed": chosen["filed"].isoformat(), "form": chosen["form"],
                  "accession": chosen["accn"]}],
        "method": "combined_cash_and_investments_tag",
        "missing": [],
        "notes": ["Combined cash/investments tag used; not added to separate cash"],
    }


def _duration_rows(facts, tag, now):
    """Resolve duration facts by (start,end), latest amendment wins."""
    buckets = {}
    for row in _unit_rows(facts, "us-gaap", tag):
        if not _fact_base_ok(row, now):
            continue
        start = parse_day(row.get("start"))
        end = parse_day(row.get("end"))
        filed = parse_day(row.get("filed"))
        if start is None or end is None or filed is None or end <= start or end > now.date():
            continue
        days = (end - start).days
        if not 20 <= days <= 400:
            continue
        val = _parse_float(row.get("val"))
        if val is None:
            continue
        buckets.setdefault((start, end), []).append({
            "value": val, "filed": filed, "form": row.get("form"),
            "accn": row.get("accn"), "tag": tag, "start": start, "end": end,
            "days": days,
        })
    out = {}
    for key, rows in buckets.items():
        max_filed = max(r["filed"] for r in rows)
        latest = [r for r in rows if r["filed"] == max_filed]
        if len({round(r["value"], 2) for r in latest}) > 1:
            continue
        out[key] = dict(latest[0])
    return out


def _derive_quarters(rows):
    """Convert reported YTD durations to standalone quarters.

    Direct ~3-month facts are preferred. YTD differences require the same
    fiscal-year start and consecutive period ends ~one quarter apart, so Q2/Q3
    and Q4 (FY minus 9-month YTD) can be derived without mixing fiscal years.
    """
    by_end = {}
    warnings = []
    # Direct quarters first.
    for info in sorted(rows.values(), key=lambda x: (x["end"], x["filed"])):
        if 70 <= info["days"] <= 105:
            existing = by_end.get(info["end"])
            if existing is None or info["filed"] >= existing["filed"]:
                item = dict(info, method="reported_quarter",
                            start=info["start"].isoformat(), end=info["end"].isoformat())
                if existing and abs(existing["value"] - item["value"]) > 1:
                    warnings.append(f"quarter conflict at {info['end']}; latest filed used")
                by_end[info["end"]] = item
    # Group all durations by fiscal-year start so Q1 -> 6-month YTD yields Q2.
    groups = {}
    for info in rows.values():
        groups.setdefault(info["start"], []).append(info)
    for start, group in groups.items():
        ordered = sorted(group, key=lambda x: (x["end"], x["filed"]))
        for prev, cur in zip(ordered, ordered[1:]):
            gap = (cur["end"] - prev["end"]).days
            if 70 <= gap <= 105 and 110 < cur["days"] <= 400 and prev["days"] < cur["days"]:
                value = cur["value"] - prev["value"]
                item = {
                    "value": value,
                    "filed": max(cur["filed"], prev["filed"]),
                    "form": cur["form"],
                    "accn": cur["accn"],
                    "tag": cur["tag"],
                    "method": "ytd_difference",
                    "start": prev["end"].isoformat(),
                    "end": cur["end"].isoformat(),
                    "sources": [prev["accn"], cur["accn"]],
                    "days": gap,
                }
                existing = by_end.get(cur["end"])
                if existing is None:
                    by_end[cur["end"]] = item
                elif abs(existing["value"] - value) <= 1:
                    continue
                elif existing.get("method") == "reported_quarter" and existing["filed"] >= item["filed"]:
                    continue
                elif item["filed"] > existing["filed"]:
                    warnings.append(f"quarter conflict at {cur['end']}; derived YTD value used")
                    by_end[cur["end"]] = item
    return by_end, warnings


def extract_operating_cash_flow(facts, now):
    """Extract signed OCF and compute runway inputs from standalone quarters."""
    chosen_tag, rows = None, {}
    best_key = None
    # Prefer the priority tag, but if it only has stale data while an
    # alternative tag has a more recent period, use the more recent tag.
    for idx, tag in enumerate(OCF_TAGS):
        candidate = _duration_rows(facts, tag, now)
        if not candidate:
            continue
        latest_end = max(x["end"] for x in candidate.values())
        key = (latest_end, -idx)
        if best_key is None or key > best_key:
            best_key = key
            chosen_tag, rows = tag, candidate
    if not rows:
        return {
            "ocf_tag": None, "quarters": [], "quarterly_ocf": None,
            "monthly_burn": None, "ocf_status": "missing",
            "quarters_used": 0, "method": None, "missing": ["operating_cash_flow"],
            "notes": ["No operating cash flow duration fact found"],
        }
    quarters, warnings = _derive_quarters(rows)
    ordered = [quarters[e] for e in sorted(quarters)]
    selected = []
    if ordered:
        latest = ordered[-1]
        selected = [latest]
        if len(ordered) >= 2:
            prev = ordered[-2]
            gap = (parse_day(latest["end"]) - parse_day(prev["end"])).days
            if 70 <= gap <= 105:
                selected = [prev, latest]
            else:
                warnings.append("latest two standalone quarters are not consecutive; used latest quarter")
        method = "two_standalone_quarters" if len(selected) == 2 else "single_standalone_quarter"
        avg_q = mean(q["value"] for q in selected)
        quarters_used = len(selected)
    else:
        # Fallback: latest 6-month/9-month/12-month signed cash flow averaged monthly.
        latest = max(rows.values(), key=lambda x: (x["end"], x["filed"]))
        months = max(1.0, latest["days"] / 30.4375)
        avg_q = latest["value"] / months * 3.0
        selected = [dict(latest, method="period_average_fallback")]
        method = "period_average_fallback"
        quarters_used = 0
        warnings.append("standalone quarters unavailable; used period average as lower-confidence fallback")
    if avg_q >= 0:
        status = "positive"
        monthly_burn = 0.0
        notes = warnings + ["Operating cash flow non-negative; classified separately, not treated as burn"]
    else:
        status = "negative"
        monthly_burn = -avg_q / 3.0
        notes = warnings
    return {
        "ocf_tag": chosen_tag,
        "quarters": [{
            "start": q["start"], "end": q["end"], "value": q["value"],
            "method": q.get("method"), "filed": q["filed"].isoformat()
            if isinstance(q["filed"], date) else q["filed"],
            "form": q["form"], "accession": q["accn"],
            "sources": q.get("sources"),
        } for q in selected],
        "quarterly_ocf": avg_q,
        "monthly_burn": monthly_burn,
        "ocf_status": status,
        "quarters_used": quarters_used,
        "method": method,
        "missing": [],
        "notes": notes,
    }


def extract_financials(facts, now):
    balance = extract_balance_sheet(facts, now)
    ocf = extract_operating_cash_flow(facts, now)
    missing = list(dict.fromkeys(balance["missing"] + ocf["missing"]))
    if balance["liquidity"] is None:
        missing.append("liquidity")
    if ocf["ocf_status"] == "positive":
        runway = None
        runway_status = "positive_ocf"
        method = "positive_ocf_no_burn"
    elif ocf["monthly_burn"] and ocf["monthly_burn"] > 0 and balance["liquidity"] is not None:
        runway = balance["liquidity"] / ocf["monthly_burn"]
        runway_status = "estimated_negative_ocf"
        method = "liquidity / average_monthly_operating_burn"
    else:
        runway = None
        runway_status = "missing"
        missing.append("runway")
        method = None
    # Also collect current shares from company facts (cover page is preferred).
    shares = None
    share_info = None
    dei = facts.get("facts", {}).get("dei", {}).get("EntityCommonStockSharesOutstanding", {})
    rows = dei.get("units", {}).get("shares", [])
    best = None
    for row in rows:
        try:
            val = float(row.get("val"))
            filed = date.fromisoformat(str(row.get("filed"))[:10])
            end = date.fromisoformat(str(row.get("end"))[:10])
        except (TypeError, ValueError):
            continue
        if val <= 0 or filed > now.date():
            continue
        key = (end, filed)
        if best is None or key >= best:
            best = key
            shares = val
            share_info = {"tag": "dei:EntityCommonStockSharesOutstanding",
                          "end": end.isoformat(), "filed": filed.isoformat(),
                          "form": row.get("form"), "accession": row.get("accn")}
    return {
        "balance": balance,
        "ocf": ocf,
        "liquidity": balance["liquidity"],
        "monthly_burn": ocf["monthly_burn"],
        "runway_months": runway,
        "runway_status": runway_status,
        "runway_method": method,
        "missing": list(dict.fromkeys(missing)),
        "shares_outstanding": shares,
        "shares_source": share_info,
        "as_of_filed": balance["balance_filed"],
        "balance_date": balance["balance_date"],
    }


def get_financials(cik, store, now, config, submissions, *, force=False):
    """Return (financials, fetched_fresh) using a trimmed persistent cache."""
    cik = str(_safe_int(cik) or cik)
    cache = store["facts_cache"].get(cik) or {}
    fetched = parse_ts(cache.get("fetched_at"))
    ttl = timedelta(days=float(config.get("fact_cache_days", 7)))
    latest_periodic = None
    for row in submissions.get("filings", []):
        if row.get("form") in ("10-K", "10-K/A", "10-Q", "10-Q/A"):
            acc = parse_ts(row.get("acceptanceDateTime")) or parse_day(row.get("filingDate"))
            if isinstance(acc, date) and not isinstance(acc, datetime):
                acc = datetime.combine(acc, datetime.max.time(), tzinfo=UTC)
            if acc and (latest_periodic is None or acc > latest_periodic):
                latest_periodic = acc
    stale_by_new_report = (latest_periodic is not None and fetched is not None
                           and latest_periodic > fetched)
    if not force and cache.get("financials") and fetched and now - fetched < ttl and not stale_by_new_report:
        return cache["financials"], True
    try:
        raw = fetch_json(companyfacts_url(cik))
        facts = cache.get("financials")
        if raw:
            facts = extract_financials(raw, now)
        store["facts_cache"][cik] = {
            "fetched_at": iso(now),
            "financials": facts,
            "latest_periodic_acceptance": iso(latest_periodic) if latest_periodic else None,
        }
        return facts, False
    except Exception:
        if cache.get("financials"):
            stale = dict(cache["financials"])
            stale["stale_cache"] = True
            stale.setdefault("missing", [])
            if "financial_data_refresh_failed" not in stale["missing"]:
                stale["missing"] = stale["missing"] + ["financial_data_refresh_failed"]
            return stale, True
        return {
            "balance": {"liquidity": None, "balance_date": None, "missing": ["cash"],
                        "notes": []},
            "ocf": {"ocf_status": "missing", "monthly_burn": None, "missing": ["operating_cash_flow"],
                    "notes": []},
            "liquidity": None, "monthly_burn": None, "runway_months": None,
            "runway_status": "missing", "runway_method": None,
            "missing": ["cash", "operating_cash_flow", "runway"],
            "shares_outstanding": cache.get("financials", {}).get("shares_outstanding"),
            "shares_source": None, "as_of_filed": None, "balance_date": None,
            "fetch_error": True,
        }


# ---------------------------------------------------------------------------
# SEC filing document parsing (cached parsed metadata, not full text)


def _amount(value, unit):
    scale = {"thousand": 1e3, "million": 1e6, "billion": 1e9}.get((unit or "").lower(), 1)
    return float(value.replace(",", "")) * scale


def parse_document_text(form, text, filing=None):
    """Deterministically extract financing metadata from filing text."""
    clean = " ".join(str(text or "").split())
    found_keywords = sorted({m.group(0).lower() for m in EQUITY_KEYWORDS.finditer(clean)})
    debt_hits = {m.group(0).lower() for m in DEBT_ONLY.finditer(clean)}
    resale = bool(RESALE_CUES.search(clean[:60_000]))
    primary = bool(PRIMARY_CUES.search(clean[:60_000]))
    if resale and not primary:
        offering_mode = "resale"
    elif resale and primary:
        offering_mode = "mixed"
    elif primary:
        offering_mode = "primary"
    else:
        offering_mode = "unknown"
    financing_type = None
    for name, pattern in EQUITY_FINANCING_TYPE_CUES:
        if pattern.search(clean[:80_000]):
            financing_type = name
            break
    if not financing_type:
        if form.startswith("S-1") or form.startswith("S-3"):
            financing_type = "shelf_registration"
        elif form == "424B3" and resale:
            financing_type = "resale_prospectus"
        elif form in ("424B5", "424B4", "424B1", "424B2"):
            financing_type = "public_equity"
    is_equity = bool(found_keywords) and not (debt_hits and not found_keywords)
    if debt_hits and not found_keywords:
        financing_type = "debt"
    shelf_capacity = None
    shelf_quote = None
    match = SHELF_CAPACITY_RE.search(clean[:100_000])
    if match:
        amount = _amount(match.group(1), match.group(2))
        if 0 < amount < 1e14:
            shelf_capacity = amount
            start = max(0, match.start() - 40)
            shelf_quote = clean[start:match.end() + 40]
    proceeds = None
    proceeds_quote = None
    proceeds_reliable = False
    # Look for an explicit gross proceeds figure shortly after "gross proceeds"
    # (e.g. "gross proceeds to us are expected to be approximately $50 million").
    scan = clean[:100_000]
    for m in re.finditer(r"gross proceeds", scan, re.I):
        window = scan[m.end():m.end() + 200]
        am = re.search(r"\$\s*([\d][\d,]*(?:\.\d+)?)\s*(thousand|million|billion)?", window, re.I)
        if not am:
            continue
        between = window[:am.start() + 20]
        before = scan[max(0, m.start() - 70):m.start()]
        if re.search(r"\b(?:up to|may|might|could|if|potential|maximum|subject to|would|no|not)\b",
                     before + " " + between, re.I):
            continue
        amount = _amount(am.group(1), am.group(2))
        if not 0 < amount < 1e14:
            continue
        proceeds = amount
        proceeds_quote = scan[max(0, m.start() - 60):m.end() + am.end() + 40][:280]
        proceeds_reliable = True
        break
    if proceeds is None:
        # Also support "$X million in gross proceeds" ordering.
        for m in re.finditer(
                r"\$\s*([\d][\d,]*(?:\.\d+)?)\s*(thousand|million|billion)?"
                r"[^.]{0,45}?gross proceeds", scan, re.I):
            amount = _amount(m.group(1), m.group(2))
            before = scan[max(0, m.start() - 50):m.start()]
            if not 0 < amount < 1e14 or re.search(
                    r"\b(?:up to|may|might|could|if|potential|maximum|subject to|would|not)\b",
                    before + " " + scan[m.start():m.end()], re.I):
                continue
            proceeds = amount
            proceeds_quote = scan[max(0, m.start() - 60):m.end() + 50][:280]
            proceeds_reliable = True
            break
    stage = "filed"
    if form in ("424B5", "424B4", "424B1", "424B2"):
        stage = "priced_or_completed"
    elif form in ("424B3",):
        stage = "resale_or_final_prospectus"
    elif form.startswith("8-K"):
        if filing and "3.02" in (filing.get("items") or []):
            stage = "completed_or_unregistered_sale"
        elif re.search(r"\b(?:has sold|we sold|completed|closed the offering|issued and sold)\b", clean[:60_000], re.I):
            stage = "completed_or_unregistered_sale"
        elif re.search(r"\b(?:entered into|has entered into|agreement|may sell|at[- ]the[- ]market|up to)\b",
                       clean[:60_000], re.I):
            stage = "announced_or_potential"
    elif form.startswith(("S-1", "S-3")):
        stage = "registered_potential"
    actual_new_shares = bool(
        form in ("424B5", "424B4", "424B1", "424B2") and offering_mode != "resale"
        or form.startswith("8-K") and stage == "completed_or_unregistered_sale"
        and offering_mode != "resale")
    potential_new_shares = bool(
        form.startswith(("S-1", "S-3")) or form == "424B3" and resale
        or form.startswith("8-K") and stage == "announced_or_potential"
        or ATM_CUES.search(clean[:80_000]) or "warrant" in found_keywords)
    return {
        "form": form,
        "equity_keyword": bool(found_keywords),
        "equity_keywords": found_keywords[:8],
        "debt_keywords": sorted(debt_hits)[:5],
        "is_equity_financing": is_equity,
        "offering_mode": offering_mode,
        "primary": primary,
        "resale": resale,
        "financing_type": financing_type,
        "stage": stage,
        "actual_new_shares": actual_new_shares,
        "potential_new_shares": potential_new_shares,
        "shelf_capacity": shelf_capacity,
        "shelf_capacity_quote": shelf_quote,
        "gross_proceeds": proceeds if proceeds_reliable else None,
        "gross_proceeds_quote": proceeds_quote,
        "gross_proceeds_reliable": proceeds_reliable,
        "atm": bool(ATM_CUES.search(clean[:80_000])),
    }


def get_doc_analysis(cik, filing, store, now, config, budget=None):
    """Fetch and parse a single filing's primary document, cached by accession."""
    acc = filing["accession"]
    cache = store["doc_cache"].get(acc)
    fetched = parse_ts(cache.get("fetched_at")) if cache else None
    ttl = timedelta(days=float(config.get("doc_cache_days", 14)))
    if cache and fetched and now - fetched < ttl and "analysis" in cache:
        return cache["analysis"]
    if budget is not None:
        if budget.get("docs", 0) >= int(config.get("max_doc_inspections", 40)):
            return {"error": "doc_budget_exhausted", "form": filing["form"],
                    "accession": acc}
        budget["docs"] = budget.get("docs", 0) + 1
    url = filing.get("document_url") or index_url_for(cik, acc)
    try:
        raw = c.fetch(url)
        text = c.Page(raw.decode("utf-8", "replace")).text[:140_000]
        analysis = parse_document_text(filing["form"], text, filing)
        analysis.update({"accession": acc, "fetched_at": iso(now), "error": None,
                         "source_url": url, "text_chars": len(text)})
        store["doc_cache"][acc] = {"fetched_at": iso(now), "analysis": analysis}
        return analysis
    except Exception as exc:
        return {"error": type(exc).__name__, "form": filing["form"],
                "accession": acc, "source_url": url}


# ---------------------------------------------------------------------------
# Registration, offering, and financing-intent intelligence


def _filing_ts(filing):
    ts = parse_ts(filing.get("acceptance"))
    if ts:
        return ts
    day = parse_day(filing.get("filing_date"))
    if day:
        return datetime.combine(day, datetime.max.time().replace(microsecond=0), tzinfo=UTC)
    return None


def _filing_day(filing):
    return parse_day(filing.get("filing_date")) or (
        parse_ts(filing.get("acceptance")).date() if parse_ts(filing.get("acceptance")) else None)


def analyze_registrations(filings, docs, now, config):
    """Build registration lifecycle state from submissions + parsed docs.

    EFFECT filings are matched to registration statements strictly by SEC file
    number. S-3ASR is auto-effective on filing. Withdrawals, expiry estimates,
    amendments, and potential exhaustion are tracked with explicit uncertainty.
    """
    shelf_days = int(config.get("shelf_life_days", 3 * 365))
    filings = [f for f in filings if _filing_available(f, now)]
    reg_groups = {}
    for filing in filings:
        form = filing.get("form", "")
        if form in REGISTRATION_FORMS:
            key = filing.get("file_number") or filing["accession"]
            reg_groups.setdefault(key, []).append(filing)
    effects = {}
    withdrawals = {}
    offerings_by_file = {}
    for filing in filings:
        form = filing.get("form", "")
        fn = filing.get("file_number") or ""
        if form == "EFFECT" and fn:
            effects.setdefault(fn, []).append(filing)
        elif form == "RW" and fn:
            withdrawals.setdefault(fn, []).append(filing)
        elif form in PROSPECTUS_FORMS and fn:
            offerings_by_file.setdefault(fn, []).append(filing)
    registrations = []
    for key, group in reg_groups.items():
        group = sorted(group, key=lambda x: (_filing_ts(x) or datetime.min.replace(tzinfo=UTC)))
        latest = group[-1]
        base_form = latest["form"].replace("/A", "")
        latest_ts = _filing_ts(latest)
        latest_day = _filing_day(latest) or now.date()
        doc = docs.get(latest["accession"], {})
        # Earlier filing's parsed capacity may exist if latest amendment unparsed.
        capacity = doc.get("shelf_capacity")
        capacity_quote = doc.get("shelf_capacity_quote")
        capacity_source = latest["accession"] if capacity is not None else None
        if capacity is None:
            for f in reversed(group):
                d = docs.get(f["accession"], {})
                if d.get("shelf_capacity") is not None:
                    capacity = d["shelf_capacity"]
                    capacity_quote = d.get("shelf_capacity_quote")
                    capacity_source = f["accession"]
                    break
        mode = doc.get("offering_mode") or "unknown"
        if mode == "unknown":
            for f in reversed(group):
                d = docs.get(f["accession"], {})
                if d.get("offering_mode") and d["offering_mode"] != "unknown":
                    mode = d["offering_mode"]
                    break
        rw_list = withdrawals.get(key, []) if key else []
        rw_after = [f for f in rw_list if (_filing_ts(f) or datetime.min.replace(tzinfo=UTC)) >=
                    (_filing_ts(group[0]) or datetime.min.replace(tzinfo=UTC))]
        eff_list = sorted(effects.get(key, []) if key else [],
                          key=lambda x: _filing_ts(x) or datetime.min.replace(tzinfo=UTC))
        eff_after = [f for f in eff_list
                     if (_filing_ts(f) or datetime.min.replace(tzinfo=UTC)) >=
                     (latest_ts or datetime.min.replace(tzinfo=UTC))]
        status = "pending"
        status_detail = "Pending effectiveness"
        effective_date = None
        auto = base_form == "S-3ASR"
        if auto and not rw_after:
            status = "effective_auto"
            status_detail = "S-3ASR automatically effective on filing"
            effective_date = latest_day if latest_day <= now.date() else None
        elif eff_after and not rw_after:
            status = "effective"
            status_detail = "EFFECT notice matched by file number"
            eff_day = _filing_day(eff_after[0]) or latest_day
            effective_date = eff_day.isoformat()
        elif rw_after:
            status = "withdrawn"
            status_detail = "Withdrawal (RW) matched by file number"
        expired_estimate = False
        if effective_date and status in ("effective", "effective_auto"):
            eff_day = parse_day(effective_date)
            if eff_day and (now.date() - eff_day).days > shelf_days:
                status = "expired"
                status_detail = f"Shelf older than {shelf_days} days (expiry estimate)"
                expired_estimate = True
        # Estimate exhaustion only when capacity and offering sizes are reliable.
        offer_rows = offering_rows_for_file(offerings_by_file.get(key, []), docs)
        used = sum(o["offering_size"] for o in offer_rows
                   if o.get("offering_size") and o.get("primary_or_resale") != "resale")
        exhausted_estimate = False
        if status in ("effective", "effective_auto") and capacity and used >= 0.95 * capacity:
            status = "exhausted"
            status_detail = "Priced primary offerings reach reported shelf capacity (estimate)"
            exhausted_estimate = True
        registrations.append({
            "file_number": key if key.startswith("333-") else None,
            "key": key,
            "form": latest["form"],
            "base_form": base_form,
            "status": status,
            "status_detail": status_detail,
            "auto_effective": bool(auto),
            "filing_date": latest_day.isoformat(),
            "acceptance": latest.get("acceptance"),
            "accession": latest["accession"],
            "index_url": latest.get("index_url"),
            "document_url": latest.get("document_url"),
            "effective_date": effective_date,
            "age_days": max(0, (now.date() - latest_day).days),
            "shelf_capacity": capacity,
            "shelf_capacity_quote": capacity_quote,
            "shelf_capacity_source": capacity_source,
            "shelf_capacity_confidence": "reported_text" if capacity is not None else "unknown",
            "offering_mode": mode,
            "amendments": [f["accession"] for f in group if f["form"].endswith("/A")],
            "superseded_accessions": [f["accession"] for f in group[:-1]],
            "effect_accessions": [f["accession"] for f in eff_list],
            "withdrawal_accessions": [f["accession"] for f in rw_after],
            "expired_estimate": expired_estimate,
            "exhausted_estimate": exhausted_estimate,
            "superseded_estimate": False,
            "estimated_used_capacity": used if capacity else None,
            "offering_count": len(offer_rows),
            "status_uncertain": capacity is None and status not in ("pending", "withdrawn"),
        })
    registrations.sort(key=lambda r: (r["filing_date"] or "", r["accession"] or ""), reverse=True)

    # An older still-pending registration is likely superseded only when a
    # newer registration of the same base form exists. This is an estimate and
    # stays explicitly flagged; multiple effective shelves are not collapsed.
    for idx, reg in enumerate(registrations):
        if reg["status"] != "pending":
            continue
        reg_day = parse_day(reg.get("filing_date"))
        newer = [r for r in registrations[:idx]
                 if r.get("key") != reg.get("key")
                 and r.get("base_form") == reg.get("base_form")
                 and r.get("status") in ("pending", "effective", "effective_auto")
                 and reg_day is not None
                 and (parse_day(r.get("filing_date")) or date.min) > reg_day]
        if newer:
            reg["status"] = "superseded_estimate"
            reg["status_detail"] = (
                f"Pending registration superseded by newer {newer[0]['form']} "
                f"(estimate; {newer[0].get('filing_date')})")
            reg["superseded_estimate"] = True

    recent_cutoff = now.date() - timedelta(days=int(config.get("offering_lookback_days", 90)))
    recent_offerings = []
    for filing in filings:
        if filing.get("form") not in PROSPECTUS_FORMS:
            continue
        day = _filing_day(filing)
        if day is None or day < recent_cutoff or day > now.date():
            continue
        doc = docs.get(filing["accession"], {})
        record = _offering_record(filing, doc)
        if record.get("financing_type") == "debt":
            continue
        recent_offerings.append(record)
    recent_offerings.sort(key=lambda r: (r["filing_date"] or "", r["accession"] or ""), reverse=True)

    intent_cutoff = now.date() - timedelta(days=int(config.get("intent_lookback_days", 120)))
    recent_8ks = []
    for filing in filings:
        if filing.get("form") not in ("8-K", "8-K/A"):
            continue
        day = _filing_day(filing)
        if day is None or day < intent_cutoff or day > now.date():
            continue
        items = set(filing.get("items") or [])
        doc = docs.get(filing["accession"], {})
        has_equity_from_doc = doc.get("is_equity_financing") and doc.get("financing_type") != "debt"
        if not (items & EQUITY_FINANCING_ITEMS or has_equity_from_doc):
            continue
        if not doc and items & EQUITY_FINANCING_ITEMS:
            # Items alone are evidence of a financing event, but doc uncertainty
            # is recorded; debt-only filings are excluded when parsed.
            pass
        if doc.get("debt_keywords") and not doc.get("equity_keyword"):
            continue
        recent_8ks.append(_financing_8k_record(filing, doc))
    recent_8ks.sort(key=lambda r: (r["filing_date"] or "", r["accession"] or ""), reverse=True)

    active = [r for r in registrations if r["status"] in
              ("effective", "effective_auto", "pending")]
    primary = active[0] if active else (registrations[0] if registrations else None)
    if primary is None:
        stage = "none"
        stage_label = "No active registration"
    elif primary["status"] == "pending":
        stage = "pending_effective"
        stage_label = f"{primary['form']} pending effectiveness"
    elif primary["status"] == "effective_auto":
        stage = "effective_auto_s3asr"
        stage_label = f"{primary['form']} effective (auto)"
    elif primary["status"] == "effective":
        stage = "effective_shelf"
        stage_label = f"{primary['form']} effective"
    elif primary["status"] == "exhausted":
        stage = "exhausted_estimate"
        stage_label = f"{primary['form']} shelf capacity likely exhausted"
    elif primary["status"] == "expired":
        stage = "expired_estimate"
        stage_label = f"{primary['form']} shelf likely expired"
    elif primary["status"] == "withdrawn":
        stage = "withdrawn"
        stage_label = f"{primary['form']} withdrawn"
    elif primary["status"] == "superseded_estimate":
        stage = "superseded_estimate"
        stage_label = f"{primary['form']} likely superseded"
    else:
        stage = "inactive"
        stage_label = primary.get("status_detail") or "Inactive registration"
    primary_offerings = [o for o in recent_offerings
                         if o.get("primary_or_resale") != "resale"]
    resale_only = bool(recent_offerings) and not primary_offerings and not recent_8ks
    already_announced = bool(primary_offerings or recent_8ks)
    return {
        "registrations": registrations[:8],
        "primary": primary,
        "stage": stage,
        "stage_label": stage_label,
        "recent_offerings": recent_offerings[:6],
        "recent_8k_financings": recent_8ks[:6],
        "already_announced": already_announced,
        "resale_only": resale_only,
        "active_statuses": [r["status"] for r in active],
    }


def _offering_record(filing, doc):
    form = filing.get("form")
    mode = doc.get("offering_mode") or "unknown"
    if mode == "unknown":
        mode = "resale" if form == "424B3" else "primary_or_unknown"
    if mode == "resale":
        primary_or_resale = "resale"
    elif mode in ("primary", "mixed"):
        primary_or_resale = mode
    else:
        primary_or_resale = "unknown"
    return {
        "form": form,
        "accession": filing["accession"],
        "filing_date": filing.get("filing_date"),
        "acceptance": filing.get("acceptance"),
        "file_number": filing.get("file_number"),
        "index_url": filing.get("index_url"),
        "primary_or_resale": primary_or_resale,
        "financing_type": doc.get("financing_type") or
        ("resale_prospectus" if mode == "resale" else "public_equity"),
        "stage": doc.get("stage") or "priced_or_completed",
        "offering_size": doc.get("gross_proceeds"),
        "offering_size_quote": doc.get("gross_proceeds_quote"),
        "offering_size_confidence": "reported_text" if doc.get("gross_proceeds_reliable") else "unknown",
        "actual_new_shares": bool(doc.get("actual_new_shares")) if doc else mode != "resale",
        "potential_new_shares": bool(doc.get("potential_new_shares")) if doc else mode == "resale",
        "already_announced": True,
        "doc_error": doc.get("error"),
    }


def offering_rows_for_file(filings, docs):
    return [_offering_record(f, docs.get(f["accession"], {})) for f in filings]


def _financing_8k_record(filing, doc):
    items = filing.get("items") or []
    if doc:
        stage = doc.get("stage") or "announced_or_potential"
        ftype = doc.get("financing_type") or ("public_equity" if doc.get("equity_keyword") else "other")
        is_equity = bool(doc.get("is_equity_financing")) and ftype != "debt"
        actual = bool(doc.get("actual_new_shares")) or "3.02" in items
        potential = bool(doc.get("potential_new_shares")) or not actual
        mode = doc.get("offering_mode") or "unknown"
    else:
        stage = "completed_or_unregistered_sale" if "3.02" in items else "announced_or_potential"
        ftype = "unverified_financing"
        is_equity = True
        actual = "3.02" in items
        potential = not actual
        mode = "unknown"
    return {
        "form": filing.get("form"),
        "accession": filing["accession"],
        "filing_date": filing.get("filing_date"),
        "acceptance": filing.get("acceptance"),
        "items": items,
        "file_number": filing.get("file_number"),
        "index_url": filing.get("index_url"),
        "financing_type": ftype,
        "stage": stage,
        "offering_mode": mode,
        "primary_or_resale": ("resale" if mode == "resale" else
                              ("primary" if mode in ("primary", "mixed") else "unknown")),
        "actual_new_shares": actual,
        "potential_new_shares": potential,
        "is_equity_financing": is_equity,
        "offering_size": doc.get("gross_proceeds") if doc else None,
        "offering_size_quote": doc.get("gross_proceeds_quote") if doc else None,
        "already_announced": True,
        "doc_error": doc.get("error") if doc else "not_fetched",
    }


def post_balance_proceeds(filings, docs, financials, now, config):
    """Add only reliable, explicitly stated post-balance-sheet proceeds.

    Requires a filing after the balance-sheet date with an explicit gross
    proceeds figure and a priced/completed stage. Contingent "up to" amounts
    and announced-only agreements are not added.
    """
    balance_day = parse_day(financials.get("balance_date"))
    if balance_day is None:
        return {"amount": 0.0, "sources": [], "missing": ["post_balance_proceeds_unchecked"]}
    sources = {}
    skipped = []
    for filing in filings:
        form = filing.get("form")
        if form not in ("424B5", "424B4", "8-K", "8-K/A"):
            continue
        if not _filing_available(filing, now):
            continue
        day = _filing_day(filing)
        if day is None or day <= balance_day:
            continue
        doc = docs.get(filing["accession"], {})
        if not doc:
            continue
        amount = doc.get("gross_proceeds")
        reliable = bool(doc.get("gross_proceeds_reliable"))
        stage = doc.get("stage") or ""
        if not amount or not reliable:
            continue
        if form.startswith("8-K"):
            if stage != "completed_or_unregistered_sale":
                skipped.append({"accession": filing["accession"], "reason": "announced_not_completed"})
                continue
            if doc.get("financing_type") == "debt":
                continue
        if form.startswith("424B") and doc.get("offering_mode") == "resale":
            continue
        key = filing.get("file_number") or filing["accession"]
        existing = sources.get(key)
        if existing is None or amount > existing["amount"]:
            sources[key] = {
                "accession": filing["accession"], "form": form,
                "filing_date": filing.get("filing_date"), "amount": amount,
                "quote": doc.get("gross_proceeds_quote"),
                "method": "explicit_gross_proceeds_after_balance_date",
                "index_url": filing.get("index_url"),
            }
    total = sum(s["amount"] for s in sources.values())
    out = {"amount": total, "sources": list(sources.values()), "skipped": skipped,
           "method": "sum_unique_post_balance_sheet_reliable_gross_proceeds"}
    if not sources:
        out["missing"] = ["post_balance_proceeds_unverified"]
    return out


def apply_post_balance_proceeds(financials, filings, docs, now, config):
    """Return adjusted financials with post-balance proceeds (if reliable)."""
    out = json.loads(json.dumps(financials, default=str))
    proceeds = post_balance_proceeds(filings, docs, financials, now, config)
    out["post_balance_proceeds"] = proceeds
    base_liquidity = financials.get("liquidity")
    if base_liquidity is not None:
        adjusted = base_liquidity + proceeds["amount"]
    else:
        adjusted = None
    out["liquidity_before_post_balance"] = base_liquidity
    out["liquidity_adjusted"] = adjusted
    # Recompute runway only when the original estimate was negative OCF and
    # proceeds are reliable; positive OCF stays classified separately.
    if adjusted is not None and financials.get("monthly_burn") and financials["monthly_burn"] > 0:
        out["runway_months"] = adjusted / financials["monthly_burn"]
        out["runway_method"] = (financials.get("runway_method") or "liquidity") + " + post_balance_proceeds"
    elif adjusted is not None and financials.get("runway_status") == "estimated_negative_ocf":
        out["runway_months"] = None
    if not proceeds["sources"] and proceeds.get("missing"):
        out.setdefault("missing", [])
        out["missing"] = list(dict.fromkeys(out["missing"] + proceeds["missing"]))
    out["proceeds_sources"] = proceeds["sources"]
    return out


# ---------------------------------------------------------------------------
# Market data (DoltHub via prices.py), cached with graceful degradation


def _allowed_market_day(now):
    local = now.astimezone(NY)
    if local.hour < 16:
        return local.date() - timedelta(days=1)
    return local.date()


def _weekday_dates(start, end):
    days = []
    day = start
    while day <= end:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


def _fetch_exact_dates(symbols, dates, chunk_size=20, date_batch_size=12):
    """Query exact dates in bounded chunks.

    DoltHub's large ohlcv table answers exact-date predicates reliably but
    wide ``date >=`` range scans hit the provider execution deadline. Exact-date
    IN queries keep the request count small and avoid full-history scans.
    """
    symbols = sorted({s for s in symbols if SYMBOL_RE.fullmatch(str(s))})
    dates = sorted({parse_day(d) for d in dates if parse_day(d)})
    out = {s: [] for s in symbols}
    errors = []
    if not symbols or not dates:
        return out, errors
    provider_failed = False
    for di in range(0, len(dates), max(1, int(date_batch_size))):
        if provider_failed:
            break
        date_batch = dates[di:di + max(1, int(date_batch_size))]
        date_sql = ",".join(f"'{d.isoformat()}'" for d in date_batch)
        for si in range(0, len(symbols), max(1, int(chunk_size))):
            chunk = symbols[si:si + max(1, int(chunk_size))]
            names = ",".join(f"'{s}'" for s in chunk)
            sql = (f"SELECT act_symbol, date, close, volume FROM ohlcv "
                   f"WHERE date IN ({date_sql}) AND act_symbol IN ({names})")
            try:
                rows = prices.query("stocks", sql)
            except Exception as exc:
                errors.append(
                    f"history date-batch {di // max(1, int(date_batch_size)) + 1} "
                    f"chunk {si // max(1, int(chunk_size)) + 1}: {type(exc).__name__}")
                provider_failed = True
                break
            allowed_dates = {d.isoformat() for d in date_batch}
            for row in rows or []:
                if not isinstance(row, dict):
                    continue
                sym = str(row.get("act_symbol") or "")
                day = parse_day(row.get("date"))
                close = _parse_float(row.get("close"))
                if (sym not in out or day is None or close is None
                        or day.isoformat() not in allowed_dates):
                    continue
                out[sym].append({
                    "date": day.isoformat(), "close": close,
                    "volume": _parse_float(row.get("volume")) or 0.0,
                })
    for sym in out:
        out[sym].sort(key=lambda b: b["date"])
    return out, errors


def fetch_latest_market(symbols, store, now, config):
    """Fetch latest daily closes/volumes for symbols, reusing persistent cache.

    Queries use an exact trading date first (efficient on a large table) and
    walk back over recent calendar days if the market was closed. Any provider
    failure falls back to cached observations with explicit staleness flags.
    """
    symbols = sorted({s for s in symbols if SYMBOL_RE.fullmatch(str(s))})
    out = {}
    ttl = timedelta(hours=float(config.get("market_cache_hours", 12)))
    to_fetch = []
    allowed = _allowed_market_day(now)
    for sym in symbols:
        cached = store["market_cache"].get(sym)
        fetched = parse_ts(cached.get("fetched_at")) if cached else None
        if cached and fetched and now - fetched < ttl and cached.get("close") is not None:
            out[sym] = dict(cached)
        elif cached and cached.get("close") is not None:
            # Keep stale cache as a fallback but try a refresh.
            to_fetch.append(sym)
            out[sym] = dict(cached, stale=True)
        else:
            to_fetch.append(sym)
    errors = []
    if to_fetch:
        # Try exact dates newest-first, limited to 5 recent weekdays.
        days = []
        d = allowed
        while len(days) < 5:
            if d.weekday() < 5:
                days.append(d)
            d -= timedelta(days=1)
        remaining = set(to_fetch)
        fetched_rows = {}
        query_failed = False
        for day in days:
            if not remaining or query_failed:
                break
            syms = sorted(remaining)
            for i in range(0, len(syms), 60):
                chunk = syms[i:i + 60]
                names = ",".join(f"'{s}'" for s in chunk)
                sql = (f"SELECT act_symbol, date, close, volume FROM ohlcv "
                       f"WHERE date='{day.isoformat()}' AND act_symbol IN ({names})")
                try:
                    rows = prices.query("stocks", sql)
                except Exception as exc:
                    errors.append(f"{type(exc).__name__}: latest query failed")
                    query_failed = True
                    break
                found = set()
                for row in rows:
                    sym = str(row.get("act_symbol") or "")
                    if sym not in remaining or str(row.get("date"))[:10] != day.isoformat():
                        continue
                    close = _parse_float(row.get("close"))
                    if close is None:
                        continue
                    fetched_rows[sym] = {
                        "symbol": sym, "date": day.isoformat(), "close": close,
                        "volume": _parse_float(row.get("volume")) or 0.0,
                        "fetched_at": iso(now), "stale": False,
                    }
                    found.add(sym)
                remaining -= found
        for sym in to_fetch:
            if sym in fetched_rows:
                store["market_cache"][sym] = fetched_rows[sym]
                out[sym] = dict(fetched_rows[sym])
            elif sym not in out:
                out[sym] = {"symbol": sym, "close": None, "date": None,
                            "volume": None, "fetched_at": iso(now), "stale": True,
                            "error": "no_recent_market_row"}
    return out, errors


def fetch_bars_range(symbols, start_day, end_day, chunk_size=20):
    """Batch-fetch daily bars using exact-date predicates (bounded chunks)."""
    symbols = sorted({s for s in symbols if SYMBOL_RE.fullmatch(str(s))})
    start = parse_day(start_day)
    end = parse_day(end_day)
    if start is None or end is None or end < start:
        return {s: [] for s in symbols}, ["bad_date_range"]
    dates = _weekday_dates(start, end)
    return _fetch_exact_dates(symbols, dates, chunk_size=chunk_size)


def fetch_price_history(symbols, store, now, config, days=None):
    """Fetch sparse daily observations for market-condition scoring.

    Only recent weekdays around the latest, 5-day and 20-day lookbacks are
    requested, then cached for the same market day. Missing dates remain missing
    and degrade scoring gracefully.
    """
    symbols = sorted({s for s in symbols if SYMBOL_RE.fullmatch(str(s))})
    if not symbols:
        return {}, []
    allowed = _allowed_market_day(now)
    lookback = max(int(days or config.get("market_history_days", 45)), 35)
    weekdays = _weekday_dates(allowed - timedelta(days=lookback), allowed)
    picks = set()
    for offset in (1, 2, 6, 7, 20, 21, 22):
        if len(weekdays) >= offset:
            picks.add(weekdays[-offset])
    if not picks:
        picks.add(allowed)
    cache = store.setdefault("price_history_cache", {})
    ttl = timedelta(hours=float(config.get("market_cache_hours", 12)))
    out = {}
    to_fetch = []
    for sym in symbols:
        entry = cache.get(sym) or {}
        fetched = parse_ts(entry.get("fetched_at"))
        if (entry.get("allowed_day") == allowed.isoformat() and fetched
                and now - fetched < ttl and isinstance(entry.get("bars"), list)):
            out[sym] = list(entry["bars"])
        else:
            to_fetch.append(sym)
    errors = []
    if to_fetch:
        fetched_bars, errors = _fetch_exact_dates(to_fetch, sorted(picks))
        for sym in to_fetch:
            bars = fetched_bars.get(sym) or []
            cache[sym] = {
                "fetched_at": iso(now), "allowed_day": allowed.isoformat(),
                "bars": bars,
            }
            out[sym] = bars
    return out, errors


def fetch_price_bars_after(symbol, price_date, count, now):
    """Return up to ``count`` daily bars strictly after ``price_date``."""
    if not SYMBOL_RE.fullmatch(str(symbol or "")):
        return [], "invalid_symbol"
    start = parse_day(price_date)
    if start is None:
        return [], "missing_price_date"
    end = start + timedelta(days=max(10, int(count) * 3))
    dates = _weekday_dates(start + timedelta(days=1), end)
    bars, errors = _fetch_exact_dates([symbol], dates, chunk_size=1)
    rows = [r for r in (bars.get(symbol) or [])
            if parse_day(r["date"]) > start][:count]
    if not rows:
        if errors:
            return [], f"market_fetch_{errors[0].split(': ')[-1]}"
        return [], "no_subsequent_bars"
    return rows, None

# ---------------------------------------------------------------------------
# Deterministic scoring


def _scale(raw, default_weight, configured_weight):
    if default_weight <= 0:
        return 0.0
    return raw * (float(configured_weight) / float(default_weight))


def _financial_age_days(financials, now):
    filed_day = parse_day(financials.get("as_of_filed"))
    if filed_day:
        return max(0, (now.date() - filed_day).days)
    return None


def score_financial_urgency(financials, config, now):
    default_w = DEFAULT_CONFIG["weights"]["financial_urgency"]
    w = float(config.get("weights", {}).get("financial_urgency", default_w))
    status = financials.get("runway_status")
    runway = financials.get("runway_months")
    age = _financial_age_days(financials, now)
    if status == "positive_ocf":
        raw = 0.0
        factor = "Positive operating cash flow (classified separately)"
    elif runway is None:
        raw = 0.0
        factor = "Cash runway unavailable (missing financial data)"
    else:
        if runway <= 2:
            raw = 30
        elif runway <= 4:
            raw = 27
        elif runway <= 6:
            raw = 24
        elif runway <= 9:
            raw = 18
        elif runway <= 12:
            raw = 10
        elif runway <= 18:
            raw = 5
        else:
            raw = 2
        factor = f"Estimated runway {runway:.1f} mo"
        stale_days = int(config.get("stale_financial_days", 180))
        if age is not None and age > stale_days:
            pen = float(config.get("stale_financial_penalty", 0.75))
            raw *= pen
            factor += f" (financials stale {age}d; penalty x{pen:g})"
        if financials.get("post_balance_proceeds", {}).get("amount"):
            factor += f" incl. ${financials['post_balance_proceeds']['amount']/1e6:.1f}M post-balance proceeds"
    return {
        "points": round(_scale(raw, default_w, w), 2),
        "raw": raw,
        "max": w,
        "factor": factor,
    }


def score_financing_capacity(registration, market_cap, config):
    default_w = DEFAULT_CONFIG["weights"]["financing_capacity"]
    w = float(config.get("weights", {}).get("financing_capacity", default_w))
    regs = registration.get("registrations", [])
    active = [r for r in regs if r.get("status") in
              ("effective", "effective_auto", "pending")]
    best = None
    for r in active:
        status = r["status"]
        if status in ("effective", "effective_auto"):
            cap = r.get("shelf_capacity")
            if cap is not None and market_cap:
                ratio = cap / market_cap
                pts = 25 if ratio >= 0.5 else 22 if ratio >= 0.2 else 18 if ratio >= 0.05 else 10
                desc = f"{r['form']} effective, reported shelf ${cap/1e6:.1f}M ({ratio*100:.0f}% mcap)"
            else:
                pts = 20
                desc = f"{r['form']} effective (shelf capacity unknown)"
        else:
            pts = 15 if r.get("base_form") == "S-3" else 11
            desc = f"{r['form']} pending effectiveness"
        if best is None or pts > best["raw"]:
            best = {"raw": pts, "factor": desc, "registration": r}
    if best is None:
        eightks = registration.get("recent_8k_financings", [])
        facility = next((f for f in eightks if f.get("financing_type") in
                         ("atm", "equity_line", "registered_direct", "private_placement")), None)
        if facility:
            best = {"raw": 12,
                    "factor": f"{facility['financing_type']} facility filed (capacity unverified)",
                    "registration": None}
        elif registration.get("recent_offerings"):
            best = {"raw": 6, "factor": "Recent prospectus filed (remaining capacity unknown)",
                    "registration": None}
        else:
            best = {"raw": 0.0, "factor": "No active registration or financing facility"}
    return {
        "points": round(_scale(best["raw"], default_w, w), 2),
        "raw": best["raw"],
        "max": w,
        "factor": best["factor"],
    }


def score_financing_intent(registration, now, config):
    default_w = DEFAULT_CONFIG["weights"]["financing_intent"]
    w = float(config.get("weights", {}).get("financing_intent", default_w))
    groups = {}  # group key -> (points, factor)

    def add(group, points, factor):
        if points > groups.get(group, (0, ""))[0]:
            groups[group] = (points, factor)

    recent_eff = int(config.get("recent_effectiveness_days", 45))
    for r in registration.get("registrations", []):
        status = r.get("status")
        age = int(r.get("age_days") or 0)
        key = "reg:" + str(r.get("file_number") or r.get("accession"))
        if status == "pending":
            if age <= 14:
                pts = 35
            elif age <= 30:
                pts = 32
            elif age <= 90:
                pts = 24
            elif age <= 180:
                pts = 16
            else:
                pts = 8
            if r.get("base_form") == "S-1":
                pts -= 3
            add(key, max(0, pts), f"{r['form']} pending {age}d")
        elif status == "effective_auto":
            if age <= 30:
                pts = 32
            elif age <= 90:
                pts = 22
            elif age <= 180:
                pts = 12
            else:
                pts = 6
            add(key, pts, f"{r['form']} auto-effective {age}d")
        elif status == "effective":
            eff_age = r.get("effective_date")
            eff_day = parse_day(eff_age)
            effective_age = (now.date() - eff_day).days if eff_day else age
            if effective_age <= recent_eff:
                pts = 28
            elif effective_age <= 90:
                pts = 20
            elif effective_age <= 180:
                pts = 11
            else:
                pts = 5
            add(key, pts, f"{r['form']} effective {effective_age}d")
        elif status in ("exhausted", "expired", "withdrawn"):
            # Distress signal only historically; keep low and explicit.
            if age <= 90 and status == "exhausted":
                add(key, 8, f"{r['form']} shelf likely exhausted (estimate)")

    # Announced offerings and financing 8-Ks are one correlated group.
    for o in registration.get("recent_offerings", []):
        day = parse_day(o.get("filing_date"))
        if not day:
            continue
        age = max(0, (now.date() - day).days)
        if o.get("primary_or_resale") == "resale":
            pts = 20 if age <= 30 else 15 if age <= 60 else 10
            label = f"{o['form']} resale prospectus {age}d (announced)"
        else:
            pts = 35 if age <= 14 else 32 if age <= 30 else 26 if age <= 60 else 16
            label = f"{o['form']} priced/announced {age}d"
            if o.get("financing_type"):
                label += f" ({o['financing_type']})"
        add("announced_financing", pts, label)
    for f in registration.get("recent_8k_financings", []):
        if not f.get("is_equity_financing", True):
            continue
        day = parse_day(f.get("filing_date"))
        if not day:
            continue
        age = max(0, (now.date() - day).days)
        pts = 34 if age <= 14 else 30 if age <= 30 else 25 if age <= 45 else 18 if age <= 90 else 10
        if f.get("financing_type") in ("convertible", "warrant"):
            pts = max(0, pts - 4)
        elif f.get("financing_type") in ("unverified_financing", "other"):
            pts = max(0, pts - 7)
        if f.get("financing_type") == "debt":
            continue
        add("announced_financing", pts,
            f"8-K {f.get('financing_type') or 'financing'} {age}d ({f.get('stage')})")

    ordered = sorted(groups.values(), key=lambda x: x[0], reverse=True)
    if ordered:
        top_pts, top_label = ordered[0]
        bonus = 0.0
        if len(ordered) > 1 and ordered[1][0] >= 15:
            bonus = min(3.0, ordered[1][0] * 0.15)
        raw = min(35.0, top_pts + bonus)
        factor = top_label
        if bonus:
            factor += f"; +{bonus:.1f} corroboration from {ordered[1][1]}"
    else:
        raw, factor = 0.0, "No recent registration or equity-financing intent signal"
    return {
        "points": round(_scale(raw, default_w, w), 2),
        "raw": raw,
        "max": w,
        "factor": factor,
    }


def score_market_conditions(market, config):
    default_w = DEFAULT_CONFIG["weights"]["market_conditions"]
    w = float(config.get("weights", {}).get("market_conditions", default_w))
    bars = market.get("bars") or []
    if not bars or len(bars) < 2:
        return {"points": 0.0, "raw": 0.0, "max": w,
                "factor": "Price history unavailable"}
    dated = []
    for b in bars:
        day = parse_day(b.get("date"))
        if day is not None and b.get("close") is not None:
            dated.append((day, b))
    if len(dated) < 2:
        return {"points": 0.0, "raw": 0.0, "max": w,
                "factor": "Price history unavailable"}
    dated.sort(key=lambda item: item[0])
    latest_day, latest_bar = dated[-1]
    latest = latest_bar["close"]

    def close_near(days_back, tolerance):
        target = latest_day - timedelta(days=days_back)
        best = None
        for day, bar in dated[:-1]:
            diff = abs((day - target).days)
            if diff <= tolerance and (best is None or diff <= best[0]):
                best = (diff, day, bar)
        return best[2]["close"] if best else None

    base5 = close_near(7, 4)
    base20 = close_near(28, 6)
    r5 = latest / base5 - 1 if base5 else None
    r20 = latest / base20 - 1 if base20 else None
    prior_vols = [b.get("volume") or 0.0 for day, b in dated[:-1]
                  if b.get("volume") and (latest_day - day).days <= 35]
    vol_ratio = (latest_bar.get("volume") / mean(prior_vols)
                 if prior_vols and latest_bar.get("volume") else None)
    pts = 0.0
    parts = []
    if r5 is not None:
        if r5 >= 0.25:
            pts += 5
        elif r5 >= 0.15:
            pts += 4
        elif r5 >= 0.08:
            pts += 3
        elif r5 >= 0.03:
            pts += 1
        parts.append(f"5d {r5*100:+.1f}%")
    if r20 is not None:
        if r20 >= 0.25:
            pts += 2
        elif r20 >= 0.10:
            pts += 1
        parts.append(f"20d {r20*100:+.1f}%")
    if vol_ratio is not None:
        if vol_ratio >= 2.0:
            pts += 2
        elif vol_ratio >= 1.3:
            pts += 1
        parts.append(f"vol {vol_ratio:.1f}x")
    if latest < 5:
        pts += 1
        parts.append(f"price ${latest:.2f}")
    raw = min(10.0, pts)
    factor = "Market: " + ", ".join(parts) if parts else "Market activity neutral"
    return {
        "points": round(_scale(raw, default_w, w), 2),
        "raw": raw,
        "max": w,
        "factor": factor,
    }


def status_for_score(score, config):
    bands = sorted(config.get("status_bands") or DEFAULT_CONFIG["status_bands"],
                   key=lambda b: b[0], reverse=True)
    for threshold, label in bands:
        if score >= threshold:
            return label
    return bands[-1][1] if bands else "LOW PRIORITY"


def score_candidate(financials, registration, market, config, now):
    urgency = score_financial_urgency(financials, config, now)
    capacity = score_financing_capacity(
        registration, market.get("market_cap"), config)
    intent = score_financing_intent(registration, now, config)
    conditions = score_market_conditions(market, config)
    components = {
        "financial_urgency": urgency,
        "financing_capacity": capacity,
        "financing_intent": intent,
        "market_conditions": conditions,
    }
    total = round(sum(c["points"] for c in components.values()), 1)
    total = max(0.0, min(100.0, total))
    status = status_for_score(total, config)
    factors = [c["factor"] for c in components.values()]
    trigger = next_trigger(financials, registration, config, now)
    return {
        "score": total,
        "status": status,
        "components": {k: {"points": v["points"], "max": v["max"],
                           "factor": v["factor"], "raw": v["raw"]}
                       for k, v in components.items()},
        "factors": factors,
        "next_trigger": trigger,
    }


def next_trigger(financials, registration, config, now):
    primary = registration.get("primary") or {}
    status = primary.get("status")
    file_no = primary.get("file_number") or primary.get("form") or "registration"
    if status == "pending":
        return f"SEC EFFECT decision on {file_no}"
    for offering in registration.get("recent_offerings", []):
        if offering.get("form") in ("424B5", "424B4") and offering.get("primary_or_resale") != "resale":
            return "Offering closing 8-K or follow-on registration/takedown"
    for f in registration.get("recent_8k_financings", []):
        if f.get("financing_type") in ("atm", "equity_line", "registered_direct", "private_placement",
                                      "public_equity", "convertible", "warrant"):
            return "424B5 pricing or closing 8-K for announced financing"
    if status in ("effective", "effective_auto"):
        return "Next 424B5 prospectus or 8-K equity financing filing"
    runway = financials.get("runway_months")
    if runway is not None and runway <= 3:
        return "Next 10-Q liquidity disclosure or 8-K financing"
    if financials.get("missing"):
        return "Next 10-Q/10-K XBRL update (financial data incomplete)"
    return "Next registration amendment, EFFECT, 424B5, or financing 8-K"


# ---------------------------------------------------------------------------
# Discovery and candidate evaluation


def _event_cik(event):
    url = getattr(event, "url", "") or ""
    match = re.search(r"/data/(\d+)/", url)
    if match:
        return str(int(match.group(1)))
    title = getattr(event, "title", "") or ""
    match = re.search(r"\((\d{10})\)", title)
    if match:
        return str(int(match.group(1)))
    return None


def discover_from_feeds(store, now, config, stats=None, deadline=None):
    """Discover candidate CIKs from recent SEC current-filing feeds."""
    stats = stats if stats is not None else {}
    stats.setdefault("feed_events", 0)
    stats.setdefault("feed_errors", [])
    found = {}
    cutoff = now - timedelta(hours=float(config.get("discovery_hours", 96)))
    forms = tuple(config.get("discovery_forms") or DISCOVERY_FORMS)
    for form in forms:
        if deadline is not None and time.monotonic() >= deadline:
            stats.setdefault("runtime_deadline_hit", True)
            break
        try:
            events = list(c.sec_events(form))
        except Exception as exc:
            stats["feed_errors"].append(f"{form}: {type(exc).__name__}")
            continue
        for event in events:
            if event.published < cutoff or event.published > now + timedelta(minutes=10):
                continue
            cik = _event_cik(event)
            if not cik:
                continue
            stats["feed_events"] += 1
            entry = found.setdefault(cik, {"feed_forms": set(), "events": []})
            entry["feed_forms"].add(form)
            entry["events"].append({
                "form": form, "title": event.title, "url": event.url,
                "published": iso(event.published),
            })
    for entry in found.values():
        entry["feed_forms"] = sorted(entry["feed_forms"])
    return found


def _pick_ticker(submissions):
    for t in submissions.get("tickers") or []:
        sym = str(t or "").strip().upper()
        if SYMBOL_RE.fullmatch(sym):
            return sym
    return None


def _relevant_profile(filings, now, config):
    shelf_cut = now.date() - timedelta(days=int(config.get("shelf_life_days", 3 * 365)))
    intent_cut = now.date() - timedelta(days=int(config.get("intent_lookback_days", 120)))
    reg_forms, offer_forms, equity_8ks, all_finance_8ks = [], [], [], []
    for f in filings:
        if not _filing_available(f, now):
            continue
        day = _filing_day(f)
        form = f.get("form", "")
        if form in REGISTRATION_FORMS + OTHER_INTENT_FORMS + PROSPECTUS_FORMS and day >= shelf_cut:
            reg_forms.append(f)
        if form in PROSPECTUS_FORMS and day >= now.date() - timedelta(days=int(config.get("offering_lookback_days", 90))):
            offer_forms.append(f)
        if form in ("8-K", "8-K/A") and day >= intent_cut:
            items = set(f.get("items") or [])
            if items & FINANCING_8K_ITEMS:
                all_finance_8ks.append(f)
            if items & EQUITY_FINANCING_ITEMS:
                equity_8ks.append(f)
    return {
        "has_registration_history": bool(reg_forms),
        "reg_forms": reg_forms,
        "offer_forms": offer_forms,
        "equity_8ks": equity_8ks,
        "all_finance_8ks": all_finance_8ks,
        "relevant": bool(reg_forms or offer_forms or equity_8ks),
        "reason": ("registration_or_offering_history" if reg_forms or offer_forms
                   else "equity_8k_financing" if equity_8ks else "not_relevant"),
    }


def _key_filings_to_inspect(filings, now, config):
    reg_look = now.date() - timedelta(days=int(config.get("shelf_life_days", 3 * 365)))
    intent_cut = now.date() - timedelta(days=int(config.get("intent_lookback_days", 120)))
    selected = {}
    visible = [f for f in filings if _filing_available(f, now)]

    def add(f):
        if f and f.get("form") not in ("EFFECT", "RW"):
            selected.setdefault(f["accession"], f)

    regs = [f for f in visible if f.get("form") in REGISTRATION_FORMS and
            (_filing_day(f) or date.min) >= reg_look]
    regs.sort(key=lambda f: (_filing_ts(f) or datetime.min.replace(tzinfo=UTC)), reverse=True)
    by_file = {}
    for f in regs:
        fn = f.get("file_number") or f["accession"]
        by_file.setdefault(fn, []).append(f)
    for fn, rows in sorted(by_file.items(),
                           key=lambda kv: max(_filing_ts(x) or datetime.min.replace(tzinfo=UTC) for x in kv[1]),
                           reverse=True)[:2]:
        add(rows[0])
        if len(rows) > 1 and rows[-1]["form"] != rows[0]["form"]:
            add(rows[-1])
    offers = [f for f in visible if f.get("form") in PROSPECTUS_FORMS and
              (_filing_day(f) or date.min) >= now.date() - timedelta(days=int(config.get("offering_lookback_days", 90)))]
    offers.sort(key=lambda f: (_filing_ts(f) or datetime.min.replace(tzinfo=UTC)), reverse=True)
    for f in offers[:2]:
        add(f)
    eightks = [f for f in visible if f.get("form") in ("8-K", "8-K/A") and
               (_filing_day(f) or date.min) >= intent_cut and
               set(f.get("items") or []) & FINANCING_8K_ITEMS]
    eightks.sort(key=lambda f: (_filing_ts(f) or datetime.min.replace(tzinfo=UTC)), reverse=True)
    for f in eightks[:2]:
        add(f)
    # Any post-balance-sheet prospectus/8-K likely relevant for proceeds.
    return list(selected.values())


def financials_need_fetch(cik, store, now, config, submissions):
    cik = str(int(cik))
    cache = store["facts_cache"].get(cik) or {}
    if not cache.get("financials"):
        return True
    fetched = parse_ts(cache.get("fetched_at"))
    if fetched is None:
        return True
    ttl = timedelta(days=float(config.get("fact_cache_days", 7)))
    if now - fetched >= ttl:
        return True
    latest = None
    for row in submissions.get("filings", []):
        if row.get("form") in PERIODIC_FORMS:
            ts = parse_ts(row.get("acceptanceDateTime")) or parse_day(row.get("filingDate"))
            if isinstance(ts, date) and not isinstance(ts, datetime):
                ts = datetime.combine(ts, datetime.max.time(), tzinfo=UTC)
            if ts and (latest is None or ts > latest):
                latest = ts
    return bool(latest and latest > fetched)


def _signal_priority(filings, now, config):
    """Lower number = higher priority for bounded network work."""
    latest_reg = None
    latest_offer = None
    for f in filings:
        if not _filing_available(f, now):
            continue
        day = _filing_day(f)
        if not day:
            continue
        if f.get("form") in REGISTRATION_FORMS:
            if latest_reg is None or day > latest_reg:
                latest_reg = day
        if f.get("form") in PROSPECTUS_FORMS:
            if latest_offer is None or day > latest_offer:
                latest_offer = day
    recent = now.date() - timedelta(days=30)
    if latest_offer and latest_offer >= recent:
        return 0
    if latest_reg and latest_reg >= recent:
        return 1
    return 2


def build_candidate(cik, submissions, ticker, filings, docs, financials, registration,
                    market, now, config, feed_entries=None, notes=None):
    """Assemble the scored, explainable candidate record."""
    bars = market.get("bars") or []
    shares = financials.get("shares_outstanding")
    shares_source = financials.get("shares_source")
    if shares is None:
        shares = market.get("concept_shares")
        shares_source = market.get("concept_shares_source")
    price = market.get("price")
    price_date = market.get("price_date")
    market_cap = price * shares if price and shares else None
    missing = list(dict.fromkeys(financials.get("missing") or []))
    if price is None:
        missing.append("price")
    if shares is None:
        missing.append("shares_outstanding")
    if market_cap is None:
        missing.append("market_cap")
    uncertainties = []
    if registration.get("registrations"):
        for r in registration["registrations"]:
            if r.get("status_uncertain"):
                uncertainties.append(f"{r['form']} shelf capacity unknown")
    doc_errors = []
    for acc, doc in docs.items():
        if isinstance(doc, dict) and doc.get("error") and doc.get("error") != "not_fetched":
            doc_errors.append(f"{acc}:{doc['error']}")
    if doc_errors:
        missing.append("doc_text")
    if not bars:
        missing.append("price_history")
    if financials.get("stale_cache"):
        uncertainties.append("financials served from stale cache after refresh failure")
    if market.get("stale") or market.get("stale_cache"):
        uncertainties.append("market data served from stale cache")
    missing = list(dict.fromkeys(missing))

    market_for_score = {
        "price": price, "price_date": price_date, "market_cap": market_cap,
        "bars": bars, "stale": bool(market.get("stale") or market.get("stale_cache")),
    }
    scored = score_candidate(financials, registration, market_for_score, config, now)
    age = _financial_age_days(financials, now)
    stale_financials = bool(age is not None and age > int(config.get("stale_financial_days", 180)))
    market_day = parse_day(price_date)
    market_age = max(0, (now.date() - market_day).days) if market_day else None
    freshness = {
        "financial_as_of_filed": financials.get("as_of_filed"),
        "balance_date": financials.get("balance_date"),
        "financial_age_days": age,
        "stale_financials": stale_financials,
        "market_date": price_date,
        "market_age_days": market_age,
        "stale_market": bool(market.get("stale") or market.get("stale_cache") or
                             (market_age is not None and market_age > 7)),
        "submissions_fetched_at": (submissions.get("_fetched_at") if isinstance(submissions, dict) else None),
        "docs_checked": len(docs),
    }
    critical_missing = {"cash", "operating_cash_flow", "runway", "market_cap",
                        "price", "shares_outstanding", "financials_pending"}
    incomplete = bool(critical_missing & set(missing)) or bool(
        financials.get("runway_status") == "missing")
    min_cap = float(config.get("min_market_cap", 500_000_000.0))
    max_runway = float(config.get("max_runway_months", 9.0))
    reasons = []
    if market_cap is None:
        reasons.append("market_cap_unavailable")
    elif market_cap < min_cap:
        reasons.append("below_min_market_cap")
    if financials.get("runway_status") == "positive_ocf":
        reasons.append("positive_ocf_not_under_runway_limit")
    elif financials.get("runway_months") is None:
        reasons.append("runway_unavailable")
    elif financials.get("runway_months") >= max_runway:
        reasons.append("runway_not_below_limit")
    if scored["score"] < float(config.get("min_display_score", 25)):
        reasons.append("below_min_display_score")
    has_equity_registration = bool(registration.get("active_statuses"))
    has_financing_evidence = bool(registration.get("recent_offerings") or
                                  registration.get("recent_8k_financings"))
    if not (has_equity_registration or has_financing_evidence):
        reasons.append("no_equity_registration_or_financing_evidence")
    if financials.get("fetch_error") or financials.get("financials_pending"):
        reasons.append("financials_pending_or_failed")
    eligible = not reasons
    links = []
    summary_filings = []
    candidates_for_links = []
    if registration.get("primary"):
        candidates_for_links.append(registration["primary"])
    candidates_for_links.extend(registration.get("recent_offerings", [])[:2])
    candidates_for_links.extend(registration.get("recent_8k_financings", [])[:2])
    for item in candidates_for_links:
        url = item.get("index_url")
        if url and c.sec_url(url) and url not in links:
            links.append(url)
        acc = item.get("accession")
        if acc:
            summary_filings.append({
                "accession": acc, "form": item.get("form"),
                "filing_date": item.get("filing_date"),
                "index_url": item.get("index_url"),
                "file_number": item.get("file_number"),
            })
    company_url = edgar_company_url(cik)
    if company_url not in links:
        links.append(company_url)
    filing_ids = list(dict.fromkeys(
        [x["accession"] for x in summary_filings] +
        [r["accession"] for r in registration.get("registrations", [])[:4]] +
        [o["accession"] for o in registration.get("recent_offerings", [])[:3]] +
        [f["accession"] for f in registration.get("recent_8k_financings", [])[:3]]))
    candidate = {
        "cik": str(int(cik)),
        "ticker": ticker,
        "company": submissions.get("name") or "",
        "exchanges": submissions.get("exchanges") or [],
        "sic": submissions.get("sic") or "",
        "sic_description": submissions.get("sicDescription") or "",
        "as_of": iso(now),
        "first_seen": None,
        "last_seen": iso(now),
        "market": {
            "price": price,
            "price_date": price_date,
            "volume": market.get("volume"),
            "market_cap": market_cap,
            "shares_outstanding": shares,
            "shares_source": shares_source,
            "market_cap_method": "latest_close * shares_outstanding" if market_cap else None,
            "stale": bool(market.get("stale") or market.get("stale_cache")),
            "bars_count": len(bars),
        },
        "financials": financials,
        "runway_months": financials.get("runway_months"),
        "runway_status": financials.get("runway_status"),
        "runway_method": financials.get("runway_method"),
        "balance_date": financials.get("balance_date"),
        "financial_as_of_filed": financials.get("as_of_filed"),
        "liquidity": financials.get("liquidity_adjusted", financials.get("liquidity")),
        "post_balance_proceeds": financials.get("post_balance_proceeds"),
        "registration": registration,
        "registration_stage": registration.get("stage"),
        "registration_stage_label": registration.get("stage_label"),
        "recent_offerings": registration.get("recent_offerings", []),
        "recent_8k_financings": registration.get("recent_8k_financings", []),
        "already_announced": bool(registration.get("already_announced")),
        "predictive": not bool(registration.get("already_announced")),
        "detection_type": ("already_announced" if registration.get("already_announced")
                           else "predictive_preevent"),
        "score": scored["score"],
        "status": scored["status"],
        "components": scored["components"],
        "factors": scored["factors"],
        "next_trigger": scored["next_trigger"],
        "filing_ids": filing_ids,
        "filings": summary_filings,
        "sec_links": links[:5],
        "edgar_url": company_url,
        "missing": missing,
        "uncertainties": uncertainties,
        "freshness": freshness,
        "incomplete": incomplete,
        "eligibility": {
            "eligible": eligible,
            "reasons": reasons,
            "min_market_cap": min_cap,
            "max_runway_months": max_runway,
            "min_display_score": float(config.get("min_display_score", 25)),
        },
        "eligibility_reasons": reasons,
        "doc_errors": doc_errors,
        "feed": feed_entries or {},
        "notes": notes or [],
    }
    return candidate


def make_snapshot(candidate, now, store):
    """Create one immutable point-in-time snapshot per CIK per UTC day."""
    day = now.astimezone(UTC).date().isoformat()
    sid = f"{day}:{candidate['cik']}"
    if sid in store["snapshots"]:
        return store["snapshots"][sid]
    snap = {
        "snapshot_id": sid,
        "timestamp": iso(now),
        "date": day,
        "ticker": candidate["ticker"],
        "cik": candidate["cik"],
        "company": candidate.get("company"),
        "market_cap": candidate.get("market", {}).get("market_cap"),
        "price": candidate.get("market", {}).get("price"),
        "price_date": candidate.get("market", {}).get("price_date"),
        "shares_outstanding": candidate.get("market", {}).get("shares_outstanding"),
        "score": candidate["score"],
        "status": candidate["status"],
        "components": candidate["components"],
        "runway_months": candidate.get("runway_months"),
        "runway_status": candidate.get("runway_status"),
        "liquidity": candidate.get("liquidity"),
        "registration_stage": candidate.get("registration_stage"),
        "registration": {
            "stage": candidate.get("registration_stage"),
            "stage_label": candidate.get("registration_stage_label"),
            "primary": candidate.get("registration", {}).get("primary"),
            "registrations": candidate.get("registration", {}).get("registrations", [])[:4],
        },
        "filing_ids": candidate.get("filing_ids", []),
        "filings": candidate.get("filings", []),
        "factors": candidate.get("factors", []),
        "eligibility_reasons": candidate.get("eligibility_reasons", []),
        "eligibility": candidate.get("eligibility", {}),
        "next_trigger": candidate.get("next_trigger"),
        "freshness": candidate.get("freshness", {}),
        "missing": candidate.get("missing", []),
        "uncertainties": candidate.get("uncertainties", []),
        "incomplete": candidate.get("incomplete", False),
        "already_announced": candidate.get("already_announced", False),
        "predictive": candidate.get("predictive", True),
        "detection_type": candidate.get("detection_type"),
        "sec_links": candidate.get("sec_links", []),
        "outcome": None,
        "data_version": WATCHLIST_VERSION,
        "caveat": "Underlying stock returns are descriptive, not a trading expectancy claim.",
    }
    store["snapshots"][sid] = snap
    candidate["snapshot_id"] = sid
    max_snaps = int(DEFAULT_CONFIG.get("max_snapshots", 5000))
    if len(store["snapshots"]) > max_snaps:
        ordered = sorted(store["snapshots"].items(),
                         key=lambda kv: kv[1].get("timestamp") or "")
        for key, _ in ordered[:len(store["snapshots"]) - max_snaps]:
            del store["snapshots"][key]
    return snap


def _fmt_money(value):
    if value is None:
        return "n/a"
    if abs(value) >= 1e9:
        return f"${value/1e9:.2f}B"
    if abs(value) >= 1e6:
        return f"${value/1e6:.1f}M"
    if abs(value) >= 1e3:
        return f"${value/1e3:.0f}K"
    return f"${value:.0f}"


# ---------------------------------------------------------------------------
# Point-in-time outcome tracking (no look-ahead)


def _session_close_utc(day):
    """US equity regular-session close for a calendar day in UTC."""
    return datetime(day.year, day.month, day.day, 16, 0, tzinfo=NY).astimezone(UTC)


def _forward_bars(bars, snap_ts, price_date):
    """Keep only daily closes strictly after both snapshot time and entry date."""
    snap_ts = parse_ts(snap_ts)
    entry_day = parse_day(price_date)
    out = []
    for bar in bars or []:
        day = parse_day(bar.get("date")) if isinstance(bar, dict) else None
        if day is None or bar.get("close") is None:
            continue
        if entry_day is not None and day <= entry_day:
            continue
        if snap_ts is not None and _session_close_utc(day) <= snap_ts:
            continue
        out.append(bar)
    out.sort(key=lambda b: str(b.get("date") or ""))
    return out


def _strict_event_ts(filing, snapshot_ts):
    """Return a filing timestamp only when strictly after the snapshot.

    When only a filing date is available, a same-day filing is ignored because
    intraday ordering is unknown (conservative no-lookahead guard).
    """
    day = parse_day(filing.get("filing_date"))
    if filing.get("acceptance_estimated"):
        # Same-day date-only ordering is unknown: never count as post-snapshot.
        if day is None or day <= snapshot_ts.date():
            return None
        return datetime.combine(day, datetime.max.time().replace(microsecond=0), tzinfo=UTC)
    acceptance = parse_ts(filing.get("acceptance"))
    if acceptance is not None:
        return acceptance if acceptance > snapshot_ts else None
    if day is None or day <= snapshot_ts.date():
        return None
    return datetime.combine(day, datetime.max.time().replace(microsecond=0), tzinfo=UTC)


def _qualifies_as_offering(filing, doc):
    form = filing.get("form")
    if form in ("424B5", "424B4"):
        if doc and doc.get("offering_mode") == "resale":
            return False
        if doc and doc.get("financing_type") == "debt":
            return False
        return True
    if form == "424B3":
        if not doc or doc.get("error"):
            return False
        return doc.get("offering_mode") in ("primary", "mixed")
    if form in ("8-K", "8-K/A"):
        items = set(filing.get("items") or [])
        if not items & EQUITY_FINANCING_ITEMS:
            return False
        if "3.02" in items:
            if doc and doc.get("financing_type") == "debt":
                return False
            return True
        if not doc or doc.get("error"):
            return False
        return bool(doc.get("is_equity_financing")) and doc.get("financing_type") != "debt"
    return False


def _offering_from_filing(filing, doc, ts):
    form = filing.get("form")
    if doc and not doc.get("error"):
        ftype = doc.get("financing_type") or "equity_financing"
        size = doc.get("gross_proceeds")
        size_quote = doc.get("gross_proceeds_quote")
        confidence = "reported_text" if doc.get("gross_proceeds_reliable") else "unknown"
        mode = doc.get("offering_mode") or "unknown"
        stage = doc.get("stage") or "announced_or_priced"
    else:
        ftype = "public_equity" if form in ("424B5", "424B4") else "unregistered_equity_sale"
        size = None
        size_quote = None
        confidence = "unavailable"
        mode = "unknown"
        stage = "priced_or_completed" if form in ("424B5", "424B4") else "announced_or_potential"
    return {
        "accession": filing["accession"],
        "form": form,
        "filing_date": filing.get("filing_date"),
        "acceptance": iso(ts),
        "file_number": filing.get("file_number"),
        "index_url": filing.get("index_url"),
        "financing_type": ftype,
        "offering_mode": mode,
        "primary_or_resale": ("resale" if mode == "resale" else
                              ("primary" if mode in ("primary", "mixed") else "unknown")),
        "stage": stage,
        "offering_size": size,
        "offering_size_quote": size_quote,
        "offering_size_confidence": confidence,
        "doc_error": doc.get("error") if doc else "not_fetched",
    }


def resolve_snapshot_outcome(snapshot, filings, docs, now, config=None,
                             price_fetcher=None, submissions_fetched_at=None):
    """Resolve one snapshot's forward outcome using only post-snapshot events."""
    config = config or DEFAULT_CONFIG
    now = parse_ts(now) or datetime.now(UTC)
    snap_ts = parse_ts(snapshot.get("timestamp"))
    window_days = int(config.get("outcome_window_days", 30))
    if snap_ts is None:
        return {
            "status": "pending", "resolved": False, "missing_reasons": ["snapshot_timestamp_missing"],
            "evaluated_at": iso(now), "caveat": "Underlying stock returns are descriptive, not a trading expectancy claim.",
        }
    window_end = snap_ts + timedelta(days=window_days)
    future = []
    for filing in filings:
        ts = _strict_event_ts(filing, snap_ts)
        if ts is None or ts > window_end:
            continue
        doc = docs.get(filing["accession"]) if docs else None
        if _qualifies_as_offering(filing, doc):
            future.append((ts, filing, doc))
    future.sort(key=lambda x: x[0])
    first = future[0] if future else None
    offering_announced = first is not None
    lead_time = round((first[0] - snap_ts).total_seconds() / 86400.0, 2) if first else None
    fetch_ts = parse_ts(submissions_fetched_at)
    # A no-offering decision is final only with evidence that submissions were
    # checked after the window ended; missing fetch metadata stays pending.
    data_fresh_after_window = bool(fetch_ts is not None and fetch_ts >= window_end)
    decision_final = bool(offering_announced or (now >= window_end and data_fresh_after_window))
    first_record = _offering_from_filing(first[1], first[2], first[0]) if first else None
    financing_type = first_record["financing_type"] if first_record else None
    offering_size = first_record["offering_size"] if first_record else None
    snap_cap = snapshot.get("market_cap")
    size_to_cap = (offering_size / snap_cap) if (offering_size and snap_cap and snap_cap > 0) else None
    missing_reasons = []
    if offering_announced:
        if offering_size is None:
            missing_reasons.append("offering_size_unknown")
        elif size_to_cap is None:
            missing_reasons.append("size_to_market_cap_unavailable")
        if first_record.get("doc_error") and first_record["doc_error"] != "not_fetched":
            missing_reasons.append("offering_document_unavailable")
    elif decision_final:
        missing_reasons.append("no_qualifying_offering_in_window")
    else:
        missing_reasons.append("outcome_window_not_elapsed")

    # Underlying stock returns: strictly after the snapshot's recorded price date.
    entry = snapshot.get("price")
    price_date = snapshot.get("price_date")
    returns = {"1d": None, "3d": None, "5d": None}
    details = {}
    returns_missing = []
    bars = []
    fetch_error = None
    if not entry or not price_date:
        returns_missing.append("entry_price_or_date_missing")
    else:
        try:
            if price_fetcher is not None:
                fetched = price_fetcher(snapshot.get("ticker"), price_date, 5, now)
            else:
                fetched = fetch_price_bars_after(snapshot.get("ticker"), price_date, 5, now)
            if isinstance(fetched, tuple) and len(fetched) == 2 and isinstance(fetched[1], (str, type(None))):
                bars, fetch_error = fetched
            else:
                bars = fetched or []
        except Exception as exc:
            fetch_error = type(exc).__name__
        bars = _forward_bars(bars, snap_ts, price_date)[:5]
        if fetch_error:
            returns_missing.append("market_fetch_failed")
        for horizon, idx in ((1, 1), (3, 3), (5, 5)):
            if len(bars) >= idx and bars[idx - 1].get("close") is not None:
                close = bars[idx - 1]["close"]
                r = round(close / entry - 1, 6)
                returns[f"{horizon}d"] = r
                details[f"{horizon}d"] = {"date": bars[idx - 1].get("date"),
                                          "close": close, "return": r}
            else:
                returns_missing.append(f"return_{horizon}d_unavailable")
    returns_complete = all(returns[k] is not None for k in ("1d", "3d", "5d"))
    if returns_complete:
        returns_status = "complete"
    elif any(v is not None for v in returns.values()):
        returns_status = "partial"
    else:
        returns_status = "missing"
    if not decision_final and not returns_missing:
        returns_missing.append("outcome_pending")
    outcome = {
        "status": "resolved" if decision_final and returns_complete else
                  ("partial" if decision_final else "pending"),
        "resolved": bool(decision_final),
        "decision_final": bool(decision_final),
        "window_days": window_days,
        "window_end": iso(window_end),
        "offering_announced": bool(offering_announced),
        "announced_within_30d": bool(offering_announced and lead_time is not None
                                      and lead_time <= 30),
        "announced_within_14d": bool(offering_announced and lead_time is not None and lead_time <= 14),
        "announced_within_7d": bool(offering_announced and lead_time is not None and lead_time <= 7),
        "first_offering": first_record,
        "offering_count": len(future),
        "lead_time_days": lead_time,
        "financing_type": financing_type,
        "offering_size": offering_size,
        "size_to_market_cap": size_to_cap,
        "qualifying_offerings": [_offering_from_filing(f, d, ts) for ts, f, d in future[:5]],
        "stock_returns": returns,
        "stock_return_details": details,
        "returns_status": returns_status,
        "returns_complete": returns_complete,
        "missing_reasons": list(dict.fromkeys(missing_reasons + returns_missing)),
        "detection_type": snapshot.get("detection_type") or
        ("already_announced" if snapshot.get("already_announced") else "predictive_preevent"),
        "predictive": bool(snapshot.get("predictive", not snapshot.get("already_announced"))),
        "already_announced": bool(snapshot.get("already_announced")),
        "evaluated_at": iso(now),
        "resolved_at": iso(now) if decision_final else None,
        "no_lookahead_guard": "Only filings with acceptance/filing time strictly after snapshot timestamp and not after the 30-day window are considered.",
        "caveat": "Underlying stock returns are descriptive, not a trading expectancy claim.",
    }
    return outcome


def resolve_outcomes(store, now, config, budget=None, max_snapshots_per_run=200,
                     deadline=None):
    """Incrementally resolve pending snapshot outcomes in the persistent store.

    Fresh snapshots (< outcome_min_age_hours) are skipped so we do not request
    post-snapshot prices before a trading day has completed. Market bars are
    fetched in batches per chunk of tickers across the needed date range,
    instead of one provider query per snapshot.
    """
    if budget is None:
        budget = {"docs": 0}
    retry = timedelta(hours=float(config.get("outcome_retry_hours", 12)))
    min_age = timedelta(hours=float(config.get("outcome_min_age_hours", 12)))
    ordered = sorted(store["snapshots"].items(),
                     key=lambda kv: kv[1].get("timestamp") or "")
    errors = []
    pending = []

    deadline_hit = False
    for sid, snap in ordered:
        if len(pending) >= max_snapshots_per_run:
            break
        if deadline is not None and time.monotonic() >= deadline:
            deadline_hit = True
            break
        existing = snap.get("outcome") or {}
        if existing.get("resolved") and existing.get("returns_complete"):
            continue
        if existing.get("returns_status") == "final_missing":
            continue
        evaluated = parse_ts(existing.get("evaluated_at"))
        if existing and evaluated and now - evaluated < retry:
            continue
        snap_ts = parse_ts(snap.get("timestamp"))
        if snap_ts is None:
            continue
        if now - snap_ts < min_age:
            continue
        window_end = snap_ts + timedelta(days=int(config.get("outcome_window_days", 30)))
        # Stop retrying market returns forever after a reasonable grace period.
        if existing.get("decision_final") and now > window_end + timedelta(days=20):
            existing["returns_status"] = "final_missing"
            existing["evaluated_at"] = iso(now)
            snap["outcome"] = existing
            continue
        cik = snap.get("cik")
        try:
            cache = store["submissions_cache"].get(str(cik)) or {}
            fetched = parse_ts(cache.get("fetched_at"))
            need_force = (now >= window_end and (fetched is None or fetched < window_end))
            submissions, _ = get_submissions(cik, store, now, config, force=need_force)
        except Exception as exc:
            errors.append(f"{cik}: submissions {type(exc).__name__}")
            continue
        fetched_at = (store["submissions_cache"].get(str(cik)) or {}).get("fetched_at")
        filings = filing_records(submissions, cik)
        docs = {}
        for f in filings:
            ts = _strict_event_ts(f, snap_ts)
            if ts is None or ts > window_end:
                continue
            if f.get("form") in PROSPECTUS_FORMS or f.get("form") in ("8-K", "8-K/A"):
                if f["accession"] in store["doc_cache"]:
                    docs[f["accession"]] = get_doc_analysis(
                        cik, f, store, now, config, {"docs": 0})
                elif budget.get("docs", 0) < 20:
                    docs[f["accession"]] = get_doc_analysis(
                        cik, f, store, now, config, budget)
        pending.append({
            "sid": sid, "snap": snap, "filings": filings, "docs": docs,
            "fetched_at": fetched_at, "snap_ts": snap_ts,
        })

    # Batch outcome price history across pending snapshots/tickers.
    needed = {}
    for item in pending:
        snap = item["snap"]
        ticker = snap.get("ticker")
        snap_ts = item["snap_ts"]
        local_day = snap_ts.astimezone(NY).date()
        price_day = parse_day(snap.get("price_date"))
        if not ticker or not snap.get("price"):
            continue
        # Fetch from the snapshot's local date (never before detection) through
        # enough calendar days to cover five trading sessions.
        lo, hi = needed.get(ticker, (local_day, local_day + timedelta(days=20)))
        needed[ticker] = (min(lo, local_day), max(hi, local_day + timedelta(days=20)))
    bars_by_ticker, hist_errors = {}, []
    if deadline is not None and time.monotonic() >= deadline:
        deadline_hit = True
    if needed and not deadline_hit:
        end_cap = _allowed_market_day(now)
        global_start = min(v[0] for v in needed.values())
        global_end = min(end_cap, max(v[1] for v in needed.values()))
        if global_end >= global_start:
            span_days = (global_end - global_start).days
            bars_by_ticker, hist_errors = fetch_bars_range(
                sorted(needed), global_start, global_end,
                chunk_size=10 if span_days > 120 else 20)

    processed = 0
    for item in pending:
        sid, snap = item["sid"], item["snap"]
        ticker = snap.get("ticker")
        price_date = parse_day(snap.get("price_date"))
        bars = []
        if ticker in bars_by_ticker:
            bars = _forward_bars(bars_by_ticker.get(ticker), item["snap_ts"],
                                 price_date)[:5]
        fetch_error = None
        if not bars and hist_errors and snap.get("price") and price_date is not None:
            fetch_error = "market_fetch_failed"
        bars_snapshot = list(bars)

        def _price_fetcher(symbol, pdate, count, when, bars=bars_snapshot, err=fetch_error):
            return list(bars), err

        try:
            outcome = resolve_snapshot_outcome(
                snap, item["filings"], item["docs"], now, config,
                price_fetcher=_price_fetcher,
                submissions_fetched_at=item["fetched_at"])
            snap["outcome"] = outcome
            processed += 1
        except Exception as exc:
            errors.append(f"{snap.get('cik')}: outcome {type(exc).__name__}")
    if deadline_hit:
        errors.append("runtime_deadline_hit")
    return {"processed": processed, "errors": errors,
            "history_errors": hist_errors, "deadline_hit": deadline_hit}


# ---------------------------------------------------------------------------
# Discord embed formatting with strict limits and graceful trimming

MAX_CONTENT_CHARS = 2000
MAX_EMBED_DESCRIPTION = 4096
MAX_EMBED_FIELDS = 25
MAX_EMBED_TOTAL_CHARS = 6000
MAX_FIELD_NAME = 256
MAX_FIELD_VALUE = 1024


def _clip(text, limit):
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    if limit <= 1:
        return text[:limit]
    return text[:limit - 1].rstrip() + "…"


def _clip_multiline(text, limit):
    text = "\n".join(" ".join(line.split()) for line in str(text or "").splitlines())
    if len(text) <= limit:
        return text
    if limit <= 1:
        return text[:limit]
    return text[:limit - 1].rstrip() + "…"


def _embed_char_count(embed):
    total = len(embed.get("title") or "")
    total += len(embed.get("description") or "")
    if embed.get("footer"):
        total += len(embed["footer"].get("text") or "")
    if embed.get("author"):
        total += len(embed["author"].get("name") or "")
    for field in embed.get("fields") or []:
        total += len(field.get("name") or "") + len(field.get("value") or "")
    return total


def _candidate_stage_display(candidate):
    parts = []
    reg_label = candidate.get("registration_stage_label") or candidate.get("registration_stage")
    if reg_label and candidate.get("registration_stage") not in (None, "none"):
        parts.append(reg_label)
    recent_offers = candidate.get("recent_offerings") or []
    if recent_offers:
        o = recent_offers[0]
        label = f"{o.get('form')} {o.get('primary_or_resale')} {o.get('financing_type')} ({o.get('stage')})"
        if label not in parts:
            parts.append(label)
    else:
        recent_8k = candidate.get("recent_8k_financings") or []
        if recent_8k:
            f = recent_8k[0]
            label = f"8-K {f.get('financing_type')} ({f.get('stage')})"
            parts.append(label)
    return "; ".join(parts) if parts else "No active registration"


def _candidate_primary_factors(candidate, max_items=3, limit=220):
    comps = candidate.get("components") or {}
    ordered = sorted(comps.items(), key=lambda kv: kv[1].get("points", 0), reverse=True)
    factors = [v.get("factor") for k, v in ordered if v.get("points", 0) > 0 and v.get("factor")]
    if not factors:
        factors = [f for f in (candidate.get("factors") or []) if f][:max_items]
    return _clip("; ".join(factors[:max_items]), limit)


def format_candidate_field(candidate, rank):
    ticker = candidate.get("ticker") or "?"
    status = candidate.get("status") or "LOW PRIORITY"
    score = candidate.get("score")
    score_text = f"{score:g}" if isinstance(score, (int, float)) else "n/a"
    kind = "ALREADY ANNOUNCED" if candidate.get("already_announced") else "PREDICTIVE"
    name = _clip(f"{rank}. {ticker} — {status} ({score_text}/100) [{kind}]", MAX_FIELD_NAME)
    mcap = _fmt_money((candidate.get("market") or {}).get("market_cap")
                      if isinstance(candidate.get("market"), dict) else candidate.get("market_cap"))
    runway = candidate.get("runway_months")
    if candidate.get("runway_status") == "positive_ocf":
        runway_text = "Positive OCF"
    elif runway is None:
        runway_text = "n/a"
    else:
        runway_text = f"{runway:.1f} mo"
    stage = _clip(_candidate_stage_display(candidate), 150)
    factors = _candidate_primary_factors(candidate)
    trigger = _clip(candidate.get("next_trigger") or "Next SEC financing filing", 150)
    links = [u for u in (candidate.get("sec_links") or []) if c.sec_url(u)]
    if not links:
        links = [edgar_company_url(candidate["cik"])] if candidate.get("cik") else []
    links_text = " ".join(f"<{u}>" for u in links[:2])
    value_lines = [
        f"MCap {mcap} | Runway {runway_text} | Reg: {stage}",
        f"Factors: {factors}" if factors else "Factors: none significant",
        f"Next: {trigger}",
    ]
    if links_text:
        value_lines.append(f"SEC: {links_text}")
    value = _clip_multiline("\n".join(value_lines), MAX_FIELD_VALUE)
    return {"name": name, "value": value, "inline": False}


def build_watchlist_embed(candidates, now, config=None, stats=None):
    """Build one Discord embed within Discord's strict character limits.

    Eligible candidates are ranked first; lower-priority entries are dropped
    (never padded) if the 6,000 aggregate embed-character budget would be
    exceeded. Existing live alert content is not modified by this function.
    """
    config = config or DEFAULT_CONFIG
    now = parse_ts(now) or datetime.now(UTC)
    eligible = [c for c in (candidates or [])
                if (c.get("eligibility") or {}).get("eligible", True)]
    eligible.sort(key=lambda c: (-(c.get("score") or 0),
                                 -((c.get("market") or {}).get("market_cap")
                                   if isinstance(c.get("market"), dict)
                                   else c.get("market_cap")) or 0,
                                 c.get("ticker") or ""))
    deduped = []
    seen = set()
    for c in eligible:
        key = c.get("ticker") or c.get("cik")
        if key in seen:
            continue
        seen.add(key)
        deduped.append(c)
    max_display = int(config.get("max_display", 10))
    ranked = deduped[:max_display]
    top_status = ranked[0].get("status") if ranked else None
    colors = {
        "HOT / IMMINENT": 0xD93025,
        "WARMING UP": 0xF2994A,
        "ON RADAR": 0xF2C94C,
        "LOW PRIORITY": 0x95A5A6,
    }
    color = colors.get(top_status, 0x95A5A6)
    min_cap = float(config.get("min_market_cap", 500_000_000.0)) / 1e6
    max_runway = float(config.get("max_runway_months", 9.0))
    description = (
        "Predictive dilution-proximity screen (research only; heuristic scores are "
        "unvalidated, not a trade alert).\n"
        f"Filters: mcap >= ${min_cap:.0f}M, estimated runway < {max_runway:g} mo. "
        "Predictive = pre-announcement setup; ALREADY ANNOUNCED = recent offering/financing filing."
    )
    if not ranked:
        description += "\nNo eligible dilution-proximity candidates today (no low-quality padding)."
    description = _clip_multiline(description, MAX_EMBED_DESCRIPTION)
    embed = {
        "title": _clip("Dilution Proximity Watchlist — research screen", 256),
        "description": description,
        "color": color,
        "fields": [],
        "footer": {"text": "Research screen only; scores/runway are estimates, not probabilities or trade advice."},
        "timestamp": iso(now),
    }
    base_total = _embed_char_count(embed)
    for idx, candidate in enumerate(ranked, start=1):
        if len(embed["fields"]) >= MAX_EMBED_FIELDS:
            break
        field = format_candidate_field(candidate, idx)
        if _embed_char_count(embed) + len(field["name"]) + len(field["value"]) > MAX_EMBED_TOTAL_CHARS:
            # Try a compact version without factors/links before dropping this
            # lower-priority entry.
            compact = dict(field)
            compact["value"] = _clip(compact["value"].split("\n")[0], MAX_FIELD_VALUE)
            if _embed_char_count(embed) + len(compact["name"]) + len(compact["value"]) <= MAX_EMBED_TOTAL_CHARS:
                embed["fields"].append(compact)
                continue
            # Lower-priority entries are trimmed rather than exceeding limits.
            break
        embed["fields"].append(field)
    # Final hard guard (never exceed 6,000 aggregate embed chars).
    while embed["fields"] and _embed_char_count(embed) > MAX_EMBED_TOTAL_CHARS:
        embed["fields"].pop()
    if _embed_char_count(embed) > MAX_EMBED_TOTAL_CHARS:
        embed["description"] = _clip_multiline(embed["description"], MAX_EMBED_DESCRIPTION)
        embed["footer"]["text"] = "Research screen only; not a trade alert."
    return embed


def build_watchlist_payload(candidates, now, config=None, stats=None):
    embed = build_watchlist_embed(candidates, now, config, stats)
    return {"embeds": [embed]}


def export_research(store, directory):
    """Write point-in-time snapshots and outcomes into an export directory."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    snapshot_map = store.get("snapshots")
    if not isinstance(snapshot_map, dict):
        snapshot_map = {}
    candidate_map = store.get("candidates")
    if not isinstance(candidate_map, dict):
        candidate_map = {}
    snapshots = sorted(snapshot_map.values(),
                       key=lambda s: (s.get("timestamp") or "", s.get("cik") or ""))
    outcomes = []
    for snap in snapshots:
        outcome = snap.get("outcome") or {}
        if outcome:
            outcomes.append({
                "snapshot_id": snap.get("snapshot_id"),
                "timestamp": snap.get("timestamp"),
                "ticker": snap.get("ticker"),
                "cik": snap.get("cik"),
                "score": snap.get("score"),
                "status": snap.get("status"),
                "runway_months": snap.get("runway_months"),
                "registration_stage": snap.get("registration_stage"),
                "market_cap": snap.get("market_cap"),
                "price": snap.get("price"),
                "detection_type": snap.get("detection_type"),
                "already_announced": snap.get("already_announced"),
                "predictive": snap.get("predictive"),
                "outcome": outcome,
            })
    files = {
        "snapshots.json": snapshots,
        "outcomes.json": outcomes,
        "latest.json": sorted(candidate_map.values(),
                              key=lambda c: (-(c.get("score") or 0), c.get("ticker") or "")),
    }
    metadata = {
        "version": WATCHLIST_VERSION,
        "exported_at": iso(),
        "snapshot_count": len(snapshots),
        "outcome_records": len(outcomes),
        "note": "Forward research watchlist; separate from historical-data. Not merged with marks.json.",
    }
    files["metadata.json"] = metadata
    for name, data in files.items():
        tmp = directory / (name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True, default=str))
        tmp.replace(directory / name)
    return metadata


# ---------------------------------------------------------------------------
# Main watchlist run (incremental discovery, evaluation, outcomes, payload)


def _placeholder_financials():
    return {
        "balance": {"liquidity": None, "balance_date": None,
                    "missing": ["cash"], "notes": ["Financial fetch pending budget"]},
        "ocf": {"ocf_status": "missing", "monthly_burn": None,
                "missing": ["operating_cash_flow"], "notes": []},
        "liquidity": None, "monthly_burn": None, "runway_months": None,
        "runway_status": "missing", "runway_method": None,
        "missing": ["cash", "operating_cash_flow", "runway", "financials_pending"],
        "shares_outstanding": None, "shares_source": None,
        "as_of_filed": None, "balance_date": None, "financials_pending": True,
    }


def _cached_doc(store, accession, now, config):
    cache = store["doc_cache"].get(accession)
    fetched = parse_ts(cache.get("fetched_at")) if cache else None
    if cache and fetched and now - fetched < timedelta(days=float(config.get("doc_cache_days", 14))):
        return cache.get("analysis")
    return None


def _pending_candidate(profile, financials, market, docs, registration, now, config):
    """Retain an incomplete candidate when a bounded network budget is spent."""
    candidate = build_candidate(
        profile["cik"], profile["submissions"], profile["ticker"],
        profile["filings"], docs, financials, registration, market,
        now, config, feed_entries=profile.get("feed"), notes=["retained incomplete candidate"])
    if "financials_pending" not in candidate["missing"]:
        candidate["missing"].append("financials_pending")
    candidate["eligibility"]["eligible"] = False
    candidate["eligibility"]["reasons"] = list(dict.fromkeys(
        candidate["eligibility"].get("reasons", []) + ["financials_pending"]))
    candidate["eligibility_reasons"] = candidate["eligibility"]["reasons"]
    candidate["incomplete"] = True
    return candidate


def _queue_priority(cik, backlog_entry, existing_candidate):
    forms = set((backlog_entry or {}).get("feed_forms") or [])
    if forms & set(REGISTRATION_FORMS + ("EFFECT",)):
        tier = 0
    elif forms & {"424B5", "424B4"}:
        tier = 1
    elif forms & {"8-K"}:
        tier = 2
    elif forms & {"RW"}:
        tier = 3
    elif existing_candidate:
        elig = existing_candidate.get("eligibility") or {}
        if elig.get("eligible"):
            tier = 1
        elif existing_candidate.get("incomplete"):
            tier = 2
        else:
            tier = 4
    else:
        tier = 5
    first_seen = ((backlog_entry or {}).get("first_seen") or
                  (existing_candidate or {}).get("first_seen") or "9999")
    attempts = int((backlog_entry or {}).get("attempts") or 0)
    return (tier, first_seen, attempts, str(cik))


def run_watchlist(config=None, store_path=None, now=None, dry_run=True, persist=True):
    """Run discovery, analysis, scoring, snapshotting, and outcome tracking.

    ``dry_run`` is accepted for API symmetry; this function never posts to
    Discord itself. The daily scanner embeds the returned payload in its single
    webhook payload, and the CLI only posts when explicitly asked with --post.
    """
    cfg = load_config(config)
    if now is None:
        now = datetime.now(UTC)
    elif isinstance(now, str):
        now = parse_ts(now)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    now = now.astimezone(UTC)
    started = time.monotonic()
    runtime_limit = float(cfg.get("max_runtime_seconds", 540))
    deadline = started + runtime_limit if runtime_limit > 0 else None
    store = load_store(store_path)
    stats = {
        "feed_events": 0, "feed_errors": [], "feed_ciks": 0,
        "profiles": 0, "evaluated": 0, "skipped_not_relevant": 0,
        "skipped_small_rough": 0, "skipped_small_exact": 0,
        "profiles_selected": 0, "profiles_deferred": 0,
        "market_errors": [], "history_errors": [],
        "pending_financials": 0, "doc_requests": 0, "facts_budget_used": 0,
        "outcome_processed": 0, "outcome_errors": [],
        "candidates_stored": 0, "eligible": 0, "displayed": 0,
        "runtime_deadline_hit": False,
        "timings": {},
    }
    _stage_t = time.monotonic()
    feed = discover_from_feeds(store, now, cfg, stats, deadline=deadline)
    stats["timings"]["discovery"] = round(time.monotonic() - _stage_t, 2)
    _stage_t = time.monotonic()
    stats["feed_ciks"] = len(feed)
    existing_ciks = set(store.get("candidates", {}).keys())
    feed_ciks = set(feed)

    # Persistent bounded backlog: feed events and due existing candidates are
    # queued, processed up to max_profiles_per_run, and the remainder carried
    # to the next run (never permanently excluded by the network budget).
    backlog = store.setdefault("discovery_backlog", {})
    for cik, entry in feed.items():
        item = backlog.get(cik)
        if not item:
            item = {"first_seen": iso(now), "attempts": 0, "events": []}
            backlog[cik] = item
        item["last_seen"] = iso(now)
        item["feed_forms"] = sorted(set(item.get("feed_forms") or []) |
                                    set(entry.get("feed_forms") or []))
        seen = {(e.get("url"), e.get("published")) for e in item.get("events") or []}
        for ev in entry.get("events") or []:
            key = (ev.get("url"), ev.get("published"))
            if key not in seen:
                item.setdefault("events", []).append(ev)
                seen.add(key)
        item["events"] = (item.get("events") or [])[-8:]
        item["latest_published"] = max(
            [e.get("published") for e in item["events"] if e.get("published")] or
            [item.get("latest_published") or iso(now)])

    backlog_cutoff_date = now.date() - timedelta(days=int(cfg.get("backlog_max_age_days", 14)))
    for cik, item in list(backlog.items()):
        first = parse_ts(item.get("first_seen"))
        if first and first.date() < backlog_cutoff_date and cik not in existing_ciks:
            del backlog[cik]

    # Existing non-feed candidates are carried forward and refreshed
    # periodically; incomplete ones retry sooner subject to the run cap.
    existing_refresh = timedelta(hours=float(cfg.get("existing_refresh_hours", 72)))
    due_existing = set()
    skipped_existing = 0
    for cik in existing_ciks - feed_ciks:
        cand = store["candidates"].get(cik) or {}
        last = parse_ts(cand.get("last_seen"))
        missing = set(cand.get("missing") or [])
        retry_soon = bool(cand.get("incomplete") or
                          missing & {"financials_pending", "financials_fetch_failed",
                                     "doc_budget_exhausted"})
        if retry_soon or last is None or now - last >= existing_refresh:
            due_existing.add(cik)
        else:
            skipped_existing += 1
    stats["existing_refresh_skipped"] = skipped_existing

    queue_ciks = sorted(
        set(backlog) | due_existing,
        key=lambda cik: _queue_priority(
            cik, backlog.get(cik), store["candidates"].get(cik)))
    max_profiles = int(cfg.get("max_profiles_per_run", 60))
    selected_ciks = queue_ciks if max_profiles <= 0 else queue_ciks[:max_profiles]
    stats["profiles_selected"] = len(selected_ciks)
    stats["profiles_deferred"] = max(0, len(queue_ciks) - len(selected_ciks))
    stats["backlog_remaining"] = len(backlog)
    profiles = []
    failed_profiles = []
    consecutive_submission_errors = 0
    max_submission_errors = max(1, int(cfg.get("max_consecutive_submission_errors", 5)))

    for sel_idx, cik in enumerate(selected_ciks):
        if deadline is not None and time.monotonic() >= deadline:
            stats["runtime_deadline_hit"] = True
            stats["profiles_deferred"] += len(selected_ciks) - sel_idx
            break
        try:
            submissions, _ = get_submissions(cik, store, now, cfg)
        except Exception as exc:
            consecutive_submission_errors += 1
            stats.setdefault("submission_errors", []).append(f"{cik}: {type(exc).__name__}")
            if cik in existing_ciks:
                failed_profiles.append(cik)
            if cik in backlog:
                backlog[cik]["attempts"] = int(backlog[cik].get("attempts") or 0) + 1
                backlog[cik]["last_error"] = f"submissions:{type(exc).__name__}"
            if consecutive_submission_errors >= max_submission_errors:
                stats["submission_circuit_breaker"] = True
                stats["profiles_deferred"] += len(selected_ciks) - sel_idx - 1
                break
            continue
        consecutive_submission_errors = 0
        sub = dict(submissions)
        cache_meta = store["submissions_cache"].get(str(cik)) or {}
        sub["_fetched_at"] = cache_meta.get("fetched_at")
        ticker = _pick_ticker(sub)
        if not ticker:
            stats["skipped_not_relevant"] += 1
            backlog.pop(cik, None)
            continue
        filings = filing_records(sub, cik)
        rel = _relevant_profile(filings, now, cfg)
        if not rel["relevant"]:
            stats["skipped_not_relevant"] += 1
            backlog.pop(cik, None)
            if cik in existing_ciks:
                store["candidates"].pop(cik, None)
            continue
        profiles.append({
            "cik": str(int(cik)), "submissions": sub, "ticker": ticker,
            "filings": filings, "rel": rel,
            "feed": feed.get(cik, {}),
        })
    stats["profiles"] = len(profiles)
    stats["timings"]["submissions"] = round(time.monotonic() - _stage_t, 2)
    stats["backlog_remaining"] = len(backlog)
    _stage_t = time.monotonic()
    if deadline is not None and time.monotonic() >= deadline and profiles:
        stats["runtime_deadline_hit"] = True
        stats["profiles_deferred"] += len(profiles)
        profiles = []

    # Batch latest market prices for all profiles.
    tickers = sorted({p["ticker"] for p in profiles})
    market_errors = []
    if tickers:
        try:
            latest, market_errors = fetch_latest_market(tickers, store, now, cfg)
        except Exception as exc:
            latest = {}
            market_errors = [f"market_batch_failed:{type(exc).__name__}"]
    else:
        latest = {}
    stats["market_errors"] = market_errors
    stats["timings"]["market_latest"] = round(time.monotonic() - _stage_t, 2)
    _stage_t = time.monotonic()

    min_cap = float(cfg.get("min_market_cap", 500_000_000.0))
    for p in profiles:
        row = latest.get(p["ticker"]) or {}
        p["market_row"] = row
        cached_fin = (store["facts_cache"].get(p["cik"]) or {}).get("financials")
        shares = cached_fin.get("shares_outstanding") if cached_fin else None
        shares_source = cached_fin.get("shares_source") if cached_fin else None
        if shares is None:
            shares = get_shares_from_concept(p["cik"], store, now, cfg)
            if shares is not None:
                shares_source = {
                    "tag": "dei:EntityCommonStockSharesOutstanding",
                    "method": "companyconcept_prefilter",
                }
        p["concept_shares"] = shares
        p["concept_shares_source"] = shares_source
        price = row.get("close")
        p["rough_market_cap"] = (price * shares) if (price and shares) else None
        p["priority"] = (
            _signal_priority(p["filings"], now, cfg),
            -(p["rough_market_cap"] or 0),
            not bool(p["rel"]["reg_forms"] or p["rel"]["offer_forms"]),
            p["ticker"],
        )
    profiles.sort(key=lambda p: p["priority"])

    facts_budget = int(cfg.get("max_companyfacts_per_run", 35))
    facts_budget_initial = facts_budget
    doc_budget = {"docs": 0}
    pre_budget = {"docs": 0}
    processed = []
    max_doc_inspections = int(cfg.get("max_doc_inspections", 40))

    for prof_idx, p in enumerate(profiles):
        if deadline is not None and time.monotonic() >= deadline:
            stats["runtime_deadline_hit"] = True
            stats["profiles_deferred"] += len(profiles) - prof_idx
            break
        cik = p["cik"]
        rough = p["rough_market_cap"]
        if rough is not None and rough < 0.5 * min_cap:
            stats["skipped_small_rough"] += 1
            store["candidates"].pop(cik, None)
            backlog.pop(cik, None)
            continue

        # 8-K-only candidates need document text to distinguish equity from debt.
        rel = p["rel"]
        pre_docs = {}
        if not rel["reg_forms"] and not rel["offer_forms"] and rel["equity_8ks"]:
            eightks = sorted(rel["equity_8ks"],
                             key=lambda f: _filing_ts(f) or datetime.min.replace(tzinfo=UTC),
                             reverse=True)
            if pre_budget["docs"] >= 10:
                stats.setdefault("pre_doc_budget_deferred", []).append(cik)
            else:
                for f in eightks[:1]:
                    doc = get_doc_analysis(cik, f, store, now, cfg, pre_budget)
                    pre_docs[f["accession"]] = doc
                parsed = [d for d in pre_docs.values() if d and not d.get("error")]
                if parsed and not any(d.get("is_equity_financing") and
                                     d.get("financing_type") != "debt" for d in parsed):
                    if all(d.get("debt_keywords") or not d.get("equity_keyword") for d in parsed):
                        stats["skipped_not_relevant"] += 1
                        continue
        p["pre_docs"] = pre_docs

        needs_facts = financials_need_fetch(cik, store, now, cfg, p["submissions"])
        cached_fin = (store["facts_cache"].get(cik) or {}).get("financials")
        pending_fin = False
        if needs_facts and facts_budget <= 0:
            stats["pending_financials"] += 1
            pending_fin = True
            if cached_fin:
                financials = json.loads(json.dumps(cached_fin, default=str))
                financials["financials_pending"] = True
                financials["missing"] = list(dict.fromkeys(
                    (financials.get("missing") or []) + ["financials_pending"]))
            else:
                financials = _placeholder_financials()
        else:
            if needs_facts:
                facts_budget -= 1
                stats["facts_budget_used"] += 1
            try:
                financials, from_cache = get_financials(
                    cik, store, now, cfg, p["submissions"], force=needs_facts)
            except Exception:
                financials = _placeholder_financials()
                financials["fetch_error"] = True
            if financials.get("fetch_error") and not cached_fin:
                financials = _placeholder_financials()
                financials["fetch_error"] = True
                financials["missing"] = list(dict.fromkeys(
                    financials["missing"] + ["financials_fetch_failed"]))

        docs = dict(pre_docs)
        key_filings = _key_filings_to_inspect(p["filings"], now, cfg)
        for f in key_filings:
            acc = f["accession"]
            if acc in docs:
                continue
            if pending_fin:
                cached = _cached_doc(store, acc, now, cfg)
                if cached:
                    docs[acc] = cached
                else:
                    docs[acc] = {"error": "doc_budget_exhausted", "form": f.get("form"),
                                 "accession": acc}
            else:
                docs[acc] = get_doc_analysis(cik, f, store, now, cfg, doc_budget)
        stats["doc_requests"] = doc_budget["docs"] + pre_budget["docs"]
        stats["doc_budget"] = max_doc_inspections

        registration = analyze_registrations(p["filings"], docs, now, cfg)
        financials = apply_post_balance_proceeds(financials, p["filings"], docs, now, cfg)
        p.update({
            "financials": financials, "docs": docs,
            "registration": registration, "pending_fin": pending_fin,
        })
        if pending_fin:
            p["registration"] = registration
        processed.append(p)

    stats["timings"]["profile_eval"] = round(time.monotonic() - _stage_t, 2)
    _stage_t = time.monotonic()
    if deadline is not None and time.monotonic() >= deadline and processed:
        # Preserve prior candidates/backlog rather than overwriting them with
        # partial results when the runtime budget runs out mid-evaluation.
        stats["runtime_deadline_hit"] = True
        stats["profiles_deferred"] += len(processed)
        processed = []

    # Market-condition history only for evaluated profiles.
    hist_symbols = sorted({p["ticker"] for p in processed})
    hist_errors = []
    if hist_symbols:
        try:
            histories, hist_errors = fetch_price_history(hist_symbols, store, now, cfg)
        except Exception as exc:
            histories = {}
            hist_errors = [f"history_batch_failed:{type(exc).__name__}"]
    else:
        histories = {}
    stats["history_errors"] = hist_errors
    stats["timings"]["history"] = round(time.monotonic() - _stage_t, 2)
    _stage_t = time.monotonic()

    all_candidates = []
    for p in processed:
        row = p["market_row"]
        bars = histories.get(p["ticker"]) or []
        market = {
            "price": row.get("close"),
            "price_date": row.get("date"),
            "volume": row.get("volume"),
            "stale": bool(row.get("stale") or row.get("error")),
            "concept_shares": p.get("concept_shares"),
            "concept_shares_source": p.get("concept_shares_source"),
            "bars": bars,
        }
        if p.get("pending_fin"):
            candidate = _pending_candidate(
                p, p["financials"], market, p["docs"], p["registration"], now, cfg)
        else:
            candidate = build_candidate(
                p["cik"], p["submissions"], p["ticker"], p["filings"], p["docs"],
                p["financials"], p["registration"], market, now, cfg,
                feed_entries=p.get("feed"))
        cap = candidate.get("market", {}).get("market_cap")
        if cap is not None and cap < min_cap:
            stats["skipped_small_exact"] += 1
            store["candidates"].pop(p["cik"], None)
            backlog.pop(p["cik"], None)
            continue
        existing = store["candidates"].get(p["cik"]) or {}
        candidate["first_seen"] = existing.get("first_seen") or candidate.get("as_of")
        # Point-in-time outcome snapshots are kept for watchlist-eligible
        # candidates and retained incomplete ones (missing data), not for
        # clearly ineligible high-runway names.
        eligible = bool((candidate.get("eligibility") or {}).get("eligible"))
        if eligible or candidate.get("incomplete"):
            snap = make_snapshot(candidate, now, store)
            candidate["snapshot_id"] = snap["snapshot_id"]
        else:
            candidate["snapshot_id"] = existing.get("snapshot_id")
        store["candidates"][p["cik"]] = candidate
        backlog.pop(p["cik"], None)
        all_candidates.append(candidate)
        stats["evaluated"] += 1

    for cik in failed_profiles:
        old = store["candidates"].get(cik)
        if old:
            stale_old = json.loads(json.dumps(old, default=str))
            stale_old["stale_run"] = True
            all_candidates.append(stale_old)

    stats["timings"]["candidate_scoring"] = round(time.monotonic() - _stage_t, 2)
    _stage_t = time.monotonic()

    # Outcome tracking runs independently; failures never block the watchlist.
    try:
        if deadline is not None and time.monotonic() >= deadline:
            stats["runtime_deadline_hit"] = True
            outcome_stats = {"processed": 0, "errors": ["runtime_deadline_skipped"]}
        else:
            outcome_stats = resolve_outcomes(store, now, cfg, deadline=deadline)
        stats["outcome_processed"] = outcome_stats.get("processed", 0)
        stats["outcome_errors"] = outcome_stats.get("errors", [])
    except Exception as exc:
        stats["outcome_errors"] = [type(exc).__name__]
    stats["timings"]["outcomes"] = round(time.monotonic() - _stage_t, 2)
    stats["backlog_remaining"] = len(backlog)

    # Prune old ineligible records only; keep recent/incomplete candidates.
    retention_days = int(cfg.get("retention_days", 365))
    cutoff = now.date() - timedelta(days=retention_days)
    for cik, cand in list(store.get("candidates", {}).items()):
        last = parse_day(cand.get("last_seen"))
        if last and last < cutoff and not (cand.get("eligibility") or {}).get("eligible"):
            del store["candidates"][cik]

    stats["candidates_stored"] = len(store.get("candidates", {}))
    min_score = float(cfg.get("min_display_score", 25))
    display = [c for c in store.get("candidates", {}).values()
               if (c.get("eligibility") or {}).get("eligible")
               and float(c.get("score") or 0) >= min_score]
    display.sort(key=lambda c: (-(c.get("score") or 0),
                                -((c.get("market") or {}).get("market_cap") or 0),
                                c.get("ticker") or ""))
    deduped = []
    seen_tickers = set()
    for c in display:
        key = c.get("ticker") or c.get("cik")
        if key in seen_tickers:
            continue
        seen_tickers.add(key)
        deduped.append(c)
    display = deduped[:int(cfg.get("max_display", 10))]
    stats["eligible"] = len([c for c in store.get("candidates", {}).values()
                             if (c.get("eligibility") or {}).get("eligible")])
    stats["displayed"] = len(display)
    stats["facts_budget_initial"] = facts_budget_initial
    embed = build_watchlist_embed(display, now, cfg, stats)
    payload = {"embeds": [embed]}
    result = {
        "candidates": display,
        "all_candidates": all_candidates,
        "embed": embed,
        "payload": payload,
        "config": cfg,
        "stats": stats,
        "now": iso(now),
        "store_path": str(store_path or DEFAULT_STORE),
    }
    if persist:
        save_store(store, store_path)
    return result


# ---------------------------------------------------------------------------
# CLI


def _post_to_discord(payload):
    url = os.environ.get("DISCORD_WEBHOOK", "")
    if not c.WEBHOOK_PATTERN.fullmatch(url):
        raise RuntimeError("Missing or invalid DISCORD_WEBHOOK")
    body = {"embeds": payload.get("embeds", []),
            "allowed_mentions": {"parse": []}}
    content = "Dilution Proximity Watchlist (research screen only; not a trade alert)."
    body["content"] = content[:MAX_CONTENT_CHARS]
    c.fetch(url, data=body)
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the Dilution Proximity Watchlist")
    parser.add_argument("--store", default=str(DEFAULT_STORE))
    parser.add_argument("--now", default=None, help="ISO timestamp override (testing)")
    parser.add_argument("--min-market-cap", type=float, default=None)
    parser.add_argument("--max-runway-months", type=float, default=None)
    parser.add_argument("--min-score", type=float, default=None)
    parser.add_argument("--max-display", type=int, default=None)
    parser.add_argument("--post", action="store_true",
                        help="Explicitly post the watchlist embed to DISCORD_WEBHOOK")
    parser.add_argument("--export", default=None,
                        help="Export snapshots/outcomes JSON into this directory")
    parser.add_argument("--export-only", action="store_true",
                        help="Only export the existing store (no network run)")
    parser.add_argument("--json", action="store_true", help="Print full result summary JSON")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    if args.export_only:
        if not args.export:
            parser.error("--export-only requires --export DIR")
        store = load_store(args.store)
        export_meta = export_research(store, args.export)
        if not args.quiet:
            print(json.dumps(export_meta, indent=2, sort_keys=True))
        return 0
    overrides = {}
    if args.min_market_cap is not None:
        overrides["min_market_cap"] = args.min_market_cap
    if args.max_runway_months is not None:
        overrides["max_runway_months"] = args.max_runway_months
    if args.min_score is not None:
        overrides["min_display_score"] = args.min_score
    if args.max_display is not None:
        overrides["max_display"] = args.max_display
    result = run_watchlist(config=overrides, store_path=args.store, now=args.now)
    if args.export:
        store = load_store(args.store)
        export_meta = export_research(store, args.export)
        result["export"] = export_meta
    if args.post:
        try:
            _post_to_discord(result["payload"])
            result["posted"] = True
        except Exception as exc:
            result["posted"] = False
            result["post_error"] = type(exc).__name__
    if not args.quiet:
        if args.json:
            print(json.dumps({
                "now": result["now"],
                "stats": result["stats"],
                "config": result["config"],
                "candidates": [{
                    "ticker": c.get("ticker"), "cik": c.get("cik"),
                    "score": c.get("score"), "status": c.get("status"),
                    "market_cap": (c.get("market") or {}).get("market_cap"),
                    "runway_months": c.get("runway_months"),
                    "registration_stage": c.get("registration_stage"),
                    "likely": c.get("already_announced"),
                    "next_trigger": c.get("next_trigger"),
                    "factors": c.get("factors"),
                    "missing": c.get("missing"),
                } for c in result["candidates"]],
                "embed": result["payload"],
                "export": result.get("export"),
            }, indent=2, default=str))
        else:
            print(f"Watchlist run {result['now']} — "
                  f"{result['stats'].get('displayed', 0)} displayed / "
                  f"{result['stats'].get('eligible', 0)} eligible / "
                  f"{result['stats'].get('candidates_stored', 0)} stored")
            embed = result["payload"]["embeds"][0]
            print(embed.get("description", ""))
            for field in embed.get("fields", []):
                print(f"\n{field['name']}\n{field['value']}")
            if result["stats"].get("feed_errors"):
                print("Feed errors:", "; ".join(result["stats"]["feed_errors"][:5]))
    return 0 if result.get("posted", True) else 1


if __name__ == "__main__":
    sys.exit(main())


