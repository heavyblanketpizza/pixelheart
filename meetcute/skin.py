"""MEETC#TE's Stardew-inspired look: farmhouse cream, carved cedar, and meadow-sage."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile

from PySide6.QtCore import QStandardPaths
from PySide6.QtGui import QFont, QFontDatabase

from meetcute_core.game_ui import REQUIRED_ROLES, missing_game_pieces, ui_pieces
from . import game_import

FONT_FILE = Path(__file__).parent / "resources" / "fonts" / "PixelifySans.ttf"
EASY_READ_KEY = "view/easyRead"
if sys.platform == "darwin":
    READABLE_FAMILY = ".AppleSystemUIFont"
    READABLE_FAMILIES = '".AppleSystemUIFont", "Helvetica Neue", Arial'
elif sys.platform == "win32":
    READABLE_FAMILY = "Segoe UI"
    READABLE_FAMILIES = '"Segoe UI", Arial'
else:
    READABLE_FAMILY = "DejaVu Sans"
    READABLE_FAMILIES = '"Inter", "Noto Sans", "DejaVu Sans", "Liberation Sans", sans-serif'
INK = "#311f13"

COLORS = {
    "text": INK,
    "outline": INK,
    "muted": "#5f4835",
    "placeholder": "#6d5642",
    "link": "#48301d",
    "disabled": "#877259",
    "error": "#a83326",
    "page": "#f8f2e4",
    "paper": "#fffcf5",
    "input": "#ffffff",
    "sidebar": "#e9d7b9",
    "highlight": "#f3ead6",
    "hover": "#faf3e5",
    "pressed": "#efe3cc",
    "selection": "#ebd5ab",
    "selected": "#eedbb8",
    "rule": "#d4be98",
    "rule_strong": "#a68253",
    "cedar_dark": "#8c5a2b",
    "cedar_mid": "#c9a26d",
    "cedar_button": "#a68253",
    "primary": "#2f6c3e",
    "primary_hover": "#367846",
    "primary_pressed": "#245731",
    "primary_disabled": "#738e75",
    "primary_disabled_rule": "#5f7a62",
    "primary_border": "#1f4b2a",
    "primary_text": "#fffcf5",
    "gold": "#d4922a",
    "gold_soft": "#fdf4dc",
    "gold_rule": "#caa566",
    "gold_ink": "#78490a",
    "accent": "#cc4b39",
    "accent_soft": "#fcebe6",
    "accent_rule": "#e09c8f",
    "accent_text": "#a23224",
    "accent_pin": "#bf4231",
    "danger": "#a83326",
    "danger_soft": "#fbece8",
    "danger_rule": "#d69386",
    "danger_pressed": "#f2d5cd",
    "danger_dark": "#7d2219",
    "danger_disabled_rule": "#dfb8b0",
    "success": "#245f33",
    "success_soft": "#e9f4ea",
    "success_rule": "#88b892",
    "warning": "#7d4c0b",
    "warning_soft": "#fcf1d8",
    "warning_rule": "#d4a24c",
    "nav_icon": "#5a3f28",
    "nav_icon_detail": "#6e5034",
    "nav_hover": "rgba(49, 31, 19, 15)",
    "status_bg": "#efe3cb",
    "status_rule": "#cbb187",
    "table_grid": "#e8dac0",
    "table_alt": "#fcf7eb",
    "checker_a": "#f3ead8",
    "checker_b": "#e7dbc3",
    "canvas_bg": "#efe6d4",
    "canvas_frame": "#a68253",
    "stage_dark": "#2d241c",
    "stage_wall": "#3c3127",
    "stage_floor": "#483b2e",
    "title_shadow": "#e3cca2",
    "wood_outer": "#5c3018",
    "wood_mid": "#d79340",
    "wood_lip": "#fae6b8",
    "dialogue_paper": "#fdf6e4",
}
_DEFAULT_UI_PIECES = ui_pieces
_STATE = {"pieces": {}, "family": None, "notice": "", "cache_key": None}


def ui_cache_dir():
    override = os.environ.get("MEETCUTE_CACHE_DIR") or os.environ.get("PIXELHEART_CACHE_DIR")
    if override:
        return Path(override) / "game-ui"
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    return Path(base or Path.home() / ".meetcute") / "game-ui"


def pixel_family():
    if _STATE["family"] is None:
        font_id = QFontDatabase.addApplicationFont(str(FONT_FILE))
        families = QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
        _STATE["family"] = families[0] if families else "Courier New"
    return _STATE["family"]


def ui_font_family() -> str:
    return READABLE_FAMILY


def display_font_family(easy_read: bool | None = None) -> str:
    use_readable = easy_read_enabled() if easy_read is None else easy_read
    return READABLE_FAMILY if use_readable else pixel_family()


def ui_font(size: int, *, bold: bool = False, semibold: bool = False) -> QFont:
    font = QFont(READABLE_FAMILY)
    font.setPixelSize(int(size) + (1 if easy_read_enabled() else 0))
    if bold:
        font.setWeight(QFont.Weight.Bold)
    elif semibold:
        font.setWeight(QFont.Weight.DemiBold)
    else:
        font.setWeight(QFont.Weight.Normal)
    return font


def display_font(size: int, *, bold: bool = False) -> QFont:
    easy = easy_read_enabled()
    font = QFont(display_font_family(easy))
    font.setPixelSize(int(size))
    if bold or easy:
        font.setBold(True)
    for tag in ("liga", "clig", "dlig"):
        font.setFeature(QFont.Tag(tag), 0)
    return font


def easy_read_enabled():
    return str(game_import.game_import_settings().value(EASY_READ_KEY, "false")).lower() == "true"


def set_easy_read(enabled):
    settings = game_import.game_import_settings()
    settings.setValue(EASY_READ_KEY, "true" if enabled else "false")
    settings.sync()


def _cache_key(content_root):
    root = None if content_root is None else str(Path(content_root))
    return (root, str(ui_cache_dir()))


def can_reuse_pieces(content_root):
    """True when the cached piece map already matches ``content_root`` and lives on disk."""
    if ui_pieces is not _DEFAULT_UI_PIECES:
        return False
    if _STATE["notice"] or _STATE["cache_key"] != _cache_key(content_root):
        return False
    pieces = _STATE["pieces"]
    return bool(pieces) and all(role in pieces and pieces[role].path.is_file() for role in REQUIRED_ROLES)


def refresh_pieces(content_root):
    """Rebuild the piece map, borrowing hearts and lettering from the game when connected.

    An unwritable cache (full disk, locked home folder) falls back to a temporary
    folder, and failing that to a plain look, so the app always starts. Each
    fallback leaves a short note in ``current_notice()``.
    """
    pieces, notice = None, ""
    for folder in (ui_cache_dir(), Path(tempfile.gettempdir()) / "meetcute-game-ui"):
        try:
            pieces = ui_pieces(content_root, folder)
            break
        except OSError:
            notice = "MEETC#TE couldn't write to its cache folder, so its menu pieces are in a temporary folder for now."
    if pieces is None:
        pieces, notice = {}, "MEETC#TE couldn't save its menu pieces, so it's using a plain look for now."
    elif content_root is not None and not notice and missing_game_pieces(pieces):
        notice = "Some hearts and lettering couldn't be read from your game, so MEETC#TE drew its own."
    _STATE["pieces"], _STATE["notice"] = pieces, notice
    ready = (
        ui_pieces is _DEFAULT_UI_PIECES
        and not notice
        and all(role in pieces for role in REQUIRED_ROLES)
    )
    _STATE["cache_key"] = _cache_key(content_root) if ready else None
    return pieces


def current_pieces():
    return _STATE["pieces"]


def current_notice():
    """What the last ``refresh_pieces`` had to fall back on, or an empty string."""
    return _STATE["notice"]


def _image(pieces, role):
    return pieces[role].path.as_posix()


def _border(pieces, role, base=None):
    margin = pieces[base or role].margin
    return f'border-image: url("{_image(pieces, role)}") {margin} {margin} {margin} {margin} stretch stretch;'


def _slice(pieces, role):
    return f"{_border(pieces, role)} border-width: {pieces[role].margin}px;"


def _typography_rules(c, display, body, size, easy_read):
    """Shared readable body and selective display heading rules."""
    return f"""
