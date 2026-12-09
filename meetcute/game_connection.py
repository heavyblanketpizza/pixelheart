"""The one place MEETC#TE remembers and checks the player's Stardew Valley."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QListWidget, QListWidgetItem, QSizePolicy, QVBoxLayout, QWidget,
)

from meetcute_core.exporting import CONTENT_PATCHER_FORMAT
from meetcute_core.game_install import GameInstallError, find_games, inspect_game
from meetcute_core.installation import (
    _compare_semver, _parse_semver, format_smapi_version, loads_smapi_json,
)
from meetcute_core.interior_runtime import INTERIORS_MIN_VERSION, INTERIORS_MOD_ID
from . import game_import
from .widgets import button, card, label

SETTINGS_KEY = "game/folder"
LEGACY_KEYS = ("localGame/installationFolder",)
SMAPI_URL = "https://smapi.io/"
CONTENT_PATCHER_URL = "https://www.nexusmods.com/stardewvalley/mods/1915"
CONTENT_PATCHER_MIN_VERSION = CONTENT_PATCHER_FORMAT
_INTERIORS_IDS = {INTERIORS_MOD_ID.casefold(), "meetcute.interiors"}
_MAX_MANIFEST_BYTES = 1024 * 1024


def _where(root):
    parts = Path(root).parts
    return f" on {parts[2]}" if len(parts) > 2 and parts[1] == "Volumes" else ""


def _missing_volume(path: Path) -> bool:
    """True only when an external drive or mount root itself is missing."""
    if path.drive:
        anchor = Path(path.anchor or (path.drive + "\\"))
        return not anchor.exists()
    parts = path.parts
    if len(parts) >= 3 and parts[1] == "Volumes":
        return not Path(parts[0], "Volumes", parts[2]).exists()
    if len(parts) >= 3 and parts[1] == "mnt":
        return not Path(parts[0], "mnt", parts[2]).exists()
    if len(parts) >= 4 and parts[1] == "media":
        return not Path(parts[0], "media", parts[2], parts[3]).exists()
    if len(parts) >= 5 and parts[1:3] == ("run", "media"):
        return not Path(parts[0], "run", "media", parts[3], parts[4]).exists()
    return False


VersionStatus = Literal["missing", "old", "review", "ok"]


def _version_status(version: str | None, minimum: str) -> VersionStatus:
    if not version:
        return "missing"
    parsed = _parse_semver(version)
    required = _parse_semver(minimum)
    if parsed is None or required is None:
        return "review"
    return "old" if _compare_semver(parsed, required) < 0 else "ok"


def content_patcher_status(version: str | None) -> VersionStatus:
    return _version_status(version, CONTENT_PATCHER_MIN_VERSION)


def interiors_runtime_status(version: str | None) -> VersionStatus:
    return _version_status(version, INTERIORS_MIN_VERSION)


def _detect_interiors_runtime(mods: Path) -> str | None:
    if not mods.is_dir():
        return None
    scanned = 0
    for directory, subdirs, files in os.walk(mods, followlinks=False):
        depth = len(Path(directory).relative_to(mods).parts)
        subdirs[:] = [] if depth >= 2 else [
            name for name in subdirs
            if not name.startswith(".") and not (Path(directory) / name).is_symlink()
        ]
        scanned += 1
        if scanned > 512:
            break
        manifest_name = next((name for name in files if name.lower() == "manifest.json"), None)
        if manifest_name is None:
            continue
        subdirs[:] = []
        manifest_path = Path(directory) / manifest_name
        try:
            if manifest_path.is_symlink() or not manifest_path.is_file() or manifest_path.stat().st_size > _MAX_MANIFEST_BYTES:
                continue
            manifest = loads_smapi_json(manifest_path.read_text(encoding="utf-8-sig", errors="replace"))
        except (OSError, ValueError):
            continue
        if isinstance(manifest, dict) and str(manifest.get("UniqueID", "")).casefold() in _INTERIORS_IDS:
            return format_smapi_version(manifest.get("Version"))
    return None


def _set_tone(widget, tone: str):
    if widget.property("tone") != tone:
        widget.setProperty("tone", tone)
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)


class GameConnection(QObject):
    """Remembered game folder, its current state, and a friendly description."""
    changed = Signal()

    def __init__(self, settings=None, parent=None):
        super().__init__(parent)
        self.settings = settings if settings is not None else game_import.game_import_settings()
        self._state, self._install, self._message = "not_set", None, ""
        self._interiors_version = None
        self._migrate()
        self._inspect()

    def _saved(self):
        value = self.settings.value(SETTINGS_KEY, "")
        return value.strip() if isinstance(value, str) else ""

    def _migrate(self):
        if self._saved():
            return
        for key in LEGACY_KEYS:
            value = self.settings.value(key, "")
            if isinstance(value, str) and value.strip():
                self.settings.setValue(SETTINGS_KEY, value.strip())
                return

    def _inspect(self):
        before = (self._state, self._install, self._interiors_version)
        folder = self._saved()
        if not folder:
            self._state, self._install, self._interiors_version = "not_set", None, None
            self._message = "MEETC#TE hasn't found Stardew Valley yet."
        elif not Path(folder).expanduser().exists():
            path = Path(folder).expanduser()
            self._install, self._interiors_version = None, None
            if _missing_volume(path):
                self._state = "unplugged"
                self._message = "Your game drive isn't connected right now. Plug it in, then choose Search again."
            else:
                self._state = "missing"
                self._message = "That Stardew Valley folder isn't there anymore. Choose Find Stardew Valley… to pick it again."
        else:
            try:
                self._install = inspect_game(folder)
                self._state = "connected"
                self._interiors_version = _detect_interiors_runtime(self._install.mods)
                version = f" {self._install.version}" if self._install.version else ""
                self._message = f"Stardew Valley{version} found{_where(self._install.root)}."
            except GameInstallError as exc:
                self._state, self._install, self._interiors_version, self._message = "invalid", None, None, str(exc)
        return before != (self._state, self._install, self._interiors_version)

    def folder(self):
        return self._saved()

    def state(self):
        return self._state

    def install(self):
        return self._install

    def content_root(self):
        return self._install.content if self._install else None

    def message(self):
        return self._message

    def interiors_runtime_version(self) -> str | None:
        return self._interiors_version

    def has_interiors_runtime(self) -> bool:
        return bool(self._interiors_version)

    def short_status(self) -> str:
        """Compact workspace status bar summary of Stardew and its mod tools."""
        install = self._install
        if install is None:
            if self._state == "unplugged":
                return "Stardew drive disconnected"
            if self._state == "missing":
                return "Stardew folder missing"
            return "Stardew not connected"
        prefix = f"Stardew {install.version}" if install.version else "Stardew"
        if not install.smapi:
            return f"{prefix} · Install SMAPI"
        cp_state = content_patcher_status(install.content_patcher)
        if cp_state == "missing":
            return f"{prefix} · Install Content Patcher"
        if cp_state == "old":
            return f"{prefix} · Update Content Patcher"
        if cp_state == "review":
            return f"{prefix} · Check Content Patcher"
        return f"{prefix} · Ready"

    def tools_message(self):
        install = self._install
        if install is None:
            return "Once your game is connected, MEETC#TE checks for SMAPI and Content Patcher too."
        smapi = ("SMAPI is installed." if install.smapi
                 else "SMAPI isn't installed yet. You'll need it to play your character.")
        cp_state = content_patcher_status(install.content_patcher)
        if cp_state == "ok":
            patcher = f"Content Patcher {install.content_patcher} is installed."
        elif cp_state == "old":
            patcher = (f"Content Patcher {install.content_patcher} is installed, "
                       f"but MEETC#TE needs {CONTENT_PATCHER_MIN_VERSION}+. "
                       "Update Content Patcher before playing your character.")
        elif cp_state == "review":
            patcher = (f"Content Patcher ({install.content_patcher}) was found, "
                       f"but its version could not be checked against {CONTENT_PATCHER_MIN_VERSION}+.")
        else:
            patcher = (f"Content Patcher isn't installed yet. You'll need "
                       f"Content Patcher {CONTENT_PATCHER_MIN_VERSION}+ too.")
        lines = [smapi, patcher]
        if self._interiors_version:
            interiors_state = interiors_runtime_status(self._interiors_version)
            if interiors_state == "old":
                lines.append(
                    f"MEETC#TE Interiors {self._interiors_version} is installed, "
                    f"but designed rooms need {INTERIORS_MIN_VERSION}+."
                )
            elif interiors_state == "review":
                lines.append(
                    f"MEETC#TE Interiors ({self._interiors_version}) was found, "
                    f"but its version could not be checked against {INTERIORS_MIN_VERSION}+."
                )
            else:
                lines.append(f"MEETC#TE Interiors {self._interiors_version} is installed.")
        return "\n".join(lines)

    def refresh(self):
        if self._inspect():
            self.changed.emit()
            return True
        return False

    def set_folder(self, folder):
        install = inspect_game(folder)
        self.settings.setValue(SETTINGS_KEY, str(install.root))
        self.settings.sync()
        self.refresh()
        return install

    def auto_detect(self):
        """Look in the usual places once, only when no game has ever been chosen."""
        if self._saved():
            return False
        found = find_games(limit=1)
        if not found:
            return False
        self.set_folder(found[0].root)
        return True


_CONNECTION = None


def game_connection():
    global _CONNECTION
    if _CONNECTION is None:
        _CONNECTION = GameConnection()
    return _CONNECTION


def reset_game_connection():
    global _CONNECTION
    _CONNECTION = None


class FindGameDialog(QDialog):
    """Show what MEETC#TE knows about the game, and let the player fix it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.connection = game_connection()
        self.setWindowTitle("Find Stardew Valley")
        self.resize(600, 460)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 22)
        root.setSpacing(12)
        root.addWidget(label("Find Stardew Valley", "title"))
        panel, content = card()
        self.panel = panel
        self.status = label("", "sectionTitle", True)
        self.folder_label = label("", "hint", True)
        self.tools = label("", "muted", True)
        content.addWidget(self.status)
        content.addWidget(self.folder_label)
        content.addWidget(self.tools)
        links = QHBoxLayout()
        links.addWidget(button("Get SMAPI", lambda: QDesktopServices.openUrl(QUrl(SMAPI_URL)), "quiet"))
        links.addWidget(button("Get Content Patcher", lambda: QDesktopServices.openUrl(QUrl(CONTENT_PATCHER_URL)), "quiet"))
        links.addStretch()
        content.addLayout(links)
        root.addWidget(panel)
        self.results = QListWidget()
        self.results.setAccessibleName("Games found on this computer")
        self.results.itemActivated.connect(self._activate_result)
        self.results.hide()
        root.addWidget(self.results, 1)
        self._bottom_spacer = QWidget()
        self._bottom_spacer.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        root.addWidget(self._bottom_spacer, 1)
        actions = QHBoxLayout()
        self.search_button = button("Search again", self.search)
        self.choose_button = button("Choose folder…", self.choose_folder)
        self.use_button = button("Use this game", self.use_selected, "primary")
        self.use_button.hide()
        actions.addWidget(self.search_button)
        actions.addWidget(self.choose_button)
        actions.addStretch()
        actions.addWidget(self.use_button)
        actions.addWidget(button("Done", self.accept))
        root.addLayout(actions)
        self.render()

    def render(self, message=None, *, error=None):
        if error:
            self.status.setText(error)
            self.folder_label.setText("")
            self.folder_label.hide()
            self.tools.setText("")
            self.tools.hide()
            _set_tone(self.panel, "error")
            return
        self.status.setText(message or self.connection.message())
        install = self.connection.install()
        self.folder_label.setText(str(install.root) if install else "")
        self.folder_label.setVisible(install is not None)
        self.tools.setText(self.connection.tools_message())
        self.tools.show()
        if install is not None:
            interiors_ok = (
                not self.connection.has_interiors_runtime()
                or interiors_runtime_status(self.connection.interiors_runtime_version()) == "ok"
            )
            ready = install.smapi and content_patcher_status(install.content_patcher) == "ok" and interiors_ok
            _set_tone(self.panel, "success" if ready else "warning")
        elif self.connection.state() in ("unplugged", "missing", "invalid"):
            _set_tone(self.panel, "warning")
        else:
            _set_tone(self.panel, "")

    def search(self):
        self.connection.refresh()
        found = find_games()
        self.results.clear()
        for install in found:
            version = f" {install.version}" if install.version else ""
            item = QListWidgetItem(f"Stardew Valley{version}{_where(install.root)}\n{install.root}")
            item.setData(Qt.ItemDataRole.UserRole, str(install.root))
            self.results.addItem(item)
        self.results.setVisible(bool(found))
        self._bottom_spacer.setVisible(not found)
        self.use_button.setVisible(bool(found))
        if found:
            self.results.setCurrentRow(0)
            self.render()
        else:
            self.render(error="No Stardew Valley found in the usual places. Choose its folder instead.")

    def _activate_result(self, item):
        if item is not None:
            self.results.setCurrentItem(item)
            self._connect(item.data(Qt.ItemDataRole.UserRole))

    def use_selected(self):
        item = self.results.currentItem()
        if item is not None:
            self._connect(item.data(Qt.ItemDataRole.UserRole))

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose your Stardew Valley folder", self.connection.folder())
        if folder:
            self._connect(folder)

    def _connect(self, folder):
        try:
            self.connection.set_folder(folder)
            self.render()
        except GameInstallError as exc:
            self.render(error=str(exc))


def open_find_game(parent=None):
    """Show the Find Stardew Valley window; True when the game connection changed."""
    connection = game_connection()
    before = (connection.state(), connection.install(), connection.interiors_runtime_version())
    dialog = FindGameDialog(parent)
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()
    return before != (connection.state(), connection.install(), connection.interiors_runtime_version())
