"""Lossless migration between legacy schedule/life.routines and Daily Routine v2."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any
import uuid

from .game_clock import game_minutes
from .life import new_conditions
from .routine import (
    FACINGS,
    INT_TO_FACING,
    RoutinePack,
    RoutineValidationError,
    SEASONS,
    ScheduleRule,
    ScheduleStop,
    WEEKDAYS,
    is_v2_routine,
    new_routine_pack,
    new_schedule_rule,
    new_schedule_stop,
    parse_routine,
    serialize_routine,
)


def _coerce_clock(raw: Any, fallback: int = 610) -> int:
    if isinstance(raw, int):
        if raw == 0:
            return 610
        h, m = divmod(max(600, min(2600, raw)), 100)
        total = max(360, min(1560, h * 60 + min(50, (m // 10) * 10)))
        nh, nm = divmod(total, 60)
        return nh * 100 + nm
    mins = game_minutes(str(raw or ""))
    if mins is None:
        return fallback
    nh, nm = divmod(max(360, min(1560, mins)), 60)
    return nh * 100 + nm


def _coerce_facing(raw: Any) -> str:
    if isinstance(raw, int) and raw in INT_TO_FACING:
        return INT_TO_FACING[raw]
    s = str(raw or "down").strip().lower()
    if s in FACINGS:
        return s
    if s.isdigit() and int(s) in INT_TO_FACING:
        return INT_TO_FACING[int(s)]
    return "down"


def _legacy_stops_to_v2(rows: Any) -> tuple[ScheduleStop, ...]:
    if not isinstance(rows, list):
        return ()
    out: list[ScheduleStop] = []
    for idx, row in enumerate(rows):
        if not isinstance(row, Mapping):
            continue
        loc = str(row.get("location") or "Town").strip()
        is_bed = loc.casefold() == "bed"
        tval = _coerce_clock(row.get("time"), fallback=min(2500, 610 + idx * 100))
        x = int(row.get("x", 0) or 0) if not is_bed else 0
        y = int(row.get("y", 0) or 0) if not is_bed else 0
        facing = _coerce_facing(row.get("facing", "down"))
        note = str(row.get("activity") or row.get("note") or "")
        out.append(new_schedule_stop(
            id=str(row.get("id") or uuid.uuid4()),
            time_mode="depart",
            time=tval,
            stop_kind="bed" if is_bed else "location",
            location="bed" if is_bed else (loc or "Town"),
            x=max(0, min(4095, x)),
            y=max(0, min(4095, y)),
            facing=facing,  # type: ignore[arg-type]
            note=note,
        ))
    return tuple(out)


def _migrate_legacy_conditional_rule(rec: Mapping[str, Any]) -> ScheduleRule | None:
    stops = _legacy_stops_to_v2(rec.get("stops"))
    if not stops:
        return None
    conds = {**new_conditions(), **(rec.get("conditions") if isinstance(rec.get("conditions"), Mapping) else {})}
    name = str(rec.get("name") or "").strip()
    rid = str(rec.get("id") or uuid.uuid4())

    season = str(conds.get("season", "any") or "any").lower()
    weather = str(conds.get("weather", "any") or "any").lower()
    weekday = str(conds.get("weekday", "any") or "any")
    rel = str(conds.get("relationship", "any") or "any").lower()
    hearts = int(conds.get("min_hearts", 0) or 0)
    upgrade = int(conds.get("min_house_upgrade", 0) or 0)
    after_ev = str(conds.get("after_event_id") or "").strip()

    # Map clean native Stardew 1.6 rules whenever exact, else conditional_cp
    no_extra = upgrade == 0 and not after_ev
    if no_extra and rel in ("any", "unmarried") and hearts == 0:
        if weather == "rainy" and season == "any" and weekday == "any":
            return new_schedule_rule("rain", id=rid, name=name or "Rainy day", stops=stops)
        if weather == "any" and season in SEASONS and weekday == "any":
            return new_schedule_rule("season", id=rid, name=name or f"{season.title()} everyday", season=season, stops=stops)  # type: ignore[arg-type]
        if weather == "any" and season == "any" and weekday in WEEKDAYS:
            return new_schedule_rule("weekday", id=rid, name=name or f"Every {weekday}", weekday=weekday, stops=stops)  # type: ignore[arg-type]
        if weather == "any" and season in SEASONS and weekday in WEEKDAYS:
            return new_schedule_rule(
                "season_weekday",
                id=rid,
                name=name or f"{season.title()} {weekday}s",
                season=season,  # type: ignore[arg-type]
                weekday=weekday,  # type: ignore[arg-type]
                stops=stops,
            )
    if no_extra and rel == "married" and weather == "any" and season == "any" and weekday in WEEKDAYS and hearts == 0:
        return new_schedule_rule(
            "marriage_weekday",
            id=rid,
            name=name or f"Married {weekday}s",
            weekday=weekday,  # type: ignore[arg-type]
            married=True,
            stops=stops,
        )

    cp_conds = {k: v for k, v in conds.items() if v not in ("any", "", 0, None)}
    return new_schedule_rule(
        "conditional_cp",
        id=rid,
        name=name or "Conditional routine",
        married=(rel == "married"),
        cp_conditions=cp_conds,
        stops=stops,
    )


def migrate_character_to_routine(character: Mapping[str, Any] | None) -> RoutinePack:
    """Return the character's RoutinePack, migrating legacy schedule & life.routines if needed."""
    if not isinstance(character, Mapping):
        return new_routine_pack()
    raw_routine = character.get("routine")
    if is_v2_routine(raw_routine):
        try:
            return parse_routine(raw_routine)
        except RoutineValidationError:
            pass

    pack = new_routine_pack()
    rules: list[ScheduleRule] = []

    base_stops = _legacy_stops_to_v2(character.get("schedule"))
    if base_stops:
        rules.append(new_schedule_rule(
            "season",
            name="Spring everyday",
            season="spring",
            stops=base_stops,
        ))

    life = character.get("life") if isinstance(character.get("life"), Mapping) else {}
    legacy_routines = life.get("routines") if isinstance(life.get("routines"), list) else []
    for rec in legacy_routines:
        if isinstance(rec, Mapping):
            migrated = _migrate_legacy_conditional_rule(rec)
            if migrated is not None:
                rules.append(migrated)

    # Carry forward island_visits if explicitly disabled on legacy character
    sd = pack.special_days
    if character.get("island_visits") is False:
        sd = replace(sd, can_visit_island="FALSE")

    return replace(pack, rules=tuple(rules), special_days=sd)


