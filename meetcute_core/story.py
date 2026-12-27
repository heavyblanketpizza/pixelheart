"""Offline story development, v2 Heart Events domain model, and Stardew 1.6.15 support.

Draft prose is never executable. Only explicitly ready scenes become event data.
The v2 domain model (StoryEvent, SceneCut, Beat, 14 cohesive action primitives)
lives alongside backward-compatible v1 event helpers so live v1 UI and tests
keep working until Phase 3 swaps them atomically.

No functions mutate their arguments or depend on Qt, artwork, or network access.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
import hashlib
import re
from typing import Any, Literal, cast
import uuid

from .event_assets import AnimMode, DepthLayer, FrameStep, TileLayerName, TileOverride
from .story_planning import CHAPTER_PATTERNS, _valid_text


EVENT_STAGES = ("idea", "outline", "scene", "ready")
RELATIONSHIP_STAGES = ("idea", "outline", "ready")
BEAT_KINDS = ("dialogue", "emote", "move", "pause", "friendship", "choice")
EVENT_TEMPLATES = CHAPTER_PATTERNS
FACING = {"up": 0, "right": 1, "down": 2, "left": 3}
EMOTES = (4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 52, 56, 60)
_IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,191}\Z")
_MAP = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,79}\Z")
_MUSIC = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}\Z")
_EVENT_SLUG = re.compile(r"[A-Za-z0-9_]{1,64}\Z")


MAX_ACTORS_PER_CUT = 40
MAX_BRANCH_NESTING_DEPTH = 2
MAX_QUICK_REPLY_OPTIONS = 8
MIN_EVENT_TIME = 500
MAX_EVENT_TIME = 2600
FARMER_SPRITE_MAX_FRAME = 125

FARMER_ONLY_EFFECTS = frozenset({"jitter_start", "jitter_stop", "eyes", "farmer_eat"})

# Measured top canonical Stardew Valley 1.6.15 FarmerSprite cutscene frames (MF-14, Gap #8)
CURATED_FARMER_POSES: dict[int, str] = {
    0: "Idle / Standing",
    6: "Side-Facing",
    7: "Side-Facing (Alt)",
    15: "Knocking / Punching",
    35: "Kneel / Inspect",
    58: "Reaching / Picking 1",
    59: "Reaching / Picking 2",
    60: "Lifting 1",
    61: "Lifting 2",
    80: "Painting / Working 1",
    81: "Painting / Working 2",
    90: "Drinking",
    94: "Shocked / Surprised",
    96: "Nervous / Awkward",
    98: "Sit / Mini-Harp Ready",
    99: "Mini-Harp Play 1",
    100: "Mini-Harp Play 2",
    101: "Kiss / Lean-In",
    102: "Wave / Cheer",
    103: "Laugh",
    104: "Tasting / Eating 1",
    105: "Tasting / Eating 2",
    111: "Straining 1",
    112: "Straining 2",
    117: "Lying / Sleeping",
}

EventCategory = Literal["heart", "intro", "romance", "marriage", "friendship", "festival", "special"]
EventStatus = Literal["draft", "ready"]
ReadinessLevel = Literal["ready", "warnings", "blocked"]
WeatherChoice = Literal["any", "sunny", "rainy", "storm", "snow", "wind", "green_rain"]
RelationshipGate = Literal["any", "unmarried", "dating", "married", "roommate", "not_roommate"]
SeasonChoice = Literal["spring", "summer", "fall", "winter"]
WeekdayChoice = Literal["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
LightingMode = Literal["natural", "unlit_bright", "custom"]
EndBehaviorKind = Literal[
    "standard", "dialogue", "warp_out", "dialogue_warp_out",
    "position", "invisible", "invisible_warp_out", "new_day", "bed", "wedding",
]
SceneTransitionKind = Literal["instant", "global_fade", "fade", "fade_unfade", "black_reveal", "stay_black"]
PropPresetKind = Literal[
    "floating_heart", "sparkles", "smoke", "splash",
    "lantern_glow", "thunder_flash", "screen_flash",
    "electric_sparks", "explosion_puff", "sword_swipe",
]

EVENT_CATEGORIES = ("heart", "intro", "romance", "marriage", "friendship", "festival", "special")
EVENT_STATUSES = ("draft", "ready")
WEATHER_CHOICES = ("any", "sunny", "rainy", "storm", "snow", "wind", "green_rain")
RELATIONSHIP_GATES = ("any", "unmarried", "dating", "married", "roommate", "not_roommate")
SEASON_CHOICES = ("spring", "summer", "fall", "winter")
WEEKDAY_CHOICES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
LIGHTING_MODES = ("natural", "unlit_bright", "custom")
END_BEHAVIOR_KINDS = (
    "standard", "dialogue", "warp_out", "dialogue_warp_out",
    "position", "invisible", "invisible_warp_out", "new_day", "bed", "wedding",
)
SCENE_TRANSITION_KINDS = ("instant", "global_fade", "fade", "fade_unfade", "black_reveal", "stay_black")
PROP_PRESETS = (
    "floating_heart", "sparkles", "smoke", "splash",
    "lantern_glow", "thunder_flash", "screen_flash",
    "electric_sparks", "explosion_puff", "sword_swipe",
)


class StoryValidationError(ValueError):
    def __init__(self, issues):
        self.issues = issues
        super().__init__(" ".join(issue["message"] for issue in issues if issue["level"] == "error"))


@dataclass(frozen=True)
class EventTrigger:
    min_hearts: int | None = 2
    max_hearts: int | None = None
    min_friendship_points: int | None = None
    extra_npc_friendships: tuple[tuple[str, int], ...] = ()
    time_start: int = 600
    time_end: int = 2400
    seasons: tuple[SeasonChoice, ...] = ()
    weathers: tuple[WeatherChoice, ...] = ("any",)
    weekdays: tuple[WeekdayChoice, ...] = ()
    relationship: RelationshipGate = "any"
    not_spouse_npcs: tuple[str, ...] = ()
    min_house_upgrade: int = 0
    min_year: int | None = None
    max_year: int | None = None
    min_money: int = 0
    require_spouse_bed: bool = False
    no_festival_within_days: int | None = None
    require_npc_present: bool = False
    required_npcs_present: tuple[str, ...] = ()
    required_npcs_visible: tuple[str, ...] = ()
    exclude_festivals: bool = True
    exclude_passive_festivals: tuple[str, ...] = ()
    prerequisite_event_ids: tuple[str, ...] = ()
    excluded_event_ids: tuple[str, ...] = ()
    required_mail_ids: tuple[str, ...] = ()
    excluded_mail_ids: tuple[str, ...] = ()
    required_conversation_topics: tuple[str, ...] = ()
    excluded_conversation_topics: tuple[str, ...] = ()
    required_item_id: str = ""
    min_free_inventory_slots: int = 0
    entry_tiles: tuple[tuple[int, int], ...] = ()
    chance: float | None = None
    repeat: Literal["once", "daily"] = "once"
    custom_gsq: tuple[str, ...] = ()
    raw_preconditions: tuple[str, ...] = ()


@dataclass(frozen=True)
class FriendshipDelta:
    actor: str = "$npc"
    amount: int = 25


@dataclass(frozen=True)
class ItemGrant:
    item_id: str
    count: int = 1
    quality: int = 0
    hold_above_head: bool = True


@dataclass(frozen=True)
class ConversationTopicGrant:
    topic_id: str
    days: int = 4


@dataclass(frozen=True)
class EventAftermath:
    friendship_deltas: tuple[FriendshipDelta, ...] = ()
    items: tuple[ItemGrant, ...] = ()
    mail_tomorrow: tuple[str, ...] = ()
    mail_today: tuple[str, ...] = ()
    flags_to_set: tuple[str, ...] = ()
    conversation_topics: tuple[ConversationTopicGrant, ...] = ()
    quests: tuple[str, ...] = ()
    custom_trigger_actions: tuple[str, ...] = ()


@dataclass(frozen=True)
class EndBehavior:
    """Verified 1.6.15 `Event.endBehaviors` variants + optional black-screen return location (P-5)."""

    kind: EndBehaviorKind = "standard"
    actor: str = "$npc"
    dialogue: str = ""
    x: int = 0
    y: int = 0
    return_location: str | None = None


@dataclass(frozen=True)
class StoryNotes:
    premise: str = ""
    conflict: str = ""
    outcome: str = ""
    description: str = ""
    aftermath_notes: str = ""


@dataclass(frozen=True)
class MapRef:
    kind: Literal["vanilla", "world_location", "cutscene_map"] = "vanilla"
    target_id: str = "Town"
    season_override: SeasonChoice | None = None


@dataclass(frozen=True)
class CameraStart:
    mode: Literal["tile", "actor", "follow"] = "actor"
    x: int = 32
    y: int = 62
    actor: str = "$npc"
    clamp: bool = True


@dataclass(frozen=True)
class AmbientMood:
    """MF-5: explicit lighting_mode handles Stardew's Color.White fallback and night CutsceneMap brightness."""

    lighting_mode: LightingMode = "natural"
    tint_hex: str = "#FFFFFF"
    darkness: float = 0.0
    bg_color_hex: str | None = None
    ambient_rgb: tuple[int, int, int] | None = None


@dataclass(frozen=True)
class SceneTransition:
    kind: SceneTransitionKind = "black_reveal"
    fade_out_speed: float = 0.007
    fade_in_speed: float = 0.007
    pan_during_fade_in: tuple[int, int, int] | None = None


@dataclass(frozen=True)
class ActorPlacement:
    id: str
    actor_id: str = "$npc"
    override_name: str = ""
    x: int = 32
    y: int = 62
    facing: int = 2
    offstage: bool = False
    outfit_id: str | None = None
    initial_pose_frame: int | None = None
    initial_clip_id: str | None = None
    pixel_offset: tuple[int, int] = (0, 0)
    hide_shadow: bool = False
    swimming: bool = False


@dataclass(frozen=True)
class InitialPropPlacement:
    instance_id: str
    prop_asset_id: str | None = None
    item_id: str | None = None
    big_craftable_id: str | None = None
    lantern_radius: int | None = None
    x: float = 0.0
    y: float = 0.0
    depth_mode: DepthLayer = "y_sort"
    color_hex: str | None = None
    flip: bool = False


@dataclass(frozen=True)
class TileRect:
    x: int
    y: int
    width: int = 1
    height: int = 1


@dataclass(frozen=True)
class Waypoint:
    x: int
    y: int
    pause_ms: int = 0
    facing: int | None = None


@dataclass(frozen=True)
class SpriteAction:
    """Pose, Animation Clip (with xN repeat), Stop Animation, or Kiss Frame."""

    id: str
    kind: Literal["sprite"] = "sprite"
    mode: Literal["pose", "animate", "stop", "kiss_frame"] = "pose"
    actor: str = "$npc"
    frame: int = 0
    clip_id: str | None = None
    inline_steps: tuple[FrameStep, ...] = ()
    frame_ms: int = 180
    anim_mode: AnimMode = "loop"
    flip: bool = False
    end_frame: int = -1
    auto_stop_before_move: bool = True


@dataclass(frozen=True)
class ActorMotion:
    """Face direction, instant warp/offstage, sub-tile pixel offset/slide, set speed, or stop patrols."""

    id: str
    kind: Literal["motion"] = "motion"
    mode: Literal["face", "warp", "position_offset", "draw_offset", "stop_patrols", "set_speed"] = "face"
    actor: str = "$npc"
    facing: int | None = None
    x: int = 0
    y: int = 0
    offstage: bool = False
    dx_px: int = 0
    dy_px: int = 0
    smooth_steps: int = 1
    step_ms: int = 50
    wait_next_tile: bool = True
    speed: int = 2
    continue_immediately: bool = True


@dataclass(frozen=True)
class WalkAction:
    """Dual-mode walk: blocking=False in Beat.cues (async); blocking=True as Beat.anchor (waits)."""

    id: str
    kind: Literal["walk"] = "walk"
    blocking: bool = True
    actor: str = "$npc"
    waypoints: tuple[Waypoint, ...] = ()
    final_facing: int | None = None
    speed: int | None = None
    loop: bool = False
    ignore_movement_anim: bool = False


@dataclass(frozen=True)
class ActorFx:
    """Emote, jump, shake, farmer jitter/eyes/eat, swim, shadow toggle, or textAboveHead."""

    id: str
    kind: Literal["actor_fx"] = "actor_fx"
    effect: Literal[
        "emote", "jump", "shake", "jitter_start", "jitter_stop",
        "eyes", "swim_start", "swim_stop", "hide_shadow", "show_shadow",
        "text_above_head", "farmer_eat",
    ] = "emote"
    actor: str = "$npc"
    emote_id: int = 20
    velocity: float = 8.0
    duration_ms: int = 1000
    eye_state: int = 1
    blink_timer_ms: int = -2000
    no_sound: bool = False
    text: str = ""
    item_id: str = ""


