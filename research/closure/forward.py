"""Offline daily capture from operator-supplied inputs. No orders or exchange keys."""
from pathlib import Path
import sys,json,hashlib,os,tempfile
import numpy as np,pandas as pd
from engine import coins,raw,gates,read,root
def digest(b):return hashlib.sha256(b).hexdigest()
def signature(x):return digest(json.dumps(x,sort_keys=True,allow_nan=False).encode())
def require(ok,reason):
 if not ok:raise ValueError(reason)
def feature(px):
 # Exact Wilder smoothing on each asset's own history
 values=[];iv=[]
 for k in coins:
  x=px[k].dropna();d=x.diff().dropna().copy()
  d.iloc[13]=d.iloc[:14].mean()
  values.append(bool(x.iloc[-1]>x.iloc[-20:].mean() and d.iloc[13:].ewm(alpha=1/14,adjust=False).mean().iloc[-1]>0))
  iv.append(1/max(.15,np.sqrt(365*np.mean(np.minimum(0,np.diff(np.log(x.iloc[-21:].values)))**2))))
 return values,(.05+.5*np.array(iv)/sum(iv)).tolist()
def panel(path):
 a=read(path/'bithumb_daily.csv');e=read(path/'etf_flows_eth.csv').total_net_flow_musd
 f=read(path/'fng_daily.csv').value
 require(e.index.is_unique and f.index.is_unique,'duplicate gate date')
 return [a.pivot(columns='coin',values=k)[coins] for k in ('open','close')]+[e,f]
def note(inputs,date,live):
 op,px,e,f=inputs
 s=date-pd.Timedelta(days=1);history=px.loc[:s]
 require(len(history)>200 and (history.loc[pd.date_range(s-pd.Timedelta(days=199),s)]>0).all().all(),'price gap')
 et=e.loc[:s-pd.Timedelta(days=2)].tail(25);fg=f.loc[:s-pd.Timedelta(days=1)].tail(1)
 require(len(et)==25 and (s-et.index[-1]).days<=7 and len(fg)==1 and (s-fg.index[-1]).days<=2 and np.isfinite(et).all() and np.isfinite(fg).all(),'stale indicators')
 flags,wt=feature(history)
 state=dict(day=str(date.date()),signal=flags,mix=wt,etf=float(et.sum()),fng=float(fg.iloc[-1]),etf_end=str(et.index[-1].date()),fear_end=str(fg.index[-1].date()),open=op.loc[date].tolist(),previous_close=history.loc[s].tolist())
 if live:state['source_history']=digest(history.to_csv().encode())
 require(min(state['open'])>0 and np.isfinite(state['open']).all(),'invalid open')
 return state
def trade(state,record,kind,bp,blocked=()):
 q=np.array(state.get('q',[0.]*10));cash=state.get('cash',1e7)
 px=np.array(record['open']);held=px*q;nav=held.sum()+cash
 B=1.0004*(1+(bp-4)/1e4);L=.9996*(1-(bp-4)/1e4)
 signal=np.array(record['signal'],bool)
 if kind!='V7':signal &= (record['etf']>0)&((record['fng']>15)|(q>0))
 for i in blocked:signal[i]=False
 if kind=='blend':
  goal=signal*nav*np.array(record['mix'])
  sell=(held-goal).clip(0);buy=(goal-held).clip(0)*B
 else:
  sell=held*(~signal)
  buy=(q==0)*signal*(nav-(1-L)*sell.sum())*.1
 cash+=sum(sell)*L
 if kind=='frozen':
  for j in range(10):
   buy[j]=min(buy[j],max(0,cash-sum(buy[:j])))
 elif sum(buy)>cash and sum(buy)>0:buy*=max(cash,0)/sum(buy)
 cash-=sum(buy)
 q=(held-sell+buy/B)/px
 require(cash>-.00001 and min(q)>=0,'negative position')
 return dict(q=q.tolist(),cash=float(cash),buy=buy.tolist(),proceeds=(sell*L).tolist())
def recordday(record,prev):
 accounts={}
 for model in ['V7','frozen','FZ','blend','V7order']:
  for bp in [9,25]:
   key=model+'_'+str(bp)
   prevstate=prev.get('accounts',{}).get(key,{})
   if model=='V7order':
    r={**record,'etf':1.,'fng':100.};kind='frozen'
   else:r=record;kind=model
   acc=trade(prevstate,r,kind,bp)
   acc['prevNAV']=float(np.dot(prevstate.get('q',[0]*10),record['previous_close'])+prevstate.get('cash',1e7))
   accounts[key]=acc
 return dict(event=record,accounts=accounts,previous=signature(prev))
def history(folder):
 prev={};rows=[]
 for file in sorted(folder.glob('????-??-??.json')):
  rec=json.loads(file.read_text());d=rec['event']['day']
  require(file.stem==d and d==str((pd.Timestamp('2027-01-01')+pd.Timedelta(days=len(rows))).date()),'missing date')
  require(signature(recordday(rec['event'],prev))==signature(rec),'replay failed')
  prev=rec;rows.append(rec)
 return rows
