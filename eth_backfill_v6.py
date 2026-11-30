"""Historical Kraken futures research archive. Retrospective data, not verified PIT."""
import datetime as dt
import csv, gzip, json, math, pathlib, time, urllib.error, urllib.parse
from eth_alternative_v6 import fetch, now

H=3600
METRICS=("open-interest","cvd","liquidation-volume")
START=int(dt.datetime(2023,1,1,tzinfo=dt.timezone.utc).timestamp())
END=int(dt.datetime(2026,11,26,tzinfo=dt.timezone.utc).timestamp())
ROOT=pathlib.Path("eth_data/v6_history_backfill")
def number(x):
    v=float(x)
    if not math.isfinite(v) or v<0:
        raise ValueError("negative or nonfinite volume")
    return v
def get(metric,a,b):
    url="https://futures.kraken.com/api/charts/v1/analytics/PF_ETHUSD/"+metric+"?"+urllib.parse.urlencode({"since":a,"to":b-1,"interval":H})
    for attempt in range(3):
        try:
            raw=json.loads(fetch(url))
            break
        except urllib.error.HTTPError as e:
            if e.code not in (429,500,502,503,504) or attempt==2: raise
            time.sleep(2**attempt*3)
        except (urllib.error.URLError,TimeoutError):
            if attempt==2: raise
            time.sleep(2**attempt*3)
    r=raw["result"]
    ts=[int(t)//1000 if int(t)>10**12 else int(t) for t in r["timestamp"]]
    if len(set(ts))!=len(ts) or any(t<a or t>=b or t%H for t in ts):
        raise ValueError("timestamp_range")
    data=r["data"]
    if metric=="cvd":
        buys,sells=data["buy_volume"],data["sell_volume"]
        if len(buys)!=len(ts) or len(sells)!=len(ts): raise ValueError("length")
        values=[(number(x),number(y)) for x,y in zip(buys,sells)]
    elif metric=="open-interest":
        if len(data)!=len(ts) or any(len(x)!=4 for x in data): raise ValueError("length")
        values=[(number(x[3]),) for x in data]
    else:
        if len(data)!=len(ts): raise ValueError("length")
        values=[(number(x),) for x in data]
    return dict(zip(ts,values)),bool(r.get("more"))
def main():
    ROOT.mkdir(parents=True,exist_ok=True)
    report={"version":"v6-backfill-1","started_at":now().isoformat(),"start_epoch":START,"end_exclusive_epoch":END,"coverage":"retrospective_not_verified_pit","metrics":{}}
    expected=(END-START)//H
    for metric in METRICS:
        rows={}; errors=[]
        def segment(a,b):
            try:
                values,more=get(metric,a,b)
                if (more or len(values)!=(b-a)//H) and b-a>7*24*H:
                    mid=a+((b-a)//H//2)*H
                    segment(a,mid);segment(mid,b);return
                if more: raise ValueError("truncated")
                if rows.keys() & values.keys(): raise ValueError("duplicate")
                rows.update(values)
                if len(values)!=(b-a)//H:
                    errors.append({"from":a,"to":b,"error":"incomplete","rows":len(values)})
            except Exception as e:
                errors.append({"from":a,"to":b,"error":type(e).__name__,"http_status":getattr(e,"code",None)})
                if getattr(e,"code",None) in (401,403,451,429): raise
            finally: time.sleep(.15)
        try:
            for a in range(START,END,28*24*H): segment(a,min(a+28*24*H,END))
        except Exception: pass
        headers={"open-interest":["oi_close"],"cvd":["buy_volume","sell_volume"],"liquidation-volume":["liquidation_volume"]}[metric]
        with gzip.open(ROOT/(metric+".csv.gz"),"wt",newline="") as f:
            w=csv.writer(f);w.writerow(["bucket_epoch",*headers])
            for t,v in sorted(rows.items()): w.writerow([t,*v])
        report["metrics"][metric]={"rows":len(rows),"expected":expected,"missing":expected-len(rows),"first_epoch":min(rows,default=None),"last_epoch":max(rows,default=None),"errors":errors,"status":"complete" if len(rows)==expected and not errors else "partial"}
        print(metric,len(rows),expected,flush=True)
    report["completed_at"]=now().isoformat()
    pathlib.Path("eth_data/v6_backfill_report.json").write_text(json.dumps(report,indent=2)+"\n")
    if any(m["status"]!="complete" for m in report["metrics"].values()): raise SystemExit(1)
if __name__=="__main__": main()
