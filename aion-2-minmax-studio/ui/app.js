const $ = (s, r=document) => r.querySelector(s);
const state = { data:null, goals:[], tab:'gear', charMenuOpen:false, roadmapPop:null, roadmapChar:null, roadmapMore:false, roadmapCompleted:false, current:null, sk:{ data:null, loading:false, skillPath:null, ccImmune:true, charKey:null }, rot:{ classKey:null, fightProfile:'single_target', view:'custom', customLoadout:null, data:null, loading:false, holdLmbRmb:true, macroDelayMs:10, macroLayout:null, rotationOrder:null, qbSig:null, macroView:'custom', durationSec:null, skillOptions:null, specSkill:null, optResult:null, optRunning:false, charKey:null } };
const GOAL_DEFS = [
  {id:'dps', label:'Max DPS', ico:''},
  {id:'tank', label:'Tankiness / Survivability', ico:''},
  {id:'pve', label:'PvE Hard Mode', ico:''},
  {id:'pvp', label:'PvP', ico:''},
  {id:'dungeon', label:'Dungeon Gear Only (F2P)', ico:''},
];
const KIND = {gear:'Gear', enchant:'Enhancement', exceed:'Amplify', stones:'Manastones', theo:'Theostone', arcana:'Arcana', wings:'Wings', stigma:'Stigma', daevanion:'Daevanion', skill:'Skill', soul:'Soul Imprint'};
const REGION_NAME = {nae:'NA East', naw:'NA West', eu:'Europe', asia:'Asia', la:'Latin America'};

function cleanSkillDesc(s){
  return String(s==null?'':s)
    .replace(/@?\{[^}]*\}/g, '')
    .replace(/(?:Fire |Water |Wind |Earth )?Damage(?: over Time)?\s*-\s*/g, '')
    .replace(/Deals\s*-\s*/g, 'Deals ')
    .replace(/reduction@\d+/g, 'reduction')
    .replace(/\s*-\s*,/g, ',')
    .replace(/,\s*-/g, '')
    .replace(/\.\s*,/g, '.')
    .replace(/\s{2,}/g, ' ')
    .replace(/\s+,/g, ',')
    .replace(/\s+\./g, '.')
    .replace(/[\s,-]+$/g, '')
    .trim();
}
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function fmt(n){return (n==null||isNaN(n))?'-':Number(n).toLocaleString('en-US');}
function delta(n){ if(!n) return '<b class="muted">\u00b10</b>'; return '<b class="'+(n>0?'up':'down')+'">'+(n>0?'+':'')+fmt(n)+'</b>'; }
function toast(msg, err){ const t=$('#toast'); t.textContent=msg; t.className='toast'+(err?' err':''); t.style.display='block'; clearTimeout(toast._t); toast._t=setTimeout(()=>t.style.display='none', err?6000:3000); }
function loading(on, text){ $('#loading').style.display=on?'grid':'none'; if(text) $('#loadingText').textContent=text; }

async function api(path, opts){
  const r = await fetch(path, opts);
  let d = null;
  try { d = await r.json(); } catch(e) { throw new Error('Bad response from local server'); }
  if(!r.ok || d.ok===false){ const err = new Error(d.error || ('HTTP '+r.status)); err.status=r.status; throw err; }
  return d;
}
const JSONH = {'Content-Type':'application/json'};

function setCharacterMenu(open){
  state.charMenuOpen=!!open;
  $('#charMenu').hidden=!open;
  $('#charSelect').setAttribute('aria-expanded',String(!!open));
  if(open){closeRoadmapPop();loadProfiles();}
}

async function loadProfiles(){
  try{
    const d=await api('/api/profiles');
    const box=$('#profiles');
    if(!d.profiles.length){box.innerHTML='<div class="empty">No saved characters yet.</div>';return;}
    box.innerHTML=d.profiles.map((p,i)=>{
      const active=state.current && state.current.name===p.name && String(state.current.serverId)===String(p.serverId) && state.current.region===p.region;
      return '<div class="prof '+(active?'active':'')+'" data-profile="'+i+'">'
        + '<button type="button" class="prof-open" aria-label="Open '+esc(p.name)+'"'+(active?' aria-current="true"':'')+'>'
        + (p.profileImage?'<img src="'+esc(p.profileImage)+'" alt="" referrerpolicy="no-referrer">':'<span class="avatar-ph"></span>')
        + '<span style="min-width:0"><span class="n" style="display:block">'+esc(p.name)+'</span><span class="m">'+esc(p.className||'')+' · '+fmt(p.combatPower)+' CP · Item Level '+fmt(p.itemLevel)+'</span></span></button>'
        + '<button type="button" class="prof-action refresh" title="Refresh '+esc(p.name)+'" aria-label="Refresh '+esc(p.name)+'">⟳</button>'
        + '<button type="button" class="prof-action x" title="Remove '+esc(p.name)+'" aria-label="Remove '+esc(p.name)+'">✕</button></div>';
    }).join('');
    box.querySelectorAll('.prof').forEach(el=>{
      const p=d.profiles[Number(el.dataset.profile)];
      const who={region:p.region,serverId:p.serverId,name:p.name,characterId:p.characterId||''};
      el.querySelector('.prof-open').onclick=()=>switchSavedProfile(who);
      el.querySelector('.refresh').onclick=()=>{
        setCharacterMenu(false);
        const active=state.current && state.current.name===p.name && String(state.current.serverId)===String(p.serverId) && state.current.region===p.region;
        analyze(who,{refresh:true,keepGoals:!!active});
      };
      el.querySelector('.x').onclick=async()=>{
        if(!confirm("Remove this saved profile and its local history from this PC?"))return;
        try{
          await api('/api/profiles/delete',{method:'POST',headers:JSONH,body:JSON.stringify({region:p.region,serverId:p.serverId,name:p.name})});
          loadProfiles();
        }catch(e){toast(e.message,true);}
      };
    });
  }catch(e){ /* Keep the last displayed profile list if loading fails. */ }
}

async function switchSavedProfile(who){
  setCharacterMenu(false);
  closeRoadmapPop();
  loading(true,'Opening saved character…');
  try{
    const d=await api('/api/import-notmeter',{method:'POST',headers:JSONH,body:JSON.stringify({recompute:true,localOnly:true,region:who.region,serverId:who.serverId,name:who.name})});
    state.data=d;state.goals=d.goals||[];
    state.current={region:d.snapshot.region,serverId:d.snapshot.serverId,name:d.snapshot.name,characterId:who.characterId||d.snapshot.characterId};
    state.sk.data=null;state.sk.skillPath=null;state.sk.charKey=null;
    state.sk.ccImmune=!(state.goals.includes('pvp')&&!state.goals.includes('pve'));
    state.rot=Object.assign({},state.rot,{classKey:String(d.snapshot.className||'').toLowerCase(),view:'custom',customLoadout:null,data:null,loading:false,macroLayout:null,rotationOrder:null,qbSig:null,skillOptions:null,specSkill:null,optResult:null,optRunning:false,charKey:null});
    render();loadProfiles();
  }catch(e){toast(e.message,true);}
  loading(false);
}

$('#searchForm').addEventListener('submit', async ev=>{
  ev.preventDefault();
  const name = $('#q').value.trim(); const region = $('#region').value;
  if(!name){ toast('Enter a character name.', true); return; }
  loading(true, 'Searching PlayNC\u2026');
  try{
    const d = await api('/api/search?name='+encodeURIComponent(name)+'&region='+encodeURIComponent(region));
    const exact = d.exact || [];
    if(exact.length===1){ loading(false); return analyze({region, serverId:exact[0].serverId, name:exact[0].name, characterId:exact[0].characterId}); }
    const list = exact.length>1 ? exact : d.results;
    loading(false);
    if(!list.length){ $('#results').innerHTML=''; toast('No character named "'+name+'" found in '+REGION_NAME[region]+'.', true); return; }
    $('#results').innerHTML = '<div class="results"><div class="rh">'+(exact.length>1?'Several characters share this name \u2014 pick a server:':'No exact match. Similar names:')+'</div>' +
      list.map(c=>'<div class="rrow" data-region="'+esc(region)+'" data-server="'+esc(c.serverId)+'" data-name="'+esc(c.name)+'" data-cid="'+esc(c.characterId)+'">'+(c.profileImage?'<img src="'+esc(c.profileImage)+'" referrerpolicy="no-referrer" alt="">':'')+'<b>'+esc(c.name)+'</b><span class="muted">Lv.'+esc(c.level)+'</span><span class="srv">'+esc(c.serverName)+'</span></div>').join('') + '</div>';
    $('#results').querySelectorAll('.rrow').forEach(el=>el.addEventListener('click', ()=>{ $('#results').innerHTML=''; analyze({region:el.dataset.region, serverId:el.dataset.server, name:el.dataset.name, characterId:el.dataset.cid}); }));
  }catch(e){ loading(false); toast(e.message, true); }
});

async function analyze(who, opts={}){
  loading(true, opts.refresh ? 'Refreshing live PlayNC data\u2026' : 'Reading live PlayNC profile, gear, stones, skills & Daevanion\u2026');
  try{
    const body = Object.assign({}, who);
    if(opts.keepGoals) body.goals = state.goals;
    const d = await api('/api/analyze', {method:'POST', headers:JSONH, body:JSON.stringify(body)});
    const prevCls = state.rot.classKey; const newCls = (d.snapshot && d.snapshot.className) ? d.snapshot.className.toLowerCase() : null; state.data = d; state.goals = d.goals || []; if(prevCls && newCls && prevCls !== newCls){ state.rot = { classKey:newCls, fightProfile:'single_target', view:'custom', customLoadout:null, data:null, loading:false, holdLmbRmb: state.rot.holdLmbRmb !== false, macroDelayMs: state.rot.macroDelayMs || 10, macroView: state.rot.macroView || 'custom' }; } else { state.rot.data = null; }
    state.current = {region:d.snapshot.region, serverId:d.snapshot.serverId, name:d.snapshot.name, characterId:who.characterId || d.snapshot.characterId}; state.sk.data = null; state.sk.skillPath = null;
    if(opts.refresh && d.progress){
      const p=d.progress;
      toast(p.unchanged && !p.newlyCompleted.length ? 'Refreshed \u2014 no changes since last sync.' : 'Refreshed \u2014 CP '+(p.cpDelta>=0?'+':'')+fmt(p.cpDelta)+', '+p.changes.length+' change(s), '+p.newlyCompleted.length+' upgrade(s) newly completed.');
    }
    render(); loadProfiles();
  }catch(e){ toast(e.message, true); }
  loading(false);
}

function goalToggle(id){
  const i = state.goals.indexOf(id);
  if(i>=0) state.goals.splice(i,1); else state.goals.push(id);
  state.sk.ccImmune = !(state.goals.includes('pvp') && !state.goals.includes('pve'));
  reRank();
}
async function reRank(){
  const s = state.data.snapshot;
  loading(true, 'Re-ranking for your build goals\u2026');
  try{
    let d;
    try{
      d = await api('/api/analyze', {method:'POST', headers:JSONH, body:JSON.stringify({region:s.region, serverId:s.serverId, name:s.name, characterId:state.current.characterId, goals:state.goals, dryRun:true})});
    }catch(err){
      d = await api('/api/import-notmeter', {method:'POST', headers:JSONH, body:JSON.stringify({recompute:true, region:s.region, serverId:s.serverId, name:s.name, goals:state.goals})});
    }
    d.progress = state.data.progress; d.firstSync = state.data.firstSync;
    state.data = d; state.goals = d.goals || [];
    state.rot.data = null; state.sk.data = null;
    render();
    if(state.tab==='rotations') loadRotationSim();
    if(state.tab==='skills') loadSkillCompare();
  }catch(e){ toast(e.message, true); }
  loading(false);
}

async function setOverride(id, done, title){
  const s = state.data.snapshot;
  try{
    await api('/api/override', {method:'POST', headers:JSONH, body:JSON.stringify({region:s.region, serverId:s.serverId, name:s.name, id, done, title})});
    await reRank();
    toast(done ? 'Marked as completed \u2014 saved to this character\'s local profile.' : 'Restored to the roadmap.');
    loadProfiles();
  }catch(e){ toast(e.message, true); }
}

async function exportGuide(){
  const s = state.data.snapshot;
  loading(true, 'Building shareable guide\u2026');
  try{
    const d = await api('/api/export', {method:'POST', headers:JSONH, body:JSON.stringify({region:s.region, serverId:s.serverId, name:s.name, characterId:state.current.characterId, goals:state.goals})});
    const blob = new Blob([d.html], {type:'text/html'});
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = d.filename; document.body.appendChild(a); a.click(); a.remove();
    toast('Saved '+d.filename+' \u2014 share it on Discord.');
  }catch(e){ toast(e.message, true); }
  loading(false);
}

function gradeCls(g){ return 'g-'+(g||''); }

function renderCharacterPicker(d){
  const s=d.snapshot,p=d.progress;
  const avatar=s.profileImage?'<img src="'+esc(s.profileImage)+'" alt="" referrerpolicy="no-referrer">':'<span class="avatar-ph"></span>';
  $('#charSelectLabel').innerHTML=avatar+'<span class="char-select-text"><b class="cname">'+esc(s.name)+'<em>'+esc(s.className)+'</em></b><small>'+fmt(s.combatPower)+' CP · Item Level '+fmt(s.itemLevel)+'</small></span>';
  $('#btnRefresh').disabled=false;$('#btnExport').disabled=false;
  const meta=[s.level?'Lv. '+esc(s.level):'',s.serverName?esc(s.serverName)+(REGION_NAME[s.region]&&REGION_NAME[s.region]!==s.serverName?' ('+esc(REGION_NAME[s.region])+')':''):'',esc(s.raceName||''),esc(s.titleName||'')].filter(Boolean).join(' · ');
  const details=[];
  if(s.wing&&s.wing!=='-')details.push('Wings: '+esc(s.wing));
  if(s.pet&&s.pet!=='-')details.push('Pet: '+esc(s.pet)+(s.petLevel?' (Lv. '+esc(s.petLevel)+')':''));
  if(s.titles&&(s.titles.owned||s.titles.total))details.push('Titles: '+esc(s.titles.owned||0)+'/'+esc(s.titles.total||0));
  if(d.benchmark)details.push('Benchmark: Top '+esc(d.benchmark.sampleSize||'')+' '+esc(d.benchmark.className||'')+(d.benchmark.weaponType?' · '+esc(d.benchmark.weaponType)+' + '+esc(d.benchmark.offhandType||''):''));
  if(d.snapshots)details.push('Snapshots: '+esc(d.snapshots));
  const wasOpen=!!$('#charCurrent details.char-details[open]');
  $('#charCurrent').innerHTML='<div class="char-current"><div class="cmeta">'+meta+'</div><div class="char-kpis">'
    + '<div><b>'+fmt(s.combatPower)+'</b><span>Combat Power</span>'+(p&&p.cpDelta?'<small>'+delta(p.cpDelta)+' since sync</small>':'')+'</div>'
    + '<div><b>'+fmt(s.itemLevel)+'</b><span>Item Level</span>'+(p&&p.ilvlDelta?'<small>'+delta(p.ilvlDelta)+' since sync</small>':'')+'</div>'
    + '<div><b>'+(d.peak.pct!=null?esc(d.peak.pct)+'%':'—')+'</b><span>Of '+esc((d.benchmark&&d.benchmark.className)||'class')+' top</span><small>'+(d.peak.gap?fmt(d.peak.gap)+' CP to go':'Peak reached')+'</small></div>'
    + '</div><div class="char-actions"><span class="sync">Last sync: '+esc(new Date(d.savedAt).toLocaleString())+'</span></div>'
    + (details.length?'<details class="char-details"'+(wasOpen?' open':'')+'><summary>Details</summary><div class="chips">'+details.map(x=>'<span class="chip">'+x+'</span>').join('')+'</div></details>':'')
    + renderImportBanner(d)+renderProgress(d)+'</div>';
}

function renderGates(d){
  return '<div class="side-gates" aria-label="Combat Power progress">'+(d.gates||[]).map(g=>
    '<div class="side-gate '+(g.reached?'done':'')+'" title="'+esc(String(g.label||'')+' CP · '+(g.detail||'')+' · '+(g.reached?'Reached':fmt(g.remaining)+' CP remaining'))+'">'
    + '<div><b>'+esc(g.label)+'</b><span>'+(g.reached?'✓':fmt(g.remaining)+' left')+'</span></div>'
    + '<div class="bar"><i style="width:'+Math.max(0,Math.min(100,Number(g.pct)||0))+'%"></i></div></div>'
  ).join('')+'</div>';
}

function renderProgress(d){
  if(d.firstSync || !d.progress){
    return '<details class="progress first compact-prog"><summary><b>Baseline saved</b> · <span class="muted">First snapshot on this PC — click Refresh after playing to track gains</span></summary>'
      + '<div class="muted" style="margin-top:6px">After you play, click <b>Refresh</b> to see Combat Power / Item Level gains, newly upgraded slots, and which roadmap upgrades you completed.</div></details>';
  }
  const p = d.progress;
  const changes = p.changes.map(c=>'<span>'+esc(c.text)+'</span>').join('');
  const newly = p.newlyCompleted.map(t=>'<span class="done">✓ '+esc(t)+'</span>').join('');
  const hasUpdates = !!(changes || newly || p.cpDelta || p.ilvlDelta);
  if(!hasUpdates) return '';
  return '<details class="progress compact-prog" open>'
    + '<summary><b>Since last sync:</b> CP '+delta(p.cpDelta)+' · iLvl '+delta(p.ilvlDelta)+(p.unchanged&&!newly?' · <span class="muted">No gear/skill changes</span>':'')+'</summary>'
    + '<div class="deltas" style="margin-top:6px"><div>Combat Power '+fmt(p.cpBefore)+' → '+fmt(p.cpAfter)+' '+delta(p.cpDelta)+'</div><div>Item Level '+fmt(p.ilvlBefore)+' → '+fmt(p.ilvlAfter)+' '+delta(p.ilvlDelta)+'</div><div class="muted">Previous: '+esc(new Date(p.previousAt).toLocaleString())+'</div></div>'
    + (changes?'<div class="plist">'+changes+'</div>':'')
    + (newly?'<div class="muted" style="margin-top:6px">Newly completed:</div><div class="plist">'+newly+'</div>':'')
    + '</details>';
}

function renderGoals(){
  return '<div class="goals"><span class="lbl">Build goals</span>' + GOAL_DEFS.map(g=>{
    const on = state.goals.includes(g.id);
    return '<label class="goal '+(on?'on':'')+'" data-goal="'+g.id+'"><input type="checkbox" '+(on?'checked':'')+'><span class="box">'+(on?'\u2713':'')+'</span>'+esc(g.label)+'</label>';
  }).join('') + '<span class="hint">'+(state.goals.length? 'Ranking for: '+state.goals.map(g=>GOAL_DEFS.find(x=>x.id===g).label).join(' + ') : 'No goal selected \u2014 balanced peak ranking. Check any combination to re-rank.')+'</span></div>';
}

function ladderHtml(d, c){
  if(!c.ladder || !d.ladder) return '';
  const race = (d.snapshot.raceName||'').toLowerCase();
  const list = race.includes('elyos') ? d.ladder.elyos : d.ladder.asmodian;
  return '<div class="ladder">'+list.map(x=>'<span class="'+((c.target||'').includes(x[1].split(' (')[0])?'hot':'')+'">'+x[0]+' '+esc(x[1])+'</span>').join('')+'</div>';
}

function f2pFootHtml(c){
  if(!c || !c.f2p) return '';
  const on = !!c.craftedOverride;
  return '<div class="f2pfoot"><span>'+esc(c.craftedNote||'Crafted gear is long-term BiS')+(on && c.dungeonTarget ? ' · dungeon: '+esc(c.dungeonTarget) : '')+'</span>'
    + '<label class="craftlbl" onclick="event.stopPropagation()"><input type="checkbox" class="craftchk" data-slot="'+esc(c.slot)+'" '+(on?'checked':'')+'> Switch to Crafted BiS</label></div>';
}

