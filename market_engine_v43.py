"""Fixed daily wave engine V4.3. Research forecasts, not trading orders."""
import bisect, hashlib, json, math, statistics as st
from pathlib import Path
from datetime import datetime, timezone, timedelta
ROOT=Path("market-data-v42")
UTC=timezone.utc
DAY=timedelta(days=1)
VERSION="4.3-provisional"
ANCHOR=datetime(2026,12,7,tzinfo=UTC)
COINS=("BTC","ETH")
def sign(x): return int(x>0)-int(x<0)
def dt(x): return datetime.fromisoformat(x.replace("Z","+00:00")).replace(tzinfo=UTC)
def read(path): return json.loads(path.read_text())
def write(path,obj): path.write_text(json.dumps(obj,indent=2,allow_nan=False)+"\n")
def quantile(x,p):
    x=sorted(x); j=(len(x)-1)*p; k=int(j)
    return x[k]+(x[min(k+1,len(x)-1)]-x[k])*(j-k)
def wilder(x):
    out=[math.nan]*14+[st.mean(x[1:15])]
    for v in x[15:]: out.append((13*out[-1]+v)/14)
    return out

class Series:
    def __init__(self,coin,now):
        self.coin=coin
        a=read(ROOT/f"{coin}_days.json")
        self.dates=[dt(r["candle_date_time_utc"]) for r in a]
        self.c=C=[float(r["trade_price"]) for r in a]
        self.h=H=[float(r["high_price"]) for r in a]
        self.l=L=[float(r["low_price"]) for r in a]
        self.n=n=len(a)
        if n<1000 or any(y-x!=DAY for x,y in zip(self.dates,self.dates[1:])) or self.dates[-1]!=now.replace(hour=0,minute=0,second=0,microsecond=0)-DAY:
            raise ValueError("Missing or stale daily candles: "+coin)
        if any(not (0<l<=min(c,float(r["opening_price"]))<=max(c,float(r["opening_price"]))<=h and r["market"]=="KRW-"+coin) for l,c,h,r in zip(L,C,H,a)):
            raise ValueError("Invalid OHLC: "+coin)
        self.atr=A=wilder([math.nan]+[max(H[i]-L[i],abs(H[i]-C[i-1]),abs(L[i]-C[i-1])) for i in range(1,n)])
        ag=wilder([math.nan]+[max(C[i]-C[i-1],0) for i in range(1,n)])
        al=wilder([math.nan]+[max(C[i-1]-C[i],0) for i in range(1,n)])
        self.rsi=R=[math.nan]*14+[100-100/(1+ag[i]/al[i]) if al[i] else (100 if ag[i] else 50) for i in range(14,n)]
        def sma(k): return [math.nan]*(k-1)+[st.mean(C[i-k+1:i+1]) for i in range(k-1,n)]
        self.m20=M=sma(20); self.m50=N=sma(50); self.m100=sma(100); self.m200=B=sma(200)
        self.z=Z=[math.nan]*199
        for i in range(199,n):
            s=st.pstdev(C[i-199:i+1]); Z.append((C[i]-B[i])/s if s else math.nan)
        self.f={}; self.waves=[]
        direction=0; hi=lo=14; ext=None; start=None; peaks=[]; lows=[]
        for i in range(15,n):
            if not direction:
                if H[i]>H[hi]: hi=i
                if L[i]<L[lo]: lo=i
                up=C[i]>=L[lo]+2*A[lo] and C[i]>H[i-1]
                dn=C[i]<=H[hi]-2*A[hi] and C[i]<L[i-1]
                if up!=dn:
                    direction=1 if up else -1
                    (lows if up else peaks).append(lo if up else hi)
                    start=i; ext=None
            else:
                if ext is None or (H[i]>H[ext] if direction==1 else L[i]<L[ext]): ext=i
                turn=(C[i]<=H[ext]-2*A[ext] and C[i]<L[i-1]) if direction==1 else (C[i]>=L[ext]+2*A[ext] and C[i]>H[i-1])
                if turn:
                    self.waves.append(dict(direction=direction,start=start,confirm=i,ext=ext,T=H[ext] if direction==1 else L[ext]))
                    (peaks if direction==1 else lows).append(ext)
                    direction=-direction; start=i; ext=None
            if i<204 or min(len(peaks),len(lows))<2 or not direction: continue
            p,q=peaks[-1],lows[-1]
            s7=1 if H[p]>H[peaks[-2]] and L[q]>L[lows[-2]] else -1 if H[p]<H[peaks[-2]] and L[q]<L[lows[-2]] else 0
            x=[C[i]/H[p]-1,C[i]/L[q]-1,A[i]/C[i],R[i],Z[i],C[i]/M[i]-1,C[i]/N[i]-1,C[i]/B[i]-1,M[i]/M[i-5]-1,N[i]/N[i-10]-1]
            if not all(map(math.isfinite,x)): continue
            terms=[sign(M[i]-M[i-5]),sign(C[i]-M[i]),sign(N[i]-N[i-10]),sign(R[i]-50),sign(R[i]-R[i-5]),sign(Z[i]-Z[i-5]),2*s7,2*direction]
            self.f[i]=dict(x=x,state=direction,start=start,ext=ext,peak=p,low=q,terms=terms,score=sum(terms))
        # Label the first future extreme (strictly after observation), not a past extreme.
        ex=[w["ext"] for w in self.waves]
        assert all(x<y for x,y in zip(ex,ex[1:]))
        self.labels={}
        for i in self.f:
            j=bisect.bisect_right(ex,i)
            if j<len(ex): self.labels[i]=(j,self.waves[j])
        # Freeze chronological split at initial deployment date.
        base=bisect.bisect_right(self.dates,ANCHOR)
        if base<1000: raise ValueError("Insufficient baseline history")
        self.a=int(base*.6); self.b=int(base*.8); self.end=base
        # Only complete target waves wholly inside training; no cross-boundary labels.
        train={i:(j,w) for i,(j,w) in self.labels.items() if i<self.a and w["confirm"]<self.a}
        x=[self.f[i]["x"] for i in train]
        self.means=[st.mean(col) for col in zip(*x)]
        self.std=[st.pstdev(col) for col in zip(*x)]
        self.scaled={i:tuple((v-m)/s if s else 0.0 for v,m,s in zip(f["x"],self.means,self.std)) for i,f in self.f.items()}
        self.groups={}
        for i,(j,w) in train.items(): self.groups.setdefault(j,[]).append(i)
        self.coeff={-1:[],1:[]}; self.ratios={-1:[],1:[]}
        for group in self.groups.values():
            for d in (-1,1):
                valid=[i for i in group if sign(self.labels[i][1]["T"]-C[i])==d]
                if not valid: continue
                i=valid[0]; T=self.labels[i][1]["T"]
                self.coeff[d].append(abs(math.log(T/C[i]))/(A[i]/C[i]))
                eligible=[k for k in valid if self.f[k]["state"]==d and H[self.f[k]["peak"]]>L[self.f[k]["low"]]]
                if eligible:
                    k=eligible[0]; q=self.f[k]; h=H[q["peak"]]; l=L[q["low"]]
                    ratio=(T-l)/(h-l) if d==1 else (h-T)/(h-l)
                    if ratio>0: self.ratios[d].append(ratio)
        assert all(w["confirm"]<self.a for _,w in train.values())

    def forecast(self,i,Q=None):
        C=self.c; P=C[i]; Q=P if Q is None else Q
        f=self.f[i]; score=f["score"]; d=1 if score>=3 else -1 if score<=-3 else 0
        out=dict(direction=d,target=None,model=None,similar_count=0,atr_sample_count=len(self.coeff.get(d,[])),horizon_days=None)
        if not d: return out
        x=self.scaled[i]; nearest=[]
        for j,group in self.groups.items():
            best=None
            for k in group:
                if self.f[k]["state"]!=f["state"]: continue
                dist=sum((a-b)**2 for a,b in zip(x,self.scaled[k]))
                item=(dist,k,j)
                if best is None or item<best: best=item
            if best is not None: nearest.append(best)
        nearest.sort()
        chosen=[(k,self.labels[k][1]) for _,k,_ in nearest[:30] if sign(self.labels[k][1]["T"]-C[k])==d]
        out["similar_count"]=len(chosen)
        T=None
        if len(chosen)>=20:
            T=P*math.exp(st.median(math.log(w["T"]/C[k]) for k,w in chosen)); out["model"]="similar_wave"
            out["horizon_days"]=st.median(w["ext"]-k for k,w in chosen)
        elif len(self.coeff[d])>=20:
            T=P*math.exp(d*st.median(self.coeff[d])*self.atr[i]/P); out["model"]="wave_ATR"
        elif d==f["state"] and len(self.ratios[d])>=20:
            h=self.h[f["peak"]]; l=self.l[f["low"]]; r=st.median(self.ratios[d])
            T=l+(h-l)*r if d==1 else h-(h-l)*r; out["model"]="wave_ratio"
        # Do not switch a valid upper-priority model just because price has passed it.
        if T is not None and d*(T-Q)>0: out["target"]=T
        elif T is not None: out["passed_candidate"]=T
        return out

    def evaluate(self,begin,end):
        # Predict at close using a frozen training library; label must also finish within split.
        names=("fixed_score","trend","sma20","always_up")
        stats={k:dict(correct=0,directional=0,targets=0,mae=[],ape=[],log=[],hit=0,changes=0) for k in names}
        count=0; prev={}; atr_first={"up":0,"down":0,"both_unknown":0,"neither":0}
        for i,(j,w) in self.labels.items():
            if not (begin<=i<end and w["start"]>=begin and w["confirm"]<end): continue
            P=self.c[i]; T=w["T"]; actual=sign(T-P); count+=1
            if not actual: continue
            pred=self.forecast(i)
            dirs=[pred["direction"],self.f[i]["state"],sign(P-self.m20[i]),1]
            for name,d in zip(names,dirs):
                s=stats[name]
                if name in prev and prev[name]!=d: s["changes"]+=1
                prev[name]=d
                if not d: continue
                s["directional"]+=1; s["correct"]+=int(d==actual)
                target=pred["target"] if name=="fixed_score" else P*math.exp(d*st.median(self.coeff[d])*self.atr[i]/P) if len(self.coeff[d])>=20 else None
                if target is None: continue
                s["targets"]+=1; s["mae"].append(abs(target-T)); s["ape"].append(abs(target/T-1)); s["log"].append(abs(math.log(target/T)))
                s["hit"]+=int(max(self.h[i+1:w["ext"]+1])>=target if d==1 else min(self.l[i+1:w["ext"]+1])<=target)
            hit="neither"
            for k in range(i+1,w["confirm"]+1):
                u=self.h[k]>=P+self.atr[i]; l=self.l[k]<=P-self.atr[i]
                if u or l:
                    hit="both_unknown" if u and l else "up" if u else "down"; break
            atr_first[hit]+=1
        out={}
        for name,s in stats.items():
            m=s["directional"]; k=s["targets"]
            out[name]=dict(direction_accuracy=s["correct"]/m if m else None,direction_coverage=m/count if count else None,target_coverage=k/count if count else None,mae_krw=st.mean(s["mae"]) if k else None,mape=st.mean(s["ape"]) if k else None,mean_abs_log_error=st.mean(s["log"]) if k else None,target_miss_rate=1-s["hit"]/k if k else None,direction_change_rate=s["changes"]/max(1,count-1),direction_count=m,target_count=k)
        return dict(observations=count,models=out,equal_atr_first=atr_first)

    def snapshot(self,now):
        i=self.n-1; f=self.f[i]
        ticker=read(ROOT/f"{self.coin}_ticker.json")
        if ticker.get("status")!="0000": raise ValueError("Invalid ticker")
        t=ticker["data"]; Q=float(t["closing_price"]); ts=datetime.fromtimestamp(int(t["date"])/1000,UTC)
        if not (0<Q and -60<=(now-ts).total_seconds()<=900): raise ValueError("Stale ticker: "+self.coin)
        pred=self.forecast(i,Q)
        assert pred==self.forecast(i,Q),"Non-reproducible forecast"
        ext=f["ext"]; p=f["peak"]; q=f["low"]
        m=st.mean(self.c[-199:]); sd=st.pstdev(self.c[-199:]); band=2*sd*math.sqrt(200/195)
        return dict(coin=self.coin,version=VERSION,daily_count=self.n,daily_utc=self.dates[i].isoformat(),ticker_utc=ts.isoformat(),current=Q,close=self.c[i],score=f["score"],terms=f["terms"],wave_direction=f["state"],wave_start=self.dates[f["start"]].isoformat(),active_extreme=(self.h[ext] if f["state"]==1 else self.l[ext]) if ext is not None else None,active_extreme_utc=self.dates[ext].isoformat() if ext is not None else None,last_confirmed_peak=self.h[p],last_confirmed_low=self.l[q],atr=self.atr[i],rsi=self.rsi[i],sma20=self.m20[i],sma50=self.m50[i],sma100=self.m100[i],sma200=self.m200[i],bb_z=self.z[i],bb_next_lower=m-band,bb_next_upper=m+band,**pred)

