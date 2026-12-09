"""Painter side panels: tools, colors, layers and the live game-size preview."""
from __future__ import annotations

import re

from PySide6.QtCore import QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QColorDialog, QGridLayout, QHBoxLayout, QInputDialog, QLineEdit,
    QListWidget, QListWidgetItem, QSlider, QSpinBox, QToolButton, QVBoxLayout, QWidget, QToolTip,
)

from meetcute_core.pixel_document import PixelError
from .artwork_browser import DIRECTIONS, EXPRESSION_NAMES
from .pixel_canvas import checker_colors, qimage_from_image
from .skin import COLORS
from .widgets import button, label



ICONS = {
    "pencil": """
........##..
.......#..#.
......#..#..
.....#..#...
....#..#....
...#..#.....
..#..#......
.##.#.......
.###........
##..........
............
............""",
    "eraser": """
............
.....####...
....#...##..
...#...#.#..
..#...#..#..
.#...#..#...
.####..#....
.#..#.#.....
.#..##......
.####.......
............
............""",
    "line": """
............
..........#.
.........#..
........#...
.......#....
......#.....
.....#......
....#.......
...#........
..#.........
.#..........
............""",
    "rectangle": """
............
............
.##########.
.#........#.
.#........#.
.#........#.
.#........#.
.#........#.
.##########.
............
............
............""",
    "ellipse": """
............
....####....
..##....##..
.#........#.
.#........#.
#..........#
#..........#
.#........#.
.#........#.
..##....##..
....####....
............""",
    "fill": """
............
....#.......
...#.#......
..#...#.....
.#.....#....
#.......#...
.#.....#.#..
..#...#..#..
...#.#...#..
....#.......
............
............""",
    "picker": """
.........##.
........####
.......####.
......#.##..
.....#..#...
....#..#....
...#..#.....
..#..#......
.#..#.......
#.##........
##..........
............""",
    "select": """
............
.##.##.##.#.
.#........#.
............
.#........#.
.#........#.
............
.#........#.
.#.##.##.##.
............
............
............""",
}
TOOL_NAMES = {"pencil": ("Pencil", "B"), "eraser": ("Eraser", "E"), "line": ("Line", "L"),
              "rectangle": ("Rectangle", "U"), "ellipse": ("Ellipse", "O"), "fill": ("Fill", "G"),
              "picker": ("Pick color", "I"), "select": ("Select and move", "M")}

STARTER_PALETTE = (
    (252, 224, 200, 255), (240, 190, 150, 255), (214, 146, 101, 255), (143, 86, 59, 255),
    (232, 184, 90, 255), (181, 99, 56, 255), (110, 60, 40, 255), (54, 36, 31, 255),
    (253, 251, 247, 255), (212, 204, 192, 255), (92, 79, 68, 255), (38, 34, 29, 255),
    (168, 207, 92, 255), (100, 163, 74, 255), (58, 115, 66, 255), (35, 71, 51, 255),
    (217, 164, 104, 255), (166, 109, 66, 255), (107, 68, 43, 255), (200, 82, 61, 255),
    (212, 116, 136, 255), (90, 134, 173, 255), (138, 110, 163, 255), (230, 184, 76, 255),
)


