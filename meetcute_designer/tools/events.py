"""Seven focused, flat, provider-safe v2 Heart Events Studio tools (<25 KB combined, depth <= 6).

Tools:
1. inspect_heart_event (read-only): lossless single-event inspection + sprite frame bounds + readiness.
2. inspect_scene_map (read-only): 4-tier MapGeometry lookup + landmarks + 25x15 ASCII grid + tile/path check.
3. manage_heart_event: create/update/remove StoryEvent (all 35 trigger fields, notes, aftermath,
   end_behavior incl. branch aftermath/ending, plus add_scene/delete_scene/reorder_scenes).
4. edit_event_stage: stage cast (merge/replace/remove preserving human coords), outfits, starting props,
   camera, music, lighting mood, transition, tile overrides, and invisible rects with walkability warnings.
5. edit_event_script: dialogue, narrative beats, choices, quick-reply sub-beats, branches,
   delete_branch, reorder_beats, and split_scene (preserving parallel cues and portrait mood).
6. direct_event_beat: attach/update/remove choreography cues across all 11 Cue kinds, insert silent
   action beats, and set blocking walks with walkability warnings (always routes to Step 4).
7. manage_event_asset: full CRUD (create/update/delete) over EventAssetPack with ready AnimationClips
   on verified existing frames, reference guards on delete, and canonical story:asset:* receipt anchors.
"""
from __future__ import annotations

from dataclasses import replace
import re
from typing import Any, Literal, cast
import uuid

from meetcute_core.artwork import ArtworkValidationError, inspect_artwork
from meetcute_core.event_assets import (
    ANIM_MODES,
    CUTSCENE_MAP_SOURCES,
    DEPTH_LAYERS,
    TEMP_ACTOR_SUBTYPES,
    TILE_LAYERS,
    AnimMode,
    AnimationClip,
    CutsceneMap,
    CutsceneMapSource,
    DepthLayer,
    EventAssetError,
    EventAssetPack,
    EventOutfit,
    FrameStep,
    PropAsset,
    TempActorSheet,
    TempActorSubtype,
    TileOverride,
    event_assets_structure_issues,
    parse_event_assets,
    resolve_event_asset_path,
    serialize_event_assets,
)
from meetcute_core.game_scene_assets import CURATED_FARMER_POSES, FARMER_MAX_FRAME
from meetcute_core.map_geometry import (
    MapGeometry,
    MapGeometryError,
    check_path,
    check_tile,
    render_ascii_slice,
    resolve_map_geometry,
    validate_coordinates,
)
from meetcute_core.projects import ProjectError, project_path, resolve_artwork
from meetcute_core.story import (
    EMOTES,
    END_BEHAVIOR_KINDS,
    EVENT_CATEGORIES,
    FACING,
    LIGHTING_MODES,
    MAX_ACTORS_PER_CUT,
    MAX_EVENT_TIME,
    MAX_QUICK_REPLY_OPTIONS,
    MIN_EVENT_TIME,
    PROP_PRESETS,
    RELATIONSHIP_GATES,
    SCENE_TRANSITION_KINDS,
    SEASON_CHOICES,
    WEATHER_CHOICES,
    WEEKDAY_CHOICES,
    ActorFx,
    ActorMotion,
    ActorPlacement,
    AmbientMood,
    Anchor,
    Beat,
    BranchOption,
    CameraAction,
    CameraStart,
    ChoiceAnchor,
    ChoiceBranch,
    ConversationTopicGrant,
    Cue,
    DialogueAnchor,
    EndBehavior,
    EventAftermath,
    EventCategory,
    EventTrigger,
    FadeAnchor,
    FriendshipDelta,
    InitialPropPlacement,
    ItemGrant,
    MapRef,
    MoodAudioAction,
    OutfitAction,
    PauseAnchor,
    PropAction,
    QuickReplyOption,
    RawCommand,
    RelationshipGate,
    SceneCut,
    SceneTransition,
    SeasonChoice,
    SpriteAction,
    StoryEffect,
    StoryEvent,
    StoryNotes,
    TileAction,
    TileRect,
    WaitMotionAnchor,
    WalkAction,
    Waypoint,
    WeatherChoice,
    WeekdayChoice,
    is_v2_event,
    new_kiss_beat,
    parse_event,
    serialize_event,
    v2_event_structure_issues,
)
from meetcute_core.story_compiler import validate_event
from meetcute_core.story_migration import migrate_v1_event_to_v2
from meetcute_core.story_planning import StoryPlanningError, remove_event

from ..context import build_asset_anchor, build_story_anchor
from ..providers import ToolSpec
from . import ToolContext, ToolError, ToolOutcome
from .routine import known_places


MAX_BEATS_PER_SCENE = 200
ASSET_KINDS = ("clip", "outfit", "prop", "temp_actor", "cutscene_map")
FEELING_CODES = {
    "happy": "$h",
    "sad": "$s",
    "love": "$l",
    "angry": "$a",
    "unique": "$u",
    "neutral": "",
}
_TRAILING_FEELING = re.compile(r"\s*(\$(?:[hslau]|[0-9]{1,2}))\s*\Z")
_NUMERIC_OR_LETTER_TAG = re.compile(r"\$(?:[hslau]|[0-9]{1,2})\Z")
_TIME_STR = re.compile(r"\A(\d{1,2}):(\d{2})\Z")
_SAFE_SLUG = re.compile(r"[A-Za-z0-9_]{1,64}\Z")
_OUTFIT_SUFFIX = re.compile(r"[A-Za-z0-9_]{1,40}\Z")

EMOTE_NAMES = {
    "empty": 4,
    "question": 8,
    "angry": 12,
    "exclamation": 16,
    "heart": 20,
    "sleep": 24,
    "sad": 28,
    "happy": 32,
    "x": 36,
    "pause": 40,
    "game": 52,
    "music": 56,
    "blush": 60,
}

_ALLOWED_ADVISORY_ERROR_CODES = frozenset({
    "placeholder_asset",
    "prereq_draft",
    "pending_planned_effect",
})

_ACTOR_FX_EFFECTS = (
    "emote",
    "jump",
    "shake",
    "jitter_start",
    "jitter_stop",
    "eyes",
    "swim_start",
    "swim_stop",
    "hide_shadow",
    "show_shadow",
    "text_above_head",
    "farmer_eat",
)
_SPRITE_MODES = ("pose", "animate", "stop", "kiss_frame")
_MOTION_MODES = ("face", "warp", "position_offset", "draw_offset", "stop_patrols", "set_speed")
_PROP_MODES = ("spawn_prop", "spawn_item", "spawn_temp_actor", "remove_prop", "fx_preset")
_CAMERA_MODES = ("snap_tile", "snap_actor", "pan_to_tile", "pan_to_actor", "follow_farmer")
_MOOD_AUDIO_MODES = (
    "ambient",
    "glow",
    "stop_glow",
    "color_pulse",
    "bg_color",
    "fade_out_async",
    "fade_in_async",
    "play_music",
    "stop_music",
    "play_sound",
    "stop_sound",
)
_TILE_MODES = ("change_tile", "remove_tile", "make_invisible", "do_action")
_EFFECT_MODES = (
    "friendship",
    "item_above_head",
    "add_item",
    "remove_item",
    "mail_tomorrow",
    "mail_today",
    "set_flag",
    "conversation_topic",
    "trigger_action",
    "add_world_state",
    "remove_world_state",
    "money",
    "add_quest",
    "remove_quest",
    "add_cooking_recipe",
    "add_crafting_recipe",
)

_ADVANCED_TRIGGER_KEYS = (
    "min_friendship_points",
    "extra_npc_friendship",
    "not_spouse_npc",
    "min_house_upgrade",
    "min_year",
    "max_year",
    "min_money",
    "require_spouse_bed",
    "no_festival_within_days",
    "required_npc_present",
    "required_npc_visible",
    "exclude_festivals",
    "exclude_passive_festival",
    "excluded_event_id",
    "required_mail_id",
    "excluded_mail_id",
    "required_conversation_topic",
    "excluded_conversation_topic",
    "min_free_inventory_slots",
    "entry_tile",
    "chance",
    "custom_gsq",
    "raw_precondition",
)

_AFTERMATH_KINDS = (
    "friendship",
    "item",
    "mail_tomorrow",
    "mail_today",
    "flag",
    "topic",
    "quest",
    "trigger_action",
)

_SCRIPT_OPS = (
    "append_beats",
    "insert_beats",
    "update_dialogue",
    "replace_beat",
    "delete_beats",
    "reorder_beats",
    "upsert_branch",
    "delete_branch",
    "split_scene",
)

_SCRIPT_BEAT_KINDS = (
    "dialogue",
    "message",
    "split_speak",
    "banner",
    "pause",
    "fade",
    "wait_motion",
    "kiss_preset",
    "quick_reply",
    "branch_choice",
    "conditional_branch",
    "set_split",
    "raw",
)

_BEAT_EXTRA_KEYS = (
    "banner_color",
    "use_global_fade",
    "target_x",
    "target_y",
    "npc_dx",
    "farmer_dx",
    "steps",
    "step_ms",
    "raw_note",
)

_DIRECT_OPS = (
    "add_cues",
    "update_cue",
    "remove_cues",
    "insert_action_beat",
    "set_blocking_walk",
)

_CUE_KINDS = (
    "sprite",
    "motion",
    "walk",
    "actor_fx",
    "outfit",
    "prop",
    "camera",
    "mood_audio",
    "tile",
    "effect",
    "raw",
)

_CUE_EXTRA_KEYS = (
    "auto_stop_before_move",
    "wait_next_tile",
    "continue_immediately",
    "ignore_movement_anim",
    "velocity",
    "blink_timer_ms",
    "apply_sprite",
    "apply_portrait",
    "raw_suffix",
    "big_craftable_id",
    "instance_id",
    "instance_name",
    "depth_mode",
    "motion_x",
    "motion_y",
    "accel_x",
    "accel_y",
    "intensity",
    "preset_row",
    "preset_frames",
    "preset_frame_ms",
    "clamp",
    "pan_vx",
    "pan_vy",
    "darkness",
    "speed_float",
    "ambient_rgb",
    "width",
    "height",
    "count",
    "quality",
    "days",
    "note",
)

_ASSET_SPEC_KEYS = (
    "slug",
    "suffix",
    "sheet_ref",
    "flip",
    "frame_width",
    "frame_height",
    "frame_count",
    "loops",
    "scale",
    "default_depth",
    "display_name",
    "actor_subtype",
    "is_breather",
    "source_kind",
    "is_outdoors",
    "width",
    "height",
    "seed_vanilla_map",
)


# ---------------------------------------------------------------------------
# Compact strict JSON Schema builders (zero $ref, max schema depth <= 6)
# ---------------------------------------------------------------------------

def _strict_obj(properties: dict[str, Any], description: str | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "required": list(properties.keys()),
        "additionalProperties": False,
    }
    if description:
        schema["description"] = description
    return schema


def _nullable(schema: dict[str, Any], description: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"anyOf": [schema, {"type": "null"}]}
    if description:
        out["description"] = description
    return out


def _nullable_enum(choices: tuple[str, ...], description: str | None = None) -> dict[str, Any]:
    return _nullable({"type": "string", "enum": list(choices)}, description)


