"""Clean, airy Storyboard Strip for Heart Events Studio.

Displays:
- Branch breadcrumb bar when editing inside a story branch
- Refined scene divider headers (`Scene 1 · Maren's Parlor` + subtle `Edit` button)
- Compact, scannable moment cards with handcrafted pixel icons, clean human
  dialogue snippets (zero raw `@`/`$h`/`#$b#`), and inline gold pill tags
- Inline Quick Reply option pills and Story Branch lane buttons
- Warm amber placeholder action chips when custom art needs painting/building
- Subtle `After event` / `Branch ending` footer row (optional)
- Single slim 34px Moment-Focused footer (`+ Action moment`, `+ Line`, `+ Scene cut`)
"""
from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import QMimeData, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.event_assets import EventAssetPack
from meetcute_core.locations import location_name
from meetcute_core.story import (
    ActorFx,
    ActorMotion,
    Beat,
    CameraAction,
    ChoiceAnchor,
    ChoiceBranch,
    Cue,
    DialogueAnchor,
    FadeAnchor,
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
)
from .dialogue_codec import clean_story_snippet
from .icons import event_icon, event_icon_pixmap
from ..skin import COLORS


_MIME_STEP_DRAG = "application/x-meetcute-step-drag"

_EMOTE_NAMES = {
    4: "Sweat",
    8: "Question",
    12: "Angry",
    16: "Exclamation",
    20: "Heart",
    24: "Sleep",
    28: "Sad",
    32: "Happy",
    36: "Cross",
    40: "Pause",
    52: "Game",
    56: "Music",
    60: "Awkward",
}

_FACING_ARROWS = {0: "↑", 1: "→", 2: "↓", 3: "←"}


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


class _FlowLayout(QLayout):
    """Lightweight wrapping horizontal flow layout for compact inline pill tags."""

    def __init__(self, parent=None, *, h_spacing: int = 4, v_spacing: int = 4):
        super().__init__(parent)
        self._items: list = []
        self._h_spacing = h_spacing
        self._v_spacing = v_spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, max(1, width), 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = effective.x()
        y = effective.y()
        line_height = 0
        for item in self._items:
            w = item.widget()
            if w is not None and w.isHidden():
                continue
            hint = item.sizeHint()
            next_x = x + hint.width() + self._h_spacing
            if next_x - self._h_spacing > effective.right() + 1 and line_height > 0:
                x = effective.x()
                y += line_height + self._v_spacing
                next_x = x + hint.width() + self._h_spacing
                line_height = 0
            if not test_only:
                max_w = max(24, effective.right() - x + 1)
                item.setGeometry(QRect(QPoint(x, y), QSize(min(hint.width(), max_w), hint.height())))
            x = next_x
            line_height = max(line_height, hint.height())
        return y + line_height - rect.y() + m.bottom()


def _actor_label(actor_id: str, actor_names: dict[str, str]) -> str:
    if actor_id in actor_names:
        return actor_names[actor_id]
    if actor_id == "farmer":
        return "Farmer"
    if actor_id == "$npc":
        return "Your character"
    return actor_id.removeprefix("temp:")


def _cue_icon_name(cue: Cue) -> str:
    if isinstance(cue, SpriteAction):
        return "kiss" if cue.mode == "kiss_frame" else ("stop" if cue.mode == "stop" else "pose")
    if isinstance(cue, ActorMotion):
        return "walk"
    if isinstance(cue, WalkAction):
        return "walk"
    if isinstance(cue, ActorFx):
        return "dialogue" if cue.effect == "text_above_head" else "sparkle"
    if isinstance(cue, OutfitAction):
        return "palette"
    if isinstance(cue, PropAction):
        return "prop"
    if isinstance(cue, CameraAction):
        return "camera"
    if isinstance(cue, MoodAudioAction):
        return "music" if cue.mode in ("play_music", "stop_music", "play_sound", "stop_sound") else "lighting"
    if isinstance(cue, TileAction):
        return "scene"
    if isinstance(cue, StoryEffect):
        return "gift"
    if isinstance(cue, RawCommand):
        return "code"
    return "sparkle"


def summarize_cue(cue: Cue, assets: EventAssetPack, actor_names: dict[str, str]) -> str:
    """Plain-English one-line summary for a parallel action (zero emojis or domain jargon)."""
    if isinstance(cue, SpriteAction):
        who = _actor_label(cue.actor, actor_names)
        if cue.mode == "kiss_frame":
            return f"{who}: Kiss pose"
        if cue.mode == "stop":
            return f"{who}: Stop animation"
        if cue.mode == "animate":
            clip = assets.get_clip(cue.clip_id) if cue.clip_id else None
            cname = clip.name if clip and clip.name else "Animation clip"
            loop_tag = " (loop)" if cue.anim_mode == "loop" else ""
            return f"{who}: {cname}{loop_tag}"
        return f"{who}: Pose #{cue.frame}"
    if isinstance(cue, ActorMotion):
        who = _actor_label(cue.actor, actor_names)
        if cue.mode == "face":
            facing = 2 if cue.facing is None else cue.facing
            return f"{who}: Face {_FACING_ARROWS.get(facing, '↓')}"
        if cue.mode == "warp":
            return f"{who}: Move offstage" if cue.offstage else f"{who}: Place at ({cue.x}, {cue.y})"
        if cue.mode in ("position_offset", "draw_offset"):
            verb = "Slide" if cue.smooth_steps > 1 else "Offset"
            return f"{who}: {verb} ({cue.dx_px:+d}, {cue.dy_px:+d}px)"
        if cue.mode == "set_speed":
            return f"{who}: Walk speed {cue.speed}"
        if cue.mode == "stop_patrols":
            return "Stop looping patrols"
    if isinstance(cue, WalkAction):
        who = _actor_label(cue.actor, actor_names)
        if cue.waypoints:
            last = cue.waypoints[-1]
            return f"{who}: Walk to ({last.x}, {last.y})"
        return f"{who}: Walk path"
    if isinstance(cue, ActorFx):
        who = _actor_label(cue.actor, actor_names)
        if cue.effect == "emote":
            return f"{who}: {_EMOTE_NAMES.get(cue.emote_id, 'Emote')} emote"
        if cue.effect == "jump":
            return f"{who}: Jump"
        if cue.effect == "shake":
            return f"{who}: Shake ({cue.duration_ms / 1000:.1f}s)"
        if cue.effect == "text_above_head":
            snippet = (cue.text or "...")[:26]
            return f"{who}: “{snippet}”"
        if cue.effect == "jitter_start":
            return "Farmer: Start tremble"
        if cue.effect == "jitter_stop":
            return "Farmer: Stop tremble"
        if cue.effect == "eyes":
            return "Farmer: Change eyes"
        if cue.effect == "farmer_eat":
            return f"Farmer: Eat {cue.item_id or 'item'}"
        if cue.effect == "swim_start":
            return f"{who}: Enter water"
        if cue.effect == "swim_stop":
            return f"{who}: Leave water"
        if cue.effect == "hide_shadow":
            return f"{who}: Hide shadow"
        return f"{who}: Show shadow"
    if isinstance(cue, OutfitAction):
        who = _actor_label(cue.actor, actor_names)
        outfit = assets.get_outfit(cue.outfit_id) if cue.outfit_id else None
        if outfit is not None:
            return f"{who}: Wear “{outfit.name or outfit.suffix}”"
        if cue.raw_suffix:
            return f"{who}: Outfit “{cue.raw_suffix}”"
        return f"{who}: Default outfit"
    if isinstance(cue, PropAction):
        if cue.mode == "remove_prop":
            return "Clear temporary effects" if cue.clear_all else f"Remove prop {cue.instance_id or ''}".strip()
        if cue.mode == "spawn_prop":
            prop = assets.get_prop(cue.prop_asset_id)
            return f"Prop: {prop.name if prop else 'Custom prop'}"
        if cue.mode == "spawn_item":
            target = cue.item_id or cue.big_craftable_id or "Item"
            return f"Place item: {target}"
        if cue.mode == "spawn_temp_actor":
            ta = assets.get_temp_actor(cue.temp_actor_id)
            name = (ta.display_name or ta.name) if ta else (cue.instance_name or "Creature")
            return f"Spawn: {name}"
        preset_name = cue.preset.replace("_", " ").title()
        return f"Effect: {preset_name}"
    if isinstance(cue, CameraAction):
        if cue.mode == "follow_farmer":
            return "Camera: Follow Farmer"
        if cue.mode in ("pan_to_tile", "pan_to_actor"):
            return f"Camera pan ({cue.duration_ms / 1000:.1f}s)"
        if cue.mode == "snap_actor":
            return f"Camera on {_actor_label(cue.actor or '$npc', actor_names)}"
        return f"Camera at ({int(cue.x)}, {int(cue.y)})"
    if isinstance(cue, MoodAudioAction):
        if cue.mode == "play_music":
            return f"Music: {cue.track_or_cue or 'continue'}"
        if cue.mode == "stop_music":
            return "Stop music"
        if cue.mode == "play_sound":
            return f"Sound: {cue.track_or_cue or 'dwop'}"
        if cue.mode == "stop_sound":
            return f"Stop sound: {cue.track_or_cue}"
        if cue.mode == "glow":
            return f"Color glow ({cue.tint_hex})"
        if cue.mode == "stop_glow":
            return "Clear glow"
        if cue.mode == "color_pulse":
            return f"Color pulse ({len(cue.pulse_colors)})"
        if cue.mode == "ambient":
            return f"Lighting: {cue.lighting_mode.replace('_', ' ')}"
        if cue.mode == "bg_color":
            return f"Backdrop: {cue.tint_hex}"
        return "Fade curtain"
    if isinstance(cue, TileAction):
        if cue.mode == "do_action":
            return f"Map action ({cue.x}, {cue.y})"
        if cue.mode == "make_invisible":
            return f"Clear area ({cue.x}, {cue.y})"
        return f"Map tile ({cue.x}, {cue.y})"
    if isinstance(cue, StoryEffect):
        if cue.mode == "friendship":
            sign = "+" if cue.amount >= 0 else ""
            return f"{_actor_label(cue.actor, actor_names)} {sign}{cue.amount} pts"
        return f"{cue.mode.replace('_', ' ').title()}: {cue.target_id or cue.amount}"
    if isinstance(cue, RawCommand):
        first = cue.commands[0] if cue.commands else "(empty)"
        return f"Raw: {first[:26]}"
    return "Action"


