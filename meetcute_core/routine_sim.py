"""Stardew Valley 1.6 Daily Routine simulator, A* tile pathfinder, and validator.

Pure Python, zero Qt dependencies. Replicates Stardew Valley 1.6's exact
schedule precedence cascade (`NPC.TryLoadSchedule`), GOTO/MAIL/NOT chains,
arrival-time (`a<time>`) departure estimation, active/passive festival overrides,
Ginger Island Resort eligibility, Spouse Patio Saturday behavior, and full
multi-outfit sprite frame-bounds validation.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import heapq
import re
from typing import Any

from .event_assets import AnimationClip, EventAssetPack
from .routine import (
    ACTIVE_FESTIVAL_BY_ID,
    ACTIVE_FESTIVAL_DEFS,
    PASSIVE_FESTIVAL_BY_ID,
    PASSIVE_FESTIVAL_DEFS,
    RoutinePack,
    ScheduleRule,
    ScheduleStop,
    WEEKDAYS,
)


# Verified from Data/Festivals/winter25.xnb (`secretSanta` / `secretSanta_y2`):
# secretSanta warps to (29, 75), moves (0, -4) -> (29, 71), moves (1, 0) -> (30, 71);
# farmer stands at (30, 69). Blocking any of these tiles breaks the Winter Star cutscene.
WINTER_STAR_CUTSCENE_WALKWAY: frozenset[tuple[int, int]] = frozenset(
    {(29, y) for y in range(71, 76)} | {(30, y) for y in range(69, 76)}
)


@dataclass(frozen=True)
class DayQuery:
    """Parameters describing one simulated Stardew Valley calendar day."""

    season: str = "spring"
    day: int = 1
    year: int = 1
    weather: str = "sunny"           # "sunny" | "rainy" | "green_rain"
    married: bool = False
    hearts: int = 0
    relationship: str = "unmarried"  # "unmarried" | "dating" | "married"
    mail_flags: frozenset[str] = frozenset()
    npc_hearts: Mapping[str, int] = field(default_factory=dict)
    resort_unlocked: bool = True
    seen_events: frozenset[str] = frozenset()
    house_upgrade: int = 0

    def effective_weekday(self) -> str:
        """Stardew calendar: Day 1 is always Monday, Day 28 is Sunday."""
        idx = (max(1, min(28, int(self.day))) - 1) % 7
        return WEEKDAYS[idx]

    def effective_year_parity(self) -> int:
        return 2 if max(1, int(self.year)) % 2 == 0 else 1


@dataclass(frozen=True)
class RuleEvalStep:
    """One row in the plain-English 'Why this rule won' cascade explanation."""

    rule_id: str
    rule_name: str
    schedule_key: str
    tier: int
    status: str   # "won" | "followed_goto" | "overridden" | "skipped" | "disabled" | "not_applicable"
    reason: str


@dataclass(frozen=True)
class ResolvedStop:
    """One simulated stop with estimated departure/arrival times and warnings."""

    stop: ScheduleStop
    effective_depart_time: int
    effective_arrive_time: int
    estimated_travel_minutes: int
    resolved_location: str
    resolved_x: int
    resolved_y: int
    warning: str = ""


@dataclass(frozen=True)
class DaySimulationResult:
    """Complete outcome of simulating one Stardew calendar day."""

    query: DayQuery
    winning_rule: ScheduleRule | None
    winning_key: str
    cascade: tuple[RuleEvalStep, ...]
    resolved_stops: tuple[ResolvedStop, ...]
    goto_trace: tuple[str, ...]
    active_festival_id: str = ""
    active_festival_attends: bool = False
    active_festival_year: int = 1
    active_festival_map: str = ""
    passive_festival_id: str = ""
    passive_festival_day: int = 0
    resort_eligible: bool = False
    spouse_patio_active: bool = False
    outfit_context: str = "default"
    stay_home_reason: str = ""
    warnings: tuple[str, ...] = ()


# === Clock Arithmetic ===

def _clock_to_mins(clock_int: int) -> int:
    if clock_int <= 0:
        return 360
    h, m = divmod(max(600, min(2600, int(clock_int))), 100)
    return h * 60 + min(59, m)


def _mins_to_clock(total_mins: int) -> int:
    clamped = max(360, min(1560, int(total_mins)))
    snapped = (clamped // 10) * 10
    h, m = divmod(snapped, 60)
    return h * 100 + m


# === A* Tile Pathfinder ===

def find_tile_path(
    collision_grid: bytes,
    width: int,
    height: int,
    start: tuple[int, int],
    goal: tuple[int, int],
    *,
    max_expansions: int = 12000,
) -> tuple[tuple[int, int], ...] | None:
    """Find a 4-connected walkable tile path on a map's collision grid (0 = passable)."""
    if not collision_grid or width <= 0 or height <= 0 or len(collision_grid) < width * height:
        return None
    sx, sy = int(start[0]), int(start[1])
    gx, gy = int(goal[0]), int(goal[1])
    if not (0 <= sx < width and 0 <= sy < height and 0 <= gx < width and 0 <= gy < height):
        return None
    if (sx, sy) == (gx, gy):
        return ((sx, sy),)

    def _h(x: int, y: int) -> int:
        return abs(x - gx) + abs(y - gy)

    open_heap: list[tuple[int, int, int, int]] = [(_h(sx, sy), 0, sx, sy)]
    came_from: dict[tuple[int, int], tuple[int, int]] = {}
    g_score: dict[tuple[int, int], int] = {(sx, sy): 0}
    expansions = 0

    while open_heap and expansions < max_expansions:
        _f, g, x, y = heapq.heappop(open_heap)
        if g > g_score.get((x, y), 1_000_000):
            continue
        if (x, y) == (gx, gy):
            path = [(gx, gy)]
            cur = (gx, gy)
            while cur in came_from:
                cur = came_from[cur]
                path.append(cur)
            path.reverse()
            return tuple(path)
        expansions += 1
        ng = g + 1
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if not (0 <= nx < width and 0 <= ny < height):
                continue
            # Allow stepping onto goal tile even if occupied by a chair/counter
            if (nx, ny) != (gx, gy) and collision_grid[ny * width + nx] != 0:
                continue
            if ng < g_score.get((nx, ny), 1_000_000):
                g_score[(nx, ny)] = ng
                came_from[(nx, ny)] = (x, y)
                heapq.heappush(open_heap, (ng + _h(nx, ny), ng, nx, ny))
    return None


