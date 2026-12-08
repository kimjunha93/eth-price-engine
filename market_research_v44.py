"""V4.4 research challenger. Frozen validation selection; never overwrites live forecast."""
import hashlib, json, math, statistics as st
from collections import defaultdict
from datetime import datetime, timedelta
from unittest.mock import patch
import market_engine_v43 as base
R=base.ROOT
VERSION="4.4-shadow"
# Preregistered rules for this retrospective experiment, not a claim of prospective accuracy.
DIRS=("score","trend","sma20","nearest_vote")
TARGETS=("local_log","local_atr","global_atr")
MIN=20
def digest(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":")).encode()).hexdigest()
def direction(score): return 1 if score>=3 else -1 if score<=-3 else 0
def data_fingerprint(s):
    return digest([(x.isoformat(),s.c[i],s.h[i],s.l[i]) for i,x in enumerate(s.dates[:s.end])])
def unit_tests():
    from types import SimpleNamespace
    s=SimpleNamespace(coin="BTC")
    raw=dict(coin="BTC",ticker_utc="2026-12-08T02:00:00+00:00",daily_utc="2026-12-07T00:00:00+00:00",current=100,close=100,score=-4,direction=-1,target=90,model="test",last_confirmed_peak=120,last_confirmed_low=80,wave_direction=-1,wave_start="2026-12-01T00:00:00+00:00",active_extreme=95,atr=5)
    ledger={}
    first=base.reconcile(s,raw,ledger,None)
    with patch.object(base,"monitor",return_value=[]):
        second=base.reconcile(s,dict(raw,target=88,current=99),ledger,None)
        assert second["forecast_id"]==first["forecast_id"] and second["target"]==90
        assert len(ledger["BTC"])==1
    with patch.object(base,"monitor",return_value=["target_reached"]):
        third=base.reconcile(s,dict(raw,current=89),ledger,None)
        assert third["target"] is None and third["status"]=="previous_target_retired"
    assert ledger["BTC"][0]["forecast"]["target"]==90
    assert ledger["BTC"][1]["outcome"]=="target_reached"
    assert base.sign(-1)==-1 and base.sign(0)==0 and base.sign(1)==1
    assert base.wilder([math.nan]+[10]*30)[-1]==10
    assert direction(3)==1 and direction(-3)==-1 and direction(2)==0
    return {"unchanged_input_preserves_id":True,"no_reason_preserves_target":True,"reached_target_not_reissued":True,"original_record_preserved":True,"wilder_constant":True,"threshold_boundaries":True}

