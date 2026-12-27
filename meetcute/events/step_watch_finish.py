"""Step 5 — Watch & Finish (`WatchFinishStep`) for the 5-Step Guided Heart Events Studio.

Spacious 2-column Screening Room & Finish Line:
- Left (`56%`): Big Cinema Stage (`stage_slot`) with wooden dialogue overlay always ON,
  conditional floating Branch Testing pill (`Testing branch: "..." | Rewind to choice | Switch branch ▾`),
  and a clean `40px` Cinema Transport Bar (secondary cedar `Play from start` / `Pause`, `Prev`, `Next`,
  `Step 1 / N`, `Speed 1× ▾`, and `View through Stardew camera` toggle).
- Right (`44%`): ONE unambiguous Status Strip + clean 2-Tab Panel (`Ending & rewards` | `Check & test in Stardew`):
  1. Compact Health Check banner (`All checks passed` in soft sage, OR `N fixes needed` / `N suggestions`
     with a quiet `Ask AI to fix` action) — NEVER uses the ambiguous word "Ready"!
  2. ONE clean Publish Toggle (`Draft — hidden from export` vs `Included in mod`) synced with Row 2.
  3. ONLY ONE primary green CTA button on the entire Step 5 screen (`Include in mod` or `Export & install to Mods`).
  4. 2-tab panel where BOTH `Ending & rewards` and `Check & test in Stardew` fit cleanly above the fold at 760×820.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.event_assets import EventAssetPack, parse_event_assets
from meetcute_core.story import StoryEvent, event_game_id as compute_event_game_id, exported_mod_id
from meetcute_core.story_compiler import EventReadiness
from .aftermath_panel import AftermathPanel
from .icons import event_icon, event_icon_pixmap
from .smapi_bridge import SmapiTestCard
from ..skin import COLORS
from ..widgets import button, label


_TRANSPORT_ICON_CSS = (
    f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
    f"border: 1px solid {COLORS['cedar_button']}; border-radius: 5px; "
    f"padding: 0px 6px; min-height: 26px; min-width: 26px; "
    f"color: {COLORS['text']}; font-size: 11px; font-weight: 600; }}"
    f"QToolButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
    f"QToolButton:checked {{ border-image: none; background: {COLORS['gold_soft']}; "
    f"border: 1.5px solid {COLORS['cedar_dark']}; color: {COLORS['text']}; font-weight: 700; }}"
    f"QToolButton:disabled {{ border-image: none; background: {COLORS['page']}; border-color: {COLORS['rule']}; color: {COLORS['disabled']}; }}"
    "QToolButton::menu-indicator { image: none; width: 0px; }"
)

_SECONDARY_PLAY_CSS = (
    f"QPushButton {{ border-image: none; background: {COLORS['paper']}; "
    f"border: 1px solid {COLORS['cedar_button']}; border-radius: 6px; "
    f"padding: 2px 10px; min-height: 26px; min-width: 0px; "
    f"color: {COLORS['text']}; font-size: 12px; font-weight: 600; }}"
    f"QPushButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
    f"QPushButton:pressed {{ border-image: none; background: {COLORS['pressed']}; }}"
)

_PUBLISH_PILL_CSS = (
    f"QToolButton {{ border-image: none; background: {COLORS['page']}; "
    f"border: 1px solid {COLORS['rule']}; border-radius: 5px; "
    f"padding: 3px 6px; min-height: 24px; min-width: 0px; "
    f"color: {COLORS['muted']}; font-size: 11px; font-weight: 600; }}"
    f"QToolButton:hover {{ background: {COLORS['hover']}; color: {COLORS['text']}; }}"
    f"QToolButton:checked {{ background: {COLORS['gold_soft']}; "
    f"border: 1.5px solid {COLORS['cedar_dark']}; color: {COLORS['text']}; font-weight: 700; }}"
)

_TAB_BTN_CSS = (
    f"QToolButton {{ border-image: none; background: {COLORS['highlight']}; "
    f"border: 1px solid {COLORS['rule']}; border-radius: 6px; "
    f"padding: 4px 8px; min-height: 26px; min-width: 0px; "
    f"color: {COLORS['muted']}; font-size: 11px; font-weight: 600; }}"
    f"QToolButton:hover {{ background: {COLORS['hover']}; color: {COLORS['text']}; }}"
    f"QToolButton:checked {{ background: {COLORS['paper']}; "
    f"border: 1.5px solid {COLORS['cedar_dark']}; color: {COLORS['text']}; font-weight: 700; }}"
)

_QUIET_FIX_CSS = (
    f"QPushButton {{ border-image: none; background: {COLORS['paper']}; "
    f"border: 1px solid {COLORS['cedar_button']}; border-radius: 5px; "
    f"padding: 3px 9px; min-height: 22px; min-width: 0px; "
    f"font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
    f"QPushButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
)

_CARD_STYLE = (
    f"QFrame#finishCard {{ background: {COLORS['paper']}; "
    f"border: 1px solid {COLORS['rule']}; border-radius: 8px; }}"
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


def _resolve_mods_folder(game_root: Path | str | None) -> Path | None:
    if not game_root:
        return None
    root = Path(game_root)
    for candidate in (root / "Mods", root.parent / "Mods"):
        if candidate.is_dir():
            return candidate
    return None


def _attach_life_rules(character: dict[str, Any], life_rules: list[dict[str, Any]] | None) -> dict[str, Any]:
    if not life_rules or character.get("life"):
        return character
    grouped: dict[str, list[dict[str, Any]]] = {"dialogues": [], "routines": [], "spouse_dialogue": []}
    for rule in life_rules:
        if not isinstance(rule, dict):
            continue
        kind = str(rule.get("kind") or "dialogues")
        if kind in grouped:
            grouped[kind].append(rule)
    enriched = dict(character)
    enriched["life"] = grouped
    return enriched


class _AutoElideLabel(QLabel):
    """Single-line label that always elides against its own post-layout width."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._full_text = text
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def set_full_text(self, text: str, *, tooltip: str | None = None) -> None:
        self._full_text = text
        self.setToolTip(text if tooltip is None else tooltip)
        self._sync_elide()

    def _sync_elide(self) -> None:
        avail = max(40, self.width() - 4) if self.width() > 0 else 240
        elided = self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight, avail)
        super().setText(elided)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_elide()


