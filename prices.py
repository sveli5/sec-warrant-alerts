"""Public daily observations. No access to orders or brokerage accounts."""
import json
import time
from urllib.parse import urlencode
from urllib.request import urlopen


def query(db, sql):
    url = f"https://www.dolthub.com/api/v1alpha1/post-no-preference/{db}/master?"
    time.sleep(0.35)
    with urlopen(url + urlencode({"q": sql}), timeout=25) as response:
        data = json.load(response)
    if "rows" not in data:
        raise ValueError(str(data.get('query_execution_message', 'No rows field'))[:160])
    return data["rows"]


if __name__ == "__main__":
    for db, table in [('stocks','ohlcv'), ('options','option_chain')]:
        try:
            print(db, query(db, f"SELECT * FROM {table} WHERE date='2025-12-05' AND act_symbol='AAPL' LIMIT 1"))
        except Exception as exc:
            print("::warning::Daily data probe", db, str(exc)[:170])