function gearTargetHtml(d, g){
  const t = (d.gearTargets||{})[g.slot];
  if(!t) return '';
  return '<div class="gtgt" style="padding:6px 10px"><div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;font-size:12px"><span class="muted" style="font-size:10.5px;text-transform:uppercase;letter-spacing:.06em">'+(t.dungeonMode?'Optimal (Dungeon)':'Optimal Target')+'</span><b class="'+(t.met?'ok':'')+'">'+esc(t.target)+(t.targetLevel?' <span class="muted">(Item Level '+esc(t.targetLevel)+')</span>':'')+(t.met?' ✓':'')+'</b></div>'
    + ((t.chips&&t.chips.length)?'<div class="srchips" style="margin-top:5px">'+t.chips.map(x=>'<span class="srchip">'+esc(x)+'</span>').join('')+'</div>':'')+'</div>'
    + f2pFootHtml(t);
}

async function setCraftedSlot(slot, on){
  const s = state.data.snapshot;
  try{
    const d = await api('/api/crafted-slots', {method:'POST', headers:JSONH, body:JSON.stringify({region:s.region, serverId:s.serverId, name:s.name, slot, crafted:on, goals:state.goals})});
    d.progress = state.data.progress; d.firstSync = state.data.firstSync;
    state.data = d; state.goals = d.goals || [];
    render();
  }catch(e){ toast(e.message, true); }
}

function renderCard(d, c, hideNote, defaultOpen=true){
  const top = c.rank<=3 ? ' top'+c.rank : '';
  const icon = c.icon ? '<img src="'+esc(c.icon)+'" alt="" referrerpolicy="no-referrer">' : '';
  return '<div class="card'+top+'" data-id="'+esc(c.id)+'">'
    + '<div class="rank">#'+c.rank+'</div>'
    + '<details class="cfold"'+(defaultOpen?' open':'')+'><summary class="hd" title="Click to collapse / expand">'+icon+'<div class="hdtxt"><h4 class="'+gradeCls(c.targetGrade)+'">'+esc(c.title)+'</h4>'
    + '<div class="tags"><span class="tag kind">'+esc(KIND[c.kind]||c.kind)+'</span><span class="tag">'+esc(c.slotLabel||'')+'</span>'
    + '<span class="tag '+(c.impactLabel||'').toLowerCase()+'">'+esc(c.impactLabel)+' impact'+(c.impactCp?' \u00b7 ~'+fmt(c.impactCp)+' CP of gap (est.)':'')+'</span>'
    + (c.engineNote?'<span class="tag" style="color:#86efac;border-color:rgba(134,239,172,.35)">'+esc(c.engineNote)+'</span>':'')
    + '</div></div><span class="chev" aria-hidden="true"></span></summary>'
    + '<div class="cbody">'
    + '<div class="cmp"><div class="c"><small>You have now</small>'+esc(c.current||'-')+'</div><div class="arrow">\u279c</div><div class="c"><small>Target</small>'+esc(c.target||'-')+'</div></div>'
    + (!c.rolls && !c.rollsList && c.offList && c.offList.length ? '<div class="offlist">Off-goal stones: '+esc(c.offList.join(', '))+'</div>' : '')
    + (c.why?'<div class="why">'+esc(c.kind==='soul' && c.rolls ? c.why.split(' Current soul stats:')[0] : c.why)+'</div>':'')
    + (c.alternatives && c.alternatives.length ? '<div class="alts">Also used by top players: '+esc(c.alternatives.join(' \u00b7 '))+'</div>' : '')
    + cardRollsHtml(d, c)
    + srcHtml(d, c)
    + (c.note && !hideNote?'<div class="note">\u26a0 '+esc(c.note)+'</div>':'')
    + '<div class="cardfoot"><button class="chk" data-done="'+esc(c.id)+'" data-title="'+esc(c.title)+'"><span class="box"></span>'+(c.kind==='stigma'?'Already Maxed / Mark Completed':'Mark Completed')+'</button></div>'
    + '</div></details>' + f2pFootHtml(c) + '</div>';
}

function shortRoadmapAction(c){
  const title=String(c.title||'');
  const slot=c.slotLabel||'';
  if(c.kind==='gear'&&slot)return 'Upgrade '+slot;
  if(c.kind==='enchant'&&slot)return 'Enhance '+slot;
  if(c.kind==='exceed'&&slot)return 'Amplify '+slot;
  if(c.kind==='soul'&&slot)return 'Soul Imprint · '+slot;
  return title.split(' → ')[0];
}

function roadmapGain(c){
  if(c.engineNote){
    const m=String(c.engineNote).match(/[+-]?\d+(?:\.\d+)?%/);
    if(m)return {short:m[0],full:String(c.engineNote)};
  }
  if(c.impactCp){
    const n=Number(c.impactCp);
    return {short:'+'+(n>=1000?(n/1000).toFixed(n>=10000?0:1)+'k':fmt(n)),full:'Estimated ~'+fmt(n)+' CP of gap'};
  }
  return {short:c.impactLabel||'',full:c.impactLabel?c.impactLabel+' impact':''};
}

function renderRoadmap(d){
  const rm=d.roadmap||[];
  const icons={gear:'◇',enchant:'◆',exceed:'◆',stones:'✧',theo:'✧',arcana:'▤',wings:'◇',stigma:'✦',daevanion:'▦',skill:'✦',soul:'✧'};
  const row=c=>{
    const g=roadmapGain(c);
    const active=state.roadmapPop!=null&&String(state.roadmapPop)===String(c.id);
    return '<button type="button" class="rm-row'+(active?' active':'')+'" data-roadmap="'+esc(c.id)+'" aria-haspopup="dialog" aria-controls="roadmapPop" aria-expanded="'+active+'" title="'+esc(c.title+(g.full?' · '+g.full:''))+'">'
      + '<span class="rm-num">'+esc(c.rank)+'</span>'
      + (c.icon?'<img class="rm-icon" src="'+esc(c.icon)+'" alt="" referrerpolicy="no-referrer">':'<span class="rm-icon" aria-hidden="true">'+(icons[c.kind]||'◇')+'</span>')
      + '<span class="rm-action">'+esc(shortRoadmapAction(c))+'</span>'
      + '<span class="rm-gain">'+esc(g.short)+'</span></button>';
  };
  const top=rm.slice(0,8),rest=rm.slice(8);
  let h=renderGates(d)+'<h3>Pursue First <span class="cnt">'+rm.length+'</span></h3>';
  h+=rm.length?'<div class="rm-list">'+top.map(row).join('')+'</div>':'<div class="empty">All upgrades complete.</div>';
  if(rest.length)h+='<details class="rm-more" data-rm-more'+(state.roadmapMore?' open':'')+'><summary>More ('+rest.length+')</summary><div class="rm-list">'+rest.map(row).join('')+'</div></details>';
  h+='<div class="side-extra">';
  if(d.manualDone&&d.manualDone.length){
    h+='<details class="rm-more" data-rm-completed'+(state.roadmapCompleted?' open':'')+'><summary>Completed ('+d.manualDone.length+')</summary><div class="donegrid">'
      +d.manualDone.map(c=>'<div class="doneitem"><span aria-hidden="true">✓</span><div style="flex:1;min-width:0;overflow-wrap:anywhere">'+esc(c.title||c.id)+'</div><button class="btn sm" data-undo="'+esc(c.id)+'">Undo</button></div>').join('')+'</div></details>';
  }
  h+='<details class="rm-more"><summary>About this roadmap</summary><div class="empty">'
    +(d.engineSummary?'<div>Target: '+esc(d.engineSummary.targetName||'Boss')+'</div>':'')
    +(d.benchmarkNote?'<div>'+esc(d.benchmarkNote)+'</div>':'')
    +(d.statPriorities&&d.statPriorities.critCapNote?'<div>50% Critical Hit cap reached.</div>':'')
    +'<div>CP values estimate each upgrade’s share of the gap to the benchmark.</div>'
    +'<div>Benchmark: '+esc((d.benchmark&&d.benchmark.source)||'general rules')+'</div></div></details></div>';
  return h;
}

function closeRoadmapPop(restoreFocus=false){
  const previous=state.roadmapPop;
  state.roadmapPop=null;
  const pop=$('#roadmapPop');
  if(pop){pop.hidden=true;pop.innerHTML='';}
  document.querySelectorAll('[data-roadmap]').forEach(el=>{
    el.classList.remove('active');el.setAttribute('aria-expanded','false');
    if(restoreFocus&&previous!=null&&el.dataset.roadmap===String(previous))el.focus();
  });
}

function renderRoadmapPop(){
  const pop=$('#roadmapPop');
  const c=state.data&&state.roadmapPop!=null?(state.data.roadmap||[]).find(x=>String(x.id)===String(state.roadmapPop)):null;
  if(!c){if(pop){pop.hidden=true;pop.innerHTML='';}state.roadmapPop=null;return;}
  const d=state.data;
  pop.innerHTML='<button type="button" class="rm-pop-close" aria-label="Close upgrade details">✕</button>'+renderCard(d,c,false,true);
  pop.hidden=false;
  pop.querySelector('.rm-pop-close').onclick=()=>closeRoadmapPop(true);
  // The pop-out itself is the expanded detail view; don't collapse its contents.
  const summary=pop.querySelector('details.cfold>summary');
  if(summary){summary.onclick=e=>e.preventDefault();summary.removeAttribute('title');}
  pop.querySelectorAll('[data-done]').forEach(el=>el.onclick=()=>{closeRoadmapPop();setOverride(el.dataset.done,true,el.dataset.title);});
  pop.querySelectorAll('.craftchk').forEach(el=>{el.onclick=e=>e.stopPropagation();el.onchange=()=>setCraftedSlot(el.dataset.slot,el.checked);});
}

function openRoadmapPop(id){
  if(state.charMenuOpen)setCharacterMenu(false);
  state.roadmapPop=String(id);
  document.querySelectorAll('[data-roadmap]').forEach(el=>{
    const active=el.dataset.roadmap===String(id);
    el.classList.toggle('active',active);el.setAttribute('aria-expanded',String(active));
  });
  renderRoadmapPop();
  const pop=$('#roadmapPop');pop.scrollTop=0;pop.focus({preventScroll:true});
}

// Single renderer for gear details shared by Roadmap and Gear & Stones.
function renderGearSections(g, rc){
  const mains = (g && g.mainStats) || [];
  const baseHtml = mains.length
    ? '<div class="gsec" data-gear-section="base"><div class="gsec-lbl"><span>Base Stats</span></div><div class="gbase-row">'
      + mains.map(m=>'<span class="gbase-chip"><b>'+esc(gearStatName(m.name))+'</b> '+esc(m.value||'')+'</span>').join('')
      + '</div></div>'
    : '';

  let subHtml = '';
  let sockHtml = '';
  let theoHtml = '';
  let pursueHtml = '';
  if(rc){
    const cur = rc.current || [];
    const opt = rc.optimal || [];
    const soulRow = cur.find(r=>r.group==='Soul Imprint');
    const subLines = cur.filter(r=>r.group==='Soul line');
    const stones = cur.filter(r=>r.group==='Stone');
    const optStones = opt.filter(o=>o.group==='Stone').map(o=>o.name);
    const theos = cur.filter(r=>r.group==='Theostone');
    const optTheos = opt.filter(o=>o.group==='Theostone').map(o=>o.name);
    const arcSkills = cur.filter(r=>r.group==='Arcana skill');
    const arcOptimal = opt.filter(o=>o.group==='Arcana');

    if(soulRow || subLines.length){
      const srBadge = soulRow
        ? '<span class="'+(soulRow.ok?'gsock-ok':'gsock-swap')+'">Soul Imprint '+esc(soulRow.value)+(soulRow.ok?' ✓':' → 100%')+'</span>'
        : '';
      subHtml = '<div class="gsec" data-gear-section="lines"><div class="gsec-lbl"><span>Substat Lines</span>'+srBadge+'</div>'
        + (subLines.length
          ? '<div class="gsub-grid">' + subLines.map(r=>'<div class="gsub-row'+(r.ok?' ok':(r.weak?' weak':''))+'"><span>'+esc(gearStatName(r.name))+'</span><b>'+esc(r.value||'')+'</b></div>').join('') + '</div>'
          : '<div class="muted" style="font-size:11.5px">No substat lines rolled</div>')
        + '</div>';
    }

    if(stones.length){
      const topRec = optStones[0] || 'Attack';
      const missStones = opt.filter(o=>o.group==='Stone' && !o.matched).map(o=>o.name);
      let mi = 0;
      sockHtml = '<div class="gsec" data-gear-section="stones"><div class="gsec-lbl"><span>Manastone Sockets ('+stones.length+')</span><span>Target: '+esc(optStones.slice(0,3).join(' · ')||'—')+'</span></div>'
        + '<table class="gsock-tbl"><tr><th>#</th><th>Current</th><th>Recommended</th></tr>'
        + stones.map((st, idx)=>{
          const isEmpty = st.name === 'Empty slot';
          const recName = st.ok ? 'Keep ✓' : ('Swap → ' + gearStatName(missStones[mi++] || topRec));
          return '<tr><td class="muted">'+(idx+1)+'</td>'
            + '<td class="'+(isEmpty?'muted':'')+'">'+esc(gearStatName(st.name))+(st.value?' <span class="muted">'+esc(st.value)+'</span>':'')+'</td>'
            + '<td class="'+(st.ok?'gsock-ok':'gsock-swap')+'">'+esc(recName)+'</td></tr>';
        }).join('')
        + '</table></div>';
    }

    if(theos.length || optTheos.length || arcSkills.length || arcOptimal.length){
      const bits = [];
      if(theos.length || optTheos.length){
        const curT = theos.map(t=>t.name).join(', ') || 'None engraved';
        const optT = optTheos.join(' / ') || '—';
        const okT = theos.some(t=>t.ok);
        bits.push('<div class="gsub-row'+(okT?' ok':'')+'" style="grid-column:1/-1"><span>Theostone: <b>'+esc(curT)+'</b></span><span class="'+(okT?'gsock-ok':'gsock-swap')+'">'+(okT?'On-goal ✓':'Target: '+esc(optT))+'</span></div>');
      }
      const arcHtml = (arcSkills.length || arcOptimal.length)
        ? '<div class="gsec" data-gear-section="arcana"><div class="gsec-lbl"><span>Arcana Skills</span></div><div class="gsub-grid">'
          + arcSkills.map(a=>'<div class="gsub-row'+(a.weak?' weak':'')+'"><span>'+esc(gearStatName(a.name))+'</span><b>'+esc(a.value||'')+'</b></div>').join('')
          + (arcOptimal.length?'<div class="gsub-row" style="grid-column:1/-1"><span>Arcana Target</span><span>'+arcOptimal.map(o=>'<span class="'+(o.matched?'gsock-ok':'gsock-swap')+'">'+esc(o.name)+(o.matched?' ✓':'')+'</span>').join(' · ')+'</span></div>':'')
          + '</div></div>'
        : '';
      if(bits.length) theoHtml = '<div class="gsec" data-gear-section="theostone"><div class="gsec-lbl"><span>Theostone</span></div><div class="gsub-grid">'+bits.join('')+'</div></div>';
      theoHtml += arcHtml;
    }

    if(rc.pursue){
      pursueHtml = '<div class="pursue'+(rc.done?' done':'')+'"><span>'+(rc.done?'✓':'▶ Pursue First')+'</span>'+esc(rc.pursue)+'</div>';
    }
  }
  return baseHtml + subHtml + sockHtml + theoHtml + pursueHtml;
}

function gearStatName(name){
  return String(name||'').replace(/([a-z])([A-Z])/g,'$1 $2');
}

function renderGear(d){
  const sp = d.statPriorities || {};
  const es = d.engineSummary;
  const rcMap = d.rollCompare || {};
  const topBar = '<div class="skbar" style="margin-bottom:12px">'
    + '<div class="skgrp"><span>Stone &amp; Roll Targets</span>'
    + '<span class="skpill">'+esc((es && es.targetName) || 'Sim Engine')+'</span></div>'
    + '<div class="sksum">'
    + '<span class="skpill">Weapon: '+esc((sp.weapon||[]).slice(0,3).join(' · ')||'—')+'</span>'
    + '<span class="skpill">Armor: '+esc((sp.armor||[]).slice(0,3).join(' · ')||'—')+'</span>'
    + '</div></div>'
    + (sp.critCapNote ? '<div class="note" style="margin-bottom:12px">ⓘ '+esc(sp.critCapNote)+'</div>' : '');

  const gearList = d.snapshot.gear || [];
  const renderSlot = (g) => {
    const rc = rcMap[g.slot];
    const sectionsHtml = renderGearSections(g, rc);

    return '<div class="gcard r-'+esc(g.grade)+'">'
      + '<div class="gcard-hd">'
      + (g.icon?'<img src="'+esc(g.icon)+'" alt="" referrerpolicy="no-referrer">':'')
      + '<div><div class="slot">'+esc(g.slotLabel)+'</div><div class="nm '+gradeCls(g.grade)+'">'+esc(g.name)+' '+(g.enchant?'+'+g.enchant:'')+(g.exceed?' <span class="muted">(Amp '+g.exceed+')</span>':'')+'</div>'
      + '<div class="sub">'+esc(g.grade||'')+(g.itemLevel?' · Item Level '+g.itemLevel:'')+(g.maxEnchant?' · max +'+g.maxEnchant:'')+(g.arcanaSet?' · Set: '+esc(g.arcanaSet):'')+'</div></div></div>'
      + gearTargetHtml(d, g)
      + (rc && rc.critCapNote ? '<div class="skmeta" style="color:#f1d58a">ⓘ '+esc(rc.critCapNote)+'</div>' : '')
      + sectionsHtml
      + (typeof StudioTC !== 'undefined' ? StudioTC.renderGearTcControls(g, rc, d) : '')
      + '</div>';
  };

  const groups = [
    {key:'weapons', title:'Weapons & Guard', items: gearList.filter(g=>['MainHand','SubHand'].includes(g.slot))},
    {key:'armor', title:'Armor & Wings', items: gearList.filter(g=>['Helmet','Shoulder','Torso','Pants','Gloves','Boots','Cape','Belt','Wings'].includes(g.slot))},
    {key:'acc', title:'Accessories & Runes', items: gearList.filter(g=>['Necklace','Earring1','Earring2','Ring1','Ring2','Bracelet1','Bracelet2','Amulet','Rune1','Rune2'].includes(g.slot))},
    {key:'arcana', title:'Arcana Cards', items: gearList.filter(g=>(g.slot||'').startsWith('Arcana'))},
  ];
  const used = new Set(groups.flatMap(gr=>gr.items.map(x=>x.slot)));
  const other = gearList.filter(g=>!used.has(g.slot));
  if(other.length) groups.push({key:'other', title:'Other Slots', items:other});

  return topBar + groups.filter(gr=>gr.items.length).map(gr=>
    '<details open class="sksec" data-gsec="'+gr.key+'"><summary><span class="chev">▶</span><span>'+esc(gr.title)+'</span><small>'+gr.items.length+' slots</small></summary>'
    + '<div class="gear" style="padding:10px">'+gr.items.map(renderSlot).join('')+'</div></details>'
  ).join('');
}

