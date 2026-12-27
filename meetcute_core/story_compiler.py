"""Binary-verified Stardew Valley 1.6.15 event validator and Content Patcher 2.x compiler.

Every compilation rule is verified against Stardew Valley 1.6.15.24356 CIL
(MF-1..MF-16, P-1..P-6, S-1..S-7, and all 10 canonical marriage-candidate gaps).
Pure Python, zero Qt dependencies. Never mutates inputs.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import re
from typing import Any, Literal

from .event_assets import (
    DepthLayer,
    EventAssetError,
    EventAssetPack,
    PropAsset,
    TempActorSheet,
    ensure_tmx_outdoors_property,
    parse_event_assets,
    resolve_event_asset_path,
)
from .story import (
    ActorFx,
    ActorMotion,
    ActorPlacement,
    AmbientMood,
    Anchor,
    Beat,
    CameraAction,
    ChoiceAnchor,
    ChoiceBranch,
    Cue,
    DialogueAnchor,
    EndBehavior,
    EventAftermath,
    FARMER_ONLY_EFFECTS,
    FARMER_SPRITE_MAX_FRAME,
    FadeAnchor,
    InitialPropPlacement,
    MAX_ACTORS_PER_CUT,
    MAX_BRANCH_NESTING_DEPTH,
    MAX_EVENT_TIME,
    MAX_QUICK_REPLY_OPTIONS,
    MIN_EVENT_TIME,
    MoodAudioAction,
    OutfitAction,
    PauseAnchor,
    PropAction,
    RawCommand,
    ReadinessLevel,
    SceneCut,
    SpriteAction,
    StoryEffect,
    StoryEvent,
    TileAction,
    WaitMotionAnchor,
    WalkAction,
    event_game_id,
    exported_mod_id,
    exported_npc_id,
    is_v2_event,
    parse_event,
)

# Stardew advancedMove direction tokens: 0=up->4, 1=right->1, 2=down->2, 3=left->3
ADV_DIR: dict[int, int] = {0: 4, 1: 1, 2: 2, 3: 3}

# Known outdoor vanilla locations for MF-5 rainy outdoor ambientLight warnings
_OUTDOOR_VANILLA_MAPS = frozenset({
    "Town", "Beach", "Forest", "Mountain", "BusStop", "Railroad", "Backwoods",
    "Farm", "Woods", "Desert", "IslandSouth", "IslandNorth", "IslandWest",
    "IslandEast", "IslandSouthEast", "Summit",
})

_ATTACH_TEMP_SPRITE_RE = re.compile(r"\battachCharacterToTempSprite\b", re.IGNORECASE)
_SAFE_MAP_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,127}\Z")
_SAFE_MUSIC_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}\Z")
_SAFE_ACTOR_RE = re.compile(r"[A-Za-z0-9_.-]{1,192}\Z")
_ALLOWED_PERCENT_TOKENS = frozenset({
    "firstnameletter", "book", "farm", "pet", "spouse", "kid1", "kid2",
    "name", "noun", "adj", "place", "band", "time", "item", "year",
})
_ALLOWED_DOLLAR_LETTERS = frozenset({
    "h", "s", "a", "u", "l", "neutral",
    "q", "r", "p", "y", "k", "e", "c", "d", "b",
})
_VANILLA_DOLLAR_LETTERS = _ALLOWED_DOLLAR_LETTERS | frozenset({"t", "g"})


@dataclass(frozen=True)
class FixAction:
    kind: str
    label: str
    target_field: str = ""
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ReadinessIssue:
    level: Literal["error", "warning", "info"]
    code: str
    field: str
    message: str
    fix_action: FixAction | None = None


@dataclass(frozen=True)
class EventReadiness:
    level: ReadinessLevel
    issues: tuple[ReadinessIssue, ...] = ()

    @property
    def errors(self) -> tuple[ReadinessIssue, ...]:
        return tuple(i for i in self.issues if i.level == "error")

    @property
    def warnings(self) -> tuple[ReadinessIssue, ...]:
        return tuple(i for i in self.issues if i.level == "warning")


@dataclass(frozen=True)
class CompiledEvent:
    event_id: str
    primary_key: str
    trigger_location: str
    entries_by_location: dict[str, dict[str, str]]
    repeat_event_id: str | None = None
    used_outfits: tuple[str, ...] = ()
    used_props: tuple[str, ...] = ()
    used_temp_actors: tuple[tuple[str, str], ...] = ()
    used_cutscene_maps: tuple[str, ...] = ()


@dataclass(frozen=True)
class CompiledEventPack:
    pre_story_patches: list[dict[str, Any]]
    event_patches: list[dict[str, Any]]
    asset_load_patches: list[dict[str, Any]]
    asset_files: dict[str, bytes | dict[str, Any]]
    repeat_event_ids: list[str]
    compiled_events: list[CompiledEvent]


def parse_hex_rgb(tint_hex: str) -> tuple[int, int, int]:
    cleaned = (tint_hex or "#FFFFFF").strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(ch * 2 for ch in cleaned)
    if len(cleaned) != 6 or not all(ch in "0123456789abcdefABCDEF" for ch in cleaned):
        return (255, 255, 255)
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def mood_to_stardew_ambient(mood: AmbientMood) -> tuple[int, int, int] | None:
    """Convert AmbientMood to Stardew subtractive ambientLight RGB (MF-5).

    - `natural` -> None (omit ambientLight so Stardew uses natural outdoor/indoor light)
    - `unlit_bright` -> (0, 0, 0) (always emits `ambientLight 0 0 0` to fix night CutsceneMaps!)
    - `custom` -> clamped strictly <= 254 on every channel so we NEVER hit Color.White (255, 255, 255) sentinel!
    """
    if mood.lighting_mode == "natural":
        return None
    if mood.lighting_mode == "unlit_bright":
        return (0, 0, 0)
    if mood.ambient_rgb is not None:
        r, g, b = mood.ambient_rgb
        if (r, g, b) == (255, 255, 255):
            return (254, 254, 254)
        return (min(254, max(0, int(r))), min(254, max(0, int(g))), min(254, max(0, int(b))))
    d = max(0.0, min(1.0, float(mood.darkness)))
    r, g, b = parse_hex_rgb(mood.tint_hex)
    return (
        min(254, round((255 - r) * d)),
        min(254, round((255 - g) * d)),
        min(254, round((255 - b) * d)),
    )


def stardew_ambient_to_multiply_rgb(r: int, g: int, b: int) -> tuple[int, int, int]:
    """Invert Stardew's subtractive ambientLight RGB into multiplicative preview RGB."""
    return (max(0, 255 - r), max(0, 255 - g), max(0, 255 - b))


def validate_choice_text(text: str, *, allow_empty: bool = False) -> str | None:
    """Validate choice prompts and answer labels against Stardew question/quickQuestion delimiters."""
    if not isinstance(text, str):
        return "Choice text must be a string."
    if not text.strip():
        return None if allow_empty else "Write plain text for this choice option."
    if "(break)" in text:
        return "Remove '(break)' from choice text (Stardew uses '(break)' to separate quickQuestion answers)."
    if "/" in text:
        return "Remove '/' from choice text (Stardew uses '/' to separate event commands)."
    if "#" in text:
        return "Remove '#' from choice text (Stardew uses '#' to separate choice options)."
    if any(tok in text for tok in ('"', "\\", "{{", "}}")) or any(ord(ch) < 32 for ch in text):
        return "Use curly quotes (“ ”) and single-line plain text; double quotes, backslashes, line breaks, and Content Patcher tokens break choice commands."
    return None


def validate_dialogue_text(
    text: str,
    *,
    is_farmer_narration: bool = False,
    allow_vanilla_commands: bool = False,
    allow_empty: bool = False,
) -> str | None:
    """Validate dialogue text supporting Gap #10 tags while blocking script injection."""
    if not isinstance(text, str):
        return "Dialogue text must be a string."
    if not text.strip():
        return None if allow_empty else "Write the dialogue for this step."
    if "/" in text and not allow_vanilla_commands:
        return "Remove '/' from this line (Stardew uses '/' to separate event commands)."
    if any(tok in text for tok in ('"', "\\", "{{", "}}")) or any(
        ord(ch) < 32 and ch not in "\r\n\t" for ch in text
    ):
        return "Use curly quotation marks (“ ”) and plain dialogue; backslashes and Content Patcher tokens are not supported."
    if "#$action" in text.lower():
        return "Inline #$action triggers are not supported in scene dialogue; use a Story Effect step instead."
    if re.search(r"%(?:fork|revealtaste)", text, re.IGNORECASE) and not allow_vanilla_commands:
        return "Scene dialogue cannot fork events or reveal gift tastes; use Choice steps or plain text."
    if ("[" in text or "]" in text) and not allow_vanilla_commands:
        return "Scene dialogue cannot grant bracketed items; use a Story Effect step instead."

    # Strip safe inline gender switches `${male^female}$` before scanning `$` tags
    cleaned = re.sub(r"\$\{[^}]*\}\$", "", text)
    allowed_letters = _VANILLA_DOLLAR_LETTERS if allow_vanilla_commands else _ALLOWED_DOLLAR_LETTERS
    for match in re.finditer(r"\$([A-Za-z]+|[0-9]+)", cleaned):
        tag = match.group(1)
        if tag.isdecimal():
            num = int(tag)
            if not allow_vanilla_commands and num > 15:
                return f"Portrait tag ${tag} is above the supported $0-$15 range."
            if not allow_vanilla_commands and match.end() < len(cleaned) and cleaned[match.end()] not in "#\r\n^~":
                return "Put numeric portrait tags ($0-$15) at the end of a page, before #$b#, ^, or a line break."
        elif tag not in allowed_letters:
            return (
                f"Unsupported dialogue tag '${tag}'. Use portrait tags ($h, $s, $a, $u, $l, $0-$15), "
                "#$b# page breaks, or gender switches (^ / ${male^female}$)."
            )
    if is_farmer_narration and not allow_vanilla_commands:
        no_breaks = cleaned.replace("#$b#", "").replace("#$e#", "")
        if re.search(r"\$(?:[hsulab]|[0-9]+)", no_breaks):
            return "Narration boxes have no portrait; remove portrait expression tags ($h, $s, $a, $u, $l, or $0-$15)."
    for pct_match in re.finditer(r"%([A-Za-z][A-Za-z0-9]*)", cleaned):
        tok = pct_match.group(1).lower()
        if not allow_vanilla_commands and tok not in _ALLOWED_PERCENT_TOKENS:
            return (
                f"Unsupported replacement token '%{pct_match.group(1)}'. Supported tokens: "
                "%firstnameletter, %book, %farm, %pet, %spouse, %kid1, %kid2."
            )
    return None


def _escape_speech(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "#$b#").replace("\t", " ")


def _format_float(value: float) -> str:
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return text if text and text != "-0" else "0"


def _static_sprite_int_id(event_id: str, instance_id: str) -> int:
    digest = hashlib.sha256(f"{event_id}\x00{instance_id}".encode("utf-8")).hexdigest()[:8]
    return 700000 + (int(digest, 16) % 200000)


def _static_raw_depth(y: float, depth_mode: DepthLayer) -> float:
    if depth_mode == "behind":
        return 0.0001
    if depth_mode == "front":
        return 0.99
    return round(max(0.0002, min(0.98, (y * 64.0 + 32.0) / 10000.0)), 4)


def _tas_tile_depth(y: float, depth_mode: DepthLayer) -> float:
    """MF-3: temporaryAnimatedSprite layerDepth is in TILES (engine multiplies by 64 / 10000)."""
    if depth_mode == "behind":
        return 0.01
    if depth_mode == "front":
        return 155.0
    return round(y + 0.5, 2)


def _is_static_prop_dispatch(prop: PropAsset, cue: PropAction | None = None, init_prop: InitialPropPlacement | None = None) -> bool:
    """S-2 & MF-3: Auto-dispatch single-frame untransformed PropAsset to staticSprite."""
    if prop.frame_count != 1 or prop.scale != 1:
        return False
    if cue is not None:
        return (
            cue.motion is None
            and cue.acceleration is None
            and not cue.flip
            and cue.color_hex is None
        )
    if init_prop is not None:
        return not init_prop.flip and init_prop.color_hex is None
    return True


def _resolve_actor(name: str, character: dict[str, Any] | None, npc_id: str | None) -> str:
    if character:
        internal = character.get("internal_name")
        default_npc = exported_npc_id(character) if internal else None
        resolved = npc_id or default_npc
        if name in ("$npc", internal, default_npc) and resolved is not None:
            return resolved
    elif name == "$npc" and npc_id:
        return npc_id
    return name


def _resolve_location_name(
    location: str,
    world: dict[str, Any] | None,
    character: dict[str, Any] | None,
) -> str:
    if not world or not character:
        return location
    from .world import exported_location_id
    for loc in world.get("locations", []):
        if isinstance(loc, dict) and loc.get("internal_name") == location:
            return exported_location_id(loc, character)
    return location


def _is_outdoor_map(cut: SceneCut, assets: EventAssetPack) -> bool:
    if cut.map_ref.kind == "cutscene_map":
        cm = assets.get_cutscene_map(cut.map_ref.target_id)
        return cm.is_outdoors if cm is not None else True
    return cut.map_ref.target_id in _OUTDOOR_VANILLA_MAPS


