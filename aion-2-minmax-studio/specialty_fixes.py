"""Raw-stat specialty parser & override layer for Aion 2 Build Simulator.

Fixes the 75+ mis-encoded `dmg_pct` entries in data/skills_db.json without modifying
the existing file (so beta.12 and aion2_minmax.py remain untouched).

Every specialty is normalized into explicit raw combat modifiers:
- skill-local stat mods (multi_hit_pct, crit_chance_pct, dmg_pct, back_attack_dmg_pct,
  conditional_cc_dmg_pct, charge_bonus_pct)
- self buffs / target debuffs with real durations
- defensive / tolerance mods (pve_tol_pct, pvp_tol_pct, shield_hp_pct, heal_hp_pct, block_flat)
- cooldown & proc mechanics (self_cdr_sec, cross_skill_cdr, reset_skill, extra_charges,
  duration_add_sec, adds_chain_stage)
- movement / CC flags (becomes_dash, is_pull, is_cc)
"""

from __future__ import annotations

import copy
import re
from functools import lru_cache
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass(slots=True)
class ParsedSpecialty:
    """Structured raw-stat representation of a single skill specialty option."""

    index: int
    level: int
    text: str
    # Skill-local offensive modifiers (applied only to this skill's hits)
    skill_dmg_pct: float = 0.0
    skill_multi_hit_pct: float = 0.0
    skill_crit_pct: float = 0.0
    back_attack_dmg_pct: float = 0.0
    conditional_cc_dmg_pct: float = 0.0  # Only active if target is CC-able or Staggered
    charge_bonus_pct: float = 0.0
    # Timed self-buffs granted on use/hit: list of (stat_key, value, duration_sec)
    self_buffs: List[Tuple[str, float, float]] = field(default_factory=list)
    # Timed target debuffs granted on hit: list of (stat_key, value, duration_sec)
    target_debuffs: List[Tuple[str, float, float]] = field(default_factory=list)
    # Defensive / sustain (NEVER counted as offensive dmg_pct)
    pve_tol_pct: float = 0.0
    pvp_tol_pct: float = 0.0
    shield_hp_pct: float = 0.0
    heal_hp_pct: float = 0.0
    block_flat: float = 0.0
    mp_restore_flat: float = 0.0
    mp_restore_pct: float = 0.0
    # Cooldown / chain / proc mechanics
    self_cdr_sec: float = 0.0
    remove_cooldown: bool = False
    cross_skill_cdr: List[Tuple[str, float]] = field(default_factory=list)  # (target_skill, seconds)
    reset_skills: List[str] = field(default_factory=list)
    reset_self_on_kill: bool = False
    extra_charges: int = 0
    duration_add_sec: float = 0.0
    adds_chain_stage: Optional[str] = None
    # Behavioral / classification flags
    becomes_dash: bool = False
    is_pull: bool = False
    is_cc: bool = False
    cc_type: Optional[str] = None
    cc_chance_pct: float = 0.0
    cc_duration_sec: float = 0.0
    # Audit flag: true if this specialty overrode a broken dmg_pct in skills_db.json
    fixed_misencoded_dmg_pct: bool = False
    cc_immune_dmg_pct: float = 0.0
    single_target_dmg_pct: float = 0.0
    guaranteed_crit: bool = False
    ignore_parry: bool = False
    mp_cost_mult: float = 1.0
    self_speed_pct: float = 0.0
    double_pct: float = 0.0
    perfect_pct: float = 0.0
    extra_targets: int = 0
    cooldown_pct: float = 0.0
    cast_time_red: float = 0.0
    trigger_skills: List[Tuple[str, float]] = field(default_factory=list)
    reset_chances: List[Tuple[str, float]] = field(default_factory=list)
    amplify: List[Tuple[str, float]] = field(default_factory=list)


_RE_NUM = r"(\d+(?:\.\d+)?)"


def _extract_dur(txt: str, default: float = 5.0) -> float:
    m = re.search(r"for\s+" + _RE_NUM + r"\s*s\b", txt, re.I)
    if m:
        return float(m.group(1))
    return default


