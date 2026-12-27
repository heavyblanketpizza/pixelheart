"""Upload, paint, compare and select local original/prepared/painted PNG sheets."""

from copy import deepcopy
import hashlib
from pathlib import Path
import re
import tempfile

from PySide6.QtCore import QEvent, QIODevice, QSaveFile, QStandardPaths, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout,
    QButtonGroup, QLabel, QGridLayout, QInputDialog, QListWidgetItem, QMenu, QMessageBox, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from meetcute_core.artwork import MAX_ARTWORK_BYTES, inspect_artwork, prepare_artwork, ArtworkValidationError
from meetcute_core.pixel_layers import LayerFileError, blank_painting, open_painting, save_layers
from meetcute_core.pixel_sheets import SheetError, new_sheet_size, open_png
from meetcute_core.provenance import artwork_source_metadata, validate_source
from meetcute_core.projects import (
    ARTWORK_VERSIONS, import_artwork, import_painted_artwork, resolve_artwork, ProjectError, APPEARANCE_VARIANTS,
)
from meetcute_core.artwork import portrait_scale
from meetcute_core.exporting import island_visits_enabled
from meetcute_core.artwork_context import carry_artwork_context, copy_artist_context
from meetcute_core.sprite_actions import store_groups
from .artwork_studio import ArtworkStudio
from .artwork_library import (ArtLibrary, KINDS, LOOKS, VERSIONS, caption, version, records,
                              checked_actions, review_marks, record_marks, sheet_issue)
from .artwork_outfits import OutfitStrip
from .artwork_changes import confirm_changes, choose_outfit, choose_kiss, review_group
from .artwork_browser import SheetBrowser
from .artwork_templates import ArtworkTemplateDialog, template_source_metadata
from .artwork_review import ArtworkReviewDialog
from .pixel_painter import PixelPainterDialog
from meetcute_core.artwork_review import load_review_sheet
from .widgets import label, button, card, ArtworkPreview


