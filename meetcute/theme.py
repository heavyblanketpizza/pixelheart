"""MEETC#TE's Stardew-inspired look: farmhouse cream, carved cedar, pixel font, and heart."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication


_HEART_ICON_CACHE: dict[int, QIcon] = {}
_READABLE_CANDIDATES = (
    ".AppleSystemUIFont",
    "Helvetica Neue",
    "Segoe UI",
    "Inter",
    "Noto Sans",
    "DejaVu Sans",
    "Liberation Sans",
    "Arial",
    "Helvetica",
)
_FIXED_CANDIDATES = (
    "Menlo",
    "SF Mono",
    "Monaco",
    "Consolas",
    "Cascadia Mono",
    "DejaVu Sans Mono",
    "Liberation Mono",
    "Courier New",
)


_HEART_PATTERN = (
    "..oo..oo..",
    ".ohhoohho.",
    "ohrrrrrrro",
    "orrrrrrrro",
    ".orrrrrro.",
    "..orrrro..",
    "...orro...",
    "....oo....",
)


def _heart_pixmap(size: int, dpr: int = 2) -> QPixmap:
    logical = max(8, int(size))
    physical = logical * dpr
    pixmap = QPixmap(physical, physical)
    pixmap.fill(Qt.GlobalColor.transparent)
    cell = max(1, physical // 12)
    offset_x = (physical - 10 * cell) // 2
    offset_y = (physical - 8 * cell) // 2
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    for y, row in enumerate(_HEART_PATTERN):
        for x, cell_code in enumerate(row):
            if cell_code != ".":
                color = {"o": "#6b231a", "h": "#fab79a", "r": "#cc4b39" if y < 4 else "#ae3526"}[cell_code]
                painter.fillRect(offset_x + x * cell, offset_y + y * cell, cell, cell, QColor(color))
    painter.end()
    pixmap.setDevicePixelRatio(float(dpr))
    return pixmap


def heart_icon(size=64):
    """Draw our own little pixel heart on an integer grid, with no external game artwork."""
    logical_key = max(8, int(size))
    cached = _HEART_ICON_CACHE.get(logical_key)
    if cached is not None:
        return cached
    icon = QIcon()
    sizes = {logical_key}
    if logical_key == 64:
        sizes.update((16, 24, 28, 32, 64))
    for logical in sorted(sizes):
        for dpr in (1, 2):
            icon.addPixmap(_heart_pixmap(logical, dpr=dpr))
    if len(_HEART_ICON_CACHE) >= 32:
        _HEART_ICON_CACHE.clear()
    _HEART_ICON_CACHE[logical_key] = icon
    return icon


def _pick_readable_family(preferred: str) -> str:
    installed = set(QFontDatabase.families())
    if preferred in installed:
        return preferred
    for candidate in _READABLE_CANDIDATES:
        if candidate in installed:
            return candidate
    return preferred


def fixed_font_family() -> str:
    """Return an installed fixed-width font family, avoiding missing 'Monospace' aliases."""
    installed_lower = {name.casefold(): name for name in QFontDatabase.families()}
    fixed = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family().strip()
    if fixed and fixed.casefold() != "monospace" and fixed.casefold() in installed_lower:
        return installed_lower[fixed.casefold()]
    for candidate in _FIXED_CANDIDATES:
        matched = installed_lower.get(candidate.casefold())
        if matched:
            return matched
    if fixed and fixed.casefold() != "monospace":
        return fixed
    return _pick_readable_family("Courier New")


def fixed_font(*, pixel_size: int | None = None, point_size: int | None = None) -> QFont:
    """Build a monospace QFont backed by a real installed fixed-width font family."""
    family = fixed_font_family()
    font = QFont(family) if family else QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    font.setStyleHint(QFont.StyleHint.TypeWriter)
    if pixel_size is not None:
        font.setPixelSize(int(pixel_size))
    elif point_size is not None:
        font.setPointSize(int(point_size))
    return font


def ensure_readable_font(app: QApplication | None, *, pixel_size: int | None = None) -> QFont | None:
    """Apply an installed readable UI font so Qt never resolves a missing 'Sans Serif' family."""
    if app is None:
        return None
    from .skin import READABLE_FAMILY, easy_read_enabled

    family = _pick_readable_family(READABLE_FAMILY)
    size = (15 if easy_read_enabled() else 13) if pixel_size is None else int(pixel_size)
    font = QFont(family)
    font.setPixelSize(size)
    for tag in ("liga", "clig", "dlig"):
        font.setFeature(QFont.Tag(tag), 0)
    if app.font() != font:
        app.setFont(font)
    return font


_UNSET = object()


def apply_theme(app: QApplication, *, content_root=_UNSET):
    """Apply the paper look, borrowing hearts and lettering from the connected game."""
    from .skin import (
        COLORS, build_stylesheet, can_reuse_pieces, current_pieces,
        easy_read_enabled, refresh_pieces,
    )
    if content_root is _UNSET:
        from .game_connection import game_connection
        content_root = game_connection().content_root()
    pieces = current_pieces() if can_reuse_pieces(content_root) else refresh_pieces(content_root)
    easy = easy_read_enabled()
    stylesheet = build_stylesheet(pieces, easy_read=easy)
    if app.style().objectName().casefold() != "fusion":
        app.setStyle("Fusion")
    palette = QPalette()
    colors = {
        QPalette.ColorRole.Window: COLORS["page"],
        QPalette.ColorRole.WindowText: COLORS["text"],
        QPalette.ColorRole.Base: COLORS["paper"],
        QPalette.ColorRole.AlternateBase: COLORS["highlight"],
        QPalette.ColorRole.Text: COLORS["text"],
        QPalette.ColorRole.Button: COLORS["page"],
        QPalette.ColorRole.ButtonText: COLORS["text"],
        QPalette.ColorRole.Highlight: COLORS["selection"],
        QPalette.ColorRole.HighlightedText: COLORS["text"],
        QPalette.ColorRole.PlaceholderText: COLORS["placeholder"],
        QPalette.ColorRole.ToolTipBase: COLORS["paper"],
        QPalette.ColorRole.ToolTipText: COLORS["text"],
        QPalette.ColorRole.Link: COLORS["link"],
    }
    for role, color in colors.items():
        palette.setColor(role, QColor(color))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(COLORS["disabled"]))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(COLORS["disabled"]))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(COLORS["disabled"]))
    app.setPalette(palette)
    ensure_readable_font(app, pixel_size=15 if easy else 13)
    app.setWindowIcon(heart_icon())
    if app.styleSheet() != stylesheet:
        app.setStyleSheet(stylesheet)