def validate_event(
    event: StoryEvent | dict[str, Any],
    assets: EventAssetPack | dict[str, Any] | None = None,
    *,
    character: dict[str, Any] | None = None,
    world: dict[str, Any] | None = None,
) -> EventReadiness:
    """Run comprehensive Stardew 1.6.15 readiness diagnostics with structured fix_actions."""
    ev = parse_event(event, world=world, character=character)
    pack = parse_event_assets(assets)
    issues: list[ReadinessIssue] = []
    allow_vanilla = ev.vanilla_source is not None

    def add(
        level: Literal["error", "warning", "info"],
        code: str,
        field_path: str,
        message: str,
        fix_action: FixAction | None = None,
    ) -> None:
        issues.append(ReadinessIssue(level=level, code=code, field=field_path, message=message, fix_action=fix_action))

    if not ev.id.strip():
        add("error", "missing_id", "id", "Save this event with a stable ID before making it playable.")
    if not ev.name.strip():
        add("error", "missing_name", "name", "Give this event a title.")
    if not _SAFE_MAP_RE.fullmatch(ev.trigger_location):
        add("error", "invalid_location", "trigger_location", "Use a valid Stardew map ID for trigger_location.")

    for idx, eff in enumerate(ev.planned_effects):
        if isinstance(eff, dict) and eff.get("resolution") == "pending":
            desc = str(eff.get("description", "")).strip() or "Untitled planned effect"
            add(
                "error",
                "pending_planned_effect",
                f"planned_effects.{idx}.resolution",
                f"{desc[:160]}: resolve or explicitly omit this planned effect before exporting.",
                FixAction("omit_planned_effect", "Mark effect omitted", f"planned_effects.{idx}.resolution"),
            )

    tr = ev.trigger
    for fname, val in (("time_start", tr.time_start), ("time_end", tr.time_end)):
        if not (MIN_EVENT_TIME <= val <= MAX_EVENT_TIME) or val % 100 >= 60 or val % 10 != 0:
            add("error", "invalid_time", f"trigger.{fname}", f"Use 10-minute times from 05:00 ({MIN_EVENT_TIME}) to 26:00 ({MAX_EVENT_TIME}).")
    if tr.time_start >= tr.time_end:
        add("error", "time_order", "trigger.time_end", "End time must be after start time.")
    if tr.min_hearts is not None and not (0 <= tr.min_hearts <= 14):
        add("error", "invalid_hearts", "trigger.min_hearts", "Hearts must be between 0 and 14.")
    if tr.max_hearts is not None:
        if not (0 <= tr.max_hearts <= 14):
            add("error", "invalid_max_hearts", "trigger.max_hearts", "Max hearts must be between 0 and 14.")
        elif tr.min_hearts is not None and tr.max_hearts < tr.min_hearts:
            add("error", "hearts_range", "trigger.max_hearts", "Max hearts cannot be less than min hearts.")
    if tr.min_year is not None and tr.min_year < 1:
        add("error", "invalid_year", "trigger.min_year", "Minimum year must be at least 1.")
    if tr.max_year is not None:
        if tr.max_year < 1:
            add("error", "invalid_year", "trigger.max_year", "Maximum year must be at least 1.")
        elif tr.min_year is not None and tr.max_year < tr.min_year:
            add("error", "year_range", "trigger.max_year", "Max year cannot be less than min year.")
    if tr.min_money < 0:
        add("error", "invalid_money", "trigger.min_money", "Minimum gold cannot be negative.")
    if character and character.get("romanceable") is False:
        if (ev.hearts is not None and ev.hearts > 10) or (tr.min_hearts is not None and tr.min_hearts > 10):
            add("error", "nonromance_hearts", "hearts", "Non-romanceable characters cannot exceed 10 hearts.")
        if tr.relationship in ("dating", "married"):
            add("error", "nonromance_gate", "trigger.relationship", "Enable romance before requiring dating or marriage.")
    if tr.seasons == ("winter",) and any(w in ("rainy", "storm") for w in tr.weathers):
        add(
            "warning",
            "winter_rain_conflict",
            "trigger.weathers",
            "It never rains naturally in Winter without a Rain Totem. Consider 'snow' or 'any' weather.",
            FixAction("set_weather", "Switch weather to Snow", "trigger.weathers", {"weathers": ["snow"]}),
        )
    if tr.require_npc_present and not allow_vanilla:
        add(
            "warning",
            "npc_present_schedule_risk",
            "trigger.require_npc_present",
            "Requiring the NPC to be physically on the map can prevent triggering if their schedule moves them away.",
            FixAction("disable_npc_present", "Allow event regardless of NPC schedule", "trigger.require_npc_present", {"value": False}),
        )
    if tr.repeat == "daily":
        add(
            "warning",
            "daily_repeater_required",
            "trigger.repeat",
            "Daily repeating events require Event Repeater 6.5.8+ in Stardew Valley.",
        )

    if character and isinstance(character.get("events"), list):
        by_id = {
            (e.id if isinstance(e, StoryEvent) else e.get("id")): e
            for e in character["events"]
            if isinstance(e, StoryEvent) or (isinstance(e, dict) and isinstance(e.get("id"), str))
        }
        for p_idx, prereq_id in enumerate(tr.prerequisite_event_ids):
            if prereq_id == ev.id:
                add("error", "prereq_self", f"trigger.prerequisite_event_ids.{p_idx}", "An event cannot require itself.")
            elif prereq_id in by_id:
                prior = by_id[prereq_id]
                is_prior_ready = prior.status == "ready" if isinstance(prior, StoryEvent) else (
                    prior.get("status") == "ready" if prior.get("schema_version") == 2 else prior.get("story", {}).get("stage") == "ready"
                )
                is_prior_daily = prior.trigger.repeat == "daily" if isinstance(prior, StoryEvent) else (
                    prior.get("trigger", {}).get("repeat") == "daily" if prior.get("schema_version") == 2 else prior.get("story", {}).get("repeat") == "daily"
                )
                if is_prior_daily:
                    add("error", "prereq_daily", f"trigger.prerequisite_event_ids.{p_idx}", "A repeating event forgets completion each morning and cannot be a prerequisite.")
                if not is_prior_ready and ev.status == "ready":
                    add("error", "prereq_draft", f"trigger.prerequisite_event_ids.{p_idx}", "Mark the prerequisite event ready or remove this requirement.")

    if not ev.scenes:
        add("error", "no_scenes", "scenes", "Add at least one Scene before marking this event ready.")
        return EventReadiness(level="blocked", issues=tuple(issues))

    has_rainy_weather = any(w in ("rainy", "storm") for w in tr.weathers)
    moving_prop_instances: dict[str, bool] = {}

    def _check_asset_placeholder(kind: str, asset_obj: Any, field_path: str) -> None:
        if asset_obj is not None and asset_obj.placeholder:
            action_kind = "create_cutscene_map" if kind == "cutscene_map" else "paint_asset"
            label = f"Create {asset_obj.name or kind}…" if kind == "cutscene_map" else f"Paint {asset_obj.name or kind} in Pixel Painter…"
            add(
                "error",
                "placeholder_asset",
                field_path,
                f"Asset '{asset_obj.name or asset_obj.id}' is still a placeholder ({asset_obj.placeholder_description or 'needs art'}).",
                FixAction(action_kind, label, field_path, {"asset_kind": kind, "asset_id": asset_obj.id}),
            )

    def _validate_cue_or_anchor(obj: Cue | Anchor, field_path: str, *, outdoor_cut: bool, branch_depth: int, active_branch_stack: frozenset[str]) -> None:
        if isinstance(obj, RawCommand):
            for c_idx, cmd_text in enumerate(obj.commands):
                if _ATTACH_TEMP_SPRITE_RE.search(cmd_text):
                    add(
                        "error",
                        "forbidden_attach_temp_sprite",
                        f"{field_path}.commands.{c_idx}",
                        "attachCharacterToTempSprite permanently hangs Stardew Valley 1.6.15 (infinite loop). Use a TempActorSheet or synced walk + prop motion instead.",
                        FixAction("remove_raw_command", "Remove hanging attachCharacterToTempSprite", f"{field_path}.commands.{c_idx}"),
                    )
            return

        if isinstance(obj, SpriteAction):
            if obj.mode == "pose":
                if obj.actor == "farmer" and not (0 <= obj.frame <= FARMER_SPRITE_MAX_FRAME):
                    add("error", "farmer_frame_out_of_range", f"{field_path}.frame", f"Farmer pose frame must be 0..{FARMER_SPRITE_MAX_FRAME}.")
                elif obj.actor != "farmer" and obj.frame < 0:
                    add("error", "negative_frame", f"{field_path}.frame", "Sprite frame index must be non-negative.")
            elif obj.mode == "animate":
                frames: tuple[int, ...] = ()
                if obj.clip_id:
                    clip = pack.get_clip(obj.clip_id)
                    if clip is None:
                        add("error", "missing_clip", f"{field_path}.clip_id", f"Animation clip '{obj.clip_id}' was not found in event_assets.")
                    else:
                        _check_asset_placeholder("clip", clip, f"{field_path}.clip_id")
                        frames = clip.expanded_frames()
                else:
                    frames = tuple(s.frame for s in obj.inline_steps for _ in range(max(1, s.repeat)))
                if obj.actor == "farmer":
                    for fr in frames:
                        if not (0 <= fr <= FARMER_SPRITE_MAX_FRAME):
                            add("error", "farmer_frame_out_of_range", f"{field_path}.inline_steps", f"Farmer animation frame {fr} is outside 0..{FARMER_SPRITE_MAX_FRAME}.")
                            break
            return

        if isinstance(obj, ActorFx):
            if obj.effect in FARMER_ONLY_EFFECTS and obj.actor != "farmer":
                fix_label = "Use Shake for NPC instead" if obj.effect.startswith("jitter") else "Switch target to farmer"
                fix_kind = "convert_jitter_to_shake" if obj.effect.startswith("jitter") else "set_actor_farmer"
                add(
                    "error",
                    "farmer_only_effect",
                    f"{field_path}.actor",
                    f"'{obj.effect}' only works on farmer in Stardew Valley 1.6.15.",
                    FixAction(fix_kind, fix_label, f"{field_path}.actor", {"actor": "farmer"}),
                )
            if obj.effect == "farmer_eat" and not obj.item_id.strip():
                add("error", "missing_eat_item", f"{field_path}.item_id", "Choose an item ID for farmerEat.")
            if obj.effect == "text_above_head":
                err = validate_dialogue_text(obj.text, allow_vanilla_commands=allow_vanilla)
                if err:
                    add("error", "invalid_dialogue", f"{field_path}.text", err)
            return

        if isinstance(obj, OutfitAction):
            if obj.outfit_id:
                outfit = pack.get_outfit(obj.outfit_id)
                if outfit is None:
                    add("error", "missing_outfit", f"{field_path}.outfit_id", f"Event outfit '{obj.outfit_id}' was not found.")
                else:
                    _check_asset_placeholder("outfit", outfit, f"{field_path}.outfit_id")
            return

        if isinstance(obj, PropAction):
            if obj.mode == "spawn_prop":
                prop = pack.get_prop(obj.prop_asset_id)
                if prop is None:
                    add("error", "missing_prop", f"{field_path}.prop_asset_id", f"Prop asset '{obj.prop_asset_id}' was not found.")
                else:
                    _check_asset_placeholder("prop", prop, f"{field_path}.prop_asset_id")
                if obj.instance_id:
                    moving_prop_instances[obj.instance_id] = (obj.motion is not None or obj.acceleration is not None)
            elif obj.mode == "spawn_temp_actor":
                ta = pack.get_temp_actor(obj.temp_actor_id)
                if ta is None:
                    add("error", "missing_temp_actor", f"{field_path}.temp_actor_id", f"Temp actor '{obj.temp_actor_id}' was not found.")
                else:
                    _check_asset_placeholder("temp_actor", ta, f"{field_path}.temp_actor_id")
            elif obj.mode == "remove_prop" and not obj.clear_all:
                if obj.instance_id and moving_prop_instances.get(obj.instance_id):
                    add(
                        "error",
                        "remove_moving_prop",
                        f"{field_path}.instance_id",
                        f"Cannot remove moving prop '{obj.instance_id}' by tile coordinates in Stardew 1.6.15 (removeSprite fails after 1 tick of motion). Use finite loops or Clear All Props.",
                        FixAction("set_clear_all", "Switch to Clear All Props", f"{field_path}.clear_all", {"clear_all": True}),
                    )
            return

        if isinstance(obj, MoodAudioAction):
            if obj.mode == "ambient" and obj.lighting_mode == "custom" and outdoor_cut and has_rainy_weather:
                add(
                    "warning",
                    "rainy_outdoor_ambient_light",
                    field_path,
                    "Stardew Valley ignores custom ambientLight during outdoor rain. Use a held Glow color wash instead.",
                    FixAction("convert_ambient_to_glow", "Convert to held Glow wash", field_path, {"mode": "glow", "hold": True}),
                )
            return

        if isinstance(obj, DialogueAnchor):
            if obj.style == "split_speak":
                if not obj.split_texts:
                    add("error", "empty_split_speak", f"{field_path}.split_texts", "Add split dialogue lines separated for each choice.")
                for s_idx, line in enumerate(obj.split_texts):
                    err = validate_dialogue_text(line, allow_vanilla_commands=allow_vanilla)
                    if err:
                        add("error", "invalid_dialogue", f"{field_path}.split_texts.{s_idx}", err)
            else:
                err = validate_dialogue_text(
                    obj.text,
                    is_farmer_narration=(obj.style == "message" or obj.actor == "farmer"),
                    allow_vanilla_commands=allow_vanilla,
                )
                if err:
                    add("error", "invalid_dialogue", f"{field_path}.text", err)
            return

        if isinstance(obj, StoryEffect):
            if obj.mode == "remove_world_state":
                add(
                    "error",
                    "unsupported_remove_world_state",
                    field_path,
                    "Stardew Valley 1.6.15 has no event command or TriggerAction to remove a world state flag (removeWorldState does not exist). Use a mail flag with RemoveMail instead, or remove this step.",
                )
            elif obj.mode in ("add_cooking_recipe", "add_crafting_recipe"):
                recipe = obj.target_id.strip()
                if not recipe:
                    add("error", "missing_recipe_name", f"{field_path}.target_id", "Enter the recipe name to unlock.")
                elif any(tok in recipe for tok in ('"', "/", "#", "\\", "{{", "}}")) or any(ord(ch) < 32 for ch in recipe):
                    add("error", "invalid_recipe_name", f"{field_path}.target_id", "Remove quotes, slashes, #, backslashes, or Content Patcher tokens from the recipe name.")
            elif obj.mode == "add_world_state":
                flag = obj.target_id.strip()
                if not flag:
                    add("error", "missing_world_state", f"{field_path}.target_id", "Enter a world state flag ID.")
                elif any(ch.isspace() for ch in flag) or any(tok in flag for tok in ('"', "/", "#", "\\", "{{", "}}")):
                    add("error", "invalid_world_state", f"{field_path}.target_id", "World state IDs cannot contain spaces or script delimiters.")
            return

        if isinstance(obj, ChoiceAnchor):
            if obj.mode in ("quick_reply", "set_split", "branch"):
                prompt_err = validate_choice_text(obj.prompt, allow_empty=True)
                if prompt_err:
                    add("error", "invalid_choice_text", f"{field_path}.prompt", prompt_err)
            if obj.mode == "quick_reply":
                if not (1 <= len(obj.quick_options) <= MAX_QUICK_REPLY_OPTIONS):
                    add(
                        "error",
                        "quick_reply_option_count",
                        f"{field_path}.quick_options",
                        f"Quick replies must have between 1 and {MAX_QUICK_REPLY_OPTIONS} options.",
                    )
                for o_idx, opt in enumerate(obj.quick_options):
                    lbl_err = validate_choice_text(opt.label, allow_empty=False)
                    if lbl_err:
                        code = "empty_choice_label" if not opt.label.strip() else "invalid_choice_text"
                        add("error", code, f"{field_path}.quick_options.{o_idx}.label", lbl_err)
                    for b_idx, sub_beat in enumerate(opt.beats):
                        _validate_beat(sub_beat, f"{field_path}.quick_options.{o_idx}.beats.{b_idx}", outdoor_cut=outdoor_cut, branch_depth=branch_depth, active_branch_stack=active_branch_stack)
            elif obj.mode == "set_split":
                if len(obj.split_options) < 2:
                    add("error", "split_choice_options", f"{field_path}.split_options", "A split question needs at least 2 options.")
                for o_idx, opt_label in enumerate(obj.split_options):
                    lbl_err = validate_choice_text(opt_label, allow_empty=False)
                    if lbl_err:
                        code = "empty_choice_label" if not opt_label.strip() else "invalid_choice_text"
                        add("error", code, f"{field_path}.split_options.{o_idx}", lbl_err)
            elif obj.mode == "branch":
                if not (2 <= len(obj.branch_options) <= 4):
                    add("error", "branch_option_count", f"{field_path}.branch_options", "Branch choices support 2 to 4 options.")
                next_depth = branch_depth + 1
                if next_depth > MAX_BRANCH_NESTING_DEPTH and not allow_vanilla:
                    add("error", "branch_nesting_exceeded", field_path, f"Branch nesting cannot exceed depth {MAX_BRANCH_NESTING_DEPTH}.")
                for o_idx, opt in enumerate(obj.branch_options):
                    lbl_err = validate_choice_text(opt.label, allow_empty=False)
                    if lbl_err:
                        code = "empty_choice_label" if not opt.label.strip() else "invalid_choice_text"
                        add("error", code, f"{field_path}.branch_options.{o_idx}.label", lbl_err)
                    _validate_branch_ref(opt.branch_id, f"{field_path}.branch_options.{o_idx}.branch_id", next_depth, active_branch_stack)
            elif obj.mode == "conditional_branch":
                next_depth = branch_depth + 1
                if next_depth > MAX_BRANCH_NESTING_DEPTH and not allow_vanilla:
                    add("error", "branch_nesting_exceeded", field_path, f"Branch nesting cannot exceed depth {MAX_BRANCH_NESTING_DEPTH}.")
                _validate_branch_ref(obj.if_true_branch_id, f"{field_path}.if_true_branch_id", next_depth, active_branch_stack)
                if obj.if_false_branch_id:
                    _validate_branch_ref(obj.if_false_branch_id, f"{field_path}.if_false_branch_id", next_depth, active_branch_stack)

    def _validate_beat(beat: Beat, field_path: str, *, outdoor_cut: bool, branch_depth: int, active_branch_stack: frozenset[str]) -> None:
        for c_idx, cue in enumerate(beat.cues):
            _validate_cue_or_anchor(cue, f"{field_path}.cues.{c_idx}", outdoor_cut=outdoor_cut, branch_depth=branch_depth, active_branch_stack=active_branch_stack)
        if beat.anchor is not None:
            _validate_cue_or_anchor(beat.anchor, f"{field_path}.anchor", outdoor_cut=outdoor_cut, branch_depth=branch_depth, active_branch_stack=active_branch_stack)

    def _validate_cut(cut: SceneCut, field_path: str, *, branch_depth: int, active_branch_stack: frozenset[str]) -> None:
        if len(cut.actors) > MAX_ACTORS_PER_CUT:
            add("error", "too_many_actors", f"{field_path}.actors", f"A scene cut supports at most {MAX_ACTORS_PER_CUT} actors.")
        if cut.map_ref.kind == "cutscene_map":
            cm = pack.get_cutscene_map(cut.map_ref.target_id)
            if cm is not None:
                _check_asset_placeholder("cutscene_map", cm, f"{field_path}.map_ref.target_id")
            elif not allow_vanilla:
                add("error", "missing_cutscene_map", f"{field_path}.map_ref.target_id", f"Cutscene set '{cut.map_ref.target_id}' was not found in event_assets.")
        outdoor = _is_outdoor_map(cut, pack)
        if cut.ambient_mood.lighting_mode == "custom" and outdoor and has_rainy_weather:
            add(
                "warning",
                "rainy_outdoor_ambient_light",
                f"{field_path}.ambient_mood",
                "Stardew Valley ignores custom ambientLight during outdoor rain; the in-game rain lighting will override this tint. Use a held Glow cue instead.",
                FixAction("convert_ambient_to_glow", "Use natural lighting + held Glow", f"{field_path}.ambient_mood"),
            )
        for a_idx, actor in enumerate(cut.actors):
            if actor.outfit_id:
                outfit = pack.get_outfit(actor.outfit_id)
                if outfit is None:
                    add("error", "missing_outfit", f"{field_path}.actors.{a_idx}.outfit_id", f"Outfit '{actor.outfit_id}' not found.")
                else:
                    _check_asset_placeholder("outfit", outfit, f"{field_path}.actors.{a_idx}.outfit_id")
            if actor.initial_clip_id:
                clip = pack.get_clip(actor.initial_clip_id)
                if clip is None:
                    add("error", "missing_clip", f"{field_path}.actors.{a_idx}.initial_clip_id", f"Clip '{actor.initial_clip_id}' not found.")
                else:
                    _check_asset_placeholder("clip", clip, f"{field_path}.actors.{a_idx}.initial_clip_id")
            if actor.initial_pose_frame is not None and actor.actor_id == "farmer":
                if not (0 <= actor.initial_pose_frame <= FARMER_SPRITE_MAX_FRAME):
                    add("error", "farmer_frame_out_of_range", f"{field_path}.actors.{a_idx}.initial_pose_frame", f"Farmer pose frame must be 0..{FARMER_SPRITE_MAX_FRAME}.")
            if actor.actor_id.startswith("temp:"):
                ta = pack.get_temp_actor(actor.actor_id)
                if ta is None:
                    add("error", "missing_temp_actor", f"{field_path}.actors.{a_idx}.actor_id", f"Temp actor '{actor.actor_id}' not found.")
                else:
                    _check_asset_placeholder("temp_actor", ta, f"{field_path}.actors.{a_idx}.actor_id")
        for p_idx, init_prop in enumerate(cut.initial_props):
            if init_prop.prop_asset_id:
                prop = pack.get_prop(init_prop.prop_asset_id)
                if prop is None:
                    add("error", "missing_prop", f"{field_path}.initial_props.{p_idx}.prop_asset_id", f"Prop '{init_prop.prop_asset_id}' not found.")
                else:
                    _check_asset_placeholder("prop", prop, f"{field_path}.initial_props.{p_idx}.prop_asset_id")
        for b_idx, beat in enumerate(cut.beats):
            _validate_beat(beat, f"{field_path}.beats.{b_idx}", outdoor_cut=outdoor, branch_depth=branch_depth, active_branch_stack=active_branch_stack)

    validated_branches: set[str] = set()

    def _validate_branch_ref(branch_id: str, field_path: str, next_depth: int, active_stack: frozenset[str]) -> None:
        if not branch_id or branch_id not in ev.branches:
            add("error", "missing_branch", field_path, f"Branch '{branch_id}' does not exist.")
            return
        if branch_id in active_stack:
            add("error", "branch_cycle", field_path, f"Branch '{branch_id}' forms a cycle.")
            return
        if branch_id in validated_branches:
            return
        validated_branches.add(branch_id)
        branch = ev.branches[branch_id]
        cur_outdoor = _is_outdoor_map(ev.scenes[0], pack)
        new_stack = active_stack | {branch_id}
        for s_idx, seg in enumerate(branch.segments):
            if isinstance(seg, SceneCut):
                cur_outdoor = _is_outdoor_map(seg, pack)
                _validate_cut(seg, f"branches.{branch_id}.segments.{s_idx}", branch_depth=next_depth, active_branch_stack=new_stack)
            else:
                _validate_beat(seg, f"branches.{branch_id}.segments.{s_idx}", outdoor_cut=cur_outdoor, branch_depth=next_depth, active_branch_stack=new_stack)

    def _validate_end_behavior(end: EndBehavior, field_path: str) -> None:
        if end.kind in ("dialogue", "dialogue_warp_out"):
            err = validate_dialogue_text(end.dialogue, allow_vanilla_commands=allow_vanilla)
            if err:
                add("error", "invalid_end_dialogue", f"{field_path}.dialogue", err)

    for c_idx, cut in enumerate(ev.scenes):
        _validate_cut(cut, f"scenes.{c_idx}", branch_depth=0, active_branch_stack=frozenset())

    _validate_end_behavior(ev.end_behavior, "end_behavior")
    for bid, br in ev.branches.items():
        _validate_end_behavior(br.end_behavior, f"branches.{bid}.end_behavior")

    if _aftermath_has_effects(ev.aftermath) and any(not b.rejoin for b in ev.branches.values()):
        add(
            "warning",
            "shared_aftermath_with_non_rejoining_branch",
            "aftermath",
            "Some branches end early without rejoining; top-level aftermath only applies on paths that finish the main script. Move branch-specific rewards into each branch's aftermath.",
            FixAction("move_aftermath_to_branches", "Copy aftermath into non-rejoining branches", "aftermath"),
        )

    level: ReadinessLevel = (
        "blocked" if any(i.level == "error" for i in issues)
        else "warnings" if any(i.level == "warning" for i in issues)
        else "ready"
    )
    return EventReadiness(level=level, issues=tuple(issues))


