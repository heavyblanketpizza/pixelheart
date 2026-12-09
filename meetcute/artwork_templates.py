"""Preview and import artwork exported from the user's own game."""

from html import escape
from pathlib import Path
import tempfile

from PySide6.QtCore import QSignalBlocker, QThread, Signal, Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QVBoxLayout, QWidget, QScrollArea,
)

from meetcute_core.local_templates import (
    CONTENT_PATCHER_EXPORT_URL, GAME_SOURCE, LOCAL_TEMPLATES, game_villagers, load_game_artwork, load_local_artwork,
)
from .artwork_browser import SheetBrowser
from .game_connection import game_connection
from .game_import import LocalGameSourceWidget
from .widgets import button, card, label


LOCAL_SOURCE = {
    "provider": "local-content-patcher",
    "source_name": "Content Patcher export from your game",
    "source_url": CONTENT_PATCHER_EXPORT_URL,
    "attribution": "Game artwork © ConcernedApe; active mods may include other creators' artwork. Check permissions before sharing.",
}


def template_source_metadata(template):
    """Keep source labels useful for both current and legacy template records."""
    provider = template.get("provider") or "stardew-wiki"
    return {
        "provider": provider,
        "source_name": template.get("source_name") or ("Stardew Valley Wiki" if provider == "stardew-wiki" else provider),
        "attribution": template.get("attribution") or (
            f"Artwork © {template.get('creator') or 'ConcernedApe'}"
            if provider == "stardew-wiki" else "Imported artwork; check its creators' permissions before sharing."
        ),
    }


class TemplateLoad(QThread):
    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, template_id, export_root, parent=None):
        super().__init__(parent)
        self.template_id = template_id
        self.export_root = export_root

    def run(self):
        try:
            result = load_local_artwork(
                self.template_id, self.export_root, cancelled=self.isInterruptionRequested,
            )
            if not self.isInterruptionRequested():
                self.ready.emit(result)
        except Exception as exc:

            if not self.isInterruptionRequested():
                self.failed.emit(str(exc))


class GameArtworkLoad(QThread):
    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, content_root, name, destination, parent=None):
        super().__init__(parent)
        self.content_root, self.name, self.destination = content_root, name, destination

    def run(self):
        try:
            result = load_game_artwork(self.content_root, self.name, self.destination,
                                       cancelled=self.isInterruptionRequested)
            if not self.isInterruptionRequested():
                self.ready.emit(result)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(str(exc))


