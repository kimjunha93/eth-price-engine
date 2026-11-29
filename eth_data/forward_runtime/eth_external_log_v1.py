"""GitHub issue timestamp evidence adapter. No trade, no automatic promotion.
Run only on the designated repo; GitHub issues remain mutable/deletable.
"""
import hashlib, json, os, sys, tempfile, urllib.request, urllib.parse
from datetime import datetime, timezone, timedelta
from pathlib import Path
import eth_forward_pipeline_v1 as pipeline
import eth_forward_validation_v1 as frozen
REPO='kimjunha93/eth-price-engine'
PREFIX='ETH-FORWARD-V1 '
BOT='github-actions[bot]'
def encode(x): return json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False)
def digest(x): return hashlib.sha256(encode(x).encode()).hexdigest()
def stamp(x):
    d=datetime.fromisoformat(x.replace('Z','+00:00'))
    if d.tzinfo is None: raise ValueError('timestamp without zone')
    return d.astimezone(timezone.utc)
def envelope(p): return {'kind':'ETH_FORWARD_REGISTRATION_V1','sha256':digest(p),'payload':p}
def title(p): return PREFIX+p['asof']
def close_time(p): return stamp(p['asof']+'T00:00:00Z')+timedelta(days=1)
def verify(issue):
    x=json.loads(issue['body']);p=x['payload']
    if x!=envelope(p) or issue['title']!=title(p): raise ValueError('envelope mismatch')
    if issue.get('pull_request') or issue['user']['login']!=BOT: raise ValueError('unexpected author')
    if p['version']!=frozen.VERSION or p['code_sha256']!=pipeline.PIN or not p['forecasts']: raise ValueError('not a frozen eligible registration')
    if p['asof']<frozen.CUTOFF: raise ValueError('before cutoff')
    start=close_time(p); local=stamp(p['registered_utc']); server=stamp(issue['created_at']); updated=stamp(issue['updated_at'])
    if not (start<=local<start+timedelta(minutes=10) and start<=server<start+timedelta(minutes=10) and local.replace(microsecond=0)<=server): raise ValueError('late or inconsistent timestamps')
    if updated!=server: raise ValueError('issue changed after creation')
    return p
class GitHub:
    def __init__(self):
        if os.environ.get('GITHUB_REPOSITORY')!=REPO: raise ValueError('unexpected repository')
        self.token=os.environ['GITHUB_TOKEN']
    def request(self,path,body=None):
        req=urllib.request.Request('https://api.github.com/repos/'+REPO+path,data=None if body is None else encode(body).encode(),headers={'Authorization':'Bearer '+self.token,'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28','Content-Type':'application/json','User-Agent':'ETH-forward-audit-v1'})
        with urllib.request.urlopen(req,timeout=15) as r: return json.load(r)
    def issues(self):
        out=[]
        for page in range(1,1001):
            items=self.request('/issues?state=all&per_page=100&page='+str(page))
            if not isinstance(items,list): raise ValueError('invalid issue list')
            out.extend(i for i in items if i.get('title','').startswith(PREFIX))
            if len(items)<100:return out
        raise ValueError('issue pagination limit')
    def create(self,p): return self.request('/issues',{'title':title(p),'body':encode(envelope(p))})
def register(gh,p):
    matches=[i for i in gh.issues() if i['title']==title(p)]
    if len(matches)>1: raise ValueError('duplicate external registration')
    if matches:
        i=matches[0];old=verify(i)
        # Retry timestamps differ; forecast and input must not.
        if {k:v for k,v in old.items() if k!='registered_utc'}!={k:v for k,v in p.items() if k!='registered_utc'}: raise ValueError('conflicting duplicate')
    else:
        if not close_time(p)<=datetime.now(timezone.utc)<close_time(p)+timedelta(minutes=10): raise ValueError('window expired before POST')
        i=gh.create(p);verify(i)
    return {'number':i['number'],'url':i['html_url'],'created_at':i['created_at'],'updated_at':i['updated_at'],'digest':digest(verify(i))}
def audit(gh,src):
    d,lines=frozen.load(src);ep=frozen.extract(d); issues=gh.issues(); seen=set(); errors=[];receipts=[]
    with tempfile.TemporaryDirectory() as td:
        folder=Path(td)
        for i in issues:
            try:
                p=verify(i);day=p['asof']
                if day in seen: raise ValueError('duplicate issue date')
                seen.add(day);pipeline.json_new(folder/('registration_'+day+'.json'),p)
                receipts.append({'number':i['number'],'created_at':i['created_at'],'updated_at':i['updated_at'],'sha256':digest(p)})
            except Exception as e:errors.append({'issue':i.get('number'),'error':str(e)})
        try: score=frozen.score(d,lines,ep,folder)
        except Exception as e: score=None;errors.append({'error':'frozen replay failed: '+str(e)})
    return {'external_evidence':'GitHub issue server timestamps; not immutable; same-second creation resolution','receipts':receipts,'errors':errors,'score':score,'valid_for_review':not errors and score is not None and not score['missed_eligible_checkpoints'],'promotion':'manual audit only; no promotion by this adapter'}
def main():
    src=Path(sys.argv[1]);out=Path(sys.argv[2]);gh=GitHub()
    r=pipeline.run(src,out,True)
    candidate=list(out.glob('registration_*.json'));receipt=None;error=None
    if candidate:
        try:receipt=register(gh,json.loads(candidate[0].read_text()))
        except Exception as e:error=str(e)
    try:review=audit(gh,out/'daily_snapshot.csv')
    except Exception as e:review={'valid_for_review':False,'error':str(e),'promotion':'none'}
    report={'pipeline':r,'external_receipt':receipt,'external_registration_error':error,'external_audit':review,'promotion':'none'}
    pipeline.json_new(out/'external_audit.json',report);print(json.dumps({'receipt':receipt,'registration_error':error,'review_valid':review.get('valid_for_review'),'eligible':r['eligible_count']},indent=2))
    # Preserve refreshed data and audit artifacts even when an eligible record was late.
if __name__=='__main__':main()
