"""Read-only recent ETH data; separate from frozen forward protocol."""
import datetime as dt, json, math, pathlib, sys, time, urllib.request
UTC=dt.timezone.utc
BASE={'Upbit':'https://api.upbit.com/v1/','Bithumb':'https://api.bithumb.com/v1/','Bitstamp':'https://www.bitstamp.net/api/v2/'}

def now(): return int(time.time())
def iso(t): return dt.datetime.fromtimestamp(t,UTC).isoformat()
def utc(s):
    x=dt.datetime.fromisoformat(s.replace('Z','+00:00'))
    return int((x if x.tzinfo else x.replace(tzinfo=UTC)).timestamp())
def get(url):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={'Accept':'application/json','User-Agent':'ETH-price-research/1'}),timeout=12) as r: return json.load(r)
        except (OSError,ValueError):
            if attempt==2: raise
            time.sleep(2**attempt)
def candles(m,raw,step,cut):
    if m=='Bitstamp':
        if raw['data']['pair'].upper()!='ETH/USD': raise ValueError('wrong pair')
        source=raw['data']['ohlc']
        rows=[[int(r['timestamp']),*[float(r[k]) for k in ('open','high','low','close','volume')],None] for r in source]
    else:
        if any(r['market']!='KRW-ETH' for r in raw): raise ValueError('wrong pair')
        rows=[[utc(r['candle_date_time_utc']),*[float(r[k]) for k in ('opening_price','high_price','low_price','trade_price','candle_acc_trade_volume','candle_acc_trade_price')]] for r in raw]
    rows.sort(); seen=set(); closed=[]
    for t,o,h,l,c,v,q in rows:
        if t in seen or t>cut or not all(math.isfinite(x) for x in (o,h,l,c,v)) or min(o,h,l,c)<=0 or h<max(o,l,c) or l>min(o,h,c) or v<0 or (q is not None and (not math.isfinite(q) or q<0)): raise ValueError('invalid/duplicate candle')
        seen.add(t)
        if t+step<=cut: closed.append([t,o,h,l,c,v,q])
    offsets={r[0]%step for r in closed}
    if not closed or len(offsets)!=1 or (m!='Bithumb' and offsets!={0}) or (m=='Bithumb' and not offsets.issubset({0,54000} if step==86400 else {0})): raise ValueError('empty or unexpected candle alignment')
    gaps=sum((b[0]-a[0])//step-1 for a,b in zip(closed,closed[1:])); age=cut-closed[-1][0]-step
    return {'rows':closed,'columns':['open_epoch_utc','open','high','low','close','volume_eth','volume_quote'],'count':len(closed),'offset_utc_seconds':next(iter(offsets)),'first_open':iso(closed[0][0]),'last_close':iso(closed[-1][0]+step),'missing_slots':gaps,'age_seconds':age,'status':'fresh' if age<step else 'stale','price_only':m=='Bitstamp'}
def quote(m,raw,cut):
    if m=='Bitstamp': p=float(raw['last']); t=int(raw['timestamp']); kind='ticker_timestamp'
    else:
        r=raw[0]
        if r['market']!='KRW-ETH': raise ValueError('wrong quote market')
        p=float(r['trade_price']); t=int(r['trade_timestamp'])//1000; kind='last_trade_timestamp'
    if not math.isfinite(p) or p<=0 or t>cut+5: raise ValueError('invalid quote')
    return {'price':p,'currency':'USD' if m=='Bitstamp' else 'KRW','timestamp':iso(t),'timestamp_kind':kind,'age_seconds':cut-t,'status':'fresh' if -5<=cut-t<=300 else 'stale'}
def reconcile(day,hour):
    out=[]; lookup={r[0]:r for r in hour['rows']}
    for d in day['rows']:
        hh=[lookup.get(d[0]+i*3600) for i in range(24)]
        if any(r is None for r in hh): continue
        vals=[hh[0][1],max(r[2] for r in hh),min(r[3] for r in hh),hh[-1][4],sum(r[5] for r in hh)]
        flags=[math.isclose(a,b,rel_tol=1e-8,abs_tol=1e-8) for a,b in zip(d[1:6],vals)]
        qmatch=None if d[6] is None or any(r[6] is None for r in hh) else math.isclose(d[6],sum(r[6] for r in hh),rel_tol=1e-8,abs_tol=1e-8)
        out.append({'date':iso(d[0]),'ohlc_match':all(flags[:4]),'base_volume_match':flags[4],'quote_volume_match':qmatch})
    return {'complete_days':len(out),'price_matches':sum(r['ohlc_match'] for r in out),'base_volume_matches':sum(r['base_volume_match'] for r in out),'days':out}
def run(out):
    out.mkdir(parents=True,exist_ok=False); report={'version':'eth-market-snapshot-v1','started_utc':iso(now()),'markets':{},'scope':'recent snapshots only; no historical merge, no model promotion, no forecast or orders'}
    for m,base in BASE.items():
        entry={};report['markets'][m]=entry
        for k,step in [('daily',86400),('hourly',3600),('quote',0)]:
            if m=='Bitstamp': suffix='ticker/ethusd/' if not step else f'ohlc/ethusd/?step={step}&limit=200&exclude_current_candle=true'
            else: suffix='ticker?markets=KRW-ETH' if not step else ('candles/days' if step==86400 else 'candles/minutes/60')+'?market=KRW-ETH&count=200'
            url=base+suffix
            try:
                raw=get(url); cut=now(); (out/f'{m}_{k}_raw.json').write_text(json.dumps(raw),encoding='utf-8')
                data=candles(m,raw,step,cut) if step else quote(m,raw,cut)
                entry[k]={'url':url,'retrieved_utc':iso(cut),**data}
            except Exception as e: entry[k]={'url':url,'status':'error','error':str(e)}
        if all('rows' in entry[k] for k in ('daily','hourly')): entry['reconciliation']=reconcile(entry['daily'],entry['hourly'])
    report['finished_utc']=iso(now()); report['all_fresh']=all(report['markets'][m][k]['status']=='fresh' for m in BASE for k in ('daily','hourly','quote'))
    (out/'latest.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    return report['all_fresh']
def selftest():
    t=1795910400 # 2026-11-29 UTC
    r={'market':'KRW-ETH','candle_date_time_utc':iso(t),'opening_price':10,'high_price':12,'low_price':9,'trade_price':11,'candle_acc_trade_volume':2,'candle_acc_trade_price':21}
    assert candles('Upbit',[r],3600,t+3600)['count']==1
    assert candles('Upbit',[r,dict(r,candle_date_time_utc=iso(t+3600))],3600,t+3601)['count']==1
    for bad in ([r,r],[dict(r,low_price=13)],[dict(r,market='KRW-BTC')]):
        try: candles('Upbit',bad,3600,t+3600)
        except ValueError: pass
        else: raise AssertionError('bad candle accepted')
    assert candles('Bithumb',[dict(r,candle_date_time_utc=iso(t-9*3600))],86400,t+15*3600)['offset_utc_seconds']==54000
    assert quote('Upbit',[dict(r,trade_timestamp=t*1000)],t+301)['status']=='stale'
    h=candles('Upbit',[dict(r,candle_date_time_utc=iso(t+i*3600)) for i in range(24)],3600,t+86400)
    d=candles('Upbit',[dict(r,candle_acc_trade_volume=48,candle_acc_trade_price=504)],86400,t+86400)
    assert reconcile(d,h)['price_matches']==reconcile(d,h)['base_volume_matches']==1
    print('8 assertions passed (synthetic fixtures only)')
if __name__=='__main__':
    if sys.argv[1]=='--selftest': selftest()
    else: sys.exit(0 if run(pathlib.Path(sys.argv[1])) else 2)