def summarize_cue_pill(cue: Cue, assets: EventAssetPack, actor_names: dict[str, str]) -> str:
    """Short, scannable pill tag for inline display inside Storyboard step cards."""
    if isinstance(cue, SpriteAction):
        if cue.mode == "kiss_frame":
            return "Kiss pose"
        if cue.mode == "stop":
            return "Stop loop"
        if cue.mode == "animate":
            clip = assets.get_clip(cue.clip_id) if cue.clip_id else None
            cname = clip.name if clip and clip.name else "Animation"
            return cname[:20]
        return f"Pose #{cue.frame}"
    if isinstance(cue, ActorMotion):
        if cue.mode == "face":
            facing = 2 if cue.facing is None else cue.facing
            return f"Face {_FACING_ARROWS.get(facing, '↓')}"
        if cue.mode == "warp":
            return "Offstage" if cue.offstage else f"Move ({cue.x},{cue.y})"
        if cue.mode in ("position_offset", "draw_offset"):
            return "Slide" if cue.smooth_steps > 1 else "Offset"
        if cue.mode == "set_speed":
            return f"Speed {cue.speed}"
        return "Stop patrols"
    if isinstance(cue, WalkAction):
        return f"Walk ({_actor_label(cue.actor, actor_names)[:10]})"
    if isinstance(cue, ActorFx):
        if cue.effect == "emote":
            return f"{_EMOTE_NAMES.get(cue.emote_id, 'Emote')} emote"
        if cue.effect == "jump":
            return "Jump"
        if cue.effect == "shake":
            return "Shake"
        if cue.effect == "text_above_head":
            return f"Bubble: {(cue.text or '...')[:12]}"
        return cue.effect.replace("_", " ").title()
    if isinstance(cue, OutfitAction):
        outfit = assets.get_outfit(cue.outfit_id) if cue.outfit_id else None
        if outfit is not None:
            return (outfit.name or outfit.suffix)[:18]
        return cue.raw_suffix[:18] if cue.raw_suffix else "Default outfit"
    if isinstance(cue, PropAction):
        if cue.mode == "remove_prop":
            return "Clear FX"
        if cue.mode == "spawn_prop":
            prop = assets.get_prop(cue.prop_asset_id)
            return (prop.name if prop else "Prop")[:18]
        if cue.mode == "spawn_item":
            return f"Item {cue.item_id or cue.big_craftable_id or ''}".strip()[:18]
        if cue.mode == "spawn_temp_actor":
            ta = assets.get_temp_actor(cue.temp_actor_id)
            return ((ta.display_name or ta.name) if ta else "Cameo")[:18]
        return cue.preset.replace("_", " ").title()[:18]
    if isinstance(cue, CameraAction):
        if cue.mode == "follow_farmer":
            return "Follow Farmer"
        if cue.mode in ("pan_to_tile", "pan_to_actor"):
            return "Camera pan"
        return "Camera"
    if isinstance(cue, MoodAudioAction):
        if cue.mode == "play_music":
            return f"Music: {(cue.track_or_cue or 'keep')[:12]}"
        if cue.mode == "stop_music":
            return "Stop music"
        if cue.mode == "play_sound":
            return f"SFX: {(cue.track_or_cue or 'dwop')[:12]}"
        if cue.mode == "glow":
            return "Color glow"
        if cue.mode == "stop_glow":
            return "Clear glow"
        if cue.mode == "color_pulse":
            return "Color pulse"
        if cue.mode == "ambient":
            return "Lighting"
        return "Mood"
    if isinstance(cue, TileAction):
        return "Map action" if cue.mode == "do_action" else "Map tile"
    if isinstance(cue, StoryEffect):
        if cue.mode == "friendship":
            sign = "+" if cue.amount >= 0 else ""
            return f"{sign}{cue.amount} pts"
        return cue.mode.replace("_", " ").title()[:18]
    if isinstance(cue, RawCommand):
        first = (cue.commands[0] if cue.commands else "Raw").strip()
        cmd = first.split()[0] if first else ""
        if cmd == "specificTemporarySprite":
            return "Map effect"
        if cmd == "temporarySprite":
            return "Temp sprite"
        return first[:18]
    return "Action"


