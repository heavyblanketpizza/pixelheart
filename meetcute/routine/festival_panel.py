"""Active Festivals (Year 1 & Year 2), Passive Festivals, Tabbed Scene Staging Studio & Special Festival Rules."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any
import uuid

from PIL import Image
from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.event_assets import EventAssetPack
from meetcute_core.game_clock import clock_label
from meetcute_core.routine import (
    ACTIVE_FESTIVAL_BY_ID,
    ACTIVE_FESTIVAL_DEFS,
    ActiveFestivalEntry,
    DesertVendorShopItem,
    FACINGS,
    FestivalSpot,
    FestivalStagingAction,
    FestivalYearPlan,
    PASSIVE_FESTIVAL_BY_ID,
    PASSIVE_FESTIVAL_DEFS,
    PatrolStep,
    RoutinePack,
    STAGING_ACTION_KINDS,
)
from meetcute_core.routine_sim import WINTER_STAR_CUTSCENE_WALKWAY
from .daily_panel import CodecDialogueEdit, RoutineAnimationDialog
from .sprite_preview import AnimatedSpritePreview, QuickPoseStrip
from ..schedule_time import install_wheel_guard
from ..skin import COLORS
from ..widgets import card, label


_SEASON_DOT_COLOR: dict[str, str] = {
    "spring": "#d46a84",
    "summer": "#d4922a",
    "fall": "#b8552a",
    "winter": "#4e8ca8",
}

_STAGING_GROUPS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("Poses, Animations & Costumes", (
        ("show_frame", "Hold pose (showFrame)"),
        ("animate", "Loop animation (animate)"),
        ("change_sprite", "Festival costume (changeSprite)"),
        ("extend_source_rect", "Wide / tall pose (extendSourceRect)"),
    )),
    ("Movement & Placement", (
        ("advanced_move", "Patrol route (advancedMove)"),
        ("position_offset", "Nudge pixels (positionOffset)"),
        ("move", "Walk step (move)"),
        ("warp", "Move instantly (warp)"),
        ("face_direction", "Turn direction (faceDirection)"),
    )),
    ("Reactions & Festival Props", (
        ("emote", "Show emote (emote)"),
        ("jump", "Small hop (jump)"),
        ("shake", "Shake character (shake)"),
        ("add_temp_actor", "Festival prop / creature (addTemporaryActor)"),
    )),
)

_STAGING_LABEL_BY_KIND: dict[str, str] = {
    k: cap.split(" (", 1)[0]
    for _grp, items in _STAGING_GROUPS
    for k, cap in items
}

_EMOTE_OPTIONS: tuple[tuple[str, int], ...] = (
    ("Happy", 32),
    ("Heart", 20),
    ("Music Note", 56),
    ("Exclamation !", 16),
    ("Question ?", 8),
    ("Angry", 12),
    ("Sad", 28),
    ("Sleep zZ", 24),
    ("Sweat Drop", 4),
    ("Ellipsis …", 40),
    ("Speech Bubble", 52),
    ("Star", 60),
)
_EMOTE_NAME_BY_ID: dict[int, str] = {eid: caption for caption, eid in _EMOTE_OPTIONS}

_FACING_BUTTONS: tuple[tuple[str, str, str], ...] = (
    ("up", "↑", "Up"),
    ("right", "→", "Right"),
    ("down", "↓", "Down"),
    ("left", "←", "Left"),
)


def _set_tone(widget: QWidget, tone: str) -> None:
    if widget.property("tone") != tone:
        widget.setProperty("tone", tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def _qt_escape(text: str) -> str:
    return str(text or "").replace("&", "&&")


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()


def _shrinkable_combo(combo: QComboBox, min_chars: int = 8) -> QComboBox:
    combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(min_chars)
    combo.setMinimumWidth(0)
    return combo


def _shrinkable_edit(edit: QLineEdit) -> QLineEdit:
    edit.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    edit.setMinimumWidth(0)
    return edit


def _shrinkable_spin(spin: QSpinBox, min_w: int = 52) -> QSpinBox:
    spin.setMinimumWidth(min_w)
    spin.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return spin


def _wrap_card_labels(container: QWidget) -> None:
    for lbl in container.findChildren(QLabel):
        lbl.setWordWrap(True)
        lbl.setMinimumWidth(0)


def _season_dot_icon(season: str) -> QIcon:
    pix = QPixmap(12, 12)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(_SEASON_DOT_COLOR.get(season, COLORS["cedar_mid"])))
    p.drawEllipse(1, 1, 10, 10)
    p.end()
    return QIcon(pix)


def _short_hours(start_t: int, end_t: int) -> str:
    sh, sm = divmod(start_t, 100)
    eh, em = divmod(end_t, 100)
    return f"{clock_label(sh * 60 + sm)} – {clock_label(eh * 60 + em)}"


class FestivalRosterWidget(QWidget):
    """Chronological 4-season roster of all 8 Active Festivals + all 4 Passive Festivals."""

    activeFestivalSelected = Signal(str)
    passiveFestivalSelected = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAccessibleName("Active and Passive Festivals roster")
        self._loading = False
        self._selected_kind = "active"
        self._selected_id = "spring13"
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        root.addWidget(label("ACTIVE FESTIVALS (8)", "eyebrow"))
        self.active_list = QListWidget()
        self.active_list.setAccessibleName("Active Festivals list")
        self.active_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.active_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.active_list.currentItemChanged.connect(self._on_active_selected)
        root.addWidget(self.active_list, 3)

        root.addWidget(label("PASSIVE FESTIVALS (4)", "eyebrow"))
        self.passive_list = QListWidget()
        self.passive_list.setAccessibleName("Passive Festivals list")
        self.passive_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.passive_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.passive_list.setMaximumHeight(176)
        self.passive_list.currentItemChanged.connect(self._on_passive_selected)
        root.addWidget(self.passive_list, 1)

    def load_pack(
        self,
        pack: RoutinePack,
        *,
        selected_kind: str = "active",
        selected_id: str = "spring13",
    ) -> None:
        self._loading = True
        self._selected_kind = selected_kind
        self._selected_id = selected_id
        try:
            with QSignalBlocker(self.active_list):
                self.active_list.clear()
                sel_active_row = -1
                for idx, fdef in enumerate(ACTIVE_FESTIVAL_DEFS):
                    entry = pack.get_festival(fdef.id)
                    status = "Attends" if entry.attends else "Skip"
                    y2_tag = " · Y2" if entry.year2_override else ""
                    stg_count = (
                        len(entry.year1.setup.staging if entry.year1.setup else ())
                        + len(entry.year1.main_event.staging if entry.year1.main_event else ())
                    )
                    stg_tag = f" · {stg_count} anim/fx" if (entry.attends and stg_count) else ""
                    date_str = f"{fdef.season[:3].title()} {fdef.day}"
                    item = QListWidgetItem(
                        _season_dot_icon(fdef.season),
                        f"{date_str} · {fdef.name}\n   {status}{y2_tag}{stg_tag}",
                    )
                    item.setData(Qt.ItemDataRole.UserRole, fdef.id)
                    item.setForeground(QBrush(QColor(COLORS["text"] if entry.attends else COLORS["muted"])))
                    self.active_list.addItem(item)
                    if selected_kind == "active" and selected_id == fdef.id:
                        sel_active_row = idx
                if sel_active_row >= 0:
                    self.active_list.setCurrentRow(sel_active_row)

            with QSignalBlocker(self.passive_list):
                self.passive_list.clear()
                sel_passive_row = -1
                for idx, pf in enumerate(PASSIVE_FESTIVAL_DEFS):
                    rule_count = sum(
                        1
                        for r in pack.rules
                        if r.enabled
                        and r.trigger_kind in ("passive_festival", "marriage_passive_festival")
                        and r.passive_festival_id.casefold() == pf.id.casefold()
                    )
                    vendor_tag = " · Vendor" if (pf.id == "DesertFestival" and pack.special_days.desert_vendor_enabled) else ""
                    date_str = f"{pf.season[:3].title()} {pf.start_day}–{pf.end_day}"
                    rule_str = f"{rule_count} rule{'s' if rule_count != 1 else ''}" if rule_count else "No rules"
                    item = QListWidgetItem(
                        _season_dot_icon(pf.season),
                        f"{date_str} · {pf.name}\n   {rule_str}{vendor_tag}",
                    )
                    item.setData(Qt.ItemDataRole.UserRole, pf.id)
                    self.passive_list.addItem(item)
                    if selected_kind == "passive" and selected_id == pf.id:
                        sel_passive_row = idx
                if sel_passive_row >= 0:
                    self.passive_list.setCurrentRow(sel_passive_row)
        finally:
            self._loading = False

    def _on_active_selected(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if self._loading or current is None:
            return
        fid = current.data(Qt.ItemDataRole.UserRole)
        if isinstance(fid, str) and fid:
            with QSignalBlocker(self.passive_list):
                self.passive_list.clearSelection()
                self.passive_list.setCurrentRow(-1)
            self._selected_kind = "active"
            self._selected_id = fid
            self.activeFestivalSelected.emit(fid)

    def _on_passive_selected(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if self._loading or current is None:
            return
        pfid = current.data(Qt.ItemDataRole.UserRole)
        if isinstance(pfid, str) and pfid:
            with QSignalBlocker(self.active_list):
                self.active_list.clearSelection()
                self.active_list.setCurrentRow(-1)
            self._selected_kind = "passive"
            self._selected_id = pfid
            self.passiveFestivalSelected.emit(pfid)


class FestivalInspector(QWidget):
    """Tabbed Festival Studio inspector: [Spot & Staging] [Dialogue] [Special] + Passive Festival & Vendor page."""

    packChanged = Signal(object)                     # RoutinePack
    assetsChanged = Signal(object)                   # EventAssetPack
    viewSelectionChanged = Signal(str, int, str)     # (festival_id, year_num, phase)
    patrolPickModeToggled = Signal(bool)
    stagingPreviewRequested = Signal(object)         # FestivalStagingAction | None
    dialoguePreviewToggled = Signal(bool, str)
    passiveRuleJumpRequested = Signal(str, int, bool)  # (passive_id, day_0_to_3, married)
    openSpritesRequested = Signal(int, str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAccessibleName("Festival inspector")
        self.setMinimumWidth(0)

        self._loading = False
        self._pack: RoutinePack = RoutinePack()
        self._assets: EventAssetPack = EventAssetPack()
        self._character: dict[str, Any] = {}
        self._outfit_frame_counts: dict[str, int] = {}
        self._sprite_image: Image.Image | None = None
        self._sprite_path: Path | None = None
        self._project_root: Path | None = None
        self._game_root: Path | None = None
        self._npc_slug: str = "npc"

        self._mode: str = "active"
        self._festival_id: str = "spring13"
        self._passive_id: str = "DesertFestival"
        self._year_num: int = 1
        self._phase: str = "set_up"
        self._selected_staging_idx: int = -1
        self._crowd_actors: tuple[Any, ...] = ()

        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.stack = QStackedWidget()
        self.stack.setMinimumWidth(0)
        self.stack.addWidget(self._build_active_page())
        self.stack.addWidget(self._build_passive_page())
        outer.addWidget(self.stack, 1)

    # === Active Festival Page (Pinned Header + Sub-Tabs) ===

    def _build_active_page(self) -> QWidget:
        page = QWidget()
        page.setMinimumWidth(0)
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Pinned Compact Festival Header (Attend + Year 1/2 + Set-Up/Main Event + Sub-tabs)
        head_card = QFrame()
        head_card.setObjectName("festInspectorHead")
        head_card.setStyleSheet(
            f"QFrame#festInspectorHead {{ background: {COLORS['paper']}; border-bottom: 1px solid {COLORS['rule']}; }}"
            "QFrame#festInspectorHead QToolButton#painterToggle { min-height: 20px; max-height: 24px; padding: 1px 6px; }"
        )
        hl = QVBoxLayout(head_card)
        hl.setContentsMargins(10, 7, 10, 7)
        hl.setSpacing(5)

        title_row = QHBoxLayout()
        self.fest_title_lbl = label("Egg Festival", "sectionTitle", True)
        self.fest_title_lbl.setMinimumWidth(0)
        title_row.addWidget(self.fest_title_lbl, 1)
        self.attends_chk = QCheckBox("Attends")
        self.attends_chk.setAccessibleName("Character attends this festival")
        self.attends_chk.toggled.connect(self._on_attends_toggled)
        title_row.addWidget(self.attends_chk)
        hl.addLayout(title_row)

        self.fest_meta_lbl = label("Spring 13 · 9:00 AM – 2:00 PM · Town-EggFestival", "muted", True)
        self.fest_meta_lbl.setMinimumWidth(0)
        hl.addWidget(self.fest_meta_lbl)

        # Year 1 / Year 2 + Phase toggles cleanly paired
        yp_row = QHBoxLayout()
        yp_row.setSpacing(4)
        self.year_group = QButtonGroup(self)
        self.y1_btn = QToolButton()
        self.y1_btn.setText("Y1")
        self.y1_btn.setToolTip("Year 1 (Odd years)")
        self.y1_btn.setCheckable(True)
        self.y1_btn.setChecked(True)
        self.y1_btn.setObjectName("painterToggle")
        self.y1_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.y1_btn.clicked.connect(lambda: self.select_year(1))
        self.y2_btn = QToolButton()
        self.y2_btn.setText("Y2")
        self.y2_btn.setToolTip("Year 2 (Even years)")
        self.y2_btn.setCheckable(True)
        self.y2_btn.setObjectName("painterToggle")
        self.y2_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.y2_btn.clicked.connect(lambda: self.select_year(2))
        self.year_group.addButton(self.y1_btn)
        self.year_group.addButton(self.y2_btn)
        yp_row.addWidget(self.y1_btn, 1)
        yp_row.addWidget(self.y2_btn, 1)

        self.phase_row_widget = QWidget()
        prl = QHBoxLayout(self.phase_row_widget)
        prl.setContentsMargins(4, 0, 0, 0)
        prl.setSpacing(4)
        self.phase_group = QButtonGroup(self)
        self.setup_phase_btn = QToolButton()
        self.setup_phase_btn.setText("Set-Up")
        self.setup_phase_btn.setCheckable(True)
        self.setup_phase_btn.setChecked(True)
        self.setup_phase_btn.setObjectName("painterToggle")
        self.setup_phase_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setup_phase_btn.clicked.connect(lambda: self.select_phase("set_up"))
        self.main_phase_btn = QToolButton()
        self.main_phase_btn.setText("Main Event")
        self.main_phase_btn.setCheckable(True)
        self.main_phase_btn.setObjectName("painterToggle")
        self.main_phase_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.main_phase_btn.clicked.connect(lambda: self.select_phase("main_event"))
        self.phase_group.addButton(self.setup_phase_btn)
        self.phase_group.addButton(self.main_phase_btn)
        prl.addWidget(self.setup_phase_btn, 2)
        prl.addWidget(self.main_phase_btn, 3)
        yp_row.addWidget(self.phase_row_widget, 3)
        hl.addLayout(yp_row)

        # Year 2 inheritance strip
        self.y2_bar = QFrame()
        self.y2_bar.setObjectName("statTile")
        y2l = QHBoxLayout(self.y2_bar)
        y2l.setContentsMargins(8, 3, 8, 3)
        y2l.setSpacing(6)
        self.y2_status_lbl = label("Matches Year 1", "muted")
        y2l.addWidget(self.y2_status_lbl, 1)
        self.customize_y2_btn = QToolButton()
        self.customize_y2_btn.setText("Customize Y2")
        self.customize_y2_btn.setObjectName("painterToggle")
        self.customize_y2_btn.clicked.connect(self._customize_year2)
        y2l.addWidget(self.customize_y2_btn)
        self.reset_y2_btn = QToolButton()
        self.reset_y2_btn.setText("Reset")
        self.reset_y2_btn.setObjectName("painterToggle")
        self.reset_y2_btn.clicked.connect(self._reset_year2)
        y2l.addWidget(self.reset_y2_btn)
        self.y2_bar.setVisible(False)
        hl.addWidget(self.y2_bar)

        # Sub-tab switcher: [Spot & Staging] [Dialogue] [Special]
        sub_row = QHBoxLayout()
        sub_row.setSpacing(4)
        self._fest_tab_group = QButtonGroup(self)
        self.fest_staging_tab_btn = QToolButton()
        self.fest_staging_tab_btn.setText("Staging")
        self.fest_staging_tab_btn.setToolTip("Festival Spot, Costumes, Animations & Scene Staging")
        self.fest_staging_tab_btn.setCheckable(True)
        self.fest_staging_tab_btn.setChecked(True)
        self.fest_staging_tab_btn.setObjectName("painterToggle")
        self.fest_staging_tab_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.fest_staging_tab_btn.clicked.connect(lambda: self._select_fest_tab(0))

        self.fest_dlg_tab_btn = QToolButton()
        self.fest_dlg_tab_btn.setText("Dialogue")
        self.fest_dlg_tab_btn.setCheckable(True)
        self.fest_dlg_tab_btn.setObjectName("painterToggle")
        self.fest_dlg_tab_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.fest_dlg_tab_btn.clicked.connect(lambda: self._select_fest_tab(1))

        self.fest_special_tab_btn = QToolButton()
        self.fest_special_tab_btn.setText("Special")
        self.fest_special_tab_btn.setCheckable(True)
        self.fest_special_tab_btn.setObjectName("painterToggle")
        self.fest_special_tab_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.fest_special_tab_btn.clicked.connect(lambda: self._select_fest_tab(2))

        for b in (self.fest_staging_tab_btn, self.fest_dlg_tab_btn, self.fest_special_tab_btn):
            self._fest_tab_group.addButton(b)
            sub_row.addWidget(b, 1)
        hl.addLayout(sub_row)
        root.addWidget(head_card)

        self.active_body = QStackedWidget()
        self.active_body.setMinimumWidth(0)
        self.active_body.addWidget(self._wrap_scroll(self._build_staging_tab()))
        self.active_body.addWidget(self._wrap_scroll(self._build_dialogue_tab()))
        self.active_body.addWidget(self._wrap_scroll(self._build_special_tab()))
        root.addWidget(self.active_body, 1)
        return page

    @staticmethod
    def _wrap_scroll(inner: QWidget) -> QScrollArea:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setWidget(inner)
        return sc

    def _select_fest_tab(self, idx: int) -> None:
        self.active_body.setCurrentIndex(idx)
        for i, b in enumerate((self.fest_staging_tab_btn, self.fest_dlg_tab_btn, self.fest_special_tab_btn)):
            with QSignalBlocker(b):
                b.setChecked(i == idx)

    def active_subtab_index(self) -> int:
        return self.active_body.currentIndex()

    def select_subtab(self, idx: int) -> None:
        self._select_fest_tab(max(0, min(2, int(idx))))

    def _build_staging_tab(self) -> QWidget:
        host = QWidget()
        host.setMinimumWidth(0)
        abl = QVBoxLayout(host)
        abl.setContentsMargins(8, 8, 8, 14)
        abl.setSpacing(10)

        # Placement card
        spot_card = QFrame()
        spot_card.setObjectName("card")
        spl = QVBoxLayout(spot_card)
        spl.setContentsMargins(10, 8, 10, 10)
        spl.setSpacing(6)
        spl.addWidget(label("Festival spot (click or drag on map)", "fieldLabel", True))

        tile_row = QHBoxLayout()
        tile_row.setSpacing(6)
        tile_row.addWidget(label("X", "muted"))
        self.spot_x_spin = _shrinkable_spin(QSpinBox(), 56)
        self.spot_x_spin.setRange(0, 4095)
        self.spot_x_spin.setAccessibleName("Festival spot tile X")
        install_wheel_guard(self.spot_x_spin)
        self.spot_x_spin.valueChanged.connect(self._on_spot_edited)
        tile_row.addWidget(self.spot_x_spin, 1)

        tile_row.addWidget(label("Y", "muted"))
        self.spot_y_spin = _shrinkable_spin(QSpinBox(), 56)
        self.spot_y_spin.setRange(0, 4095)
        self.spot_y_spin.setAccessibleName("Festival spot tile Y")
        install_wheel_guard(self.spot_y_spin)
        self.spot_y_spin.valueChanged.connect(self._on_spot_edited)
        tile_row.addWidget(self.spot_y_spin, 1)
        spl.addLayout(tile_row)

        facing_row = QHBoxLayout()
        facing_row.setSpacing(4)
        facing_row.addWidget(label("Facing:", "muted"))
        self.spot_facing_group = QButtonGroup(self)
        self.spot_facing_btns: dict[str, QToolButton] = {}
        for fkey, arrow, fname in _FACING_BUTTONS:
            fb = QToolButton()
            fb.setText(arrow)
            fb.setCheckable(True)
            fb.setFixedSize(34, 26)
            fb.setObjectName("painterToggle")
            fb.setToolTip(f"Face {fname}")
            fb.setAccessibleName(f"Festival spot facing {fname}")
            fb.clicked.connect(lambda _=False, f=fkey: self._on_spot_edited())
            self.spot_facing_group.addButton(fb)
            self.spot_facing_btns[fkey] = fb
            facing_row.addWidget(fb)
        facing_row.addStretch(1)
        spl.addLayout(facing_row)

        self.overlap_badge = label("Spot clear", "badge", True)
        self.overlap_badge.setMinimumWidth(0)
        spl.addWidget(self.overlap_badge)
        abl.addWidget(spot_card)

        # Scene Animations, Special Sprites & Staging Card
        staging_card = QFrame()
        staging_card.setObjectName("card")
        stl = QVBoxLayout(staging_card)
        stl.setContentsMargins(10, 8, 10, 10)
        stl.setSpacing(6)

        st_head = QHBoxLayout()
        st_head.setSpacing(4)
        st_head.addWidget(label("Scene animations, costumes & staging", "fieldLabel", True), 1)

        self.add_staging_btn = QToolButton()
        self.add_staging_btn.setText("+ Add ▾")
        self.add_staging_btn.setObjectName("painterToggle")
        self.add_staging_btn.setStyleSheet(
            "QToolButton#painterToggle { padding: 2px 7px; }"
            "QToolButton#painterToggle::menu-indicator { image: none; width: 0px; }"
        )
        self.add_staging_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.add_staging_btn.setAccessibleName("Add festival staging action")
        st_menu = QMenu(self.add_staging_btn)
        for grp_name, items in _STAGING_GROUPS:
            sub = st_menu.addMenu(grp_name)
            for kind, caption in items:
                sub.addAction(caption, lambda k=kind: self.add_staging_action(k))
        self.add_staging_btn.setMenu(st_menu)
        st_head.addWidget(self.add_staging_btn)

        self.del_staging_btn = QToolButton()
        self.del_staging_btn.setText("×")
        self.del_staging_btn.setObjectName("painterToggle")
        self.del_staging_btn.setStyleSheet("QToolButton#painterToggle { padding: 2px 6px; }")
        self.del_staging_btn.setToolTip("Remove selected action")
        self.del_staging_btn.clicked.connect(self._remove_selected_staging)
        st_head.addWidget(self.del_staging_btn)
        stl.addLayout(st_head)

        # Quick 1-click staging palette chips
        quick_grid = QGridLayout()
        quick_grid.setContentsMargins(0, 0, 0, 0)
        quick_grid.setSpacing(4)
        for idx_q, (qkind, qcap) in enumerate((
            ("show_frame", "+ Pose"),
            ("animate", "+ Anim"),
            ("advanced_move", "+ Patrol"),
            ("change_sprite", "+ Costume"),
            ("emote", "+ Emote"),
            ("add_temp_actor", "+ Prop"),
        )):
            qb = QToolButton()
            qb.setText(qcap)
            qb.setObjectName("painterToggle")
            qb.setMinimumWidth(0)
            qb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            qb.setStyleSheet("QToolButton#painterToggle { min-height: 20px; max-height: 22px; padding: 1px 4px; font-size: 11px; }")
            qb.clicked.connect(lambda _=False, k=qkind: self.add_staging_action(k))
            quick_grid.addWidget(qb, idx_q // 3, idx_q % 3)
        stl.addLayout(quick_grid)

        self.staging_list = QListWidget()
        self.staging_list.setMinimumWidth(0)
        self.staging_list.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.staging_list.setMaximumHeight(112)
        self.staging_list.setAccessibleName("Festival staging actions list")
        self.staging_list.currentRowChanged.connect(self._on_staging_selected)
        stl.addWidget(self.staging_list)

        # Inline dynamic staging editor with LIVE AnimatedSpritePreview + QuickPoseStrip!
        self.staging_editor_frame = QFrame()
        self.staging_editor_frame.setObjectName("statTile")
        self.staging_editor_frame.setMinimumWidth(0)
        self.staging_editor_frame.setVisible(False)
        sel = QVBoxLayout(self.staging_editor_frame)
        sel.setContentsMargins(8, 7, 8, 8)
        sel.setSpacing(6)

        st_top = QHBoxLayout()
        st_top.setSpacing(6)
        self.st_sprite_preview = AnimatedSpritePreview(width_px=64, height_px=78)
        st_top.addWidget(self.st_sprite_preview, 0, Qt.AlignmentFlag.AlignTop)

        st_head_col = QVBoxLayout()
        st_head_col.setContentsMargins(0, 0, 0, 0)
        st_head_col.setSpacing(4)
        self.staging_kind_lbl = label("", "fieldLabel", True)
        st_head_col.addWidget(self.staging_kind_lbl)

        self.staging_preview_btn = QToolButton()
        self.staging_preview_btn.setText("▶ Preview on Map")
        self.staging_preview_btn.setObjectName("painterToggle")
        self.staging_preview_btn.setAccessibleName("Preview selected staging action on festival map")
        self.staging_preview_btn.clicked.connect(self._preview_selected_staging)
        st_head_col.addWidget(self.staging_preview_btn, 0, Qt.AlignmentFlag.AlignLeft)

        # Script Phase selector (for festivals with post-event scripts like afterEggHunt / afterIceFishing / secretSanta)
        self.st_phase_combo = _shrinkable_combo(QComboBox(), 6)
        self.st_phase_combo.setToolTip("Choose which festival script injects this command")
        install_wheel_guard(self.st_phase_combo)
        self.st_phase_combo.currentIndexChanged.connect(self._on_staging_fields_edited)
        st_head_col.addWidget(self.st_phase_combo)
        st_top.addLayout(st_head_col, 1)
        sel.addLayout(st_top)

        self.st_quick_pose_strip = QuickPoseStrip(title="Pick pose frame visually:")
        self.st_quick_pose_strip.frameChosen.connect(self._on_staging_quick_pose)
        sel.addWidget(self.st_quick_pose_strip)

        self.st_grid = QGridLayout()
        self.st_grid.setSpacing(5)
        self.st_grid.setColumnStretch(1, 1)

        self.st_frame_lbl = label("Frame:", "muted")
        self.st_frame_spin = _shrinkable_spin(QSpinBox())
        self.st_frame_spin.setRange(0, 4096)
        install_wheel_guard(self.st_frame_spin)
        self.st_frame_spin.valueChanged.connect(self._on_staging_fields_edited)
        self.st_grid.addWidget(self.st_frame_lbl, 0, 0)
        self.st_grid.addWidget(self.st_frame_spin, 0, 1)

        self.st_anim_pick_btn = QToolButton()
        self.st_anim_pick_btn.setText("Open Festival Animation Studio…")
        self.st_anim_pick_btn.setObjectName("painterToggle")
        self.st_anim_pick_btn.setMinimumWidth(0)
        self.st_anim_pick_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.st_anim_pick_btn.clicked.connect(self._open_festival_anim_picker)
        self.st_grid.addWidget(self.st_anim_pick_btn, 1, 0, 1, 2)

        self.st_ms_lbl = label("Speed (ms):", "muted")
        self.st_ms_spin = _shrinkable_spin(QSpinBox())
        self.st_ms_spin.setRange(16, 60000)
        self.st_ms_spin.setSingleStep(20)
        install_wheel_guard(self.st_ms_spin)
        self.st_ms_spin.valueChanged.connect(self._on_staging_fields_edited)
        self.st_grid.addWidget(self.st_ms_lbl, 2, 0)
        self.st_grid.addWidget(self.st_ms_spin, 2, 1)

        self.st_frames_lbl = label("Frames:", "muted")
        self.st_frames_edit = _shrinkable_edit(QLineEdit())
        self.st_frames_edit.setPlaceholderText("e.g. 16 17 18 19")
        self.st_frames_edit.editingFinished.connect(self._on_staging_fields_edited)
        self.st_grid.addWidget(self.st_frames_lbl, 3, 0)
        self.st_grid.addWidget(self.st_frames_edit, 3, 1)

        self.st_xy_lbl = label("Offset X / Y:", "muted", True)
        self.st_grid.addWidget(self.st_xy_lbl, 4, 0, 1, 2)

        self.st_xy_row_widget = QWidget()
        xy_row = QHBoxLayout(self.st_xy_row_widget)
        xy_row.setContentsMargins(0, 0, 0, 0)
        xy_row.setSpacing(6)
        self.st_x_spin = _shrinkable_spin(QSpinBox(), 56)
        self.st_x_spin.setRange(-512, 4095)
        install_wheel_guard(self.st_x_spin)
        self.st_x_spin.valueChanged.connect(self._on_staging_fields_edited)
        self.st_y_spin = _shrinkable_spin(QSpinBox(), 56)
        self.st_y_spin.setRange(-512, 4095)
        install_wheel_guard(self.st_y_spin)
        self.st_y_spin.valueChanged.connect(self._on_staging_fields_edited)
        xy_row.addWidget(self.st_x_spin, 1)
        xy_row.addWidget(self.st_y_spin, 1)
        self.st_grid.addWidget(self.st_xy_row_widget, 5, 0, 1, 2)

        self.st_facing_lbl = label("Facing:", "muted")
        self.st_facing_combo = _shrinkable_combo(QComboBox(), 6)
        for f in FACINGS:
            self.st_facing_combo.addItem(f.title(), f)
        install_wheel_guard(self.st_facing_combo)
        self.st_facing_combo.currentIndexChanged.connect(self._on_staging_fields_edited)
        self.st_grid.addWidget(self.st_facing_lbl, 6, 0)
        self.st_grid.addWidget(self.st_facing_combo, 6, 1)

        self.st_emote_lbl = label("Emote:", "muted")
        self.st_emote_combo = _shrinkable_combo(QComboBox(), 6)
        for cap, eid in _EMOTE_OPTIONS:
            self.st_emote_combo.addItem(cap, eid)
        install_wheel_guard(self.st_emote_combo)
        self.st_emote_combo.currentIndexChanged.connect(self._on_staging_fields_edited)
        self.st_grid.addWidget(self.st_emote_lbl, 7, 0)
        self.st_grid.addWidget(self.st_emote_combo, 7, 1)

        # Registered EventOutfit / TempActorSheet picker + manual token override
        self.st_asset_lbl = label("Registered:", "muted")
        self.st_asset_combo = _shrinkable_combo(QComboBox(), 6)
        install_wheel_guard(self.st_asset_combo)
        self.st_asset_combo.currentIndexChanged.connect(self._on_staging_asset_combo_changed)
        self.st_grid.addWidget(self.st_asset_lbl, 8, 0)
        self.st_grid.addWidget(self.st_asset_combo, 8, 1)

        self.st_text_lbl = label("Asset token:", "muted")
        self.st_text_edit = _shrinkable_edit(QLineEdit())
        self.st_text_edit.setPlaceholderText("e.g. Characters/NPC_Costume or BabyPig")
        self.st_text_edit.textChanged.connect(self._on_staging_fields_edited)
        self.st_grid.addWidget(self.st_text_lbl, 9, 0)
        self.st_grid.addWidget(self.st_text_edit, 9, 1)

        self.st_flags_row = QWidget()
        fl_lay = QHBoxLayout(self.st_flags_row)
        fl_lay.setContentsMargins(0, 0, 0, 0)
        fl_lay.setSpacing(8)
        self.st_flip_chk = QCheckBox("Flip")
        self.st_flip_chk.toggled.connect(self._on_staging_fields_edited)
        self.st_loop_chk = QCheckBox("Loop")
        self.st_loop_chk.toggled.connect(self._on_staging_fields_edited)
        self.st_cont_chk = QCheckBox("Continue")
        self.st_cont_chk.toggled.connect(self._on_staging_fields_edited)
        self.st_reset_ext_chk = QCheckBox("Reset size")
        self.st_reset_ext_chk.toggled.connect(self._on_staging_fields_edited)
        for chk in (self.st_flip_chk, self.st_loop_chk, self.st_cont_chk, self.st_reset_ext_chk):
            fl_lay.addWidget(chk)
        fl_lay.addStretch(1)
        self.st_grid.addWidget(self.st_flags_row, 10, 0, 1, 2)
        sel.addLayout(self.st_grid)

        self.patrol_box = QWidget()
        pbl = QVBoxLayout(self.patrol_box)
        pbl.setContentsMargins(0, 2, 0, 0)
        pbl.setSpacing(4)
        self.patrol_pick_btn = QToolButton()
        self.patrol_pick_btn.setText("Click map to add waypoints")
        self.patrol_pick_btn.setCheckable(True)
        self.patrol_pick_btn.setObjectName("painterToggle")
        self.patrol_pick_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.patrol_pick_btn.toggled.connect(self.patrolPickModeToggled.emit)
        pbl.addWidget(self.patrol_pick_btn)

        pb_row = QHBoxLayout()
        pb_row.setSpacing(4)
        self.patrol_pause_btn = QToolButton()
        self.patrol_pause_btn.setText("+ Pause 2s")
        self.patrol_pause_btn.setObjectName("painterToggle")
        self.patrol_pause_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.patrol_pause_btn.clicked.connect(self._append_patrol_pause)
        pb_row.addWidget(self.patrol_pause_btn, 1)
        self.patrol_clear_btn = QToolButton()
        self.patrol_clear_btn.setText("Clear")
        self.patrol_clear_btn.setObjectName("painterToggle")
        self.patrol_clear_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.patrol_clear_btn.clicked.connect(self._clear_patrol_steps)
        pb_row.addWidget(self.patrol_clear_btn, 1)
        pbl.addLayout(pb_row)
        self.patrol_summary_lbl = label("0 patrol steps", "hint", True)
        pbl.addWidget(self.patrol_summary_lbl)
        self.patrol_box.setVisible(False)
        sel.addWidget(self.patrol_box)

        stl.addWidget(self.staging_editor_frame)
        abl.addWidget(staging_card)
        abl.addStretch(1)
        return host

    def _build_dialogue_tab(self) -> QWidget:
        host = QWidget()
        host.setMinimumWidth(0)
        root = QVBoxLayout(host)
        root.setContentsMargins(8, 8, 8, 14)
        root.setSpacing(10)

        dlg_card = QFrame()
        dlg_card.setObjectName("card")
        dl = QVBoxLayout(dlg_card)
        dl.setContentsMargins(10, 8, 10, 10)
        dl.setSpacing(7)

        top = QHBoxLayout()
        top.addWidget(label("Festival dialogue", "fieldLabel", True), 1)
        self.fest_preview_dlg_btn = QToolButton()
        self.fest_preview_dlg_btn.setText("Preview Box")
        self.fest_preview_dlg_btn.setCheckable(True)
        self.fest_preview_dlg_btn.setObjectName("painterToggle")
        self.fest_preview_dlg_btn.toggled.connect(self._on_fest_dialogue_preview_toggled)
        top.addWidget(self.fest_preview_dlg_btn)
        dl.addLayout(top)

        occ_row = QHBoxLayout()
        occ_row.setContentsMargins(0, 0, 0, 0)
        occ_row.setSpacing(4)
        self._dlg_occ_group = QButtonGroup(self)
        self._dlg_occ_btns: list[QToolButton] = []
        for idx, caption in enumerate(("Year 1", "Year 2", "Married", "Roommate")):
            btn = QToolButton()
            btn.setText(caption)
            btn.setCheckable(True)
            btn.setChecked(idx == 0)
            btn.setObjectName("painterToggle")
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            btn.setStyleSheet(
                "QToolButton#painterToggle { min-height: 20px; max-height: 24px; padding: 1px 4px; font-size: 11px; }"
            )
            btn.clicked.connect(lambda _=False, i=idx: self._select_dialogue_occasion(i))
            self._dlg_occ_group.addButton(btn)
            self._dlg_occ_btns.append(btn)
            occ_row.addWidget(btn, 1)
        dl.addLayout(occ_row)

        self.dlg_occ_hint = label("What they say in odd years (Year 1, 3, 5…).", "hint", True)
        dl.addWidget(self.dlg_occ_hint)

        self.dlg_occ_stack = QStackedWidget()
        self.dlg_occ_stack.setMinimumWidth(0)

        self.dlg_y1_composer = CodecDialogueEdit(
            "What they say in Year 1, 3, 5…",
            height=78,
            accessible_name="Festival Year 1 dialogue",
        )
        self.dlg_y1_composer.canonicalChanged.connect(self._on_dialogue_edited)
        self.dlg_y1_edit = self.dlg_y1_composer.editor
        self.fest_emotion_bar = self.dlg_y1_composer

        self.dlg_y2_composer = CodecDialogueEdit(
            "Leave blank to match Year 1…",
            height=78,
            accessible_name="Festival Year 2 dialogue",
        )
        self.dlg_y2_composer.canonicalChanged.connect(self._on_dialogue_edited)
        self.dlg_y2_edit = self.dlg_y2_composer.editor

        self.dlg_spouse_composer = CodecDialogueEdit(
            "Optional spouse festival line…",
            height=78,
            accessible_name="Festival married dialogue",
        )
        self.dlg_spouse_composer.canonicalChanged.connect(self._on_dialogue_edited)
        self.dlg_spouse_edit = self.dlg_spouse_composer.editor

        self.dlg_roommate_composer = CodecDialogueEdit(
            "Optional roommate festival line…",
            height=78,
            accessible_name="Festival roommate dialogue",
        )
        self.dlg_roommate_composer.canonicalChanged.connect(self._on_dialogue_edited)
        self.dlg_roommate_edit = self.dlg_roommate_composer.editor

        for comp in (
            self.dlg_y1_composer,
            self.dlg_y2_composer,
            self.dlg_spouse_composer,
            self.dlg_roommate_composer,
        ):
            self.dlg_occ_stack.addWidget(comp)
        dl.addWidget(self.dlg_occ_stack)

        root.addWidget(dlg_card)
        root.addStretch(1)
        return host

    def _select_dialogue_occasion(self, idx: int) -> None:
        clamped = max(0, min(3, int(idx)))
        self.dlg_occ_stack.setCurrentIndex(clamped)
        for i, btn in enumerate(self._dlg_occ_btns):
            with QSignalBlocker(btn):
                btn.setChecked(i == clamped)
        hints = (
            "What they say in odd years (Year 1, 3, 5…).",
            "Optional even-year line (leave blank to reuse Year 1).",
            "Optional line spoken when married to the Farmer.",
            "Optional line spoken when living as roommates.",
        )
        self.dlg_occ_hint.setText(hints[clamped])
        if self.fest_preview_dlg_btn.isChecked():
            self._on_fest_dialogue_preview_toggled(True)

    def _sync_dialogue_occasion_dots(self) -> None:
        base_labels = ("Year 1", "Year 2", "Married", "Roommate")
        composers = (
            self.dlg_y1_composer,
            self.dlg_y2_composer,
            self.dlg_spouse_composer,
            self.dlg_roommate_composer,
        )
        for btn, base, comp in zip(self._dlg_occ_btns, base_labels, composers):
            authored = bool(comp.canonical_text().strip())
            btn.setText(f"{base} ·" if authored else base)

    def _build_special_tab(self) -> QWidget:
        host = QWidget()
        host.setMinimumWidth(0)
        abl = QVBoxLayout(host)
        abl.setContentsMargins(8, 8, 8, 14)
        abl.setSpacing(10)

        # Flower Dance (spring24)
        self.flower_dance_card, fdl = card("Flower Dance Partnering")
        _wrap_card_labels(self.flower_dance_card)
        fdl.setContentsMargins(10, 8, 10, 10)
        fdl.setSpacing(6)
        fdl.addWidget(label("Can dance with Farmer:", "fieldLabel", True))
        self.fd_mode_combo = _shrinkable_combo(QComboBox())
        self.fd_mode_combo.addItem("Auto → Yes (romanceable)", None)
        self.fd_mode_combo.addItem("Yes — dance partner", True)
        self.fd_mode_combo.addItem("No — spectator only", False)
        install_wheel_guard(self.fd_mode_combo)
        self.fd_mode_combo.currentIndexChanged.connect(self._on_special_festival_edited)
        fdl.addWidget(self.fd_mode_combo)

        self.fd_frames_badge = label("Checking Spring frames #40–#47…", "badge", True)
        fdl.addWidget(self.fd_frames_badge)
        fd_spr_btn = QToolButton()
        fd_spr_btn.setText("Open Spring Sprites (#40–#47)")
        fd_spr_btn.setObjectName("painterToggle")
        fd_spr_btn.clicked.connect(lambda: self.openSpritesRequested.emit(40, "spring"))
        fdl.addWidget(fd_spr_btn, 0, Qt.AlignmentFlag.AlignLeft)

        fdl.addWidget(label("Accept dance (Farmer asks):", "muted", True))
        self.fd_accept_composer = CodecDialogueEdit(
            "Accept dance line",
            height=52,
            accessible_name="Flower Dance accept line",
        )
        self.fd_accept_composer.canonicalChanged.connect(self._on_special_festival_edited)
        self.fd_accept_edit = self.fd_accept_composer.editor
        fdl.addWidget(self.fd_accept_composer)

        fdl.addWidget(label("Accept dance (Spouse):", "muted", True))
        self.fd_accept_spouse_composer = CodecDialogueEdit(
            "Spouse accept dance line",
            height=52,
            accessible_name="Flower Dance spouse accept line",
        )
        self.fd_accept_spouse_composer.canonicalChanged.connect(self._on_special_festival_edited)
        self.fd_accept_spouse_edit = self.fd_accept_spouse_composer.editor
        fdl.addWidget(self.fd_accept_spouse_composer)

        fdl.addWidget(label("Decline dance (< 4 hearts):", "muted", True))
        self.fd_decline_composer = CodecDialogueEdit(
            "Decline dance line",
            height=52,
            accessible_name="Flower Dance decline line",
        )
        self.fd_decline_composer.canonicalChanged.connect(self._on_special_festival_edited)
        self.fd_decline_edit = self.fd_decline_composer.editor
        fdl.addWidget(self.fd_decline_composer)
        self.flower_dance_card.setVisible(False)
        abl.addWidget(self.flower_dance_card)

        # Feast of the Winter Star (winter25)
        self.winter_star_card, wsl = card("Feast of the Winter Star")
        _wrap_card_labels(self.winter_star_card)
        wsl.setContentsMargins(10, 8, 10, 10)
        wsl.setSpacing(6)
        self.ws_walkway_warn = label(
            "Warning: Current tile overlaps the secretSanta cutscene walkway (29, 71–75) or (30, 69–75)!",
            "notice",
            True,
        )
        _set_tone(self.ws_walkway_warn, "warning")
        self.ws_walkway_warn.setVisible(False)
        wsl.addWidget(self.ws_walkway_warn)

        wsl.addWidget(label("Secret gift exchange:", "fieldLabel", True))
        self.ws_mode_combo = _shrinkable_combo(QComboBox())
        self.ws_mode_combo.addItem("Auto (default)", "auto")
        self.ws_mode_combo.addItem("Always participate", "TRUE")
        self.ws_mode_combo.addItem("Exclude", "FALSE")
        install_wheel_guard(self.ws_mode_combo)
        self.ws_mode_combo.currentIndexChanged.connect(self._on_special_festival_edited)
        wsl.addWidget(self.ws_mode_combo)

        wsl.addWidget(label("Secret Santa gifts (comma-separated item IDs):", "muted", True))
        self.ws_gifts_edit = _shrinkable_edit(QLineEdit())
        self.ws_gifts_edit.setPlaceholderText("e.g. (O)395, (O)220, (O)72")
        self.ws_gifts_edit.textChanged.connect(self._on_special_festival_edited)
        wsl.addWidget(self.ws_gifts_edit)

        wsl.addWidget(label("Give gift (before opening):", "muted", True))
        self.ws_give_before_composer = CodecDialogueEdit(
            "Give gift (before) line",
            height=52,
            accessible_name="Winter Star give gift before line",
        )
        self.ws_give_before_composer.canonicalChanged.connect(self._on_special_festival_edited)
        self.ws_give_before = self.ws_give_before_composer.editor
        wsl.addWidget(self.ws_give_before_composer)

        wsl.addWidget(label("Give gift (after opening):", "muted", True))
        self.ws_give_after_composer = CodecDialogueEdit(
            "Give gift (after) line",
            height=52,
            accessible_name="Winter Star give gift after line",
        )
        self.ws_give_after_composer.canonicalChanged.connect(self._on_special_festival_edited)
        self.ws_give_after = self.ws_give_after_composer.editor
        wsl.addWidget(self.ws_give_after_composer)

        wsl.addWidget(label("Receive gift from Farmer:", "muted", True))
        self.ws_receive_composer = CodecDialogueEdit(
            "Receive gift line",
            height=52,
            accessible_name="Winter Star receive gift line",
        )
        self.ws_receive_composer.canonicalChanged.connect(self._on_special_festival_edited)
        self.ws_receive = self.ws_receive_composer.editor
        wsl.addWidget(self.ws_receive_composer)
        self.winter_star_card.setVisible(False)
        abl.addWidget(self.winter_star_card)

        # Moonlight Jellies (summer28)
        self.jellies_card = QFrame()
        self.jellies_card.setObjectName("card")
        _set_tone(self.jellies_card, "info")
        jl = QVBoxLayout(self.jellies_card)
        jl.setContentsMargins(10, 8, 10, 8)
        jl.addWidget(label("Moonlight Jellies — Spouse Dock Note", "fieldLabel", True))
        jl.addWidget(
            label(
                "When married to the Farmer, Stardew Valley automatically warps your spouse next to the Farmer on the pier during the Main Event.",
                "muted",
                True,
            )
        )
        self.jellies_card.setVisible(False)
        abl.addWidget(self.jellies_card)

        self.no_special_note = label(
            "This festival uses standard Set-Up / Main Event placement, staging animations, and dialogue. Special festival mechanics appear on Flower Dance, Moonlight Jellies, and Winter Star.",
            "muted",
            True,
        )
        abl.addWidget(self.no_special_note)

        abl.addStretch(1)
        return host

    # === Passive Festival Page ===

    def _build_passive_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        page.setMinimumWidth(0)
        root = QVBoxLayout(page)
        root.setContentsMargins(8, 8, 8, 14)
        root.setSpacing(10)

        head_card = QFrame()
        head_card.setObjectName("card")
        hl = QVBoxLayout(head_card)
        hl.setContentsMargins(10, 8, 10, 10)
        hl.setSpacing(6)
        self.pf_title_lbl = label("Desert Festival", "sectionTitle", True)
        hl.addWidget(self.pf_title_lbl)
        self.pf_meta_lbl = label("Spring 15–17 · Desert-Festival", "muted", True)
        hl.addWidget(self.pf_meta_lbl)

        hl.addWidget(label("Single festival schedules (click to edit or add):", "fieldLabel", True))
        self.pf_single_btns_layout = QGridLayout()
        self.pf_single_btns_layout.setContentsMargins(0, 0, 0, 0)
        self.pf_single_btns_layout.setSpacing(4)
        self.pf_single_btns_layout.setColumnStretch(0, 1)
        self.pf_single_btns_layout.setColumnStretch(1, 1)
        hl.addLayout(self.pf_single_btns_layout)

        hl.addWidget(label("Married festival schedules:", "fieldLabel", True))
        self.pf_married_btns_layout = QGridLayout()
        self.pf_married_btns_layout.setContentsMargins(0, 0, 0, 0)
        self.pf_married_btns_layout.setSpacing(4)
        self.pf_married_btns_layout.setColumnStretch(0, 1)
        self.pf_married_btns_layout.setColumnStretch(1, 1)
        hl.addLayout(self.pf_married_btns_layout)
        root.addWidget(head_card)

        # Passive Festival Greeting Dialogue card
        pf_dlg_card = QFrame()
        pf_dlg_card.setObjectName("card")
        pdl = QVBoxLayout(pf_dlg_card)
        pdl.setContentsMargins(10, 8, 10, 10)
        pdl.setSpacing(5)
        pdl.addWidget(label("Passive festival dialogue", "fieldLabel", True))
        self.pf_dialogue_composer = CodecDialogueEdit(
            "Optional special greeting during this passive festival…",
            height=64,
            accessible_name="Passive festival greeting dialogue",
        )
        self.pf_dialogue_composer.canonicalChanged.connect(self._on_pf_dialogue_edited)
        self.pf_dialogue_edit = self.pf_dialogue_composer.editor
        pdl.addWidget(self.pf_dialogue_composer)
        root.addWidget(pf_dlg_card)

        # Desert Festival Vendor Booth card
        self.desert_vendor_card, dvl = card(
            "Desert Festival Vendor Booth",
            "Let this character run a rotating Calico Egg booth on days they don't have a visitor schedule.",
        )
        _wrap_card_labels(self.desert_vendor_card)
        dvl.setContentsMargins(10, 8, 10, 10)
        dvl.setSpacing(8)

        self.desert_vendor_chk = QCheckBox("Run a Calico Egg vendor booth")
        self.desert_vendor_chk.toggled.connect(self._on_desert_vendor_edited)
        dvl.addWidget(self.desert_vendor_chk)

        self.desert_excl_banner = label(
            "Warning: All 3 festival days have visitor schedules — Stardew skips vendor duty on scheduled days!",
            "notice",
            True,
        )
        _set_tone(self.desert_excl_banner, "warning")
        self.desert_excl_banner.setVisible(False)
        dvl.addWidget(self.desert_excl_banner)

        dv_bar = QHBoxLayout()
        dv_bar.setSpacing(6)
        self.add_vendor_item_btn = QToolButton()
        self.add_vendor_item_btn.setText("+ Add item")
        self.add_vendor_item_btn.setObjectName("painterToggle")
        self.add_vendor_item_btn.clicked.connect(self._add_vendor_item)
        dv_bar.addWidget(self.add_vendor_item_btn)
        self.del_vendor_item_btn = QToolButton()
        self.del_vendor_item_btn.setText("Remove")
        self.del_vendor_item_btn.setObjectName("painterToggle")
        self.del_vendor_item_btn.clicked.connect(self._remove_vendor_item)
        dv_bar.addWidget(self.del_vendor_item_btn)
        dv_bar.addStretch(1)
        dvl.addLayout(dv_bar)

        self.vendor_table = QTableWidget(0, 4)
        self.vendor_table.setMinimumWidth(0)
        self.vendor_table.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.vendor_table.setHorizontalHeaderLabels(["Item ID", "Eggs", "Stock", "Condition"])
        self.vendor_table.horizontalHeader().setMinimumSectionSize(36)
        self.vendor_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.vendor_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.vendor_table.setColumnWidth(1, 52)
        self.vendor_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.vendor_table.setColumnWidth(2, 52)
        self.vendor_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.vendor_table.verticalHeader().setVisible(False)
        self.vendor_table.setMinimumHeight(110)
        self.vendor_table.setMaximumHeight(190)
        self.vendor_table.itemChanged.connect(self._on_desert_vendor_edited)
        dvl.addWidget(self.vendor_table)

        root.addWidget(self.desert_vendor_card)
        root.addStretch(1)
        scroll.setWidget(page)
        return scroll

    # === Public State API ===

    def current_active_selection(self) -> tuple[str, int, str]:
        return (self._festival_id, self._year_num, self._phase)

    def current_mode(self) -> str:
        return self._mode

    def current_passive_id(self) -> str:
        return self._passive_id

    def set_media_context(
        self,
        *,
        assets: EventAssetPack,
        character: Mapping[str, Any] | None = None,
        outfit_frame_counts: Mapping[str, int] | None = None,
        sprite_image: Image.Image | None = None,
        sprite_path: Path | None = None,
        project_root: Path | None = None,
        game_root: Path | None = None,
        npc_slug: str = "npc",
        portrait_frames_list: list | None = None,
    ) -> None:
        self._assets = assets
        if character is not None:
            self._character = dict(character)
        if outfit_frame_counts is not None:
            self._outfit_frame_counts = dict(outfit_frame_counts)
        self._sprite_image = sprite_image
        self._sprite_path = sprite_path
        self._project_root = project_root
        self._game_root = game_root
        self._npc_slug = npc_slug or "npc"
        self.st_sprite_preview.set_sprite_sheet(sprite_image)
        self.st_quick_pose_strip.set_sprite_sheet(sprite_image)
        if portrait_frames_list is not None:
            for comp in (
                self.dlg_y1_composer,
                self.dlg_y2_composer,
                self.dlg_spouse_composer,
                self.dlg_roommate_composer,
                self.fd_accept_composer,
                self.fd_accept_spouse_composer,
                self.fd_decline_composer,
                self.ws_give_before_composer,
                self.ws_give_after_composer,
                self.ws_receive_composer,
                self.pf_dialogue_composer,
            ):
                comp.set_portraits(portrait_frames_list)

    def set_crowd_actors(self, actors: tuple[Any, ...]) -> None:
        self._crowd_actors = tuple(actors)
        if self._mode == "active":
            self._update_overlap_badge()

    def load_active_festival(
        self,
        pack: RoutinePack,
        festival_id: str,
        *,
        year_num: int | None = None,
        phase: str | None = None,
    ) -> None:
        self._pack = pack
        self._mode = "active"
        self._festival_id = festival_id if festival_id in ACTIVE_FESTIVAL_BY_ID else "spring13"
        if year_num in (1, 2):
            self._year_num = year_num
        fdef = ACTIVE_FESTIVAL_BY_ID[self._festival_id]
        if phase in ("set_up", "main_event"):
            self._phase = phase if (phase == "set_up" or fdef.has_main_event) else "set_up"
        elif not fdef.has_main_event:
            self._phase = "set_up"
        self.stack.setCurrentIndex(0)
        self._render_active()

    def load_passive_festival(self, pack: RoutinePack, passive_id: str) -> None:
        self._pack = pack
        self._mode = "passive"
        self._passive_id = passive_id if passive_id in PASSIVE_FESTIVAL_BY_ID else "DesertFestival"
        self.stack.setCurrentIndex(1)
        self._render_passive()

    def select_year(self, year_num: int) -> None:
        target = 2 if year_num == 2 else 1
        if self._year_num != target:
            self._year_num = target
            self._selected_staging_idx = -1
            self._render_active()
            self.viewSelectionChanged.emit(self._festival_id, self._year_num, self._phase)

    def select_phase(self, phase: str) -> None:
        fdef = ACTIVE_FESTIVAL_BY_ID.get(self._festival_id)
        if phase == "main_event" and fdef is not None and not fdef.has_main_event:
            phase = "set_up"
        if self._phase != phase:
            self._phase = phase
            self._selected_staging_idx = -1
            self._render_active()
            self.viewSelectionChanged.emit(self._festival_id, self._year_num, self._phase)

    def set_spot_tile_from_map(self, x: int, y: int) -> None:
        if self._mode != "active":
            return
        entry = self._pack.get_festival(self._festival_id)
        if not entry.attends:
            return
        self._loading = True
        try:
            with QSignalBlocker(self.spot_x_spin):
                self.spot_x_spin.setValue(max(0, min(4095, int(x))))
            with QSignalBlocker(self.spot_y_spin):
                self.spot_y_spin.setValue(max(0, min(4095, int(y))))
        finally:
            self._loading = False
        self._on_spot_edited()

    def apply_offset_from_canvas(self, ox: int, oy: int) -> None:
        if self._mode != "active":
            return
        spot = self._current_spot()
        if spot is None:
            return
        actions = list(spot.staging)
        target_idx = next((i for i, a in enumerate(actions) if a.kind == "position_offset"), -1)
        if target_idx >= 0:
            actions[target_idx] = replace(actions[target_idx], offset_x=int(ox), offset_y=int(oy))
        else:
            actions.append(
                FestivalStagingAction(
                    id=str(uuid.uuid4()),
                    kind="position_offset",
                    phase=self._phase,  # type: ignore[arg-type]
                    offset_x=int(ox),
                    offset_y=int(oy),
                )
            )
            target_idx = len(actions) - 1
        self._selected_staging_idx = target_idx
        self._commit_spot(replace(spot, staging=tuple(actions)))
        self._render_active()

    def append_patrol_tile_from_canvas(self, tx: int, ty: int) -> None:
        if self._mode != "active":
            return
        spot = self._current_spot()
        if spot is None or not (0 <= self._selected_staging_idx < len(spot.staging)):
            return
        action = spot.staging[self._selected_staging_idx]
        if action.kind != "advanced_move":
            return
        cur_x, cur_y = spot.x, spot.y
        for step in action.patrol_steps:
            if step.kind == "move":
                cur_x += step.dx
                cur_y += step.dy
        dx, dy = int(tx) - cur_x, int(ty) - cur_y
        if dx == 0 and dy == 0:
            return
        new_steps = list(action.patrol_steps)
        if dx != 0 and dy != 0:
            new_steps.append(PatrolStep(kind="move", dx=dx, dy=0))
            new_steps.append(PatrolStep(kind="move", dx=0, dy=dy))
        else:
            new_steps.append(PatrolStep(kind="move", dx=dx, dy=dy))
        actions = list(spot.staging)
        actions[self._selected_staging_idx] = replace(action, patrol_steps=tuple(new_steps))
        self._commit_spot(replace(spot, staging=tuple(actions)))
        self._render_active()

    def current_patrol_points(self) -> tuple[tuple[int, int], ...]:
        spot = self._current_spot()
        if spot is None:
            return ()
        for action in spot.staging:
            if action.kind == "advanced_move" and action.patrol_steps:
                pts = [(spot.x, spot.y)]
                cx, cy = spot.x, spot.y
                for step in action.patrol_steps:
                    if step.kind == "move":
                        cx += step.dx
                        cy += step.dy
                        pts.append((cx, cy))
                return tuple(pts)
        return ()

    # === Internal Helpers ===

    def _current_entry(self) -> ActiveFestivalEntry:
        return self._pack.get_festival(self._festival_id)

    def _active_plan(self, entry: ActiveFestivalEntry) -> FestivalYearPlan:
        return entry.year1 if self._year_num == 1 else entry.resolved_year2()

    def _current_spot(self) -> FestivalSpot | None:
        entry = self._current_entry()
        plan = self._active_plan(entry)
        return plan.setup if self._phase == "set_up" else plan.main_event

    def _render_active(self) -> None:
        self._loading = True
        try:
            fdef = ACTIVE_FESTIVAL_BY_ID[self._festival_id]
            entry = self._current_entry()
            plan = self._active_plan(entry)
            map_name = fdef.y1_map if self._year_num == 1 else fdef.y2_map

            self.fest_title_lbl.setText(fdef.name)
            self.fest_meta_lbl.setText(
                f"{fdef.season.title()} {fdef.day} · {_short_hours(fdef.start_time, fdef.end_time)} · {map_name}"
            )
            with QSignalBlocker(self.attends_chk):
                self.attends_chk.setChecked(entry.attends)
            self.active_body.setEnabled(entry.attends)

            with QSignalBlocker(self.y1_btn), QSignalBlocker(self.y2_btn):
                self.y1_btn.setChecked(self._year_num == 1)
                self.y2_btn.setChecked(self._year_num == 2)

            self.y2_bar.setVisible(self._year_num == 2)
            if self._year_num == 2:
                if entry.year2_override:
                    self.y2_status_lbl.setText("Customized for Year 2")
                    self.customize_y2_btn.setVisible(False)
                    self.reset_y2_btn.setVisible(True)
                else:
                    self.y2_status_lbl.setText("Matches Year 1")
                    self.customize_y2_btn.setVisible(True)
                    self.reset_y2_btn.setVisible(False)

            self.phase_row_widget.setVisible(fdef.has_main_event)
            with QSignalBlocker(self.setup_phase_btn), QSignalBlocker(self.main_phase_btn):
                self.setup_phase_btn.setChecked(self._phase == "set_up")
                self.main_phase_btn.setChecked(self._phase == "main_event")

            spot = plan.setup if self._phase == "set_up" else plan.main_event
            sx = spot.x if spot is not None else 25
            sy = spot.y if spot is not None else 25
            sf = spot.facing if spot is not None else "down"
            with QSignalBlocker(self.spot_x_spin):
                self.spot_x_spin.setValue(max(0, min(4095, sx)))
            with QSignalBlocker(self.spot_y_spin):
                self.spot_y_spin.setValue(max(0, min(4095, sy)))
            for fkey, fb in self.spot_facing_btns.items():
                with QSignalBlocker(fb):
                    fb.setChecked(fkey == sf)

            self._update_overlap_badge()
            self._render_staging_list(spot)

            self.dlg_y1_composer.set_canonical_text(entry.year1.dialogue)
            self.dlg_y2_composer.set_canonical_text(entry.year2.dialogue if entry.year2_override else "")
            self.dlg_spouse_composer.set_canonical_text(plan.spouse_dialogue)
            self.dlg_roommate_composer.set_canonical_text(plan.roommate_dialogue)
            self._sync_dialogue_occasion_dots()

            has_special = self._festival_id in ("spring24", "winter25", "summer28")
            self.fest_special_tab_btn.setText("Special ★" if has_special else "Special")
            self.flower_dance_card.setVisible(self._festival_id == "spring24")
            self.winter_star_card.setVisible(self._festival_id == "winter25")
            self.jellies_card.setVisible(self._festival_id == "summer28")
            self.no_special_note.setVisible(not has_special)

            sd = self._pack.special_days
            if self._festival_id == "spring24":
                is_romanceable = bool(self._character.get("romanceable", True))
                auto_caption = (
                    "Auto → Yes (open to romance)" if is_romanceable else "Auto → No (not romanceable)"
                )
                with QSignalBlocker(self.fd_mode_combo):
                    self.fd_mode_combo.setItemText(0, auto_caption)
                    self.fd_mode_combo.setCurrentIndex(max(0, self.fd_mode_combo.findData(sd.flower_dance_can_dance)))
                self.fd_accept_composer.set_canonical_text(sd.flower_dance_accept)
                self.fd_accept_spouse_composer.set_canonical_text(sd.flower_dance_accept_spouse)
                self.fd_decline_composer.set_canonical_text(sd.flower_dance_decline)
                self._update_flower_dance_badge()
            elif self._festival_id == "winter25":
                with QSignalBlocker(self.ws_mode_combo):
                    self.ws_mode_combo.setCurrentIndex(max(0, self.ws_mode_combo.findData(sd.winter_star_participant or "auto")))
                with QSignalBlocker(self.ws_gifts_edit):
                    self.ws_gifts_edit.setText(", ".join(sd.winter_star_gifts))
                self.ws_give_before_composer.set_canonical_text(sd.winter_star_give_before)
                self.ws_give_after_composer.set_canonical_text(sd.winter_star_give_after)
                self.ws_receive_composer.set_canonical_text(sd.winter_star_receive_gift)
                self.ws_walkway_warn.setVisible((sx, sy) in WINTER_STAR_CUTSCENE_WALKWAY)
        finally:
            self._loading = False

    def _update_flower_dance_badge(self) -> None:
        sd = self._pack.special_days
        can_dance = sd.flower_dance_can_dance is True or (
            sd.flower_dance_can_dance is None and bool(self._character.get("romanceable", True))
        )
        sheet = "spring" if "spring" in self._outfit_frame_counts else "default"
        count = self._outfit_frame_counts.get(sheet)
        if not can_dance:
            self.fd_frames_badge.setText("Dance partnering off (frames #40–#47 not required)")
            _set_tone(self.fd_frames_badge, "info")
        elif count is None:
            self.fd_frames_badge.setText("Flower Dance needs frames #40–#47 (48+ frames) on Spring/Default sheet")
            _set_tone(self.fd_frames_badge, "info")
        elif count >= 48:
            self.fd_frames_badge.setText(f"{sheet.title()} sheet ready ({count} frames, includes #40–#47)")
            _set_tone(self.fd_frames_badge, "success")
        else:
            self.fd_frames_badge.setText(f"{sheet.title()} sheet has {count} frames — needs 48 (#40–#47) to dance!")
            _set_tone(self.fd_frames_badge, "error")

    def _update_overlap_badge(self) -> None:
        spot = self._current_spot()
        if spot is None:
            self.overlap_badge.setText("No tile placed yet — click the map or set X/Y")
            _set_tone(self.overlap_badge, "warning")
            return
        tile = (spot.x, spot.y)
        if self._festival_id == "winter25" and tile in WINTER_STAR_CUTSCENE_WALKWAY:
            self.overlap_badge.setText(f"Tile {tile} blocks Winter Star secretSanta walkway!")
            _set_tone(self.overlap_badge, "warning")
            return
        own = str(self._character.get("internal_name") or self._character.get("name") or "").casefold()
        for actor in self._crowd_actors:
            aname = str(getattr(actor, "npc_name", "")).strip()
            if own and aname.casefold() == own:
                continue
            if (int(getattr(actor, "x", -999)), int(getattr(actor, "y", -999))) == tile:
                self.overlap_badge.setText(f"Tile {tile} overlaps vanilla villager {aname}")
                _set_tone(self.overlap_badge, "warning")
                return
        crowd_info = f" · {len(self._crowd_actors)} villagers shown" if self._crowd_actors else ""
        self.overlap_badge.setText(f"Tile {tile} clear{crowd_info}")
        _set_tone(self.overlap_badge, "success")

    def _render_staging_list(self, spot: FestivalSpot | None) -> None:
        with QSignalBlocker(self.staging_list):
            self.staging_list.clear()
            actions = spot.staging if spot is not None else ()
            for act in actions:
                self.staging_list.addItem(self._staging_list_label(act))
            if 0 <= self._selected_staging_idx < len(actions):
                self.staging_list.setCurrentRow(self._selected_staging_idx)
            else:
                self._selected_staging_idx = -1
        self.del_staging_btn.setEnabled(0 <= self._selected_staging_idx < (len(spot.staging) if spot else 0))
        self._render_staging_editor(spot)

    @staticmethod
    def _staging_list_label(act: FestivalStagingAction) -> str:
        prefix = f"[{act.post_event_key}] " if (act.phase == "post_event" and act.post_event_key) else ""
        if act.kind == "show_frame":
            return f"{prefix}Hold pose · frame #{act.frame}{' (flipped)' if act.flip else ''}"
        if act.kind == "animate":
            n = len(act.frames)
            return f"{prefix}{'Loop' if act.loop else 'Play'} anim · {n}f ({act.frame_ms}ms)"
        if act.kind == "advanced_move":
            n = len(act.patrol_steps)
            return f"{prefix}Patrol route · {n} step{'s' if n != 1 else ''}"
        if act.kind == "position_offset":
            return f"{prefix}Nudge pixels · ({act.offset_x}, {act.offset_y}) px"
        if act.kind == "face_direction":
            return f"{prefix}Turn {act.facing}"
        if act.kind == "extend_source_rect":
            if act.reset_extend:
                return f"{prefix}Wide / tall pose · reset"
            return f"{prefix}Wide / tall pose · {act.extend_w:+d}×{act.extend_h:+d} px"
        if act.kind == "change_sprite":
            return f"{prefix}Festival costume · {act.sprite_asset or 'Choose costume'}"
        if act.kind == "emote":
            return f"{prefix}Emote · {_EMOTE_NAME_BY_ID.get(act.emote_id, f'#{act.emote_id}')}"
        if act.kind == "shake":
            return f"{prefix}Shake · {act.duration_ms}ms"
        if act.kind == "jump":
            return f"{prefix}Small hop"
        if act.kind == "move":
            return f"{prefix}Walk · ({act.dx:+d}, {act.dy:+d}) tiles"
        if act.kind == "warp":
            return f"{prefix}Warp · ({act.x}, {act.y})"
        if act.kind == "add_temp_actor":
            return f"{prefix}Prop · {act.temp_actor_asset_id or 'Prop'} at ({act.x}, {act.y})"
        return f"{prefix}{_STAGING_LABEL_BY_KIND.get(act.kind, act.kind)}"

    def _populate_staging_asset_combo(self, kind: str, current_token: str) -> None:
        with QSignalBlocker(self.st_asset_combo):
            self.st_asset_combo.clear()
            if kind == "change_sprite":
                self.st_asset_combo.addItem("— Custom texture path —", "")
                for outfit in self._assets.outfits:
                    tok = f"Characters/{self._npc_slug}_{outfit.suffix}" if outfit.suffix else ""
                    self.st_asset_combo.addItem(f"{outfit.name} ({outfit.suffix})", tok)
            elif kind == "add_temp_actor":
                self.st_asset_combo.addItem("— Custom / vanilla actor —", "")
                for ta in self._assets.temp_actors:
                    self.st_asset_combo.addItem(f"{ta.name} ({ta.frame_width}×{ta.frame_height})", ta.slug or ta.id)
            idx = self.st_asset_combo.findData(current_token)
            self.st_asset_combo.setCurrentIndex(max(0, idx))

    def _render_staging_editor(self, spot: FestivalSpot | None) -> None:
        if spot is None or not (0 <= self._selected_staging_idx < len(spot.staging)):
            self.staging_editor_frame.setVisible(False)
            self.st_sprite_preview.stop()
            if self.patrol_pick_btn.isChecked():
                self.patrol_pick_btn.setChecked(False)
            return

        act = spot.staging[self._selected_staging_idx]
        self.staging_editor_frame.setVisible(True)
        self.staging_kind_lbl.setText(_STAGING_LABEL_BY_KIND.get(act.kind, act.kind))

        # Populate phase selector (including post-event scripts if applicable)
        fdef = ACTIVE_FESTIVAL_BY_ID.get(self._festival_id)
        post_keys = fdef.post_event_keys if fdef is not None else ()
        with QSignalBlocker(self.st_phase_combo):
            self.st_phase_combo.clear()
            cur_phase_label = "During Set-Up" if self._phase == "set_up" else "During Main Event"
            self.st_phase_combo.addItem(cur_phase_label, (self._phase, ""))
            for pk in post_keys:
                self.st_phase_combo.addItem(f"Post-Event: {pk}", ("post_event", pk))
            target_val = ("post_event", act.post_event_key) if (act.phase == "post_event" and act.post_event_key) else (self._phase, "")
            pidx = self.st_phase_combo.findData(target_val)
            self.st_phase_combo.setCurrentIndex(max(0, pidx))
        self.st_phase_combo.setVisible(bool(post_keys))

        k = act.kind
        show_preview = k in ("show_frame", "animate", "position_offset", "extend_source_rect")
        self.st_sprite_preview.setVisible(show_preview)
        if show_preview:
            if k == "show_frame":
                self.st_sprite_preview.set_sequence((act.frame,), flip=act.flip)
            elif k == "animate":
                self.st_sprite_preview.set_sequence(act.frames or (0,), frame_ms=act.frame_ms, flip=act.flip)
            elif k == "extend_source_rect":
                ext = (0, 0) if act.reset_extend else (act.extend_w, act.extend_h)
                self.st_sprite_preview.set_sequence((0,), extend_source_rect=ext)
            else:
                self.st_sprite_preview.set_sequence((0,))
        else:
            self.st_sprite_preview.stop()

        self.st_quick_pose_strip.setVisible(k == "show_frame")
        if k == "show_frame":
            self.st_quick_pose_strip.set_selected_frame(act.frame)

        show_frame = k == "show_frame"
        show_flip = k in ("show_frame", "animate")
        show_loop = k in ("animate", "advanced_move")
        show_anim = k == "animate"
        show_ms = k in ("animate", "shake")
        show_xy = k in ("position_offset", "extend_source_rect", "move", "warp", "add_temp_actor")
        show_cont = k in ("face_direction", "emote", "move")
        show_facing = k in ("face_direction", "move", "add_temp_actor")
        show_reset_ext = k == "extend_source_rect"
        show_emote = k == "emote"
        show_text = k in ("change_sprite", "add_temp_actor")
        show_patrol = k == "advanced_move"

        for w, vis in (
            (self.st_frame_lbl, show_frame), (self.st_frame_spin, show_frame),
            (self.st_flip_chk, show_flip), (self.st_loop_chk, show_loop),
            (self.st_anim_pick_btn, show_anim),
            (self.st_ms_lbl, show_ms), (self.st_ms_spin, show_ms),
            (self.st_frames_lbl, show_anim), (self.st_frames_edit, show_anim),
            (self.st_xy_lbl, show_xy), (self.st_xy_row_widget, show_xy),
            (self.st_cont_chk, show_cont),
            (self.st_facing_lbl, show_facing), (self.st_facing_combo, show_facing),
            (self.st_reset_ext_chk, show_reset_ext),
            (self.st_flags_row, show_flip or show_loop or show_cont or show_reset_ext),
            (self.st_emote_lbl, show_emote), (self.st_emote_combo, show_emote),
            (self.st_asset_lbl, show_text), (self.st_asset_combo, show_text),
            (self.st_text_lbl, show_text), (self.st_text_edit, show_text),
            (self.patrol_box, show_patrol),
        ):
            w.setVisible(vis)

        self.st_ms_lbl.setText("Duration (ms):" if k == "shake" else "Speed (ms):")
        if not show_patrol and self.patrol_pick_btn.isChecked():
            self.patrol_pick_btn.setChecked(False)

        with QSignalBlocker(self.st_frame_spin):
            self.st_frame_spin.setValue(act.frame)
        with QSignalBlocker(self.st_flip_chk):
            self.st_flip_chk.setChecked(act.flip)
        with QSignalBlocker(self.st_loop_chk):
            self.st_loop_chk.setChecked(act.loop)
        with QSignalBlocker(self.st_cont_chk):
            self.st_cont_chk.setChecked(act.continue_flag)
        with QSignalBlocker(self.st_ms_spin):
            self.st_ms_spin.setValue(act.duration_ms if k == "shake" else act.frame_ms)
        with QSignalBlocker(self.st_frames_edit):
            self.st_frames_edit.setText(" ".join(str(f) for f in act.frames))

        if k == "position_offset":
            self.st_xy_lbl.setText("Offset px (X / Y) — or Shift+Drag on map:")
            xv, yv = act.offset_x, act.offset_y
        elif k == "extend_source_rect":
            self.st_xy_lbl.setText("Extend W / H (px):")
            xv, yv = act.extend_w, act.extend_h
        elif k == "move":
            self.st_xy_lbl.setText("Walk delta dX / dY (tiles):")
            xv, yv = act.dx, act.dy
        else:
            self.st_xy_lbl.setText("Tile X / Y:")
            xv, yv = act.x, act.y
        with QSignalBlocker(self.st_x_spin), QSignalBlocker(self.st_y_spin):
            self.st_x_spin.setValue(xv)
            self.st_y_spin.setValue(yv)

        with QSignalBlocker(self.st_facing_combo):
            self.st_facing_combo.setCurrentIndex(max(0, self.st_facing_combo.findData(act.facing)))
        with QSignalBlocker(self.st_reset_ext_chk):
            self.st_reset_ext_chk.setChecked(act.reset_extend)
        with QSignalBlocker(self.st_emote_combo):
            self.st_emote_combo.setCurrentIndex(max(0, self.st_emote_combo.findData(act.emote_id)))

        cur_token = act.temp_actor_asset_id if k == "add_temp_actor" else act.sprite_asset
        if show_text:
            self._populate_staging_asset_combo(k, cur_token)
        with QSignalBlocker(self.st_text_edit):
            self.st_text_edit.setText(cur_token)

        if show_patrol:
            parts = [
                f"Move({s.dx:+d},{s.dy:+d})" if s.kind == "move" else f"Pause({s.facing} {s.duration_ms}ms)"
                for s in act.patrol_steps
            ]
            self.patrol_summary_lbl.setText(" → ".join(parts) if parts else "No patrol steps yet — click tiles on the map!")

    def _render_passive(self) -> None:
        self._loading = True
        try:
            pf = PASSIVE_FESTIVAL_BY_ID[self._passive_id]
            self.pf_title_lbl.setText(pf.name)
            overlay_note = f" + {pf.overlay_map}" if pf.overlay_map else ""
            self.pf_meta_lbl.setText(
                f"{pf.season.title()} {pf.start_day}–{pf.end_day} · Map: {pf.preview_map}{overlay_note}"
            )

            for lay, married in ((self.pf_single_btns_layout, False), (self.pf_married_btns_layout, True)):
                _clear_layout(lay)
                trigger = "marriage_passive_festival" if married else "passive_festival"
                days = [*range(1, pf.num_days + 1), 0]
                for idx_d, day_num in enumerate(days):
                    exists = any(
                        r.enabled
                        and r.trigger_kind == trigger
                        and r.passive_festival_id.casefold() == pf.id.casefold()
                        and r.passive_festival_day == day_num
                        for r in self._pack.rules
                    )
                    caption = "All Days" if day_num == 0 else f"Day {day_num}"
                    btn = QToolButton()
                    btn.setText(_qt_escape(("✓ " if exists else "+ ") + caption))
                    btn.setObjectName("painterToggle")
                    btn.setMinimumWidth(0)
                    btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                    btn.clicked.connect(
                        lambda _=False, fid=pf.id, d=day_num, m=married: self.passiveRuleJumpRequested.emit(fid, d, m)
                    )
                    lay.addWidget(btn, idx_d // 2, idx_d % 2)

            self.pf_dialogue_composer.set_canonical_text(
                self._pack.special_days.passive_festival_dialogues.get(pf.id, "")
            )

            is_desert = pf.id == "DesertFestival"
            self.desert_vendor_card.setVisible(is_desert)
            if is_desert:
                sd = self._pack.special_days
                with QSignalBlocker(self.desert_vendor_chk):
                    self.desert_vendor_chk.setChecked(sd.desert_vendor_enabled)
                keys = {r.resolved_schedule_key().casefold() for r in self._pack.rules if r.enabled}
                self.desert_excl_banner.setVisible(
                    sd.desert_vendor_enabled and {"desertfestival_1", "desertfestival_2", "desertfestival_3"}.issubset(keys)
                )
                with QSignalBlocker(self.vendor_table):
                    self.vendor_table.setRowCount(0)
                    for item in sd.desert_vendor_items:
                        r = self.vendor_table.rowCount()
                        self.vendor_table.insertRow(r)
                        self.vendor_table.setItem(r, 0, QTableWidgetItem(item.item_id))
                        self.vendor_table.setItem(r, 1, QTableWidgetItem(str(item.price)))
                        self.vendor_table.setItem(r, 2, QTableWidgetItem(str(item.stock)))
                        self.vendor_table.setItem(r, 3, QTableWidgetItem(item.condition))
        finally:
            self._loading = False

    # === Mutation Handlers ===

    def _commit_entry(self, entry: ActiveFestivalEntry) -> None:
        fests = dict(self._pack.festivals)
        fests[self._festival_id] = entry
        self._pack = replace(self._pack, festivals=fests)
        self.packChanged.emit(self._pack)

    def _commit_spot(self, spot: FestivalSpot) -> None:
        entry = self._current_entry()
        if self._year_num == 1:
            plan = replace(entry.year1, setup=spot) if self._phase == "set_up" else replace(entry.year1, main_event=spot)
            self._commit_entry(replace(entry, year1=plan))
        else:
            base_y2 = entry.year2 if entry.year2_override else entry.year1
            plan = replace(base_y2, setup=spot) if self._phase == "set_up" else replace(base_y2, main_event=spot)
            self._commit_entry(replace(entry, year2_override=True, year2=plan))

    def _on_attends_toggled(self, checked: bool) -> None:
        if self._loading:
            return
        entry = self._current_entry()
        y1 = entry.year1
        if checked and y1.setup is None:
            y1 = replace(y1, setup=FestivalSpot(x=25, y=25, facing="down"))
        self._commit_entry(replace(entry, attends=checked, year1=y1))
        self._render_active()

    def _customize_year2(self) -> None:
        entry = self._current_entry()
        self._commit_entry(replace(entry, year2_override=True, year2=entry.year1))
        self._render_active()

    def _reset_year2(self) -> None:
        entry = self._current_entry()
        self._commit_entry(replace(entry, year2_override=False, year2=FestivalYearPlan()))
        self._render_active()

    def _on_spot_edited(self, *_args) -> None:
        if self._loading:
            return
        cur = self._current_spot()
        facing = next((k for k, b in self.spot_facing_btns.items() if b.isChecked()), "down")
        updated_spot = FestivalSpot(
            x=self.spot_x_spin.value(),
            y=self.spot_y_spin.value(),
            facing=facing,  # type: ignore[arg-type]
            staging=cur.staging if cur is not None else (),
        )
        self._commit_spot(updated_spot)
        self._update_overlap_badge()
        if self._festival_id == "winter25":
            self.ws_walkway_warn.setVisible((updated_spot.x, updated_spot.y) in WINTER_STAR_CUTSCENE_WALKWAY)

    def add_staging_action(self, kind: str) -> None:
        if kind not in STAGING_ACTION_KINDS:
            return
        spot = self._current_spot() or FestivalSpot(x=self.spot_x_spin.value(), y=self.spot_y_spin.value(), facing="down")
        defaults: dict[str, Any] = {"id": str(uuid.uuid4()), "kind": kind, "phase": self._phase}
        if kind == "show_frame":
            defaults["frame"] = 16
        elif kind == "animate":
            defaults.update(frames=(16, 17), frame_ms=200, loop=True)
        elif kind == "position_offset":
            defaults.update(offset_x=0, offset_y=-16)
        elif kind == "extend_source_rect":
            defaults.update(extend_w=16, extend_h=0)
        elif kind == "emote":
            defaults.update(emote_id=32, continue_flag=True)
        elif kind == "shake":
            defaults.update(duration_ms=400)
        elif kind == "move":
            defaults.update(dx=1, dy=0, facing="right", continue_flag=True)
        elif kind == "warp":
            defaults.update(x=spot.x, y=spot.y)
        elif kind == "add_temp_actor":
            first_ta = self._assets.temp_actors[0].slug if self._assets.temp_actors else "TempProp"
            defaults.update(x=spot.x + 1, y=spot.y, temp_actor_asset_id=first_ta)
        elif kind == "change_sprite" and self._assets.outfits:
            first_o = self._assets.outfits[0]
            if first_o.suffix:
                defaults["sprite_asset"] = f"Characters/{self._npc_slug}_{first_o.suffix}"
        action = FestivalStagingAction(**defaults)
        actions = (*spot.staging, action)
        self._selected_staging_idx = len(actions) - 1
        self._commit_spot(replace(spot, staging=actions))
        self._render_active()

    def _remove_selected_staging(self) -> None:
        spot = self._current_spot()
        if spot is None or not (0 <= self._selected_staging_idx < len(spot.staging)):
            return
        actions = list(spot.staging)
        actions.pop(self._selected_staging_idx)
        self._selected_staging_idx = min(self._selected_staging_idx, len(actions) - 1)
        self._commit_spot(replace(spot, staging=tuple(actions)))
        self._render_active()

    def _on_staging_selected(self, row: int) -> None:
        if self._loading:
            return
        self._selected_staging_idx = row
        spot = self._current_spot()
        self.del_staging_btn.setEnabled(spot is not None and 0 <= row < len(spot.staging))
        self._render_staging_editor(spot)

    def _on_staging_quick_pose(self, frame_idx: int) -> None:
        with QSignalBlocker(self.st_frame_spin):
            self.st_frame_spin.setValue(frame_idx)
        self._on_staging_fields_edited()

    def _on_staging_asset_combo_changed(self, _idx: int) -> None:
        if self._loading:
            return
        val = str(self.st_asset_combo.currentData() or "")
        if val:
            with QSignalBlocker(self.st_text_edit):
                self.st_text_edit.setText(val)
            self._on_staging_fields_edited()

    def _on_staging_fields_edited(self, *_args) -> None:
        if self._loading:
            return
        spot = self._current_spot()
        if spot is None or not (0 <= self._selected_staging_idx < len(spot.staging)):
            return
        act = spot.staging[self._selected_staging_idx]
        k = act.kind

        frames_parsed = [int(tok) for tok in self.st_frames_edit.text().replace(",", " ").split() if tok.isdigit()]
        phase_data = self.st_phase_combo.currentData()
        phase_val = phase_data[0] if isinstance(phase_data, tuple) else self._phase
        post_key = phase_data[1] if isinstance(phase_data, tuple) else ""

        updates: dict[str, Any] = {
            "phase": phase_val,
            "post_event_key": post_key,
            "flip": self.st_flip_chk.isChecked(),
            "loop": self.st_loop_chk.isChecked(),
            "continue_flag": self.st_cont_chk.isChecked(),
            "facing": str(self.st_facing_combo.currentData() or "down"),
        }
        if k == "show_frame":
            updates["frame"] = self.st_frame_spin.value()
            self.st_sprite_preview.set_sequence((updates["frame"],), flip=updates["flip"])
            self.st_quick_pose_strip.set_selected_frame(updates["frame"])
        elif k == "animate":
            updates["frame_ms"] = self.st_ms_spin.value()
            if frames_parsed:
                updates["frames"] = tuple(frames_parsed)
            self.st_sprite_preview.set_sequence(
                updates.get("frames", act.frames) or (0,),
                frame_ms=updates["frame_ms"],
                flip=updates["flip"],
            )
        elif k == "shake":
            updates["duration_ms"] = self.st_ms_spin.value()
        elif k == "position_offset":
            updates["offset_x"] = max(-512, min(512, self.st_x_spin.value()))
            updates["offset_y"] = max(-512, min(512, self.st_y_spin.value()))
        elif k == "extend_source_rect":
            updates["extend_w"] = max(-512, min(512, self.st_x_spin.value()))
            updates["extend_h"] = max(-512, min(512, self.st_y_spin.value()))
            updates["reset_extend"] = self.st_reset_ext_chk.isChecked()
            ext = (0, 0) if updates["reset_extend"] else (updates["extend_w"], updates["extend_h"])
            self.st_sprite_preview.set_sequence((0,), extend_source_rect=ext)
        elif k == "move":
            updates["dx"] = max(-256, min(256, self.st_x_spin.value()))
            updates["dy"] = max(-256, min(256, self.st_y_spin.value()))
        elif k in ("warp", "add_temp_actor"):
            updates["x"] = max(0, min(4095, self.st_x_spin.value()))
            updates["y"] = max(0, min(4095, self.st_y_spin.value()))
            if k == "add_temp_actor":
                updates["temp_actor_asset_id"] = self.st_text_edit.text().strip()
        elif k == "emote":
            updates["emote_id"] = int(self.st_emote_combo.currentData() or 32)
        elif k == "change_sprite":
            updates["sprite_asset"] = self.st_text_edit.text().strip()

        updated = replace(act, **updates)
        actions = list(spot.staging)
        actions[self._selected_staging_idx] = updated
        self._commit_spot(replace(spot, staging=tuple(actions)))
        item = self.staging_list.item(self._selected_staging_idx)
        if item is not None:
            item.setText(self._staging_list_label(updated))

    def _open_festival_anim_picker(self) -> None:
        spot = self._current_spot()
        if spot is None or not (0 <= self._selected_staging_idx < len(spot.staging)):
            return
        act = spot.staging[self._selected_staging_idx]
        existing_clip = self._assets.get_clip(act.clip_id) if act.clip_id else None
        dlg = RoutineAnimationDialog(
            context_mode="festival",
            assets=self._assets,
            clip=existing_clip,
            sprite_image=self._sprite_image,
            sprite_path=self._sprite_path,
            project_root=self._project_root,
            game_root=self._game_root,
            outfit_frame_counts=self._outfit_frame_counts,
            festival_id=self._festival_id,
            npc_slug=self._npc_slug,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        built = dlg.result_clip()
        if built is None:
            return
        clips = list(self._assets.clips)
        replaced = False
        for i, c in enumerate(clips):
            if c.id == built.id:
                clips[i] = built
                replaced = True
                break
        if not replaced:
            clips.append(built)
        self._assets = replace(self._assets, clips=tuple(clips))
        self.assetsChanged.emit(self._assets)
        updated = replace(
            act,
            clip_id=built.id,
            frames=built.expanded_frames(),
            frame_ms=built.frame_ms,
            flip=built.flip,
            loop=(built.mode == "loop"),
        )
        actions = list(spot.staging)
        actions[self._selected_staging_idx] = updated
        self._commit_spot(replace(spot, staging=tuple(actions)))
        self._render_active()

    def _append_patrol_pause(self) -> None:
        spot = self._current_spot()
        if spot is None or not (0 <= self._selected_staging_idx < len(spot.staging)):
            return
        act = spot.staging[self._selected_staging_idx]
        if act.kind != "advanced_move":
            return
        steps = (*act.patrol_steps, PatrolStep(kind="pause", facing=spot.facing, duration_ms=2000))
        actions = list(spot.staging)
        actions[self._selected_staging_idx] = replace(act, patrol_steps=steps)
        self._commit_spot(replace(spot, staging=tuple(actions)))
        self._render_active()

    def _clear_patrol_steps(self) -> None:
        spot = self._current_spot()
        if spot is None or not (0 <= self._selected_staging_idx < len(spot.staging)):
            return
        act = spot.staging[self._selected_staging_idx]
        if act.kind != "advanced_move":
            return
        actions = list(spot.staging)
        actions[self._selected_staging_idx] = replace(act, patrol_steps=())
        self._commit_spot(replace(spot, staging=tuple(actions)))
        self._render_active()

    def _preview_selected_staging(self) -> None:
        spot = self._current_spot()
        if spot is None or not (0 <= self._selected_staging_idx < len(spot.staging)):
            self.stagingPreviewRequested.emit(None)
            return
        self.stagingPreviewRequested.emit(spot.staging[self._selected_staging_idx])

    def _active_dialogue_preview_text(self) -> str:
        composers = (
            self.dlg_y1_composer,
            self.dlg_y2_composer,
            self.dlg_spouse_composer,
            self.dlg_roommate_composer,
        )
        cur_idx = self.dlg_occ_stack.currentIndex()
        if 0 <= cur_idx < len(composers):
            txt = composers[cur_idx].canonical_text()
            if txt.strip():
                return txt
        y2_txt = self.dlg_y2_composer.canonical_text()
        return y2_txt if (self._year_num == 2 and y2_txt.strip()) else self.dlg_y1_composer.canonical_text()

    def _on_fest_dialogue_preview_toggled(self, checked: bool) -> None:
        self.dialoguePreviewToggled.emit(checked, self._active_dialogue_preview_text())

    def _on_dialogue_edited(self, _canonical: str = "") -> None:
        if self._loading:
            return
        entry = self._current_entry()
        y1_text = self.dlg_y1_composer.canonical_text()
        y2_text = self.dlg_y2_composer.canonical_text()
        sp_text = self.dlg_spouse_composer.canonical_text()
        rm_text = self.dlg_roommate_composer.canonical_text()
        self._sync_dialogue_occasion_dots()

        y1 = replace(entry.year1, dialogue=y1_text)
        if self._year_num == 1:
            y1 = replace(y1, spouse_dialogue=sp_text, roommate_dialogue=rm_text)
        y2_override = entry.year2_override or bool(y2_text.strip())
        if y2_override:
            base_y2 = entry.year2 if entry.year2_override else y1
            y2 = replace(base_y2, dialogue=y2_text)
            if self._year_num == 2:
                y2 = replace(y2, spouse_dialogue=sp_text, roommate_dialogue=rm_text)
        else:
            y2 = FestivalYearPlan()
        self._commit_entry(replace(entry, year1=y1, year2_override=y2_override, year2=y2))
        if self.fest_preview_dlg_btn.isChecked():
            self.dialoguePreviewToggled.emit(True, self._active_dialogue_preview_text())

    def _on_pf_dialogue_edited(self, _canonical: str = "") -> None:
        if self._loading:
            return
        dlgs = dict(self._pack.special_days.passive_festival_dialogues)
        txt = self.pf_dialogue_composer.canonical_text()
        if txt.strip():
            dlgs[self._passive_id] = txt
        else:
            dlgs.pop(self._passive_id, None)
        self._pack = replace(self._pack, special_days=replace(self._pack.special_days, passive_festival_dialogues=dlgs))
        self.packChanged.emit(self._pack)

    def _on_special_festival_edited(self, *_args) -> None:
        if self._loading:
            return
        sd = self._pack.special_days
        if self._festival_id == "spring24":
            new_sd = replace(
                sd,
                flower_dance_can_dance=self.fd_mode_combo.currentData(),
                flower_dance_accept=self.fd_accept_composer.canonical_text(),
                flower_dance_accept_spouse=self.fd_accept_spouse_composer.canonical_text(),
                flower_dance_decline=self.fd_decline_composer.canonical_text(),
            )
            self._pack = replace(self._pack, special_days=new_sd)
            self._update_flower_dance_badge()
            self.packChanged.emit(self._pack)
        elif self._festival_id == "winter25":
            gifts = tuple(tok.strip() for tok in self.ws_gifts_edit.text().split(",") if tok.strip())
            new_sd = replace(
                sd,
                winter_star_participant=str(self.ws_mode_combo.currentData() or "auto"),
                winter_star_gifts=gifts,
                winter_star_give_before=self.ws_give_before_composer.canonical_text(),
                winter_star_give_after=self.ws_give_after_composer.canonical_text(),
                winter_star_receive_gift=self.ws_receive_composer.canonical_text(),
            )
            self._pack = replace(self._pack, special_days=new_sd)
            self.packChanged.emit(self._pack)

    def _add_vendor_item(self) -> None:
        items = list(self._pack.special_days.desert_vendor_items)
        items.append(DesertVendorShopItem(item_id="(O)395", price=15, stock=1, condition=""))
        self._pack = replace(self._pack, special_days=replace(self._pack.special_days, desert_vendor_items=tuple(items)))
        self._render_passive()
        self.packChanged.emit(self._pack)

    def _remove_vendor_item(self) -> None:
        row = self.vendor_table.currentRow()
        items = list(self._pack.special_days.desert_vendor_items)
        if 0 <= row < len(items):
            items.pop(row)
            self._pack = replace(self._pack, special_days=replace(self._pack.special_days, desert_vendor_items=tuple(items)))
            self._render_passive()
            self.packChanged.emit(self._pack)

    def _on_desert_vendor_edited(self, *_args) -> None:
        if self._loading:
            return
        items: list[DesertVendorShopItem] = []
        for r in range(self.vendor_table.rowCount()):
            id_it = self.vendor_table.item(r, 0)
            pr_it = self.vendor_table.item(r, 1)
            st_it = self.vendor_table.item(r, 2)
            co_it = self.vendor_table.item(r, 3)
            iid = id_it.text().strip() if id_it else ""
            if not iid:
                continue
            try:
                price = max(0, min(999999, int(pr_it.text().strip()))) if pr_it else 10
            except ValueError:
                price = 10
            try:
                stock = max(-1, min(9999, int(st_it.text().strip()))) if st_it else 1
            except ValueError:
                stock = 1
            cond = co_it.text().strip() if co_it else ""
            items.append(DesertVendorShopItem(item_id=iid, price=price, stock=stock, condition=cond))
        enabled = self.desert_vendor_chk.isChecked()
        self._pack = replace(
            self._pack,
            special_days=replace(
                self._pack.special_days,
                desert_vendor_enabled=enabled,
                desert_vendor_items=tuple(items),
            ),
        )
        keys = {r.resolved_schedule_key().casefold() for r in self._pack.rules if r.enabled}
        self.desert_excl_banner.setVisible(
            enabled and {"desertfestival_1", "desertfestival_2", "desertfestival_3"}.issubset(keys)
        )
        self.packChanged.emit(self._pack)