@dataclass(frozen=True)
class OutfitAction:
    """EventOutfit swap (`changeSprite`/`changePortrait`), or outfit_id=None to restore."""

    id: str
    kind: Literal["outfit"] = "outfit"
    actor: str = "$npc"
    outfit_id: str | None = None
    apply_sprite: bool = True
    apply_portrait: bool = True
    raw_suffix: str = ""


@dataclass(frozen=True)
class PropAction:
    """Unified prop/FX/item/temp-actor spawn & removal + cozy FX presets (MF-2, MF-3, MF-8, S-2)."""

    id: str
    kind: Literal["prop"] = "prop"
    mode: Literal["spawn_prop", "spawn_item", "spawn_temp_actor", "remove_prop", "fx_preset"] = "fx_preset"
    instance_id: str = ""
    prop_asset_id: str | None = None
    item_id: str | None = None
    big_craftable_id: str | None = None
    temp_actor_id: str | None = None
    instance_name: str = ""
    clear_all: bool = False
    preset: PropPresetKind = "floating_heart"
    x: float | None = None
    y: float | None = None
    actor: str | None = None
    facing: int = 2
    depth_mode: DepthLayer = "y_sort"
    flip: bool = False
    color_hex: str | None = None
    motion: tuple[float, float] | None = None
    acceleration: tuple[float, float] | None = None
    intensity: float = 1.0
    light_radius: int = 4
    preset_row: int | None = None
    preset_frames: int | None = None
    preset_frame_ms: int | None = None


@dataclass(frozen=True)
class CameraAction:
    """Camera snap, integer-slope pan, or follow_farmer (`viewport -100 -100 true unfreeze`)."""

    id: str
    kind: Literal["camera"] = "camera"
    mode: Literal["snap_tile", "snap_actor", "pan_to_tile", "pan_to_actor", "follow_farmer"] = "snap_actor"
    x: float = 0.0
    y: float = 0.0
    actor: str | None = None
    clamp: bool = True
    duration_ms: int = 3000
    wait_until_done: bool = False
    pan_velocity: tuple[int, int] | None = None


@dataclass(frozen=True)
class MoodAudioAction:
    """Lighting, glow, Emily-6h color pulse sequence (P-2), bg color, async fade, music & SFX."""

    id: str
    kind: Literal["mood_audio"] = "mood_audio"
    mode: Literal[
        "ambient", "glow", "stop_glow", "color_pulse", "bg_color",
        "fade_out_async", "fade_in_async", "play_music", "stop_music", "play_sound", "stop_sound",
    ] = "play_sound"
    lighting_mode: LightingMode = "custom"
    tint_hex: str = "#FFFFFF"
    darkness: float = 0.0
    hold: bool = False
    speed: float = 0.007
    track_or_cue: str = ""
    pulse_colors: tuple[str, ...] = ()
    pulse_interval_ms: int = 1760
    ambient_rgb: tuple[int, int, int] | None = None


@dataclass(frozen=True)
class TileAction:
    """Map tile swap, remove, clear furniture/obstacles (`makeInvisible`), or `doAction`."""

    id: str
    kind: Literal["tile"] = "tile"
    mode: Literal["change_tile", "remove_tile", "make_invisible", "do_action"] = "do_action"
    layer: TileLayerName = "Buildings"
    x: int = 0
    y: int = 0
    tile_index: int = 0
    width: int = 1
    height: int = 1


@dataclass(frozen=True)
class StoryEffect:
    """Persistent gameplay effect (auto-mirrored into `#`-separated `setSkipActions`)."""

    id: str
    kind: Literal["effect"] = "effect"
    mode: Literal[
        "friendship", "item_above_head", "add_item", "remove_item",
        "mail_tomorrow", "mail_today", "set_flag", "conversation_topic", "trigger_action",
        "add_world_state", "remove_world_state", "money", "add_quest", "remove_quest",
        "add_cooking_recipe", "add_crafting_recipe",
    ] = "friendship"
    actor: str = "$npc"
    amount: int = 25
    target_id: str = ""
    count: int = 1
    quality: int = 0
    days: int = 4


@dataclass(frozen=True)
class RawCommand:
    """Dual-mode escape hatch (`blocking=False` cue or `blocking=True` anchor). Rejects `attachCharacterToTempSprite`."""

    id: str
    kind: Literal["raw"] = "raw"
    blocking: bool = True
    commands: tuple[str, ...] = ()
    note: str = ""
    csharp_oneoff: bool = False


Cue = (
    SpriteAction | ActorMotion | WalkAction | ActorFx | OutfitAction
    | PropAction | CameraAction | MoodAudioAction | TileAction | StoryEffect | RawCommand
)


@dataclass(frozen=True)
class DialogueAnchor:
    kind: Literal["dialogue"] = "dialogue"
    style: Literal["speak", "message", "split_speak", "banner"] = "speak"
    actor: str = "$npc"
    text: str = ""
    expression: str | None = None
    split_texts: tuple[str, ...] = ()
    banner_color: int = 4


@dataclass(frozen=True)
class PauseAnchor:
    kind: Literal["pause"] = "pause"
    duration_ms: int = 600
    precise: bool = False


@dataclass(frozen=True)
class WaitMotionAnchor:
    """Sync barrier for async WalkActions (`waitForAllStationary` / `proceedPosition [x y]`)."""

    kind: Literal["wait_motion"] = "wait_motion"
    mode: Literal["all", "actor"] = "all"
    actor: str | None = None
    target_tile: tuple[int, int] | None = None


@dataclass(frozen=True)
class FadeAnchor:
    kind: Literal["fade"] = "fade"
    direction: Literal["to_black", "to_clear"] = "to_black"
    speed: float = 0.007
    use_fade_unfade: bool = False
    use_global_fade: bool = True


@dataclass(frozen=True)
class QuickReplyOption:
    """Inline `quickQuestion` option holding ordered Beats (up to 8 options per ChoiceAnchor)."""

    id: str
    label: str
    beats: tuple[Beat, ...] = ()


@dataclass(frozen=True)
class BranchOption:
    id: str
    label: str
    branch_id: str


@dataclass(frozen=True)
class ChoiceAnchor:
    """Supports inline quick replies (up to 8), 2-4 option branches, conditional forks, and `question null` splits."""

    kind: Literal["choice"] = "choice"
    mode: Literal["quick_reply", "branch", "conditional_branch", "set_split"] = "quick_reply"
    prompt: str = ""
    question_key: str | None = None
    quick_options: tuple[QuickReplyOption, ...] = ()
    branch_options: tuple[BranchOption, ...] = ()
    split_options: tuple[str, ...] = ()
    condition_flag_or_answer: str = ""
    if_true_branch_id: str = ""
    if_false_branch_id: str | None = None


Anchor = (
    DialogueAnchor | PauseAnchor | WalkAction | WaitMotionAnchor
    | FadeAnchor | ChoiceAnchor | RawCommand
)


@dataclass(frozen=True)
class Beat:
    id: str
    label: str = ""
    cues: tuple[Cue, ...] = ()
    anchor: Anchor | None = None


@dataclass(frozen=True)
class SceneCut:
    id: str
    name: str = "Opening scene"
    map_ref: MapRef = field(default_factory=MapRef)
    transition_in: SceneTransition = field(default_factory=SceneTransition)
    music: str = "continue"
    camera_start: CameraStart = field(default_factory=CameraStart)
    ambient_mood: AmbientMood = field(default_factory=AmbientMood)
    actors: tuple[ActorPlacement, ...] = ()
    initial_props: tuple[InitialPropPlacement, ...] = ()
    tile_overrides: tuple[TileOverride, ...] = ()
    invisible_rects: tuple[TileRect, ...] = ()
    beats: tuple[Beat, ...] = ()


@dataclass(frozen=True)
class ChoiceBranch:
    """MF-16: Single unambiguous ordered `segments` list (Beats and mid-branch SceneCuts in exact order)."""

    id: str
    name: str
    segments: tuple[Beat | SceneCut, ...] = ()
    rejoin: bool = False
    end_behavior: EndBehavior = field(default_factory=EndBehavior)
    aftermath: EventAftermath = field(default_factory=EventAftermath)


@dataclass(frozen=True)
class StoryEvent:
    id: str
    schema_version: Literal[2] = 2
    name: str = "New event"
    game_event_slug: str = ""
    category: EventCategory = "heart"
    hearts: int | None = 2
    status: EventStatus = "draft"
    trigger_location: str = "Town"
    trigger: EventTrigger = field(default_factory=EventTrigger)
    scenes: tuple[SceneCut, ...] = ()
    branches: dict[str, ChoiceBranch] = field(default_factory=dict)
    end_behavior: EndBehavior = field(default_factory=EndBehavior)
    aftermath: EventAftermath = field(default_factory=EventAftermath)
    skippable: bool = True
    skip_after_intro: bool = False
    notes: StoryNotes = field(default_factory=StoryNotes)
    planned_effects: tuple[dict[str, Any], ...] = ()
    vanilla_source: dict[str, Any] | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def _id() -> str:
    return str(uuid.uuid4())


def is_v2_event(record: Any) -> bool:
    """Return True when record is a v2 StoryEvent instance or serialized schema_version=2 dict."""
    if isinstance(record, StoryEvent):
        return True
    return isinstance(record, dict) and record.get("schema_version") == 2


def new_kiss_beat(
    npc_actor: str = "$npc",
    npc_dx: int = -16,
    farmer_dx: int = 16,
    *,
    steps: int = 4,
    step_ms: int = 50,
    pause_ms: int = 1500,
    npc_flip: bool = False,
) -> Beat:
    """P-3: Cozy 1-click Kiss Scene Preset factory returning a fully editable v2 Beat."""
    return Beat(
        id=_id(),
        label="Kiss scene",
        cues=(
            ActorMotion(
                id=_id(),
                mode="position_offset",
                actor=npc_actor,
                dx_px=npc_dx,
                dy_px=0,
                smooth_steps=max(1, steps),
                step_ms=max(16, step_ms),
            ),
            ActorMotion(
                id=_id(),
                mode="position_offset",
                actor="farmer",
                dx_px=farmer_dx,
                dy_px=0,
                smooth_steps=max(1, steps),
                step_ms=max(16, step_ms),
            ),
            SpriteAction(id=_id(), mode="kiss_frame", actor=npc_actor, flip=npc_flip),
            SpriteAction(id=_id(), mode="pose", actor="farmer", frame=101),
            PropAction(id=_id(), mode="fx_preset", preset="floating_heart", actor=npc_actor),
            MoodAudioAction(id=_id(), mode="play_sound", track_or_cue="dwop"),
        ),
        anchor=PauseAnchor(duration_ms=pause_ms),
    )


def new_story_event_v2(
    character: dict[str, Any] | None = None,
    *,
    name: str = "New event",
    hearts: int | None = 2,
    category: EventCategory = "heart",
) -> StoryEvent:
    """Create a fresh v2 StoryEvent staged on the character's home map."""
    character = character or {}
    home_map = str(character.get("home_map") or "Town")
    home_x = int(character.get("home_x", 32))
    home_y = int(character.get("home_y", 62))
    cut = SceneCut(
        id=_id(),
        name="Opening scene",
        map_ref=MapRef(kind="vanilla", target_id=home_map),
        transition_in=SceneTransition(kind="black_reveal"),
        music="continue",
        camera_start=CameraStart(mode="actor", x=home_x, y=home_y, actor="$npc", clamp=True),
        ambient_mood=AmbientMood(lighting_mode="natural"),
        actors=(
            ActorPlacement(id=_id(), actor_id="$npc", x=home_x, y=home_y, facing=2),
            ActorPlacement(id=_id(), actor_id="farmer", x=home_x, y=min(1000, home_y + 2), facing=0),
        ),
        beats=(),
    )
    return StoryEvent(
        id=_id(),
        name=name,
        category=category,
        hearts=hearts,
        status="draft",
        trigger_location=home_map,
        trigger=EventTrigger(min_hearts=hearts),
        scenes=(cut,),
    )


