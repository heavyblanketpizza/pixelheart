"""Canonical Stardew Valley 1.6 vanilla routine, animation, festival, and crowd importer.

Pure Python, zero Qt dependencies. Reads locally installed Stardew Valley XNB
content read-only using MEETC#TE's bounded XNB/tBIN decoders; never bundles
game text or executes game code.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
import functools
from pathlib import Path
import re
from typing import Any
import uuid

from PIL import Image

from .event_assets import (
    AnimationClip,
    EventAssetPack,
    FrameStep,
    ScheduleDialogueMode,
)
from .game_scene_assets import (
    content_root as resolve_game_content_root,
    discover_game_root,
    load_texture,
    parse_tbin,
)
from .local_templates import _read_bounded, _safe_path
from .routine import (
    ACTIVE_FESTIVAL_BY_ID,
    ACTIVE_FESTIVAL_DEFS,
    ActiveFestivalEntry,
    FACINGS,
    Facing,
    FestivalSpot,
    FestivalStagingAction,
    FestivalYearPlan,
    FriendshipGate,
    INT_TO_FACING,
    LocationReplacement,
    PASSIVE_FESTIVAL_BY_ID,
    PASSIVE_FESTIVAL_DEFS,
    PatrolStep,
    RoutinePack,
    SEASONS,
    ScheduleRule,
    ScheduleStop,
    SpecialDaysPlan,
    WEEKDAYS,
    human_rule_summary,
    new_routine_pack,
)
from .xnb_preview import (
    MAX_PACKED,
    XnbError,
    decode_xnb,
    map_payload,
    string_dictionary,
    texture_image,
)


CANONICAL_ROMANCEABLE_NPCS: tuple[str, ...] = (
    "Alex",
    "Elliott",
    "Harvey",
    "Sam",
    "Sebastian",
    "Shane",
    "Abigail",
    "Emily",
    "Haley",
    "Leah",
    "Maru",
    "Penny",
)

# Verified against Stardew Valley 1.6.15 Data/Characters.xnb (FestivalVanillaActorIndex)
# and all 16 active festival tBIN maps (Maps/characters.xnb tile_index // 4 -> actor, % 4 -> dir).
FESTIVAL_VANILLA_ACTOR_BY_INDEX: dict[int, str] = {
    0: "Abigail",
    1: "Caroline",
    2: "Clint",
    3: "Demetrius",
    4: "Willy",
    5: "Elliott",
    6: "Emily",
    7: "Evelyn",
    8: "George",
    9: "Gus",
    10: "Haley",
    11: "Harvey",
    12: "Jas",
    13: "Jodi",
    14: "Alex",
    15: "Kent",
    16: "Leah",
    17: "Lewis",
    18: "Linus",
    19: "Marlon",
    20: "Marnie",
    21: "Maru",
    22: "Pam",
    23: "Penny",
    24: "Pierre",
    25: "Robin",
    26: "Sam",
    27: "Sebastian",
    28: "Shane",
    29: "Vincent",
    30: "Wizard",
    31: "Dwarf",
    32: "Sandy",
    33: "Krobus",
    34: "Leo",
}

_VANILLA_HOME_FACING: dict[str, Facing] = {
    "Alex": "left",
    "Elliott": "up",
    "Harvey": "right",
    "Sam": "right",
    "Sebastian": "right",
    "Shane": "left",
    "Abigail": "left",
    "Emily": "down",
    "Haley": "right",
    "Leah": "left",
    "Maru": "left",
    "Penny": "right",
}

_SEASON_BY_LOWER: dict[str, str] = {s.lower(): s for s in SEASONS}
_WEEKDAY_BY_LOWER: dict[str, str] = {w.lower(): w for w in WEEKDAYS}
_PASSIVE_FESTIVAL_BY_LOWER: dict[str, str] = {pf.id.lower(): pf.id for pf in PASSIVE_FESTIVAL_DEFS}
_ADVANCED_MOVE_PAUSE_DIR: dict[int, Facing] = {1: "right", 2: "down", 3: "left", 4: "up"}

_POST_EVENT_SCRIPT_KEYS: dict[str, tuple[str, ...]] = {
    "spring13": ("afterEggHunt",),
    "winter8": ("afterIceFishing",),
    "winter25": ("secretSanta",),
}

_SAFE_NPC_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}\Z")
_INT_RE = re.compile(r"-?\d+\Z")
_SAFE_ANIM_KEY_RE = re.compile(r"[A-Za-z0-9_]{1,64}\Z")


@dataclass(frozen=True)
class CrowdActor:
    """One vanilla villager ghost placed on a festival or everyday map."""

    npc_name: str
    x: int
    y: int
    facing: str = "down"
    activity: str = ""


@dataclass(frozen=True)
class VanillaRoutineImportResult:
    """Complete lossless import of one vanilla NPC's routine, animations, and festivals."""

    npc_name: str
    routine: RoutinePack
    event_assets: EventAssetPack
    outfit_frame_counts: dict[str, int]
    schedule_strings: dict[str, str]
    animation_strings: dict[str, str]
    warnings: tuple[str, ...]
    raw_schedule_keys: tuple[str, ...]


# === Content Root & Bounded XNB Reading ===

