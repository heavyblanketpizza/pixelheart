"""Spacious Animation Studio (840x580) & 5-Tab Event Art Library ("Art & Clips").

- AnimationStudioDialog (840x580): 2-column visual workspace fitting the Sprite
  Sheet Grid (+ Paint new pose row + collapsible Walk rows), Live 3x Animated
  Preview (QTimer), Speed pills (Slow / Cozy / Normal / Fast), Playback mode
  (Loop / Once / Hold last / Ping-pong), Horizontal Filmstrip with xN repeat
  steppers, Clip Name, and Save & Apply Clip 100% ABOVE THE FOLD with zero
  vertical clipping. Supports optional AI Art Brief banners and Farmer Poses.
- EventArtLibraryDialog (820x560): 5-tab "Art & Clips" hub for Animations,
  Event outfits, Props & effects, Creatures & cameos, and Cutscene sets —
  displaying visual cards for every event asset plus synced character artwork
  and amber placeholder cards with 1-click Paint / Build set / Generate with AI
  / Edit / Delete actions.
"""
from __future__ import annotations

from collections.abc import Sequence
import io
from pathlib import Path
from typing import Any, cast
import uuid

from PIL import Image
from PySide6.QtCore import QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.artwork import MAX_ARTWORK_BYTES
from meetcute_core.event_assets import (
    AnimMode,
    AnimationClip,
    EventAssetPack,
    FrameStep,
    resolve_event_asset_path,
)
from meetcute_core.game_scene_assets import render_farmer_pose_preview
from meetcute_core.pixel_document import PixelDocument
from meetcute_core.pixel_layers import blank_painting, open_painting, save_layers
from meetcute_core.projects import APPEARANCE_VARIANTS, PROJECT_FILENAME, ProjectError, resolve_artwork
from meetcute_core.scene_preview import crop_sprite_frame_index
from meetcute_core.story import (
    CURATED_FARMER_POSES,
    FARMER_SPRITE_MAX_FRAME,
    SpriteAction,
)
from ..pixel_painter import PixelPainterDialog
from ..schedule_time import install_wheel_guard
from ..skin import COLORS
from ..widgets import button, label
from .icons import event_icon, event_icon_pixmap
from .sprite_frame_picker import (
    _COMPACT_BTN_CSS,
    _COMPACT_TOGGLE_CSS,
    _FARMER_CARD_CSS,
    _FILMSTRIP_ICON_CSS,
    _PLAYBACK_MODES,
    _SPEED_PRESETS,
    _FarmerPoseCard,
    _SpriteLightboxGrid,
    _clear_layout,
    _compact_combo,
    _pil_to_pixmap,
    _sprite_grid_geometry,
)

__all__ = ["AnimationStudioDialog", "EventArtLibraryDialog"]

_LIBRARY_TABS: tuple[tuple[str, str, str, str], ...] = (
    ("clip", "Animations", "pose", "New animation…"),
    ("outfit", "Outfits", "palette", "New event outfit…"),
    ("prop", "Props && FX", "prop", "New prop or effect…"),
    ("temp_actor", "Cameos", "sparkle", "New creature or cameo…"),
    ("cutscene_map", "Private sets", "scene", "Build private set…"),
)

_FILMSTRIP_SPIN_CSS = (
    f"QSpinBox {{ border-image: none; background: {COLORS['input']}; "
    f"border: 1px solid {COLORS['cedar_button']}; border-radius: 4px; "
    f"padding: 1px 18px 1px 4px; min-height: 26px; font-size: 12px; color: {COLORS['text']}; }}"
    f"QSpinBox:focus {{ border: 1.5px solid {COLORS['cedar_dark']}; }}"
)