def _parse_specialty_base(sp: Dict[str, Any], index: int, skill_default_dur: float = 10.0) -> ParsedSpecialty:
    """Parse one raw specialty dict from skills_db.json into exact raw modifiers."""
    txt = (sp.get("text") or "").strip()
    tl = txt.lower()
    eff = sp.get("effect") or {}
    eff_type = eff.get("type") or ""
    eff_val = float(eff.get("value") or 0.0)

    out = ParsedSpecialty(index=index, level=int(sp.get("level") or 8), text=txt)
    was_dmg_pct = eff_type == "dmg_pct"

    # 1. Multi-Hit Chance (fixes the bogus dmg_pct: 32.5 / 6.5 baking!)
    m = re.search(r"\+\s*" + _RE_NUM + r"%\s*multi-hit\s*chance", tl)
    if m:
        val = float(m.group(1))
        if "for duration" in tl or "for the duration" in tl:
            out.self_buffs.append(("multi_hit_pct", val, skill_default_dur))
        else:
            out.skill_multi_hit_pct += val
        if was_dmg_pct:
            out.fixed_misencoded_dmg_pct = True
        return out
    if "multi-hit on hit" in tl:
        out.skill_multi_hit_pct += 50.0
        if was_dmg_pct:
            out.fixed_misencoded_dmg_pct = True
        return out

    # 2. Tolerance REDUCTION on target (debuff, e.g. Cleric Chain of Torment)
    if "tolerance reduction" in tl or "damage tolerance reduction" in tl:
        m_pve = re.search(r"\+?\s*" + _RE_NUM + r"%\s*pve\s*damage\s*tolerance\s*reduction", tl)
        m_pvp = re.search(r"\+?\s*" + _RE_NUM + r"%\s*pvp\s*damage\s*tolerance\s*reduction", tl)
        dur = _extract_dur(tl, skill_default_dur)
        if m_pve:
            out.target_debuffs.append(("pve_tol_down_pct", float(m_pve.group(1)), dur))
        if m_pvp:
            out.target_debuffs.append(("pvp_tol_down_pct", float(m_pvp.group(1)), dur))
        if was_dmg_pct:
            out.fixed_misencoded_dmg_pct = True
        return out

    # 3. Defensive Tolerance INCREASE (fixes Defiance, Second Skin, Warding Strike, Steel Barrier, etc.)
    if "damage tolerance" in tl:
        m_pve = re.search(r"\+?\s*" + _RE_NUM + r"%\s*pve\s*damage\s*tolerance", tl)
        m_pvp = re.search(r"\+?\s*" + _RE_NUM + r"%\s*pvp\s*damage\s*tolerance", tl)
        if m_pve:
            out.pve_tol_pct += float(m_pve.group(1))
        if m_pvp:
            out.pvp_tol_pct += float(m_pvp.group(1))
        # Spiritmaster Enhance: Spirit's Benediction has BOTH Damage Boost and Damage Tolerance
        m_both = re.search(r"\+?\s*" + _RE_NUM + r"%\s*pve\s*damage\s*boost\s*and\s*damage\s*tolerance", tl)
        if m_both:
            v = float(m_both.group(1))
            out.self_buffs.append(("pve_dmg_boost_pct", v, skill_default_dur))
            out.pve_tol_pct += v
        m_both_pvp = re.search(r"\+?\s*" + _RE_NUM + r"%\s*pvp\s*damage\s*boost\s*and\s*damage\s*tolerance", tl)
        if m_both_pvp:
            v = float(m_both_pvp.group(1))
            out.self_buffs.append(("pvp_dmg_boost_pct", v, skill_default_dur))
            out.pvp_tol_pct += v
        if was_dmg_pct:
            out.fixed_misencoded_dmg_pct = True
        return out

    # 4. Attack reduction debuff on enemy (e.g., Taunt Shrink, Rage Burst) -> defensive, not DPS!
    if "attack reduction" in tl:
        m = re.search(_RE_NUM + r"%", tl)
        if m:
            out.target_debuffs.append(("enemy_atk_down_pct", float(m.group(1)), _extract_dur(tl, skill_default_dur)))
        if was_dmg_pct:
            out.fixed_misencoded_dmg_pct = True
        return out

    # 5. Back Attack conditional damage
    if "back attack" in tl:
        m = re.search(r"\+?\s*" + _RE_NUM + r"%", tl)
        if m:
            val = float(m.group(1))
            if "for " in tl and "s" in tl:
                out.self_buffs.append(("back_attack_dmg_pct", val, _extract_dur(tl, 5.0)))
            else:
                out.back_attack_dmg_pct += val
        if was_dmg_pct:
            out.fixed_misencoded_dmg_pct = True
        return out

    # 6. Conditional damage vs Impact-type status (CC-gated!)
    if "impact-type status" in tl or "incapacitated" in tl or "stunned" in tl or "knocked down" in tl:
        if "moves to the target" in tl:
            out.becomes_dash = True
            return out
        m = re.search(r"\+?\s*" + _RE_NUM + r"%", tl)
        out.conditional_cc_dmg_pct += float(m.group(1)) if m else (eff_val if eff_val > 0 else 15.0)
        if was_dmg_pct:
            out.fixed_misencoded_dmg_pct = True
        return out

    # 7. Critical Damage Boost self-buff (e.g., Assassin Shadowstrike, Fire Spirit)
    if "critical damage boost" in tl or "critical hit damage" in tl:
        m = re.search(r"\+?\s*" + _RE_NUM + r"%", tl)
        if m:
            val = float(m.group(1))
            out.self_buffs.append(("crit_dmg_boost_pct", val, _extract_dur(tl, skill_default_dur)))
        if was_dmg_pct:
            out.fixed_misencoded_dmg_pct = True
        return out

    # 8. Timed Attack % self-buff (e.g., "+20% Attack for 5s on hit", "+15% additional Attack")
    if re.search(r"\+?\s*" + _RE_NUM + r"%\s*(?:additional\s+|caster'?s?\s+|\w+\s+spirit\s+)?attack\b", tl):
        m = re.search(r"\+?\s*" + _RE_NUM + r"%", tl)
        if m:
            val = float(m.group(1))
            out.self_buffs.append(("attack_inc_pct", val, _extract_dur(tl, skill_default_dur)))
        if was_dmg_pct:
            out.fixed_misencoded_dmg_pct = True
        return out

    # 9. Charge skill conversion ("Changes to Charge Skill, dealing up to 200% more damage")
    if "changes to charge skill" in tl:
        m = re.search(r"up to\s+" + _RE_NUM + r"%\s+more", tl)
        if m:
            out.charge_bonus_pct = float(m.group(1))
        return out

    # 10. Cross-skill cooldown reduction (e.g., "-1s [Warding Strike] cooldown on hit")
    m_xcd = re.search(r"-\s*" + _RE_NUM + r"s\s*\[([^\]]+)\]\s*cooldown", txt, re.I)
    if m_xcd:
        out.cross_skill_cdr.append((m_xcd.group(2).strip(), float(m_xcd.group(1))))
        return out

    # 11. Self cooldown reduction ("-5s cooldown" or "Removes [...] cooldown")
    if "removes" in tl and "cooldown" in tl:
        out.remove_cooldown = True
        return out
    m_scd = re.search(r"-\s*" + _RE_NUM + r"s\s*(?:\[[^\]]+\]\s*)?cooldown", txt, re.I)
    if m_scd:
        out.self_cdr_sec = float(m_scd.group(1))
        return out

    # 12. Cooldown resets
    m_rst = re.search(r"resets\s*\[([^\]]+)\]\s*cooldown", txt, re.I)
    if m_rst:
        out.reset_skills.append(m_rst.group(1).strip())
        return out
    if "resets cooldown on defeating" in tl or "resets cooldown on kill" in tl:
        out.reset_self_on_kill = True
        return out

    # 13. Adds Chain Skill stage ("Adds [Threatening Blow] Chain Skill")
    m_chn = re.search(r"adds\s*\[([^\]]+)\]\s*chain\s*skill", txt, re.I)
    if m_chn:
        out.adds_chain_stage = m_chn.group(1).strip()
        return out

    # 14. CC specs (Stun / Knockdown / Root / Pull — zero value vs CC-immune bosses outside Stagger)
    if any(w in tl for w in ("stun", "knockdown", "root", "knockback", "sleep", "fear", "silence")):
        out.is_cc = True
        for w in ("stun", "knockdown", "root", "knockback", "sleep", "fear", "silence"):
            if w in tl:
                out.cc_type = w
                break
        m_ch = re.search(_RE_NUM + r"%\s*chance", tl)
        if m_ch:
            out.cc_chance_pct = float(m_ch.group(1))
        out.cc_duration_sec = _extract_dur(tl, 2.0)
        return out
    if "pull" in tl:
        out.is_pull = True
        out.is_cc = True
        out.cc_type = "pull"
        return out

    # 15. Shield / Heal / Block / MP restore / Duration / Extra Use / Crit
    m_sh = re.search(_RE_NUM + r"%\s*max\s*hp\s*(?:protective\s*)?shield", tl)
    if m_sh:
        out.shield_hp_pct = float(m_sh.group(1))
        return out
    m_blk = re.search(r"\+\s*" + _RE_NUM + r"\s*block", tl)
    if m_blk:
        out.block_flat = float(m_blk.group(1))
        return out
    m_hp = re.search(r"absorbs\s*" + _RE_NUM + r"%\s*hp", tl)
    if m_hp:
        out.heal_hp_pct = float(m_hp.group(1))
        return out
    m_mp_pct = re.search(r"\+\s*" + _RE_NUM + r"%\s*mp\s*restored", tl)
    if m_mp_pct:
        out.mp_restore_pct = float(m_mp_pct.group(1))
        return out
    m_mp_flat = re.search(r"restores\s*" + _RE_NUM + r"\s*mp", tl)
    if m_mp_flat:
        out.mp_restore_flat = float(m_mp_flat.group(1))
        return out
    if eff_type == "crit_pct":
        out.skill_crit_pct += eff_val
        return out
    if eff_type == "extra_use":
        out.extra_charges += max(1, int(round(eff_val)))
        return out
    if eff_type == "duration_up":
        out.duration_add_sec += eff_val
        return out

    # 16. Genuine direct skill damage % (e.g., "+15% damage", "+20% [Skill] damage")
    if eff_type == "dmg_pct" and eff_val > 0:
        if "attacking speed" in tl:
            out.self_buffs.append(("combat_speed_pct", eff_val, skill_default_dur))
            out.fixed_misencoded_dmg_pct = True
        else:
            out.skill_dmg_pct += eff_val
    return out


