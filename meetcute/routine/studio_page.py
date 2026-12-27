"""Unified Stage-First Daily Routine & Festivals Studio Qt Workspace (`RoutineStudioPage`)."""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import re
from typing import Any
import uuid

from PIL import Image
from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFrame,
    QHBoxLayout,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.event_assets import (
    AnimationClip,
    EventAssetPack,
    parse_event_assets,
    serialize_event_assets,
)
from meetcute_core.locations import location_name
from meetcute_core.projects import resolve_artwork
from meetcute_core.rehearsal import preview_dialogue
from meetcute_core.route_maps import load_route_map
from meetcute_core.routine import (
    ACTIVE_FESTIVAL_BY_ID,
    FestivalStagingAction,
    PASSIVE_FESTIVAL_BY_ID,
    RoutinePack,
    ScheduleRule,
    ScheduleStop,
    new_routine_pack,
    new_schedule_rule,
    new_schedule_stop,
)
from meetcute_core.routine_migration import (
    migrate_character_to_routine,
    sync_legacy_schedule_fields,
)
from meetcute_core.routine_sim import (
    DayQuery,
    DaySimulationResult,
    WINTER_STAR_CUTSCENE_WALKWAY,
    find_tile_path,
    simulate_day,
    validate_routine_pack,
)
from meetcute_core.vanilla_routine import (
    CANONICAL_ROMANCEABLE_NPCS,
    CrowdActor,
    VanillaRoutineImportResult,
    clone_vanilla_routine_as_template,
    import_vanilla_npc_routine,
    load_crowd_sprite_image,
    load_daily_crowd,
    load_festival_crowd,
)
from .assets_dialog import RoutineAssetsDialog
from .daily_panel import (
    DailyInspector,
    DailyRulesRoster,
    RoutineAnimationDialog,
    StopTimelineStrip,
    format_clock_time,
)
from .day_sim_bar import CascadeExplainerDialog, DaySimBar
from .export_preview_drawer import ExportPreviewDrawer
from .festival_panel import FestivalInspector, FestivalRosterWidget
from .routine_canvas import RoutineStageCanvas
from .special_days_panel import SpecialDaysPanel
from ..dialogue_tools import DialogueBoxPreview, portrait_frames
from ..location_picker import MapSelector
from ..skin import COLORS
from ..stage_canvas import image_from_pixels
from ..widgets import label


def _sprite_frame_count(path: Path | None) -> int | None:
    if path is None or not path.is_file():
        return None
    try:
        with Image.open(path) as img:
            w, h = img.size
            if w < 4 or w % 4 != 0:
                return None
            fw = w // 4
            fh = fw * 2
            if h < fh:
                return None
            return (h // fh) * 4
    except OSError:
        return None


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "_", (text or "").strip().lower()).strip("_")
    return slug or "npc"