def _aftermath_has_effects(aftermath: EventAftermath) -> bool:
    return bool(
        aftermath.friendship_deltas
        or aftermath.items
        or aftermath.mail_tomorrow
        or aftermath.mail_today
        or aftermath.flags_to_set
        or aftermath.conversation_topics
        or aftermath.quests
        or aftermath.custom_trigger_actions
    )


def _clean_recipe_key(target_id: str) -> str:
    return target_id.strip().strip('"').strip()


def _escape_nested_event_action(action_str: str) -> str:
    # Event.CheckForNextCommand splits with SplitBySpaceQuoteAware (stripping unescaped quotes)
    # before SetSkipActions / Action re-joins with TryGetRemainder and parses via TriggerActionManager.
    return action_str.replace('"', r'\"')


def _effect_to_skip_action(effect: StoryEffect, character: dict[str, Any] | None, npc_id: str | None) -> str | None:
    actor = _resolve_actor(effect.actor, character, npc_id)
    m = effect.mode
    if m == "friendship":
        return f"AddFriendshipPoints {actor} {effect.amount}"
    if m in ("add_item", "item_above_head"):
        if effect.target_id:
            return f"AddItem {effect.target_id} {effect.count} {effect.quality}"
        return None
    if m == "remove_item" and effect.target_id:
        return f"RemoveItem {effect.target_id} {effect.count}"
    if m == "mail_tomorrow" and effect.target_id:
        return f"AddMail Current {effect.target_id}"
    if m == "mail_today" and effect.target_id:
        return f"AddMail Current {effect.target_id} now"
    if m == "set_flag" and effect.target_id:
        return f"AddMail Current {effect.target_id} received"
    if m == "conversation_topic" and effect.target_id:
        return f"AddConversationTopic {effect.target_id} {effect.days}"
    if m == "add_quest" and effect.target_id:
        return f"AddQuest {effect.target_id}"
    if m == "remove_quest" and effect.target_id:
        return f"RemoveQuest {effect.target_id}"
    if m == "money":
        return f"AddMoney {effect.amount}"
    if m == "add_world_state":
        # Stardew 1.6.15 TriggerActionManager has no action for Game1.worldStateIDs
        # (MarkActionApplied writes player.triggerActionsRun instead). Emit addWorldState live only.
        return None
    if m == "add_cooking_recipe" and effect.target_id:
        recipe = _clean_recipe_key(effect.target_id)
        return f'MarkCookingRecipeKnown Current "{recipe}"' if recipe else None
    if m == "add_crafting_recipe" and effect.target_id:
        recipe = _clean_recipe_key(effect.target_id)
        return f'MarkCraftingRecipeKnown Current "{recipe}"' if recipe else None
    if m == "trigger_action" and effect.target_id:
        return effect.target_id
    return None


def _effect_to_live_command(effect: StoryEffect, character: dict[str, Any] | None, npc_id: str | None) -> str:
    actor = _resolve_actor(effect.actor, character, npc_id)
    m = effect.mode
    if m == "friendship":
        return f"friendship {actor} {effect.amount}"
    if m == "item_above_head":
        return f"itemAboveHead {effect.target_id}"
    if m == "add_item":
        return f"action AddItem {effect.target_id} {effect.count} {effect.quality}"
    if m == "remove_item":
        return f"removeItem {effect.target_id}"
    if m == "mail_tomorrow":
        return f"mail {effect.target_id}"
    if m == "mail_today":
        return f"action AddMail Current {effect.target_id} now"
    if m == "set_flag":
        return f"addMailReceived {effect.target_id}"
    if m == "conversation_topic":
        return f"addConversationTopic {effect.target_id} {effect.days}"
    if m == "add_world_state":
        return f"addWorldState {effect.target_id}"
    if m == "remove_world_state":
        # Stardew 1.6.15 has no removeWorldState command; validate_event blocks this mode.
        return "null"
    if m == "money":
        return f"money {effect.amount}"
    if m == "add_quest":
        return f"addQuest {effect.target_id}"
    if m == "remove_quest":
        return f"removeQuest {effect.target_id}"
    if m == "add_cooking_recipe":
        recipe = _clean_recipe_key(effect.target_id)
        quoted = f'"{recipe}"' if " " in recipe else recipe
        return f"addCookingRecipe {quoted}"
    if m == "add_crafting_recipe":
        recipe = _clean_recipe_key(effect.target_id)
        quoted = f'"{recipe}"' if " " in recipe else recipe
        return f"addCraftingRecipe {quoted}"
    if m == "trigger_action":
        return f"action {_escape_nested_event_action(effect.target_id)}"
    return "null"


def _aftermath_to_effects(aftermath: EventAftermath) -> list[StoryEffect]:
    effects: list[StoryEffect] = []
    for idx, fd in enumerate(aftermath.friendship_deltas):
        effects.append(StoryEffect(id=f"af-f-{idx}", mode="friendship", actor=fd.actor, amount=fd.amount))
    for idx, it in enumerate(aftermath.items):
        mode: Any = "item_above_head" if it.hold_above_head else "add_item"
        effects.append(StoryEffect(id=f"af-i-{idx}", mode=mode, target_id=it.item_id, count=it.count, quality=it.quality))
    for idx, m in enumerate(aftermath.mail_tomorrow):
        effects.append(StoryEffect(id=f"af-mt-{idx}", mode="mail_tomorrow", target_id=m))
    for idx, m in enumerate(aftermath.mail_today):
        effects.append(StoryEffect(id=f"af-md-{idx}", mode="mail_today", target_id=m))
    for idx, fl in enumerate(aftermath.flags_to_set):
        effects.append(StoryEffect(id=f"af-fl-{idx}", mode="set_flag", target_id=fl))
    for idx, ct in enumerate(aftermath.conversation_topics):
        effects.append(StoryEffect(id=f"af-ct-{idx}", mode="conversation_topic", target_id=ct.topic_id, days=ct.days))
    for idx, q in enumerate(aftermath.quests):
        effects.append(StoryEffect(id=f"af-q-{idx}", mode="add_quest", target_id=q))
    for idx, ta in enumerate(aftermath.custom_trigger_actions):
        effects.append(StoryEffect(id=f"af-ta-{idx}", mode="trigger_action", target_id=ta))
    return effects


def _set_skip_command(pending: list[str]) -> str:
    """MF-4: NEVER emit bare `setSkipActions`; ALWAYS emit `setSkipActions Null` when empty."""
    return "setSkipActions " + ("#".join(_escape_nested_event_action(a) for a in pending) if pending else "Null")


