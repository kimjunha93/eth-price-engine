#!/usr/bin/env python3
"""
최근 90일(2026-09-25~2026-12-24 UTC) 1시간봉으로 김프 급등 신호를 추가 검증하기 위한 수집.
- 업비트 60분봉 (200개/회, `to` 커서) — 2026 거래대금 상위 30종목
- 바이낸스 USDT 1h klines (data-api.binance.vision, 1000개/회)
→ data/hourly/{SYM}.csv (hour_utc, up_close, up_turnover, bn_close, bn_high, bn_quote_vol)
"""
import csv
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "hourly"
UA = {"User-Agent": "Mozilla/5.0"}


def get(url):
    for i in range(3):
        try:
            r = urllib.request.Request(url, headers=UA)
            return json.loads(urllib.request.urlopen(r, timeout=40).read())
        except Exception as e:
            time.sleep(1.5)
    raise RuntimeError(url)


def symbols():
    import pandas as pd
    k = pd.read_csv(ROOT / "data" / "panel_kimchi.csv", parse_dates=["date"])
    return (k[k.date >= "2026-01-01"].groupby("symbol")["quote_vol"].median()
            .sort_values(ascending=False).head(30).index.tolist())


def fetch_upbit(sym, start_utc="2026-09-25T00:00:00"):
    rows = {}
    to = None
    while True:
        u = f"https://api.upbit.com/v1/candles/minutes/60?market=KRW-{sym}&count=200"
        if to:
            u += "&to=" + urllib.parse.quote(to)
        data = get(u)
        if not data:
            break
        for c in data:
            t = c["candle_date_time_utc"]
            rows[t] = c["trade_price"], c["candle_acc_trade_price"]
        earliest = min(c["candle_date_time_utc"] for c in data)
        if len(data) < 200 or earliest <= start_utc:
            break
        to = earliest
        time.sleep(0.14)
    return rows


def fetch_binance(sym, start_ms):
    rows = {}
    start = start_ms
    while True:
        u = (f"https://data-api.binance.vision/api/v3/klines?symbol={sym}USDT&interval=1h"
             f"&limit=1000&startTime={start}")
        data = get(u)
        if not data:
            break
        for kd in data:
            t = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(kd[0] / 1000))
            rows[t] = (float(kd[4]), float(kd[2]), float(kd[7]))
        if len(data) < 1000:
            break
        start = data[-1][0] + 3600000
        time.sleep(0.1)
    return rows


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    syms = symbols()
    start_ms = int(time.mktime(time.strptime("2026-09-25", "%Y-%m-%d"))) * 1000
    import calendar
    start_ms = calendar.timegm((2026, 9, 25, 0, 0, 0)) * 1000
    for i, sym in enumerate(syms):
        p = OUT / f"{sym}.csv"
        if p.exists() and p.stat().st_size > 1000:
            continue
        try:
            up = fetch_upbit(sym)
            bn = fetch_binance(sym, start_ms)
        except Exception as e:
            print("err", sym, e); continue
        keys = sorted(set(up) & set(bn))
        with open(p, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["hour_utc", "up_close", "up_turnover", "bn_close", "bn_high", "bn_quote_vol"])
            for t in keys:
                w.writerow([t, up[t][0], up[t][1], bn[t][0], bn[t][1], bn[t][2]])
        print(f"{i+1}/{len(syms)} {sym} hours={len(keys)}", flush=True)


if __name__ == "__main__":
    main()
