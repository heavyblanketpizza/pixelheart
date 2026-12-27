r"""Heart Events Studio — 5-Step Guided Workspace (`HeartEventsStudioPage`).

Guides writers smoothly through five calm, focused steps:
1. When & where (`WhenWhereStep`)
2. Cast & stage (`CastStageStep`)
3. Dialogue (`DialogueStep`)
4. Action & animation (`ActionPosesStep`)
5. Watch & finish (`WatchFinishStep`)

Shares ONE live interactive `StageCanvas(studio_mode=True)` and ONE
`StagePlaybackController`, reparented seamlessly across Steps 2, 4, and 5,
while keeping full MainWindow, RomancePage, DesignerPanel, PlaytestPage,
ProjectHistoryController undo/redo, and canonical Stardew 1.6 compatibility.
"""
from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from dataclasses import replace
import io
from pathlib import Path, PurePosixPath
import re
from typing import Any, cast
import uuid

from PIL import Image
from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.artwork import MAX_ARTWORK_BYTES
from meetcute_core.event_assets import (
    AnimationClip,
    CutsceneMap,
    EventAssetError,
    EventAssetPack,
    EventOutfit,
    FrameStep,
    PropAsset,
    TempActorSheet,
    ensure_tmx_outdoors_property,
    parse_event_assets,
    relative_asset_path,
    resolve_event_asset_path,
    serialize_event_assets,
)
from meetcute_core.game_scene_assets import content_root as game_content_root, load_farmer, load_texture
from meetcute_core.locations import location_name
from meetcute_core.pixel_layers import blank_painting
from meetcute_core.pixel_sheets import encode_png
from meetcute_core.projects import ProjectError, resolve_artwork
from meetcute_core.romance import ROMANCE_HEARTS
from meetcute_core.stage_sim import StageDialogueOverlay, StageFrame, clear_stage_sim_cache
from meetcute_core.story import (
    ActorFx,
    ActorMotion,
    ActorPlacement,
    AmbientMood,
    Beat,
    BranchOption,
    CameraAction,
    CameraStart,
    ChoiceAnchor,
    ChoiceBranch,
    Cue,
    DialogueAnchor,
    EndBehavior,
    EventAftermath,
    EventCategory,
    EventStatus,
    EventTrigger,
    FadeAnchor,
    FriendshipDelta,
    InitialPropPlacement,
    ItemGrant,
    MAX_ACTORS_PER_CUT,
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
    is_v2_event,
    new_kiss_beat,
    new_story_event_v2,
    parse_event,
    serialize_event,
)
from meetcute_core.story_compiler import EventReadiness, FixAction, validate_event
from meetcute_core.story_migration import migrate_v1_event_to_v2
from meetcute_core.world import cast_actor_id
from meetcute_core.xnb_preview import XnbError
from meetcute_designer.context import STEP_LABELS, WorkspaceContext, parse_story_anchor
from .aftermath_panel import AftermathPanel
from .animation_studio import AnimationStudioDialog, EventArtLibraryDialog
from .beat_strip import is_step_non_blocking, summarize_cue
from .dialogue_codec import clean_story_snippet
from .icons import event_icon, event_icon_pixmap
from .milestone_bar import EventRibbon, StepProgressBar, StudioTopBar, is_standard_milestone_event
from .outfit_dialog import CreateEventOutfitDialog
from .prop_fx_picker import CreatePropAssetDialog, CreateTempActorDialog, PropFxPickerDialog
from .scene_cut_dialog import SceneCutDialog, SceneTileBuilderDialog
from .script_drawer import ScriptInspectorDialog
from .smapi_bridge import ReadinessPopover, SmapiTestPopover
from .stage_playback import StagePlaybackController
from .step_action_poses import ActionPosesStep, layout_mode_for_width
from .step_cast_stage import CastStageStep
from .step_dialogue import DialogueStep
from .step_watch_finish import WatchFinishStep
from .step_when_where import WhenWhereStep
from .trigger_popover import TriggerPopoverDialog
from ..actor_picker import vanilla_actors
from ..pixel_painter import PixelPainterDialog
from ..skin import COLORS, display_font, ui_font
from ..stage_canvas import StageCanvas, image_from_pixels
from ..widgets import button, label


_MINIMAL_STARTER_TMX = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<map version="1.10" orientation="orthogonal" renderorder="right-down" '
    b'width="{w}" height="{h}" tilewidth="16" tileheight="16" infinite="0">'
    b'<properties><property name="{env}" value="T"/></properties>'
    b'<tileset firstgid="1" name="{sheet}" tilewidth="16" tileheight="16" '
    b'tilecount="{tilecount}" columns="{columns}">'
    b'<image source="{sheet}" width="{img_w}" height="{img_h}"/></tileset>'
    b'<layer id="1" name="Back" width="{w}" height="{h}"><data encoding="csv">{csv}</data></layer>'
    b'<layer id="2" name="Buildings" width="{w}" height="{h}"><data encoding="csv">{zeros}</data></layer>'
    b'<layer id="3" name="Front" width="{w}" height="{h}"><data encoding="csv">{zeros}</data></layer>'
    b'</map>'
)

_STEP_HINTS: tuple[str, ...] = (
    "Set when and where this event happens.",
    "Drag characters onto the map and turn them to face each other.",
    "Write each line naturally and preview how it looks in-game.",
    "Click any moment to add walks, poses, custom animations, or effects.",
    "Watch the full cutscene, choose its ending, and test it in Stardew Valley.",
)

_STEP_NEXT_LABELS: tuple[str, ...] = (
    "Next: Cast && stage →",
    "Next: Dialogue →",
    "Next: Action && animation →",
    "Next: Watch && finish →",
    "Include in mod",
)


def _safe_asset_slug(raw: str, fallback: str = "asset") -> str:
    cleaned = re.sub(r"[^a-z0-9_]+", "_", (raw or "").strip().lower()).strip("_")
    return cleaned[:48] or fallback


def _sanitize_dialogue_str(text: str) -> str:
    cleaned = text.replace("/", " ").replace("\\", "")
    out: list[str] = []
    opening = True
    for ch in cleaned:
        if ch == '"':
            out.append("“" if opening else "”")
            opening = not opening
        else:
            out.append(ch)
    return "".join(out)


def _build_starter_tmx_bytes(width: int, height: int, *, is_outdoors: bool) -> bytes:
    env = "Outdoors" if is_outdoors else "Indoors"
    if is_outdoors:
        sheet, tilecount, columns, img_w, img_h, fill_gid = (
            "spring_outdoorsTileSheet", 1975, 25, 400, 1264, "176",
        )
    else:
        sheet, tilecount, columns, img_w, img_h, fill_gid = (
            "townInterior", 2176, 32, 512, 1088, "607",
        )
    row_fill = ",".join([fill_gid] * width)
    row_zero = ",".join(["0"] * width)
    csv_fill = ",\n".join([row_fill] * height)
    csv_zero = ",\n".join([row_zero] * height)
    raw = _MINIMAL_STARTER_TMX.decode("utf-8").format(
        w=width,
        h=height,
        env=env,
        sheet=sheet,
        tilecount=tilecount,
        columns=columns,
        img_w=img_w,
        img_h=img_h,
        csv=csv_fill,
        zeros=csv_zero,
    ).encode("utf-8")
    return ensure_tmx_outdoors_property(raw, is_outdoors=is_outdoors)


def _starter_png_bytes(width: int, height: int, color: tuple[int, int, int, int]) -> bytes:
    img = Image.new("RGBA", (width, height), color)
    return encode_png(img)


def _is_dialogue_or_choice_beat(beat: Beat | None) -> bool:
    if beat is None:
        return False
    if isinstance(beat.anchor, (DialogueAnchor, ChoiceAnchor)):
        return True
    if beat.anchor is None:
        return any(isinstance(c, ActorFx) and c.effect == "text_above_head" for c in beat.cues)
    return False


