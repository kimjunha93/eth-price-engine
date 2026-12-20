"""Run from repo root. Inputs are immutable snapshots. Long-only paper study."""
import numpy as np,pandas as pd,json,hashlib
from pathlib import Path
from scipy.cluster.hierarchy import linkage,leaves_list
from scipy.spatial.distance import squareform
from scipy.optimize import minimize,linprog
from sklearn.covariance import LedoitWolf
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
root=Path(__file__).resolve().parent
ext=root/'external'
raw=root.parent/'v7-deep-audit/data'
gates=root.parent/'final-synthesis/data'
coins='BTC ETH XRP SOL DOGE ADA AVAX LINK TRX BCH'.split()
start='2022-10-01'
end='2026-12-18'
def read(p):
 return pd.read_csv(p,index_col='date',parse_dates=True).sort_index()
def norm(x):
 x=np.maximum(x,0)
 return x/x.sum(axis=-1,keepdims=True)
def covmodels(x):
 # Re-estimate at the first signal date of each month using trailing 90 log returns
 cov=np.cov(x.T); shr=LedoitWolf().fit(x).covariance_
 sd=np.sqrt(cov.diagonal()); cor=cov/np.outer(sd,sd)
 def solve(C,kind):
  C=C*1000
  if kind=='RP':
   fun=lambda a:.5*a@C@a-np.log(a).sum()
   r=minimize(fun,np.ones(10),jac=lambda a:C@a-1/a,bounds=[(1e-7,None)]*10,method='L-BFGS-B')
  else:
   vol=np.sqrt(C.diagonal())
   def fun(a):
    if kind=='MaxDiv':return -(a@vol)/np.sqrt(a@C@a)
    return a@C@a
   r=minimize(fun,np.ones(10)/10,method='SLSQP',constraints=[dict(type='eq',fun=lambda a:a.sum()-1)],bounds=[(0,1)]*10,options={'ftol':1e-9})
  if not r.success:raise ArithmeticError((kind,r.message))
  return norm(r.x)
 order=leaves_list(linkage(squareform(np.sqrt(np.maximum(0,(1-cor)/2)),checks=False),method='single'))
 def divide(ids):
  if len(ids)<2:return np.eye(10)[ids[0]]
  l,r=np.array_split(ids,2)
  def variance(a):
   v=norm(1/sd[a]**2);return v@cov[np.ix_(a,a)]@v
  alpha=variance(r)/(variance(l)+variance(r))
  return alpha*divide(l)+(1-alpha)*divide(r)
 n=len(x)
 lp=linprog(np.r_[np.zeros(10),1,np.ones(n)/(.05*n)],A_ub=np.c_[-x,-np.ones(n),-np.eye(n)],b_ub=np.zeros(n),A_eq=[np.r_[np.ones(10),np.zeros(n+1)]],b_eq=[1],bounds=[(0,1)]*10+[(None,None)]+[(0,None)]*n,method='highs')
 assert lp.success
 return dict(RP=solve(cov,'RP'),HRP=divide(order),Shrink=solve(shr,'Min'),MinVar=solve(cov,'Min'),MaxDiv=solve(shr,'MaxDiv'),CVaR=lp.x[:10],Corr=norm(1/(sd*cor.clip(0).sum(1))))
def slow(r):
 # HMM fixed transitions and rolling past volatility emissions. Forward filter only.
 z=r.BTC/r.BTC.rolling(60).std().shift(1)
 p=np.array([.5,.5]);post=[]
 for u in z:
  if np.isfinite(u):
   s=np.array([.65,1.6]);p=(p@np.array([[.96,.04],[.1,.9]]))*np.exp(-.5*(u/s)**2)/s;p/=p.sum()
  post.append(p[0])
 xx=pd.concat([r.BTC.rolling(k).sum() for k in (5,20,60)]+[r.BTC.rolling(20).std(),r.mean(axis=1).rolling(10).sum()],axis=1)
 xx.columns=range(xx.shape[1])
 yy=(r.BTC.shift(-5).rolling(5).sum()>0).astype(int)
 ml=np.ones(len(r))*.5;last=None;alloc=[];month=None
 for i,t in enumerate(r.index):
  if t<pd.Timestamp(start)-pd.Timedelta(days=4):continue
  if t.month!=month:
   last=covmodels(r.iloc[i-89:i+1].values)
   j=np.arange(max(60,i-730),i-10);j=j[xx.iloc[j].notna().all(axis=1)]
   if len(j)>80:
    clf=make_pipeline(StandardScaler(),LogisticRegression(C=.1)).fit(xx.iloc[j],yy.iloc[j])
    pred=clf.predict_proba(xx.iloc[i:i+31])[:,1];ml[i:i+len(pred)]=pred
   month=t.month
  alloc.append((t,last))
 out={k:pd.DataFrame([v[k] for t,v in alloc],index=[t for t,v in alloc],columns=coins) for k in last}
 return out,pd.Series(post,index=r.index),pd.Series(ml,index=r.index)
