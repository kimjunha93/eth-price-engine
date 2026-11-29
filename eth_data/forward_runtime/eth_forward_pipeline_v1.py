"""Daily data refresh + frozen shadow-model audit. Never trades or promotes models.
Usage: python eth_forward_pipeline_v1.py DATA.csv OUTPUT_DIR [--refresh] [--local-registrations DIR]
An eligible local registration is NOT proof of external timely registration.
"""
import argparse, csv, hashlib, io, json, math, time, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path
import eth_forward_validation_v1 as frozen

PIN='6d81b11a4129b74aa33c2a04de8c2f3f7cd6a875468de0a329f83454a11bc2ee'
API='https://api.upbit.com/v1/candles/days'
KEYS=('opening_price','high_price','low_price','trade_price','candle_acc_trade_volume','candle_acc_trade_price')
COLS=('open','high','low','close','volume_eth','volume_krw')

def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def now(): return datetime.now(timezone.utc)
def write_new(p,b):
    with Path(p).open('xb') as f: f.write(b)
def json_new(p,x): write_new(p,(json.dumps(x,indent=2,allow_nan=False)+'\n').encode())
def pull(to):
    url=API+'?'+urllib.parse.urlencode({'market':'KRW-ETH','count':200,'to':to.strftime('%Y-%m-%dT%H:%M:%SZ')})
    for k in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={'Accept':'application/json'}),timeout=10) as r: a=json.load(r)
            if not isinstance(a,list) or not a: raise ValueError('empty/invalid API response')
            return a
        except (OSError,ValueError) as e:
            if k==2: raise RuntimeError('official Upbit API unavailable') from e
            time.sleep(2**k)

def validate_row(x):
    if x.get('market')!='KRW-ETH': raise ValueError('wrong market')
    t=datetime.fromisoformat(x['candle_date_time_utc']).replace(tzinfo=timezone.utc)
    if t.hour or t.minute or t.second: raise ValueError('non-daily candle')
    v=tuple(float(x[k]) for k in KEYS)
    o,h,l,c,vol,quote=v
    if not all(math.isfinite(a) for a in v) or min(o,h,l,c)<=0 or h<max(o,l,c) or l>min(o,h,c) or min(vol,quote)<0: raise ValueError('invalid OHLCV')
    return t.date(),v

def refresh(src,out,fetch=pull,clock=now):
    d,_=frozen.load(src); last=d.date.iloc[-1].date(); target=clock().date()-timedelta(days=1)
    if last>target: raise ValueError('unclosed source')
    overlap=max(last-timedelta(days=2),d.date.iloc[0].date()); to=datetime.combine(target+timedelta(days=1),datetime.min.time(),timezone.utc); observed={}; pages=[]
    for _ in range(200):
        page=fetch(to); pages.append(page); valid=[validate_row(x) for x in page]
        for day,v in valid:
            if day>target: continue
            if day in observed and observed[day]!=v: raise ValueError('conflicting API duplicates')
            observed[day]=v
        earliest=min(day for day,v in valid)
        if earliest<=overlap: break
        nxt=datetime.combine(earliest,datetime.min.time(),timezone.utc)
        if nxt>=to: raise ValueError('pagination stalled')
        to=nxt
    else: raise ValueError('pagination cap')
    for _,r in d.tail(3).iterrows():
        day=r.date.date()
        if day not in observed or not all(math.isclose(float(r[k]),v,rel_tol=1e-9,abs_tol=1e-8) for k,v in zip(COLS,observed[day])): raise ValueError('overlap mismatch; no silent revision')
    days=[last+timedelta(days=i) for i in range(1,(target-last).days+1)]
    if any(x not in observed for x in days): raise ValueError('missing closed days; no interpolation')
    raw=Path(src).read_bytes(); buf=io.StringIO(newline=''); w=csv.writer(buf,lineterminator='\r\n')
    for day in days: w.writerow([day.isoformat()+'T00:00:00',*observed[day]])
    if raw and not raw.endswith(b'\n'): raw+=b'\n'
    dest=out/'daily_snapshot.csv'; write_new(dest,raw+buf.getvalue().encode()); frozen.load(dest)
    json_new(out/'official_responses.json',pages)
    return dest,len(days)

def run(src,out,do_refresh=False,registrations=None):
    if sha(frozen.__file__)!=PIN: raise ValueError('frozen code hash mismatch')
    out.mkdir(parents=True,exist_ok=False)
    d,lines=frozen.load(src); added=0
    if do_refresh: src,added=refresh(src,out); d,lines=frozen.load(src)
    ep=frozen.extract(d); current=now(); last=d.date.iloc[-1].to_pydatetime(); close=last+timedelta(days=1); fresh=(close.date()==current.date()); eligible=frozen.snapshot(d,ep); window=close<=current<close+timedelta(minutes=10)
    report={'version':'forward_pipeline_v1','source':str(src),'input_sha256':sha(src),'canonical_sha256':frozen.sha(frozen.canonical(lines)),'code_sha256':PIN,'rows':len(d),'last_open_utc':last.isoformat(),'audited_utc':current.isoformat(),'added':added,'official_refresh':do_refresh,'fresh_closed_day':fresh,'historical_complete':sum(e['status']=='complete' for e in ep),'censored':sum(e['status']!='complete' for e in ep),'eligible_count':len(eligible),'active_episode':ep[-1] if ep and ep[-1]['status']=='end_data' else None,'timely_window':window,'registration':'not_created','external_timestamp_verified':False,'promotion':'never automatic'}
    if eligible and fresh and window and do_refresh:
        stamp=now()
        if close<=stamp<close+timedelta(minutes=10):
            payload={'version':frozen.VERSION,'asof':last.date().isoformat(),'registered_utc':stamp.isoformat(),'rows':len(d),'input_sha256':report['canonical_sha256'],'code_sha256':PIN,'forecasts':eligible}
            json_new(out/('registration_'+last.date().isoformat()+'.json'),payload)
            report['registration']='local_only_pending_external_timestamp'
    if registrations is not None:
        score=frozen.score(d,lines,ep,registrations);json_new(out/'local_score_unverified.json',score)
        report['local_score']={'completed_episodes':score['completed_episodes'],'scored_checkpoints':score['scored_checkpoints'],'missed':score['missed_eligible_checkpoints'],'external_timestamp_verified':False}
    json_new(out/'audit.json',report); return report

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('data',type=Path);p.add_argument('output',type=Path);p.add_argument('--refresh',action='store_true');p.add_argument('--local-registrations',type=Path);a=p.parse_args(); print(json.dumps(run(a.data,a.output,a.refresh,a.local_registrations),indent=2))
