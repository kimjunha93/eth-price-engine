#!/usr/bin/env python3
"""
무료 공개 API 로 일봉 가격·거래대금·FX·공포탐욕지수·BTC 도미넌스 수집.

- 업비트 KRW 일봉 (전 역사, `to` 커서 페이지네이션, 200개/회)
- 바이낸스 USDT 현물 일봉 (data-api.binance.vision, 1000개/회; 본 API 는 451 차단)
- USD/KRW: Yahoo KRW=X 일봉 + 업비트 KRW-USDT 일봉(교차검증)
- 공포탐욕지수: alternative.me 전체 히스토리
- BTC 도미넌스: CoinMarketCap 공개 historical 엔드포인트

실행:
  python3 collect_prices.py universe
  python3 collect_prices.py upbit 0 3     # 3분할 중 0번째
  python3 collect_prices.py binance 0 3
  python3 collect_prices.py macro
(이미 받은 파일은 건너뛴다 → 재실행 안전)
"""
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "data" / "raw"
UA = {"User-Agent": "Mozilla/5.0 (research; alt-external-signals)"}
STABLES = {"USDT", "USDC", "USDE", "USDS", "USD1", "RLUSD", "DAI", "TUSD", "FDUSD", "XAUT"}
FUT_PREFIX = "data/futures/um/monthly/fundingRate/"


def fetch(url, tries=4, timeout=40):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa
            last = e
            time.sleep(1.5 * (i + 1))
    raise last


def fetch_json(url):
    return json.loads(fetch(url))


# ---------------------------------------------------------------- universe
def s3_prefixes(prefix):
    out, marker = [], ""
    while True:
        q = urllib.parse.urlencode({"delimiter": "/", "prefix": prefix, "max-keys": 1000,
                                    **({"marker": marker} if marker else {})})
        xml = fetch("https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?" + q).decode()
        import re
        got = re.findall(r"<Prefix>([^<]+)</Prefix>", xml)
        out += [g for g in got if g != prefix]
        m = re.search(r"<NextMarker>([^<]+)</NextMarker>", xml)
        if "<IsTruncated>true</IsTruncated>" not in xml or not m:
            break
        marker = m.group(1)
    return out


def build_universe():
    RAW.mkdir(parents=True, exist_ok=True)
    up = fetch_json("https://api.upbit.com/v1/market/all")
    kr = {m["market"].split("-")[1] for m in up if m["market"].startswith("KRW-")}
    bi = fetch_json("https://data-api.binance.vision/api/v3/exchangeInfo")
    usdt = {s["baseAsset"] for s in bi["symbols"] if s["quoteAsset"] == "USDT" and s["status"] == "TRADING"}
    fut = []
    for p in s3_prefixes(FUT_PREFIX):
        s = p.rstrip("/").split("/")[-1]
        if s.endswith("USDT"):
            fut.append(s)
    futmap = {}
    for s in fut:
        base = s[:-4]
        b = base[4:] if base.startswith("1000") and base[4:] not in ("",) else base
        futmap.setdefault(b, s)
        futmap.setdefault(base, s)
    common = sorted((kr & usdt) - STABLES)
    rows = []
    for c in common:
        rows.append({"symbol": c, "futures_symbol": futmap.get(c, ""), "binance_spot": c + "USDT"})
    # 선물 전용(현물 공통 아님)도 funding/OI 분석용으로 기록
    extra = sorted({s for s in fut if s.endswith("USDT")} )
    with open(RAW / "universe_common.csv", "w") as f:
        f.write("symbol,futures_symbol,binance_spot\n")
        for r in rows:
            f.write(f"{r['symbol']},{r['futures_symbol']},{r['binance_spot']}\n")
    with open(RAW / "futures_symbols.txt", "w") as f:
        f.write("\n".join(extra))
    print("upbit KRW", len(kr), "binance USDT", len(usdt), "common", len(common),
          "futures symbols", len(extra), "common with futures", sum(1 for r in rows if r["futures_symbol"]))
    print("common:", ",".join(common))


# ---------------------------------------------------------------- upbit
def collect_upbit(slice_i, slice_n):
    import csv
    outdir = RAW / "upbit_daily"
    outdir.mkdir(parents=True, exist_ok=True)
    syms = [l.strip() for l in open(RAW / "universe_common.csv").read().splitlines()[1:] if l.strip()]
    syms = [s.split(",")[0] for s in syms]
    syms = syms[slice_i::slice_n]
    for k, sym in enumerate(syms):
        path = outdir / f"{sym}.csv"
        if path.exists() and path.stat().st_size > 100:
            continue
        market = f"KRW-{sym}"
        to = None
        rows = {}
        while True:
            u = f"https://api.upbit.com/v1/candles/days?market={market}&count=200"
            if to:
                u += "&to=" + urllib.parse.quote(to)
            try:
                data = fetch_json(u)
            except Exception as e:
                print("ERR", sym, e)
                break
            if not data:
                break
            for c in data:
                d = c["candle_date_time_utc"][:10]
                rows[d] = [d, c["opening_price"], c["high_price"], c["low_price"], c["trade_price"],
                           c["candle_acc_trade_volume"], c["candle_acc_trade_price"]]
            earliest = min(c["candle_date_time_utc"] for c in data)
            if len(data) < 200 or earliest <= "2017-10-01T00:00:00":
                break
            to = earliest
            time.sleep(0.13)  # ~7req/s
        if rows:
            with open(path, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["date", "open", "high", "low", "close", "krw_vol", "krw_turnover"])
                for d in sorted(rows):
                    w.writerow(rows[d])
        print(f"[{slice_i}] {k+1}/{len(syms)} {sym} days={len(rows)} last={max(rows) if rows else None}", flush=True)


