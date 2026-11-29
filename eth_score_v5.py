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

# Conservative prospective terminal audit: observe only records already on remote
# main at checkout, then freeze observation time. Never credit elapsed extrema.
import subprocess
O=P/"v5_forecast_observations"
O.mkdir(exist_ok=True)
pros=[]
for p in sorted(L.glob("*.json")):
    r=json.loads(p.read_text())
    op=O/p.name
    if not op.exists():
        check=subprocess.run(["git","cat-file","-e","HEAD:"+p.as_posix()],capture_output=True)
        if check.returncode!=0: continue
        op.write_text(json.dumps({"observed_utc":now.isoformat(),"anchor":r["anchor"],"source_commit":subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip()},indent=2))
    obs=json.loads(op.read_text())
    a=pd.Timestamp(r["anchor"]); seen=pd.Timestamp(obs["observed_utc"])
    for pred in r["forecasts"]:
        n=pred["hours"]; end=a+pd.Timedelta(hours=n)
        if end>now or end-pd.Timedelta(hours=1)<seen: continue
        t=end-pd.Timedelta(hours=1)
        if t not in h.index: continue
        actual=float(h.loc[t,"close"]); median=pred["price_quantiles"][2][2]
        pros.append({"anchor":r["anchor"],"observed_utc":obs["observed_utc"],"hours":n,"remaining_hours_at_observation":(end-seen).total_seconds()/3600,"actual":actual,"predicted":median,"absolute_log_error_pct":100*abs(math.log(actual/median)),"flat_anchor_error_pct":100*abs(math.log(actual/r["price"]))})
summary={}
for n in (4,8,12,16,20,24):
    z=[x for x in pros if x["hours"]==n]
    summary[str(n)]={"n":len(z),"terminal_mae_log_pct":sum(x["absolute_log_error_pct"] for x in z)/len(z) if z else None,"flat_anchor_mae_log_pct":sum(x["flat_anchor_error_pct"] for x in z)/len(z) if z else None}
(P/"v5_prospective_terminal_scores.json").write_text(json.dumps({"generated_utc":now.isoformat(),"observed_records":len(list(O.glob("*.json"))),"policy":"Remote HEAD observation before final hourly candle opens; terminal only, shortened effective horizon; overlapping observations, no trading or full-window extrema evidence","summary":summary,"scores":pros},indent=2,allow_nan=False))
