const $ = (s, r=document) => r.querySelector(s);
const state = { data:null, goals:[], tab:'roadmap', current:null };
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
    state.data = d; state.goals = d.goals || [];
    state.current = {region:d.snapshot.region, serverId:d.snapshot.serverId, name:d.snapshot.name, characterId:who.characterId || d.snapshot.characterId};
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
    render();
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
  const cur = Number(s.level)||1;
  const top = Math.max(20, cur, Number(s.autoLevel)||0);
  let opts = '';
  for(let i=1;i<=top;i++) opts += '<option value="'+i+'"'+(i===cur?' selected':'')+'>'+i+'</option>';
  return '<select class="lvlsel'+(s.manualLevel?' manual':'')+'" data-cat="'+esc(s.category)+'" data-skill="'+esc(s.name)+'" title="'+(s.manualLevel?'Manually set (auto: Lv.'+esc(s.autoLevel)+')':'Auto-populated level')+'">'+opts+'</select>';
}

async function setSkillLevel(cat, skill, level){
  const s = state.data.snapshot;
  try{
    const d = await api('/api/skill-levels', {method:'POST', headers:JSONH, body:JSON.stringify({region:s.region, serverId:s.serverId, name:s.name, category:cat, skill, level:Number(level), goals:state.goals})});
    d.progress = state.data.progress; d.firstSync = state.data.firstSync;
    state.data = d; state.goals = d.goals || [];
    render();
  }catch(e){ toast(e.message, true); }
}

