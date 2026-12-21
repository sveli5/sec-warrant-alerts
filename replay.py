"""Read-only, deterministic 8-K and 10-Q exhibit replay, isolated from live signals."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, date
import json
from pathlib import Path
import os
from statistics import mean,median
import re

import catalyst_scanner as c
import magnitude as m
import study
import prices


def history(cik,start,end):
    data=json.loads(c.fetch(f"https://data.sec.gov/submissions/CIK{cik:010d}.json",limit=12_000_000))
    recent=data["filings"]["recent"]
    if min(recent["filingDate"])>start:
        raise ValueError("Outside recent submissions coverage")
    rows=[]
    for i,form in enumerate(recent["form"]):
        if form not in ("8-K","10-Q") or not start<=recent["filingDate"][i]<=end:
            continue
        acc=recent["accessionNumber"][i]
        if not re.fullmatch(r"\d{10}-\d{2}-\d{6}",acc):
            raise ValueError("Unexpected accession")
        stamp=datetime.fromisoformat(recent["acceptanceDateTime"][i])
        if stamp.tzinfo is None:
            raise ValueError("Missing timezone")
        url=f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-','')}/{acc}-index.htm"
        rows.append((stamp,url,form))
    if not 1<=len(rows)<=12:
        raise ValueError("Choose a range with 1-12 filings")
    return sorted(rows)


def signal(metrics):
    sides=set()
    for x in metrics:
        if x["kind"]=="guidance":
            sides.add("bullish" if x["pct"]>0 else "bearish")
        elif x["kind"]=="shares":
            sides.add("bearish")
        elif x["kind"]=="contract":
            sides.add("bullish")
    return sides.pop() if len(sides)==1 else None


def sessions(cal,stamp):
    local=stamp.astimezone(study.NY)
    session=cal.date_to_session(str(local.date()),direction="next")
    if stamp>=cal.session_open(session):
        session=cal.next_session(session)
    return [str(cal.session_offset(session,n).date()) for n in (0,1,3)]


def measure(ticker,days,side):
    row=dict(bias=side,features={"evidence_score":0})
    bars,chains={},{}
    issues=[]
    def get(db):
        for day in days:
            try:
                rows=prices.daily(db,[ticker],day)
                if not rows:
                    issues.append(db+" missing "+day)
                elif db=="stocks":
                    bar={k:float(rows[0][k]) for k in ("open","close")}
                    if min(bar.values())>0:
                        bars[day]=bar
                else:
                    chains[day]=rows
            except Exception as exc:
                issues.append(f"{db} {day} {type(exc).__name__}")
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(get,["stocks","options"]))
    study.update(row,days,bars,chains,1.30)
    d=row["daily"]
    for key in ("rank","resolved1","resolved3"):
        d.pop(key,None)
    return dict(daily=d,issues=issues)


def summary(result):
    lines=["## Historical 8-K / 10-Q paper replay",
           f"{len(result)} filings, {sum(bool(r['side']) for r in result)} directional, "
           f"{sum('daily' in r for r in result)} distinct completed entry windows.",
           "Daily proxies only. Same-day financial facts excluded. Missing returns excluded.",
           "", "| Series | Sessions | n | Positive | Mean | Median |",
           "|---|---|---|---|---|---|"]
    for label in ("stock","option"):
        for n in ("1","3"):
            k=label+n
            v=[r["daily"][k] for r in result if k in r.get("daily",{})]
            stats=f"{sum(x>0 for x in v)/len(v):.1%} | {mean(v):+.2%} | {median(v):+.2%}" if v else "— | — | —"
            lines.append(f"| {label} | {n} | {len(v)} | {stats} |")
    lines.append(f"\nMissing or failed quote requests: {sum(len(r.get('issues',[])) for r in result)}")
    return "\n".join(lines)+"\n"


def main():
    import exchange_calendars
    p=argparse.ArgumentParser()
    p.add_argument("--cik",type=int,default=1326380)
    p.add_argument("--ticker",default="GME")
    p.add_argument("--start",default="2024-06-11")
    p.add_argument("--end",default="2024-06-11")
    args=p.parse_args()
    if not (re.fullmatch("[A-Z]{1,5}",args.ticker)
            and date.fromisoformat(args.start)<=date.fromisoformat(args.end)<date.today()):
        p.error("Invalid range or symbol")
    cal=exchange_calendars.get_calendar("XNYS")
    facts=m.facts_for(args.cik,c.fetch)
    result=[]
    seen=set()
    for stamp,url,form in history(args.cik,args.start,args.end):
        text=c.filing_documents(url,exhibits_only=form=="10-Q")
        cutoff=stamp.astimezone(study.NY).date()
        metrics=m.enrich(m.extract(text),facts,cutoff)
        fresh=[x for x in metrics if m.signature(x) not in seen]
        seen.update(map(m.signature,metrics))
        side=signal(fresh)
        days=sessions(cal,stamp)
        row=dict(form=form,url=url,accepted=stamp.isoformat(),ticker=args.ticker,metrics=metrics,side=side)
        result.append(row)
        print("REPLAY",url,stamp,[(x["kind"],x["value"],x.get("pct")) for x in metrics],side,flush=True)
        if side and days[-1]<str(date.today()) and not any(r.get("daily",{}).get("days")==days for r in result):
            row.update(measure(args.ticker,days,side))
            print("MARKS",row["daily"],row["issues"],flush=True)
    report=summary(result)
    print(report)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"],"a") as f:
            f.write(report)
    Path("replay.json").write_text(json.dumps(result,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