function renderStats(d){
  if(typeof StudioTC !== 'undefined') return StudioTC.renderStatsTc(d);
  const sp = d.statPriorities || {};
  const rows = d.snapshot.stats.map(s=>'<tr><td>'+esc(s.name)+'</td><td class="num">'+esc(s.value)+'</td><td class="muted">'+esc((s.effects||[]).join(' · '))+'</td></tr>').join('');
  const grp = (k, label)=>'<div style="margin-bottom:10px"><div class="muted" style="font-size:12px;margin-bottom:4px">'+label+'</div><div class="prio">'+(sp[k]||[]).map((x,i)=>'<span data-n="'+(i+1)+'">'+esc(x)+'</span>').join('')+'</div></div>';
  const ew = sp.engineWeights || [];
  const ewHtml = ew.length
    ? '<table class="sktbl" style="margin-top:8px"><tr><th>Stat</th><th>Stone Unit</th><th>Sim Impact</th></tr>'
      + ew.map(w=>'<tr><td>'+esc(w.name)+(w.capped?' <span class="skmeta" style="color:#f1d58a">Capped 50%</span>':'')+'</td><td><span class="skmeta">'+esc(w.unit)+'</span></td><td>'
        + (w.capped ? '<span class="sk-flat">0.0% DPS</span>' : _skPctBadge(w.side==='def'?'EHP':'DPS', w.deltaPct))
        + '</td></tr>').join('')
      + '</table>'
    : '';
  return (sp.critCapNote ? '<div class="note" style="margin-bottom:12px">ⓘ '+esc(sp.critCapNote)+'</div>' : '')
    + '<div class="grid2">'
    + '<details open class="sksec"><summary><span class="chev">▶</span><span>Engine Stat Weights &amp; Stones</span><small>'+esc(sp.targetName||'Live Sim')+'</small></summary><div style="padding:12px">'
      + grp('weapon','Weapon & off-hand manastones')+grp('armor','Armor manastones')+grp('accessory','Accessory soulstones')
      + '<div class="muted" style="font-size:12px;margin-bottom:4px">Theostones</div><div class="prio">'+(sp.theostones||[]).map((x,i)=>'<span data-n="'+(i+1)+'">'+esc(x.replace('Theostone: ',''))+'</span>').join('')+'</div>'
      + ewHtml
      + '<div style="margin-top:10px">'+(sp.focus||[]).map(f=>'<div class="muted" style="font-size:12px">• '+esc(f)+'</div>').join('')+'</div></div></details>'
    + '<details open class="sksec"><summary><span class="chev">▶</span><span>Character Stats</span><small>'+(d.snapshot.sheet?esc(d.snapshot.sheet.valueCount)+' sheet values':'PlayNC')+'</small></summary>'
      + '<table class="sktbl"><tr><th>Stat</th><th class="num">Value</th><th>Effects</th></tr>'+rows+'</table></details>'
    + '</div>';
}

function lvlSelect(s){
  const cur = (s.level==null || s.level==='') ? 1 : Number(s.level);
  const top = Math.max(20, cur, Number(s.autoLevel)||0, 40);
  let opts = '';
  for(let i=0;i<=top;i++) opts += '<option value="'+i+'"'+(i===cur?' selected':'')+'>'+(i===0?'0':i)+'</option>';
  return '<select class="lvlsel'+(s.manualLevel?' manual':'')+'" data-cat="'+esc(s.category)+'" data-skill="'+esc(s.name)+'" title="'+(s.manualLevel?'Manually set (auto: Lv.'+esc(s.autoLevel)+')':'Auto-populated level')+'">'+opts+'</select>';
}

async function setSkillLevel(cat, skill, level){
  const s = state.data.snapshot;
  const y = window.scrollY;
  try{
    const d = await api('/api/skill-levels', {method:'POST', headers:JSONH, body:JSON.stringify({region:s.region, serverId:s.serverId, name:s.name, category:cat, skill, level:Number(level), goals:state.goals})});
    d.progress = state.data.progress; d.firstSync = state.data.firstSync;
    state.data = d; state.goals = d.goals || [];
    state.rot.data = null; state.rot.customLoadout = null; state.rot.macroLayout = null; state.sk.data = null;
    render(); window.scrollTo(0, y);
    if(state.tab==='skills') loadSkillCompare();
  }catch(e){ toast(e.message, true); }
}

function _skCharKey(d){
  const s = (d && d.snapshot) || {};
  return [s.region||'', s.serverId||'', s.name||'', s.className||''].join('|');
}

async function loadSkillCompare(opts={}){
  if(!state.data || !state.data.snapshot) return;
  const s = state.data.snapshot;
  const ck = _skCharKey(state.data);
  if(state.sk.charKey !== ck){ state.sk.charKey = ck; state.sk.skillPath = null; }
  state.sk.loading = true;
  const skSeq = (state.sk.reqSeq = (state.sk.reqSeq || 0) + 1);
  if(opts.renderLoading) render();
  try{
    const body = {
      region: s.region,
      serverId: s.serverId,
      name: s.name,
      className: s.className,
      goals: state.goals,
      ccImmune: state.sk.ccImmune,
      holdLmbRmb: state.rot.holdLmbRmb !== false,
      macroDelayMs: state.rot.macroDelayMs || 10,
    };
    if(state.sk.skillPath) body.skillPath = state.sk.skillPath;
    if(state.rot.macroLayout) body.macroLayout = state.rot.macroLayout;
    const started = await api('/api/skill-compare/start', {method:'POST', headers:JSONH, body:JSON.stringify(body)});
    const jid = started && started.jobId;
    if(!jid) throw new Error('Failed to start skill valuation job');
    while(true){
      if(skSeq !== state.sk.reqSeq) return;
      const st = await api('/api/skill-compare/status?jobId='+encodeURIComponent(jid));
      if(skSeq !== state.sk.reqSeq) return;
      if(st && st.result){
        state.sk.data = st.result;
        state.sk.skillPath = st.result.skillPath;
        state.sk.ccImmune = !!st.result.ccImmune;
        if(state.tab==='skills') render();
      }
      if(!st || st.status==='done') break;
      if(st.status==='error') throw new Error(st.error || 'Skill valuation failed');
      await new Promise(r=>setTimeout(r, 140));
    }
  }catch(e){
    toast(e.message, true);
  }
  if(skSeq === state.sk.reqSeq){
    state.sk.loading = false;
    if(state.tab==='skills') render();
  }
}

async function setSkillPath(path){
  if(!state.data || !state.data.snapshot) return;
  const s = state.data.snapshot;
  const y = window.scrollY;
  state.sk.skillPath = path;
  state.sk.loading = true;
  render(); window.scrollTo(0, y);
  try{
    const body = {
      region: s.region, serverId: s.serverId, name: s.name, className: s.className,
      goals: state.goals, skillPath: path, ccImmune: state.sk.ccImmune,
      holdLmbRmb: state.rot.holdLmbRmb !== false, macroDelayMs: state.rot.macroDelayMs || 10,
    };
    body.saveOnly = true;
    await api('/api/skill-path', {method:'POST', headers:JSONH, body:JSON.stringify(body)});
  }catch(e){ toast(e.message, true); }
  loadSkillCompare({renderLoading: false});
}

async function toggleSkillSpec(skillName, optIdx, curLv, curPicks){
  if(!state.data || !state.data.snapshot) return;
  const s = state.data.snapshot;
  const y = window.scrollY;
  const slots = specSlotsFor(curLv);
  if(slots <= 0) return;
  let next = (curPicks || []).slice();
  const pos = next.indexOf(optIdx);
  if(pos >= 0){
    next.splice(pos, 1);
  } else {
    if(next.length >= slots) next.shift();
    next.push(optIdx);
  }
  next.sort((a,b)=>a-b);
  try{
    const body = {
      region: s.region, serverId: s.serverId, name: s.name, className: s.className,
      skill: skillName, level: curLv, picks: next,
      goals: state.goals, skillPath: state.sk.skillPath, ccImmune: state.sk.ccImmune,
      holdLmbRmb: state.rot.holdLmbRmb !== false, macroDelayMs: state.rot.macroDelayMs || 10,
    };
    body.saveOnly = true;
    await api('/api/skill-specialties', {method:'POST', headers:JSONH, body:JSON.stringify(body)});
    state.rot.data = null;
    loadSkillCompare({renderLoading: false});
  }catch(e){ toast(e.message, true); }
}

function _skIcon(url, name){
  if(url) return '<img class="skico" src="'+esc(url)+'" alt="" referrerpolicy="no-referrer">';
  const ini = String(name||'?').split(/\s+/).map(w=>w[0]||'').join('').slice(0,2).toUpperCase();
  return '<span class="skico-ph">'+esc(ini)+'</span>';
}

function specSlotsFor(lv){ lv = Number(lv||0); return lv>=16 ? 3 : (lv>=12 ? 2 : (lv>=8 ? 1 : 0)); }
function _skPctBadge(label, v){
  const n = Number(v||0);
  if(Math.abs(n) < 0.05) return '<span class="sk-flat">'+label+' 0%</span>';
  return '<span class="'+(n>0?'sk-up':'sk-dn')+'">'+label+' '+(n>0?'+':'')+n.toFixed(1)+'%</span>';
}

function renderSkills(d){
  const sk = d.snapshot.skills || [];
  const sel = d.activeSelection || {};
  const sm = d.stigmaMax || {checked:false, active:false};
  const cmp = state.sk.data;
  const path = (cmp && cmp.skillPath) || state.sk.skillPath || 'balanced';
  const ccImm = cmp ? !!cmp.ccImmune : !!state.sk.ccImmune;

  let stigBox;
  if(sm.needsReconfirm){
    stigBox = '<label class="stigmax warn" style="margin:8px 10px"><input type="checkbox" id="allStigmasMaxed"><span><b>All Stigmas Maxed (Lv. 20)</b><span class="sub">New stigma patch ('+esc(sm.currentPatch)+'). Tick again to re-confirm.</span></span></label>';
  } else {
    stigBox = '<label class="stigmax" style="margin:8px 10px"><input type="checkbox" id="allStigmasMaxed"'+(sm.active?' checked':'')+'><span><b>All Stigmas Maxed (Lv. 20)</b><span class="sub">'+(sm.active?'On — all stigmas count as Lv. 20.':'Marks all stigmas Lv. 20 (saved to profile).')+'</span></span></label>';
  }

  const sum = cmp && cmp.summary;
  const refining = !!(cmp && cmp.wave === 'preview' && state.sk.loading);
  const sumHtml = sum
    ? '<div class="sksum">'
      + '<span class="skpill '+(sum.dpsDeltaPct>0.05?'sk-up':(sum.dpsDeltaPct<-0.05?'sk-dn':''))+'">DPS '+(sum.dpsDeltaPct>0?'+':'')+Number(sum.dpsDeltaPct||0).toFixed(1)+'%</span>'
      + '<span class="skpill '+(sum.tankDeltaPct>0.05?'sk-up':(sum.tankDeltaPct<-0.05?'sk-dn':''))+'">EHP '+(sum.tankDeltaPct>0?'+':'')+Number(sum.tankDeltaPct||0).toFixed(1)+'%</span>'
      + '<span class="skpill">'+sum.upgradesCount+' level'+(sum.upgradesCount===1?'':'s')+(sum.specSwapsCount?' · '+sum.specSwapsCount+' spec'+(sum.specSwapsCount===1?'':'s'):'')+'</span>'
      + ((refining || state.sk.loading) ? '<span class="skpill" style="color:#f1d58a">Recalculating…</span>' : '')
      + '</div>'
    : '<div class="sksum"><span class="skpill">'+(state.sk.loading?'Calculating…':'Loading comparison…')+'</span></div>';

  const ctrlBar = '<div class="skbar">'
    + '<div class="skgrp"><span>Skill Path</span><div class="skseg">'
    + '<button class="'+(path==='offensive'?'on off':'')+'" data-skpath="offensive" title="Weights DPS-driving skills & damage specializations">Offensive</button>'
    + '<button class="'+(path==='balanced'?'on':'')+'" data-skpath="balanced" title="Balances DPS and survivability">Balanced</button>'
    + '<button class="'+(path==='defensive'?'on def':'')+'" data-skpath="defensive" title="Weights mitigation, shields, blocks & sustain specializations">Defensive</button>'
    + '</div></div>'
    + '<div class="skgrp"><span>Target</span><div class="skseg">'
    + '<button class="'+(ccImm?'on':'')+'" data-skcc="1" title="Drops CC-only specializations that do nothing on CC-immune bosses">CC-Immune Boss</button>'
    + '<button class="'+(!ccImm?'on':'')+'" data-skcc="0" title="Enables CC and stun/impact bonus specializations">CC-Vulnerable</button>'
    + '</div></div>'
    + sumHtml + '</div>';

  if(!cmp){
    const skelSec = (cat, title) => {
      const list = sk.filter(x=>x.category===cat);
      if(!list.length) return '';
      return '<details open class="sksec"><summary><span class="chev">▶</span><span>'+esc(title)+'</span><small>'+list.length+' skills · calculating…</small></summary>'
        + '<table class="sktbl"><tr><th class="actcell">On</th><th>Skill</th><th>Current</th>'+(typeof StudioTC!=='undefined'?'<th>TC</th>':'')+'<th>Optimal</th><th>Impact</th></tr>'
        + list.slice(0, 10).map(s=>'<tr><td class="actcell"><input type="checkbox" checked disabled></td>'
          + '<td><div class="skname">'+_skIcon(s.icon, s.name)+'<span>'+esc(s.name)+'</span></div></td>'
          + '<td>Lv.'+esc(s.level||1)+'</td>'
          + (typeof StudioTC!=='undefined'?'<td>'+StudioTC.renderSkillTcCell(s, cat)+'</td>':'')
          + '<td><span class="sk-skel"></span></td>'
          + '<td><span class="sk-skel" style="width:78px"></span></td></tr>').join('')
        + '</table></details>';
    };
    return ctrlBar
      + '<div class="skfirst"><div class="skfirst-hd"><span>Upgrade These First</span><small>Running sim-engine valuation in background…</small></div>'
      + '<div class="skfirst-list"><span class="sk-skel" style="width:160px;height:26px"></span><span class="sk-skel" style="width:160px;height:26px"></span><span class="sk-skel" style="width:160px;height:26px"></span></div></div>'
      + skelSec('Active', 'Active Skills') + skelSec('Dp', 'Stigmas') + skelSec('Passive', 'Passive Skills');
  }

  // "Upgrade These First" priority banner (real level upgrades only — never 16 -> 16!)
  const uf = (cmp.upgradeFirst || []).filter(u=>u.optimalLevel > u.currentLevel).sort((a,b)=>Math.max(Math.abs(b.dpsDeltaPct||0),Math.abs(b.tankDeltaPct||0)) - Math.max(Math.abs(a.dpsDeltaPct||0),Math.abs(a.tankDeltaPct||0)));
  const sw = cmp.specSwaps || [];
  let firstHtml = '';
  if(uf.length){
    firstHtml += '<div class="skfirst"><div class="skfirst-hd"><span>Upgrade These First</span><small title="'+esc(cmp.rankingNote||'')+'">Priority by sim gain / level ⓘ</small></div><div class="skfirst-list">'
      + uf.map((u, idx)=>{
        const lvTxt = 'Lv.'+u.currentLevel+'→'+u.optimalLevel;
        const effTxt = Math.abs(u.dpsDeltaPct) >= Math.abs(u.tankDeltaPct)
          ? _skPctBadge('DPS', u.dpsDeltaPct)
          : _skPctBadge('EHP', u.tankDeltaPct);
        return '<div class="skfchip"><span class="rk">#'+(idx+1)+'</span>'+_skIcon(u.iconUrl, u.name)+'<b>'+esc(u.name)+'</b><span class="sklv raise">'+lvTxt+'</span><span class="skimp">'+effTxt+'</span></div>';
      }).join('')
      + '</div></div>';
  }
  if(sw.length){
    firstHtml += '<div class="skfirst" style="margin-top:8px"><div class="skfirst-hd"><span>Specialty Swaps (Keep Current Level)</span><small>Free specialty tweaks</small></div><div class="skfirst-list">'
      + sw.map(u=>{
        const addTxt = (u.specAdd||[]).map(i=>'+'+i).join(' ');
        return '<div class="skfchip">'+_skIcon(u.iconUrl, u.name)+'<b>'+esc(u.name)+'</b><span class="sklv keep">Lv.'+u.currentLevel+' · '+esc(addTxt||'swap')+'</span></div>';
      }).join('')
      + '</div></div>';
  }

  const snapMap = {};
  sk.forEach(s=>{ snapMap[s.category+'|'+s.name] = s; });

  const renderSection = (cat, title, extraTopHtml)=>{
    const items = (cmp.sections && cmp.sections[cat]) || [];
    const actCnt = items.filter(x=>x.active).length;
    const hasReset = (sel[cat] && sel[cat].customized) || items.some(x=>x.manualLevel || x.specsCustomized);
    const isActiveCat = cat === 'Active';

    const rowsHtml = items.map(it=>{
      const sObj = snapMap[cat+'|'+it.name] || {category:cat, name:it.name, level:it.currentLevel, manualLevel:it.manualLevel, autoLevel:it.autoLevel};
      const lvDiff = it.optimalLevel - it.currentLevel;
      const lvCls = it.levelAction === 'raise' ? 'raise' : (it.levelAction === 'lower' ? 'lower' : 'keep');
      const lvDiffTxt = lvDiff > 0 ? (' (+'+lvDiff+')') : (lvDiff < 0 ? (' ('+lvDiff+')') : '');
      const lvTitle = it.levelAction === 'lower' ? ('Optional points to spare (benchmark runs Lv.'+it.optimalLevel+')') : (it.levelAction === 'raise' ? 'Recommended upgrade' : 'At optimal level');

      let curSpecHtml = '';
      let optSpecHtml = '';
      if(isActiveCat && it.specOptions && it.specOptions.length && it.active){
        const slots = specSlotsFor(it.currentLevel);
        curSpecHtml = '<div class="skspec-row" title="Click to set your current in-game specializations ('+slots+' slot'+(slots===1?'':'s')+' at Lv.'+it.currentLevel+')">'
          + it.specOptions.map(o=>{
            const unlocked = o.level <= it.currentLevel;
            const on = (it.currentSpecs||[]).includes(o.index);
            const tip = '#'+o.index+' (Lv.'+o.level+'): '+o.text+(o.deadCc?' [Dead vs CC-Immune]':'');
            return '<button type="button" class="sksp'+(on?' on':'')+(unlocked?'':' locked')+'" data-skspec-skill="'+esc(it.name)+'" data-skspec-idx="'+o.index+'" data-skspec-lv="'+it.currentLevel+'" data-skspec-cur="'+esc((it.currentSpecs||[]).join(','))+'"'+(unlocked?'':' disabled')+' title="'+esc(tip)+'">'+o.index+'</button>';
          }).join('')
          + '</div>';

        const addSet = new Set((it.specChanges && it.specChanges.add) || []);
        const rmSet = new Set((it.specChanges && it.specChanges.remove) || []);
        const keepSet = new Set((it.specChanges && it.specChanges.keep) || []);
        const shown = [...keepSet, ...addSet, ...rmSet].sort((a,b)=>a-b);
        optSpecHtml = '<div class="skspec-row">'
          + shown.map(idx=>{
            const o = it.specOptions.find(x=>x.index===idx) || {index:idx, level:0, text:''};
            const cls = addSet.has(idx) ? 'add' : (rmSet.has(idx) ? 'rm' : 'keep');
            const pfx = addSet.has(idx) ? '+' : (rmSet.has(idx) ? '−' : '');
            const actLbl = addSet.has(idx) ? 'Add' : (rmSet.has(idx) ? 'Remove' : 'Keep');
            return '<span class="sksp '+cls+'" title="'+esc(actLbl+' #'+idx+' (Lv.'+o.level+'): '+o.text)+'">'+pfx+idx+'</span>';
          }).join('')
          + '</div>';
      }

      const castsTxt = (it.castsPerMin > 0 ? '<span class="skmeta">'+it.castsPerMin+'/m</span>' : '') + (it.mpFlag ? '<span class="skmeta" style="color:#f1d58a;cursor:help" title="'+esc(it.mpNote||'MP bottleneck in current rotation')+'">MP ⓘ</span>' : '') + (it.staggerWindow ? '<span class="skmeta" style="color:#8f9bb3;cursor:help" title="'+esc(it.staggerNote||'Limited Stagger / Exhaust window')+'">Stagger ⓘ</span>' : '');
      return '<tr class="'+(it.active?'':'inactive')+'">'
        + '<td class="actcell"><input type="checkbox" class="actchk" data-cat="'+esc(cat)+'" data-skill="'+esc(it.name)+'" aria-label="Active"'+(it.active?' checked':'')+'></td>'
        + '<td><div class="skname">'+_skIcon(it.iconUrl, it.name)+'<span>'+esc(it.name)+'</span>'+castsTxt+'</div></td>'
        + '<td><div class="skcell">'+lvlSelect(sObj)+curSpecHtml+'</div></td>'
        + (typeof StudioTC !== 'undefined' ? '<td>'+StudioTC.renderSkillTcCell({name:it.name, level:it.currentLevel, specialties:it.specOptions||[]}, cat)+'</td>' : '')
        + '<td><div class="skcell"><span class="sklv '+lvCls+'" title="'+esc(lvTitle)+'">Lv.'+it.optimalLevel+lvDiffTxt+'</span>'+optSpecHtml+'</div></td>'
        + '<td><div class="skimp">'+_skPctBadge('DPS', it.dpsDeltaPct)+_skPctBadge('Tank', it.tankDeltaPct)+'</div></td>'
        + '</tr>';
    }).join('');

    return '<details open class="sksec" data-sksec="'+esc(cat)+'"><summary><span class="chev">▶</span><span>'+esc(title)+'</span><small>'+actCnt+'/'+items.length+' active</small>'
      + '<span class="sksec-r">'+(hasReset?'<button type="button" class="resetlink" data-reset-cat="'+esc(cat)+'">Reset</button>':'')+'</span></summary>'
      + (extraTopHtml||'')
      + '<table class="sktbl"><tr><th class="actcell">On</th><th>Skill</th><th>Current'+(isActiveCat?' &amp; Specialties':'')+'</th>'+(typeof StudioTC!=='undefined'?'<th>TC'+(isActiveCat?' &amp; Specs':'')+'</th>':'')+'<th>Optimal'+(isActiveCat?' &amp; Specialties':'')+'</th><th>Impact</th></tr>'+rowsHtml+'</table></details>';
  };

  const isHealer = ['cleric','chanter'].includes(String((d.snapshot&&d.snapshot.className)||'').toLowerCase());
  const healNote = isHealer ? '<div class="healer-note">Note: DPS and survivability are modeled here; party healing throughput is not modeled yet.</div>' : '';
  return ctrlBar + healNote + '<div class="'+(state.sk.loading?'sk-recalc':'')+'">' + firstHtml
    + renderSection('Active', 'Active Skills')
    + renderSection('Dp', 'Stigmas', stigBox)
    + renderSection('Passive', 'Passive Skills') + '</div>';
}

