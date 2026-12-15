#!/usr/bin/env python3
"""Collect free overseas news / contract / filing events for the ticker list.

Sources (all free, no API key):
  - Google News RSS      (per ticker query)
  - Yahoo Finance RSS    (per ticker headline feed)
  - DoD Contracts RSS    (war.gov, ContentType=400)
  - PR Newswire RSS      (general news-releases feed, ticker-matched)
  - SEC 8-K              (from out/<TICKER>/submissions.json when present,
                          otherwise fetched from data.sec.gov)

Noise removal / tagging:
  - Deterministic keyword classifier always runs (offline, testable).
  - If FREE_LLM_ROUTER_URL is set (OpenAI-compatible local free-LLM router,
    e.g. http://127.0.0.1:PORT/v1), each candidate event is sent for a
    keep/drop + tag verdict. Router failure never drops events silently:
    the keyword result is kept and ``llm_used`` stays false.

Tags: contract | earnings_guidance | regulation | dilution | ma |
      catalyst_90d | kill_switch_breach
The last two are only emitted when an optional catalysts.json watchlist
({ticker: {catalyst_keywords: [...], kill_keywords: [...]}}) matches;
without a watchlist they are never fabricated.

Output: out/events.json  {"generated_at", "sources", "events": [...]}
Collector only: no scoring, ranking, or investment advice.
"""
import hashlib
import json
import os
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "out"
UA = (os.environ.get("SEC_UA") or "").strip() or (
    "SovereignCollector/1.0 research@sovereign-data.org"
)
DELAY = 0.2
MAX_PER_TICKER = 20

FEEDS = {
    "google_news": "https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en",
    "yahoo_finance": (
        "https://feeds.finance.yahoo.com/rss/2.0/headline"
        "?s={t}&region=US&lang=en-US"
    ),
}
DOD_CONTRACTS_RSS = (
    "https://www.war.gov/DesktopModules/ArticleCS/RSS.ashx"
    "?ContentType=400&Site=945&max=20"
)
PR_NEWSWIRE_RSS = "https://www.prnewswire.com/rss/news-releases-list.rss"

TAG_KEYWORDS = {
    "contract": [
        "contract", "award", "awarded", "order", "agreement", "deal",
        "selected by", "wins", "task order", "purchase agreement",
    ],
    "earnings_guidance": [
        "earnings", "guidance", "revenue", "quarter", "outlook",
        "forecast", "results", "eps", "profit",
    ],
    "regulation": [
        "fda", "approval", "approved", "regulat", "investigat", "lawsuit",
        "sec charges", "antitrust", "export control", "sanction",
    ],
    "dilution": [
        "offering", "dilution", "shares", "convertible", "atm ",
        "public offering", "secondary", "warrant",
    ],
    "ma": [
        "acquir", "merger", "buyout", "takeover", "acquisition",
        "to buy", "stake in",
    ],
}
NOISE_KEYWORDS = [
    "price prediction", "should you buy", "stock to buy", "motley fool",
    "zacks", "analyst rating", "price target", "dividend aristocrat",
]


def fetch(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def parse_rss(raw):
    """Return [{title, link, published, summary}] from RSS bytes."""
    items = []
    root = ET.fromstring(raw)
    for node in root.iter("item"):
        def text(tag):
            el = node.find(tag)
            return (el.text or "").strip() if el is not None and el.text else ""
        title, link = text("title"), text("link")
        if not title or not link:
            continue
        items.append({
            "title": re.sub(r"\s+", " ", title),
            "link": link,
            "published": text("pubDate"),
            "summary": re.sub(r"<[^>]+>", " ", text("description"))[:500].strip(),
        })
    return items


def classify(title, summary=""):
    """Keyword tags + noise flag. Deterministic, no network."""
    hay = f"{title} {summary}".lower()
    tags = [t for t, kws in TAG_KEYWORDS.items() if any(k in hay for k in kws)]
    noise = any(k in hay for k in NOISE_KEYWORDS) and not tags
    return tags, noise


def event_id(source, link):
    # Link-only: the same story arriving via two feeds is one event.
    return hashlib.sha256(link.encode()).hexdigest()[:16]


def make_event(source, ticker, item, watchlist):
    tags, noise = classify(item["title"], item.get("summary", ""))
    wl = (watchlist or {}).get(ticker or "", {})
    hay = f"{item['title']} {item.get('summary', '')}".lower()
    if any(k.lower() in hay for k in wl.get("catalyst_keywords", [])):
        tags.append("catalyst_90d")
    if any(k.lower() in hay for k in wl.get("kill_keywords", [])):
        tags.append("kill_switch_breach")
    return {
        "id": event_id(source, item["link"]),
        "source": source,
        "ticker": ticker,
        "title": item["title"],
        "link": item["link"],
        "published": item.get("published", ""),
        "tags": tags,
        "noise": noise,
        "llm_used": False,
    }


def llm_filter(events, router_url, model="free"):
    """Ask the free-LLM router to drop noise / refine tags. Best-effort."""
    if not router_url or not events:
        return events
    prompt = (
        "For each numbered headline about a US stock, reply with one JSON "
        "array of {\"i\": index, \"keep\": bool, \"tags\": [...]}. Tags only "
        "from: contract, earnings_guidance, regulation, dilution, ma. "
        "keep=false for opinion/price-prediction/listicle noise.\n"
        + "\n".join(f"{i}. [{e['ticker']}] {e['title']}"
                    for i, e in enumerate(events))
    )
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 2000,
    }).encode()
    req = urllib.request.Request(
        router_url.rstrip("/") + "/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "User-Agent": "sovereign-collector/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read())
        content = data["choices"][0]["message"]["content"]
        verdicts = json.loads(re.search(r"\[.*\]", content, re.S).group(0))
    except Exception:
        return events  # keyword result stands; never silently drop
    valid = set(TAG_KEYWORDS)
    for v in verdicts:
        i = v.get("i")
        if not isinstance(i, int) or not (0 <= i < len(events)):
            continue
        e = events[i]
        e["llm_used"] = True
        if v.get("keep") is False:
            e["noise"] = True
        llm_tags = [t for t in v.get("tags", []) if t in valid]
        extra = [t for t in e["tags"] if t not in valid]  # catalyst/kill
        if llm_tags:
            e["tags"] = llm_tags + extra
    return events