def _resolve_content_root(content_root: Path | str | None = None) -> Path:
    """Resolve a Stardew Valley Content folder from a bundle, install dir, or fixture dir."""
    if content_root is None:
        discovered = discover_game_root()
        if discovered is None:
            raise XnbError("Locate your Stardew Valley installation to import vanilla routines.")
        return resolve_game_content_root(discovered)

    try:
        return resolve_game_content_root(content_root)
    except XnbError:
        pass

    root = Path(content_root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise XnbError("Choose a valid Stardew Valley Content folder.")
    candidates = (
        "",
        "Content",
        "Resources/Content",
        "MacOS/Content",
        "Contents/Resources/Content",
        "Contents/MacOS/Content",
        "Stardew Valley.app/Contents/Resources/Content",
        "Stardew Valley.app/Contents/MacOS/Content",
    )
    markers = ("Characters/schedules", "Data/Festivals", "Data/animationDescriptions.xnb", "Maps")
    for rel in candidates:
        candidate = root if not rel else _safe_path(root, rel, directory=True)
        if candidate is None:
            continue
        for marker in markers:
            is_dir = not marker.endswith(".xnb")
            if _safe_path(candidate, marker, directory=is_dir) is not None:
                return candidate
    raise XnbError("This folder does not contain Stardew Valley game Content.")


def _read_xnb_bytes(root: Path, relative_xnb: str) -> bytes | None:
    path = _safe_path(root, relative_xnb)
    if path is None:
        return None
    return _read_bounded(root, path, MAX_PACKED, None)


def _read_xnb_string_dict(root: Path, relative_xnb: str) -> dict[str, str]:
    payload = _read_xnb_bytes(root, relative_xnb)
    if payload is None:
        return {}
    return string_dictionary(payload)


def _read_xnb_tbin(root: Path, map_name: str) -> dict[str, Any] | None:
    payload = _read_xnb_bytes(root, f"Maps/{map_name}.xnb")
    if payload is None:
        return None
    return parse_tbin(map_payload(payload))


@functools.lru_cache(maxsize=8)
def _cached_animation_descriptions(root_str: str) -> dict[str, str]:
    return _read_xnb_string_dict(Path(root_str), "Data/animationDescriptions.xnb")


@functools.lru_cache(maxsize=8)
def _cached_animation_strings(root_str: str) -> dict[str, str]:
    return _read_xnb_string_dict(Path(root_str), "Strings/animationDescriptions.xnb")


@functools.lru_cache(maxsize=64)
def _cached_string_asset(root_str: str, asset_rel: str) -> dict[str, str]:
    clean = asset_rel.replace("\\", "/").strip("/")
    if not clean or ".." in clean.split("/"):
        return {}
    if not clean.lower().endswith(".xnb"):
        clean = clean + ".xnb"
    try:
        return _read_xnb_string_dict(Path(root_str), clean)
    except (XnbError, ValueError, OSError):
        return {}


@functools.lru_cache(maxsize=16)
def _cached_festival_data(root_str: str, festival_id: str) -> dict[str, str]:
    return _read_xnb_string_dict(Path(root_str), f"Data/Festivals/{festival_id}.xnb")


@functools.lru_cache(maxsize=8)
def _cached_shops_raw_bytes(root_str: str) -> bytes:
    payload = _read_xnb_bytes(Path(root_str), "Data/Shops.xnb")
    if payload is None:
        return b""
    try:
        _kind, data = decode_xnb(payload)
        return data
    except (XnbError, ValueError):
        return b""


@functools.lru_cache(maxsize=8)
def _cached_all_schedules(root_str: str) -> tuple[tuple[str, tuple[tuple[str, str], ...]], ...]:
    root = Path(root_str)
    sched_dir = _safe_path(root, "Characters/schedules", directory=True)
    if sched_dir is None:
        return ()
    entries: list[tuple[str, tuple[tuple[str, str], ...]]] = []
    for path in sorted(sched_dir.iterdir(), key=lambda p: p.name):
        if path.suffix.lower() != ".xnb":
            continue
        stem = path.stem
        if stem.casefold() == "template" or not _SAFE_NPC_RE.fullmatch(stem):
            continue
        try:
            data = _read_xnb_string_dict(root, f"Characters/schedules/{stem}.xnb")
        except (XnbError, ValueError, OSError):
            continue
        entries.append((stem, tuple(data.items())))
    return tuple(entries)


@functools.lru_cache(maxsize=128)
def _cached_crowd_sprite_crop(root_str: str, npc_name: str, facing: str, season: str) -> Image.Image | None:
    """Load & crop a single 16×32 idle frame for a vanilla crowd villager ghost."""
    if not _SAFE_NPC_RE.fullmatch(npc_name):
        return None
    root = Path(root_str)
    candidates = []
    if season == "winter":
        candidates.append(f"Characters/{npc_name}_Winter")
    candidates.append(f"Characters/{npc_name}")
    sheet: Image.Image | None = None
    for asset in candidates:
        try:
            sheet, _p, _k = load_texture(root, asset)
            break
        except (XnbError, ValueError, OSError):
            continue
    if sheet is None or sheet.width < 64 or sheet.width % 4 != 0:
        return None
    fw = sheet.width // 4
    fh = fw * 2
    if sheet.height < fh * 4:
        return None
    row = {"down": 0, "right": 1, "up": 2, "left": 3}.get(facing, 0)
    return sheet.crop((0, row * fh, fw, (row + 1) * fh)).convert("RGBA")


def load_crowd_sprite_image(
    npc_name: str,
    *,
    facing: str = "down",
    season: str = "spring",
    content_root: Path | str | None = None,
) -> Image.Image | None:
    """Return a cached idle sprite crop for a vanilla villager crowd ghost, or None."""
    try:
        root = _resolve_content_root(content_root)
        img = _cached_crowd_sprite_crop(str(root), npc_name, facing, season)
        return img.copy() if img is not None else None
    except (XnbError, ValueError, OSError):
        return None


def clear_vanilla_routine_cache() -> None:
    """Clear all internal LRU caches for vanilla schedule, festival, and crowd data."""
    _cached_animation_descriptions.cache_clear()
    _cached_animation_strings.cache_clear()
    _cached_string_asset.cache_clear()
    _cached_festival_data.cache_clear()
    _cached_shops_raw_bytes.cache_clear()
    _cached_all_schedules.cache_clear()
    _cached_crowd_sprite_crop.cache_clear()
    _load_festival_crowd_cached.cache_clear()
    _load_daily_crowd_cached.cache_clear()


# === Tokenization & Primitive Parsers (Shared with vanilla_artwork.py) ===

def _split_slash_quoted(text: str) -> list[str]:
    """Split a Stardew schedule or event script on '/' outside double quotes."""
    parts: list[str] = []
    start = 0
    in_quotes = False
    for idx, ch in enumerate(text):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == "/" and not in_quotes:
            parts.append(text[start:idx])
            start = idx + 1
    parts.append(text[start:])
    return [part.strip() for part in parts if part.strip()]


def _tokenize_with_quotes(segment: str) -> list[tuple[str, bool]]:
    """Tokenize a schedule stop or event command, preserving quoted strings."""
    tokens: list[tuple[str, bool]] = []
    i = 0
    n = len(segment)
    while i < n:
        while i < n and segment[i].isspace():
            i += 1
        if i >= n:
            break
        if segment[i] == '"':
            i += 1
            start = i
            while i < n and segment[i] != '"':
                i += 1
            tokens.append((segment[start:i], True))
            if i < n and segment[i] == '"':
                i += 1
        else:
            start = i
            while i < n and not segment[i].isspace():
                i += 1
            tokens.append((segment[start:i], False))
    return tokens


def _parse_int(token: str) -> int | None:
    if _INT_RE.fullmatch(token):
        return int(token)
    return None


def _parse_facing_token(token: str, default: Facing = "down") -> Facing:
    clean = token.strip().lower()
    if clean in FACINGS:
        return clean  # type: ignore[return-value]
    num = _parse_int(clean)
    if num is not None and num in INT_TO_FACING:
        return INT_TO_FACING[num]
    return default


def _compress_frame_steps(frames: list[int] | tuple[int, ...], *, max_repeat: int = 60) -> tuple[FrameStep, ...]:
    steps: list[FrameStep] = []
    i = 0
    n = len(frames)
    while i < n:
        frame = frames[i]
        run = 1
        while i + run < n and frames[i + run] == frame and run < max_repeat:
            run += 1
        steps.append(FrameStep(frame=frame, repeat=run))
        i += run
    return tuple(steps)


def _humanize_anim_name(anim_key: str, npc_name: str) -> str:
    prefix = npc_name.lower() + "_"
    tail = anim_key[len(prefix):] if anim_key.lower().startswith(prefix) else anim_key
    words = [w for w in tail.replace("-", "_").split("_") if w]
    if not words:
        return anim_key[:120]
    label = " ".join(w.capitalize() for w in words)
    return f"{npc_name}: {label}"[:120]


def _resolve_string_reference(root_str: str, reference: str) -> str:
    ref = reference.strip()
    if ":" not in ref:
        return ""
    asset_part, key_part = ref.split(":", 1)
    asset_dict = _cached_string_asset(root_str, asset_part)
    if key_part in asset_dict:
        return asset_dict[key_part]
    lower_key = key_part.casefold()
    for k, v in asset_dict.items():
        if k.casefold() == lower_key:
            return v
    return ""


def _classify_schedule_key(key: str) -> dict[str, Any]:
    """Classify a Stardew schedule dictionary key into structured RoutinePack rule fields."""
    raw = key.strip()
    low = raw.lower()
    if low == "greenrain":
        return {"trigger_kind": "green_rain_y1"}
    if low == "default":
        return {"trigger_kind": "default_fallback"}
    if low == "marriagejob":
        return {"trigger_kind": "marriage_job", "married": True}
    if low in ("rain", "rain2"):
        return {"trigger_kind": "rain", "rain_variant": low}
    if low in _SEASON_BY_LOWER:
        return {"trigger_kind": "season", "season": _SEASON_BY_LOWER[low]}
    if low in _WEEKDAY_BY_LOWER:
        return {"trigger_kind": "weekday", "weekday": _WEEKDAY_BY_LOWER[low]}
    if low.isdigit() and 1 <= int(low) <= 28:
        return {"trigger_kind": "day_of_month", "day": int(low)}

    # Marriage keys
    if low.startswith("marriage_"):
        rest = raw[9:]
        rlow = rest.lower()
        if rlow in _WEEKDAY_BY_LOWER:
            return {"trigger_kind": "marriage_weekday", "weekday": _WEEKDAY_BY_LOWER[rlow], "married": True}
        m_sd = re.fullmatch(r"(spring|summer|fall|winter)_(\d{1,2})", rlow)
        if m_sd and 1 <= int(m_sd.group(2)) <= 28:
            return {
                "trigger_kind": "marriage_season_day",
                "season": m_sd.group(1),
                "day": int(m_sd.group(2)),
                "married": True,
            }
        m_pf = re.fullmatch(r"([A-Za-z]+)(?:_(\d+))?", rest)
        if m_pf and m_pf.group(1).lower() in _PASSIVE_FESTIVAL_BY_LOWER:
            return {
                "trigger_kind": "marriage_passive_festival",
                "passive_festival_id": _PASSIVE_FESTIVAL_BY_LOWER[m_pf.group(1).lower()],
                "passive_festival_day": int(m_pf.group(2) or 0),
                "married": True,
            }

    # Passive festival (single)
    m_pf = re.fullmatch(r"([A-Za-z]+)(?:_(\d+))?", raw)
    if m_pf and m_pf.group(1).lower() in _PASSIVE_FESTIVAL_BY_LOWER:
        return {
            "trigger_kind": "passive_festival",
            "passive_festival_id": _PASSIVE_FESTIVAL_BY_LOWER[m_pf.group(1).lower()],
            "passive_festival_day": int(m_pf.group(2) or 0),
        }

    # Season + day
    m_sd = re.fullmatch(r"(spring|summer|fall|winter)_(\d{1,2})", low)
    if m_sd and 1 <= int(m_sd.group(2)) <= 28:
        return {"trigger_kind": "season_day", "season": m_sd.group(1), "day": int(m_sd.group(2))}

    # Day + hearts
    m_dh = re.fullmatch(r"(\d{1,2})_(\d{1,2})", low)
    if m_dh and 1 <= int(m_dh.group(1)) <= 28 and 1 <= int(m_dh.group(2)) <= 14:
        return {"trigger_kind": "day_hearts", "day": int(m_dh.group(1)), "hearts": int(m_dh.group(2))}

    # Season + weekday + hearts
    m_swh = re.fullmatch(r"(spring|summer|fall|winter)_(mon|tue|wed|thu|fri|sat|sun)_(\d{1,2})", low)
    if m_swh and 1 <= int(m_swh.group(3)) <= 14:
        return {
            "trigger_kind": "season_weekday_hearts",
            "season": m_swh.group(1),
            "weekday": _WEEKDAY_BY_LOWER[m_swh.group(2)],
            "hearts": int(m_swh.group(3)),
        }

    # Season + weekday
    m_sw = re.fullmatch(r"(spring|summer|fall|winter)_(mon|tue|wed|thu|fri|sat|sun)", low)
    if m_sw:
        return {
            "trigger_kind": "season_weekday",
            "season": m_sw.group(1),
            "weekday": _WEEKDAY_BY_LOWER[m_sw.group(2)],
        }

    # Weekday + hearts
    m_wh = re.fullmatch(r"(mon|tue|wed|thu|fri|sat|sun)_(\d{1,2})", low)
    if m_wh and 1 <= int(m_wh.group(2)) <= 14:
        return {
            "trigger_kind": "weekday_hearts",
            "weekday": _WEEKDAY_BY_LOWER[m_wh.group(1)],
            "hearts": int(m_wh.group(2)),
        }

    return {"trigger_kind": "named", "custom_key": raw}


def _collect_schedule_referenced_anim_keys(raw_schedules: Mapping[str, str]) -> set[str]:
    """Collect every animation key token referenced by schedule stop commands."""
    referenced: set[str] = set()
    for skey, sval in raw_schedules.items():
        if skey.endswith("_Replacement"):
            continue
        for seg in _split_slash_quoted(sval):
            toks = _tokenize_with_quotes(seg)
            if len(toks) < 2:
                continue
            head = toks[0][0]
            if head.upper() in ("GOTO", "MAIL", "NOT"):
                continue
            if not (head == "0" or head.isdigit() or (head.startswith("a") and head[1:].isdigit())):
                continue
            if toks[1][0].casefold() == "bed":
                continue
            pos = 3 if _parse_int(toks[1][0]) is not None else 4
            if pos < len(toks) and not toks[pos][1] and _parse_int(toks[pos][0]) is not None:
                pos += 1
            while pos < len(toks):
                tok, was_quoted = toks[pos]
                pos += 1
                if was_quoted:
                    continue
                if tok.startswith("square_") or tok in ("change_beach", "change_normal"):
                    continue
                if ":" in tok and ("\\" in tok or "/" in tok or tok.startswith("Strings")):
                    continue
                if _SAFE_ANIM_KEY_RE.fullmatch(tok):
                    referenced.add(tok)
    return referenced


def _parse_animation_description_entry(
    anim_key: str,
    raw_val: str,
    *,
    npc_name: str,
    root_str: str,
    anim_strings: Mapping[str, str],
) -> tuple[AnimationClip | None, str]:
    """Parse one `Data/animationDescriptions` entry into an AnimationClip + resolved dialogue text."""
    parts = raw_val.split("/")
    if len(parts) < 3:
        return None, ""
    intro = [int(t) for t in parts[0].split() if _parse_int(t) is not None and int(t) >= 0]
    loop = [int(t) for t in parts[1].split() if _parse_int(t) is not None and int(t) >= 0]
    outro = [int(t) for t in parts[2].split() if _parse_int(t) is not None and int(t) >= 0]
    if not loop and not intro and not outro:
        return None, ""

    part3 = parts[3].strip() if len(parts) > 3 else ""
    dlg_mode: ScheduleDialogueMode = "none"
    dlg_key = ""
    dlg_text = ""
    if part3.lower() == "silent":
        dlg_mode = "silent"
    elif part3:
        dlg_mode = "line"
        dlg_key = part3
        if ":" in part3:
            k_tail = part3.split(":", 1)[1]
            dlg_text = anim_strings.get(k_tail, "") or _resolve_string_reference(root_str, part3)
        else:
            dlg_text = anim_strings.get(part3, "")

    laying_down = False
    offset_x, offset_y = 0, 0
    for meta in parts[4:]:
        m = meta.strip()
        if not m:
            continue
        if m.lower() == "laying_down":
            laying_down = True
        elif m.lower().startswith("offset "):
            otoks = m.split()
            if len(otoks) >= 3:
                ox = _parse_int(otoks[1])
                oy = _parse_int(otoks[2])
                if ox is not None and oy is not None:
                    offset_x, offset_y = ox, oy

    clip = AnimationClip(
        id=f"anim_{anim_key}",
        name=_humanize_anim_name(anim_key, npc_name),
        target_actor="$npc",
        steps=_compress_frame_steps(loop or intro or outro),
        frame_ms=100,
        mode="loop",
        flip=False,
        pixel_offset=(offset_x, offset_y),
        intro_steps=_compress_frame_steps(intro),
        outro_steps=_compress_frame_steps(outro),
        schedule_animation_key=anim_key,
        schedule_dialogue_mode=dlg_mode,
        schedule_dialogue_key=dlg_key,
        schedule_dialogue_text=dlg_text,
        laying_down=laying_down,
    )
    return clip, dlg_text


def _import_npc_animation_clips(
    npc_name: str,
    raw_schedules: Mapping[str, str],
    root_str: str,
) -> tuple[tuple[AnimationClip, ...], dict[str, str], list[str]]:
    """Import every animationDescriptions clip owned by or referenced by ``npc_name``."""
    descs = _cached_animation_descriptions(root_str)
    anim_strings = _cached_animation_strings(root_str)
    referenced = _collect_schedule_referenced_anim_keys(raw_schedules)
    prefix = npc_name.lower() + "_"

    clips: list[AnimationClip] = []
    resolved_strings: dict[str, str] = {}
    warnings: list[str] = []

    target_keys = sorted(
        k for k in descs
        if k.lower().startswith(prefix) or k in referenced
    )
    for akey in target_keys:
        clip, dlg_text = _parse_animation_description_entry(
            akey,
            descs[akey],
            npc_name=npc_name,
            root_str=root_str,
            anim_strings=anim_strings,
        )
        if clip is not None:
            clips.append(clip)
            if dlg_text:
                resolved_strings[akey] = dlg_text

    for missing in sorted(referenced - set(descs.keys())):
        warnings.append(f"Schedule references animation '{missing}', which is missing from Data/animationDescriptions.")

    return tuple(clips), resolved_strings, warnings


# === Public Listing & Crowd Loaders ===

def list_vanilla_villagers(content_root: Path | None = None) -> tuple[str, ...]:
    """List vanilla villager schedule names from ``Characters/schedules/*.xnb``."""
    root = _resolve_content_root(content_root)
    sched_dir = _safe_path(root, "Characters/schedules", directory=True)
    if sched_dir is None:
        return ()
    names: list[str] = []
    for path in sched_dir.iterdir():
        if path.suffix.lower() != ".xnb":
            continue
        stem = path.stem
        if stem.casefold() != "template" and _SAFE_NPC_RE.fullmatch(stem):
            names.append(stem)
    return tuple(sorted(names))


def _normalize_festival_phase(phase: str) -> str:
    clean = phase.strip().lower().replace("-", "_")
    if clean in ("set_up", "setup"):
        return "set_up"
    if clean in ("main_event", "mainevent"):
        return "main_event"
    raise ValueError(f"Unsupported festival phase: {phase!r}.")


def _extract_actor_activities_from_script(script: str) -> dict[str, str]:
    activities: dict[str, str] = {}
    for cmd in _split_slash_quoted(script):
        toks = [t for t, _q in _tokenize_with_quotes(cmd)]
        if len(toks) < 2:
            continue
        op = toks[0]
        actor = toks[1].rstrip("?")
        if not actor:
            continue
        if op == "animate":
            activities[actor] = "animate"
        elif op == "advancedMove":
            activities.setdefault(actor, "patrol")
        elif op == "showFrame" and len(toks) >= 3:
            activities.setdefault(actor, f"frame:{toks[2]}")
    return activities


def _parse_additional_characters(raw_value: str) -> list[CrowdActor]:
    actors: list[CrowdActor] = []
    for entry in _split_slash_quoted(raw_value):
        toks = [t for t, _q in _tokenize_with_quotes(entry)]
        if len(toks) < 4:
            continue
        npc_name = toks[0]
        x = _parse_int(toks[1])
        y = _parse_int(toks[2])
        if x is None or y is None:
            continue
        facing = _parse_facing_token(toks[3], "down")
        actors.append(CrowdActor(npc_name=npc_name, x=x, y=y, facing=facing, activity=""))
    return actors


def _festival_data_for_year(festival_dict: dict[str, str], base_key: str, year: int) -> str:
    max_year = 1
    while f"{base_key}_y{max_year + 1}" in festival_dict:
        max_year += 1
    year_idx = year % max_year
    if year_idx == 0:
        year_idx = max_year
    resolved_key = f"{base_key}_y{year_idx}" if year_idx > 1 else base_key
    return festival_dict.get(resolved_key, "")


@functools.lru_cache(maxsize=256)
def _load_festival_crowd_cached(
    root_str: str,
    festival_id: str,
    effective_year: int,
    norm_phase: str,
) -> tuple[CrowdActor, ...]:
    fdef = ACTIVE_FESTIVAL_BY_ID[festival_id]
    if norm_phase == "main_event" and not fdef.has_main_event:
        return ()

    root = Path(root_str)
    map_name = fdef.y2_map if effective_year == 2 else fdef.y1_map
    layer_name = "Set-Up" if norm_phase == "set_up" else fdef.main_event_layer

    fdict = _cached_festival_data(root_str, festival_id)
    script_key = "set-up" if norm_phase == "set_up" else "mainEvent"
    script_str = _festival_data_for_year(fdict, script_key, effective_year)
    activities = _extract_actor_activities_from_script(script_str)

    ordered_names: list[str] = []
    by_name: dict[str, CrowdActor] = {}

    tbin = _read_xnb_tbin(root, map_name)
    if tbin is not None:
        target_layer = next(
            (layer for layer in tbin["layers"] if layer["name"].casefold() == layer_name.casefold()),
            None,
        )
        if target_layer is not None:
            for x, y, (_sheet_id, tile_index, _blend, _props) in target_layer["tiles"]:
                actor_idx = tile_index // 4
                facing_int = tile_index % 4
                npc_name = FESTIVAL_VANILLA_ACTOR_BY_INDEX.get(actor_idx, f"Unknown_{actor_idx}")
                facing = INT_TO_FACING.get(facing_int, "down")
                if npc_name not in by_name:
                    ordered_names.append(npc_name)
                    by_name[npc_name] = CrowdActor(
                        npc_name=npc_name,
                        x=x,
                        y=y,
                        facing=facing,
                        activity=activities.get(npc_name, ""),
                    )

    add_raw = _festival_data_for_year(fdict, f"{layer_name}_additionalCharacters", effective_year)
    if add_raw:
        for extra_actor in _parse_additional_characters(add_raw):
            actor = CrowdActor(
                npc_name=extra_actor.npc_name,
                x=extra_actor.x,
                y=extra_actor.y,
                facing=extra_actor.facing,
                activity=activities.get(extra_actor.npc_name, ""),
            )
            if extra_actor.npc_name not in by_name:
                ordered_names.append(extra_actor.npc_name)
            by_name[extra_actor.npc_name] = actor

    return tuple(by_name[name] for name in ordered_names)


def load_festival_crowd(
    festival_id: str,
    year: int = 1,
    phase: str = "set_up",
    content_root: Path | None = None,
) -> tuple[CrowdActor, ...]:
    """Load all vanilla villagers positioned on an active festival map layer (cached)."""
    if festival_id not in ACTIVE_FESTIVAL_BY_ID:
        raise ValueError(f"Unknown active festival ID: {festival_id!r}.")
    effective_year = 2 if year % 2 == 0 else 1
    norm_phase = _normalize_festival_phase(phase)
    root = _resolve_content_root(content_root)
    return _load_festival_crowd_cached(str(root), festival_id, effective_year, norm_phase)


def _lookup_ci(mapping: Mapping[str, str], key: str) -> tuple[str, str] | None:
    if key in mapping:
        return key, mapping[key]
    target = key.casefold()
    for k, v in mapping.items():
        if k.casefold() == target:
            return k, v
    return None


def _resolve_unmarried_schedule_raw(
    raw_dict: Mapping[str, str],
    *,
    season: str,
    weekday: str,
    day: int,
    weather: str,
    passive_festival_id: str,
) -> tuple[str, str] | None:
    candidates: list[str] = []
    if weather == "green_rain":
        candidates.append("GreenRain")
    if passive_festival_id:
        pf_def = PASSIVE_FESTIVAL_BY_ID.get(passive_festival_id)
        if pf_def is not None and pf_def.start_day <= day <= pf_def.end_day:
            candidates.append(f"{passive_festival_id}_{day - pf_def.start_day + 1}")
        elif 1 <= day <= 3:
            candidates.append(f"{passive_festival_id}_{day}")
        candidates.append(passive_festival_id)
    candidates.extend((f"{season}_{day}", str(day)))
    if weather in ("rain", "rainy", "storm", "stormy"):
        candidates.append("rain")
    candidates.extend((f"{season}_{weekday}", weekday, season, f"spring_{weekday}", "spring", "default"))
    for key in candidates:
        hit = _lookup_ci(raw_dict, key)
        if hit is not None:
            return hit
    return None


def _follow_schedule_segments_for_crowd(raw_dict: Mapping[str, str], start_key: str, season: str) -> list[str]:
    visited: set[str] = set()
    current_key = start_key
    while True:
        norm = current_key.casefold()
        if norm in visited:
            return []
        visited.add(norm)
        hit = _lookup_ci(raw_dict, current_key)
        if hit is None:
            return []
        segments = _split_slash_quoted(hit[1])
        if not segments:
            return []
        idx = 0
        first_toks = [t for t, _q in _tokenize_with_quotes(segments[0])]
        if not first_toks:
            return []
        head = first_toks[0].upper()
        if head == "GOTO" and len(first_toks) >= 2:
            target = first_toks[1]
            if target.casefold() == "no_schedule":
                return []
            current_key = (season if _lookup_ci(raw_dict, season) else "spring") if target.casefold() == "season" else target
            continue
        if head in ("MAIL", "NOT"):
            idx = 1
        if idx < len(segments):
            next_toks = [t for t, _q in _tokenize_with_quotes(segments[idx])]
            if next_toks and next_toks[0].upper() == "GOTO" and len(next_toks) >= 2:
                target = next_toks[1]
                if target.casefold() == "no_schedule":
                    return []
                current_key = (season if _lookup_ci(raw_dict, season) else "spring") if target.casefold() == "season" else target
                continue
        return segments[idx:]


def _parse_stop_for_crowd(segment: str, prev_location: str) -> tuple[int, str, int, int, Facing, str] | None:
    toks = _tokenize_with_quotes(segment)
    if len(toks) < 2:
        return None
    time_raw = toks[0][0]
    if time_raw.startswith("a") and time_raw[1:].isdigit():
        t_val = int(time_raw[1:])
    elif time_raw.isdigit():
        t_val = int(time_raw)
    else:
        return None
    if toks[1][0].casefold() == "bed":
        return (t_val, "bed", 0, 0, "down", "sleep")
    maybe_x = _parse_int(toks[1][0])
    if maybe_x is not None:
        if len(toks) < 3:
            return None
        maybe_y = _parse_int(toks[2][0])
        if maybe_y is None:
            return None
        loc, x, y, rest_idx = (prev_location or "Town"), maybe_x, maybe_y, 3
    else:
        if len(toks) < 4:
            return None
        loc = toks[1][0]
        maybe_x = _parse_int(toks[2][0])
        maybe_y = _parse_int(toks[3][0])
        if maybe_x is None or maybe_y is None:
            return None
        x, y, rest_idx = maybe_x, maybe_y, 4
    facing: Facing = "down"
    if rest_idx < len(toks) and not toks[rest_idx][1]:
        f_num = _parse_int(toks[rest_idx][0])
        if f_num is not None and f_num in INT_TO_FACING:
            facing = INT_TO_FACING[f_num]
            rest_idx += 1
    activity = ""
    for tok, was_quoted in toks[rest_idx:]:
        if was_quoted or (":" in tok and ("\\" in tok or "/" in tok or tok.startswith("Strings"))):
            continue
        activity = tok
        break
    return (t_val, loc, x, y, facing, activity)


def _resolve_bed_fallback(raw_dict: Mapping[str, str], season: str) -> tuple[str, int, int, Facing] | None:
    for fallback_key in ("default", "spring"):
        segs = _follow_schedule_segments_for_crowd(raw_dict, fallback_key, season)
        prev_loc = ""
        last_real: tuple[str, int, int, Facing] | None = None
        for seg in segs:
            parsed = _parse_stop_for_crowd(seg, prev_loc)
            if parsed is None:
                continue
            _t, loc, x, y, facing, _act = parsed
            if loc != "bed":
                prev_loc = loc
                last_real = (loc, x, y, facing)
        if last_real is not None:
            return last_real
    return None


@functools.lru_cache(maxsize=512)
def _load_daily_crowd_cached(
    root_str: str,
    location_cf: str,
    season: str,
    weekday: str,
    time: int,
    weather: str,
    day: int,
    passive_festival_id: str,
) -> tuple[CrowdActor, ...]:
    all_schedules = _cached_all_schedules(root_str)
    actors: list[CrowdActor] = []
    # Match Desert-Festival -> Desert and Beach-NightMarket -> Beach
    match_locs = {location_cf}
    if location_cf == "desert-festival":
        match_locs.add("desert")
    elif location_cf == "beach-nightmarket":
        match_locs.add("beach")

    for npc_name, items in all_schedules:
        if npc_name == "LeoMainland":
            continue
        raw_dict = dict(items)
        resolved = _resolve_unmarried_schedule_raw(
            raw_dict,
            season=season,
            weekday=weekday,
            day=day,
            weather=weather,
            passive_festival_id=passive_festival_id,
        )
        if resolved is None:
            continue
        segments = _follow_schedule_segments_for_crowd(raw_dict, resolved[0], season)
        if not segments:
            continue
        prev_loc = ""
        active_stop: tuple[str, int, int, Facing, str] | None = None
        for seg in segments:
            parsed = _parse_stop_for_crowd(seg, prev_loc)
            if parsed is None:
                continue
            t_val, loc, x, y, facing, act = parsed
            if loc == "bed":
                bed_spot = _resolve_bed_fallback(raw_dict, season)
                if bed_spot is not None:
                    loc, x, y, facing = bed_spot
                else:
                    continue
            else:
                prev_loc = loc
            if t_val <= time:
                active_stop = (loc, x, y, facing, act)
            elif active_stop is None:
                break
        if active_stop is not None and active_stop[0].casefold() in match_locs:
            actors.append(CrowdActor(
                npc_name=npc_name,
                x=active_stop[1],
                y=active_stop[2],
                facing=active_stop[3],
                activity=active_stop[4],
            ))
    return tuple(actors)


def load_daily_crowd(
    location: str,
    *,
    season: str = "spring",
    weekday: str = "Mon",
    time: int = 900,
    weather: str = "sunny",
    day: int = 1,
    passive_festival_id: str = "",
    content_root: Path | None = None,
) -> tuple[CrowdActor, ...]:
    """Load vanilla villagers standing on ``location`` at the given day/time (cached)."""
    root = _resolve_content_root(content_root)
    return _load_daily_crowd_cached(
        str(root),
        location.strip().casefold(),
        season.lower(),
        weekday,
        int(time),
        weather.lower(),
        int(day),
        passive_festival_id,
    )


# === Full Lossless Vanilla NPC Routine Importer ===

def _parse_festival_staging_for_npc(
    script: str,
    npc_name: str,
    *,
    phase: str,
    post_event_key: str = "",
) -> list[FestivalStagingAction]:
    actions: list[FestivalStagingAction] = []
    npc_cf = npc_name.casefold()
    for raw_cmd in _split_slash_quoted(script):
        toks = [t for t, _q in _tokenize_with_quotes(raw_cmd)]
        if len(toks) < 2:
            continue
        op = toks[0]
        if toks[1].rstrip("?").casefold() != npc_cf:
            continue

        aid = str(uuid.uuid4())
        if op == "showFrame" and len(toks) >= 3:
            fr = _parse_int(toks[2])
            if fr is not None and fr >= 0:
                flip = len(toks) >= 4 and toks[3].lower() == "true"
                actions.append(FestivalStagingAction(
                    id=aid, kind="show_frame", phase=phase, frame=fr, flip=flip, post_event_key=post_event_key,  # type: ignore[arg-type]
                ))
        elif op == "animate" and len(toks) >= 6:
            flip = toks[2].lower() == "true"
            loop = toks[3].lower() == "true"
            ms = _parse_int(toks[4]) or 200
            frames = tuple(int(t) for t in toks[5:] if _parse_int(t) is not None and int(t) >= 0)
            if frames:
                actions.append(FestivalStagingAction(
                    id=aid, kind="animate", phase=phase, frames=frames, frame_ms=max(16, min(60000, ms)),
                    loop=loop, flip=flip, post_event_key=post_event_key,  # type: ignore[arg-type]
                ))
        elif op == "advancedMove" and len(toks) >= 5:
            loop = toks[2].lower() == "true"
            steps: list[PatrolStep] = []
            i = 3
            while i + 1 < len(toks):
                a = _parse_int(toks[i])
                b = _parse_int(toks[i + 1])
                i += 2
                if a is None or b is None:
                    continue
                if a in _ADVANCED_MOVE_PAUSE_DIR and b >= 50:
                    steps.append(PatrolStep(kind="pause", facing=_ADVANCED_MOVE_PAUSE_DIR[a], duration_ms=b))
                else:
                    steps.append(PatrolStep(kind="move", dx=a, dy=b))
            if steps:
                actions.append(FestivalStagingAction(
                    id=aid, kind="advanced_move", phase=phase, loop=loop, patrol_steps=tuple(steps), post_event_key=post_event_key,  # type: ignore[arg-type]
                ))
        elif op == "positionOffset" and len(toks) >= 4:
            ox, oy = _parse_int(toks[2]), _parse_int(toks[3])
            if ox is not None and oy is not None:
                actions.append(FestivalStagingAction(
                    id=aid, kind="position_offset", phase=phase,
                    offset_x=max(-512, min(512, ox)), offset_y=max(-512, min(512, oy)),
                    post_event_key=post_event_key,  # type: ignore[arg-type]
                ))
        elif op == "faceDirection" and len(toks) >= 3:
            cont = len(toks) >= 4 and toks[3].lower() == "true"
            actions.append(FestivalStagingAction(
                id=aid, kind="face_direction", phase=phase, facing=_parse_facing_token(toks[2]),
                continue_flag=cont, post_event_key=post_event_key,  # type: ignore[arg-type]
            ))
        elif op == "extendSourceRect" and len(toks) >= 3:
            if toks[2].lower() == "reset":
                actions.append(FestivalStagingAction(
                    id=aid, kind="extend_source_rect", phase=phase, reset_extend=True, post_event_key=post_event_key,  # type: ignore[arg-type]
                ))
            elif len(toks) >= 4:
                ew, eh = _parse_int(toks[2]), _parse_int(toks[3])
                if ew is not None and eh is not None:
                    actions.append(FestivalStagingAction(
                        id=aid, kind="extend_source_rect", phase=phase,
                        extend_w=max(-512, min(512, ew)), extend_h=max(-512, min(512, eh)),
                        post_event_key=post_event_key,  # type: ignore[arg-type]
                    ))
        elif op == "emote" and len(toks) >= 3:
            eid = _parse_int(toks[2])
            if eid is not None:
                cont = len(toks) >= 4 and toks[3].lower() == "true"
                actions.append(FestivalStagingAction(
                    id=aid, kind="emote", phase=phase, emote_id=eid, continue_flag=cont, post_event_key=post_event_key,  # type: ignore[arg-type]
                ))
        elif op == "shake" and len(toks) >= 3:
            ms = _parse_int(toks[2]) or 400
            actions.append(FestivalStagingAction(
                id=aid, kind="shake", phase=phase, duration_ms=max(0, min(60000, ms)), post_event_key=post_event_key,  # type: ignore[arg-type]
            ))
        elif op == "jump":
            actions.append(FestivalStagingAction(
                id=aid, kind="jump", phase=phase, post_event_key=post_event_key,  # type: ignore[arg-type]
            ))
        elif op == "move" and len(toks) >= 5:
            dx, dy = _parse_int(toks[2]), _parse_int(toks[3])
            if dx is not None and dy is not None:
                cont = len(toks) >= 6 and toks[5].lower() == "true"
                actions.append(FestivalStagingAction(
                    id=aid, kind="move", phase=phase, dx=dx, dy=dy, facing=_parse_facing_token(toks[4]),
                    continue_flag=cont, post_event_key=post_event_key,  # type: ignore[arg-type]
                ))
        elif op == "warp" and len(toks) >= 4:
            wx, wy = _parse_int(toks[2]), _parse_int(toks[3])
            if wx is not None and wy is not None and wx >= 0 and wy >= 0:
                actions.append(FestivalStagingAction(
                    id=aid, kind="warp", phase=phase, x=wx, y=wy, post_event_key=post_event_key,  # type: ignore[arg-type]
                ))
        elif op == "changeSprite" and len(toks) >= 3:
            actions.append(FestivalStagingAction(
                id=aid, kind="change_sprite", phase=phase, sprite_asset=toks[2], post_event_key=post_event_key,  # type: ignore[arg-type]
            ))
    return actions


def _sprite_sheet_frame_count(root: Path, rel_xnb: str) -> int | None:
    payload = _read_xnb_bytes(root, rel_xnb)
    if payload is None:
        return None
    try:
        img = texture_image(payload)
    except XnbError:
        return None
    if img.width < 64 or img.width % 4 != 0:
        return None
    fw = img.width // 4
    fh = fw * 2
    if img.height < fh:
        return None
    return (img.height // fh) * 4


def import_vanilla_npc_routine(
    npc_name: str,
    *,
    content_root: Path | str | None = None,
    base_assets: EventAssetPack | None = None,
) -> VanillaRoutineImportResult:
    """Losslessly import a vanilla villager's schedules, animations, festivals, and special days."""
    if not _SAFE_NPC_RE.fullmatch(npc_name):
        raise ValueError(f"Unsupported NPC name: {npc_name!r}.")
    root = _resolve_content_root(content_root)
    root_str = str(root)

    raw_sched = _read_xnb_string_dict(root, f"Characters/schedules/{npc_name}.xnb")
    if not raw_sched:
        raise XnbError(f"Could not find Characters/schedules/{npc_name}.xnb in Stardew Valley Content.")
    sched_strings = _read_xnb_string_dict(root, f"Strings/schedules/{npc_name}.xnb")
    dlg_dict = _read_xnb_string_dict(root, f"Characters/Dialogue/{npc_name}.xnb")

    imported_clips, anim_strings, warnings = _import_npc_animation_clips(npc_name, raw_sched, root_str)
    clip_id_by_key = {c.schedule_animation_key.casefold(): c.id for c in imported_clips if c.schedule_animation_key}

    # Merge imported clips into base_assets cleanly (preserving unrelated clips/outfits/props)
    existing_assets = base_assets or EventAssetPack()
    existing_by_id = {c.id: c for c in existing_assets.clips}
    merged_clips = list(existing_assets.clips)
    for clip in imported_clips:
        if clip.id in existing_by_id:
            merged_clips = [clip if c.id == clip.id else c for c in merged_clips]
        else:
            merged_clips.append(clip)
    merged_assets = replace(existing_assets, clips=tuple(merged_clips))

    rules: list[ScheduleRule] = []
    replacements: list[LocationReplacement] = []

    for skey, sval in raw_sched.items():
        if skey.endswith("_Replacement"):
            toks = [t for t, _q in _tokenize_with_quotes(sval)]
            if len(toks) >= 3:
                x = _parse_int(toks[1])
                y = _parse_int(toks[2])
                if x is not None and y is not None:
                    replacements.append(LocationReplacement(
                        source_location=skey[:-len("_Replacement")],
                        target_location=toks[0],
                        x=max(0, x),
                        y=max(0, y),
                        facing=_parse_facing_token(toks[3]) if len(toks) >= 4 else "down",
                    ))
            continue

        cls = _classify_schedule_key(skey)
        segments = _split_slash_quoted(sval)
        mail_flag = ""
        mail_else_goto = ""
        gates: list[FriendshipGate] = []
        goto_target = ""
        stops: list[ScheduleStop] = []
        prev_loc = ""

        idx = 0
        while idx < len(segments):
            toks = _tokenize_with_quotes(segments[idx])
            if not toks:
                idx += 1
                continue
            head = toks[0][0]
            h_up = head.upper()
            if h_up == "MAIL" and len(toks) >= 2:
                mail_flag = toks[1][0]
                if idx + 1 < len(segments):
                    nxt = _tokenize_with_quotes(segments[idx + 1])
                    if nxt and nxt[0][0].upper() == "GOTO" and len(nxt) >= 2:
                        mail_else_goto = nxt[1][0]
                        idx += 2
                        continue
                idx += 1
                continue
            if h_up == "NOT" and len(toks) >= 4 and toks[1][0].lower() == "friendship":
                j = 2
                while j + 1 < len(toks):
                    h_val = _parse_int(toks[j + 1][0])
                    if h_val is not None:
                        gates.append(FriendshipGate(npc=toks[j][0], hearts=max(0, min(14, h_val))))
                    j += 2
                idx += 1
                continue
            if h_up == "GOTO" and len(toks) >= 2:
                goto_target = toks[1][0]
                idx += 1
                continue

            # Parse schedule stop
            time_mode = "depart"
            if head == "0":
                time_mode, t_val = "start_of_day", 0
            elif head.startswith("a") and head[1:].isdigit():
                time_mode, t_val = "arrive", int(head[1:])
            elif head.isdigit():
                t_val = int(head)
            else:
                idx += 1
                continue

            if len(toks) >= 2 and toks[1][0].casefold() == "bed":
                stops.append(ScheduleStop(
                    id=str(uuid.uuid4()),
                    time_mode=time_mode,  # type: ignore[arg-type]
                    time=t_val,
                    stop_kind="bed",
                    location="bed",
                ))
                idx += 1
                continue

            omit_map = False
            pos = 1
            if pos < len(toks) and _parse_int(toks[pos][0]) is not None:
                omit_map = True
                loc = prev_loc or "Town"
                x = _parse_int(toks[pos][0]) or 0
                y = _parse_int(toks[pos + 1][0]) if pos + 1 < len(toks) else 0
                pos += 2
            elif pos + 2 < len(toks):
                loc = toks[pos][0]
                x = _parse_int(toks[pos + 1][0]) or 0
                y = _parse_int(toks[pos + 2][0]) or 0
                pos += 3
            else:
                idx += 1
                continue
            prev_loc = loc

            facing: Facing = "down"
            if pos < len(toks) and not toks[pos][1] and _parse_int(toks[pos][0]) is not None:
                facing = _parse_facing_token(toks[pos][0], "down")
                pos += 1

            behavior_kind = "stand"
            sq_w, sq_h, sq_facing = 3, 3, ""
            anim_clip_id, anim_key = "", ""
            attire_action = ""
            dlg_key, dlg_text = "", ""

            while pos < len(toks):
                tok, was_quoted = toks[pos]
                pos += 1
                if was_quoted or (":" in tok and ("\\" in tok or "/" in tok or tok.startswith("Strings"))):
                    dlg_key = tok
                    dlg_text = _resolve_string_reference(root_str, tok)
                    if not dlg_text and ":" in tok:
                        dlg_text = sched_strings.get(tok.split(":", 1)[1], "")
                elif tok.startswith("square_"):
                    sp = tok.split("_")
                    if len(sp) >= 3 and sp[1].isdigit() and sp[2].isdigit():
                        behavior_kind = "square"
                        sq_w = max(1, min(30, int(sp[1])))
                        sq_h = max(1, min(30, int(sp[2])))
                        if len(sp) >= 4:
                            sq_facing = _parse_facing_token(sp[3], "down")
                elif tok in ("change_beach", "change_normal"):
                    behavior_kind = "island_attire"
                    attire_action = tok
                elif _SAFE_ANIM_KEY_RE.fullmatch(tok):
                    behavior_kind = "animation"
                    anim_key = tok
                    anim_clip_id = clip_id_by_key.get(tok.casefold(), "")

            stops.append(ScheduleStop(
                id=str(uuid.uuid4()),
                time_mode=time_mode,  # type: ignore[arg-type]
                time=t_val,
                stop_kind="location",
                location=loc,
                x=max(0, min(4095, x or 0)),
                y=max(0, min(4095, y or 0)),
                facing=facing,
                behavior_kind=behavior_kind,  # type: ignore[arg-type]
                square_w=sq_w,
                square_h=sq_h,
                square_facing=sq_facing,
                animation_clip_id=anim_clip_id,
                animation_key=anim_key,
                island_attire_action=attire_action,  # type: ignore[arg-type]
                dialogue_key=dlg_key,
                dialogue_text=dlg_text,
                omit_map=omit_map,
            ))
            idx += 1

        rule = ScheduleRule(
            id=str(uuid.uuid4()),
            name="",
            enabled=True,
            trigger_kind=cls["trigger_kind"],
            season=cls.get("season", "spring"),
            weekday=cls.get("weekday", "Mon"),
            day=cls.get("day", 1),
            hearts=cls.get("hearts", 0),
            rain_variant=cls.get("rain_variant", "rain"),
            passive_festival_id=cls.get("passive_festival_id", ""),
            passive_festival_day=cls.get("passive_festival_day", 0),
            married=bool(cls.get("married", False)),
            custom_key=cls.get("custom_key", ""),
            mail_flag=mail_flag,
            mail_else_goto=mail_else_goto,
            not_friendship=tuple(gates),
            goto_target=goto_target,
            stops=tuple(stops),
        )
        rules.append(replace(rule, name=human_rule_summary(rule)[:120]))

    # Active Festivals (Year 1 & Year 2 positions, staging, and dialogue)
    festivals: dict[str, ActiveFestivalEntry] = {}
    for fdef in ACTIVE_FESTIVAL_DEFS:
        fid = fdef.id
        fdict = _cached_festival_data(root_str, fid)
        y1_setup_crowd = {a.npc_name.casefold(): a for a in _load_festival_crowd_cached(root_str, fid, 1, "set_up")}
        y2_setup_crowd = {a.npc_name.casefold(): a for a in _load_festival_crowd_cached(root_str, fid, 2, "set_up")}
        y1_main_crowd = {a.npc_name.casefold(): a for a in _load_festival_crowd_cached(root_str, fid, 1, "main_event")} if fdef.has_main_event else {}
        y2_main_crowd = {a.npc_name.casefold(): a for a in _load_festival_crowd_cached(root_str, fid, 2, "main_event")} if fdef.has_main_event else {}

        npc_cf = npc_name.casefold()
        a_y1_s = y1_setup_crowd.get(npc_cf)
        a_y2_s = y2_setup_crowd.get(npc_cf)
        a_y1_m = y1_main_crowd.get(npc_cf)
        a_y2_m = y2_main_crowd.get(npc_cf)

        attends = a_y1_s is not None or a_y2_s is not None

        def _build_spot(actor: CrowdActor | None, script_key: str, phase: str, post_keys: tuple[str, ...]) -> FestivalSpot | None:
            if actor is None:
                return None
            stg = _parse_festival_staging_for_npc(fdict.get(script_key, ""), npc_name, phase=phase)
            for pk in post_keys:
                stg.extend(_parse_festival_staging_for_npc(fdict.get(pk, ""), npc_name, phase="post_event", post_event_key=pk))
            return FestivalSpot(x=actor.x, y=actor.y, facing=actor.facing, staging=tuple(stg))  # type: ignore[arg-type]

        post_y1 = _POST_EVENT_SCRIPT_KEYS.get(fid, ())
        post_y2 = tuple(f"{k}_y2" for k in post_y1)

        y1_plan = FestivalYearPlan(
            setup=_build_spot(a_y1_s, "set-up", "set_up", post_y1),
            main_event=_build_spot(a_y1_m, "mainEvent", "main_event", ()),
            dialogue=fdict.get(npc_name, ""),
            spouse_dialogue=fdict.get(f"{npc_name}_spouse", ""),
            roommate_dialogue=fdict.get(f"{npc_name}_roommate", ""),
        )
        y2_plan = FestivalYearPlan(
            setup=_build_spot(a_y2_s, "set-up_y2", "set_up", post_y2),
            main_event=_build_spot(a_y2_m, "mainEvent_y2" if fdef.has_main_event_y2_script else "mainEvent", "main_event", ()),
            dialogue=fdict.get(f"{npc_name}_y2", y1_plan.dialogue),
            spouse_dialogue=fdict.get(f"{npc_name}_spouse_y2", y1_plan.spouse_dialogue),
            roommate_dialogue=fdict.get(f"{npc_name}_roommate_y2", y1_plan.roommate_dialogue),
        )
        y2_differs = (
            y2_plan.setup != y1_plan.setup
            or y2_plan.main_event != y1_plan.main_event
            or y2_plan.dialogue != y1_plan.dialogue
            or y2_plan.spouse_dialogue != y1_plan.spouse_dialogue
        )
        festivals[fid] = ActiveFestivalEntry(
            festival_id=fid,
            attends=attends,
            year1=y1_plan,
            year2_override=y2_differs,
            year2=y2_plan if y2_differs else FestivalYearPlan(),
        )

    # Special days dialogue from Characters/Dialogue/<npc_name>.xnb
    resort_dlgs = {k: v for k, v in dlg_dict.items() if k.startswith("Resort")}
    pf_dlgs = {
        k: v for k, v in dlg_dict.items()
        if any(k.startswith(p) for p in ("DesertFestival", "NightMarket", "TroutDerby", "SquidFest"))
    }
    shops_bytes = _cached_shops_raw_bytes(root_str)
    has_desert_vendor = f"DesertFestival_{npc_name}".encode("utf-8") in shops_bytes

    special_days = SpecialDaysPlan(
        flower_dance_accept=dlg_dict.get("FlowerDance_Accept", ""),
        flower_dance_accept_spouse=dlg_dict.get("FlowerDance_Accept_Spouse", ""),
        flower_dance_decline=dlg_dict.get("FlowerDance_Decline", dlg_dict.get("danceRejection", "")),
        winter_star_give_before=dlg_dict.get("WinterStar_GiveGift_Before", ""),
        winter_star_give_after=dlg_dict.get("WinterStar_GiveGift_After", ""),
        winter_star_receive_gift=dlg_dict.get("WinterStar_ReceiveGift", ""),
        green_rain_dialogue_y1=dlg_dict.get("GreenRain", ""),
        green_rain_dialogue_y2=dlg_dict.get("GreenRain_2", ""),
        green_rain_finished_dialogue=dlg_dict.get("GreenRainFinished", ""),
        resort_dialogues=resort_dlgs,
        desert_vendor_enabled=has_desert_vendor,
        passive_festival_dialogues=pf_dlgs,
        patio_dialogue=dlg_dict.get(f"patio_{npc_name}", ""),
        home_facing=_VANILLA_HOME_FACING.get(npc_name, "down"),
    )

    outfit_counts: dict[str, int] = {}
    for variant, rel in (
        ("default", f"Characters/{npc_name}.xnb"),
        ("winter", f"Characters/{npc_name}_Winter.xnb"),
        ("beach", f"Characters/{npc_name}_Beach.xnb"),
    ):
        cnt = _sprite_sheet_frame_count(root, rel)
        if cnt is not None:
            outfit_counts[variant] = cnt

    pack = RoutinePack(
        version=2,
        rules=tuple(rules),
        location_replacements=tuple(replacements),
        festivals=festivals,
        special_days=special_days,
    )
    return VanillaRoutineImportResult(
        npc_name=npc_name,
        routine=pack,
        event_assets=merged_assets,
        outfit_frame_counts=outfit_counts,
        schedule_strings=sched_strings,
        animation_strings=anim_strings,
        warnings=tuple(warnings),
        raw_schedule_keys=tuple(raw_sched.keys()),
    )


def clone_vanilla_routine_as_template(
    npc_name: str,
    target_npc_slug: str,
    *,
    content_root: Path | str | None = None,
    base_assets: EventAssetPack | None = None,
) -> VanillaRoutineImportResult:
    """Import a vanilla NPC's routine structure as a clean starter template (strips vanilla text, renames anim keys)."""
    raw = import_vanilla_npc_routine(npc_name, content_root=content_root, base_assets=base_assets)
    slug = re.sub(r"[^a-z0-9_]+", "_", (target_npc_slug or "npc").strip().lower()).strip("_") or "npc"
    src_prefix = npc_name.lower() + "_"

    key_remap: dict[str, str] = {}
    id_remap: dict[str, str] = {}
    new_clips: list[AnimationClip] = []
    for clip in raw.event_assets.clips:
        if clip.schedule_animation_key:
            old_k = clip.schedule_animation_key
            tail = old_k[len(src_prefix):] if old_k.lower().startswith(src_prefix) else old_k
            new_k = f"{slug}_{tail}"[:64]
            new_id = f"anim_{new_k}"
            key_remap[old_k.casefold()] = new_k
            id_remap[clip.id] = new_id
            new_clips.append(replace(
                clip,
                id=new_id,
                name=clip.name.replace(f"{npc_name}: ", ""),
                schedule_animation_key=new_k,
                schedule_dialogue_mode="silent" if clip.schedule_dialogue_mode == "silent" else "none",
                schedule_dialogue_key="",
                schedule_dialogue_text="",
            ))
        else:
            new_clips.append(clip)

    clean_rules: list[ScheduleRule] = []
    for rule in raw.routine.rules:
        clean_stops = tuple(
            replace(
                s,
                animation_clip_id=id_remap.get(s.animation_clip_id, s.animation_clip_id),
                animation_key=key_remap.get(s.animation_key.casefold(), s.animation_key),
                dialogue_key="",
                dialogue_text="",
            )
            for s in rule.stops
        )
        clean_rules.append(replace(rule, stops=clean_stops))

    clean_fests: dict[str, ActiveFestivalEntry] = {}
    for fid, entry in raw.routine.festivals.items():
        clean_fests[fid] = replace(
            entry,
            year1=replace(entry.year1, dialogue="", spouse_dialogue="", roommate_dialogue="", extra_dialogue={}),
            year2=replace(entry.year2, dialogue="", spouse_dialogue="", roommate_dialogue="", extra_dialogue={}),
        )

    clean_sd = replace(
        raw.routine.special_days,
        flower_dance_accept="",
        flower_dance_accept_spouse="",
        flower_dance_accept_roommate="",
        flower_dance_decline="",
        winter_star_give_before="",
        winter_star_give_after="",
        winter_star_give_before_spouse="",
        winter_star_give_after_spouse="",
        winter_star_receive_gift="",
        winter_star_extra_dialogue={},
        green_rain_dialogue_y1="",
        green_rain_dialogue_y2="",
        green_rain_finished_dialogue="",
        resort_dialogues={},
        passive_festival_dialogues={},
        patio_dialogue="",
    )

    clean_pack = replace(
        raw.routine,
        rules=tuple(clean_rules),
        festivals=clean_fests,
        special_days=clean_sd,
    )
    return replace(
        raw,
        routine=clean_pack,
        event_assets=replace(raw.event_assets, clips=tuple(new_clips)),
        schedule_strings={},
        animation_strings={},
    )
