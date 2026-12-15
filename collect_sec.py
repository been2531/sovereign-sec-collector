#!/usr/bin/env python3
"""Collect public SEC EDGAR data for a fixed ticker list.

Downloads, for each ticker in tickers.json:
  - submissions history  (data.sec.gov/submissions/CIK##########.json)
  - company facts        (data.sec.gov/api/xbrl/companyfacts/CIK##########.json)

Output goes to out/<TICKER>/ plus out/manifest.json.
This is a data collector only: no scoring, ranking, or investment advice.

SEC fair-access rules: declare a User-Agent with a contact address and stay
under 10 requests/second. Set SEC_UA in the environment to override the
default User-Agent.
"""
import json
import os
import pathlib
import sys
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "out"
UA = (
    os.environ.get("SEC_UA") or ""
).strip() or "shiba__inu research been2531@users.noreply.github.com"
DELAY = 0.2  # seconds between requests (5 req/s, under the SEC limit)


def fetch_json(url):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept-Encoding": "gzip, deflate",
            "Host": url.split("/")[2],
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            import gzip

            raw = gzip.decompress(raw)
    return json.loads(raw)


def main():
    tickers = json.loads((ROOT / "tickers.json").read_text())["tickers"]
    OUT.mkdir(exist_ok=True)

    mapping = fetch_json("https://www.sec.gov/files/company_tickers.json")
    time.sleep(DELAY)
    by_ticker = {
        row["ticker"].upper(): int(row["cik_str"]) for row in mapping.values()
    }

    manifest = {"collected": [], "missing": [], "errors": []}
    for ticker in tickers:
        cik = by_ticker.get(ticker.upper())
        if cik is None:
            manifest["missing"].append(ticker)
            print(f"{ticker}: no CIK mapping")
            continue
        cik10 = f"{cik:010d}"
        dest = OUT / ticker
        dest.mkdir(exist_ok=True)
        ok = True
        for name, url in (
            ("submissions.json", f"https://data.sec.gov/submissions/CIK{cik10}.json"),
            (
                "companyfacts.json",
                f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik10}.json",
            ),
        ):
            try:
                data = fetch_json(url)
                (dest / name).write_text(json.dumps(data))
                print(f"{ticker} {name}: ok")
            except Exception as exc:  # keep collecting the rest
                ok = False
                manifest["errors"].append(
                    {"ticker": ticker, "file": name, "error": type(exc).__name__}
                )
                print(f"{ticker} {name}: {type(exc).__name__}")
            time.sleep(DELAY)
        if ok:
            manifest["collected"].append({"ticker": ticker, "cik": cik10})

    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print(
        f"done: {len(manifest['collected'])} collected, "
        f"{len(manifest['missing'])} missing, {len(manifest['errors'])} errors"
    )
    return 0 if manifest["collected"] else 1


if __name__ == "__main__":
    sys.exit(main())