def _serialize_cue(cue: Cue) -> dict[str, Any]:
    if isinstance(cue, SpriteAction):
        return {
            "id": cue.id, "kind": "sprite", "mode": cue.mode, "actor": cue.actor,
            "frame": cue.frame, "clip_id": cue.clip_id,
            "inline_steps": [{"frame": s.frame, "repeat": s.repeat} for s in cue.inline_steps],
            "frame_ms": cue.frame_ms, "anim_mode": cue.anim_mode, "flip": cue.flip,
            "end_frame": cue.end_frame, "auto_stop_before_move": cue.auto_stop_before_move,
        }
    if isinstance(cue, ActorMotion):
        return {
            "id": cue.id, "kind": "motion", "mode": cue.mode, "actor": cue.actor,
            "facing": cue.facing, "x": cue.x, "y": cue.y, "offstage": cue.offstage,
            "dx_px": cue.dx_px, "dy_px": cue.dy_px, "smooth_steps": cue.smooth_steps,
            "step_ms": cue.step_ms, "wait_next_tile": cue.wait_next_tile,
            "speed": cue.speed, "continue_immediately": cue.continue_immediately,
        }
    if isinstance(cue, WalkAction):
        return {
            "id": cue.id, "kind": "walk", "blocking": cue.blocking, "actor": cue.actor,
            "waypoints": [
                {"x": w.x, "y": w.y, "pause_ms": w.pause_ms, "facing": w.facing}
                for w in cue.waypoints
            ],
            "final_facing": cue.final_facing, "speed": cue.speed, "loop": cue.loop,
            "ignore_movement_anim": cue.ignore_movement_anim,
        }
    if isinstance(cue, ActorFx):
        return {
            "id": cue.id, "kind": "actor_fx", "effect": cue.effect, "actor": cue.actor,
            "emote_id": cue.emote_id, "velocity": cue.velocity, "duration_ms": cue.duration_ms,
            "eye_state": cue.eye_state, "blink_timer_ms": cue.blink_timer_ms,
            "no_sound": cue.no_sound, "text": cue.text, "item_id": cue.item_id,
        }
    if isinstance(cue, OutfitAction):
        return {
            "id": cue.id, "kind": "outfit", "actor": cue.actor, "outfit_id": cue.outfit_id,
            "apply_sprite": cue.apply_sprite, "apply_portrait": cue.apply_portrait,
            "raw_suffix": cue.raw_suffix,
        }
    if isinstance(cue, PropAction):
        return {
            "id": cue.id, "kind": "prop", "mode": cue.mode, "instance_id": cue.instance_id,
            "prop_asset_id": cue.prop_asset_id, "item_id": cue.item_id,
            "big_craftable_id": cue.big_craftable_id, "temp_actor_id": cue.temp_actor_id,
            "instance_name": cue.instance_name, "clear_all": cue.clear_all,
            "preset": cue.preset, "x": cue.x, "y": cue.y, "actor": cue.actor,
            "facing": cue.facing, "depth_mode": cue.depth_mode, "flip": cue.flip,
            "color_hex": cue.color_hex,
            "motion": list(cue.motion) if cue.motion is not None else None,
            "acceleration": list(cue.acceleration) if cue.acceleration is not None else None,
            "intensity": cue.intensity, "light_radius": cue.light_radius,
            "preset_row": cue.preset_row, "preset_frames": cue.preset_frames,
            "preset_frame_ms": cue.preset_frame_ms,
        }
    if isinstance(cue, CameraAction):
        return {
            "id": cue.id, "kind": "camera", "mode": cue.mode, "x": cue.x, "y": cue.y,
            "actor": cue.actor, "clamp": cue.clamp, "duration_ms": cue.duration_ms,
            "wait_until_done": cue.wait_until_done,
            "pan_velocity": list(cue.pan_velocity) if cue.pan_velocity is not None else None,
        }
    if isinstance(cue, MoodAudioAction):
        return {
            "id": cue.id, "kind": "mood_audio", "mode": cue.mode,
            "lighting_mode": cue.lighting_mode, "tint_hex": cue.tint_hex,
            "darkness": cue.darkness, "hold": cue.hold, "speed": cue.speed,
            "track_or_cue": cue.track_or_cue, "pulse_colors": list(cue.pulse_colors),
            "pulse_interval_ms": cue.pulse_interval_ms,
            "ambient_rgb": list(cue.ambient_rgb) if cue.ambient_rgb is not None else None,
        }
    if isinstance(cue, TileAction):
        return {
            "id": cue.id, "kind": "tile", "mode": cue.mode, "layer": cue.layer,
            "x": cue.x, "y": cue.y, "tile_index": cue.tile_index,
            "width": cue.width, "height": cue.height,
        }
    if isinstance(cue, StoryEffect):
        return {
            "id": cue.id, "kind": "effect", "mode": cue.mode, "actor": cue.actor,
            "amount": cue.amount, "target_id": cue.target_id, "count": cue.count,
            "quality": cue.quality, "days": cue.days,
        }
    if isinstance(cue, RawCommand):
        return {
            "id": cue.id, "kind": "raw", "blocking": cue.blocking,
            "commands": list(cue.commands), "note": cue.note, "csharp_oneoff": cue.csharp_oneoff,
        }
    raise TypeError(f"Unsupported cue type: {type(cue)!r}")


def _serialize_anchor(anchor: Anchor | None) -> dict[str, Any] | None:
    if anchor is None:
        return None
    if isinstance(anchor, (WalkAction, RawCommand)):
        return _serialize_cue(anchor)
    if isinstance(anchor, DialogueAnchor):
        return {
            "kind": "dialogue", "style": anchor.style, "actor": anchor.actor,
            "text": anchor.text, "expression": anchor.expression,
            "split_texts": list(anchor.split_texts), "banner_color": anchor.banner_color,
        }
    if isinstance(anchor, PauseAnchor):
        return {"kind": "pause", "duration_ms": anchor.duration_ms, "precise": anchor.precise}
    if isinstance(anchor, WaitMotionAnchor):
        return {
            "kind": "wait_motion", "mode": anchor.mode, "actor": anchor.actor,
            "target_tile": list(anchor.target_tile) if anchor.target_tile is not None else None,
        }
    if isinstance(anchor, FadeAnchor):
        return {
            "kind": "fade", "direction": anchor.direction, "speed": anchor.speed,
            "use_fade_unfade": anchor.use_fade_unfade, "use_global_fade": anchor.use_global_fade,
        }
    if isinstance(anchor, ChoiceAnchor):
        return {
            "kind": "choice", "mode": anchor.mode, "prompt": anchor.prompt,
            "question_key": anchor.question_key,
            "quick_options": [
                {"id": opt.id, "label": opt.label, "beats": [_serialize_beat(b) for b in opt.beats]}
                for opt in anchor.quick_options
            ],
            "branch_options": [
                {"id": opt.id, "label": opt.label, "branch_id": opt.branch_id}
                for opt in anchor.branch_options
            ],
            "split_options": list(anchor.split_options),
            "condition_flag_or_answer": anchor.condition_flag_or_answer,
            "if_true_branch_id": anchor.if_true_branch_id,
            "if_false_branch_id": anchor.if_false_branch_id,
        }
    raise TypeError(f"Unsupported anchor type: {type(anchor)!r}")


def _serialize_beat(beat: Beat) -> dict[str, Any]:
    return {
        "segment_kind": "beat",
        "id": beat.id,
        "label": beat.label,
        "cues": [_serialize_cue(c) for c in beat.cues],
        "anchor": _serialize_anchor(beat.anchor),
    }


def _serialize_scene_cut(cut: SceneCut) -> dict[str, Any]:
    return {
        "segment_kind": "scene_cut",
        "id": cut.id,
        "name": cut.name,
        "map_ref": {
            "kind": cut.map_ref.kind,
            "target_id": cut.map_ref.target_id,
            "season_override": cut.map_ref.season_override,
        },
        "transition_in": {
            "kind": cut.transition_in.kind,
            "fade_out_speed": cut.transition_in.fade_out_speed,
            "fade_in_speed": cut.transition_in.fade_in_speed,
            "pan_during_fade_in": list(cut.transition_in.pan_during_fade_in)
            if cut.transition_in.pan_during_fade_in is not None else None,
        },
        "music": cut.music,
        "camera_start": {
            "mode": cut.camera_start.mode,
            "x": cut.camera_start.x,
            "y": cut.camera_start.y,
            "actor": cut.camera_start.actor,
            "clamp": cut.camera_start.clamp,
        },
        "ambient_mood": {
            "lighting_mode": cut.ambient_mood.lighting_mode,
            "tint_hex": cut.ambient_mood.tint_hex,
            "darkness": cut.ambient_mood.darkness,
            "bg_color_hex": cut.ambient_mood.bg_color_hex,
            "ambient_rgb": list(cut.ambient_mood.ambient_rgb)
            if cut.ambient_mood.ambient_rgb is not None else None,
        },
        "actors": [
            {
                "id": a.id, "actor_id": a.actor_id, "override_name": a.override_name,
                "x": a.x, "y": a.y, "facing": a.facing, "offstage": a.offstage,
                "outfit_id": a.outfit_id, "initial_pose_frame": a.initial_pose_frame,
                "initial_clip_id": a.initial_clip_id,
                "pixel_offset": [a.pixel_offset[0], a.pixel_offset[1]],
                "hide_shadow": a.hide_shadow, "swimming": a.swimming,
            }
            for a in cut.actors
        ],
        "initial_props": [
            {
                "instance_id": p.instance_id, "prop_asset_id": p.prop_asset_id,
                "item_id": p.item_id, "big_craftable_id": p.big_craftable_id,
                "lantern_radius": p.lantern_radius, "x": p.x, "y": p.y,
                "depth_mode": p.depth_mode, "color_hex": p.color_hex, "flip": p.flip,
            }
            for p in cut.initial_props
        ],
        "tile_overrides": [
            {
                "layer": t.layer, "x": t.x, "y": t.y, "action": t.action,
                "tile_index": t.tile_index, "tilesheet_id": t.tilesheet_id,
            }
            for t in cut.tile_overrides
        ],
        "invisible_rects": [
            {"x": r.x, "y": r.y, "width": r.width, "height": r.height}
            for r in cut.invisible_rects
        ],
        "beats": [_serialize_beat(b) for b in cut.beats],
    }


def _serialize_end_behavior(end: EndBehavior) -> dict[str, Any]:
    return {
        "kind": end.kind, "actor": end.actor, "dialogue": end.dialogue,
        "x": end.x, "y": end.y, "return_location": end.return_location,
    }


def _serialize_aftermath(aftermath: EventAftermath) -> dict[str, Any]:
    return {
        "friendship_deltas": [{"actor": f.actor, "amount": f.amount} for f in aftermath.friendship_deltas],
        "items": [
            {"item_id": it.item_id, "count": it.count, "quality": it.quality, "hold_above_head": it.hold_above_head}
            for it in aftermath.items
        ],
        "mail_tomorrow": list(aftermath.mail_tomorrow),
        "mail_today": list(aftermath.mail_today),
        "flags_to_set": list(aftermath.flags_to_set),
        "conversation_topics": [{"topic_id": t.topic_id, "days": t.days} for t in aftermath.conversation_topics],
        "quests": list(aftermath.quests),
        "custom_trigger_actions": list(aftermath.custom_trigger_actions),
    }


def serialize_event(event: StoryEvent) -> dict[str, Any]:
    """Serialize a v2 StoryEvent into a lossless JSON-compatible dict."""
    t = event.trigger
    return {
        "id": event.id,
        "schema_version": 2,
        "name": event.name,
        "game_event_slug": event.game_event_slug,
        "category": event.category,
        "hearts": event.hearts,
        "status": event.status,
        "trigger_location": event.trigger_location,
        "trigger": {
            "min_hearts": t.min_hearts,
            "max_hearts": t.max_hearts,
            "min_friendship_points": t.min_friendship_points,
            "extra_npc_friendships": [[npc, pts] for npc, pts in t.extra_npc_friendships],
            "time_start": t.time_start,
            "time_end": t.time_end,
            "seasons": list(t.seasons),
            "weathers": list(t.weathers),
            "weekdays": list(t.weekdays),
            "relationship": t.relationship,
            "not_spouse_npcs": list(t.not_spouse_npcs),
            "min_house_upgrade": t.min_house_upgrade,
            "min_year": t.min_year,
            "max_year": t.max_year,
            "min_money": t.min_money,
            "require_spouse_bed": t.require_spouse_bed,
            "no_festival_within_days": t.no_festival_within_days,
            "require_npc_present": t.require_npc_present,
            "required_npcs_present": list(t.required_npcs_present),
            "required_npcs_visible": list(t.required_npcs_visible),
            "exclude_festivals": t.exclude_festivals,
            "exclude_passive_festivals": list(t.exclude_passive_festivals),
            "prerequisite_event_ids": list(t.prerequisite_event_ids),
            "excluded_event_ids": list(t.excluded_event_ids),
            "required_mail_ids": list(t.required_mail_ids),
            "excluded_mail_ids": list(t.excluded_mail_ids),
            "required_conversation_topics": list(t.required_conversation_topics),
            "excluded_conversation_topics": list(t.excluded_conversation_topics),
            "required_item_id": t.required_item_id,
            "min_free_inventory_slots": t.min_free_inventory_slots,
            "entry_tiles": [[x, y] for x, y in t.entry_tiles],
            "chance": t.chance,
            "repeat": t.repeat,
            "custom_gsq": list(t.custom_gsq),
            "raw_preconditions": list(t.raw_preconditions),
        },
        "scenes": [_serialize_scene_cut(c) for c in event.scenes],
        "branches": {
            bid: {
                "id": b.id,
                "name": b.name,
                "segments": [
                    _serialize_scene_cut(seg) if isinstance(seg, SceneCut) else _serialize_beat(seg)
                    for seg in b.segments
                ],
                "rejoin": b.rejoin,
                "end_behavior": _serialize_end_behavior(b.end_behavior),
                "aftermath": _serialize_aftermath(b.aftermath),
            }
            for bid, b in event.branches.items()
        },
        "end_behavior": _serialize_end_behavior(event.end_behavior),
        "aftermath": _serialize_aftermath(event.aftermath),
        "skippable": event.skippable,
        "skip_after_intro": event.skip_after_intro,
        "notes": {
            "premise": event.notes.premise,
            "conflict": event.notes.conflict,
            "outcome": event.notes.outcome,
            "description": event.notes.description,
            "aftermath_notes": event.notes.aftermath_notes,
        },
        "planned_effects": copy.deepcopy(list(event.planned_effects)),
        "vanilla_source": copy.deepcopy(event.vanilla_source),
        "extra": copy.deepcopy(event.extra),
    }