def monitor(s,prior,raw):
    d=prior["direction"]; T=prior["target"]; since=dt(prior["issued_utc"])
    reasons=[]
    # Only complete intervals beginning after issue, plus actual ticker snapshots.
    dayrows=[(s.h[i],s.l[i]) for i,x in enumerate(s.dates) if x>=since]
    hourrows=[]
    for row in read(ROOT/f"{s.coin}_minutes_60.json"):
        start=dt(row["candle_date_time_utc"])
        if row["market"]=="KRW-"+s.coin and start>=since and start+timedelta(hours=1)<=dt(raw["ticker_utc"]):
            hourrows.append((float(row["high_price"]),float(row["low_price"])))
    if d*(raw["current"]-T)>=0 or any(h>=T if d==1 else l<=T for h,l in dayrows+hourrows): reasons.append("target_reached")
    if any(d*(s.c[i]-prior["invalidation"])<0 for i,x in enumerate(s.dates) if x+DAY>since): reasons.append("daily_invalidation")
    if any(s.dates[w["confirm"]]+DAY>since and -w["direction"]==-d for w in s.waves): reasons.append("opposite_wave_confirmed")
    if raw["direction"]==-d: reasons.append("opposite_score_threshold")
    if raw["wave_start"]==prior["wave_start"] and raw["active_extreme"]!=prior.get("active_extreme"): reasons.append("basis_extreme_updated")
    return reasons