class PreparationDialog(QDialog):
    def __init__(self, source, kind, romanceable, parent=None):
        super().__init__(parent)
        inspect_artwork(source)
        self.source, self.kind, self.romanceable = source, kind, romanceable
        self.temporary = tempfile.TemporaryDirectory(prefix="meetcute-preview-")
        self.prepared = Path(self.temporary.name) / "prepared.png"
        self.setWindowTitle("Prepare " + kind + " artwork")
        self.resize(850, 650)
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 24, 26, 24)
        root.setSpacing(16)
        root.addWidget(label("Make room for every pixel.", "title"))
        root.addWidget(label("Your original stays untouched. Review the prepared copy before choosing it for export.", "muted", True))
        previews = QHBoxLayout()
        for title, path in [("ORIGINAL UPLOAD", source), ("PREPARED COPY", None)]:
            frame, content = card()
            content.addWidget(label(title, "eyebrow"))
            preview = ArtworkPreview("Choose compatible artwork")
            preview.setMinimumHeight(270)
            preview.set_image(path)
            content.addWidget(preview, 1)
            previews.addWidget(frame)
            if path is None:
                self.output_preview = preview
        root.addLayout(previews, 1)
        row = QHBoxLayout()
        row.addWidget(label("Pixelation"))
        self.pixelation = QComboBox()
        for text, factor in [("Off · preserve pixel edges", 1), ("2 px grid", 2), ("4 px grid", 4), ("8 px grid", 8)]:
            self.pixelation.addItem(text, factor)
        row.addWidget(self.pixelation)
        row.addStretch()
        root.addLayout(row)
        self.result = label("", "muted", True)
        root.addWidget(self.result)
        root.addWidget(label("Sheets resize proportionally to game dimensions. No expressions, poses, or animation frames are created.", "hint", True))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save)
        self.accept_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        self.accept_button.setText("Use prepared copy")
        self.accept_button.setObjectName("primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.pixelation.currentIndexChanged.connect(self.update_preparation)
        self.update_preparation()

    def update_preparation(self):
        try:
            prepare_artwork(self.source, self.prepared, self.kind, pixelate=self.pixelation.currentData(), romanceable=self.romanceable)
            info = inspect_artwork(self.prepared)
            self.output_preview.set_image(self.prepared)
            self.result.setText(f"Prepared sheet: {info['width']} × {info['height']} px. Check every frame before exporting.")
            self.accept_button.setEnabled(True)
        except ArtworkValidationError as exc:
            self.result.setText(str(exc))
            self.output_preview.set_image()
            self.accept_button.setEnabled(False)


class ElidedHint(QLabel):
    """Fit the available row while exposing the full description to screen readers."""
    def __init__(self):
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setObjectName("hint")
        self._full = ""

    def setText(self, text):
        self._full = text
        self.setAccessibleName(text)
        super().setText(self.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self._full)


def compact(text, callback):
    control = button(text, callback)
    control.setProperty("artControl", True)
    return control


class ArtworkPage(QWidget):
    """One outfit, one art kind, a gallery and a persistent inspector."""
    changed = Signal()

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.library = ArtLibrary(window)
        self.cards = {}
        self._drop_frames = {}
        self.kind = "sprite"
        self._focus_restore = None
        self._project = None
        self._previous = self._variant = None
        self._asset = {}
        self._selections = {}
        self._selection_note = ""
        self._review_filter = False
        self._status_text = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 7)
        root.setSpacing(7)
        self.appearance_tabs = OutfitStrip()
        self.appearance_tabs.setAccessibleName("Character appearance")
        self.appearance_tabs.currentChanged.connect(self._change_outfit)
        root.addWidget(self.appearance_tabs)

        self.toolbar = QHBoxLayout()
        self.toolbar.setSpacing(5)
        self.stack = QStackedWidget()
        self.stack.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.kinds = QButtonGroup(self)
        for kind, name in KINDS.items():
            tab = compact(name, lambda checked=False, k=kind: self.select_kind(k))
            tab.setCheckable(True)
            tab.setAccessibleName(name)
            self.kinds.addButton(tab)
            tab.setChecked(kind == self.kind)
            self.toolbar.addWidget(tab)
            frame = QFrame()
            frame.setObjectName("artPanel")
            frame.setAcceptDrops(True)
            frame.installEventFilter(self)
            tab.setAcceptDrops(True)
            tab.installEventFilter(self)
            self._drop_frames[frame] = self._drop_frames[tab] = kind
            frame.setStyleSheet("QFrame#artPanel[dropTarget=true] { border: 2px dashed #29713e; }")
            content = QVBoxLayout(frame)
            content.setContentsMargins(0, 0, 0, 0)
            content.setSpacing(4)
            preview = ArtworkStudio(kind)
            # The page footer keeps the next unresolved action available at every width.
            preview.unresolved.hide()
            preview.filter_changed.connect(lambda mode, k=kind: self._filter_changed(k, mode))
            preview.paint_requested.connect(lambda k=kind: self.paint(k, review=True))
            preview.compare_requested.connect(lambda k=kind: self.compare(k))
            preview.mark_requested.connect(self.mark_current)
            preview.review_requested.connect(lambda key: self.confirm_group(False, key))
            preview.organize_requested.connect(self.organize_sprites)
            preview.previous_requested.connect(self._return_to_previous)
            preview.rename_requested.connect(self.rename_pose)
            preview.use_requested.connect(self.open_use)
            if kind == "sprite":
                preview.frame_changed.connect(self._dismiss_selection_note)
            content.addWidget(preview, 1)
            empty, box = card()
            box.addStretch()
            prompt = label("", "sectionTitle", True)
            prompt.setAlignment(Qt.AlignmentFlag.AlignCenter)
            box.addWidget(prompt)
            info = label("", "hint", True)
            info.setAlignment(Qt.AlignmentFlag.AlignCenter)
            box.addWidget(info)
            empty_actions = QGridLayout()
            empty_actions.setColumnStretch(0, 1)
            empty_actions.setColumnStretch(3, 1)
            upload = button("Import PNG…", lambda checked=False, k=kind: self.upload(k, review=True))
            paint = button("Draw new…", lambda checked=False, k=kind: self.paint(k, review=True, blank=True))
            empty_actions.addWidget(upload, 0, 1)
            empty_actions.addWidget(paint, 0, 2)
            empty_actions.addWidget(button("From my game…", self.choose_template), 1, 1)
            empty_actions.addWidget(button("Generate…", self.generate), 1, 2)
            box.addLayout(empty_actions)
            box.addStretch()
            content.addWidget(empty, 1)
            select = QComboBox()
            select.setAccessibleName(kind.title() + " version for export")
            select.setToolTip("Compare and switch the version used for export")
            select.setFixedWidth(145)
            select.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            select.activated.connect(lambda index, k=kind: self.select_source(k, review=True))
            self.stack.addWidget(frame)
            options = compact("More", lambda: None)
            options.setObjectName("sheetOptions")
            options.setAccessibleName(name + " options")
            menu = QMenu(options)
            options.setMenu(menu)
            menu.addAction("Name selected frame…", self.rename_pose)
            menu.addAction("Compare with…", lambda checked=False, k=kind: self.compare(k))
            if kind == "sprite":
                menu.addAction("Organize poses and animations…", self.organize_sprites)
                menu.addAction("Browse game sprites…", self.game_sprites)
            menu.addAction("Kiss pose and direction…", self.kiss_settings)
            menu.addSeparator()
            prepare = menu.addAction("Prepare a native copy…", lambda checked=False, k=kind: self.prepare(k, review=True))
            export = menu.addAction("Save PNG copy…", lambda checked=False, k=kind: self.save_png_copy(k))
            menu.addAction("Offline review and references…", lambda checked=False, k=kind: self.open_review(k))
            menu.addSeparator()
            remove = menu.addAction("Remove sheet", lambda checked=False, k=kind: self.remove(k, review=True))
            self.cards[kind] = dict(frame=frame, tab=tab, upload=upload, preview=preview, info=info, select=select,
                                    prepare=prepare, remove=remove, options=options, export=export, paint=paint,
                                    empty=empty, prompt=prompt, fallback=None)

        self.toolbar.addStretch()
        self.fork = compact("Create outfit…", self.create_outfit)
        self.toolbar.addWidget(self.fork)
        self.add_button = compact("Add art", lambda: None)
        menu = QMenu(self.add_button)
        self.add_button.setMenu(menu)
        self.import_action = menu.addAction("Import PNG…", lambda: self.upload(self.kind, review=True))
        menu.addAction("From my game…", self.choose_template)
        menu.addAction("Browse game sprites…", self.game_sprites)
        self.fork_action = menu.addAction("Create outfit…", self.create_outfit)
        menu.addAction("Draw new…", lambda: self.paint(self.kind, review=True, blank=True))
        menu.addAction("Generate with AI designer…", self.generate)
        self.toolbar.addWidget(self.add_button)
        self.focus_button = compact("Focus", self.toggle_focus)
        self.focus_button.setToolTip("Make room for artwork by folding both side panels")
        self.toolbar.addWidget(self.focus_button)
        self.review_button = compact("Review artwork", self.review_all)
        self.review_button.setAccessibleName("Review artwork across outfits")
        self.toolbar.addWidget(self.review_button)
        root.addLayout(self.toolbar)
        self.status_row = QHBoxLayout()
        self.status_row.setSpacing(6)
        self.appearance_info = ElidedHint()
        self.appearance_info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status_row.addWidget(self.appearance_info, 1)
        self.visits = QCheckBox("Resort visits")
        self.visits.setToolTip("Allow Ginger Island resort visits once unlocked. Write a greeting in Conversations → At the island resort.")
        self.visits.clicked.connect(self.set_visits)
        self.status_row.addWidget(self.visits)
        for widgets in self.cards.values():
            self.status_row.addWidget(widgets["select"])
            self.status_row.addWidget(widgets["options"])
        root.addLayout(self.status_row)
        root.addWidget(self.stack, 1)
        footer = QHBoxLayout()
        footer.setSpacing(6)
        self.review_status = ElidedHint()
        self.review_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        footer.addWidget(self.review_status, 1)
        self.review_menu = compact("Review group", lambda: None)
        menu = QMenu(self.review_menu)
        self.review_menu.setMenu(menu)
        menu.addAction("Review current group…", lambda: self.confirm_group(False))
        menu.addAction("Review entire sheet…", lambda: self.confirm_group(True))
        menu.addAction("Clear this frame’s review", lambda: self.mark_current(""))
        self.flags = compact("Flagged", self.toggle_flags)
        self.flags.setCheckable(True)
        self.next_issue = compact("Next unresolved ›", self.next_unresolved)
        self.next_issue.setToolTip("Jump to the next unchecked or flagged slot")
        for widget in (self.review_menu, self.flags, self.next_issue):
            footer.addWidget(widget)
        root.addLayout(footer)
        self.setStyleSheet("QPushButton[artControl=true] { border-image:none; border:1px solid #bea57f;"
                           "background:#fffcf5; border-radius:4px; padding:3px 10px; min-height:22px; font-size:13px; }"
                           "QPushButton[artControl=true]:hover { background:#faedd5; border-color:#855531; }"
                           "QPushButton[artControl=true]:checked { border:1px solid #8b592a; background:#ffe7b4; font-weight:bold; }"
                           "QPushButton[artControl=true]:focus { border:2px solid #b67321; padding:2px 9px; }"
                           "QPushButton[artControl=true]:disabled { color:#877259; background:#efe5d5; }"
                           "QPushButton[artControl=true][artMenu=true] { padding-right:21px; }"
                           "QPushButton[artControl=true]::menu-indicator { subcontrol-position:right center; right:5px; }"
                           "QPushButton#primary[artControl=true] { background:#19633d; border-color:#134626; color:white; }"
                           "QPushButton#primary[artControl=true]:hover { background:#28774e; }"
                           "QPushButton[dropTarget=true] { border:2px dashed #29713e; }")
        for widget in [self.add_button, self.review_menu, *(w["options"] for w in self.cards.values())]:
            widget.setProperty("artMenu", True)

    @property
    def studio(self):
        return self.cards[self.kind]["preview"]

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._adapt()

    def _adapt(self):
        narrow = self.width() < 680
        can_fork = bool(self.variant and any(a.sheet and a.variant is None for a in self._asset.values()))
        self.fork.setVisible(can_fork and self.width() >= 550)
        self.fork_action.setVisible(can_fork and self.width() < 550)
        self.fork_action.setText(f"Create {LOOKS[self.variant]} outfit…")
        self.add_button.setText("Add" if self.width() < 460 else "Add art")
        self.focus_button.setText(("Exit" if narrow else "Exit focus") if self._focus_restore else "Focus")
        self.review_button.setText("Review" if narrow else "Review artwork")
        self.fork.setText("Create…" if narrow else f"Create {LOOKS[self.variant]} outfit…")
        self.next_issue.setText("Next ›" if narrow else "Next unresolved ›")
        self.review_menu.setText("Group" if narrow else "Review group")
        for k, w in self.cards.items():
            s = self._asset.get(k)
            count = s.sheet.frame_count if s and s.sheet else 0
            w["tab"].setText(KINDS[k] + (f"  {count}" if count and not narrow else ""))

    def toggle_focus(self):
        if self._focus_restore:
            sidebar, designer = self._focus_restore
            self._focus_restore = None
        else:
            self._focus_restore = (self.window.sidebar_visible(), not self.window.designer.isHidden())
            sidebar, designer = False, False
        self.window.set_sidebar_visible(sidebar, remember=False)
        self.window.designer.setVisible(designer)
        self._adapt()

    def hideEvent(self, event):
        self.studio.stop_playback()
        if self._focus_restore:
            self.toggle_focus()
        super().hideEvent(event)

    def generate(self):
        self.window.open_designer_with_prompt(
            f"Design a {LOOKS[self.variant].lower()} {self.kind} sheet for "
            f"{self.window.document['character'].get('name', 'my character')}. ")

    def _return_to_previous(self):
        target = self._previous
        previous = self.library.get(target, self.kind)
        self.select_appearance(target if previous.sheet and self.studio.current_frame < previous.sheet.frame_count else None)

    def _change_outfit(self, index):
        self.studio.stop_playback()
        self._previous, self._variant = self._variant, self.variant
        self._review_filter = False
        for w in self.cards.values():
            w["preview"].set_reference(None)
        self.refresh()

    def select_kind(self, kind):
        if self.kind != kind:
            self.studio.stop_playback()
            self._review_filter = False
        self.kind = kind
        self.cards[kind]["tab"].setChecked(True)
        self.stack.setCurrentWidget(self.cards[kind]["frame"])
        self._sync_actions()

    @property
    def variant(self):
        return self.appearance_tabs.tabData(self.appearance_tabs.currentIndex())

    def artwork_set(self, create=False):
        artwork = self.window.document["artwork"]
        if self.variant is None:
            return artwork
        if create:
            return artwork.setdefault("variants", {}).setdefault(self.variant, {})
        return artwork.get("variants", {}).get(self.variant, {})

    def select_appearance(self, variant=None):
        for index in range(self.appearance_tabs.count()):
            if self.appearance_tabs.tabData(index) == variant:
                self.appearance_tabs.setCurrentIndex(index)
                return

    def _set_button_role(self, widget, role):
        if widget.objectName() == role:
            return
        widget.setObjectName(role)
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    def _set_drop_highlight(self, frame, active):
        if frame.property("dropTarget") != active:
            frame.setProperty("dropTarget", active)
            frame.style().unpolish(frame)
            frame.style().polish(frame)

    def _dropped_png_path(self, mime_data):
        if mime_data is None or not mime_data.hasUrls():
            return None
        for url in mime_data.urls():
            if url.isLocalFile():
                local = url.toLocalFile()
                if local.lower().endswith(".png"):
                    return local
        return None

    def eventFilter(self, watched, event):
        kind = self._drop_frames.get(watched)
        if kind is not None:
            event_type = event.type()
            if event_type in (QEvent.Type.DragEnter, QEvent.Type.DragMove):
                if self._dropped_png_path(event.mimeData()) is not None:
                    event.acceptProposedAction()
                    self._set_drop_highlight(watched, True)
                    return True
            elif event_type == QEvent.Type.DragLeave:
                self._set_drop_highlight(watched, False)
                return True
            elif event_type == QEvent.Type.Drop:
                self._set_drop_highlight(watched, False)
                path = self._dropped_png_path(event.mimeData())
                if path is not None:
                    event.acceptProposedAction()
                    self.select_kind(kind)
                    self.import_sheet_file(kind, path, review=bool(self._asset[kind].record))
                    return True
        return super().eventFilter(watched, event)

    def _merged_source_history(self, previous):
        if not isinstance(previous, dict):
            return []
        metadata = artwork_source_metadata(previous)
        history = metadata.get("source_history", [])
        source = metadata.get("source")
        if isinstance(source, dict) and source not in history:
            history.append(deepcopy(source))
        return history

    def refresh(self, *_):
        doc = self.window.document
        identity = (self.window.project_file, doc["character"].get("id"))
        reset = identity != self._project
        if reset:
            self._project = identity
            self.library.cache.clear()
            self._selections.clear()
            self._selection_note = ""
            for card_data in self.cards.values():
                card_data["preview"].set_sheet(None)
            self.kind, self._previous, self._review_filter = "sprite", None, False
        self.appearance_tabs.update_status(doc["artwork"])
        for kind, w in self.cards.items():
            a = self.library.get(self.variant, kind)
            self._asset[kind] = a
            inherited = a.variant != self.variant
            has_sheet = bool(a.record)
            select = w["select"]
            select.clear()
            if a.record:
                for key, name in VERSIONS.items():
                    if isinstance(a.record, str) and key == "original" or isinstance(a.record, dict) and a.record.get(key):
                        select.addItem(name, key)
                select.setCurrentIndex(select.findData(version(a.record)))
            select.setEnabled(bool(has_sheet and not inherited))
            has_original = bool(isinstance(a.record, str) or a.record and a.record.get("original"))
            hd = a.sheet and kind == "portrait" and portrait_scale(a.sheet.width, a.sheet.height) > 1
            w["prepare"].setVisible(not hd)
            w["prepare"].setEnabled(has_original and not inherited)
            w["remove"].setEnabled(has_sheet and not inherited)
            w["remove"].setText("Use Default again…" if self.variant else "Remove sheet…")
            w["export"].setEnabled(bool(a.path and not a.error))
            studio = w["preview"]
            studio.stop_playback()
            index = 0 if reset else studio.current_frame
            if a.sheet:
                context = self.library.context(a)
                if reset or studio.sheet != a.sheet or studio.context != context:
                    restored = None
                    if kind == "sprite" and studio.sheet and studio.context.owner != context.owner:
                        self._selections[studio.context.owner] = (
                            studio.current_frame, studio.grid.action_id, studio.step, studio.sheet.source_sha256)
                        restored = self._selections.get(context.owner)
                        self._selection_note = ""
                        if (index >= a.sheet.frame_count and studio.action
                                and studio.action.name == "Unassigned"):
                            # Keep the explicit “not on this sheet” comparison for bare
                            # positional art. Never turn a missing position into a match.
                            restored = None
                        elif restored and restored[3] == a.sheet.source_sha256:
                            index = restored[0]
                        elif index >= 16:
                            source = studio.action
                            # An equal number on another outfit may mean something entirely different.
                            match = context.by_id.get(studio.grid.action_id)
                            if not (match and source and match.poses == source.poses and
                                    match.name != "Unassigned" and index in match.cells):
                                if index < a.sheet.frame_count or source and source.name != "Unassigned":
                                    index = 0
                                    self._selection_note = "Different poses · showing walks"
                            restored = None
                    studio.set_reference(None)
                    studio.set_sheet(a.sheet, context, index)
                    if restored and restored[3] == a.sheet.source_sha256:
                        studio.select_frame(index, restored[1])
                        if studio.clip and restored[2] < len(studio.clip.frames) and studio.clip.frames[restored[2]] == index:
                            studio.seek(restored[2])
                studio.paint_button.setText(f"Paint {LOOKS[self.variant]} copy" if inherited else
                                            "Paint face" if kind == "portrait" else "Paint pose")
                studio.set_marks(review_marks(doc, a, context))
            else:
                studio.set_sheet(None, None)
            studio.setVisible(bool(a.sheet))
            fallback = bool(a.error and "at most" in a.error and a.path)
            if fallback and not w["fallback"]:
                w["fallback"] = SheetBrowser(kind)
                w["frame"].layout().addWidget(w["fallback"])
            if w["fallback"]:
                w["fallback"].setVisible(fallback)
                if fallback:
                    w["fallback"].set_image(a.path)
            w["empty"].setVisible(not a.sheet and not fallback)
            self._set_button_role(w["upload"], "" if has_sheet else "primary")
            w["upload"].setText("Relink PNG…" if a.error else "Import PNG…")
            w["prompt"].setText(("Repair " if a.error else "Add ") + LOOKS[self.variant] + " " + KINDS[kind].lower())
            note = "Using Default · " if inherited else ""
            if a.sheet:
                note += caption(a.sheet) + " px"
                studio.grid.setAccessibleName(f"{LOOKS[self.variant]} {KINDS[kind]} · {LOOKS[a.variant]} sheet")
            elif a.error:
                note += a.error
            elif kind == "portrait":
                note += "Drop a PNG with two columns of square faces and at least three rows. HD supported."
            else:
                minimum = 416 if doc["character"].get("romanceable") and self.variant != "beach" else 128
                note += f"Drop a PNG with four columns of 16 × 32 poses, at least 64 × {minimum} px."
            if isinstance(a.record, dict):
                source = artwork_source_metadata(a.record).get("source")
                if source and source.get("provider"):
                    note += " · " + template_source_metadata(source)["attribution"]
                elif a.record.get("source_history"):
                    note += " · Previous sheet's source retained in project history."
            w["info"].setText(note)
            w["info"].setToolTip(str(a.path or ""))
        all_ready = all(a.sheet for a in self._asset.values())
        self.review_button.setEnabled(any(a.record for a in self._asset.values()) or any(
            sheet.get(k) for sheet in doc["artwork"].get("variants", {}).values() for k in KINDS))
        self._set_button_role(self.review_button, "primary" if all_ready else "")
        for w in self.cards.values():
            self._set_button_role(w["preview"].paint_button, "" if all_ready else "primary")
        if reset and not self._asset["sprite"].record and self._asset["portrait"].record:
            self.kind = "portrait"
        self.select_kind(self.kind)

    def _dismiss_selection_note(self, _index):
        if self._selection_note:
            self._selection_note = ""
            self._sync_actions()

    def _sync_actions(self):
        if self.kind not in self._asset:
            return
        a = self._asset[self.kind]
        for k, w in self.cards.items():
            w["select"].setVisible(k == self.kind and w["select"].count() > 1 and w["select"].isEnabled())
            w["options"].setVisible(k == self.kind)
        self.import_action.setText(f"Import {LOOKS[self.variant]} {self.kind} PNG…")
        details = []
        for k in ("portrait", "sprite"):
            asset = self._asset[k]
            name = LOOKS[asset.variant] if asset.sheet else "Relink" if asset.record else "Missing"
            details.append(f"{name} {KINDS[k].lower()}")
        if not self.variant and all(v.sheet for v in self._asset.values()):
            details = ["Default"]
        if a.sheet:
            issue = sheet_issue(a.sheet, self.window.document["character"], a.variant)
            details.append(caption(a.sheet))
            if issue:
                details.insert(0, "Draft · " + issue)
            if self.cards[self.kind]["select"].count() <= 1 or self.variant != a.variant:
                details.append(VERSIONS[version(a.record)])
        beach = self.variant == "beach"
        configured = beach and any(self.artwork_set().get(k) for k in KINDS)
        self.visits.setVisible(configured)
        self.visits.setChecked(island_visits_enabled(self.window.document["character"], self.window.document["artwork"].get("variants")))
        if beach and not configured:
            details.insert(0, "Add Beach art to enable resort visits")
        if a.error and "at most" in a.error:
            details = ["Large sheet · Simple viewer", a.error]
        if self.kind == "sprite" and self._selection_note:
            details.append(self._selection_note)
        self._status_text = " · ".join(details)
        self.appearance_info.setText(self._status_text)
        self.appearance_info.setToolTip(self._status_text + "\n" + self.cards[self.kind]["info"].text() + "\n" + str(a.path or ""))
        self._sync_marks()
        self._adapt()

    def _sync_marks(self):
        a = self._asset[self.kind]
        for control in (self.review_menu, self.flags, self.next_issue):
            control.setVisible(bool(a.sheet))
        if not a.sheet:
            self.review_status.setText(a.error if a.error else "Add art to begin reviewing.")
            return
        marks = review_marks(self.window.document, a, self.studio.context)
        self.studio.set_marks(marks)
        self.studio.grid.checked_actions = checked_actions(self.window.document, a, self.studio.context)
        self.studio.grid.viewport().update()
        flagged = {n for n, state in marks.items() if state == "flag"}
        if not flagged:
            self._review_filter = False
        self.flags.setEnabled(bool(flagged))
        self.flags.setText(f"Flagged  {len(flagged)}")
        self.flags.setChecked(self._review_filter)
        if self._review_filter or self.studio.active_filter == "Flagged":
            self.studio.set_filter(flagged if self._review_filter else None, "Flagged" if self._review_filter else "")
        good = len(marks) - len(flagged)
        text = f"{good} of {a.sheet.frame_count} reviewed"
        if a.kind == "sprite":
            animations = sum(action.playable for action in self.studio.context.actions)
            if animations:
                text += f"  ·  {len(self.studio.grid.checked_actions)}/{animations} animations checked"
        if self.variant != a.variant:
            text += f"  ·  Shared with {LOOKS[a.variant]}"
        if a.kind == "portrait" and portrait_scale(a.sheet.width, a.sheet.height) > 1:
            text += "  ·  Requires Scale Up Unofficial"
        self.review_status.setText(text)
        self.review_status.setToolTip(text)
        self.next_issue.setEnabled(good < a.sheet.frame_count)

    def _filter_changed(self, kind, mode):
        if kind == self.kind:
            self._review_filter = mode == "Flagged"
            self.flags.setChecked(self._review_filter)

    def toggle_flags(self, checked):
        self._review_filter = checked
        self._sync_marks()

    def next_unresolved(self):
        a = self._asset[self.kind]
        marks = review_marks(self.window.document, a, self.studio.context)
        for step in range(1, a.sheet.frame_count + 1):
            index = (self.studio.current_frame + step) % a.sheet.frame_count
            if marks.get(index) != "good":
                self._review_filter = False
                self._sync_marks()
                self.studio.select_frame(index)
                return

    def mark_current(self, state):
        a = self._asset.get(self.kind)
        n = self.studio.current_frame
        if not a or not a.sheet or not 0 <= n < a.sheet.frame_count:
            return
        marks = review_marks(self.window.document, a, self.studio.context)
        ids = (n,) if self.studio.grid.sheet_view else self.studio.current_pose
        if state == "good" and len(ids)>1 and any(marks.get(i)=="flag" for i in ids):
            ids = tuple(i for i in ids if marks.get(i)!="flag")
        if ids:
            self._mark(ids, "" if all(marks.get(i) == state for i in ids) else state)

    def _mark(self, indices, state):
        record_marks(self.window.document, self._asset[self.kind], self.studio.context, indices, state)
        self.window.content_changed()
        self._sync_marks()

    def rename_pose(self):
        a, index = self._asset[self.kind], self.studio.current_frame
        if not a.sheet or not 0 <= index < a.sheet.frame_count:
            return
        self.studio.stop_playback()
        source = a.variant or "default"
        art = self.window.document["artwork"]
        text, ok = QInputDialog.getText(self, "Name artwork", f"{LOOKS[a.variant]} · {a.kind} {index}  (blank restores the suggested label)",
                                       text=self.studio.context.labels.get(index, ""))
        if ok:
            labels = art
            for key in ("labels", source, a.kind):
                if not isinstance(labels.get(key), dict):
                    labels[key] = {}
                labels = labels[key]
            if text.strip():
                labels[str(index)] = text.strip()[:64]
            else:
                labels.pop(str(index), None)
            self.window.content_changed()
            self.refresh()

    def set_visits(self, enabled):
        self.window.document["character"]["island_visits"] = enabled
        self.changed.emit()
        self.refresh()

    def open_issue(self, issue):
        parts = issue.get("field", "").split(".")
        self.select_appearance(parts[1] if parts[0] == "appearances" and len(parts) > 1 else None)
        if parts[-1] in KINDS:
            self.select_kind(parts[-1])
        match = re.search(r"(?:\$|#|frame )(\d{1,6})", issue.get("message", ""))
        if match and self.studio.sheet:
            self.studio.select_frame(int(match.group(1)))

    def open_use(self, usage):
        target = usage.target
        section, _, suffix = target.partition(".")
        if section in ("story", "dialogue", "schedule", "gifts", "identity", "life"):
            item = QListWidgetItem()
            group = {"story": "events", "dialogue": "dialogues"}.get(section, section)
            item.setData(Qt.ItemDataRole.UserRole, {"field": group + ("." + suffix if suffix else ""),
                                                      "reply": getattr(usage, "reply", 0)})
            self.window.export_page.open_issue(item)
        elif section == "artwork" and "kiss" in target:
            self.kiss_settings()

    def compare(self, kind):
        studio = self.cards[kind]["preview"]
        studio.stop_playback()
        menu = QMenu(self)
        a = self._asset[kind]
        for variant, name in LOOKS.items():
            if variant == self.variant:
                continue
            if variant and not records(self.window.document, variant).get(kind):
                continue
            menu.addAction(name).setData(("outfit", variant))
        if isinstance(a.record, dict):
            for key, name in VERSIONS.items():
                if a.record.get(key) and key != version(a.record):
                    menu.addAction(name).setData(("version", key))
        menu.addSeparator()
        menu.addAction("Choose reference PNG…").setData(("file", None))
        menu.addAction("From my game…").setData(("game", None))
        if studio.reference:
            menu.addAction("End comparison").setData(("clear", None))
        action = menu.exec(studio.compare_button.mapToGlobal(studio.compare_button.rect().bottomLeft()))
        menu.deleteLater()
        if not action:
            return
        mode, value = action.data()
        try:
            if mode in ("version", "outfit"):
                asset = self.library.get(a.variant, kind, selected=value) if mode == "version" else self.library.get(value, kind)
                if not asset.sheet:
                    raise ArtworkValidationError(asset.error or "No matching sheet")
                reference = asset.sheet
            elif mode == "file":
                path = QFileDialog.getOpenFileName(self, "Choose reference", "", "PNG sheets (*.png)")[0]
                if not path:
                    return
                reference = load_review_sheet(path, kind, "Reference")
            elif mode == "game":
                dialog = ArtworkTemplateDialog(LOOKS[self.variant], self, comparison=True)
                try:
                    if dialog.exec() != QDialog.DialogCode.Accepted:
                        return
                    reference = load_review_sheet(dialog.loaded[kind], kind, dialog.loaded.get("name", "From game"))
                finally:
                    dialog.deleteLater()
            else:
                reference = None
            studio.set_reference(reference)
        except (ValueError, OSError) as exc:
            self.window.show_error("Could not compare artwork", str(exc))

    def create_review(self, kind=None):
        """Resolve a copy: even legacy provenance normalization stays read-only."""
        document = deepcopy(self.window.document)
        sheets, originals, notes = {}, {}, []
        name = document["character"].get("name") or "Your character"
        appearance = APPEARANCE_VARIANTS.get(self.variant, "Default")
        for asset_kind in ("portrait", "sprite"):
            try:
                artwork = document["artwork"]
                override = artwork.get("variants", {}).get(self.variant, {}).get(asset_kind) if self.variant else artwork.get(asset_kind)
                inherited = bool(self.variant and not override)
                variant = None if inherited else self.variant
                path = resolve_artwork(document, self.window.project_file, asset_kind, variant=variant) if self.window.project_file else None
                if not path:
                    continue
                caption = name + (" · Default" if inherited else " · " + appearance)
                sheets[asset_kind] = load_review_sheet(path, asset_kind, caption)
                if inherited:
                    notes.append(f"{asset_kind.title()} uses Default because {appearance} has no override.")
                original_document = deepcopy(document)
                records = original_document["artwork"] if variant is None else original_document["artwork"]["variants"][variant]
                record = records.get(asset_kind)
                if isinstance(record, dict) and not record.get("original"):
                    continue
                if isinstance(record, dict):
                    record["selected"] = "original"
                original = resolve_artwork(original_document, self.window.project_file, asset_kind, variant=variant)
                if original:
                    originals[asset_kind] = original
            except (ProjectError, ArtworkValidationError, OSError, ValueError) as exc:
                notes.append(f"{asset_kind.title()}: {exc}")
        dialog = ArtworkReviewDialog(name, sheets, appearance=appearance, originals=originals, notes=notes, parent=self)
        active = kind or ("sprite" if "sprite" in sheets else "portrait")
        dialog.set_kind(active)
        dialog.select_frame(self.cards[active]["preview"].current_frame)
        return dialog

    def open_review(self, kind=None):
        dialog = self.create_review(kind)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def choose_template(self):
        appearance = APPEARANCE_VARIANTS.get(self.variant, "Default")
        dialog = ArtworkTemplateDialog(appearance, self)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.apply_template(dialog.loaded, review=True)
        finally:
            dialog.deleteLater()

    def apply_template(self, template, *, review=False):
        """Import both validated sheets before changing either selected record."""
        if not template:
            return False
        try:
            for kind in ("portrait", "sprite"):
                inspect_artwork(template[kind])
            if review and not confirm_changes(self, self.variant, {k: template[k] for k in KINDS}, "Use both sheets"):
                return False
            if not self.window.ensure_saved():
                return False
            records = {}
            for kind in ("portrait", "sprite"):
                relative = import_artwork(template[kind], self.window.project_file, kind)
                source = {
                    **template_source_metadata(template), "template": template["id"],
                    "url": template.get("source_url", ""),
                    **deepcopy(template.get("source", {})),
                    **deepcopy(template.get(kind + "_source", {})),
                }
                if not source.get("url"):
                    source.pop("url", None)
                source = validate_source(source)
                expected_hash = source.get("sha256")
                if expected_hash:
                    copied = self.window.project_file.parent / relative
                    if hashlib.sha256(copied.read_bytes()).hexdigest() != expected_hash:
                        raise ProjectError("The exported artwork changed after preview. Load the template again before using it.")
                record = {
                    "original": relative, "prepared": None, "selected": "original",
                    "source": source,
                }
                history = self._merged_source_history(self.artwork_set().get(kind))
                if history:
                    record["source_history"] = history
                records[kind] = record
            self.artwork_set(create=True).update(records)
            self.changed.emit()
            self.refresh()
            self.window.statusBar().showMessage("Template loaded. Select a pose or expression to paint it, or choose More → Save PNG copy.", 15000)
            return True
        except (ValueError, OSError) as exc:
            self.window.show_error("Could not use template", str(exc))
            return False

    def save_png_copy(self, kind):
        try:
            if not self.window.project_file:
                return
            variant = self.variant if self.artwork_set().get(kind) else None
            source = resolve_artwork(self.window.document, self.window.project_file, kind, variant=variant)
            if not source:
                return
            inspect_artwork(source)
            directory = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or str(Path.home())
            destination, _ = QFileDialog.getSaveFileName(self, "Save a separate PNG to edit", str(Path(directory) / f"{kind}.png"), "PNG artwork (*.png)")
            if not destination:
                return
            if not destination.lower().endswith(".png"):
                destination += ".png"
            artwork = self.window.document["artwork"]
            protected = set()
            for appearance in (artwork, *artwork.get("variants", {}).values()):
                for asset_kind in ("portrait", "sprite"):
                    record = appearance.get(asset_kind)
                    references = [record] if isinstance(record, str) else [record.get(key) for key in ARTWORK_VERSIONS] if record else []
                    protected.update((self.window.project_file.parent / reference).resolve() for reference in references if reference)
            if Path(destination).resolve() in protected:
                raise ProjectError("Choose a separate file so your imported original stays unchanged.")
            output = QSaveFile(destination)
            if not output.open(QIODevice.OpenModeFlag.WriteOnly):
                raise OSError(output.errorString())
            payload = source.read_bytes()
            if output.write(payload) != len(payload) or not output.commit():
                raise OSError(output.errorString())
            self.window.statusBar().showMessage("PNG copy saved. Edit it in your pixel editor, then upload the edited sheet here.", 12000)
        except (ArtworkValidationError, ProjectError, OSError) as exc:
            self.window.show_error("Could not save PNG copy", str(exc))

    def _painting_references(self, kind, record, *, parent_getter=None):
        """Tracing sources offered in the painter: the original upload and the game's villagers."""
        references = []
        original = record if isinstance(record, str) else record.get("original") if isinstance(record, dict) else None
        if original:
            path = self.window.project_file.parent / original
            references.append(("Original upload", lambda: (open_png(path.read_bytes()), "Original upload")))

        def from_game():
            owner = parent_getter() if parent_getter is not None else self
            dialog = ArtworkTemplateDialog(APPEARANCE_VARIANTS.get(self.variant, "Default"), owner or self, comparison=True)
            try:
                if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.loaded:
                    return None
                template = dialog.loaded
                return open_png(Path(template[kind]).read_bytes()), f"{template.get('name', 'Villager')} from my game"
            finally:
                dialog.deleteLater()
        references.append(("A villager from my game…", from_game))
        return references

    def paint(self, kind, *, review=False, blank=False):
        """Paint the selected sheet in layers, or a new one, and select the result for export."""
        if not self.window.ensure_saved():
            return
        self.studio.stop_playback()
        project_file = self.window.project_file
        record = self.artwork_set().get(kind)
        if isinstance(record, dict) and record.get("painted") and record.get("selected", "original") != "painted":
            selected_name = {"prepared": "prepared copy", "generated": "AI-generated version"}.get(
                record.get("selected"), "original upload")
            answer = QMessageBox.question(
                self,
                f"Replace painted {kind} sheet?",
                f"You already have a painted {kind} sheet, while the {selected_name} is currently selected. "
                f"Painting now will start from the {selected_name} and replace your existing painted version if you save. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        inherited = bool(self.variant and not record)
        base_record = self.window.document["artwork"].get(kind) if inherited else record
        try:
            source = None if blank else resolve_artwork(deepcopy(self.window.document), project_file, kind, variant=None if inherited else self.variant)
            if source is not None and source.is_file():
                inspect_artwork(source)
                document, restored = open_painting(source.read_bytes(), kind, project_root=project_file.parent)
            else:
                romanceable = self.window.document["character"].get("romanceable", False)
                document, restored = blank_painting(kind, *new_sheet_size(kind, romanceable=romanceable and self.variant != "beach")), False
        except (ProjectError, ArtworkValidationError, SheetError, OSError) as exc:
            self.window.show_error("Could not open the painter", str(exc))
            return
        appearance = APPEARANCE_VARIANTS.get(self.variant, "Default")
        context = f"{appearance} appearance" + (" · starting from Default" if inherited and not blank else "")

        def review_painting(payload):
            with tempfile.TemporaryDirectory(prefix="meetcute-paint-") as folder:
                candidate = Path(folder) / "Painted.png"
                candidate.write_bytes(payload)
                if not confirm_changes(self, self.variant, {kind: candidate}, "Use painted sheet"):
                    raise ValueError("Back in the painter. Your work is still here.")

        painter_holder = []
        dialog = PixelPainterDialog(
            document, kind=kind, title=f"Paint the {kind} sheet", context=context,
            save_text="Review changes…" if review else "Use painted sheet",
            focus_frame=self.cards[kind]["preview"].current_frame if source else None,
            max_bytes=MAX_ARTWORK_BYTES, validate=review_painting if review else None,
            references=self._painting_references(
                kind, base_record, parent_getter=lambda: painter_holder[0] if painter_holder else self
            ),
            parent=self,
        )
        painter_holder.append(dialog)
        if restored:
            dialog.show_message("Your layers from last time are back.")
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted or dialog.result_png is None:
                return
            payload = dialog.result_png
            painted = import_painted_artwork(payload, project_file, kind)
            if isinstance(record, str):
                updated = {"original": record, "prepared": None, "painted": painted, "selected": "painted"}
            elif isinstance(record, dict):
                updated = {**deepcopy(record), "painted": painted, "selected": "painted"}
                if record.get("selected") == "generated":
                    updated["painted_from_generated"] = True
                elif record.get("selected") != "painted":
                    updated.pop("painted_from_generated", None)
            else:
                updated = {"painted": painted, "selected": "painted"}
                if inherited and isinstance(base_record, dict):
                    # A repainted Default sheet still credits where Default came from.
                    updated.update(artwork_source_metadata(base_record))
            if source and self.cards[kind]["preview"].sheet:
                context = self.cards[kind]["preview"].context
                carry_artwork_context(updated, context, load_review_sheet(project_file.parent / painted, kind))
            self.artwork_set(create=True)[kind] = updated
            self.changed.emit()
            self.refresh()
            try:
                save_layers(project_file.parent, document, payload)
                message = "Painted sheet selected for export. Its layers are kept for next time."
            except LayerFileError as exc:
                message = f"Painted sheet selected for export, but its layers could not be kept: {exc}"
            self.window.statusBar().showMessage(message, 12000)
        except (ValueError, OSError) as exc:
            self.window.show_error("Could not save the painted sheet", str(exc))
        finally:
            dialog.deleteLater()

    def import_sheet_file(self, kind, path, *, review=False):
        if not path:
            return False
        try:
            inspect_artwork(path)
            if review and not confirm_changes(self, self.variant, {kind: path}, "Use PNG"):
                return False
            if not self.window.ensure_saved():
                return False
            previous = self.artwork_set().get(kind)
            relative = import_artwork(path, self.window.project_file, kind)
            record = {"original": relative, "prepared": None, "selected": "original"}
            history = self._merged_source_history(previous)
            if history:
                record["source_history"] = history
            self.artwork_set(create=True)[kind] = record
            self.changed.emit()
            self.refresh()
            return True
        except (ArtworkValidationError, ProjectError, OSError) as exc:
            self.window.show_error("Artwork needs attention", str(exc))
            return False

    def upload(self, kind, *, review=False):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a complete " + kind + " sheet", "", "PNG artwork (*.png)")
        if not path:
            return
        self.import_sheet_file(kind, path, review=review)

    def prepare(self, kind, *, review=False):
        if not self.window.project_file:
            return
        record = self.artwork_set().get(kind)
        if not record:
            return
        original_document = deepcopy(self.window.document)
        if isinstance(record, dict):
            artwork = original_document["artwork"]
            if self.variant:
                artwork = artwork["variants"][self.variant]
            artwork[kind]["selected"] = "original"
        try:
            source = resolve_artwork(original_document, self.window.project_file, kind, variant=self.variant)
            dialog = PreparationDialog(source, kind, self.window.document["character"]["romanceable"] and self.variant != "beach", self)
            try:
                if dialog.exec() != QDialog.DialogCode.Accepted:
                    return

                if review and not confirm_changes(self, self.variant, {kind: dialog.prepared}, "Use prepared copy"):
                    return
                relative = import_artwork(dialog.prepared, self.window.project_file, kind)
                if isinstance(record, str):
                    record = {"original": record}
                record = {**record, "prepared": relative, "selected": "prepared"}
                self.artwork_set(create=True)[kind] = record
                self.changed.emit()
                self.refresh()
            finally:
                dialog.temporary.cleanup()
                dialog.deleteLater()
        except (ProjectError, ArtworkValidationError, OSError) as exc:
            self.window.show_error("Could not prepare artwork", str(exc))

    def select_source(self, kind, *, review=False):
        record = self.artwork_set().get(kind)
        key = self.cards[kind]["select"].currentData()
        if not isinstance(record, dict) or key == version(record) or key not in VERSIONS:
            return
        if review:
            proposed = self.library.get(self.variant, kind, selected=key)
            if not proposed.sheet:
                self.window.show_error("Version unavailable", proposed.error or "Relink this file first.")
                self.refresh()
                return
            if not confirm_changes(self, self.variant, {kind: proposed.path}, "Use " + VERSIONS[key]):
                self.refresh()
                return
        record["selected"] = key
        self.changed.emit()
        self.refresh()

    def remove(self, kind, *, review=False):
        if not self.artwork_set().get(kind):
            return
        if review:
            fallback = self.library.get(None, kind).path if self.variant else None
            if not confirm_changes(self, self.variant, {kind: fallback},
                                   "Use Default again" if self.variant else "Remove sheet"):
                return
        self.artwork_set()[kind] = None
        self.changed.emit()
        self.refresh()

    def create_outfit(self):
        if not self.variant:
            return
        chosen = choose_outfit(self)
        if not chosen or not confirm_changes(self, self.variant, {k: a.path for k, a in chosen.items()},
                                             "Create " + LOOKS[self.variant] + " outfit"):
            return
        copied = {}
        for kind, asset in chosen.items():
            record = deepcopy(asset.record)
            if isinstance(record, str):
                record = {"original": record, "selected": "original"}
            alternates = {k: self.library.get(asset.variant, kind, selected=k).path for k in ARTWORK_VERSIONS
                          if k != version(record) and record.get(k)}
            copy_artist_context(self.window.project_file.parent, asset.variant, kind, record,
                                {k: path for k, path in alternates.items() if path})
            carry_artwork_context(record, self.library.context(asset), asset.sheet)
            copied[kind] = record
        self.artwork_set(create=True).update(copied)
        self.changed.emit()
        self.refresh()

    def kiss_settings(self):
        values = choose_kiss(self)
        if values:
            self.window.document["character"].update(values)
            self.changed.emit()
            self.refresh()

    def game_sprites(self):
        from .artwork_reference import SpriteReferenceDialog
        game = self.window._connected_game_root()
        if not game:
            from .game_connection import open_find_game
            if not open_find_game(self):
                return
            game = self.window._connected_game_root()
        if not game:
            return
        self.studio.stop_playback()
        dialog = SpriteReferenceDialog(game, self, can_compare=bool(self._asset["sprite"].sheet))
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted and dialog.sheet:
                self.select_kind("sprite")
                self.studio.set_reference(dialog.sheet)
        finally:
            dialog.deleteLater()

    def organize_sprites(self):
        from .artwork_organizer import OrganizerDialog
        a = self._asset["sprite"]
        if not a.sheet:
            return
        self.select_kind("sprite")
        view = self.studio
        view.stop_playback()
        original = view.context.manual_groups
        dialog = OrganizerDialog(a.sheet, view.context, view.current_frame, self,
                                 action_id=view.grid.action_id, picked=view.grid.picked)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted or list(original) == dialog.groups:
                return
            target = records(self.window.document, a.variant)
            if self.library.get(self.variant, "sprite").sheet != a.sheet:
                self.window.show_error("Artwork changed", "Reopen Organize to check the new artwork.")
                return
            target["sprite"] = store_groups(a.record, a.sheet, deepcopy(dialog.groups))
            selected = dialog.listing.currentRow()
            view.grid.clear_picks()
            view.grid.pick_mode = False
            self.window.content_changed()
            self.refresh()
            if 0 <= selected < len(dialog.groups):
                key = "manual:" + str(dialog.groups[selected].get("id"))
                action = view.context.by_id.get(key)
                if action and action.cells:
                    view.set_sheet_view(False)
                    view.select_frame(action.cells[0], action.id)
        finally:
            dialog.deleteLater()

    def confirm_group(self, entire, action_id=None):
        selected = review_group(self, entire, action_id)
        if selected:
            self._mark(selected, "good")

    def review_all(self):
        from .artwork_confirmation import ArtworkConfirmation
        self.studio.stop_playback()
        dialog = ArtworkConfirmation(self)
        try:
            dialog.exec()
            action = dialog.finish_action
        finally:
            dialog.deleteLater()
        if not action:
            return
        if action[0] == "go":
            _, variant, kind, index = action
            self.select_appearance(variant)
            self.select_kind(kind)
            if index is not None:
                self.studio.select_frame(index)
        elif action[0] == "motion":
            self.select_appearance(action[1])
            self.select_kind("sprite")
            chosen = self.studio.context.by_id.get(action[2])
            if chosen and chosen.playable:
                self.studio.set_filter(None)
                self.studio.select_frame(chosen.cells[0], chosen.id)
                self.confirm_group(False, chosen.id)
        elif action[0] == "kiss":
            self.kiss_settings()
        elif action[0] == "issue":
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, action[1])
            self.window.export_page.open_issue(item)
        elif action[0] in ("test", "export"):
            self.window.open_section("export")
            self.window.export_page.tabs.setCurrentIndex(1 if action[0] == "test" else 0)
            if action[0] == "test":
                tests = self.window.playtest.tests
                for row in range(tests.count()):
                    if tests.item(row).data(Qt.ItemDataRole.UserRole).get("id") == "artwork":
                        tests.setCurrentRow(row)
                        break
