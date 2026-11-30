"""Frozen V6 168h shadow candidate. Never submits orders."""
import argparse, base64, hashlib, io, json, zlib
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler
from sklearn.neighbors import NearestNeighbors

ROOT=Path(__file__).resolve().parent/"eth_data"
TRAIN_SHA="1719c79c609d47484f7f2f2d7fd71d2002526ab29412d9e0f2d8f4781070d648"
BASE=["r6","r18","vol18","hi18","lo18","volume"]
SETS=[BASE,BASE+["flow1","flow5"],BASE+["cvd_int","oi_int"]]
FEATURES=BASE+["flow1","flow5","cvd_int","oi_int"]
MODEL="v6_frozen_168_ensemble_20261130"
def load_training():
    raw=zlib.decompress(base64.b64decode("".join((ROOT/"v6_frozen_training_168.csv.zlib.b64").read_text().split()),validate=True))
    if hashlib.sha256(raw).hexdigest()!=TRAIN_SHA:raise ValueError("frozen training hash mismatch")
    f=pd.read_csv(io.BytesIO(raw))
    if list(f.columns)!=["origin"]+FEATURES+["low","high","terminal"] or len(f)!=64:raise ValueError("frozen training schema")
    t=pd.to_datetime(f.origin,utc=True)
    if t.duplicated().any() or not t.is_monotonic_increasing or ((t+pd.Timedelta(hours=168))>=pd.Timestamp("2026-01-01",tz="UTC")).any():raise ValueError("training time boundary")
    if not np.isfinite(f[FEATURES+["low","high","terminal"]]).all().all():raise ValueError("nonfinite training")
    return f
def predict(features):
    f=load_training()
    if set(features)!=set(FEATURES):raise ValueError("feature schema")
    q=pd.DataFrame([features],columns=FEATURES,dtype=float)
    if not np.isfinite(q).all().all():raise ValueError("nonfinite feature")
    votes=[]
    for cols in SETS:
        x=f[cols].to_numpy();sc=StandardScaler().fit(x)
        ids=NearestNeighbors(n_neighbors=30).fit(sc.transform(x)).kneighbors(sc.transform(q[cols].to_numpy()),return_distance=False)[0]
        votes.append(int((f.terminal.to_numpy()[ids]>0).sum()))
    # Exact integer comparison: avoids numerical tie ambiguity.
    total=sum(votes)+3
    return {"model":MODEL,"train_sha256":TRAIN_SHA,"training_n":64,"neighbor_n":30,
            "components":dict(zip(("price","etf","divergence"),[(v+1)/32 for v in votes])),
            "up_frequency":total/96,"side":"long" if total>48 else "short" if total<48 else "cash",
            "status":"shadow_only_no_orders"}
def self_test():
    fixture={"r6":-.0389121059285884,"r18":.01397402651852353,"vol18":.010619623462868894,"hi18":-.0389121059285884,"lo18":.0069626042807193755,"volume":-.024744897821474342,"flow1":1.2906354945648029,"flow5":1.9057881176986833,"cvd_int":-.0020454733899320458,"oi_int":.0011888447820285843}
    result=predict(fixture)
    assert list(result["components"].values())==[.40625,.40625,.375]
    assert result["side"]=="short"
    return {"status":"passed","historical_fixture_not_prospective":True,"prediction":result}
if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--features",type=Path)
    a=p.parse_args()
    if a.self_test:out=self_test()
    elif a.features:out=predict(json.loads(a.features.read_text()))
    else:p.error("provide --self-test or --features")
    print(json.dumps(out,indent=2,allow_nan=False))
