"""Confluence V5.0: deterministic provisional research forecast, never a guarantee."""
import csv, io, json, math, pathlib, statistics as st, urllib.request, urllib.parse
from datetime import datetime, timedelta
import market_engine_v43 as b
import market_research_v44 as r
ROOT=b.ROOT
VERSION="5.0-confluence-provisional"
MIN=20
WIDTH_ATR=1.0
# Calibration of the point target: the confluence level is a zone estimate, so its
# displacement from spot is scaled by DAMPING before it becomes a point forecast.
# L1-optimal scaling below 1 means the raw level is systematically over-dispersed:
# the level is usually closer to spot than the raw cluster centre. Chosen on the
# validation split only (grid 0.15..1.0), same value for both assets; the
# retrospective split is reported unchanged as the check.
DAMPING=0.25
# A target is issued only when at least two independent families agree on the level.
MIN_SUPPORT=2
# CoinMetrics MVRV: one series per definition, never spliced across definitions.
MV_MIN_ROWS=200
MV_MAX_LAG=3
MV_RECENT_DAYS=30
def valid(x): return x is not None and math.isfinite(x) and x>0
def fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"market-confluence/5.0","Accept":"application/json,text/csv"}),timeout=25) as f:
        return f.read().decode()
def onchain(s,fetcher=None,root=None):
    """Daily MVRV series with per-definition provenance.

    Every supported definition is fetched and cached separately, and a series is
    only ever extended by values of the same definition. A definition that cannot
    be refreshed from the network degrades to its own cached series, reported with
    its real lag, instead of being reported as available or as missing entirely.
    """
    fetcher=fetcher or fetch; root=root or ROOT
    coin=s.coin.lower(); errors=[]; attempts=[]
    last=s.dates[-1].date()
    base="https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?"
    archive="https://raw.githubusercontent.com/coinmetrics/data/master/csv/"+coin+".csv"
    sources=dict(cm_mvrv="CoinMetrics Community API: CapMVRVCur",
                 cm_ratio="CoinMetrics Community API: CapMrktCurUSD/CapRealUSD",
                 explore21="Explore21 Bitcoin MVRV ratio, CC BY 4.0")
    paths={"cm_mvrv":root/f"{s.coin}_mvrv_verified.json",
           "cm_ratio":root/f"{s.coin}_mvrv_ratio.json",
           "explore21":root/f"{s.coin}_mvrv_explore21.json"}
    def cm(metrics,start=None):
        query=dict(assets=coin,metrics=metrics,frequency="1d",start_time=start or s.dates[0].date().isoformat(),end_time=last.isoformat(),page_size=10000)
        url=base+urllib.parse.urlencode(query)
        rows=[]; seen=set()
        while url:
            if url in seen: raise ValueError("Pagination loop")
            seen.add(url); obj=json.loads(fetcher(url)); rows.extend(obj["data"])
            url=obj.get("next_page_url")
            if len(seen)>50: raise ValueError("Pagination limit")
        return rows
    def parse(rows,mode):
        vals={}
        for x in rows:
            try:
                day=datetime.fromisoformat((x.get("time") or x.get("date")).replace("Z","+00:00")).date()
                if mode=="ratio":
                    v=float(x["CapMrktCurUSD"])/float(x["CapRealUSD"])
                elif mode=="explore21":
                    v=float(x["mvrv_ratio"])
                else:
                    v=float(x["CapMVRVCur"])
                if valid(v) and day<=last: vals[day.isoformat()]=v
            except (ValueError,KeyError,TypeError,ZeroDivisionError,AttributeError): continue
        return vals
    def lag_of(vals):
        return (last-datetime.fromisoformat(max(vals)).date()).days if vals else None
    def infer(x):
        if x.get("method"): return x["method"]
        src=x.get("source","")
        if src.startswith("Explore21"): return "explore21"
        if "market/realized cap" in src: return "cm_ratio"
        if "CapMVRVCur" in src: return "cm_mvrv"
        return None
    def read_cache(method):
        vals={}
        for path in dict.fromkeys((paths[method],root/f"{s.coin}_mvrv_verified.json")):
            if not path.exists(): continue
            try:
                x=b.read(path)
                if infer(x)!=method:
                    continue
                vals.update(x["values"])
            except Exception as e: errors.append("cache "+path.name+": "+str(e)[:150])
        return vals
    def write_cache(method,vals):
        b.write(paths[method],dict(method=method,source=sources[method],values=vals,latest=max(vals),retrieved_utc=datetime.now(b.UTC).isoformat()))
    def meta(method,vals,verified):
        lag=lag_of(vals)
        usable=bool(vals) and len(vals)>=MV_MIN_ROWS and lag is not None and lag<=MV_MAX_LAG
        status=("available" if lag==0 else "available_lagged") if usable else ("available_stale" if vals else "unavailable")
        if usable and not verified: status="available_cached"
        return dict(status=status,method=method,source=sources[method],rows=len(vals),latest=max(vals) if vals else None,
                    latest_value=vals[max(vals)] if vals else None,lag_days=lag,verified=verified,
                    usable_for_prediction=usable,attempts=list(attempts),errors=list(errors))
    def attempt(method,steps,cached):
        """Extend cached values with same-definition fetches, smallest request first."""
        vals=dict(cached); fresh=False
        for name,fn in steps:
            try:
                got=fn(); attempts.append(dict(method=method,step=name,rows=len(got)))
                fresh=fresh or bool(got)
                vals.update(got)
                if len(vals)>=MV_MIN_ROWS and (lag_of(vals) is not None and lag_of(vals)<=MV_MAX_LAG):
                    write_cache(method,vals)
                    return vals,fresh
            except Exception as e:
                attempts.append(dict(method=method,step=name,rows=None))
                errors.append(method+"/"+name+": "+str(e)[:250])
        return vals,fresh
    # 1. CoinMetrics CapMVRVCur (public, daily, same definition as the cached series).
    cached=read_cache("cm_mvrv")
    need_full=len(cached)<MV_MIN_ROWS or (lag_of(cached) is None or lag_of(cached)>MV_MAX_LAG)
    steps=[("recent",lambda:parse(cm("CapMVRVCur",(last-b.DAY*MV_RECENT_DAYS).isoformat()),"direct")),
           ("full",lambda:parse(cm("CapMVRVCur"),"direct")),
           ("archived_csv",lambda:parse(csv.DictReader(io.StringIO(fetcher(archive))),"direct"))]
    if need_full: steps=steps[1:]+steps[:1]
    vals,verified=attempt("cm_mvrv",steps,cached)
    if meta("cm_mvrv",vals,verified)["usable_for_prediction"]: return vals,meta("cm_mvrv",vals,verified)
    # 2. CapMrktCurUSD/CapRealUSD is an equivalent ratio but a separate definition:
    #    it is only ever used as a whole series, never merged into CapMVRVCur.
    vals2,verified2=attempt("cm_ratio",[("ratio",lambda:parse(cm("CapMrktCurUSD,CapRealUSD"),"ratio"))],read_cache("cm_ratio"))
    if meta("cm_ratio",vals2,verified2)["usable_for_prediction"]: return vals2,meta("cm_ratio",vals2,verified2)
    # 3. Independent BTC provider, whole history only.
    if coin=="btc":
        url="https://data.explore21.com/v1/metrics/bitcoin-mvrv-ratio?format=csv"
        vals3,verified3=attempt("explore21",[("csv",lambda:parse(csv.DictReader(io.StringIO(fetcher(url))),"explore21"))],read_cache("explore21"))
        if meta("explore21",vals3,verified3)["usable_for_prediction"]: return vals3,meta("explore21",vals3,verified3)
    # Nothing is current enough: report the freshest series with its real lag.
    best=None
    for method,vals,verified in (("cm_mvrv",vals,verified),("cm_ratio",vals2,verified2)):
        if vals and (best is None or max(vals)>max(best[1])): best=(method,vals,verified)
    if best is None: return {},dict(status="unavailable",method=None,source=None,rows=0,latest=None,latest_value=None,lag_days=None,verified=False,usable_for_prediction=False,attempts=attempts,errors=errors)
    return best[1],meta(best[0],best[1],best[2])
