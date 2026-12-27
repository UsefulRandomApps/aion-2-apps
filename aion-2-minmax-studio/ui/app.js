const $ = (s, r=document) => r.querySelector(s);
const state = { data:null, goals:[], tab:'roadmap', current:null, sk:{ data:null, loading:false, skillPath:null, ccImmune:true, charKey:null }, rot:{ classKey:null, fightProfile:'single_target', view:'custom', customLoadout:null, data:null, loading:false, holdLmbRmb:true, macroDelayMs:10, macroLayout:null, rotationOrder:null, qbSig:null, macroView:'custom', durationSec:null, skillOptions:null, specSkill:null, optResult:null, optRunning:false, charKey:null } };
const GOAL_DEFS = [
  {id:'dps', label:'Max DPS', ico:''},
  {id:'tank', label:'Tankiness / Survivability', ico:''},
  {id:'pve', label:'PvE Hard Mode', ico:''},
  {id:'pvp', label:'PvP', ico:''},
  {id:'dungeon', label:'Dungeon Gear Only (F2P)', ico:''},
];
const KIND = {gear:'Gear', enchant:'Enhancement', exceed:'Amplify', stones:'Manastones', theo:'Theostone', arcana:'Arcana', wings:'Wings', stigma:'Stigma', daevanion:'Daevanion', skill:'Skill', soul:'Soul Imprint'};
const REGION_NAME = {nae:'NA East', naw:'NA West', eu:'Europe', asia:'Asia', la:'Latin America'};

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

async function loadProfiles(){
  try{
    const d = await api('/api/profiles');
    const box = $('#profiles');
    if(!d.profiles.length){ box.innerHTML='<div class="empty">No saved characters yet.</div>'; return; }
    box.innerHTML = d.profiles.map(p=>'<div class="prof '+(state.current && state.current.name===p.name && String(state.current.serverId)===String(p.serverId) && state.current.region===p.region ? 'active':'')+'" data-region="'+esc(p.region)+'" data-server="'+esc(p.serverId)+'" data-name="'+esc(p.name)+'" data-cid="'+esc(p.characterId||'')+'">'
      + (p.profileImage?'<img src="'+esc(p.profileImage)+'" alt="" referrerpolicy="no-referrer">':'<div class="avatar-ph"></div>')
      + '<div><div class="n">'+esc(p.name)+'</div><div class="m">'+esc(p.className||'')+' \u00b7 '+esc(p.serverName||'')+' \u00b7 '+fmt(p.combatPower)+' CP</div></div>'
      + '<button class="x" title="Remove saved profile">\u2715</button></div>').join('');
    box.querySelectorAll('.prof').forEach(el=>{
      el.addEventListener('click', ev=>{
        if(ev.target.classList.contains('x')) return;
        analyze({region:el.dataset.region, serverId:el.dataset.server, name:el.dataset.name, characterId:el.dataset.cid});
      });
      el.querySelector('.x').addEventListener('click', async ev=>{
        ev.stopPropagation();
        if(!confirm('Remove saved profile for '+el.dataset.name+'? (Only the local history on this PC)')) return;
        await api('/api/profiles/delete', {method:'POST', headers:JSONH, body:JSON.stringify({region:el.dataset.region, serverId:el.dataset.server, name:el.dataset.name})});
        loadProfiles();
      });
    });
  }catch(e){ /* ignore */ }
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

function renderHero(d){
  const s = d.snapshot, p = d.progress;
  return '<div class="hero">'
    + (s.profileImage?'<img class="portrait" src="'+esc(s.profileImage)+'" alt="" referrerpolicy="no-referrer">':'<div class="portrait"></div>')
    + '<div><h2 class="cname">'+esc(s.name)+' <span class="cls">'+esc(s.className)+'</span></h2>'
    + '<div class="cmeta">Lv.<b>'+esc(s.level)+'</b> \u00b7 <b>'+esc(s.serverName)+'</b> ('+esc(REGION_NAME[s.region]||s.region)+') \u00b7 '+esc(s.raceName)+' '+(s.titleName?'\u00b7 <b>'+esc(s.titleName)+'</b>':'')+'</div>'
    + '<div class="chips"><span class="chip">Wings: '+esc(s.wing||'-')+'</span><span class="chip">Pet: '+esc(s.pet||'-')+(s.petLevel?' (Lv.'+esc(s.petLevel)+')':'')+'</span>'
    + '<span class="chip">Titles: '+esc(s.titles.owned)+'/'+esc(s.titles.total)+'</span>'+(d.benchmark ? '<span class="chip">Benchmark: Top '+esc(d.benchmark.sampleSize||'')+' '+esc(d.benchmark.className||'')+(d.benchmark.weaponType ? ' \u00b7 '+esc(d.benchmark.weaponType)+' + '+esc(d.benchmark.offhandType||'') : '')+'</span>' : '')+'<span class="chip">Snapshots saved: '+esc(d.snapshots)+'</span></div></div>'
    + '<div class="kpis">'
    + '<div class="kpi"><b>'+fmt(s.combatPower)+'</b><span>Combat Power</span>'+(p?'<small>'+delta(p.cpDelta)+' since last sync</small>':'')+'</div>'
    + '<div class="kpi"><b>'+fmt(s.itemLevel)+'</b><span>Item Level</span>'+(p?'<small>'+delta(p.ilvlDelta)+' since last sync</small>':'')+'</div>'
    + '<div class="kpi"><b>'+(d.peak.pct!=null?d.peak.pct+'%':'\u2014')+'</b><span>Of '+esc((d.benchmark&&d.benchmark.className)||'class')+' top median</span><small class="muted">'+(d.peak.gap?fmt(d.peak.gap)+' CP to go':'Peak reached')+'</small></div>'
    + '</div>'
    + '<div class="hero-actions"><span class="sync">Last live sync: '+esc(new Date(d.savedAt).toLocaleString())+' \u00b7 saved locally as '+esc(d.profileFile)+'</span>'
    + '<button class="btn cyan" id="btnRefresh">\u27f3 Refresh Live Data</button>'
    + '<button class="btn" id="btnExport">\u21e9 Export Shareable Guide</button></div></div>';
}

function renderGates(d){
  return '<div class="gates">'+d.gates.map(g=>'<div class="gate '+(g.reached?'done':'')+'">'
    + '<div class="gl"><b>'+esc(g.label)+' CP</b><span>'+(g.reached?'\u2713 Reached':fmt(g.remaining)+' to go')+'</span></div>'
    + '<div class="gd">'+esc(g.detail)+'</div>'
    + '<div class="bar"><i style="width:'+g.pct+'%"></i></div></div>').join('')+'</div>';
}

function renderProgress(d){
  if(d.firstSync || !d.progress){
    return '<div class="progress first"><h3>Baseline saved</h3><div class="muted">This is the first snapshot of '+esc(d.snapshot.name)+' on this PC. After you play, click <b>Refresh Live Data</b> to see Combat Power / Item Level gains, newly upgraded slots, and which roadmap upgrades you completed.</div></div>';
  }
  const p = d.progress;
  const changes = p.changes.map(c=>'<span>'+esc(c.text)+'</span>').join('');
  const newly = p.newlyCompleted.map(t=>'<span class="done">\u2713 '+esc(t)+'</span>').join('');
  return '<div class="progress"><h3>Progress since last sync</h3>'
    + '<div class="deltas"><div>Combat Power '+fmt(p.cpBefore)+' \u2192 '+fmt(p.cpAfter)+' '+delta(p.cpDelta)+'</div><div>Item Level '+fmt(p.ilvlBefore)+' \u2192 '+fmt(p.ilvlAfter)+' '+delta(p.ilvlDelta)+'</div><div class="muted">Previous sync: '+esc(new Date(p.previousAt).toLocaleString())+'</div></div>'
    + (p.unchanged && !newly ? '<div class="muted">No gear, skill, stigma or Daevanion changes detected since the previous sync.</div>' : '')
    + (changes?'<div class="plist">'+changes+'</div>':'')
    + (newly?'<div class="muted" style="margin-top:8px">Newly completed upgrades:</div><div class="plist">'+newly+'</div>':'')
    + '</div>';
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
  return '<div class="gtgt"><div class="gcols"><div><small>Current</small>'+esc(t.current)+'</div><div class="garrow">➜</div><div><small>'+(t.dungeonMode?'Optimal · dungeon gear':'Optimal')+'</small><b class="'+(t.met?'ok':'')+'">'+esc(t.target)+(t.targetLevel?' <span class="muted">(item level '+esc(t.targetLevel)+')</span>':'')+(t.met?' ✓':'')+'</b></div></div>'
    + '<div class="srchips">'+(t.chips||[]).map(x=>'<span class="srchip">'+esc(x)+'</span>').join('')+'</div></div>'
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

function renderCard(d, c){
  const top = c.rank<=3 ? ' top'+c.rank : '';
  const icon = c.icon ? '<img src="'+esc(c.icon)+'" alt="" referrerpolicy="no-referrer">' : '';
  return '<div class="card'+top+'" data-id="'+esc(c.id)+'">'
    + '<div class="rank">#'+c.rank+'</div>'
    + '<details class="cfold" open><summary class="hd" title="Click to collapse / expand">'+icon+'<div class="hdtxt"><h4 class="'+gradeCls(c.targetGrade)+'">'+esc(c.title)+'</h4>'
    + '<div class="tags"><span class="tag kind">'+esc(KIND[c.kind]||c.kind)+'</span><span class="tag">'+esc(c.slotLabel||'')+'</span>'
    + '<span class="tag '+(c.impactLabel||'').toLowerCase()+'">'+esc(c.impactLabel)+' impact'+(c.impactCp?' \u00b7 ~'+fmt(c.impactCp)+' CP of gap (est.)':'')+'</span></div></div><span class="chev" aria-hidden="true"></span></summary>'
    + '<div class="cbody">'
    + '<div class="cmp"><div class="c"><small>You have now</small>'+esc(c.current||'-')+'</div><div class="arrow">\u279c</div><div class="c"><small>Target</small>'+esc(c.target||'-')+'</div></div>'
    + (!c.rollsList && c.offList && c.offList.length ? '<div class="offlist">Off-goal stones: '+esc(c.offList.join(', '))+'</div>' : '')
    + (c.why?'<div class="why">'+esc(c.why)+'</div>':'')
    + (c.alternatives && c.alternatives.length ? '<div class="alts">Also used by top players: '+esc(c.alternatives.join(' \u00b7 '))+'</div>' : '')
    + cardRollsHtml(c)
    + srcHtml(d, c)
    + (c.note?'<div class="note">\u26a0 '+esc(c.note)+'</div>':'')
    + '<div class="cardfoot"><button class="chk" data-done="'+esc(c.id)+'" data-title="'+esc(c.title)+'"><span class="box"></span>'+(c.kind==='stigma'?'Already Maxed / Mark Completed':'Mark Completed')+'</button></div>'
    + '</div></details>' + f2pFootHtml(c) + '</div>';
}

function renderRoadmap(d){
  const rm = d.roadmap;
  let html = '';
  if(d.benchmarkNote) html += '<div class="note" style="margin-bottom:12px">'+esc(d.benchmarkNote)+'</div>';
  if(rm.length){
    const n = rm[0];
    const nchips = (n.src && n.src.chips) ? n.src.chips.slice(0,2) : (n.where ? [n.where.split(' (')[0]] : []);
    const nstep = (n.src && n.src.step) ? n.src.step : '';
    html += '<div class="next"><div class="rank">#1</div><div class="nbody"><div class="k">Pursue first</div><div class="t">'+esc(n.title)+'</div>'
      + '<div class="nchips"><span class="nchip">Now: '+esc(n.current||'-')+'</span><span class="nchip tgt">Target: '+esc(n.target||'-')+'</span>'
      + '<span class="nchip imp">'+esc(n.impactLabel||'')+' impact</span>'+nchips.map(x=>'<span class="srchip">'+esc(x)+'</span>').join('')+'</div>'
      + (nstep ? '<div class="s">'+esc(nstep)+'</div>' : '') + '</div></div>' + f2pFootHtml(n);
    html += '<div class="cards">' + rm.map(c=>renderCard(d,c)).join('') + '</div>';
  } else {
    html += '<div class="panel">All benchmark upgrades are complete or marked done.</div>';
  }
  if(d.manualDone && d.manualDone.length){
    html += '<div class="done-sec"><h3>Marked completed by you ('+d.manualDone.length+')</h3><div class="donegrid">' + d.manualDone.map(c=>'<div class="doneitem"><span class="tick">\u2713</span><div>'+esc(c.title||c.id)+'<span class="m">Manually marked'+(c.overrideAt?' \u00b7 '+esc(new Date(c.overrideAt).toLocaleString()):'')+'</span></div><button class="btn sm" data-undo="'+esc(c.id)+'">Undo</button></div>').join('') + '</div></div>';
  }
  html += '<p class="muted" style="font-size:12px;margin-top:18px">Impact estimates split the Combat Power gap to the benchmark median across your open upgrades by priority score \u2014 they are guidance, not exact in-game values. Benchmark: '+esc((d.benchmark&&d.benchmark.source)||'general rules')+'.</p>';
  return html;
}

function renderGear(d){
  return '<div class="gear">' + d.snapshot.gear.map(g=>'<div class="g r-'+esc(g.grade)+'">'
    + (g.icon?'<img src="'+esc(g.icon)+'" alt="" referrerpolicy="no-referrer">':'<div></div>')
    + '<div><div class="slot">'+esc(g.slotLabel)+'</div><div class="nm '+gradeCls(g.grade)+'">'+esc(g.name)+' '+(g.enchant?'+'+g.enchant:'')+(g.exceed?' <span class="muted">(Amp '+g.exceed+')</span>':'')+'</div>'
    + '<div class="sub">'+esc(g.grade||'')+(g.itemLevel?' \u00b7 item level '+g.itemLevel:'')+(g.maxEnchant?' \u00b7 max +'+g.maxEnchant:'')+(g.sources && g.sources.length?' \u00b7 '+esc(g.sources.join(', ')):'')+'</div>'

    + (g.arcanaSet ? '<div class="sub">Set: '+esc(g.arcanaSet)+'</div>' : '')
    + gearTargetHtml(d, g)
    + ((d.rollCompare||{})[g.slot] ? rollsHtml(d.rollCompare[g.slot], false) : '')
    + '</div></div>').join('') + '</div>';
}

function renderStats(d){
  const sp = d.statPriorities;
  const rows = d.snapshot.stats.map(s=>'<tr><td>'+esc(s.name)+'</td><td class="num">'+esc(s.value)+'</td><td class="muted">'+esc((s.effects||[]).join(' \u00b7 '))+'</td></tr>').join('');
  const grp = (k, label)=>'<div style="margin-bottom:10px"><div class="muted" style="font-size:12px;margin-bottom:4px">'+label+'</div><div class="prio">'+(sp[k]||[]).map((x,i)=>'<span data-n="'+(i+1)+'">'+esc(x)+'</span>').join('')+'</div></div>';
  return '<div class="grid2"><div class="panel"><h3>Stat priority for your goals</h3>'
      + grp('weapon','Weapon & off-hand manastones')+grp('armor','Armor manastones')+grp('accessory','Accessory soulstones')
      + '<div class="muted" style="font-size:12px;margin-bottom:4px">Theostones</div><div class="prio">'+(sp.theostones||[]).map((x,i)=>'<span data-n="'+(i+1)+'">'+esc(x.replace('Theostone: ',''))+'</span>').join('')+'</div>'
      + '<div style="margin-top:12px">'+(sp.focus||[]).map(f=>'<div class="muted">\u2022 '+esc(f)+'</div>').join('')+'</div></div>'
    + '<div class="panel"><h3>Character stats'+(d.snapshot.sheet?' (incl. NotMeter sheet, '+esc(d.snapshot.sheet.valueCount)+' values)':' (PlayNC)')+'</h3><table><tr><th>Stat</th><th class="num">Value</th><th>Effects</th></tr>'+rows+'</table></div></div>';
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
    const res = await api('/api/skill-compare', {method:'POST', headers:JSONH, body:JSON.stringify(body)});
    state.sk.data = res;
    state.sk.skillPath = res.skillPath;
    state.sk.ccImmune = !!res.ccImmune;
  }catch(e){
    toast(e.message, true);
  }
  state.sk.loading = false;
  if(state.tab==='skills') render();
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
    if(state.rot.macroLayout) body.macroLayout = state.rot.macroLayout;
    const res = await api('/api/skill-path', {method:'POST', headers:JSONH, body:JSON.stringify(body)});
    state.sk.data = res;
    state.sk.skillPath = res.skillPath;
  }catch(e){ toast(e.message, true); }
  state.sk.loading = false;
  render(); window.scrollTo(0, y);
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
    if(state.rot.macroLayout) body.macroLayout = state.rot.macroLayout;
    const res = await api('/api/skill-specialties', {method:'POST', headers:JSONH, body:JSON.stringify(body)});
    state.sk.data = res;
    state.rot.data = null;
    render(); window.scrollTo(0, y);
  }catch(e){ toast(e.message, true); }
}

