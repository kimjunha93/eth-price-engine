"""Read-only Coin Metrics community probe; no raw data published."""
import datetime as dt
import json
import math
import requests
now=dt.datetime.now(dt.timezone.utc)
start=(now-dt.timedelta(days=14)).date().isoformat()
url="https://community-api.coinmetrics.io/v4/timeseries/asset-metrics"
p={"assets":"btc","metrics":"CapMVRVCur,PriceUSD","frequency":"1d","start_time":start,"page_size":100}
r=requests.get(url,params=p,timeout=40)
r.raise_for_status()
j=r.json()
if j.get("next_page_url"): raise ValueError("unexpected pagination")
rows=[]
for x in j["data"]:
    if x.get("CapMVRVCur") is None or x.get("PriceUSD") is None: continue
    t=dt.datetime.fromisoformat(x["time"].replace("Z","+00:00"))
    if t+dt.timedelta(days=1)>now: continue
    m=float(x["CapMVRVCur"]); price=float(x["PriceUSD"])
    if not (math.isfinite(m) and math.isfinite(price) and m>0 and price>0): continue
    rows.append((t,m,price))
if not rows: raise ValueError("No completed paired MVRV and price observations")
t,m,price=max(rows)
if now-t>dt.timedelta(days=3): raise ValueError("Stale MVRV: "+t.isoformat())
# Print only availability metadata; do not redistribute source data.
print(json.dumps({"source":"Coin Metrics Community","as_of_utc":t.isoformat(),"fresh":True,"paired_daily_rows":len(rows)}))
