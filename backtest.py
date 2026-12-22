"""Bounded historical batches. Data only on a dedicated branch."""
from collections import Counter,defaultdict
from datetime import date,datetime,timezone
import json
import os
from pathlib import Path
from statistics import mean,median
import time
import cohort
import historical_marks as hm

ROOT=Path("history/results")
PERIODS=[(y,q) for y in range(2022,2027) for q in range(1,5)]
PRIMARY="atm3"
STRATEGY_VERSION="v2_daily_7_45"


def save(path,data):
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data,sort_keys=True,allow_nan=False,indent=1)+"\n")
    tmp.replace(path)


def read(path):
    return json.loads(path.read_text()) if path.exists() else {}


def batch(root,now):
    # Interleave quarters in each annual block. Lock a manifest once selected.
    queue=[]
    for year,q in PERIODS:
        if (year,q)>=(now.year,1+(now.month-1)//3):
            continue
        name=f"{year}Q{q}"
        path=root/(name+".json")
        data=read(path)
        if data.get("finished"):
            continue
        queue.append((len(data.get("rows",{})),year,q,path,data))
    if not queue:
        return
    _,year,q,path,data=min(queue,key=lambda x:(x[0],x[1],x[2]))
    if not data:
        data=dict(manifest=cohort.quarter(year,q),rows={})
        save(path,data)
    rows=data["rows"]
    before=sum("accepted" in r for r in rows.values())
    try:
        cohort.scan(data["manifest"],rows,100,time.monotonic()+230)
    finally:
        data["finished"]=all(v["acc"] in rows and
            ("accepted" in rows[v["acc"]] or rows[v["acc"]].get("attempts",0)>=3)
            for v in data["manifest"])
        save(path,data)
    if sum("accepted" in r for r in rows.values())==before:
        raise RuntimeError("No new records read. Inspect EDGAR coverage.")


def resolve(jobs,marks,deadline,loader=hm.load_market):
    for r in sorted(jobs,key=lambda x:marks.get(x["acc"],{}).get("tries",0)):
        old=marks.get(r["acc"],{})
        if old.get("tries",0)>=3 or old.get("complete"):
            continue
        # Never relabel or mix a prior-version observation. Error-only entries
        # with no status are still retried under the current version.
        if old.get("status") and old.get("strategy_version","v1_daily_7_14")!=STRATEGY_VERSION:
            continue
        if time.monotonic()>deadline:
            break
        try:
            new=loader(r)
            result=dict(old,**new)
            result.setdefault("strategy_version",STRATEGY_VERSION)
            result.setdefault("execution_mode","eod_proxy")
            result.setdefault("quote_source","eod_close")
            result.pop("request_error",None)
            if new.get("status")=="observed":
                result.pop("quote_error",None)
                result.pop("rejected_truncated_query",None)
            result["complete"]=new["status"] in ("below cap","unknown cap") or all(
                k+str(n) in new for k in ("stock","atm","otm") for n in hm.HORIZONS)
        except Exception as exc:
            result=dict(old,request_error=type(exc).__name__)
        result["tries"]=old.get("tries",0)+1
        marks[r["acc"]]=result


def report(records,marks):
    counted=Counter()
    groups=defaultdict(list)
    for r in records:
        if "accepted" not in r:
            counted["filing errors"]+=1
            continue
        counted["read"]+=1
        if not r.get("side"):
            counted["no direction"]+=1
            continue
        if r["reason"]!="eligible":
            counted[r["reason"]]+=1
            continue
        m=marks.get(r["acc"],{})
        counted[m.get("status","awaiting prices")]+=1
        if m.get("request_error") or m.get("quote_error"):
            counted["request errors"]+=1
        if m.get("rejected_truncated_query"):
            counted["truncated option queries"]+=1
        if m.get("status")=="observed":
            groups[r["period"],r["group"],m.get("strategy_version","v1_daily_7_14")].append(m)
    lines=["# Historical SEC study", "",f"{len(records):,} / 10,000 sampled filings attempted.",
           " · ".join(f"{k} {v}" for k,v in sorted(counted.items())),"",
           "Daily snapshots only. Primary test = three-session ATM return after spread and modeled fees.",
           "Stock results are directional and include stocks without option quotes. No live ranking changes.","",
           "| Period | Setup | Series | Priced / eligible | Positive | Mean | Median |",
           "|---|---|---|---:|---:|---:|---:|"]
    for (period,group,version),rows in sorted(groups.items()):
        for label in ("atm","otm","stock","market","sector"):
            for n in (3,1,5):
                k=f"{label}{n}"
                v=[x[k] for x in rows if k in x]
                stats=f"{mean(x>0 for x in v):.1%} | {mean(v):+.2%} | {median(v):+.2%}" if v else "— | — | —"
                lines.append(f"| {period} | {group} · {version} | {k} | {len(v)}/{len(rows)} | {stats} |")
    if not groups:
        lines.append("\nNo qualifying priced observations yet.")
    lines.append("\nNo automated promotion. Missing quotes, ticker changes, splits and repeated disclosures can bias estimates.")
    return "\n".join(lines)+"\n"


def main():
    import exchange_calendars
    root=ROOT
    root.mkdir(exist_ok=True,parents=True)
    today=datetime.now(timezone.utc).date()
    batch(root,today)
    records=[r for p in sorted(root.glob("20??Q?.json")) for r in read(p)["rows"].values()]
    jobs=list(hm.plan(records,exchange_calendars.get_calendar("XNYS"),str(today)))
    path=root/"marks.json"
    marks=read(path)
    resolve(jobs,marks,time.monotonic()+100)
    save(path,marks)
    save(root/"decisions.json",{r["acc"]:{k:r[k] for k in ("group","reason","period","days") if k in r}
                                for r in records if r.get("side")})
    summary=report(records,marks)+hm.diagnostics(jobs,marks)
    (root/"README.md").write_text(summary)
    print(summary[:1000])
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"],"a") as f:
            f.write(summary)


if __name__=="__main__":
    main()
