"""Daily & Conditional Rules roster, stop timeline strip, tabbed Stop/Rule inspector, and animation studio dialog."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
import re
from typing import Any
import uuid

from PIL import Image
from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.dialogue_codec import (
    FARMER_TOKEN,
    HEART_TOKEN,
    PAGE_BREAK_MARKER,
    box_index_at_cursor,
    decode_dialogue_for_editor,
    emotion_code_to_index,
    encode_dialogue_from_editor,
    has_raw_control_tags,
    normalize_emotion_code,
    split_human_boxes,
)
from meetcute_core.dialogue_pages import EMOTIONS, set_emotion as set_raw_emotion
from meetcute_core.event_assets import AnimationClip, EventAssetPack, FrameStep
from meetcute_core.game_clock import clock_label
from meetcute_core.locations import location_name
from meetcute_core.routine import (
    FACINGS,
    FriendshipGate,
    PASSIVE_FESTIVAL_DEFS,
    RULE_TRIGGER_KINDS,
    RoutinePack,
    SEASONS,
    ScheduleRule,
    ScheduleStop,
    WEEKDAYS,
    WEEKDAY_NAMES,
    human_rule_summary,
    rule_group_name,
)
from meetcute_core.routine_compiler import compile_animation_description
from meetcute_core.routine_sim import DaySimulationResult, ResolvedStop
from meetcute_core.scene_preview import crop_sprite_frame_index
from .sprite_preview import AnimatedSpritePreview, QuickPoseStrip, pil_to_pixmap, sprite_sheet_grid
from ..location_picker import MapSelector
from ..schedule_time import install_wheel_guard
from ..skin import COLORS
from ..widgets import button, label


RULE_GROUPS: tuple[tuple[str, str], ...] = (
    ("everyday", "Everyday Base"),
    ("single_overrides", "Single Overrides"),
    ("married_overrides", "Married Overrides"),
    ("passive_festivals", "Passive Festivals"),
    ("special", "Special"),
    ("subroutines", "Helper Subroutines"),
)

_ROSTER_FILTERS: tuple[tuple[str, str, set[str] | None], ...] = (
    ("all", "All", None),
    ("base", "Base", {"everyday"}),
    ("cond", "Cond", {"single_overrides", "special", "subroutines"}),
    ("married", "Marr", {"married_overrides"}),
    ("fest", "Fest", {"passive_festivals"}),
)

TRIGGER_LABELS: dict[str, str] = {
    "season": "Seasonal everyday (spring / summer / fall / winter)",
    "weekday": "Every weekday (Mon–Sun)",
    "season_weekday": "Season + Weekday (e.g. winter_Fri)",
    "weekday_hearts": "Weekday at Hearts (e.g. Fri_6)",
    "season_weekday_hearts": "Season + Weekday at Hearts (e.g. fall_Thu_6)",
    "day_of_month": "Day of Month (1–28)",
    "day_hearts": "Day of Month at Hearts (e.g. 15_6)",
    "season_day": "Specific Date (e.g. spring_12)",
    "rain": "Rainy Day (rain / rain2)",
    "green_rain_y1": "Green Rain (Year 1 only)",
    "passive_festival": "Passive Festival (Single)",
    "marriage_weekday": "Married Weekday (marriage_Mon)",
    "marriage_season_day": "Married Specific Date (marriage_spring_12)",
    "marriage_passive_festival": "Married Passive Festival",
    "marriage_job": "Married Workday (marriageJob — vanilla only)",
    "default_fallback": "Fallback / Bed Target (default)",
    "named": "Helper Subroutine (GOTO target)",
    "conditional_cp": "Conditional Content Patcher Override",
}

_QUICK_ADD_PRESETS: tuple[tuple[str, str], ...] = (
    ("Seasonal everyday (Spring/Summer/Fall/Winter)", "season"),
    ("Weekly day override (e.g. Every Friday)", "weekday"),
    ("Season + Weekday (e.g. Winter Fridays)", "season_weekday"),
    ("Rainy day routine", "rain"),
    ("Friendship milestone weekday (e.g. 6+ hearts)", "weekday_hearts"),
    ("Specific calendar date (e.g. Spring 12)", "season_day"),
    ("Married weekday outing", "marriage_weekday"),
    ("Passive Festival routine", "passive_festival"),
    ("Green Rain (Year 1)", "green_rain_y1"),
    ("Helper Subroutine (GOTO target)", "named"),
    ("Conditional Content Patcher rule", "conditional_cp"),
)

_TIME_PRESETS: tuple[tuple[str, int], ...] = (
    ("6:10 AM (Morning)", 610),
    ("8:00 AM", 800),
    ("9:00 AM", 900),
    ("11:30 AM", 1130),
    ("12:00 PM (Noon)", 1200),
    ("2:00 PM", 1400),
    ("3:00 PM", 1500),
    ("5:00 PM", 1700),
    ("6:00 PM (Evening)", 1800),
    ("8:00 PM", 2000),
    ("10:00 PM (Bedtime)", 2200),
    ("12:00 AM (Midnight)", 2400),
)

_FACING_BUTTONS: tuple[tuple[str, str, str], ...] = (
    ("up", "↑", "Up"),
    ("right", "→", "Right"),
    ("down", "↓", "Down"),
    ("left", "←", "Left"),
)

_CLOCK_12H_RE = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)\s*$", re.IGNORECASE)
_CLOCK_24H_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*$")
_CLOCK_RAW_RE = re.compile(r"^\s*(\d{1,4})\s*$")
_INLINE_TRAILING_EMOTION_RE = re.compile(r"[ \t]*\$([hsula]|\d{1,2})[ \t]*\Z")


def _pixmap_is_non_empty(pix: QPixmap | None) -> bool:
    if pix is None or pix.isNull():
        return False
    img = pix.toImage()
    if img.isNull():
        return False
    w, h = img.width(), img.height()
    step_x = max(1, w // 12)
    step_y = max(1, h // 12)
    for y in range(0, h, step_y):
        for x in range(0, w, step_x):
            if img.pixelColor(x, y).alpha() > 8:
                return True
    return False


class CodecDialogueEdit(QWidget):
    """Human-prose Stardew dialogue field backed losslessly by ``meetcute_core.dialogue_codec``.

    Writers edit plain text with ``{Farmer}``, heart glyph, ``--- Next box ---``,
    and a portrait Feeling menu while canonical Stardew syntax (``@``, ``<``,
    ``#$b#``, ``$h``..``$15``) is stored losslessly. Includes a ``Show Stardew
    codes`` toggle and preserves branching control lines (``$q``, ``$r``, ``$p``,
    ``$y``, ``$c``, ``$d``, ``$k``, ``#$e#``) verbatim without corruption.
    """

    canonicalChanged = Signal(str)

    def __init__(
        self,
        placeholder: str = "",
        *,
        height: int = 68,
        accessible_name: str = "Dialogue line",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        self._canonical: str = ""
        self._box_emotions: list[str] = [""]
        self._raw_mode: bool = False
        self._forced_raw: bool = False
        self._updating: bool = False
        self._index_actions: dict[int, Any] = {}
        self._custom_actions: list[Any] = []
        self._emotion_labels: dict[int, str] = {e.index: e.label for e in EMOTIONS}
        self.buttons: dict[str, Any] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(4)

        self.feeling_btn = QToolButton()
        self.feeling_btn.setText("Feeling: Neutral")
        self.feeling_btn.setObjectName("painterToggle")
        self.feeling_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.feeling_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.feeling_btn.setIconSize(QSize(18, 18))
        self.feeling_btn.setAccessibleName(f"{accessible_name} feeling")
        self.feeling_btn.setStyleSheet(
            "QToolButton#painterToggle { min-height: 20px; max-height: 24px; padding: 1px 7px; font-size: 11px; }"
            "QToolButton#painterToggle::menu-indicator { image: none; width: 0px; }"
        )
        self._feeling_menu = QMenu(self.feeling_btn)
        for emotion in EMOTIONS:
            act = self._feeling_menu.addAction(
                emotion.label,
                lambda _=False, cmd=emotion.command: self.set_emotion(cmd),
            )
            act.setCheckable(True)
            act.setToolTip(f"Show {emotion.label.lower()} expression in this box ({emotion.command})")
            self.buttons[emotion.key] = act
            self._index_actions[emotion.index] = act
        self.feeling_btn.setMenu(self._feeling_menu)
        bar.addWidget(self.feeling_btn)

        def _chip(caption: str, tip: str, cb) -> QToolButton:
            btn = QToolButton()
            btn.setText(caption)
            btn.setObjectName("painterToggle")
            btn.setToolTip(tip)
            btn.setStyleSheet(
                "QToolButton#painterToggle { min-height: 20px; max-height: 24px; padding: 1px 6px; font-size: 11px; }"
            )
            btn.clicked.connect(cb)
            return btn

        self.next_box_btn = _chip("Next box", "Continue in a new dialogue box", self.insert_next_box)
        self.farmer_btn = _chip(FARMER_TOKEN, "Insert the player's name", self.insert_farmer)
        self.heart_btn = _chip(HEART_TOKEN, "Insert a Stardew heart icon", self.insert_heart)
        bar.addWidget(self.next_box_btn)
        bar.addWidget(self.farmer_btn)
        bar.addWidget(self.heart_btn)
        bar.addStretch(1)
        root.addLayout(bar)

        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText(placeholder)
        self.editor.setFixedHeight(max(48, int(height)))
        self.editor.setMinimumWidth(0)
        self.editor.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.editor.setAccessibleName(accessible_name)
        self.editor.textChanged.connect(self._on_editor_text_changed)
        self.editor.cursorPositionChanged.connect(self._sync_feeling_ui)
        root.addWidget(self.editor)

        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        foot.setSpacing(6)
        self.box_status_lbl = label("", "hint", True)
        self.box_status_lbl.setMinimumWidth(0)
        self.box_status_lbl.setVisible(False)
        foot.addWidget(self.box_status_lbl, 1)

        self.raw_toggle = QCheckBox("Show Stardew codes")
        self.raw_toggle.setAccessibleName(f"Show Stardew codes for {accessible_name}")
        self.raw_toggle.setStyleSheet("QCheckBox { font-size: 11px; }")
        self.raw_toggle.toggled.connect(self._on_raw_toggled)
        foot.addWidget(self.raw_toggle, 0, Qt.AlignmentFlag.AlignRight)
        root.addLayout(foot)

        self._sync_feeling_ui()

    def set_portraits(self, frames: list[QPixmap]) -> None:
        for emotion in EMOTIONS:
            frame = frames[emotion.index] if emotion.index < len(frames) else None
            icon = QIcon(frame) if _pixmap_is_non_empty(frame) else QIcon()
            self.buttons[emotion.key].setIcon(icon)

        for act in self._custom_actions:
            self._feeling_menu.removeAction(act)
        self._custom_actions.clear()
        for idx in list(self._index_actions):
            if idx >= len(EMOTIONS):
                self._index_actions.pop(idx, None)
                self._emotion_labels.pop(idx, None)

        for offset, frame in enumerate(frames[len(EMOTIONS) :]):
            if not _pixmap_is_non_empty(frame):
                continue
            frame_idx = len(EMOTIONS) + offset
            cmd = f"${frame_idx}"
            act = self._feeling_menu.addAction(
                QIcon(frame),
                f"Portrait #{frame_idx}",
                lambda _=False, c=cmd: self.set_emotion(c),
            )
            act.setCheckable(True)
            self._custom_actions.append(act)
            self._index_actions[frame_idx] = act
            self._emotion_labels[frame_idx] = f"#{frame_idx}"
        self._sync_feeling_ui()

    def canonical_text(self) -> str:
        return self._canonical

    def set_canonical_text(self, raw_text: str) -> None:
        text = raw_text if isinstance(raw_text, str) else ""
        self._updating = True
        try:
            self._canonical = text
            decoded = decode_dialogue_for_editor(text, allow_next_talk=False)
            self._forced_raw = decoded.is_raw_control_line
            self._box_emotions = list(decoded.box_emotions) if decoded.box_emotions else [""]
            show_raw = self._forced_raw or self._raw_mode
            with QSignalBlocker(self.raw_toggle):
                self.raw_toggle.setChecked(show_raw)
                self.raw_toggle.setEnabled(not self._forced_raw)
            if self._forced_raw:
                self.raw_toggle.setToolTip(
                    "Preserved in Stardew code mode because this line uses branching control tags."
                )
            else:
                self.raw_toggle.setToolTip("Switch between plain text and raw Stardew Valley dialogue codes.")
            display_text = text if show_raw else decoded.human_text
            with QSignalBlocker(self.editor):
                if self.editor.toPlainText() != display_text:
                    self.editor.setPlainText(display_text)
        finally:
            self._updating = False
        self._sync_feeling_ui()

    def is_raw_mode(self) -> bool:
        return self._raw_mode or self._forced_raw

    def set_raw_mode(self, enabled: bool) -> None:
        if self._forced_raw:
            return
        self.raw_toggle.setChecked(bool(enabled))

    def toPlainText(self) -> str:
        return self.editor.toPlainText()

    def setPlainText(self, text: str) -> None:
        self.editor.setPlainText(text)

    def insert_next_box(self) -> None:
        self.editor.insertPlainText("#$b#" if self.is_raw_mode() else PAGE_BREAK_MARKER)
        self.editor.setFocus()

    def insert_farmer(self) -> None:
        self.editor.insertPlainText("@" if self.is_raw_mode() else FARMER_TOKEN)
        self.editor.setFocus()

    def insert_heart(self) -> None:
        self.editor.insertPlainText("<" if self.is_raw_mode() else HEART_TOKEN)
        self.editor.setFocus()

    def set_emotion(self, command: str) -> None:
        code = normalize_emotion_code(command)
        if self.is_raw_mode():
            text, pos = set_raw_emotion(
                self.editor.toPlainText(),
                self.editor.textCursor().position(),
                command,
            )
            cursor = self.editor.textCursor()
            cursor.beginEditBlock()
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText(text)
            cursor.endEditBlock()
            cursor.setPosition(min(pos, len(text)))
            self.editor.setTextCursor(cursor)
            self.editor.setFocus()
            return

        human = self.editor.toPlainText()
        boxes = split_human_boxes(human, allow_next_talk=False)
        cur_idx = box_index_at_cursor(human, self.editor.textCursor().position(), allow_next_talk=False)
        self._resize_box_emotions(len(boxes))
        if 0 <= cur_idx < len(self._box_emotions):
            self._box_emotions[cur_idx] = code
        self._canonical = encode_dialogue_from_editor(
            human,
            "",
            raw_mode=False,
            box_emotions=self._box_emotions,
            allow_next_talk=False,
        )
        self._sync_feeling_ui()
        self.canonicalChanged.emit(self._canonical)
        self.editor.setFocus()

    def _resize_box_emotions(self, box_count: int) -> None:
        target = max(1, int(box_count))
        if len(self._box_emotions) < target:
            self._box_emotions.extend([""] * (target - len(self._box_emotions)))
        elif len(self._box_emotions) > target:
            self._box_emotions = self._box_emotions[:target]

    def _on_raw_toggled(self, checked: bool) -> None:
        if self._updating or self._forced_raw:
            return
        self._raw_mode = bool(checked)
        self.set_canonical_text(self._canonical)

    def _on_editor_text_changed(self) -> None:
        if self._updating:
            return
        current = self.editor.toPlainText()
        if self.is_raw_mode():
            self._canonical = current
            decoded = decode_dialogue_for_editor(current, allow_next_talk=False)
            self._forced_raw = decoded.is_raw_control_line
            self._box_emotions = list(decoded.box_emotions) if decoded.box_emotions else [""]
            with QSignalBlocker(self.raw_toggle):
                self.raw_toggle.setEnabled(not self._forced_raw)
                if self._forced_raw:
                    self.raw_toggle.setChecked(True)
        else:
            if has_raw_control_tags(current, allow_next_talk=False):
                self._canonical = current
                self._forced_raw = True
                self._raw_mode = True
                with QSignalBlocker(self.raw_toggle):
                    self.raw_toggle.setChecked(True)
                    self.raw_toggle.setEnabled(False)
            else:
                boxes = split_human_boxes(current, allow_next_talk=False)
                self._resize_box_emotions(len(boxes))
                effective_emotions = list(self._box_emotions)
                for idx, box in enumerate(boxes):
                    match = _INLINE_TRAILING_EMOTION_RE.search(box)
                    if match is not None and not effective_emotions[idx]:
                        effective_emotions[idx] = normalize_emotion_code("$" + match.group(1))
                self._canonical = encode_dialogue_from_editor(
                    current,
                    "",
                    raw_mode=False,
                    box_emotions=effective_emotions,
                    allow_next_talk=False,
                )
        self._sync_feeling_ui()
        self.canonicalChanged.emit(self._canonical)

    def _sync_feeling_ui(self) -> None:
        if self._forced_raw:
            self.box_status_lbl.setText("Branching Stardew control line (preserved as-is)")
            self.box_status_lbl.setVisible(True)
            self.feeling_btn.setText("Feeling: Code")
            self.feeling_btn.setIcon(QIcon())
            for act in self._index_actions.values():
                act.setChecked(False)
            return

        if self._raw_mode:
            decoded = decode_dialogue_for_editor(self._canonical, allow_next_talk=False)
            emotions = list(decoded.box_emotions) if decoded.box_emotions else [""]
            cur_idx = min(
                len(emotions) - 1,
                self.editor.toPlainText()[: self.editor.textCursor().position()].count("#$b#"),
            )
        else:
            human = self.editor.toPlainText()
            boxes = split_human_boxes(human, allow_next_talk=False)
            self._resize_box_emotions(len(boxes))
            emotions = self._box_emotions
            cur_idx = min(
                len(emotions) - 1,
                box_index_at_cursor(human, self.editor.textCursor().position(), allow_next_talk=False),
            )

        active_code = emotions[cur_idx] if (0 <= cur_idx < len(emotions)) else ""
        active_idx = emotion_code_to_index(active_code)
        for idx, act in self._index_actions.items():
            act.setChecked(idx == active_idx)
        active_act = self._index_actions.get(active_idx)
        lbl = self._emotion_labels.get(active_idx, f"#{active_idx}")
        self.feeling_btn.setText(f"Feeling: {lbl}")
        self.feeling_btn.setIcon(active_act.icon() if active_act is not None else QIcon())

        if len(emotions) > 1:
            parts = [
                f"Box {i + 1}: {self._emotion_labels.get(emotion_code_to_index(code), 'Custom')}"
                for i, code in enumerate(emotions)
            ]
            self.box_status_lbl.setText(" · ".join(parts))
            self.box_status_lbl.setVisible(True)
        elif active_idx > 0:
            self.box_status_lbl.setText(f"Expression: {lbl}")
            self.box_status_lbl.setVisible(True)
        else:
            self.box_status_lbl.setVisible(False)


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


def parse_clock_input(text: str) -> int | None:
    """Parse flexible typed clock strings ('11:30 AM', '1130', '2200', '1:30 AM', '0') into Stardew int time."""
    raw = str(text or "").strip()
    if not raw:
        return None
    if raw == "0":
        return 0

    m12 = _CLOCK_12H_RE.match(raw)
    if m12:
        hour = int(m12.group(1))
        minute = int(m12.group(2) or "0")
        ampm = m12.group(3).lower()
        if not (1 <= hour <= 12 and 0 <= minute < 60):
            return None
        if ampm == "am":
            h24 = 0 if hour == 12 else hour
            if h24 < 6:
                h24 += 24
        else:
            h24 = 12 if hour == 12 else hour + 12
        total = h24 * 60 + minute
    else:
        m24 = _CLOCK_24H_RE.match(raw)
        if m24:
            h24 = int(m24.group(1))
            minute = int(m24.group(2))
            if not (0 <= h24 <= 26 and 0 <= minute < 60):
                return None
            if h24 < 6:
                h24 += 24
            total = h24 * 60 + minute
        else:
            mraw = _CLOCK_RAW_RE.match(raw)
            if not mraw:
                return None
            num = int(mraw.group(1))
            if num == 0:
                return 0
            if num < 100:
                h24 = num + 24 if num < 6 else num
                total = h24 * 60
            else:
                h24, minute = divmod(num, 100)
                if minute >= 60 or h24 > 26:
                    return None
                if h24 < 6:
                    h24 += 24
                total = h24 * 60 + minute

    total = max(360, min(1560, total))
    snapped = min(1560, ((total + 5) // 10) * 10)
    hours, mins = divmod(snapped, 60)
    return hours * 100 + mins


def format_clock_time(clock_time: int, *, time_mode: str = "depart") -> str:
    if time_mode == "start_of_day" or clock_time == 0:
        return "Start (0)"
    hours, mins = divmod(max(600, min(2600, int(clock_time))), 100)
    lbl = clock_label(hours * 60 + mins)
    prefix = "Arrive " if time_mode == "arrive" else ""
    return f"{prefix}{lbl}"


class ClockTimeEdit(QWidget):
    """Editable Stardew clock input supporting typed '11:30 AM', '1130', '2200' + presets."""

    timeChanged = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._value = 610
        self._loading = False
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)

        self.edit = _shrinkable_edit(QLineEdit())
        self.edit.setPlaceholderText("e.g. 11:30 AM or 2200")
        self.edit.setAccessibleName("Stop clock time")
        self.edit.setToolTip("Type a time like 11:30 AM, 1130, or 2200 (ten-minute Stardew steps, 6:00 AM–2:00 AM).")
        self.edit.editingFinished.connect(self._commit_text)
        row.addWidget(self.edit, 1)

        self.preset_btn = QToolButton()
        self.preset_btn.setText("▾")
        self.preset_btn.setFixedWidth(26)
        self.preset_btn.setObjectName("painterToggle")
        self.preset_btn.setStyleSheet(
            "QToolButton#painterToggle { padding: 2px; }"
            "QToolButton#painterToggle::menu-indicator { image: none; width: 0px; }"
        )
        self.preset_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.preset_btn.setToolTip("Choose a common schedule time")
        self.preset_btn.setAccessibleName("Choose schedule time preset")
        menu = QMenu(self.preset_btn)
        for caption, val in _TIME_PRESETS:
            menu.addAction(caption, lambda v=val: self.set_time(v, emit=True))
        self.preset_btn.setMenu(menu)
        row.addWidget(self.preset_btn)

        self.set_time(610, emit=False)

    def value(self) -> int:
        return self._value

    def set_time(self, clock_time: int, *, emit: bool = False) -> None:
        self._loading = True
        try:
            self._value = int(clock_time)
            with QSignalBlocker(self.edit):
                if self._value == 0:
                    self.edit.setText("0 (Start of day)")
                else:
                    hours, mins = divmod(max(600, min(2600, self._value)), 100)
                    self.edit.setText(clock_label(hours * 60 + mins))
        finally:
            self._loading = False
        if emit:
            self.timeChanged.emit(self._value)

    def _commit_text(self) -> None:
        if self._loading:
            return
        parsed = parse_clock_input(self.edit.text())
        if parsed is None:
            self.set_time(self._value, emit=False)
            return
        changed = parsed != self._value
        self.set_time(parsed, emit=changed)


class RoutineAnimationDialog(QDialog):
    """Bespoke 2-column Stardew Valley 1.6 Schedule & Festival Animation Studio."""

    def __init__(
        self,
        *,
        context_mode: str = "schedule",
        assets: EventAssetPack,
        clip: AnimationClip | None = None,
        sprite_image: Image.Image | None = None,
        sprite_path: Path | None = None,
        project_root: Path | None = None,
        game_root: Path | None = None,
        outfit_frame_counts: Mapping[str, int] | None = None,
        festival_id: str = "",
        npc_slug: str = "npc",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._context_mode = context_mode
        self._assets = assets
        self._existing_clip = clip
        self._npc_slug = npc_slug or "npc"
        self._result_clip: AnimationClip | None = None
        self._outfit_frame_counts = dict(outfit_frame_counts or {})
        self._sprite_pil: Image.Image | None = sprite_image.copy() if isinstance(sprite_image, Image.Image) else None
        if self._sprite_pil is None and sprite_path and Path(sprite_path).exists():
            try:
                with Image.open(sprite_path) as im:
                    self._sprite_pil = im.convert("RGBA")
            except OSError:
                self._sprite_pil = None
        cols, rows, _fw, _fh = sprite_sheet_grid(self._sprite_pil)
        self._total_frames = max(16, cols * rows) if rows > 0 else 52

        # Editable 3-phase sequence state
        if clip is not None:
            self._intro_steps: list[FrameStep] = list(clip.intro_steps)
            self._loop_steps: list[FrameStep] = list(clip.steps) or [FrameStep(frame=0, repeat=1)]
            self._outro_steps: list[FrameStep] = list(clip.outro_steps)
        else:
            self._intro_steps = []
            self._loop_steps = [FrameStep(frame=16 if self._total_frames > 16 else 0, repeat=1)]
            self._outro_steps = []
        self._active_phase: str = "loop"  # "intro" | "loop" | "outro"
        self._selected_step_idx: int = 0
        self._show_walk_rows: bool = self._total_frames <= 16

        title = "Schedule Animation Studio" if context_mode == "schedule" else "Festival Animation Studio"
        self.setWindowTitle(title)
        self.setMinimumSize(820, 620)
        self.resize(980, 720)
        self.setAccessibleName(title)

        self._build_ui(clip)
        self._rebuild_sheet_grid()
        self._refresh_phase_ui()
        self._refresh_live_preview()

    def _build_ui(self, clip: AnimationClip | None) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        body = QHBoxLayout()
        body.setSpacing(12)

        # === LEFT COLUMN: Visual Sprite Sheet Frame Grid ===
        left_card = QFrame()
        left_card.setObjectName("card")
        left_card.setMinimumWidth(330)
        left_card.setMaximumWidth(400)
        ll = QVBoxLayout(left_card)
        ll.setContentsMargins(10, 8, 10, 10)
        ll.setSpacing(6)

        lh = QHBoxLayout()
        lh.setSpacing(6)
        lh.addWidget(label("Sprite Sheet Frames", "fieldLabel"), 1)
        self.walk_rows_btn = QToolButton()
        self.walk_rows_btn.setText("Walk 0–15")
        self.walk_rows_btn.setCheckable(True)
        self.walk_rows_btn.setChecked(self._show_walk_rows)
        self.walk_rows_btn.setObjectName("painterToggle")
        self.walk_rows_btn.toggled.connect(self._on_walk_rows_toggled)
        lh.addWidget(self.walk_rows_btn)
        ll.addLayout(lh)

        ll.addWidget(label("Click any pose frame to append it to the active phase →", "hint", True))

        self.sheet_scroll = QScrollArea()
        self.sheet_scroll.setWidgetResizable(True)
        self.sheet_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.sheet_host = QWidget()
        self.sheet_grid = QGridLayout(self.sheet_host)
        self.sheet_grid.setContentsMargins(2, 2, 4, 2)
        self.sheet_grid.setSpacing(6)
        self.sheet_scroll.setWidget(self.sheet_host)
        ll.addWidget(self.sheet_scroll, 1)

        body.addWidget(left_card, 4)

        # === RIGHT COLUMN: Live Player + 3-Phase Strip + Stardew 1.6 Metadata ===
        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.Shape.NoFrame)
        right_host = QWidget()
        rl = QVBoxLayout(right_host)
        rl.setContentsMargins(0, 0, 4, 0)
        rl.setSpacing(7)

        # Card A: Live Animated Preview & Identity
        top_card = QFrame()
        top_card.setObjectName("card")
        tl = QHBoxLayout(top_card)
        tl.setContentsMargins(10, 8, 10, 8)
        tl.setSpacing(12)

        prev_col = QVBoxLayout()
        prev_col.setSpacing(4)
        self.preview = AnimatedSpritePreview(width_px=96, height_px=112)
        self.preview.set_sprite_sheet(self._sprite_pil)
        prev_col.addWidget(self.preview, 0, Qt.AlignmentFlag.AlignCenter)
        self.play_btn = QToolButton()
        self.play_btn.setText("⏸ Pause")
        self.play_btn.setCheckable(True)
        self.play_btn.setChecked(True)
        self.play_btn.setObjectName("painterToggle")
        self.play_btn.toggled.connect(self._on_play_toggled)
        prev_col.addWidget(self.play_btn, 0, Qt.AlignmentFlag.AlignCenter)
        tl.addLayout(prev_col)

        id_col = QVBoxLayout()
        id_col.setSpacing(6)
        id_col.addWidget(label("Animation Name", "fieldLabel"))
        self.name_edit = QLineEdit(clip.name if clip else "")
        self.name_edit.setPlaceholderText("e.g. Reading at Fountain")
        self.name_edit.textChanged.connect(self._refresh_live_preview)
        id_col.addWidget(self.name_edit)

        if self._context_mode == "schedule":
            id_col.addWidget(label("Stardew Animation Key (Data/animationDescriptions)", "fieldLabel"))
            self.key_edit = QLineEdit(clip.schedule_animation_key if clip else "")
            self.key_edit.setPlaceholderText(f"e.g. {self._npc_slug}_read")
            self.key_edit.textChanged.connect(self._refresh_live_preview)
            id_col.addWidget(self.key_edit)
        else:
            self.key_edit = None

        timing_row = QHBoxLayout()
        timing_row.setSpacing(6)
        timing_row.addWidget(label("Speed:", "muted"))
        self.speed_spin = QSpinBox()
        self.speed_spin.setRange(40, 2000)
        self.speed_spin.setSingleStep(20)
        self.speed_spin.setSuffix(" ms")
        self.speed_spin.setValue(clip.frame_ms if clip else 150)
        install_wheel_guard(self.speed_spin)
        self.speed_spin.valueChanged.connect(self._refresh_live_preview)
        timing_row.addWidget(self.speed_spin)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Loop", "loop")
        self.mode_combo.addItem("Play once", "once")
        self.mode_combo.addItem("Hold last", "hold_last")
        install_wheel_guard(self.mode_combo)
        if clip:
            idx = self.mode_combo.findData(clip.mode)
            if idx >= 0:
                self.mode_combo.setCurrentIndex(idx)
        self.mode_combo.currentIndexChanged.connect(self._refresh_live_preview)
        timing_row.addWidget(self.mode_combo, 1)

        self.flip_check = QCheckBox("Flip")
        self.flip_check.setChecked(bool(clip.flip) if clip else False)
        self.flip_check.toggled.connect(self._refresh_live_preview)
        timing_row.addWidget(self.flip_check)
        id_col.addLayout(timing_row)

        tl.addLayout(id_col, 1)
        rl.addWidget(top_card)

        # Card B: 3-Phase Frame Sequence Builder (Enter / Loop / Leave)
        seq_card = QFrame()
        seq_card.setObjectName("card")
        sl = QVBoxLayout(seq_card)
        sl.setContentsMargins(10, 8, 10, 8)
        sl.setSpacing(6)

        phase_row = QHBoxLayout()
        phase_row.setSpacing(4)
        self._phase_group = QButtonGroup(self)
        self._phase_btns: dict[str, QToolButton] = {}
        phase_defs = (
            ("intro", "Enter (Part 0)"),
            ("loop", "Loop (Part 1)"),
            ("outro", "Leave (Part 2)"),
        ) if self._context_mode == "schedule" else (
            ("loop", "Animation Frames"),
        )
        for pkey, ptitle in phase_defs:
            pb = QToolButton()
            pb.setText(ptitle)
            pb.setCheckable(True)
            pb.setChecked(pkey == "loop")
            pb.setObjectName("painterToggle")
            pb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            pb.clicked.connect(lambda _=False, k=pkey: self._set_active_phase(k))
            self._phase_group.addButton(pb)
            self._phase_btns[pkey] = pb
            phase_row.addWidget(pb, 1)
        sl.addLayout(phase_row)

        self.phase_hint_lbl = label("", "hint", True)
        sl.addWidget(self.phase_hint_lbl)

        self.strip_scroll = QScrollArea()
        self.strip_scroll.setWidgetResizable(True)
        self.strip_scroll.setFixedHeight(84)
        self.strip_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.strip_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.strip_host = QWidget()
        self.strip_layout = QHBoxLayout(self.strip_host)
        self.strip_layout.setContentsMargins(2, 2, 2, 2)
        self.strip_layout.setSpacing(5)
        self.strip_scroll.setWidget(self.strip_host)
        sl.addWidget(self.strip_scroll)

        step_ops = QHBoxLayout()
        step_ops.setSpacing(4)
        self.step_left_btn = QToolButton()
        self.step_left_btn.setText("← Move")
        self.step_left_btn.setObjectName("painterToggle")
        self.step_left_btn.clicked.connect(lambda: self._move_selected_step(-1))
        step_ops.addWidget(self.step_left_btn)

        self.step_right_btn = QToolButton()
        self.step_right_btn.setText("Move →")
        self.step_right_btn.setObjectName("painterToggle")
        self.step_right_btn.clicked.connect(lambda: self._move_selected_step(1))
        step_ops.addWidget(self.step_right_btn)

        self.step_hold_plus = QToolButton()
        self.step_hold_plus.setText("+ Hold")
        self.step_hold_plus.setToolTip("Repeat selected frame once more in the sequence")
        self.step_hold_plus.setObjectName("painterToggle")
        self.step_hold_plus.clicked.connect(lambda: self._adjust_selected_repeat(1))
        step_ops.addWidget(self.step_hold_plus)

        self.step_hold_minus = QToolButton()
        self.step_hold_minus.setText("- Hold")
        self.step_hold_minus.setObjectName("painterToggle")
        self.step_hold_minus.clicked.connect(lambda: self._adjust_selected_repeat(-1))
        step_ops.addWidget(self.step_hold_minus)

        self.step_del_btn = QToolButton()
        self.step_del_btn.setText("Remove")
        self.step_del_btn.setObjectName("painterToggle")
        self.step_del_btn.clicked.connect(self._delete_selected_step)
        step_ops.addWidget(self.step_del_btn)

        step_ops.addStretch(1)
        self.step_clear_btn = QToolButton()
        self.step_clear_btn.setText("Clear Phase")
        self.step_clear_btn.setObjectName("painterToggle")
        self.step_clear_btn.clicked.connect(self._clear_active_phase)
        step_ops.addWidget(self.step_clear_btn)
        sl.addLayout(step_ops)
        rl.addWidget(seq_card)

        # Card C: Stardew 1.6 Schedule / Festival Special Properties
        meta_card = QFrame()
        meta_card.setObjectName("card")
        ml = QVBoxLayout(meta_card)
        ml.setContentsMargins(10, 8, 10, 10)
        ml.setSpacing(6)
        ml.addWidget(label("Stardew 1.6 Scene Properties", "fieldLabel"))

        if self._context_mode == "schedule":
            speech_row = QHBoxLayout()
            speech_row.setSpacing(6)
            speech_row.addWidget(label("Interaction:", "muted"))
            self.speech_combo = QComboBox()
            self.speech_combo.addItem("Normal talk", "default")
            self.speech_combo.addItem("Silent (cannot talk — /silent)", "silent")
            self.speech_combo.addItem("Custom animation line (Part 3)", "line")
            install_wheel_guard(self.speech_combo)
            if clip:
                sidx = self.speech_combo.findData(clip.schedule_dialogue_mode)
                if sidx >= 0:
                    self.speech_combo.setCurrentIndex(sidx)
            self.speech_combo.currentIndexChanged.connect(self._on_speech_mode_changed)
            speech_row.addWidget(self.speech_combo, 1)
            ml.addLayout(speech_row)

            self.speech_line_edit = QLineEdit(clip.schedule_dialogue_text if clip else "")
            self.speech_line_edit.setPlaceholderText("Line spoken when Farmer interacts during this animation…")
            self.speech_line_edit.setVisible(bool(clip and clip.schedule_dialogue_mode == "line"))
            self.speech_line_edit.textChanged.connect(self._refresh_live_preview)
            ml.addWidget(self.speech_line_edit)
        else:
            self.speech_combo = None
            self.speech_line_edit = None

        pos_row = QHBoxLayout()
        pos_row.setSpacing(8)
        self.laying_check = QCheckBox("Lying down (laying_down)")
        self.laying_check.setChecked(bool(clip.laying_down) if clip else False)
        self.laying_check.toggled.connect(self._refresh_live_preview)
        pos_row.addWidget(self.laying_check)

        pos_row.addWidget(label("Offset X:", "muted"))
        self.off_x_spin = QSpinBox()
        self.off_x_spin.setRange(-128, 128)
        self.off_x_spin.setValue(clip.pixel_offset[0] if clip else 0)
        install_wheel_guard(self.off_x_spin)
        self.off_x_spin.valueChanged.connect(self._refresh_live_preview)
        pos_row.addWidget(self.off_x_spin)

        pos_row.addWidget(label("Y:", "muted"))
        self.off_y_spin = QSpinBox()
        self.off_y_spin.setRange(-128, 128)
        self.off_y_spin.setValue(clip.pixel_offset[1] if clip else 0)
        install_wheel_guard(self.off_y_spin)
        self.off_y_spin.valueChanged.connect(self._refresh_live_preview)
        pos_row.addWidget(self.off_y_spin)
        pos_row.addStretch(1)
        ml.addLayout(pos_row)

        ext_row = QHBoxLayout()
        ext_row.setSpacing(6)
        ext_row.addWidget(label("Extend sprite rect (+W / +H px):", "muted"))
        self.ext_w_spin = QSpinBox()
        self.ext_w_spin.setRange(0, 64)
        self.ext_w_spin.setValue(clip.extend_source_rect[0] if clip else 0)
        install_wheel_guard(self.ext_w_spin)
        self.ext_w_spin.valueChanged.connect(self._refresh_live_preview)
        ext_row.addWidget(self.ext_w_spin)
        self.ext_h_spin = QSpinBox()
        self.ext_h_spin.setRange(0, 64)
        self.ext_h_spin.setValue(clip.extend_source_rect[1] if clip else 0)
        install_wheel_guard(self.ext_h_spin)
        self.ext_h_spin.valueChanged.connect(self._refresh_live_preview)
        ext_row.addWidget(self.ext_h_spin)
        ext_row.addStretch(1)
        ml.addLayout(ext_row)

        self.bounds_lbl = label("", "badge", True)
        self.bounds_lbl.setVisible(False)
        ml.addWidget(self.bounds_lbl)

        if self._context_mode == "schedule":
            self.compiled_preview_lbl = label("", "notice", True)
            ml.addWidget(self.compiled_preview_lbl)
        else:
            self.compiled_preview_lbl = None

        rl.addWidget(meta_card)
        rl.addStretch(1)
        right_scroll.setWidget(right_host)
        body.addWidget(right_scroll, 6)

        root.addLayout(body, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addStretch(1)
        footer.addWidget(button("Cancel", self.reject, "quiet"))
        ok_btn = button("Save Animation", self._on_accept, "primary")
        ok_btn.setDefault(True)
        footer.addWidget(ok_btn)
        root.addLayout(footer)

    def _active_list(self) -> list[FrameStep]:
        if self._active_phase == "intro":
            return self._intro_steps
        if self._active_phase == "outro":
            return self._outro_steps
        return self._loop_steps

    def _on_walk_rows_toggled(self, checked: bool) -> None:
        self._show_walk_rows = bool(checked)
        self._rebuild_sheet_grid()

    def _rebuild_sheet_grid(self) -> None:
        while self.sheet_grid.count():
            item = self.sheet_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        row_cursor = 0
        # Custom pose rows (16+) first — these are the primary schedule/festival poses!
        if self._total_frames > 16:
            hdr = label(f"Custom Pose Rows (Frames #16–#{self._total_frames - 1})", "eyebrow")
            self.sheet_grid.addWidget(hdr, row_cursor, 0, 1, 4)
            row_cursor += 1
            row_cursor = self._populate_frame_range(16, self._total_frames, row_cursor)

        if self._show_walk_rows or self._total_frames <= 16:
            hdr_w = label("Walk Rows (Frames #0–#15)", "eyebrow")
            self.sheet_grid.addWidget(hdr_w, row_cursor, 0, 1, 4)
            row_cursor += 1
            row_cursor = self._populate_frame_range(0, min(16, self._total_frames), row_cursor)

        self.sheet_grid.setRowStretch(row_cursor, 1)

    def _populate_frame_range(self, start_f: int, end_f: int, start_row: int) -> int:
        row = start_row
        col = 0
        for fidx in range(start_f, end_f):
            btn = QToolButton()
            btn.setObjectName("painterToggle")
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            btn.setText(f"#{fidx}")
            btn.setFixedSize(66, 68)
            btn.setStyleSheet("QToolButton#painterToggle { padding: 2px 2px; font-size: 11px; }")
            btn.setToolTip(f"Click to add frame #{fidx} to the active phase")
            if self._sprite_pil is not None:
                cell = crop_sprite_frame_index(self._sprite_pil, fidx)
                pix = pil_to_pixmap(cell)
                if not pix.isNull():
                    scaled = pix.scaled(20, 38, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
                    btn.setIcon(QIcon(scaled))
                    btn.setIconSize(QSize(20, 38))
            btn.clicked.connect(lambda _=False, f=fidx: self._append_frame(f))
            self.sheet_grid.addWidget(btn, row, col)
            col += 1
            if col >= 4:
                col = 0
                row += 1
        return row + (1 if col > 0 else 0)

    def _append_frame(self, frame_idx: int) -> None:
        seq = self._active_list()
        seq.append(FrameStep(frame=int(frame_idx), repeat=1))
        self._selected_step_idx = len(seq) - 1
        self._refresh_phase_ui()
        self._refresh_live_preview()

    def _set_active_phase(self, phase: str) -> None:
        self._active_phase = phase
        for k, b in self._phase_btns.items():
            with QSignalBlocker(b):
                b.setChecked(k == phase)
        seq = self._active_list()
        self._selected_step_idx = max(0, min(self._selected_step_idx, len(seq) - 1)) if seq else -1
        self._refresh_phase_ui()

    def _refresh_phase_ui(self) -> None:
        if "intro" in self._phase_btns:
            self._phase_btns["intro"].setText(f"Enter ({sum(max(1, s.repeat) for s in self._intro_steps)}f)")
        if "loop" in self._phase_btns:
            self._phase_btns["loop"].setText(f"Loop ({sum(max(1, s.repeat) for s in self._loop_steps)}f)")
        if "outro" in self._phase_btns:
            self._phase_btns["outro"].setText(f"Leave ({sum(max(1, s.repeat) for s in self._outro_steps)}f)")

        hints = {
            "intro": "Plays once when arriving at the stop (Part 0). Leave empty to reuse the first loop frame.",
            "loop": "Repeats while at the stop or during the festival (Part 1). Click frames on the left to add.",
            "outro": "Plays once when leaving for the next stop (Part 2). Leave empty to reuse the first loop frame.",
        }
        self.phase_hint_lbl.setText(hints.get(self._active_phase, ""))

        _clear_layout(self.strip_layout)
        seq = self._active_list()
        if not seq:
            self.strip_layout.addWidget(label("Empty — click frames on the left to build this phase.", "muted"))
        else:
            for idx, st in enumerate(seq):
                tb = QToolButton()
                tb.setObjectName("painterToggle")
                tb.setCheckable(True)
                tb.setChecked(idx == self._selected_step_idx)
                tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
                rep = f" ×{st.repeat}" if st.repeat > 1 else ""
                tb.setText(f"#{st.frame}{rep}")
                tb.setFixedSize(66, 72)
                tb.setStyleSheet("QToolButton#painterToggle { padding: 2px 2px; font-size: 11px; }")
                if self._sprite_pil is not None:
                    cell = crop_sprite_frame_index(self._sprite_pil, st.frame)
                    pix = pil_to_pixmap(cell)
                    if not pix.isNull():
                        scaled = pix.scaled(22, 40, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
                        tb.setIcon(QIcon(scaled))
                        tb.setIconSize(QSize(22, 40))
                tb.clicked.connect(lambda _=False, i=idx: self._select_step(i))
                self.strip_layout.addWidget(tb)
        self.strip_layout.addStretch(1)

        has_sel = 0 <= self._selected_step_idx < len(seq)
        self.step_left_btn.setEnabled(has_sel and self._selected_step_idx > 0)
        self.step_right_btn.setEnabled(has_sel and self._selected_step_idx < len(seq) - 1)
        self.step_hold_plus.setEnabled(has_sel)
        self.step_hold_minus.setEnabled(has_sel and seq[self._selected_step_idx].repeat > 1)
        self.step_del_btn.setEnabled(has_sel)
        self.step_clear_btn.setEnabled(bool(seq))

    def _select_step(self, idx: int) -> None:
        self._selected_step_idx = idx
        self._refresh_phase_ui()

    def _move_selected_step(self, delta: int) -> None:
        seq = self._active_list()
        i = self._selected_step_idx
        ni = i + delta
        if 0 <= i < len(seq) and 0 <= ni < len(seq):
            seq[i], seq[ni] = seq[ni], seq[i]
            self._selected_step_idx = ni
            self._refresh_phase_ui()
            self._refresh_live_preview()

    def _adjust_selected_repeat(self, delta: int) -> None:
        seq = self._active_list()
        i = self._selected_step_idx
        if 0 <= i < len(seq):
            st = seq[i]
            seq[i] = replace(st, repeat=max(1, min(20, st.repeat + delta)))
            self._refresh_phase_ui()
            self._refresh_live_preview()

    def _delete_selected_step(self) -> None:
        seq = self._active_list()
        i = self._selected_step_idx
        if 0 <= i < len(seq):
            del seq[i]
            self._selected_step_idx = min(i, len(seq) - 1)
            self._refresh_phase_ui()
            self._refresh_live_preview()

    def _clear_active_phase(self) -> None:
        self._active_list().clear()
        self._selected_step_idx = -1
        self._refresh_phase_ui()
        self._refresh_live_preview()

    def _on_speech_mode_changed(self) -> None:
        if self.speech_combo is not None and self.speech_line_edit is not None:
            self.speech_line_edit.setVisible(self.speech_combo.currentData() == "line")
        self._refresh_live_preview()

    def _on_play_toggled(self, playing: bool) -> None:
        self.preview.set_playing(playing)
        self.play_btn.setText("⏸ Pause" if playing else "▶ Play")

    def _build_current_clip(self) -> AnimationClip:
        cid = self._existing_clip.id if self._existing_clip is not None else f"clip_{uuid.uuid4().hex[:8]}"
        name = self.name_edit.text().strip() or "Custom Animation"
        if self.key_edit is not None:
            skey = self.key_edit.text().strip()
        else:
            skey = self._existing_clip.schedule_animation_key if self._existing_clip else ""
        if self._context_mode == "schedule" and not skey:
            slug = re.sub(r"[^a-z0-9_]+", "_", name.lower()).strip("_") or "anim"
            skey = f"{self._npc_slug}_{slug}"[:64]
        loop_steps = tuple(self._loop_steps) if self._loop_steps else (FrameStep(frame=0, repeat=1),)
        speech_mode = str(self.speech_combo.currentData() or "default") if self.speech_combo is not None else "default"
        speech_txt = self.speech_line_edit.text().strip() if (self.speech_line_edit is not None and speech_mode == "line") else ""
        return AnimationClip(
            id=cid,
            name=name,
            steps=loop_steps,
            intro_steps=tuple(self._intro_steps),
            outro_steps=tuple(self._outro_steps),
            frame_ms=int(self.speed_spin.value()),
            mode=str(self.mode_combo.currentData() or "loop"),
            flip=self.flip_check.isChecked(),
            schedule_animation_key=skey,
            schedule_dialogue_mode=speech_mode,
            schedule_dialogue_text=speech_txt,
            laying_down=self.laying_check.isChecked(),
            pixel_offset=(int(self.off_x_spin.value()), int(self.off_y_spin.value())),
            extend_source_rect=(int(self.ext_w_spin.value()), int(self.ext_h_spin.value())),
        )

    def _refresh_live_preview(self) -> None:
        clip = self._build_current_clip()
        self.preview.set_clip(clip)
        self.preview.set_playing(self.play_btn.isChecked())

        # Bounds check
        max_f = clip.max_frame_index()
        if max_f >= 0 and self._outfit_frame_counts:
            bad = [
                f"{k.title()} ({v}f)"
                for k, v in sorted(self._outfit_frame_counts.items())
                if k != "beach" and v > 0 and max_f >= v
            ]
            if bad:
                self.bounds_lbl.setText(f"⚠ Frame #{max_f} exceeds loaded outfits: {', '.join(bad)}")
                _set_tone(self.bounds_lbl, "error")
                self.bounds_lbl.setVisible(True)
            else:
                self.bounds_lbl.setText(f"✓ All frames (max #{max_f}) fit your sprite sheet")
                _set_tone(self.bounds_lbl, "success")
                self.bounds_lbl.setVisible(True)
        else:
            self.bounds_lbl.setVisible(False)

        if self.compiled_preview_lbl is not None:
            compiled = compile_animation_description(clip, npc_id=self._npc_slug)
            if compiled is not None:
                key, val, _ = compiled
                sleep_note = ""
                if key.lower().endswith("_sleep") and len(clip.expanded_intro_frames()) > 1:
                    sleep_note = "\n⚠ Note: Stardew *_sleep animations require a single integer in Enter (Part 0)."
                self.compiled_preview_lbl.setText(f'Data/animationDescriptions:\n"{key}": "{val}"{sleep_note}')
            else:
                self.compiled_preview_lbl.setText("Add at least one frame to preview Data/animationDescriptions output.")

    def _on_accept(self) -> None:
        self._result_clip = self._build_current_clip()
        self.accept()

    def result_clip(self) -> AnimationClip | None:
        return self._result_clip


class DailyRulesRoster(QWidget):
    """Grouped Stardew priority-ordered ScheduleRule list with quick category filters & live winner dot."""

    ruleSelected = Signal(str)
    addRuleRequested = Signal(str)
    duplicateRuleRequested = Signal(str)
    deleteRuleRequested = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAccessibleName("Daily and conditional routine rules roster")
        self._loading = False
        self._selected_rule_id = ""
        self._winning_rule_id = ""
        self._active_filter = "all"
        self._last_pack: RoutinePack = RoutinePack()
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(5)

        head = QHBoxLayout()
        head.setContentsMargins(2, 0, 2, 0)
        head.setSpacing(4)
        head.addWidget(label("Schedules", "fieldLabel"), 1)

        self.add_btn = QToolButton()
        self.add_btn.setText("+ Add ▾")
        self.add_btn.setObjectName("painterToggle")
        self.add_btn.setStyleSheet(
            "QToolButton#painterToggle { padding: 2px 7px; }"
            "QToolButton#painterToggle::menu-indicator { image: none; width: 0px; }"
        )
        self.add_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.add_btn.setAccessibleName("Add new schedule rule")
        menu = QMenu(self.add_btn)
        for caption, kind in _QUICK_ADD_PRESETS:
            menu.addAction(caption, lambda k=kind: self.addRuleRequested.emit(k))
        self.add_btn.setMenu(menu)
        head.addWidget(self.add_btn)

        self.dup_btn = QToolButton()
        self.dup_btn.setText("Dup")
        self.dup_btn.setObjectName("painterToggle")
        self.dup_btn.setStyleSheet("QToolButton#painterToggle { padding: 2px 6px; }")
        self.dup_btn.setToolTip("Duplicate selected schedule")
        self.dup_btn.setAccessibleName("Duplicate selected rule")
        self.dup_btn.clicked.connect(lambda: self.duplicateRuleRequested.emit(self._selected_rule_id))
        head.addWidget(self.dup_btn)

        self.del_btn = QToolButton()
        self.del_btn.setText("×")
        self.del_btn.setObjectName("painterToggle")
        self.del_btn.setStyleSheet("QToolButton#painterToggle { padding: 2px 6px; }")
        self.del_btn.setToolTip("Delete selected schedule")
        self.del_btn.setAccessibleName("Delete selected rule")
        self.del_btn.clicked.connect(lambda: self.deleteRuleRequested.emit(self._selected_rule_id))
        head.addWidget(self.del_btn)
        root.addLayout(head)

        # Clean quick-filter bar so 20+ rule rosters stay effortless to navigate
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 0, 0, 0)
        filter_row.setSpacing(3)
        self._filter_group = QButtonGroup(self)
        self._filter_btns: dict[str, QToolButton] = {}
        for fkey, fcap, _groups in _ROSTER_FILTERS:
            fb = QToolButton()
            fb.setText(fcap)
            fb.setCheckable(True)
            fb.setChecked(fkey == "all")
            fb.setObjectName("painterToggle")
            fb.setMinimumWidth(0)
            fb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            fb.setStyleSheet(
                "QToolButton#painterToggle { min-height: 18px; max-height: 22px; padding: 1px 3px; font-size: 11px; }"
            )
            fb.clicked.connect(lambda _=False, k=fkey: self._set_filter(k))
            self._filter_group.addButton(fb)
            self._filter_btns[fkey] = fb
            filter_row.addWidget(fb, 1)
        root.addLayout(filter_row)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setIndentation(8)
        self.tree.setUniformRowHeights(False)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tree.setAccessibleName("Grouped routine rules list")
        self.tree.currentItemChanged.connect(self._on_current_changed)
        root.addWidget(self.tree, 1)

    def _set_filter(self, filter_key: str) -> None:
        self._active_filter = filter_key
        self.load_rules(
            self._last_pack,
            selected_rule_id=self._selected_rule_id,
            winning_rule_id=self._winning_rule_id,
        )

    def load_rules(
        self,
        pack: RoutinePack,
        *,
        selected_rule_id: str = "",
        winning_rule_id: str = "",
    ) -> None:
        self._loading = True
        self._last_pack = pack
        self._selected_rule_id = selected_rule_id
        self._winning_rule_id = winning_rule_id
        allowed_groups = next((g for k, _c, g in _ROSTER_FILTERS if k == self._active_filter), None)

        try:
            with QSignalBlocker(self.tree):
                self.tree.clear()
                grouped: dict[str, list[ScheduleRule]] = {key: [] for key, _ in RULE_GROUPS}
                for rule in pack.rules:
                    grouped.setdefault(rule_group_name(rule), []).append(rule)

                selected_item: QTreeWidgetItem | None = None
                for group_key, group_title in RULE_GROUPS:
                    if allowed_groups is not None and group_key not in allowed_groups:
                        continue
                    rules = sorted(
                        grouped.get(group_key, ()),
                        key=lambda r: (r.priority_tier(), r.resolved_schedule_key().casefold(), r.name.casefold()),
                    )
                    if not rules:
                        continue
                    header = QTreeWidgetItem([f"{group_title.upper()} ({len(rules)})"])
                    header.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    hfont = QFont(self.tree.font())
                    hfont.setBold(True)
                    hfont.setPointSize(max(8, hfont.pointSize() - 1))
                    header.setFont(0, hfont)
                    header.setForeground(0, QBrush(QColor(COLORS["muted"])))
                    self.tree.addTopLevelItem(header)

                    for rule in rules:
                        is_winner = rule.id == winning_rule_id
                        key = rule.resolved_schedule_key()
                        dot = "● " if is_winner else ("○ " if rule.enabled else "◌ ")
                        if rule.goto_target and not rule.stops:
                            target_rule = pack.rule_by_key(rule.goto_target)
                            target_label = (
                                target_rule.name
                                if (target_rule is not None and target_rule.name)
                                else rule.goto_target.replace("_", " ").title()
                            )
                            subtitle = f"Jumps to {target_label}"
                        else:
                            n_stops = len(rule.stops)
                            n_anims = sum(1 for s in rule.stops if s.behavior_kind == "animation")
                            anim_tag = f" · {n_anims} anim" if n_anims else ""
                            subtitle = f"{n_stops} stop{'s' if n_stops != 1 else ''}{anim_tag}"
                        title = rule.name or human_rule_summary(rule)
                        display = f"{dot}{title}\n   {subtitle}"
                        item = QTreeWidgetItem([display])
                        item.setData(0, Qt.ItemDataRole.UserRole, rule.id)
                        item.setToolTip(
                            0,
                            f"{title}\nSchedule key: {key or '(Conditional)'}\n"
                            + ("Active winner in Day Simulator" if is_winner else ("Enabled" if rule.enabled else "Disabled")),
                        )
                        if is_winner:
                            item.setForeground(0, QBrush(QColor(COLORS["success"])))
                            wfont = QFont(self.tree.font())
                            wfont.setBold(True)
                            item.setFont(0, wfont)
                        elif not rule.enabled:
                            item.setForeground(0, QBrush(QColor(COLORS["disabled"])))
                        header.addChild(item)
                        if rule.id == selected_rule_id:
                            selected_item = item
                    header.setExpanded(True)

                if selected_item is not None:
                    self.tree.setCurrentItem(selected_item)

            has_sel = bool(selected_rule_id and pack.get_rule(selected_rule_id) is not None)
            self.dup_btn.setEnabled(has_sel)
            self.del_btn.setEnabled(has_sel)
        finally:
            self._loading = False

    def _on_current_changed(self, current: QTreeWidgetItem | None, _previous: QTreeWidgetItem | None) -> None:
        if self._loading or current is None:
            return
        rule_id = current.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(rule_id, str) and rule_id:
            self._selected_rule_id = rule_id
            self.dup_btn.setEnabled(True)
            self.del_btn.setEnabled(True)
            self.ruleSelected.emit(rule_id)


class StopTimelineStrip(QFrame):
    """Horizontal visual stop storyboard directly below StageCanvas in Daily mode."""

    stopSelected = Signal(int)
    addStopRequested = Signal()
    addBedRequested = Signal()
    duplicateStopRequested = Signal()
    deleteStopRequested = Signal()
    gotoTargetClicked = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("stopTimelineStrip")
        self.setFixedHeight(96)
        self.setAccessibleName("Schedule stop timeline strip")
        self._buttons: list[QToolButton] = []
        self._build_ui()

    def _build_ui(self) -> None:
        self.setStyleSheet(
            f"QFrame#stopTimelineStrip {{ background: {COLORS['paper']}; border-top: 1px solid {COLORS['rule']}; }}"
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(4)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(4)
        self.rule_caption = label("Stops", "fieldLabel")
        self.rule_caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bar.addWidget(self.rule_caption, 1)

        self.goto_jump_btn = QToolButton()
        self.goto_jump_btn.setObjectName("painterToggle")
        self.goto_jump_btn.setVisible(False)
        self.goto_jump_btn.clicked.connect(self._on_goto_clicked)
        bar.addWidget(self.goto_jump_btn)

        self.add_stop_btn = QToolButton()
        self.add_stop_btn.setText("+ Add stop")
        self.add_stop_btn.setObjectName("painterToggle")
        self.add_stop_btn.setAccessibleName("Add new schedule stop")
        self.add_stop_btn.clicked.connect(self.addStopRequested.emit)
        bar.addWidget(self.add_stop_btn)

        self.add_bed_btn = QToolButton()
        self.add_bed_btn.setText("+ Bed")
        self.add_bed_btn.setObjectName("painterToggle")
        self.add_bed_btn.setToolTip("Append a Bed return-home stop")
        self.add_bed_btn.setAccessibleName("Append Bed stop")
        self.add_bed_btn.clicked.connect(self.addBedRequested.emit)
        bar.addWidget(self.add_bed_btn)

        self.dup_stop_btn = QToolButton()
        self.dup_stop_btn.setText("Duplicate")
        self.dup_stop_btn.setObjectName("painterToggle")
        self.dup_stop_btn.setAccessibleName("Duplicate selected stop")
        self.dup_stop_btn.clicked.connect(self.duplicateStopRequested.emit)
        bar.addWidget(self.dup_stop_btn)

        self.del_stop_btn = QToolButton()
        self.del_stop_btn.setText("Delete")
        self.del_stop_btn.setObjectName("painterToggle")
        self.del_stop_btn.setAccessibleName("Delete selected stop")
        self.del_stop_btn.clicked.connect(self.deleteStopRequested.emit)
        bar.addWidget(self.del_stop_btn)
        root.addLayout(bar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setFixedHeight(58)

        self.cards_host = QWidget()
        self.cards_layout = QHBoxLayout(self.cards_host)
        self.cards_layout.setContentsMargins(0, 2, 0, 2)
        self.cards_layout.setSpacing(6)
        self.cards_layout.addStretch(1)
        self.scroll.setWidget(self.cards_host)
        root.addWidget(self.scroll)

        self._goto_target = ""

    def _on_goto_clicked(self) -> None:
        if self._goto_target:
            self.gotoTargetClicked.emit(self._goto_target)

    def load_rule(
        self,
        rule: ScheduleRule | None,
        *,
        selected_stop_index: int = -1,
        active_sim_stop_index: int = -1,
    ) -> None:
        _clear_layout(self.cards_layout)
        self._buttons.clear()

        if rule is None:
            self.rule_caption.setText("Select or create a schedule")
            self.goto_jump_btn.setVisible(False)
            for b in (self.add_stop_btn, self.add_bed_btn, self.dup_stop_btn, self.del_stop_btn):
                b.setEnabled(False)
            self.cards_layout.addWidget(label("No schedule selected.", "muted"))
            self.cards_layout.addStretch(1)
            return

        key = rule.resolved_schedule_key()
        count_label = f"{rule.name or key} · {len(rule.stops)} stop{'s' if len(rule.stops) != 1 else ''}"
        self.rule_caption.setText(count_label)
        self.rule_caption.setToolTip(f"{count_label} (key: {key or 'conditional'})")
        self._goto_target = rule.goto_target.strip()
        self.goto_jump_btn.setVisible(bool(self._goto_target))
        if self._goto_target:
            self.goto_jump_btn.setText(_qt_escape(f"Jumps to {self._goto_target} →"))

        self.add_stop_btn.setEnabled(len(rule.stops) < 100)
        has_bed = bool(rule.stops) and (rule.stops[-1].stop_kind == "bed" or rule.stops[-1].location.casefold() == "bed")
        self.add_bed_btn.setEnabled(len(rule.stops) < 100 and not has_bed)
        valid_sel = 0 <= selected_stop_index < len(rule.stops)
        self.dup_stop_btn.setEnabled(valid_sel and len(rule.stops) < 100)
        self.del_stop_btn.setEnabled(valid_sel)

        if not rule.stops:
            hint = f"Jumps directly to {self._goto_target}" if self._goto_target else "No stops yet — click + Add stop."
            self.cards_layout.addWidget(label(hint, "muted"))
            self.cards_layout.addStretch(1)
            return

        for idx, stop in enumerate(rule.stops):
            btn = QToolButton()
            btn.setCheckable(True)
            btn.setChecked(idx == selected_stop_index)
            btn.setObjectName("painterToggle")
            btn.setFixedHeight(48)

            t_str = format_clock_time(stop.time, time_mode=stop.time_mode).replace(" (next day)", "+")
            is_bed = stop.stop_kind == "bed" or stop.location.casefold() == "bed"
            place = "Bed" if is_bed else (location_name(stop.location) or stop.location or "Same map")
            if len(place) > 15:
                place = place[:14] + "…"
            tags: list[str] = []
            if stop.behavior_kind == "square":
                tags.append(f"{stop.square_w}×{stop.square_h}")
            elif stop.behavior_kind == "animation":
                tags.append("Anim")
            elif stop.behavior_kind == "island_attire":
                tags.append("Beach")
            if stop.dialogue_text.strip():
                tags.append("Line")
            tag_str = (" · " + " · ".join(tags)) if tags else ""
            sim_dot = "● " if idx == active_sim_stop_index else ""
            raw_card_text = f"{sim_dot}{idx + 1}. {t_str}\n{place}{tag_str}"
            btn.setText(_qt_escape(raw_card_text))
            fm = btn.fontMetrics()
            max_line_w = max(fm.horizontalAdvance(line) for line in raw_card_text.split("\n"))
            btn.setMinimumWidth(max(120, max_line_w + 24))
            btn.setAccessibleName(f"Stop {idx + 1}: {t_str} at {place}")
            btn.clicked.connect(lambda _=False, i=idx: self.stopSelected.emit(i))
            self._buttons.append(btn)
            self.cards_layout.addWidget(btn)

        self.cards_layout.addStretch(1)


class DailyInspector(QWidget):
    """Clean 2-tab right-hand inspector: [Stop] (place, visual pose/anim studio, dialogue) & [Rule] (triggers & flow)."""

    ruleUpdated = Signal(object)              # ScheduleRule
    stopUpdated = Signal(int, object)         # (stop_index, ScheduleStop)
    assetsUpdated = Signal(object)            # EventAssetPack
    animPreviewToggled = Signal(bool, object) # (playing, AnimationClip | None)
    dialoguePreviewToggled = Signal(bool, str)
    openSpritesRequested = Signal(int, str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAccessibleName("Stop and Rule inspector")
        self.setMinimumWidth(0)

        self._loading = False
        self._pack: RoutinePack = RoutinePack()
        self._rule: ScheduleRule | None = None
        self._stop_index: int = -1
        self._assets: EventAssetPack = EventAssetPack()
        self._outfit_frame_counts: dict[str, int] = {}
        self._sprite_image: Image.Image | None = None
        self._sprite_path: Path | None = None
        self._project_root: Path | None = None
        self._game_root: Path | None = None
        self._npc_slug: str = "npc"
        self._sim_resolved_stops: tuple[ResolvedStop, ...] = ()
        self._gate_rows: list[tuple[QWidget, QLineEdit, QSpinBox]] = []
        self._stop_animation_key: str = ""
        self._bad_outfit_target: tuple[int, str] = (0, "default")

        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Crisp pinned top header: [Stop] | [Rule] segmented bar + rule key badge
        header = QFrame()
        header.setObjectName("inspectorTabBar")
        header.setFixedHeight(36)
        header.setStyleSheet(
            f"QFrame#inspectorTabBar {{ background: {COLORS['highlight']}; border-bottom: 1px solid {COLORS['rule']}; }}"
            "QFrame#inspectorTabBar QToolButton#painterToggle { min-height: 22px; max-height: 26px; padding: 2px 10px; }"
        )
        hl = QHBoxLayout(header)
        hl.setContentsMargins(8, 4, 8, 4)
        hl.setSpacing(5)

        self._tab_group = QButtonGroup(self)
        self.stop_tab_btn = QToolButton()
        self.stop_tab_btn.setText("Stop")
        self.stop_tab_btn.setCheckable(True)
        self.stop_tab_btn.setChecked(True)
        self.stop_tab_btn.setObjectName("painterToggle")
        self.stop_tab_btn.setAccessibleName("Inspect selected stop")
        self.stop_tab_btn.clicked.connect(lambda: self.select_tab("stop"))
        self.rule_tab_btn = QToolButton()
        self.rule_tab_btn.setText("Rule")
        self.rule_tab_btn.setCheckable(True)
        self.rule_tab_btn.setObjectName("painterToggle")
        self.rule_tab_btn.setAccessibleName("Inspect schedule rule conditions")
        self.rule_tab_btn.clicked.connect(lambda: self.select_tab("rule"))
        self._tab_group.addButton(self.stop_tab_btn)
        self._tab_group.addButton(self.rule_tab_btn)
        hl.addWidget(self.stop_tab_btn)
        hl.addWidget(self.rule_tab_btn)
        hl.addStretch(1)

        self.rule_key_badge = label("spring", "badge")
        self.rule_key_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.rule_key_badge.setMaximumWidth(120)
        hl.addWidget(self.rule_key_badge)
        outer.addWidget(header)

        self.tab_stack = QStackedWidget()
        self.tab_stack.setMinimumWidth(0)
        outer.addWidget(self.tab_stack, 1)

        # Page 0: Stop Inspector (Scrollable)
        self.stop_scroll = QScrollArea()
        self.stop_scroll.setWidgetResizable(True)
        self.stop_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.stop_scroll.setWidget(self._build_stop_page())
        self.tab_stack.addWidget(self.stop_scroll)

        # Page 1: Rule Inspector (Scrollable)
        self.rule_scroll = QScrollArea()
        self.rule_scroll.setWidgetResizable(True)
        self.rule_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.rule_scroll.setWidget(self._build_rule_page())
        self.tab_stack.addWidget(self.rule_scroll)

    def select_tab(self, tab: str) -> None:
        idx = 1 if tab == "rule" else 0
        self.tab_stack.setCurrentIndex(idx)
        with QSignalBlocker(self.stop_tab_btn), QSignalBlocker(self.rule_tab_btn):
            self.stop_tab_btn.setChecked(idx == 0)
            self.rule_tab_btn.setChecked(idx == 1)

    def active_tab(self) -> str:
        return "rule" if self.tab_stack.currentIndex() == 1 else "stop"

    def _build_stop_page(self) -> QWidget:
        host = QWidget()
        host.setMinimumWidth(0)
        root = QVBoxLayout(host)
        root.setContentsMargins(8, 8, 8, 14)
        root.setSpacing(10)

        # Subtle rule context strip so user always knows which rule this stop belongs to
        ctx = QFrame()
        ctx.setObjectName("statTile")
        ctx_row = QHBoxLayout(ctx)
        ctx_row.setContentsMargins(8, 5, 8, 5)
        ctx_row.setSpacing(6)
        self.stop_ctx_rule_lbl = label("Spring everyday", "muted")
        self.stop_ctx_rule_lbl.setMinimumWidth(0)
        ctx_row.addWidget(self.stop_ctx_rule_lbl, 1)
        edit_rule_btn = QToolButton()
        edit_rule_btn.setText("Edit Rule →")
        edit_rule_btn.setObjectName("painterToggle")
        edit_rule_btn.setStyleSheet("QToolButton#painterToggle { min-height: 18px; padding: 1px 6px; font-size: 11px; }")
        edit_rule_btn.clicked.connect(lambda: self.select_tab("rule"))
        ctx_row.addWidget(edit_rule_btn)
        root.addWidget(ctx)

        self.stop_card = QWidget()
        self.stop_card.setMinimumWidth(0)
        sl = QVBoxLayout(self.stop_card)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(10)

        # --- Card 1: Timing & Place ---
        place_card = QFrame()
        place_card.setObjectName("card")
        place_card.setMinimumWidth(0)
        pcl = QVBoxLayout(place_card)
        pcl.setContentsMargins(10, 8, 10, 10)
        pcl.setSpacing(7)

        stop_head = QHBoxLayout()
        self.stop_title_lbl = label("Stop 1", "sectionTitle")
        stop_head.addWidget(self.stop_title_lbl, 1)
        self.stop_bed_chk = QCheckBox("Bed stop")
        self.stop_bed_chk.setToolTip("Send this character to bed automatically (no tile or facing needed)")
        self.stop_bed_chk.setAccessibleName("Bed stop toggle")
        self.stop_bed_chk.toggled.connect(self._on_bed_toggled)
        stop_head.addWidget(self.stop_bed_chk)
        pcl.addLayout(stop_head)

        time_grid = QGridLayout()
        time_grid.setSpacing(6)
        time_grid.setColumnStretch(1, 1)
        time_grid.addWidget(label("Time:", "fieldLabel"), 0, 0)
        self.clock_edit = ClockTimeEdit()
        self.clock_edit.timeChanged.connect(self._on_stop_edited)
        time_grid.addWidget(self.clock_edit, 0, 1)

        time_grid.addWidget(label("Mode:", "fieldLabel"), 1, 0)
        self.time_mode_combo = _shrinkable_combo(QComboBox())
        self.time_mode_combo.setAccessibleName("Stop timing mode")
        self.time_mode_combo.addItem("Leave at this time", "depart")
        self.time_mode_combo.addItem("Arrive by this time (a)", "arrive")
        self.time_mode_combo.addItem("Start of day (0)", "start_of_day")
        install_wheel_guard(self.time_mode_combo)
        self.time_mode_combo.currentIndexChanged.connect(self._on_time_mode_changed)
        time_grid.addWidget(self.time_mode_combo, 1, 1)
        pcl.addLayout(time_grid)

        self.arrive_hint_lbl = label("", "hint", True)
        self.arrive_hint_lbl.setMinimumWidth(0)
        self.arrive_hint_lbl.setVisible(False)
        pcl.addWidget(self.arrive_hint_lbl)

        self.place_box = QWidget()
        self.place_box.setMinimumWidth(0)
        pl = QVBoxLayout(self.place_box)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(6)

        pl.addWidget(label("Place (click map to move tile):", "fieldLabel"))
        self.map_selector = MapSelector("Town", compact=True)
        self.map_selector.setMinimumWidth(0)
        self.map_selector.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        _shrinkable_combo(self.map_selector.combo, 6)
        _shrinkable_edit(self.map_selector.custom)
        self.map_selector.changed.connect(self._on_stop_edited)
        pl.addWidget(self.map_selector)

        tile_row = QHBoxLayout()
        tile_row.setSpacing(6)
        tile_row.addWidget(label("X", "muted"))
        self.x_spin = _shrinkable_spin(QSpinBox(), 56)
        self.x_spin.setRange(0, 4095)
        self.x_spin.setAccessibleName("Stop tile X")
        install_wheel_guard(self.x_spin)
        self.x_spin.valueChanged.connect(self._on_stop_edited)
        tile_row.addWidget(self.x_spin, 1)

        tile_row.addWidget(label("Y", "muted"))
        self.y_spin = _shrinkable_spin(QSpinBox(), 56)
        self.y_spin.setRange(0, 4095)
        self.y_spin.setAccessibleName("Stop tile Y")
        install_wheel_guard(self.y_spin)
        self.y_spin.valueChanged.connect(self._on_stop_edited)
        tile_row.addWidget(self.y_spin, 1)
        pl.addLayout(tile_row)

        facing_row = QHBoxLayout()
        facing_row.setSpacing(4)
        facing_row.addWidget(label("Facing:", "muted"))
        self.facing_group = QButtonGroup(self)
        self.facing_btns: dict[str, QToolButton] = {}
        for key, arrow, fname in _FACING_BUTTONS:
            fb = QToolButton()
            fb.setText(arrow)
            fb.setCheckable(True)
            fb.setFixedSize(34, 26)
            fb.setObjectName("painterToggle")
            fb.setToolTip(f"Face {fname}")
            fb.setAccessibleName(f"Stop facing {fname}")
            fb.clicked.connect(lambda _=False, f=key: self._on_facing_clicked(f))
            self.facing_group.addButton(fb)
            self.facing_btns[key] = fb
            facing_row.addWidget(fb)
        facing_row.addStretch(1)
        pl.addLayout(facing_row)
        pcl.addWidget(self.place_box)

        self.bed_note_lbl = label(
            "Bed stop: automatically resolves to Home bed when single, or BusStop → Farmhouse when married.",
            "hint",
            True,
        )
        self.bed_note_lbl.setMinimumWidth(0)
        self.bed_note_lbl.setVisible(False)
        pcl.addWidget(self.bed_note_lbl)
        sl.addWidget(place_card)

        # --- Card 2: Pose, Animation & Special Sprites ---
        beh_card = QFrame()
        beh_card.setObjectName("card")
        beh_card.setMinimumWidth(0)
        bcl = QVBoxLayout(beh_card)
        bcl.setContentsMargins(10, 8, 10, 10)
        bcl.setSpacing(7)
        bcl.addWidget(label("Behavior, Animation & Outfit", "fieldLabel"))

        beh_grid = QGridLayout()
        beh_grid.setContentsMargins(0, 0, 0, 0)
        beh_grid.setSpacing(4)
        beh_grid.setColumnStretch(0, 1)
        beh_grid.setColumnStretch(1, 1)
        self.behavior_group = QButtonGroup(self)
        self.behavior_btns: dict[str, QToolButton] = {}
        for idx_b, (key, caption) in enumerate((
            ("stand", "Stand Idle"),
            ("square", "Wander Box"),
            ("animation", "Play Animation"),
            ("island_attire", "Beach Outfit"),
        )):
            bb = QToolButton()
            bb.setText(caption)
            bb.setCheckable(True)
            bb.setObjectName("painterToggle")
            bb.setMinimumWidth(0)
            bb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            bb.setAccessibleName(f"Stop behavior {caption}")
            bb.clicked.connect(lambda _=False, k=key: self._on_behavior_clicked(k))
            self.behavior_group.addButton(bb)
            self.behavior_btns[key] = bb
            beh_grid.addWidget(bb, idx_b // 2, idx_b % 2)
        bcl.addLayout(beh_grid)

        # Sub-panel: Wander Box
        self.square_frame = QFrame()
        self.square_frame.setObjectName("statTile")
        self.square_frame.setMinimumWidth(0)
        sq_lay = QGridLayout(self.square_frame)
        sq_lay.setContentsMargins(8, 6, 8, 6)
        sq_lay.setSpacing(6)
        sq_lay.setColumnStretch(1, 1)
        sq_lay.setColumnStretch(3, 1)
        sq_lay.addWidget(label("W:", "muted"), 0, 0)
        self.sq_w_spin = _shrinkable_spin(QSpinBox(), 48)
        self.sq_w_spin.setRange(1, 30)
        self.sq_w_spin.setValue(3)
        self.sq_w_spin.setAccessibleName("Wander box width in tiles")
        install_wheel_guard(self.sq_w_spin)
        self.sq_w_spin.valueChanged.connect(self._on_stop_edited)
        sq_lay.addWidget(self.sq_w_spin, 0, 1)
        sq_lay.addWidget(label("H:", "muted"), 0, 2)
        self.sq_h_spin = _shrinkable_spin(QSpinBox(), 48)
        self.sq_h_spin.setRange(1, 30)
        self.sq_h_spin.setValue(3)
        self.sq_h_spin.setAccessibleName("Wander box height in tiles")
        install_wheel_guard(self.sq_h_spin)
        self.sq_h_spin.valueChanged.connect(self._on_stop_edited)
        sq_lay.addWidget(self.sq_h_spin, 0, 3)
        sq_lay.addWidget(label("Pause facing:", "muted"), 1, 0)
        self.sq_facing_combo = _shrinkable_combo(QComboBox(), 6)
        self.sq_facing_combo.setAccessibleName("Optional wander box facing")
        self.sq_facing_combo.addItem("Random / Any", "")
        for f in FACINGS:
            self.sq_facing_combo.addItem(f.title(), f)
        install_wheel_guard(self.sq_facing_combo)
        self.sq_facing_combo.currentIndexChanged.connect(self._on_stop_edited)
        sq_lay.addWidget(self.sq_facing_combo, 1, 1, 1, 3)
        self.square_frame.setVisible(False)
        bcl.addWidget(self.square_frame)

        # Sub-panel: Play Animation (Live Sprite Thumbnail + Quick Pose Strip + Animation Studio!)
        self.anim_frame = QFrame()
        self.anim_frame.setObjectName("statTile")
        self.anim_frame.setMinimumWidth(0)
        al = QVBoxLayout(self.anim_frame)
        al.setContentsMargins(8, 8, 8, 8)
        al.setSpacing(7)

        top_anim = QHBoxLayout()
        top_anim.setSpacing(8)
        self.anim_preview = AnimatedSpritePreview(width_px=72, height_px=88)
        top_anim.addWidget(self.anim_preview, 0, Qt.AlignmentFlag.AlignTop)

        anim_ctrl = QVBoxLayout()
        anim_ctrl.setContentsMargins(0, 0, 0, 0)
        anim_ctrl.setSpacing(5)

        self.clip_combo = _shrinkable_combo(QComboBox())
        self.clip_combo.setAccessibleName("Saved animation clip")
        install_wheel_guard(self.clip_combo)
        self.clip_combo.currentIndexChanged.connect(self._on_clip_combo_changed)
        anim_ctrl.addWidget(self.clip_combo)

        anim_btns = QHBoxLayout()
        anim_btns.setSpacing(4)
        self.pick_anim_btn = QToolButton()
        self.pick_anim_btn.setText("Edit Anim…")
        self.pick_anim_btn.setObjectName("painterToggle")
        self.pick_anim_btn.setMinimumWidth(0)
        self.pick_anim_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.pick_anim_btn.setAccessibleName("Open Schedule Animation Studio dialog")
        self.pick_anim_btn.clicked.connect(self._open_anim_dialog)
        anim_btns.addWidget(self.pick_anim_btn, 1)

        self.play_on_map_btn = QToolButton()
        self.play_on_map_btn.setText("▶ Map")
        self.play_on_map_btn.setCheckable(True)
        self.play_on_map_btn.setObjectName("painterToggle")
        self.play_on_map_btn.setToolTip("Play this animation live on the map canvas")
        self.play_on_map_btn.setAccessibleName("Preview selected animation on the map canvas")
        self.play_on_map_btn.toggled.connect(self._on_play_on_map_toggled)
        anim_btns.addWidget(self.play_on_map_btn)
        anim_ctrl.addLayout(anim_btns)

        self.anim_meta_summary = label("Select or build a 3-phase animation clip.", "hint", True)
        self.anim_meta_summary.setMinimumWidth(0)
        anim_ctrl.addWidget(self.anim_meta_summary)
        top_anim.addLayout(anim_ctrl, 1)
        al.addLayout(top_anim)

        # 1-Click Quick Pose Strip from the character's sprite sheet!
        self.quick_pose_strip = QuickPoseStrip(title="1-click quick pose (creates or switches clip):")
        self.quick_pose_strip.frameChosen.connect(self._on_quick_pose_chosen)
        al.addWidget(self.quick_pose_strip)

        bounds_row = QHBoxLayout()
        bounds_row.setSpacing(6)
        self.outfit_bounds_badge = label("", "badge", True)
        self.outfit_bounds_badge.setMinimumWidth(0)
        self.outfit_bounds_badge.setVisible(False)
        bounds_row.addWidget(self.outfit_bounds_badge, 1)

        self.fix_sprites_btn = QToolButton()
        self.fix_sprites_btn.setText("Paint / Fix Sprites")
        self.fix_sprites_btn.setObjectName("painterToggle")
        self.fix_sprites_btn.setVisible(False)
        self.fix_sprites_btn.clicked.connect(self._on_open_sprites_clicked)
        bounds_row.addWidget(self.fix_sprites_btn)
        al.addLayout(bounds_row)

        self.anim_frame.setVisible(False)
        bcl.addWidget(self.anim_frame)

        # Sub-panel: Beach Outfit
        self.attire_frame = QFrame()
        self.attire_frame.setObjectName("statTile")
        self.attire_frame.setMinimumWidth(0)
        atl = QVBoxLayout(self.attire_frame)
        atl.setContentsMargins(8, 6, 8, 6)
        atl.setSpacing(4)
        atl.addWidget(label("Outfit toggle command:", "muted"))
        self.attire_combo = _shrinkable_combo(QComboBox())
        self.attire_combo.setAccessibleName("Island attire switch")
        self.attire_combo.addItem("Switch to Beach outfit (change_beach)", "change_beach")
        self.attire_combo.addItem("Return to Normal outfit (change_normal)", "change_normal")
        install_wheel_guard(self.attire_combo)
        self.attire_combo.currentIndexChanged.connect(self._on_stop_edited)
        atl.addWidget(self.attire_combo)
        self.attire_frame.setVisible(False)
        bcl.addWidget(self.attire_frame)
        sl.addWidget(beh_card)

        # --- Card 3: Stop Dialogue & Note ---
        dlg_card = QFrame()
        dlg_card.setObjectName("card")
        dlg_card.setMinimumWidth(0)
        dcl = QVBoxLayout(dlg_card)
        dcl.setContentsMargins(10, 8, 10, 10)
        dcl.setSpacing(6)

        dlg_head = QHBoxLayout()
        dlg_head.setSpacing(4)
        dlg_lbl = label("Dialogue at this stop (optional)", "fieldLabel", True)
        dlg_lbl.setMinimumWidth(0)
        dlg_head.addWidget(dlg_lbl, 1)
        self.preview_dlg_btn = QToolButton()
        self.preview_dlg_btn.setText("Preview Box")
        self.preview_dlg_btn.setCheckable(True)
        self.preview_dlg_btn.setObjectName("painterToggle")
        self.preview_dlg_btn.setAccessibleName("Preview stop dialogue in wood-framed Stardew dialogue box")
        self.preview_dlg_btn.toggled.connect(self._on_preview_dialogue_toggled)
        dlg_head.addWidget(self.preview_dlg_btn)
        dcl.addLayout(dlg_head)

        self.stop_dialogue_composer = CodecDialogueEdit(
            "What they say when spoken to at this stop…",
            height=68,
            accessible_name="Stop dialogue line",
        )
        self.stop_dialogue_edit = self.stop_dialogue_composer.editor
        self.emotion_bar = self.stop_dialogue_composer
        self.stop_dialogue_composer.canonicalChanged.connect(self._on_stop_dialogue_changed)
        dcl.addWidget(self.stop_dialogue_composer)

        note_row = QHBoxLayout()
        note_row.setSpacing(6)
        note_row.addWidget(label("Note:", "muted"))
        self.stop_note_edit = _shrinkable_edit(QLineEdit())
        self.stop_note_edit.setPlaceholderText("Author note (not exported)")
        self.stop_note_edit.setAccessibleName("Author note for stop")
        self.stop_note_edit.textChanged.connect(self._on_stop_edited)
        note_row.addWidget(self.stop_note_edit, 1)
        dcl.addLayout(note_row)
        sl.addWidget(dlg_card)

        root.addWidget(self.stop_card)

        self.empty_stop_card = QFrame()
        self.empty_stop_card.setObjectName("panel")
        self.empty_stop_card.setMinimumWidth(0)
        esl = QVBoxLayout(self.empty_stop_card)
        esl.setContentsMargins(12, 12, 12, 12)
        self.empty_stop_lbl = label(
            "Select a stop below the map (or click + Add stop) to edit its timing, place, animation, and dialogue.",
            "muted",
            True,
        )
        self.empty_stop_lbl.setMinimumWidth(0)
        esl.addWidget(self.empty_stop_lbl)
        self.empty_stop_card.setVisible(False)
        root.addWidget(self.empty_stop_card)

        root.addStretch(1)
        return host

    def _build_rule_page(self) -> QWidget:
        host = QWidget()
        host.setMinimumWidth(0)
        root = QVBoxLayout(host)
        root.setContentsMargins(8, 8, 8, 14)
        root.setSpacing(10)

        self.rule_card = QFrame()
        self.rule_card.setObjectName("card")
        self.rule_card.setMinimumWidth(0)
        rl = QVBoxLayout(self.rule_card)
        rl.setContentsMargins(10, 8, 10, 10)
        rl.setSpacing(7)

        rule_head = QHBoxLayout()
        rule_head.setSpacing(6)
        rule_head.addWidget(label("Schedule Rule", "sectionTitle"))
        self.rule_tier_badge = label("", "badge")
        rule_head.addWidget(self.rule_tier_badge)
        rule_head.addStretch(1)
        self.rule_enabled_chk = QCheckBox("Active")
        self.rule_enabled_chk.setAccessibleName("Rule enabled")
        self.rule_enabled_chk.toggled.connect(self._on_rule_edited)
        rule_head.addWidget(self.rule_enabled_chk)
        rl.addLayout(rule_head)

        name_row = QHBoxLayout()
        name_row.setSpacing(6)
        name_row.addWidget(label("Name:", "fieldLabel"))
        self.rule_name_edit = _shrinkable_edit(QLineEdit())
        self.rule_name_edit.setMaxLength(120)
        self.rule_name_edit.setPlaceholderText("Friendly name (e.g. Rainy Day)")
        self.rule_name_edit.setAccessibleName("Rule name")
        self.rule_name_edit.textChanged.connect(self._on_rule_edited)
        name_row.addWidget(self.rule_name_edit, 1)
        rl.addLayout(name_row)

        trig_row = QHBoxLayout()
        trig_row.setSpacing(6)
        trig_row.addWidget(label("When:", "fieldLabel"))
        self.trigger_combo = _shrinkable_combo(QComboBox())
        self.trigger_combo.setAccessibleName("Schedule rule trigger kind")
        for kind in RULE_TRIGGER_KINDS:
            self.trigger_combo.addItem(TRIGGER_LABELS.get(kind, kind), kind)
        install_wheel_guard(self.trigger_combo)
        self.trigger_combo.currentIndexChanged.connect(self._on_trigger_kind_changed)
        trig_row.addWidget(self.trigger_combo, 1)
        rl.addLayout(trig_row)

        self.trig_fields_host = QWidget()
        self.trig_fields_host.setMinimumWidth(0)
        tfl = QGridLayout(self.trig_fields_host)
        tfl.setContentsMargins(0, 2, 0, 2)
        tfl.setSpacing(6)
        tfl.setColumnStretch(1, 1)

        self.season_lbl = label("Season:", "muted")
        self.season_combo = _shrinkable_combo(QComboBox(), 6)
        self.season_combo.setAccessibleName("Rule season")
        for s in SEASONS:
            self.season_combo.addItem(s.title(), s)
        install_wheel_guard(self.season_combo)
        self.season_combo.currentIndexChanged.connect(self._on_rule_edited)
        tfl.addWidget(self.season_lbl, 0, 0)
        tfl.addWidget(self.season_combo, 0, 1)

        self.weekday_lbl = label("Weekday:", "muted")
        self.weekday_combo = _shrinkable_combo(QComboBox(), 6)
        self.weekday_combo.setAccessibleName("Rule weekday")
        for wd in WEEKDAYS:
            self.weekday_combo.addItem(WEEKDAY_NAMES[wd], wd)
        install_wheel_guard(self.weekday_combo)
        self.weekday_combo.currentIndexChanged.connect(self._on_rule_edited)
        tfl.addWidget(self.weekday_lbl, 1, 0)
        tfl.addWidget(self.weekday_combo, 1, 1)

        self.day_lbl = label("Day (1–28):", "muted")
        self.day_spin = _shrinkable_spin(QSpinBox())
        self.day_spin.setRange(1, 28)
        self.day_spin.setAccessibleName("Rule day of month")
        install_wheel_guard(self.day_spin)
        self.day_spin.valueChanged.connect(self._on_rule_edited)
        tfl.addWidget(self.day_lbl, 2, 0)
        tfl.addWidget(self.day_spin, 2, 1)

        self.hearts_lbl = label("Hearts:", "muted")
        self.hearts_spin = _shrinkable_spin(QSpinBox())
        self.hearts_spin.setRange(1, 14)
        self.hearts_spin.setSuffix(" ♥")
        self.hearts_spin.setAccessibleName("Rule minimum hearts")
        install_wheel_guard(self.hearts_spin)
        self.hearts_spin.valueChanged.connect(self._on_rule_edited)
        tfl.addWidget(self.hearts_lbl, 3, 0)
        tfl.addWidget(self.hearts_spin, 3, 1)

        self.rain_lbl = label("Rain type:", "muted")
        self.rain_combo = _shrinkable_combo(QComboBox())
        self.rain_combo.setAccessibleName("Rain schedule variant")
        self.rain_combo.addItem("Standard rainy day (rain)", "rain")
        self.rain_combo.addItem("Alternate rainy day (rain2)", "rain2")
        install_wheel_guard(self.rain_combo)
        self.rain_combo.currentIndexChanged.connect(self._on_rule_edited)
        tfl.addWidget(self.rain_lbl, 4, 0)
        tfl.addWidget(self.rain_combo, 4, 1)

        self.pf_lbl = label("Festival:", "muted")
        self.pf_combo = _shrinkable_combo(QComboBox())
        self.pf_combo.setEditable(True)
        self.pf_combo.setAccessibleName("Passive festival ID")
        for pf in PASSIVE_FESTIVAL_DEFS:
            self.pf_combo.addItem(f"{pf.name} ({pf.id})", pf.id)
        install_wheel_guard(self.pf_combo)
        self.pf_combo.currentIndexChanged.connect(self._on_rule_edited)
        self.pf_combo.editTextChanged.connect(self._on_rule_edited)
        self.pf_day_lbl = label("Day:", "muted")
        self.pf_day_combo = _shrinkable_combo(QComboBox(), 6)
        self.pf_day_combo.setAccessibleName("Passive festival day")
        self.pf_day_combo.addItem("All days", 0)
        self.pf_day_combo.addItem("Day 1", 1)
        self.pf_day_combo.addItem("Day 2", 2)
        self.pf_day_combo.addItem("Day 3", 3)
        install_wheel_guard(self.pf_day_combo)
        self.pf_day_combo.currentIndexChanged.connect(self._on_rule_edited)
        tfl.addWidget(self.pf_lbl, 5, 0)
        tfl.addWidget(self.pf_combo, 5, 1)
        tfl.addWidget(self.pf_day_lbl, 6, 0)
        tfl.addWidget(self.pf_day_combo, 6, 1)

        self.custom_key_lbl = label("Helper ID:", "muted")
        self.custom_key_edit = _shrinkable_edit(QLineEdit())
        self.custom_key_edit.setPlaceholderText("e.g. rainy_saloon")
        self.custom_key_edit.setAccessibleName("Named subroutine key")
        self.custom_key_edit.textChanged.connect(self._on_rule_edited)
        tfl.addWidget(self.custom_key_lbl, 7, 0)
        tfl.addWidget(self.custom_key_edit, 7, 1)

        self.trigger_info_lbl = label("", "hint", True)
        self.trigger_info_lbl.setMinimumWidth(0)
        tfl.addWidget(self.trigger_info_lbl, 8, 0, 1, 2)

        self.cp_frame = QFrame()
        self.cp_frame.setObjectName("statTile")
        self.cp_frame.setMinimumWidth(0)
        cpl = QGridLayout(self.cp_frame)
        cpl.setContentsMargins(8, 6, 8, 6)
        cpl.setSpacing(6)
        cpl.setColumnStretch(0, 1)
        cpl.setColumnStretch(1, 1)
        self.cp_season = _shrinkable_combo(QComboBox(), 5)
        self.cp_season.addItem("Any season", "any")
        for s in SEASONS:
            self.cp_season.addItem(s.title(), s)
        install_wheel_guard(self.cp_season)
        self.cp_weather = _shrinkable_combo(QComboBox(), 5)
        for cap, val in (("Any weather", "any"), ("Sunny", "sunny"), ("Rainy", "rainy"), ("Snowy", "snowy")):
            self.cp_weather.addItem(cap, val)
        install_wheel_guard(self.cp_weather)
        self.cp_weekday = _shrinkable_combo(QComboBox(), 5)
        self.cp_weekday.addItem("Any day", "any")
        for wd in WEEKDAYS:
            self.cp_weekday.addItem(WEEKDAY_NAMES[wd], wd)
        install_wheel_guard(self.cp_weekday)
        self.cp_rel = _shrinkable_combo(QComboBox(), 5)
        for cap, val in (("Any rel.", "any"), ("Unmarried", "unmarried"), ("Dating", "dating"), ("Married", "married")):
            self.cp_rel.addItem(cap, val)
        install_wheel_guard(self.cp_rel)
        self.cp_hearts = _shrinkable_spin(QSpinBox(), 56)
        self.cp_hearts.setRange(0, 14)
        self.cp_hearts.setPrefix("Min ")
        self.cp_hearts.setSuffix(" ♥")
        install_wheel_guard(self.cp_hearts)
        self.cp_event = _shrinkable_edit(QLineEdit())
        self.cp_event.setPlaceholderText("After event ID")
        for w in (self.cp_season, self.cp_weather, self.cp_weekday, self.cp_rel):
            w.currentIndexChanged.connect(self._on_rule_edited)
        self.cp_hearts.valueChanged.connect(self._on_rule_edited)
        self.cp_event.textChanged.connect(self._on_rule_edited)
        cpl.addWidget(self.cp_season, 0, 0)
        cpl.addWidget(self.cp_weather, 0, 1)
        cpl.addWidget(self.cp_weekday, 1, 0)
        cpl.addWidget(self.cp_rel, 1, 1)
        cpl.addWidget(self.cp_hearts, 2, 0)
        cpl.addWidget(self.cp_event, 2, 1)
        tfl.addWidget(self.cp_frame, 9, 0, 1, 2)

        rl.addWidget(self.trig_fields_host)

        # Collapsible Advanced Flow (MAIL / NOT friendship / GOTO)
        self.cond_toggle_btn = QToolButton()
        self.cond_toggle_btn.setText("▸ Advanced flow (MAIL / NOT / GOTO)")
        self.cond_toggle_btn.setCheckable(True)
        self.cond_toggle_btn.setChecked(False)
        self.cond_toggle_btn.setObjectName("painterToggle")
        self.cond_toggle_btn.setAccessibleName("Toggle advanced schedule conditions")
        self.cond_toggle_btn.toggled.connect(self._on_cond_toggled)
        rl.addWidget(self.cond_toggle_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self.cond_summary_badge = label("", "badge", True)
        self.cond_summary_badge.setMinimumWidth(0)
        self.cond_summary_badge.setVisible(False)
        rl.addWidget(self.cond_summary_badge, 0, Qt.AlignmentFlag.AlignLeft)

        self.cond_frame = QFrame()
        self.cond_frame.setObjectName("statTile")
        self.cond_frame.setMinimumWidth(0)
        self.cond_frame.setVisible(False)
        cfl = QVBoxLayout(self.cond_frame)
        cfl.setContentsMargins(8, 6, 8, 8)
        cfl.setSpacing(6)

        cfl.addWidget(label("Requires story/mail flag (MAIL):", "muted", True))
        self.mail_flag_edit = _shrinkable_edit(QLineEdit())
        self.mail_flag_edit.setPlaceholderText("e.g. ccCraftsRoom or jojaMember")
        self.mail_flag_edit.setAccessibleName("Requires story or mail flag")
        self.mail_flag_edit.textChanged.connect(self._on_rule_edited)
        cfl.addWidget(self.mail_flag_edit)

        cfl.addWidget(label("If flag missing, jump to (GOTO):", "muted", True))
        self.mail_else_combo = _shrinkable_combo(QComboBox())
        self.mail_else_combo.setEditable(True)
        self.mail_else_combo.setAccessibleName("Fallback schedule if story or mail flag is missing")
        install_wheel_guard(self.mail_else_combo)
        self.mail_else_combo.currentTextChanged.connect(self._on_rule_edited)
        cfl.addWidget(self.mail_else_combo)

        cfl.addWidget(label("Jump directly to schedule (GOTO):", "muted", True))
        self.goto_combo = _shrinkable_combo(QComboBox())
        self.goto_combo.setEditable(True)
        self.goto_combo.setAccessibleName("Jump directly to schedule target")
        install_wheel_guard(self.goto_combo)
        self.goto_combo.currentTextChanged.connect(self._on_rule_edited)
        cfl.addWidget(self.goto_combo)

        nf_head = QHBoxLayout()
        nf_head.setSpacing(4)
        nf_lbl = label("Skip if player reached hearts with:", "muted", True)
        nf_lbl.setMinimumWidth(0)
        nf_head.addWidget(nf_lbl, 1)
        self.add_gate_btn = QToolButton()
        self.add_gate_btn.setText("+ NPC")
        self.add_gate_btn.setObjectName("painterToggle")
        self.add_gate_btn.setAccessibleName("Add friendship skip gate")
        self.add_gate_btn.clicked.connect(self._add_friendship_gate)
        nf_head.addWidget(self.add_gate_btn)
        cfl.addLayout(nf_head)

        self.gates_layout = QVBoxLayout()
        self.gates_layout.setContentsMargins(0, 0, 0, 0)
        self.gates_layout.setSpacing(4)
        cfl.addLayout(self.gates_layout)

        rl.addWidget(self.cond_frame)
        root.addWidget(self.rule_card)
        root.addStretch(1)
        return host

    # === Public Context & State ===

    def set_extra_locations(self, locations: Mapping[str, str]) -> None:
        self.map_selector.set_extra_locations(dict(locations))

    def set_media_context(
        self,
        *,
        assets: EventAssetPack,
        outfit_frame_counts: Mapping[str, int] | None = None,
        sprite_image: Image.Image | None = None,
        sprite_path: Path | None = None,
        project_root: Path | None = None,
        game_root: Path | None = None,
        npc_slug: str = "npc",
        portrait_frames_list: list | None = None,
    ) -> None:
        self._assets = assets
        if outfit_frame_counts is not None:
            self._outfit_frame_counts = dict(outfit_frame_counts)
        self._sprite_image = sprite_image
        self._sprite_path = sprite_path
        self._project_root = project_root
        self._game_root = game_root
        self._npc_slug = npc_slug or "npc"
        self.anim_preview.set_sprite_sheet(sprite_image)
        self.quick_pose_strip.set_sprite_sheet(sprite_image)
        if portrait_frames_list is not None:
            self.emotion_bar.set_portraits(portrait_frames_list)
        self._rebuild_clip_combo()

    def load_selection(
        self,
        pack: RoutinePack,
        rule: ScheduleRule | None,
        stop_index: int,
        *,
        sim_result: DaySimulationResult | None = None,
    ) -> None:
        self._loading = True
        try:
            self._pack = pack
            self._rule = rule
            self._stop_index = stop_index if (rule is not None and 0 <= stop_index < len(rule.stops)) else -1
            self._sim_resolved_stops = (
                sim_result.resolved_stops
                if (sim_result is not None and sim_result.winning_rule is not None and rule is not None and sim_result.winning_rule.id == rule.id)
                else ()
            )

            self.rule_card.setVisible(rule is not None)
            if rule is None:
                self.stop_card.setVisible(False)
                self.empty_stop_card.setVisible(True)
                self.stop_ctx_rule_lbl.setText("No schedule selected")
                self.rule_key_badge.setText("—")
                self.empty_stop_lbl.setText("Add or select a routine rule to begin editing stops.")
                return

            self._populate_goto_combos(pack)
            self._load_rule_fields(rule)
            self._rebuild_clip_combo()

            self.stop_ctx_rule_lbl.setText(rule.name or human_rule_summary(rule))
            if self._stop_index >= 0:
                self.stop_card.setVisible(True)
                self.empty_stop_card.setVisible(False)
                self._load_stop_fields(rule.stops[self._stop_index], self._stop_index)
            else:
                self.stop_card.setVisible(False)
                self.empty_stop_card.setVisible(True)
                if rule.goto_target:
                    self.empty_stop_lbl.setText(
                        f"This rule jumps directly to '{rule.goto_target}'. Add stops only if you want to replace the jump."
                    )
                else:
                    self.empty_stop_lbl.setText("No stops in this rule yet. Click + Add stop below the map to place one.")
        finally:
            self._loading = False

    def set_play_on_map_active(self, active: bool) -> None:
        with QSignalBlocker(self.play_on_map_btn):
            self.play_on_map_btn.setChecked(active)
            self.play_on_map_btn.setText("■ Stop" if active else "▶ Map")

    def set_dialogue_preview_active(self, active: bool) -> None:
        with QSignalBlocker(self.preview_dlg_btn):
            self.preview_dlg_btn.setChecked(active)

    def focus_stop_field(self, field_tail: str) -> None:
        low = (field_tail or "").lower()
        if "goto" in low or "hearts" in low:
            self.select_tab("rule")
            if "goto" in low:
                self.cond_toggle_btn.setChecked(True)
                self.goto_combo.setFocus()
            else:
                self.hearts_spin.setFocus()
            return
        self.select_tab("stop")
        if "time" in low:
            self.clock_edit.edit.setFocus()
        elif "location" in low:
            self.map_selector.combo.setFocus()
        elif "animation" in low:
            self.clip_combo.setFocus()

    # === Internal Population ===

    def _populate_goto_combos(self, pack: RoutinePack) -> None:
        keys = sorted({r.resolved_schedule_key() for r in pack.rules if r.resolved_schedule_key()})
        options = ["", "season", "NO_SCHEDULE", *keys]
        for combo in (self.mail_else_combo, self.goto_combo):
            with QSignalBlocker(combo):
                combo.clear()
                for opt in options:
                    combo.addItem(opt)

    def _load_rule_fields(self, rule: ScheduleRule) -> None:
        key = rule.resolved_schedule_key()
        self.rule_key_badge.setText(key or "(CP When)")
        self.rule_tier_badge.setText(f"Priority Tier {rule.priority_tier()}")
        with QSignalBlocker(self.rule_enabled_chk):
            self.rule_enabled_chk.setChecked(rule.enabled)
        with QSignalBlocker(self.rule_name_edit):
            self.rule_name_edit.setText(rule.name)
        with QSignalBlocker(self.trigger_combo):
            self.trigger_combo.setCurrentIndex(max(0, self.trigger_combo.findData(rule.trigger_kind)))
        with QSignalBlocker(self.season_combo):
            self.season_combo.setCurrentIndex(max(0, self.season_combo.findData(rule.season)))
        with QSignalBlocker(self.weekday_combo):
            self.weekday_combo.setCurrentIndex(max(0, self.weekday_combo.findData(rule.weekday)))
        with QSignalBlocker(self.day_spin):
            self.day_spin.setValue(max(1, min(28, rule.day)))
        with QSignalBlocker(self.hearts_spin):
            self.hearts_spin.setValue(max(1, min(14, rule.hearts or 1)))
        with QSignalBlocker(self.rain_combo):
            self.rain_combo.setCurrentIndex(max(0, self.rain_combo.findData(rule.rain_variant)))
        with QSignalBlocker(self.pf_combo):
            pidx = self.pf_combo.findData(rule.passive_festival_id)
            if pidx >= 0:
                self.pf_combo.setCurrentIndex(pidx)
            else:
                self.pf_combo.setCurrentText(rule.passive_festival_id or "DesertFestival")
        with QSignalBlocker(self.pf_day_combo):
            self.pf_day_combo.setCurrentIndex(max(0, self.pf_day_combo.findData(rule.passive_festival_day)))
        with QSignalBlocker(self.custom_key_edit):
            self.custom_key_edit.setText(rule.custom_key)

        cp = rule.cp_conditions or {}
        with QSignalBlocker(self.cp_season):
            self.cp_season.setCurrentIndex(max(0, self.cp_season.findData(cp.get("season", "any"))))
        with QSignalBlocker(self.cp_weather):
            self.cp_weather.setCurrentIndex(max(0, self.cp_weather.findData(cp.get("weather", "any"))))
        with QSignalBlocker(self.cp_weekday):
            self.cp_weekday.setCurrentIndex(max(0, self.cp_weekday.findData(cp.get("weekday", "any"))))
        with QSignalBlocker(self.cp_rel):
            self.cp_rel.setCurrentIndex(max(0, self.cp_rel.findData(cp.get("relationship", "any"))))
        with QSignalBlocker(self.cp_hearts):
            self.cp_hearts.setValue(int(cp.get("min_hearts", 0) or 0))
        with QSignalBlocker(self.cp_event):
            self.cp_event.setText(str(cp.get("after_event_id", "") or ""))

        with QSignalBlocker(self.mail_flag_edit):
            self.mail_flag_edit.setText(rule.mail_flag)
        with QSignalBlocker(self.mail_else_combo):
            self.mail_else_combo.setCurrentText(rule.mail_else_goto)
        with QSignalBlocker(self.goto_combo):
            self.goto_combo.setCurrentText(rule.goto_target)

        self._rebuild_friendship_gates(rule.not_friendship)
        cond_count = self._active_condition_count(rule)
        has_conds = cond_count > 0
        self._update_cond_summary_badge(cond_count)
        with QSignalBlocker(self.cond_toggle_btn):
            self.cond_toggle_btn.setChecked(has_conds)
            self.cond_toggle_btn.setText(("▾ " if has_conds else "▸ ") + "Advanced flow (MAIL / NOT / GOTO)")
        self.cond_frame.setVisible(has_conds)
        self._sync_trigger_visibility(rule.trigger_kind)

    @staticmethod
    def _active_condition_count(rule: ScheduleRule) -> int:
        return (
            int(bool(rule.mail_flag.strip()))
            + int(bool(rule.mail_else_goto.strip()))
            + int(bool(rule.goto_target.strip()))
            + len(rule.not_friendship)
        )

    def _update_cond_summary_badge(self, count: int) -> None:
        if count > 0:
            self.cond_summary_badge.setText(f"{count} flow condition{'s' if count != 1 else ''} active")
            _set_tone(self.cond_summary_badge, "info")
            self.cond_summary_badge.setVisible(True)
            self.rule_tab_btn.setText(f"Rule ({count})")
        else:
            self.cond_summary_badge.setVisible(False)
            self.rule_tab_btn.setText("Rule")

    def _sync_trigger_visibility(self, kind: str) -> None:
        show_season = kind in ("season", "season_weekday", "season_weekday_hearts", "season_day", "marriage_season_day")
        show_weekday = kind in ("weekday", "season_weekday", "weekday_hearts", "season_weekday_hearts", "marriage_weekday")
        show_day = kind in ("day_of_month", "day_hearts", "season_day", "marriage_season_day")
        show_hearts = kind in ("weekday_hearts", "season_weekday_hearts", "day_hearts")
        show_rain = kind == "rain"
        show_pf = kind in ("passive_festival", "marriage_passive_festival")
        show_custom = kind == "named"
        show_cp = kind == "conditional_cp"

        for w, vis in (
            (self.season_lbl, show_season), (self.season_combo, show_season),
            (self.weekday_lbl, show_weekday), (self.weekday_combo, show_weekday),
            (self.day_lbl, show_day), (self.day_spin, show_day),
            (self.hearts_lbl, show_hearts), (self.hearts_spin, show_hearts),
            (self.rain_lbl, show_rain), (self.rain_combo, show_rain),
            (self.pf_lbl, show_pf), (self.pf_combo, show_pf),
            (self.pf_day_lbl, show_pf), (self.pf_day_combo, show_pf),
            (self.custom_key_lbl, show_custom), (self.custom_key_edit, show_custom),
            (self.cp_frame, show_cp),
        ):
            w.setVisible(vis)

        info_map = {
            "green_rain_y1": "Runs only on Green Rain in Year 1. Year 2+ falls through to rain or everyday rules.",
            "marriage_weekday": "Suppressed on rainy days — married spouses stay indoors on rainy weekdays.",
            "marriage_job": "Hardcoded in Stardew 1.6 to Penny, Maru, and Harvey; custom NPCs should use Married Weekday.",
            "default_fallback": "Used by Stardew as bed & location fallback; never selected directly by morning lookup.",
            "weekday_hearts": "Tip: Compiler auto-pairs adjacent heart parity (e.g. Fri_6 + Fri_7) to bypass Stardew's h -= 2 quirk.",
            "season_weekday_hearts": "Tip: Compiler auto-pairs adjacent heart parity to bypass Stardew's h -= 2 quirk.",
        }
        note = info_map.get(kind, "")
        self.trigger_info_lbl.setText(note)
        self.trigger_info_lbl.setVisible(bool(note))

    def _rebuild_friendship_gates(self, gates: tuple[FriendshipGate, ...]) -> None:
        _clear_layout(self.gates_layout)
        self._gate_rows.clear()
        for gate in gates:
            self._append_gate_row(gate.npc, gate.hearts)

    def _append_gate_row(self, npc: str, hearts: int) -> None:
        row_w = QWidget()
        row_w.setMinimumWidth(0)
        hl = QHBoxLayout(row_w)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(4)
        npc_edit = _shrinkable_edit(QLineEdit(npc))
        npc_edit.setPlaceholderText("NPC name (e.g. Sebastian)")
        npc_edit.textChanged.connect(self._on_rule_edited)
        hl.addWidget(npc_edit, 1)
        h_spin = QSpinBox()
        h_spin.setRange(1, 14)
        h_spin.setValue(max(1, min(14, hearts)))
        h_spin.setSuffix(" ♥")
        h_spin.setFixedWidth(60)
        install_wheel_guard(h_spin)
        h_spin.valueChanged.connect(self._on_rule_edited)
        hl.addWidget(h_spin)
        rm_btn = QToolButton()
        rm_btn.setText("×")
        rm_btn.setFixedWidth(24)
        rm_btn.setObjectName("painterToggle")
        rm_btn.clicked.connect(lambda _=False, w=row_w: self._remove_gate_row(w))
        hl.addWidget(rm_btn)
        self.gates_layout.addWidget(row_w)
        self._gate_rows.append((row_w, npc_edit, h_spin))

    def _add_friendship_gate(self) -> None:
        self._append_gate_row("Abigail", 6)
        self._on_rule_edited()

    def _remove_gate_row(self, row_w: QWidget) -> None:
        self._gate_rows = [item for item in self._gate_rows if item[0] is not row_w]
        row_w.hide()
        row_w.setParent(None)
        row_w.deleteLater()
        self._on_rule_edited()

    def _rebuild_clip_combo(self) -> None:
        current_clip_id = (
            self._rule.stops[self._stop_index].animation_clip_id
            if (self._rule is not None and 0 <= self._stop_index < len(self._rule.stops))
            else ""
        )
        with QSignalBlocker(self.clip_combo):
            self.clip_combo.clear()
            self.clip_combo.addItem("— Pick or create clip —", "")
            for clip in self._assets.clips:
                n_frames = len(clip.expanded_frames())
                key_tag = f" ({clip.schedule_animation_key})" if clip.schedule_animation_key else ""
                self.clip_combo.addItem(f"{clip.name or clip.id}{key_tag} · {n_frames}f", clip.id)
            self.clip_combo.setCurrentIndex(max(0, self.clip_combo.findData(current_clip_id)))

    def _load_stop_fields(self, stop: ScheduleStop, index: int) -> None:
        self.stop_title_lbl.setText(f"Stop {index + 1}")
        self.stop_tab_btn.setText(f"Stop {index + 1}")
        is_bed = stop.stop_kind == "bed" or stop.location.casefold() == "bed"

        with QSignalBlocker(self.stop_bed_chk):
            self.stop_bed_chk.setChecked(is_bed)
        self.place_box.setVisible(not is_bed)
        self.bed_note_lbl.setVisible(is_bed)

        with QSignalBlocker(self.time_mode_combo):
            self.time_mode_combo.setCurrentIndex(max(0, self.time_mode_combo.findData(stop.time_mode)))
        self.clock_edit.set_time(0 if stop.time_mode == "start_of_day" else stop.time, emit=False)
        self.clock_edit.setEnabled(stop.time_mode != "start_of_day")

        if stop.time_mode == "arrive" and index < len(self._sim_resolved_stops):
            rstop = self._sim_resolved_stops[index]
            dep_str = format_clock_time(rstop.effective_depart_time, time_mode="depart")
            self.arrive_hint_lbl.setText(
                f"Estimated departure: {dep_str} (~{rstop.estimated_travel_minutes} min travel)"
            )
            self.arrive_hint_lbl.setVisible(True)
        else:
            self.arrive_hint_lbl.setVisible(False)

        if not is_bed:
            self.map_selector.set_value(stop.location or "Town")
            with QSignalBlocker(self.x_spin):
                self.x_spin.setValue(max(0, min(4095, stop.x)))
            with QSignalBlocker(self.y_spin):
                self.y_spin.setValue(max(0, min(4095, stop.y)))
            for fkey, fb in self.facing_btns.items():
                with QSignalBlocker(fb):
                    fb.setChecked(fkey == stop.facing)

        for bkey, bb in self.behavior_btns.items():
            with QSignalBlocker(bb):
                bb.setChecked(bkey == stop.behavior_kind)
        self._sync_behavior_panels(stop.behavior_kind)

        with QSignalBlocker(self.sq_w_spin):
            self.sq_w_spin.setValue(max(1, min(30, stop.square_w)))
        with QSignalBlocker(self.sq_h_spin):
            self.sq_h_spin.setValue(max(1, min(30, stop.square_h)))
        with QSignalBlocker(self.sq_facing_combo):
            self.sq_facing_combo.setCurrentIndex(max(0, self.sq_facing_combo.findData(stop.square_facing)))

        with QSignalBlocker(self.clip_combo):
            self.clip_combo.setCurrentIndex(max(0, self.clip_combo.findData(stop.animation_clip_id)))
        self._stop_animation_key = stop.animation_key
        self._update_anim_metadata_summary(stop)

        with QSignalBlocker(self.attire_combo):
            self.attire_combo.setCurrentIndex(max(0, self.attire_combo.findData(stop.island_attire_action or "change_beach")))

        self.stop_dialogue_composer.set_canonical_text(stop.dialogue_text)
        with QSignalBlocker(self.stop_note_edit):
            self.stop_note_edit.setText(stop.note)

    def _sync_behavior_panels(self, behavior_kind: str) -> None:
        self.square_frame.setVisible(behavior_kind == "square")
        self.anim_frame.setVisible(behavior_kind == "animation")
        self.attire_frame.setVisible(behavior_kind == "island_attire")
        if behavior_kind != "animation":
            self.anim_preview.stop()

    def _resolved_clip_for_stop(self, stop: ScheduleStop) -> AnimationClip | None:
        if stop.animation_clip_id:
            clip = self._assets.get_clip(stop.animation_clip_id)
            if clip is not None:
                return clip
        if stop.animation_key.strip():
            key_cf = stop.animation_key.strip().casefold()
            for clip in self._assets.clips:
                if clip.schedule_animation_key.strip().casefold() == key_cf:
                    return clip
        return None

    def _update_anim_metadata_summary(self, stop: ScheduleStop) -> None:
        clip = self._resolved_clip_for_stop(stop)
        if clip is None:
            self.anim_preview.set_clip(None)
            self.quick_pose_strip.set_selected_frame(None)
            self.anim_meta_summary.setText("Pick a quick pose below or open Animation Studio…")
            self.outfit_bounds_badge.setVisible(False)
            self.fix_sprites_btn.setVisible(False)
            return

        self.anim_preview.set_clip(clip)
        loop_frames = clip.expanded_frames()
        self.quick_pose_strip.set_selected_frame(loop_frames[0] if len(set(loop_frames)) == 1 else None)

        parts = [f"Loop {len(loop_frames)}f"]
        if clip.intro_steps:
            parts.insert(0, f"In {len(clip.expanded_intro_frames())}f")
        if clip.outro_steps:
            parts.append(f"Out {len(clip.expanded_outro_frames())}f")
        if clip.laying_down:
            parts.append("Lying down")
        if clip.pixel_offset != (0, 0):
            parts.append(f"Offset ({clip.pixel_offset[0]}, {clip.pixel_offset[1]})")
        if clip.schedule_dialogue_mode != "none":
            parts.append(clip.schedule_dialogue_mode)
        self.anim_meta_summary.setText(" · ".join(parts))

        max_f = clip.max_frame_index()
        if max_f >= 0 and self._outfit_frame_counts:
            # Check non-beach outfits for regular stops; beach outfit for beach stops
            is_beach_clip = "_beach_" in (clip.schedule_animation_key or "").lower() or stop.location.startswith("Island")
            sheets_to_check = (
                [("beach", self._outfit_frame_counts["beach"])]
                if (is_beach_clip and "beach" in self._outfit_frame_counts)
                else [(k, v) for k, v in sorted(self._outfit_frame_counts.items()) if k != "beach"]
            )
            overflows = [(sheet, count) for sheet, count in sheets_to_check if count > 0 and max_f >= count]
            self.outfit_bounds_badge.setVisible(True)
            if overflows:
                sheet, count = overflows[0]
                self._bad_outfit_target = (max_f, sheet)
                self.outfit_bounds_badge.setText(f"Frame #{max_f} exceeds {sheet.title()} ({count}f)")
                _set_tone(self.outfit_bounds_badge, "error")
                self.fix_sprites_btn.setVisible(True)
            else:
                self.outfit_bounds_badge.setText(f"Fits sprite sheets (max #{max_f})")
                _set_tone(self.outfit_bounds_badge, "success")
                self.fix_sprites_btn.setVisible(False)
        else:
            self.outfit_bounds_badge.setVisible(False)
            self.fix_sprites_btn.setVisible(False)

    # === Mutation Handlers ===

    def _on_cond_toggled(self, checked: bool) -> None:
        self.cond_toggle_btn.setText(("▾ " if checked else "▸ ") + "Advanced flow (MAIL / NOT / GOTO)")
        self.cond_frame.setVisible(checked)

    def _on_trigger_kind_changed(self, _idx: int) -> None:
        if self._loading or self._rule is None:
            return
        kind = str(self.trigger_combo.currentData() or "season")
        self._sync_trigger_visibility(kind)
        self._on_rule_edited()

    def _on_rule_edited(self, *_args) -> None:
        if self._loading or self._rule is None:
            return
        kind = str(self.trigger_combo.currentData() or "season")
        pf_data = self.pf_combo.currentData()
        pf_id = (
            str(pf_data)
            if (pf_data and self.pf_combo.itemText(self.pf_combo.currentIndex()) == self.pf_combo.currentText())
            else self.pf_combo.currentText().strip()
        )
        if " (" in pf_id and pf_id.endswith(")"):
            pf_id = pf_id.rsplit("(", 1)[-1].rstrip(")").strip()

        gates = [
            FriendshipGate(npc=npc_e.text().strip(), hearts=h_s.value())
            for _w, npc_e, h_s in self._gate_rows
            if npc_e.text().strip()
        ]

        cp_conds: dict[str, Any] = {}
        if kind == "conditional_cp":
            if self.cp_season.currentData() != "any":
                cp_conds["season"] = self.cp_season.currentData()
            if self.cp_weather.currentData() != "any":
                cp_conds["weather"] = self.cp_weather.currentData()
            if self.cp_weekday.currentData() != "any":
                cp_conds["weekday"] = self.cp_weekday.currentData()
            if self.cp_rel.currentData() != "any":
                cp_conds["relationship"] = self.cp_rel.currentData()
            if self.cp_hearts.value() > 0:
                cp_conds["min_hearts"] = self.cp_hearts.value()
            if self.cp_event.text().strip():
                cp_conds["after_event_id"] = self.cp_event.text().strip()

        married = kind in ("marriage_weekday", "marriage_season_day", "marriage_passive_festival", "marriage_job") or (
            kind == "conditional_cp" and cp_conds.get("relationship") == "married"
        )
        updated = replace(
            self._rule,
            name=self.rule_name_edit.text().strip() or self._rule.name,
            enabled=self.rule_enabled_chk.isChecked(),
            trigger_kind=kind,  # type: ignore[arg-type]
            season=str(self.season_combo.currentData() or "spring"),  # type: ignore[arg-type]
            weekday=str(self.weekday_combo.currentData() or "Mon"),  # type: ignore[arg-type]
            day=self.day_spin.value(),
            hearts=self.hearts_spin.value() if kind in ("weekday_hearts", "season_weekday_hearts", "day_hearts") else 0,
            rain_variant=str(self.rain_combo.currentData() or "rain"),  # type: ignore[arg-type]
            passive_festival_id=pf_id if kind in ("passive_festival", "marriage_passive_festival") else "",
            passive_festival_day=int(self.pf_day_combo.currentData() or 0) if kind in ("passive_festival", "marriage_passive_festival") else 0,
            married=married,
            custom_key=self.custom_key_edit.text().strip() if kind == "named" else "",
            mail_flag=self.mail_flag_edit.text().strip(),
            mail_else_goto=self.mail_else_combo.currentText().strip(),
            not_friendship=tuple(gates),
            goto_target=self.goto_combo.currentText().strip(),
            cp_conditions=cp_conds,
            raw_key_override="",
        )
        self._rule = updated
        self.rule_key_badge.setText(updated.resolved_schedule_key() or "(Conditional)")
        self.rule_tier_badge.setText(f"Priority Tier {updated.priority_tier()}")
        self.stop_ctx_rule_lbl.setText(updated.name or human_rule_summary(updated))
        self._update_cond_summary_badge(self._active_condition_count(updated))
        self.ruleUpdated.emit(updated)

    def _on_bed_toggled(self, checked: bool) -> None:
        if self._loading:
            return
        self.place_box.setVisible(not checked)
        self.bed_note_lbl.setVisible(checked)
        self._on_stop_edited()

    def _on_time_mode_changed(self, _idx: int) -> None:
        if self._loading:
            return
        mode = str(self.time_mode_combo.currentData() or "depart")
        self.clock_edit.setEnabled(mode != "start_of_day")
        if mode == "start_of_day":
            self.clock_edit.set_time(0, emit=False)
        elif self.clock_edit.value() == 0:
            self.clock_edit.set_time(610, emit=False)
        self._on_stop_edited()

    def _on_facing_clicked(self, _facing: str) -> None:
        if not self._loading:
            self._on_stop_edited()

    def _on_behavior_clicked(self, behavior: str) -> None:
        if self._loading:
            return
        self._sync_behavior_panels(behavior)
        self._on_stop_edited()

    def _on_clip_combo_changed(self, _idx: int) -> None:
        if self._loading:
            return
        cid = str(self.clip_combo.currentData() or "")
        clip = self._assets.get_clip(cid) if cid else None
        if clip is not None and clip.schedule_animation_key:
            self._stop_animation_key = clip.schedule_animation_key
        self._on_stop_edited()

    def _on_quick_pose_chosen(self, frame_idx: int) -> None:
        """1-click pose: reuse an existing single-frame clip for this pose or create one instantly."""
        if self._rule is None or not (0 <= self._stop_index < len(self._rule.stops)):
            return
        pose_key = f"{self._npc_slug}_pose_{frame_idx}"[:64]
        existing = next(
            (c for c in self._assets.clips if c.schedule_animation_key.casefold() == pose_key.casefold()),
            None,
        )
        if existing is None:
            existing = AnimationClip(
                id=f"anim_{pose_key}",
                name=f"Pose #{frame_idx}",
                target_actor="$npc",
                steps=(FrameStep(frame=frame_idx, repeat=1),),
                intro_steps=(FrameStep(frame=frame_idx, repeat=1),),
                outro_steps=(FrameStep(frame=frame_idx, repeat=1),),
                frame_ms=100,
                mode="loop",
                schedule_animation_key=pose_key,
            )
            self._assets = replace(self._assets, clips=(*self._assets.clips, existing))
            self.assetsUpdated.emit(self._assets)
            self._rebuild_clip_combo()

        with QSignalBlocker(self.clip_combo):
            idx = self.clip_combo.findData(existing.id)
            if idx >= 0:
                self.clip_combo.setCurrentIndex(idx)
        self._stop_animation_key = existing.schedule_animation_key
        self._on_stop_edited()

    def _on_stop_dialogue_changed(self, _canonical: str = "") -> None:
        if self._loading:
            return
        self._on_stop_edited()
        if self.preview_dlg_btn.isChecked():
            self.dialoguePreviewToggled.emit(True, self.stop_dialogue_composer.canonical_text())

    def _on_preview_dialogue_toggled(self, checked: bool) -> None:
        self.dialoguePreviewToggled.emit(checked, self.stop_dialogue_composer.canonical_text())

    def _on_play_on_map_toggled(self, checked: bool) -> None:
        self.play_on_map_btn.setText("■ Stop" if checked else "▶ Map")
        if self._rule is not None and 0 <= self._stop_index < len(self._rule.stops):
            clip = self._resolved_clip_for_stop(self._rule.stops[self._stop_index])
        else:
            clip = None
        self.animPreviewToggled.emit(checked, clip)

    def _on_open_sprites_clicked(self) -> None:
        self.openSpritesRequested.emit(self._bad_outfit_target[0], self._bad_outfit_target[1])

    def _open_anim_dialog(self) -> None:
        if self._rule is None or not (0 <= self._stop_index < len(self._rule.stops)):
            return
        stop = self._rule.stops[self._stop_index]
        existing_clip = self._resolved_clip_for_stop(stop)
        dlg = RoutineAnimationDialog(
            context_mode="schedule",
            assets=self._assets,
            clip=existing_clip,
            sprite_image=self._sprite_image,
            sprite_path=self._sprite_path,
            project_root=self._project_root,
            game_root=self._game_root,
            outfit_frame_counts=self._outfit_frame_counts,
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
        self.assetsUpdated.emit(self._assets)
        self._rebuild_clip_combo()
        with QSignalBlocker(self.clip_combo):
            idx = self.clip_combo.findData(built.id)
            if idx >= 0:
                self.clip_combo.setCurrentIndex(idx)
        self._stop_animation_key = built.schedule_animation_key
        self._on_stop_edited()

    def _on_stop_edited(self, *_args) -> None:
        if self._loading or self._rule is None or not (0 <= self._stop_index < len(self._rule.stops)):
            return
        stop = self._rule.stops[self._stop_index]
        is_bed = self.stop_bed_chk.isChecked()
        time_mode = str(self.time_mode_combo.currentData() or "depart")
        clock_val = 0 if time_mode == "start_of_day" else (self.clock_edit.value() or 610)
        facing = next((k for k, b in self.facing_btns.items() if b.isChecked()), stop.facing)
        behavior = next((k for k, b in self.behavior_btns.items() if b.isChecked()), "stand")
        loc = "bed" if is_bed else (self.map_selector.value() or "Town")
        cid = str(self.clip_combo.currentData() or "") if behavior == "animation" else ""
        if behavior == "animation":
            clip = self._assets.get_clip(cid) if cid else None
            akey = (clip.schedule_animation_key if clip and clip.schedule_animation_key else self._stop_animation_key).strip()
        else:
            akey = ""
        attire = str(self.attire_combo.currentData() or "change_beach") if behavior == "island_attire" else ""

        updated = replace(
            stop,
            time_mode=time_mode,  # type: ignore[arg-type]
            time=clock_val,
            stop_kind="bed" if is_bed else "location",  # type: ignore[arg-type]
            location=loc,
            x=0 if is_bed else self.x_spin.value(),
            y=0 if is_bed else self.y_spin.value(),
            facing=facing,  # type: ignore[arg-type]
            behavior_kind=behavior,  # type: ignore[arg-type]
            square_w=self.sq_w_spin.value(),
            square_h=self.sq_h_spin.value(),
            square_facing=str(self.sq_facing_combo.currentData() or ""),
            animation_clip_id=cid,
            animation_key=akey,
            island_attire_action=attire,  # type: ignore[arg-type]
            dialogue_text=self.stop_dialogue_composer.canonical_text(),
            note=self.stop_note_edit.text(),
        )
        stops_list = list(self._rule.stops)
        stops_list[self._stop_index] = updated
        self._rule = replace(self._rule, stops=tuple(stops_list))
        self._update_anim_metadata_summary(updated)
        self.stopUpdated.emit(self._stop_index, updated)
