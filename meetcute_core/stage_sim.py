"""Deterministic, pure-Python Stardew Valley 1.6.15 live Stage Simulator.

Zero Qt dependencies. Evaluates any v2 ``StoryEvent`` (including multi-cut
``SceneCut``s, branching ``ChoiceBranch``es up to depth 2, ``QuickReplyOption``
sub-beats, ``set_split`` + ``split_speak``, smooth walks, interleaved
``positionOffset`` slides, animations with ``xN`` frame repeats, drifting props,
honest outdoor-rain lighting, and exact integer-slope camera pans) at any
``(cut_index, beat_index, elapsed_ms, choice_path)`` into an immutable
``StageFrame``.

Beat entry states are cached per ``(event, assets, choice_path)`` so scrubbing
100-beat events completes in well under 1 ms.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, replace
import hashlib
import json
import re
from typing import Any, Literal

from .dialogue_pages import dialogue_pages
from .event_assets import (
    DepthLayer,
    EventAssetPack,
    TempActorSheet,
    parse_event_assets,
    serialize_event_assets,
)
from .story import (
    ActorFx,
    ActorMotion,
    ActorPlacement,
    AmbientMood,
    Beat,
    CameraAction,
    ChoiceAnchor,
    DialogueAnchor,
    FadeAnchor,
    InitialPropPlacement,
    LightingMode,
    MapRef,
    MoodAudioAction,
    OutfitAction,
    PauseAnchor,
    PropAction,
    RawCommand,
    SceneCut,
    SpriteAction,
    StoryEffect,
    StoryEvent,
    TileAction,
    WaitMotionAnchor,
    WalkAction,
    Waypoint,
    parse_event,
    serialize_event,
)
from .story_compiler import (
    mood_to_stardew_ambient,
    parse_hex_rgb,
    stardew_ambient_to_multiply_rgb,
)


DEFAULT_VIEWPORT_TILES: tuple[float, float] = (20.0, 12.0)  # 16:9 Stardew viewport
BASE_WALK_SPEED = 2
TILES_PER_SEC_PER_SPEED = 0.9375  # speed=2 -> 1.875 tiles/sec (exact Stardew walk rate)
WALK_CYCLE_FRAME_MS = 150
STARDEW_TICK_MS = 1000.0 / 60.0  # 16.6667 ms
RAINY_TWILIGHT_MULTIPLY_RGB: tuple[int, int, int] = (176, 190, 216)

DEFAULT_DIALOGUE_PAGE_MS = 2200
MIN_DIALOGUE_MS = 1800
EMOTE_DURATION_MS = 1000
JUMP_DURATION_MS = 520
TEXT_ABOVE_HEAD_DURATION_MS = 2400
FARMER_EAT_DURATION_MS = 1400
ITEM_ABOVE_HEAD_DURATION_MS = 1500
SCREEN_FLASH_DURATION_MS = 450
GLOW_FADE_DURATION_MS = 900

_OUTDOOR_VANILLA_MAPS = frozenset({
    "Town", "Beach", "Forest", "Mountain", "BusStop", "Railroad", "Backwoods",
    "Farm", "Woods", "Desert", "IslandSouth", "IslandNorth", "IslandWest",
    "IslandEast", "IslandSouthEast", "Summit", "ElliottSea", "SebastianRide",
})

_PRESET_DEFAULTS: dict[str, tuple[int, int, int, int]] = {
    "floating_heart": (16, 16, 4, 180),
    "sparkles": (16, 16, 8, 60),
    "smoke": (16, 16, 8, 70),
    "splash": (16, 16, 8, 55),
    "electric_sparks": (16, 16, 8, 50),
    "explosion_puff": (16, 16, 8, 60),
    "sword_swipe": (16, 16, 6, 45),
    "lantern_glow": (16, 16, 1, 200),
    "thunder_flash": (16, 16, 1, 450),
    "screen_flash": (16, 16, 1, 450),
}

_DIALOGUE_Q_RE = re.compile(r"(?:#)?\$q\s+[^#]*#(.*)", re.DOTALL)
_DIALOGUE_R_SPLIT_RE = re.compile(r"#?\$r\s+[^#]*#")
_DIALOGUE_P_RE = re.compile(r"#?\$p\s+[^#]*#([^|]*)(?:\|(.*))?", re.DOTALL)
_DIALOGUE_STRAY_CTRL_RE = re.compile(r"#?\$(?:q\s+[^#]*#|r\s+[^#]*#|c\s+[0-9.]+#|k\b)")
_DIALOGUE_HEART_TOKEN_RE = re.compile(
    r"([ \t]*)<(?=[ \t]*(?:\$(?:[hsula]|\d{1,2}))?(?:[ \t]*#\$[be]#|[ \t]*\Z|[ \t]*\n|\s))"
)
_HEART_GLYPH = chr(0x2665)


@dataclass(frozen=True)
class StageActorState:
    actor_id: str
    display_name: str
    x: float
    y: float
    facing: int = 2
    offstage: bool = False
    frame_index: int | None = None
    walk_cycle_frame: int = 0
    flip: bool = False
    kiss_frame: bool = False
    outfit_id: str | None = None
    outfit_suffix: str = ""
    portrait_outfit_id: str | None = None
    portrait_suffix: str = ""
    pixel_offset: tuple[float, float] = (0.0, 0.0)
    jump_offset_px: float = 0.0
    shake_offset_px: tuple[float, float] = (0.0, 0.0)
    eyes_state: int | None = None
    eating_item_id: str | None = None
    swimming: bool = False
    hide_shadow: bool = False
    emote_id: int | None = None
    text_above_head: str | None = None
    item_above_head: str | None = None
    is_temp_actor: bool = False
    temp_actor_id: str | None = None
    frame_size: tuple[int, int] = (16, 32)
    placeholder: bool = False
    placeholder_description: str = ""
    speed: int = BASE_WALK_SPEED
    active_clip_id: str | None = None
    is_walking: bool = False


@dataclass(frozen=True)
class StagePropState:
    instance_id: str
    kind: Literal["prop_asset", "item", "big_craftable", "lantern", "fx_preset"]
    x: float
    y: float
    depth_mode: DepthLayer = "y_sort"
    prop_asset_id: str | None = None
    item_id: str | None = None
    big_craftable_id: str | None = None
    preset: str | None = None
    frame_index: int = 0
    frame_count: int = 1
    frame_size: tuple[int, int] = (16, 16)
    src_x: int = 0
    src_y: int = 0
    scale: int = 1
    flip: bool = False
    color_hex: str | None = None
    light_radius: int = 0
    alpha: float = 1.0
    placeholder: bool = False
    placeholder_description: str = ""


@dataclass(frozen=True)
class StageTileOverlay:
    mode: Literal["make_invisible", "change_tile", "remove_tile", "do_action"]
    layer: str = "Buildings"
    x: int = 0
    y: int = 0
    width: int = 1
    height: int = 1
    tile_index: int = 0


@dataclass(frozen=True)
class StageCameraState:
    x: float
    y: float
    viewport_tiles: tuple[float, float] = DEFAULT_VIEWPORT_TILES
    mode: Literal["tile", "actor", "follow", "pan", "black"] = "tile"
    follow_actor: str | None = None
    clamp: bool = True
    pan_start: tuple[float, float] | None = None
    pan_end: tuple[float, float] | None = None
    pan_velocity: tuple[int, int] | None = None
    pan_duration_ms: int = 0
    is_black_viewport: bool = False


@dataclass(frozen=True)
class StageLightingState:
    lighting_mode: LightingMode = "natural"
    ambient_rgb: tuple[int, int, int] | None = None
    multiply_rgb: tuple[int, int, int] = (255, 255, 255)
    rain_overrides_ambient: bool = False
    weather: str = "any"
    bg_color_hex: str | None = None
    glow_rgb: tuple[int, int, int] | None = None
    glow_alpha: float = 0.0
    glow_hold: bool = False
    screen_flash_alpha: float = 0.0
    fade_alpha: float = 0.0


@dataclass(frozen=True)
class StageDialogueOverlay:
    style: Literal["speak", "message", "split_speak", "banner", "choice"]
    speaker_id: str = ""
    display_name: str = ""
    raw_text: str = ""
    pages: tuple[tuple[str, ...], ...] = ()
    page_emotions: tuple[int, ...] = ()
    current_page: int = 0
    emotion_index: int = 0
    portrait_outfit_id: str | None = None
    portrait_suffix: str = ""
    show_portrait: bool = True
    choice_prompt: str = ""
    choice_mode: str = ""
    choice_options: tuple[str, ...] = ()
    choice_branch_ids: tuple[str, ...] = ()
    banner_color: int = 4

    @property
    def text(self) -> str:
        if self.pages and 0 <= self.current_page < len(self.pages):
            return "\n".join(self.pages[self.current_page])
        return self.raw_text


@dataclass(frozen=True)
class StageWalkGhost:
    actor_id: str
    points: tuple[tuple[float, float], ...]
    waypoint_pauses: tuple[int, ...] = ()
    final_facing: int | None = None
    blocking: bool = True
    loop: bool = False
    beat_id: str = ""


@dataclass(frozen=True)
class StageFrame:
    cut_index: int
    cut_id: str
    cut_name: str
    beat_index: int
    beat_id: str | None
    elapsed_ms: int
    beat_duration_ms: int
    choice_path: tuple[Any, ...]
    map_ref: MapRef
    active_location: str
    is_outdoors: bool
    music: str
    active_sounds: tuple[str, ...]
    actors: tuple[StageActorState, ...]
    props: tuple[StagePropState, ...]
    tile_overlays: tuple[StageTileOverlay, ...]
    camera: StageCameraState
    lighting: StageLightingState
    dialogue: StageDialogueOverlay | None
    walk_ghosts: tuple[StageWalkGhost, ...]
    waiting_for_choice: bool = False
    in_branch_id: str | None = None
    branch_stack: tuple[str, ...] = ()
    total_beats_in_cut: int = 0
    total_cuts: int = 1
    finished: bool = False
    split_choice_index: int | None = None

    def actor(self, actor_id: str) -> StageActorState | None:
        return next((a for a in self.actors if a.actor_id == actor_id), None)


@dataclass(frozen=True)
class PlaybackCursor:
    cut_index: int
    beat_index: int
    elapsed_ms: int
    choice_path: tuple[Any, ...]
    waiting_for_choice: bool = False
    finished: bool = False


def snap_camera_pan(
    start_x: float,
    start_y: float,
    target_x: float,
    target_y: float,
    duration_ms: int,
    *,
    pan_velocity: tuple[int, int] | None = None,
) -> tuple[int, int, float, float]:
    """Compute Stardew's exact integer (vx, vy) px/tick and exact endpoint (end_x, end_y) in tiles.

    Matches ``story_compiler.py``'s ``viewport move vx vy duration_ms`` math 1-to-1.
    """
    ticks = max(1, round(max(16, duration_ms) / STARDEW_TICK_MS))
    if pan_velocity is not None:
        vx, vy = int(pan_velocity[0]), int(pan_velocity[1])
    else:
        dx_px = (target_x - start_x) * 64.0
        dy_px = (target_y - start_y) * 64.0
        vx = round(dx_px / ticks)
        vy = round(dy_px / ticks)
        if vx == 0 and abs(dx_px) >= 16.0:
            vx = 1 if dx_px > 0 else -1
        if vy == 0 and abs(dy_px) >= 16.0:
            vy = 1 if dy_px > 0 else -1
    end_x = start_x + (vx * ticks) / 64.0
    end_y = start_y + (vy * ticks) / 64.0
    return vx, vy, end_x, end_y


def fade_duration_ms(speed: float) -> int:
    """Duration in ms of a Stardew globalFade / globalFadeToClear at 60Hz."""
    safe_speed = max(0.001, min(1.0, abs(float(speed or 0.007))))
    return max(100, min(6000, round((1.0 / safe_speed) * STARDEW_TICK_MS)))


@dataclass
class _WalkLeg:
    start_x: float
    start_y: float
    end_x: float
    end_y: float
    facing: int
    start_ms: float
    end_ms: float
    is_pause: bool = False


@dataclass
class _ActiveWalk:
    legs: list[_WalkLeg]
    total_ms: float
    elapsed_ms: float = 0.0
    final_facing: int | None = None
    loop: bool = False
    ignore_movement_anim: bool = False


@dataclass
class _ActiveAnim:
    frames: tuple[int, ...]
    frame_ms: int
    mode: str
    flip: bool
    elapsed_ms: float = 0.0
    clip_id: str | None = None


@dataclass
class _SimActor:
    actor_id: str
    display_name: str
    x: float
    y: float
    facing: int = 2
    offstage: bool = False
    static_frame: int | None = None
    flip: bool = False
    kiss_frame: bool = False
    outfit_id: str | None = None
    outfit_suffix: str = ""
    portrait_outfit_id: str | None = None
    portrait_suffix: str = ""
    pixel_offset_x: float = 0.0
    pixel_offset_y: float = 0.0
    eyes_state: int | None = None
    swimming: bool = False
    hide_shadow: bool = False
    jittering: bool = False
    is_temp_actor: bool = False
    temp_actor_id: str | None = None
    frame_size: tuple[int, int] = (16, 32)
    placeholder: bool = False
    placeholder_description: str = ""
    speed: int = BASE_WALK_SPEED
    active_anim: _ActiveAnim | None = None
    active_walk: _ActiveWalk | None = None

    def clone(self) -> _SimActor:
        return _SimActor(
            actor_id=self.actor_id,
            display_name=self.display_name,
            x=self.x,
            y=self.y,
            facing=self.facing,
            offstage=self.offstage,
            static_frame=self.static_frame,
            flip=self.flip,
            kiss_frame=self.kiss_frame,
            outfit_id=self.outfit_id,
            outfit_suffix=self.outfit_suffix,
            portrait_outfit_id=self.portrait_outfit_id,
            portrait_suffix=self.portrait_suffix,
            pixel_offset_x=self.pixel_offset_x,
            pixel_offset_y=self.pixel_offset_y,
            eyes_state=self.eyes_state,
            swimming=self.swimming,
            hide_shadow=self.hide_shadow,
            jittering=self.jittering,
            is_temp_actor=self.is_temp_actor,
            temp_actor_id=self.temp_actor_id,
            frame_size=self.frame_size,
            placeholder=self.placeholder,
            placeholder_description=self.placeholder_description,
            speed=self.speed,
            active_anim=(
                _ActiveAnim(
                    frames=self.active_anim.frames,
                    frame_ms=self.active_anim.frame_ms,
                    mode=self.active_anim.mode,
                    flip=self.active_anim.flip,
                    elapsed_ms=self.active_anim.elapsed_ms,
                    clip_id=self.active_anim.clip_id,
                )
                if self.active_anim is not None
                else None
            ),
            active_walk=(
                _ActiveWalk(
                    legs=list(self.active_walk.legs),
                    total_ms=self.active_walk.total_ms,
                    elapsed_ms=self.active_walk.elapsed_ms,
                    final_facing=self.active_walk.final_facing,
                    loop=self.active_walk.loop,
                    ignore_movement_anim=self.active_walk.ignore_movement_anim,
                )
                if self.active_walk is not None
                else None
            ),
        )


@dataclass
class _SimProp:
    instance_id: str
    kind: Literal["prop_asset", "item", "big_craftable", "lantern", "fx_preset"]
    origin_x: float
    origin_y: float
    depth_mode: DepthLayer = "y_sort"
    prop_asset_id: str | None = None
    item_id: str | None = None
    big_craftable_id: str | None = None
    preset: str | None = None
    frame_count: int = 1
    frame_ms: int = 150
    mode: str = "loop"
    loops: int = 999
    frame_size: tuple[int, int] = (16, 16)
    src_x: int = 0
    src_y: int = 0
    scale: int = 1
    flip: bool = False
    color_hex: str | None = None
    motion: tuple[float, float] | None = None
    acceleration: tuple[float, float] | None = None
    light_radius: int = 0
    age_ms: float = 0.0
    placeholder: bool = False
    placeholder_description: str = ""

    def clone(self) -> _SimProp:
        return replace(self)

    def evaluate(self, dt_ms: float) -> StagePropState | None:
        age = max(0.0, self.age_ms + dt_ms)
        frames = max(1, self.frame_count)
        fms = max(16, self.frame_ms)
        if self.mode == "ping_pong" and frames > 2:
            seq_len = frames * 2 - 2
        else:
            seq_len = frames
        total_life_ms: float | None = None
        if self.kind == "fx_preset" and self.preset not in ("lantern_glow",):
            total_life_ms = frames * fms
        elif self.mode == "once":
            total_life_ms = seq_len * fms * max(1, self.loops)
        elif self.mode == "loop" and self.loops < 900:
            total_life_ms = seq_len * fms * max(1, self.loops)

        if total_life_ms is not None and age >= total_life_ms:
            return None

        ticks = age / STARDEW_TICK_MS
        vx, vy = self.motion if self.motion is not None else (0.0, 0.0)
        ax, ay = self.acceleration if self.acceleration is not None else (0.0, 0.0)
        x = self.origin_x + (vx * ticks + 0.5 * ax * ticks * ticks) / 64.0
        y = self.origin_y + (vy * ticks + 0.5 * ay * ticks * ticks) / 64.0

        step = int(age // fms)
        if self.mode == "hold_last":
            frame_idx = min(frames - 1, step)
        elif self.mode == "ping_pong" and frames > 2:
            pos = step % seq_len
            frame_idx = pos if pos < frames else (seq_len - pos)
        else:
            frame_idx = step % frames

        alpha = 1.0
        if self.kind == "fx_preset" and self.preset == "floating_heart" and total_life_ms:
            y -= (age / total_life_ms) * 0.75
            alpha = max(0.0, min(1.0, 1.0 - max(0.0, (age / total_life_ms) - 0.65) / 0.35))

        return StagePropState(
            instance_id=self.instance_id,
            kind=self.kind,
            x=x,
            y=y,
            depth_mode=self.depth_mode,
            prop_asset_id=self.prop_asset_id,
            item_id=self.item_id,
            big_craftable_id=self.big_craftable_id,
            preset=self.preset,
            frame_index=frame_idx,
            frame_count=frames,
            frame_size=self.frame_size,
            src_x=self.src_x,
            src_y=self.src_y,
            scale=self.scale,
            flip=self.flip,
            color_hex=self.color_hex,
            light_radius=self.light_radius,
            alpha=alpha,
            placeholder=self.placeholder,
            placeholder_description=self.placeholder_description,
        )


@dataclass
class _ActiveCameraPan:
    start_x: float
    start_y: float
    end_x: float
    end_y: float
    vx: int
    vy: int
    duration_ms: int
    elapsed_ms: float = 0.0


@dataclass
class _SimState:
    map_ref: MapRef
    active_location: str
    is_outdoors: bool
    weather: str
    music: str
    actors: OrderedDict[str, _SimActor]
    props: OrderedDict[str, _SimProp]
    tile_overlays: list[StageTileOverlay]
    cam_x: float
    cam_y: float
    cam_mode: Literal["tile", "actor", "follow", "pan", "black"]
    cam_follow_actor: str | None
    cam_clamp: bool
    cam_black: bool
    cam_pan: _ActiveCameraPan | None
    lighting_mode: LightingMode
    ambient_rgb: tuple[int, int, int] | None
    bg_color_hex: str | None
    glow_rgb: tuple[int, int, int] | None
    glow_hold: bool
    glow_elapsed_ms: float
    fade_alpha: float
    split_choice_index: int | None
    farmer_name: str
    farmer_gender: str = "female"
    npc_name: str = "Character"

    def clone(self) -> _SimState:
        return _SimState(
            map_ref=self.map_ref,
            active_location=self.active_location,
            is_outdoors=self.is_outdoors,
            weather=self.weather,
            music=self.music,
            actors=OrderedDict((k, v.clone()) for k, v in self.actors.items()),
            props=OrderedDict((k, v.clone()) for k, v in self.props.items()),
            tile_overlays=list(self.tile_overlays),
            cam_x=self.cam_x,
            cam_y=self.cam_y,
            cam_mode=self.cam_mode,
            cam_follow_actor=self.cam_follow_actor,
            cam_clamp=self.cam_clamp,
            cam_black=self.cam_black,
            cam_pan=replace(self.cam_pan) if self.cam_pan is not None else None,
            lighting_mode=self.lighting_mode,
            ambient_rgb=self.ambient_rgb,
            bg_color_hex=self.bg_color_hex,
            glow_rgb=self.glow_rgb,
            glow_hold=self.glow_hold,
            glow_elapsed_ms=self.glow_elapsed_ms,
            fade_alpha=self.fade_alpha,
            split_choice_index=self.split_choice_index,
            farmer_name=self.farmer_name,
            farmer_gender=self.farmer_gender,
            npc_name=self.npc_name,
        )


@dataclass(frozen=True)
class _TimelineBeat:
    beat: Beat
    in_branch_id: str | None = None
    branch_stack: tuple[str, ...] = ()
    resolved_choice_index: int | None = None
    choice_resolved: bool = False
    is_choice_point: bool = False


@dataclass(frozen=True)
class _TimelineCut:
    cut: SceneCut
    beats: tuple[_TimelineBeat, ...]
    in_branch_id: str | None = None
    branch_stack: tuple[str, ...] = ()


@dataclass
class _CachedRun:
    event: StoryEvent
    assets: EventAssetPack
    choice_path: tuple[Any, ...]
    farmer_gender: str
    farmer_name: str
    npc_name: str
    timeline: list[_TimelineCut]
    cut_entry_states: list[_SimState | None]
    beat_entry_states: list[list[_SimState | None]]
    beat_durations: list[list[int | None]]
    choice_locations: list[tuple[int, int, str]]


_IDENTITY_CACHE: OrderedDict[tuple[int, int, tuple[Any, ...], str, str, str, str], _CachedRun] = OrderedDict()
_DIGEST_CACHE: OrderedDict[tuple[str, str, tuple[Any, ...], str, str, str, str], _CachedRun] = OrderedDict()
_MAX_CACHE_RUNS = 32


def clear_stage_sim_cache() -> None:
    """Clear all cached stage evaluation timelines and beat entry states."""
    _IDENTITY_CACHE.clear()
    _DIGEST_CACHE.clear()


def _primary_weather(event: StoryEvent) -> str:
    weathers = event.trigger.weathers
    for preferred in ("storm", "rainy", "green_rain", "snow", "wind", "sunny"):
        if preferred in weathers:
            return preferred
    return "any"


def _is_rainy_weather(weather: str) -> bool:
    return weather in ("rainy", "storm")


def _detect_is_outdoors(cut: SceneCut, assets: EventAssetPack, map_meta: Any) -> bool:
    if isinstance(map_meta, dict) and "is_outdoors" in map_meta and map_meta["is_outdoors"] is not None:
        return bool(map_meta["is_outdoors"])
    if map_meta is not None and hasattr(map_meta, "is_outdoors"):
        return bool(getattr(map_meta, "is_outdoors"))
    if cut.map_ref.kind == "cutscene_map":
        cm = assets.get_cutscene_map(cut.map_ref.target_id)
        if cm is not None:
            return cm.is_outdoors
        return cut.map_ref.target_id in _OUTDOOR_VANILLA_MAPS
    return cut.map_ref.target_id in _OUTDOOR_VANILLA_MAPS


def _resolve_npc_display_name(event: StoryEvent, npc_name: str | None) -> str:
    if isinstance(npc_name, str) and npc_name.strip():
        return npc_name.strip()
    if isinstance(event.vanilla_source, dict):
        src_npc = event.vanilla_source.get("npc")
        if isinstance(src_npc, str) and src_npc.strip():
            return src_npc.strip()
        if " · " in (event.name or ""):
            prefix = event.name.split(" · ", 1)[0].strip()
            if prefix and prefix != event.trigger_location and not prefix.startswith("Group"):
                return prefix
    return "Character"


def _actor_display_name(
    actor_id: str,
    assets: EventAssetPack,
    farmer_name: str,
    *,
    npc_name: str = "Character",
    override_name: str = "",
) -> str:
    if override_name:
        return override_name
    if actor_id == "farmer":
        return farmer_name
    if actor_id == "$npc":
        return npc_name or "Character"
    if actor_id.startswith("temp:"):
        ta = assets.get_temp_actor(actor_id)
        if ta is not None:
            return ta.display_name or ta.name or ta.slug
        return actor_id.removeprefix("temp:")
    return actor_id


def _resolve_full_line_gender(text: str, farmer_gender: str) -> str:
    if "^" not in text:
        return text
    # Split only on top-level `^` outside `${male^female}$` inline blocks.
    placeholders: list[str] = []

    def _stash(match: re.Match[str]) -> str:
        placeholders.append(match.group(0))
        return f"\x00G{len(placeholders) - 1}\x00"

    masked = re.sub(r"\$\{[^}]*\}\$", _stash, text)
    if "^" in masked:
        parts = masked.split("^", 1)
        chosen = parts[0] if farmer_gender == "male" else parts[1]
    else:
        chosen = masked
    for idx, orig in enumerate(placeholders):
        chosen = chosen.replace(f"\x00G{idx}\x00", orig)
    return chosen


def _format_dialogue_hearts(text: str) -> str:
    """Convert Stardew `<` heart tokens into the heart glyph cleanly."""
    if "<" not in text:
        return text

    def _repl(match: re.Match[str]) -> str:
        start = match.start()
        before = text[:start]
        after = text[match.end():]
        if before and before[-1].isdigit() and re.match(r"^\s*\d", after):
            return match.group(0)
        if start == 0 or before.endswith(("\n", "#$b#", "#$e#")):
            return _HEART_GLYPH
        return f" {_HEART_GLYPH}"

    return _DIALOGUE_HEART_TOKEN_RE.sub(_repl, text)


def _clean_dialogue_display_text(raw_text: str, *, farmer_gender: str = "female") -> str:
    """Format Stardew inline `$q`/`$r`/`$p` dialogue tags and `<` heart tokens into clean preview copy."""
    text = raw_text or ""
    if not text:
        return ""
    q_match = _DIALOGUE_Q_RE.search(text)
    if q_match is not None:
        prefix = text[:q_match.start()].strip()
        body = q_match.group(1)
        segments = _DIALOGUE_R_SPLIT_RE.split(body)
        prompt = segments[0].strip()
        options = [seg.strip() for seg in segments[1:] if seg.strip()]
        spoken = " ".join(part for part in (prefix, prompt) if part).strip()
        if spoken:
            text = spoken
        elif options:
            text = "\n".join(f"• {opt}" for opt in options)
        else:
            text = ""
    elif "$r" in text:
        segments = _DIALOGUE_R_SPLIT_RE.split(text)
        prompt = segments[0].strip()
        options = [seg.strip() for seg in segments[1:] if seg.strip()]
        text = prompt if prompt else "\n".join(f"• {opt}" for opt in options)

    p_match = _DIALOGUE_P_RE.search(text)
    if p_match is not None:
        chosen_p = (p_match.group(1) or "").strip() or (p_match.group(2) or "").strip()
        text = (text[:p_match.start()] + chosen_p).strip()

    text = _DIALOGUE_STRAY_CTRL_RE.sub("", text).strip()
    text = _resolve_full_line_gender(text, farmer_gender)
    return _format_dialogue_hearts(text)


def _build_walk_legs(
    start_x: float,
    start_y: float,
    waypoints: tuple[Waypoint, ...],
    speed: int,
    initial_facing: int,
    final_facing: int | None,
) -> tuple[list[_WalkLeg], float, list[tuple[float, float]], list[int]]:
    """Build orthogonal Manhattan walk legs matching Stardew's 1.875 tiles/s (speed=2)."""
    safe_speed = max(1, int(speed or BASE_WALK_SPEED))
    ms_per_tile = 1000.0 / (safe_speed * TILES_PER_SEC_PER_SPEED)
    legs: list[_WalkLeg] = []
    ghost_points: list[tuple[float, float]] = [(start_x, start_y)]
    ghost_pauses: list[int] = [0]

    cur_x, cur_y = float(start_x), float(start_y)
    cur_t = 0.0
    last_facing = initial_facing

    for wp in waypoints:
        wx, wy = float(wp.x), float(wp.y)
        dx = wx - cur_x
        dy = wy - cur_y
        if abs(dx) > 1e-6:
            f = 1 if dx > 0 else 3
            dur = abs(dx) * ms_per_tile
            legs.append(_WalkLeg(cur_x, cur_y, wx, cur_y, f, cur_t, cur_t + dur, False))
            cur_t += dur
            cur_x = wx
            last_facing = f
            ghost_points.append((cur_x, cur_y))
            ghost_pauses.append(0 if abs(dy) > 1e-6 else wp.pause_ms)
        if abs(dy) > 1e-6:
            f = 2 if dy > 0 else 0
            dur = abs(dy) * ms_per_tile
            legs.append(_WalkLeg(cur_x, cur_y, cur_x, wy, f, cur_t, cur_t + dur, False))
            cur_t += dur
            cur_y = wy
            last_facing = f
            ghost_points.append((cur_x, cur_y))
            ghost_pauses.append(wp.pause_ms)
        elif abs(dx) <= 1e-6 and wp.pause_ms > 0:
            ghost_pauses[-1] = max(ghost_pauses[-1], wp.pause_ms)
        if wp.pause_ms > 0:
            pf = wp.facing if wp.facing is not None else last_facing
            legs.append(_WalkLeg(cur_x, cur_y, cur_x, cur_y, pf, cur_t, cur_t + wp.pause_ms, True))
            cur_t += wp.pause_ms
            last_facing = pf
        elif wp.facing is not None:
            last_facing = wp.facing

    if final_facing is not None:
        last_facing = final_facing % 4
    return legs, cur_t, ghost_points, ghost_pauses


