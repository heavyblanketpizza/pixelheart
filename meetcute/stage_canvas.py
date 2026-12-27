"""A native scene preview and live v2 Director's Stage canvas with exact game-tile placement."""
from __future__ import annotations

from copy import deepcopy
from functools import partial
import math
import re
from typing import Any

from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QSize, QThreadPool, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QImage,
    QPainter,
    QPen,
    QPolygonF,
    QRadialGradient,
    QTextOption,
    QTransform,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from meetcute_core.game_scene_assets import (
    COLLISION_PASSABLE,
    COLLISION_SOLID,
    COLLISION_WATER,
    render_farmer_pose_preview,
)
from meetcute_core.scene_preview import load_scene_map
from meetcute_core.stage_sim import (
    DEFAULT_VIEWPORT_TILES,
    StageActorState,
    StageCameraState,
    StageDialogueOverlay,
    StageFrame,
    StageLightingState,
    StagePropState,
    StageWalkGhost,
    snap_camera_pan,
)
from meetcute_core.story import MapRef, Waypoint
from .dialogue_tools import _draw_wood_frame
from .skin import COLORS, display_font, ui_font


STAGE_TOOLS = ("select", "walk", "camera", "prop")

_DIALOGUE_HEART_GLYPH = chr(0x2665)
_DIALOGUE_HEART_RE = re.compile(r"([ \t]*)<(?=[ \t]*(?:\n|\Z|\s))")


def _format_overlay_hearts(text: str) -> str:
    """Render Stardew `<` heart tokens cleanly as a heart glyph inside Cinema Mode boxes."""
    if "<" not in text:
        return text

    def _repl(match: re.Match[str]) -> str:
        start = match.start()
        before = text[:start]
        after = text[match.end():]
        if before and before[-1].isdigit() and re.match(r"^\s*\d", after):
            return match.group(0)
        if start == 0 or before.endswith("\n"):
            return _DIALOGUE_HEART_GLYPH
        return f" {_DIALOGUE_HEART_GLYPH}"

    return _DIALOGUE_HEART_RE.sub(_repl, text)

_HEART_GRID = (
    "..oo..oo..",
    ".ohhoohho.",
    "ohrrrrrrro",
    "orrrrrrrro",
    ".orrrrrro.",
    "..orrrro..",
    "...orro...",
    "....oo....",
)


def _paint_pixel_heart(painter: QPainter, rect: QRectF, *, fill: str = "#cc4b39") -> None:
    """Draw a crisp pixel-grid Stardew heart inside ``rect`` with zero Unicode emoji fallback."""
    cell = max(1.0, min(rect.width() / 11.0, rect.height() / 9.0))
    ox = rect.center().x() - 5.0 * cell
    oy = rect.center().y() - 4.0 * cell
    shade = QColor(fill).darker(118)
    palette = {
        "o": QColor("#6b231a"),
        "h": QColor("#fab79a"),
        "r": QColor(fill),
    }
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.setPen(Qt.PenStyle.NoPen)
    for row_idx, row in enumerate(_HEART_GRID):
        for col_idx, code in enumerate(row):
            if code == ".":
                continue
            color = shade if (code == "r" and row_idx >= 4) else palette[code]
            painter.fillRect(QRectF(ox + col_idx * cell, oy + row_idx * cell, cell + 0.2, cell + 0.2), color)
    painter.restore()


