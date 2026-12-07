"""Independent public BTC candle archive. No credentials or order APIs."""
import csv
import json
import math
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
import requests

UTC = timezone.utc
KST = timezone(timedelta(hours=9))
START = datetime(2010, 1, 1, tzinfo=UTC)
FIELDS = ("date","open","high","low","close","volume_btc","volume_quote")
SPECS = [("Upbit","KRW",86400),("Upbit","KRW",3600),
         ("Bithumb","KRW",86400),("Bithumb","KRW",3600),
         ("Bitstamp","USD",86400)]
SESSION = requests.Session()

def utc(value):
    d = datetime.fromisoformat(value.replace("Z","+00:00"))
    return d.replace(tzinfo=UTC) if d.tzinfo is None else d.astimezone(UTC)

def get(url, params):
    for i in range(6):
        try:
            r = SESSION.get(url, params=params, timeout=30)
            if r.status_code == 418:
                raise SystemExit("Exchange temporary ban; stop instead of retrying")
            r.raise_for_status()
            data = r.json()
            if isinstance(data,dict) and ("error" in data or data.get("status")=="error"):
                raise ValueError(str(data))
            time.sleep(.30)
            return data
        except (requests.RequestException,ValueError):
            if i == 5:
                raise
            time.sleep(2**i)
    raise RuntimeError("unreachable")

def korean(exchange, step, start, now):
    url = {"Upbit":"https://api.upbit.com/v1","Bithumb":"https://api.bithumb.com/v1"}[exchange]
    url += "/candles/days" if step == 86400 else "/candles/minutes/60"
    cursor = now
    while cursor >= start:
        fmt = cursor.astimezone(KST).strftime("%Y-%m-%dT%H:%M:%S") if exchange=="Bithumb" else cursor.strftime("%Y-%m-%dT%H:%M:%SZ")
        a = get(url, {"market":"KRW-BTC","count":200,"to":fmt})
        if not isinstance(a,list):
            raise ValueError("Unexpected candle payload: "+str(a)[:300])
        if not a:
            return
        dates = []
        for x in a:
            d = utc(x["candle_date_time_utc"])
            dates.append(d)
            if d >= start:
                yield [d,x["opening_price"],x["high_price"],x["low_price"],x["trade_price"],x["candle_acc_trade_volume"],x["candle_acc_trade_price"]]
        nxt = min(dates)
        if nxt >= cursor:
            raise ValueError("Pagination stalled: "+str(nxt))
        cursor = nxt

def bitstamp(step, start, now):
    cursor = int(start.timestamp())
    end = int(now.timestamp())
    while cursor < end:
        stop = min(cursor+999*step,end)
        a = get("https://www.bitstamp.net/api/v2/ohlc/btcusd/",
                {"step":step,"limit":1000,"start":cursor,"end":stop,"exclude_current_candle":"true"})
        for x in a["data"]["ohlc"]:
            d = datetime.fromtimestamp(int(x["timestamp"]),UTC)
            if start <= d <= now:
                yield [d,x["open"],x["high"],x["low"],x["close"],x["volume"],None]
        cursor = stop+step

def validate(row, step, now):
    d,*raw = row
    d = utc(d) if isinstance(d,str) else d
    if d+timedelta(seconds=step)>now:
        return None
    o,h,l,c,v = map(float,raw[:5])
    q = None if raw[5] in (None,"") else float(raw[5])
    if (not all(map(math.isfinite,(o,h,l,c,v))) or min(o,h,l,c)<=0
        or v<0 or h<max(o,l,c) or l>min(o,h,c)
        or (q is not None and (not math.isfinite(q) or q<0))):
        raise ValueError("Invalid OHLCV: "+str(row))
    if d.minute or d.second or d.microsecond:
        raise ValueError("Invalid candle timestamp: "+str(d))
    return [d,o,h,l,c,v,q]

def atomic_csv(path, rows):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w",newline="",encoding="utf-8") as f:
        w=csv.writer(f); w.writerow(FIELDS)
        for row in rows:
            w.writerow([row[0].isoformat(sep=" "),*row[1:]])
    tmp.replace(path)

def atomic_json(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj,indent=2,ensure_ascii=False),encoding="utf-8")
    tmp.replace(path)