function _skIcon(url, name){
  if(url) return '<img class="skico" src="'+esc(url)+'" alt="" referrerpolicy="no-referrer">';
  const ini = String(name||'?').split(/\s+/).map(w=>w[0]||'').join('').slice(0,2).toUpperCase();
  return '<span class="skico-ph">'+esc(ini)+'</span>';
}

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
  const sumHtml = sum
    ? '<div class="sksum">'
      + '<span class="skpill '+(sum.dpsDeltaPct>0.05?'sk-up':(sum.dpsDeltaPct<-0.05?'sk-dn':''))+'">DPS '+(sum.dpsDeltaPct>0?'+':'')+Number(sum.dpsDeltaPct||0).toFixed(1)+'%</span>'
      + '<span class="skpill '+(sum.tankDeltaPct>0.05?'sk-up':(sum.tankDeltaPct<-0.05?'sk-dn':''))+'">Tankiness '+(sum.tankDeltaPct>0?'+':'')+Number(sum.tankDeltaPct||0).toFixed(1)+'%</span>'
      + '<span class="skpill">'+sum.upgradesCount+' level'+(sum.upgradesCount===1?'':'s')+(sum.specSwapsCount?' · '+sum.specSwapsCount+' spec'+(sum.specSwapsCount===1?'':'s'):'')+'</span>'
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
    return ctrlBar + '<div class="skempty">Modeling skill levels &amp; specializations with your gear and rotation…</div>';
  }

  // "Upgrade These First" priority banner
  const uf = cmp.upgradeFirst || [];
  let firstHtml = '';
  if(uf.length){
    firstHtml = '<div class="skfirst"><div class="skfirst-hd"><span>Upgrade These First</span><small title="'+esc(cmp.rankingNote||'')+'">Priority by gain / level ⓘ</small></div><div class="skfirst-list">'
      + uf.map((u, idx)=>{
        const lvTxt = u.levelAction==='raise' ? ('Lv.'+u.currentLevel+'→'+u.optimalLevel) : ('Spec @ Lv.'+u.currentLevel);
        const effTxt = Math.abs(u.dpsDeltaPct) >= Math.abs(u.tankDeltaPct)
          ? _skPctBadge('DPS', u.dpsDeltaPct)
          : _skPctBadge('Tank', u.tankDeltaPct);
        return '<div class="skfchip"><span class="rk">#'+(idx+1)+'</span>'+_skIcon(u.iconUrl, u.name)+'<b>'+esc(u.name)+'</b><span class="sklv '+(u.levelAction==='raise'?'raise':'keep')+'">'+lvTxt+'</span><span class="skimp">'+effTxt+'</span></div>';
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
      const lvTitle = it.levelAction === 'lower' ? 'Over-invested for this skill path' : (it.levelAction === 'raise' ? 'Recommended upgrade' : 'At optimal level');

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
        + '<td><div class="skcell"><span class="sklv '+lvCls+'" title="'+esc(lvTitle)+'">Lv.'+it.optimalLevel+lvDiffTxt+'</span>'+optSpecHtml+'</div></td>'
        + '<td><div class="skimp">'+_skPctBadge('DPS', it.dpsDeltaPct)+_skPctBadge('Tank', it.tankDeltaPct)+'</div></td>'
        + '</tr>';
    }).join('');

    return '<details open class="sksec" data-sksec="'+esc(cat)+'"><summary><span class="chev">▶</span><span>'+esc(title)+'</span><small>'+actCnt+'/'+items.length+' active</small>'
      + '<span class="sksec-r">'+(hasReset?'<button type="button" class="resetlink" data-reset-cat="'+esc(cat)+'">Reset</button>':'')+'</span></summary>'
      + (extraTopHtml||'')
      + '<table class="sktbl"><tr><th class="actcell">On</th><th>Skill</th><th>Current'+(isActiveCat?' &amp; Specs':'')+'</th><th>Optimal'+(isActiveCat?' &amp; Specs':'')+'</th><th>Impact</th></tr>'+rowsHtml+'</table></details>';
  };

  return ctrlBar + firstHtml
    + renderSection('Active', 'Active Skills')
    + renderSection('Dp', 'Stigmas', stigBox)
    + renderSection('Passive', 'Passive Skills');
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
       + '<div class="dbnums"><span>Current <b>'+b.open+'</b> / '+b.total+'</span>'+(b.optimizer?'<span class="pts">Using your <b>'+b.optimizer.budget+'</b> pts'+(b.optimizer.fillPoints?' / '+b.optimizer.fillPoints+' to fill':'')+'</span>':'')+'<span>Optimal <b>'+(b.topAvg!=null?b.topAvg:'—')+'</b> top avg · '+b.total+' cap</span>'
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
  const closedCards = [...document.querySelectorAll('.card details.cfold:not([open])')].map(x=>x.closest('.card').dataset.id);
  const closedSkSecs = [...document.querySelectorAll('details.sksec:not([open])')].map(x=>x.dataset.sksec);
  $('#welcome').style.display='none';
  const dash = $('#dash'); dash.style.display='block';
  const tabs = [['roadmap','Roadmap', d.roadmap.length],['gear','Gear & Stones', d.snapshot.gear.length],['stats','Stats & Priorities'],['skills','Skills & Stigmas'],['rotations','Rotations'],['daev','Daevanion & Titles']];
  dash.innerHTML = renderImportBanner(d) + renderHero(d) + renderGates(d) + renderProgress(d) + renderGoals()
    + '<div class="tabs">' + tabs.map(t=>'<button class="tab '+(state.tab===t[0]?'on':'')+'" data-tab="'+t[0]+'">'+t[1]+(t[2]!=null?'<span class="cnt">'+t[2]+'</span>':'')+'</button>').join('') + '</div>'
    + '<div class="pane '+(state.tab==='roadmap'?'on':'')+'">'+renderRoadmap(d)+'</div>'
    + '<div class="pane '+(state.tab==='gear'?'on':'')+'">'+renderGear(d)+'</div>'
    + '<div class="pane '+(state.tab==='stats'?'on':'')+'">'+renderStats(d)+'</div>'
    + '<div class="pane '+(state.tab==='skills'?'on':'')+'">'+renderSkills(d)+'</div>'
    + '<div class="pane '+(state.tab==='rotations'?'on':'')+'" id="rotPane">'+renderRotations(d)+'</div>'
    + '<div class="pane '+(state.tab==='daev'?'on':'')+'">'+renderDaev(d)+'</div>';
  $('#btnRefresh').onclick = ()=>analyze(state.current, {refresh:true, keepGoals:true});
  $('#btnExport').onclick = exportGuide;
  dash.querySelectorAll('.goal').forEach(el=>el.onclick = ()=>goalToggle(el.dataset.goal));
  dash.querySelectorAll('.tab').forEach(el=>el.onclick = ()=>{ state.tab = el.dataset.tab; render(); if(state.tab==='rotations' && !state.rot.data && !state.rot.loading) loadRotationSim(); if(state.tab==='skills' && !state.sk.data && !state.sk.loading) loadSkillCompare(); });
  if(state.tab==='rotations'){ bindRotations(); if(!state.rot.data && !state.rot.loading) loadRotationSim(); }
  if(state.tab==='skills'){ bindSkills(); if(!state.sk.data && !state.sk.loading) loadSkillCompare(); }
  dash.querySelectorAll('[data-done]').forEach(el=>el.onclick = ()=>setOverride(el.dataset.done, true, el.dataset.title));
  dash.querySelectorAll('[data-undo]').forEach(el=>el.onclick = ()=>setOverride(el.dataset.undo, false));
  dash.querySelectorAll('.craftchk').forEach(el=>{ el.onclick = (e)=>e.stopPropagation(); el.onchange = ()=>setCraftedSlot(el.dataset.slot, el.checked); });
  const smBox = $('#allStigmasMaxed');
  if(smBox) smBox.onchange = ()=>setStigmasMaxed(smBox.checked);
  dash.querySelectorAll('.actchk').forEach(el=>el.onchange = ()=>setActiveSkill(el.dataset.cat, el.dataset.skill, el.checked));
  dash.querySelectorAll('.lvlsel').forEach(el=>el.onchange = ()=>setSkillLevel(el.dataset.cat, el.dataset.skill, el.value));
  dash.querySelectorAll('[data-reset-cat]').forEach(el=>el.onclick = ()=>setActiveSkill(el.dataset.resetCat, null, false, true));
  if(openBoards.length) dash.querySelectorAll('details.dboard').forEach(dt=>{ const b=dt.querySelector('summary b'); if(b && openBoards.includes(b.textContent)) dt.open = true; });
  if(closedCards.length) dash.querySelectorAll('.card').forEach(cd=>{ const dt=cd.querySelector('details.cfold'); if(dt && closedCards.includes(cd.dataset.id)) dt.open = false; });
  if(closedSkSecs.length) dash.querySelectorAll('details.sksec').forEach(dt=>{ if(closedSkSecs.includes(dt.dataset.sksec)) dt.open = false; });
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
      const d = await api('/api/import-notmeter', {method:'POST', headers:JSONH, body:JSON.stringify({recompute:true, region:k.region, serverId:k.serverId, name:k.name})});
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
    state.tab = 'roadmap';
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
function rollPill(x, side){
  const cls = side==='cur' ? (x.weak?' weak':(x.ok?' ok':'')) : (x.matched?' ok':' miss');
  const gl = x.group==='Soul line'?'Soul':x.group==='Arcana skill'?'Skill':x.group;
  const grp = x.group && x.group!=='Stone' && x.group!=='Soul Imprint' && !(x.group==='Theostone' && side==='opt') ? '<i>'+esc(gl)+'</i>' : '';
  return '<span class="rp'+cls+'">'+grp+esc(x.name)+(x.value?' <b>'+esc(x.value)+'</b>':'')+(side==='opt'&&x.matched?' \u2713':'')+'</span>';
}
function rollsHtml(rc, compact){
  if(!rc) return '';
  return '<div class="rolls'+(compact?' compact':'')+'">'
    + (compact?'<div class="rname">'+esc(rc.slotLabel)+' \u00b7 '+esc(rc.item)+(rc.enchant?' +'+rc.enchant:'')+'</div>':'')
    + '<div class="rcols"><div class="rcol"><div class="rh">Current rolls</div><div class="rps">'+(rc.current.length?rc.current.map(x=>rollPill(x,'cur')).join(''):'<span class="muted">No rolls</span>')+'</div></div>'
    + '<div class="rcol"><div class="rh opt">Optimal for your goals</div><div class="rps">'+(rc.optimal.length?rc.optimal.map(x=>rollPill(x,'opt')).join(''):'<span class="muted">\u2014</span>')+'</div></div></div>'
    + '<div class="pursue'+(rc.done?' done':'')+'"><span>'+(rc.done?'\u2713':'▶ Pursue First')+'</span>'+esc(rc.pursue)+'</div></div>';
}
function cardRollsHtml(c){
  if(c.rolls) return rollsHtml(c.rolls, false);
  if(c.rollsList && c.rollsList.length){
    const open = c.rollsList.filter(r=>!r.done);
    const list = open.length ? open : c.rollsList;
    return '<div class="rollslist">'+list.map(r=>rollsHtml(r, true)).join('')+'</div>';
  }
  return '';
}


