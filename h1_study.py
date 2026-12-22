"""H1 stock experiment and blinded data audit. Research only, never trading.

Implements the H1 design in Catalyst_Edge_Research.md as far as the available
data allows. The strict clock is the 09:55 gap and 10:00-10:01 entry. When only
daily bars exist the caller must opt into ``DAILY_CLOCK``, which is labelled a
proxy and refuses the intraday-only windows. Nothing here fabricates a quote,
a timestamp or a return.
"""
from collections import Counter, defaultdict
from datetime import date
import math
from statistics import mean, median, pstdev

STRICT_CLOCK = "intraday_0955_1000"
DAILY_CLOCK = "daily_proxy"
INCLUDE_ITEMS = {"1.01", "1.02", "2.05", "2.06", "4.02", "5.02"}
EXCLUDE_ITEMS = {"2.01", "2.02", "2.03", "3.02", "5.01"}
GAP_Z_MIN = 1.5
MIN_PRIOR_CLOSE = 10.0
MIN_SESSIONS = 20
MIN_RISK_SESSIONS = 60
MIN_DOLLAR_VOLUME = 25_000_000
INTRADAY_WINDOWS = ("open_to_0945", "0945_to_close")
WINDOWS = ("prior_close_to_open", "open_to_0945", "0945_to_close", "open_to_close",
           "close_to_1", "close_to_3", "close_to_5", "open_to_1", "open_to_3", "open_to_5")


def num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def excess_gap(prior_close, decision_px, spy_prior, spy_px):
    """Market-adjusted return from prior close to the decision price."""
    a, b, c, d = (num(x) for x in (prior_close, decision_px, spy_prior, spy_px))
    if None in (a, b, c, d) or min(a, c) <= 0:
        return None
    return (b/a-1)-(d/c-1)


def gap_z(gap, history):
    """Standardized gap against prior close-to-close market-adjusted returns."""
    values = [v for v in (num(x) for x in history or []) if v is not None]
    if gap is None or len(values) < 2:
        return None
    sd = pstdev(values)
    return (gap-mean(values))/sd if sd > 0 else None


def direction(z):
    """+1/-1 only at |z| >= 1.5; 0 means no qualifying move."""
    if z is None or abs(z) < GAP_Z_MIN:
        return 0
    return 1 if z > 0 else -1


def beta(stock_returns, spy_returns):
    pairs = [(num(a), num(b)) for a, b in zip(stock_returns, spy_returns)]
    pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
    if len(pairs) < MIN_SESSIONS:
        return None
    xs = [b for _, b in pairs]
    ys = [a for a, _ in pairs]
    mx, my = mean(xs), mean(ys)
    den = sum((x-mx)**2 for x in xs)
    return sum((x-mx)*(y-my) for x, y in zip(xs, ys))/den if den > 0 else None


def signed_excess(d, stock_return, spy_return, b):
    """Y = d x (stock - beta x SPY) over one entry-to-exit interval."""
    s, m = num(stock_return), num(spy_return)
    if not d or s is None or m is None or b is None:
        return None
    return d*(s-b*m)


def eligible_items(items, form="8-K"):
    """H1 item proxy. Amendments and repeats are handled by the caller."""
    if form != "8-K":
        return False
    s = {str(x) for x in (items or [])}
    return bool(s & INCLUDE_ITEMS) and not (s & EXCLUDE_ITEMS)


def security_eligible(prior_close, dollar_volume, sessions, risk_sessions):
    """Point-in-time universe checks. Missing inputs fail closed."""
    p, v = num(prior_close), num(dollar_volume)
    return (p is not None and v is not None and p >= MIN_PRIOR_CLOSE
            and v >= MIN_DOLLAR_VOLUME and sessions >= MIN_SESSIONS
            and risk_sessions >= MIN_RISK_SESSIONS)


def window_returns(prices):
    """Compute only windows whose inputs exist. Absent keys stay absent."""
    p = {k: num(v) for k, v in prices.items()}

    def ret(a, b):
        x, y = p.get(a), p.get(b)
        return y/x-1 if x is not None and y is not None and x > 0 else None

    pairs = {"prior_close_to_open": ("prior_close", "open"),
             "open_to_0945": ("open", "p945"),
             "0945_to_close": ("p945", "close"),
             "open_to_close": ("open", "close"),
             "close_to_1": ("close", "c1"),
             "close_to_3": ("close", "c3"),
             "close_to_5": ("close", "c5"),
             "open_to_1": ("open", "o1"),
             "open_to_3": ("open", "o3"),
             "open_to_5": ("open", "o5")}
    out = {}
    for name, (a, b) in pairs.items():
        value = ret(a, b)
        if value is not None:
            out[name] = value
    return out


