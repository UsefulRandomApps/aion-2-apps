"""Aion 2 Build Simulator — Phase 1 Core Formula & Discrete-Event Engine.

Standalone module (does not modify aion2_minmax.py). Implements:
- Exact Season 2 Aion 2 damage formula (additive Damage Boost pile, 1.0x Double Chance,
  atkRatio + flatDmg skill-level scaling, Defense - Penetration once per skill use,
  50% boss Crit cap / 100% Stagger Crit, PvP Dec 23 2026 scaling, Defense-ignoring DoTs).
- 50 ms Combat Speed step quantization (100 ms floor, 14-25 ms press jitter, no 60% cap).
- heapq discrete-event timeline with integrated held LMB + RMB weaving, 4-deep key chains
  (1-8, Q, E, RMB; >= 10 ms macro step), per-buff uptime tracking, proc/reset nesting,
  Stagger/Exhaust windows, and reactive Spacebar CC-break (Defiance).
- Quality-first performance architecture: SplitMix64 Common Random Numbers (CRN) Monte Carlo,
  95% confidence intervals, ProcessPoolExecutor multi-core workers, content-addressed LRU
  cache, and progressive wave callbacks.

Every unconfirmed mechanic is declared in TUNABLES with its confidence level and source.
"""

from __future__ import annotations

import hashlib
import heapq
import json
import math
import os
import re
import zlib
from collections import OrderedDict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, fields, asdict, replace
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

# Worker processes import this module independently; keep them on the same root modules.
import importlib.util as _importlib_util
import sys as _sys

_engine_root = Path(__file__).resolve().parent
_specialty_path = _engine_root / "specialty_fixes.py"
_loaded_specialty = _sys.modules.get("specialty_fixes")
if _specialty_path.is_file():
    _engine_root_str = str(_engine_root)
    _sys.path[:] = [_engine_root_str] + [entry for entry in _sys.path if entry != _engine_root_str]
    if _loaded_specialty is None or not getattr(_loaded_specialty, "__file__", None) or Path(_loaded_specialty.__file__).resolve() != _specialty_path:
        _spec = _importlib_util.spec_from_file_location("specialty_fixes", str(_specialty_path))
        _loaded_specialty = _importlib_util.module_from_spec(_spec)
        _sys.modules["specialty_fixes"] = _loaded_specialty
        try:
            _spec.loader.exec_module(_loaded_specialty)
        except BaseException:
            _sys.modules.pop("specialty_fixes", None)
            raise
from specialty_fixes import ParsedSpecialty, parse_skill_specialties, describe_passive, combat_stat_values, _COMBAT_STAT_NAMES


# ---------------------------------------------------------------------------
# Explicit Tunables Registry (never hard-coded as unacknowledged truth)
# ---------------------------------------------------------------------------
TUNABLES: Dict[str, Dict[str, Any]] = {
    'evasion_base_pct': {'value': 5.0, 'confidence': 'unknown_tunable', 'source': 'Estimate: chance to evade an incoming attack that was not blocked or parried'},
    'multi_hit_chance_1': {'value': 0.2, 'confidence': 'community_tested', 'source': 'Public formula: 20% base chance plus Multi-Hit Chance'},
    'multi_hit_chance_2': {'value': 0.474, 'confidence': 'community_tested', 'source': 'Calibrated combat records: chance to continue to extra hit 2, plus Multi-Hit Chance'},
    'multi_hit_chance_3': {'value': 0.385, 'confidence': 'community_tested', 'source': 'Calibrated combat records: chance to continue to extra hit 3, plus Multi-Hit Chance'},
    'multi_hit_chance_4': {'value': 0.385, 'confidence': 'community_tested', 'source': 'Calibrated combat records: chance to continue to extra hit 4, plus Multi-Hit Chance'},
    'chain_window_sec': {'value': 3.0, 'confidence': 'unknown_tunable', 'source': 'Estimate: a chain restarts if its next stage is not used within this window'},
    'boss_hit_interval_sec': {'value': 5.0, 'confidence': 'unknown_tunable', 'source': 'Estimate: seconds between enemy attacks on the player; calibrated against observed Fury uptime'},
    'off_tank_hit_rate_mult': {'value': 0.45, 'confidence': 'unknown_tunable', 'source': 'Estimate: fraction of enemy attacks that reach a player who is not tanking'},
    'block_boss_resistance': {'value': 1900.0, 'confidence': 'unknown_tunable', 'source': "Estimate: enemy Block Penetration/Accuracy subtracted from the player's Block rating"},
    'block_pct_per_100': {'value': 1.6, 'confidence': 'unknown_tunable', 'source': 'Estimate: block chance percentage points per 100 effective Block'},
    'block_chance_cap_pct': {'value': 50.0, 'confidence': 'community_tested', 'source': 'Community reports: automatic block/parry chance cap'},
    'block_damage_reduction_pct': {'value': 30.0, 'confidence': 'unknown_tunable', 'source': 'Estimate: incoming damage prevented by a successful block; varies with gear grade'},
    'passive_unknown_step_pct': {'value': 4.5, 'confidence': 'unknown_tunable', 'source': 'Estimate: per-level increase as percent of level-1 value for passives without published scaling'},
    'consumable_candy_damage_pct': {'value': 0.0, 'confidence': 'unknown_tunable', 'source': 'Estimate: Holiday Candy Cane stats are unpublished; no damage bonus is assumed'},
    "multi_hit_extra_ratio": {
        "value": 0.10,
        "confidence": "community_tested",
        "source": "aion2maps.com Global client tests (~10% of (Wpn+Atk)*(1+AtkInc)*SkillMult per extra hit; Inven notes 2%-14% variance)",
    },
    "perfect_bonus_ratio": {
        "value": 0.10,
        "confidence": "community_tested",
        "source": "aion2maps.com Global client tests (~10% of (MaxAtk+Atk)*(1+WpnDmgBoost)*SkillMult on Perfect)",
    },
    "parry_damage_mult": {
        "value": 0.50,
        "confidence": "community_tested",
        "source": "aion2maps.com & Grobs testing (parried/blocked PvE hit deals ~50% damage)",
    },
    "parry_slope_per_100_acc_deficit": {
        "value": 0.08,
        "confidence": "unknown_tunable",
        "source": "Unconfirmed slope below boss parry-free Accuracy cap; needs in-game NotMeter test",
    },
    "pvp_defense_factor": {
        "value": 0.075,
        "confidence": "community_tested",
        "source": "aion2maps.com (sources split between 5% and 10% of Defense per skill use in PvP)",
    },
    "pvp_global_damage_mult": {
        "value": 0.50,
        "confidence": "confirmed",
        "source": "NCSoft Global patch notes (Dec 23, 2026): ~50% PvP damage reduction for all classes",
    },
    "stagger_exhaust_damage_mult": {
        "value": 1.00,
        "confidence": "unknown_tunable",
        "source": "100% Crit during Stagger is confirmed; any extra flat Exhaust multiplier needs boss log calibration",
    },
    "dot_tick_interval_sec": {
        "value": 2.0,
        "confidence": "unknown_tunable",
        "source": "Unconfirmed exact DoT tick cadence; needs 30s NotMeter dummy test",
    },
    "dot_snapshot_buffs": {
        "value": False,
        "confidence": "unknown_tunable",
        "source": "Unconfirmed whether DoTs snapshot buffs on cast or evaluate dynamically per tick",
    },
    "press_jitter_min_ms": {
        "value": 14.0,
        "confidence": "community_tested",
        "source": "aion2maps.com Combat Speed calculator (14-25 ms per-press delay)",
    },
    "press_jitter_max_ms": {
        "value": 25.0,
        "confidence": "community_tested",
        "source": "aion2maps.com Combat Speed calculator (14-25 ms per-press delay)",
    },
    "default_skill_cancel_ms": {
        "value": 400.0,
        "confidence": "unknown_tunable",
        "source": "Median base cancel time across aion2maps Gladiator table (350-450 ms) for skills without measured frames",
    },
    "default_lmb_cancel_ms": {
        "value": 350.0,
        "confidence": "unknown_tunable",
        "source": "Base basic-attack swing duration before Combat Speed quantization (cannot cancel into itself faster than 100 ms)",
    },
    "charge_overhead_ms": {
        "value": 55.0,
        "confidence": "community_tested",
        "source": "aion2maps.com Combat Speed calculator (+55 ms before 50 ms ceil on charged skills)",
    },
    "player_cc_break_reaction_ms": {
        "value": 250.0,
        "confidence": "unknown_tunable",
        "source": "Tunable human Spacebar reaction time when breaking boss or PvP CC",
    },
    "rear_crit_bonus_pct": {
        "value": 5.0,
        "confidence": "community_tested",
        "source": "aion2maps.com Global fight logs (rear hits crit 3-10 percentage points more often than front)",
    },
}


# ---------------------------------------------------------------------------
# Class Metadata & Confirmed Control Rules
# ---------------------------------------------------------------------------
CLASS_LMB_BASIC: Dict[str, str] = {
    "templar": "Vicious Strike",
    "gladiator": "Keen Strike",
    "assassin": "Quick Slice",
    "ranger": "Snipe",
    "sorcerer": "Flame Arrow",
    "spiritmaster": "Cold Shock",
    "cleric": "Earth's Retribution",
    "chanter": "Onslaught",
    "brawler": "Flurry",
}

CLASS_COMBO_CHAINS: Dict[str, Dict[str, Dict[str, Any]]] = {
    "templar": {
        "Vicious Strike": {"stages": ["Decisive Strike", "Desperate Strike"], "extra": {"Threatening Blow": "Threatening Blow"}},
        "Pummel": {"stages": ["Punishing Strike"]},
    },
    "gladiator": {
        "Keen Strike": {"stages": ["Rupture Strike", "Wrathful Strike"], "extra": {"Reckless Strike": "Reckless Strike"}},
        "Rending Blow": {"stages": ["Smashing Blow"]},
    },
    "assassin": {
        "Quick Slice": {"stages": ["Breaking Slice", "Swift Slice"]},
        "Savage Roar": {"stages": ["Savage Back Kick"]},
    },
    "ranger": {
        "Snipe": {"stages": ["Rapid Fire", "Spiral Arrow"], "extra": {"Tempest Arrow": "Tempest Arrow"}},
    },
    "sorcerer": {
        "Flame Arrow": {"stages": ["Burst", "Pyroclasm"]},
        "Ice Chain": {"stages": ["Cold Wave"]},
    },
    "spiritmaster": {
        "Cold Shock": {"stages": ["Vacuum Explosion", "Earth Tremor"]},
        "Combustion": {"stages": [], "extra": {"Ashy Call": "Ashy Call"}},
    },
    "cleric": {
        "Earth's Retribution": {"stages": ["Thunder and Lightning", "Discharge"]},
        "Judgment Thunder": {"stages": ["Divine Punishment"]},
    },
    "chanter": {
        "Onslaught": {"stages": ["Resonance Crush", "Bolt Crush"], "extra": {"Storm Chain": "Storm Chain"}},
        "Incandescent Blow": {"stages": ["Bursting Blow"]},
    },
    "brawler": {
        "Flurry": {"stages": ["Torrent", "Beatdown"]},
        "Roundhouse": {"stages": ["Cross Hook", "Haymaker"]},
        "Flash Step": {"stages": ["Hurricane Kick"]},
        "Discharge Energy": {"stages": []},
    },
}

# User-confirmed mandatory manual dash & pull skills (never auto-placed in RMB macro)
LOCKED_MANUAL_DASHES: Dict[str, set] = {
    "templar": {"Poach", "Doom Shield", "Shield Rush"},
    "gladiator": {"Ruinous Blow", "Leaping Slam", "Rush Strike"},
    "assassin": {"Flash Slice", "Infiltrate"},
    "ranger": {"Retreating Slash"},
    "sorcerer": {"Firebomb", "Curse: Tree", "Curse: Old Tree"},
    "spiritmaster": set(),
    "cleric": set(),
    "chanter": {"Rushing Smash"},
    "brawler": {"Whirlwind", "Shoulder Tackle", "Surging Cleave", "Quake", "Flash Step"},
}

# Skills bound to Spacebar by default as reactive CC-breaks (never in macro/chains, 0 DPS)
SPACEBAR_CC_BREAK_SKILLS = {"Defiance"}
# Classes whose attacks mostly land from the front (front %, back %).
FRONT_POSITION_CLASSES = {"templar": (.82, .09), "brawler": (.80, .10)}

# Measured base animation-cancel times in ms from aion2maps.com Combat Speed table
MEASURED_CANCEL_MS: Dict[str, float] = {
    "Rending Blow": 350.0,
    "Overhead Slam": 400.0,
    "Smashing Blow": 350.0,
    "Upward Strike": 150.0,
    "Rage Burst": 400.0,
    "Ruinous Blow": 450.0,
    "Wave Armor": 550.0,
    "Keen Strike": 100.0,
    "Rupture Strike": 100.0,
    "Leaping Slam": 550.0,
}


# ---------------------------------------------------------------------------
# Fast Deterministic RNG (SplitMix64) for Common Random Numbers (CRN)
# ---------------------------------------------------------------------------
class _SkillRandomStreams:
    """Independent random stream per skill so one changed skill does not desynchronize paired simulations."""
    __slots__ = ("base", "seed", "streams", "active")

    def __init__(self, base: "SplitMix64") -> None:
        self.base = base
        self.seed = base._state
        self.streams: Dict[str, "SplitMix64"] = {}
        self.active = base

    def select(self, name: str) -> None:
        st = self.streams.get(name)
        if st is None:
            st = SplitMix64(self.seed ^ (zlib.crc32(name.encode("utf-8")) * 0x9E3779B97F4A7C15))
            self.streams[name] = st
        self.active = st

    def random(self) -> float:
        return self.active.random()

    def uniform(self, lo: float, hi: float) -> float:
        return self.active.uniform(lo, hi)

    def next_u64(self) -> int:
        return self.active.next_u64()


