"""Step 4 — Action & animation (`ActionPosesStep`) — Moment-First Director's Desk.

Eliminates competing toolbars and duplicate controls (B7):
- Above the map: ONE slim 34px bar (`Scene 1 · <Place>` switcher + `View ▾`)
  PLUS a sleek Contextual Gold Active-Tool Banner that ONLY appears when
  actively editing a Walk path, Camera target, or Prop placement (with `Done`).
- Below the map: ONE calm 36px Playback bar (`Prev | Play | Next | 1/N ▾` + `Open Art & Clips`).
- Responsive layouts:
  - Wide (`>= 1040px`): 46% Live Stage | 24% Storyboard Moments | 30% Moment Action Editor
  - Medium (`720px–1039px`): 52% Left (Stage 58% above Moments 42%) | 48% Right Moment Editor
  - Compact (`< 720px`): Live Stage on top + `[ Moments | Edit action ]` segmented toggle
"""
from __future__ import annotations

from typing import Any, Sequence

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .beat_strip import StoryboardStrip
from .icons import event_icon
from .step_inspector import StepInspector
from ..skin import COLORS


_SQUARE_ICON_BTN_CSS = (
    f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
    f"border: 1px solid {COLORS['cedar_button']}; border-radius: 4px; "
    f"padding: 0px; min-height: 0px; min-width: 0px; color: {COLORS['text']}; font-weight: 600; }}"
    f"QToolButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
    f"QToolButton:checked {{ border-image: none; background: {COLORS['gold_soft']}; border-color: {COLORS['gold']}; }}"
    f"QToolButton:disabled {{ border-image: none; background: {COLORS['page']}; border-color: {COLORS['rule']}; color: {COLORS['disabled']}; }}"
    "QToolButton::menu-indicator { image: none; width: 0px; }"
)

_DEFAULT_TOOL_BANNERS: dict[str, str] = {
    "walk": "Click walkable tiles to add path stops · Drag stops to adjust",
    "camera": "Click the map to set the camera target",
    "prop": "Click the map to place the prop or effect · Drag props to move",
}


def layout_mode_for_width(width: int) -> str:
    """Return 'wide', 'medium', or 'compact' for a given available width."""
    if width >= 1040:
        return "wide"
    if width >= 720:
        return "medium"
    return "compact"


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()