def pixel_icon(name, color=None):
    rows = ICONS[name].strip().splitlines()
    image = QImage(len(rows[0]), len(rows), QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    ink = QColor(color or COLORS["text"])
    for y, row in enumerate(rows):
        for x, cell in enumerate(row):
            if cell == "#":
                image.setPixelColor(x, y, ink)
    icon = QIcon()
    for ratio in (1, 2):
        factor = 2 * ratio
        scaled = image.scaled(
            image.width() * factor,
            image.height() * factor,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
        pixmap = QPixmap.fromImage(scaled)
        pixmap.setDevicePixelRatio(float(ratio))
        icon.addPixmap(pixmap)
    return icon


def format_hex(color):
    red, green, blue, alpha = color
    text = f"#{red:02x}{green:02x}{blue:02x}"
    return text if alpha == 255 else text + f"{alpha:02x}"


def parse_hex(text):
    match = re.fullmatch(r"#?([0-9a-fA-F]{6})([0-9a-fA-F]{2})?", text.strip())
    if not match:
        return None
    value = match.group(1) + (match.group(2) or "ff")
    return tuple(int(value[index:index + 2], 16) for index in range(0, 8, 2))


def heading(text):
    return label(text, "painterHeading")


def _paint_swatch(painter, rect, color):
    light, dark = (QColor(value) for value in checker_colors("light"))
    painter.fillRect(rect, light)
    half = rect.width() // 2
    painter.fillRect(rect.left() + half, rect.top(), rect.width() - half, rect.height() // 2, dark)
    painter.fillRect(rect.left(), rect.top() + rect.height() // 2, half, rect.height() - rect.height() // 2, dark)
    painter.fillRect(rect, QColor(*color))


class ToolStrip(QWidget):
    selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.buttons = {}
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        for index, name in enumerate(TOOL_NAMES):
            caption, key = TOOL_NAMES[name]
            tool = QToolButton()
            tool.setObjectName("painterTool")
            tool.setCheckable(True)
            tool.setIcon(pixel_icon(name))
            tool.setIconSize(QSize(24, 24))
            tool.setToolTip(f"{caption} ({key})")
            tool.setAccessibleName(caption)
            tool.clicked.connect(lambda checked=False, n=name: self.selected.emit(n))
            self.group.addButton(tool)
            self.buttons[name] = tool
            grid.addWidget(tool, index // 2, index % 2)
        grid.setRowStretch(len(TOOL_NAMES) // 2, 1)
        self.buttons["pencil"].setChecked(True)

    def set_tool(self, name):
        self.buttons[name].setChecked(True)


class SwatchButton(QWidget):
    clicked = Signal()

    def __init__(self, size, name, parent=None):
        super().__init__(parent)
        self.color = (0, 0, 0, 0)
        self.setFixedSize(size, size)
        self.setAccessibleName(name)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_color(self, color):
        self.color = tuple(color)
        self.setToolTip(f"{self.accessibleName()}: {format_hex(self.color)}")
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        _paint_swatch(painter, self.rect().adjusted(1, 1, -1, -1), self.color)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self.hasFocus():
            painter.setPen(QPen(QColor(COLORS["gold"]), 2))
            painter.drawRect(QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0))
        else:
            painter.setPen(QPen(QColor(COLORS["rule_strong"]), 1))
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        painter.end()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()


class SwatchGrid(QWidget):
    """A compact grid of colors; left click chooses, right click sets the second color."""
    chosen = Signal(tuple)
    chosen_secondary = Signal(tuple)
    CELL = 18
    COLUMNS = 12

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.colors, self.counts, self.current = [], [], None
        self.setAccessibleName(name)
        self.setFixedWidth(self.COLUMNS * self.CELL)
        self.set_colors([])

    def set_colors(self, colors, counts=None):
        self.colors = [tuple(color) for color in colors]
        self.counts = list(counts or [])
        rows = max(1, (len(self.colors) + self.COLUMNS - 1) // self.COLUMNS)
        self.setFixedHeight(rows * self.CELL)
        self.update()

    def index_at(self, point):
        index = point.y() // self.CELL * self.COLUMNS + point.x() // self.CELL
        return index if 0 <= point.x() < self.width() and 0 <= index < len(self.colors) else None

    def paintEvent(self, event):
        painter = QPainter(self)
        if not self.colors:
            painter.setPen(QColor(COLORS["muted"]))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter, "No colors yet")
        for index, color in enumerate(self.colors):
            rect = QRect(index % self.COLUMNS * self.CELL, index // self.COLUMNS * self.CELL, self.CELL, self.CELL)
            _paint_swatch(painter, rect.adjusted(1, 1, -1, -1), color)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if color == self.current:
                painter.setPen(QPen(QColor(COLORS["outline"]), 1.5))
                painter.drawRect(QRectF(rect).adjusted(0.75, 0.75, -0.75, -0.75))
                painter.setPen(QPen(QColor(COLORS["paper"]), 1))
                painter.drawRect(rect.adjusted(2, 2, -3, -3))
            else:
                painter.setPen(QPen(QColor(COLORS["rule_strong"]), 1))
                painter.drawRect(rect.adjusted(0, 0, -1, -1))
        painter.end()

    def mousePressEvent(self, event):
        index = self.index_at(event.position().toPoint())
        if index is None:
            return
        color = self.colors[index]
        if event.button() == Qt.MouseButton.RightButton:
            self.chosen_secondary.emit(color)
        else:
            self.chosen.emit(color)

    def event(self, event):
        if event.type() == event.Type.ToolTip:
            index = self.index_at(event.pos())
            if index is not None:
                text = format_hex(self.colors[index])
                if index < len(self.counts):
                    text += f" · {self.counts[index]} px"
                QToolTip.showText(event.globalPos(), text, self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)


class ColorPanel(QWidget):
    colors_changed = Signal()
    edited = Signal()
    message = Signal(str)
    SHEET_COLOR_LIMIT = 96

    def __init__(self, document, tools, parent=None):
        super().__init__(parent)
        self.document, self.tools = document, tools
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        layout.addWidget(heading("COLOR"))
        row = QHBoxLayout()
        row.setSpacing(5)
        self.primary = SwatchButton(32, "First color")
        self.secondary = SwatchButton(24, "Second color")
        self.primary.clicked.connect(lambda: self.choose("primary"))
        self.secondary.clicked.connect(lambda: self.choose("secondary"))
        row.addWidget(self.primary)
        row.addWidget(self.secondary, 0, Qt.AlignmentFlag.AlignBottom)
        self.hex = QLineEdit()
        self.hex.setAccessibleName("First color as hex, with optional alpha")
        self.hex.setPlaceholderText("#rrggbbaa")
        self.hex.setMaximumWidth(96)
        self.hex.editingFinished.connect(self.apply_hex)
        row.addWidget(self.hex)
        self.swap_button = button("Swap", self.swap, "quiet")
        self.swap_button.setToolTip("Swap first and second color (X)")
        self.swap_button.setStyleSheet("QPushButton#quiet { padding: 3px 6px; min-height: 20px; }")
        row.addWidget(self.swap_button)
        row.addStretch()
        layout.addLayout(row)
        layout.addWidget(label("Right-click paints the second color. It starts transparent, so it erases.", "hint", True))
        layout.addWidget(heading("RECENT"))
        self.recent = SwatchGrid("Recent colors")
        self.recent.chosen.connect(lambda color: self.set_color("primary", color))
        self.recent.chosen_secondary.connect(lambda color: self.set_color("secondary", color))
        layout.addWidget(self.recent)
        layout.addWidget(heading("STARTER PALETTE"))
        self.starter_swatches = SwatchGrid("Starter palette")
        self.starter_swatches.set_colors(STARTER_PALETTE)
        self.starter_swatches.chosen.connect(lambda color: self.set_color("primary", color))
        self.starter_swatches.chosen_secondary.connect(lambda color: self.set_color("secondary", color))
        layout.addWidget(self.starter_swatches)
        layout.addWidget(heading("IN THIS SHEET"))
        self.sheet_swatches = SwatchGrid("Colors in this sheet")
        self.sheet_swatches.chosen.connect(self.choose_sheet_color)
        self.sheet_swatches.chosen_secondary.connect(lambda color: self.set_color("secondary", color))
        layout.addWidget(self.sheet_swatches)
        self.color_count = label("", "hint", True)
        layout.addWidget(self.color_count)
        replace_row = QHBoxLayout()
        replace_row.setSpacing(6)
        self.all_layers = QCheckBox("All layers")
        self.all_layers.setToolTip("Replace the color on every unlocked layer, not just the current one.")
        replace_row.addWidget(self.all_layers)
        replace_row.addStretch()
        self.replace_button = button("Replace…", self.replace_color, "quiet")
        self.replace_button.setStyleSheet("QPushButton#quiet { padding: 2px 6px; min-height: 20px; }")
        self.replace_button.setToolTip("Replace the selected color everywhere it appears, or only inside the selection.")
        replace_row.addWidget(self.replace_button)
        layout.addLayout(replace_row)
        self.refresh()

    def refresh(self):
        self.refresh_colors()
        self.refresh_sheet()

    def refresh_colors(self):
        self.primary.set_color(self.tools.primary)
        self.secondary.set_color(self.tools.secondary)
        if not self.hex.hasFocus():
            self.hex.setText(format_hex(self.tools.primary))
        self.recent.current = self.tools.primary
        self.recent.set_colors(self.tools.recent)
        self.starter_swatches.current = self.tools.primary
        self.starter_swatches.update()
        self.sheet_swatches.current = self.tools.primary
        self.sheet_swatches.update()

    def refresh_sheet(self):
        colors = self.document.sheet_colors()
        shown = colors[:self.SHEET_COLOR_LIMIT]
        self.sheet_swatches.set_colors([color for color, _ in shown], [count for _, count in shown])
        more = f", {self.SHEET_COLOR_LIMIT} most used shown" if len(colors) > self.SHEET_COLOR_LIMIT else ""
        self.color_count.setText(f"{len(colors)} color{'s' if len(colors) != 1 else ''}{more}")
        self.replace_button.setEnabled(bool(colors))

    def set_color(self, which, color):
        setattr(self.tools, which, tuple(color))
        self.refresh_colors()
        self.colors_changed.emit()

    def choose(self, which):
        current = QColor(*getattr(self.tools, which))
        title = "First color" if which == "primary" else "Second color"
        chosen = QColorDialog.getColor(current, self, title, QColorDialog.ColorDialogOption.ShowAlphaChannel)
        if chosen.isValid():
            self.set_color(which, chosen.getRgb())

    def choose_sheet_color(self, color):
        self.sheet_swatches.current = tuple(color)
        self.sheet_swatches.update()
        self.set_color("primary", color)

    def swap(self):
        self.tools.swap_colors()
        self.refresh_colors()
        self.colors_changed.emit()

    def apply_hex(self):
        color = parse_hex(self.hex.text())
        if color is None:
            self.hex.setText(format_hex(self.tools.primary))
            return
        if color != self.tools.primary:
            self.set_color("primary", color)

    def replace_color(self):
        old = self.sheet_swatches.current or self.tools.primary
        chosen = QColorDialog.getColor(QColor(*old), self, f"Replace {format_hex(old)} with",
                                       QColorDialog.ColorDialogOption.ShowAlphaChannel)
        if not chosen.isValid():
            return
        new = tuple(chosen.getRgb())
        try:
            count = self.document.replace_color(old, new, all_layers=self.all_layers.isChecked())
        except PixelError as exc:
            self.message.emit(str(exc))
            return
        where = " in the selection" if self.document.selection else ""
        self.message.emit(f"Replaced {count} pixel{'s' if count != 1 else ''} of {format_hex(old)} with {format_hex(new)}{where}.")
        self.sheet_swatches.current = new
        self.set_color("primary", new)
        self.edited.emit()


class LayerPanel(QWidget):
    """Layers listed top first, as they stack on the sheet."""
    edited = Signal()
    opacity_changed = Signal()
    message = Signal(str)

    def __init__(self, document, parent=None):
        super().__init__(parent)
        self.document = document
        self._refreshing = False
        self._last_state = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(heading("LAYERS"))
        self.list = QListWidget()
        self.list.setObjectName("painterLayers")
        self.list.setAccessibleName("Layers, top first. Tick to show; double-click to rename.")
        self.list.setMinimumHeight(52)
        self.list.setMaximumHeight(64)
        self.list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.currentRowChanged.connect(self.choose)
        self.list.itemChanged.connect(self.toggle_visibility)
        self.list.itemDoubleClicked.connect(lambda item: self.rename())
        layout.addWidget(self.list)
        opacity = QHBoxLayout()
        opacity.addWidget(label("Opacity", "hint"))
        self.opacity = QSlider(Qt.Orientation.Horizontal)
        self.opacity.setRange(0, 100)
        self.opacity.setAccessibleName("Layer opacity")
        self.opacity.valueChanged.connect(self.set_opacity)
        opacity.addWidget(self.opacity, 1)
        self.opacity_value = label("100%", "hint")
        self.opacity_value.setMinimumWidth(36)
        opacity.addWidget(self.opacity_value)
        layout.addLayout(opacity)
        grid = QGridLayout()
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(2)
        self.add_button = button("New", lambda: self.run(self.document.add_layer), "quiet")
        self.add_button.setToolTip("New layer (Ctrl+Shift+N)")
        self.duplicate_button = button("Dup", lambda: self.run(self.document.duplicate_layer), "quiet")
        self.duplicate_button.setToolTip("Duplicate layer")
        self.duplicate_button.setAccessibleName("Duplicate layer")
        self.delete_button = button("Del", lambda: self.run(self.document.delete_layer), "quiet")
        self.delete_button.setToolTip("Delete layer")
        self.delete_button.setAccessibleName("Delete layer")
        self.up_button = button("Up", lambda: self.move(1), "quiet")
        self.up_button.setToolTip("Move layer up")
        self.up_button.setAccessibleName("Move layer up")
        self.down_button = button("Down", lambda: self.move(-1), "quiet")
        self.down_button.setToolTip("Move layer down")
        self.down_button.setAccessibleName("Move layer down")
        self.merge_button = button("Merge", lambda: self.run(self.document.merge_down), "quiet")
        self.merge_button.setToolTip("Merge layer down (Ctrl+E)")
        self.merge_button.setAccessibleName("Merge down")
        self.lock_button = button("Lock", self.toggle_lock, "quiet")
        self.lock_button.setToolTip("Lock or unlock layer")
        self.rename_button = button("Rename", self.rename, "quiet")
        self.rename_button.setToolTip("Rename layer")
        for index, widget in enumerate((self.add_button, self.duplicate_button, self.delete_button, self.rename_button,
                                        self.up_button, self.down_button, self.merge_button, self.lock_button)):
            widget.setStyleSheet("QPushButton#quiet { padding: 2px 4px; min-height: 20px; text-align: center; }")
            grid.addWidget(widget, index // 4, index % 4)
        layout.addLayout(grid)
        self.refresh()

    def _row(self, index):
        return len(self.document.layers) - 1 - index

    def _layer_text(self, layer):
        notes = [note for note, present in (("reference", layer.reference), ("locked", layer.locked),
                                            (f"{layer.opacity}%", layer.opacity < 100)) if present]
        return layer.name + ("  · " + " · ".join(notes) if notes else "")

    def _layer_tooltip(self, layer):
        return layer.name + (" — a reference layer: it helps you trace and never reaches the game."
                             if layer.reference else "")

    def _snapshot(self):
        document = self.document
        return (
            document.active_index,
            tuple((layer.id, layer.name, layer.visible, layer.locked, layer.opacity, layer.reference)
                  for layer in document.layers),
        )

    def refresh(self):
        snapshot = self._snapshot()
        if snapshot == self._last_state and self.list.count() == len(self.document.layers):
            return
        self._last_state = snapshot
        self._refreshing = True
        try:
            document = self.document
            count = len(document.layers)
            if self.list.count() != count:
                self.list.clear()
                for index in reversed(range(count)):
                    layer = document.layers[index]
                    item = QListWidgetItem(self._layer_text(layer))
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(Qt.CheckState.Checked if layer.visible else Qt.CheckState.Unchecked)
                    item.setToolTip(self._layer_tooltip(layer))
                    self.list.addItem(item)
            else:
                for row, index in enumerate(reversed(range(count))):
                    layer = document.layers[index]
                    item = self.list.item(row)
                    text = self._layer_text(layer)
                    if item.text() != text:
                        item.setText(text)
                    state = Qt.CheckState.Checked if layer.visible else Qt.CheckState.Unchecked
                    if item.checkState() != state:
                        item.setCheckState(state)
                    tip = self._layer_tooltip(layer)
                    if item.toolTip() != tip:
                        item.setToolTip(tip)
            target_row = self._row(document.active_index)
            if self.list.currentRow() != target_row:
                self.list.setCurrentRow(target_row)
            active = document.active_layer
            if self.opacity.value() != active.opacity:
                self.opacity.setValue(active.opacity)
            self.opacity_value.setText(f"{active.opacity}%")
            self.delete_button.setEnabled(count > 1)
            self.up_button.setEnabled(document.active_index < count - 1)
            self.down_button.setEnabled(document.active_index > 0)
            below = document.layers[document.active_index - 1] if document.active_index > 0 else None
            self.merge_button.setEnabled(below is not None and not active.reference and not below.reference)
            self.lock_button.setText("Unlock" if active.locked else "Lock")
        finally:
            self._refreshing = False

    def run(self, action, *arguments, **keywords):
        try:
            action(*arguments, **keywords)
        except PixelError as exc:
            self.message.emit(str(exc))
        self.refresh()
        self.edited.emit()

    def choose(self, row):
        if self._refreshing or row < 0:
            return
        self.document.set_active(self._row(row))
        self.refresh()
        self.edited.emit()

    def toggle_visibility(self, item):
        if self._refreshing:
            return
        index = self._row(self.list.row(item))
        self.run(self.document.update_layer, index, visible=item.checkState() == Qt.CheckState.Checked)

    def set_opacity(self, value):
        if self._refreshing:
            return
        self.opacity_value.setText(f"{value}%")
        try:
            changed = self.document.update_layer(opacity=value, merge=True)
        except PixelError as exc:
            self.message.emit(str(exc))
            return
        if not changed:
            return
        self._last_state = self._snapshot()
        self._refreshing = True
        try:
            item = self.list.item(self._row(self.document.active_index))
            if item is not None:
                item.setText(self._layer_text(self.document.active_layer))
        finally:
            self._refreshing = False
        self.opacity_changed.emit()

    def toggle_lock(self):
        self.run(self.document.update_layer, locked=not self.document.active_layer.locked)

    def move(self, step):
        index = self.document.active_index
        self.run(self.document.move_layer, index, index + step)

    def rename(self):
        layer = self.document.active_layer
        name, accepted = QInputDialog.getText(self, "Rename layer", "Layer name", text=layer.name)
        if accepted:
            self.run(self.document.update_layer, name=name)


class PreviewView(QWidget):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.setMinimumHeight(148)
        self.setMaximumHeight(152)
        self.setAccessibleName("Game-size preview")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        light, dark = (QColor(value) for value in checker_colors("light"))
        painter.fillRect(self.rect(), light)
        for y in range(0, self.height(), 8):
            for x in range((y // 8) % 2 * 8, self.width(), 16):
                painter.fillRect(x, y, 8, 8, dark)
        painter.setPen(QPen(QColor(COLORS["rule"]), 1))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        images = self.panel.images
        if not images:
            painter.end()
            return
        image = images[self.panel.step % len(images)]
        width, height = image.width(), image.height()
        area = self.rect().adjusted(8, 4, -8, -4)
        gap = 12
        if self.panel.kind == "tilesheet" and self.panel.framed and area.width() >= width + gap + width * 3 and area.height() >= height * 3:
            zoom = max(1, min(3, area.height() // (height * 3), (area.width() - width - gap) // max(1, width * 3)))
            total_height = height * zoom * 3
            top = area.top() + max(0, (area.height() - total_height) // 2)
            left = area.left() + width + gap
            painter.drawImage(QRect(area.left(), top + total_height - height, width, height), image)
            for row in range(3):
                for column in range(3):
                    painter.drawImage(QRect(left + column * width * zoom, top + row * height * zoom,
                                            width * zoom, height * zoom), image)
        elif self.panel.framed and width <= area.width() and height <= area.height() and area.width() >= width + gap + width:
            zoom = max(1, min(3, area.height() // height, (area.width() - width - gap) // max(1, width)))
            top = area.top() + max(0, (area.height() - height * zoom) // 2)
            painter.drawImage(QRect(area.left(), top + height * zoom - height, width, height), image)
            painter.drawImage(QRect(area.left() + width + gap, top, width * zoom, height * zoom), image)
        else:
            max_scale = 1.0 if self.panel.framed or max(width, height) > 256 else 4.0
            scale = min(area.width() / max(1, width), area.height() / max(1, height), max_scale)
            if scale < 1.0:
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            target = QRect(0, 0, max(1, round(width * scale)), max(1, round(height * scale)))
            target.moveCenter(area.center())
            painter.drawImage(target, image)
        painter.end()


class PreviewPanel(QWidget):
    """The flattened sheet at game size: a walking row, an expression, or a repeating tile."""

    def __init__(self, document, kind, parent=None):
        super().__init__(parent)
        self.document, self.kind = document, kind
        self.frame = 0
        self.step = 0
        self.images = []
        self.framed = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        header = QHBoxLayout()
        header.setSpacing(6)
        header.addWidget(heading("PREVIEW"))
        header.addStretch()
        self.play = QCheckBox("Play")
        self.play.setChecked(True)
        self.play.toggled.connect(self.update_timer)
        header.addWidget(self.play)
        self.speed = QSpinBox()
        self.speed.setRange(1, 12)
        self.speed.setValue(6)
        self.speed.setSuffix(" fps")
        self.speed.setFixedHeight(26)
        self.speed.setAccessibleName("Preview speed in frames per second")
        self.speed.valueChanged.connect(self.update_timer)
        header.addWidget(self.speed)
        layout.addLayout(header)
        self.caption = label("", "hint")
        layout.addWidget(self.caption)
        self.view = PreviewView(self)
        layout.addWidget(self.view)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.advance)
        animated = kind == "sprite"
        self.play.setVisible(animated)
        self.speed.setVisible(animated)
        self.refresh()

    def set_frame(self, index):
        if index != self.frame:
            self.frame = index
            self.step = 0
            self.refresh()

    def _frames(self):
        document = self.document
        if document.frame_count <= 1 or self.kind == "furniture":
            return [None]
        if self.kind == "sprite":
            columns = document.frame_columns
            start = min(self.frame, document.frame_count - 1) // columns * columns
            return list(range(start, start + columns))
        return [min(self.frame, document.frame_count - 1)]

    def refresh(self):
        document = self.document
        frames = self._frames()
        self.framed = frames != [None]
        self.images = [qimage_from_image(document.flatten() if index is None
                                         else document.composite(document.frame_box(index), include_reference=False))
                       for index in frames]
        self.caption.setText(self._caption())
        self.update_timer()
        self.view.update()

    def _caption(self):
        document = self.document
        if not self.framed:
            whole = "The whole piece" if self.kind == "furniture" else "Whole sheet"
            return f"{whole} · {document.width} × {document.height}"
        index = min(self.frame, document.frame_count - 1)
        column, row = index % document.frame_columns, index // document.frame_columns
        if self.kind == "sprite":
            where = f"Walking {DIRECTIONS[row]}" if row < len(DIRECTIONS) else f"Row {row}"
            return f"{where} · frames {row * document.frame_columns}–{row * document.frame_columns + document.frame_columns - 1}"
        if self.kind == "portrait":
            name = EXPRESSION_NAMES[index] if index < len(EXPRESSION_NAMES) else "Expression"
            return f"{name} · ${index}"
        return f"Tile column {column}, row {row} · repeated to check its edges"

    def update_timer(self, *_):
        playing = self.kind == "sprite" and self.play.isChecked() and len(self.images) > 1
        if playing:
            self.timer.start(round(1000 / self.speed.value()))
        else:
            self.timer.stop()
            self.step = 0
            self.view.update()

    def advance(self):
        self.step = (self.step + 1) % max(1, len(self.images))
        self.view.update()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.update_timer()
