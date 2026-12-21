"""Offline comparison: one pick per session, same universe for each method."""
from collections import defaultdict
from statistics import mean


def compare(universe):
    sessions=defaultdict(list)
    for row in universe:
        day=row.get("daily",{})
        if "rank" in day:
            sessions[day["days"][0]].append(row)
    history=defaultdict(list)
    returns=defaultdict(list)
    comparisons=0
    for date,rows in sorted(sessions.items()):
        # At each entry, use only outcomes observed strictly before that date.
        history.clear()
        for previous in universe:
            d=previous.get("daily",{})
            if ("option3" in d and d["days"][2]<date and d.get("resolved3","9999")<date):
                history[previous["channel"]].append(d["option3"])
        if len(rows)<2 or sum(map(len,history.values()))<100:
            continue
        comparisons+=1
        def estimate(row):
            past=history.get(row["channel"],[])
            # Shrink small samples toward zero. Clip training observations only.
            return sum(max(-1,min(1,x)) for x in past)/(len(past)+25)
        # Select before looking at exits. Compare only on fully priced sessions.
        picks=[max(rows,key=lambda r:r["score"]),max(rows,key=lambda r:r["daily"]["rank"]),
               max(rows,key=lambda r:(estimate(r),r["daily"]["rank"]))]
        if not all("option3" in r["daily"] for r in rows):
            continue
        returns["All (equal weight)"].append(mean(r["daily"]["option3"] for r in rows))
        for name,r in zip(("Gemini","Experimental","Prior category returns"),picks):
            returns[name].append(r["daily"]["option3"])
    n=len(returns.get("Gemini",[]))
    summary=f"Walk-forward comparison · {n}/{comparisons} fully priced multi-signal dates after 100 prior three-session outcomes."
    if n:
        summary+="\n\n"+" · ".join(f"{k}: {mean(v):+.2%}" for k,v in returns.items())
    return summary