// ---------------------------------------------------------------------------
// Rotations & Theorycraft tab
// ---------------------------------------------------------------------------
function _fmtDelta(val, suffix, unchanged){
  const n = Number(val || 0);
  if(unchanged) return '<span class="rdelta flat">No changes yet (0.0'+(suffix||'%')+' vs Current)</span>';
  const cls = n > 0.05 ? 'pos' : (n < -0.05 ? 'neg' : 'flat');
  const sign = n > 0 ? '+' : '';
  return '<span class="rdelta '+cls+'">'+sign+n.toFixed(1)+(suffix||'%')+' vs Current</span>';
}

async function loadRotationSim(opts){
  opts = opts || {};
  const d = state.data; if(!d) return;
  const s = d.snapshot || {};
  const clsKey = (s.className || 'Templar').toLowerCase();
  const ckey = [s.region, s.serverId, s.name].join('|');
  if(state.rot.charKey !== ckey){
    state.rot.customLoadout = null;
    state.rot.macroLayout = null;
    state.rot.rotationOrder = null;
    state.rot.qbSig = null;
    state.rot.skillOptions = null;
    state.rot.optResult = null;
    state.rot.specSkill = null;
    state.rot.charKey = ckey;
    try{
      const saved = JSON.parse(localStorage.getItem('aion2rot:'+ckey) || 'null');
      const snapQbSig = (s.quickBar && s.quickBar.signature) || '';
      const qbFresh = snapQbSig && (!saved || saved.qbSig !== snapQbSig);
      if(saved && !opts.resetToProfile && !qbFresh){
        if(saved.macroLayout) state.rot.macroLayout = saved.macroLayout;
        if(saved.rotationOrder) state.rot.rotationOrder = saved.rotationOrder;
        if(saved.skillOptions) state.rot.skillOptions = saved.skillOptions;
        if(saved.durationSec) state.rot.durationSec = saved.durationSec;
        if(saved.qbSig) state.rot.qbSig = saved.qbSig;
      } else if(qbFresh){
        state.rot.qbSig = snapQbSig;
      }
    }catch(e){}
  }
  if(state.rot.classKey && state.rot.classKey !== clsKey){
    state.rot.customLoadout = null;
    state.rot.macroLayout = null;
    state.rot.skillOptions = null;
  }
  state.rot.classKey = clsKey;
  if(opts.fightProfile) state.rot.fightProfile = opts.fightProfile;
  if(opts.customLoadout !== undefined) state.rot.customLoadout = opts.customLoadout;
  state.rot.loading = true;
  const body = {
    region: s.region,
    serverId: s.serverId,
    name: s.name,
    classKey: clsKey,
    fightProfile: state.rot.fightProfile,
    goals: state.goals,
    useMetaForCustom: !!opts.useMetaForCustom,
    holdLmbRmb: state.rot.holdLmbRmb !== false,
    macroDelayMs: state.rot.macroDelayMs || 10,
  };
  if(opts.resetToProfile || opts.useMetaForCustom){ state.rot.macroLayout = null; state.rot.rotationOrder = null; state.rot.optResult = null; }
  if(opts.resetToProfile){ state.rot.skillOptions = null; try{ localStorage.removeItem('aion2rot:'+ckey); }catch(e){} }
  if(state.rot.macroLayout) body.macroLayout = state.rot.macroLayout;
  if(state.rot.rotationOrder) body.rotationOrder = state.rot.rotationOrder;
  if(state.rot.durationSec) body.durationSec = state.rot.durationSec;
  if(state.rot.skillOptions) body.skillOptions = state.rot.skillOptions;
  if(state.rot.customLoadout && !opts.resetToProfile && !opts.useMetaForCustom){
    body.customLoadout = state.rot.customLoadout;
  }
  try{
    const res = await api('/api/rotation-sim', {method:'POST', headers:JSONH, body:JSON.stringify(body)});
    state.rot.data = res;
    state.rot.customLoadout = JSON.parse(JSON.stringify(res.customLoadout));
    if(res.quickBarInfo && res.quickBarInfo.signature){
      const newSig = res.quickBarInfo.signature;
      if(state.rot.qbSig && state.rot.qbSig !== newSig && !opts._qbRetry && !opts.useMetaForCustom){
        state.rot.qbSig = newSig;
        state.rot.macroLayout = null;
        state.rot.rotationOrder = null;
        return loadRotationSim({resetToProfile:true, _qbRetry:true});
      }
      state.rot.qbSig = newSig;
    }
    if(res.customSim && res.customSim.macroSetup){
      state.rot.macroLayout = layoutFromSetup(res.customSim.macroSetup);
      if(res.customSim.macroSetup.rotationOrder){
        state.rot.rotationOrder = res.customSim.macroSetup.rotationOrder.map(x=>({skill:x.skill, timing:x.timing}));
      }
      if(res.barSource === 'notmeter-quickbar' && res.quickBarInfo && res.quickBarInfo.macroDelayMs){
        state.rot.macroDelayMs = res.quickBarInfo.macroDelayMs;
      }
    }
    if(res.skillOptions) state.rot.skillOptions = JSON.parse(JSON.stringify(res.skillOptions));
    state.rot.loading = false;
    const pane = $('#rotPane');
    if(pane){ pane.innerHTML = renderRotations(d); bindRotations(); }
  }catch(e){
    state.rot.loading = false;
    toast('Rotation sim error: '+e.message, true);
  }
}

async function saveTheorycraftPreset(){
  const d = state.data; if(!d || !state.rot.customLoadout) return;
  const s = d.snapshot || {};
  const nm = window.prompt('Name this Theorycraft build preset:', (s.className||'Build')+' '+state.rot.fightProfile);
  if(!nm || !nm.trim()) return;
  try{
    const res = await api('/api/theorycraft-presets', {
      method:'POST', headers:JSONH,
      body:JSON.stringify({
        region: s.region, serverId: s.serverId, name: s.name,
        action: 'save', presetName: nm.trim(),
        fightProfile: state.rot.fightProfile,
        loadout: state.rot.customLoadout,
        holdLmbRmb: state.rot.holdLmbRmb !== false,
        macroDelayMs: state.rot.macroDelayMs || 10,
        macroLayout: state.rot.macroLayout,
        skillOptions: state.rot.skillOptions,
        durationSec: state.rot.durationSec,
      })
    });
    if(state.rot.data) state.rot.data.presets = res.presets || [];
    const pane = $('#rotPane');
    if(pane){ pane.innerHTML = renderRotations(d); bindRotations(); }
    toast('Saved preset "'+nm.trim()+'".');
  }catch(e){ toast(e.message, true); }
}

