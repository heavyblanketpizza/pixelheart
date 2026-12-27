"""Shared visual sprite animation preview & quick-pose strip widgets for Daily Routine Studio."""
from __future__ import annotations

from collections.abc import Sequence

from PIL import Image
from PySide6.QtCore import QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.event_assets import AnimationClip
from meetcute_core.scene_preview import crop_sprite_frame_index
from ..skin import COLORS
from ..widgets import label


def pil_to_pixmap(image: Image.Image | None) -> QPixmap:
    if image is None:
        return QPixmap()
    rgba = image.convert("RGBA")
    raw = rgba.tobytes("raw", "RGBA")
    qimg = QImage(raw, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888).copy()
    return QPixmap.fromImage(qimg)


def sprite_sheet_grid(sheet: Image.Image | None) -> tuple[int, int, int, int]:
    """Return ``(cols, rows, frame_w, frame_h)`` for a 4-column Stardew sprite sheet."""
    if sheet is None or sheet.width < 16 or sheet.height < 32:
        return (4, 0, 16, 32)
    if sheet.width >= 64 and sheet.width % 4 == 0:
        fw = sheet.width // 4
        fh = fw * 2
        if sheet.height >= fh:
            return (4, sheet.height // fh, fw, fh)
    return (4, sheet.height // 32, max(1, sheet.width // 4), 32)


class AnimatedSpritePreview(QFrame):
    """Crisp nearest-neighbor live pixel preview of a pose or 3-phase animation clip."""

    def __init__(self, parent: QWidget | None = None, *, width_px: int = 76, height_px: int = 92):
        super().__init__(parent)
        self.setObjectName("spriteMiniStage")
        self.setFixedSize(width_px, height_px)
        self.setStyleSheet(
            f"QFrame#spriteMiniStage {{ background: {COLORS['stage_floor']}; "
            f"border: 1.5px solid {COLORS['cedar_button']}; border-radius: 6px; }}"
        )
        self._sheet: Image.Image | None = None
        self._frames: tuple[int, ...] = (0,)
        self._phases: tuple[str, ...] = ("loop",)
        self._cursor: int = 0
        self._flip: bool = False
        self._frame_ms: int = 160
        self._laying_down: bool = False
        self._extend: tuple[int, int] = (0, 0)
        self._pix_cache: dict[tuple[int, bool, int, int], QPixmap] = {}

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def set_sprite_sheet(self, sheet: Image.Image | None) -> None:
        self._sheet = sheet
        self._pix_cache.clear()
        self.update()

    def set_clip(self, clip: AnimationClip | None, *, fallback_frame: int = 0) -> None:
        if clip is None:
            self.set_sequence((fallback_frame,), frame_ms=180, flip=False)
            return
        intro = clip.expanded_intro_frames()
        loop = clip.expanded_frames()
        outro = clip.expanded_outro_frames()
        seq = (*intro, *loop, *outro) or (fallback_frame,)
        phases = (*(("intro",) * len(intro)), *(("loop",) * len(loop)), *(("outro",) * len(outro))) or ("loop",)
        self.set_sequence(
            seq,
            phases=phases,
            frame_ms=110 if clip.schedule_animation_key else clip.frame_ms,
            flip=clip.flip,
            laying_down=clip.laying_down,
            extend_source_rect=clip.extend_source_rect,
        )

    def set_sequence(
        self,
        frames: Sequence[int],
        *,
        phases: Sequence[str] = (),
        frame_ms: int = 160,
        flip: bool = False,
        laying_down: bool = False,
        extend_source_rect: tuple[int, int] = (0, 0),
    ) -> None:
        clean = tuple(max(0, int(f)) for f in frames) or (0,)
        self._frames = clean
        self._phases = tuple(phases) if len(phases) == len(clean) else (("loop",) * len(clean))
        self._cursor = 0
        self._flip = bool(flip)
        self._frame_ms = max(40, min(2000, int(frame_ms)))
        self._laying_down = bool(laying_down)
        self._extend = (int(extend_source_rect[0]), int(extend_source_rect[1]))
        if len(self._frames) > 1:
            self._timer.start(self._frame_ms)
        else:
            self._timer.stop()
        self.update()

    def set_playing(self, playing: bool) -> None:
        if playing and len(self._frames) > 1:
            if not self._timer.isActive():
                self._timer.start(self._frame_ms)
        else:
            self._timer.stop()
        self.update()

    def stop(self) -> None:
        self._timer.stop()

    def _tick(self) -> None:
        if len(self._frames) <= 1:
            self._timer.stop()
            return
        self._cursor = (self._cursor + 1) % len(self._frames)
        self.update()

    def _frame_pixmap(self, frame_idx: int) -> QPixmap:
        key = (frame_idx, self._flip, self._extend[0], self._extend[1])
        cached = self._pix_cache.get(key)
        if cached is not None:
            return cached
        if self._sheet is None:
            return QPixmap()
        cols, rows, fw, fh = sprite_sheet_grid(self._sheet)
        if rows <= 0 or frame_idx >= cols * rows:
            return QPixmap()
        col = frame_idx % cols
        row = frame_idx // cols
        sx, sy = col * fw, row * fh
        scale_px = fw / 16.0
        cw = max(1, min(self._sheet.width - sx, int(round(fw + self._extend[0] * scale_px))))
        ch = max(1, min(self._sheet.height - sy, int(round(fh + self._extend[1] * scale_px))))
        crop = self._sheet.crop((sx, sy, sx + cw, sy + ch)).convert("RGBA")
        if self._flip:
            crop = crop.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        pix = pil_to_pixmap(crop)
        self._pix_cache[key] = pix
        return pix

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        inner = self.rect().adjusted(4, 4, -4, -18)

        # Subtle tile ground shadow
        shadow_rect = QRect(inner.center().x() - 18, inner.bottom() - 8, 36, 9)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 75))
        p.drawEllipse(shadow_rect)

        frame_idx = self._frames[self._cursor] if self._frames else 0
        pix = self._frame_pixmap(frame_idx)
        if not pix.isNull():
            # Crisp integer nearest-neighbor scale fitting inner box
            scale = max(1, min(inner.width() // max(1, pix.width()), inner.height() // max(1, pix.height()), 3))
            dw, dh = pix.width() * scale, pix.height() * scale
            if dw > inner.width() or dh > inner.height():
                ratio = min(inner.width() / max(1, pix.width()), inner.height() / max(1, pix.height()))
                dw, dh = max(1, int(pix.width() * ratio)), max(1, int(pix.height() * ratio))
            dx = inner.center().x() - dw // 2
            dy = inner.bottom() - dh - (2 if not self._laying_down else 0)
            p.drawPixmap(QRect(dx, dy, dw, dh), pix)
        else:
            p.setPen(QColor(COLORS["paper"]))
            p.drawText(inner, Qt.AlignmentFlag.AlignCenter, f"#{frame_idx}")

        # Bottom micro badge showing current frame + phase
        phase = self._phases[self._cursor] if self._cursor < len(self._phases) else ""
        phase_tag = {"intro": "IN", "loop": "LOOP", "outro": "OUT"}.get(phase, "")
        badge_text = f"#{frame_idx}" + (f" · {phase_tag}" if len(self._frames) > 1 and phase_tag else "")
        footer_rect = QRect(3, self.height() - 17, self.width() - 6, 15)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(COLORS["stage_dark"]))
        p.drawRoundedRect(footer_rect, 3, 3)
        p.setPen(QColor(COLORS["gold_soft"]))
        font = p.font()
        font.setPointSize(8)
        font.setBold(True)
        p.setFont(font)
        p.drawText(footer_rect, Qt.AlignmentFlag.AlignCenter, badge_text)
        p.end()


class QuickPoseStrip(QWidget):
    """Horizontal 1-click pose picker strip showing custom pose frames (16+) & walk idles."""

    frameChosen = Signal(int)

    def __init__(self, parent: QWidget | None = None, *, title: str = "Quick poses from sprite sheet:"):
        super().__init__(parent)
        self.setMinimumWidth(0)
        self._sheet: Image.Image | None = None
        self._selected: int | None = None
        self._buttons: dict[int, QToolButton] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(3)

        self.caption_lbl = label(title, "muted")
        root.addWidget(self.caption_lbl)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setFixedHeight(64)

        self._host = QWidget()
        self._row = QHBoxLayout(self._host)
        self._row.setContentsMargins(0, 1, 0, 1)
        self._row.setSpacing(4)
        self._row.addStretch(1)
        self.scroll.setWidget(self._host)
        root.addWidget(self.scroll)

    def set_sprite_sheet(self, sheet: Image.Image | None, *, selected_frame: int | None = None) -> None:
        self._sheet = sheet
        self._selected = selected_frame
        self._rebuild()

    def set_selected_frame(self, frame: int | None) -> None:
        self._selected = frame
        for idx, btn in self._buttons.items():
            btn.setChecked(selected := (frame == idx))
            del selected

    def _rebuild(self) -> None:
        while self._row.count():
            item = self._row.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._buttons.clear()

        if self._sheet is None:
            self._row.addWidget(label("Add a sprite sheet to pick poses visually.", "hint"))
            self._row.addStretch(1)
            return

        cols, rows, fw, fh = sprite_sheet_grid(self._sheet)
        total = cols * rows
        if total <= 0:
            self._row.addWidget(label("Sprite sheet has no readable frames.", "hint"))
            self._row.addStretch(1)
            return

        # Prioritize custom pose rows (frames 16+) first, plus the 4 walk idles (0, 4, 8, 12)
        indices: list[int] = []
        if total > 16:
            indices.extend(range(16, min(total, 64)))
        for idle in (0, 4, 8, 12):
            if idle < total and idle not in indices:
                indices.append(idle)

        for f_idx in indices:
            crop = crop_sprite_frame_index(self._sheet, f_idx, frame_w=fw, frame_h=fh)
            if crop is None:
                continue
            # Skip completely empty transparent cells in custom rows
            if f_idx >= 16 and crop.getbbox() is None:
                continue
            pix = pil_to_pixmap(crop).scaled(
                24, 48,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
            btn = QToolButton()
            btn.setCheckable(True)
            btn.setChecked(self._selected == f_idx)
            btn.setFixedSize(40, 56)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            btn.setIcon(QIcon(pix))
            btn.setIconSize(QSize(24, 38))
            btn.setText(f"#{f_idx}")
            btn.setToolTip(f"Use sprite frame #{f_idx} (Row {f_idx // 4 + 1}, Col {f_idx % 4 + 1})")
            btn.setAccessibleName(f"Quick pose frame {f_idx}")
            btn.setStyleSheet(
                f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
                f"border: 1px solid {COLORS['cedar_button']}; border-radius: 4px; "
                f"padding: 1px; font-size: 9px; color: {COLORS['text']}; }}"
                f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
                f"QToolButton:checked {{ background: {COLORS['gold_soft']}; border: 1.5px solid {COLORS['gold']}; font-weight: 700; }}"
            )
            btn.clicked.connect(lambda _=False, idx=f_idx: self.frameChosen.emit(idx))
            self._buttons[f_idx] = btn
            self._row.addWidget(btn)

        if not self._buttons:
            self._row.addWidget(label("Paint custom poses on row 5+ to pick them here.", "hint"))
        self._row.addStretch(1)
