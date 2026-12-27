"""When & Triggers Popover exposing all 23 canonical Stardew 1.6.15 preconditions.

Starts with a warm, readable top sentence ("At [4 Hearts] when entering [The Beach]
between [5:00 PM] and [10:00 PM] on [Rainy] days, when [Any relationship]"),
followed by an Event ID slug preview, a collapsible "More Conditions & Stardew 1.6
Queries" drawer covering every single canonical precondition (5:00 AM–2:00 AM time
bounds 500..2600, multi-weather, seasons, weekdays, conversation topic cooldowns A,
extra NPC friendships, min friendship points, not-spouse NPCs, house upgrade,
min/max year, min money, spouse bed, festival buffer, required/visible NPCs,
mail/item/slots, entry tiles, chance, repeat, custom GSQ), and a live Trigger
Sanity Check banner (schedule conflicts, winter+rain, passive festival hints).
"""
from __future__ import annotations

import re
from typing import Any, cast

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.locations import VANILLA_LOCATIONS, location_name
from meetcute_core.story import (
    EventTrigger,
    MAX_EVENT_TIME,
    RelationshipGate,
    SeasonChoice,
    WEATHER_CHOICES,
    WEEKDAY_CHOICES,
    WeatherChoice,
    WeekdayChoice,
)
from ..schedule_time import install_wheel_guard
from ..widgets import button, label
from .icons import event_icon_pixmap

_WEATHER_LABELS = {
    "any": "Any weather",
    "sunny": "Sunny",
    "rainy": "Rainy",
    "storm": "Stormy",
    "snow": "Snowy",
    "wind": "Windy",
    "green_rain": "Green Rain",
}

_RELATIONSHIP_LABELS = (
    ("any", "Any relationship"),
    ("unmarried", "Not married to them"),
    ("dating", "Dating"),
    ("married", "Married"),
    ("roommate", "Roommate"),
    ("not_roommate", "Not roommate"),
)

_SEASON_LABELS = (
    ("spring", "Spring"),
    ("summer", "Summer"),
    ("fall", "Fall"),
    ("winter", "Winter"),
)

_PASSIVE_FESTIVAL_HINTS = {
    "Beach": ("SquidFest", "SquidFest takes over the Beach in Winter (12–13)."),
    "Forest": ("TroutDerby", "Trout Derby takes over Cindersap Forest in Summer (20–21)."),
    "Desert": ("DesertFestival", "Desert Festival takes over Calico Desert in Spring (15–17)."),
}


def _compact_combo(combo: QComboBox, min_chars: int = 6, *, min_width: int = 0) -> QComboBox:
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(min_chars)
    combo.setMinimumWidth(min_width)
    combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    return combo


def format_event_clock(time_int: int) -> str:
    """Format Stardew integer time (500..2600) into warm, human 12-hour clock text."""
    hours, minutes = divmod(int(time_int), 100)
    if hours == 24 and minutes == 0:
        return "Midnight"
    day_h = hours % 24
    ampm = "AM" if day_h < 12 else "PM"
    h12 = day_h % 12 or 12
    return f"{h12}:{minutes:02d} {ampm}"


def format_event_clock_short(time_int: int) -> str:
    """Compact human clock text for headers: '6 AM', '6:30 AM', 'Midnight', '2 AM'."""
    full = format_event_clock(time_int)
    if full == "Midnight":
        return full
    return full.replace(":00 ", " ")


def _build_time_combo(accessible: str) -> QComboBox:
    combo = _compact_combo(QComboBox(), 6, min_width=94)
    combo.setAccessibleName(accessible)
    combo.setMaxVisibleItems(14)
    for total_min in range(5 * 60, 26 * 60 + 1, 10):
        h, m = divmod(total_min, 60)
        val = h * 100 + m
        combo.addItem(format_event_clock(val), val)
    install_wheel_guard(combo)
    return combo


def _parse_csv_tokens(text: str) -> tuple[str, ...]:
    return tuple(tok.strip() for tok in text.replace("\n", ",").split(",") if tok.strip())


def _parse_lines(text: str) -> tuple[str, ...]:
    return tuple(ln.strip() for ln in text.splitlines() if ln.strip())


def _parse_extra_friendships(text: str) -> tuple[tuple[str, int], ...]:
    pairs: list[tuple[str, int]] = []
    for raw in _parse_lines(text):
        parts = re.split(r"[:,\s]+", raw.strip())
        if len(parts) >= 2:
            try:
                pairs.append((parts[0], int(parts[1])))
            except ValueError:
                continue
    return tuple(pairs)


def _format_extra_friendships(pairs: tuple[tuple[str, int], ...]) -> str:
    return "\n".join(f"{npc}: {pts}" for npc, pts in pairs)


def _parse_entry_tiles(text: str) -> tuple[tuple[int, int], ...]:
    tiles: list[tuple[int, int]] = []
    for chunk in re.split(r"[;\n]+", text):
        nums = re.findall(r"-?\d+", chunk)
        if len(nums) >= 2:
            tiles.append((int(nums[0]), int(nums[1])))
    return tuple(tiles)


def _format_entry_tiles(tiles: tuple[tuple[int, int], ...]) -> str:
    return "; ".join(f"{x}, {y}" for x, y in tiles)