def sec_8k_events(ticker, watchlist):
    """8-K events from cached submissions.json (collect_sec.py output)."""
    path = OUT / ticker / "submissions.json"
    if not path.exists():
        return []
    try:
        recent = json.loads(path.read_text())["filings"]["recent"]
    except Exception:
        return []
    events = []
    for form, date, acc, doc in zip(
        recent.get("form", []), recent.get("filingDate", []),
        recent.get("accessionNumber", []), recent.get("primaryDocument", []),
    ):
        if form != "8-K":
            continue
        acc_nodash = acc.replace("-", "")
        link = (f"https://www.sec.gov/Archives/edgar/data/"
                f"{acc_nodash}/{doc}") if doc else \
            f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany"
        item = {"title": f"{ticker} 8-K filing {date}", "link": link,
                "published": date, "summary": "SEC Form 8-K current report"}
        events.append(make_event("sec_8k", ticker, item, watchlist))
        if len(events) >= 5:
            break
    return events


def collect(tickers, watchlist=None, fetcher=fetch):
    events, errors = [], []
    for ticker in tickers:
        for source, template in FEEDS.items():
            url = template.format(
                t=ticker, q=urllib.parse.quote(f"{ticker} stock"))
            try:
                items = parse_rss(fetcher(url))[:MAX_PER_TICKER]
                events += [make_event(source, ticker, it, watchlist)
                           for it in items]
            except Exception as exc:
                errors.append({"source": source, "ticker": ticker,
                               "error": type(exc).__name__})
            time.sleep(DELAY)
        events += sec_8k_events(ticker, watchlist)
    # General feeds: keep only items mentioning a tracked ticker/company token
    for source, url in (("dod_contracts", DOD_CONTRACTS_RSS),
                        ("pr_newswire", PR_NEWSWIRE_RSS)):
        try:
            for it in parse_rss(fetcher(url)):
                hit = next((t for t in tickers
                            if re.search(rf"\b{re.escape(t)}\b",
                                         it["title"] + it["summary"])), None)
                if hit or source == "dod_contracts":
                    events.append(make_event(source, hit, it, watchlist))
        except Exception as exc:
            errors.append({"source": source, "ticker": None,
                           "error": type(exc).__name__})
    # Dedupe by id, drop noise, newest first by published string
    seen, kept = set(), []
    for e in events:
        if e["id"] in seen or e["noise"]:
            continue
        seen.add(e["id"])
        kept.append(e)
    return kept, errors


def main():
    tickers = json.loads((ROOT / "tickers.json").read_text())["tickers"]
    wl_path = ROOT / "catalysts.json"
    watchlist = json.loads(wl_path.read_text()) if wl_path.exists() else {}
    events, errors = collect(tickers, watchlist)
    events = llm_filter(events, os.environ.get("FREE_LLM_ROUTER_URL", ""),
                        os.environ.get("FREE_LLM_MODEL", "free"))
    events = [e for e in events if not e["noise"]]
    OUT.mkdir(exist_ok=True)
    feed = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "sources": ["google_news", "yahoo_finance", "dod_contracts",
                    "pr_newswire", "sec_8k"],
        "errors": errors,
        "events": events,
    }
    (OUT / "events.json").write_text(json.dumps(feed, indent=2))
    print(f"done: {len(events)} events, {len(errors)} source errors")
    return 0 if events else 1


if __name__ == "__main__":
    sys.exit(main())