def _parse_specialty_extended(sp: Dict[str, Any], index: int, skill_default_dur: float = 10.0) -> ParsedSpecialty:
    """Parse a Specialty and fill in common effects that the basic templates miss."""
    out = _parse_specialty_base(sp, index, skill_default_dur)
    txt = out.text
    tl = txt.lower()
    plain = re.sub(r"\[[^\]]*\]", " ", tl)
    dur = _extract_dur(tl, skill_default_dur)

    # Protection granted only to a summoned spirit does not protect or heal the caster.
    if (re.search(r"damage tolerance.*\bto (?:the )?(?:\w+ )?spirits?\b", plain)
            or re.search(r"restores?\b.*\bspirit'?s hp\b", plain)):
        out.pve_tol_pct = 0.0
        out.pvp_tol_pct = 0.0
        out.heal_hp_pct = 0.0
        out.shield_hp_pct = 0.0
        out.skill_dmg_pct = 0.0
        out.self_buffs = []
        return out

    absorb = re.match(r"^absorbs\s+" + _RE_NUM + r"%\s*hp", plain)
    if absorb:
        out.heal_hp_pct = float(absorb.group(1))
        out.conditional_cc_dmg_pct = 0.0
        out.skill_dmg_pct = 0.0
        out.cc_immune_dmg_pct = 0.0
        return out

    if "incapacitated immunity" in plain:
        m = re.search(r"\+?\s*" + _RE_NUM + r"%", plain)
        if m and "damage" in plain:
            out.cc_immune_dmg_pct = float(m.group(1))
            out.conditional_cc_dmg_pct = 0.0
        return out

    if "ignores block" in plain:
        out.ignore_parry = True
    if re.search(r"lands? as (?:a )?critical hit|^critical hit on hit$", plain.strip()):
        # Stance-dependent critical hits are applied by the simulator only during that stance.
        if not re.search(r"while in \[", tl):
            out.guaranteed_crit = True
    if "lands as multi-hit" in plain or "lands as a multi-hit" in plain:
        out.skill_multi_hit_pct = max(out.skill_multi_hit_pct, 50.0)
    if "during stealth" in plain and "critical hit on attack" in plain:
        out.guaranteed_crit = False

    m = re.search(r"-\s*" + _RE_NUM + r"%\s*mp\s*(?:consumed|cost)", plain)
    if m:
        out.mp_cost_mult = max(0.0, 1.0 - float(m.group(1)) / 100.0)
    if re.search(r"removes mp (?:cost|consumed)", plain):
        out.mp_cost_mult = 0.0

    m = re.search(r"-?\s*" + _RE_NUM + r"s\s*(?:all\s+)?mastery skill cooldowns", plain)
    if m:
        out.cross_skill_cdr.append(("*Mastery", float(m.group(1))))
    m = re.search(r"-\s*" + _RE_NUM + r"s\s*all skill cooldowns", plain)
    if m:
        out.cross_skill_cdr.append(("*All", float(m.group(1))))

    m = re.search(r"-\s*" + _RE_NUM + r"%\s*(?:\[[^\]]+\]\s*)?cooldown", tl)
    if m:
        bracket = re.search(r"\[([^\]]+)\]\s*cooldown", txt, re.I)
        if bracket:
            out.amplify.append((bracket.group(1).strip(), -float(m.group(1)) / 100.0))
        else:
            out.cooldown_pct += float(m.group(1))
    if plain.strip() == "remove cooldown":
        out.remove_cooldown = True

    m = re.search(r"(" + r"\d+(?:\.\d+)?" + r")%\s*chance to trigger\s*\[([^\]]+)\]", txt, re.I)
    if m:
        out.trigger_skills.append((m.group(2).strip(), float(m.group(1)) / 100.0))

    m = re.search(r"\breset\s+\[([^\]]+)\](?:\s+and\s+\[([^\]]+)\])?\s+cooldown", txt, re.I)
    if m:
        for g in m.groups():
            if g and g.strip() not in out.reset_skills:
                out.reset_skills.append(g.strip())

    m = re.match(r"^" + _RE_NUM + r"%\s*chance to reset (?:\[([^\]]+)\] )?cooldown", txt, re.I)
    if m:
        out.reset_skills = [r for r in out.reset_skills if r != (m.group(2) or "")]
        out.reset_chances.append((m.group(2) or "*Self", float(m.group(1)) / 100.0))
    elif plain.startswith("resets cooldown on landing a critical hit"):
        out.reset_chances.append(("*Self", 0.25))

    # Remaining patterns only apply when the base parser did not already model the effect.
    def has_effect():
        for k in out.__dataclass_fields__:
            if k in ("index", "level", "text", "fixed_misencoded_dmg_pct", "mp_cost_mult", "ignore_parry"):
                continue
            if getattr(out, k):
                return True
        return False

    if re.search(r"deals up to\s*" + _RE_NUM + r"%\s*more damage when less targets are hit", plain):
        m = re.search(_RE_NUM + r"%", plain)
        out.single_target_dmg_pct += float(m.group(1))
        return out

    # Apply duration bonuses even when the database encodes the Specialty as utility.
    duration_m = re.match(r"^\+\s*" + _RE_NUM + r"s\s+(?:.*duration|damage over time)\s*$", plain)
    if duration_m and out.duration_add_sec <= 0 and not out.is_cc:
        out.duration_add_sec = float(duration_m.group(1))
        return out

    if re.search(r"changes to aoe (?:skill|damage)|deals aoe damage", plain):
        out.extra_targets = 4

    if has_effect():
        return out

    m = re.search(r"\+\s*" + _RE_NUM + r"%\s*(?:additional\s+)?(skill speed|combat speed|attacking speed)", plain)
    if m:
        if m.group(2) == "skill speed":
            out.self_speed_pct += float(m.group(1))
        else:
            out.self_buffs.append(("combat_speed_pct", float(m.group(1)), dur))
        return out
    m = re.search(r"-\s*" + _RE_NUM + r"s\s*casting time", plain)
    if m:
        out.cast_time_red += float(m.group(1))
        return out
    m = re.search(r"skill critical hit by\s*" + _RE_NUM + r"%", plain)
    if m:
        out.skill_crit_pct += float(m.group(1))
        return out
    m = re.search(r"\+\s*" + _RE_NUM + r"\s*(?:skill\s+)?critical hit(?!\s*resist)", plain)
    if m:
        out.skill_crit_pct += float(m.group(1)) / 10.0
        return out
    m = re.search(r"\+\s*" + _RE_NUM + r"%\s*(double chance|perfect chance)", plain)
    if m:
        v = float(m.group(1))
        if m.group(2) == "double chance":
            out.self_buffs.append(("double_chance_pct", v, dur))
        elif "for the duration" in plain:
            out.self_buffs.append(("perfect_pct", v, dur))
        else:
            out.perfect_pct += v
        return out

    m = re.search(r"-\s*" + _RE_NUM + r"%\s*damage over time intervals|reduces damage over time interval by\s*" + _RE_NUM + r"%", plain)
    if m:
        v = float(m.group(1) or m.group(2))
        out.skill_dmg_pct += min(60.0, v / max(20.0, 100.0 - v) * 60.0)
        return out
    if re.search(r"(?:inflicts|fire|water|earth|wind)?\s*damage over time", plain) and re.search(r"inflicts|for\s+\d", plain) and "removes" not in plain:
        # The client text omits the tick coefficient; use the same conservative estimate as the legacy scorer.
        out.skill_dmg_pct += 15.0
        return out
    if re.search(r"extra damage|deals .*additional damage", plain) and "cooldown" not in plain:
        out.skill_dmg_pct += 10.0
        return out
    m = re.search(r"deals damage (\d+) additional time|activates\s*\[[^\]]+\]\s*(\d+) extra time", tl)
    if m:
        out.skill_dmg_pct += 100.0 * int(m.group(1) or m.group(2)) if m.group(1) else 25.0 * int(m.group(2))
        return out
    if "increases combat speed, pve damage boost" in plain:
        out.self_buffs.append(("combat_speed_pct", 10.0, dur))
        out.self_buffs.append(("pve_dmg_boost_pct", 10.0, dur))
        return out
    m = re.search(r"\+\s*" + _RE_NUM + r"%\s*(?:additional\s+)?(?:all element boost|fire and water boost|.*spirit stats)", plain)
    if m:
        out.skill_dmg_pct += float(m.group(1))
        return out
    m = re.search(r"-\s*" + _RE_NUM + r"%\s*target defense", plain)
    if m:
        out.target_debuffs.append(("def_down_pct", float(m.group(1)), dur))
        return out

    m = re.search(r"^x\s*" + _RE_NUM + r"\s*\[([^\]]+)\]", txt, re.I) or re.search(r"multiplies\s*\[([^\]]+)\]\s*skill effects by\s*" + _RE_NUM, txt, re.I)
    if m:
        if txt.lower().startswith("x"):
            out.amplify.append((m.group(2).strip(), float(m.group(1))))
        else:
            out.amplify.append((m.group(1).strip(), float(m.group(2))))
        return out

    if "delayed damage" in plain:
        out.skill_dmg_pct += 10.0
        return out
    m = re.search(r"adds\s+(\d+)\s+additional strikes?", plain)
    if m:
        out.skill_dmg_pct += min(100.0, 20.0 * int(m.group(1)))
        return out
    m = re.search(_RE_NUM + r"%\s*chance to activate skill when .*spirit", plain)
    if m:
        out.skill_dmg_pct += float(m.group(1))
        return out
    m = re.search(r"\+\s*" + _RE_NUM + r"%\s+\w+\s+spirit\s+critical hit(?!\s*resist)", plain)
    if m:
        out.skill_crit_pct += float(m.group(1))
        return out
    m = re.search(r"\+\s*" + _RE_NUM + r"%\s+caster'?s?\s+critical damage boost", plain)
    if m:
        out.self_buffs.append(("crit_dmg_boost_pct", float(m.group(1)), dur))
        return out

    # Enemy damage reductions protect the caster.
    m = re.search(r"(?:\+|-)?\s*" + _RE_NUM + r"%\s+(?:target'?s?\s+|enemy\s+)?pve damage boost reduction", plain)
    if m and "reduction" in plain:
        pv = re.search(_RE_NUM + r"%\s*pvp damage boost reduction", plain)
        out.self_buffs.append(("pve_tol_pct", float(m.group(1)), dur))
        if pv:
            out.self_buffs.append(("pvp_tol_pct", float(pv.group(1)), dur))
        return out
    m = re.search(r"-\s*" + _RE_NUM + r"%\s+target'?s?\s+pve damage boost", plain)
    if m:
        pv = re.search(r"-\s*" + _RE_NUM + r"%\s*pvp damage boost", plain)
        out.self_buffs.append(("pve_tol_pct", float(m.group(1)), dur))
        if pv:
            out.self_buffs.append(("pvp_tol_pct", float(pv.group(1)), dur))
        return out

    # Defensive alternatives
    m = re.search(_RE_NUM + r"%\s*(?:of\s*)?max hp as protective shield", plain)
    if m:
        out.shield_hp_pct += float(m.group(1))
        return out
    m = re.search(r"restores\s*" + _RE_NUM + r"%\s*(?:of\s*)?(?:caster's\s*)?(?:max\s*)?hp", plain)
    if m:
        v = float(m.group(1))
        per = re.search(r"every\s*" + _RE_NUM + r"s", plain)
        if per:
            v *= max(1.0, dur / max(1.0, float(per.group(1))))
        out.heal_hp_pct += v
        return out
    m = re.search(_RE_NUM + r"%\s*hp absorbed", plain)
    if m:
        out.heal_hp_pct += float(m.group(1))
        return out
    if "heal over time" in plain or plain.startswith("hp regen"):
        out.heal_hp_pct += 3.0
        return out
    m = re.search(r"\+\s*" + _RE_NUM + r"%\s*(defense|block|all element tolerance|max hp|incoming heal)", plain)
    if m:
        v = float(m.group(1))
        defensive = m.group(2)
        if defensive == "defense":
            out.self_buffs.append(("defense_pct", v, dur))
        elif defensive == "max hp":
            out.self_buffs.append(("max_hp_pct", v, dur))
        elif defensive == "block":
            out.self_buffs.append(("block_pct", v, dur))
        elif defensive == "incoming heal":
            out.self_buffs.append(("incoming_heal_pct", v, dur))
        else:
            out.self_buffs.append(("pve_tol_pct", min(15.0, v * 0.4), dur))
            out.self_buffs.append(("pvp_tol_pct", min(15.0, v * 0.4), dur))
        return out
    m = re.search(r"\+\s*" + _RE_NUM + r"%\s*(?:hp restored|amount healed|heal boost)", plain)
    if m:
        out.heal_hp_pct += float(m.group(1)) * 0.15
        return out
    m = re.search(r"reduces attack by\s*" + _RE_NUM + r"%", plain)
    if m:
        out.self_buffs.append(("pve_tol_pct", float(m.group(1)), dur))
        out.self_buffs.append(("pvp_tol_pct", float(m.group(1)), dur))
        return out
    m = re.search(r"\+\s*" + _RE_NUM + r"\s*evasion", plain)
    if m:
        out.block_flat += float(m.group(1)) * 0.5
        return out
    return out


