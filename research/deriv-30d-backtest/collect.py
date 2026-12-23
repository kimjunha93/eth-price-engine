#!/usr/bin/env python3
"""
OKX 공개 API 수집 스크립트 — Top 10 USDT 무기한 선물, 최근 30일(1H 720개).
- 가격 1H 캔들 (after= 페이지네이션)
- OI 히스토리 (rubik open-interest-volume, 1회 720개)
- 개미(전체 계좌) L/S 비율 (rubik long-short-account-ratio, 1회 720개)
- 고래(상위 트레이더) 포지션 비율 (rubik ...top-trader, begin/end 100시간 창 페이지네이션)
- 펀딩비 히스토리 (public funding-rate-history, limit=100)

모든 응답을 data/raw/에 원본 그대로 저장한다. 재실행 시 --refresh 없으면 캐시 사용.
"""
import json
import sys
import time
from pathlib import Path

import requests

SYMBOLS = ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "AVAX", "LINK", "TRX", "BCH"]
BASE = "https://www.okx.com/api/v5"
HOUR_MS = 3600 * 1000
OUT = Path(__file__).resolve().parent / "data" / "raw"
OUT.mkdir(parents=True, exist_ok=True)

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Mozilla/5.0 (research; deriv-30d-backtest)"})

RUBIK_MIN_GAP = 0.42  # rubik: 5 req / 2 s per IP -> 여유 있게
_last_rubik = [0.0]


def get_json(url, params, rubik=False, tries=6):
    if rubik:
        wait = RUBIK_MIN_GAP - (time.time() - _last_rubik[0])
        if wait > 0:
            time.sleep(wait)
    for attempt in range(tries):
        if rubik:
            wait = RUBIK_MIN_GAP - (time.time() - _last_rubik[0])
            if wait > 0:
                time.sleep(wait)
        try:
            r = SESSION.get(url, params=params, timeout=30)
            if rubik:
                _last_rubik[0] = time.time()
            if r.status_code == 429:
                time.sleep(1.2 * (attempt + 1))
                continue
            r.raise_for_status()
            j = r.json()
            if j.get("code") == "0":
                return j["data"]
            # rate limit / transient error codes
            if j.get("code") in ("50011", "50013", "50026"):
                time.sleep(1.0 * (attempt + 1))
                continue
            raise RuntimeError(f"OKX error {j.get('code')} {j.get('msg')} for {url} {params}")
        except (requests.RequestException, ValueError) as e:
            print(f"  retry {attempt+1}: {e}", file=sys.stderr)
            time.sleep(1.0 * (attempt + 1))
    raise RuntimeError(f"failed after {tries} tries: {url} {params}")


def save(sym, kind, data):
    p = OUT / f"{sym}_{kind}.json"
    p.write_text(json.dumps(data, ensure_ascii=False))
    print(f"  {p.name}: {len(data)} rows")


def collect_candles(sym, hours=760):
    rows, after = [], None
    while len(rows) < hours:
        params = {"instId": f"{sym}-USDT-SWAP", "bar": "1H", "limit": "300"}
        if after:
            params["after"] = str(after)
        d = get_json(f"{BASE}/market/candles", params)
        if not d:
            break
        rows.extend(d)
        after = d[-1][0]
        if len(d) < 300:
            break
    # dedupe by ts, sort ascending
    seen = {r[0]: r for r in rows}
    out = sorted(seen.values(), key=lambda r: int(r[0]))
    save(sym, "candles", out)
    return out


def collect_rubik_720(sym, kind, path, ccy_param=True):
    params = {"ccy": sym, "period": "1H"} if ccy_param else {"instId": f"{sym}-USDT-SWAP", "period": "1H"}
    d = get_json(f"{BASE}/rubik/stat/contracts/{path}", params, rubik=True)
    out = sorted({r[0]: r for r in d}.values(), key=lambda r: int(r[0]))
    save(sym, kind, out)
    return out


def collect_top_trader(sym, start_ms, end_ms=None):
    """begin/end 창(최대 100시간)으로 100개씩 뒤로 밀며 수집."""
    path = "long-short-position-ratio-contract-top-trader"
    rows = {}
    end = end_ms
    guard = 0
    while guard < 30:
        guard += 1
        params = {"instId": f"{sym}-USDT-SWAP", "period": "1H"}
        if end is not None:
            params["end"] = str(end)
        params["limit"] = "100"
        d = get_json(f"{BASE}/rubik/stat/contracts/{path}", params, rubik=True)
        if not d:
            break
        for r in d:
            rows[r[0]] = r
        oldest = min(int(r[0]) for r in d)
        if oldest <= start_ms or len(d) < 2:
            break
        end = oldest
    out = sorted(rows.values(), key=lambda r: int(r[0]))
    save(sym, "top_trader", out)
    return out


def collect_funding(sym, start_ms, pages=3):
    rows = {}
    after = None
    for _ in range(pages):
        params = {"instId": f"{sym}-USDT-SWAP", "limit": "100"}
        if after:
            params["after"] = after
        d = get_json(f"{BASE}/public/funding-rate-history", params)
        if not d:
            break
        for r in d:
            rows[r["fundingTime"]] = r
        oldest = min(int(r["fundingTime"]) for r in d)
        if oldest - 10 * 3600 * 1000 <= start_ms:
            break
        after = str(oldest)
    out = sorted(rows.values(), key=lambda r: int(r["fundingTime"]))
    save(sym, "funding", out)
    return out


def main():
    refresh = "--refresh" in sys.argv
    now_ms = int(time.time() * 1000)
    # 30일 창 시작(넉넉히 760시간 전)
    start_ms = now_ms - 760 * HOUR_MS
    for sym in SYMBOLS:
        print(f"== {sym}")
        p = OUT / f"{sym}_candles.json"
        if refresh or not p.exists():
            collect_candles(sym)
        else:
            print(f"  cached {p.name}")
        for kind, path, ccy in [("oi", "open-interest-volume", True),
                                ("ls_acct", "long-short-account-ratio", True)]:
            p = OUT / f"{sym}_{kind}.json"
            if refresh or not p.exists():
                collect_rubik_720(sym, kind, path, ccy)
            else:
                print(f"  cached {p.name}")
        p = OUT / f"{sym}_top_trader.json"
        if refresh or not p.exists():
            collect_top_trader(sym, start_ms - 24 * HOUR_MS)
        else:
            print(f"  cached {p.name}")
        p = OUT / f"{sym}_funding.json"
        if refresh or not p.exists():
            collect_funding(sym, start_ms)
        else:
            print(f"  cached {p.name}")
    print("done")


if __name__ == "__main__":
    main()
