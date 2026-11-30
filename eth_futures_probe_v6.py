"""Read-only PF_ETHUSD data availability audit, not a futures backtest."""
import datetime as dt, hashlib, json, math, pathlib, urllib.parse
from eth_alternative_v6 import fetch
ROOT=pathlib.Path("eth_data")
UTC=dt.timezone.utc
def now():return dt.datetime.now(UTC)
def collect():
    out={"status":"source_audit_only","symbol":"PF_ETHUSD","generated_at":now().isoformat(),"sources":{}}
    rawdir=ROOT/"v6_futures_probe";rawdir.mkdir(parents=True,exist_ok=True)
    urls={"funding":"https://futures.kraken.com/derivatives/api/v3/historicalfundingrates?symbol=PF_ETHUSD",
          "funding_documented":"https://futures.kraken.com/derivatives/api/v3/historical-funding-rates?symbol=PF_ETHUSD"}
    end=int(now().timestamp())//3600*3600
    for label,a,b in [("recent",end-168*3600,end),("historical",1704067200,1704067200+168*3600)]:
        for kind in ("trade","mark","spot"):
            urls[label+"_"+kind]="https://futures.kraken.com/api/charts/v1/"+kind+"/PF_ETHUSD/1h?"+urllib.parse.urlencode({"from":a,"to":b-1})
    for name,url in urls.items():
        item={"url":url}
        try:
            raw=fetch(url);(rawdir/(name+".json")).write_bytes(raw);j=json.loads(raw)
            if name.startswith("funding"):
                if j.get("result")!="success":raise ValueError("funding response unsuccessful")
                rows=j["rates"];times=[dt.datetime.fromisoformat(r["timestamp"].replace("Z","+00:00")) for r in rows]
                vals=[(float(r["fundingRate"]),float(r["relativeFundingRate"])) for r in rows]
                if not rows or len(set(times))!=len(times) or not all(math.isfinite(v) for pair in vals for v in pair):raise ValueError("funding data invalid")
                item.update(rows=len(rows),first=min(times).isoformat(),last=max(times).isoformat(),hourly_gap_count=sum((b-a).total_seconds()!=3600 for a,b in zip(sorted(times),sorted(times)[1:])),sample=rows[-3:])
            else:
                rows=j["candles"]
                if not rows:raise ValueError("empty candles")
                times=[int(r["time"]) for r in rows]
                item.update(rows=len(rows),first=min(times),last=max(times),duplicate_count=len(times)-len(set(times)),more=j.get("more_candles"),sample=rows[-2:])
            item.update(status="ok",sha256=hashlib.sha256(raw).hexdigest())
        except Exception as e:item.update(status="error",error=type(e).__name__,detail=str(e)[:200])
        out["sources"][name]=item
    return out
if __name__=="__main__":
    import os
    r=collect();r.update(run_id=os.getenv("GITHUB_RUN_ID"),source_commit=os.getenv("GITHUB_SHA"))
    (ROOT/"v6_futures_probe_report.json").write_text(json.dumps(r,indent=2,allow_nan=False)+"\n")
