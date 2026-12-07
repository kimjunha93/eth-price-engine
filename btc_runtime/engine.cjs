// Fixed-snapshot BTC ensemble research. No live signals; no trade execution.
const DAY=86400000,H=30,START=Date.parse("2019-01-01T00:00:00Z");
const avg=a=>a.reduce((s,v)=>s+v,0)/a.length;
const q=(a,p=.5)=>{if(!a.length)throw Error("empty quantile");let z=[...a].sort((a,b)=>a-b),i=(z.length-1)*p;return z[Math.floor(i)]+(z[Math.ceil(i)]-z[Math.floor(i)])*(i-Math.floor(i))};
const CL=["up","down","none","tie"], MODELS=["historical","atr_scaled","analog","structure"];
function firstTouch(f,p,s){
 for(const x of f){let u=x.h>=p*Math.exp(s),d=x.l<=p*Math.exp(-s);if(u||d)return u&&d?"tie":u?"up":"down"}return "none";
}
function parse(s,cutoff=Infinity){
 let d=s.trim().split(/\r?\n/).slice(1).map(l=>{let [dt,o,h,lo,c]=l.split(",");return {t:Date.parse(dt),o:+o,h:+h,l:+lo,c:+c}}).filter(x=>x.t<=cutoff);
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

const fs=require("node:fs"),path=require("node:path"),crypto=require("node:crypto");
const VERSION="btc_prospective_v1",REG=Date.parse("2026-12-07T15:37:38Z"),FIRST=Date.parse("2026-12-07T15:00:00Z"),GRACE=6*3600000;
const ROOT=path.join(__dirname,".."),DATA=path.join(ROOT,"btc_data"),DIR=path.join(DATA,"prospective_v1");
const iso=t=>new Date(t).toISOString();
const digest=s=>crypto.createHash("sha256").update(s).digest("hex");
const json=x=>JSON.stringify(x,null,2)+"\n";
const read=p=>JSON.parse(fs.readFileSync(p,"utf8"));
const filename=t=>iso(t).slice(0,10)+".json";
function atomic(p,x){fs.mkdirSync(path.dirname(p),{recursive:true});let tmp=p+".tmp";fs.writeFileSync(tmp,json(x));fs.renameSync(tmp,p)}
function immutable(p,x){fs.mkdirSync(path.dirname(p),{recursive:true});fs.writeFileSync(p,json(x),{flag:"wx"})}
function auditRows(raw,now){
 let d=parse(raw,now-DAY);
 if(d.some(r=>((r.t%DAY)+DAY)%DAY!==15*3600000))throw Error("Bithumb daily alignment changed");
 return d;
}
function warmup(rows,origin){
 let out=[],last=-Infinity;
 for(let x of rows){
  if(x.t<START||x.t+H*DAY>origin||x.known===undefined||x.t-last<H*DAY)continue;
  let tr=rows.filter(r=>r.known!==undefined&&r.known<=x.t);
  if(tr.length<365)continue;
  let prior=out.filter(r=>r.known<=x.t);
  let a=forecast(tr,x,prior);if(!a)continue;
  out.push({...x,...a});last=x.t;
 }
 return out;
}
function ratioAt(ethRaw,d,t){
 if(!ethRaw)return {status:"missing_eth_archive"};
 let e=parse(ethRaw,t),map=new Map(e.map(x=>[x.t,x.c]));
 let a=d.filter(x=>x.t<=t).slice(-90);
 if(a.length!==90||a.at(-1).t!==t||a[89].t-a[0].t!==89*DAY||a.some(x=>!map.has(x.t)))return {status:"missing_exact_90d_matched_candles"};
 let r=a.map(x=>Math.log(map.get(x.t)/x.c)),current=Math.exp(r.at(-1));
 return {status:"available",candle_open_utc:iso(t),matched_days:90,matched_inputs_sha256:digest(JSON.stringify(a.map(x=>[x.t,x.c,map.get(x.t)]))),ratio:current,challenger_ratio:Math.exp(r.at(-1)+.5*(q(r)-r.at(-1))),note:"Conditional relative-price scenario only; not simultaneous ETH pivot prediction"};
}
function build(d,t,ethRaw){
 let rows=features(d),x=rows.find(r=>r.t===t);
 if(!x)return {status:"abstain",reason:"origin_missing_or_insufficient_contiguous_history"};
 let tr=rows.filter(r=>r.known!==undefined&&r.known<=t);
 if(tr.length<365)return {status:"abstain",reason:"insufficient_mature_training"};
 let f=forecast(tr,x,warmup(rows,t));if(!f)return {status:"abstain",reason:"insufficient_analogs"};
 let price=z=>({upper:x.p*Math.exp(z[0]),lower:x.p*Math.exp(-z[1])});
 const primary=[f.pred.atr_scaled[0],f.pred.historical[1]];
 let forecasts=Object.fromEntries(Object.entries({...f.pred,primary}).map(([k,v])=>[k,price(v)]));
 let probabilities=Object.fromEntries(Object.entries(f.prob).map(([k,v])=>[k,Object.fromEntries(CL.map((c,i)=>[c,v[i]]))]));
 let history=d.filter(r=>r.t<=t);
 return {status:"forecast",origin_close:x.p,atr14:x.scale*x.p,bb200_z:x.X[2],training_n:tr.length,analog_n:f.nAnalog,
  primary_model:{upper:"atr_scaled",lower:"historical"},price_targets:forecasts,price_target_log_excursions:Object.fromEntries(Object.entries({...f.pred,primary})),adaptive_weights:f.weights,
  direction_barriers:{upper:x.p*Math.exp(2*x.scale),lower:x.p*Math.exp(-2*x.scale)},direction_probabilities:probabilities,direction_preference:null,
  ratio:ratioAt(ethRaw,d,t),input_sha256:digest(JSON.stringify(history)),last_training_outcome_open_utc:iso(Math.max(...tr.map(r=>r.known))),
  note:"30-day extrema including origin close, not confirmed turning points. Direction probabilities refer only to symmetric ATR barriers, not asymmetric price targets."};
}
function record(d,t,now,ethRaw){
 let base={version:VERSION,registered_utc:iso(REG),origin_open_utc:iso(t),origin_close_utc:iso(t+DAY),recorded_utc:iso(now),maturity_utc:iso(t+(H+1)*DAY),market:"Bithumb BTC/KRW",source:"official daily candle archive",horizon_days:H};
 if(now<t+DAY)throw Error("future origin");
 if(now>t+DAY+GRACE)return {...base,status:"abstain",reason:"missed_six_hour_publication_window"};
 return {...base,...build(d,t,ethRaw)};
}
function score(r,d,now){
 let t=Date.parse(r.origin_open_utc),m=Date.parse(r.maturity_utc);
 if(now<m||r.status!=="forecast")return null;
 let a=d.filter(x=>x.t>t&&x.t<=t+H*DAY);
 if(a.length!==H||a[0].t!==t+DAY||a.at(-1).t!==t+H*DAY||a.some((x,i)=>i&&x.t-a[i-1].t!==DAY)){
  return now>m+7*DAY?{version:VERSION,origin_open_utc:r.origin_open_utc,status:"unscorable",reason:"incomplete_outcome_after_seven_day_grace",scored_utc:iso(now)}:null;
 }
 let p=r.origin_close,up=Math.max(p,...a.map(x=>x.h)),down=Math.min(p,...a.map(x=>x.l));
 let hit=firstTouch(a,p,2*r.atr14/p);
 let metrics={};for(let [k,v] of Object.entries(r.price_targets)){
  metrics[k]={upper_ape_pct:Math.abs(v.upper/up-1)*100,lower_ape_pct:Math.abs(v.lower/down-1)*100,upper_abs_log:Math.abs(Math.log(v.upper/up)),lower_abs_log:Math.abs(Math.log(v.lower/down)),upper_touch:v.upper>p?up>=v.upper:null,lower_touch:v.lower<p?down<=v.lower:null};
 }
 let direction={};for(let [k,v] of Object.entries(r.direction_probabilities)){
  let pred=CL.reduce((a,c)=>v[c]>v[a]?c:a,CL[0]);
  direction[k]={brier:CL.reduce((s,c)=>s+(v[c]-(c===hit?1:0))**2,0),all_correct:pred===hit,conditional_correct:["up","down"].includes(hit)?(v.up>=v.down?"up":"down")===hit:null};
 }
 return {version:VERSION,origin_open_utc:r.origin_open_utc,scored_utc:iso(now),status:"scored",forecast_sha256:digest(json(r)),outcome_sha256:digest(JSON.stringify(a)),observed:{upper:up,lower:down,first_touch:hit},metrics,direction};
}
function summary(records,scores){
 let a=scores.filter(x=>x.status==="scored"),out={registered:records.length,forecasts:records.filter(x=>x.status==="forecast").length,abstentions:records.filter(x=>x.status==="abstain").length,mature_scored:a.length,unscorable:scores.filter(x=>x.status==="unscorable").length,pending:records.filter(x=>x.status==="forecast").length-scores.length,formal_review_ready:a.length>=12};
 if(a.length){out.price={};for(let k of Object.keys(a[0].metrics)){
  let x=a.map(r=>r.metrics[k]);out.price[k]={upper_mape:avg(x.map(r=>r.upper_ape_pct)),lower_mape:avg(x.map(r=>r.lower_ape_pct)),upper_mae_log:avg(x.map(r=>r.upper_abs_log)),lower_mae_log:avg(x.map(r=>r.lower_abs_log)),upper_touches:x.filter(r=>r.upper_touch===true).length,upper_eligible:x.filter(r=>r.upper_touch!==null).length,lower_touches:x.filter(r=>r.lower_touch===true).length,lower_eligible:x.filter(r=>r.lower_touch!==null).length};
 }out.direction={};for(let k of Object.keys(a[0].direction)){let x=a.map(r=>r.direction[k]);out.direction[k]={brier:avg(x.map(r=>r.brier)),all_correct:x.filter(r=>r.all_correct).length,all_n:x.length,conditional_correct:x.filter(r=>r.conditional_correct===true).length,conditional_n:x.filter(r=>r.conditional_correct!==null).length}}
 }
 return out;
}
function selfTest(){
 if(!(FIRST+DAY>REG&&FIRST<REG))throw Error("registration alignment");
 if(firstTouch([{h:120,l:80}],100,.1)!=="tie")throw Error("tie");
 let d=Array.from({length:850},(_,i)=>({t:FIRST+(i-820)*DAY,c:100+i*.08+Math.sin(i/3)*4,h:103+i*.08+Math.sin(i/3)*4,l:97+i*.08+Math.sin(i/3)*4,o:100+i*.08+Math.sin(i/3)*4}));
 let t=d[810].t,a=build(d,t,null),b=build(d.slice(0,811),t,null);
 if(a.status!=="forecast"||json(a)!==json(b))throw Error("future leakage");
 let r=record(d,t,t+DAY+1000,null);
 if(r.status!=="forecast"||record(d,t,t+DAY+GRACE+1,null).status!=="abstain"||score(r,d,t+DAY)!==null)throw Error("ledger timing");
 let z=score(r,d,t+(H+1)*DAY);if(z.status!=="scored"||!Number.isFinite(z.metrics.primary.upper_ape_pct))throw Error("score");
 if(score(r,d.filter(x=>x.t!==t+DAY),t+(H+1)*DAY)!==null)throw Error("missing outcome");
 if(summary([r],[z]).mature_scored!==1)throw Error("summary");
}
function longValuation(now){
 try{
  let s=fs.readFileSync(path.join(DATA,"Bitstamp_BTCUSD_1d.csv"),"utf8"),d=parse(s,now-DAY);
  let w=d.filter(x=>new Date(x.t).getUTCDay()===0).slice(-200);
  if(w.length!==200||w.some((x,i)=>i&&x.t-w[i-1].t!==7*DAY)||now-w.at(-1).t>8*DAY)throw Error("weekly history incomplete or stale");
  let sma=avg(w.map(x=>x.c)),discounts={"2018":-0.013078133969550931,"2022":-0.35522809306063474};
  return {status:"available",source:"Bitstamp BTC/USD daily Sunday closes, completed UTC",last_week_close_utc:iso(w.at(-1).t+DAY),sma200w_usd:sma,observed_historical_discounts:discounts,conditional_values_usd:Object.fromEntries(Object.entries(discounts).map(([k,v])=>[k,sma*(1+v)])),note:"Two historical trough observations only; not a calibrated price range, not a 30-day target."};
 }catch(e){return {status:"unavailable",reason:String(e.message)}}
}
function main(){
 selfTest();let now=Date.now(),raw=fs.readFileSync(path.join(DATA,"Bithumb_BTCKRW_1d.csv"),"utf8"),d=auditRows(raw,now);
 let ethPath=path.join(ROOT,"eth_data","Bithumb_ETHKRW_1d.csv"),eth=fs.existsSync(ethPath)?fs.readFileSync(ethPath,"utf8"):null;
 let audit=read(path.join(DATA,"audit.json"));
 let marketPath=path.join(DATA,"runtime","market_inputs.json"),market=fs.existsSync(marketPath)?read(marketPath):{status:"missing"};
 if(!audit.complete)throw Error("incomplete BTC collection");
 let refPath=path.join(DATA,"runtime","Bithumb_ETHKRW_daily_reference.csv");
 if(market.eth_daily_reference?.status==="available"&&fs.existsSync(refPath))eth=fs.readFileSync(refPath,"utf8");
 let records=[],scores=[];
 for(let t=FIRST;t+DAY<=now;t+=H*DAY){
  let f=path.join(DIR,"forecasts",filename(t)),s=path.join(DIR,"scores",filename(t));
  if(!fs.existsSync(f))immutable(f,record(d,t,now,eth));
  let r=read(f);if(r.version!==VERSION||r.origin_open_utc!==iso(t))throw Error("ledger identity mismatch");records.push(r);
  if(!fs.existsSync(s)){let x=score(r,d,now);if(x)immutable(s,x)}
  if(fs.existsSync(s)){let x=read(s);if(x.origin_open_utc!==r.origin_open_utc||x.version!==VERSION||(x.status==="scored"&&x.forecast_sha256!==digest(json(r))))throw Error("score identity mismatch");scores.push(x)}
 }
 let last=d.at(-1),fresh=now-(last.t+DAY)<=26*3600000;
 let preview=fresh?build(d,last.t,eth):{status:"abstain",reason:"stale daily data"};
 atomic(path.join(DATA,"runtime","latest_research_snapshot.json"),{version:VERSION,generated_utc:iso(now),data_open_utc:iso(last.t),data_close_utc:iso(last.t+DAY),data_age_hours:(now-last.t-DAY)/3600000,daily_close:last.c,preview,market_inputs:market,long_horizon_sma200w:longValuation(now),scope:"research snapshot, NOT immutable prospective prediction; no preferred direction; long-term valuation separate",next_registered_origin_open_utc:iso(FIRST+records.length*H*DAY)});
 atomic(path.join(DIR,"summary.json"),{version:VERSION,updated_utc:iso(now),...summary(records,scores)});
 console.log(JSON.stringify({self_test:"passed",forecast_status:preview.status,ledger:summary(records,scores),data_close_utc:iso(last.t+DAY),next_origin_open:iso(FIRST+records.length*H*DAY)}));
}
if(typeof module!=="undefined")module.exports={selfTest,build,record,score,summary};
if(require.main===module){if(process.argv.includes("--self-test")){selfTest();console.log("BTC runtime self-test passed")}else main()}
