"""RoutineStageCanvas — specialized StageCanvas subclass for Daily Routine & Festivals Studio.

Renders Stardew Valley routine visuals cleanly on top of StageCanvas without modifying
the Event Studio's StageCanvas behavior:
- Real vanilla villager crowd sprites (loaded from local Stardew Content XNBs)
- Numbered multi-stop A* route polylines & directional chevrons
- ``square_W_H`` wandering box zone visualization
- Festival ``advancedMove`` patrol polylines + click-to-add patrol waypoint mode
- Winter Star ``secretSanta`` walkway danger-zone highlight
- Temporary festival actors / props (``addTemporaryActor``)
- Live 3-phase animation playback (intro -> loop -> outro) with flip, pixel offset,
  ``extendSourceRect``, ``laying_down``, and emote bubbles
- Direct manipulation: click stop to select, drag to move tile, Shift+drag to adjust pixel offset
"""
from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QTransform,
)

from meetcute.skin import COLORS, ui_font
from meetcute.stage_canvas import (
    COLLISION_PASSABLE,
    StageCanvas,
    _paint_emote_glyph,
)

FACING_MAP = {"up": 0, "right": 1, "down": 2, "left": 3, 0: 0, 1: 1, 2: 2, 3: 3}
FACING_IDLE_FRAME = {0: 8, 1: 4, 2: 0, 3: 12}


