"""Collect full-history 1h klines from Binance public market-data mirror.

api.binance.com is geo-restricted from this workspace ('Service unavailable from a
restricted location'); data-api.binance.vision is Binance's official public
market-data endpoint and serves the same /api/v3/klines payload.
"""
import csv, gzip, json, sys, time, urllib.request, urllib.error
from datetime import datetime, timezone
from pathlib import Path

OUT = Path(__file__).resolve().parent / "data"
OUT.mkdir(parents=True, exist_ok=True)

BASE = "https://data-api.binance.vision/api/v3/klines"
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT"]
END_MS = int(datetime(2026, 12, 24, 0, 0, tzinfo=timezone.utc).timestamp() * 1000) - 1  # through 2026-12-23 23:59:59 UTC
COLS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
        "quote_volume", "trades", "taker_buy_base", "taker_buy_quote"]


def fetch(symbol, start_ms):
    url = f"{BASE}?symbol={symbol}&interval=1h&limit=1000&startTime={start_ms}&endTime={END_MS}"
    for attempt in range(5):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                return json.loads(r.read().decode())
        except Exception as e:  # noqa
            print(f"  retry {attempt + 1} {symbol}: {e}", flush=True)
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"failed {symbol} start={start_ms}")


def collect(symbol):
    path = OUT / f"{symbol}_1h.csv.gz"
    rows, start = [], 0
    while True:
        batch = fetch(symbol, start)
        if not batch:
            break
        rows.extend(batch)
        last = batch[-1][0]
        start = last + 3600_000
        if len(batch) < 1000 or start > END_MS:
            break
        time.sleep(0.12)
    # dedupe + sort
    seen = {int(r[0]): r for r in rows}
    rows = [seen[k] for k in sorted(seen)]
    with gzip.open(path, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLS)
        for r in rows:
            w.writerow(r[:11])
    first = datetime.fromtimestamp(rows[0][0] / 1000, timezone.utc)
    last = datetime.fromtimestamp(rows[-1][0] / 1000, timezone.utc)
    print(f"{symbol}: {len(rows)} bars  {first:%Y-%m-%d %H:%M} -> {last:%Y-%m-%d %H:%M} UTC  -> {path}", flush=True)


if __name__ == "__main__":
    syms = sys.argv[1:] or SYMBOLS
    for s in syms:
        collect(s)
