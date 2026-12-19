#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
V7 deep audit — data collection (resumable; per-coin caches under data/cache).

Sources (public, no auth):
  * Bithumb  : https://api.bithumb.com/v1/candles/days | /minutes/60 | /market/all   (KRW)
  * Upbit    : https://api.upbit.com/v1/candles/days | /market/all                   (KRW)
  * Binance  : https://data-api.binance.vision/api/v3/klines                         (USDT)
               (api.binance.com returns HTTP 451 from this host; binance.vision is Binance's
                own public market-data mirror serving the same klines.)

Only COMPLETED candles are kept. Run time 2026-12-19 09:xx KST:
  * Bithumb daily candle labelled 2026-12-18 ended 2026-12-19 00:00 KST  -> complete
  * Upbit   daily candle labelled 2026-12-18 ended 2026-12-19 09:00 KST  -> complete
  * Binance daily candle labelled 2026-12-18 (UTC) ended 2026-12-19 09:00 KST -> complete
Nothing is interpolated.

Usage:  python3 fetch_data.py markets|bithumb_daily|upbit_daily|binance_daily|finalize|hourly [COIN ...] [--budget 240]
"""
import csv
import json
import os
import sys
import time
import urllib.request
import urllib.error

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
CACHE = os.path.join(DATA, "cache")
COINS = ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "AVAX", "LINK", "TRX", "BCH"]
LAST_COMPLETE_DAY = "2026-12-18"
UA = {"User-Agent": "v7-deep-audit/1.0 (research; public market data)"}
_t0 = time.time()


def budget_left(limit):
    return (time.time() - _t0) < limit


def get_json(url, tries=3, timeout=12):
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):
                return []
            if k == tries - 1:
                raise
            time.sleep(0.5 * (k + 1))
        except Exception:
            if k == tries - 1:
                raise
            time.sleep(0.5 * (k + 1))


def cache_path(name):
    return os.path.join(CACHE, name)


def load_cache(name):
    p = cache_path(name)
    if os.path.exists(p):
        return json.load(open(p, encoding="utf-8"))
    return None


def save_cache(name, obj):
    os.makedirs(CACHE, exist_ok=True)
    json.dump(obj, open(cache_path(name), "w", encoding="utf-8"))


def fetch_markets():
    b = get_json("https://api.bithumb.com/v1/market/all?isDetails=true")
    u = get_json("https://api.upbit.com/v1/market/all?isDetails=true")
    json.dump(b, open(os.path.join(DATA, "markets_bithumb.json"), "w", encoding="utf-8"), ensure_ascii=False)
    json.dump(u, open(os.path.join(DATA, "markets_upbit.json"), "w", encoding="utf-8"), ensure_ascii=False)
    bk = [x for x in b if x["market"].startswith("KRW-")]
    uk = [x for x in u if x["market"].startswith("KRW-")]
    print(f"markets: bithumb KRW={len(bk)} (all={len(b)}), upbit KRW={len(uk)} (all={len(u)})", flush=True)


def fetch_bithumb_daily(coin):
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
            if day > LAST_COMPLETE_DAY:
                continue
            by_day[day] = [day, float(c["opening_price"]), float(c["high_price"]), float(c["low_price"]),
                           float(c["trade_price"]), float(c.get("candle_acc_trade_volume") or 0),
                           float(c.get("candle_acc_trade_price") or 0)]
        if len(raw) < 200:
            break
        to_utc = raw[-1]["candle_date_time_utc"]
        time.sleep(0.03)
    return [by_day[d] for d in sorted(by_day)]


def fetch_upbit_daily(coin):
    by_day = {}
    to_utc = None
    pages = 0
    while pages < 80:
        url = f"https://api.upbit.com/v1/candles/days?market=KRW-{coin}&count=200"
        if to_utc:
            url += "&to=" + to_utc
        raw = get_json(url)
        if not isinstance(raw, list) or not raw:
            break
        pages += 1
        for c in raw:
            day = c["candle_date_time_kst"][:10]
            if day > LAST_COMPLETE_DAY:
                continue
            by_day[day] = [day, float(c["opening_price"]), float(c["high_price"]), float(c["low_price"]),
                           float(c["trade_price"]), float(c.get("candle_acc_trade_volume") or 0),
                           float(c.get("candle_acc_trade_price") or 0)]
        if len(raw) < 200:
            break
        to_utc = raw[-1]["candle_date_time_utc"]
        time.sleep(0.11)
    return [by_day[d] for d in sorted(by_day)]


BINANCE_SYM = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "XRP": "XRPUSDT", "SOL": "SOLUSDT", "DOGE": "DOGEUSDT",
               "ADA": "ADAUSDT", "AVAX": "AVAXUSDT", "LINK": "LINKUSDT", "TRX": "TRXUSDT", "BCH": "BCHUSDT"}


def fetch_binance_daily(coin):
    sym = BINANCE_SYM[coin]
    rows = {}
    end_ms = None
    pages = 0
    while pages < 20:
        url = f"https://data-api.binance.vision/api/v3/klines?symbol={sym}&interval=1d&limit=1000"
        if end_ms:
            url += f"&endTime={end_ms}"
        raw = get_json(url)
        if not isinstance(raw, list) or not raw:
            break
        pages += 1
        for k in raw:
            ot = int(k[0]) // 1000
            day = time.strftime("%Y-%m-%d", time.gmtime(ot))
            if day > LAST_COMPLETE_DAY:
                continue
            rows[day] = [day, float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5]), float(k[7])]
        if len(raw) < 1000:
            break
        end_ms = int(raw[0][0]) - 1
        time.sleep(0.15)
    return [rows[d] for d in sorted(rows)]


def write_daily(path, per_coin):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["coin", "date", "open", "high", "low", "close", "volume", "value_quote"])
        for coin in COINS:
            for r in per_coin[coin]:
                w.writerow([coin] + r)
    print("wrote", path, flush=True)


# ------------------------------------------------------------------ hourly (Bithumb)
def fetch_bithumb_hourly(coin, budget=250):
    """Resumable: partial pages kept in data/cache/1h_<COIN>.json (list of rows + next_to)."""
    name = f"1h_{coin}.json"
    st = load_cache(name)
    if st is None:
        st = {"rows": {}, "to_utc": None, "done": False}
    if st.get("done"):
        print(f"1h {coin}: already done rows={len(st['rows'])}", flush=True)
        return True
    pages = 0
    while budget_left(budget):
        url = f"https://api.bithumb.com/v1/candles/minutes/60?market=KRW-{coin}&count=200"
        if st["to_utc"]:
            url += "&to=" + st["to_utc"]
        raw = get_json(url)
        if not isinstance(raw, list) or not raw:
            st["done"] = True
            break
        pages += 1
        for c in raw:
            ts = c["candle_date_time_kst"]
            if ts[:10] > LAST_COMPLETE_DAY:
                continue
            st["rows"][ts] = [ts, float(c["opening_price"]), float(c["high_price"]), float(c["low_price"]),
                              float(c["trade_price"]), float(c.get("candle_acc_trade_volume") or 0),
                              float(c.get("candle_acc_trade_price") or 0)]
        if len(raw) < 200:
            st["done"] = True
            break
        st["to_utc"] = raw[-1]["candle_date_time_utc"]
        if pages % 50 == 0:
            save_cache(name, st)
            print(f"1h {coin}: {len(st['rows'])} rows, to={st['to_utc']}", flush=True)
        time.sleep(0.03)
    save_cache(name, st)
    print(f"1h {coin}: saved rows={len(st['rows'])} done={st['done']} to={st['to_utc']}", flush=True)
    return st["done"]


def finalize_hourly():
    os.makedirs(os.path.join(DATA, "bithumb_1h"), exist_ok=True)
    for coin in COINS:
        st = load_cache(f"1h_{coin}.json")
        if not st:
            print("missing", coin)
            continue
        rows = [st["rows"][k] for k in sorted(st["rows"])]
        with open(os.path.join(DATA, "bithumb_1h", f"{coin}.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["ts_kst", "open", "high", "low", "close", "volume", "value_krw"])
            for r in rows:
                w.writerow(r)
        print(f"1h {coin}: wrote {len(rows)} rows {rows[0][0] if rows else '-'} ~ {rows[-1][0] if rows else '-'} "
              f"done={st.get('done', st.get('complete'))}", flush=True)


def main():
    args = sys.argv[1:]
    budget = 240
    if "--budget" in args:
        i = args.index("--budget")
        budget = float(args[i + 1])
        args = args[:i] + args[i + 2:]
    what = args[0] if args else "all"
    os.makedirs(DATA, exist_ok=True)
    os.makedirs(CACHE, exist_ok=True)
    if what == "markets":
        fetch_markets()
    elif what in ("bithumb_daily", "upbit_daily", "binance_daily"):
        fn = {"bithumb_daily": ("bithumb", fetch_bithumb_daily), "upbit_daily": ("upbit", fetch_upbit_daily),
              "binance_daily": ("binance", fetch_binance_daily)}[what]
        tag, f = fn
        per = {}
        for c in COINS:
            cached = load_cache(f"{tag}_daily_{c}.json")
            if cached is None:
                if not budget_left(budget):
                    print("budget out at", c, flush=True)
                    return
                cached = f(c)
                save_cache(f"{tag}_daily_{c}.json", cached)
            per[c] = cached
            print(tag, c, len(cached), cached[0][0] if cached else None, cached[-1][0] if cached else None, flush=True)
        write_daily(os.path.join(DATA, f"{tag}_daily.csv"), per)
    elif what == "hourly":
        coins = [a for a in args[1:] if a in COINS] or COINS
        for c in coins:
            done = fetch_bithumb_hourly(c, budget=budget)
            if not budget_left(budget) - 0:
                # keep going until near budget
                pass
            if not budget_left(budget - 6):
                print("budget nearly out", flush=True)
                break
    elif what == "finalize":
        finalize_hourly()


if __name__ == "__main__":
    main()
