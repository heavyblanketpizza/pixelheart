"""A character's journal page: who they are, what's done, and what's next."""
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QBoxLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget
from shiboken6 import isValid

from meetcute_core.locations import location_name
from meetcute_core.progress import hearts_earned, next_step
from meetcute_core.projects import ProjectError
from .craft_icons import season_emblem_pixmap
from .pixel_widgets import HeartMeter, PixelTitle, PortraitFrame, StepMedallion
from .widgets import button, card, label

NEXT_ACTION_LABELS = {
    "identity": "Set up identity",
    "dialogue": "Write conversations",
    "schedule": "Plan daily routine",
    "gifts": "Choose favorite gifts",
    "story": "Write a heart event",
    "artwork": "Add portraits && sprites",
    "home": "Decorate home",
    "export": "Check && export",
}


def _set_property(widget, name, value):
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


class _ClickableNotice(QLabel):

    clicked = Signal()

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setObjectName("notice")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class _JourneyRow(QFrame):

    clicked = Signal()

    def __init__(self, title, key, on_open, parent=None):
        super().__init__(parent)
        self.key = key
        self._state = ""
        self.setObjectName("journeyRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(10)

        self.medallion = StepMedallion(key, size=32)
        self.heart = self.medallion
        layout.addWidget(self.medallion, 0, Qt.AlignmentFlag.AlignVCenter)

        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(1)
        top_line = QHBoxLayout()
        top_line.setContentsMargins(0, 0, 0, 0)
        top_line.setSpacing(8)
        self.title_label = label(title, "sidebarName")
        top_line.addWidget(self.title_label)
        self.state_badge = label("", "badge")
        self.state_badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.state_badge.hide()
        top_line.addWidget(self.state_badge)
        top_line.addStretch()
        text.addLayout(top_line)

        self.status_label = label("", "muted", True)
        text.addWidget(self.status_label)
        layout.addLayout(text, 1)

        self.open_button = button("Open", on_open)
        self.open_button.setAccessibleName(f"Open {title}")
        layout.addWidget(self.open_button, 0, Qt.AlignmentFlag.AlignVCenter)

    def set_state(self, state):
        normalized = state if state in ("next", "done", "optional", "todo") else "todo"
        if normalized == self._state and self.medallion.state() == normalized:
            return
        self._state = normalized
        self.medallion.set_state(normalized)
        _set_property(self, "state", normalized)
        if normalized == "next":
            self.state_badge.setText("Next up")
            _set_property(self.state_badge, "tone", "info")
            self.state_badge.show()
            self.open_button.setObjectName("")
            self.open_button.setText("Open →")
        elif normalized == "done":
            self.state_badge.setText("Done")
            _set_property(self.state_badge, "tone", "success")
            self.state_badge.show()
            self.open_button.setObjectName("quiet")
            self.open_button.setText("Edit")
        elif normalized == "optional":
            self.state_badge.setText("Optional")
            _set_property(self.state_badge, "tone", "")
            self.state_badge.show()
            self.open_button.setObjectName("quiet")
            self.open_button.setText("Open")
        else:
            self.state_badge.hide()
            self.open_button.setObjectName("quiet")
            self.open_button.setText("Open")
        self.open_button.style().unpolish(self.open_button)
        self.open_button.style().polish(self.open_button)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class OverviewPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.step_buttons, self.step_status, self.step_hearts, self.step_rows = {}, {}, {}, {}
        self.stat_tiles, self.stat_values = {}, {}
        self._season = "spring"
        self._next_key = None
        self._watched_viewport = None
        self._stacked = None
        self._root_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._root_layout.setContentsMargins(0, 0, 0, 16)
        self._root_layout.setSpacing(12)

        profile, content = card()
        self.profile_card = profile
        profile.setObjectName("profile")
        profile.setMinimumWidth(184)
        profile.setMaximumWidth(244)
        content.setContentsMargins(16, 16, 16, 16)
        content.setSpacing(10)

        self._profile_header = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self._profile_header.setContentsMargins(0, 0, 0, 0)
        self._profile_header.setSpacing(10)
        self.portrait = PortraitFrame(128, clickable=True)
        self.portrait.setToolTip("Click to add or edit portraits & sprites")
        self.portrait.clicked.connect(lambda: self.window.open_section("artwork"))
        self._profile_header.addWidget(self.portrait, 0, Qt.AlignmentFlag.AlignTop)

        identity_block = QVBoxLayout()
        identity_block.setContentsMargins(0, 0, 0, 0)
        identity_block.setSpacing(6)
        self.name = PixelTitle("", 2)
        identity_block.addWidget(self.name)
        self.tagline = label("", "muted", True)
        identity_block.addWidget(self.tagline)

        birthday_row = QHBoxLayout()
        birthday_row.setContentsMargins(0, 0, 0, 0)
        birthday_row.setSpacing(6)
        self.season_icon = QLabel()
        self.season_icon.setFixedSize(16, 16)
        self.season_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        birthday_row.addWidget(self.season_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        self.birthday = label("", "muted", True)
        birthday_row.addWidget(self.birthday, 1, Qt.AlignmentFlag.AlignVCenter)
        identity_block.addLayout(birthday_row)
        self._sync_season_icon(self._season)

        self._chips_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self._chips_layout.setContentsMargins(0, 0, 0, 0)
        self._chips_layout.setSpacing(6)
        self.occupation_chip = label("", "badge", False)
        self.occupation_chip.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.occupation_chip.hide()
        self._chips_layout.addWidget(self.occupation_chip, 0, Qt.AlignmentFlag.AlignLeft)
        self.romance_chip = label("", "badge", False)
        self.romance_chip.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self._chips_layout.addWidget(self.romance_chip, 0, Qt.AlignmentFlag.AlignLeft)
        self._chips_layout.addStretch(1)
        identity_block.addLayout(self._chips_layout)
        self.home_chip = label("", "hint", True)
        identity_block.addWidget(self.home_chip)
        self._profile_header.addLayout(identity_block, 1)
        content.addLayout(self._profile_header)

        self._profile_footer = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self._profile_footer.setContentsMargins(0, 2, 0, 0)
        self._profile_footer.setSpacing(10)

        hearts_block = QVBoxLayout()
        hearts_block.setContentsMargins(0, 0, 0, 0)
        hearts_block.setSpacing(4)
        hearts_block.addWidget(label("HEARTS EARNED", "eyebrow"))
        self.meter = HeartMeter(8, 0)
        hearts_block.addWidget(self.meter)
        self.hearts_text = label("", "muted")
        hearts_block.addWidget(self.hearts_text)
        self._profile_footer.addLayout(hearts_block)

        self._stats_grid = QGridLayout()
        self._stats_grid.setContentsMargins(0, 0, 0, 0)
        self._stats_grid.setSpacing(6)
        self._stat_order = ("lines", "stops", "gifts", "events")
        for stat_key, caption, tip in (
            ("lines", "Lines", "Dialogue lines written"),
            ("stops", "Stops", "Daily routine stops"),
            ("gifts", "Gifts", "Loved and liked gifts"),
            ("events", "Events", "Heart events"),
        ):
            tile = QFrame()
            tile.setObjectName("statTile")
            tile.setToolTip(tip)
            tile.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            tile_layout = QVBoxLayout(tile)
            tile_layout.setContentsMargins(8, 6, 8, 6)
            tile_layout.setSpacing(1)
            value_label = label("0", "statusHeading")
            caption_label = label(caption, "hint")
            tile_layout.addWidget(value_label)
            tile_layout.addWidget(caption_label)
            self.stat_tiles[stat_key] = tile
            self.stat_values[stat_key] = value_label
        self._place_stats(columns=2)
        self._profile_footer.addLayout(self._stats_grid, 1)
        content.addLayout(self._profile_footer)
        self._profile_stretch = content
        content.addStretch(1)
        self._root_layout.addWidget(profile)

        column = QVBoxLayout()
        column.setSpacing(14)
        next_card, next_content = card()
        next_card.setObjectName("spotlightCard")
        self.next_card = next_card
        next_content.setContentsMargins(16, 14, 16, 14)
        next_header = QHBoxLayout()
        next_header.setContentsMargins(0, 0, 0, 0)
        next_header.setSpacing(8)
        next_header.addWidget(label("NEXT UP", "eyebrow"))
        next_header.addStretch()
        self.review_button = button("Review checks", lambda: self.window.open_section("export"), "quiet")
        next_header.addWidget(self.review_button)
        next_content.addLayout(next_header)
        self.next_title = label("", "statusHeading", True)
        next_content.addWidget(self.next_title)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.next_button = button("Set up identity", self.open_next, "primary")
        actions.addWidget(self.next_button)
        self.designer_button = button("Design with AI", lambda: self.window.open_designer())
        self.designer_button.setToolTip("Co-write your character's voice, routine, gifts, and heart events with AI.")
        actions.addWidget(self.designer_button)
        actions.addStretch()
        next_content.addLayout(actions)
        self.blockers = _ClickableNotice("")
        self.blockers.clicked.connect(lambda: self.window.open_section("export"))
        next_content.addWidget(self.blockers)
        column.addWidget(next_card)

        steps_card, steps_content = card("Your character's journey",
                                         "Each finished step earns a heart. Home is optional.")
        steps_content.setContentsMargins(16, 14, 16, 14)
        self._steps_layout = QVBoxLayout()
        self._steps_layout.setContentsMargins(0, 0, 0, 0)
        self._steps_layout.setSpacing(2)
        steps_content.addLayout(self._steps_layout)
        column.addWidget(steps_card)
        column.addStretch()
        self._root_layout.addLayout(column, 1)

    def _place_stats(self, columns: int):
        for stat_key in self._stat_order:
            self._stats_grid.removeWidget(self.stat_tiles[stat_key])
        for col in range(4):
            self._stats_grid.setColumnStretch(col, 1 if col < columns else 0)
        for index, stat_key in enumerate(self._stat_order):
            self._stats_grid.addWidget(self.stat_tiles[stat_key], index // columns, index % columns)

    def _watch_viewport(self):
        parent = self.parentWidget()
        if parent is self._watched_viewport:
            return
        if self._watched_viewport is not None and isValid(self._watched_viewport):
            self._watched_viewport.removeEventFilter(self)
        self._watched_viewport = parent if (parent is not None and isValid(parent)) else None
        if self._watched_viewport is not None:
            self._watched_viewport.installEventFilter(self)

    def _sync_responsive_layout(self):
        parent = self.parentWidget()
        width = parent.width() if parent is not None and isValid(parent) and parent.width() > 0 else self.width()
        if width <= 0:
            return
        stacked = width < 640
        if stacked == self._stacked:
            return
        self._stacked = stacked
        self._root_layout.setDirection(
            QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight
        )
        self._profile_header.setDirection(
            QBoxLayout.Direction.LeftToRight if stacked else QBoxLayout.Direction.TopToBottom
        )
        self._profile_footer.setDirection(
            QBoxLayout.Direction.LeftToRight if stacked else QBoxLayout.Direction.TopToBottom
        )
        self._chips_layout.setDirection(
            QBoxLayout.Direction.LeftToRight if (stacked and width >= 430) else QBoxLayout.Direction.TopToBottom
        )
        self._place_stats(columns=4 if stacked else 2)
        self.profile_card.setMaximumWidth(16777215 if stacked else 244)
        self.profile_card.setSizePolicy(
            QSizePolicy.Policy.Expanding if stacked else QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Preferred,
        )
        self._root_layout.invalidate()
        self.updateGeometry()

    def _sync_season_icon(self, season):
        normalized = str(season or "spring").strip().lower()
        if normalized not in ("spring", "summer", "fall", "winter"):
            normalized = "spring"
        self._season = normalized
        dpr = max(1.0, float(self.season_icon.devicePixelRatioF()))
        self.season_icon.setPixmap(season_emblem_pixmap(normalized, 16, dpr))
        self.season_icon.setProperty("season", normalized)
        self.season_icon.setAccessibleName(f"{normalized.title()} season")
        self.season_icon.setToolTip(normalized.title())

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ParentChange:
            self._watch_viewport()
            self._sync_responsive_layout()
        elif event.type() in (QEvent.Type.PaletteChange, QEvent.Type.StyleChange):
            self._sync_season_icon(self._season)

    def showEvent(self, event):
        super().showEvent(event)
        self._watch_viewport()
        self._sync_responsive_layout()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_responsive_layout()

    def eventFilter(self, watched, event):
        if (self._watched_viewport is not None
                and isValid(self._watched_viewport)
                and watched is self._watched_viewport
                and event.type() == QEvent.Type.Resize):
            self._sync_responsive_layout()
        return super().eventFilter(watched, event)

    def _ensure_rows(self, steps):
        if self.step_buttons:
            return
        for index, step in enumerate(steps):
            if index > 0:
                line = QFrame()
                line.setObjectName("journeyDivider")
                self._steps_layout.addWidget(line)
            key = step["key"]
            row = _JourneyRow(step["title"], key, lambda _=False, k=key: self.window.open_section(k))
            row.clicked.connect(lambda k=key: self.window.open_section(k))
            self._steps_layout.addWidget(row)
            self.step_rows[key] = row
            self.step_hearts[key] = row.medallion
            self.step_status[key] = row.status_label
            self.step_buttons[key] = row.open_button

    def refresh(self, steps, blockers=None):
        self._ensure_rows(steps)
        character = self.window.document["character"]
        self.name.setText(character.get("name") or "Your character")
        self.tagline.setText(character.get("tagline") or character.get("occupation") or "A story waiting to be told.")
        raw_season = str(character.get("season") or "spring").strip() or "spring"
        self.birthday.setText(f"Birthday · {raw_season.title()} {character.get('day', 1)}")
        self._sync_season_icon(raw_season)

        occupation = str(character.get("occupation") or "").strip()
        self.occupation_chip.setText(occupation)
        self.occupation_chip.setVisible(bool(occupation))
        romanceable = bool(character.get("romanceable", True))
        self.romance_chip.setText("Romanceable" if romanceable else "Friend only")
        _set_property(self.romance_chip, "tone", "accent" if romanceable else "")
        home_map = str(character.get("home_map") or "Town").strip()
        custom_places = {
            location.get("internal_name", ""): location.get("name") or location.get("internal_name", "")
            for location in self.window.document.get("world", {}).get("locations", [])
            if location.get("internal_name")
        }
        home_name = custom_places.get(home_map) or location_name(home_map)
        self.home_chip.setText(f"Home · {home_name}")

        try:
            portrait = self.window.resolved_artwork("portrait")
        except ProjectError:
            portrait = None
        self.portrait.set_portrait(portrait)

        earned = hearts_earned(steps)
        self.meter.set_value(earned, len(steps))
        self.hearts_text.setText(f"{earned} of {len(steps)} hearts")

        dialogues = character.get("dialogues")
        schedule = character.get("schedule")
        gifts = character.get("gifts") if isinstance(character.get("gifts"), dict) else {}
        loved = gifts.get("love") if isinstance(gifts.get("love"), list) else []
        liked = gifts.get("like") if isinstance(gifts.get("like"), list) else []
        events = character.get("events")
        for stat_key, count in (
            ("lines", len(dialogues) if isinstance(dialogues, list) else 0),
            ("stops", len(schedule) if isinstance(schedule, list) else 0),
            ("gifts", len(loved) + len(liked)),
            ("events", len(events) if isinstance(events, list) else 0),
        ):
            self.stat_values[stat_key].setText(str(count))

        upcoming = next_step(steps)
        self._next_key = upcoming["key"] if upcoming else "export"
        self.next_title.setText(upcoming["next_action"] if upcoming
                                else "Everything's ready. Go say hello in Stardew Valley!")
        self.next_button.setText(NEXT_ACTION_LABELS.get(self._next_key, "Open"))

        for step in steps:
            key = step["key"]
            self.step_status[key].setText(step["status"])
            if step["done"]:
                state = "done"
            elif upcoming is not None and key == upcoming["key"]:
                state = "next"
            elif step.get("optional"):
                state = "optional"
            else:
                state = "todo"
            self.step_rows[key].set_state(state)

        if blockers is not None:
            errors = sum(1 for issue in blockers if issue.get("level") == "error")
            self.blockers.setText(
                f"{errors} thing{'s' if errors != 1 else ''} to fix before they can move in."
                if errors else "Nothing is blocking them. You can put them in your game any time."
            )
            _set_property(self.blockers, "tone", "error" if errors else "success")
            self.blockers.setToolTip(
                "Click to open Check & export and fix issues" if errors else "Click to open Check & export"
            )
            self.review_button.setText("Fix issues →" if errors else "Review checks")
        self.blockers.setVisible(blockers is not None)
        self.review_button.setVisible(blockers is not None)

    def open_next(self):
        self.window.open_section(self._next_key or "identity")
