"""Experimental V6 ETH flow collector. No production integration.
Run with Python 3 standard library. UTC timestamps, raw snapshots, no imputation.
"""
import datetime as dt
import json
import pathlib
import urllib.request

SPOT = "https://api.binance.com/api/v3/"
FUT = "https://fapi.binance.com/"
SOURCES = {
    "spot_1h": SPOT + "klines?symbol=ETHUSDT&interval=1h&limit=168",
    "oi_1h": FUT + "futures/data/openInterestHist?symbol=ETHUSDT&period=1h&limit=168",
    "funding": FUT + "fapi/v1/fundingRate?symbol=ETHUSDT&limit=100",
}
def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def collect():
    out = {"version": "v6-flow-prototype", "venue": "Binance", "symbol": "ETHUSDT",
           "started_at": now(), "sources": {}}
    for name, url in SOURCES.items():
        item = {"url": url, "requested_at": now()}
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ETH-research/6"})
            with urllib.request.urlopen(req, timeout=20) as response:
                data = json.load(response)
            if not isinstance(data, list) or not data:
                raise ValueError("Empty or unexpected response")
            item.update(status="ok", raw=data)
        except Exception as exc:
            item.update(status="error", error=str(exc))
        item["received_at"] = now()
        out["sources"][name] = item
    out["completed_at"] = now()
    return out

def spot_delta(rows, cutoff_ms):
    """Per closed candle aggressive buy minus sell volume, ETH units.
    Not a cross-exchange CVD; gaps reset cumulative series."""
    result, previous, cumulative = [], None, 0.0
    for row in sorted(rows, key=lambda r: int(r[0])):
        start, end = int(row[0]), int(row[6])
        if end >= cutoff_ms:
            continue
        total, buy = float(row[5]), float(row[9])
        if not 0 <= buy <= total:
            raise ValueError("Invalid taker volume")
        if previous is not None and start <= previous:
            raise ValueError("Duplicate candle")
        if previous is None or start - previous != 3600000:
            cumulative = 0.0
        delta = 2 * buy - total
        cumulative += delta
        result.append({"start_ms": start, "close_ms": end, "delta_eth": delta,
                       "segment_cvd_eth": cumulative})
        previous = start
    return result

if __name__ == "__main__":
    out = collect()
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = pathlib.Path("eth_data/v6_flow_raw") / (stamp + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(path)
    if any(s["status"] != "ok" for s in out["sources"].values()):
        raise SystemExit(1)