async function deleteTheorycraftPreset(presetName){
  const d = state.data; if(!d) return;
  const s = d.snapshot || {};
  try{
    const res = await api('/api/theorycraft-presets', {
      method:'POST', headers:JSONH,
      body:JSON.stringify({ region: s.region, serverId: s.serverId, name: s.name, action: 'delete', presetName })
    });
    if(state.rot.data) state.rot.data.presets = res.presets || [];
    const pane = $('#rotPane');
    if(pane){ pane.innerHTML = renderRotations(d); bindRotations(); }
    toast('Deleted preset "'+presetName+'".');
  }catch(e){ toast(e.message, true); }
}

function renderRotations(d){
  const r = state.rot.data;
  if(!r){
    return '<div class="panel" style="padding:20px;text-align:center;color:var(--muted)">Running Season 2 combat-timeline simulator for '+esc((d.snapshot&&d.snapshot.className)||'your class')+'&hellip;</div>';
  }
  const fpList = r.fightProfiles || [];
  const cmp = r.changeComparison || {};
  const cm = (r.customSim && r.customSim.metrics) || {};
  const mm = (r.currentSim && r.currentSim.metrics) || {};
  const showCurrent = state.rot.macroView === 'current';
  const activeSim = (showCurrent && r.currentSim) ? r.currentSim : r.customSim;
  const presets = r.presets || [];

  // 1. Top Bar: Fight Profile pills + quick mode buttons
  let html = '<div class="rot-bar">'
    + '<div class="rot-pills">'
    + fpList.map(fp=>'<button type="button" class="rpill '+(state.rot.fightProfile===fp.id?'on':'')+'" data-rot-fp="'+esc(fp.id)+'">'+esc(fp.label)+(state.rot.fightProfile===fp.id?' <small class="ccbadge '+(fp.ccImmune?'imm':'vul')+'">'+(fp.ccImmune?'CC-Immune Boss':'CC-Vulnerable')+'</small>':'')+'</button>').join('')
    + '</div>'
    + '<div class="rot-acts">'
    + (r.quickBarInfo ? '<button type="button" id="btnRotQuickBar" title="Reload your exact in-game 12-column skill bar &amp; macro from NotMeter (Page '+esc(r.quickBarInfo.activePage||1)+')">Load My QuickBar (P'+esc(r.quickBarInfo.activePage||1)+')</button>' : '')
    + '<button type="button" id="btnRotCurrent" title="Discard every edit and return the Change grid, macro, specs, and rotation order to your Current imported build">Reset to Current</button>'
    + '<button type="button" id="btnRotSavePreset">Save Preset</button>'
    + '</div>'
    + '<div class="rot-exec mousebar">'
    + '<span class="mousekey lmb" title="Left click is the perma-bound basic auto-attack for every class."><b>LMB</b> Auto-Attack <small>Perma-Bound'+(((r.customSim||{}).metrics||{}).lmbBasic?' · '+esc(r.customSim.metrics.lmbBasic):'')+'</small></span>'
    + '<span class="mouseplus">+</span>'
    + '<span class="mousekey rmb" title="Right click is bound as the Macro by default. Holding it steps through the macro keys in order; each key runs its 4-skill chain."><b>RMB</b> '+((((r.customSim||{}).macroSetup||{}).rmbIsMacro===false)?'Chain Key':'Macro')+' <small>'+((((r.customSim||{}).macroSetup||{}).rmbIsMacro===false)?'4-skill chain':'Macro Trigger')+'</small></span>'
    + '<label class="weavechk" title="On: hold LMB (basic auto-attack, woven hits + MP restore) together with RMB (Macro). Off: RMB macro / skills only, no auto-attack weave and no LMB MP restore."><input type="checkbox" id="holdLmbRmb"'+(state.rot.holdLmbRmb!==false?' checked':'')+'> Hold LMB (Auto-Attack) + RMB (Macro)</label>'
    + '<span class="delaylbl">Macro Delay</span>'
    + [10,30,50].map(ms=>'<button type="button" class="rpill '+((state.rot.macroDelayMs||10)===ms?'on':'')+'" data-macro-delay="'+ms+'">'+ms+'ms</button>').join('')
    + '</div></div>';

  const durNow = Number(r.durationSec || (r.customSim && r.customSim.duration) || 60);
  const durPills = [15,30,60,120,180,300];
  html += '<div class="rot-dur"><span class="delaylbl">Sim Duration</span>'
    + durPills.map(x=>'<button type="button" class="rpill '+(Math.round(durNow)===x?'on':'')+'" data-dur="'+x+'">'+x+'s</button>').join('')
    + '<input type="number" id="durCustom" min="5" max="600" step="1" value="'+Math.round(durNow)+'" title="Custom fight length, 5-600 seconds"><span class="delaylbl">s</span>'
    + '<span class="durgap"></span>'
    + '<button type="button" class="optbtn" id="btnRotOptimize"'+(state.rot.optRunning?' disabled':'')+'>'+(state.rot.optRunning?'Searching&hellip;':'Find Optimal Setup ('+Math.round(durNow)+'s)')+'</button>'
    + '</div>';
  const opt = state.rot.optResult;
  if(opt && opt.ok){
    const g = opt.gain || {};
    const om = opt.optimal || {};
    const sg = (v, suf)=>'<b class="'+(v>0?'pos':(v<0?'neg':'flat'))+'">'+(v>0?'+':'')+Number(v||0).toLocaleString()+(suf||'')+'</b>';
    const ol = opt.layout || {};
    const oseq = (ol.macroKeys||[]).join(' &rarr; ');
    html += '<div class="optres"><div class="optres-hd"><b>Optimal Setup &middot; '+Math.round(opt.durationSec||durNow)+'s</b><span class="optvs">vs Current</span><span>'+(opt.ccImmune?'CC-Immune Boss':'CC-Vulnerable')+' &middot; '+((opt.elapsedMs||0)/1000).toFixed(2)+'s search</span>'
      + '<button type="button" class="optbtn" id="btnOptApply">Apply to My Grid</button><button type="button" class="rpill" id="btnOptClose">&times;</button></div>'
      + '<div class="optres-m"><span>DPS '+Number(om.sustainedDps||0).toLocaleString()+' '+sg(g.dpsPct,'%')+'</span><span>Total '+Number(om.totalDamage||0).toLocaleString()+' '+sg(g.totalDamage)+'</span><span>Buff Uptime '+(om.buffUptimePct||0)+'% '+sg(g.buffUptimePts,' pts')+'</span><span>Survival/CC '+Number(om.survCcScore||0).toLocaleString()+' '+sg(g.survCc)+'</span><span>MP '+((om.mpNetPerSec>=0)?'+':'')+om.mpNetPerSec+'/s '+sg(g.mpPerSec)+'</span></div>'
      + '<div class="optres-s">Macro: '+(oseq||'&mdash;')+'</div></div>';
  }

  if(presets.length){
    html += '<div class="rot-presets"><span>Saved presets:</span>'
      + presets.map(p=>'<span class="preset-chip" data-load-preset="'+esc(p.name)+'"><span>'+esc(p.name)+'</span><span class="del" data-del-preset="'+esc(p.name)+'" title="Delete preset">&times;</span></span>').join('')
      + '</div>';
  }

  // 2. Current vs. Change comparison card
  html += '<div class="rot-cmp">'
    + '<div class="rot-cmp-hd"><h3>Current vs. Change ('+esc(r.customSim.fightLabel)+')</h3>'
    + '<span style="font-size:12px;color:var(--dim)">'+esc((d.snapshot&&d.snapshot.className)||r.classKey)+' &middot; '+r.customSim.duration+'s sim &middot; '+r.customSim.targets+(r.customSim.targets===1?' target':' targets')+'</span></div>'
    + '<div class="rot-metrics">'
    + '<div class="rmet"><small>Sustained DPS</small><div class="vals"><span class="v-cur">'+Number(cm.sustainedDps||0).toLocaleString()+'</span>'+_fmtDelta(cmp.dpsDeltaPct,'%', cmp.unchanged)+'</div><div class="v-meta">Current: '+Number(mm.sustainedDps||0).toLocaleString()+'</div></div>'
    + '<div class="rmet"><small>Total Damage ('+Math.round(durNow)+'s)</small><div class="vals"><span class="v-cur">'+Number(cm.totalDamage||0).toLocaleString()+'</span>'+_fmtDelta(cmp.totalDamageDeltaPct,'%', cmp.unchanged)+'</div><div class="v-meta">Current: '+Number(mm.totalDamage||0).toLocaleString()+'</div></div>'
    + '<div class="rmet"><small>15s Burst Output</small><div class="vals"><span class="v-cur">'+Number(cm.burst15s||0).toLocaleString()+'</span>'+_fmtDelta(cmp.burstDeltaPct,'%', cmp.unchanged)+'</div><div class="v-meta">Current: '+Number(mm.burst15s||0).toLocaleString()+'</div></div>'
    + '<div class="rmet"><small>Buff / Debuff Uptime</small><div class="vals"><span class="v-cur">'+(cm.buffUptimePct||0)+'%</span>'+_fmtDelta(cmp.buffUptimeDeltaPts,' pts', cmp.unchanged)+'</div><div class="v-meta">Current: '+(mm.buffUptimePct||0)+'%</div></div>'
    + '<div class="rmet"><small>Survival / CC / Enmity</small><div class="vals"><span class="v-cur">'+Number(cm.survCcScore||0).toLocaleString()+'</span>'+_fmtDelta(cmp.survCcDeltaPct,'%', cmp.unchanged)+'</div><div class="v-meta">Current: '+Number(mm.survCcScore||0).toLocaleString()+'</div></div>'
    + '<div class="rmet"><small>MP Sustain</small><div class="vals"><span class="v-cur">'+esc(cm.mpStatus||'OK')+'</span>'+(cmp.unchanged ? '<span class="rdelta flat">No changes yet (0.0 vs Current)</span>' : '<span class="rdelta '+(Number(cmp.mpDeltaPerSec||0)>0.05?'pos':(Number(cmp.mpDeltaPerSec||0)<-0.05?'neg':'flat'))+'">'+(Number(cmp.mpDeltaPerSec||0)>0?'+':'')+Number(cmp.mpDeltaPerSec||0).toFixed(1)+' MP/s vs Current</span>')+'</div><div class="v-meta">Current: '+(mm.mpNetPerSec>=0?'+':'')+mm.mpNetPerSec+' MP/s ('+esc(mm.mpStatus||'OK')+')</div></div>'
    + '</div>'
    + '<div class="chg-summary'+(cmp.unchanged?' same':'')+'">'+esc((r.changeSummary&&r.changeSummary.summary) || 'Matching your Current build — edit the grid, macro, specs, or rotation order to compare.')+'</div>'
    + renderSimStats(r.combatStats)
    + '</div>';


  // Skill chain grid (mirrors the in-game skill menu: hotbar 1-4 | 5-8 | Q E | LMB RMB at the bottom, chain rows 3/2/1/0 above)
  const macroView = state.rot.macroView === 'current' ? 'current' : 'change';
  const setup = macroView === 'current' ? (((r.currentSim||{}).macroSetup) || {}) : ((r.customSim && r.customSim.macroSetup) || {});
  const editable = macroView === 'change';
  const viewSim = macroView === 'current' ? (r.currentSim || {}) : (r.customSim || {});
  const vm = viewSim.metrics || {};
  const holdOn = state.rot.holdLmbRmb !== false;
  const catOf = {};
  (r.skillCatalog || []).forEach(x=>{ catOf[x.name] = x; });
  const lvLoad = macroView === 'current' ? (r.currentLoadout || {}) : (state.rot.customLoadout || r.customLoadout || {});
  const lvOf = (n)=>{ for(const c of ['Active','Dp','Passive']){ if(lvLoad[c] && lvLoad[c][n] != null) return lvLoad[c][n]; } return null; };
  const cdTxt = (n)=>{ const x = catOf[n]; if(!x) return ''; return x.cooldown > 0 ? x.cooldown+'s' : 'No CD'; };
  const lmbName = setup.lmbBasic || vm.lmbBasic || '';
  const keysArr = setup.keys || [];
  const keyMap = {}; keysArr.forEach(k=>{ keyMap[k.key] = k; });
  const macroSeq = setup.macroKeys || [];
  const delayMs = setup.macroDelayMs || state.rot.macroDelayMs || 10;
  const icoUrl = (name)=> (catOf[name] && catOf[name].iconUrl) || '';
  const icoLetter = (name)=> ((name||'A').replace(/^(Summon|Jointstrike|Enhance|Command):\s*/,'').match(/[A-Za-z]/)||['?'])[0].toUpperCase();
  const emblemHtml = (name, cls)=>{
    const u = icoUrl(name);
    const letHtml = '<span class="skico'+(cls?' '+cls:'')+'"'+(u?' style="display:none"':'')+'>'+esc(icoLetter(name))+'</span>';
    return u ? '<img class="skimg'+(cls?' '+cls:'')+'" src="'+esc(u)+'" alt="" loading="lazy" onerror="this.style.display=\'none\';if(this.nextElementSibling)this.nextElementSibling.style.display=\'flex\'">'+letHtml : letHtml;
  };
  const specCountOf = (name)=>{
    const p = macroView==='current' ? ((r.currentSkillOptions||{})[name]||[]) : ((state.rot.skillOptions||r.skillOptions||{})[name]||[]);
    return p.length;
  };
  const cell = (name, key, row)=>{
    const lv = lvOf(name);
    const stig = catOf[name] && catOf[name].category === 'Dp';
    const hasImg = !!icoUrl(name);
    const spCnt = specCountOf(name);
    return '<div class="gcell filled dropzone'+(stig?' stigma':'')+(hasImg?' hasimg':'')+'" data-drop="key" data-key="'+esc(key)+'" data-idx="'+row+'" data-spec-open="'+esc(name)+'">'
      + '<span class="mchip sk'+(editable?' drag':'')+'" draggable="'+(editable?'true':'false')+'" data-skill="'+esc(name)+'" data-zone="key:'+esc(key)+'" data-idx="'+row+'" title="'+esc(name)+(lv!=null?' · Lv. '+lv:'')+' · CD '+cdTxt(name)+(stig?' · Stigma':'')+(spCnt?' · '+spCnt+' spec(s)':'')+'">'
      + emblemHtml(name, 'cellico')
      + '<span class="sknm">'+esc(name)+'</span>'
      + (spCnt?'<span class="gsp" title="'+spCnt+' Active Skill Option(s) equipped">'+spCnt+'</span>':'')
      + (lv!=null?'<span class="glv">Lv. '+lv+'</span>':'')+'</span></div>';
  };
  const emptyCell = (key, row)=>'<div class="gcell empty dropzone" data-drop="key" data-key="'+esc(key)+'" data-idx="'+row+'"><span class="gstar">&#10022;</span></div>';
  const gridCol = (key)=>{
    const k = keyMap[key] || {skills:[]};
    const sk = k.skills || [];
    let cells = '';
    for(let row=3; row>=0; row--) cells += (row < sk.length ? cell(sk[row], key, row) : emptyCell(key, row));
    return '<div class="gcol'+(k.inMacro?' inmacro':'')+'" data-gkey="'+esc(key)+'">'+cells+'</div>';
  };
  const lmbGridCol = '<div class="gcol lmb"><div class="gcell blank"></div><div class="gcell blank"></div><div class="gcell blank"></div>'
    + '<div class="gcell filled lmbcell'+(icoUrl(lmbName)?' hasimg':'')+'" title="LMB: perma-bound class auto-attack · '+esc(lmbName||'Auto-Attack')+'"><span class="mchip auto">'+emblemHtml(lmbName||'Auto-Attack','cellico')+'<span class="sknm">'+esc(lmbName || 'Auto-Attack')+'</span>'+(lvOf(lmbName)!=null?'<span class="glv">Lv. '+lvOf(lmbName)+'</span>':'')+'</span></div></div>';
  const hotSlot = (key, label, extra)=>{
    const r0 = ((keyMap[key]||{}).skills||[])[0] || '';
    const u = r0 ? icoUrl(r0) : '';
    return '<div class="hslot'+((keyMap[key]||{}).inMacro?' inmacro':'')+(u?' hasimg':'')+(extra||'')+'" title="Key '+esc(key)+(r0?' · '+esc(r0):'')+(key==='RMB'?' (Macro trigger · chain column)':'')+'">'
      + (u?'<img class="himg" src="'+esc(u)+'" alt="" loading="lazy" onerror="this.style.display=\'none\'">':'')
      + '<span class="hkey">'+esc(label||key)+'</span>'
      + (keyMap[key] && keyMap[key].inMacro?'<span class="hstep">M'+keyMap[key].macroStep+'</span>':'')+'</div>';
  };
  const gap = '<div class="ggap"></div>';
  const gridHtml = '<div class="igrid">'
    + '<div class="grow-grid">'
    + ['1','2','3','4'].map(gridCol).join('') + gap + ['5','6','7','8'].map(gridCol).join('') + gap + ['Q','E'].map(gridCol).join('') + gap + lmbGridCol + gridCol('RMB')
    + '<div class="grows"><span>3</span><span>2</span><span>1</span><span>0</span></div>'
    + '</div>'
    + '<div class="grow-hot">'
    + ['1','2','3','4'].map(k=>hotSlot(k)).join('') + gap + ['5','6','7','8'].map(k=>hotSlot(k)).join('') + gap + ['Q','E'].map(k=>hotSlot(k)).join('') + gap
    + '<div class="hslot lmb'+(icoUrl(lmbName)?' hasimg':'')+'" title="LMB: perma-bound class auto-attack · '+esc(lmbName||'Auto-Attack')+'">'+(icoUrl(lmbName)?'<img class="himg" src="'+esc(icoUrl(lmbName))+'" alt="" loading="lazy" onerror="this.style.display=\'none\'">':'')+'<span class="hmouse l"><i></i></span></div>'
    + hotSlot('RMB', 'RMB', ' rmb')
    + '<div class="grows"></div>'
    + '</div></div>';
  const seqHtml = '<div class="macroseq"><div class="mline-hd"><b>Macro Sequence</b><span>RMB (Macro) steps through these keys in order · '+delayMs+'ms between steps · each key runs its chain rows 0 &rarr; 3</span></div><div class="seqrow">'
    + (macroSeq.map((k, i)=>(i?'<span class="seqdelay">+ '+delayMs+'ms +</span>':'')+'<span class="seqchip'+(editable?' seqdrag':'')+'" '+(editable?'draggable="true"':'')+' data-seq-idx="'+i+'" data-seq-key="'+esc(k)+'" title="Step '+(i+1)+': Key '+esc(k)+' chain"><span class="kbkey">'+esc(k)+'</span>'+(editable?'<button type="button" class="colx" data-seq-remove="'+i+'" title="Remove from macro (key becomes manual)">&times;</button>':'')+'</span>').join('') || '<span class="mempty">No keys in the macro</span>')
    + '</div>'
    + (editable ? '<div class="seqadd"><span>Add key:</span>'+['1','2','3','4','5','6','7','8','Q','E','RMB'].filter(k=>!macroSeq.includes(k)).map(k=>'<button type="button" class="rpill" data-seq-add="'+k+'">'+k+'</button>').join('')+'</div>' : '')
    + '</div>';
  const unassigned = (setup.unassigned || []).filter(n=>n!==lmbName);
  const poolHtml = '<div class="mpool dropzone" data-drop="unassigned"><div class="mline-hd"><b>Skill Pool (Unassigned)</b><span>drag onto any grid cell · not used by the sim</span></div><div class="mline-skills">'
    + (unassigned.map((n, i)=>'<span class="mchip pool'+(editable?' drag':'')+'" draggable="'+(editable?'true':'false')+'" data-skill="'+esc(n)+'" data-zone="unassigned" data-idx="'+i+'">'+emblemHtml(n,'miniico')+'<span>'+esc(n)+'</span>'+(lvOf(n)!=null?' <small>Lv. '+lvOf(n)+'</small>':'')+'</span>').join('') || '<span class="mempty">Drop skills here to take them off the grid</span>')
    + '</div></div>';
  const rotOrd = setup.rotationOrder || [];
  const timingOpts = [['opener_cd','Opener &amp; CD'],['between_procs','Between Procs'],['after_opener','After Opener'],['hold','Hold (Manual)']];
  const rotOrderHtml = rotOrd.length ? '<div class="rot-order"><div class="mline-hd"><b>Rotation &amp; Manual Priority Order</b><span>drag skills (or use &uarr;/&darr;) to theorycraft exact cast order &middot; proc-reset skills default to <b>Between Procs</b> so they nestle after the initial proc finishes</span></div><div class="rord-list">'
    + rotOrd.map((item, idx)=>{
      const optsHtml = timingOpts.map(([val, lbl])=>'<option value="'+val+'"'+(item.timing===val?' selected':'')+'>'+lbl+'</option>').join('');
      const hint = item.isProcReset && item.triggers && item.triggers.length ? '<span class="rord-tag proc">Resets '+esc(item.triggers[0])+'</span>' : (item.role ? '<span class="rord-tag">'+esc(item.role)+'</span>' : '');
      return '<div class="rord-item'+(item.timing==='hold'?' held':'')+(editable?' rord-drag':'')+'" draggable="'+(editable?'true':'false')+'" data-rord-idx="'+idx+'" data-rord-skill="'+esc(item.skill)+'">'
        + '<span class="rord-num">#'+(idx+1)+'</span>'
        + emblemHtml(item.skill, 'miniico')
        + '<span class="rord-key">'+esc(item.key||'—')+'</span>'
        + '<span class="rord-name">'+esc(item.skill)+'</span>'
        + hint
        + '<select class="rord-timing" data-rord-timing="'+esc(item.skill)+'"'+(editable?'':' disabled')+'>'+optsHtml+'</select>'
        + (editable ? '<span class="rord-mv"><button type="button" class="rord-btn" data-rord-up="'+idx+'" title="Move earlier"'+(idx===0?' disabled':'')+'>&uarr;</button><button type="button" class="rord-btn" data-rord-dn="'+idx+'" title="Move later"'+(idx===rotOrd.length-1?' disabled':'')+'>&darr;</button></span>' : '')
        + '</div>';
    }).join('')
    + '</div></div>' : '';
  html += '<details class="rfold" open id="macroCard"><summary><span>In-Game Skill Chain Grid &amp; Macro (Copy into Aion 2)</span><span class="rchev"></span></summary><div class="rfold-body">'
    + '<div class="rot-mode-row"><div class="rot-pills">'
    + '<button type="button" class="rpill '+(macroView==='current'?'on':'')+'" data-macro-view="current" title="Your unmodified imported skill bar, macro, specs, and rotation order">Current</button>'
    + '<button type="button" class="rpill '+(macroView==='change'?'on':'')+'" data-macro-view="change" title="Your editable theorycraft setup">Change</button>'
    + '<button type="button" class="rpill resetcur" id="btnRotResetGrid" title="Return the Change setup to your Current build">Reset to Current</button>'
    + '</div><span class="gridlegend">'+(macroView==='current'?'Viewing Current (read-only) &middot; ':'')+'<i class="lg-macro"></i>Macro key <i class="lg-man"></i>Manual key</span></div>'
    + seqHtml
    + gridHtml
    + rotOrderHtml
    + poolHtml
    + specPanelHtml(r, macroView)
    + '<div class="rot-note-foot">'+(r.barSource==='notmeter-quickbar' && macroView==='change' ? 'Skill bar loaded from your NotMeter QuickBar (page '+esc((r.quickBarInfo||{}).activePage||'')+'). Macro key order is not exported by NotMeter, so it starts from a smart default (RMB chain + stacked chains) &middot; customize it freely (1+ keys, 10ms min); your edits are kept. &middot; ' : '')+(holdOn?'Hold LMB (Auto-Attack) + RMB (Macro)':'RMB (Macro) only · LMB auto-attack not held')+' · '+delayMs+'ms delay · keys not in the macro are Manual keys'+(editable?' · drag skills between grid cells and the Skill Pool · drag macro steps to reorder':'')+'</div>'
    + '</div></details>';

  // 3. Collapsible: Opener & Sustained Rotation
  const openerHtml = (activeSim.opener || []).map(c=>{
    const cls = c.triggered ? 'proc' : (c.buffWindow ? 'buff' : '');
    const badge = c.triggered ? '<span class="rb">PROC</span>' : (c.resets && c.resets.length ? '<span class="rb">RESETS '+esc(c.resets[0])+'</span>' : '');
    const src = c.source === 'manual' ? '<span class="rb src">Manual</span>' : (c.source === 'macro' ? '<span class="rb src">RMB</span>' : '');
    const bsk = c.baseSkill || c.skill.replace(/\s+x\d+$/, '');
    return '<div class="tpill '+cls+'" title="'+esc(c.skill)+' ('+Number(c.dmg||0).toLocaleString()+' est. dmg)'+(c.source==='manual'?' · Manual key':(c.source==='macro'?' · RMB (Macro)':''))+'"><span class="ts">'+c.t.toFixed(1)+'s</span>'+emblemHtml(bsk,'tinyico')+'<span class="sn">'+esc(c.skill)+'</span>'+badge+src+'</div>';
  }).join('');
  const prioHtml = (activeSim.priorityOrder || []).map(p=>'<li>'+esc(p)+'</li>').join('');
  const contribHtml = (activeSim.topContributors || []).map(c=>'<span class="contrib-chip"><b>'+esc(c.skill)+'</b> '+c.sharePct+'% ('+c.casts+'x)</span>').join('');

  html += '<details class="rfold" open><summary><span>Opener &amp; Sustained Rotation</span><span class="rchev"></span></summary><div class="rfold-body">'
    + '<div class="rot-mode-row"><div class="rot-pills">'
    + '<button type="button" class="rpill '+(!showCurrent?'on':'')+'" data-rot-view="change">Change Rotation</button>'
    + '<button type="button" class="rpill '+(showCurrent?'on':'')+'" data-rot-view="current">Current Rotation</button>'
    + '</div><span style="font-size:11.5px;color:var(--dim)">Gold = inside offensive buff window &middot; Cyan = chain proc / reset</span></div>'
    + '<div class="timeline">'+openerHtml+'</div>'
    + '<h4 style="margin:6px 0 6px;font-size:12px;letter-spacing:.1em;text-transform:uppercase;color:var(--gold2)">Live Priority Order</h4>'
    + '<ol class="prio-list">'+prioHtml+'</ol>'
    + (contribHtml ? '<div class="contrib-row">'+contribHtml+'</div>' : '')
    + '<div class="rot-note-foot">'+((activeSim.metrics||{}).autoAttackSwings ? 'LMB Auto-Attack ('+esc((activeSim.metrics||{}).lmbBasic||'basic attack')+'): '+activeSim.metrics.autoAttackSwings+' woven hits · '+Number(activeSim.metrics.autoAttackDmg||0).toLocaleString()+' dmg · +'+Number(activeSim.metrics.autoAttackMpRestored||0).toLocaleString()+' MP' : 'LMB auto-attack not held: no woven hits, no LMB MP restore')+' · RMB (Macro) runs each step skill chain column</div>'
    + '</div></details>';

  // 4. Collapsible: Next Skill Level Breakpoints ("Pursue First")
  const bps = r.breakpoints || [];
  const bpHtml = bps.length
    ? '<div class="bp-list">'+bps.map((b, i)=>'<div class="bp-card '+(i===0?'top':'')+'"><div class="bp-hd"><b>'+(i===0?'Pursue First: ':'#'+(i+1)+' ')+esc(b.skill)+'</b><span class="rdelta pos">Lv.'+b.currentLevel+' &rarr; Lv.'+b.targetLevel+' ('+(b.dpsDeltaPct>=0?'+':'')+b.dpsDeltaPct+'% DPS)</span></div><div class="bp-spec">'+esc(b.specialty)+'</div></div>').join('')+'</div>'
    : '<div style="font-size:12.5px;color:var(--dim)">All slotted skills have unlocked their specialty breakpoints!</div>';

  html += '<details class="rfold" open><summary><span>Next Skill Level Breakpoints ('+bps.length+')</span><span class="rchev"></span></summary><div class="rfold-body">'+bpHtml+'</div></details>';

  // 5. Collapsible: Theorycraft Skill Builder
  const catDefs = [['Active','Active Skills'],['Passive','Passives'],['Dp','Stigmas']];
  const curLoad = state.rot.customLoadout || r.customLoadout || {};
  const catalog = r.skillCatalog || [];

  const tcCols = catDefs.map(([cat, label])=>{
    const items = catalog.filter(x=>x.category===cat);
    const activeMap = curLoad[cat] || {};
    const onCount = Object.keys(activeMap).length;
    const rows = items.map(sk=>{
      const on = Object.prototype.hasOwnProperty.call(activeMap, sk.name);
      const lv = on ? Number(activeMap[sk.name]) : (cat==='Dp'?15:12);
      const metaChips = [];
      if(sk.cooldown > 0) metaChips.push('<span class="tc-tag">'+sk.cooldown+'s</span>');
      if(sk.mp > 0) metaChips.push('<span class="tc-tag">'+sk.mp+'MP</span>');
      if(sk.resets && sk.resets.length) metaChips.push('<span class="tc-tag chain">Reset</span>');
      else if(sk.triggers && sk.triggers.length) metaChips.push('<span class="tc-tag chain">Chain</span>');
      else if(sk.triggeredBy && sk.triggeredBy.length) metaChips.push('<span class="tc-tag chain">Proc</span>');
      if(sk.tags && sk.tags.includes('buff')) metaChips.push('<span class="tc-tag buff">Buff</span>');
      if(sk.targets > 1) metaChips.push('<span class="tc-tag">AoE</span>');
      const tip = sk.desc + (sk.specialties && sk.specialties.length ? '\n' + sk.specialties.map(sp=>'Lv.'+sp.level+': '+sp.text).join('\n') : '');
      let opts = '';
      for(let i=1;i<=20;i++) opts += '<option value="'+i+'"'+(i===lv?' selected':'')+'>Lv.'+i+'</option>';
      const usageMap = ((r.customSim && r.customSim.macroSetup && r.customSim.macroSetup.skillUsage) || {});
      const usage = usageMap[sk.name] || 'macro';
      const usagePill = (on && cat !== 'Passive' && sk.name === lmbName) ? '<span class="usagepill lmb" title="Perma-bound to left click">LMB Auto-Attack</span>' : (on && cat !== 'Passive') ? '<button type="button" class="usagepill '+(usage==='manual'?'manual':(usage==='unassigned'?'pool':'macro'))+'" data-usage-skill="'+esc(sk.name)+'" title="Click to move between a Macro key, a Manual key, and Unassigned">'+(usage==='manual'?'Manual Key':(usage==='unassigned'?'Unassigned':'Macro Key'))+'</button>' : '';
      let opts2 = '';
      const topLv = Math.max(20, lv, 40);
      for(let i=1;i<=topLv;i++) opts2 += '<option value="'+i+'"'+(i===lv?' selected':'')+'>Lv.'+i+'</option>';
      opts = opts2;
      return '<div class="tc-row '+(on?'':'off')+'" title="'+esc(tip)+'">'
        + '<label><input type="checkbox" class="tc-chk" data-tc-cat="'+cat+'" data-tc-skill="'+esc(sk.name)+'"'+(on?' checked':'')+'><span class="tcnm">'+esc(sk.name)+'</span></label>'
        + usagePill
        + '<span class="tc-tags">'+metaChips.slice(0,3).join('')+'</span>'
        + '<select class="tc-lv" data-tc-cat="'+cat+'" data-tc-skill="'+esc(sk.name)+'"'+(on?'':' disabled')+'>'+opts+'</select>'
        + '</div>';
    }).join('');
    return '<div class="tc-col"><h4><span>'+label+'</span><span>'+onCount+' slotted</span></h4>'+rows+'</div>';
  }).join('');

  html += '<details class="rfold" open><summary><span>Theorycraft Skill Builder (live recalculation)</span><span class="rchev"></span></summary><div class="rfold-body">'
    + '<div class="tc-grid">'+tcCols+'</div>'
    + '<div class="rot-note-foot">Season 2 client skill data ('+catalog.length+' skills for '+esc((d.snapshot&&d.snapshot.className)||r.classKey)+'). Uses a deterministic '+(r.simulatorConstants&&r.simulatorConstants.baseGcdSec||0.85)+'s base GCD estimate since client text does not include animation-cancel frames.</div>'
    + '</div></details>';

  return html;
}