QLabel {{ background: transparent; }}
QLabel:disabled {{ color: {c['disabled']}; }}
QLabel#brand {{ font-family: {display}; font-size: 26px; font-weight: {700 if easy_read else 400}; color: {c['text']}; }}
QFrame#brandPlaque QLabel#brand {{ font-size: 21px; }}
QLabel#title {{ font-family: {display}; font-size: {26 if easy_read else 28}px; font-weight: {700 if easy_read else 400}; color: {c['text']}; }}
QLabel#sectionTitle {{ font-family: {display}; font-size: {17 if easy_read else 19}px; font-weight: {600 if easy_read else 400}; color: {c['text']}; min-height: 24px; }}
QLabel#profileName {{ font-family: {display}; font-size: {22 if easy_read else 24}px; font-weight: {700 if easy_read else 400}; color: {c['text']}; }}
QLabel#sceneLocation {{ font-family: {display}; font-size: {15 if easy_read else 16}px; font-weight: {600 if easy_read else 400}; color: {c['text']}; }}
QLabel#statusHeading {{ font-family: {body}; font-size: {size + 4}px; font-weight: 600; color: {c['text']}; }}
QLabel#fieldLabel {{ font-family: {body}; font-size: {size - 1}px; font-weight: 600; color: {c['text']}; }}
QLabel#sidebarName {{ font-family: {body}; font-size: {size + 1}px; font-weight: 600; color: {c['text']}; }}
QWidget#sidebar QLabel#sidebarName {{ font-family: {display}; font-size: {15 if easy_read else 17}px; font-weight: {600 if easy_read else 400}; color: {c['text']}; }}
QLabel#eyebrow, QLabel#breadcrumb {{ font-family: {body}; font-size: 11px; font-weight: 600; letter-spacing: 0.9px; color: {c['muted']}; }}
QLabel#muted, QLabel#hint {{ color: {c['muted']}; font-size: {size - 1}px; }}
QLabel#saveState {{ font-size: {size - 1}px; font-weight: 500; padding: 3px 10px; border-radius: 10px; background: {c['highlight']}; border: 1px solid {c['rule']}; color: {c['muted']}; }}
QWidget#sidebar QLabel#eyebrow, QWidget#sidebar QLabel#hint, QWidget#sidebar QLabel#muted {{ color: {c['muted']}; }}
QLabel#badge {{ background: {c['highlight']}; border: 1px solid {c['rule']}; border-radius: 4px; padding: 2px 8px; font-size: {size - 2}px; font-weight: 600; color: {c['text']}; }}
QLabel#notice {{ border-image: none; background: {c['highlight']}; border: 1px solid {c['rule']}; border-left: 3px solid {c['cedar_button']}; border-radius: 4px; padding: 9px 13px; color: {c['text']}; }}
"""


def _table_cell_rules(c):
    """Borderless-at-rest inputs embedded in schedule and cast tables."""
    tables = ("QTableWidget#scheduleTable", "QTableWidget#castTable")
    def each(*widgets):
        return ", ".join(f"{table} {widget}" for table in tables for widget in widgets)
    return f"""
{each('QLineEdit', 'QComboBox', 'QSpinBox')} {{ border-image: none; background: transparent; border: 1px solid transparent; border-radius: 3px; padding: 2px 6px; }}
{each('QComboBox')} {{ padding-right: 22px; }}
{each('QSpinBox')} {{ padding-right: 18px; }}
{each('QLineEdit:hover', 'QComboBox:hover', 'QSpinBox:hover')} {{ border-color: {c['rule']}; background: {c['paper']}; }}
{each('QLineEdit:focus', 'QComboBox:focus', 'QSpinBox:focus')} {{ border: 1.5px solid {c['cedar_dark']}; background: {c['input']}; }}
{each('QLineEdit[error="true"]', 'QComboBox[error="true"]', 'QSpinBox[error="true"]', 'QLineEdit[error="true"]:focus', 'QComboBox[error="true"]:focus', 'QSpinBox[error="true"]:focus')} {{ border: 1.5px solid {c['danger']}; background: {c['danger_soft']}; color: {c['error']}; }}
"""


def _widget_rules(c, size, pieces=None):
    """Hand-built widgets, kept here so they follow the look like everything else."""
    if pieces is not None:
        milestone_rules = f"""
