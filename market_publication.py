"""Publication contract. Research forecasts are never promoted by model iteration."""
import hashlib, json, math, statistics as st
from datetime import datetime
from pathlib import Path
import market_engine_v43 as b
import market_research_v44 as r
ROOT=b.ROOT
POLICY="publication-lock-1"
# Conservative release criteria, fixed before prospective evaluation.
MIN_WAVES=20
MIN_COVERAGE=.70
MIN_HIT=.50
APPROVAL_PATH=Path("forecast_approval.json")
def hash_obj(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":")).encode()).hexdigest()
def code_hash():
    return hash_obj({p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in ("market_engine_v43.py","market_research_v44.py")})
def track(s,raw,report,history,fingerprint):
    events=history.setdefault(s.coin,[])
    day=raw["daily_utc"]
    model=report["research"]["selected"]
    key=hash_obj([fingerprint,model,report["baseline_hash"]])
    if not any(x["event"]=="issued" and x["day"]==day and x["key"]==key for x in events):
        dm,tm=model.split("/")
        i=s.n-1
        q=raw["current"]
        challenger=r.Research(s).forecast(i,dm,tm,q)
        incumbent=s.forecast(i,q)
        rec=dict(event="issued",day=day,at=raw["ticker_utc"],Q=q,key=key,model=model,challenger=challenger,incumbent=incumbent,trend=s.f[i]["state"],sma=b.sign(s.c[i]-s.m20[i]))
        rec["id"]=hash_obj(rec)[:24]; events.append(rec)
    resolved={e["id"] for e in events if e["event"]=="resolved"}
    for x in list(events):
        if x["event"]!="issued" or x["id"] in resolved: continue
        since=b.dt(x["at"])
        # If first future extreme may have happened earlier on issue day,
        # record ambiguity; never choose a later convenient outcome.
        waves=[w for w in s.waves if s.dates[w["ext"]]+b.DAY>since]
        if not waves: continue
        w=waves[0]; ex=s.dates[w["ext"]]
        ev=dict(event="resolved",id=x["id"],extreme=ex.isoformat(),confirmed=(s.dates[w["confirm"]]+b.DAY).isoformat(),status="ambiguous" if ex<since else "resolved")
        if ex>=since:
            ev["T"]=w["T"]
            actual=b.sign(w["T"]-x["Q"])
            ev["actual_direction"]=actual
            for name in ("challenger","incumbent"):
                p=x[name]; d=p["direction"]; T=p["target"]
                ev[name]=dict(correct=d==actual and d!=0,covered=T is not None,log_error=abs(math.log((T if T is not None else x["Q"])/w["T"])),hit=T is not None and actual==d and d*(w["T"]-T)>=0)
            ev["no_change_error"]=abs(math.log(x["Q"]/w["T"]))
            ev["trend_correct"]=x["trend"]==actual
            ev["sma_correct"]=x["sma"]==actual
            ev["always_up_correct"]=actual==1
            ev["always_down_correct"]=actual==-1
        events.append(ev)
    # Independent extrema: earliest issued prediction per realized turning point.
    issued={x["id"]:x for x in events if x["event"]=="issued" and x["key"]==key}
    seen={}
    for e in sorted((x for x in events if x["event"]=="resolved" and x["status"]=="resolved" and x["id"] in issued),key=lambda x:(issued[x["id"]]["at"],x["id"])):
        seen.setdefault(e["extreme"],e)
    a=list(seen.values())
    def avg(xs): return st.mean(xs) if xs else None
    m=dict(independent_extrema=len(a),coverage=avg([v["challenger"]["covered"] for v in a]),accuracy=avg([v["challenger"]["correct"] for v in a]),hit_rate_all=avg([v["challenger"]["hit"] for v in a]),log_error=avg([v["challenger"]["log_error"] for v in a]),incumbent_accuracy=avg([v["incumbent"]["correct"] for v in a]),incumbent_log_error=avg([v["incumbent"]["log_error"] for v in a]),no_change_log_error=avg([v["no_change_error"] for v in a]),best_naive_direction=max((avg([v[k] for v in a]) for k in ("trend_correct","sma_correct","always_up_correct","always_down_correct")),default=None) if a else None)
    return key,m
def qualified(m):
    return (m["independent_extrema"]>=MIN_WAVES and m["coverage"]>=MIN_COVERAGE and m["hit_rate_all"]>=MIN_HIT and m["accuracy"]>max(m["best_naive_direction"],m["incumbent_accuracy"]) and m["log_error"]<min(m["no_change_log_error"],m["incumbent_log_error"]))
def release_allowed(key,m,approval):
    return qualified(m) and approval.get("model_key")==key and approval.get("approved") is True
