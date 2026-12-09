"""The first thing a player sees: their game, their characters, and a way to start."""
from collections import Counter
from pathlib import Path
import uuid

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox,
    QScrollArea, QSizePolicy, QSpacerItem, QVBoxLayout, QWidget,
)

from meetcute_core.library import (
    TRASH_NAME, character_folder, default_library_root, edited_ago, internal_name_for,
    library_projects, library_roots, new_project_path, project_card, workspace_projects_root,
)
from meetcute_core.projects import ProjectError, copy_project, load_project
from .craft_icons import completion_seal_pixmap
from .game_connection import content_patcher_status, game_connection, open_find_game
from .pixel_widgets import HeartMeter, PixelTitle, PortraitFrame
from .theme import heart_icon
from .widgets import button, card, label

MAX_CARDS = 12
SEARCH_THRESHOLD = 4


def _set_tone(widget, tone):
    value = tone or ""
    if widget.property("tone") != value:
        widget.setProperty("tone", value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def _truncate_tagline(text, limit=96):
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= limit:
        return cleaned, False
    cut = cleaned[:limit].rsplit(" ", 1)[0].rstrip(" ,.;:-")
    return (cut or cleaned[: limit - 1]) + "…", True


class CharacterCard(QFrame):
    """One character: portrait, name, hearts earned, tagline, and when they were last edited."""

    def __init__(self, summary, window, place=""):
        super().__init__()
        self.setObjectName("panel")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.window = window
        self.path, self.error = summary["path"], summary["error"]
        name = summary["name"]
        if self.error:
            self.setProperty("tone", "error")
        else:
            self.setProperty("clickable", True)
            self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(14)
        self.portrait = PortraitFrame(64, clickable=False)
        self.portrait.set_portrait(summary.get("portrait"))
        layout.addWidget(self.portrait, 0, Qt.AlignmentFlag.AlignTop)

        self.open_button = button("Open", self._open)
        self.open_button.setAccessibleName(f"Open {name}")
        self.open_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.open_button.setVisible(not self.error)
        self.remove_button = button("Remove from list", lambda: window.welcome.remove(self.path), "quiet")
        self.remove_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.remove_button.setVisible(bool(self.error))
        self.menu = QMenu(self)
        self.duplicate_action = None
        self.remove_action = None
        if not self.error:
            self.duplicate_action = self.menu.addAction(
                "Duplicate character",
                lambda: window.welcome.duplicate(self.path, name),
            )
            self.remove_action = self.menu.addAction("Remove from list", lambda: window.welcome.remove(self.path))
        self.trash_action = None
        if character_folder(self.path) is not None:
            self.trash_action = self.menu.addAction(
                f"Move to {TRASH_NAME}…",
                lambda: window.welcome.trash(self.path, name),
            )
        self.more_button = button("⋯", self.show_menu, "quiet")
        self.more_button.setAccessibleName(f"More for {name}")
        self.more_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.more_button.setToolTip(
            f"Duplicate, remove from list, or move to the {TRASH_NAME}"
            if not self.error
            else f"Move to the {TRASH_NAME}"
        )
        self.more_button.setVisible(not (self.error and self.trash_action is None))

        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(4)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.name = label(name, "sectionTitle", True)
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header.addWidget(self.name, 1, Qt.AlignmentFlag.AlignVCenter)

        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(4)
        controls.addWidget(self.open_button, 0, Qt.AlignmentFlag.AlignVCenter)
        controls.addWidget(self.remove_button, 0, Qt.AlignmentFlag.AlignVCenter)
        controls.addWidget(self.more_button, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addLayout(controls, 0)
        text.addLayout(header)

        hearts_row = QHBoxLayout()
        hearts_row.setContentsMargins(0, 0, 0, 0)
        hearts_row.setSpacing(6)
        self.meter = HeartMeter(summary["total"], summary["hearts"])
        hearts_row.addWidget(self.meter, 0, Qt.AlignmentFlag.AlignVCenter)
        if not self.error:
            hearts_row.addWidget(label(f"{summary['hearts']}/{summary['total']}", "hint"), 0, Qt.AlignmentFlag.AlignVCenter)
        hearts_row.addStretch()
        text.addLayout(hearts_row)

        raw_tagline = "" if self.error else str(summary.get("tagline") or "").strip()
        short_tagline, truncated = _truncate_tagline(raw_tagline)
        self.tagline = label(short_tagline, "muted", True)
        if truncated:
            self.tagline.setToolTip(raw_tagline)
        self.tagline.setVisible(bool(short_tagline))
        text.addWidget(self.tagline)
        detail = self.error or (edited_ago(summary["modified"]) if summary.get("modified") else "")
        self.detail = label(" · ".join(part for part in (place, detail) if part), "hint" if short_tagline else "muted", True)
        self.detail.setToolTip(str(self.path))
        text.addWidget(self.detail)
        text.addStretch()
        layout.addLayout(text, 1)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(
            lambda point: self.menu.popup(self.mapToGlobal(point)) if self.menu.actions() else None
        )

    def _open(self):
        if not self.error:
            self.window.open_path(str(self.path))

    def mouseReleaseEvent(self, event):
        if (not self.error
                and event.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self._open()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def show_menu(self):
        self.menu.popup(self.more_button.mapToGlobal(self.more_button.rect().bottomLeft()))


class WelcomePage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.setObjectName("welcome")
        self.window = window
        self.cards = []
        self._all_summaries = []
        self._show_all = False
        self._columns = 2
        self._status_seal_state = "todo"
        self._global_connections = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        viewport = QWidget()
        scroll.setWidget(viewport)
        shell = QHBoxLayout(viewport)
        shell.setContentsMargins(32, 0, 32, 0)
        shell.setSpacing(0)
        shell.addItem(QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum))
        page = QWidget()
        page.setMaximumWidth(980)
        page.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        shell.addWidget(page, 1)
        shell.addItem(QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum))
        root = QVBoxLayout(page)
        root.setContentsMargins(16, 24, 16, 24)
        root.setSpacing(14)
        masthead = QVBoxLayout()
        masthead.setSpacing(3)
        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(0, 0, 0, 0)
        brand_row.setSpacing(10)
        brand_heart = label("")
        brand_heart.setPixmap(heart_icon(36).pixmap(36, 36))
        brand_heart.setFixedSize(36, 36)
        brand_row.addWidget(brand_heart, 0, Qt.AlignmentFlag.AlignVCenter)
        self.title = PixelTitle("MEETC#TE", 3)
        brand_row.addWidget(self.title, 1, Qt.AlignmentFlag.AlignVCenter)
        masthead.addLayout(brand_row)
        masthead.addWidget(label("Make a new friend for Stardew Valley.", "muted", True))
        root.addLayout(masthead)

        self.status_card = QFrame()
        self.status_card.setObjectName("card")
        self.status_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._status_layout = QHBoxLayout(self.status_card)
        self._status_layout.setContentsMargins(12, 10, 14, 10)
        self._status_layout.setSpacing(10)
        self.status_seal = QLabel()
        self.status_seal.setFixedSize(18, 18)
        self.status_seal.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status_layout.addWidget(self.status_seal, 0, Qt.AlignmentFlag.AlignVCenter)
        status_text = QVBoxLayout()
        status_text.setContentsMargins(0, 0, 0, 0)
        status_text.setSpacing(2)
        self.game_status = label("", "sidebarName", True)
        self.tools_status = label("", "muted", True)
        status_text.addWidget(self.game_status)
        status_text.addWidget(self.tools_status)
        self._status_layout.addLayout(status_text, 1)
        self.find_button = button("Find Stardew Valley…", self.find_game)
        self._status_layout.addWidget(self.find_button, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(self.status_card)

        root.addSpacing(2)
        heading = QHBoxLayout()
        heading.addWidget(label("Your characters", "title"))
        heading.addStretch()
        self.open_button = button("Open another…", window.open_dialog, "quiet")
        self.new_button = button("New character", window.start_new_character, "primary")
        heading.addWidget(self.open_button)
        heading.addWidget(self.new_button)
        root.addLayout(heading)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search your characters…")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search characters")
        self.search.setProperty("projectHistoryTransient", True)
        self.search.textChanged.connect(self._render_cards)
        self.search.hide()
        root.addWidget(self.search)

        self.empty, empty_content = card(
            "Welcome to your character studio",
            "Start with a blank notebook or pick a cozy Stardew Valley archetype — you can change every detail later.",
        )
        self.empty_new_button = button("Create your first character", window.start_new_character, "primary")
        empty_content.addWidget(self.empty_new_button, 0, Qt.AlignmentFlag.AlignLeft)
        root.addWidget(self.empty)

        self.no_matches = label("No characters match your search.", "muted", True)
        self.no_matches.hide()
        root.addWidget(self.no_matches)

        self.grid = QGridLayout()
        self.grid.setSpacing(12)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1)
        root.addLayout(self.grid)

        self.show_all_button = button("Show all characters", self._toggle_show_all, "quiet")
        self.show_all_button.hide()
        root.addWidget(self.show_all_button, 0, Qt.AlignmentFlag.AlignLeft)

        root.addStretch(1)
        root.addWidget(label("Your characters stay on your computer · An unofficial fan tool for Stardew Valley", "hint", True))
        self._global_connections.append(game_connection().changed.connect(self.refresh_game))
        self.refresh()

    def disconnect_signals(self):
        """Disconnect global signal hooks cleanly and idempotently."""
        for conn in self._global_connections:
            if conn:
                QObject.disconnect(conn)
        self._global_connections.clear()

    def _sync_status_seal(self, state):
        self._status_seal_state = state
        dpr = max(1.0, float(self.status_seal.devicePixelRatioF()))
        self.status_seal.setPixmap(completion_seal_pixmap(state, 18, dpr))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.StyleChange):
            self._sync_status_seal(self._status_seal_state)

    def find_game(self):
        open_find_game(self.window)
        self.refresh_game()

    def refresh_game(self):
        connection = game_connection()
        state = connection.state()
        connected = state == "connected"
        self.game_status.setText(connection.message())
        tools = connection.tools_message()
        self._status_layout.setContentsMargins(12, 10, 14, 10)
        if connected:
            compact_tools = " · ".join(line.strip() for line in tools.splitlines() if line.strip())
            self.tools_status.setText(compact_tools)
            install = connection.install()
            cp_ok = bool(install and install.content_patcher and content_patcher_status(install.content_patcher) == "ok")
            ready = bool(install and install.smapi and cp_ok)
            _set_tone(self.status_card, "success" if ready else "warning")
            self._sync_status_seal("done" if ready else "next")
        else:
            self.tools_status.setText(tools)
            needs_attention = state in ("unplugged", "missing", "invalid")
            _set_tone(self.status_card, "warning" if needs_attention else "")
            self._sync_status_seal("next" if needs_attention else "todo")
        button_style = "quiet" if connected else ""
        if self.find_button.objectName() != button_style:
            self.find_button.setObjectName(button_style)
            self.find_button.style().unpolish(self.find_button)
            self.find_button.style().polish(self.find_button)
        self.find_button.setText("Change…" if connected else "Find Stardew Valley…")

    def remove(self, path):
        self.window.hide_project(path)
        self.refresh()

    def duplicate(self, path, name):
        try:
            document = load_project(path)
            base = (name or "Character").strip()[:59].rstrip() or "Character"
            copy_name = f"{base} copy"
            character = document["character"]
            character["id"] = str(uuid.uuid4())
            character["name"] = copy_name
            character["internal_name"] = internal_name_for(copy_name)
            creator = document.get("creator")
            if isinstance(creator, dict):
                for key in ("exports", "installation", "installations", "last_export", "last_install"):
                    creator.pop(key, None)
                if not creator:
                    document.pop("creator", None)
            destination = new_project_path(default_library_root(), copy_name)
            saved = copy_project(document, path, destination)
        except (ProjectError, OSError, ValueError) as exc:
            self.window.show_error("Could not duplicate character", str(exc))
            return False
        self.window.remember_project(saved)
        self.refresh()
        self.window.statusBar().showMessage(f"Duplicated {name} as {copy_name}.", 6000)
        return True

    def confirm_trash(self, name):
        box = QMessageBox(QMessageBox.Icon.Warning, f"Move to the {TRASH_NAME}?",
                          f"Move {name} to the {TRASH_NAME}?", QMessageBox.StandardButton.Cancel, self)
        box.setInformativeText(f"Their folder, including conversations, artwork and maps, goes to the {TRASH_NAME}. "
                               "You can put it back from there.")
        trash = box.addButton(f"Move to {TRASH_NAME}", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        return box.clickedButton() is trash

    def trash(self, path, name):
        if self.confirm_trash(name) and self.window.trash_project(path):
            self.refresh()

    def paths(self):
        seen, paths, hidden = set(), [], self.window.hidden_projects()
        roots = (*library_roots(), workspace_projects_root())
        discovered = (path for root in roots for path in library_projects(root))
        for path in [*self.window.recent_projects(), *discovered]:
            normalized = str(Path(path))
            if normalized not in seen and normalized not in hidden:
                seen.add(normalized)
                paths.append(Path(normalized))
        return paths

    def _toggle_show_all(self):
        self._show_all = not self._show_all
        self._render_cards()

    def _clear_cards(self):
        for old in self.cards:
            old.hide()
            self.grid.removeWidget(old)
            old.setParent(None)
            old.deleteLater()
        self.cards = []

    def _desired_columns(self, count: int, width: int | None = None) -> int:
        if count <= 1:
            return 1
        if width is None:
            width = self.width() if self.isVisible() else (self.window.width() if self.window is not None else 0)
        if 0 < width < 760:
            return 1
        return 2

    def _place_cards(self, width: int | None = None):
        cols = self._desired_columns(len(self.cards), width=width)
        self._columns = cols
        for card_widget in self.cards:
            self.grid.removeWidget(card_widget)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1 if cols > 1 else 0)
        for index, character_card in enumerate(self.cards):
            self.grid.addWidget(character_card, index // cols, index % cols)

    def showEvent(self, event):
        super().showEvent(event)
        if self.cards and self._desired_columns(len(self.cards), width=self.width()) != self._columns:
            self._place_cards(width=self.width())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        new_width = event.size().width()
        if self.cards and self._desired_columns(len(self.cards), width=new_width) != self._columns:
            self._place_cards(width=new_width)

    def _render_cards(self):
        self._clear_cards()
        query = self.search.text().strip().casefold()
        self.search.setVisible(len(self._all_summaries) > SEARCH_THRESHOLD or bool(query))
        if query:
            filtered = [
                summary for summary in self._all_summaries
                if query in summary["name"].casefold()
                or query in str(summary.get("tagline") or "").casefold()
                or query in summary["path"].parent.name.casefold()
            ]
        else:
            filtered = list(self._all_summaries)

        truncated = not query and not self._show_all and len(filtered) > MAX_CARDS
        visible = filtered[:MAX_CARDS] if truncated else filtered
        names = Counter(summary["name"].casefold() for summary in visible)
        self.cards = [
            CharacterCard(
                summary,
                self.window,
                summary["path"].parent.name if names[summary["name"].casefold()] > 1 else "",
            )
            for summary in visible
        ]
        self._place_cards()
        is_empty = not self._all_summaries
        self.empty.setVisible(is_empty)
        self.new_button.setVisible(not is_empty)
        self.no_matches.setVisible(bool(self._all_summaries) and not self.cards)
        show_toggle = not query and len(filtered) > MAX_CARDS
        self.show_all_button.setVisible(show_toggle)
        if show_toggle:
            self.show_all_button.setText(
                "Show fewer characters" if self._show_all else f"Show all {len(filtered)} characters"
            )

    def refresh(self):
        self.refresh_game()
        summaries = [project_card(path) for path in self.paths()]
        indexed = list(enumerate(summaries))
        indexed.sort(key=lambda pair: (pair[1]["error"] is not None, -(pair[1]["modified"] or 0.0), pair[0]))
        self._all_summaries = [summary for _, summary in indexed]
        self._render_cards()
