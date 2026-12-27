"""3-tab Scene Picker, Scene Tile Builder, and Import Tiled .tmx Dialog.

- SceneCutDialog: 3-tab location picker (Valley Locations, My Custom Places,
  Cutscene-Only Sets), transition selector (Slow/Fast fade, Fade & Unfade,
  Black reveal, Instant), music selector, and Honest Mood Lighting Selector
  (Natural Valley Time / Full Bright Pre-Lit / Custom Tint with outdoor-rain
  honesty warning).
- SceneTileBuilderDialog: Paint indoor/outdoor Cutscene Sets (14×12..48×36),
  quick presets, optional "Start from Vanilla Map Crop" seed, explicit Outdoor /
  Indoor toggle writing `<property name="Outdoors" value="T"/>` / `Indoors: T`,
  painting on Back/Buildings/Front with legal vanilla tilesheets (outdoors,
  town, indoor, AND TileSheets/furniture stamps) + custom tilesheets, with live
  tmx_preview.py preview.
- ImportTmxDialog: File picker + drag-and-drop with validate_tmx_tilesheets
  Check Card, missing custom PNG dropzone, Outdoor/Indoor toggle, optional
  add-Front-layer helper, and live tmx_preview thumbnail.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import re
import tempfile
from typing import cast
import uuid
import xml.etree.ElementTree as ET

from PIL import Image
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.event_assets import (
    CutsceneMap,
    EventAssetPack,
    ensure_tmx_outdoors_property,
)
from meetcute_core.game_scene_assets import content_root, load_texture
from meetcute_core.locations import VANILLA_LOCATIONS, location_name
from meetcute_core.pixel_layers import blank_painting, save_layers
from meetcute_core.pixel_sheets import open_png
from meetcute_core.spouse_patio import (
    _game_map,
    game_image_name,
    sheet_key,
)
from meetcute_core.story import (
    AmbientMood,
    LightingMode,
    MapRef,
    SceneCut,
    SceneTransition,
    SceneTransitionKind,
)
from meetcute_core.tmx_preview import (
    TmxPreviewError,
    TmxTilesheetValidation,
    render_tmx_preview,
    validate_tmx_tilesheets,
)
from ..game_connection import game_connection
from ..pixel_painter import PixelPainterDialog, choose_tilesheet_size
from ..schedule_time import install_wheel_guard
from ..skin import COLORS
from ..widgets import button, label
from .icons import event_icon, event_icon_pixmap

_OUTDOOR_VANILLA_MAPS = frozenset({
    "Town", "Beach", "Forest", "Mountain", "BusStop", "Railroad", "Backwoods",
    "Farm", "Woods", "Desert", "IslandSouth", "IslandNorth", "IslandWest",
    "IslandEast", "IslandSouthEast", "Summit",
})

_MAP_SIZE_PRESETS = (
    ("Cozy Room (18×14)", 18, 14, False),
    ("Boat Deck (20×16)", 20, 16, True),
    ("Dream Stage (24×18)", 24, 18, True),
    ("Cliff Overlook (26×18)", 26, 18, True),
    ("Wide Meadow (36×24)", 36, 24, True),
)

_BUILDER_LAYERS = (
    ("Back", "Ground (Back)"),
    ("Buildings", "Objects (Buildings)"),
    ("Front", "Above Characters (Front)"),
)

_TRANSITION_CHOICES = (
    ("global_fade", "Slow fade to black"),
    ("fade", "Fast fade to black"),
    ("black_reveal", "Black screen reveal"),
    ("fade_unfade", "Fade & Unfade (wakeup reveal)"),
    ("stay_black", "Stay dark (manual reveal)"),
    ("instant", "Instant cut"),
)

_MUSIC_CHOICES = (
    ("continue", "Keep current music (continue)"),
    ("none", "Silence / map ambient (none)"),
    ("sweet", "Warm & tender (sweet)"),
    ("sadpiano", "Quiet & emotional (sadpiano)"),
    ("distantBanjo", "Cozy acoustic (distantBanjo)"),
    ("jaunty", "Playful & upbeat (jaunty)"),
    ("shimmeringBastion", "Mysterious (shimmeringBastion)"),
    ("nightTime", "Evening crickets (nightTime)"),
    ("CloudCountry", "Dreamy (CloudCountry)"),
    ("AbigailFlute", "Soft flute (AbigailFlute)"),
    ("starlight", "Starlight (starlight)"),
)

_VANILLA_SEED_MAPS = (
    "Mountain", "Beach", "Town", "Forest", "Woods", "BusStop", "Saloon", "Farm", "Backwoods",
)

_LEGAL_VANILLA_SHEETS = (
    ("spring_outdoorsTileSheet", "Outdoors (Seasonal)", "spring_outdoorsTileSheet", "Maps/spring_outdoorsTileSheet", 25, 79),
    ("spring_town", "Pelican Town (Seasonal)", "spring_town", "Maps/spring_town", 32, 68),
    ("townInterior", "Indoor Walls & Floors", "townInterior", "Maps/townInterior", 32, 68),
    ("furniture_stamps", "Furniture Stamps", "TileSheets/furniture", "TileSheets/furniture", 32, 92),
)


def _slugify(text: str, fallback: str = "cutscene_set") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", (text or "").strip()).strip("_").lower()
    if not cleaned:
        return fallback
    if not cleaned[0].isalpha():
        cleaned = f"set_{cleaned}"
    return cleaned[:48]


def _pil_to_pixmap(image: Image.Image | None) -> QPixmap:
    if image is None:
        return QPixmap()
    rgba = image.convert("RGBA")
    raw = rgba.tobytes("raw", "RGBA")
    qimg = QImage(raw, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888).copy()
    return QPixmap.fromImage(qimg)


def _connected_game_dir(explicit: Path | str | None = None) -> Path | None:
    if explicit:
        p = Path(explicit)
        return p if p.exists() else None
    try:
        conn = game_connection()
        if conn.state() == "connected" and conn.folder():
            return Path(conn.folder())
    except (RuntimeError, AttributeError, OSError):
        return None
    return None


def _placeholder_tilesheet(columns: int = 8, rows: int = 4) -> Image.Image:
    """Cozy offline fallback palette texture when Stardew game folder isn't connected."""
    palette = (
        (117, 167, 89, 255),
        (104, 152, 79, 255),
        (214, 182, 128, 255),
        (178, 134, 86, 255),
        (134, 96, 62, 255),
        (82, 136, 178, 255),
        (232, 198, 146, 255),
        (162, 150, 138, 255),
    )
    img = Image.new("RGBA", (columns * 16, rows * 16), (0, 0, 0, 0))
    px = img.load()
    for r in range(rows):
        for c in range(columns):
            idx = r * columns + c
            base = palette[idx % len(palette)]
            shade = (
                max(0, base[0] - (r * 12)),
                max(0, base[1] - (r * 10)),
                max(0, base[2] - (r * 8)),
                255,
            )
            for ty in range(16):
                for tx in range(16):
                    border = tx in (0, 15) or ty in (0, 15)
                    px[c * 16 + tx, r * 16 + ty] = (
                        (max(0, shade[0] - 24), max(0, shade[1] - 24), max(0, shade[2] - 24), 255)
                        if border else shade
                    )
    return img


class _TilePaletteWidget(QWidget):
    """Tilesheet selector supporting drag-select multi-tile stamps (like PatioPalette)."""

    selectionChanged = Signal()
    SCALE = 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pixmap = QPixmap()
        self.columns = 0
        self.rows = 0
        self.selection = (0, 0, 1, 1)
        self._anchor: tuple[int, int] | None = None
        self.setAccessibleName("Tilesheet palette; click or drag to pick tiles")
        self.setMinimumSize(16 * self.SCALE * 4, 128)

    def load_image(self, image: Image.Image | None, columns: int, rows: int) -> None:
        self.columns = max(1, columns)
        self.rows = max(1, rows)
        self._pixmap = _pil_to_pixmap(image) if image is not None else QPixmap()
        self.selection = (0, 0, 1, 1)
        self.setFixedSize(self.columns * 16 * self.SCALE, self.rows * 16 * self.SCALE)
        self.update()

    def selected_tiles(self) -> list[list[int]]:
        x, y, w, h = self.selection
        return [[(y + r) * self.columns + x + c for c in range(w)] for r in range(h)]

    def select_rect(self, x: int, y: int, w: int = 1, h: int = 1) -> None:
        if self.columns <= 0 or self.rows <= 0:
            return
        x = max(0, min(x, self.columns - 1))
        y = max(0, min(y, self.rows - 1))
        w = max(1, min(w, self.columns - x, 8))
        h = max(1, min(h, self.rows - y, 8))
        self.selection = (x, y, w, h)
        self.update()
        self.selectionChanged.emit()

    def _cell(self, event) -> tuple[int, int]:
        cell = 16 * self.SCALE
        return int(event.position().x()) // cell, int(event.position().y()) // cell

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.columns > 0:
            self._anchor = self._cell(event)
            self.select_rect(*self._anchor)

    def mouseMoveEvent(self, event) -> None:
        if self._anchor is not None and event.buttons() & Qt.MouseButton.LeftButton:
            ax, ay = self._anchor
            bx, by = self._cell(event)
            self.select_rect(min(ax, bx), min(ay, by), abs(bx - ax) + 1, abs(by - ay) + 1)

    def mouseReleaseEvent(self, event) -> None:
        self._anchor = None

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor(COLORS["highlight"]))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        if not self._pixmap.isNull():
            painter.drawPixmap(self.rect(), self._pixmap)
        cell = 16 * self.SCALE
        x, y, w, h = self.selection
        painter.setPen(QPen(QColor(COLORS["accent"]), 2))
        painter.drawRect(x * cell + 1, y * cell + 1, w * cell - 2, h * cell - 2)
        painter.end()


