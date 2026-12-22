"""Conservative close-to-close study, with explicit missing marks."""
from collections import defaultdict
from datetime import datetime, date, timedelta
from statistics import mean, median
import math
import re
import prices
import study

HORIZONS=(1,3,5)
FEE=1.30
LIMIT=5000


def split(day):
    if day<"2025-01-01":
        return "discovery"
    return "validation" if day<"2026-01-01" else "holdout"


def plan(records,cal,asof):
    """Never use a same-day filing to justify an entry after its release window."""
    used=set()
    seen={}
    for r in sorted(records,key=lambda r:(r.get("accepted",""),r["acc"])):
        if not r.get("side"):
            continue
        stamp=datetime.fromisoformat(r["accepted"])
        d=stamp.astimezone(study.NY).date()
        session=cal.date_to_session(str(d),direction="next")
        if stamp>=cal.session_open(session):
            if stamp<cal.session_close(session):
                r["reason"]="intraday"
                continue
            session=cal.next_session(session)
        days={str(n):str(cal.session_offset(session,n).date()) for n in (-1,0,*HORIZONS)}
        r.update(days=days,period=split(days["0"]))
        metrics=[x for x in r["metrics"] if x["kind"] in {"shares","guidance","guidance_text","contract"}]
        if len(metrics)!=1:
            r["reason"]="ambiguous"
            continue
        x=metrics[0]
        r["group"]=x["kind"]+" "+r["side"]
        key=(r["cik"],x["kind"],x["value"],x.get("new"))
        duplicate=key in seen and d-seen[key]<=timedelta(days=90)
        seen[key]=d
        identity=(r["cik"],days["0"])
        if duplicate or identity in used:
            r["reason"]="duplicate"
            continue
        used.add(identity)
        if not r["ticker"]:
            r["reason"]="unmapped"
        elif days["5"]>=asof:
            r["reason"]="immature"
        elif split(days["5"])!=r["period"]:
            r["reason"]="period boundary"
        else:
            r["reason"]="eligible"
            yield r


def sector(sic):
    if not sic:
        return None
    n=int(sic)
    if 6000<=n<6800:return "XLF"
    if 1300<=n<1400:return "XLE"
    if 2830<=n<2840 or 8000<=n<8100:return "XLV"
    if 7370<=n<7380 or 3670<=n<3680:return "XLK"
    if 4900<=n<5000:return "XLU"
    return None


def strategy(chain,spot,side,entry,style):
    if style=="otm":
        chain=[q for q in chain if 0<((float(q["strike"])/spot-1)*(1 if side=="call" else -1))<=.05]
    return study.choose(chain,spot,side,entry)


def option_return(contract,chain):
    for q in chain:
        if (q["expiration"]==contract["expiration"] and float(q["strike"])==contract["strike"]
                and q["call_put"].lower()==contract["side"]):
            bid,ask=float(q["bid"]),float(q["ask"])
            if 0<=bid<=ask<math.inf and ask>0:
                return (bid-contract["ask"]-FEE/100)/contract["ask"]
    return None


def calculate(r,market):
    symbol=r["ticker"]
    dates=r["days"]
    sign=1 if r["side"]=="bullish" else -1
    def close(t,n):
        val=market.get(dates[str(n)],{}).get(t)
        return val if val and 0<val<math.inf else None
    entry=close(symbol,0)
    if not entry:
        return {"status":"missing entry"}
    base=close(symbol,-1)
    out={"entry":entry,"status":"observed"}
    if base and r.get("shares"):
        out["cap"]=base*r["shares"]["value"]
        if out["cap"]<500_000_000:
            return dict(out,status="below cap")
    else:
        out["status"]="unknown cap"
    chains=market.get("chains",{})
    for n in HORIZONS:
        end=close(symbol,n)
        if not end:
            continue
        out[f"stock{n}"]=sign*(end/entry-1)
        for name,t in [("market","SPY"),("sector",sector(r.get("sic")))]:
            if t and close(t,n) and close(t,0):
                out[name+str(n)]=out[f"stock{n}"]-sign*(close(t,n)/close(t,0)-1)
    for style in ("atm","otm"):
        contract=strategy(chains.get(dates["0"],[]),entry,"call" if sign==1 else "put",dates["0"],style)
        if not contract:
            continue
        out[style]=contract
        for n in HORIZONS:
            value=option_return(contract,chains.get(dates[str(n)],[]))
            if value is not None:
                out[style+str(n)]=value
    return out


def load_market(r,query=prices.query):
    ticker=r["ticker"]
    if not re.fullmatch("[A-Z]{1,5}",ticker):
        raise ValueError("Bad ticker")
    dates=[str(date.fromisoformat(d)) for d in r["days"].values()]
    days=",".join(f"'{d}'" for d in dates)
    names=",".join(f"'{x}'" for x in {ticker,"SPY",sector(r.get("sic"))} if x)
    data={"chains":defaultdict(list)}
    sql=f"SELECT act_symbol,date,close FROM ohlcv WHERE date IN ({days}) AND act_symbol IN ({names})"
    for row in query("stocks",sql):
        data.setdefault(row["date"],{})[row["act_symbol"]]=float(row["close"])
    result=calculate(r,data)
    if result["status"]!="observed":
        return result
    entry=date.fromisoformat(r["days"]["0"])
    option="Call" if r["side"]=="bullish" else "Put"
    sql=("SELECT date,expiration,strike,call_put,bid,ask FROM option_chain "
         f"WHERE date IN ({days}) AND act_symbol='{ticker}' AND call_put='{option}' "
         f"AND expiration BETWEEN '{entry+timedelta(days=7)}' AND '{entry+timedelta(days=45)}' LIMIT {LIMIT}")
    try:
        rows=query("options",sql)
        if len(rows)>=LIMIT:
            result["rejected_truncated_query"]=len(rows)
            raise ValueError("Truncated chain")
        for q in rows:
            data["chains"][q["date"]].append(q)
        result=calculate(r,data)
        result["option_rows"]={k:len(v) for k,v in data["chains"].items()}
    except Exception as exc:
        result["quote_error"]=type(exc).__name__
    return result


def diagnostics(jobs,marks):
    """Equal-weight issuers, date-separated estimates, no live override."""
    groups=defaultdict(lambda:defaultdict(lambda:defaultdict(list)))
    for r in jobs:
        d=marks.get(r["acc"],{})
        if d.get("status")=="observed" and "atm3" in d:
            groups[r["group"]+" · "+d.get("strategy_version","v1_daily_7_14")][r["period"]][r["cik"]].append(d["atm3"])
    lines=["", "## Primary test by distinct issuer", "",
           "Each issuer has equal weight. Approximate 95% intervals ignore common market shocks.",
           "Discovery covers 2022–24, validation 2025, holdout 2026. No live score updates."]
    for group,periods in sorted(groups.items()):
        lines.append("\n**"+group+"**")
        for period in ("discovery","validation","holdout"):
            values=[mean(v) for v in periods[period].values()]
            n=len(values)
            if n<30:
                lines.append(f"- {period}: {n} issuers, insufficient for interval")
                continue
            from statistics import stdev
            half=1.96*stdev(values)/math.sqrt(n)
            estimate=mean(values)
            lines.append(f"- {period}: {n} issuers, {estimate:+.2%} ({estimate-half:+.2%} to {estimate+half:+.2%})")
    return "\n".join(lines)+"\n"
