// Fixed-snapshot BTC ensemble research. No live signals; no trade execution.
const DAY=86400000,H=30,CUTOFF=Date.parse("2026-12-06T15:00:00Z"),START=Date.parse("2019-01-01T00:00:00Z"),EVAL=Date.parse("2022-01-01T00:00:00Z");
const avg=a=>a.reduce((s,v)=>s+v,0)/a.length;
const q=(a,p=.5)=>{if(!a.length)throw Error("empty quantile");let z=[...a].sort((a,b)=>a-b),i=(z.length-1)*p;return z[Math.floor(i)]+(z[Math.ceil(i)]-z[Math.floor(i)])*(i-Math.floor(i))};
const CL=["up","down","none","tie"], MODELS=["historical","atr_scaled","analog","structure"];
function firstTouch(f,p,s){
 for(const x of f){let u=x.h>=p*Math.exp(s),d=x.l<=p*Math.exp(-s);if(u||d)return u&&d?"tie":u?"up":"down"}return "none";
}
function parse(s){
 let d=s.trim().split(/\r?\n/).slice(1).map(l=>{let [dt,o,h,lo,c]=l.split(",");return {t:Date.parse(dt),o:+o,h:+h,l:+lo,c:+c}}).filter(x=>x.t<=CUTOFF);
 for(let i=0;i<d.length;i++){let x=d[i];if(![x.t,x.o,x.h,x.l,x.c].every(Number.isFinite)||Math.min(x.o,x.h,x.l,x.c)<=0||x.h<Math.max(x.o,x.c,x.l)||x.l>Math.min(x.o,x.c,x.h)||(i&&x.t<=d[i-1].t))throw Error("invalid OHLC")}
 return d;
}
function features(d){
 let rows=[],atr=0,run=0;
 for(let i=0;i<d.length;i++){
  let x=d[i];if(i===0||x.t-d[i-1].t!==DAY){run=0;atr=0;continue}
  run++;let tr=Math.max(x.h-x.l,Math.abs(x.h-d[i-1].c),Math.abs(x.l-d[i-1].c));
  if(run<=14){atr+=tr;if(run===14)atr/=14}else atr+=(tr-atr)/14;
  if(run<199||atr<=0)continue;
  let a=d.slice(i-199,i+1),p=x.c,c=a.map(r=>r.c),m=avg(c),sd=Math.sqrt(avg(c.map(v=>(v-m)**2)));
  if(!sd)continue;
  let delta=d.slice(i-13,i+1).map((r,j)=>r.c-d[i-14+j].c),g=avg(delta.map(v=>Math.max(v,0))),l=avg(delta.map(v=>Math.max(-v,0)));
  let scale=atr/p, x30=a.slice(-30);
  let row={i,t:x.t,p,scale, X:[Math.log(p/Math.max(...a.slice(-120).map(r=>r.h))),Math.log(p/Math.min(...a.slice(-14).map(r=>r.l))),(p-m)/sd,Math.log(scale),Math.log(p/d[i-20].c),g+l?g/(g+l):.5],structure:[Math.max(0,Math.log(Math.max(...x30.map(r=>r.h))/p)),Math.max(0,Math.log(p/Math.min(...x30.map(r=>r.l))))]};
  if(i+H<d.length&&d[i+H].t-x.t===H*DAY){
   let f=d.slice(i+1,i+H+1);
   row.y=[Math.max(0,Math.log(Math.max(...f.map(r=>r.h))/p)),Math.max(0,Math.log(p/Math.min(...f.map(r=>r.l))))];
   row.hit=firstTouch(f,p,2*scale);row.known=d[i+H].t;
  }
  rows.push(row)
 }
 return rows;
}
function near20(tr,x){
 let m=x.X.map((_,j)=>avg(tr.map(r=>r.X[j]))),sd=m.map((v,j)=>Math.sqrt(avg(tr.map(r=>(r.X[j]-v)**2)))||1);
 let sorted=tr.map(r=>({r,d:r.X.reduce((s,v,j)=>s+((v-x.X[j])/sd[j])**2,0)})).sort((a,b)=>a.d-b.d),a=[];
 for(let z of sorted){if(a.every(r=>Math.abs(r.t-z.r.t)>=H*DAY))a.push(z.r);if(a.length===20)break}
 return a;
}
function probs(tr){return CL.map(c=>(tr.filter(r=>r.hit===c).length+1)/(tr.length+CL.length))}
function forecast(tr,x,prior){
 let a=near20(tr,x);if(a.length<10)return null;
 let pred={historical:[0,1].map(j=>q(tr.map(r=>r.y[j]))),atr_scaled:[0,1].map(j=>q(tr.map(r=>r.y[j]/r.scale))*x.scale),analog:[0,1].map(j=>q(a.map(r=>r.y[j]))),structure:x.structure};
 let weights=[];
 for(let j=0;j<2;j++){
  // Three empirical variants share input data. Structure is a separate model family,
  // not independent evidence. Bound the structure weight to 20%-50%.
  let e=MODELS.map(k=>prior.length>=8?avg(prior.map(r=>Math.abs(r.pred[k][j]-r.y[j]))):1);
  let ep=[0,1,2].map(k=>1/(e[k]+.001)),sum=ep.reduce((s,v)=>s+v,0);
  let em=ep.reduce((s,v,k)=>s+v*e[k],0)/sum;
  let struct=Math.max(.2,Math.min(.5,(em+.001)/(em+e[3]+.002)));
  weights.push([...ep.map(v=>v/sum*(1-struct)),struct])
 }
 pred.equal_group=[0,1].map(j=>.5*pred.structure[j]+.5*avg(MODELS.slice(0,3).map(k=>pred[k][j])));
 pred.adaptive=[0,1].map(j=>MODELS.reduce((s,k,i)=>s+weights[j][i]*pred[k][j],0));
 let prob={historical:probs(tr),analog:probs(a)};
 prob.blend=CL.map((_,i)=>(prob.historical[i]+prob.analog[i])/2);
 return {pred,prob,weights,nAnalog:a.length}
}

