"""Visual Pose & Animation Picker for the Heart Events Studio.

Supports all 4 SpriteAction modes (pose, animate, kiss_frame, stop with end_frame),
NPC multi-row sprite lightboxes (collapsible walk rows 0–15 + expanded custom pose
rows 16+ with labels), a curated Farmer Poses shelf (0..125), a horizontal
Filmstrip Builder with per-frame ×N repeat steppers, live QTimer preview, reusable
clip saving, 1-click Kiss Moment preset, Event Outfit switching, + Draw New Pose
Row launching PixelPainterDialog(focus_row=..., reference_frame=0), and an
instant/smooth sub-tile Lean-In / Offset helper.
"""
from __future__ import annotations

from pathlib import Path
from typing import cast
import uuid

from PIL import Image
from PySide6.QtCore import QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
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
)
from meetcute_core.game_scene_assets import render_farmer_pose_preview
from meetcute_core.pixel_layers import blank_painting, open_painting, save_layers
from meetcute_core.scene_preview import crop_sprite_frame_index
from meetcute_core.story import (
    ActorMotion,
    CURATED_FARMER_POSES,
    FARMER_SPRITE_MAX_FRAME,
    SpriteAction,
    new_kiss_beat,
)
from ..pixel_painter import PixelPainterDialog
from ..schedule_time import install_wheel_guard
from ..skin import COLORS
from ..widgets import button, label
from .icons import event_icon, event_icon_pixmap

_SPEED_PRESETS = (
    ("Slow", 300),
    ("Cozy", 180),
    ("Normal", 120),
    ("Fast", 80),
)

_PLAYBACK_MODES = (
    ("loop", "Loop until stopped"),
    ("once", "Play once"),
    ("hold_last", "Hold last frame"),
    ("ping_pong", "Back and forth"),
)

_SLIDE_DIRECTIONS = (
    ("left", "Lean left"),
    ("right", "Lean right"),
    ("up", "Lean up"),
    ("down", "Lean down"),
    ("custom", "Custom X / Y"),
)

_SLIDE_PACES = (
    ("Gentle (80ms)", 80),
    ("Smooth (50ms)", 50),
    ("Quick (30ms)", 30),
)

_FILMSTRIP_ICON_CSS = (
    f"QToolButton {{ border-image: none; padding: 0px; min-height: 0px; min-width: 0px; "
    f"background: {COLORS['paper']}; border: 1px solid {COLORS['cedar_button']}; "
    f"border-radius: 3px; color: {COLORS['text']}; font-size: 11px; font-weight: 700; }}"
    f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
    f"QToolButton:disabled {{ background: {COLORS['page']}; border-color: {COLORS['rule']}; color: {COLORS['disabled']}; }}"
)

_SEGMENTED_TOGGLE_CSS = (
    f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
    f"border: 1px solid {COLORS['rule']}; border-radius: 6px; "
    f"padding: 5px 8px; min-height: 26px; color: {COLORS['muted']}; font-size: 12px; font-weight: 600; }}"
    f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['rule_strong']}; color: {COLORS['text']}; }}"
    f"QToolButton:checked {{ background: {COLORS['gold_soft']}; border: 1.5px solid {COLORS['cedar_dark']}; color: {COLORS['text']}; font-weight: 700; }}"
)

_DRAWER_TOGGLE_CSS = (
    f"QToolButton {{ border-image: none; background: {COLORS['highlight']}; "
    f"border: 1px solid {COLORS['rule']}; border-radius: 6px; "
    f"padding: 5px 9px; min-height: 24px; color: {COLORS['muted']}; "
    f"font-size: 12px; font-weight: 600; text-align: left; }}"
    f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['rule_strong']}; color: {COLORS['text']}; }}"
    f"QToolButton:checked {{ background: {COLORS['paper']}; border-color: {COLORS['cedar_button']}; color: {COLORS['text']}; }}"
)

_COMPACT_TOGGLE_CSS = (
    f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
    f"border: 1px solid {COLORS['cedar_button']}; border-radius: 4px; "
    f"padding: 3px 6px; min-height: 22px; color: {COLORS['text']}; font-size: 12px; font-weight: 500; }}"
    f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
    f"QToolButton:checked {{ background: {COLORS['gold_soft']}; border-color: {COLORS['gold']}; font-weight: 600; }}"
)

_COMPACT_BTN_CSS = (
    f"QPushButton {{ border-image: none; background: {COLORS['paper']}; "
    f"border: 1px solid {COLORS['cedar_button']}; border-radius: 4px; "
    f"padding: 3px 8px; min-height: 24px; color: {COLORS['text']}; font-size: 12px; font-weight: 600; }}"
    f"QPushButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
)

_CLIP_CARD_CSS = (
    f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
    f"border: 1px solid {COLORS['cedar_button']}; border-radius: 5px; "
    f"padding: 0px; min-height: 0px; color: {COLORS['text']}; }}"
    f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
    f"QToolButton:pressed {{ background: {COLORS['pressed']}; border-color: {COLORS['wood_outer']}; }}"
    f'QToolButton[active="true"] {{ background: {COLORS["gold_soft"]}; border: 1.5px solid {COLORS["gold"]}; }}'
)

_FARMER_CARD_CSS = (
    f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
    f"border: 1px solid {COLORS['cedar_button']}; border-radius: 4px; "
    f"padding: 4px 3px; min-height: 76px; color: {COLORS['text']}; font-size: 11px; font-weight: 500; }}"
    f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
    f"QToolButton:checked {{ background: {COLORS['gold_soft']}; border-color: {COLORS['gold']}; font-weight: 600; }}"
)


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()


def _compact_combo(combo: QComboBox, min_chars: int = 6) -> QComboBox:
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(min_chars)
    combo.setMinimumWidth(0)
    combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    return combo


def _pil_to_pixmap(image: Image.Image | None) -> QPixmap:
    if image is None:
        return QPixmap()
    rgba = image.convert("RGBA")
    raw = rgba.tobytes("raw", "RGBA")
    qimg = QImage(raw, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888).copy()
    return QPixmap.fromImage(qimg)