# ---------------------------------------------------------------- binance spot
def collect_binance(slice_i, slice_n):
    import csv
    outdir = RAW / "binance_daily"
    outdir.mkdir(parents=True, exist_ok=True)
    syms = [l.split(",")[2] for l in open(RAW / "universe_common.csv").read().splitlines()[1:] if l.strip()]
    syms = syms[slice_i::slice_n]
    for k, bsym in enumerate(syms):
        sym = bsym[:-4]
        path = outdir / f"{sym}.csv"
        if path.exists() and path.stat().st_size > 100:
            continue
        rows = []
        start = 0
        while True:
            u = (f"https://data-api.binance.vision/api/v3/klines?symbol={bsym}&interval=1d"
                 f"&limit=1000&startTime={start}")
            try:
                data = fetch_json(u)
            except Exception as e:
                print("ERR", sym, e)
                break
            if not isinstance(data, list) or not data:
                break
            for kd in data:
                # openTime(ms) -> UTC date
                d = time.strftime("%Y-%m-%d", time.gmtime(kd[0] / 1000))
                rows.append([d, kd[1], kd[2], kd[3], kd[4], kd[5], kd[7], kd[8]])
            if len(data) < 1000:
                break
            start = data[-1][0] + 86400000
            time.sleep(0.12)
        # 중복 제거(경계)
        dd = {r[0]: r for r in rows}
        if dd:
            with open(path, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["date", "open", "high", "low", "close", "base_vol", "quote_vol", "trades"])
                for d in sorted(dd):
                    w.writerow(dd[d])
        print(f"[{slice_i}] {k+1}/{len(syms)} {sym} days={len(dd)}", flush=True)


# ---------------------------------------------------------------- macro
def collect_macro():
    import csv, datetime as dt
    # FX
    p = RAW / "fx_yahoo_krwusd.csv"
    if not p.exists():
        u = "https://query1.finance.yahoo.com/v8/finance/chart/KRW=X?period1=1483228800&period2=1800000000&interval=1d"
        d = fetch_json(u)
        r = d["chart"]["result"][0]
        ts = r["timestamp"]
        cl = r["indicators"]["quote"][0]["close"]
        with open(p, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["date", "close"])
            for t, c in zip(ts, cl):
                if c is None:
                    continue
                w.writerow([dt.datetime.fromtimestamp(t, dt.UTC).strftime("%Y-%m-%d"), c])
        print("fx rows", len(ts))
    # Upbit KRW-USDT daily
    p = RAW / "upbit_krw_usdt.csv"
    if not p.exists():
        to, rows = None, {}
        while True:
            u = "https://api.upbit.com/v1/candles/days?market=KRW-USDT&count=200"
            if to:
                u += "&to=" + urllib.parse.quote(to)
            data = fetch_json(u)
            if not data:
                break
            for c in data:
                rows[c["candle_date_time_utc"][:10]] = c["trade_price"]
            earliest = min(c["candle_date_time_utc"] for c in data)
            if len(data) < 200:
                break
            to = earliest
            time.sleep(0.15)
        with open(p, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["date", "close"])
            for d in sorted(rows):
                w.writerow([d, rows[d]])
        print("upbit krw-usdt rows", len(rows))
    # FNG
    p = RAW / "fng.csv"
    if not p.exists():
        d = fetch_json("https://api.alternative.me/fng/?limit=0")
        with open(p, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["date", "value", "classification"])
            for x in reversed(d["data"]):
                day = dt.datetime.fromtimestamp(int(x["timestamp"]), dt.UTC).strftime("%Y-%m-%d")
                w.writerow([day, x["value"], x["value_classification"]])
        print("fng rows", len(d["data"]))
    # CMC dominance
    p = RAW / "cmc_dominance.csv"
    if not p.exists():
        rows = []
        for y0, y1 in [("2018-01-01", "2020-12-31"), ("2021-01-01", "2023-12-31"), ("2024-01-01", "2026-12-31")]:
            u = ("https://api.coinmarketcap.com/data-api/v3/global-metrics/quotes/historical"
                 f"?format=chart_crypto_details&interval=1d&timeStart={y0}&timeEnd={y1}")
            d = fetch_json(u)
            for q in d["data"]["quotes"]:
                rows.append((q["timestamp"][:10], q["btcDominance"], q["ethDominance"]))
            time.sleep(0.5)
        rows = sorted(set(rows))
        with open(p, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["date", "btc_dominance", "eth_dominance"])
            w.writerows(rows)
        print("cmc rows", len(rows), rows[0][0], rows[-1][0])


if __name__ == "__main__":
    task = sys.argv[1] if len(sys.argv) > 1 else "universe"
    if task == "universe":
        build_universe()
    elif task == "upbit":
        collect_upbit(int(sys.argv[2]), int(sys.argv[3]))
    elif task == "binance":
        collect_binance(int(sys.argv[2]), int(sys.argv[3]))
    elif task == "macro":
        collect_macro()
    else:
        print("unknown task", task)
