"""Read-only, selectable artwork workspace shared by project and candidate previews.

Local playback state belongs to this widget. Changes to project artwork, references
and review marks always go through the owner, never a playback tick.
"""
from __future__ import annotations

from functools import partial

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QBoxLayout, QComboBox, QCompleter, QDialog, QFrame, QGridLayout, QHBoxLayout,
    QInputDialog, QLayout, QMenu, QPushButton, QSizePolicy, QToolTip, QVBoxLayout, QWidget,
)

from meetcute_core.artwork_context import ArtworkClip, ArtworkContext, build_artwork_context
from meetcute_core.dialogue_pages import EMOTIONS
from .artwork_grid import ArtworkGrid
from .artwork_stage import ExpandedStage, FrameStage, PreviewSequenceEditor, TimingStrip
from .skin import COLORS
from .widgets import button, label


def _action(menu, title, handler, checked=None):
    action = menu.addAction(title.replace("&", "&&"))
    if checked is not None:
        action.setCheckable(True)
        action.setChecked(checked)
    action.triggered.connect(lambda _=False: handler())
    return action


def _row(*widgets):
    box = QWidget()
    layout = QHBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(5)
    for item in widgets:
        layout.addWidget(item)
    return box


def _short(text, length=20):
    return text if len(text) <= length else text[:length - 1] + "…"


def _styles(c):
    return f"""
    QFrame#artInspector, QFrame#artGallery {{
        background: {c['paper']}; border: 1px solid {c['rule']}; border-radius:4px;
    }}
    QWidget#artStudio QPushButton {{
        border-image:none; border:1px solid {c['rule_strong']}; color:{c['text']};
        background:{c['paper']}; border-radius:4px; padding:2px 7px; min-height:24px;
    }}
    QWidget#artStudio QPushButton:checked {{
        background:{c['success_soft']}; border-color:{c['primary']}; color:{c['success']};
    }}
    QWidget#artStudio QPushButton:hover {{ background:{c['highlight']}; border-color:{c['cedar_dark']}; }}
    QWidget#artStudio QPushButton:pressed {{ background:{c['pressed']}; }}
    QWidget#artStudio QPushButton:focus {{ border:2px solid {c['gold']}; padding:1px 6px; }}
    QWidget#artStudio QPushButton:disabled {{ color:{c['disabled']}; border-color:{c['rule']}; }}
    QWidget#artStudio QPushButton#primary {{
        background:{c['primary']}; color:{c['paper']}; border-color:{c['primary_border']};
    }}
    QWidget#artStudio QPushButton#primary:hover {{ background:{c['primary_hover']}; }}
    QWidget#artStudio QPushButton#flag:checked {{
        color:{c['warning']}; background:{c['warning_soft']}; border-color:{c['warning_rule']};
    }}
    QWidget#artStudio QPushButton#useLink {{
        border:none; color:{c['link']}; background:{c['highlight']}; font-weight:500;
    }}
    QWidget#artStudio QPushButton#useLink:hover {{ background:{c['selected']}; }}
    QWidget#artStudio QPushButton#useLink:disabled {{ color:{c['muted']}; background:transparent; }}
    QWidget#artStudio QPushButton#useLink:focus {{ border:1px solid {c['gold']}; }}
    QWidget#artStudio QComboBox {{ min-height:22px; padding:2px 24px 2px 6px; }}
    QWidget#artStudio QComboBox QLineEdit {{ border:none; padding:0; background:transparent; }}
    QWidget#artStudio QLabel#studioTitle {{ font-size:15px; font-weight:600; }}
    QWidget#artStudio QLabel#dialogueSample {{
        border:1px solid {c['rule']}; border-left:3px solid {c['cedar_mid']};
        background:{c['dialogue_paper']}; padding:4px 7px; border-radius:3px;
    }}
    """


class _InspectorAction(QPushButton):
    """Preserve the full accessible action and compact its caption only while painting."""

    def __init__(self, title, action):
        super().__init__(title)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.clicked.connect(action)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)

    def initStyleOption(self, option):
        super().initStyleOption(option)
        available = self.width() - 16
        metrics = self.fontMetrics()
        if metrics.horizontalAdvance(option.text) <= available:
            return
        if option.text.startswith("Paint ") and option.text.endswith(" copy"):
            caption = "Paint copy" if metrics.horizontalAdvance("Paint copy") + 2 <= available else "Edit copy"
        else:
            caption = {"Paint pose": "Paint", "Paint face": "Paint", "End compare": "End split",
                       "Compare…": "Compare", "+ Add to preview": "+ Preview"}.get(option.text, option.text)
        option.text = metrics.elidedText(caption, Qt.TextElideMode.ElideRight, available)


