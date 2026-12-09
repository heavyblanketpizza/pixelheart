"""MEETC#TE's Stardew-inspired farmhouse parchment menu pieces, plus game borrows.

The paper pieces are drawn originally. When a game is connected, its hearts, bold
lettering (re-inked to match) and Cursors atlas are copied into a private per-user
cache; only coordinates ship with MEETC#TE. Coordinates were identified by
inspecting decoded Stardew Valley 1.6.15 textures.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from PIL import Image

from .game_scene_assets import asset_path, load_texture

PIXEL_SCALE = 2

CACHE_VERSION = "5"
PAPER_VERSION = "6"

GAME_PIECES = {
    "heart_full": ("LooseSprites/Cursors", (211, 428, 7, 6)),
    "heart_empty": ("LooseSprites/Cursors", (218, 428, 7, 6)),
}
FONT_ASSET = "LooseSprites/font_bold"
CURSORS_ASSET = "LooseSprites/Cursors"
REQUIRED_ROLES = (
    "panel", "panel_hover", "panel_drop", "panel_spotlight", "brand_plaque",
    "sidebar", "sidebar_card", "nav_selected",
    "tab", "tab_idle",
    "button", "button_hover", "button_pressed", "button_disabled",
    "button_primary", "button_primary_hover", "button_primary_pressed", "button_primary_disabled",
    "button_danger", "button_danger_hover", "button_danger_pressed", "button_danger_disabled",
    "milestone", "milestone_checked",
    "textbox", "textbox_focus", "textbox_error",
    "dropdown_arrow", "dropdown_arrow_light", "spin_up", "spin_down",
    "checkbox_off", "checkbox_on", "checkbox_off_disabled", "checkbox_on_disabled",
    "radio_off", "radio_on", "radio_off_disabled", "radio_on_disabled",
    "scroll_thumb", "scroll_track", "heart_full", "heart_empty",
)


INK = "#311f13"
PAPER, INPUT_FILL, PAGE, SIDEBAR = "#fffcf5", "#ffffff", "#f8f2e4", "#e9d7b9"
PANEL_RULE, PANEL_CORNER, PANEL_BEVEL = "#d4be98", "#dec9a4", "#e8d8ba"
PANEL_HOVER_RULE, PANEL_HOVER_TOP, PANEL_HOVER_BEVEL = "#c29e6c", "#fffdf7", "#e2cfa9"
PANEL_DROP_TOP, PANEL_DROP_BEVEL = "#fffbf0", "#edd69c"
SPOTLIGHT_RULE, SPOTLIGHT_CORNER, SPOTLIGHT_FILL, SPOTLIGHT_BEVEL = "#caa566", "#d4b276", "#fffcf3", "#e8d6b2"
GOLD, GOLD_LIGHT, GOLD_CROWN_SOFT = "#d4922a", "#f1cc7a", "#f0c975"
GOLD_SOFT, MILESTONE_TOP, MILESTONE_BEVEL = "#fdf4dc", "#fffaf0", "#ebd4a5"
SIDEBAR_CARD_RULE, SIDEBAR_CARD_CORNER, SIDEBAR_CARD_BEVEL = "#ab814e", "#ba905d", "#dfcaa6"
NAV_SELECTED_BEVEL = "#e5d3b2"
TAB_RULE, TAB_IDLE_TOP, TAB_IDLE_FILL = "#b69262", "#f7efe0", "#efe3cc"
CEDAR_BUTTON, CEDAR_DARK, CEDAR_PRESSED = "#a68253", "#8c5a2b", "#6d4620"
BUTTON_BEVEL, BUTTON_HOVER_FILL, BUTTON_HOVER_BEVEL = "#e6d5b4", "#faf3e5", "#decca9"
BUTTON_PRESSED_FILL, BUTTON_PRESSED_INSET, BUTTON_DISABLED_RULE = "#efe3cc", "#dbc8a3", "#dfd0b4"
PRIMARY, PRIMARY_BORDER, PRIMARY_TOP, PRIMARY_BOTTOM = "#2f6c3e", "#1f4b2a", "#448955", "#235530"
PRIMARY_HOVER, PRIMARY_HOVER_TOP, PRIMARY_HOVER_BOTTOM = "#367846", "#509861", "#296137"
PRIMARY_PRESSED, PRIMARY_PRESSED_BORDER, PRIMARY_PRESSED_TOP = "#245731", "#173a20", "#1b4426"
PRIMARY_DISABLED, PRIMARY_DISABLED_BORDER, PRIMARY_DISABLED_TOP, PRIMARY_DISABLED_BOTTOM = (
    "#738e75", "#5f7a62", "#84a086", "#678269",
)
DANGER, DANGER_RULE, DANGER_BEVEL = "#a83326", "#c97b6e", "#f3dfd9"
DANGER_HOVER, DANGER_HOVER_TOP, DANGER_HOVER_BEVEL = "#fbece8", "#fff5f2", "#ebcfc6"
DANGER_DARK, DANGER_PRESSED, DANGER_PRESSED_TOP = "#7d2219", "#f2d5cd", "#e3c4ba"
DANGER_DISABLED = "#dfb8b0"
FIELD_RULE, FIELD_SHADOW, FOCUS_INNER = "#bfa47c", "#f1e6d2", "#e6bc6e"
ERROR_INNER, ERROR_PAPER = "#e6aba1", "#fdf5f3"
CONTROL_RULE, RADIO_DISABLED_DOT = "#8c6d49", "#9f8a70"
THUMB_BORDER, THUMB_FILL, THUMB_TOP = "#b59568", "#c5a67a", "#d4b88d"
TRACK_BORDER, TRACK_FILL = "#e8dac0", "#efe3cc"
HEART_OUTLINE, HEART_HIGHLIGHT, HEART_FILL, HEART_SHADE = "#6b231a", "#fab79a", "#cc4b39", "#ae3526"
HEART_EMPTY_OUTLINE, HEART_EMPTY_FILL = "#a6875e", "#f5ead6"
HEART_FULL = (
    ".oo.oo.",
    "ohrorro",
    "orrrrro",
    ".orrdo.",
    "..odo..",
    "...o...",
)
HEART_EMPTY = (
    ".oo.oo.",
    "offoffo",
    "offfffo",
    ".offfo.",
    "..ofo..",
    "...o...",
)
RADIO = (
    "..ooooo..",
    ".offfffo.",
    "offfffffo",
    "offdddffo",
    "offdddffo",
    "offdddffo",
    "offfffffo",
    ".offfffo.",
    "..ooooo..",
)
SPIN_UP = (".......", "...o...", "..ooo..", ".ooooo.", ".......")
SPIN_DOWN = tuple(reversed(SPIN_UP))


@dataclass(frozen=True)
class UiPiece:
    path: Path
    margin: int


def _enlarged(image):
    return image.resize((image.width * PIXEL_SCALE, image.height * PIXEL_SCALE), Image.Resampling.NEAREST)


def _write(folder, images, margins):
    folder.mkdir(parents=True, exist_ok=True)
    rows = {}
    for role, image in images.items():
        image.save(folder / f"{role}.png", "PNG")
        rows[role] = [f"{role}.png", margins.get(role, 0)]
    (folder / "pieces.json").write_text(json.dumps(rows))


def _read(folder):
    try:
        rows = json.loads((folder / "pieces.json").read_text())
        pieces = {role: UiPiece(folder / name, int(margin)) for role, (name, margin) in rows.items()}
        return pieces if all(piece.path.is_file() for piece in pieces.values()) else None
    except (OSError, ValueError, TypeError):
        return None


def _inked(font):
    """The game's two-tone bold font as ink, with its drop shadow kept as a soft grey."""
    rgba = font.convert("RGBA")
    dark = rgba.convert("L").point(lambda value: 255 if value < 128 else 0)
    result = Image.composite(Image.new("RGBA", rgba.size, _rgb(INK)), Image.new("RGBA", rgba.size, _rgb(PANEL_RULE)), dark)
    result.putalpha(rgba.getchannel("A"))
    return result


