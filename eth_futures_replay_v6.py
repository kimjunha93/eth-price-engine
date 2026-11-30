"""Retrospective futures-price replay of frozen signals; no order execution."""
import datetime as dt, hashlib, json, math, pathlib, urllib.parse, time
import numpy as np
from eth_alternative_v6 import fetch
ROOT=pathlib.Path("eth_data")
H=3600
UTC=dt.timezone.utc
RAW=ROOT/"v6_futures_replay_raw"
def request(url,name):
    raw=fetch(url)
    (RAW/(name+".json")).write_bytes(raw)
    return json.loads(raw)
def candles(kind,a,b):
    j=request("https://futures.kraken.com/api/charts/v1/"+kind+"/PF_ETHUSD/1h?"+urllib.parse.urlencode({"from":a,"to":b-1}),kind+"_"+str(a))
    rows=j["candles"]
    d={}
    for r in rows:
        t=int(r["time"])//1000
        v=[float(r[k]) for k in ("open","high","low","close")]
        if t in d or not all(math.isfinite(x) and x>0 for x in v) or v[1]<max(v) or v[2]>min(v):raise ValueError("invalid candle")
        d[t]=v
    if j.get("more_candles") or set(d)!=set(range(a,b,H)):raise ValueError("incomplete "+kind)
    return np.array([d[t] for t in range(a,b,H)])
def run():
    RAW.mkdir(parents=True,exist_ok=True)
    raw=request("https://futures.kraken.com/derivatives/api/v3/historical-funding-rates?symbol=PF_ETHUSD","funding")
    if raw.get("result")!="success":raise ValueError("funding response")
    f={}
    for r in raw["rates"]:
        t=int(dt.datetime.fromisoformat(r["timestamp"].replace("Z","+00:00")).timestamp())
        v=float(r["fundingRate"])
        if t in f or t%H or not math.isfinite(v):raise ValueError("funding schema")
        f[t]=v
    signals=json.loads((ROOT/"v6_futures_frozen_signals.json").read_text())["rows"]
    results=[];skipped=[]
    for a,price,ensemble in signals:
        b=a+168*H
        try:
            # Two timestamp conventions; compare both without selecting by performance.
            if not all(t in f for t in range(a,b+H,H)):raise ValueError("missing funding interval")
            fs=np.array([f[t] for t in range(a,b,H)])
            fe=np.array([f[t] for t in range(a+H,b+H,H)])
            trade=candles("trade",a,b);mark=candles("mark",a,b)
            p0=trade[0,0];p1=trade[-1,3];rr=p1/p0-1
            row={"anchor_epoch":a,"entry":p0,"exit":p1,"funding_start_sum_usd_per_eth":float(fs.sum()),"funding_end_sum_usd_per_eth":float(fe.sum()),"models":{}}
            for name,s in {"price":price,"ensemble":ensemble,"always_long":1,"always_short":-1,"cash":0}.items():
                cost=abs(s)*.001*(1+p1/p0)
                gross=s*rr
                fund=-s*float(fs.sum())/p0
                net=gross+fund-cost
                alt=gross-s*float(fe.sum())/p0-cost
                marks=1+s*(mark[:,3]/p0-1)-s*np.cumsum(fs)/p0-.001*abs(s)
                adverse=mark[:,2] if s>0 else mark[:,1]
                worst=1+s*(adverse/p0-1)-s*np.cumsum(fs)/p0-.001*abs(s) if s else np.ones(168)
                # Risk flag only: hypothetical fixed 1% maintenance threshold, not historical exchange liquidation.
                risk=bool(s and np.any(worst<=.01*adverse/p0))
                equity=np.r_[1,marks];equity[-1]=1+net
                row["models"][name]={"side":s,"gross":gross,"cost":cost,"funding":fund,"net":net,"net_alt_timestamp":alt,"marks":equity.tolist(),"hypothetical_margin_risk":risk,"min_adverse_equity":float(worst.min())}
            results.append(row)
        except Exception as e:skipped.append({"anchor_epoch":a,"reason":str(e)})
        time.sleep(.15)
    out={"status":"exploratory_futures_price_replay_not_execution","expected":len(signals),"completed":len(results),"skipped":skipped,"method":"USD collateral assumed, 1x entry notional, actual hourly trade opens/closes and mark closes, absolute funding USD per ETH, assumed 0.1% each side fees+slippage. Funding timestamp start vs end sensitivity; actual boundary ordering unverified. Intrahour adverse mark with hypothetical 1% maintenance flag only, not exchange liquidation. No historical fee tier, historical margin or execution validation. Reused data, no new signals.","rows":results,"metrics":{}}
    if results:
        rng=np.random.default_rng(20261130);n=len(results);block=min(4,n);starts=rng.integers(n,size=(2000,int(np.ceil(n/block))));idx=((starts[:,:,None]+np.arange(block))%n).reshape(2000,-1)[:,:n]
        benchmark=np.array([r["models"]["always_short"]["net"] for r in results])
        for name in results[0]["models"]:
            obs=[r["models"][name] for r in results];v=np.array([o["net"] for o in obs]);alt=np.array([o["net_alt_timestamp"] for o in obs])
            wealth=peak=1.;dd=0.
            for o in obs:
                for m in o["marks"]:
                    z=wealth*m;peak=max(peak,z);dd=min(dd,z/peak-1)
                wealth*=1+o["net"]
            out["metrics"][name]={"net_compound_pct":100*(wealth-1),"net_no_funding_pct":100*(np.prod([1+o["gross"]-o["cost"] for o in obs])-1),"net_alt_timestamp_pct":100*(np.prod(1+alt)-1),"funding_sum_window_pct":100*sum(o["funding"] for o in obs),"mdd_mark_hourly_pct":100*dd,"hypothetical_margin_risk_count":sum(o["hypothetical_margin_risk"] for o in obs),"min_adverse_equity":min(o["min_adverse_equity"] for o in obs),"mean_net_ci95_pct":(100*np.quantile(v[idx].mean(axis=1),[.025,.975])).tolist(),"vs_always_short_ci95_pct":(100*np.quantile((v-benchmark)[idx].mean(axis=1),[.025,.975])).tolist()}
    out["source_hashes"]={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in RAW.glob("*.json")}
    return out
if __name__=="__main__":
    import os
    r=run();r.update(run_id=os.getenv("GITHUB_RUN_ID"),source_commit=os.getenv("GITHUB_SHA"))
    (ROOT/"v6_futures_replay_report.json").write_text(json.dumps(r,indent=2,allow_nan=False)+"\n")
