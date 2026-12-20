from engine import *
def sim(inputs,bp=9,delay=0,old=False):
 idx,models,o,c,vol,H,A=inputs
 M=len(models);T=len(idx);w,s,f=[np.stack(x) for x in list(zip(*models.values()))[:3]]
 def opt(k,default=False):return np.array([v[3].get(k,default) for v in models.values()])[:,None]
 slot,hold,win,defend,dd,restore,liquid,minimum,costband=map(opt,'slot hold winner defense dd restore liquid minimum costband'.split())
 cap=opt('cap',1.5);band=opt('band',0.);freq=opt('freq',1)
 B=(1.0004)*(1+(bp-4)*.0001);L=.9996*(1-(bp-4)*.0001)
 q=np.zeros((M,10));cash=np.ones((M,1));peak=prev=cash.copy()
 curve=np.zeros((T,M));ex=curve.copy();over=curve.copy();buys=np.zeros((T,M,10));sells=buys.copy();pn=buys.copy()
 def total(x):return x.sum(1,keepdims=True)
 for i in range(T):
  day=i+3;j=day-1-delay
  if j<0:
   curve[i]=1
   continue
  held=q*o[day];v=cash+total(held);p=held/v
  sig=(s[:,j]>0)&((f[:,j]>0)|(q>0))
  defense=defend & (not H[j])
  risk=dd & (prev/peak<.9) & ~(restore & H[j])
  t=w[:,j]*sig*np.where(defense,.75,1)*np.where(risk,.5,1)
  t=np.where(win&~defense,np.minimum(cap*t,np.maximum(t,p)),t)
  keep=(abs(t-p)<np.where(costband,2*bp/1e4*5,band))&~defense
  keep|=(freq<0)|((i%freq)!=0)
  t=np.where(keep&sig&(q>0),p,t)
  t=np.where(hold & (i>0),p,t)
  # constant slots in gross cash spend, scaled off NAV after exits
  t=np.where(slot & (q>0)&sig,p,t)
  over[i]=total(t).ravel()
  if not old:t=np.where(slot,t,t/np.maximum(1,total(t)))
  sale=np.maximum(held-v*t,0)
  sale=np.where(slot&sig,0,sale)
  buy=np.maximum(v*t-held,0)
  bud=v-total(sale)*(1-L)
  buy=np.where(slot,np.where((q==0)&sig,t*bud/B,0),buy)
  limit=vol[j]*.001/1e7
  sale=np.where(liquid,np.minimum(sale,limit),sale);buy=np.where(liquid,np.minimum(buy,limit),buy)
  sale=np.where(minimum&(sale<.0005),0,sale);buy=np.where(minimum&(buy<.0005),0,buy)
  sale=np.where(sale<1e-14,0,sale);buy=np.where(buy<1e-14,0,buy)
  cash+=total(sale)*L
  if old:buy=np.minimum(buy,np.maximum(0,cash/B-np.cumsum(buy,axis=1)+buy))
  else:buy*=np.minimum(1,np.maximum(cash,0)/B/np.maximum(total(buy),1e-30))
  cash-=total(buy)*B
  q=(held-sale+buy)/o[day]
  endv=q*c[day];nav=cash+total(endv)
  pn[i]=(endv-held*c[day-1]/o[day]+sale*L-buy*B)/prev
  curve[i]=nav.ravel();ex[i]=(total(endv)/nav).ravel()
  buys[i]=buy;sells[i]=sale
  peak=np.maximum(peak,nav);prev=nav
  assert cash.min()>-1e-10 and q.min()>=0 and nav.min()>0
 r=curve/np.vstack([np.ones(M),curve[:-1]])-1
 assert abs(pn.sum(2)-r).max()<1e-9
 return dict(r=r,curve=curve,ex=ex,pn=pn,buy=buys,sell=sells,over=over)
def replay(inputs,out):
 # independent cumulative inventory and cash from two-sided gross order notionals
 idx,models,o,c,*_=inputs
 b=out['buy'];s=out['sell']
 qty=np.cumsum((b-s)/o[3:,None,:],0)
 cash=1+np.cumsum((s*.9991002-b*1.0009002).sum(2),0)
 nav=cash+(qty*c[3:,None,:]).sum(2)
 err=np.max(abs(nav-out['curve'])/np.vstack([np.ones(len(models)),out['curve'][:-1]]),axis=0)
 assert cash.min()>-1e-8 and err.max()<1e-8
 return err
