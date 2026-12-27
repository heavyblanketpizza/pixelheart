"""The base, seasonal and Ginger Island appearances in the artwork workspace."""
from PySide6.QtCore import Qt, QRect, QSize, Signal
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QGridLayout, QSizePolicy, QWidget

from .artwork_library import LOOKS
from .calendar_art import draw_motif
from .skin import COLORS, ui_font

_TINT = {None: "#bc8942", "spring": "#cf6772", "summer": "#e69d13",
         "fall": "#bc531c", "winter": "#4e8abc", "beach": "#27877e"}
_GLYPHS = {
    None: ("   oo  oo   ", "  owwbbwwo  ", " obbowwobbo ", "obbboooobbbo", "obbbbbbbbbbo",
           "ooobbbbbbooo", "  obbbbbbo  ", "  obbbbwbo  ", "  obbbbbbo  ", "  obbbbbbo  ", "  oooooooo  "),
    "beach": ("     o      ", "   oorroo   ", "  orrwwrro  ", " orrwwwrrro ", "orrrwwwwrrro", "o  o oo o  o",
              "     o      ", "     o      ", " tt  o tt   ", "ttttttttttt ", "  tttt  tttt"),
}


def draw_icon(painter, variant, x, y):
    if variant not in _GLYPHS:
        draw_motif(painter, variant, x - 4, y - 4, 2)
        return
    colors = {"o": "#76492c", "w": "#fff6cf", "r": "#e5683c", "b": "#e0aa55", "t": "#299b9b"}
    for row, line in enumerate(_GLYPHS[variant]):
        for col, c in enumerate(line):
            if c in colors:
                painter.fillRect(x + 2 * col, y + 2 * row, 2, 2, QColor(colors[c]))


class OutfitButton(QAbstractButton):
    def __init__(self, variant):
        super().__init__()
        self.variant = variant
        self.setText(LOOKS[variant])
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(59)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.detail = ""

    def sizeHint(self):
        return QSize(108, 59)

    def minimumSizeHint(self):
        return QSize(70, 59)

    def paintEvent(self, event):
        with QPainter(self) as p:
            tint = QColor(_TINT[self.variant])
            selected = self.isChecked()
            edge = "primary" if self.hasFocus() else "text" if selected else "rule_strong" if self.underMouse() else "rule"
            p.setPen(QPen(QColor(COLORS[edge]), 2 if selected or self.hasFocus() else 1))
            p.setBrush(QColor(COLORS["paper"]))
            p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 4, 4)
            shade = QColor(tint)
            shade.setAlpha(49 if selected else 31 if self.underMouse() else 13)
            p.fillRect(self.rect().adjusted(2, 2, -2, -2), shade)
            if selected:
                p.fillRect(3, self.height()-5, self.width()-6, 3, tint)
            p.setFont(ui_font(14 if self.width() >= 100 else 12, bold=True))
            w = p.fontMetrics().horizontalAdvance(self.text())
            left = (self.width() - (w + 29)) // 2
            draw_icon(p, self.variant, left, 6)
            p.setPen(QColor(COLORS["text"]))
            p.drawText(QRect(left+29, 4, w+3, 27), Qt.AlignmentFlag.AlignVCenter, self.text())
            p.setFont(ui_font(11))
            p.setPen(QColor(COLORS["muted"]))
            p.drawText(QRect(2, 31, self.width()-4, 19), Qt.AlignmentFlag.AlignCenter, self.detail)


class OutfitStrip(QWidget):
    currentChanged = Signal(int)

    def __init__(self):
        super().__init__()
        self.group = QButtonGroup(self)
        self.box = QGridLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(5)
        self.entries = []
        for i, variant in enumerate(LOOKS):
            b = OutfitButton(variant)
            self.entries.append(b)
            self.group.addButton(b, i)
        self.entries[0].setChecked(True)
        self.group.idToggled.connect(lambda i, enabled: self.currentChanged.emit(i) if enabled else None)
        self.columns = None
        self.reflow()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reflow()

    def reflow(self):
        cols = 3 if self.width() < 569 else 6
        if self.columns == cols:
            return
        self.columns = cols
        for b in self.entries:
            self.box.removeWidget(b)
        for i, b in enumerate(self.entries):
            self.box.addWidget(b, i // cols, i % cols)

    def update_status(self, artwork):
        for i, b in enumerate(self.entries):
            assigned = artwork if not i else artwork.get("variants", {}).get(b.variant, {})
            p, s = bool(assigned.get("portrait")), bool(assigned.get("sprite"))
            if not i:
                text = "Base outfit" if p and s else "Add art" if not (p or s) else "Add sprites" if p else "Add portraits"
            else:
                text = "Both custom" if p and s else "Portrait only" if p else "Sprites only" if s else "Uses Default"
            b.detail = text
            b.setAccessibleName(f"{b.text()} · {text}")
            b.setToolTip(("Ginger Island resort · " if b.variant == "beach" else "") + b.accessibleName())
            b.update()

    def count(self):
        return len(self.entries)

    def tabData(self, index):
        return self.entries[index].variant

    def tabText(self, index):
        return self.entries[index].text()

    def currentIndex(self):
        return self.group.checkedId()

    def setCurrentIndex(self, index):
        self.entries[index].setChecked(True)
