"""Validated descriptive analysis intake; no model promotion, forecasts or orders."""
import csv, datetime as dt, hashlib, json, math, pathlib, subprocess, sys
UTC=dt.timezone.utc
SCALES=(.05,.10,.15,.20,.30,.40,.50)
BASE={'Upbit':('fb519ac7781fecc6c113d84c62734e1caba1bb79','7c54c22077e5d9f5feaec24d54abeb2149d55c2c'),'Bithumb':('120cb3171ecca941d8013b42f3631135a1ce4304','4aa28b7f52131535815db898194ea56db7452e30'),'Bitstamp':('7d2ffeb594abc81f8103b71230cf5677f1faa241','3f8d4359c241c3349298ac5ea0e9bcc2248372ea')}

def epoch(x):
    d=dt.datetime.fromisoformat(x.replace('Z','+00:00'));return int((d if d.tzinfo else d.replace(tzinfo=UTC)).timestamp())
def iso(t):return dt.datetime.fromtimestamp(t,UTC).isoformat()
def number(x):return None if x in ('',None) else float(x)
def blob_id(b):return hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()
def read_base(raw):
    import io
    return [[epoch(r['date']),*[number(r[k]) for k in ('open','high','low','close')],number(r.get('volume_eth')),number(r.get('volume_quote',r.get('volume_krw')))] for r in csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))]
def read_tail(p):
    if not p.exists():return []
    with p.open(newline='') as f:
        r=csv.reader(f);assert next(r)==['open_epoch_utc','open','high','low','close','volume_eth','volume_quote'];return [[int(x[0]),*[number(v) for v in x[1:]]] for x in r]
def validate(rows,step,offset,cut):
    if not rows or any(b[0]<=a[0] for a,b in zip(rows,rows[1:])):raise ValueError('empty/duplicate/unsorted')
    for t,o,h,l,c,v,q in rows:
        if t%step!=offset or t+step>cut or any(x is None or not math.isfinite(x) or x<=0 for x in (o,h,l,c)) or h<max(o,l,c) or l>min(o,h,c):raise ValueError('invalid OHLC/time')
        if any(x is not None and (not math.isfinite(x) or x<0) for x in (v,q)):raise ValueError('invalid volume')
def merge(base,tail,step,offset,cut):
    if not base or any(r[0]<=base[-1][0] for r in tail):raise ValueError('base rewrite')
    rows=sorted(base+tail);validate(rows,step,offset,cut);return rows
def consecutive(rows,step):
    i=len(rows)-1
    while i and rows[i][0]-rows[i-1][0]==step:i-=1
    return rows[i:]
def aggregate(rows,step,period,offset,cut):
    groups={}
    for r in rows:
        t=(r[0]-offset)//period*period+offset;groups.setdefault(t,[]).append(r)
    out=[]
    for t,a in groups.items():
        if t+period>cut or len(a)!=period//step or any(r[0]!=t+i*step for i,r in enumerate(a)):continue
        out.append([t,a[0][1],max(r[2] for r in a),min(r[3] for r in a),a[-1][4],None,None])
    return out
def structure(rows,step):
    if not rows:return {'status':'empty'}
    a=consecutive(rows,step);c=[r[4] for r in a];out={'rows':len(rows),'continuous_tail':len(a),'last_open':iso(a[-1][0]),'last_close':iso(a[-1][0]+step),'close':c[-1],'sma':{str(k):sum(c[-k:])/k if len(c)>=k else None for k in (5,10,20,50,100,200)},'observed_ranges':{str(k):[min(r[3] for r in a[-k:]),max(r[2] for r in a[-k:])] for k in (14,30,60,90,180,365) if len(a)>=k},'dc':{}}
    for scale in SCALES:
        state=0;hi=lo=0;p=[]
        for i,v in enumerate(c):
            if not state:
                if v>c[hi]:hi=i
                if v<c[lo]:lo=i
                if v>=c[lo]*(1+scale):state=1;hi=i
                elif v<=c[hi]*(1-scale):state=-1;lo=i
            elif state==1:
                if v>c[hi]:hi=i
                elif v<=c[hi]*(1-scale):p.append(['H',iso(a[hi][0]),c[hi],iso(a[i][0]+step)]);state=-1;lo=i
            else:
                if v<c[lo]:lo=i
                elif v>=c[lo]*(1+scale):p.append(['L',iso(a[lo][0]),c[lo],iso(a[i][0]+step)]);state=1;hi=i
        out['dc'][str(scale)]={'state':state,'confirmed_count':len(p),'last_confirmed':p[-4:]}
    return out