def collect(folder, exchange, quote, step, now):
    tf = "1d" if step==86400 else "1h"
    path = folder/f"{exchange}_BTC{quote}_{tf}.csv"
    old = {}
    if path.exists():
        with path.open(newline="",encoding="utf-8") as f:
            for row in csv.DictReader(f):
                r=validate([row[k] for k in FIELDS],step,now)
                if r is not None:
                    if r[0] in old: raise ValueError("Duplicate stored candle")
                    old[r[0]]=r
    start = max(old)-timedelta(days=7) if old else START
    source = bitstamp(step,start,now) if exchange=="Bitstamp" else korean(exchange,step,start,now)
    fresh = {}; partial = duplicates = revisions = 0
    for raw in source:
        r=validate(raw,step,now)
        if r is None:
            partial+=1; continue
        d=r[0]
        if d in fresh:
            duplicates+=1
            if fresh[d]!=r: raise ValueError("Conflicting duplicate API candle")
        if d in old and old[d]!=r: revisions+=1
        fresh[d]=r
    if not fresh: raise ValueError("No completed candles returned")
    merged={**old,**fresh}
    dates=sorted(merged)
    if now-dates[-1]>timedelta(seconds=3*step):
        raise ValueError("Stale last candle: "+str(dates[-1]))
    gaps=[]; irregular=[]
    for a,b in zip(dates,dates[1:]):
        delta=int((b-a).total_seconds())
        if delta % step: irregular.append([a.isoformat(),b.isoformat(),delta])
        elif delta>step: gaps.append([a.isoformat(),b.isoformat(),delta//step-1])
    info={"exchange":exchange,"pair":"BTC/"+quote,"timeframe":tf,
          "rows":len(dates),"first_utc":dates[0].isoformat(),"last_utc":dates[-1].isoformat(),
          "new_rows":len(set(fresh)-set(old)),"revised_rows":revisions,"api_duplicates":duplicates,
          "partial_excluded":partial,"missing_slots":sum(g[2] for g in gaps),
          "gaps":gaps,"irregular_intervals":irregular,
          "daily_utc_hours":sorted({d.hour for d in dates}) if step==86400 else None,
          "coverage_note":"API-accessible history; exchange inception not independently verified; gaps not fabricated",
          "source":"official public exchange OHLCV API"}
    atomic_csv(path,[merged[d] for d in dates])
    return info

def main():
    folder=Path("btc_data"); folder.mkdir(exist_ok=True)
    now=datetime.now(UTC); report=[]; errors=[]
    for exchange,quote,step in SPECS:
        try:
            info=collect(folder,exchange,quote,step,now)
        except Exception as e:
            info={"exchange":exchange,"pair":"BTC/"+quote,"timeframe":"1d" if step==86400 else "1h","error":str(e)}
            errors.append(info)
        report.append(info)
        print(json.dumps({k:v for k,v in info.items() if k not in ("gaps","irregular_intervals")}),flush=True)
        atomic_json(folder/"audit.json",{"generated_utc":now.isoformat(),"complete":False,"datasets":report})
    atomic_json(folder/"audit.json",{"generated_utc":now.isoformat(),"complete":not errors,"datasets":report})
    if errors: raise SystemExit(1)

class Tests(unittest.TestCase):
    def test_validation(self):
        now=utc("2026-01-03T00:00:00Z")
        row=[utc("2026-01-01T00:00:00Z"),100,110,90,105,4,None]
        self.assertEqual(validate(row,86400,now)[4],105)
        self.assertIsNone(validate([now,*row[1:]],86400,now))
        with self.assertRaises(ValueError): validate([row[0],100,80,90,105,4,None],86400,now)
    def test_korean_pagination(self):
        def candle(s):
            return dict(candle_date_time_utc=s,opening_price=100,high_price=110,low_price=90,trade_price=105,candle_acc_trade_volume=2,candle_acc_trade_price=210)
        now=utc("2026-01-03T00:00:00Z")
        start=utc("2026-01-01T00:00:00Z")
        with patch(__name__+".get",side_effect=[[candle("2026-01-02T00:00:00")],[candle("2026-01-01T00:00:00")],[]]) as mocked:
            rows=list(korean("Bithumb",86400,start,now))
            self.assertEqual(len(rows),2)
            self.assertEqual(mocked.call_args_list[1].args[1]["to"],"2026-01-02T09:00:00")
    def test_bitstamp_windows(self):
        start=utc("2020-01-01T00:00:00Z")
        with patch(__name__+".get",return_value={"data":{"ohlc":[]}}) as mocked:
            list(bitstamp(86400,start,start+timedelta(days=1500)))
            self.assertEqual(mocked.call_count,2)
            self.assertEqual(mocked.call_args_list[1].args[1]["start"]-mocked.call_args_list[0].args[1]["start"],1000*86400)

if __name__=="__main__":
    import sys
    if "--self-test" in sys.argv: unittest.main(argv=[sys.argv[0]])
    else: main()
