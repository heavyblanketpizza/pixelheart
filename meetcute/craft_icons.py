"""Original Stardew-inspired integer-grid pixel art icons, seals, medallions, and placeholders."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap

from .skin import COLORS

_ICON_CACHE: dict[tuple, QIcon] = {}
_PIXMAP_CACHE: dict[tuple, QPixmap] = {}
_MAX_ICON_CACHE = 128
_MAX_PIXMAP_CACHE = 256

# Crisp Stardew accent tints that complement skin.COLORS for micro pixel art.
_ART_ACCENTS = {
    "skin": "#f0c59b",
    "skin_shade": "#d49b72",
    "sky": "#558eb8",
    "sky_light": "#89bddb",
    "terracotta": "#c45f3e",
    "blossom_outline": "#b85c6b",
    "blossom_mid": "#e88b9b",
    "blossom_light": "#f7c4ce",
    "russet_outline": "#783d1d",
    "russet_mid": "#cc5a28",
    "russet_light": "#eb943b",
    "frost_outline": "#4c839e",
    "frost_light": "#9ed3e6",
}

_SIDEBAR_OPEN_ROWS = (
    "................",
    "................",
    ".oooooooooooooo.",
    "owwwwwoffffffffo",
    "owWWwwoffffffffo",
    "owWWwwoffffifffo",
    "owWWwwofffiifffo",
    "owWWwwoffiiffffo",
    "owWWwwofiifffffo",
    "owWWwwoffiiffffo",
    "owWWwwofffiifffo",
    "owWWwwoffffifffo",
    "owwwwwoffffffffo",
    "owwwwwoffffffffo",
    ".oooooooooooooo.",
    "................",
)

_SIDEBAR_COLLAPSED_ROWS = (
    "................",
    "................",
    ".oooooooooooooo.",
    "offfoffffffffffo",
    "offfdffffffffffo",
    "offfoffffifffffo",
    "offfdffffiiffffo",
    "offfofffffiifffo",
    "offfdffffffiiffo",
    "offfofffffiifffo",
    "offfdffffiiffffo",
    "offfoffffifffffo",
    "offfdffffffffffo",
    "offfoffffffffffo",
    ".oooooooooooooo.",
    "................",
)

_SPARKLE_ROWS = (
    "................",
    "............b...",
    "...........bGb..",
    "..........bGPGb.",
    "......b....bGb..",
    ".....bGb....b...",
    ".....bGb........",
    "....bGLGb.......",
    ".bbbGLPLGbbb....",
    "bGGGLPPPLGGGb...",
    ".bbbGLPLGbbb....",
    "....bGGGb.......",
    ".....bGb........",
    ".....bGb........",
    "......b.........",
    "................",
)

_SEAL_DONE_ROWS = (
    "................",
    "....bbbbbbbb....",
    "..bbHHHHHHHHbb..",
    ".bHHggggggggHHb.",
    ".bHggggggggggHb.",
    "bggggggggggPPggb",
    "bgggggggggPPPggb",
    "bggPPggggPPPgggb",
    "bggPPPggPPPggggb",
    "bgggPPPPPPgggggb",
    "bggggPPPPggggggb",
    ".bggggPPggggggb.",
    ".bggggggggggggb.",
    "..bbggggggggbb..",
    "....bbbbbbbb....",
    "................",
)

_SEAL_NEXT_ROWS = (
    "................",
    ".......bb.......",
    "......bGGb......",
    "......bLGb......",
    ".....bGLGGb.....",
    "....bGGLGGGb....",
    "..bbGLLPPLGGbb..",
    ".bGGGLPPPLGGGGb.",
    ".bGGGLPPPLGGGGb.",
    "..bbGLLGGGGGbb..",
    "....bGGGGGGb....",
    ".....bGGGGb.....",
    "......bGGb......",
    "......bGGb......",
    ".......bb.......",
    "................",
)

_SEAL_TODO_ROWS = (
    "................",
    "................",
    "................",
    ".....oooooo.....",
    "....oppppppo....",
    "...oppppppppo...",
    "...oppppppppo...",
    "...oppppppppo...",
    "...oppppppppo...",
    "...oppppppppo...",
    "...oppppppppo...",
    "....oppppppo....",
    ".....oooooo.....",
    "................",
    "................",
    "................",
)

# 11x11 bespoke emblems centered inside the 15x15 chamfered step medallion.
_MEDALLION_EMBLEMS: dict[str, tuple[str, ...]] = {
    "identity": (
        "...kkkkk...",
        "..kkkkkkk..",
        "..kfffffk..",
        "..kfkfkfk..",
        "..kfffffk..",
        "...sfffs...",
        "..opppppo..",
        ".oBbpBpbBo.",
        ".oBbbbbbBo.",
        ".obbbbbbbo.",
        "..ooooooo..",
    ),
    "dialogue": (
        "........yY.",
        ".oooooooyYo",
        "oppppppyYo.",
        "opWWppyYo..",
        "oppppyyopo.",
        "opWWpkoppo.",
        "oppppppppo.",
        ".oopoooooo.",
        "..oo.......",
        "..o........",
        "...........",
    ),
    "schedule": (
        "....oyo....",
        "...oyyyo...",
        "..ooyyyoo..",
        ".oyYpppYyo.",
        "oypppkpppyo",
        "oypppkpppyo",
        "oypppkrkkyo",
        "oypppppppyo",
        ".oyYpppYyo.",
        "..oyyyyyo..",
        "...ooooo...",
    ),
    "gifts": (
        "..oo...oo..",
        ".orRo.oRro.",
        "..orrrrro..",
        "ooooorooooo",
        "oYYYYrYYYYo",
        "ooooorooooo",
        ".oYyyryyyo.",
        ".oyyyryyyo.",
        ".oyyyryyyo.",
        ".oyyyryyyo.",
        ".ooooooooo.",
    ),
    "story": (
        ".........y.",
        "........yPy",
        ".ooo.ooo.y.",
        "orProrrro..",
        "orPrrrrRo..",
        "orrrrrrRo..",
        ".orrrrRo...",
        "..orrRo....",
        "...oRo.....",
        "....o......",
        "...........",
    ),
    "artwork": (
        "...........",
        "..ooooooo..",
        ".owyywggwo.",
        "owwyywggwwo",
        "owrrwwwwbbo",
        "owrrwwwwbbo",
        "owwwwwoowwo",
        ".owwwo.owo.",
        "..owwwooo..",
        "...oooo....",
        "...........",
    ),
    "home": (
        ".....o.....",
        "....oto.oo.",
        "...otttoWo.",
        "..otttttWo.",
        ".ottttttto.",
        "ooooooooooo",
        ".opppppppo.",
        ".opWWpYYpo.",
        ".opWWpYYpo.",
        ".opWWppppo.",
        ".ooooooooo.",
    ),
    "export": (
        ".....o.....",
        "....oyo....",
        "....oYo....",
        "ooooyYyoooo",
        "oYYyYPYyYYo",
        ".oyyYYYyyo.",
        "..oyyyyyo..",
        "..oyyoyyo..",
        ".oyyo.oyyo.",
        ".ooo...ooo.",
        "...........",
    ),
}

_DONE_CORNER_BADGE = (
    ".bbbb.",
    "bggggb",
    "bgggPb",
    "bPgPgb",
    "bgPggb",
    ".bbbb.",
)

_TASTE_ROWS: dict[str, tuple[str, ...]] = {
    "love": (
        "..............",
        "..oooo..oooo..",
        ".oRRRRooRRRRo.",
        "oRPPrrrrrrrrRo",
        "oRPrrrrrrrrrRo",
        "oRrrrrrrrrrrRo",
        "oRrrrrrrrrrrRo",
        ".oRrrrrrrrrRo.",
        "..oRrrrrrrRo..",
        "...oRrrrrRo...",
        "....oRrrRo....",
        ".....oRRo.....",
        "......oo......",
        "..............",
    ),
    "like": (
        "..............",
        "..ooo....ooo..",
        ".oGGgo..ogGGo.",
        "oGGgggoogggGGo",
        "ogggggoogggggo",
        ".oggggooggggo.",
        "..ooooGGoooo..",
        ".....oggo.....",
        ".....oggo.....",
        ".....oggo.....",
        ".....oggo.....",
        "....oWWWWo....",
        ".....oooo.....",
        "..............",
    ),
    "neutral": (
        "..............",
        "..oooooooooo..",
        ".ommmmmmmmmmo.",
        "ommmmmmmmmmmmo",
        "ommmmmmmmmmmmo",
        "ommmmmmmmmmmmo",
        "ommHHHHHHHHmmo",
        "ommHHHHHHHHmmo",
        "ommmmmmmmmmmmo",
        "ommmmmmmmmmmmo",
        "ommmmmmmmmmmmo",
        ".ommmmmmmmmmo.",
        "..oooooooooo..",
        "..............",
    ),
    "dislike": (
        "..............",
        "....ooooo.....",
        "...oHHHHHo....",
        ".oooHcccHooo..",
        "oHHccccccHHco.",
        "oHccccccccccco",
        "occccccccmmmmo",
        ".ommmmmmmmmmo.",
        "..oooooooooo..",
        "....oW...oW...",
        "...oWo..oWo...",
        "...oo...oo....",
        "..............",
        "..............",
    ),
    "hate": (
        "..............",
        ".ooo......ooo.",
        "oHHdo....odHHo",
        "oHdddo..odddHo",
        ".oddddooddddo.",
        "..oddddddddo..",
        "...oddddddo...",
        "...oddddddo...",
        "..oddddddddo..",
        ".oddddooddddo.",
        "oddddo..oddddo",
        "odddo....odddo",
        ".ooo......ooo.",
        "..............",
    ),
}

_SEASON_ROWS: dict[str, tuple[str, ...]] = {
    "spring": (
        "..............",
        ".....oooo.....",
        "....oPPppo....",
        "...oPPppppo...",
        ".oooPpppppooo.",
        "oPPppoyyoppppo",
        "oPpppyYYyppppo",
        "oPpppyYYyppppo",
        "oppppoyyoppppo",
        ".oooppppppooo.",
        "...oppppppo...",
        "....oppppo....",
        ".....oooo.....",
        "..............",
    ),
    "summer": (
        "......yy......",
        ".y....yy....y.",
        "..y..oooo..y..",
        "...ooYYYYoo...",
        "..oYPPYYYYYo..",
        "..oYPYYYYyyo..",
        "yyoYYYYyyyyoyy",
        "yyoYYYYyyyyoyy",
        "..oYYYyyyyyo..",
        "..oYyyyyyyyo..",
        "...ooyyyyoo...",
        "..y..oooo..y..",
        ".y....yy....y.",
        "......yy......",
    ),
    "fall": (
        "..............",
        ".....oLLo.....",
        "..oo.oLLo.oo..",
        ".oLLooLLooLLo.",
        ".oLrrLLLLrrLo.",
        "ooLrrrrrrrrLoo",
        "oLLrrrrrrrrLLo",
        ".orrrrrrrrrro.",
        "..oorrrrrroo..",
        "....ooRRoo....",
        "......oo......",
        "......oo......",
        ".....oo.......",
        "..............",
    ),
    "winter": (
        "......ff......",
        "....f.ff.f....",
        "..f..fIIf..f..",
        "...f.fIIf.f...",
        ".f..ffIIff..f.",
        "..ffIIPPIIff..",
        "ffIIfIPPIfIIff",
        "ffIIfIPPIfIIff",
        "..ffIIPPIIff..",
        ".f..ffIIff..f.",
        "...f.fIIf.f...",
        "..f..fIIf..f..",
        "....f.ff.f....",
        "......ff......",
    ),
}

_VILLAGER_BUST_ROWS = (
    ".............y..",
    "......oooo..yYy.",
    ".....ohHHho..y..",
    "....ohHHhhho....",
    "....ohhffhho....",
    "....ohffffho....",
    "....ohffffho....",
    "....osffffso....",
    ".....osffso.....",
    "......osso......",
    "....ooccccoo....",
    "...otTccccTto...",
    "..ottTTccTTtto..",
    "..otttTTTTttto..",
    "..otttttttttto..",
    "..oooooooooooo..",
)


def _colors_fingerprint() -> tuple[tuple[str, str], ...]:
    return tuple(COLORS.items())


def _normalize_dpr(dpr: float) -> float:
    return round(max(1.0, float(dpr)), 2)


def _store_pixmap(key: tuple, pixmap: QPixmap) -> QPixmap:
    if len(_PIXMAP_CACHE) >= _MAX_PIXMAP_CACHE:
        _PIXMAP_CACHE.clear()
    _PIXMAP_CACHE[key] = pixmap
    return pixmap


def _store_icon(key: tuple, icon: QIcon) -> QIcon:
    if len(_ICON_CACHE) >= _MAX_ICON_CACHE:
        _ICON_CACHE.clear()
    _ICON_CACHE[key] = icon
    return icon


def _paint_rows(
    painter: QPainter,
    rows: tuple[str, ...],
    palette: dict[str, str],
    cell: int,
    origin_x: int,
    origin_y: int,
) -> None:
    colors = {code: QColor(value) for code, value in palette.items()}
    for y, row in enumerate(rows):
        for x, code in enumerate(row):
            color = colors.get(code)
            if color is not None:
                painter.fillRect(origin_x + x * cell, origin_y + y * cell, cell, cell, color)


def _render_matrix(
    rows: tuple[str, ...],
    palette: dict[str, str],
    size: int,
    dpr: float = 1.0,
) -> QPixmap:
    logical = max(8, int(size))
    dpr_f = _normalize_dpr(dpr)
    physical = max(1, int(round(logical * dpr_f)))
    grid_h = len(rows)
    grid_w = len(rows[0]) if grid_h else 1
    grid = max(grid_w, grid_h)

    if physical >= grid:
        cell = physical // grid
        offset_x = (physical - grid_w * cell) // 2
        offset_y = (physical - grid_h * cell) // 2
        pixmap = QPixmap(physical, physical)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        _paint_rows(painter, rows, palette, cell, offset_x, offset_y)
        painter.end()
        pixmap.setDevicePixelRatio(dpr_f)
        return pixmap

    base = QImage(grid_w, grid_h, QImage.Format.Format_ARGB32_Premultiplied)
    base.fill(Qt.GlobalColor.transparent)
    painter = QPainter(base)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    _paint_rows(painter, rows, palette, 1, 0, 0)
    painter.end()
    scaled = base.scaled(
        physical,
        physical,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.FastTransformation,
    )
    pixmap = QPixmap.fromImage(scaled)
    pixmap.setDevicePixelRatio(dpr_f)
    return pixmap


def sidebar_toggle_icon(collapsed: bool, size: int = 18) -> QIcon:
    """Return a crisp pixel-art wooden panel frame icon for toggling the sidebar."""
    is_collapsed = bool(collapsed)
    logical = max(12, int(size))
    key = ("sidebar_toggle", is_collapsed, logical, _colors_fingerprint())
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached

    rows = _SIDEBAR_COLLAPSED_ROWS if is_collapsed else _SIDEBAR_OPEN_ROWS
    modes = (
        (
            QIcon.Mode.Normal,
            {
                "o": COLORS["nav_icon_detail"],
                "i": COLORS["text"],
                "w": COLORS["highlight"],
                "W": COLORS["cedar_mid"],
                "f": COLORS["paper"],
                "d": COLORS["rule"],
            },
        ),
        (
            QIcon.Mode.Active,
            {
                "o": COLORS["text"],
                "i": COLORS["cedar_dark"],
                "w": COLORS["gold_soft"],
                "W": COLORS["gold_rule"],
                "f": COLORS["paper"],
                "d": COLORS["rule_strong"],
            },
        ),
        (
            QIcon.Mode.Selected,
            {
                "o": COLORS["text"],
                "i": COLORS["cedar_dark"],
                "w": COLORS["gold_soft"],
                "W": COLORS["gold_rule"],
                "f": COLORS["paper"],
                "d": COLORS["rule_strong"],
            },
        ),
        (
            QIcon.Mode.Disabled,
            {
                "o": COLORS["disabled"],
                "i": COLORS["disabled"],
                "w": COLORS["page"],
                "W": COLORS["rule"],
                "f": COLORS["page"],
                "d": COLORS["rule"],
            },
        ),
    )

    icon = QIcon()
    for mode, palette in modes:
        for ratio in (1.0, 2.0):
            icon.addPixmap(_render_matrix(rows, palette, logical, ratio), mode)
    return _store_icon(key, icon)


def sparkle_icon(size: int = 16) -> QIcon:
    """Return a Stardew golden 4-point pixel star with secondary sparkle."""
    logical = max(12, int(size))
    key = ("sparkle", logical, _colors_fingerprint())
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached

    modes = (
        (
            QIcon.Mode.Normal,
            {
                "b": COLORS["gold_ink"],
                "G": COLORS["gold"],
                "L": COLORS["wood_lip"],
                "P": COLORS["paper"],
            },
        ),
        (
            QIcon.Mode.Active,
            {
                "b": COLORS["wood_outer"],
                "G": COLORS["gold"],
                "L": COLORS["wood_lip"],
                "P": COLORS["paper"],
            },
        ),
        (
            QIcon.Mode.Selected,
            {
                "b": COLORS["wood_outer"],
                "G": COLORS["gold"],
                "L": COLORS["wood_lip"],
                "P": COLORS["paper"],
            },
        ),
        (
            QIcon.Mode.Disabled,
            {
                "b": COLORS["disabled"],
                "G": COLORS["rule"],
                "L": COLORS["highlight"],
                "P": COLORS["page"],
            },
        ),
    )

    icon = QIcon()
    for mode, palette in modes:
        for ratio in (1.0, 2.0):
            icon.addPixmap(_render_matrix(_SPARKLE_ROWS, palette, logical, ratio), mode)
    return _store_icon(key, icon)


def completion_seal_pixmap(state: str, size: int = 16, dpr: float = 1.0) -> QPixmap:
    """Return a crisp completion seal pixmap for 'done', 'next', or 'todo'."""
    normalized = state if state in ("done", "next", "todo") else "todo"
    logical = max(10, int(size))
    dpr_f = _normalize_dpr(dpr)
    key = ("completion_seal", normalized, logical, dpr_f, _colors_fingerprint())
    cached = _PIXMAP_CACHE.get(key)
    if cached is not None:
        return cached

    if normalized == "done":
        rows = _SEAL_DONE_ROWS
        palette = {
            "b": COLORS["primary_border"],
            "g": COLORS["primary"],
            "H": COLORS["primary_hover"],
            "P": COLORS["paper"],
        }
    elif normalized == "next":
        rows = _SEAL_NEXT_ROWS
        palette = {
            "b": COLORS["gold_ink"],
            "G": COLORS["gold"],
            "L": COLORS["wood_lip"],
            "P": COLORS["paper"],
        }
    else:
        rows = _SEAL_TODO_ROWS
        palette = {
            "o": COLORS["nav_icon_detail"],
            "p": COLORS["highlight"],
        }

    return _store_pixmap(key, _render_matrix(rows, palette, logical, dpr_f))


def _medallion_palette(lit: bool) -> dict[str, str]:
    if lit:
        return {
            "o": COLORS["wood_outer"],
            "k": COLORS["text"],
            "f": _ART_ACCENTS["skin"],
            "s": _ART_ACCENTS["skin_shade"],
            "b": _ART_ACCENTS["sky"],
            "B": _ART_ACCENTS["sky_light"],
            "g": COLORS["primary"],
            "G": COLORS["success_rule"],
            "y": COLORS["gold"],
            "Y": COLORS["wood_lip"],
            "r": COLORS["accent"],
            "R": COLORS["accent_text"],
            "t": _ART_ACCENTS["terracotta"],
            "w": COLORS["wood_mid"],
            "W": COLORS["cedar_dark"],
            "p": COLORS["paper"],
            "P": COLORS["paper"],
        }
    return {
        "o": COLORS["muted"],
        "k": COLORS["muted"],
        "f": COLORS["paper"],
        "s": COLORS["rule"],
        "b": COLORS["rule_strong"],
        "B": COLORS["cedar_mid"],
        "g": COLORS["rule_strong"],
        "G": COLORS["cedar_mid"],
        "y": COLORS["wood_mid"],
        "Y": COLORS["highlight"],
        "r": COLORS["cedar_dark"],
        "R": COLORS["muted"],
        "t": COLORS["cedar_dark"],
        "w": COLORS["cedar_mid"],
        "W": COLORS["muted"],
        "p": COLORS["page"],
        "P": COLORS["paper"],
    }


def _medallion_frame_rows() -> tuple[str, ...]:
    """15x15 chamfered pixel tile with subtle top inner sheen."""
    return (
        ".bbbbbbbbbbbbb.",
        "bHHHHHHHHHHHHHb",
        "biiiiiiiiiiiiib",
        "biiiiiiiiiiiiib",
        "biiiiiiiiiiiiib",
        "biiiiiiiiiiiiib",
        "biiiiiiiiiiiiib",
        "biiiiiiiiiiiiib",
        "biiiiiiiiiiiiib",
        "biiiiiiiiiiiiib",
        "biiiiiiiiiiiiib",
        "biiiiiiiiiiiiib",
        "biiiiiiiiiiiiib",
        "biiiiiiiiiiiiib",
        ".bbbbbbbbbbbbb.",
    )


_MEDALLION_TILE = _medallion_frame_rows()


def step_medallion_pixmap(section_key: str, state: str = "todo", size: int = 30, dpr: float = 1.0) -> QPixmap:
    """Return a handcrafted Stardew pixel medallion for a journey section and state."""
    key_name = section_key if section_key in _MEDALLION_EMBLEMS else "export"
    normalized = state if state in ("done", "next", "todo", "optional") else "todo"
    logical = max(15, int(size))
    dpr_f = _normalize_dpr(dpr)
    cache_key = ("step_medallion", key_name, normalized, logical, dpr_f, _colors_fingerprint())
    cached = _PIXMAP_CACHE.get(cache_key)
    if cached is not None:
        return cached

    if normalized == "done":
        frame_palette = {
            "b": COLORS["primary"],
            "i": COLORS["success_soft"],
            "H": COLORS["paper"],
        }
        lit = True
    elif normalized == "next":
        frame_palette = {
            "b": COLORS["gold"],
            "i": COLORS["gold_soft"],
            "H": COLORS["paper"],
        }
        lit = True
    elif normalized == "optional":
        frame_palette = {
            "b": COLORS["rule"],
            "i": COLORS["page"],
            "H": COLORS["paper"],
        }
        lit = False
    else:
        frame_palette = {
            "b": COLORS["rule"],
            "i": COLORS["highlight"],
            "H": COLORS["paper"],
        }
        lit = False

    emblem_rows = _MEDALLION_EMBLEMS[key_name]
    emblem_palette = _medallion_palette(lit)
    badge_palette = {
        "b": COLORS["primary_border"],
        "g": COLORS["primary"],
        "P": COLORS["paper"],
    }

    physical = max(1, int(round(logical * dpr_f)))
    grid = 15

    def paint_all(painter: QPainter, cell: int, ox: int, oy: int) -> None:
        _paint_rows(painter, _MEDALLION_TILE, frame_palette, cell, ox, oy)
        _paint_rows(painter, emblem_rows, emblem_palette, cell, ox + 2 * cell, oy + 2 * cell)
        if normalized == "done":
            _paint_rows(painter, _DONE_CORNER_BADGE, badge_palette, cell, ox + 9 * cell, oy + 9 * cell)

    if physical >= grid:
        cell = physical // grid
        offset = (physical - grid * cell) // 2
        pixmap = QPixmap(physical, physical)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        paint_all(painter, cell, offset, offset)
        painter.end()
        pixmap.setDevicePixelRatio(dpr_f)
        return _store_pixmap(cache_key, pixmap)

    base = QImage(grid, grid, QImage.Format.Format_ARGB32_Premultiplied)
    base.fill(Qt.GlobalColor.transparent)
    painter = QPainter(base)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    paint_all(painter, 1, 0, 0)
    painter.end()
    scaled = base.scaled(
        physical,
        physical,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.FastTransformation,
    )
    pixmap = QPixmap.fromImage(scaled)
    pixmap.setDevicePixelRatio(dpr_f)
    return _store_pixmap(cache_key, pixmap)


def _taste_palette(taste: str, *, disabled: bool = False) -> dict[str, str]:
    if disabled:
        return {
            "o": COLORS["disabled"],
            "r": COLORS["rule"],
            "R": COLORS["disabled"],
            "P": COLORS["page"],
            "g": COLORS["rule"],
            "G": COLORS["highlight"],
            "W": COLORS["disabled"],
            "H": COLORS["page"],
            "c": COLORS["rule"],
            "m": COLORS["disabled"],
            "d": COLORS["rule"],
        }
    if taste == "love":
        return {
            "o": COLORS["danger_dark"],
            "r": COLORS["accent"],
            "R": COLORS["accent_text"],
            "P": COLORS["paper"],
        }
    if taste == "like":
        return {
            "o": COLORS["primary_border"],
            "g": COLORS["primary"],
            "G": COLORS["success_rule"],
            "W": COLORS["cedar_dark"],
        }
    if taste == "neutral":
        return {"o": COLORS["muted"], "m": COLORS["rule_strong"], "H": COLORS["paper"]}
    if taste == "dislike":
        return {
            "o": COLORS["muted"],
            "H": COLORS["paper"],
            "c": COLORS["cedar_mid"],
            "m": COLORS["rule_strong"],
            "W": COLORS["warning"],
        }
    return {
        "o": COLORS["danger_dark"],
        "d": COLORS["danger"],
        "H": COLORS["accent_rule"],
    }


def taste_pixmap(taste: str, size: int = 14, dpr: float = 1.0) -> QPixmap:
    """Return a crisp pixel-art gift taste emblem."""
    normalized = taste if taste in _TASTE_ROWS else "love"
    logical = max(10, int(size))
    dpr_f = _normalize_dpr(dpr)
    key = ("taste_pixmap", normalized, logical, dpr_f, _colors_fingerprint())
    cached = _PIXMAP_CACHE.get(key)
    if cached is not None:
        return cached
    return _store_pixmap(
        key,
        _render_matrix(_TASTE_ROWS[normalized], _taste_palette(normalized), logical, dpr_f),
    )


def taste_icon(taste: str, size: int = 14) -> QIcon:
    """Return a crisp DPR-aware QIcon for a gift taste category."""
    normalized = taste if taste in _TASTE_ROWS else "love"
    logical = max(10, int(size))
    key = ("taste_icon", normalized, logical, _colors_fingerprint())
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached

    icon = QIcon()
    normal_palette = _taste_palette(normalized)
    disabled_palette = _taste_palette(normalized, disabled=True)
    rows = _TASTE_ROWS[normalized]
    for mode, palette in (
        (QIcon.Mode.Normal, normal_palette),
        (QIcon.Mode.Active, normal_palette),
        (QIcon.Mode.Selected, normal_palette),
        (QIcon.Mode.Disabled, disabled_palette),
    ):
        for ratio in (1.0, 2.0):
            icon.addPixmap(_render_matrix(rows, palette, logical, ratio), mode)
    return _store_icon(key, icon)


def season_emblem_pixmap(season: str, size: int = 14, dpr: float = 1.0) -> QPixmap:
    """Return a crisp pixel-art season emblem ('spring', 'summer', 'fall', 'winter')."""
    normalized = str(season or "").strip().lower()
    if normalized not in _SEASON_ROWS:
        normalized = "spring"
    logical = max(10, int(size))
    dpr_f = _normalize_dpr(dpr)
    key = ("season_emblem", normalized, logical, dpr_f, _colors_fingerprint())
    cached = _PIXMAP_CACHE.get(key)
    if cached is not None:
        return cached

    if normalized == "spring":
        palette = {
            "o": _ART_ACCENTS["blossom_outline"],
            "p": _ART_ACCENTS["blossom_mid"],
            "P": _ART_ACCENTS["blossom_light"],
            "y": COLORS["gold"],
            "Y": COLORS["paper"],
        }
    elif normalized == "summer":
        palette = {
            "o": COLORS["gold_ink"],
            "y": COLORS["gold"],
            "Y": COLORS["wood_lip"],
            "P": COLORS["paper"],
        }
    elif normalized == "fall":
        palette = {
            "o": _ART_ACCENTS["russet_outline"],
            "r": _ART_ACCENTS["russet_mid"],
            "R": COLORS["wood_outer"],
            "L": _ART_ACCENTS["russet_light"],
        }
    else:
        palette = {
            "f": _ART_ACCENTS["frost_outline"],
            "I": _ART_ACCENTS["frost_light"],
            "P": COLORS["paper"],
        }

    return _store_pixmap(key, _render_matrix(_SEASON_ROWS[normalized], palette, logical, dpr_f))


def villager_placeholder_pixmap(size: int, dpr: float = 1.0) -> QPixmap:
    """Return a warm Stardew portrait mat with a crisp pixel-art villager silhouette."""
    logical = max(16, int(size))
    dpr_f = _normalize_dpr(dpr)
    key = ("villager_placeholder", logical, dpr_f, _colors_fingerprint())
    cached = _PIXMAP_CACHE.get(key)
    if cached is not None:
        return cached

    physical = max(16, int(round(logical * dpr_f)))
    px = max(1, int(round(dpr_f)))
    pixmap = QPixmap(physical, physical)
    pixmap.fill(QColor(COLORS["highlight"]))

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)

    # Subtle inner 1-logical-px chamfered bevel frame inside the warm mat.
    inset = max(px, int(round(2 * dpr_f)))
    span = physical - 2 * inset
    if span > 4 * px:
        border = QColor(COLORS["rule"])
        corner = QColor(COLORS["cedar_mid"])
        sheen = QColor(COLORS["paper"])
        painter.fillRect(inset + px, inset, span - 2 * px, px, border)
        painter.fillRect(inset + px, inset + span - px, span - 2 * px, px, border)
        painter.fillRect(inset, inset + px, px, span - 2 * px, border)
        painter.fillRect(inset + span - px, inset + px, px, span - 2 * px, border)
        painter.fillRect(inset + px, inset + px, span - 2 * px, px, sheen)
        for cx, cy in (
            (inset + px, inset + px),
            (inset + span - 2 * px, inset + px),
            (inset + px, inset + span - 2 * px),
            (inset + span - 2 * px, inset + span - 2 * px),
        ):
            painter.fillRect(cx, cy, px, px, corner)

    bust_palette = {
        "o": COLORS["cedar_dark"],
        "h": COLORS["nav_icon"],
        "H": COLORS["nav_icon_detail"],
        "f": COLORS["paper"],
        "s": COLORS["selected"],
        "c": COLORS["dialogue_paper"],
        "t": COLORS["cedar_mid"],
        "T": COLORS["rule_strong"],
        "y": COLORS["gold"],
        "Y": COLORS["paper"],
    }

    inner = max(16, physical - 2 * (inset + 2 * px))
    cell = max(1, inner // 16)
    bust_px = 16 * cell
    origin_x = (physical - bust_px) // 2
    origin_y = max(inset + px, physical - inset - px - bust_px - max(0, (inner - bust_px) // 3))
    _paint_rows(painter, _VILLAGER_BUST_ROWS, bust_palette, cell, origin_x, origin_y)
    painter.end()

    pixmap.setDevicePixelRatio(dpr_f)
    return _store_pixmap(key, pixmap)
