"""Look and behaviour of the web app: one stylesheet and one script, no external files."""

ICON = ('<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 32 32%22%3E'
        '%3Crect width=%2232%22 height=%2232%22 rx=%227%22 fill=%22%230b62a8%22/%3E%3Cpath d=%22M6 20h9m4 0h7M6 13h5m4 0h11%22 '
        'stroke=%22white%22 stroke-width=%224%22 stroke-linecap=%22round%22/%3E%3C/svg%3E">')

CSS = """:root{color-scheme:light;--bg:#eef2f5;--card:#fff;--ink:#13212c;--ink2:#566673;--line:#d5dde3;--s1:#0b62a8;--on:#fff;
--soft:#e3edf5;--good:#0a7440;--warn:#8d5b00;--bad:#b9322f;--wait:#dfe5ea;
--h1:#1757ac;--h2:#2370cd;--h3:#519ced;--h4:#9dc8f7;--h5:#cce3fd;--h6:#edf2f6;--hi:#fff;--hk:#13212c}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#0f161c;--card:#18222a;--ink:#e9eff3;--ink2:#9dadb8;--line:#2b3841;
--s1:#6db4f0;--on:#0d1b26;--soft:#203342;--good:#55c98a;--warn:#e3b04b;--bad:#f0827c;--wait:#2d3a44;
--h1:#b6d5f8;--h2:#84b9f3;--h3:#338ced;--h4:#1b64be;--h5:#0e3d7e;--h6:#222e37;--hi:#0d1b26;--hk:#e9eff3}}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;background:var(--bg);color:var(--ink)}
main{max-width:1120px;margin:0 auto;padding:20px 20px 60px}h1{font-size:26px;line-height:1.25;margin:0;letter-spacing:-.01em;text-wrap:balance}
h2{font-size:18px;margin:0 0 10px}h3{font-size:17px;margin:0}p{margin:0 0 8px}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px;margin-bottom:16px;overflow-x:auto}
a{color:var(--s1)}:focus-visible{outline:3px solid var(--s1);outline-offset:2px}
table{border-collapse:collapse;width:100%;font-size:14px}th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--ink2);font-weight:500}.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.small{font-size:13px}.muted{color:var(--ink2)}.good{color:var(--good)}.warning{color:var(--warn)}.bad,.serious{color:var(--bad)}
ul{margin:0;padding-left:20px}li{margin:4px 0}code{font-size:13px;word-break:break-all}summary{cursor:pointer;color:var(--ink2);font-size:14px}
button,.btn{font:inherit;font-size:15px;min-height:40px;padding:8px 14px;border-radius:8px;border:1px solid var(--s1);background:var(--s1);color:var(--on);
cursor:pointer;text-decoration:none;display:inline-block;text-align:center}button:hover,.btn:hover{filter:brightness(1.08)}button:disabled{opacity:.55;cursor:default}
button.ghost,.btn.ghost{background:transparent;color:var(--s1);border-color:var(--line)}button.quiet{background:transparent;border-color:transparent;color:var(--ink2);padding:8px}
button.ghost[aria-pressed=true]{background:var(--soft)}
input,select,textarea{font:inherit;min-height:40px;padding:7px 10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink)}
.nav{display:flex;gap:18px;align-items:center;flex-wrap:wrap;margin-bottom:18px;font-size:15px}.nav a{text-decoration:none;color:var(--ink2)}
.nav a[aria-current]{color:var(--ink);font-weight:600}
.top{margin-bottom:20px}.top p{color:var(--ink2);margin:6px 0 0;max-width:70ch}
.scale{position:relative;height:12px;border-radius:6px;background:var(--soft);margin:22px 0 44px}
.scale i{position:absolute;top:0;height:12px}.scale .ok{left:0;background:var(--good);border-radius:6px 0 0 6px}
.scale .norm{right:0;background:var(--wait);border-radius:0 6px 6px 0;box-shadow:inset 0 0 0 1px var(--line)}
.scale .now{width:22px;height:22px;top:-5px;margin-left:-11px;border-radius:50%;background:var(--s1);border:3px solid var(--bg)}
.scale span{position:absolute;top:18px;font-size:13px;color:var(--ink2);white-space:nowrap}.scale .t{transform:translateX(-100%)}
.tabs{display:flex;gap:4px;border-bottom:1px solid var(--line);margin-bottom:18px;overflow-x:auto}
.tabs button{background:none;border:0;border-bottom:3px solid transparent;border-radius:0;color:var(--ink2);padding:10px 14px;white-space:nowrap}
.tabs button[aria-selected=true]{color:var(--ink);border-color:var(--s1);font-weight:600}
.filters{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:14px}.filters label{display:flex;flex-direction:row;gap:8px;align-items:center;font-size:14px;color:var(--ink2)}
.fare{display:grid;grid-template-columns:150px minmax(0,1fr) 236px;gap:22px;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px;margin-bottom:12px}
.fare.lead{border-color:var(--s1);box-shadow:0 0 0 1px var(--s1)}.price b{display:block;font-size:26px;line-height:1.15;font-variant-numeric:tabular-nums;letter-spacing:-.01em}
.lead .price b{font-size:32px}.price span{display:block;font-size:13px;color:var(--ink2)}.price .good{color:var(--good)}.price .bad{color:var(--bad)}.price .gap{margin-top:6px}
.when{color:var(--ink2);font-size:14px;margin:2px 0 10px}.do .btn{width:100%}.do p{margin:6px 0 0}.do .row{display:flex;gap:4px;flex-wrap:wrap;margin-top:8px}
.do .row button{flex:1 0 auto;font-size:14px;padding:6px 8px}
.dir{display:grid;grid-template-columns:84px minmax(0,1fr) 88px 42px;gap:8px;align-items:center;font-size:13px;margin:5px 0;font-variant-numeric:tabular-nums}
.dir sup{color:var(--ink2)}.dir .dur{color:var(--ink2);text-align:right;white-space:nowrap}.ends{white-space:nowrap}
.bar{display:flex;align-items:center;gap:2px;height:24px}.bar i{font-style:normal;overflow:hidden;text-align:center;flex-basis:0;min-width:0;white-space:nowrap}
.fl{background:var(--s1);color:var(--on);height:20px;line-height:20px;border-radius:4px;font-size:12px}.wt{color:var(--ink2);font-size:11px;min-width:28px!important;border-bottom:2px dotted var(--ink2);height:13px;line-height:11px;margin-bottom:9px}
details{margin-top:10px}.flights{margin:8px 0}.flights td,.flights th{padding:5px 8px}.flights th{color:var(--ink);font-weight:600;padding-top:12px}.wait td{color:var(--ink2);font-size:13px}
.chips{list-style:none;display:flex;flex-wrap:wrap;gap:6px;padding:0;margin:10px 0 0}.chips li{margin:0;font-size:13px;color:var(--warn);border:1px solid currentColor;border-radius:6px;padding:1px 8px}
.notes{font-size:14px;color:var(--ink2)}
.grid td,.grid th{padding:0;border:0;text-align:center;font-size:12px}.grid{border-spacing:2px;border-collapse:separate;width:auto}
.grid th{min-width:30px;font-variant-numeric:tabular-nums}.grid th[colspan]{text-align:left}.grid th:first-child{position:sticky;left:0;background:var(--card);text-align:left;padding-right:10px;font-size:14px;color:var(--ink);z-index:1}
.cell{width:30px;height:34px;min-height:0;padding:0;border:0;border-radius:4px;font-size:12px;font-variant-numeric:tabular-nums}.cell[aria-pressed=true]{outline:3px solid var(--ink);outline-offset:1px}
.cell.real{font-weight:700;text-decoration:underline;text-underline-offset:3px}
.b1{background:var(--h1);color:var(--hi)}.b2{background:var(--h2);color:var(--hi)}.b3{background:var(--h3);color:var(--hc,#0d1b26)}.b4{background:var(--h4);color:var(--hk)}.b5{background:var(--h5);color:var(--hk)}.b6{background:var(--h6);color:var(--hk)}
.key{display:flex;gap:14px;flex-wrap:wrap;font-size:13px;color:var(--ink2);margin:12px 0}.key i{display:inline-block;width:14px;height:14px;border-radius:3px;margin-right:5px;vertical-align:-2px}
.pick{display:flex;gap:12px;align-items:center;flex-wrap:wrap;border-bottom:1px solid var(--line);padding:9px 0}.pick b{min-width:78px;font-variant-numeric:tabular-nums}.pick span{flex:1 1 220px}
.cards{display:grid;gap:14px;grid-template-columns:repeat(auto-fill,minmax(250px,1fr))}.card{border-top:2px solid var(--line);padding:10px 0}
.big{font-size:22px;font-weight:600}.big small{font-size:13px;color:var(--ink2);font-weight:400}
.meter{height:8px;border-radius:4px;background:var(--wait);overflow:hidden;margin:4px 0 12px}.meter i{display:block;height:100%;background:var(--s1)}
.todo{margin:4px 0;font-size:15px}.todo.done{color:var(--ink2);text-decoration:line-through}
.tripcard h2{margin-bottom:4px}.tripcard p{margin:0 0 4px}.tripcard b{font-size:20px}.good{color:var(--good)}h2.gap{margin:26px 0 10px}
.tools{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.nav .me{margin-left:auto}textarea{width:100%;field-sizing:content;resize:vertical;line-height:1.5}fieldset small{display:block}h1+form.grid{margin-top:14px}form.grid+.small,table+.small{margin-top:14px}.tools{margin-top:12px!important}.tools form{margin:0}code.link{display:block;overflow-wrap:anywhere;user-select:all;padding:10px;background:var(--soft);border-radius:8px}
fieldset{border:0;padding:0;margin:0;min-width:0;font-size:14px;color:var(--ink2)}legend{padding:0;margin-bottom:4px}.pair input{display:inline-block;margin:0 6px 6px 0}form.grid h3.wide{margin-top:14px;padding-top:14px;border-top:1px solid var(--line)}form.grid{align-items:start}
form.grid small{color:var(--ink2);font-size:13px}fieldset .chk{display:inline-flex;margin-right:16px}
.flash{background:var(--card);border:1px solid var(--s1);padding:10px 14px;border-radius:8px}
form.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;border-spacing:0;width:100%}label{display:flex;flex-direction:column;gap:4px;font-size:14px;color:var(--ink2)}
form.inline{display:inline}.chk{flex-direction:row;align-items:center}.chk input{min-height:0}.wide{grid-column:1/-1}
@media (max-width:860px){.fare{grid-template-columns:minmax(0,1fr);gap:14px}.price{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 10px}.price b{width:auto}.price .gap{margin:0}}
@media (max-width:560px){main{padding:14px 12px 50px}.nav{gap:6px 15px;font-size:14px}h1{font-size:22px}section,.fare{padding:14px}.filters{display:grid;grid-template-columns:1fr 1fr}.filters label:not(.chk){flex-direction:column;align-items:stretch;gap:3px}.filters .chk{grid-column:1/-1}.scale .t{left:0!important;transform:none}
.dir{grid-template-columns:1fr auto 1fr}.dir .bar{grid-column:1/-1;grid-row:2}.dir .ends:nth-of-type(2){grid-column:3;grid-row:1;text-align:right}.dir .dur{grid-column:2;grid-row:1}
.flights td:nth-child(4){display:none}}
@media (prefers-reduced-motion:no-preference){.fare{transition:opacity .2s}}
"""

