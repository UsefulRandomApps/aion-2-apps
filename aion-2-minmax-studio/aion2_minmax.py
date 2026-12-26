#!/usr/bin/env python3
"""Aion 2 Min-Max Studio - local, zero-dependency character min-max guide.

Runs a small HTTP server on 127.0.0.1 and opens a standalone app window
(Edge/Chrome --app). All game data comes from PlayNC's public Aion 2 web API
(plus public aion2tierlist.com class pages for non-Templar benchmarks).
Nothing touches the game client.
"""
import argparse
import collections
import datetime as _dt
import html
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def _early_profiles_dir():
    override = os.environ.get("AION2_PROFILES_DIR")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "Aion2_MinMax_Studio" / "profiles"
    return Path.home() / ".local" / "share" / "Aion2_MinMax_Studio" / "profiles"


def _guard_stdio():
    """pythonw.exe on Windows sets sys.stdout/sys.stderr to None; redirect them so
    print() and request logging never raise AttributeError."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    stream = None
    try:
        base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
        logdir = _early_profiles_dir()
        logdir.mkdir(parents=True, exist_ok=True)
        stream = open(logdir / "app.log", "a", encoding="utf-8", buffering=1)
    except Exception:
        try:
            stream = open(os.devnull, "w", encoding="utf-8")
        except Exception:
            import io
            stream = io.StringIO()
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream
    if getattr(sys, "__stdout__", None) is None:
        sys.__stdout__ = stream
    if getattr(sys, "__stderr__", None) is None:
        sys.__stderr__ = stream


_guard_stdio()

APP_NAME = "Aion 2 Min-Max Studio"
VERSION = "1.3.0"
APP_VERSION = VERSION
GITHUB_REPO = "UsefulRandomApps/aion-2-apps"
# Bump this when an Aion 2 patch changes stigmas; users who ticked "All Stigmas Maxed"
# on an older stigma patch are then asked to re-confirm with one click.
STIGMA_PATCH_VERSION = "2026-12"
STIGMA_MAX_LEVEL = 20

if getattr(sys, "frozen", False):
    RES_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    RES_DIR = Path(__file__).resolve().parent
    BASE_DIR = RES_DIR

DATA_FILE = RES_DIR / "data" / "benchmarks.json"
UI_FILE = RES_DIR / "ui" / "index.html"
LEGACY_PROFILE_DIR = BASE_DIR / "profiles"


def default_profiles_dir():
    """Persistent per-user data folder, outside the app folder, so updates and fresh
    unzipped copies never lose saved characters. AION2_PROFILES_DIR overrides it."""
    override = os.environ.get("AION2_PROFILES_DIR")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "Aion2_MinMax_Studio" / "profiles"
    return Path.home() / ".local" / "share" / "Aion2_MinMax_Studio" / "profiles"


def migrate_legacy_profiles(target, legacy=None):
    """Copy saved profiles from the old <app>/profiles folder into the persistent folder
    (never overwriting anything already there, never deleting the originals)."""
    legacy = Path(legacy) if legacy else LEGACY_PROFILE_DIR
    moved = []
    try:
        if not legacy.exists() or legacy.resolve() == Path(target).resolve():
            return moved
        Path(target).mkdir(parents=True, exist_ok=True)
        for f in sorted(legacy.glob("*.json")):
            if f.name.startswith("_") or not f.is_file():
                continue
            dest = Path(target) / f.name
            if dest.exists():
                continue
            shutil.copy2(f, dest)
            moved.append(f.name)
    except Exception:
        pass
    return moved


PROFILE_DIR = default_profiles_dir()
STATE_FILE_NAME = "_state.json"
BROWSER_PROFILE_DIR = BASE_DIR / ".appwindow"

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Aion2MinMaxStudio/" + VERSION
PROFILE_LOCK = threading.RLock()
BENCH_CACHE = {}

with open(DATA_FILE, "r", encoding="utf-8") as _f:
    BENCH = json.load(_f)

API = BENCH["api"]
REGIONS = {r["id"] for r in BENCH["regions"]}


# --------------------------------------------------------------------------
# HTTP helpers
# --------------------------------------------------------------------------
class ApiError(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


# HTTPS certificate handling. On Windows, Python loads root certificates from the
# Windows certificate store automatically. If that store yields no roots (rare),
# fall back to the bundled runtime/cacert.pem.
SSL_CONTEXT = None


def _ssl_context():
    global SSL_CONTEXT
    if SSL_CONTEXT is not None:
        return SSL_CONTEXT
    import ssl
    ctx = ssl.create_default_context()
    try:
        have = len(ctx.get_ca_certs())
    except Exception:
        have = 0
    if not have:
        for cand in (RES_DIR / "runtime" / "cacert.pem", BASE_DIR / "runtime" / "cacert.pem"):
            if cand.exists():
                try:
                    ctx.load_verify_locations(cafile=str(cand))
                    break
                except Exception:
                    pass
    SSL_CONTEXT = ctx
    return ctx


def http_get(url, timeout=25, accept="application/json", retries=2):
    last = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Accept": accept,
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "https://aion2.plaync.com/",
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
                return resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (400, 401, 403, 404):
                break
        except Exception as e:  # timeouts, DNS, etc.
            last = e
        time.sleep(0.8 * (attempt + 1))
    raise ApiError("Could not reach %s (%s)" % (urllib.parse.urlparse(url).netloc, last))


def get_json(url):
    txt = http_get(url)
    try:
        return json.loads(txt)
    except ValueError:
        raise ApiError("PlayNC returned an unexpected (non-JSON) response.")


def cid_param(cid):
    """Search results already contain a percent-encoded characterId."""
    cid = str(cid or "")
    if "%" in cid:
        return cid
    return urllib.parse.quote(cid, safe="")


def strip_tags(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


# --------------------------------------------------------------------------
# PlayNC API
# --------------------------------------------------------------------------
def search_characters(name, region="nae", server_id=None, pc_id=None):
    name = (name or "").strip()
    if not name:
        raise ApiError("Enter a character name.", 400)
    region = (region or "nae").lower()
    if region not in REGIONS:
        raise ApiError("Unknown region '%s'." % region, 400)
    params = {"keyword": name, "region": region, "localeInfo": "en-US", "page": 1, "size": 40}
    if server_id:
        params["serverId"] = server_id
    if pc_id:
        params["pcId"] = pc_id
    url = API["searchEndpoint"] + "?" + urllib.parse.urlencode(params)
    data = get_json(url)
    out = []
    for c in data.get("list") or []:
        img = c.get("profileImageUrl") or ""
        if img.startswith("/"):
            img = "https://profileimg.plaync.com" + img
        out.append({
            "characterId": c.get("characterId"),
            "name": strip_tags(c.get("name")),
            "level": c.get("level"),
            "serverId": c.get("serverId"),
            "serverName": c.get("serverName"),
            "race": c.get("race"),
            "pcId": c.get("pcId"),
            "region": c.get("region") or region,
            "profileImage": img,
        })
    exact = [c for c in out if c["name"].lower() == name.lower()]
    return {"query": name, "region": region, "results": out, "exact": exact,
            "total": (data.get("pagination") or {}).get("total", len(out))}


def _char_query(region, cid, server_id):
    return "region=%s&characterId=%s&serverId=%s&lang=en" % (
        urllib.parse.quote(region), cid_param(cid), urllib.parse.quote(str(server_id)))


def fetch_character(region, cid, server_id):
    q = _char_query(region, cid, server_id)
    with ThreadPoolExecutor(max_workers=2) as ex:
        f_info = ex.submit(get_json, API["characterInfoEndpoint"] + "?" + q)
        f_eq = ex.submit(get_json, API["characterEquipmentEndpoint"] + "?" + q)
        info = f_info.result()
        eq = f_eq.result()
    items = (eq.get("equipment") or {}).get("equipmentList") or []

    def detail(e):
        p = q + "&" + urllib.parse.urlencode({
            "id": e.get("id"), "enchantLevel": e.get("enchantLevel", 0),
            "exceedLevel": e.get("exceedLevel", 0), "slotPos": e.get("slotPos")})
        try:
            return get_json(API["itemDetailEndpoint"] + "?" + p)
        except Exception:
            return None

    details = {}
    if items:
        with ThreadPoolExecutor(max_workers=6) as ex:
            for e, d in zip(items, ex.map(detail, items)):
                if d:
                    details[str(e.get("slotPos"))] = d
    return info, eq, details


# --------------------------------------------------------------------------
# Normalisation
# --------------------------------------------------------------------------
SLOT_LABEL = {
    "MainHand": "Main Hand", "SubHand": "Off Hand", "Helmet": "Helm", "Shoulder": "Pauldrons",
    "Torso": "Chest", "Pants": "Legs", "Gloves": "Gloves", "Boots": "Boots", "Cape": "Cloak",
    "Belt": "Belt", "Necklace": "Necklace", "Earring1": "Earring 1", "Earring2": "Earring 2",
    "Ring1": "Ring 1", "Ring2": "Ring 2", "Bracelet1": "Bracelet 1", "Bracelet2": "Bracelet 2",
    "Rune1": "Rune 1", "Rune2": "Rune 2", "Amulet": "Amulet",
    "Arcana1": "Arcana 1 (Chalice)", "Arcana2": "Arcana 2 (Parchment)", "Arcana3": "Arcana 3 (Compass)",
    "Arcana4": "Arcana 4 (Bell)", "Arcana5": "Arcana 5 (Mirror)", "Arcana6": "Arcana 6 (Scales)",
}
SLOT_BENCH = {
    "MainHand": "MainHand", "SubHand": "OffHand", "Helmet": "Helm", "Shoulder": "Pauldrons",
    "Torso": "Chest", "Pants": "Legs", "Gloves": "Gloves", "Boots": "Boots", "Cape": "Cloak",
    "Belt": "Belt", "Necklace": "Necklace", "Earring1": "Earrings", "Earring2": "Earrings",
    "Ring1": "Rings", "Ring2": "Rings", "Bracelet1": "Bracelets", "Bracelet2": "Bracelets",
    "Rune1": "Runes", "Rune2": "Runes", "Amulet": "Amulet",
}
SLOT_ORDER = ["MainHand", "SubHand", "Helmet", "Shoulder", "Torso", "Pants", "Gloves", "Boots", "Cape",
              "Belt", "Necklace", "Earring1", "Earring2", "Ring1", "Ring2", "Bracelet1", "Bracelet2",
              "Amulet", "Rune1", "Rune2", "Arcana1", "Arcana2", "Arcana3", "Arcana4", "Arcana5", "Arcana6"]
WEAPON_SLOTS = {"MainHand", "SubHand"}
ARMOR_SLOTS = {"Helmet", "Shoulder", "Torso", "Pants", "Gloves", "Boots", "Cape"}
ACCESSORY_SLOTS = {"Necklace", "Earring1", "Earring2", "Ring1", "Ring2", "Bracelet1", "Bracelet2"}

FACTION_WORDS = [("wise", "ebony"), ("noble", "horned"), ("white", "dark"), ("true", "star"),
                 ("celestial", "demonic")]


def norm_item(name):
    s = (name or "").lower().replace("\u2019", "'")
    s = re.sub(r"\s+", " ", s).strip()
    for elyos, asmo in FACTION_WORDS:
        s = re.sub(r"\b%s\b" % elyos, asmo, s)
    return s


def faction_item(name, race_name):
    """Show faction-appropriate Dragon Lord names (benchmark data mixes Elyos/Asmodian names)."""
    race = (race_name or "").lower()
    if not name or "Dragon Lord" not in name or not ("elyos" in race or "asmodian" in race):
        return name
    out = name
    for elyos, asmo in FACTION_WORDS:
        if "elyos" in race:
            out = re.sub(r"\b%s\b" % asmo.capitalize(), elyos.capitalize(), out)
        else:
            out = re.sub(r"\b%s\b" % elyos.capitalize(), asmo.capitalize(), out)
    return out


def parse_alt(a):
    m = re.match(r"^(.*?)\s*\((\d+)%\)\s*$", a or "")
    if m:
        return m.group(1).strip(), int(m.group(2))
    return (a or "").strip(), None


def _to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def now_iso():
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def build_snapshot(region, server_id, info, eq, details):
    prof = info.get("profile") or {}
    stats = []
    item_level = None
    for s in (info.get("stat") or {}).get("statList") or []:
        if s.get("type") == "ItemLevel":
            item_level = s.get("value")
            continue
        stats.append({"name": s.get("name"), "type": s.get("type"), "value": s.get("value"),
                      "effects": s.get("statSecondList") or []})
    gear = []
    for e in (eq.get("equipment") or {}).get("equipmentList") or []:
        d = details.get(str(e.get("slotPos"))) or {}
        slot = e.get("slotPosName")
        gear.append({
            "slot": slot,
            "slotPos": e.get("slotPos"),
            "slotLabel": SLOT_LABEL.get(slot, slot),
            "name": e.get("name"),
            "grade": d.get("gradeName") or e.get("grade"),
            "icon": e.get("icon"),
            "enchant": e.get("enchantLevel") or 0,
            "exceed": e.get("exceedLevel") or 0,
            "id": e.get("id"),
            "itemLevel": d.get("level"),
            "maxEnchant": d.get("maxEnchantLevel"),
            "maxExceed": d.get("maxExceedEnchantLevel"),
            "sources": d.get("sources") or [],
            "mainStats": [{"name": m.get("name"), "value": m.get("value"), "extra": m.get("extra")}
                          for m in d.get("mainStats") or []],
            "subStats": [{"name": m.get("name"), "value": m.get("value")} for m in d.get("subStats") or []],
            "stones": [{"name": m.get("name"), "value": m.get("value"), "grade": m.get("grade")}
                       for m in d.get("magicStoneStat") or []],
            "stoneSlots": d.get("magicStoneSlotCount") or 0,
            "theostones": [{"name": g.get("name"), "desc": g.get("desc"), "grade": g.get("grade")}
                           for g in d.get("godStoneStat") or []],
            "theoSlots": d.get("godStoneSlotCount") or 0,
            "arcanaSet": (d.get("set") or {}).get("name"),
            "arcanaSkills": [{"name": m.get("name"), "value": ("+%s" % m["level"]) if m.get("level") else ""}
                             for m in d.get("subSkills") or []],
            "soulRate": _to_float(d.get("soulBindRate")),
            "detailLoaded": bool(d),
        })
    gear.sort(key=lambda g: SLOT_ORDER.index(g["slot"]) if g["slot"] in SLOT_ORDER else 99)
    skills = []
    for s in (eq.get("skill") or {}).get("skillList") or []:
        skills.append({"category": s.get("category"), "name": s.get("name"),
                       "level": s.get("skillLevel") or 0, "equipped": bool(s.get("equip")),
                       "icon": s.get("icon")})
    pw = eq.get("petwing") or {}
    titles = info.get("title") or {}
    return {
        "savedAt": now_iso(),
        "region": region,
        "serverId": int(server_id) if str(server_id).isdigit() else server_id,
        "characterId": prof.get("characterId"),
        "name": prof.get("characterName"),
        "className": prof.get("className"),
        "pcId": prof.get("pcId"),
        "level": prof.get("characterLevel"),
        "serverName": prof.get("serverName"),
        "raceName": prof.get("raceName"),
        "titleName": prof.get("titleName"),
        "profileImage": prof.get("profileImage"),
        "combatPower": prof.get("combatPower") or 0,
        "itemLevel": item_level or 0,
        "stats": stats,
        "titles": {"owned": titles.get("ownedCount"), "total": titles.get("totalCount"),
                   "equipped": [{"name": t.get("name"), "category": t.get("equipCategory"),
                                 "grade": t.get("grade"),
                                 "stats": [x.get("desc") for x in t.get("equipStatList") or []]}
                                for t in titles.get("titleList") or []]},
        "daevanion": [{"name": b.get("name"), "open": b.get("openNodeCount") or 0,
                       "total": b.get("totalNodeCount") or 0, "percent": b.get("openPercent")}
                      for b in (info.get("daevanion") or {}).get("boardList") or []],
        "gear": gear,
        "skills": skills,
        "wing": (pw.get("wing") or {}).get("name"),
        "wingGrade": (pw.get("wing") or {}).get("grade"),
        "wingIcon": (pw.get("wing") or {}).get("icon"),
        "wingSkin": (pw.get("wingSkin") or {}).get("name"),
        "pet": (pw.get("pet") or {}).get("name"),
        "petLevel": (pw.get("pet") or {}).get("level"),
    }


# --------------------------------------------------------------------------
# Benchmarks (Templar bundled, other classes live from aion2tierlist.com)
# --------------------------------------------------------------------------
CLASS_SLUGS = {"templar", "gladiator", "assassin", "ranger", "sorcerer", "spiritmaster", "cleric", "chanter"}
BENCH_SLOT_NAMES = {"Main hand": "MainHand", "Off-hand": "OffHand", "Helm": "Helm", "Pauldrons": "Pauldrons",
                    "Chest": "Chest", "Legs": "Legs", "Gloves": "Gloves", "Shoes": "Boots", "Cloak": "Cloak",
                    "Belt": "Belt", "Necklace": "Necklace", "Earrings": "Earrings", "Rings": "Rings",
                    "Bracelets": "Bracelets", "Amulet": "Amulet", "Runes": "Runes", "Arcana": "Arcana"}


def _cells(row):
    return [strip_tags(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.S)]


def _section(h, start, ends):
    i = h.find(start)
    if i < 0:
        return ""
    j = len(h)
    for e in ends:
        k = h.find(e, i + len(start))
        if k > 0:
            j = min(j, k)
    return h[i:j]


def parse_tierlist(h, cls):
    out = {"className": cls.capitalize(), "bisGear": {}, "manastones": {}, "theostones": [],
           "daevanionAvgNodes": {}, "stigmaAvgLevels": {}, "activeSkills": {}, "passiveSkills": {},
           "live": True}
    m = re.search(r"top (\d+) %s players" % re.escape(cls.capitalize()), h)
    if m:
        out["sampleSize"] = int(m.group(1))
    gear = _section(h, "Gear by slot", ["Manastones"])
    for row in re.findall(r"<tr>(.*?)</tr>", gear, flags=re.S):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.S)
        if len(tds) < 4:
            continue
        slot = BENCH_SLOT_NAMES.get(strip_tags(tds[0]))
        if not slot:
            continue
        item = strip_tags(re.sub(r"<small.*?</small>", "", tds[1], flags=re.S))
        pct = re.sub(r"\D", "", strip_tags(tds[2]))
        ench = strip_tags(tds[3]).replace("+", "")
        alts = []
        if len(tds) > 4:
            alt_txt = strip_tags(tds[4])
            alts = [a.strip() for a in alt_txt.split("\u00b7") if a.strip()]
        try:
            avg = float(ench)
        except ValueError:
            avg = None
        out["bisGear"][slot] = {"item": item, "adoptionPct": int(pct) if pct else None,
                                "avgEnchant": avg, "alts": alts}
    mana = _section(h, 'id="manastones"', ["Theostones"])
    for grp, body in re.findall(r"<h4>(.*?)</h4><ol>(.*?)</ol>", mana, flags=re.S):
        key = "weapon" if "Weapon" in grp else "armor" if "Armor" in grp else "accessory"
        rows = []
        for li in re.findall(r"<li[^>]*>(.*?)</li>", body, flags=re.S):
            nm = re.search(r"<span>(.*?)</span>", li)
            val = re.search(r"<small[^>]*>(.*?)</small>", li)
            pc = re.search(r"<b>(.*?)</b>", li)
            rows.append([strip_tags(nm.group(1)) if nm else "", strip_tags(val.group(1)) if val else "",
                         int(re.sub(r"\D", "", pc.group(1)) or 0) if pc else 0])
        out["manastones"][key] = rows
    theo = _section(h, ">Theostones<", ["Active skills"])
    for row in re.findall(r"<tr>(.*?)</tr>", theo, flags=re.S):
        c = _cells(row)
        if len(c) >= 2:
            out["theostones"].append({"name": c[0], "pct": int(re.sub(r"\D", "", c[1]) or 0),
                                      "effect": c[2] if len(c) > 2 else ""})

    def skills(sec):
        res = {}
        pcts = {}
        for sp in re.findall(r"<span>(.*?)</span>", sec, flags=re.S):
            txt = strip_tags(sp)
            mm = re.match(r"^(.*?)\s*(\d+)%\s*Lv\s*([\d.]+)$", txt)
            if mm:
                res[mm.group(1).strip()] = float(mm.group(3))
                pcts[mm.group(1).strip()] = int(mm.group(2))
        return res, pcts

    out["activeSkills"], _ = skills(_section(h, "Active skills", ["Passive skills"]))
    out["passiveSkills"], _ = skills(_section(h, "Passive skills", ["Stigmas"]))
    st, pcts = skills(_section(h, ">Stigmas<", ["Daevanion progress"]))
    out["stigmaAvgLevels"] = {k: {"pct": pcts.get(k), "avgLv": v} for k, v in st.items()}
    daev = _section(h, "Daevanion progress", ["strongest"])
    for row in re.findall(r"<tr>(.*?)</tr>", daev, flags=re.S):
        c = _cells(row)
        if len(c) >= 2:
            mm = re.match(r"(\d+)\s*/\s*(\d+)", c[1])
            if mm:
                out["daevanionAvgNodes"][c[0]] = int(mm.group(1))
    about = h
    mm = re.search(r"combat power ([\d,]+) to ([\d,]+), median ([\d,]+)", about)
    if mm:
        out["combatPowerRange"] = [int(mm.group(1).replace(",", "")), int(mm.group(2).replace(",", ""))]
        out["combatPowerMedian"] = int(mm.group(3).replace(",", ""))
    mm = re.search(r"average item level is ([\d,]+)", about)
    if mm:
        out["avgItemLevel"] = int(mm.group(1).replace(",", ""))
    wm = re.search(r"Wings:\s*([^<]+)", strip_tags(h))
    if wm:
        out["wings"] = []
        for part in wm.group(1).split("\u00b7"):
            pm = re.match(r"\s*(.*?)\s+(\d+)%", part)
            if pm:
                out["wings"].append([pm.group(1).strip(), int(pm.group(2))])
        if out["wings"]:
            out["bisGear"]["Wings"] = {"item": out["wings"][0][0], "adoptionPct": out["wings"][0][1]}
    out["source"] = "aion2tierlist.com/builds/%s (live)" % cls
    return out


def bundled_class(cls):
    b = (BENCH.get("classes") or {}).get(cls)
    if b is None and cls == "templar":
        b = BENCH.get("templar")
    if b is None:
        return None
    b = dict(b)
    b["live"] = False
    return b


def get_benchmark(class_name):
    cls = (class_name or "").strip().lower()
    if cls == "templar":
        return bundled_class("templar"), None
    if cls in BENCH_CACHE and time.time() - BENCH_CACHE[cls][0] < 6 * 3600:
        return BENCH_CACHE[cls][1], BENCH_CACHE[cls][2]
    if cls not in CLASS_SLUGS:
        return None, "No top-player benchmark is published for %s, so the guide uses general upgrade rules." % (class_name or "this class")
    try:
        h = http_get("https://aion2tierlist.com/builds/%s" % cls, accept="text/html")
        b = parse_tierlist(h, cls)
        bb = bundled_class(cls) or {}
        for k in ("weaponType", "offhandType", "archetype"):
            if bb.get(k):
                b[k] = bb[k]
        if not b["bisGear"]:
            raise ApiError("benchmark page format changed")
        BENCH_CACHE[cls] = (time.time(), b, None)
        return b, None
    except Exception as e:
        b = bundled_class(cls)
        if b is not None:
            note = "Live %s benchmark unavailable (%s); using the bundled %s top-player benchmark." % (class_name, e, class_name)
            BENCH_CACHE[cls] = (time.time() - 5.5 * 3600, b, note)
            return b, note
        BENCH_CACHE[cls] = (time.time() - 5.5 * 3600, None, str(e))
        return None, "Could not load the live %s benchmark (%s); using general upgrade rules." % (class_name, e)


# --------------------------------------------------------------------------
# Profiles
# --------------------------------------------------------------------------
def safe_name(s):
    s = re.sub(r"[^\w\-.]+", "_", str(s), flags=re.U).strip("_")
    return s or "character"


def profile_path(region, server_id, name):
    return PROFILE_DIR / ("%s_%s_%s.json" % (safe_name(region), safe_name(server_id), safe_name(name)))


def load_profile(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_profile(path, data):
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def find_profile(region, server_id, name):
    p = profile_path(region, server_id, name)
    if p.exists():
        return p, load_profile(p)
    # case-insensitive fallback (Windows is case-insensitive anyway)
    if PROFILE_DIR.exists():
        for f in PROFILE_DIR.glob("*.json"):
            d = load_profile(f)
            if d and str(d.get("region")) == str(region) and str(d.get("serverId")) == str(server_id) \
                    and str(d.get("name", "")).lower() == str(name).lower():
                return f, d
    return p, None


def list_profiles():
    out = []
    if PROFILE_DIR.exists():
        for f in PROFILE_DIR.glob("*.json"):
            if f.name.startswith("_"):
                continue
            d = load_profile(f)
            if not d or not d.get("name"):
                continue
            hist = d.get("history") or []
            last = hist[-1] if hist else {}
            out.append({
                "file": f.name, "region": d.get("region"), "serverId": d.get("serverId"),
                "serverName": d.get("serverName"), "name": d.get("name"), "className": d.get("className"),
                "characterId": d.get("characterId"), "combatPower": last.get("combatPower"),
                "itemLevel": last.get("itemLevel"), "updatedAt": last.get("savedAt"),
                "snapshots": len(hist), "overrides": len(d.get("overrides") or {}),
                "goals": d.get("goals") or [], "profileImage": d.get("profileImage"),
            })
    out.sort(key=lambda x: x.get("updatedAt") or "", reverse=True)
    return out


STATE_LOCK = threading.RLock()


def load_state():
    d = load_profile(PROFILE_DIR / STATE_FILE_NAME)
    return d if isinstance(d, dict) else {}


def save_state(**changes):
    with STATE_LOCK:
        st = load_state()
        st.update(changes)
        try:
            PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            save_profile(PROFILE_DIR / STATE_FILE_NAME, st)
        except Exception:
            pass
        return st


def character_key(region, server_id, name):
    return {"region": region, "serverId": server_id, "name": name}


def remember_character(region, server_id, name, goals=None):
    changes = {"lastCharacterKey": character_key(region, server_id, name), "lastViewedAt": now_iso()}
    if goals is not None:
        changes["goals"] = list(goals)
    save_state(**changes)


def app_state():
    st = load_state()
    last = st.get("lastCharacterKey")
    if isinstance(last, dict) and last.get("name"):
        _, prof = find_profile((last.get("region") or "nae").lower(), last.get("serverId"), last.get("name"))
        if not prof or not prof.get("history"):
            last = None
    else:
        last = None
    if last is None:
        # fall back to the most recently updated saved character
        profs = [x for x in list_profiles() if x.get("snapshots")]
        if profs:
            last = character_key(profs[0]["region"], profs[0]["serverId"], profs[0]["name"])
    return {"ok": True, "version": VERSION, "lastCharacterKey": last, "goals": st.get("goals") or [],
            "stigmaPatchVersion": STIGMA_PATCH_VERSION}


# --------------------------------------------------------------------------
# All Stigmas Maxed (Lv. 20) toggle
# --------------------------------------------------------------------------
def stigma_max_status(prof):
    ovs = (prof or {}).get("overrides") or {}
    checked = bool(ovs.get("allStigmasMaxed"))
    patch = ovs.get("allStigmasMaxedPatch")
    active = checked and patch == STIGMA_PATCH_VERSION
    return {"checked": checked, "active": active, "patch": patch,
            "currentPatch": STIGMA_PATCH_VERSION,
            "needsReconfirm": checked and patch != STIGMA_PATCH_VERSION,
            "maxLevel": STIGMA_MAX_LEVEL}


def apply_stigma_max(snap, prof):
    """Return a snapshot view where every stigma is treated as Lv. 20 when the toggle is
    active for the current stigma patch. The saved history itself is never modified."""
    status = stigma_max_status(prof)
    if not status["active"]:
        return snap, status
    view = json.loads(json.dumps(snap))
    view["_stigmasMaxed"] = True
    for sk in view.get("skills") or []:
        if sk.get("category") == "Dp":
            sk["apiLevel"] = sk.get("level")
            if (sk.get("level") or 0) < STIGMA_MAX_LEVEL:
                sk["level"] = STIGMA_MAX_LEVEL
            sk["maxedByToggle"] = True
    return view, status


def set_stigmas_maxed(body):
    region = (body.get("region") or "nae").lower()
    server_id = body.get("serverId")
    name = body.get("name")
    if not (server_id and name):
        raise ApiError("Missing character.", 400)
    on = bool(body.get("allStigmasMaxed", True))
    with PROFILE_LOCK:
        path, prof = find_profile(region, server_id, name)
        if not prof:
            raise ApiError("Analyze this character first.", 404)
        ovs = prof.get("overrides") or {}
        if on:
            ovs["allStigmasMaxed"] = True
            ovs["allStigmasMaxedPatch"] = STIGMA_PATCH_VERSION
            ovs["allStigmasMaxedAt"] = now_iso()
        else:
            for k in ("allStigmasMaxed", "allStigmasMaxedPatch", "allStigmasMaxedAt"):
                ovs.pop(k, None)
        prof["overrides"] = ovs
        save_profile(path, prof)
    return recompute_saved({"region": region, "serverId": server_id, "name": name, "goals": body.get("goals")})


# --------------------------------------------------------------------------
# Active skills / passives / stigmas (Preset 2 / 3 selection)
# --------------------------------------------------------------------------
# PlayNC and NotMeter only export Preset 1. Users who play Preset 2 (PvE) or 3 (PvP)
# tick which entries are active in their real preset; the choice is stored per
# character in overrides and survives refreshes, NotMeter imports and app updates.
ACTIVE_KEYS = {"Active": "activeSkills", "Passive": "activePassives", "Dp": "activeStigmas"}


def default_active_names(snap, category):
    """API default: entries flagged Equipped in Preset 1. Passives are never flagged
    equipped by the API, so every learned passive counts as active until customized."""
    items = [x for x in (snap or {}).get("skills") or [] if x.get("category") == category and x.get("name")]
    eq = [x["name"] for x in items if x.get("equipped")]
    if category == "Passive" and not eq:
        return [x["name"] for x in items if (x.get("level") or 0) > 0]
    return eq


def active_selection(snap, prof):
    ovs = (prof or {}).get("overrides") or {}
    out = {}
    for cat, key in ACTIVE_KEYS.items():
        stored = ovs.get(key)
        customized = isinstance(stored, list)
        names = [n for n in stored if isinstance(n, str)] if customized else default_active_names(snap, cat)
        out[cat] = {"names": names, "customized": customized}
    return out


def apply_active_selection(snap, prof):
    """Return a snapshot view with an 'active' flag on every skill / passive / stigma."""
    sel = active_selection(snap, prof)
    view = json.loads(json.dumps(snap))
    sets = {c: set(v["names"]) for c, v in sel.items()}
    for x in view.get("skills") or []:
        c = x.get("category")
        if c in sets:
            x["active"] = x.get("name") in sets[c]
    view["_activeSel"] = sel
    return view, sel


SKILL_LEVEL_CAP = 40


def skill_level_key(cat, name):
    return "%s|%s" % (cat, name)


def apply_skill_levels(snap, prof):
    """Manual skill / passive / stigma level overrides win over the auto-populated
    PlayNC / NotMeter level (and over All Stigmas Maxed)."""
    levels = ((prof or {}).get("overrides") or {}).get("skillLevels") or {}
    view = json.loads(json.dumps(snap))
    applied = {}
    for sk in view.get("skills") or []:
        k = skill_level_key(sk.get("category"), sk.get("name"))
        sk["autoLevel"] = sk.get("level")
        if k in levels and isinstance(levels[k], int):
            sk["level"] = levels[k]
            sk["manualLevel"] = True
            applied[k] = levels[k]
    return view, applied


def set_skill_level(body):
    region = (body.get("region") or "nae").lower()
    server_id = body.get("serverId")
    name = body.get("name")
    cat = body.get("category")
    if not (server_id and name):
        raise ApiError("Missing character.", 400)
    if cat not in ACTIVE_KEYS:
        raise ApiError("Unknown skill category.", 400)
    with PROFILE_LOCK:
        path, prof = find_profile(region, server_id, name)
        if not prof or not prof.get("history"):
            raise ApiError("Analyze this character first.", 404)
        ovs = prof.get("overrides") or {}
        levels = dict(ovs.get("skillLevels") or {})
        if body.get("reset"):
            levels = {k: v for k, v in levels.items() if not k.startswith(cat + "|")}
        else:
            skill = body.get("skill")
            if not skill:
                raise ApiError("Missing skill name.", 400)
            k = skill_level_key(cat, skill)
            if body.get("level") is None or body.get("auto"):
                levels.pop(k, None)
            else:
                try:
                    lvl = int(body.get("level"))
                except (TypeError, ValueError):
                    raise ApiError("Level must be a number.", 400)
                if lvl < 1 or lvl > SKILL_LEVEL_CAP:
                    raise ApiError("Level out of range.", 400)
                levels[k] = lvl
        if levels:
            ovs["skillLevels"] = levels
        else:
            ovs.pop("skillLevels", None)
        prof["overrides"] = ovs
        save_profile(path, prof)
    return recompute_saved({"region": region, "serverId": server_id, "name": name, "goals": body.get("goals")})


def set_active_skill(body):
    region = (body.get("region") or "nae").lower()
    server_id = body.get("serverId")
    name = body.get("name")
    cat = body.get("category")
    if not (server_id and name):
        raise ApiError("Missing character.", 400)
    if cat not in ACTIVE_KEYS:
        raise ApiError("Unknown skill category.", 400)
    key = ACTIVE_KEYS[cat]
    with PROFILE_LOCK:
        path, prof = find_profile(region, server_id, name)
        if not prof or not prof.get("history"):
            raise ApiError("Analyze this character first.", 404)
        snap = prof["history"][-1]
        ovs = prof.get("overrides") or {}
        if body.get("reset"):
            ovs.pop(key, None)
            lv = dict(ovs.get("skillLevels") or {})
            lv = {k: v for k, v in lv.items() if not k.startswith(cat + "|")}
            if lv:
                ovs["skillLevels"] = lv
            else:
                ovs.pop("skillLevels", None)
        else:
            skill = body.get("skill")
            if not skill:
                raise ApiError("Missing skill name.", 400)
            stored = ovs.get(key)
            cur = [n for n in stored if isinstance(n, str)] if isinstance(stored, list) else default_active_names(snap, cat)
            if body.get("active", True):
                if skill not in cur:
                    cur.append(skill)
            else:
                cur = [n for n in cur if n != skill]
            ovs[key] = cur
        prof["overrides"] = ovs
        save_profile(path, prof)
    return recompute_saved({"region": region, "serverId": server_id, "name": name, "goals": body.get("goals")})


# --------------------------------------------------------------------------
# Diff
# --------------------------------------------------------------------------
def diff_snapshots(prev, cur, prev_done, cur_done, titles):
    if not prev:
        return None
    changes = []

    def add(kind, text):
        changes.append({"kind": kind, "text": text})

    pg = {g["slot"]: g for g in prev.get("gear") or []}
    for g in cur.get("gear") or []:
        o = pg.get(g["slot"])
        label = g["slotLabel"]
        if not o:
            add("gear", "%s: equipped %s" % (label, g["name"]))
            continue
        if o.get("name") != g.get("name"):
            add("gear", "%s: %s \u2192 %s" % (label, o.get("name"), g.get("name")))
        if (g.get("enchant") or 0) > (o.get("enchant") or 0):
            add("enchant", "%s: %s +%s \u2192 +%s" % (label, g["name"], o.get("enchant"), g.get("enchant")))
        elif (g.get("enchant") or 0) < (o.get("enchant") or 0) and o.get("name") == g.get("name"):
            add("down", "%s: enchant +%s \u2192 +%s" % (label, o.get("enchant"), g.get("enchant")))
        if (g.get("exceed") or 0) > (o.get("exceed") or 0):
            add("enchant", "%s: Amplify %s \u2192 %s" % (label, o.get("exceed"), g.get("exceed")))
        os_ = sorted((s.get("name") or "") + (s.get("value") or "") for s in o.get("stones") or [])
        ns_ = sorted((s.get("name") or "") + (s.get("value") or "") for s in g.get("stones") or [])
        if os_ != ns_ and g.get("detailLoaded") and o.get("detailLoaded", True):
            add("stones", "%s: manastones/soulstones changed (%d \u2192 %d filled)" % (label, len(os_), len(ns_)))
        ot = sorted(t.get("name") or "" for t in o.get("theostones") or [])
        nt = sorted(t.get("name") or "" for t in g.get("theostones") or [])
        if ot != nt:
            add("stones", "%s: Theostone %s \u2192 %s" % (label, ", ".join(ot) or "none", ", ".join(nt) or "none"))
    cg = {g["slot"] for g in cur.get("gear") or []}
    for slot, o in pg.items():
        if slot not in cg:
            add("gear", "%s: %s unequipped" % (o.get("slotLabel", slot), o.get("name")))

    ps = {(s["category"], s["name"]): s for s in prev.get("skills") or []}
    for s in cur.get("skills") or []:
        o = ps.get((s["category"], s["name"]))
        if o and s["level"] > o["level"]:
            kind = "stigma" if s["category"] == "Dp" else "skill"
            add(kind, "%s%s: Lv.%s \u2192 Lv.%s" % ("Stigma " if kind == "stigma" else "", s["name"], o["level"], s["level"]))
        if o and s["equipped"] != o["equipped"] and s["category"] == "Dp":
            add("stigma", "Stigma %s %s" % (s["name"], "equipped" if s["equipped"] else "unequipped"))
    pd = {b["name"]: b for b in prev.get("daevanion") or []}
    for b in cur.get("daevanion") or []:
        o = pd.get(b["name"])
        if o and b["open"] != o["open"]:
            add("daevanion", "Daevanion %s: %s \u2192 %s nodes" % (b["name"], o["open"], b["open"]))
    if prev.get("wing") != cur.get("wing"):
        add("wing", "Wings: %s \u2192 %s" % (prev.get("wing") or "none", cur.get("wing") or "none"))
    if (prev.get("titles") or {}).get("owned") != (cur.get("titles") or {}).get("owned"):
        add("title", "Titles owned: %s \u2192 %s" % ((prev.get("titles") or {}).get("owned"), (cur.get("titles") or {}).get("owned")))

    newly = [titles.get(i, i) for i in cur_done if i not in set(prev_done or [])]
    cp_delta = (cur.get("combatPower") or 0) - (prev.get("combatPower") or 0)
    il_delta = (cur.get("itemLevel") or 0) - (prev.get("itemLevel") or 0)
    return {
        "previousAt": prev.get("savedAt"),
        "currentAt": cur.get("savedAt"),
        "cpBefore": prev.get("combatPower"), "cpAfter": cur.get("combatPower"), "cpDelta": cp_delta,
        "ilvlBefore": prev.get("itemLevel"), "ilvlAfter": cur.get("itemLevel"), "ilvlDelta": il_delta,
        "changes": changes,
        "newlyCompleted": newly,
        "unchanged": not changes and cp_delta == 0 and il_delta == 0,
    }


# --------------------------------------------------------------------------
# Roadmap engine
# --------------------------------------------------------------------------
GOALS = ["dps", "tank", "pve", "pvp", "dungeon"]
GOAL_LABEL = {"dps": "Max DPS", "tank": "Tankiness / Survivability", "pve": "PvE Hard Mode", "pvp": "PvP",
              "dungeon": "Dungeon Gear Only (F2P)"}

SLOT_W = {  # dps, tank, pve, pvp
    "MainHand": (1.6, 0.6, 1.3, 1.0), "SubHand": (0.9, 1.2, 1.0, 1.0),
    "Helmet": (0.8, 1.2, 1.0, 1.0), "Shoulder": (0.8, 1.2, 1.0, 1.0), "Torso": (0.8, 1.4, 1.0, 1.0),
    "Pants": (0.8, 1.3, 1.0, 1.0), "Gloves": (0.9, 1.0, 1.0, 0.9), "Boots": (0.8, 1.0, 0.9, 1.0),
    "Cape": (0.8, 1.0, 0.9, 0.9), "Belt": (0.6, 0.7, 0.6, 0.6),
    "Necklace": (1.2, 0.6, 1.1, 0.9), "Earring1": (1.1, 0.6, 1.0, 0.9), "Earring2": (1.1, 0.6, 1.0, 0.9),
    "Ring1": (1.1, 0.6, 1.0, 0.9), "Ring2": (1.1, 0.6, 1.0, 0.9),
    "Bracelet1": (1.0, 0.8, 1.0, 0.9), "Bracelet2": (1.0, 0.8, 1.0, 0.9),
    "Amulet": (0.6, 0.6, 0.6, 0.6), "Rune1": (0.6, 0.6, 0.6, 0.6), "Rune2": (0.6, 0.6, 0.6, 0.6),
}
GROUP_W = {
    "weapon": (1.3, 0.7, 1.1, 1.0),
    "armor": (0.8, 1.3, 1.0, 1.0),
    "accessory": (1.1, 0.8, 1.0, 0.9),
}
OFFENSE_STONES = {"Attack", "Critical Hit", "Accuracy Bonus", "Damage Boost", "Weapon Damage Boost",
                  "Critical Damage Boost", "Front Attack Damage Boost", "Back Attack Damage Boost",
                  "Multi-Hit Chance", "PvE Damage Boost", "Boss Attack"}
DEFENSE_STONES = {"HP", "Defense", "Block", "Critical Hit Resist", "Evasion Bonus", "Damage Tolerance",
                  "PvE Defense", "Boss Defense"}
PVP_OFF_STONES = {"PvP Attack", "PvP Critical Hit", "PvP Damage Boost", "PvP Accuracy"}
PVP_DEF_STONES = {"PvP Defense", "PvP Damage Tolerance", "PvP Critical Hit Resist", "PvP Evasion"}
STIGMA_W = {
    "Battlefield Banner": (1.4, 0.8, 1.3, 0.8),
    "Empyrean Lord's Punishment": (1.5, 0.5, 1.2, 0.8),
    "Doom Shield": (0.5, 1.5, 1.0, 1.2),
    "Noble Armor": (0.5, 1.5, 1.0, 1.2),
    "Shield of Protection": (0.5, 1.5, 1.0, 1.2),
    "Taunt": (0.6, 1.3, 1.1, 1.0),
    "Nezekan's Shield": (0.5, 1.2, 0.9, 1.0),
    "Second Skin": (0.5, 1.2, 0.8, 1.0),
    "Grapple": (0.7, 0.6, 0.6, 1.4),
}
DAEV_W = {
    "Ariel": (1.2, 0.8, 1.5, 0.5),
    "Marchutan": (1.4, 0.7, 1.3, 0.7),
    "Azphel": (0.6, 0.9, 0.4, 1.6),
    "Zikel": (1.0, 1.3, 1.0, 1.0),
    "Nezekan": (1.0, 0.8, 1.0, 0.9),
    "Vaizel": (1.0, 0.8, 1.0, 0.9),
    "Triniel": (1.0, 0.9, 1.0, 1.0),
}
STIGMA_NOTE = ("PlayNC & NotMeter only export Skill/Stigma Preset 1. If you use Preset 2 or 3 for PvE/PvP, "
               "check which skills, passives, and stigmas are active below (or use All Stigmas Maxed).")


def catalog_lookup(name):
    cat = BENCH.get("itemCatalog") or {}
    if name in cat:
        return cat[name]
    n = norm_item(name)
    for k, v in cat.items():
        if norm_item(k) == n:
            return v
    return None


def acquisition_for(target, current_sources=None):
    fam = BENCH["acquisition"]["families"]
    lad = BENCH["acquisition"]["dragonLordLadder"]
    t = target or ""
    if "Dragon Lord" in t:
        return {"where": "Crafting \u2013 Dragon Lord ladder (Transfer Crafting / upcrafting)",
                "how": lad["how"] + " Materials: " + lad["materials"],
                "ladder": True}
    for key, val in fam.items():
        if key.lower() in t.lower():
            return {"where": val["where"], "how": val["how"], "ladder": False}
    c = catalog_lookup(t)
    if c and c.get("sources"):
        return {"where": ", ".join(c["sources"]) + " (PlayNC item sources)",
                "how": "PlayNC lists this item's sources as: " + ", ".join(c["sources"]) + ".", "ladder": False}
    if current_sources:
        return {"where": ", ".join(current_sources) + " (PlayNC item sources)",
                "how": "PlayNC lists the sources as: " + ", ".join(current_sources) + ".", "ladder": False}
    return {"where": "See in-game item tooltip", "how": "No verified source is bundled for this item; check the item's source list in the in-game tooltip.", "ladder": False}


def fmt_item(g):
    if not g:
        return "Empty"
    s = g["name"]
    if g.get("enchant"):
        s += " +%d" % g["enchant"]
    if g.get("exceed"):
        s += " (Amp %d)" % g["exceed"]
    return s


def stone_targets(bench, group, goals):
    goals = [g for g in goals or [] if g in ("dps", "tank", "pve", "pvp")]
    rows = ((bench or {}).get("manastones") or {}).get(group) or []
    base = [r[0] for r in rows]
    dps_list = [s for s in base if s in OFFENSE_STONES] or ["Attack", "Critical Hit", "Accuracy Bonus"]
    tank_list = [s for s in base if s in DEFENSE_STONES] or ["HP", "Defense", "Block"]
    pvp_list = ["PvP Critical Hit", "PvP Attack", "PvP Damage Boost", "Critical Hit Resist", "HP"]
    if not goals:
        return base[:4] or dps_list
    out = []
    for g in goals:
        lst = {"dps": dps_list, "tank": tank_list, "pve": dps_list, "pvp": pvp_list}[g]
        for s in lst:
            if s not in out:
                out.append(s)
    return out[:5]


def theo_targets(bench, goals):
    goals = [g for g in goals or [] if g in ("dps", "tank", "pve", "pvp")]
    rows = (bench or {}).get("theostones") or []
    if not rows:
        return []
    if "pvp" in goals and not ({"dps", "pve"} & set(goals)):
        cc = [r for r in rows if re.search(r"Seal|Paralyze|Stun|Root|Silence", r.get("effect") or "")]
        return [r["name"] for r in (cc or rows)[:3]]
    if {"dps", "pve"} & set(goals) and "pvp" not in goals:
        dmg = [r for r in rows if "damage" in (r.get("effect") or "").lower()]
        rest = [r for r in rows if r not in dmg]
        return [r["name"] for r in (dmg + rest)[:3]]
    return [r["name"] for r in rows[:3]]


# --------------------------------------------------------------------------
# Dungeon Gear Only (F2P): dungeon / drop alternatives to crafted Dragon Lord BiS
# --------------------------------------------------------------------------
# Every dungeon / drop item below is a real item that appears in benchmarks.json
# (leaderboard BiS picks, top-player alternatives, or the bundled item catalog).
DROP_FAMILIES = ("Ancient Spirit", "Nuakum", "Durvati", "Kromede", "Bakarma", "Ludra", "Abyssal Bracelet")
DROP_LEVELS = {"Ancient Spirit": 110, "Durvati": 98, "Afflicted Bakarma": 98, "Nuakum": 86,
               "Enraged Kromede": 86, "Ludra": 86, "Abyssal Bracelet": 70}
# Used only when a class's own leaderboard alternatives list no dungeon / drop item for the slot.
SLOT_DROP_FALLBACK = {
    "SubHand": "Nuakum Guard",
    "Helmet": "Ancient Spirit Helm",
    "Shoulder": "Ancient Spirit Pauldrons",
    "Torso": "Ancient Spirit Breastplate",
    "Pants": "Nuakum Greaves",
    "Gloves": "Nuakum Gloves",
    "Boots": "Nuakum Boots",
    "Cape": "Durvati Cloak",
    "Necklace": "Enraged Kromede Necklace",
    "Earring1": "Afflicted Bakarma Earrings",
    "Earring2": "Afflicted Bakarma Earrings",
    "Ring1": "Enraged Kromede Ring",
    "Ring2": "Enraged Kromede Ring",
}
CRAFTED_NOTE = "Crafted gear is long-term BiS"


def is_crafted_item(name):
    return "Dragon Lord" in (name or "")


def is_drop_item(name):
    n = name or ""
    return any(f.lower() in n.lower() for f in DROP_FAMILIES)


def drop_level(name):
    c = catalog_lookup(name) or {}
    if c.get("itemLevel"):
        return c["itemLevel"]
    for fam, lvl in DROP_LEVELS.items():
        if fam.lower() in (name or "").lower():
            return lvl
    return None


def dungeon_target_for(slot, b, race=None):
    """Best real dungeon / drop item for a slot whose leaderboard BiS is crafted, or None."""
    if not b or not is_crafted_item(b.get("item")):
        return None
    best = None
    for a in b.get("alts") or []:
        nm, pct = parse_alt(a)
        if pct is None:
            mm = re.match(r"^(.*?)\s+(\d+)%\s*$", nm)
            if mm:
                nm, pct = mm.group(1).strip(), int(mm.group(2))
        if not is_drop_item(nm):
            continue
        key = (drop_level(nm) or 0, pct or 0)
        if best is None or key > best[0]:
            best = (key, nm, pct)
    if best:
        name, pct, src = best[1], best[2], "alt"
    else:
        name, pct, src = SLOT_DROP_FALLBACK.get(slot), None, "catalog"
    if not name:
        return None
    return {"item": faction_item(name, race), "raw": name, "pct": pct, "from": src,
            "itemLevel": drop_level(name)}


def dungeon_mode_for_slot(slot, g, b, goals, crafted_slots, race=None):
    """Return (dungeon target dict, crafted override?) when this slot should show the F2P footer."""
    if "dungeon" not in (goals or []):
        return None, False
    dt = dungeon_target_for(slot, b, race)
    if not dt:
        return None, False
    cur_name = (g or {}).get("name") or ""
    cur_level = (g or {}).get("itemLevel")
    if is_crafted_item(cur_name) and cur_level and dt.get("itemLevel") and cur_level >= dt["itemLevel"]:
        return None, False  # already wearing crafted gear at or above the dungeon target: no downgrade
    return dt, slot in (crafted_slots or [])


def build_candidates(snap, bench, goals=None, crafted_slots=None):
    race = snap.get("raceName")
    gear = {g["slot"]: g for g in snap["gear"]}
    cands = []
    bis = (bench or {}).get("bisGear") or {}

    # ---- gear slots ----
    for slot in SLOT_ORDER:
        if slot.startswith("Arcana"):
            continue
        g = gear.get(slot)
        bkey = SLOT_BENCH.get(slot)
        b = bis.get(bkey) if bkey else None
        label = SLOT_LABEL.get(slot, slot)
        w = SLOT_W.get(slot, (1, 1, 1, 1))
        if b:
            target = faction_item(b["item"], race)
            alts = []
            for a in b.get("alts") or []:
                fa = faction_item(parse_alt(a)[0], race)
                if norm_item(fa) != norm_item(target) and fa not in alts:
                    alts.append(fa)
            tcat = catalog_lookup(b["item"]) or {}
            t_level = tcat.get("itemLevel")
            avg_ench = b.get("avgEnchant")
            crafted_bis = target
            dt, crafted_override = dungeon_mode_for_slot(slot, g, b, goals, crafted_slots, race)
            dungeon_pick = bool(dt) and not crafted_override
            if dungeon_pick:
                target = dt["item"]
                alts = [a for a in alts if norm_item(a) != norm_item(target)]
                tcat = catalog_lookup(dt["raw"]) or {}
                t_level = dt.get("itemLevel")
                avg_ench = None
            accepted = {norm_item(target)} | {norm_item(a) for a in alts}
            cur_level = (g or {}).get("itemLevel")
            same = bool(g) and norm_item(g["name"]) == norm_item(target)
            is_alt = bool(g) and norm_item(g["name"]) in accepted
            higher = bool(g) and t_level and cur_level and cur_level >= t_level
            # An alternative only counts as done if it is at least the benchmark item's tier.
            matches = same or (is_alt and (higher or not (t_level and cur_level)))
            if dungeon_pick:
                # Dungeon priority: the dungeon / drop target (or anything at its tier or higher) counts as done.
                accepted = {norm_item(target)}
                same = bool(g) and norm_item(g["name"]) == norm_item(target)
                matches = same
            if not g or not (matches or higher):
                gap = 1.0
                if t_level and cur_level:
                    gap = max(0.25, min(1.5, (t_level - cur_level) / 16.0 + 0.35))
                elif not g:
                    gap = 1.5
                acq = acquisition_for(dt["raw"] if dungeon_pick else b["item"])
                tgt = target + (" +%s" % (int(round(avg_ench)) if avg_ench else "")) if avg_ench else target
                cands.append({
                    "id": "gear:" + slot, "kind": "gear", "slot": slot, "slotLabel": label,
                    "title": "Upgrade %s \u2192 %s" % (label, target),
                    "current": fmt_item(g) + ((" (item level %s)" % cur_level) if cur_level else ""),
                    "target": tgt + ((" (item level %s)" % t_level) if t_level else ""),
                    "currentGrade": (g or {}).get("grade"), "targetGrade": tcat.get("grade"),
                    "icon": tcat.get("icon") or (g or {}).get("icon"),
                    "why": "%s%% of the top %s %ss use %s%s." % (
                        b.get("adoptionPct"), (bench or {}).get("sampleSize") or "", (bench or {}).get("className") or "player",
                        target, (" (avg. enchant +%s)" % avg_ench) if avg_ench else "") if b.get("adoptionPct") else
                        "Most-used %s among top %s players." % (label, (bench or {}).get("className") or ""),
                    "alternatives": alts,
                    "where": acq["where"], "how": acq["how"], "ladder": acq.get("ladder", False),
                    "base": 60 * gap, "w": w,
                })
                if dt:
                    cands[-1].update({"f2p": True, "dungeonMode": dungeon_pick, "craftedOverride": crafted_override,
                                      "craftedBis": crafted_bis, "dungeonTarget": dt["item"],
                                      "craftedNote": CRAFTED_NOTE})
                if dungeon_pick:
                    cands[-1]["why"] = ("%s%% of the top %s %ss use %s as a drop alternative." % (
                        dt["pct"], (bench or {}).get("sampleSize") or "", (bench or {}).get("className") or "player", target)
                        if dt.get("pct") else "Best dungeon / drop %s used by top players." % label)
                    cands[-1]["alternatives"] = [crafted_bis] + [a for a in alts if norm_item(a) != norm_item(crafted_bis)][:2]
                continue
            # item is acceptable -> check enhancement / amplify
            match_note = "Matches the top-player pick" if norm_item(g["name"]) == norm_item(target) else (
                "Higher item level than the benchmark pick" if higher and norm_item(g["name"]) not in accepted else "Top-player alternative")
        else:
            match_note = ""
            avg_ench = None
        if not g:
            continue
        max_e = g.get("maxEnchant")
        tgt_e = None
        if avg_ench:
            tgt_e = int(math.ceil(avg_ench - 0.25))
        elif max_e:
            tgt_e = max_e
        if tgt_e and max_e:
            tgt_e = min(tgt_e, max_e)
        if tgt_e and (g.get("enchant") or 0) < tgt_e:
            diff = tgt_e - (g.get("enchant") or 0)
            cands.append({
                "id": "enchant:" + slot, "kind": "enchant", "slot": slot, "slotLabel": label,
                "title": "Enhance %s: %s +%d \u2192 +%d" % (label, g["name"], g.get("enchant") or 0, tgt_e),
                "current": "+%d" % (g.get("enchant") or 0), "target": "+%d" % tgt_e + ((" (item max +%d)" % max_e) if max_e else ""),
                "currentGrade": g.get("grade"), "icon": g.get("icon"),
                "why": (match_note + ". " if match_note else "") + "Top players average +%s on this slot." % avg_ench if avg_ench else "Below this item's enhancement cap.",
                "where": "Enhancement (Enhance Stones / Kina)",
                "how": "Enhance the item in the Enhancement window. If you plan to replace this piece with a crafted Dragon Lord item, put enhancement into the crafted piece instead: upcrafting carries enhancement over.",
                "base": 9 * diff + 6, "w": w,
            })
        max_x = g.get("maxExceed")
        if max_x and (g.get("exceed") or 0) < max_x and (g.get("enchant") or 0) >= min(15, max_e or 15):
            cands.append({
                "id": "exceed:" + slot, "kind": "exceed", "slot": slot, "slotLabel": label,
                "title": "Amplify %s: %s Amp %d \u2192 %d" % (label, g["name"], g.get("exceed") or 0, max_x),
                "current": "Amp %d" % (g.get("exceed") or 0), "target": "Amp %d" % max_x,
                "currentGrade": g.get("grade"), "icon": g.get("icon"),
                "why": "Amplify adds extra stats once enhancement is high.",
                "where": "Enhancement \u2192 Amplify (Amplify Stones)",
                "how": "Use the Amplify tab in the Enhancement window. Amplify progress carries over through Transfer Crafting upcraft.",
                "base": 6 * (max_x - (g.get("exceed") or 0)) + 3, "w": tuple(x * 0.8 for x in w),
            })

    # ---- manastones / soulstones ----
    groups = {"weapon": [], "armor": [], "accessory": []}
    for g in snap["gear"]:
        if not g.get("detailLoaded"):
            continue
        if g["slot"] in WEAPON_SLOTS:
            groups["weapon"].append(g)
        elif g["slot"] in ARMOR_SLOTS:
            groups["armor"].append(g)
        elif g["slot"] in ACCESSORY_SLOTS:
            groups["accessory"].append(g)
    sysinfo = BENCH["acquisition"]["systems"]
    for grp, items in groups.items():
        total = sum(i.get("stoneSlots") or 0 for i in items)
        if not total:
            continue
        stones = [s for i in items for s in i.get("stones") or []]
        empty = total - len(stones)
        cands.append({
            "id": "stones:" + grp, "kind": "stones", "group": grp,
            "slotLabel": {"weapon": "Weapon & Off-hand", "armor": "Armor", "accessory": "Accessories"}[grp],
            "title": "", "stones": stones, "empty": empty, "total": total,
            "where": sysinfo["manastones"]["where"], "how": sysinfo["manastones"]["how"],
            "base": 0, "w": GROUP_W[grp],
            "stoneWord": "Soulstones" if grp == "accessory" else "Manastones",
        })

    # ---- theostones ----
    theo_items = [g for g in snap["gear"] if g["slot"] in WEAPON_SLOTS and g.get("detailLoaded")]
    if theo_items:
        cur = [(g["slotLabel"], t["name"]) for g in theo_items for t in g.get("theostones") or []]
        slots = sum(g.get("theoSlots") or 0 for g in theo_items)
        cands.append({
            "id": "theo", "kind": "theo", "slotLabel": "Weapon & Off-hand",
            "currentList": cur, "slots": slots,
            "where": sysinfo["theostones"]["where"], "how": sysinfo["theostones"]["how"],
            "base": 0, "w": (1.0, 0.7, 0.9, 1.2),
        })

    # ---- arcana ----
    arc = [g for g in snap["gear"] if g["slot"].startswith("Arcana")]
    if arc or bis.get("Arcana"):
        punish = [g for g in arc if "Punishment" in (g.get("name") or "")]
        scales = any(g["slot"] == "Arcana6" for g in arc)
        low = [g for g in arc if (g.get("enchant") or 0) < 5 and (g.get("grade") == "Unique")]
        if len(punish) < 4 or not scales or low:
            acq = BENCH["acquisition"]["families"]["Punishment"]
            cands.append({
                "id": "arcana", "kind": "arcana", "slotLabel": "Arcana",
                "title": "Arcana: build the Punishment (Punishing Overture) setup",
                "current": "%d/6 cards, %d Punishment card%s%s" % (len(arc), len(punish), "" if len(punish) == 1 else "s",
                                                                 "" if scales else ", Scales slot empty"),
                "target": "4 Punishment cards incl. Scales of Punishment (+ Vigor pair), Unique cards at +5",
                "currentGrade": None,
                "why": "Top Templars run Scales of Punishment (85%), Bell of Punishment (83%) and Mirror of Punishment (73%)." if (bench or {}).get("className") == "Templar"
                       else "Punishment cards are the most-used Season 2 Arcana among top players.",
                "where": acq["where"], "how": acq["how"] + (" %d Unique card(s) are below +5." % len(low) if low else ""),
                "base": 22 + 6 * max(0, 4 - len(punish)) + (8 if not scales else 0) + 2 * len(low),
                "w": (1.1, 0.8, 1.2, 0.6),
                "pvpAlt": "For PvP, top setups lean on Protection / Indomitability cards instead.",
            })

    # ---- wings ----
    bw = bis.get("Wings")
    if bw and snap.get("wing") and norm_item(snap.get("wing")) != norm_item(bw["item"]):
        acq = BENCH["acquisition"]["families"].get(bw["item"], {"where": "See in-game", "how": ""})
        cands.append({
            "id": "wings", "kind": "wings", "slotLabel": "Wings",
            "title": "Wings \u2192 %s" % bw["item"],
            "current": snap.get("wing"), "target": bw["item"],
            "why": "%s%% of top %s players use %s." % (bw.get("adoptionPct"), bench.get("className"), bw["item"]) if bw.get("adoptionPct") else "",
            "where": acq["where"], "how": acq["how"],
            "base": 18, "w": (0.9, 0.8, 1.2, 0.6),
        })

    # ---- stigmas ----
    stig = (bench or {}).get("stigmaAvgLevels") or {}
    dp = {s["name"]: s for s in snap["skills"] if s["category"] == "Dp"}
    stigmas_maxed = bool(snap.get("_stigmasMaxed"))
    active_sel = snap.get("_activeSel") or {}
    stig_sel = active_sel.get("Dp") or {}
    for name, sb in stig.items():
        s = dp.get(name)
        cur = s["level"] if s else 0
        avg = sb.get("avgLv") or 0
        target = int(round(avg))
        if cur >= target or target <= 0:
            continue
        if stigmas_maxed:
            continue  # "All Stigmas Maxed (Lv. 20)" is ticked for this stigma patch
        if stig_sel.get("customized") and name not in (stig_sel.get("names") or []):
            continue  # user marked this stigma inactive in their real preset
        if sb.get("pct") is not None and sb.get("pct") < 50:
            continue  # niche stigma for this class's top players
        cands.append({
            "id": "stigma:" + name, "kind": "stigma", "slotLabel": "Stigma",
            "title": "Stigma: %s Lv.%d \u2192 Lv.%d" % (name, cur, target),
            "current": "Lv.%d (PlayNC API)%s" % (cur, "" if (s and s.get("active", s.get("equipped"))) else ", not active"),
            "target": "Lv.%d (top-player average %.1f)" % (target, avg),
            "why": "%s%% of top players use it, average Lv. %.1f." % (sb.get("pct"), avg) if sb.get("pct") else "",
            "where": sysinfo["stigmas"]["where"], "how": sysinfo["stigmas"]["how"],
            "base": 7 * (target - cur) + 8, "w": STIGMA_W.get(name, (1, 1, 1, 1)),
            "note": STIGMA_NOTE,
        })

    # ---- soul imprint ----
    for g in snap["gear"]:
        sr = g.get("soulRate")
        if sr is None or g["slot"].startswith("Arcana") or sr >= 100:
            continue
        low = sr < SOUL_LOW_THRESHOLD
        soul_lines = ", ".join("%s %s" % (x.get("name"), x.get("value") or "") for x in g.get("subStats") or [])
        ench = (" +" + str(g["enchant"])) if g.get("enchant") else ""
        cands.append({
            "id": "soul:" + g["slot"], "kind": "soul", "slotLabel": g["slotLabel"],
            "title": "Soul Imprint: %s%s is at %s%%" % (g["name"], ench, ("%g" % sr)),
            "current": "Soul Imprint %s%%" % ("%g" % sr),
            "target": "Soul Imprint 100%",
            "why": ("Low Soul Imprint - well below 100%, so this piece's soul-bound stats are only partly realised."
                    if low else "Soul Imprint is not complete yet.") + ((" Current soul stats: %s." % soul_lines) if soul_lines else ""),
            "where": "Soul Binding on this item (Enhancement)",
            "how": "Raise the Soul Imprint (Soul Binding) percentage on this piece. Soul Binding carries over when you upcraft (Transfer Crafting) up the Dragon Lord ladder.",
            "base": (100 - sr) * (0.55 if low else 0.25) + (6 if low else 1),
            "w": SLOT_W.get(g["slot"], (1, 1, 1, 1)),
            "soulRate": sr, "low": low,
        })

    # ---- daevanion ----
    davg = (bench or {}).get("daevanionAvgNodes") or {}
    for b in snap["daevanion"]:
        avg = davg.get(b["name"])
        total = b.get("total") or 0
        unopened = max(0, total - (b["open"] or 0))
        if avg is not None and b["open"] < avg:
            gap = avg - b["open"]
        elif unopened > 0 and snap.get("source") == "notmeter":
            gap = 0
        else:
            continue
        cands.append({
            "id": "daev:" + b["name"], "kind": "daevanion", "slotLabel": "Daevanion",
            "title": ("Daevanion %s board: %d \u2192 %d nodes" % (b["name"], b["open"], avg)) if gap else ("Daevanion %s board: %d of %d nodes unopened" % (b["name"], unopened, total)),
            "current": "%d / %d nodes" % (b["open"], b["total"]),
            "target": ("%d nodes (top-player average) of %d" % (avg, b["total"])) if gap else "%d / %d nodes (board complete)" % (total, total),
            "why": (("%d nodes behind the top-player average. " % gap) if gap else "At or above the top-player average, but not complete. ")
                   + "%d of %d nodes still unopened on this board." % (unopened, total),
            "where": {"Ariel": "Expeditions (Ariel Fragments)", "Azphel": "Chaotic Lower Reshanta / Abyss Trade Shop",
                      "Marchutan": "Cradle of Nihility (Conquest)"}.get(b["name"], "Daevanion Crystals (quests, sealed dungeons, shops)"),
            "how": sysinfo["daevanion"].get(b["name"], "Spend Daevanion Crystals on this board."),
            "base": (2.2 * gap + 6) if gap else min(8.0, 1.5 + unopened * 0.05), "w": DAEV_W.get(b["name"], (1, 1, 1, 1)),
        })

    # ---- skills ----
    sk = {s["name"]: s for s in snap["skills"] if s["category"] in ("Active", "Passive")}
    active_sel = snap.get("_activeSel") or {}
    for cat, key in (("Active", "activeSkills"), ("Passive", "passiveSkills")):
        cat_sel = active_sel.get(cat) or {}
        for name, avg in ((bench or {}).get(key) or {}).items():
            s = sk.get(name)
            if not s:
                continue
            if cat_sel.get("customized") and name not in (cat_sel.get("names") or []):
                continue  # user marked this skill inactive in their real preset
            target = int(math.floor(avg))
            if s["level"] >= target or avg - s["level"] < 2:
                continue
            cands.append({
                "id": "skill:" + name, "kind": "skill", "slotLabel": cat + " skill",
                "title": "%s skill: %s Lv.%d \u2192 Lv.%d" % (cat, name, s["level"], target),
                "current": "Lv.%d" % s["level"], "target": "Lv.%d (top-player average %.1f)" % (target, avg),
                "why": "Top players average Lv. %.1f." % avg,
                "where": sysinfo["skills"]["where"], "how": sysinfo["skills"]["how"],
                "base": 3 * (target - s["level"]) + 2,
                "w": (1.1, 0.7, 1.0, 0.9) if cat == "Active" else (0.9, 1.0, 0.9, 0.9),
            })
    return cands


def finalize_stones(c, goals):
    """Fill goal-dependent fields for manastone/theostone candidates. Returns False if complete."""
    bench = c.pop("_bench", None)
    if c["kind"] == "stones":
        targets = stone_targets(bench, c["group"], goals)
        tset = set(targets)
        good = [s for s in c["stones"] if s.get("name") in tset]
        off = [s for s in c["stones"] if s.get("name") not in tset]
        bad = c["empty"] + len(off)
        if bad == 0:
            return False
        word = c["stoneWord"]
        c["title"] = "%s: %s" % (word, c["slotLabel"])
        c["current"] = "%d/%d slots filled; %d on-goal (%s)" % (len(c["stones"]), c["total"], len(good), ", ".join(targets))
        c["target"] = "All %d slots with %s" % (c["total"], " / ".join(targets))
        c["offList"] = ["%s %s" % (s.get("name"), s.get("value") or "") for s in off]
        c["why"] = "%d empty slot(s) and %d stone(s) outside your goal stats." % (c["empty"], len(off))
        c["base"] = 5.0 * bad + 4
        c["targets"] = targets
    elif c["kind"] == "theo":
        targets = theo_targets(bench, goals)
        names = [n for _, n in c["currentList"]]
        ok = [n for n in names if n in targets]
        if targets and len(ok) >= max(1, min(c["slots"] or 1, 2)) :
            return False
        if not targets:
            return False
        c["title"] = "Theostones: engrave " + " or ".join(t.replace("Theostone: ", "") for t in targets[:2])
        c["current"] = ", ".join("%s: %s" % (sl, n.replace("Theostone: ", "")) for sl, n in c["currentList"]) or "None engraved"
        c["target"] = " / ".join(targets)
        c["why"] = "Most-used Theostones among top players" + (" (PvP favours control effects; PvE favours damage effects)." if True else "")
        c["base"] = 20 + 6 * max(0, (c["slots"] or 1) - len(ok))
    return True


def goal_multiplier(w, goals):
    idx = {"dps": 0, "tank": 1, "pve": 2, "pvp": 3}
    goals = [g for g in goals or [] if g in idx]
    if not goals:
        return sum(w) / 4.0
    return sum(w[idx[g]] for g in goals) / len(goals)


def compute_roadmap(snap, bench, goals, overrides, crafted_slots=None):
    goals = [g for g in goals if g in GOALS]
    cands = build_candidates(snap, bench, goals, crafted_slots)
    overrides = overrides or {}
    open_items, done_items = [], []
    for c in cands:
        c["_bench"] = bench
        if c["kind"] in ("stones", "theo"):
            if not finalize_stones(c, goals):
                c.pop("_bench", None)
                continue
        c.pop("_bench", None)
        score = c["base"] * goal_multiplier(c["w"], goals)
        if c["kind"] == "arcana" and "pvp" in goals and not ({"dps", "pve"} & set(goals)):
            c["why"] = (c.get("why") or "") + " " + c.get("pvpAlt", "")
        c["score"] = round(score, 2)
        ov = overrides.get(c["id"])
        if ov:
            c["overridden"] = True
            c["overrideAt"] = ov.get("at") if isinstance(ov, dict) else None
            done_items.append(c)
        else:
            open_items.append(c)
    open_items.sort(key=lambda x: (-x["score"], x["id"]))
    total = sum(x["score"] for x in open_items) or 1.0
    peak = (bench or {}).get("combatPowerMedian") or 0
    gap = max(0, peak - (snap.get("combatPower") or 0))
    for i, c in enumerate(open_items, 1):
        c["rank"] = i
        share = c["score"] / total
        c["impactShare"] = round(share * 100, 1)
        c["impactCp"] = int(round(gap * share))
        c["impactLabel"] = "High" if share >= 0.08 else "Medium" if share >= 0.035 else "Low"
        c.pop("w", None)
        c.pop("stones", None) if c["kind"] != "stones" else None
    for c in done_items:
        c.pop("w", None)
    return open_items, done_items, goals


def stat_priorities(bench, goals):
    out = {}
    for grp in ("weapon", "armor", "accessory"):
        out[grp] = stone_targets(bench, grp, goals)
    out["theostones"] = theo_targets(bench, goals)
    focus = []
    if not goals or "dps" in goals:
        focus.append("Weapon & accessory upgrades, Attack / Critical Hit / Accuracy stones, Marchutan & Ariel boards")
    if "tank" in goals:
        focus.append("Armor upgrades, HP / Defense / Block stones, defensive stigmas, Zikel board")
    if "pve" in goals:
        focus.append("Hard Mode gates (220K / 240K CP), Punishment Arcana, Ariel board, Abyssal Waves Wings")
    if "pvp" in goals:
        focus.append("Azphel board, control Theostones, PvP stones, survivability stigmas")
    out["focus"] = focus
    return out


def completed_from_history(prev, cur, bench):
    """Benchmark checks that were open in prev and are satisfied in cur."""
    if not prev:
        return []
    po, _, _ = compute_roadmap(prev, bench, [], {})
    co, _, _ = compute_roadmap(cur, bench, [], {})
    cids = {c["id"] for c in co}
    return [c["title"] or c["id"] for c in po if c["id"] not in cids]


# --------------------------------------------------------------------------
# Analyze
# --------------------------------------------------------------------------
def carry_notmeter_fields(snap, region, server_id):
    """After a live PlayNC refresh, keep Soul Imprint % / sheet data that only came from a
    NotMeter import when PlayNC does not provide it, and never lower a Dp (stigma) level
    that an earlier snapshot reported higher."""
    _, prof = find_profile(region, server_id, snap.get("name"))
    hist = (prof or {}).get("history") or []
    if not hist:
        return
    prev = hist[-1]
    pg = {g["slot"]: g for g in prev.get("gear") or []}
    for g in snap["gear"]:
        o = pg.get(g["slot"])
        if o and o.get("name") == g.get("name") and g.get("soulRate") is None and o.get("soulRate") is not None:
            g["soulRate"] = o["soulRate"]
    if prev.get("sheet") and not snap.get("sheet"):
        snap["sheet"] = prev["sheet"]
    if prev.get("boards") and not snap.get("boards"):
        snap["boards"] = prev["boards"]
    ps = {(x["category"], x["name"]): x for x in prev.get("skills") or []}
    for x in snap["skills"]:
        o = ps.get((x["category"], x["name"]))
        if o and x["category"] == "Dp" and (o.get("level") or 0) > (x.get("level") or 0):
            x["level"] = o["level"]


def resolve_character(body):
    region = (body.get("region") or "nae").lower()
    cid = body.get("characterId")
    server_id = body.get("serverId")
    name = (body.get("name") or "").strip()
    if cid and server_id:
        return region, cid, server_id, name
    if not name:
        raise ApiError("Enter a character name.", 400)
    res = search_characters(name, region, server_id)
    pool = res["exact"] or []
    if server_id:
        pool = [c for c in pool if str(c["serverId"]) == str(server_id)]
    if not pool:
        if res["results"]:
            raise ApiError("No exact match for '%s'. Did you mean: %s?" % (
                name, ", ".join("%s (%s)" % (c["name"], c["serverName"]) for c in res["results"][:6])), 404)
        raise ApiError("No character named '%s' found in %s." % (name, region), 404)
    if len(pool) > 1:
        raise ApiError("MULTIPLE", 409, ) if False else ApiError("Multiple characters named '%s' were found. Pick a server." % name, 409)
    c = pool[0]
    return region, c["characterId"], c["serverId"], c["name"]


def analyze(body, record=True):
    region, cid, server_id, name = resolve_character(body)
    info, eq, details = fetch_character(region, cid, server_id)
    snap = build_snapshot(region, server_id, info, eq, details)
    carry_notmeter_fields(snap, region, server_id)
    if not snap.get("name"):
        raise ApiError("PlayNC returned no profile for this character.", 404)
    bench, bench_note = get_benchmark(snap.get("className"))
    goals = body.get("goals")
    with PROFILE_LOCK:
        path, prof = find_profile(region, server_id, snap["name"])
        prof = prof or {"region": region, "serverId": snap["serverId"], "name": snap["name"],
                        "history": [], "overrides": {}, "goals": []}
        if goals is None:
            goals = prof.get("goals") or []
        goals = [g for g in goals if g in GOALS]
        history = prof.get("history") or []
        prev = history[-1] if history else None
        overrides = prof.get("overrides") or {}
        raw_snap = snap
        snap, stigma_status = apply_stigma_max(raw_snap, prof)
        snap, active_sel = apply_active_selection(snap, prof)
        snap, manual_levels = apply_skill_levels(snap, prof)
        roadmap, manual_done, goals = compute_roadmap(snap, bench, goals, overrides, prof.get("craftedSlots"))
        open_ids_all, _, _ = compute_roadmap(snap, bench, [], {})
        newly_api = completed_from_history(prev, snap, bench)
        if record:
            history.append(raw_snap)
            prof["history"] = history[-40:]
        prof.update({"characterId": cid, "serverName": snap.get("serverName"), "className": snap.get("className"),
                     "profileImage": snap.get("profileImage"), "goals": goals, "overrides": overrides,
                     "updatedAt": snap["savedAt"]})
        save_profile(path, prof)
        snap_count = len(prof["history"])
    diff = diff_snapshots(prev, snap, [], [], {}) if prev else None
    if diff is not None:
        diff["newlyCompleted"] = newly_api
    remember_character(region, snap.get("serverId"), snap["name"], goals)
    res = assemble_result(snap, bench, bench_note, goals, roadmap, manual_done, overrides, diff,
                          prev is None, snap_count, path, prof.get("craftedSlots"))
    res["stigmaMax"] = stigma_status
    res["activeSelection"] = active_sel
    res["manualSkillLevels"] = manual_levels
    return res


def assemble_result(snap, bench, bench_note, goals, roadmap, manual_done, overrides, diff,
                    first_sync, snap_count, path, crafted_slots=None):
    gates = []
    cp = snap.get("combatPower") or 0
    gate_defs = [g for g in BENCH["gates"] if "Templar" not in (g.get("detail") or "")]
    bmed = (bench or {}).get("combatPowerMedian")
    if bmed:
        bcls = (bench or {}).get("className") or snap.get("className") or "class"
        n = (bench or {}).get("sampleSize")
        gate_defs.append({"cp": bmed, "label": ("%.1fK" % (bmed / 1000.0)),
                          "detail": "Top %s %s median (peak benchmark)" % (n if n else "", bcls)})
    for g in gate_defs:
        gates.append(dict(g, reached=cp >= g["cp"], pct=round(min(100.0, cp * 100.0 / g["cp"]), 1),
                          remaining=max(0, g["cp"] - cp)))
    peak = bmed
    return add_presentation({
        "ok": True,
        "snapshot": snap,
        "benchmark": bench,
        "benchmarkNote": bench_note,
        "goals": goals,
        "roadmap": roadmap,
        "manualDone": manual_done,
        "overrides": overrides,
        "progress": diff,
        "firstSync": first_sync,
        "snapshots": snap_count,
        "gates": gates,
        "peak": {"cp": peak, "pct": round(min(100.0, cp * 100.0 / peak), 1) if peak else None,
                 "gap": max(0, peak - cp) if peak else None},
        "statPriorities": stat_priorities(bench, goals),
        "ladder": BENCH["acquisition"]["dragonLordLadder"],
        "dungeonEntryCp": BENCH.get("dungeonEntryCp"),
        "profileFile": path.name,
        "savedAt": snap["savedAt"],
        "craftedSlots": list(crafted_slots or []),
    })


def set_override(body):
    region = (body.get("region") or "nae").lower()
    server_id = body.get("serverId")
    name = body.get("name")
    oid = body.get("id")
    done = bool(body.get("done", True))
    if not (server_id and name and oid):
        raise ApiError("Missing character or upgrade id.", 400)
    with PROFILE_LOCK:
        path, prof = find_profile(region, server_id, name)
        if not prof:
            raise ApiError("Analyze this character first.", 404)
        ovs = prof.get("overrides") or {}
        if done:
            ovs[oid] = {"at": now_iso(), "title": body.get("title") or oid}
        else:
            ovs.pop(oid, None)
        prof["overrides"] = ovs
        save_profile(path, prof)
    return {"ok": True, "overrides": ovs}


def set_crafted_slot(body):
    """Per-slot 'Switch to Crafted BiS' override, saved in the character's persistent profile."""
    region = (body.get("region") or "nae").lower()
    server_id = body.get("serverId")
    name = body.get("name")
    slot = body.get("slot")
    if not (server_id and name and slot):
        raise ApiError("Missing character or slot.", 400)
    if slot not in SLOT_ORDER:
        raise ApiError("Unknown gear slot.", 400)
    with PROFILE_LOCK:
        path, prof = find_profile(region, server_id, name)
        if not prof:
            raise ApiError("Analyze this character first.", 404)
        slots = [x for x in (prof.get("craftedSlots") or []) if x in SLOT_ORDER]
        if body.get("reset"):
            slots = []
        elif bool(body.get("crafted", True)):
            if slot not in slots:
                slots.append(slot)
        else:
            slots = [x for x in slots if x != slot]
        prof["craftedSlots"] = slots
        save_profile(path, prof)
    return recompute_saved({"region": region, "serverId": server_id, "name": name,
                            "goals": body.get("goals"), "noRemember": True})