const PATH_VERSION="path_first_touch_v1";
function daily(s,market){
 // Bithumb legacy archive mixes UTC0 and UTC15 candles; select UTC15 only.
 let lines=s.trim().split(/\r?\n/),header=lines.shift();
 let f=lines.filter(l=>{let t=Date.parse(l.split(",")[0]);return Number.isFinite(t)&&(market==="BTC_USD"?new Date(t).getUTCHours()===0:new Date(t).getUTCHours()===15)});
 return parse([header,...f].join("\n"));
}
function touchExact(f,p,dist){
 let u=p*Math.exp(dist[0]),l=p*Math.exp(-dist[1]);
 for(let x of f){let a=x.h>=u,b=x.l<=l;if(a||b)return a&&b?"tie":a?"up":"down"}return "none"
}
function withOutcomes(d){
 let rows=features(d);
 for(let r of rows)if(r.known!==undefined)r.future=d.slice(r.i+1,r.i+H+1);
 return rows;
}
function firstCounts(samples,dist){
 let out={up:0,down:0,none:0,tie:0};for(let a of samples)out[touchExact(a.future,a.p,dist)]++;
 return out;
}
function independentGrid(tr){
 let out=[],last=-Infinity;for(let a of tr)if(a.t-last>=H*DAY){out.push(a);last=a.t}return out;
}
function wilsonLower(k,n){
 if(!n)return 0;let z=1.96,p=k/n;return (p+z*z/(2*n)-z*Math.sqrt((p*(1-p)+z*z/(4*n))/n))/(1+z*z/n)
}
function choose(tr,x){
 let near=near20(tr,x),grid=independentGrid(tr);
 if(near.length<20||grid.length<20)return null;
 let dist=[q(tr.map(r=>r.y[0]/r.scale))*x.scale,q(tr.map(r=>r.y[1]))];
 if(!(dist[0]>0&&dist[1]>0))return null;
 let a=firstCounts(near,dist),b=firstCounts(grid,dist);
 let side=a.up>=a.down?"up":"down",other=side==="up"?"down":"up";
 // All four outcomes remain in denominators. A 95% Wilson bound is a
 // heuristic gate, not a calibrated interval because analogs are selected.
 let gate=wilsonLower(a[side],near.length)>.5&&b[side]>b[other];
 return {dist,upper:x.p*Math.exp(dist[0]),lower:x.p*Math.exp(-dist[1]),a,b,n:near.length,gridN:grid.length,side,selected:gate?side:null,gateLower:wilsonLower(a[side],near.length),closest:dist[0]<=dist[1]?"up":"down"};
}
function resultFor(d){
 let rows=withOutcomes(d),records=[],last=-Infinity;
 for(let x of rows){
  if(x.t<EVAL||x.known===undefined||x.t-last<H*DAY)continue;
  let tr=rows.filter(r=>r.known!==undefined&&r.known<=x.t);
  if(tr.length<365)continue;
  let a=choose(tr,x);if(!a)continue;
  records.push({date:new Date(x.t).toISOString(),actual:touchExact(x.future,x.p,a.dist),...a});last=x.t;
 }
 let count={up:0,down:0,none:0,tie:0};for(let r of records)count[r.actual]++;
 let picked=records.filter(r=>r.selected),known=records.filter(r=>r.actual==="up"||r.actual==="down");
 let acc=(arr,key)=>({n:arr.length,correct:arr.filter(r=>r[key]===r.actual).length});
 let latest=rows.at(-1),tr=rows.filter(r=>r.known!==undefined&&r.known<=latest.t);
 return {rows:d.length,first:new Date(d[0].t).toISOString(),last:new Date(d.at(-1).t).toISOString(),n:records.length,counts:count,allAnalog:acc(records,"side"),allClosest:acc(records,"closest"),knownAnalog:acc(known,"side"),knownClosest:acc(known,"closest"),selected:acc(picked,"selected"),abstained:records.length-picked.length,selectedOutcomes:picked.map(r=>({date:r.date,selected:r.selected,actual:r.actual,counts:r.a,baseline:r.b})),latest:{origin:new Date(latest.t).toISOString(),p:latest.p,...choose(tr,latest)},records};
}
function selfTestPath(){
 if(touchExact([{h:120,l:80}],100,[.1,.1])!=="tie"||touchExact([{h:110,l:96},{h:110,l:50}],100,[.05,.2])!=="up"||touchExact([{h:101,l:99}],100,[.1,.1])!=="none")throw Error("touch test");
 if(wilsonLower(15,20)<=.5||wilsonLower(14,20)>.5)throw Error("gate test");
 // Append later outcomes: origin predictions must be invariant.
 let d=Array.from({length:1250},(_,i)=>({t:i*DAY,c:100+i*.09+Math.sin(i/5)*5,h:102+i*.09+Math.sin(i/5)*5,l:98+i*.09+Math.sin(i/5)*5,o:100+i*.09+Math.sin(i/5)*5}));
 let t=d[1150].t,full=withOutcomes(d),prefix=withOutcomes(d.slice(0,1151)),a=choose(full.filter(r=>r.known!==undefined&&r.known<=t),full.find(r=>r.t===t)),b=choose(prefix.filter(r=>r.known!==undefined&&r.known<=t),prefix.at(-1));
 if(!a||JSON.stringify(a)!==JSON.stringify(b))throw Error("prefix invariance");
}
function runPath(raw){selfTestPath();return Object.fromEntries(Object.entries(raw).map(([k,v])=>[k,resultFor(daily(v,k))]))}

if(typeof module!=="undefined")module.exports={runPath,selfTestPath};
if(typeof require!=="undefined"&&require.main===module){const fs=require("node:fs"),path=require("node:path"),root=path.join(__dirname,"..");const files={BTC:"btc_data/Bithumb_BTCKRW_1d.csv",ETH:"eth_data/Bithumb_ETHKRW_1d.csv",BTC_USD:"btc_data/Bitstamp_BTCUSD_1d.csv"};console.log(JSON.stringify(runPath(Object.fromEntries(Object.entries(files).map(([k,v])=>[k,fs.readFileSync(path.join(root,v),"utf8")]))),null,2))}
