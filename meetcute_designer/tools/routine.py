"""Where they go: places, everyday v2 daily routine, and v2 conditional routines.

Both ``plan_routine`` and ``plan_conditional_routine`` write directly into v2
``character["routine"]`` (``meetcute_core.routine.RoutinePack``), validate every
stop tile via ``meetcute_core.map_geometry`` (``resolve_map_geometry`` +
``validate_coordinates``), and emit canonical ``routine:rule:<key>[:stop:<idx>]``
receipt anchors.
"""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any
import uuid

from meetcute_core.game_clock import clock_label, game_minutes, game_time
from meetcute_core.life import new_conditions
from meetcute_core.locations import LOCATIONS_BY_ID, VANILLA_LOCATIONS
from meetcute_core.map_geometry import (
    MapGeometryError,
    _find_world_location,
    check_tile,
    resolve_map_geometry,
    validate_coordinates,
)
from meetcute_core.world import exported_location_id
from meetcute_core.routine import (
    FACINGS,
    PASSIVE_FESTIVAL_BY_ID,
    PASSIVE_FESTIVAL_DEFS,
    SEASONS,
    WEEKDAYS,
    RoutinePack,
    ScheduleRule,
    ScheduleStop,
    human_rule_summary,
    new_schedule_rule,
    new_schedule_stop,
    serialize_routine,
)
from meetcute_core.routine_migration import migrate_character_to_routine, sync_legacy_schedule_fields
from meetcute_core.validation import DraftValidationError, validate_nested

from ..context import build_studio_anchor
from ..providers import ToolSpec
from ..summary import condition_captions
from . import ToolContext, ToolError, ToolOutcome


MAX_STOPS = 30
MAX_RULES = 100
DAY_END = 1560
ROUTINE_WEATHERS = ("sunny", "rainy", "snowy", "green_rain")
RELATIONSHIPS = ("unmarried", "dating", "married")
PASSIVE_FESTIVAL_IDS = tuple(item.id for item in PASSIVE_FESTIVAL_DEFS)

# Safe in-bounds walkable default tiles for vanilla Stardew Valley 1.6 maps so
# newly planned stops never land out-of-bounds on compact interiors (e.g. Saloon).
DEFAULT_TILES: dict[str, tuple[int, int]] = {
    "Town": (32, 62),
    "Beach": (28, 22),
    "Forest": (68, 20),
    "Mountain": (31, 20),
    "BusStop": (14, 18),
    "Backwoods": (24, 16),
    "Railroad": (28, 42),
    "Woods": (28, 16),
    "Desert": (26, 26),
    "Farm": (64, 15),
    "IslandSouth": (18, 22),
    "IslandWest": (76, 40),
    "IslandNorth": (36, 58),
    "IslandEast": (22, 28),
    "Saloon": (16, 18),
    "SeedShop": (10, 20),
    "ArchaeologyHouse": (14, 11),
    "Blacksmith": (6, 15),
    "ScienceHouse": (8, 20),
    "AnimalShop": (13, 16),
    "FishShop": (5, 7),
    "Hospital": (10, 15),
    "ManorHouse": (5, 8),
    "CommunityCenter": (32, 16),
    "JojaMart": (14, 22),
    "MovieTheater": (13, 12),
    "AdventureGuild": (6, 14),
    "WizardHouse": (8, 17),
    "JoshHouse": (10, 18),
    "SamHouse": (8, 18),
    "HaleyHouse": (10, 18),
    "ElliottHouse": (6, 7),
    "LeahHouse": (6, 7),
    "Trailer": (12, 7),
    "Trailer_Big": (14, 15),
    "Tent": (2, 3),
    "BathHouse_Entry": (5, 7),
    "BathHouse_Pool": (12, 24),
    "SandyHouse": (6, 7),
    "Sewer": (16, 18),
    "Mine": (18, 10),
    "FarmHouse": (6, 7),
    "Greenhouse": (10, 18),
    "Sunroom": (4, 6),
    "SebastianRoom": (5, 7),
    "HarveyRoom": (5, 8),
}
FALLBACK_TILE = (8, 8)


def _nullable_enum(choices, description: str = "") -> dict[str, Any]:
    d: dict[str, Any] = {"anyOf": [{"type": "string", "enum": list(choices)}, {"type": "null"}]}
    if description:
        d["description"] = description
    return d


def _nullable_int(description: str = "") -> dict[str, Any]:
    d: dict[str, Any] = {"type": ["integer", "null"]}
    if description:
        d["description"] = description
    return d


def _object(properties: dict[str, Any], description: str | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }
    if description:
        schema["description"] = description
    return schema