function bindSkills(){
  const dash = $('#dash'); if(!dash) return;
  dash.querySelectorAll('[data-skpath]').forEach(el=>el.onclick = ()=>{ if(el.dataset.skpath !== state.sk.skillPath) setSkillPath(el.dataset.skpath); });
  dash.querySelectorAll('[data-skcc]').forEach(el=>el.onclick = ()=>{
    const v = el.dataset.skcc === '1';
    if(v !== state.sk.ccImmune){ state.sk.ccImmune = v; loadSkillCompare({renderLoading:true}); }
  });
  dash.querySelectorAll('[data-skspec-skill]').forEach(el=>el.onclick = ()=>{
    const cur = (el.dataset.skspecCur||'').split(',').filter(Boolean).map(Number);
    toggleSkillSpec(el.dataset.skspecSkill, Number(el.dataset.skspecIdx), Number(el.dataset.skspecLv), cur);
  });
}

function daevEffText(n){
  return (n.effects||[]).map(e=>e.name+' '+(e.percent && typeof e.value==='number' ? '+'+e.value+'%' : '+'+(e.value??''))).join(', ');
}
const DAEV_ACTION = {keep:'Keep', add:'Add \u2014 recommended', remove:'Remove \u2014 reallocate', start:'Start', none:'Not opened'};

function daevNodeGrid(b){
  if(!b.nodes || !b.nodes.length) return '<div class="muted" style="font-size:12px;margin-top:8px">Node layout is available after a NotMeter import (NMCHAR code or decoded JSON). PlayNC only reports opened node counts.</div>';
  const rows = b.nodes.map(n=>n.row), cols = b.nodes.map(n=>n.col);
  const r0 = Math.min(...rows), c0 = Math.min(...cols), nr = Math.max(...rows)-r0+1, nc = Math.max(...cols)-c0+1;
  const cells = new Array(nr*nc).fill(null);
  b.nodes.forEach(n=>{ cells[(n.row-r0)*nc + (n.col-c0)] = n; });
  const o = b.optimizer;
  const html = cells.map(n=>{
    if(!n) return '<span class="dn empty"></span>';
    const eff = daevEffText(n);
    let cls;
    if(n.start) cls = 'start';
    else if(o && n.action==='remove') cls = 'open rm';
    else if(o && n.action==='add') cls = 'closed add';
    else cls = n.open ? 'open' : 'closed';
    const act = o ? (DAEV_ACTION[n.action] || '') : (n.open ? 'opened' : 'not opened');
    const cost = (!n.start && n.cost!=null) ? ' \u00b7 '+n.cost+' pt'+(n.cost===1?'':'s') : '';
    return '<span class="dn '+cls+' g-'+esc(n.grade||'')+'" title="'+esc((n.grade||'')+cost+(eff?' \u00b7 '+eff:'')+' \u00b7 '+act)+'"></span>';
  }).join('');
  let out = '<div class="dgrid" style="grid-template-columns:repeat('+nc+',18px)">'+html+'</div>';
  if(!o){
    return out + '<div class="dlegend"><span><i class="dn open"></i>Opened</span><span><i class="dn closed"></i>Not opened</span><span><i class="dn start"></i>Start</span></div>';
  }
  out += '<div class="dlegend"><span><i class="dn start"></i>Start</span><span><i class="dn open"></i>Keep</span><span><i class="dn closed add"></i>Add (Green)</span><span><i class="dn open rm"></i>Remove (Red)</span></div>';
  const zero = !o.removeCount && !o.addCount;
  out += '<div class="dopt"><div class="doptline"><b>Stat-Optimized Respec</b> <span class="muted">\u00b7 '+esc(o.className||'')+' \u00b7 '+esc(o.goalLabel||'balanced')+'</span></div>'
    + '<div class="'+(zero?'up':'')+'">'+esc(o.summary)+'</div>'
    + (zero?'':'<div class="muted" style="font-size:11px">Moves '+o.removePoints+' pts from red tiles to green tiles \u00b7 same '+o.budget+' pts</div>')
    + '</div>';
  return out;
}

function renderDaevCompare(d){
  const dc = d.daevCompare; if(!dc) return '';
  const goals = (d.goals||[]).map(g=>(GOAL_DEFS.find(x=>x.id===g)||{}).label).filter(Boolean).join(' + ') || 'balanced';
  return '<div class="panel" style="margin-bottom:12px"><h3>Daevanion · Current vs Optimal <span class="muted" style="font-weight:400;font-size:12px">· top '+esc(dc.className)+' average · goals: '+esc(goals)+'</span></h3>'
   + '<div class="dboards">' + dc.boards.map(b=>{
      const behind = b.gapToTopAvg>0;
      return '<details class="dboard'+(b.pursueFirst?' first':'')+'"><summary>'
       + '<div class="dbhead"><b>'+esc(b.name)+'</b>'+(b.pursueFirst?'<span class="pf">Pursue First</span>':'')+'</div><div class="hintx" style="font-size:11px;color:#7f8ca3;margin-top:2px">Click to expand board ▾</div>'
       + '<div class="dbbar"><i style="width:'+b.pct+'%"></i>'+(b.targetPct!=null?'<u style="left:'+Math.min(100,b.targetPct)+'%" title="Top average"></u>':'')+'</div>'
       + '<div class="dbnums"><span>Current <b>'+b.open+'</b> / '+b.total+'</span>'+(b.optimizer?'<span class="pts" title="Points already spent on this board, and the points needed to open every tile. The optimizer respecs within the points you already spent."><b>'+b.optimizer.budget+'</b> pts spent'+(b.optimizer.fillPoints?' · '+b.optimizer.fillPoints+' pts to fill the board':'')+'</span>':'')+'<span>Optimal <b>'+(b.topAvg!=null?b.topAvg:'—')+'</b> top avg · '+b.total+' cap</span>'
       + '<span class="'+(behind?'down':'up')+'">'+(behind ? b.gapToTopAvg+' behind' : '✓ at/above avg')+' · '+b.unopened+' unopened</span></div>'
       + '</summary><div class="dbbody">'+daevNodeGrid(b)+'</div></details>';
    }).join('') + '</div></div>';
}

function renderTitleCompare(d){
  const tc = d.titleCompare; if(!tc) return '';
  const goals = (d.goals||[]).map(g=>(GOAL_DEFS.find(x=>x.id===g)||{}).label).filter(Boolean).join(' + ') || 'balanced';
  const cur = tc.categoriesKnown
    ? tc.slots.map(s=>'<div class="tslot"><small>'+esc(s.slot)+' slot</small>'+(s.equipped.length?s.equipped.map(x=>'<span class="rp '+(x.grade?'':'')+'">'+esc(x.name)+'</span>'+(x.stats&&x.stats.length?'<div class="tstats">'+esc(x.stats.join(' · '))+'</div>':'')).join(''):'<span class="rp weak">Empty</span>')+'</div>').join('')
    : (tc.equipped.length ? tc.equipped.map(x=>'<span class="rp">'+esc(x.name)+'</span>').join('') : '<span class="muted">No equipped titles reported</span>');
  const opt = tc.priority.map((s,i)=>'<div class="tslot"><small>'+(i===0?'Priority slot':'Slot')+'</small><span class="rp '+(tc.slots.find(x=>x.slot===s&&x.filled)?'ok':'miss')+'">'+esc(s)+' title'+(tc.slots.find(x=>x.slot===s&&x.filled)?' ✓':'')+'</span></div>').join('');
  return '<div class="panel" style="margin-bottom:12px"><h3>Titles · Current vs Optimal <span class="muted" style="font-weight:400;font-size:12px">· goals: '+esc(goals)+'</span></h3>'
   + '<div class="rolls"><div class="rcols"><div class="rcol"><div class="rh">Current · collected <b>'+esc(tc.owned??'—')+'</b> / '+esc(tc.total??'—')+(tc.appearance?' · shown: '+esc(tc.appearance):'')+'</div>'+cur+'</div>'
   + '<div class="rcol"><div class="rh opt">Optimal · slot priority for your goals</div>'+opt+'<div class="muted" style="font-size:11.5px;margin-top:6px">Collection target: '+esc(tc.total??'—')+' titles. No verified top-player title list is bundled, so slots are compared, not specific title names.</div></div></div>'
   + '<div class="pursue"><span>▶ Pursue First</span>'+esc(tc.pursue)+'</div></div></div>';
}

function renderDaev(d){
  const avg = (d.benchmark||{}).daevanionAvgNodes || {};
  const rows = d.snapshot.daevanion.map(b=>{
    const a = avg[b.name];
    const pct = b.total ? Math.round(b.open*100/b.total) : 0;
    return '<tr><td>'+esc(b.name)+'</td><td class="num">'+b.open+' / '+b.total+'</td><td><div class="mini '+(a!=null && b.open>=a?'gold':'')+'"><i style="width:'+pct+'%"></i></div></td><td class="num">'+(a!=null?a:'\u2014')+'</td><td class="num">'+(a!=null?(b.open>=a?'<span class="up">\u2713</span>':'<span class="down">-'+(a-b.open)+'</span>'):'')+'</td></tr>';
  }).join('');
  const t = d.snapshot.titles;
  return renderDaevCompare(d) + renderTitleCompare(d) + '<div class="grid2"><div class="panel"><h3>Wings & pet</h3>'
  + '<div style="margin-top:10px">Wings: <b>'+esc(d.snapshot.wing||'-')+'</b>'+(d.snapshot.wingSkin?' <span class="muted">(skin: '+esc(d.snapshot.wingSkin)+')</span>':'')+'</div>'
  + '<div>Pet: <b>'+esc(d.snapshot.pet||'-')+'</b></div>'
  + '<h3 style="margin-top:14px">Dungeon entry CP</h3><table>'+(d.dungeonEntryCp||[]).map(r=>'<tr><td>'+esc(r[0])+'</td><td class="muted">'+esc(r[1])+'</td></tr>').join('')+'</table></div></div>';
}

function render(){
  const d = state.data; if(!d) return;
  const openBoards = [...document.querySelectorAll('details.dboard[open] summary b')].map(x=>x.textContent);
  const charKey=[d.snapshot.region,d.snapshot.serverId,d.snapshot.name].join('|');
  if(state.roadmapChar!==charKey){state.roadmapChar=charKey;state.roadmapPop=null;state.roadmapMore=false;state.roadmapCompleted=false;}
  const closedSkSecs = [...document.querySelectorAll('details.sksec:not([open])')].map(x=>x.dataset.sksec);
  $('#welcome').style.display='none';
  const dash = $('#dash'); dash.style.display='block';
  if(typeof StudioTC !== 'undefined') StudioTC.init(d);
  const liveBtn = $('#btnLiveToggle'); if(liveBtn) liveBtn.hidden = false;
  const tabs = [['gear','Gear & Stones', d.snapshot.gear.length],['stats','Stats & Priorities'],['skills','Skills & Stigmas'],['rotations','Skill Panel & Macro'],['daev','Daevanion & Titles']];
  if(!tabs.some(t=>t[0]===state.tab))state.tab='gear';
  renderCharacterPicker(d);
  const side=$('#roadmapSide');
  const sideScroll=side.scrollTop;
  side.innerHTML=renderRoadmap(d);
  side.scrollTop=sideScroll;
  const liveCollapsed = !!(state.live && state.live.collapsed);
  dash.innerHTML = renderGoals()
    + (typeof StudioTC !== 'undefined' ? StudioTC.renderTcStrip() : '')
    + '<div class="data-workspace'+(liveCollapsed?' live-collapsed':'')+'" id="dataWorkspace"><div class="data-area" id="dataArea">'
    + '<div class="tabs">' + tabs.map(t=>'<button class="tab '+(state.tab===t[0]?'on':'')+'" data-tab="'+t[0]+'">'+t[1]+(t[2]!=null?'<span class="cnt">'+t[2]+'</span>':'')+'</button>').join('') + '</div>'
    + '<div class="pane '+(state.tab==='gear'?'on':'')+'" id="gearPane">'+renderGear(d)+'</div>'
    + '<div class="pane '+(state.tab==='stats'?'on':'')+'" id="statsPane">'+renderStats(d)+'</div>'
    + '<div class="pane '+(state.tab==='skills'?'on':'')+'" id="skillsPane">'+renderSkills(d)+'</div>'
    + '<div class="pane '+(state.tab==='rotations'?'on':'')+'" id="rotPane">'+(typeof StudioTC!=='undefined'?StudioTC.renderSkillPanelMacro(d):renderRotations(d))+'</div>'
    + '<div class="pane '+(state.tab==='daev'?'on':'')+'" id="daevPane">'+renderDaev(d)+'</div>'
    + '</div><aside class="live-side" id="studioLivePanel" aria-label="Live Min-Max Preview"></aside></div>';
  $('#btnRefresh').onclick = ()=>{setCharacterMenu(false);analyze(state.current, {refresh:true, keepGoals:true});};
  $('#btnExport').onclick = ()=>{setCharacterMenu(false);exportGuide();};
  dash.querySelectorAll('.goal').forEach(el=>el.onclick = (e)=>{ e.preventDefault(); goalToggle(el.dataset.goal); });
  dash.querySelectorAll('.tab').forEach(el=>el.onclick = ()=>{ state.tab = el.dataset.tab; render(); if(state.tab==='skills' && !state.sk.data && !state.sk.loading) loadSkillCompare(); });
  if(typeof StudioTC !== 'undefined'){
    const rAll = $('#btnTcResetAll'); if(rAll) rAll.onclick = ()=>StudioTC.resetAll();
    const scBtn = $('#btnShortcuts'); if(scBtn) scBtn.onclick = ()=>{ const m=$('#shortcutsModal'); if(m) m.style.display='grid'; };
    if(state.tab==='gear') StudioTC.bindGearTc($('#gearPane'));
    if(state.tab==='stats') StudioTC.bindStatsTc($('#statsPane'));
    if(state.tab==='skills'){ bindSkills(); StudioTC.bindSkillsTc($('#skillsPane')); if(!state.sk.data && !state.sk.loading) loadSkillCompare(); }
    if(state.tab==='rotations') StudioTC.bindSkillPanelMacro();
    if(state.tab==='daev') StudioTC.enhanceDaevanion($('#daevPane'), d);
    StudioTC.renderLivePanel();
    if(!state.live.data && state.live.status==='idle') StudioTC.scheduleLive(true);
  } else {
    if(state.tab==='rotations'){ bindRotations(); if(!state.rot.data && !state.rot.loading) loadRotationSim(); }
    if(state.tab==='skills'){ bindSkills(); if(!state.sk.data && !state.sk.loading) loadSkillCompare(); }
  }
  dash.querySelectorAll('[data-undo]').forEach(el=>el.onclick = ()=>setOverride(el.dataset.undo, false));
  dash.querySelectorAll('.craftchk').forEach(el=>{ el.onclick = (e)=>e.stopPropagation(); el.onchange = ()=>setCraftedSlot(el.dataset.slot, el.checked); });
  const smBox = $('#allStigmasMaxed');
  if(smBox) smBox.onchange = ()=>setStigmasMaxed(smBox.checked);
  dash.querySelectorAll('.actchk').forEach(el=>el.onchange = ()=>setActiveSkill(el.dataset.cat, el.dataset.skill, el.checked));
  dash.querySelectorAll('.lvlsel').forEach(el=>el.onchange = ()=>setSkillLevel(el.dataset.cat, el.dataset.skill, el.value));
  dash.querySelectorAll('[data-reset-cat]').forEach(el=>el.onclick = ()=>setActiveSkill(el.dataset.resetCat, null, false, true));
  if(openBoards.length) dash.querySelectorAll('details.dboard').forEach(dt=>{ const b=dt.querySelector('summary b'); if(b && openBoards.includes(b.textContent)) dt.open = true; });
  if(closedSkSecs.length) dash.querySelectorAll('details.sksec').forEach(dt=>{ if(closedSkSecs.includes(dt.dataset.sksec)) dt.open = false; });
  side.querySelectorAll('[data-roadmap]').forEach(el=>el.onclick=()=>{
    if(state.roadmapPop===el.dataset.roadmap)closeRoadmapPop();else openRoadmapPop(el.dataset.roadmap);
  });
  side.querySelectorAll('[data-undo]').forEach(el=>el.onclick=()=>setOverride(el.dataset.undo,false));
  const more=side.querySelector('[data-rm-more]');if(more)more.ontoggle=()=>{state.roadmapMore=more.open;};
  const completed=side.querySelector('[data-rm-completed]');if(completed)completed.ontoggle=()=>{state.roadmapCompleted=completed.open;};
  const popScroll=$('#roadmapPop').scrollTop;
  renderRoadmapPop();
  $('#roadmapPop').scrollTop=popScroll;
}

async function setStigmasMaxed(on){
  const s = state.data.snapshot;
  const y = window.scrollY;
  try{
    const d = await api('/api/stigmas-maxed', {method:'POST', headers:JSONH, body:JSON.stringify({region:s.region, serverId:s.serverId, name:s.name, allStigmasMaxed:on, goals:state.goals})});
    d.progress = state.data.progress; d.firstSync = state.data.firstSync;
    state.data = d; state.goals = d.goals || [];
    state.rot.data = null; state.rot.customLoadout = null; state.rot.macroLayout = null; state.sk.data = null;
    render(); window.scrollTo(0, y);
    if(state.tab==='skills') loadSkillCompare();
    toast(on ? 'All stigmas marked maxed (Lv. 20) — saved to this character.' : 'All Stigmas Maxed turned off — stigma levels are back to the reported values.');
  }catch(e){ toast(e.message, true); render(); }
}

