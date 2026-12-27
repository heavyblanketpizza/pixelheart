"""Small shared widgets; artwork previews never synthesize character content."""

from PySide6.QtCore import Qt, QRect, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPixmap, QPen
from PySide6.QtWidgets import QFrame, QLabel, QPlainTextEdit, QVBoxLayout, QWidget, QPushButton


def label(text, style=None, wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(wrap)
    if style:
        widget.setObjectName(style)
    return widget


def button(text, callback, style=None):
    widget = QPushButton(text)
    if style:
        widget.setObjectName(style)
    widget.clicked.connect(callback)
    return widget


def prose(placeholder, height=95):
    widget = QPlainTextEdit()
    widget.setPlaceholderText(placeholder)
    widget.setMinimumHeight(height)
    widget.setMaximumHeight(height + 35)
    return widget


def card(title=None, subtitle=None):
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(20, 18, 20, 20)
    layout.setSpacing(12)
    if title:
        heading = QVBoxLayout()
        heading.setSpacing(4)
        heading.addWidget(label(title, "sectionTitle"))
        if subtitle:
            heading.addWidget(label(subtitle, "muted", True))
        layout.addLayout(heading)
    elif subtitle:
        layout.addWidget(label(subtitle, "muted", True))
    return frame, layout


def _paint_sprite_placeholder_glyph(painter, frame, colors):
    """Draw a neat Stardew sprite-sheet miniature silhouette inside a studio checker tile."""
    rows = (
        "...oooo...",
        "..ohHHho..",
        "..ohffho..",
        "...offe...",
        "..oBccBo..",
        "..oBBBBo..",
        "..oBBBBo..",
        "...oBBo...",
        "...oWWo...",
        "...o..o...",
    )
    palette = {
        "o": QColor(colors["cedar_dark"]),
        "h": QColor(colors["nav_icon"]),
        "H": QColor(colors["nav_icon_detail"]),
        "f": QColor(colors["paper"]),
        "e": QColor(colors["selected"]),
        "c": QColor(colors["dialogue_paper"]),
        "B": QColor(colors["cedar_mid"]),
        "W": QColor(colors["rule_strong"]),
    }
    cell = max(2, min((frame.width() - 12) // 10, (frame.height() - 12) // 10))
    glyph_w = 10 * cell
    glyph_h = 10 * cell
    ox = frame.left() + (frame.width() - glyph_w) // 2
    oy = frame.top() + (frame.height() - glyph_h) // 2
    for y, row in enumerate(rows):
        for x, code in enumerate(row):
            color = palette.get(code)
            if color is not None:
                painter.fillRect(ox + x * cell, oy + y * cell, cell, cell, color)


def paint_artwork_placeholder(painter, rect, text, *, portrait=True, hovered=False):
    """A warm Stardew studio mat for empty portrait and sprite slots."""
    from .craft_icons import villager_placeholder_pixmap
    from .skin import COLORS, ui_font

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)

    bg = QColor(COLORS["hover"] if hovered else COLORS["highlight"])
    outer_rule = QColor(COLORS["gold"] if hovered else COLORS["rule"])
    painter.fillRect(rect, bg)
    painter.setPen(QPen(outer_rule, 2 if hovered else 1))
    inset = 1 if hovered else 0
    painter.drawRect(rect.adjusted(inset, inset, -1 - inset, -1 - inset))

    font = ui_font(12)
    painter.setFont(font)
    text_width = max(1, rect.width() - 24)
    flags = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap
    caption_height = (
        QFontMetrics(font).boundingRect(QRect(0, 0, text_width, 1000), flags, text).height()
        if text else 0
    )
    gap = 10 if text else 0
    avail_h = max(32, rect.height() - caption_height - gap - 20)

    if portrait:
        tile = max(40, min(88, rect.width() - 36, avail_h))
        width, height = tile, tile
    else:
        width = max(42, min(64, rect.width() - 36))
        height = max(48, min(72, avail_h))

    total_height = height + gap + caption_height
    top = rect.top() + max(8, (rect.height() - total_height) // 2)
    frame = QRect(rect.center().x() - width // 2, top, width, height)

    frame_pen = QColor(COLORS["gold"] if hovered else COLORS["rule_strong"])
    if portrait:
        device = painter.device()
        dpr = max(1.0, float(device.devicePixelRatioF())) if device is not None and hasattr(device, "devicePixelRatioF") else 1.0
        placeholder = villager_placeholder_pixmap(tile, dpr)
        painter.drawPixmap(frame.topLeft(), placeholder)
        painter.setPen(QPen(frame_pen, 1))
        painter.drawRect(frame.adjusted(0, 0, -1, -1))
    else:
        painter.save()
        painter.setClipRect(frame)
        checker_a, checker_b = QColor(COLORS["checker_a"]), QColor(COLORS["checker_b"])
        step = 6
        for cy in range(frame.top(), frame.bottom() + 1, step):
            for cx in range(frame.left(), frame.right() + 1, step):
                even = ((cx - frame.left()) // step + (cy - frame.top()) // step) % 2 == 0
                painter.fillRect(cx, cy, step, step, checker_a if even else checker_b)
        _paint_sprite_placeholder_glyph(painter, frame, COLORS)
        painter.restore()
        painter.setPen(QPen(frame_pen, 1))
        painter.drawRect(frame.adjusted(0, 0, -1, -1))
        painter.fillRect(frame.left() + 1, frame.top() + 1, max(0, frame.width() - 2), 1, QColor(COLORS["paper"]))

    if text:
        painter.setPen(QColor(COLORS["text"] if hovered else COLORS["muted"]))
        caption_top = frame.bottom() + gap
        available_height = max(caption_height, rect.bottom() - caption_top - 6)
        caption = QRect(rect.left() + 12, caption_top, text_width, max(1, available_height))
        painter.drawText(caption, flags, text)

    painter.restore()


class ArtworkPreview(QWidget):
    clicked = Signal()

    def __init__(self, text="Your character belongs here", parent=None, *, portrait=True, clickable=False):
        super().__init__(parent)
        self.pixmap = QPixmap()
        self.empty_text = text
        self._portrait = bool(portrait)
        self._clickable = False
        self._hovered = False
        self.setMinimumSize(180, 180)
        self.setAccessibleName("Artwork preview")
        self.set_clickable(clickable)

    def is_clickable(self):
        return self._clickable

    def is_hovered(self):
        return self._hovered

    def set_clickable(self, clickable):
        self._clickable = bool(clickable)
        if self._clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        else:
            self._hovered = False
            self.unsetCursor()
            self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.update()

    def enterEvent(self, event):
        if self._clickable and not self._hovered:
            self._hovered = True
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self._hovered:
            self._hovered = False
            self.update()
        super().leaveEvent(event)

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

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def set_image(self, path=None, portrait=False):
        if portrait:
            self._portrait = True
        self.pixmap = QPixmap(str(path)) if path else QPixmap()
        if portrait and not self.pixmap.isNull() and self.pixmap.width() >= 2:
            frame = self.pixmap.width() // 2
            self.pixmap = self.pixmap.copy(0, 0, frame, min(frame, self.pixmap.height()))
        self.update()

    def _scaled_rect(self, pad: int) -> QRect:
        pw = max(1, self.pixmap.width())
        ph = max(1, self.pixmap.height())
        avail_w = max(1, self.width() - pad)
        avail_h = max(1, self.height() - pad)
        if pw <= avail_w and ph <= avail_h:
            scale = max(1, min(avail_w // pw, avail_h // ph))
            draw_w, draw_h = pw * scale, ph * scale
        else:
            size = self.pixmap.size().scaled(avail_w, avail_h, Qt.AspectRatioMode.KeepAspectRatio)
            draw_w, draw_h = size.width(), size.height()
        return QRect((self.width() - draw_w) // 2, (self.height() - draw_h) // 2, draw_w, draw_h)

    def paintEvent(self, event):
        from .skin import COLORS
        painter = QPainter(self)
        painter.setClipRect(self.rect())
        if not self.pixmap.isNull():
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            if self._portrait:
                outer_bg = QColor(COLORS["hover"] if self._hovered else COLORS["highlight"])
                painter.fillRect(self.rect(), outer_bg)
                rect = self._scaled_rect(16)
                mat = rect.adjusted(-4, -4, 4, 4).intersected(self.rect().adjusted(2, 2, -2, -2))
                painter.fillRect(mat, QColor(COLORS["dialogue_paper"]))
                smooth = self.pixmap.width() > max(64, rect.width() * self.devicePixelRatioF())
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, smooth)
                painter.drawPixmap(rect, self.pixmap)
                painter.setPen(QPen(QColor(COLORS["cedar_mid"]), 1))
                painter.drawRect(mat.adjusted(0, 0, -1, -1))
                outer_pen = QColor(COLORS["gold"] if self._hovered else COLORS["cedar_button"])
                painter.setPen(QPen(outer_pen, 2 if self._hovered else 1))
                inset = 1 if self._hovered else 0
                painter.drawRect(self.rect().adjusted(inset, inset, -1 - inset, -1 - inset))
            else:
                checker_a, checker_b = QColor(COLORS["checker_a"]), QColor(COLORS["checker_b"])
                for y in range(0, self.height(), 12):
                    for x in range(0, self.width(), 12):
                        painter.fillRect(x, y, 12, 12, checker_a if (x // 12 + y // 12) % 2 else checker_b)
                rect = self._scaled_rect(24)
                painter.drawPixmap(rect, self.pixmap)
                outer_pen = QColor(COLORS["gold"] if self._hovered else COLORS["rule"])
                painter.setPen(QPen(outer_pen, 2 if self._hovered else 1))
                inset = 1 if self._hovered else 0
                painter.drawRect(self.rect().adjusted(inset, inset, -1 - inset, -1 - inset))
        else:
            paint_artwork_placeholder(
                painter,
                self.rect(),
                self.empty_text,
                portrait=self._portrait,
                hovered=self._hovered,
            )
        if self.hasFocus():
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.setPen(QPen(QColor(COLORS["gold"]), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self.rect().adjusted(1, 1, -2, -2))
        painter.end()