function renderSkills(d){
  const b = d.benchmark || {};
  const avg = Object.assign({}, b.activeSkills||{}, b.passiveSkills||{});
  const st = b.stigmaAvgLevels || {};
  const sk = d.snapshot.skills;
  const sel = d.activeSelection || {};
  const isActive = s => (s.active!=null ? !!s.active : (s.category==='Passive' ? (s.level||0)>0 : !!s.equipped));
  const row = (s, a)=>'<tr class="'+(isActive(s)?'':'inactive')+'"><td class="actcell"><input type="checkbox" class="actchk" data-cat="'+esc(s.category)+'" data-skill="'+esc(s.name)+'" aria-label="Active" title="Active in your PvE / PvP preset"'+(isActive(s)?' checked':'')+'></td><td>'+esc(s.name)+'</td><td class="num">'+lvlSelect(s)+'</td><td class="num">'+(a!=null?'Lv.'+a:'—')+'</td></tr>';
  const head = label=>'<tr><th class="actcell">Active</th><th>'+label+'</th><th class="num">Level</th><th class="num">Top avg</th></tr>';
  const h3 = (cat, label, list, style)=>'<h3'+(style?' style="'+style+'"':'')+' class="skhead"><span>'+label+' <small class="muted">'+list.filter(isActive).length+'/'+list.length+' active</small></span>'+(((sel[cat]||{}).customized || list.some(s=>s.manualLevel))?'<button class="resetlink" data-reset-cat="'+cat+'" title="Back to auto-populated levels and Preset 1 as exported">Reset</button>':'')+'</h3>';
  const stigL = sk.filter(s=>s.category==='Dp'), actL = sk.filter(s=>s.category==='Active'), pasL = sk.filter(s=>s.category==='Passive');
  const sm = d.stigmaMax || {checked:false, active:false};
  let stigBox;
  if(sm.needsReconfirm){
    stigBox = '<label class="stigmax warn"><input type="checkbox" id="allStigmasMaxed"><span><b>All Stigmas Maxed (Lv. 20)</b><span class="sub">A new Aion 2 stigma patch ('+esc(sm.currentPatch)+') arrived since you last confirmed (patch '+esc(sm.patch||'?')+'). Tick again to re-confirm.</span></span></label>';
  } else {
    stigBox = '<label class="stigmax"><input type="checkbox" id="allStigmasMaxed"'+(sm.active?' checked':'')+'><span><b>All Stigmas Maxed (Lv. 20)</b><span class="sub">'+(sm.active?'On — every stigma counts as Lv. 20 and stigma leveling steps are cleared. Stays on across refreshes, NotMeter imports and app updates until the next stigma patch.':'One click marks every stigma as Lv. 20 and clears stigma leveling steps. Saved to this character.')+'</span></span></label>';
  }
  return stigBox
  + '<div class="note" id="presetNote" style="margin-bottom:12px">⚠ PlayNC &amp; NotMeter only export Skill/Stigma Preset 1. If you use Preset 2 or 3 for PvE/PvP, check which skills, passives, and stigmas are active below (or use All Stigmas Maxed).</div>'
  + '<div class="grid2"><div class="panel">'+h3('Dp','Stigmas',stigL)+'<table>'+head('Stigma')+stigL.map(s=>row(s, st[s.name]?st[s.name].avgLv:null)).join('')+'</table></div>'
  + '<div class="panel">'+h3('Active','Active skills',actL)+'<table>'+head('Skill')+actL.map(s=>row(s, avg[s.name])).join('')+'</table>'
  + h3('Passive','Passive skills',pasL,'margin-top:14px')+'<table>'+head('Skill')+pasL.map(s=>row(s, avg[s.name])).join('')+'</table></div></div>';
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
  $('#welcome').style.display='none';
  const dash = $('#dash'); dash.style.display='block';
  const tabs = [['roadmap','Roadmap', d.roadmap.length],['gear','Gear & Stones', d.snapshot.gear.length],['stats','Stats & Priorities'],['skills','Skills & Stigmas'],['daev','Daevanion & Titles']];
  dash.innerHTML = renderImportBanner(d) + renderHero(d) + renderGates(d) + renderProgress(d) + renderGoals()
    + '<div class="tabs">' + tabs.map(t=>'<button class="tab '+(state.tab===t[0]?'on':'')+'" data-tab="'+t[0]+'">'+t[1]+(t[2]!=null?'<span class="cnt">'+t[2]+'</span>':'')+'</button>').join('') + '</div>'
    + '<div class="pane '+(state.tab==='roadmap'?'on':'')+'">'+renderRoadmap(d)+'</div>'
    + '<div class="pane '+(state.tab==='gear'?'on':'')+'">'+renderGear(d)+'</div>'
    + '<div class="pane '+(state.tab==='stats'?'on':'')+'">'+renderStats(d)+'</div>'
    + '<div class="pane '+(state.tab==='skills'?'on':'')+'">'+renderSkills(d)+'</div>'
    + '<div class="pane '+(state.tab==='daev'?'on':'')+'">'+renderDaev(d)+'</div>';
  $('#btnRefresh').onclick = ()=>analyze(state.current, {refresh:true, keepGoals:true});
  $('#btnExport').onclick = exportGuide;
  dash.querySelectorAll('.goal').forEach(el=>el.onclick = ()=>goalToggle(el.dataset.goal));
  dash.querySelectorAll('.tab').forEach(el=>el.onclick = ()=>{ state.tab = el.dataset.tab; render(); });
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
}

async function setStigmasMaxed(on){
  const s = state.data.snapshot;
  try{
    const d = await api('/api/stigmas-maxed', {method:'POST', headers:JSONH, body:JSON.stringify({region:s.region, serverId:s.serverId, name:s.name, allStigmasMaxed:on, goals:state.goals})});
    d.progress = state.data.progress; d.firstSync = state.data.firstSync;
    state.data = d; state.goals = d.goals || [];
    render();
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
    render(); window.scrollTo(0, y);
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

async function checkUpdates(manual){
  try{
    const u = await api('/api/update-check');
    if(u.currentVersion) $('#verPill').textContent = 'v'+u.currentVersion;
    if(u.updateAvailable){ showUpdateBanner(u); if(manual) toast('Update v'+u.latestVersion+' is available.'); }
    else if(manual) toast(u.offline ? 'Could not check for updates right now (offline?).' : 'You are on the latest version (v'+u.currentVersion+').');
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
fetch('/api/health').then(r=>r.json()).then(h=>{ if(h && h.version) $('#verPill').textContent = 'v'+h.version; }).catch(()=>{});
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