def build_precondition_key(
    event: StoryEvent,
    *,
    character: dict[str, Any] | None = None,
    npc_id: str | None = None,
    events_by_id: dict[str, Any] | None = None,
) -> str:
    """Compile EventTrigger into a Stardew 1.6.15 Data/Events entry key (always includes trailing `/`)."""
    char = character or {"id": event.id, "internal_name": "NPC"}
    resolved_npc = npc_id or (exported_npc_id(char) if char.get("internal_name") else "$npc")
    eid = event_game_id(event, char) if character else (f"{{{{ModId}}}}_{event.game_event_slug}" if event.game_event_slug else event.id)
    tr = event.trigger
    conditions: list[str] = []

    if tr.max_hearts is not None and tr.min_hearts is not None:
        conditions.append(f"GameStateQuery PLAYER_HEARTS Current {resolved_npc} {tr.min_hearts} {tr.max_hearts}")
    elif tr.min_friendship_points is not None:
        if tr.min_friendship_points > 0:
            conditions.append(f"Friendship {resolved_npc} {tr.min_friendship_points}")
    elif tr.min_hearts is not None and tr.min_hearts > 0:
        conditions.append(f"Friendship {resolved_npc} {tr.min_hearts * 250}")

    for other_npc, pts in tr.extra_npc_friendships:
        other_resolved = _resolve_actor(other_npc, character, resolved_npc)
        conditions.append(f"Friendship {other_resolved} {pts}")

    conditions.append(f"Time {tr.time_start} {tr.time_end}")

    if tr.seasons:
        conditions.append("Season " + " ".join(tr.seasons))

    weathers = tuple(w for w in tr.weathers if w != "any")
    if weathers:
        simple = [w for w in weathers if w in ("sunny", "rainy")]
        advanced = [w for w in weathers if w not in ("sunny", "rainy")]
        if len(weathers) == 1 and simple:
            conditions.append(f"Weather {simple[0]}")
        else:
            wmap = {"sunny": "Sun", "rainy": "Rain", "storm": "Storm", "snow": "Snow", "wind": "Wind", "green_rain": "GreenRain"}
            tokens = " ".join(wmap[w] for w in weathers if w in wmap)
            if tokens:
                conditions.append(f"GameStateQuery WEATHER Here {tokens}")

    if tr.weekdays:
        conditions.append("DayOfWeek " + " ".join(tr.weekdays))

    if tr.relationship == "unmarried":
        conditions.append(f"GameStateQuery !PLAYER_NPC_RELATIONSHIP Current {resolved_npc} Married")
    elif tr.relationship == "dating":
        conditions.append(f"GameStateQuery PLAYER_NPC_RELATIONSHIP Current {resolved_npc} Dating")
    elif tr.relationship == "married":
        conditions.append(f"GameStateQuery PLAYER_NPC_RELATIONSHIP Current {resolved_npc} Married")
    elif tr.relationship == "roommate":
        conditions.append(f"GameStateQuery PLAYER_NPC_RELATIONSHIP Current {resolved_npc} Roommate")
    elif tr.relationship == "not_roommate":
        conditions.append(f"GameStateQuery !PLAYER_NPC_RELATIONSHIP Current {resolved_npc} Roommate")

    for not_spouse in tr.not_spouse_npcs:
        conditions.append(f"NotSpouse {_resolve_actor(not_spouse, character, resolved_npc)}")

    if tr.min_house_upgrade > 0:
        conditions.append(f"GameStateQuery PLAYER_FARMHOUSE_UPGRADE Current {tr.min_house_upgrade}")

    if tr.min_year is not None and tr.max_year is not None:
        conditions.append(f"GameStateQuery YEAR {tr.min_year} {tr.max_year}")
    elif tr.min_year == 1:
        conditions.append("GameStateQuery YEAR 1 1")
    elif tr.min_year is not None and tr.min_year >= 2:
        conditions.append(f"Year {tr.min_year}")
    elif tr.max_year is not None:
        conditions.append(f"GameStateQuery YEAR 1 {tr.max_year}")

    if tr.min_money > 0:
        conditions.append(f"HasMoney {tr.min_money}")
    if tr.require_spouse_bed:
        conditions.append("SpouseBed")
    if tr.no_festival_within_days is not None:
        conditions.append(f"NotUpcomingFestival {tr.no_festival_within_days}")

    present_list: list[str] = []
    if tr.require_npc_present:
        present_list.append(resolved_npc)
    for actor in tr.required_npcs_present:
        resolved = _resolve_actor(actor, character, resolved_npc)
        if resolved not in present_list:
            present_list.append(resolved)
    for actor in present_list:
        conditions.append(f"NpcVisibleHere {actor}")

    for actor in tr.required_npcs_visible:
        conditions.append(f"NpcVisible {_resolve_actor(actor, character, resolved_npc)}")

    if tr.exclude_festivals:
        conditions.append("NotFestivalDay")
    for pf in tr.exclude_passive_festivals:
        conditions.append(f"GameStateQuery !IS_PASSIVE_FESTIVAL_TODAY {pf}")

    lookup = events_by_id or {}
    for pid in tr.prerequisite_event_ids:
        target_eid = event_game_id(lookup[pid], char) if pid in lookup and character else pid
        conditions.append(f"SawEvent {target_eid}")
    for ex_id in tr.excluded_event_ids:
        target_eid = event_game_id(lookup[ex_id], char) if ex_id in lookup and character else ex_id
        conditions.append(f"NotSawEvent {target_eid}")

    for mail_id in tr.required_mail_ids:
        conditions.append(f"LocalMail {mail_id}")
    for mail_id in tr.excluded_mail_ids:
        conditions.append(f"NotLocalMail {mail_id}")
    for topic in tr.required_conversation_topics:
        conditions.append(f"ActiveDialogueEvent {topic}")
    for topic in tr.excluded_conversation_topics:
        conditions.append(f"NotActiveDialogueEvent {topic}")
    if tr.required_item_id:
        conditions.append(f"HasItem {tr.required_item_id}")

    granted_items = len(event.aftermath.items)
    for b in event.branches.values():
        granted_items = max(granted_items, len(b.aftermath.items))
    min_slots = max(tr.min_free_inventory_slots, granted_items)
    if min_slots > 0:
        conditions.append(f"FreeInventorySlots {min_slots}")

    if tr.entry_tiles:
        coords = " ".join(f"{x} {y}" for x, y in tr.entry_tiles)
        conditions.append(f"PlayerTile {coords}")
    if tr.chance is not None:
        conditions.append(f"Random {_format_float(tr.chance)}")
    for gsq in tr.custom_gsq:
        conditions.append(f"GameStateQuery {gsq}")
    for raw_p in tr.raw_preconditions:
        if raw_p.strip():
            conditions.append(raw_p.strip())

    # Trailing `/` ALWAYS on string event IDs (Stardew 1.6 rule)
    return eid + "/" + "/".join(conditions)


