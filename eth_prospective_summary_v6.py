"""Aggregate prospective paper ledger; no predictions or orders."""
import datetime as dt
import hashlib, json, math, pathlib
from statistics import mean

ROOT=pathlib.Path("eth_data/v6_prospective")
MODELS=("ensemble","price","always_long","always_short","cash")
FIRST=dt.datetime(2026,12,3,tzinfo=dt.timezone.utc)
W=dt.timedelta(days=7)
H=dt.timedelta(hours=1)

def parse(s):return dt.datetime.fromisoformat(s.replace("Z","+00:00"))
def load(folder):
    return {p.stem:(p,json.loads(p.read_text())) for p in (ROOT/folder).glob("*.json")}
def aggregate():
    issues,receipts,skips,scores=[load(k) for k in ("issues","receipts","skips","scores")]
    now=dt.datetime.now(dt.timezone.utc)
    valid=[];rejected=[]
    for k,(p,s) in sorted(scores.items()):
        try:
            if k in skips or k not in issues or k not in receipts:raise ValueError("missing or skipped issue")
            ip,i=issues[k];_,r=receipts[k]
            a,e,x=[parse(i[t]) for t in ("anchor","entry","exit")]
            if a<FIRST or (a-FIRST)%W or e!=a+H or x!=e+W or now<x:raise ValueError("invalid window")
            if k!=a.strftime("%Y%m%dT%H%M%SZ") or any(s[t]!=i[t] for t in ("anchor","entry","exit")):raise ValueError("window mismatch")
            if not a<=parse(i["captured_at"])<e or not a<=parse(r["verified_at_server"])<e or parse(s["scored_at"])<x:raise ValueError("timing")
            if hashlib.sha256(ip.read_bytes()).hexdigest()!=r["file_sha256"]:raise ValueError("hash mismatch")
            for m in MODELS:
                o=s["outcomes"][m]; marks=o["equity_marks_base_cost"]; net=o["net_return"]["0.002"]
                if len(marks)!=169 or not all(math.isfinite(v) and v>=0 for v in marks) or marks[0]!=1 or abs(marks[-1]-1-net)>1e-9:raise ValueError("invalid equity marks")
                if 0 in marks and any(v!=0 for v in marks[marks.index(0):]):raise ValueError("depleted account recovered")
                if not math.isfinite(o["brier"]) or not 0<=o["brier"]<=1 or not isinstance(o["correct"],bool):raise ValueError("invalid classification")
            valid.append(s)
        except Exception as exc:rejected.append({"window":k,"reason":str(exc)})
    eligible=max(0,(now-FIRST)//W+1) if now>=FIRST else 0
    matured=max(0,(now-FIRST-H-W)//W+1) if now>=FIRST+H+W else 0
    out={"generated_at":now.isoformat(),"status":"insufficient_prospective_evidence","eligible_anchors":eligible,"matured_anchors":matured,"issued":len(issues),"receipts":len(receipts),"skipped":len(skips),"valid_completed":len(valid),"min_completed":30,"rejected_scores":rejected,"metrics":{},"limits":"Base-cost paper equity stops at zero on hourly close depletion; uncapped proxy and other cost sensitivities are mathematical returns, not liquidation simulation. Spot proxy; no real funding, margin, liquidation, execution or confidence interval validation. No model promotion."}
    for m in MODELS:
        if not valid:out["metrics"][m]=None;continue
        obs=[s["outcomes"][m] for s in valid];equity=peak=1.;dd=0.
        for o in obs:
            for mark in o["equity_marks_base_cost"]:
                q=equity*mark;peak=max(peak,q);dd=min(dd,q/peak-1)
            equity*=o["equity_marks_base_cost"][-1]
        trades=[o["net_return"]["0.002"] for o in obs if o["side"]]
        losses=-sum(v for v in trades if v<0)
        out["metrics"][m]={"net_compound_pct":100*(equity-1),"mdd_hourly_pct":100*dd,"trades":len(trades),"depleted_windows":sum(bool(o.get("paper_equity_depleted_base_cost",False)) for o in obs),"win_rate":sum(v>0 for v in trades)/len(trades) if trades else None,"profit_factor":sum(v for v in trades if v>0)/losses if losses else None,"mean_net_return":mean(o["net_return"]["0.002"] for o in obs),"direction_accuracy":mean(o["correct"] for o in obs) if m!="cash" else None,"brier":mean(o["brier"] for o in obs) if m!="cash" else None}
    if len(valid)>=30:out["status"]="minimum_count_reached_review_required"
    return out
if __name__=="__main__":
    print(json.dumps(aggregate(),indent=2,allow_nan=False))