def _parse_cue(raw: dict[str, Any]) -> Cue:
    if not isinstance(raw, dict):
        raise ValueError("Cue must be an object.")
    kind = raw.get("kind")
    cid = str(raw.get("id") or _id())
    if kind == "sprite":
        steps = tuple(
            FrameStep(frame=int(s["frame"]), repeat=int(s.get("repeat", 1)))
            for s in raw.get("inline_steps", ())
        )
        return SpriteAction(
            id=cid,
            mode=raw.get("mode", "pose"),
            actor=str(raw.get("actor", "$npc")),
            frame=int(raw.get("frame", 0)),
            clip_id=raw.get("clip_id"),
            inline_steps=steps,
            frame_ms=int(raw.get("frame_ms", 180)),
            anim_mode=raw.get("anim_mode", "loop"),
            flip=bool(raw.get("flip", False)),
            end_frame=int(raw.get("end_frame", -1)),
            auto_stop_before_move=bool(raw.get("auto_stop_before_move", True)),
        )
    if kind == "motion":
        return ActorMotion(
            id=cid,
            mode=raw.get("mode", "face"),
            actor=str(raw.get("actor", "$npc")),
            facing=int(raw["facing"]) if raw.get("facing") is not None else None,
            x=int(raw.get("x", 0)),
            y=int(raw.get("y", 0)),
            offstage=bool(raw.get("offstage", False)),
            dx_px=int(raw.get("dx_px", 0)),
            dy_px=int(raw.get("dy_px", 0)),
            smooth_steps=int(raw.get("smooth_steps", 1)),
            step_ms=int(raw.get("step_ms", 50)),
            wait_next_tile=bool(raw.get("wait_next_tile", True)),
            speed=int(raw.get("speed", 2)),
            continue_immediately=bool(raw.get("continue_immediately", True)),
        )
    if kind == "walk":
        waypoints = tuple(
            Waypoint(
                x=int(w["x"]),
                y=int(w["y"]),
                pause_ms=int(w.get("pause_ms", 0)),
                facing=int(w["facing"]) if w.get("facing") is not None else None,
            )
            for w in raw.get("waypoints", ())
        )
        return WalkAction(
            id=cid,
            blocking=bool(raw.get("blocking", False)),
            actor=str(raw.get("actor", "$npc")),
            waypoints=waypoints,
            final_facing=int(raw["final_facing"]) if raw.get("final_facing") is not None else None,
            speed=int(raw["speed"]) if raw.get("speed") is not None else None,
            loop=bool(raw.get("loop", False)),
            ignore_movement_anim=bool(raw.get("ignore_movement_anim", False)),
        )
    if kind == "actor_fx":
        return ActorFx(
            id=cid,
            effect=raw.get("effect", "emote"),
            actor=str(raw.get("actor", "$npc")),
            emote_id=int(raw.get("emote_id", 20)),
            velocity=float(raw.get("velocity", 8.0)),
            duration_ms=int(raw.get("duration_ms", 1000)),
            eye_state=int(raw.get("eye_state", 1)),
            blink_timer_ms=int(raw.get("blink_timer_ms", -2000)),
            no_sound=bool(raw.get("no_sound", False)),
            text=str(raw.get("text", "")),
            item_id=str(raw.get("item_id", "")),
        )
    if kind == "outfit":
        return OutfitAction(
            id=cid,
            actor=str(raw.get("actor", "$npc")),
            outfit_id=raw.get("outfit_id"),
            apply_sprite=bool(raw.get("apply_sprite", True)),
            apply_portrait=bool(raw.get("apply_portrait", True)),
            raw_suffix=str(raw.get("raw_suffix", "")),
        )
    if kind == "prop":
        raw_motion = raw.get("motion")
        motion: tuple[float, float] | None = (
            (float(raw_motion[0]), float(raw_motion[1]))
            if isinstance(raw_motion, (list, tuple)) and len(raw_motion) >= 2
            else None
        )
        raw_accel = raw.get("acceleration")
        accel: tuple[float, float] | None = (
            (float(raw_accel[0]), float(raw_accel[1]))
            if isinstance(raw_accel, (list, tuple)) and len(raw_accel) >= 2
            else None
        )
        return PropAction(
            id=cid,
            mode=raw.get("mode", "fx_preset"),
            instance_id=str(raw.get("instance_id", "")),
            prop_asset_id=raw.get("prop_asset_id"),
            item_id=raw.get("item_id"),
            big_craftable_id=raw.get("big_craftable_id"),
            temp_actor_id=raw.get("temp_actor_id"),
            instance_name=str(raw.get("instance_name", "")),
            clear_all=bool(raw.get("clear_all", False)),
            preset=raw.get("preset", "floating_heart"),
            x=float(raw["x"]) if raw.get("x") is not None else None,
            y=float(raw["y"]) if raw.get("y") is not None else None,
            actor=raw.get("actor"),
            facing=int(raw.get("facing", 2)),
            depth_mode=raw.get("depth_mode", "y_sort"),
            flip=bool(raw.get("flip", False)),
            color_hex=raw.get("color_hex"),
            motion=motion,
            acceleration=accel,
            intensity=float(raw.get("intensity", 1.0)),
            light_radius=int(raw.get("light_radius", 4)),
            preset_row=int(raw["preset_row"]) if raw.get("preset_row") is not None else None,
            preset_frames=int(raw["preset_frames"]) if raw.get("preset_frames") is not None else None,
            preset_frame_ms=int(raw["preset_frame_ms"]) if raw.get("preset_frame_ms") is not None else None,
        )
    if kind == "camera":
        pv = raw.get("pan_velocity")
        return CameraAction(
            id=cid,
            mode=raw.get("mode", "snap_actor"),
            x=float(raw.get("x", 0.0)),
            y=float(raw.get("y", 0.0)),
            actor=raw.get("actor"),
            clamp=bool(raw.get("clamp", True)),
            duration_ms=int(raw.get("duration_ms", 3000)),
            wait_until_done=bool(raw.get("wait_until_done", False)),
            pan_velocity=(int(pv[0]), int(pv[1])) if pv is not None else None,
        )
    if kind == "mood_audio":
        argb = raw.get("ambient_rgb")
        return MoodAudioAction(
            id=cid,
            mode=raw.get("mode", "play_sound"),
            lighting_mode=raw.get("lighting_mode", "custom"),
            tint_hex=str(raw.get("tint_hex", "#FFFFFF")),
            darkness=float(raw.get("darkness", 0.0)),
            hold=bool(raw.get("hold", False)),
            speed=float(raw.get("speed", 0.007)),
            track_or_cue=str(raw.get("track_or_cue", "")),
            pulse_colors=tuple(str(c) for c in raw.get("pulse_colors", ())),
            pulse_interval_ms=int(raw.get("pulse_interval_ms", 1760)),
            ambient_rgb=(int(argb[0]), int(argb[1]), int(argb[2])) if argb is not None else None,
        )
    if kind == "tile":
        return TileAction(
            id=cid,
            mode=raw.get("mode", "do_action"),
            layer=raw.get("layer", "Buildings"),
            x=int(raw.get("x", 0)),
            y=int(raw.get("y", 0)),
            tile_index=int(raw.get("tile_index", 0)),
            width=int(raw.get("width", 1)),
            height=int(raw.get("height", 1)),
        )
    if kind == "effect":
        return StoryEffect(
            id=cid,
            mode=raw.get("mode", "friendship"),
            actor=str(raw.get("actor", "$npc")),
            amount=int(raw.get("amount", 25)),
            target_id=str(raw.get("target_id", "")),
            count=int(raw.get("count", 1)),
            quality=int(raw.get("quality", 0)),
            days=int(raw.get("days", 4)),
        )
    if kind == "raw":
        return RawCommand(
            id=cid,
            blocking=bool(raw.get("blocking", False)),
            commands=tuple(str(c) for c in raw.get("commands", ())),
            note=str(raw.get("note", "")),
            csharp_oneoff=bool(raw.get("csharp_oneoff", False)),
        )
    raise ValueError(f"Unsupported cue kind: {kind!r}")


def _parse_anchor(raw: dict[str, Any] | None) -> Anchor | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("Anchor must be an object or null.")
    kind = raw.get("kind")
    if kind in ("walk", "raw"):
        data = {**raw, "blocking": raw.get("blocking", True)}
        return cast(Anchor, _parse_cue(data))
    if kind == "dialogue":
        return DialogueAnchor(
            style=raw.get("style", "speak"),
            actor=str(raw.get("actor", "$npc")),
            text=str(raw.get("text", "")),
            expression=raw.get("expression"),
            split_texts=tuple(str(s) for s in raw.get("split_texts", ())),
            banner_color=int(raw.get("banner_color", 4)),
        )
    if kind == "pause":
        return PauseAnchor(duration_ms=int(raw.get("duration_ms", 600)), precise=bool(raw.get("precise", False)))
    if kind == "wait_motion":
        tt = raw.get("target_tile")
        return WaitMotionAnchor(
            mode=raw.get("mode", "all"),
            actor=raw.get("actor"),
            target_tile=(int(tt[0]), int(tt[1])) if tt is not None else None,
        )
    if kind == "fade":
        return FadeAnchor(
            direction=raw.get("direction", "to_black"),
            speed=float(raw.get("speed", 0.007)),
            use_fade_unfade=bool(raw.get("use_fade_unfade", False)),
            use_global_fade=bool(raw.get("use_global_fade", True)),
        )
    if kind == "choice":
        quick_opts = []
        for opt in raw.get("quick_options", ()):
            if "beats" in opt:
                beats = tuple(_parse_beat(b) for b in opt.get("beats", ()))
            else:
                # Backward-compat upgrade for early v2.1 drafts using (cues, reply_lines)
                legacy_cues = tuple(_parse_cue(c) for c in opt.get("cues", ()))
                legacy_lines = tuple(_parse_anchor(ln) for ln in opt.get("reply_lines", ()))
                built: list[Beat] = []
                if legacy_lines:
                    built.append(Beat(id=_id(), cues=legacy_cues, anchor=legacy_lines[0]))
                    for extra_line in legacy_lines[1:]:
                        built.append(Beat(id=_id(), anchor=extra_line))
                elif legacy_cues:
                    built.append(Beat(id=_id(), cues=legacy_cues))
                beats = tuple(built)
            quick_opts.append(QuickReplyOption(id=str(opt.get("id") or _id()), label=str(opt.get("label", "")), beats=beats))
        branch_opts = tuple(
            BranchOption(id=str(o.get("id") or _id()), label=str(o.get("label", "")), branch_id=str(o.get("branch_id", "")))
            for o in raw.get("branch_options", ())
        )
        return ChoiceAnchor(
            mode=raw.get("mode", "quick_reply"),
            prompt=str(raw.get("prompt", "")),
            question_key=raw.get("question_key"),
            quick_options=tuple(quick_opts),
            branch_options=branch_opts,
            split_options=tuple(str(s) for s in raw.get("split_options", ())),
            condition_flag_or_answer=str(raw.get("condition_flag_or_answer", "")),
            if_true_branch_id=str(raw.get("if_true_branch_id", "")),
            if_false_branch_id=raw.get("if_false_branch_id"),
        )
    raise ValueError(f"Unsupported anchor kind: {kind!r}")


def _parse_beat(raw: dict[str, Any]) -> Beat:
    return Beat(
        id=str(raw.get("id") or _id()),
        label=str(raw.get("label", "")),
        cues=tuple(_parse_cue(c) for c in raw.get("cues", ())),
        anchor=_parse_anchor(raw.get("anchor")),
    )