def cnd(group,name,price):
    return dict(group=group,name=name,price=price)
def geometric_median(xs): return math.exp(st.median(math.log(x) for x in xs))
def is_swing_extension(x):
    # Multiples of the same last confirmed swing range are collinear with its
    # retracements, so they are a restatement of one family, not extra evidence.
    return x["group"]=="structure" and x["name"].startswith(("fib_extension_","confirmed_range_extension_"))
def cluster(candidates,anchor,atr):
    # Candidate window total span <= 1 ATR. At most one vote per family.
    # Every window must contain the historical anchor; no level-only forecast.
    a=sorted(candidates,key=lambda x:(x["price"],x["group"],x["name"]))
    best=None
    for left in sorted({v["price"] for v in a}):
        if not left<=anchor<=left+WIDTH_ATR*atr: continue
        selected={}
        for x in a:
            if left<=x["price"]<=left+WIDTH_ATR*atr:
                g=x["group"]
                if g not in selected or (abs(x["price"]-anchor),x["name"])<(abs(selected[g]["price"]-anchor),selected[g]["name"]):
                    selected[g]=x
        if "historical" not in selected: continue
        points=list(selected.values())
        center=st.median(x["price"] for x in points)
        key=(-len(points),abs(center-anchor),sum(abs(x["price"]-center) for x in points),left)
        if best is None or key<best[0]: best=(key,center,points)
    if best is None: return None,[]
    return best[1],sorted(best[2],key=lambda x:x["group"])