_PARSED_FIELDS = tuple(ParsedSpecialty.__dataclass_fields__)


def _copy_parsed(cached: ParsedSpecialty) -> ParsedSpecialty:
    out = ParsedSpecialty.__new__(ParsedSpecialty)
    for name in _PARSED_FIELDS:
        setattr(out, name, getattr(cached, name))
    return out


@lru_cache(maxsize=8192)
def _cached_specialty(text: str, effect_type: Any, effect_value: Any, level: Any, index: int, duration: float) -> ParsedSpecialty:
    return _parse_specialty_extended(
        {"text": text, "effect": {"type": effect_type, "value": effect_value}, "level": level},
        index, duration,
    )


def parse_specialty(sp: Dict[str, Any], index: int, skill_default_dur: float = 10.0) -> ParsedSpecialty:
    """Cached parsing; callers receive an independent copy because resolved skills may retain lists."""
    eff = sp.get("effect") or {}
    try:
        cached = _cached_specialty(
            sp.get("text") or "", eff.get("type") or "", eff.get("value") or 0,
            sp.get("level") or 8, index, skill_default_dur,
        )
    except TypeError:
        return _parse_specialty_extended(sp, index, skill_default_dur)
    return _copy_parsed(cached)


def parse_skill_specialties(skill: Dict[str, Any]) -> List[ParsedSpecialty]:
    """Parse all specialties on a skill row from skills_db.json."""
    default_dur = 10.0
    for b in skill.get("buffs") or []:
        if b.get("duration"):
            default_dur = float(b["duration"])
            break
    return [
        parse_specialty(sp, i + 1, default_dur)
        for i, sp in enumerate(skill.get("specialties") or [])
    ]