def _paint_emote_glyph(painter: QPainter, rect: QRectF, emote_id: int) -> None:
    """Paint a crisp Stardew-style emote pictogram inside an emote bubble (zero OS emojis)."""
    cx, cy = rect.center().x(), rect.center().y()
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if emote_id == 20:
        _paint_pixel_heart(painter, rect.adjusted(4, 3, -4, -3))
    elif emote_id == 4:
        # Sweat teardrop
        drop = QPolygonF([
            QPointF(cx, cy - 6.0),
            QPointF(cx + 4.2, cy + 1.2),
            QPointF(cx, cy + 5.6),
            QPointF(cx - 4.2, cy + 1.2),
        ])
        painter.setBrush(QColor("#5da5e8"))
        painter.setPen(QPen(QColor("#2c5f94"), 1.2))
        painter.drawPolygon(drop)
    elif emote_id == 12:
        # Angry crosshatch vein
        painter.setPen(QPen(QColor("#d94a38"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(cx - 4.5, cy - 2.0), QPointF(cx - 1.5, cy - 2.0))
        painter.drawLine(QPointF(cx - 2.0, cy - 4.5), QPointF(cx - 2.0, cy - 1.5))
        painter.drawLine(QPointF(cx + 1.5, cy + 2.0), QPointF(cx + 4.5, cy + 2.0))
        painter.drawLine(QPointF(cx + 2.0, cy + 1.5), QPointF(cx + 2.0, cy + 4.5))
    elif emote_id == 28:
        # Sad face
        painter.setPen(QPen(QColor("#627084"), 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPoint(QPointF(cx - 3.0, cy - 2.5))
        painter.drawPoint(QPointF(cx + 3.0, cy - 2.5))
        painter.drawArc(QRectF(cx - 4.0, cy + 0.5, 8.0, 6.0), 20 * 16, 140 * 16)
    elif emote_id == 32:
        # Happy smile
        painter.setPen(QPen(QColor("#d48a1e"), 1.6))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPoint(QPointF(cx - 3.0, cy - 2.5))
        painter.drawPoint(QPointF(cx + 3.0, cy - 2.5))
        painter.drawArc(QRectF(cx - 4.5, cy - 2.5, 9.0, 7.0), 200 * 16, 140 * 16)
    elif emote_id == 36:
        # Cross X
        painter.setPen(QPen(QColor("#b84545"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(cx - 4.5, cy - 4.5), QPointF(cx + 4.5, cy + 4.5))
        painter.drawLine(QPointF(cx + 4.5, cy - 4.5), QPointF(cx - 4.5, cy + 4.5))
    elif emote_id == 52:
        # Mini speech/game bubble
        painter.setBrush(QColor("#6c8c58"))
        painter.setPen(QPen(QColor("#3d592e"), 1.1))
        painter.drawRoundedRect(QRectF(cx - 5.5, cy - 4.5, 11.0, 8.0), 2.5, 2.5)
    elif emote_id == 56:
        # Eighth music note
        painter.setPen(QPen(QColor("#2f6c3e"), 1.6))
        painter.setBrush(QColor("#2f6c3e"))
        painter.drawEllipse(QPointF(cx - 2.0, cy + 3.0), 2.6, 2.0)
        painter.drawLine(QPointF(cx + 0.4, cy + 3.0), QPointF(cx + 0.4, cy - 5.0))
        painter.drawLine(QPointF(cx + 0.4, cy - 5.0), QPointF(cx + 4.5, cy - 3.2))
    elif emote_id == 60:
        # Crisp 4-point star
        star = QPolygonF([
            QPointF(cx, cy - 5.5),
            QPointF(cx + 1.6, cy - 1.6),
            QPointF(cx + 5.5, cy),
            QPointF(cx + 1.6, cy + 1.6),
            QPointF(cx, cy + 5.5),
            QPointF(cx - 1.6, cy + 1.6),
            QPointF(cx - 5.5, cy),
            QPointF(cx - 1.6, cy - 1.6),
        ])
        painter.setBrush(QColor("#e6b835"))
        painter.setPen(QPen(QColor("#8c5a2b"), 1.0))
        painter.drawPolygon(star)
    else:
        text, color_hex = {
            8: ("?", "#c68a14"),
            16: ("!", "#cc4b39"),
            24: ("zZ", "#626db0"),
            40: ("...", "#7a6a58"),
        }.get(emote_id, ("!", "#cc4b39"))
        painter.setFont(ui_font(11, bold=True))
        painter.setPen(QColor(color_hex))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    painter.restore()


def image_from_pixels(pixels):
    """Detach Pillow preview pixels from their source image buffer."""
    if pixels is None:
        return None
    pixels = pixels.convert("RGBA")
    return QImage(pixels.tobytes(), pixels.width, pixels.height, QImage.Format.Format_RGBA8888).copy()


class _StageMapRelay(QObject):
    """Delivers finished async map loads from QThreadPool back onto the UI thread."""

    ready = Signal(int, str, object)

    def __init__(self):
        super().__init__()
        self.cancelled = False


def _run_map_load(
    relay: _StageMapRelay,
    token: int,
    location: str,
    document: dict[str, Any],
    project_file: Any,
    export_root: Any,
    game_root: Any,
    season: str,
    max_map_size: int,
    allow_missing_tilesheets: bool,
) -> None:
    try:
        res = load_scene_map(
            document,
            project_file,
            location,
            export_root=export_root,
            game_root=game_root,
            max_map_size=max_map_size,
            season=season,
            allow_missing_tilesheets=allow_missing_tilesheets,
        )
        payload = {
            **res,
            "image": image_from_pixels(res.get("image")),
            "foreground": image_from_pixels(res.get("foreground")),
        }
    except Exception as exc:
        payload = {
            "image": None,
            "foreground": None,
            "collision_grid": None,
            "map_size": None,
            "location": location,
            "location_label": location or "Scene location",
            "source": "Map preview unavailable",
            "warning": f"Map load failed: {exc}",
            "cache_key": (),
        }
    if relay.cancelled:
        return
    try:
        from shiboken6 import isValid
        if isValid(relay):
            relay.ready.emit(token, location, payload)
    except RuntimeError:
        pass


class StageCanvas(QWidget):
    empty_caption = "Add an actor to stage this scene."
    guard_unfocused_click = True

    actorSelected = Signal(int)
    actorMoved = Signal(int, int, int)
    gestureStarted = Signal()
    gestureFinished = Signal()
    viewChanged = Signal()

    actorSelectedById = Signal(str)
    actorMovedById = Signal(str, int, int)
    actorOffsetChanged = Signal(str, int, int)
    walkPathEdited = Signal(str, object, object)
    cameraChanged = Signal(object)
    propPlaced = Signal(float, float, object)
    choiceSelected = Signal(int)
    tileContextRequested = Signal(int, int, object)
    toolChanged = Signal(str)
    cameraPanModeChanged = Signal(bool)
    mapLoaded = Signal(str)

    def __init__(self, parent=None, *, studio_mode: bool = False):
        super().__init__(parent)
        self.actors: list[dict[str, Any]] = []
        self.selected: int = 0
        self.dragging: bool = False
        self._drag_offset = QPointF()
        self.panning: bool = False
        self._pan_button = None
        self._pan_position = QPointF()
        self._space_pressed: bool = False
        self._focused_by_click: bool = False
        self.bounds = (0.0, 0.0, 16.0, 10.0)
        self.names: dict[str, str] = {}
        self.background = QImage()
        self.foreground = QImage()
        self.map_size: tuple[int, int] | None = None
        self.background_key = None
        self.sprites: dict[str, QImage] = {}
        self.portraits: dict[str, QImage] = {}
        self.outfit_sprites: dict[str, QImage] = {}
        self.outfit_portraits: dict[str, QImage] = {}
        self.temp_actor_sprites: dict[str, QImage] = {}
        self.prop_textures: dict[str, QImage] = {}
        self.collision_grid: bytes | None = None
        self.location_label: str = "Scene location"
        self.source_note: str = "No local map artwork is available for this location."
        self.preview_note: str = "Scene location · map unavailable"
        self.farmer_gender: str = "female"
        self.grid_visible: bool = False
        self.header_visible: bool = True
        self.facing_markers: bool = True
        self.camera_guide_visible: bool = False
        self.zoom_factor: float = 1.0

        self._studio_mode: bool = bool(studio_mode)
        self._active_tool: str = "select"
        self._stage_frame: StageFrame | None = None
        self._selected_actor_id: str = ""
        self._collision_overlay_visible: bool = False
        self._dialogue_overlay_visible: bool = False
        self._camera_view: bool = False
        self._game_root: Any = None
        self._farmer_pil_sheet: Any = None
        self._farmer_pose_cache: dict[tuple[int, str, bool], QImage] = {}
        self._farmer_fallback_cache: dict[tuple[int, str, int, bool], QImage] = {}

        self._preview_pose: tuple[str, int, bool] | None = None

        self._offset_dragging: bool = False
        self._offset_actor_id: str = ""
        self._offset_start_pos = QPointF()
        self._offset_start_px: tuple[float, float] = (0.0, 0.0)
        self._offset_live_px: tuple[int, int] | None = None

        self._walk_edit_actor_id: str = ""
        self._walk_edit_waypoints: list[Waypoint] = []
        self._walk_edit_final_facing: int | None = None
        self._facing_dial_rects: dict[int, QRectF] = {}

        self._camera_pan_mode: bool = False
        self._camera_drag_mode: str | None = None
        self._camera_pan_duration_ms: int = 3000
        self._camera_live_override: dict[str, Any] | None = None
        self._camera_center_handle = QRectF()
        self._camera_pan_handle = QRectF()

        self._active_prop_stamp: dict[str, Any] = {"mode": "fx_preset", "preset": "sparkles"}
        self._prop_hover_tile: tuple[int, int] | None = None
        self._prop_dragging_id: str = ""
        self._prop_drag_start_pos = QPointF()
        self._prop_drag_origin: tuple[float, float] = (0.0, 0.0)
        self._prop_live_pos: tuple[float, float] | None = None

        self._choice_rects: list[QRectF] = []
        self._hovered_choice: int = -1
        self._dialogue_outer_rect = QRectF()
        self._dialogue_text_rect = QRectF()
        self._dialogue_name_rect = QRectF()

        self._map_token: int = 0
        self.map_loading: bool = False
        self._map_relay = _StageMapRelay()
        _relay = self._map_relay
        self.destroyed.connect(lambda _obj=None, r=_relay: setattr(r, "cancelled", True))
        self._map_relay.ready.connect(self._on_async_map_ready)

        self.setMinimumHeight(120 if self._studio_mode else 280)
        self.setMinimumWidth(100)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName("Scene preview. Select an actor and drag or use arrow keys to move them.")
        self._update_accessibility()

    def sizeHint(self):
        return QSize(900, 540)

    @property
    def studio_mode(self) -> bool:
        return self._studio_mode

    def set_studio_mode(self, enabled: bool) -> None:
        self._studio_mode = bool(enabled)
        self._update_accessibility()
        self.update()

    @property
    def active_tool(self) -> str:
        return self._active_tool

    def set_tool(self, tool: str) -> None:
        if tool not in STAGE_TOOLS:
            raise ValueError(f"Unsupported stage tool {tool!r}; expected one of {STAGE_TOOLS}.")
        self._studio_mode = True
        if self._active_tool != tool:
            self._finish_all_drags()
            self._active_tool = tool
            if tool == "walk":
                self._sync_walk_editor_from_frame()
            elif tool == "camera":
                self.camera_guide_visible = True
            self._update_tool_cursor()
            self.toolChanged.emit(tool)
            self.update()

    def _update_tool_cursor(self) -> None:
        if self.panning:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self._space_pressed:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif self._studio_mode and self._active_tool in ("walk", "prop"):
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.unsetCursor()

    def set_collision_grid(self, collision_grid: bytes | None) -> None:
        self.collision_grid = collision_grid
        self.update()

    def set_collision_overlay_visible(self, visible: bool) -> None:
        self._collision_overlay_visible = bool(visible)
        self.update()

    @property
    def collision_overlay_visible(self) -> bool:
        return self._collision_overlay_visible

    def set_dialogue_overlay_visible(self, visible: bool) -> None:
        flag = bool(visible)
        if self._dialogue_overlay_visible != flag:
            self._dialogue_overlay_visible = flag
            self.update()

    @property
    def dialogue_overlay_visible(self) -> bool:
        return self._dialogue_overlay_visible

    def set_camera_view(self, enabled: bool) -> None:
        self._camera_view = bool(enabled)
        self.update()

    @property
    def camera_view(self) -> bool:
        return self._camera_view

    @property
    def camera_pan_mode(self) -> bool:
        return self._camera_pan_mode

    def set_camera_pan_mode(self, enabled: bool) -> None:
        """Toggle explicit pan-destination picking on the camera tool without secret Shift+Click."""
        flag = bool(enabled)
        if flag:
            self._studio_mode = True
            self.camera_guide_visible = True
        if self._camera_pan_mode != flag:
            self._camera_pan_mode = flag
            self.cameraPanModeChanged.emit(flag)
        self.update()

    def set_active_prop_stamp(self, payload: dict[str, Any]) -> None:
        self._active_prop_stamp = dict(payload) if isinstance(payload, dict) else {"mode": "fx_preset", "preset": "sparkles"}
        self.update()

    def active_prop_stamp(self) -> dict[str, Any]:
        return dict(self._active_prop_stamp)

    def set_preview_pose(self, actor_id: str, frame_index: int, *, flip: bool = False) -> None:
        """Live Stage pose preview on hover (never mutates StageFrame)."""
        self._preview_pose = (actor_id, int(frame_index), bool(flip))
        self.update()

    def clear_preview_pose(self) -> None:
        if self._preview_pose is not None:
            self._preview_pose = None
            self.update()

    def set_walk_editor_state(
        self,
        actor_id: str,
        waypoints: list[Waypoint] | tuple[Waypoint, ...] = (),
        final_facing: int | None = None,
    ) -> None:
        self._walk_edit_actor_id = actor_id
        self._walk_edit_waypoints = list(waypoints)
        self._walk_edit_final_facing = final_facing
        self.update()

    def _sync_walk_editor_from_frame(self) -> None:
        frame = self._stage_frame
        if frame is None:
            return
        target_aid = self._selected_actor_id or (frame.actors[0].actor_id if frame.actors else "")
        ghost = next((g for g in frame.walk_ghosts if g.actor_id == target_aid), None)
        if ghost is None and frame.walk_ghosts:
            ghost = frame.walk_ghosts[0]
        if ghost is not None:
            self._walk_edit_actor_id = ghost.actor_id
            pts = ghost.points[1:] if len(ghost.points) > 1 else ()
            pauses = ghost.waypoint_pauses[1:] if len(ghost.waypoint_pauses) > 1 else ()
            self._walk_edit_waypoints = [
                Waypoint(x=int(round(px)), y=int(round(py)), pause_ms=pauses[i] if i < len(pauses) else 0)
                for i, (px, py) in enumerate(pts)
            ]
            self._walk_edit_final_facing = ghost.final_facing
        else:
            self._walk_edit_actor_id = target_aid
            self._walk_edit_waypoints = []
            self._walk_edit_final_facing = None

    def set_stage_frame(self, frame: StageFrame | None, *, fit: bool = False) -> None:
        """Bind a deterministic pure-Python StageFrame for live rendering & direct manipulation."""
        prev_frame = self._stage_frame
        self._studio_mode = True
        self._stage_frame = frame
        self._camera_live_override = None
        self._offset_live_px = None
        self._prop_live_pos = None
        if frame is None:
            self.actors = []
            self.selected = -1
            self._selected_actor_id = ""
            self.update()
            return

        new_actors: list[dict[str, Any]] = []
        new_names: dict[str, str] = {}
        for st in frame.actors:
            if st.offstage:
                continue
            new_actors.append({
                "id": st.actor_id,
                "name": st.actor_id,
                "x": st.x,
                "y": st.y,
                "facing": st.facing,
                "_state": st,
            })
            new_names[st.actor_id] = st.display_name or st.actor_id

        self.actors = new_actors
        self.names.update(new_names)
        if self._selected_actor_id:
            idx = next((i for i, a in enumerate(self.actors) if a["name"] == self._selected_actor_id), -1)
            self.selected = idx
            if idx < 0:
                self._selected_actor_id = ""
        elif self.selected >= len(self.actors):
            self.selected = -1
        if self._active_tool == "walk":
            self._sync_walk_editor_from_frame()
        should_fit = fit or (
            prev_frame is None
            or prev_frame.cut_id != frame.cut_id
            or (prev_frame.camera.is_black_viewport and not frame.camera.is_black_viewport)
        )
        if should_fit:
            self.fit_to_frame(frame)
        else:
            self.update()

    def fit_to_frame(self, frame: StageFrame | None = None) -> None:
        """Center and frame the active camera rect and on-stage cast on the loaded map."""
        target = frame if frame is not None else self._stage_frame
        if target is None:
            self.fit()
            return
        cam = target.camera
        cam_valid = (
            not cam.is_black_viewport
            and -100.0 < cam.x < 1000.0
            and -100.0 < cam.y < 1000.0
        )
        visible_actors = [(float(st.x), float(st.y)) for st in target.actors if not st.offstage]
        if cam_valid:
            cam_cols = max(18.0, float(cam.viewport_tiles[0]))
            cam_rows = max(14.0, float(cam.viewport_tiles[1]))
            nearby = [
                (ax, ay)
                for ax, ay in visible_actors
                if abs(ax - cam.x) <= 24.0 and abs(ay - cam.y) <= 18.0
            ]
            pts = [*nearby, (float(cam.x), float(cam.y))]
            min_x = min(p[0] for p in pts)
            max_x = max(p[0] for p in pts)
            min_y = min(p[1] for p in pts)
            max_y = max(p[1] for p in pts)
            cols = max(cam_cols, max_x - min_x + 6.0)
            rows = max(cam_rows, max_y - min_y + 6.0)
            cx = (min_x + max_x + 1.0) / 2.0
            cy = (min_y + max_y) / 2.0
        elif visible_actors:
            min_x = min(p[0] for p in visible_actors)
            max_x = max(p[0] for p in visible_actors)
            min_y = min(p[1] for p in visible_actors)
            max_y = max(p[1] for p in visible_actors)
            cols = max(18.0, max_x - min_x + 6.0)
            rows = max(14.0, max_y - min_y + 6.0)
            cx = (min_x + max_x + 1.0) / 2.0
            cy = (min_y + max_y) / 2.0
        else:
            if self.map_size is not None:
                self.fit_map()
                return
            self.fit()
            return

        left = cx - cols / 2.0
        top = cy - rows / 2.0
        if self.map_size is not None:
            mw, mh = float(self.map_size[0]), float(self.map_size[1])
            viewport = self.scene_rect()
            vis_cols, vis_rows = cols, rows
            if viewport.width() > 32.0 and viewport.height() > 32.0:
                frame_rect = self._framing_rect(viewport)
                scale = min(64.0, frame_rect.width() / cols, frame_rect.height() / rows)
                if scale >= 16.0:
                    scale = max(16.0, float(math.floor(scale / 4.0) * 4))
                scale = max(0.2, scale)
                vis_cols = viewport.width() / scale
                vis_rows = viewport.height() / scale
            if mw <= vis_cols:
                cx = mw / 2.0
            else:
                cx = max(vis_cols / 2.0, min(mw - vis_cols / 2.0, cx))
            if mh <= vis_rows:
                cy = mh / 2.0
            else:
                cy = max(vis_rows / 2.0, min(mh - vis_rows / 2.0, cy))
            left = cx - cols / 2.0
            top = cy - rows / 2.0

        self.bounds = (left, top, cols, rows)
        self.zoom_factor = 1.0
        self._view_changed()

    def stage_frame(self) -> StageFrame | None:
        return self._stage_frame

    def select_actor_by_id(self, actor_id: str) -> None:
        """Select actor by canonical ID (used by Cast Bar to disambiguate co-located actors)."""
        self._selected_actor_id = actor_id or ""
        if not actor_id:
            self.selected = -1
        else:
            self.selected = next((i for i, a in enumerate(self.actors) if a.get("name") == actor_id), -1)
        if self._active_tool == "walk":
            self._sync_walk_editor_from_frame()
        self.update()

    def set_studio_assets(
        self,
        *,
        sprites: dict[str, QImage] | None = None,
        portraits: dict[str, QImage] | None = None,
        outfit_sprites: dict[str, QImage] | None = None,
        outfit_portraits: dict[str, QImage] | None = None,
        temp_actor_sprites: dict[str, QImage] | None = None,
        prop_textures: dict[str, QImage] | None = None,
        game_root: Any = None,
        farmer_pil_sheet: Any = None,
    ) -> None:
        if sprites is not None:
            self.sprites = {k: v.copy() for k, v in sprites.items() if isinstance(v, QImage) and not v.isNull()}
        if portraits is not None:
            self.portraits = {k: v.copy() for k, v in portraits.items() if isinstance(v, QImage) and not v.isNull()}
        if outfit_sprites is not None:
            self.outfit_sprites = {k: v.copy() for k, v in outfit_sprites.items() if isinstance(v, QImage) and not v.isNull()}
        if outfit_portraits is not None:
            self.outfit_portraits = {k: v.copy() for k, v in outfit_portraits.items() if isinstance(v, QImage) and not v.isNull()}
        if temp_actor_sprites is not None:
            self.temp_actor_sprites = {k: v.copy() for k, v in temp_actor_sprites.items() if isinstance(v, QImage) and not v.isNull()}
        if prop_textures is not None:
            self.prop_textures = {k: v.copy() for k, v in prop_textures.items() if isinstance(v, QImage) and not v.isNull()}
        if game_root is not None:
            self._game_root = game_root
            self._farmer_pose_cache.clear()
        if farmer_pil_sheet is not None:
            self._farmer_pil_sheet = farmer_pil_sheet
            self._farmer_pose_cache.clear()
        self.update()

    def load_map_async(
        self,
        document: dict[str, Any],
        project_file: Any,
        location_or_ref: str | MapRef,
        *,
        export_root: Any = None,
        game_root: Any = None,
        season: str = "spring",
        max_map_size: int = 4096,
        allow_missing_tilesheets: bool = True,
    ) -> int:
        """Load a vanilla tBIN10 or custom/cutscene .tmx map asynchronously on QThreadPool."""
        location = location_or_ref.target_id if isinstance(location_or_ref, MapRef) else str(location_or_ref or "")
        effective_season = (
            location_or_ref.season_override
            if isinstance(location_or_ref, MapRef) and location_or_ref.season_override
            else season
        )
        if game_root is not None:
            self._game_root = game_root
        self._map_token += 1
        token = self._map_token
        self.map_loading = True
        self.source_note = f"Loading {location or 'map'}…"
        self.update()
        QThreadPool.globalInstance().start(
            partial(
                _run_map_load,
                self._map_relay,
                token,
                location,
                deepcopy(document) if isinstance(document, dict) else {},
                project_file,
                export_root,
                game_root,
                effective_season or "spring",
                max_map_size,
                allow_missing_tilesheets,
            )
        )
        return token

    def _on_async_map_ready(self, token: int, location: str, payload: dict[str, Any]) -> None:
        if token != self._map_token:
            return
        self.map_loading = False
        self.set_scene_preview(
            background=payload.get("image"),
            map_size=payload.get("map_size"),
            sprites=self.sprites,
            location_label=payload.get("location_label") or location,
            source_note=payload.get("warning") or payload.get("source") or "",
            farmer_gender=self.farmer_gender,
            key=payload.get("cache_key"),
            foreground=payload.get("foreground"),
            collision_grid=payload.get("collision_grid"),
            portraits=self.portraits,
        )
        if self._studio_mode and self._stage_frame is not None:
            self.fit_to_frame(self._stage_frame)
        self.mapLoaded.emit(location)

    def is_tile_blocked(self, x: int, y: int) -> int:
        """Return COLLISION_PASSABLE(0), COLLISION_SOLID(1), or COLLISION_WATER(2)."""
        if self.collision_grid is None or self.map_size is None:
            return COLLISION_PASSABLE
        w, h = self.map_size
        if not (0 <= x < w and 0 <= y < h):
            return COLLISION_SOLID
        idx = y * w + x
        if 0 <= idx < len(self.collision_grid):
            return self.collision_grid[idx]
        return COLLISION_PASSABLE

    def choice_button_rects(self) -> list[QRectF]:
        """Current widget-coordinate hit boxes for overlaid Stardew dialogue choices."""
        return list(self._choice_rects)

    def load(self, actors, names=None, *, fit=False):
        self.actors = deepcopy(actors)
        if names is not None:
            self.names = deepcopy(names)
        if self._studio_mode:
            self.selected = min(self.selected, len(actors) - 1)
        else:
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

    def set_scene_preview(
        self,
        background=None,
        map_size=None,
        sprites=None,
        location_label="",
        source_note="",
        farmer_gender="female",
        key=None,
        foreground=None,
        *,
        collision_grid=None,
        portraits=None,
    ):
        self.background = self._image_copy(background)
        self.foreground = self._image_copy(foreground)
        self.map_size = tuple(map_size) if map_size and len(map_size) == 2 and min(map_size) > 0 else None
        if self.map_size is None:
            self.background = QImage()
            self.foreground = QImage()
        if collision_grid is not None:
            self.collision_grid = collision_grid
        elif self.map_size is None:
            self.collision_grid = None
        if sprites is not None:
            self.sprites = {
                name: image.copy()
                for name, image in sprites.items()
                if isinstance(image, QImage) and not image.isNull()
            }
        else:
            self.sprites = {}
        if portraits is not None:
            self.portraits = {
                name: image.copy()
                for name, image in portraits.items()
                if isinstance(image, QImage) and not image.isNull()
            }
        self.location_label = location_label or "Scene location"
        self.source_note = source_note or (
            "Local map artwork; verify walkability in-game."
            if not self.background.isNull()
            else "No local map artwork is available for this location."
        )
        new_gender = "male" if farmer_gender == "male" else "female"
        if new_gender != self.farmer_gender:
            self.farmer_gender = new_gender
            self._farmer_pose_cache.clear()
            self._farmer_fallback_cache.clear()
        self.background_key = key
        self.preview_note = self.location_label + (
            " · local map preview" if not self.background.isNull() else " · map unavailable"
        )
        self._update_accessibility()
        self.update()

    @staticmethod
    def _image_copy(image):
        return image.copy() if isinstance(image, QImage) and not image.isNull() else QImage()

    def _update_accessibility(self):
        description = self.preview_note + ". " + self.source_note
        self.setAccessibleDescription(description + " Actors without artwork use named position markers.")
        if self._studio_mode:
            self.setToolTip(
                description
                + "\nTools: 1 Select (Shift+Drag pixel offset) · 2 Walk Path · 3 Camera · 4 Props & FX"
                + "\nScroll to zoom. Middle-drag or hold Space and drag to pan."
            )
        else:
            self.setToolTip(
                description
                + "\nSelect an actor, then drag, click a tile, or use arrow keys to move them."
                + "\nScroll to zoom. Middle-drag or hold Space and drag to pan."
                + "\nNamed markers indicate unavailable actor artwork."
            )

    def copy_preview_from(self, other):
        self.set_scene_preview(
            other.background,
            other.map_size,
            other.sprites,
            other.location_label,
            other.source_note,
            other.farmer_gender,
            other.background_key,
            other.foreground,
            collision_grid=other.collision_grid,
            portraits=other.portraits,
        )
        self.bounds = tuple(other.bounds)
        self.grid_visible = other.grid_visible
        self.facing_markers = other.facing_markers
        self.camera_guide_visible = other.camera_guide_visible
        self.zoom_factor = other.zoom_factor
        self._collision_overlay_visible = other._collision_overlay_visible
        self._dialogue_overlay_visible = other._dialogue_overlay_visible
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
        bottom_pad = 0 if self._studio_mode else 30
        return QRectF(0, top, self.width(), max(1, self.height() - top - bottom_pad))

    def _framing_rect(self, viewport):
        if self.background.isNull() and self.camera_guide_visible and not self._camera_view:
            top_margin = min(46.0, max(0.0, viewport.height() - 64.0))
            bottom_margin = min(8.0, max(0.0, (viewport.height() - top_margin) * 0.08))
            return viewport.adjusted(0.0, top_margin, 0.0, -bottom_margin)
        return viewport

    def geometry_grid(self):
        viewport = self.scene_rect()
        if self._camera_view and self._stage_frame is not None:
            cam = self._effective_camera()
            cols, rows = cam.viewport_tiles
            cx, cy = cam.x, cam.y
            if cam.clamp and self.map_size is not None:
                mw, mh = self.map_size
                if mw >= cols:
                    cx = max(cols / 2.0 - 0.5, min(mw - cols / 2.0 - 0.5, cx))
                else:
                    cx = (mw - 1) / 2.0
                if mh >= rows:
                    cy = max(rows / 2.0 - 0.5, min(mh - rows / 2.0 - 0.5, cy))
                else:
                    cy = (mh - 1) / 2.0
            scale = max(1.0, min(viewport.width() / max(1.0, cols), viewport.height() / max(1.0, rows)))
            left = cx + 0.5 - viewport.width() / (2.0 * scale)
            top = cy + 0.5 - viewport.height() / (2.0 * scale)
            return left, top, scale, viewport.left(), viewport.top()

        x, y, columns, rows = self.bounds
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
        return QPointF(ox + (x - left + 0.5) * scale, oy + (y - top + 0.5) * scale)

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

    def _actor_pixel_shift(self, actor: dict[str, Any], scale: float) -> tuple[float, float]:
        st: StageActorState | None = actor.get("_state")
        if st is None:
            return 0.0, 0.0
        px, py = st.pixel_offset
        if self._offset_dragging and self._offset_actor_id == st.actor_id and self._offset_live_px is not None:
            px, py = float(self._offset_live_px[0]), float(self._offset_live_px[1])
        sx, sy = st.shake_offset_px
        unit = scale / 64.0
        return (px + sx) * unit, (py + sy + st.jump_offset_px) * unit

    def actor_rect(self, index):
        actor = self.actors[index]
        point = self.tile_point(actor.get("x", 0), actor.get("y", 0))
        scale = self.geometry_grid()[2]
        st: StageActorState | None = actor.get("_state")
        dx, dy = self._actor_pixel_shift(actor, scale)
        if st is not None and st.is_temp_actor:
            fw, fh = st.frame_size
            w = scale * (fw / 16.0)
            h = scale * (fh / 16.0)
            return QRectF(point.x() + dx - w / 2.0, point.y() + dy + scale * 0.5 - h, w, h)
        return QRectF(point.x() + dx - scale / 2, point.y() + dy - scale * 1.5, scale, scale * 2)

    def actor_name(self, index):
        key = self.actors[index].get("name")
        return self.names.get(key, key or "Unnamed actor")

    def marker_rect(self, index):
        frames = [self.sprite_frame(actor) for actor in self.actors]
        return self._marker_rects(self.paint_order(), frames).get(index, QRectF())

    def _marker_rects(self, order, frames):
        occupied = [self.actor_rect(index).adjusted(-3, -3, 3, 3) for index in order if not frames[index].isNull()]
        points = {
            index: self.tile_point(self.actors[index].get("x", 0), self.actors[index].get("y", 0))
            for index in order
        }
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
                if rect.contains(position) or (
                    missing and QRectF(anchor.x() - 5, anchor.y() - 5, 10, 10).contains(position)
                ):
                    return index
        return None

    def _crop_qimage_frame(self, sheet: QImage, frame_index: int, *, frame_w: int | None = None, frame_h: int | None = None) -> QImage:
        if sheet is None or sheet.isNull() or frame_index < 0:
            return QImage()
        if frame_w is None or frame_h is None:
            if sheet.width() < 4 or sheet.width() % 4:
                return QImage()
            fw = sheet.width() // 4
            fh = fw * 2
            if sheet.height() < fh or sheet.height() % fh:
                return QImage()
        else:
            fw, fh = int(frame_w), int(frame_h)
            if fw <= 0 or fh <= 0 or fw > sheet.width() or fh > sheet.height():
                return QImage()
        cols = sheet.width() // fw
        rows = sheet.height() // fh
        if cols < 1 or rows < 1 or frame_index >= cols * rows:
            return QImage()
        col = frame_index % cols
        row = frame_index // cols
        return sheet.copy(col * fw, row * fh, fw, fh)

    @staticmethod
    def _flip_qimage(img: QImage) -> QImage:
        if img.isNull():
            return img
        return img.transformed(QTransform().scale(-1.0, 1.0))

    def _farmer_pose_qimage(self, frame_index: int, flip: bool) -> QImage:
        key = (int(frame_index), self.farmer_gender, bool(flip))
        cached = self._farmer_pose_cache.get(key)
        if cached is not None:
            return cached
        try:
            pil = render_farmer_pose_preview(
                int(frame_index),
                gender=self.farmer_gender,
                game_root=self._game_root,
                farmer_sheet=self._farmer_pil_sheet,
                flip=flip,
            )
            qimg = image_from_pixels(pil) or QImage()
        except Exception:
            qimg = QImage()
        if len(self._farmer_pose_cache) > 64:
            self._farmer_pose_cache.clear()
        self._farmer_pose_cache[key] = qimg
        return qimg

    def _stylized_farmer_fallback(self, facing: int, walk_frame: int, flip: bool) -> QImage:
        """Draw a recognizable 16x32 pixel-art Farmer when Stardew's XNB sheet is unavailable."""
        f_dir = int(facing) % 4
        step = int(walk_frame) % 4
        key = (f_dir, self.farmer_gender, step, bool(flip))
        cached = self._farmer_fallback_cache.get(key)
        if cached is not None:
            return cached

        # Draw facing-left by mirroring the right-facing profile cleanly.
        draw_dir = 1 if f_dir == 3 else f_dir
        effective_flip = (not flip) if f_dir == 3 else bool(flip)
        female = self.farmer_gender == "female"
        bob = 1 if step in (1, 3) else 0

        img = QImage(16, 32, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.setPen(Qt.PenStyle.NoPen)

        outline = QColor("#3e2618")
        hat_brim = QColor("#d9a959")
        hat_top = QColor("#ecc474")
        hat_band = QColor("#a63c32" if female else "#3a6ea5")
        hair = QColor("#7b4a26" if female else "#5c3920")
        skin = QColor("#f4c89e")
        skin_shade = QColor("#dca67a")
        eye = QColor("#2a3754")
        shirt = QColor("#c85a5a" if female else "#5186b5")
        overall = QColor("#3f629e")
        overall_hi = QColor("#5379ba")
        buckle = QColor("#f0c85a")
        boot = QColor("#5c3a22")

        # Soft straw hat crown & brim
        hy = 3 + bob
        p.fillRect(4, hy, 8, 1, outline)
        p.fillRect(3, hy + 1, 10, 2, outline)
        p.fillRect(4, hy + 1, 8, 2, hat_top)
        p.fillRect(4, hy + 3, 8, 1, hat_band)
        p.fillRect(1, hy + 4, 14, 2, outline)
        p.fillRect(2, hy + 4, 12, 1, hat_brim)

        # Head + hair
        fy = hy + 5
        p.fillRect(3, fy, 10, 8, outline)
        if draw_dir == 0:
            # Facing up (back of head)
            p.fillRect(4, fy, 8, 7, hair)
            if female:
                p.fillRect(4, fy + 6, 8, 2, hair)
        elif draw_dir == 1:
            # Facing right profile
            p.fillRect(4, fy, 8, 7, skin)
            p.fillRect(4, fy, 4, 5, hair)
            if female:
                p.fillRect(3, fy + 2, 3, 7, hair)
            p.fillRect(10, fy + 3, 1, 2, eye)
            p.fillRect(11, fy + 6, 1, 1, skin_shade)
        else:
            # Facing down (front view)
            p.fillRect(4, fy, 8, 7, skin)
            p.fillRect(4, fy, 8, 2, hair)
            if female:
                p.fillRect(3, fy + 1, 2, 8, hair)
                p.fillRect(11, fy + 1, 2, 8, hair)
            else:
                p.fillRect(4, fy + 1, 1, 2, hair)
                p.fillRect(11, fy + 1, 1, 2, hair)
            p.fillRect(5, fy + 3, 2, 2, eye)
            p.fillRect(9, fy + 3, 2, 2, eye)
            p.fillRect(7, fy + 5, 2, 1, skin_shade)

        # Torso (shirt + denim overalls + brass buckles)
        ty = fy + 8
        p.fillRect(3, ty, 10, 9, outline)
        p.fillRect(4, ty, 8, 8, shirt)
        p.fillRect(4, ty + 3, 8, 5, overall)
        p.fillRect(5, ty + 1, 1, 3, overall_hi)
        p.fillRect(10, ty + 1, 1, 3, overall_hi)
        if draw_dir != 0:
            p.fillRect(5, ty + 3, 1, 1, buckle)
            p.fillRect(10, ty + 3, 1, 1, buckle)

        # Arms (with slight stride swing)
        arm_swing = 1 if step == 1 else (-1 if step == 3 else 0)
        if draw_dir == 1:
            p.fillRect(6 + arm_swing, ty + 1, 3, 6, outline)
            p.fillRect(7 + arm_swing, ty + 2, 2, 3, shirt)
            p.fillRect(7 + arm_swing, ty + 5, 2, 2, skin)
        else:
            p.fillRect(2, ty + 1 + max(0, arm_swing), 2, 6, outline)
            p.fillRect(2, ty + 1 + max(0, arm_swing), 2, 3, shirt)
            p.fillRect(2, ty + 4 + max(0, arm_swing), 2, 2, skin)
            p.fillRect(12, ty + 1 + max(0, -arm_swing), 2, 6, outline)
            p.fillRect(12, ty + 1 + max(0, -arm_swing), 2, 3, shirt)
            p.fillRect(12, ty + 4 + max(0, -arm_swing), 2, 2, skin)

        # Legs & boots
        ly = ty + 8
        left_off = -1 if step == 1 else (1 if step == 3 else 0)
        right_off = -left_off
        p.fillRect(4, ly + max(0, left_off), 3, 4, overall)
        p.fillRect(9, ly + max(0, right_off), 3, 4, overall)
        p.fillRect(4, min(29, ly + 4 + max(0, left_off)), 3, 3, boot)
        p.fillRect(9, min(29, ly + 4 + max(0, right_off)), 3, 3, boot)
        p.end()

        if effective_flip:
            img = self._flip_qimage(img)
        if len(self._farmer_fallback_cache) > 64:
            self._farmer_fallback_cache.clear()
        self._farmer_fallback_cache[key] = img
        return img

    def sprite_frame(self, actor):
        name = actor.get("name")
        st: StageActorState | None = actor.get("_state")

        override_frame: int | None = None
        override_flip: bool | None = None
        if self._preview_pose is not None and self._preview_pose[0] == name:
            override_frame = self._preview_pose[1]
            override_flip = self._preview_pose[2]

        resolved_frame: int | None = (
            override_frame
            if override_frame is not None
            else (st.frame_index if st is not None else None)
        )
        resolved_flip = override_flip if override_flip is not None else (st.flip if st is not None else False)

        if name == "farmer" and resolved_frame is not None and 0 <= resolved_frame <= 125:
            return self._farmer_pose_qimage(resolved_frame, resolved_flip)

        sheet: QImage | None = None
        if st is not None and st.is_temp_actor:
            if st.temp_actor_id and st.temp_actor_id in self.temp_actor_sprites:
                sheet = self.temp_actor_sprites[st.temp_actor_id]
            elif name in self.temp_actor_sprites:
                sheet = self.temp_actor_sprites[name]
            elif name in self.sprites:
                sheet = self.sprites[name]
        else:
            if st is not None:
                if st.outfit_id and st.outfit_id in self.outfit_sprites:
                    sheet = self.outfit_sprites[st.outfit_id]
                elif st.outfit_suffix and f"{name}_{st.outfit_suffix}" in self.outfit_sprites:
                    sheet = self.outfit_sprites[f"{name}_{st.outfit_suffix}"]
            if sheet is None:
                sheet = self.sprites.get(name)

        if sheet is None or sheet.isNull():
            if name == "farmer" and self._studio_mode:
                walk_f = (st.walk_cycle_frame % 4) if st is not None else 0
                return self._stylized_farmer_fallback(self._facing(actor), walk_f, resolved_flip)
            return QImage()

        if st is not None and st.is_temp_actor:
            fw, fh = st.frame_size
            fidx = (
                resolved_frame
                if resolved_frame is not None
                else (2, 1, 0, 3)[self._facing(actor)] * max(1, sheet.width() // max(1, fw)) + (st.walk_cycle_frame % 4)
            )
            frame = self._crop_qimage_frame(sheet, max(0, fidx), frame_w=fw, frame_h=fh)
            if frame.isNull():
                frame = self._crop_qimage_frame(sheet, 0, frame_w=fw, frame_h=fh)
            return self._flip_qimage(frame) if resolved_flip else frame

        if resolved_frame is not None:
            frame = self._crop_qimage_frame(sheet, int(resolved_frame))
            if not frame.isNull():
                return self._flip_qimage(frame) if resolved_flip else frame

        if sheet.width() < 4 or sheet.width() % 4 or sheet.height() < (sheet.width() // 4) * 8:
            return QImage()
        width = sheet.width() // 4
        height = width * 2
        row = (2, 1, 0, 3)[self._facing(actor)]
        col = (st.walk_cycle_frame % 4) if st is not None else 0
        frame = sheet.copy(col * width, row * height, width, height)
        if resolved_flip:
            frame = self._flip_qimage(frame)
        return frame

    @staticmethod
    def _facing(actor):
        facing = actor.get("facing", 2)
        if isinstance(facing, str):
            return {"up": 0, "right": 1, "down": 2, "left": 3}.get(facing, 2)
        return facing % 4

    def select_actor(self, index):
        if 0 <= index < len(self.actors):
            self.selected = index
            self._selected_actor_id = str(self.actors[index].get("name") or "")
            self.update()
        elif index < 0 and self._studio_mode:
            self.selected = -1
            self._selected_actor_id = ""
            self.update()

    def move_selected(self, x, y):
        if not self.actors or not (0 <= self.selected < len(self.actors)):
            return
        actor = self.actors[self.selected]
        x, y = self._clamp_tile(x, y)
        if (actor.get("x"), actor.get("y")) != (x, y):
            actor.update(x=x, y=y)
            self.actorMoved.emit(self.selected, x, y)
            if self._studio_mode:
                self.actorMovedById.emit(str(actor.get("name") or ""), x, y)
            self.update()

    def _effective_camera(self) -> StageCameraState:
        if self._camera_live_override is not None:
            ov = self._camera_live_override
            return StageCameraState(
                x=float(ov["x"]),
                y=float(ov["y"]),
                viewport_tiles=DEFAULT_VIEWPORT_TILES,
                mode=ov.get("mode", "tile"),
                clamp=bool(ov.get("clamp", True)),
                pan_start=ov.get("pan_start"),
                pan_end=ov.get("pan_end"),
                pan_velocity=ov.get("pan_velocity"),
                pan_duration_ms=int(ov.get("duration_ms", self._camera_pan_duration_ms)),
            )
        if self._stage_frame is not None:
            return self._stage_frame.camera
        if self.actors:
            anchor = next((a for a in self.actors if a.get("name") == "$npc"), self.actors[0])
            return StageCameraState(x=float(anchor.get("x", 0)), y=float(anchor.get("y", 0)))
        return StageCameraState(x=8.0, y=6.0)

    def _prop_rect(self, prop: StagePropState, scale: float) -> QRectF:
        px, py = prop.x, prop.y
        if self._prop_dragging_id == prop.instance_id and self._prop_live_pos is not None:
            px, py = self._prop_live_pos
        center = self.tile_point(px, py)
        fw, fh = prop.frame_size
        w = max(scale * 0.75, scale * (fw * prop.scale / 16.0))
        h = max(scale * 0.75, scale * (fh * prop.scale / 16.0))
        return QRectF(center.x() - w / 2.0, center.y() + scale * 0.5 - h, w, h)

    def _prop_at(self, position: QPointF) -> StagePropState | None:
        if self._stage_frame is None or not self._stage_frame.props:
            return None
        scale = self.geometry_grid()[2]
        for prop in reversed(self._stage_frame.props):
            if self._prop_rect(prop, scale).contains(position):
                return prop
        return None

    def focusInEvent(self, event):
        self._focused_by_click = event.reason() == Qt.FocusReason.MouseFocusReason
        super().focusInEvent(event)

    def mousePressEvent(self, event):
        if not self.scene_rect().contains(event.position()):
            self._focused_by_click = False
            return

        if event.button() == Qt.MouseButton.LeftButton and self._choice_rects:
            for idx, rect in enumerate(self._choice_rects):
                if rect.contains(event.position()):
                    self.setFocus()
                    self.choiceSelected.emit(idx)
                    event.accept()
                    return

        if self._studio_mode and event.button() == Qt.MouseButton.RightButton:
            tile = self.tile_at(event.position())
            if tile is not None:
                self.tileContextRequested.emit(tile[0], tile[1], event.globalPosition().toPoint())
                event.accept()
                return

        was_unfocused = (not self.hasFocus()) or self._focused_by_click
        self._focused_by_click = False
        self._finish_all_drags()
        self.setFocus()

        if event.button() == Qt.MouseButton.MiddleButton or (
            event.button() == Qt.MouseButton.LeftButton and self._space_pressed
        ):
            self.panning = True
            self._pan_button = event.button()
            self._pan_position = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        if self._studio_mode:
            self._handle_studio_mouse_press(event)
            return

        if not self.actors:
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

    def _handle_studio_mouse_press(self, event) -> None:
        pos = event.position()
        mods = event.modifiers()
        tool = self._active_tool

        if tool == "select":
            match = self.actor_at(pos)
            if match is not None:
                self.selected = match
                actor = self.actors[match]
                aid = str(actor.get("name") or "")
                self._selected_actor_id = aid
                self.actorSelected.emit(match)
                self.actorSelectedById.emit(aid)
                if mods & Qt.KeyboardModifier.ShiftModifier:
                    st: StageActorState | None = actor.get("_state")
                    self._offset_dragging = True
                    self._offset_actor_id = aid
                    self._offset_start_pos = pos
                    self._offset_start_px = st.pixel_offset if st is not None else (0.0, 0.0)
                    self._offset_live_px = (round(self._offset_start_px[0]), round(self._offset_start_px[1]))
                    self.gestureStarted.emit()
                else:
                    self._drag_offset = pos - self.tile_point(actor.get("x", 0), actor.get("y", 0))
                    self.dragging = True
                    self.gestureStarted.emit()
                self.update()
                event.accept()
                return
            if self.selected != -1 or self._selected_actor_id:
                self.selected = -1
                self._selected_actor_id = ""
                self.actorSelected.emit(-1)
                self.actorSelectedById.emit("")
                self.update()
            event.accept()
            return

        if tool == "walk":
            for facing_dir, rect in self._facing_dial_rects.items():
                if rect.contains(pos):
                    self._walk_edit_final_facing = facing_dir
                    self.walkPathEdited.emit(
                        self._walk_edit_actor_id,
                        list(self._walk_edit_waypoints),
                        self._walk_edit_final_facing,
                    )
                    self.update()
                    event.accept()
                    return
            match = self.actor_at(pos)
            if match is not None and not self._walk_edit_actor_id:
                self.selected = match
                self._selected_actor_id = str(self.actors[match].get("name") or "")
                self._walk_edit_actor_id = self._selected_actor_id
                self.actorSelected.emit(match)
                self.actorSelectedById.emit(self._selected_actor_id)
                self.update()
                event.accept()
                return
            tile = self.tile_at(pos)
            if tile is not None:
                if not self._walk_edit_actor_id and self.actors:
                    idx = self.selected if 0 <= self.selected < len(self.actors) else 0
                    self._walk_edit_actor_id = str(self.actors[idx].get("name") or "")
                tx, ty = tile
                prev = self._last_walk_point()
                if prev is not None and prev[0] != tx and prev[1] != ty:
                    self._walk_edit_waypoints.append(Waypoint(x=tx, y=prev[1]))
                if not self._walk_edit_waypoints or (self._walk_edit_waypoints[-1].x, self._walk_edit_waypoints[-1].y) != (tx, ty):
                    self._walk_edit_waypoints.append(Waypoint(x=tx, y=ty))
                self.walkPathEdited.emit(
                    self._walk_edit_actor_id,
                    list(self._walk_edit_waypoints),
                    self._walk_edit_final_facing,
                )
                self.update()
                event.accept()
            return

        if tool == "camera":
            cam = self._effective_camera()
            if not self._camera_pan_handle.isEmpty() and self._camera_pan_handle.contains(pos):
                self._camera_drag_mode = "pan_end"
                self._camera_pan_duration_ms = max(250, cam.pan_duration_ms or 3000)
                self._camera_live_override = {
                    "mode": "pan",
                    "x": cam.pan_start[0] if cam.pan_start else cam.x,
                    "y": cam.pan_start[1] if cam.pan_start else cam.y,
                    "pan_start": cam.pan_start or (cam.x, cam.y),
                    "pan_end": cam.pan_end or (cam.x + 2.0, cam.y),
                    "pan_velocity": cam.pan_velocity or (1, 0),
                    "duration_ms": self._camera_pan_duration_ms,
                    "clamp": cam.clamp,
                }
                self.gestureStarted.emit()
                event.accept()
                return
            if not self._camera_center_handle.isEmpty() and self._camera_center_handle.contains(pos):
                self._camera_drag_mode = "center"
                self._camera_live_override = {"mode": "tile", "x": cam.x, "y": cam.y, "clamp": cam.clamp}
                self.gestureStarted.emit()
                event.accept()
                return
            tile = self.tile_at(pos)
            if tile is not None:
                if self._camera_pan_mode or (mods & Qt.KeyboardModifier.ShiftModifier):
                    dur = max(250, cam.pan_duration_ms or 3000)
                    vx, vy, ex, ey = snap_camera_pan(cam.x, cam.y, float(tile[0]), float(tile[1]), dur)
                    self._camera_drag_mode = "pan_end"
                    self._camera_live_override = {
                        "mode": "pan",
                        "x": cam.x,
                        "y": cam.y,
                        "pan_start": (cam.x, cam.y),
                        "pan_end": (ex, ey),
                        "pan_velocity": (vx, vy),
                        "duration_ms": dur,
                        "clamp": cam.clamp,
                    }
                    self.gestureStarted.emit()
                    self.cameraChanged.emit({
                        "mode": "pan_to_tile",
                        "x": ex,
                        "y": ey,
                        "pan_velocity": (vx, vy),
                        "duration_ms": dur,
                        "clamp": cam.clamp,
                    })
                else:
                    self._camera_drag_mode = "center"
                    self._camera_live_override = {"mode": "tile", "x": float(tile[0]), "y": float(tile[1]), "clamp": cam.clamp}
                    self.gestureStarted.emit()
                    self.cameraChanged.emit({"mode": "snap_tile", "x": tile[0], "y": tile[1], "clamp": cam.clamp})
                self.update()
                event.accept()
            return

        if tool == "prop":
            existing = self._prop_at(pos)
            if existing is not None:
                self._prop_dragging_id = existing.instance_id
                self._prop_drag_start_pos = pos
                self._prop_drag_origin = (existing.x, existing.y)
                self._prop_live_pos = (existing.x, existing.y)
                self.gestureStarted.emit()
                event.accept()
                return
            tile = self.tile_at(pos)
            if tile is not None:
                payload = dict(self._active_prop_stamp)
                self.propPlaced.emit(float(tile[0]), float(tile[1]), payload)
                self.update()
                event.accept()
            return

    def _last_walk_point(self) -> tuple[int, int] | None:
        if self._walk_edit_waypoints:
            last = self._walk_edit_waypoints[-1]
            return (last.x, last.y)
        for a in self.actors:
            if a.get("name") == self._walk_edit_actor_id:
                return (int(round(a.get("x", 0))), int(round(a.get("y", 0))))
        if self.actors:
            a = self.actors[self.selected if 0 <= self.selected < len(self.actors) else 0]
            return (int(round(a.get("x", 0))), int(round(a.get("y", 0))))
        return None

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self.panning:
            if self._pan_button is not None and not (event.buttons() & self._pan_button):
                self._finish_pan()
                return
            self.pan_by(pos - self._pan_position)
            self._pan_position = pos
            return

        if self._choice_rects:
            hovered = next((i for i, r in enumerate(self._choice_rects) if r.contains(pos)), -1)
            if hovered != self._hovered_choice:
                self._hovered_choice = hovered
                self.update()

        if self._offset_dragging:
            scale = self.geometry_grid()[2]
            delta = pos - self._offset_start_pos
            new_dx = round(self._offset_start_px[0] + delta.x() * (64.0 / max(1.0, scale)))
            new_dy = round(self._offset_start_px[1] + delta.y() * (64.0 / max(1.0, scale)))
            if self._offset_live_px != (new_dx, new_dy):
                self._offset_live_px = (new_dx, new_dy)
                self.actorOffsetChanged.emit(self._offset_actor_id, new_dx, new_dy)
                self.update()
            return

        if self._camera_drag_mode is not None and self._camera_live_override is not None:
            world = self.world_at(pos)
            if self._camera_drag_mode == "center":
                tx, ty = self._clamp_tile(math.floor(world.x()), math.floor(world.y()))
                if (self._camera_live_override["x"], self._camera_live_override["y"]) != (float(tx), float(ty)):
                    self._camera_live_override["x"] = float(tx)
                    self._camera_live_override["y"] = float(ty)
                    self.cameraChanged.emit({
                        "mode": "snap_tile",
                        "x": tx,
                        "y": ty,
                        "clamp": self._camera_live_override["clamp"],
                    })
                    self.update()
            elif self._camera_drag_mode == "pan_end":
                sx, sy = self._camera_live_override["pan_start"]
                dur = self._camera_live_override["duration_ms"]
                vx, vy, ex, ey = snap_camera_pan(sx, sy, world.x() - 0.5, world.y() - 0.5, dur)
                if self._camera_live_override.get("pan_velocity") != (vx, vy):
                    self._camera_live_override["pan_velocity"] = (vx, vy)
                    self._camera_live_override["pan_end"] = (ex, ey)
                    self.cameraChanged.emit({
                        "mode": "pan_to_tile",
                        "x": ex,
                        "y": ey,
                        "pan_velocity": (vx, vy),
                        "duration_ms": dur,
                        "clamp": self._camera_live_override["clamp"],
                    })
                    self.update()
            return

        if self._prop_dragging_id:
            scale = self.geometry_grid()[2]
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                delta = pos - self._prop_drag_start_pos
                nx = round(self._prop_drag_origin[0] + delta.x() / max(1.0, scale), 3)
                ny = round(self._prop_drag_origin[1] + delta.y() / max(1.0, scale), 3)
            else:
                tile = self._drag_tile_at(pos)
                nx, ny = float(tile[0]), float(tile[1])
            if self._prop_live_pos != (nx, ny):
                self._prop_live_pos = (nx, ny)
                self.propPlaced.emit(nx, ny, {"instance_id": self._prop_dragging_id, "moved": True})
                self.update()
            return

        if self._studio_mode and self._active_tool == "prop" and not self.dragging:
            hover_tile = self.tile_at(pos)
            if hover_tile != self._prop_hover_tile:
                self._prop_hover_tile = hover_tile
                self.update()

        if self.dragging:
            tile = self._drag_tile_at(pos - self._drag_offset)
            if tile is not None:
                self.move_selected(*tile)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._finish_all_drags()
        if self.panning and (self._pan_button is None or event.button() == self._pan_button):
            self._finish_pan()

    def _finish_gesture(self):
        if self.dragging:
            self.dragging = False
            self._drag_offset = QPointF()
            self.gestureFinished.emit()

    def _finish_all_drags(self):
        had_any = (
            self.dragging
            or self._offset_dragging
            or self._camera_drag_mode is not None
            or bool(self._prop_dragging_id)
        )
        self.dragging = False
        self._drag_offset = QPointF()
        self._offset_dragging = False
        self._offset_actor_id = ""
        self._camera_drag_mode = None
        self._prop_dragging_id = ""
        if had_any:
            self.gestureFinished.emit()
            self.update()

    def _finish_pan(self, *, clear_space=False, force=False):
        if clear_space:
            self._space_pressed = False
        if force or not clear_space or self._pan_button != Qt.MouseButton.MiddleButton:
            self.panning = False
            self._pan_button = None
        self._update_tool_cursor()

    def focusOutEvent(self, event):
        self._focused_by_click = False
        self._finish_all_drags()
        self._finish_pan(clear_space=True, force=True)
        super().focusOutEvent(event)

    def hideEvent(self, event):
        self._focused_by_click = False
        self._prop_hover_tile = None
        self._finish_all_drags()
        self._finish_pan(clear_space=True, force=True)
        super().hideEvent(event)

    def leaveEvent(self, event):
        if self._prop_hover_tile is not None:
            self._prop_hover_tile = None
            self.update()
        super().leaveEvent(event)

    def event(self, event):
        if event.type() in (QEvent.Type.UngrabMouse, QEvent.Type.WindowDeactivate) and hasattr(self, "dragging"):
            self._focused_by_click = False
            self._finish_all_drags()
            self._finish_pan(clear_space=True, force=True)
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self._finish_all_drags()
                self._space_pressed = True
                if not self.panning:
                    self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return

        if self._studio_mode and not event.modifiers():
            hotkey_tool = {
                Qt.Key.Key_1: "select",
                Qt.Key.Key_2: "walk",
                Qt.Key.Key_3: "camera",
                Qt.Key.Key_4: "prop",
            }.get(event.key())
            if hotkey_tool is not None:
                self.set_tool(hotkey_tool)
                event.accept()
                return

        was_dragging = self.dragging or self.panning or self._offset_dragging or self._camera_drag_mode is not None
        self._finish_all_drags()
        if event.key() == Qt.Key.Key_Escape and (was_dragging or self._space_pressed):
            self._finish_pan(clear_space=True, force=True)
            event.accept()
            return
        delta = {
            Qt.Key.Key_Left: (-1, 0),
            Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Up: (0, -1),
            Qt.Key.Key_Down: (0, 1),
        }.get(event.key())
        if delta and self.actors and 0 <= self.selected < len(self.actors) and not self.panning and not self._space_pressed:
            actor = self.actors[self.selected]
            self.move_selected(int(round(actor.get("x", 0))) + delta[0], int(round(actor.get("y", 0))) + delta[1])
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
            self._finish_all_drags()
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
        if not self.camera_guide_visible and not (self._studio_mode and self._active_tool == "camera"):
            return QRectF()
        if self._studio_mode and self._stage_frame is not None:
            cam = self._effective_camera()
            if cam.is_black_viewport:
                return QRectF()
            center = self.tile_point(cam.x, cam.y)
            w, h = cam.viewport_tiles[0] * scale, cam.viewport_tiles[1] * scale
            return QRectF(center.x() - w / 2.0, center.y() - h / 2.0, w, h)
        if not self.actors:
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
        if self._camera_view:
            return ""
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
        self._camera_center_handle = QRectF()
        self._camera_pan_handle = QRectF()
        if self._camera_view:
            return
        guide = self._camera_guide_rect(scale)
        if guide.isEmpty():
            return
        is_gold = self._studio_mode and (self._active_tool == "camera" or self._stage_frame is not None)
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        halo = QColor("#fff7dc" if is_gold else COLORS["paper"])
        halo.setAlpha(165)
        painter.setPen(QPen(halo, 3.2, Qt.PenStyle.DashLine))
        painter.drawRect(guide)
        ink = QColor("#caa566" if is_gold else COLORS["outline"])
        ink.setAlpha(220 if is_gold else 150)
        painter.setPen(QPen(ink, 1.8 if is_gold else 1.5, Qt.PenStyle.DashLine))
        painter.drawRect(guide)
        if self.background.isNull():
            self._paint_corner_brackets(painter, guide)

        if self._studio_mode and self._active_tool == "camera":
            c = guide.center()
            self._camera_center_handle = QRectF(c.x() - 10, c.y() - 10, 20, 20)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setBrush(QColor("#fdf4dc"))
            painter.setPen(QPen(QColor("#8a611c"), 1.8))
            painter.drawEllipse(self._camera_center_handle)
            painter.drawLine(QPointF(c.x() - 5, c.y()), QPointF(c.x() + 5, c.y()))
            painter.drawLine(QPointF(c.x(), c.y() - 5), QPointF(c.x(), c.y() + 5))

            cam = self._effective_camera()
            end_tile = cam.pan_end or (cam.x + 3.0, cam.y)
            end_pt = self.tile_point(end_tile[0], end_tile[1])
            if cam.pan_end is not None or self._camera_pan_mode:
                w, h = cam.viewport_tiles[0] * scale, cam.viewport_tiles[1] * scale
                end_rect = QRectF(end_pt.x() - w / 2.0, end_pt.y() - h / 2.0, w, h)
                pan_ink = QColor("#caa566" if self._camera_pan_mode else "#2f6c3e")
                painter.setPen(QPen(pan_ink, 2.0, Qt.PenStyle.DotLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(end_rect)
                painter.setPen(QPen(pan_ink, 2.2, Qt.PenStyle.DashLine))
                painter.drawLine(c, end_pt)
            self._camera_pan_handle = QRectF(end_pt.x() - 9, end_pt.y() - 9, 18, 18)
            painter.setBrush(QColor("#caa566" if self._camera_pan_mode else "#2f6c3e"))
            painter.setPen(QPen(QColor("#fffcf5"), 1.6))
            painter.drawRoundedRect(self._camera_pan_handle, 4, 4)

        tag = self._camera_tag_rect(guide, self.scene_rect(), notice_rect=notice_rect, occupied=occupied)
        if not tag.isEmpty():
            tag_bg = QColor("#fdf4dc" if is_gold else COLORS["paper"])
            tag_bg.setAlpha(220)
            painter.setPen(QPen(QColor("#caa566" if is_gold else COLORS["rule_strong"]), 1))
            painter.setBrush(tag_bg)
            painter.drawRoundedRect(tag, 3, 3)
            painter.setFont(ui_font(10))
            painter.setPen(QColor("#6e4c14" if is_gold else COLORS["muted"]))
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

    def _paint_collision_overlay(self, painter: QPainter, viewport: QRectF, left: float, top: float, scale: float, ox: float, oy: float) -> None:
        if self._camera_view or not self._collision_overlay_visible:
            return
        if self.collision_grid is None or self.map_size is None:
            return
        w, h = self.map_size
        col_min = max(0, math.floor(left))
        col_max = min(w - 1, math.ceil(left + viewport.width() / scale))
        row_min = max(0, math.floor(top))
        row_max = min(h - 1, math.ceil(top + viewport.height() / scale))
        solid_fill = QColor(204, 75, 57, 72)
        water_fill = QColor(62, 134, 206, 72)
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        for row in range(row_min, row_max + 1):
            base = row * w
            y = oy + (row - top) * scale
            for col in range(col_min, col_max + 1):
                cell = self.collision_grid[base + col]
                if cell == COLLISION_SOLID:
                    painter.fillRect(QRectF(ox + (col - left) * scale, y, scale, scale), solid_fill)
                elif cell == COLLISION_WATER:
                    painter.fillRect(QRectF(ox + (col - left) * scale, y, scale, scale), water_fill)
        painter.restore()

    def _paint_tile_overlays(self, painter: QPainter, scale: float) -> None:
        if self._stage_frame is None or not self._stage_frame.tile_overlays:
            return
        painter.save()
        for ov in self._stage_frame.tile_overlays:
            tl = self.tile_point(ov.x, ov.y) - QPointF(scale * 0.5, scale * 0.5)
            rect = QRectF(tl.x(), tl.y(), max(1, ov.width) * scale, max(1, ov.height) * scale)
            if ov.mode == "make_invisible":
                painter.setBrush(QColor(80, 180, 210, 38))
                painter.setPen(QPen(QColor(50, 150, 190, 180), 1.5, Qt.PenStyle.DashLine))
                painter.drawRect(rect)
            elif ov.mode == "remove_tile":
                painter.setBrush(QColor(180, 60, 50, 48))
                painter.setPen(QPen(QColor(180, 60, 50, 180), 1.2, Qt.PenStyle.DotLine))
                painter.drawRect(rect)
            elif ov.mode == "change_tile":
                painter.setBrush(QColor(95, 165, 95, 48))
                painter.setPen(QPen(QColor(47, 108, 62, 180), 1.2))
                painter.drawRect(rect)
        painter.restore()

    def _paint_prop(self, painter: QPainter, prop: StagePropState, scale: float) -> None:
        rect = self._prop_rect(prop, scale)
        painter.save()
        painter.setOpacity(max(0.0, min(1.0, prop.alpha)))

        if prop.kind == "lantern" or prop.preset == "lantern_glow":
            rad = max(scale * 1.5, prop.light_radius * scale)
            center = rect.center()
            grad = QRadialGradient(center, rad)
            grad.setColorAt(0.0, QColor(255, 224, 130, 145))
            grad.setColorAt(0.55, QColor(255, 188, 84, 65))
            grad.setColorAt(1.0, QColor(255, 180, 64, 0))
            painter.setBrush(grad)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(center, rad, rad)
            painter.restore()
            return

        if prop.kind == "prop_asset" and prop.prop_asset_id and prop.prop_asset_id in self.prop_textures:
            sheet = self.prop_textures[prop.prop_asset_id]
            fw, fh = prop.frame_size
            sx = prop.src_x + prop.frame_index * fw
            sy = prop.src_y
            if sx + fw <= sheet.width() and sy + fh <= sheet.height():
                cell = sheet.copy(sx, sy, fw, fh)
                if prop.flip:
                    cell = self._flip_qimage(cell)
                painter.drawImage(rect, cell)
                painter.restore()
                return

        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        c = rect.center()
        r = min(rect.width(), rect.height()) * 0.42
        if prop.preset == "floating_heart":
            heart_box = QRectF(c.x() - r, c.y() - r, r * 2.0, r * 2.0)
            _paint_pixel_heart(painter, heart_box, fill="#cc4b39")
        elif prop.preset == "sparkles":
            painter.setPen(QPen(QColor("#f5d152"), 2.0))
            painter.drawLine(QPointF(c.x() - r, c.y()), QPointF(c.x() + r, c.y()))
            painter.drawLine(QPointF(c.x(), c.y() - r), QPointF(c.x(), c.y() + r))
        elif prop.preset in ("smoke", "explosion_puff"):
            fill = QColor(245, 196, 110, 170) if prop.preset == "explosion_puff" else QColor(228, 224, 214, 175)
            painter.setBrush(fill)
            painter.setPen(QPen(QColor("#8e8579"), 1.2))
            painter.drawEllipse(c, r, r * 0.85)
        elif prop.preset == "splash":
            painter.setBrush(QColor(110, 186, 240, 180))
            painter.setPen(QPen(QColor("#4a8ec2"), 1.2))
            painter.drawEllipse(c, r * 0.9, r * 0.6)
        elif prop.preset == "electric_sparks":
            painter.setPen(QPen(QColor("#ffe64d"), 2.2))
            painter.drawPolyline(QPolygonF([
                QPointF(c.x() - r, c.y() - r * 0.4),
                QPointF(c.x(), c.y() - r * 0.1),
                QPointF(c.x() - r * 0.2, c.y() + r * 0.2),
                QPointF(c.x() + r, c.y() + r * 0.5),
            ]))
        elif prop.preset == "sword_swipe":
            painter.setPen(QPen(QColor("#eef4ff"), 3.0))
            painter.drawArc(rect.toRect(), 30 * 16, 120 * 16)
        else:
            bg = QColor("#fdf4dc" if prop.placeholder else COLORS["paper"])
            bg.setAlpha(215)
            border = QColor("#caa566" if prop.placeholder else COLORS["rule_strong"])
            painter.setBrush(bg)
            painter.setPen(QPen(border, 1.5, Qt.PenStyle.DashLine if prop.placeholder else Qt.PenStyle.SolidLine))
            painter.drawRoundedRect(rect, 4, 4)
            label_text = prop.item_id or prop.big_craftable_id or prop.preset or "Prop"
            painter.setFont(ui_font(9, bold=True))
            painter.setPen(QColor(COLORS["text"]))
            painter.drawText(rect.adjusted(2, 0, -2, 0), Qt.AlignmentFlag.AlignCenter, label_text[:8])
        painter.restore()

    def _paint_actor_extras(self, painter: QPainter, actor: dict[str, Any], rect: QRectF, scale: float) -> None:
        st: StageActorState | None = actor.get("_state")
        if st is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if st.placeholder:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#caa566"), 1.8, Qt.PenStyle.DashLine))
            painter.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 4, 4)

        if st.emote_id is not None:
            bubble = QRectF(rect.center().x() - 14, rect.top() - 28, 28, 22)
            painter.setBrush(QColor("#fffcf5"))
            painter.setPen(QPen(QColor(COLORS["wood_outer"]), 1.5))
            painter.drawRoundedRect(bubble, 6, 6)
            _paint_emote_glyph(painter, bubble, st.emote_id)

        if st.text_above_head:
            font = ui_font(10, bold=True)
            fm = QFontMetrics(font)
            tw = min(190, max(48, fm.horizontalAdvance(st.text_above_head) + 18))
            bubble = QRectF(rect.center().x() - tw / 2.0, rect.top() - 32, tw, 24)
            painter.setBrush(QColor("#fffdf6"))
            painter.setPen(QPen(QColor(COLORS["wood_outer"]), 1.4))
            painter.drawRoundedRect(bubble, 6, 6)
            painter.setFont(font)
            painter.setPen(QColor(COLORS["text"]))
            elided = fm.elidedText(st.text_above_head, Qt.TextElideMode.ElideRight, int(tw - 10))
            painter.drawText(bubble, Qt.AlignmentFlag.AlignCenter, elided)

        if st.item_above_head or st.eating_item_id:
            tag = st.item_above_head or st.eating_item_id or ""
            badge = QRectF(rect.center().x() - 22, rect.top() - 26, 44, 18)
            painter.setBrush(QColor("#fdf4dc"))
            painter.setPen(QPen(QColor("#a68253"), 1.3))
            painter.drawRoundedRect(badge, 4, 4)
            painter.setFont(ui_font(9, bold=True))
            painter.setPen(QColor("#5c3018"))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, tag[:6])

        if st.kiss_frame:
            _paint_pixel_heart(painter, QRectF(rect.center().x() - 8, rect.top() - 18, 16, 14), fill="#cc4b39")

        painter.restore()

    def _paint_walk_ghosts(self, painter: QPainter, scale: float) -> None:
        self._facing_dial_rects = {}
        if self._camera_view:
            return
        ghosts: list[StageWalkGhost] = []
        if self._studio_mode and self._active_tool == "walk" and self._walk_edit_waypoints:
            start_pt = None
            for a in self.actors:
                if a.get("name") == self._walk_edit_actor_id:
                    start_pt = (float(a.get("x", 0)), float(a.get("y", 0)))
                    break
            if start_pt is not None:
                pts = [start_pt] + [(float(w.x), float(w.y)) for w in self._walk_edit_waypoints]
                pauses = [0] + [w.pause_ms for w in self._walk_edit_waypoints]
                ghosts.append(
                    StageWalkGhost(
                        actor_id=self._walk_edit_actor_id,
                        points=tuple(pts),
                        waypoint_pauses=tuple(pauses),
                        final_facing=self._walk_edit_final_facing,
                    )
                )
        elif self._stage_frame is not None and self._stage_frame.walk_ghosts:
            ghosts.extend(self._stage_frame.walk_ghosts)

        if not ghosts:
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        line_w = max(1.8, min(3.2, scale / 8.0))
        for ghost in ghosts:
            if len(ghost.points) < 2:
                continue
            screen_pts = [self.tile_point(px, py) for px, py in ghost.points]
            for i in range(len(screen_pts) - 1):
                a, b = screen_pts[i], screen_pts[i + 1]
                dx, dy = b.x() - a.x(), b.y() - a.y()
                dist = math.hypot(dx, dy)
                if dist < 1e-3:
                    continue
                painter.setPen(QPen(QColor(255, 252, 245, 200), line_w + 2.0, Qt.PenStyle.DashLine))
                painter.drawLine(a, b)
                painter.setPen(QPen(QColor("#2f6c3e" if ghost.blocking else "#b87528"), line_w, Qt.PenStyle.DashLine))
                painter.drawLine(a, b)
                if dist >= 14.0:
                    ux, uy = dx / dist, dy / dist
                    alen = max(7.0, min(11.0, scale * 0.35))
                    mid = QPointF(a.x() + dx * 0.55, a.y() + dy * 0.55)
                    tip = QPointF(mid.x() + ux * alen * 0.5, mid.y() + uy * alen * 0.5)
                    tail = QPointF(mid.x() - ux * alen * 0.5, mid.y() - uy * alen * 0.5)
                    perp = QPointF(-uy * alen * 0.45, ux * alen * 0.45)
                    painter.setPen(QPen(QColor(COLORS["outline"]), 1.0))
                    painter.setBrush(QColor("#2f6c3e"))
                    painter.drawPolygon(QPolygonF([tip, tail + perp, tail - perp]))

                gx0, gy0 = int(round(ghost.points[i][0])), int(round(ghost.points[i][1]))
                gx1, gy1 = int(round(ghost.points[i + 1][0])), int(round(ghost.points[i + 1][1]))
                steps = max(abs(gx1 - gx0), abs(gy1 - gy0))
                if steps > 0 and self.collision_grid is not None:
                    sx = (gx1 - gx0) / steps
                    sy = (gy1 - gy0) / steps
                    for s in range(1, steps + 1):
                        tx, ty = round(gx0 + sx * s), round(gy0 + sy * s)
                        if self.is_tile_blocked(tx, ty) != COLLISION_PASSABLE:
                            bp = self.tile_point(tx, ty)
                            warn_r = QRectF(bp.x() - 8, bp.y() - 8, 16, 16)
                            painter.setBrush(QColor("#cc4b39"))
                            painter.setPen(QPen(QColor("#ffffff"), 1.2))
                            painter.drawEllipse(warn_r)
                            painter.setFont(ui_font(10, bold=True))
                            painter.setPen(QColor("#ffffff"))
                            painter.drawText(warn_r, Qt.AlignmentFlag.AlignCenter, "!")

            for idx, sp in enumerate(screen_pts[1:], 1):
                badge = QRectF(sp.x() - 10, sp.y() - 10, 20, 20)
                painter.setBrush(QColor("#2f6c3e"))
                painter.setPen(QPen(QColor("#fffcf5"), 1.5))
                painter.drawEllipse(badge)
                painter.setFont(ui_font(10, bold=True))
                painter.setPen(QColor("#ffffff"))
                painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(idx))

            if self._studio_mode and self._active_tool == "walk":
                dest = screen_pts[-1]
                r = max(18.0, min(28.0, scale * 0.72))
                for facing_dir, (ox_d, oy_d, sym) in {
                    0: (0, -r, "↑"),
                    1: (r, 0, "→"),
                    2: (0, r, "↓"),
                    3: (-r, 0, "←"),
                }.items():
                    drect = QRectF(dest.x() + ox_d - 9, dest.y() + oy_d - 9, 18, 18)
                    self._facing_dial_rects[facing_dir] = drect
                    active = ghost.final_facing == facing_dir
                    painter.setBrush(QColor("#cc4b39" if active else "#fffcf5"))
                    painter.setPen(QPen(QColor("#5c3018"), 1.3))
                    painter.drawRoundedRect(drect, 4, 4)
                    painter.setFont(ui_font(10, bold=True))
                    painter.setPen(QColor("#ffffff" if active else COLORS["text"]))
                    painter.drawText(drect, Qt.AlignmentFlag.AlignCenter, sym)
        painter.restore()

    def _paint_prop_stamp_preview(self, painter: QPainter, scale: float) -> None:
        if (
            not self._studio_mode
            or self._active_tool != "prop"
            or self._camera_view
            or self._prop_dragging_id
            or self._prop_hover_tile is None
        ):
            return
        tx, ty = self._prop_hover_tile
        center = self.tile_point(tx, ty)
        rect = QRectF(center.x() - scale * 0.5, center.y() - scale * 0.5, scale, scale)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        fill = QColor(COLORS["gold_soft"])
        fill.setAlpha(120)
        painter.setBrush(fill)
        painter.setPen(QPen(QColor(COLORS["gold"]), 1.8, Qt.PenStyle.DashLine))
        painter.drawRoundedRect(rect, 3, 3)

        stamp = self._active_prop_stamp or {}
        prop_id = stamp.get("prop_asset_id")
        if prop_id and prop_id in self.prop_textures:
            painter.setOpacity(0.72)
            painter.drawImage(rect, self.prop_textures[prop_id])
            painter.setOpacity(1.0)

        caption = str(
            stamp.get("label")
            or stamp.get("preset")
            or stamp.get("item_id")
            or stamp.get("big_craftable_id")
            or "Prop"
        ).replace("_", " ").strip()
        if caption:
            font = ui_font(9, bold=True)
            fm = QFontMetrics(font)
            tw = min(140.0, fm.horizontalAdvance(caption) + 12.0)
            pill = QRectF(center.x() - tw / 2.0, rect.top() - 20.0, tw, 17.0)
            bg = QColor("#fdf4dc")
            bg.setAlpha(232)
            painter.setBrush(bg)
            painter.setPen(QPen(QColor("#caa566"), 1.0))
            painter.drawRoundedRect(pill, 4, 4)
            painter.setFont(font)
            painter.setPen(QColor(COLORS["text"]))
            elided = fm.elidedText(caption, Qt.TextElideMode.ElideRight, int(tw - 8))
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, elided)
        painter.restore()

    def _paint_lighting_and_fades(self, painter: QPainter, viewport: QRectF) -> None:
        if self._stage_frame is None:
            return
        lt: StageLightingState = self._stage_frame.lighting
        cam: StageCameraState = self._stage_frame.camera

        painter.save()
        if lt.multiply_rgb != (255, 255, 255):
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
            painter.fillRect(viewport, QColor(*lt.multiply_rgb))
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        # Rain streaks when outdoors in rain/storm (MF-5 honest preview)
        if lt.rain_overrides_ambient:
            painter.setPen(QPen(QColor(195, 220, 255, 90), 1.2))
            offset = (self._stage_frame.elapsed_ms // 28) % 32
            x = viewport.left() - 32 + offset
            while x < viewport.right() + 32:
                y = viewport.top() + ((int(x) * 19) % 48)
                while y < viewport.bottom():
                    painter.drawLine(QPointF(x, y), QPointF(x - 6, y + 14))
                    y += 56
                x += 34

        if lt.glow_rgb is not None and lt.glow_alpha > 0.001:
            gcol = QColor(*lt.glow_rgb)
            gcol.setAlphaF(max(0.0, min(1.0, lt.glow_alpha)))
            painter.fillRect(viewport, gcol)

        if lt.screen_flash_alpha > 0.001:
            fcol = QColor(255, 255, 255)
            fcol.setAlphaF(max(0.0, min(1.0, lt.screen_flash_alpha)))
            painter.fillRect(viewport, fcol)

        fade_a = 1.0 if cam.is_black_viewport else lt.fade_alpha
        if fade_a > 0.001:
            bcol = QColor(0, 0, 0)
            bcol.setAlphaF(max(0.0, min(1.0, fade_a)))
            painter.fillRect(viewport, bcol)
        painter.restore()

    def _resolve_portrait_frame(self, dlg: StageDialogueOverlay) -> QImage:
        sheet: QImage | None = None
        if dlg.portrait_outfit_id and dlg.portrait_outfit_id in self.outfit_portraits:
            sheet = self.outfit_portraits[dlg.portrait_outfit_id]
        elif dlg.portrait_suffix and f"{dlg.speaker_id}_{dlg.portrait_suffix}" in self.outfit_portraits:
            sheet = self.outfit_portraits[f"{dlg.speaker_id}_{dlg.portrait_suffix}"]
        if sheet is None:
            sheet = self.portraits.get(dlg.speaker_id)
        if sheet is None or sheet.isNull() or sheet.width() < 2:
            return QImage()
        size = sheet.width() // 2
        if size <= 0 or sheet.height() < size:
            return QImage()
        rows = sheet.height() // size
        idx = max(0, dlg.emotion_index)
        if idx >= rows * 2:
            idx = 0
        return sheet.copy((idx % 2) * size, (idx // 2) * size, size, size)

    def _should_paint_dialogue_overlay(self) -> bool:
        if self._stage_frame is None or self._stage_frame.dialogue is None:
            return False
        dlg = self._stage_frame.dialogue
        if dlg.style == "choice":
            return bool(self._dialogue_overlay_visible or self._stage_frame.waiting_for_choice)
        return bool(self._dialogue_overlay_visible)

    def _paint_dialogue_overlay(self, painter: QPainter, viewport: QRectF) -> None:
        self._choice_rects = []
        self._dialogue_outer_rect = QRectF()
        self._dialogue_text_rect = QRectF()
        self._dialogue_name_rect = QRectF()
        if not self._should_paint_dialogue_overlay():
            return
        assert self._stage_frame is not None and self._stage_frame.dialogue is not None
        dlg = self._stage_frame.dialogue
        if viewport.width() < 180 or viewport.height() < 120:
            return

        painter.save()
        if dlg.style == "choice":
            opts = dlg.choice_options
            box_w = min(viewport.width() - 28.0, 500.0)
            row_h = 30.0
            prompt_h = 28.0 if dlg.choice_prompt else 8.0
            total_h = min(viewport.height() - 24.0, prompt_h + len(opts) * (row_h + 6.0) + 28.0)
            box_x = viewport.center().x() - box_w / 2.0
            box_y = viewport.bottom() - total_h - 12.0
            outer = QRect(int(box_x), int(box_y), int(box_w), int(total_h))
            self._dialogue_outer_rect = QRectF(outer)
            inner = _draw_wood_frame(painter, outer, px=2, fill=COLORS["dialogue_paper"])
            cur_y = float(inner.top() + 6)
            if dlg.choice_prompt:
                painter.setFont(ui_font(12, bold=True))
                painter.setPen(QColor(COLORS["text"]))
                painter.drawText(
                    QRectF(inner.left() + 10, cur_y, inner.width() - 20, 22),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    painter.fontMetrics().elidedText(dlg.choice_prompt, Qt.TextElideMode.ElideRight, max(20, inner.width() - 20)),
                )
                cur_y += 26.0
            for idx, opt_label in enumerate(opts):
                if cur_y + row_h > inner.bottom() - 2:
                    break
                btn_rect = QRectF(inner.left() + 10, cur_y, max(40.0, inner.width() - 20), row_h)
                self._choice_rects.append(btn_rect)
                hovered = idx == self._hovered_choice
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.setBrush(QColor("#fdf4dc" if hovered else "#fffcf5"))
                painter.setPen(QPen(QColor("#cc4b39" if hovered else "#a68253"), 1.6 if hovered else 1.2))
                painter.drawRoundedRect(btn_rect, 4, 4)
                painter.setFont(ui_font(12, bold=hovered))
                painter.setPen(QColor(COLORS["text"]))
                elided = painter.fontMetrics().elidedText(opt_label, Qt.TextElideMode.ElideRight, max(20, int(btn_rect.width() - 22)))
                painter.drawText(btn_rect.adjusted(10, 0, -10, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
                cur_y += row_h + 6.0
            painter.restore()
            return

        compact = viewport.height() < 300.0 or viewport.width() < 520.0
        tight_stage = viewport.height() < 165.0
        bottom_margin = 4.0 if tight_stage else (6.0 if compact else 10.0)
        horiz_margin = 16.0 if compact else 24.0
        box_w = min(viewport.width() - horiz_margin, 540.0)
        max_avail_h = max(84.0, viewport.height() - bottom_margin - (6.0 if tight_stage else 8.0))
        min_box_h = 100.0 if tight_stage else (106.0 if compact else 112.0)
        desired_h = max(min_box_h, viewport.height() * (0.40 if compact else 0.30))
        box_h = min(132.0, max_avail_h, desired_h)
        box_x = viewport.center().x() - box_w / 2.0
        box_y = max(viewport.top() + 4.0, viewport.bottom() - box_h - bottom_margin)
        outer = QRect(int(box_x), int(box_y), int(box_w), int(box_h))
        self._dialogue_outer_rect = QRectF(outer)
        inner = _draw_wood_frame(painter, outer, px=2, fill=COLORS["dialogue_paper"])

        tight_inner = inner.height() < 96
        text_right = inner.right() - 10
        if dlg.show_portrait and inner.width() > 220:
            bay_w = min(118, max(84, inner.width() // 4))
            bay = QRect(inner.right() - bay_w, inner.top(), bay_w, inner.height())
            painter.fillRect(bay, QColor("#f5e7cb"))
            painter.fillRect(bay.left() - 2, inner.top(), 2, inner.height(), QColor("#7c431f"))
            portrait = self._resolve_portrait_frame(dlg)
            name_font = display_font(11 if tight_inner else 12)
            painter.setFont(name_font)
            name_h = painter.fontMetrics().height() + 2
            top_pad = 4 if tight_inner else 5
            gap = 3
            psize = min(bay.width() - 14, max(32, bay.height() - name_h - top_pad - gap - 3))
            prect = QRect(bay.center().x() - psize // 2, bay.top() + top_pad, psize, psize)
            painter.fillRect(prect.adjusted(-2, -2, 2, 2), QColor(COLORS["wood_outer"]))
            if not portrait.isNull():
                smooth = portrait.width() > max(64, prect.width() * painter.device().devicePixelRatioF())
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, smooth)
                painter.drawImage(prect, portrait)
            else:
                painter.fillRect(prect, QColor("#efe0bf"))
            name_top = prect.bottom() + gap
            name_rect = QRect(bay.left() + 4, name_top, bay.width() - 8, max(1, bay.bottom() - name_top - 1))
            self._dialogue_name_rect = QRectF(name_rect)
            painter.setPen(QColor(COLORS["text"]))
            elided_name = painter.fontMetrics().elidedText(dlg.display_name or dlg.speaker_id, Qt.TextElideMode.ElideRight, name_rect.width())
            painter.drawText(name_rect, Qt.AlignmentFlag.AlignCenter, elided_name)
            text_right = bay.left() - 10

        lines = dlg.pages[dlg.current_page] if dlg.pages and dlg.current_page < len(dlg.pages) else (dlg.raw_text,)
        body = _format_overlay_hearts("\n".join(lines))
        pad_v = 5 if tight_inner else 8
        pad_h = 10 if tight_inner else 12
        text_rect = QRectF(
            inner.left() + pad_h,
            inner.top() + pad_v,
            max(40, text_right - inner.left() - pad_h),
            max(24, inner.height() - pad_v * 2),
        )
        self._dialogue_text_rect = QRectF(text_rect)
        painter.setFont(ui_font(12 if tight_inner else 13))
        painter.setPen(QColor(COLORS["text"]))
        opt = QTextOption(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        opt.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        painter.drawText(text_rect, body, opt)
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
        bg_hex = (
            self._stage_frame.lighting.bg_color_hex
            if self._stage_frame is not None and self._stage_frame.lighting.bg_color_hex
            else COLORS["canvas_bg"]
        )
        painter.fillRect(viewport, QColor(bg_hex))

        if not self.background.isNull():
            painter.drawImage(map_rect, self.background)
            if not self._camera_view:
                painter.setPen(QPen(QColor(COLORS["rule_strong"]), 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(map_rect)
        else:
            self._paint_empty_backdrop(painter, viewport, left, top, scale, ox, oy)

        self._paint_tile_overlays(painter, scale)
        self._paint_collision_overlay(painter, viewport, left, top, scale, ox, oy)

        if self.grid_visible and not self._camera_view:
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
        if not self.actors and not self._camera_view:
            self._paint_empty_state(painter, viewport, notice_rect=notice_rect)

        props_all = self._stage_frame.props if self._stage_frame is not None else ()
        for pr in props_all:
            if pr.depth_mode == "behind":
                self._paint_prop(painter, pr, scale)

        y_items: list[tuple[float, int, str, Any]] = []
        for idx in order:
            y_items.append((float(self.actors[idx].get("y", 0)), idx, "actor", idx))
        for p_idx, pr in enumerate(props_all):
            if pr.depth_mode == "y_sort":
                y_items.append((pr.y, len(self.actors) + p_idx, "prop", pr))
        y_items.sort(key=lambda item: (item[0], item[1]))

        for _, _, kind, payload in y_items:
            if kind == "prop":
                self._paint_prop(painter, payload, scale)
                continue
            index = payload
            actor = self.actors[index]
            frame = frames[index]
            if frame.isNull():
                continue
            target = self.actor_rect(index)
            point = self.tile_point(actor.get("x", 0), actor.get("y", 0))
            st: StageActorState | None = actor.get("_state")

            if self.dragging and index == self.selected and self.is_tile_blocked(int(round(actor.get("x", 0))), int(round(actor.get("y", 0)))) != COLLISION_PASSABLE:
                painter.fillRect(QRectF(point.x() - scale * 0.5, point.y() - scale * 0.5, scale, scale), QColor(204, 75, 57, 95))

            if index == self.selected and not self._camera_view:
                tint = QColor(COLORS["accent"])
                tint.setAlpha(45)
                painter.setBrush(tint)
                painter.setPen(QPen(QColor(COLORS["accent"]), 2))
                painter.drawRect(QRectF(point.x() - scale * 0.5, point.y() - scale * 0.5, scale, scale))

            if st is not None and not st.hide_shadow and not st.swimming:
                painter.save()
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(25, 20, 18, 60))
                painter.drawEllipse(QRectF(target.center().x() - scale * 0.34, target.bottom() - scale * 0.16, scale * 0.68, scale * 0.24))
                painter.restore()

            if st is not None and st.swimming:
                painter.save()
                clip_r = QRectF(target.left(), target.top(), target.width(), target.height() * 0.72)
                painter.setClipRect(clip_r, Qt.ClipOperation.IntersectClip)
                painter.drawImage(target, frame)
                painter.restore()
                painter.save()
                painter.setPen(QPen(QColor(195, 235, 255, 200), 1.6))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QRectF(target.left() + 2, target.top() + target.height() * 0.64, target.width() - 4, scale * 0.28))
                painter.restore()
            else:
                painter.drawImage(target, frame)

        # Authentic Front + AlwaysFront foreground map layer OVER characters & props!
        if not self.foreground.isNull():
            painter.drawImage(map_rect, self.foreground)

        for pr in props_all:
            if pr.depth_mode == "front":
                self._paint_prop(painter, pr, scale)

        for index in order:
            actor = self.actors[index]
            if index in markers and not self._camera_view:
                self._paint_marker(painter, index, markers[index])
            actor_box = markers[index] if index in markers else self.actor_rect(index)
            self._paint_actor_extras(painter, actor, actor_box, scale)
            if index == self.selected and self.facing_markers and not self._camera_view:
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
                    base = point + QPointF(0, scale * 0.4)
                    tip = base + QPointF(dx * min(20, scale * 0.65), dy * min(20, scale * 0.65))
                    cross = QPointF(-dy * 3.5, dx * 3.5)
                painter.save()
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.setPen(QPen(QColor(COLORS["outline"]), 1))
                painter.setBrush(QColor(COLORS["accent"]))
                painter.drawPolygon(QPolygonF([tip, base + cross, base - cross]))
                painter.restore()

        self._paint_walk_ghosts(painter, scale)
        self._paint_prop_stamp_preview(painter, scale)
        self._paint_lighting_and_fades(painter, viewport)
        dialogue_drawn = self._should_paint_dialogue_overlay()
        self._paint_dialogue_overlay(painter, viewport)

        if self._studio_mode and not self._camera_view and not dialogue_drawn and viewport.width() >= 180 and viewport.height() >= 90:
            if self.actors and 0 <= self.selected < len(self.actors):
                actor = self.actors[self.selected]
                missing = " · no sprite" if frames[self.selected].isNull() else ""
                tx, ty = int(round(actor.get("x", 0))), int(round(actor.get("y", 0)))
                chip_text = f"{self.actor_name(self.selected)} · tile {tx}, {ty}{missing}"
            elif self._stage_frame is not None:
                chip_text = self._stage_frame.cut_name
            else:
                chip_text = ""
            if chip_text:
                painter.save()
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                font = ui_font(10)
                fm = QFontMetrics(font)
                max_w = max(80.0, viewport.width() - 24.0)
                elided = fm.elidedText(chip_text, Qt.TextElideMode.ElideRight, int(max_w - 16))
                cw = min(max_w, fm.horizontalAdvance(elided) + 16.0)
                chip_rect = QRectF(viewport.left() + 8.0, viewport.bottom() - 28.0, cw, 20.0)
                bg = QColor(COLORS["paper"])
                bg.setAlpha(218)
                painter.setBrush(bg)
                painter.setPen(QPen(QColor(COLORS["rule"]), 1.0))
                painter.drawRoundedRect(chip_rect, 4, 4)
                painter.setFont(font)
                painter.setPen(QColor(COLORS["muted"]))
                painter.drawText(chip_rect.adjusted(8, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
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
            painter.drawText(
                notice_rect.adjusted(11, 0, -11, 0),
                Qt.AlignmentFlag.AlignVCenter,
                metrics.elidedText(notice, Qt.TextElideMode.ElideRight, max(1, int(notice_rect.width() - 22))),
            )
            painter.restore()

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(COLORS["canvas_frame"]), 1))
        painter.drawRect(viewport.adjusted(0.5, 0.5, -0.5, -0.5))
        painter.restore()

        if self.header_visible:
            painter.setFont(ui_font(12, bold=True))
            painter.setPen(QColor(COLORS["text"]))
            painter.drawText(
                QRectF(12, 5, max(1, self.width() - 24), 18),
                Qt.AlignmentFlag.AlignVCenter,
                painter.fontMetrics().elidedText(self.preview_note, Qt.TextElideMode.ElideRight, max(1, self.width() - 24)),
            )
            painter.setFont(ui_font(10))
            painter.setPen(QColor(COLORS["muted"]))
            painter.drawText(
                QRectF(12, 23, max(1, self.width() - 24), 17),
                Qt.AlignmentFlag.AlignVCenter,
                painter.fontMetrics().elidedText(self.source_note, Qt.TextElideMode.ElideRight, max(1, self.width() - 24)),
            )

        if not self._studio_mode:
            if self.actors and 0 <= self.selected < len(self.actors):
                actor = self.actors[self.selected]
                missing = " · artwork unavailable" if frames[self.selected].isNull() else ""
                tx, ty = int(round(actor.get("x", 0))), int(round(actor.get("y", 0)))
                caption = f"{self.actor_name(self.selected)} · tile {tx}, {ty}{missing}"
            else:
                caption = self.empty_caption
            painter.setFont(ui_font(11))
            help_text = "Scroll to zoom · Space + drag to pan"
            available = max(1, self.width() - 24)
            help_width = painter.fontMetrics().horizontalAdvance(help_text) + 24
            if available > help_width + 280:
                painter.setPen(QColor(COLORS["muted"]))
                painter.drawText(
                    QRectF(self.width() - help_width - 12, self.height() - 28, help_width, 24),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    help_text,
                )
                available -= help_width
            painter.setPen(QColor(COLORS["text"]))
            painter.drawText(
                QRectF(12, self.height() - 28, available, 24),
                Qt.AlignmentFlag.AlignVCenter,
                painter.fontMetrics().elidedText(caption, Qt.TextElideMode.ElideRight, available),
            )
        painter.end()
