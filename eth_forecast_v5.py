import json, hashlib
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler
from sklearn.neighbors import NearestNeighbors
P=Path("eth_data")
p=P/"Upbit_ETHKRW_1h.csv"
h=pd.read_csv(p)
h["date"]=pd.to_datetime(h.date,utc=True).dt.as_unit("ns")
h=h.set_index("date").sort_index()
assert not h.index.duplicated().any()
assert (h[["open","high","low","close","volume_eth"]]>0).all().all()
h=h[h.index+pd.Timedelta(hours=1)<=pd.Timestamp.now(tz="UTC")]
g=h.resample("4h",label="left",closed="left")
d=g.agg(dict(open="first",high="max",low="min",close="last",volume_eth="sum"))
d=d[g.close.count()==4].dropna()
times=(d.index+pd.Timedelta(hours=4)).as_unit("ns")
grid=times.asi8//(4*3600*10**9)
X=np.full((len(d),6),np.nan)
Y=np.full((len(d),6,3),np.nan)
E=np.full((len(d),6),-1,dtype=np.int64)
for ids in np.split(np.arange(len(d)),np.where(np.diff(d.index.asi8)!=4*3600*10**9)[0]+1):
    a=d.iloc[ids]; c=a.close.values; s=pd.Series(np.log(c)); v=pd.Series(a.volume_eth.values)
    X[ids]=np.column_stack([s.diff(6),s.diff(18),s.diff().rolling(18).std(),s-s.rolling(18).max(),s-s.rolling(18).min(),np.log(v.rolling(6).mean()/v.rolling(18).mean())])
    for j,i in enumerate(ids):
        n=min(6,len(ids)-1-j)
        if n and np.isfinite(X[i]).all():
            Y[i,:n]=np.log(np.c_[np.minimum.accumulate(a.low.values[j+1:j+n+1]),np.maximum.accumulate(a.high.values[j+1:j+n+1]),c[j+1:j+n+1]]/c[j])
            E[i,:n]=times[ids[j+1:j+n+1]].asi8
assert np.isfinite(X[-1]).all(), f"invalid latest features: {X[-1]}, index unit={d.index.unit}"
cut=pd.Timestamp(year=times[-1].year,month=1,day=1,tz="UTC").value
out=dict(model="horizon_grid_v1_KNN30_live_adapter",status="exploratory_no_promotion",anchor=times[-1].isoformat(),price=float(d.close.iloc[-1]),source_sha256=hashlib.sha256(p.read_bytes()).hexdigest(),training_cutoff=pd.Timestamp(cut,tz="UTC").isoformat(),targets=["low","high","terminal"],quantiles=[.1,.25,.5,.75,.9],trade="cash_no_validated_edge",forecasts=[])
for k in range(1,7):
    tr=np.flatnonzero(np.isfinite(X).all(axis=1)&(grid%k==0)&(E[:,k-1]>=0)&(E[:,k-1]<cut))
    assert len(tr)>=30
    sc=StandardScaler().fit(X[tr])
    nn=NearestNeighbors(n_neighbors=30).fit(sc.transform(X[tr])).kneighbors(sc.transform(X[-1:]),return_distance=False)[0]
    z=Y[tr[nn],k-1]
    out["forecasts"].append(dict(hours=k*4,training_n=len(tr),neighbor_n=30,neighbor_origins=[times[i].isoformat() for i in tr[nn]],price_quantiles=(out["price"]*np.exp(np.quantile(z,[.1,.25,.5,.75,.9],axis=0))).tolist(),up_frequency_smoothed=float(((z[:,2]>0).sum()+1)/32)))
(P/"v5_forecast_Upbit_ETHKRW.json").write_text(json.dumps(out,allow_nan=False,indent=2))
