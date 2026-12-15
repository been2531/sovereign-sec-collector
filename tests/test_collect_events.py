import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import collect_events as ce

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>NVDA wins Army contract award</title>
<link>https://example.com/a</link><pubDate>Mon, 15 Dec 2026</pubDate>
<description>contract</description></item>
<item><title>Should you buy NVDA? Price prediction</title>
<link>https://example.com/b</link><pubDate>Mon, 15 Dec 2026</pubDate>
<description>opinion</description></item>
</channel></rss>"""


def test_parse_and_classify():
    items = ce.parse_rss(RSS)
    assert len(items) == 2
    tags, noise = ce.classify(items[0]["title"])
    assert "contract" in tags and not noise
    tags, noise = ce.classify(items[1]["title"])
    assert noise


def test_collect_dedupes_and_drops_noise():
    def fake_fetch(url, timeout=30):
        return RSS
    events, errors = ce.collect(["NVDA"], {}, fetcher=fake_fetch)
    titles = [e["title"] for e in events]
    assert titles.count("NVDA wins Army contract award") == 1
    assert not any("Price prediction" in t for t in titles)


def test_watchlist_tags_only_when_configured():
    item = {"title": "NVDA earnings beat", "link": "https://x/1",
            "published": "", "summary": ""}
    plain = ce.make_event("google_news", "NVDA", item, {})
    assert "catalyst_90d" not in plain["tags"]
    wl = {"NVDA": {"catalyst_keywords": ["earnings beat"],
                   "kill_keywords": ["guidance cut"]}}
    tagged = ce.make_event("google_news", "NVDA", item, wl)
    assert "catalyst_90d" in tagged["tags"]
    assert "earnings_guidance" in tagged["tags"]


def test_llm_failure_keeps_keyword_result():
    events = [ce.make_event("google_news", "NVDA",
                            {"title": "NVDA contract", "link": "https://x/2",
                             "published": "", "summary": ""}, {})]
    out = ce.llm_filter(events, "http://127.0.0.1:9/v1")
    assert len(out) == 1 and out[0]["llm_used"] is False


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(name, "PASS")