class _SceneTileCanvas(QWidget):
    """Interactive Back / Buildings / Front tile canvas for SceneTileBuilderDialog."""

    tilePressed = Signal(int, int)
    tileDragged = Signal(int, int)
    strokeEnded = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.map_w = 24
        self.map_h = 18
        self.scale = 2
        self._back_pix = QPixmap()
        self._front_pix = QPixmap()
        self._hover: tuple[int, int] | None = None
        self.show_grid = True
        self.setMouseTracking(True)
        self.setAccessibleName("Cutscene Set tile canvas")
        self._resize_canvas()

    def _resize_canvas(self) -> None:
        self.setFixedSize(self.map_w * 16 * self.scale, self.map_h * 16 * self.scale)

    def set_dimensions(self, w: int, h: int) -> None:
        self.map_w = w
        self.map_h = h
        self._resize_canvas()
        self.update()

    def set_rendered(self, back_img: Image.Image, front_img: Image.Image) -> None:
        self._back_pix = _pil_to_pixmap(back_img)
        self._front_pix = _pil_to_pixmap(front_img)
        self.update()

    def _cell_at(self, pos) -> tuple[int, int] | None:
        cell = 16 * self.scale
        tx, ty = int(pos.x()) // cell, int(pos.y()) // cell
        return (tx, ty) if 0 <= tx < self.map_w and 0 <= ty < self.map_h else None

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor(COLORS["canvas_bg"]))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        if not self._back_pix.isNull():
            painter.drawPixmap(self.rect(), self._back_pix)
        if not self._front_pix.isNull():
            painter.drawPixmap(self.rect(), self._front_pix)
        cell = 16 * self.scale
        if self.show_grid:
            grid_pen = QColor(COLORS["outline"])
            grid_pen.setAlpha(45)
            painter.setPen(QPen(grid_pen, 1))
            for x in range(self.map_w + 1):
                painter.drawLine(x * cell, 0, x * cell, self.map_h * cell)
            for y in range(self.map_h + 1):
                painter.drawLine(0, y * cell, self.map_w * cell, y * cell)
        if self._hover is not None:
            hx, hy = self._hover
            painter.setPen(QPen(QColor(COLORS["accent"]), 2))
            painter.drawRect(hx * cell + 1, hy * cell + 1, cell - 2, cell - 2)
        painter.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            cell = self._cell_at(event.position())
            if cell is not None:
                self.tilePressed.emit(*cell)

    def mouseMoveEvent(self, event) -> None:
        self._hover = self._cell_at(event.position())
        if self._hover is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.tileDragged.emit(*self._hover)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.strokeEnded.emit()

    def leaveEvent(self, event) -> None:
        self._hover = None
        self.update()