def set_goals(body):
    region = (body.get("region") or "nae").lower()
    with PROFILE_LOCK:
        path, prof = find_profile(region, body.get("serverId"), body.get("name"))
        if prof:
            prof["goals"] = [g for g in body.get("goals") or [] if g in GOALS]
            save_profile(path, prof)
    return {"ok": True}


def delete_profile(body):
    with PROFILE_LOCK:
        path, prof = find_profile((body.get("region") or "nae").lower(), body.get("serverId"), body.get("name"))
        if prof and path.exists():
            path.unlink()
            return {"ok": True}
    raise ApiError("Profile not found.", 404)



# --------------------------------------------------------------------------
# NotMeter share code import (NMCHAR1. - NMCHAR5.)
# --------------------------------------------------------------------------
NM_SLOT_POS = {
    1: "MainHand", 2: "SubHand", 3: "Helmet", 4: "Shoulder", 5: "Torso", 6: "Pants",
    7: "Gloves", 8: "Boots", 10: "Necklace", 11: "Earring1", 12: "Earring2",
    13: "Ring1", 14: "Ring2", 15: "Bracelet1", 16: "Bracelet2", 17: "Belt", 19: "Cape",
    22: "Amulet", 23: "Rune1", 24: "Rune2",
    41: "Arcana1", 42: "Arcana2", 43: "Arcana3", 44: "Arcana4", 45: "Arcana5", 46: "Arcana6",
}
NM_JOBS = {  # Korean class names used inside NotMeter exports
    "수호성": "Templar", "검성": "Gladiator", "살성": "Assassin", "궁성": "Ranger",
    "마도성": "Sorcerer", "정령성": "Spiritmaster", "치유성": "Cleric", "호법성": "Chanter",
}
# Sheet.Values stat ids that line up with the PlayNC stat list
NM_SHEET_STATS = [
    ("1", "Might"), ("2", "Dexterity"), ("3", "Intelligence"), ("4", "Constitution"),
    ("5", "Precision"), ("6", "Willpower"), ("7", "Justice [Nezekan]"), ("8", "Freedom [Vaizel]"),
    ("9", "Illusion [Kaisinel]"), ("10", "Life [Yustiel]"), ("11", "Time [Siel]"),
    ("13", "Destruction [Zikel]"), ("14", "Death [Triniel]"), ("15", "Wisdom [Lumiel]"),
    ("16", "Destiny [Marchutan]"), ("17", "Space [Israphel]"),
]
SOUL_LOW_THRESHOLD = 80.0