async function setActiveSkill(cat, skill, on, reset){
  const s = state.data.snapshot;
  const y = window.scrollY;
  try{
    const d = await api('/api/active-skills', {method:'POST', headers:JSONH, body:JSON.stringify({region:s.region, serverId:s.serverId, name:s.name, category:cat, skill:skill, active:on, reset:!!reset, goals:state.goals})});
    d.progress = state.data.progress; d.firstSync = state.data.firstSync;
    state.data = d; state.goals = d.goals || [];
    state.rot.data = null; state.rot.customLoadout = null; state.rot.macroLayout = null; state.sk.data = null;
    render(); window.scrollTo(0, y);
    if(state.tab==='skills') loadSkillCompare();
  }catch(e){ toast(e.message, true); render(); }
}

async function loadLastCharacter(){
  try{
    const st = await api('/api/state');
    const k = st.lastCharacterKey;
    if(!k || !k.name || state.data) return;
    loading(true, 'Opening your last character…');
    try{
      const d = await api('/api/import-notmeter', {method:'POST', headers:JSONH, body:JSON.stringify({recompute:true,localOnly:true, region:k.region, serverId:k.serverId, name:k.name})});
      if(!state.data){
        state.data = d; state.goals = d.goals || [];
        state.current = {region:d.snapshot.region, serverId:d.snapshot.serverId, name:d.snapshot.name, characterId:d.snapshot.characterId};
        render(); loadProfiles();
      }
    }catch(e){ /* no saved snapshot; leave the welcome screen */ }
    loading(false);
  }catch(e){ /* ignore */ }
}

// ---------------------------------------------------------------------------
// In-app updates
// ---------------------------------------------------------------------------
function showUpdateBanner(u){
  const b = $('#updateBanner');
  b.style.display = 'flex';
  b.innerHTML = '<span>Update v'+esc(u.latestVersion)+' available</span><button type="button" id="btnApplyUpdate">Update &amp; Restart</button><button type="button" class="later" id="btnLaterUpdate">Later</button>';
  $('#btnLaterUpdate').onclick = ()=>{ b.style.display='none'; };
  $('#btnApplyUpdate').onclick = ()=>applyUpdate(u);
}

function setVerPill(v, channel){
  const pill = $('#verPill'); if(!pill || !v) return;
  const beta = channel === 'beta' || String(v).includes('beta');
  pill.innerHTML = 'v'+esc(v)+(beta?' <span class="betatag">BETA</span>':'');
}

async function checkUpdates(manual){
  try{
    const u = await api('/api/update-check');
    if(u.currentVersion) setVerPill(u.currentVersion, u.channel);
    if(u.updateAvailable){ showUpdateBanner(u); if(manual) toast('Update v'+u.latestVersion+' is available.'); }
    else if(manual && u.needsBetaToken){
      const tok = window.prompt('Enter a read-only GitHub token once to enable private beta updates');
      if(tok && tok.trim()){
        await api('/api/beta-token', {method:'POST', headers:JSONH, body:JSON.stringify({token: tok.trim()})});
        toast('Beta update token saved on this PC.');
        return checkUpdates(true);
      }
    }
    else if(manual) toast(u.offline ? (u.error || 'Could not check for updates right now (offline?).') : 'You are on the latest version (v'+u.currentVersion+').');
  }catch(e){ if(manual) toast('Could not check for updates right now.', true); }
}

async function applyUpdate(u){
  const btn = $('#btnApplyUpdate');
  if(btn){ btn.disabled = true; btn.textContent = 'Updating...'; }
  try{
    await api('/api/apply-update', {method:'POST', headers:JSONH, body:JSON.stringify({})});
  }catch(e){
    if(btn){ btn.disabled = false; btn.textContent = 'Update & Restart'; }
    toast(e.message, true); return;
  }
  const want = u.latestVersion;
  const started = Date.now();
  let sawDown = false;
  const poll = async ()=>{
    try{
      const r = await fetch('/api/health', {cache:'no-store'});
      const h = await r.json();
      if(h && h.ok && (h.version === want || (sawDown && h.version !== u.currentVersion))){
        location.reload(); return;
      }
    }catch(e){ sawDown = true; }
    if(Date.now()-started > 60000){ toast('The update was installed. Please reopen the app.', true); return; }
    setTimeout(poll, 500);
  };
  setTimeout(poll, 1200);
}

$('#btnCheckUpdate').onclick = ()=>checkUpdates(true);
fetch('/api/health').then(r=>r.json()).then(h=>{ if(h && h.version) setVerPill(h.version, h.channel); }).catch(()=>{});
checkUpdates(false);

loadProfiles();
wireNotMeter();
loadLastCharacter();