def issue(raw,previous_id):
    d=raw["direction"]; T=raw["target"]
    obj=dict(coin=raw["coin"],version=VERSION,issued_utc=raw["ticker_utc"],daily_utc=raw["daily_utc"],current=raw["current"],close=raw["close"],score=raw["score"],direction=d,target=T,model=raw["model"],invalidation=raw["last_confirmed_low"] if d==1 else raw["last_confirmed_peak"],wave_direction=raw["wave_direction"],wave_start=raw["wave_start"],active_extreme=raw["active_extreme"],horizon_days=raw.get("horizon_days"),atr=raw["atr"],previous_id=previous_id)
    obj["id"]=hashlib.sha256(json.dumps(obj,sort_keys=True).encode()).hexdigest()[:24]
    return obj

def reconcile(s,raw,ledger,old):
    events=ledger.setdefault(s.coin,[])
    if not events and old and old.get("target") is not None:
        events.append(dict(event="legacy_unverified",record=old,reason="V4.2 future-label selection and change-control correction; preserved without claiming a realized outcome"))
    prior=None; last_id=None
    for ev in events:
        if ev["event"]=="issued": prior=ev["forecast"]; last_id=prior["id"]
        elif ev["event"]=="closed" and prior and ev["id"]==prior["id"]: prior=None
    reasons=[]
    if prior:
        reasons=monitor(s,prior,raw)
        if not reasons:
            return dict(raw,direction=prior["direction"],target=prior["target"],model=prior["model"],horizon_days=prior.get("horizon_days"),forecast_id=prior["id"],invalidation=prior["invalidation"],status="maintained",change_reasons=[])
        events.append(dict(event="closed",id=prior["id"],at=raw["ticker_utc"],reasons=reasons,outcome="target_reached" if "target_reached" in reasons else "invalidated" if "daily_invalidation" in reasons else "reevaluated",actual_transition_confirmed="opposite_wave_confirmed" in reasons))
    if raw["target"] is not None:
        # Never reissue a previously reached or invalidated identical target.
        blocked={ev["id"] for ev in events if ev["event"]=="closed" and ("target_reached" in ev["reasons"] or "daily_invalidation" in ev["reasons"])}
        used=[ev["forecast"] for ev in events if ev["event"]=="issued" and ev["forecast"]["id"] in blocked]
        if any(x["direction"]==raw["direction"] and abs(x["target"]-raw["target"])<1 for x in used):
            return dict(raw,target=None,status="previous_target_retired",change_reasons=reasons)
        f=issue(raw,last_id); events.append(dict(event="issued",forecast=f))
        return dict(raw,forecast_id=f["id"],invalidation=f["invalidation"],status="new" if not last_id else "changed",change_reasons=reasons or (["model_migration"] if old and not last_id else []))
    return dict(raw,status="unresolved",change_reasons=reasons)