def _parse_scene_cut(raw: dict[str, Any]) -> SceneCut:
    mr = raw.get("map_ref") or {}
    ti = raw.get("transition_in") or {}
    cs = raw.get("camera_start") or {}
    am = raw.get("ambient_mood") or {}
    pan = ti.get("pan_during_fade_in")
    argb = am.get("ambient_rgb")
    return SceneCut(
        id=str(raw.get("id") or _id()),
        name=str(raw.get("name", "Opening scene")),
        map_ref=MapRef(
            kind=mr.get("kind", "vanilla"),
            target_id=str(mr.get("target_id", "Town")),
            season_override=mr.get("season_override"),
        ),
        transition_in=SceneTransition(
            kind=ti.get("kind", "black_reveal"),
            fade_out_speed=float(ti.get("fade_out_speed", 0.007)),
            fade_in_speed=float(ti.get("fade_in_speed", 0.007)),
            pan_during_fade_in=(int(pan[0]), int(pan[1]), int(pan[2])) if pan is not None else None,
        ),
        music=str(raw.get("music", "continue")),
        camera_start=CameraStart(
            mode=cs.get("mode", "actor"),
            x=int(cs.get("x", 32)),
            y=int(cs.get("y", 62)),
            actor=str(cs.get("actor", "$npc")),
            clamp=bool(cs.get("clamp", True)),
        ),
        ambient_mood=AmbientMood(
            lighting_mode=am.get("lighting_mode", "natural"),
            tint_hex=str(am.get("tint_hex", "#FFFFFF")),
            darkness=float(am.get("darkness", 0.0)),
            bg_color_hex=am.get("bg_color_hex"),
            ambient_rgb=(int(argb[0]), int(argb[1]), int(argb[2])) if argb is not None else None,
        ),
        actors=tuple(
            ActorPlacement(
                id=str(a.get("id") or _id()),
                actor_id=str(a.get("actor_id", "$npc")),
                override_name=str(a.get("override_name", "")),
                x=int(a.get("x", 32)),
                y=int(a.get("y", 62)),
                facing=int(a.get("facing", 2)),
                offstage=bool(a.get("offstage", False)),
                outfit_id=a.get("outfit_id"),
                initial_pose_frame=int(a["initial_pose_frame"]) if a.get("initial_pose_frame") is not None else None,
                initial_clip_id=a.get("initial_clip_id"),
                pixel_offset=(int(a.get("pixel_offset", (0, 0))[0]), int(a.get("pixel_offset", (0, 0))[1])),
                hide_shadow=bool(a.get("hide_shadow", False)),
                swimming=bool(a.get("swimming", False)),
            )
            for a in raw.get("actors", ())
        ),
        initial_props=tuple(
            InitialPropPlacement(
                instance_id=str(p.get("instance_id") or _id()),
                prop_asset_id=p.get("prop_asset_id"),
                item_id=p.get("item_id"),
                big_craftable_id=p.get("big_craftable_id"),
                lantern_radius=int(p["lantern_radius"]) if p.get("lantern_radius") is not None else None,
                x=float(p.get("x", 0.0)),
                y=float(p.get("y", 0.0)),
                depth_mode=p.get("depth_mode", "y_sort"),
                color_hex=p.get("color_hex"),
                flip=bool(p.get("flip", False)),
            )
            for p in raw.get("initial_props", ())
        ),
        tile_overrides=tuple(
            TileOverride(
                layer=t.get("layer", "Buildings"),
                x=int(t.get("x", 0)),
                y=int(t.get("y", 0)),
                action=t.get("action", "set"),
                tile_index=int(t.get("tile_index", 0)),
                tilesheet_id=t.get("tilesheet_id"),
            )
            for t in raw.get("tile_overrides", ())
        ),
        invisible_rects=tuple(
            TileRect(x=int(r["x"]), y=int(r["y"]), width=int(r.get("width", 1)), height=int(r.get("height", 1)))
            for r in raw.get("invisible_rects", ())
        ),
        beats=tuple(_parse_beat(b) for b in raw.get("beats", ())),
    )


def _parse_end_behavior(raw: dict[str, Any] | None) -> EndBehavior:
    raw = raw or {}
    return EndBehavior(
        kind=raw.get("kind", "standard"),
        actor=str(raw.get("actor", "$npc")),
        dialogue=str(raw.get("dialogue", "")),
        x=int(raw.get("x", 0)),
        y=int(raw.get("y", 0)),
        return_location=raw.get("return_location"),
    )


def _parse_aftermath(raw: dict[str, Any] | None) -> EventAftermath:
    raw = raw or {}
    return EventAftermath(
        friendship_deltas=tuple(
            FriendshipDelta(actor=str(f.get("actor", "$npc")), amount=int(f.get("amount", 25)))
            for f in raw.get("friendship_deltas", ())
        ),
        items=tuple(
            ItemGrant(
                item_id=str(it["item_id"]),
                count=int(it.get("count", 1)),
                quality=int(it.get("quality", 0)),
                hold_above_head=bool(it.get("hold_above_head", True)),
            )
            for it in raw.get("items", ())
        ),
        mail_tomorrow=tuple(str(m) for m in raw.get("mail_tomorrow", ())),
        mail_today=tuple(str(m) for m in raw.get("mail_today", ())),
        flags_to_set=tuple(str(m) for m in raw.get("flags_to_set", ())),
        conversation_topics=tuple(
            ConversationTopicGrant(topic_id=str(t["topic_id"]), days=int(t.get("days", 4)))
            for t in raw.get("conversation_topics", ())
        ),
        quests=tuple(str(q) for q in raw.get("quests", ())),
        custom_trigger_actions=tuple(str(a) for a in raw.get("custom_trigger_actions", ())),
    )


def parse_event(
    raw: StoryEvent | dict[str, Any],
    *,
    world: dict[str, Any] | None = None,
    character: dict[str, Any] | None = None,
) -> StoryEvent:
    """Boundary parser: converts a v2 dict into StoryEvent or auto-migrates a v1 event dict."""
    if isinstance(raw, StoryEvent):
        return raw
    if not isinstance(raw, dict):
        raise ValueError("Event record must be a JSON object or StoryEvent.")
    if raw.get("schema_version") != 2:
        from .story_migration import migrate_v1_event_to_v2
        return migrate_v1_event_to_v2(raw, world=world, character=character)
    tr = raw.get("trigger") or {}
    notes_raw = raw.get("notes") or {}
    branches_out: dict[str, ChoiceBranch] = {}
    for bid, braw in (raw.get("branches") or {}).items():
        segs: list[Beat | SceneCut] = []
        for sraw in braw.get("segments", ()):
            if sraw.get("segment_kind") == "scene_cut" or "map_ref" in sraw:
                segs.append(_parse_scene_cut(sraw))
            else:
                segs.append(_parse_beat(sraw))
        branches_out[str(bid)] = ChoiceBranch(
            id=str(braw.get("id") or bid),
            name=str(braw.get("name", bid)),
            segments=tuple(segs),
            rejoin=bool(braw.get("rejoin", False)),
            end_behavior=_parse_end_behavior(braw.get("end_behavior")),
            aftermath=_parse_aftermath(braw.get("aftermath")),
        )
    return StoryEvent(
        id=str(raw.get("id") or _id()),
        schema_version=2,
        name=str(raw.get("name", "New event")),
        game_event_slug=str(raw.get("game_event_slug", "")),
        category=raw.get("category", "heart"),
        hearts=int(raw["hearts"]) if raw.get("hearts") is not None else None,
        status=raw.get("status", "draft"),
        trigger_location=str(raw.get("trigger_location", "Town")),
        trigger=EventTrigger(
            min_hearts=int(tr["min_hearts"]) if tr.get("min_hearts") is not None else None,
            max_hearts=int(tr["max_hearts"]) if tr.get("max_hearts") is not None else None,
            min_friendship_points=int(tr["min_friendship_points"]) if tr.get("min_friendship_points") is not None else None,
            extra_npc_friendships=tuple((str(pair[0]), int(pair[1])) for pair in tr.get("extra_npc_friendships", ())),
            time_start=int(tr.get("time_start", 600)),
            time_end=int(tr.get("time_end", 2400)),
            seasons=tuple(tr.get("seasons", ())),
            weathers=tuple(tr.get("weathers", ("any",))),
            weekdays=tuple(tr.get("weekdays", ())),
            relationship=tr.get("relationship", "any"),
            not_spouse_npcs=tuple(str(n) for n in tr.get("not_spouse_npcs", ())),
            min_house_upgrade=int(tr.get("min_house_upgrade", 0)),
            min_year=int(tr["min_year"]) if tr.get("min_year") is not None else None,
            max_year=int(tr["max_year"]) if tr.get("max_year") is not None else None,
            min_money=int(tr.get("min_money", 0)),
            require_spouse_bed=bool(tr.get("require_spouse_bed", False)),
            no_festival_within_days=int(tr["no_festival_within_days"]) if tr.get("no_festival_within_days") is not None else None,
            require_npc_present=bool(tr.get("require_npc_present", False)),
            required_npcs_present=tuple(str(n) for n in tr.get("required_npcs_present", ())),
            required_npcs_visible=tuple(str(n) for n in tr.get("required_npcs_visible", ())),
            exclude_festivals=bool(tr.get("exclude_festivals", True)),
            exclude_passive_festivals=tuple(str(f) for f in tr.get("exclude_passive_festivals", ())),
            prerequisite_event_ids=tuple(str(e) for e in tr.get("prerequisite_event_ids", ())),
            excluded_event_ids=tuple(str(e) for e in tr.get("excluded_event_ids", ())),
            required_mail_ids=tuple(str(m) for m in tr.get("required_mail_ids", ())),
            excluded_mail_ids=tuple(str(m) for m in tr.get("excluded_mail_ids", ())),
            required_conversation_topics=tuple(str(c) for c in tr.get("required_conversation_topics", ())),
            excluded_conversation_topics=tuple(str(c) for c in tr.get("excluded_conversation_topics", ())),
            required_item_id=str(tr.get("required_item_id", "")),
            min_free_inventory_slots=int(tr.get("min_free_inventory_slots", 0)),
            entry_tiles=tuple((int(pt[0]), int(pt[1])) for pt in tr.get("entry_tiles", ())),
            chance=float(tr["chance"]) if tr.get("chance") is not None else None,
            repeat=tr.get("repeat", "once"),
            custom_gsq=tuple(str(q) for q in tr.get("custom_gsq", ())),
            raw_preconditions=tuple(str(p) for p in tr.get("raw_preconditions", ())),
        ),
        scenes=tuple(_parse_scene_cut(c) for c in raw.get("scenes", ())),
        branches=branches_out,
        end_behavior=_parse_end_behavior(raw.get("end_behavior")),
        aftermath=_parse_aftermath(raw.get("aftermath")),
        skippable=bool(raw.get("skippable", True)),
        skip_after_intro=bool(raw.get("skip_after_intro", False)),
        notes=StoryNotes(
            premise=str(notes_raw.get("premise", "")),
            conflict=str(notes_raw.get("conflict", "")),
            outcome=str(notes_raw.get("outcome", "")),
            description=str(notes_raw.get("description", "")),
            aftermath_notes=str(notes_raw.get("aftermath_notes", "")),
        ),
        planned_effects=tuple(copy.deepcopy(raw.get("planned_effects", ()))),
        vanilla_source=copy.deepcopy(raw.get("vanilla_source")),
        extra=copy.deepcopy(raw.get("extra", {})),
    )


def v2_event_structure_issues(record: Any) -> list[dict[str, str]]:
    """Bounded structural validation for a serialized v2 StoryEvent dict."""
    issues: list[dict[str, str]] = []

    def add(field_path: str, message: str) -> None:
        issues.append({"level": "error", "field": field_path, "message": message})

    if isinstance(record, StoryEvent):
        record = serialize_event(record)
    if not isinstance(record, dict):
        add("", "Each story record must be an object.")
        return issues
    if record.get("schema_version") != 2:
        add("schema_version", "Expected v2 story event schema_version 2.")
        return issues
    eid = record.get("id")
    if not isinstance(eid, str) or not eid or not _valid_text(eid, 100):
        add("id", "Each story record needs a nonempty text ID of at most 100 characters.")
    if "name" in record and not _valid_text(record["name"], 100):
        add("name", "Enter valid text of at most 100 characters.")
    slug = record.get("game_event_slug", "")
    if not isinstance(slug, str) or (slug and not _EVENT_SLUG.fullmatch(slug)):
        add("game_event_slug", "Event slug must use 1-64 ASCII letters, digits, or underscores.")
    if "category" in record and record["category"] not in EVENT_CATEGORIES:
        add("category", "Choose a supported event category.")
    if "status" in record and record["status"] not in EVENT_STATUSES:
        add("status", "Choose draft or ready.")
    hearts = record.get("hearts")
    if hearts is not None and (type(hearts) is not int or not 0 <= hearts <= 14):
        add("hearts", "Enter a whole number of hearts from 0 to 14, or null.")
    if "trigger_location" in record and not _valid_text(record["trigger_location"], 80):
        add("trigger_location", "Enter a map ID of at most 80 characters.")
    trigger = record.get("trigger", {})
    if not isinstance(trigger, dict):
        add("trigger", "Trigger must be an object.")
    else:
        for field_name in ("time_start", "time_end"):
            if field_name in trigger:
                val = trigger[field_name]
                if type(val) is not int or not MIN_EVENT_TIME <= val <= MAX_EVENT_TIME:
                    add(f"trigger.{field_name}", f"Enter a whole number time from {MIN_EVENT_TIME} to {MAX_EVENT_TIME}.")
        if "relationship" in trigger and trigger["relationship"] not in RELATIONSHIP_GATES:
            add("trigger.relationship", "Choose a supported relationship gate.")
        if "repeat" in trigger and trigger["repeat"] not in ("once", "daily"):
            add("trigger.repeat", "Choose once or daily.")
        if "min_house_upgrade" in trigger:
            val = trigger["min_house_upgrade"]
            if type(val) is not int or not 0 <= val <= 3:
                add("trigger.min_house_upgrade", "Enter a whole number from 0 to 3.")
    scenes = record.get("scenes", [])
    if not isinstance(scenes, list) or len(scenes) > 32:
        add("scenes", "Use a list with up to 32 scene cuts.")
    else:
        for idx, cut in enumerate(scenes):
            if not isinstance(cut, dict):
                add(f"scenes.{idx}", "Each scene cut must be an object.")
                continue
            actors = cut.get("actors", [])
            if not isinstance(actors, list) or len(actors) > MAX_ACTORS_PER_CUT:
                add(f"scenes.{idx}.actors", f"Use a list with up to {MAX_ACTORS_PER_CUT} actors per scene.")
            beats = cut.get("beats", [])
            if not isinstance(beats, list) or len(beats) > 2000:
                add(f"scenes.{idx}.beats", "Use a list with up to 2000 beats per scene.")
    branches = record.get("branches", {})
    if not isinstance(branches, dict) or len(branches) > 128:
        add("branches", "Branches must be an object with up to 128 branches.")
    if not issues:
        try:
            parse_event(record)
        except (ValueError, TypeError, KeyError) as exc:
            add("", f"Invalid v2 event payload: {exc}")
    return issues


