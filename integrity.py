"""Point-in-time checks for the opt-in historical replay only."""
from datetime import datetime, timedelta
import re
from urllib.parse import parse_qs, urljoin, urlparse

import catalyst_scanner as sec
import study


def common_symbol(page):
    """Use the stock row of the filing's Section 12(b) table, never today's map."""
    symbols = set()
    for text, _ in page.rows:
        if not re.search(r"\b(common (?:stock|shares)|ordinary shares)\b", text, re.I):
            continue
        if re.search(r"\b(warrants?|units?|preferred|rights?|notes?)\b", text, re.I):
            continue
        match = re.search(
            r"\s([A-Z]{1,5})\s+(?i:(?:the )?(?:new york stock exchange|nyse|nasdaq|cboe)\b)",
            " ".join(text.split()),
        )
        if match and match[1] not in {"USD", "PAR", "VALUE", "NONE", "STOCK", "THE"}:
            symbols.add(match[1])
    return next(iter(symbols)) if len(symbols) == 1 else None


def primary_url(row, page):
    index = row["url"]
    directory = urlparse(index).path.rsplit("/", 1)[0]
    for text, links in page.rows:
        if not re.match(r"^1\s", text) or row["form"] not in text:
            continue
        for link in links:
            if link.startswith(("/ix?doc=", "/ixviewer/doc/action?doc=")):
                link = parse_qs(urlparse(link).query).get("doc", [""])[0]
            url = urljoin(index, link)
            parts = urlparse(url)
            if (sec.sec_url(url) and parts.netloc == urlparse(index).netloc
                    and parts.path.rsplit("/", 1)[0] == directory
                    and parts.path.lower().endswith((".htm", ".html"))):
                return url
    raise ValueError("Missing primary filing")


PRIOR = re.compile(
    r"\b(?:previously (?:reported|announced|disclosed|issued|communicated|provided|released)|as (?:first |earlier )?"
    r"(?:announced|disclosed|reported) (?:in|on)|reiterat\w*|reaffirm\w*|"
    r"during (?:the )?(?:first|second|third|fourth|prior|last) (?:quarter|year))\b", re.I)
EXCHANGE = re.compile(r"\b(?:in exchange for|upon (?:the )?(?:conversion|exercise) of|warrant exchange)\b", re.I)
DATED = re.compile(r"\b(?:on|dated|as of)\s+([A-Za-z]{3,9}\.? \d{1,2},? \d{4}|\d{4}-\d{2}-\d{2})\b", re.I)


# A dateline often follows a guidance headline in an EX-99 release.
DATELINE = re.compile(
    r"\b([A-Za-z]{3,9}\.? \d{1,2},? \d{4})\s*(?:[—–]|--|\(?(?:BUSINESS WIRE|GLOBE NEWSWIRE|PRNewswire))",
    re.I)


def freshness(body, metric, accepted):
    """Conservative local evidence screen. This cannot detect every prior news release."""
    text = " ".join(body.split())
    quote = " ".join(metric["evidence"].split())
    hits = list(re.finditer(re.escape(quote), text, re.I)) if quote else []
    if not hits:
        return "evidence_not_found"
    cutoff = accepted - timedelta(days=1)
    while cutoff.weekday() >= 5:
        cutoff -= timedelta(days=1)
    dated = False
    for hit in hits:
        before = re.split(r"[.!?;]\s+", text[:hit.start()])[-1][-220:]
        after = re.split(r"[.!?;]\s+", text[hit.end():], maxsplit=1)[0][:180]
        context = before + quote + after
        if metric["kind"] == "shares" and EXCHANGE.search(context):
            return "non_cash_exchange"
        if PRIOR.search(context):
            return "previously_disclosed"
        stamps = DATED.findall(context)
        stamps.extend(DATELINE.findall(text[max(0,hit.start()-300):hit.end()+500]))
        for stamp in stamps:
            for fmt in ("%B %d %Y", "%b %d %Y", "%Y-%m-%d"):
                try:
                    day = datetime.strptime(stamp.replace(",", "").replace(".", ""), fmt).date()
                except ValueError:
                    continue
                if day < cutoff:
                    return "stale_date"
                if day > accepted:
                    return "future_date"
                dated = True
                break
    if metric["kind"] == "shares" and not dated:
        return "undated_issuance"
    return "no_stale_cue"


def audit(row):
    """Re-read only directional candidates. Keep the frozen sample immutable."""
    url = row["url"]
    expected = (f"https://www.sec.gov/Archives/edgar/data/{int(row['cik'])}/"
                f"{row['acc'].replace('-', '')}/{row['acc']}-index.htm")
    if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", row["acc"]) or url != expected:
        raise ValueError("Unexpected filing identity")
    page = sec.Page(sec.fetch(url).decode("utf8", "replace"))
    primary = primary_url(row, page)
    raw = sec.fetch(primary)
    ticker = common_symbol(sec.Page(raw.decode("utf8", "replace")))
    body = sec.filing_documents(url, page, exhibits_only=row["form"] == "10-Q",
                                cached_primary=(primary, raw))
    accepted = datetime.fromisoformat(row["accepted"]).astimezone(study.NY).date()
    checks = [freshness(body, m, accepted) for m in row["metrics"]
              if m["kind"] in {"shares","contract","guidance","guidance_text"}]
    if not checks:
        checks = ["evidence_not_found"]
    reason = next((c for c in checks if c != "no_stale_cue"), None)
    return dict(ticker=ticker, original_ticker=row.get("ticker"), symbol_source=primary,
                freshness=checks, exclusion=reason or (None if ticker else "no_unique_stock_symbol"))
