"""Small pixel widgets: friendship hearts, headings and portrait frames."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QFrame, QLabel, QSizePolicy, QVBoxLayout, QWidget

from . import skin
from .craft_icons import step_medallion_pixmap, villager_placeholder_pixmap
from .theme import heart_icon

HEART_SIZE = QSize(14, 12)
_PIXMAP_CACHE: dict[tuple[str, int], QPixmap] = {}
_PORTRAIT_CACHE: dict[tuple[str, int, int, float], QPixmap] = {}


def _pixmap(role):
    piece = skin.current_pieces().get(role)
    if piece is None:
        return QPixmap()
    try:
        mtime = piece.path.stat().st_mtime_ns
    except OSError:
        return QPixmap()
    key = (str(piece.path), mtime)
    cached = _PIXMAP_CACHE.get(key)
    if cached is None:
        if len(_PIXMAP_CACHE) >= 32:
            _PIXMAP_CACHE.clear()
        cached = QPixmap(str(piece.path))
        _PIXMAP_CACHE[key] = cached
    return cached


class HeartMeter(QWidget):
    """A row of friendship hearts, like the game's social page."""

    def __init__(self, total=8, filled=0, parent=None):
        super().__init__(parent)
        self._total, self._filled = max(1, int(total)), 0
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.set_value(filled)

    def total(self):
        return self._total

    def filled(self):
        return self._filled

    def set_value(self, filled, total=None):
        if total is not None:
            self._total = max(1, int(total))
        self._filled = max(0, min(int(filled), self._total))
        self.setAccessibleName(f"{self._filled} of {self._total} hearts")
        self.setToolTip(self.accessibleName())
        self.updateGeometry()
        self.update()

    def sizeHint(self):
        return QSize(self._total * (HEART_SIZE.width() + 2), HEART_SIZE.height() + 2)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        full, empty = _pixmap("heart_full"), _pixmap("heart_empty")
        fallback = None
        for index in range(self._total):
            image = full if index < self._filled else empty
            if image.isNull():
                if fallback is None:
                    fallback = heart_icon(14).pixmap(HEART_SIZE)
                image = fallback
                painter.setOpacity(1.0 if index < self._filled else 0.3)
            target = QRect(index * (HEART_SIZE.width() + 2), 1, HEART_SIZE.width(), HEART_SIZE.height())
            painter.drawPixmap(target, image)
            painter.setOpacity(1.0)
        painter.end()


