"""Run from repository root with Python, pandas and numpy. Research only."""
import numpy as np,pandas as pd,hashlib
from pathlib import Path
def read(path,sha):
 b=Path('research/'+path+'.csv').read_bytes()
 assert hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()==sha
 return pd.read_csv('research/'+path+'.csv',parse_dates=['date']).set_index('date')
a=read('v7-deep-audit/data/bithumb_daily','25c3689888d6b92d495c45bba762368061ce7353')
e=read('final-synthesis/data/etf_flows_eth','1c895fcdda9800b9f2f4defcb659688fd42c7e82').total_net_flow_musd.rolling(25).sum()
f=read('final-synthesis/data/fng_daily','39087355df72c47bd1e32798b35bbcb5253cff29').value
coins=a.coin.unique()
def table(k):return a.pivot(columns='coin',values=k)[coins].sort_index()
c=table('close')
dates=c.index
def w(x):
 x=x.dropna().copy()
 x.iloc[13]=x.iloc[:14].mean()
 return x.iloc[13:].ewm(alpha=1/14,adjust=False).mean()
# RSI >50 iff Wilder-smoothed change is positive
sig=(c>c.rolling(20).mean())&(c.diff().apply(w).reindex(dates)>0)
risk=np.log(c).diff().clip(upper=0).pow(2).rolling(20).mean().mul(365).pow(.5).clip(lower=.15)
inv=1/risk
weights=inv.div(inv.sum(axis=1),axis=0)
above=c.BTC>=c.BTC.rolling(200).mean()
bull=above&(c.BTC>c.BTC.rolling(50).mean())
op=table('open').ffill().fillna(1).values
cl=c.ffill().fillna(1).values
start=dates.get_loc('2022-10-01')
assert (dates[start:].to_series().diff().dropna()==pd.Timedelta(days=1)).all() and not c.iloc[start:].isna().any().any()
def gates(x,lag,cut):
 return ~(x.reindex(dates-pd.Timedelta(days=lag),method='ffill').values<=cut)
S=sig.values; W=weights.values; A=above.values; H=bull.values
def run(m,bp=9,delay=0,lag=2,cap=1.5,legacy=False):
 B=(1+.0004)*(1+(bp-4)/1e4); L=(1-.0004)*(1-(bp-4)/1e4)
 E=gates(e,lag,0); F=gates(f,1,15)
 slot=m in ('V7','FZ')
 cash=1.; q=np.zeros(10); curve=[]; exp=[]; ledger=[]; mn=0
 for i in range(1 if slot else start,len(dates)):
  j=i-1-delay
  if j<0:curve.append(1.);exp.append(0);ledger.append(np.zeros(10));continue
  held=q*op[i]; v=cash+held.sum(); s=S[j].copy()
  if m in ('FZ','Dgate','Hybrid'):s &= E[j]&((q>0)|F[j])
  if slot:
   sell=held*(~s)
   budget=.1*(v-sell.sum()*(1-L))
   buy=s*(q==0)*budget/B
  else:
   t=s*.1 if m=='Equal' else W[j]*s*(1 if A[j] else .5)
   if m in ('T10','Hybrid','Regime') and not H[j]:t*=.75
   if m in ('T9','T10','Hybrid') and (m=='T9' or H[j]):
    t=np.maximum(t,np.minimum(t*cap,held/v))
   if m=='Band' or m=='T9' or (m in ('T10','Hybrid') and H[j]):
    t=np.where(s&(abs(t-held/v)<.01),held/v,t)
   if m=='Breadth' and S[j].sum()<5:t*=.5
   sell=np.maximum(held-v*t,0);buy=np.maximum(v*t-held,0)
  cash+=sell.sum()*L
  buy=np.minimum(buy,np.maximum(0,cash/(1 if legacy else B)-(np.cumsum(buy)-buy)))
  cash-=buy.sum()*B;mn=min(mn,cash)
  if not legacy:assert cash>=-1e-12
  q=(held-sell+buy)/op[i]
  end=q*cl[i]
  ledger.append((end-held*cl[i-1]/op[i]+sell*L-buy*B)/(curve[-1] if curve else 1))
  curve.append(cash+end.sum());exp.append(end.sum()/curve[-1])
 ix=dates[1 if slot else start:]
 r=pd.Series(curve,index=ix).pct_change().fillna(curve[0]-1)
 assert np.max(abs(np.sum(ledger,axis=1)-r.values))<1e-10
 return r,pd.Series(exp,index=ix),pd.DataFrame(ledger,index=ix,columns=coins),mn