def make(venue='bithumb',basic=False):
 a=read(raw/(venue+'_daily.csv'))
 assert not a.reset_index().duplicated(['date','coin']).any()
 def tab(k):return a.pivot(columns='coin',values=k)[coins].loc[:end]
 c=tab('close');o=tab('open');h=tab('high');l=tab('low');val=tab('value_quote')
 idx=pd.date_range(start,end);si=pd.date_range(idx[0]-pd.Timedelta(days=3),end)
 assert not c.reindex(pd.date_range('2022-03-11',end)).isna().any().any()
 assert ((l.loc[si]<=np.minimum(c.loc[si],o.loc[si]))&(h.loc[si]>=np.maximum(c.loc[si],o.loc[si]))&(l.loc[si]>0)).all().all()
 def wilder(x):
  v=x.dropna().copy();v.iloc[13]=v.iloc[:14].mean()
  return v.iloc[13:].ewm(alpha=1/14,adjust=False).mean()
 r=np.log(c).diff();ma=lambda n:c.rolling(n).mean()
 smooth=c.diff().apply(wilder).reindex(c.index)
 S=(c>ma(20))&(smooth>0)
 v20=r.rolling(20).std()*np.sqrt(365)
 inv=1/np.maximum(.15,np.sqrt(365*r.clip(upper=0).pow(2).rolling(20).mean()))
 W=inv.div(inv.sum(axis=1),axis=0);A=c.BTC>=ma(200).BTC;H=A&(c.BTC>ma(50).BTC)
 X=read(ext/'panel.csv')
 def asof(x,d,age=10):
  return pd.Series(x.dropna().reindex(si-pd.Timedelta(days=d),method='ffill',tolerance=pd.Timedelta(days=age)).values,index=si)
 et,bt=[read(gates/('etf_flows_'+k+'.csv')).total_net_flow_musd for k in ['eth','btc']]
 fear=read(gates/'fng_daily.csv').value
 def gate(ser,n=25,d=2):return ~(asof(ser.rolling(n).sum(),d)<=0)
 E=gate(et);B=gate(bt);F=~(asof(fear,1)<=15)
 def mat(x):
  if isinstance(x,(pd.DataFrame,pd.Series)):x=x.reindex(si).to_numpy()
  x=np.asarray(x,float)
  if x.ndim==1:x=x[:,None]
  x=np.broadcast_to(x,(len(si),10));assert np.isfinite(x).all()
  return x
 configs={}
 def add(name,weights=W,signal=S,scale=None,exit=True,entry=True,**opt):
  if scale is None:scale=np.where(A.loc[si],1,.5)
  configs[name]=(mat(weights)*mat(scale),mat(signal)*mat(exit),mat(entry),opt)
 add('V7',.1,scale=1,slot=True);add('Equal',.1,scale=1);add('D')
 add('FZ',.1,scale=1,slot=True,exit=E,entry=F)
 add('T9',winner=True,band=.01);add('T10',winner=True,band=.01,defense=True)
 add('Dgate',exit=E,entry=F);add('Hybrid',winner=True,defense=True,band=.01,exit=E,entry=F)
 add('BuyHold',.1,signal=True,scale=1,hold=True)
 add('BTC_hold',np.eye(10)[0:1],signal=True,scale=1,hold=True)
 if not basic:
  cov,post,ml=slow(r)
  for k,v in cov.items():add(k,v)
  add('InverseVol',(1/v20).div((1/v20).sum(axis=1),axis=0))
  add('HalfKelly',scale=(.5*r.mean(axis=1).rolling(90).mean()/r.mean(axis=1).rolling(90).var()).clip(0,1))
  add('VolTarget',scale=(.25/r.mean(axis=1).rolling(30).std()/np.sqrt(365)).clip(0,1))
  add('Cash20',scale=.8);add('NoBTCfilter',scale=1)
  add('RiskOff',scale=A.astype(float));add('Regime',defense=True)
  add('HighVol',scale=np.where(v20.BTC.loc[si]>.6,.5,1))
  add('HMM',scale=.5+.5*post);add('ML',scale=np.where(ml.loc[si]>.5,1,.5))
  z=r.BTC/r.BTC.rolling(60).std().shift(1)
  cusum=0;cp=[]
  for x in z.fillna(0):
   cusum=min(0,cusum+x+.25); cp.append(.5 if cusum<-3 else 1)
  add('ChangePoint',scale=pd.Series(cp,index=c.index))
  mom=c.pct_change(60,fill_method=None);strength=mom/v20
  add('MA',signal=S&(ma(20)>ma(50)));add('TimeMom',signal=mom>0)
  add('Rank',signal=S&(mom.rank(axis=1)>5));add('AdjMom',signal=S&(strength.rank(axis=1)>5))
  add('Breadth',scale=(.5+.5*S.sum(axis=1).ge(5))*(.5+.5*A))
  add('Strength',scale=(.5+strength.clip(0,.5)))
  add('Revert',signal=S|((c<ma(20)-2*c.rolling(20).std())&(c>ma(200))))
  add('Reentry',signal=S|((c.pct_change(10,fill_method=None).shift(1)<-.15)&(r>.05)))
  add('Vote',signal=(S.astype(int)+(mom>0).astype(int)+(ma(20)>ma(50)).astype(int))>=2)
  rel=(c.ETH/c.BTC).pct_change(20,fill_method=None)>0
  add('Rotation',weights=np.where(rel.loc[si].values[:,None],[.15,.35]+[.0625]*8,[.5,.2]+[.0375]*8))
  add('Large2',weights=np.array([[.5,.5]+[0]*8]))
  add('TurnoverTop5',signal=S&(val.rolling(30).mean().rank(axis=1)>5))
  add('Value',signal=S&(val>val.rolling(20).mean()))
  add('Volume',signal=S&(tab('volume')>tab('volume').rolling(20).mean()))
  atr=np.maximum(h-l,np.maximum(abs(h-c.shift()),abs(l-c.shift()))).rolling(14).mean()
  add('ATR',signal=S&(c>h.rolling(20).max()-3*atr))
  add('Trail',signal=S&(c>c.rolling(20).max()*.9))
  add('Crash',exit=r.BTC>-.07);add('Drawdown',dd=True)
  add('FastRestore',dd=True,restore=True)
  add('FZrisk',.1,scale=.5+.5*A,slot=True,exit=E,entry=F)
  add('FZdraw',.1,scale=1,slot=True,exit=E,entry=F,dd=True)
  add('FZdaily',.1,scale=1,exit=E,entry=F)
  add('FZblend',weights=.5*W+.05,scale=1,exit=E,entry=F)
  add('AttackDefense',weights=W.where(~H,.1),scale=.5+.5*A,exit=E,entry=F)
  add('ETFonly',exit=E);add('FearOnly',entry=F);add('BTCflow',exit=B,entry=F)
  add('Both',exit=E&B,entry=F);add('Either',exit=E|B,entry=F)
  add('Acceleration',exit=~(asof(et.rolling(25).sum().diff(5),2)<=0),entry=F)
  add('StrictETF',exit=asof(et.rolling(25).sum(),2)>0,entry=F)
  for n in [20,25,30]:
   for d in [1,2,3]:
    if n!=25 or d!=2:add(f'Flow{n}lag{d}',exit=gate(et,n,d),entry=~(asof(fear,max(1,d-1))<=15))
  for cap in (1,1.25,2):add('Cap'+str(cap),exit=E,entry=F,winner=True,defense=True,band=.01,cap=cap)
  for b in [0,.005,.01,.02]:
   add('Db'+str(b),exit=E,entry=F,band=b)
   add('Hb'+str(b),exit=E,entry=F,winner=True,defense=True,band=b)
  for k,opts in [('Week',dict(freq=7)),('Month',dict(freq=30)),('Event',dict(freq=-1)),('Minimum',dict(minimum=True)),('CostBand',dict(costband=True)),('Liquidity',dict(liquid=True))]:
   add(k,exit=E,entry=F,**opts)
  add('Ensemble',weights=.5*W+.05,scale=.75+.25*H,exit=E,entry=F,band=.01)
  macro={}
  macro["Dom"]=-X.dom.diff(20)
  for lag in (120,180):add("BIS"+str(lag),exit=~(asof(X.bis.dropna().diff(),lag,210)<=0))
  for k in ('total','stable','GSPC','world','DX-Y.NYB','TNX'):
   y=X[k].dropna();macro[k]=y.diff(20)*(-1 if k in ('TNX','DX-Y.NYB') else 1)
  macro['sopr']=X.sopr.rolling(7).mean()-1
  macro['fund']=.0003-X.fund.rolling(7).mean()
  macro['PairCap']=(X.eth/X.btc).diff(20)
  y=read(ext/'weekly.csv').oi.dropna()
  if len(y)>10:macro['OI']=y.diff(4)
  for coin in ['BTC','ETH']:
   mv=pd.Series(json.loads((root.parent.parent/f'market-data-v42/{coin}_mvrv_verified.json').read_text())['values'])
   mv.index=pd.to_datetime(mv.index);macro[coin+'MVRV']=mv.sort_index().astype(float)-1
  for k,y in macro.items():
   for d in [2,4]:add(k+str(d),exit=~(asof(y,d)<=0))
 return idx,configs,mat(o),mat(c),mat(val),mat(H)[:,0].astype(bool),mat(A)[:,0].astype(bool)
