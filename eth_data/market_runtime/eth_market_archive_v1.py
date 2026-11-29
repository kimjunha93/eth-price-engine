"""Append-only ETH archive overlay on pinned historical Git blobs. No trading."""
import csv, hashlib, io, json, math, pathlib, subprocess, sys, tempfile
from eth_market_snapshot_v1 import utc, iso, get, candles
from eth_upbit_bridge_v1 import bridge, save_evidence
ROOT=pathlib.Path('eth_data')
BASE={'Upbit':('Upbit_ETHKRW','fb519ac7781fecc6c113d84c62734e1caba1bb79','7c54c22077e5d9f5feaec24d54abeb2149d55c2c'), 'Bithumb':('Bithumb_ETHKRW','120cb3171ecca941d8013b42f3631135a1ce4304','4aa28b7f52131535815db898194ea56db7452e30'), 'Bitstamp':('Bitstamp_ETHUSD','7d2ffeb594abc81f8103b71230cf5677f1faa241','3f8d4359c241c3349298ac5ea0e9bcc2248372ea')}
FIELDS=['open_epoch_utc','open','high','low','close','volume_eth','volume_quote']
def gitblob(b): return hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()
def val(x): return None if x in ('',None) else float(x)
def valid(r,step,off):
    t,o,h,l,c,v,q=r
    if t%step!=off or any(x is None or not math.isfinite(x) for x in (o,h,l,c)) or min(o,h,l,c)<=0 or h<max(o,l,c) or l>min(o,h,c): raise ValueError('invalid price or alignment')
    if any(x is not None and (not math.isfinite(x) or x<0) for x in (v,q)): raise ValueError('invalid volume')
def parse_base(raw):
    reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))); out=[]
    for r in reader:
        out.append([utc(r['date']),*[val(r[k]) for k in ('open','high','low','close')],val(r.get('volume_eth')),val(r.get('volume_quote',r.get('volume_krw')))])
    if not out or any(a[0]>=b[0] for a,b in zip(out,out[1:])): raise ValueError('base empty, unsorted or duplicate')
    return out
def eq(a,b): return a is b if a is None or b is None else math.isclose(a,b,rel_tol=1e-8,abs_tol=1e-8)
def read_overlay(p):
    if not p.exists(): return []
    with p.open(newline='') as f:
        r=csv.reader(f); assert next(r)==FIELDS,'overlay header mismatch'; return [[int(x[0]),*[val(v) for v in x[1:]]] for x in r]
