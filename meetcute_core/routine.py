"""Stardew Valley 1.6 Daily Routine & Festivals core domain model.

Pure Python, zero Qt dependencies. Models canonical Stardew Valley 1.6 NPC
schedules, conditional rules, GOTO subroutines, MAIL/NOT friendship gates,
location replacements, all 8 Active Festivals (Year 1 & Year 2, Set-Up, Main
Event, and Post-Event scripts), all 4 Passive Festivals (Desert Festival,
Trout Derby, SquidFest, Night Market), festival staging commands & special
sprites, and Special Days (Flower Dance, Winter Star, Green Rain, Ginger
Island Resort, Desert Festival vendor booth, conditional Homes).
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
import re
from typing import Any, Literal
import uuid


# === Authoritative Stardew Valley 1.6 Constants ===

Season = Literal["spring", "summer", "fall", "winter"]
Weekday = Literal["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
Facing = Literal["up", "right", "down", "left"]
TimeMode = Literal["depart", "arrive", "start_of_day"]
StopKind = Literal["location", "bed"]
BehaviorKind = Literal["stand", "square", "animation", "island_attire"]
IslandAttireAction = Literal["", "change_beach", "change_normal"]
RainVariant = Literal["rain", "rain2"]
StagingPhase = Literal["set_up", "main_event", "post_event"]
RuleGroupName = Literal[
    "everyday",
    "single_overrides",
    "married_overrides",
    "passive_festivals",
    "special",
    "subroutines",
]
RuleTriggerKind = Literal[
    "season",
    "weekday",
    "season_weekday",
    "weekday_hearts",
    "season_weekday_hearts",
    "day_of_month",
    "day_hearts",
    "season_day",
    "rain",
    "green_rain_y1",
    "passive_festival",
    "marriage_weekday",
    "marriage_season_day",
    "marriage_passive_festival",
    "marriage_job",
    "default_fallback",
    "named",
    "conditional_cp",
]
StagingActionKind = Literal[
    "show_frame",
    "animate",
    "advanced_move",
    "position_offset",
    "face_direction",
    "extend_source_rect",
    "emote",
    "shake",
    "jump",
    "move",
    "warp",
    "change_sprite",
    "add_temp_actor",
]

SEASONS: tuple[Season, ...] = ("spring", "summer", "fall", "winter")
WEEKDAYS: tuple[Weekday, ...] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
WEEKDAY_NAMES: dict[str, str] = {
    "Mon": "Monday",
    "Tue": "Tuesday",
    "Wed": "Wednesday",
    "Thu": "Thursday",
    "Fri": "Friday",
    "Sat": "Saturday",
    "Sun": "Sunday",
}
FACINGS: tuple[Facing, ...] = ("up", "right", "down", "left")
FACING_TO_INT: dict[str, int] = {"up": 0, "right": 1, "down": 2, "left": 3}
INT_TO_FACING: dict[int, Facing] = {0: "up", 1: "right", 2: "down", 3: "left"}

TIME_MODES: tuple[TimeMode, ...] = ("depart", "arrive", "start_of_day")
STOP_KINDS: tuple[StopKind, ...] = ("location", "bed")
BEHAVIOR_KINDS: tuple[BehaviorKind, ...] = ("stand", "square", "animation", "island_attire")
ISLAND_ATTIRE_ACTIONS: tuple[IslandAttireAction, ...] = ("", "change_beach", "change_normal")
RAIN_VARIANTS: tuple[RainVariant, ...] = ("rain", "rain2")
STAGING_PHASES: tuple[StagingPhase, ...] = ("set_up", "main_event", "post_event")
PATROL_STEP_KINDS: tuple[Literal["move", "pause"], ...] = ("move", "pause")

RULE_TRIGGER_KINDS: tuple[RuleTriggerKind, ...] = (
    "season",
    "weekday",
    "season_weekday",
    "weekday_hearts",
    "season_weekday_hearts",
    "day_of_month",
    "day_hearts",
    "season_day",
    "rain",
    "green_rain_y1",
    "passive_festival",
    "marriage_weekday",
    "marriage_season_day",
    "marriage_passive_festival",
    "marriage_job",
    "default_fallback",
    "named",
    "conditional_cp",
)

STAGING_ACTION_KINDS: tuple[StagingActionKind, ...] = (
    "show_frame",
    "animate",
    "advanced_move",
    "position_offset",
    "face_direction",
    "extend_source_rect",
    "emote",
    "shake",
    "jump",
    "move",
    "warp",
    "change_sprite",
    "add_temp_actor",
)

# Priority order matching Stardew Valley 1.6 NPC::TryLoadSchedule
# (0 = CP When patch, 1..15 = native resolution order, 16 = subroutines/fallback).
_TRIGGER_PRIORITY_TIER: dict[str, int] = {
    "conditional_cp": 0,
    "green_rain_y1": 1,
    "marriage_passive_festival": 2,
    "passive_festival": 3,
    "marriage_season_day": 4,
    "marriage_job": 5,
    "marriage_weekday": 6,
    "season_day": 7,
    "day_hearts": 8,
    "day_of_month": 9,
    "rain": 10,
    "season_weekday_hearts": 11,
    "season_weekday": 12,
    "weekday_hearts": 13,
    "weekday": 14,
    "season": 15,
    "default_fallback": 16,
    "named": 16,
}

_TRIGGER_GROUP: dict[str, RuleGroupName] = {
    "season": "everyday",
    "weekday": "everyday",
    "season_weekday": "everyday",
    "rain": "single_overrides",
    "season_day": "single_overrides",
    "day_hearts": "single_overrides",
    "day_of_month": "single_overrides",
    "season_weekday_hearts": "single_overrides",
    "weekday_hearts": "single_overrides",
    "marriage_season_day": "married_overrides",
    "marriage_job": "married_overrides",
    "marriage_weekday": "married_overrides",
    "passive_festival": "passive_festivals",
    "marriage_passive_festival": "passive_festivals",
    "green_rain_y1": "special",
    "conditional_cp": "special",
    "named": "subroutines",
    "default_fallback": "subroutines",
}

_MARRIED_TRIGGERS = frozenset({
    "marriage_weekday",
    "marriage_season_day",
    "marriage_passive_festival",
    "marriage_job",
})

_CANONICAL_PACK_KEYS = frozenset({"version", "rules", "location_replacements", "festivals", "special_days"})
_SAFE_IDENT = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,79}\Z")
_SAFE_FESTIVAL_ID = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")
_SAFE_ANIM_KEY = re.compile(r"[A-Za-z0-9_]{1,64}\Z")


def _valid_text(value: Any, maximum: int = 2000) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= maximum
        and "\x00" not in value
        and not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)
    )


def _valid_clock_int(value: Any, *, allow_zero: bool = False) -> bool:
    if type(value) is not int:
        return False
    if value == 0:
        return allow_zero
    if not 600 <= value <= 2600:
        return False
    hours, minutes = divmod(value, 100)
    return 6 <= hours <= 26 and 0 <= minutes < 60 and minutes % 10 == 0 and (hours < 26 or minutes == 0)


class RoutineValidationError(ValueError):
    """Raised when raw routine JSON fails boundary validation."""

    def __init__(self, issues: list[dict[str, str]] | str):
        if isinstance(issues, str):
            self.issues = [{"level": "error", "field": "routine", "message": issues}]
            super().__init__(issues)
        else:
            self.issues = list(issues)
            message = "; ".join(item["message"] for item in self.issues if item.get("level") == "error")
            super().__init__(message or "Invalid routine data.")


# === Active & Passive Festival Registries (Verified against Stardew Valley 1.6.15) ===

@dataclass(frozen=True)
class ActiveFestivalDef:
    id: str
    name: str
    season: Season
    day: int
    location: str
    start_time: int
    end_time: int
    y1_map: str
    y2_map: str
    has_main_event: bool
    main_event_layer: str
    has_main_event_y2_script: bool
    shop_id: str
    post_event_keys: tuple[str, ...] = ()


ACTIVE_FESTIVAL_DEFS: tuple[ActiveFestivalDef, ...] = (
    ActiveFestivalDef(
        id="spring13",
        name="Egg Festival",
        season="spring",
        day=13,
        location="Town",
        start_time=900,
        end_time=1400,
        y1_map="Town-EggFestival",
        y2_map="Town-EggFestival2",
        has_main_event=True,
        main_event_layer="MainEvent",
        has_main_event_y2_script=True,
        shop_id="Festival_EggFestival_Pierre",
        post_event_keys=("afterEggHunt",),
    ),
    ActiveFestivalDef(
        id="spring24",
        name="Flower Dance",
        season="spring",
        day=24,
        location="Forest",
        start_time=900,
        end_time=1400,
        y1_map="Forest-FlowerFestival",
        y2_map="Forest-FlowerFestival2",
        has_main_event=True,
        main_event_layer="MainEvent",
        has_main_event_y2_script=False,
        shop_id="Festival_FlowerDance_Pierre",
    ),
    ActiveFestivalDef(
        id="summer11",
        name="Luau",
        season="summer",
        day=11,
        location="Beach",
        start_time=900,
        end_time=1400,
        y1_map="Beach-Luau",
        y2_map="Beach-Luau2",
        has_main_event=True,
        main_event_layer="MainEvent",
        has_main_event_y2_script=True,
        shop_id="Festival_Luau_Pierre",
    ),
    ActiveFestivalDef(
        id="summer28",
        name="Dance of the Moonlight Jellies",
        season="summer",
        day=28,
        location="Beach",
        start_time=2200,
        end_time=2400,
        y1_map="Beach-Jellies",
        y2_map="Beach-Jellies2",
        has_main_event=True,
        main_event_layer="MainEvent",
        has_main_event_y2_script=True,
        shop_id="Festival_DanceOfTheMoonlightJellies_Pierre",
    ),
    ActiveFestivalDef(
        id="fall16",
        name="Stardew Valley Fair",
        season="fall",
        day=16,
        location="Town",
        start_time=900,
        end_time=1500,
        y1_map="Town-Fair",
        y2_map="Town-Fair2",
        has_main_event=False,
        main_event_layer="",
        has_main_event_y2_script=False,
        shop_id="Festival_StardewValleyFair_StarTokens",
    ),
    ActiveFestivalDef(
        id="fall27",
        name="Spirit's Eve",
        season="fall",
        day=27,
        location="Town",
        start_time=2200,
        end_time=2350,
        y1_map="Town-Halloween",
        y2_map="Town-Halloween2",
        has_main_event=False,
        main_event_layer="",
        has_main_event_y2_script=False,
        shop_id="Festival_SpiritsEve_Pierre",
    ),
    ActiveFestivalDef(
        id="winter8",
        name="Festival of Ice",
        season="winter",
        day=8,
        location="Forest",
        start_time=900,
        end_time=1400,
        y1_map="Forest-IceFestival",
        y2_map="Forest-IceFestival2",
        has_main_event=True,
        main_event_layer="Main-Event",
        has_main_event_y2_script=True,
        shop_id="Festival_FestivalOfIce_TravelingMerchant",
        post_event_keys=("afterIceFishing",),
    ),
    ActiveFestivalDef(
        id="winter25",
        name="Feast of the Winter Star",
        season="winter",
        day=25,
        location="Town",
        start_time=900,
        end_time=1400,
        y1_map="Town-Christmas",
        y2_map="Town-Christmas2",
        has_main_event=False,
        main_event_layer="",
        has_main_event_y2_script=False,
        shop_id="Festival_FeastOfTheWinterStar_Pierre",
        post_event_keys=("secretSanta",),
    ),
)
ACTIVE_FESTIVAL_BY_ID: dict[str, ActiveFestivalDef] = {item.id: item for item in ACTIVE_FESTIVAL_DEFS}
_ACTIVE_FESTIVAL_ORDER: dict[str, int] = {item.id: idx for idx, item in enumerate(ACTIVE_FESTIVAL_DEFS)}


@dataclass(frozen=True)
class PassiveFestivalDef:
    id: str
    name: str
    season: Season
    start_day: int
    end_day: int
    start_time: int
    target_location: str
    preview_map: str
    overlay_map: str
    condition: str

    @property
    def num_days(self) -> int:
        return self.end_day - self.start_day + 1


PASSIVE_FESTIVAL_DEFS: tuple[PassiveFestivalDef, ...] = (
    PassiveFestivalDef(
        id="DesertFestival",
        name="Desert Festival",
        season="spring",
        start_day=15,
        end_day=17,
        start_time=1000,
        target_location="Desert",
        preview_map="Desert-Festival",
        overlay_map="",
        condition="LOCATION_ACCESSIBLE Desert",
    ),
    PassiveFestivalDef(
        id="TroutDerby",
        name="Trout Derby",
        season="summer",
        start_day=20,
        end_day=21,
        start_time=610,
        target_location="Forest",
        preview_map="Forest",
        overlay_map="Forest_FishingDerby",
        condition="",
    ),
    PassiveFestivalDef(
        id="SquidFest",
        name="SquidFest",
        season="winter",
        start_day=12,
        end_day=13,
        start_time=610,
        target_location="Beach",
        preview_map="Beach",
        overlay_map="Beach_SquidFest",
        condition="",
    ),
    PassiveFestivalDef(
        id="NightMarket",
        name="Night Market",
        season="winter",
        start_day=15,
        end_day=17,
        start_time=1700,
        target_location="Beach",
        preview_map="Beach-NightMarket",
        overlay_map="",
        condition="",
    ),
)
PASSIVE_FESTIVAL_BY_ID: dict[str, PassiveFestivalDef] = {item.id: item for item in PASSIVE_FESTIVAL_DEFS}


# === Core Domain Models ===

@dataclass(frozen=True)
class FriendshipGate:
    """Stardew ``NOT friendship <npc> <hearts>`` gate (checked in whole hearts)."""

    npc: str
    hearts: int


@dataclass(frozen=True)
class ScheduleStop:
    id: str
    time_mode: TimeMode = "depart"
    time: int = 610
    stop_kind: StopKind = "location"
    location: str = "Town"
    x: int = 0
    y: int = 0
    facing: Facing = "down"
    behavior_kind: BehaviorKind = "stand"
    square_w: int = 3
    square_h: int = 3
    square_facing: str = ""
    animation_clip_id: str = ""
    animation_key: str = ""
    island_attire_action: IslandAttireAction = ""
    dialogue_key: str = ""
    dialogue_text: str = ""
    omit_map: bool = False
    note: str = ""


@dataclass(frozen=True)
class ScheduleRule:
    id: str
    name: str
    enabled: bool = True
    trigger_kind: RuleTriggerKind = "season"
    season: Season = "spring"
    weekday: Weekday = "Mon"
    day: int = 1
    hearts: int = 0
    rain_variant: RainVariant = "rain"
    passive_festival_id: str = ""
    passive_festival_day: int = 0
    married: bool = False
    custom_key: str = ""
    mail_flag: str = ""
    mail_else_goto: str = ""
    not_friendship: tuple[FriendshipGate, ...] = ()
    goto_target: str = ""
    cp_conditions: dict[str, Any] = field(default_factory=dict)
    stops: tuple[ScheduleStop, ...] = ()
    raw_key_override: str = ""

    def resolved_schedule_key(self) -> str:
        """Return the exact Stardew Valley 1.6 schedule dictionary key for this rule."""
        override = self.raw_key_override.strip()
        if override:
            return override
        kind = self.trigger_kind
        if kind == "season":
            return self.season
        if kind == "weekday":
            return self.weekday
        if kind == "season_weekday":
            return f"{self.season}_{self.weekday}"
        if kind == "weekday_hearts":
            return f"{self.weekday}_{self.hearts}"
        if kind == "season_weekday_hearts":
            return f"{self.season}_{self.weekday}_{self.hearts}"
        if kind == "day_of_month":
            return str(self.day)
        if kind == "day_hearts":
            return f"{self.day}_{self.hearts}"
        if kind == "season_day":
            return f"{self.season}_{self.day}"
        if kind == "rain":
            return self.rain_variant
        if kind == "green_rain_y1":
            return "GreenRain"
        if kind == "passive_festival":
            fid = self.passive_festival_id.strip()
            if not fid:
                return ""
            return f"{fid}_{self.passive_festival_day}" if self.passive_festival_day > 0 else fid
        if kind == "marriage_weekday":
            return f"marriage_{self.weekday}"
        if kind == "marriage_season_day":
            return f"marriage_{self.season}_{self.day}"
        if kind == "marriage_passive_festival":
            fid = self.passive_festival_id.strip()
            if not fid:
                return ""
            return f"marriage_{fid}_{self.passive_festival_day}" if self.passive_festival_day > 0 else f"marriage_{fid}"
        if kind == "marriage_job":
            return "marriageJob"
        if kind == "default_fallback":
            return "default"
        if kind == "named":
            return self.custom_key.strip()
        return ""

    def priority_tier(self) -> int:
        """Return Stardew 1.6 priority tier (0=CP When, 1..15=native order, 16=named/default)."""
        return _TRIGGER_PRIORITY_TIER.get(self.trigger_kind, 16)


@dataclass(frozen=True)
class LocationReplacement:
    """Stardew ``<source_location>_Replacement`` fallback tile."""

    source_location: str
    target_location: str
    x: int
    y: int
    facing: Facing = "down"


@dataclass(frozen=True)
class PatrolStep:
    """One step in a festival ``advancedMove`` patrol."""

    kind: Literal["move", "pause"]
    dx: int = 0
    dy: int = 0
    facing: Facing = "down"
    duration_ms: int = 2000


@dataclass(frozen=True)
class FestivalStagingAction:
    id: str
    kind: StagingActionKind
    phase: StagingPhase = "set_up"
    clip_id: str = ""
    frame: int = 0
    frames: tuple[int, ...] = ()
    frame_ms: int = 200
    loop: bool = True
    flip: bool = False
    dx: int = 0
    dy: int = 0
    facing: Facing = "down"
    offset_x: int = 0
    offset_y: int = 0
    extend_w: int = 0
    extend_h: int = 0
    reset_extend: bool = False
    emote_id: int = 32
    duration_ms: int = 400
    patrol_steps: tuple[PatrolStep, ...] = ()
    sprite_asset: str = ""
    temp_actor_asset_id: str = ""
    x: int = 0
    y: int = 0
    continue_flag: bool = True
    post_event_key: str = ""


@dataclass(frozen=True)
class FestivalSpot:
    x: int = 0
    y: int = 0
    facing: Facing = "down"
    staging: tuple[FestivalStagingAction, ...] = ()


@dataclass(frozen=True)
class FestivalYearPlan:
    setup: FestivalSpot | None = None
    main_event: FestivalSpot | None = None
    dialogue: str = ""
    spouse_dialogue: str = ""
    roommate_dialogue: str = ""
    extra_dialogue: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ActiveFestivalEntry:
    festival_id: str
    attends: bool = False
    year1: FestivalYearPlan = field(default_factory=FestivalYearPlan)
    year2_override: bool = False
    year2: FestivalYearPlan = field(default_factory=FestivalYearPlan)

    def resolved_year2(self) -> FestivalYearPlan:
        return self.year2 if self.year2_override else self.year1


@dataclass(frozen=True)
class DesertVendorShopItem:
    item_id: str
    price: int = 10
    stock: int = 1
    condition: str = ""


@dataclass(frozen=True)
class SpecialDaysPlan:
    flower_dance_can_dance: bool | None = None
    flower_dance_accept: str = ""
    flower_dance_accept_spouse: str = ""
    flower_dance_accept_roommate: str = ""
    flower_dance_decline: str = ""
    winter_star_participant: str = "auto"
    winter_star_gifts: tuple[str, ...] = ()
    winter_star_give_before: str = ""
    winter_star_give_after: str = ""
    winter_star_give_before_spouse: str = ""
    winter_star_give_after_spouse: str = ""
    winter_star_receive_gift: str = ""
    winter_star_extra_dialogue: dict[str, str] = field(default_factory=dict)
    green_rain_dialogue_y1: str = ""
    green_rain_dialogue_y2: str = ""
    green_rain_finished_dialogue: str = ""
    can_visit_island: str = "auto"
    resort_dialogues: dict[str, str] = field(default_factory=dict)
    desert_vendor_enabled: bool = False
    desert_vendor_items: tuple[DesertVendorShopItem, ...] = ()
    passive_festival_dialogues: dict[str, str] = field(default_factory=dict)
    patio_dialogue: str = ""
    home_facing: Facing = "down"
    extra_homes: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class RoutinePack:
    version: Literal[2] = 2
    rules: tuple[ScheduleRule, ...] = ()
    location_replacements: tuple[LocationReplacement, ...] = ()
    festivals: dict[str, ActiveFestivalEntry] = field(default_factory=dict)
    special_days: SpecialDaysPlan = field(default_factory=SpecialDaysPlan)
    extra: dict[str, Any] = field(default_factory=dict)

    def get_rule(self, rule_id: str | None) -> ScheduleRule | None:
        if not rule_id:
            return None
        return next((rule for rule in self.rules if rule.id == rule_id), None)

    def rule_by_key(self, schedule_key: str) -> ScheduleRule | None:
        target = schedule_key.casefold()
        return next((rule for rule in self.rules if rule.resolved_schedule_key().casefold() == target), None)

    def get_festival(self, festival_id: str) -> ActiveFestivalEntry:
        return self.festivals.get(festival_id, ActiveFestivalEntry(festival_id=festival_id))


# === Grouping & Human Summaries ===

def rule_group_name(rule: ScheduleRule) -> RuleGroupName:
    """Group a rule into everyday, single_overrides, married_overrides, passive_festivals, special, or subroutines."""
    return _TRIGGER_GROUP.get(rule.trigger_kind, "special")


def _cp_conditions_summary(cp_conditions: dict[str, Any]) -> str:
    if not cp_conditions:
        return "Conditional override"
    parts: list[str] = []
    season = cp_conditions.get("season")
    if isinstance(season, str) and season and season != "any":
        parts.append(season.title())
    weather = cp_conditions.get("weather")
    if isinstance(weather, str) and weather and weather != "any":
        parts.append(weather.title())
    weekday = cp_conditions.get("weekday")
    if isinstance(weekday, str) and weekday and weekday != "any":
        parts.append(WEEKDAY_NAMES.get(weekday, weekday))
    rel = cp_conditions.get("relationship")
    if isinstance(rel, str) and rel and rel != "any":
        parts.append(rel.title())
    hearts = cp_conditions.get("min_hearts")
    if type(hearts) is int and hearts > 0:
        parts.append(f"{hearts}+ hearts")
    upgrade = cp_conditions.get("min_house_upgrade")
    if type(upgrade) is int and upgrade > 0:
        parts.append(f"House upgrade {upgrade}+")
    after_ev = cp_conditions.get("after_event_id")
    if isinstance(after_ev, str) and after_ev:
        parts.append(f"After event {after_ev}")
    known = {"season", "weather", "weekday", "relationship", "min_hearts", "min_house_upgrade", "after_event_id"}
    for key in sorted(k for k in cp_conditions if k not in known):
        parts.append(f"{key}={cp_conditions[key]}")
    return "Conditional override: " + ", ".join(parts) if parts else "Conditional override"


def human_rule_summary(rule: ScheduleRule) -> str:
    """Return a concise plain-English summary of when a schedule rule applies."""
    kind = rule.trigger_kind
    season_label = rule.season.title()
    weekday_label = WEEKDAY_NAMES.get(rule.weekday, rule.weekday)
    fest_def = PASSIVE_FESTIVAL_BY_ID.get(rule.passive_festival_id)
    fest_label = fest_def.name if fest_def is not None else (rule.passive_festival_id or "Passive festival")

    if kind == "season":
        base = f"{season_label} everyday"
    elif kind == "weekday":
        base = f"Every {weekday_label}"
    elif kind == "season_weekday":
        base = f"{season_label} {weekday_label}s"
    elif kind == "weekday_hearts":
        base = f"Every {weekday_label} ({rule.hearts}+ hearts)"
    elif kind == "season_weekday_hearts":
        base = f"{season_label} {weekday_label}s ({rule.hearts}+ hearts)"
    elif kind == "day_of_month":
        base = f"Day {rule.day} of each season"
    elif kind == "day_hearts":
        base = f"Day {rule.day} ({rule.hearts}+ hearts)"
    elif kind == "season_day":
        base = f"{season_label} {rule.day}"
    elif kind == "rain":
        base = "Rainy day (50% alternate)" if rule.rain_variant == "rain2" else "Rainy day"
    elif kind == "green_rain_y1":
        base = "Green Rain (Year 1)"
    elif kind == "passive_festival":
        base = f"{fest_label} Day {rule.passive_festival_day}" if rule.passive_festival_day > 0 else fest_label
    elif kind == "marriage_weekday":
        base = f"Married {weekday_label}s"
    elif kind == "marriage_season_day":
        base = f"Married on {season_label} {rule.day}"
    elif kind == "marriage_passive_festival":
        if rule.passive_festival_day > 0:
            base = f"Married {fest_label} Day {rule.passive_festival_day}"
        else:
            base = f"Married {fest_label}"
    elif kind == "marriage_job":
        base = "Married workday (marriageJob)"
    elif kind == "default_fallback":
        base = "Fallback / bed target (default)"
    elif kind == "named":
        key = rule.custom_key.strip()
        base = f"Helper routine: {key}" if key else "Helper routine"
    else:
        base = _cp_conditions_summary(rule.cp_conditions)

    qualifiers: list[str] = []
    if rule.mail_flag:
        qualifiers.append(f"requires mail {rule.mail_flag}")
    if rule.not_friendship:
        gates = ", ".join(f"{gate.npc} < {gate.hearts}h" for gate in rule.not_friendship)
        qualifiers.append(gates)
    if rule.goto_target:
        qualifiers.append(f"GOTO {rule.goto_target}")
    if qualifiers:
        return f"{base} ({'; '.join(qualifiers)})"
    return base


# === Constructors ===

def new_routine_pack() -> RoutinePack:
    """Create a fresh RoutinePack pre-seeded with all 8 canonical active festival slots."""
    return RoutinePack(
        version=2,
        rules=(),
        location_replacements=(),
        festivals={item.id: ActiveFestivalEntry(festival_id=item.id) for item in ACTIVE_FESTIVAL_DEFS},
        special_days=SpecialDaysPlan(),
    )


def new_schedule_stop(**kwargs: Any) -> ScheduleStop:
    """Create a new ScheduleStop with generated UUID and sensible mode defaults."""
    params = dict(kwargs)
    params.setdefault("id", str(uuid.uuid4()))
    if params.get("time_mode") == "start_of_day" and "time" not in params:
        params["time"] = 0
    if params.get("stop_kind") == "bed" and "location" not in params:
        params["location"] = "bed"
    return ScheduleStop(**params)


def new_schedule_rule(trigger_kind: RuleTriggerKind = "season", **kwargs: Any) -> ScheduleRule:
    """Create a new ScheduleRule with generated UUID and auto-generated default name."""
    if trigger_kind not in RULE_TRIGGER_KINDS:
        raise RoutineValidationError(f"Unsupported trigger_kind: {trigger_kind!r}.")
    params = dict(kwargs)
    params.setdefault("id", str(uuid.uuid4()))
    if trigger_kind in _MARRIED_TRIGGERS:
        params.setdefault("married", True)
    explicit_name = "name" in params and bool(str(params["name"]).strip())
    if not explicit_name:
        params["name"] = ""
    rule = ScheduleRule(trigger_kind=trigger_kind, **params)
    if not explicit_name:
        return ScheduleRule(
            id=rule.id,
            name=human_rule_summary(rule)[:120],
            enabled=rule.enabled,
            trigger_kind=rule.trigger_kind,
            season=rule.season,
            weekday=rule.weekday,
            day=rule.day,
            hearts=rule.hearts,
            rain_variant=rule.rain_variant,
            passive_festival_id=rule.passive_festival_id,
            passive_festival_day=rule.passive_festival_day,
            married=rule.married,
            custom_key=rule.custom_key,
            mail_flag=rule.mail_flag,
            mail_else_goto=rule.mail_else_goto,
            not_friendship=rule.not_friendship,
            goto_target=rule.goto_target,
            cp_conditions=rule.cp_conditions,
            stops=rule.stops,
            raw_key_override=rule.raw_key_override,
        )
    return rule


# === Detection, Boundary Validation, Parsing & Serialization ===

def is_v2_routine(raw: Any) -> bool:
    """True when ``raw`` is a RoutinePack or v2 routine dict (or a character dict containing one)."""
    if isinstance(raw, RoutinePack):
        return True
    if not isinstance(raw, dict):
        return False
    if raw.get("version") == 2:
        return True
    nested = raw.get("routine")
    return isinstance(nested, RoutinePack) or (isinstance(nested, dict) and nested.get("version") == 2)


def _validate_staging_action(raw: Any, prefix: str, add) -> None:
    if not isinstance(raw, dict):
        add(prefix, "Each festival staging action must be an object.")
        return
    kind = raw.get("kind")
    if kind not in STAGING_ACTION_KINDS:
        add(f"{prefix}.kind", "Unsupported staging action kind.")
    phase = raw.get("phase", "set_up")
    if phase not in STAGING_PHASES:
        add(f"{prefix}.phase", "Phase must be set_up, main_event, or post_event.")
    if "frame" in raw and (type(raw["frame"]) is not int or not 0 <= raw["frame"] <= 4096):
        add(f"{prefix}.frame", "Frame index must be an integer from 0 to 4096.")
    if "frames" in raw:
        frames = raw["frames"]
        if not isinstance(frames, list) or len(frames) > 256 or any(type(f) is not int or not 0 <= f <= 4096 for f in frames):
            add(f"{prefix}.frames", "Frames must be a list of non-negative integers.")
    if "frame_ms" in raw and (type(raw["frame_ms"]) is not int or not 16 <= raw["frame_ms"] <= 60000):
        add(f"{prefix}.frame_ms", "frame_ms must be between 16 and 60000.")
    if "duration_ms" in raw and (type(raw["duration_ms"]) is not int or not 0 <= raw["duration_ms"] <= 60000):
        add(f"{prefix}.duration_ms", "duration_ms must be between 0 and 60000.")
    for coord in ("x", "y"):
        if coord in raw and (type(raw[coord]) is not int or not 0 <= raw[coord] <= 4095):
            add(f"{prefix}.{coord}", f"{coord} must be an integer from 0 to 4095.")
    for delta in ("dx", "dy"):
        if delta in raw and (type(raw[delta]) is not int or not -256 <= raw[delta] <= 256):
            add(f"{prefix}.{delta}", f"{delta} must be an integer from -256 to 256.")
    for off in ("offset_x", "offset_y", "extend_w", "extend_h"):
        if off in raw and (type(raw[off]) is not int or not -512 <= raw[off] <= 512):
            add(f"{prefix}.{off}", f"{off} must be an integer from -512 to 512.")
    if "facing" in raw and raw["facing"] not in FACINGS:
        add(f"{prefix}.facing", "Facing must be up, right, down, or left.")
    if "patrol_steps" in raw:
        steps = raw["patrol_steps"]
        if not isinstance(steps, list) or len(steps) > 128:
            add(f"{prefix}.patrol_steps", "patrol_steps must be a list of up to 128 steps.")
        else:
            for s_idx, step in enumerate(steps):
                sp = f"{prefix}.patrol_steps.{s_idx}"
                if not isinstance(step, dict) or step.get("kind") not in PATROL_STEP_KINDS:
                    add(sp, "Each patrol step must have kind 'move' or 'pause'.")


def _validate_festival_spot(raw: Any, prefix: str, add) -> None:
    if raw is None:
        return
    if not isinstance(raw, dict):
        add(prefix, "Festival spot must be an object or null.")
        return
    for coord in ("x", "y"):
        val = raw.get(coord, 0)
        if type(val) is not int or not 0 <= val <= 4095:
            add(f"{prefix}.{coord}", f"Festival spot {coord} must be an integer from 0 to 4095.")
    facing = raw.get("facing", "down")
    if facing not in FACINGS:
        add(f"{prefix}.facing", "Festival spot facing must be up, right, down, or left.")
    staging = raw.get("staging", [])
    if not isinstance(staging, list) or len(staging) > 64:
        add(f"{prefix}.staging", "Festival staging must be a list of up to 64 actions.")
    else:
        for idx, act in enumerate(staging):
            _validate_staging_action(act, f"{prefix}.staging.{idx}", add)


def _validate_festival_year_plan(raw: Any, prefix: str, add) -> None:
    if raw is None:
        return
    if not isinstance(raw, dict):
        add(prefix, "Festival year plan must be an object.")
        return
    _validate_festival_spot(raw.get("setup"), f"{prefix}.setup", add)
    _validate_festival_spot(raw.get("main_event"), f"{prefix}.main_event", add)
    for field_name in ("dialogue", "spouse_dialogue", "roommate_dialogue"):
        if field_name in raw and not _valid_text(raw[field_name], 4000):
            add(f"{prefix}.{field_name}", f"{field_name} must be valid text.")
    extra_dlg = raw.get("extra_dialogue", {})
    if extra_dlg is not None:
        if not isinstance(extra_dlg, dict) or len(extra_dlg) > 64:
            add(f"{prefix}.extra_dialogue", "extra_dialogue must be a mapping of up to 64 lines.")
        else:
            for k, v in extra_dlg.items():
                if not _valid_text(k, 120) or not _valid_text(v, 4000):
                    add(f"{prefix}.extra_dialogue.{k}", "Invalid extra festival dialogue entry.")


def routine_structure_issues(raw: Any) -> list[dict[str, str]]:
    """Validate raw routine JSON at persistence boundaries."""
    issues: list[dict[str, str]] = []
    if isinstance(raw, RoutinePack):
        return issues

    def add(field_path: str, message: str) -> None:
        issues.append({
            "level": "error",
            "field": "routine" + ("." + field_path if field_path else ""),
            "message": message,
        })

    if not isinstance(raw, dict):
        add("", "routine must be a JSON object.")
        return issues
    if raw.get("version") != 2:
        add("version", "routine.version must be 2.")

    # Rules
    rules = raw.get("rules", [])
    if not isinstance(rules, list) or len(rules) > 128:
        add("rules", "rules must be a list of up to 128 schedule rules.")
    else:
        seen_ids: set[str] = set()
        for r_idx, rule in enumerate(rules):
            rp = f"rules.{r_idx}"
            if not isinstance(rule, dict):
                add(rp, "Each schedule rule must be an object.")
                continue
            rid = rule.get("id")
            if not isinstance(rid, str) or not rid or not _valid_text(rid, 100) or rid in seen_ids:
                add(f"{rp}.id", "Each schedule rule needs a unique nonempty text ID.")
            else:
                seen_ids.add(rid)
            if "name" in rule and not _valid_text(rule["name"], 120):
                add(f"{rp}.name", "Rule name must be text up to 120 characters.")
            if "enabled" in rule and type(rule["enabled"]) is not bool:
                add(f"{rp}.enabled", "enabled must be true or false.")
            trig = rule.get("trigger_kind", "season")
            if trig not in RULE_TRIGGER_KINDS:
                add(f"{rp}.trigger_kind", f"Unsupported trigger_kind {trig!r}.")
            if "season" in rule and rule["season"] not in SEASONS:
                add(f"{rp}.season", "season must be spring, summer, fall, or winter.")
            if "weekday" in rule and rule["weekday"] not in WEEKDAYS:
                add(f"{rp}.weekday", "weekday must be Mon..Sun.")
            if "day" in rule and (type(rule["day"]) is not int or not 1 <= rule["day"] <= 28):
                add(f"{rp}.day", "day must be an integer from 1 to 28.")
            if "hearts" in rule and (type(rule["hearts"]) is not int or not 0 <= rule["hearts"] <= 14):
                add(f"{rp}.hearts", "hearts must be an integer from 0 to 14.")
            if "rain_variant" in rule and rule["rain_variant"] not in RAIN_VARIANTS:
                add(f"{rp}.rain_variant", "rain_variant must be rain or rain2.")
            if "passive_festival_day" in rule and (type(rule["passive_festival_day"]) is not int or not 0 <= rule["passive_festival_day"] <= 28):
                add(f"{rp}.passive_festival_day", "passive_festival_day must be 0..28.")
            if "not_friendship" in rule:
                gates = rule["not_friendship"]
                if not isinstance(gates, list) or len(gates) > 16:
                    add(f"{rp}.not_friendship", "not_friendship must be a list of up to 16 gates.")
                else:
                    for g_idx, g in enumerate(gates):
                        if not isinstance(g, dict) or not _valid_text(g.get("npc", ""), 80) or type(g.get("hearts")) is not int or not 0 <= g["hearts"] <= 14:
                            add(f"{rp}.not_friendship.{g_idx}", "Each friendship gate needs an NPC name and hearts (0..14).")
            stops = rule.get("stops", [])
            if not isinstance(stops, list) or len(stops) > 100:
                add(f"{rp}.stops", "stops must be a list of up to 100 stops.")
            else:
                for s_idx, stop in enumerate(stops):
                    sp = f"{rp}.stops.{s_idx}"
                    if not isinstance(stop, dict):
                        add(sp, "Each stop must be an object.")
                        continue
                    tmode = stop.get("time_mode", "depart")
                    if tmode not in TIME_MODES:
                        add(f"{sp}.time_mode", "time_mode must be depart, arrive, or start_of_day.")
                    tval = stop.get("time", 610)
                    if not _valid_clock_int(tval, allow_zero=(tmode == "start_of_day")):
                        add(f"{sp}.time", "Stop time must be a valid 10-minute Stardew time (600..2600, or 0 for start_of_day).")
                    skind = stop.get("stop_kind", "location")
                    if skind not in STOP_KINDS:
                        add(f"{sp}.stop_kind", "stop_kind must be location or bed.")
                    if "facing" in stop and stop["facing"] not in FACINGS:
                        add(f"{sp}.facing", "facing must be up, right, down, or left.")
                    if "behavior_kind" in stop and stop["behavior_kind"] not in BEHAVIOR_KINDS:
                        add(f"{sp}.behavior_kind", "Invalid behavior_kind.")
                    for coord in ("x", "y"):
                        if coord in stop and (type(stop[coord]) is not int or not 0 <= stop[coord] <= 4095):
                            add(f"{sp}.{coord}", f"{coord} must be an integer from 0 to 4095.")
                    for dim in ("square_w", "square_h"):
                        if dim in stop and (type(stop[dim]) is not int or not 1 <= stop[dim] <= 30):
                            add(f"{sp}.{dim}", f"{dim} must be an integer from 1 to 30.")
                    if "animation_key" in stop and stop["animation_key"] and (not isinstance(stop["animation_key"], str) or not _SAFE_ANIM_KEY.fullmatch(stop["animation_key"])):
                        add(f"{sp}.animation_key", "animation_key must use 1–64 ASCII letters, digits, or underscores.")
                    if "dialogue_text" in stop and not _valid_text(stop["dialogue_text"], 4000):
                        add(f"{sp}.dialogue_text", "dialogue_text must be valid text.")

    # Location replacements
    reps = raw.get("location_replacements", [])
    if not isinstance(reps, list) or len(reps) > 64:
        add("location_replacements", "location_replacements must be a list of up to 64 entries.")
    else:
        for idx, rep in enumerate(reps):
            rp = f"location_replacements.{idx}"
            if not isinstance(rep, dict):
                add(rp, "Each location replacement must be an object.")
                continue
            if not _valid_text(rep.get("source_location", ""), 80) or not _valid_text(rep.get("target_location", ""), 80):
                add(rp, "Replacement requires source_location and target_location.")
            for coord in ("x", "y"):
                if coord in rep and (type(rep[coord]) is not int or not 0 <= rep[coord] <= 4095):
                    add(f"{rp}.{coord}", f"{coord} must be an integer from 0 to 4095.")
            if "facing" in rep and rep["facing"] not in FACINGS:
                add(f"{rp}.facing", "facing must be up, right, down, or left.")

    # Festivals
    fests = raw.get("festivals", {})
    if not isinstance(fests, dict) or len(fests) > 64:
        add("festivals", "festivals must be a mapping of festival IDs.")
    else:
        for fid, entry in fests.items():
            fp = f"festivals.{fid}"
            if not isinstance(fid, str) or not _SAFE_FESTIVAL_ID.fullmatch(fid):
                add(fp, "Invalid festival ID.")
                continue
            if not isinstance(entry, dict):
                add(fp, "Each festival entry must be an object.")
                continue
            if "attends" in entry and type(entry["attends"]) is not bool:
                add(f"{fp}.attends", "attends must be true or false.")
            if "year2_override" in entry and type(entry["year2_override"]) is not bool:
                add(f"{fp}.year2_override", "year2_override must be true or false.")
            _validate_festival_year_plan(entry.get("year1"), f"{fp}.year1", add)
            _validate_festival_year_plan(entry.get("year2"), f"{fp}.year2", add)

    # Special days
    sd = raw.get("special_days", {})
    if sd is not None and not isinstance(sd, dict):
        add("special_days", "special_days must be an object.")
    elif isinstance(sd, dict):
        if "home_facing" in sd and sd["home_facing"] not in FACINGS:
            add("special_days.home_facing", "home_facing must be up, right, down, or left.")
        if "flower_dance_can_dance" in sd and sd["flower_dance_can_dance"] is not None and type(sd["flower_dance_can_dance"]) is not bool:
            add("special_days.flower_dance_can_dance", "flower_dance_can_dance must be true, false, or null.")
        if "desert_vendor_enabled" in sd and type(sd["desert_vendor_enabled"]) is not bool:
            add("special_days.desert_vendor_enabled", "desert_vendor_enabled must be true or false.")
        if "desert_vendor_items" in sd:
            items = sd["desert_vendor_items"]
            if not isinstance(items, list) or len(items) > 64:
                add("special_days.desert_vendor_items", "desert_vendor_items must be a list of up to 64 items.")
            else:
                for idx, it in enumerate(items):
                    if not isinstance(it, dict) or not _valid_text(it.get("item_id", ""), 120):
                        add(f"special_days.desert_vendor_items.{idx}", "Each vendor item needs an item_id.")
        if "extra_homes" in sd and (not isinstance(sd["extra_homes"], list) or len(sd["extra_homes"]) > 32):
            add("special_days.extra_homes", "extra_homes must be a list of up to 32 homes.")

    return issues


def _parse_staging_action(raw: dict[str, Any]) -> FestivalStagingAction:
    steps = tuple(
        PatrolStep(
            kind=s["kind"],
            dx=int(s.get("dx", 0)),
            dy=int(s.get("dy", 0)),
            facing=s.get("facing", "down"),
            duration_ms=int(s.get("duration_ms", 2000)),
        )
        for s in raw.get("patrol_steps", ())
        if isinstance(s, dict)
    )
    return FestivalStagingAction(
        id=str(raw.get("id") or uuid.uuid4()),
        kind=raw["kind"],
        phase=raw.get("phase", "set_up"),
        clip_id=str(raw.get("clip_id", "") or ""),
        frame=int(raw.get("frame", 0)),
        frames=tuple(int(f) for f in raw.get("frames", ())),
        frame_ms=int(raw.get("frame_ms", 200)),
        loop=bool(raw.get("loop", True)),
        flip=bool(raw.get("flip", False)),
        dx=int(raw.get("dx", 0)),
        dy=int(raw.get("dy", 0)),
        facing=raw.get("facing", "down"),
        offset_x=int(raw.get("offset_x", 0)),
        offset_y=int(raw.get("offset_y", 0)),
        extend_w=int(raw.get("extend_w", 0)),
        extend_h=int(raw.get("extend_h", 0)),
        reset_extend=bool(raw.get("reset_extend", False)),
        emote_id=int(raw.get("emote_id", 32)),
        duration_ms=int(raw.get("duration_ms", 400)),
        patrol_steps=steps,
        sprite_asset=str(raw.get("sprite_asset", "") or ""),
        temp_actor_asset_id=str(raw.get("temp_actor_asset_id", "") or ""),
        x=int(raw.get("x", 0)),
        y=int(raw.get("y", 0)),
        continue_flag=bool(raw.get("continue_flag", True)),
        post_event_key=str(raw.get("post_event_key", "") or ""),
    )


def _parse_festival_spot(raw: dict[str, Any] | None) -> FestivalSpot | None:
    if not isinstance(raw, dict):
        return None
    return FestivalSpot(
        x=int(raw.get("x", 0)),
        y=int(raw.get("y", 0)),
        facing=raw.get("facing", "down"),
        staging=tuple(_parse_staging_action(a) for a in raw.get("staging", ()) if isinstance(a, dict)),
    )


def _parse_festival_year_plan(raw: dict[str, Any] | None) -> FestivalYearPlan:
    if not isinstance(raw, dict):
        return FestivalYearPlan()
    extra = {str(k): str(v) for k, v in (raw.get("extra_dialogue") or {}).items()}
    return FestivalYearPlan(
        setup=_parse_festival_spot(raw.get("setup")),
        main_event=_parse_festival_spot(raw.get("main_event")),
        dialogue=str(raw.get("dialogue", "") or ""),
        spouse_dialogue=str(raw.get("spouse_dialogue", "") or ""),
        roommate_dialogue=str(raw.get("roommate_dialogue", "") or ""),
        extra_dialogue=extra,
    )


def parse_routine(raw: RoutinePack | dict[str, Any] | None) -> RoutinePack:
    """Parse and validate a raw JSON dict into an immutable RoutinePack."""
    if raw is None:
        return new_routine_pack()
    if isinstance(raw, RoutinePack):
        return raw
    issues = routine_structure_issues(raw)
    if issues:
        raise RoutineValidationError(issues)

    rules: list[ScheduleRule] = []
    for r in raw.get("rules", ()):
        stops = tuple(
            ScheduleStop(
                id=str(s.get("id") or uuid.uuid4()),
                time_mode=s.get("time_mode", "depart"),
                time=int(s.get("time", 0 if s.get("time_mode") == "start_of_day" else 610)),
                stop_kind=s.get("stop_kind", "bed" if str(s.get("location", "")).casefold() == "bed" else "location"),
                location=str(s.get("location", "Town") or ""),
                x=int(s.get("x", 0)),
                y=int(s.get("y", 0)),
                facing=s.get("facing", "down"),
                behavior_kind=s.get("behavior_kind", "stand"),
                square_w=int(s.get("square_w", 3)),
                square_h=int(s.get("square_h", 3)),
                square_facing=str(s.get("square_facing", "") or ""),
                animation_clip_id=str(s.get("animation_clip_id", "") or ""),
                animation_key=str(s.get("animation_key", "") or ""),
                island_attire_action=s.get("island_attire_action", ""),
                dialogue_key=str(s.get("dialogue_key", "") or ""),
                dialogue_text=str(s.get("dialogue_text", "") or ""),
                omit_map=bool(s.get("omit_map", False)),
                note=str(s.get("note", "") or ""),
            )
            for s in r.get("stops", ())
        )
        gates = tuple(
            FriendshipGate(npc=str(g["npc"]), hearts=int(g["hearts"]))
            for g in r.get("not_friendship", ())
        )
        rules.append(ScheduleRule(
            id=str(r["id"]),
            name=str(r.get("name", "") or ""),
            enabled=bool(r.get("enabled", True)),
            trigger_kind=r.get("trigger_kind", "season"),
            season=r.get("season", "spring"),
            weekday=r.get("weekday", "Mon"),
            day=int(r.get("day", 1)),
            hearts=int(r.get("hearts", 0)),
            rain_variant=r.get("rain_variant", "rain"),
            passive_festival_id=str(r.get("passive_festival_id", "") or ""),
            passive_festival_day=int(r.get("passive_festival_day", 0)),
            married=bool(r.get("married", r.get("trigger_kind") in _MARRIED_TRIGGERS)),
            custom_key=str(r.get("custom_key", "") or ""),
            mail_flag=str(r.get("mail_flag", "") or ""),
            mail_else_goto=str(r.get("mail_else_goto", "") or ""),
            not_friendship=gates,
            goto_target=str(r.get("goto_target", "") or ""),
            cp_conditions=copy.deepcopy(r.get("cp_conditions") or {}),
            stops=stops,
            raw_key_override=str(r.get("raw_key_override", "") or ""),
        ))

    replacements = tuple(
        LocationReplacement(
            source_location=str(rep["source_location"]),
            target_location=str(rep["target_location"]),
            x=int(rep.get("x", 0)),
            y=int(rep.get("y", 0)),
            facing=rep.get("facing", "down"),
        )
        for rep in raw.get("location_replacements", ())
    )

    festivals: dict[str, ActiveFestivalEntry] = {
        item.id: ActiveFestivalEntry(festival_id=item.id) for item in ACTIVE_FESTIVAL_DEFS
    }
    for fid, entry in (raw.get("festivals") or {}).items():
        festivals[fid] = ActiveFestivalEntry(
            festival_id=fid,
            attends=bool(entry.get("attends", False)),
            year1=_parse_festival_year_plan(entry.get("year1")),
            year2_override=bool(entry.get("year2_override", False)),
            year2=_parse_festival_year_plan(entry.get("year2")),
        )

    sd_raw = raw.get("special_days") or {}
    vendor_items = tuple(
        DesertVendorShopItem(
            item_id=str(it["item_id"]),
            price=int(it.get("price", 10)),
            stock=int(it.get("stock", 1)),
            condition=str(it.get("condition", "") or ""),
        )
        for it in sd_raw.get("desert_vendor_items", ())
    )
    special_days = SpecialDaysPlan(
        flower_dance_can_dance=sd_raw.get("flower_dance_can_dance", None),
        flower_dance_accept=str(sd_raw.get("flower_dance_accept", "") or ""),
        flower_dance_accept_spouse=str(sd_raw.get("flower_dance_accept_spouse", "") or ""),
        flower_dance_accept_roommate=str(sd_raw.get("flower_dance_accept_roommate", "") or ""),
        flower_dance_decline=str(sd_raw.get("flower_dance_decline", "") or ""),
        winter_star_participant=str(sd_raw.get("winter_star_participant", "auto") or "auto"),
        winter_star_gifts=tuple(str(g) for g in sd_raw.get("winter_star_gifts", ())),
        winter_star_give_before=str(sd_raw.get("winter_star_give_before", "") or ""),
        winter_star_give_after=str(sd_raw.get("winter_star_give_after", "") or ""),
        winter_star_give_before_spouse=str(sd_raw.get("winter_star_give_before_spouse", "") or ""),
        winter_star_give_after_spouse=str(sd_raw.get("winter_star_give_after_spouse", "") or ""),
        winter_star_receive_gift=str(sd_raw.get("winter_star_receive_gift", "") or ""),
        winter_star_extra_dialogue={str(k): str(v) for k, v in (sd_raw.get("winter_star_extra_dialogue") or {}).items()},
        green_rain_dialogue_y1=str(sd_raw.get("green_rain_dialogue_y1", "") or ""),
        green_rain_dialogue_y2=str(sd_raw.get("green_rain_dialogue_y2", "") or ""),
        green_rain_finished_dialogue=str(sd_raw.get("green_rain_finished_dialogue", "") or ""),
        can_visit_island=str(sd_raw.get("can_visit_island", "auto") or "auto"),
        resort_dialogues={str(k): str(v) for k, v in (sd_raw.get("resort_dialogues") or {}).items()},
        desert_vendor_enabled=bool(sd_raw.get("desert_vendor_enabled", False)),
        desert_vendor_items=vendor_items,
        passive_festival_dialogues={str(k): str(v) for k, v in (sd_raw.get("passive_festival_dialogues") or {}).items()},
        patio_dialogue=str(sd_raw.get("patio_dialogue", "") or ""),
        home_facing=sd_raw.get("home_facing", "down"),
        extra_homes=tuple(copy.deepcopy(h) for h in sd_raw.get("extra_homes", ()) if isinstance(h, dict)),
    )

    extra = {k: copy.deepcopy(v) for k, v in raw.items() if k not in _CANONICAL_PACK_KEYS}
    return RoutinePack(
        version=2,
        rules=tuple(rules),
        location_replacements=replacements,
        festivals=festivals,
        special_days=special_days,
        extra=extra,
    )


def _serialize_staging_action(a: FestivalStagingAction) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": a.id,
        "kind": a.kind,
        "phase": a.phase,
    }
    if a.clip_id:
        out["clip_id"] = a.clip_id
    if a.kind == "show_frame" or a.frame:
        out["frame"] = a.frame
    if a.frames:
        out["frames"] = list(a.frames)
    if a.kind == "animate" or a.frame_ms != 200:
        out["frame_ms"] = a.frame_ms
    if a.kind in ("animate", "advanced_move"):
        out["loop"] = a.loop
    if a.flip:
        out["flip"] = True
    if a.dx or a.dy:
        out["dx"] = a.dx
        out["dy"] = a.dy
    if a.kind in ("face_direction", "move", "add_temp_actor") or a.facing != "down":
        out["facing"] = a.facing
    if a.offset_x or a.offset_y:
        out["offset_x"] = a.offset_x
        out["offset_y"] = a.offset_y
    if a.extend_w or a.extend_h:
        out["extend_w"] = a.extend_w
        out["extend_h"] = a.extend_h
    if a.reset_extend:
        out["reset_extend"] = True
    if a.kind == "emote" or a.emote_id != 32:
        out["emote_id"] = a.emote_id
    if a.kind == "shake" or a.duration_ms != 400:
        out["duration_ms"] = a.duration_ms
    if a.patrol_steps:
        out["patrol_steps"] = [
            {
                "kind": s.kind,
                "dx": s.dx,
                "dy": s.dy,
                "facing": s.facing,
                "duration_ms": s.duration_ms,
            }
            for s in a.patrol_steps
        ]
    if a.sprite_asset:
        out["sprite_asset"] = a.sprite_asset
    if a.temp_actor_asset_id:
        out["temp_actor_asset_id"] = a.temp_actor_asset_id
    if a.kind in ("warp", "add_temp_actor") or a.x or a.y:
        out["x"] = a.x
        out["y"] = a.y
    if not a.continue_flag:
        out["continue_flag"] = False
    if a.post_event_key:
        out["post_event_key"] = a.post_event_key
    return out


def _serialize_festival_spot(spot: FestivalSpot | None) -> dict[str, Any] | None:
    if spot is None:
        return None
    out: dict[str, Any] = {
        "x": spot.x,
        "y": spot.y,
        "facing": spot.facing,
    }
    if spot.staging:
        out["staging"] = [_serialize_staging_action(a) for a in spot.staging]
    return out


def _serialize_festival_year_plan(plan: FestivalYearPlan) -> dict[str, Any]:
    out: dict[str, Any] = {
        "setup": _serialize_festival_spot(plan.setup),
        "main_event": _serialize_festival_spot(plan.main_event),
        "dialogue": plan.dialogue,
        "spouse_dialogue": plan.spouse_dialogue,
        "roommate_dialogue": plan.roommate_dialogue,
    }
    if plan.extra_dialogue:
        out["extra_dialogue"] = dict(plan.extra_dialogue)
    return out


def serialize_routine(pack: RoutinePack | dict[str, Any] | None) -> dict[str, Any]:
    """Serialize a RoutinePack into a clean JSON-safe dictionary."""
    if pack is None:
        pack = new_routine_pack()
    elif isinstance(pack, dict):
        pack = parse_routine(pack)

    out: dict[str, Any] = copy.deepcopy(pack.extra) if pack.extra else {}
    out["version"] = 2
    out["rules"] = [
        {
            "id": r.id,
            "name": r.name,
            "enabled": r.enabled,
            "trigger_kind": r.trigger_kind,
            "season": r.season,
            "weekday": r.weekday,
            "day": r.day,
            "hearts": r.hearts,
            "rain_variant": r.rain_variant,
            "passive_festival_id": r.passive_festival_id,
            "passive_festival_day": r.passive_festival_day,
            "married": r.married,
            "custom_key": r.custom_key,
            "mail_flag": r.mail_flag,
            "mail_else_goto": r.mail_else_goto,
            "not_friendship": [{"npc": g.npc, "hearts": g.hearts} for g in r.not_friendship],
            "goto_target": r.goto_target,
            "cp_conditions": copy.deepcopy(r.cp_conditions),
            "raw_key_override": r.raw_key_override,
            "stops": [
                {
                    "id": s.id,
                    "time_mode": s.time_mode,
                    "time": s.time,
                    "stop_kind": s.stop_kind,
                    "location": s.location,
                    "x": s.x,
                    "y": s.y,
                    "facing": s.facing,
                    "behavior_kind": s.behavior_kind,
                    "square_w": s.square_w,
                    "square_h": s.square_h,
                    "square_facing": s.square_facing,
                    "animation_clip_id": s.animation_clip_id,
                    "animation_key": s.animation_key,
                    "island_attire_action": s.island_attire_action,
                    "dialogue_key": s.dialogue_key,
                    "dialogue_text": s.dialogue_text,
                    "omit_map": s.omit_map,
                    "note": s.note,
                }
                for s in r.stops
            ],
        }
        for r in pack.rules
    ]
    out["location_replacements"] = [
        {
            "source_location": rep.source_location,
            "target_location": rep.target_location,
            "x": rep.x,
            "y": rep.y,
            "facing": rep.facing,
        }
        for rep in pack.location_replacements
    ]
    out["festivals"] = {
        fid: {
            "festival_id": entry.festival_id,
            "attends": entry.attends,
            "year1": _serialize_festival_year_plan(entry.year1),
            "year2_override": entry.year2_override,
            "year2": _serialize_festival_year_plan(entry.year2),
        }
        for fid, entry in sorted(
            pack.festivals.items(),
            key=lambda kv: (_ACTIVE_FESTIVAL_ORDER.get(kv[0], len(ACTIVE_FESTIVAL_DEFS)), kv[0]),
        )
    }
    sd = pack.special_days
    out["special_days"] = {
        "flower_dance_can_dance": sd.flower_dance_can_dance,
        "flower_dance_accept": sd.flower_dance_accept,
        "flower_dance_accept_spouse": sd.flower_dance_accept_spouse,
        "flower_dance_accept_roommate": sd.flower_dance_accept_roommate,
        "flower_dance_decline": sd.flower_dance_decline,
        "winter_star_participant": sd.winter_star_participant,
        "winter_star_gifts": list(sd.winter_star_gifts),
        "winter_star_give_before": sd.winter_star_give_before,
        "winter_star_give_after": sd.winter_star_give_after,
        "winter_star_give_before_spouse": sd.winter_star_give_before_spouse,
        "winter_star_give_after_spouse": sd.winter_star_give_after_spouse,
        "winter_star_receive_gift": sd.winter_star_receive_gift,
        "winter_star_extra_dialogue": dict(sd.winter_star_extra_dialogue),
        "green_rain_dialogue_y1": sd.green_rain_dialogue_y1,
        "green_rain_dialogue_y2": sd.green_rain_dialogue_y2,
        "green_rain_finished_dialogue": sd.green_rain_finished_dialogue,
        "can_visit_island": sd.can_visit_island,
        "resort_dialogues": dict(sd.resort_dialogues),
        "desert_vendor_enabled": sd.desert_vendor_enabled,
        "desert_vendor_items": [
            {
                "item_id": it.item_id,
                "price": it.price,
                "stock": it.stock,
                "condition": it.condition,
            }
            for it in sd.desert_vendor_items
        ],
        "passive_festival_dialogues": dict(sd.passive_festival_dialogues),
        "patio_dialogue": sd.patio_dialogue,
        "home_facing": sd.home_facing,
        "extra_homes": [copy.deepcopy(h) for h in sd.extra_homes],
    }
    return out