def decode_nmchar_python(code):
    """Decode an NMCHAR share string in Python. Needs a Brotli module (optional)."""
    import base64
    import hashlib
    import struct
    code = re.sub(r"\s+", "", code or "")
    m = re.match(r"^NMCHAR([1-5])\.(.+)$", code)
    if not m:
        raise ApiError("Not a NotMeter share code (expected NMCHAR1. - NMCHAR5.).", 400)
    b64 = m.group(2).replace("-", "+").replace("_", "/")
    b64 += "=" * (-len(b64) % 4)
    try:
        raw = base64.b64decode(b64)
    except Exception:
        raise ApiError("The share code is not valid Base64.", 400)
    if len(raw) < 17:
        raise ApiError("The share code is too short.", 400)
    size = struct.unpack("<I", raw[:4])[0]
    try:
        import brotli as _brotli  # optional third-party module
    except ImportError:
        try:
            from compression import brotli as _brotli  # Python 3.14+
        except ImportError:
            raise ApiError("This Python has no Brotli module, so paste the share code into the app window instead (it decodes it there), or send the decoded JSON.", 415)
    try:
        data = _brotli.decompress(raw[16:])
    except Exception as e:
        raise ApiError("Could not decompress the share code (%s)." % e, 400)
    if len(data) != size or hashlib.sha256(data).digest()[:12] != raw[4:16]:
        raise ApiError("Share code checksum mismatch - the code looks incomplete or corrupted.", 400)
    return json.loads(data.decode("utf-8"))


