"""Authoring pages backed by ordinary character dictionaries."""

from copy import deepcopy
from pathlib import Path
import re
import uuid

from PySide6.QtCore import QEvent, QRect, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLineEdit,
    QPlainTextEdit, QComboBox, QSpinBox, QCheckBox, QListWidget, QSizePolicy,
    QSplitter, QStackedWidget, QTableWidget, QTabWidget, QHeaderView, QAbstractItemView, QDialog,
)

from .craft_icons import season_emblem_pixmap
from .skin import COLORS, ui_font
from .widgets import label, button, card, ArtworkPreview
from .birthday_calendar import BirthdayCalendar
from .location_picker import MapSelector
from .route_map import RouteMapPanel
from .schedule_time import ScheduleTime, game_minutes, game_time, install_wheel_guard
from .social_circle_page import SocialCirclePage
from .dialogue_templates import DialogueTemplateDialog
from .game_connection import game_connection
from meetcute_core.anchors import parse_studio_anchor
from meetcute_core.dialogue_templates import MAX_DIALOGUES
from meetcute_core.dialogue_keys import DAYS, build_trigger, describe_trigger, parse_trigger
from meetcute_core.gift_reactions import is_gift_dialogue
from .dialogue_tools import CodecDialogueBridge, DialogueBoxPreview, EmotionBar, TriggerPicker, portrait_frames
from meetcute_core.local_templates import LocalTemplateError, project_dialogue_folder
from meetcute_core.social_circle import serialize_social_circle
from meetcute_core.validation import infer_legacy_gender


_INTERNAL_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*\Z")
_HOME_MAP_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,79}\Z")
_IDENTITY_DEFAULTS = {
    "name": "",
    "internal_name": "",
    "tagline": "",
    "gender": "Undefined",
    "occupation": "",
    "romanceable": True,
    "manners": "neutral",
    "social_anxiety": "neutral",
    "optimism": "neutral",
    "bio": "",
    "home_map": "Town",
    "home_x": 32,
    "home_y": 62,
}


def _set_property(widget, name, val):
    if widget.property(name) != val:
        widget.setProperty(name, val)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def line(placeholder="", maximum=8000):
    widget = QLineEdit()
    widget.setPlaceholderText(placeholder)
    widget.setMaxLength(maximum)
    return widget


def combo(values):
    widget = QComboBox()
    for value in values:
        widget.addItem(value.replace("_", " ").capitalize(), value)
    return install_wheel_guard(widget)


def number(low=0, high=1000):
    widget = QSpinBox()
    widget.setRange(low, high)
    widget.setButtonSymbols(QSpinBox.ButtonSymbols.PlusMinus)
    return install_wheel_guard(widget)


def value(widget):
    if isinstance(widget, (MapSelector, TriggerPicker)):
        return widget.value()
    if isinstance(widget, QLineEdit):
        return widget.text()
    if isinstance(widget, QPlainTextEdit):
        return widget.toPlainText()
    if isinstance(widget, QComboBox):
        return widget.currentData()
    if isinstance(widget, QSpinBox):
        return widget.value()
    if isinstance(widget, QCheckBox):
        return widget.isChecked()


def set_value(widget, content):
    if isinstance(widget, (MapSelector, TriggerPicker)):
        widget.set_value(str(content))
    elif isinstance(widget, ScheduleTime):
        widget.setText(str(content))
    elif isinstance(widget, QLineEdit):
        widget.setText(str(content))
        widget.setCursorPosition(0)
    elif isinstance(widget, QPlainTextEdit):
        widget.setPlainText(str(content))
    elif isinstance(widget, QComboBox):
        index = widget.findData(content)
        if index >= 0:
            widget.setCurrentIndex(index)
    elif isinstance(widget, QSpinBox):
        if isinstance(content, bool) or content is None:
            widget.setValue(widget.minimum())
        else:
            try:
                widget.setValue(int(content))
            except (TypeError, ValueError):
                widget.setValue(widget.minimum())
    elif isinstance(widget, QCheckBox):
        widget.setChecked(bool(content))


def connect_change(widget, callback):
    if isinstance(widget, (MapSelector, TriggerPicker)):
        widget.changed.connect(callback)
    elif isinstance(widget, (QLineEdit, QPlainTextEdit)):
        widget.textChanged.connect(callback)
    elif isinstance(widget, QComboBox):
        widget.currentIndexChanged.connect(callback)
    elif isinstance(widget, QSpinBox):
        widget.valueChanged.connect(callback)
    elif isinstance(widget, QCheckBox):
        widget.toggled.connect(callback)


