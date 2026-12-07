// BTC/ETH early-turn research, fixed cutoff; no live predictions.
const DAY=86400000,HOUR=3600000,CUTOFF=Date.parse("2026-12-06T15:00:00Z"),TEST=Date.parse("2022-01-01T00:00:00Z");
const avg=a=>a.reduce((s,v)=>s+v,0)/a.length;
const q=(a,p=.5)=>{if(!a.length)return null;let z=[...a].sort((a,b)=>a-b),i=(z.length-1)*p;return z[Math.floor(i)]+(z[Math.ceil(i)]-z[Math.floor(i)])*(i-Math.floor(i))};
const iso=t=>new Date(t).toISOString();
function parse(s,step){
 let lines=s.trim().split(/\r?\n/).slice(1),d=[];
 for(let l of lines){let [dt,o,h,lo,c]=l.split(","),t=Date.parse(dt);if(!Number.isFinite(t))throw Error("bad timestamp");if(step===DAY&&(new Date(t).getUTCHours()!==15||t>CUTOFF))continue;if(step===HOUR&&t>=CUTOFF+DAY)continue;
 let x={t,o:+o,h:+h,l:+lo,c:+c};if(![x.o,x.h,x.l,x.c].every(Number.isFinite)||Math.min(x.o,x.h,x.l,x.c)<=0||x.h<Math.max(x.o,x.l,x.c)||x.l>Math.min(x.o,x.h,x.c)||t%HOUR!==0||(d.length&&t<=d.at(-1).t))throw Error("bad OHLC/order "+dt);d.push(x)}
 return d;
}
function scan(d,k=2.5,early=1){
 let events=[],unresolved=[],dir=0,anchor=null,e=null,prev=null,pending=null,run=0,atr=0,skipped=0,segments=0;
 function reset(){if(pending)unresolved.push({...pending,reason:"data_gap"});dir=0;anchor=null;e=null;prev=null;pending=null;run=0;atr=0;segments++}
 function event(x){
  const amp=dir*(e.c-prev.c);if(amp<=0)return null;
  return {origin:x.t,entry:x.c,extreme:e.c,extreme_t:e.t,atr:e.atr,dir,prev:prev.c,amp,
   features:[Math.log(amp/e.atr),Math.log(e.atr/e.c),Math.log(x.atr/x.c),Math.log(1+(x.t-e.t)/DAY),Math.log(1+(e.t-prev.t)/DAY)]}
 }
 for(let i=0;i<d.length;i++){
  let x={...d[i]};
  if(!i||x.t-d[i-1].t!==DAY){reset();continue}
  run++;let tr=Math.max(x.h-x.l,Math.abs(x.h-d[i-1].c),Math.abs(x.l-d[i-1].c));
  if(run<=14){atr+=tr;if(run===14)atr/=14}else atr+=(tr-atr)/14;
  if(run<14||atr<=0)continue;x.atr=atr;
  if(!anchor){anchor=x;continue}
  if(!dir){
   // Initialization anchor isn't a confirmed structural pivot; skip first active wave.
   if(Math.abs(x.c-anchor.c)>=k*anchor.atr){dir=x.c>anchor.c?1:-1;e=x;prev=null}continue
  }
  if(dir*(x.c-e.c)>0){if(pending&&pending.first==="unresolved")pending.first="new_extreme";e=x;continue}
  let back=dir*(e.c-x.c);
  if(back>=k*e.atr){
   if(pending){if(pending.first==="unresolved")pending.first="confirm_first";let extension=Math.max(0,dir*Math.log(e.c/pending.extreme));events.push({...pending,confirmed:x.t,actual:e.c,actual_t:e.t,extension,hold:extension<1e-12})}
   else if(prev)skipped++;
   prev=e;dir=-dir;e=x;pending=null;continue
  }
  if(!pending&&prev&&back>=early*e.atr){let a=event(x);if(a)pending={...a,first:"unresolved"}}
 }
 if(pending)unresolved.push({...pending,reason:"right_censored"});
 return {events,unresolved,skipped,segments};
}
function fit(tr,x){
 let mean=x.features.map((_,j)=>avg(tr.map(r=>r.features[j]))),sd=mean.map((v,j)=>Math.sqrt(avg(tr.map(r=>(r.features[j]-v)**2)))||1);
 let near=tr.map(r=>({r,dist:r.features.reduce((s,v,j)=>s+((v-x.features[j])/sd[j])**2,0)})).sort((a,b)=>a.dist-b.dist).slice(0,20).map(z=>z.r);
 const scale=x.atr/x.extreme,ext={current_extreme:0,median:q(tr.map(r=>r.extension)),atr_scaled:q(tr.map(r=>r.extension/(r.atr/r.extreme)))*scale,analog20:q(near.map(r=>r.extension)),analog_q75:q(near.map(r=>r.extension),.75)};
 return {pred:Object.fromEntries(Object.entries(ext).map(([k,v])=>[k,x.extreme*Math.exp(x.dir*v)])),hold_hist:tr.filter(r=>r.hold).length/tr.length,hold_near:near.filter(r=>r.hold).length/near.length,near_n:near.length};
}
function evaluate(d){
 let s=scan(d),result={rows:d.length,first:iso(d[0].t),last:iso(d.at(-1).t),segments:s.segments,completed:s.events.length,skipped_no_early:s.skipped,unresolved:s.unresolved.length,by_direction:{}};
 for(let dir of [1,-1]){
  let a=s.events.filter(r=>r.dir===dir),rows=[];
  for(let x of a.filter(r=>r.origin>=TEST)){let tr=a.filter(r=>r.confirmed<=x.origin);if(tr.length<20)continue;let f=fit(tr,x);rows.push({...x,...f,train_n:tr.length})}
  let metrics={};for(let k of ["current_extreme","median","atr_scaled","analog20","analog_q75"]){
   let e=rows.map(r=>Math.abs(r.pred[k]/r.actual-1)*100);metrics[k]={mape:e.length?avg(e):null,median_ape:q(e),within_1pct:e.filter(v=>v<=1).length,within_3pct:e.filter(v=>v<=3).length};
  }
  let holds=rows.filter(x=>x.hold).length;
  result.by_direction[dir===1?"high":"low"]={n:rows.length,holds,new_extreme:rows.length-holds,first_confirm:rows.filter(x=>x.first==="confirm_first").length,median_extension_pct:rows.length?q(rows.map(r=>Math.abs(Math.exp(r.dir*r.extension)-1)*100)):null,median_confirm_days:q(rows.map(r=>(r.confirmed-r.origin)/DAY)),metrics,hold_brier_hist:rows.length?avg(rows.map(r=>(r.hold_hist-Number(r.hold))**2)):null,hold_brier_near:rows.length?avg(rows.map(r=>(r.hold_near-Number(r.hold))**2)):null,hold_correct_hist:rows.filter(r=>(r.hold_hist>=.5)===r.hold).length,hold_correct_near:rows.filter(r=>(r.hold_near>=.5)===r.hold).length};
 }
 return result;
}
function hit(x,u,l){let a=x.h>=u,b=x.l<=l;return a&&b?"tie":a?"up":b?"down":"none"}
function reconcile(d,h,records){
 let hm=new Map(h.map(x=>[x.t,x])),dm=new Map(d.map(x=>[x.t,x]));
 let out={n:records.length,fully_reconciled:0,missing_hours:0,ohlc_mismatch:0,missing_daily:0,confirmed_same:0,resolved_daily_tie:0,hourly_tie:0,disagreement:0,none:0};
 for(let r of records){
  let t=Date.parse(r.date),bars=[],bad=null;
  for(let j=1;j<=30;j++){
   let day=dm.get(t+j*DAY);if(!day){bad="missing_daily";break}
   let a=Array.from({length:24},(_,k)=>hm.get(day.t+k*HOUR));if(a.some(x=>!x)){bad="missing_hours";break}
   let eq=(a,b)=>Math.abs(a-b)<=Math.max(1e-6,Math.abs(b)*1e-9);
   if(!eq(a[0].o,day.o)||!eq(a.at(-1).c,day.c)||!eq(Math.max(...a.map(x=>x.h)),day.h)||!eq(Math.min(...a.map(x=>x.l)),day.l)){bad="ohlc_mismatch";break}
   bars.push(...a);
  }
  if(bad){out[bad]++;continue}
  out.fully_reconciled++;
  let actual=bars.map(x=>hit(x,r.upper,r.lower)).find(v=>v!=="none")||"none";
  if(actual==="tie")out.hourly_tie++;
  if(actual==="none")out.none++;
  if(actual===r.actual)out.confirmed_same++;
  else if(r.actual==="tie"&&["up","down"].includes(actual))out.resolved_daily_tie++;
  else out.disagreement++;
 }
 return out;
}
function selfTest(){
 let d=Array.from({length:500},(_,i)=>{let c=100+Math.sin(i/11)*15+Math.sin(i/3)*2;return {t:i*DAY,c,o:c,h:c+1,l:c-1}});
 let a=scan(d);if(!a.events.length)throw Error("empty synthetic");
 for(let i=100;i<d.length;i+=17){let x=scan(d.slice(0,i+1));if(JSON.stringify(x.events)!==JSON.stringify(a.events.filter(e=>e.confirmed<=d[i].t)))throw Error("prefix invariance")}
 if(a.events.some(e=>e.confirmed<=e.origin||e.actual_t<e.extreme_t||e.extension<0||e.hold!==(e.first==="confirm_first")))throw Error("event state");
 let t=Date.parse("2022-01-01T15:00:00Z"),daily=[],hours=[];
 for(let j=1;j<=30;j++){let z={t:t+j*DAY,o:100,h:100,l:100,c:100};if(j===1){z.h=120;z.l=80}daily.push(z);for(let k=0;k<24;k++)hours.push({t:z.t+k*HOUR,o:100,c:100,h:j===1&&k===1?120:100,l:j===1&&k===2?80:100})}
 let rr=[{date:iso(t),upper:110,lower:90,actual:"tie"}],r=reconcile(daily,hours,rr);
 if(r.resolved_daily_tie!==1||reconcile(daily,hours.slice(1),rr).missing_hours!==1)throw Error("hour audit test");
}
function run(raw,prior){selfTest();return Object.fromEntries(Object.entries(raw).map(([k,v])=>{let d=parse(v.daily,DAY),h=parse(v.hourly,HOUR);return [k,{early_turn:evaluate(d),hourly_audit:reconcile(d,h,prior[k].records),hourly_rows:h.length}]}))}
if(typeof module!=="undefined")module.exports={run,selfTest};
if(typeof require!=="undefined"&&require.main===module){const fs=require("node:fs"),path=require("node:path"),root=path.join(__dirname,".."),raw={};for(let k of ["BTC","ETH"]){let folder=k.toLowerCase()+"_data",base="Bithumb_"+k+"KRW_";raw[k]={daily:fs.readFileSync(path.join(root,folder,base+"1d.csv"),"utf8"),hourly:fs.readFileSync(path.join(root,folder,base+"1h.csv"),"utf8")}}let prior=JSON.parse(fs.readFileSync(path.join(root,"btc_data","research_path_first_touch_v1.json"),"utf8")).results;console.log(JSON.stringify(run(raw,prior),null,2))}