def audit_fixed_specialties(skills_db: Dict[str, Any]) -> Dict[str, int]:
    """Return summary counts of parsed & fixed specialties across all classes."""
    total = 0
    fixed = 0
    by_class: Dict[str, int] = {}
    for cls, skills in (skills_db.get("classes") or {}).items():
        cls_fixed = 0
        for sk in skills:
            for p in parse_skill_specialties(sk):
                total += 1
                if p.fixed_misencoded_dmg_pct:
                    fixed += 1
                    cls_fixed += 1
        by_class[cls] = cls_fixed
    return {"total_specialties": total, "fixed_misencoded_dmg_pct": fixed, "by_class": by_class}


# ---------------------------------------------------------------------------
# Generic combat mechanics derived from skill descriptions
# ---------------------------------------------------------------------------
_COMBAT_STAT_NAMES = {
    "front attack damage boost": "front_attack_dmg_pct",
    "back attack damage boost": "back_attack_dmg_pct",
    "pve damage boost": "pve_dmg_boost_pct",
    "pvp damage boost": "pvp_dmg_boost_pct",
    "boss damage boost": "dmg_pct",
    "damage boost": "dmg_pct",
    "weapon damage boost": "weapon_damage_pct",
    "attack": "attack_inc_pct",
    "critical hit": "crit_points",
    "critical damage boost": "crit_dmg_boost_pct",
    "double chance": "double_chance_pct",
    "perfect chance": "perfect_pct",
    "multi-hit chance": "multi_hit_pct",
    "accuracy": "accuracy_points",
    "combat speed": "combat_speed_pct",
    "cooldown reduction": "cooldown_reduction_pct",
    "pve damage tolerance": "pve_tol_pct",
    "pvp damage tolerance": "pvp_tol_pct",
    "defense": "defense_pct",
    "block": "block_points",
    "max hp": "max_hp_pct",
    "mp regen": "_unused",
}
_COMBAT_STAT_RE = re.compile(
    r"(?<![\w-])(" + "|".join(re.escape(k) for k in sorted(_COMBAT_STAT_NAMES, key=len, reverse=True))
    + r")\s+by\s+(\d+(?:\.\d+)?)\s*(%?)", re.I
)


