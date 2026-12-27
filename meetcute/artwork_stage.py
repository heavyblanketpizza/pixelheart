"""Inspector, expanded source preview and clickable timing strip for the art studio."""
from __future__ import annotations

from PySide6.QtCore import QRect, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QListWidget, QScrollArea, QSizePolicy, QSpinBox, QVBoxLayout, QWidget,
)

from .artwork_browser import _checkerboard
from .artwork_grid import centered, draw_cell, ink
from .skin import ui_font
from .widgets import button, label


class FrameStage(QWidget):
    """All views draw directly from the decoded source at its original resolution."""

    expand = Signal()

    def __init__(self, studio, parent=None):
        super().__init__(parent)
        self.studio = studio
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(80, 68)
        self.setAccessibleName("Selected artwork")
        self.setToolTip("Open a larger preview")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.source_size = False
        self.expanded = False

    def sizeHint(self):
        return QSize(260, 220)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.expand.emit()

    def _placements(self, samples, width, height, span, phase):
        """Align feet at one origin, keeping each sheet's own aspect ratio.

        Stardew has 64 world pixels per 16 source pixels. Reserve the largest
        offset across phases in both directions so cycling cannot move the
        camera. Actual pixels mode is an unshifted view of source cells.
        """
        view = self.studio
        sizes = [(s.frame_width, s.frame_height) if self.source_size else s.display_size
                 for s, *_ in samples]
        w, h = max(d[0] for d in sizes) * span, max(d[1] for d in sizes)
        action = getattr(view, "action", None)
        if self.source_size or view.all_walks or getattr(phase, "source", "") == "Temporary":
            action = phase = None
        default = getattr(action, "offset", (0, 0))
        offset = getattr(phase, "offset", (0, 0))
        if offset == (0, 0):
            offset = default
        offsets = [offset, default] + [getattr(c, "offset", (0, 0)) for c in getattr(action, "phases", ())]
        padded_w = w + max(abs(x) for x, _ in offsets) / 2
        padded_h = h + max(abs(y) for _, y in offsets) / 2
        fit = max(0, min((width - 6) / padded_w, (height - 2) / padded_h))
        zoom = 1 if self.source_size else int(fit) or fit
        if not self.source_size and not self.expanded and view.preview_zoom:
            zoom = min(zoom, view.preview_zoom)
        placements = []
        for n, (sw, sh) in enumerate(sizes):
            box = QRect(2 + n * width, 3, width, height)
            floor = box.center().y() + round(h * zoom / 2)
            target = centered(box, max(1, round(sw * zoom * span)), max(1, round(sh * zoom)))
            if view.sheet.kind == "sprite":
                target.moveBottom(floor - 1)
            if n == 0:
                target.translate(round(offset[0] * zoom / 4), round(offset[1] * zoom / 4))
            placements.append((box, target, floor))
        return zoom, placements

    def paintEvent(self, event):
        view = self.studio
        painter = QPainter(self)
        rect = self.rect()
        if view.background == "checker":
            _checkerboard(painter, rect)
        else:
            painter.fillRect(rect, ink("stage_dark" if view.background == "dark" else "input"))
        painter.setPen(ink("rule"))
        painter.drawRect(rect.adjusted(0, 0, -1, -1))
        painter.setFont(ui_font(12))
        foreground = ink("paper" if view.background == "dark" else "text")
        painter.setPen(foreground)
        if not view.sheet or view.current_frame >= view.sheet.frame_count:
            missing = (f"{view.frame_id()} is outside this sheet.\n"
                       f"Last slot {view.frame_id(view.sheet.frame_count - 1)}." if view.sheet else "No sheet")
            painter.drawText(rect.adjusted(5, 4, -5, -4),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, missing)
            return
        start = view.join_start if view.join_start is not None else view.current_frame
        span = 2 if view.join_start is not None else 1
        w, h = view.sheet.display_size
        if view.all_walks:
            samples = [(view.sheet, view.pixmap, i * 4 + view.current_frame % 4, direction)
                       for i, direction in enumerate(("Down", "Right", "Up", "Left"))]
        else:
            samples = [(view.sheet, view.pixmap, start, view.sheet.label)]
            if view.reference:
                ref_index = start if view.reference_index is None else view.reference_index
                samples.append((view.reference, view.reference_pixmap, ref_index,
                                view.reference.label + " · " + view.frame_id(ref_index)))
        width = (rect.width() - 4) // len(samples)
        height = rect.height() - (25 if len(samples) > 1 else 8)
        phase = getattr(view, "current_phase", None) or getattr(view, "clip", None)
        zoom, placements = self._placements(samples, width, height, span, phase)
        flipped = bool(phase and phase.flip)
        for n, (sheet, pixmap, i, name) in enumerate(samples):
            box, target, floor = placements[n]
            painter.save()
            painter.setClipRect(box)
            iw = target.width()
            painter.setPen(foreground)
            if not draw_cell(painter, sheet, pixmap, i, target, span, flipped):
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, "No match")
            elif all(k in sheet.blank_frames for k in range(i, i + span)):
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, "Transparent")
            else:
                if view.pixel_grid and iw >= sheet.frame_width * span * 3:
                    line = ink("stage_dark")
                    line.setAlpha(65)
                    painter.setPen(line)
                    step = iw // (sheet.frame_width * span)
                    for x in range(target.x(), target.right() + 2, step):
                        painter.drawLine(x, target.y(), x, target.bottom())
                    for y in range(target.y(), target.bottom() + 2, step):
                        painter.drawLine(target.x(), y, target.right(), y)
                if view.baseline or view.all_walks:
                    painter.setPen(QPen(ink("accent_pin"), 1, Qt.PenStyle.DashLine))
                    painter.drawLine(box.x(), floor, box.right(), floor)
                    if target.center().x() != box.center().x():
                        painter.drawLine(box.center().x(), floor - 4, box.center().x(), floor + 4)
                if (len(samples) == 1 and target.x() > w * span + 11 and target.height() > h
                        and not self.source_size):
                    sample = QRect(8, box.bottom() - h, w * span, h)
                    draw_cell(painter, sheet, pixmap, i, sample, span, flipped)
                    painter.setPen(foreground)
                    painter.setFont(ui_font(10))
                    painter.drawText(sample.x(), sample.y() - 4, "1×")
            painter.restore()
            if len(samples) > 1:
                caption = QRect(box.x() + 1, rect.bottom() - 19, width - 2, 17)
                painter.fillRect(caption, ink("paper"))
                painter.setFont(ui_font(11, semibold=True))
                painter.setPen(ink("muted"))
                painter.drawText(caption, Qt.AlignmentFlag.AlignCenter,
                                 painter.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, width - 6))
        if len(samples) == 1 and not self.source_size and rect.width() > 132:
            tag = QRect(rect.right() - 39, 4, 35, 16)
            painter.fillRect(tag, ink("paper"))
            painter.setPen(ink("muted"))
            painter.setFont(ui_font(10, semibold=True))
            painter.drawText(tag, Qt.AlignmentFlag.AlignCenter, f"{zoom:.2g}×")


