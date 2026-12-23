#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
collect.py — 무료 공개 거시·온체인·가격 데이터 수집 (API 키 불필요)

수집 대상
  1) DefiLlama stablecoincharts (전체 / USDT id=1 / USDC id=2)       -> data/raw/sc_*.json
  2) FRED DTWEXBGS (달러 광의지수, DXY 대용), DGS10 (미 10년물)      -> data/raw/fred_*.csv
  3) CoinMarketCap global-metrics historical (BTC 도미넌스, 시총)    -> data/raw/cmc_global_daily.json
  4) Binance data-api.binance.vision 일봉 BTCUSDT / ETHUSDT (USDT)  -> data/raw/binance_*_1d_raw.json
     * api.binance.com 은 이 환경(미국 IP)에서 HTTP 451 로 차단되어 public data mirror 사용.

사용법
  python3 collect.py            # 이미 받은 파일은 건너뜀
  python3 collect.py --refresh  # 전부 다시 받음
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "data", "raw")
UA = "Mozilla/5.0 (X11; Linux x86_64) macro-stable-backtest/1.0"


def curl(url, timeout=90, retries=4, ua=UA):
    last = b""
    for a in range(retries):
        cmd = ["curl", "-s", "-m", str(timeout)] + (["-A", ua] if ua else []) + [url]
        r = subprocess.run(cmd, capture_output=True)
        if r.returncode == 0 and r.stdout:
            return r.stdout
        last = r.stdout
        time.sleep(3.0 * (a + 1))
    raise RuntimeError(f"curl failed: {url} :: {last[:200]!r}")


def need(path, refresh):
    return refresh or not os.path.exists(path) or os.path.getsize(path) == 0


def get_json(name, url, refresh, fmt="json"):
    p = os.path.join(RAW, name)
    if need(p, refresh):
        raw = curl(url)
        json.loads(raw)  # validate
        with open(p, "wb") as f:
            f.write(raw)
        print("saved", name, len(raw))
    else:
        print("skip ", name)


def get_text(name, url, refresh, ua=UA):
    p = os.path.join(RAW, name)
    if need(p, refresh):
        raw = curl(url, ua=ua)
        with open(p, "wb") as f:
            f.write(raw)
        print("saved", name, len(raw))
    else:
        print("skip ", name)


def collect_defillama(refresh):
    # 전체 스테이블코인 일별 시총 (2017-11-29~)
    get_json("sc_all.json", "https://stablecoins.llama.fi/stablecoincharts/all", refresh)
    # USDT (id=1), USDC (id=2)
    get_json("sc_usdt.json", "https://stablecoins.llama.fi/stablecoincharts/all?stablecoin=1", refresh)
    get_json("sc_usdc.json", "https://stablecoins.llama.fi/stablecoincharts/all?stablecoin=2", refresh)
    # 메타(현재 시점 코인 목록; 참고용)
    get_json("stablecoins_meta.json", "https://stablecoins.llama.fi/stablecoins?includePrices=true", refresh)


def collect_fred(refresh):
    # FRED 는 커스텀 User-Agent 를 거부(연결 리셋) → 기본 curl UA 를 사용한다.
    get_text("fred_dxy.csv", "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTWEXBGS", refresh, ua=None)
    time.sleep(2.0)
    get_text("fred_us10y.csv", "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10", refresh, ua=None)


def collect_cmc(refresh):
    """CoinMarketCap 웹 내부 공개 API(키 불필요): 일별 글로벌 시총·BTC/ETH 도미넌스.
    연 단위로 분할 요청. 2018-08-01 ~ 오늘(UTC)."""
    p = os.path.join(RAW, "cmc_global_daily.json")
    if not need(p, refresh):
        print("skip  cmc_global_daily.json")
        return
    today = dt.datetime.now(dt.timezone.utc).date()
    allq = []
    y0 = 2018
    for y in range(y0, today.year + 1):
        s = dt.datetime(y, 1, 1, tzinfo=dt.timezone.utc)
        e = dt.datetime(y + 1, 1, 1, tzinfo=dt.timezone.utc) - dt.timedelta(seconds=1)
        if y == y0:
            s = dt.datetime(y, 8, 1, tzinfo=dt.timezone.utc)
        if y == today.year:
            e = dt.datetime(today.year, today.month, today.day, tzinfo=dt.timezone.utc) + dt.timedelta(days=1)
        url = ("https://api.coinmarketcap.com/data-api/v3/global-metrics/quotes/historical"
               f"?format=chart_crypto_all&interval=1d&convertId=2781&timeStart={int(s.timestamp())}&timeEnd={int(e.timestamp())}")
        raw = curl(url, retries=4)
        d = json.loads(raw)
        q = d["data"]["quotes"]
        print(f"  cmc {y}: {len(q)} rows {q[0]['timestamp'][:10]} ~ {q[-1]['timestamp'][:10]}")
        allq.extend(q)
        time.sleep(1.0)
    with open(p, "w") as f:
        json.dump(allq, f)
    print("saved cmc_global_daily.json", len(allq))


def collect_binance(refresh):
    """Binance public data mirror 일봉 (UTC 00:00 기준). 2018-08-01 ~ 마지막 완성봉."""
    start = int(dt.datetime(2018, 8, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)
    for sym in ("BTCUSDT", "ETHUSDT"):
        p = os.path.join(RAW, f"binance_{sym}_1d_raw.json")
        if not need(p, refresh):
            print(f"skip  binance_{sym}_1d_raw.json")
            continue
        out = []
        s = start
        while True:
            url = (f"https://data-api.binance.vision/api/v3/klines?symbol={sym}"
                   f"&interval=1d&startTime={s}&limit=1000")
            k = json.loads(curl(url))
            if not k:
                break
            out.extend(k)
            if len(k) < 1000:
                break
            s = k[-1][0] + 86400000
            time.sleep(0.3)
        # 마지막 봉이 미완성(현재 진행 중)이면 제거: close_time < now
        now_ms = time.time() * 1000
        out = [r for r in out if r[6] < now_ms]
        with open(p, "w") as f:
            json.dump(out, f)
        d0 = dt.datetime.fromtimestamp(out[0][0] / 1000, dt.timezone.utc).date()
        d1 = dt.datetime.fromtimestamp(out[-1][0] / 1000, dt.timezone.utc).date()
        print(f"saved binance_{sym}_1d_raw.json {len(out)} bars {d0} ~ {d1}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    collect_defillama(args.refresh)
    collect_fred(args.refresh)
    collect_cmc(args.refresh)
    collect_binance(args.refresh)
    print("done")


if __name__ == "__main__":
    main()