class PixelTitle(QWidget):
    """Headings in the game's bold font when connected, otherwise the bundled pixel font."""
    CELL = (8, 16)
    SPACE = 4

    def __init__(self, text="", scale=2, parent=None):
        super().__init__(parent)
        self._text, self._scale = "", max(1, int(scale))
        self._atlas, self._atlas_path, self._glyphs = QImage(), None, {}
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setText(text)

    def text(self):
        return self._text

    def setText(self, text):
        self._text = str(text)
        self.setAccessibleName(self._text)
        self._load_atlas()
        self._sync_tooltip()
        self.updateGeometry()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_tooltip()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.ApplicationFontChange, QEvent.Type.StyleChange, QEvent.Type.PaletteChange):
            self._load_atlas()
            self._sync_tooltip()
            self.updateGeometry()
            self.update()

    def _load_atlas(self):
        piece = skin.current_pieces().get("font")
        path = piece.path if piece is not None else None
        if path != self._atlas_path:
            self._atlas_path, self._glyphs = path, {}
            self._atlas = QImage(str(path)) if path else QImage()

    def uses_game_font(self):
        if skin.easy_read_enabled():
            return False
        self._load_atlas()
        return not self._atlas.isNull() and all(32 <= ord(char) < 127 for char in self._text)

    def _glyph(self, char):
        """Source rectangle trimmed to the glyph's inked columns, plus its advance."""
        if char == " ":
            return QRect(), self.SPACE
        if char not in self._glyphs:
            width, height = self.CELL
            atlas_w, atlas_h = self._atlas.width(), self._atlas.height()
            if atlas_w < width or atlas_h < height:
                self._glyphs[char] = (QRect(), self.SPACE)
                return self._glyphs[char]
            index = ord(char) - 32
            x = index * width % atlas_w
            y = index * width // atlas_w * height
            columns = [
                column
                for column in range(width)
                if any(
                    self._atlas.valid(x + column, y + row)
                    and self._atlas.pixelColor(x + column, y + row).alpha()
                    for row in range(height)
                )
            ]
            if columns:
                left, right = columns[0], columns[-1]
                crop_h = min(height, max(0, atlas_h - y))
                if crop_h > 0:
                    self._glyphs[char] = (QRect(x + left, y, right - left + 1, crop_h), right - left + 2)
                else:
                    self._glyphs[char] = (QRect(), self.SPACE)
            else:
                self._glyphs[char] = (QRect(), self.SPACE)
        return self._glyphs[char]

    def _fallback_font(self, pixel_size=None):
        size = self.CELL[1] * self._scale if pixel_size is None else int(pixel_size)
        return skin.display_font(size, bold=skin.easy_read_enabled())

    def _fit_game_font(self, available_width):
        if not self._text:
            return "", self._scale, False
        raw_width = sum(self._glyph(char)[1] for char in self._text)
        for scale in range(self._scale, 0, -1):
            if raw_width * scale <= available_width:
                return self._text, scale, scale < self._scale
        ellipsis = "..."
        ellipsis_width = sum(self._glyph(char)[1] for char in ellipsis)
        if ellipsis_width <= available_width:
            kept, width = [], 0
            for char in self._text:
                advance = self._glyph(char)[1]
                if width + advance + ellipsis_width > available_width:
                    break
                kept.append(char)
                width += advance
            return "".join(kept) + ellipsis, 1, True
        dots, width = [], 0
        for char in ellipsis:
            advance = self._glyph(char)[1]
            if width + advance > available_width:
                break
            dots.append(char)
            width += advance
        return "".join(dots), 1, True

    def _fit_fallback_font(self, available_width):
        base_px = self.CELL[1] * self._scale
        font = self._fallback_font(base_px)
        if not self._text:
            return "", font, False
        shadow = 0 if skin.easy_read_enabled() else 2
        text_width = max(1, available_width - shadow)
        metrics = QFontMetrics(font)
        full_width = metrics.horizontalAdvance(self._text)
        if full_width <= text_width:
            return self._text, font, False
        min_px = self.CELL[1]
        target_px = max(min_px, int(base_px * text_width / max(1, full_width)))
        while target_px > min_px:
            candidate = self._fallback_font(target_px)
            if QFontMetrics(candidate).horizontalAdvance(self._text) <= text_width:
                return self._text, candidate, True
            target_px -= 1
        small_font = self._fallback_font(min_px)
        small_metrics = QFontMetrics(small_font)
        if small_metrics.horizontalAdvance(self._text) <= text_width:
            return self._text, small_font, True
        elided = small_metrics.elidedText(self._text, Qt.TextElideMode.ElideRight, text_width)
        return elided, small_font, True

    def _sync_tooltip(self):
        if not self._text or self.width() <= 0:
            self.setToolTip("")
            return
        available = max(1, self.width())
        if self.uses_game_font():
            _, _, overflowed = self._fit_game_font(available)
        else:
            _, _, overflowed = self._fit_fallback_font(available)
        self.setToolTip(self._text if overflowed else "")

    def sizeHint(self):
        if self.uses_game_font():
            width = sum(self._glyph(char)[1] for char in self._text) * self._scale
            return QSize(max(1, width), self.CELL[1] * self._scale)
        metrics = QFontMetrics(self._fallback_font())
        shadow = 0 if skin.easy_read_enabled() else 2
        return QSize(max(1, metrics.horizontalAdvance(self._text) + shadow), metrics.height() + shadow)

    def minimumSizeHint(self):
        return QSize(1, self.sizeHint().height())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        available = max(1, self.width())
        if self.uses_game_font():
            text, scale, _ = self._fit_game_font(available)
            x = 0
            y = max(0, (self.height() - self.CELL[1] * scale) // 2)
            for char in text:
                source, advance = self._glyph(char)
                glyph_width = source.width() * scale
                if not source.isNull() and x + glyph_width <= available:
                    target = QRect(x, y, glyph_width, source.height() * scale)
                    painter.drawImage(target, self._atlas, source)
                x += advance * scale
        else:
            text, font, _ = self._fit_fallback_font(available)
            painter.setFont(font)
            if not skin.easy_read_enabled():
                painter.setPen(QColor(skin.COLORS["title_shadow"]))
                painter.drawText(
                    self.rect().translated(2, 2),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    text,
                )
            painter.setPen(QColor(skin.COLORS["text"]))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        painter.end()


class StepMedallion(QWidget):
    """A bespoke Stardew pixel medallion showing a journey section's completion state."""

    _STATES = ("todo", "next", "done", "optional")

    def __init__(self, section_key: str, size: int = 30, parent=None):
        super().__init__(parent)
        self._section_key = str(section_key)
        self._size = max(16, int(size))
        self._state = "todo"
        self._filled = 0
        self._total = 1
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFixedSize(self._size, self._size)
        self._sync_accessible()

    def section_key(self) -> str:
        return self._section_key

    def state(self) -> str:
        return self._state

    def filled(self) -> int:
        return self._filled

    def total(self) -> int:
        return self._total

    def set_state(self, state: str):
        normalized = state if state in self._STATES else "todo"
        self._state = normalized
        self._filled = 1 if normalized == "done" else 0
        self._sync_accessible()
        self.update()

    def set_value(self, filled: int, total: int = 1):
        self._total = max(1, int(total))
        self._filled = max(0, min(int(filled), self._total))
        self._state = "done" if self._filled > 0 else "todo"
        self._sync_accessible()
        self.update()

    def _sync_accessible(self):
        labels = {
            "done": "completed",
            "next": "next up",
            "optional": "optional",
            "todo": "not started",
        }
        status = labels.get(self._state, "not started")
        self.setAccessibleName(f"{self._section_key.replace('_', ' ').title()} step: {status}")

    def sizeHint(self):
        return QSize(self._size, self._size)

    def minimumSizeHint(self):
        return self.sizeHint()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.StyleChange):
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        dpr = max(1.0, float(self.devicePixelRatioF()))
        pixmap = step_medallion_pixmap(self._section_key, self._state, self._size, dpr)
        painter.drawPixmap(0, 0, pixmap)
        painter.end()


