"""Prospective, paper-only study. No live routing or trading authority."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
from statistics import mean, median
from zoneinfo import ZoneInfo

import prices

NY = ZoneInfo("America/New_York")
ROOT = Path("ledger/research")
CHANNELS = {"earnings-guidance", "financing-alerts", "warrant-alerts", "material-events",
            "government-contracts", "regulatory-alerts", "fda-catalysts"}
SYMBOL = re.compile("[A-Z]{1,5}")
CHANGE = re.compile(r"\b(raised?|raises|increased?|increases|cuts?|reduced?|reduces|lowers?|lowered|"
                    r"priced|entered into|executed|awarded|granted|approved|issued|terminated|signed|"
                    r"withdrew|withdrawn|missed|failed|met|completed)\b", re.I)
OLD = re.compile(r"previously (?:announced|reported|disclosed)|as (?:previously|formerly) "
                 r"(?:announced|reported)|reaffirm|may (?:issue|sell)|from time to time", re.I)


def revision(quote):
    """Only simple, comparable, single-point guidance pairs. Abstain on ranges."""
    number = r"\$\s*([\d,]+(?:\.\d+)?)\s*(million|billion|thousand)?"
    m = re.search(r"\b(?:guidance|outlook|forecast)\b[^.;]{0,50}?\bfrom\s+" + number +
                  r"\s+to\s+" + number + r"(?![\d.]\d|\d|,?\d)", quote, re.I)
    if not m or re.match(r"\s*(?:[-–—]|to\b|%)", quote[m.end():], re.I):
        return None
    a, u, b, v = m.groups()
    if (u or "").lower() != (v or "").lower():
        return None
    a, b = (float(n.replace(",", "")) for n in (a,b))
    if not (0 < a < 1e16 and 0 < b < 1e16):
        return None
    return round(100*(b/a-1), 3)


def assess(item, row, repeated):
    q = row["evidence"]
    change = revision(q) if row["channel"] == "earnings-guidance" else None
    numeric = bool(re.search(r"\$\s*\d|\d\s*%|\d[\d,.]*\s+(?:million|billion|shares)", q, re.I))
    action = bool(CHANGE.search(q))
    stale = bool(OLD.search(q)) or repeated
    try:
        age = (datetime.fromisoformat(item["observed"]).date()-date.fromisoformat(row["event_date"])).days
        stale |= age > 1 or age < 0
    except (ValueError, KeyError):
        pass
    # Evidence strength is all we know before a quote. Do not impute surprise.
    size = min(35, round(abs(change)*2)) if change is not None else (15 if numeric else 0)
    fresh = 0 if stale else (20 if action else 5)
    return dict(revision_pct=change, size=size, freshness=fresh, repeat=repeated,
                stale=stale, evidence_score=size+fresh)


def collect(db, state):
    for key, record in state.items():
        if not re.fullmatch("[0-9a-f]{64}", key) or not isinstance(record, dict):
            continue
        obs = record.get("research")
        if not obs and not record.get("alerts"):
            continue
        if not obs:
            obs = dict(observed=record["seen"], source="legacy", rows=record["alerts"])
        item = db.setdefault(key, dict(obs, ticker=record.get("ticker",""), version=1))
        item["sent"] = record.get("sent", [])
        item["delivered"] = record.get("delivered_at", {})
    seen = {}
    for key,item in sorted(db.items(), key=lambda kv: (kv[1]["observed"],kv[0])):
        for row in item["rows"]:
            fingerprint = hashlib.sha256(" ".join(row["evidence"].lower().split()).encode()).hexdigest()
            ident = (item["ticker"] or key, fingerprint)
            when = datetime.fromisoformat(item["observed"])
            repeated = ident in seen and when-seen[ident] <= timedelta(days=30)
            seen[ident] = when
            if "features" not in row:
                row["features"] = assess(item,row,repeated)


def schedule(item, row, cal):
    if item["source"] != "SEC" or not SYMBOL.fullmatch(item["ticker"]):
        return "no unique SEC ticker"
    if row["channel"] not in CHANNELS or row["bias"] not in ("bullish","bearish"):
        return "non-directional or indirect"
    if row["features"]["repeat"]:
        return "repeated evidence"
    t = datetime.fromisoformat(item["observed"])
    if row["score"] >= item["threshold"]:
        stamp = item["delivered"].get(row["channel"])
        if not stamp:
            return "awaiting delivery"
        t = max(t, datetime.fromisoformat(stamp))
    local = t.astimezone(NY)
    session = cal.date_to_session(str(local.date()), direction="next")
    if cal.session_open(session) <= t:
        if t < cal.session_close(session):
            return "intraday"
        session = cal.next_session(session)
    return [str(cal.session_offset(session,n).date()) for n in (0,1,3)]


def choose(chain, spot, side, entry):
    candidates = []
    for r in chain:
        dte = (date.fromisoformat(r["expiration"])-date.fromisoformat(entry)).days
        strike = float(r["strike"])
        if 7 <= dte <= 14 and r["call_put"].lower() == side and 0 < strike < math.inf:
            candidates.append((dte,abs(strike-spot),strike,r))
    if not candidates:
        return None
    r = min(candidates,key=lambda c:c[:3])[3]
    bid,ask = float(r["bid"]),float(r["ask"])
    if not 0 < bid <= ask < math.inf or 2*(ask-bid)/(ask+bid) > .100000001:
        return None
    return dict(expiration=r["expiration"],strike=float(r["strike"]),side=side,
                bid=bid,ask=ask,spread=round(2*(ask-bid)/(ask+bid),5))


def update(row, days, bars, chains, fee):
    entry = days[0]
    out = row.setdefault("daily", {"days":days, "fee":fee})
    if entry not in bars:
        return
    sign = 1 if row["bias"]=="bullish" else -1
    spot = out.setdefault("spot",bars[entry]["close"])
    if entry in chains and "contract" not in out:
        contract = choose(chains[entry],spot,"call" if sign==1 else "put",entry)
        if contract:
            out["contract"] = contract
            out.pop("skip",None)
            # Directional continuation hypothesis, recorded separately from evidence.
            move = sign*(spot/bars[entry]["open"]-1)
            out["move"] = round(move,6)
            out["reaction"] = 25 if 0 < move <= .03 else (10 if move > .03 else 0)
            out["liquidity"] = 10 if contract["spread"] <= .05 else 5
            out["rank"] = row["features"]["evidence_score"]+out["reaction"]+out["liquidity"]
        else:
            out["skip"]="no qualifying ATM quote"
    for n,day in zip(("1","3"),days[1:]):
        if day in bars:
            out.setdefault("stock"+n,round(sign*(bars[day]["close"]/spot-1),6))
        c = out.get("contract")
        if not c or day not in chains or "option"+n in out:
            continue
        for q in chains[day]:
            if (q["expiration"]==c["expiration"] and float(q["strike"])==c["strike"]
                    and q["call_put"].lower()==c["side"]):
                bid = float(q["bid"])
                if 0 <= bid <= float(q["ask"]) < math.inf and float(q["ask"])>0:
                    out["exit_bid"+n]=bid
                    out["option"+n]=round((bid-c["ask"]-out["fee"]/100)/c["ask"],6)
                break
