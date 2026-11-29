"""Descriptive indicators and confirmed-pivot zones; no forecasts or trades."""
import datetime as dt, hashlib, json, math, pathlib, statistics as st, subprocess, sys
import eth_analysis_intake_v1 as a
import eth_structure_extras_v1 as ex
PERIODS=(5,10,20,50,60,100,120,200)

def avg(x):return sum(x)/len(x)
def smooth(x,n,alpha):
    if len(x)<n:return None
    v=avg(x[:n])
    for z in x[n:]:v+=alpha*(z-v)
    return v
def ema_series(x,n):
    y=[None]*(n-1)
    if len(x)<n:return [None]*len(x)
    v=avg(x[:n]);y.append(v)
    for z in x[n:]:v+=2/(n+1)*(z-v);y.append(v)
    return y
def indicators(rows):
    c=[r[4] for r in rows];h=[r[2] for r in rows];l=[r[3] for r in rows];n=len(c);p=c[-1]
    tr=[h[0]-l[0]]+[max(h[i]-l[i],abs(h[i]-c[i-1]),abs(l[i]-c[i-1])) for i in range(1,n)]
    atr=smooth(tr,14,1/14);diff=[b-a for a,b in zip(c,c[1:])];g=smooth([max(x,0) for x in diff],14,1/14);loss=smooth([max(-x,0) for x in diff],14,1/14)
    rsi=None if g is None else (50 if g==loss==0 else 100 if loss==0 else 100-100/(1+g/loss))
    e12=ema_series(c,12);e26=ema_series(c,26);mac=[x-y for x,y in zip(e12,e26) if x is not None and y is not None];sig=smooth(mac,9,2/10)
    bb=None
    if n>=20:
        m=avg(c[-20:]);s=st.pstdev(c[-20:]);bb={'mid':m,'lower':m-2*s,'upper':m+2*s,'percent_b':(p-m+2*s)/(4*s) if s else None,'bandwidth':4*s/m}
    def mid(k,end):return (max(h[end-k:end])+min(l[end-k:end]))/2 if end>=k else None
    def cloud(end):
        x,y,z=mid(9,end),mid(26,end),mid(52,end);return [(x+y)/2 if x is not None and y is not None else None,z]
    rv=[math.log(y/x) for x,y in zip(c,c[1:])]
    return {'rows':n,'close':p,'sma':{str(k):avg(c[-k:]) if n>=k else None for k in PERIODS},'ema':{str(k):smooth(c,k,2/(k+1)) for k in PERIODS},'atr14_wilder':atr,'atr_pct':atr/p*100 if atr is not None else None,'rsi14_wilder':rsi,'macd':{'line':mac[-1] if mac else None,'signal':sig,'histogram':mac[-1]-sig if sig is not None else None},'bb20_2':bb,'ichimoku':{'tenkan':mid(9,n),'kijun':mid(26,n),'cloud_at_last_bar':cloud(n-26),'projected_cloud_plus26_bars':cloud(n),'chikou_plot_value_26_bars_back':p if n>=27 else None},'realized_log_vol20_per_bar':st.pstdev(rv[-20:]) if len(rv)>=20 else None}
def zones(rows,limit=365):
    r=rows[-limit:];p=r[-1][4];piv=[]
    for i in range(2,len(r)-2):
        for k,kind,fn in ((2,'H',max),(3,'L',min)):
            v=r[i][k];win=[z[k] for z in r[i-2:i+3]]
            if v==fn(win) and win.count(v)==1:piv.append((v,kind,r[i][0],r[i+2][0]))
    groups=[]
    for x in sorted(piv):
        if not groups or x[0]>groups[-1][0][0]*1.01:groups.append([])
        groups[-1].append(x)
    z=[]
    for g in groups:
        lo,hi=g[0][0],g[-1][0];center=st.median(x[0] for x in g);visits=0;prev=False;bars=0
        for row in r:
            hit=row[3]<=hi and row[2]>=lo;visits+=int(hit and not prev);bars+=int(hit);prev=hit
        z.append({'low':lo,'high':hi,'center':center,'pivots':len(g),'high_pivots':sum(x[1]=='H' for x in g),'low_pivots':sum(x[1]=='L' for x in g),'visits':visits,'bars_touched':bars,'distance_pct':(center/p-1)*100,'side':'below' if hi<p else 'above' if lo>p else 'overlap'})
    return {'window_bars':len(r),'method':'unique +/-2 bar fractals, confirmed by two later closed bars; max cluster span 1%; touch not reversal','below':sorted([x for x in z if x['side']=='below'],key=lambda x:-x['center'])[:5],'above':sorted([x for x in z if x['side']=='above'],key=lambda x:x['center'])[:5],'overlap':[x for x in z if x['side']=='overlap']}
def monthly(rows,off,cut):
    groups={};shift=off if off<=43200 else off-86400
    for r in rows:
        d=dt.datetime.fromtimestamp(r[0]-shift,dt.timezone.utc);groups.setdefault((d.year,d.month),[]).append(r)
    out=[]
    for (y,m),g in groups.items():
        start=int(dt.datetime(y,m,1,tzinfo=dt.timezone.utc).timestamp())+shift;end=int(dt.datetime(y+(m==12),m%12+1,1,tzinfo=dt.timezone.utc).timestamp())+shift
        if end<=cut and len(g)==(end-start)//86400 and all(r[0]==start+i*86400 for i,r in enumerate(g)):out.append([start,g[0][1],max(r[2] for r in g),min(r[3] for r in g),g[-1][4],None,None])
    return out