class _EventCompiler:
    def __init__(
        self,
        event: StoryEvent,
        assets: EventAssetPack,
        *,
        character: dict[str, Any] | None,
        world: dict[str, Any] | None,
        npc_id: str | None,
        mod_id: str | None,
        events_by_id: dict[str, Any] | None,
    ) -> None:
        self.event = event
        self.assets = assets
        self.character = character
        self.world = world
        self.npc_id = npc_id or (exported_npc_id(character) if character and character.get("internal_name") else None)
        self.mod_id = mod_id or (exported_mod_id(character) if character and character.get("internal_name") else None)
        self.events_by_id = events_by_id or {}

        char_for_id = character or {"id": event.id, "internal_name": "NPC"}
        self.event_game_id = (
            event_game_id(event, char_for_id)
            if character
            else (f"{{{{ModId}}}}_{event.game_event_slug}" if event.game_event_slug else event.id)
        )
        self.trigger_location = _resolve_location_name(event.trigger_location, world, character)
        self.entries_by_location: dict[str, dict[str, str]] = {}

        self.used_outfits: set[str] = set()
        self.used_props: set[str] = set()
        self.used_temp_actors: dict[str, str] = {}
        self.used_cutscene_maps: set[str] = set()

        self._compiled_branches: dict[tuple[str, str, str | None], str] = {}
        self._branch_key_counter = 0

    def _actor(self, name: str) -> str:
        return _resolve_actor(name, self.character, self.npc_id)

    def _resolve_cut_map_target(self, cut: SceneCut) -> tuple[str, str]:
        """Return (command_map_arg, new_active_location_name)."""
        if cut.map_ref.kind == "cutscene_map":
            cm = self.assets.get_cutscene_map(cut.map_ref.target_id)
            if cm is not None and not cm.vanilla_map:
                self.used_cutscene_maps.add(cm.id)
                return f"{{{{ModId}}}}_{cm.slug}", "Temp"
            # Vanilla temp map (e.g. ElliottSea, SebastianRide)
            return (cm.id if cm is not None else cut.map_ref.target_id), "Temp"
        if cut.map_ref.kind == "world_location":
            resolved = _resolve_location_name(cut.map_ref.target_id, self.world, self.character)
            return resolved, resolved
        return cut.map_ref.target_id, cut.map_ref.target_id

    def _collect_auto_header_actors(self, cut0: SceneCut) -> list[ActorPlacement]:
        """Include Cut 0 actors + any speaker/outfit actor absent from Cut 0 (at -100 -100 2)."""
        placements: list[ActorPlacement] = []
        seen: set[str] = set()
        temp_names: set[str] = set()

        for a in cut0.actors:
            if a.actor_id.startswith("temp:"):
                continue
            resolved = self._actor(a.actor_id)
            if resolved not in seen:
                seen.add(resolved)
                placements.append(a)

        def scan_beats(beats: tuple[Beat, ...]) -> None:
            for b in beats:
                for c in b.cues:
                    if isinstance(c, PropAction) and c.mode == "spawn_temp_actor":
                        if c.instance_name:
                            temp_names.add(c.instance_name)
                        if c.temp_actor_id:
                            ta = self.assets.get_temp_actor(c.temp_actor_id)
                            if ta:
                                temp_names.add(ta.slug)
                    elif isinstance(c, OutfitAction):
                        act = self._actor(c.actor)
                        if act not in seen and act != "farmer" and act not in temp_names:
                            seen.add(act)
                            placements.append(ActorPlacement(id=f"auto-{act}", actor_id=c.actor, x=-100, y=-100, facing=2, offstage=True))
                if isinstance(b.anchor, DialogueAnchor) and b.anchor.style in ("speak", "split_speak"):
                    act = self._actor(b.anchor.actor)
                    if act not in seen and act != "farmer" and act not in temp_names:
                        seen.add(act)
                        placements.append(ActorPlacement(id=f"auto-{act}", actor_id=b.anchor.actor, x=-100, y=-100, facing=2, offstage=True))
                elif isinstance(b.anchor, ChoiceAnchor) and b.anchor.mode == "quick_reply":
                    for opt in b.anchor.quick_options:
                        scan_beats(opt.beats)

        for cut in self.event.scenes:
            for a in cut.actors:
                if a.actor_id.startswith("temp:"):
                    if a.override_name:
                        temp_names.add(a.override_name)
                    ta = self.assets.get_temp_actor(a.actor_id)
                    if ta:
                        temp_names.add(ta.slug)
            scan_beats(cut.beats)
        for branch in self.event.branches.values():
            for seg in branch.segments:
                if isinstance(seg, SceneCut):
                    scan_beats(seg.beats)
                else:
                    scan_beats((seg,))
        return placements

    def _collect_guaranteed_linear_effects(self) -> list[str]:
        """MF-4: Collect ONLY skip actions guaranteed on every path before the first branching choice."""
        actions: list[str] = []
        hit_branch = False
        for cut in self.event.scenes:
            for beat in cut.beats:
                for cue in beat.cues:
                    if isinstance(cue, StoryEffect):
                        sa = _effect_to_skip_action(cue, self.character, self.npc_id)
                        if sa:
                            actions.append(sa)
                if isinstance(beat.anchor, ChoiceAnchor) and beat.anchor.mode in ("branch", "conditional_branch"):
                    hit_branch = True
                    break
            if hit_branch:
                break
        all_branches_rejoin = all(b.rejoin for b in self.event.branches.values())
        if not hit_branch or all_branches_rejoin:
            for eff in _aftermath_to_effects(self.event.aftermath):
                sa = _effect_to_skip_action(eff, self.character, self.npc_id)
                if sa:
                    actions.append(sa)
        return actions

    def _collect_segment_effects(self, segments: tuple[Beat | SceneCut, ...], aftermath: EventAftermath, include_main_aftermath: bool) -> list[str]:
        actions: list[str] = []
        for seg in segments:
            beats = seg.beats if isinstance(seg, SceneCut) else (seg,)
            for beat in beats:
                for cue in beat.cues:
                    if isinstance(cue, StoryEffect):
                        sa = _effect_to_skip_action(cue, self.character, self.npc_id)
                        if sa:
                            actions.append(sa)
                if isinstance(beat.anchor, ChoiceAnchor) and beat.anchor.mode in ("branch", "conditional_branch"):
                    return actions
        for eff in _aftermath_to_effects(aftermath):
            sa = _effect_to_skip_action(eff, self.character, self.npc_id)
            if sa:
                actions.append(sa)
        if include_main_aftermath:
            for eff in _aftermath_to_effects(self.event.aftermath):
                sa = _effect_to_skip_action(eff, self.character, self.npc_id)
                if sa:
                    actions.append(sa)
        return actions

    def compile(self) -> CompiledEvent:
        cut0 = self.event.scenes[0]
        header_actors = self._collect_auto_header_actors(cut0)

        state: dict[str, Any] = {
            "active_loc": self.trigger_location,
            "positions": {},
            "camera": (cut0.camera_start.x, cut0.camera_start.y),
            "looping_actors": set(),
            "question_count": 0,
            "pending_skip": self._collect_guaranteed_linear_effects(),
            "swapped_outfits": set(),
            "static_props": {},
            "tas_props": {},
            "has_async_walk": False,
            "needs_deferred_skippable": False,
        }

        for a in header_actors:
            resolved = self._actor(a.actor_id)
            state["positions"][resolved] = (a.x, a.y)

        cam_x, cam_y = self._resolve_camera_start(cut0, state)
        state["camera"] = (cam_x, cam_y)

        cut0_map_arg, cut0_active_loc = self._resolve_cut_map_target(cut0)
        needs_map_switch = cut0.map_ref.kind == "cutscene_map" or cut0_active_loc != self.trigger_location
        farmer_in_cut0 = next((a for a in cut0.actors if a.actor_id == "farmer"), None)
        needs_farm_guard = (
            self.trigger_location == "Farm"
            and not needs_map_switch
            and farmer_in_cut0 is not None
        )
        cut0_setup_cmds = self._build_cut_setup_commands(
            cut0, state, is_cut0=True, include_farm_guard=needs_farm_guard
        )
        needs_black_viewport = (
            needs_map_switch
            or needs_farm_guard
            or bool(cut0_setup_cmds)
            or cut0.transition_in.kind in ("black_reveal", "fade_unfade", "stay_black")
        )

        cam_header = "-1000 -1000" if needs_black_viewport else f"{cam_x} {cam_y}"
        actors_header = " ".join(
            f"{self._actor(a.actor_id)} {-100 if a.offstage else a.x} {-100 if a.offstage else a.y} {a.facing}"
            for a in header_actors
        )
        if not actors_header:
            actors_header = "farmer 0 0 2"

        cmds: list[str] = [cut0.music or "continue", cam_header, actors_header]

        if state["pending_skip"]:
            cmds.append(_set_skip_command(state["pending_skip"]))
        if self.event.skippable and not self.event.skip_after_intro:
            cmds.append("skippable")

        if needs_map_switch:
            if cut0.map_ref.kind == "cutscene_map":
                cmds.append(f"changeToTemporaryMap {cut0_map_arg} false")
            else:
                cmds.append(f"changeLocation {cut0_map_arg}")
            state["active_loc"] = cut0_active_loc
            for a in cut0.actors:
                if a.actor_id.startswith("temp:"):
                    continue
                resolved = self._actor(a.actor_id)
                tx, ty = (-100, -100) if a.offstage else (a.x, a.y)
                cut0_setup_cmds.insert(0, f"faceDirection {resolved} {a.facing} true")
                cut0_setup_cmds.insert(0, f"warp {resolved} {tx} {ty}")

        if cut0_setup_cmds:
            if len(cut0_setup_cmds) > 1:
                cmds.append("beginSimultaneousCommand")
                cmds.extend(cut0_setup_cmds)
                cmds.append("endSimultaneousCommand")
            else:
                cmds.extend(cut0_setup_cmds)

        if needs_black_viewport and cut0.transition_in.kind != "stay_black":
            if cut0.transition_in.kind == "fade_unfade":
                cmds.append("fade unfade")
            if cut0.camera_start.mode == "follow":
                cmds.append("viewport -100 -100 true unfreeze")
            else:
                clamp_str = " clamp" if cut0.camera_start.clamp else ""
                cmds.append(f"viewport {cam_x} {cam_y}{clamp_str} true")
            if cut0.transition_in.pan_during_fade_in is not None:
                vx, vy, pms = cut0.transition_in.pan_during_fade_in
                cmds.append(f"viewport move {vx} {vy} {pms}")

        if self.event.skippable and self.event.skip_after_intro:
            if cut0.transition_in.kind == "stay_black" and cut0.beats:
                state["needs_deferred_skippable"] = True
            else:
                cmds.append("skippable")

        all_segments: list[Beat | SceneCut] = list(cut0.beats)
        all_segments.extend(self.event.scenes[1:])
        terminated = self._compile_segments(
            all_segments,
            cmds,
            state,
            terminal_end=self.event.end_behavior,
            terminal_aftermath=self.event.aftermath,
        )
        if not terminated:
            if state["needs_deferred_skippable"]:
                cmds.append("skippable")
                state["needs_deferred_skippable"] = False
            self._emit_terminal_ending(cmds, state, self.event.end_behavior, self.event.aftermath)

        primary_key = build_precondition_key(
            self.event,
            character=self.character,
            npc_id=self.npc_id,
            events_by_id=self.events_by_id,
        )
        self.entries_by_location.setdefault(self.trigger_location, {})[primary_key] = "/".join(cmds)

        repeat_id: str | None = None
        if self.event.trigger.repeat == "daily" and self.mod_id:
            repeat_id = self.event_game_id.replace("{{ModId}}", self.mod_id)

        return CompiledEvent(
            event_id=self.event_game_id,
            primary_key=primary_key,
            trigger_location=self.trigger_location,
            entries_by_location=self.entries_by_location,
            repeat_event_id=repeat_id,
            used_outfits=tuple(sorted(self.used_outfits)),
            used_props=tuple(sorted(self.used_props)),
            used_temp_actors=tuple(sorted(self.used_temp_actors.items())),
            used_cutscene_maps=tuple(sorted(self.used_cutscene_maps)),
        )

    def _resolve_camera_start(self, cut: SceneCut, state: dict[str, Any]) -> tuple[int, int]:
        if cut.camera_start.mode == "actor":
            resolved = self._actor(cut.camera_start.actor)
            if resolved in state["positions"]:
                return state["positions"][resolved]
            for a in cut.actors:
                if self._actor(a.actor_id) == resolved:
                    return (a.x, a.y)
        return (cut.camera_start.x, cut.camera_start.y)

    def _build_temp_actor_commands(
        self,
        sheet: TempActorSheet,
        x: int,
        y: int,
        facing: int,
        instance_name: str,
    ) -> list[str]:
        """MF-7: Pass quoted human displayName for character temp actors & wire portrait via changePortrait."""
        eff_name = instance_name or sheet.slug
        self.used_temp_actors[sheet.id] = eff_name
        tex = sheet.slug if sheet.vanilla_texture else f"{{{{ModId}}}}_{sheet.slug}"
        if " " in tex:
            tex = f'"{tex}"'
        breather = "true" if sheet.is_breather else "false"
        if sheet.actor_subtype == "animal":
            type_arg = "Animal"
        elif sheet.actor_subtype == "monster":
            type_arg = "Monster"
        else:
            human = (sheet.display_name or sheet.name or sheet.slug).replace('"', "")
            type_arg = f'"{human}"'
        cmds = [f"addTemporaryActor {tex} {sheet.frame_width} {sheet.frame_height} {x} {y} {facing} {breather} {type_arg} {eff_name}"]
        if sheet.portrait_ref is not None:
            cmds.append(f"changePortrait {eff_name} p")
        return cmds

    def _build_prop_spawn_command(
        self,
        prop: PropAsset,
        *,
        instance_id: str,
        x: float,
        y: float,
        depth_mode: DepthLayer,
        flip: bool,
        color_hex: str | None,
        motion: tuple[float, float] | None,
        acceleration: tuple[float, float] | None,
        state: dict[str, Any],
        cue: PropAction | None = None,
        init_prop: InitialPropPlacement | None = None,
    ) -> str:
        """S-2 & MF-3: Auto-dispatch staticSprite vs temporaryAnimatedSprite with exact scale & depth math."""
        self.used_props.add(prop.id)
        tex = f"Mods/{{{{ModId}}}}/EventProps/{prop.slug}"
        if _is_static_prop_dispatch(prop, cue=cue, init_prop=init_prop):
            int_id = _static_sprite_int_id(self.event.id, instance_id or prop.id)
            if instance_id:
                state["static_props"][instance_id] = int_id
            raw_depth = _static_raw_depth(y, depth_mode)
            return (
                f"specificTemporarySprite staticSprite {tex} "
                f"{prop.src_x} {prop.src_y} {prop.frame_width} {prop.frame_height} "
                f"{_format_float(x)} {_format_float(y)} {int_id} {_format_float(raw_depth)}"
            )
        tile_depth = _tas_tile_depth(y, depth_mode)
        if instance_id:
            state["tas_props"][instance_id] = (x, y)
        loops = 1 if prop.mode in ("once", "hold_last") else prop.loops
        parts = [
            "temporaryAnimatedSprite",
            tex,
            str(prop.src_x),
            str(prop.src_y),
            str(prop.frame_width),
            str(prop.frame_height),
            str(prop.frame_ms),
            str(prop.frame_count),
            str(loops),
            _format_float(x),
            _format_float(y),
            "false",
            "true" if flip else "false",
            _format_float(tile_depth),
            "0",
            str(prop.scale),
            "0",
            "0",
            "0",
        ]
        if color_hex:
            r, g, b = parse_hex_rgb(color_hex)
            parts.extend(["color", f"#{r:02X}{g:02X}{b:02X}"])
        if prop.mode == "hold_last":
            parts.append("hold_last_frame")
        if prop.mode == "ping_pong":
            parts.append("ping_pong")
        if motion is not None:
            parts.extend(["motion", _format_float(motion[0]), _format_float(motion[1])])
        if acceleration is not None:
            parts.extend(["acceleration", _format_float(acceleration[0]), _format_float(acceleration[1])])
        return " ".join(parts)

    def _build_cut_setup_commands(
        self,
        cut: SceneCut,
        state: dict[str, Any],
        *,
        is_cut0: bool,
        include_farm_guard: bool = False,
    ) -> list[str]:
        cmds: list[str] = []

        # MF-7: ALWAYS stop looping advancedMoves on Cut 1+ before warping actors!
        if not is_cut0:
            cmds.append("stopAdvancedMoves")
            state["has_async_walk"] = False
            state["looping_actors"].clear()

        ambient = mood_to_stardew_ambient(cut.ambient_mood)
        if ambient is not None:
            cmds.append(f"ambientLight {ambient[0]} {ambient[1]} {ambient[2]}")
        if cut.ambient_mood.bg_color_hex:
            r, g, b = parse_hex_rgb(cut.ambient_mood.bg_color_hex)
            cmds.append(f"bgColor {r} {g} {b}")

        for rect in cut.invisible_rects:
            if rect.width == 1 and rect.height == 1:
                cmds.append(f"makeInvisible {rect.x} {rect.y}")
            else:
                cmds.append(f"makeInvisible {rect.x} {rect.y} {rect.width} {rect.height}")

        for ov in cut.tile_overrides:
            if ov.action == "remove":
                cmds.append(f"removeTile {ov.x} {ov.y} {ov.layer}")
            else:
                cmds.append(f"changeMapTile {ov.layer} {ov.x} {ov.y} {ov.tile_index}")

        for a in cut.actors:
            if a.actor_id.startswith("temp:"):
                ta = self.assets.get_temp_actor(a.actor_id)
                if ta is not None:
                    eff = a.override_name or ta.slug
                    cmds.extend(self._build_temp_actor_commands(ta, a.x, a.y, a.facing, eff))
                    state["positions"][eff] = (a.x, a.y)
                continue
            resolved = self._actor(a.actor_id)
            tx, ty = (-100, -100) if a.offstage else (a.x, a.y)
            state["positions"][resolved] = (tx, ty)
            if not is_cut0:
                cmds.append(f"warp {resolved} {tx} {ty}")
                cmds.append(f"faceDirection {resolved} {a.facing} true")
            elif include_farm_guard and resolved == "farmer":
                # MF-10 Farm front-door override guard
                cmds.append(f"warp farmer {tx} {ty} true")
                cmds.append(f"faceDirection farmer {a.facing} true")
            if a.outfit_id:
                outfit = self.assets.get_outfit(a.outfit_id)
                if outfit is not None and outfit.suffix:
                    self.used_outfits.add(outfit.id)
                    if outfit.sprite_ref is not None or outfit.placeholder:
                        cmds.append(f"changeSprite {resolved} {outfit.suffix}")
                    if outfit.portrait_ref is not None:
                        cmds.append(f"changePortrait {resolved} {outfit.suffix}")
                    state["swapped_outfits"].add(resolved)
            if a.pixel_offset != (0, 0):
                cmds.append(f"positionOffset {resolved} {a.pixel_offset[0]} {a.pixel_offset[1]}")
            if a.initial_pose_frame is not None:
                if resolved == "farmer":
                    cmds.append(f"showFrame {a.initial_pose_frame}")
                else:
                    cmds.append(f"showFrame {resolved} {a.initial_pose_frame}")
            if a.initial_clip_id:
                clip = self.assets.get_clip(a.initial_clip_id)
                if clip is not None:
                    frames = clip.expanded_frames()
                    if frames:
                        loop_flag = "true" if clip.mode in ("loop", "ping_pong") else "false"
                        flip_flag = "true" if clip.flip else "false"
                        f_str = " ".join(str(f) for f in frames)
                        cmds.append(f"animate {resolved} {flip_flag} {loop_flag} {clip.frame_ms} {f_str}")
                        if loop_flag == "true":
                            state["looping_actors"].add(resolved)
            if a.hide_shadow:
                cmds.append(f"hideShadow {resolved} true")
            if a.swimming:
                cmds.append(f"swimming {resolved}")

        for ip in cut.initial_props:
            if ip.prop_asset_id:
                prop = self.assets.get_prop(ip.prop_asset_id)
                if prop is not None:
                    cmds.append(
                        self._build_prop_spawn_command(
                            prop,
                            instance_id=ip.instance_id,
                            x=ip.x,
                            y=ip.y,
                            depth_mode=ip.depth_mode,
                            flip=ip.flip,
                            color_hex=ip.color_hex,
                            motion=None,
                            acceleration=None,
                            state=state,
                            init_prop=ip,
                        )
                    )
            elif ip.item_id:
                cmds.append(f"addObject {int(ip.x)} {int(ip.y)} {ip.item_id}")
            elif ip.big_craftable_id:
                cmds.append(f"addBigProp {int(ip.x)} {int(ip.y)} {ip.big_craftable_id}")
            elif ip.lantern_radius is not None:
                cmds.append(f"addLantern 735 {int(ip.x)} {int(ip.y)} {ip.lantern_radius}")

        return cmds

    def _compile_scene_cut_transition(self, cut: SceneCut, cmds: list[str], state: dict[str, Any]) -> None:
        tr = cut.transition_in
        if tr.kind in ("global_fade", "black_reveal", "stay_black"):
            cmds.append(f"globalFade {_format_float(tr.fade_out_speed)}" if tr.fade_out_speed != 0.007 else "globalFade")
        elif tr.kind == "fade":
            cmds.append("fade")
        cmds.append("viewport -1000 -1000")

        map_arg, new_loc = self._resolve_cut_map_target(cut)
        if cut.map_ref.kind == "cutscene_map":
            cmds.append(f"changeToTemporaryMap {map_arg} false")
            state["active_loc"] = "Temp"
        elif new_loc != state["active_loc"]:
            cmds.append(f"changeLocation {map_arg}")
            state["active_loc"] = new_loc

        if cut.music and cut.music != "continue":
            cmds.append(f"playMusic {cut.music}")

        setup_cmds = self._build_cut_setup_commands(cut, state, is_cut0=False)
        if setup_cmds:
            if len(setup_cmds) > 1:
                cmds.append("beginSimultaneousCommand")
                cmds.extend(setup_cmds)
                cmds.append("endSimultaneousCommand")
            else:
                cmds.extend(setup_cmds)

        cam_x, cam_y = self._resolve_camera_start(cut, state)
        state["camera"] = (cam_x, cam_y)
        if tr.kind != "stay_black":
            if tr.kind == "fade_unfade":
                cmds.append("fade unfade")
            if cut.camera_start.mode == "follow":
                cmds.append("viewport -100 -100 true unfreeze")
            else:
                clamp_str = " clamp" if cut.camera_start.clamp else ""
                cmds.append(f"viewport {cam_x} {cam_y}{clamp_str} true")
            if tr.pan_during_fade_in is not None:
                vx, vy, pms = tr.pan_during_fade_in
                cmds.append(f"viewport move {vx} {vy} {pms}")

    def _compile_walk(self, walk: WalkAction, state: dict[str, Any], *, force_advanced: bool = False) -> list[str]:
        actor = self._actor(walk.actor)
        cmds: list[str] = []
        if actor in state["looping_actors"] and not walk.ignore_movement_anim:
            cmds.append(f"stopAnimation {actor}")
            state["looping_actors"].discard(actor)
        if walk.speed is not None:
            cmds.append(f"speed {actor} {walk.speed}")
        if not walk.waypoints:
            return cmds

        cur_x, cur_y = state["positions"].get(actor, (walk.waypoints[0].x, walk.waypoints[0].y))
        use_advanced = force_advanced or (not walk.blocking) or walk.loop or any(w.pause_ms > 0 for w in walk.waypoints)

        if use_advanced:
            tokens: list[str] = []
            for wp in walk.waypoints:
                dx = wp.x - cur_x
                dy = wp.y - cur_y
                if dx != 0:
                    tokens.extend([str(dx), "0"])
                if dy != 0:
                    tokens.extend(["0", str(dy)])
                if wp.pause_ms > 0:
                    face_dir = wp.facing if wp.facing is not None else 2
                    tokens.extend([str(ADV_DIR.get(face_dir, 2)), str(wp.pause_ms)])
                elif wp.facing is not None and dx == 0 and dy == 0:
                    tokens.extend([str(ADV_DIR.get(wp.facing, 2)), "0"])
                cur_x, cur_y = wp.x, wp.y
            # MF-10: Preserve final_facing via trailing (ADV_DIR[dir], 0)!
            if walk.final_facing is not None:
                tokens.extend([str(ADV_DIR.get(walk.final_facing, 2)), "0"])
            if tokens:
                loop_str = "true" if walk.loop else "false"
                cmds.append(f"advancedMove {actor} {loop_str} " + " ".join(tokens))
                state["has_async_walk"] = True
            state["positions"][actor] = (cur_x, cur_y)
            return cmds

        for idx, wp in enumerate(walk.waypoints):
            is_last = idx == len(walk.waypoints) - 1
            dx = wp.x - cur_x
            dy = wp.y - cur_y
            end_face = wp.facing if wp.facing is not None else (walk.final_facing if is_last and walk.final_facing is not None else None)
            if dx != 0 and dy != 0:
                x_face = 1 if dx > 0 else 3
                y_face = end_face if end_face is not None else (2 if dy > 0 else 0)
                cmds.append(f"move {actor} {dx} 0 {x_face}")
                cmds.append(f"move {actor} 0 {dy} {y_face}")
            elif dx != 0:
                face = end_face if end_face is not None else (1 if dx > 0 else 3)
                cmds.append(f"move {actor} {dx} 0 {face}")
            elif dy != 0:
                face = end_face if end_face is not None else (2 if dy > 0 else 0)
                cmds.append(f"move {actor} 0 {dy} {face}")
            cur_x, cur_y = wp.x, wp.y
        state["positions"][actor] = (cur_x, cur_y)
        return cmds

    def _compile_single_cue(self, cue: Cue, state: dict[str, Any]) -> list[str]:
        if isinstance(cue, SpriteAction):
            actor = self._actor(cue.actor)
            if cue.mode == "pose":
                if actor == "farmer":
                    if cue.flip:
                        return [f"showFrame farmer {cue.frame} true"]
                    return [f"showFrame {cue.frame}"]
                if cue.flip:
                    return [f"showFrame {actor} {cue.frame} true"]
                return [f"showFrame {actor} {cue.frame}"]
            if cue.mode == "kiss_frame":
                if actor == "farmer":
                    return ["showFrame 101"]
                return [f"showKissFrame {actor} {'true' if cue.flip else 'false'}"]
            if cue.mode == "stop":
                state["looping_actors"].discard(actor)
                if cue.end_frame >= 0:
                    return [f"stopAnimation {actor} {cue.end_frame}"]
                return [f"stopAnimation {actor}"]
            if cue.mode == "animate":
                if cue.clip_id:
                    clip = self.assets.get_clip(cue.clip_id)
                    if clip is not None:
                        frames = clip.expanded_frames()
                        frame_ms = clip.frame_ms
                        flip = clip.flip
                        anim_mode = clip.mode
                    else:
                        frames, frame_ms, flip, anim_mode = (), cue.frame_ms, cue.flip, cue.anim_mode
                else:
                    frames_list = [s.frame for s in cue.inline_steps for _ in range(max(1, s.repeat))]
                    if cue.anim_mode == "ping_pong" and len(frames_list) > 2:
                        frames_list.extend(reversed(frames_list[1:-1]))
                    frames = tuple(frames_list)
                    frame_ms, flip, anim_mode = cue.frame_ms, cue.flip, cue.anim_mode
                if not frames:
                    return []
                loop_str = "true" if anim_mode in ("loop", "ping_pong") else "false"
                flip_str = "true" if flip else "false"
                if loop_str == "true":
                    state["looping_actors"].add(actor)
                return [f"animate {actor} {flip_str} {loop_str} {frame_ms} " + " ".join(str(f) for f in frames)]
            return []

        if isinstance(cue, ActorMotion):
            actor = self._actor(cue.actor)
            if cue.mode == "stop_patrols":
                state["has_async_walk"] = False
                return ["stopAdvancedMoves next" if cue.wait_next_tile else "stopAdvancedMoves"]
            if cue.mode == "set_speed":
                return [f"speed {actor} {cue.speed}"]
            if cue.mode == "face":
                d = cue.facing if cue.facing is not None else 2
                return [f"faceDirection {actor} {d} true" if cue.continue_immediately else f"faceDirection {actor} {d}"]
            if cue.mode == "warp":
                tx, ty = (-100, -100) if cue.offstage else (cue.x, cue.y)
                state["positions"][actor] = (tx, ty)
                out = [f"warp {actor} {tx} {ty}"]
                if cue.facing is not None:
                    out.append(f"faceDirection {actor} {cue.facing} true")
                return out
            if cue.mode == "position_offset":
                return [f"positionOffset {actor} {cue.dx_px} {cue.dy_px}"]
            if cue.mode == "draw_offset":
                return [f"drawOffset {actor} {cue.dx_px} {cue.dy_px}"]
            return []

        if isinstance(cue, WalkAction):
            return self._compile_walk(cue, state, force_advanced=not cue.blocking)

        if isinstance(cue, ActorFx):
            actor = self._actor(cue.actor)
            eff = cue.effect
            if eff == "emote":
                return [f"emote {actor} {cue.emote_id} true" if cue.no_sound else f"emote {actor} {cue.emote_id}"]
            if eff == "jump":
                if abs(cue.velocity - 8.0) > 1e-6:
                    return [f"jump {actor} {_format_float(cue.velocity)}"]
                return [f"jump {actor}"]
            if eff == "shake":
                return [f"shake {actor} {cue.duration_ms}"]
            if eff == "jitter_start":
                return ["startJittering"]
            if eff == "jitter_stop":
                return ["stopJittering"]
            if eff == "eyes":
                return [f"eyes {cue.eye_state} {cue.blink_timer_ms}"]
            if eff == "farmer_eat":
                return [f"farmerEat {cue.item_id}"]
            if eff == "swim_start":
                return [f"swimming {actor}"]
            if eff == "swim_stop":
                return [f"stopSwimming {actor}"]
            if eff == "hide_shadow":
                return [f"hideShadow {actor} true"]
            if eff == "show_shadow":
                return [f"hideShadow {actor} false"]
            if eff == "text_above_head":
                return [f'textAboveHead {actor} "{_escape_speech(cue.text)}"']
            return []

        if isinstance(cue, OutfitAction):
            actor = self._actor(cue.actor)
            out: list[str] = []
            if cue.outfit_id is None and not cue.raw_suffix:
                if cue.apply_sprite:
                    out.append(f"changeSprite {actor}")
                if cue.apply_portrait:
                    out.append(f"changePortrait {actor}")
                state["swapped_outfits"].discard(actor)
                return out
            suffix = cue.raw_suffix
            has_sprite, has_portrait = cue.apply_sprite, cue.apply_portrait
            if cue.outfit_id:
                outfit = self.assets.get_outfit(cue.outfit_id)
                if outfit is not None:
                    self.used_outfits.add(outfit.id)
                    suffix = outfit.suffix
                    has_sprite = cue.apply_sprite and (outfit.sprite_ref is not None or outfit.placeholder)
                    has_portrait = cue.apply_portrait and (outfit.portrait_ref is not None)
            if suffix:
                if has_sprite:
                    out.append(f"changeSprite {actor} {suffix}")
                if has_portrait:
                    out.append(f"changePortrait {actor} {suffix}")
                state["swapped_outfits"].add(actor)
            return out

        if isinstance(cue, PropAction):
            px, py = cue.x, cue.y
            if (px is None or py is None) and cue.actor:
                pos = state["positions"].get(self._actor(cue.actor))
                if pos is not None:
                    px = float(pos[0]) if px is None else px
                    py = float(pos[1]) if py is None else py
            px = 0.0 if px is None else px
            py = 0.0 if py is None else py

            if cue.mode == "spawn_prop" and cue.prop_asset_id:
                prop = self.assets.get_prop(cue.prop_asset_id)
                if prop is None:
                    return []
                return [
                    self._build_prop_spawn_command(
                        prop,
                        instance_id=cue.instance_id,
                        x=px,
                        y=py,
                        depth_mode=cue.depth_mode,
                        flip=cue.flip,
                        color_hex=cue.color_hex,
                        motion=cue.motion,
                        acceleration=cue.acceleration,
                        state=state,
                        cue=cue,
                    )
                ]
            if cue.mode == "spawn_item":
                if cue.big_craftable_id:
                    return [f"addBigProp {int(px)} {int(py)} {cue.big_craftable_id}"]
                if cue.item_id:
                    return [f"addObject {int(px)} {int(py)} {cue.item_id}"]
                return []
            if cue.mode == "spawn_temp_actor" and cue.temp_actor_id:
                ta = self.assets.get_temp_actor(cue.temp_actor_id)
                if ta is None:
                    return []
                eff = cue.instance_name or ta.slug
                state["positions"][eff] = (int(px), int(py))
                return self._build_temp_actor_commands(ta, int(px), int(py), cue.facing, eff)
            if cue.mode == "remove_prop":
                if cue.clear_all:
                    state["static_props"].clear()
                    state["tas_props"].clear()
                    return ["removeTemporarySprites"]
                if cue.instance_id and cue.instance_id in state["static_props"]:
                    int_id = state["static_props"].pop(cue.instance_id)
                    return [f"specificTemporarySprite removeSprite {int_id}"]
                if cue.instance_id and cue.instance_id in state["tas_props"]:
                    sx, sy = state["tas_props"].pop(cue.instance_id)
                    return [f"removeSprite {int(sx)} {int(sy)}"]
                if cue.instance_id and cue.instance_id.isdigit():
                    return [f"specificTemporarySprite removeSprite {cue.instance_id}"]
                return [f"removeSprite {int(px)} {int(py)}"]
            if cue.mode == "fx_preset":
                p = cue.preset
                if p == "floating_heart":
                    return [f"specificTemporarySprite heart {int(px)} {int(py)}"]
                if p == "sword_swipe":
                    return [f"specificTemporarySprite swordswipe {int(px)} {int(py)}"]
                if p == "lantern_glow":
                    return [f"addLantern 735 {int(px)} {int(py)} {cue.light_radius}"]
                if p == "screen_flash":
                    return [f"screenFlash {_format_float(cue.intensity)}"]
                if p == "thunder_flash":
                    return [f"screenFlash {_format_float(cue.intensity)}", "playSound thunder"]
                row_map = {
                    "sparkles": 10,
                    "smoke": 5,
                    "splash": 28,
                    "electric_sparks": 27,
                    "explosion_puff": 4,
                }
                row = cue.preset_row if cue.preset_row is not None else row_map.get(p, 10)
                frames = cue.preset_frames if cue.preset_frames is not None else 8
                fms = cue.preset_frame_ms if cue.preset_frame_ms is not None else 50
                flip_str = " true" if cue.flip else ""
                return [f"temporarySprite {int(px)} {int(py)} {row} {frames} {fms}{flip_str}"]
            return []

        if isinstance(cue, CameraAction):
            if cue.mode == "follow_farmer":
                return ["viewport -100 -100 true unfreeze"]
            if cue.mode in ("snap_tile", "snap_actor"):
                tx, ty = int(cue.x), int(cue.y)
                if cue.mode == "snap_actor" and cue.actor:
                    pos = state["positions"].get(self._actor(cue.actor))
                    if pos is not None:
                        tx, ty = pos
                state["camera"] = (tx, ty)
                if tx <= -100 and ty <= -100:
                    return [f"viewport {tx} {ty}"]
                clamp_str = " clamp" if cue.clamp else ""
                return [f"viewport {tx} {ty}{clamp_str} true"]
            if cue.mode in ("pan_to_tile", "pan_to_actor"):
                if cue.pan_velocity is not None:
                    vx, vy = cue.pan_velocity
                else:
                    tx, ty = float(cue.x), float(cue.y)
                    if cue.mode == "pan_to_actor" and cue.actor:
                        pos = state["positions"].get(self._actor(cue.actor))
                        if pos is not None:
                            tx, ty = float(pos[0]), float(pos[1])
                    cur_cx, cur_cy = state["camera"]
                    dx_px = (tx - cur_cx) * 64.0
                    dy_px = (ty - cur_cy) * 64.0
                    ticks = max(1, round(cue.duration_ms / 16.6667))
                    vx = round(dx_px / ticks)
                    vy = round(dy_px / ticks)
                    if vx == 0 and abs(dx_px) >= 16.0:
                        vx = 1 if dx_px > 0 else -1
                    if vy == 0 and abs(dy_px) >= 16.0:
                        vy = 1 if dy_px > 0 else -1
                    state["camera"] = (int(round(cur_cx + (vx * ticks) / 64.0)), int(round(cur_cy + (vy * ticks) / 64.0)))
                out = [f"viewport move {vx} {vy} {cue.duration_ms}"]
                if cue.wait_until_done:
                    out.append(f"pause {cue.duration_ms}")
                return out
            return []

        if isinstance(cue, MoodAudioAction):
            m = cue.mode
            if m == "ambient":
                amb = mood_to_stardew_ambient(
                    AmbientMood(
                        lighting_mode=cue.lighting_mode,
                        tint_hex=cue.tint_hex,
                        darkness=cue.darkness,
                        ambient_rgb=cue.ambient_rgb,
                    )
                )
                return [f"ambientLight {amb[0]} {amb[1]} {amb[2]}"] if amb is not None else []
            if m == "glow":
                r, g, b = parse_hex_rgb(cue.tint_hex)
                return [f"glow {r} {g} {b} {'true' if cue.hold else 'false'}"]
            if m == "stop_glow":
                return ["stopGlowing"]
            if m == "bg_color":
                r, g, b = parse_hex_rgb(cue.tint_hex)
                return [f"bgColor {r} {g} {b}"]
            if m == "fade_out_async":
                return [f"globalFade {_format_float(cue.speed)} true"]
            if m == "fade_in_async":
                return [f"globalFadeToClear {_format_float(cue.speed)} true"]
            if m == "play_music":
                return [f"playMusic {cue.track_or_cue or 'none'}"]
            if m == "stop_music":
                return ["stopMusic"]
            if m == "play_sound":
                return [f"playSound {cue.track_or_cue}"]
            if m == "stop_sound":
                return [f"stopSound {cue.track_or_cue}"]
            return []

        if isinstance(cue, TileAction):
            if cue.mode == "change_tile":
                return [f"changeMapTile {cue.layer} {cue.x} {cue.y} {cue.tile_index}"]
            if cue.mode == "remove_tile":
                return [f"removeTile {cue.x} {cue.y} {cue.layer}"]
            if cue.mode == "make_invisible":
                if cue.width == 1 and cue.height == 1:
                    return [f"makeInvisible {cue.x} {cue.y}"]
                return [f"makeInvisible {cue.x} {cue.y} {cue.width} {cue.height}"]
            if cue.mode == "do_action":
                return [f"doAction {cue.x} {cue.y}"]
            return []

        if isinstance(cue, RawCommand):
            return [c for c in cue.commands if c.strip()]

        return []

    def _compile_smooth_slides(self, slides: list[ActorMotion]) -> list[str]:
        """MF-10: Interleave concurrent smooth positionOffset slides per step with shared pause."""
        if not slides:
            return []
        max_steps = max(s.smooth_steps for s in slides)
        step_ms = slides[0].step_ms
        per_slide: list[tuple[str, list[tuple[int, int]]]] = []
        for s in slides:
            actor = self._actor(s.actor)
            n = max(1, s.smooth_steps)
            step_deltas: list[tuple[int, int]] = []
            acc_x = acc_y = 0
            for idx in range(1, n + 1):
                target_x = round(s.dx_px * idx / n)
                target_y = round(s.dy_px * idx / n)
                step_deltas.append((target_x - acc_x, target_y - acc_y))
                acc_x, acc_y = target_x, target_y
            per_slide.append((actor, step_deltas))

        out: list[str] = []
        for step_idx in range(max_steps):
            for actor, deltas in per_slide:
                if step_idx < len(deltas):
                    dx, dy = deltas[step_idx]
                    out.append(f"positionOffset {actor} {dx} {dy}")
            out.append(f"pause {step_ms}")
        return out

    def _compile_color_pulse(self, cue: MoodAudioAction) -> list[str]:
        """P-2: Expand color_pulse sequence into rhythmic glow + pause commands."""
        out: list[str] = []
        for idx, color_hex in enumerate(cue.pulse_colors):
            r, g, b = parse_hex_rgb(color_hex)
            out.append(f"glow {r} {g} {b} false")
            if idx < len(cue.pulse_colors) - 1 or cue.pulse_interval_ms > 0:
                out.append(f"pause {cue.pulse_interval_ms}")
        return out

    def _compile_beat_cues(self, beat: Beat, cmds: list[str], state: dict[str, Any], *, inline_only: bool = False) -> None:
        if not beat.cues:
            return
        instant_cmds: list[str] = []
        effect_cues: list[StoryEffect] = []
        smooth_slides: list[ActorMotion] = []
        color_pulses: list[MoodAudioAction] = []
        pan_waits: list[CameraAction] = []

        for cue in beat.cues:
            if isinstance(cue, StoryEffect):
                effect_cues.append(cue)
            elif isinstance(cue, ActorMotion) and cue.mode == "position_offset" and cue.smooth_steps > 1:
                smooth_slides.append(cue)
            elif isinstance(cue, MoodAudioAction) and cue.mode == "color_pulse":
                color_pulses.append(cue)
            elif isinstance(cue, CameraAction) and cue.mode in ("pan_to_tile", "pan_to_actor") and cue.wait_until_done:
                pan_waits.append(cue)
            else:
                instant_cmds.extend(self._compile_single_cue(cue, state))

        if instant_cmds:
            if len(instant_cmds) > 1 and not inline_only:
                cmds.append("beginSimultaneousCommand")
                cmds.extend(instant_cmds)
                cmds.append("endSimultaneousCommand")
            else:
                cmds.extend(instant_cmds)

        for eff in effect_cues:
            live_cmd = _effect_to_live_command(eff, self.character, self.npc_id)
            skip_action = _effect_to_skip_action(eff, self.character, self.npc_id)
            if skip_action and skip_action in state["pending_skip"]:
                state["pending_skip"].remove(skip_action)
                if not inline_only:
                    cmds.extend([
                        "beginSimultaneousCommand",
                        live_cmd,
                        _set_skip_command(state["pending_skip"]),
                        "endSimultaneousCommand",
                    ])
                else:
                    cmds.append(live_cmd)
                    cmds.append(_set_skip_command(state["pending_skip"]))
            else:
                cmds.append(live_cmd)

        for cam in pan_waits:
            cmds.extend(self._compile_single_cue(cam, state))

        if smooth_slides:
            cmds.extend(self._compile_smooth_slides(smooth_slides))

        for cp in color_pulses:
            cmds.extend(self._compile_color_pulse(cp))

    def _compile_quick_reply_option(self, beats: tuple[Beat, ...], state: dict[str, Any]) -> str:
        """Gap #1: Compile ordered Beats inside a QuickReplyOption into `\\`-separated commands."""
        opt_cmds: list[str] = []
        sub_state = {
            **state,
            "positions": dict(state["positions"]),
            "looping_actors": set(state["looping_actors"]),
            "pending_skip": list(state["pending_skip"]),
            "swapped_outfits": set(state["swapped_outfits"]),
            "static_props": dict(state["static_props"]),
            "tas_props": dict(state["tas_props"]),
        }
        for b in beats:
            self._compile_beat_cues(b, opt_cmds, sub_state, inline_only=True)
            if b.anchor is not None:
                self._compile_simple_anchor(b.anchor, opt_cmds, sub_state)
        return "\\".join(opt_cmds) if opt_cmds else "null"

    def _compile_simple_anchor(self, anchor: Anchor, cmds: list[str], state: dict[str, Any]) -> None:
        if isinstance(anchor, DialogueAnchor):
            actor = self._actor(anchor.actor)
            if anchor.style == "message":
                cmds.append(f'message "{_escape_speech(anchor.text)}"')
            elif anchor.style == "split_speak":
                joined = "~".join(_escape_speech(t) for t in anchor.split_texts)
                cmds.append(f'splitSpeak {actor} "{joined}"')
            elif anchor.style == "banner":
                cmds.append(f'showTextAboveHead {actor} "{_escape_speech(anchor.text)}"')
            else:
                text = _escape_speech(anchor.text)
                if anchor.expression and not text.endswith(anchor.expression):
                    text += anchor.expression
                cmds.append(f'speak {actor} "{text}"')
        elif isinstance(anchor, PauseAnchor):
            cmds.append(f"pause {anchor.duration_ms}")
        elif isinstance(anchor, WalkAction):
            cmds.extend(self._compile_walk(anchor, state, force_advanced=False))
        elif isinstance(anchor, WaitMotionAnchor):
            if anchor.mode == "all":
                cmds.append("waitForAllStationary")
                state["has_async_walk"] = False
            else:
                actor = self._actor(anchor.actor or "$npc")
                if anchor.target_tile is not None:
                    cmds.append(f"proceedPosition {actor} {anchor.target_tile[0]} {anchor.target_tile[1]}")
                else:
                    cmds.append(f"proceedPosition {actor}")
        elif isinstance(anchor, FadeAnchor):
            if anchor.direction == "to_clear":
                if anchor.use_fade_unfade:
                    cmds.append("fade unfade")
                else:
                    cmds.append(f"globalFadeToClear {_format_float(anchor.speed)}")
            else:
                if anchor.use_global_fade:
                    cmds.append(f"globalFade {_format_float(anchor.speed)}" if anchor.speed != 0.007 else "globalFade")
                else:
                    cmds.append("fade")
        elif isinstance(anchor, RawCommand):
            cmds.extend(c for c in anchor.commands if c.strip())

    def _compile_branch_entry(
        self,
        branch_id: str,
        active_loc_at_choice: str,
        parent_state: dict[str, Any],
        merge_key: str | None,
        merge_end_locs: set[str],
    ) -> str:
        """Compile a ChoiceBranch into `entries_by_location[active_loc_at_choice]` (MF-1)."""
        cache_key = (branch_id, active_loc_at_choice, merge_key)
        if cache_key in self._compiled_branches:
            return self._compiled_branches[cache_key]

        branch = self.event.branches[branch_id]
        h = hashlib.sha256(f"{self.event.id}\x00{branch_id}\x00{active_loc_at_choice}".encode("utf-8")).hexdigest()[:10]
        branch_key = f"{self.event_game_id}_b_{h}"
        self._compiled_branches[cache_key] = branch_key

        branch_state: dict[str, Any] = {
            "active_loc": active_loc_at_choice,
            "positions": dict(parent_state["positions"]),
            "camera": parent_state["camera"],
            "looping_actors": set(parent_state["looping_actors"]),
            "question_count": parent_state["question_count"],
            "pending_skip": self._collect_segment_effects(
                branch.segments, branch.aftermath, include_main_aftermath=branch.rejoin
            ),
            "swapped_outfits": set(parent_state["swapped_outfits"]),
            "static_props": dict(parent_state["static_props"]),
            "tas_props": dict(parent_state["tas_props"]),
            "has_async_walk": parent_state["has_async_walk"],
        }

        b_cmds: list[str] = []
        if branch_state["pending_skip"] or parent_state["pending_skip"]:
            b_cmds.append(_set_skip_command(branch_state["pending_skip"]))

        terminated = self._compile_segments(
            list(branch.segments),
            b_cmds,
            branch_state,
            terminal_end=branch.end_behavior,
            terminal_aftermath=branch.aftermath,
        )
        if not terminated:
            self._emit_aftermath_effects(b_cmds, branch_state, branch.aftermath)
            if branch.rejoin and merge_key is not None:
                merge_end_locs.add(branch_state["active_loc"])
                b_cmds.append(f"switchEvent {merge_key}")
            else:
                self._emit_terminal_ending(b_cmds, branch_state, branch.end_behavior, EventAftermath())

        if not b_cmds:
            b_cmds.append("end")
        self.entries_by_location.setdefault(active_loc_at_choice, {})[branch_key] = "/".join(b_cmds)
        return branch_key

    @staticmethod
    def _beat_reveals_scene(beat: Beat) -> bool:
        for cue in beat.cues:
            if isinstance(cue, CameraAction):
                if cue.mode in ("follow_farmer", "pan_to_tile", "pan_to_actor"):
                    return True
                if cue.mode == "snap_actor":
                    return True
                if cue.mode == "snap_tile" and not (cue.x <= -100 and cue.y <= -100):
                    return True
            elif isinstance(cue, MoodAudioAction) and cue.mode == "fade_in_async":
                return True
        return isinstance(beat.anchor, FadeAnchor) and beat.anchor.direction == "to_clear"

    def _compile_segments(
        self,
        segments: list[Beat | SceneCut],
        cmds: list[str],
        state: dict[str, Any],
        *,
        terminal_end: EndBehavior,
        terminal_aftermath: EventAftermath,
    ) -> bool:
        """Compile ordered Beat/SceneCut segments. Returns True if execution terminated via branch/switchEvent."""
        for idx, seg in enumerate(segments):
            if isinstance(seg, SceneCut):
                self._compile_scene_cut_transition(seg, cmds, state)
                if state.get("needs_deferred_skippable"):
                    cmds.append("skippable")
                    state["needs_deferred_skippable"] = False
                remaining_after_cut = segments[idx + 1:]
                sub_list: list[Beat | SceneCut] = list(seg.beats) + remaining_after_cut
                return self._compile_segments(
                    sub_list, cmds, state, terminal_end=terminal_end, terminal_aftermath=terminal_aftermath
                )

            anchor = seg.anchor
            if state.get("needs_deferred_skippable") and isinstance(anchor, (DialogueAnchor, ChoiceAnchor)) and not self._beat_reveals_scene(seg):
                cmds.append("skippable")
                state["needs_deferred_skippable"] = False

            self._compile_beat_cues(seg, cmds, state)
            if anchor is None:
                if state.get("needs_deferred_skippable") and self._beat_reveals_scene(seg):
                    cmds.append("skippable")
                    state["needs_deferred_skippable"] = False
                continue

            if not isinstance(anchor, ChoiceAnchor):
                self._compile_simple_anchor(anchor, cmds, state)
                if state.get("needs_deferred_skippable") and self._beat_reveals_scene(seg):
                    cmds.append("skippable")
                    state["needs_deferred_skippable"] = False
                continue

            if anchor.mode == "set_split":
                if state["question_count"] > 0:
                    cmds.append("resetVariable")
                opts = "#".join((anchor.prompt, *anchor.split_options))
                cmds.append(f'question null "{opts}"')
                state["question_count"] += 1
                continue

            if anchor.mode == "quick_reply":
                # Guard command-0 quickQuestion with `pause 1`
                if len(cmds) <= 3:
                    cmds.append("pause 1")
                header = "#".join((anchor.prompt, *(o.label for o in anchor.quick_options)))
                bodies = [self._compile_quick_reply_option(o.beats, state) for o in anchor.quick_options]
                cmds.append("quickQuestion " + header + "".join("(break)" + b for b in bodies))
                continue

            remaining = segments[idx + 1:]
            active_loc = state["active_loc"]

            if anchor.mode == "conditional_branch":
                cond = anchor.condition_flag_or_answer.strip()
                true_branch = self.event.branches.get(anchor.if_true_branch_id)
                false_branch = self.event.branches.get(anchor.if_false_branch_id) if anchor.if_false_branch_id else None
                need_merge = bool(remaining) and (
                    (true_branch is not None and true_branch.rejoin)
                    or (false_branch is not None and false_branch.rejoin)
                )
                merge_key: str | None = None
                if need_merge:
                    mh = hashlib.sha256(f"{self.event.id}\x00merge\x00{seg.id}\x00{active_loc}".encode("utf-8")).hexdigest()[:10]
                    merge_key = f"{self.event_game_id}_m_{mh}"
                merge_end_locs: set[str] = set()
                true_key = self._compile_branch_entry(anchor.if_true_branch_id, active_loc, state, merge_key, merge_end_locs)
                if cond:
                    cmds.append(f"fork {cond} {true_key}")
                else:
                    cmds.append(f"fork {true_key}")
                if anchor.if_false_branch_id and false_branch is not None:
                    false_key = self._compile_branch_entry(anchor.if_false_branch_id, active_loc, state, merge_key, merge_end_locs)
                    cmds.append(f"switchEvent {false_key}")
                    if need_merge and merge_key is not None:
                        self._emit_merge_continuation(remaining, merge_key, merge_end_locs, state, terminal_end, terminal_aftermath)
                    return True
                if need_merge and merge_key is not None:
                    merge_end_locs.add(active_loc)
                    cmds.append(f"switchEvent {merge_key}")
                    self._emit_merge_continuation(remaining, merge_key, merge_end_locs, state, terminal_end, terminal_aftermath)
                    return True
                continue

            if anchor.mode == "branch":
                if state["question_count"] > 0 and len(anchor.branch_options) == 2:
                    cmds.append("resetVariable")
                any_rejoin = any(
                    self.event.branches[o.branch_id].rejoin
                    for o in anchor.branch_options
                    if o.branch_id in self.event.branches
                )
                need_merge = bool(remaining) and any_rejoin
                merge_key = None
                if need_merge:
                    mh = hashlib.sha256(f"{self.event.id}\x00merge\x00{seg.id}\x00{active_loc}".encode("utf-8")).hexdigest()[:10]
                    merge_key = f"{self.event_game_id}_m_{mh}"
                merge_end_locs = set()

                branch_keys = [
                    self._compile_branch_entry(o.branch_id, active_loc, state, merge_key, merge_end_locs)
                    for o in anchor.branch_options
                ]
                if len(anchor.branch_options) == 2:
                    q_key = anchor.question_key or "fork0"
                    q_text = "#".join((anchor.prompt, anchor.branch_options[0].label, anchor.branch_options[1].label))
                    cmds.append(f'question {q_key} "{q_text}"')
                    state["question_count"] += 1
                    if q_key == "fork1":
                        cmds.append(f"fork {branch_keys[1]}")
                        cmds.append(f"switchEvent {branch_keys[0]}")
                    else:
                        cmds.append(f"fork {branch_keys[0]}")
                        cmds.append(f"switchEvent {branch_keys[1]}")
                else:
                    if len(cmds) <= 3:
                        cmds.append("pause 1")
                    header = "#".join((anchor.prompt, *(o.label for o in anchor.branch_options)))
                    cmds.append("quickQuestion " + header + "".join(f"(break)switchEvent {bk}" for bk in branch_keys))

                if need_merge and merge_key is not None:
                    self._emit_merge_continuation(remaining, merge_key, merge_end_locs, state, terminal_end, terminal_aftermath)
                return True

        return False

    def _emit_merge_continuation(
        self,
        remaining: list[Beat | SceneCut],
        merge_key: str,
        end_locs: set[str],
        base_state: dict[str, Any],
        terminal_end: EndBehavior,
        terminal_aftermath: EventAftermath,
    ) -> None:
        """MF-1: Emit rejoin continuation into Data/Events/<end_loc> for every distinct end location."""
        for loc in sorted(end_locs or {base_state["active_loc"]}):
            m_state = {
                **base_state,
                "active_loc": loc,
                "positions": dict(base_state["positions"]),
                "looping_actors": set(base_state["looping_actors"]),
                "pending_skip": list(base_state["pending_skip"]),
                "swapped_outfits": set(base_state["swapped_outfits"]),
                "static_props": dict(base_state["static_props"]),
                "tas_props": dict(base_state["tas_props"]),
            }
            m_cmds: list[str] = []
            terminated = self._compile_segments(
                remaining, m_cmds, m_state, terminal_end=terminal_end, terminal_aftermath=terminal_aftermath
            )
            if not terminated:
                self._emit_terminal_ending(m_cmds, m_state, terminal_end, terminal_aftermath)
            self.entries_by_location.setdefault(loc, {})[merge_key] = "/".join(m_cmds)

    def _emit_aftermath_effects(self, cmds: list[str], state: dict[str, Any], aftermath: EventAftermath) -> None:
        for eff in _aftermath_to_effects(aftermath):
            live_cmd = _effect_to_live_command(eff, self.character, self.npc_id)
            skip_action = _effect_to_skip_action(eff, self.character, self.npc_id)
            if skip_action and skip_action in state["pending_skip"]:
                state["pending_skip"].remove(skip_action)
                cmds.extend([
                    "beginSimultaneousCommand",
                    live_cmd,
                    _set_skip_command(state["pending_skip"]),
                    "endSimultaneousCommand",
                ])
            else:
                cmds.append(live_cmd)

    def _emit_terminal_ending(
        self,
        cmds: list[str],
        state: dict[str, Any],
        end: EndBehavior,
        aftermath: EventAftermath,
    ) -> None:
        self._emit_aftermath_effects(cmds, state, aftermath)

        for actor in sorted(state["swapped_outfits"]):
            cmds.append(f"changeSprite {actor}")
            cmds.append(f"changePortrait {actor}")

        if end.return_location:
            ret_loc = _resolve_location_name(end.return_location, self.world, self.character)
            if ret_loc != state["active_loc"]:
                cmds.append("globalFade 0.007")
                cmds.append("viewport -1000 -1000")
                cmds.append(f"changeLocation {ret_loc}")
                state["active_loc"] = ret_loc

        actor = self._actor(end.actor)
        k = end.kind
        if k == "standard":
            cmds.append("end")
        elif k == "dialogue":
            cmds.append(f'end dialogue {actor} "{_escape_speech(end.dialogue)}"')
        elif k == "warp_out":
            cmds.append("end warpOut")
        elif k == "dialogue_warp_out":
            cmds.append(f'end dialogueWarpOut {actor} "{_escape_speech(end.dialogue)}"')
        elif k == "position":
            cmds.append(f"end position {end.x} {end.y}")
        elif k == "invisible":
            cmds.append(f"end invisible {actor}")
        elif k == "invisible_warp_out":
            cmds.append(f"end invisibleWarpOut {actor}")
        elif k == "new_day":
            cmds.append("end newDay")
        elif k == "bed":
            cmds.append("end bed")
        elif k == "wedding":
            cmds.append("end wedding")
        else:
            cmds.append("end")


