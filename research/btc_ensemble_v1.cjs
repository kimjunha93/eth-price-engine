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
function evaluate(a){
 let stats={};
 for(let k of [...MODELS,"equal_group","adaptive"]){
  let sides=[0,1].map(j=>{
   let err=a.map(r=>Math.abs(r.pred[k][j]-r.y[j]));
   let ape=a.map(r=>Math.abs(Math.exp((j===0?1:-1)*(r.pred[k][j]-r.y[j]))-1)*100);
   let active=a.filter(r=>r.pred[k][j]>0);
   return {mean_abs_log:avg(err),mape:avg(ape),median_ape:q(ape),positive_target_n:active.length,touched_n:active.filter(r=>r.y[j]>=r.pred[k][j]).length};
  });
  stats[k]={up:sides[0],down:sides[1]};
 }
 let direction={};
 for(let k of ["historical","analog","blend"]){
  let argmax=a=>CL[a.indexOf(Math.max(...a))];
  let known=a.filter(r=>r.hit==="up"||r.hit==="down");
  direction[k]={brier:avg(a.map(r=>r.prob[k].reduce((s,v,i)=>s+(v-(CL[i]===r.hit?1:0))**2,0))),all_correct:a.filter(r=>argmax(r.prob[k])===r.hit).length,conditional_n:known.length,conditional_correct:known.filter(r=>(r.prob[k][0]>=r.prob[k][1]?"up":"down")===r.hit).length};
 }
 return {n:a.length,first:new Date(a[0].t).toISOString(),last:new Date(a.at(-1).t).toISOString(),actual_counts:Object.fromEntries(CL.map(c=>[c,a.filter(r=>r.hit===c).length])),price:stats,direction,mean_adaptive_weights:[0,1].map(j=>MODELS.map((_,i)=>avg(a.map(r=>r.weights[j][i]))))}
}
function run(raw){
 return Object.entries(raw).map(([f,s])=>{
  let d=parse(s),rows=features(d),predictions=[],last=-Infinity;
  for(let x of rows){
   if(!x.y||x.t<START||x.t-last<H*DAY)continue;
   let tr=rows.filter(r=>r.known!==undefined&&r.known<=x.t);
   if(tr.length<365)continue;
   let prior=predictions.filter(r=>r.known<=x.t);
   let a=forecast(tr,x,prior);if(!a)continue;
   predictions.push({...x,...a});last=x.t;
  }
  let test=predictions.filter(r=>r.t>=EVAL),warm=predictions.filter(r=>r.t<EVAL);
  // Evaluate the latest right-censored origin separately only after its outcome matures.
  return {f,rows:d.length,warmup_n:warm.length,evaluation:evaluate(test)};
 })
}
function selfTest(){
 if(firstTouch([{h:120,l:80}],100,.1)!=="tie"||firstTouch([{h:112,l:99},{h:100,l:80}],100,.1)!=="up"||firstTouch([{h:101,l:99}],100,.1)!=="none")throw Error("touch test");
 // Feature values at a given time must not change when later rows are removed.
 let d=Array.from({length:250},(_,i)=>({t:i*DAY,c:100+i*.1+Math.sin(i),h:102+i*.1+Math.sin(i),l:98+i*.1+Math.sin(i),o:100+i*.1+Math.sin(i)}));
 let a=features(d).find(r=>r.i===210),b=features(d.slice(0,211)).at(-1);
 if(JSON.stringify(a.X)!==JSON.stringify(b.X)||a.scale!==b.scale||b.y!==undefined)throw Error("prefix test");
}
if(typeof module!=="undefined")module.exports={run,selfTest};
if(typeof require!=="undefined"&&require.main===module){let fs=require("node:fs"),path=require("node:path"),raw={};for(let f of ["Bitstamp_BTCUSD_1d.csv","Upbit_BTCKRW_1d.csv","Bithumb_BTCKRW_1d.csv"])raw[f]=fs.readFileSync(path.join(__dirname,"..","btc_data",f),"utf8");selfTest();console.log(JSON.stringify(run(raw),null,2))}