def event_returns(prices, mode=STRICT_CLOCK):
    """Return z, direction and direction-adjusted window returns.

    Strict mode uses the 09:55 gap. Daily mode uses the open as a labelled
    proxy and drops the intraday-only windows. Both refuse to invent inputs.
    """
    if mode == STRICT_CLOCK:
        gap = excess_gap(prices.get("prior_close"), prices.get("p955"),
                         prices.get("spy_prior_close"), prices.get("spy_p955"))
    elif mode == DAILY_CLOCK:
        gap = excess_gap(prices.get("prior_close"), prices.get("open"),
                         prices.get("spy_prior_close"), prices.get("spy_open"))
    else:
        raise ValueError("unknown mode")
    z = gap_z(gap, prices.get("history"))
    d = direction(z)
    windows = window_returns(prices) if d else {}
    if mode == DAILY_CLOCK:
        windows = {k: v for k, v in windows.items() if k not in INTRADAY_WINDOWS}
    return {"z": z, "direction": d, "clock": mode,
            "gap": gap, "windows": {k: d*v for k, v in windows.items()}}


def match_score(event, control):
    """Distance defined in the report. None when any required term is missing."""
    ez, cz = num(event.get("z")), num(control.get("z"))
    ev, cv = num(event.get("volume")), num(control.get("volume"))
    es, cs = num(event.get("sigma")), num(control.get("sigma"))
    if None in (ez, cz, ev, cv, es, cs) or min(ev, cv, es, cs) <= 0:
        return None
    terms = [abs(ez-cz), abs(math.log(ev/cv)), abs(math.log(es/cs))]
    if max(terms) > 1:
        return None
    return sum(terms) + (0.5 if str(event.get("sic", ""))[:2] != str(control.get("sic", ""))[:2] else 0)


def match(event, controls):
    """Fixed-date, same-gap-sign, |z|>=1.5, different-issuer control."""
    if direction(event.get("z")) == 0:
        return None
    best = None
    for control in controls:
        if (control.get("date") != event.get("date")
                or control.get("issuer") == event.get("issuer")
                or direction(control.get("z")) != direction(event.get("z"))):
            continue
        score = match_score(event, control)
        if score is None:
            continue
        key = (score, str(control.get("date")), str(control.get("id")))
        if best is None or key < best[0]:
            best = (key, control)
    return best[1] if best else None


def describe(values):
    v = [x for x in (num(x) for x in values) if x is not None]
    if not v:
        return {"n": 0}
    return {"n": len(v), "mean": mean(v), "median": median(v),
            "positive": sum(x > 0 for x in v)/len(v)}


def _cluster_variance(values, labels):
    n = len(values)
    if n < 2:
        return None
    mu = mean(values)
    sums = defaultdict(float)
    for x, label in zip(values, labels):
        sums[label] += x-mu
    groups = len(sums)
    if groups < 2:
        return None
    return groups/(groups-1)*sum(s*s for s in sums.values())/n**2


def clustered_se(values, issuers, months):
    """Conservative max of issuer- and month-clustered standard errors."""
    v = [num(x) for x in values]
    keep = [(x, i, m) for x, i, m in zip(v, issuers, months) if x is not None]
    if len(keep) < 2:
        return None
    xs = [x for x, _, _ in keep]
    vars_ = [q for q in (_cluster_variance(xs, [i for _, i, _ in keep]),
                         _cluster_variance(xs, [m for _, _, m in keep])) if q is not None]
    return math.sqrt(max(vars_)) if vars_ else None


def paired_effect(event_values, control_values, issuers=None, months=None):
    pairs = [(num(a), num(b)) for a, b in zip(event_values, control_values)]
    pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
    diff = [a-b for a, b in pairs]
    out = describe(diff)
    if issuers is not None and months is not None and diff:
        se = clustered_se(diff, issuers[:len(diff)], months[:len(diff)])
        if se:
            out["se"] = se
            out["t"] = mean(diff)/se if se else None
    return out


