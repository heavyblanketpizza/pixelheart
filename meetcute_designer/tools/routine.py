"""Where they go: places the character can use, and their daily routine.

``build_stops`` and ``stops_detail`` are shared with the conditional-routine tool in ``life.py``, so both
routines are validated the same way and read the same in receipts.
"""
from __future__ import annotations

import uuid

from meetcute_core.game_clock import game_minutes, game_time
from meetcute_core.locations import LOCATIONS_BY_ID, VANILLA_LOCATIONS
from meetcute_core.validation import DraftValidationError, validate_nested

from ..providers import ToolSpec
from . import ToolError, ToolOutcome


MAX_STOPS = 30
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
STOPS_SCHEMA = {
    "type": "array",
    "description": f"1 to {MAX_STOPS} stops.",
    "items": {
        "type": "object",
        "properties": {
            "time": {"type": "string", "description": "When they arrive, such as 9:00 or 900."},
            "location": {"type": "string", "description": "A place id from list_places."},
            "activity": {"type": ["string", "null"], "description": "What they do there, in a few words."},
        },
        "required": ["time", "location", "activity"],
        "additionalProperties": False,
    },
}
PLACES_SPEC = ToolSpec(
    "list_places",
    "List the places a stop or a dialogue occasion can use: the game's locations as 'id · name · note', "
    "then the places the creator designed. Use the ids exactly as listed.",
    {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    read_only=True,
)
ROUTINE_SPEC = ToolSpec(
    "plan_routine",
    "Replace their everyday routine with timed stops, in time order. Times run from 6:00 AM to 2:00 AM "
    "in ten-minute steps, written like 9:00 or 900 (1:00 AM is 2500). Use place ids from list_places. "
    "The creator places each stop on the map afterwards.",
    {"type": "object", "properties": {"stops": STOPS_SCHEMA}, "required": ["stops"], "additionalProperties": False},
)


def _project_places(document):
    world = document.get("world") if isinstance(document, dict) and isinstance(document.get("world"), dict) else {}
    rows = world.get("locations") if isinstance(world.get("locations"), list) else []
    return {row["internal_name"]: row.get("name") or "Untitled place" for row in rows
            if isinstance(row, dict) and row.get("internal_name") and not row.get("spouse_room")}


def default_tile(location: str, document: dict | None = None) -> tuple[int, int]:
    """A safe default (x, y) tile for a location until the creator places the stop on the map."""
    if location in DEFAULT_TILES:
        return DEFAULT_TILES[location]
    if isinstance(document, dict) and isinstance(document.get("world"), dict):
        for row in document["world"].get("locations") or []:
            if isinstance(row, dict) and row.get("internal_name") == location:
                interior = row.get("interior")
                if isinstance(interior, dict):
                    width = interior.get("width")
                    height = interior.get("height")
                    if isinstance(width, int) and isinstance(height, int) and width >= 2 and height >= 2:
                        return max(1, width // 2), max(1, height // 2)
                return (6, 6)
    return FALLBACK_TILE


def known_places(document) -> dict[str, str]:
    """Vanilla location ids plus the project's own places, mapped to display names."""
    places = {location.id: location.name for location in LOCATIONS_BY_ID.values()}
    places.update(_project_places(document))
    return places


def list_places(document, input, context):
    lines = [f"{location.id} · {location.name}" + (f" · {location.note}" if location.note else "")
             for location in VANILLA_LOCATIONS]
    designed = _project_places(document)
    lines.append("")
    if designed:
        lines.append("Places you designed:")
        lines.extend(f"{place_id} · {name}" for place_id, name in designed.items())
    else:
        lines.append("Places you designed: none yet")
    return ToolOutcome(document, None, "\n".join(lines))


def build_stops(document, stops, existing=()) -> list[dict]:
    """The model's stops as validated schedule records, or a ToolError it can act on.

    Each stop borrows its tile from an ``existing`` stop at the same place when there is one, else the home
    tile when the place is the character's home map, else a safe per-location default; the creator places them
    on the map afterwards.
    """
    if not isinstance(stops, list) or not 1 <= len(stops) <= MAX_STOPS:
        raise ToolError(f"Give between 1 and {MAX_STOPS} stops.")
    character = document["character"]
    places = known_places(document)
    existing = [row for row in existing if isinstance(row, dict)]
    records, previous = [], None
    for index, stop in enumerate(stops):
        if not isinstance(stop, dict):
            raise ToolError(f"Stop {index + 1} must be an object with time, location and activity.")
        minutes = game_minutes(stop.get("time", ""))
        if minutes is None:
            raise ToolError(f"Stop {index + 1}: enter a game time such as 9:00 or 900, "
                            "in ten-minute steps from 6:00 AM to 2:00 AM.")
        if previous is not None and minutes <= previous:
            raise ToolError("Stops must be in time order.")
        previous = minutes
        location = stop.get("location")
        if location not in places:
            raise ToolError(f"Unknown place '{location}'. Use list_places to see the places you can choose.")
        activity = stop.get("activity")
        activity = activity.strip() if isinstance(activity, str) else ""
        default_x, default_y = default_tile(location, document)
        match = next((row for row in existing if row.get("location") == location), None)
        if match is not None:
            x, y, facing = match.get("x", default_x), match.get("y", default_y), match.get("facing", "down")
        elif location == character.get("home_map"):
            x, y, facing = character.get("home_x", default_x), character.get("home_y", default_y), "down"
        else:
            x, y, facing = default_x, default_y, "down"
        records.append({"id": str(uuid.uuid4()), "time": game_time(minutes), "location": location,
                        "x": x, "y": y, "facing": facing, "activity": activity})
    try:
        return validate_nested("schedule", records)
    except DraftValidationError as exc:
        raise ToolError("; ".join(exc.errors.values())) from None


def stops_detail(count) -> str:
    """The receipt detail both routine tools share."""
    return f"{count} stop{'' if count == 1 else 's'} · place {'it' if count == 1 else 'them'} on the map"


def plan_routine(document, input, context):
    from dataclasses import replace as _dc_replace
    from meetcute_core.routine import is_v2_routine, new_schedule_rule, new_schedule_stop, parse_routine, serialize_routine

    character = document["character"]
    schedule = character.get("schedule")
    built = build_stops(document, input.get("stops"), schedule if isinstance(schedule, list) else ())
    character["schedule"] = built

    if is_v2_routine(character.get("routine")):
        pack = parse_routine(character["routine"])
        v2_stops = tuple(
            new_schedule_stop(
                id=row["id"],
                time_mode="depart",
                time=int(row["time"]),
                stop_kind="bed" if str(row["location"]).casefold() == "bed" else "location",
                location=row["location"],
                x=int(row["x"]),
                y=int(row["y"]),
                facing=row["facing"],
                note=row.get("activity", ""),
            )
            for row in built
        )
        spring_rule = pack.rule_by_key("spring")
        if spring_rule is not None:
            new_rules = tuple(
                _dc_replace(r, stops=v2_stops) if r.id == spring_rule.id else r
                for r in pack.rules
            )
        else:
            new_rules = (new_schedule_rule("season", name="Spring everyday", season="spring", stops=v2_stops), *pack.rules)
        character["routine"] = serialize_routine(_dc_replace(pack, rules=new_rules))

    detail = stops_detail(len(character["schedule"]))
    receipt = {"section": "schedule", "title": "Updated Daily routine", "detail": detail}
    message = (f"Done. {detail}. Stops stand on a default tile until the creator places them on the map "
               "in Daily routine.")
    return ToolOutcome(document, receipt, message)


TOOLS = ((PLACES_SPEC, list_places), (ROUTINE_SPEC, plan_routine))