def combat_stat_values(text: str) -> Dict[str, float]:
    """Read numeric stat increases, excluding effects that apply only to a Spirit."""
    out: Dict[str, float] = {}
    text = text or ""
    # Everything introduced as a Spirit's own stat is not a caster stat.
    text = re.split(r"\b(?:increases|increase)\s+(?:the\s+)?spirit(?:'s)?\b", text, flags=re.I)[0]
    text = re.sub(r"increases\s+(.+?)\s+for\s+(?:the\s+)?caster\s+by", r"increases  by", text, flags=re.I)
    for m in _COMBAT_STAT_RE.finditer(text):
        label = m.group(1).lower()
        key = _COMBAT_STAT_NAMES[label]
        before = text[max(0, m.start() - 100):m.start()].lower()
        verbs = list(re.finditer(r"reduc\w*|decreas\w*|lower\w*|increas\w*|gains|grants", before))
        if verbs and re.match(r"reduc|decreas|lower", verbs[-1].group(0)):
            continue
        val = float(m.group(2))
        pct = bool(m.group(3))
        if key == "_unused":
            continue
        if label == "defense" and not pct:
            continue
        if label in ("block", "critical hit", "accuracy") and pct:
            if label == "critical hit":
                key = "crit_pct"
            else:
                continue
        if label == "attack" and not pct:
            key = "attack_flat"
        if label == "max hp" and not pct:
            continue
        out[key] = out.get(key, 0.0) + val
    return out