def _step_placeholders(step: Beat, assets: EventAssetPack) -> list[tuple[str, str, str]]:
    """Return [(asset_kind, asset_id, button_label), ...] for any placeholder assets used in step."""
    found: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, asset_id: str, label_text: str) -> None:
        key = (kind, asset_id)
        if key not in seen:
            seen.add(key)
            found.append((kind, asset_id, label_text))

    def scan_cues(cues: tuple[Cue, ...]) -> None:
        for cue in cues:
            if isinstance(cue, SpriteAction) and cue.clip_id:
                clip = assets.get_clip(cue.clip_id)
                if clip is not None and clip.placeholder:
                    add("clip", clip.id, f'Paint "{clip.name or "Pose clip"}"...')
            elif isinstance(cue, OutfitAction) and cue.outfit_id:
                outfit = assets.get_outfit(cue.outfit_id)
                if outfit is not None and outfit.placeholder:
                    add("outfit", outfit.id, f'Paint "{outfit.name or "Event outfit"}"...')
            elif isinstance(cue, PropAction):
                if cue.prop_asset_id:
                    prop = assets.get_prop(cue.prop_asset_id)
                    if prop is not None and prop.placeholder:
                        add("prop", prop.id, f'Paint "{prop.name or "Custom prop"}"...')
                if cue.temp_actor_id:
                    ta = assets.get_temp_actor(cue.temp_actor_id)
                    if ta is not None and ta.placeholder:
                        add("temp_actor", ta.id, f'Paint "{ta.display_name or ta.name or "Creature"}"...')

    scan_cues(step.cues)
    if isinstance(step.anchor, ChoiceAnchor):
        for opt in step.anchor.quick_options:
            for sub_beat in opt.beats:
                scan_cues(sub_beat.cues)
    return found


def is_step_non_blocking(step: Beat) -> bool:
    """True when step can merge cleanly into another step's 'At the same time' pills."""
    if step.anchor is None:
        return bool(step.cues)
    if isinstance(step.anchor, (WalkAction, RawCommand)):
        return not step.anchor.blocking
    return False


