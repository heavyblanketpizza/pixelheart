"""Project-level reusable Heart Events media and animation assets (v2).

Pure Python, zero Qt dependencies. Every asset type supports typed placeholder
slots (`placeholder=True`, `placeholder_description`) so AI Designer proposals
and Story Starters never create dangling references.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import tempfile
from typing import Any, Iterator, Literal
import xml.etree.ElementTree as ET


AnimMode = Literal["once", "hold_last", "loop", "ping_pong"]
ScheduleDialogueMode = Literal["none", "silent", "line"]
DepthLayer = Literal["behind", "y_sort", "front"]
TempActorSubtype = Literal["character", "animal", "monster"]
CutsceneMapSource = Literal["tile_builder", "tmx_import"]
AssetKind = Literal["clip", "outfit", "prop", "temp_actor", "cutscene_map"]
TileLayerName = Literal["Back", "Buildings", "Front", "AlwaysFront"]

ANIM_MODES = ("once", "hold_last", "loop", "ping_pong")
SCHEDULE_DIALOGUE_MODES = ("none", "silent", "line")
DEPTH_LAYERS = ("behind", "y_sort", "front")
TEMP_ACTOR_SUBTYPES = ("character", "animal", "monster")
CUTSCENE_MAP_SOURCES = ("tile_builder", "tmx_import")
TILE_LAYERS = ("Back", "Buildings", "Front", "AlwaysFront")

_SAFE_SLUG = re.compile(r"[A-Za-z0-9_]{1,64}\Z")
_OUTFIT_SUFFIX = re.compile(r"[A-Za-z0-9_]{1,40}\Z")
_ARTWORK_VERSIONS = ("original", "prepared", "painted", "generated")
MAX_EVENT_ASSET_BYTES = 16 * 1024 * 1024


class EventAssetError(ValueError):
    """Raised when an EventAssetPack or managed event asset file is invalid."""


def _valid_text(value: Any, maximum: int = 200) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= maximum
        and "\x00" not in value
        and not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)
    )


def relative_asset_path(reference: str) -> Path:
    """Validate and return a safe project-relative Path for an event asset."""
    if not isinstance(reference, str) or not reference or "\x00" in reference:
        raise EventAssetError("Event asset paths must be nonempty relative text paths.")
    normalized = reference.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        path.is_absolute()
        or PureWindowsPath(reference).drive
        or PureWindowsPath(reference).anchor
        or ".." in path.parts
        or ":" in normalized
        or not path.parts
    ):
        raise EventAssetError("Event asset paths must stay inside the project folder.")
    return Path(*path.parts)


def resolve_event_asset_path(ref: dict[str, Any] | str | None, project_root: str | os.PathLike[str] | None) -> Path | None:
    """Resolve an asset reference (string or artwork preparation dict) inside project_root."""
    if ref is None or project_root is None:
        return None
    if isinstance(ref, str):
        rel_str = ref
    elif isinstance(ref, dict):
        selected = ref.get("selected", "original")
        if not isinstance(selected, str) or selected not in _ARTWORK_VERSIONS:
            raise EventAssetError("Asset reference selection must be original, prepared, painted, or generated.")
        rel_str = ref.get(selected)
        if not rel_str:
            for key in _ARTWORK_VERSIONS:
                if ref.get(key):
                    rel_str = ref[key]
                    break
        if not rel_str:
            return None
    else:
        raise EventAssetError("Asset reference must be a relative path string, preparation dict, or None.")
    root = Path(project_root)
    path = root / relative_asset_path(rel_str)
    try:
        if not path.resolve().is_relative_to(root.resolve()):
            raise EventAssetError("Event asset paths cannot point outside the project folder via symlinks.")
    except (OSError, RuntimeError) as exc:
        raise EventAssetError(f"Cannot resolve event asset path: {exc}") from exc
    return path


def _iter_ref_strings(ref: dict[str, Any] | str | None) -> Iterator[str]:
    if isinstance(ref, str) and ref:
        yield ref
    elif isinstance(ref, dict):
        for key in _ARTWORK_VERSIONS:
            value = ref.get(key)
            if isinstance(value, str) and value:
                yield value


@dataclass(frozen=True)
class FrameStep:
    """One filmstrip cell with repeat multiplier `xN` (P-1)."""

    frame: int
    repeat: int = 1

    def expanded_frames(self) -> tuple[int, ...]:
        return (self.frame,) * max(1, self.repeat)


@dataclass(frozen=True)
class AnimationClip:
    """Named reusable frame strip on NPC sheet (rows 0+/16+), farmer, EventOutfit, or TempActorSheet."""

    id: str
    name: str
    target_actor: str = "$npc"
    sheet_ref: str | None = None
    steps: tuple[FrameStep, ...] = ()
    frame_ms: int = 180
    mode: AnimMode = "loop"
    flip: bool = False
    pixel_offset: tuple[int, int] = (0, 0)
    placeholder: bool = False
    placeholder_description: str = ""
    # Keep all authored phases, posture and binding metadata through a project
    # round trip. Previewing them never registers a trigger.
    intro_steps: tuple[FrameStep, ...] = ()
    outro_steps: tuple[FrameStep, ...] = ()
    schedule_animation_key: str = ""
    schedule_dialogue_mode: ScheduleDialogueMode = "none"
    schedule_dialogue_key: str = ""
    schedule_dialogue_text: str = ""
    laying_down: bool = False
    extend_source_rect: tuple[int, int] = (0, 0)

    def expanded_frames(self) -> tuple[int, ...]:
        frames = [step.frame for step in self.steps for _ in range(max(1, step.repeat))]
        if self.mode == "ping_pong" and len(frames) > 2:
            frames.extend(reversed(frames[1:-1]))
        return tuple(frames)

    def expanded_intro_frames(self) -> tuple[int, ...]:
        return tuple(i for step in self.intro_steps for i in step.expanded_frames())

    def expanded_outro_frames(self) -> tuple[int, ...]:
        return tuple(i for step in self.outro_steps for i in step.expanded_frames())

    def all_frame_indices(self) -> tuple[int, ...]:
        return tuple(dict.fromkeys(step.frame for phase in (self.intro_steps, self.steps, self.outro_steps)
                                   for step in phase))

    def max_frame_index(self) -> int:
        return max(self.all_frame_indices(), default=-1)


@dataclass(frozen=True)
class EventOutfit:
    """Event-only outfit (`Characters/<NPC>_<suffix>`) + optional matching portrait."""

    id: str
    name: str
    actor_id: str = "$npc"
    suffix: str = ""
    sprite_ref: dict[str, Any] | str | None = None
    portrait_ref: dict[str, Any] | str | None = None
    placeholder: bool = False
    placeholder_description: str = ""


@dataclass(frozen=True)
class PropAsset:
    """Unified custom prop or animated FX (`Mods/{{ModId}}/EventProps/<slug>`).

    Compiler auto-dispatches `staticSprite` vs `temporaryAnimatedSprite` (S-2, MF-3).
    """

    id: str
    slug: str
    name: str
    texture_ref: dict[str, Any] | str | None = None
    src_x: int = 0
    src_y: int = 0
    frame_width: int = 16
    frame_height: int = 16
    frame_count: int = 1
    frame_ms: int = 150
    mode: AnimMode = "loop"
    loops: int = 999
    scale: int = 1
    default_depth: DepthLayer = "y_sort"
    placeholder: bool = False
    placeholder_description: str = ""


@dataclass(frozen=True)
class TempActorSheet:
    """Custom-sized animated creature, vehicle, or speaking cameo (`addTemporaryActor`)."""

    id: str
    slug: str
    name: str
    display_name: str = ""
    actor_subtype: TempActorSubtype = "character"
    frame_width: int = 16
    frame_height: int = 32
    is_breather: bool = False
    sprite_ref: dict[str, Any] | str | None = None
    portrait_ref: dict[str, Any] | str | None = None
    placeholder: bool = False
    placeholder_description: str = ""
    vanilla_texture: bool = False


@dataclass(frozen=True)
class TileOverride:
    layer: TileLayerName
    x: int
    y: int
    action: Literal["set", "remove"] = "set"
    tile_index: int = 0
    tilesheet_id: str | None = None


@dataclass(frozen=True)
class CutsceneMap:
    """Event-only temporary map (`changeToTemporaryMap {{ModId}}_<slug> false`)."""

    id: str
    slug: str
    name: str
    source_kind: CutsceneMapSource = "tile_builder"
    is_outdoors: bool = True
    width: int = 24
    height: int = 18
    tmx_ref: str | None = None
    seed_vanilla_map: str | None = None
    seed_crop_rect: tuple[int, int, int, int] | None = None
    custom_tilesheets: tuple[str, ...] = ()
    placeholder: bool = False
    placeholder_description: str = ""
    vanilla_map: bool = False


@dataclass(frozen=True)
class EventAssetPack:
    clips: tuple[AnimationClip, ...] = ()
    outfits: tuple[EventOutfit, ...] = ()
    props: tuple[PropAsset, ...] = ()
    temp_actors: tuple[TempActorSheet, ...] = ()
    cutscene_maps: tuple[CutsceneMap, ...] = ()
    sprite_row_labels: dict[int, str] = field(default_factory=dict)

    def get_clip(self, clip_id: str | None) -> AnimationClip | None:
        if not clip_id:
            return None
        return next((item for item in self.clips if item.id == clip_id), None)

    def get_outfit(self, outfit_id: str | None) -> EventOutfit | None:
        if not outfit_id:
            return None
        return next((item for item in self.outfits if item.id == outfit_id), None)

    def get_prop(self, prop_id: str | None) -> PropAsset | None:
        if not prop_id:
            return None
        return next((item for item in self.props if item.id == prop_id), None)

    def get_temp_actor(self, actor_asset_id: str | None) -> TempActorSheet | None:
        if not actor_asset_id:
            return None
        clean = actor_asset_id.removeprefix("temp:")
        return next((item for item in self.temp_actors if item.id == clean or item.slug == clean), None)

    def get_cutscene_map(self, map_id: str | None) -> CutsceneMap | None:
        if not map_id:
            return None
        return next((item for item in self.cutscene_maps if item.id == map_id or item.slug == map_id), None)

    def placeholders(self) -> list[tuple[AssetKind, Any]]:
        result: list[tuple[AssetKind, Any]] = []
        for kind, collection in (
            ("clip", self.clips),
            ("outfit", self.outfits),
            ("prop", self.props),
            ("temp_actor", self.temp_actors),
            ("cutscene_map", self.cutscene_maps),
        ):
            for item in collection:
                if item.placeholder:
                    result.append((kind, item))
        return result


def _validate_media_ref(ref: Any, field_path: str, issues: list[dict[str, str]]) -> None:
    if ref is None:
        return
    if isinstance(ref, str):
        try:
            relative_asset_path(ref)
        except EventAssetError as exc:
            issues.append({"level": "error", "field": field_path, "message": str(exc)})
        return
    if not isinstance(ref, dict):
        issues.append({"level": "error", "field": field_path, "message": "Media reference must be a relative path string, preparation object, or null."})
        return
    for key in _ARTWORK_VERSIONS:
        value = ref.get(key)
        if value is not None:
            try:
                relative_asset_path(value)
            except EventAssetError as exc:
                issues.append({"level": "error", "field": f"{field_path}.{key}", "message": str(exc)})
    selected = ref.get("selected", "original")
    if not isinstance(selected, str) or selected not in _ARTWORK_VERSIONS:
        issues.append({"level": "error", "field": f"{field_path}.selected", "message": "Select original, prepared, painted, or generated."})
    elif ref.get(selected) is None:
        issues.append({"level": "error", "field": f"{field_path}.selected", "message": f"Selected artwork version '{selected}' has no path."})


def event_assets_structure_issues(raw: Any) -> list[dict[str, str]]:
    """Validate raw JSON event_assets dict at persistence boundaries."""
    issues: list[dict[str, str]] = []
    if raw is None or isinstance(raw, EventAssetPack):
        return issues

    def add(field_path: str, message: str) -> None:
        issues.append({"level": "error", "field": "event_assets" + ("." + field_path if field_path else ""), "message": message})

    if not isinstance(raw, dict):
        add("", "event_assets must be a JSON object.")
        return issues

    for coll, limit in (("clips", 256), ("outfits", 64), ("props", 128), ("temp_actors", 64), ("cutscene_maps", 64)):
        entries = raw.get(coll, [])
        if not isinstance(entries, list) or len(entries) > limit:
            add(coll, f"Use a list with up to {limit} {coll}.")
            continue
        seen_ids: set[str] = set()
        seen_slugs: set[str] = set()
        for idx, item in enumerate(entries):
            prefix = f"{coll}.{idx}"
            if not isinstance(item, dict):
                add(prefix, "Each event asset entry must be an object.")
                continue
            eid = item.get("id")
            if not isinstance(eid, str) or not eid or not _valid_text(eid, 100) or eid in seen_ids:
                add(f"{prefix}.id", "Each event asset needs a unique nonempty text ID.")
            else:
                seen_ids.add(eid)
            name = item.get("name", "")
            if not _valid_text(name, 120):
                add(f"{prefix}.name", "Asset name must be valid text up to 120 characters.")
            if "placeholder" in item and type(item["placeholder"]) is not bool:
                add(f"{prefix}.placeholder", "placeholder must be true or false.")
            if "placeholder_description" in item and not _valid_text(item["placeholder_description"], 1000):
                add(f"{prefix}.placeholder_description", "placeholder_description must be valid text up to 1000 characters.")

            if coll == "clips":
                if "frame_ms" in item and (type(item["frame_ms"]) is not int or not 16 <= item["frame_ms"] <= 60000):
                    add(f"{prefix}.frame_ms", "frame_ms must be an integer from 16 to 60000.")
                if "mode" in item and item["mode"] not in ANIM_MODES:
                    add(f"{prefix}.mode", "Choose one of: " + ", ".join(ANIM_MODES) + ".")
                for step_field in ("steps", "intro_steps", "outro_steps"):
                    steps = item.get(step_field, [])
                    if not isinstance(steps, list) or len(steps) > 256:
                        add(f"{prefix}.{step_field}", f"Use a list with up to 256 frame steps for {step_field}.")
                    else:
                        for s_idx, step in enumerate(steps):
                            if not isinstance(step, dict):
                                add(f"{prefix}.{step_field}.{s_idx}", "Each frame step must be an object.")
                                continue
                            if type(step.get("frame")) is not int or not 0 <= step["frame"] <= 4096:
                                add(f"{prefix}.{step_field}.{s_idx}.frame", "Frame index must be a non-negative integer.")
                            rep = step.get("repeat", 1)
                            if type(rep) is not int or not 1 <= rep <= 60:
                                add(f"{prefix}.{step_field}.{s_idx}.repeat", "Frame repeat must be an integer from 1 to 60.")
                if "schedule_animation_key" in item:
                    anim_key = item["schedule_animation_key"]
                    if (
                        not isinstance(anim_key, str)
                        or len(anim_key) > 64
                        or (anim_key and not all(_SAFE_SLUG.fullmatch(part) for part in anim_key.split(".")))
                    ):
                        add(
                            f"{prefix}.schedule_animation_key",
                            "Leave the schedule animation key empty or use up to 64 characters. "
                            "Use ASCII letters, digits, or underscores, with single dots between parts.",
                        )
                if "schedule_dialogue_mode" in item and item["schedule_dialogue_mode"] not in SCHEDULE_DIALOGUE_MODES:
                    add(
                        f"{prefix}.schedule_dialogue_mode",
                        "Choose none, silent or line.",
                    )
                if "schedule_dialogue_key" in item and not _valid_text(item["schedule_dialogue_key"], 200):
                    add(f"{prefix}.schedule_dialogue_key", "schedule_dialogue_key must be valid text up to 200 characters.")
                if "schedule_dialogue_text" in item and not _valid_text(item["schedule_dialogue_text"], 2000):
                    add(f"{prefix}.schedule_dialogue_text", "schedule_dialogue_text must be valid text up to 2000 characters.")
                if "laying_down" in item and type(item["laying_down"]) is not bool:
                    add(f"{prefix}.laying_down", "laying_down must be true or false.")
                if "extend_source_rect" in item:
                    ext = item["extend_source_rect"]
                    if (
                        not isinstance(ext, (list, tuple))
                        or len(ext) != 2
                        or type(ext[0]) is not int
                        or type(ext[1]) is not int
                        or not -512 <= ext[0] <= 512
                        or not -512 <= ext[1] <= 512
                    ):
                        add(
                            f"{prefix}.extend_source_rect",
                            "extend_source_rect must be a 2-integer pair from -512 to 512.",
                        )
            elif coll == "outfits":
                suffix = item.get("suffix", "")
                if not isinstance(suffix, str) or (suffix and not _OUTFIT_SUFFIX.fullmatch(suffix)):
                    add(f"{prefix}.suffix", "Outfit suffix must use 1-40 ASCII letters, digits, or underscores.")
                _validate_media_ref(item.get("sprite_ref"), f"event_assets.{prefix}.sprite_ref", issues)
                _validate_media_ref(item.get("portrait_ref"), f"event_assets.{prefix}.portrait_ref", issues)
            elif coll == "props":
                slug = item.get("slug", "")
                if not isinstance(slug, str) or not _SAFE_SLUG.fullmatch(slug) or slug in seen_slugs:
                    add(f"{prefix}.slug", "Prop slug must be unique and use 1-64 ASCII letters, digits, or underscores.")
                else:
                    seen_slugs.add(slug)
                for key, low, high in (
                    ("src_x", 0, 16384),
                    ("src_y", 0, 16384),
                    ("frame_width", 1, 512),
                    ("frame_height", 1, 512),
                    ("frame_count", 1, 256),
                    ("frame_ms", 16, 60000),
                    ("loops", 1, 999999),
                    ("scale", 1, 8),
                ):
                    if key in item and (type(item[key]) is not int or not low <= item[key] <= high):
                        add(f"{prefix}.{key}", f"{key} must be an integer from {low} to {high}.")
                if "mode" in item and item["mode"] not in ANIM_MODES:
                    add(f"{prefix}.mode", "Choose one of: " + ", ".join(ANIM_MODES) + ".")
                if "default_depth" in item and item["default_depth"] not in DEPTH_LAYERS:
                    add(f"{prefix}.default_depth", "Choose behind, y_sort, or front.")
                _validate_media_ref(item.get("texture_ref"), f"event_assets.{prefix}.texture_ref", issues)
            elif coll == "temp_actors":
                slug = item.get("slug", "")
                if not isinstance(slug, str) or not slug or not _valid_text(slug, 64) or slug in seen_slugs:
                    add(f"{prefix}.slug", "Temp actor slug must be unique nonempty text.")
                else:
                    seen_slugs.add(slug)
                if "actor_subtype" in item and item["actor_subtype"] not in TEMP_ACTOR_SUBTYPES:
                    add(f"{prefix}.actor_subtype", "Choose character, animal, or monster.")
                for key in ("frame_width", "frame_height"):
                    if key in item and (type(item[key]) is not int or not 1 <= item[key] <= 512):
                        add(f"{prefix}.{key}", f"{key} must be an integer from 1 to 512.")
                if "is_breather" in item and type(item["is_breather"]) is not bool:
                    add(f"{prefix}.is_breather", "is_breather must be true or false.")
                _validate_media_ref(item.get("sprite_ref"), f"event_assets.{prefix}.sprite_ref", issues)
                _validate_media_ref(item.get("portrait_ref"), f"event_assets.{prefix}.portrait_ref", issues)
            elif coll == "cutscene_maps":
                slug = item.get("slug", "")
                if not isinstance(slug, str) or not _SAFE_SLUG.fullmatch(slug) or slug in seen_slugs:
                    add(f"{prefix}.slug", "Cutscene map slug must be unique and use 1-64 ASCII letters, digits, or underscores.")
                else:
                    seen_slugs.add(slug)
                if "source_kind" in item and item["source_kind"] not in CUTSCENE_MAP_SOURCES:
                    add(f"{prefix}.source_kind", "Choose tile_builder or tmx_import.")
                if "is_outdoors" in item and type(item["is_outdoors"]) is not bool:
                    add(f"{prefix}.is_outdoors", "is_outdoors must be true or false.")
                if "vanilla_map" in item and type(item["vanilla_map"]) is not bool:
                    add(f"{prefix}.vanilla_map", "vanilla_map must be true or false.")
                for key in ("width", "height"):
                    if key in item and (type(item[key]) is not int or not 1 <= item[key] <= 256):
                        add(f"{prefix}.{key}", f"{key} must be an integer from 1 to 256.")
                if item.get("tmx_ref") is not None:
                    try:
                        relative_asset_path(item["tmx_ref"])
                    except EventAssetError as exc:
                        add(f"{prefix}.tmx_ref", str(exc))
                sheets = item.get("custom_tilesheets", [])
                if not isinstance(sheets, list) or len(sheets) > 64:
                    add(f"{prefix}.custom_tilesheets", "Use a list of up to 64 custom tilesheet paths.")
                else:
                    for t_idx, sheet in enumerate(sheets):
                        try:
                            relative_asset_path(sheet)
                        except EventAssetError as exc:
                            add(f"{prefix}.custom_tilesheets.{t_idx}", str(exc))

    row_labels = raw.get("sprite_row_labels", {})
    if not isinstance(row_labels, dict):
        add("sprite_row_labels", "sprite_row_labels must be an object mapping row indices to labels.")
    else:
        for k, v in row_labels.items():
            key_str = str(k)
            if not key_str.isdigit() or not _valid_text(v, 80):
                add(f"sprite_row_labels.{key_str}", "Row labels must map non-negative row indices to short text labels.")
    return issues


def parse_event_assets(raw: EventAssetPack | dict[str, Any] | None) -> EventAssetPack:
    """Parse and validate a raw JSON dict into an immutable EventAssetPack."""
    if raw is None:
        return EventAssetPack()
    if isinstance(raw, EventAssetPack):
        return raw
    issues = event_assets_structure_issues(raw)
    if issues:
        raise EventAssetError("; ".join(item["message"] for item in issues))

    clips = tuple(
        AnimationClip(
            id=item["id"],
            name=item.get("name", ""),
            target_actor=item.get("target_actor", "$npc"),
            sheet_ref=item.get("sheet_ref"),
            steps=tuple(FrameStep(frame=s["frame"], repeat=s.get("repeat", 1)) for s in item.get("steps", ())),
            frame_ms=item.get("frame_ms", 180),
            mode=item.get("mode", "loop"),
            flip=bool(item.get("flip", False)),
            pixel_offset=(int(item.get("pixel_offset", (0, 0))[0]), int(item.get("pixel_offset", (0, 0))[1])),
            placeholder=bool(item.get("placeholder", False)),
            placeholder_description=item.get("placeholder_description", ""),
            intro_steps=tuple(FrameStep(frame=s["frame"], repeat=s.get("repeat", 1)) for s in item.get("intro_steps", ())),
            outro_steps=tuple(FrameStep(frame=s["frame"], repeat=s.get("repeat", 1)) for s in item.get("outro_steps", ())),
            schedule_animation_key=item.get("schedule_animation_key", ""),
            schedule_dialogue_mode=item.get("schedule_dialogue_mode", "none"),
            schedule_dialogue_key=item.get("schedule_dialogue_key", ""),
            schedule_dialogue_text=item.get("schedule_dialogue_text", ""),
            laying_down=bool(item.get("laying_down", False)),
            extend_source_rect=(
                int(item.get("extend_source_rect", (0, 0))[0]),
                int(item.get("extend_source_rect", (0, 0))[1]),
            ),
        )
        for item in raw.get("clips", ())
    )
    outfits = tuple(
        EventOutfit(
            id=item["id"],
            name=item.get("name", ""),
            actor_id=item.get("actor_id", "$npc"),
            suffix=item.get("suffix", ""),
            sprite_ref=item.get("sprite_ref"),
            portrait_ref=item.get("portrait_ref"),
            placeholder=bool(item.get("placeholder", False)),
            placeholder_description=item.get("placeholder_description", ""),
        )
        for item in raw.get("outfits", ())
    )
    props = tuple(
        PropAsset(
            id=item["id"],
            slug=item["slug"],
            name=item.get("name", ""),
            texture_ref=item.get("texture_ref"),
            src_x=item.get("src_x", 0),
            src_y=item.get("src_y", 0),
            frame_width=item.get("frame_width", 16),
            frame_height=item.get("frame_height", 16),
            frame_count=item.get("frame_count", 1),
            frame_ms=item.get("frame_ms", 150),
            mode=item.get("mode", "loop"),
            loops=item.get("loops", 999),
            scale=item.get("scale", 1),
            default_depth=item.get("default_depth", "y_sort"),
            placeholder=bool(item.get("placeholder", False)),
            placeholder_description=item.get("placeholder_description", ""),
        )
        for item in raw.get("props", ())
    )
    temp_actors = tuple(
        TempActorSheet(
            id=item["id"],
            slug=item["slug"],
            name=item.get("name", ""),
            display_name=item.get("display_name", ""),
            actor_subtype=item.get("actor_subtype", "character"),
            frame_width=item.get("frame_width", 16),
            frame_height=item.get("frame_height", 32),
            is_breather=bool(item.get("is_breather", False)),
            sprite_ref=item.get("sprite_ref"),
            portrait_ref=item.get("portrait_ref"),
            placeholder=bool(item.get("placeholder", False)),
            placeholder_description=item.get("placeholder_description", ""),
            vanilla_texture=bool(item.get("vanilla_texture", False)),
        )
        for item in raw.get("temp_actors", ())
    )
    cutscene_maps = tuple(
        CutsceneMap(
            id=item["id"],
            slug=item["slug"],
            name=item.get("name", ""),
            source_kind=item.get("source_kind", "tile_builder"),
            is_outdoors=bool(item.get("is_outdoors", True)),
            width=item.get("width", 24),
            height=item.get("height", 18),
            tmx_ref=item.get("tmx_ref"),
            seed_vanilla_map=item.get("seed_vanilla_map"),
            seed_crop_rect=tuple(item["seed_crop_rect"]) if item.get("seed_crop_rect") is not None else None,
            custom_tilesheets=tuple(item.get("custom_tilesheets", ())),
            placeholder=bool(item.get("placeholder", False)),
            placeholder_description=item.get("placeholder_description", ""),
            vanilla_map=bool(item.get("vanilla_map", False)),
        )
        for item in raw.get("cutscene_maps", ())
    )
    row_labels = {int(k): str(v) for k, v in raw.get("sprite_row_labels", {}).items()}
    return EventAssetPack(
        clips=clips,
        outfits=outfits,
        props=props,
        temp_actors=temp_actors,
        cutscene_maps=cutscene_maps,
        sprite_row_labels=row_labels,
    )


def _serialize_clip(c: AnimationClip) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": c.id,
        "name": c.name,
        "target_actor": c.target_actor,
        "sheet_ref": c.sheet_ref,
        "steps": [{"frame": s.frame, "repeat": s.repeat} for s in c.steps],
        "frame_ms": c.frame_ms,
        "mode": c.mode,
        "flip": c.flip,
        "pixel_offset": [c.pixel_offset[0], c.pixel_offset[1]],
        "placeholder": c.placeholder,
        "placeholder_description": c.placeholder_description,
    }
    if c.intro_steps:
        data["intro_steps"] = [{"frame": s.frame, "repeat": s.repeat} for s in c.intro_steps]
    if c.outro_steps:
        data["outro_steps"] = [{"frame": s.frame, "repeat": s.repeat} for s in c.outro_steps]
    if c.schedule_animation_key:
        data["schedule_animation_key"] = c.schedule_animation_key
    if c.schedule_dialogue_mode != "none":
        data["schedule_dialogue_mode"] = c.schedule_dialogue_mode
    if c.schedule_dialogue_key:
        data["schedule_dialogue_key"] = c.schedule_dialogue_key
    if c.schedule_dialogue_text:
        data["schedule_dialogue_text"] = c.schedule_dialogue_text
    if c.laying_down:
        data["laying_down"] = True
    if c.extend_source_rect != (0, 0):
        data["extend_source_rect"] = [c.extend_source_rect[0], c.extend_source_rect[1]]
    return data


def serialize_event_assets(pack: EventAssetPack | dict[str, Any] | None) -> dict[str, Any]:
    """Serialize an EventAssetPack into a clean JSON-safe dictionary."""
    if pack is None:
        pack = EventAssetPack()
    elif isinstance(pack, dict):
        pack = parse_event_assets(pack)
    return {
        "clips": [_serialize_clip(c) for c in pack.clips],
        "outfits": [
            {
                "id": o.id,
                "name": o.name,
                "actor_id": o.actor_id,
                "suffix": o.suffix,
                "sprite_ref": o.sprite_ref,
                "portrait_ref": o.portrait_ref,
                "placeholder": o.placeholder,
                "placeholder_description": o.placeholder_description,
            }
            for o in pack.outfits
        ],
        "props": [
            {
                "id": p.id,
                "slug": p.slug,
                "name": p.name,
                "texture_ref": p.texture_ref,
                "src_x": p.src_x,
                "src_y": p.src_y,
                "frame_width": p.frame_width,
                "frame_height": p.frame_height,
                "frame_count": p.frame_count,
                "frame_ms": p.frame_ms,
                "mode": p.mode,
                "loops": p.loops,
                "scale": p.scale,
                "default_depth": p.default_depth,
                "placeholder": p.placeholder,
                "placeholder_description": p.placeholder_description,
            }
            for p in pack.props
        ],
        "temp_actors": [
            {
                "id": t.id,
                "slug": t.slug,
                "name": t.name,
                "display_name": t.display_name,
                "actor_subtype": t.actor_subtype,
                "frame_width": t.frame_width,
                "frame_height": t.frame_height,
                "is_breather": t.is_breather,
                "sprite_ref": t.sprite_ref,
                "portrait_ref": t.portrait_ref,
                "placeholder": t.placeholder,
                "placeholder_description": t.placeholder_description,
                "vanilla_texture": t.vanilla_texture,
            }
            for t in pack.temp_actors
        ],
        "cutscene_maps": [
            {
                "id": m.id,
                "slug": m.slug,
                "name": m.name,
                "source_kind": m.source_kind,
                "is_outdoors": m.is_outdoors,
                "width": m.width,
                "height": m.height,
                "tmx_ref": m.tmx_ref,
                "seed_vanilla_map": m.seed_vanilla_map,
                "seed_crop_rect": list(m.seed_crop_rect) if m.seed_crop_rect is not None else None,
                "custom_tilesheets": list(m.custom_tilesheets),
                "placeholder": m.placeholder,
                "placeholder_description": m.placeholder_description,
                "vanilla_map": m.vanilla_map,
            }
            for m in pack.cutscene_maps
        ],
        "sprite_row_labels": {str(k): v for k, v in sorted(pack.sprite_row_labels.items())},
    }


def event_asset_file_references(raw_or_pack: EventAssetPack | dict[str, Any] | None) -> Iterator[str]:
    """Yield every project-relative file path referenced by an EventAssetPack."""
    pack = parse_event_assets(raw_or_pack)
    for outfit in pack.outfits:
        yield from _iter_ref_strings(outfit.sprite_ref)
        yield from _iter_ref_strings(outfit.portrait_ref)
    for prop in pack.props:
        yield from _iter_ref_strings(prop.texture_ref)
    for temp_actor in pack.temp_actors:
        yield from _iter_ref_strings(temp_actor.sprite_ref)
        yield from _iter_ref_strings(temp_actor.portrait_ref)
    for cutscene_map in pack.cutscene_maps:
        if cutscene_map.tmx_ref:
            yield cutscene_map.tmx_ref
        for sheet in cutscene_map.custom_tilesheets:
            if sheet:
                yield sheet


def copy_event_assets(
    raw_or_pack: EventAssetPack | dict[str, Any] | None,
    source_root: str | os.PathLike[str],
    destination_root: str | os.PathLike[str],
) -> None:
    """Copy all referenced managed event asset files into destination_root safely."""
    src_root = Path(source_root)
    dst_root = Path(destination_root)
    for reference in event_asset_file_references(raw_or_pack):
        source = resolve_event_asset_path(reference, src_root)
        destination = resolve_event_asset_path(reference, dst_root)
        if source is None or destination is None or not source.exists():
            continue
        if source.stat().st_size > MAX_EVENT_ASSET_BYTES:
            raise EventAssetError(f"Event asset {source.name} exceeds the 16 MiB size limit.")
        payload = source.read_bytes()
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.is_symlink():
            raise EventAssetError("Refusing to copy an event asset through a symlink.")
        if destination.exists():
            if destination.read_bytes() != payload:
                raise EventAssetError(f"Destination event asset {destination.name} has conflicting contents.")
            continue
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".meetcute-", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(payload)
            os.replace(temporary, destination)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def ensure_tmx_outdoors_property(tmx_bytes: bytes, *, is_outdoors: bool) -> bytes:
    """Guarantee `<property name="Outdoors" value="T"/>` (or `Indoors`) in TMX XML (MF-6).

    Stardew Valley's `GameLocation.loadMap` initializes `isOutdoors` (and thus
    seasonal tilesheet swapping + animated water tiles on `Temp`) ONLY when the
    `.tmx` map `<properties>` contains `Outdoors`.
    """
    if b"<!DOCTYPE" in tmx_bytes.upper() or b"<!ENTITY" in tmx_bytes.upper():
        raise EventAssetError("TMX files cannot contain XML document types or external entities.")
    try:
        root = ET.fromstring(tmx_bytes)
    except ET.ParseError as exc:
        raise EventAssetError(f"Invalid TMX XML: {exc}") from exc
    if root.tag != "map":
        raise EventAssetError("Expected a Tiled <map> XML root element.")
    props = root.find("properties")
    if props is None:
        props = ET.Element("properties")
        root.insert(0, props)
    target_name = "Outdoors" if is_outdoors else "Indoors"
    remove_name = "Indoors" if is_outdoors else "Outdoors"
    for child in list(props):
        if child.tag == "property" and child.get("name") == remove_name:
            props.remove(child)
    existing = next((c for c in props if c.tag == "property" and c.get("name") == target_name), None)
    if existing is None:
        ET.SubElement(props, "property", {"name": target_name, "value": "T"})
    else:
        existing.set("value", "T")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)
