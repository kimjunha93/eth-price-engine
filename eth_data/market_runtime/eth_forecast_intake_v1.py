"""Historical reference adapter: stage median only, no independent forecast or trade."""
import hashlib,json,math,pathlib,statistics,subprocess,sys
import eth_analysis_intake_v1 as intake
AGES=(0,3,7,14)
SCALES=(.05,.10,.15,.20)
BOTTOM='61bfb4e2be83c6c4c59402d8d57aedf743024735'
PREVIOUS='002328fe3ba48b891b1d6806d3fd8cf9bc0048fa'
REGISTRY='8e4d8f992724a4fdbb3213ed6a47d2c78e7c57b0'

def read_blob(pin):
    b=subprocess.check_output(['git','cat-file','blob',pin])
    if intake.blob_id(b)!=pin:raise ValueError('blob hash mismatch')
    return b

def segments(rows):
    a=[];start=0
    for i in range(1,len(rows)):
        if rows[i][0]-rows[i-1][0]!=86400:a.append((start,i));start=i
    if rows:a.append((start,len(rows)))
    return a

def stages(rows,th):
    """eth_stage_landmark_v1: same close DC, 90-bar feature warmup, four nonoverlap stages."""
    out=[]
    for lo,hi in segments(rows):
        pv=[];trend=0;high=low=rows[lo][4]
        for i in range(lo+1,hi):
            v=rows[i][4]
            if trend==0:
                high=max(high,v);low=min(low,v)
                if v>=low*(1+th):pv.append(('up',i));trend=1;high=v
                elif v<=high*(1-th):pv.append(('down',i));trend=-1;low=v
            elif trend==1:
                high=max(high,v)
                if v<=high*(1-th):pv.append(('down',i));trend=-1;low=v
            else:
                low=min(low,v)
                if v>=low*(1+th):pv.append(('up',i));trend=1;high=v
        j=0
        while j<len(pv):
            direction,origin=pv[j]
            if direction!='down' or origin-lo<89:j+=1;continue
            for k in range(4):
                if j+k>=len(pv):break
                start=pv[j+k][1];end=pv[j+k+1][1] if j+k+1<len(pv) else None
                ext=3 if k%2==0 else 2;fun=min if k%2==0 else max
                target=fun(r[ext] for r in rows[start+1:end+1]) if end is not None else None
                for age in AGES:
                    t=start+age
                    if t>=hi or (end is not None and t>=end):continue
                    obs=fun(r[ext] for r in rows[start+1:t+1]) if age else None
                    out.append(dict(origin=origin,stage=k,start=start,t=t,age=age,end=end,target=target,obs=obs))
                if end is None:break
            j+=4
    return out

def reference(rows,r,events):
    k=r['stage'];start=r['start'];t=r['t'];orig=r['origin'];age=r['age'];obs=r['obs']
    tr=[a for a in events if a['stage']==k and a['age']==0 and a['end'] is not None and a['end']<start]
    path=[a for a in tr if a['end']<orig]
    lm=[a for a in events if a['stage']==k and a['age']==age and a['end'] is not None and a['end']<t]
    if min(len(tr),len(path),len(lm))<5:return None
    fixed=rows[start][4]*math.exp(statistics.median(math.log(a['target']/rows[a['start']][4]) for a in tr))
    clipped=fixed if obs is None else (min(fixed,obs) if k%2==0 else max(fixed,obs))
    return {'stage_fixed':fixed,'stage_clip':clipped,'training':[len(path),len(tr),len(lm)]}

def active_refs(rows):
    out={}
    for th in SCALES:
        ev=stages(rows,th);a=[r for r in ev if r['t']==len(rows)-1 and r['end'] is None]
        if not a:out[str(th)]={'status':'no_exact_landmark'};continue
        r=a[-1];v=reference(rows,r,ev)
        out[str(th)]={'status':'historical_reference_only' if v else 'insufficient_prior_labels','stage':r['stage'],'age':r['age'],'stage_start_utc':intake.iso(rows[r['start']][0]),'anchor':rows[r['start']][4],'observed_extreme':r['obs'],'reference':v}
    return out

