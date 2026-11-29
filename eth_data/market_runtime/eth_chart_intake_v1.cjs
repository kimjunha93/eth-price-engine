// Chart renderer for audited daily inputs; no forecasts or orders.
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto'),{execFileSync}=require('node:child_process');
const {render,parse,validate,selftest}=require('./eth_chart_core_v1.cjs');
const PIN='fb519ac7781fecc6c113d84c62734e1caba1bb79',REF='002328fe3ba48b891b1d6806d3fd8cf9bc0048fa';
const sha=b=>crypto.createHash('sha256').update(b).digest('hex');
const read=p=>JSON.parse(fs.readFileSync(p,'utf8'));
function load(pin){const b=execFileSync('git',['cat-file','blob',pin],{maxBuffer:20*1024*1024});if(crypto.createHash('sha1').update('blob '+b.length+'\0').update(b).digest('hex')!==pin)throw Error('blob mismatch');return b}
function run(snapshot,archive,analysis,cycle,out,manifest){
 const raw=fs.readFileSync(snapshot),s=JSON.parse(raw),a=read(path.join(archive,'latest_audit.json')),i=read(analysis),c=read(cycle),digest=sha(raw),cut=Date.parse(s.finished_utc)/1000;
 if(!Number.isFinite(cut)||[a,i,c].some(x=>x.snapshot_sha256!==digest)||a.snapshot_finished_utc!==s.finished_utc||i.asof_utc!==s.finished_utc||c.asof_utc!==s.finished_utc)throw Error('snapshot chain mismatch');
 const z=a.streams.Upbit_daily,st=i.markets.Upbit.daily,cy=c.markets.Upbit,x=s.markets.Upbit.daily;
 if(z.status!=='ok'||st.status!=='ok'||cy.status!=='historical_reference'||x.status!=='fresh'||z.base_blob!==PIN||x.offset_utc_seconds!==0)throw Error('Upbit daily blocked');
 const base=parse(load(PIN).toString('utf8')),p=path.join(archive,'Upbit_daily.csv');let tail=[];
 if(fs.existsSync(p)){const l=fs.readFileSync(p,'utf8').trim().split(/\r?\n/);if(l.shift()!=='open_epoch_utc,open,high,low,close,volume_eth,volume_quote')throw Error('overlay header');tail=l.map(x=>x.split(',').slice(0,5).map(v=>v.trim()===''?NaN:Number(v)))}
 if(tail.some(r=>r[0]<=base.at(-1)[0]))throw Error('base rewrite');
 const rows=validate(base.concat(tail).sort((a,b)=>a[0]-b[0]),cut),last=rows.at(-1);
 if(base.length!==z.base_rows||tail.length!==z.overlay_total||rows.length!==st.structure.rows||rows.length!==cy.rows||last[0]!==Date.parse(z.last_open)/1000||last[4]!==st.structure.close||last[4]!==cy.close)throw Error('archive/intake mismatch');
 const ref=JSON.parse(load(REF)),allow=!tail.length&&ref.data.upbit_daily_blob===PIN&&Date.parse(ref.data.daily_closed_utc)/1000===last[0]+86400;
 const result=render(rows,ref,allow);
 fs.mkdirSync(out,{recursive:false});let files={};for(const [k,v] of Object.entries(result.charts)){const b=Buffer.from(v+'\n');fs.writeFileSync(path.join(out,k+'.svg'),b,{flag:'wx'});files[k]={name:k+'.svg',sha256:sha(b)}}
 const report={...result.manifest,asof_utc:s.finished_utc,snapshot_sha256:digest,base_blob:PIN,reference_blob:allow?REF:null,files,scope:'chart artifact only; no new forecast or score'};
 fs.writeFileSync(manifest,JSON.stringify(report,null,2)+'\n');fs.writeFileSync(path.join(out,'manifest.json'),JSON.stringify(report,null,2)+'\n');
}
if(process.argv[2]==='--selftest')console.log(selftest());else run(...process.argv.slice(2,8));