class _ElideHintLabel(QLabel):
    """Single-line centered footer hint that elides cleanly on narrow screens."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._full_text = text
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setStyleSheet(f"color: {COLORS['muted']}; font-size: 12px; background: transparent;")

    def set_full_text(self, text: str) -> None:
        self._full_text = text
        self.setToolTip(text)
        self._sync_elide()

    def _sync_elide(self) -> None:
        avail = max(32, self.width() - 8) if self.width() > 0 else 360
        elided = self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight, avail)
        super().setText(elided)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_elide()


def build_story_starter(
    starter_key: str,
    *,
    hearts: int = 4,
    character: dict[str, Any] | None = None,
    project_root: Path | None = None,
) -> tuple[StoryEvent, EventAssetPack]:
    """Construct one of the 4 playable, engine-honest cozy Story Starters."""
    char = character or {}
    npc_name = str(char.get("name") or "Your character")
    rel_gate: RelationshipGate = "married" if hearts == 14 else ("dating" if hearts == 10 else "any")
    cat: EventCategory = "marriage" if hearts == 14 else ("romance" if hearts == 10 else "heart")

    if starter_key == "rainy_pier_duet":
        clip = AnimationClip(
            id=f"clip_guitar_{uuid.uuid4().hex[:6]}",
            name="Acoustic Guitar",
            target_actor="$npc",
            steps=(FrameStep(16, 1), FrameStep(17, 2), FrameStep(18, 1), FrameStep(19, 1)),
            frame_ms=180,
            mode="loop",
            placeholder=False,
        )
        ev = StoryEvent(
            id=str(uuid.uuid4()),
            name="Rainy Pier Duet",
            game_event_slug="rainy_pier_duet",
            category=cat,
            hearts=hearts,
            status="draft",
            trigger_location="Beach",
            trigger=EventTrigger(
                min_hearts=hearts,
                time_start=1700,
                time_end=2200,
                weathers=("rainy",),
                relationship=rel_gate,
                exclude_festivals=True,
                exclude_passive_festivals=("SquidFest",),
            ),
            scenes=(
                SceneCut(
                    id=str(uuid.uuid4()),
                    name="Beach Pier in Rain",
                    map_ref=MapRef(kind="vanilla", target_id="Beach"),
                    transition_in=SceneTransition(kind="black_reveal"),
                    music="rain",
                    camera_start=CameraStart(mode="tile", x=22, y=28, clamp=True),
                    ambient_mood=AmbientMood(lighting_mode="natural"),
                    actors=(
                        ActorPlacement(id=str(uuid.uuid4()), actor_id="$npc", x=21, y=28, facing=1),
                        ActorPlacement(id=str(uuid.uuid4()), actor_id="farmer", x=24, y=28, facing=3),
                    ),
                    beats=(
                        Beat(
                            id=str(uuid.uuid4()),
                            label="Start pier duet",
                            cues=(
                                SpriteAction(id=str(uuid.uuid4()), mode="animate", actor="$npc", clip_id=clip.id),
                                SpriteAction(id=str(uuid.uuid4()), mode="pose", actor="farmer", frame=98),
                                MoodAudioAction(id=str(uuid.uuid4()), mode="play_music", track_or_cue="AbigailFlute"),
                                MoodAudioAction(id=str(uuid.uuid4()), mode="glow", tint_hex="#5d8ec9", hold=True),
                                CameraAction(
                                    id=str(uuid.uuid4()),
                                    mode="pan_to_tile",
                                    x=26,
                                    y=28,
                                    duration_ms=3500,
                                    pan_velocity=(1, 0),
                                    wait_until_done=False,
                                ),
                            ),
                            anchor=DialogueAnchor(
                                style="speak",
                                actor="$npc",
                                text="Listen closely, @... I wrote this rainy melody with you in mind.$h",
                            ),
                        ),
                        Beat(
                            id=str(uuid.uuid4()),
                            cues=(
                                SpriteAction(id=str(uuid.uuid4()), mode="pose", actor="farmer", frame=99),
                                ActorFx(id=str(uuid.uuid4()), effect="emote", actor="farmer", emote_id=56),
                            ),
                            anchor=ChoiceAnchor(
                                mode="quick_reply",
                                prompt="How do you answer?",
                                quick_options=(
                                    QuickReplyOption(
                                        id=str(uuid.uuid4()),
                                        label="That melody felt like magic.",
                                        beats=(
                                            Beat(
                                                id=str(uuid.uuid4()),
                                                cues=(StoryEffect(id=str(uuid.uuid4()), mode="friendship", actor="$npc", amount=50),),
                                                anchor=DialogueAnchor(text="You always know how to make me blush, @.$l"),
                                            ),
                                        ),
                                    ),
                                    QuickReplyOption(
                                        id=str(uuid.uuid4()),
                                        label="Let me play my mini-harp along with you.",
                                        beats=(
                                            Beat(
                                                id=str(uuid.uuid4()),
                                                cues=(
                                                    SpriteAction(id=str(uuid.uuid4()), mode="pose", actor="farmer", frame=100),
                                                    StoryEffect(id=str(uuid.uuid4()), mode="friendship", actor="$npc", amount=75),
                                                ),
                                                anchor=DialogueAnchor(text="A duet in the rain... I will remember this forever.$h"),
                                            ),
                                        ),
                                    ),
                                    QuickReplyOption(
                                        id=str(uuid.uuid4()),
                                        label="The rain and waves fit it perfectly.",
                                        beats=(
                                            Beat(
                                                id=str(uuid.uuid4()),
                                                cues=(StoryEffect(id=str(uuid.uuid4()), mode="friendship", actor="$npc", amount=25),),
                                                anchor=DialogueAnchor(text="Right? The ocean keeps the steadiest rhythm.$h"),
                                            ),
                                        ),
                                    ),
                                ),
                            ),
                        ),
                        Beat(
                            id=str(uuid.uuid4()),
                            cues=(
                                SpriteAction(id=str(uuid.uuid4()), mode="stop", actor="$npc"),
                                MoodAudioAction(id=str(uuid.uuid4()), mode="stop_glow"),
                            ),
                            anchor=DialogueAnchor(text="Come on, let's get out of the rain before we catch a cold.$h"),
                        ),
                    ),
                ),
            ),
            notes=StoryNotes(
                premise=f"{npc_name} shares a rainy pier duet with the Farmer on the Beach.",
                outcome="Deepens their bond through shared music.",
            ),
        )
        return ev, EventAssetPack(clips=(clip,))

    if starter_key == "cliffside_confession":
        slug = f"starlit_cliff_{uuid.uuid4().hex[:5]}"
        tmx_ref = f"event_assets/maps/{slug}/map.tmx"
        if project_root is not None:
            dest = resolve_event_asset_path(tmx_ref, project_root)
            if dest is not None:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(_build_starter_tmx_bytes(26, 18, is_outdoors=True))
        cm = CutsceneMap(
            id=f"cm_{slug}",
            slug=slug,
            name="Starlit Cliff Overlook",
            source_kind="tile_builder",
            is_outdoors=True,
            width=26,
            height=18,
            tmx_ref=tmx_ref if project_root is not None else None,
            placeholder=project_root is None,
            placeholder_description="Save project or build set to write map file" if project_root is None else "",
        )
        br_rom = f"cliff_stay_{uuid.uuid4().hex[:5]}"
        br_fr = f"cliff_back_{uuid.uuid4().hex[:5]}"
        kiss = new_kiss_beat("$npc")
        ev = StoryEvent(
            id=str(uuid.uuid4()),
            name="Cliffside Confession",
            game_event_slug="cliffside_confession",
            category=cat,
            hearts=hearts,
            status="draft",
            trigger_location="Town",
            trigger=EventTrigger(
                min_hearts=hearts,
                time_start=1900,
                time_end=2400,
                weathers=("sunny",),
                relationship=rel_gate,
                exclude_festivals=True,
            ),
            scenes=(
                SceneCut(
                    id=str(uuid.uuid4()),
                    name="Pelican Town Evening",
                    map_ref=MapRef(kind="vanilla", target_id="Town"),
                    transition_in=SceneTransition(kind="black_reveal"),
                    music="nightTime",
                    camera_start=CameraStart(mode="actor", x=30, y=56, actor="$npc", clamp=True),
                    ambient_mood=AmbientMood(lighting_mode="natural"),
                    actors=(
                        ActorPlacement(id=str(uuid.uuid4()), actor_id="$npc", x=30, y=56, facing=2),
                        ActorPlacement(id=str(uuid.uuid4()), actor_id="farmer", x=30, y=58, facing=0),
                    ),
                    beats=(
                        Beat(
                            id=str(uuid.uuid4()),
                            anchor=DialogueAnchor(text="Hey @, the sky is crystal clear tonight. Come see my favorite cliffside overlook!$h"),
                        ),
                    ),
                ),
                SceneCut(
                    id=str(uuid.uuid4()),
                    name="Starlit Cliff Overlook",
                    map_ref=MapRef(kind="cutscene_map", target_id=cm.id),
                    transition_in=SceneTransition(kind="global_fade"),
                    music="starlight",
                    camera_start=CameraStart(mode="tile", x=13, y=9, clamp=True),
                    ambient_mood=AmbientMood(lighting_mode="unlit_bright"),
                    actors=(
                        ActorPlacement(id=str(uuid.uuid4()), actor_id="$npc", x=14, y=9, facing=3),
                        ActorPlacement(id=str(uuid.uuid4()), actor_id="farmer", x=12, y=9, facing=1),
                    ),
                    initial_props=(
                        InitialPropPlacement(instance_id="lantern_l", lantern_radius=4, x=10, y=8),
                        InitialPropPlacement(instance_id="lantern_r", lantern_radius=4, x=16, y=8),
                    ),
                    beats=(
                        Beat(
                            id=str(uuid.uuid4()),
                            anchor=DialogueAnchor(text="You can see the whole valley sleeping down there... Will you stay a little longer?$l"),
                        ),
                        Beat(
                            id=str(uuid.uuid4()),
                            anchor=ChoiceAnchor(
                                mode="branch",
                                prompt="Will you stay under the stars?",
                                question_key="fork0",
                                branch_options=(
                                    BranchOption(id=str(uuid.uuid4()), label="Always.", branch_id=br_rom),
                                    BranchOption(id=str(uuid.uuid4()), label="We should head back soon.", branch_id=br_fr),
                                ),
                            ),
                        ),
                    ),
                ),
            ),
            branches={
                br_rom: ChoiceBranch(
                    id=br_rom,
                    name="Romance — Always",
                    segments=(
                        kiss,
                        Beat(
                            id=str(uuid.uuid4()),
                            anchor=DialogueAnchor(text="Every star feels brighter when you're next to me, @.$l"),
                        ),
                    ),
                    rejoin=False,
                    end_behavior=EndBehavior(kind="position", x=18, y=26, return_location="Mountain"),
                    aftermath=EventAftermath(
                        friendship_deltas=(FriendshipDelta(actor="$npc", amount=100),),
                        mail_tomorrow=("starlit_cliff_note",),
                    ),
                ),
                br_fr: ChoiceBranch(
                    id=br_fr,
                    name="Friendship — Head Back",
                    segments=(
                        Beat(
                            id=str(uuid.uuid4()),
                            anchor=DialogueAnchor(text="Fair enough! Thanks for climbing up here with me, @.$h"),
                        ),
                    ),
                    rejoin=False,
                    end_behavior=EndBehavior(kind="position", x=18, y=26, return_location="Mountain"),
                    aftermath=EventAftermath(
                        friendship_deltas=(FriendshipDelta(actor="$npc", amount=25),),
                    ),
                ),
            },
            notes=StoryNotes(
                premise="A 2-scene evening walk to a private Cutscene Set overlook with a choice inside Temp.",
                outcome="Branches cleanly into romance or warm friendship with black-screen return to the Mountain.",
            ),
        )
        return ev, EventAssetPack(cutscene_maps=(cm,))

    if starter_key == "cozy_kitchen_cooking":
        slug = f"cozy_kitchen_{uuid.uuid4().hex[:5]}"
        tmx_ref = f"event_assets/maps/{slug}/map.tmx"
        if project_root is not None:
            dest = resolve_event_asset_path(tmx_ref, project_root)
            if dest is not None:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(_build_starter_tmx_bytes(18, 14, is_outdoors=False))
        cm = CutsceneMap(
            id=f"cm_{slug}",
            slug=slug,
            name="Cozy Kitchen Set",
            source_kind="tile_builder",
            is_outdoors=False,
            width=18,
            height=14,
            tmx_ref=tmx_ref if project_root is not None else None,
            placeholder=project_root is None,
            placeholder_description="Save project or build set to write map file" if project_root is None else "",
        )
        ev = StoryEvent(
            id=str(uuid.uuid4()),
            name="Cozy Kitchen Cooking",
            game_event_slug="cozy_kitchen_cooking",
            category=cat,
            hearts=hearts,
            status="draft",
            trigger_location="Town",
            trigger=EventTrigger(
                min_hearts=hearts,
                time_start=1100,
                time_end=1800,
                weathers=("any",),
                relationship=rel_gate,
                exclude_festivals=True,
            ),
            scenes=(
                SceneCut(
                    id=str(uuid.uuid4()),
                    name="Cozy Kitchen",
                    map_ref=MapRef(kind="cutscene_map", target_id=cm.id),
                    transition_in=SceneTransition(kind="black_reveal"),
                    music="distantBanjo",
                    camera_start=CameraStart(mode="tile", x=9, y=7, clamp=True),
                    ambient_mood=AmbientMood(lighting_mode="natural"),
                    actors=(
                        ActorPlacement(id=str(uuid.uuid4()), actor_id="$npc", x=7, y=7, facing=1),
                        ActorPlacement(id=str(uuid.uuid4()), actor_id="farmer", x=11, y=7, facing=3),
                    ),
                    initial_props=(
                        InitialPropPlacement(instance_id="soup_pot", item_id="200", x=9, y=6),
                    ),
                    beats=(
                        Beat(
                            id=str(uuid.uuid4()),
                            cues=(
                                WalkAction(
                                    id=str(uuid.uuid4()),
                                    blocking=False,
                                    actor="$npc",
                                    waypoints=(Waypoint(x=8, y=7),),
                                    final_facing=1,
                                ),
                                ActorFx(id=str(uuid.uuid4()), effect="text_above_head", actor="$npc", text="Almost ready!"),
                            ),
                            anchor=DialogueAnchor(text="Just in time, @! Grab a spoon and tell me if this needs more herbs.$h"),
                        ),
                        Beat(
                            id=str(uuid.uuid4()),
                            cues=(
                                PropAction(id=str(uuid.uuid4()), mode="spawn_item", item_id="395", x=9, y=7),
                                ActorFx(id=str(uuid.uuid4()), effect="emote", actor="farmer", emote_id=20),
                            ),
                            anchor=WaitMotionAnchor(mode="all"),
                        ),
                        Beat(
                            id=str(uuid.uuid4()),
                            anchor=DialogueAnchor(text="Here, take a warm plate for the road! Cooking is twice as fun with company.$h"),
                        ),
                    ),
                ),
            ),
            aftermath=EventAftermath(
                friendship_deltas=(FriendshipDelta(actor="$npc", amount=50),),
                items=(ItemGrant(item_id="(O)200", count=1, hold_above_head=True),),
            ),
            notes=StoryNotes(
                premise="An indoor cooking scene on a private Cutscene Set with food props and skip-safe rewards.",
                outcome="Player receives Vegetable Medley and +50 friendship points.",
            ),
        )
        return ev, EventAssetPack(cutscene_maps=(cm,))

    outfit_id = f"outfit_eve_{uuid.uuid4().hex[:5]}"
    sprite_ref = f"event_assets/outfits/{outfit_id}.png"
    if project_root is not None:
        dest = resolve_event_asset_path(sprite_ref, project_root)
        if dest is not None:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(_starter_png_bytes(64, 128, (92, 68, 128, 255)))
    outfit = EventOutfit(
        id=outfit_id,
        name="Evening Attire",
        actor_id="$npc",
        suffix="Evening",
        sprite_ref=sprite_ref if project_root is not None else None,
        placeholder=project_root is None,
        placeholder_description="Save project or paint outfit to write sprite file" if project_root is None else "",
    )
    ev = StoryEvent(
        id=str(uuid.uuid4()),
        name="Saloon Ensemble Night",
        game_event_slug="saloon_ensemble_night",
        category=cat,
        hearts=hearts,
        status="draft",
        trigger_location="Saloon",
        trigger=EventTrigger(
            min_hearts=hearts,
            time_start=1800,
            time_end=2300,
            weathers=("any",),
            relationship=rel_gate,
            exclude_festivals=True,
        ),
        scenes=(
            SceneCut(
                id=str(uuid.uuid4()),
                name="Stardrop Saloon Crowd",
                map_ref=MapRef(kind="vanilla", target_id="Saloon"),
                transition_in=SceneTransition(kind="black_reveal"),
                music="honkytonk",
                camera_start=CameraStart(mode="tile", x=14, y=18, clamp=True),
                ambient_mood=AmbientMood(lighting_mode="natural"),
                actors=(
                    ActorPlacement(id=str(uuid.uuid4()), actor_id="$npc", x=-100, y=-100, facing=0, offstage=True),
                    ActorPlacement(id=str(uuid.uuid4()), actor_id="farmer", x=14, y=19, facing=0),
                    ActorPlacement(id=str(uuid.uuid4()), actor_id="Gus", x=14, y=16, facing=2),
                    ActorPlacement(id=str(uuid.uuid4()), actor_id="Emily", x=16, y=17, facing=3),
                    ActorPlacement(id=str(uuid.uuid4()), actor_id="Sam", x=11, y=18, facing=1),
                    ActorPlacement(id=str(uuid.uuid4()), actor_id="Abigail", x=12, y=19, facing=1),
                    ActorPlacement(id=str(uuid.uuid4()), actor_id="Sebastian", x=17, y=19, facing=3),
                ),
                beats=(
                    Beat(
                        id=str(uuid.uuid4()),
                        cues=(TileAction(id=str(uuid.uuid4()), mode="do_action", x=14, y=17),),
                        anchor=DialogueAnchor(actor="Gus", text="Welcome in, @! You're right on time for tonight's toast!$h"),
                    ),
                    Beat(
                        id=str(uuid.uuid4()),
                        label="Grand entrance",
                        cues=(
                            OutfitAction(id=str(uuid.uuid4()), actor="$npc", outfit_id=outfit.id, apply_sprite=True, apply_portrait=False),
                            ActorMotion(id=str(uuid.uuid4()), mode="warp", actor="$npc", x=14, y=22, offstage=False),
                            MoodAudioAction(id=str(uuid.uuid4()), mode="play_sound", track_or_cue="doorClose"),
                        ),
                        anchor=WalkAction(
                            id=str(uuid.uuid4()),
                            blocking=True,
                            actor="$npc",
                            waypoints=(Waypoint(x=14, y=20),),
                            final_facing=0,
                        ),
                    ),
                    Beat(
                        id=str(uuid.uuid4()),
                        cues=(
                            ActorFx(id=str(uuid.uuid4()), effect="jump", actor="Sam"),
                            ActorFx(id=str(uuid.uuid4()), effect="emote", actor="Emily", emote_id=32),
                            ActorFx(id=str(uuid.uuid4()), effect="emote", actor="$npc", emote_id=20),
                        ),
                        anchor=DialogueAnchor(text="Hope I didn't keep everyone waiting! Saved a seat right next to you, @.$h"),
                    ),
                ),
            ),
        ),
        aftermath=EventAftermath(
            friendship_deltas=(FriendshipDelta(actor="$npc", amount=50),),
        ),
        notes=StoryNotes(
            premise="Lively multi-actor Saloon night with an offstage entrance, evening outfit swap, and lamp toggle.",
            outcome="Ensemble celebrates together around the Farmer.",
        ),
    )
    return ev, EventAssetPack(outfits=(outfit,))


class BranchAftermathDialog(QDialog):
    """Inline modal dialog for editing a Story Branch's ending and rewards without leaving Step 3."""

    askAiEndingRequested = Signal()

    def __init__(
        self,
        branch: ChoiceBranch,
        *,
        event_id: str = "",
        character: dict[str, Any] | None = None,
        world: dict[str, Any] | None = None,
        npc_name: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self._branch = branch
        self.setWindowTitle(f"Branch Ending & Rewards — {branch.name or branch.id}")
        self.setMinimumSize(540, 500)
        self.resize(580, 560)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        self.panel = AftermathPanel(embedded=False, parent=self)
        self.panel.load_branch_aftermath(
            branch,
            event_id=event_id,
            character=character,
            world=world,
            npc_name=npc_name,
        )
        self.panel.askAiEndingRequested.connect(self.askAiEndingRequested.emit)
        root.addWidget(self.panel, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addStretch()
        self.cancel_btn = button("Cancel", self.reject)
        self.save_btn = button("Save branch ending", self.accept, "primary")
        self.save_btn.setAccessibleName("Save branch ending and rewards")
        footer.addWidget(self.cancel_btn)
        footer.addWidget(self.save_btn)
        root.addLayout(footer)

    def result_branch(self) -> ChoiceBranch:
        return self.panel.apply_to_branch(self._branch)


class VillagerPickerDialog(QDialog):
    """Searchable portrait villager picker dialog for Step 2 & Step 4 cast additions (H8)."""

    def __init__(
        self,
        options: Sequence[tuple[str, str]],
        *,
        portraits: dict[str, QImage] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._options: list[tuple[str, str]] = list(options)
        self._portraits: dict[str, QImage] = portraits or {}
        self._selected_id: str | None = None

        self.setWindowTitle("Add Character to Scene — MEETC#TE")
        self.setMinimumSize(360, 420)
        self.resize(400, 460)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        root.addWidget(label("Search townsfolk or supporting cast to add to this scene.", "muted", True))

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search villager name…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setAccessibleName("Search villager or character name")
        self.search_edit.textChanged.connect(self._rebuild_list)
        root.addWidget(self.search_edit)

        self.villager_list = QListWidget()
        self.villager_list.setIconSize(QSize(28, 28))
        self.villager_list.setAccessibleName("Available villagers and cast characters")
        self.villager_list.itemDoubleClicked.connect(lambda _item: self._accept_current())
        root.addWidget(self.villager_list, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addStretch()
        self.cancel_btn = button("Cancel", self.reject)
        self.add_btn = button("Add to scene", self._accept_current, "primary")
        self.add_btn.setAccessibleName("Add selected character to scene")
        footer.addWidget(self.cancel_btn)
        footer.addWidget(self.add_btn)
        root.addLayout(footer)

        self._rebuild_list("")

    def _icon_for(self, actor_id: str) -> QIcon:
        sheet = self._portraits.get(actor_id)
        if sheet is not None and not sheet.isNull() and sheet.width() >= 2 and sheet.height() >= 2:
            side = min(sheet.height(), sheet.width() // 2 if sheet.width() >= 128 else sheet.width())
            if side > 0:
                crop = sheet.copy(0, 0, side, side)
                pix = QPixmap.fromImage(crop).scaled(
                    28, 28, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation
                )
                return QIcon(pix)
        return event_icon("actor", 20)

    def _rebuild_list(self, query: str) -> None:
        needle = (query or "").strip().casefold()
        self.villager_list.clear()
        for caption, actor_id in self._options:
            if needle and needle not in caption.casefold() and needle not in actor_id.casefold():
                continue
            item = QListWidgetItem(self._icon_for(actor_id), caption)
            item.setData(Qt.ItemDataRole.UserRole, actor_id)
            item.setToolTip(actor_id if actor_id != caption else caption)
            self.villager_list.addItem(item)
        if self.villager_list.count() > 0:
            self.villager_list.setCurrentRow(0)
            self.add_btn.setEnabled(True)
        else:
            self.add_btn.setEnabled(False)

    def _accept_current(self) -> None:
        item = self.villager_list.currentItem()
        if item is None:
            return
        aid = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(aid, str) and aid:
            self._selected_id = aid
            self.accept()

    def selected_actor_id(self) -> str | None:
        return self._selected_id


class HeartEventsStudioPage(QWidget):
    """5-Step Guided Heart Events Studio workspace for Meetcute."""

    changed = Signal()
    contextChanged = Signal()
    openDesignerRequested = Signal(str)
    generateEventArtworkRequested = Signal(str, str, str)
    openLifeSectionRequested = Signal()
    openLifeRuleRequested = Signal(str, str)
    addLifeRuleRequested = Signal(str, str)
    focusStageToggled = Signal(bool)

    def __init__(self, window=None, parent=None):
        super().__init__(parent)
        self.window = window
        self._loading = False
        self._syncing = False
        self._project_file: Path | None = None
        self._game_root: Path | None = None
        self._character: dict[str, Any] = {}
        self._world: dict[str, Any] = {}
        self._document_ref: dict[str, Any] = {}
        self._legacy_relationships: list[Any] = []
        self._legacy_storyline: dict[str, Any] = {}

        self._events: list[StoryEvent] = []
        self._assets: EventAssetPack = EventAssetPack()
        self._readiness_map: dict[str, EventReadiness] = {}

        self._selected_hearts: int | None = 2
        self._selected_event_id: str = ""
        self._last_parts: dict[int, str] = {}
        self._current_step: int = 0
        self._selection_kind: str = "step"
        self._selected_cut: int = 0
        self._selected_beat: int = 0
        self._selected_cue: int | None = None
        self._branch_stack: list[tuple[str, str]] = []
        self._selected_actor_id: str = "$npc"
        self._selected_asset_kind: str | None = None
        self._selected_asset_id: str | None = None
        self._aftermath_branch_id: str | None = None
        self._layout_mode: str = ""
        self._focus_stage_active: bool = False
        self._loaded_map_key: tuple[str, str, str, float | None] | None = None
        self._loaded_artwork_sig: tuple[Any, ...] | None = None
        self._deferred_map_ref: MapRef | None = None
        self._deferred_artwork_load: bool = False
        self._defer_map_sync: bool = False
        self._last_installed_text: str = ""
        self._picking_end_tile: bool = False
        self._picking_end_tile_target: Any = None
        self._playback_paused_on_choice: bool = False
        self._last_choice_options: list[tuple[int, str]] = []
        self._user_dialogue_overlay_pref: bool = False
        self._step2_grid_visible: bool = False
        self._step4_walkable_tiles: bool = False
        self._walk_auto_grid: bool = False
        self._artwork_enabled: bool = False
        self._last_emitted_context: WorkspaceContext | None = None
        self._active_art_library: EventArtLibraryDialog | None = None
        self._mounted_stage_slot: QVBoxLayout | None = None

        self._undo_stack: list[tuple[list[StoryEvent], EventAssetPack]] = []
        self._redo_stack: list[tuple[list[StoryEvent], EventAssetPack]] = []

        self._sprites_qimg: dict[str, QImage] = {}
        self._sprites_pil: dict[str, Image.Image] = {}
        self._sprite_paths: dict[str, Path] = {}
        self._portraits_qimg: dict[str, QImage] = {}
        self._portraits_pil: dict[str, Image.Image] = {}
        self._portrait_paths: dict[str, Path] = {}
        self._outfit_sprites_qimg: dict[str, QImage] = {}
        self._outfit_portraits_qimg: dict[str, QImage] = {}
        self._temp_actor_qimg: dict[str, QImage] = {}
        self._prop_textures_qimg: dict[str, QImage] = {}
        self._vanilla_art_cache: dict[tuple[str, str], tuple[QImage | None, Image.Image | None, QImage | None]] = {}
        self._pending_asset_bytes: dict[str, bytes] = {}
        self._pending_asset_targets: dict[str, tuple[str, str]] = {}

        self.playback = StagePlaybackController(self, fps=30)

        self.setAccessibleName("Heart Events Studio")
        self._build_ui()
        self._connect_signals()
        self._install_shortcuts()

        if window is not None and hasattr(window, "identity") and "romanceable" in getattr(window.identity, "fields", {}):
            window.identity.fields["romanceable"].toggled.connect(self._on_romanceable_toggled)

        self.update_responsive_layout(max(1100, self.width() or 1100))

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Row 1 (42px): Heart milestone ribbon
        self.ribbon = EventRibbon()
        self.event_ribbon = self.ribbon
        root.addWidget(self.ribbon)

        # Row 2 (42px): Clean event header with zero duplicate When/Play/Test buttons
        self.top_bar = StudioTopBar(step_mode=True)
        root.addWidget(self.top_bar)

        # Row 3 (40px): 5-step guided progress bar
        self.step_bar = StepProgressBar()
        self.step_bar.setVisible(False)
        root.addWidget(self.step_bar)

        # Main body: Empty Gallery vs 5-Step Guided Workspace
        self.main_stack = QStackedWidget()
        self.main_stack.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        root.addWidget(self.main_stack, 1)

        self.empty_gallery = self._build_empty_gallery()
        self.main_stack.addWidget(self.empty_gallery)

        self.workspace_stack = QWidget()
        self.workspace_stack.setObjectName("studioGuidedWorkspace")
        self.workspace_stack.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.workspace_stack.setStyleSheet(f"QWidget#studioGuidedWorkspace {{ background: {COLORS['page']}; }}")
        ws_lay = QVBoxLayout(self.workspace_stack)
        ws_lay.setContentsMargins(0, 0, 0, 0)
        ws_lay.setSpacing(0)

        self.step_stack = QStackedWidget()
        self.step_stack.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.when_where_step = WhenWhereStep()
        self.cast_stage_step = CastStageStep()
        self.dialogue_step = DialogueStep()
        self.action_poses_step = ActionPosesStep()
        self.watch_finish_step = WatchFinishStep()

        self.step_stack.addWidget(self.when_where_step)    # 0: 1. When & where
        self.step_stack.addWidget(self.cast_stage_step)    # 1: 2. Cast & stage
        self.step_stack.addWidget(self.dialogue_step)      # 2: 3. Dialogue
        self.step_stack.addWidget(self.action_poses_step)  # 3: 4. Action & poses
        self.step_stack.addWidget(self.watch_finish_step)  # 4: 5. Watch & finish
        ws_lay.addWidget(self.step_stack, 1)

        # Calm Guided Footer Bar (44px)
        self.footer_bar = self._build_guided_footer()
        ws_lay.addWidget(self.footer_bar)

        self.main_stack.addWidget(self.workspace_stack)

        # Single shared live StageCanvas reparented cleanly across Steps 2, 4, and 5
        self.stage_canvas = StageCanvas(studio_mode=True)
        self.canvas = self.stage_canvas
        self.canvas.set_header_visible(False)
        self.canvas.set_dialogue_overlay_visible(False)
        self.canvas.installEventFilter(self)
        self._mount_stage_canvas_into(self.cast_stage_step.stage_slot)

        # Canonical public sub-widget aliases
        self.storyboard = self.action_poses_step.storyboard
        self.beat_strip = self.storyboard
        self.inspector = self.action_poses_step.inspector
        self.step_inspector = self.inspector
        self.aftermath_panel = self.watch_finish_step.aftermath_panel
        self.smapi_card = self.watch_finish_step.smapi_card
        self.smapi_card.set_export_install_callback(self._run_export_and_install)

        self.action_poses_step.act_expand_stage.setCheckable(True)
        self.focus_stage_btn = self.action_poses_step.act_expand_stage
        self.act_dialogue_overlay = self.action_poses_step.act_dialogue_overlay
        self.act_cam_view = self.action_poses_step.act_camera_view

        # Branch-ending indicator tucked cleanly inside Step 5's Ending card (hidden unless editing a branch)
        self._branch_ending_bar = QFrame()
        self._branch_ending_bar.setObjectName("branchEndingBanner")
        self._branch_ending_bar.setStyleSheet(
            f"QFrame#branchEndingBanner {{ background: {COLORS['gold_soft']}; "
            f"border: 1px solid {COLORS['gold_rule']}; border-radius: 6px; }}"
        )
        bel = QHBoxLayout(self._branch_ending_bar)
        bel.setContentsMargins(10, 5, 8, 5)
        bel.setSpacing(8)
        self._branch_ending_label = label("Editing branch ending", "fieldLabel", True)
        bel.addWidget(self._branch_ending_label, 1)
        self._branch_ending_reset_btn = QPushButton("Main event ending")
        self._branch_ending_reset_btn.setFixedHeight(24)
        self._branch_ending_reset_btn.setStyleSheet(
            f"QPushButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['cedar_button']}; border-radius: 5px; "
            f"padding: 2px 8px; min-height: 0px; min-width: 0px; font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
            f"QPushButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
        )
        self._branch_ending_reset_btn.clicked.connect(self._exit_branch_aftermath_mode)
        bel.addWidget(self._branch_ending_reset_btn)
        self._branch_ending_bar.setVisible(False)
        ending_lay = self.watch_finish_step.ending_card.layout()
        if isinstance(ending_lay, QVBoxLayout):
            ending_lay.insertWidget(1, self._branch_ending_bar)

        # Detached Stardew Script & Content Patcher Patches dialog (from More ▾)
        self._script_dialog = ScriptInspectorDialog(self)
        self.script_drawer = self._script_dialog.drawer

        self._sync_footer()

    def _build_guided_footer(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("studioGuidedFooter")
        bar.setFixedHeight(44)
        bar.setStyleSheet(
            f"QFrame#studioGuidedFooter {{ background: {COLORS['paper']}; "
            f"border-top: 1px solid {COLORS['rule']}; }}"
        )
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 6, 12, 6)
        row.setSpacing(10)

        self.back_step_btn = QPushButton("← Back")
        self.back_step_btn.setFixedHeight(30)
        self.back_step_btn.setFont(ui_font(12, semibold=True))
        self.back_step_btn.setAccessibleName("Previous step")
        self.back_step_btn.setStyleSheet(
            f"QPushButton {{ border-image: none; background: {COLORS['highlight']}; "
            f"border: 1px solid {COLORS['cedar_button']}; border-radius: 6px; "
            f"padding: 2px 12px; min-height: 0px; min-width: 0px; color: {COLORS['text']}; }}"
            f"QPushButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
            f"QPushButton:pressed {{ background: {COLORS['pressed']}; }}"
        )
        self.back_step_btn.clicked.connect(self._on_back_step_clicked)
        row.addWidget(self.back_step_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.step_hint_label = _ElideHintLabel(_STEP_HINTS[0])
        row.addWidget(self.step_hint_label, 1, Qt.AlignmentFlag.AlignVCenter)

        self.next_step_btn = QPushButton(_STEP_NEXT_LABELS[0])
        self.next_step_btn.setObjectName("primary")
        self.next_step_btn.setFixedHeight(30)
        self.next_step_btn.setFont(ui_font(12, semibold=True))
        self.next_step_btn.setAccessibleName("Next step")
        self.next_step_btn.setStyleSheet(
            f"QPushButton {{ border-image: none; background: {COLORS['primary']}; "
            f"border: 1px solid {COLORS['primary_border']}; border-radius: 6px; "
            f"padding: 2px 14px; min-height: 0px; min-width: 0px; color: {COLORS['primary_text']}; }}"
            f"QPushButton:hover {{ background: {COLORS['primary_hover']}; }}"
            f"QPushButton:pressed {{ background: {COLORS['primary_pressed']}; }}"
        )
        self.next_step_btn.clicked.connect(self._on_next_step_clicked)
        row.addWidget(self.next_step_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        return bar

    def _build_empty_gallery(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet(f"QScrollArea {{ background: {COLORS['page']}; }}")

        outer = QWidget()
        outer.setObjectName("emptyGalleryOuter")
        outer.setStyleSheet(f"QWidget#emptyGalleryOuter {{ background: {COLORS['page']}; }}")
        outer_lay = QHBoxLayout(outer)
        outer_lay.setContentsMargins(24, 22, 24, 24)
        outer_lay.setSpacing(0)

        page = QWidget()
        page.setMaximumWidth(920)
        page.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)

        self.empty_title = label("Start a new heart event", "sectionTitle")
        self.empty_title.setFont(display_font(22))
        self.empty_subtitle = label(
            "Build from scratch with custom animations, event outfits, props, and private sets, browse Stardew events, or start from a template.",
            "muted",
            True,
        )
        title_box = QVBoxLayout()
        title_box.setContentsMargins(0, 0, 0, 2)
        title_box.setSpacing(4)
        title_box.addWidget(self.empty_title)
        title_box.addWidget(self.empty_subtitle)
        lay.addLayout(title_box)

        top_row = QHBoxLayout()
        top_row.setSpacing(12)

        self.blank_stage_btn = self._gallery_card(
            "scene",
            "Blank stage",
            "Start with an empty scene and direct every step yourself.",
            "Create blank event",
            lambda: self.create_blank_event(self._selected_hearts or 2),
            primary=True,
        )
        self.dissector_btn = self._gallery_card(
            "book",
            "Browse Stardew events",
            "Watch real Stardew Valley heart events and import one as a starting point.",
            "Browse events...",
            self.open_vanilla_dissector,
        )
        self.ai_cowrite_btn = self._gallery_card(
            "sparkle",
            "Write with AI designer",
            "Draft dialogue, pacing, or a full multi-scene story in the AI panel.",
            "Open AI designer",
            self._open_ai_designer_for_milestone,
        )
        top_row.addWidget(self.blank_stage_btn, 1)
        top_row.addWidget(self.dissector_btn, 1)
        top_row.addWidget(self.ai_cowrite_btn, 1)
        lay.addLayout(top_row)

        templates_hdr = label("Starter templates", "fieldLabel")
        templates_hdr.setStyleSheet(f"font-size: 14px; font-weight: 700; color: {COLORS['text']}; padding-top: 6px;")
        lay.addWidget(templates_hdr)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        self.starter_buttons: dict[str, QPushButton] = {}
        starters = (
            (
                "rainy_pier_duet",
                "rain",
                "Rainy pier duet",
                "A quiet rainy evening by the water with custom music and a player choice.",
            ),
            (
                "cliffside_confession",
                "sunset",
                "Cliffside confession",
                "Start in town, fade to a starry overlook, and branch into two endings.",
            ),
            (
                "cozy_kitchen_cooking",
                "cooking",
                "Cooking together",
                "A cozy indoor kitchen scene with food props and a small keepsake gift.",
            ),
            (
                "saloon_ensemble_night",
                "saloon",
                "Evening at the Saloon",
                "A lively group scene with townsfolk, an outfit change, and a surprise entrance.",
            ),
        )
        for idx, (skey, icon_name, title, desc) in enumerate(starters):
            card_w = self._gallery_card(
                icon_name,
                title,
                desc,
                "Use template",
                lambda k=skey: self.create_from_starter(k),
            )
            btn = card_w.findChild(QPushButton)
            if btn is not None:
                self.starter_buttons[skey] = btn
            grid.addWidget(card_w, idx // 2, idx % 2)
        lay.addLayout(grid)
        lay.addStretch(1)

        outer_lay.addStretch(1)
        outer_lay.addWidget(page, 10)
        outer_lay.addStretch(1)
        scroll.setWidget(outer)
        return scroll

    def _gallery_card(
        self,
        icon_name: str,
        title: str,
        desc: str,
        cta: str,
        callback,
        *,
        primary: bool = False,
    ) -> QFrame:
        frame = QFrame()
        frame.setObjectName("galleryCard")
        frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        frame.setStyleSheet(
            f"QFrame#galleryCard {{ background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 8px; }}"
            "QFrame#galleryCard QLabel { background: transparent; }"
        )
        fl = QVBoxLayout(frame)
        fl.setContentsMargins(16, 14, 16, 14)
        fl.setSpacing(8)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(7)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(event_icon_pixmap(icon_name, 18))
        icon_lbl.setFixedSize(18, 18)
        icon_lbl.setStyleSheet("background: transparent;")
        head.addWidget(icon_lbl)
        t_lbl = label(title, "fieldLabel", True)
        t_lbl.setStyleSheet(f"font-size: 13px; font-weight: 700; color: {COLORS['text']}; background: transparent;")
        head.addWidget(t_lbl, 1)
        fl.addLayout(head)

        d_lbl = label(desc, "muted", True)
        d_lbl.setStyleSheet(f"font-size: 12px; color: {COLORS['muted']}; background: transparent;")
        fl.addWidget(d_lbl)
        fl.addStretch(1)

        btn = QPushButton(cta)
        btn.setFixedHeight(32)
        if primary:
            btn.setObjectName("primary")
            btn.setStyleSheet(
                f"QPushButton {{ border-image: none; background: {COLORS['primary']}; border: 1px solid {COLORS['primary_border']}; "
                f"border-radius: 5px; padding: 0px 14px; min-height: 30px; color: {COLORS['primary_text']}; font-weight: 600; font-size: 12px; }}"
                f"QPushButton:hover {{ border-image: none; background: {COLORS['primary_hover']}; }}"
            )
        else:
            btn.setStyleSheet(
                f"QPushButton {{ border-image: none; background: {COLORS['highlight']}; border: 1px solid {COLORS['cedar_button']}; "
                f"border-radius: 5px; padding: 0px 14px; min-height: 30px; color: {COLORS['text']}; font-weight: 600; font-size: 12px; }}"
                f"QPushButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
            )
        btn.clicked.connect(callback)
        btn.setAccessibleName(f"{title}: {cta}")
        fl.addWidget(btn, 0, Qt.AlignmentFlag.AlignLeft)
        return frame

    def _connect_signals(self) -> None:
        # Row 1: EventRibbon
        self.ribbon.milestoneSelected.connect(self.select_heart)
        self.ribbon.specialEventSelected.connect(self.open_event)
        self.ribbon.newEventRequested.connect(self._on_new_event_requested)

        # Row 2: StudioTopBar (step_mode=True)
        self.top_bar.titleChanged.connect(self._on_title_changed)
        self.top_bar.partSelected.connect(self.open_event)
        self.top_bar.artClipsClicked.connect(lambda: self.open_art_library())
        self.top_bar.whenClicked.connect(lambda: self.set_current_step(0))
        self.top_bar.readinessClicked.connect(self.open_readiness_popover)
        self.top_bar.playClicked.connect(self.playback.toggle_play)
        self.top_bar.testInGameClicked.connect(lambda: self.set_current_step(4))
        self.top_bar.storyNotesRequested.connect(self._select_story_notes)
        self.top_bar.startersDissectorRequested.connect(self.open_vanilla_dissector)
        self.top_bar.duplicateEventRequested.connect(self.duplicate_current_event)
        self.top_bar.toggleScriptDrawerRequested.connect(self.open_script_inspector)
        self.top_bar.deleteEventRequested.connect(self.delete_current_event)

        # Row 3: StepProgressBar
        self.step_bar.stepSelected.connect(self.set_current_step)

        # Step 1: WhenWhereStep
        self.when_where_step.choosePlaceRequested.connect(self._open_edit_scene_dialog)
        self.when_where_step.buildCutsceneSetRequested.connect(self._on_step1_build_cutscene_set)
        self.when_where_step.fixPlaceholderSetRequested.connect(
            lambda cid: self._fix_placeholder_asset("cutscene_map", cid)
        )
        self.when_where_step.addSceneRequested.connect(self.open_add_scene_dialog)
        self.when_where_step.removeSceneRequested.connect(self._remove_scene_at)
        self.when_where_step.triggerUpdated.connect(self._on_step1_trigger_updated)
        self.when_where_step.notesUpdated.connect(self._on_step1_notes_updated)
        self.when_where_step.askAiNotesRequested.connect(self._on_ask_ai_notes)

        # Step 2: CastStageStep
        self.cast_stage_step.sceneIndexChanged.connect(self._on_step2_scene_changed)
        self.cast_stage_step.modeChanged.connect(self._on_step2_mode_changed)
        self.cast_stage_step.gridToggled.connect(self._on_step2_grid_toggled)
        self.cast_stage_step.actorSelected.connect(self._on_step2_actor_selected)
        self.cast_stage_step.actorFacingChanged.connect(self._on_step2_actor_facing)
        self.cast_stage_step.actorOutfitChanged.connect(self._on_step2_actor_outfit)
        self.cast_stage_step.actorOffstageChanged.connect(self._on_step2_actor_offstage)
        self.cast_stage_step.actorRemoved.connect(self._on_step2_actor_removed)
        self.cast_stage_step.addVillagerRequested.connect(self._quick_add_cast_dialog)
        self.cast_stage_step.addTempActorRequested.connect(self._open_create_temp_actor_dialog)
        self.cast_stage_step.paintOutfitRequested.connect(self._open_paint_outfit_dialog)
        self.cast_stage_step.sceneMoodChanged.connect(self._on_step2_scene_mood_changed)
        self.cast_stage_step.editPlaceRequested.connect(
            lambda c_idx: self._open_edit_scene_dialog(self._selected_cut if self._branch_stack else c_idx)
        )
        self.cast_stage_step.addStartingPropRequested.connect(self._on_step2_add_starting_prop)
        self.cast_stage_step.removeStartingPropRequested.connect(self._on_step2_remove_starting_prop)
        self.cast_stage_step.fixAssetRequested.connect(self._fix_placeholder_asset)
        self.cast_stage_step.generateAssetRequested.connect(self._request_event_artwork_generation)
        self.cast_stage_step.clearObstaclesRequested.connect(self._on_step2_clear_obstacles)

        # Step 3: DialogueStep
        self.dialogue_step.selectionChanged.connect(self._on_step3_selection_changed)
        self.dialogue_step.eventMutated.connect(self._on_step3_event_mutated)
        self.dialogue_step.addSceneRequested.connect(self.open_add_scene_dialog)
        self.dialogue_step.splitSceneAfterRequested.connect(self._on_step3_split_scene_after)
        self.dialogue_step.editSceneRequested.connect(self._open_edit_scene_dialog)
        self.dialogue_step.openBranchAftermathRequested.connect(self._open_branch_aftermath_dialog)
        self.dialogue_step.askAiDialogueRequested.connect(self._on_ask_ai_dialogue)
        self.dialogue_step.editSilentStepRequested.connect(self._on_step3_edit_silent_step)

        # Step 4: ActionPosesStep chrome + Storyboard + Inspector
        self.action_poses_step.toolSelected.connect(self.canvas.set_tool)
        self.action_poses_step.toolBannerDoneRequested.connect(self._on_stage_tool_banner_done)
        self.action_poses_step.toolBannerActionRequested.connect(self._on_stage_tool_banner_action)
        self.action_poses_step.artClipsRequested.connect(lambda: self.open_art_library())
        self.action_poses_step.sceneSwitchRequested.connect(self._select_scene)
        self.action_poses_step.addSceneRequested.connect(self.open_add_scene_dialog)
        self.action_poses_step.playToggled.connect(self.playback.toggle_play)
        self.action_poses_step.playFromHereRequested.connect(self.playback.play_from_current)
        self.action_poses_step.prevStepRequested.connect(self.playback.step_prev)
        self.action_poses_step.nextStepRequested.connect(self.playback.step_next)
        self.action_poses_step.speedSelected.connect(self._set_playback_speed)
        self.action_poses_step.cameraViewToggled.connect(self.playback.set_camera_view)
        self.action_poses_step.dialogueOverlayToggled.connect(self._on_step4_dialogue_overlay_toggled)
        self.action_poses_step.gridToggled.connect(self._on_step4_walkable_toggled)
        self.action_poses_step.focusStageRequested.connect(self.toggle_focus_stage)
        self.action_poses_step.actorSelected.connect(self.select_cast_actor)
        self.action_poses_step.actorFacingChanged.connect(self._on_step4_actor_facing)
        self.action_poses_step.poseQuickRequested.connect(self._jump_to_selected_actor_pose)
        self.action_poses_step.addActorRequested.connect(self._quick_add_cast_dialog)

        self.storyboard.sceneSelected.connect(self._select_scene)
        self.storyboard.sceneSettingsRequested.connect(self._open_edit_scene_dialog)
        self.storyboard.stepSelected.connect(self._select_step)
        self.storyboard.cueSelected.connect(self._select_cue)
        self.storyboard.aftermathSelected.connect(self._select_aftermath)
        self.storyboard.branchAftermathSelected.connect(self._select_branch_aftermath)
        self.storyboard.quickAddRequested.connect(self.quick_add_step)
        self.storyboard.addParallelActionRequested.connect(self._prompt_add_parallel_action)
        self.storyboard.deleteCueRequested.connect(self._delete_cue_at)
        self.storyboard.splitCueRequested.connect(self._split_cue_to_own_step)
        self.storyboard.mergeStepWithPreviousRequested.connect(self._merge_step_with_previous)
        self.storyboard.mergeStepIntoTargetRequested.connect(self._merge_step_into_target)
        self.storyboard.moveStepRequested.connect(self._move_step)
        self.storyboard.duplicateStepRequested.connect(self._duplicate_step)
        self.storyboard.deleteStepRequested.connect(self._delete_step)
        self.storyboard.quickOptionSelected.connect(self._select_quick_option)
        self.storyboard.enterBranchRequested.connect(self._enter_branch)
        self.storyboard.breadcrumbPopped.connect(self._pop_branch_breadcrumb)
        self.storyboard.placeholderFixRequested.connect(self._fix_placeholder_asset)

        self.inspector.stepUpdated.connect(self._on_inspector_step_updated)
        self.inspector.cueUpdated.connect(self._on_inspector_cue_updated)
        self.inspector.selectCueRequested.connect(
            lambda c_idx: self._select_cue(self._selected_cut, self._selected_beat, c_idx)
        )
        self.inspector.backToStepRequested.connect(self._on_inspector_back_requested)
        self.inspector.addParallelActionRequested.connect(self._add_parallel_action_kind)
        self.inspector.removeParallelActionRequested.connect(
            lambda c_idx: self._delete_cue_at(self._selected_cut, self._selected_beat, c_idx)
        )
        self.inspector.editWalkOnStageRequested.connect(self._activate_walk_tool_for_current)
        self.inspector.activateCameraToolRequested.connect(self._activate_camera_tool_for_current)
        self.inspector.pickCameraOnMapRequested.connect(self._on_inspector_pick_camera_on_map)
        self.inspector.posePreviewRequested.connect(self._on_pose_preview_requested)
        self.inspector.kissMomentRequested.connect(self.insert_kiss_moment)
        self.inspector.clipSaved.connect(self._on_clip_saved)
        self.inspector.openAnimationStudioRequested.connect(
            lambda actor: self.open_animation_studio(actor_id=actor)
        )
        self.inspector.createOutfitRequested.connect(self._open_paint_outfit_dialog)
        self.inspector.outfitSelected.connect(self._on_inspector_outfit_selected)
        self.inspector.paintOutfitRequested.connect(self._open_paint_outfit_dialog)
        self.inspector.drawPoseRowRequested.connect(self._on_draw_pose_row_requested)
        self.inspector.spriteSheetUpdated.connect(self._on_sprite_sheet_updated)
        self.inspector.propAssetCreated.connect(self._on_prop_asset_created)
        self.inspector.propAssetUpdated.connect(self._on_prop_asset_updated)
        self.inspector.propStampChanged.connect(self._on_inspector_prop_stamp_changed)
        self.inspector.tempActorCreated.connect(self._on_temp_actor_created)
        self.inspector.clearAllFxRequested.connect(self._add_clear_all_fx_action)
        self.inspector.enterBranchRequested.connect(self._enter_branch)
        self.inspector.branchUpdated.connect(self._on_branch_updated)
        self.inspector.branchesCreated.connect(self._on_branches_created)
        self.inspector.editBranchAftermathRequested.connect(self._select_branch_aftermath)
        self.inspector.sceneUpdated.connect(self._on_inspector_scene_updated)
        self.inspector.changeSceneMapRequested.connect(lambda: self._open_edit_scene_dialog(self._selected_cut))
        self.inspector.aftermathUpdated.connect(self._on_aftermath_updated)
        self.inspector.branchAftermathUpdated.connect(self._on_branch_aftermath_updated)
        self.inspector.pickEndTileRequested.connect(lambda: self._on_pick_end_tile_requested(self.inspector.aftermath_panel))
        self.inspector.jumpToBranchRequested.connect(self._on_jump_to_branch_aftermath)
        self.inspector.notesUpdated.connect(self._on_notes_updated)
        self.inspector.openLifeSectionRequested.connect(self.openLifeSectionRequested.emit)
        self.inspector.openLifeRuleRequested.connect(self.openLifeRuleRequested.emit)
        self.inspector.addLifeRuleRequested.connect(self.addLifeRuleRequested.emit)
        if hasattr(self.inspector, "editDialogueInStep3Requested"):
            self.inspector.editDialogueInStep3Requested.connect(self._on_edit_dialogue_in_step3_requested)

        # Step 5: WatchFinishStep + embedded AftermathPanel
        self.watch_finish_step.playFromStartRequested.connect(lambda: self.playback.restart(autoplay=True))
        self.watch_finish_step.playPauseRequested.connect(self.playback.toggle_play)
        self.watch_finish_step.prevStepRequested.connect(self.playback.step_prev)
        self.watch_finish_step.nextStepRequested.connect(self.playback.step_next)
        self.watch_finish_step.speedSelected.connect(self._set_playback_speed)
        self.watch_finish_step.cameraViewToggled.connect(self.playback.set_camera_view)
        self.watch_finish_step.rewindChoiceRequested.connect(self._on_rewind_to_choice)
        self.watch_finish_step.switchBranchRequested.connect(self._switch_playback_option)
        self.watch_finish_step.statusToggled.connect(self._on_readiness_status_toggled)
        self.watch_finish_step.fixRequested.connect(self.apply_fix_action)
        self.watch_finish_step.exportAndInstallRequested.connect(self._run_export_and_install)
        self.watch_finish_step.openModsFolderRequested.connect(self._open_mods_folder)
        self.watch_finish_step.askAiFixRequested.connect(self._on_ask_ai_fix)
        self.watch_finish_step.askAiEndingRequested.connect(self._on_ask_ai_ending)
        self.watch_finish_step.activeTabChanged.connect(lambda _tab: self._emit_context_changed())

        self.aftermath_panel.changed.connect(self._on_step5_aftermath_changed)
        self.aftermath_panel.pickEndTileRequested.connect(lambda: self._on_pick_end_tile_requested(self.aftermath_panel))
        self.aftermath_panel.jumpToBranchRequested.connect(self._on_jump_to_branch_aftermath)
        self.aftermath_panel.openLifeSectionRequested.connect(self.openLifeSectionRequested.emit)
        self.aftermath_panel.openLifeRuleRequested.connect(self.openLifeRuleRequested.emit)
        self.aftermath_panel.addLifeRuleRequested.connect(self.addLifeRuleRequested.emit)

        # Shared Playback + Shared Live StageCanvas
        self.playback.bind_canvas(self.canvas)
        self.playback.frameChanged.connect(self._on_playback_frame_changed)
        self.playback.cursorChanged.connect(self._on_playback_cursor_changed)
        self.playback.playingChanged.connect(self._on_playing_changed)
        self.playback.cameraViewChanged.connect(self._on_camera_view_changed)
        self.playback.choicePrompted.connect(self._on_choice_prompted)

        self.canvas.toolChanged.connect(self._on_canvas_tool_changed)
        self.canvas.cameraPanModeChanged.connect(lambda _flag: self._sync_stage_tool_banner())
        self.canvas.actorSelectedById.connect(self._on_canvas_actor_selected)
        self.canvas.actorMovedById.connect(self._on_canvas_actor_moved)
        self.canvas.actorOffsetChanged.connect(self._on_canvas_actor_offset)
        self.canvas.walkPathEdited.connect(self._on_canvas_walk_edited)
        self.canvas.cameraChanged.connect(self._on_canvas_camera_changed)
        self.canvas.propPlaced.connect(self._on_canvas_prop_placed)
        self.canvas.tileContextRequested.connect(self._on_canvas_tile_context)
        self.canvas.gestureStarted.connect(self._on_canvas_gesture_started)
        self.canvas.gestureFinished.connect(self._on_canvas_gesture_finished)
        self.canvas.mapLoaded.connect(self._on_canvas_map_loaded)

        self.script_drawer.stepLineClicked.connect(self._on_script_line_clicked)

    def _install_shortcuts(self) -> None:
        def bind(seq: str, fn) -> QShortcut:
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)
            return sc

        self._shortcuts = [
            bind("Shift+Space", self._shortcut_play_from_here),
            bind("Alt+Up", lambda: self._shortcut_step_or_face(0)),
            bind("Alt+Right", lambda: self.set_selected_actor_facing(1)),
            bind("Alt+Down", lambda: self._shortcut_step_or_face(2)),
            bind("Alt+Left", lambda: self.set_selected_actor_facing(3)),
            bind("Escape", lambda: self.canvas.set_tool("select")),
        ]
        if self.window is None:
            self._shortcuts.extend([
                bind("Ctrl+\\", self.toggle_focus_stage),
                bind("Ctrl+Z", self.undo),
                bind("Ctrl+Shift+Z", self.redo),
            ])

    def keyPressEvent(self, event) -> None:
        focused = QApplication.focusWidget()
        in_text = isinstance(focused, (QLineEdit, QPlainTextEdit, QTextEdit))
        if not in_text:
            key = event.key()
            if key == Qt.Key.Key_Space and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                if self._current_step in (3, 4):
                    self.playback.toggle_play()
                    event.accept()
                    return
            if key == Qt.Key.Key_BracketLeft and self._current_step in (3, 4):
                self.playback.step_prev()
                event.accept()
                return
            if key == Qt.Key.Key_BracketRight and self._current_step in (3, 4):
                self.playback.step_next()
                event.accept()
                return
            if key in (Qt.Key.Key_1, Qt.Key.Key_2, Qt.Key.Key_3, Qt.Key.Key_4):
                if self._current_step == 3:
                    tool_map = {
                        Qt.Key.Key_1: "select",
                        Qt.Key.Key_2: "walk",
                        Qt.Key.Key_3: "camera",
                        Qt.Key.Key_4: "prop",
                    }
                    self.canvas.set_tool(tool_map[key])
                    event.accept()
                    return
                if self._current_step == 1 and key in (Qt.Key.Key_1, Qt.Key.Key_3):
                    self.canvas.set_tool("camera" if key == Qt.Key.Key_3 else "select")
                    event.accept()
                    return
        super().keyPressEvent(event)

    def _shortcut_play_from_here(self) -> None:
        focused = QApplication.focusWidget()
        if not isinstance(focused, (QLineEdit, QPlainTextEdit, QTextEdit)) and self._current_step in (3, 4):
            self.playback.play_from_current()

    def _shortcut_step_or_face(self, facing: int) -> None:
        self.set_selected_actor_facing(facing)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.canvas and self._picking_end_tile and event.type() == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.LeftButton:
                tile = self.canvas.tile_at(event.position())
                target_panel = self._picking_end_tile_target or self.aftermath_panel
                self._picking_end_tile = False
                self._picking_end_tile_target = None
                self.canvas.unsetCursor()
                if tile is not None and target_panel is not None:
                    target_panel.end_x_spin.setValue(tile[0])
                    target_panel.end_y_spin.setValue(tile[1])
                return True
            if event.button() == Qt.MouseButton.RightButton:
                self._picking_end_tile = False
                self._picking_end_tile_target = None
                self.canvas.unsetCursor()
                return True
        return super().eventFilter(watched, event)

    # ---- Step Navigation & Shared StageCanvas Reparenting ----

    def current_step(self) -> int:
        return self._current_step

    def _mount_stage_canvas_into(self, target_slot: QVBoxLayout) -> None:
        target_parent = target_slot.parentWidget()
        if self._mounted_stage_slot is target_slot and self.canvas.parentWidget() is target_parent:
            if self.canvas.isHidden():
                self.canvas.show()
            return
        self.canvas.hide()
        if self._mounted_stage_slot is not None:
            self._mounted_stage_slot.removeWidget(self.canvas)
        if target_parent is not None:
            self.canvas.setParent(target_parent)
        target_slot.addWidget(self.canvas)
        self._mounted_stage_slot = target_slot
        self.canvas.show()

    def set_current_step(self, index: int) -> None:
        idx = max(0, min(4, int(index)))
        self._current_step = idx
        self.step_bar.set_current_step(idx)
        self.step_stack.setCurrentIndex(idx)
        self._sync_footer()

        if idx != 3:
            self._walk_auto_grid = False
            self.canvas.set_camera_pan_mode(False)
            self.action_poses_step.set_active_tool_banner("")

        ev = self.current_event()
        if ev is None:
            self._emit_context_changed()
            return

        if idx == 0:
            self.playback.pause()
            self._refresh_when_where_step(ev)
            self._emit_context_changed()
            return

        if self._deferred_artwork_load:
            self._deferred_artwork_load = False
            self._load_studio_artwork()
            self._sync_inspector_context(ev)

        if idx == 1:
            self.playback.pause()
            self._playback_paused_on_choice = False
            self._mount_stage_canvas_into(self.cast_stage_step.stage_slot)
            self.canvas.set_dialogue_overlay_visible(False)
            self.playback.set_camera_view(False)
            self.canvas.set_grid_visible(self._step2_grid_visible)
            self.canvas.set_collision_overlay_visible(self._step2_grid_visible)
            self.cast_stage_step.set_grid_visible(self._step2_grid_visible)
            tool = "camera" if self.cast_stage_step.active_mode() == "camera" else "select"
            self.canvas.set_tool(tool)
            if self._branch_stack:
                br = ev.branches.get(self._branch_stack[-1][0])
                if br is None:
                    self._branch_stack = []
                elif not (0 <= self._selected_cut < len(br.segments) and isinstance(br.segments[self._selected_cut], SceneCut)):
                    cut_seg_indices = self._branch_cut_segment_indices(br)
                    if cut_seg_indices:
                        self._selected_cut = cut_seg_indices[0]
            if not self._branch_stack:
                self._selected_cut = max(0, min(self._selected_cut, max(0, len(ev.scenes) - 1)))
            self._refresh_cast_stage_step(ev)
            if not self._branch_stack:
                self.playback.set_cursor(self._selected_cut, -1, 0, choice_path=())
            active_cut = self._active_scene_cut(ev)
            if active_cut is not None:
                self._ensure_stage_map_loaded(active_cut.map_ref)
            self.canvas.fit_to_frame(self.playback.current_frame())
            self._emit_context_changed()
            return

        if idx == 2:
            self.playback.pause()
            self._refresh_dialogue_step(ev)
            self._emit_context_changed()
            return

        if idx == 3:
            self._mount_stage_canvas_into(self.action_poses_step.stage_slot)
            self.canvas.set_tool("select")
            self.canvas.set_grid_visible(self._step4_walkable_tiles)
            self.canvas.set_collision_overlay_visible(self._step4_walkable_tiles)
            self._sync_dialogue_overlay_visibility()
            self.action_poses_step.set_layout_mode(self._layout_mode or layout_mode_for_width(self.width() or 1100))
            self._refresh_storyboard()
            self._sync_inspector_context(ev)
            self._refresh_inspector(ev)
            self._sync_action_poses_chrome(ev)
            self._sync_stage_tool_banner()
            if not self._branch_stack:
                self.playback.set_cursor(self._selected_cut, max(-1, self._selected_beat), 0)
            active_cut = self._active_scene_cut(ev)
            if active_cut is not None:
                self._ensure_stage_map_loaded(active_cut.map_ref)
            self.canvas.fit_to_frame(self.playback.current_frame())
            self._emit_context_changed()
            return

        # Step 5: Watch & finish (Cinema Mode!)
        self._mount_stage_canvas_into(self.watch_finish_step.stage_slot)
        self.canvas.set_tool("select")
        self.canvas.set_grid_visible(False)
        self.canvas.set_collision_overlay_visible(False)
        self.canvas.set_dialogue_overlay_visible(True)
        self.watch_finish_step.set_layout_mode(self._layout_mode or layout_mode_for_width(self.width() or 1100))
        self._refresh_watch_finish_step(ev)
        if self.playback.current_frame() is None or self.playback.beat_index < 0:
            self.playback.set_cursor(0, 0, 0, choice_path=())
        self._sync_watch_finish_playback(self.playback.current_frame())
        frame = self.playback.current_frame()
        if frame is not None:
            self._ensure_stage_map_loaded(frame.map_ref)
            self.canvas.fit_to_frame(frame)
        elif ev.scenes:
            self._ensure_stage_map_loaded(ev.scenes[0].map_ref)
        self._emit_context_changed()

    def _on_back_step_clicked(self) -> None:
        if self._current_step > 0:
            self.set_current_step(self._current_step - 1)

    def _on_next_step_clicked(self) -> None:
        if self._current_step < 4:
            self.set_current_step(self._current_step + 1)
            return
        ev = self.current_event()
        if ev is None:
            return
        if ev.status != "ready":
            self._on_readiness_status_toggled("ready")
        else:
            self.smapi_card.export_install_btn.click()

    def _sync_footer(self) -> None:
        idx = self._current_step
        self.back_step_btn.setVisible(idx > 0)
        self.step_hint_label.set_full_text(_STEP_HINTS[idx])
        if idx < 4:
            self.next_step_btn.setText(_STEP_NEXT_LABELS[idx])
            self.next_step_btn.setAccessibleName(_STEP_NEXT_LABELS[idx].replace("&&", "&"))
        else:
            ev = self.current_event()
            is_ready = ev is not None and ev.status == "ready"
            caption = "Export && install to Mods" if is_ready else "Include in mod"
            self.next_step_btn.setText(caption)
            self.next_step_btn.setAccessibleName(caption.replace("&&", "&"))

    def _compute_step_states(self, ev: StoryEvent | None, rd: EventReadiness | None) -> dict[int, str]:
        if ev is None:
            return {0: "todo", 1: "todo", 2: "todo", 3: "todo", 4: "todo"}

        issues = rd.issues if rd is not None else ()
        step_warns: set[int] = set()
        for iss in issues:
            f = (iss.field or "").lower()
            fk = iss.fix_action.kind if iss.fix_action is not None else ""
            if fk in ("edit_trigger", "disable_npc_present", "set_weather", "build_cutscene_map", "create_cutscene_map") or f.startswith("trigger"):
                step_warns.add(0)
            elif fk in ("convert_ambient_to_glow", "switch_to_glow") or "ambient_mood" in f or ".actors" in f:
                step_warns.add(1)
            elif fk == "fix_dialogue" or "dialogue" in (iss.code or "").lower():
                step_warns.add(2)
            elif fk in ("move_aftermath_to_branches",) or "aftermath" in f or "end_behavior" in f:
                step_warns.add(4)
            elif iss.level == "error":
                step_warns.add(3)

        all_beats: list[Beat] = []
        for sc in ev.scenes:
            all_beats.extend(sc.beats)
        for br in ev.branches.values():
            for seg in br.segments:
                if isinstance(seg, SceneCut):
                    all_beats.extend(seg.beats)
                else:
                    all_beats.append(seg)

        has_where = bool(ev.trigger_location and ev.scenes)
        has_cast = any(bool(sc.actors) for sc in ev.scenes)
        has_dialogue = any(
            (isinstance(b.anchor, DialogueAnchor) and bool(b.anchor.text.strip() or b.anchor.split_texts))
            or isinstance(b.anchor, ChoiceAnchor)
            or any(isinstance(c, ActorFx) and c.effect == "text_above_head" and bool(c.text.strip()) for c in b.cues)
            for b in all_beats
        )
        has_actions = any(
            bool(b.cues) or isinstance(b.anchor, (WalkAction, PauseAnchor, WaitMotionAnchor, FadeAnchor, RawCommand))
            for b in all_beats
        )
        is_ready_clean = ev.status == "ready" and (rd is None or rd.level != "blocked")
        is_blocked = rd is not None and rd.level == "blocked"

        return {
            0: "warning" if 0 in step_warns else ("done" if has_where else "todo"),
            1: "warning" if 1 in step_warns else ("done" if has_cast else "todo"),
            2: "warning" if 2 in step_warns else ("done" if has_dialogue else "todo"),
            3: "warning" if 3 in step_warns else ("done" if has_actions else "todo"),
            4: "warning" if (4 in step_warns or is_blocked) else ("done" if is_ready_clean else "todo"),
        }

    # ---- Responsive Layout & Focus Stage ----

    @property
    def layout_mode(self) -> str:
        return self._layout_mode

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.update_responsive_layout(event.size().width())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.ensure_map_loaded()

    def ensure_map_loaded(self) -> bool:
        """Flush any deferred live stage artwork and map decode."""
        loaded_any = False
        had_deferred_map = self._deferred_map_ref is not None
        if self._deferred_artwork_load:
            self._deferred_artwork_load = False
            self._load_studio_artwork()
            ev = self.current_event()
            if ev is not None:
                self._sync_inspector_context(ev)
                if self._current_step == 1:
                    self._refresh_cast_stage_step(ev)
                elif self._current_step == 2:
                    self._refresh_dialogue_step(ev)
            loaded_any = True
        map_ref = self._deferred_map_ref
        if map_ref is not None:
            self._deferred_map_ref = None
            self._ensure_stage_map_loaded(map_ref)
            loaded_any = True
        if had_deferred_map and self._current_step == 0:
            ev = self.current_event()
            if ev is not None:
                self._refresh_when_where_step(ev)
        return loaded_any

    def open_script_inspector(self) -> None:
        """Open the detached Stardew Script & Content Patcher Patches dialog."""
        ev = self.current_event()
        if ev is not None:
            self._script_dialog.update_event(ev, self._assets, character=self._character, world=self._world)
        self._script_dialog.show()
        self._script_dialog.raise_()
        self._script_dialog.activateWindow()

    def update_responsive_layout(self, width: int) -> None:
        target = layout_mode_for_width(width)
        self.top_bar.set_compact_labels(target != "wide")
        if target != self._layout_mode:
            self._layout_mode = target
            self.action_poses_step.set_layout_mode(target)
            self.watch_finish_step.set_layout_mode(target)

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), 620), min(hint.height(), 520))

    def sync_focus_stage_state(self, focused: bool) -> None:
        self._focus_stage_active = bool(focused)
        with QSignalBlocker(self.focus_stage_btn):
            self.focus_stage_btn.setChecked(self._focus_stage_active)

    def toggle_focus_stage(self) -> None:
        self._focus_stage_active = not self._focus_stage_active
        with QSignalBlocker(self.focus_stage_btn):
            self.focus_stage_btn.setChecked(self._focus_stage_active)
        if self.window is not None and hasattr(self.window, "set_sidebar_visible"):
            self.window.set_sidebar_visible(not self._focus_stage_active)
        self.focusStageToggled.emit(self._focus_stage_active)

    # ---- Project Lifecycle & Public API ----

    def set_project(
        self,
        document: dict[str, Any],
        *,
        project_file: Path | str | None = None,
        game_root: Path | str | None = None,
        from_history: bool = False,
        defer_map: bool = False,
    ) -> None:
        """Load a full Meetcute project document (auto-migrating v1 events -> v2 live!)."""
        if from_history:
            self.refresh_from_external_edit(
                document,
                project_file=project_file,
                game_root=game_root,
            )
            return

        prev_project_file = self._project_file
        self._loading = True
        self._deferred_map_ref = None
        self._deferred_artwork_load = False
        try:
            self._document_ref = document if isinstance(document, dict) else {}
            self._project_file = Path(project_file) if project_file else None
            if game_root is not None:
                self._game_root = Path(game_root)
            char = document.get("character", {}) if isinstance(document, dict) else {}
            world = document.get("world", {}) if isinstance(document, dict) else {}
            self._character = deepcopy(char) if isinstance(char, dict) else {}
            self._world = deepcopy(world) if isinstance(world, dict) else {}
            self._legacy_relationships = deepcopy(self._character.get("relationships", []))
            self._legacy_storyline = deepcopy(self._character.get("storyline", {}))

            raw_assets = document.get("event_assets") if isinstance(document, dict) else None
            self._assets = parse_event_assets(raw_assets) if raw_assets else EventAssetPack()
            if prev_project_file is None and self._project_file is not None and self._pending_asset_bytes:
                if self._pending_assets_match_pack(self._assets):
                    if self.flush_pending_assets() > 0 and isinstance(document, dict):
                        document["event_assets"] = self.dump_event_assets()
                else:
                    self._pending_asset_bytes.clear()
                    self._pending_asset_targets.clear()
            elif prev_project_file is not None and self._project_file != prev_project_file:
                self._pending_asset_bytes.clear()
                self._pending_asset_targets.clear()

            raw_events = self._character.get("events", [])
            migrated: list[StoryEvent] = []
            for raw in raw_events if isinstance(raw_events, list) else []:
                if isinstance(raw, StoryEvent):
                    migrated.append(raw)
                elif isinstance(raw, dict):
                    if is_v2_event(raw):
                        migrated.append(parse_event(raw, world=self._world, character=self._character))
                    else:
                        migrated.append(migrate_v1_event_to_v2(raw, world=self._world, character=self._character))
            self._events = migrated

            self._last_parts = {}
            self._branch_stack = []
            self._aftermath_branch_id = None
            self._current_step = 0
            self._undo_stack.clear()
            self._redo_stack.clear()
            if self._events:
                first = self._events[0]
                self._selected_event_id = first.id
                self._selected_hearts = first.hearts if is_standard_milestone_event(first) else 2
                self._selected_cut = 0
                self._selected_beat = 0 if (first.scenes and first.scenes[0].beats) else -1
                self._selection_kind = "step" if self._selected_beat >= 0 else "scene"
                self._selected_cue = None
            else:
                self._selected_event_id = ""
                self._selected_hearts = 2
            self._loaded_map_key = None
        finally:
            self._loading = False

        if not self._is_romanceable() and self._selected_hearts in (10, 14) and not self._milestone_events(self._selected_hearts):
            self._selected_hearts = 2
        if defer_map:
            self._deferred_artwork_load = True
            self._loaded_artwork_sig = None
            self._recompute_all_readiness()
            self._defer_map_sync = True
            try:
                self._sync_ui_full(reset_playback=True, reload_map=False)
            finally:
                self._defer_map_sync = False
            active_ev = self.current_event()
            if active_ev is not None:
                active_cut = self._resolve_scene_at(active_ev, self._selected_cut) or (
                    active_ev.scenes[0] if active_ev.scenes else None
                )
                self._deferred_map_ref = active_cut.map_ref if active_cut is not None else None
        else:
            self._load_studio_artwork()
            self._recompute_all_readiness()
            self._sync_ui_full(reset_playback=True)

    def load(self, character: dict[str, Any], *, from_history: bool | None = None) -> None:
        """Backward-compatible RomancePage.load(character) entry point for MainWindow."""
        restoring = bool(from_history) if from_history is not None else bool(
            getattr(getattr(self.window, "project_history", None), "_restoring", False)
        )
        doc = deepcopy(getattr(self.window, "document", {})) if self.window is not None else {}
        doc["character"] = deepcopy(character)
        pfile = getattr(self.window, "project_file", None) if self.window is not None else self._project_file
        self.set_project(doc, project_file=pfile, game_root=self._game_root, from_history=restoring)

    def dump(self) -> dict[str, Any]:
        """Return serialized v2 character story fields matching RomancePage.dump()."""
        return {
            "events": [serialize_event(ev) for ev in self._events],
            "relationships": deepcopy(self._legacy_relationships),
            "storyline": deepcopy(self._legacy_storyline),
        }

    def dump_event_assets(self) -> dict[str, Any]:
        """Return serialized EventAssetPack dict for document['event_assets']."""
        return serialize_event_assets(self._assets)

    def save_into_project(self, document: dict[str, Any]) -> dict[str, Any]:
        """Write serialized v2 events + event_assets back into a project document."""
        if self._project_file is not None and self._pending_asset_bytes:
            self.flush_pending_assets(document=document)
        if not isinstance(document.get("character"), dict):
            document["character"] = {}
        document["character"].update(self.dump())
        document["event_assets"] = self.dump_event_assets()
        return document

    def set_game_root(self, game_root: Path | str | None) -> None:
        self._game_root = Path(game_root) if game_root else None
        self._loaded_map_key = None
        self.refresh_context(refresh_scene=True)

    def refresh_context(self, *, refresh_scene: bool = True) -> None:
        if self.window is not None and hasattr(self.window, "document"):
            self._world = deepcopy(self.window.document.get("world", {}))
            if hasattr(self.window, "identity"):
                self._character.update(self.window.identity.dump())
            if hasattr(self.window, "life"):
                self._character["life"] = self.window.life.dump()
        self._deferred_artwork_load = False
        self._deferred_map_ref = None
        self._load_studio_artwork()
        self._recompute_all_readiness()
        self._sync_ui_full(reset_playback=False, reload_map=refresh_scene)
        self.sync_workspace_presentation()

    def sync_workspace_presentation(self) -> None:
        window = self.window
        if window is not None and hasattr(window, "section_pages") and window.stack.currentWidget() is window.section_pages.get("story"):
            if hasattr(window, "page_header"):
                window.page_header.hide()
            window.title_label.hide()
            window.subtitle.hide()

    def dispose(self) -> None:
        self.playback.pause()
        if hasattr(self, "canvas") and hasattr(self.canvas, "_map_relay"):
            self.canvas._map_relay.cancelled = True
        self.inspector.dispose()

    def current_event(self) -> StoryEvent | None:
        return self._event_by_id(self._selected_event_id)

    @property
    def selected_hearts(self) -> int | None:
        return self._selected_hearts

    def events(self) -> list[StoryEvent]:
        return list(self._events)

    def event_assets(self) -> EventAssetPack:
        return self._assets

    def set_artwork_enabled(self, enabled: bool) -> None:
        self._artwork_enabled = bool(enabled)
        self.cast_stage_step.set_artwork_enabled(self._artwork_enabled)
        if self._active_art_library is not None:
            self._active_art_library.set_assets(self._assets, artwork_enabled=self._artwork_enabled)

    def _summarize_beat_for_context(self, beat: Beat) -> str:
        anc = beat.anchor
        cue_note = f" ({len(beat.cues)} cue{'' if len(beat.cues) == 1 else 's'})" if beat.cues else ""
        if isinstance(anc, DialogueAnchor):
            snippet = clean_story_snippet(anc.text, farmer_name="Farmer", max_len=56)
            return f'{anc.actor}: "{snippet}"{cue_note}' if snippet else f"{anc.actor}: (empty line){cue_note}"
        if isinstance(anc, ChoiceAnchor):
            prompt = clean_story_snippet(anc.prompt, farmer_name="Farmer", max_len=48)
            return f'choice ({anc.mode}): "{prompt}"{cue_note}' if prompt else f"choice ({anc.mode}){cue_note}"
        if isinstance(anc, WalkAction):
            if anc.waypoints:
                last = anc.waypoints[-1]
                return f"walk: {anc.actor} -> ({last.x},{last.y}){cue_note}"
            return f"walk: {anc.actor}{cue_note}"
        if isinstance(anc, PauseAnchor):
            return f"pause {anc.duration_ms}ms{cue_note}"
        if isinstance(anc, FadeAnchor):
            return f"fade {anc.direction}{cue_note}"
        if isinstance(anc, WaitMotionAnchor):
            return f"wait motion ({anc.mode}){cue_note}"
        if isinstance(anc, RawCommand):
            first = anc.commands[0][:40] if anc.commands else ""
            return f"raw: {first}{cue_note}"
        if beat.cues:
            actor_names = {aid: lbl for lbl, aid in self._all_actor_options()}
            return f"{summarize_cue(beat.cues[0], self._assets, actor_names)}{cue_note}"
        return beat.label or "empty moment"

    def workspace_context(self) -> WorkspaceContext:
        """Build the live immutable WorkspaceContext snapshot for the AI Designer."""
        ev = self.current_event()
        game_connected = bool(self._game_root is not None and self._game_root.exists())
        placeholders = tuple(
            (kind, item.id, getattr(item, "name", "") or getattr(item, "slug", "") or item.id)
            for kind, item in self._assets.placeholders()[:5]
        )
        if ev is None:
            return WorkspaceContext(
                section="story",
                view_mode="gallery",
                milestone_hearts=self._selected_hearts,
                selected_asset_kind=self._selected_asset_kind,
                selected_asset_id=self._selected_asset_id,
                placeholders=placeholders,
                game_connected=game_connected,
            )

        step_num = max(1, min(5, self._current_step + 1))
        step_label = STEP_LABELS.get(step_num, "")
        watch_tab: Any = self.watch_finish_step.active_tab() if step_num == 5 else None
        if watch_tab not in ("ending", "test"):
            watch_tab = None

        cut = self._resolve_scene_at(ev, self._selected_cut)
        cut_idx: int | None = None
        if cut is not None and self._selected_cut >= 0:
            if self._branch_stack:
                br = ev.branches.get(self._branch_stack[-1][0])
                seg_cuts = self._branch_cut_segment_indices(br) if br is not None else []
                cut_idx = seg_cuts.index(self._selected_cut) if self._selected_cut in seg_cuts else 0
            else:
                cut_idx = self._selected_cut
        cut_id = cut.id if cut is not None else None
        cut_label = self._scene_label_for_cut(cut_idx or 0, cut) if cut is not None else ""
        cut_map_id = f"{cut.map_ref.kind}:{cut.map_ref.target_id}" if cut is not None else ""

        beat = self._current_step_obj(ev)
        beat_id = beat.id if beat is not None else None
        beat_idx = self._selected_beat if beat is not None and self._selected_beat >= 0 else None
        beat_summary = self._summarize_beat_for_context(beat) if beat is not None else ""

        cue_id: str | None = None
        cue_summary = ""
        if beat is not None and self._selected_cue is not None:
            cue = None
            if (
                isinstance(beat.anchor, ChoiceAnchor)
                and beat.anchor.mode == "quick_reply"
                and not beat.cues
            ):
                opt_i = getattr(self.inspector, "_active_quick_opt_idx", 0)
                sub_i = getattr(self.inspector, "_active_quick_sub_idx", 0)
                if 0 <= opt_i < len(beat.anchor.quick_options):
                    sbeats = beat.anchor.quick_options[opt_i].beats
                    if 0 <= sub_i < len(sbeats) and 0 <= self._selected_cue < len(sbeats[sub_i].cues):
                        cue = sbeats[sub_i].cues[self._selected_cue]
            elif 0 <= self._selected_cue < len(beat.cues):
                cue = beat.cues[self._selected_cue]
            if cue is not None:
                cue_id = getattr(cue, "id", None)
                actor_names = {aid: lbl for lbl, aid in self._all_actor_options()}
                cue_summary = summarize_cue(cue, self._assets, actor_names)

        actor_id = self._selected_actor_id or None
        actor_tile: tuple[int, int] | None = None
        if actor_id and cut is not None and any(a.actor_id == actor_id and not a.offstage for a in cut.actors):
            actor_tile = self._actor_current_tile(actor_id)

        rd = self._readiness_map.get(ev.id)
        readiness_level = rd.level if rd is not None else ""
        readiness_count = len(rd.issues) if rd is not None else 0
        top_issues = tuple(iss.message for iss in rd.issues[:3]) if rd is not None else ()

        return WorkspaceContext(
            section="story",
            view_mode="studio",
            milestone_hearts=ev.hearts if ev.hearts is not None else self._selected_hearts,
            event_id=ev.id,
            event_title=ev.name,
            event_status=ev.status,
            current_step=step_num,
            current_step_label=step_label,
            watch_tab=watch_tab,
            cut_index=cut_idx,
            cut_id=cut_id,
            cut_label=cut_label,
            cut_map_id=cut_map_id,
            branch_path=tuple(self._branch_stack),
            selected_beat_id=beat_id,
            selected_beat_index=beat_idx,
            selected_beat_summary=beat_summary,
            selected_cue_id=cue_id,
            selected_cue_summary=cue_summary,
            selected_actor_id=actor_id,
            selected_actor_tile=actor_tile,
            selected_asset_kind=self._selected_asset_kind,
            selected_asset_id=self._selected_asset_id,
            readiness_level=readiness_level,
            readiness_count=readiness_count,
            top_issues=top_issues,
            placeholders=placeholders,
            game_connected=game_connected,
        )

    def _emit_context_changed(self) -> None:
        if self._loading:
            return
        ctx = self.workspace_context()
        if ctx != self._last_emitted_context:
            self._last_emitted_context = ctx
            self.contextChanged.emit()

    def refresh_from_external_edit(
        self,
        document: dict[str, Any],
        *,
        project_file: Path | str | None = None,
        game_root: Path | str | None = None,
        receipt: dict[str, Any] | None = None,
    ) -> None:
        """Apply an external AI/project edit in-place with zero zoom snap, map reload, or step yank."""
        prev_project_file = self._project_file
        prev_step = self._current_step
        prev_watch_tab = self.watch_finish_step.active_tab()
        prev_event_id = self._selected_event_id
        prev_cut_idx = self._selected_cut
        prev_beat_idx = self._selected_beat
        prev_branch_stack = list(self._branch_stack)
        prev_aftermath_branch = self._aftermath_branch_id
        prev_selection_kind = self._selection_kind
        prev_actor_id = self._selected_actor_id
        prev_map_key = self._loaded_map_key

        prev_ev = self.current_event()
        prev_beat = self._current_step_obj(prev_ev) if prev_ev is not None else None
        prev_beat_id = prev_beat.id if prev_beat is not None else None
        prev_cue_id: str | None = None
        if prev_beat is not None and self._selected_cue is not None and 0 <= self._selected_cue < len(prev_beat.cues):
            prev_cue_id = getattr(prev_beat.cues[self._selected_cue], "id", None)

        self._loading = True
        try:
            self._document_ref = document if isinstance(document, dict) else {}
            if project_file is not None:
                self._project_file = Path(project_file)
            if game_root is not None:
                self._game_root = Path(game_root)

            char = document.get("character", {}) if isinstance(document, dict) else {}
            world = document.get("world", {}) if isinstance(document, dict) else {}
            self._character = deepcopy(char) if isinstance(char, dict) else {}
            self._world = deepcopy(world) if isinstance(world, dict) else {}
            self._legacy_relationships = deepcopy(self._character.get("relationships", []))
            self._legacy_storyline = deepcopy(self._character.get("storyline", {}))

            raw_assets = document.get("event_assets") if isinstance(document, dict) else None
            self._assets = parse_event_assets(raw_assets) if raw_assets else EventAssetPack()
            if prev_project_file is None and self._project_file is not None and self._pending_asset_bytes:
                if self.flush_pending_assets() > 0 and isinstance(document, dict):
                    document["event_assets"] = self.dump_event_assets()
            elif prev_project_file is not None and self._project_file is not None and self._project_file != prev_project_file:
                self._pending_asset_bytes.clear()
                self._pending_asset_targets.clear()

            raw_events = self._character.get("events", [])
            migrated: list[StoryEvent] = []
            for raw in raw_events if isinstance(raw_events, list) else []:
                if isinstance(raw, StoryEvent):
                    migrated.append(raw)
                elif isinstance(raw, dict):
                    if is_v2_event(raw):
                        migrated.append(parse_event(raw, world=self._world, character=self._character))
                    else:
                        migrated.append(migrate_v1_event_to_v2(raw, world=self._world, character=self._character))
            self._events = migrated

            # Preserve active event if still present; otherwise fall back to receipt event or current milestone
            receipt_ev_id = ""
            if isinstance(receipt, dict):
                receipt_ev_id = str(receipt.get("event_id") or "")
                if not receipt_ev_id and isinstance(receipt.get("anchor"), str):
                    parsed_r = parse_story_anchor(receipt["anchor"])
                    if parsed_r is not None and parsed_r.event_id:
                        receipt_ev_id = parsed_r.event_id

            if prev_event_id and self._event_by_id(prev_event_id) is not None:
                self._selected_event_id = prev_event_id
            elif receipt_ev_id and self._event_by_id(receipt_ev_id) is not None:
                self._selected_event_id = receipt_ev_id
            elif self._selected_hearts in ROMANCE_HEARTS and self._milestone_events(self._selected_hearts):
                self._selected_event_id = self._milestone_events(self._selected_hearts)[0].id
            elif self._selected_hearts not in ROMANCE_HEARTS and self._events:
                self._selected_event_id = self._events[0].id
            else:
                self._selected_event_id = ""

            active_ev = self.current_event()
            self._current_step = prev_step
            self._selected_actor_id = prev_actor_id
            self._selection_kind = prev_selection_kind

            if active_ev is not None:
                self._branch_stack = [item for item in prev_branch_stack if item[0] in active_ev.branches]
                self._aftermath_branch_id = prev_aftermath_branch if prev_aftermath_branch in active_ev.branches else None
                if self._branch_stack:
                    br = active_ev.branches.get(self._branch_stack[-1][0])
                    if br is not None and 0 <= prev_cut_idx < len(br.segments) and isinstance(br.segments[prev_cut_idx], SceneCut):
                        self._selected_cut = prev_cut_idx
                    else:
                        self._selected_cut = -1
                else:
                    self._selected_cut = max(0, min(prev_cut_idx, max(0, len(active_ev.scenes) - 1)))

                restored_loc = self._locate_beat(active_ev, prev_beat_id) if prev_beat_id else None
                if restored_loc is not None:
                    self._selected_cut, self._selected_beat, self._branch_stack = restored_loc
                elif self._branch_stack:
                    br = active_ev.branches.get(self._branch_stack[-1][0])
                    if br is not None and 0 <= self._selected_cut < len(br.segments) and isinstance(br.segments[self._selected_cut], SceneCut):
                        cut_beats = br.segments[self._selected_cut].beats
                        self._selected_beat = min(prev_beat_idx, len(cut_beats) - 1) if cut_beats else -1
                    else:
                        seg_n = len(br.segments) if br is not None else 0
                        self._selected_beat = min(prev_beat_idx, seg_n - 1) if seg_n else -1
                elif active_ev.scenes:
                    beat_n = len(active_ev.scenes[self._selected_cut].beats)
                    self._selected_beat = min(prev_beat_idx, beat_n - 1) if beat_n else -1
                else:
                    self._selected_beat = -1

                restored_beat = self._current_step_obj(active_ev)
                if restored_beat is not None and prev_cue_id:
                    cue_match = next(
                        (i for i, c in enumerate(restored_beat.cues) if getattr(c, "id", None) == prev_cue_id),
                        None,
                    )
                    self._selected_cue = cue_match
                else:
                    self._selected_cue = None
            else:
                self._branch_stack = []
                self._aftermath_branch_id = None
                self._selected_cut = 0
                self._selected_beat = -1
                self._selected_cue = None
        finally:
            self._loading = False

        if not self._is_romanceable() and self._selected_hearts in (10, 14) and not self._milestone_events(self._selected_hearts):
            self._selected_hearts = 2

        keep_deferred = not self.isVisible() and (
            self._deferred_artwork_load or self._deferred_map_ref is not None
        )
        clear_stage_sim_cache()
        if keep_deferred:
            self._deferred_artwork_load = True
            self._loaded_artwork_sig = None
        else:
            new_art_sig = self._artwork_signature()
            if new_art_sig != self._loaded_artwork_sig:
                self._load_studio_artwork()
        self._recompute_all_readiness()

        active_ev = self.current_event()
        self._sync_ribbon_and_header()
        self._sync_footer()

        if active_ev is None:
            self.step_bar.setVisible(False)
            self.main_stack.setCurrentWidget(self.empty_gallery)
            self.playback.set_event(None)
            self._emit_context_changed()
            return

        self.step_bar.setVisible(True)
        self.main_stack.setCurrentWidget(self.workspace_stack)

        # Warm gold pulse highlight from receipt without yanking the user's active step
        receipt_beat_id = ""
        if isinstance(receipt, dict):
            receipt_beat_id = str(receipt.get("beat_id") or "")
            if not receipt_beat_id and isinstance(receipt.get("anchor"), str):
                parsed_r = parse_story_anchor(receipt["anchor"])
                if parsed_r is not None and parsed_r.beat_id:
                    receipt_beat_id = parsed_r.beat_id
        if receipt_beat_id:
            self.dialogue_step.set_highlighted_beat(receipt_beat_id)
            self.storyboard.set_highlighted_beat(receipt_beat_id)

        self._sync_inspector_context(active_ev)
        self._refresh_storyboard()
        self._refresh_inspector(active_ev)
        self._sync_action_poses_chrome(active_ev)

        self._defer_map_sync = keep_deferred
        try:
            self.playback.set_event(
                active_ev,
                self._assets,
                npc_name=self._npc_display_name(),
                reset_cursor=False,
            )
            if self._current_step == 0:
                self._refresh_when_where_step(active_ev)
            elif self._current_step == 1:
                self._refresh_cast_stage_step(active_ev)
                if not self._branch_stack:
                    self.playback.set_cursor(self._selected_cut, -1, 0, choice_path=())
            elif self._current_step == 2:
                self._refresh_dialogue_step(active_ev)
            elif self._current_step == 3:
                if not self._branch_stack:
                    self.playback.set_cursor(self._selected_cut, max(-1, self._selected_beat), 0)
            elif self._current_step == 4:
                self._refresh_watch_finish_step(active_ev)
                self.watch_finish_step.set_active_tab(prev_watch_tab, emit=False)
        finally:
            self._defer_map_sync = False

        active_cut = self._active_scene_cut(active_ev)
        if active_cut is not None:
            if keep_deferred:
                self._deferred_map_ref = active_cut.map_ref
            else:
                new_key = self._map_cache_key(active_cut.map_ref, active_ev)
                if new_key != prev_map_key:
                    self._ensure_stage_map_loaded(active_cut.map_ref)
        elif keep_deferred:
            self._deferred_map_ref = None

        self.script_drawer.update_event(active_ev, self._assets, character=self._character, world=self._world)
        self._emit_context_changed()

    def _select_dialogue_quick_option(self, beat: Beat | None, quick_option_id: str) -> int | None:
        if beat is None or not isinstance(beat.anchor, ChoiceAnchor) or not quick_option_id:
            return None
        for idx, opt in enumerate(beat.anchor.quick_options):
            if opt.id == quick_option_id:
                return idx
        return None

    def _locate_beat_including_sub(
        self,
        ev: StoryEvent,
        beat_id: str,
        *,
        branch_id: str | None = None,
    ) -> tuple[int, int, list[tuple[str, str]]] | None:
        if branch_id and branch_id in ev.branches:
            br = ev.branches[branch_id]
            for s_idx, seg in enumerate(br.segments):
                if isinstance(seg, Beat) and seg.id == beat_id:
                    return (-1, s_idx, [(branch_id, br.name or branch_id)])
                if isinstance(seg, SceneCut):
                    for b_idx, b in enumerate(seg.beats):
                        if b.id == beat_id:
                            return (s_idx, b_idx, [(branch_id, br.name or branch_id)])
        return self._locate_beat(ev, beat_id)

    def focus_receipt(self, anchor: str) -> bool:
        """Jump to any canonical or legacy ``story:...`` receipt anchor."""
        target = parse_story_anchor((anchor or "").strip())
        if target is None:
            return False
        self.ensure_map_loaded()

        if target.kind == "milestone":
            if target.hearts is not None and target.hearts in ROMANCE_HEARTS:
                self.select_heart(target.hearts)
                return True
            return False

        if target.kind in ("asset", "asset_fix", "asset_gen"):
            if target.event_id and self._selected_event_id != target.event_id and self._event_by_id(target.event_id):
                self.open_event(target.event_id)
            ak = target.asset_kind or "clip"
            aid = target.asset_id or ""
            self._selected_asset_kind = ak
            self._selected_asset_id = aid or None
            self._emit_context_changed()

            if target.kind == "asset":
                tab_kind = "outfit" if ak == "outfit_portrait" else ak
                self.open_art_library(initial_tab=tab_kind, selected_asset_id=aid or None)
                return True

            if target.kind == "asset_gen":
                if self._artwork_enabled and ak in ("outfit", "outfit_portrait", "prop", "temp_actor"):
                    self._request_event_artwork_generation(ak, aid)
                    return True
                # Graceful fallback to manual Paint / Build when no image model is configured
                return self._open_asset_fix_surface(ak, aid)

            return self._open_asset_fix_surface(ak, aid)

        # Event target (canonical or legacy)
        target_ev: StoryEvent | None = None
        if target.event_id:
            target_ev = self._event_by_id(target.event_id)
        if target_ev is None and target.hearts is not None:
            bucket = self._milestone_events(target.hearts)
            target_ev = bucket[0] if bucket else None
            if target_ev is None:
                self.select_heart(target.hearts)
                return True
        if target_ev is None:
            return False

        if self._selected_event_id != target_ev.id:
            self.open_event(target_ev.id)

        self._branch_stack = []
        self._aftermath_branch_id = None
        self._selected_cue = None

        if target.branch_id and target.branch_id in target_ev.branches:
            br = target_ev.branches[target.branch_id]
            self._branch_stack = [(target.branch_id, br.name or target.branch_id)]
            if target.cut_index is not None:
                cut_seg_indices = self._branch_cut_segment_indices(br)
                if cut_seg_indices:
                    clamped_rel = max(0, min(target.cut_index, len(cut_seg_indices) - 1))
                    self._selected_cut = cut_seg_indices[clamped_rel]
                    if not target.beat_id:
                        cut_seg = br.segments[self._selected_cut]
                        assert isinstance(cut_seg, SceneCut)
                        self._selected_beat = 0 if cut_seg.beats else -1
                        self._selection_kind = "step" if self._selected_beat >= 0 else "scene"
                else:
                    self._selected_cut = -1
                    if not target.beat_id:
                        self._selected_beat = 0 if br.segments else -1
                        self._selection_kind = "step" if self._selected_beat >= 0 else "scene"
        elif target.cut_index is not None and target_ev.scenes:
            self._selected_cut = max(0, min(target.cut_index, len(target_ev.scenes) - 1))
            if not target.beat_id:
                cut_beats = target_ev.scenes[self._selected_cut].beats
                self._selected_beat = 0 if cut_beats else -1
                self._selection_kind = "step" if self._selected_beat >= 0 else "scene"

        located_beat = False
        if target.beat_id:
            loc = self._locate_beat_including_sub(target_ev, target.beat_id, branch_id=target.branch_id)
            if loc is not None:
                c_idx, b_idx, b_stack = loc
                self._branch_stack = b_stack
                self._selection_kind = "step"
                self._selected_cut = c_idx
                self._selected_beat = b_idx
                located_beat = True

        beat_obj = self._current_step_obj(target_ev)
        quick_opt_idx: int | None = None
        quick_sub_idx: int | None = None
        sub_beat_obj: Beat | None = None
        if beat_obj is not None and isinstance(beat_obj.anchor, ChoiceAnchor) and target.quick_option_id:
            quick_opt_idx = self._select_dialogue_quick_option(beat_obj, target.quick_option_id)
            if quick_opt_idx is not None:
                opt_obj = beat_obj.anchor.quick_options[quick_opt_idx]
                if target.sub_beat_id:
                    for s_i, sb in enumerate(opt_obj.beats):
                        if sb.id == target.sub_beat_id:
                            quick_sub_idx = s_i
                            sub_beat_obj = sb
                            break
                elif opt_obj.beats:
                    quick_sub_idx = 0
                    sub_beat_obj = opt_obj.beats[0]

        if target.cue_id and beat_obj is not None:
            cue_idx = None
            if sub_beat_obj is not None:
                cue_idx = next(
                    (i for i, c in enumerate(sub_beat_obj.cues) if getattr(c, "id", None) == target.cue_id),
                    None,
                )
            if cue_idx is None:
                cue_idx = next(
                    (i for i, c in enumerate(beat_obj.cues) if getattr(c, "id", None) == target.cue_id),
                    None,
                )
            self._selected_cue = cue_idx

        if target.beat_id:
            self.dialogue_step.set_highlighted_beat(target.beat_id)
            self.storyboard.set_highlighted_beat(target.beat_id)
        else:
            self.dialogue_step.set_highlighted_beat(None)
            self.storyboard.set_highlighted_beat("")

        if target.step is not None:
            target_step_0 = max(0, min(4, target.step - 1))
        elif located_beat:
            target_step_0 = 2 if _is_dialogue_or_choice_beat(beat_obj) else 3
        else:
            target_step_0 = 0

        if target_step_0 == 4 and target.branch_id and target.branch_id in target_ev.branches:
            self._aftermath_branch_id = target.branch_id

        self._current_step = target_step_0
        self._sync_ui_full(reset_playback=False)

        if target_step_0 == 2 and located_beat:
            self.dialogue_step.select_item(max(0, self._selected_cut), self._selected_beat, tuple(self._branch_stack))
            if quick_opt_idx is not None and 0 <= quick_opt_idx < self.dialogue_step.quick_opt_list.count():
                self.dialogue_step.quick_opt_list.setCurrentRow(quick_opt_idx)
        elif target_step_0 == 3:
            if quick_opt_idx is not None and beat_obj is not None:
                prev_syncing = self._syncing
                self._syncing = True
                try:
                    self.inspector.inspect_step(beat_obj, quick_option_index=quick_opt_idx)
                    if quick_sub_idx is not None:
                        if hasattr(self.inspector, "select_quick_reply_sub_beat"):
                            self.inspector.select_quick_reply_sub_beat(quick_opt_idx, quick_sub_idx)
                        elif hasattr(self.inspector, "_active_quick_sub_idx"):
                            self.inspector._active_quick_sub_idx = quick_sub_idx
                            if hasattr(self.inspector, "quick_sub_list") and 0 <= quick_sub_idx < self.inspector.quick_sub_list.count():
                                self.inspector.quick_sub_list.setCurrentRow(quick_sub_idx)
                finally:
                    self._syncing = prev_syncing
            if target.beat_id:
                self.storyboard.scroll_to_beat(target.beat_id)
        elif target_step_0 == 4 and target.watch_tab in ("ending", "test"):
            self.watch_finish_step.set_active_tab(target.watch_tab, emit=False)

        if located_beat and not self._branch_stack and self._selected_cut >= 0:
            self.playback.set_cursor(self._selected_cut, self._selected_beat, 0)

        self._emit_context_changed()
        return True

    def _open_asset_fix_surface(self, asset_kind: str, asset_id: str) -> bool:
        """Route 1-click asset-fix receipt directly to its dedicated studio with AI Art Brief."""
        ak = (asset_kind or "").strip().lower()
        if ak == "clip":
            clip = self._assets.get_clip(asset_id)
            brief = clip.placeholder_description if clip is not None else ""
            self.open_animation_studio(
                actor_id=clip.target_actor if clip is not None else "$npc",
                clip_id=asset_id or None,
                art_brief=brief,
            )
            return True
        if ak in ("outfit", "outfit_portrait"):
            outfit = self._assets.get_outfit(asset_id)
            self._open_paint_outfit_dialog(
                outfit.actor_id if outfit is not None else "$npc",
                existing_outfit=outfit,
                art_brief=outfit.placeholder_description if outfit is not None else "",
            )
            return True
        return self._fix_placeholder_asset(ak, asset_id)

    def open_issue(self, field: str) -> None:
        """Jump cleanly to a validation field like 'events.0.scenes.0.beats.2' on the right step."""
        parts = (field or "").split(".")
        if parts and parts[0] in ("relationships", "storyline"):
            if self.window is not None and hasattr(self.window, "statusBar"):
                self.window.statusBar().showMessage(
                    "Saved chapter and relationship notes remain preserved in your project.",
                    8000,
                )
            return
        if len(parts) < 2 or parts[0] != "events" or not parts[1].isdigit():
            return
        idx = int(parts[1])
        if not (0 <= idx < len(self._events)):
            return
        ev = self._events[idx]
        self.open_event(ev.id)
        rest = parts[2:]
        if "beats" in rest:
            b_pos = rest.index("beats")
            b_idx = int(rest[b_pos + 1]) if b_pos + 1 < len(rest) and rest[b_pos + 1].isdigit() else 0
            c_idx = 0
            if "scenes" in rest:
                s_pos = rest.index("scenes")
                if s_pos + 1 < len(rest) and rest[s_pos + 1].isdigit():
                    c_idx = int(rest[s_pos + 1])
            if 0 <= c_idx < len(ev.scenes) and 0 <= b_idx < len(ev.scenes[c_idx].beats):
                beat = ev.scenes[c_idx].beats[b_idx]
                self._select_step(c_idx, b_idx)
                if _is_dialogue_or_choice_beat(beat):
                    self.set_current_step(2)
                    self.dialogue_step.select_item(c_idx, b_idx, ())
                else:
                    self.set_current_step(3)
                return
        if any(token in rest for token in ("aftermath", "end_behavior")):
            self._aftermath_branch_id = None
            self.set_current_step(4)
            return
        if "notes" in rest:
            self._select_story_notes()
            return
        if any(token in rest for token in ("trigger", "trigger_location")):
            self.set_current_step(0)
            return
        if "scenes" in rest:
            s_pos = rest.index("scenes")
            c_idx = int(rest[s_pos + 1]) if s_pos + 1 < len(rest) and rest[s_pos + 1].isdigit() else 0
            if 0 <= c_idx < len(ev.scenes):
                self._selected_cut = c_idx
                self.set_current_step(1)
                return
        if "name" in rest:
            self.top_bar.title_edit.setFocus()
            self.top_bar.title_edit.selectAll()

    def _push_undo_snapshot(self) -> None:
        if self._loading:
            return
        self._undo_stack.append((list(self._events), self._assets))
        if len(self._undo_stack) > 60:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def undo(self) -> bool:
        if self.window is not None and hasattr(self.window, "project_history"):
            return bool(self.window.project_history.undo())
        if not self._undo_stack:
            return False
        self._redo_stack.append((list(self._events), self._assets))
        prev_events, prev_assets = self._undo_stack.pop()
        self._events = prev_events
        self._assets = prev_assets
        self._recompute_all_readiness()
        self._sync_ui_full(reset_playback=False)
        self.changed.emit()
        return True

    def redo(self) -> bool:
        if self.window is not None and hasattr(self.window, "project_history"):
            return bool(self.window.project_history.redo())
        if not self._redo_stack:
            return False
        self._undo_stack.append((list(self._events), self._assets))
        nxt_events, nxt_assets = self._redo_stack.pop()
        self._events = nxt_events
        self._assets = nxt_assets
        self._recompute_all_readiness()
        self._sync_ui_full(reset_playback=False)
        self.changed.emit()
        return True

    def _is_romanceable(self) -> bool:
        if self.window is not None and hasattr(self.window, "identity") and "romanceable" in getattr(self.window.identity, "fields", {}):
            return bool(self.window.identity.fields["romanceable"].isChecked())
        return bool(self._character.get("romanceable", True))

    def _on_romanceable_toggled(self, *_args) -> None:
        if self._loading:
            return
        if not self._is_romanceable() and self._selected_hearts in (10, 14) and not self._milestone_events(self._selected_hearts):
            self.select_heart(2)
            return
        self._sync_ribbon_and_header()

    def _event_by_id(self, event_id: str) -> StoryEvent | None:
        return next((e for e in self._events if e.id == event_id), None)

    def _milestone_events(self, hearts: int | None) -> list[StoryEvent]:
        if hearts is None:
            return []
        return [e for e in self._events if is_standard_milestone_event(e) and e.hearts == hearts]

    def show_gallery(self) -> None:
        """Switch out of any open event into the Heart Events gallery overview."""
        self._selected_event_id = ""
        self._branch_stack = []
        self._aftermath_branch_id = None
        self.storyboard.set_highlighted_beat("")
        self.playback.set_event(None)
        self._sync_ui_full(reset_playback=True)

    def select_heart(self, hearts: int) -> None:
        if hearts not in ROMANCE_HEARTS:
            return
        bucket = self._milestone_events(hearts)
        if hearts in (10, 14) and not self._is_romanceable() and not bucket:
            return
        self._selected_hearts = hearts
        self._branch_stack = []
        self._aftermath_branch_id = None
        self.storyboard.set_highlighted_beat("")
        last_id = self._last_parts.get(hearts)
        target = next((e for e in bucket if e.id == last_id), bucket[0] if bucket else None)
        if target is not None:
            self.open_event(target.id)
        else:
            self._selected_event_id = ""
            self.playback.set_event(None)
            self._sync_ui_full(reset_playback=True)

    def open_event(self, event_id: str, *, step: int | None = None) -> bool:
        ev = self._event_by_id(event_id)
        if ev is None:
            return False
        self._selected_event_id = ev.id
        if is_standard_milestone_event(ev):
            self._selected_hearts = ev.hearts
            if ev.hearts is not None:
                self._last_parts[ev.hearts] = ev.id
        else:
            self._selected_hearts = None
        self._branch_stack = []
        self._aftermath_branch_id = None
        self._selected_cut = 0
        self._selected_beat = 0 if (ev.scenes and ev.scenes[0].beats) else -1
        self._selection_kind = "step" if self._selected_beat >= 0 else "scene"
        self._selected_cue = None
        self._loaded_map_key = None
        self._current_step = max(0, min(4, int(step))) if step is not None else 0
        self.storyboard.set_highlighted_beat("")
        self._deferred_artwork_load = False
        self._deferred_map_ref = None
        self._load_studio_artwork()
        self._sync_ui_full(reset_playback=True, reload_map=True)
        return True

    def _on_new_event_requested(self, target: Any) -> None:
        if isinstance(target, int):
            self.create_blank_event(target)
        else:
            self.create_special_event(str(target))

    def create_blank_event(self, hearts: int = 2) -> StoryEvent | None:
        if len(self._events) >= 100:
            return None
        if hearts in (10, 14) and not self._is_romanceable():
            return None
        self._push_undo_snapshot()
        ev = new_story_event_v2(
            self._character,
            name=f"{hearts}-Heart Event",
            hearts=hearts,
            category="marriage" if hearts == 14 else "romance" if hearts == 10 else "heart",
        )
        if ev.scenes:
            first_cut = replace(
                ev.scenes[0],
                beats=(
                    Beat(
                        id=str(uuid.uuid4()),
                        anchor=DialogueAnchor(style="speak", actor="$npc", text="Oh, @! I'm glad I ran into you.$h"),
                    ),
                ),
            )
            ev = replace(
                ev,
                trigger=replace(
                    ev.trigger,
                    min_hearts=hearts,
                    relationship="married" if hearts == 14 else "dating" if hearts == 10 else "any",
                ),
                scenes=(first_cut,),
            )
        self._events.append(ev)
        self._emit_mutation()
        self.open_event(ev.id, step=0)
        return ev

    def create_special_event(self, kind: str) -> StoryEvent | None:
        if len(self._events) >= 100:
            return None
        hearts: int | None = 0 if kind == "intro" else None
        category = "special"
        title = "Special Event"
        repeat = "once"
        if kind == "intro":
            category, title, hearts = "intro", "0-Heart Intro", 0
        elif kind == "custom_hearts":
            val, ok = QInputDialog.getInt(self, "Custom Heart Level", "Minimum hearts (1–14):", 3, 1, 14, 1)
            if not ok:
                return None
            hearts, category, title = val, "heart", f"{val}-Heart Event"
        elif kind == "festival":
            category, title = "festival", "Seasonal Event"
        elif kind == "marriage":
            category, title, hearts = "marriage", "Post-Marriage Moment", 12
        elif kind == "repeatable":
            category, title, repeat = "special", "Daily Moment", "daily"

        self._push_undo_snapshot()
        ev = new_story_event_v2(self._character, name=title, hearts=hearts, category=cast(EventCategory, category))
        ev = replace(ev, trigger=replace(ev.trigger, min_hearts=hearts, repeat=cast(Any, repeat)))
        if ev.scenes:
            cut0 = replace(
                ev.scenes[0],
                beats=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(text="Hello, @! Ready for something special?$h")),),
            )
            ev = replace(ev, scenes=(cut0,))
        self._events.append(ev)
        self._emit_mutation()
        self.open_event(ev.id, step=0)
        return ev

    def create_from_starter(self, starter_key: str) -> StoryEvent | None:
        if len(self._events) >= 100:
            return None
        hearts = self._selected_hearts if self._selected_hearts in ROMANCE_HEARTS else 4
        if hearts in (10, 14) and not self._is_romanceable():
            hearts = 4
        self._push_undo_snapshot()
        ev, starter_assets = build_story_starter(
            starter_key,
            hearts=hearts,
            character=self._character,
            project_root=self._project_root(),
        )
        self._merge_event_assets(starter_assets)
        self._events.append(ev)
        self._emit_mutation()
        self.open_event(ev.id, step=0)
        return ev

    def duplicate_current_event(self) -> StoryEvent | None:
        ev = self.current_event()
        if ev is None or len(self._events) >= 100:
            return None
        self._push_undo_snapshot()
        copy_ev = replace(ev, id=str(uuid.uuid4()), name=f"{ev.name} (Copy)", status="draft")
        self._events.append(copy_ev)
        self._emit_mutation()
        self.open_event(copy_ev.id, step=0)
        return copy_ev

    def delete_current_event(self) -> None:
        ev = self.current_event()
        if ev is None:
            return
        self._push_undo_snapshot()
        self._events = [e for e in self._events if e.id != ev.id]
        self._emit_mutation()
        if self._selected_hearts in ROMANCE_HEARTS:
            self.select_heart(self._selected_hearts)
        elif self._events:
            self.open_event(self._events[0].id)
        else:
            self._selected_event_id = ""
            self.playback.set_event(None)
            self._sync_ui_full(reset_playback=True)

    def _replace_current_event(
        self,
        new_event: StoryEvent,
        *,
        push_undo: bool = True,
        reload_map: bool = False,
        refresh_inspector: bool = False,
        refresh_active_step: bool = True,
    ) -> None:
        """Commit an immutable v2 event update while preserving user-controlled status."""
        if self._loading:
            return
        old = self.current_event()
        if old is None:
            return
        if push_undo:
            self._push_undo_snapshot()
        idx = next((i for i, e in enumerate(self._events) if e.id == old.id), -1)
        if idx < 0:
            return
        self._events[idx] = new_event
        clear_stage_sim_cache()
        self._recompute_readiness_for(new_event)
        self._sync_ui_after_edit(
            reload_map=reload_map,
            refresh_inspector=refresh_inspector,
            refresh_active_step=refresh_active_step,
        )
        self._emit_mutation()

    def _emit_mutation(self) -> None:
        if self._document_ref is not None and isinstance(self._document_ref, dict):
            self.save_into_project(self._document_ref)
        self.changed.emit()

    def _merge_event_assets(self, addition: EventAssetPack) -> None:
        self._assets = EventAssetPack(
            clips=(*self._assets.clips, *addition.clips),
            outfits=(*self._assets.outfits, *addition.outfits),
            props=(*self._assets.props, *addition.props),
            temp_actors=(*self._assets.temp_actors, *addition.temp_actors),
            cutscene_maps=(*self._assets.cutscene_maps, *addition.cutscene_maps),
            sprite_row_labels={**self._assets.sprite_row_labels, **addition.sprite_row_labels},
        )

    def _project_root(self) -> Path | None:
        return self._project_file.parent if self._project_file is not None else None

    def _resolve_clip_sprite_path(
        self,
        target_actor: str,
        proj_root: Path | None,
        document: dict[str, Any] | None = None,
    ) -> Path | None:
        sp = self._sprite_paths.get(target_actor)
        if sp is not None and sp.parent.is_dir():
            return sp
        if target_actor == "$npc" and proj_root is not None:
            pfile = self._project_file or (proj_root / "character.json")
            for doc_candidate in (document, self._document_ref):
                if isinstance(doc_candidate, dict):
                    try:
                        resolved = resolve_artwork(doc_candidate, pfile, "sprite")
                    except ProjectError:
                        resolved = None
                    if resolved is not None:
                        return resolved
        if target_actor != "$npc" and proj_root is not None:
            for ta in self._assets.temp_actors:
                if ta.id == target_actor or ta.name == target_actor:
                    if ta.sprite_ref:
                        try:
                            resolved = resolve_event_asset_path(ta.sprite_ref, proj_root)
                        except EventAssetError:
                            resolved = None
                        if resolved is not None:
                            return resolved
                    break
        return None

    def _pending_assets_match_pack(self, pack: EventAssetPack) -> bool:
        if not self._pending_asset_targets:
            return True
        for kind, aid in self._pending_asset_targets.values():
            if (
                (kind == "clip" and pack.get_clip(aid) is not None)
                or (kind in ("outfit", "outfit_portrait") and pack.get_outfit(aid) is not None)
                or (kind == "prop" and pack.get_prop(aid) is not None)
                or (kind == "temp_actor" and pack.get_temp_actor(aid) is not None)
                or (kind == "cutscene_map" and pack.get_cutscene_map(aid) is not None)
            ):
                return True
        return False

    def _resolve_flushed_asset_targets(self, resolved: list[tuple[str, str, str]]) -> None:
        clips = self._assets.clips
        outfits = self._assets.outfits
        props = self._assets.props
        temp_actors = self._assets.temp_actors
        cutscene_maps = self._assets.cutscene_maps
        for kind, aid, rel in resolved:
            if kind == "clip":
                clips = tuple(replace(c, placeholder=False) if c.id == aid else c for c in clips)
            elif kind == "outfit":
                outfits = tuple(replace(o, sprite_ref=rel, placeholder=False) if o.id == aid else o for o in outfits)
            elif kind == "outfit_portrait":
                outfits = tuple(replace(o, portrait_ref=rel) if o.id == aid else o for o in outfits)
            elif kind == "prop":
                props = tuple(replace(p, texture_ref=rel, placeholder=False) if p.id == aid else p for p in props)
            elif kind == "temp_actor":
                temp_actors = tuple(replace(t, sprite_ref=rel, placeholder=False) if t.id == aid else t for t in temp_actors)
            elif kind == "cutscene_map":
                cutscene_maps = tuple(replace(m, tmx_ref=rel, placeholder=False) if m.id == aid else m for m in cutscene_maps)
        self._assets = replace(
            self._assets,
            clips=clips,
            outfits=outfits,
            props=props,
            temp_actors=temp_actors,
            cutscene_maps=cutscene_maps,
        )

    def flush_pending_assets(
        self,
        project_root: Path | None = None,
        *,
        document: dict[str, Any] | None = None,
    ) -> int:
        """Persist any in-memory painted/built assets once a project folder exists."""
        proj_root = project_root or self._project_root()
        if proj_root is None or not self._pending_asset_bytes:
            return 0
        written = 0
        resolved_targets: list[tuple[str, str, str]] = []
        for rel, data in list(self._pending_asset_bytes.items()):
            target = self._pending_asset_targets.get(rel)
            if target is not None and target[0] == "clip":
                clip = self._assets.get_clip(target[1])
                target_actor = clip.target_actor if clip is not None else "$npc"
                sprite_path = self._resolve_clip_sprite_path(target_actor, proj_root, document=document)
                if sprite_path is None:
                    continue
                sprite_path.parent.mkdir(parents=True, exist_ok=True)
                sprite_path.write_bytes(data)
                self._sprite_paths[target_actor] = sprite_path
                self._pending_asset_bytes.pop(rel, None)
                self._pending_asset_targets.pop(rel, None)
                resolved_targets.append(("clip", target[1], rel))
                written += 1
                continue
            try:
                dest = resolve_event_asset_path(rel, proj_root)
            except EventAssetError:
                continue
            if dest is not None:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
                self._pending_asset_bytes.pop(rel, None)
                popped_target = self._pending_asset_targets.pop(rel, None)
                if popped_target is not None:
                    resolved_targets.append((popped_target[0], popped_target[1], rel))
                written += 1
        if resolved_targets:
            self._resolve_flushed_asset_targets(resolved_targets)
        return written

    def _recompute_all_readiness(self) -> None:
        self._readiness_map.clear()
        for ev in self._events:
            self._recompute_readiness_for(ev)

    def _recompute_readiness_for(self, ev: StoryEvent) -> EventReadiness:
        rd = validate_event(
            ev,
            self._assets,
            character={**self._character, "events": self._events},
            world=self._world,
        )
        self._readiness_map[ev.id] = rd
        return rd

    # ---- Readiness & Smart Step-Aware FixActions ----

    def open_readiness_popover(self) -> None:
        ev = self.current_event()
        if ev is None:
            return
        rd = self._recompute_readiness_for(ev)
        pop = ReadinessPopover(self)
        pop.set_readiness(rd, status=ev.status, event_name=ev.name)
        pop.statusToggled.connect(self._on_readiness_status_toggled)
        pop.fixRequested.connect(lambda fa, p=pop: self._on_popover_fix(fa, p))
        pop.exec()
        pop.deleteLater()

    def _on_readiness_status_toggled(self, new_status: str) -> None:
        ev = self.current_event()
        if ev is None or new_status not in ("draft", "ready"):
            return
        self._replace_current_event(
            replace(ev, status=cast(EventStatus, new_status)),
            push_undo=True,
            refresh_active_step=False,
        )

    def _on_popover_fix(self, fix: FixAction, popover: ReadinessPopover) -> None:
        self.apply_fix_action(fix)
        ev = self.current_event()
        if ev is not None:
            popover.set_readiness(self._recompute_readiness_for(ev), status=ev.status, event_name=ev.name)

    def apply_fix_action(self, fix: FixAction) -> bool:
        """Execute any 1-click FixAction and navigate to the exact guided step."""
        ev = self.current_event()
        if ev is None:
            return False
        kind = fix.kind

        if kind == "edit_trigger":
            self.set_current_step(0)
            return True

        if kind == "disable_npc_present":
            self._replace_current_event(replace(ev, trigger=replace(ev.trigger, require_npc_present=False)))
            self.set_current_step(0)
            return True

        if kind == "set_weather":
            ws = cast(tuple[WeatherChoice, ...], tuple(fix.params.get("weathers") or ("snow",)))
            self._replace_current_event(replace(ev, trigger=replace(ev.trigger, weathers=ws)))
            self.set_current_step(0)
            return True

        if kind in ("create_cutscene_map", "build_cutscene_map"):
            self.set_current_step(0)
            aid = str(fix.params.get("asset_id", ""))
            return self._fix_placeholder_asset("cutscene_map", aid)

        if kind == "fix_dialogue":
            def clean_dlg(b: Beat) -> Beat:
                new_cues = tuple(
                    replace(c, text=_sanitize_dialogue_str(c.text))
                    if isinstance(c, ActorFx) and c.effect == "text_above_head"
                    else c
                    for c in b.cues
                )
                anc = b.anchor
                if isinstance(anc, DialogueAnchor):
                    anc = replace(
                        anc,
                        text=_sanitize_dialogue_str(anc.text),
                        split_texts=tuple(_sanitize_dialogue_str(t) for t in anc.split_texts),
                    )
                return replace(b, cues=new_cues, anchor=anc)
            self._replace_current_event(self._map_all_beats(ev, clean_dlg), refresh_inspector=True)
            self.set_current_step(2)
            return True

        if kind == "paint_asset":
            self.set_current_step(3)
            ak = str(fix.params.get("asset_kind", ""))
            aid = str(fix.params.get("asset_id", ""))
            return self._fix_placeholder_asset(ak, aid)

        if kind == "edit_walk":
            self.set_current_step(3)
            self.canvas.set_tool("walk")
            return True

        if kind in ("convert_ambient_to_glow", "switch_to_glow"):
            ok = self._apply_convert_ambient_to_glow(ev, fix)
            if ok:
                self.set_current_step(3)
            return ok

        if kind == "insert_stop_anim":
            actor = str(fix.params.get("actor") or "$npc")
            ok = self._insert_stop_animation_before_walk(ev, actor)
            if ok:
                self.set_current_step(3)
            return ok

        if kind == "remove_raw_command":
            def clean_beat(b: Beat) -> Beat:
                new_cues = tuple(
                    replace(c, commands=tuple(cmd for cmd in c.commands if "attachcharactertotempsprite" not in cmd.lower()))
                    if isinstance(c, RawCommand) else c
                    for c in b.cues
                )
                anc = b.anchor
                if isinstance(anc, RawCommand):
                    anc = replace(anc, commands=tuple(cmd for cmd in anc.commands if "attachcharactertotempsprite" not in cmd.lower()))
                return replace(b, cues=new_cues, anchor=anc)
            self._replace_current_event(self._map_all_beats(ev, clean_beat), refresh_inspector=True)
            self.set_current_step(3)
            return True

        if kind in ("convert_jitter_to_shake", "set_actor_farmer"):
            def fix_fx(b: Beat) -> Beat:
                new_cues = []
                for c in b.cues:
                    if isinstance(c, ActorFx) and c.effect in ("jitter_start", "jitter_stop", "eyes", "farmer_eat") and c.actor != "farmer":
                        if kind == "convert_jitter_to_shake" and c.effect.startswith("jitter"):
                            new_cues.append(replace(c, effect="shake", duration_ms=1000))
                        else:
                            new_cues.append(replace(c, actor="farmer"))
                    else:
                        new_cues.append(c)
                return replace(b, cues=tuple(new_cues))
            self._replace_current_event(self._map_all_beats(ev, fix_fx), refresh_inspector=True)
            self.set_current_step(3)
            return True

        if kind == "set_clear_all":
            def fix_rm(b: Beat) -> Beat:
                return replace(
                    b,
                    cues=tuple(
                        replace(c, clear_all=True) if isinstance(c, PropAction) and c.mode == "remove_prop" else c
                        for c in b.cues
                    ),
                )
            self._replace_current_event(self._map_all_beats(ev, fix_rm), refresh_inspector=True)
            self.set_current_step(3)
            return True

        if kind == "move_aftermath_to_branches":
            new_branches = dict(ev.branches)
            for bid, br in ev.branches.items():
                merged = EventAftermath(
                    friendship_deltas=(*br.aftermath.friendship_deltas, *ev.aftermath.friendship_deltas),
                    items=(*br.aftermath.items, *ev.aftermath.items),
                    mail_tomorrow=(*br.aftermath.mail_tomorrow, *ev.aftermath.mail_tomorrow),
                    mail_today=(*br.aftermath.mail_today, *ev.aftermath.mail_today),
                    flags_to_set=(*br.aftermath.flags_to_set, *ev.aftermath.flags_to_set),
                    conversation_topics=(*br.aftermath.conversation_topics, *ev.aftermath.conversation_topics),
                    quests=(*br.aftermath.quests, *ev.aftermath.quests),
                    custom_trigger_actions=(*br.aftermath.custom_trigger_actions, *ev.aftermath.custom_trigger_actions),
                )
                new_branches[bid] = replace(br, aftermath=merged)
            self._replace_current_event(replace(ev, branches=new_branches, aftermath=EventAftermath()), refresh_inspector=True)
            self.set_current_step(4)
            return True

        if kind == "omit_planned_effect":
            updated_effects = []
            for eff in ev.planned_effects:
                if isinstance(eff, dict) and eff.get("resolution") == "pending":
                    updated_effects.append({**eff, "resolution": "omitted"})
                else:
                    updated_effects.append(eff)
            self._replace_current_event(replace(ev, planned_effects=tuple(updated_effects)))
            return True

        return False

    def _apply_convert_ambient_to_glow(self, ev: StoryEvent, fix: FixAction) -> bool:
        target_field = fix.target_field or ""
        cue_match = re.match(r"^scenes\.(\d+)\.beats\.(\d+)\.cues\.(\d+)$", target_field)
        if cue_match:
            ci, bi, ki = int(cue_match.group(1)), int(cue_match.group(2)), int(cue_match.group(3))
            if 0 <= ci < len(ev.scenes) and 0 <= bi < len(ev.scenes[ci].beats):
                beat = ev.scenes[ci].beats[bi]
                if 0 <= ki < len(beat.cues) and isinstance(beat.cues[ki], MoodAudioAction):
                    old_cue = beat.cues[ki]
                    assert isinstance(old_cue, MoodAudioAction)
                    cues = list(beat.cues)
                    cues[ki] = replace(old_cue, mode="glow", hold=True, tint_hex=old_cue.tint_hex or "#6ec6ff", ambient_rgb=None)
                    self._replace_current_event(self._set_step_at(ev, ci, bi, replace(beat, cues=tuple(cues))), refresh_inspector=True)
                    return True

        br_scene_match = re.match(r"^branches\.([^.]+)\.segments\.(\d+)", target_field)
        if br_scene_match:
            bid, seg_idx = br_scene_match.group(1), int(br_scene_match.group(2))
            br = ev.branches.get(bid)
            if br is not None and 0 <= seg_idx < len(br.segments) and isinstance(br.segments[seg_idx], SceneCut):
                cut = br.segments[seg_idx]
                assert isinstance(cut, SceneCut)
                tint = cut.ambient_mood.tint_hex or "#6ec6ff"
                glow = MoodAudioAction(id=str(uuid.uuid4()), mode="glow", tint_hex=tint, hold=True)
                beats = list(cut.beats)
                if beats:
                    beats[0] = replace(beats[0], cues=(glow, *beats[0].cues))
                else:
                    beats.append(Beat(id=str(uuid.uuid4()), cues=(glow,)))
                segs = list(br.segments)
                segs[seg_idx] = replace(cut, ambient_mood=AmbientMood(lighting_mode="natural"), beats=tuple(beats))
                self._replace_current_event(
                    replace(ev, branches={**ev.branches, bid: replace(br, segments=tuple(segs))}),
                    refresh_inspector=True,
                )
                return True

        scene_idx: int | None = None
        if isinstance(fix.params.get("scene_index"), int):
            scene_idx = int(fix.params["scene_index"])
        else:
            sc_match = re.match(r"^scenes\.(\d+)", target_field)
            if sc_match:
                scene_idx = int(sc_match.group(1))
        if scene_idx is None:
            scene_idx = 0
        scenes = list(ev.scenes)
        if 0 <= scene_idx < len(scenes):
            target_cut = scenes[scene_idx]
            tint = target_cut.ambient_mood.tint_hex or "#6ec6ff"
            glow = MoodAudioAction(id=str(uuid.uuid4()), mode="glow", tint_hex=tint, hold=True)
            beats = list(target_cut.beats)
            if beats:
                beats[0] = replace(beats[0], cues=(glow, *beats[0].cues))
            else:
                beats.append(Beat(id=str(uuid.uuid4()), cues=(glow,)))
            scenes[scene_idx] = replace(
                target_cut,
                ambient_mood=AmbientMood(lighting_mode="natural"),
                beats=tuple(beats),
            )
            self._replace_current_event(replace(ev, scenes=tuple(scenes)), refresh_inspector=True)
            return True
        return False

    def _insert_stop_animation_before_walk(self, ev: StoryEvent, actor: str) -> bool:
        scenes = list(ev.scenes)
        changed = False
        for c_idx, cut in enumerate(scenes):
            beats = list(cut.beats)
            for b_idx, b in enumerate(beats):
                if isinstance(b.anchor, WalkAction) and b.anchor.actor == actor:
                    has_stop = any(isinstance(c, SpriteAction) and c.mode == "stop" and c.actor == actor for c in b.cues)
                    if not has_stop:
                        beats[b_idx] = replace(b, cues=(SpriteAction(id=str(uuid.uuid4()), mode="stop", actor=actor), *b.cues))
                        changed = True
            scenes[c_idx] = replace(cut, beats=tuple(beats))
        if changed:
            self._replace_current_event(replace(ev, scenes=tuple(scenes)), refresh_inspector=True)
        return changed

    def _write_or_stage_asset(self, rel_path: str, data: bytes, proj_root: Path | None) -> bool:
        """Write asset bytes under proj_root via resolve_event_asset_path, or stage in memory when unsaved."""
        if proj_root is not None:
            dest = resolve_event_asset_path(rel_path, proj_root)
            if dest is None:
                return False
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            return True
        self._pending_asset_bytes[rel_path] = data
        return False

    def _fix_placeholder_asset(self, asset_kind: str, asset_id: str) -> bool:
        """Open the right visual studio/painter for a placeholder slot and save bytes safely."""
        proj_root = self._project_root()

        if asset_kind == "cutscene_map":
            cm = self._assets.get_cutscene_map(asset_id)
            brief = cm.placeholder_description if cm is not None else ""
            dlg = SceneTileBuilderDialog(
                project_root=proj_root,
                game_dir=self._game_root,
                art_brief=brief,
                parent=self,
            )
            if cm is not None:
                dlg.name_edit.setText(cm.name or cm.slug)
                dlg.set_outdoors(cm.is_outdoors)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                dlg.deleteLater()
                return False
            tmx_bytes = dlg.build_tmx_bytes()
            built = dlg.build_cutscene_map()
            extras = dlg.custom_tilesheet_files()
            dlg.deleteLater()
            safe_slug = _safe_asset_slug(cm.slug if cm is not None else built.slug, "cutscene_map")
            rel = f"event_assets/maps/{safe_slug}/map.tmx"
            wrote = self._write_or_stage_asset(rel, tmx_bytes, proj_root)
            resolved_id = cm.id if cm is not None else built.id
            if not wrote:
                self._pending_asset_targets[rel] = ("cutscene_map", resolved_id)
            for fn, data in extras.items():
                safe_fn = Path(fn).name
                if safe_fn:
                    self._write_or_stage_asset(f"event_assets/maps/{safe_slug}/{safe_fn}", data, proj_root)
            resolved_cm = replace(
                built,
                id=resolved_id,
                slug=safe_slug,
                tmx_ref=rel if wrote else None,
                placeholder=not wrote,
            )
            new_maps = tuple(resolved_cm if m.id == asset_id else m for m in self._assets.cutscene_maps)
            if not any(m.id == resolved_cm.id for m in new_maps):
                new_maps = (*new_maps, resolved_cm)
            self._assets = replace(self._assets, cutscene_maps=new_maps)
            self._loaded_map_key = None
            self._after_asset_resolved()
            return True

        if asset_kind == "clip":
            clip = self._assets.get_clip(asset_id)
            brief = clip.placeholder_description if clip is not None else ""
            target_actor = clip.target_actor if clip is not None else "$npc"
            base_pil = self._sprites_pil.get(target_actor)
            sheet_h = max(160, base_pil.height if base_pil is not None else 160)
            doc = blank_painting("sprite", 64, sheet_h)
            if base_pil is not None and hasattr(doc, "layers") and doc.layers:
                try:
                    canvas_img = Image.new("RGBA", (64, sheet_h), (0, 0, 0, 0))
                    canvas_img.paste(base_pil.convert("RGBA"), (0, 0))
                    doc.layers[0].image = canvas_img
                except (AttributeError, OSError, ValueError):
                    pass
            dlg = PixelPainterDialog(
                doc,
                kind="sprite",
                title=f"Paint Clip: {clip.name if clip else 'Custom Poses'}",
                save_text="Save pose frames",
                max_bytes=MAX_ARTWORK_BYTES,
                focus_row=4,
                reference_frame=0,
                art_brief=brief,
                parent=self,
            )
            ok = dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_png is not None
            png_data = dlg.result_png
            dlg.deleteLater()
            if not ok or png_data is None:
                return False
            safe_slug = _safe_asset_slug(clip.name if clip else asset_id, "clip")
            rel = f"event_assets/clips/{safe_slug}.png"
            sprite_path = self._resolve_clip_sprite_path(target_actor, proj_root)
            wrote = False
            if sprite_path is not None:
                sprite_path.parent.mkdir(parents=True, exist_ok=True)
                sprite_path.write_bytes(png_data)
                self._sprite_paths[target_actor] = sprite_path
                wrote = True
            else:
                self._pending_asset_bytes[rel] = png_data
                self._pending_asset_targets[rel] = ("clip", asset_id)
            new_clips = tuple(
                replace(c, placeholder=not wrote) if c.id == asset_id else c
                for c in self._assets.clips
            )
            self._assets = replace(self._assets, clips=new_clips)
            self._after_asset_resolved()
            return True

        if asset_kind in ("outfit", "outfit_portrait"):
            out = self._assets.get_outfit(asset_id)
            return self._open_paint_outfit_dialog(
                out.actor_id if out is not None else "$npc",
                existing_outfit=out,
                art_brief=out.placeholder_description if out is not None else "",
            )

        if asset_kind == "prop":
            prop = self._assets.get_prop(asset_id)
            brief = prop.placeholder_description if prop is not None else ""
            fw = prop.frame_width if prop else 16
            fh = prop.frame_height if prop else 16
            fc = prop.frame_count if prop else 1
            doc = blank_painting("prop", fw * fc, fh, frame_size=(fw, fh))
            dlg = PixelPainterDialog(
                doc,
                kind="prop",
                title=f"Paint Prop: {prop.name if prop else 'Custom Prop'}",
                save_text="Save prop",
                max_bytes=MAX_ARTWORK_BYTES,
                art_brief=brief,
                parent=self,
            )
            ok = dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_png is not None
            png_data = dlg.result_png
            dlg.deleteLater()
            if not ok or png_data is None:
                return False
            safe_slug = _safe_asset_slug(prop.slug if prop else asset_id, "prop")
            rel = f"event_assets/props/{safe_slug}.png"
            wrote = self._write_or_stage_asset(rel, png_data, proj_root)
            if not wrote:
                self._pending_asset_targets[rel] = ("prop", asset_id)
            new_props = tuple(
                replace(p, texture_ref=rel if wrote else p.texture_ref, placeholder=not wrote) if p.id == asset_id else p
                for p in self._assets.props
            )
            self._assets = replace(self._assets, props=new_props)
            self._after_asset_resolved()
            return True

        if asset_kind == "temp_actor":
            ta = self._assets.get_temp_actor(asset_id)
            brief = ta.placeholder_description if ta is not None else ""
            fw = ta.frame_width if ta else 16
            fh = ta.frame_height if ta else 32
            doc = blank_painting("temp_actor", fw * 4, fh * 4, frame_size=(fw, fh))
            dlg = PixelPainterDialog(
                doc,
                kind="temp_actor",
                title=f"Paint Creature / Cameo: {ta.display_name or ta.name if ta else 'Cameo'}",
                save_text="Save sprite",
                max_bytes=MAX_ARTWORK_BYTES,
                art_brief=brief,
                parent=self,
            )
            ok = dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_png is not None
            png_data = dlg.result_png
            dlg.deleteLater()
            if not ok or png_data is None:
                return False
            safe_slug = _safe_asset_slug(ta.slug if ta else asset_id, "actor")
            rel = f"event_assets/actors/{safe_slug}.png"
            wrote = self._write_or_stage_asset(rel, png_data, proj_root)
            if not wrote:
                self._pending_asset_targets[rel] = ("temp_actor", asset_id)
            new_tas = tuple(
                replace(t, sprite_ref=rel if wrote else t.sprite_ref, placeholder=not wrote) if t.id == asset_id else t
                for t in self._assets.temp_actors
            )
            self._assets = replace(self._assets, temp_actors=new_tas)
            self._after_asset_resolved()
            return True

        return False

    def _after_asset_resolved(self) -> None:
        self._load_studio_artwork()
        self._recompute_all_readiness()
        self._sync_ui_full(reset_playback=False, reload_map=True)
        self._emit_mutation()

    def _map_all_beats(self, ev: StoryEvent, fn) -> StoryEvent:
        new_scenes = tuple(
            replace(cut, beats=tuple(fn(b) for b in cut.beats))
            for cut in ev.scenes
        )
        new_branches = {}
        for bid, br in ev.branches.items():
            segs = tuple(
                replace(s, beats=tuple(fn(b) for b in s.beats)) if isinstance(s, SceneCut) else fn(s)
                for s in br.segments
            )
            new_branches[bid] = replace(br, segments=segs)
        return replace(ev, scenes=new_scenes, branches=new_branches)

    # ---- Step 1, 2, 3, 5 Handlers ----

    def _on_step1_trigger_updated(self, new_tr: EventTrigger, new_loc: str, new_slug: str) -> None:
        ev = self.current_event()
        if ev is None or self._loading:
            return
        new_hearts = new_tr.min_hearts if new_tr.min_hearts is not None else ev.hearts
        updated = replace(
            ev,
            trigger=new_tr,
            trigger_location=new_loc,
            game_event_slug=new_slug,
            hearts=new_hearts,
        )
        if new_hearts != ev.hearts:
            txt = "Any hearts" if new_hearts is None else ("1 heart" if new_hearts == 1 else f"{new_hearts} hearts")
            self.when_where_step.heart_summary_label.setText(txt)
        self._replace_current_event(updated, refresh_active_step=False)

    def _place_display_name(self, map_ref: MapRef) -> str:
        if map_ref.kind == "cutscene_map":
            cm = self._assets.get_cutscene_map(map_ref.target_id)
            if cm is not None:
                return cm.name or cm.slug or map_ref.target_id
            return map_ref.target_id or "Private set"
        if map_ref.kind == "world_location":
            for loc in self._world.get("locations", []):
                if isinstance(loc, dict) and str(loc.get("internal_name") or "") == map_ref.target_id:
                    return str(loc.get("name") or map_ref.target_id)
            return map_ref.target_id or "Custom place"
        return location_name(map_ref.target_id) or map_ref.target_id or "Pelican Town"

    def _on_step1_build_cutscene_set(self) -> None:
        self._open_build_cutscene_set_dialog(assign_to_scene=True)

    def _open_build_cutscene_set_dialog(self, *, assign_to_scene: bool = False) -> CutsceneMap | None:
        dlg = SceneTileBuilderDialog(
            project_root=self._project_root(),
            game_dir=self._game_root,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            dlg.deleteLater()
            return None
        tmx_bytes = dlg.build_tmx_bytes()
        cm = dlg.build_cutscene_map()
        extras = dlg.custom_tilesheet_files()
        dlg.deleteLater()
        self._absorb_created_cutscene_maps([(cm, tmx_bytes, extras)])
        stored_cm = self._assets.get_cutscene_map(cm.id) or cm

        ev = self.current_event()
        if assign_to_scene and ev is not None and ev.scenes:
            first = ev.scenes[0]
            updated_first = replace(
                first,
                name=stored_cm.name or stored_cm.slug or first.name,
                map_ref=MapRef(kind="cutscene_map", target_id=stored_cm.id),
            )
            self.when_where_step.trigger_editor.set_synced_location(
                stored_cm.id,
                place_name=stored_cm.name or stored_cm.slug,
                is_cutscene_map=True,
            )
            self._loaded_map_key = None
            self._replace_current_event(
                self._replace_scene_at(ev, 0, updated_first),
                reload_map=True,
                refresh_inspector=True,
                refresh_active_step=True,
            )
        else:
            self._recompute_all_readiness()
            self._sync_ui_after_edit(refresh_inspector=True, refresh_active_step=True)
            self._emit_mutation()
        return stored_cm

    def _on_ask_ai_notes(self) -> None:
        ev = self.current_event()
        name = self._npc_display_name() or "my character"
        if ev is None:
            self._open_ai_designer_for_milestone()
            return
        notes = ev.notes
        bits = [b for b in (notes.premise.strip(), notes.conflict.strip(), notes.outcome.strip()) if b]
        note_text = f" based on these story notes: {' / '.join(bits)}" if bits else ""
        prompt = f'Draft the scenes, staging, and dialogue for {name}\'s heart event "{ev.name}"{note_text}.'
        self.openDesignerRequested.emit(prompt)

    def _on_step1_notes_updated(self, notes: StoryNotes) -> None:
        ev = self.current_event()
        if ev is None or self._loading:
            return
        self._replace_current_event(replace(ev, notes=notes), refresh_active_step=False)

    def _remove_scene_at(self, cut_index: int) -> None:
        ev = self.current_event()
        if ev is None or len(ev.scenes) <= 1 or not (0 < cut_index < len(ev.scenes)):
            return
        new_scenes = tuple(sc for i, sc in enumerate(ev.scenes) if i != cut_index)
        self._selected_cut = max(0, min(self._selected_cut, len(new_scenes) - 1))
        self._selected_beat = 0 if new_scenes[self._selected_cut].beats else -1
        self._selected_cue = None
        self._loaded_map_key = None
        self._replace_current_event(replace(ev, scenes=new_scenes), reload_map=True, refresh_inspector=True)

    def _on_step2_scene_changed(self, cut_index: int) -> None:
        ev = self.current_event()
        if ev is None or not ev.scenes:
            return
        self._branch_stack = []
        self._selected_cut = max(0, min(int(cut_index), len(ev.scenes) - 1))
        self._selected_beat = 0 if ev.scenes[self._selected_cut].beats else -1
        self._selected_cue = None
        self._refresh_cast_stage_step(ev)
        self.playback.set_cursor(self._selected_cut, -1, 0, choice_path=())
        self._ensure_stage_map_loaded(ev.scenes[self._selected_cut].map_ref)
        self.canvas.fit_to_frame(self.playback.current_frame())
        self._emit_context_changed()

    def _on_step2_mode_changed(self, mode: str) -> None:
        self.canvas.set_tool("camera" if mode == "camera" else "select")

    def _on_step2_grid_toggled(self, visible: bool) -> None:
        self._step2_grid_visible = bool(visible)
        self.canvas.set_grid_visible(self._step2_grid_visible)
        self.canvas.set_collision_overlay_visible(self._step2_grid_visible)

    def _on_step2_actor_selected(self, actor_id: str) -> None:
        self._selected_actor_id = actor_id
        self.canvas.select_actor_by_id(actor_id)
        self._emit_context_changed()

    def _on_step2_actor_facing(self, actor_id: str, facing: int) -> None:
        self._selected_actor_id = actor_id
        self.set_selected_actor_facing(facing)

    def _on_step2_actor_outfit(self, actor_id: str, outfit_id: str) -> None:
        ev = self.current_event()
        if ev is None:
            return
        cut = self._resolve_scene_at(ev, self._selected_cut)
        if cut is None:
            return
        resolved = outfit_id.strip() or None
        actors = tuple(
            replace(a, outfit_id=resolved) if a.actor_id == actor_id else a
            for a in cut.actors
        )
        self._replace_current_event(
            self._replace_scene_at(ev, self._selected_cut, replace(cut, actors=actors)),
            refresh_active_step=False,
        )

    def _on_step2_actor_offstage(self, actor_id: str, offstage: bool) -> None:
        ev = self.current_event()
        if ev is None:
            return
        cut = self._resolve_scene_at(ev, self._selected_cut)
        if cut is None:
            return
        actors = tuple(
            replace(a, offstage=bool(offstage)) if a.actor_id == actor_id else a
            for a in cut.actors
        )
        self._replace_current_event(
            self._replace_scene_at(ev, self._selected_cut, replace(cut, actors=actors)),
            refresh_active_step=True,
        )

    def _on_step2_actor_removed(self, actor_id: str) -> None:
        ev = self.current_event()
        if ev is None or actor_id == "farmer":
            return
        cut = self._resolve_scene_at(ev, self._selected_cut)
        if cut is None:
            return
        actors = tuple(a for a in cut.actors if a.actor_id != actor_id)
        if len(actors) == len(cut.actors):
            return
        self._selected_actor_id = actors[0].actor_id if actors else ""
        self._replace_current_event(
            self._replace_scene_at(ev, self._selected_cut, replace(cut, actors=actors)),
            refresh_inspector=True,
            refresh_active_step=True,
        )

    def _open_create_temp_actor_dialog(self) -> None:
        ev = self.current_event()
        if ev is None:
            return
        cut = self._resolve_scene_at(ev, self._selected_cut)
        if cut is None or len(cut.actors) >= MAX_ACTORS_PER_CUT:
            return
        dlg = CreateTempActorDialog(project_root=self._project_root(), parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            actor, sprite_bytes, portrait_bytes = dlg.result_actor()
            if actor is not None:
                self._on_temp_actor_created(actor, sprite_bytes, portrait_bytes)
                tid = f"temp:{actor.id}"
                bx = cut.actors[0].x + 2 if cut.actors else 12
                by = cut.actors[0].y if cut.actors else 12
                new_act = ActorPlacement(id=str(uuid.uuid4()), actor_id=tid, x=bx, y=by, facing=2)
                self._selected_actor_id = tid
                self._replace_current_event(
                    self._replace_scene_at(ev, self._selected_cut, replace(cut, actors=(*cut.actors, new_act))),
                    refresh_inspector=True,
                    refresh_active_step=True,
                )
        dlg.deleteLater()

    def _on_step2_scene_mood_changed(self, updated_cut: SceneCut) -> None:
        ev = self.current_event()
        if ev is None or self._loading:
            return
        if self._resolve_scene_at(ev, self._selected_cut) is None:
            return
        self._replace_current_event(
            self._replace_scene_at(ev, self._selected_cut, updated_cut),
            refresh_inspector=True,
            refresh_active_step=False,
        )

    def _on_step2_add_starting_prop(self) -> None:
        ev = self.current_event()
        if ev is None:
            return
        cut = self._resolve_scene_at(ev, self._selected_cut)
        if cut is None:
            return
        dlg = PropFxPickerDialog(
            assets=self._assets,
            project_root=self._project_root(),
            game_root=self._game_root,
            actor=self._selected_actor_id or "$npc",
            initial_tab=1,
            parent=self,
        )
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        if not accepted:
            dlg.deleteLater()
            return
        for prop_asset, png_bytes in dlg.created_prop_assets():
            if self._assets.get_prop(prop_asset.id) is None:
                self._on_prop_asset_created(prop_asset, png_bytes)
        for ta_asset, sp_bytes, pt_bytes in dlg.created_temp_actors():
            if self._assets.get_temp_actor(ta_asset.id) is None:
                self._on_temp_actor_created(ta_asset, sp_bytes, pt_bytes)
        bx = float(cut.actors[0].x + 1) if cut.actors else float(cut.camera_start.x)
        by = float(cut.actors[0].y) if cut.actors else float(cut.camera_start.y)
        prop = dlg.result_initial_prop(x=bx, y=by)
        selected_act = dlg.selected_action()
        dlg.deleteLater()

        if prop is not None:
            self._replace_current_event(
                self._replace_scene_at(ev, self._selected_cut, replace(cut, initial_props=(*cut.initial_props, prop))),
                refresh_inspector=True,
                refresh_active_step=True,
            )
            return
        if isinstance(selected_act, PropAction) and selected_act.mode == "spawn_temp_actor" and selected_act.temp_actor_id:
            if len(cut.actors) < MAX_ACTORS_PER_CUT:
                tid = f"temp:{selected_act.temp_actor_id}"
                new_act = ActorPlacement(id=str(uuid.uuid4()), actor_id=tid, x=int(round(bx)), y=int(round(by)), facing=2)
                self._selected_actor_id = tid
                self._replace_current_event(
                    self._replace_scene_at(ev, self._selected_cut, replace(cut, actors=(*cut.actors, new_act))),
                    refresh_inspector=True,
                    refresh_active_step=True,
                )

    def _on_step2_remove_starting_prop(self, instance_id: str) -> None:
        ev = self.current_event()
        if ev is None or not instance_id:
            return
        cut = self._resolve_scene_at(ev, self._selected_cut)
        if cut is None:
            return
        remaining = tuple(p for p in cut.initial_props if p.instance_id != instance_id)
        if len(remaining) == len(cut.initial_props):
            return
        self._replace_current_event(
            self._replace_scene_at(ev, self._selected_cut, replace(cut, initial_props=remaining)),
            refresh_inspector=True,
            refresh_active_step=True,
        )

    def _on_step2_clear_obstacles(self) -> None:
        ev = self.current_event()
        if ev is None:
            return
        cut = self._resolve_scene_at(ev, self._selected_cut)
        if cut is None:
            return
        cx = cut.actors[0].x if cut.actors else cut.camera_start.x
        cy = cut.actors[0].y if cut.actors else cut.camera_start.y
        rect = TileRect(x=max(0, cx - 2), y=max(0, cy - 2), width=5, height=5)
        self._replace_current_event(
            self._replace_scene_at(ev, self._selected_cut, replace(cut, invisible_rects=(*cut.invisible_rects, rect))),
            refresh_inspector=True,
            refresh_active_step=False,
        )

    def _on_step3_selection_changed(self, cut_idx: int, beat_idx: int, branch_path: tuple) -> None:
        ev = self.current_event()
        if ev is None or self._loading:
            return
        self._branch_stack = list(branch_path) if branch_path else []
        self._selected_cut = max(0, int(cut_idx))
        self._selected_beat = int(beat_idx)
        self._selection_kind = "scene" if beat_idx < 0 else "step"
        self._selected_cue = None
        self._refresh_storyboard()
        self._refresh_inspector(ev)
        self._emit_context_changed()

    def _on_step3_event_mutated(self, updated_event: StoryEvent, _description: str) -> None:
        if self._loading:
            return
        self._replace_current_event(updated_event, refresh_inspector=True, refresh_active_step=False)

    def _open_branch_aftermath_dialog(self, branch_id: str, _branch_name: str = "") -> bool:
        """Open inline BranchAftermathDialog on Step 3 without ejecting the writer (fixes B1)."""
        ev = self.current_event()
        if ev is None or branch_id not in ev.branches:
            return False
        branch = ev.branches[branch_id]
        dlg = BranchAftermathDialog(
            branch,
            event_id=ev.id,
            character=self._character,
            world=self._world,
            npc_name=self._npc_display_name() or "",
            parent=self,
        )
        dlg.askAiEndingRequested.connect(self._on_ask_ai_ending)
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        updated_branch = dlg.result_branch() if accepted else None
        dlg.deleteLater()
        if not accepted or updated_branch is None:
            return False
        self._replace_current_event(
            replace(ev, branches={**ev.branches, branch_id: updated_branch}),
            refresh_inspector=True,
            refresh_active_step=True,
        )
        return True

    def _on_step3_open_branch_aftermath(self, branch_id: str, branch_name: str = "") -> None:
        self._open_branch_aftermath_dialog(branch_id, branch_name)

    def split_scene_after(self, cut_index: int, beat_index: int, new_cut: SceneCut) -> bool:
        """Split ``ev.scenes[cut_index]`` after ``beat_index``, moving trailing beats into ``new_cut``."""
        ev = self.current_event()
        if ev is None or self._branch_stack or not (0 <= cut_index < len(ev.scenes)):
            return False
        src_cut = ev.scenes[cut_index]
        split_pos = max(0, min(len(src_cut.beats), int(beat_index) + 1))
        kept_beats = src_cut.beats[:split_pos]
        moved_beats = src_cut.beats[split_pos:]
        updated_src = replace(src_cut, beats=kept_beats)
        next_cut = replace(
            new_cut,
            actors=new_cut.actors or src_cut.actors,
            beats=(*new_cut.beats, *moved_beats),
        )
        scenes = list(ev.scenes)
        scenes[cut_index] = updated_src
        scenes.insert(cut_index + 1, next_cut)
        self._selected_cut = cut_index + 1
        self._selected_beat = 0 if next_cut.beats else -1
        self._selection_kind = "step" if self._selected_beat >= 0 else "scene"
        self._selected_cue = None
        self._loaded_map_key = None
        self._replace_current_event(
            replace(ev, scenes=tuple(scenes)),
            reload_map=True,
            refresh_inspector=True,
            refresh_active_step=True,
        )
        return True

    def _on_step3_split_scene_after(self, cut_index: int, beat_index: int) -> None:
        ev = self.current_event()
        if ev is None:
            return
        dlg = SceneCutDialog(
            assets=self._assets,
            world=self._world,
            weathers=ev.trigger.weathers,
            project_root=self._project_root(),
            game_dir=self._game_root,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._absorb_created_cutscene_maps(dlg.created_cutscene_maps())
            new_cut = dlg.result_scene_cut()
            self.split_scene_after(cut_index, beat_index, new_cut)
        dlg.deleteLater()

    def _on_step3_edit_silent_step(self, cut_index: int, beat_index: int) -> None:
        self._selection_kind = "step"
        self._selected_cut = int(cut_index)
        self._selected_beat = int(beat_index)
        self._selected_cue = None
        self.set_current_step(3)

    def _on_ask_ai_dialogue(self) -> None:
        ev = self.current_event()
        name = self._npc_display_name() or "my character"
        if ev is None:
            self._open_ai_designer_for_milestone()
            return
        cut = self._resolve_scene_at(ev, self._selected_cut)
        scene_note = f" in {self._place_display_name(cut.map_ref)}" if cut is not None else ""
        prompt = f'Draft natural Stardew Valley dialogue and a meaningful player choice for {name} in "{ev.name}"{scene_note}.'
        self.openDesignerRequested.emit(prompt)

    def _on_ask_ai_fix(self) -> None:
        ev = self.current_event()
        if ev is None:
            return
        rd = self._readiness_map.get(ev.id) or self._recompute_readiness_for(ev)
        issues = [iss.message for iss in rd.issues[:3]]
        detail = f": {'; '.join(issues)}" if issues else ""
        prompt = f'Fix the readiness issues on heart event "{ev.name}"{detail}.'
        self.openDesignerRequested.emit(prompt)

    def _on_ask_ai_ending(self) -> None:
        ev = self.current_event()
        name = self._npc_display_name() or "my character"
        if ev is None:
            return
        prompt = f'Suggest a fitting ending, friendship reward, gift, or next-day letter for {name}\'s heart event "{ev.name}".'
        self.openDesignerRequested.emit(prompt)

    def _open_mods_folder(self) -> None:
        mods = self._resolve_mods_folder()
        if mods is not None and mods.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(mods)))

    def _on_step4_dialogue_overlay_toggled(self, checked: bool) -> None:
        self._user_dialogue_overlay_pref = bool(checked)
        self._sync_dialogue_overlay_visibility()

    def _on_step4_walkable_toggled(self, checked: bool) -> None:
        self._step4_walkable_tiles = bool(checked)
        self.canvas.set_collision_overlay_visible(self._step4_walkable_tiles)
        self.canvas.set_grid_visible(self._step4_walkable_tiles)

    def _on_step4_actor_facing(self, actor_id: str, facing: int) -> None:
        self._selected_actor_id = actor_id
        self.set_selected_actor_facing(facing)

    def _on_step5_aftermath_changed(self) -> None:
        ev = self.current_event()
        if ev is None or self._loading:
            return
        end_beh = self.aftermath_panel.build_end_behavior()
        aft = self.aftermath_panel.build_aftermath()
        if self.aftermath_panel.is_branch_mode() and self._aftermath_branch_id and self._aftermath_branch_id in ev.branches:
            bid = self._aftermath_branch_id
            br = replace(ev.branches[bid], end_behavior=end_beh, aftermath=aft)
            self._replace_current_event(
                replace(ev, branches={**ev.branches, bid: br}),
                refresh_inspector=False,
                refresh_active_step=False,
            )
        else:
            self._replace_current_event(
                replace(
                    ev,
                    end_behavior=end_beh,
                    aftermath=aft,
                    skippable=self.aftermath_panel.is_skippable(),
                    skip_after_intro=self.aftermath_panel.is_skip_after_intro(),
                ),
                refresh_inspector=False,
                refresh_active_step=False,
            )

    def _exit_branch_aftermath_mode(self) -> None:
        self._aftermath_branch_id = None
        ev = self.current_event()
        if ev is not None and self._current_step == 4:
            self._refresh_watch_finish_step(ev)

    def _resolve_mods_folder(self) -> Path | None:
        if self._game_root is not None:
            for candidate in (self._game_root / "Mods", self._game_root.parent / "Mods"):
                if candidate.is_dir():
                    return candidate
        try:
            from ..game_connection import game_connection
            install = game_connection().install()
            if install is not None and getattr(install, "mods", None):
                return Path(install.mods)
        except (ImportError, RuntimeError, AttributeError, OSError):
            pass
        return None

    def _run_export_and_install(self) -> bool:
        export_cb = None
        if self.window is not None:
            if hasattr(self.window, "export_and_install_project"):
                export_cb = self.window.export_and_install_project
            elif hasattr(self.window, "export_page") and hasattr(self.window.export_page, "install_to_mods"):
                export_cb = self.window.export_page.install_to_mods
        if export_cb is None:
            return False
        ok = bool(export_cb())
        if ok:
            self._last_installed_text = "Installed just now"
        return ok

    # ---- Dialogs ----

    def open_trigger_popover(self) -> None:
        ev = self.current_event()
        if ev is None:
            return
        dlg = TriggerPopoverDialog(self)
        dlg.popover.load_trigger(
            ev.trigger,
            location=ev.trigger_location,
            slug=ev.game_event_slug,
            character=self._character,
            world=self._world,
            project_events=[serialize_event(e) for e in self._events],
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            new_tr = dlg.popover.build_trigger()
            new_loc = dlg.popover.trigger_location()
            new_slug = dlg.popover.event_slug()
            new_hearts = new_tr.min_hearts if new_tr.min_hearts is not None else ev.hearts
            self._replace_current_event(
                replace(
                    ev,
                    trigger=new_tr,
                    trigger_location=new_loc,
                    game_event_slug=new_slug,
                    hearts=new_hearts,
                ),
                refresh_inspector=True,
            )
        dlg.deleteLater()

    def open_smapi_test_popover(self) -> None:
        ev = self.current_event()
        if ev is None:
            return
        rd = self._recompute_readiness_for(ev)
        pop = SmapiTestPopover(
            export_install_callback=self._run_export_and_install,
            mods_folder=self._resolve_mods_folder(),
            parent=self,
        )
        pop.set_event_context(
            ev,
            character={**self._character, "events": self._events},
            assets=self._assets,
            world=self._world,
            readiness=rd,
            last_installed_text=self._last_installed_text,
        )
        pop.exec()
        pop.deleteLater()

    def open_add_scene_dialog(self) -> None:
        ev = self.current_event()
        if ev is None:
            return
        dlg = SceneCutDialog(
            assets=self._assets,
            world=self._world,
            weathers=ev.trigger.weathers,
            project_root=self._project_root(),
            game_dir=self._game_root,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._absorb_created_cutscene_maps(dlg.created_cutscene_maps())
            new_cut = dlg.result_scene_cut()
            if not new_cut.actors and ev.scenes:
                new_cut = replace(new_cut, actors=ev.scenes[-1].actors)
            if self._branch_stack:
                bid = self._branch_stack[-1][0]
                br = ev.branches.get(bid)
                if br is not None:
                    new_br = replace(br, segments=(*br.segments, new_cut))
                    self._selected_cut = len(new_br.segments) - 1
                    self._selected_beat = -1
                    self._selection_kind = "scene"
                    self._replace_current_event(
                        replace(ev, branches={**ev.branches, bid: new_br}),
                        reload_map=True,
                        refresh_inspector=True,
                    )
            else:
                new_scenes = (*ev.scenes, new_cut)
                self._selected_cut = len(new_scenes) - 1
                self._selected_beat = -1
                self._selection_kind = "scene"
                self._replace_current_event(
                    replace(ev, scenes=new_scenes),
                    reload_map=True,
                    refresh_inspector=True,
                )
        dlg.deleteLater()

    def _branch_cut_segment_indices(self, br: ChoiceBranch) -> list[int]:
        return [i for i, seg in enumerate(br.segments) if isinstance(seg, SceneCut)]

    def _active_scene_cut(self, ev: StoryEvent | None = None) -> SceneCut | None:
        active_ev = ev if ev is not None else self.current_event()
        if active_ev is None:
            return None
        resolved = self._resolve_scene_at(active_ev, self._selected_cut)
        if resolved is not None:
            return resolved
        return active_ev.scenes[0] if active_ev.scenes else None

    def _resolve_scene_at(self, ev: StoryEvent, cut_index: int) -> SceneCut | None:
        if self._branch_stack:
            br = ev.branches.get(self._branch_stack[-1][0])
            if br is not None and 0 <= cut_index < len(br.segments):
                seg = br.segments[cut_index]
                if isinstance(seg, SceneCut):
                    return seg
            return None
        if 0 <= cut_index < len(ev.scenes):
            return ev.scenes[cut_index]
        return None

    def _replace_scene_at(self, ev: StoryEvent, cut_index: int, new_cut: SceneCut) -> StoryEvent:
        if self._branch_stack:
            bid = self._branch_stack[-1][0]
            br = ev.branches.get(bid)
            if br is not None and 0 <= cut_index < len(br.segments) and isinstance(br.segments[cut_index], SceneCut):
                segs = list(br.segments)
                segs[cut_index] = new_cut
                return replace(ev, branches={**ev.branches, bid: replace(br, segments=tuple(segs))})
            return ev
        if 0 <= cut_index < len(ev.scenes):
            scenes = list(ev.scenes)
            scenes[cut_index] = new_cut
            return replace(ev, scenes=tuple(scenes))
        return ev

    def _open_edit_scene_dialog(self, cut_index: int) -> None:
        ev = self.current_event()
        if ev is None:
            return
        cut = self._resolve_scene_at(ev, cut_index)
        if cut is None:
            return
        dlg = SceneCutDialog(
            scene_cut=cut,
            assets=self._assets,
            world=self._world,
            weathers=ev.trigger.weathers,
            project_root=self._project_root(),
            game_dir=self._game_root,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._absorb_created_cutscene_maps(dlg.created_cutscene_maps())
            updated = dlg.result_scene_cut()
            new_ev = self._replace_scene_at(ev, cut_index, updated)
            # Unified Step 1 Location Sync (B6): Scene 1 drives trigger_location unless user opted out or picked a private set
            if cut_index == 0 and not self._branch_stack:
                is_cm = updated.map_ref.kind == "cutscene_map"
                friendly = self._place_display_name(updated.map_ref)
                diff_entry = self.when_where_step.trigger_editor.different_entry_check.isChecked()
                if not is_cm and not diff_entry and updated.map_ref.target_id:
                    new_ev = replace(new_ev, trigger_location=updated.map_ref.target_id)
                self.when_where_step.trigger_editor.set_synced_location(
                    updated.map_ref.target_id,
                    place_name=friendly,
                    is_cutscene_map=is_cm,
                )
            self._loaded_map_key = None
            self._replace_current_event(
                new_ev,
                reload_map=True,
                refresh_inspector=True,
                refresh_active_step=True,
            )
        dlg.deleteLater()

    def _absorb_created_cutscene_maps(self, created: list[tuple[CutsceneMap, bytes, dict[str, bytes]]]) -> None:
        if not created:
            return
        proj_root = self._project_root()
        maps = list(self._assets.cutscene_maps)
        for cm, tmx_bytes, extras in created:
            safe_slug = _safe_asset_slug(cm.slug or cm.name or cm.id, "cutscene_map")
            rel = ""
            if isinstance(cm.tmx_ref, str) and cm.tmx_ref.strip():
                try:
                    rel = relative_asset_path(cm.tmx_ref.strip()).as_posix()
                except EventAssetError:
                    rel = ""
            if not rel:
                rel = f"event_assets/maps/{safe_slug}/map.tmx"

            stored_cm = cm
            if tmx_bytes:
                wrote = self._write_or_stage_asset(rel, tmx_bytes, proj_root)
                if not wrote:
                    self._pending_asset_targets[rel] = ("cutscene_map", cm.id)
                parent_rel = str(PurePosixPath(rel).parent)
                if isinstance(extras, dict):
                    for fn, payload in extras.items():
                        safe_fn = Path(fn).name
                        if safe_fn and payload:
                            sheet_rel = f"{parent_rel}/{safe_fn}" if parent_rel and parent_rel != "." else safe_fn
                            self._write_or_stage_asset(sheet_rel, payload, proj_root)
                stored_cm = replace(
                    cm,
                    slug=safe_slug,
                    tmx_ref=rel if wrote else None,
                    placeholder=not wrote,
                )

            existing_idx = next((i for i, m in enumerate(maps) if m.id == stored_cm.id), -1)
            if existing_idx >= 0:
                maps[existing_idx] = stored_cm
            else:
                maps.append(stored_cm)
        self._assets = replace(self._assets, cutscene_maps=tuple(maps))

    def open_vanilla_dissector(self) -> None:
        from ..vanilla_story import VanillaStoryDialog

        dlg = VanillaStoryDialog(self._character, self, mode="append")
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.bundle is not None:
            keys = dlg.selected_event_keys()
            replace_story = dlg.mode.currentData() == "initialize"
            imported_events, imported_assets = dlg.build_v2_adaptations(self._character, keys)
            if imported_events:
                self._push_undo_snapshot()
                self._merge_event_assets(imported_assets)
                if replace_story:
                    self._events = list(imported_events)
                else:
                    self._events.extend(imported_events)
                self._emit_mutation()
                self.open_event(imported_events[0].id, step=0)
        dlg.deleteLater()

    def _open_ai_designer_for_milestone(self) -> None:
        h = self._selected_hearts or 2
        name = self._character.get("name") or "my character"
        prompt = f"Draft a cozy {h}-heart event for {name} with dialogue, movement, and a choice."
        self.openDesignerRequested.emit(prompt)

    # ---- Storyboard / Beat / Cue Manipulation ----

    def _current_step_obj(self, ev: StoryEvent | None = None) -> Beat | None:
        ev = ev or self.current_event()
        if ev is None:
            return None
        if self._branch_stack:
            br = ev.branches.get(self._branch_stack[-1][0])
            if br is None:
                return None
            if 0 <= self._selected_cut < len(br.segments):
                seg = br.segments[self._selected_cut]
                if isinstance(seg, SceneCut) and 0 <= self._selected_beat < len(seg.beats):
                    return seg.beats[self._selected_beat]
            if self._selected_cut < 0 and 0 <= self._selected_beat < len(br.segments):
                seg = br.segments[self._selected_beat]
                return seg if isinstance(seg, Beat) else None
            return None
        if 0 <= self._selected_cut < len(ev.scenes):
            beats = ev.scenes[self._selected_cut].beats
            if 0 <= self._selected_beat < len(beats):
                return beats[self._selected_beat]
        return None

    def _set_step_at(self, ev: StoryEvent, cut_idx: int, beat_idx: int, new_step: Beat) -> StoryEvent:
        if self._branch_stack:
            bid = self._branch_stack[-1][0]
            br = ev.branches.get(bid)
            if br is None:
                return ev
            segs = list(br.segments)
            if 0 <= cut_idx < len(segs) and isinstance(segs[cut_idx], SceneCut):
                mid_cut = segs[cut_idx]
                assert isinstance(mid_cut, SceneCut)
                if not (0 <= beat_idx < len(mid_cut.beats)):
                    return ev
                mbeats = list(mid_cut.beats)
                mbeats[beat_idx] = new_step
                segs[cut_idx] = replace(mid_cut, beats=tuple(mbeats))
                return replace(ev, branches={**ev.branches, bid: replace(br, segments=tuple(segs))})
            if not (0 <= beat_idx < len(segs)):
                return ev
            segs[beat_idx] = new_step
            return replace(ev, branches={**ev.branches, bid: replace(br, segments=tuple(segs))})
        if not (0 <= cut_idx < len(ev.scenes)):
            return ev
        scenes = list(ev.scenes)
        beats = list(scenes[cut_idx].beats)
        if not (0 <= beat_idx < len(beats)):
            return ev
        beats[beat_idx] = new_step
        scenes[cut_idx] = replace(scenes[cut_idx], beats=tuple(beats))
        return replace(ev, scenes=tuple(scenes))

    def _insert_step(self, new_step: Beat, *, extra_branches: dict[str, ChoiceBranch] | None = None) -> None:
        ev = self.current_event()
        if ev is None:
            return
        branches = {**ev.branches, **(extra_branches or {})}
        if self._branch_stack:
            bid = self._branch_stack[-1][0]
            br = branches.get(bid)
            if br is None:
                return
            segs = list(br.segments)
            if 0 <= self._selected_cut < len(segs) and isinstance(segs[self._selected_cut], SceneCut):
                mid_cut = segs[self._selected_cut]
                assert isinstance(mid_cut, SceneCut)
                mbeats = list(mid_cut.beats)
                insert_at = min(len(mbeats), self._selected_beat + 1) if self._selected_beat >= 0 else len(mbeats)
                mbeats.insert(insert_at, new_step)
                segs[self._selected_cut] = replace(mid_cut, beats=tuple(mbeats))
                branches[bid] = replace(br, segments=tuple(segs))
                self._selection_kind = "step"
                self._selected_beat = insert_at
                self._selected_cue = None
                self._replace_current_event(replace(ev, branches=branches), refresh_inspector=True)
                return
            insert_at = min(len(segs), self._selected_beat + 1) if self._selected_beat >= 0 else len(segs)
            segs.insert(insert_at, new_step)
            branches[bid] = replace(br, segments=tuple(segs))
            self._selection_kind = "step"
            self._selected_cut = -1
            self._selected_beat = insert_at
            self._selected_cue = None
            self._replace_current_event(replace(ev, branches=branches), refresh_inspector=True)
            return

        if not ev.scenes:
            return
        c_idx = max(0, min(self._selected_cut, len(ev.scenes) - 1))
        scenes = list(ev.scenes)
        beats = list(scenes[c_idx].beats)
        insert_at = min(len(beats), self._selected_beat + 1) if self._selected_beat >= 0 else len(beats)
        beats.insert(insert_at, new_step)
        scenes[c_idx] = replace(scenes[c_idx], beats=tuple(beats))
        self._selection_kind = "step"
        self._selected_cut = c_idx
        self._selected_beat = insert_at
        self._selected_cue = None
        self._replace_current_event(replace(ev, scenes=tuple(scenes), branches=branches), refresh_inspector=True)

    def quick_add_step(self, kind: str) -> None:
        if kind == "switch_scene":
            self.open_add_scene_dialog()
            return
        if kind == "kiss":
            self.insert_kiss_moment()
            return
        actor = self._selected_actor_id or "$npc"
        extra_branches: dict[str, ChoiceBranch] = {}

        if kind == "action_moment":
            step = Beat(id=str(uuid.uuid4()))
        elif kind == "dialogue":
            step = Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(style="speak", actor=actor if actor != "farmer" else "$npc", text=""))
        elif kind == "walk":
            pos = self._actor_current_tile(actor)
            step = Beat(
                id=str(uuid.uuid4()),
                anchor=WalkAction(
                    id=str(uuid.uuid4()),
                    blocking=True,
                    actor=actor,
                    waypoints=(Waypoint(x=pos[0] + 2, y=pos[1]),),
                    final_facing=1,
                ),
            )
        elif kind == "pose":
            step = Beat(id=str(uuid.uuid4()), cues=(SpriteAction(id=str(uuid.uuid4()), mode="pose", actor=actor, frame=16 if actor != "farmer" else 101),))
        elif kind == "fx_cam":
            step = Beat(id=str(uuid.uuid4()), cues=(PropAction(id=str(uuid.uuid4()), mode="fx_preset", preset="sparkles", actor=actor),))
        elif kind == "camera":
            pos = self._actor_current_tile(actor)
            step = Beat(id=str(uuid.uuid4()), cues=(CameraAction(id=str(uuid.uuid4()), mode="pan_to_tile", x=pos[0] + 2, y=pos[1], duration_ms=3000),))
        elif kind == "mood_audio":
            step = Beat(id=str(uuid.uuid4()), cues=(MoodAudioAction(id=str(uuid.uuid4()), mode="play_music", track_or_cue="sweet"),))
        elif kind == "choice":
            step = Beat(
                id=str(uuid.uuid4()),
                anchor=ChoiceAnchor(
                    mode="quick_reply",
                    prompt="What do you say?",
                    quick_options=(
                        QuickReplyOption(id=str(uuid.uuid4()), label="I'm glad you told me.", beats=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(text="Thank you for listening, @.$h")),)),
                        QuickReplyOption(id=str(uuid.uuid4()), label="Tell me more!", beats=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(text="Of course, let me explain.$h")),)),
                    ),
                ),
            )
        elif kind == "pause":
            step = Beat(id=str(uuid.uuid4()), anchor=PauseAnchor(duration_ms=800))
        elif kind == "wait_motion":
            step = Beat(id=str(uuid.uuid4()), anchor=WaitMotionAnchor(mode="all"))
        elif kind == "fade":
            step = Beat(id=str(uuid.uuid4()), anchor=FadeAnchor(direction="to_black", speed=0.007))
        elif kind == "tile":
            step = Beat(id=str(uuid.uuid4()), cues=(TileAction(id=str(uuid.uuid4()), mode="do_action", x=10, y=10),))
        elif kind == "conditional_branch":
            bid = f"cond_{uuid.uuid4().hex[:8]}"
            extra_branches[bid] = ChoiceBranch(
                id=bid,
                name="If Flag Set",
                segments=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(text="I remembered what you did earlier!$h")),),
                rejoin=True,
            )
            step = Beat(
                id=str(uuid.uuid4()),
                anchor=ChoiceAnchor(mode="conditional_branch", condition_flag_or_answer="my_story_flag", if_true_branch_id=bid),
            )
        elif kind == "set_split":
            step = Beat(
                id=str(uuid.uuid4()),
                anchor=ChoiceAnchor(mode="set_split", prompt="Which do you prefer?", question_key="null", split_options=("Option A", "Option B")),
            )
        elif kind == "effect":
            step = Beat(id=str(uuid.uuid4()), cues=(StoryEffect(id=str(uuid.uuid4()), mode="friendship", actor="$npc", amount=50),))
        elif kind == "raw":
            step = Beat(id=str(uuid.uuid4()), anchor=RawCommand(id=str(uuid.uuid4()), blocking=True, commands=("pause 500",)))
        else:
            return

        self._insert_step(step, extra_branches=extra_branches)
        if kind == "walk":
            self.canvas.set_tool("walk")

    def insert_kiss_moment(self) -> None:
        npc_actor = "$npc" if self._selected_actor_id == "farmer" else (self._selected_actor_id or "$npc")
        self._insert_step(new_kiss_beat(npc_actor=npc_actor))

    def _build_default_cue(self, kind: str) -> Cue:
        actor = self._selected_actor_id or "$npc"
        if kind == "sprite":
            return SpriteAction(id=str(uuid.uuid4()), mode="pose", actor=actor, frame=16 if actor != "farmer" else 101)
        if kind == "walk":
            pos = self._actor_current_tile(actor)
            return WalkAction(id=str(uuid.uuid4()), blocking=False, actor=actor, waypoints=(Waypoint(x=pos[0] + 2, y=pos[1]),))
        if kind == "actor_fx":
            return ActorFx(id=str(uuid.uuid4()), effect="emote", actor=actor, emote_id=20)
        if kind == "bubble":
            return ActorFx(id=str(uuid.uuid4()), effect="text_above_head", actor=actor, text="Over here!")
        if kind == "prop":
            return PropAction(id=str(uuid.uuid4()), mode="fx_preset", preset="sparkles", actor=actor)
        if kind == "camera":
            return CameraAction(id=str(uuid.uuid4()), mode="pan_to_tile", x=15, y=15, duration_ms=3000)
        if kind == "mood_audio":
            return MoodAudioAction(id=str(uuid.uuid4()), mode="play_sound", track_or_cue="dwop")
        if kind == "outfit":
            first_out = self._assets.outfits[0].id if self._assets.outfits else None
            return OutfitAction(id=str(uuid.uuid4()), actor=actor, outfit_id=first_out)
        if kind == "motion":
            return ActorMotion(id=str(uuid.uuid4()), mode="face", actor=actor, facing=2)
        if kind == "tile":
            return TileAction(id=str(uuid.uuid4()), mode="do_action", x=10, y=10)
        if kind == "effect":
            return StoryEffect(id=str(uuid.uuid4()), mode="friendship", actor="$npc", amount=25)
        return RawCommand(id=str(uuid.uuid4()), blocking=False, commands=("playSound dwop",))

    def _add_parallel_action_kind(self, kind: str) -> None:
        ev = self.current_event()
        if ev is None:
            return
        step = self._current_step_obj(ev)
        new_cue = self._build_default_cue(kind)
        if step is None:
            new_step = Beat(id=str(uuid.uuid4()), cues=(new_cue,))
            self._insert_step(new_step)
            self._selected_cue = 0
            self._sync_ui_after_edit(refresh_inspector=True)
        else:
            updated = replace(step, cues=(*step.cues, new_cue))
            self._selected_cue = len(updated.cues) - 1
            self._replace_current_event(
                self._set_step_at(ev, self._selected_cut, self._selected_beat, updated),
                refresh_inspector=True,
            )
        if kind == "walk" and isinstance(new_cue, WalkAction):
            self.canvas.set_walk_editor_state(new_cue.actor, new_cue.waypoints, new_cue.final_facing)
            self.canvas.set_tool("walk")
        elif kind == "prop" and self._current_step == 3:
            self.canvas.set_active_prop_stamp(self.inspector.prop_picker.active_stamp_payload())
            self.canvas.set_tool("prop")

    def _prompt_add_parallel_action(self, cut_idx: int, beat_idx: int) -> None:
        self._select_step(cut_idx, beat_idx)
        menu = QMenu(self)
        for key, icon_name, caption in (
            ("sprite", "pose", "Pose / Animation"),
            ("walk", "walk", "Walk in background"),
            ("actor_fx", "sparkle", "Emote / Jump / Shake"),
            ("bubble", "dialogue", "Floating speech bubble"),
            ("prop", "prop", "Prop / Effect / Creature"),
            ("camera", "camera", "Camera move / pan"),
            ("mood_audio", "music", "Music / Sound / Glow"),
            ("outfit", "palette", "Event outfit"),
            ("motion", "walk", "Face / Offset / Warp"),
            ("tile", "scene", "Map tile action"),
            ("effect", "gift", "Story reward / flag"),
            ("raw", "code", "Raw Stardew command"),
        ):
            menu.addAction(event_icon(icon_name, 14), caption, lambda _=False, k=key: self._add_parallel_action_kind(k))
        menu.exec(self.cursor().pos())

    def _delete_cue_at(self, cut_idx: int, beat_idx: int, cue_idx: int) -> None:
        ev = self.current_event()
        if ev is None:
            return
        self._selected_cut, self._selected_beat = cut_idx, beat_idx
        step = self._current_step_obj(ev)
        if step is None or not (0 <= cue_idx < len(step.cues)):
            return
        new_cues = tuple(c for i, c in enumerate(step.cues) if i != cue_idx)
        self._selected_cue = None
        self._replace_current_event(
            self._set_step_at(ev, cut_idx, beat_idx, replace(step, cues=new_cues)),
            refresh_inspector=True,
        )

    def _split_cue_to_own_step(self, cut_idx: int, beat_idx: int, cue_idx: int) -> None:
        ev = self.current_event()
        if ev is None:
            return
        self._selected_cut, self._selected_beat = cut_idx, beat_idx
        step = self._current_step_obj(ev)
        if step is None or not (0 <= cue_idx < len(step.cues)):
            return
        target_cue = step.cues[cue_idx]
        remaining = tuple(c for i, c in enumerate(step.cues) if i != cue_idx)
        updated_parent = replace(step, cues=remaining)
        own_step = Beat(id=str(uuid.uuid4()), cues=(target_cue,))

        if self._branch_stack:
            bid = self._branch_stack[-1][0]
            br = ev.branches.get(bid)
            if br is None:
                return
            segs = list(br.segments)
            if 0 <= cut_idx < len(segs) and isinstance(segs[cut_idx], SceneCut):
                mid_cut = segs[cut_idx]
                assert isinstance(mid_cut, SceneCut)
                mbeats = list(mid_cut.beats)
                mbeats[beat_idx] = updated_parent
                mbeats.insert(beat_idx + 1, own_step)
                segs[cut_idx] = replace(mid_cut, beats=tuple(mbeats))
            else:
                segs[beat_idx] = updated_parent
                segs.insert(beat_idx + 1, own_step)
            self._selected_beat = beat_idx + 1
            self._selected_cue = 0
            self._replace_current_event(
                replace(ev, branches={**ev.branches, bid: replace(br, segments=tuple(segs))}),
                refresh_inspector=True,
            )
            return

        scenes = list(ev.scenes)
        beats = list(scenes[cut_idx].beats)
        beats[beat_idx] = updated_parent
        beats.insert(beat_idx + 1, own_step)
        scenes[cut_idx] = replace(scenes[cut_idx], beats=tuple(beats))
        self._selected_beat = beat_idx + 1
        self._selected_cue = 0
        self._replace_current_event(replace(ev, scenes=tuple(scenes)), refresh_inspector=True)

    def _merge_step_with_previous(self, cut_idx: int, beat_idx: int) -> None:
        if beat_idx > 0:
            self._merge_step_into_target(cut_idx, beat_idx, beat_idx - 1)

    def _merge_step_into_target(self, cut_idx: int, src_idx: int, dst_idx: int) -> None:
        ev = self.current_event()
        if ev is None or src_idx == dst_idx:
            return
        if self._branch_stack:
            bid = self._branch_stack[-1][0]
            br = ev.branches.get(bid)
            if br is None:
                return
            segs = list(br.segments)
            if 0 <= cut_idx < len(segs) and isinstance(segs[cut_idx], SceneCut):
                mid_cut = segs[cut_idx]
                assert isinstance(mid_cut, SceneCut)
                mbeats = list(mid_cut.beats)
                if not (0 <= src_idx < len(mbeats) and 0 <= dst_idx < len(mbeats)):
                    return
                src, dst = mbeats[src_idx], mbeats[dst_idx]
                if not is_step_non_blocking(src):
                    return
                extra_cues = list(src.cues)
                if isinstance(src.anchor, (WalkAction, RawCommand)):
                    extra_cues.append(replace(src.anchor, blocking=False))
                mbeats[dst_idx] = replace(dst, cues=(*dst.cues, *extra_cues))
                mbeats.pop(src_idx)
                segs[cut_idx] = replace(mid_cut, beats=tuple(mbeats))
            else:
                if not (0 <= src_idx < len(segs) and 0 <= dst_idx < len(segs)):
                    return
                src, dst = segs[src_idx], segs[dst_idx]
                if not isinstance(src, Beat) or not isinstance(dst, Beat) or not is_step_non_blocking(src):
                    return
                extra_cues = list(src.cues)
                if isinstance(src.anchor, (WalkAction, RawCommand)):
                    extra_cues.append(replace(src.anchor, blocking=False))
                segs[dst_idx] = replace(dst, cues=(*dst.cues, *extra_cues))
                segs.pop(src_idx)
            self._selected_beat = dst_idx if dst_idx < src_idx else dst_idx - 1
            self._selected_cue = None
            self._replace_current_event(
                replace(ev, branches={**ev.branches, bid: replace(br, segments=tuple(segs))}),
                refresh_inspector=True,
            )
            return

        scenes = list(ev.scenes)
        beats = list(scenes[cut_idx].beats)
        if not (0 <= src_idx < len(beats) and 0 <= dst_idx < len(beats)):
            return
        src, dst = beats[src_idx], beats[dst_idx]
        if not is_step_non_blocking(src):
            return
        extra_cues = list(src.cues)
        if isinstance(src.anchor, (WalkAction, RawCommand)):
            extra_cues.append(replace(src.anchor, blocking=False))
        beats[dst_idx] = replace(dst, cues=(*dst.cues, *extra_cues))
        beats.pop(src_idx)
        scenes[cut_idx] = replace(scenes[cut_idx], beats=tuple(beats))
        self._selected_cut = cut_idx
        self._selected_beat = dst_idx if dst_idx < src_idx else dst_idx - 1
        self._selected_cue = None
        self._replace_current_event(replace(ev, scenes=tuple(scenes)), refresh_inspector=True)

    def _move_step(self, cut_idx: int, beat_idx: int, delta: int) -> None:
        ev = self.current_event()
        if ev is None or delta == 0:
            return
        if self._branch_stack:
            bid = self._branch_stack[-1][0]
            br = ev.branches.get(bid)
            if br is None:
                return
            segs = list(br.segments)
            if 0 <= cut_idx < len(segs) and isinstance(segs[cut_idx], SceneCut):
                mid_cut = segs[cut_idx]
                assert isinstance(mid_cut, SceneCut)
                mbeats = list(mid_cut.beats)
                target = max(0, min(len(mbeats) - 1, beat_idx + delta))
                if target == beat_idx:
                    return
                item = mbeats.pop(beat_idx)
                mbeats.insert(target, item)
                segs[cut_idx] = replace(mid_cut, beats=tuple(mbeats))
            else:
                target = max(0, min(len(segs) - 1, beat_idx + delta))
                if target == beat_idx:
                    return
                item = segs.pop(beat_idx)
                segs.insert(target, item)
            self._selected_beat = target
            self._replace_current_event(
                replace(ev, branches={**ev.branches, bid: replace(br, segments=tuple(segs))}),
                refresh_inspector=True,
            )
            return

        scenes = list(ev.scenes)
        beats = list(scenes[cut_idx].beats)
        target = max(0, min(len(beats) - 1, beat_idx + delta))
        if target == beat_idx:
            return
        item = beats.pop(beat_idx)
        beats.insert(target, item)
        scenes[cut_idx] = replace(scenes[cut_idx], beats=tuple(beats))
        self._selected_cut = cut_idx
        self._selected_beat = target
        self._replace_current_event(replace(ev, scenes=tuple(scenes)), refresh_inspector=True)

    def _duplicate_step(self, cut_idx: int, beat_idx: int) -> None:
        ev = self.current_event()
        if ev is None:
            return
        self._selected_cut, self._selected_beat = cut_idx, beat_idx
        src = self._current_step_obj(ev)
        if src is None:
            return
        dup = replace(src, id=str(uuid.uuid4()))
        self._insert_step(dup)

    def _delete_step(self, cut_idx: int, beat_idx: int) -> None:
        ev = self.current_event()
        if ev is None:
            return
        if self._branch_stack:
            bid = self._branch_stack[-1][0]
            br = ev.branches.get(bid)
            if br is None:
                return
            segs = list(br.segments)
            if 0 <= cut_idx < len(segs) and isinstance(segs[cut_idx], SceneCut):
                mid_cut = segs[cut_idx]
                assert isinstance(mid_cut, SceneCut)
                if not (0 <= beat_idx < len(mid_cut.beats)):
                    return
                mbeats = tuple(b for i, b in enumerate(mid_cut.beats) if i != beat_idx)
                segs[cut_idx] = replace(mid_cut, beats=mbeats)
                self._selected_beat = min(beat_idx, len(mbeats) - 1)
                self._selected_cue = None
                if self._selected_beat < 0:
                    self._selection_kind = "scene"
                self._replace_current_event(
                    replace(ev, branches={**ev.branches, bid: replace(br, segments=tuple(segs))}),
                    refresh_inspector=True,
                )
                return
            if not (0 <= beat_idx < len(segs)):
                return
            rem_segs = tuple(s for i, s in enumerate(segs) if i != beat_idx)
            self._selected_beat = min(beat_idx, len(rem_segs) - 1)
            self._selected_cue = None
            self._replace_current_event(
                replace(ev, branches={**ev.branches, bid: replace(br, segments=rem_segs)}),
                refresh_inspector=True,
            )
            return

        scenes = list(ev.scenes)
        beats = tuple(b for i, b in enumerate(scenes[cut_idx].beats) if i != beat_idx)
        scenes[cut_idx] = replace(scenes[cut_idx], beats=beats)
        self._selected_cut = cut_idx
        self._selected_beat = min(beat_idx, len(beats) - 1)
        self._selected_cue = None
        if self._selected_beat < 0:
            self._selection_kind = "scene"
        self._replace_current_event(replace(ev, scenes=tuple(scenes)), refresh_inspector=True)

    def _select_scene(self, cut_idx: int) -> None:
        self._playback_paused_on_choice = False
        self._selection_kind = "scene"
        self._selected_cut = max(0, cut_idx)
        self._selected_cue = None
        self._aftermath_branch_id = None
        self._sync_ui_after_edit(reload_map=True, refresh_inspector=True)
        if not self._branch_stack and self._current_step in (1, 3):
            self.playback.set_cursor(self._selected_cut, -1, 0)
            self.canvas.fit_to_frame(self.playback.current_frame())
        self._sync_dialogue_overlay_visibility()

    def _select_step(self, cut_idx: int, beat_idx: int) -> None:
        self._playback_paused_on_choice = False
        self._selection_kind = "step"
        if self._branch_stack:
            self._selected_cut = cut_idx
        elif cut_idx >= 0:
            self._selected_cut = cut_idx
        self._selected_beat = beat_idx
        self._selected_cue = None
        self._aftermath_branch_id = None
        if self._layout_mode == "compact":
            self.action_poses_step.compact_edit_btn.setChecked(True)
            self.action_poses_step.compact_bottom_stack.setCurrentIndex(1)
        self._sync_ui_after_edit(reload_map=True, refresh_inspector=True)
        if not self._branch_stack and self._current_step == 3:
            self.playback.set_cursor(self._selected_cut, self._selected_beat, 0)
        step = self._current_step_obj()
        if step is not None and isinstance(step.anchor, WalkAction):
            self.canvas.set_walk_editor_state(step.anchor.actor, step.anchor.waypoints, step.anchor.final_facing)
        self._sync_dialogue_overlay_visibility()

    def _select_cue(self, cut_idx: int, beat_idx: int, cue_idx: int) -> None:
        self._selection_kind = "step"
        if self._branch_stack:
            self._selected_cut = cut_idx
        elif cut_idx >= 0:
            self._selected_cut = cut_idx
        self._selected_beat = beat_idx
        self._selected_cue = cue_idx
        self._aftermath_branch_id = None
        if self._layout_mode == "compact":
            self.action_poses_step.compact_edit_btn.setChecked(True)
            self.action_poses_step.compact_bottom_stack.setCurrentIndex(1)
        self._sync_ui_after_edit(reload_map=False, refresh_inspector=True)

    def _select_quick_option(self, cut_idx: int, beat_idx: int, opt_idx: int) -> None:
        self._selection_kind = "step"
        if self._branch_stack:
            self._selected_cut = cut_idx
        elif cut_idx >= 0:
            self._selected_cut = cut_idx
        self._selected_beat = beat_idx
        self._selected_cue = None
        ev = self.current_event()
        step = self._current_step_obj(ev)
        if step is not None:
            self.inspector.inspect_step(step, quick_option_index=opt_idx)
        self._refresh_storyboard()

    def _select_aftermath(self) -> None:
        self._selection_kind = "aftermath"
        self._selected_cue = None
        self._aftermath_branch_id = None
        self.set_current_step(4)

    def _select_branch_aftermath(self, branch_id: str) -> None:
        ev = self.current_event()
        if ev is None or branch_id not in ev.branches:
            return
        self._selection_kind = "branch_aftermath"
        self._selected_cue = None
        self._aftermath_branch_id = branch_id
        self.set_current_step(4)

    def _on_inspector_back_requested(self) -> None:
        if self._selection_kind == "branch_aftermath":
            self._aftermath_branch_id = None
            self._selection_kind = "step" if self._selected_beat >= 0 else "scene"
            self._sync_ui_after_edit(reload_map=False, refresh_inspector=True)
            return
        self._select_step(self._selected_cut, self._selected_beat)

    def _select_story_notes(self) -> None:
        self._selection_kind = "notes"
        self._selected_cue = None
        self._aftermath_branch_id = None
        self.set_current_step(0)
        if not self.when_where_step.notes_toggle_btn.isChecked():
            self.when_where_step.notes_toggle_btn.click()
        self.when_where_step.premise_edit.setFocus()

    def _enter_branch(self, branch_id: str, label_text: str) -> None:
        ev = self.current_event()
        if ev is None or branch_id not in ev.branches:
            return
        if len(self._branch_stack) < 2:
            self._branch_stack.append((branch_id, label_text or branch_id))
        else:
            self._branch_stack[-1] = (branch_id, label_text or branch_id)
        br = ev.branches[branch_id]
        if br.segments and isinstance(br.segments[0], SceneCut):
            self._selected_cut = 0
            self._selected_beat = -1
            self._selection_kind = "scene"
        elif br.segments:
            self._selected_cut = -1
            self._selected_beat = 0
            self._selection_kind = "step"
        else:
            self._selected_cut = -1
            self._selected_beat = -1
            self._selection_kind = "branch_aftermath"
            self._aftermath_branch_id = branch_id
        self._selected_cue = None
        self._sync_ui_after_edit(reload_map=True, refresh_inspector=True)

    def _pop_branch_breadcrumb(self, keep_depth: int) -> None:
        self._branch_stack = self._branch_stack[: max(0, keep_depth)]
        self._selected_cue = None
        self._aftermath_branch_id = None
        ev = self.current_event()
        if not self._branch_stack and ev is not None:
            self._selected_cut = max(0, min(max(0, self._selected_cut), max(0, len(ev.scenes) - 1)))
            self._selected_beat = 0 if (ev.scenes and ev.scenes[self._selected_cut].beats) else -1
            self._selection_kind = "step" if self._selected_beat >= 0 else "scene"
        self._sync_ui_after_edit(reload_map=True, refresh_inspector=True)

    # ---- Live StageCanvas Direct Manipulation ----

    def _sync_stage_tool_banner(self) -> None:
        tool = self.canvas.active_tool
        if self._current_step != 3 or tool == "select":
            if self._walk_auto_grid:
                self._walk_auto_grid = False
                self.canvas.set_collision_overlay_visible(self._step4_walkable_tiles)
                self.canvas.set_grid_visible(self._step4_walkable_tiles)
            self.action_poses_step.set_active_tool_banner("")
            return

        if tool == "walk":
            if not self._step4_walkable_tiles:
                self._walk_auto_grid = True
                self.canvas.set_collision_overlay_visible(True)
            who = self._actor_display_name(self._selected_actor_id or "$npc")
            self.action_poses_step.set_active_tool_banner(
                f"Click walkable tiles to add path stops for {who} · Drag stops to adjust",
                done_visible=True,
            )
            return

        if self._walk_auto_grid:
            self._walk_auto_grid = False
            self.canvas.set_collision_overlay_visible(self._step4_walkable_tiles)
            self.canvas.set_grid_visible(self._step4_walkable_tiles)

        if tool == "camera":
            if self.canvas.camera_pan_mode:
                self.action_poses_step.set_active_tool_banner(
                    "Camera pan: click the map to set pan destination",
                    done_visible=True,
                    action_buttons=(("camera_snap", "Snap instead"),),
                )
            else:
                self.action_poses_step.set_active_tool_banner(
                    "Camera snap: click the map to center camera",
                    done_visible=True,
                    action_buttons=(("camera_pan", "Pan smoothly"),),
                )
            return

        if tool == "prop":
            stamp = self.canvas.active_prop_stamp()
            lbl = str(stamp.get("label") or stamp.get("preset") or "prop").replace("_", " ").strip()
            self.action_poses_step.set_active_tool_banner(
                f"Click the map to place {lbl} · Drag existing props to move",
                done_visible=True,
            )

    def _on_stage_tool_banner_done(self) -> None:
        self.canvas.set_camera_pan_mode(False)
        self.canvas.set_tool("select")
        self._sync_stage_tool_banner()

    def _on_stage_tool_banner_action(self, action_key: str) -> None:
        if action_key == "camera_snap":
            self.canvas.set_camera_pan_mode(False)
            if hasattr(self.inspector, "cam_snap_btn"):
                with QSignalBlocker(self.inspector.cam_snap_btn), QSignalBlocker(self.inspector.cam_pan_btn):
                    self.inspector.cam_snap_btn.setChecked(True)
                    self.inspector.cam_pan_btn.setChecked(False)
        elif action_key == "camera_pan":
            self.canvas.set_camera_pan_mode(True)
            if hasattr(self.inspector, "cam_pan_btn"):
                with QSignalBlocker(self.inspector.cam_snap_btn), QSignalBlocker(self.inspector.cam_pan_btn):
                    self.inspector.cam_pan_btn.setChecked(True)
                    self.inspector.cam_snap_btn.setChecked(False)
        self._sync_stage_tool_banner()

    def _on_canvas_tool_changed(self, tool: str) -> None:
        self.action_poses_step.set_active_tool(tool)
        if self._current_step == 1:
            self.cast_stage_step.set_mode("camera" if tool == "camera" else "place")
        if tool == "walk":
            step = self._current_step_obj()
            if step is not None and isinstance(step.anchor, WalkAction):
                self.canvas.set_walk_editor_state(step.anchor.actor, step.anchor.waypoints, step.anchor.final_facing)
            elif step is not None and self._selected_cue is not None and 0 <= self._selected_cue < len(step.cues):
                cue = step.cues[self._selected_cue]
                if isinstance(cue, WalkAction):
                    self.canvas.set_walk_editor_state(cue.actor, cue.waypoints, cue.final_facing)
        self._sync_stage_tool_banner()

    def _on_canvas_actor_selected(self, actor_id: str) -> None:
        self._selected_actor_id = actor_id or ""
        if self._current_step == 1:
            self.cast_stage_step.select_actor(self._selected_actor_id)
        ev = self.current_event()
        if ev is not None:
            self._sync_action_poses_chrome(ev)
        self._emit_context_changed()

    def select_cast_actor(self, actor_id: str) -> None:
        self._selected_actor_id = actor_id
        self.canvas.select_actor_by_id(actor_id)
        if self._current_step == 1:
            self.cast_stage_step.select_actor(actor_id)
        ev = self.current_event()
        if ev is not None:
            self._sync_action_poses_chrome(ev)
        self._emit_context_changed()

    def _jump_to_selected_actor_pose(self) -> None:
        """Jump straight to pose/animation editing for the selected stage character."""
        ev = self.current_event()
        if ev is None:
            return
        actor = self._selected_actor_id or "$npc"
        step = self._current_step_obj(ev)
        if step is not None:
            existing_idx = next(
                (i for i, c in enumerate(step.cues) if isinstance(c, SpriteAction) and c.actor == actor),
                -1,
            )
            if existing_idx >= 0:
                self._select_cue(self._selected_cut, self._selected_beat, existing_idx)
                return
            pose_cue = SpriteAction(
                id=str(uuid.uuid4()),
                mode="pose",
                actor=actor,
                frame=101 if actor == "farmer" else 16,
            )
            updated = replace(step, cues=(*step.cues, pose_cue))
            self._selected_cue = len(updated.cues) - 1
            if self._layout_mode == "compact":
                self.action_poses_step.compact_edit_btn.setChecked(True)
                self.action_poses_step.compact_bottom_stack.setCurrentIndex(1)
            self._replace_current_event(
                self._set_step_at(ev, self._selected_cut, self._selected_beat, updated),
                refresh_inspector=True,
            )
            return
        self.quick_add_step("pose")

    def set_selected_actor_facing(self, facing: int) -> None:
        """1-click facing rotation updating opening cast cleanly."""
        ev = self.current_event()
        if ev is None:
            return
        aid = self._selected_actor_id or "$npc"
        cut = self._resolve_scene_at(ev, self._selected_cut)
        if cut is None:
            return
        actors = list(cut.actors)
        found = False
        for i, act in enumerate(actors):
            if act.actor_id == aid:
                actors[i] = replace(act, facing=int(facing) % 4)
                found = True
                break
        if not found:
            return
        self._replace_current_event(
            self._replace_scene_at(ev, self._selected_cut, replace(cut, actors=tuple(actors))),
            refresh_active_step=(self._current_step != 1),
        )
        if self._current_step == 1:
            self.cast_stage_step.select_actor(aid)

    def _quick_add_cast_dialog(self) -> None:
        ev = self.current_event()
        if ev is None:
            return
        cut = self._resolve_scene_at(ev, self._selected_cut)
        if cut is None or len(cut.actors) >= MAX_ACTORS_PER_CUT:
            return
        existing = {a.actor_id for a in cut.actors}
        options = [
            (lbl, aid)
            for lbl, aid in self._all_actor_options()
            if aid not in existing and not aid.startswith("temp:")
        ]
        if not options:
            return
        portraits = dict(self._portraits_qimg)
        if self._game_root is not None:
            try:
                cr = game_content_root(self._game_root)
            except (XnbError, OSError, ValueError):
                cr = None
            if cr is not None:
                for _lbl, aid in options:
                    if aid not in portraits and aid not in ("$npc", "farmer"):
                        _sp_q, _sp_pil, pt_q = self._load_vanilla_actor_art(cr, aid)
                        if pt_q is not None:
                            portraits[aid] = pt_q
        dlg = VillagerPickerDialog(options, portraits=portraits, parent=self)
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        chosen = dlg.selected_actor_id() if accepted else None
        dlg.deleteLater()
        if not accepted or not chosen:
            return
        bx = cut.actors[0].x + 2 if cut.actors else 12
        by = cut.actors[0].y if cut.actors else 12
        new_act = ActorPlacement(id=str(uuid.uuid4()), actor_id=chosen, x=bx, y=by, facing=2)
        self._selected_actor_id = chosen
        self._replace_current_event(
            self._replace_scene_at(ev, self._selected_cut, replace(cut, actors=(*cut.actors, new_act))),
            refresh_inspector=True,
            refresh_active_step=True,
        )

    def _on_canvas_actor_moved(self, actor_id: str, x: int, y: int) -> None:
        ev = self.current_event()
        if ev is None:
            return
        cut = self._resolve_scene_at(ev, self._selected_cut)
        if cut is None:
            return
        actors = [
            replace(a, x=int(x), y=int(y), offstage=False) if a.actor_id == actor_id else a
            for a in cut.actors
        ]
        self._replace_current_event(
            self._replace_scene_at(ev, self._selected_cut, replace(cut, actors=tuple(actors))),
            push_undo=not self._in_gesture(),
            refresh_active_step=False,
        )
        if self._current_step == 1:
            self._update_step2_cast_row_coords(actor_id, int(x), int(y))

    def _update_step2_cast_row_coords(self, actor_id: str, x: int, y: int) -> None:
        disp = self._actor_display_name(actor_id)
        for row in range(self.cast_stage_step.cast_list.count()):
            item = self.cast_stage_step.cast_list.item(row)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == actor_id:
                item.setText(f"{disp} · ({x}, {y})")
                item.setToolTip(f"{disp} at ({x}, {y})")
                break

    def _on_canvas_actor_offset(self, actor_id: str, dx_px: int, dy_px: int) -> None:
        ev = self.current_event()
        if ev is None:
            return
        cut = self._resolve_scene_at(ev, self._selected_cut)
        if cut is None:
            return
        actors = [
            replace(a, pixel_offset=(int(dx_px), int(dy_px))) if a.actor_id == actor_id else a
            for a in cut.actors
        ]
        self._replace_current_event(
            self._replace_scene_at(ev, self._selected_cut, replace(cut, actors=tuple(actors))),
            push_undo=not self._in_gesture(),
            refresh_active_step=False,
        )

    def _on_canvas_walk_edited(self, actor_id: str, waypoints_obj: Any, final_facing: Any) -> None:
        ev = self.current_event()
        if ev is None:
            return
        wps = tuple(waypoints_obj) if waypoints_obj else ()
        facing = int(final_facing) if final_facing in (0, 1, 2, 3) else None
        step = self._current_step_obj(ev)
        if step is not None and isinstance(step.anchor, WalkAction):
            new_walk = replace(step.anchor, actor=actor_id or step.anchor.actor, waypoints=wps, final_facing=facing)
            updated_step = replace(step, anchor=new_walk)
            self._replace_current_event(
                self._set_step_at(ev, self._selected_cut, self._selected_beat, updated_step),
                refresh_inspector=True,
            )
            return
        if step is not None and self._selected_cue is not None and 0 <= self._selected_cue < len(step.cues):
            c = step.cues[self._selected_cue]
            if isinstance(c, WalkAction):
                cues = list(step.cues)
                cues[self._selected_cue] = replace(c, actor=actor_id or c.actor, waypoints=wps, final_facing=facing)
                self._replace_current_event(
                    self._set_step_at(ev, self._selected_cut, self._selected_beat, replace(step, cues=tuple(cues))),
                    refresh_inspector=True,
                )
                return
        new_step = Beat(
            id=str(uuid.uuid4()),
            anchor=WalkAction(id=str(uuid.uuid4()), blocking=True, actor=actor_id or "$npc", waypoints=wps, final_facing=facing),
        )
        self._insert_step(new_step)

    def _on_canvas_camera_changed(self, payload: dict[str, Any]) -> None:
        ev = self.current_event()
        if ev is None or not isinstance(payload, dict):
            return
        mode = payload.get("mode")
        if mode == "snap_tile":
            step = self._current_step_obj(ev)
            if (
                self._current_step == 3
                and step is not None
                and self._selected_cue is not None
                and 0 <= self._selected_cue < len(step.cues)
                and isinstance(step.cues[self._selected_cue], CameraAction)
            ):
                old_cam = step.cues[self._selected_cue]
                assert isinstance(old_cam, CameraAction)
                cues = list(step.cues)
                cues[self._selected_cue] = replace(
                    old_cam,
                    mode="snap_tile",
                    actor=None,
                    x=float(payload.get("x", old_cam.x)),
                    y=float(payload.get("y", old_cam.y)),
                    clamp=bool(payload.get("clamp", old_cam.clamp)),
                )
                self._replace_current_event(
                    self._set_step_at(ev, self._selected_cut, self._selected_beat, replace(step, cues=tuple(cues))),
                    refresh_inspector=True,
                )
                return
            cut = self._resolve_scene_at(ev, self._selected_cut)
            if cut is None:
                return
            cam = CameraStart(
                mode="tile",
                x=int(round(float(payload.get("x", cut.camera_start.x)))),
                y=int(round(float(payload.get("y", cut.camera_start.y)))),
                clamp=bool(payload.get("clamp", True)),
            )
            self._replace_current_event(
                self._replace_scene_at(ev, self._selected_cut, replace(cut, camera_start=cam)),
                refresh_active_step=False,
            )
        elif mode == "pan_to_tile":
            step = self._current_step_obj(ev)
            pv = payload.get("pan_velocity")
            cam_cue = CameraAction(
                id=str(uuid.uuid4()),
                mode="pan_to_tile",
                x=float(payload.get("x", 0)),
                y=float(payload.get("y", 0)),
                duration_ms=int(payload.get("duration_ms", 3000)),
                pan_velocity=(int(pv[0]), int(pv[1])) if pv else None,
            )
            if step is not None:
                cues = list(step.cues)
                existing_idx = next((i for i, c in enumerate(cues) if isinstance(c, CameraAction)), -1)
                if existing_idx >= 0:
                    cues[existing_idx] = replace(cam_cue, id=cues[existing_idx].id)
                else:
                    cues.append(cam_cue)
                self._replace_current_event(
                    self._set_step_at(ev, self._selected_cut, self._selected_beat, replace(step, cues=tuple(cues))),
                    refresh_inspector=True,
                )

    def _on_canvas_prop_placed(self, x: float, y: float, payload: dict[str, Any]) -> None:
        ev = self.current_event()
        if ev is None or not isinstance(payload, dict):
            return
        nx = round(float(x), 2)
        ny = round(float(y), 2)

        # B4 fix: dragging an existing prop updates its coordinates in-place with zero duplicate cues
        if payload.get("moved"):
            inst_id = str(payload.get("instance_id") or "")
            if not inst_id:
                return
            cut = self._resolve_scene_at(ev, self._selected_cut)
            if cut is not None:
                for idx, ip in enumerate(cut.initial_props):
                    if inst_id in (ip.instance_id, f"init_prop_{idx}"):
                        props_list = list(cut.initial_props)
                        props_list[idx] = replace(ip, x=nx, y=ny)
                        self._replace_current_event(
                            self._replace_scene_at(ev, self._selected_cut, replace(cut, initial_props=tuple(props_list))),
                            push_undo=not self._in_gesture(),
                            refresh_inspector=False,
                            refresh_active_step=(self._current_step == 1),
                        )
                        return

            # Search current beat first, then all beats in the active scene
            cur_step = self._current_step_obj(ev)
            search_targets: list[tuple[int, int, Beat]] = []
            if cur_step is not None:
                search_targets.append((self._selected_cut, self._selected_beat, cur_step))
            if cut is not None and not self._branch_stack:
                for b_idx, b in enumerate(cut.beats):
                    if b_idx != self._selected_beat:
                        search_targets.append((self._selected_cut, b_idx, b))

            for c_idx, b_idx, beat in search_targets:
                for k_idx, cue in enumerate(beat.cues):
                    if isinstance(cue, PropAction) and inst_id in (
                        cue.instance_id,
                        cue.id,
                        f"{beat.id}_{cue.id}",
                        f"fx_{beat.id}_{cue.id}",
                    ):
                        cues = list(beat.cues)
                        cues[k_idx] = replace(cue, x=nx, y=ny)
                        self._replace_current_event(
                            self._set_step_at(ev, c_idx, b_idx, replace(beat, cues=tuple(cues))),
                            push_undo=not self._in_gesture(),
                            refresh_inspector=False,
                            refresh_active_step=False,
                        )
                        return
            return

        step = self._current_step_obj(ev)
        mode = cast(Any, str(payload.get("mode", "fx_preset")))
        preset = cast(Any, str(payload.get("preset", "sparkles")))
        iid = str(payload.get("instance_id") or "") or f"prop_{uuid.uuid4().hex[:6]}"
        prop_cue = PropAction(
            id=str(uuid.uuid4()),
            mode=mode,
            preset=preset,
            prop_asset_id=payload.get("prop_asset_id"),
            temp_actor_id=payload.get("temp_actor_id"),
            item_id=payload.get("item_id"),
            big_craftable_id=payload.get("big_craftable_id"),
            light_radius=int(payload.get("light_radius", 4) or 4),
            instance_id=iid,
            x=nx,
            y=ny,
        )
        if step is not None:
            updated = replace(step, cues=(*step.cues, prop_cue))
            self._replace_current_event(
                self._set_step_at(ev, self._selected_cut, self._selected_beat, updated),
                refresh_inspector=True,
            )
        else:
            self._insert_step(Beat(id=str(uuid.uuid4()), cues=(prop_cue,)))

    def _on_canvas_tile_context(self, tx: int, ty: int, global_pos: Any) -> None:
        aid = self._selected_actor_id or "$npc"
        who = self._actor_display_name(aid)
        menu = QMenu(self)
        menu.addAction(f"Place {who} at ({tx}, {ty})", lambda: self._on_canvas_actor_moved(aid, tx, ty))
        if self._current_step == 3:
            menu.addAction(
                f"Walk {who} to ({tx}, {ty})",
                lambda: self._insert_step(
                    Beat(id=str(uuid.uuid4()), anchor=WalkAction(id=str(uuid.uuid4()), blocking=True, actor=aid, waypoints=(Waypoint(x=tx, y=ty),)))
                ),
            )
            menu.addAction(
                f"Place Sparkles at ({tx}, {ty})",
                lambda: self._on_canvas_prop_placed(float(tx), float(ty), {"mode": "fx_preset", "preset": "sparkles"}),
            )
        menu.addAction(
            f"Center Camera on ({tx}, {ty})",
            lambda: self._on_canvas_camera_changed({"mode": "snap_tile", "x": tx, "y": ty, "clamp": True}),
        )
        menu.exec(global_pos if global_pos is not None else self.cursor().pos())

    def _in_gesture(self) -> bool:
        if self.window is not None and hasattr(self.window, "project_history"):
            return bool(self.window.project_history.gesture_open)
        return False

    def _on_canvas_gesture_started(self) -> None:
        if self.window is not None and hasattr(self.window, "project_history"):
            self.window.project_history.begin_gesture(("studio_stage", id(self)))
        else:
            self._push_undo_snapshot()

    def _on_canvas_gesture_finished(self) -> None:
        if self.window is not None and hasattr(self.window, "project_history"):
            self.window.project_history.end_gesture()

    def _on_canvas_map_loaded(self, _location: str) -> None:
        self.canvas.fit_to_frame(self.playback.current_frame())

    # ---- Top Bar & Inspector Callbacks ----

    def _on_title_changed(self, title: str) -> None:
        ev = self.current_event()
        if ev is not None and title != ev.name:
            self.when_where_step.event_title_label.setText(title or "Untitled event")
            self._replace_current_event(replace(ev, name=title), refresh_active_step=False)

    def _on_inspector_step_updated(self, new_step: Beat) -> None:
        ev = self.current_event()
        if ev is None:
            return
        self._replace_current_event(
            self._set_step_at(ev, self._selected_cut, self._selected_beat, new_step),
            refresh_inspector=False,
            refresh_active_step=(self._current_step != 3),
        )

    def _on_inspector_cue_updated(self, cue_idx: int, new_cue: Cue) -> None:
        ev = self.current_event()
        step = self._current_step_obj(ev)
        if ev is None or step is None or not (0 <= cue_idx < len(step.cues)):
            return
        cues = list(step.cues)
        cues[cue_idx] = new_cue
        self._replace_current_event(
            self._set_step_at(ev, self._selected_cut, self._selected_beat, replace(step, cues=tuple(cues))),
            refresh_inspector=False,
            refresh_active_step=(self._current_step != 3),
        )

    def _on_inspector_scene_updated(self, new_cut: SceneCut) -> None:
        ev = self.current_event()
        if ev is None:
            return
        if self._resolve_scene_at(ev, self._selected_cut) is None:
            return
        self._replace_current_event(
            self._replace_scene_at(ev, self._selected_cut, new_cut),
            refresh_inspector=False,
            refresh_active_step=(self._current_step != 3),
        )
        self._load_studio_artwork()

    def _on_branch_updated(self, branch_id: str, new_branch: ChoiceBranch) -> None:
        ev = self.current_event()
        if ev is None:
            return
        self._replace_current_event(
            replace(ev, branches={**ev.branches, branch_id: new_branch}),
            refresh_inspector=True,
        )

    def _on_branch_aftermath_updated(
        self,
        branch_id: str,
        end_behavior: EndBehavior,
        aftermath: EventAftermath,
    ) -> None:
        ev = self.current_event()
        if ev is None or branch_id not in ev.branches:
            return
        br = replace(ev.branches[branch_id], end_behavior=end_behavior, aftermath=aftermath)
        self._replace_current_event(
            replace(ev, branches={**ev.branches, branch_id: br}),
            refresh_inspector=False,
            refresh_active_step=(self._current_step != 4),
        )

    def _on_pick_end_tile_requested(self, target_panel: Any = None) -> None:
        self._picking_end_tile = True
        self._picking_end_tile_target = target_panel or self.aftermath_panel
        self.canvas.setCursor(Qt.CursorShape.CrossCursor)
        self.canvas.setFocus()

    def _on_jump_to_branch_aftermath(self) -> None:
        ev = self.current_event()
        if ev is None:
            return
        candidates = [(bid, br) for bid, br in ev.branches.items() if not br.rejoin] or list(ev.branches.items())
        if not candidates:
            return
        self._select_branch_aftermath(candidates[0][0])

    def _on_draw_pose_row_requested(self, new_row: int) -> None:
        actor = str(self.inspector.sprite_actor_combo.currentData() or "$npc")
        if self._sprite_paths.get(actor) is not None or self._sprites_pil.get(actor) is not None:
            return
        rows = max(5, int(new_row) + 1)
        doc = blank_painting("sprite", 64, rows * 32)
        dlg = PixelPainterDialog(
            doc,
            kind="sprite",
            title=f"Draw Pose Row {new_row + 1}",
            save_text="Save pose row",
            max_bytes=MAX_ARTWORK_BYTES,
            focus_row=max(4, int(new_row)),
            reference_frame=0,
            parent=self,
        )
        accepted = dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_png is not None
        png_bytes = dlg.result_png
        dlg.deleteLater()
        if not accepted or png_bytes is None:
            return
        safe_actor = _safe_asset_slug(actor, "npc")
        rel = f"event_assets/clips/{safe_actor}_poses.png"
        self._write_or_stage_asset(rel, png_bytes, self._project_root())
        try:
            with Image.open(io.BytesIO(png_bytes)) as im:
                rgba = im.convert("RGBA")
            self._sprites_pil[actor] = rgba
            q = image_from_pixels(rgba)
            if q is not None:
                self._sprites_qimg[actor] = q
        except OSError:
            pass
        self._on_sprite_sheet_updated(png_bytes, max(4, int(new_row)), f"Custom Row {max(4, int(new_row)) + 1}")

    def _on_script_line_clicked(self, beat_idx: int) -> None:
        ev = self.current_event()
        if ev is None or self._branch_stack:
            return
        if 0 <= self._selected_cut < len(ev.scenes) and 0 <= beat_idx < len(ev.scenes[self._selected_cut].beats):
            if self._selection_kind != "step" or self._selected_beat != beat_idx:
                self._select_step(self._selected_cut, beat_idx)

    def _on_branches_created(self, created: dict[str, ChoiceBranch]) -> None:
        ev = self.current_event()
        if ev is None or not created:
            return
        self._replace_current_event(
            replace(ev, branches={**ev.branches, **created}),
            refresh_inspector=False,
        )

    def _on_aftermath_updated(
        self,
        end_behavior: EndBehavior,
        aftermath: EventAftermath,
        skippable: bool,
        skip_after_intro: bool,
    ) -> None:
        ev = self.current_event()
        if ev is None:
            return
        self._replace_current_event(
            replace(
                ev,
                end_behavior=end_behavior,
                aftermath=aftermath,
                skippable=skippable,
                skip_after_intro=skip_after_intro,
            ),
            refresh_active_step=(self._current_step != 4),
        )

    def _on_notes_updated(self, notes: StoryNotes) -> None:
        ev = self.current_event()
        if ev is None:
            return
        self._replace_current_event(replace(ev, notes=notes), refresh_active_step=(self._current_step != 0))

    def _activate_walk_tool_for_current(self) -> None:
        step = self._current_step_obj()
        if step is not None and isinstance(step.anchor, WalkAction):
            self.canvas.set_walk_editor_state(step.anchor.actor, step.anchor.waypoints, step.anchor.final_facing)
        elif step is not None and self._selected_cue is not None and 0 <= self._selected_cue < len(step.cues):
            cue = step.cues[self._selected_cue]
            if isinstance(cue, WalkAction):
                self.canvas.set_walk_editor_state(cue.actor, cue.waypoints, cue.final_facing)
        self.canvas.set_tool("walk")
        self._sync_stage_tool_banner()

    def _activate_camera_tool_for_current(self) -> None:
        self.canvas.set_tool("camera")
        self._sync_stage_tool_banner()

    def _on_inspector_pick_camera_on_map(self, is_pan: bool) -> None:
        self.canvas.set_tool("camera")
        self.canvas.set_camera_pan_mode(bool(is_pan))
        self._sync_stage_tool_banner()

    def _on_edit_dialogue_in_step3_requested(self) -> None:
        ev = self.current_event()
        if ev is None:
            return
        target_cut = self._selected_cut
        target_beat = self._selected_beat
        target_branch = list(self._branch_stack)
        self._selected_cue = None
        self.set_current_step(2)
        self._branch_stack = target_branch
        self._selected_cut = target_cut
        self._selected_beat = target_beat
        self.dialogue_step.select_item(max(0, target_cut), target_beat, tuple(target_branch))

    def _on_inspector_prop_stamp_changed(self, stamp: dict[str, Any]) -> None:
        if not isinstance(stamp, dict):
            return
        self.canvas.set_active_prop_stamp(stamp)
        if (
            self._loading
            or self._syncing
            or getattr(self.inspector, "_loading", False)
            or self._current_step != 3
        ):
            return
        self.canvas.set_tool("prop")
        self._sync_stage_tool_banner()

    def _on_pose_preview_requested(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            return
        if payload.get("kind") == "clear":
            self.canvas.clear_preview_pose()
        elif payload.get("kind") == "frame":
            self.canvas.set_preview_pose(
                str(payload.get("actor", "$npc")),
                int(payload.get("frame", 0)),
                flip=bool(payload.get("flip", False)),
            )

    def _on_clip_saved(self, clip: AnimationClip) -> None:
        existing_idx = next((i for i, c in enumerate(self._assets.clips) if c.id == clip.id), -1)
        if existing_idx >= 0:
            clips = list(self._assets.clips)
            clips[existing_idx] = clip
            self._assets = replace(self._assets, clips=tuple(clips))
        else:
            self._assets = replace(self._assets, clips=(*self._assets.clips, clip))
        self._sync_ribbon_and_header()
        self._emit_mutation()
        self._emit_context_changed()

    def _on_prop_asset_created(self, prop: PropAsset, png_bytes: bytes) -> None:
        proj_root = self._project_root()
        if prop.texture_ref and isinstance(prop.texture_ref, str) and png_bytes:
            self._write_or_stage_asset(prop.texture_ref, png_bytes, proj_root)
        self._assets = replace(self._assets, props=(*self._assets.props, prop))
        self._load_studio_artwork()
        self._sync_ribbon_and_header()
        self._emit_mutation()
        self._emit_context_changed()

    def _on_prop_asset_updated(self, prop: PropAsset) -> None:
        if not isinstance(prop, PropAsset):
            return
        self._assets = replace(
            self._assets,
            props=tuple(prop if p.id == prop.id else p for p in self._assets.props),
        )
        self._sync_ui_after_edit(refresh_inspector=False)
        self._emit_mutation()

    def _on_temp_actor_created(self, actor: TempActorSheet, sprite_bytes: bytes, portrait_bytes: Any) -> None:
        proj_root = self._project_root()
        if isinstance(actor.sprite_ref, str) and sprite_bytes:
            self._write_or_stage_asset(actor.sprite_ref, sprite_bytes, proj_root)
        if isinstance(actor.portrait_ref, str) and portrait_bytes:
            self._write_or_stage_asset(actor.portrait_ref, portrait_bytes, proj_root)
        self._assets = replace(self._assets, temp_actors=(*self._assets.temp_actors, actor))
        self._load_studio_artwork()
        self._sync_ribbon_and_header()
        self._emit_mutation()
        self._emit_context_changed()

    def _on_sprite_sheet_updated(self, png_bytes: bytes, new_row: int, row_label: str) -> None:
        labels = {**self._assets.sprite_row_labels, new_row: row_label}
        self._assets = replace(self._assets, sprite_row_labels=labels)
        self._load_studio_artwork()
        self._emit_mutation()

    def _on_animation_studio_sprite_updated(self, actor: str, png_bytes: bytes, new_row: int, row_label: str) -> None:
        proj_root = self._project_root()
        if png_bytes:
            sprite_path = self._resolve_clip_sprite_path(actor, proj_root)
            if sprite_path is not None:
                sprite_path.parent.mkdir(parents=True, exist_ok=True)
                sprite_path.write_bytes(png_bytes)
                self._sprite_paths[actor] = sprite_path
            else:
                safe_actor = _safe_asset_slug(actor, "npc")
                self._write_or_stage_asset(f"event_assets/clips/{safe_actor}_poses.png", png_bytes, proj_root)
            try:
                with Image.open(io.BytesIO(png_bytes)) as im:
                    rgba = im.convert("RGBA")
                self._sprites_pil[actor] = rgba
                q = image_from_pixels(rgba)
                if q is not None:
                    self._sprites_qimg[actor] = q
            except OSError:
                pass
        self._on_sprite_sheet_updated(png_bytes, new_row, row_label)

    def _asset_description_for_ai(self, kind: str, asset_id: str) -> str:
        if kind == "clip":
            c = self._assets.get_clip(asset_id)
            return (c.placeholder_description or c.name) if c is not None else ""
        if kind in ("outfit", "outfit_portrait"):
            o = self._assets.get_outfit(asset_id)
            return (o.placeholder_description or o.name) if o is not None else ""
        if kind == "prop":
            p = self._assets.get_prop(asset_id)
            return (p.placeholder_description or p.name) if p is not None else ""
        if kind == "temp_actor":
            t = self._assets.get_temp_actor(asset_id)
            return (t.placeholder_description or t.display_name or t.name) if t is not None else ""
        if kind == "cutscene_map":
            m = self._assets.get_cutscene_map(asset_id)
            return (m.placeholder_description or m.name) if m is not None else ""
        return ""

    def _request_event_artwork_generation(self, kind: str, asset_id: str) -> None:
        desc = self._asset_description_for_ai(kind, asset_id)
        self.generateEventArtworkRequested.emit(kind, asset_id, desc)

    def _delete_event_asset(self, kind: str, asset_id: str) -> bool:
        if not asset_id:
            return False
        self._push_undo_snapshot()
        if kind == "clip":
            self._assets = replace(self._assets, clips=tuple(c for c in self._assets.clips if c.id != asset_id))
        elif kind == "outfit":
            self._assets = replace(self._assets, outfits=tuple(o for o in self._assets.outfits if o.id != asset_id))
        elif kind == "prop":
            self._assets = replace(self._assets, props=tuple(p for p in self._assets.props if p.id != asset_id))
        elif kind == "temp_actor":
            self._assets = replace(self._assets, temp_actors=tuple(t for t in self._assets.temp_actors if t.id != asset_id))
        elif kind == "cutscene_map":
            self._assets = replace(self._assets, cutscene_maps=tuple(m for m in self._assets.cutscene_maps if m.id != asset_id))
        else:
            return False
        if self._selected_asset_id == asset_id:
            self._selected_asset_kind = None
            self._selected_asset_id = None
        self._load_studio_artwork()
        self._recompute_all_readiness()
        self._sync_ui_after_edit(refresh_inspector=True, refresh_active_step=True)
        self._emit_mutation()
        self._emit_context_changed()
        return True

    def open_animation_studio(
        self,
        *,
        actor_id: str = "",
        clip_id: str | None = None,
        art_brief: str = "",
        parent_widget: QWidget | None = None,
    ) -> AnimationClip | None:
        """Open the spacious 2-column AnimationStudioDialog (840x580) and persist/apply the saved clip."""
        clip = self._assets.get_clip(clip_id) if clip_id else None
        actor = (clip.target_actor if clip is not None else "") or actor_id or self._selected_actor_id or "$npc"

        initial_action: SpriteAction | None = None
        ev = self.current_event()
        step = self._current_step_obj(ev) if ev is not None else None
        if clip is None and step is not None and self._selected_cue is not None and 0 <= self._selected_cue < len(step.cues):
            cur_cue = step.cues[self._selected_cue]
            if isinstance(cur_cue, SpriteAction) and cur_cue.actor == actor:
                initial_action = cur_cue

        brief = (art_brief or "").strip() or (clip.placeholder_description if clip is not None else "")
        dlg = AnimationStudioDialog(
            actor=actor,
            actor_name=self._actor_display_name(actor),
            actor_choices=self._all_actor_options(),
            assets=self._assets,
            sprite_image=self._sprites_pil.get(actor),
            sprite_path=self._sprite_paths.get(actor),
            project_root=self._project_root(),
            game_root=self._game_root,
            farmer_gender=self.canvas.farmer_gender,
            initial_clip=clip,
            initial_action=initial_action,
            art_brief=brief,
            parent=parent_widget or self,
        )
        dlg.spriteSheetUpdated.connect(
            lambda png_b, row, lbl, a=actor: self._on_animation_studio_sprite_updated(a, png_b, row, lbl)
        )
        dlg.createOutfitRequested.connect(self._open_paint_outfit_dialog)
        dlg.outfitSelected.connect(
            lambda oid, a=actor: self._on_inspector_outfit_selected(a, str(oid or ""))
        )
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        saved_clip = dlg.result_clip() if accepted else None
        apply_req = dlg.apply_requested() if accepted else False
        action = dlg.result_sprite_action() if (accepted and apply_req) else None
        dlg.dispose()
        dlg.deleteLater()

        if not accepted or saved_clip is None:
            return None

        self._push_undo_snapshot()
        saved_clip = replace(saved_clip, placeholder=False if saved_clip.steps else saved_clip.placeholder)
        existing_idx = next((i for i, c in enumerate(self._assets.clips) if c.id == saved_clip.id), -1)
        if existing_idx >= 0:
            clips = list(self._assets.clips)
            clips[existing_idx] = saved_clip
            self._assets = replace(self._assets, clips=tuple(clips))
        else:
            self._assets = replace(self._assets, clips=(*self._assets.clips, saved_clip))

        self._selected_asset_kind = "clip"
        self._selected_asset_id = saved_clip.id

        ev = self.current_event()
        step = self._current_step_obj(ev) if ev is not None else None
        if apply_req and action is not None and ev is not None and step is not None:
            cues = list(step.cues)
            if self._selected_cue is not None and 0 <= self._selected_cue < len(cues) and isinstance(cues[self._selected_cue], SpriteAction):
                cues[self._selected_cue] = replace(action, id=cues[self._selected_cue].id)
            else:
                cues.append(action)
                self._selected_cue = len(cues) - 1
            self._replace_current_event(
                self._set_step_at(ev, self._selected_cut, self._selected_beat, replace(step, cues=tuple(cues))),
                push_undo=False,
                refresh_inspector=True,
                refresh_active_step=True,
            )
        else:
            self._load_studio_artwork()
            self._recompute_all_readiness()
            self._sync_ui_after_edit(refresh_inspector=True, refresh_active_step=True)
            self._emit_mutation()
        self._emit_context_changed()
        return saved_clip

    def open_art_library(
        self,
        *,
        initial_tab: str = "clip",
        selected_asset_id: str | None = None,
    ) -> EventArtLibraryDialog:
        """Open the unified 5-tab Event Art & Clips studio library."""
        dlg = EventArtLibraryDialog(
            self._assets,
            character=self._character,
            artwork=self._document_ref.get("artwork", {}) if isinstance(self._document_ref, dict) else {},
            sprite_image=self._sprites_pil.get("$npc"),
            project_root=self._project_root(),
            artwork_enabled=self._artwork_enabled,
            initial_tab=initial_tab,
            selected_asset_id=selected_asset_id,
            parent=self,
        )
        self._active_art_library = dlg

        def _refresh_lib() -> None:
            dlg.set_assets(
                self._assets,
                artwork=self._document_ref.get("artwork", {}) if isinstance(self._document_ref, dict) else {},
                sprite_image=self._sprites_pil.get("$npc"),
                project_root=self._project_root(),
                artwork_enabled=self._artwork_enabled,
            )

        def _on_lib_open_studio(cid: str) -> None:
            self.open_animation_studio(clip_id=cid or None, parent_widget=dlg)
            _refresh_lib()

        def _on_lib_create_outfit(aid: str) -> None:
            self._open_paint_outfit_dialog(aid or "$npc")
            _refresh_lib()

        def _on_lib_edit(kind: str, aid: str) -> None:
            if kind == "clip":
                return  # handled via openAnimationStudioRequested
            self._open_asset_fix_surface(kind, aid)
            _refresh_lib()

        def _on_lib_fix(kind: str, aid: str) -> None:
            self._open_asset_fix_surface(kind, aid)
            _refresh_lib()

        def _on_lib_new(kind: str) -> None:
            if kind in ("clip", "outfit"):
                return  # handled via openAnimationStudioRequested / createOutfitRequested
            if kind == "prop":
                pdlg = CreatePropAssetDialog(project_root=self._project_root(), parent=dlg)
                if pdlg.exec() == QDialog.DialogCode.Accepted:
                    prop_asset, png_bytes = pdlg.result_asset()
                    if prop_asset is not None:
                        self._on_prop_asset_created(prop_asset, png_bytes)
                pdlg.deleteLater()
            elif kind == "temp_actor":
                tdlg = CreateTempActorDialog(project_root=self._project_root(), parent=dlg)
                if tdlg.exec() == QDialog.DialogCode.Accepted:
                    ta, sp_b, pt_b = tdlg.result_actor()
                    if ta is not None:
                        self._on_temp_actor_created(ta, sp_b, pt_b)
                tdlg.deleteLater()
            elif kind == "cutscene_map":
                self._open_build_cutscene_set_dialog(assign_to_scene=False)
            _refresh_lib()

        def _on_lib_delete(kind: str, aid: str) -> None:
            self._delete_event_asset(kind, aid)
            _refresh_lib()

        def _on_lib_selected(kind: str, aid: str) -> None:
            self._selected_asset_kind = kind or None
            self._selected_asset_id = aid or None
            self._emit_context_changed()

        dlg.openAnimationStudioRequested.connect(_on_lib_open_studio)
        dlg.createOutfitRequested.connect(_on_lib_create_outfit)
        dlg.editAssetRequested.connect(_on_lib_edit)
        dlg.fixAssetRequested.connect(_on_lib_fix)
        dlg.generateAssetRequested.connect(self._request_event_artwork_generation)
        dlg.newAssetRequested.connect(_on_lib_new)
        dlg.deleteAssetRequested.connect(_on_lib_delete)
        dlg.assetSelected.connect(_on_lib_selected)

        dlg.exec()
        self._active_art_library = None
        dlg.deleteLater()
        return dlg

    def _on_inspector_outfit_selected(
        self,
        actor_id: str,
        outfit_id: str,
        *,
        apply_portrait: bool | None = None,
    ) -> None:
        """Update or insert an OutfitAction cue cleanly in Step 4 when an outfit is picked."""
        ev = self.current_event()
        step = self._current_step_obj(ev)
        if ev is None or step is None:
            return
        aid = (actor_id or "$npc").strip() or "$npc"
        oid = (outfit_id or "").strip() or None
        cues = list(step.cues)
        existing_idx = next(
            (i for i, c in enumerate(cues) if isinstance(c, OutfitAction) and c.actor == aid),
            -1,
        )
        if oid is None:
            if existing_idx < 0:
                return
            cues.pop(existing_idx)
            if self._selected_cue is not None:
                if self._selected_cue == existing_idx:
                    self._selected_cue = None
                elif self._selected_cue > existing_idx:
                    self._selected_cue -= 1
            self._replace_current_event(
                self._set_step_at(ev, self._selected_cut, self._selected_beat, replace(step, cues=tuple(cues))),
                refresh_inspector=False,
                refresh_active_step=False,
            )
            return

        outfit = self._assets.get_outfit(oid)
        use_portrait = bool(outfit and outfit.portrait_ref) if apply_portrait is None else bool(apply_portrait)
        if existing_idx >= 0:
            old_cue = cues[existing_idx]
            assert isinstance(old_cue, OutfitAction)
            cues[existing_idx] = replace(
                old_cue,
                outfit_id=oid,
                raw_suffix="",
                apply_sprite=True,
                apply_portrait=use_portrait,
            )
        else:
            new_cue = OutfitAction(
                id=str(uuid.uuid4()),
                actor=aid,
                outfit_id=oid,
                apply_sprite=True,
                apply_portrait=use_portrait,
            )
            # Place OutfitAction right before the first SpriteAction for this actor so Stardew swaps first
            insert_at = next(
                (i for i, c in enumerate(cues) if isinstance(c, SpriteAction) and c.actor == aid),
                len(cues),
            )
            cues.insert(insert_at, new_cue)
            if self._selected_cue is not None and insert_at <= self._selected_cue:
                self._selected_cue += 1
        self._replace_current_event(
            self._set_step_at(ev, self._selected_cut, self._selected_beat, replace(step, cues=tuple(cues))),
            refresh_inspector=False,
            refresh_active_step=False,
        )

    def _on_outfit_dialog_generate_ai(self, dlg: CreateEventOutfitDialog, kind: str, asset_id: str) -> None:
        if self._assets.get_outfit(asset_id) is None:
            draft_outfit = replace(dlg.build_outfit(), placeholder=True)
            self._assets = replace(self._assets, outfits=(*self._assets.outfits, draft_outfit))
            self._sync_ribbon_and_header()
            self._emit_mutation()
        self._request_event_artwork_generation(kind, asset_id)

    def _open_paint_outfit_dialog(
        self,
        actor_id: str,
        *,
        existing_outfit: EventOutfit | None = None,
        art_brief: str = "",
    ) -> bool:
        """Open CreateEventOutfitDialog cloning base NPC sprite & portrait, PNG import, & AI Generate (B5)."""
        target_actor = (existing_outfit.actor_id if existing_outfit is not None else actor_id) or "$npc"
        proj_root = self._project_root()

        staged_sprite: bytes | None = None
        staged_portrait: bytes | None = None
        if existing_outfit is not None:
            for rel, tgt in self._pending_asset_targets.items():
                if tgt == ("outfit", existing_outfit.id) and rel in self._pending_asset_bytes:
                    staged_sprite = self._pending_asset_bytes[rel]
                elif tgt == ("outfit_portrait", existing_outfit.id) and rel in self._pending_asset_bytes:
                    staged_portrait = self._pending_asset_bytes[rel]

        dlg = CreateEventOutfitDialog(
            actor_id=target_actor,
            actor_name=self._actor_display_name(target_actor),
            actor_choices=self._all_actor_options(),
            existing_outfit=existing_outfit,
            base_sprite_image=self._sprites_pil.get(target_actor),
            base_sprite_path=self._sprite_paths.get(target_actor),
            base_portrait_image=self._portraits_pil.get(target_actor),
            base_portrait_path=self._portrait_paths.get(target_actor),
            existing_sprite_bytes=staged_sprite,
            existing_portrait_bytes=staged_portrait,
            project_root=proj_root,
            art_brief=art_brief,
            artwork_ai_enabled=self._artwork_enabled,
            parent=self,
        )
        dlg.generateWithAiRequested.connect(lambda k, aid, d=dlg: self._on_outfit_dialog_generate_ai(d, k, aid))
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        outfit, sprite_bytes, portrait_bytes = dlg.result_outfit() if accepted else (None, None, None)
        apply_portrait = dlg.apply_portrait_enabled() if accepted else False
        dlg.deleteLater()

        if not accepted or outfit is None:
            return False

        safe_oid = _safe_asset_slug(outfit.id, "outfit")
        sprite_ref = outfit.sprite_ref
        portrait_ref = outfit.portrait_ref
        placeholder = outfit.placeholder

        if sprite_bytes is not None:
            rel = sprite_ref if isinstance(sprite_ref, str) and sprite_ref else f"event_assets/outfits/{safe_oid}.png"
            wrote = self._write_or_stage_asset(rel, sprite_bytes, proj_root)
            if not wrote:
                self._pending_asset_targets[rel] = ("outfit", outfit.id)
            sprite_ref = rel if wrote else None
            placeholder = not wrote

        if portrait_bytes is not None:
            prel = (
                portrait_ref
                if isinstance(portrait_ref, str) and portrait_ref
                else f"event_assets/outfits/{safe_oid}_portrait.png"
            )
            pwrote = self._write_or_stage_asset(prel, portrait_bytes, proj_root)
            if not pwrote:
                self._pending_asset_targets[prel] = ("outfit_portrait", outfit.id)
            portrait_ref = prel if pwrote else None

        saved_outfit = replace(
            outfit,
            sprite_ref=sprite_ref,
            portrait_ref=portrait_ref,
            placeholder=placeholder,
        )

        self._push_undo_snapshot()
        existing_idx = next((i for i, o in enumerate(self._assets.outfits) if o.id == saved_outfit.id), -1)
        if existing_idx >= 0:
            outfits = list(self._assets.outfits)
            outfits[existing_idx] = saved_outfit
            self._assets = replace(self._assets, outfits=tuple(outfits))
        else:
            self._assets = replace(self._assets, outfits=(*self._assets.outfits, saved_outfit))

        self._selected_asset_kind = "outfit"
        self._selected_asset_id = saved_outfit.id
        self._load_studio_artwork()

        ev = self.current_event()
        if ev is not None and self._current_step == 1 and saved_outfit.actor_id:
            cut = self._resolve_scene_at(ev, self._selected_cut)
            if cut is not None:
                actors = tuple(
                    replace(a, outfit_id=saved_outfit.id) if a.actor_id == saved_outfit.actor_id else a
                    for a in cut.actors
                )
                self._replace_current_event(
                    self._replace_scene_at(ev, self._selected_cut, replace(cut, actors=actors)),
                    push_undo=False,
                    refresh_inspector=True,
                    refresh_active_step=True,
                )
                return True

        if ev is not None and self._current_step == 3 and existing_outfit is None:
            self._on_inspector_outfit_selected(
                saved_outfit.actor_id,
                saved_outfit.id,
                apply_portrait=apply_portrait and bool(portrait_bytes or portrait_ref),
            )

        self._recompute_all_readiness()
        self._sync_ui_after_edit(refresh_inspector=True, refresh_active_step=True)
        self._emit_mutation()
        self._emit_context_changed()
        return True

    def _add_clear_all_fx_action(self) -> None:
        ev = self.current_event()
        step = self._current_step_obj(ev)
        if ev is None or step is None:
            return
        clear_cue = PropAction(id=str(uuid.uuid4()), mode="remove_prop", clear_all=True)
        self._replace_current_event(
            self._set_step_at(ev, self._selected_cut, self._selected_beat, replace(step, cues=(*step.cues, clear_cue))),
            refresh_inspector=True,
        )

    # ---- Playback Sync Across Steps 4 & 5 ----

    def _sync_dialogue_overlay_visibility(self) -> None:
        if self._current_step == 1:
            self.canvas.set_dialogue_overlay_visible(False)
            return
        if self._current_step == 4:
            self.canvas.set_dialogue_overlay_visible(True)
            return
        show = (
            self.playback.is_playing()
            or self._playback_paused_on_choice
            or self._user_dialogue_overlay_pref
        )
        self.canvas.set_dialogue_overlay_visible(show)

    def _on_playing_changed(self, playing: bool) -> None:
        self.top_bar.set_playing(playing)
        if playing:
            self._playback_paused_on_choice = False
        self._sync_dialogue_overlay_visibility()
        frame = self.playback.current_frame()
        self._sync_step_playback_counters(frame)

    def _on_camera_view_changed(self, enabled: bool) -> None:
        self.action_poses_step.set_view_options(camera_view=enabled)
        self._sync_watch_finish_playback(self.playback.current_frame())

    def _set_playback_speed(self, multiplier: float) -> None:
        self.playback.set_speed(multiplier)
        self._sync_step_playback_counters(self.playback.current_frame())

    def _on_playback_frame_changed(self, frame: StageFrame) -> None:
        ev = self.current_event()
        if ev is None:
            return
        self._sync_step_playback_counters(frame)
        if self._defer_map_sync or (not self.isVisible() and self._deferred_map_ref is not None):
            self._deferred_map_ref = frame.map_ref
            return
        self._ensure_stage_map_loaded(frame.map_ref)

    def _on_playback_cursor_changed(self, cut_idx: int, beat_idx: int, _choice_path: Any) -> None:
        self._sync_step_playback_counters(self.playback.current_frame())
        if self.playback.is_playing():
            self.script_drawer.highlight_step(beat_idx, cut_idx)

    def _on_choice_prompted(self, overlay: StageDialogueOverlay) -> None:
        self._playback_paused_on_choice = True
        if overlay is not None and overlay.choice_options:
            self._last_choice_options = [(i, txt) for i, txt in enumerate(overlay.choice_options)]
        self._sync_dialogue_overlay_visibility()
        self._sync_watch_finish_playback(self.playback.current_frame())

    def _on_rewind_to_choice(self) -> None:
        self.playback.rewind_to_choice()
        self._sync_watch_finish_playback(self.playback.current_frame())

    def _switch_playback_option(self, option_index: int) -> None:
        self.playback.rewind_to_choice()
        self.playback.choose_option(option_index)

    def _playback_step_numbers(self, frame: StageFrame | None) -> tuple[int, int]:
        ev = self.current_event()
        if ev is None or not ev.scenes:
            return 0, 0
        total = sum(len(c.beats) for c in ev.scenes)
        if frame is None or total == 0:
            return 0, total
        prior = sum(len(ev.scenes[i].beats) for i in range(min(frame.cut_index, len(ev.scenes))))
        cur_zero = max(0, prior + max(0, frame.beat_index))
        return min(cur_zero, max(0, total - 1)), total

    def _active_playback_branch_info(self, frame: StageFrame | None) -> tuple[str | None, list[tuple[int, str]] | None]:
        cpath = self.playback.choice_path
        if not cpath:
            return None, None
        ev = self.current_event()
        opts: list[tuple[int, str]] = list(self._last_choice_options)
        label_text: str | None = None
        last_opt = cpath[-1] if isinstance(cpath[-1], int) else None
        if ev is not None:
            if frame is not None and frame.in_branch_id and frame.in_branch_id in ev.branches:
                br = ev.branches[frame.in_branch_id]
                label_text = br.name or frame.in_branch_id
            if not opts:
                for cut in ev.scenes:
                    for b in cut.beats:
                        if isinstance(b.anchor, ChoiceAnchor):
                            if b.anchor.mode == "branch" and b.anchor.branch_options:
                                if frame is not None and frame.in_branch_id and any(o.branch_id == frame.in_branch_id for o in b.anchor.branch_options):
                                    opts = [(i, o.label or f"Option {i + 1}") for i, o in enumerate(b.anchor.branch_options)]
                                    if last_opt is not None and 0 <= last_opt < len(opts):
                                        label_text = opts[last_opt][1]
                                    break
                            elif b.anchor.mode == "quick_reply" and b.anchor.quick_options and not opts:
                                opts = [(i, o.label or f"Option {i + 1}") for i, o in enumerate(b.anchor.quick_options)]
        if label_text is None:
            if last_opt is not None and 0 <= last_opt < len(opts):
                label_text = opts[last_opt][1]
            elif last_opt is not None:
                label_text = f"Option {last_opt + 1}"
            else:
                label_text = f"Branch (depth {len(cpath)})"
        return label_text, (opts or None)

    def _sync_step_playback_counters(self, frame: StageFrame | None) -> None:
        cur_zero, total = self._playback_step_numbers(frame)
        self.action_poses_step.set_playback_state(
            self.playback.is_playing(),
            cur_zero,
            total,
            self.playback.speed(),
            camera_view=self.playback.camera_view(),
        )
        self._sync_watch_finish_playback(frame)

    def _sync_watch_finish_playback(self, frame: StageFrame | None) -> None:
        cur_zero, total = self._playback_step_numbers(frame)
        br_label, br_opts = self._active_playback_branch_info(frame)
        self.watch_finish_step.set_playback_state(
            self.playback.is_playing(),
            cur_zero,
            total,
            self.playback.speed(),
            self.playback.camera_view(),
            branch_label=br_label,
            branch_options=br_opts,
        )

    # ---- Step Refresh Helpers ----

    def _npc_display_name(self) -> str | None:
        name = str(self._character.get("name") or "").strip()
        return name or None

    def _refresh_when_where_step(self, ev: StoryEvent) -> None:
        defer_thumb = self._defer_map_sync or (not self.isVisible() and self._deferred_map_ref is not None)
        self.when_where_step.load_event(
            ev,
            self._assets,
            character={**self._character, "events": [serialize_event(e) for e in self._events]},
            project_document={**self._document_ref, "character": self._character, "world": self._world},
            project_file=None if defer_thumb else self._project_file,
            game_root=None if defer_thumb else self._game_root,
        )

    def _refresh_cast_stage_step(self, ev: StoryEvent) -> None:
        branch_cut = self._resolve_scene_at(ev, self._selected_cut) if self._branch_stack else None
        if branch_cut is not None:
            self.cast_stage_step.load_scene(
                replace(ev, scenes=(branch_cut,)),
                0,
                self._assets,
                selected_actor_id=self._selected_actor_id,
                character=self._character,
            )
            return
        c_idx = max(0, min(self._selected_cut, max(0, len(ev.scenes) - 1)))
        self.cast_stage_step.load_scene(
            ev,
            c_idx,
            self._assets,
            selected_actor_id=self._selected_actor_id,
            character=self._character,
        )

    def _refresh_dialogue_step(self, ev: StoryEvent) -> None:
        self.dialogue_step.load_event(
            ev,
            self._assets,
            character=self._character,
            world=self._world,
            portraits=self._portraits_qimg,
            npc_name=self._npc_display_name() or "Character",
            farmer_name="Farmer",
            farmer_gender=self.canvas.farmer_gender,
            cut_index=max(0, self._selected_cut),
            beat_index=self._selected_beat,
            branch_path=tuple(self._branch_stack),
        )

    def _refresh_watch_finish_step(self, ev: StoryEvent) -> None:
        rd = self._readiness_map.get(ev.id) or self._recompute_readiness_for(ev)
        mods_dir = self._resolve_mods_folder()
        if mods_dir is not None:
            self.smapi_card.set_mods_folder(mods_dir)
        char_with_events = {**self._character, "events": self._events}
        self.watch_finish_step.load_event(
            ev,
            rd,
            project_document={
                **self._document_ref,
                "character": self._character,
                "world": self._world,
                "event_assets": self.dump_event_assets(),
            },
            project_file=self._project_file,
            game_root=self._game_root,
            assets=self._assets,
            character=char_with_events,
            world=self._world,
            last_installed_text=self._last_installed_text,
        )
        if self._aftermath_branch_id and self._aftermath_branch_id in ev.branches:
            br = ev.branches[self._aftermath_branch_id]
            self.aftermath_panel.load_branch_aftermath(
                br,
                event_id=ev.id,
                character=self._character,
                world=self._world,
                npc_name=self._npc_display_name() or "",
            )
            self._branch_ending_label.setText(f'Editing branch ending: "{br.name or br.id}"')
            self._branch_ending_bar.setVisible(True)
            self.watch_finish_step.set_active_tab("ending", emit=False)
        else:
            self._aftermath_branch_id = None
            self._branch_ending_bar.setVisible(False)

    def _scene_label_for_cut(self, idx: int, cut: SceneCut) -> str:
        loc = location_name(cut.map_ref.target_id)
        if cut.map_ref.kind == "cutscene_map":
            cm = self._assets.get_cutscene_map(cut.map_ref.target_id)
            if cm is not None:
                loc = cm.name or cm.slug
        title = loc if (not cut.name or cut.name.lower() == "opening scene") else cut.name
        return f"Scene {idx + 1} · {title}"

    def _sync_action_poses_chrome(self, ev: StoryEvent) -> None:
        active_idx = max(0, min(self._selected_cut, len(ev.scenes) - 1)) if ev.scenes else 0
        scene_items = [(i, self._scene_label_for_cut(i, cut)) for i, cut in enumerate(ev.scenes)]
        active_label = scene_items[active_idx][1] if scene_items else "Scene 1"
        self.action_poses_step.set_scene_label(active_label, scene_items, current_index=active_idx)

        active_cut = self._resolve_scene_at(ev, self._selected_cut) or (ev.scenes[0] if ev.scenes else None)
        actors = active_cut.actors if active_cut is not None else ()
        if actors and not any(a.actor_id == self._selected_actor_id for a in actors):
            self._selected_actor_id = actors[0].actor_id
        cast_items = [(a.actor_id, self._actor_display_name(a.actor_id), a.offstage) for a in actors]
        sel_actor = next((a for a in actors if a.actor_id == self._selected_actor_id), None)
        facing = sel_actor.facing if sel_actor is not None else 2
        self.action_poses_step.set_cast(cast_items, self._selected_actor_id, facing=facing)
        self.action_poses_step.set_active_tool(self.canvas.active_tool)
        self.action_poses_step.set_view_options(
            dialogue_overlay=self._user_dialogue_overlay_pref,
            walkable_tiles=self._step4_walkable_tiles,
            camera_view=self.playback.camera_view(),
        )

    def _sync_ui_full(self, *, reset_playback: bool = False, reload_map: bool = True) -> None:
        ev = self.current_event()
        self._sync_ribbon_and_header()

        if ev is None:
            self.step_bar.setVisible(False)
            h = self._selected_hearts
            npc_name = self._npc_display_name()
            if h is not None and npc_name:
                self.empty_title.setText(f"Start {npc_name}'s {h}-heart event")
            elif h is not None:
                self.empty_title.setText(f"Start your {h}-heart event")
            else:
                self.empty_title.setText("Start a new heart event")
            self.main_stack.setCurrentWidget(self.empty_gallery)
            self._emit_context_changed()
            return

        self.step_bar.setVisible(True)
        self.main_stack.setCurrentWidget(self.workspace_stack)

        # Keep storyboard and inspector synced for instant step switching & caller compatibility
        self._sync_inspector_context(ev)
        self._refresh_storyboard()
        self._refresh_inspector(ev)
        self._sync_action_poses_chrome(ev)

        if reset_playback:
            self._playback_paused_on_choice = False
            self._last_choice_options = []
            self.playback.set_event(
                ev,
                self._assets,
                farmer_name="Farmer",
                npc_name=self._npc_display_name(),
                reset_cursor=True,
            )
        else:
            self.playback.set_event(
                ev,
                self._assets,
                farmer_name="Farmer",
                npc_name=self._npc_display_name(),
                reset_cursor=False,
            )

        # Activate current guided step cleanly (mounts StageCanvas, refreshes step widget, sets overlay/cursor)
        self.set_current_step(self._current_step)

        if reload_map:
            active_cut = self._resolve_scene_at(ev, self._selected_cut) or (ev.scenes[0] if ev.scenes else None)
            if active_cut is not None:
                self._ensure_stage_map_loaded(active_cut.map_ref)
        self.script_drawer.update_event(ev, self._assets, character=self._character, world=self._world)

    def _sync_ui_after_edit(
        self,
        *,
        reload_map: bool = False,
        refresh_inspector: bool = False,
        refresh_active_step: bool = True,
    ) -> None:
        ev = self.current_event()
        if ev is None:
            return
        self._sync_ribbon_and_header()
        self._sync_footer()
        self._sync_inspector_context(ev)
        self._refresh_storyboard()
        if refresh_inspector:
            self._refresh_inspector(ev)
        self._sync_action_poses_chrome(ev)

        self.playback.set_event(
            ev,
            self._assets,
            npc_name=self._npc_display_name(),
            reset_cursor=False,
        )
        if self._current_step == 1 and not self._branch_stack:
            self.playback.set_cursor(self._selected_cut, -1, 0, choice_path=())
        elif self._current_step == 3 and not self._branch_stack:
            self.playback.set_cursor(self._selected_cut, max(-1, self._selected_beat), 0)

        if refresh_active_step:
            if self._current_step == 0:
                self._refresh_when_where_step(ev)
            elif self._current_step == 1:
                self._refresh_cast_stage_step(ev)
            elif self._current_step == 2:
                self._refresh_dialogue_step(ev)
            elif self._current_step == 4:
                self._refresh_watch_finish_step(ev)
        elif self._current_step == 4:
            rd = self._readiness_map.get(ev.id) or self._recompute_readiness_for(ev)
            self.watch_finish_step.set_readiness(rd, status=ev.status)

        if reload_map:
            active_cut = self._resolve_scene_at(ev, self._selected_cut) or (ev.scenes[0] if ev.scenes else None)
            if active_cut is not None:
                self._ensure_stage_map_loaded(active_cut.map_ref)
        self.script_drawer.update_event(ev, self._assets, character=self._character, world=self._world)
        self._emit_context_changed()

    def _sync_ribbon_and_header(self) -> None:
        ev = self.current_event()
        self.ribbon.update_ribbon(
            self._events,
            self._readiness_map,
            selected_hearts=self._selected_hearts,
            selected_event_id=self._selected_event_id,
            romanceable=self._is_romanceable(),
        )
        self.ribbon.set_new_button_visible(ev is not None)
        siblings = self._milestone_events(self._selected_hearts) if self._selected_hearts in ROMANCE_HEARTS else []
        rd = self._readiness_map.get(ev.id) if ev is not None else None
        self.top_bar.update_event(ev, rd, sibling_parts=siblings)
        self.top_bar.set_placeholder_count(len(self._assets.placeholders()))
        self.step_bar.set_step_states(self._compute_step_states(ev, rd))
        self.step_bar.set_current_step(self._current_step)

    def _refresh_storyboard(self) -> None:
        ev = self.current_event()
        linked_n = self._count_linked_life_rules(ev.id) if ev is not None else 0
        self.storyboard.rebuild(
            ev,
            self._assets,
            actor_names=dict((aid, lbl) for lbl, aid in self._all_actor_options()),
            world=self._world,
            selection_kind=self._selection_kind,
            selected_cut=self._selected_cut,
            selected_beat=self._selected_beat,
            selected_cue=self._selected_cue,
            branch_stack=self._branch_stack,
            linked_life_count=linked_n,
        )

    def _sync_inspector_context(self, ev: StoryEvent) -> None:
        prev_syncing = self._syncing
        self._syncing = True
        try:
            self.inspector.set_context(
                event=ev,
                assets=self._assets,
                character=self._character,
                world=self._world,
                actor_options=self._all_actor_options(),
                portraits=self._portraits_qimg,
                outfit_portraits=self._outfit_portraits_qimg,
                sprites_pil=self._sprites_pil,
                sprite_paths=self._sprite_paths,
                project_root=self._project_root(),
                game_root=self._game_root,
            )
        finally:
            self._syncing = prev_syncing

    def _refresh_inspector(self, ev: StoryEvent) -> None:
        prev_syncing = self._syncing
        self._syncing = True
        try:
            if self._selection_kind == "aftermath":
                self.inspector.inspect_aftermath(ev)
            elif self._selection_kind == "branch_aftermath":
                bid = self._aftermath_branch_id or (self._branch_stack[-1][0] if self._branch_stack else "")
                if bid and bid in ev.branches:
                    self.inspector.inspect_branch_aftermath(ev, bid)
                else:
                    self.inspector.inspect_aftermath(ev)
            elif self._selection_kind == "notes":
                self.inspector.inspect_notes(ev)
            elif self._selection_kind == "scene":
                scene = self._resolve_scene_at(ev, self._selected_cut)
                if scene is not None:
                    self.inspector.inspect_scene(scene, cut_index=self._selected_cut)
                else:
                    self.inspector.show_empty()
            else:
                step = self._current_step_obj(ev)
                if step is None:
                    scene = self._resolve_scene_at(ev, self._selected_cut)
                    if scene is not None:
                        self.inspector.inspect_scene(scene, cut_index=self._selected_cut)
                    else:
                        self.inspector.show_empty()
                elif self._selected_cue is not None and 0 <= self._selected_cue < len(step.cues):
                    self.inspector.inspect_cue(step, self._selected_cue)
                else:
                    frame = self.playback.current_frame()
                    active_outfit = None
                    if frame is not None and isinstance(step.anchor, DialogueAnchor):
                        st = next((a for a in frame.actors if a.actor_id == step.anchor.actor), None)
                        if st is not None:
                            active_outfit = st.portrait_outfit_id or st.outfit_id
                    self.inspector.inspect_step(step, active_outfit_id=active_outfit)
        finally:
            self._syncing = prev_syncing

    def _all_actor_options(self) -> list[tuple[str, str]]:
        opts: list[tuple[str, str]] = [
            (str(self._character.get("name") or "Your character"), "$npc"),
            ("Farmer", "farmer"),
        ]
        for comp in self._world.get("characters", []):
            if isinstance(comp, dict) and isinstance(comp.get("character"), dict):
                npc = comp["character"]
                caption = f"{npc.get('name') or 'Cast'} · cast"
                try:
                    opts.append((caption, cast_actor_id(comp)))
                except ValueError:
                    pass
        for ta in self._assets.temp_actors:
            opts.append((ta.display_name or ta.name, f"temp:{ta.id}"))
        for v in vanilla_actors():
            opts.append((v, v))
        return opts

    def _actor_display_name(self, actor_id: str) -> str:
        if actor_id == "$npc":
            return str(self._character.get("name") or "Your character")
        if actor_id == "farmer":
            return "Farmer"
        if actor_id.startswith("temp:"):
            ta = self._assets.get_temp_actor(actor_id)
            if ta is not None:
                return ta.display_name or ta.name
        return actor_id

    def _actor_current_tile(self, actor_id: str) -> tuple[int, int]:
        frame = self.playback.current_frame()
        if frame is not None:
            st = next((a for a in frame.actors if a.actor_id == actor_id), None)
            if st is not None and not st.offstage:
                return int(round(st.x)), int(round(st.y))
        ev = self.current_event()
        if ev is not None and 0 <= self._selected_cut < len(ev.scenes):
            for a in ev.scenes[self._selected_cut].actors:
                if a.actor_id == actor_id and not a.offstage:
                    return a.x, a.y
        return (12, 12)

    def _count_linked_life_rules(self, event_id: str) -> int:
        life = self._character.get("life", {})
        if not isinstance(life, dict):
            return 0
        count = 0
        for coll in ("dialogues", "routines", "spouse_dialogue"):
            for rule in life.get(coll, []):
                if isinstance(rule, dict) and isinstance(rule.get("conditions"), dict):
                    if rule["conditions"].get("after_event_id") == event_id:
                        count += 1
        return count

    def _locate_beat(self, ev: StoryEvent, beat_id: str) -> tuple[int, int, list[tuple[str, str]]] | None:
        for c_idx, cut in enumerate(ev.scenes):
            for b_idx, b in enumerate(cut.beats):
                if b.id == beat_id:
                    return (c_idx, b_idx, [])
        for bid, br in ev.branches.items():
            for s_idx, seg in enumerate(br.segments):
                if isinstance(seg, Beat) and seg.id == beat_id:
                    return (-1, s_idx, [(bid, br.name or bid)])
                if isinstance(seg, SceneCut):
                    for b_idx, b in enumerate(seg.beats):
                        if b.id == beat_id:
                            return (s_idx, b_idx, [(bid, br.name or bid)])
        return None

    # ---- Artwork & Async Map Loading ----

    def _collect_event_vanilla_actors(self, ev: StoryEvent | None) -> set[str]:
        actors: set[str] = set()
        if ev is None:
            return actors

        def scan_cut(cut: SceneCut) -> None:
            for a in cut.actors:
                if a.actor_id and a.actor_id not in ("$npc", "farmer") and not a.actor_id.startswith("temp:"):
                    actors.add(a.actor_id)
            for b in cut.beats:
                if isinstance(b.anchor, DialogueAnchor) and b.anchor.actor not in ("", "$npc", "farmer"):
                    actors.add(b.anchor.actor)
                for c in b.cues:
                    act = getattr(c, "actor", None)
                    if isinstance(act, str) and act not in ("", "$npc", "farmer") and not act.startswith("temp:"):
                        actors.add(act)

        for cut in ev.scenes:
            scan_cut(cut)
        for br in ev.branches.values():
            for seg in br.segments:
                if isinstance(seg, SceneCut):
                    scan_cut(seg)
                elif isinstance(seg, Beat):
                    if isinstance(seg.anchor, DialogueAnchor) and seg.anchor.actor not in ("", "$npc", "farmer"):
                        actors.add(seg.anchor.actor)
        return actors

    def _load_vanilla_actor_art(self, cr: Path, actor_name: str) -> tuple[QImage | None, Image.Image | None, QImage | None]:
        cache_key = (str(cr), actor_name)
        cached = self._vanilla_art_cache.get(cache_key)
        if cached is not None:
            return cached
        sp_q: QImage | None = None
        sp_pil: Image.Image | None = None
        pt_q: QImage | None = None
        try:
            sp_img, _, _ = load_texture(cr, f"Characters/{actor_name}")
            sp_pil = sp_img.convert("RGBA")
            sp_q = image_from_pixels(sp_pil)
        except (XnbError, OSError, ValueError):
            pass
        try:
            pt_img, _, _ = load_texture(cr, f"Portraits/{actor_name}")
            pt_q = image_from_pixels(pt_img.convert("RGBA"))
        except (XnbError, OSError, ValueError):
            pass
        result = (sp_q, sp_pil, pt_q)
        if len(self._vanilla_art_cache) > 128:
            self._vanilla_art_cache.clear()
        self._vanilla_art_cache[cache_key] = result
        return result

    def _file_stat_token(self, path: Path | None) -> tuple[str, int, int] | None:
        if path is None:
            return None
        try:
            st = path.stat()
            return (str(path), st.st_mtime_ns, st.st_size)
        except OSError:
            return (str(path), -1, -1)

    def _artwork_signature(self) -> tuple[Any, ...]:
        """Lightweight fingerprint of project/game artwork paths, mtimes, and EventAssetPack visual refs."""
        proj_root = self._project_root()
        char_art: list[tuple[str, Any]] = []
        if self._project_file is not None and self._document_ref:
            for kind in ("sprite", "portrait"):
                try:
                    p = resolve_artwork(self._document_ref, self._project_file, kind)
                except ProjectError:
                    p = None
                char_art.append((kind, self._file_stat_token(p)))

        def _ref_sig(ref: Any) -> Any:
            if not isinstance(ref, str) or not ref:
                return None
            if ref in self._pending_asset_bytes:
                return ("pending", ref, hash(self._pending_asset_bytes[ref]))
            if proj_root is not None:
                try:
                    p = resolve_event_asset_path(ref, proj_root)
                except EventAssetError:
                    p = None
                return ("file", ref, self._file_stat_token(p))
            return ("ref", ref)

        outfit_sigs = tuple(
            (o.id, _ref_sig(o.sprite_ref), _ref_sig(o.portrait_ref))
            for o in self._assets.outfits
        )
        actor_sigs = tuple(
            (ta.id, _ref_sig(ta.sprite_ref), _ref_sig(ta.portrait_ref))
            for ta in self._assets.temp_actors
        )
        prop_sigs = tuple(
            (p.id, _ref_sig(p.texture_ref))
            for p in self._assets.props
        )
        pending_sigs = tuple(
            sorted(
                (rel, hash(data), self._pending_asset_targets.get(rel))
                for rel, data in self._pending_asset_bytes.items()
            )
        )
        vanilla_actors_sig = tuple(sorted(self._collect_event_vanilla_actors(self.current_event())))
        return (
            str(self._project_file) if self._project_file is not None else None,
            str(self._game_root) if self._game_root is not None else None,
            self.canvas.farmer_gender,
            self._npc_display_name(),
            tuple(char_art),
            vanilla_actors_sig,
            outfit_sigs,
            actor_sigs,
            prop_sigs,
            pending_sigs,
        )

    def _load_studio_artwork(self) -> None:
        self._sprites_qimg.clear()
        self._sprites_pil.clear()
        self._sprite_paths.clear()
        self._portraits_qimg.clear()
        self._portraits_pil.clear()
        self._portrait_paths.clear()
        self._outfit_sprites_qimg.clear()
        self._outfit_portraits_qimg.clear()
        self._temp_actor_qimg.clear()
        self._prop_textures_qimg.clear()

        proj_root = self._project_root()
        if self._project_file is not None and self._document_ref:
            for kind, target_pil, target_qimg, target_paths in (
                ("sprite", self._sprites_pil, self._sprites_qimg, self._sprite_paths),
                ("portrait", self._portraits_pil, self._portraits_qimg, self._portrait_paths),
            ):
                try:
                    p = resolve_artwork(self._document_ref, self._project_file, kind)
                except ProjectError:
                    p = None
                if p is not None and p.is_file():
                    try:
                        with Image.open(p) as im:
                            rgba = im.convert("RGBA")
                        target_pil["$npc"] = rgba
                        q = image_from_pixels(rgba)
                        if q is not None:
                            target_qimg["$npc"] = q
                        target_paths["$npc"] = p
                    except OSError:
                        pass

        if self._game_root is not None:
            try:
                farmer_pil, _, _ = load_farmer(self._game_root, self.canvas.farmer_gender)
                farmer_rgba = farmer_pil.convert("RGBA")
                self._sprites_pil["farmer"] = farmer_rgba
                fq = image_from_pixels(farmer_rgba)
                if fq is not None:
                    self._sprites_qimg["farmer"] = fq
            except (XnbError, OSError, ValueError):
                pass
            try:
                cr = game_content_root(self._game_root)
            except (XnbError, OSError, ValueError):
                cr = None
            if cr is not None:
                npc_name = self._npc_display_name()
                if npc_name and ("$npc" not in self._sprites_qimg or "$npc" not in self._portraits_qimg):
                    sp_q, sp_pil, pt_q = self._load_vanilla_actor_art(cr, npc_name)
                    if "$npc" not in self._sprites_qimg and sp_q is not None:
                        self._sprites_qimg["$npc"] = sp_q
                    if "$npc" not in self._sprites_pil and sp_pil is not None:
                        self._sprites_pil["$npc"] = sp_pil
                    if "$npc" not in self._portraits_qimg and pt_q is not None:
                        self._portraits_qimg["$npc"] = pt_q

                cast_names = self._collect_event_vanilla_actors(self.current_event())
                for actor_id in sorted(cast_names):
                    sp_q, sp_pil, pt_q = self._load_vanilla_actor_art(cr, actor_id)
                    if sp_q is not None:
                        self._sprites_qimg[actor_id] = sp_q
                    if sp_pil is not None:
                        self._sprites_pil[actor_id] = sp_pil
                    if pt_q is not None:
                        self._portraits_qimg[actor_id] = pt_q

        def _load_event_qimg(ref: Any) -> QImage | None:
            if isinstance(ref, str) and ref in self._pending_asset_bytes:
                try:
                    with Image.open(io.BytesIO(self._pending_asset_bytes[ref])) as im:
                        return image_from_pixels(im.convert("RGBA"))
                except OSError:
                    return None
            if proj_root is not None:
                try:
                    path = resolve_event_asset_path(ref, proj_root)
                except EventAssetError:
                    path = None
                if path is not None and path.is_file():
                    try:
                        with Image.open(path) as im:
                            return image_from_pixels(im.convert("RGBA"))
                    except OSError:
                        return None
            return None

        for rel, (kind, aid) in self._pending_asset_targets.items():
            if kind != "clip" or rel not in self._pending_asset_bytes:
                continue
            clip = self._assets.get_clip(aid)
            target_actor = clip.target_actor if clip is not None else "$npc"
            try:
                with Image.open(io.BytesIO(self._pending_asset_bytes[rel])) as im:
                    rgba = im.convert("RGBA")
                self._sprites_pil[target_actor] = rgba
                q = image_from_pixels(rgba)
                if q is not None:
                    self._sprites_qimg[target_actor] = q
            except OSError:
                pass

        def _staged_ref(kind: str, aid: str) -> str | None:
            for rel, target in self._pending_asset_targets.items():
                if target == (kind, aid):
                    return rel
            return None

        for outfit in self._assets.outfits:
            q = _load_event_qimg(outfit.sprite_ref or _staged_ref("outfit", outfit.id))
            if q is not None:
                self._outfit_sprites_qimg[outfit.id] = q
            pq = _load_event_qimg(outfit.portrait_ref or _staged_ref("outfit_portrait", outfit.id))
            if pq is not None:
                self._outfit_portraits_qimg[outfit.id] = pq
        for ta in self._assets.temp_actors:
            q = _load_event_qimg(ta.sprite_ref or _staged_ref("temp_actor", ta.id))
            if q is not None:
                self._temp_actor_qimg[ta.id] = q
        for prop in self._assets.props:
            q = _load_event_qimg(prop.texture_ref or _staged_ref("prop", prop.id))
            if q is not None:
                self._prop_textures_qimg[prop.id] = q

        self.canvas.set_studio_assets(
            sprites=self._sprites_qimg,
            portraits=self._portraits_qimg,
            outfit_sprites=self._outfit_sprites_qimg,
            outfit_portraits=self._outfit_portraits_qimg,
            temp_actor_sprites=self._temp_actor_qimg,
            prop_textures=self._prop_textures_qimg,
            game_root=self._game_root,
            farmer_pil_sheet=self._sprites_pil.get("farmer"),
        )
        self._loaded_artwork_sig = self._artwork_signature()

    def _effective_map_ref(self, map_ref: MapRef) -> MapRef:
        if map_ref.kind == "cutscene_map":
            cm = self._assets.get_cutscene_map(map_ref.target_id)
            if cm is not None and cm.seed_vanilla_map and not cm.tmx_ref:
                return MapRef(
                    kind="vanilla",
                    target_id=cm.seed_vanilla_map,
                    season_override=map_ref.season_override,
                )
        return map_ref

    def _map_asset_mtime(self, map_ref: MapRef) -> float | None:
        proj_root = self._project_root()
        if proj_root is None:
            return None
        if map_ref.kind == "cutscene_map":
            cm = self._assets.get_cutscene_map(map_ref.target_id)
            if cm is not None and cm.tmx_ref:
                try:
                    p = resolve_event_asset_path(cm.tmx_ref, proj_root)
                except EventAssetError:
                    p = None
                if p is not None and p.is_file():
                    try:
                        return p.stat().st_mtime
                    except OSError:
                        return None
        elif map_ref.kind == "world_location":
            for loc in self._world.get("locations", []):
                if isinstance(loc, dict) and str(loc.get("internal_name") or "") == map_ref.target_id:
                    raw_map = loc.get("map_file") or loc.get("tmx") or ""
                    if isinstance(raw_map, str) and raw_map:
                        p = proj_root / raw_map
                        if p.is_file():
                            try:
                                return p.stat().st_mtime
                            except OSError:
                                return None
        return None

    def _map_cache_key(self, map_ref: MapRef, ev: StoryEvent | None = None) -> tuple[str, str, str, float | None]:
        effective_ref = self._effective_map_ref(map_ref)
        active_ev = ev if ev is not None else self.current_event()
        season = (
            effective_ref.season_override
            or (active_ev.trigger.seasons[0] if (active_ev is not None and active_ev.trigger.seasons) else "spring")
        )
        return (effective_ref.kind, effective_ref.target_id, season, self._map_asset_mtime(effective_ref))

    def _ensure_stage_map_loaded(self, map_ref: MapRef) -> None:
        self._deferred_map_ref = None
        effective_ref = self._effective_map_ref(map_ref)
        ev = self.current_event()
        key = self._map_cache_key(map_ref, ev)
        if key == self._loaded_map_key:
            return
        self._loaded_map_key = key
        if not self._game_root and self._project_file is None:
            return
        doc = {
            **self._document_ref,
            "character": self._character,
            "world": self._world,
            "event_assets": self.dump_event_assets(),
        }
        season = key[2]
        self.canvas.load_map_async(
            doc,
            self._project_file,
            effective_ref,
            game_root=self._game_root,
            season=season,
        )