@lru_cache(maxsize=1024)
def describe_passive(name: str, desc: str) -> Dict[str, Any]:
    """Split a passive into permanent stats, triggered buffs and extra-damage procs."""
    permanent: Dict[str, float] = {}
    conditional: Dict[str, float] = {}
    trigger = "attack"
    duration = 0.0
    aura_duration = 0.0
    chance = 1.0
    text = desc or ""
    cd_m = re.search(r"(?:extra damage |attack increase )?cooldown:\s*(\d+(?:\.\d+)?)\s*s", text, re.I)
    cooldown = float(cd_m.group(1)) if cd_m else 1.0

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    damage = None
    for sent in sentences:
        low = sent.lower()
        if re.match(r".*cooldown:\s*\d", low) and "increases" not in low:
            continue
        # Fury-like passives combine a permanent stat with a conditional buff in one sentence.
        clauses = re.split(r",\s*(?:and\s+)?(?=increases\b)|\s+and\s+(?=increases\b)", sent, flags=re.I)
        for clause in clauses:
            cl = clause.lower()
            vals = combat_stat_values(clause)
            dur_m = re.search(r"\bfor\s+(\d+(?:\.\d+)?)\s*s\b", cl)
            has_condition = bool(re.search(r"\bon (?:landing|block|hit|a critical hit|critical hit)|\bwhen landing|\bwhen struck|\bwhen afflicted|\bduring\b", cl))
            if dur_m and (has_condition or re.search(r"\bfor\s+\d", cl)):
                # The first clause may itself be permanent: "... by 100 and grants X for 10s when ..."
                grant = re.search(r"\bgrants?\b", clause, re.I)
                if grant and grant.start() > 0:
                    before = combat_stat_values(clause[:grant.start()])
                    after = combat_stat_values(clause[grant.start():])
                    for k, v in before.items():
                        permanent[k] = permanent.get(k, 0.0) + v
                    vals = after
                if vals:
                    duration = float(dur_m.group(1))
                    for k, v in vals.items():
                        conditional[k] = conditional.get(k, 0.0) + v
                    trigger = passive_trigger(cl)
                    ch = re.search(r"(\d+(?:\.\d+)?)%\s*chance to increase", cl)
                    if ch:
                        chance = float(ch.group(1)) / 100.0
            elif vals:
                if dur_m is None and ":" in clause:
                    # Named effect continuing a previously granted aura.
                    prev = text[:text.find(sent)]
                    pm = list(re.finditer(r"\bfor\s+(\d+(?:\.\d+)?)\s*s\b", prev, re.I))
                    if pm:
                        duration = float(pm[-1].group(1))
                        trigger = passive_trigger(prev.lower())
                        for k, v in vals.items():
                            conditional[k] = conditional.get(k, 0.0) + v
                        continue
                for k, v in vals.items():
                    permanent[k] = permanent.get(k, 0.0) + v

        dm = re.search(r"(\d+(?:\.\d+)?)%\s*(?:ATK|of Attack)\s*\+\s*(\d+(?:\.\d+)?)", sent, re.I)
        if dm and re.search(r"on landing|when landing|on hit|on a critical hit|on critical hit|each clone", low):
            if "each clone" in low:
                continue
            chans = re.findall(r"(\d+(?:\.\d+)?)%\s*chance", low)
            damage = {
                "atk": float(dm.group(1)),
                "flat": float(dm.group(2)),
                "chance": float(chans[-1]) / 100.0 if chans else 1.0,
                "trigger": "crit" if re.search(r"critical hit", low[dm.end():] + low[max(0,dm.start()-40):dm.start()]) and re.search(r"(?:on|landing) (?:a )?critical hit", low) else "attack",
            }

    for sent in sentences:
        low = sent.lower()
        m = re.search(r"\bgrants?\b.*?\bfor\s+(\d+(?:\.\d+)?)\s*s\s+(?:when|on)\b", low)
        if m and (damage or name):
            aura_duration = float(m.group(1))
            if not conditional:
                trigger = passive_trigger(low)
            break

    return {
        "permanent": permanent,
        "conditional": conditional,
        "trigger": trigger,
        "duration": duration,
        "aura_duration": aura_duration,
        "chance": chance,
        "cooldown": cooldown,
        "damage": damage,
    }


def passive_trigger(low: str) -> str:
    if re.search(r"on block|when blocking|on blocking", low):
        return "block"
    if "front attack" in low and re.search(r"on (?:landing )?(?:a )?front attack", low):
        return "front"
    if re.search(r"on (?:landing )?(?:a )?back attack", low):
        return "back"
    if re.search(r"(?:on|when) (?:landing )?(?:a )?critical hit", low):
        return "crit"
    if re.search(r"when struck|when hp", low):
        return "block"
    if "afflicted" in low or "when afflicted" in low:
        return "cc"
    if "rush" in low or "movement" in low:
        return "dash"
    return "attack"
