"""Post-selection diagnostics only. No re-ranking."""
from study import *
from forward import trade
from importlib.metadata import version
results=outdir
data=make()
idx,models,o,c,vol,H,A=data
core=['V7','FZ','FZblend','Both','Ensemble','Dgate','Hybrid']
t={k:models[k] for k in core}
a=(idx,t,o,c,vol,H,A)
z=sim(a);r=z['r'];n=len(r)
x=pd.read_csv(results/'curve.csv',index_col=0)
print('Duplicate series',x.columns[x.T.duplicated()].tolist())
print('Execution versions',sys.version.split()[0],*(k+'='+version(k) for k in ['numpy','scipy','pandas','scikit-learn']))
print('Min cash fraction',1-z['ex'].max())
print('Primary and diagnostic match',np.max(abs(z['curve']/(x[core].values/1e7)-1)))
assert np.max(abs(z['curve']/(x[core].values/1e7)-1))<1e-8
# Compare independent bootstrap intervals at the SAME time indices for raw paired differences
rows=[]
for b in [10,20,60]:
 rng=np.random.default_rng(20261220)
 records=[]
 for rep in range(100):
  ids=((rng.integers(n,size=(100,(n+b-1)//b,1))+np.arange(b))%n).reshape(100,-1)[:,:n]
  y=r[ids];s=y.mean(1)/y.std(1,ddof=1)*np.sqrt(365)
  path=np.log1p(y).cumsum(1);dd=np.expm1((path-np.maximum(0,np.maximum.accumulate(path,1))).min(1))
  g=np.expm1(path[:,-1]*365.25/n)
  records.append(np.stack([g-g[:,1,None],s-s[:,1,None],dd-dd[:,1,None],dd],2))
 draws=np.vstack(records)
 for i,k in enumerate(core):
  row=dict(model=k,block=b)
  for j,tag in enumerate(['dG','dS','dMDD','MDD']):
   row[tag+'_025'],row[tag+'_975']=np.quantile(draws[:,i,j],[.025,.975])
  row['fraction_dd_gt20']=np.mean(draws[:,i,3]<-.2)
  rows.append(row)
save('paired',pd.DataFrame(rows))
# Suppress three best completed asset-level episodes per model. No re-selection.
d=[];table=[]
for j,k in enumerate(core):
 spans=[]
 for h in range(len(coins)):
  qty=np.cumsum((z['buy'][:,j,h]-z['sell'][:,j,h])/o[3:,h])
  states=qty*c[3:,h]>1e-9
  toggle=np.diff(np.r_[0,states.astype(int)])
  for lo,hi in zip(np.flatnonzero(toggle==1),np.flatnonzero(toggle==-1)):
   spend=z['buy'][lo:hi+1,j,h].sum()*1.0009002
   pnl=z['sell'][lo:hi+1,j,h].sum()*.9991002-spend
   spans.append((pnl/spend,h,lo,hi))
 w,s,f,opt=t[k];u=s.copy()
 for ret,h,lo,hi in sorted(spans,reverse=True)[:3]:
  u[lo+2:hi+2,h]=0;table.append([k,coins[h],str(idx[lo].date()),str(idx[hi].date()),ret])
 d.append((w,u,f,opt))
save('removed',pd.DataFrame(table,columns=['model','coin','start','end','return']))
save('without3',metrics(sim((idx,dict(zip(core,d)),o,c,vol,H,A))['r'],core))
# Day-by-day freeze tests using explicitly separate trade logic.
for kind,k in [('V7','V7'),('FZ','FZ'),('blend','FZblend')]:
 state={};err=[]
 for i,day in enumerate(idx):
  j=i+2
  rec=dict(open=o[j+1],signal=t['V7'][1][j].astype(bool),etf=1 if (not t['V7'][1][j].any() or t['FZ'][1][j].any()) else -1,fng=50 if t['FZ'][2][j,0] else 0,mix=t['FZblend'][0][j])
  state=trade(state,rec,kind,9)
  err.append(abs((state['cash']+np.array(state['q'])@c[j+1])/x[k].iloc[i]-1))
 print('Forward logic',kind,max(err));assert max(err)<1e-8
# Regime dependence by annual subperiod and external assets. Exploratory only.
X=read(ext/'panel.csv')
daily=pd.DataFrame(r,index=idx,columns=core)
for k in ['GSPC','world','DX-Y.NYB','TNX','total']:
 series=X[k].dropna()
 daily[k]=np.log(series).diff().shift(freq='2D')
save('correlations',daily.corr())
print('Audit close')
