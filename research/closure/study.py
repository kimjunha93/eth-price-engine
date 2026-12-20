from sim import *
from scipy.stats import norm as gaussian, skew,kurtosis
from itertools import combinations
from math import comb
import sys,platform,scipy,sklearn
outdir=root/'results';outdir.mkdir(exist_ok=True)
def save(name,df):df.to_csv(outdir/(name+'.csv'),float_format='%.10g')
def growth(r):return np.expm1(np.log1p(r).mean(axis=0)*365.25)
def sr(r):return np.sqrt(365)*r.mean(0)/r.std(0,ddof=1).clip(1e-15)
def metrics(r,models):
 if r.ndim==1:r=r[:,None]
 T=len(r);nav=np.vstack([np.ones(r.shape[1]),(1+r).cumprod(0)]);dd=nav/np.maximum.accumulate(nav,axis=0)-1
 D=-dd.min(0);g=growth(r);i=np.arange(T+1)[:,None]
 u=i-np.maximum.accumulate(i*(dd>=-1e-12),axis=0)
 return pd.DataFrame(dict(G=g,D=D,S=sr(r),Calmar=g/D.clip(1e-15),duration=u.max(0),ongoing=u[-1],total=nav[-1]-1,Sortino=r.mean(0)*np.sqrt(365)/np.sqrt((r.clip(max=0)**2).mean(0)).clip(1e-15),worst=r.min(0)),index=list(models))
def tail(a,z):
 idx,configs,o,c,*_=a;s=configs['V7'][1][2:-1]>0
 events=[]
 for k in range(10):
  arr=np.diff(np.r_[0,s[:,k]*1])
  for i,j in zip(np.flatnonzero(arr==1),np.flatnonzero(arr==-1)):
   events.append((o[j+3,k]/o[i+3,k]-1,k,i,j))
 top=sorted(events,reverse=True)[:int(np.ceil(len(events)*.03))]
 vals=np.array([z['pn'][i:j+1,:,k].sum(0) for _,k,i,j in top])
 assert vals[:,0].sum()>0
 save('episodes',pd.DataFrame(vals,index=[f'{coins[k]}_{idx[i].date()}_{idx[j].date()}' for _,k,i,j in top],columns=configs.keys()))
 return vals.sum(0)/vals[:,0].sum()
def boot(r,models):
 # Counts of sampled circular blocks, last fragment trimmed. All models share draws.
 y=np.log1p(r);T,M=y.shape;df=pd.DataFrame(index=models)
 for b in [10,20,60]:
  rng=np.random.default_rng(20261220)
  cs=np.vstack([np.zeros(M),np.vstack([y,y[:b]]).cumsum(0)])
  sums=cs[b:b+T]-cs[:T];blocks,rem=divmod(T,b)
  means=[];draw=[]
  for _ in range(100):
   starts=rng.integers(T,size=(100,blocks+1))
   n=starts[:,-1]
   means.append((sums[starts[:,:blocks]].sum(1)+cs[n+rem]-cs[n])/T)
   if b==20:
    ix=((starts[:,:,None]+np.arange(b))%T).reshape(100,-1)[:,:T]
    sub=y[:,[models.index(k) for k in ('V7','FZ','Dgate','Hybrid')]][ix].cumsum(1)
    draw.append(np.expm1((sub-np.maximum(0,np.maximum.accumulate(sub,axis=1))).min(1)))
  if draw:save('pathDD',pd.DataFrame(np.quantile(np.vstack(draw),[.025,.5,.975],axis=0),index=['q025','q50','q975'],columns=['V7','FZ','Dgate','Hybrid']))
  means=np.vstack(means)
  if b==20:df['loG'],df['hiG']=np.quantile(np.expm1(365.25*means),[.025,.975],axis=0)
  for ref in ['V7','FZ']:
   k=models.index(ref);d=y.mean(0)-y[:,k].mean();d[k]=0
   delta=means-means[:,k,None]
   mx=(delta-d).max(1)
   df[f'p_{ref}_{b}']=(1+(mx[:,None]>=d).sum(0))/10001
   if b==20:
    df['lowDiff'+ref],df['highDiff'+ref]=np.quantile(delta*365.25,[.025,.975],axis=0)
 return df
def cv(r,models,idx):
 # CSCV on 8 contiguous groups of realized returns. PBO reflects entire rule search.
 ids=np.arange(len(r));groups=np.array_split(ids,8);rows=[]
 for sub in combinations(range(8),4):
  t=np.concatenate([groups[k] for k in sub]);o=np.setdiff1d(ids,t)
  j=sr(r[t]).argmax();v=sr(r[o]);rank=((v<v[j]).sum()+.5*(v==v[j]).sum())/len(models)
  rows.append([str(sub),models[j],v[j],rank])
 pbo=pd.DataFrame(rows,columns=['train','winner','testSharpe','testRank'])
 save('cscv',pbo);print('PBO',np.mean(pbo.testRank<=.5))
 rows=[]
 for tag in ['expanding','rolling365','purged20']:
  for yr in [2024,2025,2026]:
   test=ids[idx.year==yr];train=ids[ids<test[0]]
   if tag=='rolling365':train=train[-365:]
   if tag=='purged20':train=ids[(ids<test[0]-20)|(ids>test[-1]+20)]
   j=sr(r[train]).argmax()
   rows.append([tag,yr,models[j],sr(r[train])[j],sr(r[test])[j],np.prod(1+r[test,j])-1])
 save('folds',pd.DataFrame(rows,columns=['design','year','model','trainS','testS','testTotal']))
 # DSR benchmark assumes independent trials. Historical 1630-trial extension is a sensitivity only.
 d=sr(r)/np.sqrt(365);den=np.sqrt(np.maximum(1e-15,1-skew(r,axis=0)*d+(kurtosis(r,axis=0,fisher=False)-1)*d*d/4))
 def ds(n):
  k=d.std(ddof=1)*(.422784335*gaussian.ppf(1-1/n)+.577215665*gaussian.ppf(1-1/(n*np.e)))
  return gaussian.cdf((d-k)*np.sqrt(len(r)-1)/den)
 return ds(len(models)),ds(len(models)+1630)
