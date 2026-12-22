"""Public daily observations. No access to orders or brokerage accounts."""
import json
import time
from urllib.parse import urlencode
from urllib.request import urlopen

LIMIT = 5000


def query(db, sql):
    url = f"https://www.dolthub.com/api/v1alpha1/post-no-preference/{db}/master?"
    time.sleep(0.35)
    with urlopen(url + urlencode({"q": sql}), timeout=75) as response:
        data = json.load(response)
    if data.get("query_execution_status", "Success") != "Success":
        raise ValueError("Provider reported unsuccessful query")
    if not isinstance(data.get("rows"), list):
        raise ValueError(str(data.get('query_execution_message', 'No rows field'))[:160])
    return data["rows"]


def daily(db, symbols, day):
    from datetime import date, timedelta
    import re
    dt = date.fromisoformat(day)
    if not symbols or not all(re.fullmatch("[A-Z]{1,5}",s) for s in symbols):
        raise ValueError("bad symbols")
    names = ",".join(f"'{s}'" for s in symbols)
    where = f"WHERE date='{dt}' AND act_symbol IN ({names})"
    if db=="stocks":
        sql = f"SELECT act_symbol, date, open, close FROM ohlcv {where}"
    else:
        sql = (f"SELECT act_symbol, date, expiration, strike, call_put, bid, ask FROM option_chain {where} "
               f"AND expiration BETWEEN '{dt}' AND '{dt+timedelta(days=45)}' LIMIT {LIMIT}")
    rows = query(db,sql)
    if len(rows)>=LIMIT:
        if len(symbols)==1:
            raise ValueError("oversize chain")
        mid=len(symbols)//2
        return daily(db,symbols[:mid],day)+daily(db,symbols[mid:],day)
    if any(r["date"]!=day or r["act_symbol"] not in symbols for r in rows):
        raise ValueError("mismatched data")
    return rows


if __name__ == "__main__":
    for db in ("options","stocks"):
        try:
            rows=daily(db,["AAPL"],"2026-12-14")
            print(db,len(rows),rows[:1],flush=True)
        except Exception as exc:
            print("::warning::Daily data probe", db, str(exc)[:170])