class _StudioSpriteGrid(_SpriteLightboxGrid):
    """Full-width 4-column sprite lightbox with crisp integer scaling for AnimationStudioDialog."""

    _PAD = 6
    _GAP = 6

    def __init__(self, row_start: int, row_end: int, parent=None):
        super().__init__(row_start, row_end, parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(260)
        self._update_size()

    def _cell_w(self) -> int:
        cols = max(1, self._columns)
        avail = max(260, self.width()) - (2 * self._PAD) - (cols - 1) * self._GAP
        return max(56, avail // cols)

    def _sprite_scale(self) -> int:
        cw = self._cell_w()
        max_w = max(1, (cw - 8) // max(1, self._frame_w))
        max_h = max(1, 96 // max(1, self._frame_h))
        return max(1, min(3, max_w, max_h))

    def _cell_h(self) -> int:
        return max(74, self._frame_h * self._sprite_scale() + 10)

    def _label_h(self, row: int) -> int:
        return 20 if self.row_start >= 4 else 0

    def _row_top(self, row: int) -> int:
        y = self._PAD
        for r in range(self.row_start, row):
            y += self._label_h(r) + self._cell_h() + 8
        return y

    def _update_size(self) -> None:
        num_rows = max(0, self.row_end - self.row_start)
        total_h = 34 if num_rows == 0 else (self._row_top(self.row_end) + self._PAD)
        self.setMinimumHeight(total_h)
        self.setMaximumHeight(total_h)
        self.updateGeometry()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_size()
        self.update()

    def _frame_at(self, x: int, y: int) -> int | None:
        cw, ch = self._cell_w(), self._cell_h()
        stride = cw + self._GAP
        for row in range(self.row_start, self.row_end):
            top = self._row_top(row) + self._label_h(row)
            if top <= y < top + ch:
                col = (x - self._PAD) // stride
                if 0 <= col < self._columns:
                    cx = self._PAD + col * stride
                    if cx <= x < cx + cw:
                        return row * self._columns + col
        return None

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor(COLORS["highlight"]))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        if self.row_end <= self.row_start:
            painter.setPen(QColor(COLORS["muted"]))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No custom pose rows yet.")
            painter.end()
            return
        cw, ch = self._cell_w(), self._cell_h()
        scale = self._sprite_scale()
        draw_w = self._frame_w * scale
        draw_h = self._frame_h * scale
        stride = cw + self._GAP
        for row in range(self.row_start, self.row_end):
            y_base = self._row_top(row)
            lh = self._label_h(row)
            if lh:
                caption = self._row_labels.get(row, "").strip()
                title = f"Row {row + 1}" + (f" · {caption}" if caption else "")
                painter.setPen(QColor(COLORS["muted"]))
                painter.drawText(
                    QRect(self._PAD, y_base, max(1, self.width() - 2 * self._PAD), lh),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    title,
                )
            top = y_base + lh
            for col in range(self._columns):
                idx = row * self._columns + col
                rect = QRect(self._PAD + col * stride, top, cw, ch)
                bg = (
                    COLORS["gold_soft"]
                    if idx == self._selected_frame
                    else COLORS["hover"]
                    if idx == self._hovered_frame
                    else COLORS["paper"]
                )
                painter.fillRect(rect, QColor(bg))
                pix = self._pixmaps.get(idx)
                if pix is not None and not pix.isNull():
                    px_x = rect.left() + (rect.width() - draw_w) // 2
                    px_y = rect.top() + (rect.height() - draw_h) // 2
                    painter.drawPixmap(QRect(px_x, px_y, draw_w, draw_h), pix)
                elif self._sheet is None:
                    painter.setPen(QColor(COLORS["muted"]))
                    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(idx))
                if idx == self._selected_frame:
                    painter.setPen(QPen(QColor(COLORS["accent"]), 2))
                elif idx == self._hovered_frame:
                    painter.setPen(QPen(QColor(COLORS["gold"]), 2))
                else:
                    painter.setPen(QPen(QColor(COLORS["rule"]), 1))
                painter.drawRect(rect.adjusted(0, 0, -1, -1))
        painter.end()


def _load_pil_image(path: Path | None) -> Image.Image | None:
    if path is None or not path.is_file():
        return None
    try:
        with Image.open(path) as img:
            return img.convert("RGBA")
    except (OSError, ValueError):
        return None


def _sprite_thumb_from_image(image: Image.Image | None, frame_index: int = 0) -> QPixmap:
    if image is None or image.width < 4 or image.height < 8:
        return QPixmap()
    _, _, fw, fh = _sprite_grid_geometry(image)
    cropped = crop_sprite_frame_index(image, max(0, frame_index), frame_w=fw, frame_h=fh)
    return _pil_to_pixmap(cropped if cropped is not None else image)


def _portrait_thumb_from_image(image: Image.Image | None) -> QPixmap:
    if image is None or image.width < 2 or image.height < 2:
        return QPixmap()
    side = image.width // 2
    if side <= 0 or image.height < side:
        return _pil_to_pixmap(image)
    return _pil_to_pixmap(image.crop((0, 0, side, side)))


class _StudioFilmstripCell(QFrame):
    """Compact filmstrip card tailored for AnimationStudioDialog (fits cleanly in 108px height)."""

    repeatChanged = Signal(int, int)
    moveLeft = Signal(int)
    moveRight = Signal(int)
    removed = Signal(int)

    def __init__(self, index: int, step: FrameStep, thumb: QPixmap, total: int, parent=None):
        super().__init__(parent)
        self.index = index
        self.step = step
        self.setObjectName("statTile")
        self.setFixedWidth(86)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(3)

        preview = QLabel()
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setFixedSize(32, 34)
        if not thumb.isNull():
            preview.setPixmap(
                thumb.scaled(28, 32, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
            )
        else:
            preview.setText(f"#{step.frame}")
        preview.setToolTip(f"Pose frame {step.frame}")
        layout.addWidget(preview, 0, Qt.AlignmentFlag.AlignCenter)

        self.repeat_spin = QSpinBox()
        self.repeat_spin.setRange(1, 32)
        self.repeat_spin.setPrefix("×")
        self.repeat_spin.setMinimumHeight(26)
        self.repeat_spin.setStyleSheet(_FILMSTRIP_SPIN_CSS)
        self.repeat_spin.setValue(max(1, min(32, step.repeat)))
        self.repeat_spin.setAccessibleName(f"Hold repeats for frame {step.frame}")
        self.repeat_spin.setToolTip("Repeat this frame N times to hold the pose longer.")
        install_wheel_guard(self.repeat_spin)
        self.repeat_spin.valueChanged.connect(lambda v, i=index: self.repeatChanged.emit(i, v))
        layout.addWidget(self.repeat_spin)

        nav = QHBoxLayout()
        nav.setContentsMargins(0, 0, 0, 0)
        nav.setSpacing(2)

        self.left_btn = QToolButton()
        self.left_btn.setIcon(event_icon("prev", 10))
        self.left_btn.setIconSize(QSize(10, 10))
        self.left_btn.setStyleSheet(_FILMSTRIP_ICON_CSS)
        self.left_btn.setFixedSize(24, 18)
        self.left_btn.setAccessibleName("Move frame earlier")
        self.left_btn.setEnabled(index > 0)
        self.left_btn.clicked.connect(lambda _=False, i=index: self.moveLeft.emit(i))

        self.right_btn = QToolButton()
        self.right_btn.setIcon(event_icon("next", 10))
        self.right_btn.setIconSize(QSize(10, 10))
        self.right_btn.setStyleSheet(_FILMSTRIP_ICON_CSS)
        self.right_btn.setFixedSize(24, 18)
        self.right_btn.setAccessibleName("Move frame later")
        self.right_btn.setEnabled(index < total - 1)
        self.right_btn.clicked.connect(lambda _=False, i=index: self.moveRight.emit(i))

        self.rm_btn = QToolButton()
        self.rm_btn.setText("×")
        self.rm_btn.setStyleSheet(_FILMSTRIP_ICON_CSS)
        self.rm_btn.setFixedSize(24, 18)
        self.rm_btn.setAccessibleName("Remove frame")
        self.rm_btn.clicked.connect(lambda _=False, i=index: self.removed.emit(i))

        nav.addWidget(self.left_btn)
        nav.addWidget(self.right_btn)
        nav.addWidget(self.rm_btn)
        layout.addLayout(nav)


class AnimationStudioDialog(QDialog):
    """Spacious 2-column visual studio (840x580) for building & previewing animation clips."""

    clipSaved = Signal(object)
    spriteSheetUpdated = Signal(bytes, int, str)
    outfitSelected = Signal(object)
    createOutfitRequested = Signal(str)

    def __init__(
        self,
        *,
        actor: str = "$npc",
        actor_name: str = "Character",
        actor_choices: Sequence[tuple[str, str]] | None = None,
        assets: EventAssetPack | None = None,
        sprite_image: Image.Image | None = None,
        sprite_path: Path | str | None = None,
        project_root: Path | str | None = None,
        game_root: Path | str | None = None,
        farmer_gender: str = "female",
        initial_clip: AnimationClip | None = None,
        initial_action: SpriteAction | None = None,
        art_brief: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self._actor = str(
            (initial_clip.target_actor if initial_clip else None)
            or (initial_action.actor if initial_action else None)
            or actor
            or "$npc"
        )
        self._actor_name = (actor_name or "Character").strip() or "Character"
        self._actor_choices = list(actor_choices) if actor_choices else [(self._actor_name, self._actor)]
        self._assets = assets or EventAssetPack()
        self._sprite_path = Path(sprite_path) if sprite_path else None
        self._sprite_image = (
            sprite_image.convert("RGBA")
            if sprite_image is not None
            else _load_pil_image(self._sprite_path)
        )
        self._project_root = Path(project_root) if project_root else None
        self._game_root = Path(game_root) if game_root else None
        self._farmer_gender = farmer_gender if farmer_gender in ("female", "male") else "female"
        self._art_brief = (
            (art_brief or "").strip()
            or (initial_clip.placeholder_description.strip() if initial_clip else "")
        )
        self._editing_clip_id: str | None = initial_clip.id if initial_clip else None
        self._steps: list[FrameStep] = []
        self._selected_frame: int = 0
        self._preview_idx: int = 0
        self._playing: bool = True
        self._apply_requested: bool = False
        self._saved_clip: AnimationClip | None = None
        self._farmer_pose_cards: dict[int, _FarmerPoseCard] = {}

        self._preview_timer = QTimer(self)
        self._preview_timer.timeout.connect(self._tick_preview)

        self.setWindowTitle(f"Animation Studio — {self._actor_name}")
        self.setMinimumSize(760, 540)
        self.resize(840, 580)
        self._build_ui()

        if initial_clip is not None:
            self.load_clip(initial_clip)
        elif initial_action is not None:
            self.load_sprite_action(initial_action)
        else:
            self._set_frame_ms(180)
            self._refresh_all()

    def dispose(self) -> None:
        self._preview_timer.stop()

    def done(self, result: int) -> None:
        self.dispose()
        super().done(result)

    def closeEvent(self, event) -> None:
        self.dispose()
        super().closeEvent(event)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(7)

        self.art_brief_banner = QFrame()
        self.art_brief_banner.setObjectName("artBriefBanner")
        self.art_brief_banner.setStyleSheet(
            f"QFrame#artBriefBanner {{ background: {COLORS['gold_soft']}; "
            f"border: 1px solid {COLORS['gold']}; border-radius: 6px; }}"
            "QFrame#artBriefBanner QLabel { background: transparent; }"
        )
        brief_lay = QHBoxLayout(self.art_brief_banner)
        brief_lay.setContentsMargins(10, 5, 10, 5)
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

        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(0, 0, 0, 0)
        top_bar.setSpacing(8)

        self.actor_label = label("Character:", "fieldLabel")
        top_bar.addWidget(self.actor_label)
        self.actor_combo = QComboBox()
        self.actor_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.actor_combo.setMinimumContentsLength(8)
        self.actor_combo.setMinimumWidth(120)
        self.actor_combo.setMaximumWidth(170)
        self.actor_combo.setAccessibleName("Animation character")
        for caption, aid in self._actor_choices:
            self.actor_combo.addItem(caption, aid)
        if self.actor_combo.findData(self._actor) < 0:
            self.actor_combo.addItem("Farmer" if self._actor == "farmer" else self._actor_name, self._actor)
        self.actor_combo.setCurrentIndex(max(0, self.actor_combo.findData(self._actor)))
        install_wheel_guard(self.actor_combo)
        self.actor_combo.currentIndexChanged.connect(self._on_actor_changed)
        top_bar.addWidget(self.actor_combo)

        self.outfit_label = label("Outfit:", "fieldLabel")
        top_bar.addWidget(self.outfit_label)
        self.outfit_combo = QComboBox()
        self.outfit_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.outfit_combo.setMinimumContentsLength(12)
        self.outfit_combo.setMinimumWidth(168)
        self.outfit_combo.setMaximumWidth(230)
        self.outfit_combo.setAccessibleName("Animation preview outfit")
        install_wheel_guard(self.outfit_combo)
        self.outfit_combo.currentIndexChanged.connect(self._on_outfit_changed)
        top_bar.addWidget(self.outfit_combo)

        top_bar.addStretch()

        self.flip_check = QCheckBox("Flip horizontally")
        self.flip_check.setAccessibleName("Flip animation horizontally")
        self.flip_check.toggled.connect(self._on_flip_toggled)
        top_bar.addWidget(self.flip_check)

        self.label_row_btn = button("Label row…", self._rename_pose_row)
        self.label_row_btn.setStyleSheet(_COMPACT_BTN_CSS)
        self.label_row_btn.setAccessibleName("Label custom pose row")
        top_bar.addWidget(self.label_row_btn)
        root.addLayout(top_bar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)
        body.addWidget(self._build_left_column(), 11)
        body.addWidget(self._build_right_column(), 10)
        root.addLayout(body, 1)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 2, 0, 0)
        footer.setSpacing(8)
        self.summary_label = label("Click poses on the left to build your animation clip.", "hint", True)
        footer.addWidget(self.summary_label, 1)

        self.cancel_btn = button("Cancel", self.reject)
        footer.addWidget(self.cancel_btn)

        self.save_only_btn = button("Save clip", self._on_save_only)
        self.save_only_btn.setAccessibleName("Save animation clip to library")
        footer.addWidget(self.save_only_btn)

        self.save_clip_btn = button("Save && apply clip", self._on_save_and_apply, "primary")
        self.save_clip_btn.setAccessibleName("Save and apply animation clip")
        footer.addWidget(self.save_clip_btn)
        root.addLayout(footer)

    def _build_left_column(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        self.poses_heading = label("Custom event poses", "fieldLabel")
        head.addWidget(self.poses_heading, 1)

        self.draw_pose_row_btn = button("+ Paint new pose row", self._on_draw_pose_row, "primary")
        self.draw_pose_row_btn.setIcon(event_icon("palette", 13, tone="light"))
        self.draw_pose_row_btn.setIconSize(QSize(13, 13))
        self.draw_pose_row_btn.setAccessibleName("Paint new pose row")
        self.draw_pose_row_btn.setToolTip("Append a fresh 4-frame row and paint over your character's idle pose.")
        head.addWidget(self.draw_pose_row_btn)
        lay.addLayout(head)

        self.poses_hint = label("Click any pose to append it to the filmstrip.", "hint", True)
        lay.addWidget(self.poses_hint)

        # NPC sprite sheet host (custom pose rows expanded + collapsible standard walk rows)
        self.npc_sheet_host = QWidget()
        npc_lay = QVBoxLayout(self.npc_sheet_host)
        npc_lay.setContentsMargins(0, 0, 0, 0)
        npc_lay.setSpacing(6)

        self.custom_scroll = QScrollArea()
        self.custom_scroll.setWidgetResizable(True)
        self.custom_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.custom_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.custom_grid = _StudioSpriteGrid(4, 5)
        self.custom_grid.frameClicked.connect(self._on_grid_frame_clicked)
        self.custom_scroll.setWidget(self.custom_grid)
        npc_lay.addWidget(self.custom_scroll, 1)

        self.walk_toggle_btn = QToolButton()
        self.walk_toggle_btn.setText("▸ Walk rows (frames 0–15)")
        self.walk_toggle_btn.setCheckable(True)
        self.walk_toggle_btn.setChecked(False)
        self.walk_toggle_btn.setStyleSheet(_COMPACT_TOGGLE_CSS)
        self.walk_toggle_btn.setAccessibleName("Toggle standard walk rows")
        self.walk_toggle_btn.toggled.connect(self._on_walk_rows_toggled)
        npc_lay.addWidget(self.walk_toggle_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self.walk_scroll = QScrollArea()
        self.walk_scroll.setWidgetResizable(True)
        self.walk_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.walk_scroll.setMaximumHeight(165)
        self.walk_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.walk_scroll.setVisible(False)
        self.walk_grid = _StudioSpriteGrid(0, 4)
        self.walk_grid.frameClicked.connect(self._on_grid_frame_clicked)
        self.walk_scroll.setWidget(self.walk_grid)
        npc_lay.addWidget(self.walk_scroll)
        lay.addWidget(self.npc_sheet_host, 1)

        # Farmer poses shelf (visible when actor == "farmer")
        self.farmer_shelf_host = QWidget()
        self.farmer_shelf_host.setVisible(False)
        fl = QVBoxLayout(self.farmer_shelf_host)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(6)

        self.farmer_scroll = QScrollArea()
        self.farmer_scroll.setWidgetResizable(True)
        self.farmer_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.farmer_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.farmer_grid_host = QWidget()
        self.farmer_grid_layout = QGridLayout(self.farmer_grid_host)
        self.farmer_grid_layout.setContentsMargins(2, 2, 2, 2)
        self.farmer_grid_layout.setSpacing(5)
        self.farmer_scroll.setWidget(self.farmer_grid_host)
        fl.addWidget(self.farmer_scroll, 1)

        f_spin_row = QHBoxLayout()
        f_spin_row.setContentsMargins(0, 0, 0, 0)
        f_spin_row.setSpacing(6)
        f_spin_row.addWidget(label("Custom frame (0–125):", "muted"))
        self.farmer_frame_spin = QSpinBox()
        self.farmer_frame_spin.setRange(0, FARMER_SPRITE_MAX_FRAME)
        self.farmer_frame_spin.setAccessibleName("Farmer pose frame index")
        install_wheel_guard(self.farmer_frame_spin)
        f_spin_row.addWidget(self.farmer_frame_spin, 1)
        self.farmer_add_btn = button("Add to strip", self._on_add_farmer_spin)
        self.farmer_add_btn.setStyleSheet(_COMPACT_BTN_CSS)
        f_spin_row.addWidget(self.farmer_add_btn)
        fl.addLayout(f_spin_row)
        lay.addWidget(self.farmer_shelf_host, 1)

        return panel

    def _build_right_column(self) -> QWidget:
        col = QWidget()
        lay = QVBoxLayout(col)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        # 1. Live 3x Animated Preview Card
        preview_card = QFrame()
        preview_card.setObjectName("statTile")
        preview_card.setFixedHeight(112)
        p_lay = QHBoxLayout(preview_card)
        p_lay.setContentsMargins(10, 6, 10, 6)
        p_lay.setSpacing(10)

        self.mini_preview_label = QLabel("—")
        self.mini_preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.mini_preview_label.setFixedSize(64, 96)
        self.mini_preview_label.setStyleSheet(
            f"background: {COLORS['paper']}; border: 1px solid {COLORS['rule']}; border-radius: 5px;"
        )
        self.mini_preview_label.setAccessibleName("Live 3x animated clip preview")
        p_lay.addWidget(self.mini_preview_label)

        p_meta = QVBoxLayout()
        p_meta.setContentsMargins(0, 0, 0, 0)
        p_meta.setSpacing(4)
        p_meta.addWidget(label("LIVE 3× PREVIEW", "eyebrow"))
        self.preview_status_label = label("No frames yet", "muted")
        p_meta.addWidget(self.preview_status_label)

        ctrl_row = QHBoxLayout()
        ctrl_row.setContentsMargins(0, 0, 0, 0)
        ctrl_row.setSpacing(6)
        self.play_pause_btn = QToolButton()
        self.play_pause_btn.setText("Pause")
        self.play_pause_btn.setIcon(event_icon("pause", 12))
        self.play_pause_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.play_pause_btn.setStyleSheet(_COMPACT_TOGGLE_CSS)
        self.play_pause_btn.setAccessibleName("Play or pause animation preview")
        self.play_pause_btn.clicked.connect(self._toggle_play_pause)
        ctrl_row.addWidget(self.play_pause_btn)

        ctrl_row.addWidget(label("Frame:", "muted"))
        self.frame_ms_spin = QSpinBox()
        self.frame_ms_spin.setRange(16, 60000)
        self.frame_ms_spin.setSingleStep(10)
        self.frame_ms_spin.setSuffix(" ms")
        self.frame_ms_spin.setValue(180)
        self.frame_ms_spin.setMinimumWidth(96)
        self.frame_ms_spin.setMinimumHeight(28)
        self.frame_ms_spin.setAccessibleName("Milliseconds per frame")
        install_wheel_guard(self.frame_ms_spin)
        self.frame_ms_spin.valueChanged.connect(self._on_frame_ms_changed)
        ctrl_row.addWidget(self.frame_ms_spin, 1)
        p_meta.addLayout(ctrl_row)
        p_meta.addStretch()
        p_lay.addLayout(p_meta, 1)
        lay.addWidget(preview_card)

        # 2. Speed pills (Slow / Cozy / Normal / Fast)
        speed_row = QHBoxLayout()
        speed_row.setContentsMargins(0, 0, 0, 0)
        speed_row.setSpacing(5)
        speed_row.addWidget(label("Speed:", "fieldLabel"))
        self.speed_buttons: dict[int, QToolButton] = {}
        for title, ms in _SPEED_PRESETS:
            btn = QToolButton()
            btn.setText(title)
            btn.setCheckable(True)
            btn.setStyleSheet(_COMPACT_TOGGLE_CSS)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setToolTip(f"{title} ({ms} ms per frame)")
            btn.setAccessibleName(f"Animation speed {title}")
            btn.clicked.connect(lambda _=False, val=ms: self._set_frame_ms(val))
            self.speed_buttons[ms] = btn
            speed_row.addWidget(btn, 1)
        lay.addLayout(speed_row)

        # 3. Playback mode & Auto-stop
        play_row = QHBoxLayout()
        play_row.setContentsMargins(0, 0, 0, 0)
        play_row.setSpacing(6)
        play_row.addWidget(label("Playback:", "fieldLabel"))
        self.playback_mode_combo = _compact_combo(QComboBox(), 10)
        self.playback_mode_combo.setAccessibleName("Animation playback mode")
        for key, caption in _PLAYBACK_MODES:
            self.playback_mode_combo.addItem(caption, key)
        install_wheel_guard(self.playback_mode_combo)
        self.playback_mode_combo.currentIndexChanged.connect(self._on_playback_mode_changed)
        play_row.addWidget(self.playback_mode_combo, 1)
        lay.addLayout(play_row)

        self.auto_stop_check = QCheckBox("Auto-stop before next walk")
        self.auto_stop_check.setChecked(True)
        self.auto_stop_check.setAccessibleName("Auto-stop animation before next walk")
        lay.addWidget(self.auto_stop_check)

        # 4. Filmstrip with xN repeat steppers
        fs_panel = QFrame()
        fs_panel.setObjectName("panel")
        fs_lay = QVBoxLayout(fs_panel)
        fs_lay.setContentsMargins(8, 6, 8, 6)
        fs_lay.setSpacing(4)

        fs_head = QHBoxLayout()
        fs_head.setContentsMargins(0, 0, 0, 0)
        fs_head.setSpacing(6)
        self.filmstrip_title_label = label("Filmstrip (0 steps)", "fieldLabel")
        fs_head.addWidget(self.filmstrip_title_label, 1)
        self.clear_strip_btn = button("Clear", self._clear_filmstrip)
        self.clear_strip_btn.setStyleSheet(_COMPACT_BTN_CSS)
        self.clear_strip_btn.setAccessibleName("Clear filmstrip")
        fs_head.addWidget(self.clear_strip_btn)
        fs_lay.addLayout(fs_head)

        self.strip_scroll = QScrollArea()
        self.strip_scroll.setWidgetResizable(True)
        self.strip_scroll.setFixedHeight(118)
        self.strip_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.strip_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.strip_host = QWidget()
        self.strip_layout = QHBoxLayout(self.strip_host)
        self.strip_layout.setContentsMargins(2, 2, 2, 2)
        self.strip_layout.setSpacing(4)
        self.strip_scroll.setWidget(self.strip_host)
        fs_lay.addWidget(self.strip_scroll)
        lay.addWidget(fs_panel)

        # 5. Clip Name
        name_row = QHBoxLayout()
        name_row.setContentsMargins(0, 0, 0, 0)
        name_row.setSpacing(6)
        name_row.addWidget(label("Clip name:", "fieldLabel"))
        self.clip_name_edit = QLineEdit()
        self.clip_name_edit.setPlaceholderText("e.g. Golden Goblet Toast")
        self.clip_name_edit.setAccessibleName("Animation clip name")
        name_row.addWidget(self.clip_name_edit, 1)
        lay.addLayout(name_row)

        lay.addStretch()
        return col

    def set_art_brief(self, text: str) -> None:
        cleaned = (text or "").strip()
        self._art_brief = cleaned
        self.art_brief_label.setText(f"AI Art Brief: {cleaned}" if cleaned else "")
        self.art_brief_banner.setVisible(bool(cleaned))

    def art_brief(self) -> str:
        return self._art_brief

    def set_sprite_image(self, image: Image.Image | None, *, sprite_path: Path | str | None = None) -> None:
        self._sprite_image = image.convert("RGBA") if image is not None else None
        if sprite_path is not None:
            self._sprite_path = Path(sprite_path)
        self._refresh_all()

    def load_clip(self, clip: AnimationClip) -> None:
        self._editing_clip_id = clip.id
        self._actor = clip.target_actor or self._actor
        idx = self.actor_combo.findData(self._actor)
        if idx >= 0:
            blocked = self.actor_combo.blockSignals(True)
            self.actor_combo.setCurrentIndex(idx)
            self.actor_combo.blockSignals(blocked)
        self._steps = list(clip.steps)
        self._set_frame_ms(clip.frame_ms)
        mode_idx = self.playback_mode_combo.findData(clip.mode)
        if mode_idx >= 0:
            self.playback_mode_combo.setCurrentIndex(mode_idx)
        self.flip_check.setChecked(bool(clip.flip))
        self.clip_name_edit.setText(clip.name)
        if clip.placeholder_description and not self._art_brief:
            self.set_art_brief(clip.placeholder_description)
        self._refresh_all()

    def load_sprite_action(self, action: SpriteAction) -> None:
        self._actor = action.actor or self._actor
        self.flip_check.setChecked(bool(action.flip))
        self.auto_stop_check.setChecked(bool(action.auto_stop_before_move))
        clip = self._assets.get_clip(action.clip_id) if action.clip_id else None
        if clip is not None:
            self.load_clip(clip)
            return
        if action.mode == "animate" and action.inline_steps:
            self._steps = list(action.inline_steps)
            self._set_frame_ms(action.frame_ms)
            mode_idx = self.playback_mode_combo.findData(action.anim_mode)
            if mode_idx >= 0:
                self.playback_mode_combo.setCurrentIndex(mode_idx)
        elif action.mode == "pose":
            self._selected_frame = max(0, int(action.frame))
            self._steps = [FrameStep(frame=self._selected_frame, repeat=1)]
            self._set_frame_ms(180)
        self._refresh_all()

    def filmstrip_steps(self) -> tuple[FrameStep, ...]:
        return tuple(self._steps)

    def add_filmstrip_frame(self, frame: int, repeat: int = 1) -> None:
        self._steps.append(FrameStep(frame=max(0, int(frame)), repeat=max(1, min(32, int(repeat)))))
        self._rebuild_filmstrip()
        self._restart_preview_timer()
        self._update_summary()

    def build_clip(self) -> AnimationClip:
        name = self.clip_name_edit.text().strip() or "Custom animation"
        steps = tuple(self._steps) if self._steps else (FrameStep(frame=self._selected_frame, repeat=1),)
        mode = cast(AnimMode, str(self.playback_mode_combo.currentData() or "loop"))
        return AnimationClip(
            id=self._editing_clip_id or str(uuid.uuid4()),
            name=name,
            target_actor=self._actor,
            steps=steps,
            frame_ms=self.frame_ms_spin.value(),
            mode=mode,
            flip=self.flip_check.isChecked(),
            placeholder=False,
            placeholder_description="",
        )

    def result_clip(self) -> AnimationClip:
        return self._saved_clip or self.build_clip()

    def result_sprite_action(self, action_id: str = "") -> SpriteAction:
        clip = self.result_clip()
        return SpriteAction(
            id=action_id or str(uuid.uuid4()),
            mode="animate",
            actor=self._actor,
            clip_id=clip.id,
            inline_steps=clip.steps,
            frame_ms=clip.frame_ms,
            anim_mode=clip.mode,
            flip=clip.flip,
            auto_stop_before_move=self.auto_stop_check.isChecked(),
        )

    def apply_requested(self) -> bool:
        return self._apply_requested

    def open_paint_pose_row(self) -> tuple[bytes, int, str] | None:
        if self._sprite_path is not None and self._sprite_path.is_file():
            png_bytes = self._sprite_path.read_bytes()
            document, _restored = open_painting(png_bytes, "sprite", project_root=self._project_root)
        elif self._sprite_image is not None:
            _, _, fw, fh = _sprite_grid_geometry(self._sprite_image)
            document = PixelDocument.from_image(self._sprite_image, frame=(fw, fh), name="Sprite sheet")
        else:
            document = blank_painting("sprite", 64, 128)

        new_row = max(4, document.height // document.frame_size[1])
        target_height = (new_row + 1) * document.frame_size[1]
        if target_height > document.height:
            document.resize_height(target_height)

        dlg = PixelPainterDialog(
            document,
            kind="sprite",
            title=f"Paint Custom Pose Row {new_row + 1}",
            context="4 frames · Idle pose shown as guide",
            save_text="Save pose row",
            max_bytes=MAX_ARTWORK_BYTES,
            focus_row=new_row,
            reference_frame=0,
            art_brief=self._art_brief,
            parent=self,
        )
        accepted = dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_png is not None
        png_bytes_out = dlg.result_png
        dlg.deleteLater()
        if not accepted or png_bytes_out is None:
            return None

        if self._project_root is not None:
            save_layers(self._project_root, document, png_bytes_out)
        if self._sprite_path is not None:
            self._sprite_path.write_bytes(png_bytes_out)
        try:
            with Image.open(io.BytesIO(png_bytes_out)) as im:
                self._sprite_image = im.convert("RGBA")
        except OSError:
            pass
        row_label = self._assets.sprite_row_labels.get(new_row, f"Pose row {new_row + 1}")
        self.spriteSheetUpdated.emit(png_bytes_out, new_row, row_label)
        self._refresh_all()
        return png_bytes_out, new_row, row_label

    def _frame_thumbnail(self, frame_idx: int) -> QPixmap:
        flip = self.flip_check.isChecked()
        if self._actor == "farmer":
            clamped = max(0, min(FARMER_SPRITE_MAX_FRAME, int(frame_idx)))
            img = render_farmer_pose_preview(
                clamped,
                gender=self._farmer_gender,
                game_root=self._game_root,
                flip=flip,
            )
            return _pil_to_pixmap(img)
        if self._sprite_image is not None:
            _, _, fw, fh = _sprite_grid_geometry(self._sprite_image)
            cropped = crop_sprite_frame_index(self._sprite_image, frame_idx, frame_w=fw, frame_h=fh)
            if cropped is not None:
                if flip:
                    cropped = cropped.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                return _pil_to_pixmap(cropped)
        return QPixmap()

    def _refresh_all(self) -> None:
        is_farmer = self._actor == "farmer"
        self.npc_sheet_host.setVisible(not is_farmer)
        self.farmer_shelf_host.setVisible(is_farmer)
        self.draw_pose_row_btn.setVisible(not is_farmer)
        self.label_row_btn.setVisible(not is_farmer)
        self.poses_heading.setText("Curated Farmer poses" if is_farmer else "Custom event poses")
        self._rebuild_outfit_combo()
        if is_farmer:
            self._rebuild_farmer_shelf()
        else:
            self._rebuild_npc_grids()
        self._rebuild_filmstrip()
        self._restart_preview_timer()
        self._update_summary()

    def _rebuild_outfit_combo(self) -> None:
        blocked = self.outfit_combo.blockSignals(True)
        try:
            current_data = self.outfit_combo.currentData()
            self.outfit_combo.clear()
            self.outfit_combo.addItem("Default sprite", None)
            for outfit in self._assets.outfits:
                if outfit.actor_id in (self._actor, "$npc") or self._actor == "$npc":
                    tag = " (needs art)" if outfit.placeholder else ""
                    self.outfit_combo.addItem(f"{outfit.name or outfit.suffix}{tag}", outfit.id)
            self.outfit_combo.addItem("+ Create event outfit…", "__create_outfit__")
            idx = self.outfit_combo.findData(current_data)
            self.outfit_combo.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.outfit_combo.blockSignals(blocked)

    def _rebuild_npc_grids(self) -> None:
        _, total_rows, _, _ = _sprite_grid_geometry(self._sprite_image)
        flip = self.flip_check.isChecked()
        self.custom_grid.set_sheet(
            self._sprite_image,
            row_start=4,
            row_end=max(4, total_rows),
            row_labels=self._assets.sprite_row_labels,
            flip=flip,
        )
        self.custom_grid.set_selected_frame(self._selected_frame)
        self.walk_grid.set_sheet(
            self._sprite_image,
            row_start=0,
            row_end=min(4, total_rows),
            row_labels=self._assets.sprite_row_labels,
            flip=flip,
        )
        self.walk_grid.set_selected_frame(self._selected_frame)

    def _rebuild_farmer_shelf(self) -> None:
        _clear_layout(self.farmer_grid_layout)
        self._farmer_pose_cards.clear()
        cols = 3
        for idx, (frame_idx, caption) in enumerate(sorted(CURATED_FARMER_POSES.items())):
            card = _FarmerPoseCard(frame_idx, caption, self._frame_thumbnail(frame_idx))
            card.setStyleSheet(_FARMER_CARD_CSS)
            card.setChecked(frame_idx == self._selected_frame)
            card.clicked.connect(lambda _=False, f=frame_idx: self._on_farmer_pose_clicked(f))
            self._farmer_pose_cards[frame_idx] = card
            self.farmer_grid_layout.addWidget(card, idx // cols, idx % cols)

    def _rebuild_filmstrip(self) -> None:
        _clear_layout(self.strip_layout)
        self.filmstrip_title_label.setText(f"Filmstrip ({len(self._steps)} steps)")
        if not self._steps:
            self.strip_layout.addWidget(label("Click poses on the left to build a strip.", "hint", True))
            self.mini_preview_label.setPixmap(QPixmap())
            self.mini_preview_label.setText("—")
            self.preview_status_label.setText("No frames yet")
        else:
            total = len(self._steps)
            for idx, step in enumerate(self._steps):
                cell = _StudioFilmstripCell(idx, step, self._frame_thumbnail(step.frame), total)
                cell.repeatChanged.connect(self._on_step_repeat_changed)
                cell.moveLeft.connect(lambda i: self._move_step(i, -1))
                cell.moveRight.connect(lambda i: self._move_step(i, 1))
                cell.removed.connect(self._remove_step)
                self.strip_layout.addWidget(cell)
            self._render_preview_frame()
        self.strip_layout.addStretch()

    def _expanded_frames(self) -> tuple[int, ...]:
        frames = [step.frame for step in self._steps for _ in range(max(1, step.repeat))]
        mode = self.playback_mode_combo.currentData() or "loop"
        if mode == "ping_pong" and len(frames) > 2:
            frames.extend(reversed(frames[1:-1]))
        return tuple(frames)

    def _restart_preview_timer(self) -> None:
        self._preview_idx = 0
        frames = self._expanded_frames()
        if self._playing and len(frames) > 1:
            self._preview_timer.start(max(16, self.frame_ms_spin.value()))
        else:
            self._preview_timer.stop()
        self._render_preview_frame()

    def _tick_preview(self) -> None:
        frames = self._expanded_frames()
        if not frames:
            self._preview_timer.stop()
            return
        self._preview_idx = (self._preview_idx + 1) % len(frames)
        self._render_preview_frame()

    def _render_preview_frame(self) -> None:
        frames = self._expanded_frames()
        if not frames:
            return
        pos = self._preview_idx % len(frames)
        frame_idx = frames[pos]
        thumb = self._frame_thumbnail(frame_idx)
        if not thumb.isNull():
            self.mini_preview_label.setPixmap(
                thumb.scaled(48, 96, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
            )
            self.mini_preview_label.setText("")
        else:
            self.mini_preview_label.setPixmap(QPixmap())
            self.mini_preview_label.setText(f"#{frame_idx}")
        self.preview_status_label.setText(f"Frame {frame_idx} · Step {pos + 1} of {len(frames)}")

    def _update_summary(self) -> None:
        total = len(self._expanded_frames())
        mode_lbl = self.playback_mode_combo.currentText() or "Loop"
        self.summary_label.setText(
            f"{len(self._steps)} cell(s) ({total} frames) · {self.frame_ms_spin.value()} ms · {mode_lbl}"
        )

    def _toggle_play_pause(self) -> None:
        self._playing = not self._playing
        self.play_pause_btn.setText("Pause" if self._playing else "Play")
        self.play_pause_btn.setIcon(event_icon("pause" if self._playing else "play", 12))
        self._restart_preview_timer()

    def _on_actor_changed(self, _idx: int) -> None:
        self._actor = str(self.actor_combo.currentData() or "$npc")
        self._actor_name = self.actor_combo.currentText() or "Character"
        self.setWindowTitle(f"Animation Studio — {self._actor_name}")
        self._refresh_all()

    def _on_outfit_changed(self, _idx: int) -> None:
        data = self.outfit_combo.currentData()
        if data == "__create_outfit__":
            blocked = self.outfit_combo.blockSignals(True)
            self.outfit_combo.setCurrentIndex(0)
            self.outfit_combo.blockSignals(blocked)
            self.createOutfitRequested.emit(self._actor)
            return
        if isinstance(data, str) and self._project_root is not None:
            outfit = self._assets.get_outfit(data)
            if outfit is not None and outfit.sprite_ref:
                path = resolve_event_asset_path(outfit.sprite_ref, self._project_root)
                img = _load_pil_image(path)
                if img is not None:
                    self._sprite_image = img
                    self._rebuild_npc_grids()
                    self._rebuild_filmstrip()
        elif data is None and self._sprite_path is not None:
            img = _load_pil_image(self._sprite_path)
            if img is not None:
                self._sprite_image = img
                self._rebuild_npc_grids()
                self._rebuild_filmstrip()
        self.outfitSelected.emit(data)

    def _on_walk_rows_toggled(self, checked: bool) -> None:
        self.walk_toggle_btn.setText(("▾ " if checked else "▸ ") + "Walk rows (frames 0–15)")
        self.walk_scroll.setVisible(checked)

    def _on_grid_frame_clicked(self, frame_idx: int) -> None:
        self._selected_frame = frame_idx
        self.custom_grid.set_selected_frame(frame_idx)
        self.walk_grid.set_selected_frame(frame_idx)
        self.add_filmstrip_frame(frame_idx, 1)

    def _on_farmer_pose_clicked(self, frame_idx: int) -> None:
        self._selected_frame = frame_idx
        self.farmer_frame_spin.setValue(frame_idx)
        for idx, card in self._farmer_pose_cards.items():
            card.setChecked(idx == frame_idx)
        self.add_filmstrip_frame(frame_idx, 1)

    def _on_add_farmer_spin(self) -> None:
        self.add_filmstrip_frame(self.farmer_frame_spin.value(), 1)

    def _on_flip_toggled(self, _checked: bool) -> None:
        if self._actor == "farmer":
            self._rebuild_farmer_shelf()
        else:
            self._rebuild_npc_grids()
        self._rebuild_filmstrip()

    def _set_frame_ms(self, ms: int) -> None:
        blocked = self.frame_ms_spin.blockSignals(True)
        self.frame_ms_spin.setValue(max(16, min(60000, int(ms))))
        self.frame_ms_spin.blockSignals(blocked)
        for preset_ms, btn in self.speed_buttons.items():
            btn.setChecked(preset_ms == ms)
        if self._preview_timer.isActive():
            self._preview_timer.setInterval(max(16, ms))
        self._update_summary()

    def _on_frame_ms_changed(self, value: int) -> None:
        for preset_ms, btn in self.speed_buttons.items():
            btn.setChecked(preset_ms == value)
        if self._preview_timer.isActive():
            self._preview_timer.setInterval(max(16, value))
        self._update_summary()

    def _on_playback_mode_changed(self, _idx: int) -> None:
        self._restart_preview_timer()
        self._update_summary()

    def _on_step_repeat_changed(self, idx: int, repeat: int) -> None:
        if 0 <= idx < len(self._steps):
            self._steps[idx] = FrameStep(frame=self._steps[idx].frame, repeat=repeat)
            self._restart_preview_timer()
            self._update_summary()

    def _move_step(self, idx: int, delta: int) -> None:
        target = idx + delta
        if 0 <= idx < len(self._steps) and 0 <= target < len(self._steps):
            self._steps[idx], self._steps[target] = self._steps[target], self._steps[idx]
            self._rebuild_filmstrip()
            self._restart_preview_timer()

    def _remove_step(self, idx: int) -> None:
        if 0 <= idx < len(self._steps):
            self._steps.pop(idx)
            self._rebuild_filmstrip()
            self._restart_preview_timer()
            self._update_summary()

    def _clear_filmstrip(self) -> None:
        self._steps.clear()
        self._rebuild_filmstrip()
        self._restart_preview_timer()
        self._update_summary()

    def _on_draw_pose_row(self) -> None:
        self.open_paint_pose_row()

    def _rename_pose_row(self) -> None:
        _, total_rows, _, _ = _sprite_grid_geometry(self._sprite_image)
        row_idx = max(4, self._selected_frame // 4)
        if row_idx >= total_rows:
            row_idx = max(4, total_rows - 1)
        current = self._assets.sprite_row_labels.get(row_idx, "")
        text, ok = QInputDialog.getText(
            self,
            "Label Pose Row",
            f"Friendly name for Row {row_idx + 1} (e.g. Goblet, Guitar):",
            text=current,
        )
        if ok:
            labels = dict(self._assets.sprite_row_labels)
            if text.strip():
                labels[row_idx] = text.strip()[:80]
            else:
                labels.pop(row_idx, None)
            self._assets = EventAssetPack(
                clips=self._assets.clips,
                outfits=self._assets.outfits,
                props=self._assets.props,
                temp_actors=self._assets.temp_actors,
                cutscene_maps=self._assets.cutscene_maps,
                sprite_row_labels=labels,
            )
            self._rebuild_npc_grids()

    def _on_save_only(self) -> None:
        self._apply_requested = False
        self._saved_clip = self.build_clip()
        self.clipSaved.emit(self._saved_clip)
        self.accept()

    def _on_save_and_apply(self) -> None:
        self._apply_requested = True
        self._saved_clip = self.build_clip()
        self.clipSaved.emit(self._saved_clip)
        self.accept()


class EventArtLibraryDialog(QDialog):
    """5-tab 'Art & Clips' hub for Animations, Outfits, Props, Creatures, and Cutscene Sets."""

    openAnimationStudioRequested = Signal(str)
    createOutfitRequested = Signal(str)
    editAssetRequested = Signal(str, str)
    fixAssetRequested = Signal(str, str)
    generateAssetRequested = Signal(str, str)
    deleteAssetRequested = Signal(str, str)
    newAssetRequested = Signal(str)
    assetSelected = Signal(str, str)

    def __init__(
        self,
        assets: EventAssetPack | None = None,
        *,
        character: dict[str, Any] | None = None,
        artwork: dict[str, Any] | None = None,
        sprite_image: Image.Image | None = None,
        project_root: Path | str | None = None,
        artwork_enabled: bool = False,
        initial_tab: str = "clip",
        selected_asset_id: str | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._assets = assets or EventAssetPack()
        self._character = character or {}
        self._artwork = artwork or {}
        self._sprite_image = sprite_image.convert("RGBA") if sprite_image is not None else None
        self._project_root = Path(project_root) if project_root else None
        self._artwork_enabled = bool(artwork_enabled)
        self._selected_asset_id: str | None = selected_asset_id
        self._tab_indices: dict[str, int] = {}
        self._tab_grids: dict[str, QGridLayout] = {}
        self._tab_new_buttons: dict[str, QPushButton] = {}
        self._cards_by_kind: dict[str, list[QFrame]] = {k: [] for k, _, _, _ in _LIBRARY_TABS}

        self.setWindowTitle("Event Art & Clips — MEETC#TE")
        self.setMinimumSize(740, 520)
        self.resize(820, 560)
        self._build_ui()
        self._refresh_all_tabs()
        self.focus_asset(initial_tab, selected_asset_id)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        head_icon = QLabel()
        head_icon.setFixedSize(18, 18)
        head_icon.setPixmap(event_icon_pixmap("palette", 18))
        head.addWidget(head_icon)
        head.addWidget(label("Event Art & Clips", "sectionTitle"))
        self.placeholder_summary = label("", "badge")
        self.placeholder_summary.setVisible(False)
        head.addWidget(self.placeholder_summary)
        head.addStretch()
        root.addLayout(head)

        root.addWidget(
            label(
                "All custom animations, event outfits, props, creatures, and private cutscene sets for this character.",
                "muted",
                True,
            )
        )

        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(False)
        self.tabs.setAccessibleName("Event art and clips categories")
        for kind, title, icon_name, new_label in _LIBRARY_TABS:
            page = QWidget()
            pl = QVBoxLayout(page)
            pl.setContentsMargins(8, 8, 8, 8)
            pl.setSpacing(8)

            bar = QHBoxLayout()
            bar.setContentsMargins(0, 0, 0, 0)
            bar.addStretch()
            new_btn = button(new_label, lambda _=False, k=kind: self._on_new_clicked(k), "primary")
            new_btn.setIcon(event_icon("plus", 13, tone="light"))
            new_btn.setIconSize(QSize(13, 13))
            new_btn.setAccessibleName(new_label)
            self._tab_new_buttons[kind] = new_btn
            bar.addWidget(new_btn)
            pl.addLayout(bar)

            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            grid_host = QWidget()
            grid = QGridLayout(grid_host)
            grid.setContentsMargins(2, 2, 2, 2)
            grid.setSpacing(8)
            grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            scroll.setWidget(grid_host)
            pl.addWidget(scroll, 1)

            idx = self.tabs.addTab(page, event_icon(icon_name, 14), title)
            self._tab_indices[kind] = idx
            self._tab_grids[kind] = grid

        root.addWidget(self.tabs, 1)

        footer = QHBoxLayout()
        footer.addStretch()
        self.close_btn = button("Done", self.accept, "primary")
        self.close_btn.setAccessibleName("Close Art and Clips library")
        footer.addWidget(self.close_btn)
        root.addLayout(footer)

    def set_assets(
        self,
        assets: EventAssetPack,
        *,
        artwork: dict[str, Any] | None = None,
        sprite_image: Image.Image | None = None,
        project_root: Path | str | None = None,
        artwork_enabled: bool | None = None,
    ) -> None:
        self._assets = assets
        if artwork is not None:
            self._artwork = artwork
        if sprite_image is not None:
            self._sprite_image = sprite_image.convert("RGBA")
        if project_root is not None:
            self._project_root = Path(project_root)
        if artwork_enabled is not None:
            self._artwork_enabled = bool(artwork_enabled)
        self._refresh_all_tabs()

    def focus_asset(self, kind: str, asset_id: str | None = None) -> None:
        normalized = (kind or "clip").strip().lower()
        if normalized in self._tab_indices:
            self.tabs.setCurrentIndex(self._tab_indices[normalized])
        self._selected_asset_id = asset_id
        self._refresh_all_tabs()

    def active_tab_kind(self) -> str:
        cur = self.tabs.currentIndex()
        for kind, idx in self._tab_indices.items():
            if idx == cur:
                return kind
        return "clip"

    def cards_for_kind(self, kind: str) -> list[QFrame]:
        return list(self._cards_by_kind.get(kind, ()))

    def new_button_for_kind(self, kind: str) -> QPushButton | None:
        return self._tab_new_buttons.get(kind)

    def _on_new_clicked(self, kind: str) -> None:
        self.newAssetRequested.emit(kind)
        if kind == "clip":
            self.openAnimationStudioRequested.emit("")
        elif kind == "outfit":
            self.createOutfitRequested.emit("$npc")

    def _refresh_all_tabs(self) -> None:
        placeholders = self._assets.placeholders()
        if placeholders:
            noun = "placeholder" if len(placeholders) == 1 else "placeholders"
            self.placeholder_summary.setText(f"{len(placeholders)} {noun} need art")
            self.placeholder_summary.setStyleSheet(
                f"background: {COLORS['gold_soft']}; color: {COLORS['gold_ink']}; "
                f"border: 1px solid {COLORS['gold']}; border-radius: 4px; padding: 2px 8px; font-size: 11px; font-weight: 600;"
            )
            self.placeholder_summary.setVisible(True)
        else:
            self.placeholder_summary.setVisible(False)

        self._populate_clips_tab()
        self._populate_outfits_tab()
        self._populate_props_tab()
        self._populate_creatures_tab()
        self._populate_maps_tab()

    def _make_asset_card(
        self,
        *,
        kind: str,
        asset_id: str,
        title: str,
        subtitle: str,
        thumb: QPixmap,
        fallback_icon: str,
        placeholder: bool = False,
        placeholder_description: str = "",
        fix_label: str = "Paint…",
        supports_ai_gen: bool = False,
        read_only: bool = False,
        read_only_badge: str = "",
    ) -> QFrame:
        selected = bool(self._selected_asset_id and self._selected_asset_id == asset_id)
        card = QFrame()
        card.setObjectName("assetLibraryCard")
        card.setProperty("asset_kind", kind)
        card.setProperty("asset_id", asset_id)
        card.setProperty("placeholder", bool(placeholder))
        bg = COLORS["gold_soft"] if placeholder else (COLORS["selected"] if selected else COLORS["paper"])
        border = COLORS["gold"] if placeholder else (COLORS["accent"] if selected else COLORS["rule"])
        border_w = "1.5px" if (placeholder or selected) else "1px"
        card.setStyleSheet(
            f"QFrame#assetLibraryCard {{ background: {bg}; border: {border_w} solid {border}; border-radius: 7px; }}"
            "QFrame#assetLibraryCard QLabel { background: transparent; }"
        )
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        outer = QVBoxLayout(card)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(10)

        thumb_lbl = QLabel()
        thumb_lbl.setFixedSize(48, 56)
        thumb_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        thumb_lbl.setStyleSheet(
            f"background: {COLORS['highlight']}; border: 1px solid {COLORS['rule']}; border-radius: 4px;"
        )
        if not thumb.isNull():
            thumb_lbl.setPixmap(
                thumb.scaled(42, 50, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
            )
        else:
            thumb_lbl.setPixmap(event_icon_pixmap(fallback_icon, 22, tone="warning" if placeholder else "default"))
        top.addWidget(thumb_lbl, 0, Qt.AlignmentFlag.AlignTop)

        info = QVBoxLayout()
        info.setContentsMargins(0, 0, 0, 0)
        info.setSpacing(3)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(5)
        title_lbl = label(title or "Untitled", "fieldLabel", True)
        title_row.addWidget(title_lbl, 1)
        if placeholder:
            badge = QLabel("Needs art")
            badge.setStyleSheet(
                f"background: {COLORS['paper']}; color: {COLORS['gold_ink']}; "
                f"border: 1px solid {COLORS['gold']}; border-radius: 3px; padding: 1px 5px; font-size: 10px; font-weight: 700;"
            )
            title_row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        elif read_only_badge:
            badge = QLabel(read_only_badge)
            badge.setStyleSheet(
                f"background: {COLORS['highlight']}; color: {COLORS['muted']}; "
                f"border: 1px solid {COLORS['rule']}; border-radius: 3px; padding: 1px 5px; font-size: 10px; font-weight: 600;"
            )
            title_row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        info.addLayout(title_row)

        info.addWidget(label(subtitle, "hint", True))
        if placeholder and placeholder_description:
            brief = label(f"Brief: {placeholder_description}", "muted", True)
            brief.setStyleSheet(f"color: {COLORS['gold_ink']}; font-size: 11px;")
            info.addWidget(brief)
        top.addLayout(info, 1)
        outer.addLayout(top)

        if not read_only:
            actions = QHBoxLayout()
            actions.setContentsMargins(0, 0, 0, 0)
            actions.setSpacing(5)

            if placeholder:
                fix_btn = button(fix_label, lambda _=False, k=kind, aid=asset_id: self.fixAssetRequested.emit(k, aid), "primary")
                fix_btn.setStyleSheet(
                    f"QPushButton {{ border-image: none; background: {COLORS['primary']}; "
                    f"border: 1px solid {COLORS['primary_border']}; border-radius: 4px; "
                    f"padding: 3px 8px; min-height: 22px; color: {COLORS['primary_text']}; font-size: 11px; font-weight: 600; }}"
                )
                fix_btn.setAccessibleName(f"{fix_label} {title}")
                actions.addWidget(fix_btn)
            else:
                edit_lbl = "Edit in Studio" if kind == "clip" else "Edit"
                edit_btn = button(edit_lbl, lambda _=False, k=kind, aid=asset_id: self._emit_edit(k, aid))
                edit_btn.setStyleSheet(_COMPACT_BTN_CSS)
                edit_btn.setAccessibleName(f"{edit_lbl} {title}")
                actions.addWidget(edit_btn)

            if supports_ai_gen and self._artwork_enabled:
                gen_btn = button(
                    "Generate with AI",
                    lambda _=False, k=kind, aid=asset_id: self.generateAssetRequested.emit(k, aid),
                )
                gen_btn.setIcon(event_icon("sparkle", 12))
                gen_btn.setIconSize(QSize(12, 12))
                gen_btn.setStyleSheet(_COMPACT_BTN_CSS)
                gen_btn.setAccessibleName(f"Generate {title} with AI")
                actions.addWidget(gen_btn)

            actions.addStretch()
            del_btn = button("Delete", lambda _=False, k=kind, aid=asset_id: self.deleteAssetRequested.emit(k, aid))
            del_btn.setStyleSheet(_COMPACT_BTN_CSS)
            del_btn.setAccessibleName(f"Delete {title}")
            actions.addWidget(del_btn)
            outer.addLayout(actions)

        return card

    def _emit_edit(self, kind: str, asset_id: str) -> None:
        self.assetSelected.emit(kind, asset_id)
        self.editAssetRequested.emit(kind, asset_id)
        if kind == "clip":
            self.openAnimationStudioRequested.emit(asset_id)

    def _place_cards(self, kind: str, cards: list[QFrame], empty_message: str) -> None:
        grid = self._tab_grids[kind]
        _clear_layout(grid)
        self._cards_by_kind[kind] = list(cards)
        if not cards:
            grid.addWidget(label(empty_message, "muted", True), 0, 0, 1, 2)
            return
        cols = 2
        for idx, card in enumerate(cards):
            grid.addWidget(card, idx // cols, idx % cols, Qt.AlignmentFlag.AlignTop)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

    def _populate_clips_tab(self) -> None:
        cards: list[QFrame] = []
        for clip in self._assets.clips:
            first_frame = clip.steps[0].frame if clip.steps else 0
            thumb = (
                _pil_to_pixmap(render_farmer_pose_preview(max(0, min(FARMER_SPRITE_MAX_FRAME, first_frame))))
                if clip.target_actor == "farmer"
                else _sprite_thumb_from_image(self._sprite_image, first_frame)
            )
            frame_count = len(clip.expanded_frames())
            actor_lbl = "Farmer" if clip.target_actor == "farmer" else (
                str(self._character.get("name") or "Character") if clip.target_actor == "$npc" else clip.target_actor
            )
            sub = f"{actor_lbl} · {frame_count} frames · {clip.frame_ms} ms · {clip.mode}"
            cards.append(
                self._make_asset_card(
                    kind="clip",
                    asset_id=clip.id,
                    title=clip.name or "Untitled animation",
                    subtitle=sub,
                    thumb=thumb,
                    fallback_icon="pose",
                    placeholder=clip.placeholder,
                    placeholder_description=clip.placeholder_description,
                    fix_label="Paint…",
                    supports_ai_gen=False,
                )
            )
        self._place_cards(
            "clip",
            cards,
            "No custom animations yet. Click New animation… to open Animation Studio.",
        )

    def _populate_outfits_tab(self) -> None:
        cards: list[QFrame] = []
        for outfit in self._assets.outfits:
            thumb = QPixmap()
            if outfit.sprite_ref and self._project_root is not None:
                path = resolve_event_asset_path(outfit.sprite_ref, self._project_root)
                thumb = _sprite_thumb_from_image(_load_pil_image(path), 0)
            portrait_note = " + portrait" if outfit.portrait_ref else ""
            sub = f"Suffix: {outfit.suffix or 'EventOutfit'}{portrait_note}"
            cards.append(
                self._make_asset_card(
                    kind="outfit",
                    asset_id=outfit.id,
                    title=outfit.name or outfit.suffix or "Event outfit",
                    subtitle=sub,
                    thumb=thumb,
                    fallback_icon="palette",
                    placeholder=outfit.placeholder,
                    placeholder_description=outfit.placeholder_description,
                    fix_label="Paint…",
                    supports_ai_gen=True,
                )
            )

        # Also surface character seasonal/beach outfits from ArtworkPage as read-only synced cards.
        variants = self._artwork.get("variants") if isinstance(self._artwork, dict) else None
        if isinstance(variants, dict):
            for key, caption in APPEARANCE_VARIANTS.items():
                variant = variants.get(key)
                if not isinstance(variant, dict):
                    continue
                if not variant.get("sprite") and not variant.get("portrait"):
                    continue
                thumb = QPixmap()
                if self._project_root is not None:
                    art_doc = {"artwork": self._artwork}
                    proj_file = self._project_root / PROJECT_FILENAME
                    sp: Path | None = None
                    try:
                        sp = resolve_artwork(art_doc, proj_file, "sprite", variant=key)
                    except ProjectError:
                        sp = None
                    if sp is not None:
                        thumb = _sprite_thumb_from_image(_load_pil_image(sp), 0)
                    if thumb.isNull():
                        pp: Path | None = None
                        try:
                            pp = resolve_artwork(art_doc, proj_file, "portrait", variant=key)
                        except ProjectError:
                            pp = None
                        if pp is not None:
                            thumb = _portrait_thumb_from_image(_load_pil_image(pp))
                cards.append(
                    self._make_asset_card(
                        kind="outfit",
                        asset_id=f"artwork_variant:{key}",
                        title=f"{caption} outfit",
                        subtitle="Synced from Character Artwork",
                        thumb=thumb,
                        fallback_icon="palette",
                        read_only=True,
                        read_only_badge="Character art",
                    )
                )

        self._place_cards(
            "outfit",
            cards,
            "No event outfits yet. Click New event outfit… to paint over your character's sprite or import a PNG.",
        )

    def _populate_props_tab(self) -> None:
        cards: list[QFrame] = []
        for prop in self._assets.props:
            thumb = QPixmap()
            if prop.texture_ref and self._project_root is not None:
                path = resolve_event_asset_path(prop.texture_ref, self._project_root)
                img = _load_pil_image(path)
                if img is not None:
                    crop_w = min(img.width, max(1, prop.frame_width))
                    crop_h = min(img.height, max(1, prop.frame_height))
                    thumb = _pil_to_pixmap(img.crop((0, 0, crop_w, crop_h)))
            anim = f"{prop.frame_count}f" if prop.frame_count > 1 else "still"
            sub = f"{prop.frame_width}×{prop.frame_height} · {anim} · {prop.scale}×"
            cards.append(
                self._make_asset_card(
                    kind="prop",
                    asset_id=prop.id,
                    title=prop.name or prop.slug,
                    subtitle=sub,
                    thumb=thumb,
                    fallback_icon="prop",
                    placeholder=prop.placeholder,
                    placeholder_description=prop.placeholder_description,
                    fix_label="Paint…",
                    supports_ai_gen=True,
                )
            )
        self._place_cards(
            "prop",
            cards,
            "No custom props or effects yet. Click New prop or effect… to draw or import one.",
        )

    def _populate_creatures_tab(self) -> None:
        cards: list[QFrame] = []
        for ta in self._assets.temp_actors:
            thumb = QPixmap()
            if ta.sprite_ref and self._project_root is not None:
                path = resolve_event_asset_path(ta.sprite_ref, self._project_root)
                img = _load_pil_image(path)
                if img is not None:
                    crop_w = min(img.width, max(1, ta.frame_width))
                    crop_h = min(img.height, max(1, ta.frame_height))
                    thumb = _pil_to_pixmap(img.crop((0, 0, crop_w, crop_h)))
            disp = f" · “{ta.display_name}”" if ta.display_name and ta.display_name != ta.name else ""
            sub = f"{ta.actor_subtype.title()} · {ta.frame_width}×{ta.frame_height}{disp}"
            cards.append(
                self._make_asset_card(
                    kind="temp_actor",
                    asset_id=ta.id,
                    title=ta.name or ta.slug,
                    subtitle=sub,
                    thumb=thumb,
                    fallback_icon="sparkle",
                    placeholder=ta.placeholder,
                    placeholder_description=ta.placeholder_description,
                    fix_label="Paint…",
                    supports_ai_gen=True,
                )
            )
        self._place_cards(
            "temp_actor",
            cards,
            "No custom creatures, vehicles, or cameos yet. Click New creature or cameo… to add one.",
        )

    def _populate_maps_tab(self) -> None:
        cards: list[QFrame] = []
        for cm in self._assets.cutscene_maps:
            env = "Outdoor" if cm.is_outdoors else "Indoor"
            sub = f"{env} · {cm.width}×{cm.height} tiles · {cm.source_kind.replace('_', ' ')}"
            cards.append(
                self._make_asset_card(
                    kind="cutscene_map",
                    asset_id=cm.id,
                    title=cm.name or cm.slug,
                    subtitle=sub,
                    thumb=QPixmap(),
                    fallback_icon="scene",
                    placeholder=cm.placeholder,
                    placeholder_description=cm.placeholder_description,
                    fix_label="Build set…",
                    supports_ai_gen=False,
                )
            )
        self._place_cards(
            "cutscene_map",
            cards,
            "No private cutscene sets yet. Click Build private set… to paint a custom set or import a Tiled map.",
        )