# === Day Simulation Engine ===

def _active_festival_for_date(season: str, day: int):
    for fdef in ACTIVE_FESTIVAL_DEFS:
        if fdef.season == season and fdef.day == day:
            return fdef
    return None


def _passive_festival_for_date(season: str, day: int):
    for pf in PASSIVE_FESTIVAL_DEFS:
        if pf.season == season and pf.start_day <= day <= pf.end_day:
            return pf, (day - pf.start_day + 1)
    return None, 0


def _cp_rule_matches(rule: ScheduleRule, query: DayQuery) -> tuple[bool, str]:
    cp = rule.cp_conditions or {}
    season = str(cp.get("season", "any") or "any").lower()
    if season != "any" and season != query.season.lower():
        return False, f"Requires {season.title()} (today is {query.season.title()})."
    weather = str(cp.get("weather", "any") or "any").lower()
    if weather != "any":
        q_w = query.weather.lower()
        if weather == "sunny" and q_w != "sunny":
            return False, "Requires sunny weather."
        if weather == "rainy" and q_w not in ("rainy", "green_rain"):
            return False, "Requires rainy weather."
        if weather == "snowy" and not (query.season == "winter" and q_w == "rainy"):
            return False, "Requires snowy winter weather."
    weekday = str(cp.get("weekday", "any") or "any")
    if weekday != "any" and weekday != query.effective_weekday():
        return False, f"Only runs on {weekday} (today is {query.effective_weekday()})."
    rel = str(cp.get("relationship", "any") or "any").lower()
    if rel != "any":
        if rel == "married" and not query.married:
            return False, "Requires Married relationship."
        if rel == "unmarried" and query.married:
            return False, "Only runs before marriage."
        if rel == "dating" and query.relationship.lower() != "dating":
            return False, "Requires Dating relationship."
    min_h = int(cp.get("min_hearts", 0) or 0)
    if min_h > 0 and query.hearts < min_h:
        return False, f"Requires {min_h}+ hearts (simulated: {query.hearts}♥)."
    min_up = int(cp.get("min_house_upgrade", 0) or 0)
    if min_up > 0 and query.house_upgrade < min_up:
        return False, f"Requires farmhouse upgrade {min_up}+."
    after_ev = str(cp.get("after_event_id") or "").strip()
    if after_ev and query.seen_events and after_ev not in query.seen_events:
        return False, f"Waits for heart event '{after_ev}'."
    return True, "All Content Patcher When conditions matched."