class Research:
    def __init__(self,s):
        self.s=s; self.cache={}
        self.global_k={}
        for d in (-1,1):
            # One representative median normalized return per completed target wave.
            vals=[]
            for g in s.groups.values():
                r=[abs(math.log(s.labels[i][1]["T"]/s.c[i]))/(s.atr[i]/s.c[i]) for i in g if base.sign(s.labels[i][1]["T"]-s.c[i])==d]
                if r: vals.append(st.median(r))
            self.global_k[d]=vals
    def neighbors(self,i):
        if i in self.cache: return self.cache[i]
        s=self.s; x=s.scaled[i]; state=s.f[i]["state"]; out=[]
        for j,g in s.groups.items():
            # One nearest observation per completed target extreme.
            eligible=[k for k in g if s.f[k]["state"]==state]
            if not eligible: continue
            k=min(eligible,key=lambda k:(sum((a-b)**2 for a,b in zip(x,s.scaled[k])),k))
            distance=sum((a-b)**2 for a,b in zip(x,s.scaled[k]))
            w=s.labels[k][1]; r=math.log(w["T"]/s.c[k])
            out.append((distance,k,j,r,abs(r)/(s.atr[k]/s.c[k])))
        out.sort(key=lambda z:(z[0],z[1],z[2]))
        self.cache[i]=out
        return out
    def forecast(self,i,dm,tm,Q=None):
        s=self.s; P=s.c[i]; Q=P if Q is None else Q
        near=self.neighbors(i)
        first=near[:30]
        vote=sum(base.sign(z[3]) for z in first)
        d={"score":direction(s.f[i]["score"]),"trend":s.f[i]["state"],"sma20":base.sign(P-s.m20[i]),"nearest_vote":base.sign(vote) if len(first)>=MIN else 0}[dm]
        T=None; count=0
        # Choose direction-matching neighbors from the fixed ranked library, up to 30.
        # This is a challenger to V4.3, not a silent modification of that model.
        selected=[z for z in near if base.sign(z[3])==d][:30] if d else []
        if d and tm=="local_log" and len(selected)>=MIN:
            T=P*math.exp(st.median(z[3] for z in selected)); count=len(selected)
        elif d and tm=="local_atr" and len(selected)>=MIN:
            T=P*math.exp(d*st.median(z[4] for z in selected)*s.atr[i]/P); count=len(selected)
        elif d and tm=="global_atr" and len(self.global_k[d])>=MIN:
            T=P*math.exp(d*st.median(self.global_k[d])*s.atr[i]/P); count=len(self.global_k[d])
        if T is not None and d*(T-Q)<=0: T=None
        return dict(direction=d,target=T,count=count,direction_model=dm,target_model=tm)
    def split_rows(self,begin,end):
        s=self.s; groups=defaultdict(list)
        for i,(j,w) in s.labels.items():
            if begin<=i<end and w["start"]>=begin and w["confirm"]<end and base.sign(w["T"]-s.c[i]):
                groups[j].append(i)
        return groups
    def metrics(self,groups,fn):
        s=self.s; total=len(groups); rows=0; acc=coverage=target_coverage=loss=baseline_loss=hit=0.; errors=[]; dir_n=target_n=correct=hits=0
        if not total: return None
        for g in groups.values():
            weight=1/len(g)/total
            for i in g:
                w=s.labels[i][1]; P=s.c[i]; T=w["T"]; actual=base.sign(T-P); p=fn(i); d=p["direction"]; pred=p["target"]; rows+=1
                # Abstention scores zero on all-wave direction accuracy, never disappears from denominator.
                acc+=weight*(d==actual); coverage+=weight*(d!=0)
                dir_n+=int(d!=0); correct+=int(d==actual)
                bl=abs(math.log(P/T)); baseline_loss+=weight*bl
                # Missing target scored as no-change baseline, plus coverage reported explicitly.
                loss+=weight*(abs(math.log(pred/T)) if pred is not None else bl)
                if pred is not None:
                    target_coverage+=weight; target_n+=1; errors.append(abs(pred/T-1))
                    # Compare reach only up to first future extreme, not later opposite swing.
                    reached=(max(s.h[i+1:w["ext"]+1])>=pred if d==1 else min(s.l[i+1:w["ext"]+1])<=pred)
                    hit+=weight*reached; hits+=int(reached)
        return dict(waves=total,days=rows,all_wave_direction_accuracy=acc,wave_direction_coverage=coverage,wave_target_coverage=target_coverage,wave_log_error=loss,no_change_log_error=baseline_loss,wave_target_hit_rate_all=hit,day_direction_accuracy_conditional=correct/dir_n if dir_n else None,day_mape_conditional=st.mean(errors) if errors else None,day_hit_rate_conditional=hits/target_n if target_n else None)
    def select(self):
        s=self.s; val=self.split_rows(s.a,s.b); test=self.split_rows(s.b,s.end)
        candidates={}
        for dm in DIRS:
            for tm in TARGETS:
                key=dm+"/"+tm
                candidates[key]=self.metrics(val,lambda i,dm=dm,tm=tm:self.forecast(i,dm,tm))
        incumbent=self.metrics(val,lambda i:s.forecast(i))
        # Joint criterion: direction accuracy with abstentions counted and improvement in
        # absolute log error relative to the no-change baseline; equal weights, fixed tie-break.
        def utility(m):
            return m["all_wave_direction_accuracy"]-(m["wave_log_error"]/max(m["no_change_log_error"],1e-12))
        ranked=sorted(candidates,key=lambda k:(-utility(candidates[k]),k))
        chosen=ranked[0]; dm,tm=chosen.split("/")
        v=candidates[chosen]; t=self.metrics(test,lambda i:self.forecast(i,dm,tm))
        oldt=self.metrics(test,lambda i:s.forecast(i))
        pred=self.forecast(s.n-1,dm,tm)
        assert pred==self.forecast(s.n-1,dm,tm)
        return dict(selected=chosen,validation_candidates=candidates,incumbent_validation=incumbent,selected_validation=v,selected_retrospective=t,incumbent_retrospective=oldt,validation_utility_improvement=utility(v)-utility(incumbent),historical_test_is_not_new_blind_data=True,selection_criterion="all-wave direction accuracy minus log error/no-change log error",promoted=False,reason="Require independent forward observations; prior historical test results already inspected")