QPushButton#romanceMilestone {{ {_slice(pieces, 'milestone')} padding: 0; }}
QPushButton#romanceMilestone:hover {{ {_border(pieces, 'button_hover', 'milestone')} }}
QPushButton#romanceMilestone:checked {{ {_border(pieces, 'milestone_checked', 'milestone')} }}
QPushButton#romanceMilestone:pressed {{ {_border(pieces, 'button_pressed', 'milestone')} }}
QPushButton#romanceMilestone:focus {{ {_border(pieces, 'button_hover', 'milestone')} }}
QPushButton#romanceMilestone:checked:focus {{ {_border(pieces, 'milestone_checked', 'milestone')} }}
QPushButton#romanceMilestone:disabled {{ {_border(pieces, 'button_disabled', 'milestone')} }}"""
    else:
        milestone_rules = f"""
QPushButton#romanceMilestone {{ border-image: none; background: {c['paper']}; border: 1px solid {c['rule']}; border-radius: 4px; padding: 0; }}
QPushButton#romanceMilestone:hover {{ background: {c['hover']}; border-color: {c['cedar_button']}; }}
QPushButton#romanceMilestone:checked {{ background: {c['gold_soft']}; border: 1.5px solid {c['accent']}; }}
QPushButton#romanceMilestone:pressed {{ background: {c['pressed']}; }}
QPushButton#romanceMilestone:focus {{ border-color: {c['cedar_dark']}; }}
QPushButton#romanceMilestone:checked:focus {{ border-color: {c['accent']}; }}
QPushButton#romanceMilestone:disabled {{ background: {c['highlight']}; border-color: {c['rule']}; }}"""
    return milestone_rules + f"""
QFrame#birthdayGrid {{ background: {c['rule']}; border: 1px solid {c['rule_strong']}; border-radius: 4px; }}
QLabel#calendarWeekday {{ background: {c['highlight']}; color: {c['muted']}; padding: 8px 0; font-size: 11px; font-weight: 600; }}
QLabel#calendarLegend, QLabel#calendarNote {{ color: {c['muted']}; font-size: 11px; }}
QLabel#birthdaySelection {{ color: {c['text']}; font-size: 21px; font-weight: 600; }}
QLabel#birthdaySelection[conflict="true"], QLabel#birthdayStatus[conflict="true"] {{ color: {c['danger']}; }}
QLabel#birthdayStatus {{ color: {c['muted']}; font-size: 12px; }}
QFrame#birthdayReceipt {{ background: {c['selected']}; border: 1px solid {c['rule']}; border-radius: 4px; }}
QFrame#birthdayReceipt[conflict="true"] {{ background: {c['danger_soft']}; border-color: {c['danger_rule']}; }}
QLabel#calendarFestivalDate {{ color: {c['muted']}; font-size: 12px; font-weight: 600; }}
QLabel#calendarFestivalName {{ color: {c['muted']}; font-size: 12px; }}
QLabel#calendarDetailsHeading {{ color: {c['muted']}; font-size: 10px; font-weight: 600; letter-spacing: 0.9px; }}
QListWidget#catalogueGallery {{ background: {c['highlight']}; border: 1px solid {c['rule_strong']}; border-radius: 4px; padding: 4px; }}
QListWidget#catalogueGallery::item {{ border: 1px solid {c['rule']}; border-radius: 4px; background: {c['paper']}; padding: 4px; }}
QListWidget#catalogueGallery::item:selected {{ background: {c['selected']}; border: 1.5px solid {c['cedar_dark']}; color: {c['text']}; }}
QListWidget#catalogueGallery::item:hover {{ background: {c['hover']}; }}
QLabel#painterHeading {{ color: {c['muted']}; font-size: 11px; font-weight: 600; letter-spacing: 0.9px; }}
QToolButton#painterTool {{ border-image: none; background: {c['paper']}; border: 1px solid {c['rule']}; border-radius: 4px; padding: 4px; min-height: 0; }}
QToolButton#painterTool:hover {{ border-image: none; background: {c['hover']}; border-color: {c['cedar_button']}; }}
QToolButton#painterTool:checked {{ border-image: none; background: {c['selected']}; border: 1.5px solid {c['cedar_dark']}; }}
QToolButton#painterTool:disabled {{ border-image: none; background: {c['page']}; border-color: {c['rule']}; color: {c['disabled']}; }}
QToolButton#painterToggle {{ border-image: none; background: {c['paper']}; border: 1px solid {c['cedar_button']}; border-radius: 4px; padding: 3px 10px; color: {c['text']}; font-size: {size - 1}px; font-weight: 500; min-height: 22px; }}
QToolButton#painterToggle:hover {{ border-image: none; background: {c['hover']}; border-color: {c['cedar_dark']}; }}
QToolButton#painterToggle:checked {{ border-image: none; background: {c['gold_soft']}; border-color: {c['gold']}; font-weight: 600; color: {c['text']}; }}
QToolButton#painterToggle:disabled {{ border-image: none; background: {c['page']}; border-color: {c['rule']}; color: {c['disabled']}; }}
QScrollArea#painterCanvasArea {{ background: {c['sidebar']}; border: 1px solid {c['rule']}; }}
QScrollArea#painterCanvasArea > QWidget > QWidget {{ background: {c['sidebar']}; }}
QScrollArea#painterSide {{ border: none; }}
QListWidget#painterLayers::item {{ padding: 4px 6px; }}
QLabel#coverageStrip {{ border-image: none; background: {c['highlight']}; border: 1px solid {c['rule']}; border-radius: 4px; padding: 5px 10px; color: {c['muted']}; font-size: {size - 1}px; }}
QPushButton#sidebarToggle {{ border-image: none; background: transparent; border: 1px solid transparent; border-radius: 4px; padding: 0; min-width: 30px; max-width: 30px; min-height: 30px; max-height: 30px; outline: none; }}
QPushButton#sidebarToggle:hover {{ border-image: none; background: {c['hover']}; border: 1px solid {c['rule']}; }}
QPushButton#sidebarToggle:pressed {{ border-image: none; background: {c['pressed']}; border: 1px solid {c['rule_strong']}; }}
QPushButton#sidebarToggle:focus {{ border-image: none; border: 1.5px solid {c['gold']}; outline: none; }}
QPushButton#sidebarToggle:disabled {{ border-image: none; background: transparent; border-color: transparent; }}
QPushButton#crumbJump {{ border-image: none; background: {c['highlight']}; border: 1px solid {c['rule_strong']}; border-radius: 4px; color: {c['text']}; font-size: {size - 1}px; font-weight: 600; padding: 0 10px; min-height: 30px; max-height: 30px; outline: none; }}
QPushButton#crumbJump:hover {{ border-image: none; background: {c['paper']}; border-color: {c['cedar_dark']}; color: {c['text']}; }}
QPushButton#crumbJump:pressed {{ border-image: none; background: {c['pressed']}; border-color: {c['wood_outer']}; }}
QPushButton#crumbJump:focus {{ border-image: none; border: 1.5px solid {c['gold']}; outline: none; }}
QPushButton#crumbJump:disabled {{ border-image: none; background: {c['page']}; border-color: {c['rule']}; color: {c['disabled']}; }}
QPushButton#sidebarCompact {{ border-image: none; background: {c['paper']}; border: 1px solid {c['cedar_button']}; border-radius: 4px; color: {c['text']}; font-size: {size - 1}px; font-weight: 600; padding: 3px 8px; min-height: 24px; text-align: center; outline: none; }}
QPushButton#sidebarCompact:hover {{ border-image: none; background: {c['hover']}; border-color: {c['cedar_dark']}; }}
QPushButton#sidebarCompact:pressed {{ border-image: none; background: {c['pressed']}; border-color: {c['wood_outer']}; }}
QPushButton#sidebarCompact:focus {{ border-image: none; border: 1.5px solid {c['gold']}; outline: none; }}
QPushButton#sidebarCompact:disabled {{ border-image: none; background: {c['page']}; border-color: {c['rule']}; color: {c['disabled']}; }}
QPushButton#woodArrow {{ border-image: none; background: {c['highlight']}; border: 1px solid {c['cedar_button']}; border-radius: 4px; color: {c['text']}; font-size: {size - 1}px; font-weight: 700; padding: 0; min-width: 26px; max-width: 26px; min-height: 24px; max-height: 24px; outline: none; }}
QPushButton#woodArrow:hover {{ border-image: none; background: {c['gold_soft']}; border-color: {c['cedar_dark']}; color: {c['text']}; }}
QPushButton#woodArrow:pressed {{ border-image: none; background: {c['pressed']}; border-color: {c['wood_outer']}; }}
QPushButton#woodArrow:focus {{ border-image: none; border: 1.5px solid {c['gold']}; outline: none; }}
QPushButton#woodArrow:disabled {{ border-image: none; background: {c['page']}; border-color: {c['rule']}; color: {c['disabled']}; }}
QPushButton#gameLink {{ border-image: none; background: {c['highlight']}; border: 1px solid {c['rule_strong']}; border-radius: 10px; color: {c['link']}; font-size: {size - 1}px; font-weight: 600; padding: 3px 11px; min-height: 22px; outline: none; }}
QPushButton#gameLink:hover {{ border-image: none; background: {c['gold_soft']}; border-color: {c['gold']}; color: {c['text']}; }}
QPushButton#gameLink:pressed {{ border-image: none; background: {c['pressed']}; border-color: {c['cedar_dark']}; }}
QPushButton#gameLink:focus {{ border-image: none; border: 1.5px solid {c['gold']}; outline: none; }}
QPushButton#gameLink:disabled {{ border-image: none; background: {c['page']}; border-color: {c['rule']}; color: {c['disabled']}; }}
"""