def new_actor(name="$npc"):
    return {"id": _id(), "name": name, "x": 32, "y": 62, "facing": 2}


def new_beat(kind="dialogue"):
    if kind not in BEAT_KINDS:
        raise ValueError("Choose a supported scene beat.")
    result = {"id": _id(), "kind": kind, "actor": "$npc", "text": "", "x": 0,
              "y": 0, "facing": 2, "duration": 500, "amount": 25, "emote": 20}
    if kind == "choice":
        result["choices"] = [{"id": _id(), "label": "", "text": "", "friendship": 0} for _ in range(2)]
    return result


def _event_story():
    return {"stage": "idea", "premise": "", "conflict": "", "outcome": "",
            "relationship_id": "", "previous_event_id": "", "season": "any",
            "weather": "any", "time_start": 600, "time_end": 2400,
            "music": "none", "actors": [], "beats": [], "relationship": "any",
            "min_house_upgrade": 0, "repeat": "once", "arc_ids": [], "player_role": "",
            "before": "", "after": "", "motif": "", "aftermath_notes": "", "planned_effects": []}


def _relationship_story():
    return {"stage": "idea", "desire": "", "tension": "", "progression": "",
            "resolution": "", "target": "farmer", "kind": "relationship", "independent_desire": "",
            "boundaries": "", "motif": "", "friendship_payoff": "", "dating": "", "married": ""}


def new_planned_effect(description=""):
    """An explicit unimplemented promise; never compiled as a game command."""
    return {"id": _id(), "description": description, "resolution": "pending"}


def normalize_event(record):
    """Add editor defaults to a copy while preserving all extension metadata (supports v1 & v2)."""
    if isinstance(record, StoryEvent):
        return serialize_event(record)
    if isinstance(record, dict) and record.get("schema_version") == 2:
        try:
            return serialize_event(parse_event(record))
        except (ValueError, TypeError, KeyError):
            return copy.deepcopy(record)
    result = {"id": _id(), "name": "New event", "hearts": 2,
              "location": "Town", "description": "", **copy.deepcopy(record)}
    if isinstance(result.get("story", {}), dict):
        result["story"] = {**_event_story(), **result.get("story", {})}
        for collection, factory in (("actors", new_actor), ("beats", new_beat),
                                    ("planned_effects", new_planned_effect)):
            entries = result["story"][collection]
            if isinstance(entries, list):
                normalized = []
                for entry in entries:
                    if isinstance(entry, dict):
                        item = {**factory(), **entry}
                        if collection != "planned_effects" and isinstance(item.get("facing"), str) and item["facing"] in FACING:
                            item["facing"] = FACING[item["facing"]]
                        normalized.append(item)
                    else:
                        normalized.append(entry)
                result["story"][collection] = normalized
    return result


def normalize_relationship(record):
    result = {"id": _id(), "name": "", "relation": "Friend", "description": "",
              **copy.deepcopy(record)}
    if isinstance(result.get("story", {}), dict):
        result["story"] = {**_relationship_story(), **result.get("story", {})}
    return result


def new_event(character=None, template="blank"):
    if template not in EVENT_TEMPLATES:
        raise ValueError("Choose a supported event template.")
    character = character or {}
    result = normalize_event({})
    result["location"] = character.get("home_map") or "Town"
    npc = new_actor()
    npc.update(x=character.get("home_x", 32), y=character.get("home_y", 62))
    farmer = new_actor("farmer")
    farmer.update(x=npc["x"], y=min(1000, npc["y"] + 2), facing=0)
    result["story"]["actors"] = [npc, farmer]
    templates = {
        "first_meeting": ("A small beginning", "An everyday encounter reveals an unexpected side of them.",
                          "They are hesitant to let someone new into their routine.",
                          "A small act of kindness opens the door to friendship."),
        "conflict": ("A fault line", "Something they care about is put at risk.",
                     "Two people want the same thing for different reasons.",
                     "An honest disagreement changes what they understand about each other."),
        "reconciliation": ("Finding common ground", "They meet again after a difficult moment.",
                           "Pride makes it hard to say what they really need.",
                           "They make one concrete promise and take a step toward trust."),
        "shared_activity": ("Something we can share", "Give the farmer a part in an activity the NPC enjoys.",
                            "What makes their ways of participating different?",
                            "Show what they can do together that neither expected."),
        "private_side": ("An invitation inside", "The NPC chooses to share a habit, place, or private interest.",
                         "What permission matters before the farmer joins in?",
                         "Show what the farmer now understands about them."),
        "boundary": ("Room to be ourselves", "A small situation makes a personal boundary visible.",
                     "What does the NPC need the farmer to understand?",
                     "Let respect or disagreement have a deliberate response."),
        "help_with_cost": ("A part we can play", "The NPC chooses what help to request.",
                           "What limit makes the support a meaningful decision?",
                           "The NPC takes the next step on their own terms."),
        "public_step": ("A moment to share", "The NPC shares work, a skill, or a contribution with others.",
                        "What makes this public step matter to this person?",
                        "Show their response to being seen by the community."),
        "remembered_preference": ("You remembered", "An earlier preference returns in a specific gesture.",
                                  "What should happen if the earlier answer was never given?",
                                  "Make attention visible without ranking the player's tastes."),
        "mutual_invitation": ("An invitation for two", "The NPC offers a specific way to spend time together.",
                              "How can the farmer accept, decline, or ask for more time?",
                              "Give each supported response a considered ending."),
        "life_together": ("Our ordinary day", "Build a shared ritual around two independent lives.",
                          "What space or time does each person need?",
                          "Show how they make room for each other in everyday life."),
    }
    if template != "blank":
        name, premise, conflict, outcome = templates[template]
        result["name"] = name
        result["story"].update(stage="outline", premise=premise, conflict=conflict, outcome=outcome)
        result["story"]["beats"] = [new_beat()]
        if template == "remembered_preference":
            result["story"]["planned_effects"] = [new_planned_effect(
                "Remember an earlier player preference and select its later callback. Persistent choices "
                "are not supported yet; explicitly omit this effect or keep the scene as a draft.")]
    return result


def new_relationship():
    return normalize_relationship({})


def relationship_events(relationship, character=None):
    """Plan a linked four-scene arc; repeated calls reuse existing milestones."""
    relation = normalize_relationship(relationship)
    character = character or {}
    existing = {item.get("id"): item for item in character.get("events", []) if isinstance(item, dict)}
    result = []
    previous = ""
    for hearts, label, field_name in ((2, "First connection", "desire"), (4, "Friction", "tension"),
                                      (6, "A turning point", "progression"), (8, "A new understanding", "resolution")):
        event_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"pixelheart:relationship:{relation['id']}:{hearts}"))
        if event_id in existing:
            event = normalize_event(existing[event_id])
        else:
            event = new_event(character)
            event.update(id=event_id, name=f"{relation['name'] or 'Relationship'} · {label}", hearts=hearts)
            event["name"] = event["name"][:100]
            event["description"] = relation.get("description", "")
            event["story"].update(stage="outline", relationship_id=relation["id"], previous_event_id=previous,
                                   premise=relation["story"].get(field_name, ""),
                                   conflict=relation["story"].get("tension", ""),
                                   outcome=relation["story"].get("resolution", "") if hearts == 8 else "")
            target = relation["story"].get("target", "farmer")
            if target and target != "farmer" and target not in ("$npc", character.get("internal_name")):
                actor = new_actor(target)
                actor.update(x=min(1000, event["story"]["actors"][0]["x"] + 2), facing=3)
                event["story"]["actors"].append(actor)
        result.append(event)
        previous = event_id
    return result


def structure_issues(record, kind="events"):
    """Validate bounded, typed authoring data without requiring completeness (v1 & v2)."""
    if kind == "events" and is_v2_event(record):
        return v2_event_structure_issues(record)
    issues = []

    def add(field_name, message):
        issues.append({"level": "error", "field": field_name, "message": message})

    def text(obj, field_name, limit, prefix=""):
        if field_name in obj and not _valid_text(obj[field_name], limit):
            add(prefix + field_name, f"Enter valid Unicode text of at most {limit} characters without null characters.")

    def integer(obj, field_name, low, high, prefix=""):
        if field_name in obj and (type(obj[field_name]) is not int or not low <= obj[field_name] <= high):
            add(prefix + field_name, f"Enter a whole number from {low} to {high}.")

    def choice(obj, field_name, choices, prefix=""):
        if field_name in obj and (not isinstance(obj[field_name], str) or obj[field_name] not in choices):
            add(prefix + field_name, "Choose one of: " + ", ".join(choices) + ".")

    if not isinstance(record, dict):
        add("", "Each story record must be an object.")
        return issues
    text(record, "id", 100)
    if "id" in record and not record["id"]:
        add("id", "Each story record needs a nonempty ID.")
    text(record, "name", 100 if kind == "events" else 80)
    text(record, "description", 8000 if kind == "events" else 2000)
    if kind == "events":
        text(record, "location", 80)
        integer(record, "hearts", 0, 14)
    else:
        text(record, "relation", 80)
    if "story" not in record:
        return issues
    story = record["story"]
    if not isinstance(story, dict):
        add("story", "Story development must be an object.")
        return issues
    choice(story, "stage", EVENT_STAGES if kind == "events" else RELATIONSHIP_STAGES, "story.")
    if kind == "relationships":
        for field_name in ("desire", "tension", "progression", "resolution", "independent_desire",
                           "boundaries", "motif", "friendship_payoff", "dating", "married"):
            text(story, field_name, 8000, "story.")
        choice(story, "kind", ("relationship", "personal"), "story.")
        text(story, "target", 192, "story.")
        return issues
    for field_name in ("premise", "conflict", "outcome", "player_role", "before", "after", "motif", "aftermath_notes"):
        text(story, field_name, 8000, "story.")
    arc_ids = story.get("arc_ids", [])
    if not isinstance(arc_ids, list) or len(arc_ids) > 100:
        add("story.arc_ids", "Use a list with up to 100 arc IDs.")
    else:
        seen = set()
        for index, value in enumerate(arc_ids):
            path = f"story.arc_ids.{index}"
            if not value or not _valid_text(value, 100):
                add(path, "Choose an arc with a nonempty text ID of at most 100 characters.")
            elif value in seen:
                add(path, "Link each arc only once.")
            else:
                seen.add(value)
    effects = story.get("planned_effects", [])
    if not isinstance(effects, list) or len(effects) > 100:
        add("story.planned_effects", "Use a list with up to 100 planned effects.")
    else:
        seen = set()
        for index, effect in enumerate(effects):
            path = f"story.planned_effects.{index}."
            if not isinstance(effect, dict):
                add(path[:-1], "Each planned effect must be an object.")
                continue
            text(effect, "id", 100, path)
            text(effect, "description", 8000, path)
            choice(effect, "resolution", ("pending", "omitted"), path)
            if "id" in effect:
                value = effect["id"]
                if not isinstance(value, str) or not value or value in seen:
                    add(path + "id", "Each planned effect needs a unique nonempty text ID.")
                else:
                    seen.add(value)
    for field_name in ("relationship_id", "previous_event_id", "music"):
        text(story, field_name, 100, "story.")
    choice(story, "season", ("any", "spring", "summer", "fall", "winter"), "story.")
    choice(story, "weather", ("any", "sunny", "rainy"), "story.")
    choice(story, "relationship", ("any", "unmarried", "dating", "married"), "story.")
    choice(story, "repeat", ("once", "daily"), "story.")
    integer(story, "min_house_upgrade", 0, 3, "story.")
    for field_name in ("time_start", "time_end"):
        integer(story, field_name, MIN_EVENT_TIME, MAX_EVENT_TIME, "story.")
    for collection, limit in (("actors", 16), ("beats", 200)):
        entries = story.get(collection, [])
        if not isinstance(entries, list) or len(entries) > limit:
            add(f"story.{collection}", f"Use a list with up to {limit} {collection}.")
            continue
        seen = set()
        for index, entry in enumerate(entries):
            prefix = f"story.{collection}.{index}."
            if not isinstance(entry, dict):
                add(prefix[:-1], "Each entry must be an object.")
                continue
            text(entry, "id", 100, prefix)
            if "id" in entry:
                if not isinstance(entry["id"], str) or not entry["id"] or entry["id"] in seen:
                    add(prefix + "id", "Each entry needs a unique nonempty text ID.")
                elif len(entry["id"]) <= 100:
                    seen.add(entry["id"])
            if collection == "actors":
                text(entry, "name", 192, prefix)
                for field_name in ("x", "y"):
                    integer(entry, field_name, 0, 1000, prefix)
            else:
                choice(entry, "kind", BEAT_KINDS, prefix)
                text(entry, "actor", 192, prefix)
                text(entry, "text", 8000, prefix)
                for field_name in ("x", "y"):
                    integer(entry, field_name, -100, 100, prefix)
                integer(entry, "duration", 1, 60000, prefix)
                integer(entry, "amount", -1000, 1000, prefix)
                integer(entry, "emote", 0, 100, prefix)
                if entry.get("kind") == "choice":
                    options = entry.get("choices", [])
                    if not isinstance(options, list) or len(options) > 2:
                        add(prefix + "choices", "A choice has two outcomes.")
                    else:
                        for option_index, option in enumerate(options):
                            option_prefix = f"{prefix}choices.{option_index}."
                            if not isinstance(option, dict):
                                add(option_prefix[:-1], "Each choice outcome must be an object.")
                                continue
                            for field_name, maximum in (("id", 100), ("label", 200), ("text", 8000)):
                                text(option, field_name, maximum, option_prefix)
                            integer(option, "friendship", -1000, 1000, option_prefix)
            facing = entry.get("facing", 2)
            if not ((type(facing) is int and facing in range(4)) or (isinstance(facing, str) and facing in FACING)):
                add(prefix + "facing", "Choose up, right, down, or left.")
    return issues