def run(events, controls=None, mode=STRICT_CLOCK):
    """Event-arm and matched-control stock summaries for H1.

    Matching uses only pre-entry fields (date, gap sign, |z|, volume, sigma,
    SIC). Outcomes are computed afterwards and never used to select events.
    """
    arm = []
    for event in events:
        r = event_returns(event, mode)
        if r["direction"] == 0:
            continue
        arm.append(dict(event, z=r["z"], direction=r["direction"], windows=r["windows"]))
    result = {"clock": mode, "n_events": len(events), "n_qualified": len(arm),
              "windows": {w: describe([r["windows"].get(w) for r in arm]) for w in WINDOWS}}
    if controls is not None:
        pool = [dict(c, z=event_returns(c, mode)["z"]) for c in controls]
        matched = []
        for r in arm:
            c = match(r, pool)
            if c is None:
                continue
            cr = event_returns(c, mode)
            if cr["direction"] == 0:
                continue
            matched.append((r, cr))
        issuers = [r.get("issuer") for r, _ in matched]
        months = [str(r.get("date", ""))[:7] for r, _ in matched]
        result["matched_n"] = len(matched)
        result["match_fraction"] = len(matched)/len(arm) if arm else None
        result["matched"] = {
            w: paired_effect([r["windows"].get(w) for r, _ in matched],
                             [c["windows"].get(w) for _, c in matched], issuers, months)
            for w in WINDOWS}
    return result


def audit(rows, marks=None, intraday_available=False, history_available=False):
    """Blinded inventory: counts and coverage only, never returns."""
    marks = marks or {}
    counts = Counter()
    counts.update({k: 0 for k in ("h1_item_match", "historical_ticker_verified",
                                 "prior_close_available", "option_contract_selected")})
    years = defaultdict(Counter)
    for row in rows:
        year = str(row.get("accepted") or "unknown")[:4]
        counts["filings"] += 1
        years[year]["filings"] += 1
        if row.get("form") == "8-K":
            counts["form_8k"] += 1
            years[year]["form_8k"] += 1
        if row.get("side"):
            counts["directional"] += 1
            years[year]["directional"] += 1
        if row.get("accepted"):
            counts["accepted_at_present"] += 1
        items = row.get("item_numbers")
        if not items:
            counts["item_numbers_unavailable"] += 1
        elif eligible_items(items, row.get("form", "")):
            counts["h1_item_match"] += 1
            years[year]["h1_item_match"] += 1
        if row.get("ticker"):
            counts["ticker_present"] += 1
        if row.get("symbol_source") == "filing_cover":
            counts["historical_ticker_verified"] += 1
        if row.get("shares"):
            counts["shares_present"] += 1
        mark = marks.get(row.get("acc"), {})
        if mark.get("entry"):
            counts["prior_close_available"] += 1
        if mark.get("atm") or mark.get("otm"):
            counts["option_contract_selected"] += 1
    counts["intraday_0955_quote_available"] = int(bool(intraday_available))
    counts["intraday_1000_quote_available"] = int(bool(intraday_available))
    counts["gap_history_60d_evaluated"] = int(bool(history_available))
    blocking = []
    if not counts.get("h1_item_match"):
        blocking.append("no item-matched 8-K events")
    if not intraday_available:
        blocking.append("no 09:55/10:00 consolidated quotes")
    if not history_available:
        blocking.append("no 60-session gap history")
    return {"counts": dict(counts),
            "by_year": {k: dict(v) for k, v in sorted(years.items())},
            "h1_verdict": "untestable_now" if blocking else "testable",
            "blocking": blocking}


def render_audit(result):
    lines = ["# H1 data audit (blinded)", "",
             f"Verdict: **{result['h1_verdict']}**", "",
             "| Check | Count |", "|---|---:|"]
    for key, value in sorted(result["counts"].items()):
        lines.append(f"| {key} | {value} |")
    lines += ["", "| Year | Filings | 8-K | Directional | H1 item match |",
              "|---|---:|---:|---:|---:|"]
    for year, row in result["by_year"].items():
        lines.append(f"| {year} | {row.get('filings',0)} | {row.get('form_8k',0)} | "
                     f"{row.get('directional',0)} | {row.get('h1_item_match',0)} |")
    lines += ["", "Blocking gaps: " + (", ".join(result["blocking"]) or "none")]
    return "\n".join(lines)+"\n"