class Model:
    def __init__(self,s,mvrv,mvrv_meta=None):
        self.s=s; self.r=r.Research(s); self.mvrv=mvrv; self.mvrv_meta=mvrv_meta or {}; self.cache={}
        self.weekly=[]; closes=[]
        for i,day in enumerate(s.dates):
            if day.weekday()==6: closes.append(s.c[i])
            self.weekly.append(st.mean(closes[-200:]) if len(closes)>=200 else None)
    def hist(self,i):
        if i in self.cache: return self.cache[i]
        s=self.s; P=s.c[i]; A=s.atr[i]; d=r.direction(s.f[i]["score"])
        n=[z for z in self.r.neighbors(i) if b.sign(z[3])==d][:30] if d else []
        vals=[]
        if len(n)>=MIN:
            vals=[("local_log",P*math.exp(st.median(z[3] for z in n))),("local_ATR",P*math.exp(d*st.median(z[4] for z in n)*A/P))]
        elif d and len(self.r.global_k[d])>=MIN:
            vals=[("global_wave_median_ATR",P*math.exp(d*st.median(self.r.global_k[d])*A/P))]
        f=s.f[i]; h=s.h[f["peak"]]; l=s.l[f["low"]]
        if d and f["state"]==d and h>l and len(s.ratios[d])>=MIN:
            ratio=st.median(s.ratios[d]); t=l+(h-l)*ratio if d==1 else h-(h-l)*ratio
            if valid(t) and d*(t-P)>0: vals.append(("historical_wave_ratio",t))
        vals=[(k,v) for k,v in vals if valid(v) and d*(v-P)>0]
        anchor=geometric_median([v for _,v in vals]) if vals else None
        horizon=max(1,round(st.median(s.labels[z[1]][1]["ext"]-z[1] for z in n))) if len(n)>=MIN else 14
        result=dict(d=d,anchor=anchor,values=vals,neighbors=n,horizon=horizon)
        self.cache[i]=result; return result
    def predict(self,i,other,Q=None):
        s=self.s; P=s.c[i]; Q=P if Q is None else Q; A=s.atr[i]; f=s.f[i]
        hist=self.hist(i); d=hist["d"]; anchor=hist["anchor"]
        out=dict(direction=d,target=None,model=VERSION,horizon_days=hist["horizon"],historical_formulas=dict(hist["values"]),support=0,candidates=[],cluster=[],status_detail="no_direction_or_historical_anchor")
        if not d or anchor is None: return out
        h=s.h[f["peak"]]; l=s.l[f["low"]]; ext=f["ext"]
        candidates=[cnd("historical","historical_family_median",anchor)]
        # Price structure: last confirmed swing and current active leg.
        if h>l:
            for z in (.236,.382,.5,.618,.786):
                candidates.append(cnd("structure",f"fib_retrace_{z}",l+(h-l)*z if d==1 else h-(h-l)*z))
            if ext is not None:
                pivot=s.l[ext] if f["state"]==-1 else s.h[ext]
                # Only use an observed opposite-side pivot for extension.
                if f["state"]==-d:
                    for z in (.618,1.,1.272,1.618,2.,2.618):
                        candidates.append(cnd("structure",f"fib_extension_{z}",pivot+d*(h-l)*z))
            # Extensions from last confirmed opposite pivot, not an unobserved future low.
            for z in (1.272,1.618,2.,2.618):
                candidates.append(cnd("structure",f"confirmed_range_extension_{z}",l+(h-l)*z if d==1 else h-(h-l)*z))
        # All moving-average and band levels share one vote.
        m=st.mean(s.c[i-198:i+1]); sd=st.pstdev(s.c[i-198:i+1]); band=2*sd*math.sqrt(200/195)
        for name,p in (("SMA20",s.m20[i]),("SMA50",s.m50[i]),("SMA100",s.m100[i]),("SMA200",s.m200[i]),("BB200_dynamic_lower",m-band),("BB200_dynamic_upper",m+band),("SMA200_week",self.weekly[i])):
            if valid(p): candidates.append(cnd("trend_levels",name,p))
        # On-chain daily MVRV, matched to the same date. KRW proxy assumes
        # unchanged effective FX/premium and realized price over next wave.
        day=s.dates[i].date().isoformat(); mv=None; mv_day=None
        for lag in range(4):
            key=(s.dates[i]-b.DAY*lag).date().isoformat()
            if valid(self.mvrv.get(key)):
                mv=self.mvrv[key]; mv_day=key; break
        out["mvrv"]=mv; out["mvrv_date"]=mv_day; out["weekly200"]=self.weekly[i]
        out["mvrv_provenance"]=dict(status=self.mvrv_meta.get("status"),method=self.mvrv_meta.get("method"),
                                    lag_days=self.mvrv_meta.get("lag_days"),verified=self.mvrv_meta.get("verified"),
                                    usable_for_prediction=self.mvrv_meta.get("usable_for_prediction"))
        if valid(mv):
            observations=[]
            for z in hist["neighbors"]:
                w=s.labels[z[1]][1]
                v=self.mvrv.get(s.dates[w["ext"]].date().isoformat())
                if valid(v): observations.append(v)
            out["mvrv_sample_count"]=len(observations)
            mv_index=i-(s.dates[i].date()-datetime.fromisoformat(mv_day).date()).days
            realized=s.c[mv_index]/mv
            out["realized_krw_proxy"]=realized
            if len(observations)>=MIN:
                candidates.append(cnd("onchain","historical_turn_MVRV_median",realized*st.median(observations)))
            # Long-term cycle hypotheses are reported separately, never a short-wave vote.
            out["cycle_mvrv_hypothesis_target"]=realized*(.85971867 if s.coin=="BTC" else .63)
        # Relative-price estimate derives from other asset's independently computed
        # historical anchor, never from its confluence output (no circularity).
        o=other.s
        if s.dates==o.dates:
            h0=hist["horizon"]; oa=other.hist(i)["anchor"]
            if oa is not None and s.a>h0+1:
                ratio=[math.log((s.c[j+h0]/o.c[j+h0])/(s.c[j]/o.c[j])) for j in range(s.a-h0)]
                rel=oa*(P/o.c[i])*math.exp(st.median(ratio))
                candidates.append(cnd("relative","paired_KRW_ratio",rel))
        out["candidates"]=[dict(v,eligible=valid(v["price"]) and d*(v["price"]-Q)>0 and not is_swing_extension(v)) for v in candidates if valid(v["price"])]
        # Keep daily computation stable; current ticker is only feasibility check.
        # If the anchor has already been crossed, don't issue it again.
        if d*(anchor-Q)<=0:
            out["status_detail"]="historical_anchor_passed"; return out
        eligible=[{k:v for k,v in x.items() if k!="eligible"} for x in out["candidates"] if x["eligible"]]
        target,points=cluster(eligible,anchor,A)
        out.update(cluster=points,support=len(points))
        if target is None or len(points)<MIN_SUPPORT:
            out["status_detail"]="historical_only_low_confidence"; return out
        # Damp the confluence level into a point forecast: the cluster centre is a
        # zone estimate, and its displacement from spot is scaled toward spot.
        level=target
        target=P*math.exp(DAMPING*math.log(level/P))
        if d*(target-Q)<=0:
            out["status_detail"]="dampened_target_passed"; return out
        out.update(target=target,level=level,dampening=DAMPING,status_detail="confluence")
        return out
