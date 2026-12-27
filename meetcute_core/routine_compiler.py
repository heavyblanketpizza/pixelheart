"""Content Patcher 2.4+ compiler for MEETC#TE Daily Routine & Festivals Studio.

Pure Python, zero Qt dependencies. Never mutates inputs.
Compiles:
- Native Stardew 1.6 `Characters/schedules/<npc_id>` (`assets/schedule.json`) + `<Loc>_Replacement`
- `Strings/schedules/<npc_id>` (`assets/schedule_dialogue.json` + `Load` patch)
- 3/4/5/6-part `Data/animationDescriptions` + `Strings/animationDescriptions`
- All 8 Active Festivals (`Data/Festivals/<fid>`) with BOTH odd & `_y2` placements,
  `winter8` `Main-Event` hyphenation, `<npc_id>?` optional staging tokens,
  `ReplaceDelimited` injection on `loadActors Set-Up` / `MainEvent` / `Main-Event`
  and verified live post-event anchors (`afterEggHunt`, `afterIceFishing`, `secretSanta`)
- Special Days (`Data/Characters` fields, `Characters/Dialogue/<npc_id>`, `Data/Shops` Desert vendor)
- Legacy-compatible `conditional_cp` Content Patcher `When` schedule overrides
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .event_assets import AnimationClip, EventAssetPack, TempActorSheet
from .life import DAY_NAMES, new_conditions
from .routine import (
    ACTIVE_FESTIVAL_BY_ID,
    ACTIVE_FESTIVAL_DEFS,
    FACING_TO_INT,
    SEASONS,
    FestivalSpot,
    FestivalStagingAction,
    RoutinePack,
    ScheduleRule,
    ScheduleStop,
)
from .story import event_game_id


# Stardew Valley 1.6 advancedMove pause directions: NEVER 0 (0 starts a `0 dy` move pair!).
_ADV_MOVE_PAUSE_DIR: dict[str, int] = {
    "up": 4,
    "right": 1,
    "down": 2,
    "left": 3,
}

_ACTIVE_FESTIVAL_ORDER: dict[str, int] = {item.id: idx for idx, item in enumerate(ACTIVE_FESTIVAL_DEFS)}

# Verified verbatim 1x-unique live anchors across all Stardew Valley 1.6.15 festival scripts
# strictly before `end` / `playerControl`:
_POST_EVENT_SCRIPT_ANCHORS: dict[str, tuple[str, str]] = {
    "afterEggHunt": ("loadActors MainEvent", "after"),
    "afterIceFishing": ("specificTemporarySprite iceFishingCatch", "after"),
    "secretSanta": ("viewport -1000 -1000", "after"),
}

# Verified live from Stardew Valley 1.6.15 Data/Festivals/spring24.xnb `mainEvent`:
# `warpFarmers 14 30 0 3 22 1 3 26 1 7 31 0 12 31 0 18 31 0 25 29 3 right 24 25 3`
FLOWER_DANCE_WARP_FARMERS_TILES: frozenset[tuple[int, int]] = frozenset({
    (14, 30),
    (3, 22),
    (3, 26),
    (7, 31),
    (12, 31),
    (18, 31),
    (25, 29),
    (24, 25),
})

# Verified against all 8 live Stardew Valley 1.6.15 Data/Festivals/*.xnb files.
# Overwriting any of these keys via `Entries` (instead of `TextOperations`) destroys
# vanilla festival setup, actor spawning, shops, or minigame exit scripts and soft-locks festivals!
RESERVED_FESTIVAL_ENTRY_KEYS: frozenset[str] = frozenset({
    "name",
    "conditions",
    "shop",
    "showmessage",
    "set-up",
    "mainevent",
    "set-up_additionalcharacters",
    "mainevent_additionalcharacters",
    "main-event_additionalcharacters",
    "afteregghunt",
    "aftericefishing",
    "afterluausoup",
    "secretsanta",
    "abbywin",
    "dickwin",
    "otherplayerwin",
    "event.cs.1862",
    "???",
    *(f"governorreaction{i}" for i in range(7)),
})


def is_reserved_festival_entry_key(key: str) -> bool:
    """Return True if ``key`` would overwrite a reserved vanilla 1.6.15 festival script/control key."""
    if not isinstance(key, str):
        return False
    folded = key.strip().casefold()
    if not folded:
        return False
    base = folded[:-3] if folded.endswith("_y2") else folded
    return folded in RESERVED_FESTIVAL_ENTRY_KEYS or base in RESERVED_FESTIVAL_ENTRY_KEYS


def festival_reserved_entry_issues(pack: RoutinePack) -> list[dict[str, str]]:
    """Return validation errors for any festival ``extra_dialogue`` key that overwrites a vanilla script."""
    issues: list[dict[str, str]] = []
    for fid, entry in pack.festivals.items():
        if not entry.attends:
            continue
        plans: list[tuple[int, Any]] = [(1, entry.year1)]
        if entry.year2_override:
            plans.append((2, entry.resolved_year2()))
        for y_num, plan in plans:
            for ek, ev in sorted(plan.extra_dialogue.items()):
                if not str(ev or "").strip():
                    continue
                target_ek = ek if (y_num == 1 or ek.endswith("_y2")) else f"{ek}_y2"
                if is_reserved_festival_entry_key(ek) or is_reserved_festival_entry_key(target_ek):
                    issues.append({
                        "level": "error",
                        "field": f"routine.festivals.{fid}.year{y_num}.extra_dialogue.{ek}",
                        "message": (
                            f"Festival '{fid}' extra_dialogue key '{ek}' overwrites a reserved Stardew Valley 1.6 "
                            "festival cutscene/control script and would soft-lock the festival. Use an NPC-scoped "
                            "key (such as '<Npc>_y2', '<Npc>_spouse', or 'afterEggHunt_<Npc>') or morning-after dialogue."
                        ),
                    })
    return issues


def _resolve_post_event_anchor(post_key: str) -> tuple[str, str]:
    base_key = post_key[:-3] if post_key.endswith("_y2") else post_key
    return _POST_EVENT_SCRIPT_ANCHORS.get(base_key, ("end", "before"))


@dataclass(frozen=True)
class CompiledRoutine:
    schedule_entries: dict[str, str]
    schedule_strings: dict[str, str]
    animation_descriptions: dict[str, str]
    animation_strings: dict[str, str]
    patches: list[dict[str, Any]]
    files: dict[str, Any]
    npc_fields: dict[str, Any]
    dialogue_entries: dict[str, str]
    warnings: tuple[str, ...]
    marriage_dialogue_entries: dict[str, str] = field(default_factory=dict)


def _normalize_dialogue(text: str) -> str:
    return text.strip().replace("\r\n", "\n").replace("\r", "\n").replace("\n", "#$b#")


def _extract_event_id(event: Any) -> str | None:
    if isinstance(event, Mapping):
        eid = event.get("id")
        return eid if isinstance(eid, str) else None
    eid = getattr(event, "id", None)
    return eid if isinstance(eid, str) else None


def _compile_cp_when(
    cp_conditions: Mapping[str, Any],
    character: Mapping[str, Any],
    npc_id: str,
) -> dict[str, Any]:
    merged = {**new_conditions(), **cp_conditions}
    when: dict[str, Any] = {}
    if merged["season"] != "any":
        when["Season"] = merged["season"]
    if merged["weather"] != "any":
        weather_map = {
            "sunny": "Sun, Wind",
            "rainy": "Rain, Storm, GreenRain",
            "snowy": "Snow",
        }
        when["Weather |locationContext=Default"] = weather_map.get(merged["weather"], merged["weather"])
    if merged["weekday"] != "any":
        when["DayOfWeek"] = DAY_NAMES.get(merged["weekday"], merged["weekday"])
    if merged["min_hearts"]:
        when[f"Hearts:{npc_id}"] = "{{Range: " + str(merged["min_hearts"]) + ", 14}}"
    if merged["relationship"] != "any":
        rel_map = {
            "unmarried": "Unmet, Friendly, Dating, Engaged, Divorced",
            "dating": "Dating",
            "married": "Married",
        }
        when[f"Relationship:{npc_id}"] = rel_map.get(merged["relationship"], merged["relationship"])
    if merged["min_house_upgrade"]:
        when["FarmhouseUpgrade"] = "{{Range: " + str(merged["min_house_upgrade"]) + ", 3}}"
    if merged["after_event_id"]:
        target_ev_id = str(merged["after_event_id"])
        matched = next(
            (ev for ev in (character.get("events") or ()) if _extract_event_id(ev) == target_ev_id),
            None,
        )
        when["HasSeenEvent"] = event_game_id(matched, character) if matched is not None else target_ev_id

    known = {"season", "weather", "weekday", "min_hearts", "relationship", "after_event_id", "min_house_upgrade"}
    for extra_k, extra_v in sorted(cp_conditions.items()):
        if extra_k not in known and extra_v not in (None, "", "any"):
            when[extra_k] = extra_v
    return when


def compile_animation_description(
    clip: AnimationClip,
    *,
    npc_id: str = "",
) -> tuple[str, str, str] | None:
    """Compile an AnimationClip into exact Stardew 1.6 ``Data/animationDescriptions`` format.

    Returns ``(anim_key, description_value, dialogue_text)`` or ``None``.
    Format: ``<intro>/<loop>/<outro>[/<keyOrSilent>[/laying_down][/offset X Y]]``.
    """
    del npc_id
    anim_key = clip.schedule_animation_key.strip()
    if not anim_key:
        return None

    loop_frames = clip.expanded_frames()
    intro_frames = clip.expanded_intro_frames()
    outro_frames = clip.expanded_outro_frames()
    if not loop_frames and not intro_frames and not outro_frames:
        return None

    if not loop_frames:
        loop_frames = (intro_frames[-1],) if intro_frames else (outro_frames[0],)
    if not intro_frames:
        intro_frames = (loop_frames[0],)
    if not outro_frames:
        outro_frames = (intro_frames[0],)

    # Stardew's playSleepingAnimation() calls Convert.ToInt32(parts[0]) on *_sleep!
    if anim_key.lower().endswith("_sleep") and len(intro_frames) > 1:
        intro_frames = (intro_frames[0],)

    part0 = " ".join(str(f) for f in intro_frames)
    part1 = " ".join(str(f) for f in loop_frames)
    part2 = " ".join(str(f) for f in outro_frames)

    part3 = ""
    dialogue_text = ""
    if clip.schedule_dialogue_mode == "silent":
        part3 = "silent"
    elif clip.schedule_dialogue_mode == "line":
        raw_key = clip.schedule_dialogue_key.strip()
        if raw_key:
            part3 = raw_key if ":" in raw_key else f"Strings\\animationDescriptions:{raw_key}"
        else:
            part3 = f"Strings\\animationDescriptions:{anim_key}"
        if clip.schedule_dialogue_text.strip():
            dialogue_text = _normalize_dialogue(clip.schedule_dialogue_text)

    meta_parts: list[str] = []
    if clip.laying_down:
        meta_parts.append("laying_down")
    if clip.pixel_offset != (0, 0):
        ox, oy = clip.pixel_offset
        meta_parts.append(f"offset {ox} {oy}")

    if meta_parts:
        parts = [part0, part1, part2, part3, *meta_parts]
    elif part3:
        parts = [part0, part1, part2, part3]
    else:
        parts = [part0, part1, part2]

    return (anim_key, "/".join(parts), dialogue_text)


def compile_schedule_stop(
    stop: ScheduleStop,
    *,
    npc_id: str,
    rule_key: str,
    stop_index: int,
    clip_lookup: Mapping[str, AnimationClip],
    schedule_strings: dict[str, str],
    previous_location: str = "",
) -> str:
    """Compile one ScheduleStop into a Stardew Valley 1.6 schedule command segment."""
    if stop.time_mode == "start_of_day":
        time_tok = "0"
    elif stop.time_mode == "arrive":
        time_tok = f"a{stop.time}"
    else:
        time_tok = str(stop.time)

    is_bed = stop.stop_kind == "bed" or stop.location.strip().casefold() == "bed"
    if is_bed:
        tokens = [time_tok, "bed"]
    else:
        loc = stop.location.strip()
        facing_int = FACING_TO_INT.get(stop.facing, 2)
        if stop.omit_map and previous_location and (not loc or loc == previous_location):
            tokens = [time_tok, str(stop.x), str(stop.y), str(facing_int)]
        else:
            tokens = [time_tok, loc or previous_location or "Town", str(stop.x), str(stop.y), str(facing_int)]

    if stop.behavior_kind == "square":
        if stop.square_facing and stop.square_facing in FACING_TO_INT:
            tokens.append(f"square_{stop.square_w}_{stop.square_h}_{FACING_TO_INT[stop.square_facing]}")
        else:
            tokens.append(f"square_{stop.square_w}_{stop.square_h}")
    elif stop.behavior_kind == "island_attire":
        if stop.island_attire_action in ("change_beach", "change_normal"):
            tokens.append(stop.island_attire_action)
    elif stop.behavior_kind == "animation":
        anim_key = ""
        if stop.animation_clip_id and stop.animation_clip_id in clip_lookup:
            anim_key = clip_lookup[stop.animation_clip_id].schedule_animation_key.strip()
        if not anim_key:
            anim_key = stop.animation_key.strip()
        if anim_key:
            tokens.append(anim_key)

    raw_dlg_key = stop.dialogue_key.strip()
    dlg_text = _normalize_dialogue(stop.dialogue_text) if stop.dialogue_text.strip() else ""
    own_asset_cf = f"strings\\schedules\\{npc_id}".casefold()

    if raw_dlg_key:
        if ":" in raw_dlg_key:
            asset_part, entry_part = raw_dlg_key.split(":", 1)
            full_key = raw_dlg_key
            if dlg_text and asset_part.replace("/", "\\").casefold() == own_asset_cf and entry_part:
                schedule_strings[entry_part] = dlg_text
        else:
            full_key = f"Strings\\schedules\\{npc_id}:{raw_dlg_key}"
            if dlg_text:
                schedule_strings[raw_dlg_key] = dlg_text
        tokens.append(f'"{full_key}"')
    elif dlg_text:
        clean_rule = rule_key.strip() or "schedule"
        entry_key = f"{clean_rule}.{stop_index:03d}"
        full_key = f"Strings\\schedules\\{npc_id}:{entry_key}"
        schedule_strings[entry_key] = dlg_text
        tokens.append(f'"{full_key}"')

    return " ".join(tokens)


def compile_schedule_rule(
    rule: ScheduleRule,
    *,
    npc_id: str,
    clip_lookup: Mapping[str, AnimationClip],
    schedule_strings: dict[str, str],
) -> str:
    """Compile a ScheduleRule (prefix MAIL/NOT/GOTO commands + stops) into a Stardew schedule value."""
    segments: list[str] = []
    rule_key = rule.resolved_schedule_key() or rule.id

    if rule.mail_flag.strip():
        segments.append(f"MAIL {rule.mail_flag.strip()}")
        if rule.mail_else_goto.strip():
            segments.append(f"GOTO {rule.mail_else_goto.strip()}")

    if rule.not_friendship:
        pairs = " ".join(f"{gate.npc.strip()} {gate.hearts}" for gate in rule.not_friendship)
        segments.append(f"NOT friendship {pairs}")

    if rule.goto_target.strip():
        segments.append(f"GOTO {rule.goto_target.strip()}")

    prev_loc = ""
    for idx, stop in enumerate(rule.stops):
        seg = compile_schedule_stop(
            stop,
            npc_id=npc_id,
            rule_key=rule_key,
            stop_index=idx,
            clip_lookup=clip_lookup,
            schedule_strings=schedule_strings,
            previous_location=prev_loc,
        )
        segments.append(seg)
        if stop.stop_kind != "bed" and not stop.omit_map and stop.location.strip():
            prev_loc = stop.location.strip()

    return "/".join(segments)


def compile_festival_staging_command(
    action: FestivalStagingAction,
    *,
    actor_token: str,
    clip_lookup: Mapping[str, AnimationClip],
    temp_actors: Mapping[str, TempActorSheet] | None = None,
) -> str:
    """Translate a FestivalStagingAction into an exact Stardew 1.6 event command."""
    kind = action.kind

    if kind == "show_frame":
        suffix = " true" if action.flip else ""
        return f"showFrame {actor_token} {action.frame}{suffix}"

    if kind == "animate":
        clip = clip_lookup.get(action.clip_id) if action.clip_id else None
        if clip is not None:
            frames = action.frames or clip.expanded_frames() or (action.frame,)
            frame_ms = action.frame_ms if action.frames else clip.frame_ms
            flip = action.flip or clip.flip
            loop = action.loop
        else:
            frames = action.frames or (action.frame,)
            frame_ms = action.frame_ms
            flip = action.flip
            loop = action.loop
        frames_str = " ".join(str(f) for f in frames)
        return f"animate {actor_token} {'true' if flip else 'false'} {'true' if loop else 'false'} {frame_ms} {frames_str}"

    if kind == "advanced_move":
        step_tokens: list[str] = []
        for step in action.patrol_steps:
            if step.kind == "move":
                step_tokens.append(f"{step.dx} {step.dy}")
            else:
                pause_dir = _ADV_MOVE_PAUSE_DIR.get(step.facing, 2)
                step_tokens.append(f"{pause_dir} {step.duration_ms}")
        if not step_tokens:
            return ""
        return f"advancedMove {actor_token} {'true' if action.loop else 'false'} {' '.join(step_tokens)}"

    if kind == "position_offset":
        return f"positionOffset {actor_token} {action.offset_x} {action.offset_y}"

    if kind == "face_direction":
        facing_int = FACING_TO_INT.get(action.facing, 2)
        suffix = " true" if action.continue_flag else ""
        return f"faceDirection {actor_token} {facing_int}{suffix}"

    if kind == "extend_source_rect":
        if action.reset_extend:
            return f"extendSourceRect {actor_token} reset"
        return f"extendSourceRect {actor_token} {action.extend_w} {action.extend_h}"

    if kind == "emote":
        suffix = " true" if action.continue_flag else ""
        return f"emote {actor_token} {action.emote_id}{suffix}"

    if kind == "shake":
        return f"shake {actor_token} {action.duration_ms}"

    if kind == "jump":
        return f"jump {actor_token}"

    if kind == "move":
        facing_int = FACING_TO_INT.get(action.facing, 2)
        suffix = " true" if action.continue_flag else ""
        return f"move {actor_token} {action.dx} {action.dy} {facing_int}{suffix}"

    if kind == "warp":
        return f"warp {actor_token} {action.x} {action.y}"

    if kind == "change_sprite":
        asset = action.sprite_asset.strip()
        if not asset:
            return ""
        return f"changeSprite {actor_token} {asset}"

    if kind == "add_temp_actor":
        clean_ref = action.temp_actor_asset_id.removeprefix("temp:").strip()
        sheet = temp_actors.get(clean_ref) if (temp_actors and clean_ref) else None
        if sheet is not None:
            raw_name = sheet.slug or sheet.id
            w, h = sheet.frame_width, sheet.frame_height
            breather = "true" if sheet.is_breather else "false"
            subtype = sheet.actor_subtype.title()
        else:
            raw_name = clean_ref or action.sprite_asset.strip() or "TempActor"
            w = action.extend_w or 16
            h = action.extend_h or 32
            breather = "false"
            subtype = "Character"
        qname = f'"{raw_name}"' if " " in raw_name else raw_name
        facing_int = FACING_TO_INT.get(action.facing, 2)
        return f"addTemporaryActor {qname} {w} {h} {action.x} {action.y} {facing_int} {breather} {subtype}"

    return ""


def _compile_spot_staging(
    spot: FestivalSpot | None,
    *,
    actor_token: str,
    clip_lookup: Mapping[str, AnimationClip],
    temp_actors: Mapping[str, TempActorSheet],
) -> tuple[list[str], dict[str, list[str]]]:
    if spot is None or not spot.staging:
        return ([], {})
    phase_cmds: list[str] = []
    post_cmds: dict[str, list[str]] = {}
    for action in spot.staging:
        cmd = compile_festival_staging_command(
            action,
            actor_token=actor_token,
            clip_lookup=clip_lookup,
            temp_actors=temp_actors,
        )
        if not cmd:
            continue
        if action.post_event_key.strip():
            post_cmds.setdefault(action.post_event_key.strip(), []).append(cmd)
        else:
            phase_cmds.append(cmd)
    return (phase_cmds, post_cmds)


def _has_beach_appearance(appearances: Mapping[str, Any] | None) -> bool:
    if not isinstance(appearances, Mapping):
        return False
    beach = appearances.get("beach")
    if not isinstance(beach, Mapping):
        return False
    return bool(beach.get("portrait") or beach.get("sprite"))


def _normalize_extra_home(raw: Mapping[str, Any], index: int, mod_id: str) -> dict[str, Any]:
    loc = str(raw.get("Location") or raw.get("location") or "Town").strip()
    tile = raw.get("Tile")
    if isinstance(tile, Mapping):
        tx = int(tile.get("X", 0))
        ty = int(tile.get("Y", 0))
    else:
        tx = int(raw.get("x", 0))
        ty = int(raw.get("y", 0))
    direction = str(raw.get("Direction") or raw.get("direction") or raw.get("facing") or "down").lower()
    entry: dict[str, Any] = {
        "Id": str(raw.get("Id") or raw.get("id") or f"{mod_id}_Home_{index}"),
        "Location": loc,
        "Tile": {"X": tx, "Y": ty},
        "Direction": direction,
    }
    cond = raw.get("Condition") if "Condition" in raw else raw.get("condition")
    if isinstance(cond, str) and cond.strip():
        entry["Condition"] = cond.strip()
    return entry


def compile_routine_pack(
    character: Mapping[str, Any],
    pack: RoutinePack,
    *,
    npc_id: str,
    mod_id: str,
    event_assets: EventAssetPack | None = None,
    appearances: Mapping[str, Any] | None = None,
    auto_pair_heart_keys: bool = True,
) -> CompiledRoutine:
    """Compile a full RoutinePack + EventAssetPack into Content Patcher 2.4+ assets and patches."""
    schedule_entries: dict[str, str] = {}
    schedule_strings: dict[str, str] = {}
    animation_descriptions: dict[str, str] = {}
    animation_strings: dict[str, str] = {}
    patches: list[dict[str, Any]] = []
    files: dict[str, Any] = {}
    npc_fields: dict[str, Any] = {}
    dialogue_entries: dict[str, str] = {}
    marriage_dialogue_entries: dict[str, str] = {}
    warnings: list[str] = []

    clip_lookup: dict[str, AnimationClip] = {}
    temp_actor_lookup: dict[str, TempActorSheet] = {}
    if event_assets is not None:
        for clip in event_assets.clips:
            clip_lookup[clip.id] = clip
        for ta in event_assets.temp_actors:
            temp_actor_lookup[ta.id] = ta
            if ta.slug:
                temp_actor_lookup[ta.slug] = ta

    # 1. Native schedule rules + LocationReplacements -> assets/schedule.json
    cp_rules: list[ScheduleRule] = []
    heart_pair_candidates: list[ScheduleRule] = []
    for rule in pack.rules:
        if not rule.enabled:
            continue
        if rule.trigger_kind == "conditional_cp":
            cp_rules.append(rule)
            continue
        key = rule.resolved_schedule_key()
        if not key:
            continue
        compiled_val = compile_schedule_rule(
            rule,
            npc_id=npc_id,
            clip_lookup=clip_lookup,
            schedule_strings=schedule_strings,
        )
        if compiled_val:
            schedule_entries[key] = compiled_val
            if rule.trigger_kind in ("weekday_hearts", "season_weekday_hearts") and 1 <= rule.hearts < 14:
                heart_pair_candidates.append(rule)

    # Auto-pair adjacent heart parity (e.g., Fri_6 -> Fri_7: "GOTO Fri_6") for Stardew's h -= 2 quirk
    if auto_pair_heart_keys and heart_pair_candidates:
        existing_cf = {k.casefold() for k in schedule_entries}
        for rule in heart_pair_candidates:
            base_key = rule.resolved_schedule_key()
            if rule.trigger_kind == "weekday_hearts":
                companion_next = f"{rule.weekday}_{rule.hearts + 1}"
                companion_prev = f"{rule.weekday}_{rule.hearts - 1}" if rule.hearts > 1 else ""
            else:
                companion_next = f"{rule.season}_{rule.weekday}_{rule.hearts + 1}"
                companion_prev = f"{rule.season}_{rule.weekday}_{rule.hearts - 1}" if rule.hearts > 1 else ""
            is_goto_companion_of_prev = (
                bool(companion_prev)
                and companion_prev.casefold() in existing_cf
                and rule.goto_target.strip().casefold() == companion_prev.casefold()
                and not rule.stops
            )
            if companion_next.casefold() not in existing_cf and not is_goto_companion_of_prev:
                schedule_entries[companion_next] = f"GOTO {base_key}"
                existing_cf.add(companion_next.casefold())

    for rep in pack.location_replacements:
        src = rep.source_location.strip()
        dst = rep.target_location.strip()
        if not src or not dst:
            continue
        if src.casefold() == "communitycenter":
            warnings.append(
                "CommunityCenter_Replacement is exported for completeness, but Stardew Valley 1.6 never reads it."
            )
        schedule_entries[f"{src}_Replacement"] = f"{dst} {rep.x} {rep.y} {FACING_TO_INT.get(rep.facing, 2)}"

    files["assets/schedule.json"] = dict(schedule_entries)

    # Conditional CP rules
    cp_patches: list[dict[str, Any]] = []
    for rule in cp_rules:
        route = compile_schedule_rule(
            rule,
            npc_id=npc_id,
            clip_lookup=clip_lookup,
            schedule_strings=schedule_strings,
        )
        if not route:
            continue
        when = _compile_cp_when(rule.cp_conditions, character, npc_id)
        if rule.raw_key_override.strip():
            entries = {rule.raw_key_override.strip(): route}
        elif rule.married or str(rule.cp_conditions.get("relationship", "")).lower() == "married":
            entries = {f"marriage_{season}_{day}": route for season in SEASONS for day in range(1, 29)}
        else:
            entries = {key: route for key in (*SEASONS, "rain", "rain2")}
        patch: dict[str, Any] = {
            "LogName": f"{npc_id}: Conditional routine ({rule.name})",
            "Action": "EditData",
            "Target": f"Characters/schedules/{npc_id}",
            "Entries": entries,
        }
        if when:
            patch["When"] = when
        cp_patches.append(patch)

    if schedule_strings:
        files["assets/schedule_dialogue.json"] = dict(schedule_strings)
        patches.append({
            "LogName": f"{npc_id}: Schedule dialogue strings",
            "Action": "Load",
            "Target": f"Strings/schedules/{npc_id}",
            "FromFile": "assets/schedule_dialogue.json",
        })

    # 2. Data/animationDescriptions & Strings/animationDescriptions
    if event_assets is not None:
        for clip in event_assets.clips:
            if clip.schedule_animation_key.strip().lower().endswith("_sleep") and len(clip.expanded_intro_frames()) > 1:
                warnings.append(
                    f"Sleep animation '{clip.schedule_animation_key}' had {len(clip.expanded_intro_frames())} intro frames; clamped Part 0 to a single frame."
                )
            compiled_anim = compile_animation_description(clip, npc_id=npc_id)
            if compiled_anim is None:
                continue
            anim_key, desc_val, dlg_text = compiled_anim
            animation_descriptions[anim_key] = desc_val
            if dlg_text:
                raw_k = clip.schedule_dialogue_key.strip()
                if raw_k and ":" in raw_k:
                    asset_part, entry_part = raw_k.split(":", 1)
                    if asset_part.replace("/", "\\").casefold() == "strings\\animationdescriptions" and entry_part:
                        animation_strings[entry_part] = dlg_text
                elif raw_k:
                    animation_strings[raw_k] = dlg_text
                else:
                    animation_strings[anim_key] = dlg_text

    if animation_descriptions:
        patches.append({
            "LogName": f"{npc_id}: Schedule animation descriptions",
            "Action": "EditData",
            "Target": "Data/animationDescriptions",
            "Entries": dict(animation_descriptions),
        })
    if animation_strings:
        patches.append({
            "LogName": f"{npc_id}: Schedule animation dialogue strings",
            "Action": "EditData",
            "Target": "Strings/animationDescriptions",
            "Entries": dict(animation_strings),
        })

    patches.extend(cp_patches)

    # 3. Active Festivals (`Data/Festivals/{fid}`) — ALWAYS emit BOTH odd & _y2!
    festival_ids = sorted(
        pack.festivals.keys(),
        key=lambda fid: (_ACTIVE_FESTIVAL_ORDER.get(fid, len(ACTIVE_FESTIVAL_DEFS)), fid),
    )
    actor_token = f"{npc_id}?"
    for fid in festival_ids:
        entry = pack.festivals[fid]
        if not entry.attends:
            continue
        fest_def = ACTIVE_FESTIVAL_BY_ID.get(fid)
        has_main = fest_def.has_main_event if fest_def is not None else bool(
            entry.year1.main_event or entry.resolved_year2().main_event
        )
        main_layer = fest_def.main_event_layer if fest_def is not None else ("MainEvent" if has_main else "")
        has_main_y2_script = fest_def.has_main_event_y2_script if fest_def is not None else True

        plan_y1 = entry.year1
        plan_y2 = entry.resolved_year2()

        fest_entries: dict[str, str] = {}
        text_ops: list[dict[str, Any]] = []

        if plan_y1.dialogue.strip():
            fest_entries[npc_id] = _normalize_dialogue(plan_y1.dialogue)
        if plan_y2.dialogue.strip():
            fest_entries[f"{npc_id}_y2"] = _normalize_dialogue(plan_y2.dialogue)
        if plan_y1.spouse_dialogue.strip():
            fest_entries[f"{npc_id}_spouse"] = _normalize_dialogue(plan_y1.spouse_dialogue)
        if plan_y2.spouse_dialogue.strip():
            fest_entries[f"{npc_id}_spouse_y2"] = _normalize_dialogue(plan_y2.spouse_dialogue)
        if plan_y1.roommate_dialogue.strip():
            fest_entries[f"{npc_id}_roommate"] = _normalize_dialogue(plan_y1.roommate_dialogue)
        if plan_y2.roommate_dialogue.strip():
            fest_entries[f"{npc_id}_roommate_y2"] = _normalize_dialogue(plan_y2.roommate_dialogue)
        for ek, ev in sorted(plan_y1.extra_dialogue.items()):
            ek_clean = ek.strip()
            if ek_clean and ev.strip():
                if is_reserved_festival_entry_key(ek_clean):
                    warnings.append(
                        f"Blocked reserved vanilla festival script overwrite '{ek_clean}' in Data/Festivals/{fid} Entries."
                    )
                    continue
                fest_entries[ek_clean] = _normalize_dialogue(ev)
        if entry.year2_override:
            for ek, ev in sorted(plan_y2.extra_dialogue.items()):
                ek_clean = ek.strip()
                if ek_clean and ev.strip():
                    target_ek = ek_clean if ek_clean.endswith("_y2") else f"{ek_clean}_y2"
                    if is_reserved_festival_entry_key(ek_clean) or is_reserved_festival_entry_key(target_ek):
                        warnings.append(
                            f"Blocked reserved vanilla festival script overwrite '{target_ek}' in Data/Festivals/{fid} Entries."
                        )
                        continue
                    fest_entries[target_ek] = _normalize_dialogue(ev)

        setup_y1 = plan_y1.setup
        setup_y2 = plan_y2.setup or plan_y1.setup
        if setup_y1 is not None:
            text_ops.append({
                "Operation": "Append",
                "Target": ["Entries", "Set-Up_additionalCharacters"],
                "Value": f"{npc_id} {setup_y1.x} {setup_y1.y} {FACING_TO_INT.get(setup_y1.facing, 2)}",
                "Delimiter": "/",
            })
        if setup_y2 is not None:
            text_ops.append({
                "Operation": "Append",
                "Target": ["Entries", "Set-Up_additionalCharacters_y2"],
                "Value": f"{npc_id} {setup_y2.x} {setup_y2.y} {FACING_TO_INT.get(setup_y2.facing, 2)}",
                "Delimiter": "/",
            })

        main_y1 = plan_y1.main_event
        main_y2 = plan_y2.main_event or plan_y1.main_event
        if has_main and main_layer:
            if main_y1 is not None:
                text_ops.append({
                    "Operation": "Append",
                    "Target": ["Entries", f"{main_layer}_additionalCharacters"],
                    "Value": f"{npc_id} {main_y1.x} {main_y1.y} {FACING_TO_INT.get(main_y1.facing, 2)}",
                    "Delimiter": "/",
                })
            if main_y2 is not None:
                text_ops.append({
                    "Operation": "Append",
                    "Target": ["Entries", f"{main_layer}_additionalCharacters_y2"],
                    "Value": f"{npc_id} {main_y2.x} {main_y2.y} {FACING_TO_INT.get(main_y2.facing, 2)}",
                    "Delimiter": "/",
                })

        setup_y1_cmds, setup_y1_post = _compile_spot_staging(
            setup_y1, actor_token=actor_token, clip_lookup=clip_lookup, temp_actors=temp_actor_lookup
        )
        setup_y2_cmds, setup_y2_post = _compile_spot_staging(
            setup_y2, actor_token=actor_token, clip_lookup=clip_lookup, temp_actors=temp_actor_lookup
        )
        if setup_y1_cmds:
            text_ops.append({
                "Operation": "ReplaceDelimited",
                "Target": ["Entries", "set-up"],
                "Search": "loadActors Set-Up",
                "Value": f"loadActors Set-Up/{'/'.join(setup_y1_cmds)}",
                "Delimiter": "/",
                "ReplaceMode": "First",
            })
        if setup_y2_cmds:
            text_ops.append({
                "Operation": "ReplaceDelimited",
                "Target": ["Entries", "set-up_y2"],
                "Search": "loadActors Set-Up",
                "Value": f"loadActors Set-Up/{'/'.join(setup_y2_cmds)}",
                "Delimiter": "/",
                "ReplaceMode": "First",
            })

        if has_main and main_layer:
            main_y1_cmds, main_y1_post = _compile_spot_staging(
                main_y1, actor_token=actor_token, clip_lookup=clip_lookup, temp_actors=temp_actor_lookup
            )
            main_y2_cmds, main_y2_post = _compile_spot_staging(
                main_y2, actor_token=actor_token, clip_lookup=clip_lookup, temp_actors=temp_actor_lookup
            )
            if main_y1_cmds:
                text_ops.append({
                    "Operation": "ReplaceDelimited",
                    "Target": ["Entries", "mainEvent"],
                    "Search": f"loadActors {main_layer}",
                    "Value": f"loadActors {main_layer}/{'/'.join(main_y1_cmds)}",
                    "Delimiter": "/",
                    "ReplaceMode": "First",
                })
            if main_y2_cmds:
                if has_main_y2_script:
                    text_ops.append({
                        "Operation": "ReplaceDelimited",
                        "Target": ["Entries", "mainEvent_y2"],
                        "Search": f"loadActors {main_layer}",
                        "Value": f"loadActors {main_layer}/{'/'.join(main_y2_cmds)}",
                        "Delimiter": "/",
                        "ReplaceMode": "First",
                    })
                elif entry.year2_override and main_y2_cmds != main_y1_cmds:
                    warnings.append(
                        f"Festival '{fid}' has no 'mainEvent_y2' script in Stardew Valley 1.6; Year 2 shares 'mainEvent'."
                    )
        else:
            main_y1_post, main_y2_post = {}, {}

        # Post-event script injection (afterEggHunt, afterIceFishing, secretSanta)
        post_ops_by_key: dict[str, list[str]] = {}
        for y1_post in (setup_y1_post, main_y1_post):
            for p_key, p_cmds in sorted(y1_post.items()):
                if p_cmds:
                    post_ops_by_key.setdefault(p_key, []).extend(p_cmds)
        for y2_post in (setup_y2_post, main_y2_post):
            for p_key, p_cmds in sorted(y2_post.items()):
                if not p_cmds:
                    continue
                target_k = p_key if p_key.endswith("_y2") else f"{p_key}_y2"
                post_ops_by_key.setdefault(target_k, []).extend(p_cmds)
        for p_key, p_cmds in sorted(post_ops_by_key.items()):
            anchor, placement = _resolve_post_event_anchor(p_key)
            joined = "/".join(p_cmds)
            val = f"{anchor}/{joined}" if placement == "after" else f"{joined}/{anchor}"
            text_ops.append({
                "Operation": "ReplaceDelimited",
                "Target": ["Entries", p_key],
                "Search": anchor,
                "Value": val,
                "Delimiter": "/",
                "ReplaceMode": "First",
            })

        if fest_entries or text_ops:
            fpatch: dict[str, Any] = {
                "LogName": f"{npc_id}: Festival {fest_def.name if fest_def else fid} ({fid})",
                "Action": "EditData",
                "Target": f"Data/Festivals/{fid}",
            }
            if fest_entries:
                fpatch["Entries"] = fest_entries
            if text_ops:
                fpatch["TextOperations"] = text_ops
            patches.append(fpatch)

    # 4. Special Days -> Data/Characters fields, Characters/Dialogue/<npc_id>, Data/Shops
    sd = pack.special_days

    cvi = (sd.can_visit_island or "auto").strip()
    if cvi.lower() == "auto":
        if _has_beach_appearance(appearances) and character.get("island_visits") is not False:
            npc_fields["CanVisitIsland"] = "TRUE"
    elif cvi:
        npc_fields["CanVisitIsland"] = cvi

    if sd.flower_dance_can_dance is not None:
        npc_fields["FlowerDanceCanDance"] = bool(sd.flower_dance_can_dance)

    ws_part = (sd.winter_star_participant or "auto").strip()
    if ws_part.lower() != "auto" and ws_part:
        npc_fields["WinterStarParticipant"] = ws_part
    if sd.winter_star_gifts:
        npc_fields["WinterStarGifts"] = [
            {"Id": f"{mod_id}_WSGift_{i}", "ItemId": item_id}
            for i, item_id in enumerate(sd.winter_star_gifts)
            if item_id.strip()
        ]

    # Home facing & extra conditional homes
    primary_home = {
        "Id": f"{mod_id}_Home_Primary",
        "Location": str(character.get("home_map") or "Town"),
        "Tile": {
            "X": int(character.get("home_x", 32) or 32),
            "Y": int(character.get("home_y", 62) or 62),
        },
        "Direction": sd.home_facing or "down",
    }
    if sd.home_facing != "down" or sd.extra_homes:
        homes_out = [primary_home]
        for idx, extra_h in enumerate(sd.extra_homes, start=1):
            homes_out.append(_normalize_extra_home(extra_h, idx, mod_id))
        npc_fields["Home"] = homes_out

    # Special day dialogue lines
    special_dialogue_map = (
        ("FlowerDance_Accept", sd.flower_dance_accept),
        ("FlowerDance_Accept_Spouse", sd.flower_dance_accept_spouse),
        ("FlowerDance_Accept_Roommate", sd.flower_dance_accept_roommate),
        ("FlowerDance_Decline", sd.flower_dance_decline),
        ("WinterStar_GiveGift_Before", sd.winter_star_give_before),
        ("WinterStar_GiveGift_After", sd.winter_star_give_after),
        ("WinterStar_GiveGift_Before_Spouse", sd.winter_star_give_before_spouse),
        ("WinterStar_GiveGift_After_Spouse", sd.winter_star_give_after_spouse),
        ("WinterStar_ReceiveGift", sd.winter_star_receive_gift),
        ("GreenRain", sd.green_rain_dialogue_y1),
        ("GreenRain_2", sd.green_rain_dialogue_y2),
        ("GreenRainFinished", sd.green_rain_finished_dialogue),
    )
    for dkey, dval in special_dialogue_map:
        if dval.strip():
            dialogue_entries[dkey] = _normalize_dialogue(dval)
    if sd.patio_dialogue.strip():
        marriage_dialogue_entries[f"patio_{npc_id}"] = _normalize_dialogue(sd.patio_dialogue)
    for k, v in sorted(sd.winter_star_extra_dialogue.items()):
        if k.strip() and v.strip():
            dialogue_entries[k.strip()] = _normalize_dialogue(v)
    for k, v in sorted(sd.resort_dialogues.items()):
        if k.strip() and v.strip():
            dialogue_entries[k.strip()] = _normalize_dialogue(v)
    for k, v in sorted(sd.passive_festival_dialogues.items()):
        if k.strip() and v.strip():
            dialogue_entries[k.strip()] = _normalize_dialogue(v)

    if dialogue_entries:
        patches.append({
            "LogName": f"{npc_id}: Special day & festival dialogue",
            "Action": "EditData",
            "Target": f"Characters/Dialogue/{npc_id}",
            "Entries": dict(dialogue_entries),
        })
    if marriage_dialogue_entries:
        patches.append({
            "LogName": f"{npc_id}: Spouse patio dialogue",
            "Action": "EditData",
            "Target": f"Characters/Dialogue/MarriageDialogue{npc_id}",
            "Entries": dict(marriage_dialogue_entries),
        })

    # Desert Festival Calico Egg Vendor Booth -> Data/Shops
    if sd.desert_vendor_enabled:
        shop_items = [
            {
                "Id": f"{mod_id}_DesertItem_{idx}",
                "ItemId": item.item_id.strip(),
                "Price": int(item.price),
                "AvailableStock": int(item.stock),
                "AvailableStockLimit": "Player",
                **({"Condition": item.condition.strip()} if item.condition.strip() else {}),
            }
            for idx, item in enumerate(sd.desert_vendor_items)
            if item.item_id.strip()
        ]
        patches.append({
            "LogName": f"{npc_id}: Desert Festival vendor booth",
            "Action": "EditData",
            "Target": "Data/Shops",
            "Entries": {
                f"DesertFestival_{npc_id}": {
                    "Currency": 0,
                    "PriceModifiers": [],
                    "Items": shop_items,
                }
            },
        })

    return CompiledRoutine(
        schedule_entries=schedule_entries,
        schedule_strings=schedule_strings,
        animation_descriptions=animation_descriptions,
        animation_strings=animation_strings,
        patches=patches,
        files=files,
        npc_fields=npc_fields,
        dialogue_entries=dialogue_entries,
        warnings=tuple(warnings),
        marriage_dialogue_entries=marriage_dialogue_entries,
    )
