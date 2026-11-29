import json, math
from pathlib import Path
import pandas as pd
P=Path("eth_data")
L=P/"v5_forecast_history"
L.mkdir(exist_ok=True)
now=pd.Timestamp.now(tz="UTC")
f=json.loads((P/"v5_forecast_Upbit_ETHKRW.json").read_text())
anchor=pd.Timestamp(f["anchor"])
key=anchor.strftime("%Y%m%dT%H%M%SZ")
p=L/(key+".json")
if not p.exists():
    f["registered_utc"]=now.isoformat()
    f["registration_delay_minutes"]=(now-anchor).total_seconds()/60
    f["cohort"]="delayed_anchor_diagnostic"
    p.write_text(json.dumps(f,indent=2,allow_nan=False))
h=pd.read_csv(P/"Upbit_ETHKRW_1h.csv")
h["date"]=pd.to_datetime(h.date,utc=True)
h=h.set_index("date").sort_index()
assert not h.index.duplicated().any()
scores=[]
for p in sorted(L.glob("*.json")):
    r=json.loads(p.read_text())
    a=pd.Timestamp(r["anchor"])
    for pred in r["forecasts"]:
        n=pred["hours"]; end=a+pd.Timedelta(hours=n)
        if end>now: continue
        idx=pd.date_range(a,periods=n,freq="h")
        z=h.reindex(idx)
        if z[["low","high","close"]].isna().any().any(): continue
        actual=[float(z.low.min()),float(z.high.max()),float(z.close.iloc[-1])]
        med=pred["price_quantiles"][2]
        err=[100*abs(math.log(x/y)) for x,y in zip(actual,med)]
        scores.append(dict(anchor=r["anchor"],registered_utc=r["registered_utc"],cohort=r["cohort"],hours=n,actual=actual,predicted=med,absolute_log_error_pct=err))
summary={}
for n in (4,8,12,16,20,24):
    rows=[s for s in scores if s["hours"]==n]
    summary[str(n)]={"n":len(rows),"mae_log_pct":[sum(s["absolute_log_error_pct"][i] for s in rows)/len(rows) for i in range(3)] if rows else None}
(P/"v5_forecast_scores.json").write_text(json.dumps(dict(generated_utc=now.isoformat(),registered=len(list(L.glob("*.json"))),policy="Delayed anchor diagnostics only; overlapping horizons; not prospective trading evidence",summary=summary,scores=scores),indent=2,allow_nan=False))