def _nm_lines(lst):
    return [{"name": x.get("Name"), "value": x.get("Value")} for x in (lst or []) if isinstance(x, dict)]


def notmeter_to_snapshot(data, region, server_id):
    P = data.get("Profile") or {}
    key = P.get("Key") or {}
    gear = []
    for g in P.get("Gear") or []:
        slot = NM_SLOT_POS.get(g.get("Slot"))
        if not slot:
            continue
        d = g.get("Detail") or {}
        stones = d.get("Stones") or []
        gear.append({
            "slot": slot, "slotPos": g.get("Slot"), "slotLabel": SLOT_LABEL.get(slot, slot),
            "name": g.get("Name"), "grade": d.get("Grade") or g.get("Grade"), "icon": g.get("Icon"),
            "enchant": g.get("Enchant") or 0, "exceed": g.get("Exceed") or 0, "id": g.get("Id"),
            "itemLevel": d.get("Level"), "maxEnchant": None, "maxExceed": None, "sources": [],
            "mainStats": _nm_lines(d.get("Base")), "subStats": _nm_lines(d.get("Soul")),
            "breakthrough": _nm_lines(d.get("Breakthrough")),
            "stones": [{"name": m.get("Name"), "value": m.get("Value"), "grade": None} for m in stones],
            "stoneSlots": len(stones),
            "theostones": [{"name": t.get("Name"), "desc": t.get("Description"), "grade": None}
                           for t in d.get("GodStones") or []],
            "theoSlots": len(d.get("GodStones") or []),
            "arcanaSet": None, "soulRate": _to_float(d.get("SoulRate")), "detailLoaded": bool(d),
        })
    for a in P.get("Arcana") or []:
        slot = NM_SLOT_POS.get(a.get("Slot"))
        if not slot:
            continue
        d = a.get("Detail") or {}
        gear.append({
            "slot": slot, "slotPos": a.get("Slot"), "slotLabel": SLOT_LABEL.get(slot, slot),
            "name": a.get("Name"), "grade": d.get("Grade") or a.get("Grade"), "icon": a.get("Icon"),
            "enchant": a.get("Enchant") or 0, "exceed": a.get("Exceed") or 0, "id": a.get("Id"),
            "itemLevel": d.get("Level"), "maxEnchant": None, "maxExceed": None, "sources": [],
            "mainStats": _nm_lines(d.get("Base")), "subStats": [],
            "stones": [], "stoneSlots": 0, "theostones": [], "theoSlots": 0,
            "arcanaSet": (d.get("Set") or {}).get("Name"), "soulRate": _to_float(d.get("SoulRate")),
            "arcanaSkills": _nm_lines(d.get("Skills")),
            "detailLoaded": bool(d),
        })
    gear.sort(key=lambda g: SLOT_ORDER.index(g["slot"]) if g["slot"] in SLOT_ORDER else 99)
    skills = [{"category": s.get("Category"), "name": s.get("Name"), "level": s.get("Level") or 0,
               "equipped": bool(s.get("Equipped")), "icon": s.get("IconUrl")}
              for s in P.get("Skills") or []]
    sheet = data.get("Sheet") or {}
    values = sheet.get("Values") or {}
    stats = [{"name": nm, "type": None, "value": values.get(k), "effects": []}
             for k, nm in NM_SHEET_STATS if k in values]
    job = key.get("Job") or ""
    return {
        "savedAt": now_iso(),
        "source": "notmeter",
        "notmeterCreatedAt": data.get("CreatedAt"),
        "region": region,
        "serverId": int(server_id) if str(server_id).isdigit() else server_id,
        "characterId": P.get("CharacterId") or None,
        "name": key.get("Name"),
        "className": NM_JOBS.get(job, job) or None,
        "level": None,
        "serverName": P.get("ServerName"),
        "raceName": None,
        "titleName": P.get("AppearanceTitle"),
        "profileImage": None,
        "combatPower": P.get("CombatPower") or 0,
        "itemLevel": P.get("ItemLevel") or 0,
        "stats": stats,
        "titles": {"owned": None, "total": None,
                   "equipped": [{"name": t, "category": None, "grade": None, "stats": []}
                                for t in P.get("Titles") or []]},
        "daevanion": [{"name": b.get("Name"), "open": b.get("Open") or 0, "total": b.get("Total") or 0,
                       "percent": round((b.get("Open") or 0) * 100.0 / b["Total"], 1) if b.get("Total") else None}
                      for b in P.get("Daevanion") or []],
        "gear": gear,
        "skills": skills,
        "wing": None, "pet": None,
        "sheet": {"complete": sheet.get("Complete"), "valueCount": len(values),
                  "buffCount": len(sheet.get("Buffs") or []), "values": values},
    }