class _SceneHeaderCard(QFrame):
    """Clean, understated Scene Divider Header inside the Storyboard Strip."""

    selected = Signal(int)
    settingsClicked = Signal(int)
    placeholderClicked = Signal(str, str)

    def __init__(
        self,
        cut_index: int,
        cut: SceneCut,
        assets: EventAssetPack,
        *,
        world: dict[str, Any] | None = None,
        active: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.cut_index = cut_index
        self.setObjectName("sceneDividerCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        loc_title = location_name(cut.map_ref.target_id)
        if cut.map_ref.kind == "cutscene_map":
            cm = assets.get_cutscene_map(cut.map_ref.target_id)
            if cm is not None:
                loc_title = cm.name or cm.slug
        elif cut.map_ref.kind == "world_location" and isinstance(world, dict):
            for loc in world.get("locations", []):
                if isinstance(loc, dict) and str(loc.get("internal_name") or "") == cut.map_ref.target_id:
                    loc_title = str(loc.get("name") or loc_title)
                    break

        display_name = loc_title if (not cut.name or cut.name.lower() == "opening scene") else cut.name
        self.setAccessibleName(f"Scene {cut_index + 1}: {display_name}")

        border = COLORS["cedar_dark"] if active else COLORS["rule"]
        bg = COLORS["gold_soft"] if active else COLORS["highlight"]
        self.setStyleSheet(
            f"QFrame#sceneDividerCard {{ background: {bg}; border: 1px solid {border}; border-radius: 6px; }}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(9, 6, 8, 6)
        root.setSpacing(3)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)

        icon_lbl = QLabel()
        icon_lbl.setPixmap(event_icon_pixmap("scene", 14, tone="default" if active else "muted"))
        icon_lbl.setFixedSize(14, 14)
        top.addWidget(icon_lbl)

        heading = QLabel(f"Scene {cut_index + 1} · {display_name}")
        heading.setTextFormat(Qt.TextFormat.PlainText)
        heading.setStyleSheet(f"font-weight: 700; color: {COLORS['text']}; font-size: 12px;")
        heading.setWordWrap(True)
        top.addWidget(heading, 1)

        edit_btn = QToolButton()
        edit_btn.setText("Change place…")
        edit_btn.setFixedHeight(20)
        edit_btn.setStyleSheet(
            f"QToolButton {{ border-image: none; background: transparent; border: none; "
            f"padding: 0px 4px; min-height: 0px; min-width: 0px; color: {COLORS['muted']}; "
            f"font-size: 11px; font-weight: 600; }}"
            f"QToolButton:hover {{ color: {COLORS['text']}; text-decoration: underline; }}"
        )
        edit_btn.setToolTip("Change scene place, lighting, transition, and opening cast")
        edit_btn.setAccessibleName(f"Change place for scene {cut_index + 1}")
        edit_btn.clicked.connect(lambda _=False: self.settingsClicked.emit(cut_index))
        top.addWidget(edit_btn)
        root.addLayout(top)

        meta_parts: list[str] = []
        if display_name != loc_title:
            meta_parts.append(loc_title)
        if cut.ambient_mood.lighting_mode == "unlit_bright":
            meta_parts.append("Full bright")
        elif cut.ambient_mood.lighting_mode == "custom":
            meta_parts.append("Custom tint")
        n_cast = len(cut.actors)
        meta_parts.append(f"{n_cast} {'character' if n_cast == 1 else 'characters'}")
        sub = QLabel(" · ".join(meta_parts))
        sub.setTextFormat(Qt.TextFormat.PlainText)
        sub.setStyleSheet(f"color: {COLORS['muted']}; font-size: 11px;")
        root.addWidget(sub)

        if cut.map_ref.kind == "cutscene_map":
            cm = assets.get_cutscene_map(cut.map_ref.target_id)
            if cm is not None and cm.placeholder:
                chip = QPushButton(f'Build "{cm.name or cm.slug}" set...')
                chip.setIcon(event_icon("scene", 13, tone="warning"))
                chip.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                chip.setAccessibleName(f"Build cutscene set {cm.name or cm.slug}")
                chip.setStyleSheet(
                    f"QPushButton {{ border-image: none; background: {COLORS['warning_soft']}; "
                    f"border: 1px solid {COLORS['warning_rule']}; border-radius: 4px; "
                    f"padding: 3px 8px; min-height: 0px; color: {COLORS['warning']}; "
                    f"font-weight: 600; text-align: left; font-size: 11px; }}"
                )
                chip.clicked.connect(lambda _=False, cid=cm.id: self.placeholderClicked.emit("cutscene_map", cid))
                root.addWidget(chip)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(self.cut_index)
        super().mousePressEvent(event)


class _StepCard(QFrame):
    """Clean, readable Step Card with inline gold pill tags for parallel actions."""

    clicked = Signal(int, int)
    cueClicked = Signal(int, int, int)
    addActionClicked = Signal(int, int)
    deleteCueClicked = Signal(int, int, int)
    splitCueClicked = Signal(int, int, int)
    mergeWithPreviousClicked = Signal(int, int)
    mergeDropped = Signal(int, int, int)
    moveRequested = Signal(int, int, int)
    duplicateClicked = Signal(int, int)
    deleteClicked = Signal(int, int)
    quickOptionClicked = Signal(int, int, int)
    enterBranchClicked = Signal(str, str)
    placeholderClicked = Signal(str, str)

    def __init__(
        self,
        cut_index: int,
        beat_index: int,
        step_number: int,
        step: Beat,
        *,
        event: StoryEvent,
        assets: EventAssetPack,
        actor_names: dict[str, str],
        active: bool = False,
        highlighted: bool = False,
        active_cue_index: int | None = None,
        can_merge_prev: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.cut_index = cut_index
        self.beat_index = beat_index
        self.step = step
        self.step_id = step.id
        self._drag_start: QPoint | None = None
        self._non_blocking = is_step_non_blocking(step)
        self.setAcceptDrops(True)
        self.setObjectName("stepCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        icon_name, header_text, detail_text = self._describe_step(step_number, step, assets, actor_names)
        self.setAccessibleName(f"Step {step_number}: {header_text}")

        if highlighted:
            bg, border, left_bar = COLORS["gold_soft"], COLORS["gold"], COLORS["gold"]
        elif active:
            bg, border, left_bar = COLORS["paper"], COLORS["cedar_dark"], COLORS["accent"]
        else:
            bg, border, left_bar = COLORS["paper"], COLORS["rule"], COLORS["rule"]

        self.setStyleSheet(
            f"QFrame#stepCard {{ background: {bg}; border: 1px solid {border}; "
            f"border-left: 3px solid {left_bar}; border-radius: 6px; }}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(9, 7, 8, 7)
        root.setSpacing(4)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(5)

        step_icon = QLabel()
        step_icon.setPixmap(event_icon_pixmap(icon_name, 14, tone="accent" if active else "muted"))
        step_icon.setFixedSize(14, 14)
        head.addWidget(step_icon)

        title_lbl = QLabel(f"{step_number}. {header_text}")
        title_lbl.setTextFormat(Qt.TextFormat.PlainText)
        title_lbl.setWordWrap(True)
        title_lbl.setStyleSheet(
            f"font-weight: 700; color: {COLORS['accent_text'] if active else COLORS['text']}; font-size: 12px;"
        )
        head.addWidget(title_lbl, 1)

        menu_btn = QToolButton()
        menu_btn.setIcon(event_icon("more", 13, tone="muted"))
        menu_btn.setFixedSize(20, 20)
        menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu_btn.setAccessibleName(f"Step {step_number} options")
        menu_btn.setStyleSheet(
            f"QToolButton {{ border-image: none; border: none; background: transparent; padding: 0px; "
            f"min-height: 0px; min-width: 0px; border-radius: 4px; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; }}"
            "QToolButton::menu-indicator { image: none; width: 0px; }"
        )
        menu = QMenu(menu_btn)
        menu.addAction(event_icon("plus", 14), "Add parallel action...", lambda: self.addActionClicked.emit(cut_index, beat_index))
        if can_merge_prev and self._non_blocking:
            menu.addAction("Run with previous step", lambda: self.mergeWithPreviousClicked.emit(cut_index, beat_index))
        menu.addSeparator()
        menu.addAction("Move up", lambda: self.moveRequested.emit(cut_index, beat_index, -1))
        menu.addAction("Move down", lambda: self.moveRequested.emit(cut_index, beat_index, +1))
        menu.addAction(event_icon("copy", 14), "Duplicate step", lambda: self.duplicateClicked.emit(cut_index, beat_index))
        menu.addSeparator()
        menu.addAction(event_icon("trash", 14, tone="accent"), "Delete step", lambda: self.deleteClicked.emit(cut_index, beat_index))
        menu_btn.setMenu(menu)
        head.addWidget(menu_btn)
        root.addLayout(head)

        if detail_text:
            body_lbl = QLabel(detail_text)
            body_lbl.setTextFormat(Qt.TextFormat.PlainText)
            body_lbl.setWordWrap(True)
            body_lbl.setStyleSheet(f"color: {COLORS['muted']}; font-size: 12px;")
            root.addWidget(body_lbl)

        if isinstance(step.anchor, ChoiceAnchor):
            self._build_choice_preview(root, step.anchor, event)

        # Compact inline pill tags for actions happening during this moment
        if step.cues:
            pills_host = QWidget()
            pills_flow = _FlowLayout(pills_host, h_spacing=4, v_spacing=4)
            for c_idx, cue in enumerate(step.cues):
                is_active_cue = active and active_cue_index == c_idx
                pill = self._make_cue_pill(
                    c_idx,
                    cue,
                    summarize_cue_pill(cue, assets, actor_names),
                    summarize_cue(cue, assets, actor_names),
                    is_active=is_active_cue,
                )
                pills_flow.addWidget(pill)
            root.addWidget(pills_host)

        for kind, aid, chip_text in _step_placeholders(step, assets):
            chip = QPushButton(chip_text)
            chip.setIcon(event_icon("palette", 13, tone="warning"))
            chip.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            chip.setAccessibleName(chip_text)
            chip.setStyleSheet(
                f"QPushButton {{ border-image: none; background: {COLORS['warning_soft']}; "
                f"border: 1px solid {COLORS['warning_rule']}; border-radius: 4px; "
                f"padding: 3px 8px; min-height: 0px; color: {COLORS['warning']}; "
                f"font-weight: 600; text-align: left; font-size: 11px; }}"
                f"QPushButton:hover {{ border-image: none; background: {COLORS['gold_soft']}; }}"
            )
            chip.clicked.connect(lambda _=False, k=kind, i=aid: self.placeholderClicked.emit(k, i))
            root.addWidget(chip)

    def _make_cue_pill(
        self,
        cue_idx: int,
        cue: Cue,
        short_label: str,
        full_tip: str,
        *,
        is_active: bool,
    ) -> QFrame:
        pill = QFrame()
        pill.setObjectName("cuePill")
        bg = COLORS["accent_soft"] if is_active else COLORS["gold_soft"]
        border = COLORS["accent"] if is_active else COLORS["gold_rule"]
        ink = COLORS["accent_text"] if is_active else COLORS["gold_ink"]
        pill.setStyleSheet(
            f"QFrame#cuePill {{ background: {bg}; border: 1px solid {border}; border-radius: 10px; }}"
        )
        pl = QHBoxLayout(pill)
        pl.setContentsMargins(6, 1, 4, 1)
        pl.setSpacing(3)

        btn = QToolButton()
        btn.setText(short_label)
        btn.setToolTip(f"{full_tip} (click to edit, right-click for options)")
        btn.setAccessibleName(f"Edit parallel action {cue_idx + 1}: {full_tip}")
        btn.setFixedHeight(18)
        btn.setStyleSheet(
            f"QToolButton {{ border-image: none; background: transparent; border: none; "
            f"padding: 0px; min-height: 0px; min-width: 0px; font-size: 10px; font-weight: 600; color: {ink}; }}"
        )
        btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        btn.customContextMenuRequested.connect(
            lambda _pos, idx=cue_idx, w=btn: self._open_cue_pill_menu(idx, w)
        )
        btn.clicked.connect(lambda _=False, idx=cue_idx: self.cueClicked.emit(self.cut_index, self.beat_index, idx))
        pl.addWidget(btn)

        rm = QToolButton()
        rm.setText("×")
        rm.setFixedSize(14, 14)
        rm.setToolTip("Remove action")
        rm.setAccessibleName(f"Remove parallel action {cue_idx + 1}")
        rm.setStyleSheet(
            f"QToolButton {{ border-image: none; background: transparent; border: none; "
            f"padding: 0px; min-height: 0px; min-width: 0px; font-size: 11px; font-weight: 700; color: {ink}; }}"
            f"QToolButton:hover {{ color: {COLORS['accent']}; }}"
        )
        rm.clicked.connect(lambda _=False, idx=cue_idx: self.deleteCueClicked.emit(self.cut_index, self.beat_index, idx))
        pl.addWidget(rm)
        return pill

    def _open_cue_pill_menu(self, cue_idx: int, anchor: QWidget) -> None:
        menu = QMenu(anchor)
        menu.addAction("Edit action", lambda: self.cueClicked.emit(self.cut_index, self.beat_index, cue_idx))
        menu.addAction("Split into its own step", lambda: self.splitCueClicked.emit(self.cut_index, self.beat_index, cue_idx))
        menu.addSeparator()
        menu.addAction("Remove action", lambda: self.deleteCueClicked.emit(self.cut_index, self.beat_index, cue_idx))
        menu.exec(anchor.mapToGlobal(QPoint(0, anchor.height())))

    def _build_choice_preview(self, root: QVBoxLayout, choice: ChoiceAnchor, event: StoryEvent) -> None:
        class _ElidedChoiceBtn(QPushButton):
            def __init__(self_btn, full_text: str, parent=None):
                super().__init__(full_text, parent)
                self_btn._full_text = full_text
                self_btn.setToolTip(full_text)

            def _sync_elide(self_btn) -> None:
                avail = max(36, self_btn.width() - 16)
                fm = self_btn.fontMetrics()
                elided = fm.elidedText(self_btn._full_text, Qt.TextElideMode.ElideRight, avail)
                QPushButton.setText(self_btn, elided)

            def resizeEvent(self_btn, ev) -> None:
                super().resizeEvent(ev)
                self_btn._sync_elide()

            def showEvent(self_btn, ev) -> None:
                super().showEvent(ev)
                self_btn._sync_elide()

        if choice.mode == "quick_reply":
            box = QVBoxLayout()
            box.setSpacing(3)
            for idx, opt in enumerate(choice.quick_options):
                sub_count = len(opt.beats)
                lbl_txt = f"{chr(65 + idx)}: {opt.label or 'Option'} ({sub_count} reply {'step' if sub_count == 1 else 'steps'})"
                pill = _ElidedChoiceBtn(lbl_txt)
                pill.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                pill.setAccessibleName(f"Quick reply option {idx + 1}: {opt.label}")
                pill.setStyleSheet(
                    f"QPushButton {{ border-image: none; background: {COLORS['highlight']}; border: 1px solid {COLORS['rule']}; "
                    f"border-radius: 4px; padding: 2px 7px; min-height: 20px; text-align: left; font-size: 11px; color: {COLORS['text']}; }}"
                    f"QPushButton:hover {{ border-image: none; border-color: {COLORS['cedar_dark']}; }}"
                )
                pill.clicked.connect(lambda _=False, oi=idx: self.quickOptionClicked.emit(self.cut_index, self.beat_index, oi))
                box.addWidget(pill)
            root.addLayout(box)
        elif choice.mode == "branch":
            lanes = QVBoxLayout()
            lanes.setSpacing(3)
            for idx, opt in enumerate(choice.branch_options):
                br = event.branches.get(opt.branch_id)
                seg_n = len(br.segments) if br is not None else 0
                tail = "Rejoins" if (br is not None and br.rejoin) else "Ends here"
                btn = _ElidedChoiceBtn(f"Branch {chr(65 + idx)}: {opt.label or opt.branch_id} · {seg_n} · {tail} →")
                btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                btn.setAccessibleName(f"Open story branch {opt.label or opt.branch_id}")
                btn.setStyleSheet(
                    f"QPushButton {{ border-image: none; background: {COLORS['highlight']}; border: 1px solid {COLORS['cedar_mid']}; "
                    f"border-radius: 4px; padding: 3px 7px; min-height: 22px; text-align: left; font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
                    f"QPushButton:hover {{ border-image: none; background: {COLORS['selected']}; }}"
                )
                btn.clicked.connect(
                    lambda _=False, bid=opt.branch_id, lbl=(opt.label or f"Branch {chr(65 + idx)}"): self.enterBranchClicked.emit(bid, lbl)
                )
                lanes.addWidget(btn)
            root.addLayout(lanes)
        elif choice.mode == "conditional_branch":
            lanes = QVBoxLayout()
            lanes.setSpacing(3)
            cond = choice.condition_flag_or_answer or "flag"
            for label_prefix, bid in (
                (f"If “{cond}”", choice.if_true_branch_id),
                ("Otherwise", choice.if_false_branch_id or ""),
            ):
                if not bid:
                    continue
                br = event.branches.get(bid)
                seg_n = len(br.segments) if br is not None else 0
                btn = _ElidedChoiceBtn(f"{label_prefix} · {seg_n} item(s) →")
                btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                btn.setAccessibleName(f"Open conditional branch {label_prefix}")
                btn.setStyleSheet(
                    f"QPushButton {{ border-image: none; background: {COLORS['highlight']}; border: 1px solid {COLORS['cedar_mid']}; "
                    f"border-radius: 4px; padding: 3px 7px; min-height: 22px; text-align: left; font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
                )
                btn.clicked.connect(lambda _=False, b=bid, lp=label_prefix: self.enterBranchClicked.emit(b, lp))
                lanes.addWidget(btn)
            root.addLayout(lanes)
        elif choice.mode == "set_split":
            opts = "  |  ".join(choice.split_options) or "Option 1 | Option 2"
            lbl = QLabel(f"Split options: {opts}")
            lbl.setTextFormat(Qt.TextFormat.PlainText)
            lbl.setWordWrap(True)
            lbl.setStyleSheet(f"color: {COLORS['muted']}; font-size: 11px;")
            root.addWidget(lbl)

    def _describe_step(
        self,
        step_number: int,
        step: Beat,
        assets: EventAssetPack,
        actor_names: dict[str, str],
    ) -> tuple[str, str, str]:
        anc = step.anchor
        farmer_name = actor_names.get("farmer", "Farmer") or "Farmer"
        if isinstance(anc, DialogueAnchor):
            if anc.style == "message":
                who = "Narrator"
            elif anc.style == "banner":
                who = "Banner"
            elif anc.style == "split_speak":
                who = f"{_actor_label(anc.actor, actor_names)} (Split)"
            else:
                who = _actor_label(anc.actor, actor_names)
            raw_text = " / ".join(anc.split_texts) if anc.style == "split_speak" else anc.text
            clean = clean_story_snippet(raw_text, farmer_name=farmer_name, max_len=78)
            snippet = f"“{clean}”" if clean else "Empty line"
            return "dialogue", who, snippet
        if isinstance(anc, WalkAction):
            who = _actor_label(anc.actor, actor_names)
            if anc.waypoints:
                end = anc.waypoints[-1]
                n_stops = len(anc.waypoints)
                stop_word = "stop" if n_stops == 1 else "stops"
                return "walk", f"Walk · {who}", f"To ({end.x}, {end.y}) · {n_stops} {stop_word}"
            return "walk", f"Walk · {who}", "Click tiles on the stage to plot a path"
        if isinstance(anc, PauseAnchor):
            secs = f"{anc.duration_ms / 1000:.2f}".rstrip("0").rstrip(".")
            return "clock", f"Pause {secs}s", ""
        if isinstance(anc, WaitMotionAnchor):
            if anc.mode == "actor" and anc.actor:
                return "clock", f"Wait for {_actor_label(anc.actor, actor_names)}", ""
            return "clock", "Wait for walkers", ""
        if isinstance(anc, FadeAnchor):
            if anc.use_fade_unfade:
                return "lighting", "Fade and reveal", ""
            return "lighting", ("Fade to black" if anc.direction == "to_black" else "Fade to clear"), ""
        if isinstance(anc, ChoiceAnchor):
            mode_lbl = {
                "quick_reply": f"Quick reply ({len(anc.quick_options)})",
                "branch": f"Story branch ({len(anc.branch_options)})",
                "conditional_branch": "Conditional branch",
                "set_split": f"Split question ({len(anc.split_options)})",
            }.get(anc.mode, "Choice")
            prompt = anc.prompt.strip()
            return "choice", mode_lbl, (f"“{prompt[:72]}”" if prompt else "")
        if isinstance(anc, RawCommand):
            first = anc.commands[0] if anc.commands else "(empty)"
            return "code", f"Raw command ({len(anc.commands)})", first[:68]
        if step.label:
            return (_cue_icon_name(step.cues[0]) if step.cues else "sparkle"), step.label, ""
        if step.cues:
            return (
                _cue_icon_name(step.cues[0]),
                summarize_cue(step.cues[0], assets, actor_names),
                f"+ {len(step.cues) - 1} more action(s)" if len(step.cues) > 1 else "",
            )
        return "sparkle", f"Step {step_number}", "Choose an action"

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = event.position().toPoint()
            self.clicked.emit(self.cut_index, self.beat_index)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if (
            self._drag_start is not None
            and event.buttons() & Qt.MouseButton.LeftButton
            and (event.position().toPoint() - self._drag_start).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            drag = QDrag(self)
            mime = QMimeData()
            payload = json.dumps(
                {
                    "cut_index": self.cut_index,
                    "beat_index": self.beat_index,
                    "non_blocking": self._non_blocking,
                }
            ).encode("utf-8")
            mime.setData(_MIME_STEP_DRAG, payload)
            drag.setMimeData(mime)
            drag.exec(Qt.DropAction.MoveAction)
            self._drag_start = None
        super().mouseMoveEvent(event)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasFormat(_MIME_STEP_DRAG):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:
        if not event.mimeData().hasFormat(_MIME_STEP_DRAG):
            super().dropEvent(event)
            return
        try:
            data = json.loads(bytes(event.mimeData().data(_MIME_STEP_DRAG)).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return
        src_cut = int(data.get("cut_index", -1))
        src_beat = int(data.get("beat_index", -1))
        non_blocking = bool(data.get("non_blocking", False))
        if src_cut == self.cut_index and src_beat != self.beat_index and src_beat >= 0:
            if non_blocking:
                self.mergeDropped.emit(self.cut_index, src_beat, self.beat_index)
            else:
                self.moveRequested.emit(self.cut_index, src_beat, self.beat_index - src_beat)
            event.acceptProposedAction()


class StoryboardStrip(QFrame):
    """Scrollable Storyboard Strip with clean Scene/Step cards, After event footer, and slim Add-Step row."""

    sceneSelected = Signal(int)
    sceneSettingsRequested = Signal(int)
    stepSelected = Signal(int, int)
    cueSelected = Signal(int, int, int)
    aftermathSelected = Signal()
    branchAftermathSelected = Signal(str)
    quickAddRequested = Signal(str)
    addParallelActionRequested = Signal(int, int)
    deleteCueRequested = Signal(int, int, int)
    splitCueRequested = Signal(int, int, int)
    mergeStepWithPreviousRequested = Signal(int, int)
    mergeStepIntoTargetRequested = Signal(int, int, int)
    moveStepRequested = Signal(int, int, int)
    duplicateStepRequested = Signal(int, int)
    deleteStepRequested = Signal(int, int)
    quickOptionSelected = Signal(int, int, int)
    enterBranchRequested = Signal(str, str)
    breadcrumbPopped = Signal(int)
    placeholderFixRequested = Signal(str, str)

    def __init__(self, parent=None, *, show_aftermath_footer: bool = True):
        super().__init__(parent)
        self.setObjectName("storyboardStrip")
        self.setAccessibleName("Event storyboard steps")
        self._step_cards: dict[str, _StepCard] = {}
        self._highlighted_beat_id: str = ""
        self._show_aftermath_footer: bool = bool(show_aftermath_footer)
        self._build_ui()

    @property
    def show_aftermath_footer(self) -> bool:
        return self._show_aftermath_footer

    def set_show_aftermath_footer(self, visible: bool) -> None:
        self._show_aftermath_footer = bool(visible)

    def _build_ui(self) -> None:
        self.setStyleSheet(
            f"QFrame#storyboardStrip {{ background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 7px; }}"
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.breadcrumb_bar = QFrame()
        self.breadcrumb_bar.setObjectName("branchBreadcrumb")
        self.breadcrumb_bar.setStyleSheet(
            f"QFrame#branchBreadcrumb {{ background: {COLORS['gold_soft']}; "
            f"border-bottom: 1px solid {COLORS['gold_rule']}; "
            f"border-top-left-radius: 6px; border-top-right-radius: 6px; }}"
        )
        self.breadcrumb_layout = QHBoxLayout(self.breadcrumb_bar)
        self.breadcrumb_layout.setContentsMargins(8, 5, 8, 5)
        self.breadcrumb_layout.setSpacing(4)
        self.breadcrumb_bar.setVisible(False)
        root.addWidget(self.breadcrumb_bar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self.body_widget = QWidget()
        self.body_widget.setObjectName("storyboardBody")
        self.body_widget.setStyleSheet(
            f"QWidget#storyboardBody {{ background: {COLORS['page']}; }}"
            "QWidget#storyboardBody QLabel { background: transparent; }"
        )
        self.body_layout = QVBoxLayout(self.body_widget)
        self.body_layout.setContentsMargins(8, 8, 8, 8)
        self.body_layout.setSpacing(6)
        self.body_layout.addStretch()
        self.scroll.setWidget(self.body_widget)
        root.addWidget(self.scroll, 1)

        # ONE clean 34px Moment-Focused footer: + Action moment | + Line | + Scene cut
        add_bar = QFrame()
        add_bar.setObjectName("quickAddBar")
        add_bar.setFixedHeight(34)
        add_bar.setStyleSheet(
            f"QFrame#quickAddBar {{ background: {COLORS['paper']}; "
            f"border-top: 1px solid {COLORS['rule']}; "
            f"border-bottom-left-radius: 6px; border-bottom-right-radius: 6px; }}"
        )
        al = QHBoxLayout(add_bar)
        al.setContentsMargins(4, 4, 4, 4)
        al.setSpacing(3)

        self.quick_buttons: dict[str, QToolButton] = {}
        quick_btn_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['highlight']}; border: 1px solid {COLORS['rule']}; "
            f"border-radius: 5px; padding: 0px 3px; min-height: 24px; min-width: 0px; font-size: 10px; font-weight: 600; color: {COLORS['text']}; }}"
            f"QToolButton:hover {{ border-image: none; background: {COLORS['gold_soft']}; border-color: {COLORS['cedar_dark']}; }}"
        )
        for key, text, tip, stretch in (
            ("action_moment", "+ Action moment", "Add a silent cinematic moment for walks, poses, props, or camera", 15),
            ("dialogue", "+ Line", "Add a spoken dialogue moment", 7),
            ("switch_scene", "+ Scene cut", "Cut to another scene or private set", 11),
        ):
            btn = QToolButton()
            btn.setText(text)
            btn.setToolTip(tip)
            btn.setAccessibleName(tip)
            btn.setFixedHeight(25)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setStyleSheet(quick_btn_css)
            btn.clicked.connect(lambda _=False, k=key: self.quickAddRequested.emit(k))
            self.quick_buttons[key] = btn
            al.addWidget(btn, stretch)
        root.addWidget(add_bar)

    def set_highlighted_beat(self, beat_id: str) -> None:
        self._highlighted_beat_id = beat_id or ""

    def scroll_to_beat(self, beat_id: str) -> bool:
        card = self._step_cards.get(beat_id)
        if card is None:
            return False
        self.scroll.ensureWidgetVisible(card, 12, 24)
        return True

    def rebuild(
        self,
        event: StoryEvent | None,
        assets: EventAssetPack,
        *,
        actor_names: dict[str, str],
        world: dict[str, Any] | None = None,
        selection_kind: str = "step",
        selected_cut: int = 0,
        selected_beat: int = -1,
        selected_cue: int | None = None,
        branch_stack: list[tuple[str, str]] | None = None,
        linked_life_count: int = 0,
        show_aftermath_footer: bool | None = None,
    ) -> None:
        self._step_cards.clear()
        _clear_layout(self.body_layout)

        stack = list(branch_stack or [])
        self._rebuild_breadcrumbs(stack)
        include_aftermath = (
            self._show_aftermath_footer
            if show_aftermath_footer is None
            else bool(show_aftermath_footer)
        )

        if event is None:
            empty = QLabel("Choose or create a heart event to start building steps.")
            empty.setTextFormat(Qt.TextFormat.PlainText)
            empty.setWordWrap(True)
            empty.setStyleSheet(f"color: {COLORS['muted']}; padding: 12px;")
            self.body_layout.addWidget(empty)
            self.body_layout.addStretch()
            return

        if stack:
            branch_id, branch_label = stack[-1]
            branch = event.branches.get(branch_id)
            if branch is not None:
                self._populate_branch_segments(
                    branch,
                    event=event,
                    assets=assets,
                    actor_names=actor_names,
                    selection_kind=selection_kind,
                    selected_cut=selected_cut,
                    selected_beat=selected_beat,
                    selected_cue=selected_cue,
                )
            else:
                missing = QLabel(f"Branch “{branch_label}” was not found.")
                missing.setTextFormat(Qt.TextFormat.PlainText)
                self.body_layout.addWidget(missing)
        else:
            step_counter = 0
            for c_idx, cut in enumerate(event.scenes):
                hdr = _SceneHeaderCard(
                    c_idx,
                    cut,
                    assets,
                    world=world,
                    active=(selection_kind == "scene" and selected_cut == c_idx),
                )
                hdr.selected.connect(self.sceneSelected.emit)
                hdr.settingsClicked.connect(self.sceneSettingsRequested.emit)
                hdr.placeholderClicked.connect(self.placeholderFixRequested.emit)
                self.body_layout.addWidget(hdr)

                if not cut.beats:
                    hint = QLabel("No moments yet — click + Action moment or + Line below.")
                    hint.setTextFormat(Qt.TextFormat.PlainText)
                    hint.setWordWrap(True)
                    hint.setStyleSheet(f"color: {COLORS['muted']}; font-size: 11px; padding: 4px 6px;")
                    self.body_layout.addWidget(hint)

                for b_idx, step in enumerate(cut.beats):
                    step_counter += 1
                    is_active = selection_kind == "step" and selected_cut == c_idx and selected_beat == b_idx
                    card = _StepCard(
                        c_idx,
                        b_idx,
                        step_counter,
                        step,
                        event=event,
                        assets=assets,
                        actor_names=actor_names,
                        active=is_active,
                        highlighted=(step.id == self._highlighted_beat_id and bool(self._highlighted_beat_id)),
                        active_cue_index=selected_cue if is_active else None,
                        can_merge_prev=(b_idx > 0),
                    )
                    self._connect_step_card(card)
                    self._step_cards[step.id] = card
                    self.body_layout.addWidget(card)

            if include_aftermath:
                self.body_layout.addWidget(
                    self._build_aftermath_card(
                        event,
                        active=(selection_kind == "aftermath"),
                        linked_life_count=linked_life_count,
                    )
                )

        self.body_layout.addStretch()

    def _populate_branch_segments(
        self,
        branch: ChoiceBranch,
        *,
        event: StoryEvent,
        assets: EventAssetPack,
        actor_names: dict[str, str],
        selection_kind: str,
        selected_cut: int,
        selected_beat: int,
        selected_cue: int | None,
    ) -> None:
        info = QFrame()
        info.setStyleSheet(
            f"QFrame {{ background: {COLORS['highlight']}; border: 1px solid {COLORS['rule']}; border-radius: 6px; }}"
        )
        il = QVBoxLayout(info)
        il.setContentsMargins(9, 6, 9, 6)
        il.setSpacing(2)
        end_tag = "Rejoins main scene" if branch.rejoin else f"Ends here ({branch.end_behavior.kind.replace('_', ' ')})"
        t = QLabel(f"Branch: {branch.name or branch.id}")
        t.setTextFormat(Qt.TextFormat.PlainText)
        t.setStyleSheet(f"font-weight: 700; color: {COLORS['text']}; font-size: 12px;")
        il.addWidget(t)
        s = QLabel(f"{len(branch.segments)} item(s) · {end_tag}")
        s.setTextFormat(Qt.TextFormat.PlainText)
        s.setStyleSheet(f"color: {COLORS['muted']}; font-size: 11px;")
        il.addWidget(s)
        self.body_layout.addWidget(info)

        step_num = 0
        for seg_idx, seg in enumerate(branch.segments):
            if isinstance(seg, SceneCut):
                hdr = _SceneHeaderCard(
                    seg_idx,
                    seg,
                    assets,
                    active=(selection_kind == "scene" and selected_cut == seg_idx),
                )
                hdr.selected.connect(self.sceneSelected.emit)
                hdr.settingsClicked.connect(self.sceneSettingsRequested.emit)
                hdr.placeholderClicked.connect(self.placeholderFixRequested.emit)
                self.body_layout.addWidget(hdr)

                for b_idx, inner_step in enumerate(seg.beats):
                    step_num += 1
                    is_active = selection_kind == "step" and selected_cut == seg_idx and selected_beat == b_idx
                    card = _StepCard(
                        seg_idx,
                        b_idx,
                        step_num,
                        inner_step,
                        event=event,
                        assets=assets,
                        actor_names=actor_names,
                        active=is_active,
                        highlighted=(inner_step.id == self._highlighted_beat_id and bool(self._highlighted_beat_id)),
                        active_cue_index=selected_cue if is_active else None,
                        can_merge_prev=(b_idx > 0),
                    )
                    self._connect_step_card(card)
                    self._step_cards[inner_step.id] = card
                    self.body_layout.addWidget(card)
            else:
                step_num += 1
                is_active = selection_kind == "step" and selected_cut < 0 and selected_beat == seg_idx
                card = _StepCard(
                    -1,
                    seg_idx,
                    step_num,
                    seg,
                    event=event,
                    assets=assets,
                    actor_names=actor_names,
                    active=is_active,
                    highlighted=(seg.id == self._highlighted_beat_id and bool(self._highlighted_beat_id)),
                    active_cue_index=selected_cue if is_active else None,
                    can_merge_prev=(seg_idx > 0 and isinstance(branch.segments[seg_idx - 1], Beat)),
                )
                self._connect_step_card(card)
                self._step_cards[seg.id] = card
                self.body_layout.addWidget(card)

        self.body_layout.addWidget(
            self._build_branch_aftermath_card(
                branch,
                active=(selection_kind == "branch_aftermath"),
            )
        )

    def _build_footer_row(
        self,
        *,
        obj_name: str,
        title: str,
        summary_text: str,
        accessible_name: str,
        active: bool,
        on_click,
    ) -> QFrame:
        card = QFrame()
        card.setObjectName(obj_name)
        card.setCursor(Qt.CursorShape.PointingHandCursor)
        border = COLORS["cedar_dark"] if active else COLORS["rule"]
        bg = COLORS["gold_soft"] if active else COLORS["paper"]
        card.setStyleSheet(
            f"QFrame#{obj_name} {{ background: {bg}; border: 1px solid {border}; border-radius: 6px; }}"
        )
        row = QHBoxLayout(card)
        row.setContentsMargins(9, 7, 8, 7)
        row.setSpacing(6)

        icon_lbl = QLabel()
        icon_lbl.setPixmap(event_icon_pixmap("gift", 14, tone="default" if active else "muted"))
        icon_lbl.setFixedSize(14, 14)
        row.addWidget(icon_lbl)

        text_col = QLabel(f"{title} · {summary_text}")
        text_col.setTextFormat(Qt.TextFormat.PlainText)
        text_col.setWordWrap(True)
        text_col.setStyleSheet(f"color: {COLORS['text'] if active else COLORS['muted']}; font-size: 11px; font-weight: 600;")
        row.addWidget(text_col, 1)

        edit_btn = QToolButton()
        edit_btn.setText("Edit")
        edit_btn.setFixedHeight(20)
        edit_btn.setAccessibleName(accessible_name)
        edit_btn.setStyleSheet(
            f"QToolButton {{ border-image: none; background: transparent; border: none; "
            f"padding: 0px 4px; min-height: 0px; min-width: 0px; color: {COLORS['muted']}; "
            f"font-size: 11px; font-weight: 600; }}"
            f"QToolButton:hover {{ color: {COLORS['text']}; text-decoration: underline; }}"
        )
        edit_btn.clicked.connect(lambda _=False: on_click())
        row.addWidget(edit_btn)

        card.mousePressEvent = lambda ev: on_click() if ev.button() == Qt.MouseButton.LeftButton else None
        return card

    def _format_ending_summary(self, end_kind: str, return_location: str | None, af, *, rejoin: bool = False, linked_life_count: int = 0) -> str:
        pieces: list[str] = []
        if rejoin:
            pieces.append("Rejoins main scene")
        else:
            ending_label = "Standard ending" if end_kind == "standard" else end_kind.replace("_", " ").capitalize()
            pieces.append(ending_label)
        if return_location:
            pieces.append(f"Return to {location_name(return_location)}")
        if af.friendship_deltas:
            total_pts = sum(f.amount for f in af.friendship_deltas)
            pieces.append(f"{'+' if total_pts >= 0 else ''}{total_pts} pts")
        if af.items:
            pieces.append(f"{len(af.items)} item(s)")
        mail_n = len(af.mail_tomorrow) + len(af.mail_today)
        if mail_n:
            pieces.append(f"{mail_n} letter(s)")
        if af.flags_to_set:
            pieces.append(f"{len(af.flags_to_set)} flag(s)")
        if linked_life_count:
            pieces.append(f"{linked_life_count} daily life rule(s)")
        return " · ".join(pieces)

    def _build_branch_aftermath_card(self, branch: ChoiceBranch, *, active: bool) -> QFrame:
        summary = self._format_ending_summary(
            branch.end_behavior.kind,
            branch.end_behavior.return_location,
            branch.aftermath,
            rejoin=branch.rejoin,
        )
        return self._build_footer_row(
            obj_name="branchAftermathCard",
            title="Branch ending",
            summary_text=summary,
            accessible_name=f"Edit ending and rewards for branch {branch.name or branch.id}",
            active=active,
            on_click=lambda bid=branch.id: self.branchAftermathSelected.emit(bid),
        )

    def _build_aftermath_card(
        self,
        event: StoryEvent,
        *,
        active: bool,
        linked_life_count: int,
    ) -> QFrame:
        summary = self._format_ending_summary(
            event.end_behavior.kind,
            event.end_behavior.return_location,
            event.aftermath,
            linked_life_count=linked_life_count,
        )
        return self._build_footer_row(
            obj_name="aftermathSummaryCard",
            title="After event",
            summary_text=summary,
            accessible_name="Edit event ending and rewards",
            active=active,
            on_click=self.aftermathSelected.emit,
        )

    def _connect_step_card(self, card: _StepCard) -> None:
        card.clicked.connect(self.stepSelected.emit)
        card.cueClicked.connect(self.cueSelected.emit)
        card.addActionClicked.connect(self.addParallelActionRequested.emit)
        card.deleteCueClicked.connect(self.deleteCueRequested.emit)
        card.splitCueClicked.connect(self.splitCueRequested.emit)
        card.mergeWithPreviousClicked.connect(self.mergeStepWithPreviousRequested.emit)
        card.mergeDropped.connect(self.mergeStepIntoTargetRequested.emit)
        card.moveRequested.connect(self.moveStepRequested.emit)
        card.duplicateClicked.connect(self.duplicateStepRequested.emit)
        card.deleteClicked.connect(self.deleteStepRequested.emit)
        card.quickOptionClicked.connect(self.quickOptionSelected.emit)
        card.enterBranchClicked.connect(self.enterBranchRequested.emit)
        card.placeholderClicked.connect(self.placeholderFixRequested.emit)

    def _rebuild_breadcrumbs(self, stack: list[tuple[str, str]]) -> None:
        _clear_layout(self.breadcrumb_layout)
        if not stack:
            self.breadcrumb_bar.setVisible(False)
            return
        self.breadcrumb_bar.setVisible(True)
        root_btn = QToolButton()
        root_btn.setText("← Main scene")
        root_btn.setAccessibleName("Return to main scene")
        root_btn.setStyleSheet(
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; border: 1px solid {COLORS['gold_rule']}; "
            f"border-radius: 4px; padding: 2px 6px; min-height: 0px; min-width: 0px; font-size: 11px; font-weight: 700; color: {COLORS['gold_ink']}; }}"
        )
        root_btn.clicked.connect(lambda _=False: self.breadcrumbPopped.emit(0))
        self.breadcrumb_layout.addWidget(root_btn)

        for depth, (_bid, label_text) in enumerate(stack, start=1):
            sep = QLabel("›")
            sep.setTextFormat(Qt.TextFormat.PlainText)
            sep.setStyleSheet(f"color: {COLORS['gold_ink']}; font-weight: 700;")
            self.breadcrumb_layout.addWidget(sep)
            crumb = QToolButton()
            crumb.setText(label_text[:24])
            crumb.setAccessibleName(f"Branch breadcrumb {label_text}")
            crumb.setEnabled(depth < len(stack))
            crumb.setStyleSheet(
                f"QToolButton {{ border-image: none; background: transparent; border: none; padding: 0px; min-height: 0px; min-width: 0px; font-size: 11px; "
                f"font-weight: {'700' if depth == len(stack) else '600'}; color: {COLORS['gold_ink']}; }}"
            )
            crumb.clicked.connect(lambda _=False, d=depth: self.breadcrumbPopped.emit(d))
            self.breadcrumb_layout.addWidget(crumb)
        self.breadcrumb_layout.addStretch()
