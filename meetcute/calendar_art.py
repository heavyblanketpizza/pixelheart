"""Calendar decorations and offline fallbacks; no bundled game textures or fonts.

The small glyphs and motifs here are purpose-built for MEETC#TE's calendar.
Keep coordinates integral so the artwork stays crisp at desktop display scales.
"""

from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QPainter


_GLYPHS = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "010", "010", "010"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
    "A": ("01110", "11011", "10001", "11111", "10001", "10001", "10001"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01110"),
    "I": ("111", "010", "010", "010", "010", "010", "111"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "11001", "10101", "10011", "10011", "10001"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
}


def lettering_width(text, scale):
    return sum((len(_GLYPHS[letter][0]) + 1) * scale for letter in text.upper()) - scale


def draw_lettering(painter, text, x, y, scale=2, color="#654023"):
    for letter in text.upper():
        glyph = _GLYPHS[letter]
        for row, pixels in enumerate(glyph):
            for column, pixel in enumerate(pixels):
                if pixel == "1":
                    painter.fillRect(x + column * scale, y + row * scale, scale, scale, QColor(color))
        x += (len(glyph[0]) + 1) * scale


MOTIF_SIZE = 16


def draw_motif(painter, kind, x, y, scale=2, icons=None):
    """Prefer a local game icon; center the existing fallback when unavailable."""
    if icons is not None and icons.paint(painter, kind, QRect(x, y, MOTIF_SIZE * scale, MOTIF_SIZE * scale)):
        return
    x += 2 * scale
    y += 2 * scale

    def block(left, top, width, height, color):
        painter.fillRect(x + left * scale, y + top * scale, width * scale, height * scale, QColor(color))

    if kind == "gift":
        block(2, 4, 8, 7, "#814e36")
        block(1, 3, 10, 3, "#814e36")
        block(2, 4, 8, 1, "#d77957")
        block(3, 6, 6, 4, "#e49864")
        block(5, 3, 2, 8, "#ffe1a0")
        block(3, 1, 2, 2, "#814e36")
        block(7, 1, 2, 2, "#814e36")
        block(4, 2, 4, 1, "#f4c16e")
    elif kind == "heart":
        rows = ("01100110", "11111111", "11111111", "11111111", "01111110", "00111100", "00011000")
        for row, pixels in enumerate(rows):
            for col, pixel in enumerate(pixels):
                if pixel == "1":
                    block(col + 2, row + 2, 1, 1, "#a6443e" if row > 3 else "#d26b56")
        block(3, 3, 1, 2, "#f5ad7d")
        block(4, 3, 1, 1, "#f5ad7d")
    elif kind == "festival":
        block(2, 1, 1, 10, "#755039")
        block(3, 2, 7, 5, "#9b4339")
        block(3, 2, 6, 2, "#d27651")
        block(3, 4, 5, 1, "#edb76b")
        block(9, 6, 1, 1, "#fbe4ae")
        block(1, 10, 3, 1, "#755039")
    elif kind == "spring":
        block(5, 6, 1, 6, "#63804a")
        block(6, 8, 3, 2, "#78994f")
        block(3, 9, 2, 1, "#78994f")
        for left, top in ((4, 0), (1, 3), (7, 3), (4, 6)):
            block(left, top, 3, 3, "#b86157")
            block(left, top, 2, 2, "#e3987d")
        block(4, 3, 3, 3, "#efbd53")
        block(5, 4, 1, 1, "#fff1b5")
    elif kind == "summer":
        for left, top, width, height in ((5, 0, 2, 2), (5, 10, 2, 2), (0, 5, 2, 2), (10, 5, 2, 2), (1, 1, 2, 2), (9, 1, 2, 2), (1, 9, 2, 2), (9, 9, 2, 2)):
            block(left, top, width, height, "#c08031")
        block(3, 2, 6, 8, "#d59738")
        block(2, 3, 8, 6, "#d59738")
        block(3, 3, 6, 6, "#f1c757")
        block(4, 3, 3, 2, "#ffe3a1")
    elif kind == "fall":
        block(3, 2, 7, 7, "#a85931")
        block(5, 0, 4, 2, "#a85931")
        block(1, 4, 2, 4, "#a85931")
        block(3, 3, 6, 4, "#d58a42")
        block(5, 1, 3, 4, "#e8ab59")
        for i in range(7):
            block(2 + i, 10 - i, 1, 1, "#785032")
    elif kind == "winter":
        block(5, 0, 2, 12, "#6a98a0")
        block(0, 5, 12, 2, "#6a98a0")
        for i in (2, 3, 8, 9):
            block(i, i, 1, 1, "#6a98a0")
            block(11 - i, i, 1, 1, "#6a98a0")
        block(4, 4, 4, 4, "#b6d8ce")
        block(5, 5, 2, 2, "#f6fcdf")


def draw_paper_frame(painter, rect, ink, fill):
    """A two-pixel ring with cut corners, matching the paper look's panels."""
    painter.fillRect(rect.adjusted(2, 2, -2, -2), QColor(fill))
    painter.fillRect(rect.left() + 2, rect.top(), rect.width() - 4, 2, QColor(ink))
    painter.fillRect(rect.left() + 2, rect.bottom() - 1, rect.width() - 4, 2, QColor(ink))
    painter.fillRect(rect.left(), rect.top() + 2, 2, rect.height() - 4, QColor(ink))
    painter.fillRect(rect.right() - 1, rect.top() + 2, 2, rect.height() - 4, QColor(ink))


def draw_wood_calendar_frame(
    painter,
    rect,
    *,
    outer="#5c3018",
    mid="#d79340",
    lip="#fae6b8",
    fill="#fffcf5",
    px=2,
):
    """Pierre's General Store wooden calendar frame on an integer pixel grid."""
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    if w < 12 * px or h < 12 * px:
        painter.fillRect(rect, QColor(fill))
        return rect

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    walnut = QColor(outer)
    honey = QColor(mid)
    honey_sun = QColor("#e5a854")
    honey_shade = QColor("#b87528")
    honey_grain = QColor("#c88231")
    butter = QColor(lip)
    seam = QColor("#7c431f")
    nail = QColor("#6d381a")
    paper = QColor(fill)

    painter.fillRect(x + px, y, w - 2 * px, h, walnut)
    painter.fillRect(x, y + px, w, h - 2 * px, walnut)

    painter.fillRect(x + 2 * px, y + px, w - 4 * px, h - 2 * px, honey)
    painter.fillRect(x + px, y + 2 * px, w - 2 * px, h - 4 * px, honey)

    painter.fillRect(x + 2 * px, y + px, w - 4 * px, px, honey_sun)
    painter.fillRect(x + px, y + 2 * px, px, h - 4 * px, honey_sun)
    painter.fillRect(x + 2 * px, y + h - 2 * px, w - 4 * px, px, honey_shade)
    painter.fillRect(x + w - 2 * px, y + 2 * px, px, h - 4 * px, honey_shade)

    for gx in range(x + 6 * px, x + w - 8 * px, 16 * px):
        painter.fillRect(gx, y + 2 * px, min(5 * px, x + w - 4 * px - gx), px, honey_grain)
        if gx + 5 * px < x + w - 4 * px:
            painter.fillRect(gx + 5 * px, y + h - 3 * px, min(6 * px, x + w - 4 * px - (gx + 5 * px)), px, honey_grain)

    painter.fillRect(x + 3 * px, y + 3 * px, w - 6 * px, px, butter)
    painter.fillRect(x + 3 * px, y + 3 * px, px, h - 6 * px, butter)
    painter.fillRect(x + 3 * px, y + h - 4 * px, w - 6 * px, px, honey_shade)
    painter.fillRect(x + w - 4 * px, y + 3 * px, px, h - 6 * px, honey_shade)

    painter.fillRect(x + 4 * px, y + 4 * px, w - 8 * px, h - 8 * px, seam)

    inner = QRect(x + 5 * px, y + 5 * px, w - 10 * px, h - 10 * px)
    painter.fillRect(inner, paper)
    painter.fillRect(inner.x(), inner.y(), inner.width(), px, QColor("#efe4cd"))

    for rx, ry in (
        (x + 2 * px, y + 2 * px),
        (x + w - 3 * px, y + 2 * px),
        (x + 2 * px, y + h - 3 * px),
        (x + w - 3 * px, y + h - 3 * px),
    ):
        painter.fillRect(rx, ry, px, px, nail)
    painter.fillRect(x + 3 * px, y + 3 * px, px, px, butter)

    painter.restore()
    return inner


def draw_day_hover_highlight(painter, rect, *, border, sheen, corner=None):
    """Crisp tactile border and sunlit top lip for hovered open calendar tiles."""
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    if w < 8 or h < 8:
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    border_c = QColor(border)
    sheen_c = QColor(sheen)
    painter.fillRect(x + 1, y, w - 2, 1, border_c)
    painter.fillRect(x + 1, y + h - 1, w - 2, 1, border_c)
    painter.fillRect(x, y + 1, 1, h - 2, border_c)
    painter.fillRect(x + w - 1, y + 1, 1, h - 2, border_c)
    painter.fillRect(x + 2, y + 1, w - 4, 2, sheen_c)
    if corner:
        corner_c = QColor(corner)
        for cx, cy in (
            (x + 1, y + 1),
            (x + w - 2, y + 1),
            (x + 1, y + h - 2),
            (x + w - 2, y + h - 2),
        ):
            painter.fillRect(cx, cy, 1, 1, corner_c)
    painter.restore()