def _find_profiles_by_name(name, server_id=None, server_name=None):
    hits = []
    if PROFILE_DIR.exists():
        for f in PROFILE_DIR.glob("*.json"):
            d = load_profile(f)
            if not d or str(d.get("name", "")).lower() != str(name or "").lower():
                continue
            if server_id and str(d.get("serverId")) == str(server_id):
                hits.append((f, d))
            elif not server_id and server_name and str(d.get("serverName", "")).lower() == str(server_name).lower():
                hits.append((f, d))
    return hits


def _locate_notmeter_character(name, server_id, server_name, region_hint):
    """Find region/server/class for a NotMeter export: saved profiles first, then PlayNC search."""
    hits = _find_profiles_by_name(name, server_id, server_name)
    if hits:
        f, d = hits[0]
        return d.get("region"), d.get("serverId"), d.get("characterId"), "saved profile", None
    regions = [region_hint] if region_hint in REGIONS else []
    regions += [r["id"] for r in BENCH["regions"] if r["id"] not in regions]
    for reg in regions:
        try:
            res = search_characters(name, reg)
        except Exception:
            continue
        for c in res["exact"]:
            if (server_id and str(c["serverId"]) == str(server_id)) or \
                    (not server_id and server_name and str(c["serverName"]).lower() == str(server_name).lower()):
                race = {1: "Elyos", 2: "Asmodians"}.get(c.get("race"))
                return reg, c["serverId"], c["characterId"], "PlayNC search", {"raceName": race, "level": c.get("level"), "profileImage": c.get("profileImage")}
    return None, None, None, None, None


def merge_notmeter(nm, prev):
    """Overlay NotMeter data on the last saved snapshot (PlayNC or earlier import)."""
    if not prev:
        return nm
    out = dict(prev)
    for k in ("combatPower", "itemLevel", "daevanion", "savedAt", "notmeterCreatedAt", "sheet", "boards"):
        if nm.get(k) not in (None, [], {}):
            out[k] = nm[k]
    out["source"] = "notmeter"
    if nm.get("titleName"):
        out["titleName"] = nm["titleName"]
    if not out.get("className") and nm.get("className"):
        out["className"] = nm["className"]
    if not out.get("stats") and nm.get("stats"):
        out["stats"] = nm["stats"]
    pg = {g["slot"]: g for g in prev.get("gear") or []}
    merged = []
    for g in nm["gear"]:
        o = pg.get(g["slot"])
        m = dict(g)
        if o and o.get("name") == g.get("name"):
            for k in ("maxEnchant", "maxExceed", "sources"):
                if o.get(k):
                    m[k] = o[k]
            if not m.get("stoneSlots") and o.get("stoneSlots") and not m["slot"].startswith("Arcana") \
                    and o.get("stones"):
                m["stoneSlots"] = o["stoneSlots"]
            if not m.get("theoSlots") and o.get("theoSlots"):
                m["theoSlots"] = o["theoSlots"]
            if not m.get("arcanaSet") and o.get("arcanaSet"):
                m["arcanaSet"] = o["arcanaSet"]
        elif o:
            # different item than last sync: carry slot caps only if same item id
            if o.get("id") == g.get("id"):
                for k in ("maxEnchant", "maxExceed", "sources"):
                    m[k] = o.get(k)
        merged.append(m)
    out["gear"] = merged
    # Skills: keep the higher of the two reported levels (both sources can under-report stigmas).
    ps = {(s["category"], s["name"]): s for s in prev.get("skills") or []}
    skills = []
    for s in nm["skills"]:
        o = ps.get((s["category"], s["name"]))
        m = dict(s)
        if o and (o.get("level") or 0) > (m.get("level") or 0):
            m["level"] = o["level"]
        skills.append(m)
    out["skills"] = skills or prev.get("skills") or []
    return out


def recompute_saved(body):
    """Re-rank the last saved snapshot locally (no network), used when a live refresh is unavailable."""
    region = (body.get("region") or "nae").lower()
    with PROFILE_LOCK:
        path, prof = find_profile(region, body.get("serverId"), body.get("name"))
        if not prof or not prof.get("history"):
            raise ApiError("No saved snapshot for this character.", 404)
        history = prof["history"]
        snap = history[-1]
        prev = history[-2] if len(history) > 1 else None
        overrides = prof.get("overrides") or {}
        snap, stigma_status = apply_stigma_max(snap, prof)
        snap, active_sel = apply_active_selection(snap, prof)
        snap, manual_levels = apply_skill_levels(snap, prof)
        bench, bench_note = get_benchmark(snap.get("className"))
        goals = body.get("goals")
        if goals is None:
            goals = prof.get("goals") or []
        goals = [g for g in goals if g in GOALS]
        roadmap, manual_done, goals = compute_roadmap(snap, bench, goals, overrides, prof.get("craftedSlots"))
        prof["goals"] = goals
        save_profile(path, prof)
    diff = diff_snapshots(prev, snap, [], [], {}) if prev else None
    if not body.get("noRemember"):
        remember_character(region, snap.get("serverId"), snap.get("name"), goals)
    res = assemble_result(snap, bench, bench_note, goals, roadmap, manual_done, overrides, diff,
                          prev is None, len(history), path, prof.get("craftedSlots"))
    res["stigmaMax"] = stigma_status
    res["activeSelection"] = active_sel
    res["manualSkillLevels"] = manual_levels
    return res


def import_notmeter(body):
    if body.get("recompute"):
        return recompute_saved(body)
    data = body.get("data")
    decoded_by = "json"
    if data is None and body.get("code"):
        data = decode_nmchar_python(body["code"])
        decoded_by = "python"
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            raise ApiError("The pasted JSON could not be read.", 400)
    if not isinstance(data, dict) or not isinstance(data.get("Profile"), dict):
        raise ApiError("This does not look like a NotMeter character export (missing 'Profile').", 400)
    P = data["Profile"]
    key = P.get("Key") or {}
    name = key.get("Name")
    if not name:
        raise ApiError("The NotMeter export has no character name.", 400)
    server_id = key.get("Server")
    server_name = P.get("ServerName")
    region, sid, cid, how, extra = _locate_notmeter_character(name, server_id, server_name, (body.get("region") or "").lower())
    if not region:
        region = (body.get("region") or "nae").lower()
        sid = server_id
        how = "fallback (region not confirmed)"
    sid = sid or server_id
    nm = notmeter_to_snapshot(data, region, sid)
    nm["boards"] = compact_boards(data.get("Boards"))
    for k, v in (extra or {}).items():
        if v and not nm.get(k):
            nm[k] = v
    with PROFILE_LOCK:
        path, prof = find_profile(region, sid, name)
        prof = prof or {"region": region, "serverId": nm["serverId"], "name": name,
                        "history": [], "overrides": {}, "goals": []}
        history = prof.get("history") or []
        prev = history[-1] if history else None
        overrides = prof.get("overrides") or {}  # manual checkmarks are always kept
        raw_snap = merge_notmeter(nm, prev)
        snap, stigma_status = apply_stigma_max(raw_snap, prof)
        snap, active_sel = apply_active_selection(snap, prof)
        snap, manual_levels = apply_skill_levels(snap, prof)
        if cid and not snap.get("characterId"):
            snap["characterId"] = cid
        bench, bench_note = get_benchmark(snap.get("className"))
        goals = body.get("goals")
        if goals is None:
            goals = prof.get("goals") or []
        goals = [g for g in goals if g in GOALS]
        roadmap, manual_done, goals = compute_roadmap(snap, bench, goals, overrides, prof.get("craftedSlots"))
        newly = completed_from_history(prev, snap, bench)
        history.append(raw_snap)
        prof["history"] = history[-40:]
        prof.update({"serverName": snap.get("serverName") or prof.get("serverName"),
                     "className": snap.get("className") or prof.get("className"),
                     "goals": goals, "overrides": overrides, "updatedAt": snap["savedAt"],
                     "lastNotmeterImport": snap["savedAt"]})
        if snap.get("characterId"):
            prof["characterId"] = snap["characterId"]
        save_profile(path, prof)
        snap_count = len(prof["history"])
    diff = diff_snapshots(prev, snap, [], [], {}) if prev else None
    if diff is not None:
        diff["newlyCompleted"] = newly
    remember_character(region, snap.get("serverId"), snap.get("name") or name, goals)
    result = assemble_result(snap, bench, bench_note, goals, roadmap, manual_done, overrides, diff,
                          prev is None, snap_count, path, prof.get("craftedSlots"))
    result["stigmaMax"] = stigma_status
    result["activeSelection"] = active_sel
    result["manualSkillLevels"] = manual_levels
    low = sorted([{"slot": g["slot"], "slotLabel": g["slotLabel"], "name": g["name"],
                   "enchant": g.get("enchant"), "soulRate": g.get("soulRate")}
                  for g in snap["gear"] if g.get("soulRate") is not None and g["soulRate"] < 100
                  and not g["slot"].startswith("Arcana")], key=lambda x: x["soulRate"])
    davg = (bench or {}).get("daevanionAvgNodes") or {}
    gaps = [{"name": b["name"], "open": b["open"], "total": b["total"], "topAvg": davg.get(b["name"]),
             "gapToTopAvg": max(0, davg[b["name"]] - b["open"]) if b["name"] in davg else None,
             "unopened": max(0, (b["total"] or 0) - (b["open"] or 0))}
            for b in snap.get("daevanion") or []]
    result["import"] = {
        "source": "NotMeter", "decodedBy": decoded_by, "locatedBy": how,
        "createdAt": data.get("CreatedAt"), "mergedWithPrevious": prev is not None,
        "gearCount": len(P.get("Gear") or []), "arcanaCount": len(P.get("Arcana") or []),
        "skillCount": len(P.get("Skills") or []), "boardCount": len(P.get("Daevanion") or []),
        "sheetValues": len(((data.get("Sheet") or {}).get("Values")) or {}),
        "soulRates": low, "daevanionGaps": gaps,
        "keptOverrides": len(overrides),
    }
    return result




# --------------------------------------------------------------------------
# Compact sources + Current vs Optimal roll comparison (UI polish)
# --------------------------------------------------------------------------
SOURCE_RULES = [
    # (keyword in target/where, chip label)
    ("Dragon Lord", "Craft: Dragon Lord"),
    ("Cradle of Nihility", "Dungeon: Cradle of Nihility"),
    ("Dying Dramata", "Dungeon: Dying Dramata's Nest"),
    ("Substance Morph", "Substance Morph"),
    ("Ferocious Horn Den", "Dungeon: Ferocious Horn Den"),
    ("Expedition", "Expedition chests"),
    ("Ludra Sanctuary", "Raid: Ludra Sanctuary"),
    ("Abyssal Forge", "Raid: Abyssal Forge"),
    ("Sanctuary", "Sanctuary chests"),
    ("Ascension", "Ascension"),
    ("Submerged Life Temple", "Dungeon: Submerged Life Temple"),
    ("Deus Research Base", "Dungeon: Deus Research Base"),
    ("Shattered Arkanis", "Dungeon: Shattered Arkanis"),
    ("Reward Chest", "Reward chests"),
    ("Quest", "Quests"),
    ("Abyss", "Abyss Shop"),
    ("Trade Shop", "Trade Shop"),
    ("Crafting", "Crafting"),
]
SHORT_STEPS = [
    ("Dragon Lord", "Upcraft your current piece up the Dragon Lord ladder."),
    ("Ancient Spirit", "Farm Hard expeditions or use Substance Morph selection chests."),
    ("Nuakum", "Farm Ferocious Horn Den or morph with its vouchers."),
    ("Durvati", "From Expedition reward chests."),
    ("Ludra's Bracelet", "Morph with 3 Ludra vouchers + 5,000,000 Kina."),
    ("Abyssal Bracelet", "Sanctuary reward chest; reported Ludra drop."),
    ("Ascension Bracelet", "From the Ascension progression."),
    ("Noble Belt", "Morph the +10 Epic belt at Substance Morph."),
    ("Revelation Amulet", "Morph the +10 Epic amulet at Substance Morph."),
    ("Clash Rune", "From reward chests and quests."),
    ("Punishment", "Drops in Submerged Life Temple."),
    ("Vigor", "Deus Research Base or Shattered Arkanis drops."),
    ("Abyssal Waves", "Abyssal Forge: Ludra reward."),
]
KIND_SOURCES = {
    "enchant": (["Enhancement"], "Enhance in the Enhancement window."),
    "exceed": (["Enhancement: Amplify"], "Use the Amplify tab in Enhancement."),
    "stones": (["Manastones", "Alchemy", "Trade Shop"], "Engrave in Enhancement; reroll off-goal stones."),
    "theo": (["Regional quests", "Hidden Cubes"], "Engrave in Enhancement > Theostone (10,000 Kina)."),
    "stigma": (["Stigma Shards", "Shops", "Battle pass"], "Level it in Skills > Stigma."),
    "soul": (["Soul Binding"], "Raise Soul Imprint in Enhancement > Soul Binding."),
    "skill": (["Skill books"], "Raise it in the Skills window."),
    "wings": (["Raid: Abyssal Forge"], "Abyssal Forge: Ludra reward."),
}


