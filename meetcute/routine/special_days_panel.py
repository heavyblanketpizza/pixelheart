"""Tabbed Special Days, Ginger Island Resort, Conditional Homes, Fallbacks & Spouse Patio panel."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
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

from meetcute_core.dialogue_codec import clean_story_snippet
from meetcute_core.locations import VANILLA_LOCATIONS
from meetcute_core.routine import (
    FACINGS,
    LocationReplacement,
    RoutinePack,
    SpecialDaysPlan,
)
from .daily_panel import CodecDialogueEdit
from ..location_picker import MapSelector
from ..schedule_time import install_wheel_guard
from ..skin import COLORS
from ..widgets import button, card, label


_RESORT_KEY_PRESETS: tuple[tuple[str, str], ...] = (
    ("Resort", "General Resort greeting"),
    ("Resort_Entering", "Arriving at Ginger Island"),
    ("Resort_Leaving", "Heading back to the boat"),
    ("Resort_Shore", "Relaxing by the shore"),
    ("Resort_Chair", "Lounging on a beach chair"),
    ("Resort_Bar", "Visiting Gus's beach bar"),
    ("Resort_Towel", "Lying on a beach towel"),
    ("Resort_Umbrella", "Under a beach umbrella"),
    ("Resort_Dance", "Dancing at the resort"),
    ("Resort_Wander", "Strolling around the resort"),
)
_RESORT_LABEL_BY_KEY: dict[str, str] = dict(_RESORT_KEY_PRESETS)

_ISLAND_MODES: tuple[tuple[str, str], ...] = (
    ("Auto (Stardew default)", "auto"),
    ("Always eligible", "TRUE"),
    ("Never visit Resort", "FALSE"),
    ("Custom condition…", "__custom__"),
)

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


def _wrap_card_labels(container: QWidget) -> None:
    for lbl in container.findChildren(QLabel):
        lbl.setWordWrap(True)
        lbl.setMinimumWidth(0)


_SPECIAL_TAB_KEYS: tuple[str, ...] = ("green_rain", "resort", "homes")


class SpecialDaysPanel(QWidget):
    """Clean 3-tab inspector for Green Rain, Ginger Island Resort, and Homes & Spouse Patio."""

    packChanged = Signal(object)             # RoutinePack
    openGreenRainRuleRequested = Signal()
    openSpritesRequested = Signal(int, str)  # (frame_index, outfit_name)
    openPatioRequested = Signal()
    mapPreviewRequested = Signal(str, int, int, str)  # (location, x, y, season)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAccessibleName("Special Days, Ginger Island Resort, and Home settings")
        self.setMinimumWidth(0)

        self._loading = False
        self._pack: RoutinePack = RoutinePack()
        self._character: dict[str, Any] = {}
        self._outfit_frame_counts: dict[str, int] = {}
        self._extra_locations: dict[str, str] = {}
        self._selected_resort_key: str = "Resort"

        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        bar = QFrame()
        bar.setObjectName("specialTabBar")
        bar.setFixedHeight(36)
        bar.setStyleSheet(
            f"QFrame#specialTabBar {{ background: {COLORS['highlight']}; border-bottom: 1px solid {COLORS['rule']}; }}"
            "QFrame#specialTabBar QToolButton#painterToggle { min-height: 22px; max-height: 26px; padding: 2px 8px; }"
        )
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(8, 4, 8, 4)
        bl.setSpacing(5)
        self._tab_group = QButtonGroup(self)
        self._tab_btns: list[QToolButton] = []
        for idx, caption in enumerate(("Green Rain", "Island Resort", "Homes && Patio")):
            tb = QToolButton()
            tb.setText(caption)
            tb.setCheckable(True)
            tb.setChecked(idx == 0)
            tb.setObjectName("painterToggle")
            tb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            tb.clicked.connect(lambda _=False, i=idx: self._select_tab(i))
            self._tab_group.addButton(tb)
            self._tab_btns.append(tb)
            bl.addWidget(tb, 1)
        outer.addWidget(bar)

        self.tab_stack = QStackedWidget()
        self.tab_stack.setMinimumWidth(0)
        self.tab_stack.addWidget(self._wrap_scroll(self._build_green_rain_tab()))
        self.tab_stack.addWidget(self._wrap_scroll(self._build_resort_tab()))
        self.tab_stack.addWidget(self._wrap_scroll(self._build_home_tab()))
        outer.addWidget(self.tab_stack, 1)

    @staticmethod
    def _wrap_scroll(w: QWidget) -> QScrollArea:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setWidget(w)
        return sc

    def _select_tab(self, idx: int) -> None:
        clamped = max(0, min(len(self._tab_btns) - 1, int(idx)))
        self.tab_stack.setCurrentIndex(clamped)
        for i, b in enumerate(self._tab_btns):
            with QSignalBlocker(b):
                b.setChecked(i == clamped)
        if clamped == 1:
            self.mapPreviewRequested.emit("IslandSouth", 17, 25, "summer")

    def current_tab_index(self) -> int:
        return self.tab_stack.currentIndex()

    def current_tab_key(self) -> str:
        idx = self.tab_stack.currentIndex()
        return _SPECIAL_TAB_KEYS[idx] if 0 <= idx < len(_SPECIAL_TAB_KEYS) else "green_rain"

    def select_tab_by_key(self, key: str) -> bool:
        low = (key or "").strip().lower()
        if low in _SPECIAL_TAB_KEYS:
            self._select_tab(_SPECIAL_TAB_KEYS.index(low))
            return True
        return False

    def set_portraits(self, frames: list) -> None:
        for comp in (
            self.gr_y1_composer,
            self.gr_y2_composer,
            self.gr_after_composer,
            self.resort_dialogue_composer,
            self.patio_dialogue_composer,
        ):
            comp.set_portraits(frames)

    def _build_green_rain_tab(self) -> QWidget:
        host = QWidget()
        root = QVBoxLayout(host)
        root.setContentsMargins(10, 10, 10, 14)
        root.setSpacing(10)

        self.green_rain_card, gr_lay = card(
            "Green Rain (Year 1)",
            "Year 1 summer Green Rain runs a dedicated shelter schedule and special dialogue. Year 2+ uses normal rain.",
        )
        _wrap_card_labels(self.green_rain_card)
        gr_lay.setContentsMargins(12, 10, 12, 12)
        gr_lay.setSpacing(8)

        self.green_rain_status = label("No Year 1 schedule yet", "badge", True)
        gr_lay.addWidget(self.green_rain_status)

        self.green_rain_rule_btn = button("Edit Year 1 schedule", self.openGreenRainRuleRequested.emit, "primary")
        self.green_rain_rule_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.green_rain_rule_btn.setMinimumWidth(0)
        gr_lay.addWidget(self.green_rain_rule_btn)

        gr_seg_row = QHBoxLayout()
        gr_seg_row.setContentsMargins(0, 2, 0, 0)
        gr_seg_row.setSpacing(4)
        self._gr_occ_group = QButtonGroup(self)
        self._gr_occ_btns: list[QToolButton] = []
        for idx, caption in enumerate(("Year 1", "Year 2+", "Day after")):
            tb = QToolButton()
            tb.setText(caption)
            tb.setCheckable(True)
            tb.setChecked(idx == 0)
            tb.setObjectName("painterToggle")
            tb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            tb.setStyleSheet(
                "QToolButton#painterToggle { min-height: 20px; max-height: 24px; padding: 1px 4px; font-size: 11px; }"
            )
            tb.clicked.connect(lambda _=False, i=idx: self._select_green_rain_slot(i))
            self._gr_occ_group.addButton(tb)
            self._gr_occ_btns.append(tb)
            gr_seg_row.addWidget(tb, 1)
        gr_lay.addLayout(gr_seg_row)

        self.gr_dialogue_stack = QStackedWidget()
        self.gr_dialogue_stack.setMinimumWidth(0)

        self.gr_y1_composer = CodecDialogueEdit(
            "What they say during the mysterious Year 1 Green Rain…",
            height=74,
            accessible_name="Year 1 Green Rain dialogue",
        )
        self.gr_y1_composer.canonicalChanged.connect(self._on_special_edited)
        self.gr_y1_edit = self.gr_y1_composer.editor

        self.gr_y2_composer = CodecDialogueEdit(
            "What they say during Green Rain in Year 2 and onward…",
            height=74,
            accessible_name="Year 2 Green Rain dialogue",
        )
        self.gr_y2_composer.canonicalChanged.connect(self._on_special_edited)
        self.gr_y2_edit = self.gr_y2_composer.editor

        self.gr_after_composer = CodecDialogueEdit(
            "What they say the morning after Green Rain clears…",
            height=74,
            accessible_name="Day after Green Rain dialogue",
        )
        self.gr_after_composer.canonicalChanged.connect(self._on_special_edited)
        self.gr_after_edit = self.gr_after_composer.editor

        for comp in (self.gr_y1_composer, self.gr_y2_composer, self.gr_after_composer):
            self.gr_dialogue_stack.addWidget(comp)
        gr_lay.addWidget(self.gr_dialogue_stack)

        root.addWidget(self.green_rain_card)
        root.addStretch(1)
        return host

    def _select_green_rain_slot(self, idx: int) -> None:
        clamped = max(0, min(2, int(idx)))
        self.gr_dialogue_stack.setCurrentIndex(clamped)
        for i, btn in enumerate(self._gr_occ_btns):
            with QSignalBlocker(btn):
                btn.setChecked(i == clamped)

    def _sync_green_rain_dots(self) -> None:
        base_labels = ("Year 1", "Year 2+", "Day after")
        composers = (self.gr_y1_composer, self.gr_y2_composer, self.gr_after_composer)
        for btn, base, comp in zip(self._gr_occ_btns, base_labels, composers):
            btn.setText(f"{base} ·" if comp.canonical_text().strip() else base)

    def _build_resort_tab(self) -> QWidget:
        host = QWidget()
        root = QVBoxLayout(host)
        root.setContentsMargins(10, 10, 10, 14)
        root.setSpacing(10)

        self.resort_card, res_lay = card(
            "Ginger Island Resort",
            "Control whether this character can take Willy's boat to Ginger Island and what they say on the beach.",
        )
        _wrap_card_labels(self.resort_card)
        res_lay.setContentsMargins(12, 10, 12, 12)
        res_lay.setSpacing(8)

        res_lay.addWidget(label("Island visits", "fieldLabel", True))
        self.island_mode_combo = _shrinkable_combo(QComboBox())
        for caption, val in _ISLAND_MODES:
            self.island_mode_combo.addItem(caption, val)
        install_wheel_guard(self.island_mode_combo)
        self.island_mode_combo.currentIndexChanged.connect(self._on_island_mode_changed)
        res_lay.addWidget(self.island_mode_combo)

        self.island_custom_edit = _shrinkable_edit(QLineEdit())
        self.island_custom_edit.setPlaceholderText("Game State Query, e.g. !DAY_OF_WEEK Tuesday")
        self.island_custom_edit.setVisible(False)
        self.island_custom_edit.textChanged.connect(self._on_special_edited)
        res_lay.addWidget(self.island_custom_edit)

        self.beach_badge = label("Beach sheet: checking…", "badge", True)
        res_lay.addWidget(self.beach_badge)

        resort_actions = QHBoxLayout()
        resort_actions.setSpacing(6)
        self.preview_island_btn = QToolButton()
        self.preview_island_btn.setText("View Resort Map")
        self.preview_island_btn.setObjectName("painterToggle")
        self.preview_island_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.preview_island_btn.clicked.connect(lambda: self.mapPreviewRequested.emit("IslandSouth", 17, 25, "summer"))
        resort_actions.addWidget(self.preview_island_btn, 1)

        self.beach_sprites_btn = QToolButton()
        self.beach_sprites_btn.setText("Open Beach Sprites")
        self.beach_sprites_btn.setObjectName("painterToggle")
        self.beach_sprites_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.beach_sprites_btn.clicked.connect(lambda: self.openSpritesRequested.emit(0, "beach"))
        resort_actions.addWidget(self.beach_sprites_btn, 1)
        res_lay.addLayout(resort_actions)

        res_lay.addWidget(label("Resort dialogue occasions", "fieldLabel", True))

        self.resort_list = QListWidget()
        self.resort_list.setMinimumWidth(0)
        self.resort_list.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.resort_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.resort_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.resort_list.setMinimumHeight(132)
        self.resort_list.setMaximumHeight(176)
        self.resort_list.setAccessibleName("Ginger Island Resort dialogue occasions")
        self.resort_list.currentItemChanged.connect(self._on_resort_occasion_selected)
        res_lay.addWidget(self.resort_list)

        self.resort_selected_lbl = label("General Resort greeting", "fieldLabel", True)
        res_lay.addWidget(self.resort_selected_lbl)

        self.resort_dialogue_composer = CodecDialogueEdit(
            "What they say during this Island Resort moment…",
            height=72,
            accessible_name="Selected Resort occasion dialogue",
        )
        self.resort_dialogue_composer.canonicalChanged.connect(self._on_resort_dialogue_edited)
        self.resort_dialogue_edit = self.resort_dialogue_composer.editor
        res_lay.addWidget(self.resort_dialogue_composer)

        custom_row = QHBoxLayout()
        custom_row.setSpacing(6)
        self.resort_key_combo = _shrinkable_combo(QComboBox())
        self.resort_key_combo.setEditable(True)
        for key, desc in _RESORT_KEY_PRESETS:
            self.resort_key_combo.addItem(f"{desc} ({key})", key)
        install_wheel_guard(self.resort_key_combo)
        custom_row.addWidget(self.resort_key_combo, 1)
        self.add_resort_dlg_btn = QToolButton()
        self.add_resort_dlg_btn.setText("+ Add")
        self.add_resort_dlg_btn.setObjectName("painterToggle")
        self.add_resort_dlg_btn.clicked.connect(self._add_resort_dialogue)
        custom_row.addWidget(self.add_resort_dlg_btn)
        self.del_resort_dlg_btn = QToolButton()
        self.del_resort_dlg_btn.setText("Clear")
        self.del_resort_dlg_btn.setObjectName("painterToggle")
        self.del_resort_dlg_btn.clicked.connect(self._remove_resort_dialogue)
        custom_row.addWidget(self.del_resort_dlg_btn)
        res_lay.addLayout(custom_row)

        root.addWidget(self.resort_card)
        root.addStretch(1)
        return host

    def _build_home_tab(self) -> QWidget:
        host = QWidget()
        root = QVBoxLayout(host)
        root.setContentsMargins(10, 10, 10, 14)
        root.setSpacing(10)

        self.home_card, home_lay = card(
            "Home, Fallbacks & Spouse Patio",
            "Set morning facing, alternate conditional homes, fallback places when a map is unavailable, and outdoor patio dialogue.",
        )
        _wrap_card_labels(self.home_card)
        home_lay.setContentsMargins(12, 10, 12, 12)
        home_lay.setSpacing(9)

        self.primary_home_label = label("Primary home: Town (32, 62)", "muted", True)
        home_lay.addWidget(self.primary_home_label)

        home_facing_row = QHBoxLayout()
        home_facing_row.setSpacing(4)
        home_facing_row.addWidget(label("Default facing:", "fieldLabel"))
        self.home_facing_group = QButtonGroup(self)
        self.home_facing_btns: dict[str, QToolButton] = {}
        for key, arrow, fname in _FACING_BUTTONS:
            btn = QToolButton()
            btn.setText(arrow)
            btn.setCheckable(True)
            btn.setFixedSize(34, 26)
            btn.setObjectName("painterToggle")
            btn.setToolTip(f"Face {fname} at Home")
            btn.clicked.connect(lambda _=False, f=key: self._on_home_facing_clicked(f))
            self.home_facing_group.addButton(btn)
            self.home_facing_btns[key] = btn
            home_facing_row.addWidget(btn)
        home_facing_row.addStretch(1)
        home_lay.addLayout(home_facing_row)

        home_lay.addWidget(label("Alternate conditional homes", "fieldLabel", True))
        eh_btns = QHBoxLayout()
        eh_btns.setSpacing(6)
        self.add_home_btn = QToolButton()
        self.add_home_btn.setText("+ Add home")
        self.add_home_btn.setObjectName("painterToggle")
        self.add_home_btn.clicked.connect(self._add_extra_home)
        eh_btns.addWidget(self.add_home_btn)
        self.del_home_btn = QToolButton()
        self.del_home_btn.setText("Remove")
        self.del_home_btn.setObjectName("painterToggle")
        self.del_home_btn.clicked.connect(self._remove_extra_home)
        eh_btns.addWidget(self.del_home_btn)
        eh_btns.addStretch(1)
        home_lay.addLayout(eh_btns)

        self.extra_homes_table = QTableWidget(0, 5)
        self.extra_homes_table.setMinimumWidth(0)
        self.extra_homes_table.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.extra_homes_table.setHorizontalHeaderLabels(["Place", "X", "Y", "Face", "Condition"])
        self.extra_homes_table.horizontalHeader().setMinimumSectionSize(36)
        self.extra_homes_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.extra_homes_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.extra_homes_table.setColumnWidth(1, 46)
        self.extra_homes_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.extra_homes_table.setColumnWidth(2, 46)
        self.extra_homes_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.extra_homes_table.setColumnWidth(3, 66)
        self.extra_homes_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.extra_homes_table.verticalHeader().setVisible(False)
        self.extra_homes_table.setMinimumHeight(90)
        self.extra_homes_table.setMaximumHeight(160)
        self.extra_homes_table.itemChanged.connect(self._on_extra_homes_edited)
        home_lay.addWidget(self.extra_homes_table)

        home_lay.addWidget(label("Fallback places (when a map is unavailable)", "fieldLabel", True))
        rep_btns = QHBoxLayout()
        rep_btns.setSpacing(6)
        self.add_rep_btn = QToolButton()
        self.add_rep_btn.setText("+ Add")
        self.add_rep_btn.setObjectName("painterToggle")
        self.add_rep_btn.clicked.connect(self._add_replacement)
        rep_btns.addWidget(self.add_rep_btn)
        self.del_rep_btn = QToolButton()
        self.del_rep_btn.setText("Remove")
        self.del_rep_btn.setObjectName("painterToggle")
        self.del_rep_btn.clicked.connect(self._remove_replacement)
        rep_btns.addWidget(self.del_rep_btn)
        rep_btns.addStretch(1)
        home_lay.addLayout(rep_btns)

        self.cc_dead_code_banner = label(
            "Warning: CommunityCenter_Replacement is dead code in Stardew Valley 1.6 — use a story/mail condition rule instead.",
            "notice",
            True,
        )
        _set_tone(self.cc_dead_code_banner, "warning")
        self.cc_dead_code_banner.setVisible(False)
        home_lay.addWidget(self.cc_dead_code_banner)

        self.replacements_table = QTableWidget(0, 5)
        self.replacements_table.setMinimumWidth(0)
        self.replacements_table.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.replacements_table.setHorizontalHeaderLabels(["Unavailable", "Fallback", "X", "Y", "Face"])
        self.replacements_table.horizontalHeader().setMinimumSectionSize(36)
        self.replacements_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.replacements_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.replacements_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.replacements_table.setColumnWidth(2, 46)
        self.replacements_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.replacements_table.setColumnWidth(3, 46)
        self.replacements_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.replacements_table.setColumnWidth(4, 66)
        self.replacements_table.verticalHeader().setVisible(False)
        self.replacements_table.setMinimumHeight(90)
        self.replacements_table.setMaximumHeight(160)
        home_lay.addWidget(self.replacements_table)

        quick_rep_frame = QFrame()
        quick_rep_frame.setObjectName("statTile")
        qrl = QVBoxLayout(quick_rep_frame)
        qrl.setContentsMargins(8, 6, 8, 6)
        qrl.setSpacing(4)
        qrl.addWidget(label("Default fallback place for new rows:", "muted", True))
        self.rep_target_picker = MapSelector("Town", compact=True)
        self.rep_target_picker.setMinimumWidth(0)
        self.rep_target_picker.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        _shrinkable_combo(self.rep_target_picker.combo, 6)
        _shrinkable_edit(self.rep_target_picker.custom)
        qrl.addWidget(self.rep_target_picker)
        home_lay.addWidget(quick_rep_frame)

        home_lay.addWidget(label("Spouse Patio (sunny non-winter Saturdays)", "fieldLabel", True))
        self.open_patio_btn = button("Open World Patio Editor…", self.openPatioRequested.emit, "quiet")
        self.open_patio_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.open_patio_btn.setMinimumWidth(0)
        home_lay.addWidget(self.open_patio_btn)

        self.patio_dialogue_composer = CodecDialogueEdit(
            "What they say when hanging out on their outdoor spouse patio…",
            height=68,
            accessible_name="Spouse patio dialogue",
        )
        self.patio_dialogue_composer.canonicalChanged.connect(self._on_special_edited)
        self.patio_dialogue_edit = self.patio_dialogue_composer.editor
        home_lay.addWidget(self.patio_dialogue_composer)

        root.addWidget(self.home_card)
        root.addStretch(1)
        return host

    # === Public API ===

    def set_extra_locations(self, locations: Mapping[str, str]) -> None:
        self._extra_locations = dict(locations)
        self.rep_target_picker.set_extra_locations(self._extra_locations)
        self._refresh_table_location_combos()

    def load_pack(
        self,
        pack: RoutinePack,
        *,
        character: Mapping[str, Any] | None = None,
        outfit_frame_counts: Mapping[str, int] | None = None,
    ) -> None:
        self._loading = True
        try:
            self._pack = pack
            if character is not None:
                self._character = dict(character)
            if outfit_frame_counts is not None:
                self._outfit_frame_counts = dict(outfit_frame_counts)

            sd = pack.special_days

            has_gr = any(r.enabled and r.trigger_kind == "green_rain_y1" for r in pack.rules)
            if has_gr:
                self.green_rain_status.setText("Year 1 shelter schedule ready")
                _set_tone(self.green_rain_status, "success")
                self.green_rain_rule_btn.setText("Edit Year 1 schedule")
            else:
                self.green_rain_status.setText("No Year 1 schedule yet")
                _set_tone(self.green_rain_status, "info")
                self.green_rain_rule_btn.setText("+ Create Year 1 schedule")

            self.gr_y1_composer.set_canonical_text(sd.green_rain_dialogue_y1)
            self.gr_y2_composer.set_canonical_text(sd.green_rain_dialogue_y2)
            self.gr_after_composer.set_canonical_text(sd.green_rain_finished_dialogue)
            self._sync_green_rain_dots()

            cvi = (sd.can_visit_island or "auto").strip()
            with QSignalBlocker(self.island_mode_combo), QSignalBlocker(self.island_custom_edit):
                if cvi.lower() == "auto" or not cvi:
                    self.island_mode_combo.setCurrentIndex(self.island_mode_combo.findData("auto"))
                    self.island_custom_edit.setVisible(False)
                    self.island_custom_edit.setText("")
                elif cvi.upper() in ("TRUE", "FALSE"):
                    self.island_mode_combo.setCurrentIndex(self.island_mode_combo.findData(cvi.upper()))
                    self.island_custom_edit.setVisible(False)
                    self.island_custom_edit.setText("")
                else:
                    self.island_mode_combo.setCurrentIndex(self.island_mode_combo.findData("__custom__"))
                    self.island_custom_edit.setVisible(True)
                    self.island_custom_edit.setText(cvi)

            self._update_beach_badge()
            self._populate_resort_list(sd.resort_dialogues)

            h_map = self._character.get("home_map") or "Town"
            h_x = self._character.get("home_x", 32)
            h_y = self._character.get("home_y", 62)
            self.primary_home_label.setText(f"Primary home: {h_map} ({h_x}, {h_y})")
            for key, btn in self.home_facing_btns.items():
                with QSignalBlocker(btn):
                    btn.setChecked(key == (sd.home_facing or "down"))

            self._populate_extra_homes_table(sd.extra_homes)
            self._populate_replacements_table(pack.location_replacements)

            self.patio_dialogue_composer.set_canonical_text(sd.patio_dialogue)
        finally:
            self._loading = False

    def focus_section(self, field: str) -> None:
        low = (field or "").lower()
        if "green_rain" in low:
            self._select_tab(0)
            self.gr_y1_edit.setFocus()
        elif "island" in low or "resort" in low:
            self._select_tab(1)
            self.island_mode_combo.setFocus()
        else:
            self._select_tab(2)
            if "location_replacements" in low:
                self.replacements_table.setFocus()
            elif "patio" in low:
                self.patio_dialogue_edit.setFocus()

    # === Internal Helpers ===

    def _update_beach_badge(self) -> None:
        beach_frames = self._outfit_frame_counts.get("beach")
        cvi = (self._pack.special_days.can_visit_island or "auto").strip().upper()
        if cvi == "FALSE":
            self.beach_badge.setText("Resort visits disabled (Beach sprites optional)")
            _set_tone(self.beach_badge, "info")
        elif beach_frames is None or beach_frames <= 0:
            self.beach_badge.setText("No Beach sprite sheet assigned yet (add 16+ frames for Resort visits)")
            _set_tone(self.beach_badge, "warning")
        elif beach_frames < 16:
            self.beach_badge.setText(f"Beach sheet has only {beach_frames} frames (needs >= 16 walk frames)")
            _set_tone(self.beach_badge, "error")
        else:
            self.beach_badge.setText(f"Beach sprite sheet ready ({beach_frames} frames)")
            _set_tone(self.beach_badge, "success")

    def _resort_row_text(self, key: str, raw_line: str) -> str:
        friendly = _RESORT_LABEL_BY_KEY.get(key, key)
        snippet = clean_story_snippet(raw_line, max_len=46)
        if snippet:
            return f"{friendly} · {snippet}"
        return f"{friendly} · (empty)"

    def _populate_resort_list(self, dialogues: Mapping[str, str]) -> None:
        ordered_keys: list[str] = [key for key, _desc in _RESORT_KEY_PRESETS]
        for extra_key in sorted(dialogues.keys()):
            if extra_key not in ordered_keys:
                ordered_keys.append(extra_key)
        if self._selected_resort_key not in ordered_keys:
            self._selected_resort_key = ordered_keys[0] if ordered_keys else "Resort"

        selected_row = 0
        with QSignalBlocker(self.resort_list):
            self.resort_list.clear()
            for idx, key in enumerate(ordered_keys):
                raw_line = dialogues.get(key, "")
                item = QListWidgetItem(self._resort_row_text(key, raw_line))
                item.setData(Qt.ItemDataRole.UserRole, key)
                item.setToolTip(f"{_RESORT_LABEL_BY_KEY.get(key, key)} ({key})")
                self.resort_list.addItem(item)
                if key == self._selected_resort_key:
                    selected_row = idx
            if self.resort_list.count() > 0:
                self.resort_list.setCurrentRow(selected_row)
        self._load_selected_resort_editor(dialogues)

    def _load_selected_resort_editor(self, dialogues: Mapping[str, str]) -> None:
        key = self._selected_resort_key or "Resort"
        friendly = _RESORT_LABEL_BY_KEY.get(key, key)
        self.resort_selected_lbl.setText(f"{friendly} ({key})")
        self.resort_dialogue_composer.set_canonical_text(dialogues.get(key, ""))

    def _on_resort_occasion_selected(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if self._loading or current is None:
            return
        key = str(current.data(Qt.ItemDataRole.UserRole) or "").strip()
        if not key:
            return
        self._selected_resort_key = key
        self._load_selected_resort_editor(self._pack.special_days.resort_dialogues)

    def _make_location_combo(self, current: str) -> QComboBox:
        combo = _shrinkable_combo(QComboBox(), 4)
        combo.setEditable(True)
        for loc_id, name in self._extra_locations.items():
            combo.addItem(f"{name} · {loc_id}", loc_id)
        for loc in VANILLA_LOCATIONS:
            combo.addItem(f"{loc.name} · {loc.id}", loc.id)
        idx = combo.findData(current)
        if idx >= 0:
            combo.setCurrentIndex(idx)
        else:
            combo.setCurrentText(current)
        install_wheel_guard(combo)
        return combo

    def _make_facing_combo(self, current: str) -> QComboBox:
        combo = _shrinkable_combo(QComboBox(), 4)
        for f in FACINGS:
            combo.addItem(f.title(), f)
        combo.setCurrentIndex(max(0, combo.findData(current if current in FACINGS else "down")))
        install_wheel_guard(combo)
        return combo

    def _make_coord_spin(self, value: int) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(0, 4095)
        spin.setMinimumWidth(0)
        spin.setValue(max(0, min(4095, int(value))))
        install_wheel_guard(spin)
        return spin

    @staticmethod
    def _combo_location_id(combo: QComboBox) -> str:
        idx = combo.currentIndex()
        text = combo.currentText().strip()
        if idx >= 0 and combo.itemText(idx) == text and combo.itemData(idx):
            return str(combo.itemData(idx))
        if " · " in text:
            return text.rsplit(" · ", 1)[-1].strip()
        return text

    def _refresh_table_location_combos(self) -> None:
        if self._loading:
            return
        self._loading = True
        try:
            self._populate_extra_homes_table(self._pack.special_days.extra_homes)
            self._populate_replacements_table(self._pack.location_replacements)
        finally:
            self._loading = False

    def _populate_extra_homes_table(self, extra_homes: tuple[dict[str, Any], ...]) -> None:
        with QSignalBlocker(self.extra_homes_table):
            self.extra_homes_table.setRowCount(0)
            for home in extra_homes:
                r = self.extra_homes_table.rowCount()
                self.extra_homes_table.insertRow(r)
                loc = str(home.get("location") or home.get("Location") or "Town")
                tile = home.get("Tile") if isinstance(home.get("Tile"), dict) else {}
                tx = int(tile.get("X", home.get("x", 10)))
                ty = int(tile.get("Y", home.get("y", 10)))
                facing = str(home.get("facing") or home.get("Direction") or "down").lower()
                cond = str(home.get("condition") or home.get("Condition") or "")

                loc_cb = self._make_location_combo(loc)
                loc_cb.currentIndexChanged.connect(self._on_extra_homes_edited)
                loc_cb.editTextChanged.connect(self._on_extra_homes_edited)
                self.extra_homes_table.setCellWidget(r, 0, loc_cb)

                x_sp = self._make_coord_spin(tx)
                x_sp.valueChanged.connect(self._on_extra_homes_edited)
                self.extra_homes_table.setCellWidget(r, 1, x_sp)

                y_sp = self._make_coord_spin(ty)
                y_sp.valueChanged.connect(self._on_extra_homes_edited)
                self.extra_homes_table.setCellWidget(r, 2, y_sp)

                f_cb = self._make_facing_combo(facing)
                f_cb.currentIndexChanged.connect(self._on_extra_homes_edited)
                self.extra_homes_table.setCellWidget(r, 3, f_cb)

                self.extra_homes_table.setItem(r, 4, QTableWidgetItem(cond))

    def _populate_replacements_table(self, replacements: tuple[LocationReplacement, ...]) -> None:
        with QSignalBlocker(self.replacements_table):
            self.replacements_table.setRowCount(0)
            has_cc = False
            for rep in replacements:
                if rep.source_location.strip().casefold() == "communitycenter":
                    has_cc = True
                r = self.replacements_table.rowCount()
                self.replacements_table.insertRow(r)

                src_cb = self._make_location_combo(rep.source_location)
                src_cb.currentIndexChanged.connect(self._on_replacements_edited)
                src_cb.editTextChanged.connect(self._on_replacements_edited)
                self.replacements_table.setCellWidget(r, 0, src_cb)

                dst_cb = self._make_location_combo(rep.target_location)
                dst_cb.currentIndexChanged.connect(self._on_replacements_edited)
                dst_cb.editTextChanged.connect(self._on_replacements_edited)
                self.replacements_table.setCellWidget(r, 1, dst_cb)

                x_sp = self._make_coord_spin(rep.x)
                x_sp.valueChanged.connect(self._on_replacements_edited)
                self.replacements_table.setCellWidget(r, 2, x_sp)

                y_sp = self._make_coord_spin(rep.y)
                y_sp.valueChanged.connect(self._on_replacements_edited)
                self.replacements_table.setCellWidget(r, 3, y_sp)

                f_cb = self._make_facing_combo(rep.facing)
                f_cb.currentIndexChanged.connect(self._on_replacements_edited)
                self.replacements_table.setCellWidget(r, 4, f_cb)

            self.cc_dead_code_banner.setVisible(has_cc)

    # === Mutation Handlers ===

    def _commit_special_days(self, new_sd: SpecialDaysPlan) -> None:
        self._pack = replace(self._pack, special_days=new_sd)
        self._update_beach_badge()
        self.packChanged.emit(self._pack)

    def _on_island_mode_changed(self, _index: int) -> None:
        if self._loading:
            return
        mode = self.island_mode_combo.currentData()
        self.island_custom_edit.setVisible(mode == "__custom__")
        self._on_special_edited()

    def _on_home_facing_clicked(self, facing: str) -> None:
        if self._loading:
            return
        self._commit_special_days(replace(self._pack.special_days, home_facing=facing))  # type: ignore[arg-type]

    def _on_special_edited(self, *_args) -> None:
        if self._loading:
            return
        mode = self.island_mode_combo.currentData()
        cvi = (self.island_custom_edit.text().strip() or "auto") if mode == "__custom__" else str(mode or "auto")
        self._sync_green_rain_dots()
        new_sd = replace(
            self._pack.special_days,
            green_rain_dialogue_y1=self.gr_y1_composer.canonical_text(),
            green_rain_dialogue_y2=self.gr_y2_composer.canonical_text(),
            green_rain_finished_dialogue=self.gr_after_composer.canonical_text(),
            can_visit_island=cvi,
            patio_dialogue=self.patio_dialogue_composer.canonical_text(),
        )
        self._commit_special_days(new_sd)

    def _on_resort_dialogue_edited(self, canonical: str = "") -> None:
        if self._loading:
            return
        key = (self._selected_resort_key or "Resort").strip()
        if not key:
            return
        dlgs = dict(self._pack.special_days.resort_dialogues)
        if canonical.strip():
            dlgs[key] = canonical
        else:
            dlgs.pop(key, None)
        item = self.resort_list.currentItem()
        if item is not None and item.data(Qt.ItemDataRole.UserRole) == key:
            item.setText(self._resort_row_text(key, canonical))
        self._commit_special_days(replace(self._pack.special_days, resort_dialogues=dlgs))

    def _add_resort_dialogue(self) -> None:
        raw_data = self.resort_key_combo.currentData()
        idx = self.resort_key_combo.currentIndex()
        typed = self.resort_key_combo.currentText().strip()
        if idx >= 0 and self.resort_key_combo.itemText(idx) == typed and raw_data:
            key = str(raw_data).strip()
        else:
            key = typed.split(" (", 1)[0].strip() or "Resort"
        self._selected_resort_key = key
        dlgs = dict(self._pack.special_days.resort_dialogues)
        dlgs.setdefault(key, "")
        self._commit_special_days(replace(self._pack.special_days, resort_dialogues=dlgs))
        self._loading = True
        try:
            self._populate_resort_list(dlgs)
        finally:
            self._loading = False
        self.resort_dialogue_edit.setFocus()

    def _remove_resort_dialogue(self) -> None:
        key = (self._selected_resort_key or "").strip()
        if not key:
            return
        dlgs = dict(self._pack.special_days.resort_dialogues)
        dlgs.pop(key, None)
        self._commit_special_days(replace(self._pack.special_days, resort_dialogues=dlgs))
        self._loading = True
        try:
            self._populate_resort_list(dlgs)
        finally:
            self._loading = False

    def _add_extra_home(self) -> None:
        default_loc = next(iter(self._extra_locations.keys()), "Town")
        homes = list(self._pack.special_days.extra_homes)
        homes.append({"location": default_loc, "x": 10, "y": 10, "facing": "down", "condition": ""})
        self._commit_special_days(replace(self._pack.special_days, extra_homes=tuple(homes)))
        self._loading = True
        try:
            self._populate_extra_homes_table(self._pack.special_days.extra_homes)
        finally:
            self._loading = False

    def _remove_extra_home(self) -> None:
        row = self.extra_homes_table.currentRow()
        homes = list(self._pack.special_days.extra_homes)
        if 0 <= row < len(homes):
            homes.pop(row)
            self._commit_special_days(replace(self._pack.special_days, extra_homes=tuple(homes)))
            self._loading = True
            try:
                self._populate_extra_homes_table(self._pack.special_days.extra_homes)
            finally:
                self._loading = False

    def _on_extra_homes_edited(self, *_args) -> None:
        if self._loading:
            return
        homes: list[dict[str, Any]] = []
        for r in range(self.extra_homes_table.rowCount()):
            loc_w = self.extra_homes_table.cellWidget(r, 0)
            x_w = self.extra_homes_table.cellWidget(r, 1)
            y_w = self.extra_homes_table.cellWidget(r, 2)
            f_w = self.extra_homes_table.cellWidget(r, 3)
            c_it = self.extra_homes_table.item(r, 4)
            loc = self._combo_location_id(loc_w) if isinstance(loc_w, QComboBox) else "Town"
            tx = x_w.value() if isinstance(x_w, QSpinBox) else 10
            ty = y_w.value() if isinstance(y_w, QSpinBox) else 10
            facing = str(f_w.currentData() or "down") if isinstance(f_w, QComboBox) else "down"
            cond = c_it.text().strip() if c_it else ""
            entry: dict[str, Any] = {"location": loc or "Town", "x": tx, "y": ty, "facing": facing}
            if cond:
                entry["condition"] = cond
            homes.append(entry)
        self._commit_special_days(replace(self._pack.special_days, extra_homes=tuple(homes)))

    def _add_replacement(self) -> None:
        target = self.rep_target_picker.value() or "Town"
        reps = list(self._pack.location_replacements)
        reps.append(LocationReplacement(source_location="JojaMart", target_location=target, x=15, y=15, facing="down"))
        self._pack = replace(self._pack, location_replacements=tuple(reps))
        self._loading = True
        try:
            self._populate_replacements_table(self._pack.location_replacements)
        finally:
            self._loading = False
        self.packChanged.emit(self._pack)

    def _remove_replacement(self) -> None:
        row = self.replacements_table.currentRow()
        reps = list(self._pack.location_replacements)
        if 0 <= row < len(reps):
            reps.pop(row)
            self._pack = replace(self._pack, location_replacements=tuple(reps))
            self._loading = True
            try:
                self._populate_replacements_table(self._pack.location_replacements)
            finally:
                self._loading = False
            self.packChanged.emit(self._pack)

    def _on_replacements_edited(self, *_args) -> None:
        if self._loading:
            return
        reps: list[LocationReplacement] = []
        has_cc = False
        for r in range(self.replacements_table.rowCount()):
            src_w = self.replacements_table.cellWidget(r, 0)
            dst_w = self.replacements_table.cellWidget(r, 1)
            x_w = self.replacements_table.cellWidget(r, 2)
            y_w = self.replacements_table.cellWidget(r, 3)
            f_w = self.replacements_table.cellWidget(r, 4)
            src = self._combo_location_id(src_w) if isinstance(src_w, QComboBox) else "JojaMart"
            dst = self._combo_location_id(dst_w) if isinstance(dst_w, QComboBox) else "Town"
            tx = x_w.value() if isinstance(x_w, QSpinBox) else 15
            ty = y_w.value() if isinstance(y_w, QSpinBox) else 15
            facing = str(f_w.currentData() or "down") if isinstance(f_w, QComboBox) else "down"
            if src.strip().casefold() == "communitycenter":
                has_cc = True
            if src.strip() and dst.strip():
                reps.append(LocationReplacement(
                    source_location=src.strip(),
                    target_location=dst.strip(),
                    x=tx,
                    y=ty,
                    facing=facing,  # type: ignore[arg-type]
                ))
        self.cc_dead_code_banner.setVisible(has_cc)
        self._pack = replace(self._pack, location_replacements=tuple(reps))
        self.packChanged.emit(self._pack)