def update_shadow(s,research,report,ledger,raw):
    ev=ledger.setdefault(s.coin,[])
    dm,tm=report["selected"].split("/")
    i=s.n-1; Q=raw["current"]
    p=research.forecast(i,dm,tm,Q)
    # One shadow prediction per confirmed day, immutable and never used as trading output.
    day=s.dates[i].isoformat()
    if not any(x["event"]=="issued" and x["daily_utc"]==day for x in ev):
        record=dict(event="issued",daily_utc=day,issued_utc=raw["ticker_utc"],current=Q,close=s.c[i],version=VERSION,**p)
        record["id"]=digest(record)[:24]; ev.append(record)
    resolved={x["id"] for x in ev if x["event"]=="resolved"}
    for x in list(ev):
        if x["event"]!="issued" or x["id"] in resolved: continue
        since=base.dt(x["issued_utc"])
        waves=[w for w in s.waves if s.dates[w["ext"]]+base.DAY>since]
        if not waves: continue
        w=waves[0]; ex=s.dates[w["ext"]]; confirmed=s.dates[w["confirm"]]+base.DAY
        if ex<since:
            ev.append(dict(event="resolved",id=x["id"],status="intraday_order_unknown",extreme_utc=ex.isoformat(),confirmed_utc=confirmed.isoformat()))
            continue
        T=w["T"]; actual=base.sign(T-x["current"]); d=x["direction"]; pred=x["target"]
        ev.append(dict(event="resolved",id=x["id"],status="resolved",extreme_utc=ex.isoformat(),confirmed_utc=confirmed.isoformat(),actual=T,direction_correct=d==actual,log_error=abs(math.log(pred/T)) if pred is not None else abs(math.log(x["current"]/T)),baseline_log_error=abs(math.log(x["current"]/T))))
    # Count independent future extrema, not repeated daily records.
    done=[x for x in ev if x["event"]=="resolved" and x["status"]=="resolved"]
    distinct={x["extreme_utc"] for x in done}
    return dict(latest=p,independent_resolved_extrema=len(distinct),minimum_forward_extrema=20,eligible_for_review=len(distinct)>=20,automatic_promotion=False)

def main():
    now=datetime.now(base.UTC); tests=unit_tests()
    out=base.read(R/"latest_analysis.json")
    path=R/"shadow_history_v44.json"; ledger=base.read(path) if path.exists() else {}
    reportpath=R/"research_v44.json"; old=base.read(reportpath) if reportpath.exists() else {}
    result={}
    for coin in base.COINS:
        s=base.Series(coin,now); research=Research(s); fp=data_fingerprint(s)
        # Frozen data hash prevents silent historical revisions.
        if coin in old:
            if old[coin]["baseline_hash"]!=fp: raise ValueError("Frozen historical data revised: "+coin)
            report=old[coin]["research"]
        else: report=research.select()
        forward=update_shadow(s,research,report,ledger,out[coin])
        result[coin]=dict(baseline_hash=fp,research=report,forward=forward,tests=tests,live_forecast_id=out[coin].get("forecast_id"),live_forecast_unchanged=True)
    base.write(path,ledger); base.write(reportpath,result)
    print(json.dumps({c:{"selected":v["research"]["selected"],"validation":v["research"]["selected_validation"],"retrospective":v["research"]["selected_retrospective"],"forward":v["forward"]} for c,v in result.items()},indent=2))
if __name__=="__main__": main()
