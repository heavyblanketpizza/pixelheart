"""Independent interior authoring UI: rooms, real item placements and tile art.

The dialog stages supplied assets until acceptance. It never edits game files,
and its animation preview does not claim to simulate an installed item mod.
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import tempfile
import time

from PIL.ImageQt import ImageQt
from PySide6.QtCore import Qt, QRect, QSize, QPoint, Signal, QTimer, QMimeData, QEvent
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QIcon, QShortcut, QKeySequence, QDrag
from PySide6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QSplitter,
    QTabWidget, QScrollArea, QComboBox, QSpinBox, QCheckBox, QLineEdit, QLabel,
    QListWidget, QListWidgetItem, QFileDialog, QTableWidget, QTableWidgetItem,
    QHeaderView, QAbstractItemView, QFrame, QListView,
    QStyledItemDelegate, QStyle, QApplication, QSizePolicy,
)

from meetcute_core.interiors import (
    InteriorDraft, import_atlas, render_interior, room_edit_candidate,
    doorway_exit, ensure_doorway, place_doorway, interior_asset_references, spouse_access_issues,
    validate_spouse_access, normalize_interior,
)
from meetcute_core.interior_layout import (
    resize_room_candidate, corridor_candidate, partition_candidate,
    opening_candidate, remove_partition_candidate, native_partition_thickness, partition_rectangle,
)
from meetcute_core.interior_architecture import (
    architecture_candidate, remove_architecture_candidate, stage_architecture_library,
)
from meetcute_core.interior_architecture_rules import architecture_rule, architecture_rule_issues, validate_architecture_rules
from meetcute_core.interior_furniture import (
    MAX_TEXTURE_BYTES, import_furniture_library, validate_definition, import_catalog_textures,
    attach_texture, preview_frame,
)
from meetcute_core.world import asset_path, _read_asset, _write_new_file
from meetcute_core.pixel_layers import LayerFileError, blank_painting, open_painting, save_layers
from meetcute_core.pixel_sheets import encode_png, open_png
from meetcute_core.painted_furniture import (
    SEAT_KINDS, build_painted, game_extras, is_painted, paintable, painting_canvas,
)
from meetcute_core.interior_runtime import INTERIORS_MIN_VERSION, INTERIORS_MIN_GAME_VERSION, INTERIORS_MIN_SMAPI_VERSION
from .widgets import label, button
from .game_import import game_import_settings
from .pixel_painter import PixelPainterDialog, choose_tilesheet_size
from .skin import COLORS
from .interior_canvas import FURNITURE_MIME, ROOM_MIME, InteriorCanvas
from .architecture_panel import ArchitecturePanel


_MAX_ICON_CACHE = 512


def _cache_put(cache, key, value, limit=_MAX_ICON_CACHE):
    if key in cache:
        cache.pop(key)
    elif len(cache) >= limit:
        cache.pop(next(iter(cache)))
    cache[key] = value


def _set_tone(widget, tone: str = ""):
    value = tone or ""
    if widget.property("tone") != value:
        widget.setProperty("tone", value)
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)


class _ElidedLabel(QLabel):
    """Single-line label that elides overflow with ElideRight and mirrors full text to tooltip."""

    def __init__(self, text="", name=None):
        super().__init__(text)
        if name:
            self.setObjectName(name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setToolTip(text)

    def setText(self, text):
        full = str(text or "")
        super().setText(full)
        self.setToolTip(full)

    def elided_text(self):
        return self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, max(1, self.contentsRect().width()))

    def paintEvent(self, event):
        painter = QPainter(self)
        rect = self.contentsRect()
        elided = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, max(1, rect.width()))
        self.style().drawItemText(
            painter, rect, int(self.alignment()) | Qt.TextFlag.TextSingleLine,
            self.palette(), self.isEnabled(), elided, self.foregroundRole(),
        )
        painter.end()


def _number(minimum=0, maximum=255, initial=0):
    field = QSpinBox()
    field.setRange(minimum, maximum)
    field.setValue(initial)
    return field


def _asset_references(design):
    yield from interior_asset_references(design)



_LIBRARY_ATLAS_KEYS = ("surfaces", "room_frame", "architecture_catalog", "architecture")


def custom_tilesheet(design):
    """Whether the room uses a tilesheet the creator chose, rather than game-library art."""
    return bool(design["atlas"].get("asset")) and not any(design.get(key) for key in _LIBRARY_ATLAS_KEYS)


def _tint_rgb(rgb, ambient):
    return tuple(channel * tint // 255 for channel, tint in zip(rgb, ambient))


def _warm_untextured_preview(preview, data, *, time_of_day="day", grid=False):
    """Give untextured room previews warm farmhouse timber & cream plaster framing."""
    from PIL import Image, ImageChops, ImageDraw
    from meetcute_core.interiors import doorway_exit, interior_background, map_layers
    from meetcute_core.interior_layout import partition_cells, shell_floor_cells
    from meetcute_core.interior_lighting import AMBIENT

    ambient = AMBIENT.get(time_of_day, (255, 255, 255))
    width, height = data["width"], data["height"]
    bg_hex = interior_background(data)
    warm = Image.new("RGBA", preview.size, bg_hex)
    draw = ImageDraw.Draw(warm)

    floor_a = _tint_rgb((217, 190, 146), ambient)
    floor_b = _tint_rgb((209, 180, 134), ambient)
    plank_seam = _tint_rgb((190, 156, 104), ambient)
    plank_sheen = _tint_rgb((228, 205, 165), ambient)
    wall_plaster = _tint_rgb((244, 235, 214), ambient)
    wall_rail = _tint_rgb((226, 209, 177), ambient)
    wall_crown = _tint_rgb((140, 90, 43), ambient)
    wall_crown_lip = _tint_rgb((201, 162, 109), ambient)
    baseboard = _tint_rgb((156, 109, 63), ambient)
    baseboard_lip = _tint_rgb((115, 73, 34), ambient)
    outer_frame = _tint_rgb((128, 86, 46), ambient)

    layers = map_layers(data)
    structural = partition_cells(data)
    partition_art = {
        (x, y)
        for y in range(height)
        for x in range(width)
        if layers["Front"][y * width + x]
        and ((x, y) in structural or (x, y + 1) in structural or (x, y + 2) in structural)
    }
    floor = shell_floor_cells(data)
    if "doorway" in data:
        exit_cell = doorway_exit(data)
        if exit_cell is not None:
            floor.add(exit_cell)

    occupied = set()
    wall_tiles = set()
    floor_tiles = set()
    for layer in ("Back", "Buildings", "Front"):
        for index, gid in enumerate(layers[layer]):
            if not gid:
                continue
            if layer == "Buildings" and gid == data["atlas"]["tile_count"] + 1:
                continue
            point = (index % width, index // width)
            occupied.add(point)
            is_floor = point in floor and not (layer == "Front" and point in partition_art)
            if is_floor:
                floor_tiles.add(point)
            else:
                wall_tiles.add(point)

    for tx, ty in floor_tiles:
        x, y = tx * 16, ty * 16
        draw.rectangle((x, y, x + 15, y + 7), fill=floor_a if (tx + ty) % 2 == 0 else floor_b)
        draw.rectangle((x, y + 8, x + 15, y + 15), fill=floor_b if (tx + ty) % 2 == 0 else floor_a)
        draw.line((x, y + 7, x + 15, y + 7), fill=plank_seam)
        draw.line((x, y + 15, x + 15, y + 15), fill=plank_seam)
        draw.line((x, y, x + 15, y), fill=plank_sheen)
        draw.line((x, y + 8, x + 15, y + 8), fill=plank_sheen)
        join_top = x + (7 if ty % 2 == 0 else 15)
        join_bot = x + (15 if ty % 2 == 0 else 7)
        draw.line((join_top, y, join_top, y + 7), fill=plank_seam)
        draw.line((join_bot, y + 8, join_bot, y + 15), fill=plank_seam)

    for tx, ty in wall_tiles:
        x, y = tx * 16, ty * 16
        draw.rectangle((x, y, x + 15, y + 15), fill=wall_plaster)
        if (tx, ty - 1) not in wall_tiles and (tx, ty - 1) not in floor_tiles:
            draw.rectangle((x, y, x + 15, y + 2), fill=wall_crown)
            draw.line((x, y + 3, x + 15, y + 3), fill=wall_crown_lip)
        if (tx, ty + 1) in floor_tiles:
            draw.line((x, y + 11, x + 15, y + 11), fill=wall_rail)
            draw.rectangle((x, y + 12, x + 15, y + 14), fill=baseboard)
            draw.line((x, y + 15, x + 15, y + 15), fill=baseboard_lip)
        elif (tx, ty - 1) in wall_tiles and (tx, ty + 1) in wall_tiles:
            draw.line((x, y + 12, x + 15, y + 12), fill=wall_rail)

    max_x, max_y = warm.width - 1, warm.height - 1
    is_spouse = data["kind"] == "spouse"
    for tx, ty in occupied:
        x0, y0, x1, y1 = tx * 16, ty * 16, tx * 16 + 15, ty * 16 + 15
        if (tx, ty - 1) not in occupied and y0 > 0:
            draw.line((x0, y0 - 1, x1, y0 - 1), fill=outer_frame)
        if (tx, ty + 1) not in occupied and y1 < max_y:
            draw.line((x0, y1 + 1, x1, y1 + 1), fill=outer_frame)
        if (tx - 1, ty) not in occupied and x0 > 0 and not (is_spouse and tx == 0):
            draw.line((x0 - 1, y0, x0 - 1, y1), fill=outer_frame)
        if (tx + 1, ty) not in occupied and x1 < max_x:
            draw.line((x1 + 1, y0, x1 + 1, y1), fill=outer_frame)

    if data.get("furniture"):
        raw_rgb = preview.convert("RGB")
        bg_rgb = tuple(int(bg_hex[i:i + 2], 16) for i in (1, 3, 5))
        base_colors = {
            bg_rgb,
            _tint_rgb((178, 173, 150), ambient),
            _tint_rgb((168, 162, 139), ambient),
            _tint_rgb((210, 205, 187), ambient),
            _tint_rgb((143, 146, 127), ambient),
        }
        keep_mask = Image.new("L", preview.size, 255)
        for color in base_colors:
            solid = Image.new("RGB", preview.size, color)
            diff = ImageChops.difference(raw_rgb, solid).convert("L")
            not_equal = diff.point(lambda p: 255 if p > 2 else 0)
            next_mask = ImageChops.darker(keep_mask, not_equal)
            keep_mask.close()
            keep_mask = next_mask
            solid.close()
            diff.close()
            not_equal.close()
        raw_rgb.close()
        warm.paste(preview, (0, 0), keep_mask)
        keep_mask.close()

    if grid:
        grid_overlay = Image.new("RGBA", warm.size, (0, 0, 0, 0))
        grid_draw = ImageDraw.Draw(grid_overlay)
        for x in range(0, width * 16, 16):
            grid_draw.line((x, 0, x, height * 16), fill=(49, 31, 19, 64))
        for y in range(0, height * 16, 16):
            grid_draw.line((0, y, width * 16, y), fill=(49, 31, 19, 64))
        combined = Image.alpha_composite(warm, grid_overlay)
        grid_overlay.close()
        warm.close()
        warm = combined

    return warm


class CatalogueTile(QStyledItemDelegate):
    """Fixed picture cards keep labels stable when an item is selected."""

    def sizeHint(self, option, index):
        return QSize(94, 112)

    def paint(self, painter, option, index):
        painter.save()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        rect = option.rect.adjusted(2, 2, -2, -2)
        painter.setPen(QPen(QColor(COLORS["outline" if selected else "rule"]), 2 if selected else 1))
        painter.setBrush(QColor(COLORS["selected" if selected else "hover" if hovered else "paper"]))
        painter.drawRoundedRect(rect, 3, 3)
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(icon, QIcon):
            pixmap = icon.pixmap(QSize(64, 64))
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            painter.drawPixmap(rect.center().x() - pixmap.width() // 2, rect.top() + 6 + (64 - pixmap.height()) // 2, pixmap)
        painter.setPen(QColor(COLORS["text" if selected else "text"]))
        font = painter.font()
        font.setPixelSize(12)
        painter.setFont(font)
        painter.drawText(QRect(rect.left()+4, rect.top()+73, rect.width()-8, 32),
                         Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                         index.data(Qt.ItemDataRole.DisplayRole) or "")
        painter.restore()


class FurnitureCatalogue(QListWidget):
    """Copy catalogue pieces into the room with a native mouse drag."""

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self._drag_started = False

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_started = False
        super().mousePressEvent(event)

    def pick_up(self, item):


        if not self._drag_started:
            self.editor.begin_catalog_placement(item)

    def startDrag(self, supported_actions):
        item = self.currentItem()
        if item is None:
            return
        identity = item.data(Qt.ItemDataRole.UserRole)
        definition = next((d for d in self.editor.draft.data["catalog"] if d["id"] == identity), None)
        if not definition or not definition.get("footprint"):
            return
        self._drag_started = True


        pixmap = item.icon().pixmap(QSize(48, 48))
        mime = QMimeData()
        mime.setData(FURNITURE_MIME, identity.encode("utf-8"))
        self.editor.canvas.cancel_interaction()
        self.editor.coordinates.setText("Drag into the room · Release to place · Esc to cancel")
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(pixmap)
        drag.setHotSpot(QPoint(pixmap.width() // 2, pixmap.height() // 2))
        try:
            drag.exec(Qt.DropAction.CopyAction)
        finally:
            self.editor.canvas.clear_catalogue_drag()
            self.editor.canvas.clear_placement()
            self.editor.set_tool("select")
            self.editor.preview_feedback(True, "")


class RoomPreset(QWidget):
    """Drag the selected room size into the layout without directional controls."""

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self._press = None
        self.setFixedHeight(80)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setAccessibleName("Drag a new room into the layout")
        self.setToolTip("Drag this room onto the canvas, beside an existing room.")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(COLORS["rule_strong"]), 1.5, Qt.PenStyle.DashLine))
        painter.setBrush(QColor(COLORS["highlight"]))
        painter.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 5, 5)
        width, height = self.editor.room_size.currentData()
        raised = self.editor.room_type.currentData() == "raised"
        total_height = height + (4 if raised else 0)
        cell = min(7, 64 // max(width, total_height))
        room = QRect(20, (self.height() - total_height * cell) // 2, width * cell, height * cell)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setBrush(QColor(COLORS["paper"]))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRect(room)
        painter.setPen(QPen(QColor(COLORS["table_grid"]), 1))
        for col in range(1, width):
            painter.drawLine(room.left() + col * cell, room.top(), room.left() + col * cell, room.bottom())
        for row in range(1, height):
            painter.drawLine(room.left(), room.top() + row * cell, room.right(), room.top() + row * cell)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(COLORS["cedar_dark"]), 1.5))
        painter.drawRect(room)
        if raised:
            steps = QRect(room.center().x() - cell, room.bottom() + 1, 2 * cell, 4 * cell)
            painter.setBrush(QColor(COLORS["selected"]))
            painter.drawRect(steps)
            for row in (1, 2, 3):
                painter.drawLine(steps.left(), steps.top() + row * cell, steps.right(), steps.top() + row * cell)
        painter.setPen(QColor(COLORS["text"]))
        painter.drawText(QRect(98, 15, self.width()-110, self.height()-30),
                         Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap,
                         f"{'Drag raised room + steps' if raised else 'Drag room into layout'}\n{width} × {height} tiles")
        painter.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position().toPoint()
            event.accept()

    def mouseMoveEvent(self, event):
        if (self._press is None or not event.buttons() & Qt.MouseButton.LeftButton
                or (event.position().toPoint() - self._press).manhattanLength() < QApplication.startDragDistance()):
            return
        self._press = None
        self.editor.canvas.cancel_interaction()
        mime = QMimeData()
        mime.setData(ROOM_MIME, b"new-room")
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.grab())
        width, height = self.editor.room_size.currentData()
        drag.setHotSpot(QPoint(20 + width * min(7, 64 // max(width, height)) // 2, self.height() // 2))
        self.editor.coordinates.setText("Drag above a lower room, leaving four tiles for steps and landings · Release when green" if self.editor.room_type.currentData() == "raised"
                                        else "Drag beside a room · Release when the outline is green · Esc to cancel")
        try:
            drag.exec(Qt.DropAction.CopyAction)
        finally:
            self.editor.canvas.clear_room_catalogue_drag()
            self.editor.set_tool("room-select")
            self.editor.preview_feedback(True, "")

    def mouseReleaseEvent(self, event):
        self._press = None
        event.accept()


class InteriorPalette(QWidget):
    selected = Signal(int)

    def __init__(self):
        super().__init__()
        self.pixmap = QPixmap()
        self.columns = 0
        self.tile_count = 0
        self.selection = 0
        self._loaded_key = None
        self.setAccessibleName("Interior tilesheet; click a tile to apply it")

    def load(self, atlas, root):
        asset = atlas.get("asset") or ""
        columns = atlas.get("columns", 0)
        tile_count = atlas.get("tile_count", 0)
        path = asset_path(asset, root) if asset else None
        stat_key = None
        if path is not None and path.is_file():
            info = path.stat()
            stat_key = (info.st_mtime_ns, info.st_size)
        key = (asset, columns, tile_count, str(root), stat_key)
        if key == self._loaded_key:
            return
        self._loaded_key = key
        self.columns = columns
        self.tile_count = tile_count
        self.pixmap = QPixmap(str(path)) if path is not None and stat_key is not None else QPixmap()
        size = self.pixmap.size() * 2 if not self.pixmap.isNull() else QSize(240, 100)
        self.setFixedSize(size)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor(COLORS["highlight"]))
        if self.pixmap.isNull():
            painter.setPen(QPen(QColor(COLORS["rule_strong"]), 1, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(4, 4, -5, -5), 4, 4)
            painter.setPen(QColor(COLORS["muted"]))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Choose a tilesheet PNG")
        else:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            painter.drawPixmap(self.rect(), self.pixmap)
            if self.columns:
                painter.setPen(QPen(QColor(COLORS["text"]), 2))
                painter.drawRect(self.selection % self.columns * 32 + 1,
                                 self.selection // self.columns * 32 + 1, 30, 30)
        painter.end()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or not self.columns:
            return
        tile = int(event.position().y()) // 32 * self.columns + int(event.position().x()) // 32
        if 0 <= tile < self.tile_count:
            self.selection = tile
            self.selected.emit(tile)
            self.update()


class FurnitureDetails(QDialog):
    """Explicit metadata for a native or installed-mod furniture item."""

    def __init__(self, definition=None, parent=None):
        super().__init__(parent)
        self.original = deepcopy(definition or {})
        self.result_definition = None
        self.texture_source = None
        self.setWindowTitle("Furniture details — MEETC#TE")
        self.resize(620, 680)
        root = QVBoxLayout(self)
        root.addWidget(label("Describe an existing game or mod furniture item.", "sectionTitle", True))
        root.addWidget(label("The item ID must exist in the installed game. Preview frames describe its appearance; they do not create new furniture behavior.", "muted", True))
        form = QFormLayout()
        self.item_id = QLineEdit(self.original.get("id", "(F)"))
        self.name = QLineEdit(self.original.get("name", ""))
        self.kind = QLineEdit(self.original.get("kind", "other"))
        self.dependency = QLineEdit(self.original.get("dependency", ""))
        self.width = _number(1, 32, (self.original.get("footprint") or [1, 1])[0])
        self.height = _number(1, 32, (self.original.get("footprint") or [1, 1])[1])
        self.rotations = QComboBox()
        for count in (1, 2, 4):
            self.rotations.addItem(str(count), count)
        self.rotations.setCurrentIndex(self.rotations.findData(self.original.get("rotations", 1)))
        for title, field in (("Qualified item ID", self.item_id), ("Display name", self.name),
                             ("Furniture type", self.kind), ("Required mod ID", self.dependency),
                             ("Footprint width (tiles)", self.width), ("Footprint height (tiles)", self.height),
                             ("Rotation states", self.rotations)):
            field.setAccessibleName(title)
            form.addRow(title, field)
        root.addLayout(form)
        root.addWidget(label("Footprint per rotation · optional; blank cells use the base footprint", "hint", True))
        self.rotation_bounds = QTableWidget(0, 3)
        self.rotation_bounds.setHorizontalHeaderLabels(["Rotation", "Width (tiles)", "Height (tiles)"])
        self.rotation_bounds.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.rotation_bounds.setMaximumHeight(115)
        self.rotation_bounds.setAccessibleName("Furniture footprint for each rotation")
        self.rotations.currentIndexChanged.connect(self.update_rotation_bounds)
        self.update_rotation_bounds()
        for key, dimensions in self.original.get("rotation_footprints", {}).items():
            for column, number in enumerate(dimensions, 1):
                self.rotation_bounds.setItem(int(key), column, QTableWidgetItem(str(number)))
        root.addWidget(self.rotation_bounds)
        self.texture_label = label(self.original.get("preview_asset") or "No preview texture attached", "hint", True)
        root.addWidget(button("Attach preview PNG…", self.choose_texture))
        root.addWidget(self.texture_label)
        root.addWidget(label("Preview frames · pixel rectangles; rotation states begin at 0", "hint", True))
        self.frames = QTableWidget(0, 6)
        self.frames.setHorizontalHeaderLabels(["Rotation", "X", "Y", "Width", "Height", "ms"])
        self.frames.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.frames.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        for frame in self.original.get("frames", []):
            self.add_frame([frame["rotation"], *frame["rect"], frame["duration_ms"]], offset=frame.get("offset"))
        root.addWidget(self.frames, 1)
        row = QHBoxLayout()
        row.addWidget(button("Add frame", lambda: self.add_frame()))
        row.addWidget(button("Remove frame", self.remove_frame, "quiet"))
        row.addStretch()
        root.addLayout(row)
        self.error = label("", "notice", True)
        _set_tone(self.error, "error")
        self.error.hide()
        root.addWidget(self.error)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(button("Cancel", self.reject, "quiet"))
        row.addWidget(button("Apply details", self.save_details, "primary"))
        root.addLayout(row)

    def update_rotation_bounds(self):
        self.rotation_bounds.setRowCount(self.rotations.currentData())
        for row in range(self.rotation_bounds.rowCount()):
            identity = QTableWidgetItem(str(row))
            identity.setFlags(identity.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.rotation_bounds.setItem(row, 0, identity)
            for column in (1, 2):
                if self.rotation_bounds.item(row, column) is None:
                    self.rotation_bounds.setItem(row, column, QTableWidgetItem(""))
    def add_frame(self, values=None, *, offset=None):
        values = values or [0, 0, 0, 16, 16, 150]
        row = self.frames.rowCount()
        self.frames.insertRow(row)
        for column, value in enumerate(values):
            self.frames.setItem(row, column, QTableWidgetItem(str(value)))
        if offset is not None:
            self.frames.item(row, 0).setData(Qt.ItemDataRole.UserRole, list(offset))

    def remove_frame(self):
        if self.frames.currentRow() >= 0:
            self.frames.removeRow(self.frames.currentRow())

    def choose_texture(self):
        selected, _ = QFileDialog.getOpenFileName(self, "Choose furniture preview texture", "", "PNG images (*.png)")
        if selected:
            self.texture_source = selected
            self.texture_label.setText(Path(selected).name)

    def save_details(self):
        try:
            frames = []
            for row in range(self.frames.rowCount()):
                values = [int(self.frames.item(row, column).text()) for column in range(6)]
                frame = {"rotation": values[0], "rect": values[1:5], "duration_ms": values[5]}
                offset = self.frames.item(row, 0).data(Qt.ItemDataRole.UserRole)
                if offset is not None:
                    frame["offset"] = list(offset)
                frames.append(frame)
            rotation_footprints = {}
            for row in range(self.rotation_bounds.rowCount()):
                width = self.rotation_bounds.item(row, 1).text().strip()
                height = self.rotation_bounds.item(row, 2).text().strip()
                if width or height:
                    rotation_footprints[str(row)] = [int(width), int(height)]
            candidate = {**self.original, "id": self.item_id.text().strip(), "name": self.name.text().strip(),
                         "kind": self.kind.text().strip(), "footprint": [self.width.value(), self.height.value()],
                         "rotations": self.rotations.currentData(), "dependency": self.dependency.text().strip(),
                         "frames": frames, "rotation_footprints": rotation_footprints}
            self.result_definition = validate_definition(candidate)
            self.accept()
        except (ValueError, TypeError, AttributeError) as exc:
            self.error.setText(str(exc) or "Use whole numbers in every frame cell.")
            self.error.show()


class InteriorEditor(QDialog):
    draft_changed = Signal()

    def __init__(self, project_file, design=None, kind="residence", parent=None, *, resident_name="", allow_rebase=False, validate_layout=None, embedded=False, asset_roots=(), project_history=False, restore_draft=False):
        super().__init__(parent)
        self.embedded = embedded
        self._disposed = False
        self._last_emitted_draft = None
        if embedded:
            self.setWindowFlags(Qt.WindowType.Widget)
        self.project_file = Path(project_file)
        self.result_design = None
        self.allow_rebase = allow_rebase
        self.validate_layout = validate_layout
        self.result_room_translations = {}
        self._room_offsets = {}
        self._offsets_undo, self._offsets_redo = [], []
        self.selected_partition = ""
        self.selected_architecture = ""
        self.selected_architecture_piece = ""
        self.draft = InteriorDraft(deepcopy(design), kind=kind)


        if not restore_draft or design is None:
            self.draft.data = ensure_doorway(self.draft.data)
        self._temporary = tempfile.TemporaryDirectory(prefix="meetcute-interior-")
        self.stage_root = Path(self._temporary.name)
        for reference in set(_asset_references(self.draft.data)):
            for root in (self.project_file.parent, *asset_roots):
                source = asset_path(reference, root)
                if source.is_file():
                    _write_new_file(asset_path(reference, self.stage_root), _read_asset(source))
                    break
        if not restore_draft and self.draft.data.get("room_frame") and self.draft.data["atlas"]["asset"]:
            from meetcute_core.interior_surface_design import stage_partition_frame
            reference = asset_path(self.draft.data["atlas"]["asset"], self.stage_root)
            if reference.is_file():
                self.draft.data = stage_partition_frame(self.draft.data, self.stage_root)
        self.settings = game_import_settings()
        self.selected_furniture = ""
        self.selected_catalog = ""
        self.placement_rotation = 0
        self.selected_surface = ""
        self.elapsed_ms = 0
        self._started = 0.0
        self._playing_base = 0
        self._refreshing = False
        self._auto_fit = True
        self._fitting = False
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.timeout.connect(self._fit_visible_room)
        self._catalog_signature = None
        self._catalog_revision = 0
        self._surface_signature = None
        self._catalog_icon_cache = {}
        self._surface_icon_cache = {}
        self._interactive_search = False
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(120)
        self._search_timer.timeout.connect(self.refresh_catalog)
        self.favorites = set(self.settings.value("interiors/favorites", [], type=list))
        self.recent = []
        spouse = self.draft.data["kind"] == "spouse"
        self.setWindowTitle("Decorate their spouse room — MEETC#TE" if spouse else "Decorate their home — MEETC#TE")
        self.resize(1320, 880)
        self.setMinimumSize(*(680, 0) if embedded else (1000, 700))
        self.setStyleSheet(
            f"QPushButton[toolButton='true']:checked {{ border-image: none; background: {COLORS['gold_soft']}; "
            f"border: 1.5px solid {COLORS['cedar_dark']}; border-radius: 4px; color: {COLORS['text']}; "
            f"font-weight: 600; padding: 6px 15px; }}"
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(*(0, 0, 0, 0) if embedded else (18, 14, 18, 12))
        root.setSpacing(4 if embedded else 6)
        heading = QHBoxLayout()
        heading.setSpacing(8)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = (resident_name + "’s " if resident_name else "Their ") + ("spouse room" if spouse else "home")
        if not embedded:
            titles.addWidget(label(title, "profileName"))
        self.artwork_status = label("", "muted", True)
        titles.addWidget(self.artwork_status)
        heading.addLayout(titles, 1)
        self.library_button = button("Connect game library…", self.connect_library)
        heading.addWidget(self.library_button)
        self.change_library_button = button("Change library…", self.change_library, "quiet")
        heading.addWidget(self.change_library_button)
        root.addLayout(heading)



        self.tool = QComboBox(self)
        for title, value in (("Move furniture", "select"), ("Place furniture", "place"),
                             ("Move rooms", "room-select"), ("Draw a room", "room"),
                             ("Select walls", "wall-select"),
                             ("Draw hallway", "corridor"), ("Draw wall", "partition"),
                             ("Place opening", "opening"), ("Choose a finish", "surface"),
                             ("Move pieces", "architecture-select"), ("Place piece", "architecture-place")):
            self.tool.addItem(title, value)
        self.tool.addItem("Choose standing spot" if spouse else "Move doorway", "spouse_stand" if spouse else "entry")
        self.tool.hide()
        self.tool.currentIndexChanged.connect(self.change_tool)
        toolbar_rows = QVBoxLayout()
        toolbar_rows.setContentsMargins(0, 0, 0, 0)
        toolbar_rows.setSpacing(2 if embedded else 4)
        toolbar_top = QHBoxLayout()
        toolbar_top.setSpacing(6)
        self.move_tool = button("Move furniture", self.cancel_tool)
        self.move_tool.setCheckable(True)
        self.move_tool.setProperty("toolButton", True)
        self.move_tool.setToolTip("Click an item to select it. Drag to move it.")
        toolbar_top.addWidget(self.move_tool)
        self.undo_button = button("Undo", self.undo)
        self.redo_button = button("Redo", self.redo)
        toolbar_top.addWidget(self.undo_button)
        toolbar_top.addWidget(self.redo_button)
        self.undo_button.setVisible(not project_history)
        self.redo_button.setVisible(not project_history)
        toolbar_top.addStretch()
        toolbar_top.addWidget(button("Fit room", self.fit_room))
        self.grid = QCheckBox("Grid")
        self.grid.setChecked(False)
        self.grid.toggled.connect(lambda *_: self.render())
        toolbar_top.addWidget(self.grid)
        toolbar_rows.addLayout(toolbar_top)

        toolbar_bottom = QHBoxLayout()
        toolbar_bottom.setSpacing(6)
        toolbar_bottom.addWidget(label("Time", "hint"))
        self.preview_time = QComboBox()
        for title, value in (("Day", "day"), ("Evening", "evening"), ("Night", "night")):
            self.preview_time.addItem(title, value)
        self.preview_time.setAccessibleName("Preview time of day")
        self.preview_time.setToolTip("Preview the room at a different time of day")
        self.preview_time.currentIndexChanged.connect(lambda *_: self.render())
        toolbar_bottom.addWidget(self.preview_time)
        toolbar_bottom.addWidget(label("Lights", "hint"))
        self.preview_lights = QComboBox()
        for title, value in (("Auto", "auto"), ("On", "on"), ("Off", "off")):
            self.preview_lights.addItem(title, value)
        self.preview_lights.setAccessibleName("Preview lights")
        self.preview_lights.setToolTip("Auto turns lights on in the evening and at night")
        self.preview_lights.currentIndexChanged.connect(lambda *_: self.render())
        toolbar_bottom.addWidget(self.preview_lights)
        self.play = button("Animate", lambda: None)
        self.play.setCheckable(True)
        self.play.toggled.connect(self.toggle_playback)
        self.play.setToolTip("Preview animated decorations")
        toolbar_bottom.addWidget(self.play)
        self.zoom = QComboBox()
        for scale in (1, 2, 3, 4):
            self.zoom.addItem(f"{scale * 100}%", scale)
        self.zoom.setCurrentIndex(2)
        self.zoom.setAccessibleName("Room zoom")
        self.zoom.currentIndexChanged.connect(self.change_zoom)
        toolbar_bottom.addWidget(self.zoom)
        toolbar_bottom.addStretch()
        toolbar_rows.addLayout(toolbar_bottom)
        root.addLayout(toolbar_rows)

        self.advanced = QDialog(self)
        self.advanced.setProperty("projectHistoryLive", project_history)
        self.advanced.setWindowTitle("Advanced interior tools — MEETC#TE")
        self.advanced.resize(640, 760)
        advanced_layout = QVBoxLayout(self.advanced)
        advanced_layout.addWidget(label("Advanced tools", "profileName"))
        advanced_layout.addWidget(label("For custom assets and precise map settings. Decorating works without these fields.", "muted", True))
        self.advanced_tabs = QTabWidget()
        advanced_layout.addWidget(self.advanced_tabs, 1)
        advanced_layout.addWidget(button("Back to decorating", self.advanced.accept, "primary"))

        split = QSplitter(Qt.Orientation.Horizontal)
        self.tabs = QTabWidget()
        self.tabs.setMinimumWidth(324)
        self.tabs.setMaximumWidth(380)
        self._build_furniture()
        self._build_surfaces()
        self._build_rooms()
        self._build_animation()
        self.tabs.currentChanged.connect(self.change_mode)
        split.addWidget(self.tabs)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(10, 0, 0, 0)
        right_layout.setSpacing(4 if embedded else 6)
        self.farmhouse_caption = label("", "hint", True)
        self.farmhouse_caption.setVisible(spouse)
        right_layout.addWidget(self.farmhouse_caption)
        self.canvas = InteriorCanvas(self.draft, root=self.stage_root)
        self.canvas.catalogue_source = self.catalog_list
        self.canvas.furniture_validator = self.checked_layout
        self.canvas.place_catalog_drop = self.place_catalog_drop
        self.canvas.room_catalogue_source = self.room_preset
        self.canvas.room_dimensions = lambda: self.room_size.currentData()
        self.canvas.room_top_edge_origin = self.raised_room_top_edge_origin
        self.canvas.room_candidate = lambda *args: self.room_candidate(*args, preview=True)
        self.canvas.place_room_drop = self.place_room_drop
        self.canvas.room_moved.connect(self.move_room)
        self.canvas.room_resize_candidate = lambda *args: self.resize_candidate(*args, preview=True)
        self.canvas.room_resized.connect(self.resize_room)
        self.canvas.corridor_candidate = lambda *args: self.hallway_candidate(*args, preview=True)
        self.canvas.corridor_drawn.connect(self.draw_hallway)
        self.canvas.partition_candidate = lambda *args: self.wall_candidate(*args, preview=True)
        self.canvas.partition_thickness = self.wall_thickness
        self.canvas.partition_drawn.connect(self.draw_partition)
        self.canvas.partition_selected.connect(self.select_partition_on_canvas)
        self.canvas.opening_candidate = lambda x, y: self.opening_at_candidate(x, y, preview=True)
        self.canvas.doorway_candidate = lambda x, y: self.checked_layout(place_doorway(self.canvas._collision_candidate(), x, y))
        self.canvas.doorway_moved.connect(self.move_doorway)
        self.canvas.spouse_stand_candidate = lambda x, y: self.standing_spot_candidate(x, y, preview=True)
        self.canvas.spouse_stand_moved.connect(self.move_standing_spot)
        self.canvas.architecture_candidate = lambda piece, x, y, placement=None: self.piece_candidate(piece, x, y, placement, preview=True)
        self.canvas.architecture_placed.connect(self.place_architecture)
        self.canvas.architecture_moved.connect(self.move_architecture)
        self.canvas.architecture_selected.connect(self.select_architecture)
        self.canvas.scale = self.zoom.currentData()
        self.canvas.tile_clicked.connect(self.click_tile)
        self.canvas.selected.connect(self.select_furniture)
        self.canvas.moved.connect(self.move_furniture)
        self.canvas.canceled.connect(self.cancel_tool)
        self.canvas.rotate_requested.connect(self.rotate_active)
        self.canvas.room_drawn.connect(self.draw_room)
        self.canvas.room_selected.connect(self.select_room_on_canvas)
        self.canvas.preview_changed.connect(self.preview_feedback)
        self.canvas_scroll = QScrollArea()
        self.canvas_scroll.setObjectName("interiorStage")
        self.canvas_scroll.setStyleSheet(
            f"QScrollArea#interiorStage {{ background: {COLORS['stage_dark']}; border: 1px solid {COLORS['canvas_frame']}; border-radius: 5px; }} "
            f"QScrollArea#interiorStage > QWidget > QWidget {{ background: {COLORS['stage_dark']}; }}"
        )
        self.canvas_stage = QWidget()
        self.canvas.setParent(self.canvas_stage)
        self.canvas_scroll.setWidget(self.canvas_stage)
        self.canvas_scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.canvas_scroll.viewport().installEventFilter(self)
        right_layout.addWidget(self.canvas_scroll, 1)
        self.coordinates = label("Drag furniture from the catalogue into the room. Drag a placed piece to move it.", "hint", True)
        right_layout.addWidget(self.coordinates)
        self.selection_bar = QFrame()
        self.selection_bar.setObjectName("card")
        self.selection_bar.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        stacked = QVBoxLayout(self.selection_bar)
        stacked.setContentsMargins(4, 3, 4, 3)
        stacked.setSpacing(3)
        self.selection_label = _ElidedLabel("Nothing selected", "hint")
        self.selection_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.rotate_button = button("Rotate ↻", self.rotate_active)
        self.duplicate_button = button("Duplicate", self.duplicate_selected)
        self.remove_button = button("Put away", self.put_away)
        self.paint_button = button("Paint…", self.paint_selected)
        self.paint_button.setAccessibleName("Paint this piece")
        self.original_button = button("Use original", self.use_original, "quiet")
        self._selection_top_row = QWidget()
        top_row = QHBoxLayout(self._selection_top_row)
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(4)
        top_row.addWidget(self.selection_label, 1)
        top_row.addWidget(self.paint_button)
        top_row.addWidget(self.original_button)
        stacked.addWidget(self._selection_top_row)
        self._selection_action_row = QWidget()
        selected = QHBoxLayout(self._selection_action_row)
        selected.setContentsMargins(0, 0, 0, 0)
        selected.setSpacing(4)
        for widget in (self.rotate_button, self.duplicate_button, self.remove_button):
            selected.addWidget(widget)
        selected.addStretch()
        stacked.addWidget(self._selection_action_row)
        self._sync_selection_bar_heights()
        right_layout.addWidget(self.selection_bar)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        root.addWidget(split, 1)
        self.status = label("", "notice", True)
        self.status.hide()
        root.addWidget(self.status)
        self.access_notice = label("", "notice", True)
        self.access_notice.hide()
        root.addWidget(self.access_notice)
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.advanced_button = button("Advanced…", self.advanced.exec, "crumbJump")
        self.advanced_button.setToolTip("Custom tilesheets, exact canvas dimensions, and tile animations.")
        bottom.addWidget(self.advanced_button)
        self.design_summary = label("", "badge")
        bottom.addWidget(self.design_summary)
        bottom.addStretch(1)
        if not embedded:
            bottom.addWidget(button("Cancel", self.reject, "quiet"))
            self.save_button = button("Apply room" if spouse else "Apply home", self.save_design, "primary")
            self.save_button.setToolTip("Apply these edits to the project draft, then use Save project in the main window.")
            bottom.addWidget(self.save_button)
        root.addLayout(bottom)
        if not embedded:
            root.addWidget(label("Editing a draft · Apply returns to Home. Save project keeps your changes on disk.", "hint", True))
        self.timer = QTimer(self)
        self.timer.setInterval(75)
        self.timer.timeout.connect(self.advance_animation)
        self.shortcuts = []
        for sequence, callback in ((QKeySequence.StandardKey.Undo, self.undo), (QKeySequence.StandardKey.Redo, self.redo)):
            if project_history:
                continue
            shortcut = QShortcut(QKeySequence(sequence), self)
            if embedded:
                shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
            self.shortcuts.append(shortcut)
        for sequence, callback in (("Delete", self.put_away), ("Backspace", self.put_away),
                                   ("R", self.rotate_active), ("D", self.duplicate_selected)):
            shortcut = QShortcut(QKeySequence(sequence), self.canvas)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(callback)
            self.shortcuts.append(shortcut)
        for sequence in ("Delete", "Backspace"):
            shortcut = QShortcut(QKeySequence(sequence), self.partition_list)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(self.remove_partition)
            self.shortcuts.append(shortcut)
        escape = QShortcut(QKeySequence("Escape"), self)
        if embedded:
            escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.activated.connect(self._handle_escape)
        self.shortcuts.append(escape)
        self.finished.connect(self._finish)
        self.refresh()
        if not restore_draft and (not self.draft.data["catalog"] or (spouse and not self.draft.data.get("spouse_context")) or (self.draft.data["kind"] == "residence"
                and self.draft.data.get("surfaces")
                and not {"door_left", "door_right"} <= self.draft.data.get("room_frame", {}).keys())):
            saved_library = self.remembered_library()
            if isinstance(saved_library, str) and saved_library:
                candidates = self.remembered_library_candidates()
                if candidates:
                    if not self.draft.data["catalog"]:
                        self.load_catalog(candidates[0])
                    elif spouse:
                        self.load_spouse_context(candidates[0])
                    else:
                        self.load_room_frame(candidates[0])
        self.schedule_fit()

    def _tab(self, title, *, advanced=False):
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(12, 14, 12, 12)
        layout.setSpacing(10)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        (self.advanced_tabs if advanced else self.tabs).addTab(scroll, title)
        return content, layout

    def _build_surfaces(self):
        _, layout = self._tab("Walls && floors")
        self.surface_welcome = QFrame()
        self.surface_welcome.setObjectName("card")
        welcome = QVBoxLayout(self.surface_welcome)
        welcome.setContentsMargins(14, 14, 14, 14)
        welcome.setSpacing(8)
        welcome.addWidget(label("Dress the walls and floors", "sectionTitle", True))
        welcome.addWidget(label("Connect your game library to browse wallpaper and flooring. Each swatch dresses the whole room.", "muted", True))
        self.surface_welcome_button = button("Connect game library…", self.connect_library, "primary")
        welcome.addWidget(self.surface_welcome_button)
        welcome.addWidget(label("One-time setup. Your artwork stays on this computer.", "hint", True))
        layout.addWidget(self.surface_welcome)
        self.surface_kind = QComboBox()
        self.surface_kind.addItem("Wallpaper", "wall")
        self.surface_kind.addItem("Flooring", "floor")
        self.surface_kind.currentIndexChanged.connect(self.refresh_surfaces)
        layout.addWidget(self.surface_kind)
        self.surface_list = QListWidget()
        self._configure_gallery(self.surface_list, "Wallpaper and flooring swatches")
        self.surface_list.currentItemChanged.connect(self.choose_surface)
        self.surface_list.itemClicked.connect(self.choose_surface)
        layout.addWidget(self.surface_list, 1)
        self.surface_empty = label("No swatches in this category yet.", "muted", True)
        layout.addWidget(self.surface_empty)
        self.surface_hint = label("Pick a finish, then click a room to apply it.", "hint", True)
        layout.addWidget(self.surface_hint)
        self.surface_all = button("Apply to every room", self.apply_surface_all)
        layout.addWidget(self.surface_all)
        layout.addStretch()
        _, custom = self._tab("Tile art", advanced=True)
        custom.addWidget(label("Use a custom tilesheet instead of the game library.", "muted", True))
        custom.addWidget(button("Choose tilesheet PNG…", self.choose_atlas))
        self.paint_atlas_button = button("Paint tilesheet…", self.paint_atlas)
        self.paint_atlas_button.setToolTip("Paint your custom tilesheet in layers, or start a new one. Game-library art is not repainted here.")
        custom.addWidget(self.paint_atlas_button)
        self.style_target = QComboBox()
        for name, key in (("Floor", "floor"), ("Wall · top", "wall_top"), ("Wall · middle", "wall_middle"), ("Wall · bottom", "wall_bottom")):
            self.style_target.addItem(name, key)
        self.style_target.currentIndexChanged.connect(self.show_style_tile)
        custom.addWidget(self.style_target)
        self.style_tile = label("Tile 0", "hint")
        custom.addWidget(self.style_tile)
        self.palette = InteriorPalette()
        self.palette.selected.connect(self.apply_tile)
        scroll = QScrollArea()
        scroll.setWidget(self.palette)
        custom.addWidget(scroll, 1)

    def _build_rooms(self):
        _, layout = self._tab("Rooms")
        self.layout_mode = QComboBox()
        self.layout_mode.addItem("Rooms & hallways", "rooms")
        self.layout_mode.addItem("Walls & openings", "walls")
        self.layout_mode.addItem("Architectural pieces", "architecture")
        self.layout_mode.setAccessibleName("Floorplan tools")
        self.layout_mode.currentIndexChanged.connect(self.change_layout_mode)
        layout.addWidget(self.layout_mode)
        self.room_list = QListWidget()
        self.room_list.setAccessibleName("Choose a room")
        self.room_list.setFixedHeight(64)
        self.room_list.currentItemChanged.connect(self.room_selection_changed)
        layout.addWidget(self.room_list)
        self.room_controls = QWidget()
        controls = QVBoxLayout(self.room_controls)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(6)
        controls.addWidget(label("Add a room", "sectionTitle"))
        self.room_name = QLineEdit("New room")
        self.room_name.setPlaceholderText("Room name")
        self.room_name.setAccessibleName("New room name")
        controls.addWidget(self.room_name)
        self.room_type = QComboBox()
        self.room_type.addItem("Ordinary", "ordinary")
        self.room_type.addItem("Raised + steps", "raised")
        self.room_type.setAccessibleName("New room type")
        self.room_type.currentIndexChanged.connect(self.change_room_type)
        room_options = QHBoxLayout()
        room_options.addWidget(self.room_type, 1)
        self.room_size = QComboBox()
        for name, dimensions in (("4 × 4 tiles", (4, 4)), ("6 × 6 tiles", (6, 6)), ("8 × 6 tiles", (8, 6))):
            self.room_size.addItem(name, dimensions)
        self.room_size.setCurrentIndex(1)
        self.room_size.setAccessibleName("New room size")
        for combo in (self.room_type, self.room_size):
            combo.setMinimumWidth(0)
            combo.setMinimumContentsLength(5)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        room_options.addWidget(self.room_size, 1)
        controls.addLayout(room_options)
        self.room_preset = RoomPreset(self)
        controls.addWidget(self.room_preset)
        self.room_size.currentIndexChanged.connect(lambda *_: self.room_preset.update())
        draw_actions = QHBoxLayout()
        self.draw_room_button = button("Draw a room…", lambda: self.set_tool("room"), "quiet")
        self.draw_room_button.setCheckable(True)
        self.draw_room_button.setProperty("toolButton", True)
        self.draw_hallway_button = button("Draw hallway", lambda: self.set_tool("corridor"), "quiet")
        self.draw_hallway_button.setCheckable(True)
        self.draw_hallway_button.setProperty("toolButton", True)
        draw_actions.addWidget(self.draw_room_button)
        draw_actions.addWidget(self.draw_hallway_button)
        controls.addLayout(draw_actions)
        self.room_optional = QCheckBox("Optional expansion")
        self.room_optional.setToolTip("Offer this room as an optional expansion players can enable in game.")
        self.room_optional.setChecked(False)
        controls.addWidget(self.room_optional)
        controls.addWidget(button("Remove selected room", self.remove_room, "quiet"))
        layout.addWidget(self.room_controls)
        self.wall_controls = QWidget()
        walls = QVBoxLayout(self.wall_controls)
        walls.setContentsMargins(0, 0, 0, 0)
        walls.addWidget(label("Interior walls", "sectionTitle"))
        walls.addWidget(label("Drag a straight wall inside a room. Leave an opening for a doorway or a wide passage.", "hint", True))
        self.wall_type = QComboBox()
        self.wall_type.addItem("Room wall", "room")
        self.wall_type.addItem("Slim divider", "slim")
        self.wall_type.setAccessibleName("Interior wall type")
        self.wall_type.setToolTip("Room walls use the game's closed-wall cutaway. Slim dividers occupy one tile.")
        self.wall_type.currentIndexChanged.connect(self.change_wall_type)
        walls.addWidget(self.wall_type)
        self.draw_wall_button = button("Draw wall", lambda: self.set_tool("partition"))
        self.draw_wall_button.setCheckable(True)
        self.draw_wall_button.setProperty("toolButton", True)
        walls.addWidget(self.draw_wall_button)
        self.partition_list = QListWidget()
        self.partition_list.setAccessibleName("Interior walls")
        self.partition_list.setMaximumHeight(160)
        self.partition_list.currentItemChanged.connect(self.partition_selection_changed)
        walls.addWidget(self.partition_list)
        opening_row = QHBoxLayout()
        opening_row.addWidget(label("Opening", "hint"))
        self.opening_width = QComboBox()
        for caption, width in (("Solid wall", 0), ("Doorway · 1 tile", 1), ("Wide · 2 tiles", 2), ("Archway · 3 tiles", 3)):
            self.opening_width.addItem(caption, width)
        self.opening_width.setCurrentIndex(1)
        self.opening_width.setAccessibleName("Wall opening width")
        self.opening_width.currentIndexChanged.connect(self.change_opening_width)
        opening_row.addWidget(self.opening_width, 1)
        walls.addLayout(opening_row)
        self.opening_button = button("Place opening", self.start_opening)
        self.opening_button.setCheckable(True)
        self.opening_button.setProperty("toolButton", True)
        walls.addWidget(self.opening_button)
        self.remove_wall_button = button("Remove selected wall", self.remove_partition, "quiet")
        walls.addWidget(self.remove_wall_button)
        self.wall_controls.hide()
        layout.addWidget(self.wall_controls)
        self.architecture_panel = ArchitecturePanel(self.stage_root, self._configure_gallery)
        self.architecture_panel.picked.connect(self.begin_architecture_placement)
        self.architecture_panel.connect_requested.connect(self.connect_library)
        self.architecture_panel.visible_pieces_changed.connect(self.architecture_filter_changed)
        self.architecture_panel.issue_selected.connect(self.review_architecture_placement)
        self.architecture_panel.hide()
        layout.addWidget(self.architecture_panel, 1)
        spouse = self.draft.data["kind"] == "spouse"
        self.layout_mode.setVisible(not spouse)
        self.room_controls.setVisible(not spouse)
        self.layout_help = label("Drag the heart to move their standing spot. Keep a clear path from the bedroom opening on the left. The surrounding farmhouse is preview only." if spouse else "Drag rooms to move. Drag selected edges to resize.", "hint", True)
        layout.addWidget(self.layout_help)
        self.entrance_button = button("Choose their standing spot" if spouse else "Move the doorway", lambda: self.set_tool("spouse_stand" if spouse else "entry"))
        self.entrance_button.setCheckable(True)
        self.entrance_button.setProperty("toolButton", True)
        layout.insertWidget(1, self.entrance_button)
        layout.addStretch()
        _, precise = self._tab("Dimensions", advanced=True)
        self.canvas_size_controls = QWidget()
        size_layout = QHBoxLayout(self.canvas_size_controls)
        self.canvas_width = _number(6, 96, self.draft.data["width"])
        self.canvas_height = _number(6, 96, self.draft.data["height"])
        size_layout.addWidget(self.canvas_width)
        size_layout.addWidget(label("×"))
        size_layout.addWidget(self.canvas_height)
        size_layout.addWidget(button("Resize canvas", self.resize_canvas))
        precise.addWidget(self.canvas_size_controls)
        self.canvas_size_controls.setVisible(not spouse)
        self.room_fields = {"x": _number(0, 95, 12), "y": _number(3, 95, 5),
                            "width": _number(2, 64, 8), "height": _number(2, 64, 8)}
        dimensions = QWidget()
        form = QFormLayout(dimensions)
        for key, widget in self.room_fields.items():
            widget.setAccessibleName("New room " + key)
            form.addRow(key.title(), widget)
        form.addRow(button("Add exact room", self.add_room))
        dimensions.setVisible(not spouse)
        precise.addWidget(dimensions)
        self.selected_x, self.selected_y = _number(), _number()
        self.move_button = button("Move selected furniture", self.move_selected)
        form = QFormLayout()
        form.addRow("Furniture X", self.selected_x)
        form.addRow("Furniture Y", self.selected_y)
        form.addRow(self.move_button)
        precise.addLayout(form)
        precise.addStretch()

    @staticmethod
    def _configure_gallery(widget, name):
        widget.setViewMode(QListView.ViewMode.IconMode)
        widget.setResizeMode(QListView.ResizeMode.Adjust)
        widget.setMovement(QListView.Movement.Static)
        widget.setIconSize(QSize(64, 64))
        widget.setGridSize(QSize(94, 112))
        widget.setItemDelegate(CatalogueTile(widget))
        widget.setWordWrap(True)
        widget.setSpacing(3)
        widget.setUniformItemSizes(True)
        widget.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        widget.setAccessibleName(name)

        widget.setObjectName("catalogueGallery")

    def _build_furniture(self):
        _, layout = self._tab("Furnish")
        self.library_welcome = QFrame()
        self.library_welcome.setObjectName("card")
        welcome = QVBoxLayout(self.library_welcome)
        welcome.setContentsMargins(14, 14, 14, 14)
        welcome.setSpacing(8)
        welcome.addWidget(label("Bring your game into the room", "sectionTitle", True))
        welcome.addWidget(label("Browse the furniture, wallpaper and floors from your own Stardew Valley and installed mods.", "muted", True))
        self.library_welcome_button = button("Connect game library…", self.connect_library, "primary")
        welcome.addWidget(self.library_welcome_button)
        welcome.addWidget(label("One-time setup. Your artwork stays on this computer.", "hint", True))
        layout.addWidget(self.library_welcome)
        self.plan_first = button("Shape the room first →", lambda: self.tabs.setCurrentIndex(2), "crumbJump")
        self.plan_first.setToolTip("Open the Rooms tab to resize, add rooms, or draw interior walls before decorating.")
        layout.addWidget(self.plan_first, 0, Qt.AlignmentFlag.AlignLeft)
        self.furnish_welcome_spacer = QWidget()
        self.furnish_welcome_spacer.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.furnish_welcome_spacer, 1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a chair, rug, lamp…")
        self.search.setAccessibleName("Search furniture")
        self.search.installEventFilter(self)
        self.search.textChanged.connect(self._on_search_changed)
        self.search.returnPressed.connect(self._flush_search)
        self.search.editingFinished.connect(self._flush_search)
        layout.addWidget(self.search)
        self.category = QComboBox()
        for name, value in (("All furniture", "all"), ("♥ Favorites", "favorites"), ("Recently used", "recent"),
                            ("Seating", "seating"), ("Tables", "tables"), ("Beds", "beds"), ("Storage", "storage"),
                            ("Rugs", "rugs"), ("Lights", "lights"), ("Windows", "windows"),
                            ("Wall decorations", "wall"), ("Other decorations", "decor")):
            self.category.addItem(name, value)
        self.category.setAccessibleName("Furniture category")
        self.category.currentIndexChanged.connect(self.refresh_catalog)
        layout.addWidget(self.category)
        self.collection = QComboBox()
        self.collection.addItem("All collections", "")
        self.collection.setAccessibleName("Furniture collection")
        self.collection.currentIndexChanged.connect(self.refresh_catalog)
        layout.addWidget(self.collection)
        self.catalog_list = FurnitureCatalogue(self)
        self._configure_gallery(self.catalog_list, "Furniture catalogue: drag a piece into the room, or click to pick it up")
        self.catalog_list.setDragEnabled(True)
        self.catalog_list.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.catalog_list.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.catalog_list.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        self.catalog_list.currentItemChanged.connect(self.choose_catalog_item)
        self.catalog_list.itemClicked.connect(self.catalog_list.pick_up)
        layout.addWidget(self.catalog_list, 1)
        self.catalog_details = label("Drag a piece into the room, or click to pick it up.", "hint", True)
        self.catalog_details.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.catalog_details)
        self.favorite_button = button("♡ Favorite", self.toggle_favorite, "quiet")
        layout.addWidget(self.favorite_button)
        _, advanced = self._tab("Furniture data", advanced=True)
        advanced.addWidget(button("Import library file…", self.choose_catalog))
        advanced.addWidget(button("Attach exported textures folder…", self.choose_texture_folder))
        advanced.addWidget(button("Add item metadata…", lambda: self.edit_definition(new=True)))
        advanced.addWidget(button("Edit selected item metadata…", self.edit_definition))
        advanced.addWidget(label("Only needed for a custom source that the connected game library cannot resolve.", "hint", True))
        advanced.addStretch()

    def _build_animation(self):
        _, layout = self._tab("Animation", advanced=True)
        layout.addWidget(label("Animate a room tile using frames from the same tilesheet.", "muted", True))
        self.animation_list = QListWidget()
        self.animation_list.setAccessibleName("Animated room tiles")
        self.animation_list.setMaximumHeight(180)
        self.animation_list.currentItemChanged.connect(self.select_animation)
        layout.addWidget(self.animation_list)
        form = QFormLayout()
        self.animation_tile = _number(0, 16383)
        self.animation_frames = QLineEdit()
        self.animation_frames.setPlaceholderText("e.g. 5, 6, 7, 6")
        self.animation_duration = _number(16, 10000, 150)
        self.animation_duration.setSuffix(" ms")
        form.addRow("Animated tile ID", self.animation_tile)
        form.addRow("Frame tile IDs", self.animation_frames)
        form.addRow("Duration per frame", self.animation_duration)
        layout.addLayout(form)
        layout.addWidget(button("Apply tile animation", self.apply_animation))
        layout.addWidget(button("Remove selected animation", self.remove_animation, "quiet"))
        layout.addWidget(label("Use Animate above to preview. Furniture preview frames are configured in that item's details; its installed mod supplies the in-game animation.", "hint", True))
        layout.addStretch()

    def set_tool(self, value):
        index = self.tool.findData(value)
        if self.tool.currentIndex() == index:
            self.change_tool()
        else:
            self.tool.setCurrentIndex(index)
        self.canvas.setFocus()

    def cancel_tool(self):
        self.canvas.clear_placement()
        room_mode = self.tabs.currentIndex() == 2 and self.draft.data["kind"] == "residence"
        architecture = room_mode and self.layout_mode.currentData() == "architecture"
        walls = room_mode and self.layout_mode.currentData() == "walls"
        self.set_tool("architecture-select" if architecture else "wall-select" if walls else "room-select" if room_mode else "select")
        self.select_furniture("")
        self.select_architecture("")
        self.preview_feedback(True, "")

    def change_layout_mode(self, *_):
        if not hasattr(self, "wall_controls"):
            return
        walls = self.layout_mode.currentData() == "walls"
        architecture = self.layout_mode.currentData() == "architecture"
        self.room_controls.setVisible(not walls and not architecture and self.draft.data["kind"] == "residence")
        self.room_list.setVisible(not walls and not architecture)
        self.wall_controls.setVisible(walls)
        self.architecture_panel.setVisible(architecture)
        self.entrance_button.setVisible(True)
        if hasattr(self, "canvas"):
            self.cancel_tool()
            self.move_tool.setText("Move pieces" if architecture else "Select walls" if walls else "Move rooms")
            self.move_tool.setToolTip("Drag a built-in piece to move it." if architecture else "Select a wall to adjust its opening." if walls else "Drag a room to move it; drag its handles to resize.")
            self.layout_help.setVisible(not walls and not architecture)
            self.update_contextual_actions()
            if walls or architecture:
                self.canvas.selected_room_id = ""
            else:
                self.room_selection_changed()
            if not walls:
                self.selected_partition = ""
                self.canvas.selected_partition_id = ""
            self.rotate_button.setVisible(not architecture)
            self.remove_button.setText("Remove" if architecture else "Put away")
            self.canvas.update()

    def set_resident_sprite(self, path=None):
        if hasattr(self, "canvas"):
            self.canvas.set_resident_sprite(path)

    def _sync_tool_buttons(self):
        if not hasattr(self, "move_tool"):
            return
        tool = self.tool.currentData()
        for widget, active in (
            (self.move_tool, tool in ("select", "room-select", "wall-select", "architecture-select")),
            (self.draw_room_button, tool == "room"),
            (self.draw_hallway_button, tool == "corridor"),
            (self.draw_wall_button, tool == "partition"),
            (self.opening_button, tool == "opening"),
            (self.entrance_button, tool in ("entry", "spouse_stand")),
        ):
            widget.blockSignals(True)
            widget.setChecked(active)
            widget.blockSignals(False)

    def _is_idle_for_escape(self):
        canvas = self.canvas
        if any((
            canvas._placement is not None,
            canvas.drag is not None,
            canvas.catalogue_drag is not None,
            canvas._pending_move is not None,
            canvas._architecture_placement is not None,
            canvas._architecture_drag is not None,
            canvas._pending_architecture_place is not None,
            canvas._pending_architecture_move is not None,
            canvas._room_start is not None,
            canvas._room_drag is not None,
            canvas._room_resize is not None,
            canvas._structure_start is not None,
            canvas._doorway_drag is not None,
            canvas._spouse_stand_drag is not None,
            canvas._room_preview is not None,
            canvas._doorway_preview is not None,
            canvas._spouse_stand_preview is not None,
            self.tool.currentData() not in ("select", "room-select", "wall-select", "architecture-select"),
            bool(self.selected_furniture),
            bool(self.selected_architecture),
            bool(self.selected_partition),
        )):
            return False
        focus = self.focusWidget()
        if focus in (self.search, self.architecture_panel.search) and focus.text():
            return False
        return True

    def _handle_escape(self):
        if not self.embedded and self._is_idle_for_escape():
            self.reject()
            return
        self.canvas.cancel_interaction()

    def show_library_button(self):
        on_furnish_welcome = self.tabs.currentIndex() == 0 and not self.draft.data["catalog"]
        on_surface_welcome = self.tabs.currentIndex() == 1 and not self.draft.data.get("surfaces")
        self.library_button.setVisible(not (on_furnish_welcome or on_surface_welcome))

    def change_mode(self, index):
        self.show_library_button()
        if not hasattr(self, "canvas"):
            return
        room_mode = index == 2 and self.draft.data["kind"] == "residence"
        wall_mode = room_mode and self.layout_mode.currentData() == "walls"
        architecture = room_mode and self.layout_mode.currentData() == "architecture"
        self.move_tool.setVisible(index == 0 or room_mode)
        self.move_tool.setText("Move pieces" if architecture else "Select walls" if wall_mode else "Move rooms" if room_mode else "Move furniture")
        self.move_tool.setToolTip("Drag a built-in piece to move it." if architecture else "Select a wall to adjust its opening." if wall_mode
                                 else "Drag a room to move it; drag its handles to resize." if room_mode
                                 else "Click an item to select it. Drag to move it.")
        self.selection_bar.setVisible(index == 0 or architecture)
        self.rotate_button.setVisible(not architecture)
        self.remove_button.setText("Remove" if architecture else "Put away")
        self.cancel_tool()
        if index == 1:
            self.coordinates.setText("Pick wallpaper or flooring, then click the room you want to change.")
        elif room_mode:
            self.preview_feedback(True, "")
        elif index == 2:
            self.coordinates.setText("Drag the heart, or use Choose their standing spot to place it with a click.")

    def update_contextual_actions(self):
        if not hasattr(self, "selection_bar"):
            return
        tool = self.tool.currentData()
        self.selection_bar.setVisible(
            (self.tabs.currentIndex() == 0 and tool in ("select", "place"))
            or tool in ("architecture-select", "architecture-place"))
        self.schedule_fit()

    def _visible_room_bounds(self):
        if self.draft.data["kind"] == "spouse":
            width, height = self.canvas.view_size
            return 0, 0, width, height
        rooms = [r for r in self.draft.data["rooms"] if r["enabled"]]
        left = min(r["x"] for r in rooms)
        top = min(r["y"] - 3 for r in rooms)
        right = max(r["x"] + r["width"] for r in rooms)
        bottom = max(r["y"] + r["height"] for r in rooms)
        exit_cell = doorway_exit(self.draft.data)
        if exit_cell is not None:
            left = min(left, exit_cell[0])
            right = max(right, exit_cell[0] + 1)
            bottom = max(bottom, exit_cell[1] + 1)
        if self.draft.data.get("room_frame"):
            canvas_w, canvas_h = self.canvas.view_size
            left = max(0, left - 1)
            top = max(0, top - 1)
            right = min(canvas_w, right + 1)
            if exit_cell is not None:
                left = max(0, min(left, exit_cell[0] - 1))
                right = min(canvas_w, max(right, exit_cell[0] + 2))
            bottom = min(canvas_h, bottom)
        return left, top, right, bottom

    def _scroll_available_size(self):
        contents = self.canvas_scroll.contentsRect().size()
        if contents.width() > 0 and contents.height() > 0:
            return contents.width(), contents.height()
        viewport = self.canvas_scroll.viewport()
        return max(0, viewport.width()), max(0, viewport.height())

    def center_room(self):
        if not hasattr(self, "canvas_scroll"):
            return
        left, top, right, bottom = self._visible_room_bounds()
        cell = self.canvas.scale * 16
        cw, ch = self.canvas.width(), self.canvas.height()
        rx0, ry0 = left * cell, top * cell
        rx1, ry1 = right * cell, bottom * cell
        avail_w, avail_h = self._scroll_available_size()

        spouse = self.draft.data["kind"] == "spouse"
        border_pad = 0 if (spouse or self.draft.data.get("room_frame")) else 2 * self.canvas.scale
        tight_x0, tight_x1 = max(0, rx0 - border_pad), min(cw, rx1 + border_pad)
        tight_y0, tight_y1 = max(0, ry0 - border_pad), min(ch, ry1 + border_pad)
        tight_w, tight_h = tight_x1 - tight_x0, tight_y1 - tight_y0
        cx, cy = (tight_x0 + tight_x1) / 2, (tight_y0 + tight_y1) / 2

        hbar = self.canvas_scroll.horizontalScrollBar()
        vbar = self.canvas_scroll.verticalScrollBar()
        sb_w = max(0, vbar.sizeHint().width())
        sb_h = max(0, hbar.sizeHint().height())

        need_h = tight_w > avail_w
        need_v = tight_h > avail_h
        if need_v and not need_h and tight_w > avail_w - sb_w:
            need_h = True
        if need_h and not need_v and tight_h > avail_h - sb_h:
            need_v = True
        vis_w = max(0, avail_w - (sb_w if need_v else 0))
        vis_h = max(0, avail_h - (sb_h if need_h else 0))

        full_canvas_scroll = not self._auto_fit and self.tabs.currentIndex() == 2 and not spouse
        scroll_pad = 0 if spouse else (cell if self.tabs.currentIndex() == 2 else cell // 2)
        if need_h:
            span_x0 = 0 if full_canvas_scroll else max(0, rx0 - scroll_pad)
            span_x1 = cw if full_canvas_scroll else min(cw, rx1 + scroll_pad)
            stage_w = max(vis_w + 1, span_x1 - span_x0)
            ox = -span_x0
        else:
            stage_w = vis_w
            ox = max(-tight_x0, min(vis_w - tight_x1, int(vis_w / 2 - cx)))

        if need_v:
            span_y0 = 0 if full_canvas_scroll else max(0, ry0 - scroll_pad)
            span_y1 = ch if full_canvas_scroll else min(ch, ry1 + scroll_pad)
            stage_h = max(vis_h + 1, span_y1 - span_y0)
            oy = -span_y0
        else:
            stage_h = vis_h
            oy = max(-tight_y0, min(vis_h - tight_y1, int(vis_h / 2 - cy)))

        self.canvas.move(ox, oy)
        self.canvas_stage.setFixedSize(stage_w, stage_h)
        hbar.setValue(round(ox + cx - vis_w / 2) if need_h else 0)
        vbar.setValue(round(oy + cy - vis_h / 2) if need_v else 0)

    def fit_room(self):
        if not hasattr(self, "canvas_scroll"):
            return
        left, top, right, bottom = self._visible_room_bounds()
        pad = 0 if self.draft.data.get("room_frame") else 1
        width = right - left + pad
        height = bottom - top + pad
        avail_w, avail_h = self._scroll_available_size()
        scale = max(1, min(4, avail_w // (width * 16), avail_h // (height * 16)))
        self._auto_fit = True
        self._fitting = True
        self.zoom.setCurrentIndex(self.zoom.findData(scale))
        self._fitting = False
        self.center_room()

    def _sync_selection_bar_heights(self):
        row_height = max(widget.sizeHint().height() for widget in (
            self.rotate_button, self.duplicate_button, self.remove_button,
            self.paint_button, self.original_button,
        ))
        self._selection_top_row.setMinimumHeight(row_height)
        self._selection_action_row.setMinimumHeight(row_height)
        self.selection_bar.setMinimumHeight(self.selection_bar.sizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.schedule_fit()

    def hideEvent(self, event):
        if self.timer.isActive():
            self._playing_base = self.elapsed_ms
            self.timer.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_selection_bar_heights()
        if not self._disposed and self.play.isChecked() and not self.timer.isActive():
            self._playing_base = self.elapsed_ms
            self._started = time.monotonic()
            self.timer.start()
        self.schedule_fit()

    def eventFilter(self, watched, event):
        if hasattr(self, "search") and watched is self.search and event.type() == QEvent.Type.KeyPress:
            self._interactive_search = True
        if (hasattr(self, "canvas_scroll") and watched is self.canvas_scroll.viewport()
                and event.type() == QEvent.Type.Resize):
            self.schedule_fit()
        return super().eventFilter(watched, event)

    def _on_search_changed(self, *_):
        if self._interactive_search:
            self._interactive_search = False
            self._search_timer.start()
        else:
            self._search_timer.stop()
            self.refresh_catalog()

    def _flush_search(self):
        if self._search_timer.isActive():
            self._search_timer.stop()
            self.refresh_catalog()

    def schedule_fit(self):
        """Wait for the visible viewport after layout changes, preserving manual zoom."""
        if (not self._disposed and getattr(self, "_auto_fit", False) and not self._fitting
                and hasattr(self, "canvas_scroll") and not self._fit_timer.isActive()):
            self._fit_timer.start(0)

    def _fit_visible_room(self):
        if self.isVisible() and self._auto_fit:
            self.fit_room()

    def preview_feedback(self, valid, message):
        if message:
            self.coordinates.setText(message)
        elif self.canvas.catalogue_drag:
            self.coordinates.setText("Release to place · Esc to cancel")
        elif self.tool.currentData() == "place":
            self.coordinates.setText("Click to place · Right-click or R to rotate · Esc to stop")
        elif self.tool.currentData() == "room":
            self.coordinates.setText("Draw above a lower room, leaving four tiles for steps and landings. Release to build both." if self.room_type.currentData() == "raised"
                                     else "Drag out a room beside an existing room. Release to build it.")
        elif self.tool.currentData() == "wall-select":
            self.coordinates.setText("Select a wall to adjust its opening · Delete to remove · Esc to cancel")
        elif self.tool.currentData() == "room-select":
            self.coordinates.setText("Drag rooms to move · Drag selected edges to resize · Esc to cancel")
        elif self.tool.currentData() == "corridor":
            self.coordinates.setText("Drag a narrow hallway from a room edge · Esc to cancel")
        elif self.tool.currentData() == "partition":
            self.coordinates.setText("Drag a horizontal or vertical wall inside a room · Esc to cancel")
        elif self.tool.currentData() == "opening":
            self.coordinates.setText("Click a wall to position its opening · Esc to cancel")
        elif self.tool.currentData() == "architecture-place":
            self.coordinates.setText("Click to place the piece · Esc to cancel")
        elif self.tool.currentData() == "architecture-select":
            self.coordinates.setText("Click to select · Drag to move · D to duplicate · Delete to remove")
        elif self.tool.currentData() == "entry":
            self.coordinates.setText("Choose a clear spot along the lower outside wall · Esc to cancel")
        elif self.tool.currentData() == "spouse_stand":
            self.coordinates.setText("Drag the heart or click a clear floor tile · Keep a path from the left opening · Esc to cancel")
        elif self.tool.currentData() == "select" and self.draft.data["kind"] == "spouse" and self.tabs.currentIndex() == 2:
            self.coordinates.setText("Drag the heart to move their standing spot.")
        elif self.tool.currentData() == "select":
            self.coordinates.setText("Click to select · Drag to move · R to rotate · Delete to put away")

    def connect_library(self):
        from meetcute_core.interior_furniture import discover_furniture_libraries
        saved = self.remembered_library()
        from .game_connection import game_connection
        cp = self.settings.value("localGame/contentPatcherExportFolder", "")
        roots = [value for value in (cp, game_connection().folder()) if isinstance(value, str) and value]
        candidates = (self.remembered_library_candidates() if saved
                      else discover_furniture_libraries(roots))
        if candidates and self.load_catalog(candidates[0]):
            return
        message = (self.status.text() if candidates else
                   "The connected library is unavailable. Choose its new location, or connect another library." if saved else "")
        self.change_library(message=message)

    def remembered_library(self):
        source = self.settings.value("interiors/librarySource", "")
        if not isinstance(source, str) or not source:
            source = self.settings.value("interiors/libraryFolder", "")
        return source if isinstance(source, str) else ""

    def remembered_library_candidates(self):
        source = self.settings.value("interiors/librarySource", "")
        if isinstance(source, str) and source:
            path = Path(source).expanduser()
            return [path] if path.is_file() else []
        from meetcute_core.interior_furniture import discover_furniture_libraries
        saved = self.remembered_library()
        return discover_furniture_libraries([saved], include_standard_paths=False) if saved else []

    def change_library(self, checked=False, *, message=""):
        from meetcute_core.interior_furniture import resolve_furniture_library
        saved = self.settings.value("interiors/libraryFolder", "")
        setup = QDialog(self)
        setup.setWindowTitle("Connect your Stardew Valley library")
        setup.resize(540, 440)
        layout = QVBoxLayout(setup)
        layout.setSpacing(16)
        layout.addWidget(label("Your furniture. Your installed mods.", "profileName", True))
        layout.addWidget(label("Connect once, then decorate by picking pictures from the catalogue.", "muted", True))
        for text in ("1. Install MEETC#TE Interiors alongside SMAPI and Content Patcher.",
                     "2. Open a save in Stardew Valley. The companion prepares your furniture and finishes automatically.",
                     "3. Choose your Stardew Valley folder here."):
            layout.addWidget(label(text, wrap=True))
        layout.addWidget(button("Library setup guide…", self.show_library_guide, "quiet"))
        if self.remembered_library():
            layout.addWidget(label("Connected source: " + self.remembered_library(), "hint", True))
        feedback = label(message, "notice", True)
        feedback.setVisible(bool(message))
        layout.addWidget(feedback)
        def choose_folder():
            from .game_connection import game_connection
            start = saved if isinstance(saved, str) and saved else game_connection().folder()
            directory = QFileDialog.getExistingDirectory(setup, "Choose Stardew Valley, Mods, or a MEETC#TE library folder", start)
            if not directory:
                return
            try:
                source = resolve_furniture_library(directory)
                if not source:
                    raise ValueError("No prepared library yet. Open a save with MEETC#TE Interiors installed, then choose this folder again.")
                if self.load_catalog(source):
                    self.settings.setValue("interiors/libraryFolder", directory)
                    setup.accept()
                else:
                    feedback.setText(self.status.text())
                    feedback.show()
            except (ValueError, OSError) as exc:
                feedback.setText(str(exc))
                feedback.show()
        layout.addWidget(button("Choose game folder…", choose_folder, "primary"))
        def choose_file():
            path, _ = QFileDialog.getOpenFileName(setup, "Choose a prepared MEETC#TE library", "", "Library (*.json)")
            if not path:
                return
            if self.load_catalog(path):
                self.settings.setValue("interiors/libraryFolder", str(Path(path).parent))
                setup.accept()
            else:
                feedback.setText(self.status.text())
                feedback.show()
        layout.addWidget(button("I already have a library file…", choose_file, "quiet"))
        layout.addWidget(button("Keep planning the room", setup.reject, "quiet"))
        setup.exec()
        setup.deleteLater()

    def show_library_guide(self):
        guide = QDialog(self)
        guide.setWindowTitle("Game library setup — MEETC#TE")
        guide.resize(620, 540)
        layout = QVBoxLayout(guide)
        layout.addWidget(label("Connect your local game artwork", "profileName", True))
        for text in (
            f"MEETC#TE Interiors {INTERIORS_MIN_VERSION}+ is a separate SMAPI companion. This app includes its source, not a prebuilt companion. You need Stardew Valley {INTERIORS_MIN_GAME_VERSION} or newer, SMAPI {INTERIORS_MIN_SMAPI_VERSION} or newer, and Content Patcher.",
            "1. From the MEETC#TE source folder, build the companion with the .NET SDK on a machine with Stardew Valley and SMAPI installed. Use the command below with your game folder.",
            "2. Put its built DLL and manifest together in a MEETC#TE Interiors folder inside your game's Mods folder. Keep your exported NPC pack alongside it.",
            "3. Launch the game through SMAPI and load a save. The companion creates cache/library/library.json in its mod folder.",
            "4. Return here and choose your game folder, Mods folder, or the prepared library file. After changing game mods, load a save again and use Refresh game library.",
            "Refresh uses your connected source. Change library lets you choose another installation or snapshot. Your game artwork remains local.",
        ):
            layout.addWidget(label(text, wrap=True))
        command = QLineEdit('dotnet build runtime/MeetCute.Interiors/MeetCute.Interiors.csproj -c Release -p:GamePath="/path/to/Stardew Valley/game-folder"')
        command.setReadOnly(True)
        command.setAccessibleName("Companion build command; copy and replace the game path")
        command.setCursorPosition(0)
        layout.addWidget(command)
        layout.addStretch()
        layout.addWidget(button("Back to library setup", guide.accept, "primary"))
        guide.exec()
        guide.deleteLater()

    def _selected_room(self):
        selected = self.room_list.currentItem()
        identity = selected.data(Qt.ItemDataRole.UserRole) if selected else None
        fallback = next(room for room in self.draft.data["rooms"] if room.get("kind") != "stairway")
        return next((r for r in self.draft.data["rooms"] if r["id"] == identity), fallback)

    def change_room_type(self, *_):
        raised = self.room_type.currentData() == "raised"
        self.room_preset.setToolTip("Drag above a lower room, leaving four tiles for steps and landings. Connect the native game library first." if raised
                                   else "Drag this room onto the canvas, beside an existing room.")
        self.room_preset.update()
        self.layout_help.setText("Place the raised room above a lower room, leaving four tiles for steps and landings. Connect your native game library first. The room and steps are built together." if raised
                                 else "Drag rooms to move. Drag selected edges to resize.")
        if hasattr(self, "canvas"):
            self.canvas.clear_room_interaction()
            if self.tabs.currentIndex() == 2 and self.layout_mode.currentData() == "rooms":
                self.set_tool("room-select")
                self.preview_feedback(True, "")

    def select_room_on_canvas(self, identity):
        room = next((room for room in self.draft.data["rooms"] if room["id"] == identity), None)
        if room is not None and room.get("kind") == "stairway":
            identity = room.get("upper_room_id", "")
        if identity:
            self.layout_mode.setCurrentIndex(0)
            self.selected_partition = ""
            self.canvas.selected_partition_id = ""
        for row in range(self.room_list.count()):
            if self.room_list.item(row).data(Qt.ItemDataRole.UserRole) == identity:
                self.room_list.setCurrentRow(row)
                break

    def room_selection_changed(self, *_):
        if hasattr(self, "canvas") and self.draft.data["kind"] == "spouse":
            self.canvas.selected_room_id = ""
            self.canvas.update()
            return
        if (hasattr(self, "canvas") and self.tabs.currentIndex() == 2 and not self._refreshing
                and self.layout_mode.currentData() == "rooms"):
            room = self._selected_room()
            self.canvas.selected_room_id = room["id"]
            self.canvas.selected_partition_id = ""
            self.canvas.set_room_preview(None)
            self.canvas.update()

    def _preview_data(self, preview):
        return self.canvas._collision_candidate() if preview else self.draft.data

    def _candidate_offsets(self, candidate, *, resizing=None):
        offsets = deepcopy(self._room_offsets)
        before = {r["id"]: r for r in self.draft.data["rooms"]}
        for room in candidate["rooms"]:
            previous = before.get(room["id"])
            if previous is None or room["id"] == resizing:
                continue
            dx, dy = room["x"] - previous["x"], room["y"] - previous["y"]
            if dx or dy:
                old = offsets.get(room["id"], (0, 0))
                offsets[room["id"]] = [old[0] + dx, old[1] + dy]
        return offsets

    def checked_layout(self, candidate, offsets=None):
        validate_architecture_rules(candidate, before=self.draft.data)
        validate_spouse_access(candidate, before=self.draft.data)
        if self.validate_layout is not None:
            self.validate_layout(candidate, self._room_offsets if offsets is None else offsets)
        return candidate

    def apply_layout(self, candidate, *, resizing=None):
        offsets = self._candidate_offsets(candidate, resizing=resizing)
        self.checked_layout(candidate, offsets)
        changed = self.draft.apply(candidate)
        if changed:
            self._room_offsets = offsets
        return changed

    def room_candidate(self, identity, x, y, width, height, *, preview=False, snap=True):
        if identity is None and self.room_type.currentData() == "raised":
            from meetcute_core.interior_levels import raised_room_candidate
            candidate = raised_room_candidate(self._preview_data(preview), x, y, width, height,
                                   name=self.room_name.text().strip() or "Raised room",
                                   optional=self.room_optional.isChecked(), allow_rebase=self.allow_rebase)
        else:
            candidate = room_edit_candidate(self._preview_data(preview), room_id=identity or None,
                                   x=x, y=y, width=width, height=height,
                                   name=self.room_name.text().strip() or "New room",
                                   optional=self.room_optional.isChecked(),
                                   allow_rebase=self.allow_rebase, snap=snap)
        return self.checked_layout(candidate, self._candidate_offsets(candidate))

    def raised_room_top_edge_origin(self, x, width, height):
        if self.room_type.currentData() != "raised" or not self.allow_rebase:
            return None
        from meetcute_core.interior_levels import STAIRWAY_HEIGHT
        lower = min((room for room in self.draft.data["rooms"] if room["enabled"]
                     and not room.get("level", 0) and room.get("kind") != "stairway"
                     and min(x+width, room["x"]+room["width"])-max(x, room["x"]) >= 2),
                    key=lambda room: room["y"], default=None)
        if lower is not None and lower["y"]-STAIRWAY_HEIGHT-height < 0:
            return x, lower["y"]-STAIRWAY_HEIGHT-height
        return None

    def resize_candidate(self, identity, x, y, width, height, *, preview=False):
        candidate = resize_room_candidate(self._preview_data(preview), identity, x, y, width, height)
        return self.checked_layout(candidate)

    def resize_room(self, identity, x, y, width, height):
        changed = self.run_change(lambda: self.apply_layout(
            self.resize_candidate(identity, x, y, width, height), resizing=identity))
        if changed:
            self.select_room_on_canvas(identity)
        return bool(changed)

    def hallway_candidate(self, x, y, width, height, *, preview=False):
        candidate = corridor_candidate(self._preview_data(preview), x, y, width, height,
                                       allow_rebase=self.allow_rebase)
        return self.checked_layout(candidate, self._candidate_offsets(candidate))

    def draw_hallway(self, x, y, width, height):
        candidate = None
        def change():
            nonlocal candidate
            candidate = self.hallway_candidate(x, y, width, height)
            return self.apply_layout(candidate)
        changed = self.run_change(change)
        if changed:
            self.select_room_on_canvas(candidate["rooms"][-1]["id"])
            self.set_tool("room-select")
        return bool(changed)

    def wall_thickness(self, axis):
        return native_partition_thickness(axis) if self.wall_type.currentData() == "room" else 1

    def wall_candidate(self, axis, x, y, length, *, preview=False):
        thickness = self.wall_thickness(axis)
        _, _, width, height = partition_rectangle(
            {"axis": axis, "x": x, "y": y, "length": length, "thickness": thickness})
        room = next((r for r in self.draft.data["rooms"] if r["enabled"]
                     and r["x"] <= x and r["y"] <= y
                     and x+width <= r["x"]+r["width"] and y+height <= r["y"]+r["height"]), None)
        if room is None:
            raise ValueError("Draw each wall inside one room, including its edges.")
        candidate = partition_candidate(self._preview_data(preview), room["id"], axis, x, y, length,
                                        opening_width=self.opening_width.currentData(), thickness=thickness)
        return self.checked_layout(candidate)

    def draw_partition(self, axis, x, y, length):
        candidate = None
        def change():
            nonlocal candidate
            candidate = self.wall_candidate(axis, x, y, length)
            return self.apply_layout(candidate)
        changed = self.run_change(change)
        if changed:
            self.select_partition_on_canvas(candidate["partitions"][-1]["id"])
            self.set_tool("wall-select")
        return bool(changed)

    def _partition_at(self, x, y):
        return self.canvas._partition_at(x, y)

    def opening_at_candidate(self, x, y, *, preview=False):
        wall = self._partition_at(x, y)
        if wall is None:
            raise ValueError("Choose a point on an interior wall.")
        width = max(1, self.opening_width.currentData())
        offset = (x-wall["x"] if wall["axis"] == "horizontal" else y-wall["y"]) - width // 2
        return self.checked_layout(opening_candidate(self._preview_data(preview), wall["id"], offset, width))

    def select_partition_on_canvas(self, identity):
        self.selected_partition = identity
        if not identity:
            self.partition_list.setCurrentRow(-1)
            self.canvas.selected_partition_id = ""
            return
        self.layout_mode.setCurrentIndex(1)
        for row in range(self.partition_list.count()):
            if self.partition_list.item(row).data(Qt.ItemDataRole.UserRole) == identity:
                self.partition_list.setCurrentRow(row)
                break
        self.partition_selection_changed()

    def partition_selection_changed(self, *_):
        if self._refreshing:
            return
        item = self.partition_list.currentItem()
        self.selected_partition = item.data(Qt.ItemDataRole.UserRole) if item else ""
        wall = next((p for p in self.draft.data.get("partitions", []) if p["id"] == self.selected_partition), None)
        self.remove_wall_button.setEnabled(wall is not None)
        self.opening_button.setEnabled(wall is not None)
        if wall is not None:
            self.wall_type.blockSignals(True)
            self.wall_type.setCurrentIndex(self.wall_type.findData("room" if wall.get("thickness", 1) > 1 else "slim"))
            self.wall_type.blockSignals(False)
            width = wall.get("openings", [{}])[0].get("width", 0) if wall.get("openings") else 0
            self.opening_width.blockSignals(True)
            self.opening_width.setCurrentIndex(self.opening_width.findData(width))
            self.opening_width.blockSignals(False)
        if hasattr(self, "canvas"):
            self.canvas.selected_partition_id = self.selected_partition
            if wall:
                self.canvas.selected_room_id = ""
            self.canvas.update()

    def change_wall_type(self, *_):
        if self._refreshing:
            return
        if hasattr(self, "canvas"):
            self.canvas.clear_room_interaction()
        wall = next((p for p in self.draft.data.get("partitions", []) if p["id"] == self.selected_partition), None)
        if wall is None:
            return
        thickness = self.wall_thickness(wall["axis"])
        if thickness == wall.get("thickness", 1):
            return
        changed = self.run_change(lambda: self.apply_layout(self.checked_layout(partition_candidate(
            self.draft.data, wall["room_id"], wall["axis"], wall["x"], wall["y"], wall["length"],
            openings=wall["openings"], partition_id=wall["id"], thickness=thickness))))
        if not changed:
            self.partition_selection_changed()

    def change_opening_width(self, *_):
        if hasattr(self, "canvas"):
            self.canvas._room_edit_key = None
        if self._refreshing:
            return
        wall = next((p for p in self.draft.data.get("partitions", []) if p["id"] == self.selected_partition), None)
        if wall is None:
            return
        width = self.opening_width.currentData()
        previous = wall.get("openings", [])
        center = (previous[0]["offset"] + previous[0]["width"] / 2) if previous else wall["length"] / 2
        offset = max(0, min(wall["length"]-width, int(center - width/2)))
        changed = self.run_change(lambda: self.apply_layout(self.checked_layout(
            opening_candidate(self.draft.data, wall["id"], offset, width))))
        if not changed:
            self.partition_selection_changed()

    def remove_partition(self):
        if self.selected_partition:
            self.run_change(lambda: self.apply_layout(remove_partition_candidate(self.draft.data, self.selected_partition)))

    def start_opening(self):
        if self.opening_width.currentData() == 0:
            self.opening_width.blockSignals(True)
            self.opening_width.setCurrentIndex(self.opening_width.findData(1))
            self.opening_width.blockSignals(False)
        if hasattr(self, "canvas"):
            self.canvas._room_edit_key = None
        self.set_tool("opening")

    def place_room_drop(self, x, y, width, height):
        candidate = None
        def change():
            nonlocal candidate
            candidate = self.room_candidate(None, x, y, width, height)
            return self.apply_layout(candidate)
        changed = self.run_change(change)
        if changed:
            self.select_room_on_canvas(next(room["id"] for room in reversed(candidate["rooms"])
                                            if room.get("kind") != "stairway"))
            self.set_tool("room-select")
            self.center_room()
        return bool(changed)

    def move_room(self, identity, x, y):
        room = next((room for room in self.draft.data["rooms"] if room["id"] == identity), None)
        if room is None:
            return False
        changed = self.run_change(lambda: self.apply_layout(
            self.room_candidate(identity, x, y, room["width"], room["height"])))
        if changed:
            self.select_room_on_canvas(identity)
        return bool(changed)

    def draw_room(self, x, y, width, height):
        if self.draft.data["kind"] != "spouse":
            self.place_room_drop(x, y, width, height)

    def refresh_surfaces(self):
        if not hasattr(self, "surface_list"):
            return
        all_surfaces = self.draft.data.get("surfaces", [])
        has_library_surfaces = bool(all_surfaces)
        self.surface_welcome.setVisible(not has_library_surfaces)
        for widget in (self.surface_kind, self.surface_list, self.surface_hint, self.surface_all):
            widget.setVisible(has_library_surfaces)
        kind = self.surface_kind.currentData()
        surfaces = [d for d in all_surfaces if d["kind"] == kind]
        asset = self.draft.data["atlas"].get("asset")
        columns = self.draft.data["atlas"]["columns"]
        signature = (repr(surfaces), asset, columns, kind)
        if signature == self._surface_signature:
            self.surface_empty.setVisible(has_library_surfaces and not surfaces)
            return
        self._surface_signature = signature
        if self.selected_surface not in {s["id"] for s in surfaces}:
            self.selected_surface = ""
            if hasattr(self, "canvas") and self.tool.currentData() == "surface":
                self.cancel_tool()
        self.surface_list.blockSignals(True)
        self.surface_list.clear()
        sheet = None
        for surface in surfaces:
            cache_key = (asset, columns, surface["id"], tuple(surface["tiles"]), surface["width"], surface["height"])
            icon = self._surface_icon_cache.get(cache_key)
            if icon is None:
                if sheet is None:
                    sheet = QPixmap(str(asset_path(asset, self.stage_root))) if asset else QPixmap()
                swatch = QPixmap(surface["width"] * 16, surface["height"] * 16)
                swatch.fill(Qt.GlobalColor.transparent)
                painter = QPainter(swatch)
                if columns and not sheet.isNull():
                    for index, tile in enumerate(surface["tiles"]):
                        painter.drawPixmap(index % surface["width"] * 16, index // surface["width"] * 16, sheet, tile % columns * 16, tile // columns * 16, 16, 16)
                painter.end()
                icon = QIcon(swatch.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation))
                _cache_put(self._surface_icon_cache, cache_key, icon)
            item = QListWidgetItem(icon, surface["name"])
            item.setData(Qt.ItemDataRole.UserRole, surface["id"])
            self.surface_list.addItem(item)
            if surface["id"] == self.selected_surface:
                self.surface_list.setCurrentItem(item)
        self.surface_list.blockSignals(False)
        self.surface_empty.setVisible(has_library_surfaces and not surfaces)
        self.surface_all.setEnabled(bool(self.selected_surface))

    def choose_surface(self, item, previous=None):
        self.selected_surface = item.data(Qt.ItemDataRole.UserRole) if item else ""
        self.surface_all.setEnabled(bool(item))
        if item:
            self.canvas.clear_placement()
            self.set_tool("surface")
            self.coordinates.setText("Click a room to apply " + item.text() + ". Undo is always available.")

    def apply_surface_all(self):
        if self.selected_surface:
            from meetcute_core.interior_surface_design import apply_surface
            self.run_change(lambda: self.draft.apply(apply_surface(self.draft.data, self.selected_surface)))

    def toggle_favorite(self):
        if not self.selected_catalog:
            return
        if self.selected_catalog in self.favorites:
            self.favorites.remove(self.selected_catalog)
        else:
            self.favorites.add(self.selected_catalog)
        self.settings.setValue("interiors/favorites", sorted(self.favorites))
        self.refresh_catalog()

    def begin_catalog_placement(self, item):
        self.choose_catalog_item(item)
        definition = next((d for d in self.draft.data["catalog"] if d["id"] == self.selected_catalog), None)
        if not definition:
            return
        if not definition.get("footprint"):
            self.notice("This item's size was not supplied. Refresh the connected game library, or set it in Advanced.")
            return
        self.placement_rotation = 0
        self.canvas.set_placement(definition, 0, self.stage_root)
        self.set_tool("place")
        self.select_furniture("")
        self.coordinates.setText("Click to place · Right-click or R to rotate · Esc to stop")
        self.rotate_button.setEnabled(definition["rotations"] > 1)
        self.selection_label.setText("Placing " + definition["name"])

    def rotate_active(self):
        if self.tool.currentData().startswith("architecture-"):
            return
        if self.tool.currentData() == "place":
            definition = next((d for d in self.draft.data["catalog"] if d["id"] == self.selected_catalog), None)
            if definition:
                self.placement_rotation = (self.placement_rotation + 1) % definition["rotations"]
                self.canvas.set_placement(definition, self.placement_rotation, self.stage_root)
        else:
            self.rotate_selected()

    def put_away(self):
        if self.tool.currentData() == "architecture-place":
            self.cancel_tool()
        elif self.tool.currentData() == "architecture-select":
            item = next((p for p in self.draft.data.get("architecture", []) if p["id"] == self.selected_architecture), None)
            if item and not self._connected_steps(item):
                self.run_change(lambda: self.apply_layout(remove_architecture_candidate(self.draft.data, self.selected_architecture)))
        elif self.tabs.currentIndex() == 2 and self.selected_partition:
            self.remove_partition()
        elif self.tool.currentData() == "place":
            self.cancel_tool()
        else:
            self.remove_selected()

    def duplicate_selected(self):
        if self.tool.currentData().startswith("architecture-"):
            item = next((p for p in self.draft.data.get("architecture", []) if p["id"] == self.selected_architecture), None)
            if item and not self._connected_steps(item):
                self.begin_architecture_placement(item["piece_id"])
            return
        item = next((d for d in self.draft.data["furniture"] if d["id"] == self.selected_furniture), None)
        if item:
            definition = next((d for d in self.draft.data["catalog"] if d["id"] == item["item_id"]), None)
            if definition is None:
                return
            self.selected_catalog = item["item_id"]
            self.placement_rotation = item["rotation"]
            self.canvas.set_placement(definition, self.placement_rotation, self.stage_root)
            self.select_furniture("")
            self.set_tool("place")
            self.selection_label.setText("Placing a copy of " + definition["name"])
            self.rotate_button.setEnabled(definition["rotations"] > 1)

    def notice(self, message, *, tone="error"):
        text = str(message)
        self.status.setText(text)
        _set_tone(self.status, tone if text else "")
        self.status.setVisible(bool(text))

    def run_change(self, callback, *, remember=True):
        try:
            previous = self.draft.data
            previous_offsets = deepcopy(self._room_offsets)
            result = callback()
            if remember and self.draft.data is not previous:
                self._offsets_undo.append(previous_offsets)
                del self._offsets_undo[:-50]
                self._offsets_redo.clear()
            self.notice("")
            self.refresh()
            return result
        except (ValueError, OSError, TypeError) as exc:
            self.notice(str(exc))
            return None

    def refresh(self):
        self._refreshing = True
        access_issues = spouse_access_issues(self.draft.data)
        self.access_notice.setText(access_issues[0]["message"] if access_issues else "")
        _set_tone(self.access_notice, "error" if access_issues else "")
        self.access_notice.setVisible(bool(access_issues))
        self.farmhouse_caption.setText(
            "Farmhouse surroundings · preview only" if self.draft.data.get("spouse_context")
            else "Simplified farmhouse outline · this library has no surrounding farmhouse artwork")
        self.canvas_width.setValue(self.draft.data["width"])
        self.canvas_height.setValue(self.draft.data["height"])
        previous_room = self.room_list.currentItem().data(Qt.ItemDataRole.UserRole) if self.room_list.currentItem() else None
        self.room_list.clear()
        for room in self.draft.data["rooms"]:
            if room.get("kind") == "stairway":
                continue
            item = QListWidgetItem(f"{room['name']} · {room['width']} × {room['height']}"
                                   + (" · raised" if room.get("level", 0) else "")
                                   + (" · optional" if room.get("optional") else ""))
            item.setData(Qt.ItemDataRole.UserRole, room["id"])
            self.room_list.addItem(item)
            if room["id"] == previous_room:
                self.room_list.setCurrentItem(item)
        self.room_list.setFixedHeight(min(96, max(48, self.room_list.count() * 26 + 8)))
        self.partition_list.clear()
        rooms = {r["id"]: r for r in self.draft.data["rooms"]}
        for wall in self.draft.data.get("partitions", []):
            name = rooms[wall["room_id"]]["name"]
            kind = "Room wall" if wall.get("thickness", 1) > 1 else "Slim divider"
            item = QListWidgetItem(f"{name} · {kind} · {wall['axis'].title()} · {wall['length']} tiles")
            item.setData(Qt.ItemDataRole.UserRole, wall["id"])
            self.partition_list.addItem(item)
            if wall["id"] == self.selected_partition:
                self.partition_list.setCurrentItem(item)
        self.animation_list.clear()
        for animation in self.draft.data["animations"]:
            item = QListWidgetItem(f"Tile {animation['tile_id']} · {len(animation['frames'])} frames")
            item.setData(Qt.ItemDataRole.UserRole, animation["tile_id"])
            self.animation_list.addItem(item)
        atlas = self.draft.data["atlas"]
        self.palette.load(atlas, self.stage_root)
        self.artwork_status.setText(("Furniture connected. Choose finishes, or add custom tile art in Advanced." if self.draft.data["catalog"] else "Plan the room now. Connect your game to start decorating.") if not atlas.get("asset") else "Pick a piece. Make it their place.")
        self.library_button.setText("Refresh game library…" if self.draft.data["catalog"] else "Connect game library…")
        self.show_library_button()
        self.change_library_button.setVisible(bool(self.draft.data["catalog"] or self.remembered_library()))
        self.library_welcome.setVisible(not self.draft.data["catalog"])
        self.plan_first.setVisible(not self.draft.data["catalog"])
        self.furnish_welcome_spacer.setVisible(not self.draft.data["catalog"])
        for widget in (self.search, self.category, self.catalog_list, self.catalog_details, self.favorite_button):
            widget.setVisible(bool(self.draft.data["catalog"]))
        room_count = sum(room.get("kind") != "stairway" for room in self.draft.data["rooms"])
        summary = f"{room_count} room{'s' if room_count != 1 else ''} · {len(self.draft.data['furniture'])} pieces of furniture"
        if self.draft.data.get("architecture"):
            summary += f" · {len(self.draft.data['architecture'])} built-in pieces"
        self.design_summary.setText(summary)
        self.undo_button.setEnabled(bool(self.draft._undo))
        self.redo_button.setEnabled(bool(self.draft._redo))
        self.refresh_surfaces()
        self.show_style_tile()
        self.refresh_catalog()
        self.architecture_panel.refresh(self.draft.data)
        self.select_furniture(self.selected_furniture)
        self.select_architecture(self.selected_architecture)
        if self.tool.currentData() == "place":
            held = next((d for d in self.draft.data["catalog"] if d["id"] == self.selected_catalog), None)
            if held and held.get("footprint"):
                self.placement_rotation %= held["rotations"]
                self.canvas.set_placement(held, self.placement_rotation, self.stage_root)
            else:
                self.cancel_tool()
        elif self.tool.currentData() == "architecture-place":
            held = self.architecture_definition(self.selected_architecture_piece)
            if held:
                self.canvas.set_architecture_placement(held, self.stage_root)
            else:
                self.cancel_tool()
        self.canvas.refresh_size()
        self.center_room()
        self._refreshing = False
        self._sync_tool_buttons()
        self.render()
        self.room_selection_changed()
        self.partition_selection_changed()
        snapshot = self.draft.snapshot()
        if snapshot != self._last_emitted_draft:
            self._last_emitted_draft = snapshot
            self.draft_changed.emit()

    def preview_options(self):
        """Preview-only controls never become room data or undoable edits."""
        time_of_day = self.preview_time.currentData()
        lighting = self.preview_lights.currentData()
        return {"time_of_day": time_of_day,
                "lights_on": lighting == "on" or (lighting == "auto" and time_of_day != "day")}

    def render(self):
        from meetcute_core.interiors import interior_background
        background = interior_background(self.draft.data)
        untextured = not self.draft.data["atlas"].get("asset")
        stage_key = (background, untextured)
        if getattr(self, "_stage_background", None) != stage_key:
            self._stage_background = stage_key
            border = COLORS["cedar_dark"] if untextured else COLORS["canvas_frame"]
            self.canvas_scroll.setStyleSheet(
                f"QScrollArea#interiorStage {{ background: {background}; border: 1px solid {border}; border-radius: 5px; }} "
                f"QScrollArea#interiorStage > QWidget > QWidget {{ background: {background}; }}")
        try:
            options = self.preview_options()
            grid_on = self.grid.isChecked()
            preview = render_interior(self.draft.data, self.stage_root, elapsed_ms=self.elapsed_ms,
                                      grid=(grid_on and not untextured), **options)
            if untextured:
                polished = _warm_untextured_preview(
                    preview, self.draft.data, time_of_day=options["time_of_day"], grid=grid_on,
                )
                preview.close()
                preview = polished
            self.canvas.grid = grid_on
            self.canvas.elapsed_ms = self.elapsed_ms
            self.canvas.time_of_day = options["time_of_day"]
            self.canvas.lights_on = options["lights_on"]
            self.canvas.set_image(preview)
            preview.close()
        except (ValueError, OSError) as exc:
            self.notice("Preview unavailable: " + str(exc))

    def change_tool(self):
        if hasattr(self, "canvas"):
            self.canvas.clear_room_interaction()
            self.canvas.tool = self.tool.currentData()
            if self.canvas.tool != "place":
                self.canvas.clear_placement()
            else:
                definition = next((d for d in self.draft.data["catalog"] if d["id"] == self.selected_catalog), None)
                if definition and definition.get("footprint"):
                    self.canvas.set_placement(definition, self.placement_rotation, self.stage_root)
            if self.canvas.tool == "architecture-place":
                definition = self.architecture_definition(self.selected_architecture_piece)
                if definition:
                    self.canvas.set_architecture_placement(definition, self.stage_root)
            self.canvas.set_room_preview(None)
            if self.canvas.tool == "room":
                self.coordinates.setText("Drag beside a room to add space. Rooms must share an edge.")
            elif self.canvas.tool in ("room-select", "wall-select", "corridor", "partition", "opening", "architecture-place", "architecture-select"):
                self.preview_feedback(True, "")
            elif self.canvas.tool == "entry":
                self.coordinates.setText("Choose a clear spot along the lower outside wall. The doorway needs space on both sides.")
            elif self.canvas.tool == "spouse_stand":
                self.canvas.selected_room_id = ""
                self.preview_feedback(True, "")
            self._sync_tool_buttons()
            self.update_contextual_actions()

    def change_zoom(self):
        if hasattr(self, "canvas"):
            if not self._fitting:
                self._auto_fit = False
            self.canvas.scale = self.zoom.currentData()
            self.canvas.refresh_size()
            self.center_room()

    def choose_atlas(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose an interior tilesheet", "", "PNG images (*.png)")
        if path:
            self.load_atlas(path)

    def load_atlas(self, path):
        def change():
            if self.draft.data.get("architecture"):
                raise ValueError("Remove the built-in pieces before replacing their tilesheet.")
            atlas = import_atlas(path, self.stage_root)
            candidate = self.draft.snapshot()
            candidate["atlas"] = atlas
            candidate.pop("surfaces", None)
            candidate.pop("room_styles", None)
            candidate.pop("room_frame", None)
            candidate.pop("architecture_catalog", None)
            candidate["style"] = {key: 0 for key in ("floor", "wall_top", "wall_middle", "wall_bottom")}
            candidate["animations"] = []
            self.selected_surface = ""
            self.draft.apply(candidate)
            return True
        return bool(self.run_change(change))

    def paint_atlas(self):
        """Paint the custom tilesheet in layers, keeping tile choices, or start a new sheet."""
        atlas = self.draft.data["atlas"]
        root = self.project_file.parent
        editing = bool(atlas.get("asset"))
        if editing and not custom_tilesheet(self.draft.data):
            self.notice("This tile art comes from your game library. Choose a tilesheet PNG of your own to paint tiles here.", tone="warning")
            return
        try:
            if editing:
                payload = _read_asset(asset_path(atlas["asset"], self.stage_root))
                document, restored = open_painting(payload, "tilesheet", project_root=root)
            else:
                size = choose_tilesheet_size(self)
                if size is None:
                    return
                document, restored = blank_painting("tilesheet", *size), False
        except (ValueError, OSError) as exc:
            self.notice(str(exc))
            return

        def validate(result):
            with open_png(result) as image:
                width, height = image.size
            if width % 16 or height % 16 or width < 16 or height < 16:
                raise ValueError("Choose a tilesheet with dimensions that are multiples of 16 pixels.")
            if width > 4096 or height > 4096:
                raise ValueError("Interior tilesheets must be at most 4096 pixels on each side.")
            if not editing:
                return
            candidate = self.draft.snapshot()
            candidate["atlas"] = {**atlas, "columns": width // 16, "tile_count": width * height // 256}
            normalize_interior(candidate)
        dialog = PixelPainterDialog(document, kind="tilesheet", title="Paint your tile art", context="Home · custom tilesheet",
                                    save_text="Use painted tilesheet", max_bytes=MAX_TEXTURE_BYTES, validate=validate, parent=self)
        if restored:
            dialog.show_message("Your layers from last time are back.")
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted or dialog.result_png is None:
                return
            with tempfile.TemporaryDirectory(prefix="meetcute-tiles-") as folder:
                source = Path(folder) / "tiles.png"
                source.write_bytes(dialog.result_png)
                if editing:
                    def change():
                        candidate = self.draft.snapshot()
                        candidate["atlas"] = import_atlas(source, self.stage_root)
                        self.draft.apply(candidate)
                        return True
                    applied = self.run_change(change)
                else:
                    applied = self.load_atlas(source)
            if not applied:
                return
            try:
                save_layers(root, document, dialog.result_png)
            except LayerFileError as exc:
                self.notice(f"The painted tilesheet is in use, but its layers could not be kept: {exc}", tone="warning")
        finally:
            dialog.deleteLater()

    def show_style_tile(self):
        if not hasattr(self, "palette"):
            return
        tile = self.draft.data["style"][self.style_target.currentData()]
        self.style_tile.setText(f"Tile {tile}")
        self.palette.selection = tile
        self.palette.update()

    def apply_tile(self, tile):
        def change():
            candidate = self.draft.snapshot()
            target = self.style_target.currentData()
            pattern = "floor_pattern" if target == "floor" else "wall_pattern"
            candidate["style"].pop(pattern, None)
            for override in candidate.get("room_styles", {}).values():
                override.pop(pattern, None)
                override.pop(target, None)
            candidate["style"][target] = tile
            self.draft.apply(candidate)
        self.run_change(change)

    def add_room(self):
        candidate = None
        def change():
            nonlocal candidate
            candidate = self.room_candidate(None, **{key: field.value() for key, field in self.room_fields.items()}, snap=False)
            return self.apply_layout(candidate)
        changed = self.run_change(change)
        if changed:
            self.select_room_on_canvas(next(room["id"] for room in reversed(candidate["rooms"])
                                            if room.get("kind") != "stairway"))
        return bool(changed)

    def resize_canvas(self):
        def change():
            if self.draft.data["kind"] == "spouse":
                return
            candidate = self.draft.snapshot()
            candidate.update(width=self.canvas_width.value(), height=self.canvas_height.value())
            self.apply_layout(candidate)
        self.run_change(change)

    def remove_room(self):
        selected = self.room_list.currentItem()
        if selected:
            def change():
                trial = InteriorDraft(self.draft.data)
                trial.remove_room(selected.data(Qt.ItemDataRole.UserRole))
                return self.apply_layout(trial.data)
            self.run_change(change)

    def choose_catalog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose exported furniture library or Data/Furniture", "", "JSON data (*.json)")
        if path:
            self.load_catalog(path)

    def load_catalog(self, path):
        warnings = []
        succeeded = False
        resource_fields = ("atlas", "catalog", "surfaces", "room_frame", "spouse_context",
                           "architecture_catalog", "architecture", "animations", "style", "room_styles")
        staged_resources = {}
        def update(candidate, imported):



            cache_key = repr((candidate["kind"], [(key, candidate[key]) for key in resource_fields if key in candidate]))
            if cache_key in staged_resources:
                cached = staged_resources[cache_key]
                for key in resource_fields:
                    if key in cached:
                        candidate[key] = deepcopy(cached[key])
                    else:
                        candidate.pop(key, None)
                return candidate
            existing = {definition["id"]: definition for definition in candidate["catalog"]}
            for definition in imported["definitions"]:
                previous = existing.get(definition["id"], {})
                preserved = {key: previous[key] for key in ("preview_asset", "rotation_footprints", "dependency",
                                                           "collection", "description", "interaction_profiles")
                             if not definition.get(key) and previous.get(key)}
                if (not definition.get("frames") and previous.get("frames")
                        and (not definition.get("preview_asset")
                             or definition["preview_asset"] == previous.get("preview_asset"))):
                    preserved["frames"] = previous["frames"]
                if not definition.get("preview_asset") and previous.get("preview_asset"):



                    preserved.update({key: previous[key] for key in ("preview_variants", "preview_lights")
                                      if key not in definition and key in previous})
                existing[definition["id"]] = {**definition, **preserved}
            candidate["catalog"] = list(existing.values())
            if imported.get("surfaces"):
                from meetcute_core.interior_surface_design import stage_surface_library, apply_surface
                had_art = bool(candidate["atlas"].get("asset"))
                candidate = stage_surface_library(candidate, imported["surfaces"], self.stage_root)
                if not had_art:
                    for kind in ("wall", "floor"):
                        first = next((d for d in candidate["surfaces"] if d["kind"] == kind), None)
                        if first:
                            candidate = apply_surface(candidate, first["id"])
            if imported.get("room_frame") and candidate["kind"] == "residence":
                from meetcute_core.interior_surface_design import stage_room_frame, stage_partition_frame
                candidate = stage_room_frame(candidate, imported["room_frame"], self.stage_root)
                candidate = stage_partition_frame(candidate, self.stage_root)
            if imported.get("spouse_context") and candidate["kind"] == "spouse":
                candidate["spouse_context"] = imported["spouse_context"]
            if imported.get("architecture"):
                candidate = stage_architecture_library(candidate, imported["architecture"], self.stage_root)
            staged_resources[cache_key] = {key: deepcopy(candidate[key]) for key in resource_fields if key in candidate}
            return candidate
        def change():
            nonlocal succeeded
            imported = import_furniture_library(path, self.stage_root)
            warnings.extend(imported["warnings"])
            self.draft.update_resources(lambda candidate: update(candidate, imported))
            self._catalog_revision += 1
            succeeded = True
        self.run_change(change, remember=False)
        if succeeded:
            source = Path(path).expanduser().resolve()
            self.settings.setValue("interiors/librarySource", str(source))
            self.settings.setValue("interiors/libraryFolder", str(source.parent))
            self.change_library_button.show()
        if succeeded and warnings:
            self.notice("Library notes: " + "\n".join(warnings[:3]), tone="warning")
        return succeeded

    def load_spouse_context(self, path):
        """Refresh only the read-only farmhouse backdrop on older designs."""
        def change():
            imported = import_furniture_library(path, self.stage_root)
            if imported.get("spouse_context"):
                def update(candidate):
                    candidate["spouse_context"] = imported["spouse_context"]
                    return candidate
                self.draft.update_resources(update)
        self.run_change(change, remember=False)

    def load_room_frame(self, path):
        """Complete an older library-backed room without replacing its edits."""
        def update(candidate, frame):
            from meetcute_core.interior_surface_design import stage_room_frame, stage_partition_frame
            existing = candidate.get("room_frame", {})
            candidate = stage_room_frame(candidate, frame, self.stage_root)


            candidate["room_frame"].update(existing)
            return stage_partition_frame(candidate, self.stage_root)
        def change():
            imported = import_furniture_library(path, self.stage_root)
            if imported.get("room_frame"):
                self.draft.update_resources(lambda candidate: update(candidate, imported["room_frame"]))
        self.run_change(change, remember=False)

    def choose_texture_folder(self):
        directory = QFileDialog.getExistingDirectory(self, "Choose exported furniture textures")
        if directory:
            self.load_texture_folder(directory)

    def load_texture_folder(self, directory):
        warnings = []
        def change():
            imported = import_catalog_textures(self.draft.data["catalog"], directory, self.stage_root)
            warnings.extend(imported["warnings"])
            candidate = self.draft.snapshot()
            candidate["catalog"] = imported["definitions"]
            self.draft.apply(candidate)
            self._catalog_revision += 1
        self.run_change(change)
        if warnings:
            self.notice("\n".join(warnings[:4]), tone="warning")

    def refresh_catalog(self):
        if not hasattr(self, "catalog_list"):
            return
        query = self.search.text().casefold().strip()
        category = self.category.currentData()
        groups = {"seating": {"chair", "bench", "couch", "armchair", "stool"}, "tables": {"table", "long table", "long_table"},
                  "beds": {"bed", "double_bed", "double bed"}, "storage": {"dresser", "bookcase", "fish tank", "fishtank"},
                  "rugs": {"rug"}, "lights": {"lamp", "sconce", "fireplace", "torch"},
                  "windows": {"window"}, "wall": {"painting", "window", "sconce"}}
        definitions = self.draft.data["catalog"]
        collections = {item["collection"]["id"]: item["collection"]["name"]
                       for item in definitions if item.get("collection")}
        selected_collection = self.collection.currentData()
        options = [("All collections", "")] + [(name, identity) for identity, name in
                    sorted(collections.items(), key=lambda pair: (pair[1].casefold(), pair[0]))]
        if options != [(self.collection.itemText(i), self.collection.itemData(i)) for i in range(self.collection.count())]:
            self.collection.blockSignals(True)
            self.collection.clear()
            for name, identity in options:
                self.collection.addItem(name, identity)
            self.collection.setCurrentIndex(max(0, self.collection.findData(selected_collection)))
            self.collection.blockSignals(False)
        self.collection.setVisible(bool(collections))
        selected_collection = self.collection.currentData()
        signature = (self._catalog_revision, len(definitions), query, category, selected_collection, tuple(sorted(self.favorites)), tuple(self.recent))
        if signature == self._catalog_signature:
            return
        self._catalog_signature = signature
        previous = self.selected_catalog
        self.catalog_list.blockSignals(True)
        self.catalog_list.clear()
        if category == "recent":
            definitions = sorted(definitions, key=lambda d: self.recent.index(d["id"]) if d["id"] in self.recent else 99999)
        for definition in definitions:
            identity = definition["id"]
            if selected_collection and definition.get("collection", {}).get("id") != selected_collection:
                continue
            searchable = " ".join((definition["name"], identity, definition["kind"],
                                    self.catalog_description(definition)))
            if query and query not in searchable.casefold():
                continue
            if category == "favorites" and identity not in self.favorites or category == "recent" and identity not in self.recent:
                continue


            named_window = definition["kind"] == "painting" and "window" in definition["name"].casefold()
            if category in groups and definition["kind"] not in groups[category] and not (category == "windows" and named_window):
                continue
            if category == "decor" and definition["kind"] in set().union(*groups.values()):
                continue
            item = QListWidgetItem(("♥ " if identity in self.favorites else "") + definition["name"])
            item.setData(Qt.ItemDataRole.UserRole, identity)
            item.setToolTip(self.catalog_description(definition))
            if definition.get("preview_asset"):
                icon_key = (identity, definition.get("preview_asset"),
                            repr(definition.get("frames")), repr(definition.get("preview_variants")))
                icon = self._catalog_icon_cache.get(icon_key)
                if icon is None:
                    try:
                        preview = preview_frame(definition, self.stage_root)
                        if preview is not None:
                            pixmap = QPixmap.fromImage(ImageQt(preview))
                            icon = QIcon(pixmap.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation))
                            preview.close()
                            _cache_put(self._catalog_icon_cache, icon_key, icon)
                    except (ValueError, OSError):
                        icon = None
                if icon is not None:
                    item.setIcon(icon)
            self.catalog_list.addItem(item)
            if identity == previous:
                self.catalog_list.setCurrentItem(item)
        self.catalog_list.blockSignals(False)
        self.choose_catalog_item(self.catalog_list.currentItem())
        if not self.catalog_list.count() and definitions:
            self.catalog_details.setText("No matches. Try a different collection, category or search.")

    @staticmethod
    def catalog_description(definition):
        parts = [definition["name"]]
        if definition.get("collection"):
            parts[0] += " · " + definition["collection"]["name"]
        if definition.get("description"):
            parts.append(definition["description"])
        for profile in definition.get("interaction_profiles", []):
            parts.append(profile["name"] + (": " + profile["description"] if profile.get("description") else ""))
        if definition.get("interaction_profiles"):
            parts.append("Room guides: A approach · S activity spot · ! required furniture · ✓ present.")
        return "\n".join(parts)

    def choose_catalog_item(self, item, previous=None):
        old_identity = self.selected_catalog
        self.selected_catalog = item.data(Qt.ItemDataRole.UserRole) if item else ""
        definition = next((entry for entry in self.draft.data["catalog"] if entry["id"] == self.selected_catalog), None)
        self.favorite_button.setEnabled(definition is not None)
        self.favorite_button.setText("♥ Favorited" if self.selected_catalog in self.favorites else "♡ Favorite")
        if definition:
            self.catalog_details.setText(self.catalog_description(definition) + ("\nDrag into the room, or click to pick up." if definition.get("footprint") else "\nSize unavailable; refresh the game library."))
        else:
            self.catalog_details.setText("Drag a piece into the room, or click to pick it up.")
        if hasattr(self, "canvas") and self.tool.currentData() == "place":
            if not definition:
                self.cancel_tool()
            elif old_identity != self.selected_catalog:
                self.placement_rotation = 0
                self.canvas.set_placement(definition, 0, self.stage_root)
                self.select_furniture("")

    def edit_definition(self, checked=False, *, new=False):
        definition = None if new else next((entry for entry in self.draft.data["catalog"] if entry["id"] == self.selected_catalog), None)
        if not new and definition is None:
            self.notice("Select a furniture item first.", tone="warning")
            return
        dialog = FurnitureDetails(definition, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            def change():
                edited = dialog.result_definition
                if dialog.texture_source:
                    edited = attach_texture(edited, dialog.texture_source, self.stage_root)
                candidate = self.draft.snapshot()
                if definition and edited["id"] != definition["id"] and any(item["item_id"] == definition["id"] for item in candidate["furniture"]):
                    raise ValueError("Remove this item's placements before changing its item ID.")
                candidate["catalog"] = [item for item in candidate["catalog"] if item["id"] != (definition or edited)["id"]]
                candidate["catalog"].append(edited)
                self.draft.apply(candidate)
                self._catalog_revision += 1
                self.selected_catalog = edited["id"]
            self.run_change(change)
        dialog.deleteLater()

    def place_catalog_drop(self, identity, x, y):
        return self.place_furniture_once(identity, x, y, 0)

    def architecture_definition(self, identity):
        return next((d for d in self.draft.data.get("architecture_catalog", []) if d["id"] == identity), None)

    def _connected_steps(self, item):
        return item is not None and any(room["id"] == item["room_id"] and room.get("kind") == "stairway"
                                        for room in self.draft.data["rooms"])

    def architecture_filter_changed(self, visible):
        if self.tool.currentData() == "architecture-place" and self.selected_architecture_piece not in visible:
            self.cancel_tool()

    def review_architecture_placement(self, identity):
        self.tabs.setCurrentIndex(2)
        self.layout_mode.setCurrentIndex(self.layout_mode.findData("architecture"))
        self.cancel_tool()
        self.select_architecture(identity)
        item = next((p for p in self.draft.data.get("architecture", []) if p["id"] == identity), None)
        if item is None:
            return
        definition = self.architecture_definition(item["piece_id"])
        cell = self.canvas.scale * 16
        width = definition["width"] if definition is not None else 1
        height = definition["height"] if definition is not None else 1
        self.canvas_scroll.ensureVisible(self.canvas.x() + round((item["x"] + width/2)*cell),
                                         self.canvas.y() + round((item["y"] + height/2)*cell),
                                         2*cell, 2*cell)
        issue = next((i for i in architecture_rule_issues(self.draft.data) if i["placement_id"] == identity), None)
        if issue:
            self.notice(issue["message"])

    def piece_candidate(self, piece_id, x, y, placement_id=None, *, preview=False):
        candidate = architecture_candidate(self._preview_data(preview), piece_id, x, y, placement_id=placement_id)
        return self.checked_layout(candidate)

    def begin_architecture_placement(self, identity):
        definition = self.architecture_definition(identity)
        if definition is None:
            return
        self.tabs.setCurrentIndex(2)
        if architecture_rule(definition) == "steps_corridor":
            self.layout_mode.setCurrentIndex(self.layout_mode.findData("rooms"))
            self.room_type.setCurrentIndex(self.room_type.findData("raised"))
            self.selected_architecture_piece = ""
            self.select_architecture("")
            self.set_tool("room-select")
            self.notice("Steps connect a raised room to the ground floor. Drag the raised-room card above a lower room; the steps and landings are added together.", tone="warning")
            self.preview_feedback(True, "Drag a raised room above a lower room · Leave four tiles for steps and landings")
            return
        self.layout_mode.setCurrentIndex(self.layout_mode.findData("architecture"))
        self.selected_architecture_piece = identity
        self.selected_architecture = ""
        self.select_furniture("")
        self.set_tool("architecture-place")
        self.select_architecture("")
        self.preview_feedback(True, "")

    def place_architecture(self, piece_id, x, y):
        identity = None
        def change():
            nonlocal identity
            candidate = self.piece_candidate(piece_id, x, y)
            identity = candidate["architecture"][-1]["id"]
            return self.apply_layout(candidate)
        changed = self.run_change(change)
        if changed:
            self.cancel_tool()
            self.select_architecture(identity)
        return bool(changed)

    def move_architecture(self, identity, x, y):
        item = next((p for p in self.draft.data.get("architecture", []) if p["id"] == identity), None)
        if item is None:
            return False
        changed = self.run_change(lambda: self.apply_layout(self.piece_candidate(item["piece_id"], x, y, identity)))
        if changed:
            self.select_architecture(identity)
        return bool(changed)

    def select_architecture(self, identity):
        item = next((p for p in self.draft.data.get("architecture", []) if p["id"] == identity), None)
        self.selected_architecture = identity if item else ""
        self.canvas.selected_architecture_id = self.selected_architecture
        if not self.tool.currentData().startswith("architecture-"):
            return
        definition = self.architecture_definition(item["piece_id"]) if item else None
        self.architecture_panel.show_rule(definition)
        self.selection_label.setText(definition["name"] if definition else "Click a built-in piece to select or move it")
        connected = self._connected_steps(item)
        self.duplicate_button.setEnabled(item is not None and not connected)
        self.remove_button.setEnabled(item is not None and not connected)
        self.duplicate_button.setToolTip("Add another raised room to create another connected stairway." if connected else "")
        self.remove_button.setToolTip("Remove the raised room to remove its connected steps." if connected else "")
        self.rotate_button.setEnabled(False)
        if self.tool.currentData() == "architecture-place":
            held = self.architecture_definition(self.selected_architecture_piece)
            self.architecture_panel.show_rule(held)
            self.selection_label.setText("Placing " + held["name"] if held else "Choose an architectural piece")
            self.duplicate_button.setEnabled(False)
            self.remove_button.setEnabled(held is not None)
        self.canvas.update()

    def place_furniture_once(self, identity, x, y, rotation):
        def place():
            placed_id = self.apply_furniture_change(lambda trial: trial.place_furniture(identity, x, y, rotation))
            self.recent = [identity] + [i for i in self.recent if i != identity][:23]
            self.selected_furniture = placed_id
            return placed_id
        placed_id = self.run_change(place)
        if not placed_id:
            return False
        self.canvas.clear_placement()
        self.canvas.clear_catalogue_drag()
        self.set_tool("select")
        self.select_furniture(placed_id)
        self.preview_feedback(True, "")
        return True

    def click_tile(self, x, y):
        tool = self.tool.currentData()
        if tool == "place":
            if not self.selected_catalog:
                self.notice("Choose furniture in the Furniture tab first.", tone="warning")
                return
            self.place_furniture_once(self.selected_catalog, x, y, self.placement_rotation)
        elif tool == "surface" and self.selected_surface:
            from meetcute_core.interior_surface_design import apply_surface
            room = self.canvas.room_at(x, y, include_walls=True)
            if room:
                self.run_change(lambda: self.draft.apply(apply_surface(self.draft.data, self.selected_surface, room["id"])))
            else:
                self.notice("Click inside a room to change its finish.", tone="warning")
        elif tool == "entry":
            self.move_doorway(x, y)
        elif tool == "opening":
            wall = self._partition_at(x, y)
            if self.run_change(lambda: self.apply_layout(self.opening_at_candidate(x, y))):
                self.select_partition_on_canvas(wall["id"])
                self.set_tool("wall-select")
        elif tool == "spouse_stand":
            self.move_standing_spot(x, y)

    def standing_spot_candidate(self, x, y, *, preview=False):
        if self.draft.data["kind"] != "spouse":
            raise ValueError("Standing spots belong to spouse rooms.")
        candidate = self.canvas._collision_candidate() if preview else self.draft.snapshot()
        candidate["spouse_stand"] = [x, y]
        return self.checked_layout(normalize_interior(candidate))

    def move_standing_spot(self, x, y):
        return self.run_change(lambda: self.draft.apply(self.standing_spot_candidate(x, y)))

    def move_doorway(self, x, y):
        if self.run_change(lambda: self.apply_layout(place_doorway(self.draft.data, x, y))):
            self.cancel_tool()

    def select_furniture(self, identity):
        selected = next((entry for entry in self.draft.data["furniture"] if entry["id"] == identity), None)
        self.selected_furniture = identity if selected else ""
        self.canvas.selected_id = self.selected_furniture
        definition = next((d for d in self.draft.data["catalog"] if selected and d["id"] == selected["item_id"]), None)
        self.selection_label.setText(definition["name"] if definition else "Click an item in the room to move or change it")
        self.duplicate_button.setToolTip("")
        self.remove_button.setToolTip("")
        self.duplicate_button.setEnabled(selected is not None)
        for widget in (self.selected_x, self.selected_y, self.move_button, self.rotate_button, self.remove_button):
            widget.setEnabled(selected is not None)
        reason = paintable(definition, self.stage_root) if definition else "Select a piece in the room to paint it."
        self.paint_button.setEnabled(reason is None)

        self.paint_button.setVisible(definition is not None)
        self.original_button.setVisible(definition is not None)
        self.paint_button.setToolTip(reason or "Repaint this piece. The game's own furniture stays as it is.")
        self.original_button.setEnabled(bool(definition and is_painted(definition)))
        if selected:
            self.selected_x.setValue(selected["x"])
            self.selected_y.setValue(selected["y"])
        if self.tool.currentData() == "place":
            held = next((d for d in self.draft.data["catalog"] if d["id"] == self.selected_catalog), None)
            self.canvas.selected_id = ""
            self.selection_label.setText("Placing " + held["name"] if held else "Choose furniture from the catalogue")
            self.rotate_button.setEnabled(bool(held and held["rotations"] > 1))
            self.duplicate_button.setEnabled(False)
            self.remove_button.setEnabled(held is not None)
        self.canvas.update()

    def move_furniture(self, identity, x, y):
        self.run_change(lambda: self.apply_furniture_change(lambda trial: trial.move_furniture(identity, x, y)))

    def apply_furniture_change(self, change):
        """Validate against authored destinations before committing or recording undo."""
        trial = InteriorDraft(self.draft.data)
        result = change(trial)
        self.apply_layout(trial.data)
        return result

    def move_selected(self):
        if self.selected_furniture:
            self.move_furniture(self.selected_furniture, self.selected_x.value(), self.selected_y.value())

    def _selected_piece(self):
        item = next((entry for entry in self.draft.data["furniture"] if entry["id"] == self.selected_furniture), None)
        definition = next((d for d in self.draft.data["catalog"] if item and d["id"] == item["item_id"]), None)
        return item, definition

    @staticmethod
    def _without_unused(design, identity):
        """Drop a painted piece nothing in the room uses any more."""
        used = {entry["item_id"] for entry in design["furniture"]}
        used.update(entry["held_item"]["item_id"] for entry in design["furniture"] if "held_item" in entry)
        if identity not in used:
            design["catalog"] = [d for d in design["catalog"] if d["id"] != identity]

    def paint_selected(self):
        """Repaint the selected piece as a new piece for this home; the game's own is unchanged."""
        item, definition = self._selected_piece()
        if definition is None:
            return
        reason = paintable(definition, self.stage_root)
        if reason:
            self.notice(reason)
            return
        from .game_connection import game_connection
        front_sheet, price = game_extras(game_connection().content_root(), definition)
        root = self.project_file.parent
        try:
            payload = encode_png(painting_canvas(definition, self.stage_root))
            document, restored = open_painting(payload, "furniture", project_root=root)
        except (ValueError, OSError) as exc:
            self.notice(str(exc))
            return
        dialog = PixelPainterDialog(document, kind="furniture", title=f"Paint the {definition['name']}",
                                    context="Home · a new piece for this home", save_text="Use painted furniture",
                                    parent=self)
        if definition["kind"] in SEAT_KINDS and front_sheet is None:
            dialog.show_message("Connect your game so a sitting villager stays behind this seat's front edge. "
                                "Without it, they're drawn in front of the whole seat.")
        elif restored:
            dialog.show_message("Your layers from last time are back.")
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted or dialog.result_png is None:
                return

            def change():
                painted = build_painted(definition, dialog.result_png, self.stage_root, front_sheet=front_sheet, price=price)
                candidate = self.draft.snapshot()
                if not any(entry["id"] == painted["id"] for entry in candidate["catalog"]):
                    candidate["catalog"].append(painted)
                repainting = is_painted(definition)
                for entry in candidate["furniture"]:
                    if (entry["item_id"] == definition["id"]) if repainting else (entry["id"] == item["id"]):
                        entry["item_id"] = painted["id"]
                if repainting and painted["id"] != definition["id"]:
                    self._without_unused(candidate, definition["id"])
                self.draft.apply(candidate)
                self._catalog_revision += 1
                return painted
            if self.run_change(change) is None:
                return
            try:
                save_layers(root, document, dialog.result_png)
            except LayerFileError as exc:
                self.notice(f"The painted piece is in use, but its layers could not be kept: {exc}", tone="warning")
        finally:
            dialog.deleteLater()

    def use_original(self):
        """Put the game's own piece back in place of a painted one."""
        item, definition = self._selected_piece()
        if definition is None or not is_painted(definition):
            return
        original = definition["painted_from"]["id"]
        if not any(entry["id"] == original for entry in self.draft.data["catalog"]):
            self.notice("The original piece isn't in this home's catalogue any more. Refresh your game library.")
            return

        def change():
            candidate = self.draft.snapshot()
            next(entry for entry in candidate["furniture"] if entry["id"] == item["id"])["item_id"] = original
            self._without_unused(candidate, definition["id"])
            self.apply_layout(candidate)
            self._catalog_revision += 1
        self.run_change(change)

    def rotate_selected(self):
        if self.selected_furniture:
            self.run_change(lambda: self.apply_furniture_change(lambda trial: trial.rotate_furniture(self.selected_furniture)))

    def remove_selected(self):
        if self.selected_furniture:
            self.run_change(lambda: self.draft.remove_furniture(self.selected_furniture))

    def select_animation(self, item, previous=None):
        if item is None:
            return
        animation = next((entry for entry in self.draft.data["animations"] if entry["tile_id"] == item.data(Qt.ItemDataRole.UserRole)), None)
        if animation:
            self.animation_tile.setValue(animation["tile_id"])
            self.animation_frames.setText(", ".join(str(frame["tile_id"]) for frame in animation["frames"]))
            self.animation_duration.setValue(animation["frames"][0]["duration_ms"])

    def apply_animation(self):
        def change():
            values = [int(value.strip()) for value in self.animation_frames.text().split(",") if value.strip()]
            if not values:
                raise ValueError("Enter at least one frame tile ID.")
            candidate = self.draft.snapshot()
            identity = self.animation_tile.value()
            candidate["animations"] = [entry for entry in candidate["animations"] if entry["tile_id"] != identity]
            candidate["animations"].append({"tile_id": identity, "frames": [{"tile_id": value, "duration_ms": self.animation_duration.value()} for value in values]})
            self.draft.apply(candidate)
        self.run_change(change)

    def remove_animation(self):
        selected = self.animation_list.currentItem()
        if selected:
            def change():
                candidate = self.draft.snapshot()
                candidate["animations"] = [entry for entry in candidate["animations"] if entry["tile_id"] != selected.data(Qt.ItemDataRole.UserRole)]
                self.draft.apply(candidate)
            self.run_change(change)

    def toggle_playback(self, playing):
        if playing:
            self._playing_base = self.elapsed_ms
            self._started = time.monotonic()
            self.timer.start()
        else:
            self.timer.stop()
        self.play.setText("Pause" if playing else "Animate")

    def advance_animation(self):
        self.elapsed_ms = self._playing_base + int((time.monotonic() - self._started) * 1000)
        self.render()

    def undo(self):
        self.canvas.clear_room_interaction()
        def change():
            if not self.draft.undo():
                return False
            self._catalog_revision += 1
            self._offsets_redo.append(deepcopy(self._room_offsets))
            self._room_offsets = self._offsets_undo.pop() if self._offsets_undo else {}
            return True
        self.run_change(change, remember=False)

    def redo(self):
        self.canvas.clear_room_interaction()
        def change():
            if not self.draft.redo():
                return False
            self._catalog_revision += 1
            self._offsets_undo.append(deepcopy(self._room_offsets))
            self._room_offsets = self._offsets_redo.pop() if self._offsets_redo else {}
            return True
        self.run_change(change, remember=False)

    def prepare_design(self, project_file=None):
        """Validate and publish referenced assets without closing the workspace."""
        created = []
        self.result_design = None
        target_project = Path(project_file) if project_file is not None else self.project_file
        try:
            design = self.draft.snapshot()
            validate_spouse_access(design)
            issues = architecture_rule_issues(design)
            if issues:
                self.review_architecture_placement(issues[0]["placement_id"])
                raise ValueError(issues[0]["message"])
            self.checked_layout(design)
            if design["kind"] == "residence" and "doorway" not in design:
                raise ValueError("Place a doorway along a clear lower outside wall before saving the home.")
            pending = []
            for reference in sorted(set(_asset_references(design))):
                source = asset_path(reference, self.stage_root)
                if not source.is_file():
                    raise ValueError("A referenced interior texture is missing. Attach it again before saving.")
                payload = _read_asset(source)
                destination = asset_path(reference, target_project.parent)
                if destination.is_symlink():
                    raise ValueError("An interior texture destination is a symlink.")
                if destination.exists() and _read_asset(destination) != payload:
                    raise ValueError("An interior texture destination has different contents; it was not overwritten.")
                pending.append((destination, payload, destination.exists()))
            for destination, payload, existed in pending:
                _write_new_file(destination, payload)
                if not existed:
                    created.append(destination)
            self.result_design = design
            self.result_room_translations = deepcopy(self._room_offsets)
            self.project_file = target_project
            return True
        except (ValueError, OSError) as exc:
            for destination in created:
                destination.unlink(missing_ok=True)
            self.notice(str(exc))
            return False

    def save_design(self):
        if self.prepare_design():
            self.accept()

    def dispose(self):
        """Release staged assets and timers when the owning workspace closes."""
        if self._disposed:
            return
        self._disposed = True
        self.timer.stop()
        self._fit_timer.stop()
        self._search_timer.stop()
        self.advanced.reject()
        self._temporary.cleanup()

    def _finish(self, result):
        self.dispose()