def _rule_matches_day(
    rule: ScheduleRule,
    query: DayQuery,
    *,
    passive_id: str,
    passive_day: int,
) -> tuple[bool, str]:
    kind = rule.trigger_kind
    weekday = query.effective_weekday()
    is_rain = query.weather in ("rainy", "green_rain")
    is_green_y1 = query.weather == "green_rain" and query.year == 1

    if kind == "conditional_cp":
        return _cp_rule_matches(rule, query)

    if kind == "green_rain_y1":
        if is_green_y1:
            return True, "Year 1 Green Rain matched highest native priority."
        return False, "Only applies during Year 1 Green Rain."

    if kind == "marriage_passive_festival":
        if not query.married:
            return False, "Requires Married state."
        if not passive_id or rule.passive_festival_id.casefold() != passive_id.casefold():
            return False, f"Only applies during {rule.passive_festival_id or 'a passive festival'}."
        if rule.passive_festival_day > 0 and rule.passive_festival_day != passive_day:
            return False, f"Only applies on Day {rule.passive_festival_day} of {passive_id}."
        return True, f"Married passive festival schedule matched ({passive_id} Day {passive_day})."

    if kind == "passive_festival":
        if query.married:
            return False, "Single passive-festival rule skipped while married."
        if not passive_id or rule.passive_festival_id.casefold() != passive_id.casefold():
            return False, f"Only applies during {rule.passive_festival_id or 'a passive festival'}."
        if rule.passive_festival_day > 0 and rule.passive_festival_day != passive_day:
            return False, f"Only applies on Day {rule.passive_festival_day} of {passive_id}."
        return True, f"Passive festival schedule matched ({passive_id} Day {passive_day})."

    if kind == "marriage_season_day":
        if not query.married:
            return False, "Requires Married state."
        if rule.season == query.season and rule.day == query.day:
            return True, f"Married calendar date matched ({rule.season.title()} {rule.day})."
        return False, f"Only applies on {rule.season.title()} {rule.day} while married."

    if kind == "marriage_job":
        if not query.married:
            return False, "Requires Married state."
        return False, "marriageJob is hardcoded in Stardew 1.6 to Penny, Maru, and Harvey."

    if kind == "marriage_weekday":
        if not query.married:
            return False, "Requires Married state."
        if is_rain:
            return False, "Suppressed on rainy days — Stardew keeps married spouses home in the rain."
        if rule.weekday == weekday:
            return True, f"Married weekday schedule matched ({weekday}, sunny)."
        return False, f"Only applies on {rule.weekday} while married."

    # Remaining native single rules don't run when married
    if query.married and kind not in ("named", "default_fallback"):
        return False, "Single schedule skipped while married (spouses stay home unless a marriage_* rule matches)."

    if kind == "season_day":
        if rule.season == query.season and rule.day == query.day:
            return True, f"Specific date matched ({rule.season.title()} {rule.day})."
        return False, f"Only applies on {rule.season.title()} {rule.day}."

    if kind == "day_hearts":
        if rule.day == query.day and query.hearts >= rule.hearts:
            return True, f"Day {rule.day} at {rule.hearts}+ hearts matched."
        return False, f"Requires Day {rule.day} and {rule.hearts}+ hearts."

    if kind == "day_of_month":
        if rule.day == query.day:
            return True, f"Day {rule.day} of each season matched."
        return False, f"Only applies on Day {rule.day}."

    if kind == "rain":
        if is_rain:
            return True, f"Rainy day schedule ({rule.rain_variant}) matched."
        return False, "Only applies on rainy days."

    if kind == "season_weekday_hearts":
        if rule.season == query.season and rule.weekday == weekday and query.hearts >= rule.hearts:
            return True, f"{rule.season.title()} {weekday} at {rule.hearts}+ hearts matched."
        return False, f"Requires {rule.season.title()} {rule.weekday} and {rule.hearts}+ hearts."

    if kind == "season_weekday":
        if rule.season == query.season and rule.weekday == weekday:
            return True, f"{rule.season.title()} {weekday} override matched."
        return False, f"Only applies on {rule.season.title()} {rule.weekday}."

    if kind == "weekday_hearts":
        if rule.weekday == weekday and query.hearts >= rule.hearts:
            return True, f"{weekday} at {rule.hearts}+ hearts matched."
        return False, f"Requires {rule.weekday} and {rule.hearts}+ hearts."

    if kind == "weekday":
        if rule.weekday == weekday:
            return True, f"Every {weekday} override matched."
        return False, f"Only applies on {rule.weekday}."

    if kind == "season":
        if rule.season == query.season:
            return True, f"{rule.season.title()} everyday base schedule matched."
        if rule.season == "spring":
            return True, "Spring base schedule serves as seasonal fallback when current season has no base rule."
        return False, f"Only applies in {rule.season.title()}."

    if kind == "default_fallback":
        return False, "Used only as bed / fallback target (not selected directly by morning lookup)."

    return False, "Helper subroutine (only runs when jumped to via GOTO)."