def _short_sentence(text, limit=15):
    text = re.sub(r"\s+", " ", (text or "")).strip()
    first = re.split(r"(?<=[.!?])\s+", text)[0] if text else ""
    words = first.split(" ")
    if len(words) > limit:
        first = " ".join(words[:limit]).rstrip(",;") + "\u2026"
    return first


def compact_sources(c):
    kind = c.get("kind")
    where = c.get("where") or ""
    how = c.get("how") or ""
    target = (c.get("target") or "") + " " + (c.get("title") or "")
    chips = []
    if kind in KIND_SOURCES:
        chips, step = KIND_SOURCES[kind]
        chips = list(chips)
    else:
        blob = target + " " + where
        for key, label in SOURCE_RULES:
            if key.lower() in blob.lower() and label not in chips:
                if label == "Crafting" and "Craft: Dragon Lord" in chips:
                    continue
                chips.append(label)
            if len(chips) >= 3:
                break
        if not chips:
            chips = [where.split("(")[0].strip() or "In-game tooltip"]
        step = None
        for key, s in SHORT_STEPS:
            if key.lower() in (c.get("target") or "").lower() or key.lower() in (c.get("title") or "").lower():
                step = s
                break
        if not step:
            step = _short_sentence(how or where)
    if kind == "daevanion":
        chips = [x.strip() for x in re.split(r"\s*/\s*", where) if x.strip()][:3] or ["Daevanion Crystals"]
        step = _short_sentence(how, 14)
    details = []
    if how and how.strip() != step:
        details.append(how)
    return {"chips": chips[:3], "step": step, "details": details, "ladder": bool(c.get("ladder"))}


def _roll_key(name):
    n = (name or "").lower().replace("\u2019", "'")
    n = n.replace(" bonus", "").replace(" increase", "")
    n = n.replace("pvp critical hit", "pvp critical").replace("critical hit", "critical")
    return n.strip()


def _goal_roll_names(bench, group, goals):
    return stone_targets(bench, group, goals)


def roll_comparison(g, bench, goals):
    slot = g["slot"]
    if slot in WEAPON_SLOTS:
        group = "weapon"
    elif slot in ARMOR_SLOTS:
        group = "armor"
    elif slot in ACCESSORY_SLOTS:
        group = "accessory"
    else:
        group = None
    current = []
    sr = g.get("soulRate")
    if sr is not None and not slot.startswith("Arcana"):
        current.append({"group": "Soul Imprint", "name": "Soul Imprint", "value": "%g%%" % sr,
                        "ok": sr >= 100, "weak": sr < 80})
    for x in g.get("subStats") or []:
        current.append({"group": "Soul line", "name": x.get("name"), "value": x.get("value") or ""})
    for x in g.get("stones") or []:
        current.append({"group": "Stone", "name": x.get("name"), "value": x.get("value") or ""})
    empty = max(0, (g.get("stoneSlots") or 0) - len(g.get("stones") or []))
    for _ in range(empty):
        current.append({"group": "Stone", "name": "Empty slot", "value": "", "weak": True})
    for x in g.get("theostones") or []:
        current.append({"group": "Theostone", "name": (x.get("name") or "").replace("Theostone: ", ""), "value": ""})
    for x in g.get("arcanaSkills") or []:
        current.append({"group": "Arcana skill", "name": x.get("name"), "value": x.get("value") or ""})

    optimal = []
    targets = _goal_roll_names(bench, group, goals) if group else []
    tkeys = {_roll_key(t) for t in targets}
    stone_names = [_roll_key(x.get("name")) for x in g.get("stones") or []]
    for t in targets:
        optimal.append({"group": "Stone", "name": t, "matched": _roll_key(t) in stone_names})
    theo_t = []
    if slot in WEAPON_SLOTS and (g.get("theoSlots") or g.get("theostones")):
        theo_t = [t.replace("Theostone: ", "") for t in theo_targets(bench, goals)][:2]
        have = {(x.get("name") or "").replace("Theostone: ", "") for x in g.get("theostones") or []}
        for t in theo_t:
            optimal.append({"group": "Theostone", "name": t, "matched": t in have})
    if sr is not None and not slot.startswith("Arcana"):
        optimal.append({"group": "Soul Imprint", "name": "Soul Imprint 100%", "matched": sr >= 100})
    if slot.startswith("Arcana"):
        want_p = "Punishment" in (g.get("name") or "") or slot == "Arcana6"
        optimal.append({"group": "Arcana", "name": "Punishment card" if slot in ("Arcana3", "Arcana4", "Arcana5", "Arcana6") else "Vigor card",
                        "matched": ("Punishment" in (g.get("name") or "")) if slot in ("Arcana3", "Arcana4", "Arcana5", "Arcana6") else ("Vigor" in (g.get("name") or ""))})
        optimal.append({"group": "Arcana", "name": "+5", "matched": (g.get("enchant") or 0) >= 5})

    # flag weak current rolls
    for r in current:
        if r["group"] == "Stone" and tkeys:
            r["ok"] = _roll_key(r["name"]) in tkeys
            r["weak"] = not r["ok"]
        elif r["group"] == "Soul line" and tkeys:
            r["ok"] = _roll_key(r["name"]) in tkeys or any(_roll_key(r["name"]).startswith(k) for k in tkeys)
        elif r["group"] == "Theostone" and theo_t:
            r["ok"] = r["name"] in theo_t
            r["weak"] = not r["ok"]

    pursue = None
    off = [r for r in current if r["group"] == "Stone" and r.get("weak")]
    missing = [o["name"] for o in optimal if o["group"] == "Stone" and not o["matched"]]
    if off and (missing or targets):
        tgt = missing[0] if missing else targets[0]
        label = "Fill empty stone slot" if off[0]["name"] == "Empty slot" else "Swap %s stone" % off[0]["name"]
        pursue = "%s \u2192 %s" % (label, tgt)
    elif sr is not None and sr < 100 and not slot.startswith("Arcana"):
        pursue = "Raise Soul Imprint %g%% \u2192 100%%" % sr
    else:
        miss_theo = [o["name"] for o in optimal if o["group"] == "Theostone" and not o["matched"]]
        if miss_theo:
            pursue = "Engrave Theostone \u2192 %s" % miss_theo[0]
        elif slot.startswith("Arcana"):
            miss = [o["name"] for o in optimal if not o["matched"]]
            if miss:
                pursue = "Arcana \u2192 %s" % " and ".join(miss)
    if not pursue:
        pursue = "Rolls match your goals"
    return {"slot": slot, "slotLabel": g.get("slotLabel"), "item": g.get("name"),
            "enchant": g.get("enchant"), "current": current, "optimal": optimal, "pursue": pursue,
            "done": pursue == "Rolls match your goals"}


NM_BOARD_NAMES = {"21": "Nezekan", "22": "Zikel", "23": "Vaizel", "24": "Triniel",
                  "25": "Ariel", "26": "Azphel", "27": "Marchutan"}


def compact_boards(boards):
    """Keep per-node layout from a NotMeter export: id, row, col, grade, open flag, effects."""
    if not isinstance(boards, dict):
        return None
    out = {}
    for bid, nodes in boards.items():
        if not isinstance(nodes, list):
            continue
        name = NM_BOARD_NAMES.get(str(bid))
        if not name:
            continue
        out[name] = [{"id": n.get("Id"), "row": n.get("Row"), "col": n.get("Col"),
                      "grade": n.get("Grade"), "open": bool(n.get("Open")), "start": bool(n.get("Start")),
                      "effects": [{"name": e.get("Name"), "value": e.get("Value"), "percent": bool(e.get("Percent"))}
                                   for e in n.get("Effects") or [] if isinstance(e, dict)]}
                     for n in nodes if isinstance(n, dict)]
    return out or None


# --------------------------------------------------------------- Daevanion path optimizer
import json, collections, time

GRADE_COST = {"Start": 0, "Common": 1, "Rare": 2, "Legend": 3, "Unique": 4}
SKILL_BOARDS = {"Nezekan", "Zikel", "Vaizel", "Triniel"}
BOARD_FILL = {"Nezekan": 134, "Zikel": 134, "Vaizel": 134, "Triniel": 168, "Ariel": 232, "Azphel": 232, "Marchutan": 232}
PATCH_CAP = {"Nezekan": 134, "Zikel": 134, "Vaizel": 134, "Triniel": 168, "Ariel": 180, "Azphel": 146, "Marchutan": 90}

OFF_STATS = {"Attack Bonus", "Critical Hit", "Accuracy Bonus", "Damage Boost", "Weapon Damage Boost", "Critical Damage Boost",
             "Multi-Hit Chance", "Combat Speed", "Cooldown Reduction", "Endurance Penetration", "Restoration Penetration",
             "Attack", "Accuracy", "PvE Attack", "Boss Attack", "PvE Accuracy", "PvE Damage Boost", "Boss Damage Boost",
             "PvP Attack", "PvP Accuracy", "PvP Critical Hit", "PvP Damage Boost", "Status Effect Chance"}
DEF_STATS = {"Defense Bonus", "Critical Hit Resist", "Block", "HP", "Damage Tolerance", "Critical Damage Tolerance",
             "Multi-Hit Resist", "HP increase", "Endurance", "Restoration", "Defense", "Evasion",
             "PvE Defense", "Boss Defense", "PvE Evasion", "PvE Damage Tolerance", "Boss Damage Tolerance",
             "PvP Defense", "PvP Evasion", "PvP Critical Hit Resist", "PvP Damage Tolerance", "Status Effect Resist"}
UTIL_STATS = {"MP"}
CORE_MULT = 1.8
BASE = {"Attack Bonus": 1.0, "Critical Hit": 1.0, "Accuracy Bonus": 0.8,
        "Damage Boost": 4.6, "Weapon Damage Boost": 4.6, "Critical Damage Boost": 4.2, "Multi-Hit Chance": 4.0,
        "Combat Speed": 3.6, "Cooldown Reduction": 3.8, "Endurance Penetration": 3.2, "Restoration Penetration": 2.6,
        "Defense Bonus": 1.0, "Critical Hit Resist": 0.9, "Block": 0.9, "HP": 0.7,
        "Damage Tolerance": 4.6, "Critical Damage Tolerance": 4.0, "Multi-Hit Resist": 3.6, "HP increase": 3.4,
        "Endurance": 3.0, "Restoration": 3.0, "MP": 0.25,
        "Boss Damage Boost": 3.4, "Boss Damage Tolerance": 3.0}
ROLE = {"Templar": (0.9, 1.15), "Gladiator": (1.15, 0.8), "Assassin": (1.2, 0.75), "Ranger": (1.2, 0.75),
        "Sorcerer": (1.2, 0.75), "Spiritmaster": (1.12, 0.85), "Cleric": (0.85, 1.1), "Chanter": (0.95, 1.05)}
DEF_WORDS = ("shield", "guard", "defense", "health", "survival", "block", "protection", "warding", "ironclad",
             "recovery", "heal", "restoration", "armor", "barrier", "aegis", "protect")
SUP_WORDS = ("heal", "recovery", "regeneration", "recuperation", "light of", "blessing", "cure", "revive")


def stat_side_tag(name):
    tag = None
    if name.startswith("PvE ") or name.startswith("Boss "):
        tag = "pve"
    elif name.startswith("PvP "):
        tag = "pvp"
    if name in OFF_STATS:
        return "off", tag
    if name in DEF_STATS:
        return "def", tag
    if name in UTIL_STATS:
        return "util", tag
    return None, tag


def factors(goals, cls):
    goals = [g for g in (goals or []) if g in ("dps", "tank", "pve", "pvp")]
    ro, rd = ROLE.get(cls, (1.0, 1.0))
    if not goals:
        return {"off": ro, "def": rd, "pve": 1.0, "pvp": 1.0}
    off = dfn = 0.0
    for g in goals:
        if g == "dps":
            off += 1.6; dfn += 0.45
        elif g == "tank":
            off += 0.5; dfn += 1.7
        elif g == "pve":
            off += 1.15; dfn += 0.85
        elif g == "pvp":
            off += 1.0; dfn += 1.05
    n = len(goals)
    if "pve" in goals and "pvp" not in goals:
        pm, vm = 1.45, 0.4
    elif "pvp" in goals and "pve" not in goals:
        pm, vm = 0.45, 1.5
    else:
        pm, vm = 1.0, 1.0
    return {"off": off / n * ro, "def": dfn / n * rd, "pve": pm, "pvp": vm}


def skill_side(name):
    low = (name or "").lower()
    if any(w in low for w in SUP_WORDS):
        return "sup"
    if any(w in low for w in DEF_WORDS):
        return "def"
    return "off"


def node_value(node, board, f, skills, bench_sk, cls):
    if node.get("start"):
        return 0.0
    total = 0.0
    skill_node = board in SKILL_BOARDS and node.get("grade") in ("Rare", "Legend")
    for e in node.get("effects") or []:
        name = e.get("name") or ""
        side, tag = stat_side_tag(name)
        if skill_node or side is None:
            info = skills.get(name) or {}
            s = skill_side(name)
            base = 3.6 if node.get("grade") == "Legend" else 2.6
            avg = bench_sk.get(name)
            pop = 1.0
            if avg:
                pop = 0.75 + min(float(avg), 22.0) / 22.0 * 0.5
            if info.get("equipped") is False and info.get("category") == "Active":
                pop *= 0.8
            if s == "off":
                w = f["off"]
            elif s == "def":
                w = f["def"]
            else:
                w = 0.6 * f["def"] + 0.4 * f["off"]
                if cls in ("Cleric", "Chanter"):
                    w *= 1.25
            total += base * w * pop
            continue
        core = name
        for pre in ("PvE ", "PvP ", "Boss "):
            if core.startswith(pre):
                core = core[len(pre):]
        base = BASE.get(name, BASE.get(core, 1.0))
        if side == "off":
            w = f["off"]
        elif side == "def":
            w = f["def"]
        else:
            w = 0.3
        if tag:
            w *= f[tag]
        v = e.get("value")
        if e.get("percent") and isinstance(v, (int, float)) and v > 0 and node.get("grade") == "Unique":
            base *= v / 1.5
        if node.get("grade") == "Unique":
            base *= CORE_MULT
        total += base * w
    return total


class Board:
    def __init__(self, name, nodes):
        self.name = name
        self.nodes = [n for n in nodes if n.get("row") is not None and n.get("col") is not None]
        pos = {(n["row"], n["col"]): i for i, n in enumerate(self.nodes)}
        self.adj = [[] for _ in self.nodes]
        for i, n in enumerate(self.nodes):
            r, c = n["row"], n["col"]
            for p in ((r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1)):
                if p in pos:
                    self.adj[i].append(pos[p])
        self.start = next(i for i, n in enumerate(self.nodes) if n.get("start"))
        self.cost = [GRADE_COST.get(n.get("grade"), 1) for n in self.nodes]
        self.cost[self.start] = 0

    def connected(self, mask):
        s = 1 << self.start
        if not mask & s:
            return False
        seen = s
        frontier = s
        while frontier:
            nxt = 0
            m = frontier
            while m:
                b = m & -m
                i = b.bit_length() - 1
                m ^= b
                for j in self.adj[i]:
                    nxt |= 1 << j
            nxt &= mask & ~seen
            seen |= nxt
            frontier = nxt
        return seen == mask

    def cost_of(self, mask):
        c = 0
        m = mask
        while m:
            b = m & -m
            c += self.cost[b.bit_length() - 1]
            m ^= b
        return c

    def value_of(self, mask, vals):
        v = 0.0
        m = mask
        while m:
            b = m & -m
            v += vals[b.bit_length() - 1]
            m ^= b
        return v

    def frontier(self, mask):
        out = 0
        m = mask
        while m:
            b = m & -m
            i = b.bit_length() - 1
            m ^= b
            for j in self.adj[i]:
                out |= 1 << j
        return out & ~mask

    def current_mask(self):
        m = 1 << self.start
        for i, n in enumerate(self.nodes):
            if n.get("open"):
                m |= 1 << i
        return m


def beam_search(bd, vals, budget, width=40, seeds=()):
    start = 1 << bd.start
    buckets = [dict() for _ in range(budget + 1)]
    buckets[0][start] = 0.0
    for m in seeds:
        c = bd.cost_of(m)
        if c <= budget and bd.connected(m):
            buckets[c][m] = bd.value_of(m, vals)
    best = (0.0, 0, start)
    for c in range(budget + 1):
        bk = buckets[c]
        if not bk:
            continue
        if len(bk) > width:
            bk = dict(sorted(bk.items(), key=lambda kv: (-kv[1], kv[0]))[:width])
        for m, v in bk.items():
            if (v, c) > (best[0], best[1]):
                best = (v, c, m)
            fr = bd.frontier(m)
            while fr:
                b = fr & -fr
                j = b.bit_length() - 1
                fr ^= b
                nc = c + bd.cost[j]
                if nc > budget:
                    continue
                nm = m | b
                nv = v + vals[j]
                old = buckets[nc].get(nm)
                if old is None or nv > old:
                    buckets[nc][nm] = nv
    return best


def fill(bd, vals, mask, budget):
    while True:
        left = budget - bd.cost_of(mask)
        if left <= 0:
            return mask
        fr = bd.frontier(mask)
        best = None
        f = fr
        while f:
            b = f & -f
            j = b.bit_length() - 1
            f ^= b
            if bd.cost[j] <= left:
                cand = (vals[j] / bd.cost[j], vals[j], -j, b)
                if best is None or cand > best:
                    best = cand
            m2 = mask | b
            for k in bd.adj[j]:
                if m2 >> k & 1:
                    continue
                cc = bd.cost[j] + bd.cost[k]
                if cc <= left:
                    cand = ((vals[j] + vals[k]) / cc, vals[j] + vals[k], -j, b)
                    if best is None or cand > best:
                        best = cand
        if best is None:
            return mask
        mask |= best[3]


def local_search(bd, vals, mask, budget, rounds=5):
    mask = fill(bd, vals, mask, budget)
    n = len(bd.nodes)
    for _ in range(rounds):
        improved = False
        cur_v = bd.value_of(mask, vals)
        members = [i for i in range(n) if mask >> i & 1 and i != bd.start]
        members.sort(key=lambda i: (vals[i] / max(1, bd.cost[i]), i))
        for i in members[:30]:
            if not (mask >> i & 1):
                continue
            if not bd.connected(mask & ~(1 << i)):
                continue
            trial = fill(bd, vals, mask & ~(1 << i), budget)
            tv = bd.value_of(trial, vals)
            if tv > cur_v + 1e-9 and bd.cost_of(trial) <= budget and bd.connected(trial):
                mask, cur_v, improved = trial, tv, True
        if not improved:
            break
    return mask