function specSlotsFor(lv){ lv = Number(lv||0); return lv>=20?3:(lv>=12?2:(lv>=8?1:0)); }
function specPanelHtml(r, macroView){
  const isMeta = macroView === 'current';
  const catalog = r.skillCatalog || [];
  const catOf = {}; catalog.forEach(x=>{ catOf[x.name] = x; });
  const load = isMeta ? (r.currentLoadout || {}) : (state.rot.customLoadout || r.customLoadout || {});
  const picks = isMeta ? (r.currentSkillOptions || {}) : (state.rot.skillOptions || r.skillOptions || {});
  const metaPicks = r.currentSkillOptions || {};
  const names = Object.keys(picks).filter(n=>catOf[n] && (catOf[n].specialties||[]).length);
  if(!names.length) return '';
  let sel = state.rot.specSkill && names.includes(state.rot.specSkill) ? state.rot.specSkill : names[0];
  const lvOf = (n)=> (load.Active && load.Active[n] != null) ? Number(load.Active[n]) : 1;
  const chips = names.map(n=>{
    const pk = picks[n] || [];
    const slots = specSlotsFor(lvOf(n));
    return '<button type="button" class="spchip'+(n===sel?' on':'')+'" data-spec-skill="'+esc(n)+'" title="'+esc(n)+' · Lv. '+lvOf(n)+'">'+esc(n)+' <small>'+pk.length+'/'+slots+'</small></button>';
  }).join('');
  const sk = catOf[sel];
  const lv = lvOf(sel);
  const slots = specSlotsFor(lv);
  const cur = picks[sel] || [];
  const meta = metaPicks[sel] || [];
  const opts = (sk.specialties||[]).map((sp, i)=>{
    const idx = i+1;
    const unlocked = Number(sp.level||0) <= lv;
    const on = cur.includes(idx);
    const isMetaPick = !isMeta && meta.includes(idx) !== cur.includes(idx);
    return '<button type="button" class="spopt'+(on?' on':'')+(unlocked?'':' locked')+(isMetaPick?' meta':'')+'" '+(isMeta||!unlocked?'disabled':'')+' data-spec-toggle="'+idx+'" data-spec-owner="'+esc(sel)+'" title="'+esc(sp.text)+(unlocked?'':' · unlocks at Lv. '+sp.level)+(isMetaPick?' · differs from Current':'')+'"><i>'+idx+'</i><span>'+esc(sp.text)+'</span><small>Lv.'+sp.level+'</small></button>';
  }).join('');
  const src = r.skillOptionsSource === 'notmeter' ? 'from NotMeter' : (r.skillOptionsSource === 'saved' ? 'saved' : (r.skillOptionsSource === 'custom' ? 'your picks' : 'suggested'));
  return '<div class="specpanel"><div class="mline-hd"><b>Skill Options (Specializations)</b><span>Active skills equip up to 3 of 5 options &middot; slots at Lv. 8 / 12 / 20'+(isMeta?'':' &middot; '+src)+(isMeta?'':' &middot; <i class="spmeta"></i> differs from Current')+(r.ccImmune?' &middot; CC-Immune Boss: CC options do nothing here':'')+'</span></div>'
    + '<div class="spchips">'+chips+'</div>'
    + '<div class="spopts"><span class="spname">'+esc(sel)+' <small>Lv. '+lv+' &middot; '+cur.length+'/'+slots+' slots</small></span>'+opts+'</div></div>';
}
function persistRotLocal(){
  try{
    if(!state.rot.charKey) return;
    localStorage.setItem('aion2rot:'+state.rot.charKey, JSON.stringify({macroLayout: state.rot.macroLayout, rotationOrder: state.rot.rotationOrder, qbSig: state.rot.qbSig, skillOptions: state.rot.skillOptions, durationSec: state.rot.durationSec}));
  }catch(e){}
}

