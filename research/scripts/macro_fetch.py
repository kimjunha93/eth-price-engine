"""Fetch macro daily history for the volatility-compression / macro-liquidity review.

Yahoo Finance public chart API (v8/finance/chart), same convention as expansion_fetch.py.
    DX-Y.NYB  ICE US Dollar Index (DXY)
    ^TNX      CBOE 10-year US Treasury yield index (quote = yield x 10 ... reported value)
    QQQ       Invesco QQQ (refreshed; already in data/alltime and data/expansion)

Output (data/macro/):
    Yahoo_{SYM}_1d.json  [{"day":"YYYY-MM-DD","o","h","l","c","v"}]   (day = US session date, ET)
"""
import json
import pathlib
import time
import urllib.request
from datetime import datetime, timezone

OUT = pathlib.Path(__file__).with_name("data") / "macro"
OUT.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (vol-macro-review)"}
LOG = []

SYMS = {"DXY": "DX-Y.NYB", "TNX": "^TNX", "QQQ": "QQQ"}


def get(url, tries=4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=45) as r:
                body = r.read()
            LOG.append(dict(url=url, status=200, bytes=len(body)))
            return json.loads(body)
        except Exception as e:                                    # noqa: BLE001
            LOG.append(dict(url=url, status="err", err=str(e)[:200]))
            if i == tries - 1:
                raise
            time.sleep(2 + 2 * i)


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).date().isoformat()


def yahoo(sym, p1="2009-01-01"):
    t1 = int(datetime.fromisoformat(p1 + "T00:00:00+00:00").timestamp())
    t2 = int(datetime.now(timezone.utc).timestamp())
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/%s?period1=%d&period2=%d"
           "&interval=1d&events=div%%2Csplits" % (urllib.parse.quote(sym), t1, t2))
    d = get(url)["chart"]["result"][0]
    ts = d["timestamp"]
    q = d["indicators"]["quote"][0]
    rows = []
    for i, t in enumerate(ts):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c):
            continue
        rows.append(dict(day=iso(t * 1000), o=float(o), h=float(h), l=float(l), c=float(c),
                         v=float(q["volume"][i] or 0)))
    return rows


def main():
    import urllib.parse
    for name, sym in SYMS.items():
        rows = yahoo(sym)
        (OUT / ("Yahoo_%s_1d.json" % name)).write_text(json.dumps(rows))
        print("%-16s %-12s %5d rows  %s .. %s" % (name, sym, len(rows),
              rows[0]["day"] if rows else "-", rows[-1]["day"] if rows else "-"), flush=True)
        time.sleep(1)
    (OUT / "fetch_log.json").write_text(json.dumps(LOG, indent=1))
    print("requests:", len(LOG))


if __name__ == "__main__":
    main()