def optimize_board(bd, vals, budget, current_mask):
    seeds = []
    if bd.connected(current_mask) and bd.cost_of(current_mask) <= budget:
        seeds.append(current_mask)
    v, c, m = beam_search(bd, vals, budget, seeds=seeds)
    m = local_search(bd, vals, m, budget)
    if seeds and bd.value_of(m, vals) < bd.value_of(current_mask, vals) - 1e-9:
        m = current_mask
    return m


def _bits(mask):
    out = []
    while mask:
        b = mask & -mask
        out.append(b.bit_length() - 1)
        mask ^= b
    return out


def _fmt_num(v):
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return ("%.1f" % v).rstrip("0").rstrip(".")


def extend_next(bd, vals, mask, cap, count=5):
    """Grow the optimal set toward the patch cap, recording the order nodes are added."""
    added = []
    while len(added) < count:
        left = cap - bd.cost_of(mask)
        if left <= 0:
            break
        fr = bd.frontier(mask)
        best = None
        f = fr
        while f:
            b = f & -f
            j = b.bit_length() - 1
            f ^= b
            if bd.cost[j] <= left:
                cand = (vals[j] / bd.cost[j], vals[j], -j, [j])
                if best is None or cand > best:
                    best = cand
            for k in bd.adj[j]:
                if mask >> k & 1 or k == j:
                    continue
                cc = bd.cost[j] + bd.cost[k]
                if cc <= left:
                    cand = ((vals[j] + vals[k]) / cc, vals[j] + vals[k], -j, [j, k])
                    if best is None or cand > best:
                        best = cand
        if best is None:
            break
        for j in best[3]:
            if not (mask >> j & 1):
                mask |= 1 << j
                added.append(j)
    return added[:count], mask


def optimize_layout(board_name, nodes, goals, cls, skills, bench_sk):
    """Stat-optimized connected Daevanion layout for the points already spent on this board."""
    if not nodes or not any(n.get("start") for n in nodes):
        return None
    bd = Board(board_name, nodes)
    f = factors(goals, cls)
    vals = [node_value(n, board_name, f, skills, bench_sk, cls) for n in bd.nodes]
    cur = bd.current_mask()
    budget = bd.cost_of(cur)
    opt = optimize_board(bd, vals, budget, cur)
    opt_cost = bd.cost_of(opt)
    fill_pts = BOARD_FILL.get(board_name)
    patch_cap = PATCH_CAP.get(board_name, fill_pts)
    if fill_pts:
        patch_cap = min(patch_cap, fill_pts)
    patch_cap = max(patch_cap or 0, budget)
    actions = {}
    remove, add, keep = [], [], []
    for i, n in enumerate(bd.nodes):
        c, o = cur >> i & 1, opt >> i & 1
        if n.get("start"):
            a = "start"
        elif c and o:
            a = "keep"; keep.append(i)
        elif c and not o:
            a = "remove"; remove.append(i)
        elif o and not c:
            a = "add"; add.append(i)
        else:
            a = "none"
        actions[i] = a
    # stat delta
    def totals(mask):
        out = collections.OrderedDict()
        pct = {}
        for i in _bits(mask):
            for e in bd.nodes[i].get("effects") or []:
                nm = e.get("name") or ""
                out[nm] = out.get(nm, 0) + (e.get("value") or 0)
                pct[nm] = pct.get(nm, False) or bool(e.get("percent"))
        return out, pct
    to, pct = totals(opt)
    tc, pct2 = totals(cur)
    pct.update(pct2)
    deltas = []
    for nm in list(to) + [x for x in tc if x not in to]:
        dv = to.get(nm, 0) - tc.get(nm, 0)
        if abs(dv) > 1e-9:
            deltas.append({"name": nm, "delta": round(dv, 2), "percent": bool(pct.get(nm))})
    deltas.sort(key=lambda x: (-x["delta"], x["name"]))
    swaps = len(remove)
    if swaps == 0 and not add:
        summary = "Already optimal for your current points & goals"
    else:
        parts = [("+" if x["delta"] > 0 else "\u2212") + _fmt_num(abs(x["delta"])) + ("%" if x["percent"] else "") + " " + x["name"] for x in deltas]
        summary = "Swap %d tile%s" % (swaps, "" if swaps == 1 else "s") + (" for " + ", ".join(parts) if parts else "")
    node_out = []
    for i, n in enumerate(bd.nodes):
        node_out.append({"action": actions[i], "cost": bd.cost[i]})
    return {
        "budget": budget, "optimalCost": opt_cost, "fillPoints": fill_pts, "patchCap": patch_cap,
        "connected": bd.connected(opt),
        "currentScore": round(bd.value_of(cur, vals), 2), "optimalScore": round(bd.value_of(opt, vals), 2),
        "removeCount": len(remove), "addCount": len(add), "keepCount": len(keep),
        "removePoints": sum(bd.cost[i] for i in remove), "addPoints": sum(bd.cost[i] for i in add),
        "deltas": deltas, "summary": summary, 
        "nodeActions": node_out,
        "currentConnected": bd.connected(cur),
    }


def goal_multiplier_daev(name, goals):
    return goal_multiplier(DAEV_W.get(name, (1, 1, 1, 1)), goals)


def daevanion_compare(snap, bench, goals):
    davg = (bench or {}).get("daevanionAvgNodes") or {}
    boards = snap.get("boards") or {}
    rows = []
    cls_name = (bench or {}).get("className") or snap.get("className") or ""
    skill_map = {s.get("name"): s for s in snap.get("skills") or [] if s.get("name")}
    bench_sk = dict((bench or {}).get("activeSkills") or {})
    bench_sk.update((bench or {}).get("passiveSkills") or {})
    for b in snap.get("daevanion") or []:
        avg = davg.get(b["name"])
        opened = b.get("open") or 0
        total = b.get("total") or 0
        gap = max(0, avg - opened) if avg is not None else 0
        nodes = boards.get(b["name"])
        rows.append({
            "name": b["name"], "open": opened, "total": total, "topAvg": avg,
            "gapToTopAvg": gap, "unopened": max(0, total - opened),
            "pct": round(opened * 100.0 / total, 1) if total else 0,
            "targetPct": round(avg * 100.0 / total, 1) if (avg is not None and total) else None,
            "score": round(gap * goal_multiplier_daev(b["name"], goals), 2),
            "nodes": nodes,
            "hasLayout": bool(nodes),
        })
        if nodes:
            try:
                opt = optimize_layout(b["name"], nodes, goals, cls_name, skill_map, bench_sk)
            except Exception:
                opt = None
            if opt:
                acts = opt.pop("nodeActions")
                rows[-1]["nodes"] = [dict(n, action=a["action"], cost=a["cost"]) for n, a in zip(nodes, acts)]
                opt["className"] = cls_name or "your class"
                opt["goalLabel"] = " + ".join(GOAL_LABEL[g] for g in goals if g in GOAL_LABEL) or "balanced"
                rows[-1]["optimizer"] = opt
    ranked = sorted([r for r in rows if r["gapToTopAvg"] > 0], key=lambda r: (-r["score"], r["name"]))
    first = ranked[0]["name"] if ranked else None
    for r in rows:
        r["pursueFirst"] = r["name"] == first
    cls = (bench or {}).get("className") or snap.get("className") or "class"
    return {"boards": rows, "pursueFirst": first, "className": cls, "hasLayout": any(r["hasLayout"] for r in rows),
            "perNodeOptimal": any(r.get("optimizer") for r in rows)}


TITLE_SLOTS = ["Attack", "Defense", "Etc"]


def titles_compare(snap, bench, goals):
    t = snap.get("titles") or {}
    eq = [x for x in (t.get("equipped") or []) if x.get("name")]
    by_slot = {}
    for x in eq:
        by_slot.setdefault(x.get("category") or "Etc", []).append(x)
    if "tank" in goals and not ({"dps", "pve"} & set(goals)):
        priority = ["Defense", "Attack", "Etc"]
    elif {"dps", "pve"} & set(goals) and "tank" not in goals:
        priority = ["Attack", "Defense", "Etc"]
    else:
        priority = ["Attack", "Defense", "Etc"]
    slots = []
    for s in TITLE_SLOTS:
        have = by_slot.get(s) or []
        slots.append({"slot": s, "equipped": [{"name": x.get("name"), "grade": x.get("grade"), "stats": x.get("stats") or []} for x in have],
                      "filled": bool(have)})
    pursue = None
    for s in priority:
        if not by_slot.get(s):
            pursue = "Equip a %s title" % s
            break
    owned, total = t.get("owned"), t.get("total")
    if not pursue and owned is not None and total and owned < total:
        pursue = "Collect more titles (%s / %s)" % (owned, total)
    if not pursue:
        pursue = "All title slots filled"
    cats_known = any(x.get("category") for x in eq)
    return {"owned": owned, "total": total, "equipped": eq, "slots": slots, "priority": priority,
            "pursue": pursue, "categoriesKnown": cats_known,
            "appearance": snap.get("titleName"),
            "pct": round(owned * 100.0 / total, 1) if (owned is not None and total) else None}


def add_presentation(result):
    snap = result["snapshot"]
    bench = result.get("benchmark")
    goals = result.get("goals") or []
    comps = {}
    for g in snap.get("gear") or []:
        if g.get("detailLoaded") or g.get("stones") or g.get("subStats"):
            comps[g["slot"]] = roll_comparison(g, bench, goals)
    result["rollCompare"] = comps
    crafted_slots = result.get("craftedSlots") or []
    bis = (bench or {}).get("bisGear") or {}
    race = snap.get("raceName")
    targets = {}
    f2p_by_slot = {}
    for g in snap.get("gear") or []:
        slot = g["slot"]
        bkey = SLOT_BENCH.get(slot)
        b = bis.get(bkey) if bkey else None
        if not b:
            continue
        crafted_bis = faction_item(b["item"], race)
        dt, override = dungeon_mode_for_slot(slot, g, b, goals, crafted_slots, race)
        pick_dungeon = bool(dt) and not override
        tgt = dt["item"] if pick_dungeon else crafted_bis
        acq = acquisition_for(dt["raw"] if pick_dungeon else b["item"])
        chips = compact_sources({"kind": "gear", "target": tgt, "title": tgt, "where": acq["where"], "how": acq["how"]})["chips"]
        tlvl = dt.get("itemLevel") if pick_dungeon else (catalog_lookup(b["item"]) or {}).get("itemLevel")
        met = norm_item(g.get("name") or "") == norm_item(tgt) or bool(tlvl and g.get("itemLevel") and g["itemLevel"] >= tlvl)
        row = {"slot": slot, "slotLabel": g.get("slotLabel") or SLOT_LABEL.get(slot, slot),
               "current": fmt_item(g), "target": tgt, "targetLevel": tlvl,
               "chips": chips, "met": met, "f2p": bool(dt), "dungeonMode": pick_dungeon,
               "craftedOverride": bool(override), "craftedBis": crafted_bis,
               "dungeonTarget": dt["item"] if dt else None, "craftedNote": CRAFTED_NOTE if dt else None}
        targets[slot] = row
        if dt:
            f2p_by_slot[slot] = row
    result["gearTargets"] = targets
    result["craftedSlots"] = list(crafted_slots)
    result["dungeonMode"] = "dungeon" in goals
    for c in (result.get("roadmap") or []) + (result.get("manualDone") or []):
        slot = c.get("slot")
        if slot in f2p_by_slot and c.get("kind") in ("gear", "enchant", "exceed", "soul") and not c.get("f2p"):
            row = f2p_by_slot[slot]
            c.update({"f2p": True, "dungeonMode": row["dungeonMode"], "craftedOverride": row["craftedOverride"],
                      "craftedBis": row["craftedBis"], "dungeonTarget": row["dungeonTarget"], "craftedNote": CRAFTED_NOTE})
    result["daevCompare"] = daevanion_compare(snap, bench, goals)
    result["titleCompare"] = titles_compare(snap, bench, goals)
    groups = {"weapon": WEAPON_SLOTS, "armor": ARMOR_SLOTS, "accessory": ACCESSORY_SLOTS}
    for c in (result.get("roadmap") or []) + (result.get("manualDone") or []):
        c["src"] = compact_sources(c)
        cid = c.get("id") or ""
        slot = c.get("slot") or (cid.split(":", 1)[1] if ":" in cid else None)
        if slot in comps and c.get("kind") in ("gear", "enchant", "exceed", "soul"):
            c["rolls"] = comps[slot]
        elif c.get("kind") == "stones":
            slots = groups.get(c.get("group"), set())
            c["rollsList"] = [comps[s] for s in SLOT_ORDER if s in slots and s in comps]
        elif c.get("kind") == "theo":
            c["rollsList"] = [comps[s] for s in SLOT_ORDER if s in WEAPON_SLOTS and s in comps]
        elif c.get("kind") == "arcana":
            c["rollsList"] = [comps[s] for s in SLOT_ORDER if s.startswith("Arcana") and s in comps]
    return result


# --------------------------------------------------------------------------
# Export (self-contained shareable HTML)
# --------------------------------------------------------------------------
def export_html(result):
    s = result["snapshot"]
    e = html.escape
    goals = result["goals"]
    goal_txt = ", ".join(GOAL_LABEL[g] for g in goals) or "Balanced peak (all goals)"
    dc = result.get("daevCompare") or {}
    dbits = []
    for b in dc.get("boards") or []:
        grid = ""
        if b.get("nodes"):
            rs = [n["row"] for n in b["nodes"] if n.get("row") is not None]
            cs = [n["col"] for n in b["nodes"] if n.get("col") is not None]
            if rs and cs:
                r0, c0, nc = min(rs), min(cs), max(cs) - min(cs) + 1
                nr = max(rs) - r0 + 1
                cells = [None] * (nr * nc)
                for n in b["nodes"]:
                    cells[(n["row"] - r0) * nc + (n["col"] - c0)] = n
                o = b.get("optimizer")
                def _sty(n):
                    if n is None:
                        return "transparent", "transparent", ""
                    a = n.get("action") if o else None
                    if n.get("start"):
                        return "#c9a24e", "rgba(200,160,70,.35)", "Start"
                    if a == "remove":
                        return "#e05252", "rgba(60,150,175,.35)", "Remove - reallocate"
                    if a == "add":
                        return "#4cc46a", "#101624", "Add - recommended"
                    if n.get("open"):
                        return "#3f8fa6", "rgba(60,150,175,.35)", "Keep" if o else "Opened"
                    return "#2c3550", "#101624", "Not opened"
                def _cell(n):
                    bd, bg, act = _sty(n)
                    tip = ""
                    if n is not None:
                        eff = ", ".join("%s +%s%s" % (x.get("name"), x.get("value"), "%" if x.get("percent") else "") for x in n.get("effects") or [])
                        tip = " title='%s'" % e("%s%s - %s" % (n.get("grade") or "", (" - " + eff) if eff else "", act), quote=True)
                    shadow = ";box-shadow:0 0 0 1px %s" % bd if (n is not None and n.get("action") in ("add", "remove") and o) else ""
                    return "<span%s style='width:16px;height:16px;border-radius:3px;border:2px solid %s;background:%s;display:inline-block%s'></span>" % (tip, bd, bg, shadow)
                grid = "<div style='display:grid;grid-template-columns:repeat(%d,16px);gap:3px;justify-content:center;margin-top:6px'>" % nc + "".join(
                    _cell(n) for n in cells) + "</div>"
                if o:
                    grid += ("<div class='sub'>Start gold &middot; Keep cyan &middot; <span style='color:#4cc46a'>Add (Green)</span> &middot; <span style='color:#e05252'>Remove (Red)</span></div>"
                             "<div><b>Stat-Optimized Respec</b> <span class='sub'>&middot; %s &middot; %s</span><br>%s</div>" % (
                                 e(o.get("className") or ""), e(o.get("goalLabel") or "balanced"), e(o.get("summary") or "")))
                else:
                    grid += "<div class='sub'>Opened nodes shown from the NotMeter layout.</div>"
        else:
            grid = "<div class='sub'>Node layout appears after a NotMeter import.</div>"
        _o = b.get("optimizer")
        pts = (" &middot; Using your %s pts%s" % (_o["budget"], (" / %s to fill" % _o["fillPoints"]) if _o.get("fillPoints") else "")) if _o else ""
        dbits.append("<details style='border:1px solid %s;border-radius:8px;padding:6px 8px;margin:4px 0'><summary><b>%s</b>%s &middot; Current %s/%s%s &middot; Optimal top avg %s &middot; %s <span class='sub'>Click to expand board</span></summary>%s</details>" % (
            "#8a6d2f" if b.get("pursueFirst") else "#2a3450", e(b["name"]),
            " <span class='pill'>Pursue First</span>" if b.get("pursueFirst") else "",
            b["open"], b["total"], pts, b["topAvg"] if b.get("topAvg") is not None else "-",
            ("%s behind" % b["gapToTopAvg"]) if b.get("gapToTopAvg") else "at/above avg", grid))
    tc = result.get("titleCompare") or {}
    if tc.get("categoriesKnown"):
        tslots = "".join("<div>%s slot: %s</div>" % (e(sl["slot"]), e(", ".join(x["name"] or "" for x in sl["equipped"])) or "Empty") for sl in tc.get("slots") or [])
    else:
        tslots = e(", ".join(x.get("name") or "" for x in tc.get("equipped") or []))
    title_html = "<div>Collected %s / %s</div>%s<div>Slot priority: %s</div><div><b>Pursue First:</b> %s</div>" % (
        e(str(tc.get("owned") if tc.get("owned") is not None else "-")), e(str(tc.get("total") if tc.get("total") is not None else "-")),
        tslots, e(" > ".join(tc.get("priority") or [])), e(tc.get("pursue") or ""))
    daev_boards_html = "".join(dbits)
    def f2p_foot(c):
        if not c.get("f2p"):
            return ""
        return "<div class='f2pfoot'>%s &middot; %s</div>" % (
            e(c.get("craftedNote") or CRAFTED_NOTE),
            "Crafted BiS selected for this slot" if c.get("craftedOverride") else "Dungeon gear priority")

    rows = []
    first = (result["roadmap"] or [None])[0]
    pursue_html = ""
    if first:
        fchips = ((first.get("src") or {}).get("chips") or [])[:2]
        pursue_html = ("<div class='pf'><div class='pfk'>Pursue First</div><div class='pft'>%s</div><div class='pfc'>"
                       "<span class='pill'>Now: %s</span><span class='pill'>Target: %s</span><span class='pill'>%s impact</span>%s</div>%s%s</div>") % (
            e(first.get("title") or ""), e(str(first.get("current") or "-")), e(str(first.get("target") or "-")),
            e(first.get("impactLabel") or ""), "".join("<span class='pill'>%s</span>" % e(x) for x in fchips),
            ("<div class='sub'>%s</div>" % e(first["src"]["step"])) if (first.get("src") or {}).get("step") else "",
            f2p_foot(first))
    for c in result["roadmap"]:
        rows.append("""<div class="card"><div class="rank">#%d</div><details class="cfold" open><summary><div class="t">%s</div><div class="meta"><span class="pill">%s impact</span> <span class="pill">%s</span>%s</div></summary>
<div class="body">
<div class="cv"><b>Now:</b> %s<br><b>Target:</b> %s</div>
<div class="src"><b>Where:</b> %s<br><b>How:</b> %s</div>%s</div>%s</details></div>""" % (
            c["rank"], e(c.get("title") or ""), e(c.get("impactLabel") or ""), e(c.get("slotLabel") or ""),
            (" <span class='pill'>~%s CP of gap</span>" % format(c["impactCp"], ",")) if c.get("impactCp") else "",
            e(str(c.get("current") or "")), e(str(c.get("target") or "")),
            e(c.get("where") or ""), e(c.get("how") or ""),
            ("<div class='note'>%s</div>" % e(c["note"])) if c.get("note") else "",
            f2p_foot(c)))
    gt = result.get("gearTargets") or {}
    gear_rows = "".join("<tr><td>%s</td><td class='g-%s'>%s</td><td>+%s%s</td><td>%s</td><td>%s</td><td>%s%s</td></tr>" % (
        e(g["slotLabel"]), e(g.get("grade") or ""), e(g["name"]), g.get("enchant") or 0,
        (" (Amp %d)" % g["exceed"]) if g.get("exceed") else "", e(g.get("grade") or ""),
        e(", ".join("%s %s" % (x.get("name"), x.get("value") or "") for x in g.get("stones") or []) or "-"),
        e((gt.get(g["slot"]) or {}).get("target") or "-") + (" &#10003;" if (gt.get(g["slot"]) or {}).get("met") else ""),
        ("<div class='f2pfoot'>%s &middot; %s</div>" % (e(CRAFTED_NOTE), "Crafted BiS selected" if gt[g["slot"]].get("craftedOverride") else "Dungeon gear priority"))
        if (gt.get(g["slot"]) or {}).get("f2p") else "")
        for g in s["gear"])
    stig = "".join("<span class='chip'>%s Lv.%s</span>" % (e(k["name"]), k["level"]) for k in s["skills"] if k["category"] == "Dp" and k.get("active", k["equipped"]))
    act_sk = "".join("<span class='chip'>%s Lv.%s</span>" % (e(k["name"]), k["level"]) for k in s["skills"] if k["category"] == "Active" and k.get("active", k["equipped"]))
    pas_sk = "".join("<span class='chip'>%s Lv.%s</span>" % (e(k["name"]), k["level"]) for k in s["skills"] if k["category"] == "Passive" and k.get("active", True))
    daev = "".join("<span class='chip'>%s %s/%s</span>" % (e(b["name"]), b["open"], b["total"]) for b in s["daevanion"])
    manual = "".join("<li>%s</li>" % e(c.get("title") or c["id"]) for c in result.get("manualDone") or [])
    sp = result["statPriorities"]
    return """<!doctype html><html><head><meta charset="utf-8"><title>%s - %s Min-Max Guide</title>
<style>
body{margin:0;background:#07090f;color:#dfe6f2;font:14px/1.5 "Segoe UI",Inter,Arial,sans-serif}
.wrap{max-width:1040px;margin:0 auto;padding:28px}
h1{font-weight:600;letter-spacing:.04em;margin:0;color:#f3d38a}h2{color:#8fd8ff;font-weight:600;margin-top:28px;border-bottom:1px solid #1d2636;padding-bottom:6px}
.sub{color:#8b97ab}.hero{display:flex;gap:18px;align-items:center;background:linear-gradient(135deg,#0e1422,#0a0e18);border:1px solid #23304a;border-radius:14px;padding:18px}
.hero img{width:84px;height:84px;border-radius:10px;border:1px solid #2c3a55}
.kpis{display:flex;gap:22px;margin-left:auto}.kpi b{display:block;font-size:24px;color:#f3d38a}.kpi span{color:#8b97ab;font-size:12px;text-transform:uppercase;letter-spacing:.08em}
.card{display:flex;gap:14px;background:#0c111c;border:1px solid #1d2636;border-radius:12px;padding:14px;margin:10px 0}.card details.cfold{flex:1;min-width:0}.card details.cfold>summary{cursor:pointer;list-style:none;display:block;position:relative;padding-right:22px}.card details.cfold>summary::-webkit-details-marker{display:none}.card details.cfold>summary::after{content:"\25BE";position:absolute;right:2px;top:0;color:#8b98ad}.card details.cfold:not([open])>summary::after{content:"\25B8"}
.rank{font-size:22px;font-weight:700;color:#f3d38a;min-width:52px}.t{font-size:16px;font-weight:600;color:#fff}
.pill{display:inline-block;border:1px solid #2c3a55;border-radius:999px;padding:1px 9px;font-size:12px;color:#8fd8ff;margin-right:4px}
.cv{margin-top:6px}.src{margin-top:6px;color:#b9c4d6}.note{margin-top:6px;color:#e0b15a;font-size:12px}
.f2pfoot{margin-top:6px;padding-top:5px;border-top:1px dashed #23304a;color:#7f8ca3;font-size:11.5px}
.pf{border:1px solid #5a4a26;border-radius:12px;padding:12px 16px;margin:14px 0;background:rgba(232,196,119,.06)}
.pfk{font-size:11px;letter-spacing:.18em;color:#e8c477;text-transform:uppercase}.pft{font-size:17px;font-weight:600;color:#fff}.pfc{margin-top:6px}
table{width:100%%;border-collapse:collapse}td,th{border-bottom:1px solid #1d2636;padding:6px 8px;text-align:left}
.g-Heroic{color:#ff9a3c}.g-Unique{color:#ffd75a}.g-Special{color:#5ad1ff}.g-Epic{color:#c58cff}.g-Rare{color:#5aa2ff}
.chip{display:inline-block;background:#111827;border:1px solid #23304a;border-radius:8px;padding:3px 8px;margin:3px}
footer{margin-top:30px;color:#66738a;font-size:12px}
</style></head><body><div class="wrap">
<div class="hero">%s<div><h1>%s</h1><div class="sub">%s &middot; %s &middot; %s &middot; Lv.%s &middot; %s</div>
<div class="sub">Build goals: %s</div></div>
<div class="kpis"><div class="kpi"><b>%s</b><span>Combat Power</span></div><div class="kpi"><b>%s</b><span>Item Level</span></div></div></div>
%s
<h2>Upgrade Roadmap (#1 = pursue first)</h2>%s
%s
<h2>Stat priorities for these goals</h2>
<div>Weapon manastones: %s<br>Armor manastones: %s<br>Accessory soulstones: %s<br>Theostones: %s</div>
<h2>Equipped Gear &middot; Current vs Optimal%s</h2><table><tr><th>Slot</th><th>Item</th><th>Enchant</th><th>Grade</th><th>Manastones / Soulstones</th><th>Optimal target</th></tr>%s</table>
<h2>Active Skills</h2><div>%s</div>
<h2>Passive Skills</h2><div>%s</div>
<h2>Stigmas (active)</h2><div>%s</div><div class="sub">%s</div>
<h2>Daevanion &middot; Current vs Optimal</h2><div>%s</div><h2>Titles &middot; Current vs Optimal</h2>%s
<h2>Wings &amp; Pet</h2><div>%s &middot; %s</div>
<footer>Generated by Aion 2 Min-Max Studio on %s from PlayNC's public Aion 2 API. Benchmark: %s. Impact CP figures are estimates that split the gap to the benchmark median across open upgrades.</footer>
</div></body></html>""" % (
        e(s["name"] or ""), e(s.get("className") or ""),
        ("<img src='%s' alt=''>" % e(s["profileImage"])) if s.get("profileImage") else "",
        e(s["name"] or ""), e(s.get("className") or ""), e(s.get("serverName") or ""), e(s.get("region") or ""),
        e(str(s.get("level") or "")), e(s.get("raceName") or ""), e(goal_txt),
        format(s.get("combatPower") or 0, ","), format(s.get("itemLevel") or 0, ","),
        pursue_html,
        "".join(rows) or "<p>All benchmark upgrades complete.</p>",
        ("<h2>Manually marked completed</h2><ul>%s</ul>" % manual) if manual else "",
        e(", ".join(sp["weapon"])), e(", ".join(sp["armor"])), e(", ".join(sp["accessory"])),
        e(", ".join(sp["theostones"]) or "-"),
        " (Dungeon Gear Only)" if result.get("dungeonMode") else "",
        gear_rows, act_sk or "-", pas_sk or "-", stig or "-", e(STIGMA_NOTE), daev_boards_html, title_html, e(s.get("wing") or "-"), e((s.get("pet") or "-") + (" (Lv.%s)" % s["petLevel"] if s.get("petLevel") else "")),
        e(result.get("savedAt") or ""), e(((result.get("benchmark") or {}).get("source")) or "general rules"))


