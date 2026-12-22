"""Optional offline replay from complete regular-session minute snapshots."""
from datetime import datetime,timedelta
import math
from historical_marks import FEE,HORIZONS,option_return,strategy
import study


def evaluate(event,cal,quotes,style="atm",eod=None):
    # Input: datetime -> (underlying, chain) for one issuer. Quote timestamps
    # label the moment observed, never the beginning of a future bar.
    # eod: optional session date -> (underlying, chain) closing snapshot. It
    # only fills fixed-horizon marks; the 20% stop requires intraday bids.
    if event.get("reason")!="eligible" or style not in ("atm","otm"):
        raise ValueError("Require an eligible signal and known strike rule")
    start=cal.session_open(event["days"]["0"]).to_pydatetime()+timedelta(minutes=15)
    if datetime.fromisoformat(event["accepted"])>=start:
        return {"status":"no timely entry","execution_mode":"none","quote_source":"none",
                "missing_reason":"accepted after entry time"}
    if start not in quotes:
        return {"status":"no timely entry","execution_mode":"none","quote_source":"none",
                "missing_reason":"no intraday entry quote"}
    spot,chain=quotes[start]
    if not math.isfinite(spot) or spot<=0 or not event.get("shares") or spot*event["shares"]["value"]<5e8:
        return {"status":"cap unavailable or below floor","execution_mode":"none","quote_source":"none"}
    side="call" if event["side"]=="bullish" else "put"
    contract=strategy(chain,spot,side,event["days"]["0"],style,
                      event.get("strategy_version",study.STRATEGY_VERSION))
    if not contract:
        return {"status":"no valid entry","execution_mode":"none","quote_source":"none",
                "missing_reason":"no qualifying contract"}
    out={"status":"priced","contract":contract,"entry_at":start.isoformat(),
         "execution_mode":"intraday_0945","quote_source":"intraday"}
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
            source="intraday"
            if mark is None and eod:
                close=eod.get(str(session.date()))
                mark=option_return(contract,close[1]) if close else None
                source="eod_close"
            if mark is not None:
                out[f"fixed{i}"]=mark
                if source!="intraday":
                    out.setdefault("quote_source_by_horizon",{})[f"fixed{i}"]=source
                    out["quote_source"]="mixed"
            if not gap and (stopped is not None or mark is not None):
                out[f"stop{i}"]=stopped if stopped is not None else mark
    out["incomplete_path"]=gap
    return out
