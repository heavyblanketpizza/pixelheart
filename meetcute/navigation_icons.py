"""Small, original Stardew-inspired pixel pictograms for the editor navigation."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap

from .skin import COLORS

_ICON_CACHE: dict[tuple, QIcon] = {}
_STORY_HEART_ROWS = (
    "..oooo..oooo..",
    ".oRRRRooRRRRo.",
    "oRHHRRRRRRRRRo",
    "oRHRRRRRRRRRRo",
    "oRRRRRRRRRRRRo",
    "oRRRRRRRRRRRRo",
    ".oRRRRRRRRRRo.",
    "..oRRRRRRRRo..",
    "...oRRRRRRo...",
    "....oRRRRo....",
    ".....oRRo.....",
    "......oo......",
)

_EXPORT_STAR_ROWS = (
    "....................",
    ".........oo.........",
    "........oGGo........",
    "........oHGo........",
    ".......oGHGGo.......",
    "..ooooooGHGGoooooo..",
    ".oGGGGGGHHGGGGGGGGo.",
    ".oGHHGGGHHGGGGGGGGo.",
    "..ooGGGGGGGGGGGGoo..",
    "....ooGGGGGGGGoo....",
    ".....oGGGGGGGGo.....",
    ".....oGGGGGGGGo.....",
    "....oGGGGddGGGGo....",
    "....oGGGooooGGGo....",
    "...oGGGGo..oGGGGo...",
    "...oGGGo....oGGGo...",
    "..oGGGoo....ooGGGo..",
    "..oGoo........ooGo..",
    "..oo............oo..",
    "....................",
)


def navigation_icon(section: str) -> QIcon:
    """Return a cached crisp 20px pixel-art icon in the current Stardew palette."""
    palette_key = (
        COLORS["nav_icon"], COLORS["nav_icon_detail"],
        COLORS["text"], COLORS["cedar_dark"],
        COLORS["disabled"], COLORS["rule"],
        COLORS["paper"], COLORS["gold_soft"],
        COLORS["accent"], COLORS["primary"], COLORS["gold"],
    )
    cache_key = (section, palette_key)
    cached = _ICON_CACHE.get(cache_key)
    if cached is not None:
        return cached

    icon = QIcon()
    modes = (
        (
            QIcon.Mode.Normal,
            COLORS["nav_icon"], COLORS["nav_icon_detail"], COLORS["paper"],
            COLORS["accent"], COLORS["primary"], COLORS["gold"],
        ),
        (
            QIcon.Mode.Active,
            COLORS["text"], COLORS["cedar_dark"], COLORS["gold_soft"],
            COLORS["accent"], COLORS["primary"], COLORS["gold"],
        ),
        (
            QIcon.Mode.Selected,
            COLORS["text"], COLORS["cedar_dark"], COLORS["gold_soft"],
            COLORS["accent"], COLORS["primary"], COLORS["gold"],
        ),
        (
            QIcon.Mode.Disabled,
            COLORS["disabled"], COLORS["rule"], None,
            COLORS["rule"], COLORS["rule"], COLORS["rule"],
        ),
    )

    for mode, ink, detail, fill, red, green, gold in modes:
        for ratio in (1, 2):
            pixmap = QPixmap(20 * ratio, 20 * ratio)
            pixmap.setDevicePixelRatio(float(ratio))
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            _draw_section(painter, section, ink, detail, fill, red, green, gold)
            painter.end()
            icon.addPixmap(pixmap, mode)

    if len(_ICON_CACHE) >= 64:
        _ICON_CACHE.clear()
    _ICON_CACHE[cache_key] = icon
    return icon


def _draw_section(painter, section, ink, detail, fill, red, green, gold):
    def rect(x, y, width, height, color=ink):
        if color is not None:
            painter.fillRect(x, y, width, height, QColor(color))

    def outline(x, y, width, height, color=ink):
        rect(x, y, width, 1, color)
        rect(x, y + height - 1, width, 1, color)
        rect(x, y, 1, height, color)
        rect(x + width - 1, y, 1, height, color)

    if section == "overview":
        rect(3, 5, 6, 11, fill)
        rect(11, 5, 6, 11, fill)
        outline(2, 4, 8, 13)
        outline(10, 4, 8, 13)
        rect(9, 5, 2, 12)
        rect(12, 3, 2, 4, gold)
        rect(4, 7, 4, 1, detail)
        rect(4, 10, 4, 1)
        rect(4, 13, 3, 1)
        rect(12, 9, 4, 1, detail)
        rect(12, 12, 4, 1)
        rect(12, 14, 3, 1)
    elif section == "identity":
        rect(4, 3, 12, 14, fill)
        outline(3, 2, 14, 16)
        rect(13, 4, 2, 2, gold)
        rect(8, 5, 4, 4)
        rect(7, 10, 6, 1, detail)
        rect(6, 11, 8, 4, detail)
    elif section == "dialogue":
        rect(3, 4, 14, 9, fill)
        outline(2, 3, 16, 11)
        rect(5, 13, 2, 2, fill)
        rect(5, 13, 1, 4)
        rect(6, 14, 1, 2)
        rect(6, 8, 2, 2, gold)
        rect(9, 8, 2, 2, detail)
        rect(12, 8, 2, 2, gold)
    elif section == "schedule":
        rect(4, 5, 12, 2, red)
        rect(4, 8, 12, 9, fill)
        outline(3, 4, 14, 14)
        rect(3, 7, 14, 1)
        rect(6, 2, 2, 4)
        rect(12, 2, 2, 4)
        for x, y in ((6, 10), (11, 10), (6, 14)):
            rect(x, y, 2, 2, detail)
        rect(11, 14, 2, 2, red)
    elif section == "gifts":
        rect(4, 10, 12, 7, fill)
        rect(3, 7, 14, 2, fill)
        outline(3, 9, 14, 9)
        outline(2, 6, 16, 4)
        rect(9, 6, 2, 12, red)
        outline(5, 2, 4, 4, red)
        outline(11, 2, 4, 4, red)
        rect(9, 4, 2, 2, red)
    elif section == "story":
        palette = {"o": ink, "R": red, "H": fill or detail}
        for y, row in enumerate(_STORY_HEART_ROWS):
            for x, cell in enumerate(row):
                if cell in palette:
                    rect(3 + x, 4 + y, 1, 1, palette[cell])
    elif section == "letters":
        rect(3, 6, 14, 9, fill)
        outline(2, 5, 16, 11)
        for step in range(6):
            rect(3 + step, 6 + step, 1, 1, detail)
            rect(16 - step, 6 + step, 1, 1, detail)
        rect(9, 11, 2, 1, detail)
        rect(9, 10, 2, 2, red)
        rect(9, 10, 1, 1, gold)
    elif section == "artwork":
        rect(3, 4, 14, 12, fill)
        outline(2, 3, 16, 14)
        rect(12, 5, 3, 3, gold)
        for x, y, height in ((4, 12, 4), (6, 10, 6), (8, 8, 8), (10, 10, 6), (12, 12, 4), (14, 11, 5)):
            rect(x, y, 2, height, green)
            rect(x, y, 2, 1, ink)
    elif section == "home":
        rect(9, 2, 2, 1)
        for step in range(1, 7):
            rect(10 - step, 2 + step, step * 2, 1, green)
            rect(9 - step, 2 + step, 1, 1)
            rect(10 + step, 2 + step, 1, 1)
        rect(2, 9, 16, 1)
        rect(14, 4, 1, 2, detail)
        rect(13, 3, 3, 1)
        rect(13, 4, 1, 2)
        rect(15, 4, 1, 3)
        rect(5, 10, 10, 7, fill)
        outline(4, 9, 12, 9)
        rect(6, 12, 3, 5, detail)
        rect(11, 11, 3, 3, gold)
    elif section == "export":
        palette = {"o": ink, "G": gold, "H": fill or detail, "d": detail}
        for y, row in enumerate(_EXPORT_STAR_ROWS):
            for x, cell in enumerate(row):
                if cell in palette:
                    rect(x, y, 1, 1, palette[cell])
    else:
        rect(3, 4, 4, 12, fill)
        rect(9, 6, 3, 12, fill)
        rect(14, 4, 3, 12, fill)
        outline(2, 3, 6, 14)
        outline(8, 5, 5, 14)
        outline(13, 3, 5, 14)
        rect(5, 8, 2, 2, detail)
        rect(7, 9, 2, 2, detail)
        rect(9, 10, 2, 2, detail)
        rect(11, 9, 2, 2, detail)
        rect(13, 7, 2, 3, detail)