def _semantic_rules(c, pieces=None):
    """Shared semantic tone and state styling for banners, cards, badges, and status labels."""
    if pieces is not None:
        interactive_surfaces = f"""QFrame#card[dropTarget="true"] {{ {_border(pieces, 'panel_drop', 'panel')} background: {c['gold_soft']}; }}
QFrame#card[taste="neutral"][dropTarget="true"], QFrame#card[taste="love"][dropTarget="true"], QFrame#card[taste="like"][dropTarget="true"], QFrame#card[taste="dislike"][dropTarget="true"], QFrame#card[taste="hate"][dropTarget="true"] {{ border-image: none; background: {c['gold_soft']}; border: 1.5px solid {c['gold']}; border-top: 3px solid {c['gold']}; border-radius: 4px; }}
QFrame#panel[clickable="true"]:hover {{ {_border(pieces, 'panel_hover', 'panel')} background: {c['hover']}; }}
QWidget#sidebar > QFrame#panel[clickable="true"]:hover {{ {_border(pieces, 'panel_hover', 'panel')} background: {c['hover']}; }}
QFrame#panel[clickable="true"]:focus, QWidget#sidebar > QFrame#panel[clickable="true"]:focus {{ {_border(pieces, 'panel_hover', 'panel')} background: {c['hover']}; outline: 1px dotted {c['cedar_dark']}; }}
QFrame#panel[clickable="true"][pressed="true"], QWidget#sidebar > QFrame#panel[clickable="true"][pressed="true"] {{ {_border(pieces, 'button_pressed', 'panel')} background: {c['pressed']}; }}
QFrame#panel[hovered="true"], QFrame#panel[clickable="true"][hovered="true"]:hover, QFrame#panel[clickable="true"][hovered="true"]:focus {{ {_border(pieces, 'panel_drop', 'panel')} background: {c['gold_soft']}; }}
QWidget#sidebar > QFrame#panel[hovered="true"], QWidget#sidebar > QFrame#panel[clickable="true"][hovered="true"]:hover, QWidget#sidebar > QFrame#panel[clickable="true"][hovered="true"]:focus {{ {_border(pieces, 'panel_drop', 'panel')} background: {c['gold_soft']}; }}"""
    else:
        interactive_surfaces = f"""QFrame#card[dropTarget="true"] {{ background: {c['gold_soft']}; border: 1.5px solid {c['gold']}; }}
QFrame#card[taste="neutral"][dropTarget="true"], QFrame#card[taste="love"][dropTarget="true"], QFrame#card[taste="like"][dropTarget="true"], QFrame#card[taste="dislike"][dropTarget="true"], QFrame#card[taste="hate"][dropTarget="true"] {{ background: {c['gold_soft']}; border: 1.5px solid {c['gold']}; border-top: 3px solid {c['gold']}; border-radius: 4px; }}
QFrame#panel[clickable="true"]:hover, QWidget#sidebar > QFrame#panel[clickable="true"]:hover {{ background: {c['hover']}; border-color: {c['cedar_dark']}; }}
QFrame#panel[clickable="true"]:focus, QWidget#sidebar > QFrame#panel[clickable="true"]:focus {{ background: {c['hover']}; border: 1.5px solid {c['cedar_dark']}; }}
QFrame#panel[clickable="true"][pressed="true"], QWidget#sidebar > QFrame#panel[clickable="true"][pressed="true"] {{ background: {c['pressed']}; border-color: {c['wood_outer']}; }}
QFrame#panel[hovered="true"], QFrame#panel[clickable="true"][hovered="true"]:hover, QFrame#panel[clickable="true"][hovered="true"]:focus, QWidget#sidebar > QFrame#panel[hovered="true"], QWidget#sidebar > QFrame#panel[clickable="true"][hovered="true"]:hover, QWidget#sidebar > QFrame#panel[clickable="true"][hovered="true"]:focus {{ background: {c['gold_soft']}; border: 1.5px solid {c['gold']}; }}"""
    return f"""
QLabel#notice:focus {{ border-color: {c['gold']}; outline: none; }}
QLabel#notice[tone="error"] {{ border-image: none; background: {c['danger_soft']}; border: 1px solid {c['danger_rule']}; border-left: 3px solid {c['danger']}; border-radius: 4px; color: {c['danger']}; padding: 9px 13px; }}
QLabel#notice[tone="warning"] {{ border-image: none; background: {c['warning_soft']}; border: 1px solid {c['warning_rule']}; border-left: 3px solid {c['gold']}; border-radius: 4px; color: {c['warning']}; padding: 9px 13px; }}
QLabel#notice[tone="success"] {{ border-image: none; background: {c['success_soft']}; border: 1px solid {c['success_rule']}; border-left: 3px solid {c['success']}; border-radius: 4px; color: {c['success']}; padding: 9px 13px; }}
QLabel#notice[tone="info"] {{ border-image: none; background: {c['gold_soft']}; border: 1px solid {c['gold_rule']}; border-left: 3px solid {c['gold']}; border-radius: 4px; color: {c['text']}; padding: 9px 13px; }}
QFrame#panel[tone="error"], QFrame#card[tone="error"] {{ border-image: none; background: {c['danger_soft']}; border: 1px solid {c['danger_rule']}; border-radius: 4px; }}
QFrame#panel[tone="warning"], QFrame#card[tone="warning"] {{ border-image: none; background: {c['warning_soft']}; border: 1px solid {c['warning_rule']}; border-radius: 4px; }}
QFrame#panel[tone="success"], QFrame#card[tone="success"] {{ border-image: none; background: {c['success_soft']}; border: 1px solid {c['success_rule']}; border-radius: 4px; }}
QFrame#panel[tone="info"], QFrame#card[tone="info"] {{ border-image: none; background: {c['gold_soft']}; border: 1px solid {c['gold_rule']}; border-left: 3px solid {c['gold']}; border-radius: 4px; }}
QFrame#card[taste="neutral"] {{ border-image: none; background: {c['paper']}; border: 1px solid {c['rule']}; border-top: 3px solid {c['rule_strong']}; border-radius: 4px; }}
QFrame#card[taste="love"] {{ border-image: none; background: {c['paper']}; border: 1px solid {c['rule']}; border-top: 3px solid {c['accent']}; border-radius: 4px; }}
QFrame#card[taste="like"] {{ border-image: none; background: {c['paper']}; border: 1px solid {c['rule']}; border-top: 3px solid {c['success']}; border-radius: 4px; }}
QFrame#card[taste="dislike"] {{ border-image: none; background: {c['paper']}; border: 1px solid {c['rule']}; border-top: 3px solid {c['warning']}; border-radius: 4px; }}
QFrame#card[taste="hate"] {{ border-image: none; background: {c['paper']}; border: 1px solid {c['rule']}; border-top: 3px solid {c['danger']}; border-radius: 4px; }}
{interactive_surfaces}
QLabel#badge[tone="error"] {{ background: {c['danger_soft']}; border: 1px solid {c['danger_rule']}; border-radius: 4px; color: {c['danger']}; }}
QLabel#badge[tone="warning"] {{ background: {c['warning_soft']}; border: 1px solid {c['warning_rule']}; border-radius: 4px; color: {c['warning']}; }}
QLabel#badge[tone="success"] {{ background: {c['success_soft']}; border: 1px solid {c['success_rule']}; border-radius: 4px; color: {c['success']}; }}
QLabel#badge[tone="info"] {{ background: {c['gold_soft']}; border: 1px solid {c['gold_rule']}; border-radius: 4px; color: {c['gold_ink']}; }}
QLabel#badge[tone="accent"] {{ background: {c['accent_soft']}; border: 1px solid {c['accent_rule']}; border-radius: 4px; color: {c['accent_text']}; }}
QFrame#journeyDivider {{ background: {c['table_grid']}; border: none; min-height: 1px; max-height: 1px; }}
QFrame#journeyRow {{ border-image: none; background: transparent; border: 1px solid transparent; border-radius: 5px; }}
QFrame#journeyRow:hover, QFrame#journeyRow[state="todo"]:hover, QFrame#journeyRow[state="optional"]:hover {{ background: {c['hover']}; border-color: {c['rule']}; }}
QFrame#journeyRow[state="done"] {{ background: transparent; border-color: transparent; }}
QFrame#journeyRow[state="done"]:hover {{ background: {c['success_soft']}; border-color: {c['success_rule']}; }}
QFrame#journeyRow[state="next"] {{ background: {c['gold_soft']}; border: 1px solid {c['gold_rule']}; border-left: 3px solid {c['gold']}; border-radius: 5px; }}
QFrame#journeyRow[state="next"]:hover {{ background: {c['warning_soft']}; border-color: {c['gold']}; border-left: 3px solid {c['gold']}; }}
QFrame#statTile {{ border-image: none; background: {c['highlight']}; border: 1px solid {c['rule']}; border-radius: 4px; }}
QLabel#saveState[state="error"], QLabel#saveState[tone="error"] {{ background: {c['danger_soft']}; color: {c['danger']}; border-color: {c['danger_rule']}; }}
QLabel#saveState[state="saving"], QLabel#saveState[tone="warning"] {{ background: {c['warning_soft']}; color: {c['warning']}; border-color: {c['warning_rule']}; }}
QLabel#saveState[state="saved"], QLabel#saveState[tone="success"] {{ background: {c['success_soft']}; color: {c['success']}; border-color: {c['success_rule']}; }}
QLabel#saveState[tone="info"] {{ background: {c['highlight']}; color: {c['text']}; border-color: {c['rule']}; }}
"""