JS = r"""
const $=(s,r=document)=>r.querySelector(s),$$=(s,r=document)=>[...r.querySelectorAll(s)];
const D=JSON.parse($('#data').textContent),token=document.body.dataset.csrf||'',trip=document.body.dataset.trip||'main';
const here=location.pathname+location.search;
const el=(t,p={},...k)=>{const e=Object.assign(document.createElement(t),p);e.append(...k);return e};
const money=v=>'A$'+Math.round(v).toLocaleString('en-AU');
const nice=s=>new Date(s+'T12:00').toLocaleDateString('en-AU',{weekday:'short',day:'numeric',month:'short'});
const city=c=>D.city[c]||c;
// tabs
function tab(id,focus){if(!$('#t-'+id))id='fares';$$('.tabs button').forEach(b=>{const on=b.dataset.tab===id;b.setAttribute('aria-selected',on);b.tabIndex=on?0:-1;if(on&&focus)b.focus()});
$$('.tab').forEach(t=>t.hidden=t.id!=='t-'+id)}
$$('.tabs button').forEach((b,i,all)=>{b.onclick=()=>{history.replaceState(null,'','#'+b.dataset.tab);tab(b.dataset.tab)};
b.onkeydown=e=>{const d={ArrowRight:1,ArrowLeft:-1}[e.key];if(d)tab(all[(i+d+all.length)%all.length].dataset.tab,true)}});
tab(location.hash.slice(1)||'fares');addEventListener('hashchange',()=>tab(location.hash.slice(1)));
// fare filters
const F={from:$('#f-from'),kind:$('#f-kind'),sort:$('#f-sort'),wide:$('#f-wide'),all:$('#more')};let every=false;
function filter(){const v=F.kind.value;let n=0,shown=0;const s=F.sort.value,all=$$('.fare').sort((a,b)=>a.dataset[s]-b.dataset[s]);$('#none').before(...all);
// Best per route among the trips the other filters allow
const seen=new Set;all.slice().sort((a,b)=>a.dataset.pp-b.dataset.pp).forEach(f=>{const r=f.dataset.route;delete f.dataset.best;
if(f.dataset.kind==='return'&&f.dataset.mark!=='hide'&&(!F.wide.checked||f.dataset.narrow==='0')&&!seen.has(r)){seen.add(r);f.dataset.best=''}});
all.forEach(f=>{const m=f.dataset.mark;
const ok=(!F.wide.checked||f.dataset.narrow==='0')&&(!F.from.value||f.dataset.from===F.from.value)&&(v==='hidden'?m==='hide':m!=='hide'&&(v==='saved'?m==='star':v==='best'?'best' in f.dataset:f.dataset.kind===v));
if(ok)n++;f.hidden=!ok||(!every&&n>8);if(!f.hidden)shown++});F.all.hidden=n<=8||every;F.all.textContent='Show all '+n;$('#none').hidden=n>0}
F.from.onchange=F.kind.onchange=F.sort.onchange=F.wide.onchange=()=>{every=false;filter()};F.all.onclick=()=>{every=true;filter()};filter();
// actions
async function post(url,data){const r=await fetch(url,{method:'POST',body:new URLSearchParams({...data,trip,csrf:token})});
if(!(r.headers.get('content-type')||'').includes('json'))throw new Error('Your session expired. Reload the page.');
const j=await r.json();if(!r.ok)throw new Error(j.text);return j}
async function check(key,btn,say,url='/fares/check'){btn.disabled=true;say.textContent=key==='search'?'Searching. This takes up to two minutes.':'Checking with the sellers. This takes up to a minute.';
try{await post(url,{key});for(let i=0;i<80;i++){await new Promise(r=>setTimeout(r,2500));
const r=await fetch('/fares/job?trip='+encodeURIComponent(trip)+'&key='+encodeURIComponent(key));if(!r.ok)throw new Error('Lost the connection. Reload the page.');const j=await r.json();
if(!j.busy){say.textContent=j.text+' ';say.append(el('a',{href:here,textContent:'Refresh the list'}));return}}
say.textContent='Still waiting. Reload the page in a few minutes.'}catch(e){say.textContent=e.message}finally{btn.disabled=false}}
const go=$('#go');if(go)go.onclick=()=>check('search',go,$('#said'),'/fares/search');
if(!token)$$('.act').forEach(b=>b.hidden=true);
$$('.act').forEach(b=>b.onclick=async()=>{const f=b.closest('.fare'),say=$('.say',f),key=f.dataset.key;
if(b.dataset.do==='check')return check(key,b,say);
try{const r=await post('/fares/mark',{key,mark:b.dataset.do});say.textContent=r.text;
f.dataset.mark=b.dataset.do;if(b.dataset.do==='star'||b.getAttribute('aria-pressed')==='true'){const on=b.dataset.do==='star';b.dataset.do=on?'':'star';b.textContent=on?'★ Saved':'☆ Save';b.setAttribute('aria-pressed',on)}
else{f.replaceChildren(el('p',{className:'muted',textContent:r.text+' '},el('a',{href:here,textContent:'Refresh the list'})));}}catch(e){say.textContent=e.message}});
// a page left open catches up when you come back to it
const born=Date.now();document.addEventListener('visibilitychange',()=>{if(!document.hidden&&Date.now()-born>6e5)location.reload()});
// day grid
const G=$('#days'),to=$('#d-to'),picks=$('#picks');let chosen=null;
const band=v=>{const t=D.target,s=D.step;return v<=t?1:v<=t+s?2:v<=t+2*s?3:v<=t+3*s?4:v<=t+5*s?5:6};
function grid(){const rows=D.days.filter(r=>!to.value||r[0].slice(4)===to.value),best={},from=new Set;
for(const r of rows){const k=r[0].slice(0,3)+r[1];from.add(r[0].slice(0,3));if(!best[k]||r[3]<best[k][3])best[k]=r}
const head=el('tr',{},el('th'));D.dates.forEach(d=>{const x=new Date(d+'T12:00');head.append(el('th',{scope:'col',textContent:x.getDate(),title:nice(d)}))});
const months=el('tr',{},el('th'));let run=null;D.dates.forEach(d=>{const m=new Date(d+'T12:00').toLocaleDateString('en-AU',{month:'long'});if(run&&run.textContent===m)run.colSpan++;else months.append(run=el('th',{textContent:m,colSpan:1}))});
G.replaceChildren(months,head);D.from.filter(c=>from.has(c)).forEach(c=>{const tr=el('tr',{},el('th',{scope:'row',textContent:city(c)}));
D.dates.forEach(d=>{const r=best[c+d],td=el('td');if(r){const b=el('button',{className:'cell b'+band(r[3])+(r[4]?' real':''),textContent:(r[3]/1000).toFixed(1),
title:`${city(c)} to ${city(r[0].slice(4))}, ${nice(r[1])}${r[2]?' to '+nice(r[2]):' one way'}: ${money(r[3])} per person, ${r[4]?'real fare':'listed price, not checked'}`});
b.setAttribute('aria-label',b.title);b.onclick=()=>{$$('.cell[aria-pressed]').forEach(x=>x.removeAttribute('aria-pressed'));b.setAttribute('aria-pressed',true);show(c,d)};td.append(b)}tr.append(td)});G.append(tr)})}
function show(c,d){chosen=[c,d];const rows=D.days.filter(r=>r[0].startsWith(c)&&r[1]===d&&(!to.value||r[0].slice(4)===to.value)).slice(0,10);
picks.replaceChildren(el('h3',{textContent:`${city(c)}, leaving ${nice(d)}`}),...rows.map(r=>{const key=r[0]+':'+r[1]+':'+r[2]+':',say=el('p',{className:'small say'}),b=el('button',{className:'ghost',textContent:r[4]?'Check again':'Find the real price',hidden:!token});
say.setAttribute('role','status');b.onclick=()=>check(key,b,say);return el('div',{className:'pick'},el('b',{textContent:money(r[3])}),el('span',{textContent:`to ${city(r[0].slice(4))}, ${r[2]?'home '+nice(r[2]):'one way'} · ${r[4]?'real fare':'listed, not checked'}`}),b,say)}))}
to.onchange=()=>{grid();picks.replaceChildren()};grid();
"""