# --------------------------------------------------------------------------
# In-app updater (updates app files in place; never touches the .exe, runtime/,
# or saved profiles, so Windows SmartScreen does not re-trigger)
# --------------------------------------------------------------------------
UPDATE_LOCK = threading.Lock()
ALLOWED_UPDATE_FILES = {"aion2_minmax.py", "README.md"}
ALLOWED_UPDATE_DIRS = ("ui/", "data/")
MAX_UPDATE_BYTES = 200 * 1024 * 1024
LISTEN_PORT = None
HTTPD = None


def parse_version(v):
    v = str(v or "").strip()
    if v[:1] in ("v", "V"):
        v = v[1:]
    nums = re.findall(r"\d+", v.split("-")[0].split("+")[0])
    parts = [int(x) for x in nums[:4]]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def is_newer(latest, current):
    try:
        return parse_version(latest) > parse_version(current)
    except Exception:
        return False


def _allowed_download_url(url):
    try:
        u = urllib.parse.urlparse(url or "")
    except Exception:
        return False
    if u.scheme != "https":
        return False
    host = (u.hostname or "").lower()
    if host == "github.com":
        return u.path.startswith("/%s/releases/" % GITHUB_REPO)
    return host in ("objects.githubusercontent.com", "release-assets.githubusercontent.com",
                    "github-releases.githubusercontent.com")


def _fetch_bytes(url, timeout=20, accept="*/*", limit=MAX_UPDATE_BYTES):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        final = resp.geturl()
        data = resp.read(limit + 1)
    if len(data) > limit:
        raise ApiError("The update download is too large.", 502)
    return data, final


def update_check():
    out = {"ok": True, "currentVersion": VERSION, "latestVersion": None, "updateAvailable": False,
           "releaseName": None, "releaseUrl": None, "downloadUrl": None, "notes": None, "offline": False}
    api_url = os.environ.get("AION2_UPDATE_API") or ("https://api.github.com/repos/%s/releases/latest" % GITHUB_REPO)
    try:
        raw, _ = _fetch_bytes(api_url, timeout=5, accept="application/vnd.github+json", limit=4 * 1024 * 1024)
        rel = json.loads(raw.decode("utf-8"))
    except Exception as ex:
        out["offline"] = True
        out["error"] = "Could not check for updates (%s)." % ex
        return out
    tag = rel.get("tag_name") or ""
    latest = tag[1:] if tag[:1] in ("v", "V") else tag
    dl = None
    for a in rel.get("assets") or []:
        if (a.get("name") or "").lower() == "aion2_minmax_studio.zip":
            dl = a.get("browser_download_url")
            break
    if not dl:
        for a in rel.get("assets") or []:
            if (a.get("name") or "").lower().endswith(".zip"):
                dl = a.get("browser_download_url")
                break
    out.update({"latestVersion": latest or None, "releaseName": rel.get("name"),
                "releaseUrl": rel.get("html_url"), "downloadUrl": dl,
                "notes": (rel.get("body") or "")[:4000]})
    out["updateAvailable"] = bool(latest) and is_newer(latest, VERSION) and bool(dl)
    return out


def _safe_member(name):
    """Map a zip member to a relative app path if it is part of the safe payload."""
    name = name.replace("\\", "/")
    if name.startswith("/") or ".." in name.split("/"):
        return None
    parts = [x for x in name.split("/") if x not in ("", ".")]
    if not parts:
        return None
    # strip a single top-level folder such as Aion2_MinMax_Studio/
    if parts[0] not in ALLOWED_UPDATE_FILES and (parts[0] + "/") not in ALLOWED_UPDATE_DIRS and len(parts) > 1:
        parts = parts[1:]
    rel = "/".join(parts)
    if rel in ALLOWED_UPDATE_FILES:
        return rel
    if rel.startswith(ALLOWED_UPDATE_DIRS) and len(parts) >= 2 and not rel.endswith("/"):
        if any(x.startswith(".") for x in parts):
            return None
        return rel
    return None


def extract_update_zip(zip_bytes, app_dir=None):
    """Extract only aion2_minmax.py, ui/*, data/*, README.md into app_dir atomically."""
    import io
    import zipfile
    app_dir = Path(app_dir or BASE_DIR)
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except Exception:
        raise ApiError("The downloaded update is not a valid zip file.", 502)
    payload = {}
    for info in zf.infolist():
        if info.is_dir():
            continue
        rel = _safe_member(info.filename)
        if rel:
            payload[rel] = zf.read(info)
    if "aion2_minmax.py" not in payload:
        raise ApiError("The downloaded update does not contain the app files.", 502)
    try:
        compile(payload["aion2_minmax.py"].decode("utf-8"), "aion2_minmax.py", "exec")
    except Exception:
        raise ApiError("The downloaded update failed its integrity check.", 502)
    staging = app_dir / ".update_staging"
    backup = app_dir / ".update_backup"
    shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(backup, ignore_errors=True)
    for rel, data in payload.items():
        dst = staging / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
    replaced = []
    try:
        for rel in sorted(payload):
            target = app_dir / rel
            if target.exists():
                b = backup / rel
                b.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, b)
        for rel in sorted(payload):
            target = app_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging / rel, target)
            replaced.append(rel)
    except Exception as ex:
        for rel in replaced:
            b = backup / rel
            if b.exists():
                shutil.copy2(b, app_dir / rel)
        raise ApiError("Could not write the update (%s). The app folder may be read-only." % ex, 500)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(backup, ignore_errors=True)
    new_version = None
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', payload["aion2_minmax.py"].decode("utf-8", "replace"), re.M)
    if m:
        new_version = m.group(1)
    return {"files": replaced, "newVersion": new_version}


def _restart_after_update(delay=0.4):
    time.sleep(delay)
    port = LISTEN_PORT or 8742
    script = str(BASE_DIR / "aion2_minmax.py")
    exe = sys.executable
    if os.name == "nt" and exe.lower().endswith("python.exe"):
        pw = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(pw):
            exe = pw
    args = [exe, script, "--port", str(port), "--exact-port", "--no-browser", "--wait-port"]
    kwargs = {"cwd": str(BASE_DIR), "close_fds": True}
    if os.name == "nt":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    try:
        if HTTPD is not None:
            HTTPD.shutdown()
    except Exception:
        pass
    try:
        subprocess.Popen(args, **kwargs)
    except Exception:
        pass
    time.sleep(0.2)
    os._exit(0)


def apply_update(body):
    if not UPDATE_LOCK.acquire(blocking=False):
        raise ApiError("An update is already in progress.", 409)
    try:
        info = update_check()
        if info.get("offline"):
            raise ApiError("Could not reach GitHub to download the update. Check your internet connection.", 502)
        if not info.get("updateAvailable") and not body.get("force"):
            raise ApiError("You already have the latest version (v%s)." % VERSION, 409)
        url = info.get("downloadUrl")
        if not _allowed_download_url(url):
            raise ApiError("The update download link is not a trusted GitHub release URL.", 502)
        try:
            data, final = _fetch_bytes(url, timeout=60)
        except ApiError:
            raise
        except Exception as ex:
            raise ApiError("Could not download the update (%s)." % ex, 502)
        if not _allowed_download_url(final):
            raise ApiError("The update download was redirected to an untrusted location.", 502)
        res = extract_update_zip(data)
    finally:
        UPDATE_LOCK.release()
    if not body.get("noRestart"):
        threading.Thread(target=_restart_after_update, daemon=True).start()
    return {"ok": True, "newVersion": res.get("newVersion") or info.get("latestVersion"),
            "restarting": not body.get("noRestart"), "files": res["files"]}


# --------------------------------------------------------------------------
# HTTP server
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "Aion2MinMaxStudio/" + VERSION

    def log_message(self, fmt, *args):
        if VERBOSE:
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except ValueError:
            raise ApiError("Invalid JSON body.", 400)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)
        try:
            if u.path == "/brotli_decode.js":
                with open(RES_DIR / "ui" / "brotli_decode.js", "r", encoding="utf-8") as f:
                    return self._send(200, f.read(), "application/javascript; charset=utf-8")
            if u.path == "/app.js":
                with open(RES_DIR / "ui" / "app.js", "r", encoding="utf-8") as f:
                    return self._send(200, f.read(), "application/javascript; charset=utf-8")
            if u.path in ("/", "/index.html"):
                with open(UI_FILE, "r", encoding="utf-8") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if u.path == "/api/health":
                return self._send(200, {"ok": True, "app": APP_NAME, "version": VERSION})
            if u.path == "/api/search":
                r = search_characters(qs.get("name", [""])[0], qs.get("region", ["nae"])[0],
                                      qs.get("serverId", [None])[0])
                return self._send(200, r)
            if u.path == "/api/profiles":
                return self._send(200, dict(app_state(), profiles=list_profiles()))
            if u.path == "/api/state":
                return self._send(200, app_state())
            if u.path == "/api/update-check":
                return self._send(200, update_check())
            if u.path == "/api/meta":
                return self._send(200, {"ok": True, "regions": BENCH["regions"], "gates": BENCH["gates"],
                                        "version": VERSION})
            if u.path == "/api/benchmarks":
                return self._send(200, BENCH)
            return self._send(404, {"ok": False, "error": "Not found"})
        except ApiError as ex:
            return self._send(ex.status, {"ok": False, "error": str(ex)})
        except Exception as ex:
            return self._send(500, {"ok": False, "error": "Unexpected error: %s" % ex})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        try:
            body = self._body()
            if u.path == "/api/analyze":
                return self._send(200, analyze(body, record=not body.get("dryRun")))
            if u.path == "/api/import-notmeter":
                return self._send(200, import_notmeter(body))
            if u.path == "/api/override":
                return self._send(200, set_override(body))
            if u.path == "/api/crafted-slots":
                return self._send(200, set_crafted_slot(body))
            if u.path == "/api/goals":
                return self._send(200, set_goals(body))
            if u.path == "/api/stigmas-maxed":
                return self._send(200, set_stigmas_maxed(body))
            if u.path == "/api/skill-levels":
                return self._send(200, set_skill_level(body))
            if u.path == "/api/active-skills":
                return self._send(200, set_active_skill(body))
            if u.path == "/api/apply-update":
                return self._send(200, apply_update(body))
            if u.path == "/api/profiles/delete":
                return self._send(200, delete_profile(body))
            if u.path == "/api/export":
                res = analyze(dict(body, dryRun=True), record=False)
                doc = export_html(res)
                fname = "Aion2_MinMax_%s.html" % safe_name(res["snapshot"]["name"])
                if body.get("download"):
                    return self._send(200, doc, "text/html; charset=utf-8",
                                      {"Content-Disposition": "attachment; filename=\"%s\"" % fname})
                return self._send(200, {"ok": True, "filename": fname, "html": doc})
            if u.path == "/api/quit":
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return self._send(200, {"ok": True})
            return self._send(404, {"ok": False, "error": "Not found"})
        except ApiError as ex:
            return self._send(ex.status, {"ok": False, "error": str(ex)})
        except Exception as ex:
            return self._send(500, {"ok": False, "error": "Unexpected error: %s" % ex})


VERBOSE = False


def pick_port(preferred):
    for p in [preferred] + list(range(preferred + 1, preferred + 40)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def find_app_browser():
    cands = []
    if sys.platform.startswith("win"):
        for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if not base:
                continue
            cands += [os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                      os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")]
    elif sys.platform == "darwin":
        cands += ["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    else:
        for n in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
            p = shutil.which(n)
            if p:
                cands.append(p)
    for c in cands:
        if os.path.exists(c):
            return c
    return None


def open_window(url):
    exe = find_app_browser()
    if exe:
        try:
            BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            return subprocess.Popen([exe, "--app=" + url, "--user-data-dir=%s" % BROWSER_PROFILE_DIR,
                                     "--window-size=1440,920", "--no-first-run", "--no-default-browser-check"])
        except Exception:
            pass
    webbrowser.open(url)
    return None


def main():
    global VERBOSE
    ap = argparse.ArgumentParser(description=APP_NAME)
    ap.add_argument("--port", type=int, default=8742)
    ap.add_argument("--no-browser", action="store_true", help="do not open a window (headless)")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--exact-port", action="store_true", help="bind exactly --port (used after an in-app update)")
    ap.add_argument("--wait-port", action="store_true", help="retry binding for a few seconds")
    args = ap.parse_args()
    VERBOSE = args.verbose
    try:
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    migrate_legacy_profiles(PROFILE_DIR)
    global LISTEN_PORT, HTTPD
    httpd = None
    if args.exact_port or args.wait_port:
        deadline = time.time() + 15
        while httpd is None:
            try:
                httpd = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
            except OSError:
                if time.time() > deadline:
                    raise
                time.sleep(0.25)
        port = args.port
    else:
        port = pick_port(args.port)
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    LISTEN_PORT = port
    HTTPD = httpd
    url = "http://127.0.0.1:%d/" % port
    print("%s %s running at %s" % (APP_NAME, VERSION, url), flush=True)
    proc = None
    if not args.no_browser:
        proc = open_window(url)
    try:
        if proc is not None:
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            proc.wait()  # closing the app window stops the local server
        else:
            httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
