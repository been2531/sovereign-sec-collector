# sovereign-sec-collector

A small, public data collector for SEC EDGAR filings.

It downloads public `submissions` and `companyfacts` JSON from
[data.sec.gov](https://data.sec.gov) for the 51 US tickers listed in
[`tickers.json`](tickers.json), and publishes the result as a GitHub Actions
artifact. Collection runs weekly and on manual dispatch, on standard
GitHub-hosted runners.

This repository is a collector only. It contains no scoring model, no
ranking, and no investment advice. Analysis happens elsewhere, in private.

## How it works

- [`collect_sec.py`](collect_sec.py) maps each ticker to its CIK via
  `company_tickers.json`, then fetches submissions and company facts,
  staying under the SEC fair-access limit of 10 requests/second.
- [`.github/workflows/collect-sec.yml`](.github/workflows/collect-sec.yml)
  runs the collector on `ubuntu-latest` (weekly cron + `workflow_dispatch`)
  and uploads `out/` as the `sec-data` artifact.
- The SEC requires a declared `User-Agent` with a contact address. Set the
  `SEC_UA` repository secret to override the default.

## Run locally

```bash
SEC_UA="your-name your-email@example.com" python3 collect_sec.py
```

Output lands in `out/<TICKER>/` with a summary in `out/manifest.json`.

## Event feed (news / contracts / 8-K)

[`collect_events.py`](collect_events.py) builds `out/events.json` from free,
keyless sources: Google News RSS and Yahoo Finance RSS per ticker, the
DoD Contracts RSS (war.gov), the PR Newswire RSS (ticker-matched), and SEC
8-K filings from the cached `submissions.json` files.

Events are tagged `contract`, `earnings_guidance`, `regulation`,
`dilution`, or `ma` by a deterministic keyword classifier that also drops
opinion/listicle noise. If `FREE_LLM_ROUTER_URL` points at an
OpenAI-compatible free-LLM router, it refines keep/drop and tags; router
failure keeps the keyword result (never silently drops). Optional
`catalysts.json` (`{ticker: {catalyst_keywords, kill_keywords}}`) enables
`catalyst_90d` / `kill_switch_breach` tags; without it those tags are
never emitted.

```bash
python3 collect_events.py
FREE_LLM_ROUTER_URL=http://127.0.0.1:PORT/v1 python3 collect_events.py
```

---

## 한국어 보조

SEC EDGAR 공개 데이터를 수집하는 작은 공개 수집기입니다.
[`tickers.json`](tickers.json)의 미국 51종에 대해 `submissions`와
`companyfacts` JSON을 내려받아 GitHub Actions 아티팩트로 올립니다.
주간 자동 실행과 수동 실행을 지원합니다.

이 저장소는 수집 전용입니다. 점수 모델, 랭킹, 투자 조언은 포함하지 않으며
분석은 비공개 환경에서 수행합니다.

Maintained by shiba__inu. MIT licensed.
