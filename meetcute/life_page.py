"""Plain-language authoring for daily life, changing routines, and marriage."""
from copy import deepcopy
from collections.abc import Mapping
import uuid

from PySide6.QtCore import QObject, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QListWidget, QSplitter, QScrollArea, QComboBox, QCheckBox, QPlainTextEdit,
    QStackedWidget, QToolButton,
)

from meetcute_core.anchors import parse_studio_anchor
from meetcute_core.dialogue_codec import clean_story_snippet
from meetcute_core.life import (
    COLLECTIONS, MOMENTS, SEASONS, WEEKDAYS, DAY_NAMES, normalize_life,
    new_life_record, life_issues,
)
from .dialogue_composer import DialogueComposer
from .editors import SchedulePage, line, number, set_value, value, connect_change
from .schedule_time import install_wheel_guard
from .skin import COLORS, ui_font
from .widgets import button, card, label
from .dialogue_tools import CodecDialogueBridge, DialogueBoxPreview, EmotionBar, portrait_frames


_STOP_COLUMNS = {"time": 0, "location": 1, "x": 2, "y": 3, "facing": 4, "activity": 5}


def _choices(options):
    widget = QComboBox()
    for caption, data in options:
        widget.addItem(caption, data)
    widget.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    widget.setMinimumContentsLength(12)
    return install_wheel_guard(widget)


def _preview_snippet(text, limit=44):
    return clean_story_snippet(text or "", max_len=limit)


