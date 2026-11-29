"""Descriptive Fib, divergence, role changes and reconciled KRW volume; no forecasts."""
import math, statistics as st
RATIOS=(.236,.382,.5,.618,.786,1.,1.272,1.618,2.,2.618)

def pivots(rows):
    out=[]
    for i in range(max(2,len(rows)-365),len(rows)-2):
        h=[r[2] for r in rows[i-2:i+3]];l=[r[3] for r in rows[i-2:i+3]]
        high=h[2]==max(h) and h.count(h[2])==1;low=l[2]==min(l) and l.count(l[2])==1
        if high==low:continue
        out.append((i,'H' if high else 'L',rows[i][2 if high else 3]))
    return out

def rsi_series(c):
    out=[None]*min(14,len(c));g=l=0.
    for i in range(1,len(c)):
        d=c[i]-c[i-1];u=max(d,0);v=max(-d,0)
        if i<=14:g+=u/14;l+=v/14
        else:g+=(u-g)/14;l+=(v-l)/14
        if i>=14:out.append(50. if g==l==0 else 100. if l==0 else 100-100/(1+g/l))
    return out

def ema(c,n):
    out=[None]*min(n-1,len(c))
    if len(c)<n:return out
    v=sum(c[:n])/n;out.append(v)
    for x in c[n:]:v+=2/(n+1)*(x-v);out.append(v)
    return out

def role(rows,p):
    i,kind,v=p;lo=v*.995;hi=v*1.005;direction=1 if kind=='H' else -1;state='unbroken';events=[]
    for j in range(i+3,len(rows)):
        prev,c=rows[j-1][4],rows[j][4];hit=rows[j][3]<=hi and rows[j][2]>=lo
        if state=='unbroken' and (prev<=hi<c if direction==1 else prev>=lo>c):state='broken';events.append(('break',rows[j][0]))
        elif state in ('broken','retested'):
            if (c<lo if direction==1 else c>hi):state='invalidated';events.append(('invalidation',rows[j][0]));break
            if state=='broken' and hit and (c>hi if direction==1 else c<lo):state='retested';events.append(('retest',rows[j][0]))
    return {'pivot_open_epoch':rows[i][0],'confirmation_bar_open_epoch':rows[i+2][0],'kind':kind,'band':[lo,hi],'state':state,'events':events}

def extras(rows):
    p=pivots(rows);c=[r[4] for r in rows];rsi=rsi_series(c);mac=[x-y if x is not None and y is not None else None for x,y in zip(ema(c,12),ema(c,26))];fib=None;div=[]
    if p:
        b=p[-1];a=next((x for x in reversed(p[:-1]) if x[1]!=b[1]),None)
        if a and (b[2]-a[2])*(1 if b[1]=='H' else -1)>0:
            delta=b[2]-a[2];fib={'a':[rows[a[0]][0],a[2]],'b':[rows[b[0]][0],b[2]],'confirmed_b_bar_open_epoch':rows[b[0]+2][0],'retracement':{str(k):b[2]-k*delta for k in RATIOS if k<=1 and b[2]-k*delta>0},'extension':{str(k):a[2]+k*delta for k in RATIOS if k>=1 and a[2]+k*delta>0}}
    for kind in ('H','L'):
        pp=[x for x in p if x[1]==kind]
        if len(pp)<2:continue
        a,b=pp[-2:]
        for name,series in [('RSI14',rsi),('MACD_line',mac)]:
            x,y=series[a[0]],series[b[0]]
            if x is None or y is None:continue
            signal=(b[2]>a[2] and y<x) if kind=='H' else (b[2]<a[2] and y>x)
            div.append({'indicator':name,'kind':'bearish' if kind=='H' else 'bullish','observed':signal,'pivot_prices':[a[2],b[2]],'indicator_values':[x,y],'pivot_opens':[rows[a[0]][0],rows[b[0]][0]],'confirmation_bar_open_epoch':rows[b[0]+2][0]})
    return {'fib':fib,'divergence':div,'role_tests':[role(rows,x) for x in p[-8:]],'policy':'last 365 bars; unique 2+2 fractals; dual pivots excluded; role band +/-0.5%, close break then later retest, close through opposite edge invalidates; descriptive only'}

def volume(m,daily,hourly):
    if m not in ('Upbit','Bithumb'):return {'status':'blocked_volume_policy'}
    hm={r[0]:r for r in hourly};passed=[];bad=[]
    def valid(r):return r[5] is not None and r[6] is not None and r[5]>0 and r[6]>0 and r[3]*.999999<=r[6]/r[5]<=r[2]*1.000001
    for d in daily:
        h=[hm.get(d[0]+i*3600) for i in range(24)]
        if any(x is None for x in h):continue
        v=[h[0][1],max(x[2] for x in h),min(x[3] for x in h),h[-1][4],sum(x[5] or 0 for x in h),sum(x[6] or 0 for x in h)]
        if valid(d) and all(valid(x) for x in h) and all(math.isclose(x,y,rel_tol=1e-8,abs_tol=1e-8) for x,y in zip(d[1:],v)):passed.append(d)
        else:bad.append(d[0])
    if not passed:return {'status':'no_reconciled_days','mismatch_days':bad}
    start=len(passed)-1
    while start and passed[start][0]-passed[start-1][0]==86400:start-=1
    r=passed[start:];h=[hm[d[0]+i*3600] for d in r for i in range(24)]
    def calc(rows):
        obv=sum((1 if b[4]>a[4] else -1 if b[4]<a[4] else 0)*b[5] for a,b in zip(rows,rows[1:]));n=len(rows)
        return {'rows':n,'first_open_epoch':rows[0][0],'last_open_epoch':rows[-1][0],'obv_from_zero':obv,'relative_volume20':rows[-1][5]/st.mean(x[5] for x in rows[-21:-1]) if n>=21 else None,'vwap_quote_over_base':sum(x[6] for x in rows)/sum(x[5] for x in rows)}
    return {'status':'verified_subset_only','matched_days':len(passed),'mismatch_days':bad,'daily':calc(r),'hourly':calc(h),'latest_daily_included':r[-1][0]==daily[-1][0],'policy':'contiguous last matched days; complete 24 hourly bars; OHLCV and turnover reconciliation; no VP, no anchored VWAP'}

def selftest():
    t=1795910400;r=lambda i,p:[t+i*3600,p,p+1,p-1,p,2.,2*p];flat=[r(i,10.) for i in range(30)]
    assert rsi_series([10.]*30)[-1]==50 and len(rsi_series([10.]*10))==10
    assert rsi_series(list(range(1,31)))[-1]==100 and rsi_series(list(range(30,0,-1)))[-1]==0
    assert extras(flat)['fib'] is None
    a=[r(i,p) for i,p in enumerate([10,11,15,11,10,17,15.6,12])];p=pivots(a);assert p[0]==(2,'H',16)
    assert role(a,p[0])['state']=='invalidated' and role(a,p[0])['events'][0][1]==a[5][0]
    h=flat[:24];d=[[t,10,11,9,10,48.,480.]];assert volume('Upbit',d,h)['daily']['vwap_quote_over_base']==10
    assert volume('Upbit',d,h[:-1])['status']=='no_reconciled_days'
    assert volume('Bitstamp',d,h)['status']=='blocked_volume_policy'
    assert volume('Upbit',[[*d[0][:6],481.]],h)['status']=='no_reconciled_days'
    print('9 synthetic checks passed')
if __name__=='__main__':selftest()