def _series_stub(coin="BTC",n=400,last=None):
    from types import SimpleNamespace
    last=last or datetime(2026,12,7)
    return SimpleNamespace(coin=coin,dates=[last-timedelta(days=i) for i in range(n)][::-1])
def _onchain_tests():
    import shutil, tempfile
    s=_series_stub(); last=s.dates[-1].date()
    def series(n,value,lag=0):
        return json.dumps({"data":[{"time":(last-timedelta(days=lag+i)).isoformat()+"T00:00:00Z","CapMVRVCur":str(value)} for i in range(n)]})
    def ratio(n,value,lag=0):
        return json.dumps({"data":[{"time":(last-timedelta(days=lag+i)).isoformat()+"T00:00:00Z","CapMrktCurUSD":str(3*value),"CapRealUSD":"1"} for i in range(n)]})
    def outage(url): raise RuntimeError("outage")
    def seed(root,method,values):
        b.write(root/("BTC_mvrv_verified.json" if method=="cm_mvrv" else "BTC_mvrv_ratio.json"),
                dict(method=method,source="test",values=values,latest=max(values),retrieved_utc="test"))
    out={}
    root=pathlib.Path(tempfile.mkdtemp())
    try:
        # A cached CapMVRVCur series is never extended with the cap-ratio definition.
        seed(root,"cm_mvrv",{(last-timedelta(days=1+i)).isoformat():2.0 for i in range(400)})
        def f_A(url):
            if "CapMrktCurUSD" in url: return ratio(400,1.0)
            raise RuntimeError("CapMVRVCur unavailable")
        v,m=onchain(s,fetcher=f_A,root=root)
        out["no_cross_definition_splice"]=m["method"]=="cm_mvrv" and m["status"]=="available_cached" and set(v.values())=={2.0}
        # One small recent request refreshes a cached series instead of a full history pull.
        shutil.rmtree(root); root=pathlib.Path(tempfile.mkdtemp())
        seed(root,"cm_mvrv",{(last-timedelta(days=2+i)).isoformat():1.5 for i in range(400)})
        calls=[]
        def f_B(url):
            calls.append(url); return series(31,1.7)
        v,m=onchain(s,fetcher=f_B,root=root)
        out["cached_series_refreshed_incrementally"]=(m["status"]=="available" and m["lag_days"]==0 and m["verified"] is True
                                                     and len(calls)==1 and "start_time=" in calls[0] and v[last.isoformat()]==1.7)
        # Network outage with a current cache keeps MVRV available, marked unverified.
        v,m=onchain(s,fetcher=outage,root=root)
        out["outage_uses_own_cache"]=m["status"]=="available_cached" and m["verified"] is False and m["usable_for_prediction"] is True
        # A stale cache is reported with its real lag, never as fresh or as missing.
        shutil.rmtree(root); root=pathlib.Path(tempfile.mkdtemp())
        seed(root,"cm_mvrv",{(last-timedelta(days=10+i)).isoformat():1.5 for i in range(400)})
        v,m=onchain(s,fetcher=outage,root=root)
        out["stale_cache_not_claimed_fresh"]=m["status"]=="available_stale" and m["lag_days"]==10 and m["usable_for_prediction"] is False
        # The separate definition is used whole when CapMVRVCur is unavailable.
        shutil.rmtree(root); root=pathlib.Path(tempfile.mkdtemp())
        def f_D(url):
            if "CapMrktCurUSD" in url: return ratio(400,1.0)
            raise RuntimeError("CapMVRVCur unavailable")
        v,m=onchain(s,fetcher=f_D,root=root)
        out["ratio_fallback_is_separate_series"]=m["method"]=="cm_ratio" and set(v.values())=={3.0}
        # Nothing available: empty series and a status, never an exception.
        shutil.rmtree(root); root=pathlib.Path(tempfile.mkdtemp())
        v,m=onchain(s,fetcher=outage,root=root)
        out["no_source_no_crash"]=m["status"]=="unavailable" and v=={} and m["method"] is None
    finally:
        shutil.rmtree(root,ignore_errors=True)
    return out