def _sprite_grid_geometry(image: Image.Image | None) -> tuple[int, int, int, int]:
    """Return (columns, rows, frame_w, frame_h) for a 4-column Stardew sprite sheet."""
    if image is None or image.width < 4 or image.height < 8:
        return (4, 4, 16, 32)
    if image.width >= 64 and image.width % 4 == 0:
        fw = image.width // 4
        fh = fw * 2
        if image.height >= fh:
            return (4, max(1, image.height // fh), fw, fh)
    return (4, max(1, image.height // 32), max(1, image.width // 4), 32)


class _SpriteLightboxGrid(QWidget):
    """Clickable & hoverable row-sliced 4-column sprite sheet lightbox."""

    frameClicked = Signal(int)
    frameHovered = Signal(int)
    hoverLeft = Signal()

    CELL_SCALE = 2

    def __init__(self, row_start: int, row_end: int, parent=None):
        super().__init__(parent)
        self.row_start = row_start
        self.row_end = row_end
        self._sheet: Image.Image | None = None
        self._pixmaps: dict[int, QPixmap] = {}
        self._columns = 4
        self._frame_w = 16
        self._frame_h = 32
        self._selected_frame: int | None = None
        self._hovered_frame: int | None = None
        self._row_labels: dict[int, str] = {}
        self._flip = False
        self.setMouseTracking(True)
        self.setAccessibleName("Sprite pose grid")
        self._update_size()

    def set_sheet(
        self,
        sheet: Image.Image | None,
        *,
        row_start: int | None = None,
        row_end: int | None = None,
        row_labels: dict[int, str] | None = None,
        flip: bool = False,
    ) -> None:
        self._sheet = sheet
        if row_start is not None:
            self.row_start = row_start
        if row_end is not None:
            self.row_end = row_end
        if row_labels is not None:
            self._row_labels = dict(row_labels)
        self._flip = bool(flip)
        self._columns, total_rows, self._frame_w, self._frame_h = _sprite_grid_geometry(sheet)
        self.row_end = min(self.row_end, total_rows)
        self._pixmaps.clear()
        if sheet is not None:
            for row in range(self.row_start, self.row_end):
                for col in range(self._columns):
                    idx = row * self._columns + col
                    cropped = crop_sprite_frame_index(sheet, idx, frame_w=self._frame_w, frame_h=self._frame_h)
                    if cropped is not None:
                        if self._flip:
                            cropped = cropped.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                        self._pixmaps[idx] = _pil_to_pixmap(cropped)
        self._update_size()
        self.update()

    def set_selected_frame(self, frame: int | None) -> None:
        self._selected_frame = frame
        self.update()

    def _cell_w(self) -> int:
        return max(32, min(48, self._frame_w * self.CELL_SCALE))

    def _cell_h(self) -> int:
        return max(64, min(96, self._frame_h * self.CELL_SCALE))

    def _label_h(self, row: int) -> int:
        return 18 if self.row_start >= 4 else 0

    def _row_top(self, row: int) -> int:
        y = 4
        for r in range(self.row_start, row):
            y += self._label_h(r) + self._cell_h() + 6
        return y

    def _update_size(self) -> None:
        num_rows = max(0, self.row_end - self.row_start)
        total_w = self._columns * self._cell_w() + max(0, self._columns - 1) * 4 + 8
        if num_rows == 0:
            self.setFixedSize(total_w, 28)
            return
        total_h = self._row_top(self.row_end) + 4
        self.setFixedSize(total_w, total_h)

    def _frame_at(self, x: int, y: int) -> int | None:
        cw, ch = self._cell_w(), self._cell_h()
        for row in range(self.row_start, self.row_end):
            top = self._row_top(row) + self._label_h(row)
            if top <= y < top + ch:
                col = (x - 4) // (cw + 4)
                if 0 <= col < self._columns:
                    cx = 4 + col * (cw + 4)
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
        for row in range(self.row_start, self.row_end):
            y_base = self._row_top(row)
            lh = self._label_h(row)
            if lh:
                caption = self._row_labels.get(row, "")
                title = f"Row {row + 1}" + (f" · {caption}" if caption else "")
                painter.setPen(QColor(COLORS["muted"]))
                painter.drawText(QRect(6, y_base, self.width() - 12, lh), Qt.AlignmentFlag.AlignVCenter, title)
            top = y_base + lh
            for col in range(self._columns):
                idx = row * self._columns + col
                rect = QRect(4 + col * (cw + 4), top, cw, ch)
                bg = COLORS["gold_soft"] if idx == self._selected_frame else COLORS["hover"] if idx == self._hovered_frame else COLORS["paper"]
                painter.fillRect(rect, QColor(bg))
                pix = self._pixmaps.get(idx)
                if pix is not None and not pix.isNull():
                    painter.drawPixmap(rect.adjusted(2, 2, -2, -2), pix)
                else:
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

    def mouseMoveEvent(self, event) -> None:
        idx = self._frame_at(int(event.position().x()), int(event.position().y()))
        if idx != self._hovered_frame:
            self._hovered_frame = idx
            if idx is not None:
                self.setToolTip(f"Pose frame {idx}")
                self.frameHovered.emit(idx)
            else:
                self.setToolTip("")
                self.hoverLeft.emit()
            self.update()

    def leaveEvent(self, event) -> None:
        if self._hovered_frame is not None:
            self._hovered_frame = None
            self.hoverLeft.emit()
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        idx = self._frame_at(int(event.position().x()), int(event.position().y()))
        if idx is not None:
            self.frameClicked.emit(idx)


def _fit_two_line_caption(text: str, metrics, max_width: int) -> str:
    """Wrap clip names cleanly onto up to 2 readable lines; elide line 2 only if it truly overflows."""
    cleaned = " ".join(text.split())
    if not cleaned:
        return "Untitled clip"
    if metrics.horizontalAdvance(cleaned) <= max_width:
        return cleaned
    words = cleaned.split(" ")
    if len(words) == 1:
        return metrics.elidedText(cleaned, Qt.TextElideMode.ElideRight, max_width)
    line1_words: list[str] = []
    idx = 0
    while idx < len(words):
        cand = " ".join([*line1_words, words[idx]])
        if line1_words and metrics.horizontalAdvance(cand) > max_width:
            break
        line1_words.append(words[idx])
        idx += 1
    line1 = " ".join(line1_words)
    if metrics.horizontalAdvance(line1) > max_width:
        line1 = metrics.elidedText(line1, Qt.TextElideMode.ElideRight, max_width)
    rest = " ".join(words[idx:])
    if not rest:
        return line1
    if metrics.horizontalAdvance(rest) > max_width:
        rest = metrics.elidedText(rest, Qt.TextElideMode.ElideRight, max_width)
    return f"{line1}\n{rest}"


class _ClipCard(QToolButton):
    """Clickable and hoverable thumbnail card for a saved Animation Clip."""

    hovered = Signal(object)
    hoverLeft = Signal()

    def __init__(self, clip: AnimationClip, thumb: QPixmap, parent=None, *, active: bool = False):
        super().__init__(parent)
        self.clip = clip
        self.setObjectName("clipCard")
        self.setStyleSheet(_CLIP_CARD_CSS)
        self.setProperty("active", bool(active))
        self.setText("")
        self.setFixedSize(118, 82)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        card_lay = QVBoxLayout(self)
        card_lay.setContentsMargins(6, 4, 6, 4)
        card_lay.setSpacing(2)

        self.thumb_label = QLabel()
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_label.setFixedHeight(38)
        self.thumb_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        if not thumb.isNull():
            self.thumb_label.setPixmap(
                thumb.scaled(24, 38, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
            )
        elif clip.placeholder:
            self.thumb_label.setPixmap(event_icon("sparkle", 18).pixmap(18, 18))
        card_lay.addWidget(self.thumb_label)

        title = (clip.name or "Untitled clip").strip()
        self.title_label = QLabel()
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
        self.title_label.setWordWrap(True)
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.title_label.setStyleSheet(
            f"background: transparent; color: {COLORS['text']}; font-size: 11px; font-weight: 600;"
        )
        font = self.title_label.font()
        font.setPixelSize(11)
        font.setBold(True)
        self.title_label.setFont(font)
        self.title_label.setText(_fit_two_line_caption(title, self.title_label.fontMetrics(), 104))
        self.title_label.setFixedHeight(30)
        card_lay.addWidget(self.title_label)

        self.setAccessibleName(f"Saved animation clip {clip.name or clip.id}")
        desc = f"{len(clip.expanded_frames())} frames · {clip.frame_ms}ms · {clip.mode}"
        if clip.placeholder:
            desc += f"\nNeeds art: {clip.placeholder_description or 'Paint frames in Pixel Painter'}"
        self.setToolTip(f"{title}\n{desc}")

    def enterEvent(self, event) -> None:
        self.hovered.emit(self.clip)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.hoverLeft.emit()
        super().leaveEvent(event)


class _FarmerPoseCard(QToolButton):
    """Thumbnail card for one curated Farmer pose frame."""

    hovered = Signal(int)
    hoverLeft = Signal()

    def __init__(self, frame_idx: int, caption: str, thumb: QPixmap, parent=None):
        super().__init__(parent)
        self.frame_idx = frame_idx
        self.setStyleSheet(_FARMER_CARD_CSS)
        self.setCheckable(True)
        self.setText("")

        card_lay = QVBoxLayout(self)
        card_lay.setContentsMargins(6, 5, 6, 5)
        card_lay.setSpacing(3)

        thumb_lbl = QLabel()
        thumb_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        thumb_lbl.setFixedHeight(46)
        thumb_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        if not thumb.isNull():
            thumb_lbl.setPixmap(
                thumb.scaled(24, 46, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
            )
        card_lay.addWidget(thumb_lbl)

        title_lbl = QLabel()
        title_lbl.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
        title_lbl.setWordWrap(True)
        title_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        title_lbl.setStyleSheet(
            f"background: transparent; color: {COLORS['text']}; font-size: 11px; font-weight: 600;"
        )
        font = title_lbl.font()
        font.setPixelSize(11)
        font.setBold(True)
        title_lbl.setFont(font)
        title_lbl.setText(_fit_two_line_caption(caption, title_lbl.fontMetrics(), 108))
        title_lbl.setFixedHeight(28)
        card_lay.addWidget(title_lbl)

        self.setAccessibleName(f"Farmer pose {caption} (frame {frame_idx})")
        self.setToolTip(f"{caption} (pose {frame_idx})")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(86)

    def enterEvent(self, event) -> None:
        self.hovered.emit(self.frame_idx)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.hoverLeft.emit()
        super().leaveEvent(event)


class _FilmstripCell(QFrame):
    """One cell in the horizontal Filmstrip Builder with ×N repeat stepper."""

    repeatChanged = Signal(int, int)
    moveLeft = Signal(int)
    moveRight = Signal(int)
    removed = Signal(int)
    hovered = Signal(int)

    def __init__(self, index: int, step: FrameStep, thumb: QPixmap, total: int, parent=None):
        super().__init__(parent)
        self.index = index
        self.step = step
        self.setObjectName("statTile")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        preview = QLabel()
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setFixedSize(36, 44)
        if not thumb.isNull():
            preview.setPixmap(thumb.scaled(32, 42, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation))
        else:
            preview.setText(f"#{step.frame}")
        preview.setToolTip(f"Pose frame {step.frame}")
        layout.addWidget(preview, 0, Qt.AlignmentFlag.AlignCenter)

        self.repeat_spin = QSpinBox()
        self.repeat_spin.setRange(1, 32)
        self.repeat_spin.setPrefix("×")
        self.repeat_spin.setValue(max(1, min(32, step.repeat)))
        self.repeat_spin.setAccessibleName(f"Hold repeats for frame {step.frame}")
        self.repeat_spin.setToolTip("Repeat this frame N times in a row to hold the pose.")
        install_wheel_guard(self.repeat_spin)
        self.repeat_spin.valueChanged.connect(lambda v, i=index: self.repeatChanged.emit(i, v))
        layout.addWidget(self.repeat_spin)

        nav = QHBoxLayout()
        nav.setContentsMargins(0, 0, 0, 0)
        nav.setSpacing(3)

        self.left_btn = QToolButton()
        self.left_btn.setIcon(event_icon("prev", 12))
        self.left_btn.setIconSize(QSize(12, 12))
        self.left_btn.setStyleSheet(_FILMSTRIP_ICON_CSS)
        self.left_btn.setFixedSize(24, 22)
        self.left_btn.setAccessibleName("Move frame earlier")
        self.left_btn.setEnabled(index > 0)
        self.left_btn.clicked.connect(lambda _=False, i=index: self.moveLeft.emit(i))

        self.right_btn = QToolButton()
        self.right_btn.setIcon(event_icon("next", 12))
        self.right_btn.setIconSize(QSize(12, 12))
        self.right_btn.setStyleSheet(_FILMSTRIP_ICON_CSS)
        self.right_btn.setFixedSize(24, 22)
        self.right_btn.setAccessibleName("Move frame later")
        self.right_btn.setEnabled(index < total - 1)
        self.right_btn.clicked.connect(lambda _=False, i=index: self.moveRight.emit(i))

        self.rm_btn = QToolButton()
        self.rm_btn.setText("×")
        self.rm_btn.setStyleSheet(_FILMSTRIP_ICON_CSS)
        self.rm_btn.setFixedSize(24, 22)
        self.rm_btn.setAccessibleName("Remove frame from clip")
        self.rm_btn.clicked.connect(lambda _=False, i=index: self.removed.emit(i))

        nav.addWidget(self.left_btn)
        nav.addWidget(self.right_btn)
        nav.addWidget(self.rm_btn)
        layout.addLayout(nav)

    def enterEvent(self, event) -> None:
        self.hovered.emit(self.step.frame)
        super().enterEvent(event)


class SpriteFramePicker(QWidget):
    """Visual Pose & Animation Picker for NPCs, Farmer, and Event Outfits."""

    actionApplied = Signal(object)
    actionChanged = Signal(object)
    previewRequested = Signal(object)
    kissMomentRequested = Signal()
    clipSaved = Signal(object)
    outfitSelected = Signal(object)
    paintOutfitRequested = Signal(str)
    drawPoseRowRequested = Signal(int)
    spriteSheetUpdated = Signal(bytes, int, str)
    motionRequested = Signal(object)
    openAnimationStudioRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._actor = "$npc"
        self._assets = EventAssetPack()
        self._sprite_image: Image.Image | None = None
        self._sprite_path: Path | None = None
        self._project_root: Path | None = None
        self._game_root: Path | None = None
        self._farmer_gender = "female"
        self._art_brief = ""

        self._mode = "pose"
        self._selected_frame = 0
        self._selected_clip_id: str | None = None
        self._anim_end_frame = -1
        self._steps: list[FrameStep] = []
        self._preview_idx = 0
        self._loading = False
        self._farmer_pose_cards: dict[int, _FarmerPoseCard] = {}

        self._preview_timer = QTimer(self)
        self._preview_timer.timeout.connect(self._tick_preview)

        self.setAccessibleName("Pose and animation picker")
        self._build_ui()
        self._refresh_all()

    def dispose(self) -> None:
        self._preview_timer.stop()

    def hideEvent(self, event) -> None:
        self._preview_timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self.dispose()
        super().closeEvent(event)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(9)

        self.art_brief_banner = QFrame()
        self.art_brief_banner.setObjectName("artBriefBanner")
        self.art_brief_banner.setStyleSheet(
            f"QFrame#artBriefBanner {{ background: {COLORS['gold_soft']}; "
            f"border: 1px solid {COLORS['gold']}; border-radius: 6px; }}"
            "QFrame#artBriefBanner QLabel { background: transparent; }"
        )
        brief_lay = QHBoxLayout(self.art_brief_banner)
        brief_lay.setContentsMargins(9, 5, 9, 5)
        brief_lay.setSpacing(6)
        brief_icon = QLabel()
        brief_icon.setFixedSize(14, 14)
        brief_icon.setPixmap(event_icon_pixmap("sparkle", 14, tone="warning"))
        brief_lay.addWidget(brief_icon)
        self.art_brief_label = label("", "fieldLabel", True)
        self.art_brief_label.setStyleSheet(f"color: {COLORS['text']}; font-size: 11px;")
        self.art_brief_label.setAccessibleName("AI Art Brief")
        brief_lay.addWidget(self.art_brief_label, 1)
        self.art_brief_banner.setVisible(False)
        root.addWidget(self.art_brief_banner)

        self.mode_bar_widget = QWidget()
        mode_row = QHBoxLayout(self.mode_bar_widget)
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.setSpacing(6)
        self.mode_group = QButtonGroup(self)

        self.static_mode_btn = QToolButton()
        self.static_mode_btn.setText("Single pose")
        self.static_mode_btn.setCheckable(True)
        self.static_mode_btn.setChecked(True)
        self.static_mode_btn.setStyleSheet(_SEGMENTED_TOGGLE_CSS)
        self.static_mode_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.static_mode_btn.setAccessibleName("Single pose mode")
        self.static_mode_btn.clicked.connect(lambda: self.set_mode("pose"))

        self.anim_mode_btn = QToolButton()
        self.anim_mode_btn.setText("Animation clip")
        self.anim_mode_btn.setCheckable(True)
        self.anim_mode_btn.setStyleSheet(_SEGMENTED_TOGGLE_CSS)
        self.anim_mode_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.anim_mode_btn.setAccessibleName("Animation clip mode")
        self.anim_mode_btn.clicked.connect(lambda: self.set_mode("animate"))

        self.mode_group.addButton(self.static_mode_btn)
        self.mode_group.addButton(self.anim_mode_btn)
        mode_row.addWidget(self.static_mode_btn, 1)
        mode_row.addWidget(self.anim_mode_btn, 1)
        root.addWidget(self.mode_bar_widget)

        self.open_studio_btn = button("Open Animation Studio…", self._on_open_animation_studio, "primary")
        self.open_studio_btn.setIcon(event_icon("pose", 14, tone="light"))
        self.open_studio_btn.setIconSize(QSize(14, 14))
        self.open_studio_btn.setAccessibleName("Open Animation Studio")
        self.open_studio_btn.setToolTip(
            "Open the full Animation Studio with sprite sheet grid, live 3x preview, speed controls, and filmstrip."
        )
        root.addWidget(self.open_studio_btn)

        self.outfit_row_widget = QWidget()
        sheet_row = QHBoxLayout(self.outfit_row_widget)
        sheet_row.setContentsMargins(0, 0, 0, 0)
        sheet_row.setSpacing(6)
        sheet_row.addWidget(label("Outfit:", "fieldLabel"))
        self.outfit_combo = _compact_combo(QComboBox(), 10)
        self.outfit_combo.setAccessibleName("Character sprite or event outfit")
        self.outfit_combo.setToolTip("Pick the default sprite or an event outfit for this step.")
        install_wheel_guard(self.outfit_combo)
        self.outfit_combo.currentIndexChanged.connect(self._on_outfit_changed)
        sheet_row.addWidget(self.outfit_combo, 1)
        root.addWidget(self.outfit_row_widget)

        self.npc_lightbox_frame = QFrame()
        self.npc_lightbox_frame.setObjectName("panel")
        npc_box = QVBoxLayout(self.npc_lightbox_frame)
        npc_box.setContentsMargins(9, 9, 9, 9)
        npc_box.setSpacing(7)

        custom_head = QHBoxLayout()
        custom_head.setContentsMargins(0, 0, 0, 0)
        custom_head.setSpacing(6)
        self.custom_poses_label = label("Custom poses", "fieldLabel", True)
        custom_head.addWidget(self.custom_poses_label, 1)

        self.draw_pose_row_btn = button("+ Draw new pose", self._on_draw_pose_row, "primary")
        self.draw_pose_row_btn.setIcon(event_icon("palette", 13, tone="light"))
        self.draw_pose_row_btn.setIconSize(QSize(13, 13))
        self.draw_pose_row_btn.setAccessibleName("Draw New Pose Row")
        self.draw_pose_row_btn.setToolTip("Add a fresh 4-frame row and open Pixel Painter with the idle pose as a guide.")
        custom_head.addWidget(self.draw_pose_row_btn)
        npc_box.addLayout(custom_head)

        self.custom_scroll = QScrollArea()
        self.custom_scroll.setWidgetResizable(False)
        self.custom_scroll.setMinimumHeight(156)
        self.custom_scroll.setMaximumHeight(240)
        self.custom_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.custom_grid = _SpriteLightboxGrid(4, 5)
        self.custom_grid.frameClicked.connect(self._on_grid_frame_clicked)
        self.custom_grid.frameHovered.connect(self._on_frame_hovered)
        self.custom_grid.hoverLeft.connect(self._on_hover_left)
        self.custom_scroll.setWidget(self.custom_grid)
        npc_box.addWidget(self.custom_scroll)

        self.walk_toggle_btn = QToolButton()
        self.walk_toggle_btn.setText("▸ Walk rows (frames 0–15)")
        self.walk_toggle_btn.setCheckable(True)
        self.walk_toggle_btn.setChecked(False)
        self.walk_toggle_btn.setStyleSheet(_COMPACT_TOGGLE_CSS)
        self.walk_toggle_btn.setAccessibleName("Toggle Standard Walk Rows")
        self.walk_toggle_btn.toggled.connect(self._on_walk_rows_toggled)
        npc_box.addWidget(self.walk_toggle_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self.walk_grid = _SpriteLightboxGrid(0, 4)
        self.walk_grid.setVisible(False)
        self.walk_grid.frameClicked.connect(self._on_grid_frame_clicked)
        self.walk_grid.frameHovered.connect(self._on_frame_hovered)
        self.walk_grid.hoverLeft.connect(self._on_hover_left)
        npc_box.addWidget(self.walk_grid, 0, Qt.AlignmentFlag.AlignLeft)
        root.addWidget(self.npc_lightbox_frame)

        self.farmer_shelf_frame = QFrame()
        self.farmer_shelf_frame.setObjectName("panel")
        farmer_box = QVBoxLayout(self.farmer_shelf_frame)
        farmer_box.setContentsMargins(9, 9, 9, 9)
        farmer_box.setSpacing(7)

        farmer_box.addWidget(label("Farmer poses", "fieldLabel"))

        self.farmer_scroll = QScrollArea()
        self.farmer_scroll.setWidgetResizable(True)
        self.farmer_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.farmer_scroll.setMinimumHeight(180)
        self.farmer_scroll.setMaximumHeight(260)
        self.farmer_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.farmer_grid_host = QWidget()
        self.farmer_grid_layout = QGridLayout(self.farmer_grid_host)
        self.farmer_grid_layout.setContentsMargins(2, 2, 2, 2)
        self.farmer_grid_layout.setSpacing(5)
        self.farmer_scroll.setWidget(self.farmer_grid_host)
        farmer_box.addWidget(self.farmer_scroll)
        root.addWidget(self.farmer_shelf_frame)

        self.clips_section = QWidget()
        clips_sec_lay = QVBoxLayout(self.clips_section)
        clips_sec_lay.setContentsMargins(0, 0, 0, 0)
        clips_sec_lay.setSpacing(4)
        self.clips_hint = label("Click to apply · hover to preview on Stage", "hint", True)
        clips_sec_lay.addWidget(label("Saved clips", "eyebrow"))
        clips_sec_lay.addWidget(self.clips_hint)

        self.clips_scroll = QScrollArea()
        self.clips_scroll.setWidgetResizable(True)
        self.clips_scroll.setFixedHeight(102)
        self.clips_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.clips_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.clips_host = QWidget()
        self.clips_layout = QHBoxLayout(self.clips_host)
        self.clips_layout.setContentsMargins(2, 2, 2, 2)
        self.clips_layout.setSpacing(6)
        self.clips_scroll.setWidget(self.clips_host)
        clips_sec_lay.addWidget(self.clips_scroll)
        root.addWidget(self.clips_section)

        self.filmstrip_frame = QFrame()
        self.filmstrip_frame.setObjectName("panel")
        fs_box = QVBoxLayout(self.filmstrip_frame)
        fs_box.setContentsMargins(9, 9, 9, 9)
        fs_box.setSpacing(7)

        fs_head = QHBoxLayout()
        fs_head.setSpacing(6)
        self.filmstrip_title_label = label("Filmstrip", "fieldLabel")
        fs_head.addWidget(self.filmstrip_title_label)
        fs_head.addStretch()
        self.clear_strip_btn = button("Clear", self._clear_filmstrip)
        self.clear_strip_btn.setStyleSheet(_COMPACT_BTN_CSS)
        self.clear_strip_btn.setAccessibleName("Clear filmstrip frames")
        fs_head.addWidget(self.clear_strip_btn)
        fs_box.addLayout(fs_head)

        self.filmstrip_hint_label = label("Click poses above to append frames; adjust ×N to hold.", "hint", True)
        fs_box.addWidget(self.filmstrip_hint_label)

        self.strip_scroll = QScrollArea()
        self.strip_scroll.setWidgetResizable(True)
        self.strip_scroll.setFixedHeight(130)
        self.strip_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.strip_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.strip_host = QWidget()
        self.strip_layout = QHBoxLayout(self.strip_host)
        self.strip_layout.setContentsMargins(2, 2, 2, 2)
        self.strip_layout.setSpacing(6)
        self.strip_scroll.setWidget(self.strip_host)
        fs_box.addWidget(self.strip_scroll)

        preview_card = QFrame()
        preview_card.setObjectName("statTile")
        p_lay = QHBoxLayout(preview_card)
        p_lay.setContentsMargins(8, 6, 8, 6)
        p_lay.setSpacing(8)
        self.mini_preview_label = QLabel("—")
        self.mini_preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.mini_preview_label.setFixedSize(44, 60)
        self.mini_preview_label.setAccessibleName("Animated clip live mini preview")
        p_lay.addWidget(self.mini_preview_label)

        p_meta = QVBoxLayout()
        p_meta.setSpacing(2)
        p_meta.addWidget(label("Live preview", "eyebrow"))
        self.mini_preview_frame_lbl = label("", "hint")
        p_meta.addWidget(self.mini_preview_frame_lbl)
        p_meta.addStretch()
        p_lay.addLayout(p_meta, 1)
        fs_box.addWidget(preview_card)

        self.speed_section = QWidget()
        speed_col = QVBoxLayout(self.speed_section)
        speed_col.setContentsMargins(0, 0, 0, 0)
        speed_col.setSpacing(5)
        speed_col.addWidget(label("Speed", "fieldLabel"))
        speed_row = QHBoxLayout()
        speed_row.setContentsMargins(0, 0, 0, 0)
        speed_row.setSpacing(4)
        self.speed_buttons: dict[int, QToolButton] = {}
        for title, ms in _SPEED_PRESETS:
            btn = QToolButton()
            btn.setText(title)
            btn.setCheckable(True)
            btn.setStyleSheet(_COMPACT_TOGGLE_CSS)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setToolTip(f"{title} ({ms} ms per frame)")
            btn.setAccessibleName(f"Animation speed {title} {ms} milliseconds")
            btn.clicked.connect(lambda _=False, val=ms: self._set_frame_ms(val))
            self.speed_buttons[ms] = btn
            speed_row.addWidget(btn, 1)
        speed_col.addLayout(speed_row)
        fs_box.addWidget(self.speed_section)

        self.playback_row_widget = QWidget()
        play_row = QHBoxLayout(self.playback_row_widget)
        play_row.setContentsMargins(0, 0, 0, 0)
        play_row.setSpacing(6)
        play_row.addWidget(label("Playback:", "fieldLabel"))
        self.playback_mode_combo = _compact_combo(QComboBox(), 10)
        self.playback_mode_combo.setAccessibleName("Animation playback mode")
        for key, text in _PLAYBACK_MODES:
            self.playback_mode_combo.addItem(text, key)
        install_wheel_guard(self.playback_mode_combo)
        self.playback_mode_combo.currentIndexChanged.connect(self._on_playback_mode_changed)
        play_row.addWidget(self.playback_mode_combo, 1)
        fs_box.addWidget(self.playback_row_widget)

        save_row = QHBoxLayout()
        save_row.setContentsMargins(0, 0, 0, 0)
        save_row.setSpacing(6)
        self.clip_name_edit = QLineEdit()
        self.clip_name_edit.setMinimumWidth(0)
        self.clip_name_edit.setPlaceholderText("Save clip name (e.g. Guitar)")
        self.clip_name_edit.setAccessibleName("Reusable animation clip name")
        save_row.addWidget(self.clip_name_edit, 1)

        self.save_clip_btn = button("Save clip", self._on_save_clip)
        self.save_clip_btn.setStyleSheet(_COMPACT_BTN_CSS)
        self.save_clip_btn.setAccessibleName("Save as Reusable Clip")
        save_row.addWidget(self.save_clip_btn)
        fs_box.addLayout(save_row)

        root.addWidget(self.filmstrip_frame)

        self.kiss_btn = button("Insert kiss moment", self._on_kiss_clicked)
        self.kiss_btn.setIcon(event_icon("kiss", 14, tone="accent"))
        self.kiss_btn.setIconSize(QSize(14, 14))
        self.kiss_btn.setFixedHeight(30)
        self.kiss_btn.setStyleSheet(
            f"QPushButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['accent_rule']}; border-radius: 6px; "
            f"padding: 2px 10px; min-height: 0px; color: {COLORS['accent']}; font-size: 12px; font-weight: 600; }}"
            f"QPushButton:hover {{ border-image: none; background: {COLORS['accent_soft']}; border-color: {COLORS['accent']}; }}"
            f"QPushButton:pressed {{ border-image: none; background: {COLORS['pressed']}; }}"
        )
        self.kiss_btn.setAccessibleName("Insert Kiss Moment")
        self.kiss_btn.setToolTip("Insert a ready-to-tweak romantic kiss step with lean-in, kiss pose, heart, and sound.")
        root.addWidget(self.kiss_btn)

        self.more_options_btn = QToolButton()
        self.more_options_btn.setText("▸ More pose options")
        self.more_options_btn.setCheckable(True)
        self.more_options_btn.setChecked(False)
        self.more_options_btn.setStyleSheet(_DRAWER_TOGGLE_CSS)
        self.more_options_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.more_options_btn.setAccessibleName("Toggle more pose options")
        self.more_options_btn.toggled.connect(self._on_more_options_toggled)
        root.addWidget(self.more_options_btn)

        self.more_options_panel = QFrame()
        self.more_options_panel.setObjectName("panel")
        self.more_options_panel.setVisible(False)
        adv_lay = QVBoxLayout(self.more_options_panel)
        adv_lay.setContentsMargins(10, 10, 10, 10)
        adv_lay.setSpacing(8)

        special_row = QHBoxLayout()
        special_row.setContentsMargins(0, 0, 0, 0)
        special_row.setSpacing(6)
        self.kiss_mode_btn = QToolButton()
        self.kiss_mode_btn.setText("Kiss pose")
        self.kiss_mode_btn.setCheckable(True)
        self.kiss_mode_btn.setStyleSheet(_COMPACT_TOGGLE_CSS)
        self.kiss_mode_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.kiss_mode_btn.setAccessibleName("Kiss Pose mode")
        self.kiss_mode_btn.clicked.connect(lambda: self.set_mode("kiss_frame"))

        self.stop_mode_btn = QToolButton()
        self.stop_mode_btn.setText("Stop animation")
        self.stop_mode_btn.setCheckable(True)
        self.stop_mode_btn.setStyleSheet(_COMPACT_TOGGLE_CSS)
        self.stop_mode_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.stop_mode_btn.setAccessibleName("Stop Animation mode")
        self.stop_mode_btn.clicked.connect(lambda: self.set_mode("stop"))

        self.mode_group.addButton(self.kiss_mode_btn)
        self.mode_group.addButton(self.stop_mode_btn)
        special_row.addWidget(self.kiss_mode_btn, 1)
        special_row.addWidget(self.stop_mode_btn, 1)
        adv_lay.addLayout(special_row)

        self.kiss_mode_frame = QFrame()
        self.kiss_mode_frame.setObjectName("statTile")
        self.kiss_mode_frame.setVisible(False)
        kf_lay = QVBoxLayout(self.kiss_mode_frame)
        kf_lay.setContentsMargins(8, 6, 8, 6)
        kf_lay.setSpacing(4)
        kf_lay.addWidget(label("Built-in kiss pose", "fieldLabel"))
        kf_lay.addWidget(
            label(
                "Uses Stardew Valley's character kiss frame (or Farmer pose #101). Toggle Flip horizontally to face left or right.",
                "hint",
                True,
            )
        )
        adv_lay.addWidget(self.kiss_mode_frame)

        self.stop_mode_frame = QFrame()
        self.stop_mode_frame.setObjectName("statTile")
        self.stop_mode_frame.setVisible(False)
        sf_lay = QVBoxLayout(self.stop_mode_frame)
        sf_lay.setContentsMargins(8, 6, 8, 6)
        sf_lay.setSpacing(6)
        sf_lay.addWidget(label("Stop looping animation", "fieldLabel"))
        sf_lay.addWidget(
            label(
                "Stops any active looping animation and optionally lands on a specific end frame.",
                "hint",
                True,
            )
        )
        ef_row = QHBoxLayout()
        ef_row.setSpacing(6)
        ef_row.addWidget(label("End frame:", "muted"))
        self.stop_end_frame_spin = QSpinBox()
        self.stop_end_frame_spin.setRange(-1, 4096)
        self.stop_end_frame_spin.setValue(-1)
        self.stop_end_frame_spin.setSpecialValueText("Keep current (-1)")
        self.stop_end_frame_spin.setAccessibleName("Stop animation end frame")
        install_wheel_guard(self.stop_end_frame_spin)
        self.stop_end_frame_spin.valueChanged.connect(self._on_stop_end_frame_changed)
        ef_row.addWidget(self.stop_end_frame_spin, 1)
        sf_lay.addLayout(ef_row)
        adv_lay.addWidget(self.stop_mode_frame)

        mirror_row = QHBoxLayout()
        mirror_row.setContentsMargins(0, 0, 0, 0)
        mirror_row.setSpacing(6)
        self.flip_check = QCheckBox("Flip horizontally")
        self.flip_check.setAccessibleName("Flip horizontally")
        self.flip_check.setToolTip("Mirror the pose or animation left-to-right.")
        self.flip_check.toggled.connect(self._on_flip_toggled)
        mirror_row.addWidget(self.flip_check, 1)

        self.rename_row_btn = button("Label row…", self._rename_pose_row)
        self.rename_row_btn.setStyleSheet(_COMPACT_BTN_CSS)
        self.rename_row_btn.setAccessibleName("Label a custom pose row")
        self.rename_row_btn.setToolTip("Give a custom pose row a friendly label like 'Guitar' or 'Sitting'.")
        mirror_row.addWidget(self.rename_row_btn)
        adv_lay.addLayout(mirror_row)

        self.farmer_custom_frame_row = QWidget()
        f_spin_row = QHBoxLayout(self.farmer_custom_frame_row)
        f_spin_row.setContentsMargins(0, 0, 0, 0)
        f_spin_row.setSpacing(6)
        f_spin_row.addWidget(label("Custom frame:", "muted"))
        self.farmer_frame_spin = QSpinBox()
        self.farmer_frame_spin.setRange(0, FARMER_SPRITE_MAX_FRAME)
        self.farmer_frame_spin.setAccessibleName("Any Farmer pose frame number (0 to 125)")
        self.farmer_frame_spin.setToolTip("Choose any Farmer sprite pose index from 0 to 125.")
        install_wheel_guard(self.farmer_frame_spin)
        self.farmer_frame_spin.valueChanged.connect(self._on_farmer_spin_changed)
        f_spin_row.addWidget(self.farmer_frame_spin, 1)
        self.farmer_add_spin_btn = button("Add", self._add_farmer_spin_to_strip)
        self.farmer_add_spin_btn.setStyleSheet(_COMPACT_BTN_CSS)
        self.farmer_add_spin_btn.setAccessibleName("Add Farmer pose number to clip")
        f_spin_row.addWidget(self.farmer_add_spin_btn)
        adv_lay.addWidget(self.farmer_custom_frame_row)

        self.anim_advanced_group = QWidget()
        aa_lay = QVBoxLayout(self.anim_advanced_group)
        aa_lay.setContentsMargins(0, 0, 0, 0)
        aa_lay.setSpacing(6)
        ms_row = QHBoxLayout()
        ms_row.setContentsMargins(0, 0, 0, 0)
        ms_row.setSpacing(6)
        ms_row.addWidget(label("Exact frame ms:", "muted"))
        self.frame_ms_spin = QSpinBox()
        self.frame_ms_spin.setRange(16, 60000)
        self.frame_ms_spin.setSingleStep(10)
        self.frame_ms_spin.setSuffix(" ms")
        self.frame_ms_spin.setValue(180)
        self.frame_ms_spin.setMinimumWidth(0)
        self.frame_ms_spin.setAccessibleName("Custom milliseconds per frame")
        install_wheel_guard(self.frame_ms_spin)
        self.frame_ms_spin.valueChanged.connect(self._on_frame_ms_changed)
        ms_row.addWidget(self.frame_ms_spin, 1)
        aa_lay.addLayout(ms_row)

        self.auto_stop_check = QCheckBox("Auto-stop before next walk")
        self.auto_stop_check.setChecked(True)
        self.auto_stop_check.setToolTip("Automatically stop looping before this character walks away so they never freeze.")
        self.auto_stop_check.toggled.connect(self._emit_changed)
        aa_lay.addWidget(self.auto_stop_check)
        adv_lay.addWidget(self.anim_advanced_group)

        off_div = QFrame()
        off_div.setFrameShape(QFrame.Shape.HLine)
        off_div.setFixedHeight(1)
        off_div.setStyleSheet(f"background: {COLORS['rule']}; border: none;")
        adv_lay.addWidget(off_div)

        self.offset_toggle_btn = QToolButton()
        self.offset_toggle_btn.setText("▾ Lean-in && pixel offset")
        self.offset_toggle_btn.setCheckable(True)
        self.offset_toggle_btn.setChecked(True)
        self.offset_toggle_btn.setStyleSheet(_COMPACT_TOGGLE_CSS)
        self.offset_toggle_btn.setAccessibleName("Toggle Lean-In and Sub-Tile Offset Helper")
        self.offset_toggle_btn.toggled.connect(self._on_offset_toggled)
        adv_lay.addWidget(self.offset_toggle_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self.offset_frame = QFrame()
        self.offset_frame.setObjectName("statTile")
        self.offset_frame.setVisible(True)
        off_box = QVBoxLayout(self.offset_frame)
        off_box.setContentsMargins(8, 8, 8, 8)
        off_box.setSpacing(6)

        self.offset_kind_combo = _compact_combo(QComboBox(), 12)
        self.offset_kind_combo.setAccessibleName("Offset type")
        self.offset_kind_combo.addItem("Instant sub-tile offset (seat / boat)", "instant")
        self.offset_kind_combo.addItem("Smooth slide / lean-in", "slide")
        install_wheel_guard(self.offset_kind_combo)
        self.offset_kind_combo.currentIndexChanged.connect(self._refresh_offset_controls)
        off_box.addWidget(self.offset_kind_combo)

        self.slide_dir_row = QWidget()
        sdir_lay = QHBoxLayout(self.slide_dir_row)
        sdir_lay.setContentsMargins(0, 0, 0, 0)
        sdir_lay.setSpacing(4)
        self.slide_dir_combo = _compact_combo(QComboBox(), 8)
        self.slide_dir_combo.setAccessibleName("Slide direction")
        for key, caption in _SLIDE_DIRECTIONS:
            self.slide_dir_combo.addItem(caption, key)
        install_wheel_guard(self.slide_dir_combo)
        self.slide_dir_combo.currentIndexChanged.connect(self._sync_slide_direction)
        sdir_lay.addWidget(self.slide_dir_combo, 1)
        self.slide_dist_spin = QSpinBox()
        self.slide_dist_spin.setRange(1, 800)
        self.slide_dist_spin.setValue(16)
        self.slide_dist_spin.setSuffix(" px")
        self.slide_dist_spin.setAccessibleName("Slide distance in pixels")
        install_wheel_guard(self.slide_dist_spin)
        self.slide_dist_spin.valueChanged.connect(self._sync_slide_direction)
        sdir_lay.addWidget(self.slide_dist_spin)
        off_box.addWidget(self.slide_dir_row)

        xy_row = QHBoxLayout()
        xy_row.setSpacing(4)
        self.offset_dx_spin = QSpinBox()
        self.offset_dx_spin.setRange(-800, 800)
        self.offset_dx_spin.setPrefix("X ")
        self.offset_dx_spin.setSuffix(" px")
        self.offset_dx_spin.setMinimumWidth(56)
        self.offset_dx_spin.setAccessibleName("Horizontal pixel offset")
        install_wheel_guard(self.offset_dx_spin)
        xy_row.addWidget(self.offset_dx_spin, 1)
        self.offset_dy_spin = QSpinBox()
        self.offset_dy_spin.setRange(-800, 800)
        self.offset_dy_spin.setPrefix("Y ")
        self.offset_dy_spin.setSuffix(" px")
        self.offset_dy_spin.setMinimumWidth(56)
        self.offset_dy_spin.setAccessibleName("Vertical pixel offset")
        install_wheel_guard(self.offset_dy_spin)
        xy_row.addWidget(self.offset_dy_spin, 1)
        off_box.addLayout(xy_row)

        self.slide_pace_row = QWidget()
        pace_col = QVBoxLayout(self.slide_pace_row)
        pace_col.setContentsMargins(0, 0, 0, 0)
        pace_col.setSpacing(4)
        pace_top = QHBoxLayout()
        pace_top.setSpacing(4)
        self.slide_steps_spin = QSpinBox()
        self.slide_steps_spin.setRange(2, 32)
        self.slide_steps_spin.setValue(4)
        self.slide_steps_spin.setPrefix("Steps ")
        self.slide_steps_spin.setMinimumWidth(56)
        self.slide_steps_spin.setAccessibleName("Number of smooth slide steps")
        install_wheel_guard(self.slide_steps_spin)
        pace_top.addWidget(self.slide_steps_spin, 1)
        self.slide_step_ms_spin = QSpinBox()
        self.slide_step_ms_spin.setRange(16, 1000)
        self.slide_step_ms_spin.setValue(50)
        self.slide_step_ms_spin.setSuffix(" ms")
        self.slide_step_ms_spin.setMinimumWidth(56)
        self.slide_step_ms_spin.setAccessibleName("Milliseconds per slide step")
        install_wheel_guard(self.slide_step_ms_spin)
        pace_top.addWidget(self.slide_step_ms_spin, 1)
        pace_col.addLayout(pace_top)

        self.slide_pace_combo = _compact_combo(QComboBox(), 10)
        self.slide_pace_combo.setAccessibleName("Smooth slide pace preset")
        for caption, ms in _SLIDE_PACES:
            self.slide_pace_combo.addItem(caption, ms)
        self.slide_pace_combo.setCurrentIndex(1)
        install_wheel_guard(self.slide_pace_combo)
        self.slide_pace_combo.currentIndexChanged.connect(
            lambda _=0: self.slide_step_ms_spin.setValue(int(self.slide_pace_combo.currentData() or 50))
        )
        pace_col.addWidget(self.slide_pace_combo)
        off_box.addWidget(self.slide_pace_row)

        self.apply_offset_btn = button("Apply offset / slide", self._on_apply_offset)
        self.apply_offset_btn.setStyleSheet(_COMPACT_BTN_CSS)
        self.apply_offset_btn.setAccessibleName("Apply Offset or Slide")
        off_box.addWidget(self.apply_offset_btn)
        adv_lay.addWidget(self.offset_frame)

        root.addWidget(self.more_options_panel)

        self.selection_summary = label("Selected: Pose 0", "muted", True)
        root.addWidget(self.selection_summary)
        self.apply_btn = button("Apply to step", self._on_apply, "primary")
        self.apply_btn.setAccessibleName("Apply pose or animation to current step")
        root.addWidget(self.apply_btn)

        self._refresh_offset_controls()
        self._set_frame_ms(180)

    def set_art_brief(self, text: str) -> None:
        cleaned = (text or "").strip()
        self._art_brief = cleaned
        self.art_brief_label.setText(f"AI Art Brief: {cleaned}" if cleaned else "")
        self.art_brief_banner.setVisible(bool(cleaned))

    def art_brief(self) -> str:
        return self._art_brief

    def selected_outfit_id(self) -> str | None:
        data = self.outfit_combo.currentData()
        return data if isinstance(data, str) and data != "__paint_outfit__" else None

    def set_selected_outfit_id(self, outfit_id: str | None) -> None:
        blocked = self.outfit_combo.blockSignals(True)
        try:
            idx = self.outfit_combo.findData(outfit_id)
            self.outfit_combo.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.outfit_combo.blockSignals(blocked)

    def _on_open_animation_studio(self) -> None:
        self.openAnimationStudioRequested.emit(self._actor)

    def is_more_options_expanded(self) -> bool:
        return self.more_options_btn.isChecked()

    def set_more_options_expanded(self, expanded: bool) -> None:
        self.more_options_btn.setChecked(bool(expanded))

    def _on_more_options_toggled(self, checked: bool) -> None:
        self.more_options_btn.setText(("▾ " if checked else "▸ ") + "More pose options")
        self.more_options_panel.setVisible(checked)

    def set_context(
        self,
        actor: str,
        *,
        assets: EventAssetPack | None = None,
        sprite_image: Image.Image | None = None,
        sprite_path: Path | str | None = None,
        project_root: Path | str | None = None,
        game_root: Path | str | None = None,
        farmer_gender: str = "female",
    ) -> None:
        self._actor = str(actor or "$npc")
        if assets is not None:
            self._assets = assets
        if sprite_image is not None:
            self._sprite_image = sprite_image
        elif sprite_path is not None and Path(sprite_path).is_file():
            try:
                with Image.open(sprite_path) as img:
                    self._sprite_image = img.convert("RGBA")
            except OSError:
                self._sprite_image = None
        else:
            self._sprite_image = sprite_image
        self._sprite_path = Path(sprite_path) if sprite_path else None
        self._project_root = Path(project_root) if project_root else None
        self._game_root = Path(game_root) if game_root else None
        self._farmer_gender = farmer_gender if farmer_gender in ("female", "male") else "female"
        self._refresh_all()

    def set_mode(self, mode: str) -> None:
        target = mode if mode in ("pose", "animate", "kiss_frame", "stop") else "pose"
        self._mode = target
        self.static_mode_btn.setChecked(target == "pose")
        self.anim_mode_btn.setChecked(target == "animate")
        self.kiss_mode_btn.setChecked(target == "kiss_frame")
        self.stop_mode_btn.setChecked(target == "stop")
        self._sync_mode_visibility()
        if target == "animate":
            self._restart_preview_timer()
        else:
            self._preview_timer.stop()
        self._update_summary()
        self._emit_changed()

    def mode(self) -> str:
        return self._mode

    def selected_frame(self) -> int:
        return self._selected_frame

    def filmstrip_steps(self) -> tuple[FrameStep, ...]:
        return tuple(self._steps)

    def add_filmstrip_frame(self, frame: int, repeat: int = 1) -> None:
        self._steps.append(FrameStep(frame=max(0, int(frame)), repeat=max(1, min(32, int(repeat)))))
        self._selected_clip_id = None
        self._rebuild_filmstrip()
        self._restart_preview_timer()
        self._update_summary()
        self._emit_changed()

    def load_sprite_action(self, action: SpriteAction) -> None:
        self._loading = True
        try:
            self._actor = action.actor or self._actor
            self.flip_check.setChecked(bool(action.flip))
            self.auto_stop_check.setChecked(bool(action.auto_stop_before_move))
            if action.mode == "animate":
                self._selected_clip_id = action.clip_id
                self._anim_end_frame = int(action.end_frame)
                clip = self._assets.get_clip(action.clip_id) if action.clip_id else None
                if clip is not None:
                    self._steps = list(clip.steps)
                    self._set_frame_ms(clip.frame_ms)
                    self._select_playback_mode(clip.mode)
                    self.clip_name_edit.setText(clip.name)
                else:
                    self._steps = list(action.inline_steps)
                    self._set_frame_ms(action.frame_ms)
                    self._select_playback_mode(action.anim_mode)
                self.set_mode("animate")
            elif action.mode == "kiss_frame":
                self._selected_clip_id = None
                self.set_mode("kiss_frame")
            elif action.mode == "stop":
                self._selected_clip_id = None
                self.stop_end_frame_spin.setValue(int(action.end_frame))
                self.set_mode("stop")
            else:
                self._selected_clip_id = None
                self._selected_frame = max(0, int(action.frame))
                if self._actor == "farmer":
                    self.farmer_frame_spin.setValue(min(FARMER_SPRITE_MAX_FRAME, self._selected_frame))
                self.set_mode("pose")
            self._refresh_all()
        finally:
            self._loading = False

    def current_sprite_action(self, action_id: str = "") -> SpriteAction:
        aid = action_id or str(uuid.uuid4())
        if self._mode == "animate":
            steps = tuple(self._steps) if self._steps else (FrameStep(frame=self._selected_frame, repeat=1),)
            anim_mode = cast(AnimMode, str(self.playback_mode_combo.currentData() or "loop"))
            return SpriteAction(
                id=aid,
                mode="animate",
                actor=self._actor,
                clip_id=self._selected_clip_id,
                inline_steps=steps,
                frame_ms=self.frame_ms_spin.value(),
                anim_mode=anim_mode,
                flip=self.flip_check.isChecked(),
                end_frame=self._anim_end_frame,
                auto_stop_before_move=self.auto_stop_check.isChecked(),
            )
        if self._mode == "kiss_frame":
            return SpriteAction(
                id=aid,
                mode="kiss_frame",
                actor=self._actor,
                flip=self.flip_check.isChecked(),
            )
        if self._mode == "stop":
            return SpriteAction(
                id=aid,
                mode="stop",
                actor=self._actor,
                end_frame=self.stop_end_frame_spin.value(),
            )
        return SpriteAction(
            id=aid,
            mode="pose",
            actor=self._actor,
            frame=self._selected_frame,
            flip=self.flip_check.isChecked(),
        )

    def current_motion_action(self, action_id: str = "") -> ActorMotion:
        aid = action_id or str(uuid.uuid4())
        is_slide = self.offset_kind_combo.currentData() == "slide"
        return ActorMotion(
            id=aid,
            mode="position_offset",
            actor=self._actor,
            dx_px=self.offset_dx_spin.value(),
            dy_px=self.offset_dy_spin.value(),
            smooth_steps=self.slide_steps_spin.value() if is_slide else 1,
            step_ms=self.slide_step_ms_spin.value() if is_slide else 50,
        )

    def build_reusable_clip(self, name: str = "") -> AnimationClip:
        clip_name = (name or self.clip_name_edit.text()).strip() or "New animation clip"
        steps = tuple(self._steps) if self._steps else (FrameStep(frame=self._selected_frame, repeat=1),)
        anim_mode = cast(AnimMode, str(self.playback_mode_combo.currentData() or "loop"))
        return AnimationClip(
            id=str(uuid.uuid4()),
            name=clip_name,
            target_actor=self._actor,
            steps=steps,
            frame_ms=self.frame_ms_spin.value(),
            mode=anim_mode,
            flip=self.flip_check.isChecked(),
        )

    def build_kiss_beat(self):
        npc_actor = "$npc" if self._actor == "farmer" else self._actor
        return new_kiss_beat(npc_actor=npc_actor)

    def open_draw_pose_row_dialog(
        self,
        *,
        parent: QWidget | None = None,
        art_brief: str = "",
    ) -> tuple[bytes, int, str] | None:
        """Append a fresh 4-frame pose row and launch PixelPainterDialog(focus_row=..., reference_frame=0)."""
        if self._sprite_path is not None and self._sprite_path.is_file():
            png_bytes = self._sprite_path.read_bytes()
            document, _restored = open_painting(png_bytes, "sprite", project_root=self._project_root)
        elif self._sprite_image is not None:
            from meetcute_core.pixel_document import PixelDocument
            _, _, fw, fh = _sprite_grid_geometry(self._sprite_image)
            document = PixelDocument.from_image(self._sprite_image, frame=(fw, fh), name="Sprite sheet")
        else:
            document = blank_painting("sprite", 64, 128)

        new_row = max(4, document.height // document.frame_size[1])
        target_height = (new_row + 1) * document.frame_size[1]
        if target_height > document.height:
            document.resize_height(target_height)

        brief = (art_brief or self._art_brief).strip()
        painter_kwargs = dict(
            kind="sprite",
            title=f"Draw Custom Pose Row {new_row + 1}",
            context="4 frames · Idle pose shown as translucent guide",
            save_text="Save pose row",
            max_bytes=MAX_ARTWORK_BYTES,
            focus_row=new_row,
            reference_frame=0,
            parent=parent or self,
        )
        if brief:
            painter_kwargs["art_brief"] = brief
        dialog = PixelPainterDialog(document, **painter_kwargs)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.result_png is None:
            return None
        if self._project_root is not None:
            save_layers(self._project_root, document, dialog.result_png)
        if self._sprite_path is not None:
            self._sprite_path.write_bytes(dialog.result_png)
        row_label = self._assets.sprite_row_labels.get(new_row, f"Pose row {new_row + 1}")
        self.spriteSheetUpdated.emit(dialog.result_png, new_row, row_label)
        return dialog.result_png, new_row, row_label

    def _sync_mode_visibility(self) -> None:
        is_farmer = self._actor == "farmer"
        uses_frames = self._mode in ("pose", "animate")
        is_anim = self._mode == "animate"
        self.kiss_mode_frame.setVisible(self._mode == "kiss_frame")
        self.stop_mode_frame.setVisible(self._mode == "stop")
        self.clips_section.setVisible(is_anim)
        self.npc_lightbox_frame.setVisible(uses_frames and not is_farmer)
        self.farmer_shelf_frame.setVisible(uses_frames and is_farmer)
        self.filmstrip_frame.setVisible(is_anim)
        self.anim_advanced_group.setVisible(is_anim)
        self.farmer_custom_frame_row.setVisible(is_farmer)
        self.farmer_add_spin_btn.setVisible(is_anim)
        self.rename_row_btn.setVisible(not is_farmer)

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
        self._sync_mode_visibility()
        self._rebuild_outfit_combo()
        self._rebuild_clips_shelf()
        if is_farmer:
            self._rebuild_farmer_shelf()
        else:
            self._rebuild_npc_lightbox()
        self._rebuild_filmstrip()
        self._update_summary()

    def _rebuild_outfit_combo(self) -> None:
        blocked = self.outfit_combo.blockSignals(True)
        try:
            current_data = self.outfit_combo.currentData()
            self.outfit_combo.clear()
            self.outfit_combo.addItem("Default sprite", None)
            for outfit in self._assets.outfits:
                if outfit.actor_id in (self._actor, "$npc") or self._actor == "$npc":
                    suffix = " (needs art)" if outfit.placeholder else ""
                    self.outfit_combo.addItem(f"{outfit.name or outfit.suffix}{suffix}", outfit.id)
            self.outfit_combo.addItem("+ Paint outfit…", "__paint_outfit__")
            idx = self.outfit_combo.findData(current_data)
            self.outfit_combo.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.outfit_combo.blockSignals(blocked)

    def _rebuild_clips_shelf(self) -> None:
        _clear_layout(self.clips_layout)
        matching = [
            c for c in self._assets.clips
            if c.target_actor == self._actor or (self._actor != "farmer" and c.target_actor == "$npc")
        ]
        if not matching:
            self.clips_scroll.setFixedHeight(36)
            self.clips_layout.addWidget(label("No saved clips yet — build one in Animation Clip mode.", "hint", True))
        else:
            self.clips_scroll.setFixedHeight(92)
            for clip in matching:
                first_frame = clip.steps[0].frame if clip.steps else 0
                card = _ClipCard(
                    clip,
                    self._frame_thumbnail(first_frame),
                    active=(clip.id == self._selected_clip_id),
                )
                card.clicked.connect(lambda _=False, c=clip: self._apply_saved_clip(c))
                card.hovered.connect(lambda c: self.previewRequested.emit({"kind": "clip", "clip": c}))
                card.hoverLeft.connect(self._on_hover_left)
                self.clips_layout.addWidget(card)
        self.clips_layout.addStretch()

    def _rebuild_npc_lightbox(self) -> None:
        _, total_rows, _, _ = _sprite_grid_geometry(self._sprite_image)
        flip = self.flip_check.isChecked()
        self.walk_grid.set_sheet(
            self._sprite_image,
            row_start=0,
            row_end=min(4, total_rows),
            row_labels=self._assets.sprite_row_labels,
            flip=flip,
        )
        self.walk_grid.set_selected_frame(self._selected_frame)
        self.custom_grid.set_sheet(
            self._sprite_image,
            row_start=4,
            row_end=max(4, total_rows),
            row_labels=self._assets.sprite_row_labels,
            flip=flip,
        )
        self.custom_grid.set_selected_frame(self._selected_frame)

    def _rebuild_farmer_shelf(self) -> None:
        _clear_layout(self.farmer_grid_layout)
        self._farmer_pose_cards.clear()
        cols = 2
        for idx, (frame_idx, caption) in enumerate(sorted(CURATED_FARMER_POSES.items())):
            thumb = self._frame_thumbnail(frame_idx)
            card = _FarmerPoseCard(frame_idx, caption, thumb)
            card.setChecked(frame_idx == self._selected_frame)
            card.clicked.connect(lambda _=False, f=frame_idx: self._on_farmer_pose_clicked(f))
            card.hovered.connect(self._on_frame_hovered)
            card.hoverLeft.connect(self._on_hover_left)
            self._farmer_pose_cards[frame_idx] = card
            self.farmer_grid_layout.addWidget(card, idx // cols, idx % cols)

    def _rebuild_filmstrip(self) -> None:
        _clear_layout(self.strip_layout)
        if not self._steps:
            self.strip_layout.addWidget(label("Click poses above to build a strip.", "hint", True))
            self.mini_preview_label.setPixmap(QPixmap())
            self.mini_preview_label.setText("—")
            self.mini_preview_frame_lbl.setText("")
        else:
            total = len(self._steps)
            for idx, step in enumerate(self._steps):
                cell = _FilmstripCell(idx, step, self._frame_thumbnail(step.frame), total)
                cell.repeatChanged.connect(self._on_step_repeat_changed)
                cell.moveLeft.connect(lambda i: self._move_step(i, -1))
                cell.moveRight.connect(lambda i: self._move_step(i, 1))
                cell.removed.connect(self._remove_step)
                cell.hovered.connect(self._on_frame_hovered)
                self.strip_layout.addWidget(cell)
            self._render_mini_preview_frame()
        self.strip_layout.addStretch()

    def _expanded_preview_frames(self) -> tuple[int, ...]:
        frames = [step.frame for step in self._steps for _ in range(max(1, step.repeat))]
        mode = self.playback_mode_combo.currentData() or "loop"
        if mode == "ping_pong" and len(frames) > 2:
            frames.extend(reversed(frames[1:-1]))
        return tuple(frames)

    def _restart_preview_timer(self) -> None:
        self._preview_idx = 0
        frames = self._expanded_preview_frames()
        if self._mode == "animate" and len(frames) > 1:
            self._preview_timer.start(max(16, self.frame_ms_spin.value()))
        else:
            self._preview_timer.stop()
        self._render_mini_preview_frame()

    def _tick_preview(self) -> None:
        frames = self._expanded_preview_frames()
        if not frames:
            self._preview_timer.stop()
            return
        self._preview_idx = (self._preview_idx + 1) % len(frames)
        self._render_mini_preview_frame()

    def _render_mini_preview_frame(self) -> None:
        frames = self._expanded_preview_frames()
        if not frames:
            return
        frame_idx = frames[self._preview_idx % len(frames)]
        thumb = self._frame_thumbnail(frame_idx)
        if not thumb.isNull():
            self.mini_preview_label.setPixmap(
                thumb.scaled(40, 56, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
            )
            self.mini_preview_label.setText("")
        else:
            self.mini_preview_label.setPixmap(QPixmap())
            self.mini_preview_label.setText(f"#{frame_idx}")
        self.mini_preview_frame_lbl.setText(f"Frame {frame_idx}")

    def _update_summary(self) -> None:
        flip_tag = " · flipped" if self.flip_check.isChecked() else ""
        if self._mode == "animate":
            total_frames = len(self._expanded_preview_frames())
            self.selection_summary.setText(
                f"Clip: {len(self._steps)} cell(s) ({total_frames} frames @ {self.frame_ms_spin.value()}ms{flip_tag})"
            )
        elif self._mode == "kiss_frame":
            self.selection_summary.setText(f"Selected: Kiss Pose{flip_tag}")
        elif self._mode == "stop":
            ef = self.stop_end_frame_spin.value()
            ef_txt = f" (end frame #{ef})" if ef >= 0 else ""
            self.selection_summary.setText(f"Selected: Stop Animation{ef_txt}")
        else:
            if self._actor == "farmer" and self._selected_frame in CURATED_FARMER_POSES:
                pose_desc = f"{CURATED_FARMER_POSES[self._selected_frame]} (#{self._selected_frame})"
            else:
                pose_desc = f"Pose #{self._selected_frame}"
            self.selection_summary.setText(f"Selected: {pose_desc}{flip_tag}")

    def _emit_changed(self) -> None:
        if not self._loading:
            self.actionChanged.emit(self.current_sprite_action())

    def _on_stop_end_frame_changed(self, _value: int) -> None:
        self._update_summary()
        self._emit_changed()

    def _on_walk_rows_toggled(self, checked: bool) -> None:
        self.walk_toggle_btn.setText(("▾ " if checked else "▸ ") + "Walk rows (frames 0–15)")
        self.walk_grid.setVisible(checked)

    def _on_offset_toggled(self, checked: bool) -> None:
        self.offset_toggle_btn.setText(("▾ " if checked else "▸ ") + "Lean-in && pixel offset")
        self.offset_frame.setVisible(checked)

    def _refresh_offset_controls(self) -> None:
        is_slide = self.offset_kind_combo.currentData() == "slide"
        self.slide_dir_row.setVisible(is_slide)
        self.slide_pace_row.setVisible(is_slide)
        if is_slide:
            self._sync_slide_direction()

    def _sync_slide_direction(self) -> None:
        direction = self.slide_dir_combo.currentData()
        dist = self.slide_dist_spin.value()
        if direction == "left":
            self.offset_dx_spin.setValue(-dist)
            self.offset_dy_spin.setValue(0)
        elif direction == "right":
            self.offset_dx_spin.setValue(dist)
            self.offset_dy_spin.setValue(0)
        elif direction == "up":
            self.offset_dx_spin.setValue(0)
            self.offset_dy_spin.setValue(-dist)
        elif direction == "down":
            self.offset_dx_spin.setValue(0)
            self.offset_dy_spin.setValue(dist)

    def _on_grid_frame_clicked(self, frame_idx: int) -> None:
        self._selected_frame = frame_idx
        self.walk_grid.set_selected_frame(frame_idx)
        self.custom_grid.set_selected_frame(frame_idx)
        if self._mode == "animate":
            self.add_filmstrip_frame(frame_idx, 1)
        else:
            self._update_summary()
            self._emit_changed()

    def _on_farmer_pose_clicked(self, frame_idx: int) -> None:
        self._selected_frame = frame_idx
        self.farmer_frame_spin.blockSignals(True)
        self.farmer_frame_spin.setValue(frame_idx)
        self.farmer_frame_spin.blockSignals(False)
        for idx, card in self._farmer_pose_cards.items():
            card.setChecked(idx == frame_idx)
        if self._mode == "animate":
            self.add_filmstrip_frame(frame_idx, 1)
        else:
            self._update_summary()
            self._emit_changed()

    def _on_farmer_spin_changed(self, value: int) -> None:
        self._selected_frame = value
        for idx, card in self._farmer_pose_cards.items():
            card.setChecked(idx == value)
        self._update_summary()
        self._emit_changed()

    def _add_farmer_spin_to_strip(self) -> None:
        self.add_filmstrip_frame(self.farmer_frame_spin.value(), 1)

    def _on_frame_hovered(self, frame_idx: int) -> None:
        self.previewRequested.emit(
            {"kind": "frame", "actor": self._actor, "frame": frame_idx, "flip": self.flip_check.isChecked()}
        )

    def _on_hover_left(self) -> None:
        self.previewRequested.emit({"kind": "clear", "actor": self._actor})

    def _on_flip_toggled(self, _checked: bool) -> None:
        if self._actor == "farmer":
            self._rebuild_farmer_shelf()
        else:
            self._rebuild_npc_lightbox()
        self._rebuild_filmstrip()
        self._update_summary()
        self._emit_changed()

    def _on_outfit_changed(self, _index: int) -> None:
        data = self.outfit_combo.currentData()
        if data == "__paint_outfit__":
            self.outfit_combo.blockSignals(True)
            self.outfit_combo.setCurrentIndex(0)
            self.outfit_combo.blockSignals(False)
            self.paintOutfitRequested.emit(self._actor)
            return
        self.outfitSelected.emit(data)

    def _apply_saved_clip(self, clip: AnimationClip) -> None:
        self._selected_clip_id = clip.id
        self._steps = list(clip.steps)
        self._set_frame_ms(clip.frame_ms)
        self._select_playback_mode(clip.mode)
        self.flip_check.setChecked(bool(clip.flip))
        self.clip_name_edit.setText(clip.name)
        self.set_mode("animate")
        self._rebuild_filmstrip()
        self._restart_preview_timer()
        self.actionApplied.emit(self.current_sprite_action())

    def _set_frame_ms(self, ms: int) -> None:
        self.frame_ms_spin.blockSignals(True)
        self.frame_ms_spin.setValue(max(16, min(60000, int(ms))))
        self.frame_ms_spin.blockSignals(False)
        for preset_ms, btn in self.speed_buttons.items():
            btn.setChecked(preset_ms == ms)
        if self._preview_timer.isActive():
            self._preview_timer.setInterval(max(16, ms))
        self._update_summary()
        self._emit_changed()

    def _on_frame_ms_changed(self, value: int) -> None:
        for preset_ms, btn in self.speed_buttons.items():
            btn.setChecked(preset_ms == value)
        if self._preview_timer.isActive():
            self._preview_timer.setInterval(max(16, value))
        self._update_summary()
        self._emit_changed()

    def _select_playback_mode(self, mode: str) -> None:
        idx = self.playback_mode_combo.findData(mode)
        if idx >= 0:
            self.playback_mode_combo.setCurrentIndex(idx)

    def _on_playback_mode_changed(self, _idx: int) -> None:
        self._restart_preview_timer()
        self._emit_changed()

    def _on_step_repeat_changed(self, idx: int, repeat: int) -> None:
        if 0 <= idx < len(self._steps):
            self._steps[idx] = FrameStep(frame=self._steps[idx].frame, repeat=repeat)
            self._selected_clip_id = None
            self._update_summary()
            self._emit_changed()

    def _move_step(self, idx: int, delta: int) -> None:
        target = idx + delta
        if 0 <= idx < len(self._steps) and 0 <= target < len(self._steps):
            self._steps[idx], self._steps[target] = self._steps[target], self._steps[idx]
            self._selected_clip_id = None
            self._rebuild_filmstrip()
            self._emit_changed()

    def _remove_step(self, idx: int) -> None:
        if 0 <= idx < len(self._steps):
            self._steps.pop(idx)
            self._selected_clip_id = None
            self._rebuild_filmstrip()
            self._restart_preview_timer()
            self._update_summary()
            self._emit_changed()

    def _clear_filmstrip(self) -> None:
        self._steps.clear()
        self._selected_clip_id = None
        self._rebuild_filmstrip()
        self._restart_preview_timer()
        self._update_summary()
        self._emit_changed()

    def _on_save_clip(self) -> None:
        clip = self.build_reusable_clip()
        self._selected_clip_id = clip.id
        self._assets = EventAssetPack(
            clips=(*self._assets.clips, clip),
            outfits=self._assets.outfits,
            props=self._assets.props,
            temp_actors=self._assets.temp_actors,
            cutscene_maps=self._assets.cutscene_maps,
            sprite_row_labels=dict(self._assets.sprite_row_labels),
        )
        self._rebuild_clips_shelf()
        self.clipSaved.emit(clip)

    def _on_kiss_clicked(self) -> None:
        self.kissMomentRequested.emit()

    def _on_draw_pose_row(self) -> None:
        _, total_rows, _, _ = _sprite_grid_geometry(self._sprite_image)
        new_row = max(4, total_rows)
        self.drawPoseRowRequested.emit(new_row)
        if self._sprite_path is not None or self._sprite_image is not None:
            self.open_draw_pose_row_dialog()

    def _rename_pose_row(self) -> None:
        _, total_rows, _, _ = _sprite_grid_geometry(self._sprite_image)
        row_idx = max(4, self._selected_frame // 4)
        if row_idx >= total_rows:
            row_idx = max(4, total_rows - 1)
        current = self._assets.sprite_row_labels.get(row_idx, "")
        text, ok = QInputDialog.getText(
            self,
            "Label Pose Row",
            f"Friendly name for Row {row_idx + 1} (e.g. Guitar, Sitting):",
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
            self._rebuild_npc_lightbox()

    def _on_apply_offset(self) -> None:
        self.motionRequested.emit(self.current_motion_action())

    def _on_apply(self) -> None:
        self.actionApplied.emit(self.current_sprite_action())