function bindRotations(){
  const pane = $('#rotPane'); if(!pane) return;
  pane.querySelectorAll('[data-rot-fp]').forEach(el=>el.onclick = ()=>loadRotationSim({fightProfile: el.dataset.rotFp}));
  pane.querySelectorAll('[data-rot-view]').forEach(el=>el.onclick = ()=>{
    state.rot.macroView = el.dataset.rotView === 'current' ? 'current' : 'change';
    pane.innerHTML = renderRotations(state.data);
    bindRotations();
  });
  const bQb = $('#btnRotQuickBar');
  if(bQb) bQb.onclick = ()=>{ state.rot.macroView = 'change'; state.rot.holdLmbRmb = true; loadRotationSim({resetToProfile:true, customLoadout:null}); };
  const bCur = $('#btnRotCurrent');
  const resetToCurrent = ()=>{ state.rot.macroView = 'change'; state.rot.holdLmbRmb = true; state.rot.macroDelayMs = 10; state.rot.optResult = null; loadRotationSim({resetToProfile:true, customLoadout:null}); };
  if(bCur) bCur.onclick = resetToCurrent;
  const bResetGrid = $('#btnRotResetGrid');
  if(bResetGrid) bResetGrid.onclick = resetToCurrent;
  const bSave = $('#btnRotSavePreset');
  if(bSave) bSave.onclick = ()=>saveTheorycraftPreset();

  pane.querySelectorAll('[data-load-preset]').forEach(el=>el.onclick = (e)=>{
    if(e.target && e.target.dataset && e.target.dataset.delPreset) return;
    const pname = el.dataset.loadPreset;
    const p = ((state.rot.data && state.rot.data.presets) || []).find(x=>x.name===pname);
    if(p){
      if(typeof p.holdLmbRmb === 'boolean') state.rot.holdLmbRmb = p.holdLmbRmb;
      if(p.macroDelayMs) state.rot.macroDelayMs = p.macroDelayMs;
      state.rot.macroLayout = p.macroLayout ? JSON.parse(JSON.stringify(p.macroLayout)) : null;
      state.rot.skillOptions = p.skillOptions ? JSON.parse(JSON.stringify(p.skillOptions)) : null;
      if(p.durationSec) state.rot.durationSec = p.durationSec;
      persistRotLocal();
      loadRotationSim({fightProfile: p.fightProfile || state.rot.fightProfile, customLoadout: JSON.parse(JSON.stringify(p.loadout))});
    }
  });
  pane.querySelectorAll('[data-del-preset]').forEach(el=>el.onclick = (e)=>{
    e.stopPropagation();
    deleteTheorycraftPreset(el.dataset.delPreset);
  });



  const setDur = (v)=>{ v = Math.round(Number(v)); if(!isFinite(v)) return; v = Math.max(5, Math.min(600, v)); state.rot.durationSec = v; state.rot.optResult = null; persistRotLocal(); loadRotationSim(); };
  pane.querySelectorAll('[data-dur]').forEach(el=>el.onclick = ()=>setDur(el.dataset.dur));
  const durIn = $('#durCustom');
  if(durIn) durIn.onchange = ()=>setDur(durIn.value);
  const bOpt = $('#btnRotOptimize');
  if(bOpt) bOpt.onclick = async ()=>{
    const d = state.data; if(!d) return;
    const s = d.snapshot || {};
    state.rot.optRunning = true; bOpt.disabled = true; bOpt.textContent = 'Searching…';
    const body = {region:s.region, serverId:s.serverId, name:s.name, classKey: state.rot.classKey, fightProfile: state.rot.fightProfile, goals: state.goals,
      holdLmbRmb: state.rot.holdLmbRmb !== false, macroDelayMs: state.rot.macroDelayMs || 10};
    if(state.rot.durationSec) body.durationSec = state.rot.durationSec;
    if(state.rot.macroLayout) body.macroLayout = state.rot.macroLayout;
    if(state.rot.customLoadout) body.customLoadout = state.rot.customLoadout;
    if(state.rot.skillOptions) body.skillOptions = state.rot.skillOptions;
    if(state.rot.rotationOrder) body.rotationOrder = state.rot.rotationOrder;
    try{ state.rot.optResult = await api('/api/rotation-optimize', {method:'POST', headers:JSONH, body:JSON.stringify(body)}); }
    catch(e){ toast('Optimizer error: '+e.message, true); }
    state.rot.optRunning = false;
    const pn = $('#rotPane'); if(pn){ pn.innerHTML = renderRotations(d); bindRotations(); }
  };
  const bApply = $('#btnOptApply');
  if(bApply) bApply.onclick = ()=>{
    const o = state.rot.optResult; if(!o || !o.layout) return;
    state.rot.macroLayout = JSON.parse(JSON.stringify(o.layout));
    if(o.specialties) state.rot.skillOptions = JSON.parse(JSON.stringify(o.specialties));
    if(o.rotationOrder && o.rotationOrder.length) state.rot.rotationOrder = JSON.parse(JSON.stringify(o.rotationOrder));
    state.rot.macroView = 'change';
    persistRotLocal();
    loadRotationSim({customLoadout: o.optimalLoadout ? JSON.parse(JSON.stringify(o.optimalLoadout)) : state.rot.customLoadout});
  };
  const bClose = $('#btnOptClose');
  if(bClose) bClose.onclick = ()=>{ state.rot.optResult = null; const pn = $('#rotPane'); if(pn){ pn.innerHTML = renderRotations(state.data); bindRotations(); } };
  pane.querySelectorAll('[data-spec-skill]').forEach(el=>el.onclick = ()=>{ state.rot.specSkill = el.dataset.specSkill; const pn = $('#rotPane'); pn.innerHTML = renderRotations(state.data); bindRotations(); });
  pane.querySelectorAll('[data-spec-open]').forEach(el=>el.addEventListener('click', ()=>{
    const n = el.dataset.specOpen;
    const picks = state.rot.skillOptions || {};
    if(!(n in picks)) return;
    state.rot.specSkill = n;
    const pn = $('#rotPane'); pn.innerHTML = renderRotations(state.data); bindRotations();
  }));
  pane.querySelectorAll('[data-spec-toggle]').forEach(el=>el.onclick = ()=>{
    if(el.disabled) return;
    const n = el.dataset.specOwner, idx = Number(el.dataset.specToggle);
    const opts = JSON.parse(JSON.stringify(state.rot.skillOptions || (state.rot.data && state.rot.data.skillOptions) || {}));
    const cur = (opts[n] || []).slice();
    const load = state.rot.customLoadout || {};
    const lv = (load.Active && load.Active[n] != null) ? Number(load.Active[n]) : 20;
    const slots = specSlotsFor(lv);
    const at = cur.indexOf(idx);
    if(at >= 0) cur.splice(at, 1);
    else { if(cur.length >= slots) cur.shift(); cur.push(idx); }
    opts[n] = cur.sort((a,b)=>a-b);
    state.rot.skillOptions = opts;
    state.rot.specSkill = n;
    state.rot.optResult = null;
    persistRotLocal();
    loadRotationSim({customLoadout: state.rot.customLoadout});
  });
  const weave = $('#holdLmbRmb');
  if(weave) weave.onchange = ()=>{ state.rot.holdLmbRmb = weave.checked; loadRotationSim(); };
  pane.querySelectorAll('[data-macro-delay]').forEach(el=>el.onclick = ()=>{ state.rot.macroDelayMs = Number(el.dataset.macroDelay); loadRotationSim(); });
  pane.querySelectorAll('[data-macro-view]').forEach(el=>el.onclick = ()=>{
    state.rot.macroView = el.dataset.macroView;
    pane.innerHTML = renderRotations(state.data);
    bindRotations();
  });
  pane.querySelectorAll('[data-usage-skill]').forEach(el=>el.onclick = (e)=>{ e.preventDefault(); toggleSkillUsage(el.dataset.usageSkill); });

  const commitLayout = (layout)=>{ state.rot.macroLayout = layout; state.rot.macroView = 'change'; persistRotLocal(); loadRotationSim({customLoadout: state.rot.customLoadout}); };
  const commitRotOrder = (ord)=>{ state.rot.rotationOrder = ord; state.rot.optResult = null; persistRotLocal(); loadRotationSim({customLoadout: state.rot.customLoadout}); };
  const getCurRotOrder = ()=>{
    const s = state.rot.data && state.rot.data.customSim && state.rot.data.customSim.macroSetup;
    return ((s && s.rotationOrder) || state.rot.rotationOrder || []).map(x=>({skill:x.skill, timing:x.timing}));
  };
  pane.querySelectorAll('[data-rord-timing]').forEach(el=>el.onchange = ()=>{
    const ord = getCurRotOrder();
    const hit = ord.find(x=>x.skill===el.dataset.rordTiming);
    if(hit){ hit.timing = el.value; commitRotOrder(ord); }
  });
  pane.querySelectorAll('[data-rord-up]').forEach(el=>el.onclick = ()=>{
    const i = Number(el.dataset.rordUp); const ord = getCurRotOrder();
    if(i > 0 && i < ord.length){ const [m] = ord.splice(i,1); ord.splice(i-1,0,m); commitRotOrder(ord); }
  });
  pane.querySelectorAll('[data-rord-dn]').forEach(el=>el.onclick = ()=>{
    const i = Number(el.dataset.rordDn); const ord = getCurRotOrder();
    if(i >= 0 && i < ord.length - 1){ const [m] = ord.splice(i,1); ord.splice(i+1,0,m); commitRotOrder(ord); }
  });
  let dragRord = null;
  pane.querySelectorAll('.rord-item.rord-drag').forEach(el=>{
    el.addEventListener('dragstart', ev=>{ dragRord = Number(el.dataset.rordIdx); ev.dataTransfer.setData('text/plain','rord:'+dragRord); ev.dataTransfer.effectAllowed='move'; el.classList.add('dragging'); });
    el.addEventListener('dragend', ()=>{ dragRord = null; el.classList.remove('dragging'); });
    el.addEventListener('dragover', ev=>{ if(dragRord !== null){ ev.preventDefault(); el.classList.add('over'); } });
    el.addEventListener('dragleave', ()=>el.classList.remove('over'));
    el.addEventListener('drop', ev=>{
      if(dragRord === null) return;
      ev.preventDefault(); ev.stopPropagation(); el.classList.remove('over');
      const to = Number(el.dataset.rordIdx); const from = dragRord; dragRord = null;
      if(from === to || isNaN(to)) return;
      const ord = getCurRotOrder();
      const [m] = ord.splice(from, 1); ord.splice(to, 0, m);
      commitRotOrder(ord);
    });
  });
  pane.querySelectorAll('[data-seq-add]').forEach(el=>el.onclick = ()=>{
    const layout = currentMacroLayout();
    const k = el.dataset.seqAdd;
    if(!layout.macroKeys.includes(k)) layout.macroKeys.push(k);
    commitLayout(layout);
  });
  pane.querySelectorAll('[data-seq-remove]').forEach(el=>el.onclick = (e)=>{
    e.stopPropagation();
    const layout = currentMacroLayout();
    layout.macroKeys.splice(Number(el.dataset.seqRemove), 1);
    commitLayout(layout);
  });
  let dragSkill = null;
  let dragSeq = null;
  pane.querySelectorAll('.seqchip.seqdrag').forEach(el=>{
    el.addEventListener('dragstart', ev=>{ dragSeq = Number(el.dataset.seqIdx); dragSkill = null; ev.dataTransfer.setData('text/plain', 'seq:'+dragSeq); ev.dataTransfer.effectAllowed='move'; el.classList.add('dragging'); });
    el.addEventListener('dragend', ()=>{ dragSeq = null; el.classList.remove('dragging'); });
  });
  pane.querySelectorAll('.seqchip').forEach(el=>{
    el.addEventListener('dragover', ev=>{ if(dragSeq !== null) ev.preventDefault(); });
    el.addEventListener('drop', ev=>{
      if(dragSeq === null) return;
      ev.preventDefault(); ev.stopPropagation();
      const to = Number(el.dataset.seqIdx);
      const from = dragSeq; dragSeq = null;
      if(from === to || isNaN(to)) return;
      const layout = currentMacroLayout();
      const moved = layout.macroKeys.splice(from, 1)[0];
      layout.macroKeys.splice(to, 0, moved);
      commitLayout(layout);
    });
  });
  pane.querySelectorAll('.mchip.drag').forEach(el=>{
    el.addEventListener('dragstart', ev=>{
      dragSkill = el.dataset.skill;
      dragSeq = null;
      ev.dataTransfer.setData('text/plain', dragSkill);
      ev.dataTransfer.effectAllowed = 'move';
      el.classList.add('dragging');
    });
    el.addEventListener('dragend', ()=>{ dragSkill = null; el.classList.remove('dragging'); });
  });
  pane.querySelectorAll('.dropzone').forEach(zone=>{
    zone.addEventListener('dragover', ev=>{ ev.preventDefault(); zone.classList.add('over'); });
    zone.addEventListener('dragleave', ()=>zone.classList.remove('over'));
    zone.addEventListener('drop', ev=>{
      ev.preventDefault();
      ev.stopPropagation();
      zone.classList.remove('over');
      if(dragSeq !== null) return;
      const skill = dragSkill || ev.dataTransfer.getData('text/plain');
      if(!skill || skill.indexOf('seq:') === 0) return;
      let targetIndex = null;
      let targetZone;
      if(zone.dataset.drop === 'unassigned') targetZone = 'unassigned';
      else if(zone.dataset.drop === 'key'){
        targetZone = 'key:' + zone.dataset.key;
        if(zone.dataset.idx != null) targetIndex = Number(zone.dataset.idx);
        else {
          const slotEl = ev.target.closest ? ev.target.closest('.kslot') : null;
          if(slotEl && slotEl.dataset.idx != null) targetIndex = Number(slotEl.dataset.idx);
        }
      } else return;
      applyMacroDrop(skill, targetZone, targetIndex);
    });
  });

  pane.querySelectorAll('.tc-chk').forEach(el=>el.onchange = ()=>{
    const cat = el.dataset.tcCat, sk = el.dataset.tcSkill;
    if(!state.rot.customLoadout) state.rot.customLoadout = {Active:{}, Passive:{}, Dp:{}};
    if(!state.rot.customLoadout[cat]) state.rot.customLoadout[cat] = {};
    if(el.checked){
      const sel = pane.querySelector('.tc-lv[data-tc-cat="'+cat+'"][data-tc-skill="'+CSS.escape(sk)+'"]');
      state.rot.customLoadout[cat][sk] = sel ? Number(sel.value) : (cat==='Dp'?15:12);
    }else{
      delete state.rot.customLoadout[cat][sk];
    }
    loadRotationSim({customLoadout: state.rot.customLoadout});
  });
  pane.querySelectorAll('.tc-lv').forEach(el=>el.onchange = ()=>{
    const cat = el.dataset.tcCat, sk = el.dataset.tcSkill;
    if(!state.rot.customLoadout) state.rot.customLoadout = {Active:{}, Passive:{}, Dp:{}};
    if(!state.rot.customLoadout[cat]) state.rot.customLoadout[cat] = {};
    state.rot.customLoadout[cat][sk] = Number(el.value);
    loadRotationSim({customLoadout: state.rot.customLoadout});
  });
}


