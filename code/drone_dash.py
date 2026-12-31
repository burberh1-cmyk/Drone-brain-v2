"""Drone dashboard: live video, buttons, and a bot you talk to.

Double-click RUN DASHBOARD. Takeoff is locked until the motor test passes.
"""
import json
import os
import sys
import threading
import time
import webbrowser

import drone_bot
from drone_files import home
from drone_check import KNOWN_IP
from drone_fly import MOVES, Flight
try:
    from drone_eyes import Eyes
    import drone_auto
    import drone_camera
    import drone_skills
    import drone_tune
    from drone_places import FOLDER, Places
    from drone_run import Hallway, Wiggle, load_steer
except ImportError:         # RUN SETUP hasn't been done yet
    Eyes = Places = None
from drone_view import WEB_PORT, Server, Video, web

STARTED = time.time()


def outdated():
    """True if the programs were updated after this dashboard was opened."""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        return any(os.path.getmtime(os.path.join(here, f)) > STARTED for f in os.listdir(here) if f.endswith(".py"))
    except OSError:
        return False


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Drone dashboard</title>
<meta name="viewport" content="width=device-width">
<style>
*{box-sizing:border-box}body{margin:0;background:#14181c;color:#eef1f3;font:16px system-ui,sans-serif}
main{max-width:1240px;margin:auto;padding:16px;display:grid;grid-template-columns:minmax(0,1.7fr) minmax(300px,1fr);gap:20px}
@media(max-width:860px){main{grid-template-columns:1fr}}
h2{font-size:16px;margin:0 0 8px}section{margin-bottom:20px}
#box{background:#000;border-radius:8px;overflow:hidden;aspect-ratio:4/3}
img{width:100%;height:100%;object-fit:contain;display:block}img.bright{filter:brightness(3) contrast(1.3)}
#s{padding:10px 0;min-height:44px}
button,input,select{font:inherit;color:inherit;border-radius:6px;border:1px solid #55616b;background:#26303a;padding:11px 14px}
button{cursor:pointer}button:hover:enabled{background:#33404c}button:disabled{opacity:.4;cursor:default}
button:focus-visible,input:focus-visible{outline:3px solid #7cc4ff;outline-offset:2px}
.row{display:flex;gap:10px;flex-wrap:wrap}
#stop{display:grid;grid-template-columns:2fr 1fr;gap:10px;margin-bottom:8px}
#land{background:#d98a00;border-color:#ffb733;color:#140d00;font-weight:700;padding:18px}#land:hover{background:#eda01c}
#cut{background:#a51d1d;border-color:#e06a6a;font-weight:700}#cut:hover{background:#c22b2b}
#pad{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}
form{display:flex;gap:8px}form input{flex:1;min-width:0}
#plan{margin:12px 0;padding:0 0 0 22px;max-height:220px;overflow:auto}#msg{min-height:24px;margin-top:10px}
small{color:#a9b4bd}#mode{display:grid;grid-template-columns:1fr 1fr;margin-bottom:6px}#mode button{border-radius:0}#mode button:first-child{border-radius:6px 0 0 6px}#mode button:last-child{border-radius:0 6px 6px 0}#mode [aria-checked=true]{background:#1f5f94;border-color:#7cc4ff;font-weight:700}#sk{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}.pair{display:inline-flex;max-width:100%}.pair button{border-radius:6px 0 0 6px}.pair select{border-radius:0 6px 6px 0;border-left:0;min-width:0;max-width:220px}a{color:#7cc4ff}#cal{align-self:center}#crash{background:#7d1a1a;border-radius:6px;padding:12px;margin-bottom:16px}#crash button{margin-top:10px}#lock{background:#4a3500;border-radius:6px;padding:12px;margin-bottom:16px}
#nav{display:flex;gap:16px;align-items:center;margin:16px 0;flex-wrap:wrap}#nav svg{flex:none}#nav>div{flex:1;min-width:220px}#nav select{padding:6px 10px}
.on{background:#a51d1d!important}
</style><main>
<div><div id="box"><img id="v" src="/video" alt="Live drone camera"></div><div id="s" role="status">Starting...</div>
<div class="row"><button id="photo">Take photo</button><button id="rec">Record</button><button id="bright">Brighten</button></div>
<div id="nav"><svg viewBox="-60 -60 120 120" width="112" height="112" role="img" aria-label="Compass"><circle r="50" fill="#1c2329" stroke="#55616b" stroke-width="2"/><g fill="#a9b4bd" font-size="13" text-anchor="middle"><text y="-34">0</text><text x="37" y="5">90</text><text y="43">180</text><text x="-34" y="5">270</text></g><path id="ndl" d="M0-30 9 12 0 5-9 12Z" fill="#7cc4ff"/></svg>
<div><b id="hd"></b><br><span id="xy"></span><br><small>Worked out from the camera, so it is rough. 0 is the way it faced at takeoff.</small><br><label>Skills stay within <select id="fence"><option value="2">2 feet</option><option value="3">3 feet</option><option value="5">5 feet</option><option value="8">8 feet</option></select></label></div></div>
<p id="link"></p><p id="bat"></p><button id="fresh">I put in a full battery</button></div>
<div>
<div id="lock" hidden>Takeoff is locked. Close this, take the propellers off and run RUN MOTOR TEST.</div>
<div id="stale" hidden style="background:#4a3500;border-radius:6px;padding:12px;margin-bottom:16px"><b>This is the old version.</b><br>There is an update on this laptop. Land, close the black window, then open RUN DASHBOARD again.</div>
<div id="crash" hidden><b>It crashed and the motors are off.</b><br>Check the propellers and arms, clear any hair, and set it flat.<br><button id="checked">I checked it</button></div>
<section><div id="stop"><button id="land">LAND<br><small style="color:inherit">Space bar (when not typing)</small></button>
<button id="cut">CUT MOTORS<br><small style="color:inherit">Esc</small></button></div>
<small>Cut motors makes it drop. Use it if it hits something or won't land.</small></section>
<section><h2>Tell the bot</h2>
<form id="f"><input id="t" autocomplete="off" aria-label="Order for the bot" placeholder="take off, turn left, take a photo, land"><button>Plan</button></form>
<div id="msg" role="status"></div><ol id="plan"></ol>
<div class="row"><button id="go" hidden>Go</button><button id="no" hidden>Cancel</button></div></section>
<section id="auto"><h2>Map by itself</h2><div style="display:flex;gap:14px;align-items:center;margin-bottom:10px"><svg viewBox="-52 -52 104 104" width="84" height="84" style="flex:none" role="img" aria-label="Green slices are directions it has seen"><circle r="50" fill="#1c2329" stroke="#55616b" stroke-width="2"/><g id="cov"></g><circle r="4" fill="#eef1f3"/></svg><p id="mp" style="margin:0"></p></div>
<div class="row"><button data-k="map" id="mapgo">Map this spot</button><a id="open3" href="/house" target="_blank" style="align-self:center" hidden>Open 3D map</a></div>
<p id="ms" role="status"></p><form id="sf"><input id="sn" autocomplete="off" maxlength="40" list="spots" aria-label="Name of the room to map" placeholder="Moved it? Name the new spot"><button>Start new spot</button></form><datalist id="spots"></datalist></section>
<section><h2>Places</h2><p id="here" style="margin:0 0 8px">...</p>
<form id="pf"><input id="pn" autocomplete="off" maxlength="40" list="names" aria-label="Name of this place" placeholder="Name what it sees now"><button>Remember</button></form>
<datalist id="names"></datalist><small>Same name again adds another angle. 3 to 5 angles works best. <a href="/map" style="color:#7cc4ff">Open my map</a></small></section>
<section><h2>Skills</h2><div id="mode" role="radiogroup" aria-label="Mode"><button role="radio" data-m="test">Test mode</button><button role="radio" data-m="run">Run mode</button></div>
<small id="mt"></small><div id="sk"><button data-k="hover">Hold still</button><button data-k="photo">Take a picture</button><button data-k="scan">Scan room</button>
<span class="pair"><button data-k="goto">Go to</button><select id="gp" aria-label="Place to go to"></select></span>
<span class="pair"><button data-k="hallway">Hallway run</button><select id="len" aria-label="How far"><option value="2">Short</option><option value="4">Medium</option><option value="7">Long</option></select></span></div>
<p id="eye"></p><p id="tally"></p><div class="row"><button id="wig">Wiggle test (teaches steering)</button><a id="cal" href="/calibrate">Calibrate camera</a></div><small>Keep a finger over Esc.</small></section>
<section><h2>Fly by hand</h2><div class="row" style="margin-bottom:8px"><button id="takeoff">Take off</button></div>
<div id="pad"></div><small>Each press is one short nudge.</small></section>
<section><h2>Stop the drift</h2><div class="row"><button class="trim" data-r="-1">Slides right</button>
<button class="trim" data-r="1">Slides left</button><button class="trim" data-f="-1">Slides forward</button>
<button class="trim" data-f="1">Slides back</button></div><p id="tr"></p>
<div class="row"><button id="level">Reset level</button><button id="zero">Clear correction</button></div>
<small>Press the way it slides, any time, even in the air. It is saved. Reset level only while it sits flat and still.</small></section>
</div></main><script>
const $=i=>document.getElementById(i);let plan=null,job=null,down=false;
async function post(u,b){try{const r=await fetch(u,{method:'POST',headers:{'X-Drone':'1'},body:JSON.stringify(b||{})});
const d=await r.json();if(d.error)$('msg').textContent=d.error;return d}catch{$('msg').textContent='Lost the drone program.';return{error:1}}}
const pads=[['turn_left','Turn left','q'],['forward','Forward','w'],['turn_right','Turn right','e'],['up','Up','r'],
['left','Left','a'],['back','Back','s'],['right','Right','d'],['down','Down','f']];
const nudge=k=>post('/run',{steps:[{do:k,seconds:.4}]});
for(const[k,n,key]of pads){const b=document.createElement('button');b.textContent=n+' ('+key.toUpperCase()+')';b.className='move';
b.onclick=()=>nudge(k);$('pad').append(b)}
function clearPlan(){plan=job=null;$('plan').replaceChildren();$('go').hidden=$('no').hidden=true}
const land=()=>{clearPlan();post('/land')},cut=()=>{clearPlan();post('/cut')};
$('land').onclick=land;$('cut').onclick=cut;$('no').onclick=()=>{clearPlan();$('msg').textContent='Cancelled.'};
$('takeoff').onclick=()=>post('/run',{steps:[{do:'takeoff'}]});
$('photo').onclick=()=>post('/photo');$('fresh').onclick=()=>post('/fresh');$('sf').onsubmit=async e=>{e.preventDefault();const d=await post('/spot',{name:$('sn').value});if(!d.error){$('sn').value='';$('msg').textContent='Now mapping: '+d.name+'.';tick()}};$('fence').onchange=()=>post('/fence',{feet:+$('fence').value});$('pf').onsubmit=async e=>{e.preventDefault();const n=$('pn').value.trim();if(!n)return;const d=await post('/remember',{name:n});
if(!d.error)$('msg').textContent='Saved. '+d.name+' now has '+d.photos+(d.photos===1?' view.':' views.')};
$('checked').onclick=()=>post('/checked').then(tick);$('wig').onclick=()=>post('/wiggle');for(const b of document.querySelectorAll('[data-m]'))b.onclick=()=>post('/mode',{mode:b.dataset.m}).then(tick);
const runSkill=(k,o)=>post('/skill',{kind:k,...o}).then(d=>{if(!d.error)$('msg').textContent='Doing it: '+d.name+'. Space bar lands it.'});
for(const b of document.querySelectorAll('[data-k]'))b.onclick=()=>runSkill(b.dataset.k,{place:$('gp').value,pushes:+$('len').value});$('level').onclick=()=>post('/level');
let trim=[0,0];const setTrim=(r,f)=>{trim=[r,f];return post('/trim',{right:r,forward:f}).then(tick)};$('zero').onclick=()=>setTrim(0,0);
for(const b of document.querySelectorAll('.trim'))b.onclick=()=>setTrim(trim[0]+.03*(b.dataset.r||0),trim[1]+.03*(b.dataset.f||0));$('rec').onclick=()=>post('/record');
$('bright').onclick=()=>$('bright').textContent=$('v').classList.toggle('bright')?'Normal':'Brighten';
$('go').onclick=async()=>{const p=plan,j=job;clearPlan();if(j)return runSkill(j.kind,j.options);if(!(await post('/run',{steps:p})).error)$('msg').textContent='Running. Space bar lands it.'};
$('f').onsubmit=async e=>{e.preventDefault();const t=$('t').value.trim();if(!t)return;
if(/^\\W*(stop|land|land now|stop now|come down)\\W*$/i.test(t)){$('t').value='';$('msg').textContent='Landing.';return land()}
clearPlan();$('msg').textContent='Thinking...';const d=await post('/plan',{text:t});if(d.error)return;if(d.say){$('t').value='';$('msg').textContent=d.say;return}
$('t').value='';if(d.skill){job=d.skill;$('msg').textContent='Skill: '+job.name+' ('+d.mode+' mode). Press Go.';$('go').hidden=$('no').hidden=false;$('go').focus();return}plan=d.steps;$('msg').textContent='Planned by '+d.who+'. Check it, then press Go.';
for(const s of plan){const l=document.createElement('li');l.textContent=s.do.replaceAll('_',' ')+(s.seconds?' for '+s.seconds+' s':'');$('plan').append(l)}
$('go').hidden=$('no').hidden=false;$('go').focus()};
addEventListener('keydown',e=>{if(e.key==='Escape'){e.preventDefault();return cut()}
const typing=e.target.tagName==='INPUT';if(e.key===' '&&!typing){e.preventDefault();return land()}
if(typing||e.repeat||e.ctrlKey||e.metaKey||e.altKey)return;const p=pads.find(p=>p[2]===e.key.toLowerCase());if(p&&down)nudge(p[0])});
async function tick(){try{const d=await(await fetch('/status')).json();down=d.state==='flying'||d.state==='landing';
let t=!d.joined?'Not on the drone Wi-Fi. Connect the laptop to WIFI_8K__...':!d.fps?'Waiting for video...':
({ground:'On the ground',flying:'FLYING '+d.seconds+' s',landing:'LANDING'})[d.state]+', '+d.fps+' pictures a second';
if(d.doing)t+='. Now: '+d.doing.replaceAll('_',' ');if(d.note)t+='. '+d.note;if(d.saved)t+=(d.recording?'. Recording ':'. Saved ')+d.saved;
$('s').textContent=t;$('bat').textContent='Flown on this battery: '+Math.floor(d.flown/60)+' min '+d.flown%60+' s';$('crash').hidden=!d.crashed;$('nav').hidden=!d.where;$('stale').hidden=!d.outdated;if(d.where){const w=d.where,ft=(v,a,b)=>Math.abs(v).toFixed(1)+' ft '+(v>=0?a:b);
$('ndl').setAttribute('transform','rotate('+w.heading+')');$('hd').textContent='Facing '+w.heading+'\u00b0';$('xy').textContent=ft(w.y,'forward','back')+', '+ft(w.x,'right','left');if(document.activeElement!==$('fence'))$('fence').value=d.fence}
$('auto').hidden=!d.map;if(d.map){const m=d.map,way={0:'the way it faced on the first flight',90:'a quarter turn to the right of its first direction',180:'the opposite of its first direction',270:'a quarter turn to the left of its first direction'}[m.face];
$('mp').textContent=m.spot+': '+m.percent+'% seen, '+m.flights+(m.flights===1?' flight. ':' flights. ')+(m.full?'It has looked all the way around. Name a new spot, or fly again for more detail.':m.flights?'Next: set it on the same spot, facing '+way+'. It plans '+m.turns+' turns.':'Set it down in the middle of the space. It plans '+m.turns+' turns for the first flight.');
$('ms').textContent=m.say;$('open3').hidden=!m.page;const k=m.seen.join();if($('cov').dataset.k!==k){$('cov').dataset.k=k;$('cov').innerHTML=m.seen.map((v,i)=>v?'<path d="M0 0L'+[i-.5,i+.5].map(q=>(49*Math.sin(q*Math.PI/12)).toFixed(1)+' '+(-49*Math.cos(q*Math.PI/12)).toFixed(1)).join('L')+'Z" fill="#0f6b3f"/>':'').join('');$('spots').replaceChildren(...m.spots.map(n=>new Option(n,n)))}}
$('link').textContent=d.drops.length?'Video dropped '+d.drops.length+(d.drops.length===1?' time':' times')+' since you opened this. Longest '+Math.round(Math.max(...d.drops.map(x=>x[1])))+' s.':'';$('here').textContent=!d.place?'Place memory needs RUN SETUP first.':!d.place.known.length?'No places saved yet.':
d.place.name?(d.place.sure?'I see: ':'Maybe: ')+d.place.name:"I don't recognize this view.";
if(d.place&&$('names').children.length!==d.place.known.length)$('names').replaceChildren(...d.place.known.map(n=>{const o=document.createElement('option');o.value=n;return o}));$('lock').hidden=d.unlocked;trim=d.trim;const can=d.unlocked&&!d.crashed&&d.state==='ground'&&d.fps&&d.eyes!==null;
$('wig').disabled=!can;const fly=d.unlocked&&!d.crashed&&d.fps&&d.eyes!==null&&d.steer&&(d.state==='ground'||d.state==='flying'&&d.mode==='run');
for(const b of document.querySelectorAll('[data-k]'))b.disabled=!fly||b.dataset.k==='goto'&&!$('gp').value;
for(const b of document.querySelectorAll('[data-m]')){b.setAttribute('aria-checked',d.mode===b.dataset.m);b.disabled=d.state!=='ground'}
$('cal').textContent=d.camera?'Camera calibrated. Redo':'Calibrate camera';$('mt').textContent=d.mode==='test'?'Takes off, does it, lands. If it fails without crashing, it tries once more. Results go to the learner.':'Does it once, then stays up holding still for your next order. Lands by itself after 3 minutes.';
$('tally').textContent=Object.entries(d.tally||{}).map(([k,v])=>k+': '+v[0]+' of '+v[1]).join(', ');
if(d.place&&$('gp').dataset.n!==d.place.known.join('|')){const v=$('gp').value;$('gp').dataset.n=d.place.known.join('|');$('gp').replaceChildren(...d.place.known.map(n=>new Option(n,n)));if(d.place.known.includes(v))$('gp').value=v}
$('eye').textContent=d.eyes===null?'Self-flying needs RUN SETUP first (on normal Wi-Fi).':d.dark?(d.state==='ground'?'Dark down here (light '+d.light+' of 55). It will lift off, look again from the air, and land if the room really is dark.':'Dark: light '+d.light+', needs 55.'):d.eyes<40?'Camera view: too plain or dark ('+d.eyes+' points)':'Camera view: good ('+d.eyes+' points)'+(d.steer?'':'. Do the wiggle test first.');$('level').disabled=d.state!=='ground';
const pc=(v,a,b)=>v?Math.round(Math.abs(v)*100)+'% '+(v>0?a:b):'';$('tr').textContent='Correcting: '+([pc(trim[0],'right','left'),pc(trim[1],'forward','back')].filter(Boolean).join(', ')||'none');$('takeoff').disabled=!d.unlocked||d.crashed||d.state!=='ground'||!d.fps;
for(const b of document.querySelectorAll('.move'))b.disabled=d.state!=='flying';
$('rec').textContent=d.recording?'Stop recording':'Record';$('rec').className=d.recording?'on':''}
catch{$('s').textContent='The black window was closed. Run RUN DASHBOARD again.'}}
setInterval(tick,500);tick()</script></html>"""


MAP = """<!doctype html><html lang="en"><meta charset="utf-8"><title>My map</title><meta name="viewport" content="width=device-width">
<style>*{box-sizing:border-box}body{margin:0;background:#14181c;color:#eef1f3;font:16px system-ui,sans-serif}
main{max-width:1240px;margin:auto;padding:16px;display:grid;grid-template-columns:minmax(0,1.6fr) minmax(280px,1fr);gap:20px}@media(max-width:860px){main{grid-template-columns:1fr}}
h1{font-size:20px;margin:0}header{grid-column:1/-1;display:flex;gap:16px;align-items:baseline;flex-wrap:wrap}a{color:#7cc4ff}
#m{position:relative;aspect-ratio:4/3;background:#1c2329;border:1px solid #55616b;border-radius:8px;touch-action:none;overflow:hidden}
.pin{position:absolute;transform:translate(-50%,-50%);background:#33404c;border:2px solid #7f8f9c;border-radius:6px;padding:8px 12px;cursor:grab;user-select:none;max-width:46%;text-align:center}
.pin.here{background:#0f6b3f;border-color:#5fe0a0}ul{list-style:none;margin:0;padding:0}li{display:grid;grid-template-columns:96px 1fr;gap:12px;padding:12px 0;border-bottom:1px solid #35404a}
li img{width:96px;height:72px;object-fit:cover;border-radius:4px;background:#000}input,button{font:inherit;color:inherit;background:#26303a;border:1px solid #55616b;border-radius:6px;padding:8px 10px}
input{width:100%;margin-bottom:6px}button{cursor:pointer}small,#msg{color:#b4bec6}</style><main><header><h1>My map</h1><span id="now"></span><a href="/">Back to the dashboard</a></header>
<div><div id="m"></div><p><small>Drag the labels to match your house. Green is where the drone thinks it is.</small></p></div><div><div id="msg" role="status"></div><ul id="l"></ul></div></main><script>
const $=i=>document.getElementById(i);let P=[],drag=0;
async function post(u,b){const d=await(await fetch(u,{method:'POST',headers:{'X-Drone':'1'},body:JSON.stringify(b)})).json();$('msg').textContent=d.error||'';return d}
async function load(){P=await(await fetch('/places')).json();$('m').replaceChildren();$('l').replaceChildren();
if(!P.length)$('msg').textContent='No places yet. Save some from the dashboard.';
for(const p of P){const d=document.createElement('div');d.className='pin';d.textContent=p.name;d.dataset.n=p.name;d.style.left=p.x+'%';d.style.top=p.y+'%';
d.onpointerdown=e=>{d.setPointerCapture(e.pointerId);drag=1};
d.onpointermove=e=>{if(!drag)return;const r=$('m').getBoundingClientRect();p.x=Math.max(3,Math.min(97,(e.clientX-r.left)/r.width*100));p.y=Math.max(4,Math.min(96,(e.clientY-r.top)/r.height*100));d.style.left=p.x+'%';d.style.top=p.y+'%'};
d.onpointerup=()=>{drag=0;post('/place',{id:p.id,x:p.x,y:p.y})};$('m').append(d);
const li=document.createElement('li'),im=document.createElement('img'),b=document.createElement('div'),n=document.createElement('input'),x=document.createElement('button'),s=document.createElement('small');
im.src='/place/'+p.photos[0];im.alt=p.name;n.value=p.name;n.maxLength=40;n.setAttribute('aria-label','Rename '+p.name);n.onchange=async()=>{await post('/place',{id:p.id,name:n.value});load()};
let sure=0;x.textContent='Forget';x.onclick=async()=>{if(!sure){sure=1;x.textContent='Tap again to forget';setTimeout(()=>{sure=0;x.textContent='Forget'},3000);return}await post('/forget',{id:p.id});load()};
s.textContent=' '+p.photos.length+(p.photos.length===1?' view':' views');b.append(n,x,s);li.append(im,b);$('l').append(li)}}
setInterval(async()=>{try{const h=(await(await fetch('/status')).json()).place;$('now').textContent=h.name?(h.sure?'Drone sees: ':'Maybe: ')+h.name:'';
for(const d of document.querySelectorAll('.pin'))d.classList.toggle('here',d.dataset.n===h.name)}catch{$('now').textContent='Dashboard is closed'}},1000);load()</script></html>"""


BOARD_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Calibrate camera</title><style>
html,body{margin:0;height:100%;background:#fff;color:#111;font:18px system-ui,sans-serif;overflow:hidden}
#b{position:absolute;inset:16px 16px 92px;display:grid;place-items:center}svg{max-width:100%;max-height:100%;height:100%}
#f{position:absolute;left:20px;right:20px;bottom:14px;display:flex;gap:18px;align-items:center;flex-wrap:wrap}#s{font-weight:700;font-size:22px}
progress{width:220px;height:16px}button{font:inherit;padding:8px 14px}a{color:#0b5cad}</style>
<div id="b"><svg viewBox="-1 -1 12 9" id="v" role="img" aria-label="Checkerboard"></svg></div>
<div id="f"><span id="s" role="status">Starting...</span><progress id="p" max="14" value="0"></progress><button id="r">Start over</button><a href="/">Back to the dashboard</a></div><script>
const $=i=>document.getElementById(i);let h='';for(let y=0;y<7;y++)for(let x=0;x<10;x++)if((x+y)%2==0)h+='<rect x="'+x+'" y="'+y+'" width="1.002" height="1.002"/>';$('v').innerHTML=h;
$('r').onclick=()=>fetch('/recalibrate',{method:'POST',headers:{'X-Drone':'1'},body:'{}'});
setInterval(async()=>{try{const d=await(await fetch('/camera')).json();$('p').max=d.need;$('p').value=Math.min(d.have,d.need);
$('s').textContent=d.done?d.say+' It sees '+d.camera.view_degrees+' degrees wide.':d.say||'Hold the drone in front of the screen so it sees every square.'}catch{$('s').textContent='Dashboard is closed.'}},300)</script></html>"""


def dashboard(video, flight, eyes, places=None, camera=None, mapper=None):
    base = web(video)

    class Dash(base):
        def answer(self, data):
            self.reply(json.dumps(data).encode(), "application/json")

        def local(self):
            return self.headers.get("Host") == f"127.0.0.1:{WEB_PORT}"

        def do_GET(self):
            if not self.local():
                return self.send_error(403)
            if self.path == "/":
                return self.reply(PAGE.encode(), "text/html; charset=utf-8")
            if self.path == "/status":
                flight.page_seen = time.time()
                s = video.status()
                s.update(state=flight.state, doing=flight.now_doing, note=flight.note,
                         unlocked=flight.passed_test(), flown=int(flight.flown), trim=flight.trim, crashed=flight.crashed,
                         eyes=(eyes.points if eyes.blind() < 1 else 0) if eyes else None,
                         outdated=outdated(), light=round(eyes.light) if eyes else None, dark=bool(eyes and eyes.dark()),
                         steer=bool(eyes and load_steer()), mode=flight.mode, drops=video.drops,
                         map=mapper.status() if mapper else None,
                         where=eyes.where() if eyes else None, fence=drone_skills.FENCE["feet"] if eyes else None,
                         camera=bool(eyes and drone_camera.load()),
                         tally=drone_tune.tally() if eyes else {},
                         place=dict(places.here, known=[p["name"] for p in places.book["places"]]) if places else None,
                         seconds=int(time.time() - flight.started) if flight.state == "flying" else 0)
                return self.answer(s)
            if camera and self.path == "/calibrate":
                return self.reply(BOARD_PAGE.encode(), "text/html; charset=utf-8")
            if camera and self.path == "/camera":
                return self.answer(camera.status())
            if mapper and self.path == "/house":
                try:
                    return self.reply(mapper.page(), "text/html; charset=utf-8")
                except OSError:
                    return self.send_error(404)
            if places and self.path == "/map":
                return self.reply(MAP.encode(), "text/html; charset=utf-8")
            if places and self.path == "/places":
                return self.answer(places.book["places"])
            if places and self.path.startswith("/place/"):
                photo = self.path[7:]
                if photo not in {f for p in places.book["places"] for f in p["photos"]}:
                    return self.send_error(404)
                with open(os.path.join(FOLDER, photo), "rb") as f:
                    return self.reply(f.read(), "image/jpeg")
            super().do_GET()

        def do_POST(self):
            # The X-Drone header stops other websites in this browser from flying it.
            if not self.local() or self.headers.get("X-Drone") != "1":
                return self.send_error(403)
            try:
                size = min(int(self.headers.get("Content-Length") or 0), 20000)
                body = json.loads(self.rfile.read(size) or b"{}")
                if self.path == "/land":
                    flight.land()
                elif self.path == "/cut":
                    flight.cut()
                elif self.path == "/run":
                    flight.run_steps(body.get("steps"))
                elif self.path in ("/remember", "/place", "/forget") and not places:
                    raise ValueError("Run RUN SETUP first, on your normal Wi-Fi.")
                elif self.path == "/remember":
                    p = places.remember(body.get("name", ""))
                    return self.answer({"name": p["name"], "photos": len(p["photos"])})
                elif self.path == "/place":
                    places.change(body.get("id"), body.get("name"), body.get("x"), body.get("y"))
                elif self.path == "/forget":
                    places.forget(body.get("id"))
                elif self.path == "/plan":
                    say = places.answer(str(body.get("text", ""))[:500]) if places else None
                    if say:
                        return self.answer({"say": say})
                    if eyes:
                        known = [p["name"] for p in places.book["places"]] if places else []
                        found = drone_bot.skill(str(body.get("text", ""))[:500], known)
                        if found:
                            kind, options = found
                            title = "go to " + options["place"] if kind == "goto" else drone_skills.NAMES[kind].lower()
                            return self.answer({"skill": {"kind": kind, "options": options, "name": title}, "mode": flight.mode})
                    steps, who = drone_bot.plan(str(body.get("text", ""))[:500], flight.state == "flying")
                    return self.answer({"steps": steps, "who": who})
                elif self.path == "/recalibrate" and camera:
                    camera.restart()
                elif self.path == "/mode":
                    flight.set_mode(body.get("mode"))
                elif self.path == "/skill":
                    if not eyes:
                        raise ValueError("Run RUN SETUP first, on your normal Wi-Fi.")
                    if eyes.blind() > 1 and not eyes.dark():         # dark: it checks again from the air
                        raise ValueError("The camera can't make out the room. More light, or face something with detail.")
                    make = drone_skills.build(body.get("kind"), eyes, places, body)
                    name = make().name
                    flight.do_skill(make, name)
                    return self.answer({"name": name})
                elif self.path in ("/wiggle", "/hallway"):
                    if not eyes:
                        raise ValueError("Run RUN SETUP first, on your normal Wi-Fi.")
                    if eyes.blind() > 1 and not eyes.dark():         # dark: it checks again from the air
                        raise ValueError("The camera can't make out the room. More light, or face something with detail.")
                    if self.path == "/wiggle":
                        flight.run_auto(Wiggle(eyes))
                    else:
                        steer = load_steer()
                        if not steer:
                            raise ValueError("Do the wiggle test first.")
                        flight.run_auto(Hallway(eyes, steer, max(1, min(8, int(body.get("pushes", 2))))))
                elif self.path == "/checked":
                    flight.crashed = False
                elif self.path == "/trim":
                    flight.set_trim(body.get("right", 0), body.get("forward", 0))
                elif self.path == "/level":
                    flight.level()
                elif self.path == "/spot" and mapper:
                    if flight.state != "ground" or flight.steps:
                        raise ValueError("Land first.")
                    return self.answer({"name": drone_auto.start_spot(body.get("name", ""))["name"]})
                elif self.path == "/fence" and eyes:
                    drone_skills.FENCE["feet"] = max(1.0, min(15.0, float(body.get("feet", 3))))
                elif self.path == "/fresh":
                    flight.flown = 0.0
                elif self.path == "/photo":
                    video.photo()
                elif self.path == "/record":
                    video.record()
                else:
                    return self.send_error(404)
                self.answer({})
            except (ValueError, AttributeError, TypeError, OSError) as e:
                self.answer({"error": str(e)})

    return Dash


def main(host=KNOWN_IP, browser=True):
    home()
    video = Video(host)
    flight = Flight(video)
    eyes = Eyes(video) if Eyes else None
    places = Places(video) if Places else None
    camera = drone_camera.Calibrator(video) if Eyes else None
    mapper = drone_auto.Mapper(video, flight) if Eyes else None
    try:
        server = Server(("127.0.0.1", WEB_PORT), dashboard(video, flight, eyes, places, camera, mapper))
    except OSError:
        print("CANNOT START: the live video or another dashboard is still open.\n"
              "Close every other black window, then run this again.")
        return 1
    threading.Thread(target=video.run, daemon=True).start()
    flight.start()
    if eyes:
        flight.eyes = eyes
        eyes.start()
        places.start()
        camera.start()
        mapper.start()
    address = f"http://127.0.0.1:{WEB_PORT}"
    print(f"DRONE DASHBOARD\nOpen in your browser: {address}")
    print("LAND before you close this window. Closing it stops the laptop from controlling the drone.")
    if browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        flight.land("Landing: program stopped")
        print("Landing. Keep this open until it says it's down.")
        end = time.time() + 10
        while flight.state != "ground" and time.time() < end:       # going silent early would drop it
            time.sleep(0.1)
        time.sleep(1)
        print("Down.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