def run(snapshot,archive,analysis,out):
    raw=snapshot.read_bytes();snap=json.loads(raw);audit=json.loads((archive/'latest_audit.json').read_text());status=json.loads(analysis.read_text());digest=hashlib.sha256(raw).hexdigest()
    if digest!=audit['snapshot_sha256'] or digest!=status['snapshot_sha256'] or snap['finished_utc']!=status['asof_utc'] or snap['finished_utc']!=audit['snapshot_finished_utc']:raise ValueError('snapshot chain mismatch')
    policy=json.loads(read_blob(REGISTRY));bottom=json.loads(read_blob(BOTTOM));prev=json.loads(read_blob(PREVIOUS));cut=intake.epoch(snap['finished_utc'])
    report={'version':'eth-forecast-intake-v1','status':'historical_references_only','asof_utc':snap['finished_utc'],'snapshot_sha256':digest,'registry_blob':REGISTRY,'policy':policy['policy'],'markets':{},'new_forecast_registered':False,'scope':'No full path selection, no current quote claim, no model promotion. Prior landmark output reused only for identical daily data; exact recalculation unavailable.'}
    for m,pins in intake.BASE.items():
        entry={};report['markets'][m]=entry
        try:
            z=audit['streams'][m+'_daily'];x=snap['markets'][m]['daily'];s=status['markets'][m]['daily']
            if z['status']!='ok' or s['status']!='ok' or x['status']!='fresh' or z['base_blob']!=pins[0]:raise ValueError('daily upstream blocked')
            base=intake.read_base(read_blob(pins[0]));off=x['offset_utc_seconds'];base=[r for r in base if r[0]%86400==off] if m=='Bithumb' else base
            tail=intake.read_tail(archive/(m+'_daily.csv'));rows=intake.merge(base,tail,86400,off,cut)
            if len(rows)!=s['structure']['rows'] or len(tail)!=z['overlay_total'] or intake.iso(rows[-1][0])!=z['last_open'] or rows[-1][4]!=s['structure']['close']:raise ValueError('daily audit mismatch')
            if rows[-1][0]!=cut-(cut-off)%86400-86400:raise ValueError('latest closed day missing')
            entry.update(status='ok_asof_snapshot',daily_rows=len(rows),anchor=rows[-1][4],daily_close_utc=intake.iso(rows[-1][0]+86400))
            if m=='Upbit':entry['stage_reference']=active_refs(rows)
            else:entry['stage_reference']={'status':'not_enabled_no_market_specific_replay'}
            name={'Upbit':'Upbit_ETHKRW','Bitstamp':'Bitstamp_ETHUSD'}.get(m)
            key={'Upbit':'upbit_daily_blob','Bitstamp':'bitstamp_daily_blob'}.get(m)
            if name and not tail and prev['data'][key]==pins[0] and entry['daily_close_utc']==prev['data']['daily_closed_utc'].replace('Z','+00:00') and rows[-1][4]==prev['anchors']['krw' if m=='Upbit' else 'usd']:
                lm=bottom['markets'][name]['scales']['0.1'];ref=lm['live']['reference'];entry['prior_10pct_low_reference']={'status':'unchanged_prior_reference_not_recalculated','source_blob':BOTTOM,'prices':ref['quantile_prices']['B1'],'train':ref['train'],'evaluation':lm['evaluations'][0]}
            else:entry['prior_10pct_low_reference']={'status':'blocked_changed_or_unsupported_input'}
        except Exception as e:entry.update(status='blocked',reason=str(e))
    report['all_daily_ok']=all(v['status']=='ok_asof_snapshot' for v in report['markets'].values());out.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n');return report['all_daily_ok']

if __name__=='__main__':sys.exit(0 if run(*map(pathlib.Path,sys.argv[1:5])) else 2)
