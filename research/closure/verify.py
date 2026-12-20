"""Second implementation for the three decision models and saved order replay."""
import pandas as pd,numpy as np,math,hashlib,json,sys
from pathlib import Path
p=Path(__file__).parent
v=p/'results'
coins='BTC ETH XRP SOL DOGE ADA AVAX LINK TRX BCH'.split()
def data(name):return pd.read_csv(p.parent/'final-synthesis/data'/name,parse_dates=['date']).sort_values('date').set_index('date')
def flags(venue):
 a=pd.read_csv(p.parent/'v7-deep-audit/data'/(venue+'_daily.csv'),parse_dates=['date'])
 z={}
 for k in coins:
  t=a[a.coin==k].set_index('date').sort_index()
  x=t.close.tolist();pos=[];risk=[]
  for i,c in enumerate(x):
   if i==14:
    d=np.diff(x[:15]);g=d.clip(min=0).mean();l=(-d).clip(min=0).mean()
   elif i>14:
    g=(13*g+max(0,c-x[i-1]))/14;l=(13*l+max(0,x[i-1]-c))/14
   pos.append(i>=19 and c*20>sum(x[i-19:i+1]) and g>l)
   risk.append(1/max(.15,math.sqrt(365/20*sum(min(0,math.log(x[j]/x[j-1]))**2 for j in range(i-19,i+1)))) if i>=20 else 0)
  z[k]=t.assign(pos=pos,inv=risk)
 return {k:pd.concat({s:z[s][k] for s in coins},axis=1).sort_index().loc['2022-09-30':'2026-12-18'] for k in ['open','close','pos','inv']}
def alt(d,model,lag=2,blend=.5,bp=9,delay=0):
 e=data('etf_flows_eth.csv').total_net_flow_musd
 f=data('fng_daily.csv').value
 O,C,P,W=[d[k].values for k in ('open','close','pos','inv')]
 dt=d['open'].index
 q=np.zeros(10);bank=1.;nav=[]
 B=1.0004*(1+(bp-4)/1e4);L=.9996*(1-(bp-4)/1e4)
 for i in range(1,len(dt)):
  j=i-1-delay
  if j<0:nav.append(1.);continue
  mask=P[j].astype(bool)
  if model!='V7':
   et=e.loc[:dt[j]-pd.Timedelta(days=lag)].tail(25)
   sentiment=f.loc[:dt[j]-pd.Timedelta(days=1)].iloc[-1]
   mask &= ((len(et)<25) or (et.sum()>0)) & ((q>0)|(sentiment>15))
  dollars=O[i]*q
  if model=='FZblend':
   goal=mask*((1-blend)/10+blend*W[j]/sum(W[j]))*(bank+dollars.sum())
   reduce=np.maximum(0,dollars-goal)
   spend=np.maximum(0,goal-dollars)*B
  else:
   reduce=dollars*(~mask)
   spend=(mask&(q==0))*.1*(bank+sum(dollars)-(1-L)*reduce.sum())
  bank+=sum(reduce)*L
  if sum(spend)>bank and sum(spend)>0:spend*=max(bank,0)/sum(spend)
  bank-=sum(spend);q=(dollars-reduce+spend/B)/O[i];nav.append(bank+q@C[i])
 return np.array(nav)
def replay():
 x=pd.read_csv(v/'curve.csv',index_col=0)
 o=np.load(v/'orders.npz',allow_pickle=False)
 a=pd.read_csv(p.parent/'v7-deep-audit/data/bithumb_daily.csv')
 px=[a.pivot(index='date',columns='coin',values=k).loc[x.index,coins].values for k in ('open','close')]
 cash=np.full(len(x.columns),1e7);q=np.zeros((len(cash),10));err=0
 for i in range(len(x)):
  left,right=np.searchsorted(o_day,[i,i+1]);s=slice(left,right)
  j,k,w=orderModel[s],orderCoin[s],gross[s]
  np.add.at(cash,j,-w*np.where(w>0,1.0009002,.9991002))
  np.add.at(q,(j,k),w/px[0][i,k])
  assert cash.min()>-.001 and (q*px[0][i]).min()>-.001
  err=max(err,np.max(abs((cash+q@px[1][i])/x.iloc[i].values-1)))
 assert err<1e-8
 print('saved replay max relative error',err,'orders',len(gross))
if __name__=='__main__':
 hashes=json.loads((p/'inputs.json').read_text())
 for file,digest in hashes.items():assert hashlib.sha256((p/file).read_bytes()).hexdigest()==digest,file
 x=pd.read_csv(v/'curve.csv',index_col=0)/1e7
 o=np.load(v/'orders.npz',allow_pickle=False)
 o_day,orderModel,orderCoin,gross=[o[k] for k in ('day','model','coin','gross')]
 replay()
 rows=[]
 for venue in ['bithumb','upbit']:
  d=flags(venue)
  for m in ['V7','FZ','FZblend']:
   a=alt(d,m)
   if venue=='bithumb':
    err=np.max(abs(a/x[m].values-1));print(m,'independent max error',err);assert err<1e-8
   for lag,blend in ([(2,.5)] if m=='V7' else [(1,.5),(2,.5),(3,.5),(4,.5)]+([(2,.25),(2,.75)] if m=='FZblend' else [])):
    z=alt(d,m,lag,blend);n=np.r_[1,z];r=np.diff(n)/n[:-1]
    rows.append([venue,m,lag,blend,z[-1]**(365.25/len(z))-1,(n/np.maximum.accumulate(n)).min()-1,r.mean()/r.std(ddof=1)*365**.5])
 pd.DataFrame(rows,columns=['venue','model','lag','downsideMix','G','MDD','S']).to_csv(v/'secondary.csv',index=False)
