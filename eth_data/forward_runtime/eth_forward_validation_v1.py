"""Frozen prospective shadow test, 5% dynamic low model; not a trading signal.
Commands: audit DATA; register DATA OUT.json; score DATA REGISTRATION_DIRECTORY OUT.json.
All dates UTC, input must preserve original archived rows exactly (newline normalized).
Commit each registration to a trusted timestamped append-only log before future outcomes.
Local files alone do not prove prior registration. No promotion is performed by this program.
"""
import sys, json, hashlib, math
from pathlib import Path
from datetime import datetime, timezone, timedelta
import pandas as pd
import numpy as np

VERSION='eth-forward-dynamic-v1'
CUTOFF='2026-11-29'
ARCHIVE_N=3346
ARCHIVE_LAST='2026-11-25'
ARCHIVE_CANONICAL='ab4df06d92586413d81ba09abd5b17c812a367785a35e0402fd955f848a1e832'
TH=.05
MODELS=['clipped','state_atr']
sha=lambda b:hashlib.sha256(b).hexdigest()
def canonical(lines):return ('\n'.join(lines)+'\n').encode()
def dump(p,x):
    with Path(p).open('x',encoding='utf8') as f:json.dump(x,f,indent=2,allow_nan=False)
def load(p):
    lines=Path(p).read_text().splitlines(); assert len(lines)>=ARCHIVE_N+1,'missing archive'
    assert sha(canonical(lines[:ARCHIVE_N+1]))==ARCHIVE_CANONICAL,'archive changed; no silent repair'
    d=pd.read_csv(p); d['date']=pd.to_datetime(d.date,utc=True); assert d.date.is_monotonic_increasing and not d.date.duplicated().any()
    assert (d.date==d.date.dt.floor('D')).all(); assert d.date.iloc[ARCHIVE_N-1].strftime('%Y-%m-%d')==ARCHIVE_LAST
    a=d[['open','high','low','close']]; assert np.isfinite(a).all().all() and (a>0).all().all()
    assert (d.high>=a.max(axis=1)).all() and (d.low<=a.min(axis=1)).all()
    assert (d.date.iloc[ARCHIVE_N-1:].diff().dropna()==pd.Timedelta(days=1)).all()
    assert (d.date.iloc[-1]+pd.Timedelta(days=1))<=pd.Timestamp.now(tz='UTC'),'unclosed daily candle'
    return d,lines

def extract(d):
    C=d.close.to_numpy(); L=d.low.to_numpy(); seg=d.date.diff().ne(pd.Timedelta(days=1)).cumsum().to_numpy(); dates=d.date.dt.strftime('%Y-%m-%d').tolist(); atr=np.full(len(d),np.nan); accel=atr.copy();warm=atr.copy()
    for _,s in d.groupby(seg):
        c=s.close; tr=pd.concat([s.high-s.low,(s.high-c.shift()).abs(),(s.low-c.shift()).abs()],axis=1).max(axis=1)
        atr[s.index]=tr.rolling(14).mean()/c;r=np.log(c).diff(3);accel[s.index]=r-r.shift(3);warm[s.index]=np.arange(len(s))+1
    episodes=[]; i=0; peak=None
    while i<len(d):
        if i==0 or seg[i]!=seg[i-1]:peak=None
        if warm[i]<90:i+=1;continue
        peak=C[i] if peak is None else max(peak,C[i])
        if C[i]>peak*(1-TH):i+=1;continue
        trough=C[i];low=np.inf;had=False;cp=[];seen=set();status='end_data';j=i;end=min(i+120,len(d)-1)
        for j in range(i+1,end+1):
            if seg[j]!=seg[i]:status='gap';break
            low=min(low,L[j]);new=C[j]<trough;trough=min(trough,C[j]);reb=C[j]/trough-1
            if reb>=.15:status='complete';break
            if new:st='failed_rebound' if had else ('accelerating_low' if accel[j]<=0 else 'decelerating_low');had=False
            elif reb>=.05:st='rebound';had=True
            else:st='consolidation'
            if st not in seen:
                cp.append(dict(t=j,date=dates[j],state=st,seen_low=float(low),close=float(C[j]),atr=float(atr[j])));seen.add(st)
        else:
            if end==i+120:status='cap'
        episodes.append(dict(i=i,j=j,date=dates[i],end=dates[j],status=status,origin=float(C[i]),low=float(low) if np.isfinite(low) else None,checkpoints=cp))
        peak=C[j] if status=='complete' else None;i=j+1
    return episodes

