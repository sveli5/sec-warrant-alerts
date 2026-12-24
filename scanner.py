import os
import re
import time
import requests
from bs4 import BeautifulSoup
from google import genai

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
DISCORD_WEBHOOK = os.environ["DISCORD_WEBHOOK"]

# SEC requires a custom User-Agent in "Name email@domain.com" format
SEC_HEADERS = {"User-Agent": "MarketResearchAlerts trader_alerts@example.com"}
TARGET_FORMS = ["424B5", "EFFECT", "S-1", "S-3"]

client = genai.Client(api_key=GEMINI_API_KEY)


def get_recent_filings():
    url = "https://sec.gov"
    resp = requests.get(url, headers=SEC_HEADERS, timeout=15)
    soup = BeautifulSoup(resp.content, "xml")
    filings = []
    for entry in soup.find_all("entry"):
        title = entry.title.text
        link = entry.link["href"]
        for form in TARGET_FORMS:
            if title.startswith(f"{form} -"):
                filings.append({"form": form, "title": title, "index_url": link})
                break
    return filings


def get_filing_text(index_url):
    time.sleep(0.2) # Respect SEC 10 req/sec limit
    resp = requests.get(index_url, headers=SEC_HEADERS, timeout=15)
    soup = BeautifulSoup(resp.text, "html.parser")
    for row in soup.select("table.tableFile tr"):
        cols = row.find_all("td")
        if len(cols) > 3 and (".htm" in cols[2].text):
            doc_href = cols[2].find("a")["href"].replace("/ix?doc=", "")
            doc_url = "https://sec.gov" + doc_href
            time.sleep(0.2)
            doc_resp = requests.get(doc_url, headers=SEC_HEADERS, timeout=20)
            text = BeautifulSoup(doc_resp.text, "html.parser").get_text(" ", strip=True)
            return text[:25000] # First ~25k chars covers cover page & summary
    return ""


def analyze_with_ai(form, title, text):
    prompt = f"""
    You are a pre-market equity dilution analyst. Read this SEC {form} filing ({title}).
    If this filing involves common stock offerings, pre-funded ($0.001) warrants, regular warrants, or an EFFECT resale unlock, output ONLY a 2-line punchy trading headline:
    Line 1: **[TICKER or COMPANY] ({form})** — Exact shares/warrants count, strike prices ($0.001 vs regular), and blocker %.
    Line 2: **Trading Takeaway:** Immediate dilution/dumping impact in 12 words or less.
    If there are NO warrants, NO share offerings, and it is irrelevant (like debt-only or employee plans), reply strictly with: SKIP
    
    Filing Text:
    {text}
    """
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
    )
    return response.text.strip()


def send_discord(message, embeds=None):
    if not message and not embeds:
        return None
    payload = {"content": (message or "")[:1900]}
    if embeds:
        payload["embeds"] = embeds
    response = requests.post(DISCORD_WEBHOOK, json=payload, timeout=10)
    # If Discord rejects the appended watchlist embed, never let it suppress
    # the existing live alert content.
    if embeds and getattr(response, "status_code", 200) >= 400:
        return requests.post(DISCORD_WEBHOOK, json={"content": payload["content"]}, timeout=10)
    return response


def watchlist_embeds_safe(now=None):
    """Build the watchlist embed; any failure returns [] and never blocks alerts."""
    try:
        import dilution_watchlist
        result = dilution_watchlist.run_watchlist(now=now)
        return result.get("payload", {}).get("embeds", [])
    except Exception as exc:
        print(f"Watchlist skipped: {type(exc).__name__}")
        return []


def main():
    filings = get_recent_filings()
    alerts = []
    for f in filings[:20]: # Scans the 20 most recent matching filings
        try:
            text = get_filing_text(f["index_url"])
            if not text:
                continue
            result = analyze_with_ai(f["form"], f["title"], text)
            if "SKIP" not in result.upper():
                alerts.append(f"{result}\n<{f['index_url']}>")
        except Exception as e:
            print(f"Error on {f['title']}: {e}")

    if alerts:
        message = "**🚨 PRE-MARKET SEC WARRANT & DILUTION HEADLINES:**\n\n" + "\n\n".join(alerts)
    else:
        message = "✅ **Pre-Market SEC Scan Complete:** No major warrant or EFFECT filings in the latest batch."
    embeds = watchlist_embeds_safe()
    send_discord(message, embeds=embeds)
    return message, embeds


if __name__ == "__main__":
    main()
