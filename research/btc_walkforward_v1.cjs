// BTC daily walk-forward baseline, fixed 2022+ test period; no parameter tuning.
const fs=require('node:fs'),path=require('node:path');
const med=a=>{let x=[...a].sort((a,b)=>a-b);return (x[(x.length-1)>>1]+x[x.length>>1])/2};
const avg=a=>a.reduce((s,v)=>s+v,0)/a.length;
const specs=["Bitstamp_BTCUSD_1d.csv","Upbit_BTCKRW_1d.csv","Bithumb_BTCKRW_1d.csv"];
const results=[];
for(const f of specs){
const raw=fs.readFileSync(path.join(__dirname,"..","btc_data",f),"utf8");
const d=raw.trim().split(/\r?\n/).slice(1).map(l=>{let [dt,o,h,lo,c]=l.split(",");return {t:Date.parse(dt),o:+o,h:+h,l:+lo,c:+c}}).filter(x=>x.t<=Date.parse("2026-12-06T15:00:00Z"));
const H=30;const rows=[];
for(let i=200;i<d.length-H;i++){
if(d[i+H].t-d[i-199].t!==(H+199)*86400000)continue;
const a=d.slice(i-199,i+1),p=d[i].c,c=a.map(x=>x.c),m=avg(c),sd=Math.sqrt(avg(c.map(x=>(x-m)**2)));
const tr=avg(d.slice(i-13,i+1).map((x,j)=>Math.max(x.h-x.l,Math.abs(x.h-d[i-14+j].c),Math.abs(x.l-d[i-14+j].c))))/p;
const dif=d.slice(i-13,i+1).map((x,j)=>x.c-d[i-14+j].c);
const gain=avg(dif.map(x=>Math.max(0,x))),loss=avg(dif.map(x=>Math.max(0,-x)));
const rsi=gain+loss===0?50:100*gain/(gain+loss);
const X=[Math.log(p/Math.max(...a.slice(-120).map(x=>x.h))),Math.log(p/Math.min(...a.slice(-14).map(x=>x.l))),(p-m)/(sd||1),Math.log(Math.max(tr,1e-8)),Math.log(p/d[i-20].c),rsi/100];
const future=d.slice(i+1,i+H+1);const up=Math.log(Math.max(...future.map(x=>x.h))/p),down=Math.log(Math.min(...future.map(x=>x.l))/p);
const U=p*Math.exp(2*tr),D=p*Math.exp(-2*tr);let hit="none";for(const x of future){if(x.h>=U||x.l<=D){hit=x.h>=U&&x.l<=D?"tie":x.h>=U?"up":"down";break}}
rows.push({i,t:d[i].t,X,up,down,hit});
}
const test=rows.filter(x=>x.t>=Date.parse("2022-01-01T00:00:00Z"));
let last=-Infinity,errs=[],preds=[],counts={up:0,down:0,tie:0,none:0},minN=Infinity;
for(const q of test){if(q.i-last<H)continue;last=q.i;let train=rows.filter(r=>r.i+H<=q.i);if(train.length<300)continue;
const means=q.X.map((_,j)=>avg(train.map(r=>r.X[j]))),sd=means.map((m,j)=>Math.sqrt(avg(train.map(r=>(r.X[j]-m)**2)))||1);
let rank=train.map(r=>({r,dist:r.X.reduce((s,v,j)=>s+((v-q.X[j])/sd[j])**2,0)})).sort((a,b)=>a.dist-b.dist);
let near=[];for(const x of rank){if(near.every(z=>Math.abs(z.i-x.r.i)>=H))near.push(x.r);if(near.length===20)break}
if(near.length<10)continue;minN=Math.min(minN,near.length);
const nu=med(near.map(r=>r.up)),nd=med(near.map(r=>r.down)),bu=med(train.map(r=>r.up)),bd=med(train.map(r=>r.down));
const e=(x,y)=>Math.abs(Math.exp(x-y)-1)*100;
errs.push([e(nu,q.up),e(nd,q.down),e(bu,q.up),e(bd,q.down)]);
counts[q.hit]++;
const vote=s=>s.filter(r=>r.hit==="up").length>=s.filter(r=>r.hit==="down").length?"up":"down";
if(q.hit==="up"||q.hit==="down")preds.push([vote(near)===q.hit?1:0,vote(train)===q.hit?1:0]);
}
results.push({f,rows:d.length,eligible:rows.length,testN:errs.length,analogN:minN,errors:errs[0].map((_,j)=>avg(errs.map(e=>e[j]))),counts,dirN:preds.length,dirCorrect:preds[0].map((_,j)=>preds.reduce((a,e)=>a+e[j],0)),firstTest:new Date(test[0].t).toISOString(),lastTest:new Date(d[last].t).toISOString()});
}
console.log(JSON.stringify(results,null,2));