def plan(base,overlay,incoming,market,step,off,cut):
    for r in base+overlay+incoming: valid(r,step,off)
    if not incoming or any(a[0]>=b[0] for a,b in zip(incoming,incoming[1:])) or any(r[0]+step>cut for r in incoming): raise ValueError('invalid snapshot order/closedness')
    b={r[0]:r for r in base}; tail={r[0]:r for r in overlay}
    if len(tail)!=len(overlay) or any(t<=base[-1][0] for t in tail): raise ValueError('overlay duplicate or historical rewrite')
    old={**b,**tail}; last=max(old); overlaps=[r for r in incoming if r[0] in old]
    if not overlaps: raise ValueError('no overlap; official backfill required')
    price_conflicts=[r[0] for r in overlaps if not all(eq(x,y) for x,y in zip(r[1:5],old[r[0]][1:5]))]
    vol_conflicts=[r[0] for r in overlaps if not all(eq(x,y) for x,y in zip(r[5:],old[r[0]][5:]))]
    if price_conflicts or (vol_conflicts and market!='Bitstamp'): raise ValueError('overlap conflicts: price='+str(price_conflicts[:5])+' volume='+str(vol_conflicts[:5]))
    additions=[r for r in incoming if r[0]>base[-1][0] and r[0] not in tail]
    all_tail=sorted(set(tail)|{r[0] for r in additions}); dates=[base[-1][0]]+all_tail
    gaps=[[iso(a+step),iso(b-step),(b-a)//step-1] for a,b in zip(dates,dates[1:]) if b-a>step]
    expected=cut-(cut-off)%step-step; newlast=dates[-1]
    if expected>newlast: gaps.append([iso(newlast+step),iso(expected),(expected-newlast)//step])
    historic_gaps=sum((b[0]-a[0])//step-1 for a,b in zip(base,base[1:]))
    return additions,{'base_rows':len(base),'base_first':iso(base[0][0]),'base_last':iso(base[-1][0]),'base_missing_slots':historic_gaps,'overlap':len(overlaps),'volume_conflicts':len(vol_conflicts),'volume_conflict_dates':[iso(t) for t in vol_conflicts],'overlay_previous':len(overlay),'added':len(additions),'overlay_total':len(all_tail),'last_open':iso(newlast),'missing_tail_ranges':gaps,'missing_tail_slots':sum(x[2] for x in gaps),'status':'gaps' if gaps else 'ok','price_only':market=='Bitstamp'}
def append(p,rows):
    if not rows:return
    p.parent.mkdir(parents=True,exist_ok=True); exists=p.exists()
    with p.open('a',newline='') as f:
        w=csv.writer(f,lineterminator='\n')
        if not exists:w.writerow(FIELDS)
        w.writerows(rows)
def run(snapshot,dest):
    raw=snapshot.read_bytes(); j=json.loads(raw); report={'version':'eth-market-archive-v1','snapshot_sha256':hashlib.sha256(raw).hexdigest(),'snapshot_finished_utc':j['finished_utc'],'streams':{},'policy':'pinned base + append-only overlay; sort by UTC on read; no synthetic bars; Bitstamp price only'}
    for m,(name,day,hour) in BASE.items():
        for kind,step,blob in [('daily',86400,day),('hourly',3600,hour)]:
            key=m+'_'+kind; p=dest/(key+'.csv')
            try:
                x=j['markets'][m][kind]
                if x['status']!='fresh':raise ValueError('snapshot not fresh at collection')
                b=subprocess.check_output(['git','cat-file','blob',blob]); assert gitblob(b)==blob,'base Git hash mismatch'
                rows=parse_base(b); base_partitions=None
                if m=='Bithumb' and kind=='daily':
                    groups={0:[],54000:[]}
                    for row in rows:
                        off=row[0]%step
                        if off not in groups: raise ValueError('unexpected Bithumb daily alignment')
                        valid(row,step,off); groups[off].append(row)
                    if x['offset_utc_seconds']!=54000: raise ValueError('Bithumb active daily convention changed; manual review')
                    base_partitions={str(off):{'rows':len(g),'first':iso(g[0][0]) if g else None,'last':iso(g[-1][0]) if g else None,'missing_slots':sum((b[0]-a[0])//step-1 for a,b in zip(g,g[1:]))} for off,g in groups.items()}
                    rows=groups[54000]
                    if not rows: raise ValueError('no matching Bithumb daily base')
                old=read_overlay(p); cut=utc(x['retrieved_utc']); incoming=x['rows']; bridge_receipts=[]
                if m=='Upbit':
                    incoming,bridge_receipts=bridge(rows+old,incoming,step,cut,get,lambda raw,s,t:candles('Upbit',raw,s,t)['rows'],lambda url,raw:save_evidence(dest/'bridge_evidence',url,raw))
                new,info=plan(rows,old,incoming,m,step,x['offset_utc_seconds'],cut)
                if bridge_receipts: info['bridge_receipts']=bridge_receipts
                if base_partitions is not None: info['base_partitions']=base_partitions;info['base_scope']='KST midnight only; UTC midnight retained separately in pinned blob'
                append(p,new); assert read_overlay(p)==old+new,'append verification failed'
                report['streams'][key]={'base_blob':blob,'base_path':str(ROOT/(name+('_1d.csv' if kind=='daily' else '_1h.csv'))),'overlay_path':str(p),**info}
            except Exception as e:report['streams'][key]={'status':'error','error':str(e),'base_blob':blob}
    report['all_continuous']=all(x['status']=='ok' for x in report['streams'].values()); dest.mkdir(parents=True,exist_ok=True); (dest/'latest_audit.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n');return report['all_continuous']
def selftest():
    t=1795910400; s=3600; row=lambda i:[t+i*s,10.,12.,9.,11.,2.,21.]; base=[row(0),row(1)]; args=('Upbit',s,0,t+5*s)
    a,info=plan(base,[],[row(1),row(2),row(4)],*args); assert len(a)==2 and info['missing_tail_slots']==1
    a2,info2=plan(base,a,[row(2),row(3),row(4)],*args);assert a2==[row(3)] and info2['missing_tail_slots']==0
    a3,info3=plan(base,a+a2,[row(3),row(4)],*args);assert not a3 and info3['overlay_total']==3
    for bad in ([row(4)], [row(1),row(5)], [row(1),row(1)], [[*row(1)[:4],10.,2.,21.],row(2)], [[*row(1)[:5],3.,21.],row(2)]):
        try:plan(base,[],bad,*args)
        except ValueError:pass
        else:raise AssertionError('invalid data accepted')
    with tempfile.TemporaryDirectory() as tmp:
        p=pathlib.Path(tmp)/'tail.csv';append(p,a);first=p.read_bytes();append(p,a2);assert p.read_bytes().startswith(first) and read_overlay(p)==a+a2
    print('9 synthetic checks passed')
if __name__=='__main__':
    if sys.argv[1]=='--selftest':selftest()
    else:sys.exit(0 if run(pathlib.Path(sys.argv[1]),pathlib.Path(sys.argv[2])) else 2)