class IdentityPage(QWidget):
    changed = Signal()
    contextChanged = Signal()
    openDesignerRequested = Signal(str)

    _SUBTAB_KEYS = ("profile", "social")

    def __init__(self):
        super().__init__()
        self.loading = False
        self._social_dirty = False
        self._project_file: Path | None = None
        self._game_root: Path | None = None
        self._last_birthday_summary = ""
        self.fields = {
            "name": line("What should the valley call them?", 64),
            "internal_name": line("NewCharacter", 64),
            "tagline": line("A little line that captures who they are", 160),
            "gender": QComboBox(),
            "occupation": line("e.g. botanist, baker, wandering musician", 80),
            "romanceable": QCheckBox("Open to romance"),
            "manners": combo(["polite", "neutral", "rude"]),
            "social_anxiety": combo(["shy", "neutral", "outgoing"]),
            "optimism": combo(["positive", "neutral", "negative"]),
            "bio": QPlainTextEdit(),
            "home_map": MapSelector(),
            "home_x": number(), "home_y": number(),
        }
        for widget in self.fields.values():
            widget.setMinimumWidth(0)
        for caption, gender in (("Woman", "Female"), ("Man", "Male"), ("Unspecified", "Undefined")):
            self.fields["gender"].addItem(caption, gender)
        self.fields["gender"].setCurrentIndex(2)
        install_wheel_guard(self.fields["gender"])
        self.fields["gender"].setToolTip("Used by Stardew Valley's gendered dialogue. Unspecified exports as Undefined.")
        self.fields["manners"].setToolTip("How Stardew Valley describes their politeness in social metadata (polite, neutral, or rude).")
        self.fields["social_anxiety"].setToolTip("How shy or outgoing Stardew Valley marks them in town social behavior (shy, neutral, or outgoing).")
        self.fields["optimism"].setToolTip("Their general outlook in Stardew Valley's character data (positive, neutral, or negative).")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.subtabs = QTabWidget()
        self.subtabs.setDocumentMode(True)
        self.subtabs.setAccessibleName("About them tabs")
        outer.addWidget(self.subtabs, 1)

        self.profile_tab = QWidget()
        root = QVBoxLayout(self.profile_tab)
        root.setContentsMargins(0, 10, 0, 0)
        root.setSpacing(20)
        introduction = QHBoxLayout()
        introduction.setSpacing(20)
        root.addLayout(introduction)
        left = QVBoxLayout()
        left.setSpacing(20)
        introduction.addLayout(left, 3)
        basics, content = card("The basics", "Every memorable character starts with a few small details.")
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(6)
        placements = [("Display name", "name", 0, 0), ("Gender in game", "gender", 0, 1),
                      ("Occupation", "occupation", 2, 0), ("Internal name", "internal_name", 2, 1)]
        for caption, key, row, col in placements:
            caption_label = label(caption, "fieldLabel")
            if row > 0:
                caption_label.setContentsMargins(0, 6, 0, 0)
            caption_label.setBuddy(self.fields[key])
            grid.addWidget(caption_label, row, col)
            grid.addWidget(self.fields[key], row + 1, col)
        tagline_label = label("Their one-line story", "fieldLabel")
        tagline_label.setContentsMargins(0, 6, 0, 0)
        tagline_label.setBuddy(self.fields["tagline"])
        grid.addWidget(tagline_label, 4, 0, 1, 2)
        grid.addWidget(self.fields["tagline"], 5, 0, 1, 2)
        content.addLayout(grid)
        self.name_error = label("", "badge", True)
        self.name_error.setProperty("tone", "error")
        self.name_error.hide()
        content.addWidget(self.name_error)
        self.internal_name_error = label("", "badge", True)
        self.internal_name_error.setProperty("tone", "error")
        self.internal_name_error.hide()
        content.addWidget(self.internal_name_error)
        content.addWidget(label("Keep the internal name stable once a character is used in a save.", "hint", True))
        content.addWidget(self.fields["romanceable"])
        content.addWidget(label("All MEETC#TE characters are adults.", "hint"))
        left.addWidget(basics)
        birthday_card, content = card("A day of their own", "Choose an open day on the valley's calendar. Existing NPC birthdays are reserved and cannot be selected.")
        self.birthday = BirthdayCalendar()
        content.addWidget(self.birthday)
        root.addWidget(birthday_card)
        personality, content = card("A little more human", "What makes them feel like someone you could meet?")
        traits = QHBoxLayout()
        traits.setSpacing(14)
        for caption, key in [("Manners", "manners"), ("Social style", "social_anxiety"), ("Outlook", "optimism")]:
            column = QVBoxLayout()
            column.setSpacing(6)
            trait_label = label(caption, "fieldLabel")
            trait_label.setBuddy(self.fields[key])
            column.addWidget(trait_label)
            column.addWidget(self.fields[key])
            traits.addLayout(column)
        content.addLayout(traits)
        self.fields["bio"].setPlaceholderText("Their history, their habits, the thing they never talk about…")
        self.fields["bio"].setMinimumHeight(145)
        bio_label = label("Character notes", "fieldLabel")
        bio_label.setBuddy(self.fields["bio"])
        content.addWidget(bio_label)
        content.addWidget(self.fields["bio"])
        root.addWidget(personality)
        home, content = card("A place in the valley", "The map and tile where your character first appears.")
        row = QHBoxLayout()
        row.setSpacing(14)
        for caption, key in [("Home map", "home_map"), ("Tile X", "home_x"), ("Tile Y", "home_y")]:
            column = QVBoxLayout()
            column.setSpacing(6)
            home_label = label(caption, "fieldLabel")
            home_label.setBuddy(self.fields[key])
            column.addWidget(home_label)
            column.addWidget(self.fields[key])
            row.addLayout(column, 2 if key == "home_map" else 1)
            row.setAlignment(column, Qt.AlignmentFlag.AlignTop)
        content.addLayout(row)
        self.home_map_error = label("", "badge", True)
        self.home_map_error.setProperty("tone", "error")
        self.home_map_error.hide()
        content.addWidget(self.home_map_error)
        content.addWidget(label("Choose an existing location, or select Custom / mod location for one added by a mod. The tile still needs to be walkable in-game.", "hint", True))
        root.addWidget(home)
        right = QVBoxLayout()
        right.setSpacing(16)
        introduction.addLayout(right, 1)
        profile, details = card()
        profile.setObjectName("profile")
        profile.setMinimumWidth(210)
        profile.setMaximumWidth(330)
        details.addWidget(label("CHARACTER CARD", "eyebrow"))
        self.portrait = ArtworkPreview("Add a portrait in Portraits & sprites", portrait=True, clickable=True)
        self.portrait.setMinimumSize(160, 180)
        self.portrait.setFixedHeight(180)
        self.portrait.setToolTip("Click to open Portraits & sprites")
        self.portrait.clicked.connect(self._open_artwork)
        details.addWidget(self.portrait)
        self.profile_name = label("New character", "profileName", True)
        self.profile_tagline = label("A story waiting to be told.", "muted", True)
        self.profile_season_icon = label("")
        self.profile_season_icon.setFixedSize(14, 14)
        self.profile_season_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.profile_birthday = label("Spring 1", "muted")
        birthday_row = QHBoxLayout()
        birthday_row.setContentsMargins(0, 0, 0, 0)
        birthday_row.setSpacing(6)
        birthday_row.addWidget(self.profile_season_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        birthday_row.addWidget(self.profile_birthday, 1, Qt.AlignmentFlag.AlignVCenter)
        self.profile_romance = label("Adult · Open to romance", "badge", True)
        self.profile_romance.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.profile_romance.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        details.addWidget(self.profile_name)
        details.addWidget(self.profile_tagline)
        details.addSpacing(8)
        details.addLayout(birthday_row)
        details.addWidget(self.profile_romance)
        right.addWidget(profile)
        right.addStretch()

        self.social_circle = SocialCirclePage()
        self.social_circle.setMinimumHeight(460)
        self.social_circle.changed.connect(self._on_social_changed)
        self.social_circle.contextChanged.connect(self.contextChanged)
        self.social_circle.openDesignerRequested.connect(self.openDesignerRequested)

        self.subtabs.addTab(self.profile_tab, "Profile")
        self.subtabs.addTab(self.social_circle, "Social circle")
        self.subtabs.currentChanged.connect(self._on_subtab_changed)

        self._update_season_icon(self.birthday.selected_season)
        accessible_names = {
            "name": "Display name",
            "gender": "Gender in game",
            "occupation": "Occupation",
            "internal_name": "Internal name",
            "tagline": "Their one-line story",
            "romanceable": "Open to romance",
            "manners": "Manners",
            "social_anxiety": "Social style",
            "optimism": "Outlook",
            "bio": "Biography",
            "home_map": "Home map",
            "home_x": "Tile X",
            "home_y": "Tile Y",
        }
        for key, widget in self.fields.items():
            widget.setAccessibleName(accessible_names.get(key, key.replace("_", " ").capitalize()))
            connect_change(widget, self._change)
        self.birthday.date_changed.connect(self._change)

    def active_subtab(self) -> str:
        idx = self.subtabs.currentIndex()
        return self._SUBTAB_KEYS[idx] if 0 <= idx < len(self._SUBTAB_KEYS) else "profile"

    def set_active_subtab(self, tab: str) -> None:
        key = str(tab or "").strip().casefold()
        target = 1 if key == "social" else 0
        if self.subtabs.currentIndex() != target:
            self.subtabs.setCurrentIndex(target)

    def _on_subtab_changed(self, _index: int) -> None:
        if not self.loading:
            self.contextChanged.emit()

    def _on_social_changed(self) -> None:
        if self.loading:
            return
        self._social_dirty = True
        self.changed.emit()
        self.contextChanged.emit()

    def _open_artwork(self):
        window = self.window()
        if window is not None and hasattr(window, "open_section"):
            window.open_section("artwork")

    def _validate_inline(self, data):
        display_name = data.get("name", "").strip()
        if not display_name:
            name_msg = "Display name is required."
        elif "{{" in display_name:
            name_msg = "Use a plain display name without Content Patcher {{tokens}}."
        else:
            name_msg = ""
        _set_property(self.fields["name"], "error", bool(name_msg))
        self.name_error.setText(name_msg)
        self.name_error.setVisible(bool(name_msg))

        internal = data.get("internal_name", "").strip()
        if not internal:
            internal_msg = "Internal name is required."
        elif not _INTERNAL_NAME_RE.fullmatch(internal):
            internal_msg = "Internal name must start with a letter and use only letters, numbers, and underscores."
        else:
            internal_msg = ""
        _set_property(self.fields["internal_name"], "error", bool(internal_msg))
        self.internal_name_error.setText(internal_msg)
        self.internal_name_error.setVisible(bool(internal_msg))

        home_map = data.get("home_map", "").strip()
        if not home_map:
            map_msg = "Choose a home map or enter a custom map ID."
        elif not _HOME_MAP_RE.fullmatch(home_map):
            map_msg = "Home map ID must start with a letter and use only letters, numbers, underscores, dots, or hyphens."
        else:
            map_msg = ""
        picker = self.fields["home_map"]
        _set_property(picker.combo, "error", bool(map_msg))
        _set_property(picker.custom, "error", bool(map_msg))
        self.home_map_error.setText(map_msg)
        self.home_map_error.setVisible(bool(map_msg))

    def _update_season_icon(self, season):
        dpr = max(1.0, float(self.devicePixelRatioF()))
        self.profile_season_icon.setPixmap(season_emblem_pixmap(season, 14, dpr))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.PaletteChange,
            QEvent.Type.StyleChange,
            QEvent.Type.FontChange,
            QEvent.Type.ApplicationFontChange,
        ):
            self._update_season_icon(self.birthday.selected_season)
            self.portrait.update()

    def _change(self):
        self.update_preview()
        if not self.loading:
            self.changed.emit()
            birthday_summary = f"{self.birthday.selected_season.title()} {self.birthday.selected_day}"
            if birthday_summary != self._last_birthday_summary:
                self._last_birthday_summary = birthday_summary
                self.contextChanged.emit()

    def update_preview(self):
        data = self._dump_profile()
        self._validate_inline(data)
        name = data["name"].strip()
        tagline = data["tagline"].strip()
        occupation = data["occupation"].strip()
        self.profile_name.setText(name or "Your character")
        self.birthday.set_character_name(name)
        self.profile_tagline.setText(tagline or occupation or "A story waiting to be told.")
        self.profile_birthday.setText(f"Birthday · {data['season'].title()} {data['day']}")
        self._update_season_icon(data["season"])
        self.profile_romance.setText("Adult · " + ("Open to romance" if data["romanceable"] else "Romance disabled"))

    def _load_profile(self, source):
        legacy_gender = infer_legacy_gender(source.get("pronouns"))
        defaults = {**_IDENTITY_DEFAULTS, "gender": legacy_gender}
        season = source.get("season") or "spring"
        day = source.get("day") if type(source.get("day")) is int else 1
        self.birthday.set_date(season, day)
        for key, widget in self.fields.items():
            raw = source.get(key, defaults[key])
            if raw is None:
                raw = defaults[key]
            set_value(widget, raw)
        self._last_birthday_summary = f"{self.birthday.selected_season.title()} {self.birthday.selected_day}"

    def load(self, data):
        self.loading = True
        try:
            source = data if isinstance(data, dict) else {}
            self._load_profile(source)
            self._social_dirty = False
            self.social_circle.load_document(
                {"character": deepcopy(source)},
                project_file=self._project_file,
                game_root=self._game_root,
            )
        finally:
            self.loading = False
        self.update_preview()

    def load_document(self, document, *, project_file=None, game_root=None):
        """Load both Profile and Social circle from a full project document without emitting changed."""
        self.loading = True
        try:
            self._project_file = Path(project_file) if project_file else None
            self._game_root = Path(game_root) if game_root else None
            if isinstance(document, dict) and isinstance(document.get("character"), dict):
                character = document["character"]
                doc_arg = document
            else:
                character = document if isinstance(document, dict) else {}
                doc_arg = {"character": character}
            self._load_profile(character)
            self._social_dirty = False
            self.social_circle.load_document(
                doc_arg,
                project_file=self._project_file,
                game_root=self._game_root,
            )
        finally:
            self.loading = False
        self.update_preview()

    def _dump_profile(self):
        return {**{key: value(widget) for key, widget in self.fields.items()},
                "season": self.birthday.selected_season, "day": self.birthday.selected_day}

    def dump(self):
        result = self._dump_profile()
        if self._social_dirty:
            result["relationships"] = serialize_social_circle(self.social_circle.links())
        return result

    def apply_to_character(self, character):
        if isinstance(character, dict):
            character.update(self._dump_profile())
            if self._social_dirty:
                self.social_circle.apply_to_character(character)

    load_character = load
    read_character = dump

    def workspace_context_fragment(self) -> dict:
        social_frag = self.social_circle.workspace_context_fragment()
        return {
            "subtab": self.active_subtab(),
            "birthday_summary": f"{self.birthday.selected_season.title()} {self.birthday.selected_day}",
            "social_circle_count": int(social_frag.get("social_circle_count", 0)),
            "selected_social_npc": str(social_frag.get("selected_social_npc", "") or ""),
        }

    def focus_anchor(self, anchor) -> bool:
        parsed = parse_studio_anchor(anchor) if isinstance(anchor, str) else anchor
        if parsed is None or parsed.scheme != "social":
            return False
        if parsed.action == "profile" or parsed.subtab == "profile":
            self.set_active_subtab("profile")
            target = (parsed.target_id or "").strip()
            if target:
                if target in self.fields:
                    self.fields[target].setFocus()
                elif target in ("birthday", "season", "day"):
                    self.birthday.setFocus()
            return True
        self.set_active_subtab("social")
        return self.social_circle.focus_anchor(parsed)

    def refresh_from_external_edit(self, document, *, project_file=None, game_root=None, receipt=None) -> None:
        """Refresh Profile and Social circle after an AI/external edit without resetting tabs."""
        prev_tab = self.active_subtab()
        self.loading = True
        try:
            if project_file is not None:
                self._project_file = Path(project_file)
            if game_root is not None:
                self._game_root = Path(game_root)
            if isinstance(document, dict) and isinstance(document.get("character"), dict):
                character = document["character"]
                doc_arg = document
            else:
                character = document if isinstance(document, dict) else {}
                doc_arg = {"character": character}
            self._load_profile(character)
            self._social_dirty = False
            self.social_circle.refresh_from_external_edit(
                doc_arg,
                project_file=self._project_file,
                game_root=self._game_root,
                receipt=None,
            )
            self.set_active_subtab(prev_tab)
            if isinstance(receipt, dict) and receipt.get("anchor"):
                parsed = parse_studio_anchor(str(receipt["anchor"]))
                if parsed is not None and parsed.scheme == "social":
                    self.focus_anchor(parsed)
        finally:
            self.loading = False
        self.update_preview()
        self.contextChanged.emit()


