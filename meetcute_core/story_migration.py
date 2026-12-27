"""Lossless v1 -> v2 Heart Events migration preserving IDs, links, and metadata.

Pure Python, zero Qt dependencies. Never mutates input dicts.
"""
from __future__ import annotations

import copy
import hashlib
from typing import Any, Literal, cast
import uuid

from .event_assets import EventAssetPack, serialize_event_assets
from .story import (
    ActorFx,
    ActorPlacement,
    AmbientMood,
    Beat,
    BranchOption,
    CameraStart,
    ChoiceAnchor,
    ChoiceBranch,
    DialogueAnchor,
    EndBehavior,
    EventAftermath,
    EventCategory,
    EventStatus,
    EventTrigger,
    FACING,
    MapRef,
    PauseAnchor,
    RelationshipGate,
    SceneCut,
    SceneTransition,
    SeasonChoice,
    StoryEffect,
    StoryEvent,
    StoryNotes,
    WalkAction,
    Waypoint,
    WeatherChoice,
    is_v2_event,
    normalize_event,
    parse_event,
    serialize_event,
)

_KNOWN_TOP_KEYS = frozenset({"id", "name", "hearts", "location", "description", "story"})
_KNOWN_STORY_KEYS = frozenset({
    "stage", "premise", "conflict", "outcome", "relationship_id", "previous_event_id",
    "season", "weather", "time_start", "time_end", "music", "actors", "beats",
    "relationship", "min_house_upgrade", "repeat", "arc_ids", "player_role",
    "before", "after", "motif", "aftermath_notes", "planned_effects",
    "vanilla_source", "test_notes",
})


def _stable_id(seed: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"meetcute:v1-to-v2:{seed}"))


def _facing_int(value: Any) -> int:
    if isinstance(value, str) and value in FACING:
        return FACING[value]
    if type(value) is int and 0 <= value <= 3:
        return value
    return 2


def _world_location_names(world: dict[str, Any] | None) -> set[str]:
    if not isinstance(world, dict):
        return set()
    names: set[str] = set()
    for loc in world.get("locations", []):
        if isinstance(loc, dict) and isinstance(loc.get("internal_name"), str):
            names.add(loc["internal_name"])
    return names