function renderSimStats(cs){
  if(!cs) return '';
  const bits = [];
  if(cs.attack) bits.push('ATK '+Math.round(cs.attack).toLocaleString());
  bits.push('Combat Spd +'+(cs.combatSpeedPct||0)+'%');
  bits.push('CDR '+(cs.cooldownReductionPct||0)+'%');
  bits.push('Crit '+(cs.critChancePct||0)+'%');
  if(cs.critDamageBoostPct) bits.push('Crit Dmg +'+cs.critDamageBoostPct+'%');
  bits.push('PvE Dmg +'+(cs.pveDamageBoostPct||0)+'%');
  if(cs.pvpDamageBoostPct) bits.push('PvP Dmg +'+cs.pvpDamageBoostPct+'%');
  bits.push('Multi-Hit '+(cs.multiHitPct||0)+'%');
  return '<div class="simstats" title="'+esc(cs.source||'')+'"><span>Sim Stats Used</span>'+bits.map(b=>'<b>'+esc(b)+'</b>').join('<i>·</i>')+'</div>';
}

function layoutFromSetup(setup){
  const keys = {};
  (setup.keys || []).forEach(k=>{ keys[k.key] = (k.skills || []).slice(); });
  return {keys, macroKeys: (setup.macroKeys || []).slice(), unassigned: (setup.unassigned || []).slice(), rmbIsMacro: setup.rmbIsMacro !== false};
}
function currentMacroLayout(){
  if(state.rot.macroLayout && state.rot.macroLayout.keys) return JSON.parse(JSON.stringify(state.rot.macroLayout));
  const setup = state.rot.data && state.rot.data.customSim && state.rot.data.customSim.macroSetup;
  if(setup && setup.keys) return layoutFromSetup(setup);
  return {keys:{}, macroKeys:[], unassigned:[], rmbIsMacro:true};
}
function removeFromLayout(layout, name){
  Object.keys(layout.keys).forEach(k=>{ layout.keys[k] = layout.keys[k].filter(n=>n!==name); });
  layout.unassigned = (layout.unassigned||[]).filter(n=>n!==name);
}
function findInLayout(layout, name){
  for(const k of Object.keys(layout.keys)){ const i = layout.keys[k].indexOf(name); if(i>=0) return {key:k, idx:i}; }
  return null;
}
function applyMacroDrop(skill, targetZone, targetIndex){
  const layout = currentMacroLayout();
  layout.unassigned = layout.unassigned || [];
  const src = findInLayout(layout, skill);
  const inPool = layout.unassigned.includes(skill);
  if(!src && !inPool) return;
  if(targetZone === 'unassigned'){
    if(inPool) return;
    removeFromLayout(layout, skill);
    layout.unassigned.push(skill);
  } else if(targetZone.indexOf('key:') === 0){
    const tk = targetZone.slice(4);
    if(!layout.keys[tk]) layout.keys[tk] = [];
    const col = layout.keys[tk];
    const sameKey = src && src.key === tk;
    let at = (targetIndex!=null && targetIndex>=0) ? targetIndex : col.length;
    if(sameKey){
      const from = src.idx;
      col.splice(from, 1);
      if(from < at) at -= 1;
      at = Math.max(0, Math.min(col.length, at));
      col.splice(at, 0, skill);
    } else if(col.length >= 4){
      // full chain: swap with the slot under the cursor (or the last slot)
      const si = (targetIndex!=null && targetIndex>=0 && targetIndex < col.length) ? targetIndex : col.length-1;
      const other = col[si];
      col[si] = skill;
      if(src){ layout.keys[src.key].splice(src.idx, 1); if(other) layout.keys[src.key].push(other); }
      else { layout.unassigned = layout.unassigned.filter(n=>n!==skill); if(other) layout.unassigned.push(other); }
    } else {
      if(src) layout.keys[src.key].splice(src.idx, 1);
      else layout.unassigned = layout.unassigned.filter(n=>n!==skill);
      at = Math.max(0, Math.min(col.length, at));
      col.splice(at, 0, skill);
    }
  }
  state.rot.macroLayout = layout;
  state.rot.macroView = 'change';
  persistRotLocal();
  loadRotationSim({customLoadout: state.rot.customLoadout});
}
function toggleSkillUsage(skill){
  const layout = currentMacroLayout();
  layout.unassigned = layout.unassigned || [];
  const src = findInLayout(layout, skill);
  const keyOf = src ? src.key : null;
  const inMacro = keyOf && layout.macroKeys.includes(keyOf);
  removeFromLayout(layout, skill);
  const ids = Object.keys(layout.keys);
  const place = (candidates)=>{
    for(const k of candidates){ if((layout.keys[k]||[]).length < 4){ layout.keys[k].push(skill); return k; } }
    return null;
  };
  if(!src){
    // unassigned -> first macro key with room
    if(!place(layout.macroKeys)) layout.unassigned.push(skill);
  } else if(inMacro){
    // macro key -> first manual key with room (prefer empty manual key)
    const manualIds = ids.filter(k=>!layout.macroKeys.includes(k));
    const empty = manualIds.find(k=>!(layout.keys[k]||[]).length);
    if(empty) layout.keys[empty].push(skill);
    else if(!place(manualIds)) layout.unassigned.push(skill);
  } else {
    layout.unassigned.push(skill);
  }
  state.rot.macroLayout = layout;
  persistRotLocal();
  loadRotationSim({customLoadout: state.rot.customLoadout});
}