def _check_rule_gates(rule: ScheduleRule, query: DayQuery) -> tuple[str, str]:
    """Check MAIL and NOT friendship gates. Returns (outcome, detail)."""
    # MAIL <flag> -> in Stardew, if player does NOT have flag, execute next command (mail_else_goto)
    if rule.mail_flag.strip():
        flag = rule.mail_flag.strip()
        if flag not in query.mail_flags:
            if rule.mail_else_goto.strip():
                return "goto", rule.mail_else_goto.strip()
            return "skip", f"Skipped: mail/world flag '{flag}' has not been unlocked."
    for gate in rule.not_friendship:
        actual = int(query.npc_hearts.get(gate.npc, 0))
        if actual >= gate.hearts:
            return "skip", f"Skipped by NOT friendship gate ({gate.npc} is at {actual}♥ >= {gate.hearts}♥)."
    if rule.goto_target.strip():
        return "goto", rule.goto_target.strip()
    return "run", ""


def _resolve_stops(
    rule: ScheduleRule,
    *,
    home_map: str,
    home_x: int,
    home_y: int,
    married: bool,
) -> tuple[ResolvedStop, ...]:
    resolved: list[ResolvedStop] = []
    prev_loc = home_map
    prev_x, prev_y = home_x, home_y
    prev_depart_mins = 360

    for idx, stop in enumerate(rule.stops):
        is_bed = stop.stop_kind == "bed" or stop.location.casefold() == "bed"
        if is_bed:
            r_loc = "FarmHouse" if married else home_map
            r_x, r_y = (home_x, home_y)
        else:
            r_loc = stop.location.strip() or prev_loc or "Town"
            r_x, r_y = stop.x, stop.y

        # Estimate travel time (~10 min per 25 tiles same map, +20 min cross-map)
        if r_loc.casefold() == prev_loc.casefold():
            dist = abs(r_x - prev_x) + abs(r_y - prev_y)
            travel_mins = max(10, int(round(dist / 2.5))) if dist > 0 else 0
        else:
            travel_mins = 30

        warn = ""
        if stop.time_mode == "start_of_day" or stop.time == 0:
            dep_mins = 360
            arr_mins = 360
            travel_mins = 0
        elif stop.time_mode == "arrive":
            arr_mins = _clock_to_mins(stop.time)
            dep_mins = max(360, arr_mins - travel_mins)
            if idx > 0 and dep_mins < prev_depart_mins:
                warn = f"Estimated departure ({_mins_to_clock(dep_mins)}) overlaps previous stop."
        else:
            dep_mins = _clock_to_mins(stop.time)
            arr_mins = min(1560, dep_mins + travel_mins)
            if idx > 0 and dep_mins < prev_depart_mins:
                warn = "Stop time is earlier than previous stop."

        resolved.append(ResolvedStop(
            stop=stop,
            effective_depart_time=_mins_to_clock(dep_mins),
            effective_arrive_time=_mins_to_clock(arr_mins),
            estimated_travel_minutes=travel_mins,
            resolved_location=r_loc,
            resolved_x=r_x,
            resolved_y=r_y,
            warning=warn,
        ))
        prev_loc, prev_x, prev_y = r_loc, r_x, r_y
        prev_depart_mins = dep_mins
    return tuple(resolved)