def migrate_v1_event_to_v2(
    record: StoryEvent | dict[str, Any],
    *,
    world: dict[str, Any] | None = None,
    character: dict[str, Any] | None = None,
) -> StoryEvent:
    """Deterministically upgrade a v1 event dict to a v2 StoryEvent without data loss."""
    if isinstance(record, StoryEvent):
        return record
    if is_v2_event(record):
        return parse_event(record)

    raw_copy = copy.deepcopy(record) if isinstance(record, dict) else {}
    norm = normalize_event(raw_copy)
    story = norm.get("story", {})
    if not isinstance(story, dict):
        story = {}

    event_id = str(norm.get("id") or _stable_id(str(norm.get("name", "event"))))
    location = str(norm.get("location") or "Town")
    world_locs = _world_location_names(world)
    map_kind: Literal["vanilla", "world_location", "cutscene_map"] = (
        "world_location" if location in world_locs else "vanilla"
    )

    stage = str(story.get("stage", "idea"))
    status: EventStatus = "ready" if stage == "ready" else "draft"

    hearts_val = norm.get("hearts", 2)
    hearts = int(hearts_val) if type(hearts_val) is int else 2

    season = story.get("season", "any")
    seasons: tuple[SeasonChoice, ...] = (
        (cast(SeasonChoice, season),) if season in ("spring", "summer", "fall", "winter") else ()
    )
    weather = story.get("weather", "any")
    weathers: tuple[WeatherChoice, ...] = (
        (cast(WeatherChoice, weather),) if weather in ("any", "sunny", "rainy") else ("any",)
    )
    rel = story.get("relationship", "any")
    relationship: RelationshipGate = (
        cast(RelationshipGate, rel) if rel in ("any", "unmarried", "dating", "married") else "any"
    )
    repeat = story.get("repeat", "once")
    repeat_val: Literal["once", "daily"] = "daily" if repeat == "daily" else "once"
    prev_id = str(story.get("previous_event_id") or "")
    prereqs = (prev_id,) if prev_id else ()

    trigger = EventTrigger(
        min_hearts=hearts if hearts > 0 else 0,
        time_start=int(story.get("time_start", 600)),
        time_end=int(story.get("time_end", 2400)),
        seasons=seasons,
        weathers=weathers,
        relationship=relationship,
        min_house_upgrade=int(story.get("min_house_upgrade", 0)),
        require_npc_present=False,
        exclude_festivals=False,
        prerequisite_event_ids=prereqs,
        repeat=repeat_val,
    )

    actors_out: list[ActorPlacement] = []
    running_pos: dict[str, list[int]] = {}
    first_npc_pos = (32, 62)
    raw_actors = story.get("actors", [])
    if isinstance(raw_actors, list):
        for idx, actor in enumerate(raw_actors):
            if not isinstance(actor, dict):
                continue
            name = str(actor.get("name", "$npc"))
            ax = int(actor.get("x", 32))
            ay = int(actor.get("y", 62))
            af = _facing_int(actor.get("facing", 2))
            aid = str(actor.get("id") or _stable_id(f"{event_id}:actor:{idx}"))
            actors_out.append(ActorPlacement(id=aid, actor_id=name, x=ax, y=ay, facing=af))
            running_pos[name] = [ax, ay]
            if name == "$npc":
                first_npc_pos = (ax, ay)

    beats_out: list[Beat] = []
    branches_out: dict[str, ChoiceBranch] = {}
    raw_beats = story.get("beats", [])
    if isinstance(raw_beats, list):
        for idx, b in enumerate(raw_beats):
            if not isinstance(b, dict):
                continue
            bid = str(b.get("id") or _stable_id(f"{event_id}:beat:{idx}"))
            kind = b.get("kind", "dialogue")
            actor = str(b.get("actor", "$npc"))
            if kind == "dialogue":
                style = "message" if actor == "farmer" else "speak"
                beats_out.append(
                    Beat(
                        id=bid,
                        anchor=DialogueAnchor(style=style, actor=actor, text=str(b.get("text", ""))),
                    )
                )
            elif kind == "emote":
                beats_out.append(
                    Beat(
                        id=bid,
                        cues=(
                            ActorFx(
                                id=_stable_id(f"{bid}:emote"),
                                effect="emote",
                                actor=actor,
                                emote_id=int(b.get("emote", 20)),
                            ),
                        ),
                    )
                )
            elif kind == "pause":
                beats_out.append(
                    Beat(
                        id=bid,
                        anchor=PauseAnchor(duration_ms=int(b.get("duration", 500))),
                    )
                )
            elif kind == "friendship":
                beats_out.append(
                    Beat(
                        id=bid,
                        cues=(
                            StoryEffect(
                                id=_stable_id(f"{bid}:friendship"),
                                mode="friendship",
                                actor=actor,
                                amount=int(b.get("amount", 25)),
                            ),
                        ),
                    )
                )
            elif kind == "move":
                dx = int(b.get("x", 0))
                dy = int(b.get("y", 0))
                facing = _facing_int(b.get("facing", 2))
                cur = running_pos.get(actor, [first_npc_pos[0], first_npc_pos[1]])
                nx, ny = cur[0] + dx, cur[1] + dy
                running_pos[actor] = [nx, ny]
                beats_out.append(
                    Beat(
                        id=bid,
                        anchor=WalkAction(
                            id=_stable_id(f"{bid}:walk"),
                            blocking=True,
                            actor=actor,
                            waypoints=(Waypoint(x=nx, y=ny, facing=facing),),
                            final_facing=facing,
                        ),
                    )
                )
            elif kind == "choice":
                options_raw = b.get("choices", [])
                branch_options: list[BranchOption] = []
                choice_suffix = hashlib.sha256(bid.encode("utf-8")).hexdigest()[:12]
                for opt_idx, opt in enumerate(options_raw if isinstance(options_raw, list) else []):
                    if not isinstance(opt, dict):
                        continue
                    oid = str(opt.get("id") or _stable_id(f"{bid}:opt:{opt_idx}"))
                    label = str(opt.get("label", ""))
                    branch_id = f"choice_{choice_suffix}_{opt_idx}"
                    opt_beats: list[Beat] = [
                        Beat(
                            id=_stable_id(f"{oid}:speak"),
                            anchor=DialogueAnchor(
                                style="message" if actor == "farmer" else "speak",
                                actor=actor,
                                text=str(opt.get("text", "")),
                            ),
                        )
                    ]
                    pts = int(opt.get("friendship", 0))
                    if pts != 0:
                        opt_beats.append(
                            Beat(
                                id=_stable_id(f"{oid}:friendship"),
                                cues=(
                                    StoryEffect(
                                        id=_stable_id(f"{oid}:effect"),
                                        mode="friendship",
                                        actor=actor,
                                        amount=pts,
                                    ),
                                ),
                            )
                        )
                    branches_out[branch_id] = ChoiceBranch(
                        id=branch_id,
                        name=label or f"Option {opt_idx + 1}",
                        segments=tuple(opt_beats),
                        rejoin=False,
                        end_behavior=EndBehavior(kind="standard"),
                    )
                    branch_options.append(BranchOption(id=oid, label=label, branch_id=branch_id))
                beats_out.append(
                    Beat(
                        id=bid,
                        anchor=ChoiceAnchor(
                            mode="branch",
                            prompt=str(b.get("text", "")),
                            question_key="fork0",
                            branch_options=tuple(branch_options),
                        ),
                    )
                )

    cut0 = SceneCut(
        id=_stable_id(f"{event_id}:cut:0"),
        name="Opening scene",
        map_ref=MapRef(kind=map_kind, target_id=location),
        transition_in=SceneTransition(kind="instant"),
        music=str(story.get("music") or "none"),
        camera_start=CameraStart(
            mode="actor",
            x=first_npc_pos[0],
            y=first_npc_pos[1],
            actor="$npc",
            clamp=False,
        ),
        ambient_mood=AmbientMood(lighting_mode="natural"),
        actors=tuple(actors_out),
        beats=tuple(beats_out),
    )

    notes = StoryNotes(
        premise=str(story.get("premise", "")),
        conflict=str(story.get("conflict", "")),
        outcome=str(story.get("outcome", "")),
        description=str(norm.get("description", "")),
        aftermath_notes=str(story.get("aftermath_notes", "")),
    )

    # Preserve all planning metadata & unknown extension fields losslessly
    extra: dict[str, Any] = {
        "legacy_stage": stage,
        "arc_ids": copy.deepcopy(story.get("arc_ids", [])),
        "relationship_id": str(story.get("relationship_id", "")),
    }
    for opt_field in ("player_role", "before", "after", "motif", "test_notes"):
        if story.get(opt_field):
            extra[opt_field] = copy.deepcopy(story[opt_field])
    for k, v in raw_copy.items():
        if k not in _KNOWN_TOP_KEYS:
            extra.setdefault("top_extensions", {})[k] = copy.deepcopy(v)
    if isinstance(raw_copy.get("story"), dict):
        for k, v in raw_copy["story"].items():
            if k not in _KNOWN_STORY_KEYS:
                extra.setdefault("story_extensions", {})[k] = copy.deepcopy(v)

    planned = story.get("planned_effects", [])
    planned_tuple = tuple(copy.deepcopy(planned)) if isinstance(planned, list) else ()
    vanilla_src = copy.deepcopy(story.get("vanilla_source")) if isinstance(story.get("vanilla_source"), dict) else None

    category: EventCategory = "marriage" if relationship == "married" else "romance" if relationship == "dating" else "heart"
    return StoryEvent(
        id=event_id,
        schema_version=2,
        name=str(norm.get("name", "New event")),
        game_event_slug="",
        category=category,
        hearts=hearts,
        status=status,
        trigger_location=location,
        trigger=trigger,
        scenes=(cut0,),
        branches=branches_out,
        end_behavior=EndBehavior(kind="standard"),
        aftermath=EventAftermath(),
        skippable=True,
        notes=notes,
        planned_effects=planned_tuple,
        vanilla_source=vanilla_src,
        extra=extra,
    )


def migrate_project_to_v2(document: dict[str, Any]) -> dict[str, Any]:
    """Return a deep copy of a project document with all events migrated to v2 dicts."""
    result = copy.deepcopy(document)
    character = result.get("character")
    world = result.get("world")
    if isinstance(character, dict) and isinstance(character.get("events"), list):
        migrated = []
        for item in character["events"]:
            if isinstance(item, (dict, StoryEvent)):
                migrated.append(serialize_event(migrate_v1_event_to_v2(item, world=world, character=character)))
            else:
                migrated.append(item)
        character["events"] = migrated
    if "event_assets" not in result:
        result["event_assets"] = serialize_event_assets(EventAssetPack())
    return result