class PortraitFrame(QFrame):
    """A portrait's first frame inside a game panel, or a warm Stardew villager placeholder."""
    clicked = Signal()

    def __init__(self, size=128, parent=None, *, clickable=False):
        super().__init__(parent)
        self.setObjectName("panel")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._size = int(size)
        self._clickable = False
        self._hovered = False
        self._portrait_path = None
        self._rendered_dpr = 1.0
        self._portrait = QPixmap()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setFixedSize(self._size, self._size)
        layout.addWidget(self.image, 0, Qt.AlignmentFlag.AlignCenter)
        self.setAccessibleName("Portrait")
        self.setProperty("hovered", False)
        self.set_clickable(clickable)
        self.set_portrait()

    def is_clickable(self):
        return self._clickable

    def is_hovered(self):
        return self._hovered

    def _set_hovered(self, hovered):
        active = bool(hovered) and self._clickable
        if active == self._hovered and self.property("hovered") == active:
            return
        self._hovered = active
        self.setProperty("hovered", active)
        self.style().unpolish(self)
        self.style().polish(self)

    def set_clickable(self, clickable):
        self._clickable = bool(clickable)
        self.setProperty("clickable", self._clickable)
        if not self._clickable:
            self._hovered = False
            self.setProperty("hovered", False)
        if self._clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        else:
            self.unsetCursor()
            self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.style().unpolish(self)
        self.style().polish(self)

    def enterEvent(self, event):
        if self._clickable:
            self._set_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self._hovered:
            self._set_hovered(False)
        super().leaveEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        dpr_change = getattr(QEvent.Type, "DevicePixelRatioChange", None)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.StyleChange, dpr_change):
            if self._portrait_path is not None:
                self._apply_portrait()
            else:
                self._show_placeholder()

    def showEvent(self, event):
        super().showEvent(event)
        current_dpr = round(max(1.0, float(self.devicePixelRatioF())), 2)
        if current_dpr != round(self._rendered_dpr, 2):
            self._apply_portrait()

    def mouseReleaseEvent(self, event):
        if (self._clickable
                and event.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if self._clickable and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def has_portrait(self):
        return not self._portrait.isNull()

    def portrait_pixmap(self):
        return self._portrait

    def _show_placeholder(self):
        dpr = max(1.0, float(self.devicePixelRatioF()))
        self._rendered_dpr = dpr
        self.image.setPixmap(villager_placeholder_pixmap(self._size, dpr))

    def _apply_portrait(self):
        dpr = max(1.0, float(self.devicePixelRatioF()))
        self._rendered_dpr = dpr
        dpr_key = round(dpr, 2)
        path = self._portrait_path
        if path is not None and path.is_file():
            try:
                mtime_ns = path.stat().st_mtime_ns
            except OSError:
                mtime_ns = None
            if mtime_ns is not None:
                cache_key = (str(path), mtime_ns, self._size, dpr_key)
                cached = _PORTRAIT_CACHE.get(cache_key)
                if cached is None:
                    sheet = QPixmap(str(path))
                    if not sheet.isNull() and sheet.width() >= 2:
                        frame = sheet.width() // 2
                        crop_h = min(frame, sheet.height())
                        target_px = max(1, int(round(self._size * dpr)))
                        scaled = sheet.copy(0, 0, frame, crop_h).scaled(
                            target_px,
                            target_px,
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation if frame > max(64, target_px)
                            else Qt.TransformationMode.FastTransformation,
                        )
                        scaled.setDevicePixelRatio(dpr)
                        if len(_PORTRAIT_CACHE) >= 64:
                            _PORTRAIT_CACHE.clear()
                        _PORTRAIT_CACHE[cache_key] = scaled
                        cached = scaled
                if cached is not None and not cached.isNull():
                    self._portrait = cached
                    self.image.setPixmap(self._portrait)
                    return
        self._portrait = QPixmap()
        self._show_placeholder()

    def set_portrait(self, path=None):
        self._portrait_path = Path(path) if path else None
        self._apply_portrait()