def simulate_day(
    pack: RoutinePack,
    query: DayQuery,
    *,
    npc_name: str = "",
    event_assets: EventAssetPack | None = None,
    available_outfits: Mapping[str, int] | None = None,
    home_map: str = "Town",
    home_x: int = 32,
    home_y: int = 62,
    romanceable: bool = True,
    gender: str = "Undefined",
) -> DaySimulationResult:
    """Simulate which schedule or festival governs the given DayQuery."""
    del npc_name, event_assets, romanceable, gender
    warnings: list[str] = []
    year_parity = query.effective_year_parity()

    # 1. Check Active Festival
    active_fdef = _active_festival_for_date(query.season, query.day)
    active_fid = ""
    active_attends = False
    active_map = ""
    if active_fdef is not None:
        active_fid = active_fdef.id
        entry = pack.get_festival(active_fid)
        active_attends = entry.attends
        active_map = active_fdef.y2_map if year_parity == 2 else active_fdef.y1_map

    # 2. Check Passive Festival
    pf_def, pf_day = _passive_festival_for_date(query.season, query.day)
    pf_id = pf_def.id if pf_def is not None else ""

    # 3. Outfit context
    outfit_ctx = query.season if (available_outfits and query.season in available_outfits) else "default"
    cvi = (pack.special_days.can_visit_island or "auto").strip().upper()
    has_beach = bool(available_outfits and available_outfits.get("beach", 0) >= 16)
    resort_eligible = (
        query.resort_unlocked
        and query.weather == "sunny"
        and not active_attends
        and cvi != "FALSE"
        and (cvi == "TRUE" or has_beach)
    )
    if resort_eligible and has_beach:
        outfit_ctx = "beach"

    # 4. Evaluate rules in Stardew 1.6 priority order
    # Give exact season match priority over spring fallback
    def _sort_key(r: ScheduleRule):
        tier = r.priority_tier()
        spring_fallback_pen = 1 if (r.trigger_kind == "season" and r.season != query.season) else 0
        pf_specific_pen = 0 if (r.trigger_kind in ("passive_festival", "marriage_passive_festival") and r.passive_festival_day > 0) else 1
        return (tier, spring_fallback_pen, pf_specific_pen, r.resolved_schedule_key().casefold())

    ordered = sorted(pack.rules, key=_sort_key)
    cascade: list[RuleEvalStep] = []
    goto_trace: list[str] = []
    winning_rule: ScheduleRule | None = None
    winning_key = ""
    stay_home_reason = ""

    if active_attends:
        for r in ordered:
            cascade.append(RuleEvalStep(
                rule_id=r.id,
                rule_name=r.name or r.resolved_schedule_key(),
                schedule_key=r.resolved_schedule_key(),
                tier=r.priority_tier(),
                status="overridden" if r.enabled else "disabled",
                reason=f"Replaced by active festival ({active_fdef.name if active_fdef else active_fid}).",
            ))
        return DaySimulationResult(
            query=query,
            winning_rule=None,
            winning_key="",
            cascade=tuple(cascade),
            resolved_stops=(),
            goto_trace=(),
            active_festival_id=active_fid,
            active_festival_attends=True,
            active_festival_year=year_parity,
            active_festival_map=active_map,
            passive_festival_id=pf_id,
            passive_festival_day=pf_day,
            resort_eligible=False,
            spouse_patio_active=False,
            outfit_context=outfit_ctx,
            stay_home_reason="",
            warnings=tuple(warnings),
        )

    matched_won = False
    for rule in ordered:
        rkey = rule.resolved_schedule_key()
        rname = rule.name or rkey or "Unnamed rule"
        tier = rule.priority_tier()
        if not rule.enabled:
            cascade.append(RuleEvalStep(rule.id, rname, rkey, tier, "disabled", "Rule is turned off."))
            continue

        matches, reason = _rule_matches_day(rule, query, passive_id=pf_id, passive_day=pf_day)
        if not matches:
            cascade.append(RuleEvalStep(rule.id, rname, rkey, tier, "not_applicable", reason))
            continue

        if matched_won:
            cascade.append(RuleEvalStep(rule.id, rname, rkey, tier, "overridden", f"Matched, but a higher-priority rule already won. ({reason})"))
            continue

        gate_outcome, gate_detail = _check_rule_gates(rule, query)
        if gate_outcome == "skip":
            cascade.append(RuleEvalStep(rule.id, rname, rkey, tier, "skipped", gate_detail))
            continue

        if gate_outcome == "goto":
            # Follow GOTO chain with loop protection
            visited: set[str] = {rkey.casefold()} if rkey else set()
            goto_trace.append(rkey or rname)
            cascade.append(RuleEvalStep(rule.id, rname, rkey, tier, "followed_goto", f"{reason} Jumps to '{gate_detail}'."))
            target_key = gate_detail
            while target_key:
                if target_key.casefold() == "no_schedule":
                    goto_trace.append("NO_SCHEDULE")
                    stay_home_reason = f"Rule '{rname}' explicitly jumped to NO_SCHEDULE."
                    matched_won = True
                    break
                if target_key.casefold() == "season":
                    target_key = query.season if pack.rule_by_key(query.season) else "spring"
                if target_key.casefold() in visited:
                    warnings.append(f"GOTO cycle detected involving '{target_key}'.")
                    stay_home_reason = f"GOTO cycle aborted at '{target_key}'."
                    matched_won = True
                    break
                visited.add(target_key.casefold())
                goto_trace.append(target_key)
                target_rule = pack.rule_by_key(target_key)
                if target_rule is None or not target_rule.enabled:
                    warnings.append(f"GOTO target '{target_key}' does not exist or is disabled.")
                    stay_home_reason = f"Missing GOTO target '{target_key}'."
                    matched_won = True
                    break
                sub_out, sub_det = _check_rule_gates(target_rule, query)
                if sub_out == "goto":
                    cascade.append(RuleEvalStep(
                        target_rule.id,
                        target_rule.name or target_key,
                        target_key,
                        target_rule.priority_tier(),
                        "followed_goto",
                        f"Followed GOTO jump to '{sub_det}'.",
                    ))
                    target_key = sub_det
                    continue
                if sub_out == "skip":
                    cascade.append(RuleEvalStep(
                        target_rule.id,
                        target_rule.name or target_key,
                        target_key,
                        target_rule.priority_tier(),
                        "skipped",
                        sub_det,
                    ))
                    break
                winning_rule = target_rule
                winning_key = target_rule.resolved_schedule_key()
                matched_won = True
                cascade.append(RuleEvalStep(
                    target_rule.id,
                    target_rule.name or winning_key,
                    winning_key,
                    target_rule.priority_tier(),
                    "won",
                    f"Reached via GOTO chain ({' → '.join(goto_trace)}).",
                ))
                break
            continue

        # Direct win
        winning_rule = rule
        winning_key = rkey
        matched_won = True
        cascade.append(RuleEvalStep(rule.id, rname, rkey, tier, "won", reason))

    # Spouse Patio check (sunny non-winter Saturday while married with no winning rule)
    spouse_patio_active = (
        winning_rule is None
        and query.married
        and query.weather == "sunny"
        and query.season != "winter"
        and query.effective_weekday() == "Sat"
    )
    if winning_rule is None and not stay_home_reason:
        if spouse_patio_active:
            stay_home_reason = "No married Saturday outing — spouse relaxes outdoors on the Spouse Patio."
        elif query.married:
            stay_home_reason = "Married spouse stays at the Farmhouse (add a Married Weekday or Married Date rule for outings)."
        else:
            stay_home_reason = "No schedule rule matched today — character stays at their Home tile."

    resolved_stops = (
        _resolve_stops(
            winning_rule,
            home_map=home_map,
            home_x=home_x,
            home_y=home_y,
            married=query.married,
        )
        if winning_rule is not None
        else ()
    )
    for rs in resolved_stops:
        if rs.warning:
            warnings.append(rs.warning)

    return DaySimulationResult(
        query=query,
        winning_rule=winning_rule,
        winning_key=winning_key,
        cascade=tuple(cascade),
        resolved_stops=resolved_stops,
        goto_trace=tuple(goto_trace),
        active_festival_id=active_fid,
        active_festival_attends=False,
        active_festival_year=year_parity,
        active_festival_map=active_map,
        passive_festival_id=pf_id,
        passive_festival_day=pf_day,
        resort_eligible=resort_eligible,
        spouse_patio_active=spouse_patio_active,
        outfit_context=outfit_ctx,
        stay_home_reason=stay_home_reason,
        warnings=tuple(warnings),
    )