def game_namespace(character):
    return "MeetCute" if character.get("game_namespace") == "MeetCute" else "Pixelheart"


def exported_mod_id(character):
    internal = str(character.get("internal_name", "")).strip()
    suffix = hashlib.sha256(str(character.get("id") or internal).encode()).hexdigest()[:10]
    return f"{game_namespace(character)}.{internal}_{suffix}"


def exported_npc_id(character):
    internal = str(character.get("internal_name", "")).strip()
    return f"{exported_mod_id(character)}_{internal}"


def event_game_id(event, character):
    """A stable, mod-namespaced game identity independent of title and ordering."""
    if isinstance(event, StoryEvent):
        if event.game_event_slug:
            return "{{ModId}}_" + event.game_event_slug
        value = event.id
    else:
        slug = event.get("game_event_slug", "") if isinstance(event, dict) else ""
        if slug:
            return "{{ModId}}_" + slug
        value = str(event.get("id") or "") if isinstance(event, dict) else ""
    identity = str(character.get("id") or character.get("internal_name") or "")
    suffix = hashlib.sha256((identity + "\x00" + value).encode()).hexdigest()[:24]
    return "{{ModId}}_story_" + suffix


def _actor_name(name, character, npc_id=None):
    if name in ("$npc", character.get("internal_name"), exported_npc_id(character)):
        return npc_id or exported_npc_id(character)
    return name


def _is_ready_event(record) -> bool:
    if isinstance(record, StoryEvent):
        return record.status == "ready"
    if isinstance(record, dict):
        if record.get("schema_version") == 2:
            return record.get("status") == "ready"
        return isinstance(record.get("story"), dict) and record["story"].get("stage") == "ready"
    return False


def _is_daily_event(record) -> bool:
    if isinstance(record, StoryEvent):
        return record.trigger.repeat == "daily"
    if isinstance(record, dict):
        if record.get("schema_version") == 2:
            tr = record.get("trigger")
            return isinstance(tr, dict) and tr.get("repeat", "once") == "daily"
        return isinstance(record.get("story"), dict) and record["story"].get("repeat", "once") == "daily"
    return False


def event_issues(event, character=None, *, event_assets=None):
    """Return readiness issues relative to one event, including dependencies (v1 & v2)."""
    if is_v2_event(event):
        structural = v2_event_structure_issues(event)
        if structural:
            return structural
        from .story_compiler import validate_event
        ev_obj = parse_event(event)
        readiness = validate_event(ev_obj, event_assets, character=character)
        return [
            {
                "level": item.level,
                "field": item.field,
                "message": item.message,
                "code": item.code,
                **({"fix_action": {
                    "kind": item.fix_action.kind,
                    "label": item.fix_action.label,
                    "target_field": item.fix_action.target_field,
                    "params": dict(item.fix_action.params),
                }} if item.fix_action is not None else {}),
            }
            for item in readiness.issues
        ]

    character = character or {}
    issues = structure_issues(event)
    if issues:
        return issues
    record = normalize_event(event)
    story = record["story"]

    def add(field_name, message, level="error"):
        issues.append({"level": level, "field": field_name, "message": message})

    if not isinstance(event.get("id"), str) or not event["id"].strip():
        add("id", "Save this event with a stable ID before making it playable.")
    if not record["name"].strip():
        add("name", "Give this event a title.")
    for index, effect in enumerate(story["planned_effects"]):
        if effect["resolution"] == "pending":
            label = effect["description"].strip() or "Untitled planned effect"
            add(f"story.planned_effects.{index}.resolution",
                f"{label[:160]}: this planned effect is not implemented. Explicitly omit it from this playable "
                "version, remove the note after implementing it with supported mechanics, or keep the scene as a draft.")
    relationships = character.get("relationships", [])
    relation_ids = {row.get("id") for row in relationships if isinstance(row, dict) and isinstance(row.get("id"), str)} if isinstance(relationships, list) else set()
    for index, arc_id in enumerate(story["arc_ids"]):
        if arc_id not in relation_ids:
            add(f"story.arc_ids.{index}", "The planning arc was removed or cannot be found.",
                "error" if story["stage"] == "ready" else "warning")
    if character.get("romanceable") is False and record["hearts"] > 10:
        add("hearts", "A villager who cannot be romanced cannot reach 11 hearts. Choose 0–10 hearts, or enable romance.")
    if character.get("romanceable") is False and story["relationship"] in ("dating", "married"):
        add("story.relationship", "Enable romance before requiring dating or marriage, or choose Any relationship.")
    if story["repeat"] == "daily":
        add("story.repeat", "This scene can play again after each new day or save reload. Players need Event Repeater 6.5.8 or later; friendship effects can be earned on every repeat.", "warning")
    if not _MAP.fullmatch(record["location"]):
        add("location", "Use the exact map ID, with letters, numbers, underscores, dots, or hyphens.")
    if not _MUSIC.fullmatch(story["music"]):
        add("story.music", "Use a music cue ID, 'none', or 'continue'.")
    for field_name in ("time_start", "time_end"):
        value = story[field_name]
        if value % 100 >= 60 or value % 10:
            add("story." + field_name, "Use ten-minute times from 05:00 through 26:00.")
    if story["time_start"] >= story["time_end"]:
        add("story.time_end", "The end time must be after the start time.")
    names = {}
    for index, actor in enumerate(story["actors"]):
        resolved = _actor_name(actor["name"], character)
        if not _IDENTIFIER.fullmatch(resolved):
            add(f"story.actors.{index}.name", "Use $npc, farmer, or an NPC's exact internal ID.")
        elif resolved in names:
            add(f"story.actors.{index}.name", "Each actor may appear only once in the scene.")
        names[resolved] = actor
    if exported_npc_id(character) not in names:
        add("story.actors", "Add your NPC ($npc) to the scene cast.")
    if "farmer" not in names:
        add("story.actors", "Add farmer to set the player's starting position.")
    if not story["beats"]:
        add("story.beats", "Add at least one scene beat before marking this event ready.")

    positions = {name: [actor["x"], actor["y"]] for name, actor in names.items()}
    for index, beat in enumerate(story["beats"]):
        prefix = f"story.beats.{index}."
        kind = beat["kind"]
        actor = _actor_name(beat["actor"], character)
        if kind != "pause" and actor not in names:
            add(prefix + "actor", "Choose an actor who is present in this scene.")
        if kind == "dialogue":
            if not beat["text"].strip():
                add(prefix + "text", "Write the dialogue for this beat.")
            elif "/" in beat["text"]:
                add(prefix + "text", "Remove '/' from this line (Stardew uses '/' to separate event commands).")
            elif any(value in beat["text"] for value in ('"', "\\", "{{", "}}")) or any(ord(ch) < 32 and ch not in "\r\n\t" for ch in beat["text"]):
                add(prefix + "text", "Use curly quotation marks (“ ”) and plain dialogue; backslashes and Content Patcher tokens are not supported.")
            elif any(tag not in {"h", "s", "a", "u", "l", "b"} and not tag.isdecimal()
                     for tag in re.findall(r"\$([A-Za-z]+|[0-9]+)", beat["text"])):
                add(prefix + "text", "Use expression tags ($h, $s, $a, $u, $l, or a portrait number) and #$b# line breaks; advanced dialogue commands are not supported in scene beats.")
            elif actor == "farmer" and re.search(r"\$(?:[hsulab]|[0-9]+)", beat["text"].replace("#$b#", "")):
                add(prefix + "text", "Farmer narration boxes have no portrait; remove portrait expression tags ($h, $s, $a, $u, $l, or $0–$15).")
            elif re.search(r"%(?:fork|revealtaste)", beat["text"], re.IGNORECASE) or "[" in beat["text"] or "]" in beat["text"]:
                add(prefix + "text", "Scene dialogue cannot grant bracketed items, reveal gift tastes, or fork events. Use plain words and expression tags.")
            elif any(match.end() < len(beat["text"]) and beat["text"][match.end()] not in "#\r\n"
                     for match in re.finditer(r"\$[0-9]+", beat["text"])):
                add(prefix + "text", "Put numeric portrait tags at the end of a line, before # or a line break. Mail-state commands are not supported.")
        elif kind == "emote" and beat["emote"] not in EMOTES:
            add(prefix + "emote", "Choose a supported emote ID: " + ", ".join(map(str, EMOTES)) + ".")
        elif kind == "move":
            if (beat["x"] == 0) == (beat["y"] == 0):
                add(prefix + "x", "Move along one axis at a time; set exactly one tile offset to zero.")
            elif actor in positions:
                positions[actor][0] += beat["x"]
                positions[actor][1] += beat["y"]
                if any(not 0 <= value <= 1000 for value in positions[actor]):
                    add(prefix + "x", "This move leaves the supported map tile range (0–1000).")
        elif kind == "friendship" and actor == "farmer":
            add(prefix + "actor", "Friendship points belong to an NPC; choose $npc or another NPC.")
        elif kind == "choice":
            if index != len(story["beats"]) - 1:
                add(prefix + "kind", "Place the choice at the end of the scene. Each answer has its own closing response and friendship effect.")
            if actor == "farmer":
                add(prefix + "actor", "Choose the NPC who responds to the player's answer.")
            if not beat["text"].strip():
                add(prefix + "text", "Write one plain question without quotation marks, line breaks, or dialogue commands.")
            elif "/" in beat["text"]:
                add(prefix + "text", "Remove '/' from this line (Stardew uses '/' to separate event commands).")
            elif any(char in beat["text"] for char in ('"', "\\", "#", "$", "\n", "\r", "{{", "}}")):
                add(prefix + "text", "Write one plain question without quotation marks, line breaks, or dialogue commands.")
            options = beat.get("choices", [])
            if len(options) != 2:
                add(prefix + "choices", "Write exactly two answers and their outcomes.")
            for option_index, option in enumerate(options):
                option_prefix = f"{prefix}choices.{option_index}."
                answer = option.get("label", "")
                if not answer.strip():
                    add(option_prefix + "label", "Write a plain player answer without quotation marks, line breaks, or dialogue commands.")
                elif "/" in answer:
                    add(option_prefix + "label", "Remove '/' from this line (Stardew uses '/' to separate event commands).")
                elif any(char in answer for char in ('"', "\\", "#", "$", "\n", "\r", "{{", "}}")):
                    add(option_prefix + "label", "Write a plain player answer without quotation marks, line breaks, or dialogue commands.")
                response = option.get("text", "")
                probe = copy.deepcopy(record)
                probe["story"].update(previous_event_id="", relationship_id="", repeat="once",
                                       beats=[{**new_beat(), "actor": beat["actor"], "text": response}])
                for issue in event_issues(probe, character):
                    if issue["field"] == "story.beats.0.text":
                        add(option_prefix + "text", issue["message"])
    events = [item for item in character.get("events", []) if isinstance(item, dict)]
    by_id = {item.get("id"): item for item in events if isinstance(item.get("id"), str)}
    previous = story["previous_event_id"]
    if previous:
        if previous == record["id"]:
            add("story.previous_event_id", "An event cannot require itself.")
        elif previous not in by_id:
            add("story.previous_event_id", "The prerequisite event was removed or cannot be found.")
        else:
            prior = by_id[previous]
            if _is_daily_event(prior):
                add("story.previous_event_id", "A repeating event forgets its completion each morning. Choose a one-time event as the story prerequisite.")
            if not _is_ready_event(prior):
                add("story.previous_event_id", "Mark the prerequisite event ready too, or remove this requirement.")
            if type(prior.get("hearts")) is int and prior["hearts"] > record["hearts"]:
                add("hearts", "This scene requires fewer hearts than its prerequisite; consider increasing the milestone.", "warning")
            visited = {record["id"]}
            cursor = previous
            while cursor and cursor in by_id:
                if cursor in visited:
                    add("story.previous_event_id", "These events form a prerequisite cycle that can never start.")
                    break
                visited.add(cursor)
                prior_rec = by_id[cursor]
                if is_v2_event(prior_rec):
                    prereqs = prior_rec.get("trigger", {}).get("prerequisite_event_ids", [])
                    cursor = prereqs[0] if prereqs else ""
                else:
                    prior_story = prior_rec.get("story")
                    cursor = prior_story.get("previous_event_id", "") if isinstance(prior_story, dict) else ""
                if not isinstance(cursor, str):
                    break
    relation_id = story["relationship_id"]
    if relation_id:
        relation = next((item for item in character.get("relationships", [])
                         if isinstance(item, dict) and item.get("id") == relation_id), None)
        if relation is None:
            add("story.relationship_id", "The linked relationship was removed or cannot be found.")
        elif not structure_issues(relation, "relationships"):
            relation_story = normalize_relationship(relation)["story"]
            target = relation_story["target"]
            if relation_story["kind"] != "personal" and target and _actor_name(target, character) not in names:
                add("story.actors", f"Add the relationship's target ({target}) to this linked scene, or choose a different relationship.")
    return issues


