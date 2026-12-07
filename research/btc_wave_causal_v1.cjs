// Causal BTC close-pivot wave research. Run: node research/btc_wave_causal_v1.cjs
// Fixed snapshot. No claim of live forecast or untouched holdout.
const fs=require("node:fs"),path=require("node:path");
const CUTOFF=Date.parse("2026-12-06T15:00:00Z"), TEST=Date.parse("2022-01-01T00:00:00Z");
const DAY=86400000, avg=a=>a.reduce((s,v)=>s+v,0)/a.length;
const quant=(a,q)=>{if(!a.length)return null;let x=[...a].sort((a,b)=>a-b),p=(x.length-1)*q,j=Math.floor(p);return x[j]+(x[Math.ceil(p)]-x[j])*(p-j)};
const fmt=t=>new Date(t).toISOString();
function parse(s){
 const d=s.trim().split(/\r?\n/).slice(1).map(l=>{let [dt,o,h,lo,c]=l.split(",");return {t:Date.parse(dt),o:+o,h:+h,l:+lo,c:+c}}).filter(x=>x.t<=CUTOFF);
 for(let i=0;i<d.length;i++){let x=d[i];if(![x.t,x.o,x.h,x.l,x.c].every(Number.isFinite)||Math.min(x.o,x.h,x.l,x.c)<=0||x.h<Math.max(x.o,x.c,x.l)||x.l>Math.min(x.o,x.c,x.h)||(i&&x.t<=d[i-1].t))throw Error("Bad OHLC input "+i)}
 return d;
}
function segments(d){
 let a=[],cur=[];for(const x of d){if(cur.length&&x.t-cur.at(-1).t!==DAY){a.push(cur);cur=[]}cur.push({...x})}if(cur.length)a.push(cur);
 return a;
}
function pivots(d,k){
 const out=[];if(d.length<16)return out;
 let atr=0;
 for(let i=1;i<d.length;i++){let x=d[i],tr=Math.max(x.h-x.l,Math.abs(x.h-d[i-1].c),Math.abs(x.l-d[i-1].c));atr=i<=14?atr+tr:atr+(tr-atr)/14;if(i===14)atr/=14;if(i>=14)x.atr=atr}
 let dir=0, e=d[14], anchor=d[14];
 const emit=(type,p,confirmed)=>out.push({type,t:p.t,c:p.c,atr:p.atr,confirmed:confirmed.t,confirmPrice:confirmed.c});
 for(let i=15;i<d.length;i++){
  const x=d[i];
  if(!dir){
   if(x.c-anchor.c>=k*anchor.atr){emit("L",anchor,x);dir=1;e=x}
   else if(anchor.c-x.c>=k*anchor.atr){emit("H",anchor,x);dir=-1;e=x}
   continue;
  }
  if(dir===1){
   if(x.c>=e.c){e=x;continue}
   if(e.c-x.c>=k*e.atr){emit("H",e,x);dir=-1;e=x}
  }else{
   if(x.c<=e.c){e=x;continue}
   if(x.c-e.c>=k*e.atr){emit("L",e,x);dir=1;e=x}
  }
 }
 return out;
}
function waveRecords(d,k){
 const all=[];let completed=0,skipped=0;
 for(const seg of segments(d)){
  const p=pivots(seg,k);completed+=p.length;
  // First anchor is initialization, exclude every record involving it.
  for(let i=2;i+1<p.length;i++){
   let a=p[i-1],b=p[i],c=p[i+1],amp=Math.abs(b.c-a.c),next=Math.abs(c.c-b.c),sign=b.type==="L"?1:-1;
   if(!(amp>0&&next>0&&b.confirmed<=c.t&&c.confirmed> b.confirmed&&sign*(c.c-b.c)>0&&sign*(b.c-a.c)<0)){skipped++;continue}
   all.push({origin:b.confirmed,extremeDate:b.t,knownAt:c.confirmed,end:c.t,dir:sign,base:b.c,prev:a.c,entry:b.confirmPrice,atr:b.atr,amp,ratio:next/amp,actual:c.c,features:[Math.log(amp/b.atr),Math.log(b.atr/b.c),Math.log(amp/b.c)]});
  }
 }
 return {rows:all.sort((a,b)=>a.origin-b.origin),completed,skipped};
}
function stat(a){return {n:a.length,q25:quant(a,.25),median:quant(a,.5),q75:quant(a,.75)}}
function calc(d,k){
 const {rows,completed,skipped}=waveRecords(d,k);
 const res={k,confirmed_pivots:completed,excluded:skipped,completed_wave_records:rows.length,ratio_by_direction:{},tests:{}};
 for(const dir of [1,-1]){
  const dirRows=rows.filter(x=>x.dir===dir),train0=dirRows.filter(x=>x.knownAt<TEST);
  res.ratio_by_direction[dir===1?"up":"down"]={pre2022:stat(train0.map(r=>r.ratio)),all:stat(dirRows.map(r=>r.ratio))};
  let samples=[];
  for(const q of dirRows.filter(x=>x.origin>=TEST)){
   const tr=dirRows.filter(r=>r.knownAt<=q.origin);
   if(tr.length<20)continue;
   const mean=q.features.map((_,j)=>avg(tr.map(r=>r.features[j]))),sd=mean.map((m,j)=>Math.sqrt(avg(tr.map(r=>(r.features[j]-m)**2)))||1);
   const nearest=tr.map(r=>({r,d:r.features.reduce((s,v,j)=>s+((v-q.features[j])/sd[j])**2,0)})).sort((a,b)=>a.d-b.d).slice(0,20).map(x=>x.r);
   const ratio={median:quant(tr.map(r=>r.ratio),.5),analog20:quant(nearest.map(r=>r.ratio),.5),fib0618:.618,fib100:1,fib1618:1.618};
   const forecast={};for(const [name,r] of Object.entries(ratio)){
    const p=q.base+q.dir*q.amp*r;
    const ahead=q.dir*(p-q.entry)>0;
    forecast[name]={p,ahead,valid:p>0,error:p>0?Math.abs(p/q.actual-1)*100:null,touch:p>0&&ahead&&q.dir*(q.actual-p)>=0};
   }
   samples.push({q,forecast});
  }
  let models={};for(const name of ["median","analog20","fib0618","fib100","fib1618"]){
   const a=samples.map(s=>s.forecast[name]),valid=a.filter(s=>s.valid),ahead=valid.filter(s=>s.ahead);
   models[name]={n:a.length,valid:valid.length,invalid:a.length-valid.length,mape:valid.length?avg(valid.map(s=>s.error)):null,median_ape:quant(valid.map(s=>s.error),.5),ahead:ahead.length,touched:ahead.filter(s=>s.touch).length,mape_ahead:ahead.length?avg(ahead.map(s=>s.error)):null};
  }
  res.tests[dir===1?"up":"down"]={n:samples.length,models,latest_completed:samples.at(-1)?.q?.knownAt?fmt(samples.at(-1).q.knownAt):null};
 }
 return res;
}
function run(raw){
 return Object.entries(raw).map(([f,s])=>{const d=parse(s);return {f,rows:d.length,first:fmt(d[0].t),last:fmt(d.at(-1).t),results:[2,2.5,3].map(k=>calc(d,k))}});
}
function selfTest(){
 let t=Date.parse("2020-01-01"),cs=Array.from({length:15},()=>100).concat([104,108,112,111,107,103,100,104,108,112,107]);
 let d=cs.map((c,i)=>({t:t+i*DAY,c,o:c,h:c+1,l:c-1}));let p=pivots(d,2);
 if(p.length<3||p.some(x=>x.t>=x.confirmed)||p.some((x,i)=>i&&p[i-1].type===x.type))throw Error("pivot test failed");
 // Appending future data cannot alter a pivot already confirmed.
 for(let i=16;i<=d.length;i++){let q=pivots(d.slice(0,i).map(x=>({...x})),2);if(JSON.stringify(q)!==JSON.stringify(p.filter(x=>x.confirmed<d[i-1].t+DAY)))throw Error("causality test failed")}
}
if(typeof module!=="undefined")module.exports={run,selfTest};
if(typeof require!=="undefined"&&require.main===module){selfTest();let raw={};for(let f of ["Bitstamp_BTCUSD_1d.csv","Upbit_BTCKRW_1d.csv","Bithumb_BTCKRW_1d.csv"])raw[f]=fs.readFileSync(path.join(__dirname,"..","btc_data",f),"utf8");console.log(JSON.stringify(run(raw),null,2))}