class ArtworkTemplateDialog(QDialog):
    """Inspect a reference first; accepting is the only project-changing action."""

    def __init__(self, appearance="Default", parent=None, *, comparison=False):
        super().__init__(parent)
        self.setWindowTitle("Artwork from my game")
        self.resize(850, 720)
        self.setMinimumWidth(720)
        self.loaded = None
        self.worker = None
        self._retiring_workers = []
        self._request_id = 0
        self.closing = False

        self.temporary = tempfile.TemporaryDirectory(prefix="meetcute-reference-")
        self.content_root = game_connection().content_root()
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(10)
        root.addWidget(label("Choose a comparison reference." if comparison else "Start with a familiar face.", "title", True))
        root.addWidget(label("Explore sheets from your game alongside your character. The reference is used only in this review." if comparison else "Explore an NPC's expressions and walking frames, or use their sheets as a starting point for your own artwork.", "muted", True))
        source_row = QHBoxLayout()
        source_row.setSpacing(8)
        self.source_choice = QComboBox()
        self.source_choice.setAccessibleName("Where to read artwork from")
        self.source_choice.addItem("From my game", "game")
        self.source_choice.addItem("From a Content Patcher export (advanced)", "export")
        self.source_choice.model().item(0).setEnabled(self.content_root is not None)
        self.source_choice.setCurrentIndex(0 if self.content_root is not None else 1)
        source_row.addWidget(self.source_choice, 1)
        self.find_game_button = button("Find Stardew Valley…", self.find_game, "gameLink")
        self.find_game_button.setVisible(self.content_root is None)
        source_row.addWidget(self.find_game_button)
        root.addLayout(source_row)
        choose = QHBoxLayout()
        choose.addWidget(label("Villager"))
        self.character = QComboBox()
        self.character.setAccessibleName("Game reference character")
        choose.addWidget(self.character, 1)
        self.load_button = button("Load template", self.load_template)
        choose.addWidget(self.load_button)
        root.addLayout(choose)
        self.game_source = LocalGameSourceWidget("abigail", "artwork", self)
        root.addWidget(self.game_source)
        self.source_info = label("", "hint", True)
        self.source_info.setAccessibleName("Selected template source")
        root.addWidget(self.source_info)
        self.status = label("", "muted", True)
        root.addWidget(self.status)

        preview_area = QScrollArea()
        preview_area.setWidgetResizable(True)
        preview_area.setMinimumHeight(180)
        preview_content = QWidget()
        self.preview_row = QHBoxLayout(preview_content)
        self.preview_row.setContentsMargins(0, 0, 0, 0)
        self.browsers = {}
        for kind, title in (("portrait", "Portrait expressions"), ("sprite", "Movement & poses")):
            frame, content = card(title)
            browser = SheetBrowser(kind)
            content.addWidget(browser)
            content.addStretch()
            self.browsers[kind] = browser
            self.preview_row.addWidget(frame, 1)
        preview_area.setWidget(preview_content)
        root.addWidget(preview_area, 1)
        self.credit = label("", "hint", True)
        root.addWidget(self.credit)
        self.sources = label("", "hint", True)
        self.sources.setTextFormat(Qt.TextFormat.RichText)
        self.sources.setOpenExternalLinks(True)
        root.addWidget(self.sources)
        root.addWidget(label("Your project's artwork and export selections stay unchanged." if comparison else f"Use as starting artwork replaces the portrait and sprite sheets for {appearance}. Your character details stay the same.", "muted", True))
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok)
        self.use_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.use_button.setText("Use as review reference" if comparison else "Use as starting artwork")
        self.use_button.setObjectName("primary")
        self.use_button.setEnabled(False)
        self.buttons.rejected.connect(self.reject)
        self.buttons.accepted.connect(self.accept)
        root.addWidget(self.buttons)
        self.character.currentIndexChanged.connect(lambda _index: self.change_character(auto_preview=self.game_mode()))
        self.source_choice.currentIndexChanged.connect(self.populate_characters)
        self.game_source.changed.connect(self.clear_template)
        self.populate_characters()

    def game_mode(self):
        return self.source_choice.currentData() == "game"

    def find_game(self):
        from . import game_connection as connection
        if not connection.open_find_game(self):
            return
        self.content_root = connection.game_connection().content_root()
        connected = self.content_root is not None
        self.source_choice.model().item(0).setEnabled(connected)
        self.find_game_button.setVisible(not connected)
        if connected:
            if self.source_choice.currentIndex() != 0:
                self.source_choice.setCurrentIndex(0)
            else:
                self.populate_characters()

    def _has_running_workers(self):
        return self.worker is not None or bool(self._retiring_workers)

    def _cancel_worker(self):
        self._request_id += 1
        if self.worker is not None:
            old = self.worker
            self.worker = None
            self._retiring_workers.append(old)
            old.requestInterruption()

    def populate_characters(self, *_):
        self._cancel_worker()
        with QSignalBlocker(self.character):
            self.character.clear()
            if self.game_mode():
                for name in game_villagers(self.content_root):
                    self.character.addItem(name, name)
            else:
                for template_id, template in LOCAL_TEMPLATES.items():
                    self.character.addItem(template["name"], template_id)
        self.game_source.setVisible(not self.game_mode())
        self.change_character(auto_preview=self.game_mode())

    def change_character(self, *, auto_preview=False):
        if not self.game_mode():
            self.game_source.set_template(self.character.currentData())
        self._cancel_worker()
        self.clear_template()
        if auto_preview and self.game_mode() and self.character.count() > 0:
            self.load_template()

    def deleteLater(self):
        workers = list(self._retiring_workers)
        if self.worker is not None:
            workers.append(self.worker)
        for worker in workers:
            worker.requestInterruption()
            worker.wait(2000)
        self._retiring_workers.clear()
        self.worker = None
        self.temporary.cleanup()
        super().deleteLater()

    def show_source(self, template):
        source = template_source_metadata(template)
        self.source_info.setText("Source: " + source["source_name"])
        self.credit.setText(source["attribution"])
        source_url = template.get("source_url")
        self.sources.setText(
            '<a href="' + escape(source_url, quote=True) + '">Import instructions · '
            + escape(source["source_name"]) + '</a>' if source_url else ""
        )

    def _set_status(self, text, tone=""):
        self.status.setText(text)
        target_name = "notice" if tone else "muted"
        target_tone = tone or ""
        changed = (self.status.objectName() != target_name or self.status.property("tone") != target_tone)
        if changed:
            self.status.setObjectName(target_name)
            self.status.setProperty("tone", target_tone)
            style = self.status.style()
            if style is not None:
                style.unpolish(self.status)
                style.polish(self.status)
            self.status.update()

    def clear_template(self):
        self.loaded = None
        self.use_button.setEnabled(False)
        if self.game_mode():
            self.show_source(dict(GAME_SOURCE))
            if self.character.count() > 0:
                self._set_status("Choose a villager to preview their sheets.")
            else:
                self._set_status("No villagers were found in this game folder.", "warning")
        else:
            self.show_source({**LOCAL_TEMPLATES.get(self.character.currentData(), {}), **LOCAL_SOURCE})
            self._set_status("Choose the Content Patcher export folder, then Load template to preview both sheets.")
        self.load_button.setEnabled(self.character.count() > 0 and self.worker is None)
        for browser in self.browsers.values():
            browser.set_image()

    def load_template(self):
        if self.character.count() == 0:
            return
        if self.worker is not None:
            if not self.game_mode():
                return
            self._cancel_worker()
        self.clear_template()
        self._request_id += 1
        request_id = self._request_id
        self._set_status("Loading reference sheets…")
        self.load_button.setEnabled(False)
        if not self.game_mode():
            self.character.setEnabled(False)
            self.source_choice.setEnabled(False)
            self.game_source.setEnabled(False)
            self.game_source.remember_directory()
            worker = TemplateLoad(self.character.currentData(), self.game_source.directory(), self)
        else:
            request_dir = Path(self.temporary.name) / f"req-{request_id}"
            request_dir.mkdir(parents=True, exist_ok=True)
            worker = GameArtworkLoad(self.content_root, self.character.currentData(), str(request_dir), self)
        self.worker = worker
        worker.ready.connect(lambda result, rid=request_id: self.receive_template(result, rid))
        worker.failed.connect(lambda message, rid=request_id: self.show_failure(message, rid))
        worker.finished.connect(lambda w=worker: self.load_finished(w))
        worker.start()

    def receive_template(self, result, request_id=None):
        if self.closing or (request_id is not None and request_id != self._request_id):
            return
        self.loaded = result
        for kind, browser in self.browsers.items():
            browser.set_image(result[kind])
        self._set_status("Reference loaded. Choose an expression, play a walk, or turn on Sheet layout to see where each frame goes.")
        self.show_source({**LOCAL_TEMPLATES.get(self.character.currentData(), {}), **result})

    def show_failure(self, message, request_id=None):
        if self.closing or (request_id is not None and request_id != self._request_id):
            return
        self._set_status("Couldn't load this template. " + message + " You can retry or upload your own PNG sheets.", "error")

    def load_finished(self, worker=None):
        if worker is None:
            worker = self.worker
        if worker is self.worker:
            self.worker = None
        if worker in self._retiring_workers:
            self._retiring_workers.remove(worker)
        if worker is not None:
            worker.deleteLater()
        if self.closing:
            if not self._has_running_workers():
                super().reject()
            return
        if self.worker is None:
            self.load_button.setEnabled(self.character.count() > 0)
            self.character.setEnabled(True)
            self.source_choice.setEnabled(True)
            self.game_source.setEnabled(True)
            self.use_button.setEnabled(self.loaded is not None and not self._has_running_workers())

    def accept(self):
        if self.loaded is not None and not self._has_running_workers():
            super().accept()

    def reject(self):
        if self._has_running_workers():
            self.closing = True
            if self.worker is not None:
                self.worker.requestInterruption()
            for worker in self._retiring_workers:
                worker.requestInterruption()
            self.buttons.setEnabled(False)
            self._set_status("Stopping import…")
            return
        super().reject()

    def closeEvent(self, event):
        if self._has_running_workers():
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)
