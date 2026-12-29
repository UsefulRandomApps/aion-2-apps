/* === Aion 2 Min-Max Studio — Shared Theorycraft (TC) & Live Preview Engine (v1.5.0-beta.8) === */
(function(){
'use strict';

const STAT_DEFS = [
  { key:'attack', label:'Attack', unit:'', step:10, min:0, max:25000, csKey:'attack' },
  { key:'attack_increase_pct', label:'Attack Increase', unit:'%', step:0.5, min:0, max:200, csKey:'attackPct' },
  { key:'weapon_damage_boost_pct', label:'Weapon Damage Boost', unit:'%', step:0.5, min:0, max:200, csKey:'weaponDamageBoostPct' },
  { key:'damage_boost_pct', label:'Damage Boost', unit:'%', step:0.5, min:0, max:200, csKey:'damageBoostPct' },
  { key:'pve_damage_boost_pct', label:'PvE Damage Boost', unit:'%', step:0.5, min:0, max:200, csKey:'pveDamageBoostPct' },
  { key:'pvp_damage_boost_pct', label:'PvP Damage Boost', unit:'%', step:0.5, min:0, max:200, csKey:'pvpDamageBoostPct' },
  { key:'critical_hit', label:'Critical Hit', unit:'', step:20, min:0, max:10000, csKey:'critRating' },
  { key:'critical_damage_boost_pct', label:'Critical Damage Boost', unit:'%', step:1, min:0, max:300, csKey:'critDamageBoostPct' },
  { key:'double_chance_pct', label:'Double Chance', unit:'%', step:0.5, min:0, max:100, csKey:'doubleChancePct' },
  { key:'multi_hit_chance_pct', label:'Multi-Hit Chance', unit:'%', step:0.5, min:0, max:100, csKey:'multiHitPct' },
  { key:'perfect_chance_pct', label:'Perfect Chance', unit:'%', step:0.5, min:0, max:100, csKey:'perfectChancePct' },
  { key:'penetration', label:'Penetration', unit:'', step:20, min:0, max:5000, csKey:'penetration' },
  { key:'accuracy', label:'Accuracy', unit:'', step:20, min:0, max:8000, csKey:'accuracy' },
  { key:'combat_speed_pct', label:'Combat Speed', unit:'%', step:0.5, min:0, max:100, csKey:'combatSpeedPct' },
  { key:'cooldown_reduction_pct', label:'Cooldown Reduction', unit:'%', step:0.5, min:0, max:60, csKey:'cooldownReductionPct' },
  { key:'hp', label:'HP', unit:'', step:500, min:1000, max:300000, csKey:'hp' },
  { key:'defense', label:'Defense', unit:'', step:100, min:0, max:100000, csKey:'defense' },
  { key:'block', label:'Block', unit:'', step:50, min:0, max:20000, csKey:'block' },
  { key:'pve_tolerance_pct', label:'PvE Damage Tolerance', unit:'%', step:0.5, min:0, max:80, csKey:'pveTolerancePct' },
  { key:'pvp_tolerance_pct', label:'PvP Damage Tolerance', unit:'%', step:0.5, min:0, max:80, csKey:'pvpTolerancePct' },
];

const FALLBACK_STONES = {
  weapon: [
    {name:'Attack', key:'attack', typicalValue:30, isPct:false},
    {name:'Critical Hit', key:'critical_hit', typicalValue:40, isPct:false},
    {name:'Accuracy Bonus', key:'accuracy', typicalValue:40, isPct:false},
    {name:'HP', key:'hp', typicalValue:300, isPct:false},
    {name:'MP', key:'', typicalValue:150, isPct:false},
  ],
  armor: [
    {name:'HP', key:'hp', typicalValue:300, isPct:false},
    {name:'Defense', key:'defense', typicalValue:150, isPct:false},
    {name:'Block', key:'block', typicalValue:45, isPct:false},
    {name:'Evasion Bonus', key:'', typicalValue:45, isPct:false},
    {name:'Critical Hit Resist', key:'', typicalValue:45, isPct:false},
    {name:'Attack', key:'attack', typicalValue:30, isPct:false},
    {name:'Critical Hit', key:'critical_hit', typicalValue:40, isPct:false},
    {name:'MP', key:'', typicalValue:150, isPct:false},
  ],
  accessory: [
    {name:'Attack', key:'attack', typicalValue:30, isPct:false},
    {name:'Critical Hit', key:'critical_hit', typicalValue:40, isPct:false},
    {name:'Accuracy Bonus', key:'accuracy', typicalValue:40, isPct:false},
    {name:'HP', key:'hp', typicalValue:300, isPct:false},
    {name:'Defense', key:'defense', typicalValue:150, isPct:false},
    {name:'Critical Hit Resist', key:'', typicalValue:45, isPct:false},
    {name:'MP', key:'', typicalValue:150, isPct:false},
  ],
};

const NAME_TO_KEY = {
  'attack':'attack', 'attack bonus':'attack', 'attack increase':'attack_increase_pct',
  'weapon damage boost':'weapon_damage_boost_pct', 'damage boost':'damage_boost_pct',
  'pve damage boost':'pve_damage_boost_pct', 'pvp damage boost':'pvp_damage_boost_pct',
  'boss damage boost':'boss_damage_boost_pct', 'critical hit':'critical_hit',
  'critical damage boost':'critical_damage_boost_pct', 'double chance':'double_chance_pct',
  'multi-hit chance':'multi_hit_chance_pct', 'perfect chance':'perfect_chance_pct', 'perfect':'perfect_chance_pct',
  'penetration':'penetration', 'soul penetration':'penetration',
  'accuracy':'accuracy', 'accuracy bonus':'accuracy',
  'combat speed':'combat_speed_pct', 'cooldown reduction':'cooldown_reduction_pct',
  'front attack damage boost':'front_attack_dmg_boost_pct', 'back attack damage boost':'back_attack_dmg_boost_pct',
  'hp':'hp', 'max hp':'hp', 'defense':'defense', 'defense bonus':'defense', 'block':'block',
  'pve damage tolerance':'pve_tolerance_pct', 'pvp damage tolerance':'pvp_tolerance_pct',
};

const DAEV_NODE_AVG_DELTAS = { attack: 12, critical_hit: 8, hp: 120, defense: 45 };

function clone(x){ return x == null ? x : JSON.parse(JSON.stringify(x)); }
function clamp(v, lo, hi){ const n = Number(v); if(isNaN(n)) return lo; return Math.max(lo, Math.min(hi, n)); }
function parseStatVal(v){
  const s = String(v == null ? '' : v).trim();
  const m = s.match(/-?[0-9]+(?:.[0-9]+)?/);
  return { val: m ? parseFloat(m[0]) : 0, isPct: s.includes('%') };
}
function slotGroup(slot){
  if(slot === 'MainHand' || slot === 'SubHand') return 'weapon';
  if(['Helmet','Shoulder','Torso','Pants','Gloves','Boots','Cape','Belt','Wings'].includes(slot)) return 'armor';
  return 'accessory';
}
function normKey(name){
  const raw = String(name || '').replace(/([a-z])([A-Z])/g, '$1 $2').trim().toLowerCase();
  return NAME_TO_KEY[raw] || '';
}
function fmtSigned(v, dec=1, suffix=''){
  const n = Number(v) || 0;
  if(Math.abs(n) < 0.005) return '0' + (dec ? '.' + '0'.repeat(dec) : '') + suffix;
  return (n > 0 ? '+' : '') + n.toFixed(dec) + suffix;
}
function deltaCls(v){
  const n = Number(v) || 0;
  return n > 0.04 ? 'up' : (n < -0.04 ? 'down' : 'flat');
}

const StudioTC = {
  meta: null,
  _fastTimer: null,
  _refTimer: null,
  _fastCtrl: null,
  _refCtrl: null,
  _seq: 0,

  async ensureMeta(){
    if(this.meta) return this.meta;
    try {
      this.meta = await api('/api/sim/meta');
    } catch(e){
      this.meta = { bosses: [], gearStatCatalog: [], manastonesByGroup: FALLBACK_STONES, theostones: [], consumables: [] };
    }
    return this.meta;
  },

  init(d){
    if(!d || !d.snapshot) return;
    const s = d.snapshot;
    const ck = [s.region, s.serverId, s.name, s.className].join('|');
    if(!state.live){
      state.live = {
        targetId: 'cradle_hard',
        durationSec: 120,
        partyBuffs: false,
        consumables: null, // null => backend defaults
        position: 'back',
        incomingPressure: 'normal',
        enablePassives: true,
        openExps: { skills: true },
        drawerOpen: false,
        collapsed: false,
        status: 'idle',
        data: null,
        error: null,
      };
    }
    if(state.tc && state.tc.charKey === ck){
      return;
    }
    state.live.data = null;
    state.live.status = 'idle';
    state.live.error = null;
    state.live.consumables = null;
    this._buildFreshTC(d, ck);
  },

  _buildFreshTC(d, ck){
    const s = d.snapshot;
    const gearBase = {};
    const gearTc = {};
    (s.gear || []).forEach(g => {
      const subLines = (g.subStats || []).map(st => {
        const p = parseStatVal(st.value);
        return { name: st.name || '', key: normKey(st.name), value: p.val, isPct: p.isPct };
      });
      const stones = (g.stones || []).map(st => {
        const p = parseStatVal(st.value);
        return { name: st.name || 'Empty slot', value: p.val, isPct: p.isPct };
      });
      const nSlots = Math.max(stones.length, Number(g.stoneSlots || 0));
      while(stones.length < nSlots) stones.push({ name: 'Empty slot', value: 0, isPct: false });
      const theo = (g.theostones && g.theostones[0] && g.theostones[0].name) || 'None';
      const entry = {
        slot: g.slot,
        slotLabel: g.slotLabel || g.slot,
        itemName: g.name || g.slotLabel || g.slot,
        enchant: Number(g.enchant || 0),
        maxEnchant: Number(g.maxEnchant || 20),
        soulRate: Number(g.soulRate || 0),
        subLines,
        stones,
        theostone: theo,
      };
      gearBase[g.slot] = clone(entry);
      gearTc[g.slot] = clone(entry);
    });

    const skillsBase = { Active:{}, Passive:{}, Dp:{} };
    (s.skills || []).forEach(sk => {
      if(sk.category in skillsBase) skillsBase[sk.category][sk.name] = Number(sk.level || 1);
    });
    const specsBase = {};
    const qbSpecs = (s.quickBar && s.quickBar.specialties) || {};
    const ovSpecs = (d.skillOptions) || {};
    Object.keys(skillsBase.Active).forEach(nm => {
      const src = ovSpecs[nm] || qbSpecs[nm] || [];
      specsBase[nm] = Array.isArray(src) ? src.map(Number) : [];
    });

    const daevBase = {};
    const daevTc = {};
    const daevCountBase = {};
    const daevCountTc = {};
    ((d.daevCompare && d.daevCompare.boards) || []).forEach(b => {
      daevBase[b.name] = {};
      daevTc[b.name] = {};
      daevCountBase[b.name] = Number(b.open || 0);
      daevCountTc[b.name] = Number(b.open || 0);
      (b.nodes || []).forEach((n, idx) => {
        const nid = String(n.id != null ? n.id : (n.row + ':' + n.col + ':' + idx));
        daevBase[b.name][nid] = !!n.open;
        daevTc[b.name][nid] = !!n.open;
      });
    });

    state.tc = {
      charKey: ck,
      gearBase,
      gear: gearTc,
      statDeltas: {},
      skillsBase: clone(skillsBase),
      skills: clone(skillsBase),
      specsBase: clone(specsBase),
      specs: clone(specsBase),
      layoutBase: null,
      layout: null,
      combat: { holdLmbRmb: true, macroDelayMs: 10, useSpaceCcBreak: true, reactionMs: 250 },
      daevBase,
      daev: daevTc,
      daevCountBase,
      daevCount: daevCountTc,
    };
  },

  syncLayoutFromLive(res){
    if(!state.tc || !res) return;
    if(!state.tc._syncedLoadout && res.currentLoadout){
      state.tc._syncedLoadout = true;
      ['Active','Passive','Dp'].forEach(cat => {
        const srv = res.currentLoadout[cat] || {};
        if(Object.keys(srv).length){
          state.tc.skillsBase[cat] = clone(srv);
          state.tc.skills[cat] = clone(srv);
        }
      });
    }
    if(!state.tc.layoutBase && res.currentLayout){
      state.tc.layoutBase = clone(res.currentLayout);
      if(!state.tc.layout) state.tc.layout = clone(res.currentLayout);
    }
    if(res.currentSpecs){
      Object.entries(res.currentSpecs).forEach(([k, v]) => {
        if(!(k in state.tc.specsBase) || !state.tc.specsBase[k].length){
          state.tc.specsBase[k] = clone(v);
          if(!(k in state.tc.specs) || !state.tc.specs[k].length){
            state.tc.specs[k] = clone(v);
          }
        }
      });
    }
  },

  isSlotDirty(slot){
    if(!state.tc || !state.tc.gearBase[slot]) return false;
    return JSON.stringify(state.tc.gearBase[slot]) !== JSON.stringify(state.tc.gear[slot]);
  },

  isSkillDirty(cat, name){
    if(!state.tc) return false;
    const lb = (state.tc.skillsBase[cat] || {})[name];
    const lt = (state.tc.skills[cat] || {})[name];
    if(Number(lb || 0) !== Number(lt || 0)) return true;
    if(cat === 'Active'){
      const sb = (state.tc.specsBase[name] || []).slice().sort().join(',');
      const st = (state.tc.specs[name] || []).slice().sort().join(',');
      if(sb !== st) return true;
    }
    return false;
  },

  isBoardDirty(boardName){
    if(!state.tc) return false;
    if(Number(state.tc.daevCountBase[boardName] || 0) !== Number(state.tc.daevCount[boardName] || 0)) return true;
    return JSON.stringify(state.tc.daevBase[boardName] || {}) !== JSON.stringify(state.tc.daev[boardName] || {});
  },

  isLayoutDirty(){
    if(!state.tc || !state.tc.layoutBase || !state.tc.layout) return false;
    return JSON.stringify(state.tc.layoutBase) !== JSON.stringify(state.tc.layout);
  },

  countDirty(){
    if(!state.tc) return 0;
    let c = 0;
    Object.keys(state.tc.gear).forEach(sl => { if(this.isSlotDirty(sl)) c++; });
    Object.values(state.tc.statDeltas).forEach(v => { if(Math.abs(Number(v) || 0) > 1e-6) c++; });
    ['Active','Passive','Dp'].forEach(cat => {
      Object.keys(state.tc.skills[cat] || {}).forEach(nm => { if(this.isSkillDirty(cat, nm)) c++; });
    });
    Object.keys(state.tc.daev || {}).forEach(bn => { if(this.isBoardDirty(bn)) c++; });
    if(this.isLayoutDirty()) c++;
    return c;
  },

  resetAll(){
    if(!state.data) return;
    this._buildFreshTC(state.data, state.tc.charKey);
    render();
    this.scheduleLive(true);
    toast('Theorycraft reset to Current');
  },

  resetSlot(slot){
    if(!state.tc || !state.tc.gearBase[slot]) return;
    state.tc.gear[slot] = clone(state.tc.gearBase[slot]);
    render();
    this.scheduleLive();
  },

  resetStat(key){
    if(!state.tc) return;
    delete state.tc.statDeltas[key];
    render();
    this.scheduleLive();
  },

  resetSkill(cat, name){
    if(!state.tc) return;
    if(state.tc.skillsBase[cat] && name in state.tc.skillsBase[cat]){
      state.tc.skills[cat][name] = state.tc.skillsBase[cat][name];
    }
    if(cat === 'Active' && name in state.tc.specsBase){
      state.tc.specs[name] = clone(state.tc.specsBase[name]);
    }
    render();
    this.scheduleLive();
  },

  resetBoard(boardName){
    if(!state.tc) return;
    state.tc.daev[boardName] = clone(state.tc.daevBase[boardName] || {});
    state.tc.daevCount[boardName] = state.tc.daevCountBase[boardName] || 0;
    render();
    this.scheduleLive();
  },

  resetLayout(){
    if(!state.tc || !state.tc.layoutBase) return;
    state.tc.layout = clone(state.tc.layoutBase);
    state.tc.combat = { holdLmbRmb: true, macroDelayMs: 10, useSpaceCcBreak: true, reactionMs: 250 };
    render();
    this.scheduleLive();
  },

  _computeDaevStatDeltas(){
    const out = {};
    const d = state.data;
    if(!d || !d.daevCompare || !state.tc) return out;
    const boards = d.daevCompare.boards || [];
    boards.forEach(b => {
      const nodes = b.nodes || [];
      if(nodes.length){
        const baseMap = state.tc.daevBase[b.name] || {};
        const tcMap = state.tc.daev[b.name] || {};
        nodes.forEach((n, idx) => {
          const nid = String(n.id != null ? n.id : (n.row + ':' + n.col + ':' + idx));
          const was = !!baseMap[nid];
          const now = !!tcMap[nid];
          if(was === now) return;
          const sign = now ? 1 : -1;
          (n.effects || []).forEach(e => {
            const k = normKey(e.name);
            if(k && typeof e.value === 'number'){
              out[k] = (out[k] || 0) + sign * e.value;
            }
          });
        });
      } else {
        const diff = Number(state.tc.daevCount[b.name] || 0) - Number(state.tc.daevCountBase[b.name] || 0);
        if(diff !== 0){
          Object.entries(DAEV_NODE_AVG_DELTAS).forEach(([k, v]) => {
            out[k] = (out[k] || 0) + diff * v;
          });
        }
      }
    });
    return out;
  },

  _buildGearSlotsPayload(){
    if(!state.tc) return null;
    const dirtySlots = Object.keys(state.tc.gear).filter(sl => this.isSlotDirty(sl));
    if(!dirtySlots.length) return null;
    const PCT_KEYS = new Set([
      'weapon_damage_boost_pct','damage_boost_pct','pve_damage_boost_pct',
      'pvp_damage_boost_pct','critical_damage_boost_pct','back_attack_dmg_boost_pct','front_attack_dmg_boost_pct'
    ]);
    const sumEditable = (g) => {
      const agg = {};
      (g.subLines || []).forEach(ln => {
        const k = ln.key || normKey(ln.name);
        if(!k) return;
        let v = Number(ln.value) || 0;
        if(!ln.isPct && PCT_KEYS.has(k) && v > 25) v = v / 10.0;
        if(Math.abs(v) > 1e-6) agg[k] = (agg[k] || 0) + v;
      });
      (g.stones || []).forEach(st => {
        if(!st.name || st.name === 'Empty slot') return;
        const k = normKey(st.name);
        if(!k) return;
        let v = Number(st.value) || 0;
        if(!st.isPct && PCT_KEYS.has(k) && v > 25) v = v / 10.0;
        if(Math.abs(v) > 1e-6) agg[k] = (agg[k] || 0) + v;
      });
      return agg;
    };
    const srvBase = (state.live && state.live.data && state.live.data.baseGearSlots) || [];
    const baseBySlot = {};
    srvBase.forEach(sl => { baseBySlot[sl.slot] = sl; });

    const slots = [];
    Object.keys(state.tc.gear).forEach(sl => {
      const gb = state.tc.gearBase[sl];
      const gt = state.tc.gear[sl];
      const sb = baseBySlot[sl];
      const lineMap = {};
      if(sb && Array.isArray(sb.lines)){
        sb.lines.forEach(ln => { if(ln.key) lineMap[ln.key] = (lineMap[ln.key] || 0) + (Number(ln.value) || 0); });
      }
      if(this.isSlotDirty(sl)){
        const a = sumEditable(gb);
        const b = sumEditable(gt);
        const keys = new Set([...Object.keys(a), ...Object.keys(b)]);
        keys.forEach(k => {
          const diff = (b[k] || 0) - (a[k] || 0);
          if(Math.abs(diff) > 1e-6) lineMap[k] = (lineMap[k] || 0) + diff;
        });
      }
      slots.push({
        slot: gt.slot,
        slotLabel: gt.slotLabel,
        itemName: gt.itemName,
        enchant: Number(gt.enchant || 0),
        soulRate: Number(gt.soulRate || 0),
        lines: Object.entries(lineMap).filter(([,v]) => Math.abs(v) > 1e-6).map(([k, v]) => ({ key: k, value: Math.round(v * 100) / 100 })),
      });
    });
    return slots;
  },

  buildLivePayload(opts={}){
    const d = state.data;
    const s = d && d.snapshot;
    const lv = state.live || {};
    const tc = state.tc || {};
    const scOpts = {
      partyBuffs: !!lv.partyBuffs,
      position: lv.position || 'back',
      incomingPressure: lv.incomingPressure || 'normal',
      enablePassives: lv.enablePassives !== false,
    };
    if(Array.isArray(lv.consumables)) scOpts.consumables = lv.consumables;

    const mergedDeltas = Object.assign({}, tc.statDeltas || {});
    const daevDeltas = this._computeDaevStatDeltas();
    Object.entries(daevDeltas).forEach(([k, v]) => {
      if(Math.abs(v) > 1e-6) mergedDeltas[k] = (mergedDeltas[k] || 0) + v;
    });

    // Theostone TC delta (simple transparent estimate when swapped from None or changed)
    Object.keys(tc.gear || {}).forEach(sl => {
      const gb = tc.gearBase[sl], gt = tc.gear[sl];
      if(gb && gt && gb.theostone !== gt.theostone){
        const hasNew = gt.theostone && gt.theostone !== 'None';
        const hadOld = gb.theostone && gb.theostone !== 'None';
        if(hasNew && !hadOld) mergedDeltas.damage_boost_pct = (mergedDeltas.damage_boost_pct || 0) + 1.5;
        else if(!hasNew && hadOld) mergedDeltas.damage_boost_pct = (mergedDeltas.damage_boost_pct || 0) - 1.5;
      }
    });

    const body = {
      region: s ? s.region : 'nae',
      serverId: s ? s.serverId : '',
      name: s ? s.name : '',
      classKey: s ? String(s.className || 'templar').toLowerCase() : 'templar',
      goals: state.goals || [],
      targetId: lv.targetId || 'cradle_hard',
      durationSec: Number(lv.durationSec || 120),
      scenarioOptions: scOpts,
      iterations: opts.iterations || 2,
      includeTimeline: !!opts.includeTimeline,
      includeWeights: !!opts.includeWeights,
      holdLmbRmb: tc.combat ? tc.combat.holdLmbRmb !== false : true,
      macroDelayMs: tc.combat ? Number(tc.combat.macroDelayMs || 10) : 10,
      useSpaceCcBreak: tc.combat ? tc.combat.useSpaceCcBreak !== false : true,
      reactionMs: tc.combat ? Number(tc.combat.reactionMs || 250) : 250,
    };

    const gSlots = this._buildGearSlotsPayload();
    if(gSlots && gSlots.length) body.gearSlots = gSlots;
    if(Object.keys(mergedDeltas).length) body.statDeltas = mergedDeltas;
    const anySkillDirty = ['Active','Passive','Dp'].some(cat => Object.keys((tc.skills && tc.skills[cat]) || {}).some(nm => this.isSkillDirty(cat, nm)));
    if(anySkillDirty && tc.skills) body.customLoadout = tc.skills;
    const anySpecDirty = Object.keys(tc.specs || {}).some(nm => this.isSkillDirty('Active', nm));
    if(anySpecDirty && tc.specs) body.skillOptions = tc.specs;
    if(this.isLayoutDirty() && tc.layout) body.macroLayout = tc.layout;
    return body;
  },

  scheduleLive(immediate=false){
    if(!state.data) return;
    this._seq++;
    const seq = this._seq;
    clearTimeout(this._fastTimer);
    clearTimeout(this._refTimer);
    if(this._fastCtrl){ try{ this._fastCtrl.abort(); }catch(e){} this._fastCtrl = null; }
    if(this._refCtrl){ try{ this._refCtrl.abort(); }catch(e){} this._refCtrl = null; }
    state.live.status = 'estimating';
    this._updateLiveStatusBadge();
    this._updateTcStripOnly();

    const runPass = async (refined) => {
      if(seq !== this._seq || !state.data) return;
      const ctrl = new AbortController();
      if(refined) this._refCtrl = ctrl; else this._fastCtrl = ctrl;
      try {
        await this.ensureMeta();
        const payload = this.buildLivePayload({
          iterations: refined ? 12 : 2,
          includeTimeline: refined,
          includeWeights: refined,
        });
        const r = await fetch('/api/sim/live', {
          method: 'POST',
          headers: JSONH,
          body: JSON.stringify(payload),
          signal: ctrl.signal,
        });
        const j = await r.json();
        if(seq !== this._seq) return;
        if(!r.ok || j.error) throw new Error(j.error || r.statusText);
        state.live.data = j;
        state.live.error = null;
        state.live.status = refined ? 'live' : 'refining';
        if(state.live.consumables === null && j.scenario && Array.isArray(j.scenario.consumables)){
          state.live.consumables = j.scenario.consumables.slice();
        }
        this.syncLayoutFromLive(j);
        this.renderLivePanel();
        if(state.tab === 'rotations' && !document.activeElement?.closest('#rotPane')){
          const rp = $('#rotPane');
          if(rp){ rp.innerHTML = this.renderSkillPanelMacro(state.data); this.bindSkillPanelMacro(); }
        }
      } catch(e){
        if(e && e.name === 'AbortError') return;
        if(seq !== this._seq) return;
        state.live.error = e.message || String(e);
        state.live.status = 'error';
        this.renderLivePanel();
      }
    };

    this._fastTimer = setTimeout(() => runPass(false), immediate ? 10 : 120);
    this._refTimer = setTimeout(() => runPass(true), immediate ? 650 : 900);
  },

  _updateLiveStatusBadge(){
    const el = $('#liveStatusBadge');
    const dot = $('#liveStatusDot');
    if(!el) return;
    const st = (state.live && state.live.status) || 'idle';
    if(st === 'estimating'){ el.textContent = 'Estimating…'; el.className = 'badge badge-tc'; if(dot) dot.className='live-dot busy'; }
    else if(st === 'refining'){ el.textContent = 'Refining CI…'; el.className = 'badge badge-tc'; if(dot) dot.className='live-dot busy'; }
    else if(st === 'error'){ el.textContent = 'Error'; el.className = 'badge badge-err'; if(dot) dot.className='live-dot busy'; }
    else if(st === 'live'){
      const ci = state.live.data && state.live.data.comparison ? state.live.data.comparison.dpsDeltaPctCi95 : 0;
      el.textContent = ci > 0 ? ('Live · ±' + Number(ci).toFixed(1) + '% CI') : 'Live';
      el.className = 'badge badge-ok';
      if(dot) dot.className = 'live-dot';
    } else {
      el.textContent = 'Ready'; el.className = 'badge'; if(dot) dot.className='live-dot';
    }
  },

  _updateTcStripOnly(){
    const el = $('#tcStrip');
    if(!el) return;
    const dirty = this.countDirty();
    el.className = 'tc-strip' + (dirty ? ' active' : '');
    const cnt = el.querySelector('[data-tc-count]');
    if(cnt) cnt.innerHTML = dirty
      ? '<span class="badge badge-tc">' + dirty + ' TC change' + (dirty === 1 ? '' : 's') + ' active</span> <span class="muted">Live preview updates automatically as you edit any TC cell.</span>'
      : '<span class="badge">Theorycraft Ready</span> <span class="muted">Edit any <b>TC</b> cell in Gear, Stats, Skills, Macro, or Daevanion to compare Current vs. TC live.</span>';
    const rst = el.querySelector('#btnTcResetAll');
    if(rst) rst.disabled = !dirty;
  },

  renderTcStrip(){
    const dirty = this.countDirty();
    return '<div class="tc-strip' + (dirty ? ' active' : '') + '" id="tcStrip">'
      + '<div data-tc-count>'
      + (dirty
        ? '<span class="badge badge-tc">' + dirty + ' TC change' + (dirty === 1 ? '' : 's') + ' active</span> <span class="muted">Live preview updates automatically as you edit any TC cell.</span>'
        : '<span class="badge">Theorycraft Ready</span> <span class="muted">Edit any <b>TC</b> cell in Gear, Stats, Skills, Macro, or Daevanion to compare Current vs. TC live.</span>')
      + '</div>'
      + '<div class="spacer"></div>'
      + '<button type="button" class="btn sm" id="btnTcResetAll"' + (dirty ? '' : ' disabled') + ' title="Reset all TC edits (R)">↺ Reset All TC</button>'
      + '<button type="button" class="btn sm" id="btnShortcuts" title="Keyboard shortcuts (?)">? Keys</button>'
      + '</div>';
  },

  // === RIGHT LIVE MIN-MAX PREVIEW PANEL ===
  renderLivePanel(){
    const host = $('#studioLivePanel');
    if(!host || !state.data) return;
    const scrollY = host.scrollTop;
    const lv = state.live;
    const res = lv.data;
    const dirty = this.countDirty();
    host.classList.toggle('has-tc', dirty > 0);
    host.classList.toggle('drawer-open', !!lv.drawerOpen);

    const bosses = (this.meta && this.meta.bosses) || [];
    const cats = [['boss','Endgame Bosses'],['dummy','Training Dummy'],['trash','Trash / AoE'],['pvp','PvP']];
    let bossOpts = '';
    cats.forEach(([cid, clbl]) => {
      const items = bosses.filter(b => b.category === cid);
      if(!items.length) return;
      bossOpts += '<optgroup label="' + esc(clbl) + '">' + items.map(b =>
        '<option value="' + esc(b.id) + '"' + (b.id === lv.targetId ? ' selected' : '') + '>' + esc(b.name) + ' (Lv.' + b.level + ')</option>'
      ).join('') + '</optgroup>';
    });
    if(!bossOpts) bossOpts = '<option value="cradle_hard">Cradle of Nihility [Hard]</option>';

    const consList = (this.meta && this.meta.consumables) || (res && res.consumables) || [];
    const activeCons = Array.isArray(lv.consumables) ? lv.consumables : ((res && res.scenario && res.scenario.consumables) || []);

    let html = '<div class="live-hd">'
      + '<h3><span class="live-dot' + (lv.status === 'estimating' || lv.status === 'refining' ? ' busy' : '') + '" id="liveStatusDot"></span>Live Min-Max Preview</h3>'
      + '<div class="live-hd-r">'
      + '<span class="badge" id="liveStatusBadge">Ready</span>'
      + (dirty ? '<button type="button" class="tc-reset" id="liveResetTc" title="Reset all TC edits">↺ Reset</button>' : '')
      + '<button type="button" class="tc-reset live-tog" id="liveDrawerClose" aria-label="Close Live Preview">✕</button>'
      + '</div></div>';

    // Top Scenario Picker
    html += '<div class="live-sc">'
      + '<div class="live-sc-row">'
      + '<label>Target / Boss<select id="liveTarget">' + bossOpts + '</select></label>'
      + '<label>Duration<select id="liveDur">' + [30,60,120,180,300].map(v => '<option value="' + v + '"' + (Number(lv.durationSec)===v?' selected':'') + '>' + v + 's</option>').join('') + '</select></label>'
      + '</div>'
      + '<div class="live-sc-row2">'
      + '<label>Preset<select id="liveParty"><option value="0"' + (!lv.partyBuffs?' selected':'') + '>Solo</option><option value="1"' + (lv.partyBuffs?' selected':'') + '>Party Buffs</option></select></label>'
      + '<label>Position<select id="livePos"><option value="back"' + (lv.position==='back'?' selected':'') + '>Back</option><option value="front"' + (lv.position==='front'?' selected':'') + '>Front</option><option value="side"' + (lv.position==='side'?' selected':'') + '>Side</option></select></label>'
      + '<label>Boss Hits<select id="livePress"><option value="normal"' + (lv.incomingPressure==='normal'?' selected':'') + '>Normal</option><option value="heavy"' + (lv.incomingPressure==='heavy'?' selected':'') + '>Heavy</option><option value="none"' + (lv.incomingPressure==='none'?' selected':'') + '>Dummy</option></select></label>'
      + '</div>'
      + (consList.length ? '<details class="live-cons-det"' + (lv.openExps.consumables ? ' open' : '') + ' data-exp="consumables"><summary><span>Consumables (' + activeCons.length + ' active)</span><span class="chev">▶</span></summary><div class="live-sc-togs" style="margin-top:6px;border-top:0;padding-top:0">' + consList.map(c => {
          const on = activeCons.includes(c.id);
          return '<label class="live-tog-chip' + (on ? ' on' : '') + '"><input type="checkbox" data-live-cons="' + esc(c.id) + '"' + (on ? ' checked' : '') + '>' + esc(c.name) + '</label>';
        }).join('') + '</div></details>' : '')
      + '</div>';

    if(lv.error){
      html += '<div class="note" style="border-color:var(--bad);color:var(--bad)">Simulation error: ' + esc(lv.error) + '</div>';
    } else if(!res){
      html += '<div class="live-kpis">'
        + '<div class="live-kpi primary"><div class="live-kpi-hd"><span>Simulated DPS</span><span class="badge badge-est">Estimate</span></div><span class="skel" style="width:140px;height:28px"></span><span class="skel" style="width:100%;height:14px"></span></div>'
        + '<div class="live-kpi"><div class="live-kpi-hd"><span>15s Burst</span></div><span class="skel" style="width:90px;height:22px"></span></div>'
        + '<div class="live-kpi"><div class="live-kpi-hd"><span>Effective HP</span></div><span class="skel" style="width:90px;height:22px"></span></div>'
        + '</div>';
    } else {
      const cur = res.current || {};
      const chg = res.change || {};
      const cmp = res.comparison || {};
      const cal = res.calibration || {};

      // Core 4 KPI Cards (Relative % delta primary, honest calibration badge on absolute DPS)
      const dpsPct = Number(cmp.dpsDeltaPct || 0);
      const dpsCi = Number(cmp.dpsDeltaPctCi95 || 0);
      const b15Pct = Number(cmp.burst15sDeltaPct || 0);
      const ehpPct = Number(cmp.ehpDeltaPct || 0);
      const cpPct = Number(cmp.cpDeltaPct || 0);
      const cpDiff = Number(cmp.cpDelta || 0);
      const curCp = (cur.combatPower && cur.combatPower.value) || 0;
      const chgCp = (chg.combatPower && chg.combatPower.value) || 0;
      const curEhp = (cur.ehp && cur.ehp.ehp) || 0;
      const chgEhp = (chg.ehp && chg.ehp.ehp) || 0;
      const mitPct = (chg.ehp && chg.ehp.mitigationPct) || 0;

      html += '<div class="live-kpis">'
        + '<div class="live-kpi primary' + (Math.abs(dpsPct) > 0.05 ? ' changed' : '') + '">'
        + '<div class="live-kpi-hd"><span>DPS · Relative Gain</span><span class="badge badge-est" title="' + esc(cal.note || '') + '">' + esc(cal.badge || 'Estimate · calibration in progress') + '</span></div>'
        + '<div class="live-kpi-main"><span class="live-delta ' + deltaCls(dpsPct) + '">' + fmtSigned(dpsPct, 2, '%') + (dpsCi > 0 ? '<span class="live-ci">±' + dpsCi.toFixed(1) + '% CI</span>' : '') + '</span></div>'
        + '<div class="live-abs"><span>Current <b>' + fmt(Math.round(cur.dps || 0)) + '</b></span><span>TC <b class="tc-v">' + fmt(Math.round(chg.dps || 0)) + '</b></span></div>'
        + '</div>'

        + '<div class="live-kpi' + (Math.abs(b15Pct) > 0.05 ? ' changed' : '') + '">'
        + '<div class="live-kpi-hd"><span>15s Burst</span></div>'
        + '<div class="live-kpi-main"><span class="live-delta ' + deltaCls(b15Pct) + '">' + fmtSigned(b15Pct, 1, '%') + '</span></div>'
        + '<div class="live-abs"><span>' + fmt(Math.round(cur.burst15s || 0)) + '</span><b class="tc-v">' + fmt(Math.round(chg.burst15s || 0)) + '</b></div>'
        + '</div>'

        + '<div class="live-kpi' + (Math.abs(ehpPct) > 0.05 ? ' changed' : '') + '">'
        + '<div class="live-kpi-hd"><span>Effective HP</span><span>Mit ' + Number(mitPct).toFixed(0) + '%</span></div>'
        + '<div class="live-kpi-main"><span class="live-delta ' + deltaCls(ehpPct) + '">' + fmtSigned(ehpPct, 1, '%') + '</span></div>'
        + '<div class="live-abs"><span>' + fmt(Math.round(curEhp)) + '</span><b class="tc-v">' + fmt(Math.round(chgEhp)) + '</b></div>'
        + '</div>'

        + '<div class="live-kpi' + (Math.abs(cpDiff) >= 1 ? ' changed' : '') + '" style="grid-column:1/-1">'
        + '<div class="live-kpi-hd"><span>Combat Power (CP)</span><span class="badge badge-est">Estimate</span></div>'
        + '<div class="live-kpi-main"><span class="live-delta ' + deltaCls(cpDiff) + '">' + fmtSigned(cpPct, 2, '%') + ' <small style="font-size:12px;font-weight:600">(' + (cpDiff >= 0 ? '+' : '') + fmt(Math.round(cpDiff)) + ' CP)</small></span>'
        + '<span style="font-size:12px;color:var(--muted)">' + fmt(Math.round(curCp)) + ' → <b class="tc-v">' + fmt(Math.round(chgCp)) + '</b></span></div>'
        + '</div>'
        + '</div>';

      // "What moved it most" Top Drivers
      const drivers = cmp.topDrivers || [];
      html += '<div class="live-drivers"><div class="live-drivers-hd">What Moved It Most</div>';
      if(drivers.length){
        html += '<div class="live-drv-list">' + drivers.map(dr =>
          '<span class="live-drv"><span>' + esc(dr.label) + '</span>'
          + (dr.dpsDeltaPct != null ? '<b class="' + deltaCls(dr.dpsDeltaPct) + '">' + fmtSigned(dr.dpsDeltaPct, 1, '%') + '</b>' : '')
          + '</span>'
        ).join('') + '</div>';
      } else {
        html += '<div class="muted" style="font-size:11.5px">No TC edits yet — change any TC cell on the left to see top drivers.</div>';
      }
      html += '</div>';

      // Expander 1: Per-Skill Breakdown
      const skCurMap = {};
      (cur.skills || []).forEach(x => { skCurMap[x.skill] = x; });
      const skRows = (chg.skills || []).slice(0, 12).map(sk => {
        const prev = skCurMap[sk.skill];
        const dd = prev ? (sk.dps - prev.dps) : 0;
        return '<div class="sim-bar-row">'
          + '<div class="sim-sk-cell">' + (sk.icon ? '<img src="' + esc(sk.icon) + '" alt="" referrerpolicy="no-referrer">' : '') + '<span title="' + esc(sk.skill) + '">' + esc(sk.skill) + '</span></div>'
          + '<div class="sim-bar-track"><div class="sim-bar-fill gold" style="width:' + Math.min(100, sk.dmgPct || 0) + '%"></div></div>'
          + '<span class="num">' + fmt(Math.round(sk.dps || 0)) + (Math.abs(dd) >= 50 ? ' <small class="' + deltaCls(dd) + '">' + (dd>0?'+':'') + fmt(Math.round(dd)) + '</small>' : '') + '</span>'
          + '<span class="num muted">' + Number(sk.dmgPct || 0).toFixed(1) + '%</span>'
          + '</div>';
      }).join('');
      html += '<details class="live-exp" data-exp="skills"' + (lv.openExps.skills ? ' open' : '') + '>'
        + '<summary><span>Per-Skill Breakdown</span><span class="chev">▶</span></summary>'
        + '<div class="live-exp-body">' + (skRows || '<div class="muted">No skill hits recorded.</div>') + '</div></details>';

      // Expander 2: Buff Uptimes & Hit Rates
      const rt = chg.rates || {};
      const bf = chg.buffs || {};
      const bfRows = Object.entries(bf).sort((a,b) => b[1] - a[1]).slice(0, 10).map(([k, v]) =>
        '<div class="sim-bar-row" style="grid-template-columns:1.3fr 1.6fr 52px">'
        + '<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' + esc(k) + '</span>'
        + '<div class="sim-bar-track"><div class="sim-bar-fill green" style="width:' + Math.min(100, v || 0) + '%"></div></div>'
        + '<span class="num">' + Number(v || 0).toFixed(1) + '%</span></div>'
      ).join('');
      html += '<details class="live-exp" data-exp="buffs"' + (lv.openExps.buffs ? ' open' : '') + '>'
        + '<summary><span>Buff Uptimes &amp; Hit Rates</span><span class="chev">▶</span></summary>'
        + '<div class="live-exp-body">'
        + '<div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px">'
        + '<span class="badge">Crit ' + Number(rt.critPct||0).toFixed(1) + '%</span>'
        + '<span class="badge">Double ' + Number(rt.doublePct||0).toFixed(1) + '%</span>'
        + '<span class="badge">Multi ' + Number(rt.multiHitPct||0).toFixed(1) + '%</span>'
        + '<span class="badge">Perfect ' + Number(rt.perfectPct||0).toFixed(1) + '%</span>'
        + '<span class="badge">Block ' + Number(rt.blockPct||0).toFixed(1) + '%</span>'
        + '</div>'
        + (bfRows || '<div class="muted">No active timed buffs tracked.</div>')
        + '</div></details>';

      // Expander 3: 30-Second Timeline
      const tl = chg.timeline;
      let tlBody = '<div class="muted">Refining 30-second timeline…</div>';
      if(Array.isArray(tl) && tl.length){
        const pips = tl.map(ev => {
          const left = Math.min(98, (Number(ev.t || 0) / 30.0) * 100);
          return '<span class="sim-tl-pip ' + esc(ev.source || 'macro') + '" style="left:' + left.toFixed(1) + '%" title="' + esc(ev.t + 's · ' + ev.skill + ' (' + fmt(Math.round(ev.dmg||0)) + ')') + '"></span>';
        }).join('');
        tlBody = '<div class="sim-tl-strip">' + pips + '</div>'
          + '<div class="sim-tl-list"><table><tr><th>Time</th><th>Skill</th><th>Src</th><th>Dmg</th></tr>'
          + tl.slice(0, 35).map(ev => '<tr><td class="num">' + Number(ev.t||0).toFixed(1) + 's</td><td>' + esc(ev.skill) + '</td><td class="muted">' + esc(ev.source) + '</td><td class="num">' + fmt(Math.round(ev.dmg||0)) + '</td></tr>').join('')
          + '</table></div>';
      }
      html += '<details class="live-exp" data-exp="timeline"' + (lv.openExps.timeline ? ' open' : '') + '>'
        + '<summary><span>30-Second Timeline</span><span class="chev">▶</span></summary>'
        + '<div class="live-exp-body">' + tlBody + '</div></details>';

      // Expander 4: Stat Weights
      const sw = res.statWeights;
      let swBody = '<div class="muted">Refining stat weights…</div>';
      if(Array.isArray(sw) && sw.length){
        swBody = '<table class="sktbl"><tr><th>Stat</th><th>Unit</th><th>DPS %</th></tr>'
          + sw.slice(0, 10).map(w => '<tr><td>' + esc(w.label || w.stat || w.key) + '</td><td class="muted num">' + esc(w.unit || ('+' + (w.step || ''))) + '</td><td class="num ' + deltaCls(w.dpsDeltaPct) + '">' + fmtSigned(w.dpsDeltaPct, 2, '%') + '</td></tr>').join('')
          + '</table>';
      }
      html += '<details class="live-exp" data-exp="weights"' + (lv.openExps.weights ? ' open' : '') + '>'
        + '<summary><span>Stat Weights</span><span class="chev">▶</span></summary>'
        + '<div class="live-exp-body">' + swBody + '</div></details>';

      // Expander 5: Saved & Compared Scenarios
      const scens = res.scenarios || [];
      html += '<details class="live-exp" data-exp="scenarios"' + (lv.openExps.scenarios ? ' open' : '') + '>'
        + '<summary><span>Saved Scenarios (' + scens.length + ')</span><span class="chev">▶</span></summary>'
        + '<div class="live-exp-body">'
        + '<div style="display:flex;gap:6px;margin-bottom:8px"><input id="liveScenName" class="tc-inp" style="flex:1;width:auto;text-align:left" placeholder="Scenario name (e.g. Block Build)"><button type="button" class="btn sm primary" id="btnSaveScen">Save TC</button></div>'
        + (scens.length
          ? '<table class="sim-cmp-table"><tr><th>Scenario</th><th>DPS</th><th>EHP</th><th></th></tr>'
            + scens.map(sc => '<tr><td>' + esc(sc.name) + '</td><td class="num">' + fmt(Math.round(sc.dps || 0)) + '</td><td class="num">' + fmt(Math.round(sc.ehp || 0)) + '</td>'
              + '<td><button type="button" class="tc-reset" data-load-scen="' + esc(sc.id || sc.name) + '">Load</button> <button type="button" class="tc-reset" data-del-scen="' + esc(sc.id || sc.name) + '">✕</button></td></tr>').join('')
            + '</table>'
          : '<div class="muted">Save your current TC edits to compare build paths side by side.</div>')
        + '</div></details>';

      // Expander 6: Calibration & Tunables
      const tdoc = (res.tunablesDoc && res.tunablesDoc.tunables) || {};
      const tKeys = Object.keys(tdoc).slice(0, 8);
      html += '<details class="live-exp" data-exp="calibration"' + (lv.openExps.calibration ? ' open' : '') + '>'
        + '<summary><span>Calibration &amp; Tunables</span><span class="chev">▶</span></summary>'
        + '<div class="live-exp-body">'
        + '<div class="muted" style="margin-bottom:8px">' + esc(cal.note || 'Relative % deltas are primary; absolute DPS calibration is in progress.') + '</div>'
        + (tKeys.length ? '<div style="display:grid;gap:6px;margin-bottom:8px">' + tKeys.map(k => {
            const tv = tdoc[k];
            return '<div class="sim-cal-row"><span>' + esc(tv.label || k) + '</span><input type="number" step="any" class="tc-inp sm" data-tunable="' + esc(k) + '" value="' + esc(tv.value) + '"></div>';
          }).join('') + '</div><div style="display:flex;gap:6px"><button type="button" class="btn sm" id="btnSaveTunables">Save Tunables</button><button type="button" class="btn sm" id="btnResetTunables">Reset Defaults</button></div>' : '')
        + '</div></details>';
    }

    host.innerHTML = html;
    host.scrollTop = scrollY;
    this._updateLiveStatusBadge();
    this.bindLivePanel();
  },

  bindLivePanel(){
    const host = $('#studioLivePanel');
    if(!host) return;
    const lv = state.live;
    const on = (sel, ev, fn) => { const el = host.querySelector(sel); if(el) el[ev] = fn; };
    on('#liveTarget', 'onchange', e => { lv.targetId = e.target.value; this.scheduleLive(true); });
    on('#liveDur', 'onchange', e => { lv.durationSec = Number(e.target.value); this.scheduleLive(true); });
    on('#liveParty', 'onchange', e => { lv.partyBuffs = e.target.value === '1'; this.scheduleLive(true); });
    on('#livePos', 'onchange', e => { lv.position = e.target.value; this.scheduleLive(true); });
    on('#livePress', 'onchange', e => { lv.incomingPressure = e.target.value; this.scheduleLive(true); });
    on('#liveResetTc', 'onclick', () => this.resetAll());
    on('#liveDrawerClose', 'onclick', () => this.setDrawer(false));

    host.querySelectorAll('[data-live-cons]').forEach(chk => {
      chk.onchange = () => {
        const cur = new Set(Array.isArray(lv.consumables) ? lv.consumables : ((lv.data && lv.data.scenario && lv.data.scenario.consumables) || []));
        if(chk.checked) cur.add(chk.dataset.liveCons); else cur.delete(chk.dataset.liveCons);
        lv.consumables = [...cur];
        chk.closest('.live-tog-chip')?.classList.toggle('on', chk.checked);
        this.scheduleLive(true);
      };
    });

    host.querySelectorAll('details.live-exp, details.live-cons-det').forEach(dt => {
      dt.ontoggle = () => { lv.openExps[dt.dataset.exp] = dt.open; };
    });

    on('#btnSaveScen', 'onclick', async () => {
      const inp = host.querySelector('#liveScenName');
      const name = (inp && inp.value || '').trim();
      if(!name){ toast('Enter a scenario name first', true); return; }
      const s = state.data.snapshot;
      const res = lv.data || {};
      const chg = res.change || {};
      try {
        await api('/api/sim/scenarios', {
          method: 'POST', headers: JSONH,
          body: JSON.stringify({
            action: 'save', region: s.region, serverId: s.serverId, name: s.name,
            scenario: {
              name,
              targetId: lv.targetId,
              dps: chg.dps || 0,
              ehp: (chg.ehp && chg.ehp.ehp) || 0,
              tc: clone({ gear: state.tc.gear, statDeltas: state.tc.statDeltas, skills: state.tc.skills, specs: state.tc.specs, layout: state.tc.layout }),
            }
          })
        });
        toast('Saved scenario "' + name + '"');
        this.scheduleLive(true);
      } catch(e){ toast(e.message, true); }
    });

    host.querySelectorAll('[data-load-scen]').forEach(btn => {
      btn.onclick = () => {
        const sc = ((lv.data && lv.data.scenarios) || []).find(x => (x.id || x.name) === btn.dataset.loadScen);
        if(!sc || !sc.tc) return;
        if(sc.tc.gear) state.tc.gear = clone(sc.tc.gear);
        if(sc.tc.statDeltas) state.tc.statDeltas = clone(sc.tc.statDeltas);
        if(sc.tc.skills) state.tc.skills = clone(sc.tc.skills);
        if(sc.tc.specs) state.tc.specs = clone(sc.tc.specs);
        if(sc.tc.layout) state.tc.layout = clone(sc.tc.layout);
        render();
        this.scheduleLive(true);
        toast('Loaded "' + sc.name + '" into TC');
      };
    });

    host.querySelectorAll('[data-del-scen]').forEach(btn => {
      btn.onclick = async () => {
        const s = state.data.snapshot;
        try {
          await api('/api/sim/scenarios', {
            method: 'POST', headers: JSONH,
            body: JSON.stringify({ action: 'delete', region: s.region, serverId: s.serverId, name: s.name, id: btn.dataset.delScen })
          });
          this.scheduleLive(true);
        } catch(e){ toast(e.message, true); }
      };
    });

    on('#btnSaveTunables', 'onclick', async () => {
      const tmap = {};
      host.querySelectorAll('[data-tunable]').forEach(el => { tmap[el.dataset.tunable] = Number(el.value); });
      try {
        await api('/api/sim/tunables', { method: 'POST', headers: JSONH, body: JSON.stringify({ action: 'save', tunables: tmap }) });
        toast('Tunables saved');
        this.scheduleLive(true);
      } catch(e){ toast(e.message, true); }
    });

    on('#btnResetTunables', 'onclick', async () => {
      try {
        await api('/api/sim/tunables', { method: 'POST', headers: JSONH, body: JSON.stringify({ action: 'reset' }) });
        toast('Tunables reset to defaults');
        this.scheduleLive(true);
      } catch(e){ toast(e.message, true); }
    });
  },

  setDrawer(open){
    if(!state.live) return;
    state.live.drawerOpen = !!open;
    const host = $('#studioLivePanel');
    const bg = $('#liveBackdrop');
    const btn = $('#btnLiveToggle');
    if(host) host.classList.toggle('drawer-open', !!open);
    if(bg) bg.hidden = !open;
    if(btn) btn.setAttribute('aria-expanded', String(!!open));
  },

  toggleLivePanel(){
    if(!state.data || !state.live) return;
    if(window.innerWidth <= 1120){
      this.setDrawer(!state.live.drawerOpen);
    } else {
      state.live.collapsed = !state.live.collapsed;
      const ws = $('#dataWorkspace');
      if(ws) ws.classList.toggle('live-collapsed', state.live.collapsed);
    }
  },

  // === TAB 1: GEAR & STONES TC ===
  renderGearTcControls(g, rc, d){
    const tc = state.tc && state.tc.gear && state.tc.gear[g.slot];
    const base = state.tc && state.tc.gearBase && state.tc.gearBase[g.slot];
    if(!tc || !base) return '';

    const dirty = this.isSlotDirty(g.slot);
    const grp = slotGroup(g.slot);
    const stonePool = ((this.meta && this.meta.manastonesByGroup && this.meta.manastonesByGroup[grp]) || FALLBACK_STONES[grp] || []);
    const statCat = (this.meta && this.meta.gearStatCatalog) || STAT_DEFS;
    const theos = ['None'].concat((this.meta && this.meta.theostones) || ['Theostone: Destruction','Theostone: Precision','Theostone: Fortitude','Theostone: Haste']);
    if(tc.theostone && !theos.includes(tc.theostone)) theos.push(tc.theostone);

    // Valid item dropdown options (current + benchmark target if any)
    const gt = (d && d.gearTargets && d.gearTargets[g.slot]) || {};
    const itemOpts = [base.itemName];
    if(gt.name && !itemOpts.includes(gt.name)) itemOpts.push(gt.name);
    if(tc.itemName && !itemOpts.includes(tc.itemName)) itemOpts.push(tc.itemName);

    const encDirty = Number(tc.enchant) !== Number(base.enchant);
    const srDirty = Math.abs(Number(tc.soulRate) - Number(base.soulRate)) > 0.01;
    const itemDirty = tc.itemName !== base.itemName;

    let html = '<div class="gcard-tcbar" data-tc-slot="' + esc(g.slot) + '">'
      + '<span class="badge ' + (dirty ? 'badge-tc' : '') + '">TC</span>'
      + '<label>Item <select class="tc-sel' + (itemDirty ? ' tc-dirty' : '') + '" data-tc-gear-item="' + esc(g.slot) + '">'
        + itemOpts.map(nm => '<option value="' + esc(nm) + '"' + (nm === tc.itemName ? ' selected' : '') + '>' + esc(nm) + '</option>').join('')
      + '</select></label>'
      + '<label>Enchant <input type="number" min="0" max="' + esc(tc.maxEnchant || 20) + '" step="1" class="tc-inp sm' + (encDirty ? ' tc-dirty' : '') + '" data-tc-gear-enc="' + esc(g.slot) + '" value="' + esc(tc.enchant) + '"></label>'
      + '<label>Soul % <input type="number" min="0" max="100" step="0.5" class="tc-inp sm' + (srDirty ? ' tc-dirty' : '') + '" data-tc-gear-sr="' + esc(g.slot) + '" value="' + esc(tc.soulRate) + '"></label>'
      + '<button type="button" class="tc-reset" data-tc-slot-reset="' + esc(g.slot) + '"' + (dirty ? '' : ' disabled') + ' title="Reset this slot to Current">↺</button>'
      + '</div>';

    // Interactive Substat Lines TC table
    html += '<details class="live-exp" style="margin-top:6px"' + (dirty ? ' open' : '') + '><summary><span>Theorycraft Lines, Stones &amp; Theostone</span><span class="chev">▶</span></summary><div class="live-exp-body">';

    // Substat lines
    html += '<div class="gsec-lbl" style="margin-bottom:4px"><span>Substat Lines (Current → TC)</span><button type="button" class="tc-reset" data-tc-add-line="' + esc(g.slot) + '">+ Line</button></div>'
      + '<table class="gsub-tbl"><tr><th>Current</th><th>TC Stat</th><th>TC Val</th></tr>'
      + tc.subLines.map((ln, i) => {
          const bln = base.subLines[i];
          const isD = !bln || bln.key !== ln.key || Math.abs(Number(bln.value) - Number(ln.value)) > 0.01;
          const curTxt = bln ? (esc(gearStatName(bln.name)) + ' ' + esc(bln.value) + (bln.isPct ? '%' : '')) : '—';
          return '<tr><td class="muted">' + curTxt + '</td>'
            + '<td><select class="tc-sel' + (isD ? ' tc-dirty' : '') + '" data-tc-sub-stat="' + esc(g.slot) + '|' + i + '">'
              + '<option value="">— Select stat —</option>'
              + statCat.map(st => '<option value="' + esc(st.key) + '"' + (st.key === ln.key ? ' selected' : '') + '>' + esc(st.label) + '</option>').join('')
            + '</select></td>'
            + '<td><input type="number" step="0.5" min="0" max="5000" class="tc-inp sm' + (isD ? ' tc-dirty' : '') + '" data-tc-sub-val="' + esc(g.slot) + '|' + i + '" value="' + esc(ln.value) + '"></td></tr>';
        }).join('')
      + '</table>';

    // Manastone Sockets (strictly validated per slot group!)
    if(tc.stones.length){
      html += '<div class="gsec-lbl" style="margin:8px 0 4px"><span>Manastone Sockets (' + esc(grp) + '-valid only)</span></div>'
        + '<table class="gsub-tbl"><tr><th>#</th><th>Current</th><th>TC Stone</th><th>Val</th></tr>'
        + tc.stones.map((st, i) => {
            const bst = base.stones[i] || { name: 'Empty slot', value: 0 };
            const isD = bst.name !== st.name || Math.abs(Number(bst.value) - Number(st.value)) > 0.01;
            const opts = [{ name: 'Empty slot', typicalValue: 0 }].concat(stonePool);
            if(st.name && !opts.some(o => o.name === st.name)) opts.push({ name: st.name, typicalValue: st.value || 30 });
            return '<tr><td class="muted">' + (i + 1) + '</td>'
              + '<td class="muted">' + esc(bst.name) + (bst.value ? ' +' + esc(bst.value) : '') + '</td>'
              + '<td><select class="tc-sel' + (isD ? ' tc-dirty' : '') + '" data-tc-stone-name="' + esc(g.slot) + '|' + i + '">'
                + opts.map(o => '<option value="' + esc(o.name) + '"' + (o.name === st.name ? ' selected' : '') + '>' + esc(o.name) + '</option>').join('')
              + '</select></td>'
              + '<td><input type="number" step="5" min="0" max="2000" class="tc-inp sm' + (isD ? ' tc-dirty' : '') + '" data-tc-stone-val="' + esc(g.slot) + '|' + i + '" value="' + esc(st.value) + '"></td></tr>';
          }).join('')
        + '</table>';
    }

    // Theostone
    if(g.theoSlots || g.slot === 'MainHand' || g.slot === 'SubHand' || (base.theostone && base.theostone !== 'None')){
      const thDirty = tc.theostone !== base.theostone;
      html += '<div class="gsec-lbl" style="margin:8px 0 4px"><span>Theostone</span></div>'
        + '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">'
        + '<span class="muted">Current: ' + esc(base.theostone || 'None') + '</span>'
        + '<select class="tc-sel' + (thDirty ? ' tc-dirty' : '') + '" data-tc-theo="' + esc(g.slot) + '">'
          + theos.map(t => '<option value="' + esc(t) + '"' + (t === tc.theostone ? ' selected' : '') + '>' + esc(t) + '</option>').join('')
        + '</select></div>';
    }

    html += '</div></details>';
    return html;
  },

  bindGearTc(root){
    if(!root || !state.tc) return;
    root.querySelectorAll('[data-tc-gear-item]').forEach(el => {
      el.onchange = () => {
        const sl = el.dataset.tcGearItem;
        state.tc.gear[sl].itemName = el.value;
        el.classList.toggle('tc-dirty', state.tc.gear[sl].itemName !== state.tc.gearBase[sl].itemName);
        this.scheduleLive();
      };
    });
    root.querySelectorAll('[data-tc-gear-enc]').forEach(el => {
      el.oninput = () => {
        const sl = el.dataset.tcGearEnc;
        const v = clamp(el.value, 0, state.tc.gear[sl].maxEnchant || 20);
        state.tc.gear[sl].enchant = v;
        el.classList.toggle('tc-dirty', v !== Number(state.tc.gearBase[sl].enchant));
        this.scheduleLive();
      };
    });
    root.querySelectorAll('[data-tc-gear-sr]').forEach(el => {
      el.oninput = () => {
        const sl = el.dataset.tcGearSr;
        const v = clamp(el.value, 0, 100);
        state.tc.gear[sl].soulRate = v;
        el.classList.toggle('tc-dirty', Math.abs(v - Number(state.tc.gearBase[sl].soulRate)) > 0.01);
        this.scheduleLive();
      };
    });
    root.querySelectorAll('[data-tc-slot-reset]').forEach(el => {
      el.onclick = () => this.resetSlot(el.dataset.tcSlotReset);
    });
    root.querySelectorAll('[data-tc-add-line]').forEach(el => {
      el.onclick = () => {
        const sl = el.dataset.tcAddLine;
        if(state.tc.gear[sl].subLines.length >= 6){ toast('Max 6 substat lines per slot', true); return; }
        state.tc.gear[sl].subLines.push({ name: 'Attack', key: 'attack', value: 30, isPct: false });
        render();
        this.scheduleLive();
      };
    });
    root.querySelectorAll('[data-tc-sub-stat]').forEach(el => {
      el.onchange = () => {
        const [sl, idx] = el.dataset.tcSubStat.split('|');
        const ln = state.tc.gear[sl].subLines[Number(idx)];
        const cat = ((this.meta && this.meta.gearStatCatalog) || STAT_DEFS).find(x => x.key === el.value);
        ln.key = el.value;
        ln.name = cat ? cat.label : el.value;
        ln.isPct = cat ? (cat.unit === '%') : false;
        el.classList.add('tc-dirty');
        this.scheduleLive();
      };
    });
    root.querySelectorAll('[data-tc-sub-val]').forEach(el => {
      el.oninput = () => {
        const [sl, idx] = el.dataset.tcSubVal.split('|');
        state.tc.gear[sl].subLines[Number(idx)].value = clamp(el.value, 0, 5000);
        el.classList.add('tc-dirty');
        this.scheduleLive();
      };
    });
    root.querySelectorAll('[data-tc-stone-name]').forEach(el => {
      el.onchange = () => {
        const [sl, idx] = el.dataset.tcStoneName.split('|');
        const st = state.tc.gear[sl].stones[Number(idx)];
        st.name = el.value;
        const grp = slotGroup(sl);
        const pool = ((this.meta && this.meta.manastonesByGroup && this.meta.manastonesByGroup[grp]) || FALLBACK_STONES[grp] || []);
        const found = pool.find(o => o.name === el.value);
        if(el.value === 'Empty slot') st.value = 0;
        else if(found) st.value = found.typicalValue;
        const valEl = root.querySelector('[data-tc-stone-val="' + sl + '|' + idx + '"]');
        if(valEl) valEl.value = st.value;
        el.classList.add('tc-dirty');
        this.scheduleLive();
      };
    });
    root.querySelectorAll('[data-tc-stone-val]').forEach(el => {
      el.oninput = () => {
        const [sl, idx] = el.dataset.tcStoneVal.split('|');
        state.tc.gear[sl].stones[Number(idx)].value = clamp(el.value, 0, 2000);
        el.classList.add('tc-dirty');
        this.scheduleLive();
      };
    });
    root.querySelectorAll('[data-tc-theo]').forEach(el => {
      el.onchange = () => {
        const sl = el.dataset.tcTheo;
        state.tc.gear[sl].theostone = el.value;
        el.classList.toggle('tc-dirty', el.value !== state.tc.gearBase[sl].theostone);
        this.scheduleLive();
      };
    });
  },

  // === TAB 2: STATS & PRIORITIES TC ===
  renderStatsTc(d){
    const cs = (state.live && state.live.data && state.live.data.current && state.live.data.current.stats) || {};
    const chgSt = (state.live && state.live.data && state.live.data.change && state.live.data.change.stats) || cs;
    const sp = d.statPriorities || {};
    const rows = STAT_DEFS.map(def => {
      const curVal = Math.round((Number(cs[def.key] || 0)) * 10) / 10;
      const directDelta = Number((state.tc && state.tc.statDeltas[def.key]) || 0);
      const tcVal = Math.round((curVal + directDelta) * 10) / 10;
      const totalDelta = Math.round(((Number(chgSt[def.key] || curVal)) - curVal) * 10) / 10;
      const isD = Math.abs(directDelta) > 0.001;
      return '<tr>'
        + '<td><b>' + esc(def.label) + '</b></td>'
        + '<td class="num muted">' + fmt(curVal) + esc(def.unit) + '</td>'
        + '<td><input type="number" class="tc-inp' + (isD ? ' tc-dirty' : '') + '" step="' + def.step + '" min="' + def.min + '" max="' + def.max + '" data-tc-stat="' + esc(def.key) + '" data-base-val="' + curVal + '" value="' + tcVal + '">' + esc(def.unit) + '</td>'
        + '<td class="num ' + deltaCls(totalDelta) + '">' + (Math.abs(totalDelta) > 0.04 ? fmtSigned(totalDelta, def.unit === '%' ? 1 : 0, def.unit) : '—') + '</td>'
        + '<td><button type="button" class="tc-reset" data-tc-stat-reset="' + esc(def.key) + '"' + (isD ? '' : ' disabled') + ' title="Reset stat">↺</button></td>'
        + '</tr>';
    }).join('');

    const grp = (k, label) => '<div style="margin-bottom:10px"><div class="muted" style="font-size:12px;margin-bottom:4px">' + label + '</div><div class="prio">' + (sp[k] || []).map((x, i) => '<span data-n="' + (i + 1) + '">' + esc(x) + '</span>').join('') + '</div></div>';
    const ew = sp.engineWeights || [];
    const ewHtml = ew.length
      ? '<table class="sktbl" style="margin-top:8px"><tr><th>Stat</th><th>Stone Unit</th><th>Sim Impact</th></tr>'
        + ew.map(w => '<tr><td>' + esc(w.name) + (w.capped ? ' <span class="badge badge-warn">Capped 50%</span>' : '') + '</td><td class="muted num">' + esc(w.unit) + '</td><td>'
          + (w.capped ? '<span class="muted">0.0% DPS</span>' : _skPctBadge(w.side === 'def' ? 'EHP' : 'DPS', w.deltaPct))
          + '</td></tr>').join('') + '</table>'
      : '';

    return '<div class="panel" style="margin-bottom:12px">'
      + '<h3>Combat Stats · Current vs. TC <span class="muted" style="font-weight:400;font-size:12px">· edit any TC value to test breakpoints live</span></h3>'
      + '<table class="sktbl"><tr><th>Stat</th><th>Current</th><th>TC</th><th>Total Δ</th><th></th></tr>' + rows + '</table></div>'
      + '<div class="panel"><h3>Manastone Priorities &amp; Weights</h3>'
      + grp('weapon', 'Weapon &amp; Guard') + grp('armor', 'Armor') + grp('accessory', 'Accessories')
      + ewHtml + '</div>';
  },

  bindStatsTc(root){
    if(!root || !state.tc) return;
    root.querySelectorAll('[data-tc-stat]').forEach(el => {
      el.oninput = () => {
        const k = el.dataset.tcStat;
        const baseVal = Number(el.dataset.baseVal || 0);
        const def = STAT_DEFS.find(x => x.key === k);
        const v = clamp(el.value, def ? def.min : 0, def ? def.max : 1e6);
        const diff = Math.round((v - baseVal) * 100) / 100;
        if(Math.abs(diff) < 0.001) delete state.tc.statDeltas[k];
        else state.tc.statDeltas[k] = diff;
        el.classList.toggle('tc-dirty', Math.abs(diff) > 0.001);
        this.scheduleLive();
      };
    });
    root.querySelectorAll('[data-tc-stat-reset]').forEach(el => {
      el.onclick = () => this.resetStat(el.dataset.tcStatReset);
    });
  },

  // === TAB 3: SKILLS & STIGMAS TC CELL ===
  renderSkillTcCell(s, cat){
    if(!state.tc) return '';
    const tcLv = Number((state.tc.skills[cat] && state.tc.skills[cat][s.name]) ?? s.level ?? 1);
    const baseLv = Number((state.tc.skillsBase[cat] && state.tc.skillsBase[cat][s.name]) ?? s.level ?? 1);
    const lvDirty = tcLv !== baseLv;
    const maxLv = cat === 'Dp' ? 20 : 25;
    let html = '<div class="skcell">'
      + '<input type="number" min="0" max="' + maxLv + '" step="1" class="tc-inp sm' + (lvDirty ? ' tc-dirty' : '') + '" data-tc-sk-lv="' + esc(cat) + '|' + esc(s.name) + '" value="' + tcLv + '" title="Theorycraft skill level (0–' + maxLv + ')">';

    if(cat === 'Active' && s.specialties && s.specialties.length){
      const tcPicks = state.tc.specs[s.name] || [];
      const basePicks = state.tc.specsBase[s.name] || [];
      const maxSlots = specSlotsFor(tcLv);
      html += '<span class="skspec-row">';
      s.specialties.forEach((sp, i) => {
        const idx = sp.index || (i + 1);
        const on = tcPicks.includes(idx);
        const wasOn = basePicks.includes(idx);
        const spDirty = on !== wasOn;
        const locked = maxSlots === 0 || (tcLv < Number(sp.level || 1));
        html += '<button type="button" class="sksp' + (on ? ' on' : '') + (spDirty ? ' tc-dirty' : '') + (locked ? ' locked' : '') + '" '
          + (locked ? 'disabled ' : '')
          + 'data-tc-sk-sp="' + esc(s.name) + '|' + idx + '" title="TC Spec #' + idx + ': ' + esc(cleanSkillDesc(sp.text || sp.desc || '')) + '">#' + idx + '</button>';
      });
      html += '</span>';
    }
    const rowDirty = this.isSkillDirty(cat, s.name);
    html += '<button type="button" class="tc-reset" data-tc-sk-reset="' + esc(cat) + '|' + esc(s.name) + '"' + (rowDirty ? '' : ' disabled') + ' title="Reset skill TC">↺</button></div>';
    return html;
  },

  bindSkillsTc(root){
    if(!root || !state.tc) return;
    root.querySelectorAll('[data-tc-sk-lv]').forEach(el => {
      el.oninput = () => {
        const [cat, nm] = el.dataset.tcSkLv.split('|');
        const maxLv = cat === 'Dp' ? 20 : 25;
        const v = clamp(el.value, 0, maxLv);
        if(!state.tc.skills[cat]) state.tc.skills[cat] = {};
        state.tc.skills[cat][nm] = v;
        el.classList.toggle('tc-dirty', v !== Number((state.tc.skillsBase[cat] || {})[nm] || 0));
        this.scheduleLive();
      };
    });
    root.querySelectorAll('[data-tc-sk-sp]').forEach(el => {
      el.onclick = () => {
        const [nm, idxStr] = el.dataset.tcSkSp.split('|');
        const idx = Number(idxStr);
        const lv = Number((state.tc.skills.Active && state.tc.skills.Active[nm]) || 1);
        const maxSlots = specSlotsFor(lv);
        const cur = (state.tc.specs[nm] || []).slice();
        const pos = cur.indexOf(idx);
        if(pos >= 0) cur.splice(pos, 1);
        else {
          if(cur.length >= maxSlots && maxSlots > 0) cur.shift();
          if(maxSlots > 0) cur.push(idx);
        }
        state.tc.specs[nm] = cur;
        render();
        this.scheduleLive();
      };
    });
    root.querySelectorAll('[data-tc-sk-reset]').forEach(el => {
      el.onclick = () => {
        const [cat, nm] = el.dataset.tcSkReset.split('|');
        this.resetSkill(cat, nm);
      };
    });
  },

  // === TAB 4: SKILL PANEL & MACRO (replaces Build Simulator tab!) ===
  renderSkillPanelMacro(d){
    const res = state.live && state.live.data;
    const tc = state.tc;
    if(!res || !tc || !tc.layout){
      return '<div class="panel" style="padding:24px;text-align:center"><span class="skel" style="width:220px;height:18px"></span><div class="muted" style="margin-top:8px">Loading Skill Panel &amp; Macro layout…</div></div>';
    }
    const baseLay = tc.layoutBase || res.currentLayout || { keys:{}, macroOrder:[], spaceSkill:'' };
    const curLay = tc.layout;
    const c = tc.combat || { holdLmbRmb: true, macroDelayMs: 10, useSpaceCcBreak: true, reactionMs: 250 };
    const allKeys = ['1','2','3','4','5','6','7','8','Q','E','LMB','RMB'];
    const skillNames = (res.classSkills || []).map(x => x.name);
    const activeSet = new Set(Object.keys((tc.skills && tc.skills.Active) || {}).concat(Object.keys((tc.skills && tc.skills.Dp) || {})));
    const skillOpts = [''].concat([...new Set(skillNames.concat([...activeSet]))]);
    const macroSet = new Set(curLay.macroOrder || []);
    const layDirty = this.isLayoutDirty();

    let html = '<div class="panel" style="margin-bottom:12px">'
      + '<div class="sim-card-hd"><h3>Skill Panel &amp; Macro <span class="badge ' + (layDirty ? 'badge-tc' : '') + '">' + (layDirty ? 'TC Modified' : 'Current = TC') + '</span></h3>'
      + '<div style="display:flex;gap:6px;flex-wrap:wrap">'
      + '<button type="button" class="btn sm primary" id="btnMacroOpt">Find Optimal Setup</button>'
      + '<button type="button" class="btn sm" id="btnMacroReset"' + (layDirty ? '' : ' disabled') + '>↺ Reset Macro TC</button>'
      + '</div></div>'
      + '<div class="rot-dur">'
      + '<label class="live-tog-chip' + (c.holdLmbRmb ? ' on' : '') + '"><input type="checkbox" id="tcHoldWeave"' + (c.holdLmbRmb ? ' checked' : '') + '> Hold LMB + RMB Weave</label>'
      + '<label class="muted" style="font-size:12px">RMB Delay <select id="tcMacroDelay" class="tc-sel" style="min-width:74px">' + [10,25,50,75,100,150].map(v => '<option value="' + v + '"' + (Number(c.macroDelayMs)===v?' selected':'') + '>' + v + 'ms</option>').join('') + '</select></label>'
      + '<label class="live-tog-chip' + (c.useSpaceCcBreak ? ' on' : '') + '"><input type="checkbox" id="tcUseSpace"' + (c.useSpaceCcBreak ? ' checked' : '') + '> Space CC-Break</label>'
      + '<label class="muted" style="font-size:12px">React <input type="number" id="tcReactMs" class="tc-inp sm" min="50" max="1500" step="25" value="' + esc(c.reactionMs) + '">ms</label>'
      + '</div>'
      + '<div class="muted" style="font-size:12px;margin:8px 0">Assign up to 4 chained skills per key (LMB holds your basic attack). Toggle <b>Macro</b> vs. <b>Manual</b> per key — changes update the Live Min-Max Preview on the right instantly.</div>';

    // Key Chains Grid (Current vs TC)
    html += '<table class="sktbl"><tr><th>Key</th><th>Mode</th><th>Current Chain</th><th>TC Chain (up to 4 skills; LMB = 1)</th></tr>';
    allKeys.forEach(k => {
      const isLmb = (k === 'LMB');
      const bArr = (baseLay.keys && baseLay.keys[k]) || [];
      const tArr = (curLay.keys && curLay.keys[k]) || [];
      const isMacro = macroSet.has(k);
      const wasMacro = (baseLay.macroOrder || []).includes(k);
      const kDirty = JSON.stringify(bArr) !== JSON.stringify(tArr) || isMacro !== wasMacro;
      const maxSlots = isLmb ? 1 : 4;
      let tcSelHtml = '<div class="' + (isLmb ? '' : 'macro-chain-grid') + '">';
      for(let i = 0; i < maxSlots; i++){
        const val = tArr[i] || '';
        const sDirty = (bArr[i] || '') !== val;
        tcSelHtml += '<select class="tc-sel' + (sDirty ? ' tc-dirty' : '') + '" style="min-width:110px" data-tc-key="' + esc(k) + '|' + i + '">'
          + skillOpts.map(nm => '<option value="' + esc(nm) + '"' + (nm === val ? ' selected' : '') + '>' + (nm ? esc(nm) : '—') + '</option>').join('')
          + '</select>';
      }
      tcSelHtml += '</div>';
      html += '<tr>'
        + '<td><kbd class="kbd">' + esc(k) + '</kbd></td>'
        + '<td>' + (isLmb ? '<span class="badge">Basic</span>' : '<button type="button" class="badge ' + (isMacro ? 'badge-ok' : '') + (isMacro !== wasMacro ? ' tc-dirty' : '') + '" data-tc-key-mode="' + esc(k) + '">' + (isMacro ? 'RMB Macro' : 'Manual') + '</button>') + '</td>'
        + '<td class="muted">' + (bArr.length ? esc(bArr.join(' → ')) : '—') + '</td>'
        + '<td' + (kDirty ? ' style="background:rgba(245,158,11,.05)"' : '') + '>' + tcSelHtml + '</td>'
        + '</tr>';
    });
    // Spacebar CC-Break row
    const spDirty = (curLay.spaceSkill || '') !== (baseLay.spaceSkill || '');
    html += '<tr><td><kbd class="kbd">Space</kbd></td><td><span class="badge badge-ok">CC-Break</span></td>'
      + '<td class="muted">' + esc(baseLay.spaceSkill || 'Auto') + '</td>'
      + '<td><select class="tc-sel' + (spDirty ? ' tc-dirty' : '') + '" id="tcSpaceSkill">'
        + skillOpts.map(nm => '<option value="' + esc(nm) + '"' + (nm === (curLay.spaceSkill || '') ? ' selected' : '') + '>' + (nm ? esc(nm) : 'Auto') + '</option>').join('')
      + '</select></td></tr>';
    html += '</table>';

    // RMB Macro Sequence Order
    const mOrd = curLay.macroOrder || [];
    html += '<div style="margin-top:12px;padding-top:10px;border-top:1px solid var(--line)">'
      + '<div style="font-size:12px;color:var(--gold2);font-weight:600;margin-bottom:6px">Held RMB Macro Sequence</div>'
      + '<div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center">'
      + (mOrd.length ? mOrd.map((mk, idx) =>
          '<span class="badge badge-ok">' + (idx + 1) + '. <kbd class="kbd">' + esc(mk) + '</kbd> ' + esc(((curLay.keys && curLay.keys[mk]) || []).join(' → ')) + '</span>'
        ).join('<span class="muted">→</span>') : '<span class="muted">No keys in RMB macro. Click Manual on any key above to add it.</span>')
      + '</div></div></div>';

    return html;
  },

  bindSkillPanelMacro(){
    const root = $('#rotPane');
    if(!root || !state.tc || !state.tc.layout) return;
    const on = (sel, ev, fn) => { const el = root.querySelector(sel); if(el) el[ev] = fn; };
    on('#tcHoldWeave', 'onchange', e => { state.tc.combat.holdLmbRmb = e.target.checked; this.scheduleLive(); });
    on('#tcMacroDelay', 'onchange', e => { state.tc.combat.macroDelayMs = Number(e.target.value); this.scheduleLive(); });
    on('#tcUseSpace', 'onchange', e => { state.tc.combat.useSpaceCcBreak = e.target.checked; this.scheduleLive(); });
    on('#tcReactMs', 'oninput', e => { state.tc.combat.reactionMs = clamp(e.target.value, 50, 1500); this.scheduleLive(); });
    on('#tcSpaceSkill', 'onchange', e => { state.tc.layout.spaceSkill = e.target.value; this.scheduleLive(); });
    on('#btnMacroReset', 'onclick', () => this.resetLayout());

    root.querySelectorAll('[data-tc-key]').forEach(el => {
      el.onchange = () => {
        const [k, idxStr] = el.dataset.tcKey.split('|');
        const idx = Number(idxStr);
        if(!state.tc.layout.keys) state.tc.layout.keys = {};
        const arr = (state.tc.layout.keys[k] || []).slice();
        arr[idx] = el.value;
        state.tc.layout.keys[k] = arr.filter(Boolean);
        el.classList.add('tc-dirty');
        this.scheduleLive();
      };
    });

    root.querySelectorAll('[data-tc-key-mode]').forEach(el => {
      el.onclick = () => {
        const k = el.dataset.tcKeyMode;
        const ord = (state.tc.layout.macroOrder || []).slice();
        const pos = ord.indexOf(k);
        if(pos >= 0) ord.splice(pos, 1); else ord.push(k);
        state.tc.layout.macroOrder = ord;
        root.innerHTML = this.renderSkillPanelMacro(state.data);
        this.bindSkillPanelMacro();
        this.scheduleLive();
      };
    });

    on('#btnMacroOpt', 'onclick', async () => {
      const btn = root.querySelector('#btnMacroOpt');
      if(btn){ btn.disabled = true; btn.textContent = 'Optimizing…'; }
      try {
        const payload = this.buildLivePayload({ iterations: 6 });
        const r = await api('/api/sim/optimize', { method: 'POST', headers: JSONH, body: JSON.stringify(payload) });
        if(r.jobId){
          // Poll until complete
          for(let i = 0; i < 60; i++){
            await new Promise(ok => setTimeout(ok, 400));
            const st = await api('/api/sim/status?jobId=' + encodeURIComponent(r.jobId));
            if(st.status === 'done' && st.result){
              const best = st.result.bestLayout || st.result.recommendedLayout;
              if(best){
                state.tc.layout = clone(best);
                root.innerHTML = this.renderSkillPanelMacro(state.data);
                this.bindSkillPanelMacro();
                this.scheduleLive(true);
                toast('Applied optimal macro layout to TC');
              } else {
                toast('Current layout is already optimal');
              }
              break;
            }
            if(st.status === 'error') throw new Error(st.error || 'Optimize failed');
          }
        }
      } catch(e){ toast(e.message, true); }
      finally {
        const b2 = root.querySelector('#btnMacroOpt');
        if(b2){ b2.disabled = false; b2.textContent = 'Find Optimal Setup'; }
      }
    });
  },

  // === TAB 5: DAEVANION TC ===
  enhanceDaevanion(root, d){
    if(!root || !d || !d.daevCompare || !state.tc) return;
    const boards = d.daevCompare.boards || [];
    root.querySelectorAll('details.dboard').forEach((dt, bi) => {
      const b = boards[bi];
      if(!b) return;
      const dirty = this.isBoardDirty(b.name);
      const baseMap = state.tc.daevBase[b.name] || {};
      const tcMap = state.tc.daev[b.name] || {};
      const hasNodes = b.nodes && b.nodes.length > 0;
      const tcOpenCount = hasNodes
        ? Object.values(tcMap).filter(Boolean).length
        : Number(state.tc.daevCount[b.name] || b.open || 0);

      // Inject compact Current vs TC bar into summary
      const nums = dt.querySelector('.dbnums');
      if(nums && !dt.querySelector('.daev-tc-bar')){
        const bar = document.createElement('div');
        bar.className = 'daev-tc-bar';
        bar.style.cssText = 'display:flex;align-items:center;gap:8px;margin-top:6px;font-size:11.5px;flex-wrap:wrap';
        bar.innerHTML = '<span class="badge ' + (dirty ? 'badge-tc' : '') + '">TC ' + tcOpenCount + ' / ' + b.total + '</span>'
          + (!hasNodes ? '<label class="muted">TC Nodes <input type="number" min="0" max="' + b.total + '" step="1" class="tc-inp sm' + (dirty ? ' tc-dirty' : '') + '" data-tc-daev-cnt="' + esc(b.name) + '" value="' + tcOpenCount + '"></label>' : '<span class="muted">Click any node in the grid to toggle TC</span>')
          + '<button type="button" class="tc-reset" data-tc-daev-reset="' + esc(b.name) + '"' + (dirty ? '' : ' disabled') + '>↺</button>';
        nums.after(bar);
        bar.querySelectorAll('input,button').forEach(x => x.addEventListener('click', e => e.stopPropagation()));
      }

      // Wire clickable nodes
      if(hasNodes){
        const nodeEls = dt.querySelectorAll('.dgrid .dn:not(.empty)');
        b.nodes.forEach((n, idx) => {
          const el = nodeEls[idx];
          if(!el || n.start) return;
          const nid = String(n.id != null ? n.id : (n.row + ':' + n.col + ':' + idx));
          const was = !!baseMap[nid];
          const now = !!tcMap[nid];
          el.classList.add('clickable');
          el.classList.toggle('tc-add', !was && now);
          el.classList.toggle('tc-rm', was && !now);
          el.onclick = () => {
            state.tc.daev[b.name][nid] = !state.tc.daev[b.name][nid];
            render();
            this.scheduleLive();
          };
        });
      }
    });

    root.querySelectorAll('[data-tc-daev-cnt]').forEach(el => {
      el.oninput = () => {
        const bn = el.dataset.tcDaevCnt;
        const b = boards.find(x => x.name === bn);
        state.tc.daevCount[bn] = clamp(el.value, 0, b ? b.total : 100);
        el.classList.toggle('tc-dirty', state.tc.daevCount[bn] !== state.tc.daevCountBase[bn]);
        this.scheduleLive();
      };
    });
    root.querySelectorAll('[data-tc-daev-reset]').forEach(el => {
      el.onclick = () => this.resetBoard(el.dataset.tcDaevReset);
    });
  },

  wireGlobal(){
    const liveBtn = $('#btnLiveToggle');
    if(liveBtn) liveBtn.onclick = () => this.toggleLivePanel();
    const bg = $('#liveBackdrop');
    if(bg) bg.onclick = () => this.setDrawer(false);
    const scClose = $('#scClose');
    if(scClose) scClose.onclick = () => { $('#shortcutsModal').style.display = 'none'; };
    const scModal = $('#shortcutsModal');
    if(scModal) scModal.onclick = e => { if(e.target === scModal) scModal.style.display = 'none'; };

    document.addEventListener('keydown', e => {
      const tag = (document.activeElement && document.activeElement.tagName) || '';
      if(['INPUT','SELECT','TEXTAREA'].includes(tag)) return;
      if(e.metaKey || e.ctrlKey || e.altKey) return;
      if(e.key === 'l' || e.key === 'L'){ e.preventDefault(); this.toggleLivePanel(); }
      else if(e.key === 'r' || e.key === 'R'){
        if(state.data && this.countDirty() > 0){ e.preventDefault(); this.resetAll(); }
      } else if(e.key === '?'){
        e.preventDefault();
        const m = $('#shortcutsModal');
        if(m) m.style.display = m.style.display === 'grid' ? 'none' : 'grid';
      } else if(e.key === 'Escape'){
        this.setDrawer(false);
        const m = $('#shortcutsModal');
        if(m) m.style.display = 'none';
      }
    });
  },
};

window.StudioTC = StudioTC;
StudioTC.wireGlobal();
})();
