// Read-only historical path/cycle handoff. No new forecasts or trades.
const fs=require('node:fs');
const path=require('node:path');
const crypto=require('node:crypto');
const {execFileSync}=require('node:child_process');
const {analyze,parse}=require('./eth_path_cycle_core_v1.cjs');
const pins={Upbit:'fb519ac7781fecc6c113d84c62734e1caba1bb79',Bitstamp:'7d2ffeb594abc81f8103b71230cf5677f1faa241'};
const sha=b=>crypto.createHash('sha256').update(b).digest('hex');
const blob=b=>crypto.createHash('sha1').update('blob '+b.length+'\0').update(b).digest('hex');
const epoch=x=>Date.parse(x)/1000;
const read=p=>JSON.parse(fs.readFileSync(p,'utf8'));
function load(pin){const b=execFileSync('git',['cat-file','blob',pin],{maxBuffer:20*1024*1024});if(blob(b)!==pin)throw Error('pinned base mismatch');return parse(b.toString('utf8'))}
function overlay(p){if(!fs.existsSync(p))return [];let l=fs.readFileSync(p,'utf8').trim().split(/\r?\n/);if(l.shift()!=='open_epoch_utc,open,high,low,close,volume_eth,volume_quote')throw Error('overlay header');return l.map(x=>x.split(',').slice(0,5).map(v=>v.trim()===''?NaN:Number(v)))}
function merge(base,tail,cut){if(!base.length||tail.some(r=>r[0]<=base.at(-1)[0]))throw Error('historical rewrite');const r=base.concat(tail).sort((x,y)=>x[0]-y[0]);if(r.some((x,i)=>x.length!==5||!x.every(Number.isFinite)||x[0]%86400!==0||x[0]+86400>cut||x.slice(1).some(v=>v<=0)||x[2]<Math.max(x[1],x[3],x[4])||x[3]>Math.min(x[1],x[2],x[4])||(i&&r[i-1][0]>=x[0])))throw Error('daily data QA');if(r.at(-1)[0]!==Math.floor(cut/86400)*86400-86400)throw Error('latest daily bar missing');return r}
function run(snapshot,archive,analysis,out){
 const raw=fs.readFileSync(snapshot),s=JSON.parse(raw),a=read(path.join(archive,'latest_audit.json')),i=read(analysis),d=sha(raw),cut=epoch(s.finished_utc);
 if(!Number.isFinite(cut)||d!==a.snapshot_sha256||d!==i.snapshot_sha256||s.finished_utc!==a.snapshot_finished_utc||s.finished_utc!==i.asof_utc)throw Error('snapshot chain mismatch');
 let report={version:'eth-path-cycle-intake-v1',status:'historical_descriptive_only',asof_utc:s.finished_utc,snapshot_sha256:d,markets:{},model_promotion:false,forecast_registered:false,scope:'Daily-only historical path ratios; independent large close-DC statistics; no live targets, no forecast, no cycle final extremum claim'};
 for(const [m,pin] of Object.entries(pins)){try{const z=a.streams[m+'_daily'],x=s.markets[m].daily,k=i.markets[m].daily;if(z.status!=='ok'||k.status!=='ok'||x.status!=='fresh'||z.base_blob!==pin||x.offset_utc_seconds!==0)throw Error('upstream blocked');let b=load(pin),t=overlay(path.join(archive,m+'_daily.csv')),r=merge(b,t,cut);if(b.length!==z.base_rows||t.length!==z.overlay_total||r.length!==k.structure.rows||r.at(-1)[0]!==epoch(z.last_open)||r.at(-1)[4]!==k.structure.close)throw Error('archive/intake mismatch');report.markets[m]={status:'historical_reference',base_blob:pin,...analyze(r)};}catch(e){report.markets[m]={status:'blocked',reason:String(e)}}}
 report.markets.Bithumb={status:'not_enabled',reason:'Separate candle conventions and market-specific path replay required'};
 report.all_supported_ok=Object.keys(pins).every(m=>report.markets[m].status==='historical_reference');fs.writeFileSync(out,JSON.stringify(report,null,2)+'\n');return report.all_supported_ok;
}
function selftest(){const t=1795910400,r=(i,c)=>[t+i*86400,c,c+1,c-1,c];const rows=[r(0,10),r(1,11)];if(merge(rows,[],t+2*86400).length!==2)throw Error('merge');let rejected=0;for(const tail of [[r(1,11)],[r(2,12)]]){try{merge(rows,tail,t+2*86400)}catch(e){rejected++}}if(rejected!==2)throw Error('bad QA');let a=analyze(rows);if(a.paths['0.1'].n!==0||a.large['0.3'].live_high!==null)throw Error('insufficient data');console.log('path cycle fixture passed')}
if(process.argv[2]==='--selftest')selftest();else process.exitCode=run(...process.argv.slice(2,6))?0:2;