def _publish(cache_root, name, images, margins):
    """Write into a staging folder, then rename, so a crash never leaves half a cache."""
    cache_root = Path(cache_root)
    cache_root.mkdir(parents=True, exist_ok=True)
    final = cache_root / name
    staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=cache_root))
    try:
        _write(staging, images, margins)
        if final.exists():
            shutil.rmtree(final)
        os.replace(staging, final)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return _read(final)


def _fingerprint(content):
    parts = [CACHE_VERSION]
    for asset in sorted({row[0] for row in GAME_PIECES.values()} | {FONT_ASSET, CURSORS_ASSET}):
        try:
            info = asset_path(content, asset).stat()
            parts.append(f"{asset}:{info.st_size}:{info.st_mtime_ns}")
        except (OSError, ValueError):
            parts.append(f"{asset}:missing")
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


def build_game_ui(content, cache_root):
    """Copy the game's hearts, re-inked bold font and Cursors atlas; missing pieces are simply absent."""
    try:
        content = Path(content).resolve(strict=True)
    except (OSError, RuntimeError, TypeError):
        return {}
    name = "game-" + _fingerprint(content)
    cached = _read(Path(cache_root) / name)
    if cached is not None:
        return cached
    textures, images = {}, {}

    def texture(asset):
        if asset not in textures:
            textures[asset] = load_texture(content, asset)[0]
        return textures[asset]

    for role, (asset, (x, y, width, height)) in GAME_PIECES.items():
        try:
            source = texture(asset)
        except (OSError, ValueError, RuntimeError):
            continue
        if x + width <= source.width and y + height <= source.height:
            images[role] = _enlarged(source.crop((x, y, x + width, y + height)))
    for role, asset, prepare in (("font", FONT_ASSET, _inked), ("cursors", CURSORS_ASSET, None)):
        try:
            images[role] = prepare(texture(asset)) if prepare else texture(asset)
        except (OSError, ValueError, RuntimeError):
            pass
    if not images:
        return {}
    return _publish(cache_root, name, images, {}) or {}