class ExpandedStage(QDialog):
    """A fully scrollable, unscaled view for high-resolution portrait masters."""

    def __init__(self, studio):
        super().__init__(studio)
        self.setWindowTitle(studio.heading.toolTip() or studio.heading.text())
        root = QVBoxLayout(self)
        self.scroll = QScrollArea()
        self.stage = FrameStage(studio)
        self.stage.expanded = True
        self.stage.unsetCursor()
        self.stage.setToolTip("")
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.stage)
        info = studio.sheet
        root.addWidget(label(f"{info.label}   ·   {info.frame_width} × {info.frame_height} px per cell",
                             "muted", True))
        root.addWidget(self.scroll, 1)
        controls = QHBoxLayout()
        self.original = button("Actual pixels", self.original_size)
        self.original.setCheckable(True)
        controls.addWidget(self.original)
        controls.addStretch()
        close = button("Done", self.accept, "primary")
        close.setDefault(True)
        controls.addWidget(close)
        root.addLayout(controls)
        available = self.screen().availableGeometry()
        self.resize(min(920, int(available.width() * .85)), min(780, int(available.height() * .85)))

    def original_size(self, checked):
        self.stage.source_size = checked
        view = self.stage.studio
        sheets = [view.sheet] + ([view.reference] if view.reference else [])
        span = 2 if view.join_start is not None else 1
        w = max(s.frame_width for s in sheets) * span * len(sheets)
        h = max(s.frame_height for s in sheets)
        self.stage.setMinimumSize(w + 24, h + 32) if checked else self.stage.setMinimumSize(80, 68)
        self.stage.update()