def forecast(e,q,episodes):
    tr=[a for a in episodes if a['status']=='complete' and a['j']<e['i']]
    past=[(a,b) for a in episodes if a['status']=='complete' and a['j']<q['t'] for b in a['checkpoints'] if b['state']==q['state']]
    if len(tr)<5 or len(past)<5:return None
    initial=e['origin']*np.exp(np.median([np.log(a['low']/a['origin']) for a in tr])); base=min(initial,q['seen_low']);w=len(past)/(len(past)+10)
    y=np.array([np.log(a['low']/b['close']) for a,b in past]); scale=np.clip(q['atr']/np.array([b['atr'] for a,b in past]),.5,2)
    raw=q['close']*np.exp(np.median(y*scale)); candidate=min(q['seen_low'],np.exp((1-w)*np.log(base)+w*np.log(raw)))
    return {'origin':e['date'],'checkpoint':q['date'],'state':q['state'],'train_origin':len(tr),'train_state':len(past),'pred':{'clipped':float(base),'state_atr':float(candidate)}}

def snapshot(d,episodes):
    t=len(d)-1; out=[]
    for e in episodes:
        if e['date']<CUTOFF or e['status']!='end_data':continue
        for q in e['checkpoints']:
            if q['t']==t:
                f=forecast(e,q,episodes)
                if f:out.append(f)
    return out

def score(d,lines,episodes,folder):
    by_date={e['date']:e for e in episodes}; seen=set(); rows=[]; unresolved=[]; audit=[]
    for p in sorted(Path(folder).glob('registration_*.json')):
        a=json.loads(p.read_text()); assert a['version']==VERSION and a['code_sha256']==sha(Path(__file__).read_bytes())
        n=a['rows']; assert ARCHIVE_N<=n<=len(d); assert sha(canonical(lines[:n+1]))==a['input_sha256']; assert a['asof']==d.date.iloc[n-1].strftime('%Y-%m-%d')
        dt=datetime.fromisoformat(a['registered_utc']); close=d.date.iloc[n-1].to_pydatetime()+timedelta(days=1); assert close<=dt<close+timedelta(minutes=10)
        expect=snapshot(d.iloc[:n],extract(d.iloc[:n])); assert a['forecasts']==expect,'prediction does not reproduce'
        for f in a['forecasts']:
            key=(f['origin'],f['checkpoint']); assert key not in seen;seen.add(key);e=by_date[f['origin']]
            if e['status']!='complete':unresolved.append(dict(**f,status=e['status']));continue
            assert e['end']>f['checkpoint']; y=e['low']; rows.append(dict(**f,truth=y,end=e['end']))
        audit.append(a['asof'])
    expected=set()
    for e in episodes:
        if e['date']<CUTOFF:continue
        for q in e['checkpoints']:
            if e['status']!='end_data' and q['t']>=e['j']:continue
            if forecast(e,q,episodes):expected.add((e['date'],q['date']))
    missed=sorted(expected-seen)
    group={}
    for r in rows:group.setdefault(r['origin'],[]).append(r)
    ordered=[group[k] for k in sorted(group)]; metrics={}; losses={}
    for m in MODELS:
        z=np.array([[np.mean([abs(r['pred'][m]/r['truth']-1) for r in g]),np.mean([abs(math.log(r['pred'][m]/r['truth'])) for r in g])] for g in ordered]);losses[m]=z
        metrics[m]=dict(n=len(z),rel=float(z[:,0].mean()),log=float(z[:,1].mean()),p90=float(np.quantile(z[:,0],.9))) if len(z) else None
    ci=None; n=len(ordered)
    if n>=30:
        diff=losses['clipped']-losses['state_atr']; rng=np.random.default_rng(43); ix=(rng.integers(0,n,size=(5000,(n+2)//3,1))+np.arange(3))%n; ci=np.quantile(diff[ix.reshape(5000,-1)[:,:n]].mean(axis=1),[.025,.975],axis=0).tolist()
    return dict(version=VERSION,registered_days=audit,missed_eligible_checkpoints=missed,completed_episodes=n,scored_checkpoints=len(rows),unresolved=unresolved,metrics=metrics,paired_ci=ci,rows=rows,promotion='manual audit only; never automatic',external_timestamp_verification='not performed by local runner')

if __name__=='__main__':
    cmd,p,*args=sys.argv[1:]; d,lines=load(p); ep=extract(d); day=d.date.iloc[-1].strftime('%Y-%m-%d'); now=datetime.now(timezone.utc)
    if cmd=='audit':print(json.dumps(dict(version=VERSION,rows=len(d),last=day,archive_canonical_sha256=ARCHIVE_CANONICAL,code_sha256=sha(Path(__file__).read_bytes()),completed=sum(e['status']=='complete' for e in ep),censored=sum(e['status']!='complete' for e in ep),eligible_forecasts=snapshot(d,ep)),indent=2))
    elif cmd=='register':
        assert day>=CUTOFF,'pre-registration data only'; close=d.date.iloc[-1].to_pydatetime()+timedelta(days=1);assert close<=now<close+timedelta(minutes=10),'not fresh enough for forward registration'
        dump(args[0],dict(version=VERSION,asof=day,registered_utc=now.isoformat(),rows=len(d),input_sha256=sha(canonical(lines)),code_sha256=sha(Path(__file__).read_bytes()),forecasts=snapshot(d,ep)))
    elif cmd=='score':dump(args[1],score(d,lines,ep,args[0]))
    else:raise ValueError(cmd)
