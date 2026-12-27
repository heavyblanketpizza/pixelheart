"""Revision-specific export, installation, and in-game playtest evidence.

The legacy ``creator`` document key remains the storage location for release
records so existing projects retain their export history and observations.
All public operations return copies and preserve other project metadata.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Mapping

from .story import event_game_id, exported_npc_id, is_v2_event


PLAYTEST_STATUSES = ("untested", "passed", "failed")
_TRACKING = {"tests", "exports", "installation", "installations", "last_export", "last_install", "updated_at"}
_SMAPI_LOG_TAIL_BYTES = 2 * 1024 * 1024
_SMAPI_HEADER = re.compile(r"^\[\d{2}:\d{2}:\d{2}\s+(TRACE|DEBUG|INFO|WARN|ERROR|ALERT)\s+([^\]]+)\]")
_STANDALONE_ERROR = re.compile(r"^(?:ERROR\b|Unhandled exception\b)", re.IGNORECASE)
_VALID_SEASONS = ("spring", "summer", "fall", "winter")
_WEEKDAY_TO_DAY = {"mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6, "sun": 7}
_WEATHER_DEBUG_COMMANDS = {
    "rainy": "debug rain",
    "rain": "debug rain",
    "storm": "debug rain",
    "snow": "debug rain",
    "green_rain": "debug greenrain",
    "greenrain": "debug greenrain",
    "wind": "debug debrisweather",
    "debris": "debug debrisweather",
    "debrisweather": "debug debrisweather",
}


@dataclass(frozen=True)
class SmapiLogReport:
    """Filtered errors and warnings extracted from SMAPI-latest.txt for one mod."""
    log_path: Path | None
    found: bool
    lines: tuple[str, ...]
    errors: tuple[str, ...]
    warnings: tuple[str, ...]


class PlaytestError(ValueError):
    """The requested release operation would record invalid evidence."""


def _now():
    return datetime.now(timezone.utc).isoformat()


def content_fingerprint(document):
    """Hash authoring content, excluding evidence records and volatile timestamps."""
    def clean(value, path=()):
        if isinstance(value, dict):
            result = {key: clean(item, path + (key,)) for key, item in value.items()
                      if key not in {"created_at", "updated_at"}
                      and not (path == ("artwork",) and key in {"review", "labels"})
                      and not (path[:1] == ("artwork",) and key == "artwork_context")
                      and not (path == ("creator",) and key in _TRACKING)}

            if not path and result.get("format") == "meetcute-project":
                result["format"] = "pixelheart-project"
            if path == ("item_catalog",) and result.get("format") == "meetcute-item-catalog":
                result["format"] = "pixelheart-item-catalog"
            if not path and result.get("creator") == {}:
                result.pop("creator")
            return result
        if isinstance(value, list):
            return [clean(item, path) for item in value]
        return value
    try:
        payload = json.dumps(clean(document), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise PlaytestError("Project content must be valid JSON.") from exc
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _current_record(document, key):
    record = document.get("creator", {}).get(key) or {}
    return record if record.get("fingerprint") == content_fingerprint(document) else {}


def playtest_cases(document):
    from .world import exported_location_id, exported_mod_id
    character = document.get("character", {})
    world = document.get("world", {})
    npc = exported_npc_id(character)
    mod_id = exported_mod_id(character)
    location = character.get("home_map", "Town")

    def map_name(reference):
        for place in world.get("locations", []):
            if place.get("spouse_room"):
                continue
            game_id = exported_location_id(place, character)
            if reference in (place.get("internal_name"), game_id):
                return f"{place.get('name') or place['internal_name']} (game map: {game_id})"
        return reference

    x, y = character.get("home_x", 32), character.get("home_y", 62)
    cases = [
        {"id": "load", "title": "The game loads the pack", "instructions": "Launch the installed revision through SMAPI with Content Patcher. Load a test save, check the SMAPI log for this pack, and confirm there are no red errors."},
        {"id": "meet", "title": "Meet your character", "instructions": f"On a fresh test save, find {character.get('name', 'your character')} in {map_name(location)}, starting near tile {x}, {y}. Talk once and confirm the introduction, portrait and display name. Internal NPC ID: {npc}."},
        {"id": "routine", "title": "Follow a whole day", "instructions": "Sleep once, then follow the character through every authored stop from 06:00 until the final stop. Check walkable tiles, routes between maps, facing and sprite frames. Repeat in each authored season and weather variant."},
        {"id": "dialogue", "title": "Check everyday conversation", "instructions": "Talk on each weekday. Confirm distinct authored lines and expressions. Check any season, heart-level and post-event conversation rules at their intended conditions."},
        {"id": "gifts", "title": "Give the chosen gifts", "instructions": (
            "Give an item from each taste and check the response. Try a gift with its own dialogue, then another "
            "with the same taste. For alternative replies, repeat in the next week or on the next birthday. "
            "Check each box, expression and use of the farmer’s name."
        )},
    ]
    for event in character.get("events", []):
        if not isinstance(event, dict):
            continue
        if is_v2_event(event):
            if event.get("status") != "ready":
                continue
            trigger = event.get("trigger") if isinstance(event.get("trigger"), dict) else {}
            prereqs = [pid for pid in (trigger.get("prerequisite_event_ids") or []) if pid]
            start, end = trigger.get("time_start", 600), trigger.get("time_end", 2400)
            hearts = event.get("hearts")
            if hearts is None:
                hearts = trigger.get("min_hearts", 0)
            ev_loc = event.get("trigger_location") or location
            seasons = [s for s in (trigger.get("seasons") or []) if s and s != "any"]
            weathers = [w for w in (trigger.get("weathers") or []) if w and w != "any"]
            relationship = trigger.get("relationship", "any")
            house_upgrade = trigger.get("min_house_upgrade", 0)
            repeat = trigger.get("repeat", "once")
            instructions = f"Reach at least {hearts} hearts and enter {map_name(ev_loc)} between {start // 100:02d}:{start % 100:02d} and {end // 100:02d}:{end % 100:02d}."
            if prereqs:
                prior_names = [
                    next((item.get("name", "the previous chapter") for item in character.get("events", []) if isinstance(item, dict) and item.get("id") == pid), pid)
                    for pid in prereqs
                ]
                instructions += f" Watch {', '.join(prior_names)} first."
            if seasons:
                instructions += f" Season: {', '.join(seasons)}."
            if weathers:
                instructions += f" Weather: {', '.join(weathers)}."
        else:
            if event.get("story", {}).get("stage") != "ready":
                continue
            story = event["story"]
            previous = story.get("previous_event_id")
            prior = next((item.get("name", "the previous chapter") for item in character.get("events", []) if item.get("id") == previous), "the prerequisite chapter")
            start, end = story.get("time_start", 600), story.get("time_end", 2400)
            instructions = f"Reach at least {event.get('hearts', 0)} hearts and enter {map_name(event.get('location', location))} between {start // 100:02d}:{start % 100:02d} and {end // 100:02d}:{end % 100:02d}."
            if previous:
                instructions += f" Watch {prior} first."
            if story.get("season", "any") != "any":
                instructions += f" Season: {story['season']}."
            if story.get("weather", "any") != "any":
                instructions += f" Weather: {story['weather']}."
            relationship = story.get("relationship", "any")
            house_upgrade = story.get("min_house_upgrade", 0)
            repeat = story.get("repeat", "once")
        if relationship == "unmarried":
            instructions += " The player must not be married to this character; marriage to someone else does not exclude this scene."
        elif relationship == "dating":
            instructions += " The player must be dating this character."
        elif relationship == "married":
            instructions += " The player must be married to this character."
        if house_upgrade:
            instructions += f" The player's farmhouse must be at upgrade level {house_upgrade} or higher."
        instructions += " Watch each answer and skip once using separate test saves. Check every line, portrait, position and friendship effect."
        if repeat == "daily":
            instructions += " Install Event Repeater 6.5.8 or later. After completion, leave and re-enter on the same day without reloading: the scene should stay completed. Sleep to the next day and re-enter with its conditions satisfied: it should play again. Reload a saved game and check again, since reloading also resets this repeatable scene. Friendship effects can be earned on every replay."
        else:
            instructions += " This scene is one-time. After completion, leave and re-enter, then sleep and re-enter: it should not play again. After the game has saved that completion, reload that save and confirm it stays completed."
        concrete_id = event_game_id(event, character).replace("{{ModId}}", mod_id)
        instructions += f" Event ID: {concrete_id}."
        hot_cmds = list(build_event_hot_reload_commands(mod_id, concrete_id))
        instructions += f" SMAPI quick test: {hot_cmds[0]} / {hot_cmds[1]}."
        cases.append({
            "id": "event:" + event["id"],
            "event_id": event["id"],
            "section": "story",
            "title": "Play chapter: " + (event.get("name") or "Untitled"),
            "instructions": instructions,
            "commands": hot_cmds,
        })
    art = document.get("artwork", {})
    if art.get("sprite") or art.get("portrait"):
        from .exporting import island_visits_enabled
        note = ("Check the Default calendar and social crop, the walk in all four directions, "
                "and dialogue expressions at their intended resolution. Check each seasonal override.")
        if island_visits_enabled(character, art.get("variants")):
            note += " At an open Ginger Island resort, verify the Beach outfit, dialogue and return to everyday clothes."
        if character.get("romanceable"):
            note += f" Check kiss frame #{character.get('kiss_sprite_index', 28)} from both sides and the wedding poses."
        cases.append({"id": "artwork", "section": "artwork", "title": "Check outfits and animation", "instructions": note})
    if character.get("romanceable"):
        cases.append({"id": "marriage", "title": "Test the relationship after marriage", "instructions": "On a separate test save, test bouquet dating, proposal, wedding, spouse conversations, kiss and wedding sprite frames, spouse room, and a full married day. Check each ready married chapter after its prerequisites."})
    if world.get("characters") or world.get("companions"):
        cases.append({"id": "companions", "title": "Meet the supporting cast", "instructions": "Find each supporting character, confirm their own portrait, sprite, dialogue and route, and watch each scene that includes them. Check that their internal IDs resolve correctly."})
    for place in world.get("locations", []):
        if place.get("spouse_room"):
            instructions = "On a married test save, enter the upgraded farmhouse and inspect the supplied spouse room. Check its walls, floors, furniture, entry path and the spouse's movement at different times."
        else:
            entrance = place.get("entrance", {})
            instructions = f"Visit {map_name(place.get('internal_name', ''))}. Enter from {map_name(entrance.get('map', 'the entrance map'))} at tile {entrance.get('x', 0)}, {entrance.get('y', 0)}. Check the entry tile, walkable space, tilesheet artwork and the return exit. Leave and re-enter, then follow any NPC routes that use this map."
        cases.append({"id": "location:" + str(place.get("id", "")), "section": "home",
                      "title": "Visit " + place.get("name", "the custom location"), "instructions": instructions})
    fingerprint = content_fingerprint(document)
    records = document.get("creator", {}).get("tests", {})
    for case in cases:
        case.setdefault("section", {"load": "export", "meet": "identity", "routine": "schedule", "dialogue": "dialogue", "gifts": "gifts", "marriage": "life", "companions": "home"}.get(case["id"], "export"))
        record = records.get(case["id"], {})
        stale = bool(
            isinstance(record, dict)
            and record.get("status") in ("passed", "failed")
            and record.get("fingerprint") != fingerprint
        )
        case.update(status="untested" if stale else record.get("status", "untested"), stale=stale,
                    notes=record.get("notes", ""), previous_status=record.get("status", "untested"))
    return cases


def export_is_current(document, archive_bytes=None):
    """Whether recorded export evidence matches current content and optional bytes."""
    record = _current_record(document, "last_export")
    return bool(record) and (archive_bytes is None or isinstance(archive_bytes, bytes)
        and hashlib.sha256(archive_bytes).hexdigest() == record.get("sha256"))


def record_playtest(document, test_id, status, notes=""):
    if status not in PLAYTEST_STATUSES:
        raise PlaytestError("Choose untested, passed or failed.")
    if not isinstance(notes, str) or len(notes) > 8000 or "\x00" in notes:
        raise PlaytestError("Test notes must be text of at most 8000 characters.")
    if test_id not in {case["id"] for case in playtest_cases(document)}:
        raise PlaytestError("This playtest no longer belongs to the current project.")
    if status != "untested" and not _current_record(document, "last_install"):
        raise PlaytestError("Install the current exported revision before recording its in-game test results.")
    result = copy.deepcopy(document)
    result.setdefault("creator", {}).setdefault("tests", {})[test_id] = {
        "status": status, "notes": notes, "fingerprint": content_fingerprint(document), "recorded_at": _now()}
    return result


def record_export(document, path, archive_bytes):
    if not isinstance(archive_bytes, bytes) or not archive_bytes:
        raise PlaytestError("Record an export only after a nonempty archive was successfully written.")
    if not str(path).strip():
        raise PlaytestError("The exported archive needs a path.")
    result = copy.deepcopy(document)
    record = {"path": str(path), "fingerprint": content_fingerprint(document),
              "sha256": hashlib.sha256(archive_bytes).hexdigest(), "bytes": len(archive_bytes), "recorded_at": _now()}
    creator = result.setdefault("creator", {})
    creator["last_export"] = record
    creator.setdefault("exports", []).append(copy.deepcopy(record))
    return result


def record_install(document, path, archive_bytes=None):
    exported = _current_record(document, "last_export")
    if not exported:
        raise PlaytestError("Export the current project revision before recording its installation.")
    if not str(path).strip():
        raise PlaytestError("The installed content pack needs a destination path.")
    if archive_bytes is not None and (not isinstance(archive_bytes, bytes) or hashlib.sha256(archive_bytes).hexdigest() != exported["sha256"]):
        raise PlaytestError("The installed archive does not match the recorded export.")
    result = copy.deepcopy(document)
    record = {"path": str(path), "fingerprint": content_fingerprint(document),
              "sha256": exported["sha256"], "recorded_at": _now()}
    creator = result.setdefault("creator", {})
    creator["last_install"] = record
    creator.setdefault("installations", []).append(copy.deepcopy(record))
    return result


def _clean_console_token(value: str, label: str) -> str:
    if not isinstance(value, str):
        raise PlaytestError(f"{label} must be a nonempty string.")
    cleaned = value.strip()
    if not cleaned or any(ch in cleaned for ch in ("\r", "\n", "\x00")) or any(ch.isspace() for ch in cleaned):
        raise PlaytestError(f"{label} must be a single console token without spaces or line breaks.")
    return cleaned


def build_event_hot_reload_commands(mod_id: str, event_id: str) -> tuple[str, str]:
    """Return the exact verified 2-line SMAPI hot-reload & play command pair (MF-9).

    Returns ``("patch reload <mod_id>", "debug ebi <event_id>")``.
    """
    clean_mod = _clean_console_token(mod_id, "Mod ID")
    raw_event = event_id.replace("{{ModId}}", clean_mod) if isinstance(event_id, str) else event_id
    clean_event = _clean_console_token(raw_event, "Event ID")
    return (f"patch reload {clean_mod}", f"debug ebi {clean_event}")


def build_event_natural_trigger_commands(
    *,
    event_id: str | None = None,
    mod_id: str | None = None,
    npc_id: str | None = None,
    location: str | None = None,
    warp_x: int | None = None,
    warp_y: int | None = None,
    entry_tiles: tuple[tuple[int, int], ...] | list[tuple[int, int]] = (),
    min_hearts: int | None = None,
    friendship_points: int | None = None,
    relationship: str = "any",
    season: str | None = None,
    day: int | None = None,
    weekday: str | None = None,
    time: int | None = None,
    weather: str | None = None,
    prerequisite_event_ids: tuple[str, ...] | list[str] = (),
) -> list[str]:
    """Build verified Stardew 1.6.15 ``DebugCommands.DefaultHandlers`` setup commands.

    Emits ONLY real Stardew 1.6.15 debug handlers (``debug seenevent``,
    ``debug friendship``, ``debug dating``, ``debug marry``, ``debug season``,
    ``debug day``, ``debug time``, ``debug rain`` / ``debug greenrain`` /
    ``debug debrisweather``, and ``debug warp``). Never emits invalid
    ``debug weather`` or bare ``eventseen``.
    """
    commands: list[str] = []
    clean_mod = _clean_console_token(mod_id, "Mod ID") if mod_id else ""

    def resolve_id(raw: str, label: str) -> str:
        text = raw.replace("{{ModId}}", clean_mod) if clean_mod and isinstance(raw, str) else raw
        return _clean_console_token(text, label)

    if event_id:
        commands.append(f"debug seenevent {resolve_id(event_id, 'Event ID')} false")

    for prereq in prerequisite_event_ids or ():
        if prereq:
            commands.append(f"debug seenevent {resolve_id(prereq, 'Prerequisite event ID')} true")

    clean_npc = _clean_console_token(npc_id, "NPC ID") if npc_id else ""
    if clean_npc:
        points: int | None = None
        if friendship_points is not None:
            if type(friendship_points) is not int or friendship_points < 0:
                raise PlaytestError("Friendship points must be a non-negative integer.")
            points = friendship_points
        elif min_hearts is not None:
            if type(min_hearts) is not int or min_hearts < 0:
                raise PlaytestError("Minimum hearts must be a non-negative integer.")
            if min_hearts > 0:
                points = min_hearts * 250
        if points is not None:
            commands.append(f"debug friendship {clean_npc} {points}")

        rel = str(relationship or "any").strip().lower()
        if rel == "dating":
            commands.append(f"debug dating {clean_npc}")
        elif rel == "married":
            commands.append(f"debug marry {clean_npc}")

    if season is not None:
        clean_season = str(season).strip().lower()
        if clean_season and clean_season != "any":
            if clean_season not in _VALID_SEASONS:
                raise PlaytestError("Season must be spring, summer, fall, or winter.")
            commands.append(f"debug season {clean_season}")

    resolved_day: int | None = None
    if day is not None:
        if type(day) is not int or not 1 <= day <= 28:
            raise PlaytestError("Day must be an integer from 1 to 28.")
        resolved_day = day
    elif weekday is not None:
        key = str(weekday).strip().lower()[:3]
        if key:
            if key not in _WEEKDAY_TO_DAY:
                raise PlaytestError("Weekday must be Mon, Tue, Wed, Thu, Fri, Sat, or Sun.")
            resolved_day = _WEEKDAY_TO_DAY[key]
    if resolved_day is not None:
        commands.append(f"debug day {resolved_day}")

    if time is not None:
        if type(time) is not int or not 500 <= time <= 2600:
            raise PlaytestError("Time must be an integer between 500 and 2600.")
        commands.append(f"debug time {time}")

    if weather is not None:
        clean_weather = str(weather).strip().lower()
        if clean_weather and clean_weather not in ("any", "sunny", "sun"):
            weather_cmd = _WEATHER_DEBUG_COMMANDS.get(clean_weather)
            if weather_cmd is None:
                raise PlaytestError(f"Unsupported weather trigger {weather!r}.")
            commands.append(weather_cmd)

    if location:
        clean_loc = _clean_console_token(location, "Location")
        if warp_x is not None and warp_y is not None:
            if type(warp_x) is not int or type(warp_y) is not int:
                raise PlaytestError("Warp coordinates must be integers.")
            x, y = warp_x, warp_y
        elif entry_tiles:
            x, y = int(entry_tiles[0][0]), int(entry_tiles[0][1])
        else:
            x, y = 10, 10
        commands.append(f"debug warp {clean_loc} {x} {y}")

    return commands


def locate_smapi_latest_log(
    *,
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | Path | None = None,
) -> Path | None:
    """Auto-locate SMAPI's standard ``SMAPI-latest.txt`` error log if present."""
    plat = sys.platform if platform is None else str(platform).lower()
    environ = os.environ if env is None else env
    user_home = Path.home() if home is None else Path(home)
    if plat in ("win32", "nt"):
        appdata = environ.get("APPDATA") or environ.get("AppData")
        base = Path(appdata) if appdata else user_home / "AppData" / "Roaming"
        candidate = base / "StardewValley" / "ErrorLogs" / "SMAPI-latest.txt"
    else:
        candidate = user_home / ".config" / "StardewValley" / "ErrorLogs" / "SMAPI-latest.txt"
    try:
        return candidate if candidate.is_file() else None
    except OSError:
        return None