def _rgb(color):
    color = color.lstrip("#")
    return tuple(int(color[index:index + 2], 16) for index in (0, 2, 4)) + (255,)


def _pixel_box(
    size,
    outer,
    fill,
    *,
    inner_ring=None,
    corner_pixel=None,
    top=None,
    bottom=None,
    top_bar=(),
    cut_corners=True,
    cut_top_only=False,
    flat_bottom_fill=None,
):
    """Build a crisp pixel-chamfered 9-slice piece with closed inner corner pixels."""
    w, h = size
    image = Image.new("RGBA", (w, h), _rgb(fill))
    px = image.load()
    outer_c = _rgb(outer)
    bottom_c = outer_c if flat_bottom_fill is None else _rgb(flat_bottom_fill)

    for x in range(w):
        px[x, 0] = outer_c
        px[x, h - 1] = bottom_c
    for y in range(h):
        px[0, y] = outer_c
        px[w - 1, y] = outer_c

    if inner_ring is not None:
        ic = _rgb(inner_ring)
        for x in range(1, w - 1):
            px[x, 1] = ic
            px[x, h - 2] = ic
        for y in range(1, h - 1):
            px[1, y] = ic
            px[w - 2, y] = ic

    inset = 2 if inner_ring is not None else 1
    if top is not None:
        tc = _rgb(top)
        for x in range(inset, w - inset):
            px[x, inset] = tc
    if bottom is not None:
        bc = _rgb(bottom)
        for x in range(inset, w - inset):
            px[x, h - 1 - inset] = bc

    for row_idx, bar_hex in enumerate(top_bar):
        bar_c = _rgb(bar_hex)
        y = 1 + row_idx
        if y < h - 1:
            for x in range(1, w - 1):
                px[x, y] = bar_c

    if flat_bottom_fill is not None:
        px[0, h - 1] = outer_c
        px[w - 1, h - 1] = outer_c

    if cut_corners or cut_top_only:
        cc = _rgb(corner_pixel or outer)
        top_corners = ((0, 0, 1, 1), (w - 1, 0, w - 2, 1))
        bot_corners = () if cut_top_only else ((0, h - 1, 1, h - 2), (w - 1, h - 1, w - 2, h - 2))
        for cx, cy, ix, iy in (*top_corners, *bot_corners):
            px[cx, cy] = (0, 0, 0, 0)
            px[ix, iy] = cc

    return image


