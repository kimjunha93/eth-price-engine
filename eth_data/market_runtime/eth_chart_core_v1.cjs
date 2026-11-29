function render(rows,ref,allowReference){
 const W=1000,H=470,L=92,R=34,T=68,B=70,iw=W-L-R,ih=H-T-B;
 const esc=s=>String(s).replace(/[&<>"']/g,x=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&apos;'}[x]));
 const txt=(x,y,s,sz=14,anchor='start',color='#475569')=>`<text x="${x}" y="${y}" font-family="sans-serif" font-size="${sz}" text-anchor="${anchor}" fill="${color}">${esc(s)}</text>`;
 const line=(x1,y1,x2,y2,c='#cbd5e1',d='')=>`<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${c}" stroke-width="1.4" ${d?'stroke-dasharray="'+d+'"':''}/>`;
 const day=t=>new Date(t*1000).toISOString().slice(0,10);
 const fmt=p=>(p/10000).toFixed(2);
 const last=rows.at(-1),date=day(last[0]),anchor=last[4];
 function frame(title,sub,body,foot){return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}"><rect width="${W}" height="${H}" fill="#fff"/>${txt(L,30,title,22,'start','#0f172a')}${txt(L,50,sub,12)}${body}${txt(L,H-16,foot,12)}</svg>`}
 function actual(a,log,candles,title){let min=Math.min(...a.map(r=>r[3])),max=Math.max(...a.map(r=>r[2]));const f=v=>log?Math.log(v):v;let lo=f(min),hi=f(max),pad=(hi-lo||1)*.07;lo-=pad;hi+=pad;const y=v=>T+ih*(hi-f(v))/(hi-lo),x=t=>L+iw*(t-a[0][0])/(a.at(-1)[0]-a[0][0]||86400);let s='';
 for(let j=0;j<=5;j++){let v=lo+(hi-lo)*j/5,p=log?Math.exp(v):v,yy=y(p);s+=line(L,yy,W-R,yy)+txt(L-9,yy+4,fmt(p),12,'end')}
 for(let j=0;j<=4;j++){let t=a[0][0]+(a.at(-1)[0]-a[0][0])*j/4,xx=x(t);s+=txt(xx,H-B+21,day(t),12,'middle')}
 if(candles){let w=Math.max(1,Math.min(8,iw/(a.length*1.6)));for(let r of a){let xx=x(r[0]),top=Math.min(y(r[1]),y(r[4])),h=Math.max(1,Math.abs(y(r[1])-y(r[4])));s+=line(xx,y(r[2]),xx,y(r[3]),'#64748b')+`<rect x="${xx-w/2}" y="${top}" width="${w}" height="${h}" fill="${r[4]>=r[1]?'#e2e8f0':'#64748b'}" stroke="#64748b"/>`}}else{let d='';for(let i=0;i<a.length;i++)d+=(i&&a[i][0]-a[i-1][0]===86400?'L':'M')+x(a[i][0]).toFixed(2)+' '+y(a[i][4]).toFixed(2)+' ';s+=`<path d="${d}" fill="none" stroke="#475569" stroke-width="1.5"/>`}
 return frame(title,`Upbit ETH/KRW | closed daily bars | ${day(a[0][0])} to ${date} UTC open date | unit: 10,000 KRW`,s,`Last closed price ${fmt(anchor)} | ${log?'log price axis':'calendar time axis'} | gaps are not filled`);
 }
 const A=actual(rows,true,false,'A | Available historical price (log)');
 const Bsvg=actual(rows.slice(-90),false,true,'B | Recent actual candles');
 let C=frame('C | Forward path withheld','No approved connected future path at this snapshot',txt(L,T+65,'No forecast line drawn.',22,'start','#0f172a')+txt(L,T+104,'Historical stage statistics are not a validated forward sequence.',15),'No target date or duration inferred.');
 let drawn=false;
 if(allowReference&&ref&&ref.status==='descriptive_reference_no_full_path_selection'&&ref.joint_reference.selected_forecast===false&&ref.anchors.krw===anchor&&Array.isArray(ref.joint_reference.krw)&&ref.joint_reference.krw.length===4&&ref.joint_reference.krw.every(v=>Number.isFinite(v)&&v>0)){
 const vals=[anchor,...ref.joint_reference.krw],mn=Math.min(...vals)*.94,mx=Math.max(...vals)*1.06,y=v=>T+ih*(mx-v)/(mx-mn),x=i=>L+iw*i/4;let s='';
 for(let j=0;j<=4;j++){let v=mn+(mx-mn)*j/4;s+=line(L,y(v),W-R,y(v))+txt(L-9,y(v)+4,fmt(v),12,'end')}
 s+=`<polyline points="${vals.map((v,i)=>`${x(i)},${y(v)}`).join(' ')}" fill="none" stroke="#64748b" stroke-width="2" stroke-dasharray="5 5"/>`;
 for(let i=0;i<vals.length;i++)s+=`<circle cx="${x(i)}" cy="${y(vals[i])}" r="5" fill="#fff" stroke="#64748b" stroke-width="2"/>`+txt(x(i),y(vals[i])-12,fmt(vals[i]),13,i===4?'end':i===0?'start':'middle','#334155')+txt(x(i),H-B+20,['Old anchor','Low','Bounce','Pullback','Rebound'][i],12,i===4?'end':i===0?'start':'middle');
 C=frame('C | Archived example only — NOT a forecast',`Historical medoid ${ref.joint_reference.example} | stored ${ref.asof_kst} | not connected to actual chart`,s,'Event order only; spacing is not time. No validated future path selected.');drawn=true;
 }
 const D=frame('D | Forecast tracking status','No independently verified scoring input provided to chart module',txt(L,T+60,'Not scored',24,'start','#a16207')+txt(L,T+105,'No hit, miss, or ordering claim is inferred from a daily chart.',15)+txt(L,T+136,'Use the frozen forward audit and external registration evidence for scoring.',15),'No synthetic future candles; no retrospective registration.');
 return {charts:{A,B:Bsvg,C,D},manifest:{version:'eth-chart-render-v1',rows:rows.length,last_open_utc:date,anchor,reference_drawn:drawn,selected_forecast:false,tracking:'not_scored',quote_used:false,units:'10,000 KRW',historical_scope:'available Upbit daily history only'}};
}

function parse(csv){return csv.trim().split(/\r?\n/).slice(1).map(l=>{let v=l.split(','),t=v[0].replace(' ','T');if(!/(Z|[+-]\d\d:\d\d)$/.test(t))t+='Z';return [Date.parse(t)/1000,...v.slice(1,5).map(Number)]})}

function validate(rows,cut){if(!rows.length||rows.some((r,i)=>r.length!==5||!r.every(Number.isFinite)||r[0]%86400!==0||r[0]+86400>cut||r.slice(1).some(v=>v<=0)||r[2]<Math.max(r[1],r[4],r[3])||r[3]>Math.min(r[1],r[4],r[2])||(i&&r[0]<=rows[i-1][0])))throw Error('invalid daily data');if(rows.at(-1)[0]!==Math.floor(cut/86400)*86400-86400)throw Error('stale daily');return rows}

function selftest(){let t=1795910400,rows=[[t,10,12,9,11],[t+86400,11,13,10,12]],cut=t+172800;validate(rows,cut);let a=render(rows,null,false);if(a.manifest.reference_drawn||!a.charts.C.includes('No forecast line drawn')||!a.charts.D.includes('Not scored'))throw Error('no forecast fixture');let r={status:'descriptive_reference_no_full_path_selection',anchors:{krw:12},joint_reference:{selected_forecast:false,krw:[10,14,11,15],example:'fixture'},asof_kst:'fixture'};if(!render(rows,r,true).manifest.reference_drawn||render(rows,r,false).manifest.reference_drawn||render(rows,{...r,anchors:{krw:13}},true).manifest.reference_drawn)throw Error('reference gate');let rejected=0;for(let bad of [[rows[0],rows[0]],[rows[0],[t+86400,11,9,10,12]],rows.slice(0,1)])try{validate(bad,cut)}catch(e){rejected++}if(rejected!==3)throw Error('QA fixture');return '7 fixture checks passed'}
module.exports={render,parse,validate,selftest};