def project(raw,key,m,approval):
    eligible=release_allowed(key,m,approval)
    return dict(coin=raw["coin"],policy=POLICY,daily_utc=raw["daily_utc"],ticker_utc=raw["ticker_utc"],current=raw["current"],close=raw["close"],score=raw["score"],direction=raw["direction"],direction_status="provisional_fixed_score",target=None,target_status="withheld_unvalidated",reason="No prospectively qualified and explicitly approved model",model_key=key,eligible_for_approval=qualified(m),approval_present=bool(approval),release_eligible=eligible)
def tests():
    m=dict(independent_extrema=0,coverage=None,hit_rate_all=None,accuracy=None,best_naive_direction=None,incumbent_accuracy=None,log_error=None,no_change_log_error=None,incumbent_log_error=None)
    raw=dict(coin="ETH",daily_utc="2026-12-07T00:00:00+00:00",ticker_utc="2026-12-08T02:00:00+00:00",current=1933000,close=1956000,score=-8,direction=-1,target=1493652)
    x=project(raw,"a",m,{})
    y=project(dict(raw,target=1810000),"a",m,{})
    assert x==y and x["target"] is None
    assert not release_allowed("a",m,{"model_key":"a","approved":True})
    good=dict(independent_extrema=20,coverage=.8,hit_rate_all=.6,accuracy=.7,best_naive_direction=.55,incumbent_accuracy=.6,log_error=.08,no_change_log_error=.1,incumbent_log_error=.12)
    assert qualified(good) and not release_allowed("a",good,{})
    assert not release_allowed("a",good,{"model_key":"b","approved":True})
    assert release_allowed("a",good,{"model_key":"a","approved":True})
    assert not qualified(dict(good,hit_rate_all=.49))
    return dict(research_target_cannot_leak=True,approval_alone_insufficient=True,wrong_model_hash_blocked=True,quality_gate_tested=True)
def main():
    now=datetime.now(b.UTC)
    checks=tests()
    rawpath=ROOT/"latest_analysis.json"; raw=b.read(rawpath)
    reports=b.read(ROOT/"research_v44.json")
    hpath=ROOT/"prospective_comparison.json"; history=b.read(hpath) if hpath.exists() else {}
    ledgerpath=ROOT/"public_forecast_ledger.json"; ledger=b.read(ledgerpath) if ledgerpath.exists() else {}
    approvals=b.read(APPROVAL_PATH) if APPROVAL_PATH.exists() else {}
    fp=code_hash(); public={}; quality={}
    for c in b.COINS:
        s=b.Series(c,now); rr=raw[c]
        key,m=track(s,rr,reports[c],history,fp)
        approval=approvals.get(c,{})
        p=project(rr,key,m,approval)
        events=ledger.setdefault(c,[])
        if p["release_eligible"]:
            dm,tm=reports[c]["research"]["selected"].split("/")
            pred=r.Research(s).forecast(s.n-1,dm,tm,rr["current"])
            candidate=dict(rr,**{}) 
            candidate.update(pred)
            candidate["model"]=key
            # Approved model changes explicitly retire previous public forecasts.
            active=None
            for ev in events:
                if ev["event"]=="issued": active=ev["forecast"]
                elif ev["event"]=="closed" and active and ev["id"]==active["id"]: active=None
            if active and active["model"]!=key:
                events.append(dict(event="closed",id=active["id"],at=rr["ticker_utc"],reasons=["approved_model_change"],outcome="reevaluated",actual_transition_confirmed=False))
            q=b.reconcile(s,candidate,ledger,None)
            b.evaluate_issued(s,events)
            p.update(direction=q["direction"],direction_status="approved_model",target=q["target"],target_status=q["status"],reason=q.get("change_reasons",[]),forecast_id=q.get("forecast_id"),invalidation=q.get("invalidation"))
        else:
            # Revocation / failing gate cannot silently leave a public forecast active.
            active=None
            for ev in events:
                if ev["event"]=="issued": active=ev["forecast"]
                elif ev["event"]=="closed" and active and ev["id"]==active["id"]: active=None
            if active: events.append(dict(event="closed",id=active["id"],at=rr["ticker_utc"],reasons=["publication_gate_failed"],outcome="withdrawn",actual_transition_confirmed=False))
        public[c]=p; quality[c]=dict(key=key,metrics=m,qualified=qualified(m),approved=p["release_eligible"],tests=checks)
    b.write(ROOT/"research_operational_v43.json",raw)
    b.write(hpath,history); b.write(ledgerpath,ledger)
    b.write(ROOT/"publication_quality.json",quality)
    b.write(ROOT/"public_forecast.json",public)
    # Canonical output only: old clients reading latest_analysis also fail closed.
    b.write(rawpath,public)
    print(json.dumps(public,indent=2,allow_nan=False))
if __name__=="__main__": main()
