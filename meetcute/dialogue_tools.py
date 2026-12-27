"""Dialogue in plain words: when a line is said, how they feel, and how it looks in the game's box."""
from __future__ import annotations

from pathlib import Path
import re

from PySide6.QtCore import QEvent, QRect, QRectF, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QPainter, QPen, QPixmap, QTextCursor, QTextOption
from PySide6.QtWidgets import (
    QBoxLayout, QComboBox, QCompleter, QGridLayout, QHBoxLayout, QLineEdit, QMenu, QToolButton,
    QSizePolicy, QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)

from meetcute_core.dialogue_keys import DAY_NAMES, DAYS, HEARTS, OCCASIONS, SEASONS, build_trigger, parse_trigger
from meetcute_core.dialogue_pages import BOX_LINES, EMOTIONS, dialogue_pages, set_emotion
from meetcute_core.exporting import DIALOGUE_KEY
from meetcute_core.gift_reactions import is_gift_dialogue
from .location_picker import MapSelector
from .schedule_time import install_wheel_guard
from .skin import COLORS, display_font, display_font_family, easy_read_enabled, ui_font
from .widgets import button, label


_BREAK = re.compile(r"#\$[be]#")
_TRAILING = re.compile(r"\s*\$([hsula]|\d+)\s*\Z")
_LETTERS = {emotion.command[1]: emotion.index for emotion in EMOTIONS if emotion.command[1].isalpha()}


def _set_error(widget, active):
    if widget.property("error") != active:
        widget.setProperty("error", active)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def _segment_bounds(text, cursor):
    cursor = max(0, min(cursor, len(text)))
    start, end = 0, len(text)
    index = 0
    for match in _BREAK.finditer(text):
        if match.end() <= cursor:
            start = match.end()
            index += 1
        else:
            end = match.start()
            break
    return index, start, end


def active_emotion_index(text, cursor):
    """Portrait frame index active in the dialogue box containing ``cursor``."""
    _, start, end = _segment_bounds(text, cursor)
    match = _TRAILING.search(text[start:end])
    if match is None:
        return 0
    token = match[1]
    if token in _LETTERS:
        return _LETTERS[token]
    stripped = token.lstrip("0") or "0"
    return -1 if len(stripped) > 6 else int(stripped)


def cursor_box_index(text, cursor):
    """Box index in ``dialogue_pages(text)`` corresponding to ``cursor``."""
    if not text:
        return 0
    cursor = max(0, min(cursor, len(text)))
    seg_index, seg_start, _ = _segment_bounds(text, cursor)
    parts = _BREAK.split(text)
    page = 0
    for part in parts[:seg_index]:
        page += max(1, len(dialogue_pages(part)))
    current_part = parts[seg_index] if seg_index < len(parts) else ""
    seg_pages = max(1, len(dialogue_pages(current_part)))
    if seg_pages > 1:
        prefix = current_part[:max(0, cursor - seg_start)]
        prefix_pages = len(dialogue_pages(prefix))
        if prefix_pages > 1:
            page += min(seg_pages - 1, prefix_pages - 1)
    return page