def stats(r):
 x=np.r_[1,(1+r).cumprod()];p=np.maximum.accumulate(x);d=x/p-1
 g=x[-1]**(365.25/len(r))-1
 u=np.arange(len(x));dur=(u-np.maximum.accumulate(np.where(d>=0,u,0))).max()
 return np.array([g*100,d.min()*100,r.mean()/r.std()*np.sqrt(365),-g/d.min() if d.min()<0 else np.nan,dur,(x[-1]-1)*100])
models='V7 Equal D FZ T9 T10 Regime Band Breadth Dgate Hybrid'.split()
base={m:run(m) for m in models}
def cut(r):return r.loc['2022-10-01':]
print('CAGR MDD Sharpe Calmar underwater cumulative')
for m in ['V7','FZ']:
 for t in ['2024-09','2025']:print(m,t,stats(base[m][0].loc[t:]).round(4))
for m in ['D','Equal']:
 a0=run(m,legacy=True);print('legacy',m,stats(a0[0]).round(4),a0[-1])
# Top 3% completed V7 signal runs by gross return. Sum daily self-financing
# P&L divided by prior close equity (including exit), not terminal wealth attribution.
events=[]
for k in range(10):
 i=start
 while i<len(dates):
  if not S[i-1,k]:i+=1;continue
  h=i
  while i<len(dates) and S[i-1,k]:i+=1
  if i<len(dates):events.append((op[i,k]/op[h,k]-1,k,h,i))
top=sorted(events,reverse=True)[:int(np.ceil(.03*len(events)))]
def gain(m):return sum(base[m][2].loc[dates[h]:dates[i]].iloc[:,k].sum() for _,k,h,i in top)
print('episodes',len(events),len(top))
print('model | stats | recent% exposure% retention% | CAGR25 CAGR50 delayedCAGR | annual returns 23-26')
for m in models:
 r=cut(base[m][0])
 print(m,*stats(r).round(3),round(stats(r.loc['2025':])[-1],2),round(cut(base[m][1]).mean()*100,2),round(100*gain(m)/gain('V7'),2),*[round(stats(cut(run(m,b,d)[0]))[0],2) for b,d in [(25,0),(50,0),(9,1)]],*[round(stats(r.loc[str(y)])[-1],2) for y in range(2023,2027)])
for m in ['FZ','Dgate','Hybrid']:
 for lag in (1,2,3):print('lag/recent',m,lag,stats(run(m,lag=lag)[0].loc['2025':]).round(3))
for cap in (1,1.25,1.5,2):print('cap',cap,stats(run('T10',cap=cap)[0]).round(3))
# Compare every non-D specification with D. Paired circular bootstrap with
# exact path length and one-sided centered maximum log-return test.
X=np.column_stack([cut(base[m][0]) for m in models])
Y=np.log1p(X); ref=models.index('D')
obs=(Y-Y[:,ref,None]).mean(0)
def sr(x):return x.mean(axis=1)/x.std(axis=1,ddof=1)*np.sqrt(365)
for size in [10,20,60]:
 rng=np.random.default_rng(20261220); n=len(X); ds=[]; dd=[]; mx=[]
 for _ in range(100):
  ix=((rng.integers(n,size=(100,(n+size-1)//size,1))+np.arange(size))%n).reshape(100,-1)[:,:n]
  z=Y[ix]; avg=z.mean(1);mx.extend((avg-avg[:,ref,None]-obs).max(1))
  sharp=sr(X[ix]);ds.extend(sharp-sharp[:,ref,None])
  path=z.cumsum(1)
  dd.extend(np.expm1((path-np.maximum(0,np.maximum.accumulate(path,axis=1))).min(1)))
 print('block',size,'Sharpe delta CI / P(MDD deeper than 20%) / adjusted p')
 for k,m in enumerate(models):
  print(m,*np.quantile(np.array(ds)[:,k],[.025,.975]).round(4),round(np.mean(np.array(dd)[:,k]<-.2),4),round((1+sum(np.array(mx)>=obs[k]))/10001,4))
# Timing diagnostic, no blind OOS claims. Exposure match via static cash dilution.
for m in ('FZ','Dgate','Hybrid','T10'):
 ix=cut(base[m][1]).mean()/cut(base['D'][1]).mean()
 print('exposure scaled D for',m,stats(cut(base['D'][0])*ix).round(3))
 print('ETF available window',m,stats(base[m][0].loc['2024-09':]).round(3))
for year in [2024,2025,2026]:
 r=cut(base['D'][0]); train=r.index.year<year
 k=np.argmax(sr(X[train].T))
 print('expanding retrospective',year,models[k],stats(X[r.index.year==year,k]).round(3))
