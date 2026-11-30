"""Prospective paper-only weekly ledger; no exchange credentials or orders."""
import argparse, base64, datetime as dt, email.utils, hashlib, json, math, os, pathlib, subprocess, urllib.parse
import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler
from sklearn.neighbors import NearestNeighbors
from eth_alternative_v6 import fetch
from eth_backfill_v6 import get
from eth_etf_compare_v6 import collect as etf_collect
from eth_frozen_v6 import predict, load_training, BASE, MODEL

UTC=dt.timezone.utc
H=dt.timedelta(hours=1)
W=168*H
FIRST=dt.datetime(2026,12,3,tzinfo=UTC)
ROOT=pathlib.Path("eth_data/v6_prospective")
BRANCH="research/v6-flow"
def now():return dt.datetime.now(UTC)
def stamp(t):return t.strftime("%Y%m%dT%H%M%SZ")
def parse(s):return dt.datetime.fromisoformat(s.replace("Z","+00:00"))
def encode(x):return (json.dumps(x,sort_keys=True,indent=2,allow_nan=False)+"\n").encode()
def digest(x):return hashlib.sha256(encode(x)).hexdigest()
def write_new(p,x):
    p.parent.mkdir(parents=True,exist_ok=True)
    with p.open("xb") as f:f.write(encode(x))
def git(*args):
    subprocess.run(["git",*args],check=True)
def publish(p):
    git("add","-f",str(p))
    git("commit","-m","V6 paper ledger "+p.name)
    for attempt in range(3):
        try:
            git("fetch","origin",BRANCH)
            git("rebase","origin/"+BRANCH)
            git("push","origin","HEAD:"+BRANCH)
            return
        except subprocess.CalledProcessError:
            if attempt==2:raise
def remote_receipt(p):
    import urllib.request
    url="https://api.github.com/repos/"+os.environ["GITHUB_REPOSITORY"]+"/contents/"+str(p)+"?"+urllib.parse.urlencode({"ref":BRANCH})
    req=urllib.request.Request(url,headers={"Authorization":"Bearer "+os.environ["GH_TOKEN"],"Accept":"application/vnd.github+json","User-Agent":"ETH-shadow/6"})
    with urllib.request.urlopen(req,timeout=20) as r:
        server=email.utils.parsedate_to_datetime(r.headers["Date"])
        obj=json.load(r)
    if base64.b64decode(obj["content"])!=p.read_bytes():raise ValueError("remote content mismatch")
    return {"verified_at_server":server.isoformat(),"blob_sha":obj["sha"],"file_sha256":hashlib.sha256(p.read_bytes()).hexdigest()}
def candles(a,b):
    n=int((b-a)/H)
    if not 1<=n<=200 or b>now():raise ValueError("candle boundary")
    q=urllib.parse.urlencode({"market":"KRW-ETH","count":n,"to":b.strftime("%Y-%m-%dT%H:%M:%SZ")})
    raw=json.loads(fetch("https://api.upbit.com/v1/candles/minutes/60?"+q))
    rows=[]
    for r in raw:
        t=parse(r["candle_date_time_utc"]+"+00:00")
        if a<=t<b:
            v=[float(r[k]) for k in ("opening_price","high_price","low_price","trade_price","candle_acc_trade_volume")]
            if not all(math.isfinite(x) and x>0 for x in v) or v[1]<max(v[0],v[2],v[3]) or v[2]>min(v[0],v[1],v[3]):raise ValueError("OHLCV")
            rows.append([t.isoformat(),*v])
    rows.sort()
    if [parse(r[0]) for r in rows]!=[a+i*H for i in range(n)]:raise ValueError("missing or duplicate hourly candles")
    return rows
def make_features(anchor):
    price=candles(anchor-76*H,anchor)
    v=np.array([r[1:] for r in price],float).reshape(19,4,5)
    c=np.log(v[:,-1,3]);volume=v[:,:,4].sum(axis=1)
    f=dict(zip(BASE,[c[-1]-c[-7],c[-1]-c[0],np.diff(c).std(ddof=1),c[-1]-c[-18:].max(),c[-1]-c[-18:].min(),np.log(volume[-6:].mean()/volume[-18:].mean())]))
    end=int(anchor.timestamp())-3600
    oi,more=get("open-interest",end-25*3600,end)
    cvd,more2=get("cvd",end-24*3600,end)
    if more or more2 or set(oi)!=set(range(end-25*3600,end,3600)) or set(cvd)!=set(range(end-24*3600,end,3600)):raise ValueError("incomplete futures buckets")
    oi_vals=[oi[t][0] for t in sorted(oi)]
    if min(oi_vals)<=0:raise ValueError("invalid OI")
    buy,sell=np.array([cvd[t] for t in sorted(cvd)]).sum(axis=0)
    if buy+sell<=0:raise ValueError("no flow volume")
    f["cvd_int"]=f["r6"]*(buy-sell)/(buy+sell)
    f["oi_int"]=f["r6"]*math.log(oi_vals[-1]/oi_vals[0])
    etf,meta=etf_collect()
    e=etf[etf.available_at<=pd.Timestamp(anchor)].tail(5)
    if len(e)!=5 or (pd.Timestamp(anchor)-e.available_at.iloc[-1])>pd.Timedelta(days=5) or e.available_at.diff().dropna().gt(pd.Timedelta(days=5)).any():raise ValueError("stale ETF")
    f["flow1"]=math.asinh(float(e.flow_usdm.iloc[-1])/100)
    f["flow5"]=math.asinh(float(e.flow_usdm.sum())/100)
    evidence={"upbit":price,"oi":[[t,*oi[t]] for t in sorted(oi)],"cvd":[[t,*cvd[t]] for t in sorted(cvd)],"etf":[[str(r.date),float(r.flow_usdm)] for r in e.itertuples()],"etf_source_sha256":meta["source_sha256"]}
    f={k:float(x) for k,x in f.items()}
    return f,evidence