def compile_event(
    event: StoryEvent | dict[str, Any],
    assets: EventAssetPack | dict[str, Any] | None = None,
    *,
    character: dict[str, Any] | None = None,
    world: dict[str, Any] | None = None,
    npc_id: str | None = None,
    mod_id: str | None = None,
    events_by_id: dict[str, Any] | None = None,
) -> CompiledEvent:
    """Compile a single v2 StoryEvent (or auto-migrated v1 dict) into Stardew 1.6.15 Data/Events entries."""
    ev = parse_event(event, world=world, character=character)
    pack = parse_event_assets(assets)
    compiler = _EventCompiler(
        ev,
        pack,
        character=character,
        world=world,
        npc_id=npc_id,
        mod_id=mod_id,
        events_by_id=events_by_id,
    )
    return compiler.compile()


def _collect_ready_referenced_assets(
    character: dict[str, Any],
    pack: EventAssetPack,
    world: dict[str, Any] | None,
) -> tuple[set[str], set[str], set[str], set[str]]:
    """Return (outfit_ids, prop_ids, temp_actor_ids, cutscene_map_ids) used by ready events."""
    outfits: set[str] = set()
    props: set[str] = set()
    temp_actors: set[str] = set()
    cutscene_maps: set[str] = set()
    events_raw = character.get("events", []) if isinstance(character.get("events"), list) else []

    def scan_beat(beat: Beat) -> None:
        for cue in beat.cues:
            if isinstance(cue, OutfitAction) and cue.outfit_id:
                outfits.add(cue.outfit_id)
            elif isinstance(cue, PropAction):
                if cue.mode == "spawn_prop" and cue.prop_asset_id:
                    props.add(cue.prop_asset_id)
                elif cue.mode == "spawn_temp_actor" and cue.temp_actor_id:
                    ta = pack.get_temp_actor(cue.temp_actor_id)
                    if ta is not None and not ta.vanilla_texture:
                        temp_actors.add(ta.id)
        if isinstance(beat.anchor, ChoiceAnchor) and beat.anchor.mode == "quick_reply":
            for opt in beat.anchor.quick_options:
                for sub_beat in opt.beats:
                    scan_beat(sub_beat)

    def scan_cut(cut: SceneCut) -> None:
        if cut.map_ref.kind == "cutscene_map":
            cm = pack.get_cutscene_map(cut.map_ref.target_id)
            if cm is not None and not cm.vanilla_map:
                cutscene_maps.add(cm.id)
        for actor in cut.actors:
            if actor.outfit_id:
                outfits.add(actor.outfit_id)
            if actor.actor_id.startswith("temp:"):
                ta = pack.get_temp_actor(actor.actor_id)
                if ta is not None and not ta.vanilla_texture:
                    temp_actors.add(ta.id)
        for ip in cut.initial_props:
            if ip.prop_asset_id:
                props.add(ip.prop_asset_id)
        for beat in cut.beats:
            scan_beat(beat)

    for raw in events_raw:
        is_ready = raw.status == "ready" if isinstance(raw, StoryEvent) else (
            raw.get("status") == "ready" if isinstance(raw, dict) and raw.get("schema_version") == 2
            else isinstance(raw, dict) and isinstance(raw.get("story"), dict) and raw["story"].get("stage") == "ready"
        )
        if not is_ready:
            continue
        try:
            ev = parse_event(raw, world=world, character=character)
        except ValueError:
            continue
        for cut in ev.scenes:
            scan_cut(cut)
        for br in ev.branches.values():
            for seg in br.segments:
                if isinstance(seg, SceneCut):
                    scan_cut(seg)
                else:
                    scan_beat(seg)
    return outfits, props, temp_actors, cutscene_maps


