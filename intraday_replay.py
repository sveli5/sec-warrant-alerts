"""Optional offline replay from complete regular-session minute snapshots."""
from datetime import datetime,timedelta
import math
from historical_marks import FEE,HORIZONS,option_return,strategy
import study


def evaluate(event,cal,quotes,style="atm"):
    # Input: datetime -> (underlying, chain) for one issuer. Quote timestamps
    # label the moment observed, never the beginning of a future bar.
    if event.get("reason")!="eligible" or style not in ("atm","otm"):
        raise ValueError("Require an eligible signal and known strike rule")
    start=cal.session_open(event["days"]["0"]).to_pydatetime()+timedelta(minutes=15)
    if datetime.fromisoformat(event["accepted"])>=start or start not in quotes:
        return {"status":"no timely entry"}
    spot,chain=quotes[start]
    if not math.isfinite(spot) or spot<=0 or not event.get("shares") or spot*event["shares"]["value"]<5e8:
        return {"status":"cap unavailable or below floor"}
    side="call" if event["side"]=="bullish" else "put"
    contract=strategy(chain,spot,side,event["days"]["0"],style)
    if not contract:
        return {"status":"no valid entry"}
    out={"status":"priced","contract":contract,"entry_at":start.isoformat()}
    stopped=None
    gap=False
    for i in range(6):
        session=cal.session_offset(event["days"]["0"],i)
        t=cal.session_open(session).to_pydatetime() if i else start+timedelta(minutes=1)
        end=cal.session_close(session).to_pydatetime()-timedelta(minutes=1)
        while t<=end and not gap and stopped is None:
            mark=option_return(contract,quotes[t][1]) if t in quotes else None
            if mark is None:
                gap=True
            elif mark+FEE/100/contract["ask"]<=-.20+1e-10:
                stopped=mark
                out["stop_at"]=t.isoformat()
            t+=timedelta(minutes=1)
        if i in HORIZONS:
            mark=option_return(contract,quotes[end][1]) if end in quotes else None
            if mark is not None:
                out[f"fixed{i}"]=mark
            if not gap and (stopped is not None or mark is not None):
                out[f"stop{i}"]=stopped if stopped is not None else mark
    out["incomplete_path"]=gap
    return out
