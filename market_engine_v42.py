"""V4.2 provisional daily wave engine; no investment execution."""
import json, math, statistics as st
from pathlib import Path
from datetime import datetime, timezone, timedelta
ROOT=Path("market-data-v42")
def sign(x): return (x>0)-(x<0)
def analyze(coin):
    a=json.loads((ROOT/f"{coin}_days.json").read_text())
    t=json.loads((ROOT/f"{coin}_ticker.json").read_text())["data"]
    now=datetime.now(timezone.utc)
    dates=[datetime.fromisoformat(r["candle_date_time_utc"]).replace(tzinfo=timezone.utc) for r in a]
    if len(a)<210 or any(y-x!=timedelta(days=1) for x,y in zip(dates,dates[1:])) or dates[-1]!=now.replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=1):
        raise ValueError("Daily series missing or stale: "+coin)
    C=[float(r["trade_price"]) for r in a]; H=[float(r["high_price"]) for r in a]; L=[float(r["low_price"]) for r in a]
    if any(not (0<l<=min(c,float(r["opening_price"]))<=max(c,float(r["opening_price"]))<=h and r["market"]=="KRW-"+coin) for l,c,h,r in zip(L,C,H,a)):
        raise ValueError("Invalid OHLC or market")
    n=len(C); nan=float("nan")
    tr=[nan]+[max(H[i]-L[i],abs(H[i]-C[i-1]),abs(L[i]-C[i-1])) for i in range(1,n)]
    g=[nan]+[max(C[i]-C[i-1],0) for i in range(1,n)]
    loss=[nan]+[max(C[i-1]-C[i],0) for i in range(1,n)]
    def wilder(x):
        out=[nan]*14+[st.mean(x[1:15])]
        for v in x[15:]: out.append((13*out[-1]+v)/14)
        return out
    atr=wilder(tr); ag=wilder(g); al=wilder(loss)
    rsi=[nan]*14+[100-100/(1+ag[i]/al[i]) if al[i] else (100 if ag[i] else 50) for i in range(14,n)]
    def sma(k): return [nan]*(k-1)+[st.mean(C[i-k+1:i+1]) for i in range(k-1,n)]
    m20,m50,m200=sma(20),sma(50),sma(200)
    z=[nan]*199
    for i in range(199,n):
        sd=st.pstdev(C[i-199:i+1]); z.append((C[i]-m200[i])/sd if sd else nan)
    direction=0; hi=lo=14; ext=None; start=None; peaks=[]; lows=[]; waves=[]; f={}
    for i in range(15,n):
        if not direction:
            if H[i]>H[hi]: hi=i
            if L[i]<L[lo]: lo=i
            up=C[i]>=L[lo]+2*atr[lo] and C[i]>H[i-1]
            dn=C[i]<=H[hi]-2*atr[hi] and C[i]<L[i-1]
            if up!=dn:
                direction=1 if up else -1
                (lows if up else peaks).append(lo if up else hi)
                start=i; ext=None
        else:
            if ext is None or (H[i]>H[ext] if direction==1 else L[i]<L[ext]): ext=i
            turn=(C[i]<=H[ext]-2*atr[ext] and C[i]<L[i-1]) if direction==1 else (C[i]>=L[ext]+2*atr[ext] and C[i]>H[i-1])
            if turn:
                waves.append((direction,start,i,ext,H[ext] if direction==1 else L[ext]))
                (peaks if direction==1 else lows).append(ext)
                direction=-direction; start=i; ext=None
        if i>=204 and peaks and lows and direction:
            x=[C[i]/H[peaks[-1]]-1,C[i]/L[lows[-1]]-1,atr[i]/C[i],rsi[i],z[i],C[i]/m20[i]-1,C[i]/m50[i]-1,C[i]/m200[i]-1,m20[i]/m20[i-5]-1,m50[i]/m50[i-10]-1]
            if all(map(math.isfinite,x)): f[i]=(direction,x)
    i=n-1; P=C[i]; Q=float(t["closing_price"])
    if min(len(peaks),len(lows))<2 or i not in f: raise ValueError("Missing wave features")
    s7=1 if H[peaks[-1]]>H[peaks[-2]] and L[lows[-1]]>L[lows[-2]] else -1 if H[peaks[-1]]<H[peaks[-2]] and L[lows[-1]]<L[lows[-2]] else 0
    terms=[sign(m20[i]-m20[i-5]),sign(P-m20[i]),sign(m50[i]-m50[i-10]),sign(rsi[i]-50),sign(rsi[i]-rsi[i-5]),sign(z[i]-z[i-5]),2*s7,2*direction]
    score=sum(terms); d=1 if score>=3 else -1 if score<=-3 else 0
    train=[x for k,(_,x) in f.items() if k<int(n*.6)]
    std=[st.pstdev(col) for col in zip(*train)]
    nearest=[]; coeff=[]
    for wd,ws,we,ex,T in waves:
        # Observation must precede the target extreme strictly.
        eligible=[k for k in range(ws,min(we,ex)) if k in f and f[k][0]==wd]
        if not eligible: continue
        if wd==d:
            k=eligible[0]; r=math.log(T/C[k])
            if sign(r)==d: coeff.append(abs(r)/(atr[k]/C[k]))
        if wd!=direction: continue
        def dist(k): return sum(((v-u)/s)**2 for v,u,s in zip(f[k][1],f[i][1],std) if s>0)
        k=min(eligible,key=lambda k:(dist(k),k))
        nearest.append((dist(k),k,math.log(T/C[k])))
    nearest.sort()
    r=[row[2] for row in nearest[:30] if sign(row[2])==d]
    target=None; model=None
    if d:
        if len(r)>=20: target=P*math.exp(st.median(r)); model="similar_wave"
        elif len(coeff)>=20: target=P*math.exp(d*st.median(coeff)*atr[i]/P); model="wave_ATR"
        if target is not None and d*(target-Q)<=0: target=None; model=None
    return dict(coin=coin,version="4.2-provisional",daily_count=n,daily_utc=str(dates[-1]),ticker_utc=datetime.fromtimestamp(int(t["date"])/1000,timezone.utc).isoformat(),current=Q,close=P,score=score,terms=terms,direction=d,target=target,model=model,similar_count=len(r),atr_sample_count=len(coeff),atr=atr[i],rsi=rsi[i],wave_count=len(waves),last_confirmed_peak=H[peaks[-1]],last_confirmed_low=L[lows[-1]],validation="not_backtested",prior_forecast_control="not_implemented")
if __name__=="__main__":
    result={c:analyze(c) for c in ("BTC","ETH")}
    p=ROOT/"latest_analysis.json"
    p.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print(p.read_text())