class SceneTileBuilderDialog(QDialog):
    """Paint any indoor/outdoor Cutscene Set (14×12..48×36) with legal vanilla + custom tilesheets."""

    def __init__(
        self,
        *,
        project_root: Path | str | None = None,
        game_dir: Path | str | None = None,
        initial_name: str = "New Cutscene Set",
        art_brief: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self.project_root = Path(project_root) if project_root else None
        self.game_dir = _connected_game_dir(game_dir)
        self._art_brief = (art_brief or "").strip()
        self._width = 24
        self._height = 18
        self._is_outdoors = True
        self._active_layer = "Back"
        self._tool = "paint"
        self._seed_vanilla_map: str | None = None
        self._seed_crop_rect: tuple[int, int, int, int] | None = None

        self._sheets: dict[str, dict] = {}
        self._sheet_textures: dict[str, Image.Image] = {}
        self._custom_sheet_bytes: dict[str, bytes] = {}
        self._layers: dict[str, list[tuple[str, int] | None]] = {}
        self._undo: list[tuple[int, int, dict]] = []
        self._redo: list[tuple[int, int, dict]] = []
        self._in_stroke = False

        self.setWindowTitle("Scene Tile Builder — MEETC#TE")
        self.setMinimumSize(940, 680)
        self.resize(1120, 780)
        self._init_sheets()
        self._reset_layers(24, 18)
        self._build_ui(initial_name)
        self._refresh_canvas_and_preview()

    def _init_sheets(self) -> None:
        content = None
        if self.game_dir is not None:
            try:
                content = content_root(self.game_dir)
            except (OSError, ValueError, RuntimeError):
                content = None
        for key, title, tmx_source, asset_name, d_cols, d_rows in _LEGAL_VANILLA_SHEETS:
            tex: Image.Image | None = None
            cols, rows = d_cols, d_rows
            if content is not None:
                try:
                    loaded, _, _ = load_texture(content, asset_name)
                    if loaded.width >= 16 and loaded.height >= 16:
                        tex = loaded.convert("RGBA")
                        cols = tex.width // 16
                        rows = tex.height // 16
                except (OSError, ValueError, KeyError, RuntimeError):
                    tex = None
            if tex is None:
                tex = _placeholder_tilesheet(8, 4)
                cols, rows = 8, 4
            self._sheets[key] = {
                "source": "game",
                "image": tmx_source,
                "columns": cols,
                "rows": rows,
                "label": title,
            }
            self._sheet_textures[key] = tex

    def _reset_layers(self, w: int, h: int) -> None:
        self._width = max(14, min(48, int(w)))
        self._height = max(12, min(36, int(h)))
        self._layers = {name: [None] * (self._width * self._height) for name, _ in _BUILDER_LAYERS}

    def _build_ui(self, initial_name: str) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        self.art_brief_banner = QFrame()
        self.art_brief_banner.setObjectName("artBriefBanner")
        self.art_brief_banner.setStyleSheet(
            f"QFrame#artBriefBanner {{ background: {COLORS['gold_soft']}; "
            f"border: 1px solid {COLORS['gold']}; border-radius: 6px; }}"
            "QFrame#artBriefBanner QLabel { background: transparent; }"
        )
        brief_lay = QHBoxLayout(self.art_brief_banner)
        brief_lay.setContentsMargins(10, 6, 10, 6)
        brief_lay.setSpacing(6)
        brief_icon = QLabel()
        brief_icon.setFixedSize(14, 14)
        brief_icon.setPixmap(event_icon_pixmap("sparkle", 14, tone="warning"))
        brief_lay.addWidget(brief_icon)
        self.art_brief_label = label("", "fieldLabel", True)
        self.art_brief_label.setStyleSheet(f"color: {COLORS['text']}; font-size: 12px;")
        self.art_brief_label.setAccessibleName("AI Art Brief")
        brief_lay.addWidget(self.art_brief_label, 1)
        root.addWidget(self.art_brief_banner)
        self.set_art_brief(self._art_brief)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        top_row.addWidget(label("Set Name:", "fieldLabel"))
        self.name_edit = QLineEdit(initial_name)
        self.name_edit.setAccessibleName("Cutscene Set name")
        self.name_edit.setPlaceholderText("e.g. Starlit Cliff Overlook")
        top_row.addWidget(self.name_edit, 1)

        top_row.addWidget(label("Preset:", "muted"))
        self.preset_combo = QComboBox()
        self.preset_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.preset_combo.setMinimumContentsLength(14)
        self.preset_combo.setAccessibleName("Cutscene Set size preset")
        for caption, pw, ph, outdoors in _MAP_SIZE_PRESETS:
            self.preset_combo.addItem(caption, (pw, ph, outdoors))
        self.preset_combo.setCurrentIndex(2)
        install_wheel_guard(self.preset_combo)
        self.preset_combo.currentIndexChanged.connect(self._apply_size_preset)
        top_row.addWidget(self.preset_combo)

        self.width_spin = QSpinBox()
        self.width_spin.setRange(14, 48)
        self.width_spin.setValue(self._width)
        self.width_spin.setPrefix("W ")
        self.width_spin.setAccessibleName("Map width in tiles")
        install_wheel_guard(self.width_spin)
        self.width_spin.valueChanged.connect(self._on_dimensions_changed)
        top_row.addWidget(self.width_spin)

        self.height_spin = QSpinBox()
        self.height_spin.setRange(12, 36)
        self.height_spin.setValue(self._height)
        self.height_spin.setPrefix("H ")
        self.height_spin.setAccessibleName("Map height in tiles")
        install_wheel_guard(self.height_spin)
        self.height_spin.valueChanged.connect(self._on_dimensions_changed)
        top_row.addWidget(self.height_spin)
        root.addLayout(top_row)

        env_row = QHBoxLayout()
        env_row.setSpacing(8)
        env_row.addWidget(label("Environment:", "fieldLabel"))
        self.env_group = QButtonGroup(self)
        self.outdoor_btn = QToolButton()
        self.outdoor_btn.setText("Outdoor (seasonal tiles && water)")
        self.outdoor_btn.setCheckable(True)
        self.outdoor_btn.setChecked(True)
        self.outdoor_btn.setObjectName("painterToggle")
        self.outdoor_btn.setAccessibleName("Outdoor map with seasonal tiles and animated water")
        self.outdoor_btn.clicked.connect(lambda: self.set_outdoors(True))

        self.indoor_btn = QToolButton()
        self.indoor_btn.setText("Indoor")
        self.indoor_btn.setCheckable(True)
        self.indoor_btn.setObjectName("painterToggle")
        self.indoor_btn.setAccessibleName("Indoor map")
        self.indoor_btn.clicked.connect(lambda: self.set_outdoors(False))

        self.env_group.addButton(self.outdoor_btn)
        self.env_group.addButton(self.indoor_btn)
        env_row.addWidget(self.outdoor_btn)
        env_row.addWidget(self.indoor_btn)
        env_row.addStretch()
        root.addLayout(env_row)

        seed_row = QHBoxLayout()
        seed_row.setSpacing(8)
        seed_row.addWidget(label("Seed from Valley Map:", "muted"))
        self.seed_map_combo = QComboBox()
        self.seed_map_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.seed_map_combo.setMinimumContentsLength(14)
        self.seed_map_combo.setAccessibleName("Vanilla map to copy a starting crop from")
        for m in _VANILLA_SEED_MAPS:
            display = location_name(m)
            caption = display if display.casefold() == m.casefold() else f"{display} ({m})"
            self.seed_map_combo.addItem(caption, m)
        install_wheel_guard(self.seed_map_combo)
        seed_row.addWidget(self.seed_map_combo)

        self.seed_x_spin = QSpinBox()
        self.seed_x_spin.setRange(0, 120)
        self.seed_x_spin.setPrefix("X:")
        self.seed_x_spin.setAccessibleName("Vanilla crop start X tile")
        install_wheel_guard(self.seed_x_spin)
        seed_row.addWidget(self.seed_x_spin)

        self.seed_y_spin = QSpinBox()
        self.seed_y_spin.setRange(0, 120)
        self.seed_y_spin.setPrefix("Y:")
        self.seed_y_spin.setAccessibleName("Vanilla crop start Y tile")
        install_wheel_guard(self.seed_y_spin)
        seed_row.addWidget(self.seed_y_spin)

        self.seed_crop_btn = button("Start from Vanilla Map Crop", self._seed_from_vanilla_crop)
        self.seed_crop_btn.setAccessibleName("Start from Vanilla Map Crop")
        seed_row.addWidget(self.seed_crop_btn)
        seed_row.addStretch()
        root.addLayout(seed_row)

        tool_row = QHBoxLayout()
        tool_row.setSpacing(6)
        tool_row.addWidget(label("Layer:", "fieldLabel"))
        self.layer_group = QButtonGroup(self)
        self.layer_buttons: dict[str, QToolButton] = {}
        for layer_key, caption in _BUILDER_LAYERS:
            btn = QToolButton()
            btn.setText(caption)
            btn.setCheckable(True)
            btn.setChecked(layer_key == "Back")
            btn.setObjectName("painterToggle")
            btn.setAccessibleName(f"Paint on {caption} layer")
            btn.clicked.connect(lambda _=False, k=layer_key: self._set_layer(k))
            self.layer_group.addButton(btn)
            self.layer_buttons[layer_key] = btn
            tool_row.addWidget(btn)

        tool_row.addSpacing(8)
        tool_row.addWidget(label("Tool:", "fieldLabel"))
        self.tool_group = QButtonGroup(self)
        self.paint_tool_btn = QToolButton()
        self.paint_tool_btn.setText("Paint")
        self.paint_tool_btn.setCheckable(True)
        self.paint_tool_btn.setChecked(True)
        self.paint_tool_btn.setObjectName("painterToggle")
        self.paint_tool_btn.clicked.connect(lambda: self._set_tool("paint"))
        self.erase_tool_btn = QToolButton()
        self.erase_tool_btn.setText("Erase")
        self.erase_tool_btn.setCheckable(True)
        self.erase_tool_btn.setObjectName("painterToggle")
        self.erase_tool_btn.clicked.connect(lambda: self._set_tool("erase"))
        self.tool_group.addButton(self.paint_tool_btn)
        self.tool_group.addButton(self.erase_tool_btn)
        tool_row.addWidget(self.paint_tool_btn)
        tool_row.addWidget(self.erase_tool_btn)

        self.fill_layer_btn = button("Fill Layer", self._fill_active_layer)
        self.undo_btn = button("Undo", self._undo_edit)
        self.redo_btn = button("Redo", self._redo_edit)
        tool_row.addWidget(self.fill_layer_btn)
        tool_row.addWidget(self.undo_btn)
        tool_row.addWidget(self.redo_btn)
        tool_row.addStretch()
        root.addLayout(tool_row)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.canvas = _SceneTileCanvas()
        self.canvas.set_dimensions(self._width, self._height)
        self.canvas.tilePressed.connect(self._on_canvas_press)
        self.canvas.tileDragged.connect(self._on_canvas_drag)
        self.canvas.strokeEnded.connect(self._on_canvas_release)
        canvas_scroll = QScrollArea()
        canvas_scroll.setObjectName("painterCanvasArea")
        canvas_scroll.setWidget(self.canvas)
        canvas_scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        splitter.addWidget(canvas_scroll)

        side = QWidget()
        side_lay = QVBoxLayout(side)
        side_lay.setContentsMargins(6, 0, 0, 0)
        side_lay.setSpacing(8)

        side_lay.addWidget(label("Tilesheet Palette", "fieldLabel"))
        self.sheet_combo = QComboBox()
        self.sheet_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.sheet_combo.setMinimumContentsLength(14)
        self.sheet_combo.setAccessibleName("Tilesheet palette source")
        install_wheel_guard(self.sheet_combo)
        self.sheet_combo.currentIndexChanged.connect(self._on_sheet_changed)
        side_lay.addWidget(self.sheet_combo)

        self.palette = _TilePaletteWidget()
        self.palette.selectionChanged.connect(lambda: self._set_tool("paint"))
        pal_scroll = QScrollArea()
        pal_scroll.setWidget(self.palette)
        pal_scroll.setMinimumHeight(150)
        side_lay.addWidget(pal_scroll, 1)

        custom_row = QHBoxLayout()
        custom_row.setSpacing(6)
        self.open_custom_btn = button("Import PNG Sheet…", self._import_custom_tilesheet)
        self.paint_custom_btn = button("Paint Tilesheet…", self._paint_custom_tilesheet)
        custom_row.addWidget(self.open_custom_btn)
        custom_row.addWidget(self.paint_custom_btn)
        side_lay.addLayout(custom_row)

        self.prev_card = QFrame()
        self.prev_card.setObjectName("panel")
        self.prev_card.setMinimumHeight(204)
        self.prev_card.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        pv_lay = QVBoxLayout(self.prev_card)
        pv_lay.setContentsMargins(12, 10, 12, 12)
        pv_lay.setSpacing(6)
        pv_head = QHBoxLayout()
        pv_head.addWidget(label("Live Map Preview", "eyebrow"))
        pv_head.addStretch()
        self.preview_badge = label("Outdoor · 24×18", "badge")
        pv_head.addWidget(self.preview_badge)
        pv_lay.addLayout(pv_head)

        self.live_preview_label = QLabel()
        self.live_preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.live_preview_label.setFixedHeight(108)
        self.live_preview_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.live_preview_label.setAccessibleName("Live rendered Cutscene Set preview")
        pv_lay.addWidget(self.live_preview_label)

        self.preview_status = label("", "hint", True)
        self.preview_status.setMinimumHeight(34)
        self.preview_status.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        pv_lay.addWidget(self.preview_status)
        side_lay.addWidget(self.prev_card)

        splitter.addWidget(side)
        splitter.setSizes([660, 400])
        root.addWidget(splitter, 1)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 2, 0, 0)
        footer.setSpacing(8)
        footer.addStretch()
        self.cancel_btn = button("Cancel", self.reject)
        footer.addWidget(self.cancel_btn)
        self.save_btn = button("Save Cutscene Set", self.accept, "primary")
        self.save_btn.setAccessibleName("Save Cutscene Set")
        footer.addWidget(self.save_btn)
        root.addLayout(footer)

        self._rebuild_sheet_combo()

    def set_art_brief(self, text: str) -> None:
        cleaned = (text or "").strip()
        self._art_brief = cleaned
        self.art_brief_label.setText(f"AI Art Brief: {cleaned}" if cleaned else "")
        self.art_brief_banner.setVisible(bool(cleaned))

    def art_brief(self) -> str:
        return self._art_brief

    def is_outdoors(self) -> bool:
        return self._is_outdoors

    def set_outdoors(self, outdoors: bool) -> None:
        self._is_outdoors = bool(outdoors)
        self.outdoor_btn.setChecked(self._is_outdoors)
        self.indoor_btn.setChecked(not self._is_outdoors)
        self._refresh_live_tmx_preview()

    def paint_tile(self, layer: str, x: int, y: int, sheet_key_name: str, tile_index: int) -> None:
        if layer not in self._layers or not (0 <= x < self._width and 0 <= y < self._height):
            return
        if sheet_key_name not in self._sheets:
            return
        self._layers[layer][y * self._width + x] = (sheet_key_name, int(tile_index))
        self._refresh_canvas_and_preview()

    def fill_layer(self, layer: str, sheet_key_name: str, tile_index: int) -> None:
        if layer not in self._layers or sheet_key_name not in self._sheets:
            return
        self._push_undo()
        self._layers[layer] = [(sheet_key_name, int(tile_index))] * (self._width * self._height)
        self._refresh_canvas_and_preview()

    def add_custom_tilesheet(self, name: str, png_bytes: bytes) -> str:
        img = open_png(png_bytes)
        if img.width % 16 != 0 or img.height % 16 != 0:
            raise ValueError("Custom tilesheets must use multiples of 16×16 pixels.")
        key = _slugify(name, f"custom_{len(self._custom_sheet_bytes) + 1}")
        filename = f"{key}.png"
        self._sheets[key] = {
            "source": "custom",
            "image": filename,
            "columns": img.width // 16,
            "rows": img.height // 16,
            "label": f"{name} (Custom)",
        }
        self._sheet_textures[key] = img
        self._custom_sheet_bytes[filename] = png_bytes
        self._rebuild_sheet_combo(select_key=key)
        return key

    def custom_tilesheet_files(self) -> dict[str, bytes]:
        used = self._used_sheet_keys()
        out: dict[str, bytes] = {}
        for key in used:
            info = self._sheets.get(key)
            if info and info["source"] == "custom":
                fname = info["image"]
                if fname in self._custom_sheet_bytes:
                    out[fname] = self._custom_sheet_bytes[fname]
        return out

    def build_tmx_bytes(self) -> bytes:
        """Serialize the painted map to a valid Stardew .tmx with Outdoors/Indoors property (MF-6)."""
        used = self._used_sheet_keys()
        if not used:
            used = [next(iter(self._sheets.keys()))]
        root = ET.Element(
            "map",
            {
                "version": "1.10",
                "orientation": "orthogonal",
                "renderorder": "right-down",
                "width": str(self._width),
                "height": str(self._height),
                "tilewidth": "16",
                "tileheight": "16",
                "infinite": "0",
                "nextlayerid": "4",
                "nextobjectid": "1",
            },
        )
        first_gid = 1
        gids: dict[str, int] = {}
        for key in used:
            sheet = self._sheets[key]
            cols, rows = sheet["columns"], sheet["rows"]
            count = cols * rows
            ts = ET.SubElement(
                root,
                "tileset",
                {
                    "firstgid": str(first_gid),
                    "name": key,
                    "tilewidth": "16",
                    "tileheight": "16",
                    "tilecount": str(count),
                    "columns": str(cols),
                },
            )
            ET.SubElement(
                ts,
                "image",
                {
                    "source": sheet["image"],
                    "width": str(cols * 16),
                    "height": str(rows * 16),
                },
            )
            gids[key] = first_gid
            first_gid += count

        for idx, (layer_name, _) in enumerate(_BUILDER_LAYERS, 1):
            layer_el = ET.SubElement(
                root,
                "layer",
                {"id": str(idx), "name": layer_name, "width": str(self._width), "height": str(self._height)},
            )
            data_el = ET.SubElement(layer_el, "data", {"encoding": "csv"})
            cells = self._layers[layer_name]
            values = [gids[cell[0]] + cell[1] if cell and cell[0] in gids else 0 for cell in cells]
            rows_csv = [
                ",".join(str(v) for v in values[r * self._width : (r + 1) * self._width])
                for r in range(self._height)
            ]
            data_el.text = "\n" + ",\n".join(rows_csv) + "\n"

        ET.indent(root)
        raw = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        return ensure_tmx_outdoors_property(raw, is_outdoors=self._is_outdoors)

    def build_cutscene_map(self, tmx_ref: str | None = None) -> CutsceneMap:
        name = self.name_edit.text().strip() or "New Cutscene Set"
        slug = _slugify(name)
        ref = tmx_ref or f"event_assets/maps/{slug}/map.tmx"
        custom_refs = tuple(f"event_assets/maps/{slug}/{fname}" for fname in sorted(self.custom_tilesheet_files()))
        return CutsceneMap(
            id=str(uuid.uuid4()),
            slug=slug,
            name=name,
            source_kind="tile_builder",
            is_outdoors=self._is_outdoors,
            width=self._width,
            height=self._height,
            tmx_ref=ref,
            seed_vanilla_map=self._seed_vanilla_map,
            seed_crop_rect=self._seed_crop_rect,
            custom_tilesheets=custom_refs,
            placeholder=False,
        )

    def _used_sheet_keys(self) -> list[str]:
        keys = {cell[0] for cells in self._layers.values() for cell in cells if cell is not None}
        return [k for k in self._sheets if k in keys]

    def _rebuild_sheet_combo(self, *, select_key: str | None = None) -> None:
        blocked = self.sheet_combo.blockSignals(True)
        try:
            self.sheet_combo.clear()
            for key, info in self._sheets.items():
                self.sheet_combo.addItem(info["label"], key)
            idx = self.sheet_combo.findData(select_key) if select_key else 0
            self.sheet_combo.setCurrentIndex(max(0, idx))
        finally:
            self.sheet_combo.blockSignals(blocked)
        self._on_sheet_changed()

    def _on_sheet_changed(self) -> None:
        key = self.sheet_combo.currentData()
        if not key or key not in self._sheets:
            return
        info = self._sheets[key]
        tex = self._sheet_textures.get(key)
        self.palette.load_image(tex, info["columns"], info["rows"])

    def _set_layer(self, layer_key: str) -> None:
        self._active_layer = layer_key
        for k, btn in self.layer_buttons.items():
            btn.setChecked(k == layer_key)

    def _set_tool(self, tool: str) -> None:
        self._tool = tool
        self.paint_tool_btn.setChecked(tool == "paint")
        self.erase_tool_btn.setChecked(tool == "erase")

    def _push_undo(self) -> None:
        self._undo.append((self._width, self._height, deepcopy(self._layers)))
        del self._undo[:-40]
        self._redo.clear()

    def _undo_edit(self) -> None:
        if not self._undo:
            return
        self._redo.append((self._width, self._height, deepcopy(self._layers)))
        self._width, self._height, self._layers = self._undo.pop()
        self.canvas.set_dimensions(self._width, self._height)
        self._refresh_canvas_and_preview()

    def _redo_edit(self) -> None:
        if not self._redo:
            return
        self._undo.append((self._width, self._height, deepcopy(self._layers)))
        self._width, self._height, self._layers = self._redo.pop()
        self.canvas.set_dimensions(self._width, self._height)
        self._refresh_canvas_and_preview()

    def _apply_size_preset(self, _idx: int) -> None:
        data = self.preset_combo.currentData()
        if not data:
            return
        pw, ph, outdoors = data
        self.width_spin.blockSignals(True)
        self.height_spin.blockSignals(True)
        self.width_spin.setValue(pw)
        self.height_spin.setValue(ph)
        self.width_spin.blockSignals(False)
        self.height_spin.blockSignals(False)
        self.set_outdoors(outdoors)
        self._resize_preserving(pw, ph)

    def _on_dimensions_changed(self) -> None:
        self._resize_preserving(self.width_spin.value(), self.height_spin.value())

    def _resize_preserving(self, new_w: int, new_h: int) -> None:
        if (new_w, new_h) == (self._width, self._height):
            return
        self._push_undo()
        old_w, old_h, old_layers = self._width, self._height, self._layers
        self._width, self._height = new_w, new_h
        resized = {name: [None] * (new_w * new_h) for name, _ in _BUILDER_LAYERS}
        for name, _ in _BUILDER_LAYERS:
            for r in range(min(old_h, new_h)):
                for c in range(min(old_w, new_w)):
                    resized[name][r * new_w + c] = old_layers[name][r * old_w + c]
        self._layers = resized
        self.canvas.set_dimensions(new_w, new_h)
        self._refresh_canvas_and_preview()

    def _apply_brush_at(self, tx: int, ty: int) -> None:
        cells = self._layers[self._active_layer]
        if self._tool == "erase":
            if cells[ty * self._width + tx] is not None:
                cells[ty * self._width + tx] = None
                self._refresh_canvas_and_preview()
            return
        skey = self.sheet_combo.currentData()
        if not skey:
            return
        tiles = self.palette.selected_tiles()
        changed = False
        for r, row in enumerate(tiles):
            for c, tidx in enumerate(row):
                cx, cy = tx + c, ty + r
                if 0 <= cx < self._width and 0 <= cy < self._height:
                    val = (skey, tidx)
                    if cells[cy * self._width + cx] != val:
                        cells[cy * self._width + cx] = val
                        changed = True
        if changed:
            self._refresh_canvas_and_preview()

    def _on_canvas_press(self, tx: int, ty: int) -> None:
        self._push_undo()
        self._in_stroke = True
        self._apply_brush_at(tx, ty)

    def _on_canvas_drag(self, tx: int, ty: int) -> None:
        if self._in_stroke:
            self._apply_brush_at(tx, ty)

    def _on_canvas_release(self) -> None:
        self._in_stroke = False

    def _fill_active_layer(self) -> None:
        skey = self.sheet_combo.currentData()
        if not skey:
            return
        tiles = self.palette.selected_tiles()
        tidx = tiles[0][0] if tiles and tiles[0] else 0
        self.fill_layer(self._active_layer, skey, tidx)

    def _seed_from_vanilla_crop(self) -> None:
        map_name = self.seed_map_combo.currentData() or "Mountain"
        x0, y0 = self.seed_x_spin.value(), self.seed_y_spin.value()
        self._seed_vanilla_map = str(map_name)
        self._seed_crop_rect = (x0, y0, self._width, self._height)
        self.set_outdoors(map_name in _OUTDOOR_VANILLA_MAPS)
        if self.game_dir is None:
            self.preview_status.setText(
                f"Recorded crop seed {map_name} ({x0},{y0}, {self._width}×{self._height}). Connect Stardew Valley to copy tiles live."
            )
            return
        try:
            content = content_root(self.game_dir)
            parsed = _game_map(content, map_name)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            self.preview_status.setText(f"Could not load {map_name}: {exc}")
            return
        self._push_undo()
        new_layers = {name: [None] * (self._width * self._height) for name, _ in _BUILDER_LAYERS}
        for layer in parsed["layers"]:
            lname = layer["name"]
            if lname not in new_layers:
                continue
            for tx, ty, (sid, tidx, _blend, _props) in layer["tiles"]:
                if not (x0 <= tx < x0 + self._width and y0 <= ty < y0 + self._height):
                    continue
                sh = parsed["sheets"][sid]
                img_name = game_image_name(sh["image"])
                if not img_name:
                    continue
                skey = sheet_key(img_name)
                if skey not in self._sheets:
                    try:
                        tex, _, _ = load_texture(content, "Maps/" + img_name)
                        tex = tex.convert("RGBA")
                    except (OSError, ValueError, KeyError, RuntimeError):
                        tex = _placeholder_tilesheet(sh["size"][0], sh["size"][1])
                    self._sheets[skey] = {
                        "source": "game",
                        "image": img_name,
                        "columns": sh["size"][0],
                        "rows": sh["size"][1],
                        "label": img_name,
                    }
                    self._sheet_textures[skey] = tex
                new_layers[lname][(ty - y0) * self._width + (tx - x0)] = (skey, tidx)
        self._layers = new_layers
        self._rebuild_sheet_combo()
        self._refresh_canvas_and_preview()

    def _import_custom_tilesheet(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Choose Custom Tilesheet PNG", "", "PNG images (*.png)")
        if not filename:
            return
        try:
            self.add_custom_tilesheet(Path(filename).stem, Path(filename).read_bytes())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not load tilesheet", str(exc))

    def _paint_custom_tilesheet(self) -> None:
        size = choose_tilesheet_size(self)
        if not size:
            return
        cols, rows = size
        doc = blank_painting("tilesheet", cols * 16, rows * 16)
        dlg = PixelPainterDialog(
            doc,
            kind="tilesheet",
            title="Paint Cutscene Set Tilesheet",
            context=f"{cols}×{rows} tiles (16×16)",
            save_text="Use painted tilesheet",
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_png is not None:
            key = self.add_custom_tilesheet("painted_sheet", dlg.result_png)
            if self.project_root is not None:
                save_layers(self.project_root, doc, dlg.result_png)
            self._rebuild_sheet_combo(select_key=key)

    def _render_local_canvas(self) -> tuple[Image.Image, Image.Image]:
        back = Image.new("RGBA", (self._width * 16, self._height * 16), (0, 0, 0, 0))
        front = Image.new("RGBA", (self._width * 16, self._height * 16), (0, 0, 0, 0))
        for lname, _ in _BUILDER_LAYERS:
            target = front if lname == "Front" else back
            for pos, cell in enumerate(self._layers[lname]):
                if not cell:
                    continue
                skey, tidx = cell
                info = self._sheets.get(skey)
                tex = self._sheet_textures.get(skey)
                if not info or tex is None:
                    continue
                cols = max(1, info["columns"])
                sx, sy = (tidx % cols) * 16, (tidx // cols) * 16
                if sx + 16 <= tex.width and sy + 16 <= tex.height:
                    target.alpha_composite(tex.crop((sx, sy, sx + 16, sy + 16)), ((pos % self._width) * 16, (pos // self._width) * 16))
        return back, front

    def _refresh_canvas_and_preview(self) -> None:
        back, front = self._render_local_canvas()
        self.canvas.set_rendered(back, front)
        self._refresh_live_tmx_preview()

    def _refresh_live_tmx_preview(self) -> None:
        mode_lbl = "Outdoor" if self._is_outdoors else "Indoor"
        self.preview_badge.setText(f"{mode_lbl} · {self._width}×{self._height}")
        try:
            tmx_bytes = self.build_tmx_bytes()
            with tempfile.TemporaryDirectory(prefix="meetcute-tmx-") as tmp:
                tmp_dir = Path(tmp)
                tmx_file = tmp_dir / "preview.tmx"
                tmx_file.write_bytes(tmx_bytes)
                for fname, payload in self.custom_tilesheet_files().items():
                    (tmp_dir / fname).write_bytes(payload)
                preview = render_tmx_preview(tmx_file, game_dir=self.game_dir, max_size=260)
                composed = preview.image.copy()
                composed.alpha_composite(preview.foreground)
                pix = _pil_to_pixmap(composed)
                if not pix.isNull():
                    self.live_preview_label.setPixmap(
                        pix.scaled(240, 104, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
                    )
                if preview.missing_tilesheets:
                    self.preview_status.setText(
                        f"Preview ready (game sheets resolved at runtime: {', '.join(preview.missing_tilesheets[:2])})."
                    )
                else:
                    self.preview_status.setText("Live map preview (ground, objects, and foreground layers)")
        except (TmxPreviewError, OSError, ValueError) as exc:
            self.preview_status.setText(str(exc))


class ImportTmxDialog(QDialog):
    """Drag-and-drop Tiled .tmx importer with validate_tmx_tilesheets Check Card & live thumbnail."""

    def __init__(self, *, game_dir: Path | str | None = None, parent=None):
        super().__init__(parent)
        self.game_dir = _connected_game_dir(game_dir)
        self._tmx_path: Path | None = None
        self._raw_tmx_bytes: bytes | None = None
        self._validation: TmxTilesheetValidation | None = None
        self._extra_sheets: dict[str, bytes] = {}
        self._staging_dir = tempfile.TemporaryDirectory(prefix="meetcute-import-tmx-")
        self.setAcceptDrops(True)
        self.setWindowTitle("Import Tiled .tmx Map — MEETC#TE")
        self.setMinimumSize(560, 520)
        self._build_ui()

    def closeEvent(self, event) -> None:
        self._staging_dir.cleanup()
        super().closeEvent(event)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)

        drop_card = QFrame()
        drop_card.setObjectName("panel")
        dl = QVBoxLayout(drop_card)
        dl.setContentsMargins(12, 10, 12, 10)
        dl.setSpacing(6)
        dl.addWidget(label("Drop a Tiled .tmx map here (or drop missing custom PNG tilesheets)", "fieldLabel", True))
        row = QHBoxLayout()
        self.path_label = label("No .tmx file chosen yet.", "muted", True)
        self.choose_btn = button("Choose .tmx File…", self._choose_tmx_file, "primary")
        self.choose_btn.setAccessibleName("Choose a Tiled TMX map file")
        row.addWidget(self.path_label, 1)
        row.addWidget(self.choose_btn)
        dl.addLayout(row)
        root.addWidget(drop_card)

        meta = QFormLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Friendly Cutscene Set name")
        self.name_edit.setAccessibleName("Imported Cutscene Set name")
        meta.addRow("Set Name", self.name_edit)

        env_row = QHBoxLayout()
        self.outdoor_check = QCheckBox("Outdoor map (writes Outdoors: T for seasonal tiles && water)")
        self.outdoor_check.setChecked(True)
        self.outdoor_check.toggled.connect(self._refresh_preview)
        env_row.addWidget(self.outdoor_check)
        meta.addRow("Environment", env_row)

        self.add_front_check = QCheckBox("Add empty Front layer if missing")
        self.add_front_check.setChecked(True)
        meta.addRow("Layers", self.add_front_check)
        root.addLayout(meta)

        self.check_card = QFrame()
        self.check_card.setObjectName("card")
        cc = QVBoxLayout(self.check_card)
        cc.setContentsMargins(12, 10, 12, 10)
        cc.setSpacing(6)
        cc.addWidget(label("Tilesheet & Layer Check Card", "fieldLabel"))
        sum_row = QHBoxLayout()
        sum_row.setContentsMargins(0, 0, 0, 0)
        sum_row.setSpacing(6)
        self.check_icon = label("", None)
        self.check_icon.setFixedSize(14, 14)
        self.check_icon.setVisible(False)
        sum_row.addWidget(self.check_icon)
        self.check_summary = label("Load a .tmx file to inspect its layers and tilesheets.", "muted", True)
        sum_row.addWidget(self.check_summary, 1)
        cc.addLayout(sum_row)
        self.vanilla_label = label("", "hint", True)
        self.local_label = label("", "hint", True)
        cc.addWidget(self.vanilla_label)
        cc.addWidget(self.local_label)

        self.missing_box = QWidget()
        self.missing_layout = QVBoxLayout(self.missing_box)
        self.missing_layout.setContentsMargins(0, 0, 0, 0)
        self.missing_layout.setSpacing(4)
        cc.addWidget(self.missing_box)
        root.addWidget(self.check_card)

        self.thumb_label = QLabel("Live preview appears here")
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_label.setFixedHeight(150)
        self.thumb_label.setObjectName("notice")
        self.thumb_label.setAccessibleName("Imported TMX live preview thumbnail")
        root.addWidget(self.thumb_label)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok)
        self.ok_btn = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_btn.setText("Import Cutscene Set")
        self.ok_btn.setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and url.toLocalFile().lower().endswith((".tmx", ".png")):
                    event.acceptProposedAction()
                    return
        super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:
        for url in event.mimeData().urls():
            if not url.isLocalFile():
                continue
            path = Path(url.toLocalFile())
            if path.suffix.lower() == ".tmx":
                self.load_tmx(path)
            elif path.suffix.lower() == ".png" and self._validation and self._validation.missing:
                target = next((m for m in self._validation.missing if Path(m).name.casefold() == path.name.casefold()), self._validation.missing[0])
                self.attach_missing_png(target, path)
        event.acceptProposedAction()

    def _choose_tmx_file(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Choose a Tiled .tmx map", "", "Tiled maps (*.tmx)")
        if filename:
            self.load_tmx(filename)

    def load_tmx(self, path: str | Path) -> None:
        src = Path(path)
        self._tmx_path = src
        self._raw_tmx_bytes = src.read_bytes()
        self._extra_sheets.clear()

        stage = Path(self._staging_dir.name)
        for existing in stage.iterdir():
            if existing.is_file():
                existing.unlink()
        staged_tmx = stage / src.name
        staged_tmx.write_bytes(self._raw_tmx_bytes)
        for sibling in src.parent.iterdir():
            if sibling.is_file() and sibling.suffix.lower() in (".png", ".tsx"):
                data = sibling.read_bytes()
                (stage / sibling.name).write_bytes(data)
                if sibling.suffix.lower() == ".png":
                    self._extra_sheets[sibling.name] = data

        self.path_label.setText(str(src.name))
        if not self.name_edit.text().strip():
            self.name_edit.setText(src.stem.replace("_", " ").title())
        self._revalidate_and_preview()

    def attach_missing_png(self, sheet_source: str, png_path: str | Path) -> None:
        src = Path(png_path)
        payload = src.read_bytes()
        open_png(payload)
        fname = Path(sheet_source).name
        if not fname.lower().endswith(".png"):
            fname += ".png"
        stage = Path(self._staging_dir.name)
        (stage / fname).write_bytes(payload)
        self._extra_sheets[fname] = payload
        self._revalidate_and_preview()

    def validation(self) -> TmxTilesheetValidation | None:
        return self._validation

    def extra_sheet_files(self) -> dict[str, bytes]:
        return dict(self._extra_sheets)

    def result_tmx_bytes(self) -> bytes:
        if self._raw_tmx_bytes is None:
            raise ValueError("Choose a .tmx file first.")
        data = ensure_tmx_outdoors_property(self._raw_tmx_bytes, is_outdoors=self.outdoor_check.isChecked())
        if self.add_front_check.isChecked() and self._validation and not self._validation.has_front:
            root = ET.fromstring(data)
            w = int(root.attrib["width"])
            h = int(root.attrib["height"])
            layer_el = ET.SubElement(
                root, "layer", {"id": str(len(root.findall("layer")) + 1), "name": "Front", "width": str(w), "height": str(h)}
            )
            data_el = ET.SubElement(layer_el, "data", {"encoding": "csv"})
            data_el.text = "\n" + ",\n".join(",".join(["0"] * w) for _ in range(h)) + "\n"
            ET.indent(root)
            data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        return data

    def result_cutscene_map(self, tmx_ref: str | None = None) -> CutsceneMap:
        if self._validation is None:
            raise ValueError("Choose a .tmx file first.")
        name = self.name_edit.text().strip() or (self._tmx_path.stem if self._tmx_path else "Imported Set")
        slug = _slugify(name)
        ref = tmx_ref or f"event_assets/maps/{slug}/map.tmx"
        sheets = tuple(f"event_assets/maps/{slug}/{fname}" for fname in sorted(self._extra_sheets))
        return CutsceneMap(
            id=str(uuid.uuid4()),
            slug=slug,
            name=name,
            source_kind="tmx_import",
            is_outdoors=self.outdoor_check.isChecked(),
            width=self._validation.width,
            height=self._validation.height,
            tmx_ref=ref,
            custom_tilesheets=sheets,
            placeholder=False,
        )

    def _staged_tmx_path(self) -> Path | None:
        if self._tmx_path is None:
            return None
        return Path(self._staging_dir.name) / self._tmx_path.name

    def _revalidate_and_preview(self) -> None:
        staged = self._staged_tmx_path()
        if staged is None or not staged.is_file():
            return
        try:
            val = validate_tmx_tilesheets(staged, game_dir=self.game_dir)
        except TmxPreviewError as exc:
            self._validation = None
            self.check_summary.setText(f"Could not inspect map: {exc}")
            self.ok_btn.setEnabled(False)
            return
        self._validation = val
        self.outdoor_check.blockSignals(True)
        self.outdoor_check.setChecked(val.is_outdoors)
        self.outdoor_check.blockSignals(False)

        layers_text = ", ".join(val.layers) if val.layers else "None"
        status_mark = "Ready" if val.ok else "Needs attention"
        self.check_icon.setPixmap(event_icon_pixmap("check" if val.ok else "warning", 14))
        self.check_icon.setVisible(True)
        self.check_summary.setText(f"{status_mark} · {val.width}×{val.height} tiles · Layers: {layers_text}")
        self.vanilla_label.setText(
            f"Stardew sheets found: {', '.join(val.resolved_vanilla)}" if val.resolved_vanilla else "Stardew sheets: none referenced"
        )
        self.local_label.setText(
            f"Local custom sheets found: {', '.join(val.resolved_local)}" if val.resolved_local else "Local custom sheets: none"
        )

        while self.missing_layout.count():
            item = self.missing_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        for missing_src in val.missing:
            row_w = QWidget()
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.addWidget(label(f"Missing PNG: {missing_src}", "notice"), 1)
            locate_btn = button(
                "Locate PNG…",
                lambda _=False, src=missing_src: self._locate_missing_png(src),
            )
            rl.addWidget(locate_btn)
            self.missing_layout.addWidget(row_w)

        self.ok_btn.setEnabled(val.has_back)
        self._refresh_preview()

    def _locate_missing_png(self, missing_src: str) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, f"Locate {missing_src}", "", "PNG images (*.png)")
        if filename:
            try:
                self.attach_missing_png(missing_src, filename)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Invalid PNG", str(exc))

    def _refresh_preview(self) -> None:
        staged = self._staged_tmx_path()
        if staged is None or not staged.is_file():
            return
        try:
            preview = render_tmx_preview(staged, game_dir=self.game_dir, max_size=300)
            composed = preview.image.copy()
            composed.alpha_composite(preview.foreground)
            pix = _pil_to_pixmap(composed)
            if not pix.isNull():
                self.thumb_label.setPixmap(
                    pix.scaled(280, 144, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
                )
        except (TmxPreviewError, OSError) as exc:
            self.thumb_label.setText(f"Preview unavailable: {exc}")


class SceneCutDialog(QDialog):
    """3-Tab Scene Picker: Valley Locations, My Custom Places, and Cutscene-Only Sets."""

    cutsceneMapCreated = Signal(object, bytes)

    def __init__(
        self,
        *,
        scene_cut: SceneCut | None = None,
        assets: EventAssetPack | None = None,
        world: dict | None = None,
        weathers: tuple[str, ...] = ("any",),
        project_root: Path | str | None = None,
        game_dir: Path | str | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._existing = scene_cut
        self._assets = assets or EventAssetPack()
        self._world = world or {}
        self._weathers = tuple(weathers)
        self.project_root = Path(project_root) if project_root else None
        self.game_dir = _connected_game_dir(game_dir)
        self._created_maps: list[tuple[CutsceneMap, bytes, dict[str, bytes]]] = []
        self._tint_hex = scene_cut.ambient_mood.tint_hex if scene_cut else "#607090"

        self.setWindowTitle("Choose Scene — MEETC#TE")
        self.setMinimumSize(640, 560)
        self._build_ui()
        if scene_cut is not None:
            self._load_scene_cut(scene_cut)
        self._update_lighting_honesty()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)

        name_row = QHBoxLayout()
        name_row.addWidget(label("Scene Name:", "fieldLabel"))
        self.scene_name_edit = QLineEdit(self._existing.name if self._existing else "New Scene")
        self.scene_name_edit.setAccessibleName("Scene name")
        self.scene_name_edit.setPlaceholderText("e.g. Rainy Beach Pier or Starlit Cliff")
        name_row.addWidget(self.scene_name_edit, 1)
        root.addLayout(name_row)

        self.location_tabs = QTabWidget()
        self.location_tabs.setAccessibleName("Choose scene location category")

        val_tab = QWidget()
        vl = QVBoxLayout(val_tab)
        self.valley_search = QLineEdit()
        self.valley_search.setPlaceholderText("Search Valley locations (e.g. Beach, Mountain, Saloon)…")
        self.valley_search.setAccessibleName("Search Valley locations")
        self.valley_search.textChanged.connect(self._refresh_valley_list)
        vl.addWidget(self.valley_search)
        self.valley_list = QListWidget()
        self.valley_list.setAccessibleName("Stardew Valley locations")
        vl.addWidget(self.valley_list, 1)
        self.location_tabs.addTab(val_tab, event_icon("scene", 14), "Valley Locations")

        place_tab = QWidget()
        pl = QVBoxLayout(place_tab)
        pl.addWidget(
            label(
                "Permanent custom places and Interior Builder rooms from Home / World. "
                "Events use your custom room directly.",
                "hint",
                True,
            )
        )
        self.custom_places_list = QListWidget()
        self.custom_places_list.setAccessibleName("My custom places")
        pl.addWidget(self.custom_places_list, 1)
        self.location_tabs.addTab(place_tab, event_icon("prop", 14), "My Custom Places")

        set_tab = QWidget()
        sl = QVBoxLayout(set_tab)
        sl.addWidget(
            label(
                "Private cutscene sets need zero world doorway warps and zero extra runtime mods.",
                "hint",
                True,
            )
        )
        set_btns = QHBoxLayout()
        self.open_tile_builder_btn = button("Create in Scene Tile Builder", self._open_tile_builder, "primary")
        self.open_tile_builder_btn.setIcon(event_icon("palette", 14, tone="light"))
        self.open_tile_builder_btn.setIconSize(QSize(14, 14))
        self.open_tile_builder_btn.setAccessibleName("Create a Cutscene Set in Scene Tile Builder")
        self.open_import_tmx_btn = button("Import Tiled .tmx Map…", self._open_import_tmx)
        self.open_import_tmx_btn.setIcon(event_icon("folder", 14))
        self.open_import_tmx_btn.setIconSize(QSize(14, 14))
        self.open_import_tmx_btn.setAccessibleName("Import a Tiled TMX map as a Cutscene Set")
        set_btns.addWidget(self.open_tile_builder_btn)
        set_btns.addWidget(self.open_import_tmx_btn)
        set_btns.addStretch()
        sl.addLayout(set_btns)

        self.cutscene_sets_list = QListWidget()
        self.cutscene_sets_list.setAccessibleName("Cutscene-only sets")
        sl.addWidget(self.cutscene_sets_list, 1)
        self.location_tabs.addTab(set_tab, event_icon("palette", 14), "Cutscene-Only Sets")

        root.addWidget(self.location_tabs, 1)

        stage_form = QFormLayout()
        self.transition_combo = QComboBox()
        self.transition_combo.setAccessibleName("Scene transition style")
        for key, caption in _TRANSITION_CHOICES:
            self.transition_combo.addItem(caption, key)
        install_wheel_guard(self.transition_combo)
        stage_form.addRow("Scene Transition", self.transition_combo)

        self.music_combo = QComboBox()
        self.music_combo.setEditable(True)
        self.music_combo.setAccessibleName("Scene music track")
        for cue, caption in _MUSIC_CHOICES:
            self.music_combo.addItem(caption, cue)
        install_wheel_guard(self.music_combo)
        stage_form.addRow("Music", self.music_combo)
        root.addLayout(stage_form)

        mood_frame = QFrame()
        mood_frame.setObjectName("panel")
        ml = QVBoxLayout(mood_frame)
        ml.setContentsMargins(10, 8, 10, 10)
        ml.setSpacing(6)
        ml.addWidget(label("Scene Mood Lighting", "fieldLabel"))

        mode_row = QHBoxLayout()
        self.lighting_group = QButtonGroup(self)
        self.light_buttons: dict[str, QToolButton] = {}
        for key, caption, tip in (
            ("natural", "Natural Valley Time", "Uses Stardew Valley's natural lighting for the event's time and weather."),
            ("unlit_bright", "Full Bright (Pre-Lit)", "Keeps night sets and dreamscapes crisp and brightly lit."),
            ("custom", "Custom Tint", "Apply a custom subtractive mood tint (safely clamped for Stardew Valley)."),
        ):
            btn = QToolButton()
            btn.setText(caption)
            btn.setCheckable(True)
            btn.setChecked(key == "natural")
            btn.setObjectName("painterToggle")
            btn.setToolTip(tip)
            btn.setAccessibleName(f"Mood lighting {caption}")
            btn.clicked.connect(lambda _=False, k=key: self._set_lighting_mode(k))
            self.lighting_group.addButton(btn)
            self.light_buttons[key] = btn
            mode_row.addWidget(btn)
        mode_row.addStretch()
        ml.addLayout(mode_row)

        self.custom_tint_row = QWidget()
        self.custom_tint_row.setVisible(False)
        ct_lay = QHBoxLayout(self.custom_tint_row)
        ct_lay.setContentsMargins(0, 0, 0, 0)
        self.tint_swatch_btn = QPushButton(self._tint_hex)
        self.tint_swatch_btn.setAccessibleName("Choose custom lighting tint color")
        self.tint_swatch_btn.clicked.connect(self._pick_tint_color)
        ct_lay.addWidget(self.tint_swatch_btn)
        ct_lay.addWidget(label("Darkness:", "muted"))
        self.darkness_slider = QSlider(Qt.Orientation.Horizontal)
        self.darkness_slider.setRange(0, 100)
        self.darkness_slider.setValue(45)
        self.darkness_slider.setAccessibleName("Custom lighting darkness percentage")
        self.darkness_slider.valueChanged.connect(lambda _=0: self._update_lighting_honesty())
        ct_lay.addWidget(self.darkness_slider, 1)
        self.darkness_val_lbl = label("45%", "muted")
        ct_lay.addWidget(self.darkness_val_lbl)
        ml.addWidget(self.custom_tint_row)

        self.lighting_warning = label("", "notice", True)
        self.lighting_warning.setProperty("tone", "warning")
        self.lighting_warning.setVisible(False)
        ml.addWidget(self.lighting_warning)
        root.addWidget(mood_frame)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Use This Scene")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._refresh_valley_list()
        self._refresh_custom_places_list()
        self._refresh_cutscene_sets_list()
        self._style_tint_swatch()

        self.location_tabs.currentChanged.connect(lambda _=0: self._update_lighting_honesty())
        self.valley_list.currentRowChanged.connect(lambda _=0: self._update_lighting_honesty())
        self.custom_places_list.currentRowChanged.connect(lambda _=0: self._update_lighting_honesty())
        self.cutscene_sets_list.currentRowChanged.connect(lambda _=0: self._update_lighting_honesty())

    def set_weathers(self, weathers: tuple[str, ...]) -> None:
        self._weathers = tuple(weathers)
        self._update_lighting_honesty()

    def created_cutscene_maps(self) -> list[tuple[CutsceneMap, bytes, dict[str, bytes]]]:
        return list(self._created_maps)

    def lighting_mode(self) -> str:
        for key, btn in self.light_buttons.items():
            if btn.isChecked():
                return key
        return "natural"

    def is_lighting_warning_visible(self) -> bool:
        return not self.lighting_warning.isHidden()

    def result_scene_cut(self) -> SceneCut:
        map_ref = self._selected_map_ref()
        trans_kind = cast(SceneTransitionKind, str(self.transition_combo.currentData() or "global_fade"))
        music_val = self.music_combo.currentData() or self.music_combo.currentText().strip() or "continue"
        if " — " in music_val:
            music_val = music_val.split(" — ", 1)[0].strip()
        lmode = cast(LightingMode, self.lighting_mode())
        darkness = self.darkness_slider.value() / 100.0 if lmode == "custom" else 0.0
        name = self.scene_name_edit.text().strip() or location_name(map_ref.target_id)
        if self._existing is not None:
            ex = self._existing
            if map_ref.kind == ex.map_ref.kind and ex.map_ref.season_override is not None:
                map_ref = replace(map_ref, season_override=ex.map_ref.season_override)
            transition = replace(ex.transition_in, kind=trans_kind)
            prev_mood = ex.ambient_mood
            unchanged_lighting = (
                lmode == prev_mood.lighting_mode
                and self._tint_hex == (prev_mood.tint_hex or "#607090")
                and abs(darkness - prev_mood.darkness) < 0.015
            )
            mood = AmbientMood(
                lighting_mode=lmode,
                tint_hex=self._tint_hex,
                darkness=darkness,
                bg_color_hex=prev_mood.bg_color_hex,
                ambient_rgb=prev_mood.ambient_rgb if unchanged_lighting else None,
            )
            return replace(
                ex,
                name=name,
                map_ref=map_ref,
                transition_in=transition,
                music=music_val,
                ambient_mood=mood,
            )
        return SceneCut(
            id=str(uuid.uuid4()),
            name=name,
            map_ref=map_ref,
            transition_in=SceneTransition(kind=trans_kind),
            music=music_val,
            ambient_mood=AmbientMood(
                lighting_mode=lmode,
                tint_hex=self._tint_hex,
                darkness=darkness,
            ),
        )

    def _load_scene_cut(self, cut: SceneCut) -> None:
        self.scene_name_edit.setText(cut.name)
        t_idx = self.transition_combo.findData(cut.transition_in.kind)
        if t_idx >= 0:
            self.transition_combo.setCurrentIndex(t_idx)
        m_idx = self.music_combo.findData(cut.music)
        if m_idx >= 0:
            self.music_combo.setCurrentIndex(m_idx)
        else:
            self.music_combo.setCurrentText(cut.music)
        self._set_lighting_mode(cut.ambient_mood.lighting_mode)
        self._tint_hex = cut.ambient_mood.tint_hex or "#607090"
        self.tint_swatch_btn.setText(self._tint_hex)
        self._style_tint_swatch()
        self.darkness_slider.setValue(int(round(cut.ambient_mood.darkness * 100)))
        if cut.map_ref.kind == "world_location":
            self.location_tabs.setCurrentIndex(1)
            self._select_list_data(self.custom_places_list, cut.map_ref.target_id)
        elif cut.map_ref.kind == "cutscene_map":
            self.location_tabs.setCurrentIndex(2)
            self._select_list_data(self.cutscene_sets_list, cut.map_ref.target_id)
        else:
            self.location_tabs.setCurrentIndex(0)
            self._select_list_data(self.valley_list, cut.map_ref.target_id)

    def _select_list_data(self, lst: QListWidget, target_id: str) -> None:
        for i in range(lst.count()):
            if lst.item(i).data(Qt.ItemDataRole.UserRole) == target_id:
                lst.setCurrentRow(i)
                return

    def _selected_map_ref(self) -> MapRef:
        tab = self.location_tabs.currentIndex()
        if tab == 1:
            item = self.custom_places_list.currentItem()
            if item is not None:
                return MapRef(kind="world_location", target_id=str(item.data(Qt.ItemDataRole.UserRole)))
        elif tab == 2:
            item = self.cutscene_sets_list.currentItem()
            if item is not None:
                return MapRef(kind="cutscene_map", target_id=str(item.data(Qt.ItemDataRole.UserRole)))
        item = self.valley_list.currentItem()
        tid = str(item.data(Qt.ItemDataRole.UserRole)) if item is not None else "Town"
        return MapRef(kind="vanilla", target_id=tid)

    def _is_selected_outdoors(self) -> bool:
        ref = self._selected_map_ref()
        if ref.kind == "vanilla":
            return ref.target_id in _OUTDOOR_VANILLA_MAPS
        if ref.kind == "cutscene_map":
            cm = self._assets.get_cutscene_map(ref.target_id)
            return cm.is_outdoors if cm is not None else True
        return False

    def _set_lighting_mode(self, mode: str) -> None:
        for k, btn in self.light_buttons.items():
            btn.setChecked(k == mode)
        self.custom_tint_row.setVisible(mode == "custom")
        self._update_lighting_honesty()

    def _style_tint_swatch(self) -> None:
        c = QColor(self._tint_hex)
        ink = "#ffffff" if c.lightness() < 128 else COLORS["text"]
        self.tint_swatch_btn.setStyleSheet(
            f"background: {self._tint_hex}; color: {ink}; border: 1px solid {COLORS['rule_strong']}; "
            "border-radius: 4px; padding: 3px 10px; font-weight: 600;"
        )

    def _pick_tint_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._tint_hex), self, "Choose Mood Tint")
        if chosen.isValid():
            self._tint_hex = chosen.name()
            self.tint_swatch_btn.setText(self._tint_hex)
            self._style_tint_swatch()
            self._update_lighting_honesty()

    def _update_lighting_honesty(self) -> None:
        self.darkness_val_lbl.setText(f"{self.darkness_slider.value()}%")
        is_custom = self.lighting_mode() == "custom"
        is_outdoor = self._is_selected_outdoors()
        has_rain = any(w in ("rainy", "storm") for w in self._weathers)
        if is_custom and is_outdoor and has_rain:
            self.lighting_warning.setText(
                "Stardew Valley overrides custom ambient lighting outdoors during rain — "
                "use Dreamy Color Glow under Cozy Effects for a rainy color wash!"
            )
            self.lighting_warning.setVisible(True)
        elif is_custom and is_outdoor:
            self.lighting_warning.setText(
                "Tip: Outdoor custom lighting works on sunny days, but rain overrides ambient light in Stardew Valley."
            )
            self.lighting_warning.setVisible(True)
        else:
            self.lighting_warning.setVisible(False)

    def _refresh_valley_list(self) -> None:
        query = self.valley_search.text().strip().casefold()
        self.valley_list.clear()
        for loc in VANILLA_LOCATIONS:
            if query and query not in loc.name.casefold() and query not in loc.id.casefold():
                continue
            item = QListWidgetItem(f"{loc.name} · {loc.id}")
            item.setData(Qt.ItemDataRole.UserRole, loc.id)
            if loc.note:
                item.setToolTip(loc.note)
            self.valley_list.addItem(item)
        if self.valley_list.count() > 0:
            self.valley_list.setCurrentRow(0)

    def _refresh_custom_places_list(self) -> None:
        self.custom_places_list.clear()
        for loc in self._world.get("locations", []):
            if not isinstance(loc, dict) or loc.get("spouse_room"):
                continue
            iname = str(loc.get("internal_name") or "")
            if not iname:
                continue
            title = str(loc.get("name") or iname)
            item = QListWidgetItem(f"{title} · {iname}")
            item.setData(Qt.ItemDataRole.UserRole, iname)
            self.custom_places_list.addItem(item)
        if self.custom_places_list.count() == 0:
            placeholder = QListWidgetItem("No custom places yet — create permanent rooms in Home / World.")
            placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
            self.custom_places_list.addItem(placeholder)
        else:
            self.custom_places_list.setCurrentRow(0)

    def _refresh_cutscene_sets_list(self, *, select_id: str | None = None) -> None:
        self.cutscene_sets_list.clear()
        for cm in self._assets.cutscene_maps:
            env = "Outdoor" if cm.is_outdoors else "Indoor"
            badge = " [Needs Building]" if cm.placeholder else ""
            item = QListWidgetItem(f"{cm.name or cm.slug} · {env} · {cm.width}×{cm.height}{badge}")
            item.setData(Qt.ItemDataRole.UserRole, cm.id)
            self.cutscene_sets_list.addItem(item)
        if select_id:
            self._select_list_data(self.cutscene_sets_list, select_id)
        elif self.cutscene_sets_list.count() > 0:
            self.cutscene_sets_list.setCurrentRow(0)

    def _register_created_map(self, cm: CutsceneMap, tmx_bytes: bytes, extra_sheets: dict[str, bytes]) -> None:
        if self.project_root is not None and cm.tmx_ref:
            dest = self.project_root / cm.tmx_ref
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(tmx_bytes)
            for fname, payload in extra_sheets.items():
                (dest.parent / fname).write_bytes(payload)
        self._created_maps.append((cm, tmx_bytes, extra_sheets))
        self._assets = EventAssetPack(
            clips=self._assets.clips,
            outfits=self._assets.outfits,
            props=self._assets.props,
            temp_actors=self._assets.temp_actors,
            cutscene_maps=(*self._assets.cutscene_maps, cm),
            sprite_row_labels=dict(self._assets.sprite_row_labels),
        )
        self.location_tabs.setCurrentIndex(2)
        self._refresh_cutscene_sets_list(select_id=cm.id)
        self.cutsceneMapCreated.emit(cm, tmx_bytes)

    def _open_tile_builder(self) -> None:
        dlg = SceneTileBuilderDialog(project_root=self.project_root, game_dir=self.game_dir, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            tmx_bytes = dlg.build_tmx_bytes()
            cm = dlg.build_cutscene_map()
            self._register_created_map(cm, tmx_bytes, dlg.custom_tilesheet_files())

    def _open_import_tmx(self) -> None:
        dlg = ImportTmxDialog(game_dir=self.game_dir, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            tmx_bytes = dlg.result_tmx_bytes()
            cm = dlg.result_cutscene_map()
            self._register_created_map(cm, tmx_bytes, dlg.extra_sheet_files())
