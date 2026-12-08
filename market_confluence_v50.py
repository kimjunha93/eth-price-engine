"""Confluence V5.0: deterministic provisional research forecast, never a guarantee."""
import csv, io, json, math, statistics as st, urllib.request, urllib.parse
from datetime import datetime
import market_engine_v43 as b
import market_research_v44 as r
ROOT=b.ROOT
VERSION="5.0-confluence-provisional"
MIN=20
WIDTH_ATR=1.0
def valid(x): return x is not None and math.isfinite(x) and x>0
def fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"market-confluence/5.0","Accept":"application/json,text/csv"}),timeout=25) as f:
        return f.read().decode()
def onchain(s):
    coin=s.coin.lower(); errors=[]
    last=s.dates[-1].date()
    base="https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?"
    def cm(metrics,start=None):
        query=dict(assets=coin,metrics=metrics,frequency="1d",start_time=start or s.dates[0].date().isoformat(),end_time=last.isoformat(),page_size=10000)
        url=base+urllib.parse.urlencode(query)
        rows=[]; seen=set()
        while url:
            if url in seen: raise ValueError("Pagination loop")
            seen.add(url); obj=json.loads(fetch(url)); rows.extend(obj["data"])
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
                    try: v=float(x["CapMVRVCur"])
                    except (KeyError,TypeError,ValueError): v=float(x["CapMrktCurUSD"])/float(x["CapRealUSD"])
                if valid(v) and day<=last: vals[day.isoformat()]=v
            except (ValueError,KeyError,TypeError,ZeroDivisionError,AttributeError): continue
        return vals
    def quality(vals):
        return (last-datetime.fromisoformat(max(vals)).date()).days if vals else 99999
    def success(vals,source):
        lag=quality(vals)
        if len(vals)<200 or lag>3: raise ValueError(f"rows={len(vals)}, latest={max(vals,default=None)}, lag={lag}")
        cache=ROOT/f"{s.coin}_mvrv_verified.json"
        meta=dict(status="available" if lag==0 else "available_lagged",source=source,rows=len(vals),latest=max(vals),latest_value=vals[max(vals)],lag_days=lag,errors=errors)
        b.write(cache,dict(source=source,values=vals,latest=max(vals),retrieved_utc=datetime.now(b.UTC).isoformat()))
        return vals,meta
    # Never bundle restricted realized cap with the publicly accessible MVRV metric.
    cm_source="CoinMetrics Community API: CapMVRVCur"
    archive="https://raw.githubusercontent.com/coinmetrics/data/master/csv/"+coin+".csv"
    cache=ROOT/f"{s.coin}_mvrv_verified.json"
    same_source={}
    if cache.exists():
        try:
            x=b.read(cache)
            if x["source"].startswith("CoinMetrics"): same_source.update(x["values"])
        except Exception as e: errors.append("cache: "+str(e)[:200])
    for name,fn in [
        ("CoinMetrics MVRV only",lambda:parse(cm("CapMVRVCur"),"direct")),
        ("CoinMetrics CSV",lambda:parse(csv.DictReader(io.StringIO(fetch(archive))),"direct")),
        ("CoinMetrics recent MVRV only",lambda:parse(cm("CapMVRVCur",(last-b.DAY*30).isoformat()),"direct")),
        ("CoinMetrics market/realized cap",lambda:parse(cm("CapMrktCurUSD,CapRealUSD"),"ratio"))]:
        try:
            vals=fn()
            same_source.update(vals)
            if len(same_source)>=200 and quality(same_source)<=3:
                return success(same_source,"CoinMetrics: CapMVRVCur or equivalent cap ratio; "+name)
            errors.append(f"{name}: rows={len(vals)}, latest={max(vals,default=None)}")
        except Exception as e: errors.append(name+": "+str(e)[:250])
    # Independent BTC provider: use its entire history, never splice differing methodologies.
    if coin=="btc":
        try:
            url="https://data.explore21.com/v1/metrics/bitcoin-mvrv-ratio?format=csv"
            vals=parse(csv.DictReader(io.StringIO(fetch(url))),"explore21")
            return success(vals,"Explore21 Bitcoin MVRV, CC BY 4.0: "+url)
        except Exception as e: errors.append("Explore21: "+str(e)[:250])
    if cache.exists():
        try:
            x=b.read(cache)
            return success(x["values"],x["source"])
        except Exception as e: errors.append("Verified cache: "+str(e)[:250])
    return {},dict(status="unavailable",errors=errors)
def cnd(group,name,price):
    return dict(group=group,name=name,price=price)
def geometric_median(xs): return math.exp(st.median(math.log(x) for x in xs))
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
    def __init__(self,s,mvrv):
        self.s=s; self.r=r.Research(s); self.mvrv=mvrv; self.cache={}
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
        out["candidates"]=[dict(v,eligible=valid(v["price"]) and d*(v["price"]-Q)>0) for v in candidates if valid(v["price"])]
        # Keep daily computation stable; current ticker is only feasibility check.
        # If the anchor has already been crossed, don't issue it again.
        if d*(anchor-Q)<=0:
            out["status_detail"]="historical_anchor_passed"; return out
        eligible=[{k:v for k,v in x.items() if k!="eligible"} for x in out["candidates"] if x["eligible"]]
        target,points=cluster(eligible,anchor,A)
        out.update(target=target,cluster=points,support=len(points),status_detail="confluence" if len(points)>=2 else "historical_only_low_confidence")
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
    return dict(one_vote_per_family=True,determinism=True,isolated_anchor=True,no_chain_bridging=True)
def main():
    now=datetime.now(b.UTC); checks=tests()
    raw=b.read(ROOT/"research_operational_v43.json")
    series={c:b.Series(c,now) for c in b.COINS}; models={}; sources={}
    for c,s in series.items():
        mv,sources[c]=onchain(s); models[c]=Model(s,mv)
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
                ev["evidence"]={k:x.get(k) for k in ("historical_formulas","cluster","support","candidates","mvrv_source","status_detail")}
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
