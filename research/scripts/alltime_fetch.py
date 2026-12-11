"""Fetch real-exchange / reference daily history for the V7 all-time backtest.

Sources (all public, no key):
  * Binance spot BTCUSDT / ETHUSDT 1d via data-api.binance.vision  (2017-08-17 .. today)
  * Bitstamp BTC/USD 1d via www.bitstamp.net/api/v2/ohlc           (2011-08-31 .. today)
  * CoinMarketCap reference index 1d via api.coinmarketcap.com/data-api/v3.1
        ETH 2015-08-07 .. 2017-08-16   (launch period, no single venue series that long)
        BTC 2010-07-17 .. 2017-08-16   (cross-check of the early Bitstamp segment)
  * Bitfinex ETH/USD 1d via api-pub.bitfinex.com/v2/candles       (2016-03-09 .. 2017-08-16, cross-check)

Writes one JSON per series under data/alltime/ with rows
    {"day": "YYYY-MM-DD", "o":..,"h":..,"l":..,"c":..,"v":..}
and a fetch log with the request URLs.
"""
import json
import os
import pathlib
import time
import urllib.request
from datetime import datetime, timedelta, timezone

OUT = pathlib.Path(__file__).with_name("data") / "alltime"
OUT.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (alltime-backtest)"}
LOG = []


def get(url, tries=4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=45) as r:
                body = r.read()
            LOG.append(dict(url=url, status=200, bytes=len(body)))
            return json.loads(body)
        except Exception as e:                      # noqa: BLE001
            LOG.append(dict(url=url, status="err", err=str(e)[:200]))
            if i == tries - 1:
                raise
            time.sleep(2 + 2 * i)


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).date().isoformat()


# ------------------------------------------------------------------ Binance
def binance(sym):
    rows, start = [], int(datetime(2017, 8, 1, tzinfo=timezone.utc).timestamp() * 1000)
    end = int(datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
    while start < end:
        url = ("https://data-api.binance.vision/api/v3/klines?symbol=%s&interval=1d"
               "&startTime=%d&limit=1000" % (sym, start))
        batch = get(url)
        if not batch:
            break
        for k in batch:
            rows.append(dict(day=iso(k[0] // 1000), o=float(k[1]), h=float(k[2]),
                             l=float(k[3]), c=float(k[4]), v=float(k[5])))
        start = batch[-1][0] + 86400_000
        time.sleep(0.6)
    # drop any still-open candle (close time in the future)
    now = datetime.now(timezone.utc)
    rows = [r for r in rows if datetime.fromisoformat(r["day"]).date() < now.date()]
    return rows


# ---------------------------------------------------------------- Bitstamp
def bitstamp(pair):
    rows, end = [], None
    while True:
        url = "https://www.bitstamp.net/api/v2/ohlc/%s/?step=86400&limit=1000" % pair
        if end:
            url += "&end=%d" % end
        d = get(url)["data"]["ohlc"]
        if not d:
            break
        for k in d:
            rows.append(dict(day=iso(int(k["timestamp"])), o=float(k["open"]), h=float(k["high"]),
                             l=float(k["low"]), c=float(k["close"]), v=float(k["volume"])))
        if len(d) < 1000:
            break
        end = int(d[0]["timestamp"]) - 86400
        time.sleep(0.8)
    rows = [r for r in rows if r["day"] < datetime.now(timezone.utc).date().isoformat()]
    rows.sort(key=lambda r: r["day"])
    return rows


# --------------------------------------------------------------------- CMC
def cmc(cid, start, end):
    """CoinMarketCap reference daily OHLC (USD). The endpoint returns at most 400 days per
    call, so walk the range in 380-day windows toward the end date."""
    rows, seen = [], set()
    t1 = int(datetime.fromisoformat(end + "T23:59:59+00:00").timestamp())
    t_stop = int(datetime.fromisoformat(start + "T00:00:00+00:00").timestamp())
    while t1 > t_stop:
        t0 = max(t_stop, t1 - 380 * 86400)
        url = ("https://api.coinmarketcap.com/data-api/v3.1/cryptocurrency/historical"
               "?id=%d&convertId=2781&timeStart=%d&timeEnd=%d&interval=1d" % (cid, t0, t1))
        for q in get(url)["data"]["quotes"]:
            if q["timeOpen"][:10] in seen:
                continue
            seen.add(q["timeOpen"][:10])
            qq = q["quote"]
            rows.append(dict(day=q["timeOpen"][:10], o=float(qq["open"]), h=float(qq["high"]),
                             l=float(qq["low"]), c=float(qq["close"]), v=float(qq["volume"])))
        t1 = t0 - 86400
        time.sleep(0.8)
    rows.sort(key=lambda r: r["day"])
    return rows


# ----------------------------------------------------------------- Bitfinex
def bitfinex(sym, start, end):
    s = int(datetime.fromisoformat(start + "T00:00:00+00:00").timestamp() * 1000)
    e = int(datetime.fromisoformat(end + "T00:00:00+00:00").timestamp() * 1000)
    rows = []
    cur = s
    while cur < e:
        url = ("https://api-pub.bitfinex.com/v2/candles/trade:1D:t%s/hist?limit=10000"
               "&start=%d&end=%d&sort=1" % (sym, cur, e))
        batch = get(url)
        if not batch:
            break
        for k in batch:
            rows.append(dict(day=iso(k[0] // 1000), o=float(k[1]), h=float(k[3]),
                             l=float(k[4]), c=float(k[2]), v=float(k[5])))
        cur = batch[-1][0] + 86400_000
        time.sleep(0.6)
    # de-dup (Bitfinex repeats the boundary candle)
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: r["day"]):
        if r["day"] in seen:
            continue
        seen.add(r["day"])
        out.append(r)
    return out


def save(name, rows):
    p = OUT / (name + ".json")
    p.write_text(json.dumps(rows))
    print("%-22s %5d rows  %s .. %s" % (name, len(rows), rows[0]["day"] if rows else "-",
                                        rows[-1]["day"] if rows else "-"), flush=True)


def main():
    save("Binance_BTCUSDT_1d", binance("BTCUSDT"))
    save("Binance_ETHUSDT_1d", binance("ETHUSDT"))
    save("Bitstamp_BTCUSD_1d", bitstamp("btcusd"))
    save("CMC_ETHUSD_1d", cmc(1027, "2015-08-07", "2017-08-16"))
    save("CMC_BTCUSD_1d", cmc(1, "2010-07-17", "2017-08-16"))
    save("Bitfinex_ETHUSD_1d", bitfinex("ETHUSD", "2016-03-01", "2017-08-17"))
    (OUT / "fetch_log.json").write_text(json.dumps(LOG, indent=1))
    print("requests:", len(LOG))


if __name__ == "__main__":
    main()