def _parse_schedule_time(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        digits = value.replace(":", "").strip()
        if digits.isdigit():
            return int(digits)
    return None


class TriggerPopover(QFrame):
    """Readable When & Triggers editor with all 23 canonical preconditions & live Sanity Check."""

    triggerChanged = Signal(object, str, str)
    closeRequested = Signal()

    def __init__(self, parent=None, *, embedded: bool = False, hide_entry_location: bool = False):
        super().__init__(parent)
        self._embedded = bool(embedded)
        self._hide_entry_location = bool(hide_entry_location)
        self._is_cutscene_map = False
        self._synced_location_id = ""
        self._synced_place_name = ""
        self.setObjectName("embeddedTriggerEditor" if self._embedded else "card")
        self.setAccessibleName("When does this heart event play")
        self._character: dict[str, Any] = {}
        self._world: dict[str, Any] = {}
        self._project_events: list[dict[str, Any]] = []
        self._loading = False
        self._warnings: list[str] = []
        self._build_ui()

    def _build_ui(self) -> None:
        if self._embedded:
            self.setStyleSheet(
                "QFrame#embeddedTriggerEditor { border-image: none; border: none; background: transparent; }"
            )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0) if self._embedded else outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(8 if self._embedded else 10)

        header = QHBoxLayout()
        header.setSpacing(8)
        self.heading_icon = label("", None)
        self.heading_icon.setFixedSize(16, 16)
        self.heading_icon.setPixmap(event_icon_pixmap("calendar", 16))
        header.addWidget(self.heading_icon)
        self.heading_label = label("When does this event play?", "sectionTitle")
        header.addWidget(self.heading_label, 1)
        self.close_btn = button("Done", self.closeRequested.emit)
        self.close_btn.setAccessibleName("Close triggers panel")
        header.addWidget(self.close_btn)
        if self._embedded:
            self.heading_icon.setParent(self)
            self.heading_label.setParent(self)
            self.close_btn.setParent(self)
            self.heading_icon.setVisible(False)
            self.heading_label.setVisible(False)
            self.close_btn.setVisible(False)
        else:
            outer.addLayout(header)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        if self._embedded:
            body.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0 if self._embedded else 4, 0)
        layout.setSpacing(8 if self._embedded else 10)

        sent_card = QFrame()
        sent_card.setObjectName("panel")
        sl = QVBoxLayout(sent_card)
        sl.setContentsMargins(10, 8 if self._embedded else 10, 10, 8 if self._embedded else 10)
        sl.setSpacing(6 if self._embedded else 8)

        self.min_hearts_combo = _compact_combo(QComboBox(), 6, min_width=96)
        self.min_hearts_combo.setAccessibleName("Minimum hearts")
        self.min_hearts_combo.addItem("Any hearts", None)
        for h in range(0, 15):
            self.min_hearts_combo.addItem(f"{h} Hearts", h)
        self.min_hearts_combo.setCurrentIndex(3)
        install_wheel_guard(self.min_hearts_combo)
        self.min_hearts_combo.currentIndexChanged.connect(self._on_changed)

        self.location_combo = _compact_combo(QComboBox(), 10, min_width=130)
        self.location_combo.setEditable(True)
        self.location_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.location_combo.setAccessibleName("Entry location")
        install_wheel_guard(self.location_combo)
        self._populate_locations()
        self.location_combo.currentIndexChanged.connect(self._on_changed)
        self.location_combo.editTextChanged.connect(self._on_changed)

        self.time_start_combo = _build_time_combo("Earliest trigger time (5:00 AM to 2:00 AM)")
        self.time_start_combo.setCurrentIndex(self.time_start_combo.findData(600))
        self.time_start_combo.currentIndexChanged.connect(self._on_changed)

        self.time_end_combo = _build_time_combo("Latest trigger time (5:00 AM to 2:00 AM)")
        self.time_end_combo.setCurrentIndex(self.time_end_combo.findData(2400))
        self.time_end_combo.currentIndexChanged.connect(self._on_changed)

        self.primary_weather_combo = _compact_combo(QComboBox(), 7, min_width=108)
        self.primary_weather_combo.setAccessibleName("Primary weather")
        for key in WEATHER_CHOICES:
            self.primary_weather_combo.addItem(_WEATHER_LABELS[key], key)
        install_wheel_guard(self.primary_weather_combo)
        self.primary_weather_combo.currentIndexChanged.connect(self._on_primary_weather_changed)

        self.relationship_combo = _compact_combo(QComboBox(), 9, min_width=142)
        self.relationship_combo.setAccessibleName("Relationship status required")
        for key, caption in _RELATIONSHIP_LABELS:
            self.relationship_combo.addItem(caption, key)
        install_wheel_guard(self.relationship_combo)
        self.relationship_combo.currentIndexChanged.connect(self._on_changed)

        self.when_entering_label = label("when entering", "fieldLabel")
        self.synced_location_label = label("", "hint", True)
        self.synced_location_label.setVisible(False)
        self.entry_location_row_widget = QWidget()
        el_lay = QVBoxLayout(self.entry_location_row_widget)
        el_lay.setContentsMargins(0, 2, 0, 0)
        el_lay.setSpacing(3)
        self.entry_location_hint = label(
            "Pick the Valley place players walk into to start this private set.",
            "hint",
            True,
        )
        self.entry_location_hint.setVisible(False)

        if self._hide_entry_location:
            row1 = QHBoxLayout()
            row1.setSpacing(5)
            row1.addWidget(label("At", "fieldLabel"))
            row1.addWidget(self.min_hearts_combo, 1)
            row1.addWidget(label("between", "fieldLabel"))
            row1.addWidget(self.time_start_combo, 1)
            row1.addWidget(label("and", "fieldLabel"))
            row1.addWidget(self.time_end_combo, 1)
            sl.addLayout(row1)

            row2 = QHBoxLayout()
            row2.setSpacing(5)
            row2.addWidget(label("on", "fieldLabel"))
            row2.addWidget(self.primary_weather_combo, 2)
            row2.addWidget(label("days, when", "fieldLabel"))
            row2.addWidget(self.relationship_combo, 3)
            sl.addLayout(row2)

            el_inline = QHBoxLayout()
            el_inline.setContentsMargins(0, 0, 0, 0)
            el_inline.setSpacing(6)
            el_inline.addWidget(self.when_entering_label)
            el_inline.addWidget(self.location_combo, 1)
            el_lay.addLayout(el_inline)
            el_lay.addWidget(self.entry_location_hint)
            self.entry_location_row_widget.setVisible(False)
            sl.addWidget(self.entry_location_row_widget)
            sl.addWidget(self.synced_location_label)
        else:
            row1 = QHBoxLayout()
            row1.setSpacing(6)
            row1.addWidget(label("At", "fieldLabel"))
            row1.addWidget(self.min_hearts_combo)
            row1.addWidget(self.when_entering_label)
            row1.addWidget(self.location_combo, 1)
            sl.addLayout(row1)

            row2 = QHBoxLayout()
            row2.setSpacing(6)
            row2.addWidget(label("between", "fieldLabel"))
            row2.addWidget(self.time_start_combo, 1)
            row2.addWidget(label("and", "fieldLabel"))
            row2.addWidget(self.time_end_combo, 1)
            sl.addLayout(row2)

            row3 = QHBoxLayout()
            row3.setSpacing(6)
            row3.addWidget(label("on", "fieldLabel"))
            row3.addWidget(self.primary_weather_combo)
            row3.addWidget(label("days, when", "fieldLabel"))
            row3.addWidget(self.relationship_combo, 1)
            sl.addLayout(row3)

        layout.addWidget(sent_card)

        self.more_toggle_btn = QToolButton()
        self.more_toggle_btn.setText("▸ More conditions…")
        self.more_toggle_btn.setCheckable(True)
        self.more_toggle_btn.setChecked(False)
        self.more_toggle_btn.setObjectName("painterToggle")
        self.more_toggle_btn.setAccessibleName("Toggle more event conditions")
        self.more_toggle_btn.toggled.connect(self._on_more_toggled)
        layout.addWidget(self.more_toggle_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self.more_panel = QFrame()
        self.more_panel.setObjectName("panel")
        self.more_panel.setVisible(False)
        mf = QFormLayout(self.more_panel)
        mf.setContentsMargins(10, 9, 10, 9)
        mf.setSpacing(7)
        mf.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        mf.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        # Optional override when Step 1 unifies Starting Place & Entry Location
        self.different_entry_check = QCheckBox("Also enter from a different valley location?")
        self.different_entry_check.setAccessibleName("Trigger when entering a different valley location than the starting scene")
        self.different_entry_check.toggled.connect(self._on_different_entry_toggled)
        if self._hide_entry_location:
            mf.addRow(label("Entry location", "fieldLabel"), self.different_entry_check)

        # Event ID slug tucked cleanly inside collapsed More conditions (zero syntax clutter on Step 1!)
        slug_row = QHBoxLayout()
        slug_row.setSpacing(6)
        slug_row.addWidget(label("{{ModId}}_", "hint"))
        self.slug_edit = QLineEdit()
        self.slug_edit.setPlaceholderText("auto_generated_from_title")
        self.slug_edit.setAccessibleName("Event ID slug")
        self.slug_edit.setToolTip("Optional letters, digits, or underscores for a custom Stardew 1.6 event ID.")
        self.slug_edit.textChanged.connect(self._on_changed)
        slug_row.addWidget(self.slug_edit, 1)
        mf.addRow(label("Event ID slug", "fieldLabel"), slug_row)

        season_grid = QGridLayout()
        season_grid.setContentsMargins(0, 0, 0, 0)
        season_grid.setHorizontalSpacing(10)
        season_grid.setVerticalSpacing(4)
        self.season_checks: dict[str, QCheckBox] = {}
        for idx, (key, caption) in enumerate(_SEASON_LABELS):
            cb = QCheckBox(caption)
            cb.setAccessibleName(f"Allow season {caption}")
            cb.toggled.connect(self._on_changed)
            self.season_checks[key] = cb
            season_grid.addWidget(cb, idx // 4, idx % 4)
        mf.addRow(label("Seasons", "fieldLabel"), season_grid)

        wd_grid = QGridLayout()
        wd_grid.setContentsMargins(0, 0, 0, 0)
        wd_grid.setHorizontalSpacing(10)
        wd_grid.setVerticalSpacing(4)
        self.weekday_checks: dict[str, QCheckBox] = {}
        for idx, day in enumerate(WEEKDAY_CHOICES):
            cb = QCheckBox(day)
            cb.setAccessibleName(f"Allow weekday {day}")
            cb.toggled.connect(self._on_changed)
            self.weekday_checks[day] = cb
            wd_grid.addWidget(cb, idx // 4, idx % 4)
        mf.addRow(label("Weekdays", "fieldLabel"), wd_grid)

        weather_grid = QGridLayout()
        weather_grid.setContentsMargins(0, 0, 0, 0)
        weather_grid.setHorizontalSpacing(10)
        weather_grid.setVerticalSpacing(4)
        self.weather_checks: dict[str, QCheckBox] = {}
        w_keys = [k for k in WEATHER_CHOICES if k != "any"]
        for idx, key in enumerate(w_keys):
            cb = QCheckBox(_WEATHER_LABELS[key])
            cb.setAccessibleName(f"Allow weather {_WEATHER_LABELS[key]}")
            cb.toggled.connect(self._on_weather_check_toggled)
            self.weather_checks[key] = cb
            weather_grid.addWidget(cb, idx // 3, idx % 3)
        mf.addRow(label("Weathers", "fieldLabel"), weather_grid)

        hf_row = QHBoxLayout()
        hf_row.setSpacing(6)
        self.max_hearts_combo = _compact_combo(QComboBox(), 7)
        self.max_hearts_combo.setAccessibleName("Maximum hearts cap")
        self.max_hearts_combo.addItem("No max", None)
        for h in range(0, 15):
            unit = "heart" if h == 1 else "hearts"
            self.max_hearts_combo.addItem(f"Up to {h} {unit}", h)
        install_wheel_guard(self.max_hearts_combo)
        self.max_hearts_combo.currentIndexChanged.connect(self._on_changed)
        hf_row.addWidget(self.max_hearts_combo)

        self.use_exact_pts_check = QCheckBox("Exact pts:")
        self.use_exact_pts_check.toggled.connect(self._on_exact_pts_toggled)
        hf_row.addWidget(self.use_exact_pts_check)
        self.min_pts_spin = QSpinBox()
        self.min_pts_spin.setRange(0, 3500)
        self.min_pts_spin.setSingleStep(50)
        self.min_pts_spin.setValue(500)
        self.min_pts_spin.setEnabled(False)
        self.min_pts_spin.setAccessibleName("Exact minimum friendship points")
        install_wheel_guard(self.min_pts_spin)
        self.min_pts_spin.valueChanged.connect(self._on_changed)
        hf_row.addWidget(self.min_pts_spin)
        hf_row.addStretch()
        mf.addRow(label("Hearts & Points", "fieldLabel"), hf_row)

        self.extra_friendships_edit = QPlainTextEdit()
        self.extra_friendships_edit.setFixedHeight(52)
        self.extra_friendships_edit.setPlaceholderText("One per line: Clint: 500")
        self.extra_friendships_edit.setAccessibleName("Extra villager friendship requirements")
        self.extra_friendships_edit.textChanged.connect(self._on_changed)
        mf.addRow(label("Extra NPCs", "fieldLabel"), self.extra_friendships_edit)

        spouse_col = QVBoxLayout()
        spouse_col.setSpacing(4)
        self.not_spouse_edit = QLineEdit()
        self.not_spouse_edit.setPlaceholderText("Comma-separated NPCs (e.g. Shane, Harvey)")
        self.not_spouse_edit.setAccessibleName("Villagers player must not be married to")
        self.not_spouse_edit.textChanged.connect(self._on_changed)
        spouse_col.addWidget(self.not_spouse_edit)
        self.spouse_bed_check = QCheckBox("Morning in spouse bed")
        self.spouse_bed_check.setToolTip("Require the player to wake up in bed with their spouse.")
        self.spouse_bed_check.toggled.connect(self._on_changed)
        spouse_col.addWidget(self.spouse_bed_check)
        mf.addRow(label("Not Married To", "fieldLabel"), spouse_col)

        prog_grid = QGridLayout()
        prog_grid.setContentsMargins(0, 0, 0, 0)
        prog_grid.setHorizontalSpacing(6)
        prog_grid.setVerticalSpacing(6)
        self.house_combo = _compact_combo(QComboBox(), 10)
        self.house_combo.setAccessibleName("Minimum farmhouse upgrade level")
        self.house_combo.addItem("Any house", 0)
        self.house_combo.addItem("Upgrade 1 (Kitchen)", 1)
        self.house_combo.addItem("Upgrade 2 (Nursery)", 2)
        self.house_combo.addItem("Upgrade 3 (Cellar)", 3)
        install_wheel_guard(self.house_combo)
        self.house_combo.currentIndexChanged.connect(self._on_changed)
        prog_grid.addWidget(self.house_combo, 0, 0)

        self.min_money_spin = QSpinBox()
        self.min_money_spin.setRange(0, 99_999_999)
        self.min_money_spin.setSingleStep(500)
        self.min_money_spin.setPrefix("Min ")
        self.min_money_spin.setSuffix(" g")
        self.min_money_spin.setAccessibleName("Minimum player gold")
        install_wheel_guard(self.min_money_spin)
        self.min_money_spin.valueChanged.connect(self._on_changed)
        prog_grid.addWidget(self.min_money_spin, 0, 1)

        self.min_year_spin = QSpinBox()
        self.min_year_spin.setRange(0, 99)
        self.min_year_spin.setSpecialValueText("Any min yr")
        self.min_year_spin.setPrefix("Min Yr ")
        self.min_year_spin.setAccessibleName("Minimum game year")
        install_wheel_guard(self.min_year_spin)
        self.min_year_spin.valueChanged.connect(self._on_changed)
        prog_grid.addWidget(self.min_year_spin, 1, 0)

        self.max_year_spin = QSpinBox()
        self.max_year_spin.setRange(0, 99)
        self.max_year_spin.setSpecialValueText("Any max yr")
        self.max_year_spin.setPrefix("Max Yr ")
        self.max_year_spin.setAccessibleName("Maximum game year")
        install_wheel_guard(self.max_year_spin)
        self.max_year_spin.valueChanged.connect(self._on_changed)
        prog_grid.addWidget(self.max_year_spin, 1, 1)
        mf.addRow(label("House / Year / Gold", "fieldLabel"), prog_grid)

        fest_col = QVBoxLayout()
        fest_col.setSpacing(6)
        fest_top = QHBoxLayout()
        fest_top.setSpacing(8)
        self.exclude_fest_check = QCheckBox("Skip active festivals")
        self.exclude_fest_check.setChecked(True)
        self.exclude_fest_check.toggled.connect(self._on_changed)
        fest_top.addWidget(self.exclude_fest_check)

        self.fest_buffer_spin = QSpinBox()
        self.fest_buffer_spin.setRange(0, 28)
        self.fest_buffer_spin.setSpecialValueText("No buffer")
        self.fest_buffer_spin.setSuffix("d before fest")
        self.fest_buffer_spin.setAccessibleName("Days with no upcoming festival required")
        install_wheel_guard(self.fest_buffer_spin)
        self.fest_buffer_spin.valueChanged.connect(self._on_changed)
        fest_top.addWidget(self.fest_buffer_spin)
        fest_top.addStretch()
        fest_col.addLayout(fest_top)

        self.passive_fest_edit = QLineEdit()
        self.passive_fest_edit.setPlaceholderText("Skip passive (SquidFest, TroutDerby)")
        self.passive_fest_edit.setAccessibleName("Passive festivals to exclude")
        self.passive_fest_edit.textChanged.connect(self._on_changed)
        fest_col.addWidget(self.passive_fest_edit)
        mf.addRow(label("Festivals", "fieldLabel"), fest_col)

        npc_pres_box = QVBoxLayout()
        npc_pres_box.setSpacing(6)
        self.require_npc_present_check = QCheckBox("Require character physically here right now")
        self.require_npc_present_check.setToolTip("Leave OFF for staged cutscenes so their schedule doesn't block the event.")
        self.require_npc_present_check.toggled.connect(self._on_changed)
        npc_pres_box.addWidget(self.require_npc_present_check)

        self.required_npcs_present_edit = QLineEdit()
        self.required_npcs_present_edit.setPlaceholderText("Other NPCs physically here (e.g. Emily)")
        self.required_npcs_present_edit.setAccessibleName("Additional NPCs required at this location")
        self.required_npcs_present_edit.textChanged.connect(self._on_changed)
        npc_pres_box.addWidget(self.required_npcs_present_edit)

        self.required_npcs_visible_edit = QLineEdit()
        self.required_npcs_visible_edit.setPlaceholderText("NPCs active anywhere in valley (e.g. Abigail)")
        self.required_npcs_visible_edit.setAccessibleName("NPCs required to be active in the valley")
        self.required_npcs_visible_edit.textChanged.connect(self._on_changed)
        npc_pres_box.addWidget(self.required_npcs_visible_edit)
        mf.addRow(label("NPC Presence", "fieldLabel"), npc_pres_box)

        ev_row = QHBoxLayout()
        ev_row.setSpacing(6)
        self.prereq_events_edit = QLineEdit()
        self.prereq_events_edit.setMinimumWidth(60)
        self.prereq_events_edit.setPlaceholderText("Required seen event IDs")
        self.prereq_events_edit.setAccessibleName("Prerequisite seen event IDs")
        self.prereq_events_edit.textChanged.connect(self._on_changed)
        ev_row.addWidget(self.prereq_events_edit, 1)

        self.excluded_events_edit = QLineEdit()
        self.excluded_events_edit.setMinimumWidth(60)
        self.excluded_events_edit.setPlaceholderText("Must NOT have seen IDs")
        self.excluded_events_edit.setAccessibleName("Excluded seen event IDs")
        self.excluded_events_edit.textChanged.connect(self._on_changed)
        ev_row.addWidget(self.excluded_events_edit, 1)
        mf.addRow(label("Event Chain", "fieldLabel"), ev_row)

        topic_row = QHBoxLayout()
        topic_row.setSpacing(6)
        self.excluded_topics_edit = QLineEdit()
        self.excluded_topics_edit.setMinimumWidth(60)
        self.excluded_topics_edit.setPlaceholderText("Cooldown topics (e.g. part1_cooldown)")
        self.excluded_topics_edit.setToolTip("Event waits until these conversation topics expire (classic multi-part chain cooldown).")
        self.excluded_topics_edit.setAccessibleName("Excluded conversation topics for cooldown")
        self.excluded_topics_edit.textChanged.connect(self._on_changed)
        topic_row.addWidget(self.excluded_topics_edit, 1)

        self.required_topics_edit = QLineEdit()
        self.required_topics_edit.setMinimumWidth(60)
        self.required_topics_edit.setPlaceholderText("Require active topics")
        self.required_topics_edit.setAccessibleName("Required active conversation topics")
        self.required_topics_edit.textChanged.connect(self._on_changed)
        topic_row.addWidget(self.required_topics_edit, 1)
        mf.addRow(label("Topic Cooldowns", "fieldLabel"), topic_row)

        mail_row = QHBoxLayout()
        mail_row.setSpacing(6)
        self.req_mail_edit = QLineEdit()
        self.req_mail_edit.setMinimumWidth(60)
        self.req_mail_edit.setPlaceholderText("Required mail / flags")
        self.req_mail_edit.setAccessibleName("Required mail or story flags")
        self.req_mail_edit.textChanged.connect(self._on_changed)
        mail_row.addWidget(self.req_mail_edit, 1)

        self.excl_mail_edit = QLineEdit()
        self.excl_mail_edit.setMinimumWidth(60)
        self.excl_mail_edit.setPlaceholderText("Forbidden mail / flags")
        self.excl_mail_edit.setAccessibleName("Forbidden mail or story flags")
        self.excl_mail_edit.textChanged.connect(self._on_changed)
        mail_row.addWidget(self.excl_mail_edit, 1)
        mf.addRow(label("Mail & Flags", "fieldLabel"), mail_row)

        item_col = QVBoxLayout()
        item_col.setSpacing(6)
        self.req_item_edit = QLineEdit()
        self.req_item_edit.setPlaceholderText("Required carried item ID (e.g. (O)346)")
        self.req_item_edit.setAccessibleName("Required carried item ID")
        self.req_item_edit.textChanged.connect(self._on_changed)
        item_col.addWidget(self.req_item_edit)

        bag_row = QHBoxLayout()
        bag_row.setSpacing(6)
        self.free_slots_spin = QSpinBox()
        self.free_slots_spin.setRange(0, 36)
        self.free_slots_spin.setPrefix("Free bag slots: ")
        self.free_slots_spin.setAccessibleName("Minimum free inventory slots")
        install_wheel_guard(self.free_slots_spin)
        self.free_slots_spin.valueChanged.connect(self._on_changed)
        bag_row.addWidget(self.free_slots_spin, 1)

        self.repeat_combo = _compact_combo(QComboBox(), 10)
        self.repeat_combo.setAccessibleName("Event repeat mode")
        self.repeat_combo.addItem("Once per save", "once")
        self.repeat_combo.addItem("Repeatable daily", "daily")
        install_wheel_guard(self.repeat_combo)
        self.repeat_combo.currentIndexChanged.connect(self._on_changed)
        bag_row.addWidget(self.repeat_combo, 1)
        item_col.addLayout(bag_row)
        mf.addRow(label("Item / Bag / Repeat", "fieldLabel"), item_col)

        misc_col = QVBoxLayout()
        misc_col.setSpacing(6)
        self.entry_tiles_edit = QLineEdit()
        self.entry_tiles_edit.setPlaceholderText("Specific player tiles: 10,12; 11,12")
        self.entry_tiles_edit.setAccessibleName("Specific entry tiles")
        self.entry_tiles_edit.textChanged.connect(self._on_changed)
        misc_col.addWidget(self.entry_tiles_edit)

        chance_row = QHBoxLayout()
        chance_row.setSpacing(6)
        self.use_chance_check = QCheckBox("Chance:")
        self.use_chance_check.toggled.connect(self._on_chance_toggled)
        chance_row.addWidget(self.use_chance_check)
        self.chance_spin = QDoubleSpinBox()
        self.chance_spin.setRange(0.01, 1.0)
        self.chance_spin.setSingleStep(0.05)
        self.chance_spin.setValue(0.5)
        self.chance_spin.setEnabled(False)
        self.chance_spin.setAccessibleName("Random trigger chance between 0.01 and 1.0")
        install_wheel_guard(self.chance_spin)
        self.chance_spin.valueChanged.connect(self._on_changed)
        chance_row.addWidget(self.chance_spin)
        chance_row.addStretch()
        misc_col.addLayout(chance_row)
        mf.addRow(label("Entry / Chance", "fieldLabel"), misc_col)

        self.custom_gsq_edit = QPlainTextEdit()
        self.custom_gsq_edit.setFixedHeight(54)
        self.custom_gsq_edit.setPlaceholderText("Custom Stardew 1.6 Game State Queries (one per line, without leading G)")
        self.custom_gsq_edit.setAccessibleName("Custom Stardew 1.6 Game State Queries")
        self.custom_gsq_edit.textChanged.connect(self._on_changed)
        mf.addRow(label("1.6 Queries", "fieldLabel"), self.custom_gsq_edit)

        self.raw_preconditions_edit = QPlainTextEdit()
        self.raw_preconditions_edit.setFixedHeight(44)
        self.raw_preconditions_edit.setPlaceholderText("Extra raw preconditions (one per line)")
        self.raw_preconditions_edit.setAccessibleName("Extra raw preconditions")
        self.raw_preconditions_edit.textChanged.connect(self._on_changed)
        mf.addRow(label("Raw Conds", "fieldLabel"), self.raw_preconditions_edit)

        layout.addWidget(self.more_panel)
        if self._embedded:
            self.scroll.setVisible(False)
            outer.addWidget(body)
        else:
            layout.addStretch()
            self.scroll.setWidget(body)
            outer.addWidget(self.scroll, 1)

        self.sanity_frame = QFrame()
        self.sanity_frame.setObjectName("panel")
        sf_lay = QHBoxLayout(self.sanity_frame)
        sf_lay.setContentsMargins(9, 6 if self._embedded else 8, 9, 6 if self._embedded else 8)
        sf_lay.setSpacing(7)
        self.sanity_icon = label("", None)
        self.sanity_icon.setFixedSize(14, 14)
        self.sanity_icon.setPixmap(event_icon_pixmap("check", 14))
        sf_lay.addWidget(self.sanity_icon, 0, Qt.AlignmentFlag.AlignTop)
        self.sanity_label = label("Trigger check: reachable with no conflicts.", "hint", True)
        self.sanity_label.setMinimumWidth(0)
        self.sanity_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        sf_lay.addWidget(self.sanity_label, 1)
        self.passive_hint_btn = button("Skip Passive Festival", self._apply_passive_festival_hint)
        self.passive_hint_btn.setStyleSheet(
            "QPushButton { padding: 3px 9px; min-height: 24px; min-width: 0px; font-size: 11px; }"
        )
        self.passive_hint_btn.setVisible(False)
        sf_lay.addWidget(self.passive_hint_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addWidget(self.sanity_frame)

        self._refresh_sanity_check()

    def _populate_locations(self) -> None:
        self.location_combo.clear()
        for loc in VANILLA_LOCATIONS:
            self.location_combo.addItem(loc.name, loc.id)
            self.location_combo.setItemData(
                self.location_combo.count() - 1,
                f"{loc.name} ({loc.id})",
                Qt.ItemDataRole.ToolTipRole,
            )
        for loc in self._world.get("locations", []):
            if isinstance(loc, dict) and not loc.get("spouse_room") and loc.get("internal_name"):
                iname = str(loc["internal_name"])
                title = str(loc.get("name") or iname)
                self.location_combo.addItem(title, iname)
                self.location_combo.setItemData(
                    self.location_combo.count() - 1,
                    f"{title} ({iname})",
                    Qt.ItemDataRole.ToolTipRole,
                )

    def set_synced_location(
        self,
        location_id: str,
        *,
        place_name: str = "",
        is_cutscene_map: bool = False,
    ) -> None:
        """Keep unified Step 1 Starting Place & Trigger Entry Location cleanly in sync."""
        self._synced_location_id = location_id or ""
        self._synced_place_name = place_name or location_name(location_id) or location_id or "Pelican Town"
        self._is_cutscene_map = bool(is_cutscene_map)
        self._refresh_entry_location_visibility()

    def _refresh_entry_location_visibility(self) -> None:
        if not self._hide_entry_location:
            return
        show_picker = self._is_cutscene_map or self.different_entry_check.isChecked()
        self.entry_location_row_widget.setVisible(show_picker)
        self.entry_location_hint.setVisible(self._is_cutscene_map)
        self.synced_location_label.setVisible(not show_picker)
        if not show_picker:
            friendly = self._synced_place_name or location_name(self.trigger_location()) or self.trigger_location()
            self.synced_location_label.setText(f"Plays when entering {friendly}")

    def _on_different_entry_toggled(self, checked: bool) -> None:
        if self._loading:
            return
        if not checked and not self._is_cutscene_map and self._synced_location_id:
            self._loading = True
            try:
                loc_idx = self.location_combo.findData(self._synced_location_id)
                if loc_idx >= 0:
                    self.location_combo.setCurrentIndex(loc_idx)
                else:
                    self.location_combo.setCurrentText(self._synced_location_id)
            finally:
                self._loading = False
        self._refresh_entry_location_visibility()
        self._on_changed()

    def load_trigger(
        self,
        trigger: EventTrigger,
        *,
        location: str = "Town",
        slug: str = "",
        character: dict[str, Any] | None = None,
        world: dict[str, Any] | None = None,
        project_events: list[dict[str, Any]] | None = None,
        starting_location: str | None = None,
        starting_place_name: str = "",
        is_cutscene_map: bool = False,
    ) -> None:
        self._loading = True
        try:
            if character is not None:
                self._character = character
            if world is not None:
                self._world = world
                self._populate_locations()
            if project_events is not None:
                self._project_events = list(project_events)

            self.slug_edit.setText(slug)
            loc_idx = self.location_combo.findData(location)
            if loc_idx >= 0:
                self.location_combo.setCurrentIndex(loc_idx)
            else:
                self.location_combo.setCurrentText(location)

            self._is_cutscene_map = bool(is_cutscene_map)
            self._synced_location_id = starting_location if starting_location is not None else location
            self._synced_place_name = (
                starting_place_name
                or location_name(self._synced_location_id)
                or self._synced_location_id
                or "Pelican Town"
            )
            if self._hide_entry_location:
                is_split = (
                    not self._is_cutscene_map
                    and bool(starting_location)
                    and bool(location)
                    and starting_location.casefold() != location.casefold()
                )
                self.different_entry_check.setChecked(is_split)
                self._refresh_entry_location_visibility()

            h_idx = self.min_hearts_combo.findData(trigger.min_hearts)
            self.min_hearts_combo.setCurrentIndex(h_idx if h_idx >= 0 else 0)
            mh_idx = self.max_hearts_combo.findData(trigger.max_hearts)
            self.max_hearts_combo.setCurrentIndex(mh_idx if mh_idx >= 0 else 0)

            self.use_exact_pts_check.setChecked(trigger.min_friendship_points is not None)
            self.min_pts_spin.setEnabled(trigger.min_friendship_points is not None)
            if trigger.min_friendship_points is not None:
                self.min_pts_spin.setValue(trigger.min_friendship_points)

            self.extra_friendships_edit.setPlainText(_format_extra_friendships(trigger.extra_npc_friendships))

            ts_idx = self.time_start_combo.findData(trigger.time_start)
            if ts_idx >= 0:
                self.time_start_combo.setCurrentIndex(ts_idx)
            te_idx = self.time_end_combo.findData(trigger.time_end)
            if te_idx >= 0:
                self.time_end_combo.setCurrentIndex(te_idx)

            for key, cb in self.season_checks.items():
                cb.setChecked(key in trigger.seasons)
            for day, cb in self.weekday_checks.items():
                cb.setChecked(day in trigger.weekdays)

            active_weathers = [w for w in trigger.weathers if w != "any"]
            for key, cb in self.weather_checks.items():
                cb.setChecked(key in active_weathers)
            prim_w = active_weathers[0] if active_weathers else "any"
            pw_idx = self.primary_weather_combo.findData(prim_w)
            self.primary_weather_combo.setCurrentIndex(pw_idx if pw_idx >= 0 else 0)

            rel_idx = self.relationship_combo.findData(trigger.relationship)
            self.relationship_combo.setCurrentIndex(rel_idx if rel_idx >= 0 else 0)

            self.not_spouse_edit.setText(", ".join(trigger.not_spouse_npcs))
            self.spouse_bed_check.setChecked(trigger.require_spouse_bed)

            hu_idx = self.house_combo.findData(trigger.min_house_upgrade)
            self.house_combo.setCurrentIndex(hu_idx if hu_idx >= 0 else 0)
            self.min_year_spin.setValue(trigger.min_year or 0)
            self.max_year_spin.setValue(trigger.max_year or 0)
            self.min_money_spin.setValue(trigger.min_money)

            self.exclude_fest_check.setChecked(trigger.exclude_festivals)
            self.passive_fest_edit.setText(", ".join(trigger.exclude_passive_festivals))
            self.fest_buffer_spin.setValue(trigger.no_festival_within_days or 0)

            self.require_npc_present_check.setChecked(trigger.require_npc_present)
            self.required_npcs_present_edit.setText(", ".join(trigger.required_npcs_present))
            self.required_npcs_visible_edit.setText(", ".join(trigger.required_npcs_visible))

            self.prereq_events_edit.setText(", ".join(trigger.prerequisite_event_ids))
            self.excluded_events_edit.setText(", ".join(trigger.excluded_event_ids))
            self.required_topics_edit.setText(", ".join(trigger.required_conversation_topics))
            self.excluded_topics_edit.setText(", ".join(trigger.excluded_conversation_topics))

            self.req_mail_edit.setText(", ".join(trigger.required_mail_ids))
            self.excl_mail_edit.setText(", ".join(trigger.excluded_mail_ids))
            self.req_item_edit.setText(trigger.required_item_id)
            self.free_slots_spin.setValue(trigger.min_free_inventory_slots)
            rep_idx = self.repeat_combo.findData(trigger.repeat)
            self.repeat_combo.setCurrentIndex(rep_idx if rep_idx >= 0 else 0)

            self.entry_tiles_edit.setText(_format_entry_tiles(trigger.entry_tiles))
            self.use_chance_check.setChecked(trigger.chance is not None)
            self.chance_spin.setEnabled(trigger.chance is not None)
            if trigger.chance is not None:
                self.chance_spin.setValue(trigger.chance)

            self.custom_gsq_edit.setPlainText("\n".join(trigger.custom_gsq))
            self.raw_preconditions_edit.setPlainText("\n".join(trigger.raw_preconditions))
        finally:
            self._loading = False
        self._refresh_sanity_check()

    def build_trigger(self) -> EventTrigger:
        weathers_raw = tuple(key for key, cb in self.weather_checks.items() if cb.isChecked())
        if not weathers_raw:
            prim = str(self.primary_weather_combo.currentData() or "any")
            weathers_raw = (prim,)
        seasons_raw = tuple(key for key, cb in self.season_checks.items() if cb.isChecked())
        weekdays_raw = tuple(day for day, cb in self.weekday_checks.items() if cb.isChecked())
        relationship = cast(RelationshipGate, str(self.relationship_combo.currentData() or "any"))
        return EventTrigger(
            min_hearts=self.min_hearts_combo.currentData(),
            max_hearts=self.max_hearts_combo.currentData(),
            min_friendship_points=self.min_pts_spin.value() if self.use_exact_pts_check.isChecked() else None,
            extra_npc_friendships=_parse_extra_friendships(self.extra_friendships_edit.toPlainText()),
            time_start=int(self.time_start_combo.currentData() or 600),
            time_end=int(self.time_end_combo.currentData() or 2400),
            seasons=cast(tuple[SeasonChoice, ...], seasons_raw),
            weathers=cast(tuple[WeatherChoice, ...], weathers_raw),
            weekdays=cast(tuple[WeekdayChoice, ...], weekdays_raw),
            relationship=relationship,
            not_spouse_npcs=_parse_csv_tokens(self.not_spouse_edit.text()),
            min_house_upgrade=int(self.house_combo.currentData() or 0),
            min_year=self.min_year_spin.value() or None,
            max_year=self.max_year_spin.value() or None,
            min_money=self.min_money_spin.value(),
            require_spouse_bed=self.spouse_bed_check.isChecked(),
            no_festival_within_days=self.fest_buffer_spin.value() or None,
            require_npc_present=self.require_npc_present_check.isChecked(),
            required_npcs_present=_parse_csv_tokens(self.required_npcs_present_edit.text()),
            required_npcs_visible=_parse_csv_tokens(self.required_npcs_visible_edit.text()),
            exclude_festivals=self.exclude_fest_check.isChecked(),
            exclude_passive_festivals=_parse_csv_tokens(self.passive_fest_edit.text()),
            prerequisite_event_ids=_parse_csv_tokens(self.prereq_events_edit.text()),
            excluded_event_ids=_parse_csv_tokens(self.excluded_events_edit.text()),
            required_mail_ids=_parse_csv_tokens(self.req_mail_edit.text()),
            excluded_mail_ids=_parse_csv_tokens(self.excl_mail_edit.text()),
            required_conversation_topics=_parse_csv_tokens(self.required_topics_edit.text()),
            excluded_conversation_topics=_parse_csv_tokens(self.excluded_topics_edit.text()),
            required_item_id=self.req_item_edit.text().strip(),
            min_free_inventory_slots=self.free_slots_spin.value(),
            entry_tiles=_parse_entry_tiles(self.entry_tiles_edit.text()),
            chance=round(self.chance_spin.value(), 4) if self.use_chance_check.isChecked() else None,
            repeat=self.repeat_combo.currentData() or "once",
            custom_gsq=_parse_lines(self.custom_gsq_edit.toPlainText()),
            raw_preconditions=_parse_lines(self.raw_preconditions_edit.toPlainText()),
        )

    def trigger_location(self) -> str:
        idx = self.location_combo.currentIndex()
        if idx >= 0 and self.location_combo.itemText(idx) == self.location_combo.currentText():
            data = self.location_combo.itemData(idx)
            if data:
                return str(data)
        return self.location_combo.currentText().strip() or "Town"

    def event_slug(self) -> str:
        raw = self.slug_edit.text().strip()
        return re.sub(r"[^A-Za-z0-9_]", "_", raw)[:64] if raw else ""

    def sanity_warnings(self) -> list[str]:
        return list(self._warnings)

    def summary_text(self) -> str:
        tr = self.build_trigger()
        parts: list[str] = []
        if tr.min_hearts is not None:
            unit = "heart" if tr.min_hearts == 1 else "hearts"
            parts.append(f"{tr.min_hearts} {unit}")
        parts.append(location_name(self.trigger_location()))
        w_list = [w for w in tr.weathers if w != "any"]
        if w_list:
            parts.append("/".join(_WEATHER_LABELS[w] for w in w_list[:2]))
        parts.append(f"{format_event_clock_short(tr.time_start)}–{format_event_clock_short(tr.time_end)}")
        return " · ".join(parts)

    def set_more_expanded(self, expanded: bool) -> None:
        self.more_toggle_btn.setChecked(expanded)

    def _on_more_toggled(self, checked: bool) -> None:
        self.more_toggle_btn.setText(("▾ " if checked else "▸ ") + "More conditions…")
        self.more_panel.setVisible(checked)

    def _on_exact_pts_toggled(self, checked: bool) -> None:
        self.min_pts_spin.setEnabled(checked)
        self._on_changed()

    def _on_chance_toggled(self, checked: bool) -> None:
        self.chance_spin.setEnabled(checked)
        self._on_changed()

    def _on_primary_weather_changed(self) -> None:
        if self._loading:
            return
        prim = self.primary_weather_combo.currentData() or "any"
        self._loading = True
        try:
            for key, cb in self.weather_checks.items():
                cb.setChecked(key == prim)
        finally:
            self._loading = False
        self._on_changed()

    def _on_weather_check_toggled(self) -> None:
        if self._loading:
            return
        checked = [k for k, cb in self.weather_checks.items() if cb.isChecked()]
        self._loading = True
        try:
            target = checked[0] if checked else "any"
            idx = self.primary_weather_combo.findData(target)
            if idx >= 0:
                self.primary_weather_combo.setCurrentIndex(idx)
        finally:
            self._loading = False
        self._on_changed()

    def _on_changed(self, *_args) -> None:
        if self._loading:
            return
        self._refresh_sanity_check()
        self.triggerChanged.emit(self.build_trigger(), self.trigger_location(), self.event_slug())

    def _check_schedule_conflict(self, tr: EventTrigger, loc: str) -> str | None:
        if not tr.require_npc_present:
            return None
        stops = self._character.get("schedule", [])
        if not isinstance(stops, list) or not stops:
            return "Requiring your character to be physically present can fail if their daily schedule moves them elsewhere."
        parsed_stops: list[tuple[int, str]] = []
        for stop in stops:
            if not isinstance(stop, dict):
                continue
            t = _parse_schedule_time(stop.get("time"))
            stop_loc = str(stop.get("location", "")).strip()
            if t is not None and stop_loc:
                parsed_stops.append((t, stop_loc))
        parsed_stops.sort(key=lambda item: item[0])
        if not parsed_stops:
            return None

        overlaps_target = False
        for i, (start_t, stop_loc) in enumerate(parsed_stops):
            end_t = parsed_stops[i + 1][0] if i + 1 < len(parsed_stops) else MAX_EVENT_TIME
            if stop_loc.casefold() == loc.casefold() and start_t < tr.time_end and end_t > tr.time_start:
                overlaps_target = True
                break
        if not overlaps_target:
            npc_name = self._character.get("name") or "your character"
            return (
                f"Schedule conflict: {npc_name} isn't scheduled at {location_name(loc)} between "
                f"{format_event_clock(tr.time_start)} and {format_event_clock(tr.time_end)}. "
                "Turn off 'Require character physically here' for staged cutscenes."
            )
        return None

    def _refresh_sanity_check(self) -> None:
        tr = self.build_trigger()
        loc = self.trigger_location()
        warnings: list[str] = []
        passive_hint: tuple[str, str] | None = None

        if tr.time_start >= tr.time_end:
            warnings.append("End time must be later than start time.")
        if tr.seasons == ("winter",) and any(w in ("rainy", "storm") for w in tr.weathers):
            warnings.append("Winter never rains naturally without a Rain Totem — consider Snowy or Any weather.")
        sched_warn = self._check_schedule_conflict(tr, loc)
        if sched_warn:
            warnings.append(sched_warn)

        hint_info = _PASSIVE_FESTIVAL_HINTS.get(loc)
        if hint_info and hint_info[0] not in tr.exclude_passive_festivals:
            passive_hint = hint_info
            warnings.append(f"Passive festival tip: {hint_info[1]}")

        self._warnings = warnings
        self._pending_passive_festival = passive_hint[0] if passive_hint else None
        self.passive_hint_btn.setVisible(passive_hint is not None)
        if passive_hint is not None:
            self.passive_hint_btn.setText(f"Skip {passive_hint[0]}")

        if warnings:
            self.sanity_frame.setProperty("tone", "warning")
            self.sanity_icon.setPixmap(event_icon_pixmap("warning", 14))
            self.sanity_label.setText("  |  ".join(warnings))
        else:
            self.sanity_frame.setProperty("tone", "success")
            self.sanity_icon.setPixmap(event_icon_pixmap("check", 14))
            self.sanity_label.setText("Trigger check: reachable with no conflicts.")
        self.sanity_frame.style().unpolish(self.sanity_frame)
        self.sanity_frame.style().polish(self.sanity_frame)

    def _apply_passive_festival_hint(self) -> None:
        fest = getattr(self, "_pending_passive_festival", None)
        if not fest:
            return
        current = list(_parse_csv_tokens(self.passive_fest_edit.text()))
        if fest not in current:
            current.append(fest)
            self.passive_fest_edit.setText(", ".join(current))


class TriggerPopoverDialog(QDialog):
    """Popup dialog wrapper around TriggerPopover for top-bar When pill clicks."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("When Does This Event Play? — MEETC#TE")
        self.setMinimumSize(580, 340)
        self.resize(620, 390)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        self.popover = TriggerPopover(self)
        self.popover.closeRequested.connect(self.accept)
        self.popover.more_toggle_btn.toggled.connect(self._on_more_toggled)
        layout.addWidget(self.popover)

    def _on_more_toggled(self, expanded: bool) -> None:
        self.resize(self.width(), 640 if expanded else 390)