def capture(path,folder):
 now=pd.Timestamp.now(tz='Asia/Seoul');day=now.tz_localize(None).normalize()
 require(day>=pd.Timestamp('2027-01-01') and now.hour==0 and now.minute<15,'capture outside 00:00–00:14 KST window')
 folder.mkdir(exist_ok=True,parents=True);rows=history(folder)
 require(day==pd.Timestamp('2027-01-01')+pd.Timedelta(days=len(rows)),'gap or duplicate')
 files=['bithumb_daily.csv','etf_flows_eth.csv','fng_daily.csv']
 hashes={k:digest((path/k).read_bytes()) for k in files}
 rec=note(panel(path),day,True);rec['captured']=now.isoformat();rec['inputs']=hashes
 for k in files:
  b=(path/k).read_bytes();require(digest(b)==hashes[k],'source changed')
  target=folder/(hashes[k]+'.snapshot')
  if not target.exists():target.write_bytes(b)
  require(digest(target.read_bytes())==hashes[k],'snapshot conflict')
 item=recordday(rec,rows[-1] if rows else {})
 with (folder/(rec['day']+'.json')).open('x') as h:h.write(json.dumps(item,allow_nan=False))
 print(rec['day'],signature(item))
def diagnose(rows):
 # Each following morning marks the previous day's close.
 require(len(rows)>21,'need at least 21 marks')
 def path(model,bp=9,remove=False):
  key=model+'_'+str(bp)
  fills=[r['accounts'][key] for r in rows[:-1]]
  spans=[];pos={}
  for i,a in enumerate(fills):
   for j,(b,s) in enumerate(zip(a['buy'],a['proceeds'])):
    if b>0:pos[j]=(i,b)
    if s>0:
     first,cost=pos.pop(j);spans.append((s/cost-1,j,first,i))
  if remove:
   top=sorted(spans,reverse=True)[:3];state={};fills=[]
   for i,row in enumerate(rows[:-1]):
    rec=row['event']
    if model=='V7order':rec={**rec,'etf':1.,'fng':100.}
    state=trade(state,rec,'frozen',bp,[j for _,j,start,stop in top if start<=i<stop])
    fills.append(state)
  eq=np.r_[1e7,[a['cash']+np.dot(a['q'],r['event']['previous_close']) for a,r in zip(fills,rows[1:])]]
  r=eq[1:]/eq[:-1]-1
  return r,len(spans),min(eq/np.maximum.accumulate(eq)-1)
 def g(x):return np.expm1(np.mean(np.log1p(x),axis=-1)*365.25)
 a,b='frozen','V7order';x,n,d=path(a);y,_,e=path(b)
 rng=np.random.default_rng(20270101)
 ids=((rng.integers(len(x)-19,size=(2000,(len(x)+19)//20,1))+np.arange(20))%len(x)).reshape(2000,-1)[:,:len(x)]
 p=np.mean(g(x[ids])<=g(y[ids]))
 vals=[g(x)-g(y),np.sqrt(365)*(x.mean()/x.std(ddof=1)-y.mean()/y.std(ddof=1)),d-e,g(path(a,25)[0])-g(path(b,25)[0]),g(path(a,remove=True)[0])-g(path(b,remove=True)[0]),p]
 return dict(days=len(x),exits=n,P1_to_P6=list(map(float,vals)),enough=bool(len(x)>=365 and n>=60),automatic_promotion=False)
def test():
 with tempfile.TemporaryDirectory() as tmp:
  t=Path(tmp)
  for k in ('bithumb_daily.csv','etf_flows_eth.csv','fng_daily.csv'):(t/k).symlink_to((raw if k.startswith('bithumb') else gates)/k)
  x=panel(t);z=[]
  for day in pd.date_range('2026-10-01','2026-12-18'):
   r=recordday(note(x,day,False),z[-1] if z else {})
   z.append(r)
  print('HISTORICAL TEST ONLY',diagnose(z))
  for r in z[1:]:
   for a in r['accounts'].values():require(a['prevNAV']>0,'bad mark')
  require(not diagnose(z)['enough'],'sample bug')
if __name__=='__main__':
 if sys.argv[1:]==['test']:test()
 elif sys.argv[1]=='capture':capture(Path(sys.argv[2]),Path(sys.argv[3]))
 elif sys.argv[1]=='report':
  folder=Path(sys.argv[2]);rows=history(folder)
  for r in rows:
   for h in r['event']['inputs'].values():require(digest((folder/(h+'.snapshot')).read_bytes())==h,'bad snapshot')
  print(diagnose(rows))
 else:raise SystemExit('test | capture INPUT_DIR JOURNAL_DIR | report JOURNAL_DIR')
