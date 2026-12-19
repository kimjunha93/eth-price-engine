#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Survivorship-bias substitute: rank current Bithumb KRW markets by latest-day KRW trade value,
then fetch daily history for the top N (plus the fixed Top-10) to build a trade-value universe."""
import csv
import json
import os
import sys
import time
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
CACHE = os.path.join(DATA, "cache")
UA = {"User-Agent": "v7-deep-audit/1.0"}
LAST = "2026-12-18"
FIXED10 = ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "AVAX", "LINK", "TRX", "BCH"]


def get_json(url, tries=3, timeout=12):
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):
                return []
            time.sleep(0.5 * (k + 1))
        except Exception:
            time.sleep(0.5 * (k + 1))
    return None


def one_day(coin):
    raw = get_json(f"https://api.bithumb.com/v1/candles/days?market=KRW-{coin}&count=1&to=2026-12-18T15:00:00")
    if not raw:
        return coin, 0.0, None
    c = raw[0]
    return coin, float(c.get("candle_acc_trade_price") or 0), c["candle_date_time_kst"][:10]


def rank_markets(workers=12):
    mk = json.load(open(os.path.join(DATA, "markets_bithumb.json"), encoding="utf-8"))
    coins = sorted(set(m["market"].split("-", 1)[1] for m in mk if m["market"].startswith("KRW-")))
    out = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for i, (c, val, day) in enumerate(ex.map(one_day, coins)):
            out.append((c, val, day))
    out.sort(key=lambda x: -x[1])
    json.dump(out, open(os.path.join(DATA, "bithumb_krw_rank_latest.json"), "w"))
    print("ranked", len(out), "top20:", [(c, round(v / 1e8)) for c, v, _ in out[:20]], flush=True)
    return out


def fetch_daily_multi(coin, tag="pool"):
    name = f"pool_daily_{coin}.json"
    p = os.path.join(CACHE, name)
    if os.path.exists(p):
        return json.load(open(p))
    by_day = {}
    to_utc = None
    pages = 0
    while pages < 80:
        url = f"https://api.bithumb.com/v1/candles/days?market=KRW-{coin}&count=200"
        if to_utc:
            url += "&to=" + to_utc
        raw = get_json(url)
        if not isinstance(raw, list) or not raw:
            break
        pages += 1
        for c in raw:
            day = c["candle_date_time_kst"][:10]
            if day > LAST:
                continue
            by_day[day] = [day, float(c["opening_price"]), float(c["high_price"]), float(c["low_price"]),
                           float(c["trade_price"]), float(c.get("candle_acc_trade_volume") or 0),
                           float(c.get("candle_acc_trade_price") or 0)]
        if len(raw) < 200:
            break
        to_utc = raw[-1]["candle_date_time_utc"]
        time.sleep(0.03)
    rows = [by_day[d] for d in sorted(by_day)]
    json.dump(rows, open(p, "w"))
    return rows


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    rank_path = os.path.join(DATA, "bithumb_krw_rank_latest.json")
    ranked = json.load(open(rank_path)) if os.path.exists(rank_path) else rank_markets()
    top = [c for c, v, _ in ranked[:n]]
    todo = []
    for c in top + FIXED10:
        if c not in todo:
            todo.append(c)
    print("fetching", len(todo), "coins", flush=True)
    t0 = time.time()
    for i, c in enumerate(todo):
        if time.time() - t0 > 250:
            print("budget stop at", i, c, flush=True)
            break
        rows = fetch_daily_multi(c)
        print(c, len(rows), rows[0][0] if rows else None, flush=True)
    # write combined csv
    out = os.path.join(DATA, "bithumb_pool_daily.csv")
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["coin", "date", "open", "high", "low", "close", "volume", "value_quote"])
        for c in todo:
            p = os.path.join(CACHE, f"pool_daily_{c}.json")
            if not os.path.exists(p):
                continue
            for r in json.load(open(p)):
                w.writerow([c] + r)
    print("wrote", out, flush=True)


if __name__ == "__main__":
    main()
