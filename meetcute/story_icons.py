"""Original Stardew-inspired pixel pictograms for the two levels of story navigation."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap

from .skin import COLORS


_VALID_NAMES = frozenset(("storyline", "events", "relationships", "purpose", "trigger", "scene", "aftermath", "rehearse"))
_ICON_CACHE: dict[tuple, QIcon] = {}
_GRID = 16


def story_icon(name: str, size: int = 18) -> QIcon:
    """Return a cached pixel-art tab icon with native selected, hover and disabled states."""
    if name not in _VALID_NAMES:
        raise ValueError(f"Unknown story icon: {name}")
    size = max(12, int(size))
    palette_key = (
        COLORS["text"], COLORS["cedar_dark"], COLORS["disabled"],
        COLORS["rule"], COLORS["nav_icon"], COLORS["nav_icon_detail"],
        COLORS["paper"], COLORS["gold_soft"], COLORS["accent"],
        COLORS["primary"], COLORS["gold"],
    )
    cache_key = (name, size, palette_key)
    cached = _ICON_CACHE.get(cache_key)
    if cached is not None:
        return cached
    icon = QIcon()
    for mode in (QIcon.Mode.Normal, QIcon.Mode.Active, QIcon.Mode.Selected, QIcon.Mode.Disabled):
        for state in (QIcon.State.Off, QIcon.State.On):
            selected = state == QIcon.State.On or mode == QIcon.Mode.Selected
            if mode == QIcon.Mode.Disabled:
                ink, accent, fill = COLORS["disabled"], COLORS["rule"], None
            elif selected:
                ink, accent, fill = COLORS["text"], _selected_accent(name), COLORS["gold_soft"]
            elif mode == QIcon.Mode.Active:
                ink, accent, fill = COLORS["text"], COLORS["cedar_dark"], COLORS["paper"]
            else:
                ink, accent, fill = COLORS["nav_icon"], COLORS["nav_icon_detail"], COLORS["paper"]
            for ratio in (1, 2):
                pixmap = _render_pixmap(name, size, ratio, ink, accent, fill)
                icon.addPixmap(pixmap, mode, state)
    if len(_ICON_CACHE) >= 64:
        _ICON_CACHE.clear()
    _ICON_CACHE[cache_key] = icon
    return icon


def _selected_accent(name: str) -> str:
    if name in ("relationships", "events", "purpose"):
        return COLORS["accent"]
    if name in ("rehearse", "trigger"):
        return COLORS["primary"]
    return COLORS["gold"]


def _render_pixmap(name: str, size: int, ratio: int, ink: str, accent: str, fill: str | None) -> QPixmap:
    physical = size * ratio
    if physical >= _GRID:
        cell = physical // _GRID
        offset = (physical - _GRID * cell) // 2
        pixmap = QPixmap(physical, physical)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        _draw_grid(painter, name, ink, accent, fill, cell, offset)
        painter.end()
        pixmap.setDevicePixelRatio(float(ratio))
        return pixmap

    base = QImage(_GRID, _GRID, QImage.Format.Format_ARGB32_Premultiplied)
    base.fill(Qt.GlobalColor.transparent)
    painter = QPainter(base)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    _draw_grid(painter, name, ink, accent, fill, 1, 0)
    painter.end()
    scaled = base.scaled(physical, physical, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
    pixmap = QPixmap.fromImage(scaled)
    pixmap.setDevicePixelRatio(float(ratio))
    return pixmap


def _draw_grid(painter, name, ink, accent, fill, cell, offset):
    def rect(x, y, width, height, color=ink):
        if color is not None:
            painter.fillRect(offset + x * cell, offset + y * cell, width * cell, height * cell, QColor(color))

    def outline(x, y, width, height, color=ink):
        rect(x, y, width, 1, color)
        rect(x, y + height - 1, width, 1, color)
        rect(x, y, 1, height, color)
        rect(x + width - 1, y, 1, height, color)

    def ring_circle(inset, color=ink, inner_fill=None):
        lo, hi = inset, _GRID - 1 - inset
        span = hi - lo + 1
        if inner_fill is not None and span > 4:
            rect(lo + 1, lo + 2, span - 2, span - 4, inner_fill)
            rect(lo + 2, lo + 1, span - 4, span - 2, inner_fill)
        rect(lo + 3, lo, span - 6, 1, color)
        rect(lo + 3, hi, span - 6, 1, color)
        rect(lo, lo + 3, 1, span - 6, color)
        rect(hi, lo + 3, 1, span - 6, color)
        for px, py in (
            (lo + 2, lo + 1), (lo + 1, lo + 2),
            (hi - 2, lo + 1), (hi - 1, lo + 2),
            (lo + 2, hi - 1), (lo + 1, hi - 2),
            (hi - 2, hi - 1), (hi - 1, hi - 2),
        ):
            rect(px, py, 1, 1, color)

    if name == "storyline":
        rect(5, 3, 4, 1, accent)
        rect(8, 4, 1, 2, accent)
        rect(8, 10, 1, 2, accent)
        rect(9, 12, 2, 1, accent)
        for x, y in ((1, 1), (6, 6), (11, 11)):
            rect(x + 1, y + 1, 2, 2, fill)
            outline(x, y, 4, 4)
        rect(7, 7, 2, 2, accent)
    elif name == "events":
        rect(5, 1, 10, 1, accent)
        rect(14, 2, 1, 10, accent)
        rect(2, 5, 8, 9, fill)
        outline(1, 4, 10, 11)
        rect(3, 7, 6, 1, accent)
        rect(3, 10, 5, 1)
        rect(3, 12, 4, 1)
    elif name == "relationships":
        rect(3, 2, 3, 3)
        rect(2, 6, 5, 3)
        rect(10, 2, 3, 3)
        rect(9, 6, 5, 3)
        rect(5, 11, 2, 1, accent)
        rect(9, 11, 2, 1, accent)
        rect(5, 12, 6, 1, accent)
        rect(6, 13, 4, 1, accent)
        rect(7, 14, 2, 1, accent)
    elif name == "purpose":
        ring_circle(1, ink, fill)
        outline(5, 5, 6, 6)
        rect(5, 5, 1, 1, fill)
        rect(10, 5, 1, 1, fill)
        rect(5, 10, 1, 1, fill)
        rect(10, 10, 1, 1, fill)
        rect(7, 7, 2, 2, accent)
        for x, y in ((9, 6), (10, 5), (11, 4), (12, 3), (13, 2)):
            rect(x, y, 1, 1, accent)
        rect(11, 2, 2, 1, accent)
        rect(13, 3, 1, 2, accent)
    elif name == "trigger":
        rect(10, 3, 3, 10, fill)
        rect(9, 2, 5, 1)
        rect(13, 2, 1, 12)
        rect(9, 13, 5, 1)
        rect(2, 7, 8, 2, accent)
        rect(8, 5, 1, 6, accent)
        rect(9, 6, 1, 4, accent)
        rect(10, 7, 1, 2, accent)
    elif name == "scene":
        rect(2, 3, 12, 10, fill)
        outline(1, 2, 14, 12)
        rect(2, 5, 12, 1, accent)
        for x in (4, 8, 11):
            rect(x, 3, 1, 2, accent)
        rect(7, 7, 2, 2)
        rect(6, 10, 4, 2)
        rect(5, 11, 6, 1)
    elif name == "aftermath":
        rect(2, 7, 2, 2, fill)
        outline(1, 6, 4, 4)
        rect(5, 7, 3, 2, accent)
        rect(7, 3, 1, 10, accent)
        rect(8, 3, 3, 1, accent)
        rect(8, 12, 3, 1, accent)
        rect(12, 2, 2, 2, accent)
        outline(11, 1, 4, 4)
        rect(12, 12, 2, 2, fill)
        outline(11, 11, 4, 4)
    else:
        ring_circle(1, ink, fill)
        rect(6, 4, 1, 8, accent)
        rect(7, 5, 2, 6, accent)
        rect(9, 6, 1, 4, accent)
        rect(10, 7, 1, 2, accent)
