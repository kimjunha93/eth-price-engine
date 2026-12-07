// BTC/ETH ratio research: exact matching UTC candle opens; fixed 30-day horizon.
const DAY=86400000,H=30,CUTOFF=Date.parse("2026-12-06T15:00:00Z"),TEST=Date.parse("2022-01-01T00:00:00Z");
const avg=a=>a.reduce((s,v)=>s+v,0)/a.length;
const med=a=>{let x=[...a].sort((a,b)=>a-b);return (x[(x.length-1)>>1]+x[x.length>>1])/2};
function parse(s){const m=new Map();for(let line of s.trim().split(/\r?\n/).slice(1)){let [dt,o,h,l,c]=line.split(",");let t=Date.parse(dt);if(!Number.isFinite(t)||!(+c>0))throw Error("invalid price");if(t>CUTOFF)continue;if(m.has(t))throw Error("duplicate timestamp");m.set(t,+c)}return m}
function calc(b,e){
 let B=parse(b),E=parse(e),d=[...B].filter(([t])=>E.has(t)).map(([t,p])=>({t,b:p,e:E.get(t),r:Math.log(E.get(t)/p)})).sort((a,b)=>a.t-b.t);
 let records=[],last=-Infinity;
 for(let i=89;i+H<d.length;i++){
  let x=d[i];if(x.t<TEST||x.t-last<H*DAY||d[i+H].t-d[i-89].t!==(89+H)*DAY)continue;
  let r30=d.slice(i-29,i+1).map(r=>r.r),r90=d.slice(i-89,i+1).map(r=>r.r);
  let y=d[i+H].r;
  let pred={unchanged:x.r,median30:med(r30),median90:med(r90),half_reversion:x.r+.5*(med(r90)-x.r),momentum30:x.r+(x.r-d[i-30].r)};
  records.push({t:x.t,actual:y,origin:x.r,pred});last=x.t;
 }
 let models={};for(let name of Object.keys(records[0].pred)){
 let error=records.map(x=>Math.abs(Math.exp(x.pred[name]-x.actual)-1)*100);
 models[name]={mape:avg(error),median_ape:med(error),direction_correct:records.filter(x=>Math.sign(x.pred[name]-x.origin)===Math.sign(x.actual-x.origin)).length,unchanged_predictions:records.filter(x=>x.pred[name]===x.origin).length};
 }
 let end=d.at(-1),a=d.slice(-90).map(x=>Math.exp(x.r));return {matched_rows:d.length,n:records.length,first:new Date(records[0].t).toISOString(),last:new Date(records.at(-1).t).toISOString(),models,last_ratio:{date:new Date(end.t).toISOString(),ratio:Math.exp(end.r),median30:med(a.slice(-30)),median90:med(a)}};
}
function run(raw){return Object.fromEntries(Object.entries(raw).map(([k,v])=>[k,calc(v.btc,v.eth)]))}
if(typeof module!=="undefined")module.exports={run};
if(typeof require!=="undefined"&&require.main===module){const fs=require("node:fs"),path=require("node:path"),raw={};for(let ex of ["Bithumb","Upbit"]){raw[ex]={btc:fs.readFileSync(path.join(__dirname,"..","btc_data",ex+"_BTCKRW_1d.csv"),"utf8"),eth:fs.readFileSync(path.join(__dirname,"..","eth_data",ex+"_ETHKRW_1d.csv"),"utf8")}}console.log(JSON.stringify(run(raw),null,2))}