class TimingStrip(QWidget):
    """Show the current step, including repeated occurrences of the same index."""

    seek = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.clip = None
        self.position = 0
        self.setFixedHeight(33)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("Animation timeline")

    def step_rects(self):
        count = len(self.clip.frames)
        visible = max(1, min(count, self.width() // 31))
        first = max(0, min(self.position - visible // 2, count - visible))
        for col in range(visible):
            x = col * self.width() // visible
            end = (col + 1) * self.width() // visible
            yield first + col, QRect(x + 1, 1, end - x - 2, self.height() - 2)

    def paintEvent(self, event):
        if not self.clip:
            return
        painter = QPainter(self)
        for step, rect in self.step_rects():
            active = step == self.position
            painter.fillRect(rect, ink("primary" if active else "highlight"))
            painter.setPen(ink("paper" if active else "text"))
            painter.setFont(ui_font(11, semibold=True))
            painter.drawText(rect.adjusted(0, 0, 0, -12), Qt.AlignmentFlag.AlignCenter,
                             str(self.clip.frames[step]))
            painter.setFont(ui_font(10))
            painter.drawText(rect.adjusted(0, 15, 0, 0), Qt.AlignmentFlag.AlignCenter,
                             str(self.clip.durations[step]))

    def mousePressEvent(self, event):
        if self.clip and event.button() == Qt.MouseButton.LeftButton:
            for step, rect in self.step_rects():
                if rect.contains(event.position().toPoint()):
                    self.seek.emit(step)
                    break


class PreviewSequenceEditor(QDialog):
    """Edit a local list of timed steps without modifying sheet pixels or game clips."""

    def __init__(self, studio):
        super().__init__(studio)
        self.setWindowTitle("Preview sequence")
        self.resize(615, 434)
        self.studio = studio
        self.sequence = list(studio.sequence) or [(min(studio.current_frame, studio.frame_count - 1), 150)]
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.advance)
        self.finished.connect(lambda _: self.timer.stop())
        root = QVBoxLayout(self)
        root.addWidget(label("Preview sequence", "sectionTitle"))
        root.addWidget(label("Choose a frame and duration for each step. Only this preview will change.", "hint", True))
        body = QHBoxLayout()
        root.addLayout(body, 1)
        left, right = QVBoxLayout(), QVBoxLayout()
        body.addLayout(left, 3)
        body.addLayout(right, 2)
        self.steps = QListWidget()
        self.steps.setAccessibleName("Steps in playback order")
        self.steps.currentRowChanged.connect(self.show_step)
        self.steps.itemPressed.connect(self.pause)
        left.addWidget(self.steps)
        actions = QHBoxLayout()
        self.up = button("Move up", lambda: self.move_step(-1))
        self.down = button("Move down", lambda: self.move_step(1))
        self.remove = button("Remove", self.remove_step)
        for control in self.up, self.down, self.remove:
            actions.addWidget(control)
        left.addLayout(actions)
        self.preview = label("")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(96, 165)
        self.preview.setStyleSheet(f"background:{ink('highlight').name()}; border:1px solid {ink('rule').name()}")
        right.addWidget(self.preview, 1)
        self.frames = QComboBox()
        self.frames.setAccessibleName("Frame for this step")
        self.frames.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        for i in range(studio.frame_count):
            name = studio.context.labels.get(i, "Pose")
            self.frames.addItem(f"#{i}  ·  {name}")
        self.frames.currentIndexChanged.connect(self.edit_step)
        right.addWidget(self.frames)
        self.duration = QSpinBox()
        self.duration.setAccessibleName("Step duration in milliseconds")
        self.duration.setRange(1, 60000)
        self.duration.setSingleStep(10)
        self.duration.setSuffix(" ms")
        self.duration.setKeyboardTracking(False)
        self.duration.valueChanged.connect(self.edit_step)
        right.addWidget(self.duration)
        right.addWidget(button("+ Duplicate step", self.duplicate_step))
        footer = QHBoxLayout()
        self.play = button("Play", self.toggle)
        self.play.setMinimumWidth(72)
        self.total = label("", "hint")
        for control in self.play, self.total:
            footer.addWidget(control)
        footer.addStretch()
        footer.addWidget(button("Cancel", self.reject))
        footer.addWidget(button("Use preview", self.accept, "primary"))
        root.addLayout(footer)
        self.refresh(0)

    def refresh(self, row):
        self.pause()
        with QSignalBlocker(self.steps):
            self.steps.clear()
            for n, (i, ms) in enumerate(self.sequence):
                self.steps.addItem(f"{n + 1}.    {self.frames.itemText(i)}    ·    {ms} ms")
            self.steps.setCurrentRow(row)
        self.total.setText(f"{len(self.sequence)} steps  ·  {sum(t for _, t in self.sequence)/1000:g} s")
        self.show_step(row)

    def show_step(self, row):
        self.up.setEnabled(row > 0)
        self.down.setEnabled(row + 1 < len(self.sequence))
        self.remove.setEnabled(len(self.sequence) > 1)
        index, ms = self.sequence[row]
        with QSignalBlocker(self.frames), QSignalBlocker(self.duration):
            self.frames.setCurrentIndex(index)
            self.duration.setValue(ms)
        pixmap = self.studio.pixmap.copy(*self.studio.sheet.frame_rect(index))
        self.preview.setPixmap(pixmap.scaledToHeight(160, Qt.TransformationMode.FastTransformation))
        if self.timer.isActive():
            self.timer.start(ms)

    def edit_step(self):
        row = self.steps.currentRow()
        self.sequence[row] = (self.frames.currentIndex(), self.duration.value())
        self.refresh(row)

    def duplicate_step(self):
        row = self.steps.currentRow()
        self.sequence.insert(row + 1, self.sequence[row])
        self.refresh(row + 1)

    def remove_step(self):
        row = self.steps.currentRow()
        self.sequence.pop(row)
        self.refresh(min(row, len(self.sequence) - 1))

    def move_step(self, delta):
        row = self.steps.currentRow()
        self.sequence.insert(row + delta, self.sequence.pop(row))
        self.refresh(row + delta)

    def pause(self):
        self.timer.stop()
        self.play.setText("Play")

    def toggle(self):
        if self.timer.isActive():
            self.pause()
        else:
            self.timer.start(self.duration.value())
            self.play.setText("Pause")

    def advance(self):
        self.steps.setCurrentRow((self.steps.currentRow() + 1) % len(self.sequence))