def portrait_frames(path):
    """The expressions of a portrait sheet (two columns of square frames), in game order."""
    sheet = QPixmap(str(path)) if path and Path(path).is_file() else QPixmap()
    if sheet.isNull() or sheet.width() < 2:
        return []
    size = sheet.width() // 2
    return [sheet.copy(column * size, row * size, size, size)
            for row in range(sheet.height() // size) for column in range(2)]


def _combo(choices, name):
    widget = QComboBox()
    for caption, data in choices:
        widget.addItem(caption, data)
    widget.setAccessibleName(name)

    widget.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    widget.setMinimumContentsLength(6)
    return install_wheel_guard(widget)


class TriggerPicker(QWidget):
    """Choose when a line is said in plain words; the game key is shown underneath.

    ``items`` returns ``[(qualified item ID, name)]`` for the gift list.
    """

    changed = Signal()

    def __init__(self, parent=None, *, items=None, include_gifts=True):
        super().__init__(parent)
        self._include_gifts = include_gifts
        self._items = items or (lambda: [])
        self._loaded_items = None
        self._loading = False
        self._key = ""
        self._previous_occasion = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)
        self._controls_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._controls_layout.setContentsMargins(0, 0, 0, 0)
        self._controls_layout.setSpacing(6)
        self.occasion = _combo([(caption, key) for key, caption in OCCASIONS.items()
                                if include_gifts or key not in ("gift", "birthday_gift")], "When they say it")
        self._controls_layout.addWidget(self.occasion, 2)
        self.stack = QStackedWidget()
        self.stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self._controls_layout.addWidget(self.stack, 3)
        root.addLayout(self._controls_layout)
        self.pages = {}

        self._page("introduction", [])
        self._page("resort", [])
        self.day = _combo([(DAY_NAMES[day] + "s", day) for day in DAYS], "Day of the week")
        self.season = _combo([("Any season", "")] + [(season.title(), season) for season in SEASONS], "Season")
        self.hearts = _combo([("Any friendship", 0)] + [("10 hearts" if h == 10 else f"{h}+ hearts", h) for h in HEARTS[1:]],
                             "Hearts")
        self._page("weekday", [self.day, self.season, self.hearts])
        self.date_season = _combo([(season.title(), season) for season in SEASONS], "Season")
        self.date_day = QSpinBox()
        self.date_day.setRange(1, 28)
        self.date_day.setAccessibleName("Day of the month")
        install_wheel_guard(self.date_day)
        self._page("date", [self.date_season, self.date_day])
        self.place = MapSelector("Saloon", compact=True)
        self.place_day = _combo([("Any day", "")] + [(DAY_NAMES[day] + "s", day) for day in DAYS], "Day at this place")
        self._page("place", [self.place, self.place_day])
        self.gift = QComboBox()
        self.gift.setEditable(True)
        self.gift.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.gift.setAccessibleName("Gift")
        self.gift.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.gift.setMinimumContentsLength(12)
        self.gift.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.gift.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.gift.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.gift.lineEdit().setPlaceholderText("Search by item name, or type an item ID like (O)109")
        self.gift.lineEdit().setClearButtonEnabled(True)
        install_wheel_guard(self.gift)
        self._page("gift", [self.gift])
        self.birthday = _combo([("They like it", True), ("They don't like it", False)], "Birthday gift")
        self._page("birthday_gift", [self.birthday])
        self.other = QLineEdit()
        self.other.setMaxLength(120)
        self.other.setPlaceholderText("A game dialogue key, e.g. Resort_Bar")
        self.other.setAccessibleName("Game dialogue key")
        self._page("other", [self.other])

        self.key_label = label("", "hint")
        self.key_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self.key_label)
        self.occasion.currentIndexChanged.connect(self._occasion_changed)
        for widget in (self.day, self.season, self.hearts, self.date_season, self.place_day, self.birthday):
            widget.currentIndexChanged.connect(self._edited)
        self.date_day.valueChanged.connect(self._edited)
        self.place.changed.connect(self._edited)
        self.gift.currentIndexChanged.connect(self._edited)
        self.gift.lineEdit().textChanged.connect(self._gift_text_changed)
        self.gift.lineEdit().editingFinished.connect(self._commit_gift)
        self.other.textChanged.connect(self._edited)
        self._fill_items()
        self.set_value("Introduction")

    def showEvent(self, event):
        super().showEvent(event)
        self._fill_items()
        self._sync_controls_direction()

    def _sync_controls_direction(self):
        direction = QBoxLayout.Direction.LeftToRight if self.width() >= 560 else QBoxLayout.Direction.TopToBottom
        if self._controls_layout.direction() != direction:
            self._controls_layout.setDirection(direction)

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        occ = self.occasion.minimumSizeHint()
        cur = self.stack.currentWidget()
        cur_w = cur.minimumSizeHint().width() if cur is not None else 0
        stacked_w = max(occ.width(), cur_w, 180)
        return QSize(min(hint.width(), stacked_w), hint.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_controls_direction()

    def _page(self, key, widgets):
        page = QWidget()
        layout = QHBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        for widget in widgets:
            layout.addWidget(widget, 2 if widget in (getattr(self, "place", None), getattr(self, "gift", None),
                                                    getattr(self, "other", None)) else 1)
        if not widgets:
            layout.addWidget(label("Said once, when you first meet.", "hint"))
        self.pages[key] = self.stack.addWidget(page)

    def _reset_gift(self):
        with QSignalBlocker(self.gift), QSignalBlocker(self.gift.lineEdit()):
            self.gift.setCurrentIndex(-1)
            self.gift.clearEditText()

    def _fill_items(self, *, force=False):
        if not self._include_gifts:
            return
        items = list(self._items())
        if not force and self._loaded_items == items and self.gift.count() == len(items):
            return
        self._loaded_items = items
        current_index = self.gift.currentIndex()
        current_data = self.gift.currentData() if current_index >= 0 else None
        current_text = self.gift.currentText()
        with QSignalBlocker(self.gift), QSignalBlocker(self.gift.lineEdit()):
            self.gift.clear()
            for identity, name in items:
                self.gift.addItem(f"{name} · {identity}", identity)
            if current_data is not None:
                found = self.gift.findData(current_data)
                self.gift.setCurrentIndex(found)
                if found < 0 and current_text.strip():
                    self.gift.setEditText(current_text)
            elif current_text.strip():
                self.gift.setCurrentIndex(-1)
                self.gift.setEditText(current_text)
            else:
                self.gift.setCurrentIndex(-1)
                self.gift.clearEditText()

    def _gift_value(self):
        text = self.gift.currentText().strip()
        if not text:
            return ""
        index = self.gift.currentIndex()
        data = self.gift.currentData()
        if index >= 0 and data is not None and self.gift.itemText(index) == text:
            return data
        folded = text.casefold()
        for row in range(self.gift.count()):
            item_data = self.gift.itemData(row)
            item_text = self.gift.itemText(row)
            item_name = item_text.split(" · ", 1)[0].strip()
            if folded in (item_text.casefold(), item_name.casefold(), str(item_data).casefold()):
                return item_data
        if "·" not in text:
            match = self.gift.findText(text, Qt.MatchFlag.MatchStartsWith)
            if match >= 0:
                return self.gift.itemData(match)
        return text

    def _gift_text_changed(self, text):
        if self._loading:
            return
        stripped = text.strip()
        if not stripped:
            with QSignalBlocker(self.gift), QSignalBlocker(self.gift.lineEdit()):
                self.gift.setCurrentIndex(-1)
            self._edited()
            return
        folded = stripped.casefold()
        for row in range(self.gift.count()):
            item_data = self.gift.itemData(row)
            item_text = self.gift.itemText(row)
            item_name = item_text.split(" · ", 1)[0].strip()
            if folded in (item_text.casefold(), item_name.casefold(), str(item_data).casefold()):
                self._edited()
                return
        if stripped.startswith("(") and ")" in stripped:
            self._edited()

    def _commit_gift(self):
        if self._loading:
            return
        text = self.gift.currentText().strip()
        if not text:
            self._reset_gift()
        else:
            resolved = self._gift_value()
            found = self.gift.findData(resolved)
            with QSignalBlocker(self.gift), QSignalBlocker(self.gift.lineEdit()):
                if found >= 0:
                    self.gift.setCurrentIndex(found)
                else:
                    self.gift.setCurrentIndex(-1)
                    self.gift.setEditText(text)
        self._edited()

    def _spec(self):
        occasion = self.occasion.currentData()
        if occasion == "weekday":
            return {"occasion": occasion, "day": self.day.currentData(), "season": self.season.currentData(),
                    "hearts": self.hearts.currentData()}
        if occasion == "date":
            return {"occasion": occasion, "season": self.date_season.currentData(), "day": self.date_day.value()}
        if occasion == "place":
            return {"occasion": occasion, "location": self.place.value(), "day": self.place_day.currentData()}
        if occasion == "gift":
            return {"occasion": occasion, "item": self._gift_value()}
        if occasion == "birthday_gift":
            return {"occasion": occasion, "liked": self.birthday.currentData()}
        if occasion == "other":
            return {"occasion": occasion, "key": self.other.text()}
        return {"occasion": "resort" if occasion == "resort" else "introduction"}

    def value(self):
        return self._key

    def text(self):
        return self._key

    def _show_key(self, problem=""):
        occasion = self.occasion.currentData()
        _set_error(self.gift, bool(problem) and occasion == "gift")
        _set_error(self.other, bool(problem) and occasion == "other")
        place_error = bool(problem) and occasion == "place"
        _set_error(self.place, place_error)
        _set_error(self.place.combo, place_error)
        _set_error(self.place.custom, place_error)
        if problem:
            text = f"{problem} Until then this line keeps the game key {self._key}." if self._key else problem
        else:
            text = f"Game key: {self._key}" if self._key else "Game key: not chosen yet"
        self.key_label.setText(text)

    def _occasion_changed(self, *_):
        occasion = self.occasion.currentData()
        previous = self._previous_occasion
        self._previous_occasion = occasion
        if not self._loading:
            if previous == "gift" and occasion != "gift":
                self._reset_gift()
            elif occasion == "gift" and previous != "gift":
                self._fill_items()
                self._reset_gift()
        elif occasion == "gift":
            self._fill_items()
        self.stack.setCurrentIndex(self.pages[occasion])
        if occasion == "other" and not self._loading:
            with QSignalBlocker(self.other):
                self.other.setText(self._key)
        self._edited()

    def _edited(self, *_):
        if self._loading:
            return
        spec = self._spec()
        try:
            key = build_trigger(spec)
        except ValueError as error:
            self._show_key(str(error))
            return
        if spec["occasion"] == "other":
            cleaned = key.strip()
            if not cleaned:
                self._show_key("Enter a game dialogue key, such as Resort_Bar.")
                return
            if not DIALOGUE_KEY.fullmatch(cleaned):
                self._show_key("Use letters, numbers, and _ . * ( ) + : - with no spaces, e.g. Resort_Bar.")
                return
            if not self._include_gifts and is_gift_dialogue({"trigger": cleaned}):
                self._show_key("Write this line in Conversations → Gift reactions.")
                return
            key = cleaned
        elif spec["occasion"] == "place":
            if not DIALOGUE_KEY.fullmatch(key):
                self._show_key("Choose a valid place ID without spaces, such as Saloon.")
                return
        changed = key != self._key
        self._key = key
        self._show_key()
        if changed:
            self.changed.emit()

    def set_value(self, key):
        """Show a saved key without reporting a change."""
        key = key if isinstance(key, str) else ""
        places = getattr(self.place, "_extra_locations", {})
        spec = parse_trigger(key, places=places)
        if not self._include_gifts and spec["occasion"] in ("gift", "birthday_gift"):
            spec = {"occasion": "other", "key": key}
        self._loading = True
        try:
            occasion = spec["occasion"]
            if occasion == "gift":
                self._fill_items()
            else:
                self._reset_gift()
            self._previous_occasion = occasion
            self.occasion.setCurrentIndex(self.occasion.findData(occasion))
            self.stack.setCurrentIndex(self.pages[occasion])
            if occasion == "weekday":
                self.day.setCurrentIndex(self.day.findData(spec["day"]))
                self.season.setCurrentIndex(self.season.findData(spec["season"]))
                self.hearts.setCurrentIndex(self.hearts.findData(spec["hearts"]))
            elif occasion == "date":
                self.date_season.setCurrentIndex(self.date_season.findData(spec["season"]))
                self.date_day.setValue(spec["day"])
            elif occasion == "place":
                self.place.set_value(spec["location"])
                self.place_day.setCurrentIndex(self.place_day.findData(spec["day"]))
            elif occasion == "gift":
                with QSignalBlocker(self.gift), QSignalBlocker(self.gift.lineEdit()):
                    index = self.gift.findData(spec["item"])
                    if index >= 0:
                        self.gift.setCurrentIndex(index)
                    else:
                        self.gift.setCurrentIndex(-1)
                        self.gift.setEditText(spec["item"])
            elif occasion == "birthday_gift":
                self.birthday.setCurrentIndex(self.birthday.findData(spec["liked"]))
            elif occasion == "other":
                with QSignalBlocker(self.other):
                    self.other.setText(key)
        finally:
            self._loading = False
        self._key = key
        problem = ""
        if spec["occasion"] == "other" and key.strip() and not DIALOGUE_KEY.fullmatch(key.strip()):
            problem = "Use letters, numbers, and _ . * ( ) + : - with no spaces, e.g. Resort_Bar."
        self._show_key(problem)

    def set_trigger(self, key):
        self.set_value(key)

    def setText(self, key):
        self.set_value(key)


class EmotionBar(QWidget):
    """Feeling buttons, plus New box, Next talk, and Farmer's name, acting on a dialogue text box.

    ``compact`` gives one **Feeling** menu for narrow panels; ``buttons`` then
    holds its actions instead of tool buttons.
    """

    def __init__(self, edit, parent=None, *, compact=False):
        super().__init__(parent)
        self.edit = edit
        self.compact = compact
        self._index_buttons = {}
        self._custom_widgets = []
        self._custom_actions = []
        if compact:
            self._build_menu()
        else:
            self._build_toolbar()
        self.edit.cursorPositionChanged.connect(self.sync_active)
        self.edit.textChanged.connect(self.sync_active)
        self.sync_active()

    def _feeling_button(self, text, command, tooltip, accessible):
        widget = QToolButton()
        widget.setObjectName("painterToggle")
        widget.setText(text)
        widget.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        widget.setCheckable(True)
        widget.setIconSize(QSize(22, 22))
        widget.setToolTip(tooltip)
        widget.setAccessibleName(accessible)
        widget.clicked.connect(lambda _=False, cmd=command: self.set_emotion(cmd))
        return widget

    def _token_button(self, text, snippet, tooltip):
        widget = QToolButton()
        widget.setObjectName("painterToggle")
        widget.setText(text)
        widget.setToolTip(tooltip)
        widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        widget.clicked.connect(lambda _=False, token=snippet: self.insert(token))
        return widget

    def _build_toolbar(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)

        self._columns = 6
        self._base_widgets = []
        self.feelings_layout = QGridLayout()
        self.feelings_layout.setContentsMargins(0, 0, 0, 0)
        self.feelings_layout.setHorizontalSpacing(5)
        self.feelings_layout.setVerticalSpacing(4)
        layout.addLayout(self.feelings_layout)
        self.buttons = {}
        for emotion in EMOTIONS:
            widget = self._feeling_button(
                emotion.label,
                emotion.command,
                f"Show their {emotion.label.lower()} portrait in this box ({emotion.command})",
                f"{emotion.label} expression",
            )
            self._base_widgets.append(widget)
            self.buttons[emotion.key] = widget
            self._index_buttons[emotion.index] = widget
        self._reflow_feelings(self._columns)

        inserts = QHBoxLayout()
        inserts.setContentsMargins(0, 0, 0, 0)
        inserts.setSpacing(6)
        self.new_box = self._token_button("New box", "#$b#", "Continue in a new dialogue box (#$b#)")
        self.next_talk = self._token_button("Next talk", "#$e#", "Say the next part the next time you talk (#$e#)")
        self.farmer = self._token_button("Farmer's name", "@", "Insert the player's name (@)")
        inserts.addWidget(self.new_box)
        inserts.addWidget(self.next_talk)
        inserts.addWidget(self.farmer)
        inserts.addStretch()
        layout.addLayout(inserts)

    def _reflow_feelings(self, columns):
        if self.compact:
            return
        self._columns = columns
        all_widgets = [*self._base_widgets, *self._custom_widgets]
        for widget in all_widgets:
            self.feelings_layout.removeWidget(widget)
        for col in range(7):
            self.feelings_layout.setColumnStretch(col, 1 if col == columns else 0)
        for position, widget in enumerate(all_widgets):
            self.feelings_layout.addWidget(widget, position // columns, position % columns)
        self.updateGeometry()

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        if self.compact:
            return hint
        return QSize(min(hint.width(), 220), hint.height())

    def _sync_columns(self):
        if self.compact:
            return
        w = self.width()
        target = 6 if w >= 580 else (3 if w >= 310 else 2)
        if target != self._columns:
            self._reflow_feelings(target)

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_columns()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_columns()

    def _build_menu(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.menu_button = QToolButton()
        self.menu_button.setText("Feeling")
        self.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu_button.setAccessibleName("Feeling and dialogue helpers")
        self._menu = QMenu(self.menu_button)
        self.buttons = {}
        for emotion in EMOTIONS:
            action = self._menu.addAction(emotion.label, lambda command=emotion.command: self.set_emotion(command))
            action.setCheckable(True)
            action.setToolTip(f"Show their {emotion.label.lower()} portrait in this box ({emotion.command})")
            self.buttons[emotion.key] = action
            self._index_buttons[emotion.index] = action
        self._custom_separator = self._menu.addSeparator()
        self.new_box = self._menu.addAction("New box", lambda: self.insert("#$b#"))
        self.next_talk = self._menu.addAction("Next talk", lambda: self.insert("#$e#"))
        self.farmer = self._menu.addAction("Farmer's name", lambda: self.insert("@"))
        self.menu_button.setMenu(self._menu)
        layout.addWidget(self.menu_button)
        layout.addStretch()

    def set_portraits(self, frames):
        for emotion in EMOTIONS:
            frame = frames[emotion.index] if emotion.index < len(frames) else None
            self.buttons[emotion.key].setIcon(QIcon(frame) if frame is not None else QIcon())
        self._set_custom_frames(frames[len(EMOTIONS):])
        self.sync_active()

    def _set_custom_frames(self, extra_frames):
        if self.compact:
            for action in self._custom_actions:
                self._menu.removeAction(action)
            self._custom_actions.clear()
            for idx in list(self._index_buttons):
                if idx >= len(EMOTIONS):
                    self._index_buttons.pop(idx, None)
            for offset, frame in enumerate(extra_frames):
                frame_idx = len(EMOTIONS) + offset
                command = f"${frame_idx}"
                action = self._menu.addAction(QIcon(frame), f"Frame {frame_idx} ({command})")
                action.setCheckable(True)
                action.triggered.connect(lambda _=False, cmd=command: self.set_emotion(cmd))
                self._menu.insertAction(self._custom_separator, action)
                self._custom_actions.append(action)
                self._index_buttons[frame_idx] = action
            return

        for widget in self._custom_widgets:
            self.feelings_layout.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        self._custom_widgets.clear()
        for idx in list(self._index_buttons):
            if idx >= len(EMOTIONS):
                self._index_buttons.pop(idx, None)
        for offset, frame in enumerate(extra_frames):
            frame_idx = len(EMOTIONS) + offset
            command = f"${frame_idx}"
            widget = self._feeling_button(
                f"#{frame_idx}",
                command,
                f"Show custom portrait frame {frame_idx} ({command})",
                f"Portrait frame {frame_idx} expression",
            )
            widget.setIcon(QIcon(frame))
            self._custom_widgets.append(widget)
            self._index_buttons[frame_idx] = widget
        self._reflow_feelings(self._columns)

    def sync_active(self):
        active = active_emotion_index(self.edit.toPlainText(), self.edit.textCursor().position())
        for index, control in self._index_buttons.items():
            control.setChecked(index == active)

    def _replace_all(self, text, position):
        cursor = self.edit.textCursor()
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText(text)
        cursor.endEditBlock()
        cursor.setPosition(min(position, len(text)))
        self.edit.setTextCursor(cursor)
        self.edit.setFocus()

    def set_emotion(self, command):
        text, position = set_emotion(self.edit.toPlainText(), self.edit.textCursor().position(), command)
        if text != self.edit.toPlainText():
            self._replace_all(text, position)
        self.sync_active()

    def insert(self, snippet):
        self.edit.insertPlainText(snippet)
        self.edit.setFocus()


_WOOD_SUN = "#e5a854"
_WOOD_SHADE = "#b87528"
_WOOD_GRAIN = "#c88231"
_WOOD_SEAM = "#7c431f"
_WOOD_PEG = "#6d381a"
_PORTRAIT_SHADE = "#a86522"
_PORTRAIT_BAY = "#f5e7cb"
_PORTRAIT_BAY_GLEAM = "#fbf2df"
_PORTRAIT_MAT = "#f7ebd0"
_PORTRAIT_EMPTY = "#efe0bf"
_PAPER_GLEAM = "#fffdf6"
_PAPER_SHADE = "#f3e6cc"
_NAMEPLATE_BORDER = "#8c5627"
_NAMEPLATE_SHADE = "#e8d6b2"
_ADVANCE_GLEAM = "#fab79a"
_ADVANCE_TRIANGLE = (
    "ooooooooo",
    "ohrrrrrro",
    ".orrrrro.",
    "..orrro..",
    "...oro...",
    "....o....",
)


def _draw_wood_frame(painter, rect, *, px=2, fill=None):
    x, y = rect.x(), rect.y()
    w = (rect.width() // px) * px
    h = (rect.height() // px) * px
    if w < 12 * px or h < 12 * px:
        painter.fillRect(rect, QColor(fill or COLORS["dialogue_paper"]))
        return rect

    walnut = QColor(COLORS["wood_outer"])
    honey = QColor(COLORS["wood_mid"])
    honey_sun = QColor(_WOOD_SUN)
    honey_shade = QColor(_WOOD_SHADE)
    honey_grain = QColor(_WOOD_GRAIN)
    butter = QColor(COLORS["wood_lip"])
    seam = QColor(_WOOD_SEAM)
    peg = QColor(_WOOD_PEG)
    parchment = QColor(fill or COLORS["dialogue_paper"])

    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    shadow = QColor(49, 31, 19, 36)
    painter.fillRect(x + 2 * px, y + h, w - 3 * px, px, shadow)
    painter.fillRect(x + w, y + 2 * px, px, h - 2 * px, shadow)

    painter.fillRect(x + px, y, w - 2 * px, h, walnut)
    painter.fillRect(x, y + px, w, h - 2 * px, walnut)

    painter.fillRect(x + 2 * px, y + px, w - 4 * px, h - 2 * px, honey)
    painter.fillRect(x + px, y + 2 * px, w - 2 * px, h - 4 * px, honey)

    painter.fillRect(x + 2 * px, y + px, w - 4 * px, px, honey_sun)
    painter.fillRect(x + px, y + 2 * px, px, h - 4 * px, honey_sun)
    painter.fillRect(x + 2 * px, y + h - 2 * px, w - 4 * px, px, honey_shade)
    painter.fillRect(x + w - 2 * px, y + 2 * px, px, h - 4 * px, honey_shade)

    for gx in range(x + 6 * px, x + w - 8 * px, 14 * px):
        painter.fillRect(gx, y + 2 * px, min(5 * px, x + w - 4 * px - gx), px, honey_grain)
        if gx + 4 * px < x + w - 4 * px:
            painter.fillRect(gx + 4 * px, y + h - 3 * px, min(6 * px, x + w - 4 * px - (gx + 4 * px)), px, honey_grain)

    painter.fillRect(x + 3 * px, y + 3 * px, w - 6 * px, px, butter)
    painter.fillRect(x + 3 * px, y + 3 * px, px, h - 6 * px, butter)
    painter.fillRect(x + 3 * px, y + h - 4 * px, w - 6 * px, px, honey_shade)
    painter.fillRect(x + w - 4 * px, y + 3 * px, px, h - 6 * px, honey_shade)

    painter.fillRect(x + 4 * px, y + 4 * px, w - 8 * px, h - 8 * px, seam)

    inner = QRect(x + 5 * px, y + 5 * px, w - 10 * px, h - 10 * px)
    painter.fillRect(inner, parchment)
    painter.fillRect(inner.x(), inner.y(), inner.width(), px, QColor(_PAPER_GLEAM))
    painter.fillRect(inner.x(), inner.bottom() - px + 1, inner.width(), px, QColor(_PAPER_SHADE))

    for rx, ry in (
        (x + 2 * px, y + 2 * px),
        (x + w - 3 * px, y + 2 * px),
        (x + 2 * px, y + h - 3 * px),
        (x + w - 3 * px, y + h - 3 * px),
    ):
        painter.fillRect(rx, ry, px, px, peg)
    painter.fillRect(x + 3 * px, y + 3 * px, px, px, butter)
    return inner


class _BoxCanvas(QWidget):
    def __init__(self, preview):
        super().__init__(preview)
        self.preview = preview
        self.setMinimumHeight(156)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self):
        return QSize(560, 156)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.PaletteChange,
            QEvent.Type.StyleChange,
            QEvent.Type.FontChange,
            QEvent.Type.ApplicationFontChange,
        ):
            self.update()

    def paintEvent(self, event):
        preview = self.preview
        painter = QPainter(self)
        try:
            self._paint_box(painter, preview)
        finally:
            painter.end()

    def _paint_box(self, painter, preview):
        px = 2
        box_rect = self.rect().adjusted(2, 2, -4, -4)
        if box_rect.width() < 80 or box_rect.height() < 60:
            return

        use_easy = easy_read_enabled()
        hint_font = ui_font(11)
        text_font = ui_font(15)
        name_font = display_font(15)
        if use_easy:
            hint_font.setPixelSize(12)
            text_font.setPixelSize(16)
            name_font.setFamily(display_font_family(True))
            name_font.setBold(True)

        inner = _draw_wood_frame(painter, box_rect, px=px, fill=COLORS["dialogue_paper"])
        if inner.width() < 40 or inner.height() < 40:
            return

        divider_w = 5 * px
        min_panel = 108 if inner.width() < 400 else 124
        panel_w = min(168, max(min_panel, inner.width() // 3))
        panel_w = min(panel_w, max(64, inner.width() - divider_w - 40))
        panel_w = (panel_w // px) * px
        div_x = inner.right() - panel_w - divider_w + 1

        right_bay = QRect(div_x + divider_w, inner.y(), inner.right() - (div_x + divider_w) + 1, inner.height())
        painter.fillRect(right_bay, QColor(_PORTRAIT_BAY))
        painter.fillRect(right_bay.x(), right_bay.y(), right_bay.width(), px, QColor(_PORTRAIT_BAY_GLEAM))

        for offset, color in enumerate((_WOOD_SEAM, COLORS["wood_lip"], COLORS["wood_mid"], _WOOD_SHADE, _WOOD_SEAM)):
            painter.fillRect(div_x + offset * px, inner.y(), px, inner.height(), QColor(color))

        plate_h = 28 if use_easy else 26
        frame_pad = 3 * px
        max_inner = min(
            right_bay.width() - 20 - frame_pad * 2,
            right_bay.height() - plate_h - 14 - frame_pad * 2,
        )
        frame_inner_size = max(48, (max(48, max_inner) // 8) * 8)
        frame_outer_size = frame_inner_size + frame_pad * 2
        if frame_outer_size > right_bay.width() - 8:
            frame_inner_size = max(32, ((right_bay.width() - 8 - frame_pad * 2) // px) * px)
            frame_outer_size = frame_inner_size + frame_pad * 2
        if frame_outer_size + plate_h + 6 > right_bay.height():
            frame_inner_size = max(32, ((right_bay.height() - plate_h - 8 - frame_pad * 2) // px) * px)
            frame_outer_size = frame_inner_size + frame_pad * 2

        total_stack = frame_outer_size + 6 + plate_h
        fx = right_bay.x() + (right_bay.width() - frame_outer_size) // 2
        fy = right_bay.y() + max(4, (right_bay.height() - total_stack) // 2)
        fx = (fx // px) * px
        fy = (fy // px) * px

        painter.fillRect(fx, fy, frame_outer_size, frame_outer_size, QColor(COLORS["wood_outer"]))
        painter.fillRect(fx + px, fy + px, frame_outer_size - 2 * px, frame_outer_size - 2 * px, QColor(COLORS["wood_mid"]))
        painter.fillRect(fx + px, fy + px, frame_outer_size - 2 * px, px, QColor(COLORS["wood_lip"]))
        painter.fillRect(fx + px, fy + px, px, frame_outer_size - 2 * px, QColor(COLORS["wood_lip"]))
        painter.fillRect(fx + px, fy + frame_outer_size - 2 * px, frame_outer_size - 2 * px, px, QColor(_PORTRAIT_SHADE))
        painter.fillRect(fx + frame_outer_size - 2 * px, fy + px, px, frame_outer_size - 2 * px, QColor(_PORTRAIT_SHADE))
        painter.fillRect(fx + 2 * px, fy + 2 * px, frame_outer_size - 4 * px, frame_outer_size - 4 * px, QColor(_WOOD_SEAM))

        page = preview.current()
        frames = preview.frames
        missing_frame = page is not None and bool(frames) and page.portrait >= len(frames)
        art_rect = QRect(fx + frame_pad, fy + frame_pad, frame_inner_size, frame_inner_size)
        if missing_frame:
            painter.fillRect(art_rect, QColor(COLORS["warning_soft"]))
            painter.setPen(QPen(QColor(COLORS["warning_rule"]), 2))
            painter.drawRect(art_rect.adjusted(1, 1, -1, -1))
            painter.setFont(hint_font)
            painter.setPen(QColor(COLORS["warning"]))
            painter.drawText(
                art_rect.adjusted(6, 6, -6, -6),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                f"Missing\nframe ${page.portrait}",
            )
        elif page is not None and page.portrait < len(frames) and not frames[page.portrait].isNull():
            painter.fillRect(art_rect, QColor(_PORTRAIT_MAT))
            # Draw the original directly at the display's pixel density.
            frame = frames[page.portrait]
            smooth = frame.width() > max(64, art_rect.width() * painter.device().devicePixelRatioF())
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, smooth)
            painter.drawPixmap(art_rect, frame)
        else:
            painter.fillRect(art_rect, QColor(_PORTRAIT_EMPTY))
            painter.setFont(hint_font)
            painter.setPen(QColor(COLORS["muted"]))
            if page is None:
                caption = "Portrait"
            else:
                caption = next((e.label for e in EMOTIONS if e.index == page.portrait), f"Frame ${page.portrait}")
            painter.drawText(
                art_rect.adjusted(6, 6, -6, -6),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                caption,
            )

        plate_w = min(right_bay.width() - 14, max(frame_outer_size + 4, 112))
        plate_w = max(40, (plate_w // px) * px)
        plate_x = right_bay.x() + (right_bay.width() - plate_w) // 2
        plate_y = min(fy + frame_outer_size + 6, right_bay.bottom() - plate_h - 2)
        painter.fillRect(plate_x, plate_y, plate_w, plate_h, QColor(_NAMEPLATE_BORDER))
        painter.fillRect(plate_x + px, plate_y + px, plate_w - 2 * px, plate_h - 2 * px, QColor(COLORS["dialogue_paper"]))
        painter.fillRect(plate_x + px, plate_y + px, plate_w - 2 * px, px, QColor(COLORS["input"]))
        painter.fillRect(plate_x + px, plate_y + plate_h - 2 * px, plate_w - 2 * px, px, QColor(_NAMEPLATE_SHADE))

        painter.setFont(name_font)
        painter.setPen(QColor(COLORS["text"]))
        name_rect = QRect(plate_x + 4, plate_y + 1, plate_w - 8, plate_h - 2)
        elided_name = painter.fontMetrics().elidedText(preview.name or "Their name", Qt.TextElideMode.ElideRight, name_rect.width())
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignCenter, elided_name)

        text_pad_x = 12 if inner.width() < 420 else 16
        text_pad_y = 10 if use_easy else 12
        bottom_reserve = 10 if page is not None else 0
        text_area = QRect(
            inner.x() + text_pad_x,
            inner.y() + text_pad_y,
            max(20, div_x - inner.x() - text_pad_x * 2),
            max(20, inner.height() - text_pad_y * 2 - bottom_reserve),
        )
        lines = page.lines if page is not None else ("Your dialogue will appear here.",)
        text_body = "\n".join(lines[:BOX_LINES])
        wrap_flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap
        fit_font = ui_font(15)
        if use_easy:
            fit_font.setPixelSize(16)
        while fit_font.pixelSize() > 11:
            bounds = QFontMetrics(fit_font).boundingRect(
                QRect(0, 0, text_area.width(), 10000), wrap_flags, text_body,
            )
            if bounds.height() <= text_area.height():
                break
            fit_font.setPixelSize(fit_font.pixelSize() - 1)
        painter.setFont(fit_font)
        painter.setPen(QColor(COLORS["muted"] if page is not None and page.raw else COLORS["text"]))
        option = QTextOption(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        painter.save()
        painter.setClipRect(text_area)
        painter.drawText(QRectF(text_area), text_body, option)
        painter.restore()

        if page is not None:
            tri_w = len(_ADVANCE_TRIANGLE[0]) * px
            tri_h = len(_ADVANCE_TRIANGLE) * px
            tx = div_x - tri_w - 12
            ty = inner.bottom() - tri_h - 8
            if tx > inner.x() + 6 and ty > inner.y() + 6:
                tri_palette = {
                    "o": QColor(COLORS["wood_outer"]),
                    "h": QColor(_ADVANCE_GLEAM),
                    "r": QColor(COLORS["accent"]),
                }
                for ry, row in enumerate(_ADVANCE_TRIANGLE):
                    for rx, cell in enumerate(row):
                        if cell in tri_palette:
                            painter.fillRect(tx + rx * px, ty + ry * px, px, px, tri_palette[cell])


class DialogueBoxPreview(QWidget):
    """The line as the game's dialogue box shows it, one box at a time."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pages, self.page, self.name, self.frames = [], 0, "", []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        self.canvas = _BoxCanvas(self)
        self.canvas.setAccessibleName("Dialogue box preview")
        layout.addWidget(self.canvas)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.previous = button("◀", lambda: self.show_page(self.page - 1), "woodArrow")
        self.previous.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.previous.setAccessibleName("Previous box")
        self.next = button("▶", lambda: self.show_page(self.page + 1), "woodArrow")
        self.next.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.next.setAccessibleName("Next box")
        self.position = label("", "hint")
        row.addWidget(self.previous)
        row.addWidget(self.position)
        row.addWidget(self.next)
        row.addStretch()
        layout.addLayout(row)
        self.note = label("", "hint", True)
        layout.addWidget(self.note)
        self.set_dialogue("")

    def page_count(self):
        return len(self.pages)

    def current(self):
        return self.pages[self.page] if self.pages else None

    def set_portraits(self, frames):
        self.frames = list(frames)
        self.show_page(self.page)

    def set_dialogue(self, text, *, name=None, reset_page=False, cursor=None):
        if name is not None:
            self.name = name
        self.pages = dialogue_pages(text)
        if reset_page:
            target = 0
        elif cursor is not None and self.pages:
            target = cursor_box_index(text, cursor)
        else:
            target = min(self.page, max(0, len(self.pages) - 1))
        self.show_page(target)

    def follow_cursor(self, text, cursor):
        if not self.pages:
            return
        target = cursor_box_index(text, cursor)
        if target != self.page:
            self.show_page(target)

    def show_page(self, index):
        self.page = max(0, min(index, len(self.pages) - 1)) if self.pages else 0
        page = self.current()
        self.previous.setEnabled(self.page > 0)
        self.next.setEnabled(self.page + 1 < len(self.pages))
        if page is None:
            self.position.setText("No boxes yet")
        else:
            where = f"Box {self.page + 1} of {len(self.pages)}"
            if page.new_conversation:
                where += " · next time you talk"
            elif page.continued:
                where += " · continues automatically"
            self.position.setText(where)
        notes = ["Line breaks are approximate; the game measures its own font."]
        if page is not None and self.frames and page.portrait >= len(self.frames):
            notes.insert(0, f"Portrait frame ${page.portrait} is outside your {len(self.frames)}-frame sheet.")
        if page is not None and page.raw:
            notes.insert(0, "Game commands in this box are shown as written.")
        self.note.setText(" ".join(notes))
        self.canvas.update()