def score(x):
 clip=lambda v:v.replace([np.inf,-np.inf],np.nan).fillna(0).clip(0,1)
 pts=pd.DataFrame(index=x.index)
 pts['growth']=20*clip(x.G/.60);pts['dd']=20*clip(.2/x.D).where(x.D>0,20*(x.G>0))
 pts['sharpe']=15*clip(x.S/1.8);pts['calmar']=10*clip(x.Calmar.where(x.D>0)/3)
 pts['recent']=10*clip(x.recent/.25);pts['recovery']=5*clip(300/x.duration.clip(lower=1))
 pts['retention']=5*clip(x.R/.95)
 pts['cost']=5/3*sum(clip(x[k]/x.G.where(x.G>0)) for k in ['g25','g50','delay'])
 pts['stats']=2*(x.loG>0).astype(int)+3*(x.p_V7_20<.05).astype(int)
 pts['replay']=2*(x.err<1e-8).astype(int);pts['forward']=0
 pts['score']=pts.sum(axis=1);pts['noCalmar']=pts.score-pts.calmar
 save('points',pts);return pts.score
def study():
 a=make();idx,cfg,o,c,vol,H,A=a;m=list(cfg);T=len(idx)
 z=sim(a);r=z['r'];df=metrics(r,m)
 df['err']=replay(a,z);df['R']=tail(a,z);df['recent']=(1+r[idx.year>=2025]).prod(0)-1
 df['exposure']=z['ex'].mean(0);df['overDays']=(z['over']>1+1e-9).sum(0)
 b=z['buy'];s=z['sell'];den=np.vstack([np.ones(len(m)),z['curve'][:-1]])
 df['turnover']=((b+s).sum(2)/den).sum(0)*365.25/T;df['orders']=((b+s)>1e-12).sum((0,2))
 save('curve',pd.DataFrame(z['curve']*1e7,index=idx,columns=m))
 # All gross KRW transactions in a sparse lossless binary table
 i,j,k=np.nonzero(b+s)
 np.savez_compressed(outdir/'orders.npz',day=i.astype('uint16'),model=j.astype('uint16'),coin=k.astype('uint8'),gross=(b-s)[i,j,k]*1e7)
 save('contribution',pd.DataFrame((z['pn']*den[:,:,None]).sum(0),index=m,columns=coins))
 assert np.allclose((z['pn']*den[:,:,None]).sum((0,2)),df.total)
 for label,bp,delay in [('g25',25,0),('g50',50,0),('delay',9,1),('delay2',9,2)]:
  q=sim(a,bp,delay);df[label]=growth(q['r'])
  save(label,metrics(q['r'],m))
 for yr in range(2022,2027):df[str(yr)]=(1+r[idx.year==yr]).prod(0)-1
 for name,ms in [('ETF',idx>='2024-09-01'),('recent',idx>='2025-01-01'),('up',H[2:-1]),('down',~A[2:-1]),('mixed',A[2:-1]&~H[2:-1])]:
  save(name,metrics(r[ms],m))
  if name=='ETF':df['ETF_G']=growth(r[ms]);df['ETF_S']=sr(r[ms])
 q=sim(make(basic=True),old=True)
 save('identical_order',metrics(q['r'],m[:10]))
 up=make('upbit',basic=True);u=sim(up)
 save('upbit',metrics(u['r'],m[:10]))
 save('venue_difference',pd.DataFrame(c[3:]/up[3][3:]-1,columns=coins).describe())
 # Rebase to lowest core exposure through cash dilution, without leverage
 match=df.loc[['V7','D','FZ','Dgate','Hybrid'],'exposure'].min()
 save('cashmatch',metrics(r*np.minimum(1,match/df.exposure.values),m))
 # Repeat the worst observed one-day return of each selected path immediately after it occurs.
 stress=np.array([np.insert(v,v.argmin(),v.min()) for v in r.T]).T
 save('repeatWorst',metrics(stress,m))
 df=df.join(boot(r,m));df['DSR'],df['DSRwide']=cv(r,m,idx)
 df['points']=score(df)
 vals=df[['G','S','g25','g50','delay']].values
 vals=np.c_[vals,-df.D,-df.turnover]
 df['pareto']=[not np.any((vals>=v).all(1)&(vals>v).any(1)) for v in vals]
 df['passes']=sum(v.astype(int) for v in [df.G>=.45,df.D<=.2,df.S>=1.8,df.Calmar>=2.25,df.R>=.95,df.duration<=300,df.recent>0])
 df['replace']=(df.p_FZ_20<.05)&(df.g25>df.loc['FZ','g25'])&(df.delay>df.loc['FZ','delay'])&(df.passes==7)
 save('models',df)
 print(df.sort_values('points',ascending=False)[['G','D','S','duration','R','g25','delay','p_FZ_20','points','passes','replace']].head(10))
 print('replace',df.index[df["replace"]].tolist())
if __name__=='__main__':study()