class _AutoElideLabel(QLabel):
    """Single-line label that elides smoothly on resize without pushing siblings offscreen."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._full_text = text
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def set_full_text(self, text: str) -> None:
        self._full_text = text
        self.setToolTip(text)
        self._sync_elide()

    def _sync_elide(self) -> None:
        avail = max(24, self.width() - 4)
        elided = self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight, avail)
        super().setText(elided)

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), 560), min(hint.height(), 400))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_elide()


class _AutoElideMenuButton(QToolButton):
    """Menu trigger button that elides its label cleanly inside narrow headers/footers."""

    def __init__(self, text: str = "", *, suffix: str = " ▾", parent=None):
        super().__init__(parent)
        self._full_text = text
        self._suffix = suffix
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def set_full_text(self, text: str, *, suffix: str | None = None) -> None:
        self._full_text = text
        if suffix is not None:
            self._suffix = suffix
        self.setToolTip(text)
        self._sync_elide()

    def _sync_elide(self) -> None:
        fm = self.fontMetrics()
        suffix_w = fm.horizontalAdvance(self._suffix)
        avail = max(18, self.width() - 14 - suffix_w)
        elided = fm.elidedText(self._full_text, Qt.TextElideMode.ElideRight, avail)
        super().setText(f"{elided}{self._suffix}")

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), 560), min(hint.height(), 400))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_elide()


class ActionPosesStep(QWidget):
    """Step 4: Moment-First Director's Desk for walks, animations, outfits, props, camera, and mood."""

    toolSelected = Signal(str)
    toolBannerDoneRequested = Signal()
    toolBannerActionRequested = Signal(str)
    artClipsRequested = Signal()
    sceneSwitchRequested = Signal(int)
    addSceneRequested = Signal()
    playToggled = Signal()
    playFromHereRequested = Signal()
    prevStepRequested = Signal()
    nextStepRequested = Signal()
    speedSelected = Signal(float)
    cameraViewToggled = Signal(bool)
    dialogueOverlayToggled = Signal(bool)
    gridToggled = Signal(bool)
    focusStageRequested = Signal()
    # Retained for smooth compatibility while Wave 4 transitions callers off legacy stage-footer cast controls
    actorSelected = Signal(str)
    actorFacingChanged = Signal(str, int)
    poseQuickRequested = Signal()
    addActorRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("actionPosesStep")
        self.setAccessibleName("Step 4: Action and animation directing workspace")

        self._layout_mode: str = ""
        self._active_tool: str = "select"
        self._banner_text: str = ""
        self._scene_label: str = "Scene 1"
        self._scenes: list[tuple[int, str]] = []
        self._compact_header: bool = False
        self._cast_items: list[tuple[str, str, bool]] = []
        self._selected_actor_id: str = "$npc"
        self._selected_facing: int | None = 2
        self._playing: bool = False
        self._step_idx: int = 0
        self._total_steps: int = 0
        self._speed: float = 1.0

        self._build_ui()
        self.set_layout_mode("wide")

    def _build_ui(self) -> None:
        self.setStyleSheet(f"QWidget#actionPosesStep {{ background: {COLORS['page']}; }}")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.stage_card = self._build_stage_card()
        self.storyboard = StoryboardStrip(show_aftermath_footer=False)
        self.storyboard.setMinimumWidth(190)
        self.inspector = StepInspector()
        self.inspector.setMinimumWidth(240)

        self._mode_stack = QStackedWidget()
        self._mode_stack.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        root.addWidget(self._mode_stack, 1)

        # Wide (>= 1040px): 46% Stage | 24% Moments | 30% Moment Editor
        self.wide_host = QWidget()
        self.wide_host.setObjectName("actionWideHost")
        self.wide_host.setStyleSheet(f"QWidget#actionWideHost {{ background: {COLORS['page']}; }}")
        wl = QVBoxLayout(self.wide_host)
        wl.setContentsMargins(10, 10, 10, 10)
        wl.setSpacing(0)
        self.wide_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.wide_splitter.setChildrenCollapsible(False)
        self.wide_splitter.setHandleWidth(8)
        self.wide_splitter.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.wide_splitter.setStyleSheet("QSplitter::handle { background: transparent; }")
        wl.addWidget(self.wide_splitter)
        self._mode_stack.addWidget(self.wide_host)

        # Medium (720px–1039px): 52% Left (Stage 58% above Moments 42%) | 48% Right Moment Editor
        self.medium_host = QWidget()
        self.medium_host.setObjectName("actionMediumHost")
        self.medium_host.setStyleSheet(f"QWidget#actionMediumHost {{ background: {COLORS['page']}; }}")
        ml = QVBoxLayout(self.medium_host)
        ml.setContentsMargins(10, 10, 10, 10)
        ml.setSpacing(0)
        self.medium_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.medium_splitter.setChildrenCollapsible(False)
        self.medium_splitter.setHandleWidth(8)
        self.medium_splitter.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.medium_splitter.setStyleSheet("QSplitter::handle { background: transparent; }")
        self.medium_left_splitter = QSplitter(Qt.Orientation.Vertical)
        self.medium_left_splitter.setChildrenCollapsible(False)
        self.medium_left_splitter.setHandleWidth(8)
        self.medium_left_splitter.setStyleSheet("QSplitter::handle { background: transparent; }")
        self.medium_splitter.addWidget(self.medium_left_splitter)
        ml.addWidget(self.medium_splitter)
        self._mode_stack.addWidget(self.medium_host)

        # Compact (< 720px): Stage on top + [ Moments | Edit action ] segmented toggle below
        self.compact_host = QWidget()
        self.compact_host.setObjectName("actionCompactHost")
        self.compact_host.setStyleSheet(f"QWidget#actionCompactHost {{ background: {COLORS['page']}; }}")
        cl = QVBoxLayout(self.compact_host)
        cl.setContentsMargins(8, 6, 8, 6)
        cl.setSpacing(6)
        self.compact_stage_slot = QVBoxLayout()
        self.compact_stage_slot.setContentsMargins(0, 0, 0, 0)
        cl.addLayout(self.compact_stage_slot, 34)

        seg_bar = QFrame()
        seg_bar.setObjectName("actionCompactToggleBar")
        seg_bar.setFixedHeight(32)
        seg_bar.setStyleSheet(
            f"QFrame#actionCompactToggleBar {{ background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 6px; }}"
        )
        sbl = QHBoxLayout(seg_bar)
        sbl.setContentsMargins(6, 3, 6, 3)
        sbl.setSpacing(6)
        self.compact_seg_group = QButtonGroup(self)
        self.compact_moments_btn = QToolButton()
        self.compact_moments_btn.setText("Moments")
        self.compact_moments_btn.setCheckable(True)
        self.compact_moments_btn.setChecked(True)
        self.compact_moments_btn.setObjectName("painterToggle")
        self.compact_moments_btn.setAccessibleName("Show Moments strip")
        self.compact_moments_btn.clicked.connect(lambda _=False: self.compact_bottom_stack.setCurrentIndex(0))

        self.compact_edit_btn = QToolButton()
        self.compact_edit_btn.setText("Edit action")
        self.compact_edit_btn.setCheckable(True)
        self.compact_edit_btn.setObjectName("painterToggle")
        self.compact_edit_btn.setAccessibleName("Show Edit action inspector")
        self.compact_edit_btn.clicked.connect(lambda _=False: self.compact_bottom_stack.setCurrentIndex(1))

        self.compact_seg_group.addButton(self.compact_moments_btn)
        self.compact_seg_group.addButton(self.compact_edit_btn)
        sbl.addWidget(self.compact_moments_btn)
        sbl.addWidget(self.compact_edit_btn)
        sbl.addStretch()
        cl.addWidget(seg_bar)

        self.compact_bottom_stack = QStackedWidget()
        self._compact_moments_page = QWidget()
        self._compact_moments_layout = QVBoxLayout(self._compact_moments_page)
        self._compact_moments_layout.setContentsMargins(0, 0, 0, 0)
        self._compact_edit_page = QWidget()
        self._compact_edit_layout = QVBoxLayout(self._compact_edit_page)
        self._compact_edit_layout.setContentsMargins(0, 0, 0, 0)
        self.compact_bottom_stack.addWidget(self._compact_moments_page)
        self.compact_bottom_stack.addWidget(self._compact_edit_page)
        cl.addWidget(self.compact_bottom_stack, 66)
        self._mode_stack.addWidget(self.compact_host)

    def _build_stage_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("actionStageCard")
        card.setMinimumWidth(290)
        card.setStyleSheet(
            f"QFrame#actionStageCard {{ background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 7px; }}"
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # ONE slim 34px bar above the map: Scene switcher + View ▾ (ZERO competing mode toolbar!)
        self.stage_header = QFrame()
        self.stage_header.setObjectName("actionStageHeader")
        self.stage_header.setFixedHeight(34)
        self.stage_header.setStyleSheet(
            f"QFrame#actionStageHeader {{ background: {COLORS['highlight']}; "
            f"border-bottom: 1px solid {COLORS['rule']}; "
            f"border-top-left-radius: 6px; border-top-right-radius: 6px; }}"
            "QFrame#actionStageHeader QToolButton::menu-indicator { image: none; width: 0px; }"
        )
        hl = QHBoxLayout(self.stage_header)
        hl.setContentsMargins(8, 4, 8, 4)
        hl.setSpacing(6)

        self.scene_quiet_label = _AutoElideLabel("Scene 1")
        self.scene_quiet_label.setStyleSheet(
            f"color: {COLORS['text']}; font-size: 11px; font-weight: 700; padding-left: 2px;"
        )
        self.scene_quiet_label.setAccessibleName("Current scene name")
        hl.addWidget(self.scene_quiet_label, 1)

        self.scene_switch_btn = _AutoElideMenuButton("Scene 1", suffix=" ▾")
        self.scene_switch_btn.setFixedHeight(24)
        self.scene_switch_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.scene_switch_btn.setAccessibleName("Switch scene")
        self.scene_switch_btn.setStyleSheet(
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule_strong']}; border-radius: 5px; "
            f"padding: 0px 7px; min-height: 0px; min-width: 0px; "
            f"color: {COLORS['text']}; font-size: 11px; font-weight: 600; text-align: left; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
            "QToolButton::menu-indicator { image: none; width: 0px; }"
        )
        self.scene_menu = QMenu(self.scene_switch_btn)
        self.scene_switch_btn.setMenu(self.scene_menu)
        self.scene_switch_btn.setVisible(False)
        hl.addWidget(self.scene_switch_btn, 1)

        self.view_btn = QToolButton()
        self.view_btn.setText("View ▾")
        self.view_btn.setFixedHeight(24)
        self.view_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.view_btn.setAccessibleName("Stage view options")
        self.view_btn.setToolTip("Show dialogue box, walkable tiles, camera frame, or expand stage")
        self.view_btn.setStyleSheet(
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule_strong']}; border-radius: 5px; "
            f"padding: 0px 7px; min-height: 0px; min-width: 0px; "
            f"color: {COLORS['text']}; font-size: 11px; font-weight: 600; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
            "QToolButton::menu-indicator { image: none; width: 0px; }"
        )
        self.view_menu = QMenu(self.view_btn)
        self.act_dialogue_overlay = self.view_menu.addAction("Show dialogue box")
        self.act_dialogue_overlay.setCheckable(True)
        self.act_dialogue_overlay.setChecked(False)
        self.act_dialogue_overlay.toggled.connect(self.dialogueOverlayToggled.emit)

        self.act_walkable_tiles = self.view_menu.addAction("Show walkable tiles")
        self.act_walkable_tiles.setCheckable(True)
        self.act_walkable_tiles.setChecked(False)
        self.act_walkable_tiles.toggled.connect(self.gridToggled.emit)

        self.view_menu.addSeparator()
        self.act_expand_stage = self.view_menu.addAction(event_icon("expand", 14), "Expand stage")
        self.act_expand_stage.triggered.connect(lambda _=False: self.focusStageRequested.emit())
        self.view_btn.setMenu(self.view_menu)
        hl.addWidget(self.view_btn)
        lay.addWidget(self.stage_header)

        # Contextual Gold Active-Tool Banner (hidden when idle; visible ONLY during Walk/Camera/Prop editing!)
        self.tool_banner = QFrame()
        self.tool_banner.setObjectName("actionToolBanner")
        self.tool_banner.setFixedHeight(32)
        self.tool_banner.setStyleSheet(
            f"QFrame#actionToolBanner {{ background: {COLORS['gold_soft']}; "
            f"border-bottom: 1px solid {COLORS['gold_rule']}; }}"
        )
        tbl = QHBoxLayout(self.tool_banner)
        tbl.setContentsMargins(8, 3, 6, 3)
        tbl.setSpacing(6)

        self.tool_banner_label = _AutoElideLabel("")
        self.tool_banner_label.setStyleSheet(
            f"color: {COLORS['gold_ink']}; font-size: 11px; font-weight: 700; background: transparent;"
        )
        tbl.addWidget(self.tool_banner_label, 1)

        self.tool_banner_actions_layout = QHBoxLayout()
        self.tool_banner_actions_layout.setContentsMargins(0, 0, 0, 0)
        self.tool_banner_actions_layout.setSpacing(4)
        tbl.addLayout(self.tool_banner_actions_layout)

        self.tool_banner_done_btn = QToolButton()
        self.tool_banner_done_btn.setText("Done")
        self.tool_banner_done_btn.setFixedHeight(22)
        self.tool_banner_done_btn.setAccessibleName("Finish active stage tool")
        self.tool_banner_done_btn.setStyleSheet(
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['cedar_dark']}; border-radius: 4px; "
            f"padding: 0px 9px; min-height: 0px; min-width: 0px; "
            f"color: {COLORS['text']}; font-size: 11px; font-weight: 700; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; }}"
        )
        self.tool_banner_done_btn.clicked.connect(self._on_tool_banner_done)
        tbl.addWidget(self.tool_banner_done_btn)
        self.tool_banner.setVisible(False)
        lay.addWidget(self.tool_banner)

        # Shared live StageCanvas mount slot
        self.stage_host = QWidget()
        self.stage_host.setObjectName("actionStageSlotHost")
        self.stage_host.setMinimumHeight(210)
        self.stage_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.stage_slot = QVBoxLayout(self.stage_host)
        self.stage_slot.setContentsMargins(0, 0, 0, 0)
        self.stage_slot.setSpacing(0)
        lay.addWidget(self.stage_host, 1)

        # ONE calm 36px Playback Bar below the map (ZERO duplicate Pose or Scene-0 facing controls!)
        self.stage_footer = QFrame()
        self.stage_footer.setObjectName("actionStageFooter")
        self.stage_footer.setFixedHeight(36)
        self.stage_footer.setStyleSheet(
            f"QFrame#actionStageFooter {{ background: {COLORS['highlight']}; "
            f"border-top: 1px solid {COLORS['rule']}; "
            f"border-bottom-left-radius: 6px; border-bottom-right-radius: 6px; }}"
            "QFrame#actionStageFooter QToolButton::menu-indicator { image: none; width: 0px; }"
        )
        fl = QHBoxLayout(self.stage_footer)
        fl.setContentsMargins(6, 5, 6, 5)
        fl.setSpacing(4)

        self.prev_btn = self._make_footer_icon_btn("prev", "Previous moment", self.prevStepRequested.emit, w=26)
        self.play_btn = self._make_footer_icon_btn("play", "Play or pause preview", self.playToggled.emit, w=28)
        self.next_btn = self._make_footer_icon_btn("next", "Next moment", self.nextStepRequested.emit, w=26)
        fl.addWidget(self.prev_btn)
        fl.addWidget(self.play_btn)
        fl.addWidget(self.next_btn)

        self.step_menu_btn = QToolButton()
        self.step_menu_btn.setText("0 / 0 ▾")
        self.step_menu_btn.setFixedHeight(24)
        self.step_menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.step_menu_btn.setAccessibleName("Playback moment counter and options")
        self.step_menu_btn.setToolTip("Play from here, adjust playback speed, or toggle camera view")
        self.step_menu_btn.setStyleSheet(
            f"QToolButton {{ border-image: none; background: transparent; border: 1px solid transparent; "
            f"border-radius: 4px; padding: 0px 6px; min-height: 0px; min-width: 0px; "
            f"color: {COLORS['muted']}; font-size: 11px; font-weight: 600; }}"
            f"QToolButton:hover {{ background: {COLORS['paper']}; border-color: {COLORS['rule']}; color: {COLORS['text']}; }}"
            "QToolButton::menu-indicator { image: none; width: 0px; }"
        )
        self.pb_menu = QMenu(self.step_menu_btn)
        self.pb_menu.addAction(event_icon("play", 14), "Play from here", lambda: self.playFromHereRequested.emit())
        self.pb_menu.addSeparator()
        self._speed_group = QActionGroup(self)
        self._speed_group.setExclusive(True)
        self._speed_actions: dict[float, QAction] = {}
        for spd in (0.5, 1.0, 2.0):
            act = self.pb_menu.addAction(f"Speed {spd:g}×", lambda _=False, s=spd: self._on_speed_picked(s))
            act.setCheckable(True)
            act.setChecked(spd == 1.0)
            self._speed_group.addAction(act)
            self._speed_actions[spd] = act
        self.pb_menu.addSeparator()
        self.act_camera_view = self.pb_menu.addAction(event_icon("camera", 14), "View through Stardew camera")
        self.act_camera_view.setCheckable(True)
        self.act_camera_view.toggled.connect(self.cameraViewToggled.emit)
        self.step_menu_btn.setMenu(self.pb_menu)
        fl.addWidget(self.step_menu_btn)

        fl.addStretch(1)

        # Row 2 already displays Art & Clips · N; keep art_clips_btn hidden (un-mounted) for signal compatibility only
        self.art_clips_btn = QToolButton(self.stage_footer)
        self.art_clips_btn.setText("Art && Clips")
        self.art_clips_btn.setIcon(event_icon("palette", 13))
        self.art_clips_btn.setIconSize(QSize(13, 13))
        self.art_clips_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.art_clips_btn.setFixedHeight(24)
        self.art_clips_btn.setAccessibleName("Open Art and Clips studio library")
        self.art_clips_btn.clicked.connect(self.artClipsRequested.emit)
        self.art_clips_btn.setVisible(False)

        lay.addWidget(self.stage_footer)
        return card

    def _make_footer_icon_btn(self, icon_name: str, tip: str, callback, *, w: int = 24) -> QToolButton:
        btn = QToolButton()
        btn.setIcon(event_icon(icon_name, 13))
        btn.setIconSize(QSize(13, 13))
        btn.setFixedSize(w, 24)
        btn.setStyleSheet(_SQUARE_ICON_BTN_CSS)
        btn.setToolTip(tip)
        btn.setAccessibleName(tip)
        btn.clicked.connect(lambda _=False: callback())
        return btn

    def active_tool_banner_text(self) -> str:
        return self._banner_text

    def set_active_tool_banner(
        self,
        text: str,
        done_visible: bool = True,
        *,
        action_buttons: Sequence[tuple[str, str]] = (),
    ) -> None:
        """Show or hide the contextual gold stage banner when editing Walk, Camera, or Prop tools."""
        cleaned = (text or "").strip()
        self._banner_text = cleaned
        _clear_layout(self.tool_banner_actions_layout)
        if not cleaned:
            self.tool_banner.setVisible(False)
            self.tool_banner_label.set_full_text("")
            return

        self.tool_banner_label.set_full_text(cleaned)
        act_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['gold_rule']}; border-radius: 4px; "
            f"padding: 0px 7px; min-height: 0px; min-width: 0px; "
            f"color: {COLORS['text']}; font-size: 11px; font-weight: 600; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
        )
        for key, label_txt in action_buttons:
            btn = QToolButton()
            btn.setText(label_txt)
            btn.setFixedHeight(22)
            btn.setStyleSheet(act_css)
            btn.clicked.connect(lambda _=False, k=key: self.toolBannerActionRequested.emit(k))
            self.tool_banner_actions_layout.addWidget(btn)

        self.tool_banner_done_btn.setVisible(bool(done_visible))
        self.tool_banner.setVisible(True)

    def _on_tool_banner_done(self) -> None:
        self._active_tool = "select"
        self.set_active_tool_banner("")
        self.inspector.set_walk_editing_active(False)
        self.toolBannerDoneRequested.emit()
        self.toolSelected.emit("select")

    def layout_mode(self) -> str:
        return self._layout_mode

    def set_layout_mode(self, mode: str) -> None:
        normalized = mode if mode in ("wide", "medium", "compact") else "wide"
        if normalized == self._layout_mode:
            self._apply_splitter_ratios()
            return
        self._layout_mode = normalized

        for pane in (self.stage_card, self.storyboard, self.inspector):
            pane.setParent(None)

        if normalized == "wide":
            self.stage_host.setMinimumHeight(210)
            self.stage_card.setMaximumHeight(16777215)
            self.wide_splitter.addWidget(self.stage_card)
            self.wide_splitter.addWidget(self.storyboard)
            self.wide_splitter.addWidget(self.inspector)
            self.wide_splitter.setStretchFactor(0, 44)
            self.wide_splitter.setStretchFactor(1, 26)
            self.wide_splitter.setStretchFactor(2, 30)
            self._mode_stack.setCurrentWidget(self.wide_host)
        elif normalized == "medium":
            self.stage_host.setMinimumHeight(210)
            self.stage_card.setMaximumHeight(16777215)
            self.medium_left_splitter.addWidget(self.stage_card)
            self.medium_left_splitter.addWidget(self.storyboard)
            self.medium_left_splitter.setStretchFactor(0, 58)
            self.medium_left_splitter.setStretchFactor(1, 42)
            self.medium_splitter.addWidget(self.inspector)
            self.medium_splitter.setStretchFactor(0, 52)
            self.medium_splitter.setStretchFactor(1, 48)
            self._mode_stack.setCurrentWidget(self.medium_host)
        else:
            self.stage_host.setMinimumHeight(120)
            self.stage_card.setMaximumHeight(224)
            self.compact_stage_slot.addWidget(self.stage_card)
            self._compact_moments_layout.addWidget(self.storyboard)
            self._compact_edit_layout.addWidget(self.inspector)
            self._mode_stack.setCurrentWidget(self.compact_host)

        for pane in (self.stage_card, self.storyboard, self.inspector):
            pane.show()
        self._apply_splitter_ratios()
        self._sync_header_density()

    def _apply_splitter_ratios(self) -> None:
        avail_w = max(640, self.width() - 28)
        avail_h = max(460, self.height() - 28)
        if self._layout_mode == "wide":
            w0 = int(round(avail_w * 0.44))
            w1 = int(round(avail_w * 0.26))
            w2 = max(240, avail_w - w0 - w1)
            self.wide_splitter.setSizes([w0, w1, w2])
        elif self._layout_mode == "medium":
            w_left = int(round(avail_w * 0.52))
            w_right = max(240, avail_w - w_left)
            self.medium_splitter.setSizes([w_left, w_right])
            h_stage = int(round(avail_h * 0.58))
            h_strip = max(140, avail_h - h_stage)
            self.medium_left_splitter.setSizes([h_stage, h_strip])

    def _sync_header_density(self) -> None:
        hdr_w = self.stage_header.width() or self.stage_card.width()
        compact = 0 < hdr_w < 380
        self._compact_header = compact
        display_scene = self._scene_label
        if compact and display_scene.startswith("Scene "):
            display_scene = display_scene[len("Scene "):]
        self.scene_quiet_label.set_full_text(display_scene)
        self.scene_switch_btn.set_full_text(display_scene, suffix=" ▾")

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), 560), min(hint.height(), 400))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.width() > 0:
            target = layout_mode_for_width(self.width())
            if target != self._layout_mode:
                self.set_layout_mode(target)
            else:
                self._apply_splitter_ratios()
        self._sync_header_density()

    def active_tool(self) -> str:
        return self._active_tool

    def set_active_tool(self, tool: str) -> None:
        key = tool if tool in ("select", "walk", "camera", "prop") else "select"
        self._active_tool = key
        self.inspector.set_walk_editing_active(key == "walk")
        default_banner = _DEFAULT_TOOL_BANNERS.get(key, "")
        self.set_active_tool_banner(default_banner)

    def set_scene_label(
        self,
        scene_label: str,
        scenes: Sequence[tuple[int, str]] | Sequence[str] = (),
        *,
        current_index: int = 0,
    ) -> None:
        self._scene_label = scene_label or "Scene 1"
        normalized: list[tuple[int, str]] = []
        for idx, item in enumerate(scenes):
            if isinstance(item, tuple) and len(item) >= 2:
                normalized.append((int(item[0]), str(item[1])))
            else:
                normalized.append((idx, str(item)))
        self._scenes = normalized

        multi_scene = len(normalized) > 1
        self.scene_quiet_label.setVisible(not multi_scene)
        self.scene_switch_btn.setVisible(multi_scene)

        self.scene_quiet_label.set_full_text(self._scene_label)
        self.scene_switch_btn.set_full_text(self._scene_label, suffix=" ▾")
        self._sync_header_density()

        self.scene_menu.clear()
        if multi_scene:
            for sc_idx, sc_text in normalized:
                act = self.scene_menu.addAction(
                    sc_text,
                    lambda _=False, i=sc_idx: self.sceneSwitchRequested.emit(i),
                )
                act.setCheckable(True)
                act.setChecked(sc_idx == current_index)
            self.scene_menu.addSeparator()
            self.scene_menu.addAction(
                event_icon("plus", 14),
                "Add another scene...",
                lambda: self.addSceneRequested.emit(),
            )

    def set_cast(
        self,
        cast_items: Sequence[Any],
        selected_actor_id: str,
        facing: int | None = None,
    ) -> None:
        """Retained for studio_page compatibility without rendering duplicate facing/cast buttons."""
        parsed: list[tuple[str, str, bool]] = []
        for item in cast_items:
            if isinstance(item, dict):
                aid = str(item.get("actor_id") or item.get("id") or "")
                name = str(item.get("name") or item.get("label") or aid)
                offstage = bool(item.get("offstage", False))
            elif isinstance(item, (tuple, list)) and len(item) >= 2:
                aid = str(item[0])
                name = str(item[1])
                offstage = bool(item[2]) if len(item) >= 3 else False
            else:
                aid = str(item)
                name = aid
                offstage = False
            if aid:
                parsed.append((aid, name, offstage))
        self._cast_items = parsed
        self._selected_actor_id = selected_actor_id or (parsed[0][0] if parsed else "$npc")
        self._selected_facing = facing

    def set_playback_state(
        self,
        playing: bool,
        step_idx: int,
        total_steps: int,
        speed: float = 1.0,
        *,
        camera_view: bool | None = None,
    ) -> None:
        self._playing = bool(playing)
        self._step_idx = max(0, int(step_idx))
        self._total_steps = max(0, int(total_steps))
        self._speed = float(speed)

        self.play_btn.setIcon(event_icon("pause" if self._playing else "play", 13))
        self.play_btn.setToolTip("Pause preview" if self._playing else "Play preview")
        shown_step = min(self._step_idx + 1, self._total_steps) if self._total_steps > 0 else 0
        self.step_menu_btn.setText(f"{shown_step} / {self._total_steps} ▾")

        for spd, act in self._speed_actions.items():
            with QSignalBlocker(act):
                act.setChecked(abs(spd - self._speed) < 0.05)

        if camera_view is not None:
            with QSignalBlocker(self.act_camera_view):
                self.act_camera_view.setChecked(bool(camera_view))

    def set_view_options(
        self,
        *,
        dialogue_overlay: bool | None = None,
        walkable_tiles: bool | None = None,
        camera_view: bool | None = None,
    ) -> None:
        if dialogue_overlay is not None:
            with QSignalBlocker(self.act_dialogue_overlay):
                self.act_dialogue_overlay.setChecked(bool(dialogue_overlay))
        if walkable_tiles is not None:
            with QSignalBlocker(self.act_walkable_tiles):
                self.act_walkable_tiles.setChecked(bool(walkable_tiles))
        if camera_view is not None:
            with QSignalBlocker(self.act_camera_view):
                self.act_camera_view.setChecked(bool(camera_view))

    def _on_speed_picked(self, speed: float) -> None:
        self._speed = speed
        self.speedSelected.emit(speed)