class RoutineStageCanvas(StageCanvas):
    """Interactive map canvas tailored to Daily Routine, Festivals, and Special Days."""

    routineStopSelected = Signal(int)
    routineStopMoved = Signal(int, int, int)
    routineOffsetChanged = Signal(int, int)
    patrolTileClicked = Signal(int, int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent, studio_mode=False)
        self._routine_mode: bool = True
        self._routine_stops: list[dict[str, Any]] = []
        self._routine_selected_index: int = -1
        self._routine_paths: tuple[tuple[tuple[int, int], ...], ...] = ()
        self._wander_rect: tuple[int, int, int, int] | None = None
        self._patrol_points: tuple[tuple[int, int, int], ...] = ()
        self._highlight_tiles: tuple[tuple[int, int, str], ...] = ()
        self._temp_actors: list[dict[str, Any]] = []
        self._crowd_actors: list[dict[str, Any]] = []
        self._show_crowd: bool = True
        self._patrol_pick_mode: bool = False

        # Drag state for routine stops & Shift+Drag pixel offsets
        self._routine_dragging: bool = False
        self._routine_drag_stop_idx: int = -1
        self._routine_drag_tile_offset: QPointF = QPointF()
        self._routine_offset_dragging: bool = False
        self._routine_offset_start_pos: QPointF = QPointF()
        self._routine_offset_start_px: tuple[int, int] = (0, 0)
        self._routine_offset_live_px: tuple[int, int] = (0, 0)
        self._hovered_crowd_name: str = ""

        # Live clip playback on selected stop
        self._clip_playing: bool = False
        self._clip_intro: tuple[int, ...] = ()
        self._clip_loop: tuple[int, ...] = (0,)
        self._clip_outro: tuple[int, ...] = ()
        self._clip_phase: str = "loop"
        self._clip_pos: int = 0
        self._clip_loop_repeats: int = 0
        self._clip_should_loop: bool = True
        self._clip_flip: bool = False
        self._clip_offset: tuple[int, int] = (0, 0)
        self._clip_laying_down: bool = False
        self._clip_extend: tuple[int, int] = (0, 0)
        self._clip_timer = QTimer(self)
        self._clip_timer.timeout.connect(self._advance_clip_frame)

        self.setMouseTracking(True)
        self.set_camera_guide_visible(False)

    # ------------------------------------------------------------------
    # Public API used by RoutineStudioPage
    # ------------------------------------------------------------------

    def set_routine_overlay(
        self,
        stops: list[dict[str, Any]],
        *,
        selected_index: int = -1,
        paths: tuple[tuple[tuple[int, int], ...], ...] = (),
        wander_rect: tuple[int, int, int, int] | None = None,
        patrol_points: tuple[tuple[int, int, int], ...] = (),
        highlight_tiles: tuple[tuple[int, int, str], ...] = (),
        temp_actors: tuple[dict[str, Any], ...] | list[dict[str, Any]] = (),
        routine_mode: bool = True,
    ) -> None:
        self._routine_mode = bool(routine_mode)
        self._routine_stops = [dict(s) for s in stops]
        self._routine_selected_index = int(selected_index)
        self._routine_paths = tuple(tuple((int(p[0]), int(p[1])) for p in path) for path in paths)
        self._wander_rect = tuple(int(v) for v in wander_rect) if wander_rect is not None else None
        norm_patrol: list[tuple[int, int, int]] = []
        for pt in patrol_points:
            if len(pt) >= 3:
                norm_patrol.append((int(pt[0]), int(pt[1]), int(pt[2])))
            elif len(pt) == 2:
                norm_patrol.append((int(pt[0]), int(pt[1]), 0))
        self._patrol_points = tuple(norm_patrol)
        self._highlight_tiles = tuple(
            (int(t[0]), int(t[1]), str(t[2]) if len(t) > 2 else "") for t in highlight_tiles
        )
        self._temp_actors = [dict(t) for t in temp_actors]
        self.update()

    def clear_routine_overlay(self) -> None:
        self._routine_stops = []
        self._routine_selected_index = -1
        self._routine_paths = ()
        self._wander_rect = None
        self._patrol_points = ()
        self._highlight_tiles = ()
        self._temp_actors = []
        self.stop_routine_clip_preview()
        self.update()

    def set_crowd_actors(self, crowd_dicts: list[dict[str, Any]], *, show_crowd: bool = True) -> None:
        self._crowd_actors = [dict(c) for c in crowd_dicts]
        self._show_crowd = bool(show_crowd)
        self.update()

    def set_show_crowd(self, show: bool) -> None:
        self._show_crowd = bool(show)
        self.update()

    def set_patrol_pick_mode(self, enabled: bool) -> None:
        self._patrol_pick_mode = bool(enabled)
        if self._patrol_pick_mode:
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.unsetCursor()
        self.update()

    def start_routine_clip_preview(
        self,
        *,
        loop_frames: tuple[int, ...] = (0,),
        intro_frames: tuple[int, ...] = (),
        outro_frames: tuple[int, ...] = (),
        frame_ms: int = 150,
        flip: bool = False,
        pixel_offset: tuple[int, int] = (0, 0),
        laying_down: bool = False,
        extend_source_rect: tuple[int, int] = (0, 0),
        loop: bool = True,
    ) -> None:
        self._clip_intro = tuple(int(f) for f in intro_frames)
        self._clip_loop = tuple(int(f) for f in loop_frames) or (0,)
        self._clip_outro = tuple(int(f) for f in outro_frames)
        self._clip_should_loop = bool(loop)
        self._clip_flip = bool(flip)
        self._clip_offset = (int(pixel_offset[0]), int(pixel_offset[1]))
        self._clip_laying_down = bool(laying_down)
        self._clip_extend = (int(extend_source_rect[0]), int(extend_source_rect[1]))
        self._clip_phase = "intro" if self._clip_intro else "loop"
        self._clip_pos = 0
        self._clip_loop_repeats = 0
        self._clip_playing = True
        self._clip_timer.start(max(45, int(frame_ms or 150)))
        self.update()

    def stop_routine_clip_preview(self) -> None:
        self._clip_playing = False
        self._clip_timer.stop()
        self.update()

    def _advance_clip_frame(self) -> None:
        if not self._clip_playing:
            self._clip_timer.stop()
            return
        if self._clip_phase == "intro":
            if self._clip_pos + 1 < len(self._clip_intro):
                self._clip_pos += 1
            else:
                self._clip_phase = "loop"
                self._clip_pos = 0
                self._clip_loop_repeats = 0
        elif self._clip_phase == "loop":
            if self._clip_pos + 1 < len(self._clip_loop):
                self._clip_pos += 1
            else:
                self._clip_loop_repeats += 1
                if self._clip_outro and self._clip_loop_repeats >= 3:
                    self._clip_phase = "outro"
                    self._clip_pos = 0
                elif self._clip_should_loop:
                    self._clip_pos = 0
                else:
                    self._clip_pos = len(self._clip_loop) - 1
        elif self._clip_phase == "outro":
            if self._clip_pos + 1 < len(self._clip_outro):
                self._clip_pos += 1
            elif self._clip_should_loop:
                self._clip_phase = "intro" if self._clip_intro else "loop"
                self._clip_pos = 0
                self._clip_loop_repeats = 0
        self.update()

    def _active_clip_frame(self) -> int:
        if self._clip_phase == "intro" and self._clip_intro:
            return self._clip_intro[min(self._clip_pos, len(self._clip_intro) - 1)]
        if self._clip_phase == "outro" and self._clip_outro:
            return self._clip_outro[min(self._clip_pos, len(self._clip_outro) - 1)]
        return self._clip_loop[min(self._clip_pos, len(self._clip_loop) - 1)]

    def fit(self) -> None:
        """Frame routine stops (and patrol/wander area) at a crisp, readable scale."""
        if not self._routine_mode or not self._routine_stops:
            super().fit()
            return
        xs = [int(s.get("x", 0)) for s in self._routine_stops]
        ys = [int(s.get("y", 0)) for s in self._routine_stops]
        for px, py, _ in self._patrol_points:
            xs.append(px)
            ys.append(py)
        for ta in self._temp_actors:
            xs.append(int(ta.get("x", 0)))
            ys.append(int(ta.get("y", 0)))
        if self._wander_rect is not None:
            wx, wy, ww, wh = self._wander_rect
            xs.extend([wx - ww // 2, wx + ww // 2 + 1])
            ys.extend([wy - wh // 2, wy + wh // 2 + 1])
        # Keep framing tight around the selected stop if stops span a huge map (> 34 tiles)
        span_x = max(xs) - min(xs)
        span_y = max(ys) - min(ys)
        if span_x > 34 or span_y > 26:
            sel = self._selected_stop_dict()
            if sel is not None:
                cx, cy = float(sel.get("x", 0)) + 0.5, float(sel.get("y", 0)) + 0.5
                columns, rows = 22.0, 15.0
                self.bounds = (cx - columns / 2.0, cy - rows / 2.0, columns, rows)
                self.zoom_factor = 1.0
                self._view_changed()
                return
        columns = max(18.0, float(span_x) + 8.0)
        rows = max(13.0, float(span_y) + 7.0)
        cx = (min(xs) + max(xs) + 1.0) / 2.0
        cy = (min(ys) + max(ys) + 1.0) / 2.0
        self.bounds = (cx - columns / 2.0, cy - rows / 2.0, columns, rows)
        self.zoom_factor = 1.0
        self._view_changed()

    def ensure_selected_visible(self) -> None:
        """Pan gently only if the selected routine stop is completely outside the viewport."""
        sel = self._selected_stop_dict()
        if sel is None:
            return
        pt = self.tile_point(sel.get("x", 0), sel.get("y", 0))
        vp = self.scene_rect().adjusted(28, 28, -28, -28)
        if not vp.isEmpty() and not vp.contains(pt):
            left, top, scale, ox, oy = self.geometry_grid()
            dx = (vp.center().x() - pt.x()) / max(1.0, scale)
            dy = (vp.center().y() - pt.y()) / max(1.0, scale)
            bx, by, bw, bh = self.bounds
            self.bounds = (bx - dx, by - dy, bw, bh)
            self._view_changed()

    # ------------------------------------------------------------------
    # Geometry helpers
    # ------------------------------------------------------------------

    def _selected_stop_dict(self) -> dict[str, Any] | None:
        for s in self._routine_stops:
            if int(s.get("index", -1)) == self._routine_selected_index:
                return s
        return self._routine_stops[0] if self._routine_stops else None

    def _stop_rect(self, stop: dict[str, Any], *, scale: float | None = None) -> QRectF:
        if scale is None:
            scale = self.geometry_grid()[2]
        point = self.tile_point(stop.get("x", 0), stop.get("y", 0))
        is_sel = int(stop.get("index", -1)) == self._routine_selected_index
        ext_w, ext_h = (
            self._clip_extend
            if (is_sel and self._clip_playing)
            else tuple(stop.get("extend_source_rect") or (0, 0))
        )
        off_x, off_y = (
            self._routine_offset_live_px
            if (is_sel and self._routine_offset_dragging)
            else (
                self._clip_offset
                if (is_sel and self._clip_playing)
                else tuple(stop.get("pixel_offset") or (0, 0))
            )
        )
        # Pixel offset is in 64px-per-tile Stardew screen pixels (4x sprite px) for festival
        # positionOffset and 16px-per-tile for sprite offsets; scale proportionally at 16px = 1 tile.
        dx = float(off_x) * (scale / 16.0)
        dy = float(off_y) * (scale / 16.0)
        w = scale * (1.0 + max(0, int(ext_w)) / 16.0)
        h = scale * (2.0 + max(0, int(ext_h)) / 16.0)
        return QRectF(point.x() - w / 2.0 + dx, point.y() + scale * 0.5 - h + dy, w, h)

    def _stop_frame_image(self, stop: dict[str, Any]) -> QImage:
        sheet = stop.get("sheet_image")
        if not isinstance(sheet, QImage) or sheet.isNull():
            sheet = self.sprites.get(str(stop.get("name") or "$npc"))
        if not isinstance(sheet, QImage) or sheet.isNull():
            return QImage()
        is_sel = int(stop.get("index", -1)) == self._routine_selected_index
        if is_sel and self._clip_playing:
            frame_idx = self._active_clip_frame()
            flip = self._clip_flip
            ext_w, ext_h = self._clip_extend
        else:
            raw_frame = stop.get("frame")
            if raw_frame is None:
                facing = FACING_MAP.get(stop.get("facing", "down"), 2)
                frame_idx = FACING_IDLE_FRAME.get(facing, 0)
            else:
                frame_idx = int(raw_frame)
            flip = bool(stop.get("flip", False))
            ext_w, ext_h = tuple(stop.get("extend_source_rect") or (0, 0))

        fw = max(16, 16 + max(0, int(ext_w)))
        fh = max(32, 32 + max(0, int(ext_h)))
        cols = max(1, sheet.width() // 16)
        sx = (frame_idx % cols) * 16
        sy = (frame_idx // cols) * 32
        if sx >= sheet.width() or sy >= sheet.height():
            sx, sy = 0, 0
        cw = min(fw, sheet.width() - sx)
        ch = min(fh, sheet.height() - sy)
        img = sheet.copy(sx, sy, cw, ch)
        if flip:
            img = self._flip_qimage(img)
        return img

    def _hit_stop_at(self, pos: QPointF) -> dict[str, Any] | None:
        scale = self.geometry_grid()[2]
        # Prefer selected stop on top, then reverse Y order
        ordered = sorted(
            self._routine_stops,
            key=lambda s: (
                int(s.get("index", -1)) == self._routine_selected_index,
                float(s.get("y", 0)),
            ),
            reverse=True,
        )
        for stop in ordered:
            rect = self._stop_rect(stop, scale=scale).adjusted(-6, -18, 6, 6)
            if rect.contains(pos):
                return stop
        return None

    def _hit_crowd_at(self, pos: QPointF) -> str:
        if not self._show_crowd or not self._crowd_actors:
            return ""
        scale = self.geometry_grid()[2]
        for actor in self._crowd_actors:
            pt = self.tile_point(actor.get("x", 0), actor.get("y", 0))
            rect = QRectF(pt.x() - scale * 0.55, pt.y() - scale * 1.4, scale * 1.1, scale * 2.0)
            if rect.contains(pos):
                name = str(actor.get("npc_name") or "")
                act = str(actor.get("activity") or "").strip()
                return f"{name} ({act})" if act else name
        return ""

    # ------------------------------------------------------------------
    # Mouse & Keyboard Events (Routine Mode)
    # ------------------------------------------------------------------

    def mousePressEvent(self, event) -> None:
        if not self._routine_mode:
            super().mousePressEvent(event)
            return
        pos = event.position()
        if not self.scene_rect().contains(pos):
            return
        self.setFocus()

        if event.button() == Qt.MouseButton.MiddleButton or (
            event.button() == Qt.MouseButton.LeftButton and self._space_pressed
        ):
            self.panning = True
            self._pan_button = event.button()
            self._pan_position = pos
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        if self._patrol_pick_mode:
            tile = self.tile_at(pos)
            if tile is not None:
                self.patrolTileClicked.emit(int(tile[0]), int(tile[1]))
            event.accept()
            return

        hit = self._hit_stop_at(pos)
        if hit is not None:
            stop_idx = int(hit.get("index", 0))
            if stop_idx != self._routine_selected_index:
                self._routine_selected_index = stop_idx
                self.routineStopSelected.emit(stop_idx)
                self.update()
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                off = tuple(hit.get("pixel_offset") or (0, 0))
                self._routine_offset_dragging = True
                self._routine_offset_start_pos = pos
                self._routine_offset_start_px = (int(off[0]), int(off[1]))
                self._routine_offset_live_px = (int(off[0]), int(off[1]))
                self.setCursor(Qt.CursorShape.SizeAllCursor)
            else:
                self._routine_dragging = True
                self._routine_drag_stop_idx = stop_idx
                pt = self.tile_point(hit.get("x", 0), hit.get("y", 0))
                self._routine_drag_tile_offset = pos - pt
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        # Clicking empty map pans gracefully if there's only 1 stop? Better: click-to-place or pan?
        # Keep empty-space left-drag as pan when not hitting a stop so map exploration feels effortless!
        self.panning = True
        self._pan_button = Qt.MouseButton.LeftButton
        self._pan_position = pos
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if not self._routine_mode:
            super().mouseMoveEvent(event)
            return
        pos = event.position()
        if self.panning:
            self.pan_by(pos - self._pan_position)
            self._pan_position = pos
            return

        if self._routine_offset_dragging:
            scale = self.geometry_grid()[2]
            delta = pos - self._routine_offset_start_pos
            nx = round(self._routine_offset_start_px[0] + delta.x() * (16.0 / max(1.0, scale)))
            ny = round(self._routine_offset_start_px[1] + delta.y() * (16.0 / max(1.0, scale)))
            if (nx, ny) != self._routine_offset_live_px:
                self._routine_offset_live_px = (nx, ny)
                self.routineOffsetChanged.emit(nx, ny)
                self.update()
            return

        if self._routine_dragging:
            tile = self._drag_tile_at(pos - self._routine_drag_tile_offset)
            if tile is not None:
                tx, ty = int(tile[0]), int(tile[1])
                sel = self._selected_stop_dict()
                if sel is not None and (int(sel.get("x", 0)), int(sel.get("y", 0))) != (tx, ty):
                    sel["x"] = tx
                    sel["y"] = ty
                    self.routineStopMoved.emit(self._routine_drag_stop_idx, tx, ty)
                    self.update()
            return

        hovered = self._hit_crowd_at(pos)
        if hovered != self._hovered_crowd_name:
            self._hovered_crowd_name = hovered
            self.update()
        if not self._patrol_pick_mode and not self._space_pressed:
            if self._hit_stop_at(pos) is not None:
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.unsetCursor()

    def mouseReleaseEvent(self, event) -> None:
        if not self._routine_mode:
            super().mouseReleaseEvent(event)
            return
        had_drag = self._routine_dragging or self._routine_offset_dragging
        self._routine_dragging = False
        self._routine_drag_stop_idx = -1
        self._routine_offset_dragging = False
        if self.panning and (self._pan_button is None or event.button() == self._pan_button):
            self._finish_pan()
        if had_drag:
            self.gestureFinished.emit()
            if self._patrol_pick_mode:
                self.setCursor(Qt.CursorShape.CrossCursor)
            else:
                self.unsetCursor()
            self.update()

    def keyPressEvent(self, event) -> None:
        if not self._routine_mode:
            super().keyPressEvent(event)
            return
        if event.key() == Qt.Key.Key_Space:
            super().keyPressEvent(event)
            return
        delta = {
            Qt.Key.Key_Left: (-1, 0),
            Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Up: (0, -1),
            Qt.Key.Key_Down: (0, 1),
        }.get(event.key())
        if delta and not self.panning and not self._space_pressed:
            sel = self._selected_stop_dict()
            if sel is not None:
                nx = int(sel.get("x", 0)) + delta[0]
                ny = int(sel.get("y", 0)) + delta[1]
                if self.map_size is not None:
                    nx = max(0, min(self.map_size[0] - 1, nx))
                    ny = max(0, min(self.map_size[1] - 1, ny))
                sel["x"] = nx
                sel["y"] = ny
                self.routineStopMoved.emit(int(sel.get("index", 0)), nx, ny)
                self.update()
                event.accept()
                return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------
    # Painting (Routine Mode)
    # ------------------------------------------------------------------

    def paintEvent(self, event) -> None:
        if not self._routine_mode:
            super().paintEvent(event)
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.fillRect(self.rect(), QColor(COLORS["paper"]))
        left, top, scale, ox, oy = self.geometry_grid()
        viewport = self.scene_rect()
        map_rect = self.map_rect()

        painter.save()
        painter.setClipRect(viewport)
        painter.fillRect(viewport, QColor(COLORS["canvas_bg"]))

        if not self.background.isNull():
            painter.drawImage(map_rect, self.background)
            painter.setPen(QPen(QColor(COLORS["rule_strong"]), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(map_rect)
        else:
            self._paint_blueprint_interior(painter, viewport, left, top, scale, ox, oy)

        self._paint_collision_overlay(painter, viewport, left, top, scale, ox, oy)

        if self.grid_visible:
            grid_color = QColor(COLORS["outline"])
            grid_color.setAlpha(44)
            painter.setPen(QPen(grid_color, 1))
            stride = max(1, math.ceil(10 / max(1.0, scale)))
            col_start = (math.floor(left) // stride) * stride
            col_end = math.ceil(left + viewport.width() / max(1.0, scale))
            row_start = (math.floor(top) // stride) * stride
            row_end = math.ceil(top + viewport.height() / max(1.0, scale))
            for column in range(col_start, col_end + 1, stride):
                x = ox + (column - left) * scale
                painter.drawLine(QPointF(x, viewport.top()), QPointF(x, viewport.bottom()))
            for row in range(row_start, row_end + 1, stride):
                y = oy + (row - top) * scale
                painter.drawLine(QPointF(viewport.left(), y), QPointF(viewport.right(), y))

        # 1. Special highlight tiles (e.g., Winter Star cutscene walkway)
        self._paint_highlight_tiles(painter, scale)

        # 2. Wander zone box (square_W_H)
        self._paint_wander_box(painter, scale)

        # 3. Daily A* route polylines
        self._paint_route_paths(painter, scale)

        # 4. Festival advancedMove patrol polyline
        self._paint_patrol_overlay(painter, scale)

        # 5. Y-sorted entities: Vanilla Crowd + Temp Props + NPC Stops
        drawables: list[tuple[float, int, str, dict[str, Any]]] = []
        if self._show_crowd:
            for idx, c in enumerate(self._crowd_actors):
                drawables.append((float(c.get("y", 0)), idx, "crowd", c))
        for idx, ta in enumerate(self._temp_actors):
            drawables.append((float(ta.get("y", 0)), 1000 + idx, "temp", ta))
        for idx, st in enumerate(self._routine_stops):
            is_sel = int(st.get("index", -1)) == self._routine_selected_index
            drawables.append((float(st.get("y", 0)) + (0.01 if is_sel else 0.0), 2000 + idx, "stop", st))
        drawables.sort(key=lambda item: (item[0], item[1]))

        for _, _, kind, payload in drawables:
            if kind == "crowd":
                self._paint_crowd_actor(painter, payload, scale)
            elif kind == "temp":
                self._paint_temp_actor(painter, payload, scale)
            else:
                self._paint_routine_stop_sprite(painter, payload, scale)

        # 6. Authentic Front + AlwaysFront foreground map tiles OVER sprites
        if not self.foreground.isNull():
            painter.drawImage(map_rect, self.foreground)

        # 7. Crisp UI badges, facing arrows & emotes ON TOP of foreground trees/roofs
        if self._show_crowd and scale >= 18.0:
            for c in self._crowd_actors:
                self._paint_crowd_label(painter, c, scale)
        for ta in self._temp_actors:
            self._paint_temp_actor_label(painter, ta, scale)
        # Stack overlapping stop pills vertically on shared tiles and always draw selected stop LAST on top
        tile_counts: dict[tuple[int, int], int] = {}
        ordered_overlays = sorted(
            self._routine_stops,
            key=lambda s: (int(s.get("index", -1)) == self._routine_selected_index, int(s.get("index", 0))),
        )
        for st in ordered_overlays:
            tkey = (int(st.get("x", 0)), int(st.get("y", 0)))
            stack_slot = tile_counts.get(tkey, 0)
            tile_counts[tkey] = stack_slot + 1
            self._paint_routine_stop_overlay(painter, st, scale, stack_slot=stack_slot)

        # 8. Notice / Status chips
        self._paint_routine_hud(painter, viewport, map_rect)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(COLORS["canvas_frame"]), 1))
        painter.drawRect(viewport.adjusted(0.5, 0.5, -0.5, -0.5))
        painter.restore()
        painter.end()

    def _paint_highlight_tiles(self, painter: QPainter, scale: float) -> None:
        if not self._highlight_tiles:
            return
        painter.save()
        fill = QColor(204, 75, 57, 62)
        border = QColor(186, 62, 46, 175)
        painter.setBrush(fill)
        painter.setPen(QPen(border, 1.2, Qt.PenStyle.DashLine))
        min_x = min(t[0] for t in self._highlight_tiles)
        min_y = min(t[1] for t in self._highlight_tiles)
        label = self._highlight_tiles[0][2]
        for tx, ty, _ in self._highlight_tiles:
            pt = self.tile_point(tx, ty)
            painter.drawRect(QRectF(pt.x() - scale * 0.5, pt.y() - scale * 0.5, scale, scale))
        if label:
            pt = self.tile_point(min_x, min_y)
            self._draw_pill(
                painter,
                QPointF(pt.x() + scale * 0.5, pt.y() - scale * 0.8),
                f"⚠ {label}",
                bg="#fff2ee",
                border="#cc4b39",
                fg="#8f291c",
                bold=True,
            )
        painter.restore()

    def _paint_wander_box(self, painter: QPainter, scale: float) -> None:
        if self._wander_rect is None:
            return
        cx, cy, ww, wh = self._wander_rect
        ww = max(1, ww)
        wh = max(1, wh)
        start_x = cx - ww // 2
        start_y = cy - wh // 2
        tl = self.tile_point(start_x, start_y) - QPointF(scale * 0.5, scale * 0.5)
        rect = QRectF(tl.x(), tl.y(), ww * scale, wh * scale)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(QColor(78, 148, 86, 52))
        painter.setPen(QPen(QColor("#2f6c3e"), 2.0, Qt.PenStyle.DashLine))
        painter.drawRoundedRect(rect, 4, 4)
        self._draw_pill(
            painter,
            QPointF(rect.center().x(), rect.bottom() + 11.0),
            f"{ww}×{wh} wander zone",
            bg="#eef7ee",
            border="#4e8f56",
            fg="#255430",
            bold=True,
        )
        painter.restore()

    def _paint_route_paths(self, painter: QPainter, scale: float) -> None:
        if not self._routine_paths:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        line_w = max(2.0, min(3.4, scale / 8.0))
        for path_pts in self._routine_paths:
            if len(path_pts) < 2:
                continue
            screen_pts = [self.tile_point(px, py) for px, py in path_pts]
            qpath = QPainterPath(screen_pts[0])
            for sp in screen_pts[1:]:
                qpath.lineTo(sp)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255, 250, 238, 210), line_w + 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPath(qpath)
            painter.setPen(QPen(QColor("#2f6c3e"), line_w, Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPath(qpath)

            # Midpoint arrow chevron
            mid_idx = len(screen_pts) // 2
            a = screen_pts[max(0, mid_idx - 1)]
            b = screen_pts[mid_idx]
            dx, dy = b.x() - a.x(), b.y() - a.y()
            dist = math.hypot(dx, dy)
            if dist > 1.0:
                ux, uy = dx / dist, dy / dist
                mx, my = (a.x() + b.x()) / 2.0, (a.y() + b.y()) / 2.0
                tip = QPointF(mx + ux * 5.0, my + uy * 5.0)
                left_pt = QPointF(mx - ux * 4.0 - uy * 4.2, my - uy * 4.0 + ux * 4.2)
                right_pt = QPointF(mx - ux * 4.0 + uy * 4.2, my - uy * 4.0 - ux * 4.2)
                painter.setBrush(QColor("#2f6c3e"))
                painter.setPen(QPen(QColor("#fffcf5"), 1.0))
                painter.drawPolygon(QPolygonF([tip, left_pt, right_pt]))
        painter.restore()

    def _paint_patrol_overlay(self, painter: QPainter, scale: float) -> None:
        if not self._patrol_points:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pts: list[QPointF] = []
        sel = self._selected_stop_dict()
        if sel is not None:
            pts.append(self.tile_point(sel.get("x", 0), sel.get("y", 0)))
        for px, py, _ in self._patrol_points:
            pts.append(self.tile_point(px, py))
        if len(pts) >= 2:
            qpath = QPainterPath(pts[0])
            for sp in pts[1:]:
                qpath.lineTo(sp)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255, 250, 238, 215), 4.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawPath(qpath)
            painter.setPen(QPen(QColor("#c47a1f"), 2.4, Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap))
            painter.drawPath(qpath)

        for idx, (px, py, pause_ms) in enumerate(self._patrol_points, start=1):
            sp = self.tile_point(px, py)
            painter.setBrush(QColor("#c47a1f"))
            painter.setPen(QPen(QColor("#fffcf5"), 1.6))
            painter.drawEllipse(sp, 7.5, 7.5)
            painter.setFont(ui_font(9, bold=True))
            painter.setPen(QColor("#ffffff"))
            painter.drawText(QRectF(sp.x() - 7.5, sp.y() - 7.5, 15.0, 15.0), Qt.AlignmentFlag.AlignCenter, str(idx))
            if pause_ms > 0:
                self._draw_pill(
                    painter,
                    QPointF(sp.x(), sp.y() + 16.0),
                    f"⏸ {pause_ms}ms",
                    bg="#fff8e8",
                    border="#c47a1f",
                    fg="#7a4a0c",
                    font_size=8,
                )
        painter.restore()

    def _paint_crowd_actor(self, painter: QPainter, actor: dict[str, Any], scale: float) -> None:
        pt = self.tile_point(actor.get("x", 0), actor.get("y", 0))
        pix = actor.get("pixmap")
        painter.save()
        if isinstance(pix, QImage) and not pix.isNull():
            rect = QRectF(pt.x() - scale * 0.5, pt.y() + scale * 0.5 - scale * 2.0, scale, scale * 2.0)
            # Soft shadow
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(25, 20, 18, 42))
            painter.drawEllipse(QRectF(rect.center().x() - scale * 0.30, rect.bottom() - scale * 0.14, scale * 0.60, scale * 0.20))
            painter.setOpacity(0.84)
            painter.drawImage(rect, pix)
        else:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            r = max(5.5, min(9.5, scale * 0.28))
            painter.setBrush(QColor(115, 102, 88, 185))
            painter.setPen(QPen(QColor("#fffcf5"), 1.4))
            painter.drawEllipse(pt, r, r)
        painter.restore()

    def _paint_crowd_label(self, painter: QPainter, actor: dict[str, Any], scale: float) -> None:
        name = str(actor.get("npc_name") or "").strip()
        if not name:
            return
        pt = self.tile_point(actor.get("x", 0), actor.get("y", 0))
        self._draw_pill(
            painter,
            QPointF(pt.x(), pt.y() + scale * 0.72),
            name,
            bg="#f7f2e8",
            border="#b8ab98",
            fg="#5b4d3e",
            font_size=8,
            alpha=208,
        )

    def _paint_temp_actor(self, painter: QPainter, ta: dict[str, Any], scale: float) -> None:
        pt = self.tile_point(ta.get("x", 0), ta.get("y", 0))
        img = ta.get("image")
        w_tiles = max(1.0, float(ta.get("w", 16)) / 16.0)
        h_tiles = max(1.0, float(ta.get("h", 32)) / 16.0)
        rect = QRectF(
            pt.x() - (w_tiles * scale) / 2.0,
            pt.y() + scale * 0.5 - h_tiles * scale,
            w_tiles * scale,
            h_tiles * scale,
        )
        painter.save()
        if isinstance(img, QImage) and not img.isNull():
            painter.drawImage(rect, img)
        else:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setBrush(QColor(253, 244, 220, 215))
            painter.setPen(QPen(QColor("#b67f28"), 1.6, Qt.PenStyle.DashLine))
            painter.drawRoundedRect(rect, 4, 4)
        painter.restore()

    def _paint_temp_actor_label(self, painter: QPainter, ta: dict[str, Any], scale: float) -> None:
        label = str(ta.get("label") or ta.get("sheet") or "Prop").strip()
        if not label:
            return
        pt = self.tile_point(ta.get("x", 0), ta.get("y", 0))
        self._draw_pill(
            painter,
            QPointF(pt.x(), pt.y() + scale * 0.72),
            f"★ {label}",
            bg="#fdf4dc",
            border="#c4953f",
            fg="#6e4c14",
            font_size=8,
            bold=True,
        )

    def _paint_routine_stop_sprite(self, painter: QPainter, stop: dict[str, Any], scale: float) -> None:
        is_sel = int(stop.get("index", -1)) == self._routine_selected_index
        pt = self.tile_point(stop.get("x", 0), stop.get("y", 0))
        tile_rect = QRectF(pt.x() - scale * 0.5, pt.y() - scale * 0.5, scale, scale)
        rect = self._stop_rect(stop, scale=scale)
        frame = self._stop_frame_image(stop)
        laying_down = self._clip_laying_down if (is_sel and self._clip_playing) else bool(stop.get("laying_down", False))

        painter.save()
        if self._routine_dragging and is_sel and self.is_tile_blocked(int(stop.get("x", 0)), int(stop.get("y", 0))) != COLLISION_PASSABLE:
            painter.fillRect(tile_rect, QColor(204, 75, 57, 105))

        if is_sel:
            tint = QColor(COLORS["accent"])
            tint.setAlpha(48)
            painter.setBrush(tint)
            painter.setPen(QPen(QColor(COLORS["accent"]), 2.2))
            painter.drawRect(tile_rect)
        else:
            tint = QColor(COLORS["accent_pin"])
            tint.setAlpha(28)
            painter.setBrush(tint)
            painter.setPen(QPen(QColor(COLORS["rule_strong"]), 1.2, Qt.PenStyle.DashLine))
            painter.drawRect(tile_rect)

        # Ground shadow
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(25, 20, 18, 65 if is_sel else 42))
        painter.drawEllipse(QRectF(rect.center().x() - scale * 0.34, rect.bottom() - scale * 0.16, scale * 0.68, scale * 0.24))

        if not frame.isNull():
            painter.setOpacity(1.0 if is_sel else 0.78)
            if laying_down:
                # Visual cue for laying_down: draw sprite slightly lower with warm bed aura
                painter.drawImage(rect.translated(0, scale * 0.15), frame)
            else:
                painter.drawImage(rect, frame)
        else:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setBrush(QColor(COLORS["accent"] if is_sel else COLORS["paper"]))
            painter.setPen(QPen(QColor(COLORS["outline"]), 1.5))
            painter.drawEllipse(pt, max(7.0, scale * 0.35), max(7.0, scale * 0.35))
        painter.restore()

    def _paint_routine_stop_overlay(self, painter: QPainter, stop: dict[str, Any], scale: float, *, stack_slot: int = 0) -> None:
        is_sel = int(stop.get("index", -1)) == self._routine_selected_index
        rect = self._stop_rect(stop, scale=scale)
        pt = self.tile_point(stop.get("x", 0), stop.get("y", 0))

        # Facing chevron on selected stop
        if is_sel and self.facing_markers:
            facing_i = FACING_MAP.get(stop.get("facing", "down"), 2)
            dx, dy = ((0, -1), (1, 0), (0, 1), (-1, 0))[facing_i]
            base = pt + QPointF(0, scale * 0.38)
            tip = base + QPointF(dx * min(18.0, scale * 0.6), dy * min(18.0, scale * 0.6))
            cross = QPointF(-dy * 3.8, dx * 3.8)
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(QPen(QColor(COLORS["outline"]), 1.0))
            painter.setBrush(QColor(COLORS["accent"]))
            painter.drawPolygon(QPolygonF([tip, base + cross, base - cross]))
            painter.restore()

        # Emote bubble if present
        emote_id = stop.get("emote_id")
        top_y = rect.top() - 10.0 - stack_slot * 20.0
        if emote_id is not None:
            bubble = QRectF(rect.center().x() - 13, rect.top() - 26, 26, 20)
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setBrush(QColor("#fffcf5"))
            painter.setPen(QPen(QColor(COLORS["wood_outer"]), 1.4))
            painter.drawRoundedRect(bubble, 5, 5)
            _paint_emote_glyph(painter, bubble, int(emote_id))
            painter.restore()
            top_y = bubble.top() - 10.0 - stack_slot * 20.0

        # Numbered stop / time pill
        time_lbl = str(stop.get("time_label") or "").strip()
        idx_num = int(stop.get("index", 0)) + 1
        warning = str(stop.get("warning") or "").strip()
        if time_lbl:
            badge_text = f"#{idx_num} · {time_lbl}"
        else:
            badge_text = str(stop.get("label") or f"#{idx_num}")
        if warning:
            badge_text = f"⚠ {badge_text}"

        self._draw_pill(
            painter,
            QPointF(rect.center().x(), top_y),
            badge_text,
            bg=COLORS["accent"] if is_sel else COLORS["paper"],
            border="#8f291c" if warning else (COLORS["outline"] if is_sel else COLORS["rule_strong"]),
            fg="#ffffff" if is_sel else COLORS["text"],
            font_size=9 if is_sel else 8,
            bold=is_sel,
            alpha=242 if is_sel else 218,
        )

    def _paint_routine_hud(self, painter: QPainter, viewport: QRectF, map_rect: QRectF) -> None:
        if viewport.width() < 180 or viewport.height() < 80:
            return
        # Top-left notice if map missing or off-map or patrol pick mode
        notice = ""
        if self._patrol_pick_mode:
            notice = "Patrol Pick Mode · click any tile on the map to add a waypoint"
        elif self.background.isNull():
            notice = "No local map artwork for this location · tiles still place accurately"
        elif not map_rect.intersects(viewport):
            notice = "Outside map bounds · click Fit to return"
        if notice:
            self._draw_pill(
                painter,
                QPointF(viewport.left() + 14.0, viewport.top() + 18.0),
                notice,
                bg="#fff8e8" if self._patrol_pick_mode else COLORS["paper"],
                border="#c47a1f" if self._patrol_pick_mode else COLORS["rule_strong"],
                fg="#7a4a0c" if self._patrol_pick_mode else COLORS["muted"],
                font_size=10,
                bold=self._patrol_pick_mode,
                align_left=True,
                max_width=viewport.width() - 28.0,
            )

        # Bottom-left status chip
        sel = self._selected_stop_dict()
        parts: list[str] = []
        if sel is not None:
            tx, ty = int(sel.get("x", 0)), int(sel.get("y", 0))
            lbl = str(sel.get("label") or "Spot")
            parts.append(f"{lbl} · tile ({tx}, {ty})")
            off = (
                self._routine_offset_live_px
                if self._routine_offset_dragging
                else (self._clip_offset if self._clip_playing else tuple(sel.get("pixel_offset") or (0, 0)))
            )
            if off != (0, 0):
                parts.append(f"offset ({off[0]}, {off[1]})")
            if self._clip_playing:
                parts.append(f"▶ {self._clip_phase.upper()} #{self._active_clip_frame()}")
            parts.append("Drag to move · Shift+Drag offset · Scroll zoom")
        elif self._hovered_crowd_name:
            parts.append(f"Villager: {self._hovered_crowd_name}")
        else:
            parts.append("Scroll to zoom · Drag to pan")

        if self._hovered_crowd_name and sel is not None:
            parts.insert(1, f"Hover: {self._hovered_crowd_name}")

        chip_text = "  ·  ".join(parts)
        self._draw_pill(
            painter,
            QPointF(viewport.left() + 10.0, viewport.bottom() - 16.0),
            chip_text,
            bg=COLORS["paper"],
            border=COLORS["rule"],
            fg=COLORS["muted"],
            font_size=9,
            align_left=True,
            alpha=225,
            max_width=viewport.width() - 20.0,
        )

    @staticmethod
    def _draw_pill(
        painter: QPainter,
        anchor: QPointF,
        text: str,
        *,
        bg: str,
        border: str,
        fg: str,
        font_size: int = 9,
        bold: bool = False,
        alpha: int = 235,
        align_left: bool = False,
        max_width: float = 280.0,
    ) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        font = ui_font(font_size, bold=bold)
        fm = QFontMetrics(font)
        elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, max(24, int(max_width - 14)))
        pw = min(max_width, fm.horizontalAdvance(elided) + 14.0)
        ph = float(fm.height() + 6)
        left = anchor.x() if align_left else anchor.x() - pw / 2.0
        rect = QRectF(left, anchor.y() - ph / 2.0, pw, ph)
        bg_c = QColor(bg)
        bg_c.setAlpha(alpha)
        painter.setBrush(bg_c)
        painter.setPen(QPen(QColor(border), 1.1))
        painter.drawRoundedRect(rect, 4.0, 4.0)
        painter.setFont(font)
        painter.setPen(QColor(fg))
        painter.drawText(rect.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter | (Qt.AlignmentFlag.AlignLeft if align_left else Qt.AlignmentFlag.AlignCenter), elided)
        painter.restore()
