"""Plain-language authoring for daily life, changing routines, and marriage."""
from copy import deepcopy
import re
import uuid

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QListWidget, QSplitter, QScrollArea, QComboBox, QCheckBox, QPlainTextEdit,
    QStackedWidget,
)

from meetcute_core.life import (
    COLLECTIONS, MOMENTS, SEASONS, WEEKDAYS, DAY_NAMES, normalize_life,
    new_life_record, life_issues,
)
from .editors import SchedulePage, line, number, set_value, value, connect_change
from .schedule_time import install_wheel_guard
from .widgets import button, card, label
from .dialogue_tools import DialogueBoxPreview, EmotionBar, portrait_frames


_PREVIEW_TAGS = re.compile(r"#\$[be]#|\$(?:[hsula]|\d+)")
_STOP_COLUMNS = {"time": 0, "location": 1, "x": 2, "y": 3, "facing": 4, "activity": 5}


def _choices(options):
    widget = QComboBox()
    for caption, data in options:
        widget.addItem(caption, data)
    widget.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    widget.setMinimumContentsLength(12)
    return install_wheel_guard(widget)


def _preview_snippet(text, limit=44):
    cleaned = " ".join(_PREVIEW_TAGS.sub(" ", text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit - 1].rstrip() + "…"


class LifeRules(QWidget):
    changed = Signal()

    def __init__(self, page, kind):
        super().__init__()
        self.page, self.kind = page, kind
        self.records, self.current, self.loading, self.removed = [], -1, False, None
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
        self.list.setMinimumWidth(180)
        self.list.setMaximumWidth(280)
        self.list.setAccessibleName(captions[kind] + " rules")
        self.list.currentRowChanged.connect(self.select)
        splitter.addWidget(self.list)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.detail = QWidget()
        detail = QVBoxLayout(self.detail)
        detail.setContentsMargins(12, 4, 8, 8)
        detail.setSpacing(8)
        name_placeholder = "What changes for this routine?" if kind == "routines" else "What changes for this conversation?"
        self.fields = {"name": line(name_placeholder, 100), "enabled": QCheckBox("Include this rule in the next mod export")}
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
            self.fields["text"].setPlaceholderText("Write their words.")
            self.fields["text"].setFixedHeight(104)
            self.fields["text"].setAccessibleName("Their dialogue")
            self.emotion_bar = EmotionBar(self.fields["text"])
            detail.addWidget(self.emotion_bar)
            detail.addWidget(self.fields["text"])
            self.box = DialogueBoxPreview()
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
        self.update_box(cursor=self.fields["text"].textCursor().position())

    def _cursor_moved(self):
        if self.loading or self.current < 0:
            return
        self.box.follow_cursor(self.fields["text"].toPlainText(), self.fields["text"].textCursor().position())

    def update_box(self, *, reset_page=False, cursor=None):
        window = getattr(self.page, "window", None)
        document = getattr(window, "document", None)
        name = document["character"].get("name", "") if isinstance(document, dict) else ""
        self.box.set_dialogue(self.fields["text"].toPlainText(), name=name, reset_page=reset_page, cursor=cursor)

    def set_portrait(self, path):
        if hasattr(self, "box"):
            frames = portrait_frames(path)
            self.emotion_bar.set_portraits(frames)
            self.box.set_portraits(frames)

    def select(self, index):
        if self.loading:
            return
        self.current = index
        self.detail_stack.setCurrentIndex(0 if index >= 0 else 1)
        self._update_row_actions()
        if index < 0:
            return
        self.loading = True
        row = self.records[index]
        for key, widget in self.fields.items():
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
            row[key] = value(widget)
        row["conditions"].update({key: value(widget) for key, widget in self.conditions.items()})
        if self.kind == "routines":
            row["stops"] = self.schedule.dump()
            self._update_home_button()
        self.list.item(self.current).setText(self.caption(row))
        self.changed.emit()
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


class LifePage(QObject):
    """Shared life data for the Dialogue and Schedule rule editors."""
    changed = Signal()

    def __init__(self, window=None):
        super().__init__(window)
        self.window = window
        self._character = {}
        self._life = normalize_life()
        self.editors = {}
        for kind in COLLECTIONS:
            editor = LifeRules(self, kind)
            editor.changed.connect(self.changed)
            self.editors[kind] = editor

    def character(self):
        if self.window is not None and hasattr(self.window, "document"):
            return deepcopy(self.window.document["character"])
        return deepcopy(self._character)

    def load(self, character):
        self._character = deepcopy(character)
        self._life = normalize_life(character.get("life", {}))
        for kind, editor in self.editors.items():
            editor.load(self._life[kind])

    def dump(self):
        result = deepcopy(self._life)
        result.update({kind: deepcopy(editor.records) for kind, editor in self.editors.items()})
        return result

    def refresh_context(self):
        for editor in self.editors.values():
            editor.refresh_events()
            editor.update_checks()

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