def _padded_icon(name: str, size: int = 13, pad_right: int = 4) -> QIcon:
    pix = event_icon_pixmap(name, size)
    if pix.isNull():
        return event_icon(name, size)
    dpr = max(1.0, float(pix.devicePixelRatio()))
    canvas = QPixmap(int((size + pad_right) * dpr), int(size * dpr))
    canvas.setDevicePixelRatio(dpr)
    canvas.fill(Qt.GlobalColor.transparent)
    p = QPainter(canvas)
    p.drawPixmap(0, 0, pix)
    p.end()
    return QIcon(canvas)


class WatchFinishStep(QWidget):
    """Step 5: Screening Room cinema playback + unified Publish Status + 2-Tab Ending/Test Panel."""

    playFromStartRequested = Signal()
    playPauseRequested = Signal()
    prevStepRequested = Signal()
    nextStepRequested = Signal()
    speedSelected = Signal(float)
    cameraViewToggled = Signal(bool)
    rewindChoiceRequested = Signal()
    switchBranchRequested = Signal(int)
    statusToggled = Signal(str)
    fixRequested = Signal(object)
    exportAndInstallRequested = Signal()
    openModsFolderRequested = Signal()
    askAiFixRequested = Signal()
    askAiEndingRequested = Signal()
    activeTabChanged = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("watchFinishStep")
        self.setAccessibleName("Step 5: Watch and finish screening room")

        self._loading = False
        self._layout_mode: str = ""
        self._playing: bool = False
        self._step_idx: int = 0
        self._total_steps: int = 0
        self._speed: float = 1.0
        self._camera_view: bool = False
        self._branch_label: str | None = None
        self._transport_density: str = "wide"
        self._readiness: EventReadiness = EventReadiness(level="ready")
        self._publish_status: str = "draft"
        self._active_tab: str = "ending"
        self._fix_buttons: list[QPushButton] = []

        self._build_ui()
        self.set_layout_mode("wide")

    def _build_ui(self) -> None:
        self.setStyleSheet(f"QWidget#watchFinishStep {{ background: {COLORS['page']}; }}")
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(8)
        self.splitter.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.splitter.setStyleSheet("QSplitter::handle { background: transparent; }")
        root.addWidget(self.splitter, 1)

        self.cinema_card = self._build_cinema_stage()
        self.finish_panel = self._build_finish_column()

        self.splitter.addWidget(self.cinema_card)
        self.splitter.addWidget(self.finish_panel)
        self.splitter.setStretchFactor(0, 54)
        self.splitter.setStretchFactor(1, 46)

    def _build_cinema_stage(self) -> QFrame:
        card = QFrame()
        card.setObjectName("cinemaStageCard")
        card.setMinimumWidth(290)
        card.setStyleSheet(
            f"QFrame#cinemaStageCard {{ background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 8px; }}"
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # Shared live StageCanvas mount slot (wooden dialogue overlay ALWAYS ON in Step 5)
        self.stage_host = QWidget()
        self.stage_host.setObjectName("watchStageSlotHost")
        self.stage_host.setMinimumHeight(260)
        self.stage_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.stage_slot = QVBoxLayout(self.stage_host)
        self.stage_slot.setContentsMargins(0, 0, 0, 0)
        self.stage_slot.setSpacing(0)
        lay.addWidget(self.stage_host, 1)

        # Floating Branch Testing Pill Bar (auto-appears when playback enters a choice branch)
        self.branch_pill_host = QFrame()
        self.branch_pill_host.setObjectName("cinemaBranchPillHost")
        self.branch_pill_host.setStyleSheet(
            f"QFrame#cinemaBranchPillHost {{ background: {COLORS['highlight']}; "
            f"border-top: 1px solid {COLORS['rule']}; }}"
        )
        bph = QHBoxLayout(self.branch_pill_host)
        bph.setContentsMargins(8, 5, 8, 5)
        bph.setSpacing(0)

        self.branch_pill = QFrame()
        self.branch_pill.setObjectName("cinemaBranchPill")
        self.branch_pill.setStyleSheet(
            f"QFrame#cinemaBranchPill {{ background: {COLORS['gold_soft']}; "
            f"border: 1px solid {COLORS['gold_rule']}; border-radius: 14px; }}"
        )
        bpl = QHBoxLayout(self.branch_pill)
        bpl.setContentsMargins(10, 3, 6, 3)
        bpl.setSpacing(6)

        self.branch_pill_label = _AutoElideLabel("")
        self.branch_pill_label.setStyleSheet(
            f"color: {COLORS['gold_ink']}; font-size: 11px; font-weight: 700; background: transparent;"
        )
        bpl.addWidget(self.branch_pill_label, 1)

        pill_btn_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['gold_rule']}; border-radius: 10px; "
            f"padding: 1px 8px; min-height: 20px; min-width: 0px; "
            f"color: {COLORS['text']}; font-size: 11px; font-weight: 600; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
            "QToolButton::menu-indicator { image: none; width: 0px; }"
        )

        self.rewind_choice_btn = QToolButton()
        self.rewind_choice_btn.setText("Rewind to choice")
        self.rewind_choice_btn.setIcon(event_icon("rewind", 12))
        self.rewind_choice_btn.setIconSize(QSize(12, 12))
        self.rewind_choice_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.rewind_choice_btn.setStyleSheet(pill_btn_css)
        self.rewind_choice_btn.setAccessibleName("Rewind playback back to the choice prompt")
        self.rewind_choice_btn.clicked.connect(lambda _=False: self.rewindChoiceRequested.emit())
        bpl.addWidget(self.rewind_choice_btn)

        self.switch_branch_btn = QToolButton()
        self.switch_branch_btn.setText("Switch branch ▾")
        self.switch_branch_btn.setStyleSheet(pill_btn_css)
        self.switch_branch_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.switch_branch_btn.setAccessibleName("Switch to a different choice branch")
        self.switch_branch_menu = QMenu(self.switch_branch_btn)
        self.switch_branch_btn.setMenu(self.switch_branch_menu)
        bpl.addWidget(self.switch_branch_btn)

        bph.addWidget(self.branch_pill)
        self.branch_pill_host.setVisible(False)
        lay.addWidget(self.branch_pill_host)

        # Clean Cinema Transport Bar (40px) right below the stage — secondary cedar Play button
        self.transport_bar = QFrame()
        self.transport_bar.setObjectName("cinemaTransportBar")
        self.transport_bar.setFixedHeight(40)
        self.transport_bar.setStyleSheet(
            f"QFrame#cinemaTransportBar {{ background: {COLORS['highlight']}; "
            f"border-top: 1px solid {COLORS['rule']}; "
            f"border-bottom-left-radius: 7px; border-bottom-right-radius: 7px; }}"
            "QFrame#cinemaTransportBar QToolButton::menu-indicator { image: none; width: 0px; }"
        )
        tl = QHBoxLayout(self.transport_bar)
        tl.setContentsMargins(6, 5, 6, 5)
        tl.setSpacing(4)

        self.play_start_btn = QPushButton("Play from start")
        self.play_start_btn.setIcon(event_icon("play", 13))
        self.play_start_btn.setIconSize(QSize(13, 13))
        self.play_start_btn.setFixedHeight(28)
        self.play_start_btn.setStyleSheet(_SECONDARY_PLAY_CSS)
        self.play_start_btn.setToolTip("Play this event from the opening moment")
        self.play_start_btn.setAccessibleName("Play from start")
        self.play_start_btn.clicked.connect(self._on_primary_play_clicked)
        tl.addWidget(self.play_start_btn)

        self.prev_btn = QToolButton()
        self.prev_btn.setIcon(event_icon("prev", 13))
        self.prev_btn.setIconSize(QSize(13, 13))
        self.prev_btn.setFixedSize(26, 28)
        self.prev_btn.setStyleSheet(_TRANSPORT_ICON_CSS)
        self.prev_btn.setToolTip("Previous step")
        self.prev_btn.setAccessibleName("Previous step")
        self.prev_btn.clicked.connect(lambda _=False: self.prevStepRequested.emit())
        tl.addWidget(self.prev_btn)

        self.next_btn = QToolButton()
        self.next_btn.setIcon(event_icon("next", 13))
        self.next_btn.setIconSize(QSize(13, 13))
        self.next_btn.setFixedSize(26, 28)
        self.next_btn.setStyleSheet(_TRANSPORT_ICON_CSS)
        self.next_btn.setToolTip("Next step")
        self.next_btn.setAccessibleName("Next step")
        self.next_btn.clicked.connect(lambda _=False: self.nextStepRequested.emit())
        tl.addWidget(self.next_btn)

        self.step_label = QLabel("Step 0 / 0")
        self.step_label.setTextFormat(Qt.TextFormat.PlainText)
        self.step_label.setStyleSheet(
            f"color: {COLORS['muted']}; font-size: 11px; font-weight: 600; padding: 0px 3px;"
        )
        tl.addWidget(self.step_label)

        tl.addStretch(1)

        self.speed_btn = QToolButton()
        self.speed_btn.setText("Speed 1× ▾")
        self.speed_btn.setFixedHeight(28)
        self.speed_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.speed_btn.setStyleSheet(_TRANSPORT_ICON_CSS)
        self.speed_btn.setToolTip("Playback speed")
        self.speed_btn.setAccessibleName("Playback speed")
        self.speed_menu = QMenu(self.speed_btn)
        self._speed_group = QActionGroup(self)
        self._speed_group.setExclusive(True)
        self._speed_actions: dict[float, QAction] = {}
        for spd in (0.5, 1.0, 2.0):
            act = self.speed_menu.addAction(f"Speed {spd:g}×", lambda _=False, s=spd: self._on_speed_picked(s))
            act.setCheckable(True)
            act.setChecked(spd == 1.0)
            self._speed_group.addAction(act)
            self._speed_actions[spd] = act
        self.speed_menu.addSeparator()
        self.speed_menu.addAction(
            event_icon("play", 13),
            "Play / Pause from current step",
            lambda: self.playPauseRequested.emit(),
        )
        self.speed_btn.setMenu(self.speed_menu)
        tl.addWidget(self.speed_btn)

        self.camera_view_btn = QToolButton()
        self.camera_view_btn.setText("View through Stardew camera")
        self.camera_view_btn.setIcon(_padded_icon("camera", 13, pad_right=4))
        self.camera_view_btn.setIconSize(QSize(17, 13))
        self.camera_view_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.camera_view_btn.setCheckable(True)
        self.camera_view_btn.setFixedHeight(28)
        self.camera_view_btn.setStyleSheet(_TRANSPORT_ICON_CSS)
        self.camera_view_btn.setToolTip("Toggle exact Stardew Valley 16:9 camera framing")
        self.camera_view_btn.setAccessibleName("View through Stardew camera")
        self.camera_view_btn.toggled.connect(self._on_camera_view_toggled)
        tl.addWidget(self.camera_view_btn)

        lay.addWidget(self.transport_bar)
        return card

    def _build_finish_column(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("watchFinishPanel")
        panel.setMinimumWidth(260)
        panel.setStyleSheet(f"QWidget#watchFinishPanel {{ background: {COLORS['page']}; }}")
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # 1. Unified Status Header Card (Health Check + Publish Toggle; footer owns the 1 primary green CTA!)
        self.readiness_card = QFrame()
        self.readiness_card.setObjectName("finishCard")
        self.readiness_card.setStyleSheet(_CARD_STYLE)
        sl = QVBoxLayout(self.readiness_card)
        sl.setContentsMargins(8, 6, 8, 6)
        sl.setSpacing(5)

        # Health Check Banner (NEVER uses the word "Ready"!)
        self.health_banner = QFrame()
        self.health_banner.setObjectName("watchHealthBanner")
        hb_lay = QHBoxLayout(self.health_banner)
        hb_lay.setContentsMargins(8, 4, 8, 4)
        hb_lay.setSpacing(6)

        self.health_icon = QLabel()
        self.health_icon.setFixedSize(14, 14)
        hb_lay.addWidget(self.health_icon)

        self.health_label = QLabel("All checks passed")
        self.health_label.setTextFormat(Qt.TextFormat.PlainText)
        self.health_label.setWordWrap(True)
        hb_lay.addWidget(self.health_label, 1)

        self.ask_ai_fix_btn = QToolButton()
        self.ask_ai_fix_btn.setText("Ask AI to fix")
        self.ask_ai_fix_btn.setIcon(event_icon("sparkle", 12))
        self.ask_ai_fix_btn.setIconSize(QSize(12, 12))
        self.ask_ai_fix_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.ask_ai_fix_btn.setAccessibleName("Ask AI Designer to fix event issues")
        self.ask_ai_fix_btn.setStyleSheet(
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['warning_rule']}; border-radius: 4px; "
            f"padding: 2px 7px; min-height: 20px; min-width: 0px; "
            f"font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
            f"QToolButton:hover {{ background: {COLORS['gold_soft']}; border-color: {COLORS['cedar_dark']}; }}"
        )
        self.ask_ai_fix_btn.setVisible(False)
        self.ask_ai_fix_btn.clicked.connect(self.askAiFixRequested.emit)
        hb_lay.addWidget(self.ask_ai_fix_btn)
        sl.addWidget(self.health_banner)

        # ONE Clean Publish Toggle (Draft — hidden from export | Included in mod)
        pub_row = QHBoxLayout()
        pub_row.setContentsMargins(0, 0, 0, 0)
        pub_row.setSpacing(4)

        self.publish_group = QButtonGroup(self)
        self.draft_status_btn = QToolButton()
        self.draft_status_btn.setText("Draft — hidden from export")
        self.draft_status_btn.setCheckable(True)
        self.draft_status_btn.setChecked(True)
        self.draft_status_btn.setStyleSheet(_PUBLISH_PILL_CSS)
        self.draft_status_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.draft_status_btn.setAccessibleName("Keep this event as Draft, hidden from export")
        self.draft_status_btn.clicked.connect(lambda _=False: self._set_publish_status_from_ui("draft"))

        self.included_status_btn = QToolButton()
        self.included_status_btn.setText("Included in mod")
        self.included_status_btn.setCheckable(True)
        self.included_status_btn.setStyleSheet(_PUBLISH_PILL_CSS)
        self.included_status_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.included_status_btn.setAccessibleName("Include this event in exported mod")
        self.included_status_btn.clicked.connect(lambda _=False: self._set_publish_status_from_ui("ready"))

        self.publish_group.addButton(self.draft_status_btn)
        self.publish_group.addButton(self.included_status_btn)
        pub_row.addWidget(self.draft_status_btn, 3)
        pub_row.addWidget(self.included_status_btn, 2)
        sl.addLayout(pub_row)

        # Synced hidden QCheckBox retained for callers/tests reading export_toggle
        self.export_toggle = QCheckBox("Include this event in exported mod", self)
        self.export_toggle.setVisible(False)
        self.export_toggle.toggled.connect(self._on_status_toggled)

        # Wizard footer owns the single primary green CTA on Step 5 (zero duplicate green CTA inside WatchFinishStep!)
        self.primary_finish_btn = None
        root.addWidget(self.readiness_card)

        # 2. Clean 2-Tab Bar (Ending & rewards | Check & test in Stardew)
        tab_row = QHBoxLayout()
        tab_row.setContentsMargins(0, 0, 0, 0)
        tab_row.setSpacing(6)
        self.tab_group = QButtonGroup(self)

        self.ending_tab_btn = QToolButton()
        self.ending_tab_btn.setText("Ending && rewards")
        self.ending_tab_btn.setCheckable(True)
        self.ending_tab_btn.setChecked(True)
        self.ending_tab_btn.setStyleSheet(_TAB_BTN_CSS)
        self.ending_tab_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.ending_tab_btn.setAccessibleName("Ending and rewards tab")
        self.ending_tab_btn.clicked.connect(lambda _=False: self.set_active_tab("ending", emit=True))

        self.test_tab_btn = QToolButton()
        self.test_tab_btn.setText("Check && test in Stardew")
        self.test_tab_btn.setCheckable(True)
        self.test_tab_btn.setStyleSheet(_TAB_BTN_CSS)
        self.test_tab_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.test_tab_btn.setAccessibleName("Check and test in Stardew tab")
        self.test_tab_btn.clicked.connect(lambda _=False: self.set_active_tab("test", emit=True))

        self.tab_group.addButton(self.ending_tab_btn)
        self.tab_group.addButton(self.test_tab_btn)
        tab_row.addWidget(self.ending_tab_btn, 1)
        tab_row.addWidget(self.test_tab_btn, 1)
        root.addLayout(tab_row)

        # 3. 2-Tab Content Stack (BOTH fit cleanly above the fold at 760×820!)
        self.tab_stack = QStackedWidget()
        root.addWidget(self.tab_stack, 1)

        # Tab 0: Ending & rewards
        self.ending_tab_scroll = QScrollArea()
        self.ending_tab_scroll.setObjectName("watchEndingScroll")
        self.ending_tab_scroll.setWidgetResizable(True)
        self.ending_tab_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.ending_tab_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.ending_tab_scroll.setStyleSheet(f"QScrollArea#watchEndingScroll {{ background: {COLORS['page']}; }}")

        ending_body = QWidget()
        ending_body.setObjectName("watchEndingBody")
        ending_body.setStyleSheet(f"QWidget#watchEndingBody {{ background: {COLORS['page']}; }}")
        eb_lay = QVBoxLayout(ending_body)
        eb_lay.setContentsMargins(0, 0, 2, 10)
        eb_lay.setSpacing(8)

        self.ending_card = QFrame()
        self.ending_card.setObjectName("endingSectionCard")
        self.ending_card.setStyleSheet("QFrame#endingSectionCard { background: transparent; border: none; }")
        el = QVBoxLayout(self.ending_card)
        el.setContentsMargins(0, 0, 0, 0)
        el.setSpacing(6)

        self.aftermath_panel = AftermathPanel(embedded=True)
        if hasattr(self.aftermath_panel, "heading_label"):
            self.aftermath_panel.heading_label.setVisible(False)
        if hasattr(self.aftermath_panel, "heading_icon"):
            self.aftermath_panel.heading_icon.setVisible(False)
        self.aftermath_panel.askAiEndingRequested.connect(self.askAiEndingRequested.emit)
        el.addWidget(self.aftermath_panel)
        eb_lay.addWidget(self.ending_card)
        eb_lay.addStretch()
        self.ending_tab_scroll.setWidget(ending_body)
        self.tab_stack.addWidget(self.ending_tab_scroll)

        # Tab 1: Check & test in Stardew
        self.test_tab_scroll = QScrollArea()
        self.test_tab_scroll.setObjectName("watchTestScroll")
        self.test_tab_scroll.setWidgetResizable(True)
        self.test_tab_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.test_tab_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.test_tab_scroll.setStyleSheet(f"QScrollArea#watchTestScroll {{ background: {COLORS['page']}; }}")

        test_body = QWidget()
        test_body.setObjectName("watchTestBody")
        test_body.setStyleSheet(f"QWidget#watchTestBody {{ background: {COLORS['page']}; }}")
        tb_lay = QVBoxLayout(test_body)
        tb_lay.setContentsMargins(0, 0, 2, 6)
        tb_lay.setSpacing(6)

        self.readiness_issues_host = QWidget()
        self.readiness_issues_layout = QVBoxLayout(self.readiness_issues_host)
        self.readiness_issues_layout.setContentsMargins(0, 0, 0, 0)
        self.readiness_issues_layout.setSpacing(5)
        self.readiness_issues_host.setVisible(False)
        tb_lay.addWidget(self.readiness_issues_host)

        self.smapi_outer_card = QFrame()
        self.smapi_outer_card.setObjectName("finishCard")
        self.smapi_outer_card.setStyleSheet(_CARD_STYLE)
        sml = QVBoxLayout(self.smapi_outer_card)
        sml.setContentsMargins(8, 7, 8, 7)
        sml.setSpacing(4)

        self.smapi_card = SmapiTestCard(show_readiness_row=False)
        self.smapi_card.setStyleSheet("QFrame#smapiTestCard { background: transparent; border: none; }")
        smapi_lay = self.smapi_card.layout()
        if smapi_lay is not None:
            smapi_lay.setContentsMargins(0, 0, 0, 0)
        self.smapi_card.exportInstallRequested.connect(self.exportAndInstallRequested.emit)
        self.smapi_card.openModsFolderRequested.connect(self.openModsFolderRequested.emit)
        sml.addWidget(self.smapi_card)
        tb_lay.addWidget(self.smapi_outer_card)
        tb_lay.addStretch()
        self.test_tab_scroll.setWidget(test_body)
        self.tab_stack.addWidget(self.test_tab_scroll)

        # Compatibility alias pointing to active scroll area
        self.finish_scroll = self.ending_tab_scroll
        self._apply_status_visuals()
        return panel

    def active_tab(self) -> str:
        return self._active_tab

    def set_active_tab(self, tab: str, *, emit: bool = False) -> None:
        normalized = "test" if tab == "test" else "ending"
        self._active_tab = normalized
        is_ending = normalized == "ending"
        with QSignalBlocker(self.ending_tab_btn), QSignalBlocker(self.test_tab_btn):
            self.ending_tab_btn.setChecked(is_ending)
            self.test_tab_btn.setChecked(not is_ending)
        self.tab_stack.setCurrentIndex(0 if is_ending else 1)
        self.finish_scroll = self.ending_tab_scroll if is_ending else self.test_tab_scroll
        if emit and not self._loading:
            self.activeTabChanged.emit(normalized)

    def set_layout_mode(self, mode: str) -> None:
        normalized = mode if mode in ("wide", "medium", "compact") else "wide"
        if normalized == self._layout_mode:
            self._apply_splitter_ratios()
            return
        self._layout_mode = normalized
        if normalized == "compact":
            self.splitter.setOrientation(Qt.Orientation.Vertical)
            self.stage_host.setMinimumHeight(148)
            self.cinema_card.setMaximumHeight(196)
            self.splitter.setStretchFactor(0, 30)
            self.splitter.setStretchFactor(1, 70)
        else:
            self.splitter.setOrientation(Qt.Orientation.Horizontal)
            self.stage_host.setMinimumHeight(240)
            self.cinema_card.setMaximumHeight(16777215)
            if normalized == "medium":
                self.splitter.setStretchFactor(0, 50)
                self.splitter.setStretchFactor(1, 50)
            else:
                self.splitter.setStretchFactor(0, 54)
                self.splitter.setStretchFactor(1, 46)
        self._apply_splitter_ratios()
        self._sync_transport_density()

    def _apply_splitter_ratios(self) -> None:
        if self._layout_mode == "compact":
            avail_h = max(460, self.height() - 16)
            h0 = min(194, max(176, int(round(avail_h * 0.30))))
            self.splitter.setSizes([h0, max(350, avail_h - h0)])
        elif self._layout_mode == "medium":
            avail_w = max(640, self.width() - 24)
            w0 = int(round(avail_w * 0.50))
            self.splitter.setSizes([w0, max(310, avail_w - w0)])
        else:
            avail_w = max(640, self.width() - 24)
            w0 = int(round(avail_w * 0.54))
            self.splitter.setSizes([w0, max(280, avail_w - w0)])

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.width() > 0:
            target = "compact" if self.width() < 700 else ("medium" if self.width() < 1040 else "wide")
            if target != self._layout_mode:
                self.set_layout_mode(target)
            else:
                self._apply_splitter_ratios()
        self._sync_transport_density()

    def _sync_transport_density(self) -> None:
        bar_w = self.cinema_card.width() or int(self.width() * 0.54)
        if 0 < bar_w < 510:
            self._transport_density = "compact"
        elif 0 < bar_w < 620:
            self._transport_density = "medium"
        else:
            self._transport_density = "wide"
        self._refresh_transport_labels()

    def _refresh_transport_labels(self) -> None:
        is_compact = self._transport_density == "compact"
        is_wide = self._transport_density == "wide"

        if self._playing:
            self.play_start_btn.setText("Pause")
            self.play_start_btn.setIcon(event_icon("pause", 13))
            self.play_start_btn.setToolTip("Pause cinema playback")
        else:
            self.play_start_btn.setText("Play" if is_compact else "Play from start")
            self.play_start_btn.setIcon(event_icon("play", 13))
            self.play_start_btn.setToolTip("Play this event from the opening moment")

        shown = min(self._step_idx + 1, self._total_steps) if self._total_steps > 0 else 0
        if is_compact:
            self.step_label.setText(f"{shown} / {self._total_steps}")
            self.speed_btn.setText(f"{self._speed:g}× ▾")
            self.camera_view_btn.setText("Camera")
            self.rewind_choice_btn.setText("Rewind")
            self.switch_branch_btn.setText("Switch ▾")
        elif is_wide:
            self.step_label.setText(f"Step {shown} / {self._total_steps}")
            self.speed_btn.setText(f"Speed {self._speed:g}× ▾")
            self.camera_view_btn.setText("View through Stardew camera")
            self.rewind_choice_btn.setText("Rewind to choice")
            self.switch_branch_btn.setText("Switch branch ▾")
        else:
            self.step_label.setText(f"Step {shown} / {self._total_steps}")
            self.speed_btn.setText(f"{self._speed:g}× ▾")
            self.camera_view_btn.setText("View through Stardew camera")
            self.rewind_choice_btn.setText("Rewind to choice")
            self.switch_branch_btn.setText("Switch branch ▾")

        if self._branch_label:
            full = f'Testing branch: "{self._branch_label}"'
            short = f'Branch: "{self._branch_label}"'
            self.branch_pill_label.set_full_text(short if is_compact else full, tooltip=full)

    def load_event(
        self,
        event: StoryEvent,
        readiness: EventReadiness,
        *,
        mod_id: str = "",
        event_game_id: str = "",
        project_document: dict[str, Any] | None = None,
        project_file: Path | str | None = None,
        game_root: Path | str | None = None,
        life_rules: list[dict[str, Any]] | None = None,
        assets: EventAssetPack | None = None,
        character: dict[str, Any] | None = None,
        world: dict[str, Any] | None = None,
        last_installed_text: str = "",
        log_path: Path | str | None = None,
    ) -> None:
        self._loading = True
        try:
            doc = project_document if isinstance(project_document, dict) else {}
            char = dict(character) if character is not None else dict(doc.get("character") or {})
            char = _attach_life_rules(char, life_rules)
            wld = dict(world) if world is not None else dict(doc.get("world") or {})
            pack = assets if assets is not None else parse_event_assets(doc.get("event_assets"))
            npc_name = str(char.get("name") or "")

            self.aftermath_panel.load_event_aftermath(event, character=char, world=wld, npc_name=npc_name)
            self.set_readiness(readiness, status=event.status)

            mods_dir = _resolve_mods_folder(game_root)
            if mods_dir is not None:
                self.smapi_card.set_mods_folder(mods_dir)

            resolved_mod_id = mod_id or exported_mod_id(char)
            resolved_game_id = (
                event_game_id
                or compute_event_game_id(event, char).replace("{{ModId}}", resolved_mod_id)
            )
            self.smapi_card.set_event_context(
                event,
                character=char,
                assets=pack,
                world=wld,
                readiness=readiness,
                last_installed_text=last_installed_text,
                log_path=log_path,
                mod_id=resolved_mod_id,
                event_game_id_override=resolved_game_id,
            )

            # Auto-surface the Test/Fixes tab when blocking issues need immediate attention
            if readiness.level == "blocked":
                self.set_active_tab("test", emit=False)
            else:
                self.set_active_tab("ending", emit=False)
        finally:
            self._loading = False

    def set_readiness(self, readiness: EventReadiness, *, status: str | None = None) -> None:
        was_loading = self._loading
        self._loading = True
        try:
            self._readiness = readiness
            if status is not None:
                self._publish_status = "ready" if status == "ready" else "draft"
                with QSignalBlocker(self.export_toggle):
                    self.export_toggle.setChecked(self._publish_status == "ready")
            self._apply_status_visuals()
            self._rebuild_readiness_issues()
        finally:
            self._loading = was_loading

    def _apply_status_visuals(self) -> None:
        is_included = self._publish_status == "ready"
        with QSignalBlocker(self.draft_status_btn), QSignalBlocker(self.included_status_btn):
            self.draft_status_btn.setChecked(not is_included)
            self.included_status_btn.setChecked(is_included)

        err_n = len(self._readiness.errors)
        warn_n = len(self._readiness.warnings)
        total_issues = len(self._readiness.issues)

        if self._readiness.level == "blocked":
            self.health_banner.setStyleSheet(
                f"QFrame#watchHealthBanner {{ background: {COLORS['danger_soft']}; "
                f"border: 1px solid {COLORS['danger_rule']}; border-radius: 6px; }}"
            )
            self.health_icon.setPixmap(event_icon_pixmap("error", 14, tone="accent"))
            self.health_label.setText(f"{err_n} fix{'es' if err_n != 1 else ''} needed")
            self.health_label.setStyleSheet(f"color: {COLORS['accent_text']}; font-size: 12px; font-weight: 700; background: transparent;")
            self.ask_ai_fix_btn.setVisible(True)
        elif self._readiness.level == "warnings":
            self.health_banner.setStyleSheet(
                f"QFrame#watchHealthBanner {{ background: {COLORS['warning_soft']}; "
                f"border: 1px solid {COLORS['warning_rule']}; border-radius: 6px; }}"
            )
            self.health_icon.setPixmap(event_icon_pixmap("warning", 14, tone="warning"))
            self.health_label.setText(f"{warn_n} suggestion{'s' if warn_n != 1 else ''}")
            self.health_label.setStyleSheet(f"color: {COLORS['warning']}; font-size: 12px; font-weight: 700; background: transparent;")
            self.ask_ai_fix_btn.setVisible(True)
        else:
            self.health_banner.setStyleSheet(
                f"QFrame#watchHealthBanner {{ background: {COLORS['success_soft']}; "
                f"border: 1px solid {COLORS['success_rule']}; border-radius: 6px; }}"
            )
            self.health_icon.setPixmap(event_icon_pixmap("check", 14, tone="success"))
            self.health_label.setText("All checks passed")
            self.health_label.setStyleSheet(f"color: {COLORS['success']}; font-size: 12px; font-weight: 700; background: transparent;")
            self.ask_ai_fix_btn.setVisible(False)

        if total_issues > 0:
            self.test_tab_btn.setText(f"Check && test · {total_issues}")
        else:
            self.test_tab_btn.setText("Check && test in Stardew")

    def fix_buttons(self) -> list[QPushButton]:
        return list(self._fix_buttons)

    def _rebuild_readiness_issues(self) -> None:
        self._fix_buttons.clear()
        _clear_layout(self.readiness_issues_layout)

        has_issues = bool(self._readiness.issues)
        self.readiness_issues_host.setVisible(has_issues)
        if not has_issues:
            return

        for issue in self._readiness.issues:
            card = QFrame()
            card.setObjectName("readinessIssueCard")
            if issue.level == "error":
                bg, border, icon_name, tone = COLORS["danger_soft"], COLORS["danger_rule"], "error", "accent"
            elif issue.level == "warning":
                bg, border, icon_name, tone = COLORS["warning_soft"], COLORS["warning_rule"], "warning", "warning"
            else:
                bg, border, icon_name, tone = COLORS["gold_soft"], COLORS["gold_rule"], "info", "default"
            card.setStyleSheet(
                f"QFrame#readinessIssueCard {{ background: {bg}; border: 1px solid {border}; border-radius: 6px; }}"
            )
            cl = QVBoxLayout(card)
            cl.setContentsMargins(8, 6, 8, 6)
            cl.setSpacing(4)

            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            icon_lbl = QLabel()
            icon_lbl.setFixedSize(14, 14)
            icon_lbl.setPixmap(event_icon_pixmap(icon_name, 14, tone=tone))
            row.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignTop)
            msg = label(issue.message, None, True)
            row.addWidget(msg, 1)
            cl.addLayout(row)

            if issue.fix_action is not None:
                btn_row = QHBoxLayout()
                btn_row.setContentsMargins(0, 0, 0, 0)
                fix_btn = button(
                    issue.fix_action.label.replace("&", "&&"),
                    lambda _=False, fa=issue.fix_action: self.fixRequested.emit(fa),
                )
                fix_btn.setStyleSheet(_QUIET_FIX_CSS)
                fix_btn.setMinimumWidth(0)
                fix_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
                fix_btn.setAccessibleName(f"Fix: {issue.fix_action.label}")
                self._fix_buttons.append(fix_btn)
                btn_row.addWidget(fix_btn)
                btn_row.addStretch(1)
                cl.addLayout(btn_row)

            self.readiness_issues_layout.addWidget(card)

    def set_playback_state(
        self,
        playing: bool,
        step_idx: int,
        total_steps: int,
        speed: float = 1.0,
        camera_view: bool = False,
        branch_label: str | None = None,
        *,
        branch_options: Sequence[tuple[int, str]] | Sequence[str] | None = None,
    ) -> None:
        self._playing = bool(playing)
        self._step_idx = max(0, int(step_idx))
        self._total_steps = max(0, int(total_steps))
        self._speed = float(speed)
        self._camera_view = bool(camera_view)
        self._branch_label = branch_label or None

        for spd, act in self._speed_actions.items():
            with QSignalBlocker(act):
                act.setChecked(abs(spd - self._speed) < 0.05)

        with QSignalBlocker(self.camera_view_btn):
            self.camera_view_btn.setChecked(self._camera_view)

        in_branch = bool(self._branch_label)
        self.branch_pill_host.setVisible(in_branch)

        if branch_options is not None:
            self.switch_branch_menu.clear()
            parsed_opts: list[tuple[int, str]] = []
            for idx, item in enumerate(branch_options):
                if isinstance(item, tuple) and len(item) >= 2:
                    parsed_opts.append((int(item[0]), str(item[1])))
                else:
                    parsed_opts.append((idx, str(item)))
            for opt_idx, opt_text in parsed_opts:
                self.switch_branch_menu.addAction(
                    opt_text,
                    lambda _=False, oi=opt_idx: self.switchBranchRequested.emit(oi),
                )
            self.switch_branch_btn.setVisible(bool(parsed_opts))
        else:
            self.switch_branch_btn.setVisible(in_branch)

        self._refresh_transport_labels()

    def _on_primary_play_clicked(self) -> None:
        if self._playing:
            self.playPauseRequested.emit()
        else:
            self.playFromStartRequested.emit()

    def _on_speed_picked(self, speed: float) -> None:
        self._speed = speed
        self._refresh_transport_labels()
        self.speedSelected.emit(speed)

    def _on_camera_view_toggled(self, checked: bool) -> None:
        self._camera_view = bool(checked)
        self.cameraViewToggled.emit(self._camera_view)

    def _set_publish_status_from_ui(self, status: str) -> None:
        normalized = "ready" if status == "ready" else "draft"
        if normalized == self._publish_status:
            self._apply_status_visuals()
            return
        self._publish_status = normalized
        with QSignalBlocker(self.export_toggle):
            self.export_toggle.setChecked(normalized == "ready")
        self._apply_status_visuals()
        if not self._loading:
            self.statusToggled.emit(normalized)

    def _on_status_toggled(self, checked: bool) -> None:
        if not self._loading:
            self._set_publish_status_from_ui("ready" if checked else "draft")

    def _on_primary_finish_clicked(self) -> None:
        if self._publish_status == "ready":
            self.exportAndInstallRequested.emit()
        elif self._readiness.level == "blocked":
            self.set_active_tab("test", emit=True)
        else:
            self._set_publish_status_from_ui("ready")