def _sample_walk(walk: _ActiveWalk, dt_ms: float) -> tuple[float, float, int, int, bool, bool]:
    """Sample (x, y, facing, walk_cycle_frame, is_walking, done) after dt_ms."""
    if not walk.legs or walk.total_ms <= 0.0:
        end_x = walk.legs[-1].end_x if walk.legs else 0.0
        end_y = walk.legs[-1].end_y if walk.legs else 0.0
        f = walk.final_facing if walk.final_facing is not None else (walk.legs[-1].facing if walk.legs else 2)
        return end_x, end_y, f, 0, False, not walk.loop

    t = walk.elapsed_ms + max(0.0, dt_ms)
    if walk.loop:
        t = t % walk.total_ms
        done = False
    elif t >= walk.total_ms:
        last = walk.legs[-1]
        f = walk.final_facing if walk.final_facing is not None else last.facing
        return last.end_x, last.end_y, f, 0, False, True
    else:
        done = False

    for leg in walk.legs:
        if t <= leg.end_ms or leg is walk.legs[-1]:
            if leg.is_pause or leg.end_ms <= leg.start_ms:
                return leg.end_x, leg.end_y, leg.facing, 0, False, done
            u = max(0.0, min(1.0, (t - leg.start_ms) / (leg.end_ms - leg.start_ms)))
            x = leg.start_x + (leg.end_x - leg.start_x) * u
            y = leg.start_y + (leg.end_y - leg.start_y) * u
            cycle = int(t // WALK_CYCLE_FRAME_MS) % 4
            return x, y, leg.facing, cycle, True, done
    last = walk.legs[-1]
    return last.end_x, last.end_y, last.facing, 0, False, True


def _sample_anim(anim: _ActiveAnim, dt_ms: float) -> tuple[int | None, bool, bool]:
    """Sample (frame_index_or_none, flip, still_active) after dt_ms."""
    if not anim.frames:
        return None, anim.flip, False
    fms = max(16, anim.frame_ms)
    t = anim.elapsed_ms + max(0.0, dt_ms)
    step = int(t // fms)
    n = len(anim.frames)
    if anim.mode in ("loop", "ping_pong"):
        return anim.frames[step % n], anim.flip, True
    if anim.mode == "hold_last":
        if step >= n - 1:
            return anim.frames[-1], anim.flip, False
        return anim.frames[step], anim.flip, True
    if step >= n:
        return None, anim.flip, False
    return anim.frames[step], anim.flip, True


def _expand_clip_frames(cue: SpriteAction, assets: EventAssetPack) -> tuple[tuple[int, ...], int, str, bool, str | None]:
    if cue.clip_id:
        clip = assets.get_clip(cue.clip_id)
        if clip is not None:
            return clip.expanded_frames(), max(16, clip.frame_ms), clip.mode, clip.flip, clip.id
    frames_list = [s.frame for s in cue.inline_steps for _ in range(max(1, s.repeat))]
    if cue.anim_mode == "ping_pong" and len(frames_list) > 2:
        frames_list.extend(reversed(frames_list[1:-1]))
    return tuple(frames_list), max(16, cue.frame_ms), cue.anim_mode, cue.flip, None


def _normalize_choice_path(choice_path: Any) -> tuple[Any, ...]:
    if not choice_path:
        return ()
    return tuple(choice_path)


def _match_choice_entry(anchor: ChoiceAnchor, token: Any) -> tuple[int | None, str | None]:
    """Match a choice_path element (int index, branch_id str, or (beat_id, val) tuple)."""
    val = token[1] if isinstance(token, tuple) and len(token) == 2 else token
    if anchor.mode == "quick_reply":
        if isinstance(val, int) and 0 <= val < len(anchor.quick_options):
            return val, None
        if isinstance(val, str):
            for idx, opt in enumerate(anchor.quick_options):
                if opt.id == val or opt.label == val:
                    return idx, None
        return None, None
    if anchor.mode == "set_split":
        if isinstance(val, int) and 0 <= val < len(anchor.split_options):
            return val, None
        return None, None
    if anchor.mode == "branch":
        if isinstance(val, int) and 0 <= val < len(anchor.branch_options):
            return val, anchor.branch_options[val].branch_id
        if isinstance(val, str):
            for idx, opt in enumerate(anchor.branch_options):
                if opt.branch_id == val or opt.id == val or opt.label == val:
                    return idx, opt.branch_id
        return None, None
    if anchor.mode == "conditional_branch":
        if val is True or val == 0 or (isinstance(val, str) and val == anchor.if_true_branch_id):
            return 0, anchor.if_true_branch_id
        if val is False or val == 1 or (isinstance(val, str) and anchor.if_false_branch_id and val == anchor.if_false_branch_id):
            return 1, anchor.if_false_branch_id
        return None, None
    return None, None


def _resolve_timeline(
    event: StoryEvent,
    choice_path: tuple[Any, ...],
) -> tuple[list[_TimelineCut], list[tuple[int, int, str]]]:
    """Flatten event.scenes + chosen QuickReply sub-beats + ChoiceBranch segments into ordered timeline cuts."""
    if not event.scenes:
        empty_cut = SceneCut(
            id="empty",
            name="Empty scene",
            map_ref=MapRef(kind="vanilla", target_id=event.trigger_location or "Town"),
        )
        return [_TimelineCut(cut=empty_cut, beats=())], []

    cuts_out: list[_TimelineCut] = []
    choice_locations: list[tuple[int, int, str]] = []
    path_cursor = 0

    def append_segment_stream(
        segments: list[Beat | SceneCut],
        current_cut: SceneCut,
        current_beats: list[_TimelineBeat],
        in_branch_id: str | None,
        branch_stack: tuple[str, ...],
    ) -> tuple[SceneCut, list[_TimelineBeat], bool]:
        """Process segments into current_cut/cuts_out. Returns (active_cut, active_beats, terminated)."""
        nonlocal path_cursor
        idx = 0
        while idx < len(segments):
            seg = segments[idx]
            idx += 1
            if isinstance(seg, SceneCut):
                prev_bid = current_beats[0].in_branch_id if current_beats else None
                prev_stack = current_beats[0].branch_stack if current_beats else ()
                cuts_out.append(
                    _TimelineCut(
                        cut=current_cut,
                        beats=tuple(current_beats),
                        in_branch_id=prev_bid,
                        branch_stack=prev_stack,
                    )
                )
                current_cut = seg
                current_beats = []
                sub_segs: list[Beat | SceneCut] = list(seg.beats)
                current_cut, current_beats, terminated = append_segment_stream(
                    sub_segs, current_cut, current_beats, in_branch_id, branch_stack
                )
                if terminated:
                    return current_cut, current_beats, True
                continue

            anchor = seg.anchor
            if not isinstance(anchor, ChoiceAnchor):
                current_beats.append(
                    _TimelineBeat(beat=seg, in_branch_id=in_branch_id, branch_stack=branch_stack)
                )
                continue

            has_token = path_cursor < len(choice_path)
            matched_idx: int | None = None
            matched_bid: str | None = None
            if has_token:
                matched_idx, matched_bid = _match_choice_entry(anchor, choice_path[path_cursor])

            if anchor.mode == "conditional_branch":
                if matched_idx is not None:
                    choice_locations.append((len(cuts_out), len(current_beats), anchor.mode))
                    path_cursor += 1
                    current_beats.append(
                        _TimelineBeat(
                            beat=seg,
                            in_branch_id=in_branch_id,
                            branch_stack=branch_stack,
                            resolved_choice_index=matched_idx,
                            choice_resolved=True,
                            is_choice_point=True,
                        )
                    )
                    if matched_bid and matched_bid in event.branches and matched_bid not in branch_stack:
                        branch = event.branches[matched_bid]
                        current_cut, current_beats, term = append_segment_stream(
                            list(branch.segments),
                            current_cut,
                            current_beats,
                            matched_bid,
                            (*branch_stack, matched_bid),
                        )
                        if term or not branch.rejoin:
                            return current_cut, current_beats, True
                else:
                    current_beats.append(
                        _TimelineBeat(
                            beat=seg,
                            in_branch_id=in_branch_id,
                            branch_stack=branch_stack,
                            choice_resolved=True,
                            is_choice_point=False,
                        )
                    )
                    if anchor.if_false_branch_id and anchor.if_false_branch_id in event.branches and anchor.if_false_branch_id not in branch_stack:
                        branch = event.branches[anchor.if_false_branch_id]
                        current_cut, current_beats, term = append_segment_stream(
                            list(branch.segments),
                            current_cut,
                            current_beats,
                            branch.id,
                            (*branch_stack, branch.id),
                        )
                        if term or not branch.rejoin:
                            return current_cut, current_beats, True
                continue

            if matched_idx is not None:
                choice_locations.append((len(cuts_out), len(current_beats), anchor.mode))
                path_cursor += 1
                current_beats.append(
                    _TimelineBeat(
                        beat=seg,
                        in_branch_id=in_branch_id,
                        branch_stack=branch_stack,
                        resolved_choice_index=matched_idx,
                        choice_resolved=True,
                        is_choice_point=True,
                    )
                )
                if anchor.mode == "set_split":
                    continue
                if anchor.mode == "quick_reply":
                    opt = anchor.quick_options[matched_idx]
                    for sub_beat in opt.beats:
                        current_beats.append(
                            _TimelineBeat(beat=sub_beat, in_branch_id=in_branch_id, branch_stack=branch_stack)
                        )
                    continue
                if anchor.mode == "branch":
                    if matched_bid and matched_bid in event.branches and matched_bid not in branch_stack:
                        branch = event.branches[matched_bid]
                        current_cut, current_beats, term = append_segment_stream(
                            list(branch.segments),
                            current_cut,
                            current_beats,
                            matched_bid,
                            (*branch_stack, matched_bid),
                        )
                        if term or not branch.rejoin:
                            return current_cut, current_beats, True
                    continue
            else:
                current_beats.append(
                    _TimelineBeat(
                        beat=seg,
                        in_branch_id=in_branch_id,
                        branch_stack=branch_stack,
                        choice_resolved=False,
                        is_choice_point=True,
                    )
                )
                continue

        return current_cut, current_beats, False

    cut0 = event.scenes[0]
    all_segments: list[Beat | SceneCut] = list(cut0.beats) + list(event.scenes[1:])
    last_cut, last_beats, _ = append_segment_stream(all_segments, cut0, [], None, ())
    cuts_out.append(
        _TimelineCut(
            cut=last_cut,
            beats=tuple(last_beats),
            in_branch_id=last_beats[-1].in_branch_id if last_beats else None,
            branch_stack=last_beats[-1].branch_stack if last_beats else (),
        )
    )
    return cuts_out, choice_locations


def _apply_cut_setup(
    cut: SceneCut,
    prev_state: _SimState | None,
    event: StoryEvent,
    assets: EventAssetPack,
    *,
    is_cut0: bool,
    map_meta: Any,
    farmer_name: str,
    farmer_gender: str = "female",
    npc_name: str = "Character",
) -> _SimState:
    active_loc = "Temp" if cut.map_ref.kind == "cutscene_map" else (cut.map_ref.target_id or event.trigger_location)
    is_outdoors = _detect_is_outdoors(cut, assets, map_meta)
    weather = _primary_weather(event)
    if prev_state is None:
        music = cut.music if cut.music and cut.music != "continue" else "none"
    else:
        music = cut.music if cut.music and cut.music != "continue" else prev_state.music

    actors: OrderedDict[str, _SimActor] = OrderedDict()
    if not is_cut0 and prev_state is not None and not cut.actors:
        for aid, a in prev_state.actors.items():
            cloned = a.clone()
            cloned.active_walk = None  # MF-7: stopAdvancedMoves on Cut 1+
            if cloned.active_anim and cloned.active_anim.mode in ("loop", "ping_pong"):
                cloned.active_anim = None
            actors[aid] = cloned

    for placement in cut.actors:
        sim_actor = _placement_to_sim_actor(placement, assets, farmer_name, npc_name=npc_name)
        actors[sim_actor.actor_id] = sim_actor

    props: OrderedDict[str, _SimProp] = OrderedDict()
    for idx, ip in enumerate(cut.initial_props):
        prop_obj = _initial_prop_to_sim_prop(ip, idx, assets)
        if prop_obj is not None:
            props[prop_obj.instance_id] = prop_obj

    tile_overlays: list[StageTileOverlay] = []
    for rect in cut.invisible_rects:
        tile_overlays.append(StageTileOverlay(mode="make_invisible", x=rect.x, y=rect.y, width=rect.width, height=rect.height))
    for ov in cut.tile_overrides:
        tile_overlays.append(
            StageTileOverlay(
                mode="remove_tile" if ov.action == "remove" else "change_tile",
                layer=ov.layer,
                x=ov.x,
                y=ov.y,
                tile_index=ov.tile_index,
            )
        )

    cam_x, cam_y = float(cut.camera_start.x), float(cut.camera_start.y)
    cam_mode: Literal["tile", "actor", "follow", "pan", "black"] = "tile"
    follow_actor: str | None = None
    if cut.camera_start.mode == "follow":
        cam_mode = "follow"
        follow_actor = "farmer"
        if "farmer" in actors and not actors["farmer"].offstage:
            cam_x, cam_y = actors["farmer"].x, actors["farmer"].y
    elif cut.camera_start.mode == "actor":
        cam_mode = "actor"
        follow_actor = cut.camera_start.actor
        target = actors.get(cut.camera_start.actor)
        if target is not None and not target.offstage:
            cam_x, cam_y = target.x, target.y
    cam_black = (cam_x <= -100 and cam_y <= -100) or cut.transition_in.kind == "stay_black"
    if cam_black:
        cam_mode = "black"

    cam_pan: _ActiveCameraPan | None = None
    if cut.transition_in.pan_during_fade_in is not None and not cam_black:
        vx, vy, pms = cut.transition_in.pan_during_fade_in
        _, _, ex, ey = snap_camera_pan(cam_x, cam_y, cam_x, cam_y, pms, pan_velocity=(vx, vy))
        cam_pan = _ActiveCameraPan(cam_x, cam_y, ex, ey, vx, vy, max(16, pms), 0.0)
        cam_mode = "pan"

    ambient_rgb = mood_to_stardew_ambient(cut.ambient_mood)
    fade_alpha = 1.0 if cut.transition_in.kind == "stay_black" else 0.0

    return _SimState(
        map_ref=cut.map_ref,
        active_location=active_loc,
        is_outdoors=is_outdoors,
        weather=weather,
        music=music,
        actors=actors,
        props=props,
        tile_overlays=tile_overlays,
        cam_x=cam_x,
        cam_y=cam_y,
        cam_mode=cam_mode,
        cam_follow_actor=follow_actor,
        cam_clamp=cut.camera_start.clamp,
        cam_black=cam_black,
        cam_pan=cam_pan,
        lighting_mode=cut.ambient_mood.lighting_mode,
        ambient_rgb=ambient_rgb,
        bg_color_hex=cut.ambient_mood.bg_color_hex,
        glow_rgb=None,
        glow_hold=False,
        glow_elapsed_ms=0.0,
        fade_alpha=fade_alpha,
        split_choice_index=prev_state.split_choice_index if prev_state is not None else None,
        farmer_name=farmer_name,
        farmer_gender=farmer_gender,
        npc_name=npc_name,
    )


def _placement_to_sim_actor(
    placement: ActorPlacement,
    assets: EventAssetPack,
    farmer_name: str,
    *,
    npc_name: str = "Character",
) -> _SimActor:
    is_temp = placement.actor_id.startswith("temp:")
    ta: TempActorSheet | None = assets.get_temp_actor(placement.actor_id) if is_temp else None
    aid = placement.override_name or (ta.slug if ta is not None else placement.actor_id) if is_temp else placement.actor_id
    display = _actor_display_name(
        placement.actor_id,
        assets,
        farmer_name,
        npc_name=npc_name,
        override_name=placement.override_name,
    )
    offstage = placement.offstage or (placement.x <= -100 and placement.y <= -100)
    outfit_suffix = ""
    portrait_outfit_id: str | None = None
    portrait_suffix = ""
    placeholder = bool(ta.placeholder) if ta is not None else False
    placeholder_desc = ta.placeholder_description if ta is not None else ""
    if placement.outfit_id:
        outfit = assets.get_outfit(placement.outfit_id)
        if outfit is not None:
            outfit_suffix = outfit.suffix
            if outfit.portrait_ref is not None:
                portrait_outfit_id = outfit.id
                portrait_suffix = outfit.suffix
            if outfit.placeholder:
                placeholder = True
                placeholder_desc = outfit.placeholder_description

    active_anim: _ActiveAnim | None = None
    if placement.initial_clip_id:
        clip = assets.get_clip(placement.initial_clip_id)
        if clip is not None:
            frames = clip.expanded_frames()
            if frames:
                active_anim = _ActiveAnim(
                    frames=frames,
                    frame_ms=max(16, clip.frame_ms),
                    mode=clip.mode,
                    flip=clip.flip,
                    clip_id=clip.id,
                )
            if clip.placeholder:
                placeholder = True
                placeholder_desc = clip.placeholder_description

    frame_size = (ta.frame_width, ta.frame_height) if ta is not None else (16, 32)
    return _SimActor(
        actor_id=aid,
        display_name=display,
        x=-100.0 if offstage else float(placement.x),
        y=-100.0 if offstage else float(placement.y),
        facing=placement.facing % 4,
        offstage=offstage,
        static_frame=placement.initial_pose_frame,
        kiss_frame=(aid == "farmer" and placement.initial_pose_frame == 101),
        outfit_id=placement.outfit_id,
        outfit_suffix=outfit_suffix,
        portrait_outfit_id=portrait_outfit_id,
        portrait_suffix=portrait_suffix,
        pixel_offset_x=float(placement.pixel_offset[0]),
        pixel_offset_y=float(placement.pixel_offset[1]),
        swimming=placement.swimming,
        hide_shadow=placement.hide_shadow,
        is_temp_actor=is_temp,
        temp_actor_id=ta.id if ta is not None else None,
        frame_size=frame_size,
        placeholder=placeholder,
        placeholder_description=placeholder_desc,
        active_anim=active_anim,
    )


def _initial_prop_to_sim_prop(ip: InitialPropPlacement, idx: int, assets: EventAssetPack) -> _SimProp | None:
    iid = ip.instance_id or f"init_prop_{idx}"
    if ip.prop_asset_id:
        prop = assets.get_prop(ip.prop_asset_id)
        if prop is None:
            return None
        return _SimProp(
            instance_id=iid,
            kind="prop_asset",
            origin_x=float(ip.x),
            origin_y=float(ip.y),
            depth_mode=ip.depth_mode,
            prop_asset_id=prop.id,
            frame_count=prop.frame_count,
            frame_ms=prop.frame_ms,
            mode=prop.mode,
            loops=prop.loops,
            frame_size=(prop.frame_width, prop.frame_height),
            src_x=prop.src_x,
            src_y=prop.src_y,
            scale=prop.scale,
            flip=ip.flip,
            color_hex=ip.color_hex,
            placeholder=prop.placeholder,
            placeholder_description=prop.placeholder_description,
        )
    if ip.item_id:
        return _SimProp(instance_id=iid, kind="item", origin_x=float(ip.x), origin_y=float(ip.y), depth_mode=ip.depth_mode, item_id=ip.item_id, flip=ip.flip)
    if ip.big_craftable_id:
        return _SimProp(instance_id=iid, kind="big_craftable", origin_x=float(ip.x), origin_y=float(ip.y), depth_mode=ip.depth_mode, big_craftable_id=ip.big_craftable_id, frame_size=(16, 32), flip=ip.flip)
    if ip.lantern_radius is not None:
        return _SimProp(instance_id=iid, kind="lantern", origin_x=float(ip.x), origin_y=float(ip.y), depth_mode=ip.depth_mode, preset="lantern_glow", light_radius=ip.lantern_radius)
    return None


def _ensure_actor(state: _SimState, actor_id: str, assets: EventAssetPack) -> _SimActor:
    actor = state.actors.get(actor_id)
    if actor is not None:
        return actor
    is_temp = actor_id.startswith("temp:")
    ta = assets.get_temp_actor(actor_id) if is_temp else None
    actor = _SimActor(
        actor_id=actor_id,
        display_name=_actor_display_name(actor_id, assets, state.farmer_name, npc_name=state.npc_name),
        x=-100.0,
        y=-100.0,
        offstage=True,
        is_temp_actor=is_temp,
        temp_actor_id=ta.id if ta is not None else None,
        frame_size=(ta.frame_width, ta.frame_height) if ta is not None else (16, 32),
    )
    state.actors[actor_id] = actor
    return actor


def _dialogue_duration_ms(
    anchor: DialogueAnchor,
    split_index: int | None,
    farmer_name: str,
    farmer_gender: str = "female",
) -> int:
    text = _clean_dialogue_display_text(
        _resolve_dialogue_text(anchor, split_index),
        farmer_gender=farmer_gender,
    )
    pages = dialogue_pages(text, farmer=farmer_name)
    count = max(1, len(pages))
    return max(MIN_DIALOGUE_MS, count * DEFAULT_DIALOGUE_PAGE_MS)


def _resolve_dialogue_text(anchor: DialogueAnchor, split_index: int | None) -> str:
    if anchor.style == "split_speak":
        if not anchor.split_texts:
            return ""
        idx = split_index if split_index is not None else 0
        idx = max(0, min(idx, len(anchor.split_texts) - 1))
        return anchor.split_texts[idx]
    text = anchor.text or ""
    if anchor.expression and text and not text.endswith(anchor.expression):
        text += anchor.expression
    return text


def _compute_beat_duration_internal(
    beat: Beat,
    entry_state: _SimState | None,
    assets: EventAssetPack,
    *,
    choice_resolved: bool = False,
) -> int:
    """Compute realistic Stardew playback duration in ms for one Beat."""
    cue_dur = 0
    for cue in beat.cues:
        if isinstance(cue, ActorMotion) and cue.mode == "position_offset" and cue.smooth_steps > 1:
            cue_dur = max(cue_dur, cue.smooth_steps * max(16, cue.step_ms))
        elif isinstance(cue, MoodAudioAction) and cue.mode == "color_pulse":
            cue_dur = max(cue_dur, len(cue.pulse_colors) * max(16, cue.pulse_interval_ms))
        elif isinstance(cue, CameraAction) and cue.mode in ("pan_to_tile", "pan_to_actor") and cue.wait_until_done:
            cue_dur = max(cue_dur, max(16, cue.duration_ms))
        elif isinstance(cue, ActorFx):
            if cue.effect == "jump":
                cue_dur = max(cue_dur, JUMP_DURATION_MS)
            elif cue.effect == "shake":
                cue_dur = max(cue_dur, max(100, cue.duration_ms))
            elif cue.effect == "emote":
                cue_dur = max(cue_dur, EMOTE_DURATION_MS)
            elif cue.effect == "farmer_eat":
                cue_dur = max(cue_dur, FARMER_EAT_DURATION_MS)
            elif cue.effect == "text_above_head":
                cue_dur = max(cue_dur, 1200)
        elif isinstance(cue, PropAction) and cue.mode == "fx_preset" and cue.preset in ("screen_flash", "thunder_flash"):
            cue_dur = max(cue_dur, SCREEN_FLASH_DURATION_MS)
        elif isinstance(cue, StoryEffect) and cue.mode == "item_above_head":
            cue_dur = max(cue_dur, ITEM_ABOVE_HEAD_DURATION_MS)

    anchor = beat.anchor
    if anchor is None:
        return max(cue_dur, 350 if beat.cues else 200)

    if isinstance(anchor, PauseAnchor):
        return max(cue_dur, max(1, anchor.duration_ms))

    if isinstance(anchor, DialogueAnchor):
        split_idx = entry_state.split_choice_index if entry_state is not None else None
        fname = entry_state.farmer_name if entry_state is not None else "Farmer"
        fgender = entry_state.farmer_gender if entry_state is not None else "female"
        return max(cue_dur, _dialogue_duration_ms(anchor, split_idx, fname, fgender))

    if isinstance(anchor, WalkAction):
        start_x, start_y, speed, facing = 0.0, 0.0, anchor.speed or BASE_WALK_SPEED, 2
        if entry_state is not None and anchor.actor in entry_state.actors:
            a = entry_state.actors[anchor.actor]
            start_x, start_y, facing = a.x, a.y, a.facing
            if anchor.speed is None:
                speed = a.speed
        elif anchor.waypoints:
            start_x, start_y = float(anchor.waypoints[0].x), float(anchor.waypoints[0].y)
        for cue in beat.cues:
            if isinstance(cue, ActorMotion) and cue.actor == anchor.actor:
                if cue.mode == "warp":
                    start_x, start_y = float(cue.x), float(cue.y)
                elif cue.mode == "set_speed":
                    speed = max(1, cue.speed)
        _, walk_ms, _, _ = _build_walk_legs(start_x, start_y, anchor.waypoints, speed, facing, anchor.final_facing)
        return max(cue_dur, max(16, int(round(walk_ms))))

    if isinstance(anchor, WaitMotionAnchor):
        wait_ms = 0.0
        if entry_state is not None:
            targets = (
                [entry_state.actors[anchor.actor]]
                if anchor.mode == "actor" and anchor.actor and anchor.actor in entry_state.actors
                else list(entry_state.actors.values())
            )
            for a in targets:
                if a.active_walk is not None and not a.active_walk.loop:
                    rem = max(0.0, a.active_walk.total_ms - a.active_walk.elapsed_ms)
                    wait_ms = max(wait_ms, rem)
        for cue in beat.cues:
            if isinstance(cue, WalkAction) and not cue.blocking and not cue.loop:
                if anchor.mode == "all" or cue.actor == anchor.actor:
                    sx, sy, spd, fac = 0.0, 0.0, cue.speed or BASE_WALK_SPEED, 2
                    if entry_state is not None and cue.actor in entry_state.actors:
                        a = entry_state.actors[cue.actor]
                        sx, sy, fac = a.x, a.y, a.facing
                        if cue.speed is None:
                            spd = a.speed
                    _, wms, _, _ = _build_walk_legs(sx, sy, cue.waypoints, spd, fac, cue.final_facing)
                    wait_ms = max(wait_ms, wms)
        return max(cue_dur, int(round(wait_ms)))

    if isinstance(anchor, FadeAnchor):
        return max(cue_dur, fade_duration_ms(anchor.speed))

    if isinstance(anchor, ChoiceAnchor):
        if choice_resolved or anchor.mode == "conditional_branch":
            return cue_dur
        return max(cue_dur, 0)

    if isinstance(anchor, RawCommand):
        return max(cue_dur, 400)

    return max(cue_dur, 350)


def compute_beat_duration_ms(beat: Beat, prev_state: Any = None, *, assets: EventAssetPack | None = None) -> int:
    """Public helper returning expected playback duration (ms) for a Beat given a prior StageFrame or None."""
    pack = parse_event_assets(assets)
    sim_state: _SimState | None = None
    if isinstance(prev_state, _SimState):
        sim_state = prev_state
    elif isinstance(prev_state, StageFrame):
        actors = OrderedDict(
            (
                a.actor_id,
                _SimActor(
                    actor_id=a.actor_id,
                    display_name=a.display_name,
                    x=a.x,
                    y=a.y,
                    facing=a.facing,
                    offstage=a.offstage,
                    speed=a.speed,
                ),
            )
            for a in prev_state.actors
        )
        sim_state = _SimState(
            map_ref=prev_state.map_ref,
            active_location=prev_state.active_location,
            is_outdoors=prev_state.is_outdoors,
            weather=prev_state.lighting.weather,
            music=prev_state.music,
            actors=actors,
            props=OrderedDict(),
            tile_overlays=[],
            cam_x=prev_state.camera.x,
            cam_y=prev_state.camera.y,
            cam_mode=prev_state.camera.mode,
            cam_follow_actor=prev_state.camera.follow_actor,
            cam_clamp=prev_state.camera.clamp,
            cam_black=prev_state.camera.is_black_viewport,
            cam_pan=None,
            lighting_mode=prev_state.lighting.lighting_mode,
            ambient_rgb=prev_state.lighting.ambient_rgb,
            bg_color_hex=prev_state.lighting.bg_color_hex,
            glow_rgb=prev_state.lighting.glow_rgb,
            glow_hold=prev_state.lighting.glow_hold,
            glow_elapsed_ms=0.0,
            fade_alpha=prev_state.lighting.fade_alpha,
            split_choice_index=prev_state.split_choice_index,
            farmer_name=prev_state.actor("farmer").display_name if prev_state.actor("farmer") else "Farmer",
        )
    return _compute_beat_duration_internal(beat, sim_state, pack)


def _evaluate_beat_at(
    entry_state: _SimState,
    tbeat: _TimelineBeat,
    elapsed_ms: int,
    beat_duration_ms: int,
    assets: EventAssetPack,
    *,
    commit_exit: bool = False,
) -> tuple[_SimState, dict[str, Any]]:
    """Simulate one Beat from entry_state at elapsed_ms (or commit full exit state when commit_exit=True)."""
    st = entry_state.clone()
    beat = tbeat.beat
    dt = float(beat_duration_ms if commit_exit else max(0, elapsed_ms))

    active_sounds: list[str] = []
    walk_ghosts: list[StageWalkGhost] = []
    actor_emotes: dict[str, int] = {}
    actor_jumps: dict[str, float] = {}
    actor_shakes: dict[str, tuple[float, float]] = {}
    actor_texts: dict[str, str] = {}
    actor_items: dict[str, str] = {}
    actor_eats: dict[str, str] = {}
    screen_flash_alpha = 0.0
    beat_cam_pan_meta: tuple[tuple[float, float], tuple[float, float], tuple[int, int], int] | None = None

    smooth_slides: list[ActorMotion] = []
    color_pulses: list[MoodAudioAction] = []
    async_fades: list[MoodAudioAction] = []
    beat_props_spawned: set[str] = set()

    for cue in beat.cues:
        if isinstance(cue, SpriteAction):
            actor = _ensure_actor(st, cue.actor, assets)
            if cue.mode == "pose":
                actor.active_anim = None
                actor.static_frame = cue.frame
                actor.flip = cue.flip
                actor.kiss_frame = (actor.actor_id == "farmer" and cue.frame == 101)
            elif cue.mode == "kiss_frame":
                actor.active_anim = None
                actor.kiss_frame = True
                actor.flip = cue.flip
                if actor.actor_id == "farmer":
                    actor.static_frame = 101
            elif cue.mode == "stop":
                actor.active_anim = None
                actor.kiss_frame = False
                actor.static_frame = cue.end_frame if cue.end_frame >= 0 else None
            elif cue.mode == "animate":
                frames, fms, amode, aflip, clip_id = _expand_clip_frames(cue, assets)
                if frames:
                    actor.active_anim = _ActiveAnim(
                        frames=frames,
                        frame_ms=fms,
                        mode=amode,
                        flip=aflip,
                        elapsed_ms=0.0,
                        clip_id=clip_id,
                    )
                    actor.static_frame = None
                    actor.kiss_frame = False
                    actor.flip = aflip

        elif isinstance(cue, ActorMotion):
            if cue.mode == "stop_patrols":
                for a in st.actors.values():
                    if a.active_walk is not None and a.active_walk.loop:
                        a.active_walk = None
                continue
            actor = _ensure_actor(st, cue.actor, assets)
            if cue.mode == "face" and cue.facing is not None:
                actor.facing = cue.facing % 4
            elif cue.mode == "warp":
                actor.offstage = cue.offstage or (cue.x <= -100 and cue.y <= -100)
                actor.x = -100.0 if actor.offstage else float(cue.x)
                actor.y = -100.0 if actor.offstage else float(cue.y)
                actor.active_walk = None
                if cue.facing is not None:
                    actor.facing = cue.facing % 4
            elif cue.mode == "set_speed":
                actor.speed = max(1, cue.speed)
            elif cue.mode == "position_offset":
                if cue.smooth_steps <= 1:
                    actor.pixel_offset_x += float(cue.dx_px)
                    actor.pixel_offset_y += float(cue.dy_px)
                else:
                    smooth_slides.append(cue)
            elif cue.mode == "draw_offset":
                actor.pixel_offset_x = float(cue.dx_px)
                actor.pixel_offset_y = float(cue.dy_px)

        elif isinstance(cue, WalkAction):
            actor = _ensure_actor(st, cue.actor, assets)
            if not cue.ignore_movement_anim and actor.active_anim is not None:
                actor.active_anim = None
                actor.static_frame = None
                actor.kiss_frame = False
            spd = cue.speed if cue.speed is not None else actor.speed
            if cue.speed is not None:
                actor.speed = max(1, cue.speed)
            legs, total_ms, g_pts, g_pauses = _build_walk_legs(
                actor.x, actor.y, cue.waypoints, spd, actor.facing, cue.final_facing
            )
            actor.active_walk = _ActiveWalk(
                legs=legs,
                total_ms=total_ms,
                elapsed_ms=0.0,
                final_facing=cue.final_facing,
                loop=cue.loop,
                ignore_movement_anim=cue.ignore_movement_anim,
            )
            if len(g_pts) >= 2:
                walk_ghosts.append(
                    StageWalkGhost(
                        actor_id=actor.actor_id,
                        points=tuple(g_pts),
                        waypoint_pauses=tuple(g_pauses),
                        final_facing=cue.final_facing,
                        blocking=cue.blocking,
                        loop=cue.loop,
                        beat_id=beat.id,
                    )
                )

        elif isinstance(cue, ActorFx):
            actor = _ensure_actor(st, cue.actor, assets)
            eff = cue.effect
            if eff == "emote":
                if dt < EMOTE_DURATION_MS:
                    actor_emotes[actor.actor_id] = cue.emote_id
            elif eff == "jump":
                if 0.0 <= dt < JUMP_DURATION_MS:
                    u = dt / JUMP_DURATION_MS
                    actor_jumps[actor.actor_id] = -abs(cue.velocity) * 2.8 * 4.0 * u * (1.0 - u)
            elif eff == "shake":
                dur = max(100, cue.duration_ms)
                if dt < dur:
                    sign = 1.0 if (int(dt // 45) % 2 == 0) else -1.0
                    actor_shakes[actor.actor_id] = (sign * 2.0, 0.0)
            elif eff == "jitter_start":
                actor.jittering = True
            elif eff == "jitter_stop":
                actor.jittering = False
            elif eff == "eyes":
                actor.eyes_state = cue.eye_state
            elif eff == "swim_start":
                actor.swimming = True
            elif eff == "swim_stop":
                actor.swimming = False
            elif eff == "hide_shadow":
                actor.hide_shadow = True
            elif eff == "show_shadow":
                actor.hide_shadow = False
            elif eff == "text_above_head":
                if dt < max(TEXT_ABOVE_HEAD_DURATION_MS, beat_duration_ms):
                    actor_texts[actor.actor_id] = cue.text
            elif eff == "farmer_eat":
                if dt < FARMER_EAT_DURATION_MS:
                    actor_eats[actor.actor_id] = cue.item_id

        elif isinstance(cue, OutfitAction):
            actor = _ensure_actor(st, cue.actor, assets)
            if cue.outfit_id is None and not cue.raw_suffix:
                if cue.apply_sprite:
                    actor.outfit_id = None
                    actor.outfit_suffix = ""
                if cue.apply_portrait:
                    actor.portrait_outfit_id = None
                    actor.portrait_suffix = ""
            else:
                outfit = assets.get_outfit(cue.outfit_id) if cue.outfit_id else None
                suffix = outfit.suffix if outfit is not None else cue.raw_suffix
                if cue.apply_sprite:
                    actor.outfit_id = outfit.id if outfit is not None else None
                    actor.outfit_suffix = suffix
                if cue.apply_portrait:
                    actor.portrait_outfit_id = outfit.id if outfit is not None else None
                    actor.portrait_suffix = suffix

        elif isinstance(cue, PropAction):
            px, py = cue.x, cue.y
            if (px is None or py is None) and cue.actor and cue.actor in st.actors:
                a = st.actors[cue.actor]
                px = a.x if px is None else px
                py = a.y if py is None else py
            px = 0.0 if px is None else float(px)
            py = 0.0 if py is None else float(py)

            if cue.mode == "remove_prop":
                if cue.clear_all:
                    st.props.clear()
                elif cue.instance_id and cue.instance_id in st.props:
                    st.props.pop(cue.instance_id, None)
                else:
                    for k in list(st.props.keys()):
                        pr = st.props[k]
                        if abs(pr.origin_x - px) < 0.75 and abs(pr.origin_y - py) < 0.75:
                            st.props.pop(k, None)
                            break
            elif cue.mode == "spawn_temp_actor" and cue.temp_actor_id:
                ta = assets.get_temp_actor(cue.temp_actor_id)
                eff_name = cue.instance_name or (ta.slug if ta is not None else cue.temp_actor_id)
                st.actors[eff_name] = _SimActor(
                    actor_id=eff_name,
                    display_name=(ta.display_name or ta.name or eff_name) if ta is not None else eff_name,
                    x=px,
                    y=py,
                    facing=cue.facing % 4,
                    is_temp_actor=True,
                    temp_actor_id=ta.id if ta is not None else cue.temp_actor_id,
                    frame_size=(ta.frame_width, ta.frame_height) if ta is not None else (16, 32),
                    placeholder=bool(ta.placeholder) if ta is not None else False,
                    placeholder_description=ta.placeholder_description if ta is not None else "",
                )
            elif cue.mode == "spawn_prop" and cue.prop_asset_id:
                prop = assets.get_prop(cue.prop_asset_id)
                iid = cue.instance_id or f"{beat.id}_{cue.id}"
                if prop is not None:
                    st.props[iid] = _SimProp(
                        instance_id=iid,
                        kind="prop_asset",
                        origin_x=px,
                        origin_y=py,
                        depth_mode=cue.depth_mode,
                        prop_asset_id=prop.id,
                        frame_count=prop.frame_count,
                        frame_ms=prop.frame_ms,
                        mode=prop.mode,
                        loops=prop.loops,
                        frame_size=(prop.frame_width, prop.frame_height),
                        src_x=prop.src_x,
                        src_y=prop.src_y,
                        scale=prop.scale,
                        flip=cue.flip,
                        color_hex=cue.color_hex,
                        motion=cue.motion,
                        acceleration=cue.acceleration,
                        age_ms=0.0,
                        placeholder=prop.placeholder,
                        placeholder_description=prop.placeholder_description,
                    )
                    beat_props_spawned.add(iid)
            elif cue.mode == "spawn_item":
                iid = cue.instance_id or f"{beat.id}_{cue.id}"
                if cue.big_craftable_id:
                    st.props[iid] = _SimProp(instance_id=iid, kind="big_craftable", origin_x=px, origin_y=py, depth_mode=cue.depth_mode, big_craftable_id=cue.big_craftable_id, frame_size=(16, 32), flip=cue.flip)
                    beat_props_spawned.add(iid)
                elif cue.item_id:
                    st.props[iid] = _SimProp(instance_id=iid, kind="item", origin_x=px, origin_y=py, depth_mode=cue.depth_mode, item_id=cue.item_id, flip=cue.flip)
                    beat_props_spawned.add(iid)
            elif cue.mode == "fx_preset":
                p = cue.preset
                if p in ("screen_flash", "thunder_flash"):
                    if dt < SCREEN_FLASH_DURATION_MS:
                        screen_flash_alpha = max(screen_flash_alpha, max(0.0, min(1.0, cue.intensity * (1.0 - dt / SCREEN_FLASH_DURATION_MS))))
                    if p == "thunder_flash":
                        active_sounds.append("thunder")
                else:
                    iid = cue.instance_id or f"fx_{beat.id}_{cue.id}"
                    fw, fh, fc, fms = _PRESET_DEFAULTS.get(p, (16, 16, 8, 60))
                    st.props[iid] = _SimProp(
                        instance_id=iid,
                        kind="lantern" if p == "lantern_glow" else "fx_preset",
                        origin_x=px,
                        origin_y=py,
                        depth_mode="front" if p in ("floating_heart", "sparkles", "sword_swipe") else cue.depth_mode,
                        preset=p,
                        frame_count=cue.preset_frames or fc,
                        frame_ms=cue.preset_frame_ms or fms,
                        mode="loop" if p == "lantern_glow" else "once",
                        loops=999 if p == "lantern_glow" else 1,
                        frame_size=(fw, fh),
                        flip=cue.flip,
                        color_hex=cue.color_hex,
                        motion=cue.motion,
                        acceleration=cue.acceleration,
                        light_radius=cue.light_radius if p == "lantern_glow" else 0,
                        age_ms=0.0,
                    )
                    beat_props_spawned.add(iid)

        elif isinstance(cue, CameraAction):
            if cue.mode == "follow_farmer":
                st.cam_mode = "follow"
                st.cam_follow_actor = "farmer"
                st.cam_black = False
                st.fade_alpha = 0.0
                st.cam_pan = None
                if "farmer" in st.actors and not st.actors["farmer"].offstage:
                    st.cam_x, st.cam_y = st.actors["farmer"].x, st.actors["farmer"].y
            elif cue.mode in ("snap_tile", "snap_actor"):
                tx, ty = float(cue.x), float(cue.y)
                if cue.mode == "snap_actor" and cue.actor and cue.actor in st.actors:
                    tx, ty = st.actors[cue.actor].x, st.actors[cue.actor].y
                st.cam_x, st.cam_y = tx, ty
                st.cam_clamp = cue.clamp
                st.cam_pan = None
                st.cam_black = (tx <= -100 and ty <= -100)
                if not st.cam_black:
                    # Stardew's `viewport x y` un-blacks `-1000 -1000` / stay_black curtains immediately.
                    st.fade_alpha = 0.0
                st.cam_mode = "black" if st.cam_black else ("actor" if cue.mode == "snap_actor" else "tile")
                st.cam_follow_actor = cue.actor if cue.mode == "snap_actor" else None
            elif cue.mode in ("pan_to_tile", "pan_to_actor"):
                tx, ty = float(cue.x), float(cue.y)
                if cue.mode == "pan_to_actor" and cue.actor and cue.actor in st.actors:
                    tx, ty = st.actors[cue.actor].x, st.actors[cue.actor].y
                dur = max(16, cue.duration_ms)
                vx, vy, ex, ey = snap_camera_pan(st.cam_x, st.cam_y, tx, ty, dur, pan_velocity=cue.pan_velocity)
                st.cam_pan = _ActiveCameraPan(st.cam_x, st.cam_y, ex, ey, vx, vy, dur, 0.0)
                st.cam_mode = "pan"
                st.cam_black = False
                st.fade_alpha = 0.0
                beat_cam_pan_meta = ((st.cam_x, st.cam_y), (ex, ey), (vx, vy), dur)

        elif isinstance(cue, MoodAudioAction):
            m = cue.mode
            if m == "ambient":
                st.lighting_mode = cue.lighting_mode
                st.ambient_rgb = mood_to_stardew_ambient(
                    AmbientMood(
                        lighting_mode=cue.lighting_mode,
                        tint_hex=cue.tint_hex,
                        darkness=cue.darkness,
                        ambient_rgb=cue.ambient_rgb,
                    )
                )
            elif m == "glow":
                st.glow_rgb = parse_hex_rgb(cue.tint_hex)
                st.glow_hold = cue.hold
                st.glow_elapsed_ms = 0.0
            elif m == "stop_glow":
                st.glow_rgb = None
                st.glow_hold = False
                st.glow_elapsed_ms = 0.0
            elif m == "color_pulse":
                if cue.pulse_colors:
                    color_pulses.append(cue)
            elif m == "bg_color":
                st.bg_color_hex = cue.tint_hex
            elif m in ("fade_out_async", "fade_in_async"):
                async_fades.append(cue)
            elif m == "play_music":
                st.music = cue.track_or_cue or "none"
            elif m == "stop_music":
                st.music = "none"
            elif m == "play_sound" and cue.track_or_cue:
                active_sounds.append(cue.track_or_cue)

        elif isinstance(cue, TileAction):
            st.tile_overlays.append(
                StageTileOverlay(
                    mode=cue.mode,
                    layer=cue.layer,
                    x=cue.x,
                    y=cue.y,
                    width=cue.width,
                    height=cue.height,
                    tile_index=cue.tile_index,
                )
            )

        elif isinstance(cue, StoryEffect):
            if cue.mode == "item_above_head" and dt < ITEM_ABOVE_HEAD_DURATION_MS:
                actor_items["farmer"] = cue.target_id

    anchor = beat.anchor
    if isinstance(anchor, WalkAction):
        actor = _ensure_actor(st, anchor.actor, assets)
        if not anchor.ignore_movement_anim and actor.active_anim is not None:
            actor.active_anim = None
            actor.static_frame = None
            actor.kiss_frame = False
        spd = anchor.speed if anchor.speed is not None else actor.speed
        if anchor.speed is not None:
            actor.speed = max(1, anchor.speed)
        legs, total_ms, g_pts, g_pauses = _build_walk_legs(
            actor.x, actor.y, anchor.waypoints, spd, actor.facing, anchor.final_facing
        )
        actor.active_walk = _ActiveWalk(
            legs=legs,
            total_ms=total_ms,
            elapsed_ms=0.0,
            final_facing=anchor.final_facing,
            loop=anchor.loop,
            ignore_movement_anim=anchor.ignore_movement_anim,
        )
        if len(g_pts) >= 2:
            walk_ghosts.append(
                StageWalkGhost(
                    actor_id=actor.actor_id,
                    points=tuple(g_pts),
                    waypoint_pauses=tuple(g_pauses),
                    final_facing=anchor.final_facing,
                    blocking=True,
                    loop=anchor.loop,
                    beat_id=beat.id,
                )
            )
    elif isinstance(anchor, ChoiceAnchor) and anchor.mode == "set_split" and tbeat.resolved_choice_index is not None:
        st.split_choice_index = tbeat.resolved_choice_index
    elif isinstance(anchor, RawCommand):
        # Stardew's C# minigame cutscenes (e.g. AbigailGame) return to the scene unfaded.
        if any(cmd.strip().startswith(("cutscene AbigailGame", "updateMinigame")) for cmd in anchor.commands):
            st.fade_alpha = 0.0

    if smooth_slides:
        step_ms = max(16, smooth_slides[0].step_ms)
        for slide in smooth_slides:
            actor = _ensure_actor(st, slide.actor, assets)
            slide_dur = max(1.0, float(slide.smooth_steps * step_ms))
            frac = 1.0 if commit_exit else min(1.0, max(0.0, dt / slide_dur))
            actor.pixel_offset_x += slide.dx_px * frac
            actor.pixel_offset_y += slide.dy_px * frac

    actor_walk_cycles: dict[str, int] = {}
    actor_walking_flags: dict[str, bool] = {}
    actor_sampled_frames: dict[str, int | None] = {}
    for aid, actor in st.actors.items():
        if actor.active_walk is not None:
            wx, wy, wf, wcyc, walking, done = _sample_walk(actor.active_walk, dt)
            actor.x = wx
            actor.y = wy
            actor.facing = wf
            actor_walk_cycles[aid] = wcyc
            actor_walking_flags[aid] = walking
            if commit_exit:
                if done:
                    actor.active_walk = None
                else:
                    actor.active_walk.elapsed_ms += dt
        else:
            actor_walk_cycles[aid] = 0
            actor_walking_flags[aid] = False

        if actor.active_anim is not None:
            fr, flp, alive = _sample_anim(actor.active_anim, dt)
            actor_sampled_frames[aid] = fr
            actor.flip = flp
            if commit_exit:
                if alive:
                    actor.active_anim.elapsed_ms += dt
                else:
                    if actor.active_anim.mode == "hold_last" and fr is not None:
                        actor.static_frame = fr
                    actor.active_anim = None
        else:
            actor_sampled_frames[aid] = actor.static_frame

        if actor.jittering and aid not in actor_shakes:
            sign = 1.0 if (int(dt // 35) % 2 == 0) else -1.0
            actor_shakes[aid] = (sign * 1.5, 0.0)

    evaluated_props: list[StagePropState] = []
    for iid in list(st.props.keys()):
        pr = st.props[iid]
        sampled = pr.evaluate(dt)
        if sampled is not None:
            evaluated_props.append(sampled)
        if commit_exit:
            if sampled is None:
                st.props.pop(iid, None)
            else:
                pr.age_ms += dt

    if st.cam_pan is not None:
        pan = st.cam_pan
        u = 1.0 if pan.duration_ms <= 0 else min(1.0, max(0.0, (pan.elapsed_ms + dt) / pan.duration_ms))
        st.cam_x = pan.start_x + (pan.end_x - pan.start_x) * u
        st.cam_y = pan.start_y + (pan.end_y - pan.start_y) * u
        if beat_cam_pan_meta is None:
            beat_cam_pan_meta = ((pan.start_x, pan.start_y), (pan.end_x, pan.end_y), (pan.vx, pan.vy), pan.duration_ms)
        if commit_exit:
            pan.elapsed_ms += dt
            if pan.elapsed_ms >= pan.duration_ms:
                st.cam_x, st.cam_y = pan.end_x, pan.end_y
                st.cam_pan = None
                st.cam_mode = "tile"
    elif st.cam_mode == "follow" and st.cam_follow_actor and st.cam_follow_actor in st.actors:
        fa = st.actors[st.cam_follow_actor]
        if not fa.offstage:
            st.cam_x, st.cam_y = fa.x, fa.y

    glow_rgb = st.glow_rgb
    glow_alpha = 0.0
    if color_pulses:
        cp = color_pulses[-1]
        interval = max(16, cp.pulse_interval_ms)
        idx = int(dt // interval)
        if idx < len(cp.pulse_colors):
            glow_rgb = parse_hex_rgb(cp.pulse_colors[idx])
            within = (dt % interval) / interval
            glow_alpha = max(0.0, 0.55 * (1.0 - within))
        if commit_exit:
            st.glow_rgb = None
            st.glow_hold = False
    elif st.glow_rgb is not None:
        if st.glow_hold:
            glow_alpha = 0.42
        else:
            age = st.glow_elapsed_ms + dt
            if age < GLOW_FADE_DURATION_MS:
                glow_alpha = 0.55 * (1.0 - age / GLOW_FADE_DURATION_MS)
            else:
                glow_rgb = None
                glow_alpha = 0.0
                if commit_exit:
                    st.glow_rgb = None
        if commit_exit and st.glow_rgb is not None:
            st.glow_elapsed_ms += dt

    fade_alpha = st.fade_alpha
    if isinstance(anchor, FadeAnchor):
        fdur = max(1.0, float(fade_duration_ms(anchor.speed)))
        u = 1.0 if commit_exit else min(1.0, max(0.0, dt / fdur))
        if anchor.direction == "to_black":
            fade_alpha = max(fade_alpha, u)
        else:
            if st.cam_black and not (st.cam_x <= -100 and st.cam_y <= -100):
                st.cam_black = False
                if st.cam_mode == "black":
                    st.cam_mode = "tile"
            fade_alpha = min(fade_alpha, 1.0 - u) if fade_alpha > 0.0 else (1.0 - u)
        if commit_exit:
            st.fade_alpha = 1.0 if anchor.direction == "to_black" else 0.0
    elif async_fades:
        af = async_fades[-1]
        fdur = max(1.0, float(fade_duration_ms(af.speed)))
        u = 1.0 if commit_exit else min(1.0, max(0.0, dt / fdur))
        if af.mode == "fade_out_async":
            fade_alpha = max(fade_alpha, u)
            if commit_exit:
                st.fade_alpha = 1.0
        else:
            if st.cam_black and not (st.cam_x <= -100 and st.cam_y <= -100):
                st.cam_black = False
                if st.cam_mode == "black":
                    st.cam_mode = "tile"
            fade_alpha = 0.0 if (st.fade_alpha <= 0.0 and not commit_exit) else max(0.0, min(st.fade_alpha, 1.0 - u))
            if commit_exit:
                st.fade_alpha = 0.0

    dialogue_overlay: StageDialogueOverlay | None = None
    waiting_for_choice = False
    if isinstance(anchor, DialogueAnchor):
        raw_text = _resolve_dialogue_text(anchor, st.split_choice_index)
        clean_text = _clean_dialogue_display_text(raw_text, farmer_gender=st.farmer_gender)
        parsed_pages = dialogue_pages(clean_text, farmer=st.farmer_name)
        pages_tuple = tuple(p.lines for p in parsed_pages) if parsed_pages else ((clean_text,) if clean_text else ())
        emotions_tuple = tuple(p.portrait for p in parsed_pages) if parsed_pages else (0,)
        page_idx = min(len(pages_tuple) - 1, int(dt // DEFAULT_DIALOGUE_PAGE_MS)) if pages_tuple else 0
        emo = emotions_tuple[page_idx] if page_idx < len(emotions_tuple) else 0
        speaker = st.actors.get(anchor.actor)
        show_portrait = anchor.style not in ("message", "banner") and anchor.actor != "farmer"
        if speaker is not None and speaker.is_temp_actor:
            ta = assets.get_temp_actor(speaker.temp_actor_id)
            if ta is not None and ta.portrait_ref is None:
                show_portrait = False
        dialogue_overlay = StageDialogueOverlay(
            style=anchor.style,
            speaker_id="" if anchor.style == "message" else anchor.actor,
            display_name="" if anchor.style == "message" else (
                speaker.display_name
                if speaker is not None
                else _actor_display_name(anchor.actor, assets, st.farmer_name, npc_name=st.npc_name)
            ),
            raw_text=raw_text,
            pages=pages_tuple,
            page_emotions=emotions_tuple,
            current_page=page_idx,
            emotion_index=emo,
            portrait_outfit_id=speaker.portrait_outfit_id if speaker is not None else None,
            portrait_suffix=speaker.portrait_suffix if speaker is not None else "",
            show_portrait=show_portrait,
            banner_color=anchor.banner_color,
        )
    elif isinstance(anchor, ChoiceAnchor) and not tbeat.choice_resolved and anchor.mode != "conditional_branch":
        waiting_for_choice = True
        if anchor.mode == "quick_reply":
            options = tuple(opt.label for opt in anchor.quick_options)
            bids: tuple[str, ...] = ()
        elif anchor.mode == "branch":
            options = tuple(opt.label for opt in anchor.branch_options)
            bids = tuple(opt.branch_id for opt in anchor.branch_options)
        else:
            options = tuple(anchor.split_options)
            bids = ()
        dialogue_overlay = StageDialogueOverlay(
            style="choice",
            raw_text=anchor.prompt,
            show_portrait=False,
            choice_prompt=anchor.prompt,
            choice_mode=anchor.mode,
            choice_options=options,
            choice_branch_ids=bids,
        )

    extras = {
        "active_sounds": tuple(active_sounds),
        "walk_ghosts": tuple(walk_ghosts),
        "actor_emotes": actor_emotes,
        "actor_jumps": actor_jumps,
        "actor_shakes": actor_shakes,
        "actor_texts": actor_texts,
        "actor_items": actor_items,
        "actor_eats": actor_eats,
        "actor_walk_cycles": actor_walk_cycles,
        "actor_walking_flags": actor_walking_flags,
        "actor_sampled_frames": actor_sampled_frames,
        "evaluated_props": tuple(evaluated_props),
        "glow_rgb": glow_rgb,
        "glow_alpha": glow_alpha,
        "screen_flash_alpha": screen_flash_alpha,
        "fade_alpha": fade_alpha,
        "dialogue": dialogue_overlay,
        "waiting_for_choice": waiting_for_choice,
        "cam_pan_meta": beat_cam_pan_meta,
    }
    return st, extras


def _build_lighting_state(st: _SimState, extras: dict[str, Any] | None = None) -> StageLightingState:
    extras = extras or {}
    rainy_outdoor = st.is_outdoors and _is_rainy_weather(st.weather)
    if st.lighting_mode == "unlit_bright":
        multiply_rgb = (255, 255, 255)
        ambient_rgb = (0, 0, 0)
        rain_overrides = False
    elif st.lighting_mode == "natural":
        ambient_rgb = None
        rain_overrides = rainy_outdoor
        multiply_rgb = RAINY_TWILIGHT_MULTIPLY_RGB if rainy_outdoor else (255, 255, 255)
    else:
        ambient_rgb = st.ambient_rgb
        rain_overrides = rainy_outdoor
        if ambient_rgb is not None:
            multiply_rgb = stardew_ambient_to_multiply_rgb(*ambient_rgb)
        else:
            multiply_rgb = (255, 255, 255)

    return StageLightingState(
        lighting_mode=st.lighting_mode,
        ambient_rgb=ambient_rgb,
        multiply_rgb=multiply_rgb,
        rain_overrides_ambient=rain_overrides,
        weather=st.weather,
        bg_color_hex=st.bg_color_hex,
        glow_rgb=extras.get("glow_rgb", st.glow_rgb),
        glow_alpha=float(extras.get("glow_alpha", 0.42 if st.glow_hold and st.glow_rgb else 0.0)),
        glow_hold=st.glow_hold,
        screen_flash_alpha=float(extras.get("screen_flash_alpha", 0.0)),
        fade_alpha=float(extras.get("fade_alpha", st.fade_alpha)),
    )


def _state_to_frame(
    st: _SimState,
    tcut: _TimelineCut,
    *,
    cut_index: int,
    total_cuts: int,
    beat_index: int,
    beat_id: str | None,
    elapsed_ms: int,
    beat_duration_ms: int,
    choice_path: tuple[Any, ...],
    in_branch_id: str | None,
    branch_stack: tuple[str, ...],
    extras: dict[str, Any] | None = None,
    finished: bool = False,
) -> StageFrame:
    extras = extras or {}
    actor_emotes = extras.get("actor_emotes", {})
    actor_jumps = extras.get("actor_jumps", {})
    actor_shakes = extras.get("actor_shakes", {})
    actor_texts = extras.get("actor_texts", {})
    actor_items = extras.get("actor_items", {})
    actor_eats = extras.get("actor_eats", {})
    actor_walk_cycles = extras.get("actor_walk_cycles", {})
    actor_walking_flags = extras.get("actor_walking_flags", {})
    actor_sampled_frames = extras.get("actor_sampled_frames", {})

    actor_states: list[StageActorState] = []
    for aid, a in st.actors.items():
        if aid in actor_sampled_frames:
            fr = actor_sampled_frames[aid]
        else:
            fr = a.static_frame
            if fr is None and a.active_anim is not None:
                fr, _, _ = _sample_anim(a.active_anim, 0.0)
        actor_states.append(
            StageActorState(
                actor_id=a.actor_id,
                display_name=a.display_name,
                x=a.x,
                y=a.y,
                facing=a.facing,
                offstage=a.offstage,
                frame_index=fr,
                walk_cycle_frame=actor_walk_cycles.get(aid, 0),
                flip=a.flip,
                kiss_frame=a.kiss_frame,
                outfit_id=a.outfit_id,
                outfit_suffix=a.outfit_suffix,
                portrait_outfit_id=a.portrait_outfit_id,
                portrait_suffix=a.portrait_suffix,
                pixel_offset=(a.pixel_offset_x, a.pixel_offset_y),
                jump_offset_px=actor_jumps.get(aid, 0.0),
                shake_offset_px=actor_shakes.get(aid, (0.0, 0.0)),
                eyes_state=a.eyes_state,
                eating_item_id=actor_eats.get(aid),
                swimming=a.swimming,
                hide_shadow=a.hide_shadow,
                emote_id=actor_emotes.get(aid),
                text_above_head=actor_texts.get(aid),
                item_above_head=actor_items.get(aid),
                is_temp_actor=a.is_temp_actor,
                temp_actor_id=a.temp_actor_id,
                frame_size=a.frame_size,
                placeholder=a.placeholder,
                placeholder_description=a.placeholder_description,
                speed=a.speed,
                active_clip_id=a.active_anim.clip_id if a.active_anim is not None else None,
                is_walking=actor_walking_flags.get(aid, False),
            )
        )

    if "evaluated_props" in extras:
        prop_states = extras["evaluated_props"]
    else:
        prop_states = tuple(p for p in (pr.evaluate(0.0) for pr in st.props.values()) if p is not None)

    cam_pan_meta = extras.get("cam_pan_meta")
    camera_state = StageCameraState(
        x=st.cam_x,
        y=st.cam_y,
        viewport_tiles=DEFAULT_VIEWPORT_TILES,
        mode=st.cam_mode,
        follow_actor=st.cam_follow_actor,
        clamp=st.cam_clamp,
        pan_start=cam_pan_meta[0] if cam_pan_meta else None,
        pan_end=cam_pan_meta[1] if cam_pan_meta else None,
        pan_velocity=cam_pan_meta[2] if cam_pan_meta else None,
        pan_duration_ms=cam_pan_meta[3] if cam_pan_meta else 0,
        is_black_viewport=st.cam_black,
    )

    return StageFrame(
        cut_index=cut_index,
        cut_id=tcut.cut.id,
        cut_name=tcut.cut.name,
        beat_index=beat_index,
        beat_id=beat_id,
        elapsed_ms=max(0, int(elapsed_ms)),
        beat_duration_ms=max(0, int(beat_duration_ms)),
        choice_path=choice_path,
        map_ref=st.map_ref,
        active_location=st.active_location,
        is_outdoors=st.is_outdoors,
        music=st.music,
        active_sounds=extras.get("active_sounds", ()),
        actors=tuple(actor_states),
        props=prop_states,
        tile_overlays=tuple(st.tile_overlays),
        camera=camera_state,
        lighting=_build_lighting_state(st, extras),
        dialogue=extras.get("dialogue"),
        walk_ghosts=extras.get("walk_ghosts", ()),
        waiting_for_choice=bool(extras.get("waiting_for_choice", False)),
        in_branch_id=in_branch_id,
        branch_stack=branch_stack,
        total_beats_in_cut=len(tcut.beats),
        total_cuts=total_cuts,
        finished=finished,
        split_choice_index=st.split_choice_index,
    )


def _map_meta_key(map_meta: Any) -> str:
    if map_meta is None:
        return ""
    if isinstance(map_meta, dict):
        return f"d:{map_meta.get('is_outdoors', '')}"
    return f"o:{getattr(map_meta, 'is_outdoors', '')}"


def _digest_obj(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()


def _get_or_create_run(
    event: StoryEvent | dict[str, Any],
    assets: EventAssetPack | dict[str, Any] | None,
    choice_path: tuple[Any, ...],
    *,
    map_meta: Any,
    farmer_gender: str,
    farmer_name: str,
    npc_name: str | None = None,
) -> _CachedRun:
    ev = event if isinstance(event, StoryEvent) else parse_event(event)
    pack = assets if isinstance(assets, EventAssetPack) else parse_event_assets(assets)
    resolved_npc_name = _resolve_npc_display_name(ev, npc_name)
    mkey = _map_meta_key(map_meta)

    id_key = (id(ev), id(pack), choice_path, farmer_gender, farmer_name, resolved_npc_name, mkey)
    cached = _IDENTITY_CACHE.get(id_key)
    if cached is not None and cached.event is ev and cached.assets is pack:
        _IDENTITY_CACHE.move_to_end(id_key)
        return cached

    ev_digest = _digest_obj(serialize_event(ev))
    as_digest = _digest_obj(serialize_event_assets(pack))
    dig_key = (ev_digest, as_digest, choice_path, farmer_gender, farmer_name, resolved_npc_name, mkey)
    cached_dig = _DIGEST_CACHE.get(dig_key)
    if cached_dig is not None:
        _DIGEST_CACHE.move_to_end(dig_key)
        _IDENTITY_CACHE[id_key] = cached_dig
        _IDENTITY_CACHE.move_to_end(id_key)
        while len(_IDENTITY_CACHE) > _MAX_CACHE_RUNS:
            _IDENTITY_CACHE.popitem(last=False)
        return cached_dig

    timeline, choice_locs = _resolve_timeline(ev, choice_path)
    run = _CachedRun(
        event=ev,
        assets=pack,
        choice_path=choice_path,
        farmer_gender=farmer_gender,
        farmer_name=farmer_name,
        npc_name=resolved_npc_name,
        timeline=timeline,
        cut_entry_states=[None] * len(timeline),
        beat_entry_states=[[None] * len(tc.beats) for tc in timeline],
        beat_durations=[[None] * len(tc.beats) for tc in timeline],
        choice_locations=choice_locs,
    )
    _IDENTITY_CACHE[id_key] = run
    _DIGEST_CACHE[dig_key] = run
    while len(_IDENTITY_CACHE) > _MAX_CACHE_RUNS:
        _IDENTITY_CACHE.popitem(last=False)
    while len(_DIGEST_CACHE) > _MAX_CACHE_RUNS:
        _DIGEST_CACHE.popitem(last=False)
    return run


def _ensure_cut_entry_state(run: _CachedRun, cut_index: int, map_meta: Any) -> _SimState:
    existing = run.cut_entry_states[cut_index]
    if existing is not None:
        return existing

    prev_state: _SimState | None = None
    if cut_index > 0:
        prev_cut = run.timeline[cut_index - 1]
        if prev_cut.beats:
            last_idx = len(prev_cut.beats) - 1
            last_entry = _ensure_beat_entry_state(run, cut_index - 1, last_idx, map_meta)
            last_tbeat = prev_cut.beats[last_idx]
            dur = _ensure_beat_duration(run, cut_index - 1, last_idx, last_entry)
            prev_state, _ = _evaluate_beat_at(
                last_entry, last_tbeat, dur, dur, run.assets, commit_exit=True
            )
        else:
            prev_state = _ensure_cut_entry_state(run, cut_index - 1, map_meta)

    st = _apply_cut_setup(
        run.timeline[cut_index].cut,
        prev_state,
        run.event,
        run.assets,
        is_cut0=(cut_index == 0),
        map_meta=map_meta,
        farmer_name=run.farmer_name,
        farmer_gender=run.farmer_gender,
        npc_name=run.npc_name,
    )
    run.cut_entry_states[cut_index] = st
    return st


def _ensure_beat_duration(run: _CachedRun, cut_index: int, beat_index: int, entry_state: _SimState) -> int:
    cached = run.beat_durations[cut_index][beat_index]
    if cached is not None:
        return cached
    tbeat = run.timeline[cut_index].beats[beat_index]
    dur = _compute_beat_duration_internal(
        tbeat.beat, entry_state, run.assets, choice_resolved=tbeat.choice_resolved
    )
    run.beat_durations[cut_index][beat_index] = dur
    return dur


def _ensure_beat_entry_state(run: _CachedRun, cut_index: int, beat_index: int, map_meta: Any) -> _SimState:
    existing = run.beat_entry_states[cut_index][beat_index]
    if existing is not None:
        return existing

    start_idx = beat_index
    while start_idx > 0 and run.beat_entry_states[cut_index][start_idx] is None:
        start_idx -= 1

    if run.beat_entry_states[cut_index][start_idx] is None:
        run.beat_entry_states[cut_index][0] = _ensure_cut_entry_state(run, cut_index, map_meta)
        start_idx = 0

    cur_state = run.beat_entry_states[cut_index][start_idx]
    assert cur_state is not None
    beats = run.timeline[cut_index].beats
    for i in range(start_idx, beat_index):
        dur = _ensure_beat_duration(run, cut_index, i, cur_state)
        cur_state, _ = _evaluate_beat_at(cur_state, beats[i], dur, dur, run.assets, commit_exit=True)
        run.beat_entry_states[cut_index][i + 1] = cur_state
    return cur_state


def evaluate_scene_at(
    event: StoryEvent | dict[str, Any],
    assets: EventAssetPack | dict[str, Any] | None = None,
    cut_index: int = 0,
    beat_index: int = 0,
    elapsed_ms: int = 0,
    choice_path: tuple[Any, ...] = (),
    *,
    map_meta: Any = None,
    farmer_gender: str = "female",
    farmer_name: str = "Farmer",
    npc_name: str | None = None,
) -> StageFrame:
    """Evaluate a v2 StoryEvent deterministically at (cut_index, beat_index, elapsed_ms, choice_path)."""
    norm_path = _normalize_choice_path(choice_path)
    run = _get_or_create_run(
        event,
        assets,
        norm_path,
        map_meta=map_meta,
        farmer_gender=farmer_gender,
        farmer_name=farmer_name,
        npc_name=npc_name,
    )
    total_cuts = len(run.timeline)
    clamped_cut = max(0, min(int(cut_index), total_cuts - 1))
    tcut = run.timeline[clamped_cut]

    if beat_index < 0 or not tcut.beats:
        st = _ensure_cut_entry_state(run, clamped_cut, map_meta)
        finished = (not tcut.beats) and (clamped_cut == total_cuts - 1) and (beat_index >= 0)
        return _state_to_frame(
            st,
            tcut,
            cut_index=clamped_cut,
            total_cuts=total_cuts,
            beat_index=-1 if beat_index < 0 else 0,
            beat_id=None,
            elapsed_ms=max(0, int(elapsed_ms)),
            beat_duration_ms=0,
            choice_path=norm_path,
            in_branch_id=tcut.in_branch_id,
            branch_stack=tcut.branch_stack,
            finished=finished,
        )

    clamped_beat = max(0, min(int(beat_index), len(tcut.beats) - 1))
    tbeat = tcut.beats[clamped_beat]
    entry_state = _ensure_beat_entry_state(run, clamped_cut, clamped_beat, map_meta)
    dur = _ensure_beat_duration(run, clamped_cut, clamped_beat, entry_state)
    eval_state, extras = _evaluate_beat_at(
        entry_state, tbeat, max(0, int(elapsed_ms)), dur, run.assets, commit_exit=False
    )

    is_last_overall = (clamped_cut == total_cuts - 1) and (clamped_beat == len(tcut.beats) - 1)
    finished = (
        is_last_overall
        and not extras.get("waiting_for_choice", False)
        and int(elapsed_ms) >= dur
        and dur > 0
    )

    return _state_to_frame(
        eval_state,
        tcut,
        cut_index=clamped_cut,
        total_cuts=total_cuts,
        beat_index=clamped_beat,
        beat_id=tbeat.beat.id,
        elapsed_ms=max(0, int(elapsed_ms)),
        beat_duration_ms=dur,
        choice_path=norm_path,
        in_branch_id=tbeat.in_branch_id,
        branch_stack=tbeat.branch_stack,
        extras=extras,
        finished=finished,
    )


def advance_playback_cursor(
    event: StoryEvent | dict[str, Any],
    cut_index: int,
    beat_index: int,
    elapsed_ms: int,
    delta_ms: int,
    choice_path: tuple[Any, ...] = (),
    *,
    assets: EventAssetPack | dict[str, Any] | None = None,
    map_meta: Any = None,
    farmer_gender: str = "female",
    farmer_name: str = "Farmer",
    npc_name: str | None = None,
) -> PlaybackCursor:
    """Advance live playback cursor by ``delta_ms`` across beats and scene cuts cleanly.

    Pauses deterministically on unresolved interactive choices (``waiting_for_choice=True``)
    and stops cleanly at the end of the event (``finished=True``).
    """
    norm_path = _normalize_choice_path(choice_path)
    run = _get_or_create_run(
        event,
        assets,
        norm_path,
        map_meta=map_meta,
        farmer_gender=farmer_gender,
        farmer_name=farmer_name,
        npc_name=npc_name,
    )
    total_cuts = len(run.timeline)
    cur_cut = max(0, min(int(cut_index), total_cuts - 1))
    cur_beat = int(beat_index)
    remaining = max(0, int(elapsed_ms)) + max(0, int(delta_ms))

    if cur_beat < 0:
        cur_beat = 0

    safety_steps = 0
    while safety_steps < 1024:
        safety_steps += 1
        tcut = run.timeline[cur_cut]
        if cur_beat >= len(tcut.beats):
            if cur_cut + 1 < total_cuts:
                cur_cut += 1
                cur_beat = 0
                continue
            return PlaybackCursor(
                cut_index=cur_cut,
                beat_index=max(0, len(tcut.beats) - 1),
                elapsed_ms=0,
                choice_path=norm_path,
                waiting_for_choice=False,
                finished=True,
            )

        tbeat = tcut.beats[cur_beat]
        if (
            isinstance(tbeat.beat.anchor, ChoiceAnchor)
            and not tbeat.choice_resolved
            and tbeat.beat.anchor.mode != "conditional_branch"
        ):
            return PlaybackCursor(
                cut_index=cur_cut,
                beat_index=cur_beat,
                elapsed_ms=0,
                choice_path=norm_path,
                waiting_for_choice=True,
                finished=False,
            )

        entry_state = _ensure_beat_entry_state(run, cur_cut, cur_beat, map_meta)
        dur = _ensure_beat_duration(run, cur_cut, cur_beat, entry_state)

        if dur > 0 and remaining < dur:
            return PlaybackCursor(
                cut_index=cur_cut,
                beat_index=cur_beat,
                elapsed_ms=remaining,
                choice_path=norm_path,
                waiting_for_choice=False,
                finished=False,
            )

        overflow = max(0, remaining - dur)
        if cur_beat + 1 < len(tcut.beats):
            cur_beat += 1
            remaining = overflow
            continue
        if cur_cut + 1 < total_cuts:
            cur_cut += 1
            cur_beat = 0
            remaining = overflow
            continue
        return PlaybackCursor(
            cut_index=cur_cut,
            beat_index=cur_beat,
            elapsed_ms=dur,
            choice_path=norm_path,
            waiting_for_choice=False,
            finished=True,
        )

    return PlaybackCursor(
        cut_index=cur_cut,
        beat_index=max(0, cur_beat),
        elapsed_ms=0,
        choice_path=norm_path,
        waiting_for_choice=False,
        finished=True,
    )


def resolve_choice_cursor(
    event: StoryEvent | dict[str, Any],
    cut_index: int,
    beat_index: int,
    option_index: int,
    choice_path: tuple[Any, ...] = (),
    *,
    assets: EventAssetPack | dict[str, Any] | None = None,
    map_meta: Any = None,
    farmer_gender: str = "female",
    farmer_name: str = "Farmer",
    npc_name: str | None = None,
) -> PlaybackCursor:
    """Append ``option_index`` to ``choice_path`` and step into the first beat of the chosen branch/reply."""
    norm_path = _normalize_choice_path(choice_path)
    new_path = (*norm_path, int(option_index))
    run = _get_or_create_run(
        event,
        assets,
        new_path,
        map_meta=map_meta,
        farmer_gender=farmer_gender,
        farmer_name=farmer_name,
        npc_name=npc_name,
    )
    total_cuts = len(run.timeline)
    cur_cut = max(0, min(int(cut_index), total_cuts - 1))
    tcut = run.timeline[cur_cut]
    next_beat = int(beat_index) + 1
    if next_beat < len(tcut.beats):
        return PlaybackCursor(cur_cut, next_beat, 0, new_path, waiting_for_choice=False, finished=False)
    if cur_cut + 1 < total_cuts:
        return PlaybackCursor(cur_cut + 1, 0, 0, new_path, waiting_for_choice=False, finished=False)
    return PlaybackCursor(
        cur_cut,
        max(0, len(tcut.beats) - 1),
        0,
        new_path,
        waiting_for_choice=False,
        finished=True,
    )


def rewind_choice_cursor(
    event: StoryEvent | dict[str, Any],
    choice_path: tuple[Any, ...],
    *,
    assets: EventAssetPack | dict[str, Any] | None = None,
    map_meta: Any = None,
    farmer_gender: str = "female",
    farmer_name: str = "Farmer",
    npc_name: str | None = None,
) -> PlaybackCursor:
    """Pop the most recent decision from ``choice_path`` and return directly to that choice beat."""
    norm_path = _normalize_choice_path(choice_path)
    if not norm_path:
        return PlaybackCursor(0, 0, 0, (), waiting_for_choice=False, finished=False)
    run = _get_or_create_run(
        event,
        assets,
        norm_path,
        map_meta=map_meta,
        farmer_gender=farmer_gender,
        farmer_name=farmer_name,
        npc_name=npc_name,
    )
    popped_path = norm_path[:-1]
    if run.choice_locations:
        c_idx, b_idx, _ = run.choice_locations[-1]
        return PlaybackCursor(c_idx, b_idx, 0, popped_path, waiting_for_choice=True, finished=False)
    return PlaybackCursor(0, 0, 0, popped_path, waiting_for_choice=False, finished=False)


def step_cursor(
    event: StoryEvent | dict[str, Any],
    cut_index: int,
    beat_index: int,
    direction: int,
    choice_path: tuple[Any, ...] = (),
    *,
    assets: EventAssetPack | dict[str, Any] | None = None,
    map_meta: Any = None,
    farmer_gender: str = "female",
    farmer_name: str = "Farmer",
    npc_name: str | None = None,
) -> PlaybackCursor:
    """Step cursor forward (+1) or backward (-1) across beats and cuts cleanly."""
    norm_path = _normalize_choice_path(choice_path)
    run = _get_or_create_run(
        event,
        assets,
        norm_path,
        map_meta=map_meta,
        farmer_gender=farmer_gender,
        farmer_name=farmer_name,
        npc_name=npc_name,
    )
    total_cuts = len(run.timeline)
    cur_cut = max(0, min(int(cut_index), total_cuts - 1))
    cur_beat = int(beat_index)

    if direction >= 0:
        tcut = run.timeline[cur_cut]
        if 0 <= cur_beat < len(tcut.beats):
            tbeat = tcut.beats[cur_beat]
            if (
                isinstance(tbeat.beat.anchor, ChoiceAnchor)
                and not tbeat.choice_resolved
                and tbeat.beat.anchor.mode != "conditional_branch"
            ):
                return PlaybackCursor(cur_cut, cur_beat, 0, norm_path, waiting_for_choice=True, finished=False)
        if cur_beat + 1 < len(tcut.beats):
            return PlaybackCursor(cur_cut, cur_beat + 1, 0, norm_path)
        if cur_cut + 1 < total_cuts:
            return PlaybackCursor(cur_cut + 1, 0, 0, norm_path)
        return PlaybackCursor(cur_cut, max(0, len(tcut.beats) - 1), 0, norm_path, finished=True)

    if cur_beat > 0:
        return PlaybackCursor(cur_cut, cur_beat - 1, 0, norm_path)
    if cur_cut > 0:
        prev_cut = run.timeline[cur_cut - 1]
        return PlaybackCursor(cur_cut - 1, max(0, len(prev_cut.beats) - 1), 0, norm_path)
    return PlaybackCursor(0, 0, 0, norm_path)