class RoutineStudioPage(QWidget):
    """Unified Stage-First Daily Routine & Festivals Studio workspace (zero outer QScrollArea)."""

    changed = Signal()
    focusStageToggled = Signal(bool)
    openSpritesRequested = Signal(int, str)  # (frame_index, outfit_name)
    openPatioRequested = Signal()
    openDesignerRequested = Signal(str)

    def __init__(self, window=None, parent: QWidget | None = None):
        super().__init__(parent)
        self.window = window
        self.setAccessibleName("Daily Routine and Festivals Studio workspace")

        # Core State
        self._loading: bool = False
        self._character: dict[str, Any] = {}
        self._world: dict[str, Any] = {}
        self._appearances: dict[str, Any] = {}
        self._project_root: Path | None = None
        self._game_root: Path | None = None
        self._sprite_path: Path | None = None
        self._portrait_path: Path | None = None
        self._sprite_pil: Image.Image | None = None
        self._sprite_qimg: QImage = QImage()
        self._portrait_frames: list = []
        self._outfit_frame_counts: dict[str, int] = {}
        self._extra_locations: dict[str, str] = {}

        self._pack: RoutinePack = new_routine_pack()
        self._assets: EventAssetPack = EventAssetPack()

        # Mode & Selection State
        self._mode: str = "daily"  # "daily" | "festivals" | "special"
        self._selected_rule_id: str = ""
        self._selected_stop_index: int = -1
        self._selected_fest_kind: str = "active"  # "active" | "passive"
        self._selected_festival_id: str = "spring13"
        self._selected_passive_id: str = "DesertFestival"
        self._festival_year: int = 1
        self._festival_phase: str = "set_up"
        self._special_preview_map: tuple[str, int, int, str] | None = None

        # Simulation, Validation & Map Cache State
        self._sim_query: DayQuery = DayQuery()
        self._sim_time: int = 900
        self._sim_result: DaySimulationResult | None = None
        self._validation_issues: list[dict[str, str]] = []
        self._map_cache: dict[tuple[Any, ...], dict[str, Any]] = {}
        self._crowd_qimg_cache: dict[tuple[str, str, str, str], QImage] = {}
        self._current_map_key: tuple[Any, ...] | None = None
        self._last_camera_context: tuple[Any, ...] | None = None
        self._current_collision: tuple[int, int, bytes] | None = None
        self._current_crowd: tuple[CrowdActor, ...] = ()
        self._show_crowd: bool = True
        self._anim_playing: bool = False
        self._dialogue_preview_open: bool = False
        self._dialogue_preview_text: str = ""

        # Responsive & Focus State
        self._layout_mode: str = ""
        self._focus_stage_active: bool = False
        self._visible_stop_index_map: list[int] = []

        self._build_ui()
        self._connect_signals()
        self._install_shortcuts()
        self.update_responsive_layout(max(1100, self.width() or 1100))

    # === UI Construction ===

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Row 1 (38px): Mode segmented bar + Status Pill + Sprites & Anims + Import Vanilla + Export Preview + Focus
        self.top_bar = QFrame()
        self.top_bar.setObjectName("routineTopBar")
        self.top_bar.setFixedHeight(38)
        self.top_bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.top_bar.setStyleSheet(
            f"QFrame#routineTopBar {{ background: {COLORS['paper']}; border-bottom: 1px solid {COLORS['rule']}; }}"
            "QFrame#routineTopBar QToolButton#painterToggle { min-height: 20px; max-height: 26px; padding: 2px 8px; }"
        )
        tbl = QHBoxLayout(self.top_bar)
        tbl.setContentsMargins(8, 4, 8, 4)
        tbl.setSpacing(6)

        self.mode_group = QButtonGroup(self)
        self.mode_buttons: dict[str, QToolButton] = {}
        for key, caption in (
            ("daily", "Daily && Rules"),
            ("festivals", "Festivals"),
            ("special", "Special Days"),
        ):
            btn = QToolButton()
            btn.setText(caption)
            btn.setCheckable(True)
            btn.setChecked(key == "daily")
            btn.setObjectName("painterToggle")
            btn.setAccessibleName(f"Switch to {caption} mode")
            btn.clicked.connect(lambda _=False, m=key: self.set_mode(m))
            self.mode_group.addButton(btn)
            self.mode_buttons[key] = btn
            tbl.addWidget(btn)

        tbl.addStretch(1)

        self.status_pill_btn = QToolButton()
        self.status_pill_btn.setText("● Ready")
        self.status_pill_btn.setObjectName("painterToggle")
        self.status_pill_btn.setToolTip("Click to inspect Stardew Valley 1.6 routine, animation, and festival checks")
        self.status_pill_btn.setAccessibleName("Routine validation status")
        self.status_pill_btn.clicked.connect(lambda: self.open_export_preview(initial_tab=3))
        tbl.addWidget(self.status_pill_btn)

        self.assets_library_btn = QToolButton()
        self.assets_library_btn.setText("Sprites && Anims")
        self.assets_library_btn.setObjectName("painterToggle")
        self.assets_library_btn.setToolTip("Browse and manage schedule animations, festival costumes, and festival props")
        self.assets_library_btn.setAccessibleName("Open Animations and Special Sprites Library")
        self.assets_library_btn.clicked.connect(self.open_assets_library)
        tbl.addWidget(self.assets_library_btn)

        self.import_vanilla_btn = QToolButton()
        self.import_vanilla_btn.setText("Import Vanilla ▾")
        self.import_vanilla_btn.setObjectName("painterToggle")
        self.import_vanilla_btn.setStyleSheet(
            "QToolButton#painterToggle::menu-indicator { image: none; width: 0px; }"
        )
        self.import_vanilla_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.import_vanilla_btn.setToolTip("Import any of the 12 canonical romanceable Stardew NPCs")
        self.import_vanilla_btn.setAccessibleName("Import vanilla Stardew NPC routine menu")
        self.import_menu = QMenu(self.import_vanilla_btn)
        self.template_submenu = self.import_menu.addMenu("Use as Starter Template (clean dialogue)")
        self.study_submenu = self.import_menu.addMenu("Load Full Canonical Study")
        for npc_name in CANONICAL_ROMANCEABLE_NPCS:
            self.template_submenu.addAction(
                npc_name,
                lambda _=False, n=npc_name: self.import_vanilla_npc(n, as_template=True),
            )
            self.study_submenu.addAction(
                npc_name,
                lambda _=False, n=npc_name: self.import_vanilla_npc(n, as_template=False),
            )
        self.import_vanilla_btn.setMenu(self.import_menu)
        tbl.addWidget(self.import_vanilla_btn)

        self.export_preview_btn = QToolButton()
        self.export_preview_btn.setText("Export Preview")
        self.export_preview_btn.setObjectName("painterToggle")
        self.export_preview_btn.setToolTip("Inspect compiled assets/schedule.json, animations, and festival patches")
        self.export_preview_btn.setAccessibleName("Open Export Preview drawer")
        self.export_preview_btn.clicked.connect(lambda: self.open_export_preview(initial_tab=0))
        tbl.addWidget(self.export_preview_btn)

        self.focus_btn = QToolButton()
        self.focus_btn.setText("⛶ Focus")
        self.focus_btn.setCheckable(True)
        self.focus_btn.setObjectName("painterToggle")
        self.focus_btn.setToolTip("Focus Stage — fold or restore side panels (Ctrl+\\)")
        self.focus_btn.setAccessibleName("Toggle Focus Stage mode")
        self.focus_btn.clicked.connect(self.toggle_focus_stage)
        tbl.addWidget(self.focus_btn)

        root.addWidget(self.top_bar)

        # Row 2 (38px): Day Simulator Bar
        self.day_sim_bar = DaySimBar()
        root.addWidget(self.day_sim_bar)

        # Shared core workspace widgets
        self.roster_stack = QStackedWidget()
        self.daily_roster = DailyRulesRoster()
        self.festival_roster = FestivalRosterWidget()
        self.roster_stack.addWidget(self.daily_roster)
        self.roster_stack.addWidget(self.festival_roster)

        self.stage_column = self._build_stage_column()

        self.inspector_stack = QStackedWidget()
        self.daily_inspector = DailyInspector()
        self.festival_inspector = FestivalInspector()
        self.special_days_panel = SpecialDaysPanel()
        self.inspector_stack.addWidget(self.daily_inspector)
        self.inspector_stack.addWidget(self.festival_inspector)
        self.inspector_stack.addWidget(self.special_days_panel)

        self.workspace_stack = QStackedWidget()
        self.workspace_stack.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        root.addWidget(self.workspace_stack, 1)

        # Layout A: Wide (>= 1040px) — 3-column horizontal QSplitter
        self.wide_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.wide_splitter.setChildrenCollapsible(False)
        self.wide_splitter.setHandleWidth(6)
        self.workspace_stack.addWidget(self.wide_splitter)

        # Layout B: Medium (720..1039px) — Stage + compact segmented bottom tray + Inspector
        self.medium_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.medium_splitter.setChildrenCollapsible(False)
        self.medium_splitter.setHandleWidth(6)
        self.medium_left = QWidget()
        self.medium_left_layout = QVBoxLayout(self.medium_left)
        self.medium_left_layout.setContentsMargins(0, 0, 0, 0)
        self.medium_left_layout.setSpacing(0)

        self.medium_bottom_tray = QFrame()
        self.medium_bottom_tray.setObjectName("mediumBottomTray")
        self.medium_bottom_tray.setFixedHeight(134)
        self.medium_bottom_tray.setStyleSheet(
            f"QFrame#mediumBottomTray {{ background: {COLORS['paper']}; border-top: 1px solid {COLORS['rule']}; }}"
        )
        mbt_lay = QVBoxLayout(self.medium_bottom_tray)
        mbt_lay.setContentsMargins(0, 0, 0, 0)
        mbt_lay.setSpacing(0)

        self.medium_tray_bar = QFrame()
        self.medium_tray_bar.setFixedHeight(28)
        self.medium_tray_bar.setStyleSheet(
            f"QFrame {{ background: {COLORS['highlight']}; border-bottom: 1px solid {COLORS['rule']}; }}"
            "QToolButton#painterToggle { min-height: 18px; max-height: 22px; padding: 1px 8px; }"
        )
        mtb_row = QHBoxLayout(self.medium_tray_bar)
        mtb_row.setContentsMargins(6, 2, 6, 2)
        mtb_row.setSpacing(4)
        self.medium_tray_group = QButtonGroup(self)
        self.medium_stops_btn = QToolButton()
        self.medium_stops_btn.setText("Stops (0)")
        self.medium_stops_btn.setCheckable(True)
        self.medium_stops_btn.setChecked(True)
        self.medium_stops_btn.setObjectName("painterToggle")
        self.medium_stops_btn.clicked.connect(lambda: self.medium_tray_stack.setCurrentIndex(0))
        self.medium_rules_btn = QToolButton()
        self.medium_rules_btn.setText("Schedules (0)")
        self.medium_rules_btn.setCheckable(True)
        self.medium_rules_btn.setObjectName("painterToggle")
        self.medium_rules_btn.clicked.connect(lambda: self.medium_tray_stack.setCurrentIndex(1))
        self.medium_tray_group.addButton(self.medium_stops_btn)
        self.medium_tray_group.addButton(self.medium_rules_btn)
        mtb_row.addWidget(self.medium_stops_btn)
        mtb_row.addWidget(self.medium_rules_btn)
        mtb_row.addStretch(1)
        mbt_lay.addWidget(self.medium_tray_bar)

        self.medium_tray_stack = QStackedWidget()
        self.medium_stops_slot = QWidget()
        self.medium_stops_layout = QVBoxLayout(self.medium_stops_slot)
        self.medium_stops_layout.setContentsMargins(0, 0, 0, 0)
        self.medium_roster_slot = QWidget()
        self.medium_roster_layout = QVBoxLayout(self.medium_roster_slot)
        self.medium_roster_layout.setContentsMargins(0, 0, 0, 0)
        self.medium_tray_stack.addWidget(self.medium_stops_slot)
        self.medium_tray_stack.addWidget(self.medium_roster_slot)
        mbt_lay.addWidget(self.medium_tray_stack, 1)

        self.medium_splitter.addWidget(self.medium_left)
        self.workspace_stack.addWidget(self.medium_splitter)

        # Layout C: Compact (< 720px) — Stage on top + segmented [List | Inspector] below
        self.compact_host = QWidget()
        self.compact_layout = QVBoxLayout(self.compact_host)
        self.compact_layout.setContentsMargins(0, 0, 0, 0)
        self.compact_layout.setSpacing(0)
        self.compact_stage_slot = QVBoxLayout()
        self.compact_stage_slot.setContentsMargins(0, 0, 0, 0)
        self.compact_layout.addLayout(self.compact_stage_slot, 50)

        self.compact_seg_bar = QFrame()
        self.compact_seg_bar.setFixedHeight(32)
        self.compact_seg_bar.setStyleSheet(
            f"QFrame {{ background: {COLORS['highlight']}; border-top: 1px solid {COLORS['rule']}; "
            f"border-bottom: 1px solid {COLORS['rule']}; }}"
        )
        csl = QHBoxLayout(self.compact_seg_bar)
        csl.setContentsMargins(8, 2, 8, 2)
        csl.setSpacing(6)
        self.compact_seg_group = QButtonGroup(self)
        self.compact_list_btn = QToolButton()
        self.compact_list_btn.setText("List")
        self.compact_list_btn.setCheckable(True)
        self.compact_list_btn.setChecked(True)
        self.compact_list_btn.setObjectName("painterToggle")
        self.compact_list_btn.clicked.connect(lambda: self.compact_bottom_stack.setCurrentIndex(0))
        self.compact_insp_btn = QToolButton()
        self.compact_insp_btn.setText("Inspector")
        self.compact_insp_btn.setCheckable(True)
        self.compact_insp_btn.setObjectName("painterToggle")
        self.compact_insp_btn.clicked.connect(lambda: self.compact_bottom_stack.setCurrentIndex(1))
        self.compact_seg_group.addButton(self.compact_list_btn)
        self.compact_seg_group.addButton(self.compact_insp_btn)
        csl.addWidget(self.compact_list_btn)
        csl.addWidget(self.compact_insp_btn)
        csl.addStretch(1)
        self.compact_layout.addWidget(self.compact_seg_bar)

        self.compact_bottom_stack = QStackedWidget()
        self.compact_list_slot = QWidget()
        self.compact_list_layout = QVBoxLayout(self.compact_list_slot)
        self.compact_list_layout.setContentsMargins(0, 0, 0, 0)
        self.compact_insp_slot = QWidget()
        self.compact_insp_layout = QVBoxLayout(self.compact_insp_slot)
        self.compact_insp_layout.setContentsMargins(0, 0, 0, 0)
        self.compact_bottom_stack.addWidget(self.compact_list_slot)
        self.compact_bottom_stack.addWidget(self.compact_insp_slot)
        self.compact_layout.addWidget(self.compact_bottom_stack, 50)
        self.workspace_stack.addWidget(self.compact_host)

    def _build_stage_column(self) -> QWidget:
        col = QWidget()
        lay = QVBoxLayout(col)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._stage_layout = lay

        self.map_toolbar = QFrame()
        self.map_toolbar.setObjectName("routineMapToolbar")
        self.map_toolbar.setFixedHeight(32)
        self.map_toolbar.setStyleSheet(
            f"QFrame#routineMapToolbar {{ background: {COLORS['highlight']}; border-bottom: 1px solid {COLORS['rule']}; }}"
            "QFrame#routineMapToolbar QToolButton#painterToggle { min-height: 20px; max-height: 24px; padding: 1px 7px; }"
        )
        mtl = QHBoxLayout(self.map_toolbar)
        mtl.setContentsMargins(8, 3, 8, 3)
        mtl.setSpacing(4)

        self.map_title_lbl = label("Pelican Town · Spring", "fieldLabel")
        self.map_title_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        mtl.addWidget(self.map_title_lbl, 1)

        self.fit_btn = QToolButton()
        self.fit_btn.setText("Fit")
        self.fit_btn.setObjectName("painterToggle")
        self.fit_btn.setToolTip("Fit stops or full map in view")
        self.fit_btn.clicked.connect(self._on_fit_clicked)
        mtl.addWidget(self.fit_btn)

        self.walkable_btn = QToolButton()
        self.walkable_btn.setText("Walkable")
        self.walkable_btn.setCheckable(True)
        self.walkable_btn.setObjectName("painterToggle")
        self.walkable_btn.setToolTip("Toggle map walkability / collision overlay")
        self.walkable_btn.toggled.connect(self._on_walkable_toggled)
        mtl.addWidget(self.walkable_btn)

        self.villagers_btn = QToolButton()
        self.villagers_btn.setText("Villagers")
        self.villagers_btn.setCheckable(True)
        self.villagers_btn.setChecked(True)
        self.villagers_btn.setObjectName("painterToggle")
        self.villagers_btn.setToolTip("Show or hide vanilla villager crowd ghosts on the map")
        self.villagers_btn.toggled.connect(self._on_villagers_toggled)
        mtl.addWidget(self.villagers_btn)

        self.play_anim_btn = QToolButton()
        self.play_anim_btn.setText("▶ Play Anim")
        self.play_anim_btn.setCheckable(True)
        self.play_anim_btn.setObjectName("painterToggle")
        self.play_anim_btn.setToolTip("Play or stop animation preview on the map")
        self.play_anim_btn.toggled.connect(self._on_toolbar_anim_toggled)
        mtl.addWidget(self.play_anim_btn)
        lay.addWidget(self.map_toolbar)

        self.canvas = RoutineStageCanvas()
        self.canvas.set_header_visible(False)
        self.canvas.setMinimumHeight(170)
        lay.addWidget(self.canvas, 1)

        self.dialogue_preview_bar = QFrame()
        self.dialogue_preview_bar.setObjectName("panel")
        dpl = QVBoxLayout(self.dialogue_preview_bar)
        dpl.setContentsMargins(6, 4, 6, 4)
        dpl.setSpacing(2)
        dp_head = QHBoxLayout()
        dp_head.setContentsMargins(0, 0, 0, 0)
        self.dialogue_preview_caption = label("In-Game Dialogue Preview", "eyebrow")
        dp_head.addWidget(self.dialogue_preview_caption, 1)
        dp_close = QToolButton()
        dp_close.setText("×")
        dp_close.setObjectName("painterToggle")
        dp_close.clicked.connect(lambda: self._set_dialogue_preview(False, ""))
        dp_head.addWidget(dp_close)
        dpl.addLayout(dp_head)
        self.dialogue_box_preview = DialogueBoxPreview()
        dpl.addWidget(self.dialogue_box_preview)
        self.dialogue_preview_bar.setVisible(False)
        lay.addWidget(self.dialogue_preview_bar)

        self.stop_strip = StopTimelineStrip()
        lay.addWidget(self.stop_strip)
        return col

    def _connect_signals(self) -> None:
        self.day_sim_bar.queryChanged.connect(self._on_sim_query_changed)
        self.day_sim_bar.timeScrubbed.connect(self._on_sim_time_scrubbed)
        self.day_sim_bar.whyRequested.connect(self.open_cascade_explainer)
        self.day_sim_bar.winnerClicked.connect(self._on_sim_winner_clicked)

        self.daily_roster.ruleSelected.connect(self._on_rule_selected)
        self.daily_roster.addRuleRequested.connect(self._on_add_rule)
        self.daily_roster.duplicateRuleRequested.connect(self._on_duplicate_rule)
        self.daily_roster.deleteRuleRequested.connect(self._on_delete_rule)

        self.stop_strip.stopSelected.connect(self._on_stop_selected)
        self.stop_strip.addStopRequested.connect(self._on_add_stop)
        self.stop_strip.addBedRequested.connect(self._on_add_bed_stop)
        self.stop_strip.duplicateStopRequested.connect(self._on_duplicate_stop)
        self.stop_strip.deleteStopRequested.connect(self._on_delete_stop)
        self.stop_strip.gotoTargetClicked.connect(self._jump_to_rule_key)

        self.daily_inspector.ruleUpdated.connect(self._on_rule_updated)
        self.daily_inspector.stopUpdated.connect(self._on_stop_updated)
        self.daily_inspector.assetsUpdated.connect(self._on_assets_updated)
        self.daily_inspector.animPreviewToggled.connect(self._on_anim_preview_toggled)
        self.daily_inspector.dialoguePreviewToggled.connect(self._set_dialogue_preview)
        self.daily_inspector.openSpritesRequested.connect(self.openSpritesRequested.emit)

        self.festival_roster.activeFestivalSelected.connect(self._on_active_festival_selected)
        self.festival_roster.passiveFestivalSelected.connect(self._on_passive_festival_selected)
        self.festival_inspector.packChanged.connect(self._on_pack_replaced)
        self.festival_inspector.assetsChanged.connect(self._on_assets_updated)
        self.festival_inspector.viewSelectionChanged.connect(self._on_festival_view_changed)
        self.festival_inspector.patrolPickModeToggled.connect(self._on_patrol_pick_toggled)
        self.festival_inspector.stagingPreviewRequested.connect(self._on_staging_preview_requested)
        self.festival_inspector.dialoguePreviewToggled.connect(self._set_dialogue_preview)
        self.festival_inspector.passiveRuleJumpRequested.connect(self._on_passive_rule_jump)
        self.festival_inspector.openSpritesRequested.connect(self.openSpritesRequested.emit)

        self.special_days_panel.packChanged.connect(self._on_pack_replaced)
        self.special_days_panel.openGreenRainRuleRequested.connect(self._on_open_green_rain_rule)
        self.special_days_panel.openSpritesRequested.connect(self.openSpritesRequested.emit)
        self.special_days_panel.openPatioRequested.connect(self.openPatioRequested.emit)
        self.special_days_panel.mapPreviewRequested.connect(self._on_special_map_preview)

        if hasattr(self.canvas, "routineStopSelected"):
            self.canvas.routineStopSelected.connect(self._on_canvas_stop_selected)
        else:
            self.canvas.actorSelected.connect(self._on_canvas_stop_selected)
        if hasattr(self.canvas, "routineStopMoved"):
            self.canvas.routineStopMoved.connect(self._on_canvas_stop_moved)
        else:
            self.canvas.actorMoved.connect(self._on_canvas_stop_moved)
        if hasattr(self.canvas, "routineOffsetChanged"):
            self.canvas.routineOffsetChanged.connect(self._on_canvas_offset_changed)
        if hasattr(self.canvas, "patrolTileClicked"):
            self.canvas.patrolTileClicked.connect(self._on_canvas_patrol_tile_clicked)

    def _install_shortcuts(self) -> None:
        self._focus_shortcut = QShortcut(QKeySequence("Ctrl+\\"), self)
        self._focus_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._focus_shortcut.activated.connect(self.toggle_focus_stage)

    # === Responsive Layout & Focus Mode ===

    @property
    def layout_mode(self) -> str:
        return self._layout_mode

    def minimumSizeHint(self) -> QSize:
        return QSize(480, 420)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.update_responsive_layout(self.width())

    def _sync_top_bar_density(self, width: int) -> None:
        compact = width < 840
        self.mode_buttons["daily"].setText("Daily" if compact else "Daily && Rules")
        self.mode_buttons["special"].setText("Special" if compact else "Special Days")
        self.assets_library_btn.setText("Anims" if compact else "Sprites && Anims")
        self.import_vanilla_btn.setText("Import ▾" if compact else "Import Vanilla ▾")
        self.export_preview_btn.setText("Export" if compact else "Export Preview")
        self.focus_btn.setText("⛶" if compact else "⛶ Focus")

    def _apply_splitter_shares(self, width: int) -> None:
        eff_w = max(width, self.width(), 720)
        is_special = self._mode == "special"
        if self._layout_mode == "wide":
            if is_special:
                self.inspector_stack.setMaximumWidth(16777215)
                stage_w = max(360, int(eff_w * 0.52))
                insp_w = max(420, eff_w - stage_w)
                self.wide_splitter.setSizes([0, stage_w, insp_w])
            else:
                self.inspector_stack.setMaximumWidth(420)
                roster_w = 248
                insp_w = 340
                stage_w = max(420, eff_w - roster_w - insp_w)
                self.wide_splitter.setSizes([roster_w, stage_w, insp_w])
        elif self._layout_mode == "medium":
            if is_special:
                left_w = max(340, int(eff_w * 0.52))
                insp_w = max(360, eff_w - left_w)
                self.medium_splitter.setSizes([left_w, insp_w])
            else:
                left_w = max(340, int(eff_w * 0.56))
                insp_w = max(310, eff_w - left_w)
                self.medium_splitter.setSizes([left_w, insp_w])

    def update_responsive_layout(self, width: int) -> None:
        self._sync_top_bar_density(width)
        if width >= 1040:
            target = "wide"
        elif width >= 720:
            target = "medium"
        else:
            target = "compact"

        if target == self._layout_mode:
            self._sync_mode_visibility()
            return

        self._layout_mode = target
        if target == "wide":
            self.roster_stack.setMinimumWidth(160)
            self.roster_stack.setMaximumWidth(280)
            self.stage_column.setMinimumWidth(200)
            self.inspector_stack.setMinimumWidth(250)
            self._stage_layout.addWidget(self.stop_strip)
            self.wide_splitter.addWidget(self.roster_stack)
            self.wide_splitter.addWidget(self.stage_column)
            self.wide_splitter.addWidget(self.inspector_stack)
            self.wide_splitter.setStretchFactor(0, 0)
            self.wide_splitter.setStretchFactor(1, 1)
            self.wide_splitter.setStretchFactor(2, 0)
            self.workspace_stack.setCurrentWidget(self.wide_splitter)
        elif target == "medium":
            self.roster_stack.setMinimumWidth(0)
            self.roster_stack.setMaximumWidth(16777215)
            self.stage_column.setMinimumWidth(180)
            self.inspector_stack.setMinimumWidth(260)
            self.inspector_stack.setMaximumWidth(16777215)
            self.medium_stops_layout.addWidget(self.stop_strip)
            self.medium_roster_layout.addWidget(self.roster_stack)
            self.medium_left_layout.addWidget(self.stage_column, 1)
            self.medium_left_layout.addWidget(self.medium_bottom_tray, 0)
            self.medium_splitter.addWidget(self.medium_left)
            self.medium_splitter.addWidget(self.inspector_stack)
            self.medium_splitter.setStretchFactor(0, 56)
            self.medium_splitter.setStretchFactor(1, 44)
            self.workspace_stack.setCurrentWidget(self.medium_splitter)
        else:
            self.roster_stack.setMinimumWidth(0)
            self.roster_stack.setMaximumWidth(16777215)
            self.stage_column.setMinimumWidth(160)
            self.inspector_stack.setMinimumWidth(160)
            self.inspector_stack.setMaximumWidth(16777215)
            self._stage_layout.addWidget(self.stop_strip)
            self.compact_stage_slot.addWidget(self.stage_column)
            self.compact_list_layout.addWidget(self.roster_stack)
            self.compact_insp_layout.addWidget(self.inspector_stack)
            self.workspace_stack.setCurrentWidget(self.compact_host)

        self.stage_column.show()
        self.inspector_stack.show()
        self._sync_mode_visibility()
        self._apply_splitter_shares(width)

    def _sync_mode_visibility(self) -> None:
        is_daily = self._mode == "daily"
        is_fest = self._mode == "festivals"
        is_special = self._mode == "special"

        self.stop_strip.setVisible(is_daily)
        self.roster_stack.setVisible(not is_special)
        if is_daily:
            self.roster_stack.setCurrentWidget(self.daily_roster)
            self.inspector_stack.setCurrentWidget(self.daily_inspector)
        elif is_fest:
            self.roster_stack.setCurrentWidget(self.festival_roster)
            self.inspector_stack.setCurrentWidget(self.festival_inspector)
        else:
            self.inspector_stack.setCurrentWidget(self.special_days_panel)

        if self._layout_mode == "medium":
            self.medium_bottom_tray.setVisible(not is_special)
            self.medium_tray_bar.setVisible(is_daily)
            if is_fest:
                self.medium_tray_stack.setCurrentIndex(1)
            elif is_daily:
                self.medium_tray_stack.setCurrentIndex(1 if self.medium_rules_btn.isChecked() else 0)
        elif self._layout_mode == "compact":
            self.compact_list_btn.setVisible(not is_special)
            if is_special:
                self.compact_insp_btn.setChecked(True)
                self.compact_bottom_stack.setCurrentIndex(1)

    def sync_focus_stage_state(self, focused: bool) -> None:
        self._focus_stage_active = bool(focused)
        with QSignalBlocker(self.focus_btn):
            self.focus_btn.setChecked(self._focus_stage_active)

    def toggle_focus_stage(self) -> None:
        self._focus_stage_active = not self._focus_stage_active
        with QSignalBlocker(self.focus_btn):
            self.focus_btn.setChecked(self._focus_stage_active)
        if self.window is not None and hasattr(self.window, "set_sidebar_visible"):
            self.window.set_sidebar_visible(not self._focus_stage_active)
        self.focusStageToggled.emit(self._focus_stage_active)

    # === Public API ===

    def set_mode(self, mode: str) -> None:
        target = mode if mode in ("daily", "festivals", "special") else "daily"
        self._mode = target
        for key, btn in self.mode_buttons.items():
            with QSignalBlocker(btn):
                btn.setChecked(key == target)
        self._stop_anim_preview()
        self.day_sim_bar.stop_playback()
        if target != "festivals" and hasattr(self.canvas, "set_patrol_pick_mode"):
            self.canvas.set_patrol_pick_mode(False)
        if target == "special":
            self._set_dialogue_preview(False, "")
        self._sync_mode_visibility()
        self._apply_splitter_shares(self.width())
        self._sync_all_views()

    def mode(self) -> str:
        return self._mode

    def load(
        self,
        character: dict[str, Any],
        *,
        event_assets: EventAssetPack | dict[str, Any] | None = None,
        appearances: dict[str, Any] | None = None,
        world: dict[str, Any] | None = None,
        project_root: Path | str | None = None,
        sprite_path: Path | str | None = None,
        portrait_path: Path | str | None = None,
        game_root: Path | str | None = None,
    ) -> None:
        self._loading = True
        try:
            self._character = deepcopy(character) if isinstance(character, dict) else {}
            self._world = deepcopy(world) if isinstance(world, dict) else {}
            self._appearances = deepcopy(appearances) if isinstance(appearances, dict) else {}
            self._project_root = Path(project_root) if project_root else None
            self._game_root = Path(game_root) if game_root else None
            self._sprite_path = Path(sprite_path) if sprite_path else None
            self._portrait_path = Path(portrait_path) if portrait_path else None

            if event_assets is None:
                self._assets = EventAssetPack()
            elif isinstance(event_assets, EventAssetPack):
                self._assets = event_assets
            else:
                self._assets = parse_event_assets(event_assets)

            self._pack = migrate_character_to_routine(self._character)
            self._map_cache.clear()
            self._crowd_qimg_cache.clear()
            self._current_map_key = None
            self._special_preview_map = None

            self._load_media_assets()
            self.refresh_locations()

            if self._pack.rules:
                first_rule = self._pack.rules[0]
                self._selected_rule_id = first_rule.id
                self._selected_stop_index = 0 if first_rule.stops else -1
            else:
                self._selected_rule_id = ""
                self._selected_stop_index = -1
        finally:
            self._loading = False

        self._sync_all_views()

    def refresh_context(
        self,
        *,
        character: dict[str, Any] | None = None,
        event_assets: EventAssetPack | dict[str, Any] | None = None,
        appearances: dict[str, Any] | None = None,
        world: dict[str, Any] | None = None,
        project_root: Path | str | None = None,
        sprite_path: Path | str | None = None,
        portrait_path: Path | str | None = None,
        game_root: Path | str | None = None,
        refresh_map: bool = True,
    ) -> None:
        if character is not None:
            self._character.update(deepcopy(character))
        elif self.window is not None and hasattr(self.window, "identity"):
            self._character.update(self.window.identity.dump())
        if world is not None:
            self._world = deepcopy(world)
        elif self.window is not None and hasattr(self.window, "document"):
            self._world = deepcopy(self.window.document.get("world", {}))
        if appearances is not None:
            self._appearances = deepcopy(appearances)
        if event_assets is not None:
            self._assets = event_assets if isinstance(event_assets, EventAssetPack) else parse_event_assets(event_assets)
        if project_root is not None:
            self._project_root = Path(project_root)
        if sprite_path is not None:
            self._sprite_path = Path(sprite_path)
        if portrait_path is not None:
            self._portrait_path = Path(portrait_path)
        if game_root is not None:
            self._game_root = Path(game_root)

        self._load_media_assets()
        self.refresh_locations()
        if refresh_map:
            self._map_cache.clear()
            self._current_map_key = None
        self._sync_all_views()

    def refresh_locations(self, extra_locations: list[dict[str, Any]] | Mapping[str, str] | None = None) -> None:
        resolved: dict[str, str] = {}
        if isinstance(extra_locations, Mapping):
            for k, v in extra_locations.items():
                if isinstance(k, str) and k.strip():
                    resolved[k.strip()] = str(v or k)
        else:
            raw_list = extra_locations if isinstance(extra_locations, list) else self._world.get("locations", [])
            if isinstance(raw_list, list):
                for loc in raw_list:
                    if not isinstance(loc, dict) or loc.get("spouse_room"):
                        continue
                    internal = str(loc.get("internal_name") or loc.get("id") or "").strip()
                    if internal:
                        resolved[internal] = str(loc.get("name") or internal)

        self._extra_locations = resolved
        self.daily_inspector.set_extra_locations(resolved)
        self.special_days_panel.set_extra_locations(resolved)
        for selector in self.findChildren(MapSelector):
            selector.set_extra_locations(resolved)

    def dump_routine(self) -> RoutinePack:
        return self._pack

    def dump_event_assets(self) -> dict[str, Any]:
        return serialize_event_assets(self._assets)

    def dump_character_updates(self) -> dict[str, Any]:
        synced = sync_legacy_schedule_fields(self._character, self._pack)
        return {
            "routine": synced["routine"],
            "schedule": synced["schedule"],
            "event_assets": serialize_event_assets(self._assets),
        }

    def focus_issue(self, field: str) -> bool:
        raw = (field or "").strip()
        if not raw:
            return False

        m_rule = re.match(r"^routine\.rules\.(\d+)(?:\.stops\.(\d+))?(?:\.(.*))?$", raw)
        if m_rule:
            r_idx = int(m_rule.group(1))
            if 0 <= r_idx < len(self._pack.rules):
                rule = self._pack.rules[r_idx]
                self._selected_rule_id = rule.id
                if m_rule.group(2) is not None:
                    s_idx = int(m_rule.group(2))
                    if 0 <= s_idx < len(rule.stops):
                        self._selected_stop_index = s_idx
                elif rule.stops and self._selected_stop_index < 0:
                    self._selected_stop_index = 0
                self.set_mode("daily")
                self.daily_inspector.focus_stop_field(m_rule.group(3) or "")
                return True

        m_fest = re.match(r"^routine\.festivals\.([A-Za-z0-9_]+)(?:\.year([12]))?(?:\.(set_up|main_event))?", raw)
        if m_fest:
            fid = m_fest.group(1)
            if fid in ACTIVE_FESTIVAL_BY_ID:
                self._selected_fest_kind = "active"
                self._selected_festival_id = fid
                if m_fest.group(2):
                    self._festival_year = int(m_fest.group(2))
                if m_fest.group(3):
                    self._festival_phase = m_fest.group(3)
                self.set_mode("festivals")
                return True

        if "flower_dance" in raw:
            self._selected_fest_kind = "active"
            self._selected_festival_id = "spring24"
            self.set_mode("festivals")
            self.festival_inspector._select_fest_tab(2)
            return True
        if "winter_star" in raw:
            self._selected_fest_kind = "active"
            self._selected_festival_id = "winter25"
            self.set_mode("festivals")
            self.festival_inspector._select_fest_tab(2)
            return True
        if "desert_vendor" in raw:
            self._selected_fest_kind = "passive"
            self._selected_passive_id = "DesertFestival"
            self.set_mode("festivals")
            return True

        if raw.startswith(("routine.special_days", "routine.location_replacements", "character.home")):
            self.set_mode("special")
            self.special_days_panel.focus_section(raw)
            return True

        if raw.startswith("event_assets.clips."):
            m_clip = re.match(r"^event_assets\.clips\.(\d+)", raw)
            if m_clip:
                c_idx = int(m_clip.group(1))
                if 0 <= c_idx < len(self._assets.clips):
                    cid = self._assets.clips[c_idx].id
                    for rule in self._pack.rules:
                        for s_idx, stop in enumerate(rule.stops):
                            if stop.animation_clip_id == cid:
                                self._selected_rule_id = rule.id
                                self._selected_stop_index = s_idx
                                self.set_mode("daily")
                                self.daily_inspector.focus_stop_field("animation")
                                return True
            self.set_mode("daily")
            return True
        return False

    def import_vanilla_npc(
        self,
        npc_name: str,
        *,
        as_template: bool = True,
        content_root: Path | None = None,
    ) -> bool:
        root = content_root if content_root is not None else self._game_root
        slug = _slugify(str(self._character.get("internal_name") or self._character.get("name") or "npc"))
        try:
            if as_template:
                imported = clone_vanilla_routine_as_template(
                    npc_name,
                    slug,
                    content_root=root,
                    base_assets=self._assets,
                )
            else:
                imported = import_vanilla_npc_routine(
                    npc_name,
                    content_root=root,
                    base_assets=self._assets,
                )
        except Exception as exc:
            QMessageBox.information(
                self,
                "Stardew Valley Game Files Needed",
                f"Could not import {npc_name}'s routine right now:\n{exc}\n\n"
                "Connect your Stardew Valley installation in Settings to import vanilla routines.",
            )
            return False
        self._apply_vanilla_import_result(imported)
        return True

    def load_vanilla_import_result(self, result: VanillaRoutineImportResult) -> None:
        self._apply_vanilla_import_result(result)

    def _apply_vanilla_import_result(self, imported: VanillaRoutineImportResult) -> None:
        self._pack = imported.routine
        self._assets = imported.event_assets
        if imported.outfit_frame_counts:
            self._outfit_frame_counts.update(imported.outfit_frame_counts)
        if self._pack.rules:
            self._selected_rule_id = self._pack.rules[0].id
            self._selected_stop_index = 0 if self._pack.rules[0].stops else -1
        else:
            self._selected_rule_id = ""
            self._selected_stop_index = -1
        self._load_media_assets()
        self._sync_all_views()
        self._emit_changed()

    def open_assets_library(self) -> RoutineAssetsDialog:
        npc_slug = _slugify(str(self._character.get("internal_name") or self._character.get("name") or "npc"))

        def _edit_clip_cb(existing_clip: AnimationClip | None) -> AnimationClip | None:
            dlg_anim = RoutineAnimationDialog(
                context_mode="schedule",
                assets=self._assets,
                clip=existing_clip,
                sprite_image=self._sprite_pil,
                sprite_path=self._sprite_path,
                project_root=self._project_root,
                game_root=self._game_root,
                outfit_frame_counts=self._outfit_frame_counts,
                npc_slug=npc_slug,
                parent=self,
            )
            if dlg_anim.exec() == QDialog.DialogCode.Accepted:
                return dlg_anim.result_clip()
            return None

        dlg = RoutineAssetsDialog(
            pack=self._pack,
            assets=self._assets,
            sprite_image=self._sprite_pil,
            sprite_path=self._sprite_path,
            project_root=self._project_root,
            game_root=self._game_root,
            outfit_frame_counts=self._outfit_frame_counts,
            npc_slug=npc_slug,
            edit_clip_callback=_edit_clip_cb,
            parent=self,
        )
        dlg.assetsUpdated.connect(self._on_assets_updated)
        dlg.openSpritesRequested.connect(self.openSpritesRequested.emit)
        dlg.exec()
        return dlg

    def open_export_preview(self, *, initial_tab: int = 0) -> ExportPreviewDrawer:
        dlg = ExportPreviewDrawer(
            self._character,
            self._pack,
            event_assets=self._assets,
            appearances=self._appearances,
            outfit_frame_counts=self._outfit_frame_counts,
            issues=self._validation_issues,
            on_focus_issue=self.focus_issue,
            initial_tab=initial_tab,
            parent=self,
        )
        dlg.exec()
        return dlg

    def open_cascade_explainer(self) -> CascadeExplainerDialog:
        if self._sim_result is None:
            self._run_simulation()
        assert self._sim_result is not None
        dlg = CascadeExplainerDialog(
            self._sim_result,
            npc_name=str(self._character.get("name") or self._character.get("internal_name") or ""),
            on_select_rule=self._jump_to_rule_id,
            parent=self,
        )
        dlg.exec()
        return dlg

    # === Media & Artwork Loading ===

    def _load_media_assets(self) -> None:
        self._sprite_pil = None
        self._sprite_qimg = QImage()
        self._portrait_frames = []
        counts: dict[str, int] = {}

        if self._sprite_path is not None and self._sprite_path.is_file():
            try:
                with Image.open(self._sprite_path) as img:
                    self._sprite_pil = img.convert("RGBA")
                    self._sprite_qimg = image_from_pixels(self._sprite_pil) or QImage()
                cnt = _sprite_frame_count(self._sprite_path)
                if cnt is not None:
                    counts["default"] = cnt
            except OSError:
                pass

        if self._appearances and self._project_root is not None:
            for variant_key, entry in self._appearances.items():
                if not isinstance(entry, dict):
                    continue
                spr_ref = entry.get("sprite")
                if spr_ref is not None:
                    try:
                        resolved = resolve_artwork(spr_ref, self._project_root)
                    except Exception:
                        resolved = None
                    cnt = _sprite_frame_count(resolved)
                    if cnt is not None:
                        counts[str(variant_key).lower()] = cnt
                        if self._sprite_pil is None and resolved is not None:
                            try:
                                with Image.open(resolved) as img:
                                    self._sprite_pil = img.convert("RGBA")
                                    self._sprite_qimg = image_from_pixels(self._sprite_pil) or QImage()
                                    self._sprite_path = resolved
                            except OSError:
                                pass

        if self._portrait_path is not None and self._portrait_path.is_file():
            self._portrait_frames = portrait_frames(self._portrait_path)

        if counts:
            self._outfit_frame_counts = counts

        npc_slug = _slugify(str(self._character.get("internal_name") or self._character.get("name") or "npc"))
        self.daily_inspector.set_media_context(
            assets=self._assets,
            outfit_frame_counts=self._outfit_frame_counts,
            sprite_image=self._sprite_pil,
            sprite_path=self._sprite_path,
            project_root=self._project_root,
            game_root=self._game_root,
            npc_slug=npc_slug,
            portrait_frames_list=self._portrait_frames,
        )
        self.festival_inspector.set_media_context(
            assets=self._assets,
            character=self._character,
            outfit_frame_counts=self._outfit_frame_counts,
            sprite_image=self._sprite_pil,
            sprite_path=self._sprite_path,
            project_root=self._project_root,
            game_root=self._game_root,
            npc_slug=npc_slug,
            portrait_frames_list=self._portrait_frames,
        )
        self.dialogue_box_preview.set_portraits(self._portrait_frames)

    # === Simulation, Validation & Map Synchronization ===

    def _emit_changed(self) -> None:
        if not self._loading:
            self.changed.emit()

    def _run_simulation(self) -> None:
        self._sim_result = simulate_day(
            self._pack,
            self._sim_query,
            npc_name=str(self._character.get("internal_name") or self._character.get("name") or ""),
            event_assets=self._assets,
            available_outfits=self._outfit_frame_counts or None,
            home_map=str(self._character.get("home_map") or "Town"),
            home_x=int(self._character.get("home_x", 32) or 32),
            home_y=int(self._character.get("home_y", 62) or 62),
            romanceable=bool(self._character.get("romanceable", True)),
            gender=str(self._character.get("gender") or "Undefined"),
        )
        self.day_sim_bar.set_simulation_result(self._sim_result)

    def _run_validation(self) -> None:
        self._validation_issues = validate_routine_pack(
            self._pack,
            character=self._character,
            event_assets=self._assets,
            outfit_frame_counts=self._outfit_frame_counts or None,
        )
        errors = sum(1 for i in self._validation_issues if i.get("level") == "error")
        warnings = sum(1 for i in self._validation_issues if i.get("level") == "warning")
        if errors:
            self.status_pill_btn.setText(f"✕ {errors} error{'s' if errors != 1 else ''}")
            self.status_pill_btn.setStyleSheet(
                f"QToolButton {{ border-image: none; background: {COLORS['danger_soft']}; "
                f"border: 1px solid {COLORS['danger_rule']}; border-radius: 4px; color: {COLORS['danger']}; "
                f"font-weight: 600; padding: 2px 8px; }}"
            )
        elif warnings:
            self.status_pill_btn.setText(f"▲ {warnings} warning{'s' if warnings != 1 else ''}")
            self.status_pill_btn.setStyleSheet(
                f"QToolButton {{ border-image: none; background: {COLORS['warning_soft']}; "
                f"border: 1px solid {COLORS['warning_rule']}; border-radius: 4px; color: {COLORS['warning']}; "
                f"font-weight: 600; padding: 2px 8px; }}"
            )
        else:
            self.status_pill_btn.setText("● Ready")
            self.status_pill_btn.setStyleSheet(
                f"QToolButton {{ border-image: none; background: {COLORS['success_soft']}; "
                f"border: 1px solid {COLORS['success_rule']}; border-radius: 4px; color: {COLORS['success']}; "
                f"font-weight: 600; padding: 2px 8px; }}"
            )

    def _sync_all_views(self) -> None:
        self._run_simulation()
        self._run_validation()

        winning_id = (
            self._sim_result.winning_rule.id
            if (self._sim_result is not None and self._sim_result.winning_rule is not None)
            else ""
        )

        rule = self._pack.get_rule(self._selected_rule_id)
        if rule is None and self._pack.rules:
            rule = self._pack.rules[0]
            self._selected_rule_id = rule.id
        if rule is not None:
            if not rule.stops:
                self._selected_stop_index = -1
            elif not (0 <= self._selected_stop_index < len(rule.stops)):
                self._selected_stop_index = 0
        else:
            self._selected_stop_index = -1

        active_sim_stop_idx = self._active_sim_stop_index(rule)

        self.medium_stops_btn.setText(f"Stops ({len(rule.stops) if rule is not None else 0})")
        self.medium_rules_btn.setText(f"Schedules ({len(self._pack.rules)})")
        self.daily_roster.load_rules(
            self._pack,
            selected_rule_id=self._selected_rule_id,
            winning_rule_id=winning_id,
        )
        self.stop_strip.load_rule(
            rule,
            selected_stop_index=self._selected_stop_index,
            active_sim_stop_index=active_sim_stop_idx,
        )
        self.daily_inspector.load_selection(
            self._pack,
            rule,
            self._selected_stop_index,
            sim_result=self._sim_result,
        )

        self.festival_roster.load_pack(
            self._pack,
            selected_kind=self._selected_fest_kind,
            selected_id=(self._selected_festival_id if self._selected_fest_kind == "active" else self._selected_passive_id),
        )
        if self._selected_fest_kind == "active":
            self.festival_inspector.load_active_festival(
                self._pack,
                self._selected_festival_id,
                year_num=self._festival_year,
                phase=self._festival_phase,
            )
        else:
            self.festival_inspector.load_passive_festival(self._pack, self._selected_passive_id)

        self.special_days_panel.load_pack(
            self._pack,
            character=self._character,
            outfit_frame_counts=self._outfit_frame_counts,
        )

        # Update top-bar Sprites & Anims badge count
        asset_total = len(self._assets.clips) + len(self._assets.outfits) + len(self._assets.temp_actors)
        compact = self.width() < 840
        base_lbl = "Anims" if compact else "Sprites && Anims"
        self.assets_library_btn.setText(f"{base_lbl} ({asset_total})" if asset_total else base_lbl)

        self._sync_stage_canvas()

    def _active_sim_stop_index(self, rule: ScheduleRule | None) -> int:
        if rule is None or not rule.stops or self._sim_result is None:
            return -1
        if self._sim_result.winning_rule is None or self._sim_result.winning_rule.id != rule.id:
            return -1
        best = -1
        for idx, rstop in enumerate(self._sim_result.resolved_stops):
            if rstop.effective_depart_time <= self._sim_time:
                best = idx
            else:
                break
        return best

    def _effective_map_and_overlays(self) -> tuple[str, str, tuple[str, ...], str]:
        season = self._sim_query.season
        if self._mode == "festivals":
            if self._selected_fest_kind == "active":
                fdef = ACTIVE_FESTIVAL_BY_ID[self._selected_festival_id]
                mname = fdef.y1_map if self._festival_year == 1 else fdef.y2_map
                title = f"{fdef.name} · Year {self._festival_year} ({mname})"
                return (mname, fdef.season, (), title)
            pf = PASSIVE_FESTIVAL_BY_ID[self._selected_passive_id]
            overlays = (pf.overlay_map,) if pf.overlay_map else ()
            return (pf.preview_map, pf.season, overlays, f"{pf.name} · {pf.preview_map}")

        if self._mode == "special":
            if self._special_preview_map is not None:
                loc, _x, _y, s = self._special_preview_map
                overlays = ("Island_Resort",) if loc == "IslandSouth" else ()
                return (loc, s, overlays, f"{location_name(loc) or loc} · {s.title()}")
            home_map = str(self._character.get("home_map") or "Town")
            return (home_map, season, (), f"Home: {location_name(home_map) or home_map} · {season.title()}")

        rule = self._pack.get_rule(self._selected_rule_id)
        overlays: tuple[str, ...] = ()
        eff_season = season
        if rule is not None:
            if rule.trigger_kind in ("season", "season_weekday", "season_weekday_hearts", "season_day", "marriage_season_day"):
                eff_season = rule.season
            elif rule.trigger_kind in ("passive_festival", "marriage_passive_festival"):
                pf = PASSIVE_FESTIVAL_BY_ID.get(rule.passive_festival_id)
                if pf is not None:
                    eff_season = pf.season
                    if pf.overlay_map:
                        overlays = (pf.overlay_map,)

        loc = str(self._character.get("home_map") or "Town")
        if rule is not None and 0 <= self._selected_stop_index < len(rule.stops):
            stop = rule.stops[self._selected_stop_index]
            if stop.stop_kind != "bed" and stop.location.strip() and stop.location.casefold() != "bed":
                loc = stop.location.strip()
            if rule.trigger_kind in ("passive_festival", "marriage_passive_festival"):
                pf = PASSIVE_FESTIVAL_BY_ID.get(rule.passive_festival_id)
                if pf is not None and loc.casefold() == pf.target_location.casefold():
                    loc = pf.preview_map
        elif self._sim_result is not None and self._sim_result.resort_eligible:
            loc = "IslandSouth"
        if loc == "IslandSouth" and not overlays:
            overlays = ("Island_Resort",)
        return (loc, eff_season, overlays, f"{location_name(loc) or loc} · {eff_season.title()}")

    def _load_map_into_canvas(self, map_name: str, season: str, overlays: tuple[str, ...], title: str) -> None:
        self.map_title_lbl.setText(title)
        key = (map_name, season, overlays, str(self._game_root or ""), str(self._project_root or ""))
        if key == self._current_map_key:
            return
        self._current_map_key = key

        cached = self._map_cache.get(key)
        if cached is None:
            doc = {"character": self._character, "world": self._world}
            project_file = (self._project_root / "character.json") if self._project_root else None
            try:
                raw = load_route_map(
                    doc,
                    project_file,
                    map_name,
                    game_root=self._game_root,
                    season=season,
                    max_map_size=4096,
                    overlay_maps=overlays,
                )
            except Exception as exc:
                raw = {"image": None, "foreground": None, "collision_grid": None, "map_size": None, "label": map_name, "note": str(exc)}
            cached = {
                "image": image_from_pixels(raw.get("image")),
                "foreground": image_from_pixels(raw.get("foreground")),
                "collision_grid": raw.get("collision_grid"),
                "map_size": raw.get("map_size"),
                "label": raw.get("label") or map_name,
                "note": raw.get("note") or "",
            }
            if len(self._map_cache) > 24:
                self._map_cache.clear()
            self._map_cache[key] = cached

        ms = cached.get("map_size")
        cg = cached.get("collision_grid")
        self._current_collision = (ms[0], ms[1], cg) if (ms and cg) else None

        sprites = {"$npc": self._sprite_qimg} if not self._sprite_qimg.isNull() else {}
        self.canvas.set_scene_preview(
            background=cached.get("image"),
            map_size=ms,
            sprites=sprites,
            location_label=cached.get("label") or map_name,
            source_note=cached.get("note") or "",
            key=key,
            foreground=cached.get("foreground"),
            collision_grid=cg,
        )

    def _crowd_sprite_qimg(self, npc_name: str, facing: str, season: str) -> QImage:
        if self._game_root is None:
            return QImage()
        ck = (str(self._game_root), npc_name, facing, season)
        cached = self._crowd_qimg_cache.get(ck)
        if cached is not None:
            return cached
        pil_img = load_crowd_sprite_image(npc_name, facing=facing, season=season, content_root=self._game_root)
        qimg = image_from_pixels(pil_img) if pil_img is not None else QImage()
        if len(self._crowd_qimg_cache) > 256:
            self._crowd_qimg_cache.clear()
        self._crowd_qimg_cache[ck] = qimg
        return qimg

    def _load_crowd_for_view(self, map_name: str, season: str) -> tuple[CrowdActor, ...]:
        if self._game_root is None:
            return ()
        try:
            if self._mode == "festivals" and self._selected_fest_kind == "active":
                return load_festival_crowd(
                    self._selected_festival_id,
                    year=self._festival_year,
                    phase=self._festival_phase,
                    content_root=self._game_root,
                )
            pf_id = self._selected_passive_id if (self._mode == "festivals" and self._selected_fest_kind == "passive") else ""
            if self._mode == "daily":
                rule = self._pack.get_rule(self._selected_rule_id)
                if rule is not None and rule.trigger_kind in ("passive_festival", "marriage_passive_festival"):
                    pf_id = rule.passive_festival_id
            return load_daily_crowd(
                map_name,
                season=season,
                weekday=self._sim_query.effective_weekday(),
                time=self._sim_time,
                weather=self._sim_query.weather,
                day=self._sim_query.day,
                passive_festival_id=pf_id,
                content_root=self._game_root,
            )
        except Exception:
            return ()

    def _passive_festival_preview_spot(self, passive_id: str) -> tuple[int, int, str]:
        pf = PASSIVE_FESTIVAL_BY_ID.get(passive_id)
        pf_cf = passive_id.casefold()
        candidates = [
            r
            for r in self._pack.rules
            if r.trigger_kind in ("passive_festival", "marriage_passive_festival")
            and r.passive_festival_id.casefold() == pf_cf
        ]
        candidates.sort(
            key=lambda r: (
                0 if r.enabled else 1,
                0 if r.trigger_kind == "passive_festival" else 1,
                r.passive_festival_day if r.passive_festival_day > 0 else 99,
            )
        )
        target_maps = {m.casefold() for m in ((pf.target_location, pf.preview_map) if pf is not None else ()) if m}
        fallback_stop: ScheduleStop | None = None
        for rule in candidates:
            for st in rule.stops:
                if st.stop_kind == "bed" or st.location.casefold() == "bed":
                    continue
                if fallback_stop is None:
                    fallback_stop = st
                if st.location.strip().casefold() in target_maps:
                    return (st.x, st.y, st.facing)
        if fallback_stop is not None:
            return (fallback_stop.x, fallback_stop.y, fallback_stop.facing)

        if self._current_collision is not None:
            cw, ch, grid = self._current_collision
            cx, cy = cw // 2, ch // 2
            for radius in range(max(cw, ch)):
                for dy in range(-radius, radius + 1):
                    for dx in range(-radius, radius + 1):
                        if max(abs(dx), abs(dy)) != radius:
                            continue
                        tx, ty = cx + dx, cy + dy
                        if 0 <= tx < cw and 0 <= ty < ch and grid[ty * cw + tx] == 0:
                            return (tx, ty, "down")
            return (cx, cy, "down")
        cached = self._map_cache.get(self._current_map_key) if self._current_map_key is not None else None
        ms = cached.get("map_size") if isinstance(cached, dict) else None
        if ms and len(ms) == 2 and ms[0] > 0 and ms[1] > 0:
            return (int(ms[0]) // 2, int(ms[1]) // 2, "down")
        return (20, 20, "down")

    def _load_event_outfit_qimg(self, sprite_name: str) -> QImage | None:
        key = str(sprite_name or "").strip()
        if not key:
            return None
        for outfit in self._assets.outfits:
            if outfit.suffix.casefold() == key.casefold() or outfit.id.casefold() == key.casefold() or outfit.name.casefold() == key.casefold():
                resolved = resolve_artwork(self._project_root, outfit.sprite_path) if outfit.sprite_path else None
                if resolved is not None and resolved.exists():
                    img = QImage(str(resolved))
                    if not img.isNull():
                        return img
        return None

    def _load_temp_actor_qimg(self, sheet_name: str, w: int, h: int) -> QImage | None:
        key = str(sheet_name or "").strip()
        if not key:
            return None
        for ta in self._assets.temp_actors:
            if ta.id.casefold() == key.casefold() or ta.name.casefold() == key.casefold():
                resolved = resolve_artwork(self._project_root, ta.sprite_path) if ta.sprite_path else None
                if resolved is not None and resolved.exists():
                    img = QImage(str(resolved))
                    if not img.isNull():
                        cw = min(max(1, int(w)), img.width())
                        ch = min(max(1, int(h)), img.height())
                        return img.copy(0, 0, cw, ch)
        return None

    def _sync_stage_canvas(self) -> None:
        map_name, season, overlays, title = self._effective_map_and_overlays()
        self._load_map_into_canvas(map_name, season, overlays, title)

        own_names = {
            str(self._character.get("name") or "").strip().casefold(),
            str(self._character.get("internal_name") or "").strip().casefold(),
        } - {""}
        raw_crowd = self._load_crowd_for_view(map_name, season)
        crowd = tuple(
            a
            for a in raw_crowd
            if str(getattr(a, "npc_name", "") or "").strip().casefold() not in own_names
        )
        self._current_crowd = crowd
        self.villagers_btn.setText(f"Villagers ({len(crowd)})" if crowd else "Villagers")
        if hasattr(self.canvas, "set_crowd_actors"):
            crowd_dicts = [
                {
                    "npc_name": a.npc_name,
                    "x": a.x,
                    "y": a.y,
                    "facing": a.facing,
                    "activity": a.activity,
                    "pixmap": self._crowd_sprite_qimg(a.npc_name, a.facing, season),
                }
                for a in crowd
            ]
            self.canvas.set_crowd_actors(crowd_dicts, show_crowd=self._show_crowd)
        if self._mode == "festivals" and self._selected_fest_kind == "active":
            self.festival_inspector.set_crowd_actors(crowd)

        npc_display = str(self._character.get("name") or "Character")
        sprites = {"$npc": self._sprite_qimg} if not self._sprite_qimg.isNull() else {}
        has_routine_overlay = hasattr(self.canvas, "set_routine_overlay")
        cam_ctx = (
            self._mode,
            map_name,
            self._selected_rule_id if self._mode == "daily" else "",
            self._selected_fest_kind if self._mode == "festivals" else "",
            self._selected_festival_id if self._mode == "festivals" and self._selected_fest_kind == "active" else "",
            self._festival_year if self._mode == "festivals" and self._selected_fest_kind == "active" else 0,
            self._festival_phase if self._mode == "festivals" and self._selected_fest_kind == "active" else "",
            self._selected_passive_id if self._mode == "festivals" and self._selected_fest_kind == "passive" else "",
            self._special_preview_map if self._mode == "special" else None,
        )
        should_fit = cam_ctx != self._last_camera_context
        self._last_camera_context = cam_ctx

        if self._mode == "daily":
            rule = self._pack.get_rule(self._selected_rule_id)
            if rule is None or not rule.stops:
                if hasattr(self.canvas, "clear_routine_overlay"):
                    self.canvas.clear_routine_overlay()
                self.canvas.load([], names={"$npc": npc_display}, fit=True)
                self._visible_stop_index_map = []
                return

            sim_warnings: dict[int, str] = {}
            if (
                self._sim_result is not None
                and self._sim_result.winning_rule is not None
                and self._sim_result.winning_rule.id == rule.id
            ):
                for s_i, rstop in enumerate(self._sim_result.resolved_stops):
                    if rstop.warning:
                        sim_warnings[s_i] = rstop.warning

            same_map_indices: list[int] = []
            stop_dicts: list[dict[str, Any]] = []
            for idx, st in enumerate(rule.stops):
                if st.stop_kind == "bed" or st.location.casefold() == "bed":
                    continue
                st_loc = st.location.strip()
                if st_loc.casefold() == map_name.casefold() or (
                    rule.trigger_kind in ("passive_festival", "marriage_passive_festival")
                    and map_name.casefold().startswith(st_loc.casefold())
                ):
                    same_map_indices.append(idx)
                    clip = self._assets.get_clip(st.animation_clip_id) if st.animation_clip_id else None
                    frame_val = (clip.expanded_frames()[0] if clip and clip.expanded_frames() else None)
                    stop_dicts.append({
                        "index": idx,
                        "id": st.id,
                        "name": "$npc",
                        "label": f"Stop {idx + 1}",
                        "time_label": format_clock_time(st.time, time_mode=st.time_mode),
                        "x": st.x,
                        "y": st.y,
                        "facing": st.facing,
                        "is_current": idx == self._selected_stop_index,
                        "warning": sim_warnings.get(idx, ""),
                        "frame": frame_val,
                        "flip": bool(clip.flip) if clip else False,
                        "pixel_offset": clip.pixel_offset if clip else (0, 0),
                        "laying_down": bool(clip.laying_down) if clip else False,
                        "extend_source_rect": clip.extend_source_rect if clip else (0, 0),
                    })

            paths: list[tuple[tuple[int, int], ...]] = []
            for i in range(len(same_map_indices) - 1):
                if same_map_indices[i + 1] != same_map_indices[i] + 1:
                    continue
                a = rule.stops[same_map_indices[i]]
                b = rule.stops[same_map_indices[i + 1]]
                path = None
                if self._current_collision is not None:
                    cw, ch, grid = self._current_collision
                    path = find_tile_path(grid, cw, ch, (a.x, a.y), (b.x, b.y))
                paths.append(path if path is not None else ((a.x, a.y), (b.x, b.y)))

            wander_rect = None
            if 0 <= self._selected_stop_index < len(rule.stops):
                sel_stop = rule.stops[self._selected_stop_index]
                if sel_stop.behavior_kind == "square":
                    wander_rect = (sel_stop.x, sel_stop.y, sel_stop.square_w, sel_stop.square_h)

            if has_routine_overlay:
                self.canvas.actors = []
                self.canvas.sprites = dict(sprites)
                self.canvas.set_routine_overlay(
                    stop_dicts,
                    selected_index=self._selected_stop_index if self._selected_stop_index in same_map_indices else -1,
                    paths=tuple(paths),
                    wander_rect=wander_rect,
                    patrol_points=(),
                    highlight_tiles=(),
                    temp_actors=(),
                    routine_mode=True,
                )
                if should_fit:
                    self.canvas.fit()
                elif hasattr(self.canvas, "ensure_selected_visible"):
                    self.canvas.ensure_selected_visible()
            else:
                self.canvas.sprites = dict(sprites)
                self.canvas.load(stop_dicts, names={"$npc": npc_display}, fit=should_fit)
            self._visible_stop_index_map = same_map_indices

        elif self._mode == "festivals" and self._selected_fest_kind == "active":
            entry = self._pack.get_festival(self._selected_festival_id)
            plan = entry.year1 if self._festival_year == 1 else entry.resolved_year2()
            spot = plan.setup if self._festival_phase == "set_up" else plan.main_event
            highlight_tiles = (
                tuple((tx, ty, "Winter Star walkway") for tx, ty in WINTER_STAR_CUTSCENE_WALKWAY)
                if self._selected_festival_id == "winter25"
                else ()
            )
            patrol_pts = self.festival_inspector.current_patrol_points() if entry.attends else ()
            actor_list: list[dict[str, Any]] = []
            temp_actors: list[dict[str, Any]] = []
            if entry.attends and spot is not None:
                pose_frame: int | None = None
                pose_flip = False
                px_off = (0, 0)
                ext_rect = (0, 0)
                emote_id: int | None = None
                outfit_sheet: QImage | None = None
                for act in spot.staging:
                    if act.kind == "show_frame":
                        pose_frame, pose_flip = act.frame, act.flip
                    elif act.kind == "animate" and act.frames and pose_frame is None:
                        pose_frame, pose_flip = act.frames[0], act.flip
                    elif act.kind == "position_offset":
                        px_off = (act.offset_x, act.offset_y)
                    elif act.kind == "extend_source_rect" and not act.reset_extend:
                        ext_rect = (act.extend_w, act.extend_h)
                    elif act.kind == "emote":
                        emote_id = act.emote_id
                    elif act.kind == "change_sprite" and act.sprite_asset:
                        outfit_sheet = self._load_event_outfit_qimg(act.sprite_asset)
                    elif act.kind == "add_temp_actor":
                        ta_meta = next((t for t in self._assets.temp_actors if t.id == act.temp_actor_asset_id), None)
                        tw = ta_meta.frame_width if ta_meta else 16
                        th = ta_meta.frame_height if ta_meta else 32
                        tlabel = (ta_meta.display_name or ta_meta.name) if ta_meta else (act.temp_actor_asset_id or "Prop")
                        temp_img = self._load_temp_actor_qimg(act.temp_actor_asset_id, tw, th)
                        temp_actors.append({
                            "sheet": act.temp_actor_asset_id,
                            "label": tlabel,
                            "x": act.x,
                            "y": act.y,
                            "w": tw,
                            "h": th,
                            "image": temp_img,
                        })
                actor_list.append({
                    "index": 0,
                    "id": f"fest_{self._selected_festival_id}",
                    "name": "$npc",
                    "label": npc_display,
                    "x": spot.x,
                    "y": spot.y,
                    "facing": spot.facing,
                    "is_current": True,
                    "frame": pose_frame,
                    "flip": pose_flip,
                    "pixel_offset": px_off,
                    "extend_source_rect": ext_rect,
                    "emote_id": emote_id,
                    "sheet_image": outfit_sheet,
                })
            if has_routine_overlay:
                self.canvas.actors = []
                self.canvas.sprites = dict(sprites)
                self.canvas.set_routine_overlay(
                    actor_list,
                    selected_index=0 if actor_list else -1,
                    paths=(),
                    wander_rect=None,
                    patrol_points=patrol_pts,
                    highlight_tiles=highlight_tiles,
                    temp_actors=temp_actors,
                    routine_mode=True,
                )
                if should_fit:
                    self.canvas.fit()
                elif hasattr(self.canvas, "ensure_selected_visible"):
                    self.canvas.ensure_selected_visible()
            else:
                self.canvas.sprites = dict(sprites)
                self.canvas.load(actor_list, names={"$npc": npc_display}, fit=should_fit)
            self._visible_stop_index_map = [0] if actor_list else []

        elif self._mode == "festivals" and self._selected_fest_kind == "passive":
            px, py, facing_str = self._passive_festival_preview_spot(self._selected_passive_id)
            actor_list = [{
                "index": 0,
                "id": f"passive_{self._selected_passive_id}",
                "name": "$npc",
                "label": npc_display,
                "x": px,
                "y": py,
                "facing": facing_str,
                "is_current": True,
            }]
            if has_routine_overlay:
                self.canvas.actors = []
                self.canvas.sprites = dict(sprites)
                self.canvas.set_routine_overlay(
                    actor_list,
                    selected_index=0,
                    paths=(),
                    wander_rect=None,
                    patrol_points=(),
                    highlight_tiles=(),
                    temp_actors=(),
                    routine_mode=True,
                )
                if should_fit:
                    self.canvas.fit()
            else:
                self.canvas.sprites = dict(sprites)
                self.canvas.load(actor_list, names={"$npc": npc_display}, fit=should_fit)
            self._visible_stop_index_map = [0]

        else:
            if self._mode == "special" and self._special_preview_map is not None:
                _loc, px, py, _s = self._special_preview_map
                facing_str = "down"
            else:
                px = int(self._character.get("home_x", 32) or 32)
                py = int(self._character.get("home_y", 62) or 62)
                facing_str = self._pack.special_days.home_facing
            actor_list = [{
                "index": 0,
                "id": "home",
                "name": "$npc",
                "label": npc_display,
                "x": px,
                "y": py,
                "facing": facing_str,
                "is_current": True,
            }]
            if has_routine_overlay:
                self.canvas.actors = []
                self.canvas.sprites = dict(sprites)
                self.canvas.set_routine_overlay(
                    actor_list,
                    selected_index=0,
                    paths=(),
                    wander_rect=None,
                    patrol_points=(),
                    highlight_tiles=(),
                    temp_actors=(),
                    routine_mode=True,
                )
                if should_fit:
                    self.canvas.fit()
            else:
                self.canvas.sprites = dict(sprites)
                self.canvas.load(actor_list, names={"$npc": npc_display}, fit=should_fit)
            self._visible_stop_index_map = [0]

    # === Signal Handlers ===

    def _on_sim_query_changed(self, query: DayQuery) -> None:
        self._sim_query = query
        self._sync_all_views()

    def _on_sim_time_scrubbed(self, clock_time: int) -> None:
        self._sim_time = clock_time
        rule = self._pack.get_rule(self._selected_rule_id)
        active_idx = self._active_sim_stop_index(rule)
        if self._mode == "daily" and active_idx >= 0 and active_idx != self._selected_stop_index and self.day_sim_bar.play_day_btn.isChecked():
            self._selected_stop_index = active_idx
            self.daily_inspector.load_selection(self._pack, rule, self._selected_stop_index, sim_result=self._sim_result)
        self.stop_strip.load_rule(
            rule,
            selected_stop_index=self._selected_stop_index,
            active_sim_stop_index=active_idx,
        )
        self._sync_stage_canvas()

    def _on_sim_winner_clicked(self, kind: str, target_id: str) -> None:
        if kind == "festival" and target_id in ACTIVE_FESTIVAL_BY_ID:
            self._selected_fest_kind = "active"
            self._selected_festival_id = target_id
            self._festival_year = self._sim_query.effective_year_parity()
            self.set_mode("festivals")
        elif kind == "rule":
            self._jump_to_rule_id(target_id)

    def _on_rule_selected(self, rule_id: str) -> None:
        if rule_id == self._selected_rule_id:
            return
        self._selected_rule_id = rule_id
        rule = self._pack.get_rule(rule_id)
        self._selected_stop_index = 0 if (rule is not None and rule.stops) else -1
        self._stop_anim_preview()
        self._sync_all_views()

    def _jump_to_rule_id(self, rule_id: str) -> None:
        if self._pack.get_rule(rule_id) is None:
            return
        self._selected_rule_id = rule_id
        rule = self._pack.get_rule(rule_id)
        self._selected_stop_index = 0 if (rule is not None and rule.stops) else -1
        self.set_mode("daily")

    def _jump_to_rule_key(self, schedule_key: str) -> None:
        rule = self._pack.rule_by_key(schedule_key)
        if rule is not None:
            self._jump_to_rule_id(rule.id)

    def open_rule(self, rule_id: str) -> bool:
        if not rule_id or self._pack.get_rule(rule_id) is None:
            return False
        self._jump_to_rule_id(rule_id)
        return True

    def add_after_event_routine(self, event_id: str = "", *, name: str = "") -> str:
        default_loc = str(self._character.get("home_map") or "Town")
        default_x = max(1, int(self._character.get("home_x", 32) or 32))
        default_y = max(1, int(self._character.get("home_y", 62) or 62))
        cp_conds = {"after_event_id": event_id} if event_id else {}
        new_rule = new_schedule_rule(
            "conditional_cp",
            name=name or ("Post-event routine" if event_id else "Conditional routine"),
            cp_conditions=cp_conds,
            stops=(
                new_schedule_stop(time=610, location=default_loc, x=default_x, y=default_y, facing="down"),
            ),
        )
        self._pack = replace(self._pack, rules=(*self._pack.rules, new_rule))
        self._selected_rule_id = new_rule.id
        self._selected_stop_index = 0
        self.set_mode("daily")
        self._emit_changed()
        return new_rule.id

    def _on_add_rule(self, trigger_kind: str) -> None:
        kwargs: dict[str, Any] = {}
        if trigger_kind == "passive_festival":
            kwargs["passive_festival_id"] = "DesertFestival"
            kwargs["passive_festival_day"] = 1
        elif trigger_kind == "named":
            kwargs["custom_key"] = f"routine_{len(self._pack.rules) + 1}"
        elif trigger_kind in ("weekday_hearts", "season_weekday_hearts", "day_hearts"):
            kwargs["hearts"] = 6
        default_loc = str(self._character.get("home_map") or "Town")
        default_x = max(1, int(self._character.get("home_x", 32) or 32))
        default_y = max(1, int(self._character.get("home_y", 62) or 62))
        kwargs["stops"] = (
            new_schedule_stop(time=610, location=default_loc, x=default_x, y=default_y, facing="down"),
        )
        new_rule = new_schedule_rule(trigger_kind, **kwargs)  # type: ignore[arg-type]
        self._pack = replace(self._pack, rules=(*self._pack.rules, new_rule))
        self._selected_rule_id = new_rule.id
        self._selected_stop_index = 0
        self.daily_inspector.select_tab("rule")
        self._sync_all_views()
        self._emit_changed()

    def _on_duplicate_rule(self, rule_id: str) -> None:
        src = self._pack.get_rule(rule_id)
        if src is None:
            return
        cloned_stops = tuple(replace(s, id=str(uuid.uuid4())) for s in src.stops)
        dup = replace(src, id=str(uuid.uuid4()), name=f"{src.name} (Copy)"[:120], stops=cloned_stops)
        self._pack = replace(self._pack, rules=(*self._pack.rules, dup))
        self._selected_rule_id = dup.id
        self._selected_stop_index = 0 if dup.stops else -1
        self._sync_all_views()
        self._emit_changed()

    def _on_delete_rule(self, rule_id: str) -> None:
        rules = [r for r in self._pack.rules if r.id != rule_id]
        if len(rules) == len(self._pack.rules):
            return
        self._pack = replace(self._pack, rules=tuple(rules))
        self._selected_rule_id = rules[0].id if rules else ""
        self._selected_stop_index = 0 if (rules and rules[0].stops) else -1
        self._sync_all_views()
        self._emit_changed()

    def _on_rule_updated(self, updated_rule: ScheduleRule) -> None:
        rules = tuple(updated_rule if r.id == updated_rule.id else r for r in self._pack.rules)
        self._pack = replace(self._pack, rules=rules)
        self._sync_all_views()
        self._emit_changed()

    def _on_stop_selected(self, stop_index: int) -> None:
        rule = self._pack.get_rule(self._selected_rule_id)
        if rule is None or not (0 <= stop_index < len(rule.stops)):
            return
        self._selected_stop_index = stop_index
        self.daily_inspector.select_tab("stop")
        self._stop_anim_preview()
        self._sync_all_views()
        if self._dialogue_preview_open:
            self._set_dialogue_preview(True, rule.stops[stop_index].dialogue_text)

    def _next_stop_time(self, rule: ScheduleRule) -> int:
        if not rule.stops:
            return 610
        last_t = max((s.time for s in rule.stops if s.time > 0), default=610)
        h, m = divmod(last_t, 100)
        total = min(1500, h * 60 + m + 120)
        nh, nm = divmod(total, 60)
        return nh * 100 + nm

    def _on_add_stop(self) -> None:
        rule = self._pack.get_rule(self._selected_rule_id)
        if rule is None or len(rule.stops) >= 100:
            return
        loc = str(self._character.get("home_map") or "Town")
        x = max(1, int(self._character.get("home_x", 32) or 32))
        y = max(1, int(self._character.get("home_y", 62) or 62))
        if rule.stops:
            prev = rule.stops[-1]
            if prev.stop_kind != "bed" and prev.location.strip():
                loc, x, y = prev.location, prev.x, prev.y
        stop = new_schedule_stop(time=self._next_stop_time(rule), location=loc, x=x, y=y, facing="down")
        updated = replace(rule, stops=(*rule.stops, stop))
        self._selected_stop_index = len(updated.stops) - 1
        self.daily_inspector.select_tab("stop")
        self._on_rule_updated(updated)

    def _on_add_bed_stop(self) -> None:
        rule = self._pack.get_rule(self._selected_rule_id)
        if rule is None or len(rule.stops) >= 100:
            return
        stop = new_schedule_stop(time=max(2200, self._next_stop_time(rule)), stop_kind="bed", location="bed")
        updated = replace(rule, stops=(*rule.stops, stop))
        self._selected_stop_index = len(updated.stops) - 1
        self.daily_inspector.select_tab("stop")
        self._on_rule_updated(updated)

    def _on_duplicate_stop(self) -> None:
        rule = self._pack.get_rule(self._selected_rule_id)
        if rule is None or not (0 <= self._selected_stop_index < len(rule.stops)) or len(rule.stops) >= 100:
            return
        src = rule.stops[self._selected_stop_index]
        h, m = divmod(max(610, src.time), 100)
        total = min(1560, h * 60 + m + 60)
        nh, nm = divmod(total, 60)
        dup = replace(src, id=str(uuid.uuid4()), time=nh * 100 + nm, time_mode=("depart" if src.time_mode == "start_of_day" else src.time_mode))
        stops = list(rule.stops)
        stops.insert(self._selected_stop_index + 1, dup)
        self._selected_stop_index += 1
        self._on_rule_updated(replace(rule, stops=tuple(stops)))

    def _on_delete_stop(self) -> None:
        rule = self._pack.get_rule(self._selected_rule_id)
        if rule is None or not (0 <= self._selected_stop_index < len(rule.stops)):
            return
        stops = list(rule.stops)
        stops.pop(self._selected_stop_index)
        self._selected_stop_index = min(self._selected_stop_index, len(stops) - 1)
        self._on_rule_updated(replace(rule, stops=tuple(stops)))

    def _on_stop_updated(self, stop_index: int, updated_stop: ScheduleStop) -> None:
        rule = self._pack.get_rule(self._selected_rule_id)
        if rule is None or not (0 <= stop_index < len(rule.stops)):
            return
        stops = list(rule.stops)
        stops[stop_index] = updated_stop
        self._on_rule_updated(replace(rule, stops=tuple(stops)))

    def _on_assets_updated(self, assets: EventAssetPack) -> None:
        self._assets = assets
        npc_slug = _slugify(str(self._character.get("internal_name") or self._character.get("name") or "npc"))
        self.daily_inspector.set_media_context(assets=assets, npc_slug=npc_slug)
        self.festival_inspector.set_media_context(assets=assets, npc_slug=npc_slug)
        self._sync_all_views()
        self._emit_changed()

    def _on_pack_replaced(self, pack: RoutinePack) -> None:
        self._pack = pack
        self._sync_all_views()
        self._emit_changed()

    # === Festival & Special Days Handlers ===

    def _on_active_festival_selected(self, festival_id: str) -> None:
        self._selected_fest_kind = "active"
        self._selected_festival_id = festival_id
        fdef = ACTIVE_FESTIVAL_BY_ID[festival_id]
        if not fdef.has_main_event:
            self._festival_phase = "set_up"
        self._stop_anim_preview()
        self._sync_all_views()

    def _on_passive_festival_selected(self, passive_id: str) -> None:
        self._selected_fest_kind = "passive"
        self._selected_passive_id = passive_id
        self._stop_anim_preview()
        self._sync_all_views()

    def _on_festival_view_changed(self, fid: str, year_num: int, phase: str) -> None:
        self._selected_festival_id = fid
        self._festival_year = year_num
        self._festival_phase = phase
        self._stop_anim_preview()
        self._sync_stage_canvas()

    def _on_passive_rule_jump(self, passive_id: str, day_num: int, married: bool) -> None:
        trigger = "marriage_passive_festival" if married else "passive_festival"
        existing = next(
            (
                r
                for r in self._pack.rules
                if r.trigger_kind == trigger
                and r.passive_festival_id.casefold() == passive_id.casefold()
                and r.passive_festival_day == day_num
            ),
            None,
        )
        if existing is None:
            pf = PASSIVE_FESTIVAL_BY_ID[passive_id]
            stop = new_schedule_stop(time=pf.start_time, location=pf.target_location, x=18, y=20, facing="down")
            existing = new_schedule_rule(
                trigger,  # type: ignore[arg-type]
                passive_festival_id=passive_id,
                passive_festival_day=day_num,
                married=married,
                stops=(stop,),
            )
            self._pack = replace(self._pack, rules=(*self._pack.rules, existing))
            self._emit_changed()
        self._selected_rule_id = existing.id
        self._selected_stop_index = 0 if existing.stops else -1
        self.set_mode("daily")

    def _on_open_green_rain_rule(self) -> None:
        existing = next((r for r in self._pack.rules if r.trigger_kind == "green_rain_y1"), None)
        if existing is None:
            stop = new_schedule_stop(time=610, location="Saloon", x=14, y=18, facing="down")
            existing = new_schedule_rule("green_rain_y1", stops=(stop,))
            self._pack = replace(self._pack, rules=(*self._pack.rules, existing))
            self._emit_changed()
        self._selected_rule_id = existing.id
        self._selected_stop_index = 0 if existing.stops else -1
        self.set_mode("daily")

    def _on_special_map_preview(self, location: str, x: int, y: int, season: str) -> None:
        self._special_preview_map = (location, x, y, season)
        self._sync_stage_canvas()

    # === Map Toolbar, Canvas Interaction, Animation & Dialogue Preview ===

    def _on_fit_clicked(self) -> None:
        if self.canvas.actors or getattr(self.canvas, "_routine_stops", None):
            self.canvas.fit()
        else:
            self.canvas.fit_map()

    def _on_walkable_toggled(self, checked: bool) -> None:
        self.canvas.set_collision_overlay_visible(checked)

    def _on_villagers_toggled(self, checked: bool) -> None:
        self._show_crowd = bool(checked)
        if hasattr(self.canvas, "set_show_crowd"):
            self.canvas.set_show_crowd(self._show_crowd)

    def _on_patrol_pick_toggled(self, enabled: bool) -> None:
        if hasattr(self.canvas, "set_patrol_pick_mode"):
            self.canvas.set_patrol_pick_mode(bool(enabled))

    def _on_canvas_stop_selected(self, overlay_index: int) -> None:
        if self._mode != "daily":
            return
        if hasattr(self.canvas, "set_routine_overlay"):
            self._on_stop_selected(overlay_index)
            return
        if 0 <= overlay_index < len(self._visible_stop_index_map):
            self._on_stop_selected(self._visible_stop_index_map[overlay_index])

    def _on_canvas_stop_moved(self, overlay_index: int, tx: int, ty: int) -> None:
        if self._mode == "daily":
            if hasattr(self.canvas, "set_routine_overlay"):
                s_idx = overlay_index
            else:
                s_idx = self._visible_stop_index_map[overlay_index] if 0 <= overlay_index < len(self._visible_stop_index_map) else -1
            rule = self._pack.get_rule(self._selected_rule_id)
            if rule is not None and 0 <= s_idx < len(rule.stops):
                self._selected_stop_index = s_idx
                self._on_stop_updated(s_idx, replace(rule.stops[s_idx], x=int(tx), y=int(ty)))
        elif self._mode == "festivals" and self._selected_fest_kind == "active":
            self.festival_inspector.set_spot_tile_from_map(int(tx), int(ty))

    def _on_canvas_offset_changed(self, ox: int, oy: int) -> None:
        if self._mode == "festivals" and self._selected_fest_kind == "active":
            self.festival_inspector.apply_offset_from_canvas(int(ox), int(oy))
        elif self._mode == "daily":
            rule = self._pack.get_rule(self._selected_rule_id)
            if rule is not None and 0 <= self._selected_stop_index < len(rule.stops):
                stop = rule.stops[self._selected_stop_index]
                clip = self._assets.get_clip(stop.animation_clip_id) if stop.animation_clip_id else None
                if clip is not None:
                    updated_clip = replace(clip, pixel_offset=(int(ox), int(oy)))
                    clips = tuple(updated_clip if c.id == clip.id else c for c in self._assets.clips)
                    self._on_assets_updated(replace(self._assets, clips=clips))

    def _on_canvas_patrol_tile_clicked(self, tx: int, ty: int) -> None:
        if self._mode == "festivals" and self._selected_fest_kind == "active":
            self.festival_inspector.append_patrol_tile_from_canvas(int(tx), int(ty))

    def _on_toolbar_anim_toggled(self, checked: bool) -> None:
        if not checked:
            self._stop_anim_preview()
            return
        if self._mode == "daily":
            rule = self._pack.get_rule(self._selected_rule_id)
            clip = None
            if rule is not None and 0 <= self._selected_stop_index < len(rule.stops):
                stop = rule.stops[self._selected_stop_index]
                clip = self._assets.get_clip(stop.animation_clip_id) if stop.animation_clip_id else None
            self._start_anim_preview(clip)
        elif self._mode == "festivals" and self._selected_fest_kind == "active":
            entry = self._pack.get_festival(self._selected_festival_id)
            plan = entry.year1 if self._festival_year == 1 else entry.resolved_year2()
            spot = plan.setup if self._festival_phase == "set_up" else plan.main_event
            first_anim = next((a for a in (spot.staging if spot else ()) if a.kind in ("animate", "show_frame")), None)
            if first_anim is not None:
                self._on_staging_preview_requested(first_anim)
            else:
                self._start_anim_preview(None)

    def _on_anim_preview_toggled(self, playing: bool, clip: AnimationClip | None) -> None:
        if playing:
            self._start_anim_preview(clip)
        else:
            self._stop_anim_preview()

    def _on_staging_preview_requested(self, action: FestivalStagingAction | None) -> None:
        if action is None:
            self._stop_anim_preview()
            return
        if action.kind == "show_frame":
            self._start_raw_anim_preview(loop_frames=(action.frame,), flip=action.flip, loop=False)
        elif action.kind == "animate":
            clip = self._assets.get_clip(action.clip_id) if action.clip_id else None
            frames = action.frames or (clip.expanded_frames() if clip else (0,))
            self._start_raw_anim_preview(
                loop_frames=frames,
                frame_ms=action.frame_ms,
                flip=action.flip,
                loop=action.loop,
            )
        elif action.kind == "position_offset":
            self._start_raw_anim_preview(loop_frames=(0,), pixel_offset=(action.offset_x, action.offset_y), loop=False)
        elif action.kind == "extend_source_rect":
            self._start_raw_anim_preview(loop_frames=(0,), extend_source_rect=(action.extend_w, action.extend_h), loop=False)

    def _start_anim_preview(self, clip: AnimationClip | None) -> None:
        if clip is None:
            self._start_raw_anim_preview(loop_frames=(0, 1, 2, 3), frame_ms=150, loop=True)
            return
        self._start_raw_anim_preview(
            loop_frames=clip.expanded_frames() or (0,),
            intro_frames=clip.expanded_intro_frames(),
            outro_frames=clip.expanded_outro_frames(),
            frame_ms=clip.frame_ms,
            flip=clip.flip,
            pixel_offset=clip.pixel_offset,
            laying_down=clip.laying_down,
            extend_source_rect=clip.extend_source_rect,
            loop=(clip.mode == "loop"),
        )

    def _start_raw_anim_preview(
        self,
        *,
        loop_frames: tuple[int, ...] = (0,),
        intro_frames: tuple[int, ...] = (),
        outro_frames: tuple[int, ...] = (),
        frame_ms: int = 150,
        flip: bool = False,
        pixel_offset: tuple[int, int] = (0, 0),
        laying_down: bool = False,
        extend_source_rect: tuple[int, int] = (0, 0),
        loop: bool = True,
    ) -> None:
        self._anim_playing = True
        with QSignalBlocker(self.play_anim_btn):
            self.play_anim_btn.setChecked(True)
            self.play_anim_btn.setText("■ Stop Anim")
        self.daily_inspector.set_play_on_map_active(True)
        if hasattr(self.canvas, "start_routine_clip_preview"):
            self.canvas.start_routine_clip_preview(
                loop_frames=loop_frames,
                intro_frames=intro_frames,
                outro_frames=outro_frames,
                frame_ms=frame_ms,
                flip=flip,
                pixel_offset=pixel_offset,
                laying_down=laying_down,
                extend_source_rect=extend_source_rect,
                loop=loop,
            )

    def _stop_anim_preview(self) -> None:
        self._anim_playing = False
        with QSignalBlocker(self.play_anim_btn):
            self.play_anim_btn.setChecked(False)
            self.play_anim_btn.setText("▶ Play Anim")
        self.daily_inspector.set_play_on_map_active(False)
        if hasattr(self.canvas, "stop_routine_clip_preview"):
            self.canvas.stop_routine_clip_preview()

    def _set_dialogue_preview(self, visible: bool, raw_text: str) -> None:
        self._dialogue_preview_open = bool(visible)
        self._dialogue_preview_text = raw_text
        self.daily_inspector.set_dialogue_preview_active(self._dialogue_preview_open)
        if not self._dialogue_preview_open:
            self.dialogue_preview_bar.setVisible(False)
            return
        npc_name = str(self._character.get("name") or "Character")
        readable = preview_dialogue(raw_text, farmer_name="Farmer", farmer_gender="female")
        self.dialogue_preview_caption.setText(
            f"In-Game Dialogue Preview · {readable[:48] + '…' if len(readable) > 48 else (readable or 'Empty line')}"
        )
        self.dialogue_box_preview.set_dialogue(
            raw_text or "Write a line to preview it in Stardew's dialogue box.",
            name=npc_name,
            reset_page=True,
        )
        self.dialogue_preview_bar.setVisible(True)