def _shared_chrome_rules(c, body, size):
    """Dock widgets, sliders, headers, menus, tooltips, and splitters."""
    return f"""
QDockWidget {{ color: {c['text']}; font-family: {body}; }}
QDockWidget#designerPanel {{ background: {c['page']}; border-left: 1px solid {c['rule']}; }}
QDockWidget#designerPanel QPushButton#quiet {{ padding: 4px 8px; }}
QDockWidget::title {{ background: {c['sidebar']}; color: {c['text']}; border-bottom: 1px solid {c['cedar_mid']}; padding: 9px 14px; text-align: left; font-family: {body}; font-size: {size}px; font-weight: 600; }}
QDockWidget#designerPanel::title {{ border-left: 1px solid {c['rule']}; }}
QDockWidget#designerPanel > QWidget {{ background: {c['page']}; border-left: 1px solid {c['rule']}; }}
QFrame#designerTitleBar {{ background: {c['sidebar']}; border-left: 1px solid {c['rule']}; border-bottom: 1px solid {c['cedar_mid']}; }}
QFrame#designerTitleBar QPushButton#quiet {{ font-size: 16px; font-weight: 700; text-align: center; padding: 0; color: {c['muted']}; }}
QFrame#designerTitleBar QPushButton#quiet:hover {{ color: {c['text']}; background: {c['hover']}; border: 1px solid {c['rule_strong']}; }}
QDockWidget::close-button, QDockWidget::float-button {{ background: transparent; border: 1px solid transparent; border-radius: 4px; padding: 2px; }}
QDockWidget::close-button:hover, QDockWidget::float-button:hover {{ background: {c['hover']}; border: 1px solid {c['rule_strong']}; }}
QDockWidget::close-button:pressed, QDockWidget::float-button:pressed {{ background: {c['pressed']}; }}
QSlider::groove:horizontal {{ height: 6px; background: {c['selected']}; border: 1px solid {c['rule_strong']}; border-radius: 3px; }}
QSlider::sub-page:horizontal {{ background: {c['primary']}; border: 1px solid {c['primary_border']}; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: {c['paper']}; border: 1.5px solid {c['cedar_dark']}; border-radius: 3px; width: 12px; height: 16px; margin: -6px 0; }}
QSlider::handle:horizontal:hover {{ background: {c['hover']}; }}
QSlider::handle:horizontal:pressed {{ background: {c['pressed']}; }}
QSlider::handle:horizontal:disabled {{ background: {c['page']}; border-color: {c['rule']}; }}
QSlider::groove:vertical {{ width: 6px; background: {c['selected']}; border: 1px solid {c['rule_strong']}; border-radius: 3px; }}
QSlider::add-page:vertical {{ background: {c['primary']}; border: 1px solid {c['primary_border']}; border-radius: 3px; }}
QSlider::handle:vertical {{ background: {c['paper']}; border: 1.5px solid {c['cedar_dark']}; border-radius: 3px; width: 16px; height: 12px; margin: 0 -6px; }}
QSlider::handle:vertical:hover {{ background: {c['hover']}; }}
QSlider::handle:vertical:pressed {{ background: {c['pressed']}; }}
QSlider::handle:vertical:disabled {{ background: {c['page']}; border-color: {c['rule']}; }}
QHeaderView::section {{ background: {c['highlight']}; color: {c['muted']}; font-family: {body}; font-size: {size - 1}px; font-weight: 600; padding: 7px 10px; border: none; border-right: 1px solid {c['rule']}; border-bottom: 1px solid {c['rule']}; }}
QTableCornerButton::section {{ background: {c['highlight']}; border: none; border-right: 1px solid {c['rule']}; border-bottom: 1px solid {c['rule']}; }}
QStatusBar {{ background: {c['status_bg']}; color: {c['muted']}; border-top: 1px solid {c['status_rule']}; font-size: {size - 1}px; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel, QStatusBar QLabel#hint {{ color: {c['muted']}; font-size: {size - 1}px; padding: 0 4px; }}
QStatusBar QPushButton#quiet {{ font-size: {size - 1}px; color: {c['link']}; padding: 2px 8px; min-height: 18px; border: none; }}
QStatusBar QPushButton#quiet:focus {{ border: none; outline: none; }}
QStatusBar QPushButton#quiet:hover {{ color: {c['text']}; background: {c['nav_hover']}; }}
QMenuBar {{ background: {c['page']}; font-family: {body}; }}
QMenuBar::item:selected {{ background: {c['highlight']}; }}
QMenu {{ background: {c['paper']}; border: 1px solid {c['cedar_button']}; border-radius: 5px; padding: 4px; font-family: {body}; }}
QMenu::item {{ padding: 6px 20px; border-radius: 4px; }}
QMenu::item:selected {{ background: {c['selection']}; color: {c['text']}; }}
QMenu::item:disabled {{ color: {c['disabled']}; }}
QMenu::separator {{ height: 1px; background: {c['rule']}; margin: 4px 6px; }}
QToolTip {{ background: {c['paper']}; color: {c['text']}; border: 1px solid {c['cedar_button']}; border-radius: 4px; padding: 5px 8px; font-size: {size - 1}px; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 10px; border-left: 4px solid transparent; border-right: 4px solid transparent; }}
QSplitter::handle:vertical {{ height: 10px; border-top: 4px solid transparent; border-bottom: 4px solid transparent; }}
QSplitter::handle:horizontal:hover, QSplitter::handle:vertical:hover {{ background: {c['cedar_mid']}; }}
QSplitter::handle:horizontal:pressed, QSplitter::handle:vertical:pressed {{ background: {c['cedar_dark']}; }}
QTabBar::scroller {{ width: 44px; background: {c['page']}; }}
QTabBar QToolButton {{ border-image: none; background: {c['highlight']}; border: 1px solid {c['rule_strong']}; border-radius: 3px; padding: 0; margin: 2px 1px; min-height: 0; color: {c['text']}; }}
QTabBar QToolButton:hover {{ border-image: none; background: {c['gold_soft']}; border-color: {c['cedar_dark']}; }}
QTabBar QToolButton:pressed {{ border-image: none; background: {c['pressed']}; border-color: {c['wood_outer']}; }}
QTabBar QToolButton:disabled {{ border-image: none; background: {c['page']}; border-color: {c['rule']}; color: {c['disabled']}; }}
"""


