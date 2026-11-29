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
    out["markets"][market]=m
assert all(k in out["markets"]["Upbit_ETHKRW"] for k in ("1h","4h","1d"))
for market,m in out["markets"].items():
    (P/f"v5_tail_{market}.json").write_text(json.dumps({"schema":out["schema"],"generated_utc":out["generated_utc"],"market":market,"frames":m},separators=(",",":"),allow_nan=False))