# === Comprehensive Stardew 1.6 Routine & Animation Validator ===

def _applicable_outfits_for_stop(
    rule: ScheduleRule,
    stop: ScheduleStop,
    clip: AnimationClip,
    *,
    is_beach_attire: bool,
    outfit_frame_counts: Mapping[str, int],
) -> tuple[str, ...]:
    """Return only the outfit sheets Stardew can actually render during ``stop``."""
    key_low = (clip.schedule_animation_key or stop.animation_key or "").lower()
    if is_beach_attire or "_beach_" in key_low or stop.location.strip().startswith("Island"):
        if "beach" in outfit_frame_counts:
            return ("beach",)
        return ("default",) if "default" in outfit_frame_counts else ()

    pinned_season: str | None = None
    if rule.trigger_kind in ("season", "season_weekday", "season_weekday_hearts", "season_day", "marriage_season_day"):
        pinned_season = rule.season
    elif rule.trigger_kind == "green_rain_y1":
        pinned_season = "summer"
    elif rule.trigger_kind in ("passive_festival", "marriage_passive_festival"):
        pf = PASSIVE_FESTIVAL_BY_ID.get(rule.passive_festival_id)
        if pf is not None:
            pinned_season = pf.season
    elif rule.trigger_kind == "conditional_cp":
        cp_s = str((rule.cp_conditions or {}).get("season", "any") or "any").lower()
        if cp_s in ("spring", "summer", "fall", "winter"):
            pinned_season = cp_s

    if pinned_season is not None:
        if pinned_season in outfit_frame_counts:
            return (pinned_season,)
        return ("default",) if "default" in outfit_frame_counts else ()

    return tuple(
        s for s in ("default", "spring", "summer", "fall", "winter")
        if s in outfit_frame_counts
    )