def evaluate_issued(s,events):
    # Keep issued records immutable; record confirmed realized extrema separately.
    resolved={e["id"] for e in events if e["event"]=="realized"}
    for e in list(events):
        if e["event"]!="issued": continue
        f=e["forecast"]
        if f["id"] in resolved: continue
        since=dt(f["issued_utc"])
        candidates=[w for w in s.waves if s.dates[w["ext"]]+DAY>since and s.dates[w["confirm"]]+DAY<=s.dates[-1]+DAY]
        if not candidates: continue
        w=candidates[0]
        if s.dates[w["ext"]]<since:
            events.append(dict(event="realized",id=f["id"],status="intraday_order_unknown",extreme_utc=s.dates[w["ext"]].isoformat(),confirmed_utc=(s.dates[w["confirm"]]+DAY).isoformat()))
            continue
        T=w["T"]; actual=sign(T-f["current"]); d=f["direction"]
        reached=d*(T-f["target"])>=0 and actual==d
        events.append(dict(event="realized",id=f["id"],status="hit" if reached else "miss",actual_extreme=T,actual_direction=actual,direction_correct=actual==d,absolute_error=abs(T-f["target"]),absolute_percentage_error=abs(f["target"]/T-1),extreme_utc=s.dates[w["ext"]].isoformat(),confirmed_utc=(s.dates[w["confirm"]]+DAY).isoformat()))
