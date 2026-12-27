"""Contextual Step, Scene, Aftermath & Story Notes Inspector for Heart Events Studio.

Zero nested tabs: adapts cleanly via QStackedWidget to whatever is currently
selected (Dialogue, Walk, Pose/Animation/Outfit, Props/FX/Creature, Camera,
Mood/Audio, Actor FX/Motion, Map Tile Action, Story Effect, Pause, Wait for
Walkers, Fade, Raw Command, Choice, Scene Setup, Aftermath, or Story Notes).
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, cast
import uuid

from PIL import Image
from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.dialogue_pages import BOX_LINES, EMOTIONS, dialogue_pages
from meetcute_core.event_assets import EventAssetPack
from meetcute_core.locations import location_name
from meetcute_core.story import (
    ActorFx,
    ActorMotion,
    ActorPlacement,
    Beat,
    BranchOption,
    CameraAction,
    ChoiceAnchor,
    ChoiceBranch,
    Cue,
    DialogueAnchor,
    EndBehaviorKind,
    FARMER_ONLY_EFFECTS,
    FadeAnchor,
    LightingMode,
    MAX_ACTORS_PER_CUT,
    MAX_QUICK_REPLY_OPTIONS,
    MoodAudioAction,
    OutfitAction,
    PauseAnchor,
    PropAction,
    QuickReplyOption,
    RawCommand,
    SceneCut,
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
)
from meetcute_core.story_compiler import validate_dialogue_text
from .aftermath_panel import AftermathPanel
from .beat_strip import _FlowLayout, summarize_cue, summarize_cue_pill
from .dialogue_codec import clean_story_snippet
from .icons import event_icon, event_icon_pixmap
from .prop_fx_picker import PropFxPicker
from .script_drawer import RawCommandEditor
from .sprite_frame_picker import SpriteFramePicker
from ..actor_picker import vanilla_actors
from ..dialogue_tools import EmotionBar
from ..schedule_time import install_wheel_guard
from ..skin import COLORS
from ..widgets import button, label


_OUTDOOR_VANILLA_MAPS = frozenset({
    "Town", "Beach", "Forest", "Mountain", "BusStop", "Railroad", "Backwoods",
    "Farm", "Woods", "Desert", "IslandSouth", "IslandNorth", "IslandWest",
    "IslandEast", "IslandSouthEast", "Summit",
})

_EMOTE_OPTIONS = (
    (20, "Heart"),
    (32, "Happy"),
    (16, "Exclamation (!)"),
    (8, "Question (?)"),
    (12, "Angry"),
    (28, "Sad"),
    (56, "Music note"),
    (24, "Sleep (Zzz)"),
    (40, "Pause (...)"),
    (36, "Cross"),
    (4, "Sweat"),
    (52, "Game"),
    (60, "Awkward"),
)

_TRANSITION_OPTIONS = (
    ("global_fade", "Slow fade to black"),
    ("fade", "Fast fade to black"),
    ("black_reveal", "Black screen reveal"),
    ("fade_unfade", "Fade & Unfade (wakeup)"),
    ("stay_black", "Stay dark (manual reveal)"),
    ("instant", "Instant cut"),
)

_MUSIC_OPTIONS = (
    ("continue", "Keep current music"),
    ("none", "Silence / ambient"),
    ("sweet", "Warm & tender"),
    ("sadpiano", "Quiet piano"),
    ("distantBanjo", "Cozy banjo"),
    ("jaunty", "Playful"),
    ("nightTime", "Evening crickets"),
    ("CloudCountry", "Dreamy"),
    ("AbigailFlute", "Soft flute"),
    ("starlight", "Starlight"),
    ("honkytonk", "Saloon lively"),
)

_END_KIND_OPTIONS = (
    ("standard", "Standard exit"),
    ("dialogue", "Post-event line"),
    ("warp_out", "Warp player outside"),
    ("dialogue_warp_out", "Post-event line & warp out"),
    ("position", "Place player at tile"),
    ("invisible", "Character leaves for the day"),
    ("invisible_warp_out", "Character leaves & warp out"),
    ("new_day", "End the day"),
    ("bed", "Go to bed"),
    ("wedding", "Wedding finale"),
)


def _pixmap_has_artwork(pixmap: QPixmap | None) -> bool:
    """Return True when ``pixmap`` contains at least one visible (non-transparent) pixel."""
    if pixmap is None or pixmap.isNull():
        return False
    img = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    raw = bytes(img.constBits())
    if not raw:
        return False
    return any(alpha > 10 for alpha in raw[3::4])


def _portrait_frames_from_qimage(img: QImage | None) -> list[QPixmap]:
    if img is None or img.isNull() or img.width() < 2:
        return []
    pix = QPixmap.fromImage(img)
    size = pix.width() // 2
    if size <= 0:
        return []
    return [
        pix.copy(col * size, row * size, size, size)
        for row in range(pix.height() // size)
        for col in range(2)
    ]


class _StudioEmotionBar(EmotionBar):
    """Real-portraits-only, compact expression grid for Heart Events Studio.

    Inherits ``EmotionBar`` for full compatibility while:
    - Filtering out completely transparent/blank portrait frames (e.g. blank #9)
    - Keeping crisp 28x28 icons in a compact 3-column grid
    """

    def __init__(self, edit, parent=None):
        super().__init__(edit, parent=parent, compact=False)
        self.next_talk.setVisible(False)
        self.new_box.setVisible(False)
        self.farmer.setVisible(False)
        self.feelings_layout.setHorizontalSpacing(4)
        self.feelings_layout.setVerticalSpacing(4)
        self._style_expression_widgets()

    def _style_expression_widgets(self) -> None:
        css = (
            f"QToolButton#painterToggle {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 5px; "
            f"padding: 2px 4px; min-height: 28px; max-height: 32px; min-width: 0px; "
            f"font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
            f"QToolButton#painterToggle:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_button']}; }}"
            f"QToolButton#painterToggle:checked {{ background: {COLORS['gold_soft']}; border: 1.5px solid {COLORS['cedar_dark']}; "
            f"color: {COLORS['text']}; font-weight: 700; }}"
        )
        self.setStyleSheet(css)
        for widget in (*self._base_widgets, *self._custom_widgets):
            widget.setIconSize(QSize(24, 24))
            widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            widget.setMinimumWidth(0)

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), 160), hint.height())

    def _sync_columns(self):
        if self.compact:
            return
        w = self.width()
        target = 3 if w >= 280 else 2
        if target != self._columns:
            self._reflow_feelings(target)

    def _reflow_feelings(self, columns):
        if self.compact:
            return
        self._columns = max(2, min(3, columns))
        all_widgets = [*self._base_widgets, *self._custom_widgets]
        for widget in all_widgets:
            self.feelings_layout.removeWidget(widget)
        visible_widgets = [w for w in all_widgets if not w.isHidden()]
        for col in range(7):
            self.feelings_layout.setColumnStretch(col, 1 if col < self._columns else 0)
        for position, widget in enumerate(visible_widgets):
            self.feelings_layout.addWidget(widget, position // self._columns, position % self._columns)
        self.updateGeometry()

    def set_portraits(self, frames):
        has_any_art = any(_pixmap_has_artwork(f) for f in frames)
        for emotion in EMOTIONS:
            widget = self.buttons[emotion.key]
            frame = frames[emotion.index] if emotion.index < len(frames) else None
            if has_any_art:
                has_art = _pixmap_has_artwork(frame)
                widget.setIcon(QIcon(frame) if has_art and frame is not None else QIcon())
                widget.setVisible(has_art)
            else:
                widget.setIcon(QIcon())
                widget.setVisible(True)

        # Rebuild custom portrait frame buttons ONLY for frames that actually have artwork!
        for widget in self._custom_widgets:
            self.feelings_layout.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        self._custom_widgets.clear()
        for idx in list(self._index_buttons):
            if idx >= len(EMOTIONS):
                self._index_buttons.pop(idx, None)

        if has_any_art:
            for offset, frame in enumerate(frames[len(EMOTIONS):]):
                if not _pixmap_has_artwork(frame):
                    continue
                frame_idx = len(EMOTIONS) + offset
                command = f"${frame_idx}"
                widget = self._feeling_button(
                    f"#{frame_idx}",
                    command,
                    f"Show custom portrait frame {frame_idx} ({command})",
                    f"Portrait frame {frame_idx} expression",
                )
                widget.setIcon(QIcon(frame))
                widget.setIconSize(QSize(24, 24))
                widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                widget.setMinimumWidth(0)
                widget.show()
                self._custom_widgets.append(widget)
                self._index_buttons[frame_idx] = widget

        self._style_expression_widgets()
        self._reflow_feelings(self._columns)
        self.sync_active()


_VALID_CUE_TYPES = (
    SpriteAction,
    ActorMotion,
    WalkAction,
    ActorFx,
    OutfitAction,
    PropAction,
    CameraAction,
    MoodAudioAction,
    TileAction,
    StoryEffect,
    RawCommand,
)

_COMPACT_ICON_CSS = (
    f"QToolButton {{ border-image: none; background: {COLORS['paper']}; border: 1px solid {COLORS['cedar_button']}; "
    f"border-radius: 4px; padding: 2px 4px; min-height: 22px; min-width: 22px; color: {COLORS['text']}; font-weight: 600; }}"
    f"QToolButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
    f"QToolButton:checked {{ border-image: none; background: {COLORS['gold_soft']}; border-color: {COLORS['gold']}; }}"
    "QToolButton::menu-indicator { image: none; width: 0px; }"
)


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


def _compact_combo(combo: QComboBox, min_chars: int = 4) -> QComboBox:
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(min_chars)
    combo.setMinimumWidth(0)
    combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    install_wheel_guard(combo)
    return combo


def _make_form() -> QFormLayout:
    form = QFormLayout()
    form.setSpacing(6)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    return form


def _make_scroll_page() -> tuple[QScrollArea, QVBoxLayout]:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    inner = QWidget()
    lay = QVBoxLayout(inner)
    lay.setContentsMargins(8, 6, 8, 8)
    lay.setSpacing(6)
    scroll.setWidget(inner)
    return scroll, lay


class _CollapsibleSection(QWidget):
    """Compact collapsed-by-default '▸ Advanced' drawer keeping child widgets live for lossless round-trip."""

    def __init__(self, title: str = "Advanced", parent=None, *, expanded: bool = False):
        super().__init__(parent)
        self._title = title
        self._expanded = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 2, 0, 0)
        root.setSpacing(4)

        self.toggle_btn = QToolButton()
        self.toggle_btn.setCheckable(True)
        self.toggle_btn.setAccessibleName(f"Toggle {title} options")
        self.toggle_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.toggle_btn.setStyleSheet(
            f"QToolButton {{ border-image: none; background: transparent; border: 1px solid {COLORS['rule']}; "
            f"border-radius: 5px; padding: 3px 8px; min-height: 22px; min-width: 0px; "
            f"text-align: left; font-size: 11px; font-weight: 600; color: {COLORS['muted']}; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['rule_strong']}; color: {COLORS['text']}; }}"
            f"QToolButton:checked {{ background: {COLORS['highlight']}; border-color: {COLORS['rule_strong']}; color: {COLORS['text']}; }}"
        )
        self.toggle_btn.toggled.connect(self.set_expanded)
        root.addWidget(self.toggle_btn)

        self.content = QFrame()
        self.content.setObjectName("inspectorAdvancedContent")
        self.content.setStyleSheet(
            f"QFrame#inspectorAdvancedContent {{ background: {COLORS['page']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 5px; }}"
        )
        self.body_layout = QVBoxLayout(self.content)
        self.body_layout.setContentsMargins(8, 8, 8, 8)
        self.body_layout.setSpacing(6)
        root.addWidget(self.content)

        self.set_expanded(expanded)

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = bool(expanded)
        with QSignalBlocker(self.toggle_btn):
            self.toggle_btn.setChecked(self._expanded)
        prefix = "▾" if self._expanded else "▸"
        self.toggle_btn.setText(f"{prefix} {self._title}")
        self.content.setVisible(self._expanded)


_ACTION_PALETTE_TILES: tuple[tuple[str, str, str, str], ...] = (
    ("walk", "walk", "Walk", "Plot a walk path on the stage"),
    ("sprite", "pose", "Pose && animation", "Set a pose or build a custom animation clip"),
    ("outfit", "palette", "Event outfit", "Change a character's sprite or matching portrait"),
    ("prop", "prop", "Props && effects", "Place props, cozy effects, creatures, or vehicles"),
    ("camera", "camera", "Camera", "Snap or pan the camera smoothly across the scene"),
    ("mood_audio", "music", "Mood && music", "Change music, sound effects, glow, or lighting"),
)


class _ActionPaletteWidget(QWidget):
    """6-Tile Visual Action Palette (Walk, Pose & animation, Event outfit, Props & effects, Camera, Mood & music + More)."""

    actionRequested = Signal(str)
    kissRequested = Signal()

    def __init__(self, parent=None, *, heading: str = "Add action to this moment"):
        super().__init__(parent)
        self.setObjectName("momentActionPalette")
        self.tile_buttons: dict[str, QToolButton] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        if heading:
            hdr = QLabel(heading)
            hdr.setTextFormat(Qt.TextFormat.PlainText)
            hdr.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {COLORS['muted']};")
            root.addWidget(hdr)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(5)
        grid.setVerticalSpacing(5)

        tile_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['cedar_button']}; border-radius: 6px; "
            f"padding: 4px 6px; min-height: 25px; min-width: 0px; "
            f"text-align: left; font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
            f"QToolButton:hover {{ border-image: none; background: {COLORS['gold_soft']}; border-color: {COLORS['cedar_dark']}; }}"
            f"QToolButton:pressed {{ border-image: none; background: {COLORS['pressed']}; }}"
        )
        for idx, (key, icon_name, caption, tip) in enumerate(_ACTION_PALETTE_TILES):
            btn = QToolButton()
            btn.setText(caption)
            btn.setIcon(event_icon(icon_name, 14))
            btn.setIconSize(QSize(14, 14))
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setStyleSheet(tile_css)
            btn.setToolTip(tip)
            btn.setAccessibleName(tip)
            btn.clicked.connect(lambda _=False, k=key: self.actionRequested.emit(k))
            self.tile_buttons[key] = btn
            grid.addWidget(btn, idx // 2, idx % 2)
        root.addLayout(grid)

        self.more_btn = QToolButton()
        self.more_btn.setText("More ▾")
        self.more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.more_btn.setAccessibleName("More actions for this moment")
        self.more_btn.setStyleSheet(
            f"QToolButton {{ border-image: none; background: {COLORS['highlight']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 5px; "
            f"padding: 3px 8px; min-height: 24px; min-width: 0px; "
            f"font-size: 11px; font-weight: 600; color: {COLORS['muted']}; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_button']}; color: {COLORS['text']}; }}"
            "QToolButton::menu-indicator { image: none; width: 0px; }"
        )
        menu = QMenu(self.more_btn)
        for key, icon_name, caption in (
            ("motion", "walk", "Turn / face direction"),
            ("actor_fx", "sparkle", "Emote / jump / shake"),
            ("bubble", "dialogue", "Floating speech bubble"),
            ("kiss", "kiss", "Insert kiss moment"),
            ("effect", "gift", "Story reward / world flag"),
            ("tile", "scene", "Map tile action"),
            ("raw", "code", "Raw Stardew command"),
        ):
            if key == "kiss":
                menu.addAction(event_icon(icon_name, 14), caption, self.kissRequested.emit)
            else:
                menu.addAction(event_icon(icon_name, 14), caption, lambda _=False, k=key: self.actionRequested.emit(k))
        self.more_btn.setMenu(menu)
        root.addWidget(self.more_btn)


class _ParallelActionsSection(QFrame):
    """Moment Actions strip combining active cue pills + 6-Tile Visual Action Palette."""

    cueSelected = Signal(int)
    cueRemoved = Signal(int)
    addActionRequested = Signal(str)
    kissRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("inspectorParallelBox")
        self._apply_frame_style(has_cues=False)
        root = QVBoxLayout(self)
        root.setContentsMargins(7, 6, 7, 6)
        root.setSpacing(4)

        self._title_lbl = QLabel("Happening during this moment")
        self._title_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self._title_lbl.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {COLORS['muted']};")
        root.addWidget(self._title_lbl)

        self.pills_host = QWidget()
        self.items_layout = _FlowLayout(self.pills_host, h_spacing=5, v_spacing=5)
        self.pills_host.setVisible(False)
        root.addWidget(self.pills_host)

        self.palette = _ActionPaletteWidget(heading="Add action to this moment")
        self.palette.actionRequested.connect(self.addActionRequested.emit)
        self.palette.kissRequested.connect(self.kissRequested.emit)
        self.add_btn = self.palette.more_btn
        root.addWidget(self.palette)

    def _apply_frame_style(self, *, has_cues: bool) -> None:
        if has_cues:
            self.setStyleSheet(
                f"QFrame#inspectorParallelBox {{ background: {COLORS['highlight']}; "
                f"border: 1px solid {COLORS['gold_rule']}; border-radius: 6px; }}"
            )
        else:
            self.setStyleSheet(
                f"QFrame#inspectorParallelBox {{ background: {COLORS['page']}; "
                f"border: 1px solid {COLORS['rule']}; border-radius: 6px; }}"
            )

    def set_cues(
        self,
        cues: tuple[Cue, ...],
        assets: EventAssetPack,
        actor_names: dict[str, str],
    ) -> None:
        _clear_layout(self.items_layout)
        has_cues = bool(cues)
        self._apply_frame_style(has_cues=has_cues)
        self._title_lbl.setVisible(has_cues)
        self._title_lbl.setStyleSheet(
            f"font-size: 11px; font-weight: 700; color: {COLORS['gold_ink'] if has_cues else COLORS['muted']};"
        )
        self.pills_host.setVisible(has_cues)
        if not cues:
            return

        for idx, cue in enumerate(cues):
            pill = QFrame()
            pill.setObjectName("inspectorCuePill")
            pill.setStyleSheet(
                f"QFrame#inspectorCuePill {{ background: {COLORS['gold_soft']}; "
                f"border: 1px solid {COLORS['gold_rule']}; border-radius: 11px; }}"
            )
            pl = QHBoxLayout(pill)
            pl.setContentsMargins(8, 2, 5, 2)
            pl.setSpacing(4)

            full_label = summarize_cue(cue, assets, actor_names)
            short_label = summarize_cue_pill(cue, assets, actor_names)
            btn = QToolButton()
            btn.setText(short_label)
            btn.setToolTip(f"{full_label} — click to edit")
            btn.setAccessibleName(f"Edit parallel action {idx + 1}: {full_label}")
            btn.setFixedHeight(20)
            btn.setStyleSheet(
                f"QToolButton {{ border-image: none; background: transparent; border: none; "
                f"padding: 0px; min-height: 0px; min-width: 0px; font-size: 11px; font-weight: 600; color: {COLORS['gold_ink']}; }}"
                f"QToolButton:hover {{ color: {COLORS['text']}; }}"
            )
            btn.clicked.connect(lambda _=False, i=idx: self.cueSelected.emit(i))
            pl.addWidget(btn)

            rm = QToolButton()
            rm.setText("×")
            rm.setFixedSize(16, 16)
            rm.setToolTip("Remove action")
            rm.setAccessibleName(f"Remove parallel action {idx + 1}")
            rm.setStyleSheet(
                f"QToolButton {{ border-image: none; background: transparent; border: none; "
                f"padding: 0px; min-height: 0px; min-width: 0px; color: {COLORS['gold_ink']}; font-weight: 700; }}"
                f"QToolButton:hover {{ color: {COLORS['accent']}; }}"
            )
            rm.clicked.connect(lambda _=False, i=idx: self.cueRemoved.emit(i))
            pl.addWidget(rm)
            self.items_layout.addWidget(pill)


class StepInspector(QFrame):
    """Contextual right-hand Inspector adapting smoothly to Step, Parallel Action, Scene, Aftermath, or Notes."""

    stepUpdated = Signal(object)
    cueUpdated = Signal(int, object)
    selectCueRequested = Signal(int)
    backToStepRequested = Signal()
    addParallelActionRequested = Signal(str)
    removeParallelActionRequested = Signal(int)
    editDialogueInStep3Requested = Signal()

    editWalkOnStageRequested = Signal()
    activateCameraToolRequested = Signal()
    pickCameraOnMapRequested = Signal(bool)
    posePreviewRequested = Signal(object)
    kissMomentRequested = Signal()
    clipSaved = Signal(object)
    openAnimationStudioRequested = Signal(str)
    createOutfitRequested = Signal(str)
    outfitSelected = Signal(str, str)
    paintOutfitRequested = Signal(str)
    drawPoseRowRequested = Signal(int)
    spriteSheetUpdated = Signal(bytes, int, str)
    propAssetCreated = Signal(object, bytes)
    propAssetUpdated = Signal(object)
    propStampChanged = Signal(dict)
    tempActorCreated = Signal(object, bytes, object)
    clearAllFxRequested = Signal()

    enterBranchRequested = Signal(str, str)
    branchUpdated = Signal(str, object)
    branchesCreated = Signal(object)
    editBranchAftermathRequested = Signal(str)

    sceneUpdated = Signal(object)
    changeSceneMapRequested = Signal()

    aftermathUpdated = Signal(object, object, bool, bool)
    branchAftermathUpdated = Signal(str, object, object)
    jumpToBranchRequested = Signal()
    notesUpdated = Signal(object)
    pickEndTileRequested = Signal()
    openLifeSectionRequested = Signal()
    openLifeRuleRequested = Signal(str, str)
    addLifeRuleRequested = Signal(str, str)

    def __init__(self, parent=None, *, moment_first_mode: bool = True):
        super().__init__(parent)
        self.setObjectName("stepInspector")
        self.setAccessibleName("Contextual step and scene inspector")
        self._loading = False
        self._moment_first_mode = bool(moment_first_mode)
        self._walk_editing_active = False
        self._mode = "empty"
        self._event: StoryEvent | None = None
        self._assets: EventAssetPack = EventAssetPack()
        self._character: dict[str, Any] = {}
        self._world: dict[str, Any] = {}
        self._actor_options: list[tuple[str, str]] = []
        self._actor_names: dict[str, str] = {}
        self._portraits: dict[str, QImage] = {}
        self._outfit_portraits: dict[str, QImage] = {}
        self._sprites_pil: dict[str, Image.Image] = {}
        self._sprite_paths: dict[str, Any] = {}
        self._project_root: Any = None
        self._game_root: Any = None
        self._farmer_gender: str = "female"

        self._current_beat: Beat | None = None
        self._loaded_dialogue_anchor: DialogueAnchor | None = None
        self._current_cue_idx: int | None = None
        self._current_scene: SceneCut | None = None
        self._aftermath_branch_id: str | None = None
        self._active_quick_opt_idx: int = 0
        self._active_quick_sub_idx: int = 0
        self._active_choice_branch_id: str = ""
        self._glow_hex: str = "#6ec6ff"
        self._scene_tint_hex: str = "#607090"

        self._build_ui()

    def moment_first_mode(self) -> bool:
        return self._moment_first_mode

    def set_moment_first_mode(self, enabled: bool) -> None:
        self._moment_first_mode = bool(enabled)
        self.dlg_moment_card.setVisible(self._moment_first_mode)
        self.dlg_legacy_host.setVisible(not self._moment_first_mode)

    def is_walk_editing_active(self) -> bool:
        return self._walk_editing_active

    def set_walk_editing_active(self, active: bool) -> None:
        self._walk_editing_active = bool(active)
        self._apply_walk_stage_btn_style()

    def _apply_walk_stage_btn_style(self) -> None:
        if self._walk_editing_active:
            self.edit_walk_stage_btn.setText("Done editing on stage")
            self.edit_walk_stage_btn.setIcon(event_icon("check", 14))
            self.edit_walk_stage_btn.setStyleSheet(
                f"QPushButton {{ border-image: none; background: {COLORS['gold_soft']}; "
                f"border: 1.5px solid {COLORS['cedar_dark']}; border-radius: 5px; "
                f"padding: 3px 9px; min-height: 24px; min-width: 0px; "
                f"font-size: 11px; font-weight: 700; color: {COLORS['text']}; }}"
                f"QPushButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
            )
        else:
            self.edit_walk_stage_btn.setText("Edit on stage")
            self.edit_walk_stage_btn.setIcon(event_icon("walk", 14))
            self.edit_walk_stage_btn.setStyleSheet(
                f"QPushButton {{ border-image: none; background: {COLORS['paper']}; "
                f"border: 1px solid {COLORS['cedar_button']}; border-radius: 5px; "
                f"padding: 3px 9px; min-height: 24px; min-width: 0px; "
                f"font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
                f"QPushButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
                f"QPushButton:pressed {{ background: {COLORS['pressed']}; }}"
            )

    def _build_ui(self) -> None:
        self.setStyleSheet(
            f"QFrame#stepInspector {{ background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 7px; }}"
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        hdr = QFrame()
        hdr.setObjectName("inspectorHeader")
        hdr.setFixedHeight(36)
        hdr.setStyleSheet(
            f"QFrame#inspectorHeader {{ background: {COLORS['highlight']}; border-bottom: 1px solid {COLORS['rule']}; "
            f"border-top-left-radius: 6px; border-top-right-radius: 6px; }}"
            "QFrame#inspectorHeader QLabel { background: transparent; border: none; }"
        )
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(10, 5, 10, 5)
        hl.setSpacing(6)

        self.back_btn = QToolButton()
        self.back_btn.setText("← Back")
        self.back_btn.setStyleSheet(_COMPACT_ICON_CSS)
        self.back_btn.setAccessibleName("Back to parent step")
        self.back_btn.setVisible(False)
        self.back_btn.clicked.connect(self.backToStepRequested.emit)
        hl.addWidget(self.back_btn)

        self.header_icon_label = QLabel()
        self.header_icon_label.setFixedSize(16, 16)
        self.header_icon_label.setVisible(False)
        hl.addWidget(self.header_icon_label)

        self.header_label = label("Inspector", "fieldLabel")
        hl.addWidget(self.header_label, 1)
        root.addWidget(hdr)

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        self._pages: dict[str, int] = {}
        self._register_page("empty", self._build_empty_page())
        self._register_page("dialogue", self._build_dialogue_page())
        self._register_page("walk", self._build_walk_page())
        self._register_page("sprite", self._build_sprite_page())
        self._register_page("prop", self._build_prop_page())
        self._register_page("camera", self._build_camera_page())
        self._register_page("mood_audio", self._build_mood_audio_page())
        self._register_page("actor_fx", self._build_actor_fx_page())
        self._register_page("motion", self._build_motion_page())
        self._register_page("outfit", self._build_outfit_page())
        self._register_page("tile", self._build_tile_page())
        self._register_page("effect", self._build_effect_page())
        self._register_page("pause", self._build_pause_page())
        self._register_page("wait_motion", self._build_wait_motion_page())
        self._register_page("fade", self._build_fade_page())
        self._register_page("raw", self._build_raw_page())
        self._register_page("choice", self._build_choice_page())
        self._register_page("scene", self._build_scene_page())
        self._register_page("aftermath", self._build_aftermath_page())
        self._register_page("notes", self._build_notes_page())

        self._show_page("empty", "Inspector")

    def _register_page(self, key: str, widget: QWidget) -> None:
        self._pages[key] = self.stack.addWidget(widget)

    def _show_page(self, key: str, heading: str, *, show_back: bool = False, icon_name: str | None = None) -> None:
        self._mode = key
        self.header_label.setText(heading)
        if icon_name:
            self.header_icon_label.setPixmap(event_icon_pixmap(icon_name, 16))
            self.header_icon_label.setVisible(True)
        else:
            self.header_icon_label.setVisible(False)
        self.back_btn.setVisible(show_back)
        idx = self._pages.get(key, 0)
        self.stack.setCurrentIndex(idx)

    @property
    def active_mode(self) -> str:
        return self._mode

    def dispose(self) -> None:
        self.sprite_picker.dispose()

    def set_context(
        self,
        *,
        event: StoryEvent | None = None,
        assets: EventAssetPack | None = None,
        character: dict[str, Any] | None = None,
        world: dict[str, Any] | None = None,
        actor_options: list[tuple[str, str]] | None = None,
        portraits: dict[str, QImage] | None = None,
        outfit_portraits: dict[str, QImage] | None = None,
        sprites_pil: dict[str, Image.Image] | None = None,
        sprite_paths: dict[str, Any] | None = None,
        project_root: Any = None,
        game_root: Any = None,
        farmer_gender: str = "female",
    ) -> None:
        if event is not None:
            self._event = event
        if assets is not None:
            self._assets = assets
        if character is not None:
            self._character = character
        if world is not None:
            self._world = world
        if actor_options is not None:
            self._actor_options = list(actor_options)
            self._actor_names = {aid: lbl for lbl, aid in actor_options}
        if portraits is not None:
            self._portraits = dict(portraits)
        if outfit_portraits is not None:
            self._outfit_portraits = dict(outfit_portraits)
        if sprites_pil is not None:
            self._sprites_pil = dict(sprites_pil)
        if sprite_paths is not None:
            self._sprite_paths = dict(sprite_paths)
        self._project_root = project_root
        self._game_root = game_root
        self._farmer_gender = "male" if farmer_gender == "male" else "female"
        self.prop_picker.set_assets(self._assets, project_root=self._project_root)

    def _populate_actor_combo(self, combo: QComboBox, current_actor: str = "$npc", *, include_narrator: bool = False) -> None:
        with QSignalBlocker(combo):
            combo.clear()
            seen: set[str] = set()
            for caption, aid in self._actor_options:
                if aid not in seen:
                    combo.addItem(caption, aid)
                    seen.add(aid)
            if "$npc" not in seen:
                combo.addItem(self._character.get("name") or "Your character", "$npc")
                seen.add("$npc")
            if "farmer" not in seen:
                combo.addItem("Farmer", "farmer")
                seen.add("farmer")
            for ta in self._assets.temp_actors:
                tid = f"temp:{ta.id}"
                if tid not in seen:
                    combo.addItem(f"{ta.display_name or ta.name} (Cameo)", tid)
                    seen.add(tid)
            if include_narrator:
                combo.addItem("Narrator (Portraitless Box)", "__narrator__")
                combo.addItem("Banner Notice", "__banner__")
                combo.addItem("Split Dialogue (Per Choice)", "__split__")
                combo.addItem("Floating Speech Bubble", "__bubble__")
            if current_actor and combo.findData(current_actor) < 0 and not current_actor.startswith("__"):
                combo.addItem(current_actor, current_actor)
            idx = combo.findData(current_actor)
            combo.setCurrentIndex(idx if idx >= 0 else 0)

    def show_empty(self) -> None:
        self._current_beat = None
        self._current_cue_idx = None
        self._current_scene = None
        self._aftermath_branch_id = None
        self._show_page("empty", "Inspector")

    def inspect_step(
        self,
        step: Beat,
        *,
        active_outfit_id: str | None = None,
        quick_option_index: int | None = None,
        quick_sub_beat_index: int | None = None,
    ) -> None:
        self._loading = True
        try:
            self._current_beat = step
            self._current_cue_idx = None
            self._current_scene = None
            self._aftermath_branch_id = None
            anc = step.anchor

            if isinstance(anc, DialogueAnchor):
                self._load_dialogue_step(step, anc, active_outfit_id=active_outfit_id)
            elif isinstance(anc, WalkAction):
                self._load_walk_editor(anc, parent_step=step)
            elif isinstance(anc, PauseAnchor):
                self._load_pause_step(step, anc)
            elif isinstance(anc, WaitMotionAnchor):
                self._load_wait_motion_step(step, anc)
            elif isinstance(anc, FadeAnchor):
                self._load_fade_step(step, anc)
            elif isinstance(anc, ChoiceAnchor):
                if quick_option_index is not None:
                    self._active_quick_opt_idx = max(0, int(quick_option_index))
                    if quick_sub_beat_index is not None:
                        self._active_quick_sub_idx = max(0, int(quick_sub_beat_index))
                    else:
                        self._active_quick_sub_idx = 0
                elif quick_sub_beat_index is not None:
                    self._active_quick_sub_idx = max(0, int(quick_sub_beat_index))
                self._load_choice_step(step, anc)
            elif isinstance(anc, RawCommand):
                self.raw_editor.load_raw_command(anc)
                self.raw_parallel.setVisible(True)
                self.raw_parallel.set_cues(step.cues, self._assets, self._actor_names)
                self._show_page("raw", "Raw Stardew command", icon_name="code")
            elif step.cues:
                self._current_cue_idx = 0
                self._load_cue_editor(step.cues[0], cue_idx=0, show_back=False)
            else:
                self._show_page("empty", "Empty Step")
        finally:
            self._loading = False

    def select_quick_reply_sub_beat(self, option_index: int, sub_beat_index: int = 0) -> bool:
        """Select an exact Quick Reply option and sub-beat without resetting sub_beat_index to 0."""
        if self._current_beat is None or not isinstance(self._current_beat.anchor, ChoiceAnchor):
            return False
        choice = self._current_beat.anchor
        if choice.mode != "quick_reply" or not choice.quick_options:
            return False
        opt_idx = max(0, min(int(option_index), len(choice.quick_options) - 1))
        opt = choice.quick_options[opt_idx]
        sub_idx = max(0, min(int(sub_beat_index), max(0, len(opt.beats) - 1)))
        self._loading = True
        try:
            self._active_quick_opt_idx = opt_idx
            self._active_quick_sub_idx = sub_idx
            self._populate_quick_options(choice)
        finally:
            self._loading = False
        return True

    def inspect_cue(self, step: Beat, cue_idx: int) -> None:
        if not (0 <= cue_idx < len(step.cues)):
            return
        self._loading = True
        try:
            self._current_beat = step
            self._current_cue_idx = cue_idx
            self._current_scene = None
            self._aftermath_branch_id = None
            self._load_cue_editor(step.cues[cue_idx], cue_idx=cue_idx, show_back=(step.anchor is not None))
        finally:
            self._loading = False

    def inspect_scene(self, scene: SceneCut, *, cut_index: int = 0) -> None:
        self._loading = True
        try:
            self._current_beat = None
            self._current_cue_idx = None
            self._current_scene = scene
            self._aftermath_branch_id = None
            self._load_scene_editor(scene, cut_index=cut_index)
        finally:
            self._loading = False

    def inspect_aftermath(self, event: StoryEvent) -> None:
        self._loading = True
        try:
            self._current_beat = None
            self._current_cue_idx = None
            self._current_scene = None
            self._aftermath_branch_id = None
            self.aftermath_panel.load_event_aftermath(
                event, character=self._character, world=self._world
            )
            self._show_page("aftermath", "After event", icon_name="gift")
        finally:
            self._loading = False

    def inspect_branch_aftermath(self, event: StoryEvent, branch_id: str) -> None:
        branch = event.branches.get(branch_id)
        if branch is None:
            self.inspect_aftermath(event)
            return
        self._loading = True
        try:
            self._current_beat = None
            self._current_cue_idx = None
            self._current_scene = None
            self._aftermath_branch_id = branch_id
            if hasattr(self.aftermath_panel, "load_branch_aftermath"):
                self.aftermath_panel.load_branch_aftermath(
                    branch, event_id=event.id, character=self._character, world=self._world
                )
            else:
                self.aftermath_panel.load_aftermath(
                    branch.end_behavior,
                    branch.aftermath,
                    skippable=event.skippable,
                    skip_after_intro=event.skip_after_intro,
                    event_id=event.id,
                    has_non_rejoining_branches=False,
                    character=self._character,
                    world=self._world,
                )
            self._show_page(
                "aftermath",
                f"Branch ending · {branch.name or branch_id}",
                show_back=True,
                icon_name="gift",
            )
        finally:
            self._loading = False

    def inspect_notes(self, event: StoryEvent) -> None:
        self._loading = True
        try:
            self._current_beat = None
            self._current_cue_idx = None
            self._current_scene = None
            self._aftermath_branch_id = None
            n = event.notes
            self.notes_premise.setPlainText(n.premise)
            self.notes_conflict.setPlainText(n.conflict)
            self.notes_outcome.setPlainText(n.outcome)
            self.notes_desc.setPlainText(n.description)
            self.notes_aftermath.setPlainText(n.aftermath_notes)
            self._show_page("notes", "Story notes", icon_name="book")
        finally:
            self._loading = False

    def _build_empty_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()
        lay.addWidget(
            label(
                "Pick an action to add to this moment, or select any moment on the left.",
                "muted",
                True,
            )
        )
        self.action_palette = _ActionPaletteWidget(heading="Direct this moment")
        self.action_palette.actionRequested.connect(self.addParallelActionRequested.emit)
        self.action_palette.kissRequested.connect(self.kissMomentRequested.emit)
        self.palette_buttons = self.action_palette.tile_buttons
        lay.addWidget(self.action_palette)
        lay.addStretch()
        return scroll

    def _build_dialogue_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()

        # Compact Step 4 Moment Summary Card — puts the 6-Tile Visual Action Palette 100% above the fold!
        self.dlg_moment_card = QFrame()
        self.dlg_moment_card.setObjectName("momentSummaryCard")
        self.dlg_moment_card.setStyleSheet(
            f"QFrame#momentSummaryCard {{ border-image: none; background: {COLORS['highlight']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 6px; }}"
            "QFrame#momentSummaryCard QLabel { background: transparent; border: none; }"
        )
        mcl = QVBoxLayout(self.dlg_moment_card)
        mcl.setContentsMargins(9, 7, 9, 7)
        mcl.setSpacing(4)

        self.dlg_moment_title = QLabel("Moment 1 · While Character speaks")
        self.dlg_moment_title.setTextFormat(Qt.TextFormat.PlainText)
        self.dlg_moment_title.setWordWrap(True)
        self.dlg_moment_title.setStyleSheet(f"font-size: 12px; font-weight: 700; color: {COLORS['text']};")
        mcl.addWidget(self.dlg_moment_title)

        self.dlg_moment_snippet = QLabel("")
        self.dlg_moment_snippet.setTextFormat(Qt.TextFormat.PlainText)
        self.dlg_moment_snippet.setWordWrap(True)
        self.dlg_moment_snippet.setStyleSheet(f"font-size: 11px; color: {COLORS['muted']};")
        mcl.addWidget(self.dlg_moment_snippet)

        mc_btn_row = QHBoxLayout()
        mc_btn_row.setContentsMargins(0, 2, 0, 0)
        mc_btn_row.setSpacing(4)
        self.edit_dialogue_step3_btn = button(
            "Edit line in Step 3",
            self.editDialogueInStep3Requested.emit,
            "quiet",
        )
        self.edit_dialogue_step3_btn.setIcon(event_icon("dialogue", 12))
        self.edit_dialogue_step3_btn.setIconSize(QSize(12, 12))
        self.edit_dialogue_step3_btn.setAccessibleName("Edit this dialogue line in Step 3")
        self.edit_dialogue_step3_btn.setStyleSheet(
            f"QPushButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['cedar_button']}; border-radius: 5px; "
            f"padding: 2px 8px; min-height: 22px; min-width: 0px; "
            f"font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
            f"QPushButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
        )
        mc_btn_row.addWidget(self.edit_dialogue_step3_btn)
        mc_btn_row.addStretch(1)
        mcl.addLayout(mc_btn_row)
        self.dlg_moment_card.setVisible(self._moment_first_mode)
        lay.addWidget(self.dlg_moment_card)

        # Immediately below Moment Summary Card: active parallel cue pills + 6-Tile Visual Action Palette!
        self.dlg_parallel = _ParallelActionsSection()
        self.dlg_parallel.cueSelected.connect(self.selectCueRequested.emit)
        self.dlg_parallel.cueRemoved.connect(self.removeParallelActionRequested.emit)
        self.dlg_parallel.addActionRequested.connect(self.addParallelActionRequested.emit)
        self.dlg_parallel.kissRequested.connect(self.kissMomentRequested.emit)
        lay.addWidget(self.dlg_parallel)

        # Legacy dialogue form kept intact programmatically (hidden in Step 4 moment-first mode so zero raw syntax leaks!)
        self.dlg_legacy_host = QWidget()
        legacy_lay = QVBoxLayout(self.dlg_legacy_host)
        legacy_lay.setContentsMargins(0, 0, 0, 0)
        legacy_lay.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(6)

        header_combo_css = (
            f"QComboBox {{ border-image: none; background: {COLORS['input']}; "
            f"border: 1px solid {COLORS['cedar_button']}; border-radius: 5px; "
            f"padding: 2px 18px 2px 7px; min-height: 24px; min-width: 0px; "
            f"font-size: 12px; color: {COLORS['text']}; }}"
            f"QComboBox:hover {{ border-color: {COLORS['cedar_dark']}; }}"
            "QComboBox::drop-down { width: 18px; border: none; }"
        )

        sp_col = QHBoxLayout()
        sp_col.setSpacing(4)
        sp_col.addWidget(label("Speaker", "muted"))
        self.dlg_speaker_combo = _compact_combo(QComboBox(), 4)
        self.dlg_speaker_combo.setStyleSheet(header_combo_css)
        self.dlg_speaker_combo.setAccessibleName("Dialogue speaker")
        self.dlg_speaker_combo.currentIndexChanged.connect(self._on_dialogue_speaker_changed)
        sp_col.addWidget(self.dlg_speaker_combo, 1)
        top_row.addLayout(sp_col, 5)

        st_col = QHBoxLayout()
        st_col.setSpacing(4)
        st_col.addWidget(label("Style", "muted"))
        self.dlg_style_combo = _compact_combo(QComboBox(), 5)
        self.dlg_style_combo.setMinimumWidth(78)
        self.dlg_style_combo.setStyleSheet(header_combo_css)
        self.dlg_style_combo.setAccessibleName("Dialogue display style")
        for key, caption in (
            ("speak", "Speech"),
            ("message", "Narration"),
            ("bubble", "Bubble"),
            ("banner", "Banner"),
            ("split_speak", "Split"),
        ):
            self.dlg_style_combo.addItem(caption, key)
        self.dlg_style_combo.currentIndexChanged.connect(self._on_dialogue_style_changed)
        st_col.addWidget(self.dlg_style_combo, 1)
        top_row.addLayout(st_col, 4)
        legacy_lay.addLayout(top_row)

        self.dlg_banner_row = QWidget()
        brl = QHBoxLayout(self.dlg_banner_row)
        brl.setContentsMargins(0, 0, 0, 0)
        brl.setSpacing(6)
        brl.addWidget(label("Banner color", "muted"))
        self.dlg_banner_color_spin = QSpinBox()
        self.dlg_banner_color_spin.setRange(0, 12)
        self.dlg_banner_color_spin.setValue(4)
        self.dlg_banner_color_spin.setAccessibleName("Banner notice color index")
        install_wheel_guard(self.dlg_banner_color_spin)
        self.dlg_banner_color_spin.valueChanged.connect(self._commit_dialogue_edit_if_ready)
        brl.addWidget(self.dlg_banner_color_spin)
        brl.addStretch()

        self.dlg_advanced = _CollapsibleSection("Advanced", expanded=False)
        self.dlg_advanced.body_layout.addWidget(self.dlg_banner_row)
        self.dlg_advanced.setVisible(False)
        legacy_lay.addWidget(self.dlg_advanced)

        self.dlg_text_edit = QPlainTextEdit()
        self.dlg_text_edit.setMinimumWidth(0)
        self.dlg_text_edit.setMinimumHeight(112)
        self.dlg_text_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.dlg_text_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.dlg_text_edit.setPlaceholderText("Write what they say here...")
        self.dlg_text_edit.setAccessibleName("Dialogue line text")
        self.dlg_text_edit.textChanged.connect(self._on_dialogue_text_changed)

        self.dlg_emotion_bar = _StudioEmotionBar(self.dlg_text_edit)
        legacy_lay.addWidget(self.dlg_emotion_bar)
        legacy_lay.addWidget(self.dlg_text_edit)

        fmt_host = QWidget()
        fmt_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        fmt_flow = _FlowLayout(fmt_host, h_spacing=3, v_spacing=3)
        fmt_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['page']}; border: 1px solid {COLORS['rule']}; "
            f"border-radius: 4px; padding: 0px 4px; min-height: 22px; max-height: 24px; min-width: 0px; "
            f"font-size: 10px; font-weight: 600; color: {COLORS['muted']}; }}"
            f"QToolButton:hover {{ background: {COLORS['highlight']}; border-color: {COLORS['cedar_button']}; color: {COLORS['text']}; }}"
        )
        for text, tip, cb in (
            ("Page break", "Split into a second Stardew dialogue box (#$b#)", lambda: self._insert_dlg_token("#$b#")),
            ("Farmer's name", "Insert the player's name (@)", lambda: self._insert_dlg_token("@")),
            ("Gendered", "Insert different words for man/woman farmer", self._insert_gendered_word),
            ("Heart", "Insert a Stardew pixel heart (<)", lambda: self._insert_dlg_token("<")),
        ):
            btn = QToolButton()
            btn.setText(text)
            btn.setToolTip(tip)
            btn.setAccessibleName(tip)
            btn.setFixedHeight(24)
            btn.setStyleSheet(fmt_css)
            btn.clicked.connect(cb)
            fmt_flow.addWidget(btn)
        legacy_lay.addWidget(fmt_host)

        meter_row = QHBoxLayout()
        meter_row.setContentsMargins(0, 0, 0, 0)
        self.dlg_fit_label = label("1 box · fits cleanly", "hint", True)
        meter_row.addWidget(self.dlg_fit_label, 1)
        self.dlg_autofix_btn = button("Auto-fix", self._autofix_dialogue_text, "quiet")
        self.dlg_autofix_btn.setVisible(False)
        meter_row.addWidget(self.dlg_autofix_btn)
        legacy_lay.addLayout(meter_row)

        self.dlg_split_hint = label(
            "Split dialogue: write one response per line matching each option from the previous split question.",
            "hint",
            True,
        )
        self.dlg_split_hint.setVisible(False)
        legacy_lay.addWidget(self.dlg_split_hint)

        self.dlg_legacy_host.setVisible(not self._moment_first_mode)
        lay.addWidget(self.dlg_legacy_host)
        lay.addStretch()
        return scroll

    def _build_walk_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()

        form = _make_form()
        self.walk_actor_combo = _compact_combo(QComboBox(), 8)
        self.walk_actor_combo.setAccessibleName("Walking character")
        self.walk_actor_combo.currentIndexChanged.connect(self._on_walk_changed)
        form.addRow("Character", self.walk_actor_combo)

        self.walk_speed_spin = QSpinBox()
        self.walk_speed_spin.setRange(0, 8)
        self.walk_speed_spin.setSpecialValueText("Default")
        self.walk_speed_spin.setValue(0)
        self.walk_speed_spin.setAccessibleName("Walk speed")
        install_wheel_guard(self.walk_speed_spin)
        self.walk_speed_spin.valueChanged.connect(self._on_walk_changed)
        form.addRow("Speed", self.walk_speed_spin)

        face_row = QHBoxLayout()
        face_row.setSpacing(3)
        self.walk_facing_group = QButtonGroup(self)
        self.walk_facing_btns: dict[int, QToolButton] = {}
        for fval, arrow, fname in ((-1, "—", "Keep direction"), (0, "↑", "Up"), (1, "→", "Right"), (2, "↓", "Down"), (3, "←", "Left")):
            b = QToolButton()
            b.setText(arrow)
            b.setCheckable(True)
            b.setFixedSize(26, 26)
            b.setStyleSheet(
                f"QToolButton {{ border-image: none; background: {COLORS['paper']}; border: 1px solid {COLORS['cedar_button']}; "
                f"border-radius: 4px; padding: 0px; min-height: 0px; min-width: 0px; color: {COLORS['text']}; font-weight: 600; }}"
                f"QToolButton:checked {{ border-image: none; background: {COLORS['gold_soft']}; border-color: {COLORS['gold']}; }}"
            )
            b.setToolTip(f"End facing: {fname}")
            b.setAccessibleName(f"Final facing {fname}")
            b.clicked.connect(lambda _=False: self._on_walk_changed())
            self.walk_facing_group.addButton(b, fval)
            self.walk_facing_btns[fval] = b
            face_row.addWidget(b)
        face_row.addStretch()
        form.addRow("End Facing", face_row)
        lay.addLayout(form)

        self.walk_blocking_check = QCheckBox("Wait until walk finishes before next step")
        self.walk_blocking_check.setChecked(True)
        self.walk_blocking_check.toggled.connect(self._on_walk_changed)
        lay.addWidget(self.walk_blocking_check)

        self.walk_loop_check = QCheckBox("Loop walk path continuously (patrol)")
        self.walk_loop_check.toggled.connect(self._on_walk_changed)
        lay.addWidget(self.walk_loop_check)

        self.walk_keep_anim_check = QCheckBox("Keep playing pose/animation while moving")
        self.walk_keep_anim_check.toggled.connect(self._on_walk_changed)
        lay.addWidget(self.walk_keep_anim_check)

        wp_head = QHBoxLayout()
        wp_head.addWidget(label("Path stops", "fieldLabel"), 1)
        self.edit_walk_stage_btn = button("Edit on stage", self.editWalkOnStageRequested.emit)
        self.edit_walk_stage_btn.setAccessibleName("Edit walk path on Stage")
        self._apply_walk_stage_btn_style()
        wp_head.addWidget(self.edit_walk_stage_btn)
        lay.addLayout(wp_head)

        self.walk_wp_list = QListWidget()
        self.walk_wp_list.setMaximumHeight(120)
        self.walk_wp_list.setAccessibleName("Walk path stops list")
        lay.addWidget(self.walk_wp_list)

        wp_btns = QHBoxLayout()
        self.add_walk_stop_btn = button("+ Add stop", self._add_walk_waypoint, "quiet")
        wp_btns.addWidget(self.add_walk_stop_btn)
        wp_btns.addWidget(button("Remove", self._remove_walk_waypoint, "quiet"))
        wp_btns.addStretch()
        lay.addLayout(wp_btns)

        self.walk_parallel = _ParallelActionsSection()
        self.walk_parallel.cueSelected.connect(self.selectCueRequested.emit)
        self.walk_parallel.cueRemoved.connect(self.removeParallelActionRequested.emit)
        self.walk_parallel.addActionRequested.connect(self.addParallelActionRequested.emit)
        self.walk_parallel.kissRequested.connect(self.kissMomentRequested.emit)
        lay.addWidget(self.walk_parallel)
        lay.addStretch()
        return scroll

    def _build_sprite_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()

        actor_row = QHBoxLayout()
        actor_row.addWidget(label("Character:", "fieldLabel"))
        self.sprite_actor_combo = _compact_combo(QComboBox(), 8)
        self.sprite_actor_combo.setAccessibleName("Character for pose or animation")
        self.sprite_actor_combo.currentIndexChanged.connect(self._on_sprite_actor_changed)
        actor_row.addWidget(self.sprite_actor_combo, 1)
        self.sprite_stop_btn = button("Stop", self._apply_stop_animation, "quiet")
        self.sprite_stop_btn.setIcon(event_icon("stop", 13))
        self.sprite_stop_btn.setToolTip("Stop an active looping animation on this character")
        actor_row.addWidget(self.sprite_stop_btn)
        lay.addLayout(actor_row)

        self.open_anim_studio_btn = button(
            "Open Animation Studio…",
            self._on_open_animation_studio_clicked,
            "primary",
        )
        self.open_anim_studio_btn.setIcon(event_icon("pose", 14, tone="light"))
        self.open_anim_studio_btn.setAccessibleName("Open spacious Animation Studio for custom clips and poses")
        self.open_anim_studio_btn.setToolTip("Build multi-frame animation clips with live 3x preview and filmstrip")
        lay.addWidget(self.open_anim_studio_btn)

        self.sprite_picker = SpriteFramePicker()
        self.sprite_picker.previewRequested.connect(self.posePreviewRequested.emit)
        self.sprite_picker.actionApplied.connect(self._on_sprite_picker_action)
        self.sprite_picker.actionChanged.connect(self._on_sprite_picker_live_changed)
        self.sprite_picker.kissMomentRequested.connect(self.kissMomentRequested.emit)
        self.sprite_picker.clipSaved.connect(self.clipSaved.emit)
        self.sprite_picker.paintOutfitRequested.connect(self.paintOutfitRequested.emit)
        self.sprite_picker.drawPoseRowRequested.connect(self.drawPoseRowRequested.emit)
        self.sprite_picker.spriteSheetUpdated.connect(self.spriteSheetUpdated.emit)
        self.sprite_picker.motionRequested.connect(self._on_sprite_motion_requested)
        if hasattr(self.sprite_picker, "openAnimationStudioRequested"):
            self.sprite_picker.openAnimationStudioRequested.connect(self.openAnimationStudioRequested.emit)
        if hasattr(self.sprite_picker, "outfitSelected"):
            self.sprite_picker.outfitSelected.connect(self._on_sprite_picker_outfit_selected)
        lay.addWidget(self.sprite_picker)
        lay.addStretch()
        return scroll

    def _on_open_animation_studio_clicked(self) -> None:
        actor = str(self.sprite_actor_combo.currentData() or "$npc")
        self.openAnimationStudioRequested.emit(actor)

    def _on_sprite_picker_outfit_selected(self, outfit_id: str) -> None:
        actor = str(self.sprite_actor_combo.currentData() or "$npc")
        self.outfitSelected.emit(actor, str(outfit_id or ""))

    def _build_prop_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()
        self.prop_picker = PropFxPicker()
        self.prop_picker.actionSelected.connect(self._on_prop_picker_action)
        if hasattr(self.prop_picker, "actionChanged"):
            self.prop_picker.actionChanged.connect(self._on_prop_picker_action)
        self.prop_picker.kissMomentRequested.connect(self.kissMomentRequested.emit)
        self.prop_picker.propAssetCreated.connect(self.propAssetCreated.emit)
        if hasattr(self.prop_picker, "propAssetUpdated"):
            self.prop_picker.propAssetUpdated.connect(self.propAssetUpdated.emit)
        if hasattr(self.prop_picker, "activeStampChanged"):
            self.prop_picker.activeStampChanged.connect(self.propStampChanged.emit)
        self.prop_picker.tempActorCreated.connect(self.tempActorCreated.emit)
        self.prop_picker.clearAllFxRequested.connect(self.clearAllFxRequested.emit)
        lay.addWidget(self.prop_picker)
        lay.addStretch()
        return scroll

    def _build_camera_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()

        # Explicit Snap camera vs Pan smoothly toggle + Pick on map (kills secret Shift+Click!)
        cam_toggle_row = QHBoxLayout()
        cam_toggle_row.setContentsMargins(0, 0, 0, 0)
        cam_toggle_row.setSpacing(5)
        self.cam_style_group = QButtonGroup(self)
        cam_pill_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['cedar_button']}; border-radius: 5px; "
            f"padding: 4px 8px; min-height: 24px; min-width: 0px; "
            f"font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
            f"QToolButton:checked {{ background: {COLORS['gold_soft']}; "
            f"border: 1.5px solid {COLORS['cedar_dark']}; color: {COLORS['text']}; font-weight: 700; }}"
        )
        self.cam_snap_btn = QToolButton()
        self.cam_snap_btn.setText("Snap camera")
        self.cam_snap_btn.setCheckable(True)
        self.cam_snap_btn.setChecked(True)
        self.cam_snap_btn.setStyleSheet(cam_pill_css)
        self.cam_snap_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.cam_snap_btn.setAccessibleName("Snap camera instantly to target")
        self.cam_snap_btn.clicked.connect(lambda _=False: self._on_cam_style_toggled(False))

        self.cam_pan_btn = QToolButton()
        self.cam_pan_btn.setText("Pan smoothly")
        self.cam_pan_btn.setCheckable(True)
        self.cam_pan_btn.setStyleSheet(cam_pill_css)
        self.cam_pan_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.cam_pan_btn.setAccessibleName("Pan camera smoothly across the map")
        self.cam_pan_btn.clicked.connect(lambda _=False: self._on_cam_style_toggled(True))

        self.cam_style_group.addButton(self.cam_snap_btn)
        self.cam_style_group.addButton(self.cam_pan_btn)
        cam_toggle_row.addWidget(self.cam_snap_btn, 1)
        cam_toggle_row.addWidget(self.cam_pan_btn, 1)
        lay.addLayout(cam_toggle_row)

        self.cam_pick_map_btn = button("Pick on map", self._on_pick_camera_on_map, "primary")
        self.cam_pick_map_btn.setIcon(event_icon("camera", 14, tone="light"))
        self.cam_pick_map_btn.setAccessibleName("Pick camera target or pan destination directly on the stage map")
        self.cam_pick_map_btn.setToolTip("Click or drag the camera frame on the map to set the target")
        lay.addWidget(self.cam_pick_map_btn)

        form = _make_form()

        self.cam_mode_combo = _compact_combo(QComboBox(), 8)
        self.cam_mode_combo.setAccessibleName("Camera movement mode")
        for key, caption in (
            ("snap_actor", "Snap to Character"),
            ("snap_tile", "Snap to Tile"),
            ("pan_to_tile", "Smooth Pan to Tile"),
            ("pan_to_actor", "Smooth Pan to Character"),
            ("follow_farmer", "Follow Farmer (Unfreeze)"),
        ):
            self.cam_mode_combo.addItem(caption, key)
        self.cam_mode_combo.currentIndexChanged.connect(self._on_camera_changed)
        form.addRow("Camera Mode", self.cam_mode_combo)

        self.cam_actor_combo = _compact_combo(QComboBox(), 8)
        self.cam_actor_combo.setAccessibleName("Camera target character")
        self.cam_actor_combo.currentIndexChanged.connect(self._on_camera_changed)
        form.addRow("Target Character", self.cam_actor_combo)

        xy_row = QHBoxLayout()
        self.cam_x_spin = QDoubleSpinBox()
        self.cam_x_spin.setRange(-10000, 10000)
        self.cam_x_spin.setDecimals(1)
        self.cam_x_spin.setPrefix("X ")
        self.cam_x_spin.setAccessibleName("Camera target tile X")
        install_wheel_guard(self.cam_x_spin)
        self.cam_x_spin.valueChanged.connect(self._on_camera_changed)
        self.cam_y_spin = QDoubleSpinBox()
        self.cam_y_spin.setRange(-10000, 10000)
        self.cam_y_spin.setDecimals(1)
        self.cam_y_spin.setPrefix("Y ")
        self.cam_y_spin.setAccessibleName("Camera target tile Y")
        install_wheel_guard(self.cam_y_spin)
        self.cam_y_spin.valueChanged.connect(self._on_camera_changed)
        xy_row.addWidget(self.cam_x_spin)
        xy_row.addWidget(self.cam_y_spin)
        form.addRow("Tile", xy_row)

        self.cam_dur_spin = QSpinBox()
        self.cam_dur_spin.setRange(1, 60000)
        self.cam_dur_spin.setSingleStep(250)
        self.cam_dur_spin.setValue(3000)
        self.cam_dur_spin.setSuffix(" ms")
        self.cam_dur_spin.setAccessibleName("Camera pan duration")
        install_wheel_guard(self.cam_dur_spin)
        self.cam_dur_spin.valueChanged.connect(self._on_camera_changed)
        form.addRow("Pan Duration", self.cam_dur_spin)
        lay.addLayout(form)

        self.cam_clamp_check = QCheckBox("Keep camera inside map edges (clamp)")
        self.cam_clamp_check.setChecked(True)
        self.cam_clamp_check.toggled.connect(self._on_camera_changed)
        lay.addWidget(self.cam_clamp_check)

        self.cam_wait_check = QCheckBox("Wait for pan to finish before continuing")
        self.cam_wait_check.toggled.connect(self._on_camera_changed)
        lay.addWidget(self.cam_wait_check)

        self.cam_advanced = _CollapsibleSection("Advanced", expanded=False)
        vel_form = _make_form()
        vel_box = QVBoxLayout()
        vel_box.setSpacing(4)
        self.cam_use_vel_check = QCheckBox("Use exact pan velocity (vx, vy)")
        self.cam_use_vel_check.toggled.connect(self._on_camera_changed)
        vel_box.addWidget(self.cam_use_vel_check)
        vel_row = QHBoxLayout()
        self.cam_vx_spin = QSpinBox()
        self.cam_vx_spin.setRange(-50, 50)
        self.cam_vx_spin.setPrefix("VX ")
        self.cam_vx_spin.setAccessibleName("Camera pan X velocity")
        install_wheel_guard(self.cam_vx_spin)
        self.cam_vx_spin.valueChanged.connect(self._on_camera_changed)
        self.cam_vy_spin = QSpinBox()
        self.cam_vy_spin.setRange(-50, 50)
        self.cam_vy_spin.setPrefix("VY ")
        self.cam_vy_spin.setAccessibleName("Camera pan Y velocity")
        install_wheel_guard(self.cam_vy_spin)
        self.cam_vy_spin.valueChanged.connect(self._on_camera_changed)
        vel_row.addWidget(self.cam_vx_spin)
        vel_row.addWidget(self.cam_vy_spin)
        vel_box.addLayout(vel_row)
        vel_form.addRow("Pan Velocity", vel_box)
        self.cam_advanced.body_layout.addLayout(vel_form)
        lay.addWidget(self.cam_advanced)
        lay.addStretch()
        return scroll

    def _on_cam_style_toggled(self, pan_smoothly: bool) -> None:
        if self._loading:
            return
        cur = str(self.cam_mode_combo.currentData() or "snap_tile")
        if pan_smoothly:
            target = "pan_to_actor" if cur == "snap_actor" else "pan_to_tile"
        else:
            target = "snap_actor" if cur == "pan_to_actor" else "snap_tile"
        idx = self.cam_mode_combo.findData(target)
        if idx >= 0:
            self.cam_mode_combo.setCurrentIndex(idx)

    def _on_pick_camera_on_map(self) -> None:
        is_pan = self.cam_pan_btn.isChecked()
        self.pickCameraOnMapRequested.emit(is_pan)
        self.activateCameraToolRequested.emit()

    def _build_mood_audio_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()
        form = _make_form()

        self.ma_mode_combo = _compact_combo(QComboBox(), 8)
        self.ma_mode_combo.setAccessibleName("Mood or audio action type")
        for key, caption in (
            ("play_music", "Play Music"),
            ("stop_music", "Stop Music"),
            ("play_sound", "Play Sound Effect"),
            ("stop_sound", "Stop Sound Effect"),
            ("glow", "Dreamy Color Glow"),
            ("stop_glow", "Stop Color Glow"),
            ("color_pulse", "Color Pulse Sequence"),
            ("ambient", "Ambient Lighting"),
            ("bg_color", "Backdrop Color"),
            ("fade_out_async", "Fade Out (Parallel)"),
            ("fade_in_async", "Fade In (Parallel)"),
        ):
            self.ma_mode_combo.addItem(caption, key)
        self.ma_mode_combo.currentIndexChanged.connect(self._on_mood_audio_changed)
        form.addRow("Action", self.ma_mode_combo)

        self.ma_track_edit = QLineEdit()
        self.ma_track_edit.setPlaceholderText("Music track or sound cue (e.g. sweet, dwop, thunder)")
        self.ma_track_edit.setAccessibleName("Music track or sound cue name")
        self.ma_track_edit.textChanged.connect(self._on_mood_audio_changed)
        form.addRow("Track / Sound", self.ma_track_edit)

        self.ma_lighting_combo = _compact_combo(QComboBox(), 8)
        self.ma_lighting_combo.setAccessibleName("Ambient lighting mode")
        for key, caption in (("natural", "Natural"), ("unlit_bright", "Full Bright"), ("custom", "Custom Tint")):
            self.ma_lighting_combo.addItem(caption, key)
        self.ma_lighting_combo.currentIndexChanged.connect(self._on_mood_audio_changed)
        form.addRow("Lighting", self.ma_lighting_combo)

        self.ma_darkness_spin = QDoubleSpinBox()
        self.ma_darkness_spin.setRange(0.0, 1.0)
        self.ma_darkness_spin.setDecimals(2)
        self.ma_darkness_spin.setSingleStep(0.05)
        self.ma_darkness_spin.setAccessibleName("Ambient darkness level")
        install_wheel_guard(self.ma_darkness_spin)
        self.ma_darkness_spin.valueChanged.connect(self._on_mood_audio_changed)
        form.addRow("Darkness", self.ma_darkness_spin)

        color_row = QHBoxLayout()
        self.ma_color_btn = QPushButton("#6ec6ff")
        self.ma_color_btn.setAccessibleName("Pick mood glow color")
        self.ma_color_btn.clicked.connect(self._pick_ma_color)
        color_row.addWidget(self.ma_color_btn)
        self.ma_hold_check = QCheckBox("Hold")
        self.ma_hold_check.toggled.connect(self._on_mood_audio_changed)
        color_row.addWidget(self.ma_hold_check)
        color_row.addStretch()
        form.addRow("Color / Glow", color_row)

        self.ma_pulse_edit = QLineEdit("")
        self.ma_pulse_edit.setPlaceholderText("#ff6b8b, #ffd166, #7ae582, #6ec6ff")
        self.ma_pulse_edit.setAccessibleName("Comma-separated pulse hex colors")
        self.ma_pulse_edit.textChanged.connect(self._on_mood_audio_changed)
        form.addRow("Pulse Colors", self.ma_pulse_edit)

        self.ma_pulse_ms = QSpinBox()
        self.ma_pulse_ms.setRange(16, 60000)
        self.ma_pulse_ms.setSingleStep(100)
        self.ma_pulse_ms.setValue(1760)
        self.ma_pulse_ms.setSuffix(" ms")
        self.ma_pulse_ms.setAccessibleName("Pulse interval milliseconds")
        install_wheel_guard(self.ma_pulse_ms)
        self.ma_pulse_ms.valueChanged.connect(self._on_mood_audio_changed)
        form.addRow("Pulse Interval", self.ma_pulse_ms)
        lay.addLayout(form)

        self.ma_advanced = _CollapsibleSection("Advanced", expanded=False)
        ma_adv_form = _make_form()
        rgb_box = QVBoxLayout()
        rgb_box.setSpacing(4)
        self.ma_use_rgb_check = QCheckBox("Exact subtractive RGB")
        self.ma_use_rgb_check.toggled.connect(self._on_mood_audio_changed)
        rgb_box.addWidget(self.ma_use_rgb_check)
        rgb_row = QHBoxLayout()
        self.ma_r_spin = QSpinBox()
        self.ma_g_spin = QSpinBox()
        self.ma_b_spin = QSpinBox()
        for sp, prefix, name in ((self.ma_r_spin, "R ", "Red"), (self.ma_g_spin, "G ", "Green"), (self.ma_b_spin, "B ", "Blue")):
            sp.setRange(0, 255)
            sp.setPrefix(prefix)
            sp.setAccessibleName(f"Ambient {name} channel")
            install_wheel_guard(sp)
            sp.valueChanged.connect(self._on_mood_audio_changed)
            rgb_row.addWidget(sp)
        rgb_box.addLayout(rgb_row)
        ma_adv_form.addRow("Ambient RGB", rgb_box)

        self.ma_speed_spin = QDoubleSpinBox()
        self.ma_speed_spin.setRange(0.001, 0.1)
        self.ma_speed_spin.setDecimals(3)
        self.ma_speed_spin.setSingleStep(0.002)
        self.ma_speed_spin.setValue(0.007)
        self.ma_speed_spin.setAccessibleName("Async fade speed")
        install_wheel_guard(self.ma_speed_spin)
        self.ma_speed_spin.valueChanged.connect(self._on_mood_audio_changed)
        ma_adv_form.addRow("Fade Speed", self.ma_speed_spin)
        self.ma_advanced.body_layout.addLayout(ma_adv_form)
        lay.addWidget(self.ma_advanced)
        lay.addStretch()
        return scroll

    def _build_actor_fx_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()
        form = _make_form()

        self.afx_effect_combo = _compact_combo(QComboBox(), 8)
        self.afx_effect_combo.setAccessibleName("Character effect type")
        for key, caption in (
            ("emote", "Emote Bubble"),
            ("text_above_head", "Floating Speech Bubble"),
            ("jump", "Jump Hop"),
            ("shake", "Shake Character"),
            ("jitter_start", "Farmer Nervous Tremble (Start)"),
            ("jitter_stop", "Farmer Nervous Tremble (Stop)"),
            ("eyes", "Farmer Eyes / Blink"),
            ("farmer_eat", "Farmer Eat Item"),
            ("swim_start", "Enter Water (Swim)"),
            ("swim_stop", "Leave Water"),
            ("hide_shadow", "Hide Shadow"),
            ("show_shadow", "Show Shadow"),
        ):
            self.afx_effect_combo.addItem(caption, key)
        self.afx_effect_combo.currentIndexChanged.connect(self._on_actor_fx_changed)
        form.addRow("Effect", self.afx_effect_combo)

        self.afx_actor_combo = _compact_combo(QComboBox(), 8)
        self.afx_actor_combo.setAccessibleName("Target character for effect")
        self.afx_actor_combo.currentIndexChanged.connect(self._on_actor_fx_changed)
        form.addRow("Character", self.afx_actor_combo)

        self.afx_emote_combo = _compact_combo(QComboBox(), 8)
        self.afx_emote_combo.setAccessibleName("Emote bubble icon")
        for eid, caption in _EMOTE_OPTIONS:
            self.afx_emote_combo.addItem(caption, eid)
        self.afx_emote_combo.currentIndexChanged.connect(self._on_actor_fx_changed)
        form.addRow("Emote", self.afx_emote_combo)

        self.afx_no_sound_check = QCheckBox("Silent emote (no sound)")
        self.afx_no_sound_check.toggled.connect(self._on_actor_fx_changed)
        form.addRow("", self.afx_no_sound_check)

        self.afx_text_edit = QLineEdit()
        self.afx_text_edit.setPlaceholderText("Short bubble text above head…")
        self.afx_text_edit.setAccessibleName("Floating speech bubble text")
        self.afx_text_edit.textChanged.connect(self._on_actor_fx_changed)
        form.addRow("Bubble Text", self.afx_text_edit)

        self.afx_item_edit = QLineEdit()
        self.afx_item_edit.setPlaceholderText("Item ID (e.g. 395 for Coffee)")
        self.afx_item_edit.setAccessibleName("Item ID for Farmer Eat")
        self.afx_item_edit.textChanged.connect(self._on_actor_fx_changed)
        form.addRow("Eat Item ID", self.afx_item_edit)

        self.afx_dur_spin = QSpinBox()
        self.afx_dur_spin.setRange(10, 60000)
        self.afx_dur_spin.setSingleStep(100)
        self.afx_dur_spin.setValue(1000)
        self.afx_dur_spin.setSuffix(" ms")
        self.afx_dur_spin.setAccessibleName("Effect duration milliseconds")
        install_wheel_guard(self.afx_dur_spin)
        self.afx_dur_spin.valueChanged.connect(self._on_actor_fx_changed)
        form.addRow("Duration", self.afx_dur_spin)

        self.afx_velocity_spin = QDoubleSpinBox()
        self.afx_velocity_spin.setRange(0.0, 50.0)
        self.afx_velocity_spin.setDecimals(1)
        self.afx_velocity_spin.setSingleStep(1.0)
        self.afx_velocity_spin.setValue(8.0)
        self.afx_velocity_spin.setAccessibleName("Jump upward velocity")
        install_wheel_guard(self.afx_velocity_spin)
        self.afx_velocity_spin.valueChanged.connect(self._on_actor_fx_changed)
        form.addRow("Jump Velocity", self.afx_velocity_spin)

        eyes_row = QHBoxLayout()
        self.afx_eye_state_spin = QSpinBox()
        self.afx_eye_state_spin.setRange(-10, 20)
        self.afx_eye_state_spin.setValue(1)
        self.afx_eye_state_spin.setPrefix("State ")
        self.afx_eye_state_spin.setAccessibleName("Farmer eye state")
        install_wheel_guard(self.afx_eye_state_spin)
        self.afx_eye_state_spin.valueChanged.connect(self._on_actor_fx_changed)
        self.afx_blink_spin = QSpinBox()
        self.afx_blink_spin.setRange(-60000, 60000)
        self.afx_blink_spin.setValue(-2000)
        self.afx_blink_spin.setSuffix(" ms")
        self.afx_blink_spin.setAccessibleName("Farmer blink timer")
        install_wheel_guard(self.afx_blink_spin)
        self.afx_blink_spin.valueChanged.connect(self._on_actor_fx_changed)
        eyes_row.addWidget(self.afx_eye_state_spin)
        eyes_row.addWidget(self.afx_blink_spin)
        form.addRow("Eyes / Blink", eyes_row)
        lay.addLayout(form)

        self.afx_farmer_note = label(
            "In Stardew Valley 1.6, nervous tremble, eyes, and eating apply only to the Farmer.",
            "hint",
            True,
        )
        self.afx_farmer_note.setVisible(False)
        lay.addWidget(self.afx_farmer_note)
        lay.addStretch()
        return scroll

    def _build_motion_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()
        form = _make_form()

        self.mot_mode_combo = _compact_combo(QComboBox(), 8)
        self.mot_mode_combo.setAccessibleName("Character movement action")
        for key, caption in (
            ("face", "Turn Facing Direction"),
            ("warp", "Instant Placement / Offstage"),
            ("position_offset", "Lean-In / Pixel Offset"),
            ("draw_offset", "Visual Draw Offset"),
            ("set_speed", "Set Walk Speed"),
            ("stop_patrols", "Stop Looping Patrols"),
        ):
            self.mot_mode_combo.addItem(caption, key)
        self.mot_mode_combo.currentIndexChanged.connect(self._on_motion_changed)
        form.addRow("Mode", self.mot_mode_combo)

        self.mot_actor_combo = _compact_combo(QComboBox(), 8)
        self.mot_actor_combo.setAccessibleName("Character to move or turn")
        self.mot_actor_combo.currentIndexChanged.connect(self._on_motion_changed)
        form.addRow("Character", self.mot_actor_combo)

        self.mot_facing_combo = _compact_combo(QComboBox(), 6)
        self.mot_facing_combo.setAccessibleName("Facing direction")
        for val, caption in ((0, "↑ Up"), (1, "→ Right"), (2, "↓ Down"), (3, "← Left")):
            self.mot_facing_combo.addItem(caption, val)
        self.mot_facing_combo.currentIndexChanged.connect(self._on_motion_changed)
        form.addRow("Facing", self.mot_facing_combo)

        xy_row = QHBoxLayout()
        self.mot_x_spin = QSpinBox()
        self.mot_x_spin.setRange(-10000, 10000)
        self.mot_x_spin.setPrefix("X ")
        self.mot_x_spin.setAccessibleName("Horizontal tile or pixel offset")
        install_wheel_guard(self.mot_x_spin)
        self.mot_x_spin.valueChanged.connect(self._on_motion_changed)
        self.mot_y_spin = QSpinBox()
        self.mot_y_spin.setRange(-10000, 10000)
        self.mot_y_spin.setPrefix("Y ")
        self.mot_y_spin.setAccessibleName("Vertical tile or pixel offset")
        install_wheel_guard(self.mot_y_spin)
        self.mot_y_spin.valueChanged.connect(self._on_motion_changed)
        xy_row.addWidget(self.mot_x_spin)
        xy_row.addWidget(self.mot_y_spin)
        form.addRow("Tile / Offset", xy_row)

        slide_row = QHBoxLayout()
        self.mot_steps_spin = QSpinBox()
        self.mot_steps_spin.setRange(1, 32)
        self.mot_steps_spin.setValue(1)
        self.mot_steps_spin.setPrefix("Steps ")
        self.mot_steps_spin.setAccessibleName("Smooth slide steps")
        install_wheel_guard(self.mot_steps_spin)
        self.mot_steps_spin.valueChanged.connect(self._on_motion_changed)
        self.mot_step_ms_spin = QSpinBox()
        self.mot_step_ms_spin.setRange(16, 1000)
        self.mot_step_ms_spin.setValue(50)
        self.mot_step_ms_spin.setSuffix(" ms")
        self.mot_step_ms_spin.setAccessibleName("Milliseconds per slide step")
        install_wheel_guard(self.mot_step_ms_spin)
        self.mot_step_ms_spin.valueChanged.connect(self._on_motion_changed)
        slide_row.addWidget(self.mot_steps_spin)
        slide_row.addWidget(self.mot_step_ms_spin)
        form.addRow("Smooth Slide", slide_row)

        self.mot_speed_spin = QSpinBox()
        self.mot_speed_spin.setRange(1, 8)
        self.mot_speed_spin.setValue(2)
        self.mot_speed_spin.setAccessibleName("Walk speed value")
        install_wheel_guard(self.mot_speed_spin)
        self.mot_speed_spin.valueChanged.connect(self._on_motion_changed)
        form.addRow("Walk Speed", self.mot_speed_spin)
        lay.addLayout(form)

        self.mot_offstage_check = QCheckBox("Hide character offstage (-100, -100)")
        self.mot_offstage_check.toggled.connect(self._on_motion_changed)
        lay.addWidget(self.mot_offstage_check)
        self.mot_wait_next_check = QCheckBox("Finish current tile before stopping patrols")
        self.mot_wait_next_check.setChecked(True)
        self.mot_wait_next_check.toggled.connect(self._on_motion_changed)
        lay.addWidget(self.mot_wait_next_check)
        lay.addStretch()
        return scroll

    def _build_outfit_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()
        form = _make_form()
        self.out_actor_combo = _compact_combo(QComboBox(), 8)
        self.out_actor_combo.setAccessibleName("Character changing outfit")
        self.out_actor_combo.currentIndexChanged.connect(self._on_outfit_changed)
        form.addRow("Character", self.out_actor_combo)

        self.out_choice_combo = _compact_combo(QComboBox(), 8)
        self.out_choice_combo.setAccessibleName("Event outfit choice")
        self.out_choice_combo.currentIndexChanged.connect(self._on_outfit_changed)
        form.addRow("Event Outfit", self.out_choice_combo)
        lay.addLayout(form)

        self.out_sprite_check = QCheckBox("Swap character sprite")
        self.out_sprite_check.setChecked(True)
        self.out_sprite_check.toggled.connect(self._on_outfit_changed)
        self.out_portrait_check = QCheckBox("Swap matching dialogue portrait")
        self.out_portrait_check.setChecked(True)
        self.out_portrait_check.toggled.connect(self._on_outfit_changed)
        lay.addWidget(self.out_sprite_check)
        lay.addWidget(self.out_portrait_check)
        self.create_outfit_btn = button(
            "+ Create Event Outfit…",
            lambda: self.createOutfitRequested.emit(str(self.out_actor_combo.currentData() or "$npc")),
            "primary",
        )
        self.create_outfit_btn.setIcon(event_icon("palette", 14, tone="light"))
        self.create_outfit_btn.setAccessibleName("Create a new event outfit with sprite and matching portrait")
        lay.addWidget(self.create_outfit_btn)

        self.out_advanced = _CollapsibleSection("Advanced", expanded=False)
        out_adv_form = _make_form()
        self.out_raw_suffix_edit = QLineEdit()
        self.out_raw_suffix_edit.setPlaceholderText("Optional vanilla suffix (e.g. Hospital, Beach)")
        self.out_raw_suffix_edit.setAccessibleName("Vanilla outfit suffix")
        self.out_raw_suffix_edit.textChanged.connect(self._on_outfit_changed)
        out_adv_form.addRow("Vanilla Suffix", self.out_raw_suffix_edit)
        self.out_advanced.body_layout.addLayout(out_adv_form)
        lay.addWidget(self.out_advanced)
        lay.addStretch()
        return scroll

    def _build_tile_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()
        form = _make_form()

        self.tile_mode_combo = _compact_combo(QComboBox(), 8)
        self.tile_mode_combo.setAccessibleName("Map tile action mode")
        for key, caption in (
            ("do_action", "Trigger Map Action (Lamp / Door)"),
            ("make_invisible", "Clear Obstacles / Furniture Area"),
            ("change_tile", "Change Map Tile Index"),
            ("remove_tile", "Remove Map Tile"),
        ):
            self.tile_mode_combo.addItem(caption, key)
        self.tile_mode_combo.currentIndexChanged.connect(self._on_tile_changed)
        form.addRow("Action", self.tile_mode_combo)

        self.tile_layer_combo = _compact_combo(QComboBox(), 8)
        self.tile_layer_combo.setAccessibleName("Map layer")
        for lyr in ("Back", "Buildings", "Front", "AlwaysFront"):
            self.tile_layer_combo.addItem(lyr, lyr)
        self.tile_layer_combo.currentIndexChanged.connect(self._on_tile_changed)
        form.addRow("Layer", self.tile_layer_combo)

        xy = QHBoxLayout()
        self.tile_x_spin = QSpinBox()
        self.tile_x_spin.setRange(0, 512)
        self.tile_x_spin.setPrefix("X ")
        self.tile_x_spin.setAccessibleName("Tile X coordinate")
        install_wheel_guard(self.tile_x_spin)
        self.tile_x_spin.valueChanged.connect(self._on_tile_changed)
        self.tile_y_spin = QSpinBox()
        self.tile_y_spin.setRange(0, 512)
        self.tile_y_spin.setPrefix("Y ")
        self.tile_y_spin.setAccessibleName("Tile Y coordinate")
        install_wheel_guard(self.tile_y_spin)
        self.tile_y_spin.valueChanged.connect(self._on_tile_changed)
        xy.addWidget(self.tile_x_spin)
        xy.addWidget(self.tile_y_spin)
        form.addRow("Position", xy)

        wh = QHBoxLayout()
        self.tile_w_spin = QSpinBox()
        self.tile_w_spin.setRange(1, 64)
        self.tile_w_spin.setValue(1)
        self.tile_w_spin.setPrefix("W ")
        self.tile_w_spin.setAccessibleName("Clear area width")
        install_wheel_guard(self.tile_w_spin)
        self.tile_w_spin.valueChanged.connect(self._on_tile_changed)
        self.tile_h_spin = QSpinBox()
        self.tile_h_spin.setRange(1, 64)
        self.tile_h_spin.setValue(1)
        self.tile_h_spin.setPrefix("H ")
        self.tile_h_spin.setAccessibleName("Clear area height")
        install_wheel_guard(self.tile_h_spin)
        self.tile_h_spin.valueChanged.connect(self._on_tile_changed)
        wh.addWidget(self.tile_w_spin)
        wh.addWidget(self.tile_h_spin)
        form.addRow("Area Size", wh)

        self.tile_idx_spin = QSpinBox()
        self.tile_idx_spin.setRange(0, 10000)
        self.tile_idx_spin.setAccessibleName("Tile index")
        install_wheel_guard(self.tile_idx_spin)
        self.tile_idx_spin.valueChanged.connect(self._on_tile_changed)
        form.addRow("Tile Index", self.tile_idx_spin)
        lay.addLayout(form)
        lay.addStretch()
        return scroll

    def _build_effect_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()
        form = _make_form()

        self.eff_mode_combo = _compact_combo(QComboBox(), 8)
        self.eff_mode_combo.setAccessibleName("Story reward or flag type")
        for key, caption in (
            ("friendship", "Friendship Points"),
            ("add_item", "Give Item"),
            ("item_above_head", "Hold Item Above Head"),
            ("remove_item", "Remove Item"),
            ("mail_tomorrow", "Queue Mail (Tomorrow)"),
            ("mail_today", "Queue Mail (Today)"),
            ("set_flag", "Set Story Flag"),
            ("conversation_topic", "Town Conversation Topic"),
            ("money", "Give / Take Gold"),
            ("add_world_state", "Add Story World Flag"),
            ("remove_world_state", "Remove Story World Flag"),
            ("add_quest", "Add Quest"),
            ("remove_quest", "Remove Quest"),
            ("add_cooking_recipe", "Learn Cooking Recipe"),
            ("add_crafting_recipe", "Learn Crafting Recipe"),
            ("trigger_action", "Custom Trigger Action"),
        ):
            self.eff_mode_combo.addItem(caption, key)
        self.eff_mode_combo.currentIndexChanged.connect(self._on_effect_changed)
        form.addRow("Effect", self.eff_mode_combo)

        self.eff_actor_combo = _compact_combo(QComboBox(), 8)
        self.eff_actor_combo.setAccessibleName("Character receiving friendship change")
        self.eff_actor_combo.currentIndexChanged.connect(self._on_effect_changed)
        form.addRow("Character", self.eff_actor_combo)

        self.eff_target_edit = QLineEdit()
        self.eff_target_edit.setPlaceholderText("Item, mail, flag, topic, or recipe ID")
        self.eff_target_edit.setAccessibleName("Target reward or flag ID")
        self.eff_target_edit.textChanged.connect(self._on_effect_changed)
        form.addRow("Target ID", self.eff_target_edit)

        self.eff_amount_spin = QSpinBox()
        self.eff_amount_spin.setRange(-100000, 100000)
        self.eff_amount_spin.setSingleStep(25)
        self.eff_amount_spin.setValue(25)
        self.eff_amount_spin.setAccessibleName("Amount")
        install_wheel_guard(self.eff_amount_spin)
        self.eff_amount_spin.valueChanged.connect(self._on_effect_changed)
        form.addRow("Amount", self.eff_amount_spin)

        self.eff_days_spin = QSpinBox()
        self.eff_days_spin.setRange(0, 999)
        self.eff_days_spin.setValue(4)
        self.eff_days_spin.setSuffix(" days")
        self.eff_days_spin.setAccessibleName("Conversation topic days")
        install_wheel_guard(self.eff_days_spin)
        self.eff_days_spin.valueChanged.connect(self._on_effect_changed)
        form.addRow("Topic Days", self.eff_days_spin)
        lay.addLayout(form)
        lay.addStretch()
        return scroll

    def _build_pause_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()

        presets = QGridLayout()
        presets.setHorizontalSpacing(4)
        presets.setVerticalSpacing(4)
        for idx, (caption, ms) in enumerate((("0.3s", 300), ("0.6s", 600), ("1.0s", 1000), ("1.5s", 1500), ("2.5s", 2500))):
            b = QToolButton()
            b.setText(caption)
            b.setStyleSheet(_COMPACT_ICON_CSS)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            b.setAccessibleName(f"Set pause to {caption}")
            b.clicked.connect(lambda _=False, v=ms: self.pause_ms_spin.setValue(v))
            presets.addWidget(b, idx // 3, idx % 3)
        lay.addLayout(presets)

        form = _make_form()
        self.pause_ms_spin = QSpinBox()
        self.pause_ms_spin.setRange(1, 120000)
        self.pause_ms_spin.setSingleStep(100)
        self.pause_ms_spin.setValue(600)
        self.pause_ms_spin.setSuffix(" ms")
        self.pause_ms_spin.setAccessibleName("Pause duration in milliseconds")
        install_wheel_guard(self.pause_ms_spin)
        self.pause_ms_spin.valueChanged.connect(self._on_pause_changed)
        form.addRow("Duration", self.pause_ms_spin)
        lay.addLayout(form)

        self.pause_precise_check = QCheckBox("Use exact timer (don't skip on click)")
        self.pause_precise_check.toggled.connect(self._on_pause_changed)
        lay.addWidget(self.pause_precise_check)

        self.pause_parallel = _ParallelActionsSection()
        self.pause_parallel.cueSelected.connect(self.selectCueRequested.emit)
        self.pause_parallel.cueRemoved.connect(self.removeParallelActionRequested.emit)
        self.pause_parallel.addActionRequested.connect(self.addParallelActionRequested.emit)
        self.pause_parallel.kissRequested.connect(self.kissMomentRequested.emit)
        lay.addWidget(self.pause_parallel)
        lay.addStretch()
        return scroll

    def _build_wait_motion_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()
        form = _make_form()
        self.wm_mode_combo = _compact_combo(QComboBox(), 8)
        self.wm_mode_combo.setAccessibleName("Wait for walkers mode")
        self.wm_mode_combo.addItem("Wait for all moving characters", "all")
        self.wm_mode_combo.addItem("Wait for one specific character", "actor")
        self.wm_mode_combo.currentIndexChanged.connect(self._on_wait_motion_changed)
        form.addRow("Wait Mode", self.wm_mode_combo)

        self.wm_actor_combo = _compact_combo(QComboBox(), 8)
        self.wm_actor_combo.setAccessibleName("Character to wait for")
        self.wm_actor_combo.currentIndexChanged.connect(self._on_wait_motion_changed)
        form.addRow("Character", self.wm_actor_combo)

        tile_box = QVBoxLayout()
        tile_box.setSpacing(4)
        self.wm_use_tile_check = QCheckBox("Wait until passing tile (X, Y)")
        self.wm_use_tile_check.toggled.connect(self._on_wait_motion_changed)
        tile_box.addWidget(self.wm_use_tile_check)
        tile_row = QHBoxLayout()
        self.wm_x_spin = QSpinBox()
        self.wm_x_spin.setRange(0, 512)
        self.wm_x_spin.setPrefix("X ")
        self.wm_x_spin.setAccessibleName("Target tile X to wait for")
        install_wheel_guard(self.wm_x_spin)
        self.wm_x_spin.valueChanged.connect(self._on_wait_motion_changed)
        self.wm_y_spin = QSpinBox()
        self.wm_y_spin.setRange(0, 512)
        self.wm_y_spin.setPrefix("Y ")
        self.wm_y_spin.setAccessibleName("Target tile Y to wait for")
        install_wheel_guard(self.wm_y_spin)
        self.wm_y_spin.valueChanged.connect(self._on_wait_motion_changed)
        tile_row.addWidget(self.wm_x_spin)
        tile_row.addWidget(self.wm_y_spin)
        tile_box.addLayout(tile_row)
        form.addRow("Target Tile", tile_box)
        lay.addLayout(form)

        self.wm_parallel = _ParallelActionsSection()
        self.wm_parallel.cueSelected.connect(self.selectCueRequested.emit)
        self.wm_parallel.cueRemoved.connect(self.removeParallelActionRequested.emit)
        self.wm_parallel.addActionRequested.connect(self.addParallelActionRequested.emit)
        self.wm_parallel.kissRequested.connect(self.kissMomentRequested.emit)
        lay.addWidget(self.wm_parallel)
        lay.addStretch()
        return scroll

    def _build_fade_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()
        form = _make_form()
        self.fade_dir_combo = _compact_combo(QComboBox(), 8)
        self.fade_dir_combo.setAccessibleName("Fade direction")
        self.fade_dir_combo.addItem("Fade to Black", "to_black")
        self.fade_dir_combo.addItem("Fade to Clear", "to_clear")
        self.fade_dir_combo.currentIndexChanged.connect(self._on_fade_changed)
        form.addRow("Direction", self.fade_dir_combo)

        self.fade_speed_spin = QDoubleSpinBox()
        self.fade_speed_spin.setRange(0.001, 0.1)
        self.fade_speed_spin.setDecimals(3)
        self.fade_speed_spin.setSingleStep(0.002)
        self.fade_speed_spin.setValue(0.007)
        self.fade_speed_spin.setAccessibleName("Fade speed")
        install_wheel_guard(self.fade_speed_spin)
        self.fade_speed_spin.valueChanged.connect(self._on_fade_changed)
        form.addRow("Fade Speed", self.fade_speed_spin)
        lay.addLayout(form)

        self.fade_unfade_check = QCheckBox("Use Wakeup Reveal (fade unfade)")
        self.fade_unfade_check.toggled.connect(self._on_fade_changed)
        self.fade_global_check = QCheckBox("Global screen curtain")
        self.fade_global_check.setChecked(True)
        self.fade_global_check.toggled.connect(self._on_fade_changed)
        lay.addWidget(self.fade_unfade_check)
        lay.addWidget(self.fade_global_check)

        self.fade_parallel = _ParallelActionsSection()
        self.fade_parallel.cueSelected.connect(self.selectCueRequested.emit)
        self.fade_parallel.cueRemoved.connect(self.removeParallelActionRequested.emit)
        self.fade_parallel.addActionRequested.connect(self.addParallelActionRequested.emit)
        self.fade_parallel.kissRequested.connect(self.kissMomentRequested.emit)
        lay.addWidget(self.fade_parallel)
        lay.addStretch()
        return scroll

    def _build_raw_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()
        self.raw_editor = RawCommandEditor()
        self.raw_editor.applied.connect(self._on_raw_applied)
        lay.addWidget(self.raw_editor)

        self.raw_parallel = _ParallelActionsSection()
        self.raw_parallel.cueSelected.connect(self.selectCueRequested.emit)
        self.raw_parallel.cueRemoved.connect(self.removeParallelActionRequested.emit)
        self.raw_parallel.addActionRequested.connect(self.addParallelActionRequested.emit)
        self.raw_parallel.kissRequested.connect(self.kissMomentRequested.emit)
        lay.addWidget(self.raw_parallel)
        lay.addStretch()
        return scroll

    def _build_choice_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()

        mode_row = QHBoxLayout()
        mode_row.addWidget(label("Style:", "fieldLabel"))
        self.choice_mode_combo = _compact_combo(QComboBox(), 8)
        self.choice_mode_combo.setAccessibleName("Choice style")
        self.choice_mode_combo.addItem("Quick Reply (2–8 options, rejoins)", "quick_reply")
        self.choice_mode_combo.addItem("Story Branch (2–4 lanes)", "branch")
        self.choice_mode_combo.addItem("Conditional Branch (If Flag)", "conditional_branch")
        self.choice_mode_combo.addItem("Split Question (Next Dialogue)", "set_split")
        self.choice_mode_combo.currentIndexChanged.connect(self._on_choice_mode_changed)
        mode_row.addWidget(self.choice_mode_combo, 1)
        lay.addLayout(mode_row)

        self.choice_prompt_edit = QLineEdit()
        self.choice_prompt_edit.setPlaceholderText("Question prompt shown to the player…")
        self.choice_prompt_edit.setAccessibleName("Choice question prompt")
        self.choice_prompt_edit.textChanged.connect(self._on_choice_prompt_changed)
        lay.addWidget(self.choice_prompt_edit)

        self.choice_cond_frame = QFrame()
        cf = _make_form()
        self.choice_cond_frame.setLayout(cf)
        cf.setContentsMargins(0, 0, 0, 0)
        self.choice_cond_flag_edit = QLineEdit()
        self.choice_cond_flag_edit.setPlaceholderText("Flag or past answer ID (e.g. saw_pier_duet)")
        self.choice_cond_flag_edit.setAccessibleName("Condition flag or past choice ID")
        self.choice_cond_flag_edit.textChanged.connect(self._on_choice_cond_changed)
        cf.addRow("If Flag Set", self.choice_cond_flag_edit)
        self.choice_cond_frame.setVisible(False)
        lay.addWidget(self.choice_cond_frame)

        self.choice_quick_box = QFrame()
        self.choice_quick_box.setObjectName("panel")
        ql = QVBoxLayout(self.choice_quick_box)
        ql.setContentsMargins(8, 8, 8, 8)
        ql.setSpacing(6)
        qh = QHBoxLayout()
        qh.addWidget(label("Quick Reply Options (up to 8)", "fieldLabel"), 1)
        self.add_quick_opt_btn = button("+ Option", self._add_quick_option, "quiet")
        qh.addWidget(self.add_quick_opt_btn)
        ql.addLayout(qh)

        self.quick_opt_list = QListWidget()
        self.quick_opt_list.setMaximumHeight(96)
        self.quick_opt_list.setAccessibleName("Quick reply options")
        self.quick_opt_list.currentRowChanged.connect(self._on_quick_opt_selected)
        ql.addWidget(self.quick_opt_list)

        qopt_form = _make_form()
        self.quick_opt_label_edit = QLineEdit()
        self.quick_opt_label_edit.setPlaceholderText("Player answer text…")
        self.quick_opt_label_edit.setAccessibleName("Selected option answer text")
        self.quick_opt_label_edit.textEdited.connect(self._on_quick_opt_edited)
        qopt_form.addRow("Option Text", self.quick_opt_label_edit)

        self.quick_sub_row = QWidget()
        qsl = QVBoxLayout(self.quick_sub_row)
        qsl.setContentsMargins(0, 0, 0, 0)
        qsl.setSpacing(4)
        qsh = QHBoxLayout()
        self.quick_sub_label = label("Reply Steps (1)", "muted")
        qsh.addWidget(self.quick_sub_label, 1)
        qsh.addWidget(button("+ Step", self._add_quick_sub_step, "quiet"))
        qsh.addWidget(button("−", self._remove_quick_sub_step, "quiet"))
        qsl.addLayout(qsh)
        self.quick_sub_list = QListWidget()
        self.quick_sub_list.setMaximumHeight(72)
        self.quick_sub_list.setAccessibleName("Quick reply sub-steps")
        self.quick_sub_list.currentRowChanged.connect(self._on_quick_sub_selected)
        qsl.addWidget(self.quick_sub_list)
        ql.addWidget(self.quick_sub_row)

        self.quick_opt_speaker_combo = _compact_combo(QComboBox(), 8)
        self.quick_opt_speaker_combo.setAccessibleName("Quick reply speaker")
        self.quick_opt_speaker_combo.currentIndexChanged.connect(self._on_quick_opt_edited)
        qopt_form.addRow("Speaker", self.quick_opt_speaker_combo)

        self.quick_opt_reply_edit = QPlainTextEdit()
        self.quick_opt_reply_edit.setMinimumHeight(72)
        self.quick_opt_reply_edit.setPlaceholderText("Character's reply line for this option…")
        self.quick_opt_reply_edit.setAccessibleName("Character reply for selected option")
        self.quick_opt_reply_edit.textChanged.connect(self._on_quick_opt_edited)
        qopt_form.addRow("Reply Line", self.quick_opt_reply_edit)

        self.quick_opt_pts_spin = QSpinBox()
        self.quick_opt_pts_spin.setRange(-500, 500)
        self.quick_opt_pts_spin.setSingleStep(25)
        self.quick_opt_pts_spin.setSuffix(" pts")
        self.quick_opt_pts_spin.setAccessibleName("Option friendship points change")
        install_wheel_guard(self.quick_opt_pts_spin)
        self.quick_opt_pts_spin.valueChanged.connect(self._on_quick_opt_edited)
        qopt_form.addRow("Friendship", self.quick_opt_pts_spin)
        ql.addLayout(qopt_form)

        qrm_row = QHBoxLayout()
        qrm_row.addStretch()
        self.rm_quick_opt_btn = button("Remove Option", self._remove_quick_option, "quiet")
        qrm_row.addWidget(self.rm_quick_opt_btn)
        ql.addLayout(qrm_row)
        lay.addWidget(self.choice_quick_box)

        self.choice_branch_box = QFrame()
        self.choice_branch_box.setObjectName("panel")
        bl = QVBoxLayout(self.choice_branch_box)
        bl.setContentsMargins(8, 8, 8, 8)
        bl.setSpacing(6)
        bh = QHBoxLayout()
        bh.addWidget(label("Story Branch Lanes", "fieldLabel"), 1)
        self.add_branch_opt_btn = button("+ Lane", self._add_branch_lane, "quiet")
        bh.addWidget(self.add_branch_opt_btn)
        bl.addLayout(bh)

        self.branch_lanes_layout = QVBoxLayout()
        self.branch_lanes_layout.setSpacing(5)
        bl.addLayout(self.branch_lanes_layout)
        self.choice_branch_box.setVisible(False)
        lay.addWidget(self.choice_branch_box)

        self.choice_split_box = QFrame()
        self.choice_split_box.setObjectName("panel")
        spl = QVBoxLayout(self.choice_split_box)
        spl.setContentsMargins(8, 8, 8, 8)
        spl.addWidget(label("Split Question Options (one per line)", "fieldLabel"))
        self.split_options_edit = QPlainTextEdit()
        self.split_options_edit.setMinimumHeight(80)
        self.split_options_edit.setPlaceholderText("Option 1\nOption 2")
        self.split_options_edit.setAccessibleName("Split question options")
        self.split_options_edit.textChanged.connect(self._on_split_options_changed)
        spl.addWidget(self.split_options_edit)
        self.choice_split_box.setVisible(False)
        lay.addWidget(self.choice_split_box)

        self.choice_parallel = _ParallelActionsSection()
        self.choice_parallel.cueSelected.connect(self.selectCueRequested.emit)
        self.choice_parallel.cueRemoved.connect(self.removeParallelActionRequested.emit)
        self.choice_parallel.addActionRequested.connect(self.addParallelActionRequested.emit)
        self.choice_parallel.kissRequested.connect(self.kissMomentRequested.emit)
        lay.addWidget(self.choice_parallel)

        lay.addStretch()
        return scroll

    def _build_scene_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()

        form = _make_form()
        self.sc_name_edit = QLineEdit()
        self.sc_name_edit.setAccessibleName("Scene name")
        self.sc_name_edit.textEdited.connect(self._on_scene_changed)
        form.addRow("Scene Name", self.sc_name_edit)

        map_row = QHBoxLayout()
        self.sc_map_label = label("Town", "fieldLabel", True)
        map_row.addWidget(self.sc_map_label, 1)
        self.sc_change_map_btn = button("Change…", self.changeSceneMapRequested.emit, "quiet")
        self.sc_change_map_btn.setAccessibleName("Choose Valley location, custom place, or cutscene set")
        map_row.addWidget(self.sc_change_map_btn)
        form.addRow("Location", map_row)

        self.sc_trans_combo = _compact_combo(QComboBox(), 8)
        self.sc_trans_combo.setAccessibleName("Scene entrance transition")
        for key, caption in _TRANSITION_OPTIONS:
            self.sc_trans_combo.addItem(caption, key)
        self.sc_trans_combo.currentIndexChanged.connect(self._on_scene_changed)
        form.addRow("Transition", self.sc_trans_combo)

        self.sc_music_combo = _compact_combo(QComboBox(), 8)
        self.sc_music_combo.setEditable(True)
        self.sc_music_combo.setAccessibleName("Scene background music")
        for key, caption in _MUSIC_OPTIONS:
            self.sc_music_combo.addItem(caption, key)
        self.sc_music_combo.currentIndexChanged.connect(self._on_scene_changed)
        self.sc_music_combo.editTextChanged.connect(self._on_scene_changed)
        form.addRow("Music", self.sc_music_combo)
        lay.addLayout(form)

        self.sc_advanced = _CollapsibleSection("Advanced", expanded=False)
        sc_adv_form = _make_form()
        self.sc_season_combo = _compact_combo(QComboBox(), 8)
        self.sc_season_combo.setAccessibleName("Scene season appearance override")
        for key, caption in (
            (None, "Match trigger season"),
            ("spring", "Spring"),
            ("summer", "Summer"),
            ("fall", "Fall"),
            ("winter", "Winter"),
        ):
            self.sc_season_combo.addItem(caption, key)
        self.sc_season_combo.currentIndexChanged.connect(self._on_scene_changed)
        sc_adv_form.addRow("Season Look", self.sc_season_combo)

        spd_row = QHBoxLayout()
        self.sc_fade_out_spin = QDoubleSpinBox()
        self.sc_fade_out_spin.setRange(0.001, 0.1)
        self.sc_fade_out_spin.setDecimals(3)
        self.sc_fade_out_spin.setSingleStep(0.002)
        self.sc_fade_out_spin.setValue(0.007)
        self.sc_fade_out_spin.setPrefix("Out ")
        self.sc_fade_out_spin.setAccessibleName("Scene fade out speed")
        install_wheel_guard(self.sc_fade_out_spin)
        self.sc_fade_out_spin.valueChanged.connect(self._on_scene_changed)
        self.sc_fade_in_spin = QDoubleSpinBox()
        self.sc_fade_in_spin.setRange(0.001, 0.1)
        self.sc_fade_in_spin.setDecimals(3)
        self.sc_fade_in_spin.setSingleStep(0.002)
        self.sc_fade_in_spin.setValue(0.007)
        self.sc_fade_in_spin.setPrefix("In ")
        self.sc_fade_in_spin.setAccessibleName("Scene fade in speed")
        install_wheel_guard(self.sc_fade_in_spin)
        self.sc_fade_in_spin.valueChanged.connect(self._on_scene_changed)
        spd_row.addWidget(self.sc_fade_out_spin)
        spd_row.addWidget(self.sc_fade_in_spin)
        sc_adv_form.addRow("Fade Speeds", spd_row)

        self.sc_bg_color_edit = QLineEdit()
        self.sc_bg_color_edit.setPlaceholderText("Default (optional #RRGGBB)")
        self.sc_bg_color_edit.setAccessibleName("Scene backdrop color hex")
        self.sc_bg_color_edit.textChanged.connect(self._on_scene_changed)
        sc_adv_form.addRow("Backdrop Hex", self.sc_bg_color_edit)
        self.sc_advanced.body_layout.addLayout(sc_adv_form)
        lay.addWidget(self.sc_advanced)

        mood_box = QFrame()
        mood_box.setObjectName("panel")
        ml = QVBoxLayout(mood_box)
        ml.setContentsMargins(8, 8, 8, 8)
        ml.setSpacing(6)
        ml.addWidget(label("Mood Lighting", "fieldLabel"))
        m_row = QHBoxLayout()
        m_row.setSpacing(4)
        self.sc_light_group = QButtonGroup(self)
        self.sc_light_btns: dict[str, QToolButton] = {}
        for key, caption in (("natural", "Natural"), ("unlit_bright", "Full Bright"), ("custom", "Custom")):
            btn = QToolButton()
            btn.setText(caption)
            btn.setCheckable(True)
            btn.setStyleSheet(_COMPACT_ICON_CSS)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setAccessibleName(f"Scene mood lighting {caption}")
            btn.clicked.connect(lambda _=False, k=key: self._on_scene_light_mode(k))
            self.sc_light_group.addButton(btn)
            self.sc_light_btns[key] = btn
            m_row.addWidget(btn)
        ml.addLayout(m_row)

        self.sc_tint_row = QWidget()
        tl = QVBoxLayout(self.sc_tint_row)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(4)
        tint_top = QHBoxLayout()
        self.sc_tint_btn = QPushButton("#607090")
        self.sc_tint_btn.setAccessibleName("Scene lighting tint color")
        self.sc_tint_btn.clicked.connect(self._pick_scene_tint)
        tint_top.addWidget(self.sc_tint_btn)
        self.sc_dark_slider = QSlider(Qt.Orientation.Horizontal)
        self.sc_dark_slider.setRange(0, 100)
        self.sc_dark_slider.setValue(45)
        self.sc_dark_slider.setAccessibleName("Scene lighting darkness")
        self.sc_dark_slider.valueChanged.connect(self._on_scene_changed)
        tint_top.addWidget(self.sc_dark_slider, 1)
        tl.addLayout(tint_top)

        self.sc_use_rgb_check = QCheckBox("Exact subtractive RGB")
        self.sc_use_rgb_check.toggled.connect(self._on_scene_changed)
        tl.addWidget(self.sc_use_rgb_check)
        sc_rgb_row = QHBoxLayout()
        self.sc_r_spin = QSpinBox()
        self.sc_g_spin = QSpinBox()
        self.sc_b_spin = QSpinBox()
        for sp, prefix, cname in ((self.sc_r_spin, "R ", "Red"), (self.sc_g_spin, "G ", "Green"), (self.sc_b_spin, "B ", "Blue")):
            sp.setRange(0, 255)
            sp.setPrefix(prefix)
            sp.setAccessibleName(f"Scene ambient {cname}")
            install_wheel_guard(sp)
            sp.valueChanged.connect(self._on_scene_changed)
            sc_rgb_row.addWidget(sp)
        tl.addLayout(sc_rgb_row)
        self.sc_tint_row.setVisible(False)
        ml.addWidget(self.sc_tint_row)

        self.sc_rain_warn = label(
            "Stardew Valley overrides custom ambient light outdoors in rain — use Dreamy Color Glow instead!",
            "notice",
            True,
        )
        self.sc_rain_warn.setProperty("tone", "warning")
        self.sc_rain_warn.setVisible(False)
        ml.addWidget(self.sc_rain_warn)
        lay.addWidget(mood_box)

        obs_box = QFrame()
        obs_box.setObjectName("panel")
        ol = QVBoxLayout(obs_box)
        ol.setContentsMargins(8, 8, 8, 8)
        ol.setSpacing(5)
        ol.addWidget(label("Clear Farm / House Obstacles", "fieldLabel"))
        self.sc_obs_hint = label(
            "Temporarily hides farm crops, trees, or farmhouse furniture in a tile rectangle during this scene.",
            "hint",
            True,
        )
        ol.addWidget(self.sc_obs_hint)
        rect_grid = QGridLayout()
        rect_grid.setSpacing(4)
        self.sc_obs_x = QSpinBox()
        self.sc_obs_x.setRange(0, 200)
        self.sc_obs_x.setPrefix("X ")
        self.sc_obs_x.setAccessibleName("Obstacle clear rectangle X")
        install_wheel_guard(self.sc_obs_x)
        self.sc_obs_y = QSpinBox()
        self.sc_obs_y.setRange(0, 200)
        self.sc_obs_y.setPrefix("Y ")
        self.sc_obs_y.setAccessibleName("Obstacle clear rectangle Y")
        install_wheel_guard(self.sc_obs_y)
        self.sc_obs_w = QSpinBox()
        self.sc_obs_w.setRange(1, 64)
        self.sc_obs_w.setValue(6)
        self.sc_obs_w.setPrefix("W ")
        self.sc_obs_w.setAccessibleName("Obstacle clear rectangle width")
        install_wheel_guard(self.sc_obs_w)
        self.sc_obs_h = QSpinBox()
        self.sc_obs_h.setRange(1, 64)
        self.sc_obs_h.setValue(6)
        self.sc_obs_h.setPrefix("H ")
        self.sc_obs_h.setAccessibleName("Obstacle clear rectangle height")
        install_wheel_guard(self.sc_obs_h)
        rect_grid.addWidget(self.sc_obs_x, 0, 0)
        rect_grid.addWidget(self.sc_obs_y, 0, 1)
        rect_grid.addWidget(self.sc_obs_w, 1, 0)
        rect_grid.addWidget(self.sc_obs_h, 1, 1)
        ol.addLayout(rect_grid)
        obs_btns = QHBoxLayout()
        obs_btns.addWidget(button("+ Add Area", self._add_invisible_rect, "quiet"))
        obs_btns.addWidget(button("Remove", self._remove_invisible_rect, "quiet"))
        obs_btns.addStretch()
        ol.addLayout(obs_btns)
        self.sc_obs_list = QListWidget()
        self.sc_obs_list.setMaximumHeight(68)
        self.sc_obs_list.setAccessibleName("Cleared obstacle rectangles")
        ol.addWidget(self.sc_obs_list)
        lay.addWidget(obs_box)

        cast_box = QFrame()
        cast_box.setObjectName("panel")
        cl = QVBoxLayout(cast_box)
        cl.setContentsMargins(8, 8, 8, 8)
        cl.setSpacing(6)
        self.sc_cast_heading = label("Opening Cast (0/40)", "fieldLabel")
        cl.addWidget(self.sc_cast_heading)

        add_cast_row = QHBoxLayout()
        self.sc_add_actor_combo = _compact_combo(QComboBox(), 8)
        self.sc_add_actor_combo.setEditable(True)
        self.sc_add_actor_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.sc_add_actor_combo.setAccessibleName("Choose character to add to scene cast")
        add_cast_row.addWidget(self.sc_add_actor_combo, 1)
        add_cast_row.addWidget(button("+ Add", self._add_scene_actor, "quiet"))
        cl.addLayout(add_cast_row)

        self.sc_cast_list = QListWidget()
        self.sc_cast_list.setMaximumHeight(130)
        self.sc_cast_list.setAccessibleName("Scene opening cast list")
        self.sc_cast_list.currentRowChanged.connect(self._on_cast_row_selected)
        cl.addWidget(self.sc_cast_list)

        cast_top = QHBoxLayout()
        self.sc_actor_offstage = QCheckBox("Start offstage")
        self.sc_actor_offstage.toggled.connect(self._on_selected_cast_edited)
        cast_top.addWidget(self.sc_actor_offstage, 1)
        cast_top.addWidget(button("Remove", self._remove_scene_actor, "quiet"))
        cl.addLayout(cast_top)

        outfit_row = QHBoxLayout()
        outfit_row.addWidget(label("Outfit:", "muted"))
        self.sc_actor_outfit = _compact_combo(QComboBox(), 8)
        self.sc_actor_outfit.setAccessibleName("Actor starting event outfit")
        self.sc_actor_outfit.currentIndexChanged.connect(self._on_selected_cast_edited)
        outfit_row.addWidget(self.sc_actor_outfit, 1)
        cl.addLayout(outfit_row)

        pose_row = QHBoxLayout()
        pose_row.addWidget(label("Start Pose:", "muted"))
        self.sc_actor_pose = QSpinBox()
        self.sc_actor_pose.setRange(-1, 256)
        self.sc_actor_pose.setValue(-1)
        self.sc_actor_pose.setSpecialValueText("Idle")
        self.sc_actor_pose.setAccessibleName("Actor starting pose frame")
        install_wheel_guard(self.sc_actor_pose)
        self.sc_actor_pose.valueChanged.connect(self._on_selected_cast_edited)
        pose_row.addWidget(self.sc_actor_pose, 1)
        cl.addLayout(pose_row)
        lay.addWidget(cast_box)
        lay.addStretch()
        return scroll

    def _build_aftermath_page(self) -> QWidget:
        self.aftermath_panel = AftermathPanel()
        self.aftermath_panel.changed.connect(self._on_aftermath_changed)
        self.aftermath_panel.pickEndTileRequested.connect(self.pickEndTileRequested.emit)
        self.aftermath_panel.jumpToBranchRequested.connect(self.jumpToBranchRequested.emit)
        self.aftermath_panel.openLifeSectionRequested.connect(self.openLifeSectionRequested.emit)
        self.aftermath_panel.openLifeRuleRequested.connect(self.openLifeRuleRequested.emit)
        self.aftermath_panel.addLifeRuleRequested.connect(self.addLifeRuleRequested.emit)
        return self.aftermath_panel

    def _build_notes_page(self) -> QWidget:
        scroll, lay = _make_scroll_page()
        lay.addWidget(label("Shared creative brief for you and the AI Designer.", "hint", True))
        for attr, title, placeholder in (
            ("notes_premise", "Premise", "What brings your character and the farmer together here?"),
            ("notes_conflict", "Tension / Heart", "What emotional shift or surprise happens in this moment?"),
            ("notes_outcome", "Outcome", "How does their bond feel different afterward?"),
            ("notes_desc", "Short Summary", "Optional one-line reminder shown in lists…"),
            ("notes_aftermath", "Aftermath Notes", "Follow-up letters, reactions, or schedule shifts to keep in mind…"),
        ):
            lay.addWidget(label(title, "fieldLabel"))
            edit = QPlainTextEdit()
            edit.setMinimumHeight(62)
            edit.setMaximumHeight(96)
            edit.setPlaceholderText(placeholder)
            edit.setAccessibleName(f"Story notes: {title}")
            edit.textChanged.connect(self._on_notes_changed)
            setattr(self, attr, edit)
            lay.addWidget(edit)
        lay.addStretch()
        return scroll

    def _find_moment_number(self, beat_id: str) -> int | None:
        if self._event is None or not beat_id:
            return None
        counter = 0
        for sc in self._event.scenes:
            for b in sc.beats:
                counter += 1
                if b.id == beat_id:
                    return counter
        for br in self._event.branches.values():
            br_counter = 0
            for seg in br.segments:
                if isinstance(seg, SceneCut):
                    for b in seg.beats:
                        br_counter += 1
                        if b.id == beat_id:
                            return br_counter
                else:
                    br_counter += 1
                    if seg.id == beat_id:
                        return br_counter
        return None

    def _refresh_moment_summary_card(self, step: Beat, anc: DialogueAnchor) -> str:
        moment_num = self._find_moment_number(step.id)
        prefix = f"Moment {moment_num}" if moment_num is not None else "This moment"
        if anc.style == "message":
            heading = f"{prefix} · Narrator box"
        elif anc.style == "banner":
            heading = f"{prefix} · Banner notice"
        else:
            speaker_id = anc.actor or "$npc"
            speaker = self._actor_names.get(
                speaker_id,
                self._character.get("name") or "Your character" if speaker_id == "$npc" else speaker_id.removeprefix("temp:"),
            )
            heading = f"{prefix} · While {speaker} speaks"
        raw_text = " / ".join(anc.split_texts) if anc.style == "split_speak" else anc.text
        snippet = clean_story_snippet(raw_text, farmer_name="Farmer", max_len=116)
        self.dlg_moment_title.setText(heading)
        self.dlg_moment_snippet.setText(f"“{snippet}”" if snippet else "Empty dialogue line — write it in Step 3.")
        return prefix

    def _load_dialogue_step(self, step: Beat, anc: DialogueAnchor, *, active_outfit_id: str | None = None) -> None:
        self._loaded_dialogue_anchor = anc
        self._populate_actor_combo(self.dlg_speaker_combo, anc.actor or "$npc", include_narrator=False)
        with QSignalBlocker(self.dlg_style_combo):
            s_idx = self.dlg_style_combo.findData(anc.style)
            self.dlg_style_combo.setCurrentIndex(s_idx if s_idx >= 0 else 0)
        with QSignalBlocker(self.dlg_banner_color_spin):
            self.dlg_banner_color_spin.setValue(int(anc.banner_color))
        with QSignalBlocker(self.dlg_text_edit):
            if anc.style == "split_speak":
                self.dlg_text_edit.setPlainText("\n".join(anc.split_texts))
            else:
                self.dlg_text_edit.setPlainText(anc.text)
        self.dlg_speaker_combo.setEnabled(anc.style not in ("message", "banner"))
        self.dlg_split_hint.setVisible(anc.style == "split_speak")
        self.dlg_advanced.setVisible(anc.style == "banner")
        self.dlg_banner_row.setVisible(True)

        is_narrator = anc.style in ("message", "banner") or anc.actor == "farmer"
        self.dlg_emotion_bar.setVisible(not is_narrator)
        if not is_narrator:
            portrait_img = None
            if active_outfit_id and active_outfit_id in self._outfit_portraits:
                portrait_img = self._outfit_portraits[active_outfit_id]
            if portrait_img is None:
                portrait_img = self._portraits.get(anc.actor)
            self.dlg_emotion_bar.set_portraits(_portrait_frames_from_qimage(portrait_img))
            self.dlg_emotion_bar.sync_active()

        self._update_dialogue_fit_meter()
        prefix = self._refresh_moment_summary_card(step, anc)
        self.dlg_moment_card.setVisible(self._moment_first_mode)
        self.dlg_legacy_host.setVisible(not self._moment_first_mode)
        self.dlg_parallel.set_cues(step.cues, self._assets, self._actor_names)
        page_heading = prefix if self._moment_first_mode else "Dialogue step"
        self._show_page("dialogue", page_heading, icon_name="dialogue")

    def _insert_dlg_token(self, token: str) -> None:
        self.dlg_text_edit.insertPlainText(token)
        self.dlg_text_edit.setFocus()

    def _insert_gendered_word(self) -> None:
        self._insert_dlg_token("${handsome^beautiful}$")

    def _update_dialogue_fit_meter(self) -> None:
        text = self.dlg_text_edit.toPlainText()
        style = self.dlg_style_combo.currentData() or "speak"
        speaker_data = self.dlg_speaker_combo.currentData()
        is_narr = style in ("message", "banner") or speaker_data == "farmer"
        pages = dialogue_pages(text.replace("\n", "#$b#")) if text.strip() else []
        page_count = max(1, len(pages))
        max_lines = max((len(p.lines) for p in pages), default=1)
        err = validate_dialogue_text(text.replace("\n", "#$b#"), is_farmer_narration=is_narr, allow_empty=True)
        if err:
            self.dlg_fit_label.setText(err)
            self.dlg_fit_label.setStyleSheet(f"color: {COLORS['warning']}; font-weight: 600; font-size: 11px;")
            self.dlg_autofix_btn.setVisible("/" in text or '"' in text or "\\" in text)
        else:
            box_word = "box" if page_count == 1 else "boxes"
            fit_note = "fits cleanly" if max_lines <= BOX_LINES else f"wraps ({max_lines} lines)"
            self.dlg_fit_label.setText(f"{page_count} {box_word} · {fit_note}")
            self.dlg_fit_label.setStyleSheet(f"color: {COLORS['muted']}; font-size: 11px;")
            self.dlg_autofix_btn.setVisible(False)

    def _autofix_dialogue_text(self) -> None:
        text = self.dlg_text_edit.toPlainText()
        fixed = text.replace("/", " ").replace("\\", "")
        out: list[str] = []
        opening = True
        for ch in fixed:
            if ch == '"':
                out.append("“" if opening else "”")
                opening = not opening
            else:
                out.append(ch)
        self.dlg_text_edit.setPlainText("".join(out))

    def _on_dialogue_style_changed(self) -> None:
        if self._loading or self._current_beat is None:
            return
        style = self.dlg_style_combo.currentData() or "speak"
        if style == "bubble":
            cur_text = self.dlg_text_edit.toPlainText().strip()
            actor = str(self.dlg_speaker_combo.currentData() or "$npc")
            if actor == "farmer":
                actor = "$npc"
            bubble = ActorFx(id=str(uuid.uuid4()), effect="text_above_head", actor=actor, text=cur_text or "Over here!")
            updated = replace(self._current_beat, cues=(*self._current_beat.cues, bubble), anchor=None)
            self._current_beat = updated
            self.stepUpdated.emit(updated)
            return
        self._commit_dialogue_edit()

    def _on_dialogue_speaker_changed(self) -> None:
        if self._loading or self._current_beat is None:
            return
        actor = str(self.dlg_speaker_combo.currentData() or "$npc")
        self._commit_dialogue_edit()
        if self.dlg_emotion_bar.isVisible():
            self.dlg_emotion_bar.set_portraits(_portrait_frames_from_qimage(self._portraits.get(actor)))
            self.dlg_emotion_bar.sync_active()

    def _on_dialogue_text_changed(self) -> None:
        self._update_dialogue_fit_meter()
        if not self._loading:
            self._commit_dialogue_edit()

    def _commit_dialogue_edit_if_ready(self, *_args) -> None:
        if not self._loading:
            self._commit_dialogue_edit()

    def _commit_dialogue_edit(self) -> None:
        if self._current_beat is None:
            return
        old_anc = self._current_beat.anchor if isinstance(self._current_beat.anchor, DialogueAnchor) else None
        keep_expr = old_anc.expression if old_anc is not None else None
        keep_banner_color = self.dlg_banner_color_spin.value()
        style = self.dlg_style_combo.currentData() or "speak"
        speaker = str(self.dlg_speaker_combo.currentData() or (old_anc.actor if old_anc else "$npc") or "$npc")
        raw = self.dlg_text_edit.toPlainText()
        if style == "message":
            anc = DialogueAnchor(style="message", actor="farmer", text=raw, expression=keep_expr, banner_color=keep_banner_color)
        elif style == "banner":
            anc = DialogueAnchor(style="banner", actor="farmer", text=raw, expression=keep_expr, banner_color=keep_banner_color)
        elif style == "split_speak":
            lines = tuple(ln for ln in raw.splitlines()) or ("",)
            anc = DialogueAnchor(style="split_speak", actor=speaker, split_texts=lines, expression=keep_expr, banner_color=keep_banner_color)
        else:
            anc = DialogueAnchor(style="speak", actor=speaker, text=raw, expression=keep_expr, banner_color=keep_banner_color)
        self.dlg_speaker_combo.setEnabled(anc.style not in ("message", "banner"))
        self.dlg_split_hint.setVisible(anc.style == "split_speak")
        self.dlg_advanced.setVisible(anc.style == "banner")
        self.dlg_banner_row.setVisible(True)
        self.dlg_emotion_bar.setVisible(anc.style not in ("message", "banner") and anc.actor != "farmer")
        updated = replace(self._current_beat, anchor=anc)
        self._current_beat = updated
        self._loaded_dialogue_anchor = anc
        self._refresh_moment_summary_card(updated, anc)
        self.stepUpdated.emit(updated)

    def _load_walk_editor(self, walk: WalkAction, *, parent_step: Beat | None = None, show_back: bool = False) -> None:
        self._populate_actor_combo(self.walk_actor_combo, walk.actor)
        self.walk_speed_spin.setValue(walk.speed if walk.speed is not None else 0)
        fval = walk.final_facing if walk.final_facing in (0, 1, 2, 3) else -1
        self.walk_facing_btns[fval].setChecked(True)
        self.walk_blocking_check.setChecked(bool(walk.blocking))
        self.walk_blocking_check.setVisible(parent_step is not None)
        self.walk_loop_check.setChecked(bool(walk.loop))
        self.walk_keep_anim_check.setChecked(bool(walk.ignore_movement_anim))
        self._rebuild_walk_wp_list(walk.waypoints)
        if parent_step is not None:
            self.walk_parallel.setVisible(True)
            self.walk_parallel.set_cues(parent_step.cues, self._assets, self._actor_names)
        else:
            self.walk_parallel.setVisible(False)
        self._show_page("walk", "Walk path", show_back=show_back, icon_name="walk")

    def _rebuild_walk_wp_list(self, waypoints: tuple[Waypoint, ...]) -> None:
        self.walk_wp_list.clear()
        for idx, wp in enumerate(waypoints):
            pause = f" · pause {wp.pause_ms}ms" if wp.pause_ms else ""
            item = QListWidgetItem(f"{idx + 1}. Tile ({wp.x}, {wp.y}){pause}")
            item.setData(Qt.ItemDataRole.UserRole, wp)
            self.walk_wp_list.addItem(item)

    def _current_walk_obj(self) -> WalkAction | None:
        if self._current_beat is None:
            return None
        if self._current_cue_idx is not None and 0 <= self._current_cue_idx < len(self._current_beat.cues):
            c = self._current_beat.cues[self._current_cue_idx]
            return c if isinstance(c, WalkAction) else None
        return self._current_beat.anchor if isinstance(self._current_beat.anchor, WalkAction) else None

    def _commit_walk(self, new_walk: WalkAction) -> None:
        if self._current_beat is None:
            return
        if self._current_cue_idx is not None and 0 <= self._current_cue_idx < len(self._current_beat.cues):
            cues = list(self._current_beat.cues)
            cues[self._current_cue_idx] = replace(new_walk, blocking=False)
            self._current_beat = replace(self._current_beat, cues=tuple(cues))
            self.cueUpdated.emit(self._current_cue_idx, cues[self._current_cue_idx])
        else:
            self._current_beat = replace(self._current_beat, anchor=new_walk)
            self.stepUpdated.emit(self._current_beat)

    def _on_walk_changed(self, *_args) -> None:
        if self._loading:
            return
        cur = self._current_walk_obj()
        if cur is None:
            return
        facing_id = self.walk_facing_group.checkedId()
        speed_val = self.walk_speed_spin.value()
        new_walk = replace(
            cur,
            actor=str(self.walk_actor_combo.currentData() or "$npc"),
            speed=speed_val if speed_val > 0 else None,
            final_facing=facing_id if facing_id in (0, 1, 2, 3) else None,
            blocking=self.walk_blocking_check.isChecked() if self._current_cue_idx is None else False,
            loop=self.walk_loop_check.isChecked(),
            ignore_movement_anim=self.walk_keep_anim_check.isChecked(),
        )
        self._commit_walk(new_walk)

    def _add_walk_waypoint(self) -> None:
        cur = self._current_walk_obj()
        if cur is None:
            return
        last = cur.waypoints[-1] if cur.waypoints else Waypoint(x=10, y=10)
        wps = (*cur.waypoints, Waypoint(x=last.x + 2, y=last.y))
        new_walk = replace(cur, waypoints=wps)
        self._rebuild_walk_wp_list(wps)
        self._commit_walk(new_walk)

    def _remove_walk_waypoint(self) -> None:
        cur = self._current_walk_obj()
        row = self.walk_wp_list.currentRow()
        if cur is None or not (0 <= row < len(cur.waypoints)):
            return
        wps = tuple(w for i, w in enumerate(cur.waypoints) if i != row)
        new_walk = replace(cur, waypoints=wps)
        self._rebuild_walk_wp_list(wps)
        self._commit_walk(new_walk)

    def _load_cue_editor(self, cue: Cue, *, cue_idx: int, show_back: bool) -> None:
        if isinstance(cue, SpriteAction):
            self._populate_actor_combo(self.sprite_actor_combo, cue.actor)
            self._sync_sprite_picker_context(cue.actor)
            self.sprite_picker.load_sprite_action(cue)
            self._show_page("sprite", "Pose & animation", show_back=show_back, icon_name="pose")
        elif isinstance(cue, PropAction):
            self.prop_picker.set_assets(self._assets, project_root=self._project_root)
            self.prop_picker.set_actor(cue.actor or "$npc")
            if hasattr(self.prop_picker, "load_prop_action"):
                self.prop_picker.load_prop_action(cue)
            self._show_page("prop", "Props, effects & creatures", show_back=show_back, icon_name="prop")
        elif isinstance(cue, WalkAction):
            self._load_walk_editor(cue, parent_step=None, show_back=show_back)
        elif isinstance(cue, CameraAction):
            self._load_camera_editor(cue, show_back=show_back)
        elif isinstance(cue, MoodAudioAction):
            self._load_mood_audio_editor(cue, show_back=show_back)
        elif isinstance(cue, ActorFx):
            self._load_actor_fx_editor(cue, show_back=show_back)
        elif isinstance(cue, ActorMotion):
            self._load_motion_editor(cue, show_back=show_back)
        elif isinstance(cue, OutfitAction):
            self._load_outfit_editor(cue, show_back=show_back)
        elif isinstance(cue, TileAction):
            self._load_tile_editor(cue, show_back=show_back)
        elif isinstance(cue, StoryEffect):
            self._load_effect_editor(cue, show_back=show_back)
        elif isinstance(cue, RawCommand):
            self.raw_editor.load_raw_command(cue)
            self.raw_parallel.setVisible(False)
            self._show_page("raw", "Raw Stardew command", show_back=show_back, icon_name="code")
        else:
            self._show_page("empty", "Action", show_back=show_back)

    def _sync_sprite_picker_context(self, actor_id: str) -> None:
        self.sprite_picker.set_context(
            actor_id,
            assets=self._assets,
            sprite_image=self._sprites_pil.get(actor_id),
            sprite_path=self._sprite_paths.get(actor_id),
            project_root=self._project_root,
            game_root=self._game_root,
            farmer_gender=self._farmer_gender,
        )

    def _on_sprite_actor_changed(self) -> None:
        if self._loading:
            return
        actor = str(self.sprite_actor_combo.currentData() or "$npc")
        self._sync_sprite_picker_context(actor)
        self._on_sprite_picker_action(self.sprite_picker.current_sprite_action())

    def _on_sprite_picker_action(self, action: SpriteAction) -> None:
        if self._loading or self._current_beat is None or self._current_cue_idx is None:
            return
        old = self._current_beat.cues[self._current_cue_idx] if self._current_cue_idx < len(self._current_beat.cues) else None
        keep_id = old.id if old is not None else action.id
        updated = replace(action, id=keep_id)
        self.cueUpdated.emit(self._current_cue_idx, updated)

    def _on_sprite_picker_live_changed(self, action: SpriteAction) -> None:
        if not self._loading:
            self._on_sprite_picker_action(action)

    def _apply_stop_animation(self) -> None:
        if self._current_beat is None or self._current_cue_idx is None:
            return
        actor = str(self.sprite_actor_combo.currentData() or "$npc")
        old = self._current_beat.cues[self._current_cue_idx]
        self.cueUpdated.emit(self._current_cue_idx, SpriteAction(id=old.id, mode="stop", actor=actor))

    def _on_sprite_motion_requested(self, motion: ActorMotion) -> None:
        if self._current_beat is None:
            return
        updated = replace(self._current_beat, cues=(*self._current_beat.cues, motion))
        self._current_beat = updated
        self.stepUpdated.emit(updated)

    def _on_prop_picker_action(self, action: Any) -> None:
        if self._loading or self._current_beat is None:
            return
        if isinstance(action, Beat) or not isinstance(action, _VALID_CUE_TYPES):
            return
        if self._current_cue_idx is not None and 0 <= self._current_cue_idx < len(self._current_beat.cues):
            old = self._current_beat.cues[self._current_cue_idx]
            updated = replace(action, id=old.id)
            self.cueUpdated.emit(self._current_cue_idx, updated)
        else:
            updated = replace(self._current_beat, cues=(*self._current_beat.cues, action))
            self._current_beat = updated
            self.stepUpdated.emit(updated)

    def _load_camera_editor(self, cam: CameraAction, *, show_back: bool) -> None:
        idx = self.cam_mode_combo.findData(cam.mode)
        self.cam_mode_combo.setCurrentIndex(idx if idx >= 0 else 0)
        is_pan = cam.mode in ("pan_to_tile", "pan_to_actor")
        with QSignalBlocker(self.cam_snap_btn), QSignalBlocker(self.cam_pan_btn):
            self.cam_pan_btn.setChecked(is_pan)
            self.cam_snap_btn.setChecked(not is_pan)
        self._populate_actor_combo(self.cam_actor_combo, cam.actor or "$npc")
        self.cam_actor_combo.setEnabled(cam.mode in ("snap_actor", "pan_to_actor"))
        self.cam_x_spin.setValue(float(cam.x))
        self.cam_y_spin.setValue(float(cam.y))
        self.cam_dur_spin.setValue(max(1, int(cam.duration_ms)))
        has_vel = cam.pan_velocity is not None
        self.cam_use_vel_check.setChecked(has_vel)
        self.cam_vx_spin.setEnabled(has_vel)
        self.cam_vy_spin.setEnabled(has_vel)
        if cam.pan_velocity is not None:
            self.cam_vx_spin.setValue(int(cam.pan_velocity[0]))
            self.cam_vy_spin.setValue(int(cam.pan_velocity[1]))
        else:
            self.cam_vx_spin.setValue(0)
            self.cam_vy_spin.setValue(0)
        self.cam_clamp_check.setChecked(bool(cam.clamp))
        self.cam_wait_check.setChecked(bool(cam.wait_until_done))
        self._show_page("camera", "Camera", show_back=show_back, icon_name="camera")

    def _on_camera_changed(self, *_args) -> None:
        if self._loading or self._current_beat is None or self._current_cue_idx is None:
            return
        old = self._current_beat.cues[self._current_cue_idx]
        if not isinstance(old, CameraAction):
            return
        mode = self.cam_mode_combo.currentData() or "snap_actor"
        is_pan = mode in ("pan_to_tile", "pan_to_actor")
        with QSignalBlocker(self.cam_snap_btn), QSignalBlocker(self.cam_pan_btn):
            self.cam_pan_btn.setChecked(is_pan)
            self.cam_snap_btn.setChecked(not is_pan)
        uses_actor = mode in ("snap_actor", "pan_to_actor")
        self.cam_actor_combo.setEnabled(uses_actor)
        use_vel = self.cam_use_vel_check.isChecked()
        self.cam_vx_spin.setEnabled(use_vel)
        self.cam_vy_spin.setEnabled(use_vel)
        updated = replace(
            old,
            mode=mode,
            actor=str(self.cam_actor_combo.currentData() or "$npc") if uses_actor else None,
            x=self.cam_x_spin.value(),
            y=self.cam_y_spin.value(),
            duration_ms=self.cam_dur_spin.value(),
            pan_velocity=(self.cam_vx_spin.value(), self.cam_vy_spin.value()) if use_vel else None,
            clamp=self.cam_clamp_check.isChecked(),
            wait_until_done=self.cam_wait_check.isChecked(),
        )
        self.cueUpdated.emit(self._current_cue_idx, updated)

    def _load_mood_audio_editor(self, ma: MoodAudioAction, *, show_back: bool) -> None:
        idx = self.ma_mode_combo.findData(ma.mode)
        self.ma_mode_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.ma_track_edit.setText(ma.track_or_cue)
        l_idx = self.ma_lighting_combo.findData(ma.lighting_mode)
        self.ma_lighting_combo.setCurrentIndex(l_idx if l_idx >= 0 else 0)
        self.ma_darkness_spin.setValue(float(ma.darkness))
        self._glow_hex = ma.tint_hex or "#FFFFFF"
        self.ma_color_btn.setText(self._glow_hex)
        self.ma_hold_check.setChecked(bool(ma.hold))
        has_rgb = ma.ambient_rgb is not None
        self.ma_use_rgb_check.setChecked(has_rgb)
        for sp in (self.ma_r_spin, self.ma_g_spin, self.ma_b_spin):
            sp.setEnabled(has_rgb)
        if ma.ambient_rgb is not None:
            self.ma_r_spin.setValue(int(ma.ambient_rgb[0]))
            self.ma_g_spin.setValue(int(ma.ambient_rgb[1]))
            self.ma_b_spin.setValue(int(ma.ambient_rgb[2]))
        else:
            self.ma_r_spin.setValue(0)
            self.ma_g_spin.setValue(0)
            self.ma_b_spin.setValue(0)
        self.ma_speed_spin.setValue(max(0.001, float(ma.speed)))
        self.ma_pulse_edit.setText(", ".join(ma.pulse_colors) if ma.pulse_colors else "")
        self.ma_pulse_ms.setValue(max(16, int(ma.pulse_interval_ms)))
        self._show_page("mood_audio", "Music, sound & mood", show_back=show_back, icon_name="music")

    def _pick_ma_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._glow_hex), self, "Choose Mood Color")
        if chosen.isValid():
            self._glow_hex = chosen.name()
            self.ma_color_btn.setText(self._glow_hex)
            with QSignalBlocker(self.ma_use_rgb_check):
                self.ma_use_rgb_check.setChecked(False)
            self._on_mood_audio_changed()

    def _on_mood_audio_changed(self, *_args) -> None:
        if self._loading or self._current_beat is None or self._current_cue_idx is None:
            return
        old = self._current_beat.cues[self._current_cue_idx]
        if not isinstance(old, MoodAudioAction):
            return
        mode = self.ma_mode_combo.currentData() or "play_sound"
        use_rgb = self.ma_use_rgb_check.isChecked()
        for sp in (self.ma_r_spin, self.ma_g_spin, self.ma_b_spin):
            sp.setEnabled(use_rgb)
        pulse_colors = (
            tuple(c.strip() for c in self.ma_pulse_edit.text().split(",") if c.strip().startswith("#"))
            if mode == "color_pulse"
            else ()
        )
        ambient_rgb = (
            (self.ma_r_spin.value(), self.ma_g_spin.value(), self.ma_b_spin.value())
            if (mode == "ambient" and use_rgb)
            else None
        )
        lighting_mode = cast(LightingMode, self.ma_lighting_combo.currentData() or "custom")
        updated = replace(
            old,
            mode=mode,
            lighting_mode=lighting_mode,
            track_or_cue=self.ma_track_edit.text().strip(),
            tint_hex=self._glow_hex,
            darkness=self.ma_darkness_spin.value(),
            hold=self.ma_hold_check.isChecked(),
            speed=self.ma_speed_spin.value(),
            pulse_colors=pulse_colors,
            pulse_interval_ms=self.ma_pulse_ms.value(),
            ambient_rgb=ambient_rgb,
        )
        self.cueUpdated.emit(self._current_cue_idx, updated)

    def _load_actor_fx_editor(self, fx: ActorFx, *, show_back: bool) -> None:
        idx = self.afx_effect_combo.findData(fx.effect)
        self.afx_effect_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._populate_actor_combo(self.afx_actor_combo, fx.actor)
        e_idx = self.afx_emote_combo.findData(fx.emote_id)
        self.afx_emote_combo.setCurrentIndex(e_idx if e_idx >= 0 else 0)
        self.afx_no_sound_check.setChecked(bool(fx.no_sound))
        self.afx_text_edit.setText(fx.text)
        self.afx_item_edit.setText(fx.item_id)
        self.afx_dur_spin.setValue(max(10, int(fx.duration_ms)))
        self.afx_velocity_spin.setValue(float(fx.velocity))
        self.afx_eye_state_spin.setValue(int(fx.eye_state))
        self.afx_blink_spin.setValue(int(fx.blink_timer_ms))
        self.afx_farmer_note.setVisible(fx.effect in FARMER_ONLY_EFFECTS)
        self._show_page("actor_fx", "Character reaction & effects", show_back=show_back, icon_name="sparkle")

    def _on_actor_fx_changed(self, *_args) -> None:
        if self._loading or self._current_beat is None or self._current_cue_idx is None:
            return
        old = self._current_beat.cues[self._current_cue_idx]
        if not isinstance(old, ActorFx):
            return
        eff = self.afx_effect_combo.currentData() or "emote"
        is_farmer_only = eff in FARMER_ONLY_EFFECTS
        self.afx_farmer_note.setVisible(is_farmer_only)
        actor = "farmer" if is_farmer_only else str(self.afx_actor_combo.currentData() or "$npc")
        emote_data = self.afx_emote_combo.currentData()
        updated = replace(
            old,
            effect=eff,
            actor=actor,
            emote_id=int(emote_data) if emote_data is not None else 20,
            no_sound=self.afx_no_sound_check.isChecked(),
            velocity=self.afx_velocity_spin.value(),
            eye_state=self.afx_eye_state_spin.value(),
            blink_timer_ms=self.afx_blink_spin.value(),
            text=self.afx_text_edit.text(),
            item_id=self.afx_item_edit.text().strip(),
            duration_ms=self.afx_dur_spin.value(),
        )
        self.cueUpdated.emit(self._current_cue_idx, updated)

    def _load_motion_editor(self, mot: ActorMotion, *, show_back: bool) -> None:
        idx = self.mot_mode_combo.findData(mot.mode)
        self.mot_mode_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._populate_actor_combo(self.mot_actor_combo, mot.actor)
        f_idx = self.mot_facing_combo.findData(2 if mot.facing is None else mot.facing)
        self.mot_facing_combo.setCurrentIndex(f_idx if f_idx >= 0 else 2)
        self.mot_facing_combo.setEnabled(mot.mode == "face")
        if mot.mode in ("position_offset", "draw_offset"):
            self.mot_x_spin.setValue(mot.dx_px)
            self.mot_y_spin.setValue(mot.dy_px)
        else:
            self.mot_x_spin.setValue(mot.x)
            self.mot_y_spin.setValue(mot.y)
        self.mot_steps_spin.setValue(max(1, mot.smooth_steps))
        self.mot_step_ms_spin.setValue(max(16, mot.step_ms))
        self.mot_speed_spin.setValue(max(1, mot.speed))
        self.mot_offstage_check.setChecked(bool(mot.offstage))
        self.mot_wait_next_check.setChecked(bool(mot.wait_next_tile))
        self._show_page("motion", "Character motion", show_back=show_back, icon_name="walk")

    def _on_motion_changed(self, *_args) -> None:
        if self._loading or self._current_beat is None or self._current_cue_idx is None:
            return
        old = self._current_beat.cues[self._current_cue_idx]
        if not isinstance(old, ActorMotion):
            return
        mode = self.mot_mode_combo.currentData() or "face"
        self.mot_facing_combo.setEnabled(mode == "face")
        is_off = mode in ("position_offset", "draw_offset")
        facing_data = self.mot_facing_combo.currentData()
        facing = (
            (int(facing_data) if facing_data is not None else 2)
            if mode == "face"
            else (None if old.mode == "face" else old.facing)
        )
        updated = replace(
            old,
            mode=mode,
            actor=str(self.mot_actor_combo.currentData() or "$npc"),
            facing=facing,
            x=old.x if is_off else self.mot_x_spin.value(),
            y=old.y if is_off else self.mot_y_spin.value(),
            dx_px=self.mot_x_spin.value() if is_off else old.dx_px,
            dy_px=self.mot_y_spin.value() if is_off else old.dy_px,
            smooth_steps=self.mot_steps_spin.value(),
            step_ms=self.mot_step_ms_spin.value(),
            speed=self.mot_speed_spin.value(),
            offstage=self.mot_offstage_check.isChecked(),
            wait_next_tile=self.mot_wait_next_check.isChecked(),
        )
        self.cueUpdated.emit(self._current_cue_idx, updated)

    def _load_outfit_editor(self, out: OutfitAction, *, show_back: bool) -> None:
        self._populate_actor_combo(self.out_actor_combo, out.actor)
        with QSignalBlocker(self.out_choice_combo):
            self.out_choice_combo.clear()
            self.out_choice_combo.addItem("Restore Default Outfit", None)
            for item in self._assets.outfits:
                self.out_choice_combo.addItem(item.name or item.suffix, item.id)
            idx = self.out_choice_combo.findData(out.outfit_id)
            self.out_choice_combo.setCurrentIndex(idx if idx >= 0 else 0)
        with QSignalBlocker(self.out_raw_suffix_edit):
            self.out_raw_suffix_edit.setText(out.raw_suffix)
        self.out_sprite_check.setChecked(bool(out.apply_sprite))
        self.out_portrait_check.setChecked(bool(out.apply_portrait))
        self._show_page("outfit", "Event outfit", show_back=show_back, icon_name="palette")

    def _on_outfit_changed(self, *_args) -> None:
        if self._loading or self._current_beat is None or self._current_cue_idx is None:
            return
        old = self._current_beat.cues[self._current_cue_idx]
        if not isinstance(old, OutfitAction):
            return
        updated = replace(
            old,
            actor=str(self.out_actor_combo.currentData() or "$npc"),
            outfit_id=self.out_choice_combo.currentData(),
            raw_suffix=self.out_raw_suffix_edit.text().strip(),
            apply_sprite=self.out_sprite_check.isChecked(),
            apply_portrait=self.out_portrait_check.isChecked(),
        )
        self.cueUpdated.emit(self._current_cue_idx, updated)

    def _load_tile_editor(self, tile: TileAction, *, show_back: bool) -> None:
        self.tile_mode_combo.setCurrentIndex(max(0, self.tile_mode_combo.findData(tile.mode)))
        self.tile_layer_combo.setCurrentIndex(max(0, self.tile_layer_combo.findData(tile.layer)))
        self.tile_x_spin.setValue(max(0, tile.x))
        self.tile_y_spin.setValue(max(0, tile.y))
        self.tile_w_spin.setValue(max(1, tile.width))
        self.tile_h_spin.setValue(max(1, tile.height))
        self.tile_idx_spin.setValue(max(0, tile.tile_index))
        self._show_page("tile", "Map tile action", show_back=show_back, icon_name="scene")

    def _on_tile_changed(self, *_args) -> None:
        if self._loading or self._current_beat is None or self._current_cue_idx is None:
            return
        old = self._current_beat.cues[self._current_cue_idx]
        if not isinstance(old, TileAction):
            return
        updated = replace(
            old,
            mode=self.tile_mode_combo.currentData() or "do_action",
            layer=self.tile_layer_combo.currentData() or "Buildings",
            x=self.tile_x_spin.value(),
            y=self.tile_y_spin.value(),
            width=self.tile_w_spin.value(),
            height=self.tile_h_spin.value(),
            tile_index=self.tile_idx_spin.value(),
        )
        self.cueUpdated.emit(self._current_cue_idx, updated)

    def _load_effect_editor(self, eff: StoryEffect, *, show_back: bool) -> None:
        self.eff_mode_combo.setCurrentIndex(max(0, self.eff_mode_combo.findData(eff.mode)))
        self._populate_actor_combo(self.eff_actor_combo, eff.actor)
        self.eff_target_edit.setText(eff.target_id)
        self.eff_amount_spin.setValue(eff.amount)
        self.eff_days_spin.setValue(max(0, eff.days))
        self._show_page("effect", "Story reward or flag", show_back=show_back, icon_name="gift")

    def _on_effect_changed(self, *_args) -> None:
        if self._loading or self._current_beat is None or self._current_cue_idx is None:
            return
        old = self._current_beat.cues[self._current_cue_idx]
        if not isinstance(old, StoryEffect):
            return
        updated = replace(
            old,
            mode=self.eff_mode_combo.currentData() or "friendship",
            actor=str(self.eff_actor_combo.currentData() or "$npc"),
            target_id=self.eff_target_edit.text().strip(),
            amount=self.eff_amount_spin.value(),
            days=self.eff_days_spin.value(),
        )
        self.cueUpdated.emit(self._current_cue_idx, updated)

    def _load_pause_step(self, step: Beat, anc: PauseAnchor) -> None:
        self.pause_ms_spin.setValue(max(1, anc.duration_ms))
        self.pause_precise_check.setChecked(bool(anc.precise))
        self.pause_parallel.set_cues(step.cues, self._assets, self._actor_names)
        self._show_page("pause", "Pause step", icon_name="clock")

    def _on_pause_changed(self, *_args) -> None:
        if self._loading or self._current_beat is None:
            return
        updated = replace(
            self._current_beat,
            anchor=PauseAnchor(duration_ms=self.pause_ms_spin.value(), precise=self.pause_precise_check.isChecked()),
        )
        self._current_beat = updated
        self.stepUpdated.emit(updated)

    def _load_wait_motion_step(self, step: Beat, anc: WaitMotionAnchor) -> None:
        self.wm_mode_combo.setCurrentIndex(max(0, self.wm_mode_combo.findData(anc.mode)))
        self._populate_actor_combo(self.wm_actor_combo, anc.actor or "$npc")
        is_actor = anc.mode == "actor"
        has_tile = anc.target_tile is not None
        self.wm_actor_combo.setEnabled(is_actor)
        self.wm_use_tile_check.setEnabled(is_actor)
        self.wm_use_tile_check.setChecked(has_tile)
        self.wm_x_spin.setEnabled(is_actor and has_tile)
        self.wm_y_spin.setEnabled(is_actor and has_tile)
        if anc.target_tile is not None:
            self.wm_x_spin.setValue(int(anc.target_tile[0]))
            self.wm_y_spin.setValue(int(anc.target_tile[1]))
        else:
            self.wm_x_spin.setValue(0)
            self.wm_y_spin.setValue(0)
        self.wm_parallel.set_cues(step.cues, self._assets, self._actor_names)
        self._show_page("wait_motion", "Wait for walkers", icon_name="clock")

    def _on_wait_motion_changed(self, *_args) -> None:
        if self._loading or self._current_beat is None:
            return
        mode = self.wm_mode_combo.currentData() or "all"
        is_actor = mode == "actor"
        self.wm_actor_combo.setEnabled(is_actor)
        self.wm_use_tile_check.setEnabled(is_actor)
        use_tile = is_actor and self.wm_use_tile_check.isChecked()
        self.wm_x_spin.setEnabled(use_tile)
        self.wm_y_spin.setEnabled(use_tile)
        updated = replace(
            self._current_beat,
            anchor=WaitMotionAnchor(
                mode=mode,
                actor=str(self.wm_actor_combo.currentData() or "$npc") if is_actor else None,
                target_tile=(self.wm_x_spin.value(), self.wm_y_spin.value()) if use_tile else None,
            ),
        )
        self._current_beat = updated
        self.stepUpdated.emit(updated)

    def _load_fade_step(self, step: Beat, anc: FadeAnchor) -> None:
        self.fade_dir_combo.setCurrentIndex(max(0, self.fade_dir_combo.findData(anc.direction)))
        self.fade_speed_spin.setValue(max(0.001, float(anc.speed)))
        self.fade_unfade_check.setChecked(bool(anc.use_fade_unfade))
        self.fade_global_check.setChecked(bool(anc.use_global_fade))
        self.fade_parallel.set_cues(step.cues, self._assets, self._actor_names)
        self._show_page("fade", "Fade curtain", icon_name="lighting")

    def _on_fade_changed(self, *_args) -> None:
        if self._loading or self._current_beat is None:
            return
        updated = replace(
            self._current_beat,
            anchor=FadeAnchor(
                direction=self.fade_dir_combo.currentData() or "to_black",
                speed=self.fade_speed_spin.value(),
                use_fade_unfade=self.fade_unfade_check.isChecked(),
                use_global_fade=self.fade_global_check.isChecked(),
            ),
        )
        self._current_beat = updated
        self.stepUpdated.emit(updated)

    def _on_raw_applied(self, cmd: RawCommand) -> None:
        if self._current_beat is None:
            return
        if self._current_cue_idx is not None and 0 <= self._current_cue_idx < len(self._current_beat.cues):
            old = self._current_beat.cues[self._current_cue_idx]
            keep_cs = old.csharp_oneoff if isinstance(old, RawCommand) else False
            self.cueUpdated.emit(self._current_cue_idx, replace(cmd, id=old.id, blocking=False, csharp_oneoff=keep_cs))
        else:
            old_anc = self._current_beat.anchor
            keep_cs = old_anc.csharp_oneoff if isinstance(old_anc, RawCommand) else False
            updated = replace(self._current_beat, anchor=replace(cmd, blocking=True, csharp_oneoff=keep_cs))
            self._current_beat = updated
            self.stepUpdated.emit(updated)

    def _load_choice_step(self, step: Beat, choice: ChoiceAnchor) -> None:
        self.choice_mode_combo.setCurrentIndex(max(0, self.choice_mode_combo.findData(choice.mode)))
        self.choice_prompt_edit.setText(choice.prompt)
        self.choice_cond_flag_edit.setText(choice.condition_flag_or_answer)

        self.choice_prompt_edit.setVisible(choice.mode != "conditional_branch")
        self.choice_cond_frame.setVisible(choice.mode == "conditional_branch")
        self.choice_quick_box.setVisible(choice.mode == "quick_reply")
        self.choice_branch_box.setVisible(choice.mode in ("branch", "conditional_branch"))
        self.choice_split_box.setVisible(choice.mode == "set_split")

        if choice.mode == "quick_reply":
            self._populate_quick_options(choice)
        elif choice.mode in ("branch", "conditional_branch"):
            self._rebuild_branch_lanes(choice)
        elif choice.mode == "set_split":
            self.split_options_edit.setPlainText("\n".join(choice.split_options))

        self.choice_parallel.set_cues(step.cues, self._assets, self._actor_names)
        self._show_page("choice", "Choice step", icon_name="choice")

    def _populate_quick_options(self, choice: ChoiceAnchor) -> None:
        with QSignalBlocker(self.quick_opt_list):
            self.quick_opt_list.clear()
            for idx, opt in enumerate(choice.quick_options):
                self.quick_opt_list.addItem(f"{chr(65 + idx)}: {opt.label or '(Option)'}")
            if choice.quick_options:
                sel = min(self._active_quick_opt_idx, len(choice.quick_options) - 1)
                self._active_quick_opt_idx = max(0, sel)
                self.quick_opt_list.setCurrentRow(self._active_quick_opt_idx)
        if choice.quick_options:
            self._load_quick_opt_fields(choice.quick_options[self._active_quick_opt_idx])
        self.add_quick_opt_btn.setEnabled(len(choice.quick_options) < MAX_QUICK_REPLY_OPTIONS)

    def _describe_quick_sub_beat(self, idx: int, beat: Beat) -> str:
        anc = beat.anchor
        extra = f" (+{len(beat.cues)} action)" if beat.cues else ""
        if isinstance(anc, DialogueAnchor):
            who = self._actor_names.get(anc.actor, anc.actor)
            snippet = (anc.text or "(empty)")[:24]
            return f"{idx + 1}. {who}: {snippet}{extra}"
        if isinstance(anc, PauseAnchor):
            return f"{idx + 1}. Pause {anc.duration_ms}ms{extra}"
        if anc is not None:
            return f"{idx + 1}. {anc.kind.replace('_', ' ').title()}{extra}"
        if beat.cues:
            return f"{idx + 1}. {summarize_cue(beat.cues[0], self._assets, self._actor_names)}"
        return f"{idx + 1}. Empty step"

    def _load_quick_opt_fields(self, opt: QuickReplyOption) -> None:
        first_dlg_idx = next(
            (i for i, b in enumerate(opt.beats) if isinstance(b.anchor, DialogueAnchor)),
            0,
        )
        if not (0 <= self._active_quick_sub_idx < len(opt.beats)):
            self._active_quick_sub_idx = first_dlg_idx

        with QSignalBlocker(self.quick_sub_list):
            self.quick_sub_list.clear()
            for idx, b in enumerate(opt.beats):
                self.quick_sub_list.addItem(self._describe_quick_sub_beat(idx, b))
            if opt.beats:
                self.quick_sub_list.setCurrentRow(self._active_quick_sub_idx)
        self.quick_sub_label.setText(f"Reply Steps ({len(opt.beats)})")
        self.quick_sub_row.setVisible(len(opt.beats) > 1 or any(
            not isinstance(c, StoryEffect) or c.mode != "friendship"
            for b in opt.beats for c in b.cues
        ))

        active_beat = opt.beats[self._active_quick_sub_idx] if opt.beats else None
        active_dlg = active_beat.anchor if (active_beat is not None and isinstance(active_beat.anchor, DialogueAnchor)) else None
        speaker = active_dlg.actor if active_dlg is not None else "$npc"
        reply_txt = active_dlg.text if active_dlg is not None else ""
        pts = sum(
            c.amount
            for b in opt.beats
            for c in b.cues
            if isinstance(c, StoryEffect) and c.mode == "friendship"
        )
        with (
            QSignalBlocker(self.quick_opt_label_edit),
            QSignalBlocker(self.quick_opt_speaker_combo),
            QSignalBlocker(self.quick_opt_reply_edit),
            QSignalBlocker(self.quick_opt_pts_spin),
        ):
            self.quick_opt_label_edit.setText(opt.label)
            self._populate_actor_combo(self.quick_opt_speaker_combo, speaker, include_narrator=False)
            self.quick_opt_reply_edit.setPlainText(reply_txt)
            self.quick_opt_pts_spin.setValue(pts)
            can_edit_dlg = active_beat is None or isinstance(active_beat.anchor, (DialogueAnchor, type(None)))
            self.quick_opt_speaker_combo.setEnabled(can_edit_dlg)
            self.quick_opt_reply_edit.setEnabled(can_edit_dlg)

    def _on_quick_opt_selected(self, row: int) -> None:
        if self._loading or self._current_beat is None or not isinstance(self._current_beat.anchor, ChoiceAnchor):
            return
        opts = self._current_beat.anchor.quick_options
        if 0 <= row < len(opts):
            self._active_quick_opt_idx = row
            self._active_quick_sub_idx = next(
                (i for i, b in enumerate(opts[row].beats) if isinstance(b.anchor, DialogueAnchor)),
                0,
            )
            self._load_quick_opt_fields(opts[row])

    def _on_quick_sub_selected(self, row: int) -> None:
        if self._loading or self._current_beat is None or not isinstance(self._current_beat.anchor, ChoiceAnchor):
            return
        opts = self._current_beat.anchor.quick_options
        if 0 <= self._active_quick_opt_idx < len(opts):
            opt = opts[self._active_quick_opt_idx]
            if 0 <= row < len(opt.beats):
                self._active_quick_sub_idx = row
                self._load_quick_opt_fields(opt)

    def _add_quick_sub_step(self) -> None:
        if self._current_beat is None or not isinstance(self._current_beat.anchor, ChoiceAnchor):
            return
        choice = self._current_beat.anchor
        opts = list(choice.quick_options)
        if not (0 <= self._active_quick_opt_idx < len(opts)):
            return
        old = opts[self._active_quick_opt_idx]
        new_sub = Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(style="speak", actor="$npc", text=""))
        opts[self._active_quick_opt_idx] = replace(old, beats=(*old.beats, new_sub))
        self._active_quick_sub_idx = len(old.beats)
        updated = replace(self._current_beat, anchor=replace(choice, quick_options=tuple(opts)))
        self._current_beat = updated
        self._load_quick_opt_fields(opts[self._active_quick_opt_idx])
        self.stepUpdated.emit(updated)

    def _remove_quick_sub_step(self) -> None:
        if self._current_beat is None or not isinstance(self._current_beat.anchor, ChoiceAnchor):
            return
        choice = self._current_beat.anchor
        opts = list(choice.quick_options)
        if not (0 <= self._active_quick_opt_idx < len(opts)):
            return
        old = opts[self._active_quick_opt_idx]
        if len(old.beats) <= 1 or not (0 <= self._active_quick_sub_idx < len(old.beats)):
            return
        beats = tuple(b for i, b in enumerate(old.beats) if i != self._active_quick_sub_idx)
        opts[self._active_quick_opt_idx] = replace(old, beats=beats)
        self._active_quick_sub_idx = max(0, self._active_quick_sub_idx - 1)
        updated = replace(self._current_beat, anchor=replace(choice, quick_options=tuple(opts)))
        self._current_beat = updated
        self._load_quick_opt_fields(opts[self._active_quick_opt_idx])
        self.stepUpdated.emit(updated)

    def _on_quick_opt_edited(self, *_args) -> None:
        if self._loading or self._current_beat is None or not isinstance(self._current_beat.anchor, ChoiceAnchor):
            return
        choice = self._current_beat.anchor
        opts = list(choice.quick_options)
        if not (0 <= self._active_quick_opt_idx < len(opts)):
            return
        old = opts[self._active_quick_opt_idx]
        lbl = self.quick_opt_label_edit.text()
        speaker = str(self.quick_opt_speaker_combo.currentData() or "$npc")
        reply = self.quick_opt_reply_edit.toPlainText()
        pts = self.quick_opt_pts_spin.value()

        sub_beats = list(old.beats)
        if not sub_beats:
            cues = (StoryEffect(id=str(uuid.uuid4()), mode="friendship", actor="$npc", amount=pts),) if pts != 0 else ()
            if reply.strip() or cues:
                sub_beats.append(
                    Beat(
                        id=str(uuid.uuid4()),
                        cues=cues,
                        anchor=DialogueAnchor(style="speak", actor=speaker, text=reply) if reply.strip() else None,
                    )
                )
        else:
            target_idx = max(0, min(self._active_quick_sub_idx, len(sub_beats) - 1))
            tb = sub_beats[target_idx]
            if isinstance(tb.anchor, DialogueAnchor):
                new_anc: Any = replace(tb.anchor, actor=speaker, text=reply)
                sub_beats[target_idx] = replace(tb, anchor=new_anc)
            elif tb.anchor is None and reply.strip():
                sub_beats[target_idx] = replace(
                    tb,
                    anchor=DialogueAnchor(style="speak", actor=speaker, text=reply),
                )

            existing_pts = sum(
                c.amount
                for b in sub_beats
                for c in b.cues
                if isinstance(c, StoryEffect) and c.mode == "friendship"
            )
            if pts != existing_pts:
                fr_loc: tuple[int, int] | None = None
                for bi, b in enumerate(sub_beats):
                    for ci, c in enumerate(b.cues):
                        if isinstance(c, StoryEffect) and c.mode == "friendship":
                            fr_loc = (bi, ci)
                            break
                    if fr_loc is not None:
                        break
                if fr_loc is not None:
                    bi, ci = fr_loc
                    other_pts = sum(
                        c.amount
                        for bi2, b in enumerate(sub_beats)
                        for ci2, c in enumerate(b.cues)
                        if isinstance(c, StoryEffect) and c.mode == "friendship" and (bi2, ci2) != fr_loc
                    )
                    delta_target = pts - other_pts
                    cues_list = list(sub_beats[bi].cues)
                    if delta_target == 0:
                        cues_list.pop(ci)
                    else:
                        fr_cue = cues_list[ci]
                        assert isinstance(fr_cue, StoryEffect)
                        cues_list[ci] = replace(fr_cue, amount=delta_target)
                    sub_beats[bi] = replace(sub_beats[bi], cues=tuple(cues_list))
                elif pts != 0:
                    b0 = sub_beats[target_idx]
                    sub_beats[target_idx] = replace(
                        b0,
                        cues=(*b0.cues, StoryEffect(id=str(uuid.uuid4()), mode="friendship", actor="$npc", amount=pts)),
                    )

        opts[self._active_quick_opt_idx] = QuickReplyOption(id=old.id, label=lbl, beats=tuple(sub_beats))
        with QSignalBlocker(self.quick_opt_list):
            item = self.quick_opt_list.item(self._active_quick_opt_idx)
            if item is not None:
                item.setText(f"{chr(65 + self._active_quick_opt_idx)}: {lbl or '(Option)'}")
        with QSignalBlocker(self.quick_sub_list):
            if 0 <= self._active_quick_sub_idx < len(sub_beats):
                sub_item = self.quick_sub_list.item(self._active_quick_sub_idx)
                if sub_item is not None:
                    sub_item.setText(self._describe_quick_sub_beat(self._active_quick_sub_idx, sub_beats[self._active_quick_sub_idx]))
        updated = replace(self._current_beat, anchor=replace(choice, quick_options=tuple(opts)))
        self._current_beat = updated
        self.stepUpdated.emit(updated)

    def _add_quick_option(self) -> None:
        if self._current_beat is None or not isinstance(self._current_beat.anchor, ChoiceAnchor):
            return
        choice = self._current_beat.anchor
        if len(choice.quick_options) >= MAX_QUICK_REPLY_OPTIONS:
            return
        idx = len(choice.quick_options) + 1
        new_opt = QuickReplyOption(
            id=str(uuid.uuid4()),
            label=f"Option {idx}",
            beats=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(style="speak", actor="$npc", text="Thank you!$h")),),
        )
        new_choice = replace(choice, quick_options=(*choice.quick_options, new_opt))
        self._active_quick_opt_idx = len(new_choice.quick_options) - 1
        self._current_beat = replace(self._current_beat, anchor=new_choice)
        self._populate_quick_options(new_choice)
        self.stepUpdated.emit(self._current_beat)

    def _remove_quick_option(self) -> None:
        if self._current_beat is None or not isinstance(self._current_beat.anchor, ChoiceAnchor):
            return
        choice = self._current_beat.anchor
        if len(choice.quick_options) <= 1:
            return
        opts = tuple(o for i, o in enumerate(choice.quick_options) if i != self._active_quick_opt_idx)
        self._active_quick_opt_idx = max(0, self._active_quick_opt_idx - 1)
        new_choice = replace(choice, quick_options=opts)
        self._current_beat = replace(self._current_beat, anchor=new_choice)
        self._populate_quick_options(new_choice)
        self.stepUpdated.emit(self._current_beat)

    def _rebuild_branch_lanes(self, choice: ChoiceAnchor) -> None:
        _clear_layout(self.branch_lanes_layout)
        if self._event is None:
            return

        if choice.mode == "conditional_branch":
            self.add_branch_opt_btn.setVisible(False)
            pairs = [("If Flag Set", choice.if_true_branch_id)]
            if choice.if_false_branch_id:
                pairs.append(("Otherwise", choice.if_false_branch_id))
            for lbl, bid in pairs:
                self._add_lane_card(lbl, bid, editable_label=False, opt_idx=-1)
            return

        self.add_branch_opt_btn.setVisible(True)
        self.add_branch_opt_btn.setEnabled(len(choice.branch_options) < 4)
        for idx, opt in enumerate(choice.branch_options):
            self._add_lane_card(opt.label, opt.branch_id, editable_label=True, opt_idx=idx)

    def _add_lane_card(self, label_text: str, branch_id: str, *, editable_label: bool, opt_idx: int) -> None:
        br = self._event.branches.get(branch_id) if self._event else None
        card = QFrame()
        card.setStyleSheet(
            f"QFrame {{ background: {COLORS['paper']}; border: 1px solid {COLORS['rule']}; border-radius: 5px; }}"
        )
        cl = QVBoxLayout(card)
        cl.setContentsMargins(7, 6, 7, 6)
        cl.setSpacing(4)

        if editable_label:
            ed = QLineEdit(label_text)
            ed.setAccessibleName(f"Branch {opt_idx + 1} option label")
            ed.textEdited.connect(lambda txt, i=opt_idx: self._rename_branch_opt(i, txt))
            cl.addWidget(ed)
        else:
            cl.addWidget(label(label_text, "fieldLabel"))

        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)
        open_btn = button("Open Branch →", lambda b=branch_id, l=label_text: self.enterBranchRequested.emit(b, l or b), "quiet")
        btn_row.addWidget(open_btn)
        if br is not None:
            rew_btn = button("Ending & Rewards…", lambda b=branch_id: self.editBranchAftermathRequested.emit(b), "quiet")
            btn_row.addWidget(rew_btn)
        btn_row.addStretch()
        cl.addLayout(btn_row)

        if br is not None:
            rejoin_cb = QCheckBox("Rejoin main scene after this branch")
            rejoin_cb.setChecked(bool(br.rejoin))
            rejoin_cb.toggled.connect(
                lambda checked, b=branch_id: self._update_branch_rejoin(b, checked)
            )
            cl.addWidget(rejoin_cb)

            eb = br.end_behavior
            end_combo = _compact_combo(QComboBox(), 8)
            end_combo.setAccessibleName(f"Branch {branch_id} ending behavior")
            for k, cap in _END_KIND_OPTIONS:
                end_combo.addItem(cap, k)
            end_combo.setCurrentIndex(max(0, end_combo.findData(eb.kind)))
            end_combo.setEnabled(not br.rejoin)
            end_combo.currentIndexChanged.connect(
                lambda _=0, b=branch_id, cb=end_combo: self._update_branch_end_fields(b, kind=cb.currentData() or "standard")
            )
            cl.addWidget(end_combo)

            if not br.rejoin:
                needs_actor = eb.kind in ("dialogue", "dialogue_warp_out", "invisible", "invisible_warp_out")
                needs_dlg = eb.kind in ("dialogue", "dialogue_warp_out")
                needs_pos = eb.kind == "position"
                if needs_actor:
                    actor_ed = QLineEdit(eb.actor or "$npc")
                    actor_ed.setPlaceholderText("Ending character (e.g. $npc)")
                    actor_ed.setAccessibleName(f"Branch {branch_id} ending character")
                    actor_ed.editingFinished.connect(
                        lambda b=branch_id, w=actor_ed: self._update_branch_end_fields(b, actor=w.text().strip() or "$npc")
                    )
                    cl.addWidget(actor_ed)
                if needs_dlg:
                    dlg_ed = QLineEdit(eb.dialogue or "")
                    dlg_ed.setPlaceholderText("Post-event line…")
                    dlg_ed.setAccessibleName(f"Branch {branch_id} post-event line")
                    dlg_ed.editingFinished.connect(
                        lambda b=branch_id, w=dlg_ed: self._update_branch_end_fields(b, dialogue=w.text())
                    )
                    cl.addWidget(dlg_ed)
                if needs_pos:
                    pos_row = QHBoxLayout()
                    x_sp = QSpinBox()
                    x_sp.setRange(0, 256)
                    x_sp.setPrefix("X ")
                    x_sp.setValue(int(eb.x))
                    x_sp.setAccessibleName(f"Branch {branch_id} ending tile X")
                    install_wheel_guard(x_sp)
                    y_sp = QSpinBox()
                    y_sp.setRange(0, 256)
                    y_sp.setPrefix("Y ")
                    y_sp.setValue(int(eb.y))
                    y_sp.setAccessibleName(f"Branch {branch_id} ending tile Y")
                    install_wheel_guard(y_sp)
                    x_sp.valueChanged.connect(lambda val, b=branch_id: self._update_branch_end_fields(b, x=val))
                    y_sp.valueChanged.connect(lambda val, b=branch_id: self._update_branch_end_fields(b, y=val))
                    pos_row.addWidget(x_sp)
                    pos_row.addWidget(y_sp)
                    cl.addLayout(pos_row)

                ret_ed = QLineEdit(eb.return_location or "")
                ret_ed.setPlaceholderText("Return location (optional, e.g. Mountain)")
                ret_ed.setAccessibleName(f"Branch {branch_id} return location")
                ret_ed.editingFinished.connect(
                    lambda b=branch_id, w=ret_ed: self._update_branch_end_fields(b, return_location=w.text().strip() or None)
                )
                cl.addWidget(ret_ed)
        self.branch_lanes_layout.addWidget(card)

    def _rename_branch_opt(self, opt_idx: int, new_label: str) -> None:
        if self._current_beat is None or not isinstance(self._current_beat.anchor, ChoiceAnchor):
            return
        choice = self._current_beat.anchor
        opts = list(choice.branch_options)
        if 0 <= opt_idx < len(opts):
            opts[opt_idx] = replace(opts[opt_idx], label=new_label)
            self._current_beat = replace(self._current_beat, anchor=replace(choice, branch_options=tuple(opts)))
            self.stepUpdated.emit(self._current_beat)

    def _update_branch_rejoin(self, branch_id: str, rejoin: bool) -> None:
        if self._event is None or branch_id not in self._event.branches:
            return
        br = replace(self._event.branches[branch_id], rejoin=rejoin)
        self.branchUpdated.emit(branch_id, br)

    def _update_branch_end_fields(self, branch_id: str, **fields: Any) -> None:
        if self._event is None or branch_id not in self._event.branches:
            return
        old = self._event.branches[branch_id]
        if "kind" in fields:
            fields["kind"] = cast(EndBehaviorKind, fields["kind"])
        br = replace(old, end_behavior=replace(old.end_behavior, **fields))
        self.branchUpdated.emit(branch_id, br)

    def _add_branch_lane(self) -> None:
        if self._current_beat is None or not isinstance(self._current_beat.anchor, ChoiceAnchor):
            return
        choice = self._current_beat.anchor
        if len(choice.branch_options) >= 4:
            return
        idx = len(choice.branch_options) + 1
        bid = f"branch_{uuid.uuid4().hex[:8]}"
        new_br = ChoiceBranch(
            id=bid,
            name=f"Option {idx}",
            segments=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(style="speak", actor="$npc", text="I understand.")),),
            rejoin=True,
        )
        self.branchesCreated.emit({bid: new_br})
        new_opt = BranchOption(id=str(uuid.uuid4()), label=f"Option {idx}", branch_id=bid)
        new_choice = replace(choice, branch_options=(*choice.branch_options, new_opt))
        self._current_beat = replace(self._current_beat, anchor=new_choice)
        self.stepUpdated.emit(self._current_beat)

    def _on_choice_mode_changed(self) -> None:
        if self._loading or self._current_beat is None or not isinstance(self._current_beat.anchor, ChoiceAnchor):
            return
        mode = self.choice_mode_combo.currentData() or "quick_reply"
        old = self._current_beat.anchor
        created: dict[str, ChoiceBranch] = {}
        if mode == "quick_reply":
            opts = old.quick_options or (
                QuickReplyOption(id=str(uuid.uuid4()), label="I'd love that!", beats=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(text="Really? That makes me so happy!$h")),)),
                QuickReplyOption(id=str(uuid.uuid4()), label="Maybe another time.", beats=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(text="Of course, no rush.")),)),
            )
            new_choice = ChoiceAnchor(mode="quick_reply", prompt=old.prompt or "What do you say?", quick_options=opts)
        elif mode == "branch":
            b_opts = old.branch_options
            if len(b_opts) < 2:
                b1, b2 = f"branch_{uuid.uuid4().hex[:8]}", f"branch_{uuid.uuid4().hex[:8]}"
                created[b1] = ChoiceBranch(id=b1, name="Stay", segments=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(text="I'm glad you stayed.$l")),), rejoin=True)
                created[b2] = ChoiceBranch(id=b2, name="Head back", segments=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(text="Let's walk back together.")),), rejoin=False)
                b_opts = (
                    BranchOption(id=str(uuid.uuid4()), label="Stay a little longer", branch_id=b1),
                    BranchOption(id=str(uuid.uuid4()), label="Head back now", branch_id=b2),
                )
            new_choice = ChoiceAnchor(mode="branch", prompt=old.prompt or "What do you choose?", branch_options=b_opts)
        elif mode == "conditional_branch":
            t_id = old.if_true_branch_id
            if not t_id:
                t_id = f"cond_{uuid.uuid4().hex[:8]}"
                created[t_id] = ChoiceBranch(id=t_id, name="If Flag Set", segments=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(text="I remembered what you told me!$h")),), rejoin=True)
            new_choice = ChoiceAnchor(mode="conditional_branch", condition_flag_or_answer=old.condition_flag_or_answer or "special_flag", if_true_branch_id=t_id)
        else:
            splits = old.split_options if len(old.split_options) >= 2 else ("Option A", "Option B")
            new_choice = ChoiceAnchor(mode="set_split", prompt=old.prompt or "Pick one:", question_key="null", split_options=splits)
        if created:
            self.branchesCreated.emit(created)
        self._current_beat = replace(self._current_beat, anchor=new_choice)
        self.stepUpdated.emit(self._current_beat)

    def _on_choice_prompt_changed(self, text: str) -> None:
        if self._loading or self._current_beat is None or not isinstance(self._current_beat.anchor, ChoiceAnchor):
            return
        self._current_beat = replace(self._current_beat, anchor=replace(self._current_beat.anchor, prompt=text))
        self.stepUpdated.emit(self._current_beat)

    def _on_choice_cond_changed(self, text: str) -> None:
        if self._loading or self._current_beat is None or not isinstance(self._current_beat.anchor, ChoiceAnchor):
            return
        self._current_beat = replace(
            self._current_beat,
            anchor=replace(self._current_beat.anchor, condition_flag_or_answer=text.strip()),
        )
        self.stepUpdated.emit(self._current_beat)

    def _on_split_options_changed(self) -> None:
        if self._loading or self._current_beat is None or not isinstance(self._current_beat.anchor, ChoiceAnchor):
            return
        lines = tuple(ln.strip() for ln in self.split_options_edit.toPlainText().splitlines() if ln.strip())
        self._current_beat = replace(self._current_beat, anchor=replace(self._current_beat.anchor, split_options=lines))
        self.stepUpdated.emit(self._current_beat)

    def _load_scene_editor(self, scene: SceneCut, *, cut_index: int) -> None:
        self.sc_name_edit.setText(scene.name)
        loc_title = location_name(scene.map_ref.target_id)
        if scene.map_ref.kind == "cutscene_map":
            cm = self._assets.get_cutscene_map(scene.map_ref.target_id)
            if cm is not None:
                loc_title = f"{cm.name or cm.slug} (Cutscene Set)"
        self.sc_map_label.setText(loc_title)
        s_idx = self.sc_season_combo.findData(scene.map_ref.season_override)
        self.sc_season_combo.setCurrentIndex(s_idx if s_idx >= 0 else 0)
        self.sc_trans_combo.setCurrentIndex(max(0, self.sc_trans_combo.findData(scene.transition_in.kind)))
        self.sc_fade_out_spin.setValue(max(0.001, float(scene.transition_in.fade_out_speed)))
        self.sc_fade_in_spin.setValue(max(0.001, float(scene.transition_in.fade_in_speed)))
        m_idx = self.sc_music_combo.findData(scene.music)
        if m_idx >= 0:
            self.sc_music_combo.setCurrentIndex(m_idx)
        else:
            self.sc_music_combo.setCurrentText(scene.music)

        lmode = scene.ambient_mood.lighting_mode
        for k, btn in self.sc_light_btns.items():
            btn.setChecked(k == lmode)
        self._scene_tint_hex = scene.ambient_mood.tint_hex or "#607090"
        self.sc_tint_btn.setText(self._scene_tint_hex)
        self.sc_dark_slider.setValue(int(round(scene.ambient_mood.darkness * 100)))
        has_rgb = scene.ambient_mood.ambient_rgb is not None
        self.sc_use_rgb_check.setChecked(has_rgb)
        for sp in (self.sc_r_spin, self.sc_g_spin, self.sc_b_spin):
            sp.setEnabled(has_rgb)
        if scene.ambient_mood.ambient_rgb is not None:
            self.sc_r_spin.setValue(int(scene.ambient_mood.ambient_rgb[0]))
            self.sc_g_spin.setValue(int(scene.ambient_mood.ambient_rgb[1]))
            self.sc_b_spin.setValue(int(scene.ambient_mood.ambient_rgb[2]))
        else:
            self.sc_r_spin.setValue(0)
            self.sc_g_spin.setValue(0)
            self.sc_b_spin.setValue(0)
        self.sc_bg_color_edit.setText(scene.ambient_mood.bg_color_hex or "")
        self.sc_tint_row.setVisible(lmode == "custom")
        self._refresh_scene_rain_warning(scene)

        self.sc_obs_list.clear()
        for r in scene.invisible_rects:
            self.sc_obs_list.addItem(f"({r.x}, {r.y}) · {r.width}×{r.height} tiles")

        with QSignalBlocker(self.sc_add_actor_combo):
            self.sc_add_actor_combo.clear()
            seen: set[str] = set()
            for caption, aid in self._actor_options:
                if aid not in seen:
                    self.sc_add_actor_combo.addItem(caption, aid)
                    seen.add(aid)
            for ta in self._assets.temp_actors:
                tid = f"temp:{ta.id}"
                if tid not in seen:
                    self.sc_add_actor_combo.addItem(f"{ta.display_name or ta.name} (Creature/Cameo)", tid)
                    seen.add(tid)
            for v in vanilla_actors():
                if v not in seen:
                    self.sc_add_actor_combo.addItem(v, v)
                    seen.add(v)

        with QSignalBlocker(self.sc_actor_outfit):
            self.sc_actor_outfit.clear()
            self.sc_actor_outfit.addItem("Default Outfit", None)
            for out in self._assets.outfits:
                self.sc_actor_outfit.addItem(out.name or out.suffix, out.id)

        self._rebuild_scene_cast_list(scene)
        self._show_page("scene", f"Scene {cut_index + 1} setup", icon_name="scene")

    def _rebuild_scene_cast_list(self, scene: SceneCut) -> None:
        self.sc_cast_heading.setText(f"Opening Cast ({len(scene.actors)}/{MAX_ACTORS_PER_CUT})")
        with QSignalBlocker(self.sc_cast_list):
            prev_row = self.sc_cast_list.currentRow()
            self.sc_cast_list.clear()
            for actor in scene.actors:
                name = self._actor_names.get(actor.actor_id, actor.actor_id.removeprefix("temp:"))
                state = "offstage" if actor.offstage else f"({actor.x}, {actor.y})"
                self.sc_cast_list.addItem(f"{name} · {state}")
            if scene.actors:
                target = min(max(0, prev_row), len(scene.actors) - 1)
                self.sc_cast_list.setCurrentRow(target)
        self._on_cast_row_selected(self.sc_cast_list.currentRow())

    def _on_cast_row_selected(self, row: int) -> None:
        if self._current_scene is None or not (0 <= row < len(self._current_scene.actors)):
            return
        actor = self._current_scene.actors[row]
        with QSignalBlocker(self.sc_actor_offstage), QSignalBlocker(self.sc_actor_outfit), QSignalBlocker(self.sc_actor_pose):
            self.sc_actor_offstage.setChecked(bool(actor.offstage))
            o_idx = self.sc_actor_outfit.findData(actor.outfit_id)
            self.sc_actor_outfit.setCurrentIndex(o_idx if o_idx >= 0 else 0)
            self.sc_actor_pose.setValue(actor.initial_pose_frame if actor.initial_pose_frame is not None else -1)

    def _on_selected_cast_edited(self, *_args) -> None:
        if self._loading or self._current_scene is None:
            return
        row = self.sc_cast_list.currentRow()
        if not (0 <= row < len(self._current_scene.actors)):
            return
        actors = list(self._current_scene.actors)
        pose_val = self.sc_actor_pose.value()
        actors[row] = replace(
            actors[row],
            offstage=self.sc_actor_offstage.isChecked(),
            outfit_id=self.sc_actor_outfit.currentData(),
            initial_pose_frame=pose_val if pose_val >= 0 else None,
        )
        self._current_scene = replace(self._current_scene, actors=tuple(actors))
        self._rebuild_scene_cast_list(self._current_scene)
        self.sceneUpdated.emit(self._current_scene)

    def _add_scene_actor(self) -> None:
        if self._current_scene is None or len(self._current_scene.actors) >= MAX_ACTORS_PER_CUT:
            return
        idx = self.sc_add_actor_combo.currentIndex()
        aid = str(
            self.sc_add_actor_combo.itemData(idx)
            if idx >= 0 and self.sc_add_actor_combo.itemText(idx) == self.sc_add_actor_combo.currentText()
            else self.sc_add_actor_combo.currentText().strip()
        )
        if not aid:
            return
        base_x = self._current_scene.actors[0].x + 2 if self._current_scene.actors else 12
        base_y = self._current_scene.actors[0].y if self._current_scene.actors else 12
        new_actor = ActorPlacement(id=str(uuid.uuid4()), actor_id=aid, x=base_x, y=base_y, facing=2)
        self._current_scene = replace(self._current_scene, actors=(*self._current_scene.actors, new_actor))
        self._rebuild_scene_cast_list(self._current_scene)
        self.sceneUpdated.emit(self._current_scene)

    def _remove_scene_actor(self) -> None:
        if self._current_scene is None:
            return
        row = self.sc_cast_list.currentRow()
        if not (0 <= row < len(self._current_scene.actors)):
            return
        actors = tuple(a for i, a in enumerate(self._current_scene.actors) if i != row)
        self._current_scene = replace(self._current_scene, actors=actors)
        self._rebuild_scene_cast_list(self._current_scene)
        self.sceneUpdated.emit(self._current_scene)

    def _add_invisible_rect(self) -> None:
        if self._current_scene is None:
            return
        rect = TileRect(
            x=self.sc_obs_x.value(),
            y=self.sc_obs_y.value(),
            width=self.sc_obs_w.value(),
            height=self.sc_obs_h.value(),
        )
        self._current_scene = replace(
            self._current_scene,
            invisible_rects=(*self._current_scene.invisible_rects, rect),
        )
        self.sc_obs_list.addItem(f"({rect.x}, {rect.y}) · {rect.width}×{rect.height} tiles")
        self.sceneUpdated.emit(self._current_scene)

    def _remove_invisible_rect(self) -> None:
        if self._current_scene is None:
            return
        row = self.sc_obs_list.currentRow()
        if not (0 <= row < len(self._current_scene.invisible_rects)):
            return
        rects = tuple(r for i, r in enumerate(self._current_scene.invisible_rects) if i != row)
        self._current_scene = replace(self._current_scene, invisible_rects=rects)
        self.sc_obs_list.takeItem(row)
        self.sceneUpdated.emit(self._current_scene)

    def _refresh_scene_rain_warning(self, scene: SceneCut) -> None:
        is_outdoor = scene.map_ref.target_id in _OUTDOOR_VANILLA_MAPS
        if scene.map_ref.kind == "cutscene_map":
            cm = self._assets.get_cutscene_map(scene.map_ref.target_id)
            is_outdoor = cm.is_outdoors if cm is not None else True
        has_rain = bool(
            self._event is not None and any(w in ("rainy", "storm") for w in self._event.trigger.weathers)
        )
        self.sc_rain_warn.setVisible(scene.ambient_mood.lighting_mode == "custom" and is_outdoor and has_rain)

    def _on_scene_light_mode(self, mode: str) -> None:
        for k, btn in self.sc_light_btns.items():
            btn.setChecked(k == mode)
        self.sc_tint_row.setVisible(mode == "custom")
        self._on_scene_changed()

    def _pick_scene_tint(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._scene_tint_hex), self, "Scene Mood Tint")
        if chosen.isValid():
            self._scene_tint_hex = chosen.name()
            self.sc_tint_btn.setText(self._scene_tint_hex)
            with QSignalBlocker(self.sc_use_rgb_check):
                self.sc_use_rgb_check.setChecked(False)
            self._on_scene_changed()

    def _on_scene_changed(self, *_args) -> None:
        if self._loading or self._current_scene is None:
            return
        lmode = cast(LightingMode, next((k for k, b in self.sc_light_btns.items() if b.isChecked()), "natural"))
        m_idx = self.sc_music_combo.currentIndex()
        music_val = (
            str(self.sc_music_combo.itemData(m_idx))
            if m_idx >= 0 and self.sc_music_combo.itemText(m_idx) == self.sc_music_combo.currentText()
            else self.sc_music_combo.currentText().strip() or "continue"
        )
        use_rgb = self.sc_use_rgb_check.isChecked()
        for sp in (self.sc_r_spin, self.sc_g_spin, self.sc_b_spin):
            sp.setEnabled(use_rgb)
        bg_hex = self.sc_bg_color_edit.text().strip() or None
        season_ov = cast(SeasonChoice | None, self.sc_season_combo.currentData())
        updated = replace(
            self._current_scene,
            name=self.sc_name_edit.text().strip() or self._current_scene.name,
            map_ref=replace(self._current_scene.map_ref, season_override=season_ov),
            transition_in=replace(
                self._current_scene.transition_in,
                kind=self.sc_trans_combo.currentData() or "black_reveal",
                fade_out_speed=self.sc_fade_out_spin.value(),
                fade_in_speed=self.sc_fade_in_spin.value(),
            ),
            music=music_val,
            ambient_mood=replace(
                self._current_scene.ambient_mood,
                lighting_mode=lmode,
                tint_hex=self._scene_tint_hex,
                darkness=self.sc_dark_slider.value() / 100.0 if lmode == "custom" else 0.0,
                bg_color_hex=bg_hex,
                ambient_rgb=(self.sc_r_spin.value(), self.sc_g_spin.value(), self.sc_b_spin.value())
                if use_rgb
                else None,
            ),
        )
        self._current_scene = updated
        self._refresh_scene_rain_warning(updated)
        self.sceneUpdated.emit(updated)

    def _on_aftermath_changed(self) -> None:
        if self._loading:
            return
        if self._aftermath_branch_id is not None:
            self.branchAftermathUpdated.emit(
                self._aftermath_branch_id,
                self.aftermath_panel.build_end_behavior(),
                self.aftermath_panel.build_aftermath(),
            )
            return
        self.aftermathUpdated.emit(
            self.aftermath_panel.build_end_behavior(),
            self.aftermath_panel.build_aftermath(),
            self.aftermath_panel.is_skippable(),
            self.aftermath_panel.is_skip_after_intro(),
        )

    def _on_notes_changed(self) -> None:
        if self._loading:
            return
        self.notesUpdated.emit(
            StoryNotes(
                premise=self.notes_premise.toPlainText(),
                conflict=self.notes_conflict.toPlainText(),
                outcome=self.notes_outcome.toPlainText(),
                description=self.notes_desc.toPlainText(),
                aftermath_notes=self.notes_aftermath.toPlainText(),
            )
        )