def validate_event_pack(
    character: dict[str, Any],
    assets: EventAssetPack | dict[str, Any] | None,
    *,
    world: dict[str, Any] | None = None,
    project_root: str | Path | None = None,
) -> list[dict[str, str]]:
    """Verify non-placeholder EventAssetPack files exist on disk before Content Patcher export."""
    issues: list[dict[str, str]] = []
    if assets is None:
        return issues
    try:
        pack = parse_event_assets(assets)
    except EventAssetError as exc:
        return [{"level": "error", "field": "event_assets", "message": str(exc)}]

    root = Path(project_root) if project_root is not None else None
    used_outfits, used_props, used_temp_actors, used_cutscene_maps = _collect_ready_referenced_assets(
        character, pack, world
    )

    def check_file(ref: dict[str, Any] | str | None, *, field_path: str, label: str, required: bool, used_by_ready: bool) -> None:
        level = "error" if used_by_ready else "warning"
        if ref is None:
            if required and used_by_ready:
                issues.append({
                    "level": "error",
                    "field": field_path,
                    "message": f"Event asset '{label}' has no file attached. Paint, build, or import it before exporting.",
                })
            return
        if root is None:
            if used_by_ready:
                issues.append({
                    "level": "error",
                    "field": field_path,
                    "message": f"Save the project before exporting so event asset '{label}' can be bundled from disk.",
                })
            return
        try:
            src = resolve_event_asset_path(ref, root)
        except EventAssetError as exc:
            issues.append({"level": "error", "field": field_path, "message": str(exc)})
            return
        if src is None or not src.is_file():
            issues.append({
                "level": level,
                "field": field_path,
                "message": f"Event asset file for '{label}' was not found on disk.",
            })

    for idx, outfit in enumerate(pack.outfits):
        if outfit.placeholder:
            continue
        used = outfit.id in used_outfits
        label = outfit.name or outfit.id
        if outfit.sprite_ref is None and outfit.portrait_ref is None:
            if used:
                issues.append({
                    "level": "error",
                    "field": f"event_assets.outfits.{idx}",
                    "message": f"Event outfit '{label}' needs a sprite or portrait sheet before exporting.",
                })
        else:
            check_file(outfit.sprite_ref, field_path=f"event_assets.outfits.{idx}.sprite_ref", label=f"{label} sprite", required=False, used_by_ready=used)
            check_file(outfit.portrait_ref, field_path=f"event_assets.outfits.{idx}.portrait_ref", label=f"{label} portrait", required=False, used_by_ready=used)

    for idx, prop in enumerate(pack.props):
        if prop.placeholder:
            continue
        check_file(
            prop.texture_ref,
            field_path=f"event_assets.props.{idx}.texture_ref",
            label=prop.name or prop.id,
            required=True,
            used_by_ready=(prop.id in used_props),
        )

    for idx, ta in enumerate(pack.temp_actors):
        if ta.placeholder or ta.vanilla_texture:
            continue
        used = ta.id in used_temp_actors
        label = ta.name or ta.id
        check_file(ta.sprite_ref, field_path=f"event_assets.temp_actors.{idx}.sprite_ref", label=f"{label} sprite", required=True, used_by_ready=used)
        check_file(ta.portrait_ref, field_path=f"event_assets.temp_actors.{idx}.portrait_ref", label=f"{label} portrait", required=False, used_by_ready=used)

    for idx, cm in enumerate(pack.cutscene_maps):
        if cm.placeholder or cm.vanilla_map:
            continue
        used = cm.id in used_cutscene_maps
        label = cm.name or cm.id
        check_file(cm.tmx_ref, field_path=f"event_assets.cutscene_maps.{idx}.tmx_ref", label=f"{label} map", required=True, used_by_ready=used)
        for s_idx, sheet_ref in enumerate(cm.custom_tilesheets):
            check_file(
                sheet_ref,
                field_path=f"event_assets.cutscene_maps.{idx}.custom_tilesheets.{s_idx}",
                label=f"{label} tilesheet",
                required=True,
                used_by_ready=used,
            )
    return issues


