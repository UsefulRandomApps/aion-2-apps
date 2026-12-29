#!/usr/bin/env python3
"""Aion 2 Min-Max Studio - local, zero-dependency character min-max guide.

Runs a small HTTP server on 127.0.0.1 and opens a standalone app window
(Edge/Chrome --app). All game data comes from PlayNC's public Aion 2 web API
(plus public aion2tierlist.com class pages for non-Templar benchmarks).
Nothing touches the game client.
"""
import argparse
import collections
import copy
import datetime as _dt
import html
import importlib
import importlib.util
import dataclasses
import json
import math
import os
import re
import functools as _cc_functools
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
    override = os.environ.get("AION2_PROFILE_DIR")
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
VERSION = "1.5.0"
APP_VERSION = VERSION
UPDATE_CHANNEL = "live"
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

APP_CODE_DIR = RES_DIR if (RES_DIR / "sim_engine.py").is_file() or not (BASE_DIR / "sim_engine.py").is_file() else BASE_DIR
APP_MODULES = ("specialty_fixes", "sim_engine")
# Live v1.4.0 updaters only extract data/, ui/, the main script and README.
# These transport files deliver the new root modules without making data/ importable.
LEGACY_MODULE_MIGRATIONS = {"data/%s.py.migrate" % name: name + ".py" for name in APP_MODULES}


def _normalize_path(path):
    return os.path.normcase(os.path.abspath(str(path)))


def _prioritize_app_root():
    root = str(Path(APP_CODE_DIR))
    if not (Path(root) / "sim_engine.py").is_file() and (Path(BASE_DIR) / "sim_engine.py").is_file():
        root = str(Path(BASE_DIR))
    ignored = {_normalize_path(Path(BASE_DIR) / "data"), _normalize_path(Path(RES_DIR) / "data")}
    kept = []
    for entry in sys.path:
        if isinstance(entry, str):
            normalized = _normalize_path(entry or os.getcwd())
            if (entry and normalized == _normalize_path(root)) or normalized in ignored:
                continue
        kept.append(entry)
    sys.path[:] = [root] + kept


def cleanup_stale_code(app_dir=None):
    """Migrate modules from legacy updates, then remove data/ code and cached bytecode."""
    root = Path(app_dir) if app_dir is not None else Path(BASE_DIR)
    removed = []

    def remove(path):
        try:
            path.unlink()
            removed.append(path.relative_to(root).as_posix())
        except FileNotFoundError:
            pass
        except OSError as ex:
            print("Could not remove stale app file %s: %s" % (path.name, ex), file=sys.stderr)

    try:
        data = root / "data"
        if data.is_dir() and not data.is_symlink():
            for rel, target_name in LEGACY_MODULE_MIGRATIONS.items():
                incoming = root / rel
                if incoming.is_file() and not incoming.is_symlink():
                    target = root / target_name
                    try:
                        if not target.exists():
                            compile(incoming.read_bytes().decode("utf-8"), target_name, "exec")
                            os.replace(incoming, target)
                            removed.append(rel)
                        else:
                            remove(incoming)
                    except Exception as ex:
                        print("Could not migrate app module %s: %s" % (target_name, ex), file=sys.stderr)
            for folder, dirs, files in os.walk(data, topdown=True, followlinks=False):
                folder_path = Path(folder)
                in_cache = "__pycache__" in folder_path.relative_to(data).parts
                for fn in files:
                    f = folder_path / fn
                    if in_cache or f.suffix.lower() in (".py", ".pyc", ".pyo", ".pyw", ".pyd"):
                        remove(f)
            caches = [x for x in data.rglob("__pycache__") if x.is_dir() and not x.is_symlink()]
            for cache in sorted(caches, key=lambda x: len(x.parts), reverse=True):
                shutil.rmtree(cache, ignore_errors=True)
        cache = root / "__pycache__"
        if cache.is_dir() and not cache.is_symlink():
            for f in cache.iterdir():
                if (f.is_file() or f.is_symlink()) and f.name.split(".")[0] in ("aion2_minmax", "sim_engine", "specialty_fixes"):
                    remove(f)
            try:
                cache.rmdir()
            except OSError:
                pass
    except OSError as ex:
        print("Could not clean stale app files: %s" % ex, file=sys.stderr)
    importlib.invalidate_caches()
    return removed


_APP_LOAD_LOCK = threading.RLock()
_APP_MODULE_PATHS = {}


def _load_app_module(name):
    """Load a bundled module strictly from the app's own code directory."""
    if name not in APP_MODULES:
        raise ImportError("Unknown app module: %s" % name)
    existing = sys.modules.get(name)
    if existing is not None:
        filename = getattr(existing, "__file__", None)
        if filename is not None and filename == _APP_MODULE_PATHS.get(name):
            return existing
    with _APP_LOAD_LOCK:
        root = Path(APP_CODE_DIR)
        path = root / (name + ".py")
        if not path.is_file() and (Path(BASE_DIR) / (name + ".py")).is_file():
            root = Path(BASE_DIR)
            path = root / (name + ".py")
        _prioritize_app_root()
        existing = sys.modules.get(name)
        if existing is not None and getattr(existing, "__file__", None):
            if _normalize_path(existing.__file__) == _normalize_path(path):
                return existing
        spec = importlib.util.spec_from_file_location(name, str(path))
        if spec is None or spec.loader is None:
            raise ImportError("Could not load app module: %s" % name)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
            _APP_MODULE_PATHS[name] = module.__file__
        except BaseException:
            if sys.modules.get(name) is module:
                if existing is not None:
                    sys.modules[name] = existing
                else:
                    sys.modules.pop(name, None)
            raise
        return module


if not getattr(sys, "frozen", False):
    cleanup_stale_code(BASE_DIR)
_prioritize_app_root()

DATA_FILE = RES_DIR / "data" / "benchmarks.json"
UI_FILE = RES_DIR / "ui" / "index.html"
LEGACY_PROFILE_DIR = BASE_DIR / "profiles"


def default_profiles_dir():
    """Persistent per-user data folder, outside the app folder, so updates and fresh
    unzipped copies never lose saved characters. AION2_PROFILE_DIR overrides it."""
    override = os.environ.get("AION2_PROFILE_DIR")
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
    host = urllib.parse.urlparse(url).netloc
    code = getattr(last, "code", None)
    if code in (520, 521, 522, 523, 524, 502, 503, 504):
        raise ApiError("PlayNC's servers are temporarily busy or unreachable — try again in a minute, or use Import NotMeter.")
    if code == 404:
        raise ApiError("Character or data was not found on PlayNC.")
    if code == 429:
        raise ApiError("PlayNC rate-limited the request — wait a few seconds and try again.")
    if "timed out" in str(last).lower():
        raise ApiError("Connection to %s timed out — check your internet or use Import NotMeter." % host)
    raise ApiError("Could not reach %s right now — try again shortly or use Import NotMeter." % host)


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
CLASS_SLUGS = {"templar", "gladiator", "assassin", "ranger", "sorcerer", "spiritmaster", "cleric", "chanter", "brawler"}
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


def local_benchmark(class_name):
    """Use cached or bundled benchmark data without waiting for the network."""
    cls = (class_name or "").strip().lower()
    if cls == "templar":
        return bundled_class("templar"), None
    cached = BENCH_CACHE.get(cls)
    if cached:
        return cached[1], cached[2]
    b = bundled_class(cls)
    if b is not None:
        return b, "Saved character opened locally with the bundled benchmark. Refresh to get the latest data."
    return None, "No top-player benchmark is published for %s, so the guide uses general upgrade rules." % (class_name or "this class")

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
                "serverName": d.get("serverName") or last.get("serverName"), "name": d.get("name"), "className": d.get("className") or last.get("className"),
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
                if lvl < 0 or lvl > SKILL_LEVEL_CAP:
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


def _engine_goal_weights(goals, skill_path="balanced"):
    """Unified (off_weight, def_weight, allow_cc) used across Gear, Skills, Daevanion, and Roadmap."""
    gs = set(goals or [])
    has_dps = "dps" in gs
    has_tank = "tank" in gs
    if has_tank and not has_dps:
        off_w, def_w = 0.35, 1.65
    elif has_dps and not has_tank:
        off_w, def_w = 1.50, 0.35
    elif has_tank and has_dps:
        off_w, def_w = 1.10, 1.00
    else:
        off_w, def_w = 1.15, 0.70
    sp = (skill_path or "balanced").lower()
    if sp == "offensive":
        off_w *= 1.35
        def_w *= 0.40
    elif sp == "defensive":
        off_w *= 0.50
        def_w *= 1.60
    return off_w, def_w, _goals_allow_cc(goals)


# Typical per-slot stone magnitudes (apples-to-apples comparison across Aion 2 manastones & soulstones)
_STONE_TYPICAL_VALUE = {
    "Attack": (35.0, False),
    "Attack Bonus": (35.0, False),
    "PvP Attack": (38.0, False),
    "PvE Attack": (38.0, False),
    "Double Chance": (3.0, True),
    "Damage Boost": (3.0, True),
    "PvE Damage Boost": (3.2, True),
    "PvP Damage Boost": (3.2, True),
    "Critical Damage Boost": (3.5, True),
    "Critical Hit": (45.0, False),
    "PvP Critical Hit": (45.0, False),
    "Penetration": (85.0, False),
    "Accuracy": (45.0, False),
    "Accuracy Bonus": (45.0, False),
    "Combat Speed": (2.0, True),
    "Multi-Hit Chance": (3.0, True),
    "Perfect Chance": (3.0, True),
    "HP": (450.0, False),
    "Defense": (125.0, False),
    "Defense Bonus": (125.0, False),
    "Block": (95.0, False),
    "Evasion": (95.0, False),
    "PvE Damage Tolerance": (2.5, True),
    "PvP Damage Tolerance": (2.5, True),
    "Damage Tolerance": (2.5, True),
    "Critical Hit Resist": (45.0, False),
}

# Only real Aion 2 manastone/soulstone stats verified in data/benchmarks.json
_VALID_MANASTONE_POOL = [
    "Attack", "Critical Hit", "Accuracy Bonus",
    "HP", "Defense", "Block", "Evasion Bonus", "Critical Hit Resist", "MP",
]


def stone_targets(bench, group, goals, val_ctx=None):
    goals_f = [g for g in goals or [] if g in ("dps", "tank", "pve", "pvp")]
    rows = ((bench or {}).get("manastones") or {}).get(group) or []
    base = [r[0] for r in rows]
    if not bench:
        base = [s for s in _VALID_MANASTONE_POOL if s != "MP"]
    allow_cc = _goals_allow_cc(goals_f)
    if not allow_cc:
        base = [s for s in base if not _is_cc_stat(s)]

    if val_ctx:
        try:
            se = _get_sim_engine()
            off_w, def_w, allow_cc_e = _engine_goal_weights(goals_f)
            if "dps" in goals_f and "tank" not in goals_f:
                def_w = 0.08 if group in ("weapon", "accessory") else 0.25
            # Strictly restrict candidates to real manastones that can roll on this slot (from benchmarks.json)
            pool = list(base) if base else list(_VALID_MANASTONE_POOL)
            for s in _VALID_MANASTONE_POOL:
                if s not in pool:
                    pool.append(s)
            scored = []
            seen_keys = set()
            for s in pool:
                if not allow_cc_e and _is_cc_stat(s):
                    continue
                if val_ctx.get("critAtCap") and not val_ctx.get("isPvP") and "critical hit" in s.lower() and "resist" not in s.lower():
                    continue
                val, is_pct = _STONE_TYPICAL_VALUE.get(s, (30.0, False))
                sc = se.score_stat_delta(val_ctx, s, val, is_pct, off_w, def_w, allow_cc_e)
                if group == "armor" and s in DEFENSE_STONES and "tank" in goals_f:
                    sc *= 1.15
                elif group in ("weapon", "accessory") and s in OFFENSE_STONES and "tank" not in goals_f:
                    sc *= 1.08
                rk = _roll_key(s)
                if sc > 0.005 and rk not in seen_keys:
                    seen_keys.add(rk)
                    scored.append((sc, s))
            scored.sort(key=lambda x: (-x[0], x[1]))
            if scored:
                return [s for _, s in scored[:4]]
        except Exception:
            pass

    dps_list = [s for s in base if s in OFFENSE_STONES] or ["Attack", "Critical Hit", "Accuracy Bonus"]
    tank_list = [s for s in base if s in DEFENSE_STONES] or ["HP", "Defense", "Block"]
    pvp_list = ["PvP Critical Hit", "PvP Attack", "PvP Damage Boost", "Critical Hit Resist", "HP"]
    if not goals_f:
        return base[:4] or dps_list
    out = []
    for g in goals_f:
        lst = {"dps": dps_list, "tank": tank_list, "pve": dps_list, "pvp": pvp_list}[g]
        for s in lst:
            if s not in out:
                out.append(s)
    return out[:5]


def _is_cc_only_item_effect(text):
    txt = str(text or "")
    if not txt:
        return False
    if re.search(r"\bdeal(?:s)?\b[^.]{0,60}\bdamage\b|\brestores?\b|\bheals?\b", txt, re.I):
        # A conditional effect that only occurs on a controlled target is still CC-only.
        mt = _CC_TARGET_RE.search(txt)
        return bool(mt and _CC_TERM_RE.search(mt.group(1)) and not re.search(r"stagger|exhaust", mt.group(1), re.I))
    return bool(_CC_TERM_RE.search(txt) or _CC_CHANCE_RE.search(txt) or _CC_RES_DOWN_RE.search(txt)) and not re.search(
        r"\bresist\b", txt, re.I) or bool(_CC_RES_DOWN_RE.search(txt))


def shared_theostones():
    """General fallback for classes without a published benchmark; not class-specific adoption."""
    found = {}
    for b in (BENCH.get("classes") or {}).values():
        for r in b.get("theostones") or []:
            n = r.get("name")
            if n and n not in found:
                found[n] = {"name": n, "effect": r.get("effect") or ""}
    return list(found.values())


def theo_targets(bench, goals):
    goals = [g for g in goals or [] if g in ("dps", "tank", "pve", "pvp")]
    rows = (bench or {}).get("theostones") or []
    if not bench:
        rows = shared_theostones()
    if not _goals_allow_cc(goals):
        rows = [r for r in rows if not _is_cc_only_item_effect(r.get("effect"))]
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


def _cc_item_dead(name):
    info = catalog_lookup(name) if name else None
    if not isinstance(info, dict):
        return False
    effect = info.get("effect") or info.get("desc") or info.get("description") or ""
    if isinstance(effect, str) and _is_cc_only_item_effect(effect):
        return True
    stats = info.get("stats")
    if isinstance(stats, dict) and stats:
        return all(_is_cc_stat(k) for k in stats)
    return False


def _cc_filter_gear_target(b):
    effect = b.get("effect") or b.get("desc") or ""
    primary_dead = _cc_item_dead(b.get("item")) or (isinstance(effect, str) and _is_cc_only_item_effect(effect))
    alts = list(b.get("alts") or [])
    live_alts = [a for a in alts if not _cc_item_dead(parse_alt(a)[0])]
    if not primary_dead and len(live_alts) == len(alts):
        return b
    out = dict(b, alts=live_alts)
    if primary_dead:
        if not live_alts:
            return None
        out["item"] = parse_alt(live_alts[0])[0]
        out["alts"] = live_alts[1:]
        out.pop("adoptionPct", None)
        out.pop("avgEnchant", None)
    return out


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
        if b and not _goals_allow_cc(goals):
            b = _cc_filter_gear_target(b)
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


def finalize_stones(c, goals, val_ctx=None):
    """Fill goal-dependent fields for manastone/theostone candidates. Returns False if complete."""
    bench = c.pop("_bench", None)
    if c["kind"] == "stones":
        targets = stone_targets(bench, c["group"], goals, val_ctx=val_ctx)
        tkeys = {_roll_key(t) for t in targets}
        good = [s for s in c["stones"] if _roll_key(s.get("name")) in tkeys]
        off = [s for s in c["stones"] if _roll_key(s.get("name")) not in tkeys]
        bad = c["empty"] + len(off)
        if bad == 0:
            return False
        word = c["stoneWord"]
        c["title"] = "%s: %s" % (word, c["slotLabel"])
        c["current"] = "%d/%d slots filled; %d on-goal (%s)" % (len(c["stones"]), c["total"], len(good), ", ".join(targets))
        c["target"] = "All %d slots with %s" % (c["total"], " / ".join(targets))
        c["offList"] = ["%s %s" % (s.get("name"), s.get("value") or "") for s in off]
        c["why"] = "%d empty slot(s) and %d stone(s) outside your engine-ranked goal stats." % (c["empty"], len(off))
        if val_ctx and targets:
            try:
                se = _get_sim_engine()
                off_w, def_w, allow_cc_e = _engine_goal_weights(goals)
                top_val, top_pct = _STONE_TYPICAL_VALUE.get(targets[0], (30.0, False))
                per_slot_sc = se.score_stat_delta(val_ctx, targets[0], top_val, top_pct, off_w, def_w, allow_cc_e)
                mult = max(0.75, min(1.25, 0.85 + per_slot_sc * 0.04))
                c["base"] = round((5.0 * bad + 4.0) * mult, 2)
                c["estDpsPct"] = round(bad * (val_ctx["statPctPerUnit"].get(
                    se._STAT_NAME_MAP.get(targets[0].lower(), ("", "off", 1.0))[0], 0.0
                ) * (top_val if top_pct else top_val)), 2) if targets[0].lower() in se._STAT_NAME_MAP and se._STAT_NAME_MAP[targets[0].lower()][1] == "off" else 0.0
            except Exception:
                c["base"] = 5.0 * bad + 4
        else:
            c["base"] = 5.0 * bad + 4
        if val_ctx and val_ctx.get("critAtCap") and not val_ctx.get("isPvP"):
            if any("critical hit" in (s.get("name") or "").lower() for s in off):
                c["why"] += " Critical Hit is at the 50%% boss cap — swapping to %s yields real DPS." % targets[0]
        c["targets"] = targets
    elif c["kind"] == "theo":
        targets = theo_targets(bench, goals)
        names = [n for _, n in c["currentList"]]
        ok = [n for n in names if n in targets]
        if targets and len(ok) >= max(1, min(c["slots"] or 1, 2)):
            return False
        if not targets:
            return False
        c["title"] = "Theostones: engrave " + " or ".join(t.replace("Theostone: ", "") for t in targets[:2])
        c["current"] = ", ".join("%s: %s" % (sl, n.replace("Theostone: ", "")) for sl, n in c["currentList"]) or "None engraved"
        c["target"] = " / ".join(targets)
        c["why"] = "Most-used Theostones among top players (PvP favours control effects; PvE favours damage effects)."
        c["base"] = 20 + 6 * max(0, (c["slots"] or 1) - len(ok))
    return True


def goal_multiplier(w, goals):
    idx = {"dps": 0, "tank": 1, "pve": 2, "pvp": 3}
    goals = [g for g in goals or [] if g in idx]
    if not goals:
        return sum(w) / 4.0
    return sum(w[idx[g]] for g in goals) / len(goals)


def compute_roadmap(snap, bench, goals, overrides, crafted_slots=None, val_ctx=None):
    goals = [g for g in goals if g in GOALS]
    _cls = (bench or {}).get("className") or snap.get("className") or "templar"
    if val_ctx is None:
        val_ctx = build_snapshot_valuation_context(snap, goals, _cls)
    cands = build_candidates(snap, bench, goals, crafted_slots)
    if not _goals_allow_cc(goals):
        _sm = _class_skill_map(_cls)[0]
        _filtered = []
        for _c in cands:
            _kind = _c.get("kind")
            _id = str(_c.get("id") or "")
            if _kind in ("skill", "stigma") and _is_cc_only_skill(_sm.get(_id.split(":", 1)[-1])):
                continue
            if _kind == "daevanion":
                _ratio = _cc_board_ratio(snap, bench, goals, _id.split(":", 1)[-1])
                if _ratio <= 0:
                    continue
                if _ratio < 1:
                    _c = dict(_c, base=_c["base"] * _ratio)
            _filtered.append(_c)
        cands = _filtered

    off_w, def_w, allow_cc_e = _engine_goal_weights(goals)
    se = _get_sim_engine() if val_ctx else None

    overrides = overrides or {}
    open_items, done_items = [], []
    for c in cands:
        c["_bench"] = bench
        if c["kind"] in ("stones", "theo"):
            if not finalize_stones(c, goals, val_ctx=val_ctx):
                c.pop("_bench", None)
                continue
        c.pop("_bench", None)
        score = c["base"] * goal_multiplier(c["w"], goals)

        # Engine-driven valuation alignment across Skills, Stigmas, Gear, and Stones
        if val_ctx and se:
            kind = c.get("kind")
            cid = str(c.get("id") or "")
            if kind in ("skill", "stigma"):
                sname = cid.split(":", 1)[-1]
                sd = (val_ctx.get("skillDeltas") or {}).get(sname)
                if sd is not None:
                    # Estimate remaining level gap from current/target text if present
                    m_cur = re.search(r"Lv\.?\s*(\d+)", str(c.get("current") or ""))
                    m_tgt = re.search(r"Lv\.?\s*(\d+)", str(c.get("target") or ""))
                    gap_lv = max(1, (int(m_tgt.group(1)) - int(m_cur.group(1))) if (m_cur and m_tgt) else 4)
                    eng_sc = se.score_skill_level_delta(val_ctx, sname, gap_lv, off_w, def_w, allow_cc_e)
                    if eng_sc is not None:
                        if eng_sc <= 0.01 and not allow_cc_e:
                            continue
                        dps_est = round(sd.get("dpsPctPerLevel", 0.0) * gap_lv, 2)
                        ehp_est = round(sd.get("ehpPctPerLevel", 0.0) * gap_lv, 2)
                        c["estDpsPct"] = dps_est
                        c["estEhpPct"] = ehp_est
                        # Blend engine marginal score cleanly into roadmap priority scale
                        score = max(1.0, eng_sc * 1.45 + score * 0.25)
                        if dps_est > 0 or ehp_est > 0:
                            bits = []
                            if dps_est > 0:
                                bits.append("+%.2f%% DPS" % dps_est)
                            if ehp_est > 0:
                                bits.append("+%.2f%% EHP" % ehp_est)
                            c["engineNote"] = "Sim: " + " / ".join(bits) + " (%s)" % (val_ctx.get("targetName") or "Boss")
            elif kind in ("gear", "enchant", "exceed", "soul"):
                slot = c.get("slot") or (cid.split(":", 1)[1] if ":" in cid else "")
                if slot in WEAPON_SLOTS:
                    atk_w = val_ctx["statPctPerUnit"].get("attack", 0.0) * 100.0
                    mult = max(0.75, min(1.45, 0.85 + 0.30 * off_w + atk_w * 0.08))
                    score *= mult
                elif slot in ACCESSORY_SLOTS:
                    mult = max(0.75, min(1.35, 0.85 + 0.25 * off_w))
                    score *= mult
                elif slot in ARMOR_SLOTS:
                    mult = max(0.70, min(1.45, 0.75 + 0.35 * def_w))
                    score *= mult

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


def stat_priorities(bench, goals, val_ctx=None):
    out = {}
    for grp in ("weapon", "armor", "accessory"):
        out[grp] = stone_targets(bench, grp, goals, val_ctx=val_ctx)
    out["theostones"] = theo_targets(bench, goals)
    crit_at_cap = bool(val_ctx and val_ctx.get("critAtCap") and not val_ctx.get("isPvP"))
    out["critAtCap"] = crit_at_cap
    if crit_at_cap:
        out["critCapNote"] = (
            "Critical Hit is at the 50%% boss cap (%.0f needed vs %s) — extra Critical Hit gives 0%% DPS; "
            "prioritizing %s instead."
            % (float(val_ctx.get("critFor50Pct") or 1750), val_ctx.get("targetName") or "boss", ", ".join(out["weapon"][:3]))
        )
    else:
        out["critCapNote"] = None
    if val_ctx:
        out["targetName"] = val_ctx.get("targetName")
        out["baseDps"] = val_ctx.get("baseDps")
        out["baseEhp"] = val_ctx.get("baseEhp")
        # Surface top engine stat weights for the Stats & Priorities tab
        w_rows = []
        off_w, def_w, allow_cc_e = _engine_goal_weights(goals)
        se = _get_sim_engine()
        for nm in ("Double Chance", "Damage Boost", "Critical Damage Boost", "Attack", "Penetration",
                   "Critical Hit", "Combat Speed", "Accuracy", "PvE Damage Tolerance", "HP", "Defense", "Block"):
            val, is_pct = _STONE_TYPICAL_VALUE.get(nm, (30.0, False))
            sc = se.score_stat_delta(val_ctx, nm, val, is_pct, off_w, def_w, allow_cc_e)
            unit_lbl = "+%g%%" % val if is_pct else "+%g" % val
            fld, side, _ = se._STAT_NAME_MAP.get(nm.lower(), ("", "off", 1.0))
            if side == "off":
                pct = val_ctx["statPctPerUnit"].get(fld, 0.0) * val
            else:
                pct = val_ctx["ehpPctPerUnit"].get(fld, 0.0) * val
            w_rows.append({
                "name": nm,
                "unit": unit_lbl,
                "side": side,
                "deltaPct": round(pct, 2),
                "score": round(sc, 2),
                "capped": bool(crit_at_cap and nm == "Critical Hit"),
            })
        w_rows.sort(key=lambda r: (-r["score"], r["name"]))
        out["engineWeights"] = w_rows[:8]
    focus = []
    if not goals or "dps" in goals:
        top_w = " / ".join(out["weapon"][:3])
        focus.append("Weapon & accessory upgrades, %s stones, Marchutan & Ariel boards" % top_w)
    if "tank" in goals:
        top_a = " / ".join(out["armor"][:3])
        focus.append("Armor upgrades, %s stones, defensive stigmas, Zikel board" % top_a)
    if "pve" in goals:
        focus.append("Hard Mode gates (220K / 240K CP), Punishment Arcana, Ariel board, Abyssal Waves Wings")
    if "pvp" in goals:
        focus.append("Azphel board, control Theostones, PvP stones, survivability stigmas")
    out["focus"] = focus
    return out



def _same_snapshot(a, b):
    """True when two saved snapshots differ only by savedAt."""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    aa = dict(a); bb = dict(b)
    aa.pop("savedAt", None); bb.pop("savedAt", None)
    return aa == bb


def _append_history(history, snap):
    """Append a snapshot unless it is identical to the latest saved one."""
    history = list(history or [])
    if history and _same_snapshot(history[-1], snap):
        return history[-40:]
    history.append(snap)
    return history[-40:]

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
# --------------------------------------------------------------------------
# NotMeter QuickBar: in-game skill bar pages, chain rows, skill levels and
# equipped active-skill Specialty options.
# --------------------------------------------------------------------------
QUICKBAR_KEYS = ["1", "2", "3", "4", "5", "6", "7", "8", "Q", "E", "LMB", "RMB"]


def _spec_digits(code):
    """Selected Specialty options are encoded as up to three option numbers (1-5)
    in a 4-digit code, zero padded, e.g. 2350 -> [2, 3, 5], 0140 -> [1, 4]."""
    s = "%04d" % int(code)
    if len(s) != 4 or any(ch not in "012345" for ch in s):
        return None
    out = []
    for ch in s:
        if ch != "0" and int(ch) not in out:
            out.append(int(ch))
    return out


SPACE_KEY = "Space"
_SPACE_ALIASES = {"space", "spacebar", "space bar", "space_key", "spacekey"}


@_cc_functools.lru_cache(maxsize=4096)
def _cc_break_description(desc, category):
    if category not in ("Active", "Dp") or not desc:
        return False
    low = desc.lower()
    for sent in re.split(r"(?<=[.!?])\s+", low):
        if re.search(r"\b(?:removes?|clears?|cleanses?|dispels?)\b", sent) and re.search(
                r"\b(?:stun|knockdown|paraly\w*|crowd[ -]control|cc)\b", sent) and re.search(
                r"\bfrom (?:the caster|yourself|you)\b", sent):
            return True
        if re.search(r"\bbreaks? free\b|\bescap(?:e|es)\b.{0,40}\b(?:stun|crowd|control|immobil)", sent):
            return True
        if re.search(r"\b(?:immune to|immunity to)\s+(?:all\s+)?(?:crowd[ -]control|cc|stuns?|incapacitat\w*)", sent):
            return True
        if re.search(r"\b(?:crowd[ -]control|cc|stun) immunity\b", sent):
            return True
    return False


def _is_cc_break_skill(sk):
    if not isinstance(sk, dict):
        return False
    return _cc_break_description(sk.get("desc") or "", sk.get("category") or "Active")


def _space_skill_for(ck, present=(), preferred=None, layouts=()):
    sm, _ = _class_skill_map(ck)
    escapes = [n for n, sk in sm.items() if _is_cc_break_skill(sk)]
    if preferred in escapes:
        return preferred
    for lay in layouts:
        if isinstance(lay, dict):
            keys = lay.get("keys") or {}
            if isinstance(keys, dict):
                for n in keys.get(SPACE_KEY) or []:
                    if n in escapes:
                        return n
    for n in present:
        if n in escapes:
            return n
    return escapes[0] if escapes else None


def _exported_space_slot(data, id_names):
    """Read an explicitly exported Space binding. Returns (found, [skill names])."""
    found = False
    names = []

    def add(v):
        if v is None or v == 0 or v == "":
            return
        if isinstance(v, list):
            for x in v:
                add(x)
            return
        if isinstance(v, dict):
            if isinstance(v.get("Name") or v.get("name") or v.get("SkillName"), str):
                n = v.get("Name") or v.get("name") or v.get("SkillName")
                if n not in names:
                    names.append(n)
                return
            for k in ("skills", "Skills", "skill", "Skill", "rows", "SkillId", "skillId", "Id", "id"):
                if k in v:
                    add(v[k])
                    return
            return
        n = None
        if isinstance(v, (int, float)) or (isinstance(v, str) and v.strip().isdigit()):
            num = int(v)
            n = id_names.get(num) or id_names.get(num // 10000)
        elif isinstance(v, str):
            n = v.strip()
        if n and n not in names:
            names.append(n)

    def visit(obj, depth=0):
        nonlocal found
        if depth > 4:
            return
        if isinstance(obj, dict):
            binding = next((obj[k] for k in ("key", "Key", "binding", "Binding", "bindingKey", "BindingKey", "slotName", "SlotName")
                            if isinstance(obj.get(k), str)), None)
            if binding and binding.strip().lower() in _SPACE_ALIASES and obj is not data:
                found = True
                add(obj)
                return
            for k, v in obj.items():
                if str(k).strip().lower() in _SPACE_ALIASES:
                    found = True
                    add(v)
                elif str(k).lower() in ("quickbar", "keys", "keybindings", "keybinds", "bindings", "hotkeys",
                                       "hotbar", "specialslots", "slots", "pages", "profile", "additional_slots",
                                       "additional slots", "extraslots", "space_slot"):
                    visit(v, depth + 1)
        elif isinstance(obj, list):
            for v in obj:
                if isinstance(v, (dict, list)):
                    visit(v, depth + 1)

    if isinstance(data, dict):
        for k in data:
            if str(k).lower() in ("quickbar", "keys", "keybindings", "keybinds", "bindings", "hotkeys", "hotbar", "specialslots", "extraslots") or str(k).strip().lower() in _SPACE_ALIASES:
                visit({k: data[k]})
        prof = data.get("Profile")
        if isinstance(prof, dict):
            for k in prof:
                if str(k).lower() in ("quickbar", "keybindings", "keybinds", "bindings", "hotkeys", "hotbar", "specialslots", "extraslots") or str(k).strip().lower() in _SPACE_ALIASES:
                    visit({k: prof[k]})
    return found, names


def _decode_notmeter_quickbar_base(data):
    """Decode NotMeter's QuickBar integer array.

    Layout: [activePage(1-based), pageCount] followed by pageCount pages, each starting
    with [pageNumber(1-based)] + 12 slots x 6 ints [shown, row0, row1, row2, row3, flag].
    Slots are in key order 1-8, Q, E, LMB, RMB. After the pages: a macro settings block
    (per-page step counts & delays in ms), a skill count, then skill records
    [skillId, level, baseLevel, (subId, level, baseLevel)...]; a sub id skillId*10000+code
    carries the equipped Specialty options of that skill."""
    qb = (data or {}).get("QuickBar")
    if not isinstance(qb, list) or len(qb) < 3 + 72:
        return None
    try:
        nums = [int(x) for x in qb]
    except (TypeError, ValueError):
        return None
    page_count = nums[1] if 1 <= nums[1] <= 10 else 5
    # nums[0] is the 1-based active page number (e.g. 2 -> Page 2 -> index 1)
    active = (nums[0] - 1) if 1 <= nums[0] <= page_count else 0
    id_names = {}
    for s in ((data.get("Profile") or {}).get("Skills") or []):
        try:
            sid = int(s.get("Id") or 0) // 10000
        except (TypeError, ValueError):
            continue
        if sid and s.get("Name"):
            id_names[sid] = s.get("Name")
    idx = 2
    pages = []
    for _p in range(page_count):
        if idx < len(nums) and 1 <= nums[idx] <= page_count + 2:
            idx += 1  # per-page 1-based pageNumber header
        if idx + 72 > len(nums):
            break
        cols = {}
        ids = {}
        for c, key in enumerate(QUICKBAR_KEYS):
            grp = nums[idx:idx + 6]
            idx += 6
            rows = list(grp[1:5])
            if not any(rows) and grp[0]:
                rows[0] = grp[0]
            ids[key] = rows
            cols[key] = [id_names.get(r) if r else None for r in rows]
        pages.append({"keys": cols, "ids": ids})
    if not pages:
        return None
    if not (0 <= active < len(pages)):
        active = 0
    if not any(any(v for v in rows if v) for rows in pages[active]["ids"].values()):
        for i, pg in enumerate(pages):
            if any(any(v for v in rows if v) for rows in pg["ids"].values()):
                active = i
                break
    # Decode per-page macro delay / step count from settings block immediately after pages
    macro_delay_ms = 10
    macro_step_count = None
    tail = nums[idx:]
    if len(tail) >= 5 and 0 <= tail[0] <= 10:
        mi = 1
        while mi + 2 < len(tail) and 1 <= tail[mi] <= page_count:
            pg_num = tail[mi]
            n_steps = tail[mi + 1]
            if not (0 <= n_steps <= 12) or mi + 2 + n_steps * 2 > len(tail):
                break
            steps_raw = tail[mi + 2:mi + 2 + n_steps * 2]
            if pg_num == active + 1 and n_steps > 0:
                macro_step_count = n_steps
                delays = [steps_raw[k * 2 + 1] for k in range(n_steps) if steps_raw[k * 2 + 1] >= 10]
                if delays:
                    macro_delay_ms = max(10, min(delays))
            mi += 2 + n_steps * 2
    # skill records: levels + equipped specialty options
    levels, specs, unknown = {}, {}, []
    i = 0
    while i < len(tail):
        v = tail[i]
        if 1000 <= v <= 9999:
            sid = v
            name = id_names.get(sid)
            if i + 1 < len(tail) and 0 <= tail[i + 1] <= 60 and name and name not in levels:
                levels[name] = tail[i + 1]
            j = i + 3
            while j < len(tail) and tail[j] > 9999:
                sub = tail[j]
                if sub // 10000 == sid and name:
                    digs = _spec_digits(sub % 10000)
                    if digs:
                        specs[name] = digs
                j += 3
            i = j if j > i + 1 else i + 1
            continue
        i += 1
    page = pages[active]
    for key, rows in page["ids"].items():
        for rid in rows:
            if rid and rid not in id_names and rid not in unknown:
                unknown.append(rid)
    sig_raw = json.dumps({"p": active + 1, "k": page["keys"]}, sort_keys=True)
    import hashlib
    sig = hashlib.sha1(sig_raw.encode("utf-8")).hexdigest()[:12]
    return {
        "format": nums[0],
        "pageCount": len(pages),
        "activePage": active + 1,
        "keys": page["keys"],
        "ids": page["ids"],
        "pages": [pg["keys"] for pg in pages],
        "skillLevels": levels,
        "specialties": specs,
        "unknownIds": unknown,
        "macroDelayMs": macro_delay_ms,
        "macroStepCount": macro_step_count,
        "signature": sig,
    }


def decode_notmeter_quickbar(data):
    decoded = _decode_notmeter_quickbar_base(data)
    id_names = {}
    for sk in (((data or {}).get("Profile") or {}).get("Skills") or []) if isinstance(data, dict) else []:
        if not isinstance(sk, dict):
            continue
        try:
            sid = int(sk.get("Id") or 0) // 10000
        except (TypeError, ValueError):
            continue
        if sid and sk.get("Name"):
            id_names[sid] = sk["Name"]
    found, names = _exported_space_slot(data, id_names)
    if decoded is None and isinstance(data, dict) and isinstance(data.get("QuickBar"), dict):
        raw = data["QuickBar"]
        source = raw.get("keys") or raw.get("Keys") or raw
        if isinstance(source, dict):
            cols = {k: [] for k in QUICKBAR_KEYS}
            for k in QUICKBAR_KEYS:
                if k in source:
                    vals = source[k] if isinstance(source[k], list) else [source[k]]
                    for v in vals[:4]:
                        if isinstance(v, dict):
                            v = v.get("Name") or v.get("name") or v.get("Id")
                        if isinstance(v, int):
                            v = id_names.get(v) or id_names.get(v // 10000)
                        cols[k].append(v if isinstance(v, str) and v else None)
            decoded = {"format": "named", "pageCount": 1, "activePage": 1, "keys": cols,
                       "ids": {k: [] for k in QUICKBAR_KEYS}, "pages": [cols], "skillLevels": {},
                       "specialties": {}, "unknownIds": [], "macroDelayMs": 10, "macroStepCount": None,
                       "signature": __import__("hashlib").sha1(json.dumps(cols, sort_keys=True).encode("utf-8")).hexdigest()[:12]}
    if decoded is not None:
        decoded["space"] = {"exported": found, "skills": names if found else [],
                            "source": "export" if found else "default"}
    return decoded


def quickbar_layout(qb, castables, lmb_basic=None):
    """Turn a decoded QuickBar page into a Rotations grid layout {keys, macroKeys, unassigned}."""
    if not qb or not isinstance(qb.get("keys"), dict):
        return None
    keys = {k: [] for k in QUICKBAR_KEYS if k != "LMB"}
    placed = set()
    def _escapes(n):
        row = castables.get(n)
        if isinstance(row, dict) and row.get("desc"):
            return _is_cc_break_skill(row)
        return bool(isinstance(row, dict) and row.get("ccBreak"))
    for key in keys:
        for n in qb["keys"].get(key) or []:
            if isinstance(n, str) and _escapes(n):
                continue
            if isinstance(n, str) and n in castables and n not in placed and n != lmb_basic and len(keys[key]) < 4:
                keys[key].append(n)
                placed.add(n)
    if not placed:
        return None
    # Macro sequence is not exported by NotMeter: default to RMB's own chain (when it has
    # skills) followed by every key whose chain stacks extra skills in rows 1-3.
    macro = []
    if keys.get("RMB"):
        macro.append("RMB")
    for key in keys:
        if key != "RMB" and len(keys[key]) > 1:
            macro.append(key)
    if not macro:
        macro = [k for k in keys if keys[k] and classify_skill_usage(castables[keys[k][0]])[0] == "macro"][:3]
    if not macro:
        macro = [k for k in keys if keys[k]][:1]
    unassigned = [n for n in castables if n not in placed and n != lmb_basic and not _escapes(n)]
    exported = ((qb.get("space") or {}).get("skills") or []) if isinstance(qb.get("space"), dict) else []
    escape_names = [n for n in castables if _escapes(n)]
    if escape_names:
        chosen = next((n for n in exported if n in escape_names), escape_names[0])
        keys[SPACE_KEY] = [chosen]
    return {"keys": keys, "macroKeys": macro, "unassigned": unassigned, "rmbIsMacro": True,
            "source": "notmeter-quickbar",
            "spaceSource": "export" if (qb.get("space") or {}).get("exported") else "default"}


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
    if prev.get("quickBar") and not snap.get("quickBar"):
        snap["quickBar"] = prev["quickBar"]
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
            prof["history"] = _append_history(history, raw_snap)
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
                    first_sync, snap_count, path, crafted_slots=None, val_ctx=None):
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
    _cls_v = (bench or {}).get("className") or snap.get("className") or "templar"
    if val_ctx is None:
        val_ctx = build_snapshot_valuation_context(snap, goals, _cls_v)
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
        "statPriorities": stat_priorities(bench, goals, val_ctx=val_ctx),
        "engineSummary": {
            "targetName": val_ctx.get("targetName"),
            "baseDps": val_ctx.get("baseDps"),
            "baseEhp": val_ctx.get("baseEhp"),
            "critAtCap": bool(val_ctx.get("critAtCap") and not val_ctx.get("isPvP")),
            "critFor50Pct": val_ctx.get("critFor50Pct"),
        } if val_ctx else None,
        "ladder": BENCH["acquisition"]["dragonLordLadder"],
        "dungeonEntryCp": BENCH.get("dungeonEntryCp"),
        "profileFile": path.name,
        "savedAt": snap["savedAt"],
        "craftedSlots": list(crafted_slots or []),
    }, val_ctx=val_ctx)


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
    "브롤러": "Brawler", "Brawler": "Brawler", "Fighter": "Brawler",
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
        "quickBar": decode_notmeter_quickbar(data),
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
    for k in ("combatPower", "itemLevel", "daevanion", "savedAt", "notmeterCreatedAt", "sheet", "boards", "quickBar"):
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
        if body.get("localOnly"):
            bench, bench_note = local_benchmark(snap.get("className"))
        else:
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
        prof["history"] = _append_history(history, raw_snap)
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


def _goal_roll_names(bench, group, goals, val_ctx=None):
    return stone_targets(bench, group, goals, val_ctx=val_ctx)


def roll_comparison(g, bench, goals, val_ctx=None):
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
    targets = _goal_roll_names(bench, group, goals, val_ctx=val_ctx) if group else []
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

    if not _goals_allow_cc(goals):
        _roll_cls = (bench or {}).get("className")
        for r in current:
            nm = r.get("name") or ""
            if r["group"] in ("Soul line", "Stone", "Arcana skill") and _cc_dead_effect(nm, _roll_cls):
                r["ok"] = False
                r["weak"] = True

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
    crit_cap = bool(val_ctx and val_ctx.get("critAtCap") and not val_ctx.get("isPvP"))
    crit_note = None
    if crit_cap and any("critical hit" in (r.get("name") or "").lower() for r in current if r.get("group") == "Stone"):
        crit_note = "Critical Hit is at the 50%% boss cap — swap to %s" % (targets[0] if targets else "Double Chance")
    return {"slot": slot, "slotLabel": g.get("slotLabel"), "item": g.get("name"),
            "enchant": g.get("enchant"), "current": current, "optimal": optimal, "pursue": pursue,
            "critAtCap": crit_cap, "critCapNote": crit_note,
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
             "PvP Attack", "PvP Accuracy", "PvP Critical Hit", "PvP Damage Boost", "Status Effect Chance", "Double Chance", "Perfect", "Perfect Chance", "Penetration", "Back Attack Damage Boost", "Attack Increase"}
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
        "Sorcerer": (1.2, 0.75), "Spiritmaster": (1.12, 0.85), "Cleric": (0.85, 1.1), "Chanter": (0.95, 1.05), "Brawler": (1.15, 0.85)}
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
    f = _factors_base(goals, cls)
    f["cc"] = 1.0 if _goals_allow_cc(goals) else 0.0
    return f


def _factors_base(goals, cls):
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


def node_value(node, board, f, skills, bench_sk, cls, val_ctx=None):
    if node.get("start"):
        return 0.0
    total = 0.0
    skill_node = board in SKILL_BOARDS and node.get("grade") in ("Rare", "Legend")
    allow_cc = bool(f.get("cc", 1.0))
    for e in node.get("effects") or []:
        name = e.get("name") or ""
        if not allow_cc and _cc_dead_effect(name, cls):
            continue
        side, tag = stat_side_tag(name)
        if val_ctx is not None:
            se = _get_sim_engine()
            val_num = e.get("value")
            if val_num is None:
                val_num = 1.0
            try:
                val_num = float(val_num)
            except (TypeError, ValueError):
                val_num = 1.0
            if skill_node or side is None:
                sc = se.score_skill_level_delta(val_ctx, name, max(1.0, val_num), f["off"], f["def"], allow_cc=allow_cc)
                if sc is not None:
                    total += sc
                    continue
                # Unequipped or passive skill tile fallback (discounted vs equipped sim-scored skills)
                info = skills.get(name) or {}
                if info.get("category") == "Passive" and info.get("equipped", True):
                    total += (1.8 if node.get("grade") == "Legend" else 1.2) * (0.55 * f["off"] + 0.45 * f["def"])
                else:
                    total += 0.25 * (0.5 * f["off"] + 0.5 * f["def"])
                continue
            sc = se.score_stat_delta(val_ctx, name, val_num, bool(e.get("percent")), f["off"], f["def"], allow_cc=allow_cc)
            total += sc
            continue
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


def _cc_dead_effect(name, cls=None):
    if _is_cc_stat(name):
        return True
    if cls and name:
        ck = _norm_class_key(cls)
        return _cc_class_skill_disabled(ck, name)
    return False


@_cc_functools.lru_cache(maxsize=4096)
def _cc_class_skill_disabled(ck, name):
    for sk in (SKILLS_DB.get("classes") or {}).get(ck) or []:
        if sk.get("name") == name:
            if _is_cc_break_skill(sk):
                return False
            return _is_cc_only_skill(sk)
    return False


def _cc_board_ratio(snap, bench, goals, board):
    """Share of remaining Daevanion value that still works against the selected targets."""
    if _goals_allow_cc(goals):
        return 1.0
    nodes = (snap.get("boards") or {}).get(board) or []
    if not nodes:
        return 1.0
    cls = (bench or {}).get("className") or snap.get("className") or ""
    f = factors(goals, cls)
    full = dict(f, cc=1.0)
    skills = {x.get("name"): x for x in snap.get("skills") or [] if x.get("name")}
    bench_sk = dict((bench or {}).get("activeSkills") or {})
    bench_sk.update((bench or {}).get("passiveSkills") or {})
    before = after = 0.0
    for n in nodes:
        if not isinstance(n, dict) or n.get("open") or n.get("start"):
            continue
        v = node_value(n, board, full, skills, bench_sk, cls)
        v2 = node_value(n, board, f, skills, bench_sk, cls)
        before += v
        after += v2
    if before <= 0:
        # A board made entirely of already-open nodes: check all nodes for a fully useless board.
        all_full = sum(node_value(n, board, full, skills, bench_sk, cls) for n in nodes if isinstance(n, dict))
        all_now = sum(node_value(n, board, f, skills, bench_sk, cls) for n in nodes if isinstance(n, dict))
        return all_now / all_full if all_full > 0 else 1.0
    return after / before


def optimize_layout(board_name, nodes, goals, cls, skills, bench_sk, val_ctx=None):
    """Stat- and sim-optimized connected Daevanion layout for the points already spent on this board."""
    if not nodes or not any(n.get("start") for n in nodes):
        return None
    bd = Board(board_name, nodes)
    f = factors(goals, cls)
    vals = [node_value(n, board_name, f, skills, bench_sk, cls, val_ctx=val_ctx) for n in bd.nodes]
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
        "scoringEngine": "sim_engine" if val_ctx is not None else "legacy",
        "critAtCap": bool(val_ctx and val_ctx.get("critAtCap")),
        "notes": (["Critical Hit is at the 50% boss cap (" + str(int(val_ctx.get("critFor50Pct") or 0)) + ") — Crit Hit tiles scored 0."] if (val_ctx and val_ctx.get("critAtCap")) else []),
    }


def goal_multiplier_daev(name, goals):
    return goal_multiplier(DAEV_W.get(name, (1, 1, 1, 1)), goals)


def build_snapshot_valuation_context(snap, goals, cls_name=""):
    """Reusable sim_engine valuation context for Daevanion (and future Gear/Skills/Roadmap tabs)."""
    try:
        se = _get_sim_engine()
        ck = _norm_class_key(cls_name or (snap or {}).get("className") or "templar")
        bosses = _sim_load_boss_library()
        is_pvp = ("pvp" in (goals or [])) and ("pve" not in (goals or []))
        target = bosses.get("pvp_duel" if is_pvp else "cradle_hard") or next(iter(bosses.values()))
        cs = character_combat_stats(snap) if snap else neutral_combat_stats()
        sim_stats, _ = _combat_stats_to_sim(cs)
        # Build loadout from snapshot skills (fallback to meta loadout if missing)
        fp_equiv = "pvp" if is_pvp else "single_target"
        loadout = {"Active": {}, "Passive": {}, "Dp": {}}
        for s in (snap or {}).get("skills") or []:
            cat = s.get("category")
            learned_passive = cat == "Passive" and int(s.get("level") or 0) > 0
            if cat in loadout and (s.get("equipped", True) or learned_passive) and s.get("name"):
                loadout[cat][s["name"]] = int(s.get("level") or 10)
        if not loadout["Active"]:
            loadout = build_meta_loadout(ck, goals=goals, fight_profile_id=fp_equiv)
        skill_map_s, _ = _class_skill_map(ck)
        qb = (snap or {}).get("quickBar") or {}
        qb_specs = qb.get("specialties") if isinstance(qb, dict) else None
        specs = {}
        for n, lv in loadout["Active"].items():
            sk = skill_map_s.get(n)
            if not sk or not sk.get("specialties"):
                continue
            pick = sanitize_specialties(sk, lv, qb_specs.get(n)) if isinstance(qb_specs, dict) and n in qb_specs else None
            specs[n] = pick if pick is not None else default_specialties(sk, lv, fp_equiv, goals)
        lay = None
        if qb:
            cq = {n: {"tags": skill_map_s[n].get("tags") or [], "cooldown": skill_map_s[n].get("cooldown"),
                      "damageBase": skill_map_s[n].get("damageBase"), "category": skill_map_s[n].get("category"),
                      "desc": skill_map_s[n].get("desc") or "", "ccBreak": _is_cc_break_skill(skill_map_s[n]),
                      "triggeredBy": skill_map_s[n].get("triggeredBy") or [], "triggers": skill_map_s[n].get("triggers") or [],
                      "buffs": skill_map_s[n].get("buffs") or [], "debuffs": skill_map_s[n].get("debuffs") or []}
                  for cat in ("Active", "Dp") for n in loadout[cat] if n in skill_map_s}
            lay = quickbar_layout(qb, cq, CLASS_LMB_BASIC.get(ck))
        bspec = _app_build(ck, loadout, specs, lay, sim_stats, snap, cs)
        tdoc = _sim_load_tunables_doc()
        t_ov = {k: v["value"] for k, v in (tdoc.get("tunables") or {}).items()}
        sc = _app_scenario({"goals": list(goals or [])}, target, duration_sec=40.0, hold_lmb_rmb=True, macro_delay_ms=10, use_space_cc_break=True, tunable_overrides=t_ov)
        return se.build_valuation_context(bspec, target, sc, SKILLS_DB, n_iters=5)
    except Exception:
        return None


def daevanion_compare(snap, bench, goals, val_ctx=None):
    davg = (bench or {}).get("daevanionAvgNodes") or {}
    boards = snap.get("boards") or {}
    rows = []
    cls_name = (bench or {}).get("className") or snap.get("className") or ""
    skill_map = {s.get("name"): s for s in snap.get("skills") or [] if s.get("name")}
    bench_sk = dict((bench or {}).get("activeSkills") or {})
    bench_sk.update((bench or {}).get("passiveSkills") or {})
    if val_ctx is None and boards:
        val_ctx = build_snapshot_valuation_context(snap, goals, cls_name)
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
            _cc_ratio = _cc_board_ratio(snap, bench, goals, b["name"])
            if _cc_ratio < 1:
                rows[-1]["score"] = round(rows[-1]["score"] * _cc_ratio, 2)
            try:
                opt = optimize_layout(b["name"], nodes, goals, cls_name, skill_map, bench_sk, val_ctx=val_ctx)
            except Exception:
                opt = None
            if opt:
                acts = opt.pop("nodeActions")
                rows[-1]["nodes"] = [dict(n, action=a["action"], cost=a["cost"]) for n, a in zip(nodes, acts)]
                opt["className"] = cls_name or "your class"
                opt["goalLabel"] = " + ".join(GOAL_LABEL[g] for g in goals if g in GOAL_LABEL) or "balanced"
                rows[-1]["optimizer"] = opt
    ranked = sorted([r for r in rows if r["gapToTopAvg"] > 0], key=lambda r: (-r["score"], r["name"]))
    first = next((r["name"] for r in ranked if r["score"] > 0 or _goals_allow_cc(goals)), None)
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


def add_presentation(result, val_ctx=None):
    snap = result["snapshot"]
    bench = result.get("benchmark")
    goals = result.get("goals") or []
    if val_ctx is None:
        _cls_p = (bench or {}).get("className") or snap.get("className") or "templar"
        val_ctx = build_snapshot_valuation_context(snap, goals, _cls_p)
    comps = {}
    for g in snap.get("gear") or []:
        if g.get("detailLoaded") or g.get("stones") or g.get("subStats"):
            comps[g["slot"]] = roll_comparison(g, bench, goals, val_ctx=val_ctx)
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
        if b and not _goals_allow_cc(goals):
            b = _cc_filter_gear_target(b)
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
    result["daevCompare"] = daevanion_compare(snap, bench, goals, val_ctx=val_ctx)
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
ALLOWED_UPDATE_FILES = {"aion2_minmax.py", "sim_engine.py", "specialty_fixes.py", "README.md"}
ALLOWED_UPDATE_DIRS = ("ui/", "data/")
MAX_UPDATE_BYTES = 200 * 1024 * 1024
LISTEN_PORT = None
HTTPD = None



# --------------------------------------------------------------------------
# Season 2 Skill Database, Combat-Timeline Rotation Simulator & Theorycraft
# --------------------------------------------------------------------------
SKILLS_DB_FILE = RES_DIR / "data" / "skills_db.json"
if SKILLS_DB_FILE.exists():
    with open(SKILLS_DB_FILE, "r", encoding="utf-8") as _sf:
        SKILLS_DB = json.load(_sf)
else:
    SKILLS_DB = {"version": "missing", "simulatorConstants": {}, "classes": {}}



def _normalize_skills_db(db):
    """Clean the Season 2 skill DB once at load:
    - drop duplicate skill names (keep the real entry, drop placeholder copies whose text is unresolved),
    - drop 'Equip Weapon' passive entries (not real combat skills),
    - fix internal client ids used as names,
    - fill buff/debuff effects that the client text describes but the structured fields missed."""
    def placeholder(sk):
        d = sk.get("desc") or ""
        return ("—" in d) or ("@{" in d) or ("{se_" in d) or ("by %" in d)

    def score(sk):
        return (0 if placeholder(sk) else 1, len(sk.get("specialties") or []), float(sk.get("damageBase") or 0) > 0, int(sk.get("learnLevel") or 0))

    for ck, arr in (db.get("classes") or {}).items():
        best = {}
        for sk in arr:
            n = sk.get("name")
            if n not in best or score(sk) > score(best[n]):
                best[n] = sk
        out = []
        for sk in arr:
            n = sk.get("name") or ""
            if best.get(n) is not sk:
                continue
            if sk.get("category") == "Passive" and ("Equip" in n and "Weapon" in n or n.endswith("Weapon Equip")):
                continue
            if n == "Hunters Resolve_active":
                sk["name"] = "Hunter's Resolve (Active)"
            out.append(sk)
        for sk in out:
            _fill_effects_from_desc(sk)
        for sk in out:
            # Elemental Fusion's stored +100% damage buff is not in its client text (it is the
            # Four Elements spender); drop it so it does not double all damage for 8s.
            if sk.get("name") == "Elemental Fusion":
                sk["buffs"] = [b for b in sk.get("buffs") or [] if not (b.get("stat") == "dmg_pct" and float(b.get("valuePct") or 0) >= 100)]
        db["classes"][ck] = out
    return db


_EFFECT_PATTERNS = [
    # (regex, stat, kind)
    (r"PvE Damage Boost by\s*\+?\s*(\d+(?:\.\d+)?)\s*%", "dmg_pct", "buff"),
    (r"(?<!Critical )Damage Boost by\s*\+?\s*(\d+(?:\.\d+)?)\s*%", "dmg_pct", "buff"),
    (r"(?:caster's|your)\s+Attack by\s*\+?\s*(\d+(?:\.\d+)?)\s*%", "attack_pct", "buff"),
    (r"Critical Damage Boost by\s*\+?\s*(\d+(?:\.\d+)?)\s*%", "critdmg_pct", "buff"),
    (r"Combat Speed by\s*\+?\s*(\d+(?:\.\d+)?)\s*%", "speed_pct", "buff"),
    (r"increases damage taken from the caster by\s*(\d+(?:\.\d+)?)\s*%", "dmg_taken_up_pct", "debuff"),
    (r"Increases damage taken from the caster by\s*(\d+(?:\.\d+)?)\s*%", "dmg_taken_up_pct", "debuff"),
    (r"(?<!enemy )PvE Damage Tolerance by\s*\+?\s*(\d+(?:\.\d+)?)\s*%", "dmg_reduction_pct", "buff"),
    (r"Reduces enemy PvE Damage Tolerance by\s*(\d+(?:\.\d+)?)\s*%", "dmg_taken_up_pct", "debuff"),
    (r"Reduces enemy PvE Damage Boost by\s*(\d+(?:\.\d+)?)\s*%", "def_down_pct", "debuff"),
]


def _desc_duration(desc, default=10.0):
    m = re.search(r"for\s+(\d+(?:\.\d+)?)\s*s", desc or "")
    if m:
        return float(m.group(1))
    return default


def _fill_effects_from_desc(sk):
    if sk.get("category") == "Passive":
        return
    desc = sk.get("desc") or ""
    if not desc or "—" in desc:
        # unresolved numbers: still record a duration-only marker for named self buffs? skip
        pass
    buffs = sk.setdefault("buffs", [])
    debuffs = sk.setdefault("debuffs", [])
    have = {b.get("stat") for b in buffs} | {d.get("stat") for d in debuffs}
    dur = _desc_duration(desc)
    if "Spirit's Combat Speed" in desc or "Spirit's PvE" in desc:
        return
    for pat, stat, kind in _EFFECT_PATTERNS:
        if stat in have:
            continue
        m = re.search(pat, desc)
        if not m:
            continue
        # enemy-targeting reductions are debuffs; skip self "Damage Boost" match if it is an enemy reduction
        if kind == "buff" and stat == "dmg_pct" and re.search(r"Reduces enemy PvE Damage Boost", desc) and not re.search(r"(Increases|\+)[^.]{0,40}Damage Boost", desc):
            continue
        entry = {"stat": stat, "valuePct": float(m.group(1)), "duration": dur, "target": "self" if kind == "buff" else "enemy", "fromDesc": True}
        (buffs if kind == "buff" else debuffs).append(entry)
        have.add(stat)
    # Critical Hit rating buffs (e.g. Bow of Blessing +200, Marking Shot Precision +300): 10 rating = 1%
    if "crit_pct" not in have:
        m = re.search(r"Critical Hit by\s*\+?\s*(\d+)", desc)
        if m and "Resist" not in desc[max(0, m.start() - 20):m.start()]:
            buffs.append({"stat": "crit_pct", "valuePct": float(m.group(1)) / 10.0, "duration": dur, "target": "self", "fromDesc": True})
            have.add("crit_pct")
    if re.search(r"Damage Boost and PvE Damage Tolerance by\s*(\d+(?:\.\d+)?)\s*%", desc) and "dmg_pct" not in have:
        v = float(re.search(r"Damage Boost and PvE Damage Tolerance by\s*(\d+(?:\.\d+)?)\s*%", desc).group(1))
        buffs.append({"stat": "dmg_pct", "valuePct": v, "duration": dur, "target": "self", "fromDesc": True})
    # named self-buffs with unresolved values still count as an active buff window
    if not buffs and re.search(r"(grants|Increases)[^.]{0,60}(Furor|Fury|Warding|Executor)", desc) and "—" in desc:
        buffs.append({"stat": "dmg_pct", "valuePct": 10.0, "duration": dur, "target": "self", "fromDesc": True, "estimated": True})


_normalize_skills_db(SKILLS_DB)

FIGHT_PROFILES = {
    "single_target": {
        "id": "single_target",
        "ccImmune": True,
        "label": "Single-Target Boss",
        "duration": 60.0,
        "targets": 1,
        "weights": {"dps": 1.0, "burst": 0.35, "surv": 0.2, "cc": 0.1, "enmity": 0.15},
    },
    "aoe": {
        "id": "aoe",
        "ccImmune": False,
        "label": "AoE / Cleave (4 Targets)",
        "duration": 60.0,
        "targets": 4,
        "weights": {"dps": 1.0, "burst": 0.3, "surv": 0.25, "cc": 0.2, "enmity": 0.15},
    },
    "burst": {
        "id": "burst",
        "ccImmune": True,
        "label": "15s Burst Window",
        "duration": 15.0,
        "targets": 1,
        "weights": {"dps": 0.4, "burst": 1.0, "surv": 0.1, "cc": 0.1, "enmity": 0.1},
    },
    "tank": {
        "id": "tank",
        "ccImmune": True,
        "label": "Tank / Enmity & Survival",
        "duration": 60.0,
        "targets": 2,
        "weights": {"dps": 0.45, "burst": 0.2, "surv": 1.0, "cc": 0.35, "enmity": 0.85},
    },
    "pvp": {
        "id": "pvp",
        "ccImmune": False,
        "label": "PvP Control & Survival",
        "duration": 30.0,
        "targets": 1,
        "weights": {"dps": 0.5, "burst": 0.85, "surv": 0.9, "cc": 1.0, "enmity": 0.0},
    },
}


def _norm_class_key(cls_name):
    k = re.sub(r"[^a-z]", "", str(cls_name or "").lower())
    if k in ("elementalist", "spiritmaster"):
        return "spiritmaster"
    if k in ("brawler", "fighter", "fighterclass"):
        return "brawler"
    if k in SKILLS_DB.get("classes", {}):
        return k
    return "templar"


def _class_skill_map(class_key):
    ck = _norm_class_key(class_key)
    arr = SKILLS_DB.get("classes", {}).get(ck) or []
    return {s["name"]: s for s in arr}, arr


def specialty_slot_count(level):
    """Active-skill Specialty equip slots: 1 at skill Lv. 8, 2 at Lv. 12, 3 at Lv. 20 (max 3 of 5 options)."""
    lv = int(level or 0)
    if lv >= 20:
        return 3
    if lv >= 12:
        return 2
    if lv >= 8:
        return 1
    return 0


def specialty_option_unlocked(sp, level):
    return int(sp.get("level") or 0) <= int(level or 0)


SKILL_PATHS = ("offensive", "balanced", "defensive")


def resolve_skill_path(explicit=None, prof=None, goals=None):
    """Resolve offensive | balanced | defensive from explicit choice, saved profile, or Build Goals."""
    if explicit in SKILL_PATHS:
        return explicit
    saved = ((prof or {}).get("overrides") or {}).get("skillPath")
    if saved in SKILL_PATHS:
        return saved
    g = set(goals or [])
    if "tank" in g and "dps" not in g:
        return "defensive"
    if "dps" in g and "tank" not in g:
        return "offensive"
    return "balanced"


def _classify_spec_text(sp):
    """Normalize Specialty effect type and numeric values from both structured effect and text.
    Fixes skills_db misclassifications (e.g. Damage Tolerance tagged as dmg_pct, Ignores Block tagged as defensive)."""
    eff = sp.get("effect") or {}
    et = eff.get("type") or "utility"
    val = float(eff.get("value") or 0.0)
    txt = sp.get("text") or ""
    low = txt.lower()

    is_tol = "damage tolerance" in low
    is_tol_debuff = is_tol and ("reduction" in low or low.startswith("-") or "- " in low)
    is_tol_buff = is_tol and not is_tol_debuff
    is_ignore_block = "ignores block" in low or "ignore block" in low
    is_target_def_down = ("target" in low and "defense" in low and ("-" in low or "reduc" in low))
    is_anti_shield = ("breaks protective shield" in low or "removes protective shield" in low)

    out = {
        "kind": "utility",
        "dmgPct": 0.0,
        "critPct": 0.0,
        "cdRedSec": 0.0,
        "cdRedPct": 0.0,
        "extraUse": 0,
        "mpFree": False,
        "mpCostMult": 1.0,
        "mpRestore": 0,
        "aoe": False,
        "durMult": 1.0,
        "flatDurSec": 0.0,
        "resetOnKill": False,
        "cc": False,
        "tolPvePct": 0.0,
        "tolPvpPct": 0.0,
        "defPct": 0.0,
        "blockFlat": 0.0,
        "evasionFlat": 0.0,
        "shieldHpPct": 0.0,
        "healHpPct": 0.0,
        "absorbHpPct": 0.0,
        "resistPct": 0.0,
        "crossCdRed": [],
        "crossTrigger": [],
        "crossReset": [],
        "crossAmp": [],
    }

    if is_tol_buff:
        out["kind"] = "defensive"
        m_pve = re.search(r"\+?(\d+(?:\.\d+)?)%\s*pve damage tolerance", low)
        m_pvp = re.search(r"\+?(\d+(?:\.\d+)?)%\s*pvp damage tolerance", low)
        out["tolPvePct"] = float(m_pve.group(1)) if m_pve else (val or 10.0)
        out["tolPvpPct"] = float(m_pvp.group(1)) if m_pvp else out["tolPvePct"] * 0.5
        return out

    if is_tol_debuff:
        out["kind"] = "offensive"
        m_pve = re.search(r"(\d+(?:\.\d+)?)%\s*pve damage tolerance", low)
        out["dmgPct"] = (float(m_pve.group(1)) if m_pve else (val or 10.0)) * 0.6
        return out

    if is_ignore_block or is_target_def_down or is_anti_shield:
        out["kind"] = "offensive"
        if is_ignore_block:
            out["dmgPct"] += 5.0
        if "multi-hit" in low:
            out["dmgPct"] += 12.0
        if "damage over time interval" in low:
            out["dmgPct"] += 18.0
        if is_target_def_down:
            m_d = re.search(r"(\d+)%", low)
            out["dmgPct"] += (float(m_d.group(1)) if m_d else 15.0) * 0.55
        if is_anti_shield:
            out["dmgPct"] += 4.0
        return out

    if et == "dmg_pct":
        out["kind"] = "offensive"
        if "attack and defense" in low:
            out["kind"] = "hybrid"
            out["dmgPct"] = val * 0.8
            out["defPct"] = val
        else:
            out["dmgPct"] = val
    elif et == "crit_pct":
        out["kind"] = "offensive"
        out["critPct"] = val
    elif et == "cd_reduction":
        out["kind"] = "offensive"
        out["cdRedSec"] = val
    elif et == "cd_reduction_pct":
        out["kind"] = "offensive"
        out["cdRedPct"] = val
    elif et == "extra_use":
        out["kind"] = "offensive"
        out["extraUse"] = int(max(1, val))
        if "heal" in low:
            out["kind"] = "defensive"
            out["healHpPct"] = 6.0
    elif et == "mp_free":
        out["kind"] = "mp"
        out["mpFree"] = True
    elif et == "mp_restore":
        out["kind"] = "mp"
        out["mpRestore"] = int(val)
        if "removes mp cost" in low:
            out["mpFree"] = True
    elif et == "shield_pct":
        out["kind"] = "defensive"
        out["shieldHpPct"] = val or 10.0
    elif et == "heal_or_sustain":
        out["kind"] = "defensive"
        m_abs = re.search(r"absorbs?\s+(\d+(?:\.\d+)?)%\s*hp", low)
        m_rst = re.search(r"restores?\s+(\d+(?:\.\d+)?)%\s*hp", low)
        m_hb = re.search(r"\+?(\d+(?:\.\d+)?)%\s*(?:hp restored|heal boost|amount healed)", low)
        if m_abs:
            out["absorbHpPct"] = float(m_abs.group(1))
        elif m_rst:
            out["healHpPct"] = float(m_rst.group(1))
        elif m_hb:
            out["healHpPct"] = float(m_hb.group(1)) * 0.5
        else:
            out["healHpPct"] = max(2.0, val)
    elif et == "defensive":
        out["kind"] = "defensive"
        m_def = re.search(r"\+?(\d+(?:\.\d+)?)%\s*defense", low)
        m_blk = re.search(r"\+?(\d+)\s*block", low)
        m_eva = re.search(r"\+?(\d+)\s*evasion", low)
        if m_def:
            out["defPct"] = float(m_def.group(1))
        if m_blk:
            out["blockFlat"] = float(m_blk.group(1))
        if m_eva:
            out["evasionFlat"] = float(m_eva.group(1))
        if not (m_def or m_blk or m_eva):
            out["defPct"] = 6.0
    elif et == "cc":
        out["kind"] = "cc"
        out["cc"] = True
    elif et == "aoe_or_range":
        out["aoe"] = True
        if "absorbs" in low and "hp" in low:
            out["kind"] = "hybrid"
            m_abs = re.search(r"absorbs?\s+(\d+(?:\.\d+)?)%\s*hp", low)
            out["absorbHpPct"] = float(m_abs.group(1)) if m_abs else 1.5
        else:
            out["kind"] = "offensive"
    elif et == "duration_up":
        m_fd = re.search(r"\+(\d+(?:\.\d+)?)s\b", txt)
        if m_fd:
            out["flatDurSec"] += float(m_fd.group(1))
        else:
            out["durMult"] = 1.2
        if any(w in low for w in ("heal", "shield", "protect", "armor", "defense", "barrier")):
            out["kind"] = "defensive"
        else:
            out["kind"] = "utility"
    elif et in ("reset_self", "reset_skill"):
        out["kind"] = "offensive"
        if re.search(r"\b(defeating an enemy|on kill|kill assist)\b", low):
            out["resetOnKill"] = True

    m_mp = re.search(r"-(\d+)% MP consumed", txt)
    if m_mp:
        out["mpCostMult"] *= max(0.0, 1.0 - int(m_mp.group(1)) / 100.0)
    if "removes mp cost" in low:
        out["mpFree"] = True
    m_rst_mp = re.search(r"[Rr]estores (\d+) MP", txt)
    if m_rst_mp and et != "mp_restore":
        out["mpRestore"] += int(m_rst_mp.group(1))
    m_mpr = re.search(r"\+(\d+)% MP restored", txt)
    if m_mpr:
        out["mpRestore"] += int(round(100 * int(m_mpr.group(1)) / 100.0))
    # Cross-skill cooldown reduction: "-1s [Warding Strike] cooldown on hit", "-7s [Bolt] cooldown on landing [Discharge]", "-20s [Frost] cooldown on use"
    for m_xcd in re.finditer(r"-(\d+(?:\.\d+)?)s\s+\[([^\]]+)\]\s+cooldown", txt, re.I):
        out["crossCdRed"].append((m_xcd.group(2).strip(), float(m_xcd.group(1))))
        if out["kind"] == "utility":
            out["kind"] = "hybrid"
    # Cross-skill proc trigger: "50% chance to trigger [Debilitating Smash] on hit"
    for m_xtr in re.finditer(r"(\d+)%\s+chance to trigger\s+\[([^\]]+)\]", txt, re.I):
        out["crossTrigger"].append((m_xtr.group(2).strip(), float(m_xtr.group(1)) / 100.0))
        if out["kind"] == "utility":
            out["kind"] = "offensive"
    # Cross-skill resets: "Reset [Jointstrike: Curse] and [Jointstrike: Corrode] cooldown"
    m_xrs = re.search(r"[Rr]esets?\s+\[([^\]]+)\](?:\s+and\s+\[([^\]]+)\])?\s+cooldown", txt)
    if m_xrs:
        for grp in (m_xrs.group(1), m_xrs.group(2)):
            if grp:
                out["crossReset"].append(grp.strip())
        if out["kind"] == "utility":
            out["kind"] = "offensive"
    # Cross-skill x1.5 amplification: "x1.5 [Ironclad Defense] effect"
    for m_xamp in re.finditer(r"(?:x1\.5|multiplies)\s+\[([^\]]+)\]", txt, re.I):
        out["crossAmp"].append(m_xamp.group(1).strip())
        if out["kind"] == "utility":
            out["kind"] = "hybrid"
    # Extra activation / chain trigger chance
    if re.search(r"activates?\s+\[[^\]]+\]\s+1\s+extra\s+time", low):
        out["dmgPct"] += 18.0
        out["kind"] = "offensive"
    m_ch_tr = re.search(r"\+(\d+)%\s+\[[^\]]+\]\s+chain skill trigger chance", low)
    if m_ch_tr:
        out["dmgPct"] += float(m_ch_tr.group(1)) * 0.45
        out["kind"] = "offensive"

    m_cd = re.search(r"-(\d+(?:\.\d+)?)s (?:\[[^\]]+\] )?cooldown(?! on)", txt)
    if m_cd and et != "cd_reduction" and "[" not in txt.split("cooldown")[0][-30:]:
        out["cdRedSec"] += float(m_cd.group(1))
    if "removes" in low and "cooldown" in low and "debuff" not in low:
        out["cdRedPct"] = max(out["cdRedPct"], 50.0)
    m_cdp = re.search(r"-(\d+)% (?:\[[^\]]+\] )?cooldown", txt)
    if m_cdp:
        out["cdRedPct"] = max(out["cdRedPct"], float(m_cdp.group(1)))
    if "multi-hit" in low and et != "dmg_pct":
        out["dmgPct"] += 12.0
        if out["kind"] == "utility":
            out["kind"] = "offensive"
    if "critical hit" in low and "resist" not in low and et != "crit_pct":
        m_cr = re.search(r"(\d+)%", txt)
        out["critPct"] += float(m_cr.group(1)) if m_cr else 25.0
        if out["kind"] == "utility":
            out["kind"] = "offensive"
    if ("extra damage" in low or "more damage" in low) and et != "dmg_pct":
        m_dm = re.search(r"(\d+)%", txt)
        out["dmgPct"] += (min(30, int(m_dm.group(1))) if m_dm else 10) * 0.6
        if out["kind"] == "utility":
            out["kind"] = "offensive"
    if "damage over time" in low and et != "dmg_pct":
        out["dmgPct"] += 15.0
        if out["kind"] == "utility":
            out["kind"] = "offensive"
    if et == "utility":
        m_eva2 = re.search(r"\+(\d+)\s*evasion", low)
        m_res2 = re.search(r"\+(\d+)%\s*(?:status effect|ailment|mental)[\w\s-]*resist", low)
        m_cr_res = re.search(r"\+(\d+)\s*critical hit resist", low)
        if m_eva2:
            out["evasionFlat"] += float(m_eva2.group(1))
            out["kind"] = "defensive"
        if m_res2:
            out["resistPct"] += float(m_res2.group(1))
            out["kind"] = "defensive"
        if m_cr_res:
            out["resistPct"] += float(m_cr_res.group(1)) / 20.0
            out["kind"] = "defensive"
        if "protection armor" in low and "1.5" in low:
            out["defPct"] += 15.0
            out["kind"] = "defensive"
    return out


def _spec_score(sp, fight_profile_id="single_target", goals=None, skill_path=None, mp_bottleneck=False, _legacy_cc=False):
    """Heuristic value of one Specialty option for a fight profile, Build Goals, and Skill Path.
    MP regen / cost reduction is low priority unless mp_bottleneck is True."""
    cl = _classify_spec_text(sp)
    goals = set(goals or [])
    path = skill_path if skill_path in SKILL_PATHS else resolve_skill_path(None, None, goals)
    w_off = {"offensive": 1.35, "balanced": 1.0, "defensive": 0.45}[path]
    w_def = {"offensive": 0.25, "balanced": 0.95, "defensive": 1.65}[path]
    if "dps" in goals:
        w_off += 0.15
    if "tank" in goals or fight_profile_id == "tank":
        w_def += 0.25

    off_s = (
        cl["dmgPct"] * 0.22
        + cl["critPct"] * 0.14
        + cl["cdRedSec"] * 1.4
        + cl["cdRedPct"] * 0.12
        + cl["extraUse"] * 5.0
        + (4.5 if cl["aoe"] and fight_profile_id == "aoe" else (1.5 if cl["aoe"] else 0.0))
    )
    def_s = (
        cl["tolPvePct"] * (0.12 if fight_profile_id != "pvp" else 0.0)
        + cl["tolPvpPct"] * (0.25 if fight_profile_id == "pvp" else 0.04)
        + cl["defPct"] * 0.45
        + cl["shieldHpPct"] * 0.7
        + cl["healHpPct"] * 0.55
        + cl["absorbHpPct"] * 0.85
        + cl["blockFlat"] * 0.025
        + cl["evasionFlat"] * 0.02
        + cl["resistPct"] * 0.22
    )
    et = (sp.get("effect") or {}).get("type")
    if cl.get("resetOnKill"):
        off_s += 4.5 if fight_profile_id == "aoe" else 0.2
    elif et in ("reset_self", "reset_skill") or cl["crossReset"]:
        off_s += 5.0
    if cl["crossCdRed"]:
        off_s += 4.2
        def_s += 4.2
    if cl["crossTrigger"]:
        off_s += 4.5
    if cl["crossAmp"]:
        off_s += 3.0
        def_s += 3.0
    if cl["mpFree"] or cl["mpRestore"] > 0 or cl["mpCostMult"] < 1.0:
        # MP regen is low priority by default because holding LMB auto-attack sustains MP
        off_s += 3.5 if mp_bottleneck else 0.15
    if cl["durMult"] > 1.0:
        if cl["kind"] == "defensive":
            def_s += 3.5
        else:
            off_s += 2.5
    if not _legacy_cc and (FIGHT_PROFILES.get(fight_profile_id) or {}).get("ccImmune") and _spec_option_dead_vs_cc_immune(sp):
        return 0.0
    if not _legacy_cc and (FIGHT_PROFILES.get(fight_profile_id) or {}).get("ccImmune"):
        cc_s = 0.0
    else:
        cc_s = 5.0 if (cl["cc"] and fight_profile_id == "pvp") else (1.8 if cl["cc"] else 0.0)
    return 1.0 + off_s * w_off + def_s * w_def + cc_s


def default_specialties(sk, level, fight_profile_id="single_target", goals=None, skill_path=None, _legacy_cc=False):
    """Best unlocked options that fit the equip slots (1-based option numbers)."""
    if (sk or {}).get("category") != "Active":
        return []
    slots = specialty_slot_count(level)
    opts = sk.get("specialties") or []
    cand = [(i + 1, sp) for i, sp in enumerate(opts) if specialty_option_unlocked(sp, level)]
    if not _legacy_cc and (FIGHT_PROFILES.get(fight_profile_id) or {}).get("ccImmune"):
        cand = [(i, sp) for i, sp in cand if not _spec_option_dead_vs_cc_immune(sp)]
    cand.sort(key=lambda x: (-_spec_score(x[1], fight_profile_id, goals, skill_path, _legacy_cc=_legacy_cc), x[0]))
    return sorted(i for i, _ in cand[:slots])


def sanitize_specialties(sk, level, picks):
    if not isinstance(picks, list):
        return None
    opts = sk.get("specialties") or []
    slots = specialty_slot_count(level)
    out = []
    for p in picks:
        try:
            i = int(p)
        except (TypeError, ValueError):
            continue
        if 1 <= i <= len(opts) and i not in out and specialty_option_unlocked(opts[i - 1], level):
            out.append(i)
    return sorted(out[:slots])


_RESOLVE_CACHE = {}
_RESOLVE_CACHE_LOCK = threading.Lock()


def _resolve_skill_at_level(sk, level, selected_specs=None, cc_immune=False):
    """Cached wrapper. Returns an independent copy so callers can scale the result in place."""
    if not isinstance(sk, dict):
        return _resolve_skill_at_level_uncached(sk, level, selected_specs, cc_immune)
    try:
        sel_key = None if selected_specs is None else tuple(selected_specs)
        key = (id(sk), sk.get("name"), int(level or 1) if str(level or 1).lstrip("-").isdigit() else str(level), sel_key, bool(cc_immune))
        hash(key)
    except Exception:
        return _resolve_skill_at_level_uncached(sk, level, selected_specs, cc_immune)
    with _RESOLVE_CACHE_LOCK:
        hit = _RESOLVE_CACHE.get(key)
    if hit is not None and hit[0] is sk:
        return dict(hit[1])
    val = _resolve_skill_at_level_uncached(sk, level, selected_specs, cc_immune)
    with _RESOLVE_CACHE_LOCK:
        if len(_RESOLVE_CACHE) > 30000:
            _RESOLVE_CACHE.clear()
        _RESOLVE_CACHE[key] = (sk, dict(val))
    return val


def _resolve_skill_at_level_uncached(sk, level, selected_specs=None, cc_immune=False):
    lv = max(1, min(40, int(level or 1)))
    consts = SKILLS_DB.get("simulatorConstants") or {}
    lv_scale = float(consts.get("levelDmgScalePerLevel", 0.04))
    dmg_mult = 1.0 + (lv - 1) * lv_scale
    cd = float(sk.get("cooldown") or 0.0)
    mp = int(sk.get("mp") or 0)
    charges = int(sk.get("charges") or 1)
    targets = int(sk.get("targets") or 1)
    crit_bonus = 0.0
    mp_restore = 0
    shield_bonus = 0.0
    cc_bonus = 0.0
    surv_bonus = 0.0
    def_spec = {
        "tolPvePct": 0.0, "tolPvpPct": 0.0, "defPct": 0.0, "blockFlat": 0.0,
        "evasionFlat": 0.0, "shieldHpPct": 0.0, "healHpPct": 0.0, "absorbHpPct": 0.0, "resistPct": 0.0,
    }
    extra_resets = list(sk.get("resets") or [])
    extra_triggers = list(sk.get("triggers") or [])
    cross_cd_red = []
    cross_triggers = []
    cross_amps = []
    unlocked_specs = []
    is_active = sk.get("category") == "Active"
    opts_all = sk.get("specialties") or []
    if is_active:
        if selected_specs is None:
            chosen = set(default_specialties(sk, lv, _legacy_cc=not cc_immune))
        else:
            chosen = set(sanitize_specialties(sk, lv, list(selected_specs)) or [])
    else:
        chosen = None  # Stigma properties switch on automatically every 5 Stigma levels
    buff_dur_mult = 1.0
    flat_dur_bonus = 0.0
    reset_on_kill = False
    mp_cost_mult_spec = 1.0

    for _oi, sp in enumerate(opts_all):
        req = int(sp.get("level") or 0)
        if req > 0 and lv >= req and (chosen is None or (_oi + 1) in chosen):
            _txt = (sp.get("text") or "")
            _low = _txt.lower()
            _immune_bonus = "incapacitated immunity" in _low
            _needs_cc = (
                "afflicted with impact-type" in _low
                or "afflicted with stun" in _low
                or "inflicted with impact-type" in _low
                or "impact-type status target" in _low
                or ("impact-type status" in _low and "damage" in _low and "resist" not in _low and "tolerance" not in _low)
            )
            _pure_cc_text = bool(re.search(r"\b(stun|knockdown|knock back|knockback|airborne|root|fear|pull|seal)\b", _low)) and not _immune_bonus and "resist" not in _low and not _needs_cc
            if _immune_bonus and not cc_immune:
                continue
            if cc_immune and _spec_option_dead_vs_cc_immune(sp):
                continue
            unlocked_specs.append(sp)
            eff = sp.get("effect") or {}
            et = eff.get("type")
            cl = _classify_spec_text(sp)
            if cl["cdRedSec"] > 0 and cd > 0:
                cd = max(1.0, cd - cl["cdRedSec"])
            if cl["cdRedPct"] > 0 and cd > 0:
                cd = max(1.0, cd * (1.0 - cl["cdRedPct"] / 100.0))
            if cl["dmgPct"] > 0:
                dmg_mult *= (1.0 + cl["dmgPct"] / 100.0)
            if cl["critPct"] > 0:
                crit_bonus += cl["critPct"]
            if cl["extraUse"] > 0:
                charges += cl["extraUse"]
            if cl["mpFree"]:
                mp = 0
            mp_cost_mult_spec *= cl["mpCostMult"]
            mp_restore += cl["mpRestore"]
            if et == "reset_skill" and eff.get("targetSkill"):
                if eff["targetSkill"] not in extra_resets:
                    extra_resets.append(eff["targetSkill"])
            for xr in cl["crossReset"]:
                if xr not in extra_resets:
                    extra_resets.append(xr)
            for tgt, sec in cl["crossCdRed"]:
                cross_cd_red.append((tgt, sec))
            for tgt, prob in cl["crossTrigger"]:
                cross_triggers.append((tgt, prob))
            for tgt in cl["crossAmp"]:
                if tgt not in cross_amps:
                    cross_amps.append(tgt)
            if cl["aoe"]:
                targets = max(targets, 4)
            if cl["durMult"] > 1.0:
                buff_dur_mult *= cl["durMult"]
            if cl.get("flatDurSec"):
                flat_dur_bonus += float(cl["flatDurSec"])
            if cl.get("resetOnKill"):
                reset_on_kill = True
            if cl["cc"] and not cc_immune:
                cc_bonus += 1.0
            for dk in def_spec:
                def_spec[dk] += cl[dk]
            shield_bonus += cl["shieldHpPct"]
            if cl["defPct"] > 0 or cl["tolPvePct"] > 0 or cl["healHpPct"] > 0 or cl["absorbHpPct"] > 0 or cl["blockFlat"] > 0 or cl["evasionFlat"] > 0 or cl["resistPct"] > 0:
                surv_bonus += 1.0
            if _immune_bonus and cc_immune and cl["dmgPct"] == 0:
                m_im = re.search(r"(\d+)%", _txt)
                if "damage" in _low or "absorb" in _low:
                    dmg_mult *= 1.0 + (int(m_im.group(1)) if m_im else 20) / 100.0 * 0.5
                else:
                    dmg_mult *= 1.04
            if _needs_cc and not cc_immune and cl["dmgPct"] == 0:
                dmg_mult *= 1.08

    mp = int(round(mp * mp_cost_mult_spec))
    base_dmg = float(sk.get("damageBase") or 0.0)
    eff_dmg = base_dmg * dmg_mult
    # Scale buff & debuff potency smoothly by skill level (Lv. 10 = 1.0x base, Lv. 20 = 1.35x)
    buff_lv_scale = 0.65 + 0.035 * min(lv, 30)
    scaled_buffs = [dict(b, valuePct=round(float(b.get("valuePct") or 0.0) * buff_lv_scale, 2)) for b in (sk.get("buffs") or [])]
    scaled_debuffs = [dict(d, valuePct=round(float(d.get("valuePct") or 0.0) * buff_lv_scale, 2)) for d in (sk.get("debuffs") or [])]
    if cc_immune and scaled_buffs:
        _desc_cc = sk.get("desc") or ""
        _bonus_cc = re.search(
            r"(?:increases damage by|deals?)\s+(\d+(?:\.\d+)?)\s*%(?:\s+more damage)?[^.;]*?"
            r"(?:afflicted|inflicted) with\s+([^.;]+)", _desc_cc, re.I)
        if _bonus_cc and _CC_TERM_RE.search(_bonus_cc.group(2)) and not re.search(r"stagger|exhaust", _bonus_cc.group(2), re.I):
            _cv = float(_bonus_cc.group(1))
            _orig = sk.get("buffs") or []
            scaled_buffs = [
                b for orig, b in zip(_orig, scaled_buffs)
                if not (orig.get("stat") == "dmg_pct" and float(orig.get("valuePct") or 0) == _cv)
            ]
    if cc_immune and _is_cc_only_skill(sk):
        eff_dmg = 0.0
        scaled_buffs = []
        scaled_debuffs = []
        mp_restore = 0
        shield_bonus = surv_bonus = cc_bonus = crit_bonus = 0.0
        def_spec = {k: 0.0 for k in def_spec}
        extra_resets, extra_triggers = [], []
        cross_cd_red, cross_triggers, cross_amps = [], [], []
    return {
        "name": sk["name"],
        "category": sk.get("category", "Active"),
        "desc": sk.get("desc") or "",
        "level": lv,
        "cooldown": cd,
        "mp": mp,
        "mpRestore": mp_restore,
        "castTime": float(sk.get("castTime") or 0.0),
        "targets": targets,
        "charges": charges,
        "damageBase": base_dmg,
        "effDmg": eff_dmg,
        "critBonus": crit_bonus,
        "stagger": int(sk.get("stagger") or 0),
        "enmity": bool(sk.get("enmity")),
        "tags": list(sk.get("tags") or []),
        "buffs": scaled_buffs,
        "debuffs": scaled_debuffs,
        "resets": extra_resets,
        "triggers": extra_triggers,
        "triggeredBy": list(sk.get("triggeredBy") or []),
        "shieldBonus": shield_bonus,
        "ccBonus": cc_bonus,
        "survBonus": surv_bonus,
        "defSpec": def_spec,
        "crossCdRed": cross_cd_red,
        "ccDisabled": bool(cc_immune and _is_cc_only_skill(sk)),
        "crossTriggers": cross_triggers,
        "crossAmps": cross_amps,
        "unlockedSpecs": unlocked_specs,
        "selectedSpecs": sorted(chosen) if chosen is not None else None,
        "buffDurMult": buff_dur_mult,
        "flatDurBonus": flat_dur_bonus,
        "resetOnKill": reset_on_kill,
    }


def _resolve_passives(skill_map, passive_loadout, cc_immune=False):
    atk_pct = 0.0
    crit_pct = 0.0
    speed_pct = 0.0
    def_pct = 0.0
    mp_regen = 0.0
    enmity_mult = 1.0
    surv_flat = 0.0
    for name, lv in (passive_loadout or {}).items():
        sk = skill_map.get(name)
        if not sk:
            continue
        if cc_immune and _is_cc_only_skill(sk):
            continue
        lvl = max(1, min(SKILL_LEVEL_CAP, int(lv or 1)))
        scale = 1.0 + (lvl - 1) * 0.035
        tags = set(sk.get("tags") or [])
        desc_l = (sk.get("desc") or "").lower()
        for b in sk.get("buffs") or []:
            st = b.get("stat")
            v = float(b.get("valuePct") or 0) * (0.55 + 0.03 * lvl)
            if st in ("attack_pct", "dmg_pct"):
                atk_pct += v * 0.65
            elif st == "crit_pct":
                crit_pct += v * 0.65
            elif st == "speed_pct":
                speed_pct += v * 0.5
            elif st in ("def_pct", "dmg_reduction_pct", "max_hp_pct", "shield_hp_pct", "heal_hp_pct"):
                def_pct += v * 0.65
                surv_flat += 12.0 * scale
        if not sk.get("buffs"):
            if "attack" in desc_l or "damage" in desc_l or "burst" in tags:
                atk_pct += 4.5 * scale
            if "crit" in desc_l:
                crit_pct += 4.0 * scale
            if "speed" in desc_l:
                speed_pct += 3.0 * scale
            if "defensive" in tags or "shield" in tags or "heal" in tags or "hp" in desc_l or "block" in desc_l:
                def_pct += 5.0 * scale
                surv_flat += 14.0 * scale
        if "mp_restore" in tags or "mp" in desc_l:
            mp_regen += 3.5 * scale
        if "enmity" in tags or sk.get("enmity"):
            enmity_mult += 0.12 * scale
    return {
        "atkPct": min(120.0, atk_pct),
        "critPct": min(45.0, crit_pct),
        "speedPct": min(35.0, speed_pct),
        "defPct": min(150.0, def_pct),
        "mpRegen": mp_regen,
        "enmityMult": enmity_mult,
        "survFlat": surv_flat,
    }


# --------------------------------------------------------------------------
# Aion 2 Macro execution model (Quickslot priority lines + Macro key + LMB/RMB weave)
# --------------------------------------------------------------------------
MACRO_SLOT_CAP = 4
MACRO_MAX_LINES = 8
MACRO_DELAY_CHOICES = (10, 30, 50)
MACRO_LINE_ROLES = ["Core Chain / Procs", "Repeatable DPS / Short Buffs", "Fillers / AoE"]


def _macro_constants():
    c = SKILLS_DB.get("simulatorConstants") or {}
    return {
        "weaveCadenceFactor": float(c.get("lmbRmbWeaveCadenceFactor", 0.85)),
        "weaveMpPerSwing": float(c.get("lmbRmbWeaveMpPerSwing", 45.0)),
        "weaveSwingDmg": float(c.get("lmbRmbWeaveSwingDamage", 650.0)),
    }


def _is_long_uptime_buff(sk):
    """Long-uptime offensive/stat/aura buffs that can be maintained passively in the RMB macro."""
    if not isinstance(sk, dict):
        return False
    tags = set(sk.get("tags") or [])
    # Pure reactive shields/heals/cleanses/taunts stay Manual even if they carry a buff tag
    if tags & {"shield", "heal", "cleanse"} and not _is_offensive_buff(sk):
        return False
    if (sk.get("name") or "").lower() == "taunt":
        return False
    if _is_offensive_buff(sk):
        return True
    for b in sk.get("buffs") or []:
        if b.get("stat") in ("attack_pct", "dmg_pct", "crit_pct", "critdmg_pct", "speed_pct", "mp_regen") and float(b.get("duration") or 0) >= 8.0:
            return True
    return False


def _is_proc_reset_skill(sk, castables=None):
    """Skills that reset another skill's cooldown OR act as a secondary/long-CD trigger for a
    proc that also has a shorter-CD primary trigger (e.g. Templar Doom Shield -> Judgment).
    Short-CD primary triggers (cd <= 12s, e.g. Shield Smite) stay macro-eligible."""
    if not isinstance(sk, dict):
        return False
    cd = float(sk.get("cooldown") or 0)
    resets = [r for r in (sk.get("resets") or []) if not castables or r in castables]
    if resets and cd > 12.0:
        return True
    trgs = sk.get("triggers") or []
    if trgs and castables:
        cd = float(sk.get("cooldown") or 0)
        name = sk.get("name") or ""
        for p in trgs:
            if p not in castables:
                continue
            for other_n, other_sk in castables.items():
                if other_n == name:
                    continue
                if p in (other_sk.get("triggers") or []) and float(other_sk.get("cooldown") or 0) < cd:
                    return True
    return False


_DASH_DESC_RE = re.compile(
    r"\b(rushes? (to|at|forward|toward|through|into)|dashes? (to|at|forward|backward|through|away)"
    r"|leaps? (to|at|forward|backward|into|onto)|blinks?\b|teleports?\b|lunges? (at|to|forward)"
    r"|jumps? (to|at|forward|backward|into)|steps? back|retreats?\b|flips? backward"
    r"|moves? (to (a |the )?(target|opposite side)|behind|back|backward|away|quickly|rapidly|instantly|\d+m)"
    r"|closes? the distance|pulls? (the caster|yourself) to|charges? (at|toward|forward|into) (a |the )?target)\b",
    re.I,
)
_ONUSE_LIMITED_RE = re.compile(
    r"\b(guarantees? (block|parry|evasion)|guaranteed evasion|resists? (?:one|1|a single) (?:skill )?attack"
    r"|block(s|ing)? (damage|attacks|all|incoming|1 |\d+ )|block damage reduction"
    r"|parr(y|ies) (incoming|attacks)|parry damage reduction"
    r"|evades? (all|incoming|\d+)|protective shield|absorbs? [^.]*damage"
    r"|immune to (all |damage|crowd control|status|incapacitat)|invincib"
    r"|prevents? (the )?hp [^.]*from falling below"
    r"|slow and root immunity|status effect immunity"
    r"|redirects? damage|grants? stealth|enter stealth|gains? stealth"
    r"|for the next \d+ (hit|attack|skill))\b",
    re.I,
)
_TOL_BUFF_RE = re.compile(r"\bdamage tolerance\b", re.I)
_STRICT_MANUAL_DEF_RE = re.compile(
    r"\b(guarantees? (block|parry|evasion)|guaranteed evasion|resists? (?:one|1|a single) (?:skill )?attack"
    r"|immune to (all |damage|crowd control|status|incapacitat)|invincib"
    r"|prevents? (the )?hp [^.]*from falling below"
    r"|redirects? damage|grants? stealth|enter stealth|gains? stealth)\b",
    re.I,
)


# Player-confirmed movement skills remain manual dashes, even if other specs grant them buffs.
CONFIRMED_MANUAL_DASHES = (
    ("gladiator", "Ruinous Blow"),
    ("assassin", "Flash Slice"),
    ("sorcerer", "Firebomb"),
    ("sorcerer", "Curse: Tree"),
    ("sorcerer", "Curse: Old Tree"),
)


_CONFIRMED_MANUAL_DASH_NAMES = frozenset(n for _c, n in CONFIRMED_MANUAL_DASHES)


def _is_dash_skill(sk):
    """True when the skill's client description moves/dashes/teleports/backsteps the caster.
    Excludes pet-only rushes (e.g. Spiritmaster summons) and charged-cast spells."""
    if not isinstance(sk, dict):
        return False
    if (sk.get("name") or "") in _CONFIRMED_MANUAL_DASH_NAMES:
        return True
    desc = (sk.get("desc") or "").strip()
    if not desc:
        return False
    low = desc.lower()
    if "spirit rushes" in low and not re.search(r"\bcaster\b.*\b(moves?|rushes?|dashes?|leaps?)\b", low):
        return False
    return bool(_DASH_DESC_RE.search(desc))


def _effective_buff_uptime(sk, castables=None):
    """Compute effective buff/shield/tolerance uptime (duration / effective_cd) factoring in
    self CD-reduction/duration specs and cross-skill CD reductions from active castables/LMB."""
    if not isinstance(sk, dict):
        return 0.0, False
    cd = float(sk.get("cooldown") or 0)
    if cd <= 0:
        return 0.0, False
    desc = (sk.get("desc") or "").strip()
    low = desc.lower()
    dur_mult = float(sk.get("buffDurMult") or 1.0)
    buffs = sk.get("buffs") or []
    dur = max([float(b.get("duration") or 0) for b in buffs if b.get("stat") in ("dmg_reduction_pct", "shield_hp_pct", "def_pct", "max_hp_pct", "attack_pct", "dmg_pct", "crit_pct", "critdmg_pct", "speed_pct")] or [0.0]) * dur_mult
    if dur <= 0:
        md = re.search(r"for\s+(\d+(?:\.\d+)?)s", low)
        if md:
            dur = float(md.group(1)) * dur_mult
    if sk.get("flatDurBonus"):
        dur += float(sk["flatDurBonus"])
    if dur <= 0:
        return 0.0, False
    name = sk.get("name") or ""
    cd_rate = 0.0
    if castables and name:
        for src in castables.values():
            if not isinstance(src, dict):
                continue
            for tgt, red_s in (src.get("crossCdRed") or []):
                if tgt == name and red_s > 0:
                    src_cd = float(src.get("cooldown") or 0)
                    casts_per_sec = 1.80 if src_cd <= 0.5 else (1.0 / max(1.5, src_cd))
                    cd_rate += float(red_s) * casts_per_sec
    eff_cd = max(4.0, cd / (1.0 + cd_rate * 0.85)) if cd_rate > 0 else cd
    return dur / eff_cd, (cd_rate > 0)


def _has_high_uptime_buff(sk, castables=None):
    """True when a skill's buff/shield/tolerance effect achieves near-continuous uptime (>= 70%
    base/self-spec, or >= 55% with active cross-skill CD reduction) and is NOT a reactive 1-hit
    block/evasion, invincibility, stealth, or damage-redirect cooldown."""
    if not isinstance(sk, dict):
        return False
    desc = (sk.get("desc") or "").strip()
    if not desc or _STRICT_MANUAL_DEF_RE.search(desc):
        return False
    uptime, has_xcd = _effective_buff_uptime(sk, castables)
    return uptime >= 0.70 or (has_xcd and uptime >= 0.55)


_UPTIME_DEF_STATS = ("def_pct", "dmg_reduction_pct", "shield_hp_pct", "heal_hp_pct", "max_hp_pct")
_UPTIME_OFF_STATS = ("attack_pct", "dmg_pct", "crit_pct", "critdmg_pct", "speed_pct")


def _maintainable_buff(sk, fight_profile_id="single_target"):
    """Return (duration, strength, defensive) for a time-based buff that benefits from repeated use.
    Reactive one-hit defenses and stagger-window-only skills are excluded."""
    if not isinstance(sk, dict) or float(sk.get("cooldown") or 0) <= 0:
        return None
    desc = (sk.get("desc") or "").strip()
    if _STRICT_MANUAL_DEF_RE.search(desc) or _is_stagger_window_skill(sk):
        return None
    best = None
    for b in sk.get("buffs") or []:
        stat = b.get("stat")
        if stat not in _UPTIME_DEF_STATS and stat not in _UPTIME_OFF_STATS:
            continue
        if b.get("target") == "enemy":
            continue
        dur = float(b.get("duration") or 8.0) * float(sk.get("buffDurMult") or 1.0) + float(sk.get("flatDurBonus") or 0.0)
        if dur < 5.0:
            continue
        bv = max(0.0, float(b.get("valuePct") or 0.0))
        defensive = stat in _UPTIME_DEF_STATS
        if stat == "dmg_reduction_pct":
            if fight_profile_id == "pvp":
                pv = re.search(r"PvE Damage Tolerance by\s*(\d+(?:\.\d+)?)% and PvP Damage Tolerance by\s*(\d+(?:\.\d+)?)%", desc, re.I)
                if pv and float(pv.group(1)) > 0:
                    bv *= float(pv.group(2)) / float(pv.group(1))
            strength = bv / max(30.0, 100.0 - bv)
        else:
            strength = bv / 100.0
        strength = min(0.30, strength)
        if strength > 0 and (best is None or dur * strength > best[0] * best[1]):
            best = (dur, strength, defensive)
    if best is None and "buff" in (sk.get("tags") or []):
        md = re.search(r"Increases the caster's [^.]*?for\s+(\d+(?:\.\d+)?)s", desc, re.I)
        if md and re.search(r"Attack|Damage Boost|Combat Speed|Critical", desc, re.I):
            dur = float(md.group(1)) * float(sk.get("buffDurMult") or 1.0) + float(sk.get("flatDurBonus") or 0.0)
            if dur >= 5.0:
                best = (dur, 0.10, False)
    return best


def _cross_enabled_buffs(castables, fight_profile_id="single_target"):
    """Buff skills whose uptime becomes near-continuous because a different skill reduces their cooldown."""
    targets = {}
    for src_n, src in (castables or {}).items():
        if not isinstance(src, dict):
            continue
        for tgt, red in (src.get("crossCdRed") or []):
            if tgt == src_n or tgt not in castables or float(red or 0) <= 0:
                continue
            targets.setdefault(tgt, set()).add(src_n)
    out = {}
    for tgt, sources in targets.items():
        sk = castables[tgt]
        info = _maintainable_buff(sk, fight_profile_id)
        if not info:
            continue
        up, _ = _effective_buff_uptime(sk, {n: castables[n] for n in sources})
        if up >= 0.55:
            out[tgt] = (sources, info)
    return out


def _periodic_coverage(cd, dur, duration):
    if cd <= 0 or duration <= 0:
        return 0.0
    t = 0.0
    total = 0.0
    cd = max(cd, 0.5)
    while t < duration:
        total += min(dur, duration - t)
        t += cd
    return min(1.0, total / duration)


def _is_onuse_limited_effect(sk, castables=None):
    """True when the skill is primarily an on-use limited defensive/utility block, parry, evasion,
    shield, immunity, stealth, or short-uptime tolerance cooldown.
    Damage skills with a secondary shield/tolerance buff (e.g. Templar Warding Strike with
    Vicious Strike #4) and any buff/shield with >= 70% effective uptime with selected specs
    (e.g. Sorcerer Steel Barrier, Ranger Supporting Fire with +15s dur & -30s CD) stay macro-eligible."""
    if not isinstance(sk, dict):
        return False
    desc = (sk.get("desc") or "").strip()
    if not desc:
        return False
    clean_desc = re.sub(r"\d+\s+stagger\s+gauge\s+damage", "", desc, flags=re.I)
    low = clean_desc.lower()
    if _has_high_uptime_buff(sk, castables):
        return False
    dmg = float(sk.get("damageBase") or sk.get("effDmg") or 0)
    if _ONUSE_LIMITED_RE.search(clean_desc):
        if dmg < 1500 or _STRICT_MANUAL_DEF_RE.search(clean_desc):
            return True
        return False
    if _TOL_BUFF_RE.search(clean_desc):
        if "reduc" in low and ("target" in low or "enemy" in low or "enemies" in low):
            return False
        if not _is_long_uptime_buff(sk):
            return True
    return False


_STAGGER_WINDOW_RE = re.compile(
    r"\b(afflicted with stagger|inflicted with stagger|stagger(?:ed)? target"
    r"|target (is )?(staggered|exhausted|groggy)"
    r"|only .*stagger|during stagger|exhaust(ed)? (state|target|window))\b",
    re.I,
)


def _is_stagger_window_skill(sk):
    """True when the skill is only usable during a boss's brief Stagger / Exhaust window."""
    if not isinstance(sk, dict):
        return False
    desc = (sk.get("desc") or "").strip()
    return bool(desc and _STAGGER_WINDOW_RE.search(desc))


# Enemy displacement and caster movement that make a skill situational utility.
_DISPLACE_RE = re.compile(
    r"\b(?:pull(?:s|ed|ing)?|lasso(?:s|es|ed|ing)?|grab(?:s|bed|bing)?|"
    r"knock(?:s|ed|ing)?[ -]?(?:back|away)|knockbacks?|push(?:es|ed|ing)?|"
    r"drag(?:s|ged|ging)?|displac(?:e|es|ed|ing)|repel(?:s|led|ling)?)\b", re.I)
_MOVE_CASTER_RE = re.compile(
    r"\b(?:moves? (?:the caster|you|yourself)|(?:caster|you) moves?|"
    r"moves? (?:to|toward|towards|behind|forward|backward|away)|"
    r"(?:rushes|rush|dashes|dash|leaps?|jumps?|teleports?|blinks?) (?:to|toward|towards|at|behind|forward|backward)|"
    r"changes? to (?:a )?(?:dash|movement|teleport|gap[- ]closer)|"
    r"swap(?:s)? (?:places|positions)|clos(?:e|es) the distance)\b", re.I)


def _displacement_kind(text):
    """Classify description text as caster movement or displacement of an enemy.
    'Changes to mobile skill' only allows casting while moving and is not a dash."""
    low = re.sub(r"\[[^\]]*\]", " ", text or "").lower()
    for sent in re.split(r"(?<=[.!?])\s+", low):
        if re.search(r"\b(?:from the caster)\b", sent) and re.search(r"\bremoves?\b", sent):
            continue
        if re.search(r"\bmagic displacement\b", sent):
            continue
        if re.search(r"\b(?:spirit|summon|pet)\s+(?:rushes|moves|dashes|leaps)\b", sent):
            continue
        if _MOVE_CASTER_RE.search(sent):
            return "move"
        mt = _DISPLACE_RE.search(sent)
        if mt:
            return "displace"
    return None


def _manual_displacement(sk):
    """Return a manual-use reason for pulls, displacement, and specialty-enabled movement.
    Low-chance or incidental displacement on an otherwise damaging attack does not change the skill.
    No-cooldown attacks that include displacement remain damage fillers against bosses."""
    if not isinstance(sk, dict):
        return None
    dmg = float(sk.get("damageBase") or 0)
    cd = float(sk.get("cooldown") or 0)
    desc = sk.get("desc") or ""
    active = sk.get("unlockedSpecs") if "unlockedSpecs" in sk else (sk.get("specialties") or [])
    spec_texts = [sp.get("text") or "" for sp in (active or []) if isinstance(sp, dict)]
    base = _displacement_kind(desc)

    def useful_buff():
        return any(
            isinstance(b, dict) and b.get("stat") in ("attack_pct", "dmg_pct", "crit_pct", "critdmg_pct", "speed_pct")
            and float(b.get("duration") or 0) >= 5
            for b in (sk.get("buffs") or []))

    if base == "move":
        # A directional reposition that maintains an offensive buff remains a buff cycle.
        if useful_buff() and not re.search(r"\bmoves? (?:to|behind)\b", desc, re.I):
            return None
        return ("Dash / Mobility", "Manual movement / gap closer")
    if base == "displace":
        if any(_displacement_kind(t) == "move" for t in spec_texts):
            return ("Dash / Mobility", "Manual utility — pull or displace the target; selected Specialty moves to the target")
        if cd <= 0 and dmg > 0:
            return None  # spammable damage attack; displacement is incidental
        return ("Pull / Displacement", "Manual utility — pull or displace the target")
    for t in spec_texts:
        kind = _displacement_kind(t)
        if kind == "move":
            return ("Dash / Mobility", "Manual movement / gap closer from selected Specialty")
        if kind == "displace":
            # Guaranteed pulls move enemies and therefore require manual control.
            guaranteed_pull = bool(re.match(r"\s*(?:pull(?:s|ed|ing)?\b)", t, re.I))
            # Occasional knockbacks on heavy damage/buff attacks are incidental.
            if not guaranteed_pull and (cd <= 0 or dmg >= 4500 or useful_buff()):
                continue
            chance = re.search(r"(\d+(?:\.\d+)?)%\s+chance", t, re.I)
            if chance and float(chance.group(1)) <= 50:
                continue
            return ("Pull / Displacement", "Manual utility — displacement from selected Specialty")
    return None


def _is_reactive_utility(sk, castables=None):
    """Skills that belong strictly on Manual priority (never auto-packed into RMB macro):
    stagger/exhaust-window-only skills, dashes/mobility/gap-closers, on-use limited blocks/shields/
    evasions/immunities/stealth, reactive defensives, emergency heals, cleanses/purifies, taunts,
    Dodge-reactives, situational CC, and proc/CD reset skills."""
    if not isinstance(sk, dict):
        return False
    tags = set(sk.get("tags") or [])
    cd = float(sk.get("cooldown") or 0)
    dmg = float(sk.get("damageBase") or sk.get("effDmg") or 0)
    by = sk.get("triggeredBy") or []
    name_l = (sk.get("name") or "").lower()
    if _is_cc_break_skill(sk):
        return True
    if "Dodge" in by:
        return True
    if _is_stagger_window_skill(sk):
        return True
    if _is_proc_reset_skill(sk, castables):
        return True
    if _is_dash_skill(sk):
        return True
    if _manual_displacement(sk):
        return True
    if _is_onuse_limited_effect(sk, castables):
        return True
    if "heal" in tags and dmg < 1500:
        return True
    if "cleanse" in tags and dmg < 1500:
        return True
    if name_l == "taunt" or ("enmity" in tags and dmg <= 0):
        return True
    if any(w in name_l for w in ("block", "parry", "shield of", "nezekan's shield", "second skin", "armor of balance", "ironclad", "defiance")):
        if not _is_offensive_buff(sk) and not _has_high_uptime_buff(sk, castables):
            return True
    if ("shield" in tags or "defensive" in tags) and dmg < 1500 and not _is_offensive_buff(sk) and not _has_high_uptime_buff(sk, castables):
        return True
    if "cc" in tags and dmg <= 0 and cd >= 20:
        return True
    return False


def classify_skill_usage(sk, castables=None):
    """Auto Macro vs Manual split from client descriptions, tags, cooldowns & active specs.
    Returns (usage, role, reason)."""
    tags = set(sk.get("tags") or [])
    cd = float(sk.get("cooldown") or 0)
    dmg = float(sk.get("damageBase") or sk.get("effDmg") or 0)
    by = sk.get("triggeredBy") or []
    name = sk.get("name") or ""
    if _is_cc_break_skill(sk):
        return "manual", "CC Break", "Fixed on Space — use to break crowd control"
    if "chain_stage" in tags:
        return "manual", "Chain Follow-up", "Only available after its opening skill"
    if "Dodge" in by:
        return "manual", "Situational", "Only after Dodge"
    if _is_stagger_window_skill(sk):
        return "manual", "Stagger Window", "Only usable during boss Stagger / Exhaust"
    if _is_proc_reset_skill(sk, castables):
        if _is_dash_skill(sk):
            return "manual", "Dash · Proc Reset", "Dash / proc reset — nestle between proc sets"
        return "manual", "Proc Reset", "Nestle between proc sets"
    if _is_dash_skill(sk):
        return "manual", "Dash / Mobility", "Manual dash / reposition"
    _disp = _manual_displacement(sk)
    if _disp:
        return "manual", _disp[0], _disp[1]
    if _is_onuse_limited_effect(sk, castables):
        return "manual", "On-Use Effect", "Limited on-use block / shield / effect"
    if _has_high_uptime_buff(sk, castables):
        return "macro", "Buff", "High-uptime buff / shield with active specs (macro-eligible)"
    if "heal" in tags and dmg < 1500:
        return "manual", "Heal", "Heal when needed"
    if ("shield" in tags or "defensive" in tags or "cleanse" in tags) and dmg < 1500 and not _is_offensive_buff(sk):
        return "manual", "Defensive", "Save for incoming damage"
    if name.lower() == "taunt" or ("enmity" in tags and dmg <= 0):
        return "manual", "Taunt", "Situational threat"
    if _is_long_uptime_buff(sk):
        return "macro", "Buff", "Long-uptime buff (can sit in macro)"
    if cd >= 60:
        if ("shield" in tags or "cleanse" in tags) and dmg <= 0:
            return "manual", "Defensive", "Save for incoming damage"
        if dmg > 0 or "burst" in tags:
            return "manual", "Burst", "Major cooldown"
        return "manual", "Utility", "Long cooldown"
    if "cc" in tags and dmg <= 0 and cd >= 20:
        return "manual", "CC", "Situational control"
    return "macro", "Macro", ""


def _resolved_castables_with_specs(ck, loadout, specs=None, cc_immune=True):
    """Resolve all Active & Dp skills (including LMB basic) with their selected specialties so
    cross-skill CD reductions and duration bonuses are visible to usage classification."""
    smap, _ = _class_skill_map(ck)
    sp = specs or {}
    out = {}
    for cat in ("Active", "Dp"):
        for n, lv in (loadout.get(cat) or {}).items():
            if n in smap:
                sel = sp.get(n) if n in sp else None
                out[n] = _resolve_skill_at_level(smap[n], int(lv or 1), sel, cc_immune)
    return out


def _chunk4(seq):
    return [list(seq[i:i + MACRO_SLOT_CAP]) for i in range(0, len(seq), MACRO_SLOT_CAP)]



def _stat_num_range(v):
    """Parse stat strings including ranges and enchant bonuses:
    '420–525 (+174)' -> (mid=646.5, lo=594.0, hi=699.0, is_pct=False)
    '477 (+375)'     -> (852.0, 852.0, 852.0, False)
    '12.6%'          -> (12.6, 12.6, 12.6, True)"""
    if isinstance(v, (int, float)):
        f = float(v)
        return f, f, f, False
    s = str(v or "").strip().replace(",", "")
    pct = "%" in s
    m_rng = re.match(r"(-?\d+(?:\.\d+)?)\s*[\u2013\-~]\s*(-?\d+(?:\.\d+)?)(?:\s*\(\+?(-?\d+(?:\.\d+)?)\))?", s)
    if m_rng:
        lo = float(m_rng.group(1))
        hi = float(m_rng.group(2))
        enc = float(m_rng.group(3) or 0.0)
        return (lo + hi) / 2.0 + enc, lo + enc, hi + enc, pct
    m_enc = re.match(r"(-?\d+(?:\.\d+)?)\s*\(\+?(-?\d+(?:\.\d+)?)\)", s)
    if m_enc:
        tot = float(m_enc.group(1)) + float(m_enc.group(2))
        return tot, tot, tot, pct
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    f = float(m.group(0)) if m else 0.0
    return f, f, f, pct


def _stat_num(v):
    mid, _, _, pct = _stat_num_range(v)
    return mid, pct


def character_combat_stats(snap):
    """Derive combat stats from the loaded character's real gear (main/sub stats, stones,
    breakthrough), PlayNC attribute stats, and the NotMeter sheet when present.
    Gear lines are labeled, so they are the primary source; attribute conversions use the
    same per-point effects PlayNC reports (e.g. Might: Attack +0.1%/pt)."""
    snap = snap or {}
    flat = {}
    pct = {}

    def add(name, value, is_pct):
        key = (name or "").strip()
        if not key:
            return
        tgt = pct if is_pct else flat
        tgt[key] = tgt.get(key, 0.0) + value

    weapon_min, weapon_max = 0.0, 0.0
    for g in snap.get("gear") or []:
        slot_g = g.get("slot") or ""
        for field in ("mainStats", "subStats", "breakthrough", "stones"):
            for s in g.get(field) or []:
                mid, lo, hi, p = _stat_num_range(s.get("value"))
                nm = (s.get("name") or "").strip()
                if slot_g == "MainHand" and field == "mainStats" and nm == "Attack" and hi > lo:
                    weapon_min, weapon_max = lo, hi
                add(nm, mid, p)

    attrs = {}
    for s in snap.get("stats") or []:
        try:
            attrs[s.get("name")] = float(s.get("value") or 0)
        except (TypeError, ValueError):
            pass

    # PlayNC attribute totals already include points granted by equipped gear
    # (verified: gear attribute lines are always <= the PlayNC total). Only fall back
    # to gear lines when the profile has no PlayNC attribute list.
    def attr(name):
        if name in attrs:
            return attrs.get(name, 0.0)
        return flat.get(name, 0.0)

    # Equipped titles add flat and percent stats.
    title_flat, title_pct = {}, {}
    for t in ((snap.get("titles") or {}).get("equipped") or []):
        for line in (t.get("stats") or []) if isinstance(t, dict) else []:
            m = re.match(r"\s*(.+?)\s*([+-]?\d[\d,]*(?:\.\d+)?)\s*(%?)\s*$", str(line))
            if not m:
                continue
            nm = m.group(1).strip()
            val = float(m.group(2).replace(",", ""))
            tgt = title_pct if m.group(3) else title_flat
            tgt[nm] = tgt.get(nm, 0.0) + val

    might = attr("Might")
    destr = attr("Destruction [Zikel]")
    time_siel = attr("Time [Siel]")
    illusion = attr("Illusion [Kaisinel]")
    precision = attr("Precision")
    death = attr("Death [Triniel]")
    wisdom = attr("Wisdom [Lumiel]")
    freedom = attr("Freedom [Vaizel]")
    justice = attr("Justice [Nezekan]")
    con = attr("Constitution")
    life = attr("Life [Yustiel]")
    dex = attr("Dexterity")

    attack_flat = flat.get("Attack", 0.0) + title_flat.get("Attack Bonus", 0.0) + title_flat.get("Attack", 0.0)
    attack_pct = pct.get("Attack increase", 0.0) + might * 0.1 + destr * 0.1 + title_pct.get("Attack Bonus", 0.0) + title_pct.get("Attack increase", 0.0)
    attack = attack_flat * (1.0 + attack_pct / 100.0)
    # Flat "Weapon Damage Boost" / "Damage Boost" / "Critical Damage Boost" stone values are
    # rating points, not percentages (substats of the same name carry a % sign).
    weapon_dmg_pct = pct.get("Weapon Damage Boost", 0.0) + flat.get("Weapon Damage Boost", 0.0) / 10.0
    weapon_dmg_flat = flat.get("Weapon Damage Boost", 0.0)
    combat_speed = pct.get("Combat Speed", 0.0) + time_siel * 0.1 + title_pct.get("Combat Speed", 0.0)
    cdr = illusion * 0.1 + title_pct.get("Cooldown Reduction", 0.0)
    crit_rating = flat.get("Critical Hit", 0.0) + title_flat.get("Critical Hit", 0.0)
    # Crit rating -> chance conversion is not published in client text; 10 rating = 1%
    # is a documented simulator conversion, stacked with attribute crit %.
    crit_chance = precision * 0.1 + death * 0.1 + crit_rating / 10.0
    crit_dmg_boost = pct.get("Critical Damage Boost", 0.0) + flat.get("Critical Damage Boost", 0.0) / 10.0 + title_pct.get("Critical Damage Boost", 0.0)
    multi_hit = pct.get("Multi-Hit Chance", 0.0) + flat.get("Multi-Hit Chance", 0.0)
    double_chance = pct.get("Double Chance", 0.0) + wisdom * 0.1
    dmg_boost = pct.get("Damage Boost", 0.0) + flat.get("Damage Boost", 0.0) / 10.0 + title_pct.get("Damage Boost", 0.0)
    pve_boost = pct.get("PvE Damage Boost", 0.0) + flat.get("PvE Damage Boost", 0.0) / 10.0 + title_pct.get("PvE Damage Boost", 0.0)
    pvp_boost = pct.get("PvP Damage Boost", 0.0) + flat.get("PvP Damage Boost", 0.0) / 10.0 + title_pct.get("PvP Damage Boost", 0.0)
    back_attack = pct.get("Back Attack Damage Boost", 0.0) + flat.get("Back Attack Damage Boost", 0.0) / 10.0 + pct.get("Back Attack", 0.0)
    front_attack = pct.get("Front Attack Damage Boost", 0.0) + flat.get("Front Attack Damage Boost", 0.0) / 10.0 + pct.get("Front Attack", 0.0) + title_pct.get("Front Attack Damage Boost", 0.0)
    accuracy = flat.get("Accuracy", 0.0) + flat.get("Accuracy Bonus", 0.0) + precision * 0.1 + freedom * 0.1
    mp_cost_red = wisdom * 0.1
    defense = (flat.get("Defense", 0.0) + title_flat.get("Defense Bonus", 0.0) + title_flat.get("Defense", 0.0)) * (1.0 + pct.get("Defense increase", 0.0) / 100.0) + justice * 0.1
    hp = (flat.get("HP", 0.0) + title_flat.get("HP", 0.0)) * (1.0 + (con * 0.1 + life * 0.1) / 100.0)
    block = flat.get("Block", 0.0) + dex * 0.1 + title_flat.get("Block", 0.0)
    pve_tol = pct.get("PvE Damage Tolerance", 0.0) + title_pct.get("PvE Damage Tolerance", 0.0)
    pvp_tol = pct.get("PvP Damage Tolerance", 0.0) + title_pct.get("PvP Damage Tolerance", 0.0)

    penetration = flat.get("Penetration", 0.0) + flat.get("Endurance Penetration", 0.0)
    perfect_chance = pct.get("Perfect Chance", 0.0) + flat.get("Perfect Chance", 0.0) / 10.0
    power_shard_bonus = flat.get("Power Shard Damage Bonus", 0.0)

    sheet = snap.get("sheet") or {}
    vals = sheet.get("values") or {}
    source = "Gear + PlayNC attributes"
    sheet_applied = False
    if vals:
        def _sv(k):
            try:
                return float(vals.get(k) or 0.0)
            except (TypeError, ValueError):
                return 0.0

        if _sv("317") > 0:
            attack = max(attack, _sv("317"))
            sheet_applied = True
        if _sv("307") > 0:
            hp = max(hp, _sv("307"))
        if _sv("193") > 0:
            defense = max(defense, _sv("193"))
        if _sv("51") > 0:
            crit_rating = max(crit_rating, _sv("51"))
            crit_chance = max(crit_chance, _sv("51") / 10.0)
        if _sv("284") > 0:
            accuracy = max(accuracy, _sv("284"))
        if _sv("282") > 0:
            combat_speed = max(combat_speed, _sv("282"))
        if _sv("148") > 0:
            dmg_boost = max(dmg_boost, _sv("148"))
        if _sv("153") > 0:
            pve_boost = max(pve_boost, _sv("153"))
        if _sv("149") > 0:
            pvp_boost = max(pvp_boost, _sv("149"))
        if _sv("445") > 0:
            weapon_dmg_pct = max(weapon_dmg_pct, _sv("445"))
        if _sv("449") > 0:
            cdr = max(cdr, _sv("449"))
        if _sv("28") > 0:
            crit_dmg_boost = max(crit_dmg_boost, _sv("28"))
        if _sv("32") > 0:
            multi_hit = max(multi_hit, _sv("32"))
        if _sv("442") > 0:
            double_chance = max(double_chance, _sv("442"))
        if _sv("242") > 0:
            penetration = max(penetration, _sv("242"))
        if _sv("199") > 0:
            block = max(block, _sv("199"))
        if "589" in vals:
            front_attack = max(front_attack, _sv("589"))
        source = "NotMeter Character Sheet + Gear"

    if attack <= 0:
        source = "PlayNC attributes (no gear attack lines)"
        attack = 2500.0 * (1.0 + attack_pct / 100.0)

    return {
        "source": source,
        "hasGear": bool(snap.get("gear")),
        "sheetApplied": sheet_applied,
        "weaponMin": round(weapon_min, 1),
        "weaponMax": round(weapon_max, 1),
        "attackFlat": round(attack_flat, 1),
        "attackPct": round(attack_pct, 1),
        "attack": round(attack, 1),
        "weaponDamageBoostPct": round(weapon_dmg_pct, 1),
        "weaponDamageBoostFlat": round(weapon_dmg_flat, 1),
        "combatSpeedPct": round(combat_speed, 1),
        "cooldownReductionPct": round(cdr, 1),
        "critChancePct": round(min(95.0, crit_chance), 1),
        "critRating": round(crit_rating if sheet_applied else (crit_rating + precision + death), 1),
        "critDamageBoostPct": round(crit_dmg_boost, 1),
        "multiHitPct": round(multi_hit, 1),
        "doubleChancePct": round(double_chance, 1),
        "perfectChancePct": round(max(5.0, perfect_chance), 1),
        "penetration": round(penetration, 1),
        "powerShardBonus": round(power_shard_bonus, 1),
        "damageBoostPct": round(dmg_boost, 1),
        "pveDamageBoostPct": round(pve_boost, 1),
        "pvpDamageBoostPct": round(pvp_boost, 1),
        "backAttackPct": round(back_attack, 1),
        "frontAttackPct": round(front_attack, 2),
        "frontAttackFlat": round(flat.get("Front Attack", 0.0), 1),
        "backAttackFlat": round(flat.get("Back Attack", 0.0), 1),
        "accuracy": round(accuracy, 1),
        "mpCostReductionPct": round(mp_cost_red, 1),
        "defense": round(defense, 1),
        "hp": round(hp, 1),
        "block": round(block, 1),
        "pveTolerancePct": round(pve_tol, 1),
        "pvpTolerancePct": round(pvp_tol, 1),
    }


def neutral_combat_stats():
    return {
        "source": "Class baseline (no character loaded)",
        "hasGear": False, "attackFlat": 2500.0, "attackPct": 0.0, "attack": 2500.0,
        "weaponDamageBoostPct": 0.0, "weaponDamageBoostFlat": 0.0, "combatSpeedPct": 0.0,
        "cooldownReductionPct": 0.0, "critChancePct": 20.0, "critDamageBoostPct": 0.0,
        "multiHitPct": 0.0, "doubleChancePct": 0.0, "damageBoostPct": 0.0,
        "pveDamageBoostPct": 0.0, "pvpDamageBoostPct": 0.0, "backAttackPct": 0.0,
        "accuracy": 0.0, "mpCostReductionPct": 0.0, "defense": 0.0, "hp": 0.0, "block": 0.0,
        "pveTolerancePct": 0.0, "pvpTolerancePct": 0.0,
    }


# Left click is the perma-bound basic auto-attack for every class.

# Built-in multi-stage combo chains. Pressing the parent skill again within the combo
# window advances to the next stage (Stage 1 -> Stage 2 -> Stage 3 ...), then loops.
# "extra" stages are only added when the parent's matching Specialty is equipped
# ("Adds [X] Chain Skill"). Stage rows are looked up by name, preferring the 0-CD
# chain-skill row when a class has two skills with the same name.
CLASS_COMBO_CHAINS = {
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
        "Whirlwind": {"stages": [], "extra": {"Phantom Kick": "Phantom Kick"}},
        "Defiance": {"stages": [], "extra": {"Relentless Kick": "Relentless Kick"}},
        "Discharge Energy": {"stages": [], "extra": {"Shadowslicer": "Shadowslicer"}},
    },
}


def _combo_stage_row(ck, name):
    arr = SKILLS_DB.get("classes", {}).get(ck) or []
    rows = [s for s in arr if s.get("name") == name]
    if not rows:
        return None
    zero = [s for s in rows if float(s.get("cooldown") or 0) <= 0 and s.get("category") == "Active"]
    return (zero or rows)[0]


def combo_chain_for(ck, parent, parent_raw, level, selected_specs):
    """Ordered stage skill rows for a combo parent: [stage1(parent), stage2, ...]."""
    ck = _norm_class_key(ck)
    info = (CLASS_COMBO_CHAINS.get(ck) or {}).get(parent)
    if not info or not parent_raw:
        return [parent]
    stages = [parent] + list(info.get("stages") or [])
    extra = info.get("extra") or {}
    if extra and selected_specs:
        specs = parent_raw.get("specialties") or []
        for idx in selected_specs:
            try:
                sp = specs[int(idx) - 1]
            except (IndexError, ValueError, TypeError):
                continue
            if not specialty_option_unlocked(sp, level):
                continue
            for label, stage in extra.items():
                if ("[%s]" % label) in (sp.get("text") or "") and stage not in stages:
                    stages.append(stage)
    return [n for n in stages if n == parent or _combo_stage_row(ck, n)]


# Class spammable fillers: the 0-CD "second basic attack" (right-click style) skills and
# their combo follow-ups. These are always ready, so in a held macro they belong at the
# very bottom slot of the LAST macro key, filling only true downtime.
CLASS_SPAM_FILLERS = {
    "templar": {"Pummel"},
    "gladiator": {"Rending Blow"},
    "assassin": {"Savage Roar"},
    "ranger": {"Tempest Shot"},
    "sorcerer": {"Ice Chain"},
    "spiritmaster": {"Combustion"},
    "cleric": {"Judgment Thunder"},
    "chanter": {"Incandescent Blow"},
    "brawler": {"Roundhouse"},
}


def _is_spammable_filler(sk, lmb_basic=None, ck=None):
    """True for the class 0-CD spammable filler (e.g. Templar Pummel)."""
    if not isinstance(sk, dict):
        return False
    name = sk.get("name")
    if not name or (lmb_basic and name == lmb_basic):
        return False
    if ck:
        return name in CLASS_SPAM_FILLERS.get(_norm_class_key(ck), set())
    return any(name in v for v in CLASS_SPAM_FILLERS.values())


def sink_fillers_in_layout(ck, layout, loadout):
    """Keep 0-CD fillers as the bottom fallback.
    1) Within every column, fillers sink to the bottom row.
    2) A macro key whose bottom slot is a filler becomes the LAST macro step, so every
       other macro chain column is checked before the filler fires (the filler only fills
       true downtime when all cooldown skills across the macro are on cooldown).
    3) A filler stranded on a non-macro key is left alone."""
    if not isinstance(layout, dict) or not isinstance(layout.get("keys"), dict):
        return layout
    layout = json.loads(json.dumps(layout))
    skill_map, _ = _class_skill_map(ck)
    lmb = CLASS_LMB_BASIC.get(_norm_class_key(ck))
    keys = layout["keys"]

    def is_filler(n):
        return _is_spammable_filler(dict(skill_map.get(n) or {}, name=n), lmb, ck)

    for k, col in list(keys.items()):
        col = list(col or [])
        keys[k] = [n for n in col if not is_filler(n)] + [n for n in col if is_filler(n)]
    macro = [k for k in (layout.get("macroKeys") or []) if k in keys and keys.get(k) and k != SPACE_KEY]
    filler_keys = [k for k in macro if keys.get(k) and is_filler(keys[k][-1])]
    if filler_keys:
        # keep one filler key at the very end; if the filler sits on a non-final step, move that step last
        fk = filler_keys[-1] if macro[-1] not in filler_keys else macro[-1]
        if macro[-1] != fk:
            macro = [k for k in macro if k != fk] + [fk]
    layout["macroKeys"] = macro
    return layout


CLASS_LMB_BASIC = {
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

# Common in-game skill chain columns (one column = one RMB macro step). Skills are unique per column.
CLASS_CHAIN_COLUMNS = {
    "templar": [["Judgment", "Shield Smite", "Warding Strike", "Pummel"]],
    "gladiator": [["Sword Aura Rampage", "Rending Blow"], ["Rage Burst", "Overhead Slam"]],
    "assassin": [["Insignia Explosion", "Heart Gore", "Savage Roar"]],
    "ranger": [["Gale Arrow", "Drill Dart", "Tempest Shot"], ["Snare Shot", "Explosive Arrow", "Burst Arrow"]],
    "sorcerer": [["Element Enhancement", "Fire Wall", "Cold Storm", "Delayed Explosion"],
                  ["Winter's Shackles", "Bittercold Wind", "Frost", "Firestorm"],
                  ["Blaze", "Frost Burst"], ["Ice Chain"]],
    "spiritmaster": [["Jointstrike: Curse", "Elemental Fusion", "Dimensional Control", "Combustion"]],
    "cleric": [["Chain of Torment", "Condemnation", "Debilitating Mark"]],
    "chanter": [["Dark Crush", "Spinning Strike", "Impactful Crush", "Incandescent Blow"]],
    "brawler": [["Rampage", "Sweeping Kick", "Ground Smash", "Exploding Fist"],
                ["Ferocity", "Phantom", "Pulverize", "Chain Fist"],
                ["Ascending Blow", "Typhoon Flurry", "Roundhouse"]],
}


def _chain_followups(skill_map):
    """follow-up skill -> skills that open it (chain triggers / resets / 'becomes available')."""
    links = {}
    names = set(skill_map)
    for name, sk in skill_map.items():
        for child in list(sk.get("triggers") or []) + list(sk.get("resets") or []):
            if child in names and child != name:
                links.setdefault(child, set()).add(name)
        desc = sk.get("desc") or ""
        for m in re.finditer(r"\[([^\]]+)\] becomes available", desc):
            child = m.group(1)
            if child in names and child != name:
                links.setdefault(child, set()).add(name)
    for name, sk in skill_map.items():
        for parent in sk.get("triggeredBy") or []:
            if parent in names and parent != name:
                links.setdefault(name, set()).add(parent)
    return links


def _basic_mp_restore(sk):
    m = re.search(r"[Rr]estores\s+(\d+)(?:\s*-\s*\d+)?\s+MP", (sk or {}).get("desc") or "")
    return float(m.group(1)) if m else 100.0


def build_macro_setup(castables, layout=None, hold_lmb_rmb=True, macro_delay_ms=10, class_key=None):
    """Build Macro Quickslot Lines + Manual Override Keys.
    Auto layout unless the user supplies an explicit drag-and-drop layout
    {"lines": [[names...]], "manual": [names...]}; user order is preserved exactly."""
    names = list(castables.keys())
    auto = {n: classify_skill_usage(castables[n], castables) for n in names}
    lines, manual, placed = [], [], set()
    custom = isinstance(layout, dict) and (isinstance(layout.get("lines"), list) or isinstance(layout.get("manual"), list) or isinstance(layout.get("unassigned"), list))
    unassigned = []
    lmb_basic = CLASS_LMB_BASIC.get(_norm_class_key(class_key)) if class_key else None
    skill_map_all = _class_skill_map(class_key)[0] if class_key else {}
    if custom:
        for ln in layout.get("lines") or []:
            if not isinstance(ln, list):
                continue
            row = []
            for n in ln:
                if isinstance(n, str) and n in castables and n not in placed:
                    row.append(n)
                    placed.add(n)
            lines.append(row)
        for n in layout.get("manual") or []:
            if isinstance(n, str) and n in castables and n not in placed:
                manual.append(n)
                placed.add(n)
        for n in layout.get("unassigned") or []:
            if isinstance(n, str) and n in castables and n not in placed:
                unassigned.append(n)
                placed.add(n)
        lines = lines[:MACRO_MAX_LINES] or [[]]
        # enforce 4-per-slot cap by spilling overflow into the next line
        fixed = []
        carry = []
        for row in lines:
            row = carry + row
            fixed.append(row[:MACRO_SLOT_CAP])
            carry = row[MACRO_SLOT_CAP:]
        while carry:
            fixed.append(carry[:MACRO_SLOT_CAP])
            carry = carry[MACRO_SLOT_CAP:]
        lines = fixed[:MACRO_MAX_LINES]
    # skills not placed (new toggles, or auto mode) -> auto classification
    rest_macro = [n for n in names if n not in placed and auto[n][0] == "macro"]
    rest_manual = [n for n in names if n not in placed and auto[n][0] == "manual"]
    if not custom:
        chain_only = [n for n in names if "chain_stage" in ((castables.get(n) or {}).get("tags") or [])]
        for n in chain_only:
            if n in rest_macro:
                rest_macro.remove(n)
            if n in rest_manual:
                rest_manual.remove(n)
            if n not in unassigned:
                unassigned.append(n)
    # The class basic attack lives on LMB (perma-bound auto-attack); keep it out of the RMB macro by default.
    lmb_default = []
    if not custom and lmb_basic and lmb_basic in rest_macro:
        rest_macro.remove(lmb_basic)
        lmb_default.append(lmb_basic)
        unassigned.append(lmb_basic)
    if rest_macro and not custom:
        cols = []
        used = set()
        for tpl in CLASS_CHAIN_COLUMNS.get(_norm_class_key(class_key), []) if class_key else []:
            col = [n for n in tpl if n in rest_macro and n not in used]
            if col:
                cols.append(col)
                used.update(col)
        links = _chain_followups(skill_map_all) if skill_map_all else {}
        leftover = [n for n in rest_macro if n not in used]
        # follow-up chain skills join the column of the skill that opens them (one slot = whole chain)
        still = []
        for n in leftover:
            parents = links.get(n) or set()
            target = None
            for col in cols:
                if parents & set(col) and len(col) < MACRO_SLOT_CAP:
                    target = col
                    break
            if target is not None:
                target.append(n)
            else:
                still.append(n)
        # openers whose follow-up is already in a column join that column, in front of the follow-up
        rest2 = []
        for n in still:
            target = None
            for col in cols:
                kids = [c for c in col if n in (links.get(c) or set())]
                if kids and len(col) < MACRO_SLOT_CAP:
                    target = (col, kids[0])
                    break
            if target:
                col, kid = target
                col.insert(col.index(kid), n)
            else:
                rest2.append(n)
        rest2.sort(key=lambda n: -float(castables[n].get("cooldown") or 0))
        cols.extend(_chunk4(rest2))
        lines = [c for c in cols if c][:MACRO_MAX_LINES]
        overflow = [n for c in cols[MACRO_MAX_LINES:] for n in c]
        manual.extend(overflow)
    elif rest_macro:
        groups = [sorted(rest_macro, key=lambda n: -float(castables[n].get("cooldown") or 0))]
        for g in groups:
            for n in g:
                target = None
                for row in lines:
                    if len(row) < MACRO_SLOT_CAP:
                        target = row
                        break
                if target is None:
                    if len(lines) < MACRO_MAX_LINES:
                        lines.append([])
                        target = lines[-1]
                    else:
                        manual.append(n)
                        continue
                target.append(n)
    if not custom:
        # A selected Specialty that removes a cooldown turns its skill into a filler.
        # Put it after the other skills in the chain so it cannot block them.
        def cooldown_removed(n):
            sk = castables.get(n) or {}
            if sk.get("category", "Active") != "Active" or sk.get("triggeredBy"):
                return False
            parse_specialty = _load_app_module("specialty_fixes").parse_specialty
            return any(parse_specialty(sp, j).remove_cooldown
                       for j, sp in enumerate(sk.get("unlockedSpecs") or [], 1))
        lines = [
            [n for n in row if not cooldown_removed(n)] + [n for n in row if cooldown_removed(n)]
            for row in lines
        ]
    manual.extend(rest_manual)
    if not lines:
        lines = [[]]
    usage = {}
    for row in lines:
        for n in row:
            usage[n] = "macro"
    for n in manual:
        usage[n] = "manual"
    for n in unassigned:
        usage[n] = "unassigned"

    def _manual_entry(n):
        u, role, reason = auto[n]
        if u == "macro":
            role, reason = "Moved to Manual", "Your choice"
        return {"name": n, "role": role, "reason": reason, "auto": u}

    out_lines = []
    for i, row in enumerate(lines):
        out_lines.append({"slot": i + 1, "slotLabel": "Step %d" % (i + 1), "role": "Skill Chain Column" if len(row) > 1 else ("Skill" if row else ""), "skills": list(row)})
    return {
        "lines": out_lines,
        "manualKeys": [_manual_entry(n) for n in manual],
        "skillUsage": usage,
        "autoUsage": {n: auto[n][0] for n in names},
        "customLayout": bool(custom),
        "macroDelayMs": int(macro_delay_ms),
        "holdLmbRmb": bool(hold_lmb_rmb),
        "slotCap": MACRO_SLOT_CAP,
        "unassigned": list(unassigned),
        "lmbBasic": lmb_basic,
        "lmbBasicOnLmb": bool(lmb_basic and lmb_basic not in usage),
    }


HOTBAR_KEYS = ["1", "2", "3", "4", "5", "6", "7", "8", "Q", "E"]


def attach_keybar(setup, layout, castables):
    """Map chain columns onto the in-game skill bar.
    Keys 1-8, Q, E (and RMB when the Macro is not bound to RMB) each hold a vertical
    4-skill chain. The Macro is an ordered list of those keys."""
    layout = layout if isinstance(layout, dict) else {}
    # RMB is the Macro trigger and ALSO has its own 4-row chain column (rows 0-3),
    # which can itself be a step in the macro sequence.
    rmb_is_macro = True
    key_ids = list(HOTBAR_KEYS) + ["RMB"]
    keys = {k: [] for k in key_ids}
    placed = set()
    macro_keys = []
    if isinstance(layout.get("keys"), dict):
        for k in key_ids:
            for n in layout["keys"].get(k) or []:
                if isinstance(n, str) and n in castables and n not in placed and len(keys[k]) < MACRO_SLOT_CAP:
                    keys[k].append(n)
                    placed.add(n)
        seen = set()
        for k in layout.get("macroKeys") or []:
            if k in keys and k not in seen:
                macro_keys.append(k)
                seen.add(k)
        unassigned = [n for n in (setup.get("unassigned") or []) if n in castables and n not in placed]
        placed.update(unassigned)
        # newly slotted skills not in the saved keybar go to Unassigned (user places them)
        for n in castables:
            if n not in placed:
                unassigned.append(n)
                placed.add(n)
    else:
        unassigned = list(setup.get("unassigned") or [])
        ki = 0
        for ln in setup.get("lines") or []:
            row = [n for n in ln.get("skills") or [] if n in castables and n not in placed][:MACRO_SLOT_CAP]
            if not row:
                continue
            if ki >= len(key_ids):
                unassigned.extend(row)
                continue
            k = key_ids[ki]
            ki += 1
            keys[k] = row
            placed.update(row)
            macro_keys.append(k)
        for m in setup.get("manualKeys") or []:
            n = m["name"]
            if n not in castables or n in placed:
                continue
            dest = None
            for k in key_ids:
                if not keys[k] and k not in macro_keys:
                    dest = k
                    break
            if dest is None:
                unassigned.append(n)
            else:
                keys[dest] = [n]
            placed.add(n)
    # The perma-bound LMB auto-attack is locked on LMB row 0 and is never a pool entry
    # or a chain skill on another key.
    lmb_basic = setup.get("lmbBasic")
    if lmb_basic:
        unassigned = [n for n in unassigned if n != lmb_basic]
        for k in key_ids:
            keys[k] = [n for n in keys[k] if n != lmb_basic]
    manual_key_ids = [k for k in key_ids if k not in macro_keys]
    usage = {}
    for k in macro_keys:
        for n in keys[k]:
            usage[n] = "macro"
    for k in manual_key_ids:
        for n in keys[k]:
            usage[n] = "manual"
    for n in unassigned:
        usage[n] = "unassigned"
    if lmb_basic:
        usage[lmb_basic] = "lmb"
    setup["keys"] = [{"key": k, "skills": list(keys[k]), "inMacro": k in macro_keys,
                      "macroStep": (macro_keys.index(k) + 1) if k in macro_keys else None} for k in key_ids]
    setup["keyIds"] = key_ids
    setup["macroKeys"] = macro_keys
    setup["manualKeyIds"] = manual_key_ids
    setup["rmbIsMacro"] = rmb_is_macro
    setup["unassigned"] = unassigned
    setup["skillUsage"] = usage
    setup["lines"] = [{"slot": i + 1, "slotLabel": "Step %d" % (i + 1), "key": k,
                       "role": "Key %s" % k, "skills": list(keys[k])} for i, k in enumerate(macro_keys)]
    return setup


OFFENSIVE_BUFF_STATS = ("attack_pct", "dmg_pct", "crit_pct", "critdmg_pct", "speed_pct")
OFFENSIVE_DEBUFF_STATS = ("def_down_pct", "dmg_taken_up_pct")
TRACKED_BUFF_STATS = OFFENSIVE_BUFF_STATS + ("def_pct", "dmg_reduction_pct", "shield_hp_pct", "heal_hp_pct", "max_hp_pct", "buff_window")


def _is_offensive_buff(sk):
    return any(b.get("stat") in OFFENSIVE_BUFF_STATS for b in sk.get("buffs") or []) or \
        any(d.get("stat") in OFFENSIVE_DEBUFF_STATS for d in sk.get("debuffs") or [])


def _is_tracked_effect(sk):
    """Any buff/debuff/shield/taunt window that counts toward Buff/Debuff Uptime."""
    if any(b.get("stat") in TRACKED_BUFF_STATS for b in sk.get("buffs") or []):
        return True
    if sk.get("debuffs"):
        return True
    if float(sk.get("shieldBonus") or 0) > 0:
        return True
    tags = sk.get("tags") or []
    return any(tg in tags for tg in ("buff", "debuff", "shield", "taunt")) and sk.get("category") != "Passive"


def simulate_rotation(class_key, loadout, fight_profile_id="single_target", goals=None, execution=None, combat_stats=None):
    """Event-driven timeline using real Aion 2 macro execution:
    manual override keys fire intentionally (offensive burst/buffs/gap-closer resets),
    the held Macro key scans Macro Quickslot Lines top-down and left-to-right,
    RMB is the player's Macro key: it cycles its steps, and each step runs one skill chain
    column, casting the first ready skill in that column (top of the column first).
    LMB is the perma-bound basic auto-attack. When held together with RMB (Macro), LMB weaves
    basic-attack hits between macro casts (animation cancel) and restores MP."""
    execution = execution or {}
    hold_weave = execution.get("holdLmbRmb", True) is not False
    try:
        delay_ms = int(execution.get("macroDelayMs", 10))
    except (TypeError, ValueError):
        delay_ms = 10
    if delay_ms not in MACRO_DELAY_CHOICES:
        delay_ms = 10
    ck = _norm_class_key(class_key)
    fp = FIGHT_PROFILES.get(fight_profile_id) or FIGHT_PROFILES["single_target"]
    goals_set = set(goals or [])
    skill_map, _ = _class_skill_map(ck)
    consts = SKILLS_DB.get("simulatorConstants") or {}
    mc = _macro_constants()
    base_gcd = float(consts.get("baseGcdSec", 0.85))
    base_mp_regen = float(consts.get("baseMpRegenPerSec", 38.0))

    passives = _resolve_passives(skill_map, (loadout or {}).get("Passive"),
                                 bool((FIGHT_PROFILES.get(fight_profile_id) or FIGHT_PROFILES["single_target"]).get("ccImmune")))
    cs = dict(neutral_combat_stats())
    if isinstance(combat_stats, dict):
        cs.update(combat_stats)
    base_atk = float((SKILLS_DB.get("simulatorConstants") or {}).get("baseAttackPower", 2500.0)) or 2500.0
    attack_scale = max(0.2, float(cs.get("attack") or base_atk) / base_atk)
    gear_speed = float(cs.get("combatSpeedPct") or 0.0)
    cdr_pct = min(60.0, float(cs.get("cooldownReductionPct") or 0.0))
    crit_chance = min(95.0, float(cs.get("critChancePct") or 0.0))
    crit_mult = 1.5 + float(cs.get("critDamageBoostPct") or 0.0) / 100.0
    multi_hit = float(cs.get("multiHitPct") or 0.0)
    mode_boost = float(cs.get("pvpDamageBoostPct") or 0.0) if fp["id"] == "pvp" else float(cs.get("pveDamageBoostPct") or 0.0)
    static_dmg_mult = attack_scale * (1.0 + float(cs.get("weaponDamageBoostPct") or 0.0) / 100.0) \
        * (1.0 + float(cs.get("damageBoostPct") or 0.0) / 100.0) * (1.0 + mode_boost / 100.0) \
        * (1.0 + 0.3 * multi_hit / 100.0) * (1.0 + 0.15 * float(cs.get("backAttackPct") or 0.0) / 100.0) * (1.0 + 0.5 * float(cs.get("doubleChancePct") or 0.0) / 100.0)
    mp_cost_mult = max(0.4, 1.0 - float(cs.get("mpCostReductionPct") or 0.0) / 100.0)
    hit_reliability = 1.0 if not cs.get("accuracy") else min(1.0, 0.90 + float(cs.get("accuracy")) / 4000.0)
    static_dmg_mult *= hit_reliability
    cc_immune = bool(fp.get("ccImmune"))
    spec_sel = execution.get("specialties") if isinstance(execution.get("specialties"), dict) else {}
    castables = {}
    for cat in ("Active", "Dp"):
        for name, lv in ((loadout or {}).get(cat) or {}).items():
            sk = skill_map.get(name)
            if sk:
                sel = spec_sel.get(name) if cat == "Active" and name in spec_sel else None
                castables[name] = _resolve_skill_at_level(sk, lv, sel, cc_immune)
    castables_raw = {}
    for cat in ("Active", "Dp"):
        for name in ((loadout or {}).get(cat) or {}):
            if name in skill_map:
                castables_raw[name] = dict(castables[name], damageBase=skill_map[name].get("damageBase"), category=skill_map[name].get("category"))

    for _n, _sk in castables.items():
        _sk["effDmg"] = _sk["effDmg"] * static_dmg_mult
        if _sk["cooldown"] > 0:
            _sk["cooldown"] = max(0.5, _sk["cooldown"] * (1.0 - cdr_pct / 100.0))
        _sk["mp"] = int(round(_sk["mp"] * mp_cost_mult))
        if "dot" in (_sk.get("tags") or []):
            _sk["effDmg"] *= 1.25  # DoT tick contribution over its listed duration (tick values are hidden in client text)

    _escape_names = [n for n, sk in skill_map.items() if _is_cc_break_skill(sk)]
    _space_skill = _space_skill_for(ck, list(castables), layouts=[execution.get("macroLayout")])
    for _n in _escape_names:
        castables.pop(_n, None)
        castables_raw.pop(_n, None)
    _cast_for_setup = dict(castables)
    _lmb0 = CLASS_LMB_BASIC.get(ck)
    if _lmb0 and _lmb0 in skill_map and _lmb0 not in _cast_for_setup:
        _blv = ((loadout or {}).get("Active") or {}).get(_lmb0, 1)
        _bsel0 = spec_sel.get(_lmb0) if _lmb0 in spec_sel else None
        _cast_for_setup[_lmb0] = _resolve_skill_at_level(skill_map[_lmb0], _blv, _bsel0, cc_immune)
    setup = build_macro_setup(_cast_for_setup, execution.get("macroLayout"), hold_weave, delay_ms, ck)
    setup = attach_keybar(setup, execution.get("macroLayout"), castables_raw)
    if _space_skill:
        setup["keys"] = [k for k in setup["keys"] if k.get("key") != SPACE_KEY]
        setup["keys"].append({"key": SPACE_KEY, "skills": [_space_skill], "inMacro": False,
                              "macroStep": None, "locked": True,
                              "bindingSource": ((execution.get("macroLayout") or {}).get("spaceSource") or "default")})
        setup["keyIds"] = [k for k in setup["keyIds"] if k != SPACE_KEY] + [SPACE_KEY]
        setup["macroKeys"] = [k for k in setup["macroKeys"] if k != SPACE_KEY]
        setup["unassigned"] = [n for n in setup["unassigned"] if n not in _escape_names]
        setup["manualKeys"] = [x for x in setup["manualKeys"] if x.get("name") not in _escape_names]
        setup["skillUsage"][_space_skill] = "space"
        setup["autoUsage"][_space_skill] = "space"
    usage = setup["skillUsage"]
    macro_lines = [ln["skills"] for ln in setup["lines"]]
    _roles_by_name = {m["name"]: m["role"] for m in setup["manualKeys"]}
    manual_names = []
    for _k in setup.get("keys") or []:
        if not _k["inMacro"] and _k.get("key") != SPACE_KEY:
            manual_names.extend(_k["skills"])
    manual_roles = {}
    for n in manual_names:
        if n in _roles_by_name:
            manual_roles[n] = _roles_by_name[n]
        else:
            u, role, reason = classify_skill_usage(castables[n], castables)
            manual_roles[n] = role if u == "manual" else "Manual Key"

    macro_skill_set = {n for ln in macro_lines for n in ln}
    key_of_skill = {}
    for _k in setup.get("keys") or []:
        for _sn in _k.get("skills") or []:
            key_of_skill[_sn] = _k["key"]

    def _default_timing_for(n):
        sk = castables[n]
        role = manual_roles.get(n)
        # Dodge-reactives, pure heals, and spammable 0-CD manual keys never hijack the RMB macro loop
        if role in ("Situational", "Heal", "Taunt"):
            return "hold"
        if float(sk.get("cooldown") or 0) <= 0 and not sk.get("triggers") and not sk.get("resets"):
            return "hold"
        if _is_proc_reset_skill(sk, castables):
            # Only treat as between_procs if it actually triggers/resets an offensive skill in castables
            if any(p in castables for p in (sk.get("triggers") or [])) or any(r in castables for r in (sk.get("resets") or [])):
                return "between_procs"
        if not _is_dash_skill(sk) and _manual_displacement(sk):
            # Use pull / gap-closer utility after the damage opener instead of pre-empting it.
            return "after_opener" if sk["effDmg"] > 0 else "hold"
        if role == "Dash / Mobility":
            return "opener_cd" if sk["effDmg"] >= 800 else "hold"
        if role == "On-Use Effect":
            return "hold" if (sk["effDmg"] < 1500 or "shield" in (sk.get("tags") or [])) else "after_opener"
        if role in ("Defensive", "CC", "Utility"):
            if not _is_offensive_buff(sk) and sk["effDmg"] < 1500:
                return "hold"
        if _is_offensive_buff(sk) or sk["effDmg"] > 0 or bool(sk["triggers"]):
            return "opener_cd"
        return "hold"

    # Build ordered manual rotation priority queue (user-supplied order takes precedence)
    req_rot = execution.get("rotationOrder") if isinstance(execution.get("rotationOrder"), list) else []
    valid_timings = {"opener_cd", "between_procs", "after_opener", "hold"}
    rot_queue = []
    seen_rot = set()
    for entry in req_rot:
        if not isinstance(entry, dict):
            continue
        sn = entry.get("skill")
        if sn in manual_names and sn not in seen_rot:
            tm = entry.get("timing") if entry.get("timing") in valid_timings else _default_timing_for(sn)
            rot_queue.append({"skill": sn, "timing": tm})
            seen_rot.add(sn)
    # Append any remaining manual skills in sensible default priority:
    # offensive buffs -> opener DPS/burst -> between_procs resets -> held utility
    rem_manual = [n for n in manual_names if n not in seen_rot]
    def _rem_sort_key(n):
        tm = _default_timing_for(n)
        sk = castables[n]
        if tm == "opener_cd" and _is_offensive_buff(sk):
            return (0, -sk["effDmg"])
        if tm == "opener_cd":
            return (1, -sk["effDmg"])
        if tm == "between_procs":
            return (2, -sk["effDmg"])
        return (3, -sk["effDmg"])
    rem_manual.sort(key=_rem_sort_key)
    for n in rem_manual:
        rot_queue.append({"skill": n, "timing": _default_timing_for(n)})
        seen_rot.add(n)

    setup["rotationOrder"] = [
        {
            "skill": e["skill"],
            "key": key_of_skill.get(e["skill"], ""),
            "role": manual_roles.get(e["skill"], "Manual"),
            "timing": e["timing"],
            "defaultTiming": _default_timing_for(e["skill"]),
            "isProcReset": _is_proc_reset_skill(castables[e["skill"]], castables),
            "triggers": list(castables[e["skill"]].get("triggers") or []),
            "resets": list(castables[e["skill"]].get("resets") or []),
        }
        for e in rot_queue
    ]

    lmb_basic = setup.get("lmbBasic")
    duration = float(fp["duration"])
    if execution.get("durationSec") is not None:
        try:
            duration = float(execution.get("durationSec"))
        except (TypeError, ValueError):
            duration = float(fp["duration"])
        duration = max(5.0, min(600.0, duration))
    fight_targets = int(fp["targets"])
    cadence = mc["weaveCadenceFactor"] if hold_weave else 1.0
    delay_s = delay_ms / 1000.0

    cooldowns, triggered_until = {}, {}
    active_buffs, active_debuffs = [], []
    casts, skill_counts, skill_dmg = [], {}, {}
    t = 0.0
    total_dmg = burst_15s_dmg = 0.0
    mp_spent = mp_restored = 0.0
    weave_swings = 0
    surv_points = passives["survFlat"] * (duration / 15.0) + float(cs.get("defense") or 0) / 80.0 + float(cs.get("hp") or 0) / 250.0 + float(cs.get("block") or 0) / 40.0 + float((cs.get("pvpTolerancePct") if fp["id"] == "pvp" else cs.get("pveTolerancePct")) or 0) * 2.0
    cc_points = enmity_points = 0.0
    hp_stat = float(cs.get("hp") or 0.0) or 3500.0
    def_stat = float(cs.get("defense") or 0.0) or 4000.0
    block_stat = float(cs.get("block") or 0.0)
    tol_stat = float((cs.get("pvpTolerancePct") if fp["id"] == "pvp" else cs.get("pveTolerancePct")) or 0.0)
    eff_def_base = def_stat * (1.0 + passives["defPct"] / 100.0)
    base_mit = (1.0 + eff_def_base / 5000.0) * (1.0 + min(0.45, block_stat / 1800.0) * 0.35) / max(0.35, 1.0 - min(50.0, tol_stat) / 100.0)
    base_ehp = hp_stat * base_mit
    ehp_shield_heal = 0.0
    ehp_mit_sec = 0.0
    cross_cd_saved = {}
    # Pre-compute LMB basic cross-skill CD reduction rate (e.g. Vicious Strike -> -1s [Warding Strike] cooldown on hit)
    lmb_cross_cd_per_sec = {}
    if hold_weave and lmb_basic and lmb_basic in skill_map:
        _b_lv = int(((loadout or {}).get("Active") or {}).get(lmb_basic) or 1)
        _b_sel = spec_sel.get(lmb_basic) if lmb_basic in spec_sel else None
        _b_res = _resolve_skill_at_level(skill_map[lmb_basic], _b_lv, _b_sel, cc_immune)
        _sw_int = max(0.45, base_gcd / (1.0 + gear_speed / 100.0))
        for _tgt, _sec in (_b_res.get("crossCdRed") or []):
            lmb_cross_cd_per_sec[_tgt] = lmb_cross_cd_per_sec.get(_tgt, 0.0) + float(_sec) / _sw_int
    buff_intervals = []
    # Track each buff enabled by another skill separately: the aggregate uptime metric
    # merges unrelated buffs and can stay near 100% while one maintained buff is missing.
    _cu_map_sources = dict(castables)
    if lmb_basic and lmb_basic in skill_map:
        if hold_weave:
            if lmb_basic not in _cu_map_sources:
                _cu_map_sources[lmb_basic] = _b_res
        else:
            _cu_map_sources.pop(lmb_basic, None)
    _cu_targets = _cross_enabled_buffs(_cu_map_sources, fp["id"])
    _cu_intervals = {n: [] for n in _cu_targets}

    def mult(now):
        atk_b, dmg_b, crit_b, spd_b = passives["atkPct"], 0.0, passives["critPct"], passives["speedPct"]
        off = False
        for b in active_buffs:
            if b.get("start", 0.0) <= now < b["until"]:
                if b["stat"] == "attack_pct":
                    atk_b += b["valuePct"]; off = True
                elif b["stat"] == "dmg_pct":
                    dmg_b += b["valuePct"]; off = True
                elif b["stat"] == "crit_pct":
                    crit_b += b["valuePct"]; off = True
                elif b["stat"] == "critdmg_pct":
                    dmg_b += b["valuePct"] * 0.5; off = True
                elif b["stat"] == "speed_pct":
                    spd_b += b["valuePct"]
        for d in active_debuffs:
            if d.get("start", 0.0) <= now < d["until"]:
                if d["stat"] == "def_down_pct":
                    dmg_b += d["valuePct"] * 0.6; off = True
                elif d["stat"] == "dmg_taken_up_pct":
                    dmg_b += d["valuePct"]; off = True
        return (1.0 + atk_b / 100.0) * (1.0 + dmg_b / 100.0) * (1.0 + crit_b * 0.005), 1.0 + min(45.0, spd_b) / 100.0, off

    def source_active(src, now):
        return any(b["source"] == src and b["until"] > now + 0.5 for b in active_buffs) or \
            any(d["source"] == src and d["until"] > now + 0.5 for d in active_debuffs)

    def proc_state(sk, now):
        """returns (usable, is_proc)"""
        by = [b for b in (sk.get("triggeredBy") or []) if b != "Dodge"]
        if by and any(b in castables for b in by):
            if triggered_until.get(sk["name"], 0.0) < now - 0.01:
                return False, False
            return True, True
        return True, False

    def ready(name, now):
        if castables[name].get("ccDisabled"):
            return False, False
        if cooldowns.get(name, 0.0) > now + 0.01:
            return False, False
        return proc_state(castables[name], now)

    combo_idx = {}
    combo_stage_counts = {}

    def _combo_stage_skill(parent, stage_name):
        """Resolved stage skill scaled like castables (damage, MP)."""
        row = _combo_stage_row(ck, stage_name)
        if not row:
            return None
        lv = ((loadout or {}).get("Active") or {}).get(parent, 1)
        st = _resolve_skill_at_level(row, lv, None, cc_immune)
        st = dict(st)
        st["effDmg"] = float(st.get("effDmg") or 0) * static_dmg_mult
        st["mp"] = int(round(float(st.get("mp") or 0) * mp_cost_mult))
        return st

    def cast(name, now, is_proc, source, dmg_mult, spd_mult, off_active):
        nonlocal t, total_dmg, burst_15s_dmg, mp_spent, mp_restored, surv_points, cc_points, enmity_points, weave_swings, ehp_shield_heal, ehp_mit_sec
        sk = castables[name]
        combo_label = None
        if not is_proc and name in (CLASS_COMBO_CHAINS.get(ck) or {}):
            raw_parent = skill_map.get(name)
            lv_p = ((loadout or {}).get("Active") or {}).get(name, 1)
            sel_p = spec_sel.get(name) if name in spec_sel else None
            stages = combo_chain_for(ck, name, raw_parent, lv_p, sel_p)
            if len(stages) > 1:
                i = combo_idx.get(name, 0)
                stage_name = stages[i % len(stages)]
                combo_idx[name] = i + 1
                if stage_name != name:
                    stg = _combo_stage_skill(name, stage_name)
                    if stg:
                        # follow-up stage: its own damage / MP / targets, parent's cooldown rules
                        sk = dict(sk)
                        for fld in ("effDmg", "mp", "targets", "buffs", "debuffs", "stagger"):
                            if fld in stg:
                                sk[fld] = stg[fld]
                        sk["mpRestore"] = _basic_mp_restore(stg) if "estore" in (stg.get("desc") or "") else 0.0
                        combo_label = stage_name
                combo_stage_counts[stage_name] = combo_stage_counts.get(stage_name, 0) + 1
        cast_dur = max(0.45, (sk["castTime"] + base_gcd) / (spd_mult * (1.0 + gear_speed / 100.0))) * cadence + delay_s
        uses = sk["charges"] if is_proc else 1
        hit_targets = min(sk["targets"], fight_targets)
        skill_crit = min(95.0, crit_chance + float(sk.get("critBonus") or 0.0))
        crit_expected = 1.0 + (skill_crit / 100.0) * (crit_mult - 1.0)
        dmg = sk["effDmg"] * dmg_mult * hit_targets * uses * crit_expected
        dur = cast_dur * uses
        total_dmg += dmg
        if now < 15.0:
            burst_15s_dmg += dmg
        mp_spent += sk["mp"] * uses
        mp_restored += sk["mpRestore"] * uses
        for b in sk["buffs"]:
            bd = float(b.get("duration") or 8.0) * float(sk.get("buffDurMult") or 1.0) + float(sk.get("flatDurBonus") or 0.0)
            active_buffs.append({"stat": b["stat"], "valuePct": float(b.get("valuePct") or 10.0), "start": now, "until": now + bd, "source": name})
            if b["stat"] in TRACKED_BUFF_STATS:
                buff_intervals.append((now, min(duration, now + bd)))
            if b["stat"] in ("def_pct", "dmg_reduction_pct", "shield_hp_pct", "heal_hp_pct", "max_hp_pct"):
                bv = float(b.get("valuePct") or 10.0)
                surv_points += bv * 1.6
                eff_bd = min(bd, max(0.0, duration - now))
                if b["stat"] == "def_pct":
                    ehp_mit_sec += eff_bd * ((def_stat * (bv / 100.0)) / (5000.0 + eff_def_base))
                elif b["stat"] == "dmg_reduction_pct":
                    ehp_mit_sec += eff_bd * (bv / max(30.0, 100.0 - bv))
                elif b["stat"] == "max_hp_pct":
                    ehp_mit_sec += eff_bd * (bv / 100.0)
                elif b["stat"] in ("shield_hp_pct", "heal_hp_pct"):
                    ehp_shield_heal += hp_stat * (bv / 100.0) * base_mit
        if name in _cu_intervals:
            _cu_dur = _cu_targets[name][1][0]
            _cu_intervals[name].append((now, min(duration, now + _cu_dur)))
        for d in sk["debuffs"]:
            dd = float(d.get("duration") or 8.0)
            active_debuffs.append({"stat": d["stat"], "valuePct": float(d.get("valuePct") or 10.0), "start": now, "until": now + dd, "source": name})
            buff_intervals.append((now, min(duration, now + dd)))
        if not sk["buffs"] and not sk["debuffs"] and (float(sk.get("shieldBonus") or 0) > 0 or any(tg in (sk.get("tags") or []) for tg in ("buff", "shield", "taunt"))):
            win = min(12.0, max(6.0, float(sk.get("cooldown") or 8.0) * 0.5))
            active_buffs.append({"stat": "buff_window", "valuePct": 0.0, "start": now, "until": now + win, "source": name})
            buff_intervals.append((now, min(duration, now + win)))
        if sk["shieldBonus"] > 0:
            surv_points += sk["shieldBonus"] * 1.5
        dsp = sk.get("defSpec") or {}
        if dsp:
            if dsp.get("shieldHpPct"):
                ehp_shield_heal += hp_stat * (dsp["shieldHpPct"] / 100.0) * base_mit * uses
            if dsp.get("healHpPct"):
                ehp_shield_heal += hp_stat * (dsp["healHpPct"] / 100.0) * base_mit * uses
            if dsp.get("absorbHpPct"):
                ehp_shield_heal += hp_stat * (dsp["absorbHpPct"] / 100.0) * base_mit * uses * min(hit_targets, 2)
            spec_win = min(8.0 * float(sk.get("buffDurMult") or 1.0), max(0.0, duration - now))
            tol_v = dsp.get("tolPvpPct", 0.0) if fp["id"] == "pvp" else dsp.get("tolPvePct", 0.0)
            if tol_v > 0:
                ehp_mit_sec += spec_win * (tol_v / max(40.0, 100.0 - tol_v))
                surv_points += tol_v * 0.8
            if dsp.get("defPct", 0.0) > 0:
                ehp_mit_sec += spec_win * ((def_stat * (dsp["defPct"] / 100.0)) / (5000.0 + eff_def_base))
                surv_points += dsp["defPct"] * 1.2
            if dsp.get("blockFlat", 0.0) > 0:
                ehp_mit_sec += spec_win * (min(0.25, dsp["blockFlat"] / 1800.0) * 0.35)
                surv_points += dsp["blockFlat"] * 0.05
            if dsp.get("evasionFlat", 0.0) > 0:
                ehp_mit_sec += spec_win * (min(0.20, dsp["evasionFlat"] / 2000.0) * 0.45)
                surv_points += dsp["evasionFlat"] * 0.04
            if dsp.get("resistPct", 0.0) > 0:
                ehp_mit_sec += spec_win * (dsp["resistPct"] / 250.0)
                surv_points += dsp["resistPct"] * 0.4
        if "cc" in sk["tags"] or sk["ccBonus"] > 0:
            if not cc_immune:
                cc_points += 18.0 + sk["ccBonus"] * 8.0 + sk["stagger"] * 0.6
        if sk["enmity"]:
            enmity_points += (22.0 + dmg / 1200.0) * passives["enmityMult"]
        fired = []
        for r_name in sk["resets"]:
            if r_name in castables:
                cooldowns[r_name] = now
                fired.append(r_name)
        for _tgt, _sec in (sk.get("crossCdRed") or []):
            if _tgt in castables:
                cross_cd_saved[_tgt] = cross_cd_saved.get(_tgt, 0.0) + float(_sec) * uses
                if cooldowns.get(_tgt, 0.0) > now:
                    cooldowns[_tgt] = max(now, cooldowns[_tgt] - float(_sec) * uses)
        for _tgt, _prob in (sk.get("crossTriggers") or []):
            if _tgt in castables:
                triggered_until[_tgt] = max(triggered_until.get(_tgt, 0.0), now + 5.0)
                if cooldowns.get(_tgt, 0.0) > now:
                    cooldowns[_tgt] = max(now, cooldowns[_tgt] - 3.0 * float(_prob))
        for _tgt in (sk.get("crossAmps") or []):
            if _tgt in ((loadout or {}).get("Passive") or {}):
                _psk = skill_map.get(_tgt)
                if _psk:
                    _pdl = (_psk.get("desc") or "").lower()
                    _ptg = set(_psk.get("tags") or [])
                    if (_ptg & {"defensive", "shield", "heal"}) or any(w in _pdl for w in ("defense", "block", "hp", "shield")):
                        ehp_mit_sec += min(10.0, max(0.0, duration - now)) * 0.06
        for tr in sk["triggers"]:
            if tr in castables:
                triggered_until[tr] = now + 5.0
        if is_proc:
            triggered_until[name] = -1.0
            cooldowns[name] = now + max(sk["cooldown"], 1.0)
        elif sk["triggeredBy"] and not any(b in castables for b in sk["triggeredBy"] if b != "Dodge"):
            cooldowns[name] = now + max(sk["cooldown"], 12.0 if "Dodge" not in sk["triggeredBy"] else dur + 0.5)
        elif _is_stagger_window_skill(sk):
            # Boss stagger/exhaust windows only open briefly (~every 28-35s)
            cooldowns[name] = now + max(28.0, sk["cooldown"], dur + 0.5)
        else:
            _base_cd = max(sk["cooldown"], dur + 0.5)
            _lmb_r = lmb_cross_cd_per_sec.get(name, 0.0)
            if _lmb_r > 0 and sk["cooldown"] > 0:
                _base_cd = max(dur + 0.5, _base_cd / (1.0 + _lmb_r * 0.85))
            if sk.get("resetOnKill") and fight_targets >= 3 and _base_cd > 12.0:
                _base_cd = min(_base_cd, 12.0)
            cooldowns[name] = now + _base_cd
        skill_counts[name] = skill_counts.get(name, 0) + uses
        skill_dmg[name] = skill_dmg.get(name, 0.0) + dmg
        if now < 15.0:
            casts.append({
                "t": round(now, 1),
                "skill": (combo_label or name) + (" x%d" % uses if uses > 1 else ""),
                "baseSkill": combo_label or name,
                "category": sk["category"],
                "dmg": int(round(dmg)),
                "tags": sk["tags"][:3],
                "buffWindow": off_active or _is_offensive_buff(sk),
                "triggered": is_proc,
                "resets": fired,
                "source": source,
                "weave": hold_weave,
            })
        t = now + dur

    macro_step = 0
    guard = 0
    while t < duration - 0.05 and guard < max(400, int(duration * 12)):
        guard += 1
        dmg_mult, spd_mult, off_active = mult(t)
        chosen = None

        # 1) Manual override keys: evaluated in the user's exact rotationOrder priority queue,
        #    honoring per-skill timing rules (including between_procs nestling so proc-reset
        #    skills like Doom Shield never fire on opener and instead nestle between proc sets).
        def _between_procs_window_open(n, sk, now):
            r_targets = [r for r in (sk.get("resets") or []) if r in castables]
            p_targets = [p for p in (sk.get("triggers") or []) if p in castables]
            # Secondary proc triggers (e.g. Doom Shield -> Judgment while Shield Smite triggers Judgment):
            if p_targets:
                for p in p_targets:
                    # Do not waste if the proc is already open right now
                    if triggered_until.get(p, 0.0) > now - 0.01:
                        return False
                    primaries = [o for o, osk in castables.items() if o != n and p in (osk.get("triggers") or [])]
                    if primaries:
                        # Never open with the reset/secondary trigger before the initial proc set has fired!
                        if skill_counts.get(p, 0) == 0:
                            return False
                        # Wait until primary trigger(s) are on cooldown (so we nestle strictly between proc sets)
                        if any(cooldowns.get(pr, 0.0) <= now + 0.8 for pr in primaries):
                            return False
            # Cooldown-reset skills: never fire before target has been used & is actually on cooldown
            if r_targets:
                if all(skill_counts.get(r, 0) == 0 for r in r_targets):
                    return False
                if not any(cooldowns.get(r, 0.0) > now + 1.5 for r in r_targets):
                    return False
                if any(source_active(r, now) for r in r_targets):
                    return False
            return True

        for entry in rot_queue:
            n = entry["skill"]
            timing = entry["timing"]
            if timing == "hold":
                continue
            ok, is_proc = ready(n, t)
            if not ok:
                continue
            sk = castables[n]
            tracked = _is_tracked_effect(sk)
            if timing == "after_opener" and t < 2.5:
                continue
            if timing == "between_procs":
                if not _between_procs_window_open(n, sk, t):
                    continue
            else:
                if (_is_offensive_buff(sk) or tracked) and source_active(n, t):
                    continue
                if sk["triggers"] and any(triggered_until.get(x, 0.0) > t for x in sk["triggers"]):
                    continue
            chosen = (n, is_proc, "manual")
            break

        # 2) RMB (Macro) held: cycle macro steps in order. Each step runs its whole skill
        #    chain column and casts the first ready skill in that column (top first).
        #    Steps whose column has nothing ready are skipped; the next step follows.
        if chosen is None and macro_lines:
            n_steps = len(macro_lines)
            for k in range(n_steps):
                idx = (macro_step + k) % n_steps
                for n in macro_lines[idx]:
                    if hold_weave and n == lmb_basic:
                        continue  # the basic attack is already being woven by held LMB
                    ok, is_proc = ready(n, t)
                    if not ok:
                        continue
                    sk = castables[n]
                    if _is_offensive_buff(sk) and source_active(n, t) and sk["effDmg"] <= 0:
                        continue
                    chosen = (n, is_proc, "macro")
                    break
                if chosen:
                    macro_step = (idx + 1) % n_steps
                    break

        if chosen is None:
            # Nothing ready in any RMB macro column or manual key: wait for the next cooldown.
            waits = [v for v in cooldowns.values() if v > t + 0.01]
            t = min(waits) if waits else t + 0.5
            continue

        cast(chosen[0], t, chosen[1], chosen[2], dmg_mult, spd_mult, off_active)

    # LMB held = perma-bound basic auto-attack woven between macro casts (damage + MP restore).
    auto_swings = 0
    auto_dmg_total = 0.0
    auto_mp_total = 0.0
    basic_raw = skill_map.get(lmb_basic) if lmb_basic else None
    if hold_weave and basic_raw:
        b_lv = ((loadout or {}).get("Active") or {}).get(lmb_basic, 1)
        _bsel = spec_sel.get(lmb_basic) if lmb_basic in spec_sel else None
        basic = _resolve_skill_at_level(basic_raw, b_lv, _bsel, cc_immune)
        b_crit = 1.0 + (crit_chance / 100.0) * (crit_mult - 1.0)
        b_targets = min(int(basic["targets"] or 1), fight_targets)
        swing_interval = max(0.45, base_gcd / (1.0 + gear_speed / 100.0))
        b_mp = _basic_mp_restore(basic_raw)
        lmb_stages = combo_chain_for(ck, lmb_basic, basic_raw, b_lv, _bsel)
        lmb_stage_info = []
        for sn in lmb_stages:
            if sn == lmb_basic:
                lmb_stage_info.append((sn, basic["effDmg"] * static_dmg_mult, b_targets, b_mp))
            else:
                stg = _combo_stage_skill(lmb_basic, sn)
                if stg:
                    lmb_stage_info.append((sn, float(stg["effDmg"]), min(int(stg.get("targets") or 1), fight_targets),
                                           _basic_mp_restore(stg) if "estore" in (stg.get("desc") or "") else 0.0))
        if not lmb_stage_info:
            lmb_stage_info = [(lmb_basic, basic["effDmg"] * static_dmg_mult, b_targets, b_mp)]
        st = swing_interval * 0.5
        while st < duration:
            dm, _sm, off_b = mult(st)
            sn, s_dmg, s_targets, s_mp = lmb_stage_info[auto_swings % len(lmb_stage_info)]
            sd = s_dmg * dm * s_targets * b_crit
            auto_dmg_total += sd
            auto_mp_total += s_mp
            auto_swings += 1
            combo_stage_counts[sn] = combo_stage_counts.get(sn, 0) + 1
            if st < 15.0:
                burst_15s_dmg += sd
            st += swing_interval
        total_dmg += auto_dmg_total
        mp_restored += auto_mp_total
        weave_swings = auto_swings
        skill_counts["LMB Auto-Attack"] = auto_swings
        skill_dmg["LMB Auto-Attack"] = auto_dmg_total

    # Manual defensives / heals / CC / taunts contribute utility without being macro-spammed.
    for n in manual_names:
        sk = castables[n]
        if sk.get("ccDisabled"):
            continue
        role = manual_roles.get(n)
        _raw_cd = max(6.0, float(sk["cooldown"] or 6.0))
        _cd_rate = lmb_cross_cd_per_sec.get(n, 0.0) + cross_cd_saved.get(n, 0.0) / max(1.0, duration)
        eff_cd = max(4.0, _raw_cd / (1.0 + _cd_rate * 0.85)) if _cd_rate > 0 else _raw_cd
        uses_possible = duration / eff_cd
        already_cast = skill_counts.get(n, 0) > 0
        if role in ("Defensive", "Heal") or any(tg in sk["tags"] for tg in ("shield", "heal", "defensive")) or any(b.get("stat") in ("def_pct", "dmg_reduction_pct", "shield_hp_pct", "heal_hp_pct", "max_hp_pct") for b in (sk.get("buffs") or [])):
            lv_f = 0.65 + 0.035 * min(int(sk.get("level") or 1), 30)
            surv_points += (10.0 * lv_f + sk["shieldBonus"] * 1.2 + sk["survBonus"] * 4.0) * min(uses_possible, 5.0) * 0.6
            if not already_cast:
                m_uses = min(uses_possible * 0.65, max(1.0, duration / 12.0))
                had_buff = False
                for b in sk.get("buffs") or []:
                    if b["stat"] in ("def_pct", "dmg_reduction_pct", "shield_hp_pct", "heal_hp_pct", "max_hp_pct"):
                        had_buff = True
                        bv = float(b.get("valuePct") or 10.0)
                        bd = float(b.get("duration") or 8.0) * float(sk.get("buffDurMult") or 1.0) + float(sk.get("flatDurBonus") or 0.0)
                        up_s = min(duration, bd * m_uses)
                        if b["stat"] == "def_pct":
                            ehp_mit_sec += up_s * ((def_stat * (bv / 100.0)) / (5000.0 + eff_def_base))
                        elif b["stat"] == "dmg_reduction_pct":
                            ehp_mit_sec += up_s * (bv / max(30.0, 100.0 - bv))
                        elif b["stat"] == "max_hp_pct":
                            ehp_mit_sec += up_s * (bv / 100.0)
                        elif b["stat"] in ("shield_hp_pct", "heal_hp_pct"):
                            ehp_shield_heal += hp_stat * (bv / 100.0) * base_mit * m_uses
                if not had_buff:
                    base_val = 12.0 * lv_f
                    if "shield" in sk["tags"] or "heal" in sk["tags"]:
                        ehp_shield_heal += hp_stat * (base_val / 100.0) * base_mit * m_uses
                    else:
                        up_s = min(duration, 8.0 * float(sk.get("buffDurMult") or 1.0) * m_uses)
                        ehp_mit_sec += up_s * (base_val / 100.0)
                dsp = sk.get("defSpec") or {}
                if dsp:
                    if dsp.get("shieldHpPct"):
                        ehp_shield_heal += hp_stat * (dsp["shieldHpPct"] / 100.0) * base_mit * m_uses
                    if dsp.get("healHpPct"):
                        ehp_shield_heal += hp_stat * (dsp["healHpPct"] / 100.0) * base_mit * m_uses
                    if dsp.get("absorbHpPct"):
                        ehp_shield_heal += hp_stat * (dsp["absorbHpPct"] / 100.0) * base_mit * m_uses
                    sp_up = min(duration, 8.0 * float(sk.get("buffDurMult") or 1.0) * m_uses)
                    tol_v = dsp.get("tolPvpPct", 0.0) if fp["id"] == "pvp" else dsp.get("tolPvePct", 0.0)
                    if tol_v > 0:
                        ehp_mit_sec += sp_up * (tol_v / max(40.0, 100.0 - tol_v))
                    if dsp.get("defPct", 0.0) > 0:
                        ehp_mit_sec += sp_up * ((def_stat * (dsp["defPct"] / 100.0)) / (5000.0 + eff_def_base))
                    if dsp.get("blockFlat", 0.0) > 0:
                        ehp_mit_sec += sp_up * (min(0.25, dsp["blockFlat"] / 1800.0) * 0.35)
                    if dsp.get("evasionFlat", 0.0) > 0:
                        ehp_mit_sec += sp_up * (min(0.20, dsp["evasionFlat"] / 2000.0) * 0.45)
                    if dsp.get("resistPct", 0.0) > 0:
                        ehp_mit_sec += sp_up * (dsp["resistPct"] / 250.0)
        if role in ("CC", "Taunt") or "cc" in sk["tags"]:
            if not cc_immune:
                cc_points += (8.0 + sk["stagger"] * 0.4) * min(uses_possible, 4.0) * 0.5
        if sk["enmity"] and skill_counts.get(n, 0) == 0:
            enmity_points += 10.0 * min(uses_possible, 4.0) * 0.5 * passives["enmityMult"]

    buff_intervals.sort()
    merged = []
    for s, e in buff_intervals:
        if not merged or s > merged[-1][1]:
            merged.append([s, e])
        else:
            merged[-1][1] = max(merged[-1][1], e)
    buff_uptime_pct = round(min(100.0, 100.0 * sum(e - s for s, e in merged) / max(1.0, duration)), 1)

    cross_buff_uptime = {}
    cross_buff_def = 0.0
    cross_buff_off = 0.0
    for _n, (_sources, (_dur0, _strength, _defensive)) in _cu_targets.items():
        _iv = sorted(_cu_intervals[_n])
        if not _iv:
            continue
        # Only credit a reduction if its source actually acted during this fight.
        if not any((src == lmb_basic and hold_weave) or skill_counts.get(src, 0) > 0 for src in _sources):
            continue
        _covered = 0.0
        _end = -1.0
        for _a, _b in _iv:
            if _b > _end:
                _covered += _b - max(_a, _end)
                _end = _b
        _actual = min(1.0, _covered / max(1.0, duration))
        _cd0 = float(castables[_n].get("cooldown") or 0)
        _base_cov = _periodic_coverage(_cd0, _dur0, duration)
        _rate = lmb_cross_cd_per_sec.get(_n, 0.0)
        _other = 0.0
        for _src in _sources:
            if _src != lmb_basic:
                for _tgt, _sec in (_cu_map_sources[_src].get("crossCdRed") or []):
                    if _tgt == _n:
                        _other += float(_sec) * float(skill_counts.get(_src, 0)) / max(1.0, duration)
        _eff_cd = max(4.0, _cd0 / (1.0 + (_rate + _other) * 0.85)) if (_rate + _other) > 0 else _cd0
        _available = _periodic_coverage(_eff_cd, _dur0, duration)
        # Value both the uptime actually recorded and the uptime the reduced cooldown makes
        # available. A maintained buff can be delayed by higher rows in the current chain;
        # that should not erase the specialty's value. Never-cast buffs get no credit above.
        _gain = 0.5 * max(0.0, _actual - _base_cov) + 0.5 * max(0.0, _available - _base_cov)
        cross_buff_uptime[_n] = round(100.0 * _actual, 1)
        if _defensive:
            cross_buff_def += _gain * _strength
        else:
            cross_buff_off += _gain * _strength

    sustained_dps = int(round(total_dmg / max(1.0, duration)))
    burst_15s = int(round(burst_15s_dmg))
    surv_cc_score = int(round((surv_points + cc_points + enmity_points) / max(1.0, duration / 15.0)))
    tankiness_score = int(round(base_ehp * (1.0 + ehp_mit_sec / max(1.0, duration)) + ehp_shield_heal / max(1.0, duration / 15.0)))
    mp_net = round(base_mp_regen + passives["mpRegen"] + (mp_restored - mp_spent) / max(1.0, duration), 1)
    mp_status = "Sustainable" if mp_net >= 0 else ("Tight" if mp_net >= -15 else "OOM Risk")

    rules = []
    manual_off = [n for n in manual_names if skill_counts.get(n, 0) > 0]
    if manual_off:
        rules.append("Press manual keys on purpose: %s." % ", ".join(manual_off[:3]))
    for ln in setup["lines"]:
        if ln["skills"]:
            rules.append("RMB (Macro) %s = Key %s chain: %s." % (ln["slotLabel"], ln.get("key", "?"), " > ".join(ln["skills"])))
    if hold_weave:
        rules.append("Hold LMB (Auto-Attack) + RMB (Macro): LMB weaves %s between macro casts and restores MP (%dms delay)." % (lmb_basic or "basic attacks", delay_ms))
    else:
        rules.append("RMB (Macro) only, LMB auto-attack not held: no auto-attack weave and no LMB MP restore.")
    held = [m["name"] for m in setup["manualKeys"] if m["name"] not in manual_off]
    if held:
        rules.append("Keep %s for defense, heals, or situational moments." % ", ".join(held[:3]))
    if mp_status != "Sustainable":
        rules.append("MP sustain is %s (%+.1f MP/s)%s." % (mp_status.lower(), mp_net, "" if hold_weave else " - hold LMB (Auto-Attack) with RMB (Macro) to recover MP"))

    top_dmg = sorted([(n, d) for n, d in skill_dmg.items() if d > 0], key=lambda x: -x[1])
    return {
        "fightProfile": fp["id"],
        "fightLabel": fp["label"],
        "duration": duration,
        "targets": fight_targets,
        "ccImmune": cc_immune,
        "totalDamage": int(round(total_dmg)),
        "metrics": {
            "sustainedDps": sustained_dps,
            "totalDamage": int(round(total_dmg)),
            "burst15s": burst_15s,
            "buffUptimePct": buff_uptime_pct,
            "crossBuffUptime": cross_buff_uptime,
            "crossBuffDefenseValue": round(cross_buff_def, 5),
            "crossBuffOffenseValue": round(cross_buff_off, 5),
            "survCcScore": surv_cc_score,
            "tankinessScore": tankiness_score,
            "mpNetPerSec": mp_net,
            "mpStatus": mp_status,
            "weaveSwings": weave_swings,
            "autoAttackSwings": auto_swings,
            "autoAttackDmg": int(round(auto_dmg_total)),
            "autoAttackMpRestored": int(round(auto_mp_total)),
            "lmbBasic": lmb_basic,
            "comboStages": dict(combo_stage_counts),
            "lmbCombo": [x[0] for x in lmb_stage_info] if hold_weave and basic_raw else [],
        },
        "opener": casts[:18],
        "priorityOrder": rules[:7],
        "topContributors": [
            {"skill": n, "casts": skill_counts.get(n, 0), "dmg": int(round(d)),
             "sharePct": round(100.0 * d / max(1.0, total_dmg), 1)}
            for n, d in top_dmg[:6]
        ],
        "skillCounts": dict(skill_counts),
        "skillShares": {n: round(100.0 * d / max(1.0, total_dmg), 1) for n, d in skill_dmg.items()},
        "macroSetup": setup,
        "execution": {"holdLmbRmb": hold_weave, "macroDelayMs": delay_ms},
    }


def build_meta_loadout(class_key, goals=None, fight_profile_id="single_target", ref_levels=None):
    ck = _norm_class_key(class_key)
    goals_set = set(goals or [])
    fp = FIGHT_PROFILES.get(fight_profile_id) or FIGHT_PROFILES["single_target"]
    bench_cls = (BENCH.get("classes") or {}).get(ck) or {}
    skill_map, all_skills = _class_skill_map(ck)
    ref_levels = ref_levels or {}

    bench_active = bench_cls.get("activeSkills") or {}
    bench_passive = bench_cls.get("passiveSkills") or {}
    bench_stigma = bench_cls.get("stigmaAvgLevels") or {}

    def _score_skill(sk, cat):
        name = sk["name"]
        b_dict = bench_active if cat == "Active" else (bench_passive if cat == "Passive" else bench_stigma)
        b_entry = b_dict.get(name)
        if isinstance(b_entry, dict):
            adoption = float(b_entry.get("adoptionPct") or b_entry.get("pct") or 55.0)
        elif isinstance(b_entry, (int, float)):
            adoption = float(b_entry) * 3.5 if b_entry <= 25 else float(b_entry)
        else:
            adoption = 12.0
        if _is_cc_break_skill(sk):
            return -1000.0
        if "chain_stage" in (sk.get("tags") or []):
            return -2000.0
        score = adoption * 1.4
        if "defaultPriority" in sk and not b_entry:
            score += float(sk["defaultPriority"])
        if ("tank" in goals_set or fp["id"] == "tank") and sk.get("defaultTankPriority"):
            score += float(sk["defaultTankPriority"])
        tags = set(sk.get("tags") or [])
        if fp["id"] == "aoe" and "aoe" in tags:
            score += 35.0
        if fp["id"] == "burst" and ("burst" in tags or "buff" in tags or "chain_trigger" in tags or "chain_proc" in tags):
            score += 30.0
        if fp["id"] == "tank" or "tank" in goals_set:
            if any(t in tags for t in ("shield", "defensive", "enmity", "heal")):
                score += 40.0
        if fp["id"] == "pvp" or "pvp" in goals_set:
            if any(t in tags for t in ("cc", "mobility", "shield", "cleanse", "burst")):
                score += 38.0
        if "dps" in goals_set and ("burst" in tags or "buff" in tags or "debuff" in tags or sk.get("damageBase", 0) > 4500):
            score += 22.0
        return score

    def _default_lv(name, cat):
        k = skill_level_key(cat, name)
        if k in ref_levels:
            return int(ref_levels[k])
        b_dict = bench_active if cat == "Active" else (bench_passive if cat == "Passive" else bench_stigma)
        b_entry = b_dict.get(name)
        avg_lv = b_entry.get("avgLv") or b_entry.get("targetLv") if isinstance(b_entry, dict) else (b_entry if isinstance(b_entry, (int, float)) and 1 <= b_entry <= 20 else None)
        if avg_lv:
            return max(1, min(20, int(round(float(avg_lv)))))
        return 16 if cat == "Active" else (12 if cat == "Passive" else 15)

    out = {"Active": {}, "Passive": {}, "Dp": {}}
    limits = {"Active": 9, "Passive": 7, "Dp": 4}
    published_slots = [int(s.get("defaultStigmaSlots") or 0) for s in all_skills]
    if published_slots and max(published_slots) > 0:
        limits["Dp"] = max(published_slots)
    for cat in ("Active", "Passive", "Dp"):
        cands = [s for s in all_skills if s.get("category") == cat]
        cands.sort(key=lambda s: -_score_skill(s, cat))
        chosen = cands[:limits[cat]]
        # Ensure chain triggers are paired with their procs if one was chosen
        chosen_names = {s["name"] for s in chosen}
        for s in list(chosen):
            for tr in (s.get("triggers") or []) + (s.get("triggeredBy") or []):
                if tr in skill_map and "chain_stage" not in (skill_map[tr].get("tags") or []) and skill_map[tr].get("category") == cat and tr not in chosen_names and len(chosen) < limits[cat] + 1:
                    chosen.append(skill_map[tr])
                    chosen_names.add(tr)
        for s in chosen:
            out[cat][s["name"]] = _default_lv(s["name"], cat)
    return out


def compute_skill_breakpoints(class_key, loadout, fight_profile_id="single_target", goals=None, execution=None, combat_stats=None):
    ck = _norm_class_key(class_key)
    skill_map, _ = _class_skill_map(ck)
    base_sim = simulate_rotation(ck, loadout, fight_profile_id, goals, execution, combat_stats)
    base_dps = max(1, base_sim["metrics"]["sustainedDps"])
    base_burst = max(1, base_sim["metrics"]["burst15s"])
    base_surv = max(1, base_sim["metrics"]["survCcScore"])

    candidates = []
    for cat in ("Active", "Dp", "Passive"):
        for name, cur_lv in ((loadout or {}).get(cat) or {}).items():
            sk = skill_map.get(name)
            if not sk:
                continue
            cur_lv = int(cur_lv or 1)
            next_specs = [sp for sp in (sk.get("specialties") or []) if int(sp.get("level") or 0) > cur_lv]
            if not next_specs:
                continue
            _bp_immune = bool((FIGHT_PROFILES.get(fight_profile_id) or FIGHT_PROFILES["single_target"]).get("ccImmune"))
            if _bp_immune:
                if _is_cc_only_skill(sk):
                    continue
                next_specs = [sp for sp in next_specs if not _spec_option_dead_vs_cc_immune(sp)]
                if not next_specs:
                    continue
            next_lv = min(int(sp["level"]) for sp in next_specs)
            spec_texts = [sp["text"] for sp in next_specs if int(sp["level"]) == next_lv]
            # Simulate bumping this skill to next_lv
            test_loadout = {c: dict(v) for c, v in loadout.items()}
            test_loadout[cat][name] = next_lv
            t_sim = simulate_rotation(ck, test_loadout, fight_profile_id, goals, execution, combat_stats)
            dps_pct = round(100.0 * (t_sim["metrics"]["sustainedDps"] - base_dps) / base_dps, 1)
            burst_pct = round(100.0 * (t_sim["metrics"]["burst15s"] - base_burst) / base_burst, 1)
            surv_pct = round(100.0 * (t_sim["metrics"]["survCcScore"] - base_surv) / base_surv, 1)
            lv_gap = max(1, next_lv - cur_lv)
            impact = (dps_pct * 1.4 + burst_pct * 0.7 + surv_pct * 0.5 + 3.0) / (1.0 + 0.12 * lv_gap)
            candidates.append({
                "skill": name,
                "category": cat,
                "currentLevel": cur_lv,
                "targetLevel": next_lv,
                "levelsNeeded": lv_gap,
                "dpsDeltaPct": dps_pct,
                "burstDeltaPct": burst_pct,
                "survDeltaPct": surv_pct,
                "impactScore": round(impact, 2),
                "specialty": " · ".join(spec_texts[:2]),
            })
    candidates.sort(key=lambda x: -x["impactScore"])
    return candidates[:5]


def compare_simulations(custom_sim, meta_sim):
    cm = custom_sim["metrics"]
    mm = meta_sim["metrics"]

    def _pct(c, m):
        if m <= 0:
            return 0.0 if c <= 0 else 100.0
        return round(100.0 * (c - m) / m, 1)

    dps_delta = _pct(cm["sustainedDps"], mm["sustainedDps"])
    burst_delta = _pct(cm["burst15s"], mm["burst15s"])
    buff_delta = round(cm["buffUptimePct"] - mm["buffUptimePct"], 1)
    surv_delta = _pct(cm["survCcScore"], mm["survCcScore"])
    mp_delta = round(cm["mpNetPerSec"] - mm["mpNetPerSec"], 1)

    notes = []
    if dps_delta >= 2.0:
        notes.append("Wins on sustained DPS (%+.1f%% vs Meta) for this fight profile." % dps_delta)
    elif dps_delta <= -2.0:
        notes.append("Trades %.1f%% sustained DPS vs Meta." % abs(dps_delta))
    else:
        notes.append("Matches Meta sustained DPS (%+.1f%%)." % dps_delta)

    if burst_delta >= 3.0:
        notes.append("Stronger 15s burst window (%+.1f%% vs Meta)." % burst_delta)
    elif burst_delta <= -3.0:
        notes.append("Lower 15s burst (%+.1f%% vs Meta) — check offensive buff alignment." % burst_delta)

    if surv_delta >= 5.0:
        notes.append("Higher survivability / CC / enmity utility (%+.1f%% vs Meta)." % surv_delta)
    elif surv_delta <= -5.0:
        notes.append("Lighter defensive / CC toolkit (%+.1f%% vs Meta)." % surv_delta)

    if cm["mpStatus"] == "OOM Risk":
        notes.append("MP sustain warning (%+.1f MP/s) — add an MP-restore specialty or lower-cost filler." % cm["mpNetPerSec"])
    elif mp_delta >= 8.0:
        notes.append("More comfortable MP economy (%+.1f MP/s vs Meta)." % mp_delta)

    return {
        "dpsDeltaPct": dps_delta,
        "burstDeltaPct": burst_delta,
        "buffUptimeDeltaPts": buff_delta,
        "survCcDeltaPct": surv_delta,
        "mpDeltaPerSec": mp_delta,
        "notes": notes[:4],
    }


def _loadout_from_profile(prof, class_key):
    ck = _norm_class_key(class_key)
    skill_map, _ = _class_skill_map(ck)
    loadout = {"Active": {}, "Passive": {}, "Dp": {}}
    ref_levels = {}
    if not prof or not prof.get("history"):
        return loadout, ref_levels
    snap = prof["history"][-1]
    snap_view, _ = apply_skill_levels(snap, prof)
    snap_view, _ = apply_stigma_max(snap_view, prof)
    if snap_view.get("_stigmasMaxed"):
        manual = ((prof.get("overrides") or {}).get("skillLevels") or {})
        for sk in snap_view.get("skills") or []:
            if sk.get("category") == "Dp" and skill_level_key("Dp", sk.get("name")) in manual:
                sk["level"] = manual[skill_level_key("Dp", sk.get("name"))]
    ovs = (prof.get("overrides") or {})
    for sk in snap_view.get("skills") or []:
        cat = sk.get("category")
        name = sk.get("name")
        raw_lv = sk.get("level")
        lv = int(raw_lv) if isinstance(raw_lv, (int, float)) else 1
        if cat in ("Active", "Passive", "Dp") and name in skill_map:
            ref_levels[skill_level_key(cat, name)] = lv
    for cat in ("Active", "Passive", "Dp"):
        key = ACTIVE_KEYS.get(cat)
        stored = ovs.get(key)
        active_names = [n for n in stored if isinstance(n, str)] if isinstance(stored, list) else default_active_names(snap_view, cat)
        for n in active_names:
            if n in skill_map:
                lv_n = ref_levels.get(skill_level_key(cat, n), 12)
                if lv_n <= 0:
                    continue  # unacquired (Lv. 0) entries are not slotted
                loadout[cat][n] = lv_n
    return loadout, ref_levels


def _sim_score(sim, fight_profile_id, goals=None):
    m = sim["metrics"]
    w = dict((FIGHT_PROFILES.get(fight_profile_id) or FIGHT_PROFILES["single_target"]).get("weights") or {})
    goals = set(goals or [])
    if "dps" in goals:
        w["dps"] = w.get("dps", 1.0) + 0.3
    if goals & {"tank", "tankiness", "survival", "pve_tank"}:
        w["surv"] = w.get("surv", 0.2) + 0.45
    dps = float(m.get("sustainedDps") or 0)
    burst = float(m.get("burst15s") or 0) / 15.0
    surv = float(m.get("survCcScore") or 0)
    tank = float(m.get("tankinessScore") or 0)
    up = float(m.get("buffUptimePct") or 0)
    mp = float(m.get("mpNetPerSec") or 0)
    score = dps * w.get("dps", 1.0) + burst * w.get("burst", 0.3) * 0.5 + tank * w.get("surv", 0.2) * 1.6 + surv * w.get("surv", 0.2) * 2.0 + up * 4.0
    if mp < 0:
        score += mp * 30.0
    cu_def = float(m.get("crossBuffDefenseValue") or 0.0)
    cu_off = float(m.get("crossBuffOffenseValue") or 0.0)
    if cu_def or cu_off:
        # Continuous coverage from a buff maintained by another skill matters in every build.
        # Offensive buffs already contribute some value through simulated damage.
        def_weight = 0.55 + 0.45 * min(1.0, w.get("surv", 0.2))
        off_weight = 0.25
        score += max(0.0, score) * (cu_def * def_weight + cu_off * off_weight)
    return score


def _spec_combos(sk, level):
    import itertools
    opts = sk.get("specialties") or []
    slots = specialty_slot_count(level)
    unlocked = [i + 1 for i, sp in enumerate(opts) if specialty_option_unlocked(sp, level)]
    combos = [()]
    for k in range(1, min(slots, len(unlocked)) + 1):
        combos.extend(itertools.combinations(unlocked, k))
    return [list(c) for c in combos]




_CC_TERM = (
    r"(?:stuns?|stunned|stunning|knock(?:s|ed)?[ -]?(?:down|back)|airborne|roots?|rooted|"
    r"fear(?:ed)?|knock(?:s|ed)? back|paralyz\w*|paralys\w*|freez\w*|frozen|sleep\w*|polymorph\w*|"
    r"seal(?:s|ed)?|silenc\w*|blind(?:s|ed)?|slow(?:s|ed)?|pull(?:s|ed|ing)?|frost|grab|"
    r"immobiliz\w*|crowd[ -]control|impact-type|frost|grab)"
)
_CC_TERM_RE = re.compile(r"\b" + _CC_TERM + r"\b", re.I)
_CC_TARGET_RE = re.compile(r"\b(?:targets?|enem(?:y|ies))\s+(?:afflicted|inflicted|affected)\s+with\s+([^.,;]+)", re.I)
_CC_RES_DOWN_RE = re.compile(
    r"(?:-\s*\d+(?:\.\d+)?\s*%|\b(?:reduc\w*|decreas\w*|lower\w*))[^.]{0,40}"
    r"\b(?:impact-type|mental-type|ailment-type|status effect)\b[^.]{0,20}\bresist", re.I)
_CC_CHANCE_RE = re.compile(
    r"\b(?:status effect|impact-type|mental-type|ailment-type|crowd control|cc)"
    r"(?:(?:\s*,\s*|\s+and\s+|\s+)(?:impact-type|mental-type|ailment-type))*\s+chance", re.I)


def _spec_option_dead_vs_cc_immune(sp):
    """True when a Specialty option only applies or improves crowd control, or only works on a
    crowd-controlled target. Bracketed skill names and defenses against incoming CC are ignored."""
    txt = (sp.get("text") or "")
    low = re.sub(r"\[[^\]]*\]", " ", txt).lower()
    if "incapacitated immunity" in low:
        return False
    if _CC_RES_DOWN_RE.search(low):
        return True
    if _CC_CHANCE_RE.search(low):
        return False if re.search(r"\b(?:damage|cooldown|restores|heals)\b", low) else True
    # Preserve existing handling of self-triggered reactions to incoming CC.
    if re.search(r"\btriggers?\b.*\bwhen afflicted with", low):
        return True
    if "resist" in low or "immunity" in low or re.search(r"\bremoves?\b.*\bfrom the caster\b", low):
        return False
    if "stagger" in low:
        # Effects that also work during Stagger still help against bosses.
        if not re.search(r"\bstagger gauge\b", low):
            return False
    if re.search(r"\b(?:when|while|if|after)\b[^.]{0,40}\bpolymorph", low):
        return True
    if re.search(r"\b(?:impact|mental|ailment)-type status targets?\b", low):
        return True
    et = (sp.get("effect") or {}).get("type")
    has_cc = bool(_CC_TERM_RE.search(low))
    if re.search(r"\b(?:afflicted|inflicted|affected)\s+with\b", low) and has_cc:
        return True
    if has_cc and re.search(r"\bon\s+(?:" + _CC_TERM + r")\s+targets\b", low):
        return True
    if not has_cc:
        return False
    # Mixed specialties retain their independent damage, AoE, healing, or cooldown effect.
    remaining = re.sub(r"\b" + _CC_TERM + r"\b", " ", low)
    if re.search(r"\b(?:damage|cooldown|mp|multi-hit|absorb\w*|heal\w*|shield|defen[cs]e|block|restores?)\b", remaining):
        return False
    if re.search(r"\b(?:changes? to|becomes?)\s+(?:an?\s+)?aoe\b", remaining):
        return False
    return True


@_cc_functools.lru_cache(maxsize=4096)
def _cc_only_description(desc, category=""):
    low = re.sub(r"\[[^\]]*\]", " ", desc or "").lower()
    if not low:
        return False
    if re.match(r"\s*polymorphs\b", low):
        return True
    if "incapacitated immunity" in low:
        # These skills explicitly retain an alternative use against CC-immune targets.
        return False
    for sent in re.split(r"(?<=[.!?])\s+", low):
        mt = _CC_TARGET_RE.search(sent)
        if not mt:
            continue
        cond = re.split(r"\b(?:within|and|dealing|with)\b", mt.group(1))[0]
        alternatives = [x.strip() for x in re.split(r"\bor\b", cond) if x.strip()]
        if not alternatives or not all(_CC_TERM_RE.search(x) for x in alternatives):
            continue
        prefix = sent[:mt.start()]
        # A skill whose main damage is unconditional keeps that damage.
        if re.search(r"\b(?:deals?|strikes?)\b.*\bto an? (?:target|enemy)\b.*\b(?:chance to )?(?:inflict|apply)", prefix):
            continue
        if re.search(r"\b(?:more damage|increases damage|additional damage|lands as)\b", prefix):
            continue
        if re.search(r"\binflict\w*\b", prefix) and not re.search(r"\bdeal", prefix):
            continue
        if re.search(r"\bchance to inflict\b", prefix) and re.search(r"\bdeals?\b", prefix[:prefix.find("chance")]):
            continue
        return True
    # Pure control skills have no independent damage, healing, defense, or buff.
    if re.match(r"\s*(?:stuns?|knocks? down|roots?|inflicts?|has a \d+(?:\.\d+)?% chance to inflict)\b", low):
        if _CC_TERM_RE.search(low) and not re.search(
            r"\b(?:deals?|damage|restores?|heals?|shield|grants?|attack|defense|taunt\w*|stagger gauge)\b", low):
            return True
    if category == "Passive" and _CC_CHANCE_RE.search(low):
        rest = _CC_CHANCE_RE.sub(" ", low)
        if not re.search(
            r"\b(?:damage|attack|restores?|heals?|shield|defense|defen[cs]e|resists?|double|critical|crit\w*|"
            r"speed|hp|mp|tolerance|cooldown|block|accuracy)\b", rest):
            return True
    return False


def _is_cc_only_skill(sk):
    if not isinstance(sk, dict):
        return False
    return _cc_only_description(sk.get("desc") or "", sk.get("category") or "")


def _goals_allow_cc(goals):
    """Gear, Daevanion, and roadmap default to boss/PvE. Only the PvP goal includes CC-able targets."""
    return "pvp" in (goals or [])


def _is_cc_stat(name):
    low = str(name or "").strip().lower()
    low = re.sub(r"^(?:pve|pvp|boss)\s+", "", low)
    if re.search(r"resist|immun", low):
        return False
    return bool(re.fullmatch(
        r"(?:status effect|impact(?:-type)?|mental(?:-type)?|ailment(?:-type)?|crowd control|cc|"
        r"stun|knockdown|root|seal|fear|paralyze)\s*(?:chance|accuracy|duration|power|penetration)(?: bonus)?", low)) or low in ("cc", "crowd control")


def _remove_cc_only_from_layout(ck, lay, cc_immune):
    """Move skills that require a crowd-controlled target off the optimal boss layout."""
    if not cc_immune:
        return lay
    sm, _ = _class_skill_map(ck)
    dead = lambda n: isinstance(n, str) and _is_cc_only_skill(sm.get(n))
    if not any(dead(n) for col in (lay.get("keys") or {}).values() for n in (col or [])):
        return lay
    out = json.loads(json.dumps(lay))
    un = list(out.get("unassigned") or [])
    for k, col in (out.get("keys") or {}).items():
        keep = []
        for n in col or []:
            if dead(n):
                if n not in un:
                    un.append(n)
            else:
                keep.append(n)
        out["keys"][k] = keep
    out["macroKeys"] = [k for k in out.get("macroKeys") or [] if out["keys"].get(k)]
    out["unassigned"] = un
    return out


def drop_dead_cc_specialties(ck, loadout, specs, cc_immune):
    """On CC-immune boss profiles, do not recommend Specialty options that cannot trigger."""
    if not cc_immune or not isinstance(specs, dict):
        return specs
    skill_map, _ = _class_skill_map(ck)
    out = {}
    for n, picks in specs.items():
        sk = skill_map.get(n)
        if not sk or not isinstance(picks, list):
            out[n] = picks
            continue
        opts = sk.get("specialties") or []
        if _is_cc_only_skill(sk):
            out[n] = []
            continue
        kept = []
        for i in picks:
            try:
                idx = int(i)
            except (TypeError, ValueError):
                continue
            if 1 <= idx <= len(opts) and _spec_option_dead_vs_cc_immune(opts[idx - 1]):
                continue
            kept.append(idx)
        out[n] = kept
    return out


def optimize_specialties(ck, loadout, fight_profile_id, goals, base_exec, combat_stats, start=None):
    """Greedy per-skill search over Specialty combinations using the real combat sim."""
    skill_map, _ = _class_skill_map(ck)
    specs = dict(start or {})
    def run(sp):
        ex = dict(base_exec)
        ex["specialties"] = sp
        return _sim_score(simulate_rotation(ck, loadout, fight_profile_id, goals, ex, combat_stats), fight_profile_id, goals)
    best = run(specs)
    names = []
    for cat in ("Active",):
        for n, lv in (loadout.get(cat) or {}).items():
            sk = skill_map.get(n)
            if sk and sk.get("specialties") and not _is_cc_break_skill(sk):
                names.append((n, lv))
    for _round in range(2):
        improved = False
        for n, lv in names:
            sk = skill_map[n]
            cur = specs.get(n)
            for combo in _spec_combos(sk, lv):
                if (FIGHT_PROFILES.get(fight_profile_id) or {}).get("ccImmune") and any(
                    _spec_option_dead_vs_cc_immune(sk["specialties"][i - 1]) for i in combo):
                    continue
                trial = dict(specs)
                trial[n] = combo
                sc = run(trial)
                if sc > best + 1e-6:
                    best, specs, improved = sc, trial, True
        if not improved:
            break
    return specs, best


def _layout_from_setup(setup):
    keys = {}
    for k in setup.get("keys") or []:
        keys[k["key"]] = list(k.get("skills") or [])
    return {"keys": keys, "macroKeys": list(setup.get("macroKeys") or []), "unassigned": list(setup.get("unassigned") or []), "rmbIsMacro": True}


def optimize_setup(ck, loadout, fight_profile_id, goals, base_exec, combat_stats, specs):
    """Search chain-row priority order per key, RMB macro key sequence, and Specialty picks."""
    import itertools, time
    t0 = time.time()
    ex0 = dict(base_exec)
    ex0["specialties"] = specs
    base_sim = simulate_rotation(ck, loadout, fight_profile_id, goals, ex0, combat_stats)
    layout = _layout_from_setup(base_sim["macroSetup"])
    start_layout = json.loads(json.dumps(layout))
    cur_specs = dict(specs)

    def run(lay, sp):
        ex = dict(base_exec)
        ex["macroLayout"] = lay
        ex["specialties"] = sp
        sim = simulate_rotation(ck, loadout, fight_profile_id, goals, ex, combat_stats)
        return _sim_score(sim, fight_profile_id, goals), sim

    _cc_imm_o = bool((FIGHT_PROFILES.get(fight_profile_id) or {}).get("ccImmune", True))
    cast_o = _resolved_castables_with_specs(ck, loadout, cur_specs, _cc_imm_o)

    def _evict_manual_from_macro(lay):
        """Move any dash/mobility, on-use limited block/effect, or reactive utility skill
        out of macro columns onto non-macro Manual keys (leaving Current unmodified)."""
        out = json.loads(json.dumps(lay))
        mkeys = list(out.get("macroKeys") or [])
        mset = set(mkeys)
        keys_d = out.get("keys") or {}
        evicted = []
        for k in mkeys:
            col = list(keys_d.get(k) or [])
            keep = []
            for n in col:
                if n in cast_o and _is_reactive_utility(cast_o[n], cast_o):
                    evicted.append(n)
                else:
                    keep.append(n)
            keys_d[k] = keep
        out["macroKeys"] = [k for k in mkeys if keys_d.get(k)]
        mset = set(out["macroKeys"])
        if evicted:
            # Place evicted skills on free non-macro Manual keys (empty first, then <4 slots)
            all_bar_keys = [k for k in HOTBAR_KEYS + ["RMB"] if k not in mset]
            for n in evicted:
                placed = False
                for mk in all_bar_keys:
                    if not (keys_d.get(mk) or []):
                        keys_d[mk] = [n]
                        placed = True
                        break
                if not placed:
                    for mk in all_bar_keys:
                        col = keys_d.get(mk) or []
                        if len(col) < MACRO_SLOT_CAP:
                            keys_d[mk] = col + [n]
                            placed = True
                            break
                if not placed:
                    un = list(out.get("unassigned") or [])
                    if n not in un:
                        un.append(n)
                    out["unassigned"] = un
        out["keys"] = keys_d
        return out

    # Start Change/Optimal from a macro-clean layout (Current base_sim stays untouched!)
    layout = _evict_manual_from_macro(layout)
    _cc_cleaned = _remove_cc_only_from_layout(ck, layout, _cc_imm_o)
    if _cc_cleaned != layout:
        # Try to fill a freed macro slot with a previously unassigned, macro-eligible skill.
        _repl_score, _ = run(_cc_cleaned, cur_specs)
        _slots = [k for k in _cc_cleaned.get("keys", {}) if _cc_cleaned["keys"].get(k) != layout["keys"].get(k)]
        layout = _cc_cleaned
        for _k in _slots:
            _best_repl = None
            for _n in layout.get("unassigned") or []:
                _c = cast_o.get(_n)
                if not _c or _c.get("ccDisabled") or _n == CLASS_LMB_BASIC.get(ck) or _is_stagger_window_skill(_c):
                    continue
                if len(layout["keys"].get(_k) or []) >= MACRO_SLOT_CAP:
                    break
                _was_macro = _k in (start_layout.get("macroKeys") or [])
                if _was_macro and (classify_skill_usage(_c, cast_o)[0] != "macro" or _is_reactive_utility(_c, cast_o)):
                    continue
                if not _was_macro and _is_reactive_utility(_c, cast_o):
                    continue
                _tr = json.loads(json.dumps(layout))
                _tr["keys"][_k] = list(_tr["keys"].get(_k) or []) + [_n]
                _tr["unassigned"] = [x for x in _tr["unassigned"] if x != _n]
                if _was_macro and _k not in _tr["macroKeys"]:
                    _tr["macroKeys"].append(_k)
                _sc, _ = run(_tr, cur_specs)
                if _sc > _repl_score + 1e-6 and (_best_repl is None or _sc > _best_repl[0]):
                    _best_repl = (_sc, _tr)
            if _best_repl:
                _repl_score, layout = _best_repl
    start_layout = json.loads(json.dumps(layout))
    best, best_sim = run(layout, cur_specs)
    # 1) chain priority order inside each key (row 0 fires first)
    for key, col in list(layout["keys"].items()):
        if len(col) < 2:
            continue
        for perm in itertools.permutations(col):
            trial = json.loads(json.dumps(layout))
            trial["keys"][key] = list(perm)
            sc, sim = run(trial, cur_specs)
            if sc > best + 1e-6:
                best, best_sim, layout = sc, sim, trial
    # 2) macro sequence: ONLY macro-eligible keys (DPS, proc triggers/consumers, long-uptime buffs).
    #    Reactive utility (shields, blocks, defensives, heals, taunts, cleanses, mobility, CC,
    #    and proc-reset skills) stay strictly on Manual keys and are NEVER pulled into the macro.
    def _key_is_macro_eligible(k):
        col = layout["keys"].get(k) or []
        if k == SPACE_KEY or not col:
            return False
        # Never pull any key containing a dash, on-use limited block/effect, or reactive utility skill into macro
        if any(n in cast_o and _is_reactive_utility(cast_o[n], cast_o) for n in col):
            return False
        return True

    keys_with = [k for k, v in layout["keys"].items() if v]
    macro_eligible = [k for k in keys_with if _key_is_macro_eligible(k)]
    chained = [k for k in macro_eligible if len(layout["keys"][k]) > 1]
    candidates = []
    cur_seq = [k for k in (layout.get("macroKeys") or []) if k in macro_eligible]
    if cur_seq:
        candidates.append(cur_seq)
    if macro_eligible:
        candidates.append(macro_eligible)
    if chained:
        candidates.append(chained)
        if "RMB" in macro_eligible and "RMB" not in chained:
            candidates.append(["RMB"] + chained)
    # Also test top-2 and top-3 macro-eligible keys by column DPS/proc weight
    if len(macro_eligible) > 2:
        by_dps = sorted(macro_eligible, key=lambda k: -sum(float(cast_o.get(n, {}).get("damageBase") or 0) + (2000 if (cast_o.get(n, {}).get("triggers") or cast_o.get(n, {}).get("triggeredBy")) else 0) + (1500 if _is_long_uptime_buff(cast_o.get(n, {})) else 0) for n in layout["keys"][k]))
        candidates.append(by_dps[:2])
        candidates.append(by_dps[:3])
    keys_with = macro_eligible
    seqs = []
    for c in candidates:
        if len(c) <= 5:
            seqs.extend([list(p) for p in itertools.permutations(c)])
        else:
            seqs.append(list(c))
            for i in range(len(c) - 1):
                sw = list(c); sw[i], sw[i + 1] = sw[i + 1], sw[i]
                seqs.append(sw)
            seqs.append(list(reversed(c)))
    # single-key macros
    for k in keys_with:
        seqs.append([k])
    seen = set()
    for sq in seqs:
        tsq = tuple(sq)
        if not sq or tsq in seen:
            continue
        seen.add(tsq)
        trial = json.loads(json.dumps(layout))
        trial["macroKeys"] = list(sq)
        sc, sim = run(trial, cur_specs)
        if sc > best + 1e-6:
            best, best_sim, layout = sc, sim, trial
    # 3) specialties on top of the best layout
    ex_l = dict(base_exec)
    ex_l["macroLayout"] = layout
    cur_specs, _ = optimize_specialties(ck, loadout, fight_profile_id, goals, ex_l, combat_stats, cur_specs)
    cur_specs = drop_dead_cc_specialties(ck, loadout, cur_specs, _cc_imm_o)
    cast_o = _resolved_castables_with_specs(ck, loadout, cur_specs, _cc_imm_o)
    layout = _evict_manual_from_macro(layout)
    best, best_sim = run(layout, cur_specs)
    # 4) one more chain-order pass with the chosen specialties
    for key, col in list(layout["keys"].items()):
        if len(col) < 2:
            continue
        for perm in itertools.permutations(col):
            trial = json.loads(json.dumps(layout))
            trial["keys"][key] = list(perm)
            sc, sim = run(trial, cur_specs)
            if sc > best + 1e-6:
                best, best_sim, layout = sc, sim, trial
    # 5) Multi-chain macro search across ALL keys on the bar (including keys that are
    #    currently Manual), evaluating 1, 2, 3, 4+ chain columns in the RMB macro.
    #    Utility-only keys (shields, blocks, defensives, heals, taunts, proc resets) are
    #    never pulled in. 0-CD fillers are sunk to the bottom of the LAST macro key.
    lmb_o = CLASS_LMB_BASIC.get(_norm_class_key(ck))
    def _key_has_macro_skill(k, lay):
        col = lay["keys"].get(k) or []
        if k == SPACE_KEY or not col:
            return False
        if any(n in cast_o and _is_reactive_utility(cast_o[n], cast_o) for n in col):
            return False
        return any(n in cast_o for n in col)

    def _filler_last(lay):
        return sink_fillers_in_layout(ck, lay, loadout)

    all_keys = [k for k, v in layout["keys"].items() if v and _key_has_macro_skill(k, layout)]
    # rank keys by best single-key contribution is unnecessary; evaluate combos directly
    seq_trials = []
    base_seq = list(layout.get("macroKeys") or [])
    if base_seq:
        seq_trials.append(base_seq)
    max_len = min(6, len(all_keys))
    for n in range(1, max_len + 1):
        combos = list(itertools.combinations(all_keys, n))
        if n <= 4 and len(combos) * 24 <= 900:
            for c in combos:
                seq_trials.extend([list(pp) for pp in itertools.permutations(c)])
        else:
            # too many permutations: order by the current macro order, then reversed
            for c in combos:
                ordered = [k for k in base_seq if k in c] + [k for k in c if k not in base_seq]
                seq_trials.append(ordered)
                seq_trials.append(list(reversed(ordered)))
                for i in range(len(ordered) - 1):
                    sw = list(ordered); sw[i], sw[i + 1] = sw[i + 1], sw[i]
                    seq_trials.append(sw)
    seen2 = set()
    macro_counts_tested = set()
    for sq in seq_trials:
        tsq = tuple(sq)
        if not sq or tsq in seen2:
            continue
        seen2.add(tsq)
        for _src_layout in (layout, start_layout):
          trial = json.loads(json.dumps(_src_layout))
          trial["macroKeys"] = list(sq)
          trial = _filler_last(trial)
          macro_counts_tested.add(len(trial.get("macroKeys") or []))
          sc, sim = run(trial, cur_specs)
          if sc > best + 1e-6:
            best, best_sim, layout = sc, sim, trial
    # 6) chain-row order again on the chosen macro, keeping fillers at the bottom
    for key in list(layout.get("macroKeys") or []):
        col = layout["keys"].get(key) or []
        if len(col) < 2:
            continue
        for perm in itertools.permutations(col):
            trial = json.loads(json.dumps(layout))
            trial["keys"][key] = list(perm)
            trial = _filler_last(trial)
            sc, sim = run(trial, cur_specs)
            if sc > best + 1e-6:
                best, best_sim, layout = sc, sim, trial
    # 7) specialties once more on the final layout
    ex_l2 = dict(base_exec)
    ex_l2["macroLayout"] = layout
    cur_specs, _ = optimize_specialties(ck, loadout, fight_profile_id, goals, ex_l2, combat_stats, cur_specs)
    cur_specs = drop_dead_cc_specialties(ck, loadout, cur_specs, _cc_imm_o)
    cast_o = _resolved_castables_with_specs(ck, loadout, cur_specs, _cc_imm_o)
    best, best_sim = run(layout, cur_specs)
    sunk = _filler_last(_evict_manual_from_macro(layout))
    sc_s, sim_s = run(sunk, cur_specs)
    # Always honor the filler rule (0-CD filler at the bottom of the LAST macro key)
    # unless doing so would drop below the starting setup.
    if True:
        best, best_sim, layout = sc_s, sim_s, sunk
    optimize_setup.last_counts = sorted(macro_counts_tested)
    return {"layout": layout, "specialties": cur_specs, "sim": best_sim, "baseSim": base_sim,
            "elapsedMs": int((time.time() - t0) * 1000)}


def _setup_positions(setup):
    pos = {}
    for k in (setup or {}).get("keys") or []:
        for i, n in enumerate(k.get("skills") or []):
            pos[n] = (k.get("key"), i)
    for n in (setup or {}).get("unassigned") or []:
        pos.setdefault(n, ("pool", 0))
    return pos


def describe_setup_changes(current_sim, change_sim, current_loadout, change_loadout, current_specs, change_specs,
                           current_hold=True, change_hold=True, current_delay=10, change_delay=10):
    """Concise list of what the Change setup edits versus the Current baseline."""
    parts = []
    cs = (current_sim or {}).get("macroSetup") or {}
    hs = (change_sim or {}).get("macroSetup") or {}
    cm = list(cs.get("macroKeys") or [])
    hm = list(hs.get("macroKeys") or [])
    if cm != hm:
        parts.append("Macro " + (" \u2192 ".join(hm) if hm else "(empty)"))
    cp = _setup_positions(cs)
    hp = _setup_positions(hs)
    cur_macro_sk = {n for ln in (cs.get("lines") or []) for n in (ln.get("skills") or [])}
    chg_macro_sk = {n for ln in (hs.get("lines") or []) for n in (ln.get("skills") or [])}
    to_manual = sorted(n for n in cur_macro_sk if n not in chg_macro_sk and n in hp and hp[n][0] != "pool")
    if to_manual:
        parts.append("Moved to Manual: " + ", ".join(to_manual[:4]) + (" (+%d)" % (len(to_manual) - 4) if len(to_manual) > 4 else ""))
    moved = [n for n in set(cp) | set(hp) if cp.get(n) != hp.get(n) and n not in to_manual]
    if moved:
        parts.append("%d skill %s" % (len(moved), "swap" if len(moved) == 1 else "swaps"))
    spec_edits = 0
    for n in set(current_specs or {}) | set(change_specs or {}):
        if sorted((current_specs or {}).get(n) or []) != sorted((change_specs or {}).get(n) or []):
            spec_edits += 1
    if spec_edits:
        parts.append("%d spec %s" % (spec_edits, "edit" if spec_edits == 1 else "edits"))
    co = [(e.get("skill"), e.get("timing")) for e in cs.get("rotationOrder") or []]
    ho = [(e.get("skill"), e.get("timing")) for e in hs.get("rotationOrder") or []]
    # rotation order only counts when the manual skill set is otherwise comparable
    if co != ho and sorted(x[0] for x in co) == sorted(x[0] for x in ho):
        parts.append("rotation order edit")
    elif co != ho:
        parts.append("rotation order edit")
    lvl = 0
    slots = 0
    for cat in ("Active", "Passive", "Dp"):
        a = (current_loadout or {}).get(cat) or {}
        b = (change_loadout or {}).get(cat) or {}
        for n in set(a) | set(b):
            if n not in a or n not in b:
                slots += 1
            elif int(a[n]) != int(b[n]):
                lvl += 1
    if slots:
        parts.append("%d skill slot %s" % (slots, "change" if slots == 1 else "changes"))
    if lvl:
        parts.append("%d skill level %s" % (lvl, "edit" if lvl == 1 else "edits"))
    if bool(current_hold) != bool(change_hold):
        parts.append("Hold LMB + RMB " + ("on" if change_hold else "off"))
    if int(current_delay or 10) != int(change_delay or 10):
        parts.append("macro delay %dms" % int(change_delay or 10))
    if not parts:
        return {"changed": False, "parts": [],
                "summary": "Matching your Current build \u2014 edit the grid, macro, specs, or rotation order to compare."}
    return {"changed": True, "parts": parts, "summary": "Changed: " + " \u00b7 ".join(parts)}


def compare_change_to_current(change_sim, current_sim):
    hm = change_sim["metrics"]
    cm = current_sim["metrics"]

    def _pct(h, c):
        h = float(h or 0)
        c = float(c or 0)
        if c <= 0:
            return 0.0 if h <= 0 else 100.0
        return round(100.0 * (h - c) / c, 1)

    return {
        "dpsDeltaPct": _pct(hm.get("sustainedDps"), cm.get("sustainedDps")),
        "totalDamageDeltaPct": _pct(hm.get("totalDamage"), cm.get("totalDamage")),
        "burstDeltaPct": _pct(hm.get("burst15s"), cm.get("burst15s")),
        "buffUptimeDeltaPts": round(float(hm.get("buffUptimePct") or 0) - float(cm.get("buffUptimePct") or 0), 1),
        "survCcDeltaPct": _pct(hm.get("survCcScore"), cm.get("survCcScore")),
        "mpDeltaPerSec": round(float(hm.get("mpNetPerSec") or 0) - float(cm.get("mpNetPerSec") or 0), 1),
    }


_RESULT_CACHE = {}
_RESULT_CACHE_LOCK = threading.Lock()
_RESULT_CACHE_ORDER = []


def _profile_stamp(body):
    try:
        region = (body.get("region") or "nae").lower()
        server_id = body.get("serverId")
        name = body.get("name")
        if not (server_id and name):
            # active profile fallback used by the handlers when no character is named
            st = load_state() if "load_state" in globals() else None
            if isinstance(st, dict):
                region = (st.get("region") or region)
                server_id = st.get("serverId") or server_id
                name = st.get("name") or name
        if not (server_id and name):
            return ("none",)
        path = profile_path(region, server_id, name)
        if not path.exists():
            path2, _ = find_profile(region, server_id, name)
            path = path2
        stat = path.stat()
        return (str(path), stat.st_mtime_ns, stat.st_size)
    except Exception:
        return ("nostamp", time.time())


def _cached_compute(kind, body, fn):
    """Return a cached result for an identical request against an unchanged profile.
    Results are copied so callers cannot mutate the cache. Does not change outputs."""
    try:
        key = (kind, json.dumps(body or {}, sort_keys=True, default=str), _profile_stamp(body or {}))
    except Exception:
        return fn(body)
    with _RESULT_CACHE_LOCK:
        hit = _RESULT_CACHE.get(key)
    if hit is not None:
        return copy.deepcopy(hit)
    val = fn(body)
    with _RESULT_CACHE_LOCK:
        _RESULT_CACHE[key] = copy.deepcopy(val)
        _RESULT_CACHE_ORDER.append(key)
        while len(_RESULT_CACHE_ORDER) > 48:
            old = _RESULT_CACHE_ORDER.pop(0)
            _RESULT_CACHE.pop(old, None)
    return val


def run_rotation_sim(body):
    region = (body.get("region") or "nae").lower()
    server_id = body.get("serverId")
    name = body.get("name")
    fight_profile_id = body.get("fightProfile") or "single_target"
    if fight_profile_id not in FIGHT_PROFILES:
        fight_profile_id = "single_target"
    goals = body.get("goals") if isinstance(body.get("goals"), list) else []

    prof = None
    if server_id and name:
        with PROFILE_LOCK:
            _, prof = find_profile(region, server_id, name)

    cls_hint = body.get("classKey") or body.get("className")
    if not cls_hint and prof and prof.get("history"):
        cls_hint = prof["history"][-1].get("className")
    ck = _norm_class_key(cls_hint or "templar")

    profile_loadout, ref_levels = _loadout_from_profile(prof, ck)
    meta_loadout = build_meta_loadout(ck, goals=goals, fight_profile_id=fight_profile_id, ref_levels=ref_levels)
    for _cat in ("Active", "Passive", "Dp"):
        if not profile_loadout.get(_cat):
            profile_loadout[_cat] = dict(meta_loadout.get(_cat) or {})

    custom_in = body.get("customLoadout")
    if isinstance(custom_in, dict) and any(custom_in.get(c) for c in ("Active", "Passive", "Dp")):
        custom_loadout = {
            "Active": {k: int(v) for k, v in (custom_in.get("Active") or {}).items()},
            "Passive": {k: int(v) for k, v in (custom_in.get("Passive") or {}).items()},
            "Dp": {k: int(v) for k, v in (custom_in.get("Dp") or {}).items()},
        }
    elif body.get("useMetaForCustom") or not any(profile_loadout.values()):
        custom_loadout = {c: dict(v) for c, v in meta_loadout.items()}
    else:
        custom_loadout = profile_loadout

    hold_weave = body.get("holdLmbRmb", True) is not False
    try:
        delay_ms = int(body.get("macroDelayMs", 10))
    except (TypeError, ValueError):
        delay_ms = 10
    if delay_ms not in MACRO_DELAY_CHOICES:
        delay_ms = 10
    custom_layout = body.get("macroLayout") if isinstance(body.get("macroLayout"), dict) else None
    snap_for_stats = prof["history"][-1] if prof and prof.get("history") else None
    combat_stats = character_combat_stats(snap_for_stats) if snap_for_stats else neutral_combat_stats()
    duration_sec = None
    if body.get("durationSec") not in (None, "", 0):
        try:
            duration_sec = max(5.0, min(600.0, float(body.get("durationSec"))))
        except (TypeError, ValueError):
            duration_sec = None
    qb = (snap_for_stats or {}).get("quickBar") if snap_for_stats else None
    bar_source = "custom" if custom_layout else "auto"
    if custom_layout is None and qb and not body.get("useMetaForCustom"):
        skill_map_q, _ = _class_skill_map(ck)
        cast_q = {}
        for cat in ("Active", "Dp"):
            for n, lv in (custom_loadout.get(cat) or {}).items():
                if n in skill_map_q:
                    cast_q[n] = {"tags": skill_map_q[n].get("tags") or [], "cooldown": skill_map_q[n].get("cooldown"),
                                 "damageBase": skill_map_q[n].get("damageBase"), "category": skill_map_q[n].get("category"),
                                 "desc": skill_map_q[n].get("desc") or "", "ccBreak": _is_cc_break_skill(skill_map_q[n]),
                                 "triggeredBy": skill_map_q[n].get("triggeredBy") or [], "triggers": skill_map_q[n].get("triggers") or [],
                                 "buffs": skill_map_q[n].get("buffs") or [], "debuffs": skill_map_q[n].get("debuffs") or []}
        ql = quickbar_layout(qb, cast_q, CLASS_LMB_BASIC.get(ck))
        if ql:
            custom_layout = ql
            bar_source = "notmeter-quickbar"
    if bar_source == "auto":
        bar_source = "plaync-skills" if snap_for_stats else "auto"

    skill_map_s, _ = _class_skill_map(ck)
    saved_specs = ((prof or {}).get("overrides") or {}).get("skillOptions")
    body_specs = body.get("skillOptions") if isinstance(body.get("skillOptions"), dict) else None
    qb_specs = (qb or {}).get("specialties") if isinstance(qb, dict) else None
    custom_specs = {}
    spec_source = "default"
    if body_specs is not None:
        src_specs, spec_source = body_specs, "custom"
    elif isinstance(saved_specs, dict) and saved_specs:
        src_specs, spec_source = saved_specs, "saved"
    elif isinstance(qb_specs, dict) and qb_specs:
        src_specs, spec_source = qb_specs, "notmeter"
    else:
        src_specs = None
    for n, lv in (custom_loadout.get("Active") or {}).items():
        sk = skill_map_s.get(n)
        if not sk or not sk.get("specialties"):
            continue
        pick = None
        if isinstance(src_specs, dict) and n in src_specs:
            pick = sanitize_specialties(sk, lv, src_specs.get(n))
        if pick is None:
            pick = default_specialties(sk, lv, fight_profile_id, goals)
        custom_specs[n] = pick
    if body_specs is not None and body.get("persistSkillOptions") and prof and server_id and name:
        with PROFILE_LOCK:
            ppath, p2 = find_profile(region, server_id, name)
            if p2:
                ovs = p2.get("overrides") or {}
                ovs["skillOptions"] = {k: list(v) for k, v in custom_specs.items()}
                p2["overrides"] = ovs
                save_profile(ppath, p2)

    meta_exec = {"holdLmbRmb": hold_weave, "macroDelayMs": delay_ms, "durationSec": duration_sec}
    meta_specs, _ = optimize_specialties(ck, meta_loadout, fight_profile_id, goals, meta_exec, combat_stats,
                                         {n: default_specialties(skill_map_s[n], lv, fight_profile_id, goals)
                                          for n, lv in (meta_loadout.get("Active") or {}).items() if n in skill_map_s})
    meta_specs = drop_dead_cc_specialties(ck, meta_loadout, meta_specs, bool(FIGHT_PROFILES.get(fight_profile_id, {}).get("ccImmune")))
    meta_exec["specialties"] = meta_specs
    rot_order = body.get("rotationOrder") if isinstance(body.get("rotationOrder"), list) else None
    if custom_layout is None and qb and qb.get("macroDelayMs") and "macroDelayMs" not in body:
        delay_ms = max(10, int(qb.get("macroDelayMs") or 10))
    custom_exec = {"holdLmbRmb": hold_weave, "macroDelayMs": delay_ms, "macroLayout": custom_layout,
                   "durationSec": duration_sec, "specialties": custom_specs, "rotationOrder": rot_order}
    meta_sim = simulate_rotation(ck, meta_loadout, fight_profile_id, goals, meta_exec, combat_stats)
    custom_sim = simulate_rotation(ck, custom_loadout, fight_profile_id, goals, custom_exec, combat_stats)
    comparison = compare_simulations(custom_sim, meta_sim)

    # ---- Current baseline: the unmodified imported build (NotMeter QuickBar + imported
    # skills / default macro + default rotation order, PlayNC equipped skills, or the class
    # starting baseline). Independent of any theorycraft edits sent in the request.
    base_loadout = {c: dict(v) for c, v in profile_loadout.items()}
    base_layout = None
    base_delay = 10
    if qb:
        cast_b = {}
        for cat in ("Active", "Dp"):
            for n, lv in (base_loadout.get(cat) or {}).items():
                if n in skill_map_s:
                    cast_b[n] = {"tags": skill_map_s[n].get("tags") or [], "cooldown": skill_map_s[n].get("cooldown"),
                                 "damageBase": skill_map_s[n].get("damageBase"), "category": skill_map_s[n].get("category"),
                                 "desc": skill_map_s[n].get("desc") or "", "ccBreak": _is_cc_break_skill(skill_map_s[n]),
                                 "triggeredBy": skill_map_s[n].get("triggeredBy") or [], "triggers": skill_map_s[n].get("triggers") or [],
                                 "buffs": skill_map_s[n].get("buffs") or [], "debuffs": skill_map_s[n].get("debuffs") or []}
        base_layout = quickbar_layout(qb, cast_b, CLASS_LMB_BASIC.get(ck))
        if qb.get("macroDelayMs"):
            try:
                base_delay = max(10, int(qb.get("macroDelayMs") or 10))
            except (TypeError, ValueError):
                base_delay = 10
            if base_delay not in MACRO_DELAY_CHOICES:
                base_delay = 10
    if isinstance(saved_specs, dict) and saved_specs:
        base_src = saved_specs
    elif isinstance(qb_specs, dict) and qb_specs:
        base_src = qb_specs
    else:
        base_src = None
    base_specs = {}
    for n, lv in (base_loadout.get("Active") or {}).items():
        sk = skill_map_s.get(n)
        if not sk or not sk.get("specialties"):
            continue
        pick = None
        if isinstance(base_src, dict) and n in base_src:
            pick = sanitize_specialties(sk, lv, base_src.get(n))
        if pick is None:
            pick = default_specialties(sk, lv, fight_profile_id, goals)
        base_specs[n] = pick
    base_exec = {"holdLmbRmb": True, "macroDelayMs": base_delay, "macroLayout": base_layout,
                 "durationSec": duration_sec, "specialties": base_specs, "rotationOrder": None}
    current_sim = simulate_rotation(ck, base_loadout, fight_profile_id, goals, base_exec, combat_stats)
    change_cmp = compare_change_to_current(custom_sim, current_sim)
    change_diff = describe_setup_changes(current_sim, custom_sim, base_loadout, custom_loadout, base_specs, custom_specs,
                                         True, hold_weave, base_delay, delay_ms)
    if not change_diff["changed"]:
        # identical setups must read as exactly 0.0 even if float noise appears
        for _k in list(change_cmp):
            if abs(change_cmp[_k]) < 0.05:
                change_cmp[_k] = 0.0
    change_cmp["unchanged"] = not change_diff["changed"]
    breakpoints = compute_skill_breakpoints(ck, custom_loadout, fight_profile_id, goals, custom_exec, combat_stats)

    _, all_skills = _class_skill_map(ck)
    presets = list(((prof or {}).get("overrides") or {}).get("theorycraftPresets") or [])

    return {
        "ok": True,
        "classKey": ck,
        "fightProfile": fight_profile_id,
        "fightProfiles": [{"id": v["id"], "label": v["label"], "duration": v["duration"], "targets": v["targets"], "ccImmune": bool(v.get("ccImmune"))} for v in FIGHT_PROFILES.values()],
        "barSource": bar_source,
        "quickBarInfo": ({"activePage": qb.get("activePage"), "pageCount": qb.get("pageCount"), "macroDelayMs": qb.get("macroDelayMs", 10), "macroStepCount": qb.get("macroStepCount"), "signature": qb.get("signature", ""), "macroExported": bool(qb.get("macroStepCount")), "spaceExported": bool((qb.get("space") or {}).get("exported"))} if isinstance(qb, dict) else None),
        "skillOptions": custom_specs,
        "skillOptionsSource": spec_source,
        "metaSkillOptions": meta_specs,
        "durationSec": custom_sim.get("duration"),
        "ccImmune": custom_sim.get("ccImmune"),
        "simulatorConstants": SKILLS_DB.get("simulatorConstants") or {},
        "metaLoadout": meta_loadout,
        "customLoadout": custom_loadout,
        "profileLoadout": profile_loadout,
        "metaSim": meta_sim,
        "customSim": custom_sim,
        "changeSim": custom_sim,
        "currentSim": current_sim,
        "currentLoadout": base_loadout,
        "currentSkillOptions": base_specs,
        "currentExecution": {"holdLmbRmb": True, "macroDelayMs": base_delay},
        "changeComparison": change_cmp,
        "changeSummary": change_diff,
        "comparison": comparison,
        "breakpoints": breakpoints,
        "presets": presets,
        "combatStats": combat_stats,
        "execution": {"holdLmbRmb": hold_weave, "macroDelayMs": delay_ms},
        "macroSetup": {"custom": custom_sim.get("macroSetup"), "meta": meta_sim.get("macroSetup")},
        "skillCatalog": [
            {
                "name": s["name"],
                "category": s["category"],
                "cooldown": s["cooldown"],
                "mp": s["mp"],
                "castTime": s["castTime"],
                "targets": s["targets"],
                "charges": s["charges"],
                "atkRatio": s["atkRatio"],
                "damageBase": s["damageBase"],
                "tags": s["tags"],
                "resets": s["resets"],
                "triggers": s["triggers"],
                "triggeredBy": s["triggeredBy"],
                "iconUrl": (s.get("iconUrl") or next((sk.get("icon") for sk in ((snap_for_stats or {}).get("skills") or []) if sk.get("name") == s["name"] and sk.get("icon")), "") or ""),
                "specialties": [{"level": sp["level"], "text": sp["text"]} for sp in (s.get("specialties") or [])],
                "desc": s.get("desc", ""),
            }
            for s in all_skills
        ],
    }


def run_rotation_optimize(body):
    """Find Optimal Setup for the chosen fight window: chain order, macro sequence, specialties."""
    base = run_rotation_sim(body)
    ck = base["classKey"]
    fp = base["fightProfile"]
    goals = body.get("goals") if isinstance(body.get("goals"), list) else []
    loadout = base["customLoadout"]
    setup = base["customSim"]["macroSetup"]
    layout = _layout_from_setup(setup)
    ex = {"holdLmbRmb": base["execution"]["holdLmbRmb"], "macroDelayMs": base["execution"]["macroDelayMs"],
          "durationSec": base["customSim"]["duration"], "macroLayout": layout}
    res = optimize_setup(ck, loadout, fp, goals, ex, base["combatStats"], dict(base.get("skillOptions") or {}))
    res["specialties"] = drop_dead_cc_specialties(ck, loadout, res.get("specialties") or {}, bool(base.get("ccImmune")))
    # Compare the found setup against the unmodified Current baseline (not the edited Change grid).
    cur_sim = base.get("currentSim") or base["customSim"]
    cur = cur_sim["metrics"]
    base_layout_c = _layout_from_setup(cur_sim["macroSetup"])
    base_specs_c = dict(base.get("currentSkillOptions") or {})
    ex_c = {"holdLmbRmb": (base.get("currentExecution") or {}).get("holdLmbRmb", True),
            "macroDelayMs": (base.get("currentExecution") or {}).get("macroDelayMs", 10),
            "durationSec": base["customSim"]["duration"], "macroLayout": base_layout_c, "specialties": base_specs_c}
    base_loadout_c = base.get("currentLoadout") or loadout
    # Also search starting from Current so the result can never be worse than Current.
    res_from_current = optimize_setup(ck, base_loadout_c, fp, goals, ex_c, base["combatStats"], base_specs_c)
    cand = [(res["sim"], res["layout"], res["specialties"], loadout)]
    cand.append((res_from_current["sim"], res_from_current["layout"], res_from_current["specialties"], base_loadout_c))
    # Prefer setups that honor the filler rule (0-CD filler at the bottom of the LAST
    # macro key) whenever one of them matches or beats Current sustained DPS.
    lmb_c = CLASS_LMB_BASIC.get(ck)
    smap_c, _ = _class_skill_map(ck)
    def _filler_rule_ok(lay):
        mk = [k for k in (lay.get("macroKeys") or []) if (lay.get("keys") or {}).get(k)]
        if not mk:
            return True
        filler_keys = [k for k in mk if any(_is_spammable_filler(dict(smap_c.get(n) or {}, name=n), lmb_c, ck) for n in lay["keys"][k])]
        if not filler_keys:
            return True
        last_col = lay["keys"][mk[-1]]
        if mk[-1] not in filler_keys:
            return False
        return _is_spammable_filler(dict(smap_c.get(last_col[-1]) or {}, name=last_col[-1]), lmb_c, ck)
    for c in list(cand):
        sl = sink_fillers_in_layout(ck, c[1], c[3])
        if sl != c[1]:
            ex_s = {"holdLmbRmb": base["execution"]["holdLmbRmb"], "macroDelayMs": base["execution"]["macroDelayMs"],
                    "durationSec": base["customSim"]["duration"], "macroLayout": sl, "specialties": c[2]}
            cand.append((simulate_rotation(ck, c[3], fp, goals, ex_s, base["combatStats"]), sl, c[2], c[3]))
    # Extra pass: macro sequences built from the Current columns that END with the
    # filler key, so a filler-last multi-chain setup is never missed.
    import itertools as _it
    _cc_imm_r = bool(base.get("ccImmune"))
    _rc_cache = {}
    def _get_rc(load_c=None, sp_c=None):
        _lc = load_c or base_loadout_c
        _sc = sp_c if sp_c is not None else res_from_current.get("specialties")
        _ck = (id(_lc), id(_sc))
        if _ck not in _rc_cache:
            _rc_cache[_ck] = _resolved_castables_with_specs(ck, _lc, _sc, _cc_imm_r)
        return _rc_cache[_ck]
    def _macro_clean_ok(lay, load_c=None, sp_c=None):
        _rc = _get_rc(load_c, sp_c)
        if SPACE_KEY in (lay.get("macroKeys") or []):
            return False
        for mk in (lay.get("macroKeys") or []):
            for n in ((lay.get("keys") or {}).get(mk) or []):
                if n in _rc and _is_reactive_utility(_rc[n], _rc):
                    return False
        return True
    for src_lay, src_load, src_specs in ((res_from_current["layout"], base_loadout_c, res_from_current["specialties"]), (res["layout"], loadout, res["specialties"])):
        ks = [k for k, v in (src_lay.get("keys") or {}).items() if v and k != SPACE_KEY]
        if len(ks) > 8:
            ks = ks[:8]
        trials = []
        for n in range(1, min(6, len(ks)) + 1):
            for c in _it.combinations(ks, n):
                if n <= 4:
                    trials.extend(list(pp) for pp in _it.permutations(c))
                else:
                    trials.append(list(c))
                    trials.append(list(reversed(c)))
        for sq in trials:
            tl = json.loads(json.dumps(src_lay))
            tl["macroKeys"] = list(sq)
            tl = sink_fillers_in_layout(ck, tl, src_load)
            if not _filler_rule_ok(tl) or not _macro_clean_ok(tl, src_load, src_specs):
                continue
            ex_t = {"holdLmbRmb": base["execution"]["holdLmbRmb"], "macroDelayMs": base["execution"]["macroDelayMs"],
                    "durationSec": base["customSim"]["duration"], "macroLayout": tl, "specialties": src_specs,
                    "rotationOrder": None}
            cand.append((simulate_rotation(ck, src_load, fp, goals, ex_t, base["combatStats"]), tl, src_specs, src_load))
    cur_dps = float(cur.get("sustainedDps") or 0)
    clean_cand = [c for c in cand if _macro_clean_ok(c[1], c[3], c[2])] or cand
    good = [c for c in clean_cand if _filler_rule_ok(c[1]) and float(c[0]["metrics"].get("sustainedDps") or 0) >= cur_dps - 0.5]
    pool = good or [c for c in clean_cand if _filler_rule_ok(c[1])] or clean_cand
    best_c = max(pool, key=lambda c: (_sim_score(c[0], fp, goals), float(c[0]["metrics"].get("sustainedDps") or 0)))
    if best_c[0] is not res["sim"]:
        res = dict(res)
        res["sim"], res["layout"], res["specialties"] = best_c[0], best_c[1], best_c[2]
        res["specialties"] = drop_dead_cc_specialties(ck, best_c[3], res.get("specialties") or {}, bool(base.get("ccImmune")))
        loadout = best_c[3]
    # Macro-classified skills left on Manual keys are auto-pressed by the manual
    # priority queue (often before the held RMB macro). That inflates the reported
    # optimal and can hide a better macro that actually includes those keys.
    # Pull those keys back into the macro and keep the best held-macro result.
    try:
        import itertools as _it_pull
        lay0 = json.loads(json.dumps(res["layout"]))
        mk0 = list(lay0.get("macroKeys") or [])
        order0 = {e.get("skill"): e.get("timing") for e in ((res["sim"].get("macroSetup") or {}).get("rotationOrder") or [])}
        cast_pull = _resolved_castables_with_specs(ck, loadout, res.get("specialties") or {}, bool(base.get("ccImmune")))
        pull = []
        for k, col in (lay0.get("keys") or {}).items():
            if k == SPACE_KEY or k in mk0 or not col:
                continue
            if any(n in cast_pull and _is_reactive_utility(cast_pull[n], cast_pull) for n in col):
                continue
            auto_macro = False
            for n in col:
                if n not in cast_pull:
                    continue
                if order0.get(n) in (None, "hold"):
                    continue
                if classify_skill_usage(cast_pull[n], cast_pull)[0] == "macro":
                    auto_macro = True
            if auto_macro:
                pull.append(k)
        if pull:
            best_pull = None
            perms = list(_it_pull.permutations(pull)) if len(pull) <= 4 else [tuple(pull), tuple(reversed(pull))]
            for perm in perms:
                for pos in range(len(mk0) + 1):
                    seq = mk0[:pos] + list(perm) + mk0[pos:]
                    trial = json.loads(json.dumps(lay0))
                    trial["macroKeys"] = seq
                    trial = sink_fillers_in_layout(ck, trial, loadout)
                    if not _macro_clean_ok(trial, loadout, res.get("specialties") or {}):
                        continue
                    ex_t = {"holdLmbRmb": base["execution"]["holdLmbRmb"], "macroDelayMs": base["execution"]["macroDelayMs"],
                            "durationSec": base["customSim"]["duration"], "macroLayout": trial,
                            "specialties": res.get("specialties") or {}, "rotationOrder": None}
                    sim_t = simulate_rotation(ck, loadout, fp, goals, ex_t, base["combatStats"])
                    sc_t = _sim_score(sim_t, fp, goals)
                    if best_pull is None or sc_t > best_pull[0] + 1e-6:
                        best_pull = (sc_t, trial, sim_t)
            if best_pull is not None:
                # Prefer the held-macro placement whenever it is not worse than Current.
                # The previous winner can look stronger only because macro skills were
                # auto-pressed from Manual keys.
                pull_dps = float(best_pull[2]["metrics"].get("sustainedDps") or 0)
                if pull_dps >= cur_dps - 0.5:
                    res = dict(res)
                    res["layout"], res["sim"] = best_pull[1], best_pull[2]
    except Exception:
        pass
    if bool(base.get("ccImmune")):
        _final_lay = _remove_cc_only_from_layout(ck, res["layout"], True)
        _final_specs = drop_dead_cc_specialties(ck, loadout, res.get("specialties") or {}, True)
        if _final_lay != res["layout"] or _final_specs != (res.get("specialties") or {}):
            res = dict(res)
            res["layout"] = _final_lay
            res["specialties"] = _final_specs
            _ex_final = {"holdLmbRmb": base["execution"]["holdLmbRmb"], "macroDelayMs": base["execution"]["macroDelayMs"],
                         "durationSec": base["customSim"]["duration"], "macroLayout": _final_lay, "specialties": _final_specs}
            res["sim"] = simulate_rotation(ck, loadout, fp, goals, _ex_final, base["combatStats"])
    opt = res["sim"]["metrics"]
    def d(a, b):
        return round(float(a or 0) - float(b or 0), 1)
    return {
        "ok": True,
        "classKey": ck,
        "fightProfile": fp,
        "durationSec": base["customSim"]["duration"],
        "ccImmune": base["customSim"].get("ccImmune"),
        "elapsedMs": res["elapsedMs"],
        "layout": res["layout"],
        "specialties": res["specialties"],
        "optimalSim": res["sim"],
        "optimalLoadout": loadout,
        "rotationOrder": [{"skill": e.get("skill"), "timing": e.get("timing")} for e in ((res["sim"].get("macroSetup") or {}).get("rotationOrder") or [])],
        "current": cur,
        "baseline": "current",
        "optimal": opt,
        "gain": {
            "dps": d(opt.get("sustainedDps"), cur.get("sustainedDps")),
            "dpsPct": round(100.0 * (float(opt.get("sustainedDps") or 0) - float(cur.get("sustainedDps") or 0)) / max(1.0, float(cur.get("sustainedDps") or 0)), 1),
            "totalDamage": d(opt.get("totalDamage"), cur.get("totalDamage")),
            "buffUptimePts": d(opt.get("buffUptimePct"), cur.get("buffUptimePct")),
            "survCc": d(opt.get("survCcScore"), cur.get("survCcScore")),
            "mpPerSec": d(opt.get("mpNetPerSec"), cur.get("mpNetPerSec")),
        },
    }


def manage_theorycraft_presets(body):
    region = (body.get("region") or "nae").lower()
    server_id = body.get("serverId")
    name = body.get("name")
    action = (body.get("action") or "list").lower()
    if not (server_id and name):
        raise ApiError("Missing character.", 400)
    with PROFILE_LOCK:
        path, prof = find_profile(region, server_id, name)
        if not prof or not prof.get("history"):
            raise ApiError("Analyze this character first.", 404)
        ovs = prof.get("overrides") or {}
        presets = [p for p in (ovs.get("theorycraftPresets") or []) if isinstance(p, dict)]
        if action == "save":
            preset_name = str(body.get("presetName") or "").strip()[:48]
            if not preset_name:
                raise ApiError("Preset name is required.", 400)
            loadout = body.get("loadout")
            if not isinstance(loadout, dict):
                raise ApiError("Missing loadout.", 400)
            entry = {
                "name": preset_name,
                "fightProfile": body.get("fightProfile") or "single_target",
                "loadout": {
                    "Active": {str(k): int(v) for k, v in (loadout.get("Active") or {}).items()},
                    "Passive": {str(k): int(v) for k, v in (loadout.get("Passive") or {}).items()},
                    "Dp": {str(k): int(v) for k, v in (loadout.get("Dp") or {}).items()},
                },
                "savedAt": time.strftime("%Y-%m-%d %H:%M"),
                "holdLmbRmb": body.get("holdLmbRmb", True) is not False,
                "macroDelayMs": body.get("macroDelayMs") if body.get("macroDelayMs") in MACRO_DELAY_CHOICES else 10,
                "macroLayout": body.get("macroLayout") if isinstance(body.get("macroLayout"), dict) else None,
                "skillOptions": body.get("skillOptions") if isinstance(body.get("skillOptions"), dict) else None,
                "durationSec": body.get("durationSec"),
            }
            presets = [p for p in presets if p.get("name") != preset_name]
            presets.insert(0, entry)
            presets = presets[:20]
            ovs["theorycraftPresets"] = presets
            prof["overrides"] = ovs
            save_profile(path, prof)
        elif action == "delete":
            preset_name = str(body.get("presetName") or "").strip()
            presets = [p for p in presets if p.get("name") != preset_name]
            if presets:
                ovs["theorycraftPresets"] = presets
            else:
                ovs.pop("theorycraftPresets", None)
            prof["overrides"] = ovs
            save_profile(path, prof)
    return {"ok": True, "presets": presets}


def _path_weights(skill_path, goals, cc_immune=False):
    """Weights for (dps_pct, tank_pct, burst_pct, cc_bonus) combining Skill Pathing and Build Goals."""
    path = skill_path if skill_path in SKILL_PATHS else resolve_skill_path(None, None, goals)
    g = set(goals or [])
    base = {
        "offensive": {"dps": 1.00, "tank": 0.08, "burst": 0.25, "cc": 0.05},
        "balanced":  {"dps": 0.65, "tank": 0.50, "burst": 0.15, "cc": 0.10},
        "defensive": {"dps": 0.18, "tank": 1.00, "burst": 0.05, "cc": 0.15},
    }[path]
    w = dict(base)
    if "dps" in g:
        w["dps"] += 0.15
    if "tank" in g:
        w["tank"] += 0.20
    if "pvp" in g:
        w["burst"] += 0.15
        if not cc_immune:
            w["cc"] += 0.15
    if cc_immune:
        w["cc"] = 0.0
    return w


def _cross_buff_gain(metrics, weights):
    cu_def = float(metrics.get("crossBuffDefenseValue") or 0.0)
    cu_off = float(metrics.get("crossBuffOffenseValue") or 0.0)
    if not cu_def and not cu_off:
        return 0.0
    def_weight = 0.55 + 0.45 * min(1.0, 2.0 * weights.get("tank", 0.5))
    return 100.0 * (cu_def * def_weight + cu_off * 0.25)


def _compare_gain(sim, base_dps, base_tank, base_burst, weights, mp_bottleneck=False):
    m = sim["metrics"]
    dps_pct = 100.0 * (float(m.get("sustainedDps") or 0) - base_dps) / max(1.0, base_dps)
    tank_pct = 100.0 * (float(m.get("tankinessScore") or 0) - base_tank) / max(1.0, base_tank)
    burst_pct = 100.0 * (float(m.get("burst15s") or 0) - base_burst) / max(1.0, base_burst)
    mp_pen = (min(0.0, float(m.get("mpNetPerSec") or 0)) * 0.08) if mp_bottleneck else 0.0
    combined = (
        weights["dps"] * dps_pct
        + weights["tank"] * tank_pct
        + weights["burst"] * burst_pct
        + mp_pen
        + _cross_buff_gain(m, weights)
    )
    return round(dps_pct, 2), round(tank_pct, 2), round(combined, 3)


def _best_specs_for_skill(ck, loadout, name, target_lv, fight_profile_id, goals, skill_path,
                          base_exec, combat_stats, cur_specs, base_dps, base_tank, base_burst,
                          weights, cc_immune, mp_bottleneck=False):
    """Find the optimal unlocked specialty combination for one Active skill at target_lv."""
    skill_map, _ = _class_skill_map(ck)
    sk = skill_map.get(name)
    if not sk or sk.get("category") != "Active" or not sk.get("specialties"):
        return []
    opts = sk.get("specialties") or []
    slots = specialty_slot_count(target_lv)
    if slots <= 0:
        return []
    unlocked = [i + 1 for i, sp in enumerate(opts) if specialty_option_unlocked(sp, target_lv)]
    if cc_immune:
        unlocked = [i for i in unlocked if not _spec_option_dead_vs_cc_immune(opts[i - 1])]
    if not unlocked:
        return []
    import itertools
    k = min(slots, len(unlocked))
    combos = [list(c) for c in itertools.combinations(unlocked, k)]
    if not combos:
        return []

    # With all three Specialty slots, keep a Specialty that maintains a defensive buff
    # on another equipped skill (for example, a basic attack that repeatedly resets a guard).
    if k >= 3 and not (name == CLASS_LMB_BASIC.get(ck) and base_exec.get("holdLmbRmb", True) is False):
        required = set()
        for i in unlocked:
            if cc_immune and _spec_option_dead_vs_cc_immune(opts[i - 1]):
                continue
            targets = _classify_spec_text(opts[i - 1]).get("crossCdRed") or []
            for tgt, _sec in targets:
                if tgt == name or tgt not in skill_map:
                    continue
                tl = 0
                for cat in ("Active", "Dp"):
                    tl = tl or int((loadout.get(cat) or {}).get(tgt) or 0)
                if tl <= 0:
                    continue
                pair = {
                    name: _resolve_skill_at_level(sk, target_lv, [i], cc_immune),
                    tgt: _resolve_skill_at_level(skill_map[tgt], tl, list(cur_specs.get(tgt) or []), cc_immune),
                }
                for enabled, (_, info) in _cross_enabled_buffs(pair, fight_profile_id).items():
                    if enabled == tgt and info[2]:
                        required.add(i)
        if required:
            preferred = [c for c in combos if required.issubset(c)]
            if preferred:
                combos = preferred

    trial_loadout = {c: dict(v) for c, v in loadout.items()}
    trial_loadout["Active"][name] = target_lv
    best_combo = combos[0]
    best_key = (-1e9, -1e9)
    for combo in combos:
        sp_map = dict(cur_specs)
        sp_map[name] = combo
        ex = dict(base_exec)
        ex["specialties"] = sp_map
        sim = simulate_rotation(ck, trial_loadout, fight_profile_id, goals, ex, combat_stats)
        _dp, _tp, comb = _compare_gain(sim, base_dps, base_tank, base_burst, weights, mp_bottleneck)
        heur = sum(_spec_score(opts[i - 1], fight_profile_id, goals, skill_path, mp_bottleneck) for i in combo)
        if cc_immune:
            heur -= 10.0 * sum(1 for i in combo if _spec_option_dead_vs_cc_immune(opts[i - 1]))
        key = (round(comb, 4), round(heur, 4))
        if key > best_key:
            best_key = key
            best_combo = combo
    return sorted(best_combo)


_SKILL_COMPARE_CACHE = collections.OrderedDict()
_SKILL_COMPARE_CACHE_MAX = 128


def _passive_skill_engine_delta(val_ctx, sk, delta_levels, off_w, def_w, allow_cc):
    old = _passive_skill_text_delta(val_ctx, sk, delta_levels, off_w, def_w, allow_cc)
    if not val_ctx or not sk or delta_levels <= 0:
        return old
    sim = (val_ctx.get("passiveDeltas") or {}).get(sk.get("name"))
    if not sim:
        return old
    desc = str(sk.get("desc") or sk.get("description") or "")
    dps = max(0.0, float(sim.get("dpsPctPerLevel", 0.0))) * delta_levels
    ehp = max(0.0, float(sim.get("ehpPctPerLevel", 0.0))) * delta_levels
    # Preserve sustain estimates for healing/shielding passives that the simulation
    # does not scale with level; never add them as damage.
    if re.search(r"heal|restores?[^.]{0,60}\bhp\b|shield|blocks damage equaling|spirit protection", desc, re.I):
        ehp = max(ehp, old[1])
    se = _get_sim_engine()
    ck = val_ctx.get("classKey") or ""
    q = se.passive_rules(ck, sk)
    modeled = bool(q["permanent"] or q["conditional"] or q["debuff"] or q["damage"] or q["restore"] or q.get("stance"))
    if not modeled:
        return old
    return round(dps, 3), round(ehp, 3), round(off_w * dps + def_w * ehp, 3)


def _passive_skill_text_delta(val_ctx, sk, delta_levels, off_w, def_w, allow_cc):
    """Score a Passive skill's +delta_levels using sim_engine.score_stat_delta on its ACTUAL parsed
    numeric values from skills_db (never double-counting or using inflated fallbacks)."""
    if not val_ctx or not sk or delta_levels <= 0:
        return 0.0, 0.0, 0.0
    se = _get_sim_engine()
    desc = str(sk.get("desc") or sk.get("description") or "")
    is_pvp = bool(val_ctx.get("isPvP"))
    dps_pct = 0.0
    ehp_pct = 0.0
    used_fields = set()

    # Parse actual "<stat> by <num>%?" clauses from passive description (matches real Aion 2 passive values)
    # Each skill level scales a passive by ~4.5% of its Lv.10 reference value (so +10 levels = ~45% stronger)
    lv_scale = 0.045 * delta_levels
    # Conditional proc/uptime discount for passives that only trigger on specific events (e.g. "on landing", "50% chance", "when HP drops")
    cond_mult = 1.0
    if re.search(r"when\s+hp\s+drops|below\s+\d+%|on\s+blocking|on\s+evading|on\s+counter", desc, re.I):
        cond_mult = 0.35
    elif re.search(r"front\s+attack|back\s+attack", desc, re.I):
        cond_mult = 0.50
    elif re.search(r"\d+%\s+chance", desc, re.I):
        m_ch = re.search(r"(\d+)%\s+chance", desc, re.I)
        cond_mult = min(1.0, max(0.25, float(m_ch.group(1)) / 100.0)) if m_ch else 0.50

    patterns = (
        (r"perfect(?:\s+chance)?\s+by\s+([0-9.]+)(%?)", "Perfect Chance", True),
        (r"back\s+attack\s+damage\s+boost\s+by\s+([0-9.]+)(%?)", "Back Attack Damage Boost", True),
        (r"front\s+attack\s+damage\s+boost\s+by\s+([0-9.]+)(%?)", "Front Attack Damage Boost", True),
        (r"element\s+damage\s+boost(?:\s+for\s+the\s+caster)?\s+by\s+([0-9.]+)(%?)", "Damage Boost", True),
        (r"evasion\s+by\s+([0-9.]+)(%?)", "Evasion", True),
        (r"cooldown\s+reduction\s+by\s+([0-9.]+)(%?)", "Cooldown Reduction", True),
        (r"pve\s+damage\s+boost\s+by\s+([0-9.]+)(%?)", "PvE Damage Boost", not is_pvp),
        (r"pvp\s+damage\s+boost\s+by\s+([0-9.]+)(%?)", "PvP Damage Boost", is_pvp),
        (r"pve\s+damage\s+tolerance\s+by\s+([0-9.]+)(%?)", "PvE Damage Tolerance", not is_pvp),
        (r"pvp\s+damage\s+tolerance\s+by\s+([0-9.]+)(%?)", "PvP Damage Tolerance", is_pvp),
        (r"critical\s+damage\s+boost\s+by\s+([0-9.]+)(%?)", "Critical Damage Boost", True),
        (r"double\s+chance\s+by\s+([0-9.]+)(%?)", "Double Chance", True),
        (r"multi-?hit\s+chance\s+by\s+([0-9.]+)(%?)", "Multi-Hit Chance", True),
        (r"combat\s+speed\s+by\s+([0-9.]+)(%?)", "Combat Speed", True),
        (r"critical\s+hit\s+by\s+([0-9.]+)(%?)", "Critical Hit", True),
        (r"penetration\s+by\s+([0-9.]+)(%?)", "Penetration", True),
        (r"accuracy\s+by\s+([0-9.]+)(%?)", "Accuracy", True),
        (r"(?<!pve\s)(?<!pvp\s)damage\s+boost\s+by\s+([0-9.]+)(%?)", "Damage Boost", True),
        (r"(?<!front\s)(?<!back\s)\battack\s+by\s+([0-9.]+)(%?)", "Attack", True),
        (r"\bdefense\s+by\s+([0-9.]+)(%?)", "Defense", True),
        (r"\bblock\s+by\s+([0-9.]+)(%?)", "Block", True),
        (r"(?:max\s+)?hp\s+by\s+([0-9.]+)(%?)", "HP", True),
    )
    for pat, stat_nm, active_in_mode in patterns:
        if not active_in_mode:
            continue
        m = re.search(pat, desc, re.I)
        if not m:
            continue
        if stat_nm == "Critical Hit" and val_ctx.get("critAtCap") and not is_pvp:
            continue
        raw_v = float(m.group(1))
        is_pct = (m.group(2) == "%")
        # Handle "Attack by 5%" / "Defense by 2%" / "HP by 5%" properly as % of character base
        if stat_nm == "Attack" and is_pct:
            stat_nm = "Attack Increase"
        elif stat_nm == "HP" and is_pct:
            stat_nm = "HP Increase"
        elif stat_nm == "Defense" and is_pct:
            raw_v = raw_v * 95.0  # ~9500 base defense * pct/100
            is_pct = False
        fld, side, _ = se._STAT_NAME_MAP.get(stat_nm.lower(), ("", "off", 1.0))
        if not fld or fld in used_fields:
            continue
        used_fields.add(fld)
        delta_v = raw_v * lv_scale * cond_mult
        if side == "off":
            dps_pct += max(0.0, val_ctx["statPctPerUnit"].get(fld, 0.0) * delta_v)
        elif side == "def":
            ehp_pct += max(0.0, val_ctx["ehpPctPerUnit"].get(fld, 0.0) * delta_v)

    # Additional percentage HP is separate from the flat HP granted by the same passive.
    hp_extra = re.search(r"max\s+hp\s+by\s+(?:an?\s+)?(?:additional|extra)?\s*([0-9.]+)\s*%", desc, re.I)
    if hp_extra and "hp_increase_pct" not in used_fields:
        ehp_pct += max(0.0, val_ctx["ehpPctPerUnit"].get("hp_increase_pct", 0.0) * float(hp_extra.group(1)) * lv_scale)

    # Proc damage, including weapon/element wording such as "56 Wind damage".
    m_proc = re.search(r"([0-9.]+)\s*%\s*atk\s*(?:\+\s*[0-9.]+\s*)?(?:extra\s+)?(?:\w+\s+)?(?:extra\s+)?damage", desc, re.I)
    if m_proc:
        proc_cond = cond_mult
        cc_proc = bool(re.search(r"(?:afflicted with|inflicted with)\s+(?:an?\s+)?(?:impact-type|slow|root|frost|stun)|taking .*slow", desc, re.I))
        if cc_proc and not allow_cc:
            proc_cond *= 0.1 if "stagger" in desc.lower() else 0.0
        proc_dps = min(0.16, (float(m_proc.group(1)) / 100.0) * 0.16 * max(0.0, proc_cond) ** 0.5) * delta_levels
        dps_pct += proc_dps

    # Defensive enemy-debuff passives that increase damage taken.
    red = re.search(r"reduces?\s+(?:the\s+)?target(?:'s)?\s+" + ("pvp" if is_pvp else "pve") + r"\s+damage\s+tolerance\s+by\s+([0-9.]+)\s*%", desc, re.I)
    if red:
        unit = val_ctx["statPctPerUnit"].get("pvp_damage_boost_pct" if is_pvp else "pve_damage_boost_pct", 0.0)
        dps_pct += max(0.0, unit) * float(red.group(1)) * lv_scale * 0.6
    def_red = re.search(r"reduces?\s+(?:the\s+)?target(?:'s)?\s+defense\s+by\s+([0-9.]+)\s*%", desc, re.I)
    if def_red:
        conditional = bool(re.search(r"afflicted with .*?(stagger|impact)", desc, re.I))
        dps_pct += min(0.08, float(def_red.group(1)) * 0.003) * delta_levels * (0.15 if conditional and not allow_cc else 1.0)
    if re.search(r"reduces?\s+the\s+cooldown\s+of", desc, re.I):
        dps_pct += 0.025 * delta_levels

    # Healing and shielding passives, excluding MP restoration.
    if re.search(r"heal|restores?[^.]{0,60}\bhp\b|restores?\s+[0-9.]+%\s*(?:max\s*)?hp|lifesteal", desc, re.I) and not re.search(r"reduce[s]?\s+the\s+target's\s+incoming heal", desc, re.I):
        ehp_pct += 0.065 * max(0.35, cond_mult) * delta_levels
    shield_p = re.search(r"(?:protective shield|blocks damage equaling)[^.]{0,100}?([0-9.]+)\s*%\s*of\s*max\s*hp", desc, re.I) or re.search(r"blocks damage equaling\s*([0-9.]+)\s*%\s*of\s*max\s*hp", desc, re.I)
    if shield_p:
        ehp_pct += min(0.18, 0.025 + float(shield_p.group(1)) * 0.006) * delta_levels
    elif re.search(r"protective shield|spirit protection", desc, re.I):
        ehp_pct += 0.045 * delta_levels
    endured = re.search(r"endurance\s+by\s+([0-9.]+)\s*%", desc, re.I)
    if endured:
        ehp_pct += float(endured.group(1)) * lv_scale
    if not allow_cc:
        pass
    elif re.search(r"(?:impact-type|ailment-type|mental-type)[^.]{0,35}chance", desc, re.I):
        dps_pct += 0.012 * delta_levels
    if val_ctx.get("isPvP"):
        resist = re.search(r"(?:status effect|impact-type|mental-type|ailment-type)[^.]{0,30}resist[^.]{0,12}by\s*([0-9.]+)\s*%", desc, re.I)
        if resist:
            ehp_pct += min(0.08, float(resist.group(1)) * 0.003) * delta_levels

    comb = off_w * dps_pct + def_w * ehp_pct
    return round(dps_pct, 3), round(ehp_pct, 3), round(comb, 3)


def _specialty_role(sp):
    """Shared semantic role of a Specialty, independent of mislabelled database effect types."""
    txt = str((sp or {}).get("text") or "")
    low = re.sub(r"\[[^\]]*\]", " ", txt).lower().strip()
    cl = _classify_spec_text(sp)
    et = ((sp or {}).get("effect") or {}).get("type") or ""

    if re.search(r"\bstagger\b", low) and not re.search(r"cooldown|\+\s*\d+%?\s*damage\b", low):
        return "stagger"
    if re.search(r"\bmp\b", low) and not re.search(r"\bmp damage\b", low):
        if not re.search(r"cooldown.*-\d|trigger|extra damage|multi-hit", low):
            return "mp"
    if re.search(r"-\s*\d+(?:\.\d+)?%\s*incoming heal", low) or "mp damage" in low:
        return "pvp"
    if cl.get("resetOnKill") or re.search(r"on (?:defeating|kill|player kill)", low):
        return "kill"

    if re.search(r"damage boost reduction|-\s*\d+(?:\.\d+)?%\s*(?:target'?s?|enemy)?\s*(?:pve |pvp )?damage boost|reduce enemy attack speed|-\s*\d+\s*enemy accuracy", low):
        return "defensive"
    if re.search(r"status effect resist|impact-type resist", low) and re.match(r"^-|reduc", low):
        return "cc"
    if re.search(r"^\+\s*\d+(?:\.\d+)?%\s*move speed(?!\s*reduction)", low):
        return "utility"
    if re.search(r"move speed reduction|^slows?\b|-\s*\d+(?:\.\d+)?%\s*move speed|pull", low) and not re.search(r"cooldown|aoe|damage", low):
        return "cc"
    if re.search(r"-\s*\d+(?:\.\d+)?%\s*enemy combat speed", low):
        return "cc"

    if re.search(r"\+\s*\d+(?:\.\d+)?s\b.*(?:duration|damage over time)", low):
        return "cc" if _spec_option_dead_vs_cc_immune(sp) else "duration"
    if re.search(r"chance to remove \d+ buff", low):
        return "pvp"
    # Cooldown and cross-skill synergies are evaluated by their target.
    if cl.get("crossCdRed") or cl.get("crossReset") or re.search(r"cooldown", low):
        return "cooldown"

    offensive = bool(re.search(
        r"extra damage|more damage|additional damage|delayed damage|additional strikes|multi-hit|double chance|perfect chance|"
        r"chance to activate skill|spirit critical hit|regains? four elements|keeps .* stacks|"
        r"\+\s*\d+(?:\.\d+)?%\s*caster'?s?\s*critical damage boost|extra insignia|"
        r"damage over time interval|damage over time intervals|inflicts damage over time|damage over time for|"
        r"ignores block|skill speed|combat speed|attacking speed|casting time|"
        r"adds .*chain skill|consecutive use|trigger|activates|"
        r"\+\s*\d+(?:\.\d+)?%?\s*(?:additional\s+)?(?:skill\s+)?(?:critical hit|damage|attack|accuracy|skill accuracy)|"
        r"lands as (?:a )?critical|critical hit on|increases skill accuracy|"
        r"deals damage \d+ additional|penetration|element boost|spirit stats|fire and water boost",
        low))
    if "critical hit resist" in low and not low.startswith("-"):
        offensive = False
    if re.search(r"-\s*\d+(?:\.\d+)?%?\s*(?:enemy\s+|target\s+)?combat speed", low):
        offensive = False
    if et in ("dmg_pct", "crit_pct", "extra_use") and cl.get("kind") in ("offensive", "hybrid"):
        if not re.search(r"damage tolerance", low):
            offensive = True
    if re.search(r"-\s*\d+(?:\.\d+)?%\s*target defense|tolerance reduction", low):
        offensive = True

    defense = bool(re.search(
        r"absorbs? .*hp|hp absorbed|hp restored|restores? .*\bhp\b|heal|protective shield|"
        r"damage tolerance|\+\s*\d+(?:\.\d+)?%?\s*(?:defense|block|evasion|max hp)|"
        r"status effect resist|impact-type resist|element tolerance|invincib|"
        r"removes? (?:up to \d+ |\d+ |all )?debuffs?|cleans|hp regen|hp limit|"
        r"reduces attack by|projectile immunity",
        low))
    if "ignores block" in low and not re.search(r"absorbs?|heal", low):
        defense = False
    if re.search(r"breaks protective shields|removes protective shields", low):
        defense = False
        if not offensive:
            return "pvp"

    if cl.get("crossAmp") or re.match(r"^x\s*\d", txt, re.I):
        return "amplify"
    if offensive and defense:
        return "hybrid"
    if defense:
        return "defensive"
    if offensive:
        return "offensive"
    if cl.get("cc") or et == "cc" or re.search(r"\b(seal|slow|frost|airborne|blind|knock back)\b", low):
        return "cc"
    if re.search(r"changes to aoe|deals aoe damage", low):
        return "aoe"
    if et == "duration_up" or re.search(r"\+\s*\d+(?:\.\d+)?s .*duration", low):
        return "duration"
    return "utility"


def _specialty_target_role(name, smap, fallback="offensive"):
    sk = (smap or {}).get(name)
    if not sk:
        return fallback
    tags = set(sk.get("tags") or [])
    desc = str(sk.get("desc") or "").lower()
    damage = float(sk.get("atkRatio") or 0) > 0 or float(sk.get("damageBase") or 0) > 0
    off_buff = any((b.get("stat") in OFFENSIVE_BUFF_STATS) for b in (sk.get("buffs") or []))
    def_buff = any((b.get("stat") in _UPTIME_DEF_STATS) for b in (sk.get("buffs") or []))
    if off_buff:
        return "hybrid" if def_buff else "offensive"
    if damage:
        return "hybrid" if (def_buff or "damage tolerance" in desc) else "offensive"
    if def_buff or tags & {"shield", "defensive", "heal"} or re.search(r"defen[cs]e|block|protective|restores? .*hp", desc):
        return "defensive"
    if re.search(r"\bsummons?\b|\baura\b.*\bdeals\b", desc):
        return "offensive"
    if re.search(r"attack|damage boost|critical|combat speed", desc):
        return "offensive"
    return "utility"


def _skill_specialty_roles(sk, sp, smap):
    role = _specialty_role(sp)
    txt = str(sp.get("text") or "")
    # Extra uses and chains inherit the role of the skill they enable.
    chain = re.search(r"adds\s*\[([^\]]+)\]\s*chain skill", txt, re.I)
    if chain and role == "offensive" and chain.group(1) in (smap or {}):
        if _is_cc_only_skill(smap[chain.group(1)]):
            return "cc"
        linked = _specialty_target_role(chain.group(1), smap)
        return linked if linked != "utility" else role
    if role == "offensive" and re.search(r"consecutive use", txt, re.I):
        base_role = _specialty_target_role(sk.get("name"), {**(smap or {}), sk.get("name"): sk})
        if base_role == "defensive":
            return "defensive"
    if role == "cooldown":
        names = re.findall(r"\[([^\]]+)\]", txt)
        before = txt.lower().split("cooldown")[0]
        targets = re.findall(r"\[([^\]]+)\]", txt[:len(before)]) if before else []
        if "mastery skill" in txt.lower() or "all skill" in txt.lower():
            return "hybrid" if targets else "offensive"
        target_name = targets[0] if targets else sk.get("name")
        return _specialty_target_role(target_name, smap)
    if re.search(r"(?:damage tolerance|\bdefen[cs]e)\b.*\bto (?:the )?(?:\w+ )?spirits?\b|spirit'?s hp", txt, re.I):
        return "utility"
    if role == "defensive" and re.search(r"damage boost and damage tolerance", txt, re.I):
        return "hybrid"
    if role == "amplify":
        m = re.search(r"\[([^\]]+)\]", txt)
        if "damage boost effect" in txt.lower():
            return "offensive"
        return _specialty_target_role(m.group(1), smap) if m else "utility"
    if role == "duration":
        base = _specialty_target_role(sk.get("name"), {**smap, sk.get("name"): sk})
        if re.search(r"summon|aura|spirit", str(sk.get("desc") or ""), re.I) and base == "utility":
            return "offensive"
        if sk.get("debuffs") and not (float(sk.get("atkRatio") or 0) <= 0 and base == "defensive"):
            return "offensive"
        return base
    return role


def _skill_goal_mode(goals, skill_path, off_w, def_w):
    gs = set(goals or [])
    if "pvp" in gs and "pve" not in gs:
        return "pvp"
    if skill_path == "offensive" or (skill_path is None and "dps" in gs and "tank" not in gs):
        return "offense"
    if skill_path == "defensive" or (skill_path is None and "tank" in gs and "dps" not in gs):
        return "defense"
    if skill_path is None and def_w > off_w * 1.5:
        return "defense"
    return "balanced"


def _engine_best_specs_for_skill(se, bspec, target, sc, sk, skill_name, level, off_w, def_w, cc_immune,
                                 goals=None, skill_path=None):
    """Pick optimal Specialty indices from paired simulation deltas, honoring the selected goal.
    MP is a last resort unless the simulated rotation runs out of MP; pure sustain does not
    displace offensive choices in a Max DPS build without a real DPS gain."""
    specs_list = sk.get("specialties") or []
    if not specs_list:
        return [], {}
    slots = specialty_slot_count(level)
    if slots <= 0:
        return [], {}
    unlocked = []
    for idx, sp in enumerate(specs_list):
        if int(sp.get("level") or 0) <= int(level):
            if cc_immune and _spec_option_dead_vs_cc_immune(sp):
                continue
            unlocked.append(idx + 1)
    if not unlocked:
        return [], {}
    if len(unlocked) <= slots:
        return sorted(unlocked), {}

    sc_fast = dataclasses.replace(sc, duration_sec=min(40.0, float(sc.duration_sec)))
    deltas = se.evaluate_spec_deltas_crn(
        bspec, target, sc_fast, SKILLS_DB, skill_name, int(level), unlocked, n_iters=4
    )
    smap, _ = _class_skill_map(bspec.class_key)
    if goals is None:
        mode = "offense" if off_w >= def_w * 4 else ("defense" if def_w > off_w * 1.5 else "balanced")
    else:
        mode = _skill_goal_mode(goals, skill_path, off_w, def_w)
    multi = int(getattr(target, "targets", 1) or 1) > 1
    parse_specialty = _load_app_module("specialty_fixes").parse_specialty
    scored = []
    for idx in unlocked:
        sp = specs_list[idx - 1]
        d = deltas.get(idx) or {}
        dps_d = float(d.get("dpsDeltaPct") or 0.0)
        ehp_d = float(d.get("ehpDeltaPct") or 0.0)
        role = _skill_specialty_roles(sk, sp, smap)
        txt = str(sp.get("text") or "")
        low = txt.lower()
        ps = parse_specialty(sp, idx)
        meta = _classify_spec_text(sp)
        bottle = float(d.get("baseMpStarved") or 0.0)
        mp_useful = role == "mp" and bottle >= 3.0 and (
            dps_d >= 0.5 or float(d.get("mpStarved") or 0.0) <= bottle * 0.5
        )

        # Ignore tiny stochastic changes; they must not reverse a clearly offensive or defensive effect.
        if abs(dps_d) < 0.08:
            dps_d = 0.0
        if abs(ehp_d) < 0.08:
            ehp_d = 0.0

        # Intrinsic value is used for manual/reactive skills that the fight simulation did not cast,
        # and for qualitative effects that cannot be represented directly in combat totals.
        intrinsic_off = 0.0
        intrinsic_def = 0.0
        damage_pct = max(0.0, ps.skill_dmg_pct + ps.cc_immune_dmg_pct * (1.0 if cc_immune else 0.0)
                         + ps.single_target_dmg_pct / max(1, int(getattr(target, "targets", 1) or 1)))
        intrinsic_off += min(12.0, damage_pct) * 0.045
        intrinsic_off += min(50.0, ps.skill_multi_hit_pct) * 0.006
        if ps.guaranteed_crit:
            intrinsic_off += 0.35
        intrinsic_off += min(ps.self_speed_pct, 50.0) * 0.012
        intrinsic_def += min(20.0, ps.heal_hp_pct + ps.shield_hp_pct) * 0.025
        intrinsic_def += min(30.0, ps.pvp_tol_pct if getattr(target, "is_pvp", False) else ps.pve_tol_pct) * 0.025
        intrinsic_def += min(300.0, ps.block_flat) * 0.001

        if role in ("offensive", "hybrid"):
            intrinsic_off = max(intrinsic_off, 0.20)
        if role in ("defensive", "hybrid"):
            intrinsic_def = max(intrinsic_def, 0.20)
        if meta.get("crossCdRed") or meta.get("crossReset") or ps.self_cdr_sec or ps.remove_cooldown:
            if role == "offensive":
                intrinsic_off = max(intrinsic_off, 0.38)
            elif role == "defensive":
                intrinsic_def = max(intrinsic_def, 0.38)
            elif role == "hybrid":
                intrinsic_off = max(intrinsic_off, 0.32)
                intrinsic_def = max(intrinsic_def, 0.32)

        # Purely situational or mode-specific options.
        low_value = False
        if role == "kill":
            low_value = not multi
        elif role == "pvp":
            low_value = not getattr(target, "is_pvp", False)
        elif role == "aoe":
            low_value = not multi
            if multi:
                intrinsic_off = max(intrinsic_off, 0.35)
        elif role == "stagger":
            low_value = True
        elif role == "cc":
            low_value = bool(cc_immune)
        if "less targets" in low and multi and int(getattr(target, "targets", 1) or 1) >= 4:
            intrinsic_off *= 0.3
        if re.search(r"\bpvp\b", low) and not re.search(r"\bpve\b", low) and not getattr(target, "is_pvp", False):
            low_value = True
        if re.search(r"\bpve\b", low) and not re.search(r"\bpvp\b", low) and getattr(target, "is_pvp", False):
            low_value = True

        # A cross-skill effect whose only target is unavailable cannot help this loadout.
        cross_targets = [t for t, _ in ps.cross_skill_cdr if not t.startswith("*")] + list(ps.reset_skills)
        unavailable = bool(cross_targets and not any(t == skill_name or t in bspec.skill_levels for t in cross_targets))
        if unavailable:
            low_value = True

        off_up = max(0.0, float(d.get("offensiveUptimeDeltaPct") or 0.0))
        def_up = max(0.0, float(d.get("defensiveUptimeDeltaPct") or 0.0))
        # Maintained buffs: credit only the side of the buff that actually matches its effect.
        is_cdr = role in ("offensive", "defensive", "hybrid") and (
            bool(ps.cross_skill_cdr) or ps.self_cdr_sec > 0 or ps.duration_add_sec > 0 or ps.remove_cooldown or ps.cooldown_pct > 0
        )

        tier = 2
        if mode == "offense":
            score = off_w * dps_d
            if role in ("defensive", "mp"):
                # A secondary sustain/MP option is acceptable under Max DPS only if it produces DPS.
                if dps_d >= 0.25 and (role != "mp" or mp_useful):
                    tier = 2
                else:
                    tier = 1 if role == "defensive" else 0
                    score = 0.01 * max(0.0, ehp_d) + intrinsic_def * 0.01
                    if role == "mp":
                        score = 0.0
            elif role == "stagger":
                tier = 0
                score = -0.1
            else:
                # Preserve maintained defensive uptime only as a small secondary benefit when
                # the enabling Specialty also contributes through repeated damage.
                if is_cdr and def_up >= 5.0 and dps_d >= 0:
                    score += min(1.0, def_up * 0.015)
                if is_cdr and off_up >= 5.0:
                    score += min(1.5, off_up * 0.025)
                if score < intrinsic_off * 0.5 and dps_d >= -0.35:
                    score = max(score, intrinsic_off * 0.5)
                elif float(d.get("baseCasts") or 0) <= 0 and float(d.get("casts") or 0) <= 0:
                    score += intrinsic_off
                if role == "utility":
                    tier = 1
                    score = 0.02 + (0.01 if "mobile" in low else 0.0)
                elif role == "cc":
                    score += 0.0 if cc_immune else 0.3
        elif mode == "defense":
            score = def_w * ehp_d * 0.15 + off_w * dps_d * 0.35
            # Diminishing returns prevent repeated lifesteal from overwhelming other defensive choices.
            if ehp_d > 0:
                score = def_w * (12.0 * math.log1p(ehp_d / 12.0)) * 0.30 + off_w * max(-2.0, dps_d) * 0.25
            if is_cdr and def_up >= 5.0:
                score += min(3.0, def_up * 0.05)
            if role in ("defensive", "hybrid"):
                score += max(intrinsic_def, 0.25) * def_w
            elif role == "offensive":
                score += intrinsic_off * 0.3
            elif role == "mp":
                if not mp_useful:
                    tier = 0
                    score = 0.0
            elif role == "utility":
                tier = 1
                score = 0.02
            elif role == "cc" and not cc_immune:
                score += 0.2
        else:
            dw = max(def_w, 0.0)
            # Compress extreme sustain values; keep the relative ordering.
            ehp_eff = (15.0 * math.log1p(ehp_d / 15.0)) if ehp_d > 0 else max(-5.0, ehp_d)
            score = off_w * dps_d + dw * ehp_eff * 0.30
            if is_cdr:
                score += min(1.5, off_up * 0.025)
                if def_up >= 5.0:
                    # Keeping a damage-mitigation buff active is reliable protection, unlike
                    # lifesteal that is partly wasted at full health.
                    score += min(40.0, def_up) * (0.06 * off_w + 0.12 * dw)
            if mode == "pvp":
                if role == "cc" and not cc_immune:
                    score += 1.2
                elif role == "pvp":
                    score += 1.0
                elif role == "utility" and re.search(r"range|mobile|moves|remove|cleans|stealth|buffs", low):
                    score += 0.65
                if role == "defensive" and re.search(r"resist|removes|cleans|invincib", low):
                    score += 0.6
            if role in ("offensive", "hybrid") and dps_d >= -0.35:
                score = max(score, off_w * intrinsic_off * 0.5 + (dw * intrinsic_def if role == "hybrid" else 0.0))
            if role == "defensive":
                score += dw * intrinsic_def
            if role == "mp" and not mp_useful:
                tier = 0
                score = 0.0
            elif role == "utility":
                if mode != "pvp" or score < 0.1:
                    tier = 1
                    score = max(score, 0.02)
            elif role == "cc" and not cc_immune and mode != "pvp":
                score += 0.25

        if mode == "offense" and role not in ("defensive", "mp") and dps_d <= -1.0:
            # A nominal damage upgrade that measurably hurts the rotation must not outrank a neutral option.
            if def_up < 10.0 or dps_d <= -3.0:
                tier = 0
                score = -0.1 + dps_d * 0.001
        elif mode != "defense" and mode != "offense" and dps_d <= -3.0 and ehp_d <= 0.0 and role in ("offensive", "hybrid"):
            tier = 0
            score = -0.1 + dps_d * 0.001

        if low_value:
            tier = -1 if (role == "cc" and cc_immune) or unavailable else 0
            score = -0.2 if tier < 0 else -0.05
        scored.append(((tier, round(score, 5)), idx))
    scored.sort(key=lambda x: (-x[0][0], -x[0][1], x[1]))
    chosen = [idx for (tier, _), idx in scored[:slots] if tier >= 0]
    return sorted(chosen), deltas


def _skill_investment_value(se, ck, sk, sd, level, specs, target, off_w, def_w, allow_cc, mode):
    """Estimate the full leveling value of an active skill or stigma.
    Combines measured simulation deltas with damage share, buff coverage and the expected use
    of reactive skills, which a short marginal +1-level simulation cannot fully represent."""
    rs = se.classify_and_resolve_skill(ck, sk, max(1, int(level)), list(specs or []))
    desc = str(sk.get("desc") or "")
    low = desc.lower()
    tags = set(sk.get("tags") or [])
    span = 19.0
    sim_dps = float(sd.get("dpsPctPerLevel") or 0.0) * span
    sim_ehp = float(sd.get("ehpPctPerLevel") or 0.0) * span
    cd = max(0.0, float(rs.cooldown or 0.0))
    cpm = float(sd.get("castsPerMin") or 0.0)
    up = float(sd.get("buffUptimePct") or 0.0) / 100.0
    share = float(sd.get("damageSharePct") or 0.0)

    # Reactive skills are saved for a mechanic; value occasional use without treating them as spammed.
    if cpm <= 0 and not rs.is_spacebar_cc_break:
        available = 60.0 / cd if cd > 0 else 3.0
        cpm_eff = available * (0.55 if rs.usage_class == "manual" else 0.75)
        if rs.usage_class == "manual":
            # Situational movement and reactive skills are not repeated on every short cooldown.
            cpm_eff = min(cpm_eff, 4.0)
    else:
        cpm_eff = cpm
    ratio = float(sk.get("atkRatio") or 0.0)
    flat = float(sk.get("flatDmg") or 0.0)
    has_damage = ratio > 0 or flat > 0 or float(sk.get("damageBase") or 0) > 0
    off = 0.0
    deff = 0.0
    if has_damage:
        if share > 0:
            off = share * 0.105
        else:
            power = ratio if ratio > 0 else float(sk.get("damageBase") or 0) / 25.0
            hm = re.search(r"per hit\s*\((\d+)\s*hits?\)", low)
            if hm:
                power *= max(1, int(hm.group(1)))
            off = min(2.2, power / 100.0 * cpm_eff / 12.0)
        if rs.is_dash_or_pull and share <= 0:
            off *= 0.75
        # Burst skills concentrate damage into a short window; flat level scaling is also larger on stigmas.
        if cd >= 20.0 or sk.get("category") == "Dp":
            power = ratio if ratio > 0 else float(sk.get("damageBase") or 0.0) / 25.0
            hits = 1
            hit_m = re.search(r"per hit\s*\((\d+)\s*hits?\)", low)
            if hit_m:
                hits = max(1, int(hit_m.group(1)))
            burst = min(1.6, (power * hits / 100.0) * 0.16)
            if rs.is_dash_or_pull:
                burst *= 0.65
            off = max(off, burst) + min(off, burst) * 0.25

    buff_dur = 0.0
    for b in rs.buffs:
        if b.get("fromSpec"):
            continue
        stat = b.get("stat") or ""
        val = max(0.0, float(b.get("valuePct") or 0.0))
        dur = max(0.0, float(b.get("duration") or 0.0))
        buff_dur = max(buff_dur, dur)
        coverage = max(up, min(1.0, cpm_eff * dur / 60.0))
        # Reactive mitigation is used during incoming damage, so its effective value exceeds raw uptime.
        defensive_coverage = max(coverage, min(0.6, 0.18 + 0.06 * cpm_eff))
        offensive_coverage = max(coverage, min(0.5, coverage * 1.8)) if cd >= 30 else coverage
        if stat in ("dmg_pct", "attack_pct", "attack_inc_pct", "speed_pct", "combat_speed_pct", "critdmg_pct", "crit_pct",
                    "pve_dmg_boost_pct", "crit_dmg_boost_pct"):
            off += min(2.5, val / 100.0 * offensive_coverage * 7.0)
        elif stat == "pvp_dmg_boost_pct":
            if target.is_pvp:
                off += min(2.5, val / 100.0 * offensive_coverage * 7.0)
        elif stat in ("dmg_reduction_pct", "damage_reduction_pct", "pve_tol_pct", "max_hp_pct", "def_pct"):
            deff += min(3.0, val / 100.0 * defensive_coverage * 9.0)
        elif stat == "pvp_tol_pct":
            if target.is_pvp:
                deff += min(3.0, val / 100.0 * max(coverage, 0.15) * 9.0)
        elif stat in ("shield_hp_pct", "heal_hp_pct"):
            deff += min(2.5, val / 100.0 * min(6.0, cpm_eff) * 1.5)

    for d in rs.debuffs:
        if d.get("fromSpec"):
            continue
        stat = d.get("stat") or ""
        val = max(0.0, float(d.get("valuePct") or 0.0))
        coverage = min(1.0, cpm_eff * float(d.get("duration") or 5.0) / 60.0)
        if stat in ("def_down_pct", "dmg_taken_up_pct", "pve_tol_down_pct", "pvp_tol_down_pct"):
            off += min(1.8, val / 100.0 * coverage * 3.0)
        elif stat in ("atk_down_pct", "enemy_atk_down_pct"):
            deff += min(1.5, val / 100.0 * coverage * 5.0)

    # Persistent auras and summons keep attacking after the summoning cast.
    aura = re.search(r"(?:summons?|summon)\b[^.]*\b(?:lasts for|for)\s+(\d+(?:\.\d+)?)\s*s", low)
    if aura and re.search(r"\baura\b|fights alongside|\borb\b|attacks their target|periodically", low):
        aura_cd = re.search(r"attack cooldown:\s*(\d+(?:\.\d+)?)\s*s", low)
        coverage = min(1.0, cpm_eff * float(aura.group(1)) / 60.0)
        if aura_cd and ratio > 0:
            attacks = 60.0 / max(1.0, float(aura_cd.group(1))) * coverage
            off = max(off, min(2.2, ratio / 100.0 * attacks / 20.0))
        else:
            off += 0.55 * coverage

    if sk.get("category") == "Dp" and not rs.is_stagger_window_only:
        # Stigma levels unlock additional effects at 10, 15 and 20.
        smap_up, _ = _class_skill_map(ck)
        up_off = 0.0
        up_def = 0.0
        multi = int(getattr(target, "targets", 1) or 1) > 1
        for upg in sk.get("specialties") or []:
            if int(upg.get("level") or 0) <= 5:
                continue
            ur = _skill_specialty_roles(sk, upg, smap_up)
            ut = str(upg.get("text") or "").lower()
            if not allow_cc and (ur == "cc" or _spec_option_dead_vs_cc_immune(upg)):
                continue
            if ur in ("mp", "stagger", "kill", "utility") or (ur == "aoe" and not multi):
                continue
            if ur == "cc":
                if allow_cc:
                    up_off += 0.08
                continue
            if ur == "pvp":
                if target.is_pvp:
                    up_off += 0.10
                continue
            if ur in ("offensive", "hybrid"):
                up_off += 0.12
            if ur in ("defensive", "hybrid"):
                up_def += 0.12
        usage_factor = 0.55 if rs.is_dash_or_pull else 1.0
        off += min(0.36, up_off) * usage_factor
        deff += min(0.36, up_def) * usage_factor

    if mode == "pvp" and re.search(r"(?:impact-type|status effect|mental-type|ailment-type) resist", low):
        deff += 0.65

    # Skills whose text describes support that has no structured numeric effect.
    if not has_damage and not rs.buffs and not rs.debuffs:
        if re.search(r"restores? .*\bhp\b|heal", low):
            deff += min(2.2, 0.8 + 0.15 * cpm_eff)
        elif re.search(r"protective shield|defen[cs]e|block|damage tolerance|invincib|prevents? .*hp", low):
            deff += 1.1
        elif re.search(r"summon|spirit|orb", low):
            off += 0.9
        elif re.search(r"increases? .*(attack|damage|critical|combat speed)", low):
            off += 0.8
    elif not has_damage and "heal" in tags:
        deff = max(deff, min(2.2, 0.8 + 0.15 * cpm_eff))

    # Intrinsic shields and defensive effects attached to damaging skills.
    base_def = bool(re.search(r"protective shield|increases? (?:the caster's )?(?:defen[cs]e|block)|restores? [^.]{0,30}\bhp\b", low))
    if base_def and deff <= 0:
        deff += 0.55
    if rs.shield_hp_pct or rs.heal_hp_pct:
        # Specialty sustain is supporting value only; do not let it dominate the skill's base role.
        if not has_damage:
            deff = max(deff, min(1.8, (rs.shield_hp_pct + rs.heal_hp_pct) * 0.04))

    if rs.triggers or rs.resets:
        enabled = [x for x in list(rs.triggers) + list(rs.resets) if x]
        if enabled:
            off += 0.18 if not rs.is_dash_or_pull else 0.08
    if allow_cc and rs.is_cc_skill and not target.cc_immune:
        # Control is useful in PvP and against non-boss targets.
        if mode == "pvp":
            off += 0.25
            deff += 0.20
    if mode == "tank" or mode == "defense":
        if sk.get("enmity") or "enmity" in tags or "taunt" in low:
            deff += 0.12

    off = max(off, sim_dps if not rs.is_spacebar_cc_break else 0.0)
    deff = max(deff, sim_ehp)

    if rs.is_spacebar_cc_break:
        # Keep the fixed escape skill usable without making it a top damage investment.
        return 0.0, 0.6, 0.9

    if mode == "offense":
        combined = off_w / 1.5 * off + min(def_w, 0.05) * deff
    elif mode == "defense":
        combined = off_w * off + def_w / 1.65 * deff
    else:
        combined = (off_w / 1.15) * off + (def_w / 1.0) * deff * 0.85
    return off, deff, max(0.0, combined)


def _preview_specialties(sk, level, fight_profile_id, goals, skill_path, cc_immune, mode, smap):
    """Quick preview uses the same goal priorities as the refined Specialty comparison."""
    slots = specialty_slot_count(level)
    opts = sk.get("specialties") or []
    ranked = []
    multi = fight_profile_id == "aoe"
    for i, sp in enumerate(opts, 1):
        if not specialty_option_unlocked(sp, level):
            continue
        if cc_immune and _spec_option_dead_vs_cc_immune(sp):
            continue
        role = _skill_specialty_roles(sk, sp, smap)
        tier = 2
        if role == "mp" or role == "stagger" or (role == "aoe" and not multi) or (role == "kill" and not multi):
            tier = 0
        elif role == "cc" and cc_immune:
            tier = -1
        elif role == "pvp" and mode != "pvp":
            tier = 0
        elif mode == "offense" and role in ("defensive", "utility"):
            tier = 1
        elif mode == "defense" and role == "utility":
            tier = 1
        score = _spec_score(sp, fight_profile_id, goals, skill_path, _legacy_cc=not cc_immune)
        if mode == "defense" and role in ("defensive", "hybrid"):
            score += 10.0
        elif mode == "pvp" and role == "cc" and not cc_immune:
            score += 5.0
        if tier >= 0:
            ranked.append((tier, score, -i, i))
    ranked.sort(reverse=True)
    return sorted(row[3] for row in ranked[:max(0, slots)])


def compute_skill_level_compare(body, fast_preview=False):
    """Skill & Ability Level Current vs. Optimized comparison — driven directly by sim_engine
    (build_valuation_context, score_skill_level_delta, evaluate_spec_deltas_crn, evaluate_loadout_pair_crn)
    so Skills & Stigmas agrees 100% with the Build Simulator, Daevanion, Gear, and Roadmap.
    When fast_preview=True, returns quick estimates in <250ms for progressive background UI updates."""
    se = _get_sim_engine()
    region = body.get("region") or "nae"
    server_id = body.get("serverId")
    name = (body.get("name") or "").strip()
    goals = [g for g in (body.get("goals") or ["dps", "pve"]) if g in GOALS] or ["dps", "pve"]

    prof = None
    if server_id and name:
        with PROFILE_LOCK:
            _, prof = find_profile(region, server_id, name)

    snap = prof["history"][-1] if prof and prof.get("history") else None
    cls_hint = body.get("classKey") or body.get("className") or (snap.get("className") if snap else None)
    ck = _norm_class_key(cls_hint or "templar")
    skill_map, _ = _class_skill_map(ck)

    cc_immune_in = body.get("ccImmune")
    fp_in = body.get("fightProfile")
    if fp_in in FIGHT_PROFILES:
        fight_profile_id = fp_in
    elif "pvp" in goals and "pve" not in goals:
        fight_profile_id = "pvp"
    elif "tank" in goals and "dps" not in goals:
        fight_profile_id = "tank"
    else:
        fight_profile_id = "single_target"
    if cc_immune_in is not None:
        cc_immune = bool(cc_immune_in)
        if not cc_immune and FIGHT_PROFILES[fight_profile_id].get("ccImmune"):
            fight_profile_id = "pvp" if "pvp" in goals else "aoe"
        elif cc_immune and not FIGHT_PROFILES[fight_profile_id].get("ccImmune"):
            fight_profile_id = "single_target"
    else:
        cc_immune = bool(FIGHT_PROFILES[fight_profile_id].get("ccImmune"))

    skill_path = resolve_skill_path(body.get("skillPath"), prof, goals)
    off_w, def_w, allow_cc = _engine_goal_weights(goals, skill_path)
    if cc_immune:
        allow_cc = False

    snap_working = None
    if snap:
        snap_working = json.loads(json.dumps(snap))
        apply_stigma_max(snap_working, prof or {})
        apply_active_selection(snap_working, prof or {})
        apply_skill_levels(snap_working, prof or {})

    combat_stats = character_combat_stats(snap_working) if snap_working else neutral_combat_stats()
    sim_stats, _ = _combat_stats_to_sim(combat_stats)
    profile_loadout, ref_levels = _loadout_from_profile(prof, ck)
    meta_loadout = build_meta_loadout(ck, goals=goals, fight_profile_id=fight_profile_id, ref_levels=ref_levels)
    for _cat in ("Active", "Passive", "Dp"):
        if not profile_loadout.get(_cat):
            profile_loadout[_cat] = dict(meta_loadout.get(_cat) or {})

    snap_by_cat = {"Active": {}, "Passive": {}, "Dp": {}}
    if snap_working:
        for s in snap_working.get("skills") or []:
            cat = s.get("category")
            if cat in snap_by_cat and s.get("name"):
                snap_by_cat[cat][s["name"]] = s

    hold_weave = body.get("holdLmbRmb", True) is not False
    delay_ms = int(body.get("macroDelayMs", 10) or 10)
    if delay_ms not in MACRO_DELAY_CHOICES:
        delay_ms = 10
    duration_sec = 60.0
    if body.get("durationSec") not in (None, "", 0):
        try:
            duration_sec = max(15.0, min(300.0, float(body.get("durationSec"))))
        except (TypeError, ValueError):
            duration_sec = 60.0

    qb = (snap_working or {}).get("quickBar") if snap_working else None
    cur_layout = body.get("macroLayout") if isinstance(body.get("macroLayout"), dict) else None
    if cur_layout is None and qb:
        cast_b = {
            n: skill_map[n]
            for cat in ("Active", "Dp")
            for n in (profile_loadout.get(cat) or {})
            if n in skill_map
        }
        ql = quickbar_layout(qb, cast_b, CLASS_LMB_BASIC.get(ck))
        if ql:
            cur_layout = ql
            if qb.get("macroDelayMs"):
                delay_ms = max(10, int(qb.get("macroDelayMs") or 10))
                if delay_ms not in MACRO_DELAY_CHOICES:
                    delay_ms = 10

    saved_specs = ((prof or {}).get("overrides") or {}).get("skillOptions")
    qb_specs = (qb or {}).get("specialties") if isinstance(qb, dict) else None
    cur_specs = {}
    specs_customized = {}
    for n, lv in (profile_loadout.get("Active") or {}).items():
        sk = skill_map.get(n)
        if not sk or not sk.get("specialties"):
            continue
        pick = None
        is_custom = False
        if isinstance(saved_specs, dict) and n in saved_specs:
            pick = sanitize_specialties(sk, lv, saved_specs.get(n))
            is_custom = pick is not None
        elif isinstance(qb_specs, dict) and n in qb_specs:
            pick = sanitize_specialties(sk, lv, qb_specs.get(n))
            is_custom = pick is not None
        if pick is None:
            pick = default_specialties(sk, lv, "single_target", ["dps", "pve"], "balanced", _legacy_cc=not cc_immune)
        cur_specs[n] = pick
        specs_customized[n] = is_custom

    bosses = _sim_load_boss_library()
    is_pvp = (fight_profile_id == "pvp") or ("pvp" in goals and "pve" not in goals)
    base_target = bosses.get("pvp_duel" if is_pvp else "cradle_hard") or next(iter(bosses.values()))
    target = dataclasses.replace(base_target, cc_immune=bool(cc_immune))
    tdoc = _sim_load_tunables_doc()
    t_ov = {k: v["value"] for k, v in (tdoc.get("tunables") or {}).items()}
    sc = _app_scenario(
        body, target,
        duration_sec=duration_sec,
        hold_lmb_rmb=hold_weave,
        macro_delay_ms=delay_ms,
        use_space_cc_break=True,
        tunable_overrides=t_ov,
    )
    bspec = _app_build(ck, profile_loadout, cur_specs, cur_layout, sim_stats, snap, combat_stats)

    # Fast LRU cache check (always check full refined cache first — instant <4ms hit!)
    cache_key = json.dumps({
        "ck": ck, "goals": sorted(goals), "sp": skill_path, "fp": fight_profile_id,
        "cc": cc_immune, "loadout": profile_loadout, "specs": cur_specs,
        "stats": dataclasses.asdict(sim_stats), "lay": cur_layout, "tov": t_ov, "dur": duration_sec,
        "scenario": dataclasses.asdict(sc),
    }, sort_keys=True, default=str)
    if cache_key in _SKILL_COMPARE_CACHE:
        _SKILL_COMPARE_CACHE.move_to_end(cache_key)
        return copy.deepcopy(_SKILL_COMPARE_CACHE[cache_key])

    sc_val = dataclasses.replace(sc, duration_sec=min(40.0 if not fast_preview else 25.0, float(sc.duration_sec)))
    val_ctx = se.build_valuation_context(bspec, target, sc_val, SKILLS_DB, n_iters=2 if fast_preview else 5)
    skill_deltas = val_ctx.get("skillDeltas") or {}

    raw_items = {"Active": [], "Dp": [], "Passive": []}
    opt_loadout = {c: dict(v) for c, v in profile_loadout.items()}
    opt_specs_all = dict(cur_specs)
    amplifier_eval_cache = {}

    def _amplifier_eval(skill_name=None, lv=None):
        key = (skill_name, lv)
        if key not in amplifier_eval_cache:
            b = bspec if skill_name is None else dataclasses.replace(
                bspec, skill_levels={**bspec.skill_levels, skill_name: int(lv)})
            count = 1 if fast_preview else 3
            runs = [se.simulate_once(b, target, sc_val, SKILLS_DB, se.SplitMix64(20261228 + i)) for i in range(count)]
            sh = sum(float(r.get("shieldHealEhp") or 0) for r in runs) / count
            defense = se.defense_summary(runs)
            ehp = se.simulated_ehp(b, target, defense, sh, sc_val.duration_sec, scenario=sc_val)["ehp"] if defense is not None else 0.0
            amplifier_eval_cache[key] = (sum(float(r["dps"]) for r in runs) / count, ehp)
        return amplifier_eval_cache[key]

    for cat in ("Active", "Dp", "Passive"):
        if snap_by_cat[cat]:
            names_order = list(snap_by_cat[cat].keys())
        else:
            names_order = [s["name"] for s in SKILLS_DB["classes"].get(ck, []) if s.get("category") == cat]

        for n in names_order:
            sk = skill_map.get(n)
            snap_row = snap_by_cat[cat].get(n) or {}
            in_active = n in (profile_loadout.get(cat) or {})
            cur_lv = int(profile_loadout[cat][n]) if in_active else int(snap_row.get("level") or (1 if not snap_working else 0))
            icon_url = (sk.get("iconUrl") if sk else "") or snap_row.get("icon") or ""
            sd = skill_deltas.get(n) or {}
            casts_per_min = round(float(sd.get("castsPerMin") or 0.0), 1)
            dmg_share = 0.0

            spec_opts_ui = []
            if sk and sk.get("specialties"):
                for idx, sp in enumerate(sk.get("specialties") or []):
                    cl = _classify_spec_text(sp)
                    spec_opts_ui.append({
                        "index": idx + 1,
                        "level": int(sp.get("level") or 0),
                        "text": sp.get("text") or "",
                        "kind": cl["kind"],
                        "deadCc": cc_immune and _spec_option_dead_vs_cc_immune(sp),
                    })

            if not in_active or not sk:
                raw_items[cat].append({
                    "name": n,
                    "category": cat,
                    "active": False,
                    "iconUrl": icon_url,
                    "currentLevel": cur_lv,
                    "optimalLevel": cur_lv,
                    "levelAction": "keep",
                    "currentSpecs": [],
                    "optimalSpecs": [],
                    "specChanges": {"add": [], "remove": [], "keep": []},
                    "specsCustomized": False,
                    "specOptions": spec_opts_ui,
                    "dpsDeltaPct": 0.0,
                    "tankDeltaPct": 0.0,
                    "combinedGain": 0.0,
                    "gainPerLevel": 0.0,
                    "castsPerMin": 0.0,
                    "damageSharePct": 0.0,
                    "manualLevel": bool(snap_row.get("manualLevel")),
                    "autoLevel": snap_row.get("autoLevel"),
                })
                continue

            max_cap = max(20, cur_lv)
            is_spacebar = bool(sd.get("isSpacebar")) or _is_cc_break_skill(sk)
            is_stag = _is_stagger_window_skill(sk)
            is_dead_cc_skill = bool(cc_immune and _is_cc_only_skill(sk) and not is_spacebar)

            # Compute span_score (Lv.1 -> max_cap) from sim_engine
            goal_mode = _skill_goal_mode(goals, skill_path, off_w, def_w)
            lv_off, lv_def = off_w, def_w
            if goal_mode == "offense":
                lv_def = min(def_w, 0.05)
            if is_dead_cc_skill:
                span_score = 0.0
                dps_per_lv = 0.0
                ehp_per_lv = 0.0
            elif cat == "Passive":
                p_dps, p_ehp, p_comb = _passive_skill_engine_delta(val_ctx, sk, max(1, max_cap - 1), lv_off, lv_def, allow_cc)
                span_score = p_comb
                dps_per_lv = p_dps / max(1, max_cap - 1)
                ehp_per_lv = p_ehp / max(1, max_cap - 1)
            else:
                iv_off, iv_def, iv_comb = _skill_investment_value(
                    se, ck, sk, sd, cur_lv, cur_specs.get(n) or [], target, off_w, def_w, allow_cc, goal_mode
                )
                span_score = iv_comb
                dps_per_lv = float(sd.get("dpsPctPerLevel") or 0.0)
                ehp_per_lv = float(sd.get("ehpPctPerLevel") or 0.0)
                # Keep displayed gains consistent with the effects used to recommend the level.
                dps_per_lv = max(dps_per_lv, iv_off / 38.0)
                ehp_per_lv = max(ehp_per_lv, iv_def / 38.0)

            floor_lv = 8 if cat == "Active" else (5 if cat == "Dp" else 10)
            if is_stag:
                # Stagger-only skills do not receive additional levels.
                opt_lv = min(cur_lv, floor_lv) if cur_lv > 0 else cur_lv
                span_score = min(span_score, 0.25)
            elif is_dead_cc_skill:
                opt_lv = min(cur_lv, floor_lv)
            elif cur_lv > 20:
                opt_lv = cur_lv
            elif span_score >= 1.8:
                opt_lv = 20
            elif span_score >= 0.85:
                opt_lv = 16 if cat == "Active" else 15
            elif span_score >= 0.30:
                opt_lv = 12 if cat == "Active" else (10 if cat == "Dp" else 12)
            else:
                opt_lv = floor_lv

            # Cross-skill amplifiers are discrete breakpoints, invisible to a +1 level probe.
            if cat == "Dp" and bspec.passive_levels is not None and not is_stag and not is_dead_cc_skill:
                breakpoints = sorted({
                    int(sp.get("level") or 0) for sp in (sk.get("specialties") or [])
                    if se.parse_amplifier(str(sp.get("text") or "")) and 0 < int(sp.get("level") or 0) <= 20
                })
                for bp in breakpoints:
                    if bp <= opt_lv:
                        continue
                    before = _amplifier_eval() if opt_lv == cur_lv else _amplifier_eval(n, opt_lv)
                    after = _amplifier_eval() if bp == cur_lv else _amplifier_eval(n, bp)
                    dg = 100.0 * (after[0] - before[0]) / max(1.0, before[0])
                    eg = 100.0 * (after[1] - before[1]) / max(1.0, before[1]) if before[1] else 0.0
                    if goal_mode == "offense":
                        gain = dg
                    elif goal_mode == "defense":
                        gain = max(0.0, dg) * .25 + eg
                    else:
                        gain = dg + .5 * eg
                    if gain >= 1.5:
                        opt_lv = bp

            # A stigma level that unlocks a Block trigger or reset for a damaging skill
            # is a discrete breakpoint. Short +1 probes miss it, so a used guard such as
            # Shield of Protection would otherwise fall to the level floor.
            if cat == "Dp" and not is_stag and not is_dead_cc_skill:
                smap_bp, _ = _class_skill_map(ck)
                for spb in sk.get("specialties") or []:
                    bp = int(spb.get("level") or 0)
                    txtb = str(spb.get("text") or "")
                    if bp <= opt_lv or bp > 20:
                        continue
                    mt = re.search(r"(?:triggers?|resets?)\s+\[([^\]]+)\]", txtb, re.I)
                    if not mt:
                        continue
                    tgt = smap_bp.get(mt.group(1)) or {}
                    if float(tgt.get("atkRatio") or 0) <= 0 and float(tgt.get("damageBase") or 0) <= 0:
                        continue
                    if float(sd.get("castsPerMin") or 0) <= 0 and cur_lv < bp:
                        continue
                    opt_lv = bp

            cur_sp_list = list(cur_specs.get(n) or []) if cat == "Active" else []
            sp_deltas = {}
            if cat == "Active" and not is_dead_cc_skill:
                eval_sp_lv = max(cur_lv, opt_lv)
                if fast_preview:
                    opt_sp_show = default_specialties(sk, eval_sp_lv, fight_profile_id, goals, skill_path, _legacy_cc=not cc_immune)
                    opt_sp_show = _preview_specialties(sk, eval_sp_lv, fight_profile_id, goals, skill_path, cc_immune, goal_mode, skill_map)
                else:
                    opt_sp_show, sp_deltas = _engine_best_specs_for_skill(
                        se, bspec, target, sc_val, sk, n, eval_sp_lv, off_w, def_w, cc_immune,
                        goals=goals, skill_path=skill_path
                    )
            else:
                opt_sp_show = []

            sp_add = [i for i in opt_sp_show if i not in cur_sp_list]
            sp_rm = [i for i in cur_sp_list if i not in opt_sp_show]
            sp_keep = [i for i in cur_sp_list if i in opt_sp_show]

            lv_diff = opt_lv - cur_lv
            lv_action = "raise" if lv_diff > 0 else ("lower" if lv_diff < 0 else "keep")
            eff_lv_gain = max(0, lv_diff)
            dps_d = round(dps_per_lv * eff_lv_gain, 2)
            tank_d = round(ehp_per_lv * eff_lv_gain, 2)
            if sp_add and sp_deltas:
                for idx in sp_add:
                    dps_d = round(dps_d + max(0.0, float((sp_deltas.get(idx) or {}).get("dpsDeltaPct") or 0.0)), 2)
                    tank_d = round(tank_d + max(0.0, float((sp_deltas.get(idx) or {}).get("ehpDeltaPct") or 0.0)), 2)

            comb_d = round(max(0.0, off_w * dps_d + def_w * tank_d), 2)
            if is_spacebar and lv_diff > 0 and comb_d < 0.2:
                sb_sc = se.score_skill_level_delta(val_ctx, n, lv_diff, off_w, def_w, allow_cc) or 0.0
                comb_d = round(sb_sc / 10.0, 2)
            if is_dead_cc_skill:
                dps_d, tank_d, comb_d = 0.0, 0.0, 0.0

            if lv_diff > 0:
                gain_per_lv = round(comb_d / lv_diff, 3)
            elif sp_add or sp_rm:
                gain_per_lv = round(comb_d * 2.0, 3)
            else:
                gain_per_lv = 0.0
            if is_stag and comb_d < 4.0:
                gain_per_lv = round(gain_per_lv * 0.25, 3)

            if lv_diff > 0:
                opt_loadout[cat][n] = opt_lv
            if cat == "Active":
                opt_specs_all[n] = opt_sp_show

            raw_items[cat].append({
                "name": n,
                "category": cat,
                "active": True,
                "iconUrl": icon_url,
                "currentLevel": cur_lv,
                "optimalLevel": opt_lv,
                "levelAction": lv_action,
                "currentSpecs": cur_sp_list,
                "optimalSpecs": opt_sp_show,
                "specChanges": {"add": sp_add, "remove": sp_rm, "keep": sp_keep},
                "specsCustomized": bool(specs_customized.get(n)),
                "specOptions": spec_opts_ui,
                "dpsDeltaPct": dps_d,
                "tankDeltaPct": tank_d,
                "combinedGain": comb_d,
                "gainPerLevel": gain_per_lv,
                "spanScore": round(span_score, 2),
                "castsPerMin": casts_per_min,
                "buffUptimePct": float(sd.get("buffUptimePct") or 0.0),
                "usageRole": sd.get("usageRole") or "",
                "damageSharePct": round(float(sd.get("damageSharePct") or 0.0), 2),
                "mpFlag": False,
                "ccOnly": is_dead_cc_skill,
                "staggerOnly": is_stag,
                "spacebarBreak": is_spacebar,
                "manualLevel": bool(snap_row.get("manualLevel")),
                "autoLevel": snap_row.get("autoLevel"),
            })

    opt_bspec = _app_build(ck, opt_loadout, opt_specs_all, cur_layout, sim_stats, snap, combat_stats)
    pair = se.evaluate_loadout_pair_crn(bspec, opt_bspec, target, sc_val, SKILLS_DB, n_iters=2 if fast_preview else 6)

    upgrades_count = 0
    spec_swaps_count = 0
    level_candidates = []
    spec_only_candidates = []
    for cat in ("Active", "Dp", "Passive"):
        for it in raw_items[cat]:
            if not it.get("active"):
                continue
            has_lv = (it["levelAction"] == "raise") and (int(it["optimalLevel"]) > int(it["currentLevel"]))
            has_sp = bool(it["specChanges"]["add"] or it["specChanges"]["remove"])
            if has_lv:
                upgrades_count += 1
            if has_sp:
                spec_swaps_count += 1
            if not (has_lv or has_sp):
                continue
            if it.get("ccOnly"):
                continue
            if it["combinedGain"] <= 0.01 and not has_sp:
                continue
            row = {
                "name": it["name"],
                "category": cat,
                "iconUrl": it["iconUrl"],
                "currentLevel": it["currentLevel"],
                "optimalLevel": it["optimalLevel"] if has_lv else it["currentLevel"],
                "levelAction": "raise" if has_lv else "spec",
                "specOnly": not has_lv,
                "specAdd": it["specChanges"]["add"],
                "specRemove": it["specChanges"]["remove"],
                "dpsDeltaPct": it["dpsDeltaPct"],
                "tankDeltaPct": it["tankDeltaPct"],
                "combinedGain": it["combinedGain"],
                "gainPerLevel": it["gainPerLevel"],
                "castsPerMin": it["castsPerMin"],
            }
            if has_lv:
                level_candidates.append(row)
            else:
                spec_only_candidates.append(row)
    level_candidates.sort(key=lambda x: (-x["gainPerLevel"], -x["combinedGain"], x["name"]))
    spec_only_candidates.sort(key=lambda x: (-x["combinedGain"], x["name"]))
    # Upgrade These First contains ONLY real level upgrades (no 16 -> 16!); spec-only swaps live in specSwaps
    upgrade_first = level_candidates[:6]
    spec_swaps = spec_only_candidates[:6]

    res = {
        "ok": True,
        "classKey": ck,
        "skillPath": skill_path,
        "fightProfile": fight_profile_id,
        "targetName": target.name,
        "ccImmune": cc_immune,
        "goals": goals,
        "engineDriven": True,
        "wave": "preview" if fast_preview else "done",
        "rankingNote": "Ranked by sim-engine DPS & EHP gain per level against %s (skill book/Kinah costs are not in game data)." % target.name,
        "summary": {
            "currentDps": int(round(pair["currentDps"])),
            "optimalDps": int(round(pair["optimalDps"])),
            "dpsDeltaPct": pair["dpsDeltaPct"],
            "currentTankiness": int(round(pair["currentEhp"])),
            "optimalTankiness": int(round(pair["optimalEhp"])),
            "tankDeltaPct": pair["ehpDeltaPct"],
            "upgradesCount": upgrades_count,
            "specSwapsCount": spec_swaps_count,
        },
        "optimalLoadout": opt_loadout,
        "optimalSpecs": opt_specs_all,
        "upgradeFirst": upgrade_first,
        "specSwaps": spec_swaps,
        "sections": raw_items,
    }
    if not fast_preview:
        _SKILL_COMPARE_CACHE[cache_key] = copy.deepcopy(res)
        if len(_SKILL_COMPARE_CACHE) > _SKILL_COMPARE_CACHE_MAX:
            _SKILL_COMPARE_CACHE.popitem(last=False)
    return res


_SK_JOBS_LOCK = threading.Lock()
_SK_JOBS = {}
_SK_JOB_SEQ = 0


def skill_compare_start_job(body):
    """Non-blocking background progressive skill comparison: Wave 1 quick estimate (<200ms) -> Wave 2 refined CRN."""
    global _SK_JOB_SEQ
    with _SK_JOBS_LOCK:
        _SK_JOB_SEQ += 1
        jid = "sk-%d" % _SK_JOB_SEQ
        job = {"ok": True, "jobId": jid, "status": "running", "wave": "starting", "result": None, "error": None}
        _SK_JOBS[jid] = job
        if len(_SK_JOBS) > 32:
            for k in list(_SK_JOBS.keys())[:-16]:
                _SK_JOBS.pop(k, None)

    def _worker():
        try:
            # Wave 1: quick preview (or instant cache hit if already refined!)
            prev = compute_skill_level_compare(body, fast_preview=True)
            with _SK_JOBS_LOCK:
                job["result"] = prev
                if prev.get("wave") == "done":
                    job["wave"] = "done"
                    job["status"] = "done"
                    return
                job["wave"] = "preview"
            # Wave 2: full paired-CRN refinement
            full = compute_skill_level_compare(body, fast_preview=False)
            with _SK_JOBS_LOCK:
                job["result"] = full
                job["wave"] = "done"
                job["status"] = "done"
        except Exception as e:
            with _SK_JOBS_LOCK:
                job["status"] = "error"
                job["error"] = str(e)

    threading.Thread(target=_worker, daemon=True).start()
    return {"ok": True, "jobId": jid, "status": "running"}


def skill_compare_job_status(job_id):
    with _SK_JOBS_LOCK:
        j = _SK_JOBS.get(job_id)
        if not j:
            return {"ok": False, "error": "Unknown jobId"}
        return copy.deepcopy(j)

def set_skill_specialties(body):
    """Persist user's Current Active Skill Options (specializations) in profile and return updated compare."""
    region = body.get("region") or "nae"
    server_id = body.get("serverId")
    name = (body.get("name") or "").strip()
    skill = (body.get("skill") or "").strip()
    reset = bool(body.get("reset"))
    if not server_id or not name:
        raise ApiError("Missing character identity", 400)
    with PROFILE_LOCK:
        ppath, prof = find_profile(region, server_id, name)
        if not prof:
            raise ApiError("Profile not found", 404)
        ovs = prof.get("overrides") or {}
        sopts = dict(ovs.get("skillOptions") or {})
        if reset:
            if skill:
                sopts.pop(skill, None)
            else:
                sopts = {}
        elif skill:
            snap = prof["history"][-1] if prof.get("history") else {}
            ck = _norm_class_key(snap.get("className") or body.get("classKey") or "templar")
            smap, _ = _class_skill_map(ck)
            sk = smap.get(skill)
            if not sk:
                raise ApiError("Unknown skill: %s" % skill, 400)
            lv = int(body.get("level") or 20)
            picks = sanitize_specialties(sk, lv, body.get("picks") or [])
            sopts[skill] = list(picks or [])
        ovs["skillOptions"] = sopts
        prof["overrides"] = ovs
        save_profile(ppath, prof)
    if body.get("saveOnly"):
        return {"ok": True, "skillOptions": sopts}
    return compute_skill_level_compare(body)


def set_skill_path(body):
    """Persist user's Skill Pathing preference (offensive | balanced | defensive) and return updated compare."""
    region = body.get("region") or "nae"
    server_id = body.get("serverId")
    name = (body.get("name") or "").strip()
    sp = body.get("skillPath")
    if sp not in SKILL_PATHS:
        raise ApiError("skillPath must be offensive, balanced, or defensive", 400)
    if server_id and name:
        with PROFILE_LOCK:
            ppath, prof = find_profile(region, server_id, name)
            if prof:
                ovs = prof.get("overrides") or {}
                ovs["skillPath"] = sp
                prof["overrides"] = ovs
                save_profile(ppath, prof)
    if body.get("saveOnly"):
        return {"ok": True, "skillPath": sp}
    return compute_skill_level_compare(body)


def parse_version(v):
    """Compare releases and prereleases.
    1.4.0-beta.3 > 1.4.0-beta.2 > 1.4.0-beta > 1.3.0, and 1.4.0 > 1.4.0-beta.99."""
    v = str(v or "").strip()
    if v[:1] in ("v", "V"):
        v = v[1:]
    v = v.split("+")[0]
    core_s, dash, pre_s = v.partition("-")
    nums = re.findall(r"\d+", core_s)
    parts = [int(x) for x in nums[:4]]
    while len(parts) < 3:
        parts.append(0)
    if not dash:
        return (tuple(parts), 1, 0)
    pre_nums = re.findall(r"\d+", pre_s)
    pre_n = int(pre_nums[-1]) if pre_nums else 0
    return (tuple(parts), 0, pre_n)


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
    if UPDATE_CHANNEL == "beta":
        # Private beta assets are downloaded through the GitHub API asset endpoint.
        return host == "api.github.com" and u.path.startswith("/repos/%s/releases/assets/" % GITHUB_REPO)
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



def _beta_token_path():
    return Path(PROFILE_DIR).parent / "beta_token.txt"


def _beta_token():
    """Read a local token for the private beta repo. Never logged or returned."""
    env = (os.environ.get("AION2_BETA_TOKEN") or "").strip()
    if env:
        return env
    try:
        p = _beta_token_path()
        if p.exists():
            tok = p.read_text(encoding="utf-8").strip()
            if tok:
                return tok
    except Exception:
        pass
    try:
        proc = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=4)
        tok = (proc.stdout or "").strip()
        if proc.returncode == 0 and tok:
            return tok
    except Exception:
        pass
    return ""


def save_beta_token(body):
    if UPDATE_CHANNEL != "beta":
        raise ApiError("Beta update tokens are only used by beta builds.", 400)
    tok = str(body.get("token") or "").strip()
    if not tok or len(tok) > 300 or any(c.isspace() for c in tok):
        raise ApiError("Enter a valid GitHub token.", 400)
    p = _beta_token_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(tok + "\n", encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except Exception:
        pass
    return {"ok": True, "configured": True}


def _github_headers(accept):
    headers = {"User-Agent": UA, "Accept": accept}
    if UPDATE_CHANNEL == "beta":
        tok = _beta_token()
        if tok:
            headers["Authorization"] = "Bearer " + tok
    return headers


def _fetch_github(url, timeout=20, accept="application/vnd.github+json", limit=MAX_UPDATE_BYTES):
    req = urllib.request.Request(url, headers=_github_headers(accept))
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        final = resp.geturl()
        data = resp.read(limit + 1)
    if len(data) > limit:
        raise ApiError("The update download is too large.", 502)
    return data, final


def _pick_release_asset(rel):
    assets = rel.get("assets") or []
    chosen = None
    for a in assets:
        if (a.get("name") or "").lower().endswith(".zip"):
            chosen = a
            if (a.get("name") or "").lower() == "aion2_minmax_studio.zip":
                break
    if not chosen:
        return None, None
    if UPDATE_CHANNEL == "beta":
        return chosen.get("url"), chosen.get("name")
    return chosen.get("browser_download_url"), chosen.get("name")


def update_check():
    out = {"ok": True, "currentVersion": VERSION, "latestVersion": None, "updateAvailable": False,
           "releaseName": None, "releaseUrl": None, "downloadUrl": None, "notes": None, "offline": False,
           "channel": UPDATE_CHANNEL, "needsBetaToken": False}
    if UPDATE_CHANNEL == "beta":
        api_url = os.environ.get("AION2_UPDATE_API") or ("https://api.github.com/repos/%s/releases?per_page=10" % GITHUB_REPO)
    else:
        api_url = os.environ.get("AION2_UPDATE_API") or ("https://api.github.com/repos/%s/releases/latest" % GITHUB_REPO)
    try:
        raw, _ = _fetch_github(api_url, timeout=8, accept="application/vnd.github+json", limit=4 * 1024 * 1024)
        payload = json.loads(raw.decode("utf-8"))
    except Exception as ex:
        out["offline"] = True
        if UPDATE_CHANNEL == "beta" and not _beta_token():
            out["needsBetaToken"] = True
            out["error"] = "Enter a read-only GitHub token once to enable private beta updates."
        else:
            out["error"] = "Could not check for updates (%s)." % ex
        return out
    if isinstance(payload, list):
        rel = None
        best = None
        for cand in payload:
            if cand.get("draft"):
                continue
            tag = cand.get("tag_name") or ""
            ver = tag[1:] if tag[:1] in ("v", "V") else tag
            asset_url, _nm = _pick_release_asset(cand)
            if not asset_url:
                continue
            key = parse_version(ver)
            if best is None or key > best:
                best = key
                rel = cand
        if rel is None:
            out["error"] = "No beta release with a zip was found."
            return out
    else:
        rel = payload
    tag = rel.get("tag_name") or ""
    latest = tag[1:] if tag[:1] in ("v", "V") else tag
    dl, _asset_name = _pick_release_asset(rel)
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
    if rel in LEGACY_MODULE_MIGRATIONS:
        return LEGACY_MODULE_MIGRATIONS[rel]
    if parts and parts[0].lower() == "data":
        if any(x.lower() == "__pycache__" for x in parts) or Path(rel).suffix.lower() in (".py", ".pyc", ".pyo", ".pyw", ".pyd"):
            return None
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
    cleanup_stale_code(app_dir)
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
            if UPDATE_CHANNEL == "beta":
                data, final = _fetch_github(url, timeout=60, accept="application/octet-stream")
            else:
                data, final = _fetch_bytes(url, timeout=60)
        except ApiError:
            raise
        except Exception as ex:
            raise ApiError("Could not download the update (%s)." % ex, 502)
        if UPDATE_CHANNEL != "beta" and not _allowed_download_url(final):
            raise ApiError("The update download was redirected to an untrusted location.", 502)
        if UPDATE_CHANNEL == "beta":
            host = (urllib.parse.urlparse(url).hostname or "").lower()
            if host != "api.github.com" or ("/repos/%s/releases/assets/" % GITHUB_REPO) not in url:
                raise ApiError("The update download link is not a trusted GitHub release URL.", 502)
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

# --------------------------------------------------------------------------
# Phase 2: Build Simulator Service (sim_engine.py + Background Jobs + Tunables)
# --------------------------------------------------------------------------
_SIM_ENGINE_MOD = None
SIM_JOBS = {}
SIM_JOBS_LOCK = threading.Lock()
SIM_SLOT_ACTIVE = {}  # slot -> jobId
_SIM_JOB_SEQ = 0

SIM_GEAR_STAT_CATALOG = [
    {"key": "attack", "label": "Attack", "unit": ""},
    {"key": "attack_increase_pct", "label": "Attack Increase", "unit": "%"},
    {"key": "weapon_damage_boost_pct", "label": "Weapon Damage Boost", "unit": "%"},
    {"key": "damage_boost_pct", "label": "Damage Boost", "unit": "%"},
    {"key": "pve_damage_boost_pct", "label": "PvE Damage Boost", "unit": "%"},
    {"key": "pvp_damage_boost_pct", "label": "PvP Damage Boost", "unit": "%"},
    {"key": "boss_damage_boost_pct", "label": "Boss Damage Boost", "unit": "%"},
    {"key": "critical_hit", "label": "Critical Hit", "unit": ""},
    {"key": "critical_damage_boost_pct", "label": "Critical Damage Boost", "unit": "%"},
    {"key": "double_chance_pct", "label": "Double Chance", "unit": "%"},
    {"key": "multi_hit_chance_pct", "label": "Multi-Hit Chance", "unit": "%"},
    {"key": "perfect_chance_pct", "label": "Perfect Chance", "unit": "%"},
    {"key": "penetration", "label": "Penetration", "unit": ""},
    {"key": "accuracy", "label": "Accuracy", "unit": ""},
    {"key": "combat_speed_pct", "label": "Combat Speed", "unit": "%"},
    {"key": "cooldown_reduction_pct", "label": "Cooldown Reduction", "unit": "%"},
    {"key": "front_attack_dmg_boost_pct", "label": "Front Attack Dmg Boost", "unit": "%"},
    {"key": "back_attack_dmg_boost_pct", "label": "Back Attack Dmg Boost", "unit": "%"},
    {"key": "hp", "label": "HP", "unit": ""},
    {"key": "defense", "label": "Defense", "unit": ""},
    {"key": "block", "label": "Block", "unit": ""},
    {"key": "pve_tolerance_pct", "label": "PvE Damage Tolerance", "unit": "%"},
    {"key": "pvp_tolerance_pct", "label": "PvP Damage Tolerance", "unit": "%"},
]

_GEAR_LINE_NAME_TO_KEY = {
    "attack": "attack",
    "attack bonus": "attack",
    "attack increase": "attack_increase_pct",
    "weapon damage boost": "weapon_damage_boost_pct",
    "damage boost": "damage_boost_pct",
    "pve damage boost": "pve_damage_boost_pct",
    "pvp damage boost": "pvp_damage_boost_pct",
    "boss damage boost": "boss_damage_boost_pct",
    "critical hit": "critical_hit",
    "critical damage boost": "critical_damage_boost_pct",
    "double chance": "double_chance_pct",
    "multi-hit chance": "multi_hit_chance_pct",
    "perfect chance": "perfect_chance_pct",
    "perfect": "perfect_chance_pct",
    "penetration": "penetration",
    "accuracy": "accuracy",
    "accuracy bonus": "accuracy",
    "combat speed": "combat_speed_pct",
    "cooldown reduction": "cooldown_reduction_pct",
    "front attack damage boost": "front_attack_dmg_boost_pct",
    "back attack damage boost": "back_attack_dmg_boost_pct",
    "back attack": "back_attack_dmg_boost_pct",
    "hp": "hp",
    "defense": "defense",
    "defense bonus": "defense",
    "block": "block",
    "pve damage tolerance": "pve_tolerance_pct",
    "pvp damage tolerance": "pvp_tolerance_pct",
}


def _get_sim_engine():
    global _SIM_ENGINE_MOD
    with _APP_LOAD_LOCK:
        if _SIM_ENGINE_MOD is not None:
            return _SIM_ENGINE_MOD
        _load_app_module("specialty_fixes")
        _SIM_ENGINE_MOD = _load_app_module("sim_engine")
        return _SIM_ENGINE_MOD


def _tunables_overrides_path():
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    return PROFILE_DIR / "tunables_overrides.json"


def _sim_load_boss_library():
    se = _get_sim_engine()
    return se.load_boss_library(
        path=RES_DIR / "data" / "boss_library.json",
        tunables_path=RES_DIR / "data" / "tunables.json",
        overrides_path=_tunables_overrides_path(),
    )


def _sim_load_tunables_doc():
    se = _get_sim_engine()
    return se.load_tunables_doc(
        path=RES_DIR / "data" / "tunables.json",
        overrides_path=_tunables_overrides_path(),
    )


def sim_get_meta():
    se = _get_sim_engine()
    bosses = _sim_load_boss_library()
    tdoc = _sim_load_tunables_doc()
    boss_list = []
    raw_boss = {}
    try:
        with open(RES_DIR / "data" / "boss_library.json", "r", encoding="utf-8") as f:
            raw_boss = (json.load(f) or {}).get("targets") or {}
    except Exception:
        pass
    for tid, tp in bosses.items():
        rb = raw_boss.get(tid) or {}
        boss_list.append({
            "id": tp.id,
            "name": tp.name,
            "category": tp.category,
            "level": tp.level,
            "isBoss": tp.is_boss,
            "isPvP": tp.is_pvp,
            "ccImmune": tp.cc_immune,
            "ccAllowedDuringStagger": tp.cc_allowed_during_stagger,
            "targets": tp.targets,
            "defense": tp.defense,
            "damageTolerancePct": tp.damage_tolerance_pct,
            "damageReductionPct": tp.damage_reduction_pct,
            "critDamageTolerancePct": tp.crit_damage_tolerance_pct,
            "doubleResistPct": tp.double_resist_pct,
            "critFor50Pct": tp.crit_for_50_pct,
            "accuracyNoParry": tp.accuracy_no_parry,
            "levelFactor": tp.level_factor,
            "stagger": {
                "enabled": tp.stagger_enabled,
                "gaugeHp": tp.stagger_gauge_hp,
                "exhaustDurationSec": tp.stagger_exhaust_dur_sec,
                "cooldownSec": tp.stagger_cooldown_sec,
            },
            "playerCcMechanics": tp.player_cc_mechanics,
            "confidence": rb.get("confidence") or "community_tested",
            "source": rb.get("source") or "",
        })
    # Slot-valid manastone pools & theostones for validated TC dropdowns
    _stone_by_group = {"weapon": [], "armor": [], "accessory": []}
    _weapon_stones = ["Attack", "Critical Hit", "Accuracy Bonus", "HP", "MP"]
    _armor_stones = ["HP", "Defense", "Block", "Evasion Bonus", "Critical Hit Resist", "Attack", "Critical Hit", "MP"]
    _acc_stones = ["Attack", "Critical Hit", "Accuracy Bonus", "HP", "Defense", "Critical Hit Resist", "MP"]
    for _grp, _names in (("weapon", _weapon_stones), ("armor", _armor_stones), ("accessory", _acc_stones)):
        for _nm in _names:
            _tv, _ip = _STONE_TYPICAL_VALUE.get(_nm, (30.0, False))
            _stone_by_group[_grp].append({
                "name": _nm,
                "key": _GEAR_LINE_NAME_TO_KEY.get(_nm.lower(), ""),
                "typicalValue": _tv,
                "isPct": bool(_ip),
            })
    _theo_set = []
    for _cls_b in (BENCH.get("classes") or {}).values():
        for _row in (_cls_b.get("theostones") or []):
            _tn = _row[0] if isinstance(_row, (list, tuple)) and _row else None
            if _tn and _tn not in _theo_set:
                _theo_set.append(_tn)
    if not _theo_set:
        _theo_set = ["Theostone: Destruction", "Theostone: Precision", "Theostone: Fortitude", "Theostone: Haste"]

    return {
        "ok": True,
        "version": VERSION,
        "bosses": boss_list,
        "tunablesDoc": tdoc,
        "gearStatCatalog": SIM_GEAR_STAT_CATALOG,
        "manastonesByGroup": _stone_by_group,
        "theostones": _theo_set,
        **_scenario_catalog(),
    }


def sim_save_tunables(body):
    ov_path = _tunables_overrides_path()
    action = (body.get("action") or "save").lower()
    if action == "reset":
        if ov_path.exists():
            ov_path.unlink()
        se = _get_sim_engine()
        se._SIM_CACHE.clear()
        return {"ok": True, "tunablesDoc": _sim_load_tunables_doc()}

    cur = {"tunables": {}, "bossOverrides": {}}
    if ov_path.exists():
        try:
            with open(ov_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                cur.update(loaded)
        except Exception:
            pass

    if isinstance(body.get("tunables"), dict):
        tmap = dict(cur.get("tunables") or {})
        for k, v in body["tunables"].items():
            if v is None:
                tmap.pop(k, None)
            else:
                tmap[k] = v
        cur["tunables"] = tmap

    if isinstance(body.get("bossOverrides"), dict):
        bmap = dict(cur.get("bossOverrides") or {})
        for bid, bov in body["bossOverrides"].items():
            if bov is None:
                bmap.pop(bid, None)
            elif isinstance(bov, dict):
                existing = dict(bmap.get(bid) or {})
                if isinstance(bov.get("stagger"), dict):
                    st = dict(existing.get("stagger") or {})
                    st.update(bov["stagger"])
                    existing["stagger"] = st
                if isinstance(bov.get("playerCcMechanics"), list):
                    existing["playerCcMechanics"] = bov["playerCcMechanics"]
                bmap[bid] = existing
        cur["bossOverrides"] = bmap

    with open(ov_path, "w", encoding="utf-8") as f:
        json.dump(cur, f, indent=2)
    se = _get_sim_engine()
    se._SIM_CACHE.clear()
    return {"ok": True, "tunablesDoc": _sim_load_tunables_doc()}


def sim_calibrate_log(body):
    se = _get_sim_engine()
    text = body.get("text") or ""
    return se.calibrate_from_notmeter_log(text)


def _extract_sim_gear_slots(snap):
    """Extract editable per-slot gear stat lines from the character snapshot (or default slots)."""
    default_slots = [
        ("MainHand", "Weapon"), ("SubHand", "Guard / Offhand"), ("Helmet", "Helmet"),
        ("Shoulder", "Shoulders"), ("Torso", "Chest"), ("Gloves", "Gloves"),
        ("Boots", "Boots"), ("Necklace", "Necklace"), ("Earring1", "Earring 1"),
        ("Ring1", "Ring 1"), ("Belt", "Belt"), ("Cape", "Cape"),
    ]
    gear = (snap or {}).get("gear") or []
    if not gear:
        return [{"slot": sl, "slotLabel": lb, "itemName": "Baseline " + lb, "lines": []} for sl, lb in default_slots]
    out = []
    for g in gear:
        slot = g.get("slot") or "Slot"
        label = g.get("slotLabel") or SLOT_LABEL.get(slot, slot)
        agg = {}
        for field in ("mainStats", "subStats", "breakthrough", "stones"):
            for st in g.get(field) or []:
                nm = (st.get("name") or "").strip()
                k = _GEAR_LINE_NAME_TO_KEY.get(nm.lower())
                if not k:
                    continue
                val, is_pct = _stat_num(st.get("value"))
                # Rating-to-pct conversion for flat stone lines matching character_combat_stats
                if not is_pct and k in ("weapon_damage_boost_pct", "damage_boost_pct", "pve_damage_boost_pct",
                                        "pvp_damage_boost_pct", "critical_damage_boost_pct", "back_attack_dmg_boost_pct", "front_attack_dmg_boost_pct"):
                    val = val / 10.0
                agg[k] = round(agg.get(k, 0.0) + val, 2)
        lines = [{"key": k, "value": v} for k, v in agg.items() if abs(v) > 1e-6]
        out.append({
            "slot": slot,
            "slotLabel": label,
            "itemName": g.get("name") or label,
            "enchant": g.get("enchant") or 0,
            "soulRate": float(g.get("soulRate") or 0.0),
            "lines": lines,
        })
    return out


def _combat_stats_to_sim(cs, base_slots=None, custom_slots=None):
    se = _get_sim_engine()
    atk_flat = float(cs.get("attackFlat") or 0.0)
    atk_total = float(cs.get("attack") or 2200.0)
    atk_pct = float(cs.get("attackPct") or 0.0)
    sheet_applied = bool(cs.get("sheetApplied"))
    w_min = float(cs.get("weaponMin") or 0.0)
    w_max = float(cs.get("weaponMax") or 0.0)
    if w_min > 0 and w_max >= w_min:
        wpn_mid = (w_min + w_max) / 2.0
    else:
        wpn_mid = max(250.0, atk_total * 0.22)
        w_min, w_max = round(wpn_mid * 0.90, 1), round(wpn_mid * 1.10, 1)
    if sheet_applied:
        base_atk = max(500.0, atk_total - wpn_mid)
        eff_atk_pct = 0.0
    else:
        base_atk = atk_flat if atk_flat > 100 else (atk_total / max(1.0, 1.0 + atk_pct / 100.0))
        eff_atk_pct = atk_pct
    crit_rating = max(400.0, float(cs.get("critRating") or (float(cs.get("critChancePct") or 20.0) * 10.0)))
    ps_bonus = float(cs.get("powerShardBonus") or 0.0)
    st = se.CombatStats(
        weapon_min=round(w_min, 1),
        weapon_max=round(w_max, 1),
        attack=round(base_atk, 1),
        attack_bonus=0.0,
        attack_increase_pct=round(eff_atk_pct, 2),
        power_shards_active=bool(sheet_applied or ps_bonus > 0),
        power_shard_boost_pct=10.0 if (sheet_applied or ps_bonus > 0) else 0.0,  # Superior/Abyssal Power Shard: 10% while shards are on
        power_shard_bonus=ps_bonus,
        pve_attack=0.0,
        boss_attack=0.0,
        weapon_damage_boost_pct=float(cs.get("weaponDamageBoostPct") or 0.0),
        damage_boost_pct=float(cs.get("damageBoostPct") or 0.0),
        pve_damage_boost_pct=float(cs.get("pveDamageBoostPct") or 0.0),
        pvp_damage_boost_pct=float(cs.get("pvpDamageBoostPct") or 0.0),
        boss_damage_boost_pct=0.0,
        back_attack_dmg_boost_pct=float(cs.get("backAttackPct") or 0.0),
        front_attack_dmg_boost_pct=float(cs.get("frontAttackPct") or 0.0),
        front_attack_flat=float(cs.get("frontAttackFlat") or 0.0),
        back_attack_flat=float(cs.get("backAttackFlat") or 0.0),
        critical_hit=round(crit_rating, 1),
        critical_damage_boost_pct=float(cs.get("critDamageBoostPct") or 0.0),
        double_chance_pct=float(cs.get("doubleChancePct") or 0.0),
        perfect_chance_pct=float(cs.get("perfectChancePct") or 5.0),
        multi_hit_chance_pct=float(cs.get("multiHitPct") or 0.0),
        penetration=float(cs.get("penetration") or 300.0),
        accuracy=max(600.0, float(cs.get("accuracy") or 950.0)),
        accuracy_bonus=0.0,
        pve_accuracy=0.0,
        pvp_accuracy=0.0,
        combat_speed_pct=float(cs.get("combatSpeedPct") or 0.0),
        cooldown_reduction_pct=float(cs.get("cooldownReductionPct") or 0.0),
        mp_cost_reduction_pct=float(cs.get("mpCostReductionPct") or 0.0),
        hp=max(15000.0, float(cs.get("hp") or 32000.0)),
        defense=max(3000.0, float(cs.get("defense") or 9500.0)),
        block=float(cs.get("block") or 1000.0),
        pve_tolerance_pct=float(cs.get("pveTolerancePct") or 15.0),
        pvp_tolerance_pct=float(cs.get("pvpTolerancePct") or 10.0),
    )
    stat_deltas = {}
    if isinstance(base_slots, list) and isinstance(custom_slots, list):
        def _sum_slots(slots):
            tot = {}
            for sl in slots:
                for ln in (sl.get("lines") or []):
                    k = ln.get("key")
                    if not k:
                        continue
                    try:
                        tot[k] = tot.get(k, 0.0) + float(ln.get("value") or 0.0)
                    except (TypeError, ValueError):
                        pass
            return tot
        b_tot = _sum_slots(base_slots)
        c_tot = _sum_slots(custom_slots)
        # Also include enchant & soul-imprint deltas per slot so Gear TC steppers move stats accurately
        _b_by_slot = {sl.get("slot"): sl for sl in base_slots if isinstance(sl, dict) and sl.get("slot")}
        for _csl in custom_slots:
            if not isinstance(_csl, dict) or not _csl.get("slot"):
                continue
            _sl_name = _csl["slot"]
            _bsl = _b_by_slot.get(_sl_name) or {}
            _de = float(_csl.get("enchant") or 0) - float(_bsl.get("enchant") or 0)
            if abs(_de) > 1e-6:
                if _sl_name in ("MainHand", "SubHand"):
                    c_tot["attack"] = c_tot.get("attack", 0.0) + _de * 18.0
                    c_tot["weapon_min"] = c_tot.get("weapon_min", 0.0) + _de * 6.0
                    c_tot["weapon_max"] = c_tot.get("weapon_max", 0.0) + _de * 8.0
                elif _sl_name in ("Helmet", "Shoulder", "Torso", "Gloves", "Boots", "Cape", "Belt"):
                    c_tot["defense"] = c_tot.get("defense", 0.0) + _de * 95.0
                    c_tot["hp"] = c_tot.get("hp", 0.0) + _de * 140.0
                else:
                    c_tot["attack"] = c_tot.get("attack", 0.0) + _de * 12.0
                    c_tot["hp"] = c_tot.get("hp", 0.0) + _de * 80.0
            _dsr = float(_csl.get("soulRate") or 0) - float(_bsl.get("soulRate") or 0)
            if abs(_dsr) > 1e-6:
                # Soul Imprint % boosts slot substat efficiency modestly
                c_tot["attack"] = c_tot.get("attack", 0.0) + _dsr * 0.45
                c_tot["damage_boost_pct"] = c_tot.get("damage_boost_pct", 0.0) + _dsr * 0.015
        for k in set(b_tot) | set(c_tot):
            d = round(c_tot.get(k, 0.0) - b_tot.get(k, 0.0), 3)
            if abs(d) > 1e-6 and hasattr(st, k):
                stat_deltas[k] = d
                setattr(st, k, max(0.0, float(getattr(st, k)) + d))
    return st, stat_deltas


def _layout_to_build_spec(ck, loadout, specs, macro_layout, sim_stats, rot_order=None):
    se = _get_sim_engine()
    skill_levels = {}
    for cat in ("Active", "Dp"):
        for n, lv in (loadout.get(cat) or {}).items():
            skill_levels[n] = int(lv or 1)
    # Ensure class Spacebar CC-break skill is present if known
    space_sk = _space_skill_for(ck, list(skill_levels.keys()), layouts=[macro_layout])
    if space_sk and space_sk not in skill_levels:
        skill_levels[space_sk] = 10

    key_chains = {}
    macro_keys = []
    if isinstance(macro_layout, dict):
        raw_keys = macro_layout.get("keys") or {}
        for k, arr in raw_keys.items():
            if k in ("LMB", "SPACE"):
                continue
            cleaned = [s for s in (arr or []) if s in skill_levels and s != space_sk][:4]
            if cleaned:
                key_chains[k] = cleaned
        for mk in (macro_layout.get("macroOrder") or macro_layout.get("macroKeys") or []):
            if mk in key_chains and mk not in macro_keys:
                macro_keys.append(mk)

    if not key_chains:
        # Use the same recommended key chains as the rotation view.
        cast_default = _resolved_castables_with_specs(ck, loadout, specs or {}, True)
        setup_default = attach_keybar(
            build_macro_setup(cast_default, None, True, 10, ck), {}, cast_default
        )
        default_layout = sink_fillers_in_layout(ck, _layout_from_setup(setup_default), loadout)
        for k, arr in (default_layout.get("keys") or {}).items():
            cleaned = [n for n in (arr or []) if n in skill_levels and n != space_sk and n != CLASS_LMB_BASIC.get(ck)][:4]
            if cleaned:
                key_chains[k] = cleaned
        macro_keys = [k for k in (default_layout.get("macroKeys") or []) if k in key_chains]

    manual_priority = []
    if isinstance(rot_order, list) and rot_order:
        for row in rot_order:
            if isinstance(row, dict) and row.get("skill") in skill_levels and row["skill"] != space_sk:
                manual_priority.append({"skill": row["skill"], "timing": row.get("timing") or "opener_cd"})

    return se.BuildSpec(
        class_key=ck,
        stats=sim_stats,
        skill_levels=skill_levels,
        specialties={k: list(v) for k, v in (specs or {}).items() if v},
        key_chains=key_chains,
        macro_keys=macro_keys,
        manual_priority=manual_priority,
    )


def _enrich_mc_result(mc, build_spec, target, scenario, duration_sec, skills_db, include_timeline=False):
    se = _get_sim_engine()
    # Compute buff tolerance bonus from perBuffUptimePct (e.g., Warding Strike)
    ck = build_spec.class_key.lower()
    raw_list = skills_db.get("classes", {}).get(ck) or []
    smap = {s["name"]: s for s in raw_list if s.get("category") in ("Active", "Dp")}
    for s in raw_list:
        smap.setdefault(s["name"], s)

    all_with_specs = {
        sn: (smap[sn], build_spec.specialties.get(sn, []))
        for sn in build_spec.skill_levels if sn in smap
    }
    resolved_map = {}
    buff_tol_bonus = 0.0
    per_buff = mc.get("perBuffUptimePct") or {}
    for sn, lv in build_spec.skill_levels.items():
        if sn not in smap:
            continue
        rs = se.resolve_skill(ck, sn, lv, build_spec.specialties.get(sn, []), skills_db, all_with_specs)
        if rs:
            resolved_map[sn] = rs
            up_frac = float(per_buff.get(sn, 0.0)) / 100.0
            if up_frac > 0:
                tol_v = rs.pvp_tol_pct if target.is_pvp else rs.pve_tol_pct
                for b in rs.buffs:
                    st_k = b.get("stat") or ""
                    if (target.is_pvp and st_k == "pvp_tol_pct") or ((not target.is_pvp) and st_k == "pve_tol_pct"):
                        tol_v = max(tol_v, float(b.get("valuePct") or 0.0))
                buff_tol_bonus += tol_v * up_frac

    if build_spec.passive_levels is not None and mc.get("defenseAvg") is not None:
        defense = dict(mc["defenseAvg"])
        ev = mc.get("combatEventsMean") or {}
        defense.update({"struck": float(ev.get("struck", 0.0)), "guaranteed": float(ev.get("guaranteed_block", 0.0)),
                        "evaded": float(ev.get("evade", 0.0))})
        ehp_info = se.simulated_ehp(build_spec, target, defense, float(mc.get("shieldHealEhpMean") or 0.0),
                                    duration_sec, scenario=scenario)
    else:
        ehp_info = se.compute_ehp(
            build_spec.stats, target, per_buff,
            float(mc.get("shieldHealEhpMean") or 0.0), duration_sec, buff_tol_bonus
        )

    total_dmg = sum((mc.get("skillDmgAvg") or {}).values()) or 1.0
    breakdown = []
    for sn, dmg in (mc.get("skillDmgAvg") or {}).items():
        casts = float((mc.get("skillCastsAvg") or {}).get(sn, 0.0))
        rs = resolved_map.get(sn)
        sk_raw = smap.get(sn) or {}
        breakdown.append({
            "skill": sn,
            "icon": sk_raw.get("icon") or sk_raw.get("iconUrl") or "",
            "dps": round(dmg / max(1.0, duration_sec), 1),
            "dmgPct": round(100.0 * dmg / total_dmg, 1),
            "casts": round(casts, 1),
            "cpm": round(casts * 60.0 / max(1.0, duration_sec), 1),
            "avgHit": round(dmg / max(1.0, casts), 1),
            "role": rs.usage_role if rs else "Macro",
            "usageClass": rs.usage_class if rs else "macro",
        })

    out = dict(mc)
    out["ehp"] = ehp_info
    out["skillBreakdown"] = breakdown
    if include_timeline:
        rep = se.simulate_once(build_spec, target, scenario, skills_db, se.SplitMix64(20261228), record_log=True)
        ev = rep.get("eventLog") or []
        out["timeline"] = [
            {
                "t": round(float(e.get("t", 0.0)), 2),
                "skill": e.get("skill") or "",
                "dmg": round(float(e.get("dmg", 0.0)), 1),
                "source": e.get("source") or "macro",
                "stagger": bool(e.get("stagger")),
                "spaceBreak": bool(e.get("source") == "spacebar"),
            }
            for e in ev[:180]
        ]
    return out


def _app_build(ck, loadout, specs, layout, sim_stats, snap=None, combat_stats=None, rot_order=None):
    build = _layout_to_build_spec(ck, loadout, specs, layout, sim_stats, rot_order=rot_order)
    smap, _ = _class_skill_map(ck)
    passive = {n: int(lv) for n, lv in ((loadout or {}).get("Passive") or {}).items()
               if n in smap and smap[n].get("category") == "Passive" and int(lv or 0) > 0}
    included = {}
    if snap:
        same_class = not snap.get("className") or _norm_class_key(snap.get("className")) == _norm_class_key(ck)
        if same_class:
            for s in snap.get("skills") or []:
                n = s.get("name")
                if s.get("category") == "Passive" and n in smap:
                    try:
                        lv = int(s.get("level") or 0)
                    except (TypeError, ValueError):
                        lv = 0
                    if lv > 0:
                        # Only a character sheet is known to contain every permanent passive.
                        # Gear-derived totals contain only the two directional values we read directly.
                        if (combat_stats or {}).get("sheetApplied"):
                            included[n] = lv
    build.passive_levels = passive
    build.included_passive_levels = included
    return build


def _app_scenario(body, target, **kwargs):
    """Build the same scenario for recommendations, comparisons and the live panel."""
    se = _get_sim_engine()
    body = body or {}
    opts = body.get("scenarioOptions") if isinstance(body.get("scenarioOptions"), dict) else {}

    def get(k, default=None):
        return opts[k] if k in opts else body.get(k, default)

    def number(v, default, lo, hi):
        try:
            x = float(v)
        except (TypeError, ValueError):
            return default
        return max(lo, min(hi, x)) if math.isfinite(x) else default

    cons = get("consumables", None)
    if cons is None:
        cons = bool(target.is_boss and not target.is_pvp)
    elif isinstance(cons, list):
        cons = [str(x) for x in cons if str(x) in se.CONSUMABLES]
    else:
        cons = bool(cons)
    position = str(get("position", "auto") or "auto")
    if position not in ("auto", "target", "front", "back", "custom"):
        position = "auto"
    front = back = None
    if position == "custom":
        front = number(get("frontPct"), 50.0, 0.0, 100.0) / 100.0
        back = min(1.0 - front, number(get("backPct"), 0.0, 0.0, 100.0) / 100.0)
    pressure = str(get("incomingPressure", "auto") or "auto")
    if pressure not in ("auto", "tank", "off_tank", "none"):
        pressure = "auto"
    goals = body.get("goals") if isinstance(body.get("goals"), list) else []
    if pressure == "auto" and "tank" in goals and "dps" not in goals:
        pressure = "tank"
    interval = get("bossHitIntervalSec", None)
    interval = None if interval in (None, "", 0) else number(interval, 5.0, .5, 60.0)
    default_kills = 3.0 if target.targets > 1 and not target.is_boss else 0.0
    kills = number(get("killsPerMinute"), default_kills, 0.0, 60.0)
    downtime = number(get("downtimePct", 0), 0.0, 0.0, 80.0)
    duration = float(kwargs.get("duration_sec") or 120.0)
    if downtime > 0:
        windows = []
        start = 30.0 - 30.0 * downtime / 100.0
        while start < duration:
            windows.append((start, min(duration, start + 30.0 * downtime / 100.0)))
            start += 30.0
        kwargs["movement_windows"] = windows
    return se.ScenarioConfig(
        **kwargs, consumables=cons, party_buffs=bool(get("partyBuffs", False)) and not target.is_pvp,
        position=position, front_pct_override=front, back_pct_override=back,
        incoming_pressure=pressure, boss_hit_interval_sec=interval, kills_per_minute=kills,
        enable_passives=get("enablePassives", True) is not False,
    )


def _resolve_sim_context(body):
    """Resolve character profile, class, current vs custom loadouts, layouts, specs, gear slots, and target."""
    region = (body.get("region") or "nae").lower()
    server_id = body.get("serverId")
    name = body.get("name")
    goals = body.get("goals") if isinstance(body.get("goals"), list) else []

    prof = None
    if server_id and name:
        with PROFILE_LOCK:
            _, prof = find_profile(region, server_id, name)

    cls_hint = body.get("classKey") or body.get("className")
    if not cls_hint and prof and prof.get("history"):
        cls_hint = prof["history"][-1].get("className")
    ck = _norm_class_key(cls_hint or "templar")

    bosses = _sim_load_boss_library()
    target_id = body.get("targetId") or "cradle_hard"
    if target_id not in bosses:
        target_id = "cradle_hard"
    target = bosses[target_id]

    fp_equiv = "pvp" if target.is_pvp else ("aoe_trash" if target.targets > 1 else "single_target")

    profile_loadout, ref_levels = _loadout_from_profile(prof, ck)
    meta_loadout = build_meta_loadout(ck, goals=goals, fight_profile_id=fp_equiv, ref_levels=ref_levels)
    for _cat in ("Active", "Passive", "Dp"):
        if not profile_loadout.get(_cat):
            profile_loadout[_cat] = dict(meta_loadout.get(_cat) or {})

    custom_in = body.get("customLoadout")
    if isinstance(custom_in, dict) and any(custom_in.get(c) for c in ("Active", "Passive", "Dp")):
        custom_loadout = {
            "Active": {k: int(v) for k, v in (custom_in.get("Active") or {}).items()},
            "Passive": {k: int(v) for k, v in (custom_in.get("Passive") or {}).items()},
            "Dp": {k: int(v) for k, v in (custom_in.get("Dp") or {}).items()},
        }
    else:
        custom_loadout = {c: dict(v) for c, v in profile_loadout.items()}

    snap = prof["history"][-1] if prof and prof.get("history") else None
    combat_stats = character_combat_stats(snap) if snap else neutral_combat_stats()
    base_gear_slots = _extract_sim_gear_slots(snap)
    custom_gear_slots = body.get("gearSlots") if isinstance(body.get("gearSlots"), list) else copy.deepcopy(base_gear_slots)

    qb = (snap or {}).get("quickBar") if snap else None
    skill_map_s, _ = _class_skill_map(ck)

    def _build_cast_q(lo):
        cq = {}
        for cat in ("Active", "Dp"):
            for n, lv in (lo.get(cat) or {}).items():
                if n in skill_map_s:
                    sk = skill_map_s[n]
                    cq[n] = {"tags": sk.get("tags") or [], "cooldown": sk.get("cooldown"),
                             "damageBase": sk.get("damageBase"), "category": sk.get("category"),
                             "desc": sk.get("desc") or "", "ccBreak": _is_cc_break_skill(sk),
                             "triggeredBy": sk.get("triggeredBy") or [], "triggers": sk.get("triggers") or [],
                             "buffs": sk.get("buffs") or [], "debuffs": sk.get("debuffs") or []}
        return cq

    base_layout = None
    if qb:
        base_layout = quickbar_layout(qb, _build_cast_q(profile_loadout), CLASS_LMB_BASIC.get(ck))
    if base_layout is None:
        base_setup = build_macro_setup(_build_cast_q(profile_loadout), None, True, 10, ck)
        base_setup = attach_keybar(base_setup, None, _build_cast_q(profile_loadout))
        _kmap = {k["key"]: list(k.get("skills") or []) for k in (base_setup.get("keys") or []) if k.get("key") not in ("LMB", "Space", "SPACE") and k.get("skills")}
        _mord = [mk for mk in (base_setup.get("macroKeys") or []) if mk in _kmap]
        base_layout = {"keys": _kmap, "macroOrder": _mord,
                       "spaceSkill": _space_skill_for(ck, list(profile_loadout.get("Active", {}).keys()))}
    elif isinstance(base_layout, dict) and not base_layout.get("macroOrder") and base_layout.get("macroKeys"):
        base_layout["macroOrder"] = list(base_layout.get("macroKeys") or [])

    custom_layout = body.get("macroLayout") if isinstance(body.get("macroLayout"), dict) else copy.deepcopy(base_layout)
    if not custom_layout.get("spaceSkill"):
        custom_layout["spaceSkill"] = _space_skill_for(ck, list(custom_loadout.get("Active", {}).keys()), layouts=[custom_layout, base_layout])

    saved_specs = ((prof or {}).get("overrides") or {}).get("skillOptions")
    qb_specs = (qb or {}).get("specialties") if isinstance(qb, dict) else None
    base_specs = {}
    for n, lv in (profile_loadout.get("Active") or {}).items():
        sk = skill_map_s.get(n)
        if not sk or not sk.get("specialties"):
            continue
        src_sp = saved_specs if isinstance(saved_specs, dict) and n in saved_specs else (
            qb_specs if isinstance(qb_specs, dict) and n in qb_specs else None
        )
        pick = sanitize_specialties(sk, lv, src_sp.get(n)) if src_sp else None
        base_specs[n] = pick if pick is not None else default_specialties(sk, lv, fp_equiv, goals)

    body_specs = body.get("skillOptions") if isinstance(body.get("skillOptions"), dict) else None
    custom_specs = {}
    for n, lv in (custom_loadout.get("Active") or {}).items():
        sk = skill_map_s.get(n)
        if not sk or not sk.get("specialties"):
            continue
        if body_specs and n in body_specs:
            pick = sanitize_specialties(sk, lv, body_specs.get(n))
        elif n in base_specs:
            pick = sanitize_specialties(sk, lv, base_specs.get(n))
        else:
            pick = None
        custom_specs[n] = pick if pick is not None else default_specialties(sk, lv, fp_equiv, goals)

    duration_sec = max(15.0, min(600.0, float(body.get("durationSec") or 120.0)))
    hold_weave = body.get("holdLmbRmb", True) is not False
    delay_ms = max(10, min(200, int(body.get("macroDelayMs") or 10)))
    use_space = body.get("useSpaceCcBreak", True) is not False
    reaction_ms = body.get("reactionMs")
    tdoc = _sim_load_tunables_doc()
    tunable_overrides = {k: v["value"] for k, v in (tdoc.get("tunables") or {}).items()}
    if reaction_ms is not None:
        try:
            tunable_overrides["player_cc_break_reaction_ms"] = max(50.0, min(1500.0, float(reaction_ms)))
        except (TypeError, ValueError):
            pass

    se = _get_sim_engine()
    if isinstance(body.get("bossOverrides"), dict):
        bo = body["bossOverrides"]
        changes = {}
        for key, attr, lo, hi in (("defense", "defense", 0, 1000000), ("doubleResistPct", "double_resist_pct", 0, 100),
                                  ("perfectResistPct", "perfect_resist_pct", 0, 100), ("damageTolerancePct", "damage_tolerance_pct", -100, 200)):
            if key in bo and bo[key] not in (None, ""):
                try:
                    val = float(bo[key])
                    if math.isfinite(val):
                        changes[attr] = max(lo, min(hi, val))
                except (TypeError, ValueError):
                    pass
        if changes:
            target = dataclasses.replace(target, **changes)
    scenario = _app_scenario(
        body, target,
        duration_sec=duration_sec,
        hold_lmb_rmb=hold_weave,
        macro_delay_ms=delay_ms,
        use_space_cc_break=use_space,
        tunable_overrides=tunable_overrides,
    )

    cur_sim_stats, _ = _combat_stats_to_sim(combat_stats)
    chg_sim_stats, gear_deltas = _combat_stats_to_sim(combat_stats, base_gear_slots, custom_gear_slots)
    if isinstance(body.get("statDeltas"), dict):
        chg_sim_stats = se.apply_stat_delta(chg_sim_stats, body["statDeltas"])

    rot_order = body.get("rotationOrder") if isinstance(body.get("rotationOrder"), list) else None
    cur_spec = _app_build(ck, profile_loadout, base_specs, base_layout, cur_sim_stats, snap, combat_stats)
    chg_spec = _app_build(ck, custom_loadout, custom_specs, custom_layout, chg_sim_stats, snap, combat_stats, rot_order=rot_order)

    # Build catalog of class skills (Active + Stigma/Dp) with icons & specialty metadata for hot-swap UI
    class_skills = []
    for sk in (SKILLS_DB.get("classes", {}).get(ck) or []):
        cat = sk.get("category")
        if cat not in ("Active", "Dp"):
            continue
        nm = sk["name"]
        lv = custom_loadout.get(cat, {}).get(nm, 0)
        rs = se.resolve_skill(ck, nm, max(1, lv), custom_specs.get(nm, []), SKILLS_DB)
        class_skills.append({
            "name": nm,
            "category": cat,
            "icon": sk.get("icon") or sk.get("iconUrl") or "",
            "cooldown": sk.get("cooldown") or 0,
            "level": lv,
            "equipped": nm in (custom_loadout.get(cat) or {}),
            "role": rs.usage_role if rs else "Macro",
            "usageClass": rs.usage_class if rs else "macro",
            "specialties": [
                {"index": i + 1, "level": sp.get("level") or (i + 1) * 4, "desc": sp.get("desc") or ""}
                for i, sp in enumerate(sk.get("specialties") or [])
            ],
        })

    # Scenarios saved for this character
    scenarios = _load_sim_scenarios(prof)

    return {
        "ck": ck, "prof": prof, "snap": snap, "target": target, "targetId": target_id,
        "scenario": scenario, "durationSec": duration_sec, "goals": goals,
        "profileLoadout": profile_loadout, "customLoadout": custom_loadout,
        "baseLayout": base_layout, "customLayout": custom_layout,
        "baseSpecs": base_specs, "customSpecs": custom_specs,
        "baseGearSlots": base_gear_slots, "customGearSlots": custom_gear_slots,
        "gearDeltas": gear_deltas, "combatStats": combat_stats,
        "curSpec": cur_spec, "chgSpec": chg_spec,
        "classSkills": class_skills, "scenarios": scenarios,
        "tunablesDoc": tdoc,
    }


def _sim_scenarios_default_path():
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    return PROFILE_DIR / "sim_scenarios_default.json"


def _load_sim_scenarios(prof):
    if prof:
        ovs = prof.get("overrides") or {}
        sc = ovs.get("simScenarios")
        if isinstance(sc, list):
            return sc
        return []
    p = _sim_scenarios_default_path()
    if p.exists():
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return data
        except Exception:
            pass
    return []


def _save_sim_scenarios(region, server_id, name, scenarios):
    if server_id and name:
        with PROFILE_LOCK:
            ppath, prof = find_profile(region, server_id, name)
            if prof:
                ovs = prof.get("overrides") or {}
                ovs["simScenarios"] = scenarios
                prof["overrides"] = ovs
                save_profile(ppath, prof)
                return
    p = _sim_scenarios_default_path()
    with open(p, "w", encoding="utf-8") as f:
        json.dump(scenarios, f, indent=2)


def _cp_for_context(ctx):
    snap = ctx.get("snap") or {}
    same = not snap.get("className") or _norm_class_key(snap.get("className")) == ctx["ck"]
    try:
        cp = float(snap.get("combatPower") or 0.0) if same else 0.0
    except (TypeError, ValueError):
        cp = 0.0
    se = _get_sim_engine()
    cur = se.estimate_combat_power(ctx["curSpec"], ctx["curSpec"], SKILLS_DB, reference_cp=cp)
    chg = se.estimate_combat_power(ctx["chgSpec"], ctx["curSpec"], SKILLS_DB, reference_cp=cp)
    return cur, chg


def _scenario_catalog():
    se = _get_sim_engine()
    return {
        "consumables": [
            {"id": k, "name": v["name"], "slot": v["slot"], "estimated": bool(v.get("estimated"))}
            for k, v in se.CONSUMABLES.items()
        ],
        "defaultConsumables": list(se.DEFAULT_CONSUMABLES),
    }


def _compute_live_drivers(cur_spec, chg_spec, cur_res, chg_res, gear_deltas, body):
    """Identify the top drivers ('what moved it most') between Current and TC builds."""
    drivers = []
    # 1. Per-skill DPS deltas
    cur_sk = {x["skill"]: x["dps"] for x in (cur_res.get("skills") or [])}
    chg_sk = {x["skill"]: x["dps"] for x in (chg_res.get("skills") or [])}
    base_dps = max(1.0, float(cur_res.get("dps") or 1.0))
    for sn in set(cur_sk) | set(chg_sk):
        dd = float(chg_sk.get(sn, 0.0)) - float(cur_sk.get(sn, 0.0))
        pct = 100.0 * dd / base_dps
        if abs(pct) >= 0.25:
            lv_a = cur_spec.skill_levels.get(sn, 0)
            lv_b = chg_spec.skill_levels.get(sn, 0)
            sp_a = cur_spec.specialties.get(sn, [])
            sp_b = chg_spec.specialties.get(sn, [])
            tag = "Skill"
            detail = sn
            if lv_a != lv_b:
                detail = f"{sn} (Lv.{lv_a}→{lv_b})"
            elif sp_a != sp_b:
                detail = f"{sn} (Specialty)"
            drivers.append({"kind": tag, "label": detail, "dpsDeltaPct": round(pct, 2), "score": abs(pct)})

    # 2. Stat deltas (from Gear TC, Stats TC, Daevanion TC)
    _stat_labels = {
        "attack": ("Attack", ""), "attack_increase_pct": ("Attack %", "%"),
        "weapon_damage_boost_pct": ("Weapon Dmg Boost", "%"), "damage_boost_pct": ("Damage Boost", "%"),
        "pve_damage_boost_pct": ("PvE Dmg Boost", "%"), "pvp_damage_boost_pct": ("PvP Dmg Boost", "%"),
        "critical_hit": ("Critical Hit", ""), "critical_damage_boost_pct": ("Crit Dmg Boost", "%"),
        "double_chance_pct": ("Double Chance", "%"), "multi_hit_chance_pct": ("Multi-Hit", "%"),
        "perfect_chance_pct": ("Perfect Chance", "%"), "penetration": ("Penetration", ""),
        "accuracy": ("Accuracy", ""), "combat_speed_pct": ("Combat Speed", "%"),
        "cooldown_reduction_pct": ("Cooldown Reduction", "%"),
        "hp": ("HP", ""), "defense": ("Defense", ""), "block": ("Block", ""),
        "pve_tolerance_pct": ("PvE Tolerance", "%"), "pvp_tolerance_pct": ("PvP Tolerance", "%"),
    }
    cur_st = cur_res.get("stats") or {}
    chg_st = chg_res.get("stats") or {}
    for k, (lbl, unit) in _stat_labels.items():
        dv = float(chg_st.get(k, 0.0)) - float(cur_st.get(k, 0.0))
        if abs(dv) >= 0.05:
            sign = "+" if dv > 0 else ""
            val_str = f"{sign}{round(dv, 1):g}{unit}"
            # Heuristic weight for ordering alongside skill drivers
            rel = abs(dv) / max(1.0, abs(float(cur_st.get(k, 0.0))) or 10.0) * 15.0
            drivers.append({"kind": "Stat", "label": f"{lbl} {val_str}", "dpsDeltaPct": None, "score": rel})

    drivers.sort(key=lambda x: -x["score"])
    return [{"kind": d["kind"], "label": d["label"], "dpsDeltaPct": d["dpsDeltaPct"]} for d in drivers[:5]]


def sim_live_compare(body):
    """Fast paired comparison for the persistent right-hand Studio live preview panel."""
    se = _get_sim_engine()
    ctx = _resolve_sim_context(body)
    target, sc, dur = ctx["target"], ctx["scenario"], ctx["durationSec"]
    cur, chg = ctx["curSpec"], ctx["chgSpec"]
    runs = max(1, min(24, int(body.get("iterations") or 4)))
    inc_tl = bool(body.get("includeTimeline"))
    inc_wt = bool(body.get("includeWeights"))
    same_build = (cur == chg)

    def _pack(e):
        tl = None
        if inc_tl and e.get("timeline"):
            tl = [ev for ev in e["timeline"] if float(ev.get("t", 0.0)) <= 30.0][:140]
        return {
            "dps": round(float(e.get("dpsMean") or 0.0), 1),
            "dpsCi95Pct": round(float(e.get("dpsCi95Pct") or 0.0), 2),
            "burst15s": round(float(e.get("burst15sDpsMean") or 0.0), 1),
            "ehp": e.get("ehp") or {},
            "rates": e.get("ratesMean") or {},
            "buffs": e.get("perBuffUptimePct") or {},
            "events": e.get("combatEventsMean") or {},
            "procs": e.get("procCountsMean") or {},
            "skills": [
                {k: x.get(k) for k in ("skill", "icon", "dps", "dmgPct", "casts", "cpm", "avgHit", "role")}
                for x in (e.get("skillBreakdown") or [])[:16]
            ],
            "timeline": tl,
            "stats": dataclasses.asdict(e["_spec"].stats) if "_spec" in e else {},
        }

    if same_build:
        mc_a = se.run_monte_carlo(cur, target, sc, SKILLS_DB, n_iters=runs, workers=1)
        ea = _enrich_mc_result(mc_a, cur, target, sc, dur, SKILLS_DB, include_timeline=inc_tl)
        ea["_spec"] = cur
        a = _pack(ea)
        b = copy.deepcopy(a)
        dps_delta_pct = 0.0
        dps_delta_ci = 0.0
    else:
        mc_a = se.run_monte_carlo(cur, target, sc, SKILLS_DB, n_iters=runs, workers=1)
        mc_b = se.run_monte_carlo(chg, target, sc, SKILLS_DB, n_iters=runs, workers=1)
        ea = _enrich_mc_result(mc_a, cur, target, sc, dur, SKILLS_DB, include_timeline=False)
        eb = _enrich_mc_result(mc_b, chg, target, sc, dur, SKILLS_DB, include_timeline=inc_tl)
        ea["_spec"] = cur
        eb["_spec"] = chg
        a = _pack(ea)
        b = _pack(eb)
        if runs >= 4:
            crn = se.compare_builds_crn(cur, chg, target, sc, SKILLS_DB, n_iters=min(runs, 16))
            dps_delta_pct = round(float(crn.get("deltaPct") or 0.0), 2)
            dps_delta_ci = round(float(crn.get("deltaPctCi95") or 0.0), 2)
        else:
            dps_delta_pct = round(100.0 * (b["dps"] - a["dps"]) / max(1.0, a["dps"]), 2)
            dps_delta_ci = 0.0

    a["combatPower"], b["combatPower"] = _cp_for_context(ctx)
    cur_ehp = float((a.get("ehp") or {}).get("ehp") or 0.0)
    chg_ehp = float((b.get("ehp") or {}).get("ehp") or 0.0)
    ehp_delta_pct = round(100.0 * (chg_ehp - cur_ehp) / cur_ehp, 2) if cur_ehp > 0 else 0.0
    cur_b15 = float(a.get("burst15s") or 0.0)
    chg_b15 = float(b.get("burst15s") or 0.0)
    b15_delta_pct = round(100.0 * (chg_b15 - cur_b15) / cur_b15, 2) if cur_b15 > 0 else 0.0
    cur_cp = float((a.get("combatPower") or {}).get("value") or 0.0)
    chg_cp = float((b.get("combatPower") or {}).get("value") or 0.0)
    cp_delta = round(chg_cp - cur_cp, 1)
    cp_delta_pct = round(100.0 * cp_delta / cur_cp, 2) if cur_cp > 0 else 0.0

    top_drivers = [] if same_build else _compute_live_drivers(cur, chg, a, b, ctx.get("gearDeltas") or {}, body)

    stat_weights = None
    if inc_wt:
        try:
            sw = se.compute_stat_weights(chg, target, sc, SKILLS_DB, n_iters=max(2, min(6, runs // 2)))
            stat_weights = sw[:12] if isinstance(sw, list) else sw
        except Exception:
            stat_weights = None

    ck = ctx["ck"]
    catalog = []
    seen = set()
    for sk in SKILLS_DB.get("classes", {}).get(ck) or []:
        cat, n = sk.get("category"), sk.get("name")
        if cat not in ("Active", "Passive", "Dp") or (cat, n) in seen:
            continue
        seen.add((cat, n))
        chain = "chain_stage" in (sk.get("tags") or [])
        if chain and n not in (ctx["customLoadout"].get(cat) or {}):
            continue
        catalog.append({
            "name": n, "category": cat, "icon": sk.get("icon") or sk.get("iconUrl") or "",
            "specialties": [
                {"index": i + 1, "level": sp.get("level") or 1,
                 "text": sp.get("text") or sp.get("desc") or "",
                 "unlocked": [lv for lv in (1, 8, 12, 16, 20, 25) if specialty_option_unlocked(sp, lv)]}
                for i, sp in enumerate(sk.get("specialties") or [])
            ],
        })
    return {
        "ok": True, "classKey": ck, "iterations": runs, "current": a, "change": b,
        "comparison": {
            "dpsDeltaPct": dps_delta_pct,
            "dpsDeltaPctCi95": dps_delta_ci,
            "burst15sDeltaPct": b15_delta_pct,
            "ehpDeltaPct": ehp_delta_pct,
            "cpDelta": cp_delta,
            "cpDeltaPct": cp_delta_pct,
            "topDrivers": top_drivers,
        },
        "statWeights": stat_weights,
        "scenarios": ctx.get("scenarios") or [],
        "tunablesDoc": ctx.get("tunablesDoc"),
        "calibration": {
            "mode": "relative_primary",
            "badge": "Estimate · calibration in progress",
            "note": "Relative % deltas use paired Common Random Numbers. Absolute DPS is an estimate while per-hit boss calibration continues.",
        },
        "currentLoadout": ctx["profileLoadout"], "customLoadout": ctx["customLoadout"],
        "currentSpecs": ctx["baseSpecs"], "customSpecs": ctx["customSpecs"],
        "currentLayout": ctx["baseLayout"], "customLayout": ctx["customLayout"],
        "baseGearSlots": ctx["baseGearSlots"],
        "classSkills": ctx["classSkills"],
        "catalog": catalog,
        "target": {"id": ctx["targetId"], "name": target.name, "level": target.level,
                   "ccImmune": target.cc_immune, "defense": target.defense,
                   "damageTolerancePct": target.damage_tolerance_pct,
                   "doubleResistPct": target.double_resist_pct, "perfectResistPct": target.perfect_resist_pct},
        "scenario": {
            "consumables": se.scenario_consumables(sc, target), "partyBuffs": sc.party_buffs,
            "position": sc.position, "incomingPressure": sc.incoming_pressure,
            "killsPerMinute": sc.kills_per_minute, "enablePassives": sc.enable_passives,
            "durationSec": dur,
        },
        "classes": [{"id": k, "name": k.title()} for k in SKILLS_DB.get("classes", {})],
        **_scenario_catalog(),
    }


def sim_start_job(body):
    slot = str(body.get("slot") or "main")
    global _SIM_JOB_SEQ
    cancel_ev = threading.Event()

    with SIM_JOBS_LOCK:
        _SIM_JOB_SEQ += 1
        job_id = "sim_%d_%d" % (int(time.time() * 1000), _SIM_JOB_SEQ)
        old_id = SIM_SLOT_ACTIVE.get(slot)
        if old_id and old_id in SIM_JOBS:
            SIM_JOBS[old_id]["cancel"].set()
            if SIM_JOBS[old_id]["status"] in ("running", "preview", "converged_sim"):
                SIM_JOBS[old_id]["status"] = "cancelled"
        SIM_SLOT_ACTIVE[slot] = job_id
        # Prune old jobs
        if len(SIM_JOBS) > 40:
            for k in list(SIM_JOBS.keys())[:-20]:
                SIM_JOBS.pop(k, None)
        SIM_JOBS[job_id] = {
            "jobId": job_id,
            "slot": slot,
            "status": "running",
            "progressPct": 5,
            "iterationsDone": 0,
            "iterationsTarget": 160,
            "cancel": cancel_ev,
            "data": None,
            "error": None,
            "startedAt": time.time(),
        }

    def _worker():
        try:
            ctx = _resolve_sim_context(body)
            se = _get_sim_engine()
            target = ctx["target"]
            scenario = ctx["scenario"]
            cur_spec = ctx["curSpec"]
            chg_spec = ctx["chgSpec"]
            dur = ctx["durationSec"]

            def _base_payload(cur_mc, chg_mc, crn_cmp, stat_weights, stage):
                cur_enr = _enrich_mc_result(cur_mc, cur_spec, target, scenario, dur, SKILLS_DB, include_timeline=False)
                chg_enr = _enrich_mc_result(chg_mc, chg_spec, target, scenario, dur, SKILLS_DB, include_timeline=True)
                cur_enr["combatPower"], chg_enr["combatPower"] = _cp_for_context(ctx)
                ehp_cur = cur_enr["ehp"]["ehp"]
                ehp_chg = chg_enr["ehp"]["ehp"]
                ehp_delta_pct = round(100.0 * (ehp_chg - ehp_cur) / max(1.0, ehp_cur), 2)
                return {
                    "ok": True,
                    "stage": stage,
                    "classKey": ctx["ck"],
                    "targetId": ctx["targetId"],
                    "target": {
                        "id": target.id, "name": target.name, "category": target.category,
                        "level": target.level, "ccImmune": target.cc_immune, "isPvP": target.is_pvp,
                        "defense": target.defense, "damageTolerancePct": target.damage_tolerance_pct,
                        "stagger": {"enabled": target.stagger_enabled, "gaugeHp": target.stagger_gauge_hp,
                                    "exhaustDurationSec": target.stagger_exhaust_dur_sec, "cooldownSec": target.stagger_cooldown_sec},
                        "playerCcMechanics": target.player_cc_mechanics,
                    },
                    "durationSec": dur,
                    "holdLmbRmb": scenario.hold_lmb_rmb,
                    "macroDelayMs": scenario.macro_delay_ms,
                    "useSpaceCcBreak": scenario.use_space_cc_break,
                    "reactionMs": scenario.tunable_overrides.get("player_cc_break_reaction_ms", 250.0),
                    "currentSim": cur_enr,
                    "changeSim": chg_enr,
                    "comparison": {
                        "dpsDelta": crn_cmp["deltaDps"],
                        "dpsDeltaCi95": crn_cmp["deltaDpsCi95"],
                        "dpsDeltaPct": crn_cmp["deltaPct"],
                        "dpsDeltaPctCi95": crn_cmp["deltaPctCi95"],
                        "significant": crn_cmp["significant"],
                        "ehpDeltaPct": ehp_delta_pct,
                    },
                    "statWeights": stat_weights,
                    "currentLoadout": ctx["profileLoadout"],
                    "customLoadout": ctx["customLoadout"],
                    "currentLayout": ctx["baseLayout"],
                    "customLayout": ctx["customLayout"],
                    "currentSpecs": ctx["baseSpecs"],
                    "customSpecs": ctx["customSpecs"],
                    "baseGearSlots": ctx["baseGearSlots"],
                    "customGearSlots": ctx["customGearSlots"],
                    "gearDeltas": ctx["gearDeltas"],
                    "classSkills": ctx["classSkills"],
                    "scenarios": ctx["scenarios"],
                    "lmbBasic": CLASS_LMB_BASIC.get(ctx["ck"]),
                    "spaceSkill": ctx["customLayout"].get("spaceSkill") or "Defiance",
                }

            if cancel_ev.is_set():
                return

            same_build = (se.asdict(cur_spec) == se.asdict(chg_spec))
            zero_crn = {"deltaDps": 0.0, "deltaDpsCi95": 0.0, "deltaPct": 0.0, "deltaPctCi95": 0.0, "significant": False}

            # Wave 1: Quick Preview (24 CRN iters)
            chg_w1 = se.run_monte_carlo(chg_spec, target, scenario, SKILLS_DB, n_iters=24, workers=1)
            if cancel_ev.is_set():
                return
            if same_build:
                cur_w1, crn_w1 = chg_w1, zero_crn
            else:
                cur_w1 = se.run_monte_carlo(cur_spec, target, scenario, SKILLS_DB, n_iters=24, workers=1)
                crn_w1 = se.compare_builds_crn(cur_spec, chg_spec, target, scenario, SKILLS_DB, n_iters=24)
            if cancel_ev.is_set():
                return
            p1 = _base_payload(cur_w1, chg_w1, crn_w1, [], "preview")
            with SIM_JOBS_LOCK:
                if job_id in SIM_JOBS and not cancel_ev.is_set():
                    SIM_JOBS[job_id].update({"status": "preview", "progressPct": 35, "iterationsDone": 24, "data": p1})

            # Wave 2: Converged Monte Carlo (160 CRN iters)
            chg_w2 = se.run_monte_carlo(chg_spec, target, scenario, SKILLS_DB, n_iters=160, workers=1)
            if cancel_ev.is_set():
                return
            if same_build:
                cur_w2, crn_w2 = chg_w2, zero_crn
            else:
                cur_w2 = se.run_monte_carlo(cur_spec, target, scenario, SKILLS_DB, n_iters=160, workers=1)
                if cancel_ev.is_set():
                    return
                crn_w2 = se.compare_builds_crn(cur_spec, chg_spec, target, scenario, SKILLS_DB, n_iters=120)
            if cancel_ev.is_set():
                return
            p2 = _base_payload(cur_w2, chg_w2, crn_w2, [], "converged_sim")
            with SIM_JOBS_LOCK:
                if job_id in SIM_JOBS and not cancel_ev.is_set():
                    SIM_JOBS[job_id].update({"status": "converged_sim", "progressPct": 75, "iterationsDone": 160, "data": p2})

            # Wave 3: Paired CRN Stat Weights
            weights = se.compute_stat_weights(chg_spec, target, scenario, SKILLS_DB, n_iters=12, cancel_event=cancel_ev)
            if cancel_ev.is_set():
                return
            p2["statWeights"] = weights
            p2["stage"] = "done"
            with SIM_JOBS_LOCK:
                if job_id in SIM_JOBS and not cancel_ev.is_set():
                    SIM_JOBS[job_id].update({"status": "done", "progressPct": 100, "iterationsDone": 160, "data": p2})
        except Exception as ex:
            with SIM_JOBS_LOCK:
                if job_id in SIM_JOBS:
                    SIM_JOBS[job_id].update({"status": "error", "error": str(ex)})

    threading.Thread(target=_worker, daemon=True).start()
    return {"ok": True, "jobId": job_id, "status": "running"}


def sim_get_job_status(job_id):
    with SIM_JOBS_LOCK:
        job = SIM_JOBS.get(job_id)
        if not job:
            return {"ok": False, "error": "Unknown jobId", "status": "missing"}
        return {
            "ok": True,
            "jobId": job["jobId"],
            "status": job["status"],
            "progressPct": job["progressPct"],
            "iterationsDone": job["iterationsDone"],
            "iterationsTarget": job["iterationsTarget"],
            "data": job["data"],
            "error": job["error"],
        }


def sim_cancel_job(body):
    job_id = body.get("jobId")
    with SIM_JOBS_LOCK:
        job = SIM_JOBS.get(job_id)
        if job:
            job["cancel"].set()
            job["status"] = "cancelled"
    return {"ok": True, "jobId": job_id}


def sim_start_optimize_job(body):
    slot = "opt"
    global _SIM_JOB_SEQ
    cancel_ev = threading.Event()
    with SIM_JOBS_LOCK:
        _SIM_JOB_SEQ += 1
        job_id = "opt_%d_%d" % (int(time.time() * 1000), _SIM_JOB_SEQ)
        old_id = SIM_SLOT_ACTIVE.get(slot)
        if old_id and old_id in SIM_JOBS:
            SIM_JOBS[old_id]["cancel"].set()
            SIM_JOBS[old_id]["status"] = "cancelled"
        SIM_SLOT_ACTIVE[slot] = job_id
        SIM_JOBS[job_id] = {
            "jobId": job_id, "slot": slot, "status": "running",
            "progressPct": 10, "iterationsDone": 0, "iterationsTarget": 100,
            "cancel": cancel_ev, "data": None, "error": None, "startedAt": time.time(),
        }

    def _worker():
        try:
            ctx = _resolve_sim_context(body)
            se = _get_sim_engine()
            ck = ctx["ck"]
            target = ctx["target"]
            scenario = ctx["scenario"]
            loadout = ctx["customLoadout"]
            specs = copy.deepcopy(ctx["customSpecs"])
            skill_map_s, _ = _class_skill_map(ck)
            chg_stats = ctx["chgSpec"].stats
            lmb = CLASS_LMB_BASIC.get(ck)
            space_sk = ctx["customLayout"].get("spaceSkill") or _space_skill_for(ck, list(loadout.get("Active", {}).keys()))

            # 1) Optimize specialties per Active skill using sim_engine CRN (dropping dead CC vs bosses!)
            cur_spec = ctx["chgSpec"]
            best_specs = copy.deepcopy(specs)
            if target.cc_immune:
                best_specs = drop_dead_cc_specialties(ck, loadout, best_specs, True)

            def _score(spec_map, layout_dict, n_it=32):
                bs = _app_build(ck, loadout, spec_map, layout_dict, chg_stats, ctx["snap"], ctx["combatStats"])
                mc = se.run_monte_carlo(bs, target, scenario, SKILLS_DB, n_iters=n_it, workers=1, use_cache=True)
                enr = _enrich_mc_result(mc, bs, target, scenario, ctx["durationSec"], SKILLS_DB, include_timeline=False)
                # Weight DPS + tankiness (EHP) + cross-skill buff uptime
                ehp_w = 0.25 if ("tank" in ctx["goals"] or ck == "templar") else 0.08
                return mc["dpsMean"] * (1.0 + ehp_w * (enr["ehp"]["ehp"] / max(1.0, chg_stats.hp) - 1.0) * 0.25), mc, enr

            # Evaluate candidate macro layout respecting ALL user rules
            def _build_rule_compliant_layout(spec_map):
                all_ws = {sn: (skill_map_s[sn], spec_map.get(sn, [])) for sn in loadout.get("Active", {}) if sn in skill_map_s}
                macro_skills = []
                manual_skills = []
                for cat in ("Active", "Dp"):
                    for sn, lv in (loadout.get(cat) or {}).items():
                        if sn == lmb or sn == space_sk or sn not in skill_map_s:
                            continue
                        rs = se.resolve_skill(ck, sn, lv, spec_map.get(sn, []), SKILLS_DB, all_ws)
                        if rs and rs.usage_class == "macro":
                            macro_skills.append((rs.cooldown, sn))
                        else:
                            manual_skills.append((rs.cooldown if rs else 30.0, sn))
                # Sort macro skills by cooldown ascending (low-CD fillers & high-uptime buffs first)
                macro_skills.sort(key=lambda x: (x[0], x[1]))
                keys = {}
                m_slots = ["8", "1", "4", "RMB", "Q", "E"]
                man_slots = ["2", "3", "5", "6", "7"]
                m_order = []
                for idx, (_cd, sn) in enumerate(macro_skills):
                    k = m_slots[idx % len(m_slots)]
                    keys.setdefault(k, [])
                    if len(keys[k]) < 4:
                        keys[k].append(sn)
                    if k not in m_order:
                        m_order.append(k)
                for idx, (_cd, sn) in enumerate(manual_skills):
                    k = man_slots[idx % len(man_slots)]
                    keys.setdefault(k, [])
                    if len(keys[k]) < 4:
                        keys[k].append(sn)
                return {"keys": keys, "macroOrder": m_order, "spaceSkill": space_sk}

            opt_layout = _build_rule_compliant_layout(best_specs)
            best_score, _, _ = _score(best_specs, opt_layout, n_it=8)

            # Coordinate search over top active skills' specialty combinations (respecting max_unlocked & no dead boss CC)
            active_list = list((loadout.get("Active") or {}).items())
            for idx_sk, (sn, lv) in enumerate(active_list):
                if cancel_ev.is_set():
                    return
                sk = skill_map_s.get(sn)
                if not sk or not sk.get("specialties"):
                    continue
                avail = [i + 1 for i, sp in enumerate(sk["specialties"]) if lv >= (sp.get("level") or (i + 1) * 4)]
                max_picks = min(3, len(avail))
                if len(avail) <= max_picks:
                    continue
                # Filter out pure-CC specs on CC-immune bosses
                parsed_sp = se.parse_skill_specialties(sk)
                cand_pool = avail
                if target.cc_immune:
                    non_cc = [i for i in avail if not (i - 1 < len(parsed_sp) and parsed_sp[i - 1].is_cc and parsed_sp[i - 1].skill_dmg_pct <= 0 and not parsed_sp[i - 1].cross_skill_cdr)]
                    if len(non_cc) >= max_picks:
                        cand_pool = non_cc
                import itertools
                combos = list(itertools.combinations(cand_pool, max_picks))[:8]
                for comb in combos:
                    if cancel_ev.is_set():
                        return
                    trial_specs = dict(best_specs)
                    trial_specs[sn] = list(comb)
                    trial_lay = _build_rule_compliant_layout(trial_specs)
                    sc_val, _, _ = _score(trial_specs, trial_lay, n_it=8)
                    if sc_val > best_score * 1.002:
                        best_score = sc_val
                        best_specs = trial_specs
                        opt_layout = trial_lay
                with SIM_JOBS_LOCK:
                    if job_id in SIM_JOBS:
                        SIM_JOBS[job_id]["progressPct"] = min(80, 15 + int(65 * (idx_sk + 1) / max(1, len(active_list))))

            if cancel_ev.is_set():
                return

            # Final high-precision paired CRN comparison: Current vs. Optimal
            opt_spec = _app_build(ck, loadout, best_specs, opt_layout, chg_stats, ctx["snap"], ctx["combatStats"])
            crn = se.compare_builds_crn(ctx["curSpec"], opt_spec, target, scenario, SKILLS_DB, n_iters=100)
            cur_mc = se.run_monte_carlo(ctx["curSpec"], target, scenario, SKILLS_DB, n_iters=100, workers=1)
            opt_mc = se.run_monte_carlo(opt_spec, target, scenario, SKILLS_DB, n_iters=100, workers=1)
            cur_enr = _enrich_mc_result(cur_mc, ctx["curSpec"], target, scenario, ctx["durationSec"], SKILLS_DB)
            opt_enr = _enrich_mc_result(opt_mc, opt_spec, target, scenario, ctx["durationSec"], SKILLS_DB)
            ehp_delta = round(100.0 * (opt_enr["ehp"]["ehp"] - cur_enr["ehp"]["ehp"]) / max(1.0, cur_enr["ehp"]["ehp"]), 2)

            # Data-backed alternative check: test if any manual dash/pull skill would add >2.5% DPS if macro'd (report only, never override)
            data_notes = []
            for k, arr in (opt_layout.get("keys") or {}).items():
                if k in (opt_layout.get("macroOrder") or []):
                    continue
                for sn in arr:
                    rs = se.resolve_skill(ck, sn, loadout.get("Active", {}).get(sn, 10), best_specs.get(sn, []), SKILLS_DB)
                    if rs and rs.is_dash_or_pull and rs.atk_ratio_pct > 120:
                        test_lay = copy.deepcopy(opt_layout)
                        test_lay["macroOrder"] = list(test_lay["macroOrder"]) + [k]
                        test_spec = _app_build(ck, loadout, best_specs, test_lay, chg_stats, ctx["snap"], ctx["combatStats"])
                        alt_cmp = se.compare_builds_crn(opt_spec, test_spec, target, scenario, SKILLS_DB, n_iters=40)
                        if alt_cmp["deltaPct"] >= 2.5 and alt_cmp["significant"]:
                            data_notes.append(
                                "%s is kept manual (%s), though weaving it on cooldown could add ~+%.1f%% DPS on stationary bosses."
                                % (sn, rs.usage_role, alt_cmp["deltaPct"])
                            )

            spec_changes = []
            for sn, pick in best_specs.items():
                old_p = ctx["baseSpecs"].get(sn) or []
                if sorted(pick) != sorted(old_p):
                    spec_changes.append({"skill": sn, "from": old_p, "to": pick})

            out = {
                "ok": True,
                "targetName": target.name,
                "recommendedLayout": opt_layout,
                "recommendedSpecs": best_specs,
                "macroSummary": " -> ".join(opt_layout.get("macroOrder") or []),
                "dpsDelta": crn["deltaDps"],
                "dpsDeltaPct": crn["deltaPct"],
                "dpsDeltaPctCi95": crn["deltaPctCi95"],
                "ehpDeltaPct": ehp_delta,
                "optDps": opt_mc["dpsMean"],
                "curDps": cur_mc["dpsMean"],
                "specChanges": spec_changes,
                "dataNotes": data_notes,
                "buffUptimes": opt_mc.get("perBuffUptimePct") or {},
            }
            with SIM_JOBS_LOCK:
                if job_id in SIM_JOBS and not cancel_ev.is_set():
                    SIM_JOBS[job_id].update({"status": "done", "progressPct": 100, "iterationsDone": 120, "data": out})
        except Exception as ex:
            with SIM_JOBS_LOCK:
                if job_id in SIM_JOBS:
                    SIM_JOBS[job_id].update({"status": "error", "error": str(ex)})

    threading.Thread(target=_worker, daemon=True).start()
    return {"ok": True, "jobId": job_id, "status": "running"}


def sim_manage_scenarios(body):
    region = (body.get("region") or "nae").lower()
    server_id = body.get("serverId")
    name = body.get("name")
    action = (body.get("action") or "list").lower()

    prof = None
    if server_id and name:
        with PROFILE_LOCK:
            _, prof = find_profile(region, server_id, name)

    scenarios = list(_load_sim_scenarios(prof))

    if action == "list":
        return {"ok": True, "scenarios": scenarios}

    if action == "save":
        sc_name = (body.get("scenarioName") or "").strip()[:60]
        if not sc_name:
            raise ApiError("Enter a name for the scenario.", 400)
        entry = {
            "name": sc_name,
            "savedAt": now_iso(),
            "targetId": body.get("targetId") or "cradle_hard",
            "durationSec": float(body.get("durationSec") or 120.0),
            "holdLmbRmb": body.get("holdLmbRmb", True) is not False,
            "macroDelayMs": int(body.get("macroDelayMs") or 10),
            "useSpaceCcBreak": body.get("useSpaceCcBreak", True) is not False,
            "reactionMs": float(body.get("reactionMs") or 250.0),
            "customLoadout": body.get("customLoadout"),
            "macroLayout": body.get("macroLayout"),
            "skillOptions": body.get("skillOptions"),
            "gearSlots": body.get("gearSlots"),
        }
        scenarios = [s for s in scenarios if s.get("name") != sc_name]
        scenarios.insert(0, entry)
        scenarios = scenarios[:20]
        _save_sim_scenarios(region, server_id, name, scenarios)
        return {"ok": True, "scenarios": scenarios}

    if action == "delete":
        sc_name = (body.get("scenarioName") or "").strip()
        scenarios = [s for s in scenarios if s.get("name") != sc_name]
        _save_sim_scenarios(region, server_id, name, scenarios)
        return {"ok": True, "scenarios": scenarios}

    if action == "compare":
        names = body.get("scenarioNames") or []
        selected = [s for s in scenarios if s.get("name") in names][:4]
        if not selected:
            raise ApiError("Select at least one saved scenario to compare.", 400)
        se = _get_sim_engine()
        rows = []
        # Baseline is Current on the active targetId (or first scenario's targetId)
        target_id = body.get("targetId") or selected[0].get("targetId") or "cradle_hard"
        base_ctx = _resolve_sim_context(dict(body, targetId=target_id, customLoadout=None, macroLayout=None, skillOptions=None, gearSlots=None))
        base_mc = se.run_monte_carlo(base_ctx["curSpec"], base_ctx["target"], base_ctx["scenario"], SKILLS_DB, n_iters=80, workers=1)
        base_enr = _enrich_mc_result(base_mc, base_ctx["curSpec"], base_ctx["target"], base_ctx["scenario"], base_ctx["durationSec"], SKILLS_DB)
        rows.append({
            "name": "Current (Baseline)",
            "isBaseline": True,
            "targetName": base_ctx["target"].name,
            "dpsMean": base_mc["dpsMean"],
            "dpsCi95Pct": base_mc["dpsCi95Pct"],
            "deltaPct": 0.0,
            "deltaPctCi95": 0.0,
            "ehp": base_enr["ehp"]["ehp"],
            "critPct": base_mc["ratesMean"]["critPct"],
            "doublePct": base_mc["ratesMean"]["doublePct"],
            "multiHitPct": base_mc["ratesMean"]["multiHitPct"],
            "spaceSavedSec": base_mc["spaceBreakUptimeSavedSecMean"],
        })
        for sc_entry in selected:
            sbody = dict(body)
            sbody.update({
                "targetId": target_id,
                "durationSec": sc_entry.get("durationSec") or base_ctx["durationSec"],
                "holdLmbRmb": sc_entry.get("holdLmbRmb", True),
                "macroDelayMs": sc_entry.get("macroDelayMs") or 10,
                "useSpaceCcBreak": sc_entry.get("useSpaceCcBreak", True),
                "reactionMs": sc_entry.get("reactionMs") or 250.0,
                "customLoadout": sc_entry.get("customLoadout"),
                "macroLayout": sc_entry.get("macroLayout"),
                "skillOptions": sc_entry.get("skillOptions"),
                "gearSlots": sc_entry.get("gearSlots"),
            })
            sctx = _resolve_sim_context(sbody)
            smc = se.run_monte_carlo(sctx["chgSpec"], sctx["target"], sctx["scenario"], SKILLS_DB, n_iters=80, workers=1)
            senr = _enrich_mc_result(smc, sctx["chgSpec"], sctx["target"], sctx["scenario"], sctx["durationSec"], SKILLS_DB)
            cmp = se.compare_builds_crn(base_ctx["curSpec"], sctx["chgSpec"], sctx["target"], sctx["scenario"], SKILLS_DB, n_iters=80)
            rows.append({
                "name": sc_entry["name"],
                "isBaseline": False,
                "targetName": sctx["target"].name,
                "dpsMean": smc["dpsMean"],
                "dpsCi95Pct": smc["dpsCi95Pct"],
                "deltaPct": cmp["deltaPct"],
                "deltaPctCi95": cmp["deltaPctCi95"],
                "ehp": senr["ehp"]["ehp"],
                "critPct": smc["ratesMean"]["critPct"],
                "doublePct": smc["ratesMean"]["doublePct"],
                "multiHitPct": smc["ratesMean"]["multiHitPct"],
                "spaceSavedSec": smc["spaceBreakUptimeSavedSecMean"],
            })
        return {"ok": True, "targetId": target_id, "targetName": base_ctx["target"].name, "rows": rows}

    raise ApiError("Unknown scenario action: %s" % action, 400)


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
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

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
            if u.path == "/favicon.ico":
                svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="#0d1320"/><path d="M16 4L27 25H5Z" fill="none" stroke="#60a5fa" stroke-width="2.6"/><circle cx="16" cy="18" r="3" fill="#f59e0b"/></svg>'
                return self._send(200, svg, "image/svg+xml")
            if u.path == "/brotli_decode.js":
                with open(RES_DIR / "ui" / "brotli_decode.js", "r", encoding="utf-8") as f:
                    return self._send(200, f.read(), "application/javascript; charset=utf-8")
            if u.path == "/app.js":
                with open(RES_DIR / "ui" / "app.js", "r", encoding="utf-8") as f:
                    return self._send(200, f.read(), "application/javascript; charset=utf-8")
            if u.path == "/studio_tc.js":
                with open(RES_DIR / "ui" / "studio_tc.js", "r", encoding="utf-8") as f:
                    return self._send(200, f.read(), "application/javascript; charset=utf-8")
            if u.path in ("/", "/index.html"):
                with open(UI_FILE, "r", encoding="utf-8") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if u.path == "/api/health":
                return self._send(200, {"ok": True, "app": APP_NAME, "version": VERSION, "channel": UPDATE_CHANNEL})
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
            if u.path == "/api/sim/meta":
                return self._send(200, sim_get_meta())
            if u.path == "/api/skill-compare/status":
                jid = (qs.get("jobId") or [""])[0]
                return self._send(200, skill_compare_job_status(jid))
            if u.path == "/api/sim/status":
                return self._send(200, sim_get_job_status(qs.get("jobId", [""])[0]))
            if u.path == "/api/sim/tunables":
                return self._send(200, {"ok": True, "tunablesDoc": _sim_load_tunables_doc()})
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
            if u.path == "/api/skill-compare":
                return self._send(200, _cached_compute("skill-compare", body, compute_skill_level_compare))
            if u.path == "/api/skill-compare/start":
                return self._send(200, skill_compare_start_job(body))
            if u.path == "/api/skill-specialties":
                return self._send(200, set_skill_specialties(body))
            if u.path == "/api/skill-path":
                return self._send(200, set_skill_path(body))
            if u.path == "/api/rotation-sim":
                return self._send(200, _cached_compute("rotation-sim", body, run_rotation_sim))
            if u.path == "/api/rotation-optimize":
                return self._send(200, _cached_compute("rotation-optimize", body, run_rotation_optimize))
            if u.path == "/api/theorycraft-presets":
                return self._send(200, manage_theorycraft_presets(body))
            if u.path == "/api/sim/live":
                return self._send(200, sim_live_compare(body))
            if u.path == "/api/sim/start":
                return self._send(200, sim_start_job(body))
            if u.path == "/api/sim/cancel":
                return self._send(200, sim_cancel_job(body))
            if u.path == "/api/sim/optimize":
                return self._send(200, sim_start_optimize_job(body))
            if u.path == "/api/sim/scenarios":
                return self._send(200, sim_manage_scenarios(body))
            if u.path == "/api/sim/tunables":
                return self._send(200, sim_save_tunables(body))
            if u.path == "/api/sim/calibrate-log":
                return self._send(200, sim_calibrate_log(body))
            if u.path == "/api/apply-update":
                return self._send(200, apply_update(body))
            if u.path == "/api/beta-token":
                return self._send(200, save_beta_token(body))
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