STOPS_SCHEMA = {
    "type": "array",
    "description": f"1-{MAX_STOPS} stops (empty for remove/goto_key).",
    "items": _object({
        "time": {"type": "string", "description": "9:00, 900, 2500, or '0'."},
        "location": {"type": "string", "description": "Place id or 'bed'."},
        "x": _nullable_int("Tile X or null."),
        "y": _nullable_int("Tile Y or null."),
        "facing": _nullable_enum(FACINGS),
        "activity": {"type": ["string", "null"]},
        "dialogue": {"type": ["string", "null"]},
    }),
}

ROUTINE_WHEN_SCHEMA = _object(
    {
        "season": _nullable_enum(SEASONS),
        "weather": _nullable_enum(ROUTINE_WEATHERS),
        "weekday": _nullable_enum(WEEKDAYS),
        "day": _nullable_int("1-28."),
        "min_hearts": _nullable_int("0-14."),
        "relationship": _nullable_enum(RELATIONSHIPS),
        "passive_festival": _nullable_enum(PASSIVE_FESTIVAL_IDS),
        "passive_festival_day": _nullable_int("1-3."),
        "after_event_id": {"type": ["string", "null"]},
        "after_event_hearts": _nullable_int(),
        "min_house_upgrade": _nullable_int("0-3."),
    },
    "At least one condition; null means any.",
)

PLACES_SPEC = ToolSpec(
    "list_places",
    "List the places a stop or a dialogue occasion can use: the game's locations as 'id · name · note', "
    "then the places the creator designed. Use the ids exactly as listed.",
    _object({}),
    read_only=True,
)
ROUTINE_SPEC = ToolSpec(
    "plan_routine",
    "Replace their everyday v2 routine ('spring' schedule) with timed stops in time order (6:00 AM to 2:00 AM "
    "in ten-minute steps, like 9:00 or 900; 1:00 AM is 2500; '0' for start_of_day on stop 1). Optional x/y/facing "
    "and stop dialogue; null x/y picks a verified walkable tile via map_geometry.",
    _object({"stops": STOPS_SCHEMA}),
)
CONDITIONAL_ROUTINE_SPEC = ToolSpec(
    "plan_conditional_routine",
    "Plan, rewrite or remove a v2 conditional schedule rule inside character.routine: rainy days, Green Rain, "
    "seasons, weekdays, calendar days (1-28), friendship thresholds (0-14), passive festivals (DesertFestival, "
    "TroutDerby, SquidFest, NightMarket + optional day 1-3), married days (auto-appends farmhouse bed stop), "
    "after_event_id/after_event_hearts, or farmhouse upgrade (0-3). Writes native Stardew 1.6 keys when possible "
    "(or conditional CP overrides), checks walkability via map_geometry, supports goto_key ('spring', "
    "'DesertFestival_1', 'NO_SCHEDULE'), or remove=true with stops=[] to delete.",
    _object({
        "when": ROUTINE_WHEN_SCHEMA,
        "stops": STOPS_SCHEMA,
        "goto_key": {"type": ["string", "null"], "description": "GOTO target key."},
        "name": {"type": ["string", "null"]},
        "remove": {"type": ["boolean", "null"]},
    }),
)


def _project_places(document: dict[str, Any]) -> dict[str, str]:
    world = document.get("world") if isinstance(document, dict) and isinstance(document.get("world"), dict) else {}
    rows = world.get("locations") if isinstance(world.get("locations"), list) else []
    return {
        row["internal_name"]: row.get("name") or "Untitled place"
        for row in rows
        if isinstance(row, dict) and row.get("internal_name") and not row.get("spouse_room")
    }


def _resolve_project_place(document: dict[str, Any] | None, location: str) -> dict[str, Any] | None:
    """Resolve an internal, exported, or prefixed custom world location (excluding spouse rooms)."""
    row = _find_world_location(document, location)
    if row is None or not row.get("internal_name") or row.get("spouse_room"):
        return None
    return row