class LifeRules(QWidget):
    changed = Signal()
    contextChanged = Signal()

    def __init__(self, page, kind):
        parent_widget = page.window if page is not None and isinstance(getattr(page, "window", None), QWidget) else None
        super().__init__(parent_widget)
        if parent_widget is not None:
            self.hide()
        self.page, self.kind = page, kind
        self.records, self.current, self.loading, self.removed = [], -1, False, None
        self._engagement_lines: list[str] = ["", ""]
        self._engagement_slot: int = 0
        self._engagement_expanded: bool = False
        self._engagement_loading: bool = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 6, 0, 0)
        root.setSpacing(6)
        captions = {"dialogues": "Conversations that remember", "routines": "A routine for each part of life", "spouse_dialogue": "Their voice after the wedding"}
        descriptions = {
            "dialogues": "Replace everyday weekday greetings when a season, relationship, or completed chapter matches. Special festival and location dialogue still follows the game's own priority.",
            "routines": "Choose the days and circumstances, then edit destinations below. Include a married routine to author life after moving in. The normal Schedule remains the fallback.",
            "spouse_dialogue": "Write mornings and evenings in their own voice. Each conversation fills every random slot for the selected moment; the game's other spouse interactions retain their defaults.",
        }
        root.addWidget(label(captions[kind], "sectionTitle", True))
        root.addWidget(label(descriptions[kind], "muted", True))
        root.addWidget(label("Rules are checked each morning. Rules lower in the list take priority. Leave unfinished rules as drafts; check Include in mod after reviewing them.", "notice", True))
        if kind == "spouse_dialogue":
            self._build_engagement_section(root)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.add_button = button("+ Add " + ("routine" if kind == "routines" else "conversation"), self.add, "primary")
        actions.addWidget(self.add_button)
        self.move_up_button = button("Move up", lambda: self.move(-1))
        actions.addWidget(self.move_up_button)
        self.move_down_button = button("Move down", lambda: self.move(1))
        actions.addWidget(self.move_down_button)
        actions.addStretch()
        self.remove_button = button("Remove", self.remove, "danger")
        actions.addWidget(self.remove_button)
        self.undo = button("Undo remove", self.restore, "quiet")
        self.undo.setEnabled(False)
        actions.addWidget(self.undo)
        root.addLayout(actions)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setMinimumWidth(164)
        self.list.setMaximumWidth(280)
        self.list.setAccessibleName(captions[kind] + " rules")
        self.list.currentRowChanged.connect(self.select)
        splitter.addWidget(self.list)
        self.detail_scroll = scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.detail = QWidget()
        detail = QVBoxLayout(self.detail)
        detail.setContentsMargins(12, 4, 8, 8)
        detail.setSpacing(8)
        name_placeholder = "What changes for this routine?" if kind == "routines" else "What changes for this conversation?"
        self.fields = {"name": line(name_placeholder, 100), "enabled": QCheckBox("Include this rule in the next mod export")}
        self.fields["name"].setMinimumWidth(0)
        self.fields["name"].setAccessibleName("Routine name" if kind == "routines" else "Conversation name")
        self.fields["enabled"].setAccessibleName("Include rule in mod")
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(10)
        top_row.addWidget(label("Name", "fieldLabel"))
        top_row.addWidget(self.fields["name"], 1)
        top_row.addWidget(self.fields["enabled"])
        detail.addLayout(top_row)
        if kind == "spouse_dialogue":
            moment_row = QHBoxLayout()
            moment_row.setContentsMargins(0, 0, 0, 0)
            moment_row.setSpacing(10)
            moment_row.addWidget(label("Moment", "fieldLabel"))
            self.fields["moment"] = _choices([(caption, key) for key, caption in MOMENTS.items()])
            moment_row.addWidget(self.fields["moment"], 1)
            detail.addLayout(moment_row)
        condition_card, condition_layout = card("When this belongs in their life")
        condition_layout.setContentsMargins(12, 8, 12, 10)
        condition_layout.setSpacing(6)
        if kind == "spouse_dialogue":
            relationship_options = [("Married to this NPC", "married")]
        else:
            relationship_options = [
                ("All unmarried stages" if kind == "routines" else "Any relationship", "any"),
                ("Not married to this NPC", "unmarried"),
                ("Dating this NPC", "dating"),
                ("Married to this NPC", "married"),
            ]
        self.conditions = {
            "season": _choices([("Any season", "any")] + [(season.title(), season) for season in SEASONS]),
            "weather": _choices([("Any weather", "any"), ("Sunshine or wind", "sunny"), ("Rain or storms", "rainy"), ("Snow", "snowy")]),
            "weekday": _choices([("Every day", "any")] + [(DAY_NAMES[day], day) for day in WEEKDAYS]),
            "relationship": _choices(relationship_options),
            "min_hearts": number(0, 14),
            "after_event_id": _choices([]),
            "min_house_upgrade": _choices([("Any home", 0), ("Kitchen or larger", 1), ("Family home or larger", 2), ("Cellar upgrade", 3)]),
        }
        if kind == "spouse_dialogue":
            self.conditions["relationship"].setToolTip("Marriage dialogue only plays while married to this NPC.")
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        for col in range(3):
            grid.setColumnStretch(col, 1)
        placements = (
            ("Season", "season", 0, 0, 1),
            ("Weather", "weather", 0, 1, 1),
            ("Day", "weekday", 0, 2, 1),
            ("Relationship", "relationship", 1, 0, 1),
            ("At least this many hearts", "min_hearts", 1, 1, 1),
            ("Farmer's home", "min_house_upgrade", 1, 2, 1),
            ("After this story event", "after_event_id", 2, 0, 3),
        )
        for caption, key, row_idx, col_idx, col_span in placements:
            box = QVBoxLayout()
            box.setSpacing(2)
            box.addWidget(label(caption, "muted"))
            self.conditions[key].setAccessibleName(caption)
            box.addWidget(self.conditions[key])
            grid.addLayout(box, row_idx, col_idx, 1, col_span)
        condition_layout.addLayout(grid)
        detail.addWidget(condition_card)
        if kind == "routines":
            routine_notice = (
                "This route applies when the conditions above match. Times must increase in ten-minute steps. "
                "Married routes need a tested path back toward the farm; end at the farmhouse bed or a verified destination."
            )
            self.schedule = SchedulePage(compact=True, notice=routine_notice)
            self.schedule.changed.connect(self.edit)
            self.add_home_button = button("+ Return to farmhouse", self.add_home, "quiet")
            self.schedule.toolbar.insertWidget(1, self.add_home_button)
            detail.addWidget(self.schedule)
        else:
            self.fields["text"] = QPlainTextEdit()
            self.fields["text"].setPlaceholderText("Write their words using {Farmer} for the farmer's name.")
            self.fields["text"].setFixedHeight(104)
            self.fields["text"].setMinimumWidth(0)
            self.fields["text"].setAccessibleName("Their dialogue")
            self.emotion_bar = EmotionBar(self.fields["text"], human_mode=True, allow_next_talk=True)
            self.box = DialogueBoxPreview()
            self.dialogue_codec = CodecDialogueBridge(
                self.fields["text"],
                self.emotion_bar,
                self.box,
                allow_next_talk=True,
                on_canonical_changed=self.edit,
                parent=self,
            )
            self.raw_code_toggle = self.dialogue_codec.raw_toggle
            detail.addWidget(self.emotion_bar)
            detail.addWidget(self.dialogue_codec.raw_banner)
            detail.addWidget(self.fields["text"])
            meta_row = QHBoxLayout()
            meta_row.setContentsMargins(0, 0, 0, 0)
            meta_row.setSpacing(6)
            meta_row.addWidget(self.dialogue_codec.box_mood_summary, 1)
            meta_row.addWidget(self.raw_code_toggle, 0, Qt.AlignmentFlag.AlignRight)
            detail.addLayout(meta_row)
            detail.addWidget(self.box)
            self.fields["text"].textChanged.connect(self._text_edited)
            self.fields["text"].cursorPositionChanged.connect(self._cursor_moved)
        self.checks = label("", "notice", True)
        detail.addWidget(self.checks)
        detail.addStretch()
        scroll.setWidget(self.detail)
        self.detail_stack = QStackedWidget()
        self.detail_stack.addWidget(scroll)
        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_layout.setContentsMargins(30, 24, 30, 24)
        empty_layout.setSpacing(10)
        empty_layout.addStretch()
        noun = "routine" if kind == "routines" else "conversation"
        empty_title = label(f"No {noun}s yet", "sectionTitle", True)
        empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_title)
        empty_hint = label(f"Add a {noun} to start shaping this part of their life. You can keep it as a draft while you work.", "muted", True)
        empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_hint)
        self.empty_add_button = button("+ Add " + noun, self.add, "primary")
        empty_layout.addWidget(self.empty_add_button, 0, Qt.AlignmentFlag.AlignCenter)
        empty_layout.addStretch()
        self.detail_stack.addWidget(empty)
        splitter.addWidget(self.detail_stack)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([205, 775])
        root.addWidget(splitter, 1)
        for widget in (*self.fields.values(), *self.conditions.values()):
            connect_change(widget, self.edit)
        self._sync_spouse_weather(coerce=False)
        self._update_row_actions()

    def _build_engagement_section(self, root: QVBoxLayout) -> None:
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(6)
        self.engagement_toggle = QToolButton()
        self.engagement_toggle.setCheckable(True)
        self.engagement_toggle.setFont(ui_font(12, semibold=True))
        self.engagement_toggle.setAccessibleName("Toggle engagement dialogue editor")
        self.engagement_toggle.setStyleSheet(
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 5px; "
            f"padding: 4px 10px; color: {COLORS['text']}; font-weight: 600; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_button']}; }}"
            f"QToolButton:checked {{ background: {COLORS['highlight']}; border-color: {COLORS['cedar_button']}; }}"
        )
        self.engagement_toggle.toggled.connect(self._on_engagement_toggled)
        bar.addWidget(self.engagement_toggle, 0)
        self.engagement_status = label("Using Stardew defaults", "hint", True)
        bar.addWidget(self.engagement_status, 1)
        root.addLayout(bar)

        self.engagement_card = QFrame()
        self.engagement_card.setObjectName("card")
        eng_lay = QVBoxLayout(self.engagement_card)
        eng_lay.setContentsMargins(12, 10, 12, 10)
        eng_lay.setSpacing(6)

        slot_row = QHBoxLayout()
        slot_row.setContentsMargins(0, 0, 0, 0)
        slot_row.setSpacing(6)
        slot_row.addWidget(label("Engagement lines (between proposal and wedding)", "fieldLabel", True), 1)

        pill_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['page']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 4px; "
            f"padding: 2px 9px; min-height: 22px; font-size: 11px; font-weight: 600; color: {COLORS['muted']}; }}"
            f"QToolButton:hover {{ background: {COLORS['highlight']}; color: {COLORS['text']}; }}"
            f"QToolButton:checked {{ background: {COLORS['gold_soft']}; "
            f"border: 1.5px solid {COLORS['cedar_dark']}; color: {COLORS['text']}; font-weight: 700; }}"
        )
        self._engagement_slot_group = QButtonGroup(self)
        self.engagement_slot_buttons: list[QToolButton] = []
        for idx, caption in ((0, "Line 1"), (1, "Line 2")):
            btn = QToolButton()
            btn.setCheckable(True)
            btn.setText(caption)
            btn.setStyleSheet(pill_css)
            btn.setAccessibleName(f"Engagement dialogue {caption.lower()}")
            btn.clicked.connect(lambda _=False, s=idx: self.select_engagement_slot(s))
            self._engagement_slot_group.addButton(btn, idx)
            self.engagement_slot_buttons.append(btn)
            slot_row.addWidget(btn)
        self.engagement_slot_buttons[0].setChecked(True)
        eng_lay.addLayout(slot_row)

        self.engagement_composer = DialogueComposer(
            profile="standard",
            compact=True,
            allow_next_talk=False,
            show_preview=True,
            show_preview_heading=False,
        )
        self.engagement_composer.set_placeholder_text(
            "Write what they say to {Farmer} between the proposal and the wedding..."
        )
        self.engagement_composer.canonicalChanged.connect(self._on_engagement_edited)
        eng_lay.addWidget(self.engagement_composer)

        self.engagement_card.setVisible(False)
        root.addWidget(self.engagement_card)
        self._refresh_engagement_header()

    def _refresh_engagement_header(self) -> None:
        if not hasattr(self, "engagement_toggle"):
            return
        arrow = "▾" if self._engagement_expanded else "▸"
        self.engagement_toggle.setText(f"{arrow} Engagement dialogue (before the wedding)")
        authored = sum(1 for line_txt in self._engagement_lines if line_txt.strip())
        if authored == 0:
            self.engagement_status.setText("Using Stardew defaults")
        elif authored == 1:
            self.engagement_status.setText("1 engagement line written")
        else:
            self.engagement_status.setText("2 engagement lines written")
        for idx, btn in enumerate(self.engagement_slot_buttons):
            has_text = bool(self._engagement_lines[idx].strip())
            btn.setText(f"Line {idx + 1} · ready" if has_text else f"Line {idx + 1}")

    def _on_engagement_toggled(self, checked: bool) -> None:
        self._engagement_expanded = bool(checked)
        self.engagement_card.setVisible(self._engagement_expanded)
        self._refresh_engagement_header()
        if not self.loading:
            self.contextChanged.emit()

    def set_engagement_expanded(self, expanded: bool) -> None:
        if not hasattr(self, "engagement_toggle"):
            return
        flag = bool(expanded)
        self._engagement_expanded = flag
        with QSignalBlocker(self.engagement_toggle):
            self.engagement_toggle.setChecked(flag)
        self.engagement_card.setVisible(flag)
        self._refresh_engagement_header()

    def select_engagement_slot(self, slot: int) -> None:
        if not hasattr(self, "engagement_composer"):
            return
        idx = 1 if int(slot) == 1 else 0
        self._engagement_slot = idx
        with QSignalBlocker(self.engagement_slot_buttons[idx]):
            self.engagement_slot_buttons[idx].setChecked(True)
        self._engagement_loading = True
        try:
            self.engagement_composer.set_canonical_text(self._engagement_lines[idx])
        finally:
            self._engagement_loading = False
        if not self.loading:
            self.contextChanged.emit()

    def load_engagement(self, raw_engagement, *, speaker_name: str = "") -> None:
        if not hasattr(self, "engagement_composer"):
            return
        lines = ["", ""]
        if isinstance(raw_engagement, list):
            for idx in range(min(2, len(raw_engagement))):
                if isinstance(raw_engagement[idx], str):
                    lines[idx] = raw_engagement[idx]
        elif isinstance(raw_engagement, Mapping):
            for idx, key in ((0, "0"), (1, "1")):
                val = raw_engagement.get(key)
                if isinstance(val, str):
                    lines[idx] = val
        self._engagement_lines = lines
        self._engagement_loading = True
        try:
            if speaker_name:
                self.engagement_composer.set_speaker_name(speaker_name)
            self.engagement_composer.set_canonical_text(self._engagement_lines[self._engagement_slot])
        finally:
            self._engagement_loading = False
        self._refresh_engagement_header()

    def engagement_lines(self) -> list[str]:
        return list(self._engagement_lines)

    def _on_engagement_edited(self, canonical: str) -> None:
        if self.loading or self._engagement_loading:
            return
        self._engagement_lines[self._engagement_slot] = canonical
        self._refresh_engagement_header()
        self.page._on_engagement_changed(self._engagement_lines)
        self.changed.emit()
        self.contextChanged.emit()

    def _set_checks(self, text, tone):
        self.checks.setText(text)
        if self.checks.property("tone") != tone:
            self.checks.setProperty("tone", tone)
            self.checks.style().unpolish(self.checks)
            self.checks.style().polish(self.checks)

    def _update_row_actions(self):
        valid = 0 <= self.current < len(self.records)
        self.move_up_button.setEnabled(valid and self.current > 0)
        self.move_down_button.setEnabled(valid and self.current < len(self.records) - 1)
        self.remove_button.setEnabled(valid)
        self._update_home_button()

    def _update_home_button(self):
        if not hasattr(self, "add_home_button"):
            return
        valid = 0 <= self.current < len(self.records)
        stops = self.schedule.records
        at_limit = len(stops) >= 100
        ends_at_bed = bool(stops) and SchedulePage._is_bed(stops[-1])
        enabled = valid and not at_limit and not ends_at_bed
        self.add_home_button.setEnabled(enabled)
        if not valid:
            tip = "Select a routine first."
        elif at_limit:
            tip = "Maximum of 100 stops reached."
        elif ends_at_bed:
            tip = "This routine already ends at the farmhouse bed."
        else:
            tip = "Append a farmhouse bed stop so they return home at night."
        self.add_home_button.setToolTip(tip)

    def _sync_spouse_weather(self, *, coerce=False):
        if self.kind != "spouse_dialogue":
            return
        moment = self.fields["moment"].currentData()
        rainy_moment = moment in ("rainy_morning", "rainy_evening")
        weather_combo = self.conditions["weather"]
        model = weather_combo.model()
        disallowed = {"sunny", "snowy"} if rainy_moment else {"rainy"}
        for index in range(weather_combo.count()):
            data = weather_combo.itemData(index)
            item = model.item(index)
            if item is not None:
                item.setEnabled(data not in disallowed)
        weather_combo.setToolTip(
            "Rainy moments only play during rain or storms."
            if rainy_moment else
            "Standard morning and evening lines play on non-rainy days; choose Rainy morning/evening for rain."
        )
        if coerce and weather_combo.currentData() in disallowed:
            blocked = weather_combo.blockSignals(True)
            weather_combo.setCurrentIndex(weather_combo.findData("any"))
            weather_combo.blockSignals(blocked)

    def load(self, records):
        self.records = deepcopy(records)
        self.removed = None
        self.undo.setEnabled(False)
        self.refresh()

    def _condition_summary(self, row):
        parts = []
        if self.kind == "spouse_dialogue":
            moment = MOMENTS.get(row.get("moment", "morning"), "")
            if moment:
                parts.append(moment)
        conditions = row.get("conditions", {})
        relationship = conditions.get("relationship", "any")
        if relationship != "any" and not (self.kind == "spouse_dialogue" and relationship == "married"):
            parts.append({"unmarried": "Unmarried", "dating": "Dating", "married": "Married"}.get(relationship, relationship.title()))
        season = conditions.get("season", "any")
        if season != "any":
            parts.append(season.title())
        weather = conditions.get("weather", "any")
        if weather != "any":
            parts.append({"sunny": "Sunny", "rainy": "Rainy", "snowy": "Snowy"}.get(weather, weather.title()))
        weekday = conditions.get("weekday", "any")
        if weekday != "any":
            parts.append(DAY_NAMES.get(weekday, weekday))
        hearts = conditions.get("min_hearts", 0)
        if hearts:
            parts.append(f"{hearts}+ ♥")
        house = conditions.get("min_house_upgrade", 0)
        if house:
            parts.append({1: "Kitchen+", 2: "Family home+", 3: "Cellar"}.get(house, f"Home {house}+"))
        if conditions.get("after_event_id"):
            parts.append("After event")
        return " · ".join(parts) if parts else "Every day"

    def caption(self, row):
        header = ("IN MOD · " if row.get("enabled") else "DRAFT · ") + (row.get("name") or "Untitled")
        summary = self._condition_summary(row)
        if self.kind == "routines":
            count = len(row.get("stops", []))
            detail = f"{count} {'stop' if count == 1 else 'stops'}"
        else:
            detail = _preview_snippet(row.get("text", ""))
        second = f"{summary} — {detail}" if detail else summary
        return f"{header}\n{second}"

    def refresh(self, selected=0):
        self.loading = True
        self.list.clear()
        self.list.addItems([self.caption(row) for row in self.records])
        self.loading = False
        can_add = len(self.records) < 100
        self.add_button.setEnabled(can_add)
        self.empty_add_button.setEnabled(can_add)
        if self.records:
            self.list.setCurrentRow(max(0, min(selected, len(self.records) - 1)))
        else:
            self.select(-1)
        self._update_row_actions()

    def _text_edited(self):
        if self.loading:
            return
        self.dialogue_codec.sync_from_editor()
        self.update_box(cursor=self.fields["text"].textCursor().position())

    def _cursor_moved(self):
        if self.loading or self.current < 0:
            return
        self.dialogue_codec.follow_cursor()

    def canonical_text(self) -> str:
        if hasattr(self, "dialogue_codec"):
            return self.dialogue_codec.canonical_text()
        return ""

    def update_box(self, *, reset_page=False, cursor=None):
        window = getattr(self.page, "window", None)
        document = getattr(window, "document", None)
        name = document["character"].get("name", "") if isinstance(document, dict) else ""
        if hasattr(self, "engagement_composer") and name:
            self.engagement_composer.set_speaker_name(name)
        if hasattr(self, "dialogue_codec"):
            self.dialogue_codec.update_preview(name=name, reset_page=reset_page, cursor_pos=cursor)

    def set_portrait(self, path):
        if hasattr(self, "box"):
            frames = portrait_frames(path)
            self.emotion_bar.set_portraits(frames)
            self.box.set_portraits(frames)
            if hasattr(self, "engagement_composer"):
                self.engagement_composer.set_portraits(frames)

    def select(self, index):
        if self.loading:
            return
        self.current = index
        self.detail_stack.setCurrentIndex(0 if index >= 0 else 1)
        self._update_row_actions()
        if index < 0:
            self.contextChanged.emit()
            return
        self.loading = True
        row = self.records[index]
        for key, widget in self.fields.items():
            if key == "text" and hasattr(self, "dialogue_codec"):
                self.dialogue_codec.load_canonical(row[key])
            else:
                set_value(widget, row[key])
        self.refresh_events(row["conditions"].get("after_event_id", ""))
        for key, widget in self.conditions.items():
            set_value(widget, row["conditions"][key])
        self._sync_spouse_weather(coerce=False)
        if self.kind == "routines":
            self.schedule.load(row["stops"])
        self.loading = False
        self._update_home_button()
        if hasattr(self, "box"):
            self.emotion_bar.sync_active()
            self.update_box(reset_page=True)
        self.update_checks()
        self.contextChanged.emit()

    def refresh_events(self, selected=None):
        widget = self.conditions["after_event_id"]
        if selected is None:
            selected = widget.currentData() or ""
        blocked = widget.blockSignals(True)
        widget.clear()
        widget.addItem("No earlier story required", "")
        for event in self.page.character().get("events", []):
            if isinstance(event, dict):
                widget.addItem(event.get("name") or "Untitled event", event.get("id"))
        if selected and widget.findData(selected) < 0:
            widget.addItem("Missing event — choose a replacement", selected)
        widget.setCurrentIndex(max(0, widget.findData(selected)))
        widget.blockSignals(blocked)

    def edit(self, *_):
        if self.loading or not 0 <= self.current < len(self.records):
            return
        self._sync_spouse_weather(coerce=True)
        row = self.records[self.current]
        for key, widget in self.fields.items():
            if key == "text" and hasattr(self, "dialogue_codec"):
                row[key] = self.dialogue_codec.sync_from_editor()
            else:
                row[key] = value(widget)
        row["conditions"].update({key: value(widget) for key, widget in self.conditions.items()})
        if self.kind == "routines":
            row["stops"] = self.schedule.dump()
            self._update_home_button()
        self.list.item(self.current).setText(self.caption(row))
        self.changed.emit()
        self.contextChanged.emit()
        self.update_checks()

    def update_checks(self):
        if self.current < 0:
            return
        row = self.records[self.current]
        if not row["enabled"]:
            self._set_checks(
                "Saved as a draft. Review the rule, then check Include in mod when you want it to play.",
                "info",
            )
            return
        character = self.page.character()
        character["life"] = self.page.dump()
        prefix = f"life.{self.kind}.{self.current}"
        matched = [issue for issue in life_issues(character) if issue["field"] == prefix or issue["field"].startswith(prefix + ".")]
        if not matched:
            self._set_checks("Included in the next export. Test this condition on a new in-game day.", "success")
            return
        tone = "error" if any(issue["level"] == "error" for issue in matched) else "warning"
        self._set_checks("\n".join(issue["message"] for issue in matched), tone)

    def add(self):
        if len(self.records) >= 100:
            return
        self.records.append(new_life_record(self.kind, self.page.character()))
        self.refresh(len(self.records) - 1)
        self.changed.emit()

    def add_home(self):
        if self.kind != "routines" or self.current < 0 or len(self.schedule.records) >= 100:
            return
        stops = self.schedule.dump()
        if stops and SchedulePage._is_bed(stops[-1]):
            return
        from .schedule_time import game_minutes, game_time
        last = game_minutes(stops[-1].get("time", "")) if stops else 360
        if last is None or last >= 1560:
            self._set_checks("Move the last stop earlier than 2:00 AM before adding a return home.", "warning")
            return
        time = game_time(max(1320, min(1560, last + 60)))
        stops.append({"id": str(uuid.uuid4()), "time": time, "location": "bed", "x": 0, "y": 0,
                      "facing": "down", "activity": "Return to the spouse's home"})
        self.schedule.load(stops, selected_row=len(stops) - 1)
        self.edit()

    def move(self, delta):
        target = self.current + delta
        if 0 <= self.current < len(self.records) and 0 <= target < len(self.records):
            self.records[self.current], self.records[target] = self.records[target], self.records[self.current]
            self.refresh(target)
            self.changed.emit()

    def remove(self):
        if 0 <= self.current < len(self.records):
            self.removed = (self.current, self.records.pop(self.current))
            self.undo.setEnabled(True)
            self.refresh(self.current)
            self.changed.emit()

    def restore(self):
        if self.removed is not None and len(self.records) < 100:
            index, row = self.removed
            self.records.insert(min(index, len(self.records)), row)
            self.removed = None
            self.undo.setEnabled(False)
            self.refresh(index)
            self.changed.emit()

    def workspace_context_fragment(self) -> dict:
        if 0 <= self.current < len(self.records):
            rec = self.records[self.current]
            key = str(rec.get("id") or "")
            default_lbl = (
                MOMENTS.get(rec.get("moment", ""), "Marriage rule")
                if self.kind == "spouse_dialogue"
                else "Story reaction"
            )
            lbl = str(rec.get("name") or "").strip() or default_lbl
        elif self.kind == "spouse_dialogue" and self._engagement_expanded:
            key = f"engagement:{self._engagement_slot}"
            lbl = f"Engagement line {self._engagement_slot + 1}"
        else:
            key, lbl = "", ""
        count = len(self.records)
        return {
            "selected_dialogue_key": key,
            "selected_dialogue_label": lbl,
            "dialogue_coverage": f"{count} rule" + ("" if count == 1 else "s"),
        }

    def focus_anchor(self, anchor) -> bool:
        parsed = parse_studio_anchor(anchor) if isinstance(anchor, str) else anchor
        if parsed is None or parsed.scheme != "dialogue":
            return False
        if self.kind == "spouse_dialogue" and parsed.action == "engagement":
            self.set_engagement_expanded(True)
            slot = 1 if parsed.target_id == "1" else 0
            self.select_engagement_slot(slot)
            if self.isVisible():
                self.engagement_composer.text_edit.setFocus()
            return True
        expected_subtab = "reactions" if self.kind == "dialogues" else ("marriage" if self.kind == "spouse_dialogue" else "")
        if not expected_subtab or parsed.subtab != expected_subtab:
            return False
        target = (parsed.target_id or "").strip()
        if not target:
            return True
        folded = target.casefold()
        match_idx = -1
        for idx, rec in enumerate(self.records):
            candidates = {
                str(rec.get("id", "")).strip().casefold(),
                str(rec.get("name", "")).strip().casefold(),
                str(rec.get("moment", "")).strip().casefold(),
            }
            if folded in candidates:
                match_idx = idx
                break
        if match_idx < 0 and target.isdigit():
            num = int(target)
            if 0 <= num < len(self.records):
                match_idx = num
        if match_idx < 0:
            return False
        self.list.setCurrentRow(match_idx)
        if self.isVisible() and "text" in self.fields:
            self.fields["text"].setFocus()
        return True

    def refresh_from_external_edit(self, document, *, project_file=None, game_root=None, receipt=None) -> None:
        del project_file, game_root
        prev_rec = self.records[self.current] if 0 <= self.current < len(self.records) else None
        prev_id = str(prev_rec.get("id", "")) if prev_rec is not None else ""
        prev_idx = self.current
        prev_scroll = self.detail_scroll.verticalScrollBar().value()

        character = document.get("character", {}) if isinstance(document, dict) and isinstance(document.get("character"), dict) else (document if isinstance(document, dict) else {})
        life = normalize_life(character.get("life", {}) if isinstance(character, dict) else {})
        self.records = deepcopy(life.get(self.kind, []))
        self.removed = None
        self.undo.setEnabled(False)

        restored = -1
        if prev_id:
            restored = next((i for i, r in enumerate(self.records) if str(r.get("id", "")) == prev_id), -1)
        if restored < 0 and self.records:
            restored = max(0, min(prev_idx if prev_idx >= 0 else 0, len(self.records) - 1))

        self.refresh(restored if restored >= 0 else 0)
        if self.kind == "spouse_dialogue" and isinstance(character, dict):
            self.load_engagement(
                character.get("engagement_dialogue"),
                speaker_name=str(character.get("name", "") or ""),
            )
        self.detail_scroll.verticalScrollBar().setValue(prev_scroll)
        if isinstance(receipt, dict) and receipt.get("anchor"):
            self.focus_anchor(str(receipt["anchor"]))
        self.contextChanged.emit()


