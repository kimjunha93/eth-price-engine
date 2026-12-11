"""Fetch the ETF sleeve data for the V7-maximization review (axis 3: idle-cash rotation).

Yahoo Finance public chart API (v8/finance/chart), same convention as macro_fetch.py.
    TLT   iShares 20+ Year Treasury Bond ETF   (full history, 2002-07-30 ..)
    QQQ   Invesco QQQ (refresh, kept in data/macro)
    GLD   SPDR Gold Shares (refresh, kept in data/macro)

Output (data/macro/):
    Yahoo_{SYM}_1d.json          [{"day":..,"o","h","l","c","v"}]  (day = US session date, ET)
    Yahoo_{SYM}_dividends.json   [{"day":..,"amount":..}]          (cash dividend per share, ex-date)
"""
import json
import pathlib
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

OUT = pathlib.Path(__file__).with_name("data") / "macro"
OUT.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (v7-max-review)"}
LOG = []

SYMS = {"TLT": "TLT", "QQQ": "QQQ", "GLD": "GLD"}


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


def yahoo(sym, p1="2002-01-01"):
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
    divs = []
    for t, ev in ((d.get("events") or {}).get("dividends") or {}).items():
        divs.append(dict(day=iso(int(t) * 1000), amount=float(ev["amount"])))
    divs.sort(key=lambda r: r["day"])
    return rows, divs


def main():
    for name, sym in SYMS.items():
        rows, divs = yahoo(sym)
        (OUT / ("Yahoo_%s_1d.json" % name)).write_text(json.dumps(rows))
        (OUT / ("Yahoo_%s_dividends.json" % name)).write_text(json.dumps(divs))
        print("%-5s %5d rows  %s .. %s | %d dividends"
              % (name, len(rows), rows[0]["day"] if rows else "-", rows[-1]["day"] if rows else "-",
                 len(divs)), flush=True)
        time.sleep(1)
    (OUT / "fetch_log_vm2.json").write_text(json.dumps(LOG, indent=1))
    print("requests:", len(LOG))


if __name__ == "__main__":
    main()