def tests():
    a=[cnd("historical","anchor",100),cnd("structure","one",102),cnd("structure","two",103),cnd("trend_levels","outside",115),cnd("relative","near",104)]
    t,p=cluster(a,100,5)
    assert t==102 and len(p)==3
    assert cluster(a[::-1],100,5)==(t,p)
    t,p=cluster(a,100,1)
    assert t==100 and len(p)==1
    # Prevent chain-bridging beyond total window width.
    a=[cnd("historical","a",100),cnd("structure","b",104),cnd("relative","c",108)]
    t,p=cluster(a,100,5)
    assert len(p)==2 and max(x["price"] for x in p)-min(x["price"] for x in p)<=5
    # Swing-range multiples are not independent evidence.
    assert is_swing_extension(cnd("structure","confirmed_range_extension_2.0",1)) and is_swing_extension(cnd("structure","fib_extension_1.618",1))
    assert not is_swing_extension(cnd("structure","fib_retrace_0.618",1))
    # Damping keeps the forecast on the level's side of spot and nearer than the level.
    P=100.; level=90.
    for level in (90.,112.):
        t=P*math.exp(DAMPING*math.log(level/P))
        assert b.sign(t-P)==b.sign(level-P) and abs(t-P)<abs(level-P)
    out=dict(one_vote_per_family=True,determinism=True,isolated_anchor=True,no_chain_bridging=True,damping_inside_level=True)
    out.update(_onchain_tests())
    return out