def _plain_stylesheet(c, display, body, size, easy_read):
    """Colors and fonts only, for the rare case no interface pieces could be written."""
    return f"""
QWidget {{ font-family: {body}; font-size: {size}px; color: {c['text']}; }}
QMainWindow, QDialog, QWidget#workspace, QWidget#welcome, QScrollArea, QScrollArea > QWidget > QWidget {{ background: {c['page']}; }}
QWidget#sidebar {{ background: {c['sidebar']}; color: {c['text']}; border-right: 2px solid {c['cedar_dark']}; }}
QFrame#brandPlaque {{ background: {c['dialogue_paper']}; border: 2px solid {c['wood_outer']}; border-radius: 4px; padding: 0; }}
QFrame#brandPlaque:hover {{ background: {c['gold_soft']}; border-color: {c['cedar_dark']}; }}
QFrame#brandPlaque[pressed="true"] {{ background: {c['pressed']}; border-color: {c['wood_outer']}; }}
QFrame#brandPlaque:focus {{ background: {c['gold_soft']}; border: 2px solid {c['gold']}; }}
QWidget#sidebar > QFrame#panel {{ background: {c['paper']}; border: 1px solid {c['cedar_button']}; border-radius: 4px; }}
QFrame#spotlightCard {{ background: {c['paper']}; border: 1px solid {c['gold_rule']}; border-top: 3px solid {c['gold']}; border-radius: 4px; }}
""" + _typography_rules(c, display, body, size, easy_read) + f"""
QFrame#card, QFrame#profile, QFrame#panel {{ background: {c['paper']}; border: 1px solid {c['rule']}; border-radius: 4px; }}
QFrame#workspaceSeparator {{ background: {c['rule']}; border: none; min-height: 1px; max-height: 1px; }}
QFrame#sidebarSeparator {{ background: {c['cedar_mid']}; border: none; min-height: 1px; max-height: 1px; }}
QPushButton, QToolButton {{ font-family: {body}; font-size: {size}px; font-weight: 600; color: {c['text']}; background: {c['paper']}; border: 1px solid {c['cedar_button']}; border-radius: 4px; padding: 4px 12px; min-height: 24px; }}
QPushButton:focus, QToolButton:focus {{ border-color: {c['cedar_dark']}; background: {c['hover']}; }}
QPushButton:hover, QToolButton:hover {{ background: {c['hover']}; border-color: {c['cedar_dark']}; }}
QPushButton:pressed, QToolButton:pressed, QToolButton:checked {{ background: {c['pressed']}; border-color: {c['wood_outer']}; }}
QPushButton:checked {{ background: {c['gold_soft']}; border: 1.5px solid {c['cedar_dark']}; color: {c['text']}; }}
QPushButton:checked:hover {{ background: {c['selected']}; border-color: {c['wood_outer']}; }}
QPushButton:checked:focus {{ border: 1.5px solid {c['gold']}; }}
QPushButton:disabled, QToolButton:disabled {{ background: {c['page']}; border-color: {c['rule']}; color: {c['disabled']}; }}
QPushButton#primary, QToolButton#primary {{ background: {c['primary']}; border-color: {c['primary_border']}; color: {c['primary_text']}; }}
QPushButton#primary:hover, QToolButton#primary:hover {{ background: {c['primary_hover']}; color: {c['primary_text']}; }}
QPushButton#primary:pressed, QToolButton#primary:pressed, QToolButton#primary:checked {{ background: {c['primary_pressed']}; color: {c['primary_text']}; }}
QPushButton#primary:disabled, QToolButton#primary:disabled {{ background: {c['primary_disabled']}; border-color: {c['primary_disabled_rule']}; color: {c['primary_text']}; }}
QPushButton#danger {{ background: {c['paper']}; border-color: {c['danger_rule']}; color: {c['danger']}; }}
QPushButton#danger:hover {{ background: {c['danger_soft']}; border-color: {c['danger']}; color: {c['danger']}; }}
QPushButton#danger:pressed {{ background: {c['danger_pressed']}; border-color: {c['danger_dark']}; color: {c['danger']}; }}
QPushButton#danger:disabled {{ background: {c['page']}; border-color: {c['danger_disabled_rule']}; color: {c['disabled']}; }}
QPushButton#sidebarAction {{ background: {c['paper']}; border: 1px solid {c['cedar_button']}; border-radius: 4px; color: {c['text']}; padding: 4px 12px; }}
QPushButton#sidebarAction:hover {{ background: {c['hover']}; border-color: {c['cedar_dark']}; }}
QPushButton#sidebarAction:pressed {{ background: {c['pressed']}; }}
QPushButton#designerToggle, QPushButton[topbar="true"] {{ min-height: 22px; max-height: 22px; padding: 4px 12px; }}
QPushButton#designerToggle:checked {{ background: {c['gold_soft']}; border-image: none; border: 1.5px solid {c['gold']}; border-radius: 4px; color: {c['text']}; min-height: 21px; max-height: 21px; padding: 4px 12px; }}
QPushButton#designerToggle:checked:hover {{ background: {c['warning_soft']}; border-color: {c['cedar_dark']}; color: {c['text']}; }}
QPushButton#designerToggle:checked:pressed {{ background: {c['selected']}; border-color: {c['wood_outer']}; color: {c['text']}; }}
QPushButton#designerToggle:checked:focus {{ border: 1.5px solid {c['cedar_dark']}; outline: none; }}
QPushButton#quiet, QPushButton#sidebarOpen {{ border: 1px solid transparent; border-radius: 4px; background: transparent; color: {c['link']}; font-weight: 500; padding: 4px 8px; text-align: left; }}
QPushButton#quiet:hover, QPushButton#sidebarOpen:hover {{ color: {c['text']}; background: {c['nav_hover']}; }}
QPushButton#quiet:pressed, QPushButton#sidebarOpen:pressed {{ color: {c['text']}; background: {c['pressed']}; }}
QPushButton#quiet:checked {{ color: {c['text']}; background: {c['selected']}; border: 1px solid {c['cedar_button']}; font-weight: 600; }}
QPushButton#quiet:checked:hover {{ color: {c['text']}; background: {c['gold_soft']}; border-color: {c['cedar_dark']}; }}
QPushButton#quiet:disabled, QPushButton#sidebarOpen:disabled {{ color: {c['disabled']}; background: transparent; }}
QWidget#sidebar QPushButton#sidebarOpen {{ color: {c['link']}; padding: 4px 8px; }}
QWidget#sidebar QPushButton#sidebarOpen:hover {{ color: {c['text']}; background: {c['nav_hover']}; }}
QWidget#sidebar QPushButton#sidebarOpen:pressed {{ color: {c['text']}; background: {c['pressed']}; }}
QWidget#sidebar QPushButton#sidebarOpen:disabled {{ color: {c['disabled']}; background: transparent; }}
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QComboBox {{ background: {c['input']}; border: 1px solid {c['cedar_button']}; border-radius: 4px; padding: 3px 6px; selection-background-color: {c['selection']}; selection-color: {c['text']}; }}
QComboBox {{ padding-right: 26px; }}
QSpinBox {{ padding-right: 22px; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QComboBox:focus {{ border: 1.5px solid {c['cedar_dark']}; }}
QLineEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{ color: {c['disabled']}; background: {c['page']}; border-color: {c['rule']}; }}
QLineEdit[error="true"], QPlainTextEdit[error="true"], QTextEdit[error="true"], QSpinBox[error="true"], QComboBox[error="true"] {{ color: {c['error']}; border: 1.5px solid {c['danger']}; background: {c['danger_soft']}; }}
QLineEdit#storyEventTitle {{ font-family: {display}; font-size: {20 if easy_read else 22}px; font-weight: {600 if easy_read else 400}; border: 1.5px solid transparent; background: transparent; }}
QLineEdit#storyEventTitle:focus {{ border-color: {c['cedar_dark']}; background: {c['input']}; }}
QCheckBox, QRadioButton {{ spacing: 8px; background: transparent; }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {c['disabled']}; }}
QListWidget, QTableWidget, QTreeWidget {{ background: {c['paper']}; border: 1px solid {c['rule']}; border-radius: 4px; color: {c['text']}; outline: none; }}
QListWidget::item {{ padding: 7px 10px; border: 1px solid transparent; border-radius: 4px; }}
QListWidget::item:hover {{ background: {c['hover']}; }}
QListWidget::item:selected {{ background: {c['selected']}; color: {c['text']}; border: 1px solid {c['cedar_button']}; }}
QListWidget#navigation {{ background: transparent; border: none; font-family: {body}; font-size: {size}px; font-weight: 500; }}
QListWidget#navigation::item {{ color: {c['text']}; padding: 5px 30px 5px 10px; margin: 1px 0; border-radius: 4px; border: 1px solid transparent; }}
QListWidget#navigation::item:hover {{ background: {c['nav_hover']}; }}
QListWidget#navigation::item:selected {{ background: {c['paper']}; color: {c['text']}; font-weight: 600; border: 1px solid {c['cedar_button']}; border-radius: 4px; }}
QListWidget#giftTiles {{ background: {c['paper']}; border: 1px solid {c['table_grid']}; font-size: {size - 1}px; }}
QListWidget#giftTiles[dropTarget="true"] {{ background: {c['gold_soft']}; border-color: {c['gold']}; }}
QTableWidget {{ gridline-color: {c['table_grid']}; alternate-background-color: {c['table_alt']}; selection-background-color: {c['selected']}; selection-color: {c['text']}; }}
QTabWidget::pane {{ border: none; border-top: 1px solid {c['rule']}; top: -1px; padding-top: 10px; background: transparent; }}
QTabBar::tab {{ font-family: {body}; font-size: {size}px; font-weight: 500; color: {c['muted']}; background: {c['pressed']}; border: 1px solid {c['rule']}; border-top-left-radius: 4px; border-top-right-radius: 4px; margin-top: 2px; margin-right: 4px; padding: 2px 12px; min-height: 22px; }}
QTabBar::tab:selected {{ margin-top: 0px; color: {c['text']}; font-weight: 600; background: {c['paper']}; border-color: {c['cedar_button']}; border-top: 2px solid {c['gold']}; border-bottom-color: {c['paper']}; }}
QTabBar::tab:hover:!selected {{ color: {c['text']}; }}
QTabWidget#storyEventSteps > QTabBar::tab, QTabWidget#sceneInspector QTabBar::tab {{ font-size: {size - 1}px; padding: 2px 9px; min-height: 22px; }}
QTabWidget#conversationTabs[compact="true"] > QTabBar::tab {{ font-size: {size - 1}px; padding: 2px 6px; margin-right: 2px; min-height: 22px; }}
QScrollArea {{ border: none; }}
""" + _table_cell_rules(c) + _semantic_rules(c) + _shared_chrome_rules(c, body, size) + _widget_rules(c, size)


