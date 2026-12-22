"""Prospective, paper-only study. No live routing or trading authority."""
from copy import deepcopy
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
from comparison import compare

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
    fresh = 0 if stale else (30 if action and row.get("event_date") else 20 if action else 5)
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
        item = db.setdefault(key, dict(deepcopy(obs), ticker=record.get("ticker",""), version=1))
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


MIN_DTE, MAX_DTE = 7, 45
MAX_SPREAD_PCT = .20
BUCKETS = ("07_14","15_30","31_45")
STRATEGY_VERSION = "v2_daily_7_45"
INTEGRITY_VERSION = "v3_integrity_7_45"
MAX_ATM_DISTANCE = .025
LEGACY_VERSION = "v1_daily_7_14"


def monthly(day):
    """Standard monthly equity expiration: the third Friday, or the Thursday
    before it when the exchange observes a holiday."""
    d = date.fromisoformat(day) if isinstance(day,str) else day
    if d.weekday() == 3:
        d += timedelta(days=1)
    return d.weekday() == 4 and 15 <= d.day <= 21


def _spread(bid, ask):
    return 2*(ask-bid)/(ask+bid) if 0 < bid <= ask < math.inf else math.inf


def choose(chain, spot, side, entry, version=STRATEGY_VERSION, *, style="atm", audit=None):
    # v2 checks spread per contract so a wide nearest expiration falls back to
    # a later liquid one, prefers monthlies within the nearest DTE bucket, and
    # records the spread. v1 is preserved unchanged for baseline reproduction.
    legacy = version == LEGACY_VERSION
    lo, hi, cap = (7,14,.10) if legacy else (MIN_DTE,MAX_DTE,MAX_SPREAD_PCT)
    candidates = []
    counts = Counter()
    for r in chain:
        counts["rows"] += 1
        try:
            dte = (date.fromisoformat(r["expiration"])-date.fromisoformat(entry)).days
            strike = float(r["strike"])
        except (KeyError,TypeError,ValueError):
            continue
        if not (lo <= dte <= hi and str(r.get("call_put")).lower() == side and 0 < strike < math.inf):
            continue
        counts["side_dte"] += 1
        if version == INTEGRITY_VERSION:
            distance = (strike - spot) / spot
            if style == "atm" and abs(distance) > MAX_ATM_DISTANCE + 1e-9:
                continue
            if style == "otm" and not 0 < distance * (1 if side=="call" else -1) <= .05 + 1e-9:
                continue
        counts["near"] += 1
        try:
            bid,ask = float(r["bid"]),float(r["ask"])
        except (KeyError,TypeError,ValueError):
            continue
        spread_pct = _spread(bid,ask)
        if math.isfinite(spread_pct):
            counts["quoted"] += 1
            if spread_pct > cap + 1e-9:
                counts["wide"] += 1
        if not legacy and spread_pct > cap + 1e-9:
            continue
        candidates.append((dte,abs(strike-spot),strike,r,spread_pct,
                           (0 if dte <= 14 else 1 if dte <= 30 else 2,
                            0 if monthly(r["expiration"]) else 1)))
    if audit is not None:
        audit.update(counts)
        if not candidates:
            for field, reason in (("rows","empty_entry_chain"), ("side_dte","no_side_or_dte"),
                                  ("near","no_close_strike"), ("quoted","invalid_quote")):
                if not counts[field]:
                    audit["missing_reason"] = reason
                    break
            else:
                audit["missing_reason"] = "spread_rejected"
    if not candidates:
        return None
    if legacy:
        r = min(candidates,key=lambda c:c[:3])[3]
        bid,ask = float(r["bid"]),float(r["ask"])
        spread_pct = _spread(bid,ask)
        if spread_pct > cap + 1e-9:
            return None
        bucket = None
    else:
        dte,_,_,r,spread_pct,(bucket,_) = min(candidates,key=lambda c:(c[5],c[0],c[1],c[2]))
        bid,ask = float(r["bid"]),float(r["ask"])
    out = dict(expiration=r["expiration"],strike=float(r["strike"]),side=side,
               dte=(date.fromisoformat(r["expiration"])-date.fromisoformat(entry)).days,
               bid=bid,ask=ask,spread=round(spread_pct,5),spread_pct=round(spread_pct,5),
               strategy_version=version)
    if bucket is not None:
        out["dte_bucket"]=BUCKETS[bucket]
    return out


def update(row, days, bars, chains, fee):
    entry = days[0]
    out = row.setdefault("daily", {"days":days, "fee":fee})
    if entry not in bars and "spot" not in out:
        return
    sign = 1 if row["bias"]=="bullish" else -1
    if "spot" not in out:
        out.update(spot=bars[entry]["close"], opening=bars[entry]["open"])
    spot = out["spot"]
    if entry in chains and "contract" not in out:
        contract = choose(chains[entry],spot,"call" if sign==1 else "put",entry)
        if contract:
            out["contract"] = contract
            out["strategy_version"] = contract["strategy_version"]
            out.pop("skip",None)
            # Directional continuation hypothesis, recorded separately from evidence.
            move = sign*(spot/out["opening"]-1)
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
                    out["resolved"+n]=str(datetime.now(NY).date())
                    out["exit_bid"+n]=bid
                    out["option"+n]=round((bid-c["ask"]-out["fee"]/100)/c["ask"],6)
                break


