"""Conservative event extraction. Keep source spans and dated denominators."""
from datetime import date, timedelta
import hashlib
import json
import math
import re

SCALE={"":1,"thousand":1e3,"million":1e6,"billion":1e9}
NUM=r"(\d[\d,]*(?:\.\d+)?)\s*(thousand|million|billion)?"
SHARES=NUM+r"\s+shares of (?:its |our |the company's )?(?:class [a-z] )?common stock"
CASH=r"\$\s*"+NUM
TERMS=[
    ("shares",r"\b(?:the company|we|the issuer) (?:has |have )?(?:issued and sold|sold|issued) (?:an aggregate of |a total of )?"+SHARES),
    ("shares",r"\b(?:maximum amount of |up to )"+SHARES+r"[^.]{0,120}\.\s*The Company sold the maximum number of shares registered under the ATM Program"),
    ("contract",r"\b(?:was awarded|has been awarded|received) (?:a |an )?(?:new )?(?:fully funded )?contract (?:worth|valued at|for) "+CASH+r"\b"),
    ("debt",r"\b(?:issued|closed (?:its |an? )?offering of) "+CASH+r"\s+(?:in )?aggregate principal amount of (?:its )?(?:[\d.]+%\s+)?(?:convertible |senior |secured |unsecured )*notes\b"),
    ("guidance",r"\b(?:guidance|outlook|forecast)\s+(?:for [\w ]{1,25} )?from "+CASH+r"\s+to "+CASH+r"\b"),
]
REGEX=[(k,re.compile(p,re.I)) for k,p in TERMS]
STALE=re.compile(r"\b(?:previously|prior to|may|might|expects? to|could|would|assuming|if|proposed|selling stockholders?)\b",re.I)
TAGS={"shares":[("dei","EntityCommonStockSharesOutstanding","shares")],
      "debt":[("us-gaap","Assets","USD")],
      "contract":[("us-gaap",tag,"USD") for tag in ("RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet")]}


def number(a,unit):
    return float(a.replace(",",""))*SCALE[(unit or "").lower()]


def extract(text):
    clean=" ".join(text.split())
    out={}
    for kind,pattern in REGEX:
        for m in pattern.finditer(clean):
            context=re.split(r"[.!?]\s+",clean[max(0,m.start()-160):m.start()])[-1]
            if STALE.search(context) or re.match(r"\s*(?:[-–—]|to\b|%|per share)",clean[m.end():],re.I):
                continue
            a,u,*other=m.groups()
            amount=number(a,u)
            if not 0<amount<1e16:
                continue
            r=dict(kind=kind,value=amount,evidence=m.group())
            if kind=="guidance":
                b,v=other
                if (u or "").lower()!=(v or "").lower():
                    continue
                new=number(b,v)
                if not 0<new<1e16 or new==amount:
                    continue
                r.update(new=new,pct=round(100*(new/amount-1),3))
            out.setdefault((kind,amount,r.get("new")),r)
    return list(out.values())[:10]


def baseline(facts,kind,day):
    candidates=[]
    for group,tag,unit in TAGS.get(kind,[]):
        for r in facts.get(group,{}).get(tag,{}).get("units",{}).get(unit,[]):
            try:
                filed=date.fromisoformat(r["filed"])
                end=date.fromisoformat(r["end"])
                if not end<=filed<day or not 0<float(r["val"])<math.inf:
                    continue
                if kind=="contract":
                    if r["form"] not in ("10-K","10-K/A") or not 350<=(end-date.fromisoformat(r["start"])).days<=380:
                        continue
                elif r["form"] not in ("10-Q","10-K","10-Q/A","10-K/A"):
                    continue
                if day-end>timedelta(days=460 if kind=="contract" else 160):
                    continue
                candidates.append((end,filed,tag,float(r["val"]),r.get("accn")))
            except (ValueError,TypeError,KeyError):
                continue
    if candidates:
        end,filed,tag,val,acc=max(candidates,key=lambda v:v[:2])
        if len({v[3] for v in candidates if v[:2]==(end,filed) and v[2]==tag})>1:
            return None
        return dict(end=str(end),filed=str(filed),tag=tag,value=val,accession=acc)


def enrich(metrics,facts,day):
    for m in metrics:
        base=baseline(facts,m["kind"],day)
        if base:
            m.update(base=base,pct=round(100*m["value"]/base["value"],3))
    return metrics


def facts_for(cik,fetch):
    url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json"
    return json.loads(fetch(url,attempts=1,limit=32_000_000))["facts"]


def issuer(event):
    m=re.search(r"/data/(\d+)/",event.url)
    return m[1] if m and event.source=="SEC" else ""


def signature(metric):
    return hashlib.sha256(" ".join(metric["evidence"].lower().split()).encode()).hexdigest()


def select(prepared,state,limit):
    prior={(r["research"].get("issuer"),signature(m)) for r in state.values()
           if isinstance(r,dict) and r.get("complete") and r.get("research")
           for m in r["research"].get("metrics",[])}
    def weight(pair):
        e,r=pair
        p=r["prepared"]
        metrics=p.get("metrics",[])
        new=[m for m in metrics if (issuer(e),signature(m)) not in prior]
        bonus=5 if new else (-5 if metrics else 0)
        if any(abs(m.get("pct",0))>=5 for m in new):
            bonus+=2
        return p["priority"]+bonus,e.published,e.key
    ranked=sorted(prepared,key=weight,reverse=True)
    # Give non-SEC feeds and distinct forms a chance without filling all
    # slots with boilerplate. Reserve a deterministic lower-ranked sample.
    selected=[]
    seen=set()
    for pair in ranked:
        e=pair[0]
        if len(selected)>=limit//2:
            break
        if (e.source,e.form) not in seen:
            selected.append(pair)
            seen.add((e.source,e.form))
    rest=[p for p in ranked if p not in selected]
    if len(ranked)>limit and limit>=4:
        sample=min(rest[limit-len(selected)-1:],key=lambda p:p[0].key)
        selected+=rest[:limit-len(selected)-1]+[sample]
    else:
        selected+=rest[:limit-len(selected)]
    return selected


def inspection_order(events,mapping):
    """Keep coverage across forms, then prefer mapped, distinct issuers."""
    first,unique,rest=[],[],[]
    forms,issuers=set(),set()
    quarterly=0
    for e in sorted(events,key=lambda x:x.published,reverse=True):
        if e.form=="10-Q":
            quarterly+=1
            if quarterly>2:
                rest.append(e)
                continue
        key=(e.source,e.form)
        cik=issuer(e)
        if key not in forms:
            first.append(e)
            forms.add(key)
        elif cik and cik not in issuers and mapping.get(str(int(cik))):
            unique.append(e)
        else:
            rest.append(e)
        if cik:
            issuers.add(cik)
    return first+unique+[e for e in rest if e.form!='10-Q']


def context(metrics):
    # Ratios are evidence for review. No probability or direction is inferred.
    labels={"shares":"shares sold/issued vs reported shares",
            "contract":"contract face value vs annual revenue",
            "debt":"note principal vs total assets",
            "guidance":"quoted guidance change"}
    for x in metrics:
        if "pct" not in x:
            continue
        base=x.get("base")
        if base:
            return f"{labels[x['kind']]} {x['pct']:.2f}% (base {base['end']})"
        return f"{labels[x['kind']]} {x['pct']:+.2f}%"
    return ""
