"""ETF flow research. Historical publication/revision timestamps unverified.
Uses a conservative 3-calendar-day lag, not a point-in-time guarantee.
Raw source remains in Actions artifact; only derived study scores are committed.
"""
import datetime as dt
import hashlib, io, json, math, pathlib, re, urllib.request
import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler
from sklearn.neighbors import NearestNeighbors
from eth_macro_compare_v6 import features

URL="https://farside.co.uk/ethereum-etf-flow-all-data/"
ROOT=pathlib.Path("eth_data")
def collect():
    req=urllib.request.Request(URL,headers={"User-Agent":"ETH-research/6"})
    with urllib.request.urlopen(req,timeout=40) as r: raw=r.read()
    (ROOT/"v6_etf_source.html").write_bytes(raw)
    tables=pd.read_html(io.BytesIO(raw),keep_default_na=False,header=None)
    candidates=[]
    for table in tables:
        # Match date rows and the published Total header (not seed/summary rows).
        if isinstance(table.columns,pd.MultiIndex) and str(table.columns[-1][0]).strip().lower()=="total":
            candidates.append((table,-1));continue
        for i in range(min(8,len(table))):
            if str(table.iloc[i,-1]).strip().lower()=="total":
                candidates.append((table.iloc[i+1:],i));break
        else:
            if not isinstance(table.columns,pd.MultiIndex) and str(table.columns[-1]).strip().lower()=="total":
                candidates.append((table,-1))
    if len(candidates)!=1:raise ValueError("ambiguous ETF table")
    table,_=candidates[0];rows=[];holiday=0
    for row in table.itertuples(index=False,name=None):
        try:d=dt.datetime.strptime(str(row[0]).strip(),"%d %b %Y").date()
        except ValueError:continue
        if d<dt.date(2024,7,23) or d>=dt.datetime.now(dt.timezone.utc).date():continue
        cells=[str(x).strip() for x in row[1:-1]]
        if all(x in ("","-","–","—") for x in cells):
            holiday+=1;continue
        def num(s):
            s=str(s).strip().replace(",","")
            if s.startswith("(") and s.endswith(")"):s="-"+s[1:-1]
            v=float(s)
            if not math.isfinite(v):raise ValueError("nonfinite")
            return v
        total=num(row[-1])
        vals=[num(x) for x in cells if x not in ("","-","–","—")]
        if abs(sum(vals)-total)>.1*(len(vals)+1):raise ValueError("row total mismatch")
        rows.append((d,total))
    if len(rows)<100:raise ValueError("insufficient history")
    f=pd.DataFrame(rows,columns=["date","flow_usdm"]).sort_values("date")
    if f.date.duplicated().any():raise ValueError("duplicate date")
    f["available_at"]=pd.to_datetime(f.date,utc=True).dt.as_unit("ns")+pd.Timedelta(days=3)
    f.to_csv(ROOT/"v6_etf_raw.csv",index=False)
    return f,{"source":URL,"source_sha256":hashlib.sha256(raw).hexdigest(),"rows":len(f),"first":str(f.date.min()),"last":str(f.date.max()),"all_blank_rows_excluded":holiday,"availability":"date+3 days UTC; assumed, not independently verified"}

def compare(f):
    price=ROOT/"Upbit_ETHKRW_1h.csv"
    d,x=features(price)
    f=f.set_index("available_at").sort_index()
    # Five observed trading sessions. Gaps >5 calendar days invalidate window.
    valid=f.index.to_series().diff().dt.days.le(5).rolling(4).sum().eq(4)
    f["flow_1"]=np.arcsinh(f.flow_usdm/100)
    f["flow_5"]=np.arcsinh(f.flow_usdm.rolling(5).sum()/100).where(valid)
    a=pd.merge_asof(x.sort_index(),f[["flow_1","flow_5"]].dropna(),left_index=True,right_index=True,direction="backward",tolerance=pd.Timedelta(days=5)).dropna()
    d=d.asfreq("4h")
    report={"status":"exploratory_not_promoted","price_sha256":hashlib.sha256(price.read_bytes()).hexdigest(),"aligned":len(a),"horizons":{}}
    for k in (1,2,3,6,12,15,18,42):
        y=np.log(pd.DataFrame({"low":d.low.shift(-1).rolling(k).min().shift(1-k),"high":d.high.shift(-1).rolling(k).max().shift(1-k),"terminal":d.close.shift(-k)}).div(d.close,axis=0))
        r=a.join(y).dropna();r=r[(r.index.asi8//(14400*10**9))%k==0]
        ends=r.index+pd.Timedelta(hours=4*k)
        X=r.iloc[:,:8].to_numpy();Y=r.iloc[:,8:].to_numpy()
        errors=[];direction=[];years={}
        for year in sorted(set(r.index.year)):
            tr=ends<pd.Timestamp(year=year,month=1,day=1,tz="UTC");te=r.index.year==year
            if tr.sum()<30:continue
            preds=[]
            for n in (6,8):
                sc=StandardScaler().fit(X[tr,:n])
                nn=NearestNeighbors(n_neighbors=30).fit(sc.transform(X[tr,:n])).kneighbors(sc.transform(X[te,:n]),return_distance=False)
                preds.append(np.median(Y[tr][nn],axis=1))
            pred=np.stack(preds,axis=1)
            errors.append(np.abs(pred-Y[te,None,:])*100)
            direction.append((pred[:,:,2]>0)==(Y[te,None,2]>0))
            years[str(year)]={"train_n":int(tr.sum()),"test_n":int(te.sum())}
        if not errors:report["horizons"][str(k*4)]={"n":0};continue
        e=np.concatenate(errors);mae=e.mean(axis=0)
        report["horizons"][str(k*4)]={"n":len(e),"mae":mae.tolist(),"p90":np.quantile(e,.9,axis=0).tolist(),"direction_accuracy":np.concatenate(direction).mean(axis=0).tolist(),"extrema_improvement_pct":float(100*(1-mae[1,:2].mean()/mae[0,:2].mean())),"years":years}
    return report
if __name__=="__main__":
    ROOT.mkdir(exist_ok=True)
    out={"generated_at":dt.datetime.now(dt.timezone.utc).isoformat(),"status":"started"}
    try:
        f,meta=collect();out["collection"]=meta
        out["comparison"]=compare(f);out["status"]="exploratory_complete"
    except Exception as e:
        out.update(status="error",error=type(e).__name__,detail=str(e)[:250])
        raise
    finally:
        (ROOT/"v6_etf_report.json").write_text(json.dumps(out,indent=2,allow_nan=False)+"\n")