def eligible(db,cal):
    # A single issuer/session contributes once, using the first received filing.
    used=set()
    for _, item in sorted(db.items(),key=lambda kv:(kv[1]["observed"],kv[0])):
        for row in item["rows"]:
            dates=schedule(item,row,cal)
            if isinstance(dates,str):
                row["status"]=dates
                continue
            k=(item["ticker"],dates[0])
            if k in used:
                row["status"]="additional issuer/session"
                continue
            used.add(k)
            row["status"]="eligible"
            yield item["ticker"],row,dates


def resolve(db,cal,today,fetch=prices.daily):
    import time
    deadline=time.monotonic()+420
    jobs=list(eligible(db,cal))
    needed=defaultdict(set)
    for ticker,r,days in jobs:
        d=r.get("daily",{})
        if days[0]>today or (date.fromisoformat(today)-date.fromisoformat(days[0])).days>30:
            continue
        for n,day in zip(("0","1","3"),days):
            if day>today:
                continue
            if ("spot" if n=="0" else "stock"+n) not in d:
                needed[day,"stocks"].add(ticker)
            if "skip" not in d and ("contract" if n=="0" else "option"+n) not in d:
                needed[day,"options"].add(ticker)
    bars=defaultdict(dict)
    chains=defaultdict(lambda:defaultdict(list))
    errors=0
    for (day,db_name),symbols in sorted(needed.items(),reverse=True):
        for i in range(0,len(symbols),6):
            if time.monotonic()>deadline:
                errors+=1
                break
            try:
                for r in fetch(db_name,sorted(symbols)[i:i+6],day):
                    s=r["act_symbol"]
                    if db_name=="stocks":
                        bar={k:float(r[k]) for k in ("open","close")}
                        if all(0<v<math.inf for v in bar.values()):
                            bars[s][day]=bar
                    else:
                        chains[s][day].append(r)
            except Exception as exc:
                print("::warning::Missing",db_name,day,type(exc).__name__)
                errors+=1
    for ticker,r,days in jobs:
        try:
            update(r,days,bars[ticker],chains[ticker],1.30)
        except (ValueError,KeyError,TypeError,OverflowError):
            errors+=1
    return errors


def report(db,errors):
    counts=Counter()
    groups=defaultdict(list)
    universe=[]
    for item in db.values():
        if item["source"]=="legacy":
            counts["legacy events excluded"]+=1
            continue
        if not item["rows"]:
            counts["prefilter" if item.get("filtered") else "no valid signal"]+=1
        for r in item["rows"]:
            route="sent" if r["channel"] in item["sent"] else (
                "below cutoff" if r["score"]<item["threshold"] else "undelivered")
            counts[route]+=1
            counts[r.get("status","pending")]+=1
            if r.get("status")!="eligible":
                continue
            d=r.get("daily",{})
            counts["contracts selected" if "contract" in d else d.get("skip","pending / no quotes")]+=1
            universe.append(r)
            rank=d.get("rank")
            groups["All eligible"].append(d)
            groups[route].append(d)
            groups[r["channel"]].append(d)
            groups[f'Gemini {r["score"]//10*10}+ (10pt band)'].append(d)
            if rank is not None:
                groups[f'Experimental {rank//10*10}+ (10pt band)'].append(d)
    lines=["# Catalyst study · daily observations", "",
           f"{len(db)} archived events · {errors} data errors or deferred batches",
           "Overnight SEC signals only. Daily snapshots, not 9:45 ET fills. "
           "Option returns include a modeled $1.30 round trip. Missing quotes excluded.",
           "", " · ".join(f"{k}: {v}" for k,v in sorted(counts.items())), "",
           "| Group | Horizon | Stock n / directional mean | Options n | Positive | Mean | Median |",
           "|---|---|---|---|---|---|---|"]
    for name,rows in sorted(groups.items()):
        for n in ("1","3"):
            s=[d["stock"+n] for d in rows if "stock"+n in d]
            v=[d["option"+n] for d in rows if "option"+n in d]
            stock=f"{len(s)} / {mean(s):+.2%}" if s else "0 / —"
            stats=f"{len(v)} | {sum(x>0 for x in v)/len(v):.1%} | {mean(v):+.2%} | {median(v):+.2%}" if v else "0 | — | — | —"
            lines.append(f"| {name} | +{n} | {stock} | {stats} |")
    lines.extend(["",compare(universe)])
    return "\n".join(lines)+"\n"


def main():
    from exchange_calendars import get_calendar
    import catalyst_scanner as scanner
    now=datetime.now(timezone.utc)
    ROOT.mkdir(parents=True,exist_ok=True)
    path=ROOT/"events.json"
    db=json.loads(path.read_text()) if path.exists() else {}
    collect(db,scanner.load_state())
    def save():
        path.write_text(json.dumps(db,sort_keys=True,indent=1,allow_nan=False)+"\n")
    save()
    errors=resolve(db,get_calendar("XNYS"),str(now.astimezone(NY).date()))
    save()
    result=report(db,errors)
    (ROOT/"README.md").write_text(result)
    print("Research",result[:500])
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"],"a") as f:
            f.write(result)
    local=now.astimezone(NY)
    week=local.strftime("%G-W%V")
    marker=ROOT/f"{week}.md"
    if local.weekday()==4 and not marker.exists() and os.getenv("SEND_REPORT")=="true" and db:
        scanner.post("material-events","**Weekly catalyst study · cumulative paper results**\n"+
                     result.split("| Group")[0][:850]+"\n"+
                     "\n".join(line for line in result.splitlines() if line.startswith(("| Group","| All eligible")))+
                     "\n<https://github.com/sveli5/sec-warrant-alerts/tree/catalyst-data/research>")
        marker.write_text(result)


if __name__=="__main__":
    main()
