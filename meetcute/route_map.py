"""A routine's stops on the map of their place: click where the character stands."""
from __future__ import annotations

from functools import partial
import math

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, QThreadPool, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from .skin import COLORS, ui_font
from .stage_canvas import StageCanvas, image_from_pixels
from .widgets import button, label

FACINGS = (("up", "↑"), ("right", "→"), ("down", "↓"), ("left", "←"))
_MIN_READABLE_TILE_PX = 10.0


def _safe_int(val, default=0):
    if isinstance(val, bool) or val is None:
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _stop_name(row):
    return f"stop{row}"


def _no_map(location, note):
    return {"image": None, "foreground": None, "map_size": None, "label": location or "No place", "note": note}


class _ElidingPlaceLabel(QLabel):
    """Single-line place heading that right-elides without clipping sibling toolbar controls."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setObjectName("sectionTitle")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setToolTip(text)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text or "")

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self):
        base = super().sizeHint()
        text = self.text()
        if not text:
            return base
        width = self.fontMetrics().horizontalAdvance(text) + 2 * self.margin() + 4
        return QSize(max(base.width(), width), base.height())

    def displayed_text(self, width=None):
        text = self.text()
        if not text:
            return ""
        if width is None:
            rect = self.contentsRect()
            margin = self.margin()
            width = rect.width() - 2 * margin
        if width <= 0:
            return ""
        metrics = self.fontMetrics()
        if metrics.horizontalAdvance(text) <= width:
            return text
        return metrics.elidedText(text, Qt.TextElideMode.ElideRight, width)

    def paintEvent(self, event):
        painter = QPainter(self)
        self.drawFrame(painter)
        rect = self.contentsRect()
        margin = self.margin()
        if margin:
            rect = rect.adjusted(margin, margin, -margin, -margin)
        display = self.displayed_text(rect.width())
        if display:
            self.style().drawItemText(
                painter,
                rect,
                int(self.alignment() | Qt.TextFlag.TextSingleLine),
                self.palette(),
                self.isEnabled(),
                display,
                self.foregroundRole(),
            )
        painter.end()


class _MapRelay(QObject):
    """Carries a finished map from the loading thread back to the panel."""

    ready = Signal(int, object)


def _load_map(relay, token, location, job):
    try:
        result = job()
        result = {**result, "image": image_from_pixels(result["image"]),
                  "foreground": image_from_pixels(result.get("foreground"))}
    except Exception as exc:

        result = _no_map(location, f"This map couldn't be read: {exc}")
    try:
        relay.ready.emit(token, result)
    except RuntimeError:
        pass


class RouteCanvas(StageCanvas):
    """Stops on one place, numbered in routine order and joined by dotted lines."""

    guard_unfocused_click = False

    def __init__(self, parent=None, *, compact=False):
        super().__init__(parent)
        self._compact = compact
        self.rows = []
        self.setAccessibleName("Routine map. Click a tile to move the selected stop there, or drag a stop.")

    def sizeHint(self):
        return QSize(520, 200) if self._compact else QSize(560, 224)

    def _is_bed_location(self):
        text = (self.location_label or "").strip().casefold()
        return text == "bed" or "farmhouse bed" in text

    @property
    def empty_caption(self):
        if self._is_bed_location():
            return "Farmhouse bed · tile coordinates and facing aren't used."
        return "Select a stop to place it on the map."

    def route_labels(self):
        return {actor["name"]: str(row + 1) for actor, row in zip(self.actors, self.rows)}

    def consecutive_legs(self):
        """Pairs of actor indices that are consecutive stops on this map."""
        return [(i, i + 1) for i in range(len(self.rows) - 1) if self.rows[i + 1] == self.rows[i] + 1]

    def badge_rects(self):
        """Non-overlapping stop number badge rectangles in widget coordinates."""
        scale = self.geometry_grid()[2]
        placed = []
        rects = []
        for actor, row in zip(self.actors, self.rows):
            point = self.tile_point(actor.get("x", 0), actor.get("y", 0))
            width = 22 if row + 1 >= 10 else 18
            badge = QRectF(point.x() + scale * 0.35, point.y() - scale * 1.55, width, 16)
            step = 0
            while any(badge.intersects(other) for other in placed) and step < 16:
                badge.translate(width + 3, 0)
                step += 1
            placed.append(badge)
            rects.append(badge)
        return rects

    def paint_order(self):

        return sorted(range(len(self.actors)),
                      key=lambda index: (self.actors[index].get("y", 0), index == self.selected, index))

    def _paint_empty_backdrop(self, painter, viewport, left, top, scale, ox, oy):
        margin_x = min(22.0, viewport.width() * 0.08)
        margin_bottom = min(18.0, viewport.height() * 0.09)
        show_notice = bool(self.actors or self._is_bed_location())
        margin_top = 46.0 if show_notice and viewport.height() >= 140 else min(20.0, viewport.height() * 0.1)
        frame = viewport.adjusted(margin_x, margin_top, -margin_x, -margin_bottom)
        if frame.width() < 48 or frame.height() < 48:
            return
        self._paint_blueprint_interior(painter, frame, left, top, scale, ox, oy)
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(COLORS["rule"]), 1))
        painter.drawRect(frame.adjusted(0.5, 0.5, -0.5, -0.5))
        self._paint_corner_brackets(painter, frame)
        if not self.actors:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            title_font = ui_font(13, bold=True)
            hint_font = ui_font(11)
            painter.setFont(title_font)
            title_h = painter.fontMetrics().height()
            painter.setFont(hint_font)
            hint_h = painter.fontMetrics().height()
            total_h = title_h + 6 + hint_h
            top_y = frame.center().y() - total_h / 2
            text_rect = frame.adjusted(18, 0, -18, 0)
            if self._is_bed_location():
                title_text = "Farmhouse bed"
                hint_source = "Returns home automatically at night · tile coordinates and facing aren't used"
            else:
                title_text = "Choose a stop"
                hint_source = "Select a stop in the table to view or place it on the map"
            painter.setFont(title_font)
            painter.setPen(QColor(COLORS["text"]))
            painter.drawText(
                QRectF(text_rect.left(), top_y, text_rect.width(), title_h),
                Qt.AlignmentFlag.AlignCenter,
                title_text,
            )
            painter.setFont(hint_font)
            painter.setPen(QColor(COLORS["muted"]))
            hint = painter.fontMetrics().elidedText(
                hint_source,
                Qt.TextElideMode.ElideRight,
                max(1, int(text_rect.width())),
            )
            painter.drawText(
                QRectF(text_rect.left(), top_y + title_h + 6, text_rect.width(), hint_h),
                Qt.AlignmentFlag.AlignCenter,
                hint,
            )
        painter.restore()

    def _canvas_notice(self, map_rect, viewport):
        if self.background.isNull():
            if self._is_bed_location():
                return "Farmhouse bed · returns automatically at night"
            if not self.actors:
                return ""
            return "No map picture yet · click a tile to place stops"
        if not map_rect.intersects(viewport):
            return "Outside the map · use Fit map to return"
        return ""

    def _paint_route_legs(self, painter, scale):
        if not self.actors:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        points = [self.tile_point(actor.get("x", 0), actor.get("y", 0)) for actor in self.actors]
        line_width = max(1.5, min(3.0, scale / 8))
        halo = QColor(COLORS["paper"])
        halo.setAlpha(185)
        accent = QColor(COLORS["accent"])
        accent.setAlpha(220)
        outline = QColor(COLORS["outline"])
        for start_index, end_index in self.consecutive_legs():
            start, end = points[start_index], points[end_index]
            dx, dy = end.x() - start.x(), end.y() - start.y()
            distance = math.hypot(dx, dy)
            if distance < 1e-3:
                continue
            painter.setPen(QPen(halo, line_width + 2.0, Qt.PenStyle.DashLine))
            painter.drawLine(start, end)
            painter.setPen(QPen(accent, line_width, Qt.PenStyle.DashLine))
            painter.drawLine(start, end)
            if distance >= 12.0:
                ux, uy = dx / distance, dy / distance
                arrow_len = max(7.0, min(11.0, scale * 0.38))
                arrow_half = arrow_len * 0.52
                mid = QPointF(start.x() + dx * 0.56, start.y() + dy * 0.56)
                tip = QPointF(mid.x() + ux * (arrow_len * 0.5), mid.y() + uy * (arrow_len * 0.5))
                tail = QPointF(mid.x() - ux * (arrow_len * 0.5), mid.y() - uy * (arrow_len * 0.5))
                perp = QPointF(-uy * arrow_half, ux * arrow_half)
                painter.setPen(QPen(outline, 1.0))
                painter.setBrush(QColor(COLORS["accent"]))
                painter.drawPolygon(QPolygonF([tip, tail + perp, tail - perp]))
        painter.restore()

    def _paint_route_badges(self, painter):
        if not self.actors:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        outline = QColor(COLORS["outline"])
        badges = self.badge_rects()
        for index, (badge, row) in enumerate(zip(badges, self.rows)):
            selected = index == self.selected
            painter.setFont(ui_font(11, bold=selected))
            border_color = outline if selected else QColor(COLORS["rule_strong"])
            painter.setPen(QPen(border_color, 1.5 if selected else 1.0))
            painter.setBrush(QColor(COLORS["accent_pin"] if selected else COLORS["paper"]))
            painter.drawRoundedRect(badge, 3, 3)
            painter.setPen(QColor("#ffffff" if selected else COLORS["text"]))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(row + 1))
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
            for column in range(math.floor(left), math.ceil(left + viewport.width() / scale) + 1, stride):
                x = ox + (column - left) * scale
                painter.drawLine(QPointF(x, viewport.top()), QPointF(x, viewport.bottom()))
            for row in range(math.floor(top), math.ceil(top + viewport.height() / scale) + 1, stride):
                y = oy + (row - top) * scale
                painter.drawLine(QPointF(viewport.left(), y), QPointF(viewport.right(), y))

        self._paint_camera_guide(painter, scale, notice_rect=notice_rect, occupied=actor_rects)
        self._paint_route_legs(painter, scale)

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

        self._paint_route_badges(painter)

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


class RouteMapPanel(QWidget):
    """The selected stop's place, its stops, facing buttons and zoom/fit controls."""

    stopSelected = Signal(int)
    stopMoved = Signal(int, int, int)
    facingChosen = Signal(int, str)
    gestureStarted = Signal()
    gestureFinished = Signal()

    def __init__(self, parent=None, *, compact=False):
        super().__init__(parent)
        self.map_source = None
        self.sprite = None
        self.loading = False
        self._location = None
        self._selected_row = None
        self._token = 0
        self._relay = _MapRelay(self)
        self._relay.ready.connect(self._map_ready)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)
        heading = QHBoxLayout()
        heading.setSpacing(4)
        self.place_label = _ElidingPlaceLabel("Choose a stop")
        heading.addWidget(self.place_label, 1)
        self.zoom_out_button = button("−", lambda: self.canvas.zoom_by(0.8), "quiet")
        self.zoom_out_button.setAccessibleName("Zoom out routine map")
        self.zoom_out_button.setToolTip("Zoom out")
        self.zoom_in_button = button("+", lambda: self.canvas.zoom_by(1.25), "quiet")
        self.zoom_in_button.setAccessibleName("Zoom in routine map")
        self.zoom_in_button.setToolTip("Zoom in")
        self.fit_stops_button = button("Fit stops", self.fit_stops, "quiet")
        self.fit_stops_button.setToolTip("Zoom to the stops on this map")
        self.fit_button = button("Fit map", self.fit, "quiet")
        self.fit_button.setToolTip("Show the whole map")
        for control in (self.zoom_out_button, self.zoom_in_button, self.fit_stops_button, self.fit_button):
            control.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            heading.addWidget(control)
        root.addLayout(heading)
        self.canvas = RouteCanvas(compact=compact)
        self.canvas.header_visible = False
        self.canvas.setMinimumHeight(185 if compact else 210)
        root.addWidget(self.canvas, 1)
        controls = QHBoxLayout()
        controls.setSpacing(4)
        controls.addWidget(label("Facing", "muted"))
        self.facing_buttons = {}
        for facing, arrow in FACINGS:
            widget = QToolButton()
            widget.setObjectName("painterToggle")
            widget.setText(arrow)
            widget.setCheckable(True)
            widget.setAccessibleName(f"Face {facing}")
            widget.setToolTip(f"Stand facing {facing}")
            widget.clicked.connect(lambda _=False, facing=facing: self._face(facing))
            controls.addWidget(widget)
            self.facing_buttons[facing] = widget
        controls.addStretch()
        root.addLayout(controls)
        self.note = label("", "hint", True)
        root.addWidget(self.note)
        self.canvas.actorSelected.connect(self._actor_selected)
        self.canvas.actorMoved.connect(self._actor_moved)
        self.canvas.gestureStarted.connect(self.gestureStarted)
        self.canvas.gestureFinished.connect(self.gestureFinished)
        self._set_enabled(False)

    def _set_enabled(self, enabled):
        for widget in self.facing_buttons.values():
            widget.setEnabled(enabled)
        self.zoom_out_button.setEnabled(enabled)
        self.zoom_in_button.setEnabled(enabled)
        self.fit_stops_button.setEnabled(enabled)
        self.fit_button.setEnabled(enabled)

    def _sync_facing_buttons(self, facing):
        normalized = str(facing).lower() if facing is not None else ""
        if normalized in ("0", "1", "2", "3"):
            normalized = ("up", "right", "down", "left")[int(normalized)]
        for key, widget in self.facing_buttons.items():
            widget.setChecked(key == normalized)

    def set_map_source(self, source):
        """``source(location)`` returns a job that makes a ``load_route_map`` result.

        Jobs run away from the UI thread, since a large game map takes a moment to draw.
        """
        self.map_source = source
        self._location = None
        self._token += 1
        self.loading = False

    def set_sprite(self, image):
        self.sprite = image if image is not None and not image.isNull() else None

    def fit(self):
        self.canvas.fit_map()

    def fit_stops(self):
        self.canvas.fit()

    def _auto_fit_map(self, map_size):
        viewport = self.canvas.scene_rect()
        width, height = map_size
        full_scale = min(viewport.width() / max(1, width), viewport.height() / max(1, height))
        if full_scale < _MIN_READABLE_TILE_PX and self.canvas.actors:
            self.canvas.fit()
        else:
            self.canvas.fit_map()

    def _load_place(self, location):
        self._location = location
        self._token += 1
        if isinstance(location, str) and location.strip().lower() == "bed":
            self.loading = False
            self._show_place(_no_map("Bed", "Returns to their farmhouse bed at night."))
            return
        job = self.map_source(location) if self.map_source is not None and location else None
        if job is None:
            self.loading = False
            self._show_place(_no_map(location, f"Connect your game to see {location}." if location
                                     else "Choose a place for this stop."))
            return
        self.loading = True
        self._show_place(_no_map(location, f"Loading the map of {location}…"))
        QThreadPool.globalInstance().start(partial(_load_map, self._relay, self._token, location, job))

    def _show_place(self, result):
        location = result["label"] or self._location
        self.place_label.setText(location)
        self.note.setText(result["note"])
        self.canvas.set_scene_preview(background=result["image"], map_size=result["map_size"], sprites=self.canvas.sprites,
                                      location_label=location, source_note=result["note"],
                                      foreground=result.get("foreground"))

    def _map_ready(self, token, result):
        if token != self._token:
            return
        self.loading = False
        self._show_place(result)
        if result["map_size"] is not None:
            self._auto_fit_map(result["map_size"])

    def show_bed(self, selected_row, *, title="Farmhouse bed (returns home)",
                 note="Returns to the farmhouse bed at this time. Tile coordinates and facing aren't used."):
        """Display the farmhouse bed notice without resetting to Choose a stop."""
        self._token += 1
        self._location = "bed"
        self.loading = False
        self._selected_row = selected_row
        self.canvas.rows = []
        self.canvas.load([])
        self.canvas.set_scene_preview(
            background=None, map_size=None, sprites={},
            location_label=title, source_note=note, foreground=None,
        )
        self.place_label.setText(title)
        self.note.setText(note)
        self._sync_facing_buttons(None)
        self._set_enabled(False)

    def show_route(self, records, selected_row):
        """Show the selected stop's place and every stop there."""
        if selected_row is None or not 0 <= selected_row < len(records):
            self._token += 1
            self._location = None
            self.loading = False
            self._selected_row = None
            self.canvas.rows = []
            self.canvas.load([])
            self.canvas.set_scene_preview(background=None, map_size=None, sprites={},
                                          location_label="Choose a stop", source_note="", foreground=None)
            self.place_label.setText("Choose a stop")
            self.note.setText("")
            self._sync_facing_buttons(None)
            self._set_enabled(False)
            return
        location = records[selected_row].get("location", "")
        fresh = location != self._location
        if fresh:
            self._load_place(location)
        rows = [row for row, record in enumerate(records) if record.get("location", "") == location]
        actors = [{"name": _stop_name(row), "x": _safe_int(records[row].get("x", 0)),
                   "y": _safe_int(records[row].get("y", 0)), "facing": records[row].get("facing", "down")}
                  for row in rows]
        self.canvas.rows = rows
        self.canvas.names = {_stop_name(row): f"Stop {row + 1}" for row in rows}
        if self.sprite is not None:
            self.canvas.sprites = {_stop_name(row): self.sprite for row in rows}
        else:
            self.canvas.sprites = {}
        self.canvas.selected = rows.index(selected_row)
        self.canvas.load(actors, fit=False)
        if fresh:
            self.canvas.fit()
        self._selected_row = selected_row
        self._sync_facing_buttons(records[selected_row].get("facing", "down"))
        self._set_enabled(True)

    def _actor_selected(self, index):
        if 0 <= index < len(self.canvas.rows):
            self._selected_row = self.canvas.rows[index]
            self._sync_facing_buttons(self.canvas.actors[index].get("facing", "down"))
            self.stopSelected.emit(self._selected_row)

    def _actor_moved(self, index, x, y):
        if 0 <= index < len(self.canvas.rows):
            self.stopMoved.emit(self.canvas.rows[index], x, y)

    def _face(self, facing):
        if self._selected_row is None or not self.canvas.actors:
            return
        self.canvas.actors[self.canvas.selected]["facing"] = facing
        self._sync_facing_buttons(facing)
        self.canvas.update()
        self.facingChosen.emit(self._selected_row, facing)