// ---------------------------------------------------------------------------
// NotMeter share code import (NMCHAR1. - NMCHAR5.)
// Layout: [0:4] uint32 LE uncompressed length, [4:16] first 12 bytes of SHA-256, [16:] Brotli stream.
// ---------------------------------------------------------------------------
function b64ToBytes(b64){
  b64 = b64.replace(/-/g,'+').replace(/_/g,'/').replace(/[^A-Za-z0-9+/=]/g,'');
  while(b64.length % 4) b64 += '=';
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for(let i=0;i<bin.length;i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function sha256Prefix(bytes){
  if(window.crypto && crypto.subtle){
    const h = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
    return h.slice(0,12);
  }
  return null;
}

async function decodeNotMeterCode(text){
  const s = String(text||'').replace(/\s+/g,'');
  const m = /^NMCHAR([1-5])\.(.+)$/i.exec(s);
  if(!m) throw new Error('This is not a NotMeter share code. It should start with NMCHAR1. to NMCHAR5.');
  let raw;
  try { raw = b64ToBytes(m[2]); } catch(e){ throw new Error('The share code is not valid Base64. Make sure you copied the whole code.'); }
  if(raw.length < 17) throw new Error('The share code is too short.');
  const dv = new DataView(raw.buffer, raw.byteOffset, raw.byteLength);
  const size = dv.getUint32(0, true);
  if(typeof window.BrotliDecompress !== 'function') throw new Error('The bundled Brotli decoder did not load.');
  let out;
  try { out = window.BrotliDecompress(raw.slice(16)); } catch(e){ throw new Error('Could not decompress the share code ('+(e && e.message || e)+').'); }
  out = out instanceof Uint8Array ? out : new Uint8Array(out);
  if(out.length !== size) throw new Error('Share code length check failed ('+out.length+' vs '+size+' bytes). The code looks incomplete.');
  const want = raw.slice(4,16);
  const got = await sha256Prefix(out);
  let hashOk = null;
  if(got){ hashOk = true; for(let i=0;i<12;i++) if(got[i]!==want[i]) hashOk = false; }
  if(hashOk === false) throw new Error('Share code checksum mismatch. The code looks incomplete or corrupted.');
  const json = JSON.parse(new TextDecoder('utf-8').decode(out));
  return { json, version: m[1], size, hashOk };
}

function openNmModal(){
  $('#nmModal').style.display = 'grid';
  $('#nmStatus').textContent = '';
  setTimeout(()=>$('#nmText').focus(), 50);
}
function closeNmModal(){ $('#nmModal').style.display = 'none'; }

async function importNotMeterText(text, fileName){
  const st = $('#nmStatus');
  text = String(text||'').trim();
  if(!text){ st.textContent = 'Paste a NotMeter share code or drop a decoded NotMeter JSON file first.'; return; }
  loading(true, 'Decoding NotMeter data\u2026');
  try{
    let data, info = '';
    if(/^NMCHAR/i.test(text.replace(/\s+/g,''))){
      const r = await decodeNotMeterCode(text);
      data = r.json;
      info = 'NMCHAR'+r.version+' decoded in the app window: '+fmt(r.size)+' bytes of JSON'+(r.hashOk===true?', SHA-256 check passed':(r.hashOk===null?', length check passed':''));
    } else if(text[0]==='{' ){
      data = JSON.parse(text);
      info = 'Decoded NotMeter JSON'+(fileName?' from '+fileName:'');
    } else {
      throw new Error('Paste a code starting with NMCHAR, or a decoded NotMeter JSON export.');
    }
    if(!data || !data.Profile) throw new Error('This JSON is not a NotMeter character export (no "Profile" section).');
    st.textContent = info + '. Importing\u2026';
    loading(true, 'Importing NotMeter character\u2026');
    const d = await api('/api/import-notmeter', {method:'POST', headers:JSONH, body:JSON.stringify({data, region:$('#region').value, goals: state.data ? state.goals : undefined})});
    state.data = d; state.goals = d.goals || [];
    state.current = {region:d.snapshot.region, serverId:d.snapshot.serverId, name:d.snapshot.name, characterId:d.snapshot.characterId};
    const nmCkey = [d.snapshot.region, d.snapshot.serverId, d.snapshot.name].join('|');
    state.rot.data = null; state.rot.customLoadout = null; state.rot.macroLayout = null; state.rot.rotationOrder = null; state.rot.skillOptions = null; state.rot.qbSig = null; state.rot.optResult = null;
    try{ localStorage.removeItem('aion2rot:'+nmCkey); }catch(e){}
    state.tab = 'gear';
    closeNmModal();
    $('#nmText').value = '';
    render(); loadProfiles();
    const im = d.import || {};
    toast('Imported '+d.snapshot.name+' from NotMeter: '+im.gearCount+' gear pieces, '+im.arcanaCount+' Arcana, '+im.boardCount+' Daevanion boards.'+(im.keptOverrides?' Kept '+im.keptOverrides+' manual checkmark(s).':''));
  }catch(e){
    st.textContent = e.message;
    toast(e.message, true);
  }
  loading(false);
}

function wireNotMeter(){
  const btn = $('#btnNotMeter'); if(!btn) return;
  btn.onclick = openNmModal;
  $('#nmClose').onclick = closeNmModal;
  $('#nmModal').addEventListener('click', ev=>{ if(ev.target.id==='nmModal') closeNmModal(); });
  document.addEventListener('keydown', ev=>{ if(ev.key==='Escape') closeNmModal(); });
  $('#nmImport').onclick = ()=>importNotMeterText($('#nmText').value);
  const dz = $('#nmDrop');
  const readFile = f=>{
    if(!f) return;
    const fr = new FileReader();
    fr.onload = ()=>{ $('#nmText').value = String(fr.result||''); importNotMeterText(fr.result, f.name); };
    fr.readAsText(f);
  };
  ['dragenter','dragover'].forEach(ev=>dz.addEventListener(ev, e=>{ e.preventDefault(); dz.classList.add('over'); }));
  ['dragleave','drop'].forEach(ev=>dz.addEventListener(ev, e=>{ e.preventDefault(); dz.classList.remove('over'); }));
  dz.addEventListener('drop', e=>{
    const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if(f) readFile(f);
    else { const t = e.dataTransfer.getData('text'); if(t){ $('#nmText').value = t; } }
  });
  $('#nmFile').addEventListener('change', e=>readFile(e.target.files[0]));
  document.addEventListener('dragover', e=>{ if(e.dataTransfer && [...(e.dataTransfer.types||[])].includes('Files')) e.preventDefault(); });
  document.addEventListener('drop', e=>{
    const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if(!f) return;
    e.preventDefault();
    openNmModal(); readFile(f);
  });
}

function renderImportBanner(d){
  const im = d.import;
  if(!im) return '';
  const low = (im.soulRates||[]).filter(x=>x.soulRate < 80);
  const gaps = (im.daevanionGaps||[]).filter(x=>x.unopened>0);
  return '<div class="nmbanner"><div><b>Imported from NotMeter</b> <span class="muted">'+esc(im.decodedBy==='python'?'decoded by Python':(im.decodedBy==='json'?'decoded NotMeter JSON':'decoded in the app window'))
    + ' \u00b7 matched by '+esc(im.locatedBy||'')+(im.mergedWithPrevious?' \u00b7 merged with your saved profile':'')+(im.keptOverrides?' \u00b7 '+im.keptOverrides+' manual checkmark(s) kept':'')+'</span></div>'
    + (low.length ? '<div class="nmline">Low Soul Imprint: '+low.map(x=>'<span class="chip bad">'+esc(x.name)+(x.enchant?' +'+x.enchant:'')+' '+esc(x.soulRate)+'%</span>').join('')+'</div>' : '')
    + (gaps.length ? '<div class="nmline">Daevanion unopened nodes: '+gaps.map(x=>'<span class="chip">'+esc(x.name)+' '+x.open+'/'+x.total+' ('+x.unopened+' left'+(x.gapToTopAvg?', '+x.gapToTopAvg+' behind top avg':'')+')</span>').join('')+'</div>' : '')
    + '</div>';
}

// ---- compact sources + current vs optimal rolls ----
function srcHtml(d, c){
  const s = c.src;
  if(!s) return '<div class="src"><b>Where:</b> '+esc(c.where||'-')+'</div>';
  let h = '<div class="srcx"><div class="srchips">'+s.chips.map(x=>'<span class="srchip">'+esc(x)+'</span>').join('')+'</div>'
    + (s.step?'<div class="srstep">'+esc(s.step)+'</div>':'')+'</div>';
  const lad = ladderHtml(d, c);
  const det = (s.details||[]).filter(Boolean);
  if(lad || det.length){
    h += '<details class="more"><summary>'+(lad?'Crafting ladder & details':'Details')+'</summary>'+lad+det.map(x=>'<div class="det">'+esc(x)+'</div>').join('')+'</details>';
  }
  return h;
}
function rollsHtml(d, rc, compact){
  const gear = ((d.snapshot && d.snapshot.gear) || []).find(g=>g.slot===rc.slot);
  const sections = renderGearSections(gear, rc);
  if(!sections) return '';
  const inner = (rc && rc.critCapNote ? '<div class="skmeta" style="color:#f1d58a">ⓘ '+esc(rc.critCapNote)+'</div>' : '') + sections;
  if(compact){
    return '<details class="rolls compact"><summary class="rname">'+esc(rc.slotLabel||'')+' · '+esc(rc.item||'')+(rc.enchant?' +'+esc(rc.enchant):'')+'</summary><div class="rolls-body">'+inner+'</div></details>';
  }
  return '<div class="rolls rolls-body">'+inner+'</div>';
}
function cardRollsHtml(d, c){
  if(c.rolls) return rollsHtml(d, c.rolls, false);
  if(c.rollsList && c.rollsList.length){
    const open = c.rollsList.filter(r=>!r.done);
    const list = open.length ? open : c.rollsList;
    return '<div class="rollslist">'+list.map((r,i)=>{
      const h=rollsHtml(d,r,true);
      return i===0 ? h.replace('<details class="rolls compact">','<details class="rolls compact" open>') : h;
    }).join('')+'</div>';
  }
  if(['gear','enchant','exceed','soul'].includes(c.kind)){
    const slot = c.slot || String(c.id||'').split(':').slice(1).join(':');
    const rc = (d.rollCompare||{})[slot];
    const gear = ((d.snapshot && d.snapshot.gear)||[]).find(g=>g.slot===slot);
    if(rc) return rollsHtml(d,rc,false);
    if(gear && (gear.mainStats||[]).length) return rollsHtml(d,{slot:slot},false);
  }
  return '';
}


// ---------------------------------------------------------------------------
// Phase 2: Build Simulator tab (sim_engine.py + Progressive Background Jobs)
// ---------------------------------------------------------------------------
const SIM_ALL_KEYS = ['1','2','3','4','5','6','7','8','Q','E','RMB'];

function _simInitState(){
  const r = state.rot;
  if(!r.targetId) r.targetId = 'cradle_hard';
  if(!r.durationSec) r.durationSec = 120;
  if(r.useSpaceCcBreak === undefined) r.useSpaceCcBreak = true;
  if(!r.reactionMs) r.reactionMs = 250;
  if(!r.editTab) r.editTab = 'skills';
  if(!r.macroView) r.macroView = 'change';
  if(!r.selectedCompare) r.selectedCompare = [];
  return r;
}

async function ensureSimMeta(){
  const r = _simInitState();
  if(r.meta) return r.meta;
  try{
    r.meta = await api('/api/sim/meta');
  }catch(e){
    r.meta = { bosses: [], tunablesDoc: { tunables: {}, bossOverrides: {} }, gearStatCatalog: [] };
  }
  return r.meta;
}

function _simCancelPoll(kind){
  const r = _simInitState();
  if(kind === 'opt'){
    if(r._optTimer){ clearTimeout(r._optTimer); r._optTimer = null; }
  } else {
    if(r._simTimer){ clearTimeout(r._simTimer); r._simTimer = null; }
  }
}

async function loadRotationSim(opts){
  opts = opts || {};
  const d = state.data; if(!d) return;
  const r = _simInitState();
  const s = d.snapshot || {};
  const clsKey = (s.className || 'Templar').toLowerCase();
  const ckey = [s.region, s.serverId, s.name].join('|');

  if(r.charKey !== ckey){
    r.charKey = ckey;
    r.classKey = clsKey;
    r.customLoadout = null;
    r.macroLayout = null;
    r.skillOptions = null;
    r.gearSlots = null;
    r.optResult = null;
    r.compareResult = null;
    r.data = null;
  }
  if(opts.resetToProfile){
    r.customLoadout = null;
    r.macroLayout = null;
    r.skillOptions = null;
    r.gearSlots = null;
    r.optResult = null;
    r.compareResult = null;
  }

  r.loading = true;
  _simCancelPoll('sim');
  await ensureSimMeta();
  r.simStatus = 'running';
  r.simProgress = 5;
  r.simError = null;
  const pane = $('#rotPane');
  if(pane && state.tab === 'rotations'){
    const stEl = pane.querySelector('#simStatusPill');
    if(stEl){ stEl.className = 'sim-status'; stEl.textContent = 'Starting simulation…'; }
    else { pane.innerHTML = renderRotations(d); bindRotations(); }
  }

  const body = {
    region: s.region,
    serverId: s.serverId,
    name: s.name,
    classKey: clsKey,
    targetId: r.targetId,
    durationSec: r.durationSec,
    holdLmbRmb: r.holdLmbRmb !== false,
    macroDelayMs: r.macroDelayMs || 10,
    useSpaceCcBreak: r.useSpaceCcBreak !== false,
    reactionMs: r.reactionMs || 250,
    goals: state.goals,
  };
  if(r.customLoadout && !opts.resetToProfile) body.customLoadout = r.customLoadout;
  if(r.macroLayout && !opts.resetToProfile) body.macroLayout = r.macroLayout;
  if(r.skillOptions && !opts.resetToProfile) body.skillOptions = r.skillOptions;
  if(r.gearSlots && !opts.resetToProfile) body.gearSlots = r.gearSlots;

  try{
    const start = await api('/api/sim/start', {method:'POST', headers:JSONH, body:JSON.stringify(body)});
    r.jobId = start.jobId;
    _pollSimJob(start.jobId);
  }catch(e){
    r.loading = false;
    r.simStatus = 'error';
    r.simError = e.message;
    const pn = $('#rotPane');
    if(pn && state.tab === 'rotations'){ pn.innerHTML = renderRotations(state.data); bindRotations(); }
  }
}

async function _pollSimJob(jobId){
  const r = _simInitState();
  if(r.jobId !== jobId) return;
  try{
    const st = await api('/api/sim/status?jobId=' + encodeURIComponent(jobId));
    if(r.jobId !== jobId) return;
    r.simStatus = st.status;
    r.simProgress = st.progressPct || 0;
    r.simError = st.error || null;
    if(st.data){
      r.data = st.data;
      if(!r.customLoadout && st.data.customLoadout) r.customLoadout = JSON.parse(JSON.stringify(st.data.customLoadout));
      if(!r.macroLayout && st.data.customLayout) r.macroLayout = JSON.parse(JSON.stringify(st.data.customLayout));
      if(!r.skillOptions && st.data.customSpecs) r.skillOptions = JSON.parse(JSON.stringify(st.data.customSpecs));
      if(!r.gearSlots && st.data.customGearSlots) r.gearSlots = JSON.parse(JSON.stringify(st.data.customGearSlots));
    }
    if(st.status === 'done' || st.status === 'error' || st.status === 'cancelled'){
      r.loading = false;
      const pn = $('#rotPane');
      if(pn && state.tab === 'rotations'){ pn.innerHTML = renderRotations(state.data); bindRotations(); }
      return;
    }
    // Progressive render on preview & converged_sim without disrupting focused inputs
    if(st.data && (!document.activeElement || !document.activeElement.closest('#rotPane') || document.activeElement.tagName === 'BUTTON')){
      const pn = $('#rotPane');
      if(pn && state.tab === 'rotations'){ pn.innerHTML = renderRotations(state.data); bindRotations(); }
    } else {
      const stEl = $('#simStatusPill');
      if(stEl) stEl.textContent = st.status === 'preview' ? 'Preview (24 iters) · Converging…' : (st.status === 'converged_sim' ? 'Converged (160 iters) · Stat weights…' : 'Simulating…');
    }
    r._simTimer = setTimeout(()=>_pollSimJob(jobId), 140);
  }catch(e){
    r.loading = false;
    r.simStatus = 'error';
    r.simError = e.message;
  }
}

async function runSimOptimize(){
  const d = state.data; if(!d) return;
  const r = _simInitState();
  const s = d.snapshot || {};
  _simCancelPoll('opt');
  r.optRunning = true;
  r.optProgress = 5;
  const pn = $('#rotPane');
  if(pn){ pn.innerHTML = renderRotations(d); bindRotations(); }

  const body = {
    region: s.region, serverId: s.serverId, name: s.name,
    classKey: (s.className || 'Templar').toLowerCase(),
    targetId: r.targetId, durationSec: r.durationSec,
    holdLmbRmb: r.holdLmbRmb !== false, macroDelayMs: r.macroDelayMs || 10,
    useSpaceCcBreak: r.useSpaceCcBreak !== false, reactionMs: r.reactionMs || 250,
    goals: state.goals,
    customLoadout: r.customLoadout, macroLayout: r.macroLayout,
    skillOptions: r.skillOptions, gearSlots: r.gearSlots,
  };
  try{
    const start = await api('/api/sim/optimize', {method:'POST', headers:JSONH, body:JSON.stringify(body)});
    r.optJobId = start.jobId;
    _pollOptJob(start.jobId);
  }catch(e){
    r.optRunning = false;
    toast('Optimize error: ' + e.message, true);
    if(pn){ pn.innerHTML = renderRotations(state.data); bindRotations(); }
  }
}

async function _pollOptJob(jobId){
  const r = _simInitState();
  if(r.optJobId !== jobId) return;
  try{
    const st = await api('/api/sim/status?jobId=' + encodeURIComponent(jobId));
    if(r.optJobId !== jobId) return;
    r.optProgress = st.progressPct || 0;
    if(st.status === 'done'){
      r.optRunning = false;
      r.optResult = st.data;
      const pn = $('#rotPane');
      if(pn && state.tab === 'rotations'){ pn.innerHTML = renderRotations(state.data); bindRotations(); }
      toast('Optimal setup ready for ' + (st.data.targetName || 'target') + '.');
      return;
    }
    if(st.status === 'error' || st.status === 'cancelled'){
      r.optRunning = false;
      if(st.error) toast('Optimize failed: ' + st.error, true);
      const pn = $('#rotPane');
      if(pn && state.tab === 'rotations'){ pn.innerHTML = renderRotations(state.data); bindRotations(); }
      return;
    }
    const btn = $('#btnSimOpt');
    if(btn) btn.textContent = 'Optimizing ' + r.optProgress + '%…';
    r._optTimer = setTimeout(()=>_pollOptJob(jobId), 180);
  }catch(e){
    r.optRunning = false;
  }
}

function _estBadge(confidence, source){
  if(confidence === 'confirmed') return '<span class="est-badge ok" title="'+esc(source||'Confirmed')+'">confirmed</span>';
  if(confidence === 'unknown_tunable') return '<span class="est-badge unk" title="'+esc('Unconfirmed tunable estimate: '+(source||''))+'">estimate</span>';
  return '<span class="est-badge" title="'+esc('Community-tested estimate: '+(source||''))+'">estimate</span>';
}

function _simDeltaPill(pct, ci){
  const n = Number(pct || 0);
  const cls = n > 0.08 ? 'up' : (n < -0.08 ? 'dn' : 'flat');
  const sign = n > 0 ? '+' : '';
  const ciTxt = (ci && Number(ci) > 0.005) ? (' ±'+Number(ci).toFixed(2)+'%') : '';
  return '<span class="sim-delta '+cls+'">'+sign+n.toFixed(2)+'%'+ciTxt+' vs Current</span>';
}

function _simStatusHtml(r){
  if(r.simError) return '<span id="simStatusPill" class="sim-status err">Error: '+esc(r.simError)+'</span>';
  if(r.simStatus === 'done') return '<span id="simStatusPill" class="sim-status done">✓ Converged · 160 CRN iters</span>';
  if(r.simStatus === 'converged_sim') return '<span id="simStatusPill" class="sim-status">Converged (160 iters) · Stat weights… <button type="button" class="rpill" id="btnSimCancel" style="padding:0 6px;margin-left:4px">Cancel</button></span>';
  if(r.simStatus === 'preview') return '<span id="simStatusPill" class="sim-status">Preview (24 iters) · Converging… <button type="button" class="rpill" id="btnSimCancel" style="padding:0 6px;margin-left:4px">Cancel</button></span>';
  return '<span id="simStatusPill" class="sim-status">Simulating… <button type="button" class="rpill" id="btnSimCancel" style="padding:0 6px;margin-left:4px">Cancel</button></span>';
}

function renderSimQuickBar(res, r){
  const showCur = r.macroView === 'current';
  const lay = (showCur ? res.currentLayout : (r.macroLayout || res.customLayout)) || {keys:{}, macroOrder:[], spaceSkill:'Defiance'};
  const keysMap = lay.keys || {};
  const macroOrder = lay.macroOrder || [];
  const spaceSkill = lay.spaceSkill || res.spaceSkill || 'Defiance';
  const lmbBasic = res.lmbBasic || 'Basic Attack';
  const iconBySkill = {};
  (res.classSkills || []).forEach(sk=>{ iconBySkill[sk.name] = sk.icon || ''; });

  const renderChip = (sn, k, idx, locked)=>{
    const ic = iconBySkill[sn] ? '<img src="'+esc(iconBySkill[sn])+'" style="width:18px;height:18px;border-radius:3px" referrerpolicy="no-referrer">' : '';
    const moveBtns = (!showCur && !locked)
      ? '<span style="margin-left:auto;display:inline-flex;gap:2px">'
        + (idx > 0 ? '<button type="button" class="sim-spec-btn" data-kmove-up="'+esc(k)+'|'+idx+'" title="Higher priority">↑</button>' : '')
        + '<button type="button" class="sim-spec-btn" data-kmove-key="'+esc(k)+'|'+esc(sn)+'" title="Move to another key">⇄</button>'
        + '</span>'
      : '';
    return '<div class="mchip'+(macroOrder.includes(k)?' macrokey':'')+'">'+ic+'<span class="sknm">'+esc(sn)+'</span>'+moveBtns+'</div>';
  };

  let cols = '';
  // LMB fixed basic attack
  cols += '<div class="kcol lmb"><div class="kcol-hd"><span class="kbkey">LMB</span><span class="klock" title="Held basic attack weave">Auto</span></div>'
    + '<div class="kcol-stack"><div class="kslot locked">'+renderChip(lmbBasic, 'LMB', 0, true)+'</div></div></div>';

  // Keys 1-8, Q, E, RMB
  SIM_ALL_KEYS.forEach(k=>{
    const arr = (keysMap[k] || []).slice(0, 4);
    const isMacro = macroOrder.includes(k);
    const stepNo = isMacro ? (macroOrder.indexOf(k) + 1) : 0;
    const toggleBtn = !showCur
      ? '<button type="button" class="sim-spec-btn '+(isMacro?'on':'')+'" data-toggle-macro-key="'+esc(k)+'" title="Toggle key in held RMB macro">'+(isMacro ? ('M'+stepNo) : 'Man')+'</button>'
      : (isMacro ? '<span class="kstep">M'+stepNo+'</span>' : '<span class="kman">Man</span>');
    let slots = '';
    for(let i=0; i<4; i++){
      if(arr[i]) slots += '<div class="kslot"><span class="prio">'+(i+1)+'</span>'+renderChip(arr[i], k, i, false)+'</div>';
      else if(i === 0) slots += '<div class="kslot empty"><span class="prio">1</span><span class="muted" style="font-size:10px">empty</span></div>';
    }
    cols += '<div class="kcol '+(isMacro?'rmbmacro':'')+'"><div class="kcol-hd"><span class="kbkey">'+esc(k)+'</span>'+toggleBtn+'</div><div class="kcol-stack">'+slots+'</div></div>';
  });

  // Fixed SPACE CC-Break column
  cols += '<div class="kcol sim-space-col"><div class="kcol-hd"><span class="kbkey">SPACE</span><span class="kstep" style="color:#7ee6ac;border-color:#2d9d63">CC-Break</span></div>'
    + '<div class="kcol-stack"><div class="kslot locked">'+renderChip(spaceSkill, 'SPACE', 0, true)+'</div>'
    + '<div style="font-size:10px;color:var(--dim);padding:2px 4px">Reactive only · Never in macro</div></div></div>';

  const seqHtml = macroOrder.length
    ? macroOrder.map((k, i)=>'<span class="seqchip"><b>'+(i+1)+'</b><span class="kbkey">'+esc(k)+'</span>'
        + (!showCur && i > 0 ? '<button type="button" class="sim-spec-btn" data-seq-left="'+i+'" title="Move earlier">←</button>' : '')
        + (!showCur && i < macroOrder.length - 1 ? '<button type="button" class="sim-spec-btn" data-seq-right="'+i+'" title="Move later">→</button>' : '')
        + '</span>').join('<span class="muted">→</span>')
    : '<span class="muted">No keys in held RMB macro</span>';

  return '<div class="sim-card">'
    + '<div class="sim-card-hd"><h3>QuickBar, 4-Deep Key Chains &amp; Held RMB Macro</h3>'
    + '<div class="sim-ctrl-group">'
    + '<button type="button" class="rpill '+(showCur?'on':'')+'" data-sim-view="current">Current</button>'
    + '<button type="button" class="rpill '+(!showCur?'on':'')+'" data-sim-view="change">Change (Editable)</button>'
    + '</div></div>'
    + '<div class="kgrid" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(125px,1fr));gap:6px">'+cols+'</div>'
    + '<div class="macroseq"><div style="font-size:11px;color:var(--dim);margin-bottom:5px">Held RMB Macro Sequence (click M/Man on any key above to toggle)</div><div class="seqrow">'+seqHtml+'</div></div>'
    + '</div>';
}

function renderSimHotSwap(res, r){
  const tab = r.editTab || 'skills';
  const subBar = '<div class="sim-subtabs">'
    + '<button type="button" class="rpill '+(tab==='skills'?'on':'')+'" data-sim-etab="skills">Skills, Stigmas &amp; Specs</button>'
    + '<button type="button" class="rpill '+(tab==='gear'?'on':'')+'" data-sim-etab="gear">Gear Stat Lines (Per-Slot)</button>'
    + '<button type="button" class="rpill '+(tab==='scenarios'?'on':'')+'" data-sim-etab="scenarios">Saved Scenarios ('+((res.scenarios||[]).length)+')</button>'
    + '</div>';

  let body = '';
  if(tab === 'skills'){
    const skills = res.classSkills || [];
    const customLo = r.customLoadout || res.customLoadout || {Active:{}, Dp:{}};
    const customSp = r.skillOptions || res.customSpecs || {};
    body = '<div class="sim-sk-grid">' + skills.map(sk=>{
      const cat = sk.category;
      const eq = customLo[cat] && (sk.name in customLo[cat]);
      const lv = eq ? customLo[cat][sk.name] : (sk.level || 10);
      const picks = customSp[sk.name] || [];
      let lvOpts = '';
      for(let l=1; l<=20; l++) lvOpts += '<option value="'+l+'"'+(Number(lv)===l?' selected':'')+'>Lv.'+l+'</option>';
      const specBtns = (sk.specialties || []).map(sp=>{
        const on = picks.includes(sp.index);
        const locked = Number(lv) < Number(sp.level || 1);
        return '<button type="button" class="sim-spec-btn '+(on?'on':'')+'" data-sim-spec="'+esc(sk.name)+'|'+sp.index+'" '+(locked||!eq?'disabled':'')+' title="'+esc(cleanSkillDesc(sp.desc))+'">#'+sp.index+'</button>';
      }).join('');
      return '<div class="sim-sk-edit">'
        + '<div style="display:flex;align-items:center;justify-content:space-between;gap:6px">'
        + '<label style="display:flex;align-items:center;gap:6px;cursor:pointer;font-size:12px;font-weight:600">'
        + '<input type="checkbox" class="sim-sk-eq" data-sk-cat="'+esc(cat)+'" data-sk-name="'+esc(sk.name)+'" '+(eq?'checked':'')+'>'
        + (sk.icon?'<img src="'+esc(sk.icon)+'" style="width:18px;height:18px;border-radius:3px" referrerpolicy="no-referrer">':'')
        + '<span>'+esc(sk.name)+'</span></label>'
        + '<div style="display:flex;align-items:center;gap:5px">'
        + '<span class="muted" style="font-size:10px">'+(cat==='Dp'?'Stigma':esc(sk.role))+'</span>'
        + '<select class="sim-sel sim-sk-lv" data-sk-cat="'+esc(cat)+'" data-sk-name="'+esc(sk.name)+'" style="padding:2px 5px;font-size:11px">'+lvOpts+'</select>'
        + '</div></div>'
        + (specBtns ? '<div class="sim-spec-pills"><span class="muted" style="font-size:10px;margin-right:2px">Specs:</span>'+specBtns+'</div>' : '')
        + '</div>';
    }).join('') + '</div>';
  } else if(tab === 'gear'){
    const slots = r.gearSlots || res.customGearSlots || [];
    const catalog = (r.meta && r.meta.gearStatCatalog) || [];
    const deltas = res.gearDeltas || {};
    const deltaKeys = Object.keys(deltas);
    const deltaBar = deltaKeys.length
      ? '<div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px;font-size:11.5px;align-items:center"><span class="muted">Active Gear Changes:</span>'
        + deltaKeys.map(k=>{
          const meta = catalog.find(x=>x.key===k) || {label:k, unit:''};
          const v = deltas[k];
          return '<span class="sim-delta '+(v>0?'up':'dn')+'">'+esc(meta.label)+' '+(v>0?'+':'')+v+esc(meta.unit)+'</span>';
        }).join('')
        + '<button type="button" class="rpill" id="btnResetGear" style="margin-left:auto">Reset Gear</button></div>'
      : '<div style="font-size:11.5px;color:var(--dim);margin-bottom:8px">Edit any slot’s stat lines below to hot-swap gear rolls or manastones and see the live DPS &amp; EHP impact.</div>';

    body = deltaBar + '<div class="sim-gear-grid">' + slots.map((sl, si)=>{
      const linesHtml = (sl.lines || []).map((ln, li)=>{
        const opts = catalog.map(c=>'<option value="'+esc(c.key)+'"'+(c.key===ln.key?' selected':'')+'>'+esc(c.label)+(c.unit?' ('+c.unit+')':'')+'</option>').join('');
        return '<div class="sim-slot-line">'
          + '<select class="sim-sel sim-gline-key" data-si="'+si+'" data-li="'+li+'">'+opts+'</select>'
          + '<input type="number" step="0.5" class="sim-inp sim-gline-val" data-si="'+si+'" data-li="'+li+'" value="'+esc(ln.value)+'">'
          + '<button type="button" class="sim-spec-btn" data-gline-del="'+si+'|'+li+'" title="Remove line">✕</button>'
          + '</div>';
      }).join('');
      return '<div class="sim-slot-box">'
        + '<div class="sim-slot-hd"><b>'+esc(sl.slotLabel)+'</b><span class="muted" style="font-size:10.5px;max-width:160px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">'+esc(sl.itemName||'')+'</span>'
        + '<button type="button" class="sim-spec-btn" data-gline-add="'+si+'">+ Line</button></div>'
        + (linesHtml || '<div class="muted" style="font-size:10.5px">No offensive/defensive stat lines</div>')
        + '</div>';
    }).join('') + '</div>';
  } else {
    const scs = res.scenarios || [];
    const sel = r.selectedCompare || [];
    body = '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:8px">'
      + '<input type="text" id="simScName" class="sim-inp" placeholder="Scenario name (e.g. Double+Back, Craft Weapon)" style="min-width:240px">'
      + '<button type="button" class="rpill on" id="btnSaveScenario">Save Current Change</button>'
      + (scs.length ? '<button type="button" class="rpill" id="btnCompareScenarios">Compare Checked ('+sel.length+')</button>' : '')
      + '</div>';
    if(!scs.length){
      body += '<div class="muted" style="font-size:12px">No saved scenarios yet. Tweak skills, specs, chains, or gear stat lines and save named scenarios to compare them side by side.</div>';
    } else {
      body += '<div style="display:flex;flex-direction:column;gap:5px">' + scs.map(sc=>{
        const chk = sel.includes(sc.name);
        return '<div class="sim-cal-row">'
          + '<label style="display:flex;align-items:center;gap:7px;cursor:pointer"><input type="checkbox" class="sim-sc-chk" data-sc-name="'+esc(sc.name)+'" '+(chk?'checked':'')+'><b>'+esc(sc.name)+'</b><span class="muted">('+esc(sc.targetId)+' · '+esc(sc.durationSec)+'s)</span></label>'
          + '<div style="display:flex;gap:5px">'
          + '<button type="button" class="sim-spec-btn" data-sc-load="'+esc(sc.name)+'">Load</button>'
          + '<button type="button" class="sim-spec-btn" data-sc-del="'+esc(sc.name)+'">Delete</button>'
          + '</div></div>';
      }).join('') + '</div>';
    }
    if(r.compareResult && r.compareResult.rows){
      body += '<table class="sim-cmp-table"><thead><tr><th>Scenario ('+esc(r.compareResult.targetName)+')</th><th>DPS (±95% CI)</th><th>Delta vs Current</th><th>EHP</th><th>Crit / Double / Multi</th><th>Space Saved</th></tr></thead><tbody>'
        + r.compareResult.rows.map(row=>'<tr>'
          + '<td><b>'+esc(row.name)+'</b></td>'
          + '<td>'+fmt(Math.round(row.dpsMean))+' <span class="muted">±'+Number(row.dpsCi95Pct).toFixed(2)+'%</span></td>'
          + '<td>'+(row.isBaseline ? '<span class="muted">Baseline</span>' : _simDeltaPill(row.deltaPct, row.deltaPctCi95))+'</td>'
          + '<td>'+fmt(Math.round(row.ehp))+'</td>'
          + '<td>'+row.critPct+'% / '+row.doublePct+'% / '+row.multiHitPct+'%</td>'
          + '<td>'+row.spaceSavedSec+'s</td>'
          + '</tr>').join('')
        + '</tbody></table>';
    }
  }

  return '<div class="sim-card"><div class="sim-card-hd"><h3>Hot-Swap Build &amp; Scenario Comparison</h3></div>' + subBar + body + '</div>';
}

function renderSimCalibration(res, r){
  const tdoc = (r.meta && r.meta.tunablesDoc) || {tunables:{}, bossOverrides:{}};
  const tunables = tdoc.tunables || {};
  const tKeys = Object.keys(tunables);
  const ovCount = tKeys.filter(k=>tunables[k].overridden).length;
  const curTarget = res.target || {};
  const stg = curTarget.stagger || {};
  const cc0 = (curTarget.playerCcMechanics && curTarget.playerCcMechanics[0]) || null;

  const rowsHtml = tKeys.map(k=>{
    const t = tunables[k];
    const isBool = t.unit === 'bool';
    const inp = isBool
      ? '<input type="checkbox" class="sim-tun-inp" data-tun-key="'+esc(k)+'" '+(t.value?'checked':'')+'>'
      : '<input type="number" class="sim-inp sim-tun-inp" data-tun-key="'+esc(k)+'" value="'+esc(t.value)+'" step="'+esc(t.step||0.01)+'" min="'+esc(t.min??0)+'" max="'+esc(t.max??9999)+'" style="width:76px;text-align:right">';
    return '<div class="sim-cal-row '+(t.overridden?'ov':'')+'" title="'+esc(t.source||'')+'">'
      + '<div style="display:flex;flex-direction:column;gap:2px;min-width:0">'
      + '<div><b>'+esc(t.label||k)+'</b> '+_estBadge(t.confidence, t.source)+'</div>'
      + '<div class="muted" style="font-size:10px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:300px">'+esc(t.source||'')+'</div>'
      + '</div>'
      + '<div style="display:flex;align-items:center;gap:5px;flex:none">'+inp
      + (t.unit && t.unit!=='bool' ? '<span class="muted" style="font-size:10.5px;min-width:22px">'+esc(t.unit)+'</span>' : '')
      + (t.overridden ? '<button type="button" class="sim-spec-btn" data-tun-reset="'+esc(k)+'" title="Reset to default ('+esc(t.default)+')">↺</button>' : '')
      + '</div></div>';
  }).join('');

  const bossCalHtml = '<div style="margin-top:10px;padding-top:10px;border-top:1px solid var(--line)">'
    + '<div style="font-size:12px;font-weight:600;margin-bottom:6px">Selected Target Stagger &amp; Player-CC Cadence ('+esc(curTarget.name||'')+') '+_estBadge('unknown_tunable', 'Boss stagger gauge and player-CC intervals are editable estimates stored in data/tunables.json')+'</div>'
    + '<div class="sim-ctrl-group" style="font-size:11.5px">'
    + '<label class="sim-lbl">Stagger Gauge <input type="number" id="calBossGauge" class="sim-inp" style="width:72px" value="'+esc(stg.gaugeHp||0)+'"></label>'
    + '<label class="sim-lbl">Exhaust (s) <input type="number" id="calBossExh" class="sim-inp" style="width:60px" value="'+esc(stg.exhaustDurationSec||0)+'"></label>'
    + '<label class="sim-lbl">Stagger CD (s) <input type="number" id="calBossScd" class="sim-inp" style="width:60px" value="'+esc(stg.cooldownSec||0)+'"></label>'
    + (cc0 ? '<label class="sim-lbl">CC Interval (s) <input type="number" id="calBossCcInt" class="sim-inp" style="width:60px" value="'+esc(cc0.intervalSec||25)+'"></label>'
           + '<label class="sim-lbl">CC Dur (s) <input type="number" step="0.5" id="calBossCcDur" class="sim-inp" style="width:58px" value="'+esc(cc0.durationSec||2.5)+'"></label>' : '')
    + '<button type="button" class="rpill" id="btnSaveBossCal">Apply Boss Calibration</button>'
    + '</div></div>';

  const calOut = r.calLogResult;
  const calResHtml = calOut ? (
    '<div style="margin-top:8px;padding:8px 10px;background:#0a101c;border:1px solid #24385c;border-radius:7px;font-size:11.5px;display:flex;flex-direction:column;gap:5px">'
    + '<div>Parsed <b>'+calOut.parsedEvents+'</b> combat log events.</div>'
    + '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px">'
    + '<span><b>Multi-Hit Ratio:</b> '+(calOut.multiHit.suggested!=null ? ('Suggested <b>'+calOut.multiHit.suggested+'</b> ('+calOut.multiHit.samples+' samples)') : esc(calOut.multiHit.note))+'</span>'
    + (calOut.multiHit.suggested!=null ? '<button type="button" class="rpill on" data-apply-cal="multi_hit_extra_ratio|'+calOut.multiHit.suggested+'">Apply '+calOut.multiHit.suggested+'</button>' : '')
    + '</div>'
    + '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px">'
    + '<span><b>DoT Tick Interval:</b> '+(calOut.dotTick.suggested!=null ? ('Suggested <b>'+calOut.dotTick.suggested+'s</b> ('+calOut.dotTick.samples+' samples)') : esc(calOut.dotTick.note))+'</span>'
    + (calOut.dotTick.suggested!=null ? '<button type="button" class="rpill on" data-apply-cal="dot_tick_interval_sec|'+calOut.dotTick.suggested+'">Apply '+calOut.dotTick.suggested+'s</button>' : '')
    + '</div></div>'
  ) : '';

  const logHelperHtml = '<div style="margin-top:10px;padding-top:10px;border-top:1px solid var(--line)">'
    + '<div style="font-size:12px;font-weight:600;margin-bottom:4px">Calibrate from NotMeter Combat Log</div>'
    + '<div class="muted" style="font-size:11px;margin-bottom:6px">Paste NotMeter combat log lines (JSON, CSV, or text with timestamp, skill, damage, and <code>multi</code>/<code>dot</code> tags) to measure your real Multi-Hit ratio and DoT tick cadence.</div>'
    + '<textarea id="calLogText" class="sim-inp" rows="3" style="width:100%;font-family:monospace;font-size:11px" placeholder="1.0, Judgement, 5000&#10;1.0, Judgement, 490, multi&#10;1.0, Bleed, 420, dot&#10;3.0, Bleed, 420, dot"></textarea>'
    + '<div style="display:flex;gap:8px;align-items:center;margin-top:6px">'
    + '<button type="button" class="rpill on" id="btnAnalyzeCalLog">Analyze Log</button>'
    + '<label class="rpill" style="cursor:pointer">Load Log File<input type="file" id="calLogFile" accept=".txt,.csv,.json,.log" style="display:none"></label>'
    + '</div>' + calResHtml + '</div>';

  return '<details class="sim-cal-details" '+(r.calOpen?'open':'')+' id="simCalDetails">'
    + '<summary><span>Advanced Calibration &amp; Unconfirmed Tunables'+(ovCount?' <span class="est-badge">'+ovCount+' custom</span>':'')+'</span>'
    + '<span class="muted" style="font-size:11px">Version '+esc(tdoc.version||'1.5.0')+' · Saved in profiles/</span></summary>'
    + '<div style="display:flex;justify-content:space-between;align-items:center;margin-top:8px;font-size:11.5px">'
    + '<span class="muted">Adjust any estimate below for an instant re-sim. Overrides persist across app updates.</span>'
    + '<button type="button" class="rpill" id="btnResetAllTunables">Reset All to Defaults</button>'
    + '</div>'
    + '<div class="sim-cal-grid">'+rowsHtml+'</div>'
    + bossCalHtml + logHelperHtml + '</details>';
}

function renderRotations(d){
  const r = _simInitState();
  const res = r.data;
  const bosses = (r.meta && r.meta.bosses) || [];

  // Target selector grouped by category
  const cats = [['dummy','Training Dummy'],['boss','Endgame Bosses'],['trash','Trash / AoE'],['pvp','PvP']];
  let targetOpts = '';
  cats.forEach(([cid, clabel])=>{
    const items = bosses.filter(b=>b.category===cid);
    if(!items.length) return;
    targetOpts += '<optgroup label="'+esc(clabel)+'">'
      + items.map(b=>'<option value="'+esc(b.id)+'"'+(b.id===r.targetId?' selected':'')+'>'+esc(b.name)+' (Lv.'+b.level+')</option>').join('')
      + '</optgroup>';
  });

  let html = '<div class="sim-wrap">';

  // 1. Scenario Control Bar
  html += '<div class="sim-bar">'
    + '<div class="sim-ctrl-group">'
    + '<label class="sim-lbl">Target <select id="simTargetSel" class="sim-sel">'+(targetOpts || '<option value="cradle_hard">Cradle of Nihility [Hard]</option>')+'</select></label>'
    + '<label class="sim-lbl">Length <select id="simDurSel" class="sim-sel">'
      + [30,60,120,180,300].map(v=>'<option value="'+v+'"'+(Number(r.durationSec)===v?' selected':'')+'>'+v+'s</option>').join('')
    + '</select></label>'
    + '<label class="sim-lbl"><input type="checkbox" id="simHoldWeave" '+(r.holdLmbRmb!==false?'checked':'')+'> Hold LMB+RMB</label>'
    + '<label class="sim-lbl">Delay <select id="simDelaySel" class="sim-sel">'
      + [10,25,50,75,100,150].map(v=>'<option value="'+v+'"'+(Number(r.macroDelayMs||10)===v?' selected':'')+'>'+v+'ms</option>').join('')
    + '</select></label>'
    + '<label class="sim-lbl"><input type="checkbox" id="simUseSpace" '+(r.useSpaceCcBreak!==false?'checked':'')+'> Space CC-Break</label>'
    + '<label class="sim-lbl" title="Human reaction time before pressing Space when CCd">React <input type="number" id="simReactMs" class="sim-inp" style="width:62px" min="50" max="1500" step="25" value="'+esc(r.reactionMs||250)+'">ms</label>'
    + '</div>'
    + '<div class="sim-ctrl-group">'
    + _simStatusHtml(r)
    + '<button type="button" class="rpill on" id="btnSimOpt" '+(r.optRunning?'disabled':'')+'>'+(r.optRunning?('Optimizing '+(r.optProgress||0)+'%…'):'Find Optimal Setup')+'</button>'
    + '<button type="button" class="rpill" id="btnSimReset">Reset to Current</button>'
    + '</div></div>';

  if(!res){
    html += '<div class="sim-card" style="padding:26px;text-align:center;color:var(--dim)">Running Season 2 Build Simulator for '+esc((d.snapshot&&d.snapshot.className)||'your class')+'…</div></div>';
    return html;
  }

  const chg = res.changeSim || {};
  const cur = res.currentSim || {};
  const cmp = res.comparison || {};
  const rates = chg.ratesMean || {};
  const ehp = chg.ehp || {};

  // Target info strip
  const t = res.target || {};
  html += '<div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:11.5px;color:var(--dim);padding:0 2px">'
    + '<span><b>'+esc(t.name)+'</b> (Lv.'+esc(t.level)+')</span>'
    + '<span class="ccbadge '+(t.ccImmune?'imm':'vul')+'">'+(t.ccImmune?'CC-Immune Boss (Exhaust Only)':'CC-Vulnerable')+'</span>'
    + '<span>Def '+fmt(t.defense)+' · Dmg Tol '+t.damageTolerancePct+'%</span>'
    + (t.stagger && t.stagger.enabled ? '<span>Stagger Breaks: <b>'+chg.staggerBreaksMean+'</b> '+_estBadge('unknown_tunable','Boss stagger gauge HP is an editable estimate')+'</span>' : '')
    + '</div>';

  // 2. Headline KPI Strip
  html += '<div class="sim-kpis">'
    + '<div class="sim-kpi"><div class="sim-kpi-hd"><span>Simulated DPS</span><span class="sim-ci">±'+Number(chg.dpsCi95Pct||0).toFixed(2)+'% (95% CI)</span></div>'
      + '<div class="sim-kpi-val">'+fmt(Math.round(chg.dpsMean||0))+'</div>'
      + '<div class="sim-kpi-sub">'+_simDeltaPill(cmp.dpsDeltaPct, cmp.dpsDeltaPctCi95)+'<span>15s Burst: <b>'+fmt(Math.round(chg.burst15sDpsMean||0))+'</b></span></div></div>'

    + '<div class="sim-kpi"><div class="sim-kpi-hd"><span>Tankiness / EHP</span><span>Mitigation '+ehp.mitigationPct+'%</span></div>'
      + '<div class="sim-kpi-val">'+fmt(Math.round(ehp.ehp||0))+'</div>'
      + '<div class="sim-kpi-sub">'+_simDeltaPill(cmp.ehpDeltaPct, 0)+'<span>Tol '+ehp.effectiveTolerancePct+'% · Sustain '+fmt(Math.round(ehp.sustainPerMin||0))+'/m</span></div></div>'

    + '<div class="sim-kpi"><div class="sim-kpi-hd"><span>Hit Rates</span><span>'+res.durationSec+'s Fight</span></div>'
      + '<div class="sim-kpi-val" style="font-size:15px;gap:10px">'
        + '<span>Crit <b>'+rates.critPct+'%</b></span>'
        + '<span>Double <b>'+rates.doublePct+'%</b></span>'
      + '</div>'
      + '<div class="sim-kpi-sub">'
        + '<span>Multi-Hit <b>'+rates.multiHitPct+'%</b> '+_estBadge('community_tested','Multi-Hit extra-hit ratio (~10%) is community-tested; calibrate in Advanced Calibration')+'</span>'
        + '<span>Parry <b>'+rates.parryPct+'%</b> '+_estBadge('unknown_tunable','Parry slope below boss Accuracy cap is an estimate')+'</span>'
      + '</div></div>'

    + '<div class="sim-kpi"><div class="sim-kpi-hd"><span>Spacebar CC-Break</span><span>Fixed SPACE</span></div>'
      + '<div class="sim-kpi-val" style="font-size:16px">'+(chg.spaceBreakUsesMean > 0.05 ? ('+'+Number(chg.spaceBreakDpsGainPctMean||0).toFixed(1)+'% DPS') : 'Ready')+'</div>'
      + '<div class="sim-kpi-sub"><span>'+esc(chg.spaceBreakSummary||'Ready')+'</span></div></div>'
    + '</div>';

  // Optional Optimizer Result Banner
  if(r.optResult){
    const o = r.optResult;
    html += '<div class="sim-opt-banner">'
      + '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">'
      + '<div><b>Engine-Optimized Setup ('+esc(o.targetName)+')</b> · Macro: <code>'+esc(o.macroSummary)+'</code> '
      + _simDeltaPill(o.dpsDeltaPct, o.dpsDeltaPctCi95) + ' ' + _simDeltaPill(o.ehpDeltaPct, 0).replace('vs Current','EHP') + '</div>'
      + '<div style="display:flex;gap:6px"><button type="button" class="rpill on" id="btnApplyOpt">Apply Optimal</button><button type="button" class="rpill" id="btnDismissOpt">Dismiss</button></div>'
      + '</div>'
      + ((o.specChanges && o.specChanges.length) ? '<div style="font-size:11.5px;color:#cfe7f5">Spec changes: '+o.specChanges.map(sc=>'<b>'+esc(sc.skill)+'</b> #'+sc.to.join(',#')).join(' · ')+'</div>' : '')
      + ((o.dataNotes && o.dataNotes.length) ? '<div style="font-size:11.5px;color:#f3d38a">⚠ Data-backed note: '+o.dataNotes.map(esc).join(' ')+'</div>' : '')
      + '</div>';
  }

  // 3. QuickBar + Key Chains + Macro
  html += renderSimQuickBar(res, r);

  // 4. Hot-Swap Build & Scenarios
  html += renderSimHotSwap(res, r);

  // 5. Deep Analytics Grid (Per-Skill Breakdown, Stat Weights, Buff Uptimes, Timeline)
  const skRows = (chg.skillBreakdown || []).slice(0, 14);
  const maxSkPct = Math.max(1, ...skRows.map(x=>x.dmgPct||0));
  const skCard = '<div class="sim-card"><div class="sim-card-hd"><h3>Per-Skill Damage Breakdown</h3><span class="muted" style="font-size:11px">DPS · Share · CPM</span></div>'
    + skRows.map(sk=>'<div class="sim-bar-row">'
      + '<div class="sim-sk-cell">'+(sk.icon?'<img src="'+esc(sk.icon)+'" referrerpolicy="no-referrer">':'')+'<span title="'+esc(sk.skill+' ('+sk.role+')')+'">'+esc(sk.skill)+'</span></div>'
      + '<div class="sim-bar-track"><div class="sim-bar-fill" style="width:'+Math.min(100, (sk.dmgPct/maxSkPct)*100).toFixed(1)+'%"></div></div>'
      + '<div style="text-align:right;font-weight:600">'+fmt(Math.round(sk.dps))+'</div>'
      + '<div style="text-align:right;color:var(--dim)">'+sk.dmgPct+'%</div>'
      + '</div>').join('') + '</div>';

  const swRows = res.statWeights || [];
  const maxSw = Math.max(0.05, ...swRows.map(x=>Math.abs(x.pctGain||0)));
  const swCard = '<div class="sim-card"><div class="sim-card-hd"><h3>Stat Weights (Marginal Real DPS)</h3><span class="muted" style="font-size:11px">Paired CRN</span></div>'
    + (swRows.length
      ? swRows.map(w=>'<div class="sim-bar-row">'
        + '<div class="sim-sk-cell"><span>'+esc(w.label)+' <small class="muted">'+esc(w.stepLabel)+'</small>'+(w.isEstimate?' '+_estBadge('community_tested','Depends on community-tested/estimated tunable'):'')+'</span></div>'
        + '<div class="sim-bar-track"><div class="sim-bar-fill gold" style="width:'+Math.min(100, Math.max(0, (w.pctGain/maxSw)*100)).toFixed(1)+'%"></div></div>'
        + '<div style="text-align:right;font-weight:600">'+(w.pctGain>=0?'+':'')+Number(w.pctGain).toFixed(2)+'%</div>'
        + '<div style="text-align:right;color:var(--dim)">+'+fmt(Math.round(w.dpsGain))+'</div>'
        + '</div>').join('')
      : '<div class="muted" style="font-size:12px;padding:12px 0">Computing paired CRN stat weights in background…</div>')
    + '</div>';

  const buffs = Object.entries(chg.perBuffUptimePct || {}).sort((a,b)=>b[1]-a[1]);
  const buffCard = '<div class="sim-card"><div class="sim-card-hd"><h3>Buff Uptimes</h3><span class="muted" style="font-size:11px">Exact merged intervals</span></div>'
    + (buffs.length
      ? buffs.map(([bn, pct])=>'<div class="sim-bar-row" style="grid-template-columns:1fr 2fr 56px">'
        + '<div class="sim-sk-cell"><span>'+esc(bn)+'</span></div>'
        + '<div class="sim-bar-track"><div class="sim-bar-fill green" style="width:'+Math.min(100, pct).toFixed(1)+'%"></div></div>'
        + '<div style="text-align:right;font-weight:600">'+Number(pct).toFixed(1)+'%</div>'
        + '</div>').join('')
      : '<div class="muted" style="font-size:12px;padding:10px 0">No tracked self-buffs active in this rotation.</div>')
    + '</div>';

  const tl = chg.timeline || [];
  const tlWin = Math.min(30, res.durationSec || 30);
  const tlPips = tl.filter(e=>e.t <= tlWin).map(e=>{
    const left = Math.min(98.5, (e.t / tlWin) * 100).toFixed(2);
    const cls = e.spaceBreak ? 'spacebar' : (e.source === 'manual' ? 'manual' : (e.source === 'lmb' ? 'lmb' : 'macro'));
    return '<div class="sim-tl-pip '+cls+'" style="left:'+left+'%" title="'+esc(e.t.toFixed(2)+'s · '+e.skill+' · '+fmt(Math.round(e.dmg))+' dmg ('+e.source+')')+'"></div>';
  }).join('');
  const tlCard = '<div class="sim-card"><div class="sim-card-hd"><h3>Combat Timeline (First '+tlWin+'s)</h3><span class="muted" style="font-size:11px">Cyan: Macro · Gold: Manual · Green: Space</span></div>'
    + '<div class="sim-tl-strip">'+tlPips+'</div>'
    + '<div class="sim-tl-list"><table><thead><tr><th>Time</th><th>Skill</th><th>Source</th><th style="text-align:right">Damage</th></tr></thead><tbody>'
    + tl.slice(0, 60).map(e=>'<tr><td>'+e.t.toFixed(2)+'s</td><td><b>'+esc(e.skill)+'</b>'+(e.stagger?' <span class="est-badge ok">Stagger</span>':'')+'</td><td class="muted">'+esc(e.source)+'</td><td style="text-align:right">'+fmt(Math.round(e.dmg))+'</td></tr>').join('')
    + '</tbody></table></div></div>';

  html += '<div class="sim-grid2">' + skCard + swCard + '</div>';
  html += '<div class="sim-grid2">' + buffCard + tlCard + '</div>';

  // 6. Advanced Calibration Panel (Collapsed by Default)
  html += renderSimCalibration(res, r);

  html += '</div>';
  return html;
}

function bindRotations(){
  const pane = $('#rotPane'); if(!pane) return;
  const r = _simInitState();
  const s = (state.data && state.data.snapshot) || {};

  const bindEl = (sel, ev, fn)=>{ const el = pane.querySelector(sel); if(el) el[ev] = fn; };
  bindEl('#simTargetSel', 'onchange', e=>{ r.targetId = e.target.value; r.optResult = null; loadRotationSim(); });
  bindEl('#simDurSel', 'onchange', e=>{ r.durationSec = Number(e.target.value); loadRotationSim(); });
  bindEl('#simHoldWeave', 'onchange', e=>{ r.holdLmbRmb = e.target.checked; loadRotationSim(); });
  bindEl('#simDelaySel', 'onchange', e=>{ r.macroDelayMs = Number(e.target.value); loadRotationSim(); });
  bindEl('#simUseSpace', 'onchange', e=>{ r.useSpaceCcBreak = e.target.checked; loadRotationSim(); });
  bindEl('#simReactMs', 'onchange', e=>{ r.reactionMs = Math.max(50, Math.min(1500, Number(e.target.value)||250)); loadRotationSim(); });
  bindEl('#btnSimOpt', 'onclick', ()=>runSimOptimize());
  bindEl('#btnSimReset', 'onclick', ()=>loadRotationSim({resetToProfile:true}));
  bindEl('#btnSimCancel', 'onclick', async ()=>{
    if(r.jobId) await api('/api/sim/cancel', {method:'POST', headers:JSONH, body:JSON.stringify({jobId:r.jobId})}).catch(()=>{});
    _simCancelPoll('sim'); r.loading = false; r.simStatus = 'cancelled';
    pane.innerHTML = renderRotations(state.data); bindRotations();
  });

  bindEl('#btnApplyOpt', 'onclick', ()=>{
    if(!r.optResult) return;
    r.macroLayout = JSON.parse(JSON.stringify(r.optResult.recommendedLayout));
    r.skillOptions = JSON.parse(JSON.stringify(r.optResult.recommendedSpecs));
    r.macroView = 'change';
    r.optResult = null;
    loadRotationSim();
  });
  bindEl('#btnDismissOpt', 'onclick', ()=>{ r.optResult = null; pane.innerHTML = renderRotations(state.data); bindRotations(); });

  pane.querySelectorAll('[data-sim-view]').forEach(el=>el.onclick = ()=>{
    r.macroView = el.dataset.simView; pane.innerHTML = renderRotations(state.data); bindRotations();
  });
  pane.querySelectorAll('[data-sim-etab]').forEach(el=>el.onclick = ()=>{
    r.editTab = el.dataset.simEtab; pane.innerHTML = renderRotations(state.data); bindRotations();
  });

  // QuickBar macro key toggles & chain moves
  pane.querySelectorAll('[data-toggle-macro-key]').forEach(el=>el.onclick = ()=>{
    const k = el.dataset.toggleMacroKey;
    if(!r.macroLayout) return;
    const mo = r.macroLayout.macroOrder || [];
    const idx = mo.indexOf(k);
    if(idx >= 0) mo.splice(idx, 1); else mo.push(k);
    r.macroLayout.macroOrder = mo;
    loadRotationSim();
  });
  pane.querySelectorAll('[data-seq-left]').forEach(el=>el.onclick = ()=>{
    const i = Number(el.dataset.seqLeft); const mo = r.macroLayout && r.macroLayout.macroOrder;
    if(mo && i > 0){ [mo[i-1], mo[i]] = [mo[i], mo[i-1]]; loadRotationSim(); }
  });
  pane.querySelectorAll('[data-seq-right]').forEach(el=>el.onclick = ()=>{
    const i = Number(el.dataset.seqRight); const mo = r.macroLayout && r.macroLayout.macroOrder;
    if(mo && i < mo.length - 1){ [mo[i+1], mo[i]] = [mo[i], mo[i+1]]; loadRotationSim(); }
  });
  pane.querySelectorAll('[data-kmove-up]').forEach(el=>el.onclick = ()=>{
    const [k, idxS] = el.dataset.kmoveUp.split('|'); const idx = Number(idxS);
    const arr = r.macroLayout && r.macroLayout.keys && r.macroLayout.keys[k];
    if(arr && idx > 0){ [arr[idx-1], arr[idx]] = [arr[idx], arr[idx-1]]; loadRotationSim(); }
  });
  pane.querySelectorAll('[data-kmove-key]').forEach(el=>el.onclick = ()=>{
    const [fromK, sn] = el.dataset.kmoveKey.split('|');
    const dest = window.prompt('Move "' + sn + '" to key (1-8, Q, E, RMB):', fromK);
    if(!dest) return;
    const tk = dest.trim().toUpperCase();
    if(!SIM_ALL_KEYS.includes(tk)){ toast('Invalid key. Choose 1-8, Q, E, or RMB.', true); return; }
    if(!r.macroLayout || !r.macroLayout.keys) return;
    r.macroLayout.keys[fromK] = (r.macroLayout.keys[fromK] || []).filter(x=>x!==sn);
    r.macroLayout.keys[tk] = (r.macroLayout.keys[tk] || []).filter(x=>x!==sn);
    if(r.macroLayout.keys[tk].length >= 4){ toast('Key ' + tk + ' already has 4 skills.', true); return; }
    r.macroLayout.keys[tk].push(sn);
    loadRotationSim();
  });

  // Skills & Specs hot-swap
  pane.querySelectorAll('.sim-sk-eq').forEach(el=>el.onchange = ()=>{
    const cat = el.dataset.skCat, nm = el.dataset.skName;
    if(!r.customLoadout) r.customLoadout = {Active:{}, Passive:{}, Dp:{}};
    if(!r.customLoadout[cat]) r.customLoadout[cat] = {};
    if(el.checked) r.customLoadout[cat][nm] = 15;
    else delete r.customLoadout[cat][nm];
    loadRotationSim();
  });
  pane.querySelectorAll('.sim-sk-lv').forEach(el=>el.onchange = ()=>{
    const cat = el.dataset.skCat, nm = el.dataset.skName;
    if(!r.customLoadout) r.customLoadout = {Active:{}, Passive:{}, Dp:{}};
    if(!r.customLoadout[cat]) r.customLoadout[cat] = {};
    r.customLoadout[cat][nm] = Number(el.value);
    loadRotationSim();
  });
  pane.querySelectorAll('[data-sim-spec]').forEach(el=>el.onclick = ()=>{
    const [nm, idxS] = el.dataset.simSpec.split('|'); const idx = Number(idxS);
    if(!r.skillOptions) r.skillOptions = {};
    const cur = (r.skillOptions[nm] || []).slice();
    const at = cur.indexOf(idx);
    if(at >= 0) cur.splice(at, 1);
    else { if(cur.length >= 3) cur.shift(); cur.push(idx); }
    r.skillOptions[nm] = cur.sort((a,b)=>a-b);
    loadRotationSim();
  });

  // Per-slot gear stat lines hot-swap
  pane.querySelectorAll('.sim-gline-key').forEach(el=>el.onchange = ()=>{
    const si = Number(el.dataset.si), li = Number(el.dataset.li);
    if(r.gearSlots && r.gearSlots[si] && r.gearSlots[si].lines[li]){
      r.gearSlots[si].lines[li].key = el.value;
      loadRotationSim();
    }
  });
  pane.querySelectorAll('.sim-gline-val').forEach(el=>el.onchange = ()=>{
    const si = Number(el.dataset.si), li = Number(el.dataset.li);
    if(r.gearSlots && r.gearSlots[si] && r.gearSlots[si].lines[li]){
      r.gearSlots[si].lines[li].value = Number(el.value) || 0;
      loadRotationSim();
    }
  });
  pane.querySelectorAll('[data-gline-del]').forEach(el=>el.onclick = ()=>{
    const [si, li] = el.dataset.glineDel.split('|').map(Number);
    if(r.gearSlots && r.gearSlots[si]){ r.gearSlots[si].lines.splice(li, 1); loadRotationSim(); }
  });
  pane.querySelectorAll('[data-gline-add]').forEach(el=>el.onclick = ()=>{
    const si = Number(el.dataset.glineAdd);
    if(r.gearSlots && r.gearSlots[si]){
      r.gearSlots[si].lines.push({key:'double_chance_pct', value:2.0});
      loadRotationSim();
    }
  });
  bindEl('#btnResetGear', 'onclick', ()=>{
    if(r.data && r.data.baseGearSlots){ r.gearSlots = JSON.parse(JSON.stringify(r.data.baseGearSlots)); loadRotationSim(); }
  });

  // Scenarios save / load / delete / compare
  bindEl('#btnSaveScenario', 'onclick', async ()=>{
    const nm = ($('#simScName') && $('#simScName').value || '').trim();
    if(!nm){ toast('Enter a scenario name first.', true); return; }
    try{
      const out = await api('/api/sim/scenarios', {method:'POST', headers:JSONH, body:JSON.stringify({
        region: s.region, serverId: s.serverId, name: s.name, action: 'save', scenarioName: nm,
        targetId: r.targetId, durationSec: r.durationSec, holdLmbRmb: r.holdLmbRmb,
        macroDelayMs: r.macroDelayMs, useSpaceCcBreak: r.useSpaceCcBreak, reactionMs: r.reactionMs,
        customLoadout: r.customLoadout, macroLayout: r.macroLayout, skillOptions: r.skillOptions, gearSlots: r.gearSlots,
      })});
      if(r.data) r.data.scenarios = out.scenarios;
      toast('Saved scenario "' + nm + '".');
      pane.innerHTML = renderRotations(state.data); bindRotations();
    }catch(e){ toast(e.message, true); }
  });
  pane.querySelectorAll('[data-sc-load]').forEach(el=>el.onclick = ()=>{
    const sc = (r.data && r.data.scenarios || []).find(x=>x.name===el.dataset.scLoad);
    if(!sc) return;
    r.targetId = sc.targetId || r.targetId;
    r.durationSec = sc.durationSec || r.durationSec;
    r.holdLmbRmb = sc.holdLmbRmb !== false;
    r.macroDelayMs = sc.macroDelayMs || 10;
    r.useSpaceCcBreak = sc.useSpaceCcBreak !== false;
    r.reactionMs = sc.reactionMs || 250;
    r.customLoadout = sc.customLoadout ? JSON.parse(JSON.stringify(sc.customLoadout)) : null;
    r.macroLayout = sc.macroLayout ? JSON.parse(JSON.stringify(sc.macroLayout)) : null;
    r.skillOptions = sc.skillOptions ? JSON.parse(JSON.stringify(sc.skillOptions)) : null;
    r.gearSlots = sc.gearSlots ? JSON.parse(JSON.stringify(sc.gearSlots)) : null;
    toast('Loaded scenario "' + sc.name + '".');
    loadRotationSim();
  });
  pane.querySelectorAll('[data-sc-del]').forEach(el=>el.onclick = async ()=>{
    try{
      const out = await api('/api/sim/scenarios', {method:'POST', headers:JSONH, body:JSON.stringify({
        region: s.region, serverId: s.serverId, name: s.name, action: 'delete', scenarioName: el.dataset.scDel
      })});
      if(r.data) r.data.scenarios = out.scenarios;
      r.selectedCompare = (r.selectedCompare || []).filter(n=>n!==el.dataset.scDel);
      pane.innerHTML = renderRotations(state.data); bindRotations();
    }catch(e){ toast(e.message, true); }
  });
  pane.querySelectorAll('.sim-sc-chk').forEach(el=>el.onchange = ()=>{
    const nm = el.dataset.scName;
    const cur = new Set(r.selectedCompare || []);
    if(el.checked) cur.add(nm); else cur.delete(nm);
    r.selectedCompare = [...cur].slice(0, 4);
    const btn = $('#btnCompareScenarios');
    if(btn) btn.textContent = 'Compare Checked (' + r.selectedCompare.length + ')';
  });
  bindEl('#btnCompareScenarios', 'onclick', async ()=>{
    if(!r.selectedCompare || !r.selectedCompare.length){ toast('Check 1–4 scenarios to compare.', true); return; }
    try{
      toast('Comparing scenarios with paired CRN…');
      const out = await api('/api/sim/scenarios', {method:'POST', headers:JSONH, body:JSON.stringify({
        region: s.region, serverId: s.serverId, name: s.name, classKey: (s.className||'Templar').toLowerCase(),
        action: 'compare', targetId: r.targetId, durationSec: r.durationSec, scenarioNames: r.selectedCompare,
      })});
      r.compareResult = out;
      pane.innerHTML = renderRotations(state.data); bindRotations();
    }catch(e){ toast(e.message, true); }
  });

  // Advanced Calibration panel bindings
  const calDet = $('#simCalDetails');
  if(calDet) calDet.ontoggle = ()=>{ r.calOpen = calDet.open; };
  pane.querySelectorAll('.sim-tun-inp').forEach(el=>el.onchange = async ()=>{
    const k = el.dataset.tunKey;
    const val = el.type === 'checkbox' ? el.checked : Number(el.value);
    try{
      const out = await api('/api/sim/tunables', {method:'POST', headers:JSONH, body:JSON.stringify({tunables:{[k]:val}})});
      if(r.meta) r.meta.tunablesDoc = out.tunablesDoc;
      loadRotationSim();
    }catch(e){ toast(e.message, true); }
  });
  pane.querySelectorAll('[data-tun-reset]').forEach(el=>el.onclick = async ()=>{
    const k = el.dataset.tunReset;
    try{
      const out = await api('/api/sim/tunables', {method:'POST', headers:JSONH, body:JSON.stringify({tunables:{[k]:null}})});
      if(r.meta) r.meta.tunablesDoc = out.tunablesDoc;
      loadRotationSim();
    }catch(e){ toast(e.message, true); }
  });
  bindEl('#btnResetAllTunables', 'onclick', async ()=>{
    try{
      const out = await api('/api/sim/tunables', {method:'POST', headers:JSONH, body:JSON.stringify({action:'reset'})});
      if(r.meta) r.meta.tunablesDoc = out.tunablesDoc;
      toast('Reset all tunables to defaults.');
      loadRotationSim();
    }catch(e){ toast(e.message, true); }
  });
  bindEl('#btnSaveBossCal', 'onclick', async ()=>{
    const bid = r.targetId;
    const gauge = Number($('#calBossGauge') && $('#calBossGauge').value || 0);
    const exh = Number($('#calBossExh') && $('#calBossExh').value || 0);
    const scd = Number($('#calBossScd') && $('#calBossScd').value || 0);
    const bov = { stagger: { enabled: gauge > 0, gaugeHp: gauge, exhaustDurationSec: exh, cooldownSec: scd } };
    const ccInt = $('#calBossCcInt'), ccDur = $('#calBossCcDur');
    if(ccInt && ccDur && r.data && r.data.target && r.data.target.playerCcMechanics && r.data.target.playerCcMechanics[0]){
      const c0 = Object.assign({}, r.data.target.playerCcMechanics[0], { intervalSec: Number(ccInt.value)||25, durationSec: Number(ccDur.value)||2.5 });
      bov.playerCcMechanics = [c0];
    }
    try{
      const out = await api('/api/sim/tunables', {method:'POST', headers:JSONH, body:JSON.stringify({bossOverrides:{[bid]:bov}})});
      if(r.meta) r.meta.tunablesDoc = out.tunablesDoc;
      toast('Saved boss calibration.');
      loadRotationSim();
    }catch(e){ toast(e.message, true); }
  });
  bindEl('#btnAnalyzeCalLog', 'onclick', async ()=>{
    const txt = ($('#calLogText') && $('#calLogText').value) || '';
    try{
      r.calLogResult = await api('/api/sim/calibrate-log', {method:'POST', headers:JSONH, body:JSON.stringify({text:txt})});
      r.calOpen = true;
      pane.innerHTML = renderRotations(state.data); bindRotations();
    }catch(e){ toast(e.message, true); }
  });
  const fileEl = $('#calLogFile');
  if(fileEl) fileEl.onchange = async ()=>{
    const f = fileEl.files && fileEl.files[0]; if(!f) return;
    const txt = await f.text();
    const ta = $('#calLogText'); if(ta) ta.value = txt.slice(0, 200000);
    const btn = $('#btnAnalyzeCalLog'); if(btn) btn.click();
  };
  pane.querySelectorAll('[data-apply-cal]').forEach(el=>el.onclick = async ()=>{
    const [k, vS] = el.dataset.applyCal.split('|');
    try{
      const out = await api('/api/sim/tunables', {method:'POST', headers:JSONH, body:JSON.stringify({tunables:{[k]:Number(vS)}})});
      if(r.meta) r.meta.tunablesDoc = out.tunablesDoc;
      toast('Applied calibrated ' + k + ' = ' + vS);
      loadRotationSim();
    }catch(e){ toast(e.message, true); }
  });
}

document.addEventListener('keydown', (e)=>{
  if(e.key==='Escape'){
    if(state.charMenuOpen){setCharacterMenu(false);$('#charSelect').focus();}
    else if(state.roadmapPop!=null)closeRoadmapPop(true);
    else setMobileRoadmap(false);
    return;
  }
  if(e.ctrlKey || e.metaKey || e.altKey) return;
  const el=document.activeElement;
  const tag=(el&&el.tagName||'').toLowerCase();
  if(tag==='input'||tag==='textarea'||tag==='select'||(el&&el.isContentEditable))return;
  if($('#nmModal')&&$('#nmModal').style.display!=='none')return;
  const idx=/^[1-5]$/.test(e.key)?Number(e.key):0;
  if(idx&&state.data){
    const tabIds=['gear','stats','skills','rotations','daev'];
    const target=tabIds[idx-1];
    const tab=[...document.querySelectorAll('.tab')].find(t=>t.dataset.tab===target);
    if(tab&&state.tab!==target)tab.click();
  }
});

function setMobileRoadmap(open){
  $('#roadmapSide').classList.toggle('mobile-open',!!open);
  $('#btnRoadmapToggle').setAttribute('aria-expanded',String(!!open));
}
$('#charSelect').onclick=()=>setCharacterMenu(!state.charMenuOpen);
$('#btnRoadmapToggle').onclick=()=>{
  closeRoadmapPop();
  setCharacterMenu(false);
  setMobileRoadmap(!$('#roadmapSide').classList.contains('mobile-open'));
};
document.addEventListener('click',e=>{
  const t=e.target;
  if(!(t instanceof Element)||!t.isConnected)return;
  if(state.charMenuOpen&&!t.closest('#charPicker'))setCharacterMenu(false);
  if(state.roadmapPop!=null&&!t.closest('#roadmapPop')&&!t.closest('[data-roadmap]'))closeRoadmapPop();
  if($('#roadmapSide').classList.contains('mobile-open')&&!t.closest('#roadmapSide')&&!t.closest('#roadmapPop')&&!t.closest('#btnRoadmapToggle'))setMobileRoadmap(false);
});
function syncTopHeight(){
  document.documentElement.style.setProperty('--top-height',Math.ceil(document.querySelector('header.top').getBoundingClientRect().height)+'px');
}
syncTopHeight();
if(window.ResizeObserver)new ResizeObserver(syncTopHeight).observe(document.querySelector('header.top'));
window.addEventListener('resize',syncTopHeight);
$('#charSelectLabel').innerHTML='<span class="char-select-text"><b>Choose a character</b><small>Saved characters on this PC</small></span>';