def _brand_plaque_piece():
    """5-ring carved walnut and honey-amber Stardew signpost frame for the brand plaque."""
    w, h = 24, 24
    image = Image.new("RGBA", (w, h), _rgb("#fdf6e4"))
    px = image.load()

    walnut = _rgb("#5c3018")
    honey = _rgb("#d79340")
    honey_hi = _rgb("#e5a854")
    honey_lo = _rgb("#b87528")
    butter = _rgb("#fae6b8")
    inner_seam = _rgb("#7c431f")
    peg = _rgb("#6d381a")

    for x in range(w):
        px[x, 0] = walnut
        px[x, h - 1] = walnut
    for y in range(h):
        px[0, y] = walnut
        px[w - 1, y] = walnut

    for x in range(1, w - 1):
        px[x, 1] = honey_hi
        px[x, h - 2] = honey_lo
    for y in range(1, h - 1):
        px[1, y] = honey
        px[w - 2, y] = honey_lo

    for x in range(2, w - 2):
        px[x, 2] = honey
        px[x, h - 3] = honey
    for y in range(2, h - 2):
        px[2, y] = honey
        px[w - 3, y] = honey

    for x in range(3, w - 3):
        px[x, 3] = butter
        px[x, h - 4] = honey_lo
    for y in range(3, h - 3):
        px[3, y] = butter
        px[w - 4, y] = honey_lo

    for x in range(4, w - 4):
        px[x, 4] = inner_seam
        px[x, h - 5] = inner_seam
    for y in range(4, h - 4):
        px[4, y] = inner_seam
        px[w - 5, y] = inner_seam

    for cx, cy, ix, iy, rx, ry in (
        (0, 0, 1, 1, 2, 2),
        (w - 1, 0, w - 2, 1, w - 3, 2),
        (0, h - 1, 1, h - 2, 2, h - 3),
        (w - 1, h - 1, w - 2, h - 2, w - 3, h - 3),
    ):
        px[cx, cy] = (0, 0, 0, 0)
        px[ix, iy] = walnut
        px[rx, ry] = peg

    return image


def _sidebar_tile_piece():
    """242x32 vertically tiled warm wood-parchment sidebar with 4px right-edge inlay."""
    w, h = 242, 32
    base = _rgb(SIDEBAR)
    grain_dark = _rgb("#e4d0b0")
    grain_light = _rgb("#eedec2")
    bevel_hi = _rgb("#f3e6cf")
    bead = _rgb("#d4b584")
    inlay = _rgb("#c9a26d")

    image = Image.new("RGBA", (w, h), base)
    px = image.load()

    for y in range(h):
        for x in range(0, w - 4):
            if y % 8 == 2 and (x + y * 3) % 19 < 5:
                px[x, y] = grain_dark
            elif y % 8 == 6 and (x + y * 5) % 23 < 4:
                px[x, y] = grain_light
            elif (x * 17 + y * 31) % 29 == 0:
                px[x, y] = grain_dark

    for y in range(h):
        px[w - 4, y] = bevel_hi
        px[w - 3, y] = bead
        px[w - 2, y] = inlay
        px[w - 1, y] = inlay

    return image


def _pattern(rows, palette):
    image = Image.new("RGBA", (len(rows[0]), len(rows)), (0, 0, 0, 0))
    for y, row in enumerate(rows):
        for x, cell in enumerate(row):
            if cell in palette:
                image.putpixel((x, y), _rgb(palette[cell]))
    return image