class SplitMix64:
    """Fast, reproducible 64-bit PRNG for paired CRN Monte Carlo streams."""

    __slots__ = ("_state",)

    def __init__(self, seed: int) -> None:
        self._state = seed & 0xFFFFFFFFFFFFFFFF

    def next_u64(self) -> int:
        self._state = (self._state + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        z = self._state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
        return (z ^ (z >> 31)) & 0xFFFFFFFFFFFFFFFF

    def random(self) -> float:
        return (self.next_u64() >> 11) * (1.0 / 9007199254740992.0)

    def uniform(self, lo: float, hi: float) -> float:
        return lo + (hi - lo) * self.random()


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class CombatStats:
    """Full Aion 2 Season 2 character combat stats."""

    weapon_min: float = 420.0
    weapon_max: float = 520.0
    attack: float = 2200.0
    attack_bonus: float = 250.0
    attack_increase_pct: float = 12.0
    pve_attack: float = 180.0
    boss_attack: float = 150.0
    weapon_damage_boost_pct: float = 18.0
    power_shard_boost_pct: float = 0.0
    power_shard_bonus: float = 0.0
    power_shards_active: bool = False
    damage_boost_pct: float = 35.0
    pve_damage_boost_pct: float = 25.0
    pvp_damage_boost_pct: float = 10.0
    boss_damage_boost_pct: float = 15.0
    species_damage_boost_pct: float = 0.0
    front_attack_flat: float = 0.0
    back_attack_flat: float = 0.0
    front_attack_dmg_boost_pct: float = 0.0
    back_attack_dmg_boost_pct: float = 0.0
    critical_hit: float = 1500.0
    critical_hit_increase_pct: float = 0.0
    front_crit_hit: float = 0.0
    back_crit_hit: float = 0.0
    critical_attack_flat: float = 0.0
    critical_damage_boost_pct: float = 20.0
    double_chance_pct: float = 22.0
    perfect_chance_pct: float = 10.0
    multi_hit_chance_pct: float = 12.0
    penetration: float = 400.0
    accuracy: float = 950.0
    accuracy_bonus: float = 100.0
    pve_accuracy: float = 150.0
    pvp_accuracy: float = 80.0
    combat_speed_pct: float = 35.0
    cooldown_reduction_pct: float = 15.0
    mp_cost_reduction_pct: float = 10.0
    max_mp: float = 4500.0
    mp_regen_per_sec: float = 38.0
    # Defensive stats (for EHP / tankiness scoring)
    hp: float = 32000.0
    defense: float = 9500.0
    block: float = 1200.0
    pve_tolerance_pct: float = 25.0
    pvp_tolerance_pct: float = 15.0


@dataclass(slots=True)
class TargetProfile:
    """Boss, Training Dummy, Trash, or PvP target profile."""

    id: str
    name: str
    category: str = "boss"
    level: int = 76
    is_boss: bool = True
    is_pvp: bool = False
    cc_immune: bool = True
    cc_allowed_during_stagger: bool = True
    targets: int = 1
    defense: float = 19900.0
    damage_tolerance_pct: float = 96.0
    crit_damage_tolerance_pct: float = 7.5
    double_resist_pct: float = 7.0
    crit_hit_resist: float = 1115.0
    crit_for_50_pct: float = 1615.0
    accuracy_no_parry: float = 850.0
    evasion: float = 0.0
    block: float = 0.0
    level_factor: float = 0.69
    front_pct: float = 0.30
    back_pct: float = 0.43
    stagger_enabled: bool = True
    stagger_gauge_hp: float = 750.0
    stagger_exhaust_dur_sec: float = 8.0
    stagger_cooldown_sec: float = 45.0
    player_cc_mechanics: List[Dict[str, Any]] = field(default_factory=list)
    incoming_dps: float = 4500.0
    perfect_resist_pct: float = 0.0
    damage_reduction_pct: float = 0.0

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "TargetProfile":
        pos = d.get("defaultPositional") or {}
        stg = d.get("stagger") or {}
        return cls(
            id=str(d.get("id") or "custom"),
            name=str(d.get("name") or "Custom Target"),
            category=str(d.get("category") or "boss"),
            level=int(d.get("level") or 75),
            is_boss=bool(d.get("isBoss", True)),
            is_pvp=bool(d.get("isPvP", False)),
            cc_immune=bool(d.get("ccImmune", True)),
            cc_allowed_during_stagger=bool(d.get("ccAllowedDuringStagger", True)),
            targets=int(d.get("targets") or 1),
            defense=float(d.get("defense") or 0.0),
            damage_tolerance_pct=float(d.get("damageTolerancePct") or 0.0),
            crit_damage_tolerance_pct=float(d.get("critDamageTolerancePct") or 0.0),
            double_resist_pct=float(d.get("doubleResistPct") or 0.0),
            crit_hit_resist=float(d.get("critHitResist") or 0.0),
            crit_for_50_pct=float(d.get("critFor50Pct") or 500.0),
            accuracy_no_parry=float(d.get("accuracyNoParry") or 0.0),
            evasion=float(d.get("evasion") or 0.0),
            block=float(d.get("block") or 0.0),
            level_factor=float(d.get("levelFactor") or 1.0),
            front_pct=float(pos.get("frontPct", 0.30)),
            back_pct=float(pos.get("backPct", 0.43)),
            stagger_enabled=bool(stg.get("enabled", False)),
            stagger_gauge_hp=float(stg.get("gaugeHp") or 0.0),
            stagger_exhaust_dur_sec=float(stg.get("exhaustDurationSec") or 8.0),
            stagger_cooldown_sec=float(stg.get("cooldownSec") or 45.0),
            player_cc_mechanics=list(d.get("playerCcMechanics") or []),
            incoming_dps=float(d.get("incomingDps") or 0.0),
            damage_reduction_pct=float(d.get("damageReductionPct") or 0.0),
        )


@dataclass(slots=True)
class ScenarioConfig:
    """Fight duration, uptime/movement phases, and tunable overrides."""

    duration_sec: float = 120.0
    hold_lmb_rmb: bool = True
    macro_delay_ms: int = 10
    use_space_cc_break: bool = True
    front_pct_override: Optional[float] = None
    back_pct_override: Optional[float] = None
    # List of (start_sec, end_sec) downtime/movement windows where player cannot attack
    movement_windows: List[Tuple[float, float]] = field(default_factory=list)
    tunable_overrides: Dict[str, Any] = field(default_factory=dict)
    # Legacy engine calls remain unchanged; application scenarios set these explicitly.
    consumables: Optional[Any] = False
    party_buffs: bool = False
    position: str = "target"  # target | auto | front | back | mixed
    incoming_pressure: str = "auto"  # auto | tank | off_tank | none
    boss_hit_interval_sec: Optional[float] = None
    kills_per_minute: float = 0.0
    enable_passives: bool = True


@dataclass(slots=True)
class ResolvedSkill:
    """Skill resolved at its active level + selected specialties."""

    name: str
    category: str
    level: int
    cooldown: float
    mp_cost: float
    cast_time_sec: float
    base_cancel_ms: float
    atk_ratio_pct: float
    flat_dmg: float
    num_hits: int
    targets: int
    charges: int
    stagger_value: float
    is_dot: bool
    dot_duration_sec: float
    is_stagger_window_only: bool
    is_spacebar_cc_break: bool
    is_dash_or_pull: bool
    is_on_use_limited_defensive: bool
    is_cc_skill: bool
    cc_weight: float
    triggers: List[str]
    triggered_by: List[str]
    resets: List[str]
    buffs: List[Dict[str, Any]]
    debuffs: List[Dict[str, Any]]
    # Specialty raw-stat modifiers
    skill_dmg_pct: float = 0.0
    skill_multi_hit_pct: float = 0.0
    skill_crit_pct: float = 0.0
    back_attack_dmg_pct: float = 0.0
    conditional_cc_dmg_pct: float = 0.0
    charge_bonus_pct: float = 0.0
    pve_tol_pct: float = 0.0
    pvp_tol_pct: float = 0.0
    shield_hp_pct: float = 0.0
    heal_hp_pct: float = 0.0
    block_flat: float = 0.0
    mp_restore_base: float = 0.0
    cross_skill_cdr: List[Tuple[str, float]] = field(default_factory=list)
    adds_chain_stage: Optional[str] = None
    cc_immune_dmg_pct: float = 0.0
    single_target_dmg_pct: float = 0.0
    guaranteed_crit: bool = False
    ignore_parry: bool = False
    mp_cost_mult: float = 1.0
    mp_restore_pct: float = 0.0
    mp_restore_flat: float = 0.0
    self_speed_pct: float = 0.0
    perfect_pct: float = 0.0
    trigger_skills: List[Tuple[str, float]] = field(default_factory=list)
    reset_chances: List[Tuple[str, float]] = field(default_factory=list)
    cooldown_immune: bool = False
    requires_cc: bool = False
    amplify: List[Tuple[str, float, str]] = field(default_factory=list)
    usage_class: str = "macro"  # "spacebar" | "manual" | "macro"
    usage_role: str = "Macro"
    consecutive_bonus: bool = False
    consecutive_buff_after: int = 0
    consecutive_buff_name: str = ""
    consecutive_buffs: List[Tuple[str, float, float]] = field(default_factory=list)
    guaranteed_multi_hit: bool = False
    extra_dot: Optional[Dict[str, float]] = None
    extra_stage_damage: Dict[str, float] = field(default_factory=dict)
    block_triggers: List[Tuple[str, float]] = field(default_factory=list)
    block_resets: List[Tuple[str, float]] = field(default_factory=list)
    reaction_buffs: List[Dict[str, Any]] = field(default_factory=list)
    stigma_traits: List[Dict[str, Any]] = field(default_factory=list)
    requires_block: bool = False
    requires_crit: bool = False
    guarantees_block: bool = False
    persistent_aura: bool = False
    front_attack_dmg_pct: float = 0.0
    dot_multiplier: float = 1.0
    dot_target_multiplier: float = 1.0


@dataclass(slots=True)
class BuildSpec:
    """Complete character build passed into the simulator."""

    class_key: str
    stats: CombatStats
    skill_levels: Dict[str, int]  # skill_name -> level (1..20)
    specialties: Dict[str, List[int]] = field(default_factory=dict)  # skill_name -> 1-based spec indices
    # QuickBar key chains: key ("1".."8", "Q", "E", "RMB") -> up to 4 skill names
    key_chains: Dict[str, List[str]] = field(default_factory=dict)
    # Ordered list of keys inside the held RMB macro
    macro_keys: List[str] = field(default_factory=list)
    # Optional manual priority list: [{"skill": name, "timing": "opener_cd"|"between_procs"|"stagger_only"|"hold"}]
    manual_priority: List[Dict[str, str]] = field(default_factory=list)
    # Separate from skill_levels so passive skills are never selected as attacks.
    passive_levels: Optional[Dict[str, int]] = None
    # Permanent passive stats already included in an imported character sheet.
    included_passive_levels: Optional[Dict[str, int]] = None


# ---------------------------------------------------------------------------
# Data Loading Helpers
# ---------------------------------------------------------------------------
_DEFAULT_DATA_DIR = (
    Path(__file__).resolve().parent
    if Path(__file__).resolve().parent.name == "data"
    else Path(__file__).resolve().parent / "data"
)


def load_skills_db(path: Optional[Path] = None) -> Dict[str, Any]:
    p = path or (_DEFAULT_DATA_DIR / "skills_db.json")
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def load_tunables_doc(
    path: Optional[Path] = None,
    overrides_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Load versioned data/tunables.json and merge any user overrides from profiles/."""
    p = Path(path) if path else (_DEFAULT_DATA_DIR / "tunables.json")
    doc: Dict[str, Any] = {"version": "builtin", "tunables": {}, "bossOverrides": {}}
    if p.exists():
        try:
            with open(p, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                doc.update(loaded)
        except Exception:
            pass
    # Ensure every built-in tunable exists with metadata
    merged_t: Dict[str, Dict[str, Any]] = {}
    for k, meta in TUNABLES.items():
        base_entry = dict(meta)
        file_entry = (doc.get("tunables") or {}).get(k)
        if isinstance(file_entry, dict):
            base_entry.update(file_entry)
        base_entry["default"] = base_entry.get("value")
        base_entry["overridden"] = False
        merged_t[k] = base_entry

    boss_ov: Dict[str, Any] = json.loads(json.dumps(doc.get("bossOverrides") or {}))

    if overrides_path and Path(overrides_path).exists():
        try:
            with open(overrides_path, "r", encoding="utf-8") as f:
                uov = json.load(f)
            if isinstance(uov, dict):
                for k, v in (uov.get("tunables") or {}).items():
                    if k in merged_t and v is not None:
                        merged_t[k]["value"] = v
                        merged_t[k]["overridden"] = (v != merged_t[k]["default"])
                for bid, bov in (uov.get("bossOverrides") or {}).items():
                    if not isinstance(bov, dict):
                        continue
                    cur = boss_ov.setdefault(bid, {})
                    if isinstance(bov.get("stagger"), dict):
                        st = dict(cur.get("stagger") or {})
                        st.update(bov["stagger"])
                        cur["stagger"] = st
                    if isinstance(bov.get("playerCcMechanics"), list):
                        cur["playerCcMechanics"] = bov["playerCcMechanics"]
        except Exception:
            pass

    doc["tunables"] = merged_t
    doc["bossOverrides"] = boss_ov
    return doc


def _sync_tunables_from_file() -> None:
    try:
        doc = load_tunables_doc()
        for k, entry in (doc.get("tunables") or {}).items():
            if k in TUNABLES and "value" in entry:
                TUNABLES[k].update(entry)
    except Exception:
        pass


_sync_tunables_from_file()


def load_boss_library(
    path: Optional[Path] = None,
    tunables_path: Optional[Path] = None,
    overrides_path: Optional[Path] = None,
) -> Dict[str, TargetProfile]:
    p = path or (_DEFAULT_DATA_DIR / "boss_library.json")
    with open(p, "r", encoding="utf-8") as f:
        raw = json.load(f)
    tdoc = load_tunables_doc(path=tunables_path, overrides_path=overrides_path)
    bov_map = tdoc.get("bossOverrides") or {}
    out: Dict[str, TargetProfile] = {}
    difficulty_sets = raw.get("difficultyCalibration") or {}
    for k, v in (raw.get("targets") or {}).items():
        merged = dict(v)
        difficulty = merged.get("calibrationDifficulty")
        adjustment = difficulty_sets.get(difficulty) if difficulty else None
        if isinstance(adjustment, dict):
            merged["defense"] = float(merged.get("defense") or 0.0) + float(adjustment.get("defenseAdd", 0.0))
            merged["damageTolerancePct"] = float(merged.get("damageTolerancePct") or 0.0) + float(adjustment.get("damageToleranceAddPct", 0.0))
            merged["damageReductionPct"] = float(adjustment.get("damageReductionPct", 0.0))
        bov = bov_map.get(k)
        if isinstance(bov, dict):
            if isinstance(bov.get("stagger"), dict):
                st = dict(merged.get("stagger") or {})
                st.update(bov["stagger"])
                merged["stagger"] = st
            if isinstance(bov.get("playerCcMechanics"), list):
                merged["playerCcMechanics"] = bov["playerCcMechanics"]
        out[k] = TargetProfile.from_dict(merged)
    return out


# ---------------------------------------------------------------------------
# Exact Season 2 Formulas (Pure Functions for Unit Testing & Verification)
# ---------------------------------------------------------------------------
def quantize_combat_speed_ms(
    base_ms: float,
    combat_speed_pct: float,
    is_charged: bool = False,
    charge_overhead_ms: float = 55.0,
) -> float:
    """Compute real Aion 2 animation time in ms: ceil to 50 ms step, min 100 ms, no 60% cap."""
    denom = max(0.25, 1.0 + combat_speed_pct / 100.0)
    raw = base_ms / denom
    if is_charged:
        raw += charge_overhead_ms
    stepped = math.ceil(raw / 50.0 - 1e-9) * 50.0
    return max(100.0, stepped)


def compute_effective_attack(
    stats: CombatStats,
    weapon_roll: float,
    is_boss: bool,
    is_pvp: bool,
    buff_atk_inc_pct: float = 0.0,
) -> float:
    """Season 2 Attack formula from TW/KR tests & aion2maps.com."""
    wpn_mult = 1.0 + stats.weapon_damage_boost_pct / 100.0
    shard_mult = (1.0 + stats.power_shard_boost_pct / 100.0) if stats.power_shards_active else 1.0
    atk_inc = 1.0 + (stats.attack_increase_pct + buff_atk_inc_pct) / 100.0
    core = ((weapon_roll + stats.attack) * wpn_mult * shard_mult + stats.attack_bonus) * atk_inc
    pve_atk = 0.0 if is_pvp else stats.pve_attack
    boss_atk = stats.boss_attack if (is_boss and not is_pvp) else 0.0
    shard_flat = stats.power_shard_bonus if stats.power_shards_active else 0.0
    return core + pve_atk + boss_atk + shard_flat


def compute_crit_chance(
    stats: CombatStats,
    target: TargetProfile,
    positional: str,
    is_staggered: bool,
    skill_crit_pct: float = 0.0,
    buff_crit_points: float = 0.0,
    rear_crit_bonus_pct: float = 5.0,
) -> float:
    """Confirmed 50% boss crit cap; 100% crit during Stagger/Exhaust."""
    if is_staggered:
        return 1.0
    eff_crit = stats.critical_hit * (1.0 + stats.critical_hit_increase_pct / 100.0) + buff_crit_points
    if positional == "front":
        eff_crit += stats.front_crit_hit
    elif positional == "back":
        eff_crit += stats.back_crit_hit
    gap = eff_crit - target.crit_hit_resist
    # 10% per 100 points above target's Crit Resist (PvP ~6% per 100 resist is already reflected in resist)
    chance = max(0.0, gap * 0.001) + skill_crit_pct / 100.0
    if positional == "back":
        chance += rear_crit_bonus_pct / 100.0
    # Hard 50% cap against Expedition/Transcendence bosses and PvP players
    return min(0.50, max(0.0, chance))


def _cached_restore(desc: str) -> List[Tuple[str, float]]:
    out = []
    for m in re.finditer(r"restores?\s+(\d+(?:\.\d+)?)\s+(MP|Rage)(?:\s+and\s+Stamina)?\s+once\s+on\s+(?:Block|Parry)", desc, re.I):
        out.append((m.group(2).lower(), float(m.group(1))))
    return out


def compute_block_chance(block: float, overrides: Optional[Dict[str, Any]] = None) -> float:
    """Estimated automatic block/parry chance from the Block rating."""
    ov = overrides or {}
    resistance = float(_resolve_tunable("block_boss_resistance", ov))
    slope = float(_resolve_tunable("block_pct_per_100", ov))
    cap = float(_resolve_tunable("block_chance_cap_pct", ov)) / 100.0
    # Use a continuous curve so stacking Block always improves the chance below the cap.
    effective = max(0.0, float(block))
    if effective <= 0.0:
        return 0.0
    linear = effective * slope / 10000.0
    # Enemy penetration reduces the chance; the reduction is proportional at low Block.
    adjusted = linear * effective / (effective + resistance)
    return max(0.0, min(cap, adjusted))


def compute_parry_chance(
    stats: CombatStats,
    target: TargetProfile,
    positional: str,
    parry_slope_per_100: float = 0.08,
) -> float:
    """Rear hits cannot be parried; Accuracy + AccBonus + PvEAcc eliminates boss parries."""
    if positional == "back" or target.accuracy_no_parry <= 0.0:
        return 0.0
    eff_acc = stats.accuracy + stats.accuracy_bonus + (stats.pvp_accuracy if target.is_pvp else stats.pve_accuracy)
    deficit = target.accuracy_no_parry - eff_acc
    if deficit <= 0.0:
        return 0.0
    return min(0.50, (deficit / 100.0) * parry_slope_per_100)


def compute_damage_boost_multiplier(
    stats: CombatStats,
    target: TargetProfile,
    buff_dmg_boost_pct: float = 0.0,
    buff_pve_boost_pct: float = 0.0,
    buff_pvp_boost_pct: float = 0.0,
    target_tol_down_pct: float = 0.0,
) -> float:
    """Confirmed additive Damage Boost pile minus Target Damage Tolerance."""
    pile = stats.damage_boost_pct + buff_dmg_boost_pct
    if target.is_pvp:
        pile += stats.pvp_damage_boost_pct + buff_pvp_boost_pct
    else:
        pile += stats.pve_damage_boost_pct + buff_pve_boost_pct
        if target.is_boss:
            pile += stats.boss_damage_boost_pct
        pile += stats.species_damage_boost_pct
    eff_tol = max(0.0, target.damage_tolerance_pct - target_tol_down_pct)
    return max(0.05, 1.0 + (pile - eff_tol) / 100.0)


# ---------------------------------------------------------------------------
# Skill Resolution & Classification (Baking In All Confirmed User Rules)
# ---------------------------------------------------------------------------
def _parse_hits(desc: str) -> int:
    m = re.search(r"\((\d+)\s*hits?\)", desc or "", re.I)
    if m:
        return max(1, int(m.group(1)))
    m2 = re.search(r"up to\s*(\d+)\s*times", desc or "", re.I)
    if m2:
        return max(1, int(m2.group(1)))
    return 1


def _parse_mp_restore(desc: str) -> float:
    m = re.search(r"restores?\s*(\d+)\s*mp", desc or "", re.I)
    return float(m.group(1)) if m else 0.0


def _parse_dot_duration(desc: str) -> float:
    m = re.search(r"over\s*(\d+(?:\.\d+)?)\s*s", desc or "", re.I)
    if m:
        return float(m.group(1))
    m2 = re.search(r"for\s*(\d+(?:\.\d+)?)\s*s", desc or "", re.I)
    return float(m2.group(1)) if m2 else 8.0


def _skill_flat_at_level(sk: Dict[str, Any], level: int) -> float:
    """TW/KR testing: skill level increases flat damage while atkRatio stays constant."""
    base_flat = float(sk.get("flatDmg") or 0.0)
    per_lv = float(sk.get("damagePerLevel") or 0.0)
    dmg_base = float(sk.get("damageBase") or 0.0)
    if base_flat <= 0.0 and float(sk.get("atkRatio") or 0.0) <= 0.0:
        base_flat = dmg_base
    if dmg_base > 0.0 and per_lv > 0.0:
        learn = int(sk.get("learnLevel") or 1)
        if sk.get("category") == "Dp":
            key = "dp"
        elif sk.get("category") == "Passive":
            key = "7"
        elif learn <= 1:
            key = "1"
        elif learn <= 4:
            key = "3"
        elif learn <= 5:
            key = "5"
        elif learn <= 8:
            key = "7"
        elif learn <= 12:
            key = "10"
        else:
            key = "14"
        curve = _LEVEL_CURVES[key]
        idx = max(0, int(level) - 1)
        scale = curve[idx] if idx < len(curve) else curve[-1] + (idx - len(curve) + 1) * (curve[-1] - curve[-2])
        return base_flat + dmg_base * scale
    # Level 1 = base_flat; each level above 1 adds flat damage scaling (fallback to 4.5% of damageBase when per_lv is absent)
    step = per_lv * 0.25 if per_lv > 0 else (base_flat * 0.08 if base_flat > 0 else dmg_base * 0.045)
    return base_flat + max(0, level - 1) * step


_ENGINE_DASH_RE = re.compile(
    r"\b(?:rushes?|rush|dashes?|dash|leaps?|lunges?|jumps?|blinks?|teleports?)\s+"
    r"(?:to|at|forward|backward|behind|toward|towards|through|into|onto)\b"
    r"|\b(?:teleports?|retreats?|steps? back|flips? backward|closes? the distance)\b"
    r"|\bmoves? (?:to|toward|towards|behind|forward|backward|away|back|\d+(?:\.\d+)?m)\b",
    re.I,
)


def _engine_is_dash_or_pull(ck: str, sk: Dict[str, Any]) -> bool:
    """Classify from the actual description; a generic mobility tag also marks mobile cast-while-moving skills."""
    name = sk.get("name") or ""
    if name in LOCKED_MANUAL_DASHES.get(ck, set()):
        return True
    desc = re.sub(r"\[[^\]]*\]", " ", sk.get("desc") or "")
    cd = float(sk.get("cooldown") or 0.0)
    dmg = float(sk.get("damageBase") or 0.0)
    for sent in re.split(r"(?<=[.!?])\s+", desc.lower()):
        if re.search(r"\bspirit\s+(?:rushes|moves|dashes|leaps)\b", sent):
            continue
        if re.search(r"\bremoves?\b", sent) and "from the caster" in sent:
            continue
        if _ENGINE_DASH_RE.search(sent):
            return True
        if re.search(r"\bpull(?:s|ed|ing)?\b|\bdrags?\b|\bknocks? (?:back|away)\b|\bpushes?\b", sent):
            # Spammable attacks with incidental displacement remain fillers.
            if cd <= 0 and dmg > 0:
                continue
            return True
    return False


def _description_buffs(name: str, desc: str, existing: List[Dict[str, Any]], tags: set) -> List[Dict[str, Any]]:
    """Derive missing base buffs from the skill description, preserving whether an effect is offensive or defensive."""
    low = re.sub(r"\[[^\]]*\]", " ", desc or "").lower()
    out: List[Dict[str, Any]] = []

    def duration_for(default: float = 10.0) -> float:
        mt = re.search(r"\bgrants?\s+(?:the caster\s+)?[a-z' ]+\s+for\s+(\d+(?:\.\d+)?)\s*s\b", low)
        if not mt:
            verb = re.search(r"\b(?:increases?|increasing|increase)\b.*", low)
            mt = re.search(r"\bfor\s+(\d+(?:\.\d+)?)\s*s\b", verb.group(0) if verb else low)
        if not mt:
            mt = re.search(r"\bfor\s+(\d+(?:\.\d+)?)\s*s\b", low)
        return float(mt.group(1)) if mt else default

    def add(stat: str, value: float, dur: float) -> None:
        aliases = {
            "attack_pct": {"attack_pct", "attack_inc_pct"},
            "dmg_pct": {"dmg_pct", "pve_dmg_boost_pct"},
            "speed_pct": {"speed_pct", "combat_speed_pct"},
            "critdmg_pct": {"critdmg_pct", "crit_dmg_boost_pct"},
            "dmg_reduction_pct": {"dmg_reduction_pct", "damage_reduction_pct", "pve_tol_pct"},
        }
        keys = aliases.get(stat, {stat})
        if any((b.get("stat") or "") in keys for b in existing + out):
            return
        out.append({"stat": stat, "valuePct": round(float(value), 3), "duration": dur, "source": name, "fromDesc": True})

    def amount(text: str, default: float = 10.0) -> Tuple[float, bool]:
        mt = re.search(r"(\d+(?:\.\d+)?|—)\s*%", text)
        if not mt or mt.group(1) == "—":
            return default, False
        return float(mt.group(1)), True

    dur = duration_for()
    maxhp = re.search(r"increases?\s+(?:the caster's\s+)?max hp by\s*(\d+(?:\.\d+)?)\s*%", low)
    if maxhp:
        add("max_hp_pct", float(maxhp.group(1)), dur)
    shield = re.search(r"protective shield that blocks damage equaling\s*(\d+(?:\.\d+)?)\s*%\s*(?:of\s*)?max hp", low)
    if shield:
        add("shield_hp_pct", float(shield.group(1)), dur)
    extra = re.search(r"deals\s+(\d+(?:\.\d+)?)%\s+of damage dealt as extra damage for", low)
    if extra:
        add("dmg_pct", float(extra.group(1)), dur)
    proc = re.search(r"(\d+(?:\.\d+)?)%\s+chance to deal\s+(\d+(?:\.\d+)?)%\s+atk.*?extra\s+(?:\w+\s+)?damage.*?\bfor\s+\d+", low)
    if proc:
        # Landed attacks trigger this proc at most once per second.
        add("dmg_pct", min(20.0, float(proc.group(1)) / 100.0 * float(proc.group(2))), dur)

    for sent in re.split(r"(?<=[.!?])\s+", low):
        verbs = list(re.finditer(r"\b(?:increases?|increasing|increase|gains)\b", sent))
        for verb in verbs:
            part = sent[verb.end():]
            # Movement and enemy/spirit-only bonuses are not caster buffs.
            part = re.split(r"\brestores?\b", part)[0]
            if re.match(r"\s*(?:the\s+)?spirit(?:'s)?\b", part):
                continue
            clauses = re.split(r",|\band\b", part)
            for clause in clauses:
                c = clause.strip()
                if re.search(r"\bspirit(?:'s)?\b", c) and not re.search(r"\bcaster\b", c):
                    continue
                if re.search(r"\battack\b", c) and not re.search(r"attack\s+(?:speed|damage boost)|(?:front|back) attack|\benemy\b|\btarget'?s?\b", c):
                    if re.search(r"\battack by\b", c):
                        v, _ = amount(c)
                        add("attack_pct", v, dur)
                if re.search(r"\bpve damage boost\b|\bfuror\b", c) and "reduc" not in c:
                    if "furor" in sent or not existing:
                        v, known = amount(c)
                        if c.find("pve damage boost") >= 0:
                            add("dmg_pct", v if known else 10.0, dur)
                if re.search(r"(?:fire|water|wind|earth|elemental?)(?: damage)? boosts?\b", c):
                    v, _ = amount(c)
                    add("dmg_pct", v, dur)
                if re.search(r"critical damage boost", c):
                    v, _ = amount(c)
                    add("critdmg_pct", v, dur)
                if re.search(r"combat speed|spell action speed", c):
                    v, _ = amount(c)
                    add("speed_pct", v, dur)
        if re.search(r"\bapply\b.*\bcombat speed\b", sent) and "caster" in sent:
            add("speed_pct", 10.0, dur)

    evasion = re.search(r"increases?\s+(?:the caster's\s+)?evasion by\s*(\d+(?:\.\d+)?)", low)
    if evasion:
        add("dmg_reduction_pct", min(15.0, float(evasion.group(1)) / 40.0), dur)
    incoming = re.search(r"reduces damage dealt to the (?:caster|spiritmaster) by\s*(\d+(?:\.\d+)?)\s*%", low)
    if incoming:
        add("dmg_reduction_pct", float(incoming.group(1)), dur)
    if not out and not existing and "for 10s" in low and ("warding" in low or "barrier" in low):
        add("pve_tol_pct", 15.0, 10.0)
    return out


def _requires_crowd_control(dl: str, name: str = "") -> bool:
    """Use the same crowd-control requirement as the skill recommendation screen."""
    import sys
    for mod_name in ("aion2_minmax", "__main__"):
        mod = sys.modules.get(mod_name)
        fn = getattr(mod, "_cc_only_description", None) if mod is not None else None
        if fn is not None:
            return bool(fn(dl, "Active"))
    return bool(re.search(r"(?:selects a target|strikes down on a target) afflicted with (?:stun|knockdown|airborne|root|fear)", dl))


# Client data: flat-damage increase divided by the skill's reference damage, by unlock level.
_LEVEL_CURVES: Dict[str, List[float]] = {
    '1': [0.0, 0.016463, 0.033065, 0.049666, 0.074493, 0.105303, 0.141875, 0.172726, 0.203426, 0.234125, 0.264935, 0.301659, 0.332358, 0.354833, 0.371434, 0.393909, 0.416342, 0.438817, 0.461291, 0.477893, 0.494356, 0.510806, 0.527518, 0.544119, 0.560721, 0.577033, 0.593635, 0.610236, 0.626947, 0.643398, 0.659861, 0.676463, 0.693064, 0.709625, 0.726226, 0.742828, 0.759291, 0.775742, 0.792453, 0.809054],
    '3': [0.0, 0.016486, 0.032972, 0.057733, 0.088329, 0.124761, 0.155357, 0.186001, 0.216598, 0.247194, 0.283626, 0.314222, 0.336543, 0.353029, 0.375415, 0.397848, 0.420169, 0.442554, 0.45904, 0.475526, 0.491901, 0.508386, 0.524872, 0.541358, 0.557908, 0.574283, 0.590768, 0.607254, 0.62374, 0.640226, 0.656712, 0.673151, 0.689636, 0.706122, 0.722608, 0.739094, 0.755469, 0.772018, 0.788504, 0.80499],
    '5': [0.0, 0.01621, 0.040706, 0.070965, 0.107349, 0.137608, 0.167867, 0.198487, 0.228746, 0.264769, 0.295389, 0.317363, 0.333573, 0.355908, 0.378242, 0.400216, 0.42255, 0.438761, 0.454971, 0.471542, 0.487752, 0.503963, 0.520533, 0.536744, 0.553314, 0.569524, 0.585735, 0.602305, 0.618516, 0.634726, 0.651297, 0.667507, 0.683718, 0.700288, 0.716499, 0.733069, 0.74928, 0.76549, 0.782061, 0.798271],
    '7': [0.0, 0.024331, 0.054503, 0.090412, 0.120389, 0.150561, 0.180629, 0.210801, 0.24662, 0.276792, 0.298684, 0.314944, 0.337032, 0.358924, 0.380921, 0.402918, 0.419073, 0.435333, 0.45158, 0.467735, 0.483995, 0.50015, 0.516396, 0.532552, 0.548812, 0.564967, 0.581213, 0.597473, 0.613629, 0.629784, 0.64603, 0.66229, 0.678445, 0.694601, 0.710952, 0.727107, 0.743262, 0.759418, 0.775768, 0.791924],
    '10': [0.0, 0.029759, 0.065085, 0.094844, 0.124603, 0.154362, 0.18412, 0.219628, 0.249387, 0.271, 0.286987, 0.308723, 0.330518, 0.352254, 0.37399, 0.390036, 0.406023, 0.42201, 0.437997, 0.453984, 0.469971, 0.486139, 0.502126, 0.518172, 0.534159, 0.550146, 0.566133, 0.58212, 0.598107, 0.614094, 0.63014, 0.646309, 0.662296, 0.678283, 0.69427, 0.710257, 0.726244, 0.742231, 0.758277, 0.774264],
    '14': [0.0, 0.034945, 0.064212, 0.093541, 0.122871, 0.152137, 0.187083, 0.216412, 0.237816, 0.253541, 0.275008, 0.296412, 0.317816, 0.33922, 0.355008, 0.370796, 0.386583, 0.402309, 0.418097, 0.433885, 0.449672, 0.46546, 0.481248, 0.496973, 0.512761, 0.528549, 0.544337, 0.560125, 0.575913, 0.591638, 0.607426, 0.623214, 0.639002, 0.654789, 0.670577, 0.686365, 0.70209, 0.717878, 0.733666, 0.749454],
    'dp': [0.0, 0.027989, 0.055968, 0.089405, 0.117423, 0.137781, 0.15288, 0.173291, 0.193813, 0.21426, 0.234682, 0.249748, 0.264885, 0.279912, 0.294978, 0.310076, 0.325175, 0.340152, 0.355251, 0.37035, 0.385416, 0.400442, 0.41558, 0.430646, 0.445683, 0.46072, 0.475757, 0.490794, 0.505831, 0.520868, 0.535905, 0.550942, 0.565979, 0.581016, 0.596053, 0.61109, 0.626127, 0.641164, 0.656201, 0.671238],
}



# ---------------------------------------------------------------------------
# Data-driven passives, cross-skill amplifiers, scenario buffs and triggered effects
# ---------------------------------------------------------------------------
# Passive level scaling observed in client data. Unknown positive values use a
# documented estimate only when the build explicitly supplies passive levels.
# (class, passive, stat) -> additive change per level.
_PASSIVE_LEVEL_STEPS: Dict[Tuple[str, str, str], float] = {}


def _register_passive_steps(entries: Dict[Tuple[str, str], Dict[str, float]]) -> None:
    for (ck, name), vals in entries.items():
        for stat, step in vals.items():
            _PASSIVE_LEVEL_STEPS[(ck, name, stat)] = step


_register_passive_steps({
    ("templar", "Fury"): {"front_attack_dmg_pct": .3, "pve_dmg_boost_pct": .5, "pvp_dmg_boost_pct": .25},
    ("templar", "Insulting Roar"): {"attack_inc_pct": .5},
    ("templar", "Impact Hit"): {"double_chance_pct": .3},
    ("templar", "Punishing Benediction"): {"crit_points": 10.0},
    ("templar", "Ironclad Defense"): {"defense_pct": 2.0},
    ("templar", "Warding Shield"): {"block_points": 0.0},
    ("templar", "Block Pain"): {"pve_tol_pct": 1.0, "pvp_tol_pct": .5},
    ("templar", "Survival Willpower"): {"pve_tol_pct": 2.0, "pvp_tol_pct": 1.0},
    ("gladiator", "Survival Stance"): {"pve_tol_pct": .5, "pvp_tol_pct": .25},
    ("gladiator", "Protection Armor"): {"block_points": 0.0},
    ("gladiator", "Identify Weakness"): {"crit_points": 10.0, "perfect_pct": .5},
    ("gladiator", "Attack Preparation"): {"pve_dmg_boost_pct": .5, "pvp_dmg_boost_pct": .25, "defense_pct": 2.0, "accuracy_points": 0.0},
    ("gladiator", "Impact Hit"): {"double_chance_pct": .3},
    ("gladiator", "Experienced Counterstrike"): {"front_attack_dmg_pct": .4},
    ("gladiator", "Survival Willpower"): {"pve_tol_pct": 2.0, "pvp_tol_pct": 1.0},
    ("gladiator", "Murderous Burst"): {"crit_dmg_boost_pct": .5},
    ("assassin", "Rear Smite"): {"back_attack_dmg_pct": .5, "pve_dmg_boost_pct": .5, "pvp_dmg_boost_pct": .25},
    ("ranger", "Focused Eye"): {"pve_dmg_boost_pct": 1.0, "pvp_dmg_boost_pct": .5, "double_chance_pct": .2, "accuracy_points": 0.0},
    ("cleric", "Earth's Grace"): {"crit_dmg_boost_pct": .5},
})


def passive_value_at_level(ck: str, name: str, stat: str, base: float, level: int) -> float:
    """Scale one passive stat. Values without published scaling are estimated and listed as such."""
    if level <= 0:
        return 0.0
    key = (ck, name, stat)
    step = _PASSIVE_LEVEL_STEPS.get(key)
    if step is None:
        # Common patterns in published tables: small percentages start near zero and
        # grow by their own base value; half-point percentages grow by 0.5.
        if stat in ("accuracy_points", "block_points"):
            step = 0.0
        elif stat == "crit_points":
            step = base * .10
        elif abs(base % 1.0 - .5) < 1e-6 and base > 5.0:
            step = .5
        elif abs(base % 1.0 - .75) < 1e-6 and base >= 2.75:
            step = .25
        elif base <= 2.0:
            step = base
        else:
            step = base * float(TUNABLES["passive_unknown_step_pct"]["value"]) / 100.0
    return max(0.0, base + step * (int(level) - 1))


def parse_amplifier(text: str) -> Optional[Tuple[str, float]]:
    """Parse generic cross-skill amplifiers such as 'x1.5 [Passive] effect for the duration'."""
    t = text or ""
    m = re.search(r"(?:^|\b)x\s*(\d+(?:\.\d+)?)\s+.*?\[([^\]]+)\]", t, re.I)
    if m:
        return m.group(2).strip(), float(m.group(1))
    m = re.search(r"multipl(?:y|ies)\s+(?:the\s+)?\[([^\]]+)\](?:\s+skill)?(?:\s+effects?)?\s+by\s+(\d+(?:\.\d+)?)", t, re.I)
    if m:
        return m.group(1).strip(), float(m.group(2))
    m = re.search(r"multipl(?:y|ies)\s+(?:the\s+)?.*?\[([^\]]+)\]", t, re.I)
    if m:
        n = re.search(r"by\s+(\d+(?:\.\d+)?)", t, re.I)
        if n:
            return m.group(1).strip(), float(n.group(1))
    m = re.search(r"(?:\+|increases?\s+.*?)?(\d+(?:\.\d+)?)%\s+\[([^\]]+)\]\s+(?:passive\s+)?effect", t, re.I)
    if m:
        return m.group(2).strip(), 1.0 + float(m.group(1)) / 100.0
    return None


def _duration_text(text: str) -> Optional[float]:
    m = re.search(r"\bfor\s+(\d+(?:\.\d+)?)\s*(s|sec|seconds?|min|minutes?)\b", text or "", re.I)
    if not m:
        return None
    v = float(m.group(1))
    return v * 60.0 if m.group(2).lower().startswith("min") else v


def is_persistent_aura(sk: Dict[str, Any]) -> bool:
    desc = str(sk.get("desc") or "")
    low = desc.lower()
    if float(sk.get("atkRatio") or 0) > 0 or float(sk.get("flatDmg") or 0) > 0:
        return False
    if sk.get("category") != "Dp":
        return False
    return bool(
        re.search(r"\b(?:mantra|aura)\b", str(sk.get("name") or ""), re.I)
        or (float(sk.get("cooldown") or 0) <= 5.0 and "increases" in low and not _duration_text(desc))
    )


def skill_effect_duration(sk: Dict[str, Any], res: Optional["ResolvedSkill"] = None) -> float:
    if is_persistent_aura(sk):
        return 3600.0
    desc = str(sk.get("desc") or "")
    if res is not None:
        ds = [float(b.get("duration") or 0) for b in res.buffs if not b.get("fromSpec")]
        if ds and max(ds) > 0:
            return max(ds)
    d = _duration_text(desc)
    if d:
        return d
    if res is not None:
        ds = [float(b.get("duration") or 0) for b in res.buffs + res.debuffs]
        if ds and max(ds) > 0:
            return max(ds)
    return 10.0


def event_trigger_of(text: str, default: str = "attack") -> str:
    low = (text or "").lower()
    if re.search(r"on (?:a )?critical hit", low):
        return "crit"
    if re.search(r"on (?:a )?parry|when parrying", low):
        return "parry"
    if re.search(r"on (?:a )?block|when blocking|on blocking|triggers on block", low):
        return "block"
    if re.search(r"on (?:a )?(?:evasion|dodge)|when evading|after dodging", low):
        return "evade"
    if re.search(r"defeating an enemy|on kill|killing an enemy|on defeating", low):
        return "kill"
    if re.search(r"on (?:landing )?(?:a )?front attack", low):
        return "front"
    if re.search(r"on (?:landing )?(?:a )?back attack", low):
        return "back"
    if re.search(r"(?:on|when|upon) (?:landing )?(?:a )?critical hit|triggers on landing a critical hit", low):
        return "crit"
    if re.search(r"when struck|when attacked|when hit by|each time an enemy", low):
        return "struck"
    if re.search(r"when afflicted|when hp drops|when hp is", low):
        return "low_hp"
    if re.search(r"rush or involve movement|on (?:using )?(?:a )?dash", low):
        return "dash"
    if re.search(r"upon summoning|summoning a spirit", low):
        return "summon"
    if re.search(r"afflicted with (?:stagger|stun|knockdown)|stagger or an impact", low):
        return "stagger"
    return default


# Which incoming/outgoing events satisfy a trigger. A parry is the weapon equivalent
# of a block; Brawler and shield users can also parry after a shield block.
_EVENT_MATCH: Dict[str, set] = {
    "block": {"block", "parry"},
    "cc": {"cc"},
    "parry": {"parry"},
    "struck": {"struck"},
}


def event_matches(trigger: str, events: set) -> bool:
    return bool(_EVENT_MATCH.get(trigger, {trigger}) & events)


def passive_rules(ck: str, sk: Dict[str, Any]) -> Dict[str, Any]:
    """Turn a skill description into normalized effects and event-triggered rules."""
    name = str(sk.get("name") or "")
    desc = str(sk.get("desc") or "")
    parsed = describe_passive(name, desc)
    out = {
        "permanent": dict(parsed["permanent"]),
        "conditional": dict(parsed["conditional"]),
        "debuff": {},
        "trigger": parsed["trigger"],
        "duration": float(parsed["duration"] or 0.0),
        "aura_duration": float(parsed.get("aura_duration") or 0.0),
        "chance": float(parsed["chance"] or 1.0),
        "cooldown": float(parsed["cooldown"] or 1.0),
        "damage": dict(parsed["damage"]) if parsed.get("damage") else None,
        "restore": [],
        "stacks": 0,
    }
    low = desc.lower()
    # Restore the original, complete passive description when parsing reductions.
    for sent in re.split(r"(?<=[.!?])\s+", desc):
        sl = sent.lower()
        reduction = re.search(r"\breduc\w*\s+(?:the\s+)?(?:target|enemy)", sl)
        if reduction:
            for label, val in re.findall(r"(pve damage tolerance|pvp damage tolerance|defense)\s+by\s+(\d+(?:\.\d+)?)%", sl[reduction.start():]):
                key = {"pve damage tolerance": "pve_tol_down_pct", "pvp damage tolerance": "pvp_tol_down_pct", "defense": "def_down_pct"}[label]
                out["debuff"][key] = float(val)
                out["duration"] = _duration_text(sent) or out["duration"] or 5.0
                out["trigger"] = event_trigger_of(sent)
        em = re.search(r"element(?:al)? damage boost(?: for the caster)? by\s+(\d+(?:\.\d+)?)\s*%", sl)
        if em and "spirit's" not in sl:
            bucket = out["conditional"] if _duration_text(sent) else out["permanent"]
            bucket["dmg_pct"] = bucket.get("dmg_pct", 0.0) + float(em.group(1))
        hp = re.search(r"max hp by (?:an )?(?:additional|extra) (\d+(?:\.\d+)?)%", sl)
        if hp:
            out["permanent"]["max_hp_pct"] = out["permanent"].get("max_hp_pct", 0.0) + float(hp.group(1))

    # Split clauses that incorrectly attached an unrelated duration to a permanent stat.
    if name == "Robe of Cold" and "defense_pct" in out["conditional"]:
        out["permanent"]["defense_pct"] = out["conditional"].pop("defense_pct")

    # Extra-damage passives, including weapon and elemental wording.
    dm = re.search(r"(\d+(?:\.\d+)?)%\s*(?:ATK|of Attack)\s*\+\s*(\d+(?:\.\d+)?)", desc, re.I)
    if dm and "each clone deals" not in low[max(0, dm.start() - 30):dm.start()]:
        start = max(desc.rfind(". ", 0, dm.start()), desc.rfind(": ", 0, dm.start()))
        end = desc.find(". ", dm.end())
        sent = desc[start + 1 if start >= 0 else 0:end if end >= 0 else len(desc)]
        Chance = re.search(r"(\d+(?:\.\d+)?)%\s*chance", sent, re.I)
        trig = event_trigger_of(sent, "attack")
        stack = re.search(r"removes\s+\w+\s+at\s+(\d+)\s+stacks", low)
        out["damage"] = {
            "atk": float(dm.group(1)),
            "flat": float(sk.get("flatDmg") or dm.group(2)),
            "chance": float(Chance.group(1)) / 100.0 if Chance else 1.0,
            "trigger": "attack" if stack else trig,
            "requires": "",
        }
        if stack:
            out["stacks"] = int(stack.group(1))
        sl = sent.lower()
        if re.search(r"taking damage over time", sl):
            out["damage"]["requires"] = "dot"
        elif re.search(r"afflicted with (?:slow|root|frost)", sl):
            out["damage"]["requires"] = "slow"
        elif re.search(r"stagger or an impact", sl):
            out["damage"]["trigger"] = "stagger"
            out["damage"]["requires"] = "stagger_or_cc"
        elif re.search(r"afflicted with (?:an? )?(?:impact|stun|knockdown|airborne|frostbite|fear)", sl):
            out["damage"]["requires"] = "cc"
        ex = re.search(r"(\d+(?:\.\d+)?)%\s*hp or less", sl)
        if ex:
            out["damage"]["requires"] = "execute:" + ex.group(1)
        ab = re.search(r"hp is above\s*(\d+(?:\.\d+)?)\s*%", sl)
        if ab:
            out["damage"]["requires"] = "above:" + ab.group(1)

    if out["conditional"] or out["aura_duration"]:
        # Derive the trigger from the clause that grants the conditional effect.
        candidates = [s for s in re.split(r"(?<=[.!?])\s+|,\s*(?:and\s+)?(?=increases\b)", desc, flags=re.I)]
        for s in candidates:
            if _duration_text(s) and not re.match(r"\s*cooldown", s, re.I):
                tr = event_trigger_of(s, "")
                if tr:
                    out["trigger"] = tr
                    break
        if not out["trigger"]:
            out["trigger"] = "attack"
    if out["stacks"]:
        out["trigger"] = "stack"

    # Resource and healing effects on block/parry/evasion or attacks.
    for m in re.finditer(r"restores?\s+(\d+(?:\.\d+)?)(?:\s*-\s*(\d+(?:\.\d+)?))?\s*(%?)\s*(?:of\s*)?(?:max\s*)?(hp|mp|rage)", desc, re.I):
        avg = (float(m.group(1)) + float(m.group(2) or m.group(1))) / 2.0
        tr = event_trigger_of(desc[m.start():desc.find(".", m.end()) if desc.find(".", m.end()) >= 0 else len(desc)], "")
        if tr in ("block", "parry", "evade", "struck") or (sk.get("category") == "Dp" and tr):
            out["restore"].append({"resource": m.group(4).lower(), "value": avg, "pct": bool(m.group(3)), "trigger": tr})
    return _extra_passive_rules(ck, sk, out)


def _reaction_trigger(text: str, default: str = "") -> str:
    low = (text or "").lower()
    checks = (
        (r"triggers on (?:block|parry)|on (?:a )?block|when blocking|blocking an attack", "block"),
        (r"on (?:a )?parry|when parrying", "parry"),
        (r"on (?:a )?(?:evasion|dodge)|when evading|after dodging", "evade"),
        (r"defeat(?:ing)? an enemy|on (?:a )?(?:player )?kill|killing an enemy|on defeating", "kill"),
        (r"on (?:landing )?(?:a )?critical hit|critical hits? (?:reset|restore)", "crit"),
        (r"on (?:landing )?(?:a )?front attack", "front"),
        (r"on (?:landing )?(?:a )?back attack", "back"),
        (r"when struck|when attacked|each time an enemy", "struck"),
        (r"when hp (?:drops|is)|hp (?:drops )?to \d+%|hp is \d+% or less", "low_hp"),
        (r"when afflicted", "cc"),
        (r"on (?:using )?(?:a )?dash", "dash"),
        (r"upon summoning", "summon"),
    )
    for pat, trig in checks:
        if re.search(pat, low):
            return trig
    return default


DEFENSE_BY_CLASS: Dict[str, Dict[str, Any]] = {
    # Defense type and estimated reduction for a Unique-grade weapon.
    "templar": {"type": "block", "reduction": 40.0},
    "cleric": {"type": "block", "reduction": 40.0},
    "gladiator": {"type": "parry", "reduction": 33.0},
    "chanter": {"type": "parry", "reduction": 30.0},
    "brawler": {"type": "parry", "reduction": 29.0},
    "ranger": {"type": "parry", "reduction": 24.0},
    "assassin": {"type": "parry", "reduction": 21.0},
    "sorcerer": {"type": "parry", "reduction": 21.0},
    "spiritmaster": {"type": "parry", "reduction": 21.0},
}


def _extra_passive_rules(ck: str, sk: Dict[str, Any], out: Dict[str, Any]) -> Dict[str, Any]:
    """Fill additional passives whose wording differs from the common patterns."""
    desc = str(sk.get("desc") or "")
    low = desc.lower()
    # Elemental bonuses may already have been read by the general parser.
    if "spirit's descent" == str(sk.get("name") or "").lower():
        em = re.search(r"element damage boost by\s+(\d+(?:\.\d+)?)%", low)
        if em:
            out["conditional"]["dmg_pct"] = float(em.group(1))
    cd = out["cooldown"]

    # Healing conditions written with the resource before the trigger.
    for sent in re.split(r"(?<=[.!?])\s+", desc):
        sl = sent.lower()
        m = re.search(r"(?:immediately\s+)?(?:restores?|heals?)\s+(?:the caster[^.]{0,40}?\s+)?(\d+(?:\.\d+)?)(?:\s*[-–]\s*(\d+(?:\.\d+)?))?\s*(%)?\s*(?:of\s*)?(?:max\s*)?(hp|mp|rage)\b", sl)
        hp2 = re.search(r"restores?\s+(?:the caster's and spirit's\s+)?hp by\s+(\d+(?:\.\d+)?)(?:\s*-\s*(\d+(?:\.\d+)?))?", sl)
        tr = _reaction_trigger(sl, "")
        if not tr and re.search(r"on (?:landing an attack|hit)|when landing an attack", sl):
            tr = "attack"
        ch = re.search(r"(\d+(?:\.\d+)?)%\s*chance", sl)
        if m and tr and "spirit" not in sl[m.start():m.end()]:
            additions = [{"resource": m.group(4), "value": (float(m.group(1)) + float(m.group(2) or m.group(1))) / 2.0,
                          "pct": bool(m.group(3))}]
            extra = re.search(r"and\s+(\d+(?:\.\d+)?)%\s*max hp", sl[m.end():])
            if extra:
                additions.append({"resource": "hp", "value": float(extra.group(1)), "pct": True})
            for a in additions:
                if not any(x["resource"] == a["resource"] and x["trigger"] == tr and abs(x["value"] - a["value"]) < 1e-6 for x in out["restore"]):
                    a.update({"trigger": tr, "chance": float(ch.group(1)) / 100.0 if ch else 1.0})
                    if tr == "low_hp":
                        cm = re.search(r"(?:instant healing|healing) cooldown:\s*(\d+(?:\.\d+)?)s", low)
                        a["icd"] = float(cm.group(1)) if cm else cd
                    else:
                        cm = re.search(r"hp restoration cooldown:\s*(\d+(?:\.\d+)?)s", low)
                        if cm:
                            a["icd"] = float(cm.group(1))
                    out["restore"].append(a)
        elif hp2 and tr:
            out["restore"].append({"resource": "hp", "value": (float(hp2.group(1)) + float(hp2.group(2) or hp2.group(1))) / 2.0,
                                   "pct": False, "trigger": tr, "chance": float(ch.group(1)) / 100.0 if ch else 1.0})

    # Protective shields granted by passive events.
    threshold = re.search(r"at\s+(\d+)\s+stacks", low)
    shield = re.search(r"blocks damage equaling\s+(\d+(?:\.\d+)?)%\s*of max hp", low)
    shield_flat = re.search(r"protective shield which blocks\s+(\d+(?:\.\d+)?)\s+damage", low)
    if shield or shield_flat:
        if threshold:
            out["stacks"] = int(threshold.group(1))
            out["trigger"] = "stack"
            tr = "attack"
        else:
            tr = _reaction_trigger(low, "attack")
        out["restore"].append({"resource": "hp", "value": float((shield or shield_flat).group(1)),
                               "pct": bool(shield), "trigger": tr, "stacked": bool(threshold), "icd": cd})

    if not out.get("damage"):
        cl = re.search(r"(\d+(?:\.\d+)?)%\s*chance to summon up to\s*(\d+)\s+clones.*?each clone deals\s+(\d+(?:\.\d+)?)%\s*atk\s*\+\s*(\d+(?:\.\d+)?)", low)
        if cl:
            out["damage"] = {"atk": float(cl.group(3)), "flat": float(cl.group(4)), "chance": float(cl.group(1)) / 100.0,
                             "trigger": _reaction_trigger(low, "attack"), "requires": ""}
        else:
            small = re.search(r"(\d+(?:\.\d+)?)%\s*chance to deal\s+(\d+(?:\.\d+)?)~\d+(?:\.\d+)?\s+\w+\s+damage", low)
            if small:
                req = "slow" if re.search(r"afflicted with (?:slow|root|frost)", low) else ""
                out["damage"] = {"atk": 0.0, "flat": float(sk.get("flatDmg") or small.group(2)),
                                 "chance": float(small.group(1)) / 100.0, "trigger": "attack", "requires": req}

    cdr = re.search(r"(\d+(?:\.\d+)?)%\s*chance to reduce the cooldown of \[([^\]]+)\] by\s*(\d+(?:\.\d+)?)s on hit", desc, re.I)
    if cdr:
        out.setdefault("extra_events", []).append({"trigger": "attack", "type": "cooldown", "chance": float(cdr.group(1)) / 100.0,
                                                   "icd": cd, "targets": [cdr.group(2)], "value": float(cdr.group(3))})
    if out.get("trigger") == "block" and "when struck" in low and "on block" not in low:
        out["trigger"] = "struck"
    if not out.get("conditional") and "when hp is" in low:
        out["trigger"] = "low_hp"
    if re.search(r"increases pve damage tolerance.*when afflicted", low):
        out["trigger"] = "cc"

    # Explicit data overrides use the same rule format as parsed descriptions.
    override = sk.get("eventRule") or {}
    for k, v in override.items():
        out[k] = v.copy() if isinstance(v, (dict, list)) else v
    return out


def compile_event_rules(
    ck: str,
    skill_map: Dict[str, Dict[str, Any]],
    resolved: Dict[str, "ResolvedSkill"],
    passives: Optional[Dict[str, Dict[str, Any]]] = None,
    specialties: Optional[Dict[str, Sequence[int]]] = None,
) -> List[Dict[str, Any]]:
    """Compile passive, active and Stigma reactions into one data format."""
    rules: List[Dict[str, Any]] = []

    def add(source: str, trigger: str, kind: str, **kw: Any) -> None:
        rule = {"id": f"{source}|{kind}|{len(rules)}", "source": source, "trigger": trigger, "type": kind,
                "chance": 1.0, "icd": 0.0, "duration": 0.0, "stacks": 0}
        rule.update(kw)
        rules.append(rule)

    for pn, q in (passives or {}).items():
        stacked = int(q.get("stacks") or 0)
        trig = q.get("trigger") or "attack"
        effective = "attack" if trig == "stack" else trig
        dur = float(q.get("duration") or q.get("aura_duration") or 0.0)
        group = pn + "|buff"
        if q.get("conditional") or q.get("debuff") or q.get("aura_duration"):
            add(pn, effective, "buff", passive=True, stats=dict(q.get("conditional") or {}),
                debuff=dict(q.get("debuff") or {}), chance=float(q.get("chance") or 1.0),
                icd=float(q.get("cooldown") or 0.0), duration=dur, stacks=stacked)
        if q.get("damage"):
            dmg = dict(q["damage"])
            add(pn, str(dmg.get("trigger") or "attack"), "counter", passive=True,
                atk=float(dmg.get("atk") or 0.0), flat=float(dmg.get("flat") or 0.0),
                chance=float(dmg.get("chance") or 1.0), icd=float(q.get("cooldown") or 1.0),
                requires=str(dmg.get("requires") or ""), stacks=stacked,
                requires_aura=bool(q.get("aura_duration") and not stacked))
        for rs_ in q.get("restore") or []:
            use_stacks = stacked if rs_.get("stacked") else 0
            add(pn, str(rs_["trigger"]), "resource", passive=True, resource=rs_["resource"],
                value=float(rs_["value"]), pct=bool(rs_.get("pct")), chance=float(rs_.get("chance", 1.0)),
                icd=float(rs_.get("icd", q.get("cooldown") or 1.0)), stacks=use_stacks)
        for ex in q.get("extra_events") or []:
            ex = dict(ex)
            add(pn, ex.pop("trigger"), ex.pop("type"), passive=True, **ex)
        _ = group

    for name, rr in resolved.items():
        sk = skill_map.get(name) or {}
        desc = str(sk.get("desc") or "")
        level = rr.level
        idxs = list(range(1, len(sk.get("specialties") or []) + 1)) if rr.category == "Dp" else list((specialties or {}).get(name) or [])
        specs = []
        for i in dict.fromkeys(idxs):
            try:
                sp = (sk.get("specialties") or [])[int(i) - 1]
            except (IndexError, ValueError, TypeError):
                continue
            if int(i) >= 1 and level >= int(sp.get("level") or 1):
                specs.append(str(sp.get("text") or ""))

        for rb in rr.reaction_buffs:
            add(name, str(rb["trigger"]), "active_buff", stats={str(rb["stat"]): float(rb["valuePct"])},
                duration=float(rb.get("duration") or 5.0))

        if rr.requires_block:
            add(name, "block", "unlock", targets=[name], duration=3.0)
        if rr.requires_crit:
            add(name, "crit", "unlock", targets=[name], duration=3.0, require_ready=True)
        for target_n, window in rr.block_triggers:
            add(name, "block", "unlock", targets=[target_n], duration=float(window), armed=True)

        seen_block_reset = set()
        for t in [desc] + specs:
            for sent in re.split(r"(?<=[.!?])\s+", t):
                low = sent.lower().strip()
                trig = _reaction_trigger(sent, "")
                if not trig:
                    # Stacking buffs granted by the skill's own hits.
                    sm = re.search(r"\[?\s*up to\s+(\d+)\s+stacks\]?", low)
                    if sm and re.search(r"on (?:hit|landing)", low):
                        vals = dict(_short_trait_stats(sent))
                        for k, v in combat_stat_values(sent).items():
                            vals.setdefault(k, v)
                        if vals:
                            add(name, "attack", "active_buff", stats=vals, duration=_duration_text(sent) or 5.0,
                                self_only=True, max_stacks=int(sm.group(1)))
                    continue
                armed = bool(rr.guarantees_block or re.search(r"guaranteed evasion", desc, re.I)) and trig in ("block", "parry", "evade")
                chm = re.search(r"(\d+(?:\.\d+)?)%\s*chance", low)
                chance = float(chm.group(1)) / 100.0 if chm else 1.0

                # Resets on a defensive, critical or kill event.
                if re.search(r"resets?\b.*\bcooldowns?\b", low):
                    clause = sent.split(",")[0] if re.search(r",\s*\d+(?:\.\d+)?%\s*chance to reset", sent, re.I) else sent
                    before_on = re.split(r"\bon (?:a )?(?:block|parry|evasion|dodge|landing|critical)|on defeating|on kill", clause, maxsplit=1, flags=re.I)[0]
                    targets = [x for x in re.findall(r"\[([^\]]+)\]", before_on) if x in resolved or x in skill_map]
                    if not targets:
                        targets = [name]
                    self_kill = re.search(r"defeating an enemy with \[([^\]]+)\]", sent, re.I)
                    add(name, trig, "reset", targets=targets, chance=chance, armed=armed,
                        self_only=bool(self_kill))
                    if trig == "block":
                        seen_block_reset.update(targets)
                    gm = re.search(r"(\d+(?:\.\d+)?)%\s*chance to reset cooldown on block from \[([^\]]+)\]", sent, re.I)
                    if gm:
                        add(name, "guard:" + gm.group(2), "reset", targets=[name], chance=float(gm.group(1)) / 100.0)

                # Explicit active/Stigma resource gains; guarded resources are consumed once.
                for m in re.finditer(r"restores?\s+(\d+(?:\.\d+)?)\s*(%?)\s*(?:of\s*)?(?:max\s*)?(hp|mp|rage)", sent, re.I):
                    if trig in ("block", "parry", "evade", "crit", "kill", "dash"):
                        add(name, trig, "resource", resource=m.group(3).lower(), value=float(m.group(1)),
                            pct=bool(m.group(2)), chance=chance, armed=armed,
                            once=armed, self_only=trig == "crit", icd=0.0 if armed else 1.0)

                cm = re.search(r"reduces?\s+(?:the\s+)?cooldown by\s*(\d+(?:\.\d+)?)s|-\s*(\d+(?:\.\d+)?)s\s+\[[^\]]+\]\s+cooldown", low)
                if cm and trig in ("block", "parry", "evade", "crit"):
                    dur_limited = "for the duration" in low
                    add(name, trig, "cooldown", targets=[name], value=float(cm.group(1) or cm.group(2)),
                        chance=chance, armed=armed, while_active=skill_effect_duration(sk, rr) if dur_limited else 0.0)

                # Named effects such as Furor.
                nm = re.search(r"(?:grants?\s+)?([A-Z][A-Za-z']+)\s+for\s+(\d+(?:\.\d+)?)s\s+on\s+(?:block|parry)", sent)
                if nm and not re.match(r"(?:Restores|Triggers|Resets)", nm.group(1)):
                    add(name, trig, "active_buff", buff_name=nm.group(1), stats={}, duration=float(nm.group(2)), armed=armed)

        for target_n, chance in rr.block_resets:
            if target_n not in seen_block_reset:
                add(name, "block", "reset", targets=[target_n], chance=float(chance), armed=True)

        for ex in sk.get("activatedEffects") or []:
            ex = dict(ex)
            kind = ex.pop("type")
            trig = ex.pop("trigger")
            dur = float(ex.pop("duration", 10.0))
            atk = float(ex.get("atk") or 0.0)
            flat = float(ex.get("flat") or 0.0)
            # Scale activated damage with the same level curve as the originating skill.
            base_flat = 0.0
            ef = (sk.get("activatedEffects") or [{}])[0]
            if ef.get("flat"):
                hits_n = max(1, int(ex.get("hits") or 1))
                unit = float(ex["flat"]) / hits_n
                unit_atk = atk / hits_n
                tmp = dict(sk, flatDmg=unit, atkRatio=unit_atk, damageBase=round(unit_atk * 25.4),
                           damagePerLevel=max(1, round(unit_atk * 25.4 * .04)))
                flat = _skill_flat_at_level(tmp, rr.level) * hits_n
            for sp in specs:
                low = sp.lower()
                dm = re.search(r"\+\s*(\d+(?:\.\d+)?)s\s+duration", low)
                if dm:
                    dur += float(dm.group(1))
                em = re.search(r"activates every\s+(\d+)\s+hits", low)
                if em:
                    ex["stacks"] = int(em.group(1))
                cm2 = re.search(r"\+\s*(\d+(?:\.\d+)?)%\s*clone summon chance", low)
                if cm2:
                    ex["chance"] = float(ex.get("chance", 1.0)) + float(cm2.group(1)) / 100.0
                pm = re.search(r"\+\s*(\d+(?:\.\d+)?)%\s+" + re.escape(name.lower()) + r"\s+damage", low)
                if pm:
                    ex["damage_bonus"] = float(pm.group(1))
            ex.update({"atk": atk, "flat": flat})
            add(name, trig, kind, window=dur, **ex)

    # Explicit, class-independent rules supplied by the skill database.
    explicit_sources = [(n, q_lv) for n, q_lv in (
        (n, int((q or {}).get("level", 1) or 1)) for n, q in (passives or {}).items())]
    explicit_sources += [(n, rr.level) for n, rr in resolved.items() if n not in (passives or {})]
    for name, level in explicit_sources:
        for original in (skill_map.get(name) or {}).get("triggeredEffects") or []:
            if level < int(original.get("minLevel", 1)):
                continue
            ex = dict(original)
            ex.pop("minLevel", None)
            trigger, kind = ex.pop("trigger"), ex.pop("type")
            if kind not in ("buff", "active_buff", "counter", "resource", "reset", "cooldown", "unlock"):
                raise ValueError("Unknown triggered effect type: " + str(kind))
            if kind == "counter":
                ex.setdefault("atk", 0.0)
                ex.setdefault("flat", 0.0)
            add(name, trigger, kind, **ex)
    return rules


def _short_trait_stats(text: str) -> Dict[str, float]:
    """Read trait wording like '+10% PvE Damage Boost and +5% PvP Damage Boost for 10s'."""
    out: Dict[str, float] = {}
    t = text or ""
    names = dict(_COMBAT_STAT_NAMES)
    names.update({
        "attack increase": "attack_inc_pct",
        "front attack damage": "front_attack_dmg_pct",
        "back attack damage": "back_attack_dmg_pct",
        "aura critical hit": "crit_points",
    })
    alt = "|".join(re.escape(k) for k in sorted(names, key=len, reverse=True))
    for m in re.finditer(r"(?:\+|increases\s+)?(\d+(?:\.\d+)?)\s*(%?)\s+(?:additional\s+|caster'?s\s+)?(" + alt + r")\b(?!\s+(?:reduction|resist))", t, re.I):
        prefix = t[max(0, m.start() - 1):m.start()]
        if prefix == "-":
            continue
        val = float(m.group(1))
        pct = bool(m.group(2))
        label = m.group(3).lower()
        key = names[label]
        if label == "attack" and not pct:
            key = "attack_flat"
        if label in ("accuracy", "critical hit", "block") and pct:
            continue
        if label == "defense":
            continue
        if label in ("max hp", "pve damage tolerance", "pvp damage tolerance", "mp regen"):
            continue
        out[key] = out.get(key, 0.0) + val
    return out


# Consumables: one item per slot. Values are taken from published item text.
CONSUMABLES: Dict[str, Dict[str, Any]] = {
    "courage_scroll": {"name": "Courage Scroll", "slot": "Courage Scroll", "stats": {"combat_speed_pct": 10.0}},
    "superior_courage_scroll": {"name": "Superior Courage Scroll", "slot": "Courage Scroll", "stats": {"combat_speed_pct": 15.0}},
    "battle_enhance_scroll": {"name": "Battle Enhance Scroll", "slot": "Battle Scroll", "stats": {"dmg_pct": 10.0, "pve_tol_pct": 10.0}},
    "benediction_scroll": {"name": "Benediction Scroll", "slot": "Benediction Scroll", "stats": {"max_hp_pct": 10.0, "max_mp_flat": 100.0}},
    "speed_scroll": {"name": "Speed Scroll", "slot": "Speed Scroll", "stats": {"move_speed_pct": 10.0}},
    "holiday_tree_cookie": {"name": "Holiday Tree Cookie", "slot": "Food", "stats": {"attack_flat": 25.0, "accuracy_points": 100.0}},
    "dragon_wellington": {"name": "Dragon's Beef Wellington", "slot": "Food", "stats": {"attack_flat": 16.0, "defense_flat": 162.0, "accuracy_points": 12.0}},
    "holiday_candy_cane": {"name": "Holiday Candy Cane", "slot": "Candy", "stats": {}, "estimated": True},
}
DEFAULT_CONSUMABLES = ["courage_scroll", "battle_enhance_scroll", "benediction_scroll", "speed_scroll", "holiday_tree_cookie"]


def scenario_consumables(scenario: "ScenarioConfig", target: "TargetProfile") -> List[str]:
    c = scenario.consumables
    if c is None:
        return list(DEFAULT_CONSUMABLES) if target.is_boss and not target.is_pvp else []
    if isinstance(c, bool):
        return list(DEFAULT_CONSUMABLES) if c else []
    out: List[str] = []
    slots = set()
    for key in c:
        item = CONSUMABLES.get(str(key))
        if item and item["slot"] not in slots:
            slots.add(item["slot"])
            out.append(str(key))
    return out


def party_preset(ck: str, skills_db: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Optional support-party preset. Temporary entries repeat on their published cooldown."""
    cleric = {s["name"]: s for s in (skills_db.get("classes", {}).get("cleric") or [])}
    chanter = {s["name"]: s for s in (skills_db.get("classes", {}).get("chanter") or [])}
    out: List[Dict[str, Any]] = []
    # Light of Protection: 5.5% at level 1 and 17.5% at level 25. Level 20 = 15%.
    # Undefeated Mantra and Light of Protection do not stack; keep the highest.
    if ck not in ("cleric", "chanter"):
        name = "Undefeated Mantra" if chanter else "Light of Protection"
        out.append({
            "name": "Party: " + name, "duration": 3600.0, "cycle": 0.0,
            "stats": {"pve_dmg_boost_pct": 15.0, "pvp_dmg_boost_pct": 7.5, "pve_tol_pct": 15.0, "pvp_tol_pct": 7.5},
            "group": "protection_aura",
        })
    else:
        # A Cleric or Chanter already supplies one copy; the equivalent party aura does not stack.
        pass
    out.append({
        "name": "Party: Earth's Blessing", "duration": 10.0, "cycle": 30.0,
        "stats": {"double_chance_pct": 5.0, "attack_inc_pct": 5.0, "defense_pct": 5.0},
    })
    out.append({
        "name": "Party: Yustiel's Power", "duration": 10.0, "cycle": float((cleric.get("Yustiel's Power") or {}).get("cooldown") or 60.0),
        "stats": {"pve_tol_pct": 30.0, "pvp_tol_pct": 15.0, "block_points": 100.0},
    })
    out.append({
        "name": "Party: Light of Regeneration", "duration": 30.0, "cycle": 30.0,
        "stats": {}, "estimated": False,
    })
    return out



def _apply_extended_mechanics(ck: str, sk: Dict[str, Any], res: "ResolvedSkill", specs: Sequence[ParsedSpecialty]) -> None:
    """Separate timed party/self buffs, additional DoTs, consecutive uses and reaction triggers."""
    desc = str(sk.get("desc") or "")
    low_desc = desc.lower()
    res.requires_block = bool(re.match(r"\s*triggers on (?:block|parry)", low_desc))
    res.requires_crit = bool(re.match(r"\s*triggers on landing a critical hit", low_desc))
    res.guarantees_block = bool(re.search(r"guarantees (?:block|parry)", low_desc))
    res.persistent_aura = is_persistent_aura(sk)

    # Base defensive effects that older data did not encode as buffs.
    if res.category in ("Active", "Dp"):
        base_dur = skill_effect_duration(sk, res)
        if res.category == "Dp":
            parsed = describe_passive(res.name, desc)
            vals = dict(parsed["permanent"])
            if not vals:
                vals = dict(parsed["conditional"])
            # Shared wording: "Increases PvE Damage Boost and PvE Damage Tolerance by 5.5% ..."
            for m in re.finditer(r"increases\s+(pve|pvp)\s+damage boost and\s+(?:pve|pvp)\s+damage tolerance by\s+(\d+(?:\.\d+)?)%", low_desc):
                mode, val = m.group(1), float(m.group(2))
                if res.persistent_aura:
                    # Published: 5.5% at level 1, 17.5% at level 25.
                    val += (0.5 if mode == "pve" else 0.25) * max(0, res.level - 1)
                vals[mode + "_dmg_boost_pct"] = val
                vals[mode + "_tol_pct"] = val
            aliases = {"attack_inc_pct": {"attack_pct", "attack_inc_pct"}, "combat_speed_pct": {"speed_pct", "combat_speed_pct"},
                       "crit_dmg_boost_pct": {"critdmg_pct", "crit_dmg_boost_pct"}, "pve_dmg_boost_pct": {"pve_dmg_boost_pct", "dmg_pct"}}
            for k, v in vals.items():
                if k not in ("pve_tol_pct", "pvp_tol_pct", "max_hp_pct", "defense_pct", "accuracy_points", "crit_points",
                             "front_attack_dmg_pct", "back_attack_dmg_pct", "double_chance_pct", "perfect_pct", "multi_hit_pct",
                             "cooldown_reduction_pct", "weapon_damage_pct") and not res.persistent_aura:
                    continue
                keys = aliases.get(k, {k})
                if res.persistent_aura:
                    res.buffs = [b for b in res.buffs if b.get("stat") not in keys]
                if not any(b.get("stat") in keys and not b.get("fromSpec") for b in res.buffs):
                    cond_note = re.search(r"for\s+\d+(?:\.\d+)?s.*?when|when the effect ends", low_desc)
                    bdur = base_dur
                    if k in parsed["conditional"] and parsed["duration"]:
                        bdur = float(parsed["duration"])
                    res.buffs.append({"stat": k, "valuePct": v, "duration": bdur, "source": res.name, "fromDesc": True})
            if res.persistent_aura:
                for b in res.buffs:
                    b["duration"] = 3600.0

    base_dur = skill_effect_duration(sk, res)
    if ck == "templar" and res.name == "Battlefield Banner":
        # Client table: 10 s at level 1, +0.5 s per level.
        base_dur = 10.0 + .5 * max(0, res.level - 1)
        for b in res.buffs:
            b["duration"] = base_dur

    normalized_amps: List[Tuple[str, float, str]] = [(a[0], a[1], a[2]) for a in res.amplify]
    for ps in specs:
        text = ps.text
        low = text.lower()
        amp = parse_amplifier(text)
        if amp and not any(a[0] == amp[0] for a in normalized_amps):
            res.amplify.append((amp[0], amp[1], text))
            normalized_amps.append((amp[0], amp[1], text))

        if "extra damage" in low and "consecutive" in low:
            res.skill_dmg_pct -= ps.skill_dmg_pct
            res.consecutive_bonus = True
        m = re.search(r"grants?\s+(.+?)\s+effect\s+for\s+(\d+(?:\.\d+)?)s\s+on\s+(\d+)\s+consecutive uses", text, re.I)
        if m:
            res.consecutive_buff_name = m.group(1).strip()
            res.consecutive_buff_after = int(m.group(3))
            dur = float(m.group(2))
            if res.consecutive_buff_name.lower() == "power of judgment":
                res.consecutive_buffs = [("attack_inc_pct", 20.0, dur), ("front_attack_dmg_pct", 10.0, dur)]

        if re.search(r"lands? as (?:a )?multi-hit", low):
            res.guaranteed_multi_hit = True

        m = re.search(r"extra damage on landing \[([^\]]+)\]", text, re.I)
        if m and m.group(1) != res.name:
            res.skill_dmg_pct -= ps.skill_dmg_pct
            res.extra_stage_damage[m.group(1)] = res.extra_stage_damage.get(m.group(1), 0.0) + ps.skill_dmg_pct

        if re.search(r"(?:inflicts|fire|water|earth|wind)\s+.*?damage over time", low) and "removes" not in low and not res.is_dot and ps.skill_dmg_pct > 0:
            res.skill_dmg_pct -= ps.skill_dmg_pct
            if ck == "templar" and res.name == "Punishment":
                # Client: each tick is half of the initial flat damage, every 0.5 s for 3 s.
                res.extra_dot = {"flat_fraction": .5, "total_fraction": 0.0, "duration": 3.0, "interval": .5}
            else:
                res.extra_dot = {"flat_fraction": 0.0, "total_fraction": ps.skill_dmg_pct / 100.0,
                                 "duration": _duration_text(text) or 6.0, "interval": 0.0}

        m = re.search(r"x\s*(\d+(?:\.\d+)?)\s+damage over time", low)
        if m:
            if res.is_dot:
                res.dot_multiplier *= float(m.group(1))
            else:
                res.dot_target_multiplier = float(m.group(1))

        if re.search(r"\bon (?:block|parry)\b", low):
            mt = re.search(r"triggers\s+\[([^\]]+)\]\s+for\s+(\d+(?:\.\d+)?)s", text, re.I)
            if mt:
                if mt.group(1) not in [x[0] for x in res.block_triggers]:
                    res.block_triggers.append((mt.group(1), float(mt.group(2))))
                for rr in ps.reset_skills:
                    # This effect activates on a block, not when the defensive skill is cast.
                    if rr in res.resets:
                        res.resets.remove(rr)
                    res.block_resets.append((rr, 1.0))
                    if rr not in [x[0] for x in res.block_triggers]:
                        res.block_triggers.append((rr, float(mt.group(2))))
            mr = re.search(r"(\d+(?:\.\d+)?)%\s*chance to reset (?:\[([^\]]+)\] )?cooldown on (?:block|parry)", text, re.I)
            if mr:
                target_n = mr.group(2) or res.name
                chance = float(mr.group(1)) / 100.0
                res.block_resets.append((target_n, chance))
                res.reset_chances = [x for x in res.reset_chances if x != (ps.reset_chances[0][0] if ps.reset_chances else "", chance)]
            if re.search(r"on (?:block|parry)\b", low) and (ps.self_buffs or _short_trait_stats(text)):
                delayed = dict(_short_trait_stats(text))
                for st_k, val, _d in ps.self_buffs:
                    delayed.setdefault(st_k, val)
                    res.buffs = _remove_one_buff(res.buffs, st_k, val)
                for st_k, val in delayed.items():
                    res.reaction_buffs.append({"trigger": event_trigger_of(text, "block"), "stat": st_k, "valuePct": val,
                                               "duration": _duration_text(text) or base_dur, "source": res.name, "fromSpec": True})

        if res.category == "Dp":
            res.stigma_traits.append({"level": ps.level, "text": text})
            dur = _duration_text(text) or base_dur
            # Convert stigma-wide offensive traits that were stored as damage of the stigma itself.
            short = _short_trait_stats(text)
            reaction = bool(re.search(r"\bon (?:block|parry|evasion|dodge)\b", low))
            is_enemy_only = bool(re.search(r"target'?s? enemy|enemy combat speed", low)) or text.strip().startswith("-")
            spirit_only = bool(re.search(r"\bto spirit\b|\bof spirit\b", low)) and "caster" not in low
            has_own_damage = res.atk_ratio_pct > 0 or res.flat_dmg > 0
            global_trait = (
                (not has_own_damage)
                or bool(re.search(r"for (?:the )?(?:duration|\d+(?:\.\d+)?s)|duration", low))
                or bool(re.search(r"pve damage boost|pvp damage boost|weapon damage boost", low) and not re.search(r"skill damage|deals", low))
            )
            if short and global_trait and not reaction and not is_enemy_only and not spirit_only and not amp:
                converted = False
                for k, v in short.items():
                    # Keep a non-buff attack stigma's own critical modifiers local unless timed.
                    if k == "multi_hit_pct" and has_own_damage and not re.search(r"for (?:the )?duration", low):
                        continue
                    existing = [b for b in res.buffs if b.get("fromSpec") and _canonical_buff(str(b.get("stat"))) == _canonical_buff(k)]
                    parsed_self = any(_canonical_buff(a[0]) == _canonical_buff(k) for a in ps.self_buffs)
                    if not parsed_self:
                        if existing and any(abs(float(b.get("valuePct") or 0)) > 0 for b in existing):
                            existing[0]["valuePct"] = float(existing[0].get("valuePct") or 0) + v
                        else:
                            res.buffs.append({"stat": k, "valuePct": v, "duration": dur, "source": res.name, "fromSpec": True})
                        converted = True
                    else:
                        for b in existing:
                            b["duration"] = dur
                if converted:
                    if ps.skill_dmg_pct:
                        res.skill_dmg_pct -= ps.skill_dmg_pct
                        ps_skill = True
                    if ps.skill_multi_hit_pct and "multi_hit_pct" in short:
                        res.skill_multi_hit_pct -= ps.skill_multi_hit_pct
                    if ps.perfect_pct and "perfect_pct" in short:
                        res.perfect_pct -= ps.perfect_pct
            m = re.search(r"\+\s*(\d+(?:\.\d+)?)\s+stagger gauge damage", low)
            if m:
                res.stagger_value += float(m.group(1))
            m = re.search(r"-\s*(\d+(?:\.\d+)?)\s+(?:target\s+)?critical hit resist", low)
            if m:
                res.buffs.append({"stat": "crit_points", "valuePct": float(m.group(1)), "duration": dur, "source": res.name, "fromSpec": True})

            # Align stigma trait tolerance with the duration of the stigma itself.
            for st_k, val, d0 in ps.self_buffs:
                if not reaction:
                    for b in res.buffs:
                        if b.get("fromSpec") and b.get("stat") == st_k and float(b.get("valuePct") or 0) == float(val):
                            b["duration"] = _duration_text(text) or base_dur

    # Named debuffs: use the debuff's own duration and only the extension that names it.
    named_effects = list(re.finditer(r"inflict(?:s)?\s+([A-Z][A-Za-z' ]+?)\s+for\s+(\d+(?:\.\d+)?)s", desc))
    defined = [m for m in named_effects if re.search(re.escape(m.group(1).strip()) + r"\s*:", desc)]
    for m in (defined or named_effects)[:1]:
        effect = m.group(1).strip()
        dur = float(m.group(2))
        for ps in specs:
            for add, label in re.findall(r"\+\s*(\d+(?:\.\d+)?)s\s+([A-Za-z][A-Za-z' ]*?)\s+duration", ps.text):
                if label.strip().lower() == effect.lower():
                    dur += float(add)
        for d in res.debuffs:
            if d.get("fromSpec"):
                d["duration"] = dur

    # A modifier restricted to another named skill in a following step is handled by that step.
    if res.category == "Dp" and any("consecutive use" in ps.text.lower() for ps in specs) and (res.atk_ratio_pct <= 0 and res.flat_dmg <= 0):
        # Defensive stigmas have no listed damage; keep their own consecutive uses only if useful.
        pass


def _remove_one_buff(buffs: List[Dict[str, Any]], stat: str, val: float) -> List[Dict[str, Any]]:
    out = list(buffs)
    for i, b in enumerate(out):
        if b.get("fromSpec") and b.get("stat") == stat and float(b.get("valuePct") or 0) == float(val):
            del out[i]
            break
    return out


_BUFF_ALIASES = {
    "attack_pct": "attack_inc_pct",
    "speed_pct": "combat_speed_pct",
    "critdmg_pct": "crit_dmg_boost_pct",
}


def _canonical_buff(k: str) -> str:
    return _BUFF_ALIASES.get(k, k)


def _amplifier_duration(sk: Dict[str, Any], res: "ResolvedSkill", text: str) -> float:
    return _duration_text(text) or skill_effect_duration(sk, res)


def classify_and_resolve_skill(
    class_key: str,
    sk: Dict[str, Any],
    level: int,
    selected_spec_indices: Sequence[int],
    all_skills_with_specs: Optional[Dict[str, Tuple[Dict[str, Any], Sequence[int]]]] = None,
) -> ResolvedSkill:
    """Resolve a skill's exact raw stats, specialties, and macro/manual/spacebar classification."""
    ck = class_key.lower()
    name = sk["name"]
    desc = sk.get("desc") or ""
    dl = desc.lower()
    tags = set(sk.get("tags") or [])

    parsed_all = parse_skill_specialties(sk)
    unlocked_specs: List[ParsedSpecialty] = []
    # Stigma traits are cumulative and unlock automatically; only normal skills choose Specialties.
    effective_indices = range(1, len(parsed_all) + 1) if sk.get("category") == "Dp" and level > 0 else (selected_spec_indices or [])
    for idx in dict.fromkeys(effective_indices):
        if 1 <= idx <= len(parsed_all):
            ps = parsed_all[idx - 1]
            if level >= ps.level:
                unlocked_specs.append(ps)

    cd = float(sk.get("cooldown") or 0.0)
    mp = float(sk.get("mp") or 0.0)
    cast_time = float(sk.get("castTime") or 0.0)
    charges = max(1, int(sk.get("charges") or 1))
    buffs = [dict(b) for b in (sk.get("buffs") or [])]
    debuffs = [dict(d) for d in (sk.get("debuffs") or [])]
    resets = list(sk.get("resets") or [])
    triggers = list(sk.get("triggers") or [])
    triggered_by = list(sk.get("triggeredBy") or [])

    res = ResolvedSkill(
        name=name,
        category=str(sk.get("category") or "Active"),
        level=level,
        cooldown=cd,
        mp_cost=mp,
        cast_time_sec=cast_time,
        base_cancel_ms=MEASURED_CANCEL_MS.get(name, float(TUNABLES["default_skill_cancel_ms"]["value"])),
        # The published damage is the total for one use, divided among its hits.
        atk_ratio_pct=float(sk.get("atkRatio") or 0.0),
        flat_dmg=_skill_flat_at_level(sk, level),
        num_hits=_parse_hits(desc),
        targets=max(1, int(sk.get("targets") or 1)),
        charges=charges,
        stagger_value=float(sk.get("stagger") or 0.0),
        is_dot=("dot" in tags),
        dot_duration_sec=_parse_dot_duration(desc) if "dot" in tags else 0.0,
        is_stagger_window_only=(bool(re.search(r"\b(?:afflicted with stagger|inflicted with stagger|stagger(?:ed)? target)\b", dl)) or name == "Flash Rampage"),
        is_spacebar_cc_break=(name in SPACEBAR_CC_BREAK_SKILLS),
        is_dash_or_pull=(
            _engine_is_dash_or_pull(ck, sk)
        ),
        is_on_use_limited_defensive=False,
        is_cc_skill=("cc" in tags or any(w in dl for w in ("stun", "knockdown", "root", "knockback", "sleep", "fear"))),
        cc_weight=1.0 if ("cc" in tags or any(w in dl for w in ("stun", "knockdown", "root"))) else 0.0,
        triggers=triggers,
        triggered_by=triggered_by,
        resets=resets,
        buffs=buffs,
        debuffs=debuffs,
        mp_restore_base=_parse_mp_restore(desc),
    )

    for b in res.buffs:
        if b.get("perLevel"):
            b["valuePct"] = round(float(b.get("valuePct") or 0) + float(b["perLevel"]) * max(0, int(level) - 1), 3)
    res.cooldown_immune = "unaffected by cooldown reduction effects from skills" in dl
    res.requires_cc = not res.is_spacebar_cc_break and _requires_crowd_control(dl)
    if res.category in ("Active", "Dp"):
        res.buffs.extend(_description_buffs(name, desc, res.buffs, tags))
        for dm in re.finditer(r"reduces (?:the )?(?:target(?:'s)? )?defense by\s*(\d+(?:\.\d+)?)\s*%(?:\s*for\s*(\d+(?:\.\d+)?)\s*s)?", dl):
            if not any(d.get("stat") == "def_down_pct" for d in res.debuffs):
                res.debuffs.append({"stat": "def_down_pct", "valuePct": float(dm.group(1)), "duration": float(dm.group(2) or 5.0), "source": name})
        taken = re.search(r"increases damage taken from the (?:caster|spirit) by\s*(\d+(?:\.\d+)?)\s*%", dl)
        if taken and not any(d.get("stat") == "dmg_taken_up_pct" for d in res.debuffs):
            td = re.search(r"for\s*(\d+(?:\.\d+)?)\s*s", dl)
            res.debuffs.append({"stat": "dmg_taken_up_pct", "valuePct": float(taken.group(1)), "duration": float(td.group(1)) if td else 5.0, "source": name})
    # Apply unlocked specialties (raw stats, never bogus baked dmg_pct)
    dur_add = 0.0
    mp_pct_bonus = 0.0
    for ps in unlocked_specs:
        res.skill_dmg_pct += ps.skill_dmg_pct
        res.cc_immune_dmg_pct += ps.cc_immune_dmg_pct
        res.single_target_dmg_pct += ps.single_target_dmg_pct
        res.guaranteed_crit = res.guaranteed_crit or ps.guaranteed_crit
        res.ignore_parry = res.ignore_parry or ps.ignore_parry
        res.mp_cost_mult *= ps.mp_cost_mult
        res.mp_restore_pct += ps.mp_restore_pct
        res.mp_restore_flat += ps.mp_restore_flat
        res.self_speed_pct += ps.self_speed_pct
        res.perfect_pct += ps.perfect_pct
        res.trigger_skills.extend(ps.trigger_skills)
        res.reset_chances.extend(ps.reset_chances)
        if ps.extra_targets:
            res.targets = max(res.targets, ps.extra_targets)
        if ps.cast_time_red:
            res.cast_time_sec = max(0.0, res.cast_time_sec - ps.cast_time_red)
        if ps.cooldown_pct and res.cooldown > 0:
            res.cooldown = max(1.0, res.cooldown * max(0.1, 1.0 - ps.cooldown_pct / 100.0))
        for amp_name, amp in ps.amplify:
            if amp < 0:
                if amp_name == name and res.cooldown > 0:
                    res.cooldown = max(1.0, res.cooldown * max(0.1, 1.0 + amp))
                elif all_skills_with_specs and amp_name in all_skills_with_specs:
                    base_cd = float(all_skills_with_specs[amp_name][0].get("cooldown") or 0.0)
                    res.cross_skill_cdr.append((amp_name, base_cd * -amp))
                continue
            res.amplify.append((amp_name, amp, ps.text))
        res.skill_multi_hit_pct += ps.skill_multi_hit_pct
        res.skill_crit_pct += ps.skill_crit_pct
        res.back_attack_dmg_pct += ps.back_attack_dmg_pct
        res.conditional_cc_dmg_pct += ps.conditional_cc_dmg_pct
        res.charge_bonus_pct += ps.charge_bonus_pct
        res.pve_tol_pct += ps.pve_tol_pct
        res.pvp_tol_pct += ps.pvp_tol_pct
        res.shield_hp_pct += ps.shield_hp_pct
        res.heal_hp_pct += ps.heal_hp_pct
        res.block_flat += ps.block_flat
        res.mp_restore_base += ps.mp_restore_flat
        mp_pct_bonus += ps.mp_restore_pct
        res.charges += ps.extra_charges
        dur_add += ps.duration_add_sec
        if ps.remove_cooldown:
            res.cooldown = 0.0
        elif ps.self_cdr_sec > 0.0 and res.cooldown > 0.0:
            res.cooldown = max(1.0, res.cooldown - ps.self_cdr_sec)
        res.cross_skill_cdr.extend(ps.cross_skill_cdr)
        for r in ps.reset_skills:
            if r not in res.resets:
                res.resets.append(r)
        if ps.adds_chain_stage:
            res.adds_chain_stage = ps.adds_chain_stage
        if ps.becomes_dash or ps.is_pull:
            res.is_dash_or_pull = True
        if ps.is_cc:
            res.is_cc_skill = True
            res.cc_weight += 0.5
        for stat_k, val, dur in ps.self_buffs:
            res.buffs.append({"stat": stat_k, "valuePct": val, "duration": dur, "source": name, "fromSpec": True})
        for stat_k, val, dur in ps.target_debuffs:
            res.debuffs.append({"stat": stat_k, "valuePct": val, "duration": dur, "source": name, "fromSpec": True})

    _apply_extended_mechanics(ck, sk, res, unlocked_specs)

    if mp_pct_bonus > 0.0 and res.mp_restore_base > 0.0:
        res.mp_restore_base *= 1.0 + mp_pct_bonus / 100.0
    if dur_add > 0.0:
        named_fixed = set()
        for ps in unlocked_specs:
            for _add, label in re.findall(r"\+\s*(\d+(?:\.\d+)?)s\s+([A-Za-z][A-Za-z' ]*?)\s+duration", ps.text):
                if re.search(r"inflict(?:s)?\s+" + re.escape(label.strip()) + r"\s+for", desc, re.I):
                    named_fixed.add("debuffs")
        for b in res.buffs:
            b["duration"] = float(b.get("duration") or 8.0) + dur_add
        for d in res.debuffs:
            if not (d.get("fromSpec") and "debuffs" in named_fixed):
                d["duration"] = float(d.get("duration") or 8.0) + dur_add
    for ps in unlocked_specs:
        pt = ps.text.lower()
        dtm = re.search(r"\+\s*(\d+(?:\.\d+)?)\s*s\s+(?:damage over time|\w+ duration)", pt)
        if dtm and res.dot_duration_sec > 0 and re.search(r"damage over time|bleed|poison|burn|curse", pt):
            add_dt = float(dtm.group(1))
            res.skill_dmg_pct += 60.0 * add_dt / max(1.0, res.dot_duration_sec)
            res.dot_duration_sec += add_dt

    # Check if another equipped skill has a cross-skill CDR targeting THIS skill (e.g., Vicious Strike #4 -> Warding Strike)
    has_external_cdr = False
    if all_skills_with_specs:
        for other_name, (other_sk, other_specs) in all_skills_with_specs.items():
            if other_name == name:
                continue
            for ps in parse_skill_specialties(other_sk):
                if ps.index in (other_specs or []) or other_sk.get("category") == "Dp":
                    for tgt, _sec in ps.cross_skill_cdr:
                        if tgt.lower() == name.lower():
                            has_external_cdr = True

    # Determine effective buff uptime to identify near-continuous-uptime buffs
    max_buff_dur = max((float(b.get("duration") or 0.0) for b in res.buffs), default=0.0)

    eff_cd_est = res.cooldown * (0.35 if has_external_cdr else 1.0)
    near_continuous_buff = max_buff_dur > 0.0 and eff_cd_est > 0.0 and (max_buff_dur / eff_cd_est) >= 0.45

    is_def_only = ("shield" in tags or "defensive" in tags or "heal" in tags) and res.atk_ratio_pct <= 0.0
    # A base healing/shield effect is real sustain, not only a duration marker.
    for b in res.buffs:
        if not b.get("fromSpec"):
            if b.get("stat") == "shield_hp_pct":
                res.shield_hp_pct += float(b.get("valuePct") or 0.0)
            elif b.get("stat") == "heal_hp_pct":
                res.heal_hp_pct += float(b.get("valuePct") or 0.0)
    is_limited_def = ("shield" in tags or "block" in dl) and not near_continuous_buff and res.cooldown >= 15.0
    one_hit_defense = bool(re.search(r"\bresists? (?:one|1|a single) (?:skill )?attack", dl))
    res.is_on_use_limited_defensive = is_def_only or is_limited_def or one_hit_defense

    # Final usage classification (strictly honoring all user rules)
    if res.is_spacebar_cc_break:
        res.usage_class = "spacebar"
        res.usage_role = "Spacebar CC-Break"
    elif res.is_stagger_window_only:
        res.usage_class = "manual"
        res.usage_role = "Stagger Window"
    elif res.is_dash_or_pull:
        res.usage_class = "manual"
        res.usage_role = "Dash / Proc Reset" if (res.triggers or res.resets) else "Dash / Pull Utility"
    elif one_hit_defense:
        res.usage_class = "manual"
        res.usage_role = "Manual Utility"
    elif near_continuous_buff:
        res.usage_class = "macro"
        res.usage_role = "Near-Continuous Buff"
    elif "Dodge" in triggered_by:
        res.usage_class = "manual"
        res.usage_role = "Manual Utility"
    elif res.is_on_use_limited_defensive or "taunt" in name.lower():
        res.usage_class = "manual"
        res.usage_role = "Manual Utility"
    else:
        res.usage_class = "macro"
        res.usage_role = "Macro"

    # A description-derived generic buff must not duplicate the same specific effect.
    equivalents = {
        "dmg_pct": {"pve_dmg_boost_pct"},
        "dmg_reduction_pct": {"pve_tol_pct"},
        "speed_pct": {"combat_speed_pct"},
        "attack_pct": {"attack_inc_pct"},
    }
    kept: List[Dict[str, Any]] = []
    for b in res.buffs:
        st_b = str(b.get("stat") or "")
        if b.get("fromDesc"):
            eq = equivalents.get(st_b, set())
            if any(o is not b and o.get("stat") in eq and not o.get("fromSpec") for o in res.buffs):
                continue
            if st_b == "speed_pct" and re.search(r"reduces?\s+(?:the\s+)?enemy(?:'s)?\s+(?:move speed and\s+)?combat speed", dl) \
                    and not re.search(r"increases?\s+(?:the caster's\s+)?combat speed", dl):
                continue
        kept.append(b)
    # Sum distinct traits affecting the same stat; add_buff stores one entry per source and stat.
    merged_b: List[Dict[str, Any]] = []
    for b in kept:
        same = next((o for o in merged_b if _canonical_buff(str(o.get("stat") or "")) == _canonical_buff(str(b.get("stat") or ""))
                     and abs(float(o.get("duration") or 8) - float(b.get("duration") or 8)) < 1e-6), None)
        if same is not None and (b.get("fromSpec") or same.get("fromSpec")) and not (
                b.get("fromDesc") and same.get("fromDesc")):
            same["valuePct"] = float(same.get("valuePct") or 0) + float(b.get("valuePct") or 0)
        else:
            merged_b.append(b)
    res.buffs = merged_b
    if "chain_stage" in tags:
        res.usage_class = "manual"
        res.usage_role = "Chain Follow-up"
    return res


# ---------------------------------------------------------------------------
# Discrete-Event Simulation Engine (Single Iteration)
# ---------------------------------------------------------------------------
_EV_ACTION_READY = 10
_EV_DOT_TICK = 20
_EV_STAGGER_END = 30
_EV_INCOMING_CC = 40
_EV_MOVEMENT_START = 50
_EV_MOVEMENT_END = 51
_EV_ENEMY_ATTACK = 60
_EV_SCENARIO_BUFF = 61
_EV_KILL = 62


def _resolve_tunable(name: str, overrides: Dict[str, Any]) -> Any:
    if name in overrides:
        return overrides[name]
    return TUNABLES[name]["value"]


def simulate_once(
    build: BuildSpec,
    target: TargetProfile,
    scenario: ScenarioConfig,
    skills_db: Dict[str, Any],
    rng: SplitMix64,
    record_log: bool = False,
) -> Dict[str, Any]:
    """Run one full discrete-event combat iteration with exact Season 2 mechanics."""
    ck = build.class_key.lower()
    rng = _SkillRandomStreams(rng)
    raw_list = skills_db.get("classes", {}).get(ck) or []
    skill_map: Dict[str, Dict[str, Any]] = {}
    for s in raw_list:
        # Prefer Active/Dp primary skill row if duplicate names exist
        if s["name"] not in skill_map or s.get("category") in ("Active", "Dp"):
            skill_map[s["name"]] = s

    ov = scenario.tunable_overrides
    t_multi_ratio = float(_resolve_tunable("multi_hit_extra_ratio", ov))
    t_mh = tuple(float(_resolve_tunable(f"multi_hit_chance_{i}", ov)) for i in range(1, 5))
    t_perf_ratio = float(_resolve_tunable("perfect_bonus_ratio", ov))
    t_parry_mult = float(_resolve_tunable("parry_damage_mult", ov))
    t_parry_slope = float(_resolve_tunable("parry_slope_per_100_acc_deficit", ov))
    t_pvp_def_f = float(_resolve_tunable("pvp_defense_factor", ov))
    t_pvp_mult = float(_resolve_tunable("pvp_global_damage_mult", ov))
    t_stagger_mult = float(_resolve_tunable("stagger_exhaust_damage_mult", ov))
    t_dot_tick = float(_resolve_tunable("dot_tick_interval_sec", ov))
    t_dot_snap = bool(_resolve_tunable("dot_snapshot_buffs", ov))
    t_jit_lo = float(_resolve_tunable("press_jitter_min_ms", ov))
    t_jit_hi = float(_resolve_tunable("press_jitter_max_ms", ov))
    t_lmb_ms = float(_resolve_tunable("default_lmb_cancel_ms", ov))
    t_chg_ms = float(_resolve_tunable("charge_overhead_ms", ov))
    t_cc_react_sec = float(_resolve_tunable("player_cc_break_reaction_ms", ov)) / 1000.0
    t_rear_crit = float(_resolve_tunable("rear_crit_bonus_pct", ov))

    # Resolve all equipped skills
    all_with_specs = {
        n: (skill_map[n], build.specialties.get(n, []))
        for n in build.skill_levels
        if n in skill_map
    }
    resolved: Dict[str, ResolvedSkill] = {
        n: classify_and_resolve_skill(ck, sk, build.skill_levels[n], specs, all_with_specs)
        for n, (sk, specs) in all_with_specs.items()
    }

    # Ensure LMB basic is resolved when hold_lmb_rmb is active
    lmb_name = CLASS_LMB_BASIC.get(ck)
    if lmb_name and lmb_name in skill_map and lmb_name not in resolved:
        resolved[lmb_name] = classify_and_resolve_skill(
            ck, skill_map[lmb_name], build.skill_levels.get(lmb_name, 1), build.specialties.get(lmb_name, []), all_with_specs
        )
    if lmb_name and lmb_name in resolved:
        resolved[lmb_name].base_cancel_ms = MEASURED_CANCEL_MS.get(lmb_name, t_lmb_ms)

    advanced = build.passive_levels is not None
    passives: Dict[str, Dict[str, Any]] = {}
    passive_rows: Dict[str, Dict[str, Any]] = {}
    for row in raw_list:
        if row.get("category") == "Passive":
            old = passive_rows.get(row["name"])
            if old is None or ("—" in str(old.get("desc") or "") or "@{" in str(old.get("desc") or "")):
                passive_rows[row["name"]] = row
    if advanced and scenario.enable_passives:
        included = build.included_passive_levels or {}
        for pn, plv in (build.passive_levels or {}).items():
            row = passive_rows.get(pn)
            if row is None or int(plv or 0) <= 0:
                continue
            q = passive_rules(ck, row)
            lv = int(plv)
            scaled = dict(q)
            for part in ("permanent", "conditional", "debuff"):
                scaled[part] = {k: passive_value_at_level(ck, pn, k, float(v), lv) for k, v in q[part].items()}
            base_lv = int(included.get(pn, 0) or 0)
            scaled["included"] = {k: passive_value_at_level(ck, pn, k, float(v), base_lv) for k, v in q["permanent"].items()}
            scaled["level"] = lv
            if q.get("damage"):
                dmg = dict(q["damage"])
                if float(row.get("damagePerLevel") or 0) > 0:
                    dmg["flat"] = _skill_flat_at_level(row, lv)
                scaled["damage"] = dmg
            passives[pn] = scaled

    # Generic cross-skill amplifiers: source -> target skill and multiplier, active only during the source effect.
    amplifiers: Dict[str, Dict[str, Any]] = {}
    amp_until: Dict[str, float] = {}
    for rs in resolved.values():
        for ai, (amp_name, amp, amp_text) in enumerate(rs.amplify):
            if amp_name == rs.name and (rs.buffs or rs.debuffs):
                for b in rs.buffs + rs.debuffs:
                    b["valuePct"] = float(b.get("valuePct") or 0) * amp
                continue
            key = rs.name + "|" + amp_name + "|" + str(ai)
            amplifiers[key] = {
                "source": rs.name, "target": amp_name, "mult": float(amp),
                "duration": _amplifier_duration(skill_map.get(rs.name, {}), rs, amp_text) + max(
                    0.0, sum(ps.duration_add_sec for ps in parse_skill_specialties(skill_map.get(rs.name, {}))
                             if rs.category == "Dp" and rs.level >= ps.level)),
                "damage_only": "damage boost effect" in amp_text.lower(),
                "text": amp_text,
            }
    # Passives can also describe an amplification while another named skill is active.
    for pn, q in passives.items():
        desc_p = str(passive_rows[pn].get("desc") or "")
        for mm in re.finditer(r"multiplies the .*? by\s+(\d+(?:\.\d+)?)\s+during\s+([A-Z][\w' ]+)", desc_p):
            during = mm.group(2).strip()
            source_row = next((s for n, s in skill_map.items() if n.lower() == during.lower() or s["name"].lower() in during.lower()), None)
            source_n = during
            amplifiers[pn + "|during|" + pn] = {
                "source": pn if pn else source_n, "target": pn, "mult": float(mm.group(1)),
                "duration": 10.0, "damage_only": True, "text": mm.group(0), "passive_source": during,
            }

    # Spacebar CC-break skill (strictly outside macro & chains!)
    space_skill: Optional[ResolvedSkill] = None
    for rs in resolved.values():
        if rs.is_spacebar_cc_break:
            space_skill = rs
            break

    # Apply capped CDR & MP cost reduction (confirmed 60% caps)
    stats = build.stats
    if advanced:
        for pn_c, q_c in passives.items():
            conv = float((passive_rows[pn_c].get("eventRule") or {}).get("convertMpToHp") or 0.0)
            included_c = int((build.included_passive_levels or {}).get(pn_c, 0) or 0)
            if conv and not included_c:
                stats = replace(stats, hp=stats.hp + stats.max_mp * conv)
    converted_hp = float(stats.hp - build.stats.hp) if advanced else 0.0
    cdr_mult = 1.0 - min(0.60, max(0.0, stats.cooldown_reduction_pct / 100.0))
    mp_mult = 1.0 - min(0.60, max(0.0, stats.mp_cost_reduction_pct / 100.0))

    if advanced:
        for ck_item in scenario_consumables(scenario, target):
            extra_mp = float(CONSUMABLES[ck_item]["stats"].get("max_mp_flat", 0.0))
            if extra_mp:
                stats = replace(stats, max_mp=stats.max_mp + extra_mp)

    # Build macro columns (filtering out Spacebar CC-break & locked manual dashes/pulls if passed)
    macro_cols: List[List[str]] = []
    macro_skill_set = set()
    for k in build.macro_keys:
        col = [
            n for n in (build.key_chains.get(k) or [])
            if n in resolved and not resolved[n].is_spacebar_cc_break
        ][:4]
        if col:
            macro_cols.append(col)
            macro_skill_set.update(col)

    # Build manual priority queue
    manual_queue: List[Dict[str, str]] = []
    seen_manual = set()
    for entry in build.manual_priority:
        sn = entry.get("skill", "")
        if sn in resolved and not resolved[sn].is_spacebar_cc_break and sn not in macro_skill_set and sn not in seen_manual:
            manual_queue.append({"skill": sn, "timing": entry.get("timing", "opener_cd")})
            seen_manual.add(sn)
    for n, rs in resolved.items():
        if n in seen_manual or n in macro_skill_set or rs.is_spacebar_cc_break or n == lmb_name:
            continue
        if rs.is_stagger_window_only:
            tm = "stagger_only"
        elif rs.is_dash_or_pull and (rs.triggers or rs.resets):
            tm = "between_procs"
        elif rs.usage_class == "manual":
            # Guards stay manual and out of the macro. A guard that opens a proc on Block
            # is still used by hand, just before a boss hit, once that proc set has ended.
            if rs.guarantees_block and rs.block_triggers and not (skill_map.get(n) or {}).get("useGuardOffensively"):
                tm = "before_incoming"
            else:
                tm = "hold" if (rs.is_on_use_limited_defensive or rs.is_dash_or_pull) else "opener_cd"
        else:
            tm = "opener_cd"
        manual_queue.append({"skill": n, "timing": tm})
        seen_manual.add(n)

    # State variables
    duration = max(10.0, float(scenario.duration_sec))
    macro_delay_sec = max(0.010, float(scenario.macro_delay_ms) / 1000.0)
    front_pct = target.front_pct if scenario.front_pct_override is None else scenario.front_pct_override
    back_pct = target.back_pct if scenario.back_pct_override is None else scenario.back_pct_override
    if scenario.front_pct_override is None and scenario.back_pct_override is None:
        pos_mode = scenario.position
        if pos_mode == "front":
            front_pct, back_pct = 1.0, 0.0
        elif pos_mode == "back":
            front_pct, back_pct = 0.0, 1.0
        elif pos_mode == "auto" and ck in FRONT_POSITION_CLASSES and not target.is_pvp and target.category not in ("dummy", "training") and "dummy" not in target.name.lower():
            front_pct, back_pct = FRONT_POSITION_CLASSES[ck]
    front_pct = max(0.0, min(1.0, float(front_pct)))
    back_pct = max(0.0, min(1.0 - front_pct, float(back_pct)))

    cooldowns: Dict[str, float] = {}
    triggered_until: Dict[str, float] = {}
    active_buffs: List[Dict[str, Any]] = []  # {source, stat, value, start, until}
    active_debuffs: List[Dict[str, Any]] = []
    # Per-buff uptime intervals: source_skill -> list of (start, end)
    buff_intervals: Dict[str, List[Tuple[float, float]]] = {}
    combo_stage_idx: Dict[str, int] = {}
    combo_until: Dict[str, float] = {}
    consecutive: Dict[str, Dict[str, Any]] = {}
    passive_until: Dict[str, float] = {}
    passive_ready: Dict[str, float] = {}
    passive_damage_ready: Dict[str, float] = {}
    proc_counts: Dict[str, int] = {}
    acc_stacks: Dict[str, Tuple[int, float]] = {}
    incoming_hit_damage = 0.0
    passive_stacks: Dict[str, Tuple[int, float]] = {}
    passive_damage: Dict[str, float] = {}
    event_counts: Dict[str, int] = {}
    chain_resets: Dict[str, int] = {}
    amplified_names = {a["target"] for a in amplifiers.values()}
    block_arm_until: Dict[str, float] = {}
    dot_until: Dict[str, float] = {}
    multi_procs = 0
    hit_events: set = set()
    position_counts = {"front": 0, "back": 0, "flank": 0}
    skill_dot_dmg: Dict[str, float] = {}
    rage = 0.0
    rage_max = 1000.0
    reaction_rng = SplitMix64(rng.seed ^ 0xA5A5A5A5C3C3C3C3)
    last_action = ""
    last_source = "macro"
    guaranteed_used: set = set()
    pending_guarantees: List[str] = []
    evade_arm_until: Dict[str, float] = {}
    # Estimate: a boss encounter brings the player below half health twice in a long fight.
    low_hp_marks: List[float] = [max(10.0, float(scenario.duration_sec)) * f for f in (.35, .75)]

    mp = stats.max_mp
    last_mp_t = 0.0
    mp_spent = 0.0
    mp_restored = 0.0
    mp_starved_casts = 0
    mp_blocked_checks = 0

    stagger_accum = 0.0
    stagger_active_until = -1.0
    stagger_next_eligible = 0.0
    stagger_breaks = 0

    moving_until = -1.0
    cc_locked_until = -1.0
    tenacity_until = -1.0
    space_break_uses = 0
    space_break_uptime_saved = 0.0
    cc_time_lost = 0.0

    total_dmg = 0.0
    burst_15s_dmg = 0.0
    dot_dmg_total = 0.0
    skill_dmg: Dict[str, float] = {}
    skill_casts: Dict[str, int] = {}
    skill_hits: Dict[str, int] = {}
    crit_hits = 0
    double_hits = 0
    perfect_hits = 0
    multi_extra_hits = 0
    parried_hits = 0
    total_direct_hits = 0
    effective_cc_score = 0.0
    shield_heal_ehp = 0.0
    macro_step = 0
    weave_next_basic = False
    event_log: List[Dict[str, Any]] = []

    # Priority queue: (time, seq, ev_type, payload)
    heap: List[Tuple[float, int, int, Any]] = []
    seq = 0

    def push(ev_t: float, ev_type: int, payload: Any = None) -> None:
        nonlocal seq
        if ev_t <= duration + 1e-6:
            seq += 1
            heapq.heappush(heap, (ev_t, seq, ev_type, payload))

    # Scenario buffs are refreshed for the whole boss fight.
    consumable_keys = scenario_consumables(scenario, target)
    initial_buffs: List[Tuple[str, Dict[str, float], float]] = []
    for ck_item in consumable_keys:
        item = CONSUMABLES[ck_item]
        vals = dict(item["stats"])
        if ck_item == "holiday_candy_cane":
            vals["dmg_pct"] = float(_resolve_tunable("consumable_candy_damage_pct", ov))
        initial_buffs.append((item["name"], vals, duration + 1.0))
    if scenario.party_buffs and not target.is_pvp:
        own_auras = {n: rs for n, rs in resolved.items() if rs.persistent_aura}
        for party in party_preset(ck, skills_db):
            vals = dict(party["stats"])
            if party.get("group") == "protection_aura" and own_auras:
                continue
            cycle = float(party.get("cycle") or 0.0)
            if cycle <= 0:
                initial_buffs.append((party["name"], vals, duration + 1.0))
            else:
                start_p = 0.0
                while start_p < duration:
                    push(start_p, _EV_SCENARIO_BUFF, (party["name"], vals, float(party["duration"])))
                    start_p += cycle
        if ck in ("templar", "gladiator"):
            pass
    for bn, vals, bd in initial_buffs:
        for k, v in vals.items():
            active_buffs.append({"source": bn, "stat": k, "value": float(v), "start": 0.0, "until": bd})
        buff_intervals.setdefault(bn, []).append((0.0, min(duration, bd)))

    for rs_a in resolved.values():
        if rs_a.persistent_aura and advanced:
            for b in rs_a.buffs:
                k = str(b.get("stat") or "dmg_pct")
                existing_a = next((x for x in active_buffs if x["source"] == rs_a.name and x["stat"] == k), None)
                if existing_a is None:
                    active_buffs.append({"source": rs_a.name, "stat": k, "value": float(b.get("valuePct") or 0), "start": 0.0, "until": duration + 1.0})
            buff_intervals.setdefault(rs_a.name, []).append((0.0, duration))

    pressure = scenario.incoming_pressure
    if pressure == "auto":
        pressure = "tank" if ck in ("templar", "gladiator") else "off_tank"
    if target.category in ("dummy", "training") or "dummy" in target.name.lower():
        if scenario.incoming_pressure == "auto":
            pressure = "none"
    incoming_interval = float(scenario.boss_hit_interval_sec or _resolve_tunable("boss_hit_interval_sec", ov))
    if pressure == "off_tank":
        incoming_interval /= max(.05, float(_resolve_tunable("off_tank_hit_rate_mult", ov)))
    next_enemy_attack = min(1.0, incoming_interval) if (advanced and pressure != "none" and incoming_interval > 0) else 1e9
    if advanced and pressure != "none" and incoming_interval > 0:
        push(min(1.0, incoming_interval), _EV_ENEMY_ATTACK)
    if advanced and scenario.kills_per_minute > 0 and not target.is_pvp:
        push(60.0 / scenario.kills_per_minute, _EV_KILL)

    # Schedule initial action + movement + boss/PvP player-CC mechanics
    push(0.0, _EV_ACTION_READY)
    for ms, me in scenario.movement_windows:
        push(ms, _EV_MOVEMENT_START, me)
        push(me, _EV_MOVEMENT_END, None)
    for mech in target.player_cc_mechanics:
        first_at = float(mech.get("firstAtSec") or 15.0)
        interval = float(mech.get("intervalSec") or 30.0)
        if interval <= 0.0:
            continue
        ct = first_at
        while ct < duration:
            push(ct, _EV_INCOMING_CC, mech)
            ct += interval

    def regen_mp(now: float) -> None:
        nonlocal mp, last_mp_t, mp_restored
        if now > last_mp_t:
            dt = now - last_mp_t
            gain = stats.mp_regen_per_sec * dt
            mp = min(stats.max_mp, mp + gain)
            mp_restored += gain
            last_mp_t = now

    buff_aliases = {
        "attack_pct": "attack_inc_pct",
        "speed_pct": "combat_speed_pct",
        "critdmg_pct": "crit_dmg_boost_pct",
    }

    def amplifier_mult(target_name: str, now: float, stat: str = "") -> float:
        if not amp_until:
            return 1.0
        mult = 1.0
        for key, until in amp_until.items():
            if until > now + 1e-9:
                a = amplifiers[key]
                if a["target"] == target_name:
                    if a["damage_only"] and stat and stat not in ("dmg_pct", "pve_dmg_boost_pct", "pvp_dmg_boost_pct", "crit_dmg_boost_pct"):
                        continue
                    mult *= a["mult"]
        return mult

    def current_buff_totals(now: float) -> Dict[str, float]:
        totals: Dict[str, float] = {}
        for b in active_buffs:
            if b["start"] <= now < b["until"]:
                k = buff_aliases.get(b["stat"], b["stat"])
                val = b["value"]
                if amp_until and b["source"] in resolved and b["source"] in amplified_names:
                    val *= amplifier_mult(b["source"], now, k)
                totals[k] = totals.get(k, 0.0) + val
        for pn, q in passives.items():
            mult = amplifier_mult(pn, now) if amp_until else 1.0
            for k, val in q["permanent"].items():
                mm = amplifier_mult(pn, now, k) if amp_until else 1.0
                v = val * mm - q["included"].get(k, 0.0)
                totals[k] = totals.get(k, 0.0) + v
            if q.get("stance") and stance_active and q["stance"].get("buff") == stance_skill:
                for k, val in q["stance"]["delta"].items():
                    mm = amplifier_mult(pn, now, k) if amp_until else 1.0
                    totals[k] = totals.get(k, 0.0) + float(val) * mm
            if passive_until.get(pn, -1.0) > now + 1e-9:
                for k, val in q["conditional"].items():
                    mm = amplifier_mult(pn, now, k) if amp_until else 1.0
                    totals[k] = totals.get(k, 0.0) + val * mm
        return totals

    def current_debuff_totals(now: float) -> Dict[str, float]:
        totals: Dict[str, float] = {}
        # Exclusive tolerance-reduction group: Chain of Torment supersedes Earth's Promise
        has_chain = any(
            d["source"] == "Chain of Torment" and d["start"] <= now < d["until"]
            for d in active_debuffs
        )
        for d in active_debuffs:
            if d["start"] <= now < d["until"]:
                if has_chain and d["source"] == "Earth's Promise":
                    continue
                k = d["stat"]
                totals[k] = totals.get(k, 0.0) + d["value"]
        if "dmg_taken_up_pct" in totals:
            key_down = "pvp_tol_down_pct" if target.is_pvp else "pve_tol_down_pct"
            totals[key_down] = totals.get(key_down, 0.0) + totals["dmg_taken_up_pct"]
        return totals

    def add_buff(source: str, stat: str, value: float, now: float, dur: float) -> None:
        until = min(duration, now + dur)
        # Refresh existing buff from same source+stat
        for b in active_buffs:
            if b["source"] == source and b["stat"] == stat:
                b["start"] = now
                b["until"] = until
                b["value"] = value
                break
        else:
            active_buffs.append({"source": source, "stat": stat, "value": value, "start": now, "until": until})
        buff_intervals.setdefault(source, []).append((now, until))

    def record_interval(source: str, start: float, end: float) -> None:
        iv = buff_intervals.setdefault(source, [])
        if iv and start <= iv[-1][1] + 1e-9 and start >= iv[-1][0]:
            iv[-1] = (iv[-1][0], max(iv[-1][1], end))
        else:
            iv.append((start, end))

    chain_defs: Dict[str, List[str]] = {}
    for cn, cr in resolved.items():
        cinfo = (CLASS_COMBO_CHAINS.get(ck) or {}).get(cn) or {}
        stages = [cn] + list(cinfo.get("stages") or [])
        if cr.adds_chain_stage and cr.adds_chain_stage not in stages:
            if cr.adds_chain_stage in skill_map:
                stages.append(cr.adds_chain_stage)
        if len(stages) > 1:
            chain_defs[cn] = [s for i, s in enumerate(stages) if i == 0 or s in skill_map or s in stages[1:1]]
            chain_defs[cn] = [s for i, s in enumerate(stages) if i == 0 or s in skill_map]

    def pending_followups(name: str, now: float) -> Tuple[str, ...]:
        rr = resolved[name]
        # Cooldown chains and cooldown-free combo chains (Vicious Strike, Pummel)
        # both stay on the unlocked next stage until the chain window expires.
        if name in chain_defs:
            idx = combo_stage_idx.get(name, 0)
            if 0 < idx < len(chain_defs[name]) and combo_until.get(name, -1.0) >= now - 1e-6:
                return (name,)
        return ()

    def add_debuff(source: str, stat: str, value: float, now: float, dur: float) -> None:
        until = min(duration, now + dur)
        for d in active_debuffs:
            if d["source"] == source and d["stat"] == stat:
                d["start"] = now
                d["until"] = until
                d["value"] = value
                return
        active_debuffs.append({"source": source, "stat": stat, "value": value, "start": now, "until": until})

    passive_resolved: Dict[str, ResolvedSkill] = {}
    for pn, q in passives.items():
        if q.get("damage"):
            row = dict(passive_rows[pn])
            rr = classify_and_resolve_skill(ck, row, q["level"], [])
            passive_resolved[pn] = rr

    def block_chance(now: float) -> float:
        bt_b = current_buff_totals(now)
        return compute_block_chance(stats.block * (1.0 + bt_b.get("block_pct", 0.0) / 100.0) + bt_b.get("block_points", 0.0), ov)

    event_rules = compile_event_rules(ck, skill_map, resolved, passives, build.specialties) if advanced else []
    event_state: Dict[str, Dict[str, Any]] = {}
    cast_times: Dict[str, float] = {}
    for er in event_rules:
        if er["type"] == "counter" and er["source"] not in passive_resolved:
            row_e = dict(skill_map.get(er["source"]) or {})
            if row_e:
                rr_e = classify_and_resolve_skill(ck, row_e, resolved[er["source"]].level if er["source"] in resolved else 1, [])
                # Counter damage must not recursively raise offensive events.
                rr_e.category = "Passive"
                passive_resolved[er["source"]] = rr_e

    def rule_matches(trigger: str, events: set) -> bool:
        if event_matches(trigger, events):
            return True
        return trigger == "low_hp" and "low_hp" in events

    def fire_events(now: float, events: set, source: Optional[ResolvedSkill] = None) -> None:
        """Dispatch every combat event through the compiled, data-defined rules."""
        nonlocal total_dmg, burst_15s_dmg, shield_heal_ehp, mp, rage
        for ev in events:
            if not ev.startswith("guard:"):
                event_counts[ev] = event_counts.get(ev, 0) + 1

        for er in event_rules:
            trig = er["trigger"]
            if not rule_matches(trig, events):
                continue
            src = er["source"]
            if er.get("self_only") and (source is None or source.name != src):
                continue
            st = event_state.get(er["id"])
            if st is None:
                st = {"ready": -1.0, "count": 0, "until": -1.0, "procs": 0, "armed_at": -2.0}
                event_state[er["id"]] = st
            if er.get("armed"):
                if block_arm_until.get(src, -1.0) + 1e-6 < now:
                    continue
                armed_at = cast_times.get(src, -1.0)
                if st["armed_at"] != armed_at:
                    st["armed_at"] = armed_at
                    st["procs"] = 0
                if er.get("once") and st["procs"] > 0:
                    continue
            if er.get("window"):
                started = cast_times.get(src, -1e9)
                if now > started + float(er["window"]) + 1e-6 or now < started:
                    continue
                if now == started and source is not None and source.name == src:
                    continue
            if er.get("while_active"):
                if now > cast_times.get(src, -1e9) + float(er["while_active"]):
                    continue
            if now + 1e-6 < st["ready"]:
                continue

            req = er.get("requires") or ""
            if req == "dot":
                if not any(v > now for v in dot_until.values()):
                    continue
            elif req in ("slow", "cc"):
                if target.cc_immune and not target.is_pvp:
                    continue
            elif req == "stagger_or_cc":
                if not (now < stagger_active_until or not target.cc_immune):
                    continue
            elif req.startswith("execute:"):
                # Estimate: boss health falls linearly over the fight.
                if (1.0 - now / duration) * 100.0 > float(req.split(":")[1]):
                    continue
            elif req.startswith("above:"):
                if (1.0 - now / duration) * 100.0 < float(req.split(":")[1]):
                    continue
            if er.get("requires_aura") and passive_until.get(src, -1.0) <= now and not any(
                    e2.get("passive") and e2["source"] == src and e2["type"] == "buff" and rule_matches(e2["trigger"], events)
                    for e2 in event_rules):
                continue

            needed = int(er.get("stacks") or 0)
            if needed > 0:
                qsrc = passives.get(src) or {}
                stack_life = float(er.get("stack_duration") or er.get("window") or qsrc.get("aura_duration") or 3.0)
                if st["until"] < now:
                    st["count"] = 0
                st["count"] += 1
                st["until"] = now + stack_life
                if st["count"] < needed:
                    if er.get("window"):
                        st["ready"] = now + float(er.get("icd") or 0.0)
                    continue
                st["count"] = 0
                st["until"] = -1.0

            ch = float(er.get("chance", 1.0))
            mult = amplifier_mult(src, now) if amp_until and er.get("passive") else 1.0
            if amp_until and er.get("passive") and er["type"] == "buff" and ch < 1.0:
                ch = min(1.0, ch * amplifier_healing_chance(src, now))
            if ch < 1.0 and reaction_rng.random() >= ch:
                continue

            st["ready"] = now + float(er.get("icd") or 0.0)
            st["procs"] += 1
            kind = er["type"]
            fired = "proc:" + src
            proc_counts[fired] = proc_counts.get(fired, 0) + 1

            if kind == "buff":
                dur = float(er.get("duration") or 0.0)
                if dur > 0:
                    passive_until[src] = now + dur
                    record_interval(src, now, min(duration, now + dur))
                for dk, dv in (er.get("debuff") or {}).items():
                    add_debuff(src, dk, float(dv) * mult, now, dur or 5.0)
                for key, a in amplifiers.items():
                    if a.get("passive_source") == src:
                        amp_until[key] = now + dur
            elif kind == "active_buff":
                dur = float(er.get("duration") or 5.0)
                bname = str(er.get("buff_name") or src)
                stats_e = er.get("stats") or {}
                max_st = int(er.get("max_stacks") or 0)
                count = 1
                if max_st:
                    prev = acc_stacks.get(er["id"], (0, -1.0))
                    count = min(max_st, (prev[0] if prev[1] > now else 0) + 1)
                    acc_stacks[er["id"]] = (count, now + dur)
                if not stats_e:
                    record_interval(bname, now, min(duration, now + dur))
                for k, v in stats_e.items():
                    add_buff(bname, k, float(v) * count, now, dur)
            elif kind == "counter":
                if er.get("maxProcs") and active_counter_window(st, er, src, now):
                    continue
                rr = passive_resolved.get(src)
                if rr is None:
                    continue
                rng.select(src)
                bonus = 1.0 + float(er.get("damage_bonus") or 0.0) / 100.0
                dmg = resolve_direct_skill_hits(
                    rr, float(er["atk"]) * mult * bonus, float(er["flat"]) * mult * bonus,
                    1, 1, now, current_buff_totals(now), current_debuff_totals(now))
                total_dmg += dmg
                if now < 15.0:
                    burst_15s_dmg += dmg
                skill_dmg[src] = skill_dmg.get(src, 0.0) + dmg
                skill_casts[src] = skill_casts.get(src, 0) + 1
                skill_hits[src] = skill_hits.get(src, 0) + 1
            elif kind == "resource":
                val = float(er["value"]) * mult * amplifier_healing_chance(src, now)
                resource = er["resource"]
                if resource == "hp":
                    healing_bonus = sum(float(b["value"]) for b in active_buffs
                                        if b["stat"] == "incoming_heal_pct" and b["start"] <= now < b["until"])
                    val *= 1.0 + healing_bonus / 100.0
                    shield_heal_ehp += stats.hp * val / 100.0 if er.get("pct") else val
                elif resource == "incoming_heal":
                    shield_heal_ehp += incoming_hit_damage * val / 100.0
                elif resource == "mp":
                    mp = min(stats.max_mp, mp + (stats.max_mp * val / 100.0 if er.get("pct") else val))
                elif resource == "rage":
                    rage = min(rage_max, rage + (rage_max * val / 100.0 if er.get("pct") else val))
            elif kind == "reset":
                for tn in er["targets"]:
                    if tn in resolved and not resolved[tn].cooldown_immune:
                        cooldowns[tn] = now
                        if resolved[tn].requires_block:
                            triggered_until[tn] = now + 3.0
            elif kind == "cooldown":
                for tn in er["targets"]:
                    if tn in cooldowns and cooldowns[tn] > now and not resolved[tn].cooldown_immune:
                        cooldowns[tn] = max(now, cooldowns[tn] - float(er["value"]))
            elif kind == "unlock":
                for tn in er["targets"]:
                    if tn not in resolved:
                        continue
                    if er.get("require_ready") and cooldowns.get(tn, 0.0) > now + 1e-6:
                        continue
                    triggered_until[tn] = now + float(er.get("duration") or 3.0)

    def active_counter_window(st: Dict[str, Any], er: Dict[str, Any], src: str, now: float) -> bool:
        started = cast_times.get(src, -1e9)
        if st.get("window_start") != started:
            st["window_start"] = started
            st["window_procs"] = 0
        if st["window_procs"] >= int(er["maxProcs"]):
            return True
        st["window_procs"] += 1
        return False

    stance_skill = next((n for n in resolved if skill_map.get(n, {}).get("resourceStance")), None)
    stance_cfg = skill_map[stance_skill]["resourceStance"] if stance_skill else None
    stance_active = False
    rage_clock = 0.0
    if stance_cfg:
        rage_max = float(stance_cfg.get("max") or 1000.0)
        if stance_cfg.get("maxPassive") in passives:
            rage_max += float(stance_cfg.get("maxBonus") or 0.0)
    stance_specs: Dict[str, List[str]] = {}
    if stance_cfg:
        for n_s, rr_s in resolved.items():
            raw_s = skill_map.get(n_s, {})
            opts = raw_s.get("specialties") or []
            picks = range(1, len(opts) + 1) if rr_s.category == "Dp" else (build.specialties.get(n_s) or [])
            stance_specs[n_s] = [str(opts[int(i) - 1].get("text") or "") for i in picks
                                 if 1 <= int(i) <= len(opts) and rr_s.level >= int(opts[int(i) - 1].get("level") or 1)]

    stance_start: List[Optional[float]] = [None]

    def sync_stance(now: float) -> None:
        nonlocal rage, rage_clock, stance_active
        if not stance_cfg:
            return
        drain = float(stance_cfg.get("drainPerSec") or 100.0)
        if stance_active and now > rage_clock:
            rage = max(0.0, rage - drain * (now - rage_clock))
        rage_clock = now
        if stance_active and rage <= 1e-6:
            stance_active = False
        if stance_cfg:
            end = min(duration, now + rage / drain) if stance_active else now
            sn = str(stance_skill)
            for b in active_buffs:
                if b["source"] == sn:
                    b["until"] = end
            for key, a in amplifiers.items():
                if a["source"] == sn:
                    amp_until[key] = end
            iv = buff_intervals.get(sn)
            if iv and stance_start[0] is not None:
                st0 = stance_start[0]
                previous = [x for x in iv if x[0] < st0 - 1e-9]
                buff_intervals[sn] = previous + [(st0, max(st0, end))]
                if not stance_active:
                    stance_start[0] = None

    def amplifier_healing_chance(pn: str, now: float) -> float:
        # Healing-chance amplifiers multiply both activation chance and restored amount.
        extra = 1.0
        for key, until in amp_until.items():
            a = amplifiers[key]
            if until > now and a["target"] == pn and "activation chance" in a["text"].lower():
                extra *= a["mult"]
        return extra

    def is_ready(name: str, now: float) -> Tuple[bool, bool]:
        if stance_cfg:
            raw_r = skill_map.get(name) or {}
            if name == stance_skill and (stance_active or rage < rage_max * .75):
                return False, False
            if raw_r.get("resourceSpend"):
                if rage < rage_max * .70:
                    return False, False
                # Preserve Rage for an available resource stance; spend only near the end of the stance.
                if stance_skill in resolved and not stance_active and cooldowns.get(str(stance_skill), 0.0) <= now + 3.0:
                    return False, False

            if "chain_stage" in (raw_r.get("tags") or []):
                return False, False
        sq = consecutive.get(name)
        if sq and sq["remaining"] > 0 and now <= sq["until"] + 1e-6:
            rs_q = resolved[name]
            if rs_q.mp_cost * mp_mult * rs_q.mp_cost_mult > mp:
                return False, False
            return True, bool(sq["proc"])
        if name in pending_followups(name, now):
            return True, False
        if cooldowns.get(name, 0.0) > now + 1e-6:
            return False, False
        rs = resolved[name]
        free_stance = bool(stance_active and stance_skill in (skill_map.get(name, {}).get("freeDuring") or []))
        if advanced and (rs.requires_block or rs.requires_crit) and not free_stance:
            if triggered_until.get(name, -1.0) < now - 1e-6:
                return False, False
            if rs.mp_cost * mp_mult * rs.mp_cost_mult > mp:
                return False, False
            return True, False
        if target.cc_immune and rs.requires_cc and triggered_until.get(name, -1.0) < now - 1e-6:
            return False, False
        if rs.mp_cost * mp_mult * rs.mp_cost_mult > 0.0 and mp < rs.mp_cost * mp_mult * rs.mp_cost_mult:
            return False, False
        if rs.is_stagger_window_only and now >= stagger_active_until:
            return False, False
        by = [b for b in rs.triggered_by if b != "Dodge"]
        if by and any(b in resolved for b in by):
            if triggered_until.get(name, -1.0) < now - 1e-6:
                return False, False
            return True, True
        return True, False

    def between_procs_open(name: str, rs: ResolvedSkill, now: float) -> bool:
        for p in rs.triggers:
            if p in resolved:
                if triggered_until.get(p, -1.0) >= now - 1e-6:
                    return False
                primaries = [o for o, ors in resolved.items() if o != name and p in ors.triggers]
                if primaries:
                    if skill_casts.get(p, 0) == 0:
                        return False
                    if any(cooldowns.get(pr, 0.0) <= now + 0.8 for pr in primaries):
                        return False
        for r in rs.resets:
            if r in resolved:
                if skill_casts.get(r, 0) == 0:
                    return False
                rr_reset = resolved.get(r)
                # A trigger-gated proc such as Judgment has no cooldown of its own.
                # Its window, not its cooldown, says whether the proc set is still open.
                gated = bool(rr_reset and [b for b in rr_reset.triggered_by if b != "Dodge"])
                if gated:
                    if triggered_until.get(r, -1.0) >= now - 1e-6:
                        return False
                    sq = consecutive.get(r)
                    if sq and sq.get("remaining", 0) > 0 and now <= sq.get("until", -1.0) + 1e-6:
                        return False
                elif cooldowns.get(r, 0.0) <= now + 1.5:
                    return False
        return True

    def roll_positional() -> str:
        u = rng.random()
        if u < back_pct:
            return "back"
        if u < back_pct + front_pct:
            return "front"
        return "flank"

    def resolve_direct_skill_hits(
        rs: ResolvedSkill,
        atk_ratio_pct: float,
        flat_dmg: float,
        num_hits: int,
        hit_targets: int,
        now: float,
        bt: Dict[str, float],
        dt: Dict[str, float],
    ) -> float:
        nonlocal crit_hits, double_hits, perfect_hits, multi_extra_hits, parried_hits, total_direct_hits, multi_procs
        is_staggered = now < stagger_active_until
        positional = roll_positional()

        def_factor = t_pvp_def_f if target.is_pvp else 0.10
        eff_def = max(0.0, target.defense * (1.0 - dt.get("def_down_pct", 0.0) / 100.0)
                      - stats.penetration - bt.get("penetration_points", 0.0))
        def_sub_once = def_factor * eff_def

        dmg_boost_mult = compute_damage_boost_multiplier(
            stats,
            target,
            buff_dmg_boost_pct=bt.get("dmg_pct", 0.0) + (bt.get("boss_dmg_boost_pct", 0.0) if target.is_boss and not target.is_pvp else 0.0),
            buff_pve_boost_pct=bt.get("pve_dmg_boost_pct", 0.0),
            buff_pvp_boost_pct=bt.get("pvp_dmg_boost_pct", 0.0),
            target_tol_down_pct=dt.get("pvp_tol_down_pct", 0.0) if target.is_pvp else dt.get("pve_tol_down_pct", 0.0),
        )

        pos_flat = 0.0
        pos_mult = 1.0
        if positional == "front":
            pos_flat = stats.front_attack_flat + bt.get("front_attack_flat", 0.0)
            pos_mult = 1.0 + (stats.front_attack_dmg_boost_pct + (bt.get("front_attack_dmg_pct", 0.0) + rs.front_attack_dmg_pct if advanced else 0.0)) / 100.0
        elif positional == "back":
            pos_flat = stats.back_attack_flat + bt.get("back_attack_flat", 0.0)
            pos_mult = 1.0 + (stats.back_attack_dmg_boost_pct + bt.get("back_attack_dmg_pct", 0.0) + rs.back_attack_dmg_pct) / 100.0
        pos_mult = max(0.05, pos_mult)

        cc_target_vulnerable = not target.cc_immune
        local_bonus = rs.skill_dmg_pct + rs.charge_bonus_pct + (rs.conditional_cc_dmg_pct if cc_target_vulnerable else 0.0)
        if target.cc_immune:
            local_bonus += rs.cc_immune_dmg_pct
        if hit_targets > 0 and rs.single_target_dmg_pct:
            local_bonus += rs.single_target_dmg_pct / hit_targets
        local_bonus += bt.get("skill:" + rs.name, 0.0)
        skill_local_mult = 1.0 + local_bonus / 100.0

        crit_prob = compute_crit_chance(
            stats, target, positional, is_staggered,
            skill_crit_pct=rs.skill_crit_pct,
            buff_crit_points=bt.get("crit_points", 0.0) + bt.get("crit_pct", 0.0) * 10.0,
            rear_crit_bonus_pct=t_rear_crit,
        )
        if rs.guaranteed_crit:
            crit_prob = 1.0
        crit_base_mult = 1.25 if target.is_pvp else 1.50
        crit_dmg_mult = max(
            1.0,
            crit_base_mult + (stats.critical_damage_boost_pct + bt.get("crit_dmg_boost_pct", 0.0) - target.crit_damage_tolerance_pct) / 100.0,
        )
        double_prob = max(0.0, min(1.0, (stats.double_chance_pct + bt.get("double_chance_pct", 0.0) - target.double_resist_pct) / 100.0))
        double_mult = 1.5 if target.is_pvp else 2.0
        perfect_prob = max(0.0, min(1.0, (stats.perfect_chance_pct + rs.perfect_pct + bt.get("perfect_pct", 0.0)
                                         - (target.perfect_resist_pct if advanced else 0.0)) / 100.0))
        multi_base = (stats.multi_hit_chance_pct + bt.get("multi_hit_pct", 0.0)) / 100.0
        multi_prob_add = multi_base + rs.skill_multi_hit_pct / 100.0
        parry_prob = 0.0 if rs.ignore_parry else compute_parry_chance(stats, target, positional, t_parry_slope)
        if advanced and parry_prob > 0.0 and bt.get("accuracy_points", 0.0):
            parry_prob = max(0.0, parry_prob - bt["accuracy_points"] / 100.0 * t_parry_slope)

        skill_mult = atk_ratio_pct / 100.0
        skill_total = 0.0
        num_hits = max(1, int(num_hits))
        wpn_buff = bt.get("weapon_damage_pct", 0.0) if advanced else 0.0
        flat_atk_buff = bt.get("attack_flat", 0.0) if advanced else 0.0
        wpn_mult_all = 1.0 + (stats.weapon_damage_boost_pct + wpn_buff) / 100.0
        shard_mult = (1.0 + stats.power_shard_boost_pct / 100.0) if stats.power_shards_active else 1.0
        atk_inc = 1.0 + (stats.attack_increase_pct + bt.get("attack_inc_pct", 0.0)) / 100.0

        for _tgt in range(hit_targets):
            for _h in range(num_hits):
                total_direct_hits += 1
                position_counts[positional] = position_counts.get(positional, 0) + 1
                is_perfect = rng.random() < perfect_prob
                wpn_roll = stats.weapon_max if is_perfect else rng.uniform(stats.weapon_min, stats.weapon_max)
                eff_atk = compute_effective_attack(stats, wpn_roll, target.is_boss, target.is_pvp, bt.get("attack_inc_pct", 0.0))
                if advanced and (wpn_buff or flat_atk_buff):
                    eff_atk += ((wpn_roll + stats.attack) * wpn_buff / 100.0 * shard_mult + flat_atk_buff) * atk_inc

                is_crit = rng.random() < crit_prob
                crit_atk_flat = stats.critical_attack_flat if is_crit else 0.0
                perf_extra = (t_perf_ratio * (stats.weapon_max + stats.attack) * wpn_mult_all * skill_mult) if is_perfect else 0.0

                # Defense is subtracted once per skill use; the total is then split across its hits.
                base = eff_atk * skill_mult + flat_dmg + pos_flat + crit_atk_flat + perf_extra - def_sub_once
                hit_dmg = max(1.0, base / num_hits)
                hit_dmg *= dmg_boost_mult * pos_mult * target.level_factor * skill_local_mult

                if is_staggered:
                    hit_dmg *= t_stagger_mult
                if is_crit:
                    hit_dmg *= crit_dmg_mult
                    crit_hits += 1
                if is_perfect:
                    perfect_hits += 1
                is_double = rng.random() < double_prob
                if is_double:
                    hit_dmg *= double_mult
                    double_hits += 1
                if rng.random() < parry_prob:
                    hit_dmg *= t_parry_mult
                    parried_hits += 1

                # Record offensive events only for direct casts, so passive procs cannot recurse.
                if advanced and rs.category != "Passive":
                    hit_events.add("attack")
                    hit_events.add(positional)
                    if is_crit:
                        hit_events.add("crit")
                    if is_double:
                        hit_events.add("double")
                    if is_perfect:
                        hit_events.add("perfect")

                # Multi-Hit chained rolls, up to four extra hits.
                # Consume a fixed number of draws to keep paired comparisons aligned.
                mh_rolls = (rng.random(), rng.random(), rng.random(), rng.random())
                for mh_i in range(4):
                    if advanced:
                        if mh_i == 0:
                            p_mh = 1.0 if rs.guaranteed_multi_hit else t_mh[0] + multi_prob_add
                        else:
                            p_mh = t_mh[mh_i] + multi_base
                        # Do not let repeated taps of tiny passive procs dominate; they still follow the same rules.
                    else:
                        p_mh = (0.20 if mh_i == 0 else 0.50) + multi_prob_add
                    p_mh = min(1.0, max(0.0, p_mh))
                    if mh_rolls[mh_i] < p_mh:
                        if mh_i == 0:
                            multi_procs += 1
                        multi_extra_hits += 1
                        if advanced:
                            hit_dmg += max(
                                1.0, t_multi_ratio * (wpn_roll + stats.attack) * atk_inc * skill_mult
                                / num_hits * dmg_boost_mult * target.level_factor * skill_local_mult)
                        else:
                            mh_base = (t_multi_ratio * (wpn_roll + stats.attack) * atk_inc * skill_mult) / num_hits
                            hit_dmg += max(1.0, mh_base * dmg_boost_mult * target.level_factor)
                    else:
                        break

                if target.is_pvp:
                    hit_dmg *= t_pvp_mult

                if getattr(target, "damage_reduction_pct", 0.0):
                    hit_dmg *= max(0.0, 1.0 - target.damage_reduction_pct / 100.0)
                skill_total += hit_dmg
        return skill_total

    def execute_cast(name: str, now: float, is_proc: bool, source_tag: str) -> float:
        """Execute a skill cast, apply buffs/debuffs/CDR/DoTs, return next action_ready time."""
        nonlocal mp, mp_spent, mp_restored, mp_starved_casts, total_dmg, burst_15s_dmg
        nonlocal stagger_accum, stagger_active_until, stagger_next_eligible, stagger_breaks
        nonlocal effective_cc_score, shield_heal_ehp, rage, stance_active, rage_clock

        rs = resolved[name]
        rng.select(name)
        bt = current_buff_totals(now)
        dt = current_debuff_totals(now)

        # Combo stage progression (e.g., Vicious Strike -> Decisive -> Desperate -> Threatening Blow)
        atk_ratio = rs.atk_ratio_pct
        flat_d = rs.flat_dmg
        hits = rs.num_hits
        mp_cost = rs.mp_cost * mp_mult * rs.mp_cost_mult
        mp_gain = rs.mp_restore_base
        stage_label = name

        chain_followup = False
        cwin = float(_resolve_tunable("chain_window_sec", ov))
        if name in chain_defs and (not is_proc or name not in consecutive):
            stages = chain_defs[name]
            s_idx = combo_stage_idx.get(name, 0)
            if s_idx > 0 and (s_idx >= len(stages) or combo_until.get(name, -1.0) < now - 1e-6):
                chain_resets[name] = chain_resets.get(name, 0) + 1
                s_idx = 0
            stage_label = stages[s_idx]
            chain_followup = s_idx > 0
            combo_stage_idx[name] = 0 if s_idx + 1 >= len(stages) else s_idx + 1
            if chain_followup and stage_label in skill_map:
                stg_raw = skill_map[stage_label]
                atk_ratio = float(stg_raw.get("atkRatio") or atk_ratio)
                flat_d = _skill_flat_at_level(stg_raw, rs.level)
                stg_desc = stg_raw.get("desc") or ""
                hits = _parse_hits(stg_desc)
                mp_cost = float(stg_raw.get("mp") or 0.0) * mp_mult * rs.mp_cost_mult
                mp_gain = _parse_mp_restore(stg_desc) * (1.0 + rs.mp_restore_pct / 100.0) + rs.mp_restore_flat
            stage_bonus = rs.extra_stage_damage.get(stage_label, 0.0)
            if stage_bonus:
                atk_ratio *= 1.0 + stage_bonus / 100.0
                flat_d *= 1.0 + stage_bonus / 100.0

        stance_instant = False
        spent_fraction = 0.0
        if stance_cfg:
            sync_stance(now)
            raw_cast = skill_map.get(stage_label if chain_followup else name) or {}
            variant = (raw_cast.get("stanceVariants") or {}).get(stance_skill) if stance_active else None
            if variant:
                old_atk = atk_ratio
                atk_ratio = float(variant["atk"])
                flat_d = flat_d * (float(variant["flat"]) / max(1.0, float(raw_cast.get("flatDmg") or variant["flat"])))
                hits = int(variant.get("hits") or hits)
                stance_instant = bool(variant.get("instant"))
                # The variant already expresses its total damage.
                _ = old_atk
                if variant.get("chain") and variant["chain"] in skill_map:
                    chain_defs[name] = [name, str(variant["chain"])]
                    combo_stage_idx[name] = 1
            elif name in chain_defs and not chain_followup and (raw_cast.get("stanceVariants") or {}):
                chain_defs.pop(name, None)
                combo_stage_idx[name] = 0
            spend = raw_cast.get("resourceSpend")
            if spend:
                spent_fraction = max(0.0, min(1.0, rage / max(1.0, rage_max)))
                max_a = float(spend["maxAtk"])
                max_f = float(spend["maxFlat"])
                base_a = float(raw_cast.get("atkRatio") or 1.0)
                base_f = float(raw_cast.get("flatDmg") or 1.0)
                scale = spent_fraction
                if target.is_pvp:
                    scale *= float(spend.get("pvpPer10", 20)) / max(1.0, float(spend.get("pvePer10", 50)))
                atk_ratio = base_a + (max_a - base_a) * scale
                flat_d = flat_d * (1.0 + (max_f / base_f - 1.0) * scale)
                rage = rage_max * float(spend.get("refundPct") or 0.0) / 100.0 * spent_fraction

        if mp_cost > 0.0 and mp < mp_cost:
            mp_starved_casts += 1
            # Wait briefly for MP regen instead of casting OOM
            return now + 0.15

        mp = min(stats.max_mp, max(0.0, mp - mp_cost + mp_gain))
        mp_spent += mp_cost
        mp_restored += mp_gain

        repeat_state = consecutive.get(name)
        repeat_continuation = bool(repeat_state and repeat_state["remaining"] > 0 and now <= repeat_state["until"] + 1e-6)
        repeatable = rs.charges > 1 and (rs.atk_ratio_pct > 0.0 or rs.flat_dmg > 0.0) and not chain_followup
        if repeatable or is_proc and rs.charges > 1:
            if not repeat_continuation:
                repeat_state = {"remaining": rs.charges, "count": 0, "until": now + cwin, "proc": bool(is_proc)}
                consecutive[name] = repeat_state
            repeat_state["remaining"] -= 1
            repeat_state["count"] += 1
        else:
            repeat_state = None
        uses = 1
        extra_consecutive_hits = 0
        hit_targets = min(rs.targets, target.targets)
        cast_dmg = 0.0
        hit_events.clear()

        original_rs = rs
        mode_raw = skill_map.get(stage_label if chain_followup else name) or {}
        mode_mod = float(mode_raw.get("pveDamageModifierPct") or 0.0) if advanced and not target.is_pvp else 0.0
        stance_crit = False
        critical_spec = mode_raw.get("stanceCritSpecialty")
        if advanced and stance_active and critical_spec and stance_skill in (mode_raw.get("stanceCrit") or []):
            for idx in build.specialties.get(name, []):
                options = (skill_map.get(name) or {}).get("specialties") or []
                if 1 <= int(idx) <= len(options):
                    sp = options[int(idx) - 1]
                    if str(sp.get("text") or sp.get("desc") or "") == critical_spec and rs.level >= int(sp.get("level") or 1):
                        stance_crit = True
        if mode_mod or stance_crit:
            # Combine independent skill and mode modifiers multiplicatively.
            bonus = (1.0 + rs.skill_dmg_pct / 100.0) * (1.0 + mode_mod / 100.0)
            rs = replace(rs, skill_dmg_pct=(bonus - 1.0) * 100.0,
                         guaranteed_crit=rs.guaranteed_crit or stance_crit)

        for _u in range(uses):
            if atk_ratio > 0.0 or flat_d > 0.0:
                if rs.is_dot and rs.dot_duration_sec > 0.0:
                    # Direct initial portion (40%) + real DoT ticks on heap (60%) ignoring Defense
                    cast_dmg += resolve_direct_skill_hits(rs, atk_ratio * 0.40, flat_d * 0.40, 1, hit_targets, now, bt, dt)
                    n_ticks = max(1, int(round(rs.dot_duration_sec / t_dot_tick)))
                    tick_atk_ratio = (atk_ratio * 0.60) / n_ticks
                    tick_flat = (flat_d * 0.60) / n_ticks
                    snap_bt = dict(bt) if t_dot_snap else None
                    for ti in range(1, n_ticks + 1):
                        push(now + ti * t_dot_tick, _EV_DOT_TICK, (stage_label, tick_atk_ratio * rs.dot_multiplier, tick_flat * rs.dot_multiplier, hit_targets, snap_bt))
                        dot_until[stage_label] = now + rs.dot_duration_sec
                else:
                    cast_dmg += resolve_direct_skill_hits(rs, atk_ratio, flat_d, hits, hit_targets, now, bt, dt)
                    if rs.consecutive_bonus and repeat_state is not None and repeat_state["count"] > 1:
                        # Consecutive-use Specialty: a separate hit worth 25%, 50%, 75%, then 100%.
                        frac = min(1.0, .25 * (repeat_state["count"] - 1))
                        cast_dmg += resolve_direct_skill_hits(rs, atk_ratio * frac, flat_d * frac, 1, hit_targets, now, bt, dt)
                        extra_consecutive_hits += hit_targets
                if rs.extra_dot:
                    ed = rs.extra_dot
                    interval = float(ed.get("interval") or t_dot_tick)
                    n_extra = max(1, int(round(float(ed["duration"]) / interval)))
                    if ed.get("flat_fraction"):
                        ex_atk = 0.0
                        ex_flat = flat_d * float(ed["flat_fraction"])
                    else:
                        ex_atk = atk_ratio * float(ed["total_fraction"]) / n_extra
                        ex_flat = flat_d * float(ed["total_fraction"]) / n_extra
                    for ti in range(1, n_extra + 1):
                        push(now + ti * interval, _EV_DOT_TICK, (stage_label, ex_atk, ex_flat, hit_targets, dict(bt) if t_dot_snap else None))
                    dot_until[stage_label] = now + n_extra * interval
            if stance_cfg and stance_active:
                raw_cdr = skill_map.get(stage_label) or {}
                txt_cdr = str(raw_cdr.get("desc") or "")
                for spec_t in stance_specs.get(name) or []:
                    txt_cdr += ". " + spec_t
                if stage_label in ("Roundhouse", "Cross Hook", "Haymaker"):
                    txt_cdr += ". [Rampage] Reduces [Chain Fist] cooldown by 1s on hit."
                for mm_c in re.finditer(r"(?:- |-)(\d+(?:\.\d+)?)s\s+\[([^\]]+)\]\s+cooldown on hit while in \[Rampage\]|Reduces \[([^\]]+)\] cooldown by (\d+(?:\.\d+)?)s on hit", txt_cdr, re.I):
                    sec_c = float(mm_c.group(1) or mm_c.group(4))
                    tn_c = mm_c.group(2) or mm_c.group(3)
                    if tn_c in cooldowns and cooldowns[tn_c] > now:
                        cooldowns[tn_c] = max(now, cooldowns[tn_c] - sec_c)

            # Cross-skill cooldown reduction on hit (e.g., Vicious Strike #4 -> -1s Warding Strike CD!)
            for tgt_sk, sec_red in rs.cross_skill_cdr:
                if tgt_sk in ("*Mastery", "*All"):
                    for other_n in list(cooldowns):
                        other_rs = resolved.get(other_n)
                        if (other_rs and other_n != name and not other_rs.is_spacebar_cc_break
                                and not other_rs.cooldown_immune and cooldowns[other_n] > now
                                and (tgt_sk == "*All" or other_rs.category == "Active")):
                            cooldowns[other_n] = max(now, cooldowns[other_n] - sec_red)
                elif tgt_sk in cooldowns and cooldowns[tgt_sk] > now:
                    other_rs = resolved.get(tgt_sk)
                    if other_rs is None or not other_rs.cooldown_immune:
                        cooldowns[tgt_sk] = max(now, cooldowns[tgt_sk] - sec_red)

        rs = original_rs
        total_dmg += cast_dmg
        if now < 15.0:
            burst_15s_dmg += cast_dmg
        skill_dmg[stage_label] = skill_dmg.get(stage_label, 0.0) + cast_dmg
        skill_casts[stage_label] = skill_casts.get(stage_label, 0) + uses
        recorded_hits = uses * hits * hit_targets + extra_consecutive_hits
        if advanced and atk_ratio <= 0.0 and flat_d <= 0.0:
            recorded_hits = 0
        skill_hits[stage_label] = skill_hits.get(stage_label, 0) + recorded_hits

        # Apply buffs & debuffs
        cast_buffs = list(rs.buffs)
        if stance_cfg:
            extra_buffs = (skill_map.get(name) or {}).get("specialtyEffects") or {}
            for sp_e in stance_specs.get(name) or []:
                for eb in extra_buffs.get(sp_e) or []:
                    # Replace any parser-derived value for this same specialty effect.
                    cast_buffs = [cb for cb in cast_buffs if not (cb.get("fromSpec") and _canonical_buff(str(cb.get("stat"))) == eb["stat"])]
            for sp_e in stance_specs.get(name) or []:
                cast_buffs.extend(extra_buffs.get(sp_e) or [])
            combined: Dict[Tuple[str, str], Dict[str, Any]] = {}
            for cb in cast_buffs:
                key_cb = (str(cb.get("buffName") or name), str(cb.get("stat") or "dmg_pct"))
                if key_cb in combined:
                    combined[key_cb] = dict(combined[key_cb], valuePct=float(combined[key_cb].get("valuePct") or 0) + float(cb.get("valuePct") or 0))
                else:
                    combined[key_cb] = dict(cb)
            cast_buffs = list(combined.values())
        for b in cast_buffs:
            add_buff(str(b.get("buffName") or name), str(b.get("stat") or "dmg_pct"), float(b.get("valuePct") or 0.0), now, float(b.get("duration") or 8.0))
        if stance_cfg:
            raw_gain = skill_map.get(stage_label) or skill_map.get(name) or {}
            parent_specs = stance_specs.get(name) or []
            gain_r = float(raw_gain.get("rageOnCast") or 0.0) + rage_max * float(raw_gain.get("rageOnCastPct") or 0.0) / 100.0
            for sp_t in parent_specs:
                gm = re.search(r"restores\s+(\d+(?:\.\d+)?)\s+rage on hit(.*)", sp_t, re.I)
                if gm and not ("[normal]" in gm.group(2).lower() and stance_active):
                    gain_r += float(gm.group(1))
                bm = re.search(r"\+\s*(\d+(?:\.\d+)?)%\s+rage restored", sp_t, re.I)
                if bm:
                    gain_r *= 1.0 + float(bm.group(1)) / 100.0
            if name == stance_skill:
                stance_active = rage > 0
                stance_start[0] = now
                rage_clock = now
            rage = min(rage_max, rage + gain_r)
            sync_stance(now)

        for d in rs.debuffs:
            add_debuff(name, str(d.get("stat") or "def_down_pct"), float(d.get("valuePct") or 0.0), now, float(d.get("duration") or 8.0))
        if rs.pve_tol_pct > 0.0:
            add_buff(name, "pve_tol_pct", rs.pve_tol_pct, now, 10.0)
        if rs.pvp_tol_pct > 0.0:
            add_buff(name, "pvp_tol_pct", rs.pvp_tol_pct, now, 10.0)
        if rs.shield_hp_pct > 0.0:
            shield_heal_ehp += stats.hp * (rs.shield_hp_pct / 100.0)
        if rs.heal_hp_pct > 0.0:
            shield_heal_ehp += stats.hp * (rs.heal_hp_pct / 100.0) * (1.0 + current_buff_totals(now).get("incoming_heal_pct", 0.0) / 100.0 if advanced else 1.0)
        if rs.block_flat > 0.0:
            # Convert additional Block into a temporary mitigation buff.
            block_now = max(0.0, stats.block)
            before_b = (block_now / (block_now + 8000.0)) * 0.45
            after_n = block_now + rs.block_flat
            after_b = min(0.30, (after_n / (after_n + 8000.0)) * 0.45)
            reduction = max(0.0, (after_b - before_b) / max(0.1, 1.0 - before_b)) * 100.0
            dur_b = max([float(b.get("duration") or 0.0) for b in rs.buffs] or [10.0])
            if advanced:
                add_buff(name, "block_points", rs.block_flat, now, dur_b)
            else:
                block_key = "pvp_tol_pct" if target.is_pvp else "pve_tol_pct"
                add_buff(name, block_key, reduction + (rs.pvp_tol_pct if target.is_pvp else rs.pve_tol_pct), now, dur_b)

        for key_a, a in amplifiers.items():
            if a["source"] == name and not a.get("passive_source"):
                amp_until[key_a] = now + float(a["duration"])
                record_interval(name, now, min(duration, now + float(a["duration"])))
                # Keep the amplifying buff visible even when it has no other recorded buff.
        if repeat_state is not None and rs.consecutive_buff_after and repeat_state["count"] == rs.consecutive_buff_after:
            for ck_stat, cv, cd_dur in rs.consecutive_buffs:
                add_buff(rs.consecutive_buff_name, ck_stat, cv, now, cd_dur)

        cast_times[name] = now
        if advanced:
            if re.search(r"guaranteed evasion", str(skill_map.get(name, {}).get("desc") or ""), re.I):
                evade_arm_until[name] = now + max(3.0, cwin)
                block_arm_until[name] = evade_arm_until[name]
            if rs.requires_block or rs.requires_crit:
                triggered_until[name] = -1.0
            if rs.block_triggers or rs.block_resets or rs.guarantees_block:
                block_arm_until[name] = now + max(
                    [float(b.get("duration") or 0.0) for b in rs.buffs] + [rs.cooldown * cdr_mult, 3.0])
            if rs.guarantees_block:
                guaranteed_used.discard(name)
                if name not in pending_guarantees:
                    pending_guarantees.append(name)
            events = set(hit_events)
            if now < stagger_active_until and ("attack" in events):
                events.add("stagger")
            if rs.is_dash_or_pull:
                events.add("dash")
            if name.lower().startswith("summon") or "summon" in str(skill_map.get(name, {}).get("desc") or "").lower()[:80] and (
                    str(skill_map.get(name, {}).get("desc") or "").lower().startswith("summon")):
                events.add("summon")
            if events:
                fire_events(now, events, rs)
                rng.select(name)

        # Triggers & cooldown resets
        for p, chance in rs.trigger_skills:
            if p in resolved and rng.random() < chance:
                triggered_until[p] = now + 6.0
                prs = resolved[p]
                if not prs.cooldown_immune:
                    cooldowns[p] = now
        for p in rs.triggers:
            if p in resolved:
                triggered_until[p] = now + 6.0
        for r in rs.resets:
            if r in cooldowns:
                cooldowns[r] = now

        # Stagger gauge accumulation on bosses
        if target.stagger_enabled and target.stagger_gauge_hp > 0.0 and now >= stagger_next_eligible and rs.stagger_value > 0.0:
            stagger_accum += rs.stagger_value
            if stagger_accum >= target.stagger_gauge_hp:
                stagger_accum = 0.0
                stagger_breaks += 1
                stagger_active_until = now + target.stagger_exhaust_dur_sec
                stagger_next_eligible = stagger_active_until + target.stagger_cooldown_sec
                push(stagger_active_until, _EV_STAGGER_END)

        # Boss CC rule: CC has ZERO value vs bosses outside Exhaust/Stagger; full value vs PvP / CC-able trash!
        if rs.is_cc_skill:
            cc_valid = not target.cc_immune
            if cc_valid:
                effective_cc_score += rs.cc_weight

        # Set cooldown
        if repeat_continuation:
            # A repeated cast continues the same use; do not restart a cooldown that another effect reset.
            pass
        elif chain_followup and rs.cooldown > 0.0:
            # Follow-up stages do not restart the parent skill's cooldown.
            pass
        elif rs.cooldown > 0.0:
            cd_bt = current_buff_totals(now).get("cooldown_reduction_pct", 0.0)
            eff_cdr = cdr_mult if not cd_bt else 1.0 - min(.60, max(0.0, (stats.cooldown_reduction_pct + cd_bt) / 100.0))
            cooldowns[name] = now + max(0.5, rs.cooldown * eff_cdr)
        for reset_n, chance in rs.reset_chances:
            rn = name if reset_n == "*Self" else reset_n
            if rn in resolved and not resolved[rn].cooldown_immune and rng.random() < chance:
                cooldowns[rn] = now + 0.5
        if is_proc and not (repeat_state is not None and repeat_state["remaining"] > 0):
            triggered_until[name] = -1.0

        if stance_cfg and (skill_map.get(name) or {}).get("resourceSpend"):
            for tn in skill_map[name]["resourceSpend"].get("cooldownTargets") or []:
                if tn in cooldowns and cooldowns[tn] > now:
                    cooldowns[tn] = now + (cooldowns[tn] - now) * (1.0 - spent_fraction)
                    if not cooldowns[tn]:
                        cooldowns[tn] = now

        # Real 50 ms Combat Speed quantization + 14-25 ms press jitter
        eff_spd = (1.0 + (stats.combat_speed_pct + bt.get("combat_speed_pct", 0.0)) / 100.0) * (1.0 + rs.self_speed_pct / 100.0) * 100.0 - 100.0
        base_ms = rs.base_cancel_ms + (0.0 if stance_instant else rs.cast_time_sec * 1000.0)
        if chain_followup and stage_label in MEASURED_CANCEL_MS:
            base_ms = MEASURED_CANCEL_MS[stage_label] + rs.cast_time_sec * 1000.0
        anim_ms = quantize_combat_speed_ms(base_ms, eff_spd, is_charged=(rs.charge_bonus_pct > 0.0), charge_overhead_ms=t_chg_ms)
        jitter_ms = rng.uniform(t_jit_lo, t_jit_hi)
        step_s = (anim_ms + jitter_ms) / 1000.0
        if source_tag == "macro":
            step_s += macro_delay_sec

        if name in chain_defs:
            combo_until[name] = now + step_s + cwin
        if repeat_state is not None:
            repeat_state["until"] = now + step_s + cwin

        if record_log and len(event_log) < 2500:
            event_log.append({
                "t": round(now, 3),
                "skill": stage_label,
                "parent": name,
                "source": source_tag,
                "dmg": round(cast_dmg, 1),
                "stagger": now < stagger_active_until,
                "animMs": round(anim_ms, 0),
            })

        return now + step_s

    defense_integral: Dict[str, float] = {
        "tolerance": 0.0, "max_hp_pct": 0.0, "defense_pct": 0.0, "block_points": 0.0, "defense_flat": 0.0, "block_pct": 0.0,
    }
    defense_last = [0.0]
    defense_keys = ("pvp_tol_pct",) if target.is_pvp else ("pve_tol_pct",)

    def integrate_defense(until: float) -> None:
        begin = defense_last[0]
        until = min(duration, until)
        if until <= begin:
            return
        mid = begin + (until - begin) * 0.5
        # Evaluate at the start of the interval; buffs are active from start until their end.
        btd = current_buff_totals(begin)
        elapsed = until - begin
        tol = btd.get(defense_keys[0], 0.0) + btd.get("dmg_reduction_pct", 0.0) + btd.get("damage_reduction_pct", 0.0)
        defense_integral["tolerance"] += tol * elapsed
        for k in ("max_hp_pct", "defense_pct", "block_points", "defense_flat", "block_pct"):
            defense_integral[k] += btd.get(k, 0.0) * elapsed
        defense_last[0] = until

    # Main discrete-event loop
    while heap:
        now, _sq, ev_type, payload = heapq.heappop(heap)
        if now >= duration:
            break
        if advanced:
            integrate_defense(now)
        if stance_cfg:
            sync_stance(now)
        regen_mp(now)

        if ev_type == _EV_MOVEMENT_START:
            moving_until = max(moving_until, float(payload))
            continue

        if ev_type == _EV_MOVEMENT_END:
            push(now, _EV_ACTION_READY)
            continue

        if ev_type == _EV_STAGGER_END:
            continue

        if ev_type == _EV_SCENARIO_BUFF:
            bn, vals, bd = payload
            for k, v in vals.items():
                add_buff(bn, k, float(v), now, float(bd))
            if not vals:
                record_interval(bn, now, min(duration, now + float(bd)))
            continue

        if ev_type == _EV_KILL:
            fire_events(now, {"kill"})
            push(now + 60.0 / max(.01, scenario.kills_per_minute), _EV_KILL)
            continue

        if ev_type == _EV_ENEMY_ATTACK:
            next_enemy_attack = now + incoming_interval
            push(now + incoming_interval, _EV_ENEMY_ATTACK)
            events = {"struck"}
            guaranteed = None
            for gn, armed in block_arm_until.items():
                gr = resolved[gn]
                if gr.guarantees_block and armed >= now and gn not in guaranteed_used:
                    guaranteed = gn
                    break
            if guaranteed is None:
                # An armed skill is only guaranteed once; find skills that guarantee a block without extra triggers.
                for gn in pending_guarantees:
                    guaranteed = gn
                    break
            if guaranteed is not None:
                if guaranteed in pending_guarantees:
                    pending_guarantees.remove(guaranteed)
                guaranteed_used.add(guaranteed)
            chance_b = block_chance(now)
            incoming_hit_damage = float(target.incoming_dps) * incoming_interval
            defense_kind = (DEFENSE_BY_CLASS.get(ck) or {}).get("type", "block")
            hp_thresholds = [x for x in low_hp_marks if now >= x]
            if hp_thresholds:
                for x in hp_thresholds:
                    low_hp_marks.remove(x)
                events.add("low_hp")

            evade_armed = [n for n, until in evade_arm_until.items() if until >= now]
            if guaranteed is not None or reaction_rng.random() < chance_b:
                events.add("block")
                if defense_kind == "parry" or (guaranteed and "parry" in str(skill_map[guaranteed].get("desc") or "").lower()):
                    events.add("parry")
                if guaranteed:
                    events.add("guard:" + guaranteed)
                    event_counts["guaranteed_block"] = event_counts.get("guaranteed_block", 0) + 1
            elif evade_armed or reaction_rng.random() < float(_resolve_tunable("evasion_base_pct", ov)) / 100.0:
                events.add("evade")
                for n in evade_armed:
                    evade_arm_until[n] = -1.0
            fire_events(now, events)
            continue

        if ev_type == _EV_INCOMING_CC:
            mech = payload
            if advanced:
                fire_events(now, {"cc"})
            cc_dur = float(mech.get("durationSec") or 2.5)
            breakable = bool(mech.get("breakable", True))
            if now < tenacity_until:
                continue  # Already CC-immune from Tenacity
            if (
                breakable
                and scenario.use_space_cc_break
                and space_skill is not None
                and cooldowns.get(space_skill.name, 0.0) <= now + 1e-6
            ):
                # Reactive Spacebar CC-break fires after human reaction time!
                react = min(cc_dur, t_cc_react_sec)
                saved = max(0.0, cc_dur - react)
                space_break_uses += 1
                space_break_uptime_saved += saved
                cc_time_lost += react
                cc_locked_until = max(cc_locked_until, now + react)
                tenacity_until = max(tenacity_until, now + react + 5.0)
                cooldowns[space_skill.name] = now + react + max(5.0, space_skill.cooldown * cdr_mult)
                if space_skill.pve_tol_pct > 0.0:
                    add_buff(space_skill.name, "pve_tol_pct", space_skill.pve_tol_pct, now + react, 5.0)
                if space_skill.pvp_tol_pct > 0.0:
                    add_buff(space_skill.name, "pvp_tol_pct", space_skill.pvp_tol_pct, now + react, 5.0)
                if record_log and len(event_log) < 2500:
                    event_log.append({
                        "t": round(now + react, 3),
                        "skill": space_skill.name,
                        "parent": space_skill.name,
                        "source": "spacebar",
                        "dmg": 0.0,
                        "savedSec": round(saved, 2),
                    })
            else:
                cc_time_lost += cc_dur
                cc_locked_until = max(cc_locked_until, now + cc_dur)
            continue

        if ev_type == _EV_DOT_TICK:
            # Confirmed DoT rule: scales with Attack & Damage Boost; ignores Defense/Penetration;
            # cannot Crit, Double, Perfect, Multi-Hit, or be Blocked/Parried!
            sk_name, t_atk_ratio, t_flat, t_tgts, snap_bt = payload
            bt = snap_bt if snap_bt is not None else current_buff_totals(now)
            dt = current_debuff_totals(now)
            wpn_avg = 0.5 * (stats.weapon_min + stats.weapon_max)
            eff_atk = compute_effective_attack(stats, wpn_avg, target.is_boss, target.is_pvp, bt.get("attack_inc_pct", 0.0))
            dmg_boost_mult = compute_damage_boost_multiplier(
                stats, target,
                buff_dmg_boost_pct=bt.get("dmg_pct", 0.0),
                buff_pve_boost_pct=bt.get("pve_dmg_boost_pct", 0.0),
                buff_pvp_boost_pct=bt.get("pvp_dmg_boost_pct", 0.0),
                target_tol_down_pct=dt.get("pvp_tol_down_pct", 0.0) if target.is_pvp else dt.get("pve_tol_down_pct", 0.0),
            )
            tick_dmg = max(1.0, (eff_atk * (t_atk_ratio / 100.0) + t_flat) * dmg_boost_mult * target.level_factor) * t_tgts
            if target.is_pvp:
                tick_dmg *= t_pvp_mult
            if getattr(target, "damage_reduction_pct", 0.0):
                tick_dmg *= max(0.0, 1.0 - target.damage_reduction_pct / 100.0)
            total_dmg += tick_dmg
            dot_dmg_total += tick_dmg
            if now < 15.0:
                burst_15s_dmg += tick_dmg
            skill_dmg[sk_name] = skill_dmg.get(sk_name, 0.0) + tick_dmg
            skill_dot_dmg[sk_name] = skill_dot_dmg.get(sk_name, 0.0) + tick_dmg
            continue

        if ev_type == _EV_ACTION_READY:
            if now < moving_until - 1e-6:
                push(moving_until, _EV_ACTION_READY)
                continue
            if now < cc_locked_until - 1e-6:
                push(cc_locked_until, _EV_ACTION_READY)
                continue

            chosen: Optional[Tuple[str, bool, str]] = None
            macro_selected_idx = 0

            # 0) Finish an active sequence of consecutive casts or a cooldown skill's unlocked chain.
            if last_action in resolved:
                cont = consecutive.get(last_action)
                pending_chain = bool(pending_followups(last_action, now))
                if ((cont and cont["remaining"] > 0 and now <= cont["until"] + 1e-6)
                        or pending_chain):
                    ok_c, proc_c = is_ready(last_action, now)
                    # A ready proc such as Judgment takes priority over finishing a
                    # cooldown-free filler chain. The chain window still decides
                    # whether the unfinished stage can resume afterwards.
                    proc_ready = False
                    if pending_chain and resolved[last_action].cooldown <= 0.0 and not (cont and cont["remaining"] > 0):
                        for pn, prs in resolved.items():
                            if pn == last_action or prs.is_spacebar_cc_break:
                                continue
                            if [b for b in prs.triggered_by if b != "Dodge"] and is_ready(pn, now)[0]:
                                proc_ready = True
                                break
                    if ok_c and not proc_ready and not resolved[last_action].is_spacebar_cc_break:
                        chosen = (last_action, proc_c, last_source if last_source != "lmb" else "lmb")
            continuing_action = chosen is not None

            # 1) Manual APL priority keys (e.g., Stagger-only Flash Rampage, between-procs Doom Shield)
            for entry in ([] if continuing_action else manual_queue):
                sn = entry["skill"]
                tm = entry["timing"]
                if advanced and resolved[sn].guarantees_block:
                    # Offensive guards are part of some classes' rotation. Other guards remain
                    # held unless the player explicitly schedules them.
                    if (skill_map.get(sn) or {}).get("useGuardOffensively") and tm in ("hold", "opener_cd"):
                        if pressure == "none" or sn in pending_guarantees:
                            continue
                        tm = "opener_cd"
                    elif tm != "hold" and sn in pending_guarantees:
                        continue
                if tm == "hold":
                    continue
                ok, is_p = is_ready(sn, now)
                if not ok:
                    continue
                rs = resolved[sn]
                if tm == "before_incoming":
                    # Manual guard: press it shortly before the next boss hit, and only
                    # after the Judgment proc set it would refresh has finished.
                    if pressure == "none" or next_enemy_attack - now > 1.25 or next_enemy_attack < now - 1e-6:
                        continue
                    blocked_proc = False
                    for proc_name, _window in resolved[sn].block_triggers:
                        if triggered_until.get(proc_name, -1.0) >= now - 1e-6:
                            blocked_proc = True
                        sq = consecutive.get(proc_name)
                        if sq and sq.get("remaining", 0) > 0 and now <= sq.get("until", -1.0) + 1e-6:
                            blocked_proc = True
                    # Use the guard on a boss hit while the proc set is already open,
                    # so the manual block is modeled without opening an extra proc set.
                    proc_open = False
                    for proc_name, _window in resolved[sn].block_triggers:
                        if triggered_until.get(proc_name, -1.0) >= now - 1e-6:
                            proc_open = True
                        sq = consecutive.get(proc_name)
                        if sq and sq.get("remaining", 0) > 0 and now <= sq.get("until", -1.0) + 1e-6:
                            proc_open = True
                    if resolved[sn].block_triggers and not proc_open:
                        continue
                if tm == "stagger_only" and now >= stagger_active_until:
                    continue
                if tm == "between_procs" and not between_procs_open(sn, rs, now):
                    continue
                chosen = (sn, is_p, "manual")
                break

            # 2) Held RMB macro loop cycling up to 4-deep skill chains in order
            if chosen is None and macro_cols:
                n_cols = len(macro_cols)
                for offset in range(n_cols):
                    idx = (macro_step + offset) % n_cols
                    for sn in macro_cols[idx]:
                        if scenario.hold_lmb_rmb and sn == lmb_name:
                            continue  # LMB weaves basic attack automatically
                        ok, is_p = is_ready(sn, now)
                        if ok:
                            chosen = (sn, is_p, "macro")
                            macro_selected_idx = idx
                            macro_step = (idx + 1) % n_cols
                            break
                    if chosen is not None:
                        break

            # 3) Integrated Held LMB Basic Auto-Attack (same timeline! Restores MP + fires Vicious Strike #4 CDR!)
            if chosen is None and scenario.hold_lmb_rmb and lmb_name and lmb_name in resolved:
                chosen = (lmb_name, False, "lmb")

            # Count decision points where a cooldown-ready macro skill cannot be used for lack of MP.
            if chosen is None or chosen[2] == "lmb":
                blocked = False
                for col in macro_cols:
                    for sn in col:
                        rs_m = resolved[sn]
                        cost_m = rs_m.mp_cost * mp_mult * rs_m.mp_cost_mult
                        if cost_m > 0 and mp < cost_m and cooldowns.get(sn, 0.0) <= now + 1e-6:
                            by_m = [b for b in rs_m.triggered_by if b != "Dodge"]
                            if by_m and any(b in resolved for b in by_m) and triggered_until.get(sn, -1.0) < now - 1e-6:
                                continue
                            blocked = True
                            break
                    if blocked:
                        break
                if blocked:
                    mp_blocked_checks += 1

            if chosen is None:
                waits = [v for v in cooldowns.values() if v > now + 1e-4]
                next_t = min(waits) if waits else now + 0.25
                push(next_t, _EV_ACTION_READY)
                continue

            # Held LMB weaves basic attacks between cooldown-free macro fillers.
            # Without this, a filler such as Pummel prevents basic attacks until MP runs out.
            if (chosen[0] and not continuing_action and chosen[2] == "macro" and scenario.hold_lmb_rmb
                    and lmb_name in resolved and resolved[chosen[0]].cooldown <= 0.0
                    and not chosen[1] and weave_next_basic):
                chosen = (lmb_name, False, "lmb")
                weave_next_basic = False
                # The macro skill was deferred, so resume at the same key after the basic attack.
                macro_step = macro_selected_idx
            elif chosen[2] == "macro" and resolved[chosen[0]].cooldown <= 0.0 and not chosen[1]:
                weave_next_basic = True
            elif chosen[2] == "lmb":
                weave_next_basic = False

            next_ready = execute_cast(chosen[0], now, chosen[1], chosen[2])
            last_action, last_source = chosen[0], chosen[2]
            push(next_ready, _EV_ACTION_READY)

    if advanced:
        integrate_defense(duration)

    # Compute per-buff exact uptime % (merging overlapping intervals per buff!)
    per_buff_uptime: Dict[str, float] = {}
    for src, ivals in buff_intervals.items():
        if not ivals:
            continue
        ivals_sorted = sorted(ivals)
        merged: List[Tuple[float, float]] = [ivals_sorted[0]]
        for s, e in ivals_sorted[1:]:
            ps, pe = merged[-1]
            if s <= pe:
                merged[-1] = (ps, max(pe, e))
            else:
                merged.append((s, e))
        up_s = sum(max(0.0, e - s) for s, e in merged)
        per_buff_uptime[src] = round(min(100.0, (up_s / duration) * 100.0), 2)

    # Spacebar CC-break summary (uptime & estimated DPS gained)
    dps = total_dmg / duration
    active_time = max(1.0, duration - cc_time_lost)
    pct_dps_gained = (space_break_uptime_saved / max(1.0, active_time - space_break_uptime_saved)) * 100.0 if space_break_uptime_saved > 0.0 else 0.0
    space_summary = (
        f"Space break saved {space_break_uptime_saved:.1f}s of uptime (+{pct_dps_gained:.1f}% DPS)"
        if space_break_uses > 0
        else "No breakable CC encountered (Space break ready)"
    )

    return {
        "dps": dps,
        "totalDmg": total_dmg,
        "burst15sDps": burst_15s_dmg / min(15.0, duration),
        "dotDmg": dot_dmg_total,
        "skillDmg": skill_dmg,
        "skillCasts": skill_casts,
        "skillHits": skill_hits,
        "perBuffUptimePct": per_buff_uptime,
        "effectiveCcScore": effective_cc_score,
        "shieldHealEhp": shield_heal_ehp,
        "staggerBreaks": stagger_breaks,
        "mpNetPerSec": (mp_restored - mp_spent) / duration,
        "mpStarvedCasts": mp_starved_casts,
        "mpBlockedChecks": mp_blocked_checks,
        "spaceBreakUses": space_break_uses,
        "spaceBreakUptimeSavedSec": round(space_break_uptime_saved, 2),
        "spaceBreakDpsGainPct": round(pct_dps_gained, 2),
        "spaceBreakSummary": space_summary,
        "ccTimeLostSec": round(cc_time_lost, 2),
        "rates": {
            "critPct": round(100.0 * crit_hits / max(1, total_direct_hits), 2),
            "doublePct": round(100.0 * double_hits / max(1, total_direct_hits), 2),
            "perfectPct": round(100.0 * perfect_hits / max(1, total_direct_hits), 2),
            "parryPct": round(100.0 * parried_hits / max(1, total_direct_hits), 2),
            "multiExtraHits": multi_extra_hits,
            "directHits": total_direct_hits,
            "multiProcPct": round(100.0 * multi_procs / max(1, total_direct_hits), 2),
            "frontPct": round(100.0 * position_counts["front"] / max(1, total_direct_hits), 2),
            "backPct": round(100.0 * position_counts["back"] / max(1, total_direct_hits), 2),
        },
        "eventLog": event_log if record_log else [],
        "chainResets": chain_resets,
        "chainGroups": {cn: list(cs) for cn, cs in chain_defs.items()},
        "skillDotDmg": skill_dot_dmg,
        "combatEvents": dict(event_counts),
        "procCounts": dict(proc_counts),
        "scenarioEffects": {"consumables": list(consumable_keys), "partyBuffs": bool(scenario.party_buffs and not target.is_pvp),
                            "position": scenario.position, "frontPct": front_pct, "backPct": back_pct},
        "defenseAvg": {
            **{k: round(v / duration, 4) for k, v in defense_integral.items()},
            "converted_hp": round(converted_hp, 2),
        } if advanced else None,
        "blockChancePct": round(100.0 * event_counts.get("block", 0) / max(1, event_counts.get("struck", 0)), 2),
    }


# ---------------------------------------------------------------------------
# Multi-Core Monte Carlo, CRN Paired Diff & Content-Addressed LRU Cache
# ---------------------------------------------------------------------------
_SIM_CACHE: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_SIM_CACHE_MAX = 256


def _cache_key(build: BuildSpec, target: TargetProfile, scenario: ScenarioConfig, n_iters: int, base_seed: int) -> str:
    payload = json.dumps(
        {
            "build": asdict(build),
            "target": asdict(target),
            "scenario": asdict(scenario),
            "n_iters": n_iters,
            "base_seed": base_seed,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _worker_batch(args: Tuple[BuildSpec, TargetProfile, ScenarioConfig, Dict[str, Any], int, int]) -> List[Dict[str, Any]]:
    build, target, scenario, skills_db, start_seed, count = args
    return [
        simulate_once(build, target, scenario, skills_db, SplitMix64(start_seed + i), record_log=False)
        for i in range(count)
    ]


def _aggregate_runs(runs: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(runs)
    if n == 0:
        return {"iterations": 0, "dpsMean": 0.0, "dpsCi95": 0.0}
    dps_vals = [r["dps"] for r in runs]
    mean = sum(dps_vals) / n
    var = sum((x - mean) ** 2 for x in dps_vals) / max(1, n - 1) if n > 1 else 0.0
    std = math.sqrt(var)
    ci95 = 1.96 * std / math.sqrt(n) if n > 1 else 0.0

    burst_mean = sum(r["burst15sDps"] for r in runs) / n
    skill_dmg_avg: Dict[str, float] = {}
    skill_casts_avg: Dict[str, float] = {}
    buff_up_avg: Dict[str, float] = {}
    for r in runs:
        for k, v in r["skillDmg"].items():
            skill_dmg_avg[k] = skill_dmg_avg.get(k, 0.0) + v / n
        for k, v in r["skillCasts"].items():
            skill_casts_avg[k] = skill_casts_avg.get(k, 0.0) + v / n
        for k, v in r["perBuffUptimePct"].items():
            buff_up_avg[k] = buff_up_avg.get(k, 0.0) + v / n

    sb_uses_mean = sum(r["spaceBreakUses"] for r in runs) / n
    sb_saved_mean = sum(r["spaceBreakUptimeSavedSec"] for r in runs) / n
    sb_gain_mean = sum(r["spaceBreakDpsGainPct"] for r in runs) / n
    sb_summary = (
        f"Space break saved {sb_saved_mean:.1f}s of uptime (+{sb_gain_mean:.1f}% DPS)"
        if sb_uses_mean > 0.05
        else "No breakable CC encountered (Space break ready)"
    )
    mh_pct_mean = sum(
        100.0 * r["rates"].get("multiExtraHits", 0) / max(1, r["rates"].get("directHits", 1))
        for r in runs
    ) / n
    shield_ehp_mean = sum(r.get("shieldHealEhp", 0.0) for r in runs) / n
    return {
        "iterations": n,
        "dpsMean": round(mean, 2),
        "dpsStd": round(std, 2),
        "dpsCi95": round(ci95, 2),
        "dpsCi95Pct": round(100.0 * ci95 / max(1.0, mean), 3),
        "burst15sDpsMean": round(burst_mean, 2),
        "skillDmgAvg": {k: round(v, 1) for k, v in sorted(skill_dmg_avg.items(), key=lambda kv: -kv[1])},
        "skillCastsAvg": {k: round(v, 2) for k, v in skill_casts_avg.items()},
        "perBuffUptimePct": {k: round(v, 2) for k, v in buff_up_avg.items()},
        "effectiveCcScoreMean": round(sum(r["effectiveCcScore"] for r in runs) / n, 2),
        "shieldHealEhpMean": round(shield_ehp_mean, 1),
        "staggerBreaksMean": round(sum(r["staggerBreaks"] for r in runs) / n, 2),
        "mpNetPerSecMean": round(sum(r["mpNetPerSec"] for r in runs) / n, 2),
        "spaceBreakUsesMean": round(sb_uses_mean, 2),
        "spaceBreakUptimeSavedSecMean": round(sb_saved_mean, 2),
        "spaceBreakDpsGainPctMean": round(sb_gain_mean, 2),
        "spaceBreakSummary": sb_summary,
        "ratesMean": {
            "critPct": round(sum(r["rates"]["critPct"] for r in runs) / n, 2),
            "doublePct": round(sum(r["rates"]["doublePct"] for r in runs) / n, 2),
            "perfectPct": round(sum(r["rates"]["perfectPct"] for r in runs) / n, 2),
            "parryPct": round(sum(r["rates"]["parryPct"] for r in runs) / n, 2),
            "multiHitPct": round(mh_pct_mean, 2),
            "multiProcPct": round(sum(r["rates"].get("multiProcPct", 0.0) for r in runs) / n, 2),
            "frontPct": round(sum(r["rates"].get("frontPct", 0.0) for r in runs) / n, 2),
            "backPct": round(sum(r["rates"].get("backPct", 0.0) for r in runs) / n, 2),
        },
        "skillHitsAvg": {
            k: round(sum(r["skillHits"].get(k, 0) for r in runs) / n, 2)
            for k in dict.fromkeys(k for r in runs for k in r["skillHits"])
        },
        "skillDotDmgAvg": {
            k: round(sum(r.get("skillDotDmg", {}).get(k, 0.0) for r in runs) / n, 1)
            for k in dict.fromkeys(k for r in runs for k in r.get("skillDotDmg", {}))
        },
        "chainGroups": dict(runs[0].get("chainGroups") or {}),
        "combatEventsMean": {
            k: round(sum(r.get("combatEvents", {}).get(k, 0) for r in runs) / n, 2)
            for k in dict.fromkeys(k for r in runs for k in r.get("combatEvents", {}))
        },
        "procCountsMean": {
            k: round(sum((r.get("procCounts") or {}).get(k, 0) for r in runs) / n, 2)
            for k in dict.fromkeys(k for r in runs for k in (r.get("procCounts") or {}))
        },
        "defenseAvg": ({
            k: round(sum((r.get("defenseAvg") or {}).get(k, 0.0) for r in runs) / n, 4)
            for k in runs[0]["defenseAvg"]
        } if runs[0].get("defenseAvg") is not None else None),
        "scenarioEffects": dict(runs[0].get("scenarioEffects") or {}),
    }


def run_monte_carlo(
    build: BuildSpec,
    target: TargetProfile,
    scenario: ScenarioConfig,
    skills_db: Dict[str, Any],
    n_iters: int = 400,
    base_seed: int = 20261228,
    workers: int = 1,
    use_cache: bool = True,
    on_wave: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Run Monte Carlo simulation with optional multi-core ProcessPoolExecutor, LRU cache & wave callback."""
    ckey = _cache_key(build, target, scenario, n_iters, base_seed)
    if use_cache and ckey in _SIM_CACHE:
        _SIM_CACHE.move_to_end(ckey)
        cached = _SIM_CACHE[ckey]
        if on_wave:
            on_wave(cached)
        return cached

    all_runs: List[Dict[str, Any]] = []
    max_workers = max(1, min(workers, os.cpu_count() or 1))

    if max_workers == 1 or n_iters < 40:
        wave_size = max(25, n_iters // 4)
        for i in range(n_iters):
            all_runs.append(simulate_once(build, target, scenario, skills_db, SplitMix64(base_seed + i), record_log=False))
            if on_wave and ((i + 1) % wave_size == 0 or (i + 1) == n_iters):
                on_wave(_aggregate_runs(all_runs))
    else:
        chunks = []
        per = n_iters // max_workers
        rem = n_iters % max_workers
        cursor = 0
        for w in range(max_workers):
            cnt = per + (1 if w < rem else 0)
            if cnt > 0:
                chunks.append((build, target, scenario, skills_db, base_seed + cursor, cnt))
                cursor += cnt
        with ProcessPoolExecutor(max_workers=max_workers) as ex:
            for batch in ex.map(_worker_batch, chunks):
                all_runs.extend(batch)
                if on_wave:
                    on_wave(_aggregate_runs(all_runs))

    result = _aggregate_runs(all_runs)
    if use_cache:
        _SIM_CACHE[ckey] = result
        if len(_SIM_CACHE) > _SIM_CACHE_MAX:
            _SIM_CACHE.popitem(last=False)
    return result


def compare_builds_crn(
    baseline: BuildSpec,
    candidate: BuildSpec,
    target: TargetProfile,
    scenario: ScenarioConfig,
    skills_db: Dict[str, Any],
    n_iters: int = 200,
    base_seed: int = 20261228,
) -> Dict[str, Any]:
    """Compare two builds using Common Random Numbers (identical per-iter RNG streams)."""
    base_dps = []
    cand_dps = []
    deltas = []
    for i in range(n_iters):
        rb = simulate_once(baseline, target, scenario, skills_db, SplitMix64(base_seed + i))
        rc = simulate_once(candidate, target, scenario, skills_db, SplitMix64(base_seed + i))
        base_dps.append(rb["dps"])
        cand_dps.append(rc["dps"])
        deltas.append(rc["dps"] - rb["dps"])

    mean_b = sum(base_dps) / n_iters
    mean_c = sum(cand_dps) / n_iters
    mean_d = sum(deltas) / n_iters
    var_d = sum((x - mean_d) ** 2 for x in deltas) / max(1, n_iters - 1) if n_iters > 1 else 0.0
    ci95_d = 1.96 * math.sqrt(var_d) / math.sqrt(n_iters) if n_iters > 1 else 0.0
    pct_d = 100.0 * mean_d / max(1.0, mean_b)
    pct_ci95 = 100.0 * ci95_d / max(1.0, mean_b)
    return {
        "iterations": n_iters,
        "baselineDps": round(mean_b, 2),
        "candidateDps": round(mean_c, 2),
        "deltaDps": round(mean_d, 2),
        "deltaDpsCi95": round(ci95_d, 2),
        "deltaPct": round(pct_d, 3),
        "deltaPctCi95": round(pct_ci95, 3),
        "significant": abs(mean_d) > ci95_d,
    }


def compute_ehp(
    stats: CombatStats,
    target: TargetProfile,
    per_buff_uptime: Dict[str, float],
    shield_heal_ehp: float,
    duration_sec: float,
    buff_tol_bonus_pct: float = 0.0,
) -> Dict[str, Any]:
    """Compute Effective HP (EHP) / tankiness factoring Defense, Block, Tolerance + buff uptimes, and shields/heals."""
    hp = max(1000.0, float(stats.hp or 30000.0))
    defense = max(0.0, float(stats.defense or 0.0))
    block = max(0.0, float(stats.block or 0.0))
    base_tol = float(stats.pvp_tolerance_pct if target.is_pvp else stats.pve_tolerance_pct)
    # Approximate defense mitigation curve (diminishing returns) + block mitigation + damage tolerance
    def_mit = defense / (defense + 22000.0)
    block_mit = min(0.30, (block / (block + 8000.0)) * 0.45)
    tol_mit = min(0.65, max(0.0, (base_tol + buff_tol_bonus_pct) / 100.0))
    total_taken = max(0.15, (1.0 - def_mit) * (1.0 - block_mit) * (1.0 - tol_mit))
    base_ehp = hp / total_taken
    # Sustained shield/heal contribution over a 12-second survivability window
    sustain_12s = (shield_heal_ehp / max(1.0, duration_sec)) * 12.0
    total_ehp = base_ehp + sustain_12s / max(0.25, total_taken)
    return {
        "ehp": round(total_ehp, 1),
        "baseEhp": round(base_ehp, 1),
        "sustainPerMin": round((shield_heal_ehp / max(1.0, duration_sec)) * 60.0, 1),
        "mitigationPct": round((1.0 - total_taken) * 100.0, 1),
        "effectiveTolerancePct": round(base_tol + buff_tol_bonus_pct, 1),
    }


def defense_summary(runs: Sequence[Dict[str, Any]]) -> Optional[Dict[str, float]]:
    if not runs or runs[0].get("defenseAvg") is None:
        return None
    out = {k: sum(float((r.get("defenseAvg") or {}).get(k, 0.0)) for r in runs) / len(runs)
           for k in runs[0]["defenseAvg"]}
    out["struck"] = sum(float((r.get("combatEvents") or {}).get("struck", 0)) for r in runs) / len(runs)
    out["guaranteed"] = sum(float((r.get("combatEvents") or {}).get("guaranteed_block", 0)) for r in runs) / len(runs)
    out["evaded"] = sum(float((r.get("combatEvents") or {}).get("evade", 0)) for r in runs) / len(runs)
    return out


def simulated_ehp(
    build: BuildSpec,
    target: TargetProfile,
    defense: Dict[str, float],
    shield_heal_ehp: float,
    duration_sec: float,
    stats: Optional[CombatStats] = None,
    scenario: Optional[ScenarioConfig] = None,
) -> Dict[str, Any]:
    """Estimated EHP from the same block chance and passive/active defenses used by combat."""
    st = stats or build.stats
    ck = build.class_key.lower()
    hp = max(1000.0, float(st.hp or 30000.0))
    hp += float(defense.get("converted_hp", 0.0))
    hp *= 1.0 + max(0.0, float(defense.get("max_hp_pct", 0.0))) / 100.0
    defense_v = max(0.0, (float(st.defense) + float(defense.get("defense_flat", 0.0))) *
                    (1.0 + float(defense.get("defense_pct", 0.0)) / 100.0))
    def_mit = defense_v / (defense_v + 22000.0)
    block_v = max(0.0, float(st.block) * (1.0 + float(defense.get("block_pct", 0.0)) / 100.0) + float(defense.get("block_points", 0.0)))
    ov = scenario.tunable_overrides if scenario is not None else {}
    chance = compute_block_chance(block_v, ov)
    struck = float(defense.get("struck", 0.0))
    guaranteed = min(1.0 - chance, float(defense.get("guaranteed", 0.0)) / struck) if struck > 0 else 0.0
    effective_block = min(1.0, chance + guaranteed)
    prof = DEFENSE_BY_CLASS.get(ck) or {"type": "block", "reduction": float(_resolve_tunable("block_damage_reduction_pct", ov))}
    reduction = float(prof["reduction"]) / 100.0
    evade = min(1.0 - effective_block, float(defense.get("evaded", 0.0)) / struck) if struck > 0 else 0.0
    block_mit = min(.95, effective_block * reduction + evade)
    base_tol = float(st.pvp_tolerance_pct if target.is_pvp else st.pve_tolerance_pct)
    tol = base_tol + float(defense.get("tolerance", 0.0))
    # Estimate: cap combined tolerance at 85% so extreme stacking remains finite.
    tol_mit = min(.85, max(0.0, tol / 100.0))
    total_taken = max(.10, (1.0 - def_mit) * (1.0 - block_mit) * (1.0 - tol_mit))
    base_ehp = hp / total_taken
    sustain = shield_heal_ehp / max(1.0, duration_sec) * 12.0
    return {
        "ehp": round(base_ehp + sustain / max(.25, total_taken), 1),
        "baseEhp": round(base_ehp, 1),
        "sustainPerMin": round(shield_heal_ehp / max(1.0, duration_sec) * 60.0, 1),
        "mitigationPct": round((1.0 - total_taken) * 100.0, 1),
        "effectiveTolerancePct": round(tol, 1),
        "blockChancePct": round(effective_block * 100.0, 2),
        "blockReductionPct": round(reduction * 100.0, 1),
        "defenseType": prof["type"],
        "estimated": True,
    }


# Community estimates; NC has not published the Combat Power formula.
COMBAT_POWER_WEIGHTS: Dict[str, float] = {
    "attack": 1.25, "attack_bonus": 1.25, "pve_attack": 1.25, "boss_attack": 1.25,
    "front_attack_flat": 1.0, "back_attack_flat": 1.0, "critical_attack_flat": 1.0,
    "defense": 1.0, "accuracy": .25, "accuracy_bonus": .25, "pve_accuracy": .25, "pvp_accuracy": .25,
    "critical_hit": .25, "front_crit_hit": .25, "back_crit_hit": .25, "penetration": 10.0,
    "hp": .05, "max_mp": .05,
    "weapon_damage_boost_pct": 100.0, "damage_boost_pct": 100.0, "pve_damage_boost_pct": 100.0,
    "pvp_damage_boost_pct": 100.0, "boss_damage_boost_pct": 100.0, "species_damage_boost_pct": 100.0,
    "front_attack_dmg_boost_pct": 100.0, "back_attack_dmg_boost_pct": 100.0,
    "critical_damage_boost_pct": 100.0, "pve_tolerance_pct": 100.0, "pvp_tolerance_pct": 100.0,
    "combat_speed_pct": 100.0,
    # The following weights were not published and are estimates.
    "block": .25, "double_chance_pct": 100.0, "perfect_chance_pct": 100.0,
    "multi_hit_chance_pct": 50.0, "cooldown_reduction_pct": 100.0,
    "mp_cost_reduction_pct": 25.0, "critical_hit_increase_pct": 1.0,
}
COMBAT_POWER_ESTIMATED_STATS = {
    "block", "double_chance_pct", "perfect_chance_pct", "multi_hit_chance_pct",
    "cooldown_reduction_pct", "mp_cost_reduction_pct", "critical_hit_increase_pct",
}


def combat_power_contribution(stats: CombatStats) -> Dict[str, float]:
    out = {k: float(getattr(stats, k, 0.0) or 0.0) * w for k, w in COMBAT_POWER_WEIGHTS.items()}
    out["weapon"] = (float(stats.weapon_min) + float(stats.weapon_max)) / 2.0 * 1.25
    out["attack_increase_pct"] = (float(stats.attack) + out["weapon"] / 1.25) * float(stats.attack_increase_pct) / 100.0 * 1.25
    return out


def _stigma_cp(level: int) -> float:
    if level <= 0:
        return 0.0
    total = 0.0
    for lo, hi, gain in ((1, 5, 900), (5, 10, 2000), (10, 15, 3500), (15, 20, 6000), (20, 100, 0)):
        if level > lo and hi > lo:
            total += gain * (min(level, hi) - lo) / float(hi - lo)
    return total


_PASSIVE_TO_CP = {
    "attack_inc_pct": "attack_increase_pct", "dmg_pct": "damage_boost_pct",
    "pve_dmg_boost_pct": "pve_damage_boost_pct", "pvp_dmg_boost_pct": "pvp_damage_boost_pct",
    "front_attack_dmg_pct": "front_attack_dmg_boost_pct", "back_attack_dmg_pct": "back_attack_dmg_boost_pct",
    "crit_points": "critical_hit", "accuracy_points": "accuracy", "block_points": "block",
    "double_chance_pct": "double_chance_pct", "perfect_pct": "perfect_chance_pct",
    "crit_dmg_boost_pct": "critical_damage_boost_pct", "pve_tol_pct": "pve_tolerance_pct",
    "pvp_tol_pct": "pvp_tolerance_pct", "combat_speed_pct": "combat_speed_pct",
}


def apply_stat_delta(stats: CombatStats, deltas: Dict[str, Any]) -> CombatStats:
    changes: Dict[str, float] = {}
    names = {f.name for f in fields(CombatStats)}
    for k, v in (deltas or {}).items():
        if k not in names or isinstance(getattr(stats, k), bool):
            continue
        try:
            x = float(v)
        except (TypeError, ValueError):
            continue
        if math.isfinite(x):
            changes[k] = max(0.0, float(getattr(stats, k)) + x)
    return replace(stats, **changes)


def combat_power_delta(base: CombatStats, changed: CombatStats) -> Dict[str, Any]:
    a, b = combat_power_contribution(base), combat_power_contribution(changed)
    rows = {k: round(b.get(k, 0.0) - a.get(k, 0.0), 2) for k in a if abs(b.get(k, 0.0) - a.get(k, 0.0)) > 1e-9}
    return {"delta": round(sum(rows.values())), "byStat": rows, "estimated": True}


def estimate_combat_power(build: BuildSpec, reference: BuildSpec, skills_db: Dict[str, Any],
                          reference_cp: float = 0.0) -> Dict[str, Any]:
    """Anchor estimated changes to the imported Combat Power when one is available."""
    ref_total = float(reference_cp or 0.0) or sum(combat_power_contribution(reference.stats).values())
    stat = combat_power_delta(reference.stats, build.stats)
    ck = build.class_key.lower()
    rows = {s["name"]: s for s in (skills_db.get("classes") or {}).get(ck, [])}
    skill_cp = 0.0
    for cat_levels, ref_levels, stigma in (
        (build.skill_levels, reference.skill_levels, True),
        (build.passive_levels or {}, reference.passive_levels or {}, False),
    ):
        for n in set(cat_levels) | set(ref_levels):
            lv, old = int(cat_levels.get(n, 0) or 0), int(ref_levels.get(n, 0) or 0)
            if lv == old:
                continue
            row = rows.get(n) or {}
            if stigma and row.get("category") == "Dp":
                skill_cp += _stigma_cp(lv) - _stigma_cp(old)
                continue
            skill_cp += 50.0 * (lv - old)  # Estimate per mastery/passive level.
            if not stigma and row:
                for k, v in passive_rules(ck, row)["permanent"].items():
                    diff = passive_value_at_level(ck, n, k, float(v), lv) - passive_value_at_level(ck, n, k, float(v), old)
                    if k == "max_hp_pct":
                        skill_cp += reference.stats.hp * diff / 100.0 * .05
                    elif k == "defense_pct":
                        skill_cp += reference.stats.defense * diff / 100.0
                    elif k in _PASSIVE_TO_CP:
                        target_k = _PASSIVE_TO_CP[k]
                        if target_k == "attack_increase_pct":
                            skill_cp += reference.stats.attack * diff / 100.0 * 1.25
                        else:
                            skill_cp += diff * COMBAT_POWER_WEIGHTS.get(target_k, 0.0)
    delta = float(stat["delta"]) + skill_cp
    return {
        "value": max(0, round(ref_total + delta)),
        "delta": round(delta),
        "statsDelta": stat["delta"],
        "skillsDelta": round(skill_cp),
        "byStat": stat["byStat"],
        "estimated": True,
        "anchoredToCharacter": bool(reference_cp),
    }


def compute_stat_weights(
    build: BuildSpec,
    target: TargetProfile,
    scenario: ScenarioConfig,
    skills_db: Dict[str, Any],
    n_iters: int = 24,
    base_seed: int = 20261228,
    cancel_event: Any = None,
) -> List[Dict[str, Any]]:
    """Compute paired CRN marginal DPS gain for each core offensive stat (baseline simulated once)."""
    import copy

    base_dps = [
        simulate_once(build, target, scenario, skills_db, SplitMix64(base_seed + i))["dps"]
        for i in range(n_iters)
    ]
    mean_b = sum(base_dps) / max(1, n_iters)

    probes = [
        ("double_chance_pct", "Double Chance", "+1%", 10.0, 10.0),
        ("damage_boost_pct", "Damage Boost", "+1%", 10.0, 10.0),
        ("pvp_damage_boost_pct" if target.is_pvp else "pve_damage_boost_pct",
         "PvP Damage Boost" if target.is_pvp else "PvE Damage Boost", "+1%", 10.0, 10.0),
        ("critical_damage_boost_pct", "Crit Damage Boost", "+1%", 10.0, 10.0),
        ("multi_hit_chance_pct", "Multi-Hit Chance", "+1%", 10.0, 10.0),
        ("combat_speed_pct", "Combat Speed", "+1%", 10.0, 10.0),
        ("cooldown_reduction_pct", "Cooldown Reduction", "+1%", 10.0, 10.0),
        ("perfect_chance_pct", "Perfect Chance", "+1%", 10.0, 10.0),
        ("attack", "Attack", "+100", 200.0, 2.0),
        ("critical_hit", "Critical Hit", "+100", 200.0, 2.0),
        ("penetration", "Penetration", "+100", 500.0, 5.0),
        ("accuracy", "Accuracy", "+100", 200.0, 2.0),
    ]
    rows: List[Dict[str, Any]] = []
    for field_name, label, step_label, delta, divisor in probes:
        if cancel_event is not None and cancel_event.is_set():
            return rows
        cand = copy.deepcopy(build)
        setattr(cand.stats, field_name, float(getattr(cand.stats, field_name)) + delta)
        deltas = [
            simulate_once(cand, target, scenario, skills_db, SplitMix64(base_seed + i))["dps"] - base_dps[i]
            for i in range(n_iters)
        ]
        mean_d = sum(deltas) / max(1, n_iters)
        var_d = sum((x - mean_d) ** 2 for x in deltas) / max(1, n_iters - 1) if n_iters > 1 else 0.0
        ci95_d = 1.96 * math.sqrt(var_d) / math.sqrt(n_iters) if n_iters > 1 else 0.0
        pct_d = 100.0 * mean_d / max(1.0, mean_b)
        pct_ci = 100.0 * ci95_d / max(1.0, mean_b)
        rows.append({
            "stat": field_name,
            "label": label,
            "stepLabel": step_label,
            "dpsGain": round(mean_d / divisor, 1),
            "pctGain": round(pct_d / divisor, 3),
            "pctCi95": round(pct_ci / divisor, 3),
            "isEstimate": field_name in ("multi_hit_chance_pct", "accuracy"),
        })
    rows.sort(key=lambda r: -r["pctGain"])
    return rows


def calibrate_from_notmeter_log(text: str) -> Dict[str, Any]:
    """Parse a NotMeter combat log (JSON, CSV, or plain text) to suggest Multi-Hit ratio and DoT tick interval."""
    import statistics

    raw = (text or "").strip()
    if not raw:
        return {"ok": False, "error": "Paste a NotMeter combat log or export first."}

    events: List[Dict[str, Any]] = []
    # 1) Try JSON (array of hit objects or dict containing hits/events/log)
    if raw.startswith("{") or raw.startswith("["):
        try:
            parsed = json.loads(raw)
            arr = parsed if isinstance(parsed, list) else (
                parsed.get("events") or parsed.get("hits") or parsed.get("combatLog") or parsed.get("log") or []
            )
            if isinstance(arr, list):
                for item in arr:
                    if not isinstance(item, dict):
                        continue
                    sk = str(item.get("skill") or item.get("skillName") or item.get("name") or "").strip()
                    dmg = float(item.get("damage") or item.get("dmg") or item.get("value") or 0.0)
                    ts = item.get("t") if item.get("t") is not None else (
                        item.get("time") if item.get("time") is not None else item.get("timestamp")
                    )
                    flags = str(item.get("type") or item.get("flags") or item.get("kind") or "").lower()
                    events.append({
                        "skill": sk,
                        "dmg": dmg,
                        "t": float(ts) if ts is not None else None,
                        "isMulti": bool(item.get("isMultiHit") or item.get("multiHit") or "multi" in flags or "extra" in flags),
                        "isDot": bool(item.get("isDot") or item.get("dot") or "dot" in flags or "tick" in flags or "bleed" in flags or "burn" in flags),
                        "isCrit": bool(item.get("isCrit") or item.get("crit") or "crit" in flags),
                        "isDouble": bool(item.get("isDouble") or item.get("double") or "double" in flags),
                    })
        except Exception:
            pass

    # 2) Fallback: CSV / TSV / plain text parser
    if not events:
        import csv as _csv
        for line in raw.splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            if "," in s or "\t" in s:
                delim = "\t" if "\t" in s else ","
                parts = [p.strip() for p in next(_csv.reader([s], delimiter=delim))]
                if len(parts) >= 2:
                    ts_v = None
                    idx = 0
                    m_ts = re.match(r"^(\d+(?:\.\d+)?)\s*(s|sec|ms)?$", parts[0], re.I)
                    if m_ts and len(parts) >= 3:
                        ts_v = float(m_ts.group(1))
                        if (m_ts.group(2) or "").lower() == "ms":
                            ts_v /= 1000.0
                        idx = 1
                    sk = parts[idx]
                    dmg_s = parts[idx + 1].replace(",", "") if idx + 1 < len(parts) else ""
                    if sk and re.match(r"^\d+(?:\.\d+)?$", dmg_s):
                        rest = " ".join(parts[idx + 2:]).lower()
                        events.append({
                            "skill": sk,
                            "dmg": float(dmg_s),
                            "t": ts_v,
                            "isMulti": ("multi" in rest or "extra" in rest),
                            "isDot": ("dot" in rest or "tick" in rest or "bleed" in rest or "burn" in rest or "poison" in rest),
                            "isCrit": ("crit" in rest),
                            "isDouble": ("double" in rest),
                        })
                        continue
            # Plain text fallback
        line_re = re.compile(
            r"(?:(?P<ts>d+(?:.d+)?)s*(?:s|sec|ms)?[,|	s]+)?"
            r"(?P<skill>[A-Za-z][A-Za-z0-9'-:s]{1,40}?)s*[,|	:-]+s*"
            r"(?P<dmg>d[d,]*(?:.d+)?)s*(?P<rest>.*)$"
        )
        for line in raw.splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            m = line_re.match(s)
            if not m:
                continue
            ts_s = m.group("ts")
            ts_v = float(ts_s) if ts_s else None
            if ts_v is not None and "ms" in s[: len(ts_s) + 4].lower():
                ts_v /= 1000.0
            dmg_v = float(m.group("dmg").replace(",", ""))
            rest = (m.group("rest") or "").lower()
            events.append({
                "skill": m.group("skill").strip(),
                "dmg": dmg_v,
                "t": ts_v,
                "isMulti": ("multi" in rest or "extra" in rest),
                "isDot": ("dot" in rest or "tick" in rest or "bleed" in rest or "burn" in rest or "poison" in rest),
                "isCrit": ("crit" in rest),
                "isDouble": ("double" in rest),
            })

    # Estimate Multi-Hit extra ratio: compare multi-hit damages to normal non-crit/non-double hits per skill
    base_by_skill: Dict[str, List[float]] = {}
    multi_by_skill: Dict[str, List[float]] = {}
    dot_times_by_skill: Dict[str, List[float]] = {}
    for ev in events:
        sk = ev["skill"]
        if not sk:
            continue
        if ev["isDot"] and ev["t"] is not None:
            dot_times_by_skill.setdefault(sk, []).append(ev["t"])
        elif ev["isMulti"] and ev["dmg"] > 0:
            multi_by_skill.setdefault(sk, []).append(ev["dmg"])
        elif ev["dmg"] > 0 and not ev["isCrit"] and not ev["isDouble"] and not ev["isDot"]:
            base_by_skill.setdefault(sk, []).append(ev["dmg"])

    ratios: List[float] = []
    for sk, mlist in multi_by_skill.items():
        blist = base_by_skill.get(sk)
        if not blist:
            continue
        bmed = statistics.median(blist)
        if bmed <= 0:
            continue
        for md in mlist:
            r = md / bmed
            if 0.01 <= r <= 0.40:
                ratios.append(r)

    dot_deltas: List[float] = []
    for sk, tlist in dot_times_by_skill.items():
        ts = sorted(tlist)
        for i in range(1, len(ts)):
            dt = ts[i] - ts[i - 1]
            if 0.25 <= dt <= 5.5:
                dot_deltas.append(dt)

    mh_out = {
        "suggested": round(statistics.median(ratios), 4) if ratios else None,
        "samples": len(ratios),
        "current": TUNABLES["multi_hit_extra_ratio"]["value"],
        "note": (
            f"Median extra-hit / normal-hit ratio across {len(ratios)} multi-hit samples."
            if ratios
            else "No paired normal + multi-hit lines found. Include skill name, damage, and 'multi' / 'extra' tag."
        ),
    }
    dot_out = {
        "suggested": round(statistics.median(dot_deltas), 2) if dot_deltas else None,
        "samples": len(dot_deltas),
        "current": TUNABLES["dot_tick_interval_sec"]["value"],
        "note": (
            f"Median interval between consecutive DoT ticks across {len(dot_deltas)} tick pairs."
            if dot_deltas
            else "No timestamped DoT tick pairs found. Include timestamps (seconds) and 'dot'/'tick' tag."
        ),
    }
    return {
        "ok": True,
        "parsedEvents": len(events),
        "multiHit": mh_out,
        "dotTick": dot_out,
    }


def resolve_skill(
    class_key: str,
    skill_name: str,
    level: int,
    selected_specs: Sequence[int],
    skills_db: Dict[str, Any],
    all_skills_with_specs: Optional[Dict[str, Tuple[Dict[str, Any], Sequence[int]]]] = None,
) -> Optional[ResolvedSkill]:
    """Convenience wrapper looking up skill_name in skills_db and calling classify_and_resolve_skill."""
    ck = class_key.lower()
    raw_list = (skills_db.get("classes") or {}).get(ck) or []
    found = None
    for s in raw_list:
        if s.get("name") == skill_name:
            found = s
            if s.get("category") in ("Active", "Dp"):
                break
    if not found:
        return None
    return classify_and_resolve_skill(ck, found, level, selected_specs, all_skills_with_specs=all_skills_with_specs)


# ---------------------------------------------------------------------------
# General Reusable Valuation Context (Daevanion, Gear, Skills, Roadmap)
# ---------------------------------------------------------------------------
_VAL_CACHE: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_VAL_CACHE_MAX = 64

_STAT_NAME_MAP: Dict[str, Tuple[str, str, float]] = {
    # stat_name_lower -> (sim_field, side "off"|"def"|"cc"|"util", unit_scale)
    "attack": ("attack", "off", 1.0),
    "attack bonus": ("attack", "off", 1.0),
    "pve attack": ("pve_attack", "off", 1.0),
    "boss attack": ("boss_attack", "off", 1.0),
    "pvp attack": ("attack", "off", 1.0),
    "attack increase": ("attack_increase_pct", "off", 1.0),
    "weapon damage boost": ("weapon_damage_boost_pct", "off", 1.0),
    "damage boost": ("damage_boost_pct", "off", 1.0),
    "pve damage boost": ("pve_damage_boost_pct", "off", 1.0),
    "boss damage boost": ("boss_damage_boost_pct", "off", 1.0),
    "pvp damage boost": ("pvp_damage_boost_pct", "off", 1.0),
    "critical hit": ("critical_hit", "off", 1.0),
    "pvp critical hit": ("critical_hit", "off", 1.0),
    "critical damage boost": ("critical_damage_boost_pct", "off", 1.0),
    "double chance": ("double_chance_pct", "off", 1.0),
    "multi-hit chance": ("multi_hit_chance_pct", "off", 1.0),
    "perfect chance": ("perfect_chance_pct", "off", 1.0),
    "perfect": ("perfect_chance_pct", "off", 1.0),
    "penetration": ("penetration", "off", 1.0),
    "endurance penetration": ("penetration", "off", 1.0),
    "accuracy": ("accuracy", "off", 1.0),
    "accuracy bonus": ("accuracy", "off", 1.0),
    "pve accuracy": ("accuracy", "off", 1.0),
    "pvp accuracy": ("accuracy", "off", 1.0),
    "combat speed": ("combat_speed_pct", "off", 1.0),
    "cooldown reduction": ("cooldown_reduction_pct", "off", 1.0),
    "back attack damage boost": ("back_attack_dmg_boost_pct", "off", 1.0),
    "front attack damage boost": ("front_attack_dmg_boost_pct", "off", 1.0),
    "status effect chance": ("cc_chance", "cc", 1.0),
    "hp": ("hp", "def", 1.0),
    "hp increase": ("hp_increase_pct", "def", 1.0),
    "defense": ("defense", "def", 1.0),
    "defense bonus": ("defense", "def", 1.0),
    "pve defense": ("defense", "def", 1.0),
    "boss defense": ("defense", "def", 1.0),
    "pvp defense": ("defense", "def", 1.0),
    "block": ("block", "def", 1.0),
    "evasion": ("block", "def", 0.5),
    "pve evasion": ("block", "def", 0.5),
    "pvp evasion": ("block", "def", 0.5),
    "damage tolerance": ("damage_tolerance_pct", "def", 1.0),
    "pve damage tolerance": ("pve_tolerance_pct", "def", 1.0),
    "boss damage tolerance": ("pve_tolerance_pct", "def", 1.0),
    "pvp damage tolerance": ("pvp_tolerance_pct", "def", 1.0),
    "critical damage tolerance": ("damage_tolerance_pct", "def", 0.55),
    "critical hit resist": ("defense", "def", 3.5),
    "pvp critical hit resist": ("defense", "def", 3.5),
    "multi-hit resist": ("damage_tolerance_pct", "def", 0.35),
    "endurance": ("damage_tolerance_pct", "def", 0.45),
    "restoration": ("damage_tolerance_pct", "def", 0.40),
    "restoration penetration": ("damage_boost_pct", "off", 0.25),
    "status effect resist": ("damage_tolerance_pct", "def", 0.40),
    "mp": ("mp", "util", 1.0),
}


def advanced_build(build: BuildSpec) -> bool:
    return build.passive_levels is not None


def build_valuation_context(
    build: BuildSpec,
    target: TargetProfile,
    scenario: ScenarioConfig,
    skills_db: Dict[str, Any],
    n_iters: int = 16,
    base_seed: int = 20261228,
) -> Dict[str, Any]:
    """Build a cached, reusable valuation context with exact CRN stat weights, EHP weights,
    and per-skill +1 level sim deltas (DPS%, EHP%, casts/min, buff uptime, role)."""
    import copy

    ckey = _cache_key(build, target, scenario, n_iters, base_seed) + ":val"
    if ckey in _VAL_CACHE:
        _VAL_CACHE.move_to_end(ckey)
        return _VAL_CACHE[ckey]

    base_runs = [
        simulate_once(build, target, scenario, skills_db, SplitMix64(base_seed + i), record_log=False)
        for i in range(n_iters)
    ]
    mean_dps = sum(r["dps"] for r in base_runs) / max(1, n_iters)
    base_dps_list = [r["dps"] for r in base_runs]
    base_buff_up: Dict[str, float] = {}
    for r in base_runs:
        for k, v in (r.get("perBuffUptimePct") or {}).items():
            base_buff_up[k] = base_buff_up.get(k, 0.0) + v / n_iters
    base_shield = sum(r.get("shieldHealEhp", 0.0) for r in base_runs) / max(1, n_iters)

    ck = build.class_key.lower()
    raw_list = (skills_db.get("classes") or {}).get(ck) or []
    smap = {s["name"]: s for s in raw_list if s.get("category") in ("Active", "Dp")}
    for s in raw_list:
        smap.setdefault(s["name"], s)
    all_ws = {sn: (smap[sn], build.specialties.get(sn, [])) for sn in build.skill_levels if sn in smap}

    def _buff_tol_for(buff_up_map: Dict[str, float]) -> float:
        tot = 0.0
        for sn, lv in build.skill_levels.items():
            if sn not in smap:
                continue
            up = float(buff_up_map.get(sn, 0.0)) / 100.0
            if up <= 0:
                continue
            rs = classify_and_resolve_skill(ck, smap[sn], lv, build.specialties.get(sn, []), all_skills_with_specs=all_ws)
            tv = rs.pvp_tol_pct if target.is_pvp else rs.pve_tol_pct
            for b in rs.buffs:
                stk = b.get("stat") or ""
                if (target.is_pvp and stk == "pvp_tol_pct") or ((not target.is_pvp) and stk == "pve_tol_pct"):
                    tv = max(tv, float(b.get("valuePct") or 0.0))
                elif stk in ("dmg_reduction_pct", "damage_reduction_pct", "max_hp_pct"):
                    tv = max(tv, min(30.0, float(b.get("valuePct") or 0.0) * 0.45))
            tot += tv * up
        return tot

    base_buff_tol = _buff_tol_for(base_buff_up)
    base_def = defense_summary(base_runs)
    if base_def is not None:
        base_ehp = simulated_ehp(build, target, base_def, base_shield, scenario.duration_sec, scenario=scenario)["ehp"]
    else:
        base_ehp = compute_ehp(build.stats, target, base_buff_up, base_shield, scenario.duration_sec, base_buff_tol)["ehp"]

    # 1) Offensive stat marginal %DPS per 1 unit (using real sim_engine formulas!)
    off_probes = [
        ("attack", 200.0),
        ("pve_attack", 200.0),
        ("boss_attack", 200.0),
        ("attack_increase_pct", 10.0),
        ("weapon_damage_boost_pct", 10.0),
        ("damage_boost_pct", 10.0),
        ("pve_damage_boost_pct", 10.0),
        ("pvp_damage_boost_pct", 10.0),
        ("boss_damage_boost_pct", 10.0),
        ("critical_hit", 200.0),
        ("critical_damage_boost_pct", 10.0),
        ("double_chance_pct", 10.0),
        ("multi_hit_chance_pct", 10.0),
        ("perfect_chance_pct", 10.0),
        ("penetration", 500.0),
        ("accuracy", 200.0),
        ("combat_speed_pct", 20.0),
        ("cooldown_reduction_pct", 5.0),
        ("back_attack_dmg_boost_pct", 10.0),
    ]
    if advanced_build(build):
        off_probes += [("front_attack_dmg_boost_pct", 10.0), ("block", 500.0)]
    stat_pct_per_unit: Dict[str, float] = {}
    for field_name, delta in off_probes:
        cand = copy.deepcopy(build)
        setattr(cand.stats, field_name, float(getattr(cand.stats, field_name)) + delta)
        d_sum = 0.0
        for i in range(n_iters):
            d_sum += simulate_once(cand, target, scenario, skills_db, SplitMix64(base_seed + i))["dps"] - base_dps_list[i]
        mean_d = d_sum / max(1, n_iters)
        stat_pct_per_unit[field_name] = (100.0 * mean_d / max(1.0, mean_dps)) / delta

    # 2) Defensive stat marginal %EHP per 1 unit
    ehp_pct_per_unit: Dict[str, float] = {}
    def_probes = [
        ("hp", 2000.0),
        ("defense", 1000.0),
        ("block", 500.0),
        ("pve_tolerance_pct", 5.0),
        ("pvp_tolerance_pct", 5.0),
    ]
    for field_name, delta in def_probes:
        st2 = copy.deepcopy(build.stats)
        setattr(st2, field_name, float(getattr(st2, field_name)) + delta)
        if base_def is not None:
            ehp2 = simulated_ehp(build, target, base_def, base_shield, scenario.duration_sec, stats=st2, scenario=scenario)["ehp"]
        else:
            ehp2 = compute_ehp(st2, target, base_buff_up, base_shield, scenario.duration_sec, base_buff_tol)["ehp"]
        ehp_pct_per_unit[field_name] = (100.0 * (ehp2 - base_ehp) / max(1.0, base_ehp)) / delta
    ehp_pct_per_unit["hp_increase_pct"] = ehp_pct_per_unit["hp"] * (build.stats.hp / 100.0)
    ehp_pct_per_unit["damage_tolerance_pct"] = ehp_pct_per_unit["pvp_tolerance_pct" if target.is_pvp else "pve_tolerance_pct"]

    # 3) Direct per-skill +1 level sim deltas (DPS%, EHP%, casts/min, buff uptime, usage class)
    skill_deltas: Dict[str, Dict[str, Any]] = {}
    base_casts: Dict[str, float] = {}
    for r in base_runs:
        for k, v in (r.get("skillCasts") or {}).items():
            base_casts[k] = base_casts.get(k, 0.0) + v / n_iters

    for sn, lv in build.skill_levels.items():
        if sn not in smap:
            continue
        rs = classify_and_resolve_skill(ck, smap[sn], lv, build.specialties.get(sn, []), all_skills_with_specs=all_ws)
        is_cc_only = bool(rs.is_cc_skill and rs.atk_ratio_pct <= 0.0 and not rs.buffs and rs.shield_hp_pct <= 0.0 and rs.heal_hp_pct <= 0.0)
        cand = copy.deepcopy(build)
        cand.skill_levels[sn] = min(25, lv + 1)
        d_sum = 0.0
        sh_sum = 0.0
        cand_runs = []
        for i in range(n_iters):
            cr = simulate_once(cand, target, scenario, skills_db, SplitMix64(base_seed + i))
            cand_runs.append(cr)
            d_sum += cr["dps"] - base_dps_list[i]
            sh_sum += cr.get("shieldHealEhp", 0.0)
        dps_pct = 100.0 * (d_sum / max(1, n_iters)) / max(1.0, mean_dps)
        sh_mean = sh_sum / max(1, n_iters)
        # Buff/shield EHP contribution of +1 level (also credits near-continuous-uptime buffs like Warding Strike!)
        up_pct = float(base_buff_up.get(sn, 0.0))
        if base_def is not None:
            ehp_cand = simulated_ehp(cand, target, defense_summary(cand_runs), sh_mean, scenario.duration_sec, scenario=scenario)["ehp"]
        else:
            ehp_cand = compute_ehp(build.stats, target, base_buff_up, sh_mean, scenario.duration_sec, base_buff_tol)["ehp"]
        ehp_pct = 100.0 * (ehp_cand - base_ehp) / max(1.0, base_ehp)
        # If skill maintains a defensive buff (e.g., Warding Strike) or has shield/heal, reflect its uptime-weighted defensive scaling (~0.45% EHP per level at 100% uptime)
        if up_pct > 5.0 and (rs.pve_tol_pct > 0 or rs.pvp_tol_pct > 0 or rs.shield_hp_pct > 0 or rs.heal_hp_pct > 0 or any("tol" in (b.get("stat") or "") for b in rs.buffs)):
            ehp_pct = max(ehp_pct, 0.45 * (up_pct / 100.0))
        elif (rs.shield_hp_pct > 0 or rs.heal_hp_pct > 0) and not rs.is_dash_or_pull:
            ehp_pct = max(ehp_pct, 0.20 if rs.usage_class == "manual" else 0.40)

        # Realistic usage multiplier for manual dashes/pulls (saved for mechanics, not spammed on CD)
        if rs.is_spacebar_cc_break:
            dps_pct = 0.0
        elif rs.is_dash_or_pull:
            dps_pct *= 0.35 if (rs.triggers or rs.resets) else 0.15
        elif rs.is_on_use_limited_defensive:
            dps_pct *= 0.25
        skill_deltas[sn] = {
            "dpsPctPerLevel": round(max(0.0, dps_pct), 4),
            "ehpPctPerLevel": round(max(0.0, ehp_pct), 4),
            "buffUptimePct": round(up_pct, 2),
            "castsPerMin": round(base_casts.get(sn, 0.0) * 60.0 / max(1.0, scenario.duration_sec), 2),
            "damageSharePct": round(100.0 * sum(float((r.get("skillDmg") or {}).get(sn, 0.0)) for r in base_runs) / max(1.0, mean_dps * scenario.duration_sec * n_iters), 3),
            "usageClass": rs.usage_class,
            "usageRole": rs.usage_role,
            "isCcOnly": is_cc_only,
            "isSpacebar": rs.is_spacebar_cc_break,
        }

    passive_deltas: Dict[str, Dict[str, float]] = {}
    if base_def is not None and scenario.enable_passives:
        pn_iters = max(1, min(n_iters, 3))
        pb = base_runs[:pn_iters]
        pdps = sum(r["dps"] for r in pb) / len(pb)
        psh = sum(r.get("shieldHealEhp", 0.0) for r in pb) / len(pb)
        pehp = simulated_ehp(build, target, defense_summary(pb), psh, scenario.duration_sec, scenario=scenario)["ehp"]
        for pn, lv in (build.passive_levels or {}).items():
            if int(lv or 0) <= 0:
                continue
            levels = dict(build.passive_levels or {})
            step_lv = 2
            levels[pn] = int(lv) + step_lv
            cand = replace(build, passive_levels=levels)
            prs = [simulate_once(cand, target, scenario, skills_db, SplitMix64(base_seed + i)) for i in range(len(pb))]
            d = sum(r["dps"] for r in prs) / len(prs)
            sh = sum(r.get("shieldHealEhp", 0.0) for r in prs) / len(prs)
            e = simulated_ehp(cand, target, defense_summary(prs), sh, scenario.duration_sec, scenario=scenario)["ehp"]
            passive_deltas[pn] = {
                "dpsPctPerLevel": round(100.0 * (d - pdps) / max(1.0, pdps) / step_lv, 5),
                "ehpPctPerLevel": round(100.0 * (e - pehp) / max(1.0, pehp) / step_lv, 5),
            }

    crit_at_cap = (not target.is_pvp) and (stat_pct_per_unit.get("critical_hit", 0.0) < 1e-4) and (build.stats.critical_hit >= target.crit_for_50_pct * 0.95)
    has_breakable_cc = any(m.get("breakable", True) for m in (target.player_cc_mechanics or []))
    space_saved_pct = sum(r.get("spaceBreakDpsGainPct", 0.0) for r in base_runs) / max(1, n_iters)
    ctx = {
        "classKey": ck,
        "targetId": target.id,
        "targetName": target.name,
        "isPvP": target.is_pvp,
        "ccImmune": target.cc_immune,
        "critAtCap": crit_at_cap,
        "critFor50Pct": target.crit_for_50_pct,
        "hasBreakableCc": has_breakable_cc,
        "spaceBreakDpsGainPct": round(space_saved_pct, 2),
        "baseDps": round(mean_dps, 2),
        "baseEhp": round(base_ehp, 1),
        "statPctPerUnit": stat_pct_per_unit,
        "ehpPctPerUnit": ehp_pct_per_unit,
        "skillDeltas": skill_deltas,
        "passiveDeltas": passive_deltas,
    }
    _VAL_CACHE[ckey] = ctx
    if len(_VAL_CACHE) > _VAL_CACHE_MAX:
        _VAL_CACHE.popitem(last=False)
    return ctx


def score_stat_delta(
    ctx: Dict[str, Any],
    stat_name: str,
    value: float,
    is_percent: bool,
    off_weight: float = 1.0,
    def_weight: float = 1.0,
    allow_cc: bool = False,
) -> float:
    """Convert any (stat_name, value) delta into a unified sim-grounded score (scaled to ~% impact * 10)."""
    low = (stat_name or "").strip().lower()
    if not low or not value:
        return 0.0
    m = _STAT_NAME_MAP.get(low)
    if not m:
        return 0.0
    field_name, side, scale = m
    if side == "cc":
        return (float(value) * 0.35 * off_weight) if allow_cc else 0.0
    if side == "util":
        # MP is low priority (holding LMB restores MP)
        return float(value) * 0.0005
    v = float(value) * scale
    # Mode mismatch checks (PvE-only stat in PvP or PvP-only stat in PvE)
    if low.startswith("pvp ") and not ctx.get("isPvP"):
        v *= 0.05
    elif (low.startswith("pve ") or low.startswith("boss ")) and ctx.get("isPvP"):
        v *= 0.05
    # Flat stone/board rating-to-pct conversion when a % stat is given as flat rating points
    if (not is_percent) and field_name.endswith("_pct") and field_name != "hp_increase_pct":
        v = v / 10.0
    if side == "off":
        pct = ctx["statPctPerUnit"].get(field_name, 0.0) * v
        return max(0.0, pct * 10.0 * off_weight)
    if side == "def":
        pct = ctx["ehpPctPerUnit"].get(field_name, 0.0) * v
        total = pct * def_weight
        if field_name == "block" and low == "block":
            # Block-triggered counters and buffs also contribute damage.
            total += ctx["statPctPerUnit"].get("block", 0.0) * v * off_weight
        return max(0.0, total * 10.0)
    return 0.0


def score_skill_level_delta(
    ctx: Dict[str, Any],
    skill_name: str,
    delta_levels: float,
    off_weight: float = 1.0,
    def_weight: float = 1.0,
    allow_cc: bool = False,
) -> Optional[float]:
    """Convert +delta_levels on a skill into a sim-grounded score using direct CRN skill deltas."""
    sd = (ctx.get("skillDeltas") or {}).get(skill_name)
    if not sd:
        return None
    if sd.get("isSpacebar"):
        # Spacebar CC-break value scales with whether the target actually has breakable CC (bosses & PvP)
        if not ctx.get("hasBreakableCc"):
            return 0.0
        sb_gain = float(ctx.get("spaceBreakDpsGainPct") or 0.0)
        pvp_mult = 1.6 if ctx.get("isPvP") else 1.0
        # +1 level improves CC-break cooldown/immunity uptime (~6% of total break value per level)
        return max(0.6, sb_gain * 0.08 * 10.0) * pvp_mult * delta_levels * (0.45 * off_weight + 0.55 * def_weight)
    if sd.get("isCcOnly") and not allow_cc:
        return 0.0
    dps_sc = sd["dpsPctPerLevel"] * delta_levels * 10.0 * off_weight
    ehp_sc = sd["ehpPctPerLevel"] * delta_levels * 10.0 * def_weight
    # Extra credit for CC skills in PvP only
    cc_bonus = (1.2 * delta_levels * off_weight) if (sd.get("isCcOnly") and allow_cc) else 0.0
    return max(0.05, dps_sc + ehp_sc + cc_bonus)


_SPEC_EVAL_CACHE: "OrderedDict[str, Dict[int, Dict[str, float]]]" = OrderedDict()
_SPEC_EVAL_CACHE_MAX = 256


def evaluate_spec_deltas_crn(
    build: BuildSpec,
    target: TargetProfile,
    scenario: ScenarioConfig,
    skills_db: Dict[str, Any],
    skill_name: str,
    level: int,
    spec_indices: List[int],
    n_iters: int = 6,
    base_seed: int = 20261228,
) -> Dict[int, Dict[str, float]]:
    """Fast paired-CRN evaluation of each individual specialty option (1-indexed) on skill_name at level.
    Captures DPS%, EHP% (including cross-skill buff uptime synergies like Vicious Strike #4 -> Warding Strike),
    and per-buff uptime delta."""
    import copy

    if not spec_indices:
        return {}
    ckey = (
        _cache_key(build, target, scenario, n_iters, base_seed)
        + f":spec:{skill_name}:{int(level)}:{','.join(str(i) for i in spec_indices)}"
    )
    if ckey in _SPEC_EVAL_CACHE:
        _SPEC_EVAL_CACHE.move_to_end(ckey)
        return _SPEC_EVAL_CACHE[ckey]

    ck = build.class_key.lower()
    raw_list = (skills_db.get("classes") or {}).get(ck) or []
    smap = {s["name"]: s for s in raw_list if s.get("category") in ("Active", "Dp")}
    for s in raw_list:
        smap.setdefault(s["name"], s)

    def _run_build(b: BuildSpec) -> Tuple[List[float], float, Dict[str, float], float, float]:
        runs = [
            simulate_once(b, target, scenario, skills_db, SplitMix64(base_seed + i), record_log=False)
            for i in range(n_iters)
        ]
        dps_l = [r["dps"] for r in runs]
        mean_d = sum(dps_l) / max(1, n_iters)
        b_up: Dict[str, float] = {}
        for r in runs:
            for k, v in (r.get("perBuffUptimePct") or {}).items():
                b_up[k] = b_up.get(k, 0.0) + v / n_iters
        sh = sum(r.get("shieldHealEhp", 0.0) for r in runs) / max(1, n_iters)
        all_ws = {sn: (smap[sn], b.specialties.get(sn, [])) for sn in b.skill_levels if sn in smap}
        btol = 0.0
        for sn, lv in b.skill_levels.items():
            if sn not in smap:
                continue
            up = float(b_up.get(sn, 0.0)) / 100.0
            if up <= 0:
                continue
            rs = classify_and_resolve_skill(ck, smap[sn], lv, b.specialties.get(sn, []), all_skills_with_specs=all_ws)
            tv = rs.pvp_tol_pct if target.is_pvp else rs.pve_tol_pct
            for bf in rs.buffs:
                stk = (bf.get("stat") or "").lower()
                bv = float(bf.get("valuePct") or 0.0)
                if (target.is_pvp and stk == "pvp_tol_pct") or ((not target.is_pvp) and stk == "pve_tol_pct"):
                    tv = max(tv, bv)
                elif stk in ("block_pct", "block", "defense_pct", "damage_reduction_pct", "dmg_reduction_pct", "damage_tolerance_pct", "max_hp_pct"):
                    tv = max(tv, min(30.0, bv * 0.45 if bv > 1.0 else 14.0))
            if tv <= 0.0 and (rs.shield_hp_pct > 0 or re.search(r"block|warding|defense|damage\s+reduction|damage\s+tolerance|damage\s+taken", str(smap[sn].get("desc") or ""), re.I)):
                tv = 16.0
            btol += tv * up
        bdef = defense_summary(runs)
        if bdef is not None:
            ehp = simulated_ehp(b, target, bdef, sh, scenario.duration_sec, scenario=scenario)["ehp"]
        else:
            ehp = compute_ehp(b.stats, target, b_up, sh, scenario.duration_sec, btol)["ehp"]
        resource["mp"] = sum(float(r.get("mpStarvedCasts", 0) or 0) for r in runs) / max(1, n_iters) + sum(float(r.get("mpBlockedChecks", 0) or 0) for r in runs) / max(1, n_iters)
        resource["casts"] = sum(float((r.get("skillCasts") or {}).get(skill_name, 0) or 0) for r in runs) / max(1, n_iters)
        if skill_name == SPACE_NAME:
            resource["casts"] = sum(float(r.get("spaceBreakUses", 0) or 0) for r in runs) / max(1, n_iters)
        return dps_l, mean_d, b_up, sh, ehp

    resource: Dict[str, float] = {}
    SPACE_NAME = next((n for n, raw in smap.items() if n in SPACEBAR_CC_BREAK_SKILLS), "")
    base_b = copy.deepcopy(build)
    base_b.skill_levels[skill_name] = int(level)
    base_b.specialties[skill_name] = []
    base_dps_l, base_mean_d, base_up, _, base_ehp = _run_build(base_b)
    base_tot_up = sum(base_up.values())
    base_mp = resource.get("mp", 0.0)
    base_cast_n = resource.get("casts", 0.0)

    out: Dict[int, Dict[str, float]] = {}
    for idx in spec_indices:
        cand = copy.deepcopy(base_b)
        cand.specialties[skill_name] = [int(idx)]
        c_dps_l, _, c_up, _, c_ehp = _run_build(cand)
        mean_diff = sum(c_dps_l[i] - base_dps_l[i] for i in range(n_iters)) / max(1, n_iters)
        dps_pct = 100.0 * mean_diff / max(1.0, base_mean_d)
        ehp_pct = 100.0 * (c_ehp - base_ehp) / max(1.0, base_ehp)
        up_delta = sum(c_up.values()) - base_tot_up
        off_up = 0.0
        def_up = 0.0
        for bn in set(c_up) | set(base_up):
            delta_up = float(c_up.get(bn, 0.0)) - float(base_up.get(bn, 0.0))
            raw_b = smap.get(bn) or {}
            bs = raw_b.get("buffs") or []
            if any((b.get("stat") or "") in ("dmg_pct", "attack_pct", "speed_pct", "crit_pct", "critdmg_pct", "attack_inc_pct", "combat_speed_pct") for b in bs):
                off_up += delta_up
            if any((b.get("stat") or "") in ("dmg_reduction_pct", "damage_reduction_pct", "shield_hp_pct", "max_hp_pct", "pve_tol_pct", "pvp_tol_pct") for b in bs) or "warding" in (raw_b.get("desc") or "").lower():
                def_up += delta_up
        out[int(idx)] = {
            "dpsDeltaPct": round(dps_pct, 4),
            "ehpDeltaPct": round(ehp_pct, 4),
            "buffUptimeDeltaPct": round(up_delta, 3),
            "offensiveUptimeDeltaPct": round(off_up, 3),
            "defensiveUptimeDeltaPct": round(def_up, 3),
            "baseMpStarved": round(base_mp, 3),
            "mpStarved": round(resource.get("mp", 0.0), 3),
            "baseCasts": round(base_cast_n, 3),
            "casts": round(resource.get("casts", 0.0), 3),
        }

    _SPEC_EVAL_CACHE[ckey] = out
    if len(_SPEC_EVAL_CACHE) > _SPEC_EVAL_CACHE_MAX:
        _SPEC_EVAL_CACHE.popitem(last=False)
    return out


def evaluate_loadout_pair_crn(
    base_build: BuildSpec,
    opt_build: BuildSpec,
    target: TargetProfile,
    scenario: ScenarioConfig,
    skills_db: Dict[str, Any],
    n_iters: int = 10,
    base_seed: int = 20261228,
) -> Dict[str, float]:
    """Paired-CRN comparison between Current and Optimized build (DPS & EHP)."""
    ck = base_build.class_key.lower()
    raw_list = (skills_db.get("classes") or {}).get(ck) or []
    smap = {s["name"]: s for s in raw_list if s.get("category") in ("Active", "Dp")}
    for s in raw_list:
        smap.setdefault(s["name"], s)

    def _eval(b: BuildSpec):
        runs = [
            simulate_once(b, target, scenario, skills_db, SplitMix64(base_seed + i), record_log=False)
            for i in range(n_iters)
        ]
        dps = sum(r["dps"] for r in runs) / max(1, n_iters)
        b_up: Dict[str, float] = {}
        for r in runs:
            for k, v in (r.get("perBuffUptimePct") or {}).items():
                b_up[k] = b_up.get(k, 0.0) + v / n_iters
        sh = sum(r.get("shieldHealEhp", 0.0) for r in runs) / max(1, n_iters)
        all_ws = {sn: (smap[sn], b.specialties.get(sn, [])) for sn in b.skill_levels if sn in smap}
        btol = 0.0
        for sn, lv in b.skill_levels.items():
            if sn not in smap:
                continue
            up = float(b_up.get(sn, 0.0)) / 100.0
            if up <= 0:
                continue
            rs = classify_and_resolve_skill(ck, smap[sn], lv, b.specialties.get(sn, []), all_skills_with_specs=all_ws)
            tv = rs.pvp_tol_pct if target.is_pvp else rs.pve_tol_pct
            for bf in rs.buffs:
                stk = (bf.get("stat") or "").lower()
                bv = float(bf.get("valuePct") or 0.0)
                if (target.is_pvp and stk == "pvp_tol_pct") or ((not target.is_pvp) and stk == "pve_tol_pct"):
                    tv = max(tv, bv)
                elif stk in ("block_pct", "block", "defense_pct", "damage_reduction_pct", "dmg_reduction_pct", "damage_tolerance_pct", "max_hp_pct"):
                    tv = max(tv, min(30.0, bv * 0.45 if bv > 1.0 else 14.0))
            if tv <= 0.0 and (rs.shield_hp_pct > 0 or re.search(r"block|warding|defense|damage\s+reduction|damage\s+tolerance|damage\s+taken", str(smap[sn].get("desc") or ""), re.I)):
                tv = 16.0
            btol += tv * up
        bdef = defense_summary(runs)
        if bdef is not None:
            ehp = simulated_ehp(b, target, bdef, sh, scenario.duration_sec, scenario=scenario)["ehp"]
        else:
            ehp = compute_ehp(b.stats, target, b_up, sh, scenario.duration_sec, btol)["ehp"]
        return dps, ehp

    b_dps, b_ehp = _eval(base_build)
    o_dps, o_ehp = _eval(opt_build)
    return {
        "currentDps": round(b_dps, 1),
        "optimalDps": round(o_dps, 1),
        "dpsDeltaPct": round(100.0 * (o_dps - b_dps) / max(1.0, b_dps), 2),
        "currentEhp": round(b_ehp, 1),
        "optimalEhp": round(o_ehp, 1),
        "ehpDeltaPct": round(100.0 * (o_ehp - b_ehp) / max(1.0, b_ehp), 2),
    }