def compile_event_pack(
    character: dict[str, Any],
    assets: EventAssetPack | dict[str, Any] | None = None,
    world: dict[str, Any] | None = None,
    project_root: str | Path | None = None,
    *,
    npc_id: str | None = None,
    mod_id: str | None = None,
    v2_only: bool = False,
) -> CompiledEventPack:
    """Compile all ready events and referenced EventAssetPack files into Content Patcher 2.x patches."""
    pack = parse_event_assets(assets)
    resolved_mod_id = mod_id or exported_mod_id(character)
    resolved_npc_id = npc_id or exported_npc_id(character)
    events_raw = character.get("events", []) if isinstance(character.get("events"), list) else []
    by_id = {
        (e.id if isinstance(e, StoryEvent) else e.get("id")): e
        for e in events_raw
        if isinstance(e, StoryEvent) or (isinstance(e, dict) and isinstance(e.get("id"), str))
    }

    compiled_events: list[CompiledEvent] = []
    entries_by_location: dict[str, dict[str, str]] = {}
    repeat_event_ids: list[str] = []
    used_outfits: set[str] = set()
    used_props: set[str] = set()
    used_temp_actors: dict[str, str] = {}
    used_cutscene_maps: set[str] = set()

    for raw in events_raw:
        if v2_only and not isinstance(raw, StoryEvent) and not is_v2_event(raw):
            continue
        is_ready = raw.status == "ready" if isinstance(raw, StoryEvent) else (
            raw.get("status") == "ready" if isinstance(raw, dict) and raw.get("schema_version") == 2
            else isinstance(raw, dict) and isinstance(raw.get("story"), dict) and raw["story"].get("stage") == "ready"
        )
        if not is_ready:
            continue
        ev = parse_event(raw, world=world, character=character)
        ce = compile_event(
            ev,
            pack,
            character=character,
            world=world,
            npc_id=resolved_npc_id,
            mod_id=resolved_mod_id,
            events_by_id=by_id,
        )
        compiled_events.append(ce)
        for loc, entries in ce.entries_by_location.items():
            entries_by_location.setdefault(loc, {}).update(entries)
        if ce.repeat_event_id:
            repeat_event_ids.append(ce.repeat_event_id)
        used_outfits.update(ce.used_outfits)
        used_props.update(ce.used_props)
        for ta_id, eff_name in ce.used_temp_actors:
            used_temp_actors[ta_id] = eff_name
        used_cutscene_maps.update(ce.used_cutscene_maps)

    asset_load_patches: list[dict[str, Any]] = []
    asset_files: dict[str, bytes | dict[str, Any]] = {}
    root = Path(project_root) if project_root is not None else None

    for outfit_id in sorted(used_outfits):
        outfit = pack.get_outfit(outfit_id)
        if outfit is None or not outfit.suffix:
            continue
        actor_name = _resolve_actor(outfit.actor_id, character, resolved_npc_id)
        if outfit.sprite_ref is not None:
            src = resolve_event_asset_path(outfit.sprite_ref, root)
            if src is not None and src.is_file():
                dest = f"assets/event_outfits/{outfit.id}_sprite.png"
                asset_files[dest] = src.read_bytes()
                asset_load_patches.append({"Action": "Load", "Target": f"Characters/{actor_name}_{outfit.suffix}", "FromFile": dest})
        if outfit.portrait_ref is not None:
            src = resolve_event_asset_path(outfit.portrait_ref, root)
            if src is not None and src.is_file():
                dest = f"assets/event_outfits/{outfit.id}_portrait.png"
                asset_files[dest] = src.read_bytes()
                asset_load_patches.append({"Action": "Load", "Target": f"Portraits/{actor_name}_{outfit.suffix}", "FromFile": dest})

    for prop_id in sorted(used_props):
        prop = pack.get_prop(prop_id)
        if prop is None:
            continue
        src = resolve_event_asset_path(prop.texture_ref, root)
        if src is not None and src.is_file():
            dest = f"assets/event_props/{prop.slug}.png"
            asset_files[dest] = src.read_bytes()
            asset_load_patches.append({"Action": "Load", "Target": f"Mods/{{{{ModId}}}}/EventProps/{prop.slug}", "FromFile": dest})

    for ta_id, eff_name in sorted(used_temp_actors.items()):
        ta = pack.get_temp_actor(ta_id)
        if ta is None or ta.vanilla_texture:
            continue
        prefix_dir = "Animals" if ta.actor_subtype == "animal" else "Characters/Monsters" if ta.actor_subtype == "monster" else "Characters"
        src = resolve_event_asset_path(ta.sprite_ref, root)
        if src is not None and src.is_file():
            dest = f"assets/event_actors/{ta.slug}.png"
            asset_files[dest] = src.read_bytes()
            asset_load_patches.append({"Action": "Load", "Target": f"{prefix_dir}/{{{{ModId}}}}_{ta.slug}", "FromFile": dest})
        if ta.portrait_ref is not None:
            psrc = resolve_event_asset_path(ta.portrait_ref, root)
            if psrc is not None and psrc.is_file():
                pdest = f"assets/event_actors/{ta.slug}_portrait.png"
                asset_files[pdest] = psrc.read_bytes()
                asset_load_patches.append({"Action": "Load", "Target": f"Portraits/{eff_name}_p", "FromFile": pdest})

    for cm_id in sorted(used_cutscene_maps):
        cm = pack.get_cutscene_map(cm_id)
        if cm is None or cm.vanilla_map:
            continue
        src = resolve_event_asset_path(cm.tmx_ref, root)
        if src is not None and src.is_file():
            dest = f"assets/event_maps/{cm.slug}/map.tmx"
            # MF-6: Guarantee Outdoors: T / Indoors: T property on exported CutsceneMap TMX!
            asset_files[dest] = ensure_tmx_outdoors_property(src.read_bytes(), is_outdoors=cm.is_outdoors)
            asset_load_patches.append({"Action": "Load", "Target": f"Maps/{{{{ModId}}}}_{cm.slug}", "FromFile": dest})
            for sheet_ref in cm.custom_tilesheets:
                sheet_src = resolve_event_asset_path(sheet_ref, root)
                if sheet_src is not None and sheet_src.is_file():
                    asset_files[f"assets/event_maps/{cm.slug}/{sheet_src.name}"] = sheet_src.read_bytes()

    # MF-13: Load Data/Events/<CustomLoc> patches emitted strictly BEFORE EditData story patches
    pre_story_patches: list[dict[str, Any]] = []
    if world and isinstance(world.get("locations"), list):
        from .world import exported_location_id
        for loc in world["locations"]:
            if not isinstance(loc, dict) or loc.get("spouse_room"):
                continue
            loc_id = exported_location_id(loc, character)
            if loc_id in entries_by_location:
                ev_file = f"assets/events/{loc_id}.json"
                asset_files[ev_file] = {}
                pre_story_patches.append({"Action": "Load", "Target": f"Data/Events/{loc_id}", "FromFile": ev_file})

    event_patches = [
        {"Action": "EditData", "Target": f"Data/Events/{loc}", "Entries": entries}
        for loc, entries in entries_by_location.items()
    ]

    return CompiledEventPack(
        pre_story_patches=pre_story_patches,
        event_patches=event_patches,
        asset_load_patches=asset_load_patches,
        asset_files=asset_files,
        repeat_event_ids=repeat_event_ids,
        compiled_events=compiled_events,
    )