def build_stylesheet(pieces, *, easy_read=False):
    c, pixel = COLORS, pixel_family()
    body = READABLE_FAMILIES
    size = 15 if easy_read else 13
    display = READABLE_FAMILIES if easy_read else f'"{pixel}"'
    if any(role not in pieces for role in REQUIRED_ROLES):
        return _plain_stylesheet(c, display, body, size, easy_read)
    textbox_margin = pieces["textbox"].margin
    topbar_btn_h = max(16, 32 - 2 * pieces["button"].margin - 4)
    topbar_primary_h = max(16, 32 - 2 * pieces["button_primary"].margin - 4)
    return f"""
QWidget {{ font-family: {body}; font-size: {size}px; color: {c['text']}; }}
QMainWindow, QDialog, QWidget#workspace, QWidget#welcome, QScrollArea, QScrollArea > QWidget > QWidget {{ background: {c['page']}; }}
QWidget#sidebar {{ background-color: {c['sidebar']}; background-image: url("{_image(pieces, 'sidebar')}"); background-position: top right; background-repeat: repeat-y; border-right: 2px solid {c['cedar_dark']}; }}
QFrame#brandPlaque {{ {_slice(pieces, 'brand_plaque')} padding: 0; }}
QFrame#brandPlaque:hover {{ {_border(pieces, 'panel_hover', 'brand_plaque')} background: {c['gold_soft']}; }}
QFrame#brandPlaque[pressed="true"] {{ {_border(pieces, 'button_pressed', 'brand_plaque')} background: {c['pressed']}; }}
QFrame#brandPlaque:focus {{ {_border(pieces, 'panel_drop', 'brand_plaque')} background: {c['gold_soft']}; }}
QWidget#sidebar > QFrame#panel {{ {_slice(pieces, 'sidebar_card')} }}
QFrame#spotlightCard {{ {_slice(pieces, 'panel_spotlight')} }}
""" + _typography_rules(c, display, body, size, easy_read) + f"""
QFrame#card, QFrame#profile, QFrame#panel {{ {_slice(pieces, 'panel')} }}
QFrame#workspaceSeparator {{ background: {c['rule']}; border: none; min-height: 1px; max-height: 1px; }}
QFrame#sidebarSeparator {{ background: {c['cedar_mid']}; border: none; min-height: 1px; max-height: 1px; }}
QPushButton {{ font-family: {body}; font-size: {size}px; font-weight: 600; color: {c['text']}; {_slice(pieces, 'button')} padding: 2px 11px; min-height: 24px; }}
QPushButton:focus {{ outline: 1px dotted {c['cedar_dark']}; outline-offset: -3px; {_border(pieces, 'button_hover', 'button')} }}
QPushButton:hover {{ {_border(pieces, 'button_hover', 'button')} }}
QPushButton:pressed {{ {_border(pieces, 'button_pressed', 'button')} }}
QPushButton:checked {{ border-image: none; background: {c['gold_soft']}; border: 1.5px solid {c['cedar_dark']}; border-radius: 4px; color: {c['text']}; padding: 3px 11px; }}
QPushButton:checked:hover {{ border-image: none; background: {c['selected']}; border-color: {c['wood_outer']}; color: {c['text']}; }}
QPushButton:checked:focus {{ border-image: none; border: 1.5px solid {c['gold']}; outline: none; }}
QPushButton:disabled {{ color: {c['disabled']}; {_border(pieces, 'button_disabled', 'button')} }}
QPushButton#primary {{ color: {c['primary_text']}; {_slice(pieces, 'button_primary')} }}
QPushButton#primary::menu-indicator {{ image: url("{_image(pieces, 'dropdown_arrow_light')}"); subcontrol-origin: padding; subcontrol-position: right center; width: 16px; height: 18px; right: 2px; }}
QPushButton#primary:focus {{ color: {c['primary_text']}; outline: 1px dotted {c['primary_text']}; outline-offset: -3px; {_border(pieces, 'button_primary_hover', 'button_primary')} }}
QPushButton#primary:hover {{ color: {c['primary_text']}; {_border(pieces, 'button_primary_hover', 'button_primary')} }}
QPushButton#primary:pressed {{ color: {c['primary_text']}; {_border(pieces, 'button_primary_pressed', 'button_primary')} }}
QPushButton#primary:disabled {{ color: {c['primary_text']}; {_border(pieces, 'button_primary_disabled', 'button_primary')} }}
QPushButton#danger {{ color: {c['danger']}; {_slice(pieces, 'button_danger')} }}
QPushButton#danger:focus {{ color: {c['danger']}; outline: 1px dotted {c['danger']}; outline-offset: -3px; {_border(pieces, 'button_danger_hover', 'button_danger')} }}
QPushButton#danger:hover {{ color: {c['danger']}; {_border(pieces, 'button_danger_hover', 'button_danger')} }}
QPushButton#danger:pressed {{ color: {c['danger']}; {_border(pieces, 'button_danger_pressed', 'button_danger')} }}
QPushButton#danger:disabled {{ color: {c['disabled']}; {_border(pieces, 'button_danger_disabled', 'button_danger')} }}
QPushButton#sidebarAction {{ color: {c['text']}; {_slice(pieces, 'button')} padding: 2px 12px; text-align: center; }}
QPushButton#sidebarAction:focus {{ outline: 1px dotted {c['cedar_dark']}; outline-offset: -3px; {_border(pieces, 'button_hover', 'button')} }}
QPushButton#sidebarAction:hover {{ {_border(pieces, 'button_hover', 'button')} }}
QPushButton#sidebarAction:pressed {{ {_border(pieces, 'button_pressed', 'button')} }}
QPushButton#sidebarAction:disabled {{ color: {c['disabled']}; {_border(pieces, 'button_disabled', 'button')} }}
QPushButton#designerToggle {{ min-height: {topbar_btn_h}px; max-height: {topbar_btn_h}px; padding: 2px 11px; }}
QPushButton#primary[topbar="true"] {{ min-height: {topbar_primary_h}px; max-height: {topbar_primary_h}px; padding: 2px 12px; }}
QPushButton#designerToggle:checked {{ background: {c['gold_soft']}; border-image: none; border: 1.5px solid {c['gold']}; border-radius: 4px; color: {c['text']}; min-height: 25px; max-height: 25px; padding: 2px 12px; }}
QPushButton#designerToggle:checked:hover {{ background: {c['warning_soft']}; border-color: {c['cedar_dark']}; color: {c['text']}; }}
QPushButton#designerToggle:checked:pressed {{ background: {c['selected']}; border-color: {c['wood_outer']}; color: {c['text']}; }}
QPushButton#designerToggle:checked:focus {{ border: 1.5px solid {c['cedar_dark']}; outline: none; }}
QPushButton#quiet, QPushButton#sidebarOpen {{ border-image: none; border: 1px solid transparent; border-radius: 4px; background: transparent; color: {c['link']}; font-weight: 500; padding: 4px 8px; text-align: left; }}
QPushButton#quiet:focus, QPushButton#sidebarOpen:focus {{ border: 1px dotted {c['rule_strong']}; outline: none; }}
QPushButton#quiet:hover, QPushButton#sidebarOpen:hover {{ color: {c['text']}; background: {c['nav_hover']}; }}
QPushButton#quiet:pressed, QPushButton#sidebarOpen:pressed {{ color: {c['text']}; background: {c['pressed']}; }}
QPushButton#quiet:checked {{ border-image: none; color: {c['text']}; background: {c['selected']}; border: 1px solid {c['cedar_button']}; border-radius: 4px; font-weight: 600; }}
QPushButton#quiet:checked:hover {{ border-image: none; color: {c['text']}; background: {c['gold_soft']}; border-color: {c['cedar_dark']}; }}
QPushButton#quiet:disabled, QPushButton#sidebarOpen:disabled {{ color: {c['disabled']}; background: transparent; }}
QWidget#sidebar QPushButton#sidebarOpen {{ color: {c['link']}; padding: 4px 8px; }}
QWidget#sidebar QPushButton#sidebarOpen:focus {{ border: 1px dotted {c['rule_strong']}; outline: none; }}
QWidget#sidebar QPushButton#sidebarOpen:hover {{ color: {c['text']}; background: {c['nav_hover']}; }}
QWidget#sidebar QPushButton#sidebarOpen:pressed {{ color: {c['text']}; background: {c['pressed']}; }}
QWidget#sidebar QPushButton#sidebarOpen:disabled {{ color: {c['disabled']}; background: transparent; }}
QToolButton {{ font-family: {body}; font-size: {size}px; font-weight: 600; color: {c['text']}; {_slice(pieces, 'button')} padding: 2px 11px; min-height: 24px; }}
QToolButton[popupMode="2"] {{ padding-right: 24px; }}
QToolButton:focus {{ outline: 1px dotted {c['cedar_dark']}; outline-offset: -3px; {_border(pieces, 'button_hover', 'button')} }}
QToolButton:hover {{ {_border(pieces, 'button_hover', 'button')} }}
QToolButton:pressed, QToolButton:checked {{ {_border(pieces, 'button_pressed', 'button')} }}
QToolButton:disabled {{ color: {c['disabled']}; {_border(pieces, 'button_disabled', 'button')} }}
QToolButton::menu-indicator {{ image: url("{_image(pieces, 'dropdown_arrow')}"); subcontrol-origin: padding; subcontrol-position: right center; width: 16px; height: 18px; right: 2px; }}
QToolButton#primary {{ color: {c['primary_text']}; {_slice(pieces, 'button_primary')} }}
QToolButton#primary:focus {{ color: {c['primary_text']}; outline: 1px dotted {c['primary_text']}; outline-offset: -3px; {_border(pieces, 'button_primary_hover', 'button_primary')} }}
QToolButton#primary:hover {{ color: {c['primary_text']}; {_border(pieces, 'button_primary_hover', 'button_primary')} }}
QToolButton#primary:pressed, QToolButton#primary:checked {{ color: {c['primary_text']}; {_border(pieces, 'button_primary_pressed', 'button_primary')} }}
QToolButton#primary:disabled {{ color: {c['primary_text']}; {_border(pieces, 'button_primary_disabled', 'button_primary')} }}
QToolButton#primary::menu-indicator {{ image: url("{_image(pieces, 'dropdown_arrow_light')}"); subcontrol-origin: padding; subcontrol-position: right center; width: 16px; height: 18px; right: 2px; }}
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QComboBox {{ {_slice(pieces, 'textbox')} background: transparent; padding: 3px 6px; selection-background-color: {c['selection']}; selection-color: {c['text']}; }}
QComboBox {{ padding-right: 26px; }}
QSpinBox {{ padding-right: 22px; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QComboBox:focus {{ {_border(pieces, 'textbox_focus', 'textbox')} }}
QLineEdit:read-only, QPlainTextEdit:read-only {{ color: {c['muted']}; }}
QLineEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{ border-image: none; color: {c['disabled']}; background: {c['highlight']}; border: 1px solid {c['rule']}; border-radius: 4px; padding: {textbox_margin + 2}px {textbox_margin + 5}px; }}
QLineEdit[error="true"], QPlainTextEdit[error="true"], QTextEdit[error="true"], QSpinBox[error="true"], QComboBox[error="true"],
QLineEdit[error="true"]:focus, QPlainTextEdit[error="true"]:focus, QTextEdit[error="true"]:focus, QSpinBox[error="true"]:focus, QComboBox[error="true"]:focus {{ color: {c['error']}; {_border(pieces, 'textbox_error', 'textbox')} }}
QLineEdit#storyEventTitle {{ font-family: {display}; font-size: {20 if easy_read else 22}px; font-weight: {600 if easy_read else 400}; border-image: none; border: {textbox_margin}px solid transparent; background: transparent; padding: 3px 6px; }}
QLineEdit#storyEventTitle:hover {{ background: {c['hover']}; }}
QLineEdit#storyEventTitle:focus {{ {_slice(pieces, 'textbox_focus')} background: transparent; padding: 3px 6px; }}
QLineEdit#storyEventTitle[error="true"], QLineEdit#storyEventTitle[error="true"]:focus {{ {_slice(pieces, 'textbox_error')} color: {c['error']}; padding: 3px 6px; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: right center; width: 20px; height: 22px; border: none; border-image: url("{_image(pieces, 'dropdown_arrow')}") 0 0 0 0 stretch stretch; }}
QComboBox::down-arrow {{ image: none; }}
QComboBox QAbstractItemView {{ background: {c['paper']}; color: {c['text']}; border: 1px solid {c['rule_strong']}; padding: 3px; selection-background-color: {c['selection']}; selection-color: {c['text']}; outline: none; }}
QSpinBox::up-button, QSpinBox::down-button {{ subcontrol-origin: padding; width: 18px; border: none; border-left: 1px solid {c['rule']}; background: transparent; }}
QSpinBox::up-button {{ subcontrol-position: top right; }}
QSpinBox::down-button {{ subcontrol-position: bottom right; }}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: {c['hover']}; }}
QSpinBox::up-button:pressed, QSpinBox::down-button:pressed {{ background: {c['pressed']}; }}
QSpinBox::up-arrow {{ image: url("{_image(pieces, 'spin_up')}"); width: 12px; height: 8px; }}
QSpinBox::down-arrow {{ image: url("{_image(pieces, 'spin_down')}"); width: 12px; height: 8px; }}
QCheckBox {{ spacing: 8px; background: transparent; padding: 2px 3px; border: 1px solid transparent; }}
QCheckBox:focus {{ border: 1px dotted {c['rule_strong']}; outline: none; }}
QCheckBox:disabled {{ color: {c['disabled']}; }}
QCheckBox::indicator {{ width: 18px; height: 18px; image: url("{_image(pieces, 'checkbox_off')}"); }}
QCheckBox::indicator:checked {{ image: url("{_image(pieces, 'checkbox_on')}"); }}
QCheckBox::indicator:disabled {{ image: url("{_image(pieces, 'checkbox_off_disabled')}"); }}
QCheckBox::indicator:checked:disabled {{ image: url("{_image(pieces, 'checkbox_on_disabled')}"); }}
QRadioButton {{ spacing: 8px; background: transparent; padding: 2px 3px; border: 1px solid transparent; }}
QRadioButton:focus {{ border: 1px dotted {c['rule_strong']}; outline: none; }}
QRadioButton:disabled {{ color: {c['disabled']}; }}
QRadioButton::indicator {{ width: 18px; height: 18px; image: url("{_image(pieces, 'radio_off')}"); }}
QRadioButton::indicator:hover {{ background: {c['hover']}; }}
QRadioButton::indicator:checked {{ image: url("{_image(pieces, 'radio_on')}"); }}
QRadioButton::indicator:disabled {{ image: url("{_image(pieces, 'radio_off_disabled')}"); background: transparent; }}
QRadioButton::indicator:checked:disabled {{ image: url("{_image(pieces, 'radio_on_disabled')}"); background: transparent; }}
QListWidget, QTableWidget, QTreeWidget {{ background: {c['paper']}; border: 1px solid {c['rule']}; border-radius: 4px; color: {c['text']}; outline: none; }}
QListWidget::item {{ padding: 7px 10px; border: 1px solid transparent; border-radius: 4px; }}
QListWidget::item:hover {{ background: {c['hover']}; }}
QListWidget::item:selected {{ background: {c['selected']}; color: {c['text']}; border: 1px solid {c['cedar_button']}; }}
QListWidget#navigation {{ background: transparent; border: none; font-family: {body}; font-size: {size}px; font-weight: 500; }}
QListWidget#navigation::item {{ color: {c['text']}; padding: 5px 30px 5px 10px; margin: 1px 0; border-radius: 4px; border: 1px solid transparent; }}
QListWidget#navigation::item:hover {{ background: {c['nav_hover']}; }}
QListWidget#navigation::item:selected {{ color: {c['text']}; font-weight: 600; background: transparent; {_slice(pieces, 'nav_selected')} padding: 2px 26px 2px 6px; }}
QListWidget#giftTiles {{ background: {c['paper']}; border: 1px solid {c['table_grid']}; font-size: {size - 1}px; }}
QListWidget#giftTiles[dropTarget="true"] {{ background: {c['gold_soft']}; border-color: {c['gold']}; }}
QTableWidget {{ gridline-color: {c['table_grid']}; alternate-background-color: {c['table_alt']}; selection-background-color: {c['selected']}; selection-color: {c['text']}; }}
QTabWidget::pane {{ border: none; border-top: 1px solid {c['rule']}; top: -1px; padding-top: 10px; background: transparent; }}
QTabBar::tab {{ font-family: {body}; font-size: {size}px; font-weight: 500; color: {c['muted']}; margin-top: 2px; margin-right: 4px; padding: 2px 12px; min-height: 22px; {_slice(pieces, 'tab_idle')} }}
QTabBar::tab:selected {{ {_border(pieces, 'tab')} margin-top: 0px; color: {c['text']}; font-weight: 600; }}
QTabBar::tab:hover:!selected {{ color: {c['text']}; }}
QTabBar::tab:focus {{ color: {c['text']}; outline: 1px dotted {c['cedar_dark']}; outline-offset: -3px; }}
QTabWidget#storyEventSteps > QTabBar::tab, QTabWidget#sceneInspector QTabBar::tab {{ font-size: {size - 1}px; padding: 2px 9px; min-height: 22px; }}
QTabWidget#conversationTabs[compact="true"] > QTabBar::tab {{ font-size: {size - 1}px; padding: 2px 6px; margin-right: 2px; min-height: 22px; }}
QScrollArea {{ border: none; }}
QScrollBar:vertical {{ width: 10px; background: transparent; margin: 2px; }}
QScrollBar:horizontal {{ height: 10px; background: transparent; margin: 2px; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ {_slice(pieces, 'scroll_thumb')} min-height: 28px; min-width: 28px; }}
QScrollBar::add-page, QScrollBar::sub-page {{ {_slice(pieces, 'scroll_track')} }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
""" + _table_cell_rules(c) + _semantic_rules(c, pieces) + _shared_chrome_rules(c, body, size) + _widget_rules(c, size, pieces)
