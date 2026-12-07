"""Public quote and optional onchain valuation. Never place orders."""
import datetime as dt
import csv
import json
import math
from pathlib import Path
import requests
UTC=dt.timezone.utc
def iso(t): return t.isoformat()
def get(url,params):
    r=requests.get(url,params=params,timeout=25)
    r.raise_for_status()
    return r.json()
def positive(x):
    x=float(x)
    if not math.isfinite(x) or x<=0: raise ValueError("invalid positive input")
    return x
def quote():
    a=get("https://api.bithumb.com/v1/ticker",{"markets":"KRW-BTC,KRW-ETH"})
    m={x["market"]:x for x in a}
    now=dt.datetime.now(UTC)
    out={}
    for market in ("KRW-BTC","KRW-ETH"):
        x=m[market]
        t=dt.datetime.fromtimestamp(int(x["timestamp"])/1000,UTC)
        age=(now-t).total_seconds()
        if age < -60 or age>300: raise ValueError("stale quote: "+market)
        out[market]={"price_krw":positive(x["trade_price"]),"exchange_timestamp_utc":iso(t),"age_seconds":age}
    return {"status":"available","source":"https://api.bithumb.com/v1/ticker","queried_utc":iso(now),"quotes":out}
def valuation():
    now=dt.datetime.now(UTC)
    url="https://community-api.coinmetrics.io/v4/timeseries/asset-metrics"
    j=get(url,{"assets":"btc","metrics":"CapMVRVCur,PriceUSD","frequency":"1d","start_time":(now-dt.timedelta(days=14)).date().isoformat(),"page_size":100})
    if j.get("next_page_url"): raise ValueError("unexpected pagination")
    a=[]
    for x in j["data"]:
        if x.get("CapMVRVCur") is None or x.get("PriceUSD") is None: continue
        t=dt.datetime.fromisoformat(x["time"].replace("Z","+00:00"))
        if t+dt.timedelta(days=1)<=now: a.append((t,positive(x["CapMVRVCur"]),positive(x["PriceUSD"])))
    if not a: raise ValueError("no complete paired observation")
    t,m,p=max(a)
    if now-t>dt.timedelta(days=3): raise ValueError("stale onchain")
    # Derived research value only; no raw source series republished.
    rp=p/m
    return {"status":"available","source":"Coin Metrics Community API","source_url":url,"observation_utc":iso(t),"queried_utc":iso(now),"derived_realized_price_usd":rp,"assumed_target_mvrv":0.8912306621386666,"conditional_cycle_value_usd":rp*0.8912306621386666,"note":"Long-horizon three-cycle regression hypothesis, not a next-turn target. Source terms apply; no raw series redistributed."}
def eth_reference():
    url="https://api.bithumb.com/v1/candles/days"
    data=get(url,{"market":"KRW-ETH","count":200})
    now=dt.datetime.now(UTC)
    rows={}
    for x in data:
        t=dt.datetime.fromisoformat(x["candle_date_time_utc"].replace("Z","+00:00"))
        if t.tzinfo is None: t=t.replace(tzinfo=UTC)
        t=t.astimezone(UTC)
        if t+dt.timedelta(days=1)>now: continue
        if (t.hour,t.minute,t.second)!=(15,0,0): raise ValueError("ETH daily candle alignment changed")
        o,h,l,c=map(positive,[x["opening_price"],x["high_price"],x["low_price"],x["trade_price"]])
        if h<max(o,c,l) or l>min(o,c,h) or t in rows: raise ValueError("invalid or duplicate ETH candle")
        rows[t]=(o,h,l,c)
    dates=sorted(rows)
    if len(dates)<90 or now-(dates[-1]+dt.timedelta(days=1))>dt.timedelta(hours=26): raise ValueError("insufficient or stale ETH reference")
    p=Path("btc_data/runtime/Bithumb_ETHKRW_daily_reference.csv")
    p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(".tmp")
    with tmp.open("w",newline="",encoding="utf-8") as f:
        w=csv.writer(f); w.writerow(["date","open","high","low","close"])
        for t in dates: w.writerow([t.isoformat(sep=" "),*rows[t]])
    tmp.replace(p)
    return {"status":"available","source":url,"rows":len(dates),"last_open_utc":iso(dates[-1]),"queried_utc":iso(now),"note":"Independent reference for BTC ratio; ETH archive untouched."}
def attempt(fn):
    try: return fn()
    except Exception as e: return {"status":"unavailable","reason":str(e)[:300]}
def main():
    p=Path("btc_data/runtime/market_inputs.json");p.parent.mkdir(parents=True,exist_ok=True)
    result={"generated_utc":iso(dt.datetime.now(UTC)),"bithumb_quote":attempt(quote),"btc_long_horizon_valuation":attempt(valuation),"eth_daily_reference":attempt(eth_reference)}
    tmp=p.with_suffix(".tmp");tmp.write_text(json.dumps(result,indent=2)+"\n");tmp.replace(p)
    print(json.dumps({k:v.get("status") for k,v in result.items() if isinstance(v,dict)}))
if __name__=="__main__": main()