class LifePage(QObject):
    """Shared life data for the Dialogue and Schedule rule editors."""
    changed = Signal()
    contextChanged = Signal()

    def __init__(self, window=None):
        super().__init__(window)
        self.window = window
        self._character = {}
        self._life = normalize_life()
        self._engagement_present = False
        self._engagement_was_dict = False
        self._engagement_value = None
        self.editors = {}
        for kind in COLLECTIONS:
            editor = LifeRules(self, kind)
            editor.changed.connect(self.changed)
            editor.contextChanged.connect(self.contextChanged)
            self.editors[kind] = editor

    def character(self):
        if self.window is not None and hasattr(self.window, "document"):
            return deepcopy(self.window.document["character"])
        return deepcopy(self._character)

    def _on_engagement_changed(self, lines: list[str]) -> None:
        cleaned = [str(lines[0] or ""), str(lines[1] or "")]
        if not any(item.strip() for item in cleaned):
            self._engagement_value = None
            self._engagement_present = False
        elif self._engagement_was_dict:
            self._engagement_value = {"0": cleaned[0], "1": cleaned[1]}
            self._engagement_present = True
        else:
            self._engagement_value = cleaned
            self._engagement_present = True
        if self.window is not None and isinstance(getattr(self.window, "document", None), dict):
            char = self.window.document.get("character")
            if isinstance(char, dict):
                self.apply_engagement_dialogue(char)
        self.apply_engagement_dialogue(self._character)

    def dump_engagement_dialogue(self):
        return deepcopy(self._engagement_value)

    def apply_engagement_dialogue(self, character: dict) -> None:
        if not isinstance(character, dict):
            return
        if self._engagement_value is None:
            if not self._engagement_present:
                character.pop("engagement_dialogue", None)
        else:
            character["engagement_dialogue"] = deepcopy(self._engagement_value)

    def load(self, character):
        self._character = deepcopy(character) if isinstance(character, dict) else {}
        self._life = normalize_life(self._character.get("life", {}))
        raw_eng = self._character.get("engagement_dialogue")
        self._engagement_present = "engagement_dialogue" in self._character and raw_eng is not None
        self._engagement_was_dict = isinstance(raw_eng, Mapping)
        self._engagement_value = deepcopy(raw_eng) if self._engagement_present else None
        for kind, editor in self.editors.items():
            editor.load(self._life[kind])
        self.editors["spouse_dialogue"].load_engagement(
            raw_eng,
            speaker_name=str(self._character.get("name", "") or ""),
        )

    def dump(self):
        result = deepcopy(self._life)
        result.update({kind: deepcopy(editor.records) for kind, editor in self.editors.items()})
        return result

    def refresh_context(self):
        for editor in self.editors.values():
            editor.refresh_events()
            editor.update_checks()

    def workspace_context_fragment(self, kind: str | None = None) -> dict:
        target = kind if kind in self.editors else "dialogues"
        return self.editors[target].workspace_context_fragment()

    def focus_anchor(self, anchor) -> bool:
        parsed = parse_studio_anchor(anchor) if isinstance(anchor, str) else anchor
        if parsed is None or parsed.scheme != "dialogue":
            return False
        if parsed.action == "engagement" or parsed.subtab == "marriage":
            return self.editors["spouse_dialogue"].focus_anchor(parsed)
        if parsed.subtab == "reactions":
            return self.editors["dialogues"].focus_anchor(parsed)
        return False

    def refresh_from_external_edit(self, document, *, project_file=None, game_root=None, receipt=None) -> None:
        character = document.get("character", {}) if isinstance(document, dict) and isinstance(document.get("character"), dict) else (document if isinstance(document, dict) else {})
        self._character = deepcopy(character) if isinstance(character, dict) else {}
        self._life = normalize_life(self._character.get("life", {}))
        raw_eng = self._character.get("engagement_dialogue")
        self._engagement_present = "engagement_dialogue" in self._character and raw_eng is not None
        self._engagement_was_dict = isinstance(raw_eng, Mapping)
        self._engagement_value = deepcopy(raw_eng) if self._engagement_present else None
        for editor in self.editors.values():
            editor.refresh_from_external_edit(
                document,
                project_file=project_file,
                game_root=game_root,
                receipt=receipt,
            )
        self.contextChanged.emit()

    def open_issue(self, field):
        parts = field.split(".")
        if len(parts) < 2 or parts[1] not in self.editors:
            return
        kind = parts[1]
        if self.window is not None:
            self.window.open_life_editor(kind)
        editor = self.editors[kind]
        if len(parts) >= 3 and parts[2].isdigit():
            rule_idx = int(parts[2])
            if not 0 <= rule_idx < len(editor.records):
                return
            editor.list.setCurrentRow(rule_idx)
        if kind == "routines" and len(parts) >= 4 and parts[3] == "stops":
            table = editor.schedule.table
            if len(parts) >= 5 and parts[4].isdigit():
                stop_idx = int(parts[4])
                if 0 <= stop_idx < table.rowCount():
                    col = _STOP_COLUMNS.get(parts[5], 0) if len(parts) >= 6 else 0
                    table.selectRow(stop_idx)
                    table.setCurrentCell(stop_idx, col)
                    cell = table.cellWidget(stop_idx, col)
                    (cell if cell is not None else table).setFocus()
                    return
            editor.schedule.add_button.setFocus()
            return
        key = parts[-1]
        widget = editor.conditions.get(key) or editor.fields.get(key)
        if widget:
            widget.setFocus()