def run(snapshot,archive,out):
    raw=snapshot.read_bytes();snap=json.loads(raw);audit=json.loads((archive/'latest_audit.json').read_text());cut=epoch(snap['finished_utc'])
    if hashlib.sha256(raw).hexdigest()!=audit['snapshot_sha256'] or snap['finished_utc']!=audit['snapshot_finished_utc']:raise ValueError('snapshot/audit mismatch')
    report={'version':'eth-analysis-intake-v1','snapshot_sha256':audit['snapshot_sha256'],'asof_utc':snap['finished_utc'],'scope':'descriptive only; freshness recheck required on consumption; no forecasts','markets':{}}
    for m,pins in BASE.items():
        entry={};report['markets'][m]=entry
        for i,(kind,step) in enumerate((('daily',86400),('hourly',3600))):
            key=m+'_'+kind;z=audit['streams'][key];x=snap['markets'][m][kind]
            try:
                if z['status'] not in ('ok','gaps') or x['status']!='fresh':raise ValueError('upstream blocked or stale')
                if z['base_blob']!=pins[i]:raise ValueError('unexpected base hash')
                b=subprocess.check_output(['git','cat-file','blob',pins[i]])
                if blob_id(b)!=pins[i]:raise ValueError('base hash mismatch')
                base=read_base(b);off=x['offset_utc_seconds']
                if m=='Bithumb' and kind=='daily':
                    if off!=54000:raise ValueError('unexpected convention')
                    base=[r for r in base if r[0]%step==off]
                tail=read_tail(archive/(key+'.csv'))
                if len(base)!=z['base_rows'] or len(tail)!=z['overlay_total']:raise ValueError('audit count mismatch')
                rows=merge(base,tail,step,off,cut)
                if iso(rows[-1][0])!=z['last_open']:raise ValueError('audit last mismatch')
                expected=cut-(cut-off)%step-step
                if rows[-1][0]!=expected:raise ValueError('latest closed slot missing')
                entry[kind]={'status':'ok' if z['status']=='ok' else 'gaps','base_blob':pins[i],'price_only':m=='Bitstamp','structure':structure(rows,step)}
                if kind=='hourly':entry['four_hour']={'status':'derived_complete_groups_only','structure':structure(aggregate(rows,step,14400,0,cut),14400)}
                if kind=='daily':entry['weekly']={'status':'derived_complete_groups_only','structure':structure(aggregate(rows,step,604800,(4*86400+(off if off<=43200 else off-86400))%604800,cut),604800)}
            except Exception as e:entry[kind]={'status':'blocked','reason':str(e)}
        q=snap['markets'][m]['quote'];entry['quote_at_collection']=q
    report['all_streams_ok']=all(v[k]['status']=='ok' for v in report['markets'].values() for k in ('daily','hourly'))
    out.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n');return report['all_streams_ok']
def selftest():
    t=1795910400;s=3600;r=lambda i:[t+i*s,10.,12.,9.,11.,2.,21.];base=[r(0),r(1)];tail=[r(3),r(2)]
    rows=merge(base,tail,s,0,t+4*s);assert rows==[r(i) for i in range(4)]
    assert len(aggregate(rows,s,4*s,0,t+4*s))==1
    assert not aggregate(rows[:-1],s,4*s,0,t+4*s)
    assert len(consecutive([r(0),r(2),r(3)],s))==2
    for bad in ([r(1)], [r(2),r(2)], [r(4)], [[*r(2)[:3],13.,11.,2.,21.]]):
        try:merge(base,bad,s,0,t+4*s)
        except ValueError:pass
        else:raise AssertionError('invalid rows accepted')
    assert structure(rows,s)['sma']['5'] is None
    print('9 synthetic intake checks passed')
if __name__=='__main__':
    if sys.argv[1]=='--selftest':selftest()
    else:sys.exit(0 if run(pathlib.Path(sys.argv[1]),pathlib.Path(sys.argv[2]),pathlib.Path(sys.argv[3])) else 2)