def month_tail(rows):
    i=len(rows)-1
    while i>0:
        x,y=[dt.datetime.fromtimestamp(rows[j][0]+43200,dt.timezone.utc) for j in (i-1,i)]
        if (y.year-x.year)*12+y.month-x.month!=1:break
        i-=1
    return rows[i:]
def describe(rows,step=None):
    if not rows:return {'status':'empty'}
    r=a.consecutive(rows,step) if step else month_tail(rows)
    return {'status':'descriptive','last_open':a.iso(r[-1][0]),'indicators':indicators(r),'zones':zones(r),'structure_extras':ex.extras(r)}
def run(snapshot,archive,analysis,out):
    raw=snapshot.read_bytes();snap=json.loads(raw);audit=json.loads((archive/'latest_audit.json').read_text());status=json.loads(analysis.read_text());digest=hashlib.sha256(raw).hexdigest();cut=a.epoch(snap['finished_utc'])
    if digest!=audit['snapshot_sha256'] or digest!=status['snapshot_sha256'] or snap['finished_utc']!=status['asof_utc'] or snap['finished_utc']!=audit['snapshot_finished_utc']:raise ValueError('snapshot chain mismatch')
    report={'version':'eth-indicator-intake-v1','asof_utc':snap['finished_utc'],'snapshot_sha256':digest,'markets':{},'scope':'price indicators and reconciled KRW volume subset only; no VP or probability or forecast; freshness at use required'}
    for m,pins in a.BASE.items():
        entry={};report['markets'][m]=entry;native={}
        for i,(kind,step) in enumerate((('daily',86400),('hourly',3600))):
            key=m+'_'+kind
            try:
                z=audit['streams'][key];x=snap['markets'][m][kind];s=status['markets'][m][kind]
                if s['status']!='ok' or z['status']!='ok' or x['status']!='fresh' or z['base_blob']!=pins[i]:raise ValueError('upstream blocked')
                b=subprocess.check_output(['git','cat-file','blob',pins[i]])
                if a.blob_id(b)!=pins[i]:raise ValueError('base hash mismatch')
                base=a.read_base(b);off=x['offset_utc_seconds'];base=[r for r in base if r[0]%step==off] if m=='Bithumb' and kind=='daily' else base
                tail=a.read_tail(archive/(key+'.csv'));rows=a.merge(base,tail,step,off,cut)
                if len(base)!=z['base_rows'] or len(tail)!=z['overlay_total'] or len(rows)!=s['structure']['rows'] or a.iso(rows[-1][0])!=z['last_open'] or rows[-1][4]!=s['structure']['close'] or rows[-1][0]!=cut-(cut-off)%step-step:raise ValueError('audit mismatch')
                entry[kind]=describe(rows,step);native[kind]=rows
                if kind=='hourly':entry['four_hour']=describe(a.aggregate(rows,step,14400,0,cut),14400)
                else:
                    shift=off if off<=43200 else off-86400
                    entry['weekly']=describe(a.aggregate(rows,step,604800,(4*86400+shift)%604800,cut),604800);entry['monthly']=describe(monthly(rows,off,cut))
            except Exception as e:entry[kind]={'status':'blocked','reason':str(e)}
        entry['volume']=ex.volume(m,native['daily'],native['hourly']) if all(entry.get(k,{}).get('status')=='descriptive' for k in ('daily','hourly')) else {'status':'blocked_upstream'}
    report['all_native_ok']=all(v[k]['status']=='descriptive' for v in report['markets'].values() for k in ('daily','hourly'));out.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n');return report['all_native_ok']
def selftest():
    t=1795910400;s=86400;r=lambda i,p:[t+i*s,p,p+1,p-1,p,None,None];flat=[r(i,10.) for i in range(80)];x=indicators(flat)
    assert x['rsi14_wilder']==50 and x['atr14_wilder']==2 and x['macd']['histogram']==0
    assert x['bb20_2']['percent_b'] is None and x['sma']['200'] is None
    assert x['ichimoku']['cloud_at_last_bar']==[10.,10.]
    assert indicators([r(i,10.+i) for i in range(80)])['rsi14_wilder']==100
    assert indicators([r(i,100.-i) for i in range(80)])['rsi14_wilder']==0
    assert indicators(flat[:10])['rsi14_wilder'] is None
    assert not monthly(flat[:10],0,t+10*s)
    assert len(monthly(flat,0,t+80*s))==2
    assert describe([flat[0],flat[2],flat[3]],s)['indicators']['rows']==2
    assert not zones(flat)['below'] and not zones(flat)['above']
    print('10 synthetic indicator assertions passed')
if __name__=='__main__':
    if sys.argv[1]=='--selftest':selftest()
    else:sys.exit(0 if run(*map(pathlib.Path,sys.argv[1:5])) else 2)