def _nullable_str(description: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": ["string", "null"]}
    if description:
        out["description"] = description
    return out


def _nullable_int(description: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": ["integer", "null"]}
    if description:
        out["description"] = description
    return out


def _nullable_num(description: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": ["number", "null"]}
    if description:
        out["description"] = description
    return out


def _nullable_bool(description: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": ["boolean", "null"]}
    if description:
        out["description"] = description
    return out


def _nullable_str_list(description: str | None = None) -> dict[str, Any]:
    return _nullable({"type": "array", "items": {"type": "string"}}, description)


def _kv_list(keys: tuple[str, ...], description: str | None = None) -> dict[str, Any]:
    return _nullable(
        {
            "type": "array",
            "items": _strict_obj({
                "key": {"type": "string", "enum": list(keys)},
                "value": {"type": "string"},
            }),
        },
        description,
    )


_FACING = _nullable_enum(("up", "right", "down", "left"))
_TILE = _strict_obj({"x": {"type": "integer"}, "y": {"type": "integer"}})
_STEP = _strict_obj({"frame": {"type": "integer"}, "repeat": _nullable_int()})
_WAYPOINT = _strict_obj({
    "x": {"type": "integer"},
    "y": {"type": "integer"},
    "pause_ms": _nullable_int(),
    "facing": _FACING,
})


# --- Tool 1: inspect_heart_event ---
INSPECT_HEART_EVENT_SPEC = ToolSpec(
    "inspect_heart_event",
    "Read one Heart Event in complete lossless detail (all 35 triggers, scenes, cast, props, beats, cues, "
    "quick-reply sub-beats, branches, referenced assets, $npc sprite frame bounds, curated Farmer poses, and readiness). "
    "Call this before revising an existing Heart Event.",
    _strict_obj({
        "event_id": _nullable_str("Exact event_id (preferred; null uses unambiguous hearts)."),
        "hearts": _nullable_int("Unambiguous heart count 0..14 when event_id is null."),
        "include_readiness": _nullable_bool("Include validate_event issues (default true)."),
        "include_sprite_info": _nullable_bool("Include $npc sprite frame range and curated Farmer poses (default true)."),
    }),
    read_only=True,
)


# --- Tool 2: inspect_scene_map ---
INSPECT_SCENE_MAP_SPEC = ToolSpec(
    "inspect_scene_map",
    "Inspect a scene map's real bounds, landmarks, walkable regions, optional 25x15 ASCII collision slice, "
    "and validate specific tiles or walk paths (uses live Stardew tBIN, project TMX, interior floor, or 73-map fallback).",
    _strict_obj({
        "location": {"type": "string", "description": "Vanilla map ID, world location ID, or CutsceneMap id/slug."},
        "map_kind": _nullable_enum(("vanilla", "world_location", "cutscene_map")),
        "center_x": _nullable_int("Optional center X for 25x15 ASCII slice."),
        "center_y": _nullable_int("Optional center Y for 25x15 ASCII slice."),
        "check_tiles": _nullable({"type": "array", "items": _TILE}, "Up to 20 tiles to check."),
        "check_path": _nullable({"type": "array", "items": _TILE}, "Ordered waypoints to validate cell-by-cell."),
        "season": _nullable_enum(SEASON_CHOICES),
    }),
    read_only=True,
)


# --- Tool 3: manage_heart_event ---
_CORE_TRIGGER_SCHEMA = _strict_obj({
    "min_hearts": _nullable_int(),
    "max_hearts": _nullable_int(),
    "time_start": _nullable_int(),
    "time_end": _nullable_int(),
    "seasons": _nullable({"type": "array", "items": {"type": "string", "enum": list(SEASON_CHOICES)}}),
    "weathers": _nullable({"type": "array", "items": {"type": "string", "enum": list(WEATHER_CHOICES)}}),
    "weekdays": _nullable({"type": "array", "items": {"type": "string", "enum": list(WEEKDAY_CHOICES)}}),
    "relationship": _nullable_enum(RELATIONSHIP_GATES),
    "prerequisite_event_ids": _nullable_str_list(),
    "required_item_id": _nullable_str(),
    "repeat": _nullable_enum(("once", "daily")),
    "require_npc_present": _nullable_bool(),
})

_NOTES_SCHEMA = _strict_obj({
    "premise": _nullable_str(),
    "conflict": _nullable_str(),
    "outcome": _nullable_str(),
    "description": _nullable_str(),
    "aftermath_notes": _nullable_str(),
})

_AFTERMATH_ITEM_SCHEMA = _strict_obj({
    "kind": {"type": "string", "enum": list(_AFTERMATH_KINDS)},
    "target": _nullable_str(),
    "amount": _nullable_int(),
    "quality": _nullable_int(),
    "hold_above_head": _nullable_bool(),
})

_END_BEHAVIOR_SCHEMA = _strict_obj({
    "kind": _nullable_enum(END_BEHAVIOR_KINDS),
    "actor": _nullable_str(),
    "dialogue": _nullable_str(),
    "x": _nullable_int(),
    "y": _nullable_int(),
    "return_location": _nullable_str(),
})

MANAGE_HEART_EVENT_SPEC = ToolSpec(
    "manage_heart_event",
    "Create, update, or remove a Heart Event, manage its scene list (add_scene, delete_scene, reorder_scenes), "
    "or update triggers (all 35 fields), notes, aftermath, and ending (including branch aftermath/ending via branch_id). "
    "Never demotes status='ready' or wipes scenes/beats.",
    _strict_obj({
        "action": {"type": "string", "enum": ["create", "update", "remove", "add_scene", "delete_scene", "reorder_scenes"]},
        "event_id": _nullable_str(),
        "hearts": _nullable_int(),
        "name": _nullable_str(),
        "category": _nullable_enum(EVENT_CATEGORIES),
        "trigger_location": _nullable_str(),
        "game_event_slug": _nullable_str(),
        "skippable": _nullable_bool(),
        "skip_after_intro": _nullable_bool(),
        "branch_id": _nullable_str("Target ChoiceBranch ID when updating branch aftermath/end_behavior."),
        "trigger": _nullable(_CORE_TRIGGER_SCHEMA),
        "advanced_triggers": _kv_list(_ADVANCED_TRIGGER_KEYS, "Any of the 23 advanced trigger fields; null keeps, [] clears."),
        "notes": _nullable(_NOTES_SCHEMA),
        "aftermath": _nullable({"type": "array", "items": _AFTERMATH_ITEM_SCHEMA}),
        "end_behavior": _nullable(_END_BEHAVIOR_SCHEMA),
        "cut_index": _nullable_int("Scene index for add_scene or delete_scene."),
        "scene_name": _nullable_str("Name for add_scene."),
        "scene_map_kind": _nullable_enum(("vanilla", "world_location", "cutscene_map")),
        "scene_map_id": _nullable_str("Map ID for add_scene."),
        "scene_order": _nullable_str_list("Ordered cut_ids (or string indices) for reorder_scenes."),
    }),
)


# --- Tool 4: edit_event_stage ---
_STAGE_ACTOR_SCHEMA = _strict_obj({
    "actor_id": {"type": "string"},
    "override_name": _nullable_str(),
    "x": _nullable_int(),
    "y": _nullable_int(),
    "facing": _FACING,
    "offstage": _nullable_bool(),
    "outfit_id": _nullable_str(),
    "initial_pose_frame": _nullable_int(),
    "initial_clip_id": _nullable_str(),
    "offset_x": _nullable_int(),
    "offset_y": _nullable_int(),
    "hide_shadow": _nullable_bool(),
    "swimming": _nullable_bool(),
})

_STAGE_PROP_SCHEMA = _strict_obj({
    "instance_id": _nullable_str(),
    "prop_asset_id": _nullable_str(),
    "item_id": _nullable_str(),
    "big_craftable_id": _nullable_str(),
    "lantern_radius": _nullable_int(),
    "x": {"type": "number"},
    "y": {"type": "number"},
    "depth_mode": _nullable_enum(DEPTH_LAYERS),
    "color_hex": _nullable_str(),
    "flip": _nullable_bool(),
})

_TILE_OVERRIDE_SCHEMA = _strict_obj({
    "layer": {"type": "string", "enum": list(TILE_LAYERS)},
    "x": {"type": "integer"},
    "y": {"type": "integer"},
    "action": _nullable_enum(("set", "remove")),
    "tile_index": _nullable_int(),
    "tilesheet_id": _nullable_str(),
})

_TILE_RECT_SCHEMA = _strict_obj({
    "x": {"type": "integer"},
    "y": {"type": "integer"},
    "width": _nullable_int(),
    "height": _nullable_int(),
})

EDIT_EVENT_STAGE_SPEC = ToolSpec(
    "edit_event_stage",
    "Stage one SceneCut (main scene or mid-branch SceneCut via branch_id): map, music, lighting mood, transition, "
    "camera start, cast (merge default preserves untouched actors & human coords when x/y null), starting props, "
    "tile overrides, and invisible rects. Checks walkability and reports advisory nearest walkable tiles.",
    _strict_obj({
        "event_id": _nullable_str(),
        "hearts": _nullable_int(),
        "cut_index": _nullable_int(),
        "cut_id": _nullable_str(),
        "branch_id": _nullable_str("Target mid-branch SceneCut inside this ChoiceBranch."),
        "name": _nullable_str(),
        "map_kind": _nullable_enum(("vanilla", "world_location", "cutscene_map")),
        "map_id": _nullable_str(),
        "season_override": _nullable_enum(SEASON_CHOICES),
        "music": _nullable_str(),
        "transition_kind": _nullable_enum(SCENE_TRANSITION_KINDS),
        "fade_out_speed": _nullable_num(),
        "fade_in_speed": _nullable_num(),
        "transition_pan": _nullable_str("'vx,vy,duration_ms' or empty to clear."),
        "camera_mode": _nullable_enum(("tile", "actor", "follow")),
        "camera_x": _nullable_int(),
        "camera_y": _nullable_int(),
        "camera_actor": _nullable_str(),
        "camera_clamp": _nullable_bool(),
        "lighting_mode": _nullable_enum(LIGHTING_MODES),
        "tint_hex": _nullable_str(),
        "darkness": _nullable_num(),
        "bg_color_hex": _nullable_str(),
        "ambient_rgb": _nullable_str("'r,g,b' or empty to clear."),
        "cast_mode": _nullable_enum(("merge", "replace", "remove")),
        "actors": _nullable({"type": "array", "items": _STAGE_ACTOR_SCHEMA}),
        "props_mode": _nullable_enum(("merge", "replace", "remove")),
        "initial_props": _nullable({"type": "array", "items": _STAGE_PROP_SCHEMA}),
        "tile_overrides": _nullable({"type": "array", "items": _TILE_OVERRIDE_SCHEMA}),
        "invisible_rects": _nullable({"type": "array", "items": _TILE_RECT_SCHEMA}),
    }),
)


# --- Tool 5: edit_event_script ---
_CHOICE_OPTION_SCHEMA = _strict_obj({
    "id": _nullable_str(),
    "label": {"type": "string"},
    "branch_id": _nullable_str(),
    "reply_actor": _nullable_str(),
    "reply_text": _nullable_str(),
    "reply_feeling": _nullable_str(),
})

_SCRIPT_BEAT_SCHEMA = _strict_obj({
    "id": _nullable_str(),
    "label": _nullable_str(),
    "kind": {"type": "string", "enum": list(_SCRIPT_BEAT_KINDS)},
    "actor": _nullable_str(),
    "text": _nullable_str(),
    "feeling": _nullable_str(),
    "split_texts": _nullable_str_list(),
    "duration_ms": _nullable_int(),
    "direction": _nullable_enum(("to_black", "to_clear")),
    "speed": _nullable_num(),
    "flag": _nullable_bool(),
    "mode": _nullable_str(),
    "target_branch_id": _nullable_str(),
    "else_branch_id": _nullable_str(),
    "options": _nullable({"type": "array", "items": _CHOICE_OPTION_SCHEMA}),
    "extra": _kv_list(_BEAT_EXTRA_KEYS),
})

EDIT_EVENT_SCRIPT_SPEC = ToolSpec(
    "edit_event_script",
    "Edit Heart Event dialogue, choices, quick-reply sub-beats, branches, and scene splits while preserving "
    "parallel choreography cues and portrait mood. Ops: append_beats, insert_beats, update_dialogue, replace_beat, "
    "delete_beats, reorder_beats, upsert_branch, delete_branch, split_scene.",
    _strict_obj({
        "event_id": _nullable_str(),
        "hearts": _nullable_int(),
        "op": {"type": "string", "enum": list(_SCRIPT_OPS)},
        "cut_index": _nullable_int(),
        "cut_id": _nullable_str(),
        "branch_id": _nullable_str(),
        "beat_id": _nullable_str(),
        "beat_index": _nullable_int(),
        "quick_option_id": _nullable_str("Target QuickReplyOption ID for sub-beat edits or option rename."),
        "sub_beat_id": _nullable_str("Target sub-beat ID inside quick_option_id."),
        "insert_position": _nullable_enum(("before", "after")),
        "beat_ids": _nullable_str_list("For delete_beats or reorder_beats."),
        "beat_indices": _nullable({"type": "array", "items": {"type": "integer"}}),
        "text": _nullable_str("For update_dialogue."),
        "actor": _nullable_str("For update_dialogue."),
        "style": _nullable_enum(("speak", "message", "split_speak", "banner")),
        "feeling": _nullable_str("For update_dialogue; null preserves mood, 'neutral' clears."),
        "split_texts": _nullable_str_list("For update_dialogue split_speak."),
        "banner_color": _nullable_int(),
        "label": _nullable_str("Beat label, quick-option rename, or branch option label."),
        "beats": _nullable({"type": "array", "items": _SCRIPT_BEAT_SCHEMA}),
        "branch_name": _nullable_str("For upsert_branch."),
        "rejoin": _nullable_bool("For upsert_branch."),
        "scene_name": _nullable_str("For mid-branch SceneCut or split_scene."),
        "scene_map_kind": _nullable_enum(("vanilla", "world_location", "cutscene_map")),
        "scene_map_id": _nullable_str("Map ID for mid-branch SceneCut or split_scene."),
    }),
)


# --- Tool 6: direct_event_beat ---
_ACTION_CUE_SCHEMA = _strict_obj({
    "id": _nullable_str(),
    "kind": {"type": "string", "enum": list(_CUE_KINDS)},
    "mode": _nullable_str(),
    "actor": _nullable_str(),
    "target_id": _nullable_str(),
    "label": _nullable_str(),
    "x": _nullable_num(),
    "y": _nullable_num(),
    "facing": _FACING,
    "amount": _nullable_int(),
    "duration_ms": _nullable_int(),
    "flag": _nullable_bool(),
    "color_hex": _nullable_str(),
    "steps": _nullable({"type": "array", "items": _STEP}),
    "waypoints": _nullable({"type": "array", "items": _WAYPOINT}),
    "commands": _nullable_str_list(),
    "extra": _kv_list(_CUE_EXTRA_KEYS),
})

DIRECT_EVENT_BEAT_SPEC = ToolSpec(
    "direct_event_beat",
    "Direct choreography on a beat (main scene, branch, or quick-reply sub-beat) across all 11 cue kinds "
    "(sprite, motion, walk, actor_fx, outfit, prop, camera, mood_audio, tile, effect, raw), insert silent action beats, "
    "or set blocking walks. Checks walkability on walks/warps and routes receipts to Step 4.",
    _strict_obj({
        "event_id": _nullable_str(),
        "hearts": _nullable_int(),
        "op": {"type": "string", "enum": list(_DIRECT_OPS)},
        "cut_index": _nullable_int(),
        "cut_id": _nullable_str(),
        "branch_id": _nullable_str(),
        "beat_id": _nullable_str(),
        "beat_index": _nullable_int(),
        "quick_option_id": _nullable_str(),
        "sub_beat_id": _nullable_str(),
        "insert_position": _nullable_enum(("before", "after")),
        "label": _nullable_str("Label for insert_action_beat."),
        "cue_id": _nullable_str("Target cue ID for update_cue."),
        "cue_ids": _nullable_str_list("Cue IDs for remove_cues."),
        "cue_indices": _nullable({"type": "array", "items": {"type": "integer"}}),
        "cues": _nullable({"type": "array", "items": _ACTION_CUE_SCHEMA}),
    }),
)


# --- Tool 7: manage_event_asset ---
MANAGE_EVENT_ASSET_SPEC = ToolSpec(
    "manage_event_asset",
    "Create, update, or delete EventAssetPack entries (clip, outfit, prop, temp_actor, cutscene_map). "
    "Creates ready (placeholder=false) AnimationClips immediately when all steps use verified existing frames, "
    "or placeholder slots with art briefs otherwise. Refuses delete while referenced by any event.",
    _strict_obj({
        "action": {"type": "string", "enum": ["create", "update", "delete"]},
        "kind": {"type": "string", "enum": list(ASSET_KINDS)},
        "asset_id": _nullable_str(),
        "name": _nullable_str(),
        "placeholder_description": _nullable_str(),
        "placeholder": _nullable_bool("For clip with verified frames: null/false makes ready clip immediately."),
        "reuse_existing": _nullable_bool("On create: reuse existing matching asset (default true)."),
        "target_actor": _nullable_str(),
        "steps": _nullable({"type": "array", "items": _STEP}),
        "frame_ms": _nullable_int(),
        "anim_mode": _nullable_enum(ANIM_MODES),
        "specs": _kv_list(_ASSET_SPEC_KEYS, "Kind-specific attributes (slug, suffix, frame_width, width, is_outdoors, ...)."),
        "event_id": _nullable_str("Optional event_id for receipt navigation."),
    }),
)


# ---------------------------------------------------------------------------
# Pure parsing & validation helpers
# ---------------------------------------------------------------------------

def _uid() -> str:
    return str(uuid.uuid4())


def _norm_actor(value: Any, *, default: str = "$npc") -> str:
    if value is None:
        return default
    if not isinstance(value, str) or not value.strip():
        raise ToolError("Actor ID must be a nonempty string.")
    cleaned = value.strip()
    return "$npc" if cleaned.lower() == "npc" else cleaned


def _curly(text: str) -> str:
    result: list[str] = []
    opening = True
    for char in text:
        if char == '"':
            result.append("\u201c" if opening else "\u201d")
            opening = not opening
        else:
            result.append(char)
    return "".join(result)


def _resolve_feeling(feeling: Any) -> str | None:
    if feeling is None:
        return None
    if not isinstance(feeling, str):
        raise ToolError("Choose feeling from happy, sad, love, angry, unique, neutral, or a $h/$0..$15 tag.")
    cleaned = feeling.strip()
    if cleaned.lower() in FEELING_CODES:
        return FEELING_CODES[cleaned.lower()]
    if _NUMERIC_OR_LETTER_TAG.fullmatch(cleaned):
        return cleaned
    raise ToolError("Choose feeling from " + ", ".join(FEELING_CODES) + ", or a Stardew portrait tag ($h, $s, $l, $a, $u, $0-$15).")


def _extract_trailing_tag(text: str) -> str | None:
    m = _TRAILING_FEELING.search(text or "")
    return m.group(1) if m else None


def _format_dialogue_text(
    text: str,
    *,
    actor: str,
    style: str,
    feeling: Any,
    preserve_expression: str | None = None,
) -> tuple[str, str | None]:
    cleaned = _curly(text.strip())
    if style == "message" or actor == "farmer":
        return _TRAILING_FEELING.sub("", cleaned).strip(), None
    code = _resolve_feeling(feeling)
    if code is None:
        explicit = _extract_trailing_tag(cleaned)
        if explicit is not None:
            return cleaned, explicit
        if preserve_expression:
            return cleaned.rstrip() + preserve_expression, preserve_expression
        return cleaned, None
    stripped = _TRAILING_FEELING.sub("", cleaned).rstrip()
    if not code:
        return stripped, None
    return stripped + code, code


def _parse_facing(value: Any, *, default: int | None = None) -> int | None:
    if value is None:
        return default
    if type(value) is int and 0 <= value <= 3:
        return value
    if isinstance(value, str):
        lower = value.strip().lower()
        if lower in FACING:
            return FACING[lower]
        if lower in ("0", "1", "2", "3"):
            return int(lower)
    raise ToolError("Choose facing from up (0), right (1), down (2), or left (3).")


def _parse_emote(value: Any) -> int:
    if value is None:
        return 20
    if isinstance(value, str):
        low = value.strip().lower()
        if low in EMOTE_NAMES:
            return EMOTE_NAMES[low]
        if low.isdigit() and int(low) in EMOTES:
            return int(low)
    if type(value) is int and value in EMOTES:
        return value
    raise ToolError("Choose emote from " + ", ".join(EMOTE_NAMES) + " (or a supported Stardew emote ID).")


def _parse_event_time(value: Any, field: str) -> int:
    if type(value) is int:
        val = value
    elif isinstance(value, str):
        s = value.strip()
        m = _TIME_STR.fullmatch(s)
        if m:
            val = int(m.group(1)) * 100 + int(m.group(2))
        elif s.isdecimal():
            val = int(s)
        else:
            val = -1
    else:
        val = -1
    if not (MIN_EVENT_TIME <= val <= MAX_EVENT_TIME) or val % 100 >= 60 or val % 10 != 0:
        raise ToolError(f"Give {field} as a ten-minute time from {MIN_EVENT_TIME} to {MAX_EVENT_TIME} (e.g. 600, 9:00, 1800).")
    return val


def _slugify(name: str, *, max_len: int = 40, fallback: str = "asset") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", name.strip()).strip("_").lower()
    return (cleaned or fallback)[:max_len]


def _parse_bool_str(val: str, field: str) -> bool:
    low = val.strip().lower()
    if low in ("true", "1", "yes", "t"):
        return True
    if low in ("false", "0", "no", "f"):
        return False
    raise ToolError(f"{field} must be 'true' or 'false'.")


def _parse_int_str(val: str, field: str) -> int:
    try:
        return int(val.strip())
    except ValueError:
        raise ToolError(f"{field} must be an integer.") from None


def _parse_float_str(val: str, field: str) -> float:
    try:
        return float(val.strip())
    except ValueError:
        raise ToolError(f"{field} must be a number.") from None


def _parse_kv_pairs(raw: Any, allowed: tuple[str, ...], field_name: str) -> list[tuple[str, str]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ToolError(f"{field_name} must be a list of {{key, value}} objects.")
    out: list[tuple[str, str]] = []
    allowed_set = set(allowed)
    for idx, entry in enumerate(raw, start=1):
        if not isinstance(entry, dict):
            raise ToolError(f"{field_name}[{idx}] must be an object with key and value.")
        k = entry.get("key")
        v = entry.get("value")
        if k not in allowed_set:
            raise ToolError(f"{field_name}[{idx}]: unsupported key '{k}'.")
        if not isinstance(v, str):
            raise ToolError(f"{field_name}[{idx}].value must be a string.")
        out.append((k, v.strip()))
    return out


def _kv_dict(raw: Any, allowed: tuple[str, ...], field_name: str) -> dict[str, str]:
    return dict(_parse_kv_pairs(raw, allowed, field_name))


def _parse_frame_steps(raw: Any) -> tuple[FrameStep, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > 256:
        raise ToolError("steps must be a list of up to 256 frame steps.")
    out: list[FrameStep] = []
    for idx, item in enumerate(raw, start=1):
        if type(item) is int:
            frame, rep = item, 1
        elif isinstance(item, dict):
            frame = item.get("frame")
            rep = item.get("repeat") if item.get("repeat") is not None else 1
        else:
            raise ToolError(f"Step {idx}: expected {{frame, repeat}}.")
        if type(frame) is not int or not 0 <= frame <= 4096:
            raise ToolError(f"Step {idx}: frame must be an integer from 0 to 4096.")
        if type(rep) is not int or not 1 <= rep <= 60:
            raise ToolError(f"Step {idx}: repeat must be an integer from 1 to 60.")
        out.append(FrameStep(frame=frame, repeat=rep))
    return tuple(out)


def _parse_waypoints(raw: Any) -> tuple[Waypoint, ...]:
    if not isinstance(raw, list) or not raw:
        raise ToolError("Walk actions need at least one waypoint {x, y}.")
    out: list[Waypoint] = []
    for idx, wp in enumerate(raw, start=1):
        if not isinstance(wp, dict):
            raise ToolError(f"Waypoint {idx} must be an object with x and y.")
        x, y = wp.get("x"), wp.get("y")
        if type(x) is not int or type(y) is not int or not (-1000 <= x <= 1000 and -1000 <= y <= 1000):
            raise ToolError(f"Waypoint {idx}: give integer tile coordinates x and y (-1000..1000).")
        pause_ms = wp.get("pause_ms") if wp.get("pause_ms") is not None else 0
        if type(pause_ms) is not int or not 0 <= pause_ms <= 60000:
            raise ToolError(f"Waypoint {idx}: pause_ms must be an integer from 0 to 60000.")
        facing = _parse_facing(wp.get("facing"), default=None)
        out.append(Waypoint(x=x, y=y, pause_ms=pause_ms, facing=facing))
    return tuple(out)


def _parse_int_triple(text: str, field: str) -> tuple[int, int, int]:
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != 3:
        raise ToolError(f"{field} must be three comma-separated integers (e.g. '10,20,30').")
    try:
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    except ValueError:
        raise ToolError(f"{field} must contain three integers.") from None


def _pack(document: dict[str, Any]) -> EventAssetPack:
    try:
        return parse_event_assets(document.get("event_assets"))
    except EventAssetError as exc:
        raise ToolError(f"Saved event_assets need attention: {exc}") from None


def _world_location_names(document: dict[str, Any]) -> set[str]:
    world = document.get("world") if isinstance(document.get("world"), dict) else {}
    return {
        row["internal_name"]
        for row in (world.get("locations") or ())
        if isinstance(row, dict) and isinstance(row.get("internal_name"), str)
    }


def _safe_geometry(
    map_ref: MapRef,
    document: dict[str, Any],
    context: ToolContext,
) -> MapGeometry | None:
    try:
        return resolve_map_geometry(
            map_ref.target_id,
            map_kind=map_ref.kind,
            document=document,
            project_file=context.project_file,
            game_root=context.game_root,
            season=map_ref.season_override or "spring",
        )
    except MapGeometryError:
        return None


def _default_cut_tile(
    map_ref: MapRef,
    document: dict[str, Any],
    context: ToolContext,
) -> tuple[int, int]:
    geom = _safe_geometry(map_ref, document, context)
    if geom is not None:
        return geom.default_tile
    return (10, 10)


def _resolve_event(
    document: dict[str, Any],
    *,
    event_id: str | None,
    hearts: int | None,
    allow_sole_default: bool = False,
) -> tuple[int, StoryEvent]:
    character = document["character"]
    events = character.setdefault("events", [])
    world = document.get("world")

    def _load(row: dict[str, Any]) -> StoryEvent:
        return parse_event(row, world=world, character=character) if is_v2_event(row) else migrate_v1_event_to_v2(row, world=world, character=character)

    if event_id is not None and str(event_id).strip():
        target = str(event_id).strip()
        for idx, row in enumerate(events):
            if isinstance(row, dict) and row.get("id") == target:
                return idx, _load(row)
        raise ToolError(f"No heart event found with event_id '{target}'. Use read_character(section='events') to see current IDs.")

    if hearts is not None:
        if type(hearts) is not int or not 0 <= hearts <= 14:
            raise ToolError("Give hearts as a whole number from 0 to 14.")
        matches = [
            (idx, row)
            for idx, row in enumerate(events)
            if isinstance(row, dict) and row.get("hearts") == hearts
        ]
        if not matches:
            raise ToolError(f"There is no {hearts}-heart event. Create one first with manage_heart_event(action='create', ...).")
        if len(matches) > 1:
            listing = ", ".join(f"{r.get('id')} ({r.get('name') or 'Untitled'})" for _, r in matches)
            raise ToolError(
                f"Multiple {hearts}-heart events exist ({listing}). Pass the exact event_id so you edit the right one."
            )
        idx, row = matches[0]
        return idx, _load(row)

    if allow_sole_default and len(events) == 1 and isinstance(events[0], dict):
        return 0, _load(events[0])

    listing = ", ".join(f"{r.get('id')} ({r.get('name') or 'Untitled'})" for r in events if isinstance(r, dict))
    suffix = f" Available: {listing}." if listing else " No heart events exist yet."
    raise ToolError("Pass event_id (or unambiguous hearts) to identify which Heart Event to target." + suffix)


def _field_owned(field: str, exact: frozenset[str], prefixes: tuple[str, ...]) -> bool:
    return not field or field in exact or any(field.startswith(p) for p in prefixes)


def _validate_and_commit(
    document: dict[str, Any],
    ev: StoryEvent,
    *,
    index: int | None,
    owned_exact: frozenset[str] | None = None,
    owned_prefixes: tuple[str, ...] | None = None,
) -> tuple[dict[str, Any], list[str], str]:
    """Validate StoryEvent against structure + 1.6.15 readiness rules and commit it."""
    character = document["character"]
    events = character.setdefault("events", [])
    world = document.get("world")
    pack = _pack(document)

    serialized = serialize_event(ev)
    structural = v2_event_structure_issues(serialized)
    if structural:
        raise ToolError("; ".join(item["message"] for item in structural))

    candidate_events = list(events)
    if index is not None:
        candidate_events[index] = serialized
    else:
        candidate_events.append(serialized)
    candidate_char = {**character, "events": candidate_events}

    readiness = validate_event(ev, pack, character=candidate_char, world=world)
    blocking: list[str] = []
    notes: list[str] = []
    check_scope = owned_exact is not None or owned_prefixes is not None
    exact_set = owned_exact or frozenset()
    prefix_tuple = owned_prefixes or ()
    for issue in readiness.issues:
        is_owned = (not check_scope) or _field_owned(issue.field, exact_set, prefix_tuple)
        if issue.level == "error" and issue.code not in _ALLOWED_ADVISORY_ERROR_CODES and is_owned:
            blocking.append(issue.message)
        elif issue.level == "error":
            fix_hint = f" [{issue.fix_action.label}]" if issue.fix_action else ""
            notes.append(f"{issue.message}{fix_hint}")
        elif issue.level == "warning":
            notes.append(issue.message)
    if blocking:
        raise ToolError("; ".join(dict.fromkeys(blocking)))

    if index is not None:
        events[index] = serialized
    else:
        events.append(serialized)
    return serialized, notes, readiness.level


def _hearts_value(ev: StoryEvent) -> int:
    return ev.hearts if ev.hearts is not None else 0


def _hearts_label(ev: StoryEvent) -> str:
    return f"{ev.hearts}-heart" if ev.hearts is not None else ev.category


def _story_receipt(
    ev: StoryEvent,
    detail: str,
    *,
    step: int,
    cut_index: int | None = None,
    cut_id: str | None = None,
    branch_id: str | None = None,
    beat_id: str | None = None,
    quick_option_id: str | None = None,
    sub_beat_id: str | None = None,
    cue_id: str | None = None,
    watch_tab: Literal["ending", "test"] | None = None,
) -> dict[str, Any]:
    anchor = build_story_anchor(
        ev.id,
        step=step,
        cut_index=cut_index,
        branch_id=branch_id,
        beat_id=beat_id,
        quick_option_id=quick_option_id,
        sub_beat_id=sub_beat_id,
        cue_id=cue_id,
        watch_tab=watch_tab,
    )
    receipt: dict[str, Any] = {
        "section": "story",
        "title": "Updated Heart events",
        "detail": detail,
        "hearts": _hearts_value(ev),
        "event_id": ev.id,
        "step": step,
        "anchor": anchor,
    }
    if cut_index is not None:
        receipt["cut_index"] = cut_index
    if cut_id is not None:
        receipt["cut_id"] = cut_id
    if branch_id is not None:
        receipt["branch_id"] = branch_id
    if beat_id is not None:
        receipt["beat_id"] = beat_id
    if quick_option_id is not None:
        receipt["quick_option_id"] = quick_option_id
    if sub_beat_id is not None:
        receipt["sub_beat_id"] = sub_beat_id
    if cue_id is not None:
        receipt["cue_id"] = cue_id
    if watch_tab is not None:
        receipt["watch_tab"] = watch_tab
    return receipt


def _npc_sprite_frame_info(
    document: dict[str, Any],
    context: ToolContext,
) -> tuple[int, str]:
    """Return ``(max_ready_frame, human_summary)`` for `$npc`'s base sprite sheet."""
    if context.project_file is not None:
        try:
            sprite_path = resolve_artwork(document, context.project_file, "sprite")
        except ProjectError:
            sprite_path = None
        if sprite_path is not None and sprite_path.is_file():
            try:
                info = inspect_artwork(sprite_path)
                w, h = info["width"], info["height"]
                if w == 64 and h >= 128 and h % 32 == 0:
                    rows = h // 32
                    max_frame = rows * 4 - 1
                    return max_frame, f"{w}x{h} ({rows} rows, frames 0..{max_frame} ready)"
            except ArtworkValidationError:
                pass
    return 15, "standard 4 walk rows assumed (frames 0..15 ready; custom rows 4+ need painting)"


def _outfit_sprite_max_frame(
    outfit: EventOutfit,
    context: ToolContext,
) -> int | None:
    if outfit.placeholder or not outfit.sprite_ref:
        return None
    if context.project_file is not None:
        try:
            path = resolve_event_asset_path(outfit.sprite_ref, project_path(context.project_file).parent)
        except EventAssetError:
            path = None
        if path is not None and path.is_file():
            try:
                info = inspect_artwork(path)
                if info["width"] == 64 and info["height"] >= 128 and info["height"] % 32 == 0:
                    return (info["height"] // 32) * 4 - 1
            except ArtworkValidationError:
                pass
    return 15


# ---------------------------------------------------------------------------
# Tool 1: inspect_heart_event
# ---------------------------------------------------------------------------

def _format_full_trigger(tr: EventTrigger) -> list[str]:
    lines = [
        f"  trigger: time={tr.time_start}-{tr.time_end} · relationship={tr.relationship} · repeat={tr.repeat} "
        f"· exclude_festivals={tr.exclude_festivals} · require_npc_present={tr.require_npc_present}"
    ]
    extras: list[str] = []
    if tr.min_hearts is not None:
        extras.append(f"min_hearts={tr.min_hearts}")
    if tr.max_hearts is not None:
        extras.append(f"max_hearts={tr.max_hearts}")
    if tr.min_friendship_points is not None:
        extras.append(f"min_friendship_points={tr.min_friendship_points}")
    if tr.extra_npc_friendships:
        extras.append("extra_npc_friendships=" + ",".join(f"{n}:{p}" for n, p in tr.extra_npc_friendships))
    if tr.seasons:
        extras.append("seasons=" + ",".join(tr.seasons))
    if tr.weathers and tr.weathers != ("any",):
        extras.append("weathers=" + ",".join(tr.weathers))
    if tr.weekdays:
        extras.append("weekdays=" + ",".join(tr.weekdays))
    if tr.not_spouse_npcs:
        extras.append("not_spouse_npcs=" + ",".join(tr.not_spouse_npcs))
    if tr.min_house_upgrade:
        extras.append(f"min_house_upgrade={tr.min_house_upgrade}")
    if tr.min_year is not None:
        extras.append(f"min_year={tr.min_year}")
    if tr.max_year is not None:
        extras.append(f"max_year={tr.max_year}")
    if tr.min_money:
        extras.append(f"min_money={tr.min_money}")
    if tr.require_spouse_bed:
        extras.append("require_spouse_bed=True")
    if tr.no_festival_within_days is not None:
        extras.append(f"no_festival_within_days={tr.no_festival_within_days}")
    if tr.required_npcs_present:
        extras.append("required_npcs_present=" + ",".join(tr.required_npcs_present))
    if tr.required_npcs_visible:
        extras.append("required_npcs_visible=" + ",".join(tr.required_npcs_visible))
    if tr.exclude_passive_festivals:
        extras.append("exclude_passive_festivals=" + ",".join(tr.exclude_passive_festivals))
    if tr.prerequisite_event_ids:
        extras.append("prerequisite_event_ids=" + ",".join(tr.prerequisite_event_ids))
    if tr.excluded_event_ids:
        extras.append("excluded_event_ids=" + ",".join(tr.excluded_event_ids))
    if tr.required_mail_ids:
        extras.append("required_mail_ids=" + ",".join(tr.required_mail_ids))
    if tr.excluded_mail_ids:
        extras.append("excluded_mail_ids=" + ",".join(tr.excluded_mail_ids))
    if tr.required_conversation_topics:
        extras.append("required_conversation_topics=" + ",".join(tr.required_conversation_topics))
    if tr.excluded_conversation_topics:
        extras.append("excluded_conversation_topics=" + ",".join(tr.excluded_conversation_topics))
    if tr.required_item_id:
        extras.append(f"required_item_id={tr.required_item_id}")
    if tr.min_free_inventory_slots:
        extras.append(f"min_free_inventory_slots={tr.min_free_inventory_slots}")
    if tr.entry_tiles:
        extras.append("entry_tiles=" + ",".join(f"({x},{y})" for x, y in tr.entry_tiles))
    if tr.chance is not None:
        extras.append(f"chance={tr.chance}")
    if tr.custom_gsq:
        extras.append("custom_gsq=" + " | ".join(tr.custom_gsq))
    if tr.raw_preconditions:
        extras.append("raw_preconditions=" + " | ".join(tr.raw_preconditions))
    if extras:
        lines.append("  trigger_details: " + " · ".join(extras))
    return lines


def _format_aftermath(af: EventAftermath, indent: str = "  ") -> list[str]:
    bits: list[str] = []
    if af.friendship_deltas:
        bits.append("friendship=" + ", ".join(f"{f.actor}:{f.amount:+d}" for f in af.friendship_deltas))
    if af.items:
        bits.append("items=" + ", ".join(f"{i.item_id}x{i.count}(q{i.quality},hold={i.hold_above_head})" for i in af.items))
    if af.mail_tomorrow:
        bits.append("mail_tomorrow=" + ",".join(af.mail_tomorrow))
    if af.mail_today:
        bits.append("mail_today=" + ",".join(af.mail_today))
    if af.flags_to_set:
        bits.append("flags=" + ",".join(af.flags_to_set))
    if af.conversation_topics:
        bits.append("topics=" + ", ".join(f"{t.topic_id}({t.days}d)" for t in af.conversation_topics))
    if af.quests:
        bits.append("quests=" + ",".join(af.quests))
    if af.custom_trigger_actions:
        bits.append("trigger_actions=" + " | ".join(af.custom_trigger_actions))
    return [f"{indent}aftermath: " + " · ".join(bits)] if bits else []


def _format_end_behavior(eb: EndBehavior, indent: str = "  ") -> str:
    bits = [f"kind={eb.kind}"]
    if eb.kind in ("dialogue", "dialogue_warp_out", "invisible", "invisible_warp_out"):
        bits.append(f"actor={eb.actor}")
    if eb.dialogue:
        bits.append(f'dialogue="{eb.dialogue}"')
    if eb.kind == "position":
        bits.append(f"pos=({eb.x},{eb.y})")
    if eb.return_location:
        bits.append(f"return_location={eb.return_location}")
    return f"{indent}end_behavior: " + " · ".join(bits)


def _format_cue_full(cue: Cue) -> str:
    if isinstance(cue, SpriteAction):
        if cue.mode == "animate":
            steps_s = ",".join(f"{s.frame}x{s.repeat}" if s.repeat > 1 else str(s.frame) for s in cue.inline_steps)
            ref = f"clip={cue.clip_id}" if cue.clip_id else f"steps=[{steps_s}]"
            return f"sprite:animate {cue.actor} {ref} {cue.frame_ms}ms {cue.anim_mode} flip={cue.flip}"
        if cue.mode == "pose":
            return f"sprite:pose {cue.actor} frame={cue.frame} flip={cue.flip}"
        if cue.mode == "kiss_frame":
            return f"sprite:kiss_frame {cue.actor} flip={cue.flip}"
        return f"sprite:stop {cue.actor} end_frame={cue.end_frame}"
    if isinstance(cue, ActorMotion):
        if cue.mode == "face":
            return f"motion:face {cue.actor} facing={cue.facing}"
        if cue.mode == "warp":
            dest = "offstage" if cue.offstage else f"({cue.x},{cue.y})"
            return f"motion:warp {cue.actor} -> {dest}"
        if cue.mode in ("position_offset", "draw_offset"):
            return f"motion:{cue.mode} {cue.actor} ({cue.dx_px:+d},{cue.dy_px:+d}px) steps={cue.smooth_steps}@{cue.step_ms}ms"
        if cue.mode == "set_speed":
            return f"motion:set_speed {cue.actor} {cue.speed}"
        return f"motion:stop_patrols wait_next_tile={cue.wait_next_tile}"
    if isinstance(cue, WalkAction):
        pts = " -> ".join(f"({w.x},{w.y}" + (f",pause={w.pause_ms}" if w.pause_ms else "") + ")" for w in cue.waypoints)
        mode = "loop" if cue.loop else ("blocking" if cue.blocking else "async")
        return f"walk({mode}) {cue.actor} {pts} final_facing={cue.final_facing} speed={cue.speed}"
    if isinstance(cue, ActorFx):
        if cue.effect == "emote":
            return f"actor_fx:emote {cue.actor} #{cue.emote_id} no_sound={cue.no_sound}"
        if cue.effect == "text_above_head":
            return f'actor_fx:text_above_head {cue.actor} "{cue.text}"'
        if cue.effect == "farmer_eat":
            return f"actor_fx:farmer_eat {cue.item_id}"
        return f"actor_fx:{cue.effect} {cue.actor}"
    if isinstance(cue, OutfitAction):
        return f"outfit {cue.actor} outfit_id={cue.outfit_id} raw_suffix={cue.raw_suffix or '-'}"
    if isinstance(cue, PropAction):
        if cue.mode == "spawn_prop":
            return f"prop:spawn_prop {cue.prop_asset_id} id={cue.instance_id or '-'} @({cue.x},{cue.y}) {cue.depth_mode}"
        if cue.mode == "spawn_item":
            return f"prop:spawn_item {cue.item_id or cue.big_craftable_id} @({cue.x},{cue.y})"
        if cue.mode == "spawn_temp_actor":
            return f"prop:spawn_temp_actor {cue.temp_actor_id} alias={cue.instance_name or '-'} @({cue.x},{cue.y})"
        if cue.mode == "remove_prop":
            return f"prop:remove_prop clear_all={cue.clear_all} id={cue.instance_id or '-'}"
        return f"prop:fx_preset {cue.preset} actor={cue.actor or '-'} @({cue.x},{cue.y})"
    if isinstance(cue, CameraAction):
        return f"camera:{cue.mode} actor={cue.actor or '-'} ({cue.x},{cue.y}) {cue.duration_ms}ms wait={cue.wait_until_done}"
    if isinstance(cue, MoodAudioAction):
        if cue.mode == "color_pulse":
            return f"mood_audio:color_pulse {list(cue.pulse_colors)} @{cue.pulse_interval_ms}ms"
        if cue.mode in ("play_music", "play_sound", "stop_sound"):
            return f"mood_audio:{cue.mode} {cue.track_or_cue}"
        return f"mood_audio:{cue.mode} lighting={cue.lighting_mode} tint={cue.tint_hex} darkness={cue.darkness}"
    if isinstance(cue, TileAction):
        return f"tile:{cue.mode} {cue.layer} ({cue.x},{cue.y}) idx={cue.tile_index} {cue.width}x{cue.height}"
    if isinstance(cue, StoryEffect):
        return f"effect:{cue.mode} actor={cue.actor} target={cue.target_id or '-'} amount={cue.amount}"
    if isinstance(cue, RawCommand):
        return f"raw: {' / '.join(cue.commands)}"
    return type(cue).__name__


def _format_beat_full(beat: Beat, index: int, indent: str = "    ") -> list[str]:
    lbl = f' "{beat.label}"' if beat.label else ""
    head = f"{indent}beat[{index}] [id: {beat.id}]{lbl}:"
    anchor = beat.anchor
    lines: list[str] = []
    if anchor is None:
        lines.append(f"{head} (action-only)")
    elif isinstance(anchor, DialogueAnchor):
        if anchor.style == "split_speak":
            lines.append(f"{head} [split_speak · {anchor.actor}] " + " ~ ".join(anchor.split_texts))
        else:
            expr = f" expr={anchor.expression}" if anchor.expression else ""
            lines.append(f"{head} [{anchor.style} · {anchor.actor}{expr}] {anchor.text}")
    elif isinstance(anchor, PauseAnchor):
        lines.append(f"{head} [pause] {anchor.duration_ms}ms precise={anchor.precise}")
    elif isinstance(anchor, WalkAction):
        lines.append(f"{head} [{_format_cue_full(anchor)}]")
    elif isinstance(anchor, WaitMotionAnchor):
        lines.append(f"{head} [wait_motion] mode={anchor.mode} actor={anchor.actor or 'all'} tile={anchor.target_tile}")
    elif isinstance(anchor, FadeAnchor):
        lines.append(f"{head} [fade] {anchor.direction} speed={anchor.speed}")
    elif isinstance(anchor, RawCommand):
        lines.append(f"{head} [raw] {' / '.join(anchor.commands)}")
    elif isinstance(anchor, ChoiceAnchor):
        lines.append(f"{head} [choice:{anchor.mode}] {anchor.prompt}")
        if anchor.mode == "quick_reply":
            for o_idx, opt in enumerate(anchor.quick_options, start=1):
                lines.append(f"{indent}  option[{o_idx}] [id: {opt.id}] {opt.label} ({len(opt.beats)} sub-beats)")
                for sb_idx, sb in enumerate(opt.beats):
                    lines.extend(_format_beat_full(sb, sb_idx, indent=indent + "    "))
        elif anchor.mode == "branch":
            for o_idx, opt in enumerate(anchor.branch_options, start=1):
                lines.append(f"{indent}  option[{o_idx}] [id: {opt.id}] {opt.label} -> branch '{opt.branch_id}'")
        elif anchor.mode == "conditional_branch":
            lines.append(
                f"{indent}  if '{anchor.condition_flag_or_answer}' -> '{anchor.if_true_branch_id}'"
                + (f" else -> '{anchor.if_false_branch_id}'" if anchor.if_false_branch_id else "")
            )
        elif anchor.mode == "set_split":
            lines.append(f"{indent}  split_options: " + " | ".join(anchor.split_options))
    for c_idx, cue in enumerate(beat.cues):
        lines.append(f"{indent}  cue[{c_idx}] [id: {cue.id}] {_format_cue_full(cue)}")
    return lines


def _format_scene_full(cut: SceneCut, title: str, indent: str = "  ") -> list[str]:
    mood = cut.ambient_mood
    cam = cut.camera_start
    lines = [
        f"{indent}{title} [id: {cut.id}] · {cut.name} · map={cut.map_ref.kind}:{cut.map_ref.target_id}"
        + (f" (season={cut.map_ref.season_override})" if cut.map_ref.season_override else "")
        + f" · music={cut.music} · transition={cut.transition_in.kind}",
        f"{indent}  camera: mode={cam.mode} ({cam.x},{cam.y}) actor={cam.actor} clamp={cam.clamp} · "
        f"mood: {mood.lighting_mode} tint={mood.tint_hex} darkness={mood.darkness}",
    ]
    if cut.actors:
        actor_bits = []
        for a in cut.actors:
            pos = "offstage" if a.offstage else f"({a.x},{a.y})"
            extras = []
            if a.outfit_id:
                extras.append(f"outfit={a.outfit_id}")
            if a.initial_pose_frame is not None:
                extras.append(f"pose={a.initial_pose_frame}")
            if a.initial_clip_id:
                extras.append(f"clip={a.initial_clip_id}")
            if a.pixel_offset != (0, 0):
                extras.append(f"offset={a.pixel_offset}")
            if a.hide_shadow:
                extras.append("no_shadow")
            if a.swimming:
                extras.append("swimming")
            if a.override_name:
                extras.append(f"alias={a.override_name}")
            tail = f"[{','.join(extras)}]" if extras else ""
            actor_bits.append(f"{a.actor_id}@{pos} f={a.facing}{tail}")
        lines.append(f"{indent}  cast ({len(cut.actors)}): " + ", ".join(actor_bits))
    if cut.initial_props:
        prop_bits = [
            f"{p.instance_id}:{p.prop_asset_id or p.item_id or p.big_craftable_id or f'lantern({p.lantern_radius})'}@({p.x},{p.y})/{p.depth_mode}"
            for p in cut.initial_props
        ]
        lines.append(f"{indent}  initial_props ({len(cut.initial_props)}): " + ", ".join(prop_bits))
    if cut.tile_overrides:
        lines.append(f"{indent}  tile_overrides ({len(cut.tile_overrides)}): " + ", ".join(
            f"{t.layer}({t.x},{t.y}):{t.action}#{t.tile_index}" for t in cut.tile_overrides
        ))
    if cut.invisible_rects:
        lines.append(f"{indent}  invisible_rects ({len(cut.invisible_rects)}): " + ", ".join(
            f"({r.x},{r.y} {r.width}x{r.height})" for r in cut.invisible_rects
        ))
    if cut.beats:
        lines.append(f"{indent}  beats ({len(cut.beats)}):")
        for b_idx, beat in enumerate(cut.beats):
            lines.extend(_format_beat_full(beat, b_idx, indent=indent + "    "))
    else:
        lines.append(f"{indent}  beats: (empty)")
    return lines


def _collect_event_asset_refs(ev: StoryEvent) -> dict[str, set[str]]:
    refs: dict[str, set[str]] = {k: set() for k in ASSET_KINDS}

    def scan_cues(cues: tuple[Cue, ...]) -> None:
        for cue in cues:
            if isinstance(cue, SpriteAction) and cue.clip_id:
                refs["clip"].add(cue.clip_id)
            elif isinstance(cue, OutfitAction) and cue.outfit_id:
                refs["outfit"].add(cue.outfit_id)
            elif isinstance(cue, PropAction):
                if cue.prop_asset_id:
                    refs["prop"].add(cue.prop_asset_id)
                if cue.temp_actor_id:
                    refs["temp_actor"].add(cue.temp_actor_id)

    def scan_beat(beat: Beat) -> None:
        scan_cues(beat.cues)
        if isinstance(beat.anchor, ChoiceAnchor):
            for opt in beat.anchor.quick_options:
                for sb in opt.beats:
                    scan_beat(sb)

    def scan_cut(cut: SceneCut) -> None:
        if cut.map_ref.kind == "cutscene_map":
            refs["cutscene_map"].add(cut.map_ref.target_id)
        for a in cut.actors:
            if a.outfit_id:
                refs["outfit"].add(a.outfit_id)
            if a.initial_clip_id:
                refs["clip"].add(a.initial_clip_id)
            if a.actor_id.startswith("temp:"):
                refs["temp_actor"].add(a.actor_id.removeprefix("temp:"))
        for p in cut.initial_props:
            if p.prop_asset_id:
                refs["prop"].add(p.prop_asset_id)
        for beat in cut.beats:
            scan_beat(beat)

    for cut in ev.scenes:
        scan_cut(cut)
    for branch in ev.branches.values():
        for seg in branch.segments:
            if isinstance(seg, SceneCut):
                scan_cut(seg)
            else:
                scan_beat(seg)
    return refs


def inspect_heart_event(document: dict[str, Any], input: dict[str, Any], context: ToolContext) -> ToolOutcome:
    _, ev = _resolve_event(
        document,
        event_id=input.get("event_id"),
        hearts=input.get("hearts"),
        allow_sole_default=True,
    )
    character = document["character"]
    world = document.get("world")
    pack = _pack(document)
    include_readiness = True if input.get("include_readiness") is None else bool(input["include_readiness"])
    include_sprite_info = True if input.get("include_sprite_info") is None else bool(input["include_sprite_info"])

    lines = [
        f"Event: {ev.name or 'Untitled'} [id: {ev.id}] · {_hearts_label(ev)} · category={ev.category} · "
        f"status={ev.status} · trigger_location={ev.trigger_location} · skippable={ev.skippable} · skip_after_intro={ev.skip_after_intro}"
        + (f" · slug={ev.game_event_slug}" if ev.game_event_slug else "")
    ]
    lines.extend(_format_full_trigger(ev.trigger))
    for field_name in ("premise", "conflict", "outcome", "description", "aftermath_notes"):
        val = getattr(ev.notes, field_name, "")
        if str(val).strip():
            lines.append(f"  note.{field_name}: {val}")
    lines.extend(_format_aftermath(ev.aftermath))
    lines.append(_format_end_behavior(ev.end_behavior))

    lines.append(f"Scenes ({len(ev.scenes)}):")
    for idx, cut in enumerate(ev.scenes):
        lines.extend(_format_scene_full(cut, f"Scene {idx}", indent="  "))

    if ev.branches:
        lines.append(f"Branches ({len(ev.branches)}):")
        for bid, branch in ev.branches.items():
            end_s = "rejoins main scene" if branch.rejoin else f"ends ({branch.end_behavior.kind})"
            lines.append(f"  Branch [id: {bid}] · {branch.name} · {end_s}")
            lines.extend(_format_aftermath(branch.aftermath, indent="    "))
            if not branch.rejoin:
                lines.append(_format_end_behavior(branch.end_behavior, indent="    "))
            b_idx = 0
            c_idx = 0
            for seg in branch.segments:
                if isinstance(seg, SceneCut):
                    lines.extend(_format_scene_full(seg, f"Mid-branch Scene {c_idx}", indent="    "))
                    c_idx += 1
                else:
                    lines.extend(_format_beat_full(seg, b_idx, indent="    "))
                    b_idx += 1

    # Referenced assets + any unreferenced placeholder assets
    refs = _collect_event_asset_refs(ev)
    asset_lines: list[str] = []
    for c in pack.clips:
        if c.id in refs["clip"] or c.placeholder:
            steps_s = ",".join(f"{s.frame}x{s.repeat}" if s.repeat > 1 else str(s.frame) for s in c.steps)
            ph = f" [placeholder: {c.placeholder_description}]" if c.placeholder else " [ready]"
            asset_lines.append(f"  clip [id: {c.id}] {c.name} · actor={c.target_actor} steps=[{steps_s}] {c.frame_ms}ms {c.mode}{ph}")
    for o in pack.outfits:
        if o.id in refs["outfit"] or o.placeholder:
            ph = f" [placeholder: {o.placeholder_description}]" if o.placeholder else " [ready]"
            asset_lines.append(
                f"  outfit [id: {o.id}] {o.name} · actor={o.actor_id} suffix={o.suffix} "
                f"sprite={'yes' if o.sprite_ref else 'no'} portrait={'yes' if o.portrait_ref else 'no'}{ph}"
            )
    for p in pack.props:
        if p.id in refs["prop"] or p.placeholder:
            ph = f" [placeholder: {p.placeholder_description}]" if p.placeholder else " [ready]"
            asset_lines.append(f"  prop [id: {p.id}] {p.name} · {p.frame_width}x{p.frame_height} ({p.frame_count}f) {p.default_depth}{ph}")
    for t in pack.temp_actors:
        if t.id in refs["temp_actor"] or t.slug in refs["temp_actor"] or t.placeholder:
            ph = f" [placeholder: {t.placeholder_description}]" if t.placeholder else " [ready]"
            asset_lines.append(f"  temp_actor [id: {t.id}] {t.name} · {t.actor_subtype} {t.frame_width}x{t.frame_height}{ph}")
    for m in pack.cutscene_maps:
        if m.id in refs["cutscene_map"] or m.slug in refs["cutscene_map"] or m.placeholder:
            ph = f" [placeholder: {m.placeholder_description}]" if m.placeholder else " [ready]"
            asset_lines.append(f"  cutscene_map [id: {m.id}] {m.name} · {m.width}x{m.height} {'outdoors' if m.is_outdoors else 'indoors'}{ph}")
    if asset_lines:
        lines.append(f"Assets ({len(asset_lines)}):")
        lines.extend(asset_lines)

    if include_sprite_info:
        _, npc_desc = _npc_sprite_frame_info(document, context)
        farmer_sample = ", ".join(f"{f}={CURATED_FARMER_POSES[f][0]}" for f in (0, 6, 12, 35, 57, 90, 94, 95, 96, 98, 99, 100, 101, 102, 103, 104, 117))
        lines.append(f"Sprite frames: $npc={npc_desc} · farmer=0..{FARMER_MAX_FRAME} ({farmer_sample})")

    if include_readiness:
        readiness = validate_event(ev, pack, character=character, world=world)
        lines.append(f"Readiness: {readiness.level} ({len(readiness.issues)} issues)")
        for issue in readiness.issues:
            fix_s = f" [fix: {issue.fix_action.label}]" if issue.fix_action else ""
            lines.append(f"  [{issue.level}] {issue.code} ({issue.field}): {issue.message}{fix_s}")

    return ToolOutcome(document, None, "\n".join(lines))


# ---------------------------------------------------------------------------
# Tool 2: inspect_scene_map
# ---------------------------------------------------------------------------

def inspect_scene_map(document: dict[str, Any], input: dict[str, Any], context: ToolContext) -> ToolOutcome:
    location = input.get("location")
    if not isinstance(location, str) or not location.strip():
        raise ToolError("Give location as a vanilla map ID, world location internal_name, or CutsceneMap id/slug.")
    map_kind = input.get("map_kind")
    season = input.get("season") or "spring"
    if season not in SEASON_CHOICES:
        raise ToolError("Choose season from " + ", ".join(SEASON_CHOICES) + ".")

    try:
        geom = resolve_map_geometry(
            location.strip(),
            map_kind=map_kind,
            document=document,
            project_file=context.project_file,
            game_root=context.game_root,
            season=season,
        )
    except MapGeometryError as exc:
        raise ToolError(str(exc)) from None

    env = "outdoors" if geom.is_outdoors else "indoors"
    lines = [
        f"Map: {geom.location_id} ({geom.map_kind}) · {geom.width}x{geom.height} · {env} · "
        f"source: {geom.source} (Tier {geom.source_tier}) · default_tile: ({geom.default_tile[0]}, {geom.default_tile[1]})"
    ]
    if geom.landmarks:
        lines.append("Landmarks: " + " · ".join(
            f"{lm.name} ({lm.x},{lm.y})" + (f" — {lm.note}" if lm.note else "")
            for lm in geom.landmarks
        ))
    if geom.walkable_regions:
        lines.append("Walkable bounds: " + ", ".join(
            f"{r.name} ({r.x1},{r.y1})..({r.x2},{r.y2})" for r in geom.walkable_regions
        ))

    center_x = input.get("center_x")
    center_y = input.get("center_y")
    raw_tiles = input.get("check_tiles")
    raw_path = input.get("check_path")

    if center_x is not None or center_y is not None or (geom.collision_grid is not None and raw_tiles is None and raw_path is None):
        if center_x is not None and type(center_x) is not int:
            raise ToolError("center_x must be an integer.")
        if center_y is not None and type(center_y) is not int:
            raise ToolError("center_y must be an integer.")
        lines.append(render_ascii_slice(geom, center_x, center_y, width=25, height=15))

    if raw_tiles is not None:
        if not isinstance(raw_tiles, list) or len(raw_tiles) > 20:
            raise ToolError("check_tiles accepts up to 20 {x, y} tiles.")
        lines.append(f"Tile check ({len(raw_tiles)}):")
        for idx, pt in enumerate(raw_tiles, start=1):
            if not isinstance(pt, dict) or type(pt.get("x")) is not int or type(pt.get("y")) is not int:
                raise ToolError(f"check_tiles[{idx}] must have integer x and y.")
            res = check_tile(geom, pt["x"], pt["y"])
            if res.walkable:
                lines.append(f"  ({res.x}, {res.y}): walkable")
            else:
                sug = res.nearest_walkable or geom.default_tile
                lines.append(f"  ({res.x}, {res.y}): {res.status} (nearest walkable: ({sug[0]}, {sug[1]}))")

    if raw_path is not None:
        if not isinstance(raw_path, list) or len(raw_path) > 50:
            raise ToolError("check_path accepts up to 50 {x, y} waypoints.")
        pts: list[tuple[int, int]] = []
        for idx, pt in enumerate(raw_path, start=1):
            if not isinstance(pt, dict) or type(pt.get("x")) is not int or type(pt.get("y")) is not int:
                raise ToolError(f"check_path[{idx}] must have integer x and y.")
            pts.append((pt["x"], pt["y"]))
        p_res = check_path(geom, pts)
        if p_res.ok:
            lines.append(f"Path check: clear ({p_res.cells_checked} cells walkable).")
        else:
            blocked_s = ", ".join(f"({c.x},{c.y})={c.status}" for c in p_res.blocked_cells[:6])
            more = f" (+{len(p_res.blocked_cells) - 6} more)" if len(p_res.blocked_cells) > 6 else ""
            sugs = ", ".join(f"({sx},{sy})" for sx, sy in p_res.suggested_waypoints[:4])
            lines.append(f"Path check: BLOCKED at {blocked_s}{more}" + (f" · nearest clear: {sugs}" if sugs else ""))

    return ToolOutcome(document, None, "\n".join(lines))


# ---------------------------------------------------------------------------
# Tool 3: manage_heart_event
# ---------------------------------------------------------------------------

def _parse_notes_input(raw: Any, existing: StoryNotes) -> StoryNotes:
    if raw is None:
        return existing
    if not isinstance(raw, dict):
        raise ToolError("notes must be an object or null.")
    fields: dict[str, str] = {}
    for key in ("premise", "conflict", "outcome", "description", "aftermath_notes"):
        val = raw.get(key)
        if val is None:
            fields[key] = getattr(existing, key)
        elif isinstance(val, str) and len(val) <= 8000:
            fields[key] = val.strip()
        else:
            raise ToolError(f"notes.{key} must be text up to 8000 characters.")
    return StoryNotes(**fields)


def _parse_aftermath_list(raw: Any, existing: EventAftermath) -> EventAftermath:
    if raw is None:
        return existing
    if not isinstance(raw, list):
        raise ToolError("aftermath must be a list of reward objects or null.")
    f_deltas: list[FriendshipDelta] = []
    items: list[ItemGrant] = []
    mail_tomorrow: list[str] = []
    mail_today: list[str] = []
    flags: list[str] = []
    topics: list[ConversationTopicGrant] = []
    quests: list[str] = []
    trigger_actions: list[str] = []
    for idx, entry in enumerate(raw, start=1):
        if not isinstance(entry, dict):
            raise ToolError(f"aftermath[{idx}] must be an object.")
        kind = entry.get("kind")
        target = str(entry.get("target") or "").strip()
        amount = entry.get("amount")
        if kind == "friendship":
            if type(amount) is not int:
                raise ToolError(f"aftermath[{idx}]: friendship requires integer amount.")
            f_deltas.append(FriendshipDelta(actor=_norm_actor(target or "$npc"), amount=amount))
        elif kind == "item":
            if not target:
                raise ToolError(f"aftermath[{idx}]: item requires target item_id.")
            items.append(ItemGrant(
                item_id=target,
                count=int(amount) if amount is not None else 1,
                quality=int(entry["quality"]) if entry.get("quality") is not None else 0,
                hold_above_head=True if entry.get("hold_above_head") is None else bool(entry["hold_above_head"]),
            ))
        elif kind == "mail_tomorrow":
            if not target:
                raise ToolError(f"aftermath[{idx}]: mail_tomorrow requires target mail ID.")
            mail_tomorrow.append(target)
        elif kind == "mail_today":
            if not target:
                raise ToolError(f"aftermath[{idx}]: mail_today requires target mail ID.")
            mail_today.append(target)
        elif kind == "flag":
            if not target:
                raise ToolError(f"aftermath[{idx}]: flag requires target flag ID.")
            flags.append(target)
        elif kind == "topic":
            if not target:
                raise ToolError(f"aftermath[{idx}]: topic requires target topic ID.")
            topics.append(ConversationTopicGrant(topic_id=target, days=int(amount) if amount is not None else 4))
        elif kind == "quest":
            if not target:
                raise ToolError(f"aftermath[{idx}]: quest requires target quest ID.")
            quests.append(target)
        elif kind == "trigger_action":
            if not target:
                raise ToolError(f"aftermath[{idx}]: trigger_action requires target command.")
            trigger_actions.append(target)
        else:
            raise ToolError(f"aftermath[{idx}]: choose kind from {', '.join(_AFTERMATH_KINDS)}.")
    return EventAftermath(
        friendship_deltas=tuple(f_deltas),
        items=tuple(items),
        mail_tomorrow=tuple(mail_tomorrow),
        mail_today=tuple(mail_today),
        flags_to_set=tuple(flags),
        conversation_topics=tuple(topics),
        quests=tuple(quests),
        custom_trigger_actions=tuple(trigger_actions),
    )


def _parse_end_behavior_input(raw: Any, existing: EndBehavior, document: dict[str, Any]) -> EndBehavior:
    if raw is None:
        return existing
    if not isinstance(raw, dict):
        raise ToolError("end_behavior must be an object or null.")
    kind = raw.get("kind") if raw.get("kind") is not None else existing.kind
    if kind not in END_BEHAVIOR_KINDS:
        raise ToolError("Choose end_behavior.kind from " + ", ".join(END_BEHAVIOR_KINDS) + ".")
    actor = _norm_actor(raw.get("actor"), default=existing.actor) if raw.get("actor") is not None else existing.actor
    dialogue = _curly(str(raw["dialogue"]).strip()) if raw.get("dialogue") is not None else existing.dialogue
    x = raw["x"] if raw.get("x") is not None else existing.x
    y = raw["y"] if raw.get("y") is not None else existing.y
    if type(x) is not int or type(y) is not int:
        raise ToolError("end_behavior x and y must be integers.")
    ret_loc = existing.return_location
    if "return_location" in raw and raw["return_location"] is not None:
        cleaned_ret = str(raw["return_location"]).strip()
        if not cleaned_ret:
            ret_loc = None
        else:
            if cleaned_ret not in known_places(document):
                raise ToolError(f"Unknown return_location '{cleaned_ret}'. Use list_places to see valid locations.")
            ret_loc = cleaned_ret
    return EndBehavior(kind=kind, actor=actor, dialogue=dialogue, x=x, y=y, return_location=ret_loc)


def _parse_trigger_inputs(
    raw_core: Any,
    raw_advanced: Any,
    existing: EventTrigger,
    *,
    hearts_override: int | None,
    hearts_explicit: bool,
    romanceable: bool,
    is_new: bool,
) -> EventTrigger:
    if raw_core is not None and not isinstance(raw_core, dict):
        raise ToolError("trigger must be an object or null.")
    tr = raw_core or {}

    min_hearts = tr["min_hearts"] if tr.get("min_hearts") is not None else (hearts_override if hearts_explicit else existing.min_hearts)
    max_hearts = tr["max_hearts"] if tr.get("max_hearts") is not None else existing.max_hearts
    time_start = _parse_event_time(tr["time_start"], "trigger.time_start") if tr.get("time_start") is not None else existing.time_start
    time_end = _parse_event_time(tr["time_end"], "trigger.time_end") if tr.get("time_end") is not None else existing.time_end

    seasons = existing.seasons
    if tr.get("seasons") is not None:
        for s in tr["seasons"]:
            if s not in SEASON_CHOICES:
                raise ToolError("Choose seasons from " + ", ".join(SEASON_CHOICES) + ".")
        seasons = tuple(dict.fromkeys(tr["seasons"]))

    weathers = existing.weathers
    if tr.get("weathers") is not None:
        w_list = tr["weathers"] or ["any"]
        for w in w_list:
            if w not in WEATHER_CHOICES:
                raise ToolError("Choose weathers from " + ", ".join(WEATHER_CHOICES) + ".")
        weathers = tuple(dict.fromkeys(w_list))

    weekdays = existing.weekdays
    if tr.get("weekdays") is not None:
        for d in tr["weekdays"]:
            if d not in WEEKDAY_CHOICES:
                raise ToolError("Choose weekdays from " + ", ".join(WEEKDAY_CHOICES) + ".")
        weekdays = tuple(dict.fromkeys(tr["weekdays"]))

    relationship = existing.relationship
    if tr.get("relationship") is not None:
        if tr["relationship"] not in RELATIONSHIP_GATES:
            raise ToolError("Choose relationship from " + ", ".join(RELATIONSHIP_GATES) + ".")
        relationship = tr["relationship"]
    elif not romanceable:
        if relationship in ("dating", "married") or is_new:
            relationship = "any"
    elif is_new and hearts_override is not None:
        if hearts_override >= 14:
            relationship = "married"
        elif hearts_override >= 10:
            relationship = "dating"

    repeat = existing.repeat
    if tr.get("repeat") is not None:
        if tr["repeat"] not in ("once", "daily"):
            raise ToolError("trigger.repeat must be 'once' or 'daily'.")
        repeat = tr["repeat"]

    prereqs = (
        tuple(str(e).strip() for e in tr["prerequisite_event_ids"] if str(e).strip())
        if tr.get("prerequisite_event_ids") is not None
        else existing.prerequisite_event_ids
    )
    req_item = str(tr["required_item_id"]).strip() if tr.get("required_item_id") is not None else existing.required_item_id
    req_npc = bool(tr["require_npc_present"]) if tr.get("require_npc_present") is not None else existing.require_npc_present

    # Start advanced fields from existing (or defaults when raw_advanced == [])
    base = EventTrigger() if (raw_advanced is not None and isinstance(raw_advanced, list) and len(raw_advanced) == 0) else existing
    adv_fields: dict[str, Any] = {
        "min_friendship_points": base.min_friendship_points,
        "extra_npc_friendships": list(base.extra_npc_friendships),
        "not_spouse_npcs": list(base.not_spouse_npcs),
        "min_house_upgrade": base.min_house_upgrade,
        "min_year": base.min_year,
        "max_year": base.max_year,
        "min_money": base.min_money,
        "require_spouse_bed": base.require_spouse_bed,
        "no_festival_within_days": base.no_festival_within_days,
        "required_npcs_present": list(base.required_npcs_present),
        "required_npcs_visible": list(base.required_npcs_visible),
        "exclude_festivals": base.exclude_festivals,
        "exclude_passive_festivals": list(base.exclude_passive_festivals),
        "excluded_event_ids": list(base.excluded_event_ids),
        "required_mail_ids": list(base.required_mail_ids),
        "excluded_mail_ids": list(base.excluded_mail_ids),
        "required_conversation_topics": list(base.required_conversation_topics),
        "excluded_conversation_topics": list(base.excluded_conversation_topics),
        "min_free_inventory_slots": base.min_free_inventory_slots,
        "entry_tiles": list(base.entry_tiles),
        "chance": base.chance,
        "custom_gsq": list(base.custom_gsq),
        "raw_preconditions": list(base.raw_preconditions),
    }

    if raw_advanced is not None:
        pairs = _parse_kv_pairs(raw_advanced, _ADVANCED_TRIGGER_KEYS, "advanced_triggers")
        # Clear list-backed keys that appear in this call so supplied values cleanly replace them
        list_key_map = {
            "extra_npc_friendship": "extra_npc_friendships",
            "not_spouse_npc": "not_spouse_npcs",
            "required_npc_present": "required_npcs_present",
            "required_npc_visible": "required_npcs_visible",
            "exclude_passive_festival": "exclude_passive_festivals",
            "excluded_event_id": "excluded_event_ids",
            "required_mail_id": "required_mail_ids",
            "excluded_mail_id": "excluded_mail_ids",
            "required_conversation_topic": "required_conversation_topics",
            "excluded_conversation_topic": "excluded_conversation_topics",
            "entry_tile": "entry_tiles",
            "custom_gsq": "custom_gsq",
            "raw_precondition": "raw_preconditions",
        }
        cleared: set[str] = set()
        for k, v in pairs:
            if k in list_key_map and k not in cleared:
                adv_fields[list_key_map[k]] = []
                cleared.add(k)
            if k == "min_friendship_points":
                adv_fields[k] = None if not v else _parse_int_str(v, k)
            elif k == "extra_npc_friendship":
                if v:
                    if ":" not in v:
                        raise ToolError("extra_npc_friendship must use 'NPC:points' format (e.g. 'Willy:500').")
                    npc_part, pts_part = v.rsplit(":", 1)
                    adv_fields["extra_npc_friendships"].append((_norm_actor(npc_part), _parse_int_str(pts_part, k)))
            elif k in ("not_spouse_npc", "required_npc_present", "required_npc_visible"):
                if v:
                    adv_fields[list_key_map[k]].append(_norm_actor(v))
            elif k == "min_house_upgrade":
                val = 0 if not v else _parse_int_str(v, k)
                if not 0 <= val <= 3:
                    raise ToolError("min_house_upgrade must be 0..3.")
                adv_fields[k] = val
            elif k in ("min_year", "max_year", "no_festival_within_days"):
                adv_fields[k] = None if not v else _parse_int_str(v, k)
            elif k in ("min_money", "min_free_inventory_slots"):
                adv_fields[k] = 0 if not v else _parse_int_str(v, k)
            elif k in ("require_spouse_bed", "exclude_festivals"):
                adv_fields[k] = _parse_bool_str(v, k)
            elif k == "entry_tile":
                if v:
                    parts = [p.strip() for p in v.split(",")]
                    if len(parts) != 2:
                        raise ToolError("entry_tile must use 'x,y' integer format.")
                    adv_fields["entry_tiles"].append((_parse_int_str(parts[0], k), _parse_int_str(parts[1], k)))
            elif k == "chance":
                if not v:
                    adv_fields[k] = None
                else:
                    c = _parse_float_str(v, k)
                    if not 0.0 <= c <= 1.0:
                        raise ToolError("chance must be between 0.0 and 1.0.")
                    adv_fields[k] = c
            elif k in list_key_map:
                if v:
                    adv_fields[list_key_map[k]].append(v)

    return EventTrigger(
        min_hearts=min_hearts,
        max_hearts=max_hearts,
        min_friendship_points=adv_fields["min_friendship_points"],
        extra_npc_friendships=tuple(adv_fields["extra_npc_friendships"]),
        time_start=time_start,
        time_end=time_end,
        seasons=cast(tuple[SeasonChoice, ...], seasons),
        weathers=cast(tuple[WeatherChoice, ...], weathers),
        weekdays=cast(tuple[WeekdayChoice, ...], weekdays),
        relationship=cast(RelationshipGate, relationship),
        not_spouse_npcs=tuple(adv_fields["not_spouse_npcs"]),
        min_house_upgrade=adv_fields["min_house_upgrade"],
        min_year=adv_fields["min_year"],
        max_year=adv_fields["max_year"],
        min_money=adv_fields["min_money"],
        require_spouse_bed=adv_fields["require_spouse_bed"],
        no_festival_within_days=adv_fields["no_festival_within_days"],
        required_npcs_present=tuple(adv_fields["required_npcs_present"]),
        required_npcs_visible=tuple(adv_fields["required_npcs_visible"]),
        exclude_festivals=adv_fields["exclude_festivals"],
        exclude_passive_festivals=tuple(adv_fields["exclude_passive_festivals"]),
        prerequisite_event_ids=prereqs,
        excluded_event_ids=tuple(adv_fields["excluded_event_ids"]),
        required_mail_ids=tuple(adv_fields["required_mail_ids"]),
        excluded_mail_ids=tuple(adv_fields["excluded_mail_ids"]),
        required_conversation_topics=tuple(adv_fields["required_conversation_topics"]),
        excluded_conversation_topics=tuple(adv_fields["excluded_conversation_topics"]),
        required_item_id=req_item,
        min_free_inventory_slots=adv_fields["min_free_inventory_slots"],
        entry_tiles=tuple(adv_fields["entry_tiles"]),
        chance=adv_fields["chance"],
        repeat=cast(Literal["once", "daily"], repeat),
        custom_gsq=tuple(adv_fields["custom_gsq"]),
        raw_preconditions=tuple(adv_fields["raw_preconditions"]),
        require_npc_present=req_npc,
    )


def _v2_removal_dependencies(character: dict[str, Any], event_id: str) -> list[str]:
    errors: list[str] = []
    for row in character.get("events", []):
        if not isinstance(row, dict) or row.get("id") == event_id or not is_v2_event(row):
            continue
        tr = row.get("trigger") if isinstance(row.get("trigger"), dict) else {}
        if event_id in (tr.get("prerequisite_event_ids") or ()):
            errors.append(
                f"Event ‘{row.get('name') or 'Untitled event'}’ requires this event in prerequisite_event_ids. "
                "Update its prerequisites before removing this event."
            )
    return errors


def _resolve_map_ref_fields(
    map_kind: str | None,
    map_id: str | None,
    season_override: str | None,
    existing: MapRef,
    document: dict[str, Any],
    pack: EventAssetPack,
) -> MapRef:
    if map_kind is None and map_id is None and season_override is None:
        return existing
    if season_override is not None and season_override not in SEASON_CHOICES:
        raise ToolError("Choose season_override from " + ", ".join(SEASON_CHOICES) + ".")
    target = (map_id or existing.target_id).strip()
    if map_kind is None:
        if pack.get_cutscene_map(target) is not None:
            kind: Literal["vanilla", "world_location", "cutscene_map"] = "cutscene_map"
        elif target in _world_location_names(document):
            kind = "world_location"
        else:
            kind = "vanilla"
    else:
        kind = cast(Literal["vanilla", "world_location", "cutscene_map"], map_kind)

    eff_season = season_override if season_override is not None else existing.season_override
    if kind == "cutscene_map":
        cm = pack.get_cutscene_map(target)
        if cm is None:
            raise ToolError(f"Unknown cutscene_map '{target}'. Create it first with manage_event_asset(action='create', kind='cutscene_map', ...).")
        return MapRef(kind="cutscene_map", target_id=cm.id, season_override=eff_season)
    if kind == "world_location":
        if target not in _world_location_names(document):
            raise ToolError(f"Unknown world_location '{target}'. Use list_places to see designed places.")
        return MapRef(kind="world_location", target_id=target, season_override=eff_season)
    if kind == "vanilla":
        if target not in known_places(document):
            raise ToolError(f"Unknown place '{target}'. Use list_places to see valid Stardew locations.")
        return MapRef(kind="vanilla", target_id=target, season_override=eff_season)
    raise ToolError("map_kind must be vanilla, world_location, or cutscene_map.")


def _new_scene_cut(
    name: str,
    map_ref: MapRef,
    document: dict[str, Any],
    context: ToolContext,
) -> SceneCut:
    dx, dy = _default_cut_tile(map_ref, document, context)
    geom = _safe_geometry(map_ref, document, context)
    fy = dy + 2
    if geom is not None and not geom.is_walkable(dx, fy):
        near = geom.nearest_walkable(dx, fy, max_radius=5)
        fx, fy = near if (near is not None and near != (dx, dy)) else (dx, min(geom.height - 1, dy + 1))
    else:
        fx = dx
    return SceneCut(
        id=_uid(),
        name=name or "Scene",
        map_ref=map_ref,
        transition_in=SceneTransition(kind="black_reveal"),
        music="continue",
        camera_start=CameraStart(mode="actor", x=dx, y=dy, actor="$npc", clamp=True),
        ambient_mood=AmbientMood(lighting_mode="natural"),
        actors=(
            ActorPlacement(id=_uid(), actor_id="$npc", x=dx, y=dy, facing=2),
            ActorPlacement(id=_uid(), actor_id="farmer", x=fx, y=fy, facing=0),
        ),
        beats=(),
    )


def manage_heart_event(document: dict[str, Any], input: dict[str, Any], context: ToolContext) -> ToolOutcome:
    action = input.get("action")
    if action not in ("create", "update", "remove", "add_scene", "delete_scene", "reorder_scenes"):
        raise ToolError("Choose action from create, update, remove, add_scene, delete_scene, or reorder_scenes.")

    character = document["character"]
    romanceable = character.get("romanceable", True) is not False

    if action == "remove":
        _, target_ev = _resolve_event(document, event_id=input.get("event_id"), hearts=input.get("hearts"))
        deps = _v2_removal_dependencies(character, target_ev.id)
        if deps:
            raise ToolError("; ".join(deps))
        try:
            document["character"] = remove_event(character, target_ev.id)
        except StoryPlanningError as exc:
            raise ToolError("; ".join(issue["message"] for issue in exc.issues)) from None
        h = _hearts_value(target_ev)
        detail = f"Removed {_hearts_label(target_ev)} event · {target_ev.name}"
        receipt = {
            "section": "story",
            "title": "Updated Heart events",
            "detail": detail,
            "hearts": h,
            "anchor": f"story:{h}",
        }
        return ToolOutcome(document, receipt, f"Done. {detail}.")

    if action == "create":
        raw_name = input.get("name")
        if not isinstance(raw_name, str) or not raw_name.strip() or len(raw_name.strip()) > 100:
            raise ToolError("Give name as nonempty text up to 100 characters when creating an event.")
        name = raw_name.strip()

        hearts = input.get("hearts")
        if hearts is not None and (type(hearts) is not int or not 0 <= hearts <= 14):
            raise ToolError("Give hearts as a whole number from 0 to 14, or null.")
        if not romanceable and hearts is not None and hearts > 10:
            raise ToolError("A villager who cannot be romanced cannot exceed 10 hearts. Choose 0-10 hearts, or enable romance.")

        trigger_location = input.get("trigger_location") or character.get("home_map") or "Town"
        if trigger_location not in known_places(document):
            raise ToolError(f"Unknown place '{trigger_location}'. Use list_places to see valid locations.")

        explicit_id = input.get("event_id")
        if explicit_id is not None and str(explicit_id).strip():
            eid = str(explicit_id).strip()
            if len(eid) > 100:
                raise ToolError("event_id must be up to 100 characters.")
            if any(isinstance(r, dict) and r.get("id") == eid for r in character.get("events", [])):
                raise ToolError(f"An event with event_id '{eid}' already exists. Use action='update' to edit it.")
        else:
            eid = _uid()

        slug = str(input.get("game_event_slug") or "").strip()
        if slug and not _SAFE_SLUG.fullmatch(slug):
            raise ToolError("game_event_slug must use 1-64 ASCII letters, digits, or underscores.")

        trigger = _parse_trigger_inputs(
            input.get("trigger"),
            input.get("advanced_triggers"),
            EventTrigger(min_hearts=hearts),
            hearts_override=hearts,
            hearts_explicit=True,
            romanceable=romanceable,
            is_new=True,
        )
        category = input.get("category")
        if category is None:
            if hearts == 0:
                category = "intro"
            elif trigger.relationship == "married":
                category = "marriage"
            elif trigger.relationship == "dating":
                category = "romance"
            elif hearts is None:
                category = "special"
            else:
                category = "heart"
        elif category not in EVENT_CATEGORIES:
            raise ToolError("Choose category from " + ", ".join(EVENT_CATEGORIES) + ".")

        notes = _parse_notes_input(input.get("notes"), StoryNotes())
        aftermath = _parse_aftermath_list(input.get("aftermath"), EventAftermath())
        end_behavior = _parse_end_behavior_input(input.get("end_behavior"), EndBehavior(), document)

        world_locs = _world_location_names(document)
        map_kind: Literal["vanilla", "world_location", "cutscene_map"] = (
            "world_location" if trigger_location in world_locs else "vanilla"
        )
        cut0 = _new_scene_cut(
            input.get("scene_name") or "Opening scene",
            MapRef(kind=map_kind, target_id=trigger_location),
            document,
            context,
        )
        ev = StoryEvent(
            id=eid,
            schema_version=2,
            name=name,
            game_event_slug=slug,
            category=cast(EventCategory, category),
            hearts=hearts,
            status="draft",
            trigger_location=trigger_location,
            trigger=trigger,
            scenes=(cut0,),
            end_behavior=end_behavior,
            aftermath=aftermath,
            skippable=True if input.get("skippable") is None else bool(input["skippable"]),
            skip_after_intro=bool(input.get("skip_after_intro", False)),
            notes=notes,
        )
        _, notes_msgs, level = _validate_and_commit(document, ev, index=None)
        detail = f"Created {_hearts_label(ev)} event · {ev.name} · {ev.trigger_location}"
        receipt = _story_receipt(ev, detail, step=1, cut_index=0, cut_id=cut0.id)
        msg = f"Done. {detail} (event_id: {ev.id}, status: {ev.status}, readiness: {level})."
        if notes_msgs:
            msg += " Notes: " + " ".join(notes_msgs)
        return ToolOutcome(document, receipt, msg)

    idx, existing = _resolve_event(document, event_id=input.get("event_id"), hearts=input.get("hearts"))
    pack = _pack(document)

    if action == "add_scene":
        scenes = list(existing.scenes)
        default_kind: Literal["vanilla", "world_location", "cutscene_map"] = (
            "world_location" if existing.trigger_location in _world_location_names(document) else "vanilla"
        )
        base_ref = MapRef(kind=default_kind, target_id=existing.trigger_location)
        map_ref = _resolve_map_ref_fields(
            input.get("scene_map_kind"),
            input.get("scene_map_id"),
            None,
            base_ref,
            document,
            pack,
        )
        insert_at = input.get("cut_index")
        if insert_at is None:
            insert_at = len(scenes)
        elif type(insert_at) is not int or not 0 <= insert_at <= len(scenes):
            raise ToolError(f"cut_index for add_scene must be between 0 and {len(scenes)}.")
        new_cut = _new_scene_cut(
            str(input.get("scene_name") or f"Scene {len(scenes) + 1}").strip(),
            map_ref,
            document,
            context,
        )
        scenes.insert(insert_at, new_cut)
        updated = replace(existing, scenes=tuple(scenes), status=existing.status)
        _, notes_msgs, level = _validate_and_commit(
            document, updated, index=idx, owned_exact=frozenset({"scenes"}), owned_prefixes=(f"scenes.{insert_at}.",)
        )
        detail = f"{_hearts_label(updated)} event · {updated.name} · Added Scene {insert_at + 1} ({new_cut.name})"
        receipt = _story_receipt(updated, detail, step=1, cut_index=insert_at, cut_id=new_cut.id)
        msg = f"Done. {detail} (cut_id: {new_cut.id}, readiness: {level})."
        if notes_msgs:
            msg += " Notes: " + " ".join(notes_msgs)
        return ToolOutcome(document, receipt, msg)

    if action == "delete_scene":
        scenes = list(existing.scenes)
        if len(scenes) <= 1:
            raise ToolError("Cannot delete the only scene in an event. Remove the event instead or add another scene first.")
        ci = input.get("cut_index")
        if type(ci) is not int or not 0 <= ci < len(scenes):
            raise ToolError(f"cut_index for delete_scene must be between 0 and {len(scenes) - 1}.")
        removed = scenes.pop(ci)
        updated = replace(existing, scenes=tuple(scenes), status=existing.status)
        _, notes_msgs, level = _validate_and_commit(document, updated, index=idx, owned_exact=frozenset({"scenes"}), owned_prefixes=())
        detail = f"{_hearts_label(updated)} event · {updated.name} · Deleted scene '{removed.name}'"
        receipt = _story_receipt(updated, detail, step=1, cut_index=min(ci, len(scenes) - 1))
        msg = f"Done. {detail} ({len(scenes)} scenes remaining, readiness: {level})."
        if notes_msgs:
            msg += " Notes: " + " ".join(notes_msgs)
        return ToolOutcome(document, receipt, msg)

    if action == "reorder_scenes":
        order = input.get("scene_order")
        if not isinstance(order, list) or len(order) != len(existing.scenes):
            raise ToolError(f"scene_order must list all {len(existing.scenes)} scene IDs (or 0-based indices) in the desired order.")
        by_id = {c.id: c for c in existing.scenes}
        reordered: list[SceneCut] = []
        seen_ids: set[str] = set()
        for token in order:
            s = str(token).strip()
            if s in by_id:
                cut = by_id[s]
            elif s.isdigit() and 0 <= int(s) < len(existing.scenes):
                cut = existing.scenes[int(s)]
            else:
                raise ToolError(f"Unknown scene reference '{s}' in scene_order.")
            if cut.id in seen_ids:
                raise ToolError(f"Duplicate scene '{cut.id}' in scene_order.")
            seen_ids.add(cut.id)
            reordered.append(cut)
        updated = replace(existing, scenes=tuple(reordered), status=existing.status)
        _, notes_msgs, level = _validate_and_commit(document, updated, index=idx, owned_exact=frozenset({"scenes"}), owned_prefixes=())
        detail = f"{_hearts_label(updated)} event · {updated.name} · Reordered {len(reordered)} scenes"
        receipt = _story_receipt(updated, detail, step=1, cut_index=0, cut_id=reordered[0].id)
        msg = f"Done. {detail} (readiness: {level})."
        if notes_msgs:
            msg += " Notes: " + " ".join(notes_msgs)
        return ToolOutcome(document, receipt, msg)

    # action == "update": optional branch_id updates branch aftermath/end_behavior
    branch_id = str(input["branch_id"]).strip() if input.get("branch_id") else None
    if branch_id:
        if branch_id not in existing.branches:
            raise ToolError(f"Branch '{branch_id}' not found in event '{existing.id}'.")
        br = existing.branches[branch_id]
        updated_br = replace(
            br,
            aftermath=_parse_aftermath_list(input.get("aftermath"), br.aftermath),
            end_behavior=_parse_end_behavior_input(input.get("end_behavior"), br.end_behavior, document),
        )
        branches = {**existing.branches, branch_id: updated_br}
        updated = replace(existing, branches=branches, status=existing.status)
        _, notes_msgs, level = _validate_and_commit(
            document, updated, index=idx, owned_exact=frozenset(), owned_prefixes=(f"branches.{branch_id}.",)
        )
        detail = f"{_hearts_label(updated)} event · {updated.name} · Updated branch '{branch_id}' ending/aftermath"
        receipt = _story_receipt(updated, detail, step=5, branch_id=branch_id, watch_tab="ending")
        msg = f"Done. {detail} (readiness: {level})."
        if notes_msgs:
            msg += " Notes: " + " ".join(notes_msgs)
        return ToolOutcome(document, receipt, msg)

    # Event-level update (NEVER demotes status='ready' and NEVER wipes scenes/beats)
    name = existing.name
    if input.get("name") is not None:
        cleaned = str(input["name"]).strip()
        if not cleaned or len(cleaned) > 100:
            raise ToolError("Give name as nonempty text up to 100 characters.")
        name = cleaned

    hearts_explicit = "hearts" in input and input["hearts"] is not None
    hearts = input["hearts"] if hearts_explicit else existing.hearts
    if hearts is not None and (type(hearts) is not int or not 0 <= hearts <= 14):
        raise ToolError("Give hearts as a whole number from 0 to 14, or null.")
    if not romanceable and hearts is not None and hearts > 10:
        raise ToolError("A villager who cannot be romanced cannot exceed 10 hearts. Choose 0-10 hearts, or enable romance.")

    category = existing.category
    if input.get("category") is not None:
        if input["category"] not in EVENT_CATEGORIES:
            raise ToolError("Choose category from " + ", ".join(EVENT_CATEGORIES) + ".")
        category = input["category"]

    trigger_location = existing.trigger_location
    if input.get("trigger_location") is not None:
        loc = str(input["trigger_location"]).strip()
        if loc not in known_places(document):
            raise ToolError(f"Unknown place '{loc}'. Use list_places to see valid locations.")
        trigger_location = loc

    slug = existing.game_event_slug
    if "game_event_slug" in input and input["game_event_slug"] is not None:
        slug = str(input["game_event_slug"]).strip()
        if slug and not _SAFE_SLUG.fullmatch(slug):
            raise ToolError("game_event_slug must use 1-64 ASCII letters, digits, or underscores.")

    trigger = _parse_trigger_inputs(
        input.get("trigger"),
        input.get("advanced_triggers"),
        existing.trigger,
        hearts_override=hearts,
        hearts_explicit=hearts_explicit,
        romanceable=romanceable,
        is_new=False,
    )
    notes = _parse_notes_input(input.get("notes"), existing.notes)
    aftermath = _parse_aftermath_list(input.get("aftermath"), existing.aftermath)
    end_behavior = _parse_end_behavior_input(input.get("end_behavior"), existing.end_behavior, document)

    updated = replace(
        existing,
        name=name,
        game_event_slug=slug,
        category=cast(EventCategory, category),
        hearts=hearts,
        status=existing.status,
        trigger_location=trigger_location,
        trigger=trigger,
        end_behavior=end_behavior,
        aftermath=aftermath,
        skippable=existing.skippable if input.get("skippable") is None else bool(input["skippable"]),
        skip_after_intro=existing.skip_after_intro if input.get("skip_after_intro") is None else bool(input["skip_after_intro"]),
        notes=notes,
    )
    _, notes_msgs, level = _validate_and_commit(
        document,
        updated,
        index=idx,
        owned_exact=frozenset({"id", "name", "hearts", "category", "trigger_location", "game_event_slug", "scenes"}),
        owned_prefixes=("trigger.", "aftermath.", "end_behavior.", "notes."),
    )
    step1_touched = any(
        input.get(k) is not None
        for k in ("name", "hearts", "category", "trigger_location", "game_event_slug", "trigger", "advanced_triggers", "notes", "skippable", "skip_after_intro")
    )
    step5_touched = input.get("aftermath") is not None or input.get("end_behavior") is not None
    step = 5 if (step5_touched and not step1_touched) else 1
    watch_tab: Literal["ending", "test"] | None = "ending" if step == 5 else None

    detail = f"Updated {_hearts_label(updated)} event · {updated.name} · {updated.status}"
    receipt = _story_receipt(updated, detail, step=step, watch_tab=watch_tab)
    msg = f"Done. {detail} (event_id: {updated.id}, readiness: {level})."
    if notes_msgs:
        msg += " Notes: " + " ".join(notes_msgs)
    return ToolOutcome(document, receipt, msg)


# ---------------------------------------------------------------------------
# Tool 4: edit_event_stage
# ---------------------------------------------------------------------------

def _locate_scene_cut_in_list(
    cuts: list[SceneCut],
    cut_id: str | None,
    cut_index: int | None,
) -> tuple[int, SceneCut]:
    if not cuts:
        raise ToolError("No SceneCut exists here yet.")
    if cut_id is not None and str(cut_id).strip():
        target = str(cut_id).strip()
        for i, c in enumerate(cuts):
            if c.id == target:
                return i, c
        raise ToolError(f"Scene cut '{target}' not found.")
    ci = 0 if cut_index is None else cut_index
    if type(ci) is not int or not 0 <= ci < len(cuts):
        raise ToolError(f"cut_index must be between 0 and {len(cuts) - 1}.")
    return ci, cuts[ci]


def _apply_cast_update(
    raw_actors: Any,
    cast_mode: str,
    existing_cut: SceneCut,
    new_map_ref: MapRef,
    document: dict[str, Any],
    context: ToolContext,
) -> tuple[ActorPlacement, ...]:
    if raw_actors is None:
        return existing_cut.actors
    if not isinstance(raw_actors, list):
        raise ToolError("actors must be a list of actor objects.")

    same_map = (
        existing_cut.map_ref.kind == new_map_ref.kind
        and existing_cut.map_ref.target_id == new_map_ref.target_id
    )
    base_x, base_y = _default_cut_tile(new_map_ref, document, context)

    if cast_mode == "remove":
        rm_ids = {_norm_actor(item.get("actor_id")) for item in raw_actors if isinstance(item, dict) and item.get("actor_id")}
        kept = tuple(a for a in existing_cut.actors if a.actor_id not in rm_ids)
        return kept

    prev_by_key = {(a.actor_id, a.override_name): a for a in existing_cut.actors} if same_map else {}
    prev_by_actor: dict[str, ActorPlacement] = {}
    if same_map:
        for a in existing_cut.actors:
            prev_by_actor.setdefault(a.actor_id, a)

    def build_actor(item: dict[str, Any], idx: int) -> ActorPlacement:
        actor_id = _norm_actor(item.get("actor_id"))
        override_name = str(item.get("override_name") or "").strip()
        prev = prev_by_key.get((actor_id, override_name)) or (prev_by_actor.get(actor_id) if not override_name else None)
        if actor_id == "$npc":
            sx, sy, sf = base_x, base_y, 2
        elif actor_id == "farmer":
            sx, sy, sf = base_x, min(1000, base_y + 2), 0
        else:
            sx, sy, sf = min(1000, base_x + 2 * (idx + 1)), base_y, 2

        x = item["x"] if item.get("x") is not None else (prev.x if prev is not None else sx)
        y = item["y"] if item.get("y") is not None else (prev.y if prev is not None else sy)
        if type(x) is not int or type(y) is not int or not (-1000 <= x <= 1000 and -1000 <= y <= 1000):
            raise ToolError(f"Actor '{actor_id}': x and y must be integers from -1000 to 1000.")
        facing = _parse_facing(item.get("facing"), default=prev.facing if prev is not None else sf)
        ox = item["offset_x"] if item.get("offset_x") is not None else (prev.pixel_offset[0] if prev is not None else 0)
        oy = item["offset_y"] if item.get("offset_y") is not None else (prev.pixel_offset[1] if prev is not None else 0)
        return ActorPlacement(
            id=prev.id if prev is not None else _uid(),
            actor_id=actor_id,
            override_name=override_name or (prev.override_name if prev is not None else ""),
            x=x,
            y=y,
            facing=facing if facing is not None else 2,
            offstage=bool(item["offstage"]) if item.get("offstage") is not None else (prev.offstage if prev is not None else False),
            outfit_id=item["outfit_id"] if item.get("outfit_id") is not None else (prev.outfit_id if prev is not None else None),
            initial_pose_frame=int(item["initial_pose_frame"]) if item.get("initial_pose_frame") is not None else (prev.initial_pose_frame if prev is not None else None),
            initial_clip_id=item["initial_clip_id"] if item.get("initial_clip_id") is not None else (prev.initial_clip_id if prev is not None else None),
            pixel_offset=(int(ox), int(oy)),
            hide_shadow=bool(item["hide_shadow"]) if item.get("hide_shadow") is not None else (prev.hide_shadow if prev is not None else False),
            swimming=bool(item["swimming"]) if item.get("swimming") is not None else (prev.swimming if prev is not None else False),
        )

    if cast_mode == "replace":
        if len(raw_actors) > MAX_ACTORS_PER_CUT:
            raise ToolError(f"A scene cut supports up to {MAX_ACTORS_PER_CUT} actors.")
        return tuple(build_actor(item, i) for i, item in enumerate(raw_actors))

    # cast_mode == "merge" (default): update matching actors in place, append new ones, preserve untouched!
    merged = list(existing_cut.actors)
    for i, item in enumerate(raw_actors):
        if not isinstance(item, dict):
            raise ToolError(f"actors[{i + 1}] must be an object.")
        built = build_actor(item, i)
        match_idx = next(
            (idx for idx, a in enumerate(merged) if a.actor_id == built.actor_id and a.override_name == built.override_name),
            None,
        )
        if match_idx is None and not built.override_name:
            match_idx = next((idx for idx, a in enumerate(merged) if a.actor_id == built.actor_id), None)
        if match_idx is not None:
            merged[match_idx] = built
        else:
            merged.append(built)
    if len(merged) > MAX_ACTORS_PER_CUT:
        raise ToolError(f"A scene cut supports up to {MAX_ACTORS_PER_CUT} actors.")
    return tuple(merged)


def _apply_props_update(
    raw_props: Any,
    props_mode: str,
    existing_props: tuple[InitialPropPlacement, ...],
) -> tuple[InitialPropPlacement, ...]:
    if raw_props is None:
        return existing_props
    if not isinstance(raw_props, list):
        raise ToolError("initial_props must be a list of prop objects.")
    if props_mode == "remove":
        rm_ids = {str(p.get("instance_id") or "").strip() for p in raw_props if isinstance(p, dict)}
        return tuple(p for p in existing_props if p.instance_id not in rm_ids)

    def build_prop(p: dict[str, Any]) -> InitialPropPlacement:
        depth = p.get("depth_mode") or "y_sort"
        if depth not in DEPTH_LAYERS:
            raise ToolError("Choose depth_mode from " + ", ".join(DEPTH_LAYERS) + ".")
        return InitialPropPlacement(
            instance_id=str(p.get("instance_id") or _uid()).strip(),
            prop_asset_id=p.get("prop_asset_id"),
            item_id=p.get("item_id"),
            big_craftable_id=p.get("big_craftable_id"),
            lantern_radius=int(p["lantern_radius"]) if p.get("lantern_radius") is not None else None,
            x=float(p["x"]),
            y=float(p["y"]),
            depth_mode=depth,
            color_hex=p.get("color_hex"),
            flip=bool(p.get("flip", False)),
        )

    if props_mode == "replace":
        return tuple(build_prop(p) for p in raw_props)

    merged = list(existing_props)
    for p in raw_props:
        built = build_prop(p)
        match_idx = next((i for i, cur in enumerate(merged) if cur.instance_id == built.instance_id), None)
        if match_idx is not None:
            merged[match_idx] = built
        else:
            merged.append(built)
    return tuple(merged)


def _update_stage_cut(
    existing_cut: SceneCut,
    input: dict[str, Any],
    document: dict[str, Any],
    pack: EventAssetPack,
    context: ToolContext,
) -> SceneCut:
    map_ref = _resolve_map_ref_fields(
        input.get("map_kind"),
        input.get("map_id"),
        input.get("season_override"),
        existing_cut.map_ref,
        document,
        pack,
    )
    cast_mode = input.get("cast_mode") or "merge"
    if cast_mode not in ("merge", "replace", "remove"):
        raise ToolError("cast_mode must be merge, replace, or remove.")
    actors = _apply_cast_update(input.get("actors"), cast_mode, existing_cut, map_ref, document, context)

    props_mode = input.get("props_mode") or "merge"
    if props_mode not in ("merge", "replace", "remove"):
        raise ToolError("props_mode must be merge, replace, or remove.")
    props = _apply_props_update(input.get("initial_props"), props_mode, existing_cut.initial_props)

    music = existing_cut.music
    if input.get("music") is not None:
        m = str(input["music"]).strip()
        if not m:
            raise ToolError("Give music as a Stardew music cue ID, 'continue', or 'none'.")
        music = m

    tr = existing_cut.transition_in
    tr_kind = input.get("transition_kind") if input.get("transition_kind") is not None else tr.kind
    if tr_kind not in SCENE_TRANSITION_KINDS:
        raise ToolError("Choose transition_kind from " + ", ".join(SCENE_TRANSITION_KINDS) + ".")
    pan = tr.pan_during_fade_in
    if input.get("transition_pan") is not None:
        raw_pan = str(input["transition_pan"]).strip()
        pan = None if not raw_pan else _parse_int_triple(raw_pan, "transition_pan")
    transition_in = SceneTransition(
        kind=tr_kind,
        fade_out_speed=float(input["fade_out_speed"]) if input.get("fade_out_speed") is not None else tr.fade_out_speed,
        fade_in_speed=float(input["fade_in_speed"]) if input.get("fade_in_speed") is not None else tr.fade_in_speed,
        pan_during_fade_in=pan,
    )

    cam = existing_cut.camera_start
    cam_mode = input.get("camera_mode") if input.get("camera_mode") is not None else cam.mode
    if cam_mode not in ("tile", "actor", "follow"):
        raise ToolError("camera_mode must be tile, actor, or follow.")
    camera_start = CameraStart(
        mode=cam_mode,
        x=int(input["camera_x"]) if input.get("camera_x") is not None else cam.x,
        y=int(input["camera_y"]) if input.get("camera_y") is not None else cam.y,
        actor=_norm_actor(input["camera_actor"], default=cam.actor) if input.get("camera_actor") is not None else cam.actor,
        clamp=bool(input["camera_clamp"]) if input.get("camera_clamp") is not None else cam.clamp,
    )

    mood = existing_cut.ambient_mood
    lmode = input.get("lighting_mode") if input.get("lighting_mode") is not None else mood.lighting_mode
    if lmode not in LIGHTING_MODES:
        raise ToolError("Choose lighting_mode from " + ", ".join(LIGHTING_MODES) + ".")
    argb = mood.ambient_rgb
    if input.get("ambient_rgb") is not None:
        raw_rgb = str(input["ambient_rgb"]).strip()
        argb = None if not raw_rgb else _parse_int_triple(raw_rgb, "ambient_rgb")
    ambient_mood = AmbientMood(
        lighting_mode=lmode,
        tint_hex=str(input["tint_hex"]).strip() if input.get("tint_hex") is not None else mood.tint_hex,
        darkness=float(input["darkness"]) if input.get("darkness") is not None else mood.darkness,
        bg_color_hex=str(input["bg_color_hex"]).strip() if input.get("bg_color_hex") is not None else mood.bg_color_hex,
        ambient_rgb=argb,
    )

    tile_overrides = existing_cut.tile_overrides
    if input.get("tile_overrides") is not None:
        tile_overrides = tuple(
            TileOverride(
                layer=t["layer"],
                x=int(t["x"]),
                y=int(t["y"]),
                action=t.get("action") or "set",
                tile_index=int(t["tile_index"]) if t.get("tile_index") is not None else 0,
                tilesheet_id=t.get("tilesheet_id"),
            )
            for t in input["tile_overrides"]
        )

    invisible_rects = existing_cut.invisible_rects
    if input.get("invisible_rects") is not None:
        invisible_rects = tuple(
            TileRect(
                x=int(r["x"]),
                y=int(r["y"]),
                width=int(r["width"]) if r.get("width") is not None else 1,
                height=int(r["height"]) if r.get("height") is not None else 1,
            )
            for r in input["invisible_rects"]
        )

    name = str(input["name"]).strip() if input.get("name") is not None else existing_cut.name
    return replace(
        existing_cut,
        name=name or existing_cut.name,
        map_ref=map_ref,
        transition_in=transition_in,
        music=music,
        camera_start=camera_start,
        ambient_mood=ambient_mood,
        actors=actors,
        initial_props=props,
        tile_overrides=tile_overrides,
        invisible_rects=invisible_rects,
    )


def edit_event_stage(document: dict[str, Any], input: dict[str, Any], context: ToolContext) -> ToolOutcome:
    idx, existing = _resolve_event(document, event_id=input.get("event_id"), hearts=input.get("hearts"))
    pack = _pack(document)
    branch_id = str(input["branch_id"]).strip() if input.get("branch_id") else None

    if branch_id:
        if branch_id not in existing.branches:
            raise ToolError(f"Branch '{branch_id}' not found in event '{existing.id}'.")
        br = existing.branches[branch_id]
        seg_cuts = [(s_i, seg) for s_i, seg in enumerate(br.segments) if isinstance(seg, SceneCut)]
        if not seg_cuts:
            raise ToolError(f"Branch '{branch_id}' has no mid-branch SceneCut yet. Add one via edit_event_script(op='upsert_branch', scene_map_id=...).")
        rel_idx, target_cut = _locate_scene_cut_in_list([c for _, c in seg_cuts], input.get("cut_id"), input.get("cut_index"))
        seg_pos = seg_cuts[rel_idx][0]
        updated_cut = _update_stage_cut(target_cut, input, document, pack, context)
        new_segs = list(br.segments)
        new_segs[seg_pos] = updated_cut
        branches = {**existing.branches, branch_id: replace(br, segments=tuple(new_segs))}
        updated_ev = replace(existing, branches=branches, status=existing.status)
        target_idx = rel_idx
        owned_prefixes: tuple[str, ...] = (f"branches.{branch_id}.",)
    else:
        scenes = list(existing.scenes)
        target_idx, target_cut = _locate_scene_cut_in_list(scenes, input.get("cut_id"), input.get("cut_index"))
        updated_cut = _update_stage_cut(target_cut, input, document, pack, context)
        scenes[target_idx] = updated_cut
        updated_ev = replace(existing, scenes=tuple(scenes), status=existing.status)
        owned_prefixes = (f"scenes.{target_idx}.",)

    _, notes_msgs, level = _validate_and_commit(
        document,
        updated_ev,
        index=idx,
        owned_exact=frozenset({"scenes", "branches"}),
        owned_prefixes=owned_prefixes,
    )

    walk_warnings: list[str] = []
    geom = _safe_geometry(updated_cut.map_ref, document, context)
    if geom is not None:
        walk_warnings = validate_coordinates(geom, actors=updated_cut.actors, props=updated_cut.initial_props)

    scope_label = f"Branch '{branch_id}' Scene {target_idx + 1}" if branch_id else f"Scene {target_idx + 1}"
    detail = f"{_hearts_label(updated_ev)} event · {updated_ev.name} · Staged {scope_label} ({updated_cut.name})"
    receipt = _story_receipt(updated_ev, detail, step=2, cut_index=target_idx, cut_id=updated_cut.id, branch_id=branch_id)
    msg = f"Done. {detail} (cast: {len(updated_cut.actors)}, readiness: {level})."
    all_notes = [*walk_warnings, *notes_msgs]
    if all_notes:
        msg += " " + " ".join(all_notes)
    return ToolOutcome(document, receipt, msg)


# ---------------------------------------------------------------------------
# Tool 5: edit_event_script
# ---------------------------------------------------------------------------

def _parse_script_beat(raw: dict[str, Any], *, allow_choice: bool = True, fallback_id: str | None = None) -> Beat:
    if not isinstance(raw, dict):
        raise ToolError("Each beat must be an object.")
    bid = str(raw.get("id") or fallback_id or _uid())
    label = str(raw.get("label") or "").strip()
    kind = raw.get("kind")
    if kind not in _SCRIPT_BEAT_KINDS:
        raise ToolError("Choose beat kind from " + ", ".join(_SCRIPT_BEAT_KINDS) + ".")
    extra = _kv_dict(raw.get("extra"), _BEAT_EXTRA_KEYS, "beat.extra")

    if kind == "kiss_preset":
        kiss = new_kiss_beat(
            npc_actor=_norm_actor(raw.get("actor")),
            npc_dx=_parse_int_str(extra["npc_dx"], "npc_dx") if "npc_dx" in extra else -16,
            farmer_dx=_parse_int_str(extra["farmer_dx"], "farmer_dx") if "farmer_dx" in extra else 16,
            steps=_parse_int_str(extra["steps"], "steps") if "steps" in extra else 4,
            step_ms=_parse_int_str(extra["step_ms"], "step_ms") if "step_ms" in extra else 50,
            pause_ms=int(raw["duration_ms"]) if raw.get("duration_ms") is not None else 1500,
            npc_flip=bool(raw.get("flag", False)),
        )
        return Beat(id=bid, label=label or kiss.label, cues=kiss.cues, anchor=kiss.anchor)

    if kind in ("dialogue", "message", "split_speak", "banner"):
        actor = _norm_actor(raw.get("actor"))
        style: Literal["speak", "message", "split_speak", "banner"] = (
            "speak" if kind == "dialogue" else cast(Literal["speak", "message", "split_speak", "banner"], kind)
        )
        if kind == "dialogue" and actor == "farmer":
            style = "message"
        feeling = raw.get("feeling")
        if style == "split_speak":
            raw_splits = raw.get("split_texts") or []
            if not isinstance(raw_splits, list) or not raw_splits:
                raise ToolError("split_speak requires nonempty split_texts.")
            splits = tuple(_format_dialogue_text(str(line), actor=actor, style="speak", feeling=feeling)[0] for line in raw_splits)
            anchor: Anchor = DialogueAnchor(style="split_speak", actor=actor, text="", split_texts=splits)
        else:
            text_raw = raw.get("text")
            if not isinstance(text_raw, str) or not text_raw.strip():
                raise ToolError(f"{kind} beat requires nonempty text.")
            formatted, expr = _format_dialogue_text(text_raw, actor=actor, style=style, feeling=feeling)
            banner_color = _parse_int_str(extra["banner_color"], "banner_color") if "banner_color" in extra else 4
            anchor = DialogueAnchor(style=style, actor=actor, text=formatted, expression=expr, banner_color=banner_color)
        return Beat(id=bid, label=label, cues=(), anchor=anchor)

    if kind == "pause":
        dur = raw.get("duration_ms")
        if type(dur) is not int or not 1 <= dur <= 60000:
            raise ToolError("Pause duration_ms must be an integer from 1 to 60000.")
        return Beat(id=bid, label=label, cues=(), anchor=PauseAnchor(duration_ms=dur, precise=bool(raw.get("flag", False))))

    if kind == "fade":
        direction = raw.get("direction") or "to_black"
        if direction not in ("to_black", "to_clear"):
            raise ToolError("Fade direction must be 'to_black' or 'to_clear'.")
        speed = float(raw["speed"]) if raw.get("speed") is not None else 0.007
        use_global = _parse_bool_str(extra["use_global_fade"], "use_global_fade") if "use_global_fade" in extra else True
        return Beat(
            id=bid,
            label=label,
            cues=(),
            anchor=FadeAnchor(
                direction=direction,
                speed=speed,
                use_fade_unfade=bool(raw.get("flag", False)),
                use_global_fade=use_global,
            ),
        )

    if kind == "wait_motion":
        wmode = raw.get("mode") or "all"
        if wmode not in ("all", "actor"):
            raise ToolError("wait_motion mode must be 'all' or 'actor'.")
        actor_opt = _norm_actor(raw["actor"]) if raw.get("actor") is not None else None
        tt = (
            (_parse_int_str(extra["target_x"], "target_x"), _parse_int_str(extra["target_y"], "target_y"))
            if "target_x" in extra and "target_y" in extra
            else None
        )
        return Beat(id=bid, label=label, cues=(), anchor=WaitMotionAnchor(mode=wmode, actor=actor_opt, target_tile=tt))

    if kind == "raw":
        cmds = raw.get("split_texts")
        if not isinstance(cmds, list) or not cmds or not all(isinstance(c, str) for c in cmds):
            raise ToolError("raw beat requires a nonempty list of commands in split_texts.")
        return Beat(
            id=bid,
            label=label,
            cues=(),
            anchor=RawCommand(id=_uid(), blocking=True, commands=tuple(c.strip() for c in cmds if c.strip()), note=extra.get("raw_note", "")),
        )

    # Choices
    if not allow_choice:
        raise ToolError("Choices cannot be nested inside quick_reply sub-beats.")
    prompt = str(raw.get("text") or "").strip()

    if kind == "quick_reply":
        raw_opts = raw.get("options")
        if not isinstance(raw_opts, list) or not 1 <= len(raw_opts) <= MAX_QUICK_REPLY_OPTIONS:
            raise ToolError(f"quick_reply needs between 1 and {MAX_QUICK_REPLY_OPTIONS} options.")
        quick_opts: list[QuickReplyOption] = []
        for idx, opt in enumerate(raw_opts, start=1):
            olabel = str(opt.get("label") or "").strip()
            if not olabel:
                raise ToolError(f"quick_reply option {idx} needs a nonempty label.")
            sub_beats: tuple[Beat, ...] = ()
            if opt.get("reply_text") is not None and str(opt["reply_text"]).strip():
                r_actor = _norm_actor(opt.get("reply_actor"))
                r_style: Literal["speak", "message"] = "message" if r_actor == "farmer" else "speak"
                ftxt, fexpr = _format_dialogue_text(str(opt["reply_text"]), actor=r_actor, style=r_style, feeling=opt.get("reply_feeling"))
                sub_beats = (Beat(id=_uid(), anchor=DialogueAnchor(style=r_style, actor=r_actor, text=ftxt, expression=fexpr)),)
            quick_opts.append(QuickReplyOption(id=str(opt.get("id") or _uid()), label=olabel, beats=sub_beats))
        return Beat(
            id=bid,
            label=label,
            cues=(),
            anchor=ChoiceAnchor(mode="quick_reply", prompt=prompt, question_key=raw.get("mode"), quick_options=tuple(quick_opts)),
        )

    if kind == "branch_choice":
        raw_opts = raw.get("options")
        if not isinstance(raw_opts, list) or not 2 <= len(raw_opts) <= 4:
            raise ToolError("branch_choice needs between 2 and 4 options.")
        branch_opts: list[BranchOption] = []
        for idx, opt in enumerate(raw_opts, start=1):
            olabel = str(opt.get("label") or "").strip()
            obid = str(opt.get("branch_id") or "").strip()
            if not olabel or not obid:
                raise ToolError(f"branch_choice option {idx} needs both label and branch_id.")
            branch_opts.append(BranchOption(id=str(opt.get("id") or _uid()), label=olabel, branch_id=obid))
        return Beat(
            id=bid,
            label=label,
            cues=(),
            anchor=ChoiceAnchor(mode="branch", prompt=prompt, question_key=raw.get("mode"), branch_options=tuple(branch_opts)),
        )

    if kind == "conditional_branch":
        cond = str(raw.get("mode") or "").strip()
        if_true = str(raw.get("target_branch_id") or "").strip()
        if_false = str(raw["else_branch_id"]).strip() if raw.get("else_branch_id") else None
        if not if_true:
            raise ToolError("conditional_branch requires target_branch_id.")
        return Beat(
            id=bid,
            label=label,
            cues=(),
            anchor=ChoiceAnchor(
                mode="conditional_branch",
                prompt=prompt,
                condition_flag_or_answer=cond,
                if_true_branch_id=if_true,
                if_false_branch_id=if_false,
            ),
        )

    if kind == "set_split":
        raw_splits = raw.get("split_texts")
        if not isinstance(raw_splits, list) or len(raw_splits) < 2:
            raise ToolError("set_split requires at least 2 option labels in split_texts.")
        return Beat(
            id=bid,
            label=label,
            cues=(),
            anchor=ChoiceAnchor(mode="set_split", prompt=prompt, split_options=tuple(str(s).strip() for s in raw_splits)),
        )

    raise ToolError(f"Unsupported beat kind '{kind}'.")


def _locate_beat_index(beats: list[Beat], beat_id: str | None, beat_index: int | None) -> int:
    if beat_id is not None and str(beat_id).strip():
        target = str(beat_id).strip()
        for idx, b in enumerate(beats):
            if b.id == target:
                return idx
        raise ToolError(f"Beat '{target}' was not found. Use inspect_heart_event to check beat IDs.")
    if beat_index is not None:
        if type(beat_index) is not int or not 0 <= beat_index < len(beats):
            raise ToolError(f"beat_index must be between 0 and {max(0, len(beats) - 1)}.")
        return beat_index
    raise ToolError("Provide beat_id (preferred) or beat_index to target a beat.")


def _update_dialogue_on_beat(target: Beat, input: dict[str, Any]) -> Beat:
    if not isinstance(target.anchor, DialogueAnchor):
        raise ToolError(
            f"Beat '{target.id}' does not have a dialogue anchor (found {type(target.anchor).__name__ if target.anchor else 'none'}). "
            "Use replace_beat for non-dialogue beats."
        )
    old = target.anchor
    style = input.get("style") if input.get("style") is not None else old.style
    actor = _norm_actor(input["actor"], default=old.actor) if input.get("actor") is not None else old.actor
    feeling = input.get("feeling")
    existing_expr = old.expression or _extract_trailing_tag(old.text)

    if style == "split_speak":
        raw_splits = input.get("split_texts") if input.get("split_texts") is not None else list(old.split_texts)
        if not raw_splits:
            raise ToolError("split_speak requires nonempty split_texts.")
        splits = tuple(_format_dialogue_text(str(line), actor=actor, style="speak", feeling=feeling)[0] for line in raw_splits)
        new_anchor = DialogueAnchor(style="split_speak", actor=actor, text="", split_texts=splits)
    else:
        raw_text = input.get("text") if input.get("text") is not None else old.text
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise ToolError("Dialogue text cannot be empty.")
        # Preserve portrait mood when feeling is None and new text has no explicit trailing tag!
        formatted, new_expr = _format_dialogue_text(
            raw_text,
            actor=actor,
            style=style,
            feeling=feeling,
            preserve_expression=existing_expr if feeling is None else None,
        )
        banner_color = int(input["banner_color"]) if input.get("banner_color") is not None else old.banner_color
        new_anchor = DialogueAnchor(style=style, actor=actor, text=formatted, expression=new_expr, banner_color=banner_color)

    new_label = str(input["label"]).strip() if input.get("label") is not None else target.label
    # Preserve target.id and target.cues verbatim!
    return Beat(id=target.id, label=new_label, cues=target.cues, anchor=new_anchor)


def _apply_script_op_to_beats(
    beats: list[Beat],
    op: str,
    input: dict[str, Any],
    *,
    allow_choice: bool = True,
    target_beat_id: str | None = None,
    target_beat_index: int | None = None,
) -> tuple[list[Beat], str | None, str]:
    updated = list(beats)

    if op == "append_beats":
        raw_beats = input.get("beats")
        if not isinstance(raw_beats, list) or not raw_beats:
            raise ToolError("append_beats requires a nonempty beats list.")
        new_beats = [_parse_script_beat(b, allow_choice=allow_choice) for b in raw_beats]
        if len(updated) + len(new_beats) > MAX_BEATS_PER_SCENE:
            raise ToolError(f"A scene holds up to {MAX_BEATS_PER_SCENE} beats.")
        updated.extend(new_beats)
        return updated, new_beats[0].id, f"appended {len(new_beats)} beat{'' if len(new_beats) == 1 else 's'}"

    if op == "insert_beats":
        raw_beats = input.get("beats")
        if not isinstance(raw_beats, list) or not raw_beats:
            raise ToolError("insert_beats requires a nonempty beats list.")
        new_beats = [_parse_script_beat(b, allow_choice=allow_choice) for b in raw_beats]
        pos_mode = input.get("insert_position") or "after"
        if pos_mode not in ("before", "after"):
            raise ToolError("insert_position must be 'before' or 'after'.")
        if target_beat_id is not None and str(target_beat_id).strip():
            a_idx = _locate_beat_index(updated, target_beat_id, None)
            insert_at = a_idx if pos_mode == "before" else a_idx + 1
        elif target_beat_index is not None:
            if type(target_beat_index) is not int or not 0 <= target_beat_index <= len(updated):
                raise ToolError(f"beat_index for insert_beats must be between 0 and {len(updated)}.")
            insert_at = target_beat_index
        else:
            insert_at = len(updated)
        updated[insert_at:insert_at] = new_beats
        return updated, new_beats[0].id, f"inserted {len(new_beats)} beat{'' if len(new_beats) == 1 else 's'}"

    if op == "update_dialogue":
        b_idx = _locate_beat_index(updated, target_beat_id, target_beat_index)
        updated[b_idx] = _update_dialogue_on_beat(updated[b_idx], input)
        return updated, updated[b_idx].id, f"updated dialogue on beat {updated[b_idx].id}"

    if op == "replace_beat":
        b_idx = _locate_beat_index(updated, target_beat_id, target_beat_index)
        target = updated[b_idx]
        raw_beats = input.get("beats")
        if not isinstance(raw_beats, list) or len(raw_beats) != 1:
            raise ToolError("replace_beat requires beats with exactly 1 replacement beat object.")
        parsed = _parse_script_beat(raw_beats[0], allow_choice=allow_choice, fallback_id=target.id)
        # Preserve existing choreography cues on replace_beat!
        parsed = replace(parsed, cues=target.cues)
        updated[b_idx] = parsed
        return updated, parsed.id, f"replaced beat {parsed.id}"

    if op == "delete_beats":
        to_delete: set[int] = set()
        if target_beat_id is not None and str(target_beat_id).strip():
            to_delete.add(_locate_beat_index(updated, target_beat_id, None))
        if target_beat_index is not None:
            to_delete.add(_locate_beat_index(updated, None, target_beat_index))
        for bid in (input.get("beat_ids") or ()):
            to_delete.add(_locate_beat_index(updated, bid, None))
        for bi in (input.get("beat_indices") or ()):
            to_delete.add(_locate_beat_index(updated, None, bi))
        if not to_delete:
            raise ToolError("delete_beats requires beat_id, beat_index, beat_ids, or beat_indices.")
        kept = [b for i, b in enumerate(updated) if i not in to_delete]
        return kept, None, f"deleted {len(to_delete)} beat{'' if len(to_delete) == 1 else 's'}"

    if op == "reorder_beats":
        order = input.get("beat_ids")
        if not isinstance(order, list) or len(order) != len(updated):
            raise ToolError(f"reorder_beats requires beat_ids with all {len(updated)} beat IDs in order.")
        by_id = {b.id: b for b in updated}
        reordered: list[Beat] = []
        seen: set[str] = set()
        for bid in order:
            s = str(bid).strip()
            if s not in by_id:
                raise ToolError(f"Unknown beat_id '{s}' in reorder_beats.")
            if s in seen:
                raise ToolError(f"Duplicate beat_id '{s}' in reorder_beats.")
            seen.add(s)
            reordered.append(by_id[s])
        return reordered, reordered[0].id if reordered else None, f"reordered {len(reordered)} beats"

    raise ToolError(f"Unsupported script op '{op}'.")


def _apply_quick_option_script_op(
    beats: list[Beat],
    op: str,
    input: dict[str, Any],
    quick_option_id: str,
    sub_beat_id: str | None,
) -> tuple[list[Beat], str, str | None, str]:
    """Apply a script op inside a ChoiceAnchor.quick_options entry (or rename its button label)."""
    updated = list(beats)
    b_idx = _locate_beat_index(updated, input.get("beat_id"), input.get("beat_index"))
    parent = updated[b_idx]
    if not isinstance(parent.anchor, ChoiceAnchor) or parent.anchor.mode != "quick_reply":
        raise ToolError(f"Beat '{parent.id}' is not a quick_reply choice beat.")
    opts = list(parent.anchor.quick_options)
    o_idx = next((i for i, o in enumerate(opts) if o.id == quick_option_id), None)
    if o_idx is None:
        raise ToolError(f"Quick-reply option '{quick_option_id}' not found on beat '{parent.id}'.")
    opt = opts[o_idx]

    # Rename quick-reply button label cleanly when sub_beat_id is null
    if op == "update_dialogue" and not sub_beat_id and input.get("label") is not None and input.get("text") is None:
        new_lbl = str(input["label"]).strip()
        if not new_lbl:
            raise ToolError("Quick-reply option label cannot be empty.")
        opts[o_idx] = replace(opt, label=new_lbl)
        updated[b_idx] = replace(parent, anchor=replace(parent.anchor, quick_options=tuple(opts)))
        return updated, parent.id, None, f"renamed quick-reply option '{quick_option_id}'"

    new_subs, primary_sub_id, desc = _apply_script_op_to_beats(
        list(opt.beats),
        op,
        input,
        allow_choice=False,
        target_beat_id=sub_beat_id,
        target_beat_index=None,
    )
    opts[o_idx] = replace(opt, beats=tuple(new_subs))
    updated[b_idx] = replace(parent, anchor=replace(parent.anchor, quick_options=tuple(opts)))
    return updated, parent.id, primary_sub_id, f"{desc} in quick-reply option '{opt.label}'"


def _update_branch_beat_container(
    branch: ChoiceBranch,
    *,
    cut_id: str | None,
    cut_index: int | None,
    beat_id: str | None,
    fn,
) -> tuple[ChoiceBranch, int | None, Any]:
    """Run ``fn(beats_list) -> (new_beats, extra)`` on the targeted mid-branch cut or top-level beats."""
    segs = list(branch.segments)
    seg_cuts = [(s_i, seg) for s_i, seg in enumerate(segs) if isinstance(seg, SceneCut)]

    # Explicit mid-branch cut target
    if cut_id is not None or cut_index is not None:
        rel_idx, cut = _locate_scene_cut_in_list([c for _, c in seg_cuts], cut_id, cut_index)
        seg_pos = seg_cuts[rel_idx][0]
        new_beats, extra = fn(list(cut.beats))
        segs[seg_pos] = replace(cut, beats=tuple(new_beats))
        return replace(branch, segments=tuple(segs)), rel_idx, extra

    # Auto-locate beat_id inside a mid-branch SceneCut if present
    if beat_id is not None and str(beat_id).strip():
        target = str(beat_id).strip()
        for rel_idx, (seg_pos, cut) in enumerate(seg_cuts):
            if any(b.id == target for b in cut.beats):
                new_beats, extra = fn(list(cut.beats))
                segs[seg_pos] = replace(cut, beats=tuple(new_beats))
                return replace(branch, segments=tuple(segs)), rel_idx, extra

    top_beats = [seg for seg in segs if isinstance(seg, Beat)]
    new_beats, extra = fn(top_beats)
    if not seg_cuts:
        rebuilt: list[Beat | SceneCut] = list(new_beats)
    else:
        rebuilt = []
        cut_slots = dict(seg_cuts)
        it = iter(new_beats)
        for i in range(len(segs)):
            if i in cut_slots:
                rebuilt.append(cut_slots[i])
            else:
                nxt = next(it, None)
                if nxt is not None:
                    rebuilt.append(nxt)
        rebuilt.extend(it)
    return replace(branch, segments=tuple(rebuilt)), None, extra


def edit_event_script(document: dict[str, Any], input: dict[str, Any], context: ToolContext) -> ToolOutcome:
    op = input.get("op")
    if op not in _SCRIPT_OPS:
        raise ToolError("Choose op from " + ", ".join(_SCRIPT_OPS) + ".")

    idx, existing = _resolve_event(document, event_id=input.get("event_id"), hearts=input.get("hearts"))
    pack = _pack(document)
    scenes = list(existing.scenes)
    branches = dict(existing.branches)

    branch_id = str(input["branch_id"]).strip() if input.get("branch_id") else None
    quick_option_id = str(input["quick_option_id"]).strip() if input.get("quick_option_id") else None
    sub_beat_id = str(input["sub_beat_id"]).strip() if input.get("sub_beat_id") else None

    primary_beat_id: str | None = None
    primary_sub_id: str | None = None
    cut_idx_receipt: int | None = None
    cut_id_receipt: str | None = None
    owned_prefixes: tuple[str, ...] = ()

    if op == "upsert_branch":
        if not branch_id:
            raise ToolError("upsert_branch requires a nonempty branch_id.")
        cur = branches.get(branch_id)
        b_name = str(input["branch_name"]).strip() if input.get("branch_name") is not None else (cur.name if cur is not None else branch_id)
        rejoin = bool(input["rejoin"]) if input.get("rejoin") is not None else (cur.rejoin if cur is not None else False)
        segs = list(cur.segments) if cur is not None else []
        if input.get("scene_map_id") is not None or input.get("scene_map_kind") is not None:
            default_ref = scenes[0].map_ref if scenes else MapRef(kind="vanilla", target_id=existing.trigger_location)
            mref = _resolve_map_ref_fields(input.get("scene_map_kind"), input.get("scene_map_id"), None, default_ref, document, pack)
            new_cut = _new_scene_cut(str(input.get("scene_name") or f"{b_name} scene").strip(), mref, document, context)
            segs.append(new_cut)
            cut_id_receipt = new_cut.id
            cut_idx_receipt = sum(1 for s in segs if isinstance(s, SceneCut)) - 1
        if input.get("beats") is not None:
            new_beats = [_parse_script_beat(b) for b in input["beats"]]
            segs.extend(new_beats)
            if new_beats:
                primary_beat_id = new_beats[0].id
        upserted = ChoiceBranch(
            id=branch_id,
            name=b_name,
            segments=tuple(segs),
            rejoin=rejoin,
            end_behavior=cur.end_behavior if cur is not None else EndBehavior(),
            aftermath=cur.aftermath if cur is not None else EventAftermath(),
        )
        branches[branch_id] = upserted
        owned_prefixes = (f"branches.{branch_id}.",)

        # Optionally link branch onto a branch_choice beat
        if input.get("beat_id") is not None or input.get("beat_index") is not None:
            c_idx, cut = _locate_scene_cut_in_list(scenes, input.get("cut_id"), input.get("cut_index"))
            c_beats = list(cut.beats)
            b_idx = _locate_beat_index(c_beats, input.get("beat_id"), input.get("beat_index"))
            t_beat = c_beats[b_idx]
            if not isinstance(t_beat.anchor, ChoiceAnchor) or t_beat.anchor.mode != "branch":
                raise ToolError(f"Beat '{t_beat.id}' is not a branch choice beat.")
            opt_lbl = str(input.get("label") or upserted.name or branch_id).strip()
            opts = list(t_beat.anchor.branch_options)
            ex_i = next((i for i, o in enumerate(opts) if o.branch_id == branch_id), None)
            if ex_i is not None:
                opts[ex_i] = replace(opts[ex_i], label=opt_lbl)
            else:
                opts.append(BranchOption(id=_uid(), label=opt_lbl, branch_id=branch_id))
            c_beats[b_idx] = replace(t_beat, anchor=replace(t_beat.anchor, branch_options=tuple(opts)))
            scenes[c_idx] = replace(cut, beats=tuple(c_beats))
            primary_beat_id = t_beat.id
            cut_idx_receipt = c_idx
            cut_id_receipt = cut.id
            owned_prefixes = (*owned_prefixes, f"scenes.{c_idx}.beats.{b_idx}.")
        desc = f"upserted branch '{branch_id}'"

    elif op == "delete_branch":
        if not branch_id or branch_id not in branches:
            raise ToolError(f"Branch '{branch_id}' not found in event '{existing.id}'.")
        del branches[branch_id]
        # Report any choice beats still referencing this branch so the model can update them
        referencing: list[str] = []
        for s_i, cut in enumerate(scenes):
            for b in cut.beats:
                if isinstance(b.anchor, ChoiceAnchor):
                    if any(o.branch_id == branch_id for o in b.anchor.branch_options) or b.anchor.if_true_branch_id == branch_id or b.anchor.if_false_branch_id == branch_id:
                        referencing.append(f"Scene {s_i} beat '{b.id}'")
        desc = f"deleted branch '{branch_id}'"
        if referencing:
            desc += f" (still referenced by {', '.join(referencing)})"
        branch_id = None
        cut_idx_receipt = 0
        owned_prefixes = ()

    elif op == "split_scene":
        c_idx, cut = _locate_scene_cut_in_list(scenes, input.get("cut_id"), input.get("cut_index"))
        cut_beats = list(cut.beats)
        b_idx = _locate_beat_index(cut_beats, input.get("beat_id"), input.get("beat_index"))
        first_half = tuple(cut_beats[: b_idx + 1])
        second_half = tuple(cut_beats[b_idx + 1 :])
        new_map_ref = _resolve_map_ref_fields(
            input.get("scene_map_kind"),
            input.get("scene_map_id"),
            None,
            cut.map_ref,
            document,
            pack,
        )
        new_cut_name = str(input.get("scene_name") or f"{cut.name} (part 2)").strip()
        if new_map_ref.kind != cut.map_ref.kind or new_map_ref.target_id != cut.map_ref.target_id:
            second_cut = replace(_new_scene_cut(new_cut_name, new_map_ref, document, context), beats=second_half)
        else:
            second_cut = replace(
                cut,
                id=_uid(),
                name=new_cut_name,
                beats=second_half,
                actors=tuple(replace(a, id=_uid()) for a in cut.actors),
            )
        scenes[c_idx] = replace(cut, beats=first_half)
        scenes.insert(c_idx + 1, second_cut)
        cut_idx_receipt = c_idx + 1
        cut_id_receipt = second_cut.id
        primary_beat_id = second_half[0].id if second_half else (first_half[-1].id if first_half else None)
        desc = f"split scene after beat '{cut_beats[b_idx].id}' into '{second_cut.name}' ({len(second_half)} beats moved)"
        owned_prefixes = (f"scenes.{c_idx}.", f"scenes.{c_idx + 1}.")

    elif branch_id:
        if branch_id not in branches:
            raise ToolError(f"Branch '{branch_id}' not found in event '{existing.id}'.")

        def run_on_beats(b_list: list[Beat]):
            if quick_option_id:
                nb, p_bid, p_sub, d = _apply_quick_option_script_op(b_list, op, input, quick_option_id, sub_beat_id)
                return nb, (p_bid, p_sub, d)
            nb, p_bid, d = _apply_script_op_to_beats(
                b_list, op, input, target_beat_id=input.get("beat_id"), target_beat_index=input.get("beat_index")
            )
            return nb, (p_bid, None, d)

        patched_br, rel_cut_idx, (primary_beat_id, primary_sub_id, desc) = _update_branch_beat_container(
            branches[branch_id],
            cut_id=input.get("cut_id"),
            cut_index=input.get("cut_index"),
            beat_id=input.get("beat_id"),
            fn=run_on_beats,
        )
        branches[branch_id] = patched_br
        cut_idx_receipt = rel_cut_idx
        desc += f" in branch '{branch_id}'"
        owned_prefixes = (f"branches.{branch_id}.",) if op != "delete_beats" else ()

    else:
        c_idx, cut = _locate_scene_cut_in_list(scenes, input.get("cut_id"), input.get("cut_index"))
        if quick_option_id:
            new_beats, primary_beat_id, primary_sub_id, desc = _apply_quick_option_script_op(
                list(cut.beats), op, input, quick_option_id, sub_beat_id
            )
        else:
            new_beats, primary_beat_id, desc = _apply_script_op_to_beats(
                list(cut.beats), op, input, target_beat_id=input.get("beat_id"), target_beat_index=input.get("beat_index")
            )
        scenes[c_idx] = replace(cut, beats=tuple(new_beats))
        cut_idx_receipt = c_idx
        cut_id_receipt = cut.id
        if op == "delete_beats":
            owned_prefixes = ()
        elif primary_beat_id is not None:
            touched = next((i for i, b in enumerate(new_beats) if b.id == primary_beat_id), None)
            if op in ("append_beats", "insert_beats") and touched is not None:
                n_ins = len(input.get("beats") or ())
                owned_prefixes = tuple(f"scenes.{c_idx}.beats.{i}." for i in range(touched, touched + n_ins))
            elif touched is not None:
                owned_prefixes = (f"scenes.{c_idx}.beats.{touched}.",)
        else:
            owned_prefixes = (f"scenes.{c_idx}.",)

    updated_ev = replace(existing, scenes=tuple(scenes), branches=branches, status=existing.status)
    _, notes_msgs, level = _validate_and_commit(
        document,
        updated_ev,
        index=idx,
        owned_exact=frozenset(),
        owned_prefixes=owned_prefixes,
    )
    detail = f"{_hearts_label(updated_ev)} event · {updated_ev.name} · {desc}"
    receipt = _story_receipt(
        updated_ev,
        detail,
        step=3,
        cut_index=cut_idx_receipt,
        cut_id=cut_id_receipt,
        branch_id=branch_id,
        beat_id=primary_beat_id,
        quick_option_id=quick_option_id if primary_sub_id else None,
        sub_beat_id=primary_sub_id,
    )
    msg = f"Done. {detail} (anchor: {receipt['anchor']}, readiness: {level})."
    if notes_msgs:
        msg += " Notes: " + " ".join(notes_msgs)
    return ToolOutcome(document, receipt, msg)


# ---------------------------------------------------------------------------
# Tool 6: direct_event_beat
# ---------------------------------------------------------------------------

def _parse_action_cue(raw: dict[str, Any], *, fallback_id: str | None = None, blocking_walk: bool = False) -> Cue:
    if not isinstance(raw, dict):
        raise ToolError("Each cue must be an object with 'kind'.")
    kind = raw.get("kind")
    cid = str(raw.get("id") or fallback_id or _uid())
    extra = _kv_dict(raw.get("extra"), _CUE_EXTRA_KEYS, "cue.extra")

    if kind == "sprite":
        mode = raw.get("mode") or "pose"
        if mode not in _SPRITE_MODES:
            raise ToolError("Choose sprite mode from " + ", ".join(_SPRITE_MODES) + ".")
        anim_mode = raw.get("label") or "loop"
        if anim_mode not in ANIM_MODES:
            raise ToolError("Choose sprite anim_mode (in label) from " + ", ".join(ANIM_MODES) + ".")
        frame = raw["amount"] if raw.get("amount") is not None else 0
        end_frame = raw["amount"] if (mode == "stop" and raw.get("amount") is not None) else -1
        frame_ms = raw["duration_ms"] if raw.get("duration_ms") is not None else 180
        if type(frame_ms) is not int or not 16 <= frame_ms <= 60000:
            raise ToolError("Sprite frame_ms (duration_ms) must be 16..60000.")
        auto_stop = _parse_bool_str(extra["auto_stop_before_move"], "auto_stop_before_move") if "auto_stop_before_move" in extra else True
        return SpriteAction(
            id=cid,
            mode=mode,
            actor=_norm_actor(raw.get("actor")),
            frame=int(frame),
            clip_id=raw.get("target_id"),
            inline_steps=_parse_frame_steps(raw.get("steps")),
            frame_ms=frame_ms,
            anim_mode=cast(AnimMode, anim_mode),
            flip=bool(raw.get("flag", False)),
            end_frame=int(end_frame),
            auto_stop_before_move=auto_stop,
        )

    if kind == "motion":
        mode = raw.get("mode") or "face"
        if mode not in _MOTION_MODES:
            raise ToolError("Choose motion mode from " + ", ".join(_MOTION_MODES) + ".")
        is_offset = mode in ("position_offset", "draw_offset")
        dx_px = int(round(raw["x"])) if (is_offset and raw.get("x") is not None) else 0
        dy_px = int(round(raw["y"])) if (is_offset and raw.get("y") is not None) else 0
        tx = int(round(raw["x"])) if (not is_offset and raw.get("x") is not None) else 0
        ty = int(round(raw["y"])) if (not is_offset and raw.get("y") is not None) else 0
        smooth_steps = int(raw["amount"]) if (is_offset and raw.get("amount") is not None) else 1
        speed = int(raw["amount"]) if (mode == "set_speed" and raw.get("amount") is not None) else 2
        step_ms = int(raw["duration_ms"]) if raw.get("duration_ms") is not None else 50
        if not 1 <= smooth_steps <= 120:
            raise ToolError("smooth_steps (amount) must be 1..120.")
        if not 16 <= step_ms <= 10000:
            raise ToolError("step_ms (duration_ms) must be 16..10000.")
        if not (-1024 <= dx_px <= 1024 and -1024 <= dy_px <= 1024):
            raise ToolError("dx_px/dy_px must be -1024..1024.")
        return ActorMotion(
            id=cid,
            mode=mode,
            actor=_norm_actor(raw.get("actor")),
            facing=_parse_facing(raw.get("facing"), default=None),
            x=tx,
            y=ty,
            offstage=bool(raw.get("flag", False)),
            dx_px=dx_px,
            dy_px=dy_px,
            smooth_steps=smooth_steps,
            step_ms=step_ms,
            wait_next_tile=_parse_bool_str(extra["wait_next_tile"], "wait_next_tile") if "wait_next_tile" in extra else True,
            speed=speed,
            continue_immediately=_parse_bool_str(extra["continue_immediately"], "continue_immediately") if "continue_immediately" in extra else True,
        )

    if kind == "walk":
        speed = raw.get("amount")
        if speed is not None and (type(speed) is not int or not 1 <= speed <= 10):
            raise ToolError("Walk speed (amount) must be 1..10.")
        return WalkAction(
            id=cid,
            blocking=blocking_walk,
            actor=_norm_actor(raw.get("actor")),
            waypoints=_parse_waypoints(raw.get("waypoints")),
            final_facing=_parse_facing(raw.get("facing"), default=None),
            speed=speed,
            loop=False if blocking_walk else bool(raw.get("flag", False)),
            ignore_movement_anim=_parse_bool_str(extra["ignore_movement_anim"], "ignore_movement_anim") if "ignore_movement_anim" in extra else False,
        )

    if kind == "actor_fx":
        effect = raw.get("mode") or "emote"
        if effect not in _ACTOR_FX_EFFECTS:
            raise ToolError("Choose actor_fx mode from " + ", ".join(_ACTOR_FX_EFFECTS) + ".")
        emote_id = _parse_emote(raw.get("label") if raw.get("label") is not None else raw.get("amount")) if effect == "emote" else 20
        text = _curly(str(raw.get("label") or "").strip()) if effect == "text_above_head" else ""
        default_actor = "farmer" if effect in ("jitter_start", "jitter_stop", "eyes", "farmer_eat") else "$npc"
        return ActorFx(
            id=cid,
            effect=effect,
            actor=_norm_actor(raw.get("actor"), default=default_actor),
            emote_id=emote_id,
            velocity=_parse_float_str(extra["velocity"], "velocity") if "velocity" in extra else 8.0,
            duration_ms=int(raw["duration_ms"]) if raw.get("duration_ms") is not None else 1000,
            eye_state=int(raw["amount"]) if raw.get("amount") is not None else 1,
            blink_timer_ms=_parse_int_str(extra["blink_timer_ms"], "blink_timer_ms") if "blink_timer_ms" in extra else -2000,
            no_sound=bool(raw.get("flag", False)),
            text=text,
            item_id=str(raw.get("target_id") or "").strip(),
        )

    if kind == "outfit":
        return OutfitAction(
            id=cid,
            actor=_norm_actor(raw.get("actor")),
            outfit_id=raw.get("target_id"),
            apply_sprite=_parse_bool_str(extra["apply_sprite"], "apply_sprite") if "apply_sprite" in extra else True,
            apply_portrait=_parse_bool_str(extra["apply_portrait"], "apply_portrait") if "apply_portrait" in extra else True,
            raw_suffix=extra.get("raw_suffix", ""),
        )

    if kind == "prop":
        mode = raw.get("mode") or "fx_preset"
        if mode not in _PROP_MODES:
            raise ToolError("Choose prop mode from " + ", ".join(_PROP_MODES) + ".")
        preset = (raw.get("label") if mode == "fx_preset" else None) or "floating_heart"
        if preset not in PROP_PRESETS:
            raise ToolError("Choose prop preset from " + ", ".join(PROP_PRESETS) + ".")
        depth_raw = extra.get("depth_mode") or (raw.get("label") if mode != "fx_preset" else None) or "y_sort"
        if depth_raw not in DEPTH_LAYERS:
            raise ToolError("Choose depth_mode from " + ", ".join(DEPTH_LAYERS) + ".")
        motion = (
            (_parse_float_str(extra["motion_x"], "motion_x"), _parse_float_str(extra["motion_y"], "motion_y"))
            if "motion_x" in extra or "motion_y" in extra
            else None
        )
        accel = (
            (_parse_float_str(extra["accel_x"], "accel_x"), _parse_float_str(extra["accel_y"], "accel_y"))
            if "accel_x" in extra or "accel_y" in extra
            else None
        )
        return PropAction(
            id=cid,
            mode=mode,
            instance_id=extra.get("instance_id", ""),
            prop_asset_id=raw.get("target_id") if mode == "spawn_prop" else None,
            item_id=raw.get("target_id") if mode == "spawn_item" else None,
            big_craftable_id=extra.get("big_craftable_id") if mode == "spawn_item" else None,
            temp_actor_id=raw.get("target_id") if mode == "spawn_temp_actor" else None,
            instance_name=extra.get("instance_name", ""),
            clear_all=bool(raw.get("flag", False)) if mode == "remove_prop" else False,
            preset=preset,
            x=float(raw["x"]) if raw.get("x") is not None else None,
            y=float(raw["y"]) if raw.get("y") is not None else None,
            actor=_norm_actor(raw["actor"]) if raw.get("actor") is not None else None,
            facing=_parse_facing(raw.get("facing"), default=2) or 2,
            depth_mode=cast(DepthLayer, depth_raw),
            flip=bool(raw.get("flag", False)) if mode != "remove_prop" else False,
            color_hex=raw.get("color_hex"),
            motion=motion,
            acceleration=accel,
            intensity=_parse_float_str(extra["intensity"], "intensity") if "intensity" in extra else 1.0,
            light_radius=int(raw["amount"]) if raw.get("amount") is not None else 4,
            preset_row=_parse_int_str(extra["preset_row"], "preset_row") if "preset_row" in extra else 0,
            preset_frames=_parse_int_str(extra["preset_frames"], "preset_frames") if "preset_frames" in extra else 4,
            preset_frame_ms=_parse_int_str(extra["preset_frame_ms"], "preset_frame_ms") if "preset_frame_ms" in extra else 150,
        )

    if kind == "camera":
        mode = raw.get("mode") or "snap_actor"
        if mode not in _CAMERA_MODES:
            raise ToolError("Choose camera mode from " + ", ".join(_CAMERA_MODES) + ".")
        dur = raw["duration_ms"] if raw.get("duration_ms") is not None else 3000
        if type(dur) is not int or not 1 <= dur <= 60000:
            raise ToolError("Camera duration_ms must be 1..60000.")
        pv = (
            (_parse_int_str(extra["pan_vx"], "pan_vx"), _parse_int_str(extra["pan_vy"], "pan_vy"))
            if "pan_vx" in extra and "pan_vy" in extra
            else None
        )
        return CameraAction(
            id=cid,
            mode=mode,
            x=float(raw["x"]) if raw.get("x") is not None else 0.0,
            y=float(raw["y"]) if raw.get("y") is not None else 0.0,
            actor=_norm_actor(raw["actor"]) if raw.get("actor") is not None else None,
            clamp=_parse_bool_str(extra["clamp"], "clamp") if "clamp" in extra else True,
            duration_ms=dur,
            wait_until_done=bool(raw.get("flag", False)),
            pan_velocity=pv,
        )

    if kind == "mood_audio":
        mode = raw.get("mode") or "play_sound"
        if mode not in _MOOD_AUDIO_MODES:
            raise ToolError("Choose mood_audio mode from " + ", ".join(_MOOD_AUDIO_MODES) + ".")
        lmode = raw.get("label") or "custom"
        if lmode not in LIGHTING_MODES:
            raise ToolError("Choose lighting_mode (in label) from " + ", ".join(LIGHTING_MODES) + ".")
        pulse_colors = tuple(str(c).strip() for c in (raw.get("commands") or ()) if str(c).strip())
        if mode == "color_pulse" and not pulse_colors:
            raise ToolError("color_pulse requires hex colors in commands.")
        interval = raw["duration_ms"] if raw.get("duration_ms") is not None else 1760
        if type(interval) is not int or not 16 <= interval <= 60000:
            raise ToolError("pulse_interval_ms (duration_ms) must be 16..60000.")
        argb = _parse_int_triple(extra["ambient_rgb"], "ambient_rgb") if "ambient_rgb" in extra and extra["ambient_rgb"] else None
        return MoodAudioAction(
            id=cid,
            mode=mode,
            lighting_mode=lmode,
            tint_hex=str(raw.get("color_hex") or "#FFFFFF").strip(),
            darkness=_parse_float_str(extra["darkness"], "darkness") if "darkness" in extra else 0.0,
            ambient_rgb=argb,
            hold=bool(raw.get("flag", False)),
            speed=_parse_float_str(extra["speed_float"], "speed_float") if "speed_float" in extra else 0.007,
            track_or_cue=str(raw.get("target_id") or "").strip(),
            pulse_colors=pulse_colors,
            pulse_interval_ms=interval,
        )

    if kind == "tile":
        mode = raw.get("mode") or "do_action"
        if mode not in _TILE_MODES:
            raise ToolError("Choose tile mode from " + ", ".join(_TILE_MODES) + ".")
        layer = raw.get("label") or "Buildings"
        if layer not in TILE_LAYERS:
            raise ToolError("Choose tile layer (in label) from " + ", ".join(TILE_LAYERS) + ".")
        if raw.get("x") is None or raw.get("y") is None:
            raise ToolError("Tile action needs x and y coordinates.")
        return TileAction(
            id=cid,
            mode=mode,
            layer=layer,
            x=int(round(raw["x"])),
            y=int(round(raw["y"])),
            tile_index=int(raw["amount"]) if raw.get("amount") is not None else 0,
            width=_parse_int_str(extra["width"], "width") if "width" in extra else 1,
            height=_parse_int_str(extra["height"], "height") if "height" in extra else 1,
        )

    if kind == "effect":
        mode = raw.get("mode") or "friendship"
        if mode not in _EFFECT_MODES:
            raise ToolError("Choose effect mode from " + ", ".join(_EFFECT_MODES) + ".")
        return StoryEffect(
            id=cid,
            mode=mode,
            actor=_norm_actor(raw.get("actor")),
            amount=int(raw["amount"]) if raw.get("amount") is not None else 25,
            target_id=str(raw.get("target_id") or "").strip(),
            count=_parse_int_str(extra["count"], "count") if "count" in extra else 1,
            quality=_parse_int_str(extra["quality"], "quality") if "quality" in extra else 0,
            days=_parse_int_str(extra["days"], "days") if "days" in extra else 4,
        )

    if kind == "raw":
        cmds = raw.get("commands")
        if not isinstance(cmds, list) or not cmds or not all(isinstance(c, str) for c in cmds):
            raise ToolError("raw cue requires a nonempty list of strings in commands.")
        return RawCommand(
            id=cid,
            blocking=False,
            commands=tuple(c.strip() for c in cmds if c.strip()),
            note=extra.get("note", ""),
        )

    raise ToolError(f"Unsupported cue kind '{kind}'.")


def _apply_direct_op_to_beats(
    beats: list[Beat],
    op: str,
    input: dict[str, Any],
    *,
    target_beat_id: str | None,
    target_beat_index: int | None,
) -> tuple[list[Beat], str | None, str | None, list[Cue], str]:
    """Return ``(new_beats, primary_beat_id, primary_cue_id, added_or_updated_cues, desc)``."""
    updated = list(beats)

    if op == "add_cues":
        b_idx = _locate_beat_index(updated, target_beat_id, target_beat_index)
        target = updated[b_idx]
        raw_cues = input.get("cues")
        if not isinstance(raw_cues, list) or not raw_cues:
            raise ToolError("add_cues requires a nonempty cues list.")
        new_cues = [_parse_action_cue(c) for c in raw_cues]
        updated[b_idx] = replace(target, cues=target.cues + tuple(new_cues))
        return updated, target.id, new_cues[0].id, new_cues, f"added {len(new_cues)} cue{'' if len(new_cues) == 1 else 's'} on beat {target.id}"

    if op == "update_cue":
        b_idx = _locate_beat_index(updated, target_beat_id, target_beat_index)
        target = updated[b_idx]
        raw_cues = input.get("cues")
        if not isinstance(raw_cues, list) or len(raw_cues) != 1:
            raise ToolError("update_cue requires cues with exactly 1 updated cue object.")
        cue_id = str(input.get("cue_id") or raw_cues[0].get("id") or "").strip()
        if not cue_id:
            raise ToolError("update_cue requires cue_id.")
        c_idx = next((i for i, c in enumerate(target.cues) if c.id == cue_id), None)
        if c_idx is None:
            raise ToolError(f"Cue '{cue_id}' not found on beat '{target.id}'.")
        replaced_cue = _parse_action_cue(raw_cues[0], fallback_id=cue_id)
        new_cues = list(target.cues)
        new_cues[c_idx] = replaced_cue
        updated[b_idx] = replace(target, cues=tuple(new_cues))
        return updated, target.id, replaced_cue.id, [replaced_cue], f"updated cue {replaced_cue.id} on beat {target.id}"

    if op == "remove_cues":
        b_idx = _locate_beat_index(updated, target_beat_id, target_beat_index)
        target = updated[b_idx]
        rm_ids = {str(cid).strip() for cid in (input.get("cue_ids") or ()) if str(cid).strip()}
        if input.get("cue_id"):
            rm_ids.add(str(input["cue_id"]).strip())
        rm_indices: set[int] = set()
        for ci in (input.get("cue_indices") or ()):
            if type(ci) is not int or not 0 <= ci < len(target.cues):
                raise ToolError(f"cue_index {ci} out of range on beat '{target.id}'.")
            rm_indices.add(ci)
        if not rm_ids and not rm_indices:
            raise ToolError("remove_cues requires cue_id, cue_ids, or cue_indices.")
        kept = tuple(c for i, c in enumerate(target.cues) if i not in rm_indices and c.id not in rm_ids)
        removed = len(target.cues) - len(kept)
        if removed == 0:
            raise ToolError(f"No matching cues found on beat '{target.id}'.")
        updated[b_idx] = replace(target, cues=kept)
        return updated, target.id, None, [], f"removed {removed} cue{'' if removed == 1 else 's'} on beat {target.id}"

    if op == "insert_action_beat":
        raw_cues = input.get("cues")
        if not isinstance(raw_cues, list) or not raw_cues:
            raise ToolError("insert_action_beat requires a nonempty cues list.")
        parsed = [_parse_action_cue(c) for c in raw_cues]
        new_beat = Beat(id=_uid(), label=str(input.get("label") or "").strip(), cues=tuple(parsed), anchor=None)
        pos_mode = input.get("insert_position") or "after"
        if target_beat_id is not None and str(target_beat_id).strip():
            a_idx = _locate_beat_index(updated, target_beat_id, None)
            insert_at = a_idx if pos_mode == "before" else a_idx + 1
        elif target_beat_index is not None:
            if type(target_beat_index) is not int or not 0 <= target_beat_index <= len(updated):
                raise ToolError(f"beat_index must be 0..{len(updated)}.")
            insert_at = target_beat_index
        else:
            insert_at = len(updated)
        updated.insert(insert_at, new_beat)
        return updated, new_beat.id, parsed[0].id, parsed, f"inserted action beat {new_beat.id} ({len(parsed)} cues)"

    if op == "set_blocking_walk":
        raw_cues = input.get("cues")
        if not isinstance(raw_cues, list) or len(raw_cues) != 1 or raw_cues[0].get("kind") != "walk":
            raise ToolError("set_blocking_walk requires cues with exactly 1 walk cue object (kind='walk').")
        walk = cast(WalkAction, _parse_action_cue(raw_cues[0], blocking_walk=True))
        if target_beat_id is not None or target_beat_index is not None:
            b_idx = _locate_beat_index(updated, target_beat_id, target_beat_index)
            target = updated[b_idx]
            updated[b_idx] = replace(target, anchor=walk)
            return updated, target.id, walk.id, [walk], f"set blocking walk on beat {target.id}"
        new_beat = Beat(id=_uid(), label=str(input.get("label") or "").strip(), cues=(), anchor=walk)
        updated.append(new_beat)
        return updated, new_beat.id, walk.id, [walk], f"appended blocking walk beat {new_beat.id}"

    raise ToolError(f"Unsupported direct op '{op}'.")


def _walkability_warnings_for_cues(
    cut: SceneCut | None,
    cues: list[Cue],
    document: dict[str, Any],
    context: ToolContext,
) -> list[str]:
    if cut is None or not cues:
        return []
    geom = _safe_geometry(cut.map_ref, document, context)
    if geom is None:
        return []
    swimming_by_actor = {a.actor_id: a.swimming for a in cut.actors}
    actor_start = {a.actor_id: (a.x, a.y) for a in cut.actors if not a.offstage}
    walks: list[tuple[str, list[tuple[int, int]], bool]] = []
    warps: list[tuple[str, int, int, bool]] = []
    for cue in cues:
        if isinstance(cue, WalkAction):
            pts = [(w.x, w.y) for w in cue.waypoints]
            if cue.actor in actor_start and len(pts) == 1:
                pts = [actor_start[cue.actor], *pts]
            walks.append((cue.actor, pts, swimming_by_actor.get(cue.actor, False)))
        elif isinstance(cue, ActorMotion) and cue.mode == "warp" and not cue.offstage:
            warps.append((cue.actor, cue.x, cue.y, swimming_by_actor.get(cue.actor, False)))
    if not walks and not warps:
        return []
    return validate_coordinates(geom, walks=walks, warps=warps)


def direct_event_beat(document: dict[str, Any], input: dict[str, Any], context: ToolContext) -> ToolOutcome:
    op = input.get("op")
    if op not in _DIRECT_OPS:
        raise ToolError("Choose op from " + ", ".join(_DIRECT_OPS) + ".")

    idx, existing = _resolve_event(document, event_id=input.get("event_id"), hearts=input.get("hearts"))
    scenes = list(existing.scenes)
    branches = dict(existing.branches)

    branch_id = str(input["branch_id"]).strip() if input.get("branch_id") else None
    quick_option_id = str(input["quick_option_id"]).strip() if input.get("quick_option_id") else None
    sub_beat_id = str(input["sub_beat_id"]).strip() if input.get("sub_beat_id") else None

    def run_on_beats(b_list: list[Beat]):
        if quick_option_id:
            updated = list(b_list)
            b_idx = _locate_beat_index(updated, input.get("beat_id"), input.get("beat_index"))
            parent = updated[b_idx]
            if not isinstance(parent.anchor, ChoiceAnchor) or parent.anchor.mode != "quick_reply":
                raise ToolError(f"Beat '{parent.id}' is not a quick_reply choice beat.")
            opts = list(parent.anchor.quick_options)
            o_idx = next((i for i, o in enumerate(opts) if o.id == quick_option_id), None)
            if o_idx is None:
                raise ToolError(f"Quick-reply option '{quick_option_id}' not found on beat '{parent.id}'.")
            opt = opts[o_idx]
            new_subs, p_sub, p_cue, touched_cues, desc = _apply_direct_op_to_beats(
                list(opt.beats), op, input, target_beat_id=sub_beat_id, target_beat_index=None
            )
            opts[o_idx] = replace(opt, beats=tuple(new_subs))
            updated[b_idx] = replace(parent, anchor=replace(parent.anchor, quick_options=tuple(opts)))
            return updated, (parent.id, p_sub, p_cue, touched_cues, f"{desc} in quick-reply option '{opt.label}'")
        nb, p_bid, p_cue, touched_cues, desc = _apply_direct_op_to_beats(
            b_list, op, input, target_beat_id=input.get("beat_id"), target_beat_index=input.get("beat_index")
        )
        return nb, (p_bid, None, p_cue, touched_cues, desc)

    active_cut: SceneCut | None = None
    cut_idx_receipt: int | None = None
    cut_id_receipt: str | None = None

    if branch_id:
        if branch_id not in branches:
            raise ToolError(f"Branch '{branch_id}' not found in event '{existing.id}'.")
        patched_br, rel_cut_idx, (primary_beat_id, primary_sub_id, primary_cue_id, touched_cues, desc) = _update_branch_beat_container(
            branches[branch_id],
            cut_id=input.get("cut_id"),
            cut_index=input.get("cut_index"),
            beat_id=input.get("beat_id"),
            fn=run_on_beats,
        )
        branches[branch_id] = patched_br
        cut_idx_receipt = rel_cut_idx
        seg_cuts = [s for s in patched_br.segments if isinstance(s, SceneCut)]
        if rel_cut_idx is not None and rel_cut_idx < len(seg_cuts):
            active_cut = seg_cuts[rel_cut_idx]
            cut_id_receipt = active_cut.id
        elif scenes:
            active_cut = scenes[-1]
        owned_prefixes: tuple[str, ...] = (f"branches.{branch_id}.",)
        desc += f" in branch '{branch_id}'"
    else:
        c_idx, cut = _locate_scene_cut_in_list(scenes, input.get("cut_id"), input.get("cut_index"))
        new_beats, (primary_beat_id, primary_sub_id, primary_cue_id, touched_cues, desc) = run_on_beats(list(cut.beats))
        active_cut = replace(cut, beats=tuple(new_beats))
        scenes[c_idx] = active_cut
        cut_idx_receipt = c_idx
        cut_id_receipt = cut.id
        if primary_beat_id is not None:
            touched = next((i for i, b in enumerate(new_beats) if b.id == primary_beat_id), None)
            owned_prefixes = (f"scenes.{c_idx}.beats.{touched}.",) if touched is not None else (f"scenes.{c_idx}.",)
        else:
            owned_prefixes = (f"scenes.{c_idx}.",)

    updated_ev = replace(existing, scenes=tuple(scenes), branches=branches, status=existing.status)
    _, notes_msgs, level = _validate_and_commit(
        document,
        updated_ev,
        index=idx,
        owned_exact=frozenset(),
        owned_prefixes=owned_prefixes,
    )

    walk_warnings = _walkability_warnings_for_cues(active_cut, touched_cues, document, context)
    detail = f"{_hearts_label(updated_ev)} event · {updated_ev.name} · {desc}"
    # direct_event_beat ALWAYS routes receipts to Step 4!
    receipt = _story_receipt(
        updated_ev,
        detail,
        step=4,
        cut_index=cut_idx_receipt,
        cut_id=cut_id_receipt,
        branch_id=branch_id,
        beat_id=primary_beat_id,
        quick_option_id=quick_option_id if primary_sub_id else None,
        sub_beat_id=primary_sub_id,
        cue_id=primary_cue_id,
    )
    msg = f"Done. {detail} (anchor: {receipt['anchor']}, readiness: {level})."
    all_notes = [*walk_warnings, *notes_msgs]
    if all_notes:
        msg += " " + " ".join(all_notes)
    return ToolOutcome(document, receipt, msg)


# ---------------------------------------------------------------------------
# Tool 7: manage_event_asset
# ---------------------------------------------------------------------------

def _unique_token(base: str, existing: set[str], *, max_len: int) -> str:
    candidate = base[:max_len] or "asset"
    if candidate not in existing:
        return candidate
    for n in range(2, 1000):
        suffix = f"_{n}"
        trial = candidate[: max(1, max_len - len(suffix))] + suffix
        if trial not in existing:
            return trial
    raise ToolError("Too many assets share this slug; pick a distinct name or slug.")


def _asset_references_across_project(
    document: dict[str, Any],
    pack: EventAssetPack,
    kind: str,
    asset_id: str,
    slug: str = "",
) -> list[str]:
    """Return every event/clip reference to ``(kind, asset_id)`` so delete never leaves dangling refs."""
    hits: list[str] = []
    character = document.get("character") if isinstance(document.get("character"), dict) else {}
    world = document.get("world")

    if kind == "outfit":
        for clip in pack.clips:
            if clip.sheet_ref == asset_id:
                hits.append(f"clip '{clip.id}' ({clip.name})")

    tokens = {asset_id}
    if slug:
        tokens.add(slug)

    for row in character.get("events") or ():
        if not isinstance(row, dict):
            continue
        try:
            ev = parse_event(row, world=world, character=character) if is_v2_event(row) else migrate_v1_event_to_v2(row, world=world, character=character)
        except (ValueError, TypeError, KeyError):
            continue
        ev_refs = _collect_event_asset_refs(ev)
        if ev_refs.get(kind, set()) & tokens:
            hits.append(f"event '{ev.id}' ({ev.name or 'Untitled'})")
    return hits


def _clip_frames_verified_ready(
    steps: tuple[FrameStep, ...],
    target_actor: str,
    sheet_ref: str | None,
    pack: EventAssetPack,
    document: dict[str, Any],
    context: ToolContext,
) -> tuple[bool, int]:
    """Return ``(all_frames_verified, max_ready_frame)`` for an AnimationClip."""
    if not steps:
        return False, 15
    if target_actor == "farmer":
        max_frame = FARMER_MAX_FRAME
    elif sheet_ref:
        outfit = pack.get_outfit(sheet_ref)
        if outfit is None:
            raise ToolError(f"Unknown outfit sheet_ref '{sheet_ref}'.")
        outfit_max = _outfit_sprite_max_frame(outfit, context)
        if outfit_max is None:
            return False, -1
        max_frame = outfit_max
    elif target_actor == "$npc":
        max_frame, _ = _npc_sprite_frame_info(document, context)
    elif target_actor.startswith("temp:"):
        ta = pack.get_temp_actor(target_actor)
        if ta is None or ta.placeholder:
            return False, -1
        max_frame = 15
    else:
        max_frame = 15
    ok = all(0 <= s.frame <= max_frame for s in steps)
    return ok, max_frame


def manage_event_asset(document: dict[str, Any], input: dict[str, Any], context: ToolContext) -> ToolOutcome:
    action = input.get("action")
    if action not in ("create", "update", "delete"):
        raise ToolError("Choose action from create, update, or delete.")
    kind = input.get("kind")
    if kind not in ASSET_KINDS:
        raise ToolError("Choose asset kind from " + ", ".join(ASSET_KINDS) + ".")

    pack = _pack(document)
    specs = _kv_dict(input.get("specs"), _ASSET_SPEC_KEYS, "specs")
    event_id_opt = str(input["event_id"]).strip() if input.get("event_id") else None

    collection_map: dict[str, tuple[Any, ...]] = {
        "clip": pack.clips,
        "outfit": pack.outfits,
        "prop": pack.props,
        "temp_actor": pack.temp_actors,
        "cutscene_map": pack.cutscene_maps,
    }
    collection = collection_map[kind]

    if action == "delete":
        asset_id = str(input.get("asset_id") or "").strip()
        if not asset_id:
            raise ToolError("delete requires asset_id.")
        found = next((item for item in collection if item.id == asset_id), None)
        if found is None:
            raise ToolError(f"No {kind} found with asset_id '{asset_id}'.")
        refs = _asset_references_across_project(document, pack, kind, found.id, getattr(found, "slug", ""))
        if refs:
            raise ToolError(
                f"Cannot delete {kind} '{found.id}' ({found.name}) because it is still referenced by: "
                + ", ".join(refs)
                + ". Remove those references first."
            )
        remaining = tuple(item for item in collection if item.id != asset_id)
        pack_field = {"clip": "clips", "outfit": "outfits", "prop": "props", "temp_actor": "temp_actors", "cutscene_map": "cutscene_maps"}[kind]
        new_pack = replace(pack, **{pack_field: remaining})
        document["event_assets"] = serialize_event_assets(new_pack)
        detail = f"Deleted {kind} · {found.name} ({found.id})"
        receipt: dict[str, Any] = {
            "section": "story",
            "title": "Updated Event assets",
            "detail": detail,
            "asset_kind": kind,
            "asset_id": found.id,
            "asset_name": found.name,
            "placeholder": False,
            "can_generate_art": False,
        }
        return ToolOutcome(document, receipt, f"Done. {detail}.")

    if action == "update":
        asset_id = str(input.get("asset_id") or "").strip()
        if not asset_id:
            raise ToolError("update requires asset_id.")
        found_idx = next((i for i, item in enumerate(collection) if item.id == asset_id), None)
        if found_idx is None:
            raise ToolError(f"No {kind} found with asset_id '{asset_id}'.")
        cur = collection[found_idx]
        new_name = str(input["name"]).strip() if input.get("name") is not None else cur.name
        if not new_name or len(new_name) > 120:
            raise ToolError("Asset name must be 1..120 characters.")
        new_desc = str(input["placeholder_description"]).strip() if input.get("placeholder_description") is not None else cur.placeholder_description

        if kind == "clip":
            new_steps = _parse_frame_steps(input["steps"]) if input.get("steps") is not None else cur.steps
            new_actor = _norm_actor(input["target_actor"], default=cur.target_actor) if input.get("target_actor") is not None else cur.target_actor
            new_sheet = specs.get("sheet_ref", cur.sheet_ref)
            new_ms = int(input["frame_ms"]) if input.get("frame_ms") is not None else cur.frame_ms
            new_mode = input["anim_mode"] if input.get("anim_mode") is not None else cur.mode
            new_flip = _parse_bool_str(specs["flip"], "flip") if "flip" in specs else cur.flip
            verified, _ = _clip_frames_verified_ready(new_steps, new_actor, new_sheet, pack, document, context)
            if input.get("placeholder") is True:
                is_ph = True
            elif input.get("placeholder") is False or (input.get("steps") is not None and verified):
                is_ph = not verified
            else:
                is_ph = cur.placeholder
            updated_item: Any = replace(
                cur,
                name=new_name,
                target_actor=new_actor,
                sheet_ref=new_sheet or None,
                steps=new_steps,
                frame_ms=new_ms,
                mode=cast(AnimMode, new_mode),
                flip=new_flip,
                placeholder=is_ph,
                placeholder_description=new_desc,
            )
            new_pack = replace(pack, clips=tuple(updated_item if i == found_idx else x for i, x in enumerate(pack.clips)))
        elif kind == "outfit":
            # Preserves sprite_ref and portrait_ref verbatim!
            updated_item = replace(
                cur,
                name=new_name,
                actor_id=_norm_actor(input["target_actor"], default=cur.actor_id) if input.get("target_actor") is not None else cur.actor_id,
                suffix=specs.get("suffix", cur.suffix),
                placeholder_description=new_desc,
            )
            new_pack = replace(pack, outfits=tuple(updated_item if i == found_idx else x for i, x in enumerate(pack.outfits)))
        elif kind == "prop":
            # Preserves texture_ref verbatim!
            updated_item = replace(
                cur,
                name=new_name,
                frame_width=_parse_int_str(specs["frame_width"], "frame_width") if "frame_width" in specs else cur.frame_width,
                frame_height=_parse_int_str(specs["frame_height"], "frame_height") if "frame_height" in specs else cur.frame_height,
                frame_count=_parse_int_str(specs["frame_count"], "frame_count") if "frame_count" in specs else cur.frame_count,
                frame_ms=int(input["frame_ms"]) if input.get("frame_ms") is not None else cur.frame_ms,
                mode=cast(AnimMode, input["anim_mode"] if input.get("anim_mode") is not None else cur.mode),
                loops=_parse_int_str(specs["loops"], "loops") if "loops" in specs else cur.loops,
                scale=_parse_int_str(specs["scale"], "scale") if "scale" in specs else cur.scale,
                default_depth=cast(DepthLayer, specs.get("default_depth", cur.default_depth)),
                placeholder_description=new_desc,
            )
            new_pack = replace(pack, props=tuple(updated_item if i == found_idx else x for i, x in enumerate(pack.props)))
        elif kind == "temp_actor":
            # Preserves sprite_ref and portrait_ref verbatim!
            updated_item = replace(
                cur,
                name=new_name,
                display_name=specs.get("display_name", cur.display_name),
                actor_subtype=cast(TempActorSubtype, specs.get("actor_subtype", cur.actor_subtype)),
                frame_width=_parse_int_str(specs["frame_width"], "frame_width") if "frame_width" in specs else cur.frame_width,
                frame_height=_parse_int_str(specs["frame_height"], "frame_height") if "frame_height" in specs else cur.frame_height,
                is_breather=_parse_bool_str(specs["is_breather"], "is_breather") if "is_breather" in specs else cur.is_breather,
                placeholder_description=new_desc,
            )
            new_pack = replace(pack, temp_actors=tuple(updated_item if i == found_idx else x for i, x in enumerate(pack.temp_actors)))
        else:
            # Preserves tmx_ref and custom_tilesheets verbatim!
            updated_item = replace(
                cur,
                name=new_name,
                is_outdoors=_parse_bool_str(specs["is_outdoors"], "is_outdoors") if "is_outdoors" in specs else cur.is_outdoors,
                width=_parse_int_str(specs["width"], "width") if "width" in specs else cur.width,
                height=_parse_int_str(specs["height"], "height") if "height" in specs else cur.height,
                seed_vanilla_map=specs.get("seed_vanilla_map", cur.seed_vanilla_map),
                placeholder_description=new_desc,
            )
            new_pack = replace(pack, cutscene_maps=tuple(updated_item if i == found_idx else x for i, x in enumerate(pack.cutscene_maps)))

        serialized_pack = serialize_event_assets(new_pack)
        issues = event_assets_structure_issues(serialized_pack)
        if issues:
            raise ToolError("; ".join(item["message"] for item in issues))
        document["event_assets"] = serialized_pack
        anchor = build_asset_anchor("asset", kind, updated_item.id, event_id=event_id_opt)
        detail = f"Updated {kind} · {updated_item.name} ({updated_item.id})"
        receipt = {
            "section": "story",
            "title": "Updated Event assets",
            "detail": detail,
            "asset_kind": kind,
            "asset_id": updated_item.id,
            "asset_name": updated_item.name,
            "placeholder": updated_item.placeholder,
            "placeholder_description": updated_item.placeholder_description,
            "can_generate_art": kind in ("outfit", "prop", "temp_actor"),
            "anchor": anchor,
        }
        if event_id_opt:
            receipt["event_id"] = event_id_opt
        return ToolOutcome(document, receipt, f"Done. {detail} (placeholder={updated_item.placeholder}, anchor: {anchor}).")

    # action == "create"
    raw_name = input.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip() or len(raw_name.strip()) > 120:
        raise ToolError("Give asset name as nonempty text up to 120 characters.")
    name = raw_name.strip()
    reuse_existing = True if input.get("reuse_existing") is None else bool(input["reuse_existing"])

    explicit_id = str(input["asset_id"]).strip() if input.get("asset_id") and str(input["asset_id"]).strip() else None
    requested_slug = specs.get("slug") or None
    requested_suffix = specs.get("suffix") or None

    if reuse_existing:
        for item in collection:
            if explicit_id and item.id == explicit_id:
                return ToolOutcome(document, None, f"Reusing existing {kind} '{item.name}' (id: {item.id}, placeholder={item.placeholder}).")
            if requested_slug and getattr(item, "slug", None) == requested_slug:
                return ToolOutcome(document, None, f"Reusing existing {kind} '{item.name}' (id: {item.id}, placeholder={item.placeholder}).")
            if requested_suffix and getattr(item, "suffix", None) == requested_suffix:
                return ToolOutcome(document, None, f"Reusing existing {kind} '{item.name}' (id: {item.id}, placeholder={item.placeholder}).")
            if item.name.strip().casefold() == name.casefold():
                return ToolOutcome(document, None, f"Reusing existing {kind} '{item.name}' (id: {item.id}, placeholder={item.placeholder}).")

    existing_ids = {item.id for item in collection}
    if explicit_id:
        if explicit_id in existing_ids:
            raise ToolError(f"A {kind} with asset_id '{explicit_id}' already exists.")
        asset_id = explicit_id
    else:
        asset_id = _unique_token(f"{kind}_{_slugify(name, max_len=48, fallback=kind)}", existing_ids, max_len=80)

    raw_desc = str(input.get("placeholder_description") or "").strip()

    if kind == "clip":
        steps = _parse_frame_steps(input.get("steps"))
        target_actor = _norm_actor(input.get("target_actor"))
        sheet_ref = specs.get("sheet_ref") or None
        frame_ms = input.get("frame_ms") if input.get("frame_ms") is not None else 180
        if type(frame_ms) is not int or not 16 <= frame_ms <= 60000:
            raise ToolError("Clip frame_ms must be 16..60000.")
        anim_mode = input.get("anim_mode") or "loop"
        if anim_mode not in ANIM_MODES:
            raise ToolError("Choose anim_mode from " + ", ".join(ANIM_MODES) + ".")
        verified, max_frame = _clip_frames_verified_ready(steps, target_actor, sheet_ref, pack, document, context)
        is_placeholder = True if (input.get("placeholder") is True or not verified) else False
        if is_placeholder and not raw_desc:
            raise ToolError(
                f"Clip frames need painting (verified existing range for {target_actor}: 0..{max_frame}). "
                "Provide placeholder_description explaining what the creator should paint, or use verified existing frames."
            )
        created: Any = AnimationClip(
            id=asset_id,
            name=name,
            target_actor=target_actor,
            sheet_ref=sheet_ref,
            steps=steps,
            frame_ms=frame_ms,
            mode=cast(AnimMode, anim_mode),
            flip=_parse_bool_str(specs["flip"], "flip") if "flip" in specs else False,
            placeholder=is_placeholder,
            placeholder_description=raw_desc,
        )
        new_pack = replace(pack, clips=(*pack.clips, created))
    else:
        if not raw_desc or len(raw_desc) > 1000:
            raise ToolError("Provide placeholder_description (1..1000 characters) explaining what the creator should paint or build.")
        if kind == "outfit":
            actor_id = _norm_actor(input.get("target_actor"))
            existing_suffixes = {o.suffix for o in pack.outfits if o.actor_id == actor_id}
            raw_suf = requested_suffix or _slugify(name, max_len=36, fallback="outfit")
            if not _OUTFIT_SUFFIX.fullmatch(raw_suf):
                raise ToolError("Outfit suffix must use 1-40 ASCII letters, digits, or underscores.")
            suffix = _unique_token(raw_suf, existing_suffixes, max_len=40)
            created = EventOutfit(
                id=asset_id,
                name=name,
                actor_id=actor_id,
                suffix=suffix,
                placeholder=True,
                placeholder_description=raw_desc,
            )
            new_pack = replace(pack, outfits=(*pack.outfits, created))
        elif kind == "prop":
            existing_slugs = {p.slug for p in pack.props}
            raw_slug = requested_slug or _slugify(name, max_len=56, fallback="prop")
            if not _SAFE_SLUG.fullmatch(raw_slug):
                raise ToolError("Prop slug must use 1-64 ASCII letters, digits, or underscores.")
            slug = _unique_token(raw_slug, existing_slugs, max_len=64)
            created = PropAsset(
                id=asset_id,
                slug=slug,
                name=name,
                frame_width=_parse_int_str(specs["frame_width"], "frame_width") if "frame_width" in specs else 16,
                frame_height=_parse_int_str(specs["frame_height"], "frame_height") if "frame_height" in specs else 16,
                frame_count=_parse_int_str(specs["frame_count"], "frame_count") if "frame_count" in specs else 1,
                frame_ms=int(input["frame_ms"]) if input.get("frame_ms") is not None else 150,
                mode=cast(AnimMode, input.get("anim_mode") or "loop"),
                loops=_parse_int_str(specs["loops"], "loops") if "loops" in specs else 999,
                scale=_parse_int_str(specs["scale"], "scale") if "scale" in specs else 1,
                default_depth=cast(DepthLayer, specs.get("default_depth", "y_sort")),
                placeholder=True,
                placeholder_description=raw_desc,
            )
            new_pack = replace(pack, props=(*pack.props, created))
        elif kind == "temp_actor":
            existing_slugs = {t.slug for t in pack.temp_actors}
            raw_slug = requested_slug or _slugify(name, max_len=56, fallback="actor")
            if not _SAFE_SLUG.fullmatch(raw_slug):
                raise ToolError("Temp actor slug must use 1-64 ASCII letters, digits, or underscores.")
            slug = _unique_token(raw_slug, existing_slugs, max_len=64)
            subtype = specs.get("actor_subtype", "character")
            if subtype not in TEMP_ACTOR_SUBTYPES:
                raise ToolError("Choose actor_subtype from " + ", ".join(TEMP_ACTOR_SUBTYPES) + ".")
            created = TempActorSheet(
                id=asset_id,
                slug=slug,
                name=name,
                display_name=specs.get("display_name") or name,
                actor_subtype=cast(TempActorSubtype, subtype),
                frame_width=_parse_int_str(specs["frame_width"], "frame_width") if "frame_width" in specs else 16,
                frame_height=_parse_int_str(specs["frame_height"], "frame_height") if "frame_height" in specs else 32,
                is_breather=_parse_bool_str(specs["is_breather"], "is_breather") if "is_breather" in specs else False,
                placeholder=True,
                placeholder_description=raw_desc,
            )
            new_pack = replace(pack, temp_actors=(*pack.temp_actors, created))
        else:
            existing_slugs = {m.slug for m in pack.cutscene_maps}
            raw_slug = requested_slug or _slugify(name, max_len=56, fallback="set")
            if not _SAFE_SLUG.fullmatch(raw_slug):
                raise ToolError("Cutscene map slug must use 1-64 ASCII letters, digits, or underscores.")
            slug = _unique_token(raw_slug, existing_slugs, max_len=64)
            source_kind = specs.get("source_kind", "tile_builder")
            if source_kind not in CUTSCENE_MAP_SOURCES:
                raise ToolError("Choose source_kind from " + ", ".join(CUTSCENE_MAP_SOURCES) + ".")
            created = CutsceneMap(
                id=asset_id,
                slug=slug,
                name=name,
                source_kind=cast(CutsceneMapSource, source_kind),
                is_outdoors=_parse_bool_str(specs["is_outdoors"], "is_outdoors") if "is_outdoors" in specs else True,
                width=_parse_int_str(specs["width"], "width") if "width" in specs else 24,
                height=_parse_int_str(specs["height"], "height") if "height" in specs else 18,
                seed_vanilla_map=specs.get("seed_vanilla_map") or None,
                placeholder=True,
                placeholder_description=raw_desc,
            )
            new_pack = replace(pack, cutscene_maps=(*pack.cutscene_maps, created))

    serialized_pack = serialize_event_assets(new_pack)
    issues = event_assets_structure_issues(serialized_pack)
    if issues:
        raise ToolError("; ".join(item["message"] for item in issues))
    document["event_assets"] = serialized_pack

    anchor = build_asset_anchor("asset", kind, asset_id, event_id=event_id_opt)
    state_label = "placeholder" if created.placeholder else "ready"
    detail = f"Created {state_label} {kind} · {name} ({asset_id})"
    receipt = {
        "section": "story",
        "title": "Updated Event assets",
        "detail": detail,
        "asset_kind": kind,
        "asset_id": asset_id,
        "asset_name": name,
        "placeholder": created.placeholder,
        "placeholder_description": created.placeholder_description,
        "can_generate_art": kind in ("outfit", "prop", "temp_actor"),
        "anchor": anchor,
    }
    if event_id_opt:
        receipt["event_id"] = event_id_opt
    msg = f"Done. {detail} (placeholder={created.placeholder}, anchor: {anchor})."
    return ToolOutcome(document, receipt, msg)


TOOLS = (
    (INSPECT_HEART_EVENT_SPEC, inspect_heart_event),
    (INSPECT_SCENE_MAP_SPEC, inspect_scene_map),
    (MANAGE_HEART_EVENT_SPEC, manage_heart_event),
    (EDIT_EVENT_STAGE_SPEC, edit_event_stage),
    (EDIT_EVENT_SCRIPT_SPEC, edit_event_script),
    (DIRECT_EVENT_BEAT_SPEC, direct_event_beat),
    (MANAGE_EVENT_ASSET_SPEC, manage_event_asset),
)