class ArtworkStudio(QWidget):
    frame_changed = Signal(int)
    filter_changed = Signal(str)
    paint_requested = Signal()
    compare_requested = Signal()
    use_requested = Signal(object)
    previous_requested = Signal()
    rename_requested = Signal()
    mark_requested = Signal(str)
    organize_requested = Signal()
    review_requested = Signal(str)

    def __init__(self, kind, parent=None):
        super().__init__(parent)
        self.setObjectName("artStudio")
        self.setStyleSheet(_styles(COLORS))
        self.kind = kind
        self.sheet = self.reference = None
        self.context = ArtworkContext()
        self.current_frame = 0
        self.pixmap, self.reference_pixmap = QPixmap(), QPixmap()
        self.reference_index = self.join_start = self.preview_zoom = None
        self.background = "checker"
        self.pixel_grid = self.baseline = self.all_walks = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.advance_frame)
        self.clip = None
        self.action = None
        self._continuous = False
        self._history = []
        self.step = 0
        self.speed = 1
        self.sequence = []
        self.marks = {}
        self._filter = None
        self._filter_name = ""
        self._restore = None
        self._gallery_pos = None
        self._compact = self._short = self._tiny = False
        self._visible_marks = True
        self._external = False
        self._pinned_text = None
        self._layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(10)
        self._build_gallery()
        self._build_inspector()
        self._layout.addWidget(self.gallery, 1)
        self._layout.addWidget(self.inspector)
        self._sync()
        self._adapt()
        # _adapt attaches the inspector buttons. Return in Jump belongs to
        # the search field even inside a dialog with a default button.
        for control in self.findChildren(QPushButton):
            control.setAutoDefault(False)

    @property
    def frame_count(self):
        return self.sheet.frame_count if self.sheet else 0

    def frame_id(self, index=None):
        i = self.current_frame if index is None else index
        return ("$" if self.kind == "portrait" else "#") + str(i)

    def _build_gallery(self):
        self.gallery = QFrame()
        self.gallery.setObjectName("artGallery")
        layout = QVBoxLayout(self.gallery)
        layout.setContentsMargins(5, 7, 5, 4)
        layout.setSpacing(5)
        self.gallery_button = button("Gallery", lambda: self.set_sheet_view(False))
        self.sheet_button = button("Sheet", lambda: self.set_sheet_view(True))
        for control in (self.gallery_button, self.sheet_button):
            control.setCheckable(True)
        self.gallery_button.setChecked(True)
        self.jump = QComboBox()
        self.jump.setProperty("projectHistoryTransient", True)
        self.jump.setEditable(True)
        self.jump.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.jump.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.jump.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.jump.setMinimumWidth(78)
        self.jump.setAccessibleName("Jump to a number, name or row")
        self.jump.lineEdit().setPlaceholderText("Jump to…")
        self.jump.lineEdit().setClearButtonEnabled(True)
        self.jump.lineEdit().setMaxLength(100)
        self.jump.setToolTip("Enter a frame number, name or row (e.g. row 4).")
        self.jump.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.jump.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.jump.lineEdit().returnPressed.connect(self._jump_text)
        self.jump.activated.connect(self._jump_item)
        self.less = button("−", lambda: self.zoom_by(-1))
        self.more = button("+", lambda: self.zoom_by(1))
        self.filters = button("Filter", self._filters_menu)
        for b, title in ((self.less, "Smaller artwork"), (self.more, "Larger artwork"),
                         (self.filters, "Gallery filters and sheet display")):
            b.setAccessibleName(title)
            b.setToolTip(title)
        self.bar = _row(self.gallery_button, self.sheet_button, self.jump, self.less, self.more, self.filters)
        self.bar.layout().setStretch(2, 1)
        layout.addWidget(self.bar)
        self.grid = ArtworkGrid()
        self.grid.selected.connect(lambda index: self.select_frame(index, self.grid.action_id))
        self.grid.play.connect(self.play_group)
        self.grid.review.connect(self.review_requested.emit)
        self.grid.picks_changed.connect(self._counts)
        self.grid.toggle_play.connect(self.toggle_play)
        self.grid.activated.connect(self.expand)
        self.grid.options.connect(self._context_menu)
        self.grid.jump.connect(self._type_jump)
        self.grid.zoom_by.connect(self.zoom_by)
        self.grid.zoom_changed.connect(self._counts)
        layout.addWidget(self.grid, 1)
        self.results = label("", "hint")
        self.results.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.show_all = button("Show all", self._show_all)
        self.show_all.hide()
        self.animations = button("Animations…", self._animations_menu)
        self.animations.setVisible(self.kind == "sprite")
        self.organize = button("Organize…", self._organize)
        self.organize.setToolTip("Select poses with ⌘/Ctrl or Shift, then organize them or make an animation.")
        self.organize.setVisible(self.kind == "sprite")
        self.jump_back = button("Back", self._back_to_result)
        self.jump_back.setAccessibleName("Back to previous selection and filter")
        self.jump_back.hide()
        footer = _row(self.results, self.jump_back, self.show_all, self.organize, self.animations)
        footer.layout().setStretch(0, 1)
        layout.addWidget(footer)

    def _build_inspector(self):
        self.inspector = QFrame()
        self.inspector.setObjectName("artInspector")
        self.detail = QGridLayout(self.inspector)
        self.detail.setContentsMargins(10, 10, 10, 10)
        self.detail.setSpacing(7)
        self.heading = label("", "studioTitle")
        self.heading.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.expand_button = button("Expand", self.expand)
        self.expand_button.setAccessibleName("Expand preview")
        self.expand_button.setToolTip("Expand and inspect at actual pixels")
        self.title_row = _row(self.heading, self.expand_button)
        self.title_row.layout().setStretch(0, 1)
        self.stage = FrameStage(self)
        self.stage.expand.connect(self.expand)
        self.source = label("", "hint")
        self.source.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.timeline = TimingStrip()
        self.timeline.seek.connect(self.seek)
        self.timeline.setToolTip("Frame above · Duration in milliseconds below. Select a step to pause.")
        self.prev = button("‹", lambda: self._move(-1))
        self.next = button("›", lambda: self._move(1))
        self.prev.setAccessibleName("Previous frame or animation step")
        self.next.setAccessibleName("Next frame or animation step")
        self.play_button = _InspectorAction("", self.toggle_play)
        self.rate = button("1×", self._speed)
        self.rate.setToolTip("Animation speed")
        self.play_row = _row(self.prev, self.play_button, self.next, self.rate)
        self.play_row.layout().setStretch(1, 1)
        self.paint_button = _InspectorAction("Paint…", self._paint)
        self.paint_button.setObjectName("primary")
        self.compare_button = _InspectorAction("Compare…", self._compare)
        self.view_button = button("View", self._view_menu)
        self.view_button.setToolTip("Zoom, background, guides and adjacent cells")
        self.edit_row = _row(self.paint_button, self.compare_button, self.view_button)
        self.edit_row.layout().setStretch(0, 1)
        self.edit_row.layout().setStretch(1, 1)
        self.info = label("", "hint")
        self.info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.sample = label("", "dialogueSample", True)
        self.sample.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.sample.setFixedHeight(59)
        self.uses = button("Used by…", self._uses_menu, "useLink")
        self.uses.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.join = button("Join right", self.toggle_join)
        self.join.setCheckable(True)
        self.usage_row = _row(self.uses, self.join)
        self.usage_row.layout().setStretch(0, 1)
        self.good = button("Looks good", lambda: self._mark("good"))
        self.flag = button("Flag", lambda: self._mark("flag"), "flag")
        self.good.setCheckable(True)
        self.flag.setCheckable(True)
        self.unresolved = button("Next ›", self.next_unresolved)
        self.unresolved.setToolTip("Next unreviewed or flagged slot")
        self.mark_row = _row(self.good, self.flag, self.unresolved)
        self.first = button("View walks" if self.kind == "sprite" else "View faces",
                            lambda: self.select_frame(0))
        self.back = button("Go back", self.previous_requested.emit)
        self.missing_row = _row(self.first, self.back)

    def minimumSizeHint(self):
        return QSize(286, 254)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._adapt()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return):
            # The editable combo has already processed the key.
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            if self.timer.isActive():
                self.stop_playback()
                return
            if self.jump.hasFocus():
                self.jump.clearEditText()
                self.grid.setFocus()
                return
            if self.grid.sheet_view:
                self.set_sheet_view(False)
                self.grid.setFocus()
                return
            if self._restore is not None:
                self._show_all()
                return
            if self.reference and not self._external:
                self.set_reference(None)
                return
        super().keyPressEvent(event)

    def _adapt(self):
        self._compact = self.width() < 714
        self._short = self.height() < 405
        self._tiny = self.width() < 415 or self.height() < 330
        self.less.setVisible(self.width() > 376)
        self.more.setVisible(self.width() > 376)
        self.filters.setText("…" if self.width() < 350 else "Grid" if self.grid.sheet_view else "Filter")
        self.expand_button.setText("⤢" if self._tiny else "Expand")
        width = self.width()
        self._layout.setDirection(QBoxLayout.Direction.BottomToTop if self._compact
                                  else QBoxLayout.Direction.LeftToRight)
        margin = 7 if self._compact or self._short else 11
        self.detail.setContentsMargins(margin, margin, margin, margin)
        self.detail.setSpacing(5 if self._compact or self._short else 8)
        self.inspector.setMinimumSize(0, 0)
        self.inspector.setMaximumSize(16777215, 16777215)
        if self._compact:
            self.inspector.setFixedHeight(132 if self._tiny or self._short else 184)
            self.stage.setFixedWidth(max(74, min(width - 245, 206)))
        else:
            inspector_width = max(277, min(364, width * 34 // 100))
            # Leave room for two adjacent rows of four sprites on wider workspaces.
            self.inspector.setFixedWidth(min(inspector_width, width - 704) if width >= 1040 else inspector_width)
            self.stage.setMinimumWidth(80)
            self.stage.setMaximumWidth(16777215)
        self.detail.setRowStretch(2, 0 if self._compact else 1)
        self.detail.setColumnStretch(0, 0 if self._compact else 1)
        self.detail.setColumnStretch(1, 1 if self._compact else 0)
        widgets = (self.title_row, self.source, self.stage, self.timeline, self.play_row,
                   self.edit_row, self.info, self.sample, self.usage_row, self.mark_row, self.missing_row)
        for r, widget in enumerate(widgets):
            if self._compact and widget is self.stage:
                self.detail.addWidget(widget, 0, 0, len(widgets), 1)
            else:
                self.detail.addWidget(widget, r, int(self._compact))
        self._sync()

    def _visibility(self):
        valid = self.current_frame < self.frame_count
        sprites = self.kind == "sprite"
        full = not self._compact and not self._short
        self.stage.setEnabled(valid)
        self.expand_button.setEnabled(valid)
        self.source.setVisible(valid and full)
        self.play_row.setVisible(valid)
        self.play_button.setVisible(not self.grid.action_scope or self.clip is not None)
        self.edit_row.setVisible(valid)
        self.info.setVisible(valid and not self._tiny and not self._short and not self._compact)
        self.sample.setVisible(valid and full and not sprites)
        self.timeline.setVisible(valid and full and self.clip is not None)
        self.usage_row.setVisible(valid and not self._tiny and (full or not self._short))
        self.mark_row.setVisible(valid and full and self._visible_marks)
        self.rate.setVisible(bool(self.clip) and not self._tiny)
        self.join.setVisible(sprites and not self._compact and
                             (self.grid.sheet_view or self.join_start is not None
                              or self.current_frame in self.context.pairs))
        self.missing_row.setVisible(not valid and bool(self.sheet))

    def set_read_only(self, value=True):
        """Use the same workspace to inspect candidates without committing changes."""
        self._external = value
        self._visible_marks = not value
        self.grid.allow_review = not value
        self.organize.setVisible(self.kind == "sprite" and not value)
        self.grid.reflow()
        self.paint_button.setHidden(value)
        self._visibility()

    def set_sheet(self, sheet, context=None, index=0):
        self.stop_playback()
        if sheet and sheet.kind != self.kind:
            raise ValueError("Expected a " + self.kind + " sheet.")
        same_pixels = (self.sheet and sheet and self.sheet.png == sheet.png and
                       self.context.owner == (context.owner if context else "default"))
        self.sheet = sheet
        self.context = context or (build_artwork_context(sheet) if sheet else ArtworkContext())
        self.current_frame = max(0, int(index))
        previous = self.action.id if same_pixels and self.action else None
        self.action = None
        self._history.clear()
        self.jump_back.hide()
        self.pixmap = QPixmap()
        if sheet:
            self.pixmap.loadFromData(sheet.png, "PNG")
        if not same_pixels:
            self.sequence.clear()
            self.animations.setText("Animations…")
            self.animations.setToolTip("")
            self._gallery_pos = None
            self._pinned_text = None
        self.reference = self.reference_index = None
        self.reference_pixmap = QPixmap()
        self.marks = {}
        self._filter = self._restore = None
        self._filter_name = ""
        self.grid.marks = {}
        self.grid.setup(sheet, self.context, self.pixmap, self.current_frame)
        if sheet and self.current_frame >= sheet.frame_count:
            self.grid.verticalScrollBar().setValue(0)
            self.grid.horizontalScrollBar().setValue(0)
        self._fill_jumps()
        self._choose_clip(previous)
        self._sync()
        self.grid.select(self.current_frame)
        self.setEnabled(bool(sheet))

    def set_reference(self, sheet):
        self.stop_playback()
        if sheet and sheet.kind != self.kind:
            raise ValueError("Compare artwork of the same kind.")
        self.reference, self.reference_index = sheet, None
        self.reference_pixmap = QPixmap()
        if sheet:
            self.reference_pixmap.loadFromData(sheet.png, "PNG")
        self._sync()

    def set_marks(self, marks):
        self.marks = dict(marks)
        self.grid.marks = self.marks
        self.grid.viewport().update()
        self._mark_display()
        self._counts()

    def _mark_display(self):
        members = (self.current_frame,) if self.grid.sheet_view else self.current_pose
        states = {self.marks.get(i) for i in members}
        status = "flag" if "flag" in states else "good" if states == {"good"} else None
        self.good.setChecked(status == "good")
        self.good.setText("✓ Reviewed" if status == "good" else "Looks good")
        self.flag.setChecked(status == "flag")
        self.flag.setText("! Flagged" if status == "flag" else "Flag")
        self.unresolved.setEnabled(any(self.marks.get(i) != "good" for i in range(self.frame_count)))

    def _mark(self, value):
        self.stop_playback()
        self.mark_requested.emit(value)
        self._mark_display()

    def next_unresolved(self):
        for offset in range(1, self.frame_count + 1):
            i = (self.current_frame + offset) % self.frame_count
            if self.marks.get(i) != "good":
                self.select_frame(i)
                break

    def _fill_jumps(self):
        self.jump.clear()
        seen = set()
        for action in self.context.actions:
            if not action.cells:
                continue
            index = action.cells[0]
            self.jump.addItem(f"{self.context.action_titles[action.id]}  ·  #{index}", [index, action.id])
        if self.kind == "portrait":
            for i, group in sorted(self.context.groups.items()):
                if group and group not in seen:
                    self.jump.addItem(group + "  ·  " + self.frame_id(i), i)
                    seen.add(group)
        for i in range(self.frame_count):
            self.jump.addItem(self.frame_id(i) + "  " + self.context.labels.get(i, ""), i)
        if self.kind == "sprite":
            added = set()
            for action in self.context.actions:
                if not action.cells:
                    continue
                for use in action.uses:
                    pair = (action.id, use.label)
                    if pair not in added:
                        self.jump.addItem(use.label + "  ·  " + self.context.action_titles[action.id],
                                          [action.cells[0], action.id])
                        added.add(pair)
            for i, uses in self.context.uses.items():
                for use in uses:
                    if use.label not in added:
                        self.jump.addItem(f"{use.label}  ·  #{i}", i)
                        added.add(use.label)
        self.jump.setCurrentIndex(-1)
        self.jump.clearEditText()

    def _type_jump(self, text):
        self.jump.setFocus()
        self.jump.setEditText(text)

    def _jump_item(self, n):
        index = self.jump.itemData(n)
        if index is not None:
            self._remember()
            if isinstance(index, list):
                self.select_frame(*index)
            else:
                self.select_frame(index)
            self.jump.clearEditText()
            self.grid.setFocus()

    def _jump_text(self):
        text = self.jump.currentText().casefold().strip()
        if not text:
            return
        query = text.removeprefix("#").removeprefix("$")
        row = query.startswith("row ")
        if row:
            query = query[4:].strip()
        if query.isascii() and query.isdecimal() and len(query) < 8:
            i = (int(query) - 1) * self.sheet.columns if row else int(query)
            if 0 <= i < self.frame_count:
                self._remember()
                self.select_frame(i)
                self.jump.clearEditText()
                self.grid.setFocus()
                return
        elif not row:
            exact = self.jump.findText(self.jump.currentText())
            if exact >= 0:
                self._jump_item(exact)
                return
            for j in range(self.jump.count()):
                if query in self.jump.itemText(j).casefold():
                    self._jump_item(j)
                    return
        QToolTip.showText(self.jump.mapToGlobal(self.jump.rect().bottomLeft()),
                          f"Enter a number from 0 to {self.frame_count - 1}, row or name.", self.jump)
        self.jump.lineEdit().selectAll()

    def _remember(self):
        if self.current_frame >= self.frame_count:
            return
        self._history.append((self.current_frame, self.grid.action_id, self.step, self._filter, self._filter_name,
                              self.grid.sheet_view, self.grid.verticalScrollBar().value()))
        self._history = self._history[-20:]
        self.jump_back.show()

    def _back_to_result(self):
        if not self._history:
            return
        index, action, step, indices, label, sheet, y = self._history.pop()
        self.set_filter(indices, label)
        self.set_sheet_view(sheet)
        self.select_frame(index, action)
        if self.clip and step < len(self.clip.frames) and self.clip.frames[step] == index:
            self.seek(step)
        self.grid.verticalScrollBar().setValue(y)
        self.jump_back.setVisible(bool(self._history))

    def _organize(self):
        self.stop_playback()
        self.organize_requested.emit()

    def _counts(self):
        total = len(self.grid.rects)
        good = sum(self.marks.get(i) == "good" for i in self.grid.rects)
        label_text = (f"{self.grid.zoom:g}×  ·  {self.sheet.columns} columns" if self.grid.sheet_view and self.sheet
                      else f"{self._filter_name} · {total}" if self._filter is not None
                      else f"{total} slot" + ("s" if total != 1 else "") + (f"  ·  {good} reviewed" if good else ""))
        self.results.setText(label_text)
        self.results.setToolTip(label_text)
        if self.kind == "sprite":
            picked = len(self.grid.picked)
            self.organize.setText(f"Organize {picked}…" if picked else "Organize…")
        self.show_all.setVisible(not self.grid.action_scope and not self.grid.sheet_view
                                 and (self._filter is not None or self._restore is not None))
        self.show_all.setText("Show all" if self._filter is not None else "Restore filter")

    def set_filter(self, indices, label="Selected"):
        self.stop_playback()
        if self.grid.sheet_view and indices is not None:
            self.set_sheet_view(False)
        self._filter = None if indices is None else {i for i in indices if 0 <= i < self.frame_count}
        self._filter_name = label
        self._restore = None
        self.grid.filter_indices = self._filter
        self.grid.reflow()
        if self._filter and self.current_frame not in self._filter:
            self.select_frame(min(self._filter))
        else:
            self.grid.reveal(self.current_frame)
        self._counts()

        self.filter_changed.emit(self.active_filter)

    @property
    def active_filter(self):
        return self._filter_name if self._filter is not None else ""

    def _show_all(self):
        if self._restore is not None and self._filter is None:
            self.set_filter(*self._restore)
        else:
            self.set_filter(None)

    def _reveal_hidden(self, i):
        if self._filter is not None and i not in self._filter and not self.grid.sheet_view:
            old = self._filter, self._filter_name
            self.set_filter(None)
            self._restore = old
            self._counts()

    def set_sheet_view(self, enabled):
        self.stop_playback()
        if self.grid.sheet_view == enabled:
            self.gallery_button.setChecked(not enabled)
            self.sheet_button.setChecked(enabled)
            return
        if enabled:
            self._gallery_pos = self.current_frame, self.grid.action_id, self.grid.verticalScrollBar().value()
        self.grid.sheet_view = enabled
        self.gallery_button.setChecked(not enabled)
        self.sheet_button.setChecked(enabled)
        self.filters.setText("Grid" if enabled else "Filter")
        self.grid.setAccessibleName("Source sheet" if enabled else "Artwork gallery")
        self.grid.reflow()
        # Non-matching poses within a matching action are still visible.
        if (self.grid.action_id, self.current_frame) not in self.grid.occurrences:
            self._reveal_hidden(self.current_frame)
        # A shared slot can also occur in a folded group. Resolve that
        # occurrence before testing visibility against the raw slot bounds.
        self.grid.select(self.current_frame, scroll=False)
        if not enabled and self._gallery_pos and (self.current_frame, self.grid.action_id) == self._gallery_pos[:2]:
            self.grid.verticalScrollBar().setValue(self._gallery_pos[2])
        if not self.grid.viewport().rect().contains(self.grid.frame_rect(self.current_frame)):
            self.grid.reveal(self.current_frame, center=True)
        self._sync()

    def zoom_by(self, delta):
        if self.grid.sheet_view:
            self.grid.sheet_zoom = max(1, min(16, int(self.grid.zoom) + delta))
        else:
            self.grid.auto_gallery_zoom = False
            self.grid.gallery_zoom = max(2 if self.kind == "sprite" else 1,
                                         min(5, self.grid.gallery_zoom + delta))
        self.grid.reflow()
        self.grid.reveal(self.current_frame, center=True)
        self._counts()

    def _sync(self, *, announce=True):
        i = self.current_frame
        valid = i < self.frame_count
        self._visibility()
        self._counts()
        self._mark_display()
        self.stage.update()
        self.timeline.clip, self.timeline.position = self.clip, self.step
        self.timeline.update()
        if not valid:
            self.heading.setText(f"{self.frame_id()} not on this sheet" if self.sheet else "Choose artwork")
            self.heading.setToolTip("")
            self.source.setText("")
            self.info.setText("")
            return
        name = self.context.labels.get(i, "Pose" if self.kind == "sprite" else "Expression")
        if (self.action and not self.grid.sheet_view and
                (len(self.context.by_cell.get(i, ())) > 1 or name == "Pose" or self.join_start is not None)):
            name = self.context.action_titles[self.action.id]
        identifier = (f"#{self.join_start} + #{self.join_start+1}"
                      if self.join_start is not None and not self.grid.sheet_view else self.frame_id())
        title = "All four walks" if self.all_walks else f"{name}  ·  {identifier}"
        self.heading.setToolTip(title)
        available = (self.inspector.width() - self.expand_button.sizeHint().width() - 32
                     - (self.stage.width() if self._compact else 0))
        self.heading.setText(self.heading.fontMetrics().elidedText(
            title, Qt.TextElideMode.ElideMiddle, max(76, available)))
        if announce:
            self.stage.setAccessibleDescription(self.grid.describe(i))
        x, y, w, h = self.sheet.frame_rect(i)
        row, col = divmod(i, self.sheet.columns)
        src = f"{self.sheet.label}  ·  {w} × {h} px"
        position = f"Row {row+1} · Column {col+1} · x{x} y{y} · {w} × {h}"
        if self.reference:
            src = self.sheet.label + "  /  " + self.reference.label
        self.source.setToolTip(src + "\n" + position)
        self.source.setText(self.source.fontMetrics().elidedText(
            position if self.grid.sheet_view else src, Qt.TextElideMode.ElideRight,
            max(120, self.inspector.width() - 25)))
        linked = self._links()
        actions = self.context.by_cell.get(i, ())
        scoped = bool(self.grid.action_scope)
        multi = bool(self.action and len(self.action.poses) > 1 and (scoped or not self.grid.sheet_view))
        self.prev.setEnabled(bool(self.clip) or multi or (not scoped and i > 0))
        self.next.setEnabled(bool(self.clip) or multi or (not scoped and i + 1 < self.frame_count))
        step_kind = "animation step" if self.clip else "pose" if multi else "slot"
        self.prev.setToolTip("Previous " + step_kind)
        self.next.setToolTip("Next " + step_kind)
        self.join.setEnabled(self.join_start is not None or (col + 1 < self.sheet.columns and i + 1 < self.frame_count))
        self.join.setChecked(self.join_start is not None)
        self.join.setText("Separate" if self.join_start is not None else "Join right")
        self.uses.setEnabled(bool(linked or len(actions)>1 or (self.action and self.action.issues)))
        if self.action and self.action.issues:
            link_title = "Check · " + self.action.issues[0]
        elif len(actions) > 1 and not self.grid.action_scope:
            link_title = f"Shared by {len(actions)} actions…"
        elif linked:
            link_title = "Used by " + linked[0].label + ("…" if len(linked) > 1 else "")
        elif self.action and self.action.source in ("Artist preview", "My preview"):
            link_title = "Preview only · no game link"
        elif self.action and self.action.source == "Game reference":
            link_title = "Game reference · usage unknown"
        else:
            link_title = "No linked scene or dialogue"
        available = (self.inspector.width() - 43 - (self.stage.width() if self._compact else 0)
                     - (self.join.sizeHint().width() + 5 if not self.join.isHidden() else 0))
        self.uses.setText(self.uses.fontMetrics().elidedText(
            link_title, Qt.TextElideMode.ElideRight, max(90, available)).replace("&", "&&"))
        self.uses.setToolTip("\n".join([*(a.name for a in actions), *(u.label for u in linked[:12]),
                                       *(self.action.issues if self.action else ())]))
        if self.kind == "portrait":
            command = EMOTIONS[i].command if i < len(EMOTIONS) else self.frame_id()
            emotion = EMOTIONS[i].label if i < len(EMOTIONS) else "Custom"
            dialogue = self._pinned_text or next((u.text for u in linked if u.text), "")
            detail = f"{emotion} · {command}  /  " + ("Pinned line" if self._pinned_text else
                                                   "Dialogue" if dialogue else "Sample line")
            play = "Unpin line" if self._pinned_text else "Pin line"
            text = dialogue or "Oh, hello! How’s your day going?"
            self.sample.setText(_short(text, 66))
            self.sample.setToolTip(text)
        elif self.clip:
            title = self.clip.name
            if self.action and self.clip is self.action.preview:
                title = self.context.action_titles[self.action.id]
            play = "Pause" if self.timer.isActive() else "▶ " + ("All walks" if self.all_walks else title)
            phase = self.current_phase
            mode = (phase.phase if phase and len(self.action.phases) > 1 else self.clip.source)
            if self.action and self.action.estimated:
                mode = "Estimated" + (" · " + phase.phase if phase and phase.phase else "")
            detail = (f"{mode} · {self.step + 1}/{len(self.clip.frames)}"
                      f" · {self.clip.durations[self.step]} ms · {sum(self.clip.durations)/1000:g} s")
        else:
            play = "+ Add to preview"
            detail = ("Transparent slot" if i in self.sheet.blank_frames
                      else self.action.name if self.action else self.context.groups.get(i, "Individual pose"))
        if self.join_start is not None:
            detail = f"{self.frame_id(self.join_start)} + {self.frame_id(self.join_start + 1)}  ·  {2*w} × {h} px"
            if self.clip and self.clip.span == 2:
                detail += f"  ·  {self.clip.durations[self.step]} ms"
        if self.action and self.action.flags:
            detail = " · ".join((*self.action.flags, detail))
        if self.action and self.action.offset != (0, 0):
            detail += " · Offset %d, %d" % self.action.offset
        self.info.setText(self.info.fontMetrics().elidedText(
            detail, Qt.TextElideMode.ElideRight, max(120, self.inspector.width() - 26)))
        self.info.setToolTip(detail)
        self.play_button.setText(play.replace("&", "&&"))
        self.play_button.setToolTip(play)
        self.play_button.setAccessibleName(play)
        self.compare_button.setText("End compare" if self.reference else "Compare…")
        self.compare_button.setToolTip("End comparison" if self.reference else "Compare outfits or files")

    def _links(self):
        uses = list(self.action.uses if self.action else ())
        for index in self.current_pose:
            # Definitions aren't proof that a specific scene plays this clip.
            uses.extend(u for u in self.context.uses.get(index, ())
                        if not u.label.startswith("Animation · "))
        return tuple(dict.fromkeys(uses))

    @property
    def current_pose(self):
        if self.join_start is not None:
            return (self.join_start, self.join_start+1)
        return (self.current_frame,)

    @property
    def current_phase(self):
        if not self.action or not self.clip or self.all_walks or self.clip.source == "Temporary":
            return None
        return self.action.phase_at(self.step) if self.clip is self.action.preview else self.clip

    def _choose_clip(self, action_id=None):
        i = self.current_frame
        choices = self.context.by_cell.get(i, ())
        preferred = self.context.by_id.get(action_id or self.grid.action_scope)
        self.action = preferred if preferred in choices else (choices[0] if choices else None)
        self.grid.action_id = self.action.id if self.action else ""
        self._continuous = False
        self.join_start = None
        self.clip = self.action.preview if self.action else None
        self.step = 0
        if self.action:
            pose = next(p for p in self.action.poses if i in p)
            if len(pose) == 2:
                self.join_start = pose[0]
            if self.clip and pose[0] in self.clip.frames:
                self.step = self.clip.frames.index(pose[0])
            else:
                self.clip = None

    def select_frame(self, index, action_id=None):
        if not 0 <= index < self.frame_count:
            return
        scope = self.context.by_id.get(self.grid.action_scope)
        if scope:
            if index not in scope.cells:
                self.grid.action_id = scope.id
                return
            action_id = scope.id
        self.stop_playback()
        self._reveal_hidden(index)
        self.current_frame = index
        self._choose_clip(action_id)
        visible = self.grid.viewport().rect().contains(self.grid.frame_rect(index))
        self.grid.select(index, scroll=False)
        if not visible:
            self.grid.reveal(index, center=True)
        self._sync()
        self.frame_changed.emit(index)

    def toggle_join(self):
        self.stop_playback()
        i = self.current_frame
        if self.join_start is not None:
            self.join_start = None
        elif self.action and any(i in p and len(p)==2 for p in self.action.poses):
            self.join_start = next(p[0] for p in self.action.poses if i in p)
        elif i + 1 < self.frame_count and (i + 1) % self.sheet.columns:
            self.join_start = i
        self._sync()

    def _move(self, delta):
        if self.clip:
            self.seek((self.step + delta) % len(self.clip.frames))
        elif self.action and len(self.action.poses)>1 and (self.grid.action_scope or not self.grid.sheet_view):
            pos = next(j for j, p in enumerate(self.action.poses) if self.current_frame in p)
            self.select_frame(self.action.poses[(pos+delta) % len(self.action.poses)][0], self.action.id)
        else:
            self.select_frame(self.current_frame + delta)

    def seek(self, step):
        if self.clip and 0 <= step < len(self.clip.frames):
            self.stop_playback()
            self._show_step(step, playing=False)

    def play_group(self, first, *, phase=None, continuous=False):
        if first == -1:
            if self.frame_count >= 16:
                self.play_clip(ArtworkClip("All walks", (0, 1, 2, 3), (150,) * 4, "Walk"), all_walks=True)
            return
        action = self.context.by_id.get(first)
        if not action or not action.playable:
            return
        self.stop_playback()
        self.action = action
        self.grid.action_id = action.id
        self._continuous = continuous
        self.play_clip(phase or action.preview)

    def play_clip(self, clip, *, start=0, all_walks=False, playing=True):
        if (not clip.frames or len(clip.durations) != len(clip.frames)
                or not 0 <= start < len(clip.frames)
                or not all(0 <= i < self.frame_count and i % self.sheet.columns + clip.span <= self.sheet.columns
                           for i in clip.frames)):
            return
        self.stop_playback()
        if self._filter is not None and not (self.action and self._filter.intersection(self.action.cells)
                                             and clip.source != "Temporary" and not all_walks):
            for frame in clip.frames:
                if frame not in self._filter:
                    self._reveal_hidden(frame)
                    break
        self.all_walks = all_walks
        if all_walks:
            self.action = None
            self.grid.action_id = ""
            self._continuous = False
        self.clip = clip
        self._show_step(start, playing=playing)

    def _show_step(self, step, *, playing):
        self.step = step
        self.current_frame = self.clip.frames[step]
        phase = self.current_phase or self.clip
        self.join_start = self.current_frame if phase.span == 2 else None
        if self.clip.source == "Temporary":
            self.action = next(iter(self.context.by_cell.get(self.current_frame, ())), None)
            self.grid.action_id = self.action.id if self.action else ""
        self.grid.select(self.current_frame, announce=not playing)
        if playing:
            self.timer.start(max(1, round(self.clip.durations[step] / self.speed)))
        self._sync(announce=not playing)
        self.frame_changed.emit(self.current_frame)

    def advance_frame(self):
        if not self.clip:
            return
        step = self.step + 1
        if self._continuous and self.action and self.clip is self.action.preview:
            start = 0
            for phase in self.action.phases:
                if phase.phase == "Loop" and step == start+len(phase.frames):
                    step = start
                    break
                start += len(phase.frames)
        if step == len(self.clip.frames):
            if self.clip.mode in ("once", "hold_last"):
                self.stop_playback()
                self._sync()
                return
            step = 0
        self._show_step(step, playing=True)

    def toggle_play(self):
        if self.kind == "portrait":
            if self._pinned_text:
                self._pinned_text = None
            else:
                self._pinned_text = next((u.text for u in self.context.uses.get(self.current_frame, ())
                                          if u.text), self.sample.text())
            self._sync()
        elif self.timer.isActive():
            self.stop_playback()
        elif self.clip:
            start = 0 if self.clip.mode == "once" and self.step == len(self.clip.frames)-1 else self.step
            self.play_clip(self.clip, start=start)
        else:
            self.add_to_preview()

    def stop_playback(self):
        active = self.timer.isActive() or self.all_walks
        self.timer.stop()
        if self.all_walks:
            self.all_walks = False
            self._choose_clip()
        if active:
            self._sync()

    def hideEvent(self, event):
        self.stop_playback()
        super().hideEvent(event)

    def _speed(self):
        self.speed = {1: 2, 2: .5, .5: 1}[self.speed]
        self.rate.setText(f"{self.speed:g}×")
        if self.timer.isActive():
            self.timer.start(max(1, round(self.clip.durations[self.step] / self.speed)))

    def _paint(self):
        self.stop_playback()
        self.paint_requested.emit()

    def _compare(self):
        self.stop_playback()
        if self.reference:
            self.set_reference(None)
        else:
            self.compare_requested.emit()

    def expand(self):
        if self.current_frame >= self.frame_count:
            return
        self.stop_playback()
        dialog = ExpandedStage(self)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def add_to_preview(self):
        self.stop_playback()
        if self.current_frame < self.frame_count:
            self._set_sequence(self.sequence + [(self.current_frame, 150)])

    def _set_sequence(self, steps):
        self.sequence = steps
        self.animations.setText(f"Preview · {len(steps)}" if steps else "Animations…")
        self.animations.setToolTip("Edit or play your temporary preview. The project is unchanged." if steps else "")
        if self.clip and self.clip.source == "Temporary":
            self._choose_clip()
            self._sync()

    def _edit_preview(self):
        self.stop_playback()
        editor = PreviewSequenceEditor(self)
        try:
            if editor.exec() == QDialog.DialogCode.Accepted:
                self._set_sequence(editor.sequence)
                self.play_clip(self._custom_clip(), playing=False)
        finally:
            editor.deleteLater()

    def _custom_clip(self):
        return ArtworkClip("Your preview", tuple(i for i, _ in self.sequence),
                           tuple(ms for _, ms in self.sequence), "Temporary")

    def _animations_menu(self):
        menu = QMenu(self)
        if self._continuous and self.timer.isActive():
            _action(menu, "Finish after this loop", self._finish)
            menu.addSeparator()
        if not self._external:
            _action(menu, "Make or edit a saved preview…", self._organize)
        if self.action and len(self.action.phases) > 1:
            self._phase_menu(menu, self.action)
        if self.frame_count >= 16:
            _action(menu, "Play all walks", lambda: self.play_group(-1))
        previous = None
        for a in self.context.actions:
            if not a.playable or (self.grid.action_scope and a.id != self.grid.action_scope):
                continue
            if a.section != previous:
                menu.addSection(a.section)
                previous = a.section
            duration = sum(a.preview.durations)/1000
            title = f"{self.context.action_titles[a.id]}   ·   {'≈' if a.estimated else ''}{duration:g} s"
            _action(menu, title, partial(self.play_group, a.id))
        menu.addSeparator()
        _action(menu, f"Add {self.frame_id()} to preview", self.add_to_preview).setEnabled(self.current_frame < self.frame_count)
        _action(menu, "Edit sequence and timing…", self._edit_preview)
        if self.sequence:
            _action(menu, f"Play preview ({len(self.sequence)} steps)", partial(self.play_clip, self._custom_clip()))
            _action(menu, "Clear preview", partial(self._set_sequence, []))
        self._open(menu, self.animations)

    def _finish(self):
        self._continuous = False

    def _phase_menu(self, menu, action):
        menu.addSection(action.name)
        _action(menu, "Play one full pass", partial(self.play_group, action.id))
        if any(c.phase == "Loop" for c in action.phases):
            _action(menu, "Repeat middle until Finish", partial(self.play_group, action.id, continuous=True))
        for c in action.phases:
            _action(menu, f"Play {c.phase or c.name} · {len(c.frames)} steps",
                    partial(self.play_group, action.id, phase=c))
        menu.addSeparator()

    def _filters_menu(self):
        menu = QMenu(self)
        if self.grid.sheet_view:
            _action(menu, "Fit width", self._fit_width)
            _action(menu, "Grid lines", lambda: self._grid_option("grid_lines"), self.grid.grid_lines)
            _action(menu, "Slot numbers", lambda: self._grid_option("indices"), self.grid.indices)
        else:
            def choice(title, ids):
                _action(menu, title, partial(self.set_filter, ids, title))
            choice("All", None)
            if self.kind == "sprite":
                choice("Walks", range(16))
                choice("Beyond walks", range(16, self.frame_count))
                choice("Unassigned", {i for a in self.context.actions if a.name == "Unassigned" for i in a.cells})
                choice("Shared poses", {i for i, actions in self.context.by_cell.items() if len(actions)>1})
                choice("Needs attention", {i for a in self.context.actions if a.issues for i in a.cells})
                _action(menu, "Show slot numbers", lambda: self._grid_option("gallery_indices"),
                        self.grid.gallery_indices)
                if not self._external:
                    _action(menu, "Select multiple poses", lambda: self._grid_option("pick_mode"), self.grid.pick_mode)
                    if self.grid.picked:
                        _action(menu, "Clear selection", self.grid.clear_picks)
            choice("Flagged", {i for i, value in self.marks.items() if value == "flag"})
            choice("Unreviewed", {i for i in range(self.frame_count) if i not in self.marks})
            choice("Transparent", self.sheet.blank_frames)
        if self.less.isHidden():
            _action(menu, "Larger artwork", lambda: self.zoom_by(1))
            _action(menu, "Smaller artwork", lambda: self.zoom_by(-1))
        self._open(menu, self.filters)

    def _grid_option(self, option):
        setattr(self.grid, option, not getattr(self.grid, option))
        if option == "gallery_indices":
            self.grid.reflow()
            self.grid.reveal(self.current_frame)
        self.grid.viewport().update()

    def _fit_width(self):
        self.grid.sheet_zoom = None
        self.grid.reflow()
        self.grid.reveal(self.current_frame, center=True)
        self._counts()

    def _uses_menu(self):
        self.stop_playback()
        menu = QMenu(self)
        link = self._links()
        self._action_links(menu)
        source = None
        for usage in link:
            if usage.source != source:
                menu.addSection(usage.source)
                source = usage.source
            title = usage.label + ("  –  " + _short(usage.text, 56) if usage.text else "")
            _action(menu, title, partial(self.use_requested.emit, usage)).setEnabled(bool(usage.target))
        self._open(menu, self.uses)

    def _action_links(self, menu):
        if not self.action:
            return
        for issue in self.action.issues:
            menu.addSection(issue)
        actions = self.context.by_cell.get(self.current_frame, ())
        if len(actions) > 1 and not self.grid.action_scope:
            menu.addSection("View this drawing in")
            for a in actions:
                title = self.context.action_titles[a.id]
                if a.source and not title.endswith(" · " + a.source):
                    title += " · " + a.source
                _action(menu, title, partial(self.select_frame, self.current_frame, a.id),
                        a is self.action)

    def _show_source(self, i):
        self.set_sheet_view(True)
        if i != self.current_frame:
            step = self.step
            pose = self.current_pose
            self.select_frame(i, self.grid.action_id)
            if i in pose and self.clip and step < len(self.clip.frames) and self.clip.frames[step] == pose[0]:
                self.step = step
                self._sync()

    def _pose_actions(self, menu):
        if self.grid.sheet_view:
            _action(menu, "Back to action", partial(self.set_sheet_view, False))
        else:
            for i in self.current_pose:
                _action(menu, f"Show #{i} in Sheet", partial(self._show_source, i))
        if self.action and not self._external:
            _action(menu, "Review " + self.action.name + "…", partial(self.review_requested.emit, self.action.id))
            _action(menu, "Organize poses…", self._organize)
        if self.action and len(self.action.phases)>1:
            self._phase_menu(menu, self.action)

    def _view_menu(self):
        self.stop_playback()
        menu = QMenu(self)
        if not self._external:
            _action(menu, "Name this pose…" if self.kind == "sprite" else "Name this expression…",
                    self.rename_requested.emit)
            if self.mark_row.isHidden():
                self._review_actions(menu)
        if self.usage_row.isHidden() and self.uses.isEnabled():
            _action(menu, "Used by…", self._uses_menu)
        if self.kind == "sprite":
            self._pose_actions(menu)
        _action(menu, "Expand preview…", self.expand)
        if self.join.isHidden() and self.kind == "sprite":
            _action(menu, self.join.text(), self.toggle_join).setEnabled(self.join.isEnabled())
        zoom = menu.addMenu("Preview zoom")
        _action(zoom, "Fit", partial(self._set_view, "preview_zoom", None), self.preview_zoom is None)
        for factor in (1, 2, 3, 4, 6, 8):
            _action(zoom, f"{factor}×", partial(self._set_view, "preview_zoom", factor), factor == self.preview_zoom)
        bg = menu.addMenu("Background")
        for key, text in (("checker", "Checkerboard"), ("light", "Light"), ("dark", "Dark")):
            _action(bg, text, partial(self._set_view, "background", key), self.background == key)
        _action(menu, "Pixel grid", partial(self._set_view, "pixel_grid", not self.pixel_grid), self.pixel_grid)
        _action(menu, "Floor guide", partial(self._set_view, "baseline", not self.baseline), self.baseline)
        if self.reference:
            menu.addSeparator()
            _action(menu, "Choose reference slot…", self._choose_reference_index)
            _action(menu, "Match by position", partial(self._set_view, "reference_index", None),
                    self.reference_index is None)
            if not self._external:
                _action(menu, "Change comparison…", self.compare_requested.emit)
        self._open(menu, self.view_button)

    def _review_actions(self, menu):
        _action(menu, "Looks good", partial(self._mark, "good"), self.good.isChecked())
        _action(menu, "Flag for later", partial(self._mark, "flag"), self.flag.isChecked())
        _action(menu, "Next unresolved", self.next_unresolved)

    def _set_view(self, option, value):
        setattr(self, option, value)
        self.stage.update()

    def _choose_reference_index(self):
        end = self.reference.frame_count - 1
        i, ok = QInputDialog.getInt(self, "Reference slot", self.reference.label,
                                    min(self.current_frame, end), 0, end)
        if ok:
            self.reference_index = i
            self.stage.update()

    def _context_menu(self, point):
        self.stop_playback()
        menu = QMenu(self)
        _action(menu, "Expand preview…", self.expand)
        if not self._external:
            _action(menu, self.paint_button.text(), self._paint)
            _action(menu, "Edit label…", self.rename_requested.emit)
        if not self._external:
            _action(menu, self.compare_button.text(), self._compare)
        if self.kind == "sprite":
            self._pose_actions(menu)
            self._action_links(menu)
            _action(menu, self.join.text(), self.toggle_join).setEnabled(self.join.isEnabled())
            _action(menu, "Add to preview", self.add_to_preview)
        if not self._external:
            menu.addSeparator()
            self._review_actions(menu)
        menu.exec(point)
        menu.deleteLater()

    @staticmethod
    def _open(menu, control):
        menu.exec(control.mapToGlobal(control.rect().bottomLeft()))
        menu.deleteLater()