def validate_routine_pack(
    pack: RoutinePack,
    *,
    character: Mapping[str, Any] | None = None,
    event_assets: EventAssetPack | None = None,
    outfit_frame_counts: Mapping[str, int] | None = None,
) -> list[dict[str, str]]:
    """Run all Stardew Valley 1.6 schedule, animation, festival, and outfit safety checks."""
    issues: list[dict[str, str]] = []

    def add(level: str, field_path: str, message: str) -> None:
        issues.append({"level": level, "field": field_path, "message": message})

    char = character or {}
    clips_by_id: dict[str, AnimationClip] = {c.id: c for c in (event_assets.clips if event_assets else ())}
    clips_by_key: dict[str, AnimationClip] = {
        c.schedule_animation_key.casefold(): c
        for c in (event_assets.clips if event_assets else ())
        if c.schedule_animation_key.strip()
    }
    defined_keys: dict[str, int] = {}

    # 1. Rules & Stops checks
    for r_idx, rule in enumerate(pack.rules):
        if not rule.enabled:
            continue
        rkey = rule.resolved_schedule_key()
        if rkey:
            low_k = rkey.casefold()
            if low_k in defined_keys:
                add("warning", f"routine.rules.{r_idx}", f"Duplicate schedule key '{rkey}' — later rule overwrites earlier one.")
            defined_keys[low_k] = r_idx

        if rule.trigger_kind == "marriage_job":
            add("warning", f"routine.rules.{r_idx}", "marriageJob only fires for vanilla Penny, Maru, and Harvey in Stardew 1.6; use Married Weekday instead.")

        if not rule.stops and not rule.goto_target.strip():
            add("warning", f"routine.rules.{r_idx}", f"Rule '{rule.name or rkey}' has no stops and no GOTO target.")

        seen_times: set[int] = set()
        prev_time: int | None = None
        in_beach_attire = False
        for s_idx, stop in enumerate(rule.stops):
            sp = f"routine.rules.{r_idx}.stops.{s_idx}"
            if stop.behavior_kind == "island_attire":
                if stop.island_attire_action == "change_beach":
                    in_beach_attire = True
                elif stop.island_attire_action == "change_normal":
                    in_beach_attire = False

            tval = 0 if stop.time_mode == "start_of_day" else stop.time
            if tval in seen_times:
                add("error", f"{sp}.time", f"Duplicate stop time {tval} in '{rule.name or rkey}'. Each stop needs a distinct time.")
            seen_times.add(tval)
            if prev_time is not None and tval < prev_time:
                add("warning", f"{sp}.time", f"Stop {s_idx + 1} ({tval}) is earlier than previous stop ({prev_time}).")
            prev_time = tval

            if stop.stop_kind != "bed" and not stop.location.strip():
                add("error", f"{sp}.location", f"Stop {s_idx + 1} needs a map location.")

            if stop.behavior_kind == "animation":
                clip = clips_by_id.get(stop.animation_clip_id) if stop.animation_clip_id else None
                if clip is None and stop.animation_key.strip():
                    clip = clips_by_key.get(stop.animation_key.strip().casefold())
                if clip is None and not stop.animation_key.strip():
                    add("warning", f"{sp}.animation", f"Stop {s_idx + 1} is set to Play Animation, but no animation clip is chosen.")
                elif clip is not None and outfit_frame_counts:
                    max_f = clip.max_frame_index()
                    for sheet in _applicable_outfits_for_stop(
                        rule,
                        stop,
                        clip,
                        is_beach_attire=in_beach_attire,
                        outfit_frame_counts=outfit_frame_counts,
                    ):
                        count = outfit_frame_counts.get(sheet, 0)
                        if count > 0 and max_f >= count:
                            add(
                                "error",
                                f"{sp}.animation",
                                f"Animation '{clip.name or clip.schedule_animation_key}' uses frame #{max_f}, but {sheet.title()} sprite sheet only has {count} frames.",
                            )
                            break

    # 2. GOTO target integrity
    all_keys = {r.resolved_schedule_key().casefold() for r in pack.rules if r.enabled and r.resolved_schedule_key()}
    for r_idx, rule in enumerate(pack.rules):
        if not rule.enabled:
            continue
        for label_kind, target in (("GOTO", rule.goto_target.strip()), ("MAIL fallback GOTO", rule.mail_else_goto.strip())):
            if target and target.casefold() not in ("season", "no_schedule") and target.casefold() not in all_keys:
                add("error", f"routine.rules.{r_idx}.goto", f"{label_kind} target '{target}' does not match any active schedule key.")

    # 3. AnimationClips safety checks (`*_sleep` single Part 0 frame)
    if event_assets is not None:
        for c_idx, clip in enumerate(event_assets.clips):
            if clip.schedule_animation_key.strip().lower().endswith("_sleep") and len(clip.expanded_intro_frames()) > 1:
                add(
                    "warning",
                    f"event_assets.clips.{c_idx}",
                    f"Sleep animation '{clip.schedule_animation_key}' has {len(clip.expanded_intro_frames())} intro frames; Stardew requires 1 frame in Part 0 (auto-clamped on export).",
                )

    # 4. Location replacements dead-code check
    for idx, rep in enumerate(pack.location_replacements):
        if rep.source_location.strip().casefold() == "communitycenter":
            add(
                "warning",
                f"routine.location_replacements.{idx}",
                "CommunityCenter_Replacement is dead code in Stardew Valley 1.6; use a MAIL ccCraftsRoom rule instead.",
            )

    # 5. Active Festivals checks
    for fid, entry in pack.festivals.items():
        if not entry.attends:
            continue
        fdef = ACTIVE_FESTIVAL_BY_ID.get(fid)
        fname = fdef.name if fdef else fid
        if entry.year1.setup is None:
            add("error", f"routine.festivals.{fid}.year1.set_up", f"{fname}: Character attends, but has no Year 1 Set-Up tile placed.")
        for y_num, plan in ((1, entry.year1), (2, entry.resolved_year2())):
            if y_num == 2 and not entry.year2_override:
                continue
            for phase_name, spot in (("set_up", plan.setup), ("main_event", plan.main_event)):
                if spot is None:
                    continue
                if fid == "winter25" and (spot.x, spot.y) in WINTER_STAR_CUTSCENE_WALKWAY:
                    add(
                        "warning",
                        f"routine.festivals.{fid}.year{y_num}.{phase_name}",
                        f"Winter Star tile ({spot.x}, {spot.y}) overlaps the secretSanta cutscene walkway.",
                    )
                if outfit_frame_counts:
                    for act in spot.staging:
                        frames = (act.frame,) if act.kind == "show_frame" else act.frames
                        if frames:
                            max_f = max(frames)
                            sheet_key = fdef.season if (fdef and fdef.season in outfit_frame_counts) else "default"
                            count = outfit_frame_counts.get(sheet_key, 0)
                            if count > 0 and max_f >= count:
                                add(
                                    "error",
                                    f"routine.festivals.{fid}.year{y_num}.{phase_name}",
                                    f"{fname} staging uses frame #{max_f}, but {sheet_key.title()} sprite sheet only has {count} frames.",
                                )

    # 6. Special Days checks (Flower Dance frames #40–#47, Resort Beach 16+ frames, Desert Vendor exclusion)
    sd = pack.special_days
    fd_entry = pack.get_festival("spring24")
    can_dance = sd.flower_dance_can_dance is True or (
        sd.flower_dance_can_dance is None and bool(char.get("romanceable", True))
    )
    if fd_entry.attends and can_dance and outfit_frame_counts:
        sheet_key = "spring" if "spring" in outfit_frame_counts else "default"
        count = outfit_frame_counts.get(sheet_key, 0)
        if 0 < count < 48:
            add(
                "warning",
                "routine.special_days.flower_dance",
                f"Flower Dance partnering needs frames #40–#47 (48+ frames), but {sheet_key.title()} sheet has {count}.",
            )

    cvi = (sd.can_visit_island or "auto").strip().upper()
    if cvi == "TRUE" and outfit_frame_counts is not None:
        beach_count = outfit_frame_counts.get("beach", 0)
        if beach_count < 16:
            add(
                "warning",
                "routine.special_days.can_visit_island",
                "Ginger Island Resort visits are enabled, but Beach sprite sheet needs at least 16 walking frames.",
            )

    if sd.desert_vendor_enabled:
        active_keys = {r.resolved_schedule_key().casefold() for r in pack.rules if r.enabled}
        if {"desertfestival_1", "desertfestival_2", "desertfestival_3"}.issubset(active_keys):
            add(
                "warning",
                "routine.special_days.desert_vendor",
                "Desert Festival vendor booth is enabled, but all 3 days have visitor schedules — Stardew skips vendor duty on scheduled days.",
            )

    return issues
