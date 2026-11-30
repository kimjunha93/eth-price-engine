"""Paired V5 vs macro-only extension, exploratory, not production.
Usage: python eth_macro_compare_v6.py --price eth_data/Upbit_ETHKRW_1h.csv --macro eth_data
"""
import argparse, hashlib, json
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler
from sklearn.neighbors import NearestNeighbors

def features(price):
    h=pd.read_csv(price)
    h["date"]=pd.to_datetime(h.date,utc=True).dt.as_unit("ns")
    h=h.set_index("date").sort_index()
    cols=["open","high","low","close","volume_eth"]
    if h.index.has_duplicates or not np.isfinite(h[cols]).all().all() or not (h[cols]>0).all().all():raise ValueError("invalid OHLCV")
    if ((h.high<h[["open","close","low"]].max(axis=1))|(h.low>h[["open","close","high"]].min(axis=1))).any():raise ValueError("OHLC mismatch")
    g=h.resample("4h")
    d=g.agg(dict(open="first",high="max",low="min",close="last",volume_eth="sum"))
    d=d[g.close.count()==4].dropna()
    d.index+=pd.Timedelta(hours=4)
    parts=[]
    for _,a in d.groupby((d.index.to_series().diff()!=pd.Timedelta(hours=4)).cumsum()):
        s=np.log(a.close);v=a.volume_eth
        parts.append(pd.DataFrame({"r6":s.diff(6),"r18":s.diff(18),"vol18":s.diff().rolling(18).std(),"hi18":s-s.rolling(18).max(),"lo18":s-s.rolling(18).min(),"volume":np.log(v.rolling(6).mean()/v.rolling(18).mean())},index=a.index))
    return d,pd.concat(parts)

def macro(root):
    frames=[]
    for series in ("DFF","CPIAUCSL","WALCL","DGS10","UNRATE"):
        m=pd.read_csv(root/("v6_macro_"+series+".csv"))
        t=pd.to_datetime(m.available_at,utc=True).dt.as_unit("ns")
        v=pd.to_datetime(m.vintage,utc=True).dt.as_unit("ns")
        if t.duplicated().any() or not (t==v+pd.Timedelta(days=2)).all() or not (v.dt.dayofweek==6).all() or not np.isfinite(m.value).all():raise ValueError("invalid vintage")
        frames.append(pd.Series(m.value.to_numpy(),index=pd.DatetimeIndex(t),name=series))
    a=pd.concat(frames,axis=1).dropna().sort_index()
    a["DGS10"]=a.DGS10-a.DFF
    return a

def run(price,root):
    d,x=features(price)
    m=macro(root)
    a=pd.merge_asof(x.sort_index(),m,left_index=True,right_index=True,direction="backward",tolerance=pd.Timedelta(days=7)-pd.Timedelta(nanoseconds=1)).replace([np.inf,-np.inf],np.nan).dropna()
    d=d.asfreq("4h")
    report={"status":"exploratory_not_promoted","price_sha256":hashlib.sha256(price.read_bytes()).hexdigest(),"macro_sha256":{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in root.glob("v6_macro_*.csv")},"aligned":len(a),"complete_vintages":len(m),"availability":"weekly ALFRED snapshot + conservative 2 calendar day lag; no intraday release model","horizons":{}}
    for k in (1,2,3,4,5,6,12,15,18,42):
        y=np.log(pd.DataFrame({"low":d.low.shift(-1).rolling(k).min().shift(1-k),"high":d.high.shift(-1).rolling(k).max().shift(1-k),"terminal":d.close.shift(-k)}).div(d.close,axis=0))
        r=a.join(y).dropna()
        r=r[(r.index.asi8//(14400*10**9))%k==0]
        ends=r.index+pd.Timedelta(hours=4*k)
        X=r.iloc[:,:11].to_numpy();Y=r.iloc[:,11:].to_numpy()
        errors=[];direction=[];years={}
        for year in sorted(set(r.index.year)):
            tr=ends<pd.Timestamp(year=year,month=1,day=1,tz="UTC");te=r.index.year==year
            if tr.sum()<30:continue
            preds=[]
            for n in (6,11):
                sc=StandardScaler().fit(X[tr,:n])
                nn=NearestNeighbors(n_neighbors=30).fit(sc.transform(X[tr,:n])).kneighbors(sc.transform(X[te,:n]),return_distance=False)
                preds.append(np.median(Y[tr][nn],axis=1))
            pred=np.stack(preds,axis=1)
            e=np.abs(pred-Y[te,None,:])*100
            errors.append(e);direction.append((pred[:,:,2]>0)==(Y[te,None,2]>0))
            years[str(year)]={"train_n":int(tr.sum()),"test_n":int(te.sum())}
        if not errors:
            report["horizons"][str(k*4)]={"n":0};continue
        e=np.concatenate(errors);mae=e.mean(axis=0);p90=np.quantile(e,.9,axis=0)
        report["horizons"][str(k*4)]={"n":len(e),"mae":mae.tolist(),"p90":p90.tolist(),"direction_accuracy":np.concatenate(direction).mean(axis=0).tolist(),"extrema_improvement_pct":float(100*(1-mae[1,:2].mean()/mae[0,:2].mean())),"years":years}
    return report

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--price",type=Path,required=True);p.add_argument("--macro",type=Path,required=True);p.add_argument("--out",type=Path,default=Path("eth_data/v6_macro_exploratory_scores.json"));args=p.parse_args()
    r=run(args.price,args.macro);args.out.write_text(json.dumps(r,indent=2,allow_nan=False)+"\n");print(json.dumps(r))