def main():
    now=datetime.now(b.UTC); checks=tests()
    raw=b.read(ROOT/"research_operational_v43.json")
    series={c:b.Series(c,now) for c in b.COINS}; models={}; sources={}
    for c,s in series.items():
        mv,sources[c]=onchain(s); models[c]=Model(s,mv,sources[c])
    path=ROOT/"confluence_history_v50.json"; ledger=b.read(path) if path.exists() else {}
    out={}; report={}
    b.VERSION=VERSION
    for c,m in models.items():
        s=m.s; other=models["ETH" if c=="BTC" else "BTC"]; i=s.n-1
        pred=m.predict(i,other,raw[c]["current"])
        assert pred==m.predict(i,other,raw[c]["current"])
        x=dict(raw[c]); x.update(pred); x.update(version=VERSION,validation="provisional_not_prospectively_validated",mvrv_source=sources[c])
        q=b.reconcile(s,x,ledger,None)
        for ev in ledger[c]:
            if ev["event"]=="issued" and ev["forecast"]["id"]==q.get("forecast_id") and "evidence" not in ev:
                ev["evidence"]={k:x.get(k) for k in ("historical_formulas","cluster","support","candidates","mvrv_source","status_detail","level","dampening")}
        b.evaluate_issued(s,ledger[c])
        q["fresh_calculation"]=pred
        # If a prior forecast is retained, show its original evidence, not the new candidate.
        for ev in ledger[c]:
            if ev["event"]=="issued" and ev["forecast"]["id"]==q.get("forecast_id"):
                q["issued_evidence"]=ev.get("evidence")
        out[c]=q
        # Historical comparison, same fixed formula and training-only neighbor library.
        # Current code has already seen old test results: retrospective only.
        val=m.r.split_rows(s.a,s.b); test=m.r.split_rows(s.b,s.end)
        fn=lambda j:m.predict(j,other)
        report[c]=dict(validation=m.r.metrics(val,fn),retrospective=m.r.metrics(test,fn),historical_only_retrospective=m.r.metrics(test,lambda j:dict(direction=m.hist(j)["d"],target=m.hist(j)["anchor"])),tests=checks,source=sources[c],no_automatic_model_replacement=True,retrospective_not_blind=True)
    b.write(path,ledger); b.write(ROOT/"confluence_backtest_v50.json",report)
    b.write(ROOT/"confluence_latest.json",out)
    b.write(ROOT/"latest_analysis.json",out)
    print(json.dumps(out,indent=2,allow_nan=False))
if __name__=="__main__": main()
