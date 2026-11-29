"""Bounded Upbit closed-candle bridge; no synthesis or historical rewriting."""
import hashlib, json, pathlib, urllib.parse, sys
from datetime import datetime, timezone

MAX_PAGES=12

def bridge(known, incoming, step, cut, fetch, normalize, evidence, limit=MAX_PAGES):
    """Fetch strictly older pages until at least one existing candle overlaps."""
    known_times={r[0] for r in known}
    if not known_times or not incoming: raise ValueError('empty bridge input')
    rows={r[0]:r for r in incoming}
    if len(rows)!=len(incoming): raise ValueError('duplicate initial rows')
    receipts=[]
    if known_times.intersection(rows): return incoming,receipts
    if min(rows)<=max(known_times): raise ValueError('non-overlapping historical window; manual review')
    for _ in range(limit):
        before=min(rows)
        url='https://api.upbit.com/v1/'+('candles/days' if step==86400 else 'candles/minutes/60')+'?'+urllib.parse.urlencode({'market':'KRW-ETH','count':200,'to':datetime.fromtimestamp(before,timezone.utc).isoformat()})
        raw=fetch(url)
        receipt=evidence(url,raw);receipts.append(receipt)
        if not raw: raise ValueError('empty bridge response')
        page=normalize(raw,step,cut)
        if not page or any(r[0]>=before for r in page): raise ValueError('bridge pagination did not move strictly backward')
        if len({r[0] for r in page})!=len(page): raise ValueError('duplicate bridge page')
        rows.update((r[0],r) for r in page)
        if known_times.intersection(rows): return sorted(rows.values()),receipts
    raise ValueError('bridge page cap; no overlap, manual backfill required')

def save_evidence(folder,url,raw):
    folder=pathlib.Path(folder);folder.mkdir(parents=True,exist_ok=True)
    body=(json.dumps({'url':url,'response':raw},sort_keys=True,separators=(',',':'),allow_nan=False)+'\n').encode()
    digest=hashlib.sha256(body).hexdigest();p=folder/(digest+'.json')
    if not p.exists():
        with p.open('xb') as f:f.write(body)
    if p.read_bytes()!=body:raise ValueError('bridge evidence mismatch')
    return {'sha256':digest,'path':str(p),'url':url}

def selftest():
    import tempfile
    s=3600;t=1795910400;row=lambda i:[t+i*s,10.,12.,9.,11.,2.,21.]
    known=[row(0),row(1)];incoming=[row(6),row(7)];calls=[]
    def fetch(url):
        calls.append(url);return [row(4),row(5)] if len(calls)==1 else [row(1),row(2),row(3)]
    norm=lambda raw,step,cut:raw
    with tempfile.TemporaryDirectory() as d:
        ev=lambda url,raw:save_evidence(d,url,raw)
        rows,rec=bridge(known,incoming,s,t+8*s,fetch,norm,ev)
        assert rows==[row(i) for i in range(1,8)] and len(rec)==2 and len(calls)==2
        assert all(pathlib.Path(x['path']).exists() for x in rec)
        assert bridge(known,[row(1),row(2)],s,t+8*s,fetch,norm,ev)[1]==[]
        for bad,limit in [(lambda u:[],2),(lambda u:[row(6)],2),(lambda u:[row(5),row(5)],2),(lambda u:[row(4)],1)]:
            try:bridge(known,incoming,s,t+8*s,bad,norm,ev,limit)
            except ValueError:pass
            else:raise AssertionError('invalid bridge accepted')
        assert len(calls)==2
    print('8 bridge assertions passed (synthetic only)')
if __name__=='__main__':selftest()