def default_tile(location: str, document: dict[str, Any] | None = None) -> tuple[int, int]:
    """A safe default (x, y) tile for a location until the creator places the stop on the map."""
    if location in DEFAULT_TILES:
        return DEFAULT_TILES[location]
    row = _resolve_project_place(document, location)
    if row is not None:
        interior = row.get("interior")
        if isinstance(interior, dict):
            width = interior.get("width")
            height = interior.get("height")
            if isinstance(width, int) and isinstance(height, int) and width >= 2 and height >= 2:
                return max(1, width // 2), max(1, height // 2)
        return (6, 6)
    return FALLBACK_TILE


def known_places(document: dict[str, Any]) -> dict[str, str]:
    """Vanilla location ids plus the project's own places (internal & exported IDs), mapped to display names."""
    places = {location.id: location.name for location in LOCATIONS_BY_ID.values()}
    places.update(_project_places(document))
    world = document.get("world") if isinstance(document, dict) and isinstance(document.get("world"), dict) else {}
    character = document.get("character") if isinstance(document, dict) and isinstance(document.get("character"), dict) else None
    rows = world.get("locations") if isinstance(world.get("locations"), list) else []
    if character is not None:
        for row in rows:
            if not isinstance(row, dict) or not row.get("internal_name") or row.get("spouse_room"):
                continue
            try:
                exported = exported_location_id(row, character)
            except (KeyError, TypeError, ValueError):
                continue
            if exported:
                places[exported] = row.get("name") or "Untitled place"
    return places


def list_places(document: dict[str, Any], input: dict[str, Any], context: ToolContext) -> ToolOutcome:
    del input, context
    lines = [
        f"{location.id} · {location.name}" + (f" · {location.note}" if location.note else "")
        for location in VANILLA_LOCATIONS
    ]
    designed = _project_places(document)
    lines.append("")
    if designed:
        lines.append("Places you designed:")
        lines.extend(f"{place_id} · {name}" for place_id, name in designed.items())
    else:
        lines.append("Places you designed: none yet")
    return ToolOutcome(document, None, "\n".join(lines))


def stops_detail(count: int) -> str:
    """The receipt detail both routine tools share."""
    return f"{count} stop{'' if count == 1 else 's'} · place {'it' if count == 1 else 'them'} on the map"


def _existing_stop_dicts(existing) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in existing:
        if isinstance(item, ScheduleStop):
            rows.append({
                "location": item.location,
                "x": item.x,
                "y": item.y,
                "facing": item.facing,
            })
        elif isinstance(item, dict):
            rows.append(item)
    return rows


def _parse_stop_clock(raw_time: Any, index: int) -> tuple[str, int, int]:
    """Parse stop clock into ``(time_mode, clock_int, sort_minutes)``."""
    raw_str = str(raw_time).strip() if raw_time is not None else ""
    if raw_str == "0":
        if index > 0:
            raise ToolError(f"Stop {index + 1}: '0' (start_of_day) can only be used on the first stop.")
        return ("start_of_day", 0, 350)
    minutes = game_minutes(raw_str)
    if minutes is None:
        raise ToolError(
            f"Stop {index + 1}: enter a game time such as 9:00 or 900, "
            "in ten-minute steps from 6:00 AM to 2:00 AM."
        )
    return ("depart", int(game_time(minutes)), minutes)


def _check_stop_dialogue(dialogue: Any, index: int) -> str:
    if dialogue is None:
        return ""
    if not isinstance(dialogue, str):
        raise ToolError(f"Stop {index + 1}: dialogue must be text or null.")
    cleaned = dialogue.strip()
    if len(cleaned) > 2000 or "\x00" in cleaned:
        raise ToolError(f"Stop {index + 1}: dialogue must be valid text up to 2000 characters.")
    if "{{" in cleaned:
        raise ToolError(f"Stop {index + 1}: do not embed raw '{{{{...}}}}' tokens inside stop dialogue.")
    return cleaned


def build_v2_stops(
    document: dict[str, Any],
    stops: Any,
    *,
    existing=(),
    context: ToolContext = ToolContext(),
) -> tuple[tuple[ScheduleStop, ...], list[str], int | None]:
    """Validate and build v2 ``ScheduleStop`` tuples with live ``map_geometry`` walkability checks.

    Returns ``(stops_tuple, advisory_warnings, first_warning_stop_index)``.
    """
    if not isinstance(stops, list) or not 1 <= len(stops) <= MAX_STOPS:
        raise ToolError(f"Give between 1 and {MAX_STOPS} stops.")
    character = document["character"]
    places = known_places(document)
    existing_rows = _existing_stop_dicts(existing)

    built: list[ScheduleStop] = []
    warnings: list[str] = []
    first_warn_idx: int | None = None
    previous_minutes: int | None = None

    for index, stop in enumerate(stops):
        if not isinstance(stop, dict):
            raise ToolError(f"Stop {index + 1} must be an object with time, location and activity.")

        time_mode, clock_int, sort_minutes = _parse_stop_clock(stop.get("time", ""), index)
        if previous_minutes is not None and sort_minutes <= previous_minutes:
            raise ToolError("Stops must be in time order.")
        previous_minutes = sort_minutes

        raw_location = stop.get("location")
        if not isinstance(raw_location, str) or not raw_location.strip():
            raise ToolError(f"Stop {index + 1}: choose a place id from list_places (or 'bed').")
        location = raw_location.strip()
        is_bed = location.casefold() == "bed"

        activity = stop.get("activity")
        if activity is not None and not isinstance(activity, str):
            raise ToolError(f"Stop {index + 1}: activity must be text or null.")
        activity_text = activity.strip() if isinstance(activity, str) else ""
        if len(activity_text) > 300 or "\x00" in activity_text:
            raise ToolError(f"Stop {index + 1}: activity must be at most 300 characters.")

        dialogue_text = _check_stop_dialogue(stop.get("dialogue"), index)

        if is_bed:
            built.append(
                new_schedule_stop(
                    id=str(uuid.uuid4()),
                    time_mode=time_mode,
                    time=clock_int,
                    stop_kind="bed",
                    location="bed",
                    x=0,
                    y=0,
                    facing="down",
                    dialogue_text=dialogue_text,
                    note=activity_text,
                )
            )
            continue

        matched_place = _resolve_project_place(document, location)
        if location not in places and matched_place is None:
            raise ToolError(f"Unknown place '{location}'. Use list_places to see the places you can choose.")

        raw_x = stop.get("x")
        raw_y = stop.get("y")
        if (raw_x is None) != (raw_y is None):
            raise ToolError(f"Stop {index + 1}: provide both x and y, or pass null for both.")

        raw_facing = stop.get("facing")
        if raw_facing is not None and (not isinstance(raw_facing, str) or raw_facing not in FACINGS):
            raise ToolError(f"Stop {index + 1}: facing must be one of {', '.join(FACINGS)}.")

        try:
            geom = resolve_map_geometry(
                location,
                document=document,
                project_file=context.project_file,
                game_root=context.game_root,
            )
        except MapGeometryError:
            geom = None

        explicit_coords = raw_x is not None and raw_y is not None
        if explicit_coords:
            if type(raw_x) is not int or type(raw_y) is not int or not (0 <= raw_x <= 4095 and 0 <= raw_y <= 4095):
                raise ToolError(f"Stop {index + 1}: x and y must be whole numbers from 0 to 4095.")
            x, y = raw_x, raw_y
            facing = raw_facing or "down"
            if geom is not None:
                stop_warnings = validate_coordinates(
                    geom,
                    actors=[
                        SimpleNamespace(
                            actor_id=f"stop #{index + 1} ({location} @{clock_int})",
                            x=x,
                            y=y,
                            offstage=False,
                            swimming=False,
                        )
                    ],
                )
                if stop_warnings:
                    if first_warn_idx is None:
                        first_warn_idx = index
                    warnings.extend(stop_warnings)
        else:
            default_x, default_y = default_tile(location, document)
            match = next((row for row in existing_rows if row.get("location") == location), None)
            home_map = str(character.get("home_map") or "")
            home_matches = location == home_map or (
                matched_place is not None
                and bool(home_map)
                and _resolve_project_place(document, home_map) is matched_place
            )
            if match is not None:
                x = int(match.get("x", default_x))
                y = int(match.get("y", default_y))
                facing = raw_facing or str(match.get("facing", "down") or "down")
            elif home_matches:
                x = int(character.get("home_x", default_x))
                y = int(character.get("home_y", default_y))
                facing = raw_facing or "down"
            else:
                x, y = default_x, default_y
                facing = raw_facing or "down"
            if facing not in FACINGS:
                facing = "down"
            if geom is not None:
                tile_res = check_tile(geom, x, y, search_radius=12)
                if not tile_res.walkable:
                    snapped = tile_res.nearest_walkable or geom.default_tile
                    x, y = snapped[0], snapped[1]

        built.append(
            new_schedule_stop(
                id=str(uuid.uuid4()),
                time_mode=time_mode,
                time=clock_int,
                stop_kind="location",
                location=location,
                x=x,
                y=y,
                facing=facing,  # type: ignore[arg-type]
                dialogue_text=dialogue_text,
                note=activity_text,
            )
        )

    return tuple(built), warnings, first_warn_idx


def build_stops(document: dict[str, Any], stops: Any, existing=()) -> list[dict[str, Any]]:
    """Legacy schedule stop builder kept for callers expecting validated legacy stop dicts."""
    v2_stops, _, _ = build_v2_stops(document, stops, existing=existing)
    records = [
        {
            "id": st.id,
            "time": str(600 if st.time_mode == "start_of_day" or st.time == 0 else st.time),
            "location": st.location,
            "x": st.x,
            "y": st.y,
            "facing": st.facing,
            "activity": st.note,
        }
        for st in v2_stops
    ]
    try:
        return validate_nested("schedule", records)
    except DraftValidationError as exc:
        raise ToolError("; ".join(exc.errors.values())) from None


def plan_routine(document: dict[str, Any], input: dict[str, Any], context: ToolContext) -> ToolOutcome:
    character = document["character"]
    pack = migrate_character_to_routine(character)
    spring_rule = pack.rule_by_key("spring")

    existing_pool: list[Any] = []
    if spring_rule is not None:
        existing_pool.extend(spring_rule.stops)
    if isinstance(character.get("schedule"), list):
        existing_pool.extend(character["schedule"])

    v2_stops, warnings, first_warn_idx = build_v2_stops(
        document,
        input.get("stops"),
        existing=existing_pool,
        context=context,
    )

    if spring_rule is not None:
        updated_rules = tuple(
            replace(r, stops=v2_stops, enabled=True, goto_target="") if r.id == spring_rule.id else r
            for r in pack.rules
        )
    else:
        new_spring = new_schedule_rule("season", name="Spring everyday", season="spring", stops=v2_stops)
        updated_rules = (new_spring, *pack.rules)

    updated_pack = replace(pack, rules=updated_rules)
    synced = sync_legacy_schedule_fields(character, updated_pack)
    character["routine"] = synced["routine"]
    character["schedule"] = synced["schedule"]

    detail = stops_detail(len(v2_stops))
    anchor = (
        build_studio_anchor("routine", "rule", "spring", "stop", first_warn_idx)
        if first_warn_idx is not None
        else build_studio_anchor("routine", "rule", "spring")
    )
    receipt = {
        "section": "schedule",
        "title": "Updated Daily routine",
        "detail": detail,
        "anchor": anchor,
    }
    message = (
        f"Done. {detail}. Stops stand on a walkable tile until the creator adjusts them on the map "
        "in Daily routine."
    )
    if warnings:
        message += "\n" + "\n".join(warnings)
    return ToolOutcome(document, receipt, message)


def _rows(value: Any) -> list[dict[str, Any]]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _event_stage_and_repeat(event: dict[str, Any]) -> tuple[str, str]:
    if event.get("schema_version") == 2:
        status = str(event.get("status") or "draft")
        tr = event.get("trigger") if isinstance(event.get("trigger"), dict) else {}
        repeat = str(tr.get("repeat") or "once")
        return status, repeat
    story = event.get("story") if isinstance(event.get("story"), dict) else {}
    return str(story.get("stage") or "draft"), str(story.get("repeat") or "once")


def _parse_routine_when(
    when: Any,
    character: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Validate conditional routine ``when`` fields and resolve any required heart event."""
    allowed = set(ROUTINE_WHEN_SCHEMA["properties"])
    raw = {} if when is None else when
    if not isinstance(raw, dict):
        raise ToolError("'when' must be an object or null.")
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise ToolError("Unknown conditions: " + ", ".join(unknown) + ".")

    parsed: dict[str, Any] = {
        "season": "any",
        "weather": "any",
        "weekday": "any",
        "day": 0,
        "min_hearts": 0,
        "relationship": "any",
        "passive_festival": "",
        "passive_festival_day": 0,
        "after_event_id": "",
        "min_house_upgrade": 0,
    }

    for key, choices in (
        ("season", SEASONS),
        ("weather", ROUTINE_WEATHERS),
        ("weekday", WEEKDAYS),
        ("relationship", RELATIONSHIPS),
    ):
        val = raw.get(key)
        if val is None:
            continue
        if not isinstance(val, str) or val not in choices:
            raise ToolError(f"Choose {key} from " + ", ".join(choices) + ".")
        parsed[key] = val

    day = raw.get("day")
    if day is not None:
        if type(day) is not int or not 1 <= day <= 28:
            raise ToolError("Give day as a whole number from 1 to 28.")
        parsed["day"] = day

    for key, limit in (("min_hearts", 14), ("min_house_upgrade", 3)):
        val = raw.get(key)
        if val is None:
            continue
        if type(val) is not int or not 0 <= val <= limit:
            raise ToolError(f"Give {key} as a whole number from 0 to {limit}.")
        parsed[key] = val

    pf = raw.get("passive_festival")
    pf_day = raw.get("passive_festival_day")
    if pf is not None:
        if not isinstance(pf, str) or pf not in PASSIVE_FESTIVAL_BY_ID:
            raise ToolError("Choose passive_festival from " + ", ".join(PASSIVE_FESTIVAL_IDS) + ".")
        parsed["passive_festival"] = pf
        if pf_day is not None:
            fdef = PASSIVE_FESTIVAL_BY_ID[pf]
            if type(pf_day) is not int or not 1 <= pf_day <= fdef.num_days:
                raise ToolError(f"Give passive_festival_day from 1 to {fdef.num_days} for {fdef.name}.")
            parsed["passive_festival_day"] = pf_day
    elif pf_day is not None:
        raise ToolError("passive_festival_day requires passive_festival to be set.")

    events = _rows(character.get("events"))
    matched_event: dict[str, Any] | None = None
    after_event_id = raw.get("after_event_id")
    after_event_hearts = raw.get("after_event_hearts")
    if after_event_id is not None:
        if not isinstance(after_event_id, str) or not after_event_id.strip():
            raise ToolError("Give after_event_id as a nonempty event ID string.")
        target_id = after_event_id.strip()
        matched_event = next((row for row in events if row.get("id") == target_id), None)
        if matched_event is None:
            raise ToolError(f"There is no heart event with id '{target_id}'. Create it first with manage_heart_event.")
        if after_event_hearts is not None:
            if type(after_event_hearts) is not int:
                raise ToolError("Give after_event_hearts as a whole number.")
            if matched_event.get("hearts") != after_event_hearts:
                raise ToolError(
                    f"after_event_id '{target_id}' is at {matched_event.get('hearts')} hearts, "
                    f"which conflicts with after_event_hearts={after_event_hearts}."
                )
        parsed["after_event_id"] = matched_event["id"]
    elif after_event_hearts is not None:
        if type(after_event_hearts) is not int:
            raise ToolError("Give after_event_hearts as a whole number.")
        matches = [row for row in events if row.get("hearts") == after_event_hearts and isinstance(row.get("id"), str)]
        if not matches:
            raise ToolError(f"There is no heart event at {after_event_hearts} hearts. Create it first with manage_heart_event.")
        if len(matches) > 1:
            listing = ", ".join(f"{row['id']} ({row.get('name') or 'Untitled'})" for row in matches)
            raise ToolError(
                f"Multiple {after_event_hearts}-heart events exist ({listing}). Pass after_event_id instead of after_event_hearts."
            )
        matched_event = matches[0]
        parsed["after_event_id"] = matched_event["id"]

    if matched_event is not None:
        _, repeat = _event_stage_and_repeat(matched_event)
        if repeat != "once":
            raise ToolError("Only a one-time heart event can be waited for by a conditional routine.")

    is_empty = (
        parsed["season"] == "any"
        and parsed["weather"] == "any"
        and parsed["weekday"] == "any"
        and parsed["day"] == 0
        and parsed["min_hearts"] == 0
        and parsed["relationship"] == "any"
        and not parsed["passive_festival"]
        and not parsed["after_event_id"]
        and parsed["min_house_upgrade"] == 0
    )
    if is_empty:
        raise ToolError("Give at least one condition; the everyday routine belongs in plan_routine.")

    if parsed["relationship"] in ("married", "dating") and not character.get("romanceable", True):
        raise ToolError("Enable romance on this character before planning a dating or married routine.")

    return parsed, matched_event


def _cp_cond_key(cp_conditions: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    merged = {**new_conditions(), **cp_conditions}
    return tuple(sorted((str(k), str(v)) for k, v in merged.items() if v not in ("any", "", 0, None)))


def _build_rule_template(
    parsed: dict[str, Any],
    *,
    events: list[dict[str, Any]],
    explicit_name: str,
) -> ScheduleRule:
    """Map validated ``when`` conditions to the highest-fidelity native Stardew 1.6 ``ScheduleRule``."""
    season = parsed["season"]
    weather = parsed["weather"]
    weekday = parsed["weekday"]
    day = parsed["day"]
    hearts = parsed["min_hearts"]
    rel = parsed["relationship"]
    pf = parsed["passive_festival"]
    pf_day = parsed["passive_festival_day"]
    after_ev = parsed["after_event_id"]
    house = parsed["min_house_upgrade"]

    has_cp_only = bool(after_ev or house or rel in ("dating", "unmarried") or weather in ("sunny", "snowy"))

    if pf and not has_cp_only and season == "any" and weather == "any" and weekday == "any" and day == 0 and hearts == 0:
        kind = "marriage_passive_festival" if rel == "married" else "passive_festival"
        return new_schedule_rule(
            kind,  # type: ignore[arg-type]
            name=explicit_name,
            passive_festival_id=pf,
            passive_festival_day=pf_day,
            married=(rel == "married"),
        )

    if weather == "green_rain" and not has_cp_only and season == "any" and weekday == "any" and day == 0 and hearts == 0 and rel == "any" and not pf:
        return new_schedule_rule("green_rain_y1", name=explicit_name)

    if weather == "rainy" and not has_cp_only and season == "any" and weekday == "any" and day == 0 and hearts == 0 and rel == "any" and not pf:
        return new_schedule_rule("rain", name=explicit_name)

    if rel == "married" and not has_cp_only and weather == "any" and hearts == 0 and not pf:
        if season != "any" and day > 0 and weekday == "any":
            return new_schedule_rule(
                "marriage_season_day",
                name=explicit_name,
                season=season,
                day=day,
                married=True,
            )
        if weekday != "any" and season == "any" and day == 0:
            return new_schedule_rule(
                "marriage_weekday",
                name=explicit_name,
                weekday=weekday,
                married=True,
            )

    if not has_cp_only and weather == "any" and rel == "any" and not pf:
        if season != "any" and day > 0 and weekday == "any" and hearts == 0:
            return new_schedule_rule("season_day", name=explicit_name, season=season, day=day)
        if day > 0 and hearts > 0 and season == "any" and weekday == "any":
            return new_schedule_rule("day_hearts", name=explicit_name, day=day, hearts=hearts)
        if day > 0 and season == "any" and weekday == "any" and hearts == 0:
            return new_schedule_rule("day_of_month", name=explicit_name, day=day)
        if season != "any" and weekday != "any" and hearts > 0 and day == 0:
            return new_schedule_rule("season_weekday_hearts", name=explicit_name, season=season, weekday=weekday, hearts=hearts)
        if season != "any" and weekday != "any" and day == 0 and hearts == 0:
            return new_schedule_rule("season_weekday", name=explicit_name, season=season, weekday=weekday)
        if weekday != "any" and hearts > 0 and season == "any" and day == 0:
            return new_schedule_rule("weekday_hearts", name=explicit_name, weekday=weekday, hearts=hearts)
        if weekday != "any" and season == "any" and day == 0 and hearts == 0:
            return new_schedule_rule("weekday", name=explicit_name, weekday=weekday)
        if season != "any" and weekday == "any" and day == 0 and hearts == 0:
            return new_schedule_rule("season", name=explicit_name, season=season)

    # Fallback: full Content Patcher `When` conditional_cp rule inside RoutinePack!
    cp_conds: dict[str, Any] = {}
    for k in ("season", "weather", "weekday", "min_hearts", "relationship", "after_event_id", "min_house_upgrade"):
        val = parsed[k]
        if val not in ("any", "", 0, None):
            cp_conds[k] = val
    if day > 0:
        cp_conds["Day"] = str(day)
    if pf:
        fdef = PASSIVE_FESTIVAL_BY_ID[pf]
        cp_conds["Season"] = fdef.season
        if pf_day > 0:
            cp_conds["Day"] = str(fdef.start_day + pf_day - 1)
        else:
            cp_conds["Day"] = ", ".join(str(d) for d in range(fdef.start_day, fdef.end_day + 1))

    if explicit_name:
        label = explicit_name
    else:
        parts = condition_captions(cp_conds, events)
        label = ("Routine · " + ", ".join(parts))[:120] if parts else "Conditional routine"

    return new_schedule_rule(
        "conditional_cp",
        name=label,
        married=(rel == "married"),
        cp_conditions=cp_conds,
    )


def _find_matching_rule_index(pack: RoutinePack, template: ScheduleRule) -> int | None:
    if template.trigger_kind == "conditional_cp":
        target_key = _cp_cond_key(template.cp_conditions)
        for idx, rule in enumerate(pack.rules):
            if rule.trigger_kind == "conditional_cp" and _cp_cond_key(rule.cp_conditions) == target_key:
                return idx
        return None
    target_sched_key = template.resolved_schedule_key().casefold()
    for idx, rule in enumerate(pack.rules):
        if rule.trigger_kind != "conditional_cp" and rule.resolved_schedule_key().casefold() == target_sched_key:
            return idx
    return None


def _married_bed_stop(stops: tuple[ScheduleStop, ...]) -> ScheduleStop | None:
    if not stops:
        return None
    last = stops[-1]
    if last.stop_kind == "bed" or last.location.casefold() == "bed":
        return None
    last_mins = 360 if last.time_mode == "start_of_day" or last.time == 0 else game_minutes(str(last.time))
    if last_mins is None or last_mins >= DAY_END:
        return None
    bed_clock = int(game_time(max(1320, min(DAY_END, last_mins + 60))))
    return new_schedule_stop(
        id=str(uuid.uuid4()),
        time_mode="depart",
        time=bed_clock,
        stop_kind="bed",
        location="bed",
        x=0,
        y=0,
        facing="down",
        note="Return to the spouse's home",
    )


def plan_conditional_routine(document: dict[str, Any], input: dict[str, Any], context: ToolContext) -> ToolOutcome:
    character = document["character"]
    events = _rows(character.get("events"))
    parsed_when, matched_event = _parse_routine_when(input.get("when"), character)

    raw_name = input.get("name")
    if raw_name is not None and (not isinstance(raw_name, str) or len(raw_name.strip()) > 120 or "\x00" in raw_name):
        raise ToolError("Rule name must be valid text up to 120 characters.")
    explicit_name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else ""

    pack = migrate_character_to_routine(character)
    template = _build_rule_template(parsed_when, events=events, explicit_name=explicit_name)
    match_idx = _find_matching_rule_index(pack, template)

    if input.get("remove") is True:
        if match_idx is None:
            raise ToolError("No matching conditional routine exists to remove.")
        removed_rule = pack.rules[match_idx]
        updated_rules = pack.rules[:match_idx] + pack.rules[match_idx + 1:]
        updated_pack = replace(pack, rules=updated_rules)
        character["routine"] = serialize_routine(updated_pack)
        detail = f"Removed {removed_rule.name or human_rule_summary(removed_rule)}"
        receipt = {
            "section": "schedule",
            "title": "Updated Daily routine",
            "detail": detail,
            "anchor": build_studio_anchor("routine", "daily"),
        }
        return ToolOutcome(document, receipt, f"Done. {detail}.")

    raw_goto = input.get("goto_key")
    goto_key = ""
    if raw_goto is not None:
        if not isinstance(raw_goto, str) or any(ch.isspace() or ch == "/" for ch in raw_goto.strip()):
            raise ToolError("goto_key must be a single schedule key token without spaces or '/'.")
        goto_key = raw_goto.strip()

    existing_rule = pack.rules[match_idx] if match_idx is not None else None
    v2_stops: tuple[ScheduleStop, ...] = ()
    warnings: list[str] = []
    first_warn_idx: int | None = None
    home_bed: ScheduleStop | None = None

    raw_stops = input.get("stops")
    if goto_key and (not raw_stops):
        v2_stops = ()
    else:
        existing_pool: list[Any] = []
        if existing_rule is not None:
            existing_pool.extend(existing_rule.stops)
        if isinstance(character.get("schedule"), list):
            existing_pool.extend(character["schedule"])
        for rule in pack.rules:
            if rule is not existing_rule:
                existing_pool.extend(rule.stops)

        v2_stops, warnings, first_warn_idx = build_v2_stops(
            document,
            raw_stops,
            existing=existing_pool,
            context=context,
        )
        if parsed_when["relationship"] == "married":
            home_bed = _married_bed_stop(v2_stops)
            if home_bed is not None:
                v2_stops = (*v2_stops, home_bed)

    waiting_draft = False
    event_tag = ""
    if matched_event is not None:
        ev_stage, _ = _event_stage_and_repeat(matched_event)
        if ev_stage != "ready":
            waiting_draft = True
            hearts_val = matched_event.get("hearts")
            event_tag = f"{hearts_val}-heart" if type(hearts_val) is int else f"'{matched_event.get('name') or 'special'}'"

    final_rule = replace(
        template,
        id=existing_rule.id if existing_rule is not None else template.id,
        enabled=not waiting_draft,
        goto_target=goto_key,
        stops=v2_stops,
    )

    if match_idx is not None:
        updated_rules = tuple(final_rule if idx == match_idx else r for idx, r in enumerate(pack.rules))
    else:
        if len(pack.rules) >= MAX_RULES:
            raise ToolError(f"This character already has {MAX_RULES} routine rules; remove some first.")
        updated_rules = (*pack.rules, final_rule)

    updated_pack = replace(pack, rules=updated_rules)
    character["routine"] = serialize_routine(updated_pack)
    if final_rule.resolved_schedule_key().casefold() == "spring":
        character["schedule"] = sync_legacy_schedule_fields(character, updated_pack)["schedule"]

    rule_anchor_id = final_rule.resolved_schedule_key() or final_rule.id
    anchor = (
        build_studio_anchor("routine", "rule", rule_anchor_id, "stop", first_warn_idx)
        if first_warn_idx is not None
        else build_studio_anchor("routine", "rule", rule_anchor_id)
    )
    if goto_key and not v2_stops:
        detail = f"GOTO {goto_key}"
    else:
        detail = stops_detail(len(v2_stops))
    if waiting_draft:
        detail += " · draft until its event is ready"

    rule_label = final_rule.name or human_rule_summary(final_rule)
    sched_key = final_rule.resolved_schedule_key()
    key_note = f" [{sched_key}]" if sched_key else ""
    message = (
        f"Done. {detail}. Saved '{rule_label}'{key_note} in Daily routine v2."
    )
    if match_idx is not None:
        message += " It replaced the existing rule with the same conditions."
    if home_bed is not None:
        bed_mins = game_minutes(str(home_bed.time))
        message += f" It ends with the game's return to the farmhouse at {clock_label(bed_mins)}."
    elif parsed_when["relationship"] == "married" and v2_stops and v2_stops[-1].stop_kind != "bed":
        message += (
            " It does not finish at home: the last stop is already at 2:00 AM, so move it earlier "
            "if they should sleep at the farmhouse."
        )
    if waiting_draft:
        message += (
            f" It is a draft until the creator marks the {event_tag} event ready and enables the rule in Daily routine."
        )
    if warnings:
        message += "\n" + "\n".join(warnings)

    receipt = {
        "section": "schedule",
        "title": "Updated Daily routine",
        "detail": detail,
        "anchor": anchor,
    }
    return ToolOutcome(document, receipt, message)


TOOLS = (
    (PLACES_SPEC, list_places),
    (ROUTINE_SPEC, plan_routine),
    (CONDITIONAL_ROUTINE_SPEC, plan_conditional_routine),
)