def story_issues(character, *, event_assets=None):
    """Export-level checks: incomplete drafts warn; opted-in invalid scenes block (v1 & v2)."""
    issues = []
    if not isinstance(character, dict):
        return [{"level": "error", "field": "events", "message": "Character data must be an object."}]
    from .story_planning import storyline_issues, relationship_event_ids
    issues.extend(storyline_issues(character))
    collections = {}
    for key in ("events", "relationships"):
        records = character.get(key, [])
        if not isinstance(records, list) or len(records) > 100:
            issues.append({"level": "error", "field": key, "message": "Use a list with up to 100 story records."})
            collections[key] = []
        else:
            collections[key] = records
    safe_character = {**character, **collections}
    for key, records in collections.items():
        seen = set()
        for index, record in enumerate(records):
            prefix = f"{key}.{index}"
            structural = structure_issues(record, key)
            if structural:
                issues.extend({**item, "field": prefix + ("." + item["field"] if item["field"] else "")} for item in structural)
                continue
            record_id = record.id if isinstance(record, StoryEvent) else record.get("id")
            if record_id is not None and record_id in seen:
                issues.append({"level": "error", "field": prefix + ".id", "message": "Story IDs must be unique within each collection."})
            if record_id is not None:
                seen.add(record_id)
            if key == "events":
                ready = _is_ready_event(record)
                local = event_issues(record, safe_character, event_assets=event_assets)
                rec_name = record.name if isinstance(record, StoryEvent) else record.get("name")
                if not ready:
                    remaining = sum(item["level"] == "error" for item in local)
                    detail = f" Rehearsal has {remaining} readiness {'issue' if remaining == 1 else 'issues'} to resolve." if remaining else " Mark it ready when you want to include it."
                    issues.append({"level": "warning", "field": prefix, "message": f"{rec_name or 'Untitled event'} is a story draft; it stays in the project and is not playable yet." + detail})
                    issues.extend({**item, "field": prefix + "." + item["field"]}
                                  for item in local if item["field"].startswith("story.arc_ids."))
                else:
                    issues.extend({**item, "field": prefix + ("." + item["field"] if item["field"] else "")} for item in local)
                    if not any(item["level"] == "error" for item in local):
                        issues.append({"level": "success", "field": prefix, "message": f"{rec_name or 'Event'} is ready to export as a playable scene."})
            else:
                story = record.get("story", {})
                ready = story.get("stage") == "ready"
                relation = normalize_relationship(record)
                target = relation["story"]["target"]
                local = []
                if not relation["name"].strip():
                    local.append(("name", "Name this relationship arc."))
                if relation["story"]["kind"] != "personal" and (not _IDENTIFIER.fullmatch(target) or target in (character.get("internal_name"), exported_npc_id(character))):
                    local.append(("story.target", "Choose farmer or another NPC's exact internal ID as this relationship's target."))
                linked_ids = set(relationship_event_ids(safe_character, relation["id"]))
                linked = [item for item in collections["events"] if isinstance(item, dict)
                          and isinstance(item.get("id"), str) and item["id"] in linked_ids]
                if ready:
                    if not linked:
                        local.append(("story.stage", "Develop at least one linked event into a ready scene to make this relationship playable."))
                    elif any(not _is_ready_event(item) for item in linked):
                        local.append(("story.stage", "Mark every linked event ready before marking the complete relationship arc ready."))
                    elif any(any(issue["level"] == "error" for issue in event_issues(item, safe_character, event_assets=event_assets)) for item in linked):
                        local.append(("story.stage", "Resolve the linked scenes' readiness issues before marking this relationship arc ready."))
                if ready:
                    issues.extend({"level": "error", "field": prefix + "." + field_name, "message": message}
                                  for field_name, message in local)
                else:
                    issues.append({"level": "warning", "field": prefix, "message": "Relationship notes stay in the project; their ready linked events carry the relationship into the game."})
    return issues


def compile_story(character, *, npc_id=None, event_assets=None, world=None, project_root=None, skip_v2=False):
    """Return Content Patcher EditData patches for ready scenes (supports v1 & v2), or fail safely."""
    issues = story_issues(character, event_assets=event_assets)
    if any(item["level"] == "error" for item in issues):
        raise StoryValidationError(issues)
    npc_id = npc_id or exported_npc_id(character)
    if not isinstance(npc_id, str) or not _IDENTIFIER.fullmatch(npc_id):
        raise StoryValidationError([{"level": "error", "field": "internal_name", "message": "Use a valid NPC internal ID."}])
    groups: dict[str, dict[str, str]] = {}
    by_id = {
        (item.id if isinstance(item, StoryEvent) else item["id"]): item
        for item in character.get("events", [])
        if isinstance(item, StoryEvent) or (isinstance(item, dict) and "id" in item)
    }
    for raw in character.get("events", []):
        if not _is_ready_event(raw):
            continue
        if is_v2_event(raw):
            if skip_v2:
                continue
            from .story_compiler import compile_event
            ev_obj = parse_event(raw, world=world, character=character)
            compiled = compile_event(
                ev_obj,
                event_assets,
                character=character,
                world=world,
                npc_id=npc_id,
                events_by_id=by_id,
            )
            for loc, entries in compiled.entries_by_location.items():
                groups.setdefault(loc, {}).update(entries)
            continue

        event = normalize_event(raw)
        story = event["story"]
        conditions = []
        if event["hearts"] > 0:
            conditions.append(f"Friendship {npc_id} {event['hearts'] * 250}")
        conditions.append(f"Time {story['time_start']} {story['time_end']}")
        if story["season"] != "any":
            conditions.append("Season " + story["season"])
        if story["weather"] != "any":
            conditions.append("Weather " + story["weather"])
        if story["relationship"] == "unmarried":
            conditions.append(f"GameStateQuery !PLAYER_NPC_RELATIONSHIP Current {npc_id} Married")
        elif story["relationship"] in ("dating", "married"):
            conditions.append(f"GameStateQuery PLAYER_NPC_RELATIONSHIP Current {npc_id} {story['relationship'].title()}")
        if story["min_house_upgrade"]:
            conditions.append(f"GameStateQuery PLAYER_FARMHOUSE_UPGRADE Current {story['min_house_upgrade']}")
        if story["previous_event_id"]:
            conditions.append("SawEvent " + event_game_id(by_id[story["previous_event_id"]], character))
        key = event_game_id(event, character) + "/" + "/".join(conditions)
        first = next(actor for actor in story["actors"] if _actor_name(actor["name"], character, npc_id) == npc_id)
        actors = " ".join(f"{_actor_name(actor['name'], character, npc_id)} {actor['x']} {actor['y']} {actor['facing']}" for actor in story["actors"])
        commands = [story["music"], f"{first['x']} {first['y']}", actors]
        pending_effects = [f"AddFriendshipPoints {_actor_name(beat['actor'], character, npc_id)} {beat['amount']}"
                           for beat in story["beats"] if beat["kind"] == "friendship"]
        if pending_effects:
            commands.append("setSkipActions " + "#".join(pending_effects))
        commands.append("skippable")
        for beat in story["beats"]:
            kind = beat["kind"]
            actor = _actor_name(beat["actor"], character, npc_id)
            if kind == "dialogue":
                command = "message" if actor == "farmer" else "speak " + actor
                commands.append(command + ' "' + beat["text"].replace("\r\n", "\n").replace("\r", "\n").replace("\n", "#$b#").replace("\t", " ") + '"')
            elif kind == "emote":
                commands.append(f"emote {actor} {beat['emote']}")
            elif kind == "move":
                commands.append(f"move {actor} {beat['x']} {beat['y']} {beat['facing']}")
            elif kind == "pause":
                commands.append(f"pause {beat['duration']}")
            elif kind == "friendship":
                pending_effects.pop(0)
                skip_cmd = "setSkipActions " + ("#".join(pending_effects) if pending_effects else "Null")
                commands.extend(["beginSimultaneousCommand", f"friendship {actor} {beat['amount']}",
                                 skip_cmd, "endSimultaneousCommand"])
            elif kind == "choice":
                branch_suffix = hashlib.sha256(beat["id"].encode()).hexdigest()[:12]
                branch_id = event_game_id(event, character) + "_choice_" + branch_suffix
                first_option, second_option = beat["choices"]
                question = "#".join((beat["text"], first_option["label"], second_option["label"]))
                commands.extend([f'question fork0 "{question}"', "fork " + branch_id])
                commands.extend(_choice_outcome(second_option, actor))
                groups.setdefault(event["location"], {})[branch_id] = "/".join(_choice_outcome(first_option, actor) + ["end"])
        commands.append("end")
        groups.setdefault(event["location"], {})[key] = "/".join(commands)
    return [{"Action": "EditData", "Target": "Data/Events/" + location, "Entries": entries}
            for location, entries in groups.items()]


def _choice_outcome(option, actor):
    amount = option.get("friendship", 0)
    commands = [f"setSkipActions AddFriendshipPoints {actor} {amount}" if amount else "setSkipActions Null"]
    speech = option["text"].replace("\r\n", "\n").replace("\r", "\n").replace("\n", "#$b#").replace("\t", " ")
    commands.append(f'speak {actor} "{speech}"')
    if amount:
        commands.extend(["beginSimultaneousCommand", f"friendship {actor} {amount}", "setSkipActions Null", "endSimultaneousCommand"])
    return commands


def story_repeat_events(character, npc_id=None, *, mod_id=None, event_assets=None):
    """Concrete IDs for Event Repeater's un-tokenized content.json reader (supports v1 & v2)."""
    issues = story_issues(character, event_assets=event_assets)
    if any(issue["level"] == "error" for issue in issues):
        raise StoryValidationError(issues)
    repeatable = [event for event in character.get("events", [])
                  if _is_ready_event(event) and _is_daily_event(event)]
    if not repeatable:
        return []
    if mod_id is None:
        npc_id = npc_id or exported_npc_id(character)
        suffix = "_" + str(character.get("internal_name", "")).strip()
        if not isinstance(npc_id, str) or not npc_id.endswith(suffix):
            raise ValueError("Supply the pack's mod_id when overriding the NPC identifier.")
        mod_id = npc_id[:-len(suffix)]
    if not isinstance(mod_id, str) or not _IDENTIFIER.fullmatch(mod_id):
        raise ValueError("Use a valid content-pack ID.")
    return [event_game_id(event, character).replace("{{ModId}}", mod_id) for event in repeatable]


from .story_planning import (  # noqa: E402
    CHAPTER_PHASES, STORY_STARTERS, StoryPlanningError,
    apply_story_starter, event_references, event_removal_issues, remove_event, new_chapter, normalize_storyline,
    preview_story_starter, related_events, relationship_event_ids,
    relationship_references, storyline_issues, storyline_structure_issues,
)
