"""Export compact, closed OHLCV tails for analysis; never invent missing bars."""
import json
from pathlib import Path
import pandas as pd
P=Path("eth_data")
out={"schema":"v5-tail-1","generated_utc":pd.Timestamp.now(tz="UTC").isoformat(),"markets":{}}
now=pd.Timestamp.now(tz="UTC")
for market in ("Upbit_ETHKRW","Bithumb_ETHKRW","Bitstamp_ETHUSD","Kraken_ETHUSD"):
    m={}
    for tf,n,delta in (("1h",168,"1h"),("4h",180,"4h"),("1d",180,"1d")):
        name=f"{market}_{tf}"+("_from_1h" if tf=="4h" else "")+".csv"
        path=P/"analysis"/name
        if not path.exists(): path=P/name
        if not path.exists(): continue
        d=pd.read_csv(path)
        d["date"]=pd.to_datetime(d["date"],utc=True)
        d=d.sort_values("date")
        d=d[d.date+pd.Timedelta(delta)<=now]
        assert not d.date.duplicated().any(),name
        cols=["date","open","high","low","close","volume_eth","volume_quote"]
        d=d.reindex(columns=cols).tail(n)
        assert len(d)>0,name
        assert (d[["open","high","low","close"]]>0).all().all(),name
        assert (d.high>=d[["open","close","low"]].max(axis=1)).all(),name
        assert (d.low<=d[["open","close","high"]].min(axis=1)).all(),name
        gaps=int((d.date.diff().dropna()!=pd.Timedelta(delta)).sum())
        m[tf]={"last_closed":(d.date.iloc[-1]+pd.Timedelta(delta)).isoformat(),"gaps":gaps,"columns":cols,"rows":json.loads(d.to_json(orient="values",date_format="iso"))}
    # Aggregate only complete calendar periods on the native daily session.
    path=P/f"{market}_1d.csv"
    if path.exists():
        daily=pd.read_csv(path)
        daily["date"]=pd.to_datetime(daily.date,utc=True)
        daily=daily.sort_values("date")
        daily=daily[daily.date+pd.Timedelta(days=1)<=now]
        # Bithumb historical session changed; use only the latest session offset.
        offset=daily.date.iloc[-1].normalize()
        offset=daily.date.iloc[-1]-offset
        daily=daily[(daily.date-daily.date.dt.normalize())==offset].copy()
        daily["session"]= (daily.date-offset).dt.tz_localize(None)
        daily["period_week"]=daily.session.dt.to_period("W-SUN")
        daily["period_month"]=daily.session.dt.to_period("M")
        for tf,limit,key in (("1w",52,"period_week"),("1m",36,"period_month")):
            rows=[]; ends=[]; skipped=0
            for period,g in daily.groupby(key,sort=True):
                start=period.start_time.tz_localize("UTC")+offset
                end=(period.end_time.normalize()+pd.Timedelta(days=1)).tz_localize("UTC")+offset
                if end>now: continue
                expected=pd.date_range(start,end-pd.Timedelta(days=1),freq="D")
                if list(g.date)!=list(expected):
                    skipped+=1
                    continue
                row=[start.isoformat(),float(g.open.iloc[0]),float(g.high.max()),float(g.low.min()),float(g.close.iloc[-1])]
                for col in ("volume_eth","volume_quote"):
                    row.append(float(g[col].sum()) if col in g and g[col].notna().all() else None)
                rows.append(row); ends.append(end)
            m[tf]={"last_closed":ends[-1].isoformat() if ends else None,"skipped_incomplete_periods":skipped,"session_offset":str(offset),"columns":["date","open","high","low","close","volume_eth","volume_quote"],"rows":rows[-limit:]}
    out["markets"][market]=m
assert all(k in out["markets"]["Upbit_ETHKRW"] for k in ("1h","4h","1d"))
for market,m in out["markets"].items():
    (P/f"v5_tail_{market}.json").write_text(json.dumps({"schema":out["schema"],"generated_utc":out["generated_utc"],"market":market,"frames":m},separators=(",",":"),allow_nan=False))