def inference(anchor):
    f,evidence=make_features(anchor)
    p=predict(f)
    tr=load_training();x=tr[BASE].to_numpy();s=StandardScaler().fit(x)
    ids=NearestNeighbors(n_neighbors=30).fit(s.transform(x)).kneighbors(s.transform([[f[k] for k in BASE]]),return_distance=False)[0]
    med=np.median(tr[["low","high","terminal"]].to_numpy()[ids],axis=0)
    return {"model":MODEL,"anchor":anchor.isoformat(),"entry":(anchor+H).isoformat(),"exit":(anchor+H+W).isoformat(),"captured_at":now().isoformat(),"features":f,"evidence":evidence,"evidence_sha256":digest(evidence),"prediction":p,"base_price":evidence["upbit"][-1][4],"base_log_targets":med.tolist(),"no_orders":True}
def score(record,receipt):
    anchor=parse(record["anchor"]);entry=parse(record["entry"]);exit=parse(record["exit"])
    if parse(receipt["verified_at_server"])>=entry or parse(record["captured_at"])>=entry:raise ValueError("late issue")
    rows=candles(anchor,exit)
    path=rows[1:];p0=path[0][1];p1=path[-1][4];ret=p1/p0-1
    result={"anchor":record["anchor"],"entry":record["entry"],"exit":record["exit"],"scored_at":now().isoformat(),"price_rows_sha256":digest(rows),"entry_price":p0,"exit_price":p1,"actual_up":ret>0,"outcomes":{}}
    pred=record["prediction"];base=pred["components"]["price"]
    models={"ensemble":pred["up_frequency"],"price":base,"always_long":1.,"always_short":0.,"cash":.5}
    for name,prob in models.items():
        side=int(prob>.5)-int(prob<.5)
        net={str(cost):side*ret-(cost/2)*(1+p1/p0) if side else 0. for cost in (.001,.002,.004)}
        marked=[1.]+[1+side*(r[4]/p0-1)-.001 if side else 1. for r in path]
        marked[-1]=1+net["0.002"]
        # Preserve the uncapped mathematical proxy, but a depleted paper account cannot recover.
        raw_net=net.copy()
        depleted=False
        for j in range(1,len(marked)):
            if marked[j]<=0:depleted=True
            if depleted:marked[j]=0.
        if depleted:net["0.002"]=-1.
        m=np.array(marked);dd=float(np.min(m/np.maximum.accumulate(m)-1))
        result["outcomes"][name]={"side":side,"frequency":prob,"correct":(prob>.5)==(ret>0),"brier":(prob-float(ret>0))**2,"net_return":net,"uncapped_proxy_net_return":raw_net,"paper_equity_depleted_base_cost":depleted,"window_mdd_hourly":dd,"equity_marks_base_cost":marked}
    h=rows[:168];actual=np.log(np.array([min(r[3] for r in h),max(r[2] for r in h),h[-1][4]])/record["base_price"])
    result["anchor_range_log_error_pct"]=(100*np.abs(actual-np.array(record["base_log_targets"]))).tolist()
    return result
def run(dry):
    t=now()
    if dry:
        a=t.replace(hour=(t.hour//4)*4,minute=0,second=0,microsecond=0)
        r=inference(a);print(json.dumps({"status":"dry_run_passed_not_prospective","anchor":r["anchor"],"features":r["features"],"prediction":r["prediction"],"evidence_sha256":r["evidence_sha256"]}));return
    if t<FIRST:return
    latest=FIRST+((t-FIRST)//W)*W
    # Issue before scoring older windows; missed issue stays missed.
    a=latest
    p=ROOT/"issues"/(stamp(a)+".json");receipt=ROOT/"receipts"/p.name
    if now()<a+H and not p.exists():
        r=inference(a)
        if now()>=a+H:raise ValueError("deadline passed")
        write_new(p,r);publish(p)
    if p.exists() and not receipt.exists() and now()<a+H:
        r=remote_receipt(p)
        if parse(r["verified_at_server"])>=a+H:raise ValueError("late remote verification")
        write_new(receipt,r);publish(receipt)
    a=FIRST
    while a<=latest:
        p=ROOT/"issues"/(stamp(a)+".json");receipt=ROOT/"receipts"/p.name
        skip=ROOT/"skips"/p.name;out=ROOT/"scores"/p.name
        if now()>=a+H and not skip.exists() and (not p.exists() or not receipt.exists()):
            write_new(skip,{"anchor":a.isoformat(),"status":"missed_or_no_timely_receipt","recorded_at":now().isoformat()});publish(skip)
        if now()>=a+H+W and p.exists() and receipt.exists() and not out.exists() and not skip.exists():
            rc=json.loads(receipt.read_text())
            if hashlib.sha256(p.read_bytes()).hexdigest()!=rc["file_sha256"]:raise ValueError("record hash mismatch")
            write_new(out,score(json.loads(p.read_text()),rc));publish(out)
        a+=W
if __name__=="__main__":
    arg=argparse.ArgumentParser();arg.add_argument("--dry-run",action="store_true");run(arg.parse_args().dry_run)
