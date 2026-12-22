"""Deterministic sampling from EDGAR indexes. No access to alert credentials."""
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import time

import catalyst_scanner as c
import magnitude
import replay
import study


def sample(raw,year,q,size=500):
    records={}
    for line in raw.splitlines():
        parts=line.strip().split("|")
        if len(parts)!=5:
            continue
        cik,_,form,day,path=parts
        if form not in ("8-K","10-Q") or not cik.isdigit():
            continue
        m=re.fullmatch(r"edgar/data/(\d+)/(\d{10}-\d{2}-\d{6})\.txt",path)
        if not m or int(m[1])!=int(cik):
            continue
        dt=date.fromisoformat(day)
        if dt.year!=year or (dt.month-1)//3+1!=q:
            continue
        acc=m[2]
        url=f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-','')}/{acc}-index.htm"
        records[acc]=dict(cik=str(int(cik)),form=form,day=day,url=url,acc=acc)
    if not records:
        raise ValueError("Empty EDGAR index")
    return [records[k] for k in sorted(records,key=lambda k:hashlib.sha256(("v1:"+k).encode()).digest())[:size]]


def quarter(year,q):
    url=f"https://www.sec.gov/Archives/edgar/full-index/{year}/QTR{q}/master.idx"
    raw=c.fetch(url,limit=70_000_000)
    if len(raw)>=70_000_000:
        raise ValueError("Truncated index")
    return sample(raw.decode("latin1"),year,q)


def inspect(row,mapping):
    page=c.Page(c.fetch(row["url"]).decode("utf8","replace"))
    match=re.search(r"Accepted\s+(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)",page.text)
    if not match:
        raise ValueError("No acceptance time")
    stamp=datetime.fromisoformat(match[1]).replace(tzinfo=study.NY)
    body=c.filing_documents(row["url"],page,exhibits_only=row["form"]=="10-Q")
    extracted=magnitude.extract(body)
    symbols=mapping.get(row["cik"],[])
    ticker=symbols[0] if len(symbols)==1 and study.SYMBOL.fullmatch(symbols[0]) else None
    sic=re.search(r"\bSIC:\s*(\d{4})",page.text,re.I)
    details={"sic":sic[1] if sic else None}
    if extracted:
        try:
            facts=magnitude.facts_for(row["cik"],c.fetch)
            magnitude.enrich(extracted,facts,stamp.date())
            details["shares"]=magnitude.baseline(facts,"shares",stamp.date())
        except Exception as exc:
            details["facts_error"]=type(exc).__name__
    return dict(row,accepted=stamp.isoformat(),metrics=extracted,ticker=ticker,
                side=replay.signal(extracted),**details)


def scan(rows,done,limit,deadline):
    mapping=c.ticker_maps()[0]
    n=0
    for row in rows:
        prior=done.get(row["acc"],{})
        if prior.get("accepted") or prior.get("attempts",0)>=3:
            continue
        if n>=limit or time.monotonic()>deadline:
            break
        try:
            record=inspect(row,mapping)
        except Exception as exc:
            record=dict(row,error=c.safe_error(exc),attempts=prior.get("attempts",0)+1)
        done[row["acc"]]=record
        n+=1
    print("Scanned",n,"Total",len(done),"Read",sum("accepted" in r for r in done.values()),
          "Signals",sum(bool(r.get("side")) for r in done.values()),flush=True)


if __name__=="__main__":
    rows=quarter(2024,2)
    print("Manifest",len(rows),flush=True)
    data={}
    import historical_marks as hm
    import exchange_calendars
    cal=exchange_calendars.get_calendar("XNYS")
    # Control checks the pipeline and never enters the sampled results.
    control=dict(cik="1326380",form="10-Q",day="2024-06-11",acc="0001326380-24-000030",
                 url="https://www.sec.gov/Archives/edgar/data/1326380/000132638024000030/0001326380-24-000030-index.htm")
    check=inspect(control,{"1326380":["GME"]})
    event=next(hm.plan([check],cal,str(date.today())))
    print("Control",event["days"],event["shares"],flush=True)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(1) as pool:
        result=pool.submit(hm.load_market,event)
        scan(rows,data,100,time.monotonic()+300)
        print("MARKS",result.result())
    print("Errors",[r['error'] for r in data.values() if 'error' in r][:3])
    if not any("accepted" in r for r in data.values()):
        raise ValueError("No accepted observations")
    Path("sample.json").write_text(json.dumps(data,indent=2))
