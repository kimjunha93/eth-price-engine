"""Experimental paired evaluator. Requires numpy and scikit-learn.
Input rows must already be point-in-time aligned and targets validated.
Targets are log price ratios: low, high, terminal. One horizon per invocation.
"""
from datetime import datetime
import numpy as np
from sklearn.preprocessing import StandardScaler

def compare(rows, base_features, extra_features, k=30):
    def ts(s):
        t=datetime.fromisoformat(s.replace("Z","+00:00"))
        if t.tzinfo is None:
            raise ValueError("Timezone required")
        return t
    rows=sorted(rows,key=lambda r:ts(r["origin"]))
    origins=[ts(r["origin"]) for r in rows]
    ends=[ts(r["target_end"]) for r in rows]
    if len(set(origins))!=len(origins) or any(e<=o for o,e in zip(origins,ends)):
        raise ValueError("Invalid observation windows")
    y=np.asarray([r["target"] for r in rows],dtype=float)
    if y.shape!=(len(rows),3) or not np.isfinite(y).all():
        raise ValueError("Invalid targets")
    matrices=[np.asarray([[r[f] for f in fs] for r in rows],dtype=float)
              for fs in (base_features,base_features+extra_features)]
    if any(not np.isfinite(x).all() for x in matrices):
        raise ValueError("Missing or invalid features")
    results=[]
    last_end=None
    for i,o in enumerate(origins):
        if last_end is not None and o<last_end:
            continue
        cutoff=o.replace(month=1,day=1,hour=0,minute=0,second=0,microsecond=0)
        train=[]
        for j in range(i):
            if ends[j]>=cutoff:
                continue
            if not train or origins[j]>=ends[train[-1]]:
                train.append(j)
        if len(train)<k:
            continue
        predictions=[]
        for x in matrices:
            scaler=StandardScaler().fit(x[train])
            d=np.sum((scaler.transform(x[train])-scaler.transform(x[i:i+1]))**2,axis=1)
            near=np.asarray(train)[np.argsort(d,kind="stable")[:k]]
            predictions.append(np.median(y[near],axis=0))
        results.append({"origin":rows[i]["origin"],"train_n":len(train),
                        "base_error":np.abs(predictions[0]-y[i]).tolist(),
                        "extended_error":np.abs(predictions[1]-y[i]).tolist()})
        last_end=ends[i]
    if not results:
        return {"n":0,"status":"insufficient_data"}
    a=np.array([r["base_error"] for r in results])
    b=np.array([r["extended_error"] for r in results])
    return {"n":len(results),"base_mae_pct":(100*a.mean(axis=0)).tolist(),
            "extended_mae_pct":(100*b.mean(axis=0)).tolist(),
            "base_p90_pct":(100*np.quantile(a,.9,axis=0)).tolist(),
            "extended_p90_pct":(100*np.quantile(b,.9,axis=0)).tolist(),
            "rows":results,"status":"exploratory_not_promoted"}