def _read_bounded_log_tail(path: Path, max_bytes: int) -> str:
    with path.open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        if size > max_bytes:
            stream.seek(size - max_bytes)
            chunk = stream.read(max_bytes)
            newline = chunk.find(b"\n")
            if newline >= 0:
                chunk = chunk[newline + 1:]
        else:
            stream.seek(0)
            chunk = stream.read()
    return chunk.decode("utf-8", errors="replace")


def read_latest_smapi_log_for_mod(
    mod_id: str,
    *,
    npc_id: str | None = None,
    internal_name: str | None = None,
    log_path: str | Path | None = None,
    max_bytes: int = _SMAPI_LOG_TAIL_BYTES,
    limit: int = 200,
    include_all_errors: bool = True,
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | Path | None = None,
) -> SmapiLogReport:
    """Read and filter ``SMAPI-latest.txt`` for errors and warnings relevant to ``mod_id``."""
    clean_mod = str(mod_id or "").strip()
    if not clean_mod:
        raise PlaytestError("Provide a mod ID to filter the SMAPI log.")
    if type(limit) is not int or limit < 1:
        raise PlaytestError("Log line limit must be a positive integer.")

    resolved_path: Path | None
    if log_path is not None:
        candidate = Path(log_path)
        resolved_path = candidate if candidate.is_file() else None
    else:
        resolved_path = locate_smapi_latest_log(platform=platform, env=env, home=home)

    if resolved_path is None:
        return SmapiLogReport(log_path=None, found=False, lines=(), errors=(), warnings=())

    text = _read_bounded_log_tail(resolved_path, max_bytes)

    terms = [clean_mod.casefold()]
    if npc_id and str(npc_id).strip():
        terms.append(str(npc_id).strip().casefold())
    clean_internal = str(internal_name or "").strip()
    if clean_internal:
        terms.append(f"[cp] {clean_internal}".casefold())
    name_re = (
        re.compile(rf"(?<![A-Za-z0-9]){re.escape(clean_internal)}(?![A-Za-z0-9])", re.IGNORECASE)
        if clean_internal else None
    )

    def mentions_mod(line: str) -> bool:
        folded = line.casefold()
        if any(term in folded for term in terms):
            return True
        return bool(name_re and name_re.search(line))

    matched_lines: list[str] = []
    error_lines: list[str] = []
    warning_lines: list[str] = []
    follow_kind: str | None = None  # "error" | "warn" | "info" | None

    for line in text.splitlines():
        header = _SMAPI_HEADER.match(line)
        if header is not None:
            level = header.group(1)
            is_mod = mentions_mod(line)
            if level in ("ERROR", "ALERT") and (include_all_errors or is_mod):
                matched_lines.append(line)
                error_lines.append(line)
                follow_kind = "error"
            elif level == "WARN" and is_mod:
                matched_lines.append(line)
                warning_lines.append(line)
                follow_kind = "warn"
            elif is_mod:
                matched_lines.append(line)
                follow_kind = None
            else:
                follow_kind = None
        else:
            if follow_kind == "error":
                matched_lines.append(line)
                error_lines.append(line)
            elif follow_kind == "warn":
                matched_lines.append(line)
                warning_lines.append(line)
            elif _STANDALONE_ERROR.match(line.lstrip()) and (include_all_errors or mentions_mod(line)):
                matched_lines.append(line)
                error_lines.append(line)
                follow_kind = "error"
            elif mentions_mod(line):
                matched_lines.append(line)
                follow_kind = None

    return SmapiLogReport(
        log_path=resolved_path,
        found=True,
        lines=tuple(matched_lines[-limit:]),
        errors=tuple(error_lines[-limit:]),
        warnings=tuple(warning_lines[-limit:]),
    )