class DialoguePage(QWidget):
    """List/detail editor keeps entry identities stable while reordering or editing."""
    changed = Signal()
    contextChanged = Signal()

    def __init__(self, project_window=None, *, gift_reactions=None):
        super().__init__()
        self.project_window = project_window
        self.gift_reactions = gift_reactions
        self._original_order = {}
        self.project_file = None
        self.records = []
        self.loading = False
        self.current = -1
        self.fields = {}
        self._gift_cache_key = None
        self._gift_items_cache = []
        self._gift_names_cache = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)
        self.example_prompt = label("Start from any villager’s dialogue in your game, then rewrite it in your character’s voice.", "notice", True)
        root.addWidget(self.example_prompt)
        self.project_location = label("Save your project to import local dialogue templates.", "hint", True)
        self.project_location.setTextFormat(Qt.TextFormat.PlainText)
        self.project_location.setAccessibleName("Dialogue project location")
        self.project_location.setVisible(game_connection().state() != "connected")
        root.addWidget(self.project_location)
        row = QHBoxLayout()
        self.add_button = button("+ Add dialogue", self.add, "primary")
        row.addWidget(self.add_button)
        self.examples_button = button("Load dialogue template…", self.open_examples)
        row.addWidget(self.examples_button)
        self.duplicate_button = button("Duplicate", self.duplicate)
        row.addWidget(self.duplicate_button)
        row.addStretch()
        self.remove_button = button("Remove", self.remove, "danger")
        row.addWidget(self.remove_button)
        root.addLayout(row)
        self.coverage_label = label("", "coverageStrip", True)
        self.coverage_label.setAccessibleName("Voice coverage summary")
        root.addWidget(self.coverage_label)
        splitter = QSplitter()
        list_panel = QWidget()
        list_layout = QVBoxLayout(list_panel)
        list_layout.setContentsMargins(0, 0, 0, 0)
        list_layout.setSpacing(6)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter dialogue…")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Filter everyday dialogue")
        list_layout.addWidget(self.search)
        self.no_matches = label("No matching dialogue lines.", "hint", True)
        self.no_matches.hide()
        list_layout.addWidget(self.no_matches)
        self.list = QListWidget()
        self.list.setMinimumWidth(155)
        self.list.setWordWrap(False)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setStyleSheet(
            f"QListWidget::item {{ padding: 7px 14px 7px 10px; border: 1px solid transparent; border-radius: 4px; }}"
            f"QListWidget::item:hover {{ background: {COLORS['hover']}; }}"
            f"QListWidget::item:selected {{ background: {COLORS['selected']}; color: {COLORS['text']}; border: 1px solid {COLORS['cedar_button']}; }}"
        )
        self.list.setAccessibleName("Everyday dialogue")
        list_layout.addWidget(self.list, 1)
        splitter.addWidget(list_panel)
        self.editor, content = card()
        content.setContentsMargins(14, 10, 14, 10)
        content.setSpacing(5)
        self.fields = {"trigger": TriggerPicker(items=self.gift_items, include_gifts=gift_reactions is None),
                       "text": QPlainTextEdit()}
        content.addWidget(label("When they say it", "fieldLabel"))
        content.addWidget(self.fields["trigger"])
        self.resort_notice = label("Also editable in Daily routine -> Special days -> Island Resort.", "hint", True)
        self.resort_notice.hide()
        content.addWidget(self.resort_notice)
        self.duplicate_warning = label("", "badge", True)
        self.duplicate_warning.setProperty("tone", "warning")
        self.duplicate_warning.setAccessibleName("Duplicate trigger warning")
        self.duplicate_warning.hide()
        content.addWidget(self.duplicate_warning)
        dialogue_heading = QHBoxLayout()
        dialogue_heading.setContentsMargins(0, 2, 0, 0)
        dialogue_heading.setSpacing(8)
        dialogue_heading.addWidget(label("Dialogue", "fieldLabel"))
        dialogue_tip = label("Put the cursor in a box and choose how they feel. New box continues in the next box.", "hint", True)
        dialogue_heading.addWidget(dialogue_tip, 1)
        content.addLayout(dialogue_heading)
        self.fields["text"].setPlaceholderText("Hey, {Farmer}. I was hoping I'd run into you today.")
        self.fields["text"].setFixedHeight(96)
        self.fields["text"].setMinimumWidth(0)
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
        content.addWidget(self.emotion_bar)
        content.addWidget(self.dialogue_codec.raw_banner)
        content.addWidget(self.fields["text"])
        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(6)
        meta_row.addWidget(self.dialogue_codec.box_mood_summary, 1)
        meta_row.addWidget(self.raw_code_toggle, 0, Qt.AlignmentFlag.AlignRight)
        content.addLayout(meta_row)
        content.addWidget(label("In the game's dialogue box", "muted"))
        content.addWidget(self.box)
        content.addStretch()

        self.editor_stack = QStackedWidget()
        self.editor_stack.addWidget(self.editor)
        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_layout.setContentsMargins(24, 24, 24, 24)
        empty_layout.setSpacing(10)
        empty_layout.addStretch()
        empty_title = label("No everyday dialogue yet", "sectionTitle", True)
        empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_title)
        empty_hint = label("Add a line or load a villager template to start writing their voice.", "muted", True)
        empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_hint)
        self.empty_add_button = button("+ Add dialogue", self.add, "primary")
        empty_layout.addWidget(self.empty_add_button, 0, Qt.AlignmentFlag.AlignCenter)
        empty_layout.addStretch()
        self.editor_stack.addWidget(empty)
        splitter.addWidget(self.editor_stack)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([220, 620])
        root.addWidget(splitter, 1)
        self.list.currentRowChanged.connect(self.select)
        self.search.textChanged.connect(self.apply_filter)
        self.fields["text"].cursorPositionChanged.connect(self._cursor_moved)
        for key, widget in self.fields.items():
            widget.setAccessibleName(key.replace("_", " ").capitalize())
            connect_change(widget, self.edit)
        self._update_coverage()
        if gift_reactions is not None:
            gift_reactions.changed.connect(self._update_action_states)

    def _refresh_gift_cache(self):
        gifts = getattr(self.project_window, "gifts", None)
        catalog = getattr(gifts, "catalog", None) or {}
        items_list = catalog.get("items", [])
        cache_key = (id(catalog), len(items_list))
        if cache_key != self._gift_cache_key:
            self._gift_cache_key = cache_key
            self._gift_items_cache = [
                (item["id"] if item["id"].startswith("(") else "(O)" + item["id"], item["name"])
                for item in items_list
            ]
            self._gift_names_cache = dict(self._gift_items_cache)

    def gift_items(self):
        """Gift choices for the picker: every item in this project's gift catalogue."""
        self._refresh_gift_cache()
        return list(self._gift_items_cache)

    def _place_names(self):
        if self.project_window is not None and hasattr(self.project_window, "document"):
            return {
                location.get("internal_name", ""): location.get("name") or "your place"
                for location in self.project_window.document.get("world", {}).get("locations", [])
                if location.get("internal_name")
            }
        return {}

    def title(self, record):
        self._refresh_gift_cache()
        return describe_trigger(record.get("trigger", ""), places=self._place_names(), item_names=self._gift_names_cache)

    def _update_coverage(self):
        places = self._place_names()
        has_intro = False
        weekdays, seasons, hearts = set(), set(), set()
        for record in self.records:
            spec = parse_trigger(record.get("trigger", ""), places=places)
            occasion = spec["occasion"]
            if occasion == "introduction":
                has_intro = True
            elif occasion == "weekday":
                weekdays.add(spec["day"])
                if spec["season"]:
                    seasons.add(spec["season"])
                if spec["hearts"]:
                    hearts.add(spec["hearts"])
            elif occasion == "date" and spec["season"]:
                seasons.add(spec["season"])
        intro_mark = "✓" if has_intro else "—"
        self.coverage_label.setText(
            f"Intro {intro_mark} · Weekdays {len(weekdays)}/7 · Seasons {len(seasons)}/4 · Hearts {len(hearts)}/5"
        )

    def _update_duplicate_warning(self):
        if not 0 <= self.current < len(self.records):
            self.duplicate_warning.hide()
            return
        trigger = self.records[self.current].get("trigger", "").strip()
        if not trigger:
            self.duplicate_warning.hide()
            return
        matches = sum(1 for row in self.records if row.get("trigger", "").strip() == trigger)
        if matches > 1:
            self.duplicate_warning.setText(f"Duplicate trigger · {matches} lines share {trigger}")
            self.duplicate_warning.show()
        else:
            self.duplicate_warning.hide()

    def _update_action_states(self):
        at_limit = self._at_limit()
        enabled = 0 <= self.current < len(self.records)
        self.add_button.setEnabled(not at_limit)
        self.add_button.setToolTip(
            f"Maximum of {MAX_DIALOGUES} dialogue entries reached." if at_limit else "Add a new dialogue line."
        )
        self.empty_add_button.setEnabled(not at_limit)
        self.duplicate_button.setEnabled(enabled and not at_limit)
        self.duplicate_button.setToolTip(
            f"Maximum of {MAX_DIALOGUES} dialogue entries reached." if at_limit else "Duplicate the selected dialogue line."
        )
        self.remove_button.setEnabled(enabled)

    def apply_filter(self, *_):
        query = self.search.text().strip().casefold()
        visible = 0
        for row, record in enumerate(self.records):
            item = self.list.item(row)
            if item is None:
                continue
            haystack = " ".join((item.text(), record.get("trigger", ""), record.get("text", ""))).casefold()
            matches = not query or query in haystack
            item.setHidden(not matches)
            if matches:
                visible += 1
        self.no_matches.setVisible(bool(self.records) and visible == 0)
        current_item = self.list.currentItem()
        if visible == 0:
            if self.list.currentRow() != -1:
                self.list.setCurrentRow(-1)
            if self.current != -1:
                self.select(-1)
        elif current_item is None or current_item.isHidden():
            first = next((i for i in range(self.list.count()) if not self.list.item(i).isHidden()), -1)
            if first >= 0:
                self.list.setCurrentRow(first)

    def _at_limit(self):
        count = len(self.records)
        if self.gift_reactions is not None:
            count += self.gift_reactions.dialogue_count
        return count >= MAX_DIALOGUES

    def load(self, records, *, gifts=None):
        if self.gift_reactions is None:
            self.records = deepcopy(records)
        else:
            self._original_order = {row.get("id"): i for i, row in enumerate(records)}
            self.records = [deepcopy(row) for row in records if not is_gift_dialogue(row)]
            if gifts is None:
                gifts = {"reactions": self.gift_reactions.dump_reactions()}
            self.gift_reactions.load(gifts, records)
        self.refresh(0)

    def refresh(self, selected):
        self.loading = True
        self.example_prompt.setVisible(len(self.records) <= 1)
        self.list.clear()
        for record in self.records:
            caption = self.title(record)
            self.list.addItem(caption)
            self.list.item(self.list.count() - 1).setToolTip(caption)
        self.current = -1
        self.loading = False
        self._update_coverage()
        if self.records:
            self.list.setCurrentRow(max(0, min(selected, len(self.records) - 1)))
            self.apply_filter()
        else:
            self.no_matches.hide()
            self.select(-1)
        self._update_action_states()

    def select(self, index):
        if self.loading:
            return
        self.current = index
        self.loading = True
        enabled = 0 <= index < len(self.records)
        self.editor.setEnabled(enabled)
        self.editor_stack.setCurrentIndex(1 if not self.records else 0)
        self._update_action_states()
        if enabled:
            record = self.records[index]
            trigger = record.get("trigger", "")
            self.fields["trigger"].set_value(trigger)
            self.dialogue_codec.load_canonical(record.get("text", ""))
            self.resort_notice.setVisible(str(trigger).strip().startswith("Resort"))
        else:
            self.fields["trigger"].set_value("")
            self.dialogue_codec.load_canonical("")
            self.resort_notice.hide()
        self.dialogue_codec.set_enabled(enabled)
        self.loading = False
        self.emotion_bar.sync_active()
        self._update_duplicate_warning()
        self.update_preview(reset_page=True)
        self.contextChanged.emit()

    def edit(self):
        if self.loading or self.current < 0:
            return
        trigger = self.fields["trigger"].value()
        canonical = self.dialogue_codec.sync_from_editor()
        self.records[self.current]["trigger"] = trigger
        self.records[self.current]["text"] = canonical
        self.resort_notice.setVisible(str(trigger).strip().startswith("Resort"))
        caption = self.title(self.records[self.current])
        item = self.list.item(self.current)
        item.setText(caption)
        item.setToolTip(caption)
        self._update_coverage()
        self._update_duplicate_warning()
        self.update_preview(cursor=self.fields["text"].textCursor().position())
        self.changed.emit()
        self.contextChanged.emit()

    def _cursor_moved(self):
        if self.loading or self.current < 0:
            return
        self.dialogue_codec.follow_cursor()

    def canonical_text(self) -> str:
        return self.dialogue_codec.canonical_text()

    def update_preview(self, *, reset_page=False, cursor=None):
        window = self.project_window
        name = window.document["character"].get("name", "") if window is not None and hasattr(window, "document") else ""
        self.dialogue_codec.update_preview(name=name, reset_page=reset_page, cursor_pos=cursor)

    def set_portrait(self, path):
        """Show the character's own expressions on the feeling buttons and in the box."""
        frames = portrait_frames(path)
        self.emotion_bar.set_portraits(frames)
        self.box.set_portraits(frames)

    def set_project_file(self, project_file):
        self.project_file = project_file
        connected = game_connection().state() == "connected"
        if project_file is None:
            self.project_location.setText("Save your project to import local dialogue templates.")
            self.project_location.setToolTip("")
            self.project_location.setVisible(not connected)
            self.examples_button.setToolTip("Load a villager's dialogue as a starting point.")
            return
        try:
            folder = project_dialogue_folder(project_file, create=False)
            self.project_location.setText("Local dialogue templates ready.")
            self.project_location.setToolTip(str(folder))
            self.project_location.setVisible(False)
            self.examples_button.setToolTip(f"Load a villager's dialogue as a starting point.\nLocal template folder: {folder}")
        except (LocalTemplateError, OSError) as exc:
            self.project_location.setText(str(exc))
            self.project_location.setToolTip("")
            self.project_location.setVisible(not connected)

    def open_examples(self):
        if self.project_window is not None:

            if game_connection().state() != "connected" and not self.project_window.ensure_saved():
                return
            self.set_project_file(self.project_window.project_file)
        # The template's conflict checks must see every key, including the
        # item and birthday lines shown on the other tab.
        current = self.dump()
        dialog = DialogueTemplateDialog(current, self, project_file=self.project_file)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted or dialog.imported_records is None:
                return
            records = dialog.imported_records
            if records == current:
                return
            original = {row["id"]: row for row in current}
            with QSignalBlocker(self.search):
                self.search.clear()
            self.load(records)
            selected = next((i for i, row in enumerate(self.records) if original.get(row["id"]) != row), None)
            if selected is not None:
                self.list.setCurrentRow(selected)
            elif self.gift_reactions is not None:
                changed = next((row for row in records if original.get(row["id"]) != row), None)
                if changed is not None:
                    self.project_window.open_gift_reactions(record_id=changed["id"])
            self.changed.emit()
        finally:
            dialog.deleteLater()

    def add(self):
        if self._at_limit():
            return
        record = {"id": str(uuid.uuid4())}
        used = {record.get("trigger") for record in self.records}
        trigger = next((key for key in ("Introduction", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun") if key not in used), "")
        record.update(trigger=trigger, text="")
        self.records.append(record)
        with QSignalBlocker(self.search):
            self.search.clear()
        self.refresh(len(self.records) - 1)
        self.fields["text"].setFocus()
        self.changed.emit()

    def duplicate(self):
        if self.current < 0 or self._at_limit():
            return
        record = deepcopy(self.records[self.current])
        record["id"] = str(uuid.uuid4())
        places = self._place_names()
        spec = parse_trigger(record.get("trigger", ""), places=places)
        used = {row.get("trigger", "").strip() for row in self.records}
        occasion = spec["occasion"]
        if occasion == "weekday":
            start = DAYS.index(spec["day"])
            for offset in range(1, len(DAYS)):
                candidate = build_trigger({**spec, "day": DAYS[(start + offset) % len(DAYS)]})
                if candidate not in used:
                    record["trigger"] = candidate
                    break
        elif occasion == "date":
            for offset in range(1, 28):
                day = ((spec["day"] - 1 + offset) % 28) + 1
                candidate = build_trigger({**spec, "day": day})
                if candidate not in used:
                    record["trigger"] = candidate
                    break
        self.records.append(record)
        with QSignalBlocker(self.search):
            self.search.clear()
        self.refresh(len(self.records) - 1)
        self.fields["text"].setFocus()
        self.changed.emit()

    def remove(self):
        if self.current >= 0:
            selected = self.current
            del self.records[selected]
            self.refresh(selected)
            self.changed.emit()

    def dump(self):
        rows = deepcopy(self.records)
        if self.gift_reactions is not None:
            rows.extend(self.gift_reactions.dump_dialogues())
            # Preserve the original interleaving, including imported keys and
            # their provenance. New entries follow the existing rows.
            rows.sort(key=lambda row: self._original_order.get(row.get("id"), len(self._original_order)))
        return rows

    load_dialogues = load
    read_dialogues = dump

    def workspace_context_fragment(self) -> dict:
        rec = self.records[self.current] if 0 <= self.current < len(self.records) else None
        key = str(rec.get("trigger", "") or "") if rec is not None else ""
        lbl = self.title(rec) if rec is not None else ""
        return {
            "selected_dialogue_key": key,
            "selected_dialogue_label": lbl,
            "dialogue_coverage": self.coverage_label.text(),
        }

    def focus_anchor(self, anchor) -> bool:
        parsed = parse_studio_anchor(anchor) if isinstance(anchor, str) else anchor
        if parsed is None or parsed.scheme != "dialogue" or parsed.subtab != "everyday":
            return False
        target = (parsed.target_id or "").strip()
        if not target:
            return True
        if self.search.text():
            with QSignalBlocker(self.search):
                self.search.clear()
            self.apply_filter()
        folded = target.casefold()
        match_idx = -1
        for idx, rec in enumerate(self.records):
            if str(rec.get("id", "")).strip().casefold() == folded or str(rec.get("trigger", "")).strip().casefold() == folded:
                match_idx = idx
                break
        if match_idx < 0 and target.isdigit():
            num = int(target)
            if 0 <= num < len(self.records):
                match_idx = num
        if match_idx < 0:
            return False
        self.list.setCurrentRow(match_idx)
        if self.isVisible():
            self.fields["text"].setFocus()
        return True

    def refresh_from_external_edit(self, document, *, project_file=None, game_root=None, receipt=None) -> None:
        """Refresh everyday dialogues after an external/AI edit preserving selection and scroll."""
        prev_rec = self.records[self.current] if 0 <= self.current < len(self.records) else None
        prev_id = str(prev_rec.get("id", "")) if prev_rec is not None else ""
        prev_trigger = str(prev_rec.get("trigger", "")).strip().casefold() if prev_rec is not None else ""
        prev_idx = self.current
        prev_scroll = self.list.verticalScrollBar().value()

        if project_file is not None:
            self.set_project_file(Path(project_file))
        character = document.get("character", {}) if isinstance(document, dict) and isinstance(document.get("character"), dict) else (document if isinstance(document, dict) else {})
        raw_dialogues = character.get("dialogues", []) if isinstance(character, dict) else []
        if not isinstance(raw_dialogues, list):
            raw_dialogues = []

        if self.gift_reactions is None:
            self.records = deepcopy(raw_dialogues)
        else:
            self._original_order = {row.get("id"): i for i, row in enumerate(raw_dialogues) if isinstance(row, dict)}
            self.records = [deepcopy(row) for row in raw_dialogues if isinstance(row, dict) and not is_gift_dialogue(row)]
            if hasattr(self.gift_reactions, "refresh_from_external_edit"):
                self.gift_reactions.refresh_from_external_edit(
                    document,
                    project_file=project_file,
                    game_root=game_root,
                    receipt=receipt,
                )

        restored = -1
        if prev_id:
            restored = next((i for i, r in enumerate(self.records) if str(r.get("id", "")) == prev_id), -1)
        if restored < 0 and prev_trigger:
            restored = next(
                (i for i, r in enumerate(self.records) if str(r.get("trigger", "")).strip().casefold() == prev_trigger),
                -1,
            )
        if restored < 0 and self.records:
            restored = max(0, min(prev_idx if prev_idx >= 0 else 0, len(self.records) - 1))

        self.refresh(restored if restored >= 0 else 0)
        self.list.verticalScrollBar().setValue(prev_scroll)
        if isinstance(receipt, dict) and receipt.get("anchor"):
            parsed = parse_studio_anchor(str(receipt["anchor"]))
            if parsed is not None and parsed.scheme == "dialogue" and parsed.subtab == "everyday":
                self.focus_anchor(parsed)
        self.contextChanged.emit()


class _ScheduleTable(QTableWidget):
    """Schedule grid with borderless cell styling and a calm centered empty state."""

    def __init__(self, rows, columns, parent=None, *, compact=False):
        super().__init__(rows, columns, parent)
        self._compact = compact
        self.setObjectName("scheduleTable")

    def sizeHint(self):
        return QSize(560, 138 if self._compact else 156)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.PaletteChange,
            QEvent.Type.StyleChange,
            QEvent.Type.FontChange,
            QEvent.Type.ApplicationFontChange,
        ):
            self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.rowCount() != 0:
            return
        painter = QPainter(self.viewport())
        rect = self.viewport().rect().adjusted(24, 16, -24, -16)
        if rect.width() < 40 or rect.height() < 32:
            painter.end()
            return
        title_font = ui_font(14, semibold=True)
        subtitle_font = ui_font(12)
        title_text = "No stops scheduled yet"
        subtitle_text = "Click + Add a stop to map out their day from 6:00 AM to 2:00 AM."
        flags = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap
        title_h = QFontMetrics(title_font).boundingRect(QRect(0, 0, rect.width(), 200), flags, title_text).height()
        sub_h = QFontMetrics(subtitle_font).boundingRect(QRect(0, 0, rect.width(), 200), flags, subtitle_text).height()
        gap = 6
        total_h = title_h + gap + sub_h
        top = rect.top() + max(0, (rect.height() - total_h) // 2)
        painter.setFont(title_font)
        painter.setPen(QColor(COLORS["text"]))
        painter.drawText(QRect(rect.left(), top, rect.width(), title_h + 2), flags, title_text)
        painter.setFont(subtitle_font)
        painter.setPen(QColor(COLORS["muted"]))
        painter.drawText(QRect(rect.left(), top + title_h + gap, rect.width(), sub_h + 2), flags, subtitle_text)
        painter.end()


class SchedulePage(QWidget):
    changed = Signal()

    def __init__(self, *, compact=False, notice=None):
        super().__init__()
        self._compact = compact
        self.records = []
        self.loading = False
        self._widget_rows = {}
        self.defer_map_until_visible = False
        self._map_sync_deferred = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 2, 0, 8)
        root.setSpacing(6)
        default_notice = (
            "One daily routine is the default before marriage. Add alternatives in Conditional routines. "
            "Times go in ten-minute steps from 6:00 AM to 2:00 AM, each later than the one before."
        )
        self.intro_notice = label(notice or default_notice, "notice", True)
        root.addWidget(self.intro_notice)
        row = QHBoxLayout()
        if compact:
            row.setSpacing(6)
        self.toolbar = row
        self.add_button = button("+ Add stop" if compact else "+ Add a stop", self.add, "primary")
        row.addWidget(self.add_button)
        self.sort_button = button("Sort by time", self.sort_by_time)
        self.sort_button.setToolTip("Order stops chronologically from earliest to latest.")
        row.addWidget(self.sort_button)
        self.move_up_button = button("Move up", lambda: self.move(-1))
        row.addWidget(self.move_up_button)
        self.move_down_button = button("Move down", lambda: self.move(1))
        row.addWidget(self.move_down_button)
        row.addStretch()
        self.remove_button = button("Remove" if compact else "Remove stop", self.remove, "danger")
        row.addWidget(self.remove_button)
        root.addLayout(row)
        self.order_warning = label("", "notice", True)
        self.order_warning.setProperty("tone", "warning")
        self.order_warning.setAccessibleName("Schedule time order warning")
        self.order_warning.hide()
        root.addWidget(self.order_warning)

        table_panel = QWidget()
        table_layout = QVBoxLayout(table_panel)
        table_layout.setContentsMargins(0, 0, 0, 0)
        table_layout.setSpacing(6)
        self.table = _ScheduleTable(0, 6, compact=compact)
        self.table.setHorizontalHeaderLabels(["Time", "Map", "Tile X", "Tile Y", "Facing", "Activity note"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.verticalHeader().setMinimumWidth(28)
        self._apply_column_widths()
        self.table.setMinimumHeight(124 if compact else 140)
        table_layout.addWidget(self.table, 1)
        table_layout.addWidget(label("Choose existing locations from the map selector. Custom locations must be added by a mod. Activity notes describe intent; they do not create animations.", "muted", True))

        self.map_panel = RouteMapPanel(compact=compact)
        self.map_panel.canvas.setMinimumHeight(185 if compact else 210)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.addWidget(table_panel)
        self.splitter.addWidget(self.map_panel)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([165, 255] if compact else [180, 320])
        root.addWidget(self.splitter, 1)

        self.table.currentCellChanged.connect(lambda *_: self._selection_changed())
        self.map_panel.stopSelected.connect(self.table.selectRow)
        self.map_panel.stopMoved.connect(self._move_stop)
        self.map_panel.facingChosen.connect(self._face_stop)
        self._update_row_actions()

    def _apply_column_widths(self):
        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(56)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        if self._compact:
            time_width = max(136, min(158, self.table.fontMetrics().horizontalAdvance("12:30 AM (next day)") + 32))
            for column, width in ((0, time_width), (2, 68), (3, 68), (4, 86)):
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
                self.table.setColumnWidth(column, width)
            header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
            self.table.setColumnWidth(1, 224)
            header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
            self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        else:
            time_width = max(156, min(184, self.table.fontMetrics().horizontalAdvance("12:30 AM (next day)") + 44))
            for column, width in ((0, time_width), (2, 78), (3, 78), (4, 92)):
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
                self.table.setColumnWidth(column, width)
            header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
            self.table.setColumnWidth(1, 284)
            header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.StyleChange,
            QEvent.Type.FontChange,
            QEvent.Type.ApplicationFontChange,
        ):
            self._apply_column_widths()

    @staticmethod
    def _is_bed(record):
        return str(record.get("location", "")).strip().casefold() == "bed"

    def set_map_source(self, source):
        self.map_panel.set_map_source(source)
        self._sync_map()

    def set_sprite(self, image):
        self.map_panel.set_sprite(image)
        self._sync_map()

    def _selection_changed(self):
        self._update_row_actions()
        self._sync_map()

    def showEvent(self, event):
        super().showEvent(event)
        if self._map_sync_deferred:
            self._map_sync_deferred = False
            self._sync_map()

    def _sync_map(self):
        if self.defer_map_until_visible and not self.isVisible():
            self._map_sync_deferred = True
            return
        self._map_sync_deferred = False
        row = self.table.currentRow()
        if 0 <= row < len(self.records) and self._is_bed(self.records[row]):
            self.map_panel.show_bed(
                row,
                title="Farmhouse bed (returns home)",
                note="Returns to the farmhouse bed at this time. Tile coordinates and facing aren't used.",
            )
            return
        self.map_panel.show_route(self.records, row if 0 <= row < len(self.records) else None)

    def _set_cell(self, row, column, content):
        widget = self.table.cellWidget(row, column)
        if widget is None:
            return
        self.loading = True
        try:
            set_value(widget, content)
        finally:
            self.loading = False

    def _move_stop(self, row, x, y):
        if not 0 <= row < len(self.records) or self._is_bed(self.records[row]):
            return
        if (self.records[row].get("x"), self.records[row].get("y")) == (x, y):
            return
        self.records[row].update(x=x, y=y)
        self._set_cell(row, 2, x)
        self._set_cell(row, 3, y)
        self.changed.emit()

    def _face_stop(self, row, facing):
        if not 0 <= row < len(self.records) or self._is_bed(self.records[row]):
            return
        if self.records[row].get("facing") == facing:
            return
        self.records[row]["facing"] = facing
        self._set_cell(row, 4, facing)
        self.changed.emit()

    def _watch_cell_widget(self, widget, row, column):
        targets = [widget]
        if isinstance(widget, MapSelector):
            targets.extend([widget.combo, widget.custom])
            if widget.combo.lineEdit() is not None:
                targets.append(widget.combo.lineEdit())
        elif isinstance(widget, QSpinBox) and widget.lineEdit() is not None:
            targets.append(widget.lineEdit())
        for target in targets:
            self._widget_rows[target] = (row, column)
            target.installEventFilter(self)

    def eventFilter(self, watched, event):
        if (event.type() in (QEvent.Type.FocusIn, QEvent.Type.MouseButtonPress)
                and watched in self._widget_rows and not self.loading):
            row, column = self._widget_rows[watched]
            if 0 <= row < self.table.rowCount() and self.table.currentRow() != row:
                self.table.setCurrentCell(row, column)
        return super().eventFilter(watched, event)

    def _apply_bed_state(self, row):
        if not 0 <= row < len(self.records):
            return
        bed = self._is_bed(self.records[row])
        tip = "Farmhouse bed (returns home) — tile coordinates and facing are not used." if bed else ""
        for column in (2, 3, 4):
            cell = self.table.cellWidget(row, column)
            if cell is not None:
                cell.setEnabled(not bed)
                cell.setToolTip(tip)
        activity = self.table.cellWidget(row, 5)
        if isinstance(activity, QLineEdit):
            activity.setPlaceholderText("Farmhouse bed (returns home)" if bed else "")
        picker = self.table.cellWidget(row, 1)
        if isinstance(picker, MapSelector) and bed:
            picker.setToolTip("Farmhouse bed (returns home). Tile coordinates and facing are ignored.")

    def _check_time_order(self):
        seen = {}
        bad_rows = set()
        invalid_found = False
        duplicate_found = False
        out_of_order = False
        max_minutes = None
        for row, record in enumerate(self.records):
            minutes = game_minutes(record.get("time", ""))
            if minutes is None:
                bad_rows.add(row)
                invalid_found = True
                continue
            if minutes in seen:
                bad_rows.add(seen[minutes])
                bad_rows.add(row)
                duplicate_found = True
            else:
                seen[minutes] = row
            if max_minutes is not None and minutes < max_minutes:
                bad_rows.add(row)
                out_of_order = True
            else:
                max_minutes = minutes
        for row in range(self.table.rowCount()):
            picker = self.table.cellWidget(row, 0)
            if picker is not None:
                _set_property(picker, "error", row in bad_rows)
        messages = []
        if invalid_found:
            messages.append("Some stops use an invalid time — choose a ten-minute time from 6:00 AM to 2:00 AM.")
        if duplicate_found and out_of_order:
            messages.append("Some stops share the same time or are out of order. Adjust duplicate times and click Sort by time.")
        elif duplicate_found:
            messages.append("Two or more stops share the same time. Each stop needs its own time.")
        elif out_of_order:
            messages.append("Stops are out of chronological order. Click Sort by time to fix them.")
        if messages:
            self.order_warning.setText(" ".join(messages))
            self.order_warning.show()
        else:
            self.order_warning.hide()

    def load(self, records, *, selected_row=0):
        self.records = deepcopy(records)
        self.render(selected_row=selected_row if self.records else None)

    def render(self, selected_row=None):
        self.loading = True
        self._widget_rows.clear()
        self.table.setRowCount(0)
        for row, record in enumerate(self.records):
            self.table.insertRow(row)
            for column, key in enumerate(("time", "location", "x", "y", "facing", "activity")):
                widget = number() if key in ("x", "y") else combo(["up", "right", "down", "left"]) if key == "facing" else MapSelector(compact=True) if key == "location" else ScheduleTime() if key == "time" else line(maximum=300)
                content = record.get(key, 0 if key in ("x", "y") else "")
                if key == "facing" and str(content) in ("0", "1", "2", "3"):
                    content = ("up", "right", "down", "left")[int(content)]
                set_value(widget, content)
                widget.setAccessibleName(f"Stop {row + 1} {key}")
                widget.setProperty("row", row)
                widget.setProperty("field", key)
                connect_change(widget, lambda *args, w=widget: self.edit(w))
                self.table.setCellWidget(row, column, widget)
                self._watch_cell_widget(widget, row, column)
            picker = self.table.cellWidget(row, 1)
            picker.combo.currentIndexChanged.connect(lambda _, r=row: self._size_map_row(r))
            self._size_map_row(row)
            self._apply_bed_state(row)
        if self.records:
            target = 0 if selected_row is None else max(0, min(selected_row, len(self.records) - 1))
            self.table.setCurrentCell(target, 0)
            self.table.selectRow(target)
        self._update_add_button()
        self._check_time_order()
        self.loading = False
        self._update_row_actions()
        self._sync_map()
        self.table.viewport().update()

    def _update_add_button(self):
        can_add = len(self.records) < 100
        self.add_button.setEnabled(can_add)
        self.add_button.setToolTip(
            "Maximum of 100 stops reached." if not can_add
            else "Add a stop to the daily routine."
        )

    def _update_row_actions(self):
        row = self.table.currentRow()
        valid = 0 <= row < len(self.records)
        self.move_up_button.setEnabled(valid and row > 0)
        self.move_down_button.setEnabled(valid and row < len(self.records) - 1)
        self.remove_button.setEnabled(valid)
        self.sort_button.setEnabled(len(self.records) >= 2)

    def _size_map_row(self, row):
        picker = self.table.cellWidget(row, 1)
        height = max(42, picker.combo.sizeHint().height() + 8)
        if picker.combo.currentIndex() == picker.custom_index:
            height = max(
                height + picker.layout().spacing() + picker.custom.sizeHint().height(),
                picker.sizeHint().height() + 4,
            )
        self.table.setRowHeight(row, height)

    def edit(self, widget):
        if not self.loading:
            row = widget.property("row")
            field = widget.property("field")
            self.records[row][field] = value(widget)
            if field == "location":
                self._apply_bed_state(row)
            self._update_add_button()
            self._check_time_order()
            self._sync_map()
            self.changed.emit()

    def _next_stop_time_and_index(self):
        if not self.records:
            return "600", 0
        last_time = game_minutes(self.records[-1].get("time", "600"))
        if last_time is None:
            return game_time(420), len(self.records)
        if last_time < 1560:
            return game_time(min(1560, last_time + 60)), len(self.records)
        used = {game_minutes(row.get("time", "")) for row in self.records}
        candidates = []
        if len(self.records) >= 2:
            prev = game_minutes(self.records[-2].get("time", ""))
            if prev is not None and prev < 1550:
                candidates.append(min(1550, prev + 60))
                mid = ((prev + 1560) // 20) * 10
                if prev < mid < 1560:
                    candidates.append(mid)
        candidates.extend(range(1500, 359, -60))
        candidates.extend(range(1550, 359, -10))
        chosen = next((minute for minute in candidates if minute not in used), 1500)
        insert_at = next(
            (idx for idx, row in enumerate(self.records)
             if (game_minutes(row.get("time", "")) or 0) > chosen),
            len(self.records),
        )
        return game_time(chosen), insert_at

    def add(self):
        if len(self.records) >= 100:
            return
        next_time, insert_at = self._next_stop_time_and_index()
        anchor = self.records[insert_at - 1] if insert_at > 0 else (self.records[0] if self.records else {})
        if self._is_bed(anchor):
            anchor = next((row for row in reversed(self.records) if not self._is_bed(row)), {})
        new_stop = {
            "id": str(uuid.uuid4()),
            "time": next_time,
            "location": anchor.get("location", "Town"),
            "x": anchor.get("x", 32),
            "y": anchor.get("y", 62),
            "facing": anchor.get("facing", "down"),
            "activity": "",
        }
        self.records.insert(insert_at, new_stop)
        self.render(selected_row=insert_at)
        self.changed.emit()

    def sort_by_time(self):
        if len(self.records) < 2:
            return
        current_row = self.table.currentRow()
        selected_id = self.records[current_row].get("id") if 0 <= current_row < len(self.records) else None
        ordered = sorted(
            self.records,
            key=lambda row: (game_minutes(row.get("time", "")) if game_minutes(row.get("time", "")) is not None else 99999),
        )
        if ordered == self.records:
            return
        self.records = ordered
        new_row = next((i for i, row in enumerate(self.records) if selected_id is not None and row.get("id") == selected_id), 0)
        self.render(selected_row=new_row)
        self.changed.emit()

    def move(self, step):
        row = self.table.currentRow()
        if row >= 0 and 0 <= row + step < len(self.records):
            self.records[row], self.records[row + step] = self.records[row + step], self.records[row]
            self.render(selected_row=row + step)
            self.changed.emit()

    def remove(self):
        row = self.table.currentRow()
        if row >= 0:
            del self.records[row]
            next_row = min(row, len(self.records) - 1) if self.records else None
            self.render(selected_row=next_row)
            self.changed.emit()

    def dump(self):
        return deepcopy(self.records)