def sync_legacy_schedule_fields(
    character: Mapping[str, Any] | None,
    pack: RoutinePack,
) -> dict[str, Any]:
    """Return ``{'routine': <v2 dict>, 'schedule': <legacy list>}`` keeping legacy fields in sync."""
    del character  # accepted for API symmetry
    primary_rule: ScheduleRule | None = None
    for candidate_key in ("spring", "default"):
        r = pack.rule_by_key(candidate_key)
        if r is not None and r.enabled and r.stops:
            primary_rule = r
            break
    if primary_rule is None:
        primary_rule = next((r for r in pack.rules if r.enabled and r.stops and not r.married), None)
    if primary_rule is None:
        primary_rule = next((r for r in pack.rules if r.enabled and r.stops), None)

    legacy_schedule: list[dict[str, Any]] = []
    if primary_rule is not None:
        for stop in primary_rule.stops:
            is_bed = stop.stop_kind == "bed" or stop.location.casefold() == "bed"
            tval = 600 if stop.time_mode == "start_of_day" or stop.time == 0 else stop.time
            legacy_schedule.append({
                "id": stop.id,
                "time": str(tval),
                "location": "bed" if is_bed else (stop.location or "Town"),
                "x": 0 if is_bed else stop.x,
                "y": 0 if is_bed else stop.y,
                "facing": "down" if is_bed else stop.facing,
                "activity": stop.note,
            })

    return {
        "routine": serialize_routine(pack),
        "schedule": legacy_schedule,
    }
