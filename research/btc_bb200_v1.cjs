// BTC BB200 re-entry study; fixed archive cutoff, no tuning.
const fs=require("node:fs"),path=require("node:path");
const avg=a=>a.reduce((s,v)=>s+v,0)/a.length;const med=a=>{let x=[...a].sort((a,b)=>a-b);return x.length?(x[(x.length-1)>>1]+x[x.length>>1])/2:null};
const results=[];
for(const f of ["Bitstamp_BTCUSD_1d.csv","Upbit_BTCKRW_1d.csv","Bithumb_BTCKRW_1d.csv"]){
const s=fs.readFileSync(path.join(__dirname,"..","btc_data",f),"utf8");
const d=s.trim().split(/\r?\n/).slice(1).map(l=>{let [dt,o,h,lo,c]=l.split(",");return {t:Date.parse(dt),h:+h,l:+lo,c:+c}}).filter(x=>x.t<=Date.parse("2026-12-06T15:00:00Z"));
for(let i=199;i<d.length;i++){if(d[i].t-d[i-199].t!==199*86400000)continue;let c=d.slice(i-199,i+1).map(x=>x.c),m=avg(c),sd=Math.sqrt(avg(c.map(v=>(v-m)**2)));d[i].m=m;d[i].u=m+2*sd;d[i].b=m-2*sd;d[i].z=(d[i].c-m)/sd}
const stats={};for(const type of ["lower_reentry","upper_reentry","baseline"]){let rows=[],last=-1000;for(let i=200;i<d.length-30;i++){let x=d[i],p=d[i-1];if(!Number.isFinite(x.z)||!Number.isFinite(p.z)||d[i+30].t-x.t!==30*86400000||i-last<30)continue;let event=type==="lower_reentry"?p.z<-2&&x.z>=-2:type==="upper_reentry"?p.z>2&&x.z<=2:true;if(!event)continue;last=i;let a=d.slice(i+1,i+31),sgn=type==="upper_reentry"?-1:1;let ret=sgn*(a.at(-1).c/x.c-1)*100;let mfe=type==="upper_reentry"?(1-Math.min(...a.map(v=>v.l))/x.c)*100:(Math.max(...a.map(v=>v.h))/x.c-1)*100;let mae=type==="upper_reentry"?(Math.max(...a.map(v=>v.h))/x.c-1)*100:(1-Math.min(...a.map(v=>v.l))/x.c)*100;let center=a.some(v=>type==="upper_reentry"?v.l<=v.m:v.h>=v.m);let opposite=a.some(v=>type==="upper_reentry"?v.l<=v.b:v.h>=v.u);rows.push({date:new Date(x.t).toISOString().slice(0,10),ret,mfe,mae,center,opposite})}
let calc=a=>({n:a.length,positive:a.filter(r=>r.ret>0).length,negative:a.filter(r=>r.ret<0).length,medianSignedReturn:med(a.map(r=>r.ret)),medianMFE:med(a.map(r=>r.mfe)),medianMAE:med(a.map(r=>r.mae)),center:a.filter(r=>r.center).length,opposite:a.filter(r=>r.opposite).length});stats[type]={all:calc(rows),post2022:calc(rows.filter(r=>r.date>="2022-01-01")),pre2022:calc(rows.filter(r=>r.date<"2022-01-01"))}}
results.push({f,last:d.at(-1),stats})}
console.log(JSON.stringify(results,null,2));
