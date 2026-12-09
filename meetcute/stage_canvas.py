"""A native scene preview of local artwork with precise game-tile placement."""
from __future__ import annotations

from copy import deepcopy
import math

from PySide6.QtCore import QEvent, Qt, Signal, QPointF, QRectF, QSize
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF, QImage, QFontMetrics
from PySide6.QtWidgets import QWidget, QSizePolicy

from .skin import COLORS, ui_font


def image_from_pixels(pixels):
    """Detach Pillow preview pixels from their source image buffer."""
    if pixels is None:
        return None
    pixels = pixels.convert("RGBA")
    return QImage(pixels.tobytes(), pixels.width, pixels.height, QImage.Format.Format_RGBA8888).copy()


class StageCanvas(QWidget):
    empty_caption = "Add an actor to stage this scene."
    actorSelected = Signal(int)
    actorMoved = Signal(int, int, int)
    gestureStarted = Signal()
    gestureFinished = Signal()
    viewChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.actors = []
        self.selected = 0
        self.dragging = False
        self._drag_offset = QPointF()
        self.panning = False
        self._pan_button = None
        self._pan_position = QPointF()
        self._space_pressed = False
        self._focused_by_click = False
        self.bounds = (0, 0, 16, 10)
        self.names = {}
        self.background = QImage()
        self.foreground = QImage()
        self.map_size = None
        self.background_key = None
        self.sprites = {}
        self.location_label = "Scene location"
        self.source_note = "No local map artwork is available for this location."
        self.preview_note = "Scene location · map unavailable"
        self.farmer_gender = "female"
        self.grid_visible = False
        self.header_visible = True
        self.facing_markers = True
        self.camera_guide_visible = False
        self.zoom_factor = 1.0
        self.setMinimumHeight(280)
        self.setMinimumWidth(100)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Scene preview. Select an actor and drag or use arrow keys to move them.")
        self._update_accessibility()

    def sizeHint(self):
        return QSize(900, 540)

    def load(self, actors, names=None, *, fit=False):
        self.actors = deepcopy(actors)
        if names is not None:
            self.names = deepcopy(names)
        self.selected = min(self.selected, max(0, len(actors) - 1))
        if fit:
            self.fit()
        self.update()

    def fit(self):
        """Frame the cast at a readable scale without changing placements."""
        xs = [actor.get("x", 0) for actor in self.actors] or [8]
        ys = [actor.get("y", 0) for actor in self.actors] or [6]
        columns, rows = max(18, max(xs) - min(xs) + 6), max(14, max(ys) - min(ys) + 6)
        center_x, center_y = (min(xs) + max(xs) + 1) / 2, (min(ys) + max(ys)) / 2
        self.bounds = (center_x - columns / 2, center_y - rows / 2, columns, rows)
        self.zoom_factor = 1.0
        self._view_changed()

    def fit_map(self):
        """Frame known map bounds; without a map, return to the cast."""
        if self.map_size is None:
            self.fit()
            return
        self.bounds = (0, 0, self.map_size[0], self.map_size[1])
        self.zoom_factor = 1.0
        self._view_changed()

    def set_scene_preview(self, background=None, map_size=None, sprites=None, location_label="", source_note="", farmer_gender="female", key=None, foreground=None):
        self.background = self._image_copy(background)
        self.foreground = self._image_copy(foreground)
        self.map_size = tuple(map_size) if map_size and len(map_size) == 2 and min(map_size) > 0 else None
        if self.map_size is None:
            self.background = QImage()
            self.foreground = QImage()
        self.sprites = {name: image.copy() for name, image in (sprites or {}).items()
                        if isinstance(image, QImage) and not image.isNull()}
        self.location_label = location_label or "Scene location"
        self.source_note = source_note or ("Local map artwork; verify walkability in-game." if not self.background.isNull()
                                          else "No local map artwork is available for this location.")
        self.farmer_gender = "male" if farmer_gender == "male" else "female"
        self.background_key = key
        self.preview_note = self.location_label + (" · local map preview" if not self.background.isNull() else " · map unavailable")
        self._update_accessibility()
        self.update()

    @staticmethod
    def _image_copy(image):
        return image.copy() if isinstance(image, QImage) and not image.isNull() else QImage()

    def _update_accessibility(self):
        description = self.preview_note + ". " + self.source_note
        self.setAccessibleDescription(description + " Actors without artwork use named position markers.")
        self.setToolTip(description + "\nSelect an actor, then drag, click a tile, or use arrow keys to move them."
                        "\nScroll to zoom. Middle-drag or hold Space and drag to pan."
                        "\nNamed markers indicate unavailable actor artwork.")

    def copy_preview_from(self, other):
        self.set_scene_preview(other.background, other.map_size, other.sprites, other.location_label,
                               other.source_note, other.farmer_gender, other.background_key, other.foreground)
        self.bounds = tuple(other.bounds)
        self.grid_visible = other.grid_visible
        self.facing_markers = other.facing_markers
        self.camera_guide_visible = other.camera_guide_visible
        self.zoom_factor = other.zoom_factor
        self.update()

    def set_grid_visible(self, visible):
        self.grid_visible = bool(visible)
        self.update()

    def set_header_visible(self, visible):
        self.header_visible = bool(visible)
        self.update()

    def set_facing_markers(self, visible):
        self.facing_markers = bool(visible)
        self.update()

    def set_camera_guide_visible(self, visible):
        self.camera_guide_visible = bool(visible)
        self.update()

    def _view_changed(self):
        self.update()
        self.viewChanged.emit()

    def set_zoom(self, factor, anchor=None):
        """Zoom around the pointer or viewport center; leave placements intact."""
        factor = float(factor)
        if not math.isfinite(factor):
            return
        factor = min(8.0, max(0.15, factor))
        if factor == self.zoom_factor:
            return
        anchor = anchor if anchor is not None else self.scene_rect().center()
        before = self.world_at(anchor)
        self.zoom_factor = factor
        after = self.world_at(anchor)
        x, y, columns, rows = self.bounds
        self.bounds = (x + before.x() - after.x(), y + before.y() - after.y(), columns, rows)
        self._view_changed()

    def zoom_by(self, factor, anchor=None):
        self.set_zoom(self.zoom_factor * factor, anchor)

    def pan_by(self, delta):
        """Translate the camera by screen pixels, independent of actor edits."""
        scale = self.geometry_grid()[2]
        x, y, columns, rows = self.bounds
        self.bounds = (x - delta.x() / scale, y - delta.y() / scale, columns, rows)
        self._view_changed()

    def scene_rect(self):
        top = 44 if self.header_visible else 0
        return QRectF(0, top, self.width(), max(1, self.height() - top - 30))

    def _framing_rect(self, viewport):
        if self.background.isNull() and self.camera_guide_visible:
            top_margin = min(46.0, max(0.0, viewport.height() - 64.0))
            bottom_margin = min(8.0, max(0.0, (viewport.height() - top_margin) * 0.08))
            return viewport.adjusted(0.0, top_margin, 0.0, -bottom_margin)
        return viewport

    def geometry_grid(self):
        x, y, columns, rows = self.bounds
        viewport = self.scene_rect()
        frame = self._framing_rect(viewport)
        scale = min(64, frame.width() / columns, frame.height() / rows)
        if scale >= 16:
            scale = max(16, math.floor(scale / 4) * 4)
        scale = max(0.2, scale * self.zoom_factor)
        left = x + columns / 2 - (frame.center().x() - viewport.left()) / scale
        top = y + rows / 2 - (frame.center().y() - viewport.top()) / scale
        return left, top, scale, viewport.left(), viewport.top()

    def _clamp_tile(self, x, y):
        max_x = min(1000, self.map_size[0] - 1) if self.map_size is not None else 1000
        max_y = min(1000, self.map_size[1] - 1) if self.map_size is not None else 1000
        return min(max_x, max(0, x)), min(max_y, max(0, y))

    def world_at(self, position):
        left, top, scale, ox, oy = self.geometry_grid()
        return QPointF(left + (position.x() - ox) / scale, top + (position.y() - oy) / scale)

    def tile_point(self, x, y):
        left, top, scale, ox, oy = self.geometry_grid()
        return QPointF(ox + (x - left + .5) * scale, oy + (y - top + .5) * scale)

    def tile_at(self, position):
        if not self.scene_rect().contains(position):
            return None
        point = self.world_at(position)
        x, y = math.floor(point.x()), math.floor(point.y())
        if self.map_size is not None:
            return self._clamp_tile(x, y)
        if not 0 <= x <= 1000 or not 0 <= y <= 1000:
            return None
        return x, y

    def _drag_tile_at(self, position):
        viewport = self.scene_rect()
        clamped = QPointF(
            min(max(position.x(), viewport.left()), max(viewport.left(), viewport.right() - 1e-3)),
            min(max(position.y(), viewport.top()), max(viewport.top(), viewport.bottom() - 1e-3)),
        )
        point = self.world_at(clamped)
        return self._clamp_tile(math.floor(point.x()), math.floor(point.y()))

    def actor_rect(self, index):
        actor = self.actors[index]
        point = self.tile_point(actor.get("x", 0), actor.get("y", 0))
        scale = self.geometry_grid()[2]

        return QRectF(point.x() - scale / 2, point.y() - scale * 1.5, scale, scale * 2)

    def actor_name(self, index):
        key = self.actors[index].get("name")
        return self.names.get(key, key or "Unnamed actor")

    def marker_rect(self, index):
        frames = [self.sprite_frame(actor) for actor in self.actors]
        return self._marker_rects(self.paint_order(), frames).get(index, QRectF())

    def _marker_rects(self, order, frames):
        occupied = [self.actor_rect(index).adjusted(-3, -3, 3, 3) for index in order
                    if not frames[index].isNull()]
        points = {index: self.tile_point(self.actors[index].get("x", 0), self.actors[index].get("y", 0))
                  for index in order}
        markers = {}
        for index in order:
            if not frames[index].isNull():
                continue
            actor = self.actors[index]
            point = points[index]
            font = ui_font(11, bold=index == self.selected)
            width = min(130, max(64, QFontMetrics(font).horizontalAdvance(self.actor_name(index)) + 22))
            rect = QRectF(point.x() - width / 2, point.y() - 12, width, 24)
            has_close_below = any(
                other != index
                and 0 < points[other].y() - point.y() <= 28
                and abs(points[other].x() - point.x()) < width / 2 + 16
                for other in order
            )
            if has_close_below:
                above = QRectF(rect)
                above.moveBottom(point.y() - 6)
                if not any(above.intersects(previous) for previous in occupied):
                    rect = above
            while True:
                blocker = next((previous for previous in occupied if rect.intersects(previous)), None)
                if blocker is None:
                    break
                rect.moveTop(blocker.bottom() + 4)
            markers[index] = rect
            pad = rect.adjusted(-4, -4, 4, 4)
            if index == self.selected and self.facing_markers:
                facing = self._facing(actor)
                if facing == 0:
                    pad.setTop(pad.top() - 10)
                elif facing == 1:
                    pad.setRight(pad.right() + 10)
                elif facing == 2:
                    pad.setBottom(pad.bottom() + 10)
                elif facing == 3:
                    pad.setLeft(pad.left() - 10)
            occupied.append(pad)
        return markers

    def paint_order(self):
        return sorted(range(len(self.actors)), key=lambda index: (self.actors[index].get("y", 0), index))

    def actor_at(self, position):
        if not self.scene_rect().contains(position):
            return None


        order = self.paint_order()
        frames = [self.sprite_frame(actor) for actor in self.actors]
        markers = self._marker_rects(order, frames)
        for missing in (True, False):
            for index in reversed(order):
                if frames[index].isNull() != missing:
                    continue
                rect = markers[index] if missing else self.actor_rect(index)
                anchor = self.tile_point(self.actors[index].get("x", 0), self.actors[index].get("y", 0))
                if rect.contains(position) or (missing and QRectF(anchor.x() - 5, anchor.y() - 5, 10, 10).contains(position)):
                    return index
        return None

    def sprite_frame(self, actor):
        sheet = self.sprites.get(actor.get("name"))
        if (sheet is None or sheet.isNull() or sheet.width() < 4 or sheet.width() % 4
                or sheet.height() < (sheet.width() // 4) * 8):
            return QImage()


        width = sheet.width() // 4
        height = width * 2
        row = (2, 1, 0, 3)[self._facing(actor)]
        return sheet.copy(0, row * height, width, height)

    @staticmethod
    def _facing(actor):
        facing = actor.get("facing", 2)
        if isinstance(facing, str):
            return {"up": 0, "right": 1, "down": 2, "left": 3}.get(facing, 2)
        return facing % 4

    def select_actor(self, index):
        if 0 <= index < len(self.actors):
            self.selected = index
            self.update()

    def move_selected(self, x, y):
        if not self.actors:
            return
        actor = self.actors[self.selected]
        x, y = self._clamp_tile(x, y)
        if (actor.get("x"), actor.get("y")) != (x, y):
            actor.update(x=x, y=y)
            self.actorMoved.emit(self.selected, x, y)
            self.update()

    guard_unfocused_click = True

    def focusInEvent(self, event):
        self._focused_by_click = event.reason() == Qt.FocusReason.MouseFocusReason
        super().focusInEvent(event)

    def mousePressEvent(self, event):
        if not self.scene_rect().contains(event.position()):
            self._focused_by_click = False
            return
        was_unfocused = (not self.hasFocus()) or self._focused_by_click
        self._focused_by_click = False
        self._finish_gesture()
        self.setFocus()
        if event.button() == Qt.MouseButton.MiddleButton or (event.button() == Qt.MouseButton.LeftButton and self._space_pressed):
            self.panning = True
            self._pan_button = event.button()
            self._pan_position = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if event.button() != Qt.MouseButton.LeftButton or not self.actors:
            return
        match = self.actor_at(event.position())
        tile = self.tile_at(event.position())
        if tile is None and match is None:
            return
        if match is None and self.guard_unfocused_click and was_unfocused:
            self.update()
            event.accept()
            return
        if match is not None:
            self.selected = match
            self.actorSelected.emit(self.selected)
            actor = self.actors[self.selected]
            self._drag_offset = event.position() - self.tile_point(actor.get("x", 0), actor.get("y", 0))
        else:
            self._drag_offset = QPointF()
        self.dragging = True
        self.gestureStarted.emit()
        if match is None:
            self.move_selected(*tile)
        self.update()

    def mouseMoveEvent(self, event):
        if self.panning:
            if self._pan_button is not None and not (event.buttons() & self._pan_button):
                self._finish_pan()
                return
            self.pan_by(event.position() - self._pan_position)
            self._pan_position = event.position()
        elif self.dragging:
            tile = self._drag_tile_at(event.position() - self._drag_offset)
            if tile is not None:
                self.move_selected(*tile)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._finish_gesture()
        if self.panning and (self._pan_button is None or event.button() == self._pan_button):
            self._finish_pan()

    def _finish_gesture(self):
        if self.dragging:
            self.dragging = False
            self._drag_offset = QPointF()
            self.gestureFinished.emit()

    def _finish_pan(self, *, clear_space=False, force=False):
        if clear_space:
            self._space_pressed = False
        if force or not clear_space or self._pan_button != Qt.MouseButton.MiddleButton:
            self.panning = False
            self._pan_button = None
        if self.panning:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self._space_pressed:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.unsetCursor()

    def focusOutEvent(self, event):
        self._focused_by_click = False
        self._finish_gesture()
        self._finish_pan(clear_space=True, force=True)
        super().focusOutEvent(event)

    def hideEvent(self, event):
        self._focused_by_click = False
        self._finish_gesture()
        self._finish_pan(clear_space=True, force=True)
        super().hideEvent(event)

    def event(self, event):
        if event.type() in (QEvent.Type.UngrabMouse, QEvent.Type.WindowDeactivate) and hasattr(self, "dragging"):
            self._focused_by_click = False
            self._finish_gesture()
            self._finish_pan(clear_space=True, force=True)
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self._finish_gesture()
                self._space_pressed = True
                if not self.panning:
                    self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        was_dragging = self.dragging or self.panning
        self._finish_gesture()
        if event.key() == Qt.Key.Key_Escape and (was_dragging or self._space_pressed):
            self._finish_pan(clear_space=True, force=True)
            event.accept()
            return
        delta = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}.get(event.key())
        if delta and self.actors and not self.panning and not self._space_pressed:
            actor = self.actors[self.selected]
            self.move_selected(actor.get("x", 0) + delta[0], actor.get("y", 0) + delta[1])
            event.accept()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self._finish_pan(clear_space=True)
            event.accept()
        else:
            super().keyReleaseEvent(event)

    def wheelEvent(self, event):
        if not self.scene_rect().contains(event.position()):
            event.ignore()
            return
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if delta:
            self._finish_gesture()
            self.zoom_by(1.2 ** (delta / 120), event.position())
        event.accept()

    def map_rect(self):
        if self.map_size is None:
            return QRectF()
        left, top, scale, ox, oy = self.geometry_grid()
        return QRectF(ox - left * scale, oy - top * scale, self.map_size[0] * scale, self.map_size[1] * scale)

    def _paint_marker(self, painter, index, rect):
        selected = index == self.selected
        actor = self.actors[index]
        point = self.tile_point(actor.get("x", 0), actor.get("y", 0))
        anchor_color = QColor(COLORS["accent_pin"] if selected else COLORS["muted"])
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(anchor_color, 1.5 if selected else 1.0))
        if not rect.contains(point):
            edge_y = rect.bottom() if rect.bottom() < point.y() else rect.top() if rect.top() > point.y() else rect.center().y()
            painter.drawLine(point, QPointF(rect.center().x(), edge_y))
            painter.setBrush(anchor_color)
            painter.drawRect(QRectF(point.x() - 3, point.y() - 3, 6, 6))
        border_color = QColor(COLORS["outline"] if selected else COLORS["rule_strong"])
        painter.setPen(QPen(border_color, 1.5 if selected else 1.0))
        painter.setBrush(QColor(COLORS["accent_pin"] if selected else COLORS["paper"]))
        painter.drawRoundedRect(rect, 4, 4)
        painter.setFont(ui_font(11, bold=selected))
        painter.setPen(QColor("#ffffff" if selected else COLORS["text"]))
        text = painter.fontMetrics().elidedText(self.actor_name(index), Qt.TextElideMode.ElideRight, int(rect.width() - 14))
        painter.drawText(rect.adjusted(7, 0, -7, 0), Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    def _camera_guide_rect(self, scale):
        if not self.camera_guide_visible or not self.actors:
            return QRectF()
        anchor = next((actor for actor in self.actors if actor.get("name") == "$npc"), self.actors[0])
        center = self.tile_point(anchor.get("x", 0), anchor.get("y", 0))
        width, height = 20 * scale, 12 * scale
        return QRectF(center.x() - width / 2, center.y() - height / 2, width, height)

    def _paint_corner_brackets(self, painter, rect):
        arm = max(6.0, min(14.0, rect.width() * 0.12, rect.height() * 0.16))
        inner = rect.adjusted(1.5, 1.5, -1.5, -1.5)
        if inner.width() <= arm * 2 or inner.height() <= arm * 2:
            return
        painter.save()
        painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(COLORS["rule_strong"]), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.SquareCap))
        painter.drawLine(QPointF(inner.left(), inner.top() + arm), inner.topLeft())
        painter.drawLine(inner.topLeft(), QPointF(inner.left() + arm, inner.top()))
        painter.drawLine(QPointF(inner.right() - arm, inner.top()), inner.topRight())
        painter.drawLine(inner.topRight(), QPointF(inner.right(), inner.top() + arm))
        painter.drawLine(QPointF(inner.left(), inner.bottom() - arm), inner.bottomLeft())
        painter.drawLine(inner.bottomLeft(), QPointF(inner.left() + arm, inner.bottom()))
        painter.drawLine(QPointF(inner.right() - arm, inner.bottom()), inner.bottomRight())
        painter.drawLine(inner.bottomRight(), QPointF(inner.right(), inner.bottom() - arm))
        painter.restore()

    def _paint_blueprint_interior(self, painter, rect, left, top, scale, ox, oy):
        if rect.isEmpty():
            return
        painter.save()
        painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
        painter.fillRect(rect, QColor(COLORS["page"]))
        grid_color = QColor(COLORS.get("canvas_grid", COLORS["table_grid"]))
        painter.setPen(QPen(grid_color, 1))
        stride = max(1, math.ceil(10 / scale))
        col_start = (math.floor((rect.left() - ox) / scale + left) // stride) * stride
        col_end = math.ceil((rect.right() - ox) / scale + left)
        row_start = (math.floor((rect.top() - oy) / scale + top) // stride) * stride
        row_end = math.ceil((rect.bottom() - oy) / scale + top)
        for column in range(col_start, col_end + 1, stride):
            x = ox + (column - left) * scale
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        for row in range(row_start, row_end + 1, stride):
            y = oy + (row - top) * scale
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
        painter.restore()

    def _paint_empty_backdrop(self, painter, viewport, left, top, scale, ox, oy):
        guide = self._camera_guide_rect(scale)
        if not guide.isEmpty():
            self._paint_blueprint_interior(painter, guide, left, top, scale, ox, oy)

    def _canvas_notice(self, map_rect, viewport):
        if self.background.isNull():
            return "No map picture here yet · you can still place everyone"
        if not map_rect.intersects(viewport):
            return "Outside the map · use Fit map to return"
        return ""

    def _notice_rect(self, map_rect, viewport):
        notice = self._canvas_notice(map_rect, viewport)
        if not notice:
            return "", QRectF()
        metrics = QFontMetrics(ui_font(11))
        pill_width = max(1, min(viewport.width() - 24, metrics.horizontalAdvance(notice) + 24))
        return notice, QRectF(12, viewport.top() + 12, pill_width, 26)

    def _camera_tag_rect(self, guide, viewport, notice_rect=None, occupied=()):
        if guide.isEmpty() or guide.width() < 98 or guide.height() < 30:
            return QRectF()
        visible = guide.intersected(viewport)
        tag_w, tag_h, pad = 86.0, 18.0, 6.0
        if visible.width() < tag_w + pad * 2 or visible.height() < tag_h + pad * 2:
            return QRectF()
        candidates = (
            QRectF(visible.left() + pad, visible.bottom() - tag_h - pad, tag_w, tag_h),
            QRectF(visible.right() - tag_w - pad, visible.bottom() - tag_h - pad, tag_w, tag_h),
            QRectF(visible.right() - tag_w - pad, visible.top() + pad, tag_w, tag_h),
            QRectF(visible.left() + pad, visible.top() + pad, tag_w, tag_h),
        )
        blockers = [rect for rect in (*occupied, notice_rect) if rect is not None and not rect.isEmpty()]
        for candidate in candidates:
            if not any(candidate.intersects(blocker) for blocker in blockers):
                return candidate
        return QRectF()

    def _paint_camera_guide(self, painter, scale, *, notice_rect=None, occupied=()):
        guide = self._camera_guide_rect(scale)
        if guide.isEmpty():
            return
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        halo = QColor(COLORS["paper"])
        halo.setAlpha(150)
        painter.setPen(QPen(halo, 3, Qt.PenStyle.DashLine))
        painter.drawRect(guide)
        ink = QColor(COLORS["outline"])
        ink.setAlpha(150)
        painter.setPen(QPen(ink, 1.5, Qt.PenStyle.DashLine))
        painter.drawRect(guide)
        if self.background.isNull():
            self._paint_corner_brackets(painter, guide)
        tag = self._camera_tag_rect(guide, self.scene_rect(), notice_rect=notice_rect, occupied=occupied)
        if not tag.isEmpty():
            tag_bg = QColor(COLORS["paper"])
            tag_bg.setAlpha(210)
            painter.setPen(QPen(QColor(COLORS["rule_strong"]), 1))
            painter.setBrush(tag_bg)
            painter.drawRoundedRect(tag, 3, 3)
            painter.setFont(ui_font(10))
            painter.setPen(QColor(COLORS["muted"]))
            painter.drawText(tag, Qt.AlignmentFlag.AlignCenter, "Camera view")
        painter.restore()

    def empty_state_rect(self, viewport=None, notice_rect=None):
        if self.actors:
            return QRectF()
        viewport = viewport if viewport is not None else self.scene_rect()
        if viewport.width() < 120 or viewport.height() < 60:
            return QRectF()
        panel_w = min(max(180.0, viewport.width() - 48.0), 340.0)
        panel_h = min(max(64.0, viewport.height() - 48.0), 92.0)
        left = viewport.center().x() - panel_w / 2
        top = viewport.center().y() - panel_h / 2
        if notice_rect is not None and not notice_rect.isEmpty():
            min_top = notice_rect.bottom() + 10
            if top < min_top and min_top + panel_h <= viewport.bottom() - 8:
                top = min_top
        return QRectF(left, top, panel_w, panel_h)

    def _paint_empty_state(self, painter, viewport, notice_rect=None):
        panel = self.empty_state_rect(viewport, notice_rect)
        if panel.isEmpty():
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        bg = QColor(COLORS["paper"])
        bg.setAlpha(238)
        painter.setPen(QPen(QColor(COLORS["rule_strong"]), 1.2))
        painter.setBrush(bg)
        painter.drawRoundedRect(panel, 6, 6)
        inner = panel.adjusted(14, 10, -14, -10)
        title_rect = QRectF(inner.left(), inner.top(), inner.width(), 22)
        body_rect = QRectF(inner.left(), title_rect.bottom() + 2, inner.width(), max(16, inner.bottom() - title_rect.bottom() - 2))
        painter.setFont(ui_font(12, bold=True))
        painter.setPen(QColor(COLORS["text"]))
        painter.drawText(title_rect, Qt.AlignmentFlag.AlignCenter, "No cast on stage yet")
        painter.setFont(ui_font(11))
        painter.setPen(QColor(COLORS["muted"]))
        painter.drawText(body_rect, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.empty_caption)
        painter.restore()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.fillRect(self.rect(), QColor(COLORS["paper"]))
        left, top, scale, ox, oy = self.geometry_grid()
        viewport = self.scene_rect()
        map_rect = self.map_rect()
        order = self.paint_order()
        frames = [self.sprite_frame(actor) for actor in self.actors]
        markers = self._marker_rects(order, frames)
        notice, notice_rect = self._notice_rect(map_rect, viewport)
        actor_rects = [markers[index] if index in markers else self.actor_rect(index) for index in order]
        painter.save()
        painter.setClipRect(viewport)
        painter.fillRect(viewport, QColor(COLORS["canvas_bg"]))
        if not self.background.isNull():
            painter.drawImage(map_rect, self.background)
            painter.setPen(QPen(QColor(COLORS["rule_strong"]), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(map_rect)
        else:
            self._paint_empty_backdrop(painter, viewport, left, top, scale, ox, oy)
        if self.grid_visible:
            grid_color = QColor(COLORS["outline"])
            grid_color.setAlpha(48)
            painter.setPen(QPen(grid_color, 1))
            stride = max(1, math.ceil(10 / scale))
            col_start = (math.floor(left) // stride) * stride
            col_end = math.ceil(left + viewport.width() / scale)
            row_start = (math.floor(top) // stride) * stride
            row_end = math.ceil(top + viewport.height() / scale)
            for column in range(col_start, col_end + 1, stride):
                x = ox + (column - left) * scale
                painter.drawLine(QPointF(x, viewport.top()), QPointF(x, viewport.bottom()))
            for row in range(row_start, row_end + 1, stride):
                y = oy + (row - top) * scale
                painter.drawLine(QPointF(viewport.left(), y), QPointF(viewport.right(), y))

        self._paint_camera_guide(painter, scale, notice_rect=notice_rect, occupied=actor_rects)
        if not self.actors:
            self._paint_empty_state(painter, viewport, notice_rect=notice_rect)

        for index in order:
            actor = self.actors[index]
            frame = frames[index]
            if frame.isNull():
                continue
            target = self.actor_rect(index)
            point = self.tile_point(actor.get("x", 0), actor.get("y", 0))
            if index == self.selected:
                tint = QColor(COLORS["accent"])
                tint.setAlpha(45)
                painter.setBrush(tint)
                painter.setPen(QPen(QColor(COLORS["accent"]), 2))
                painter.drawRect(QRectF(point.x() - scale * .5, point.y() - scale * .5, scale, scale))
            painter.drawImage(target, frame)
        if not self.foreground.isNull():
            painter.drawImage(map_rect, self.foreground)

        for index in order:
            actor = self.actors[index]
            if index in markers:
                self._paint_marker(painter, index, markers[index])
            if index == self.selected and self.facing_markers:
                dx, dy = ((0, -1), (1, 0), (0, 1), (-1, 0))[self._facing(actor)]
                if index in markers:
                    rect = markers[index]
                    if dx == 0 and dy < 0:
                        base = QPointF(rect.center().x(), rect.top() - 2)
                    elif dx == 0 and dy > 0:
                        base = QPointF(rect.center().x(), rect.bottom() + 2)
                    elif dx > 0 and dy == 0:
                        base = QPointF(rect.right() + 2, rect.center().y())
                    else:
                        base = QPointF(rect.left() - 2, rect.center().y())
                    tip = base + QPointF(dx * 7.0, dy * 7.0)
                    cross = QPointF(-dy * 4.0, dx * 4.0)
                else:
                    point = self.tile_point(actor.get("x", 0), actor.get("y", 0))
                    base = point + QPointF(0, scale * .4)
                    tip = base + QPointF(dx * min(20, scale * .65), dy * min(20, scale * .65))
                    cross = QPointF(-dy * 3.5, dx * 3.5)
                painter.save()
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.setPen(QPen(QColor(COLORS["outline"]), 1))
                painter.setBrush(QColor(COLORS["accent"]))
                painter.drawPolygon(QPolygonF([tip, base + cross, base - cross]))
                painter.restore()
        if notice:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setFont(ui_font(11))
            metrics = painter.fontMetrics()
            pill = QColor(COLORS["paper"])
            pill.setAlpha(238)
            painter.setPen(QPen(QColor(COLORS["rule_strong"]), 1))
            painter.setBrush(pill)
            painter.drawRoundedRect(notice_rect, 5, 5)
            painter.setPen(QColor(COLORS["muted"]))
            painter.drawText(notice_rect.adjusted(11, 0, -11, 0), Qt.AlignmentFlag.AlignVCenter,
                             metrics.elidedText(notice, Qt.TextElideMode.ElideRight, max(1, int(notice_rect.width() - 22))))
            painter.restore()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(COLORS["canvas_frame"]), 1))
        painter.drawRect(viewport.adjusted(0.5, 0.5, -0.5, -0.5))
        painter.restore()
        painter.setFont(ui_font(12, bold=True))
        painter.setPen(QColor(COLORS["text"]))
        if self.header_visible:
            painter.drawText(QRectF(12, 5, max(1, self.width() - 24), 18), Qt.AlignmentFlag.AlignVCenter,
                             painter.fontMetrics().elidedText(self.preview_note, Qt.TextElideMode.ElideRight, max(1, self.width() - 24)))
            painter.setFont(ui_font(10))
            painter.setPen(QColor(COLORS["muted"]))
            painter.drawText(QRectF(12, 23, max(1, self.width() - 24), 17), Qt.AlignmentFlag.AlignVCenter,
                             painter.fontMetrics().elidedText(self.source_note, Qt.TextElideMode.ElideRight, max(1, self.width() - 24)))
        if self.actors:
            actor = self.actors[self.selected]
            missing = " · artwork unavailable" if frames[self.selected].isNull() else ""
            caption = f"{self.actor_name(self.selected)} · tile {actor.get('x', 0)}, {actor.get('y', 0)}{missing}"
        else:
            caption = self.empty_caption
        painter.setFont(ui_font(11))
        help_text = "Scroll to zoom · Space + drag to pan"
        available = max(1, self.width() - 24)
        help_width = painter.fontMetrics().horizontalAdvance(help_text) + 24
        if available > help_width + 280:
            painter.setPen(QColor(COLORS["muted"]))
            painter.drawText(QRectF(self.width() - help_width - 12, self.height() - 28, help_width, 24),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, help_text)
            available -= help_width
        painter.setPen(QColor(COLORS["text"]))
        painter.drawText(QRectF(12, self.height() - 28, available, 24), Qt.AlignmentFlag.AlignVCenter,
                         painter.fontMetrics().elidedText(caption, Qt.TextElideMode.ElideRight, available))
        painter.end()