def _paper_art():
    """Farmhouse parchment, carved cedar, and meadow-sage 9-slice menu pieces."""
    def icon_box(ring, fill):
        return _enlarged(_pixel_box((9, 9), ring, fill, corner_pixel=ring))

    def checked_box(ring, fill, top=None):
        image = _pixel_box((9, 9), ring, fill, top=top, corner_pixel=ring)
        for point in ((2, 4), (2, 5), (3, 5), (3, 6), (4, 6), (4, 5), (5, 4), (5, 5), (6, 3), (6, 4)):
            image.putpixel(point, _rgb(PAPER))
        return _enlarged(image)

    def radio(ring, fill, dot=None):
        return _enlarged(_pattern(RADIO, {"o": ring, "f": fill, "d": dot or fill}))

    def arrow(color):
        image = Image.new("RGBA", (10, 11), (0, 0, 0, 0))
        for row, (start, end) in enumerate(((2, 8), (3, 7), (4, 6))):
            for x in range(start, end):
                image.putpixel((x, 4 + row), _rgb(color))
        return _enlarged(image)

    return {
        "panel": (_pixel_box((16, 16), PANEL_RULE, PAPER, corner_pixel=PANEL_CORNER, top=INPUT_FILL, bottom=PANEL_BEVEL), 5),
        "panel_hover": (
            _pixel_box(
                (16, 16),
                PANEL_HOVER_RULE,
                BUTTON_HOVER_FILL,
                corner_pixel=PANEL_HOVER_RULE,
                top=PANEL_HOVER_TOP,
                bottom=PANEL_HOVER_BEVEL,
            ),
            5,
        ),
        "panel_drop": (
            _pixel_box(
                (16, 16),
                GOLD,
                GOLD_SOFT,
                corner_pixel=GOLD,
                top=PANEL_DROP_TOP,
                bottom=PANEL_DROP_BEVEL,
            ),
            5,
        ),
        "panel_spotlight": (
            _pixel_box(
                (16, 16),
                SPOTLIGHT_RULE,
                SPOTLIGHT_FILL,
                corner_pixel=SPOTLIGHT_CORNER,
                top_bar=(GOLD, GOLD, GOLD_CROWN_SOFT),
                bottom=SPOTLIGHT_BEVEL,
            ),
            5,
        ),
        "brand_plaque": (_brand_plaque_piece(), 7),
        "sidebar": (_sidebar_tile_piece(), 0),
        "sidebar_card": (
            _pixel_box((16, 16), SIDEBAR_CARD_RULE, PAPER, corner_pixel=SIDEBAR_CARD_CORNER, top=INPUT_FILL, bottom=SIDEBAR_CARD_BEVEL),
            5,
        ),
        "nav_selected": (
            _pixel_box((16, 16), SIDEBAR_CARD_RULE, PAPER, corner_pixel=SIDEBAR_CARD_CORNER, top=INPUT_FILL, bottom=NAV_SELECTED_BEVEL),
            5,
        ),
        "tab": (
            _pixel_box(
                (16, 16),
                TAB_RULE,
                PAPER,
                corner_pixel=TAB_RULE,
                top_bar=(GOLD, GOLD_LIGHT),
                cut_top_only=True,
                flat_bottom_fill=PAPER,
            ),
            6,
        ),
        "tab_idle": (
            _pixel_box((16, 16), PANEL_RULE, TAB_IDLE_FILL, corner_pixel=PANEL_RULE, top=TAB_IDLE_TOP, cut_top_only=True),
            6,
        ),
        "button": (_pixel_box((16, 16), CEDAR_BUTTON, PAPER, corner_pixel=CEDAR_BUTTON, top=INPUT_FILL, bottom=BUTTON_BEVEL), 5),
        "button_hover": (
            _pixel_box((16, 16), CEDAR_DARK, BUTTON_HOVER_FILL, corner_pixel=CEDAR_DARK, top=PAPER, bottom=BUTTON_HOVER_BEVEL),
            5,
        ),
        "button_pressed": (
            _pixel_box((16, 16), CEDAR_PRESSED, BUTTON_PRESSED_FILL, corner_pixel=CEDAR_PRESSED, top=BUTTON_PRESSED_INSET),
            5,
        ),
        "button_disabled": (_pixel_box((16, 16), BUTTON_DISABLED_RULE, PAGE, corner_pixel=BUTTON_DISABLED_RULE), 5),
        "button_primary": (
            _pixel_box((16, 16), PRIMARY_BORDER, PRIMARY, corner_pixel=PRIMARY_BORDER, top=PRIMARY_TOP, bottom=PRIMARY_BOTTOM),
            5,
        ),
        "button_primary_hover": (
            _pixel_box(
                (16, 16),
                PRIMARY_BORDER,
                PRIMARY_HOVER,
                corner_pixel=PRIMARY_BORDER,
                top=PRIMARY_HOVER_TOP,
                bottom=PRIMARY_HOVER_BOTTOM,
            ),
            5,
        ),
        "button_primary_pressed": (
            _pixel_box(
                (16, 16),
                PRIMARY_PRESSED_BORDER,
                PRIMARY_PRESSED,
                corner_pixel=PRIMARY_PRESSED_BORDER,
                top=PRIMARY_PRESSED_TOP,
            ),
            5,
        ),
        "button_primary_disabled": (
            _pixel_box(
                (16, 16),
                PRIMARY_DISABLED_BORDER,
                PRIMARY_DISABLED,
                corner_pixel=PRIMARY_DISABLED_BORDER,
                top=PRIMARY_DISABLED_TOP,
                bottom=PRIMARY_DISABLED_BOTTOM,
            ),
            5,
        ),
        "button_danger": (
            _pixel_box((16, 16), DANGER_RULE, PAPER, corner_pixel=DANGER_RULE, top=INPUT_FILL, bottom=DANGER_BEVEL),
            5,
        ),
        "button_danger_hover": (
            _pixel_box((16, 16), DANGER, DANGER_HOVER, corner_pixel=DANGER, top=DANGER_HOVER_TOP, bottom=DANGER_HOVER_BEVEL),
            5,
        ),
        "button_danger_pressed": (
            _pixel_box((16, 16), DANGER_DARK, DANGER_PRESSED, corner_pixel=DANGER_DARK, top=DANGER_PRESSED_TOP),
            5,
        ),
        "button_danger_disabled": (_pixel_box((16, 16), DANGER_DISABLED, PAGE, corner_pixel=DANGER_DISABLED), 5),
        "milestone": (_pixel_box((16, 16), PANEL_RULE, PAPER, corner_pixel=PANEL_CORNER, top=INPUT_FILL, bottom=PANEL_BEVEL), 5),
        "milestone_checked": (
            _pixel_box((16, 16), HEART_FILL, GOLD_SOFT, corner_pixel=HEART_FILL, top=MILESTONE_TOP, bottom=MILESTONE_BEVEL),
            5,
        ),
        "textbox": (_pixel_box((16, 16), FIELD_RULE, INPUT_FILL, corner_pixel=FIELD_RULE, top=FIELD_SHADOW), 5),
        "textbox_focus": (_pixel_box((16, 16), CEDAR_DARK, INPUT_FILL, inner_ring=FOCUS_INNER, corner_pixel=CEDAR_DARK), 5),
        "textbox_error": (_pixel_box((16, 16), DANGER, ERROR_PAPER, inner_ring=ERROR_INNER, corner_pixel=DANGER), 5),
        "dropdown_arrow": (arrow(INK), 0),
        "dropdown_arrow_light": (arrow(PAPER), 0),
        "spin_up": (_enlarged(_pattern(SPIN_UP, {"o": INK})), 0),
        "spin_down": (_enlarged(_pattern(SPIN_DOWN, {"o": INK})), 0),
        "checkbox_off": (icon_box(CONTROL_RULE, INPUT_FILL), 0),
        "checkbox_on": (checked_box(PRIMARY_BORDER, PRIMARY, top=PRIMARY_TOP), 0),
        "checkbox_off_disabled": (icon_box(PANEL_RULE, PAGE), 0),
        "checkbox_on_disabled": (checked_box(PRIMARY_DISABLED_BORDER, PRIMARY_DISABLED), 0),
        "radio_off": (radio(CONTROL_RULE, INPUT_FILL), 0),
        "radio_on": (radio(PRIMARY_BORDER, INPUT_FILL, PRIMARY), 0),
        "radio_off_disabled": (radio(PANEL_RULE, PAGE), 0),
        "radio_on_disabled": (radio(RADIO_DISABLED_DOT, PAGE, RADIO_DISABLED_DOT), 0),
        "scroll_thumb": (_pixel_box((10, 16), THUMB_BORDER, THUMB_FILL, corner_pixel=THUMB_BORDER, top=THUMB_TOP), 4),
        "scroll_track": (_pixel_box((10, 10), TRACK_BORDER, TRACK_FILL, cut_corners=False), 4),
        "heart_full": (
            _enlarged(_pattern(HEART_FULL, {"o": HEART_OUTLINE, "h": HEART_HIGHLIGHT, "r": HEART_FILL, "d": HEART_SHADE})),
            0,
        ),
        "heart_empty": (_enlarged(_pattern(HEART_EMPTY, {"o": HEART_EMPTY_OUTLINE, "f": HEART_EMPTY_FILL})), 0),
    }


def build_paper_ui(cache_root):
    """Every role drawn once and cached, with no game art."""
    name = f"paper-v{PAPER_VERSION}"
    cached = _read(Path(cache_root) / name)
    if cached is not None:
        return cached
    images, margins = {}, {}
    for role, (image, margin) in _paper_art().items():
        images[role] = image
        margins[role] = margin
    return _publish(cache_root, name, images, margins) or {}


def missing_game_pieces(pieces):
    """The borrowed roles a connected game didn't supply, in name order."""
    return sorted(role for role in (*GAME_PIECES, "font", "cursors")
                  if role not in pieces or not pieces[role].path.parent.name.startswith("game-"))


def ui_pieces(content, cache_root):
    """Every role the stylesheet needs, with the game's hearts and lettering when available."""
    pieces = dict(build_paper_ui(cache_root))
    if content is not None:
        try:
            pieces.update(build_game_ui(content, cache_root))
        except (OSError, ValueError, RuntimeError):
            pass
    return pieces