def cross(b,e,out):
    if b.dates!=e.dates: raise ValueError("Unaligned BTC/ETH dates")
    r=[y/x for x,y in zip(b.c,e.c)]
    current=out["ETH"]["current"]/out["BTC"]["current"]
    aligned=abs((dt(out["BTC"]["ticker_utc"])-dt(out["ETH"]["ticker_utc"])).total_seconds())<=60
    hs=[x["horizon_days"] for x in out.values() if x.get("horizon_days")]
    H=max(1,round(st.median(hs))) if hs else 14
    hist=[math.log(r[i+H]/r[i]) for i in range(b.a-H)]
    ratio=dict(daily_ratio=r[-1],daily_log_5=math.log(r[-1]/r[-6]),daily_log_20=math.log(r[-1]/r[-21]),current_ratio=current if aligned else None,simultaneous_assumption=True,horizon_days=H,p05=math.exp(quantile(hist,.05))-1,p95=math.exp(quantile(hist,.95))-1,median_log=st.median(hist),warning=None)
    if aligned and all(x.get("target") is not None for x in out.values()):
        need=(out["ETH"]["target"]/out["BTC"]["target"])/current-1
        ratio.update(required_change=need,warning=not(ratio["p05"]<=need<=ratio["p95"]),eth_aux_target=out["BTC"]["target"]*current*math.exp(ratio["median_log"]))
    return ratio

def main():
    now=datetime.now(UTC)
    series={c:Series(c,now) for c in COINS}
    report={}
    raw={}
    for c,s in series.items():
        raw[c]=s.snapshot(now)
        report[c]=dict(train_end=s.dates[s.a-1].isoformat(),validation_start=s.dates[s.a].isoformat(),validation_end=s.dates[s.b-1].isoformat(),test_start=s.dates[s.b].isoformat(),test_end=s.dates[s.end-1].isoformat(),training_target_groups=len(s.groups),validation=s.evaluate(s.a,s.b),test=s.evaluate(s.b,s.end),selection="fixed score and fixed model priority retained; no promotion based on test",reproducibility="identical repeated calculation")
    ledgerpath=ROOT/"forecast_history_v43.json"
    ledger=read(ledgerpath) if ledgerpath.exists() else {}
    oldpath=ROOT/"latest_analysis.json"; old=read(oldpath) if oldpath.exists() else {}
    out={c:reconcile(series[c],raw[c],ledger,old.get(c)) for c in COINS}
    for c in COINS: out[c]["validation"]="frozen_split_evaluated_provisional"
    for c in COINS: evaluate_issued(series[c],ledger[c])
    relative=cross(series["BTC"],series["ETH"],out)
    write(ROOT/"backtest_v43.json",report)
    write(ledgerpath,ledger)
    write(ROOT/"relative_v43.json",relative)
    write(oldpath,out)
    print(json.dumps(out,indent=2,allow_nan=False))
if __name__=="__main__": main()
