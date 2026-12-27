"""The desktop workspace and its project lifecycle."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from functools import partial
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import zipfile

from PySide6.QtCore import Qt, QByteArray, QFile, QObject, QRect, QRectF, QSize, QSaveFile, QIODevice, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QFontMetrics, QImage, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QStackedWidget, QScrollArea,
    QListWidget, QListWidgetItem, QFrame, QFileDialog, QMessageBox, QTabWidget,
    QApplication, QLabel, QLineEdit, QMenu, QPlainTextEdit, QTextEdit,
    QAbstractScrollArea, QDialog, QSizePolicy, QSpacerItem, QStyle, QStyledItemDelegate,
)
from shiboken6 import isValid

from meetcute_core.anchors import parse_studio_anchor
from meetcute_core.custom_items import (
    parse_custom_items,
    qualified_custom_item_id,
    unqualified_custom_item_id,
)
from meetcute_core.projects import (
    new_project, load_project, save_project, copy_project, project_path,
    resolve_artwork, ProjectError,
)
from meetcute_core.validation import validate_draft, DraftValidationError, EDITABLE_FIELDS
from meetcute_core.gift_reactions import is_gift_dialogue
from meetcute_core.exporting import validate_character, build_mod_archive, ExportValidationError
from meetcute_core.artwork import inspect_artwork, ArtworkValidationError
from meetcute_core.interior_runtime import INTERIORS_MOD_ID, INTERIORS_MIN_GAME_VERSION, INTERIORS_MIN_SMAPI_VERSION
from meetcute_core.romance import new_romance_events
from meetcute_core.routine import ACTIVE_FESTIVAL_BY_ID, is_v2_routine
from meetcute_core.starters import create_starter_project
from meetcute_core.story import is_v2_event
from meetcute_designer.context import STEP_LABELS, WorkspaceContext, parse_story_anchor
from . import __version__
from .artwork_page import ArtworkPage
from .dialogue_tools import portrait_frames
from .editors import IdentityPage, DialoguePage, SchedulePage
from .gifts_page import GiftsPage
from .gift_reactions import GiftReactionsPage
from .letters_quests_page import LettersQuestsPage
from .movies_page import MoviesPage
from .romance_page import RomancePage
from .routine import RoutineStudioPage
from .playtest_page import PlaytestPage
from .life_page import LifePage
from .world_page import WorldPage
from .location_picker import MapSelector
from meetcute_core.playtesting import record_export, record_install
from .theme import apply_theme, ensure_readable_font, heart_icon
from .game_connection import game_connection, open_find_game
from .skin import COLORS, current_notice, easy_read_enabled, set_easy_read
from .welcome_page import WelcomePage
from .overview_page import OverviewPage
from .new_character import NewCharacterDialog
from .designer_artwork import build_custom_item_artwork_prompt, build_event_artwork_prompt
from .designer_panel import DesignerPanel
from .pixel_widgets import PortraitFrame
from . import craft_icons
from . import designer_setup
from . import game_import
from meetcute_core.library import TRASH_NAME, character_folder, default_library_root, new_project_path, remember_recent
from meetcute_core.progress import completed_steps, next_step, project_progress
from meetcute_core.route_maps import load_route_map
from .navigation_icons import navigation_icon
from .widgets import label, button, card
from .project_history import ProjectHistoryController
from .autosave import AutosaveController



SECTIONS = [
    ("overview", "Overview", "Your character at a glance.", "See what's done and what to try next."),
    ("identity", "About them", "A new face in the valley.", "Their name, birthday, personality, social circle, and where they live."),
    ("dialogue", "Conversations", "Something only they would say.", "Everyday chats, story and gift reactions, married life, and movies."),
    ("schedule", "Daily routine", "Daily routine & festivals", "Where they go each day, their animations and sprites, and how they celebrate valley festivals."),
    ("gifts", "Gifts", "Gift tastes & signature items", "Set gift tastes, design 16×16 signature items, and write cooking or crafting recipes."),
    ("story", "Heart events", "Every heart brings you closer.", "Write and stage the scenes at each friendship level."),
    ("letters", "Letters & quests", "Letters & quests", "Send mailbox letters with gifts, recipes, or quests, and build journal quests."),
    ("artwork", "Portraits & sprites", "Let their personality show.", "Their portraits, walking sprites, and seasonal outfits."),
    ("home", "Home", "Home", "Decorate their home before marriage, and their spouse room and patio after."),
    ("export", "Play in Stardew", "Bring them into Stardew Valley.", "Check your character, put them in your game, and playtest their story."),
]
SECTION_INDEX = {section[0]: index for index, section in enumerate(SECTIONS)}

PROGRESS_ROLE = Qt.ItemDataRole.UserRole + 1
NEXT_ROLE = Qt.ItemDataRole.UserRole + 2

UNTITLED_SECTIONS = {"home", "overview", "story", "artwork", "schedule"}

WINDOW_GEOMETRY_KEY = "window/geometry"
SIDEBAR_VISIBLE_KEY = "view/sidebarVisible"

EXTERNAL_HISTORY_FIELDS = {"exports", "installation", "installations", "last_export", "last_install", "updated_at"}


class _SharedCatalog(dict):
    """Immutable item_catalog wrapper that avoids deep-copying large catalogs on every undo snapshot."""

    def __deepcopy__(self, memo):
        return self


def _shortcut_text(shortcut) -> str:
    return QKeySequence(shortcut).toString(QKeySequence.SequenceFormat.NativeText)


def _set_widget_property(widget, name, value):
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def _saved_sidebar_visible() -> bool:
    settings = game_import.game_import_settings()
    if not hasattr(settings, "value"):
        return True
    raw = settings.value(SIDEBAR_VISIBLE_KEY, True)
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() not in ("false", "0", "no", "off")


_IDENTITY_LABELS = {
    "name": "Character name",
    "internal_name": "Internal ID",
    "season": "Birthday",
    "day": "Birthday",
    "home_map": "Home location",
    "home_x": "Home location",
    "home_y": "Home location",
    "tagline": "Tagline",
    "occupation": "Occupation",
    "bio": "Bio",
    "romanceable": "Romance setting",
    "portrait": "Portrait sheet",
    "sprite": "Walking sprite",
    "artwork": "Portraits & sprites",
    "gifts": "Gifts",
    "export": "Export",
    "project": "Project",
    "world": "Home",
    "interior": "Home interior",
}
_TASTE_LABELS = {"love": "Loved gifts", "like": "Liked gifts", "neutral": "Neutral gifts", "dislike": "Disliked gifts", "hate": "Hated gifts"}
_LIFE_KIND_LABELS = {"dialogues": "Story reaction", "spouse_dialogue": "Marriage dialogue", "routines": "Conditional routine"}
_SCHEDULE_COLUMNS = {"time": 0, "location": 1, "x": 2, "y": 3, "facing": 4, "activity": 5}


def format_issue_field(field, document=None):
    """Turn an internal validation path like 'events.0.story.beats.2.text' into friendly player copy."""
    raw = str(field or "").strip()
    if not raw:
        return "Character"
    parts = raw.split(".")
    group = parts[0]
    character = document.get("character", {}) if isinstance(document, dict) else {}
    world = document.get("world", {}) if isinstance(document, dict) else {}

    if len(parts) == 1 and group in _IDENTITY_LABELS:
        return _IDENTITY_LABELS[group]

    if group == "appearances":
        variant = parts[1].replace("_", " ").title() if len(parts) > 1 else "Seasonal"
        kind = {"portrait": "portrait", "sprite": "sprite"}.get(parts[2] if len(parts) > 2 else "", "artwork")
        return f"{variant} {kind}"

    if group == "dialogues":
        if len(parts) > 1 and parts[1].isdigit():
            idx = int(parts[1])
            rows = character.get("dialogues", []) if isinstance(character, dict) else []
            trigger = rows[idx].get("trigger", "") if 0 <= idx < len(rows) and isinstance(rows[idx], dict) else ""
            suffix = trigger if trigger else f"Line #{idx + 1}"
            return f"Conversations · {suffix}"
        return "Conversations"

    if group == "schedule":
        if len(parts) > 1 and parts[1].isdigit():
            idx = int(parts[1])
            return f"Daily routine · Stop #{idx + 1}"
        return "Daily routine"

    if group == "routine":
        if parts[1:2] == ["festivals"] and len(parts) > 2:
            fid = parts[2]
            fdef = ACTIVE_FESTIVAL_BY_ID.get(fid)
            fname = fdef.name if fdef is not None else fid
            return f"Daily routine · Festival · {fname}"
        if parts[1:2] == ["rules"] and len(parts) > 2 and parts[2].isdigit():
            r_idx = int(parts[2])
            extra = f" · Stop #{int(parts[4]) + 1}" if len(parts) > 4 and parts[3] == "stops" and parts[4].isdigit() else ""
            return f"Daily routine · Schedule #{r_idx + 1}{extra}"
        if parts[1:2] == ["special_days"]:
            return "Daily routine · Special Days"
        return "Daily routine & festivals"

    if group == "gifts":
        if parts[1:2] == ["reactions"]:
            suffix = f" · {parts[2].title()}" if len(parts) > 2 else ""
            return f"Conversations · Gift reactions{suffix}"
        if len(parts) > 1 and parts[1] in _TASTE_LABELS:
            return f"Gifts · {_TASTE_LABELS[parts[1]]}"
        return "Gifts"

    if group == "events":
        if len(parts) > 1 and parts[1].isdigit():
            idx = int(parts[1])
            rows = character.get("events", []) if isinstance(character, dict) else []
            event = rows[idx] if 0 <= idx < len(rows) and isinstance(rows[idx], dict) else {}
            title = (event.get("name") or "").strip() or (f"{event.get('hearts')}-heart event" if event.get("hearts") is not None else f"Event #{idx + 1}")
            extra = ""
            if "beats" in parts:
                b_pos = parts.index("beats")
                if b_pos + 1 < len(parts) and parts[b_pos + 1].isdigit():
                    extra = f" · Beat #{int(parts[b_pos + 1]) + 1}"
                else:
                    extra = " · Script"
            elif "actors" in parts:
                extra = " · Cast"
            return f"Heart event · {title}{extra}"
        return "Heart events"

    if group == "relationships":
        if len(parts) > 1 and parts[1].isdigit():
            idx = int(parts[1])
            rows = character.get("relationships", []) if isinstance(character, dict) else []
            rel = rows[idx] if 0 <= idx < len(rows) and isinstance(rows[idx], dict) else {}
            name = (rel.get("name") or "").strip() or f"#{idx + 1}"
            return f"Social circle · {name}"
        return "Social circle"

    if group == "movies":
        if parts[1:2] == ["concessions"]:
            return "Conversations · Movie snacks"
        if len(parts) > 1 and parts[1] in ("invite_dialogue", "spouse_invite_dialogue", "reject_movie_dialogue"):
            return "Conversations · Movie invitations"
        return "Conversations · Movies"

    if group == "mail":
        if len(parts) > 1 and parts[1].isdigit():
            idx = int(parts[1])
            rows = character.get("mail", []) if isinstance(character, dict) else []
            rec = rows[idx] if 0 <= idx < len(rows) and isinstance(rows[idx], dict) else {}
            title = (rec.get("title") or rec.get("slug") or "").strip() or f"Letter #{idx + 1}"
            return f"Letters & quests · {title}"
        return "Letters & quests · Mailbox"

    if group == "quests":
        if len(parts) > 1 and parts[1].isdigit():
            idx = int(parts[1])
            rows = character.get("quests", []) if isinstance(character, dict) else []
            rec = rows[idx] if 0 <= idx < len(rows) and isinstance(rows[idx], dict) else {}
            title = (rec.get("title") or rec.get("slug") or "").strip() or f"Quest #{idx + 1}"
            return f"Letters & quests · {title}"
        return "Letters & quests · Quests"

    if group in ("custom_items", "custom_recipes"):
        if len(parts) > 1 and parts[1].isdigit():
            idx = int(parts[1])
            rows = character.get(group, []) if isinstance(character, dict) else []
            rec = rows[idx] if 0 <= idx < len(rows) and isinstance(rows[idx], dict) else {}
            label_name = (rec.get("display_name") or rec.get("slug") or "").strip() or f"#{idx + 1}"
            prefix = "Signature item" if group == "custom_items" else "Signature recipe"
            return f"Gifts · {prefix} · {label_name}"
        return "Gifts · Signature items"

    if group == "storyline":
        if len(parts) > 2 and parts[1] == "chapters" and parts[2].isdigit():
            return f"Storyline · Chapter #{int(parts[2]) + 1}"
        return "Storyline"

    if group == "life":
        kind = parts[1] if len(parts) > 1 else ""
        base = _LIFE_KIND_LABELS.get(kind, "Life rule")
        if len(parts) > 2 and parts[2].isdigit():
            idx = int(parts[2])
            records = (character.get("life", {}) or {}).get(kind, []) if isinstance(character, dict) else []
            rec = records[idx] if 0 <= idx < len(records) and isinstance(records[idx], dict) else {}
            name = (rec.get("name") or "").strip() or f"#{idx + 1}"
            extra = ""
            if "stops" in parts:
                s_pos = parts.index("stops")
                if s_pos + 1 < len(parts) and parts[s_pos + 1].isdigit():
                    extra = f" · Stop #{int(parts[s_pos + 1]) + 1}"
            return f"{base} · {name}{extra}"
        return base

    if group == "world":
        if len(parts) > 2 and parts[1] == "locations" and parts[2].isdigit():
            idx = int(parts[2])
            locations = world.get("locations", []) if isinstance(world, dict) else []
            loc = locations[idx] if 0 <= idx < len(locations) and isinstance(locations[idx], dict) else {}
            name = (loc.get("name") or "").strip() or f"Place #{idx + 1}"
            extra = ""
            if "entrance" in parts:
                extra = " · Entrance"
            elif "interior" in parts:
                extra = " · Interior"
            elif "map" in parts:
                extra = " · Map"
            return f"Home · {name}{extra}"
        if len(parts) > 2 and parts[1] == "dependencies" and parts[2].isdigit():
            return f"Home · Required mod #{int(parts[2]) + 1}"
        return "Home"

    if group == "artwork":
        return "Portraits & sprites"

    return _IDENTITY_LABELS.get(group, raw.replace("_", " ").replace(".", " · ").capitalize())


def _extract_manifest_from_archive(payload, fallback_name):
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        entry = next(
            (name for name in archive.namelist() if name.endswith("/manifest.json") or name == "manifest.json"),
            f"[CP] {fallback_name}/manifest.json",
        )
        try:
            return json.loads(archive.read(entry))
        except (KeyError, ValueError):
            return {}


class _ElidingLabel(QLabel):
    """Single-line label that shrinks cleanly and paints right-elided text while preserving text()."""

    def sizeHint(self):
        base = super().sizeHint()
        text = self.text()
        if not text:
            return base
        metrics_width = self.fontMetrics().horizontalAdvance(text) + 2 * self.margin() + 4
        return QSize(max(base.width(), metrics_width), base.height())

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def displayed_text(self, width: int | None = None) -> str:
        text = self.text()
        if not text:
            return ""
        if width is None:
            rect = self.contentsRect()
            margin = self.margin()
            width = rect.width() - 2 * margin
        if width <= 0:
            return ""
        metrics = self.fontMetrics()
        if metrics.horizontalAdvance(text) <= width:
            return text
        return metrics.elidedText(text, Qt.TextElideMode.ElideRight, width)

    def paintEvent(self, event):
        painter = QPainter(self)
        self.drawFrame(painter)
        rect = self.contentsRect()
        margin = self.margin()
        if margin:
            rect = rect.adjusted(margin, margin, -margin, -margin)
        display = self.displayed_text(rect.width())
        if display:
            self.style().drawItemText(
                painter,
                rect,
                int(self.alignment() | Qt.TextFlag.TextSingleLine),
                self.palette(),
                self.isEnabled(),
                display,
                self.foregroundRole(),
            )
        painter.end()


class _BreadcrumbLabel(_ElidingLabel):
    """Single-line breadcrumb that elides long prefixes while keeping the section suffix visible."""

    def displayed_text(self, width: int | None = None) -> str:
        text = self.text()
        if not text:
            return ""
        if width is None:
            rect = self.contentsRect()
            margin = self.margin()
            width = rect.width() - 2 * margin
        if width <= 0:
            return ""
        metrics = self.fontMetrics()
        if metrics.horizontalAdvance(text) <= width:
            return text
        if "  /  " in text:
            prefix, suffix = text.split("  /  ", 1)
            tail = f"  /  {suffix}"
            remaining = width - metrics.horizontalAdvance(tail)
            if remaining >= metrics.horizontalAdvance("…"):
                elided_prefix = metrics.elidedText(prefix, Qt.TextElideMode.ElideRight, remaining)
                candidate = f"{elided_prefix}{tail}"
                if elided_prefix and metrics.horizontalAdvance(candidate) <= width:
                    return candidate
                if elided_prefix:
                    overshoot = metrics.horizontalAdvance(candidate) - width
                    tighter = metrics.elidedText(prefix, Qt.TextElideMode.ElideRight, max(0, remaining - overshoot))
                    if tighter and metrics.horizontalAdvance(f"{tighter}{tail}") <= width:
                        return f"{tighter}{tail}"
        return metrics.elidedText(text, Qt.TextElideMode.ElideRight, width)


class _ClickableFrame(QFrame):
    """Compact panel that emits clicked on left-button release or Enter/Space."""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setProperty("pressed", False)

    def _set_pressed(self, active: bool):
        _set_widget_property(self, "pressed", bool(active))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._set_pressed(True)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        was_pressed = bool(self.property("pressed"))
        self._set_pressed(False)
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            event.accept()
            return
        if was_pressed:
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        if self.property("pressed"):
            self._set_pressed(False)
        super().leaveEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)


def scroll_page(page):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(page)
    return scroll


class _ConversationTabs(QTabWidget):
    """Keep Gift reactions within reach when the designer narrows the workspace."""

    def __init__(self):
        super().__init__()
        self.setObjectName("conversationTabs")
        self.setDocumentMode(True)
        self._captions = []
        self._compact = False
        self.setProperty("compact", False)

    def add_page(self, page, title, short_title):
        index = self.addTab(page, title)
        self.setTabToolTip(index, title)
        self._captions.append((title, short_title))
        return index

    def _sync_compact(self, width: int) -> None:
        if width <= 0 or not self._captions:
            return
        metrics = self.fontMetrics()
        compact = width < sum(metrics.horizontalAdvance(t) + 42 for t, _ in self._captions)
        for index, (title, short_title) in enumerate(self._captions):
            text = short_title if compact else title
            if self.tabText(index) != text:
                self.setTabText(index, text)
        if compact != self._compact:
            self._compact = compact
            self.setProperty("compact", compact)
            self.style().unpolish(self)
            self.style().polish(self)
            tb = self.tabBar()
            tb.style().unpolish(tb)
            tb.style().polish(tb)
            tb.updateGeometry()
            self.updateGeometry()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_compact(self.width())

    def resizeEvent(self, event):
        self._sync_compact(event.size().width())
        super().resizeEvent(event)


def _export_completion_message(filename, manifest):
    """Describe installation requirements from the archive actually written."""
    message = (f"Saved {filename}.\n\n"
               "Next, open Put in game & playtest to install it into your Mods folder. "
               "You'll need SMAPI and Content Patcher installed too.")
    required = [entry for entry in manifest.get("Dependencies", []) if entry.get("IsRequired", True)]
    if required:
        requirements = [entry["UniqueID"] + (f" {entry['MinimumVersion']}+" if entry.get("MinimumVersion") else "")
                        for entry in required]
        message += "\n\nInstall these required mods separately:\n" + "\n".join("• " + name for name in requirements)
    if any(entry["UniqueID"].casefold() == INTERIORS_MOD_ID.casefold() for entry in required):
        message += ("\n\nMEETC#TE Interiors is the required companion for designed homes and spouse rooms. "
                    "Its DLL is not included in this ZIP; install it separately. "
                    f"Designed interiors need Stardew Valley {INTERIORS_MIN_GAME_VERSION}+ and SMAPI {INTERIORS_MIN_SMAPI_VERSION}+.")
    return message + "\n\nStart Stardew Valley through SMAPI and say hello in a test save before sharing!"



class ValidationIssueDelegate(QStyledItemDelegate):
    """Render validation entries with clear severity bars, readable labels, and click-to-fix affordance."""

    _THEMES = {
        "error": ("Fix", "danger", "danger_soft", "danger_rule"),
        "warning": ("Check", "warning", "warning_soft", "warning_rule"),
        "success": ("Ready", "success", "success_soft", "success_rule"),
    }

    def _parts(self, index):
        issue = index.data(Qt.ItemDataRole.UserRole) or {}
        level = issue.get("level", "warning")
        badge, fg_key, bg_key, rule_key = self._THEMES.get(level, self._THEMES["warning"])
        label_text = index.data(Qt.ItemDataRole.UserRole + 2) or format_issue_field(issue.get("field", ""))
        message = str(issue.get("message", ""))
        field = str(issue.get("field", ""))
        if field.split(".")[0] in ("export", "project", "source"):
            cta = ""
        elif level == "error":
            cta = "Click to fix →"
        elif level == "warning":
            cta = "Review →"
        else:
            cta = "Open →"
        return badge, COLORS[fg_key], COLORS[bg_key], COLORS[rule_key], label_text, message, cta

    def sizeHint(self, option, index):
        _, _, _, _, label_text, message, _ = self._parts(index)
        width = max(240, option.rect.width() - 28) if option.rect.width() > 60 else 480
        title_font = QFont(option.font)
        title_font.setBold(True)
        body_font = QFont(option.font)
        title_h = QFontMetrics(title_font).height()
        body_rect = QFontMetrics(body_font).boundingRect(
            QRect(0, 0, width, 1000),
            Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap,
            message,
        )
        return QSize(width + 28, max(60, title_h + body_rect.height() + 32))

    def paint(self, painter, option, index):
        badge, fg_hex, bg_hex, rule_hex, label_text, message, cta = self._parts(index)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        card_rect = option.rect.adjusted(2, 3, -2, -3)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        bg = QColor(COLORS["paper"] if selected else (COLORS["hover"] if hovered else bg_hex))
        border = QColor(COLORS["outline"] if selected else rule_hex)
        pen_width = 1.5 if selected else 1.0
        inset = pen_width / 2.0
        card_f = QRectF(card_rect).adjusted(inset, inset, -inset, -inset)
        painter.setPen(QPen(border, pen_width))
        painter.setBrush(bg)
        painter.drawRoundedRect(card_f, 4.0, 4.0)

        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillRect(
            QRect(
                card_rect.left() + 4,
                card_rect.top() + 5,
                3,
                max(8, card_rect.height() - 10),
            ),
            QColor(fg_hex),
        )
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        inner = card_rect.adjusted(14, 7, -10, -7)
        title_font = QFont(option.font)
        title_font.setBold(True)
        title_metrics = QFontMetrics(title_font)
        title_h = title_metrics.height()

        badge_font = QFont(option.font)
        base_px = option.font.pixelSize()
        badge_font.setPixelSize(max(11, base_px - 1) if base_px > 0 else 11)
        badge_font.setBold(True)
        badge_metrics = QFontMetrics(badge_font)
        badge_w = badge_metrics.horizontalAdvance(badge) + 14
        badge_h = max(title_h + 2, badge_metrics.height() + 4)
        badge_rect = QRect(inner.left(), inner.top(), badge_w, badge_h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(fg_hex))
        painter.drawRoundedRect(QRectF(badge_rect), 3.0, 3.0)
        painter.setFont(badge_font)
        painter.setPen(QColor(COLORS["primary_text"]))
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge)

        cta_w = 0
        if cta:
            cta_font = QFont(option.font)
            cta_font.setWeight(QFont.Weight.DemiBold)
            cta_metrics = QFontMetrics(cta_font)
            cta_w = cta_metrics.horizontalAdvance(cta) + 8
            cta_rect = QRect(inner.right() - cta_w + 1, inner.top(), cta_w, badge_h)
            painter.setFont(cta_font)
            painter.setPen(QColor(fg_hex))
            painter.drawText(cta_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, cta)

        heading_left = badge_rect.right() + 8
        heading_w = max(20, inner.right() - heading_left - cta_w - 4)
        heading_rect = QRect(heading_left, inner.top(), heading_w, badge_h)
        painter.setFont(title_font)
        painter.setPen(QColor(COLORS["text"]))
        elided_heading = title_metrics.elidedText(label_text, Qt.TextElideMode.ElideRight, heading_w)
        painter.drawText(heading_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_heading)

        body_top = badge_rect.bottom() + 5
        body_rect = QRect(inner.left(), body_top, inner.width(), max(12, inner.bottom() - body_top + 1))
        painter.setFont(option.font)
        painter.setPen(QColor(COLORS["text"]))
        painter.drawText(body_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, message)
        painter.restore()


class ExportPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.issues = []
        self._last_errors = 1
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        outer.addWidget(self.tabs)
        checks = QWidget()
        root = QVBoxLayout(checks)
        root.setContentsMargins(0, 14, 10, 10)
        root.setSpacing(20)
        summary, content = card("Before they move to the valley")
        self.summary = label("Check your character before exporting.", "statusHeading", True)
        content.addWidget(self.summary)
        content.addWidget(label("These checks cover your project and artwork sizes. Walking routes and how scenes feel still need a look in the game.", "muted", True))
        actions = QHBoxLayout()
        actions.setSpacing(10)
        actions.addWidget(button("Check again", self.refresh))
        actions.addStretch()
        self.export_button = button("Export for Stardew…", window.export_project, "primary")
        actions.addWidget(self.export_button)
        self.export_install_button = button(
            "Export && install to Stardew",
            lambda: window.export_and_install_project(stay_on_current_tab=False),
            "primary",
        )
        self.export_install_button.setToolTip("Export this character pack and install it straight into your Stardew Valley Mods folder.")
        actions.addWidget(self.export_install_button)
        content.addLayout(actions)
        root.addWidget(summary)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setMinimumHeight(88)
        self.list.setSpacing(2)
        self.list.setItemDelegate(ValidationIssueDelegate(self.list))
        self.list.setCursor(Qt.CursorShape.PointingHandCursor)
        self.list.setAccessibleName("Validation results; click or activate a result to open its editor")
        self.list.itemClicked.connect(self.open_issue)
        self.list.itemActivated.connect(self.open_issue)
        root.addWidget(self.list)
        root.addWidget(label("WHAT GOES INTO YOUR GAME", "eyebrow"))
        root.addWidget(label("Everything you wrote that's marked ready: who they are, what they say, their gifts, routines, portraits and sprites, heart events, and home. Unfinished drafts stay safely in your project.", "muted", True))
        root.addWidget(label("You'll need SMAPI 4+ and Content Patcher 2.9+ for Stardew Valley 1.6. Try your character in a test save before sharing.", "notice", True))
        root.addStretch()
        self.tabs.addTab(scroll_page(checks), "Check && export")
        self.playtest = PlaytestPage(window)
        self.tabs.addTab(scroll_page(self.playtest), "Put in game && playtest")
        self.tabs.currentChanged.connect(self.refresh_tab)
        self._sync_install_button()

    def _sync_install_button(self):
        install = game_connection().install()
        has_mods = install is not None and bool(getattr(install, "mods", None))
        self.export_install_button.setVisible(has_mods)
        self.export_install_button.setEnabled(has_mods and self._last_errors == 0)
        self.export_button.setObjectName("" if has_mods else "primary")
        self.export_button.style().unpolish(self.export_button)
        self.export_button.style().polish(self.export_button)

    def refresh_tab(self, index):
        if not self.window.loading:
            if index == 0:
                self.refresh()
            else:
                self.window.collect()
                self.playtest.refresh()

    def refresh(self):
        self.issues = self.window.validate_project()
        self.list.clear()
        counts = {level: sum(issue["level"] == level for issue in self.issues) for level in ("error", "warning", "success")}
        errors, warnings = counts["error"], counts["warning"]
        self._last_errors = errors
        self.summary.setText(f"{errors} {'thing' if errors == 1 else 'things'} to fix before they can move in." if errors else "Ready to meet you in Stardew Valley.")
        for issue in sorted(self.issues, key=lambda item: {"error": 0, "warning": 1, "success": 2}[item["level"]]):
            prefix = {"error": "Fix", "warning": "Check", "success": "Ready"}[issue["level"]]
            readable = format_issue_field(issue.get("field", ""), self.window.document)
            item = QListWidgetItem(f"{prefix}  ·  {readable}\n{issue['message']}")
            item.setData(Qt.ItemDataRole.UserRole, issue)
            item.setData(Qt.ItemDataRole.UserRole + 2, readable)
            item.setToolTip("Click to open the related editor")
            self.list.addItem(item)
        self.export_button.setEnabled(errors == 0)
        self._sync_install_button()
        self._sync_list_height()
        self.window.statusBar().showMessage(f"Checked · {errors} to fix · {warnings} to look at", 8000)
        return self.issues

    def _sync_list_height(self):
        count = self.list.count()
        if count == 0:
            self.list.setFixedHeight(88)
            return
        total = self.list.frameWidth() * 2 + 8
        for row in range(count):
            hint = self.list.sizeHintForRow(row)
            total += max(60, hint) + self.list.spacing() * 2
        self.list.setFixedHeight(max(88, total))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.list.count():
            self._sync_list_height()

    def showEvent(self, event):
        super().showEvent(event)
        if self.list.count():
            self._sync_list_height()

    def open_issue(self, item):
        issue = item.data(Qt.ItemDataRole.UserRole) or {}
        field = str(issue.get("field", ""))
        parts = field.split(".")
        group = parts[0]
        if group in ("export", "project", "source"):
            self.window.open_section("export")
            self.tabs.setCurrentIndex(0)
            return
        if group == "life":
            kind = parts[1] if len(parts) > 1 and parts[1] in self.window.life.editors else "dialogues"
            if kind == "routines":
                self.window.open_section("schedule")
                self.window.routine.set_mode("daily")
                self.window.routine.focus_issue(field)
                return
            self.window.open_life_editor(kind)
            self.window.life.open_issue(field)
            return
        if parts[:2] == ["gifts", "reactions"]:
            self.window.open_gift_reactions(taste=parts[2] if len(parts) > 2 else None, reply=issue.get("reply", 0))
            return
        if group == "movies":
            if parts[1:2] == ["concessions"]:
                self.window.open_studio_anchor("movie:concessions")
            elif len(parts) > 1 and parts[1] in ("invite_dialogue", "spouse_invite_dialogue", "reject_movie_dialogue"):
                self.window.open_studio_anchor("movie:invites")
            else:
                self.window.open_studio_anchor("movie:")
            return
        if group == "mail":
            rows = self.window.document.get("character", {}).get("mail", [])
            slug = ""
            if len(parts) > 1 and parts[1].isdigit():
                idx = int(parts[1])
                if 0 <= idx < len(rows) and isinstance(rows[idx], dict):
                    slug = str(rows[idx].get("id") or rows[idx].get("slug") or "").strip()
            self.window.open_studio_anchor(f"mail:{slug}" if slug else "mail:")
            return
        if group == "quests":
            rows = self.window.document.get("character", {}).get("quests", [])
            slug = ""
            if len(parts) > 1 and parts[1].isdigit():
                idx = int(parts[1])
                if 0 <= idx < len(rows) and isinstance(rows[idx], dict):
                    slug = str(rows[idx].get("id") or rows[idx].get("slug") or "").strip()
            self.window.open_studio_anchor(f"quest:{slug}" if slug else "quest:")
            return
        if group in ("custom_items", "custom_recipes"):
            char = self.window.document.get("character", {})
            target = ""
            if group == "custom_items" and len(parts) > 1 and parts[1].isdigit():
                rows = char.get("custom_items", [])
                idx = int(parts[1])
                if 0 <= idx < len(rows) and isinstance(rows[idx], dict):
                    target = str(rows[idx].get("slug") or rows[idx].get("id") or "").strip()
            elif group == "custom_recipes" and len(parts) > 1 and parts[1].isdigit():
                rows = char.get("custom_recipes", [])
                idx = int(parts[1])
                if 0 <= idx < len(rows) and isinstance(rows[idx], dict):
                    item_ref = str(rows[idx].get("item_id") or "").strip()
                    if item_ref:
                        target = f"{item_ref}:recipe"
            self.window.open_studio_anchor(f"item:{target}" if target else "item:")
            return
        _social_circle_fields = ("social_circle", "game_relation", "export_to_game", "npc_id")
        if group == "social_circle" or (
            group == "relationships"
            and "story" not in parts
            and any(token in parts for token in _social_circle_fields)
        ):
            rows = self.window.document.get("character", {}).get("relationships", [])
            target = ""
            if len(parts) > 1 and parts[1].isdigit():
                idx = int(parts[1])
                if 0 <= idx < len(rows) and isinstance(rows[idx], dict):
                    for candidate in (rows[idx].get("name"), rows[idx].get("id")):
                        clean = str(candidate or "").strip()
                        if clean and not any(ch in clean for ch in (" ", "\t", "\r", "\n", ":")):
                            target = clean
                            break
            self.window.open_studio_anchor(f"social:{target}" if target else "social")
            return
        destination = {
            "dialogues": "dialogue",
            "schedule": "schedule",
            "routine": "schedule",
            "gifts": "gifts",
            "events": "story",
            "relationships": "story",
            "storyline": "story",
            "portrait": "artwork",
            "sprite": "artwork",
            "appearances": "artwork",
            "artwork": "artwork",
            "world": "home",
            "interior": "home",
        }.get(group, "identity")
        self.window.open_section(destination)
        if destination == "story":
            self.window.story.open_issue(field)
        elif group == "dialogues":
            self.window.dialogue_tabs.setCurrentIndex(0)
            if len(parts) > 1 and parts[1].isdigit():
                row = int(parts[1])
                rows = self.window.document["character"]["dialogues"]
                if 0 <= row < len(rows):
                    if is_gift_dialogue(rows[row]):
                        self.window.open_gift_reactions(record_id=rows[row]["id"], reply=issue.get("reply", 0))
                    else:
                        self.window.dialogue.search.clear()
                        visible_row = sum(not is_gift_dialogue(record) for record in rows[:row])
                        self.window.dialogue.list.setCurrentRow(visible_row)
        elif group in ("schedule", "routine"):
            self.window.routine.focus_issue(field)
            if group == "schedule" and len(parts) > 1 and parts[1].isdigit():
                row = int(parts[1])
                if 0 <= row < self.window.schedule.table.rowCount():
                    col = _SCHEDULE_COLUMNS.get(parts[2], 0) if len(parts) > 2 else 0
                    self.window.schedule.table.setCurrentCell(row, col)
        elif group == "gifts":
            self.window.gifts.reset_view()
            if len(parts) > 1 and parts[1] in self.window.gifts.lists:
                self.window.gifts.lists[parts[1]].setFocus()
            elif parts[1:2] == ["neutral"]:
                self.window.gifts.library.setFocus()
        elif destination == "home":
            self.window.world.open_issue(field)
        elif destination == "artwork":
            self.window.artwork.open_issue(issue)
        else:
            if group in self.window.identity.fields:
                self.window.identity.fields[group].setFocus()
            if group in ("season", "day"):
                self.window.identity.birthday.focus_selected()


class NavigationDelegate(QStyledItemDelegate):
    """Paint a warm accent bar on the active row and a completion seal on progress rows."""

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        if bool(option.state & QStyle.StateFlag.State_Selected):
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.fillRect(
                QRect(
                    option.rect.left() + 5,
                    option.rect.top() + 6,
                    3,
                    max(8, option.rect.height() - 12),
                ),
                QColor(COLORS["accent"]),
            )
            painter.restore()
        done = index.data(PROGRESS_ROLE)
        if done is None:
            return
        if done is True:
            seal_state = "done"
        elif index.data(NEXT_ROLE) is True:
            seal_state = "next"
        else:
            seal_state = "todo"
        device = painter.device()
        dpr = (
            max(1.0, float(device.devicePixelRatioF()))
            if device is not None and hasattr(device, "devicePixelRatioF")
            else 1.0
        )
        pixmap = craft_icons.completion_seal_pixmap(seal_state, size=16, dpr=dpr)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.drawPixmap(option.rect.right() - 23, option.rect.center().y() - 8, pixmap)
        painter.restore()


class MainWindow(QMainWindow):
    def __init__(self, path=None, *, auto_download_icons=False, preload_story=True, show_welcome=False):
        app = QApplication.instance()
        if app is not None and app.font().family() == "Sans Serif":
            ensure_readable_font(app)
        super().__init__()
        self.auto_download_icons = auto_download_icons
        self.preload_story = preload_story
        self._closing_after_download = False
        self._closing_after_designer = False
        self._global_connections = []
        self.document = new_project()
        if preload_story and not path:
            self.document["character"]["events"] = new_romance_events(self.document["character"])
        self.project_file = None
        self.dirty = False
        self._external_dirty = False
        self.loading = True
        self.autosave_error = None
        self.room_save_issue = None
        self._last_saved_at = None
        self._theme_notices = set()
        self._cached_catalog_source = None
        self._cached_catalog_copy = None
        self._cached_catalog_shared = None
        self._last_validation_issues = None
        self._cached_artwork_valid = None
        self._section_shortcuts = []
        self._sidebar_visible = _saved_sidebar_visible()
        self.autosave = AutosaveController(self)
        self.project_history = ProjectHistoryController(self, defer_hooks=True)
        self.setWindowIcon(heart_icon())
        self.setMinimumSize(1020, 700)
        self.resize(1360, 900)
        self._restore_window_geometry()
        self.build_workspace()
        self.designer = DesignerPanel(self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.designer)
        self.designer.setVisible(self.designer.remembered_visible())
        self.designer.visibilityChanged.connect(self._sync_designer_toggle)
        self._sync_designer_toggle(not self.designer.isHidden())
        self._connect_designer_workspace_signals()
        self.build_menus()
        self._install_section_shortcuts()
        self._workspace = self.takeCentralWidget()
        self.welcome = WelcomePage(self, defer_refresh=not show_welcome)
        self.root_stack = QStackedWidget()
        self.root_stack.addWidget(self.welcome)
        self.root_stack.addWidget(self._workspace)
        self.setCentralWidget(self.root_stack)
        self.root_stack.setCurrentWidget(self._workspace)
        self._global_connections.append(game_connection().changed.connect(self._game_changed))
        if app is not None:
            self._global_connections.append(app.applicationStateChanged.connect(self._application_state_changed))
        self._refresh_game_indicator()
        if path:
            if not self.open_path(path):
                self.load_document(self.document)
        else:
            self.load_document(self.document)
            if show_welcome:
                self.root_stack.setCurrentWidget(self.welcome)
                self.designer.set_workspace_visible(False)
            elif self._sidebar_visible:
                self.navigation.setFocus(Qt.FocusReason.OtherFocusReason)
        self._sync_workspace_actions()
        self.update_title()
        self.project_history.attach()
        self.show_theme_notice()

    def _restore_window_geometry(self):
        settings = game_import.game_import_settings()
        if not hasattr(settings, "value"):
            return
        value = settings.value(WINDOW_GEOMETRY_KEY)
        if isinstance(value, (QByteArray, bytes, bytearray)) and len(value) > 0:
            self.restoreGeometry(QByteArray(value))

    def _save_window_geometry(self):
        if self.isMinimized():
            return
        settings = game_import.game_import_settings()
        if not hasattr(settings, "setValue"):
            return
        settings.setValue(WINDOW_GEOMETRY_KEY, self.saveGeometry())
        if hasattr(settings, "sync"):
            settings.sync()

    def workspace_active(self):
        return not hasattr(self, "root_stack") or self.root_stack.currentWidget() is not self.welcome

    def _sync_workspace_actions(self):
        in_workspace = self.workspace_active()
        for action in (
            getattr(self, "save_action", None),
            getattr(self, "save_copy_action", None),
            getattr(self, "play_action", None),
            getattr(self, "designer_action", None),
            getattr(self, "sidebar_action", None),
        ):
            if action is not None:
                action.setEnabled(in_workspace)
        for shortcut in self._section_shortcuts:
            shortcut.setEnabled(in_workspace)
        focus_sc = getattr(self, "_focus_stage_shortcut", None)
        if focus_sc is not None:
            focus_sc.setEnabled(in_workspace)
        self.project_history.sync()

    def _install_section_shortcuts(self):
        self._section_shortcuts = []
        for idx, (key, *_) in enumerate(SECTIONS, start=1):
            if idx > 10:
                break
            chord = "Ctrl+0" if idx == 10 else f"Ctrl+{idx}"
            shortcut = QShortcut(QKeySequence(chord), self)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.activated.connect(lambda k=key: self.open_section(k) if self.workspace_active() else None)
            self._section_shortcuts.append(shortcut)
        self._focus_stage_shortcut = QShortcut(QKeySequence("Ctrl+\\"), self)
        self._focus_stage_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._focus_stage_shortcut.activated.connect(self._toggle_focus_stage_shortcut)

    def _toggle_focus_stage_shortcut(self):
        if not self.workspace_active():
            return
        current = self.stack.currentWidget()
        if hasattr(self, "story") and current is self.section_pages.get("story"):
            self.story.toggle_focus_stage()
        else:
            self.toggle_sidebar()

    def _sync_designer_toggle(self, visible):
        toggle = getattr(self, "designer_toggle_button", None)
        if toggle is not None and isValid(toggle):
            toggle.blockSignals(True)
            toggle.setChecked(bool(visible))
            toggle.blockSignals(False)

    def toggle_designer(self):
        if not self.workspace_active():
            return
        visible = self.designer.isHidden()
        self.designer.setVisible(visible)
        if visible:
            self.designer.raise_()
        self.designer.remember_visible(visible)
        self._sync_designer_toggle(visible)

    def sidebar_visible(self) -> bool:
        return self._sidebar_visible

    def set_sidebar_visible(self, visible: bool, *, remember: bool = True):
        visible = bool(visible)
        self._sidebar_visible = visible
        self.sidebar.setVisible(visible)
        self._sync_sidebar_chrome()
        if hasattr(self, "story") and hasattr(self.story, "sync_focus_stage_state"):
            self.story.sync_focus_stage_state(not visible)
        if hasattr(self, "routine") and hasattr(self.routine, "sync_focus_stage_state"):
            self.routine.sync_focus_stage_state(not visible)
        if remember:
            settings = game_import.game_import_settings()
            if hasattr(settings, "setValue"):
                settings.setValue(SIDEBAR_VISIBLE_KEY, visible)
                if hasattr(settings, "sync"):
                    settings.sync()

    def _on_focus_stage_toggled(self, focused: bool):
        self.set_sidebar_visible(not focused)

    def toggle_sidebar(self):
        if not self.workspace_active():
            return
        self.set_sidebar_visible(not self._sidebar_visible)

    def _current_section(self, index=None):
        row = self.navigation.currentRow() if index is None else index
        if not 0 <= row < len(SECTIONS):
            row = 0
        return SECTIONS[row]

    def _update_breadcrumb(self, index=None, *, name=None):
        key, section_title, _, _ = self._current_section(index)
        character_name = name if name is not None else (self.document["character"].get("name") or "Your character")
        full_crumb = f"{character_name.upper()}  /  {section_title.upper()}"
        crumb_text = full_crumb if self._sidebar_visible else f"{character_name.upper()}  /"
        self.breadcrumb.setText(crumb_text)
        self.breadcrumb.setToolTip(full_crumb)
        self.section_jump_button.setIcon(navigation_icon(key))
        self.section_jump_button.setText(section_title.replace("&", "&&"))
        self.section_jump_button.setVisible(not self._sidebar_visible)

    def _sync_sidebar_chrome(self):
        self.sidebar_toggle_button.setIcon(
            craft_icons.sidebar_toggle_icon(collapsed=not self._sidebar_visible, size=18)
        )
        shortcut = _shortcut_text("Ctrl+B")
        self.sidebar_toggle_button.setToolTip(
            f"Hide sidebar ({shortcut})" if self._sidebar_visible else f"Show sidebar ({shortcut})"
        )
        self.breadcrumb.setSizePolicy(
            QSizePolicy.Policy.Expanding if self._sidebar_visible else QSizePolicy.Policy.Maximum,
            QSizePolicy.Policy.Preferred,
        )
        if hasattr(self, "_topbar_spacer"):
            self._topbar_spacer.changeSize(
                0,
                0,
                QSizePolicy.Policy.Fixed if self._sidebar_visible else QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Minimum,
            )
            self._topbar_layout.invalidate()
        action = getattr(self, "sidebar_action", None)
        if action is not None and isValid(action):
            action.blockSignals(True)
            action.setChecked(self._sidebar_visible)
            action.blockSignals(False)
        self._update_breadcrumb()

    def _populate_section_jump_menu(self):
        menu = self.section_jump_menu
        menu.clear()
        current_key = self._current_section()[0]
        for key, title, _, _ in SECTIONS:
            label_text = title.replace("&", "&&")
            if key == current_key:
                label_text = f"{label_text} ✓"
            action = menu.addAction(navigation_icon(key), label_text)
            action.setData(key)
            action.triggered.connect(lambda _checked=False, target=key: self.open_section(target))
        menu.addSeparator()
        menu.addAction("← All characters", self.show_home)

    def _refresh_game_indicator(self):
        indicator = getattr(self, "game_status_button", None)
        if indicator is None or not isValid(indicator):
            return
        connection = game_connection()
        short_fn = getattr(connection, "short_status", None)
        text = short_fn() if callable(short_fn) else connection.message()
        if not text:
            text = "Stardew Valley not connected"
        indicator.setText(text)
        indicator.setToolTip(f"{connection.message()}\n{connection.tools_message()}\nClick to change Stardew Valley folder.")

    def build_workspace(self):
        central = QWidget()
        central.setObjectName("workspace")
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(244)
        self.sidebar = sidebar
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(12, 12, 12, 10)
        side.setSpacing(4)
        self.brand_header = _ClickableFrame()
        self.brand_header.setObjectName("brandPlaque")
        self.brand_header.setToolTip(f"Return to all characters ({_shortcut_text('Ctrl+Shift+H')})")
        self.brand_header.setAccessibleName("Return to all characters")
        self.brand_header.clicked.connect(self.show_home)
        brand = QHBoxLayout(self.brand_header)
        brand.setContentsMargins(6, 3, 6, 3)
        brand.setSpacing(7)
        icon = label("")
        icon.setPixmap(heart_icon(24).pixmap(24, 24))
        icon.setFixedSize(24, 24)
        brand.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        brand.addWidget(label("MEETC#TE", "brand"), 0, Qt.AlignmentFlag.AlignVCenter)
        brand.addStretch()
        side.addWidget(self.brand_header)
        self.home_button = button("← All characters", self.show_home, "sidebarOpen")
        self.home_button.setToolTip(f"Back to your character library ({_shortcut_text('Ctrl+Shift+H')})")
        self.home_button.setMinimumHeight(26)
        side.addWidget(self.home_button)
        sidebar_actions = QHBoxLayout()
        sidebar_actions.setContentsMargins(0, 0, 0, 0)
        sidebar_actions.setSpacing(6)
        self.new_button = button("+ New", self.start_new_character, "sidebarCompact")
        self.new_button.setToolTip(f"Create a new character ({_shortcut_text(QKeySequence.StandardKey.New)})")
        self.new_button.setAccessibleName("New character")
        self.new_button.setMinimumHeight(28)
        self.open_button = button("Open…", self.open_dialog, "sidebarCompact")
        self.open_button.setToolTip(f"Open an existing project ({_shortcut_text(QKeySequence.StandardKey.Open)})")
        self.open_button.setAccessibleName("Open a project")
        self.open_button.setMinimumHeight(28)
        sidebar_actions.addWidget(self.new_button, 1)
        sidebar_actions.addWidget(self.open_button, 1)
        side.addLayout(sidebar_actions)
        side.addSpacing(2)
        sidebar_separator = QFrame()
        sidebar_separator.setObjectName("sidebarSeparator")
        sidebar_separator.setFixedHeight(1)
        side.addWidget(sidebar_separator)
        side.addSpacing(2)

        self.character_badge = _ClickableFrame()
        self.character_badge.setObjectName("panel")
        self.character_badge.setProperty("clickable", True)
        self.character_badge.setToolTip("View character overview")
        self.character_badge.clicked.connect(lambda: self.open_section("overview"))
        badge_layout = QHBoxLayout(self.character_badge)
        badge_layout.setContentsMargins(9, 5, 9, 5)
        badge_layout.setSpacing(9)
        self.sidebar_portrait = PortraitFrame(32)
        badge_layout.addWidget(self.sidebar_portrait, 0, Qt.AlignmentFlag.AlignVCenter)
        badge_text = QVBoxLayout()
        badge_text.setSpacing(1)
        self.sidebar_character_name = _ElidingLabel("New character")
        self.sidebar_character_name.setTextFormat(Qt.TextFormat.PlainText)
        self.sidebar_character_name.setObjectName("sidebarName")
        self.sidebar_character_name.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.sidebar_character_name.setToolTip("New character")
        badge_text.addWidget(self.sidebar_character_name)
        self.sidebar_progress = label("", "hint")
        badge_text.addWidget(self.sidebar_progress)
        badge_layout.addLayout(badge_text, 1)
        side.addWidget(self.character_badge)

        workspace_eyebrow = label("YOUR WORKSPACE", "eyebrow")
        workspace_eyebrow.setContentsMargins(8, 2, 0, 0)
        side.addWidget(workspace_eyebrow)
        self.navigation = QListWidget()
        self.navigation.setObjectName("navigation")
        self.navigation.setAccessibleName("Editor sections")
        self.navigation.setSpacing(0)
        self.navigation.setIconSize(QSize(20, 20))
        self.navigation.setItemDelegate(NavigationDelegate(self.navigation))
        for key, title, _, _ in SECTIONS:
            item = QListWidgetItem(navigation_icon(key), title)
            item.setToolTip(title)
            self.navigation.addItem(item)
        self._sync_navigation_row_heights()
        self.navigation.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.navigation.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.navigation.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        side.addWidget(self.navigation, 1)
        side.addWidget(label("Your characters stay on your computer. An unofficial fan tool for Stardew Valley.", "hint", True))
        root.addWidget(sidebar)
        self.sidebar.setVisible(self._sidebar_visible)
        main = QVBoxLayout()
        main.setContentsMargins(26, 18, 26, 0)
        main.setSpacing(14)
        root.addLayout(main, 1)
        top = QHBoxLayout()
        top.setSpacing(8)
        self._topbar_layout = top
        self.sidebar_toggle_button = button("", self.toggle_sidebar, "sidebarToggle")
        self.sidebar_toggle_button.setFixedSize(32, 32)
        self.sidebar_toggle_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.sidebar_toggle_button.setIconSize(QSize(18, 18))
        self.sidebar_toggle_button.setAccessibleName("Toggle sidebar")
        top.addWidget(self.sidebar_toggle_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.breadcrumb = _BreadcrumbLabel("YOUR CHARACTER  /  OVERVIEW")
        self.breadcrumb.setTextFormat(Qt.TextFormat.PlainText)
        self.breadcrumb.setObjectName("breadcrumb")
        self.breadcrumb.setMinimumWidth(0)
        self.breadcrumb.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        top.addWidget(self.breadcrumb, 1, Qt.AlignmentFlag.AlignVCenter)
        self.section_jump_button = button("", lambda: None, "crumbJump")
        self.section_jump_button.setFixedHeight(32)
        self.section_jump_button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.section_jump_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.section_jump_button.setIconSize(QSize(16, 16))
        self.section_jump_button.setToolTip("Jump to another section")
        self.section_jump_button.setAccessibleName("Jump to section")
        self.section_jump_menu = QMenu(self.section_jump_button)
        self.section_jump_menu.aboutToShow.connect(self._populate_section_jump_menu)
        self.section_jump_button.setMenu(self.section_jump_menu)
        top.addWidget(self.section_jump_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self._topbar_spacer = QSpacerItem(0, 0, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)
        top.addItem(self._topbar_spacer)
        self.designer_toggle_button = button("AI designer", self.toggle_designer, "designerToggle")
        self.designer_toggle_button.setIcon(craft_icons.sparkle_icon(16))
        self.designer_toggle_button.setIconSize(QSize(16, 16))
        self.designer_toggle_button.setCheckable(True)
        self.designer_toggle_button.setFixedHeight(32)
        self.designer_toggle_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.designer_toggle_button.setToolTip(f"Show or hide the AI designer ({_shortcut_text('Ctrl+Shift+A')})")
        top.addWidget(self.designer_toggle_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.save_state = label("Unsaved project", "saveState")
        self.save_state.setAccessibleName("Project save status")
        self.save_state.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        top.addWidget(self.save_state, 0, Qt.AlignmentFlag.AlignVCenter)
        self.save_button = button("Save", self.save, "primary")
        self.save_button.setProperty("topbar", True)
        self.save_button.setFixedHeight(32)
        self.save_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        top.addWidget(self.save_button, 0, Qt.AlignmentFlag.AlignVCenter)
        main.addLayout(top)
        self._sync_sidebar_chrome()
        separator = QFrame()
        separator.setObjectName("workspaceSeparator")
        separator.setFixedHeight(1)
        main.addWidget(separator)
        self.page_header = QWidget()
        heading = QVBoxLayout(self.page_header)
        heading.setContentsMargins(0, 0, 0, 0)
        heading.setSpacing(4)
        self.title_label = label(SECTIONS[0][2], "title", True)
        self.subtitle = label(SECTIONS[0][3], "muted", True)
        heading.addWidget(self.title_label)
        heading.addWidget(self.subtitle)
        main.addWidget(self.page_header)
        self.stack = QStackedWidget()
        self.overview = OverviewPage(self)
        self.identity = IdentityPage()
        self.schedule = SchedulePage()
        self.schedule.defer_map_until_visible = True
        self.schedule.setParent(self)
        self.schedule.hide()
        self.routine = RoutineStudioPage(self)
        self.routine.focusStageToggled.connect(self._on_focus_stage_toggled)
        self.routine.sync_focus_stage_state(not self._sidebar_visible)
        self.routine.openSpritesRequested.connect(self._open_artwork_from_routine)
        self.routine.openPatioRequested.connect(lambda: self.open_section("home"))
        self.gifts = GiftsPage(auto_download=self.auto_download_icons)
        self.gifts.download_stopped.connect(self._finish_icon_close)
        self.gift_reactions = GiftReactionsPage(self)
        self.dialogue = DialoguePage(self, gift_reactions=self.gift_reactions)
        self.gifts.catalog_changed.connect(self.gift_reactions.refresh_catalog)
        self.story = RomancePage(self)
        self.story.openDesignerRequested.connect(self.open_designer_with_prompt)
        self.story.openLifeSectionRequested.connect(lambda: self.open_life_editor("dialogues"))
        self.story.openLifeRuleRequested.connect(self.open_life_rule)
        self.story.addLifeRuleRequested.connect(self.add_life_rule)
        self.story.focusStageToggled.connect(self._on_focus_stage_toggled)
        self.story.sync_focus_stage_state(not self._sidebar_visible)
        self.artwork = ArtworkPage(self)
        self.life = LifePage(self)
        self.life.editors["routines"].schedule.defer_map_until_visible = True
        self.movies = MoviesPage(self)
        self.movies.openDesignerRequested.connect(self.open_designer_with_prompt)
        self.letters = LettersQuestsPage(self)
        self.letters.openDesignerRequested.connect(self.open_designer_with_prompt)
        self.world = WorldPage(self)
        self.world.settings_dialog.setProperty("projectHistoryLive", True)
        self.world.draft_changed.connect(self.interior_draft_changed)
        self.export_page = ExportPage(self)
        self.playtest = self.export_page.playtest
        self.playtest.jumpToAnchorRequested.connect(self.open_studio_anchor)
        if hasattr(self.identity, "openDesignerRequested"):
            self.identity.openDesignerRequested.connect(self.open_designer_with_prompt)
        if hasattr(self.gifts, "openDesignerRequested"):
            self.gifts.openDesignerRequested.connect(self.open_designer_with_prompt)
        if hasattr(self.gifts, "generateItemArtworkRequested"):
            self.gifts.generateItemArtworkRequested.connect(self.request_custom_item_artwork_generation)
        if hasattr(self.gifts, "createUnlockLetterRequested"):
            self.gifts.createUnlockLetterRequested.connect(self._create_unlock_letter_for_recipe)
        self.dialogue_tabs = _ConversationTabs()
        self.dialogue_tabs.add_page(scroll_page(self.dialogue), "Everyday dialogue", "Daily")
        self.dialogue_tabs.add_page(self.life.editors["dialogues"], "Story reactions", "Story")
        self.dialogue_tabs.add_page(self.life.editors["spouse_dialogue"], "Marriage dialogue", "Spouse")
        self.gift_reactions_tab = self.dialogue_tabs.add_page(scroll_page(self.gift_reactions), "Gift reactions", "Gifts")
        self.movies_tab = self.dialogue_tabs.add_page(self.movies, "Movies", "Movies")
        self.dialogue_tabs.currentChanged.connect(self._refresh_gift_preview)
        self.dialogue_tabs.currentChanged.connect(lambda *_: self.life.refresh_context() if not self.loading else None)
        self.section_pages = {
            "overview": scroll_page(self.overview), "identity": scroll_page(self.identity), "dialogue": self.dialogue_tabs,
            "schedule": self.routine, "gifts": scroll_page(self.gifts),
            "story": self.story, "letters": self.letters, "artwork": self.artwork,
            "home": self.world, "export": self.export_page,
        }
        for key, *_ in SECTIONS:
            self.stack.addWidget(self.section_pages[key])
        for page in (self.identity, self.dialogue, self.gift_reactions, self.movies, self.story, self.letters, self.life, self.world):
            page.changed.connect(self.content_changed)
        self.gifts.changed.connect(self._on_gifts_changed)
        self.schedule.changed.connect(self._on_legacy_schedule_changed)
        self.routine.changed.connect(self._on_routine_changed)
        self.life.changed.connect(self.story.refresh_context)
        self.artwork.changed.connect(self.artwork_changed)
        main.addWidget(self.stack, 1)
        self.navigation.currentRowChanged.connect(self.navigate)
        self.navigation.setCurrentRow(0)
        self.game_status_button = button("", self.find_game, "quiet")
        self.game_status_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.game_status_button.setAccessibleName("Stardew Valley connection status")
        self.statusBar().addPermanentWidget(self.game_status_button)
        self.statusBar().addPermanentWidget(label("MEETC#TE  " + __version__, "hint"))
        self._progress_timer = QTimer(self)
        self._progress_timer.setSingleShot(True)
        self._progress_timer.setInterval(250)
        self._progress_timer.timeout.connect(self.refresh_progress)
        for tabs in self.findChildren(QTabWidget):
            tabs.currentChanged.connect(self.project_history.close_group)
        for editor in self.history_record_editors():
            editor.list.currentRowChanged.connect(self.project_history.close_group)
        self.gift_reactions.subjects.currentRowChanged.connect(self.project_history.close_group)
        self.gift_reactions.replies.currentRowChanged.connect(self.project_history.close_group)
        self.letters.mail_list.currentRowChanged.connect(self.project_history.close_group)
        self.letters.quest_list.currentRowChanged.connect(self.project_history.close_group)
        self.playtest.tests.currentRowChanged.connect(self.project_history.close_group)
        for page in self.route_pages():
            page.set_map_source(self.route_map)
            page.map_panel.gestureStarted.connect(lambda page=page: self.project_history.begin_gesture(("route", id(page))))
            page.map_panel.gestureFinished.connect(self.project_history.end_gesture)
        self.schedule.table.currentCellChanged.connect(self.project_history.close_group)
        self.life.editors["routines"].schedule.table.currentCellChanged.connect(self.project_history.close_group)
        self.world.location_list.currentRowChanged.connect(self.project_history.close_group)
        self.world.dependency_list.currentRowChanged.connect(self.project_history.close_group)

    def build_menus(self):
        file_menu = self.menuBar().addMenu("&File")
        actions = [
            ("&Home", "Ctrl+Shift+H", self.show_home),
            ("&New character", QKeySequence.StandardKey.New, self.start_new_character),
            ("&Open…", QKeySequence.StandardKey.Open, self.open_dialog),
            ("&Save", QKeySequence.StandardKey.Save, self.save),
            ("Save a &copy…", "Ctrl+Shift+S", self.save_as),
            ("&Play in Stardew…", "Ctrl+Shift+E", self.open_play),
        ]
        for name, shortcut, callback in actions:
            action = QAction(name, self)
            action.setShortcut(shortcut)
            action.triggered.connect(callback)
            file_menu.addAction(action)
            if callback == self.save:
                self.save_action = action
                self.autosave_action = QAction("Save &automatically", self)
                self.autosave_action.setCheckable(True)
                self.autosave_action.setChecked(self.autosave.enabled)
                self.autosave_action.toggled.connect(self.toggle_autosave)
                file_menu.addAction(self.autosave_action)
            elif callback == self.save_as:
                self.save_copy_action = action
            elif callback == self.open_play:
                self.play_action = action
        file_menu.addSeparator()
        close = QAction("&Close", self)
        close.setShortcut(QKeySequence.StandardKey.Close)
        close.triggered.connect(self.close)
        file_menu.addAction(close)
        self.project_history.install_actions(self.menuBar().addMenu("&Edit"))
        self.gifts.set_undo_action(self.project_history.undo_action)
        view_menu = self.menuBar().addMenu("&View")
        find = QAction("&Find Stardew Valley…", self)
        find.triggered.connect(self.find_game)
        view_menu.addAction(find)
        self.designer_action = self.designer.toggleViewAction()
        self.designer_action.setText("&AI designer")
        self.designer_action.setShortcut("Ctrl+Shift+A")
        self.designer_action.triggered.connect(self.designer.remember_visible)
        view_menu.addAction(self.designer_action)
        self.sidebar_action = view_menu.addAction("&Show sidebar")
        self.sidebar_action.setCheckable(True)
        self.sidebar_action.setShortcut("Ctrl+B")
        self.sidebar_action.setChecked(self._sidebar_visible)
        self.sidebar_action.toggled.connect(lambda checked: self.set_sidebar_visible(checked))
        self.designer_setup_action = QAction("Set up AI designer…", self)
        self.designer_setup_action.triggered.connect(self.designer.open_setup)
        view_menu.addAction(self.designer_setup_action)
        view_menu.addSeparator()
        self.easy_read_action = QAction("&Easier-to-read text", self)
        self.easy_read_action.setCheckable(True)
        self.easy_read_action.setChecked(easy_read_enabled())
        self.easy_read_action.setShortcut("Ctrl+Shift+R")
        self.easy_read_action.toggled.connect(self.toggle_easy_read)
        view_menu.addAction(self.easy_read_action)
        help_menu = self.menuBar().addMenu("&Help")
        guide = QAction("&Getting started", self)
        guide.triggered.connect(self.getting_started)
        help_menu.addAction(guide)
        about = QAction("About MEETC#TE", self)
        about.triggered.connect(self.about)
        help_menu.addAction(about)

    def open_play(self):
        self.show_workspace()
        self.open_section("export")

    def open_section(self, key):
        self.navigation.setCurrentRow(SECTION_INDEX[key])
        if key == "schedule" and hasattr(self, "routine") and hasattr(self.routine, "ensure_map_loaded"):
            self.routine.ensure_map_loaded()
        elif key == "story" and hasattr(self, "story") and hasattr(self.story, "ensure_map_loaded"):
            self.story.ensure_map_loaded()

    def _connect_designer_workspace_signals(self):
        for page in (
            self.identity,
            self.dialogue,
            self.life,
            self.gift_reactions,
            self.movies,
            self.routine,
            self.gifts,
            self.story,
            self.letters,
            self.artwork,
            self.world,
            self.playtest,
        ):
            ctx_signal = getattr(page, "contextChanged", None)
            if ctx_signal is not None:
                ctx_signal.connect(self.designer.refresh_workspace_context)
        gen_art_signal = getattr(self.story, "generateEventArtworkRequested", None)
        if gen_art_signal is not None:
            gen_art_signal.connect(self.request_event_artwork_generation)
        for tabbed in (
            self.export_page.tabs,
            self.letters.tabs,
            getattr(self.identity, "subtabs", None),
            getattr(self.gifts, "subtabs", None),
            getattr(self.world, "home_stack", None),
            getattr(self.world, "room_switch", None),
        ):
            if tabbed is not None and hasattr(tabbed, "currentChanged"):
                tabbed.currentChanged.connect(self.designer.refresh_workspace_context)
        mode_group = getattr(self.routine, "mode_group", None)
        if mode_group is not None and hasattr(mode_group, "buttonClicked"):
            mode_group.buttonClicked.connect(self.designer.refresh_workspace_context)
        self.sync_artwork_enabled()
        self.designer.refresh_workspace_context()

    def sync_artwork_enabled(self):
        """Propagate designer image-generation capability to Heart Events and Signature Items."""
        enabled = bool(hasattr(self, "designer") and self.designer.is_artwork_enabled())
        if hasattr(self, "story") and hasattr(self.story, "set_artwork_enabled"):
            self.story.set_artwork_enabled(enabled)
        if hasattr(self, "gifts") and hasattr(self.gifts, "set_artwork_enabled"):
            self.gifts.set_artwork_enabled(enabled)

    def sync_story_artwork_enabled(self):
        """Backwards-compatible alias for ``sync_artwork_enabled``."""
        self.sync_artwork_enabled()

    @staticmethod
    def _collect_fragment(page, *args) -> dict:
        getter = getattr(page, "workspace_context_fragment", None)
        if not callable(getter):
            return {}
        try:
            data = getter(*args) if args else getter()
        except TypeError:
            data = getter()
        return data if isinstance(data, dict) else {}

    def workspace_context(self) -> WorkspaceContext:
        """Return a live WorkspaceContext snapshot across all 10 workspace sections."""
        page = self.stack.currentWidget()
        section = next(
            (key for key, widget in self.section_pages.items() if widget is page),
            "overview",
        )
        game_connected = bool(self._connected_game_root())

        if section == "story":
            getter = getattr(self.story, "workspace_context", None)
            if callable(getter):
                ctx = getter()
                if isinstance(ctx, WorkspaceContext):
                    if ctx.game_connected != game_connected:
                        return replace(ctx, game_connected=game_connected)
                    return ctx
            ev = self.story.current_event() if hasattr(self.story, "current_event") else None
            hearts = getattr(self.story, "selected_hearts", None)
            if ev is None:
                return WorkspaceContext(
                    section="story",
                    view_mode="gallery",
                    milestone_hearts=hearts if isinstance(hearts, int) else None,
                    game_connected=game_connected,
                )
            step_num = int(getattr(self.story, "_current_step", 0)) + 1
            step_num = max(1, min(5, step_num))
            return WorkspaceContext(
                section="story",
                view_mode="studio",
                milestone_hearts=ev.hearts if ev.hearts is not None else (hearts if isinstance(hearts, int) else None),
                event_id=ev.id,
                event_title=ev.name or "",
                event_status=str(ev.status or ""),
                current_step=step_num,
                current_step_label=STEP_LABELS.get(step_num, ""),
                game_connected=game_connected,
            )

        if section == "letters":
            getter = getattr(self.letters, "workspace_context", None)
            if callable(getter):
                ctx = getter()
                if isinstance(ctx, WorkspaceContext):
                    return replace(ctx, game_connected=game_connected) if ctx.game_connected != game_connected else ctx

        kwargs: dict = {"section": section, "subtab": "", "game_connected": game_connected}
        character = self.document.get("character", {}) if isinstance(self.document, dict) else {}
        allowed_fields = set(WorkspaceContext.__dataclass_fields__)

        def _merge(fragment: dict) -> None:
            for fk, fv in fragment.items():
                if fk in allowed_fields and fk not in ("section", "game_connected"):
                    kwargs[fk] = fv

        if section == "identity":
            subtab_fn = getattr(self.identity, "active_subtab", None)
            kwargs["subtab"] = str(subtab_fn() or "profile") if callable(subtab_fn) else "profile"
            frag = self._collect_fragment(self.identity)
            if frag:
                _merge(frag)
            else:
                season = str(character.get("season") or "spring").strip().title()
                day = character.get("day", 1)
                rels = character.get("relationships")
                kwargs["birthday_summary"] = f"{season} {day}"
                kwargs["social_circle_count"] = len(rels) if isinstance(rels, list) else 0
        elif section == "dialogue":
            subtab = {
                0: "everyday",
                1: "reactions",
                2: "marriage",
                3: "gift_reactions",
                4: "movies",
            }.get(self.dialogue_tabs.currentIndex(), "everyday")
            kwargs["subtab"] = subtab
            if subtab == "everyday":
                _merge(self._collect_fragment(self.dialogue))
            elif subtab == "reactions":
                frag = self._collect_fragment(self.life.editors["dialogues"]) or self._collect_fragment(self.life)
                _merge(frag)
            elif subtab == "marriage":
                frag = self._collect_fragment(self.life.editors["spouse_dialogue"]) or self._collect_fragment(self.life)
                _merge(frag)
            elif subtab == "gift_reactions":
                _merge(self._collect_fragment(self.gift_reactions))
            elif subtab == "movies":
                _merge(self._collect_fragment(self.movies))
        elif section == "schedule":
            routine = getattr(self, "routine", None)
            if routine is not None and hasattr(routine, "mode"):
                kwargs["subtab"] = str(routine.mode() or "daily")
                kwargs["routine_mode"] = kwargs["subtab"]
                _merge(self._collect_fragment(routine))
        elif section == "gifts":
            subtab_fn = getattr(self.gifts, "active_subtab", None)
            kwargs["subtab"] = str(subtab_fn() or "tastes") if callable(subtab_fn) else "tastes"
            frag = self._collect_fragment(self.gifts)
            if frag:
                _merge(frag)
            else:
                gifts = character.get("gifts") if isinstance(character.get("gifts"), dict) else {}
                loved = len(gifts.get("love") or [])
                liked = len(gifts.get("like") or [])
                items = character.get("custom_items") if isinstance(character.get("custom_items"), list) else []
                kwargs["gift_summary"] = f"{loved} loved · {liked} liked"
                kwargs["custom_item_count"] = len(items)
        elif section == "letters":
            kwargs["subtab"] = self.letters.active_subtab()
            _merge(self._collect_fragment(self.letters))
        elif section == "artwork":
            variant = getattr(self.artwork, "variant", None)
            kwargs["subtab"] = str(variant) if variant else "default"
            kind = str(getattr(self.artwork, "kind", "") or "")
            kwargs["artwork_kind"] = kind
            asset_map = getattr(self.artwork, "_asset", {})
            asset = asset_map.get(kind) if isinstance(asset_map, dict) else None
            sheet = getattr(asset, "sheet", None) if asset is not None else None
            kwargs["artwork_frame_count"] = getattr(sheet, "frame_count", None) if sheet is not None else None
        elif section == "home":
            home_stack = getattr(self.world, "home_stack", None)
            room_switch = getattr(self.world, "room_switch", None)
            if home_stack is not None and home_stack.currentIndex() == 1:
                kwargs["subtab"] = "catalogue"
            elif room_switch is not None:
                kwargs["subtab"] = {0: "home", 1: "spouse_room", 2: "spouse_patio"}.get(
                    room_switch.currentIndex(),
                    "home",
                )
            _merge(self._collect_fragment(self.world))
        elif section == "export":
            kwargs["subtab"] = {0: "check", 1: "playtest"}.get(self.export_page.tabs.currentIndex(), "check")
            _merge(self._collect_fragment(self.playtest))
            if self._last_validation_issues is not None:
                kwargs.setdefault(
                    "export_error_count",
                    sum(1 for i in self._last_validation_issues if i.get("level") == "error"),
                )
                kwargs.setdefault(
                    "export_warning_count",
                    sum(1 for i in self._last_validation_issues if i.get("level") == "warning"),
                )

        return WorkspaceContext(**kwargs)

    def _create_unlock_letter_for_recipe(self, recipe_name: str, recipe_kind: str):
        if not self.loading:
            self.collect()
        self.letters.refresh_item_and_recipe_pickers(self.document)
        self.open_section("letters")
        self.letters.create_letter_for_recipe(recipe_name, recipe_kind)

    def request_custom_item_artwork_generation(self, item_id: str, description: str = "") -> bool:
        """Open AI Designer pre-filled for a 16×16 custom item icon, or fall back to Pixel Painter when off."""
        clean_id = str(item_id or "").strip()
        if not clean_id:
            return False
        if self.designer.is_artwork_enabled():
            if not self.loading:
                self.collect()
            prompt = build_custom_item_artwork_prompt(self.document, clean_id, description)
            self.open_designer_with_prompt(prompt, send=False)
            return True
        self.open_section("gifts")
        if hasattr(self.gifts, "focus_anchor"):
            return bool(self.gifts.focus_anchor(f"item:{clean_id}:paint"))
        return False

    def open_designer(self):
        """Show the AI designer beside the workspace; its own card explains setup when it's off."""
        self.show_workspace()
        self.designer.show()
        self.designer.raise_()
        self.designer.remember_visible(True)

    def open_designer_with_prompt(self, prompt: str = "", *, send: bool = False):
        self.open_designer()
        text = str(prompt or "").strip()
        if not text:
            return
        if send and self.designer.session is not None and self.designer.turn is None:
            self.designer.send(text)
        elif hasattr(self.designer, "seed_prompt"):
            self.designer.seed_prompt(text)

    def request_event_artwork_generation(self, kind: str, asset_id: str, description: str = "") -> bool:
        """Open AI Designer pre-filled for an EventAsset image, or fall back to painting/building when off or unsupported."""
        clean_kind = str(kind or "").strip()
        clean_id = str(asset_id or "").strip()
        if not clean_kind or not clean_id:
            return False
        generatable_kinds = {
            "outfit",
            "outfit_portrait",
            "prop",
            "temp_actor",
            "event_outfit_sprite",
            "event_outfit_portrait",
            "event_prop",
            "event_temp_actor",
        }
        if clean_kind in generatable_kinds and self.designer.is_artwork_enabled():
            if not self.loading:
                self.collect()
            prompt = build_event_artwork_prompt(self.document, clean_kind, clean_id, description)
            self.open_designer_with_prompt(prompt, send=False)
            return True
        fix_kind = "outfit" if clean_kind in ("outfit_portrait", "event_outfit_portrait", "event_outfit_sprite") else (
            "prop" if clean_kind == "event_prop" else (
                "temp_actor" if clean_kind == "event_temp_actor" else clean_kind
            )
        )
        self.open_section("story")
        if hasattr(self.story, "focus_receipt"):
            return bool(self.story.focus_receipt(f"story:asset-fix:{fix_kind}:{clean_id}"))
        return False

    def _focus_story_anchor(self, uri: str) -> bool:
        target = parse_story_anchor(uri)
        self.open_section("story")
        if uri == "story:":
            if hasattr(self.story, "show_gallery"):
                self.story.show_gallery()
            elif hasattr(self.story, "empty_gallery") and hasattr(self.story, "main_stack"):
                if hasattr(self.story, "playback"):
                    self.story.playback.set_event(None)
                if hasattr(self.story, "_selected_event_id"):
                    self.story._selected_event_id = ""
                if hasattr(self.story, "_branch_stack"):
                    self.story._branch_stack = []
                if hasattr(self.story, "_aftermath_branch_id"):
                    self.story._aftermath_branch_id = None
                if hasattr(self.story, "_sync_ui_full"):
                    self.story._sync_ui_full(reset_playback=True)
                else:
                    self.story.main_stack.setCurrentWidget(self.story.empty_gallery)
            return True
        if target is not None and target.kind == "asset_gen" and target.asset_kind and target.asset_id:
            generatable_kinds = {"outfit", "outfit_portrait", "prop", "temp_actor"}
            if target.asset_kind in generatable_kinds and self.designer.is_artwork_enabled():
                return self.request_event_artwork_generation(target.asset_kind, target.asset_id)
            fix_kind = "outfit" if target.asset_kind == "outfit_portrait" else target.asset_kind
            fallback_uri = f"story:asset-fix:{fix_kind}:{target.asset_id}"
            if target.event_id:
                fallback_uri += f":event:{target.event_id}"
            if hasattr(self.story, "focus_receipt") and self.story.focus_receipt(fallback_uri):
                return True
            return False

        if hasattr(self.story, "focus_receipt") and self.story.focus_receipt(uri):
            return True
        if target is not None:
            if target.event_id and hasattr(self.story, "open_event") and self.story.open_event(target.event_id):
                return True
            if target.hearts is not None and hasattr(self.story, "select_heart"):
                self.story.select_heart(target.hearts)
                return True
        parts = uri.removeprefix("story:").split(":")
        event_id = parts[1] if len(parts) > 1 else ""
        if event_id and hasattr(self.story, "open_event") and self.story.open_event(event_id):
            return True
        if parts and parts[0].isdigit() and hasattr(self.story, "select_heart"):
            self.story.select_heart(int(parts[0]))
            return True
        return False

    def open_studio_anchor(self, uri: str) -> bool:
        """Unified 12-scheme studio navigation router shared by AI receipts, checks, and SMAPI jumps."""
        text = str(uri or "").strip()
        parsed = parse_studio_anchor(text)
        if parsed is None:
            if text.startswith("story:"):
                return self._focus_story_anchor(text)
            return False

        scheme = parsed.scheme
        if scheme == "story":
            return self._focus_story_anchor(parsed.raw_uri)

        if scheme in ("routine", "festival"):
            self.open_section("schedule")
            if hasattr(self.routine, "focus_anchor"):
                return bool(self.routine.focus_anchor(parsed))
            if hasattr(self.routine, "set_mode"):
                self.routine.set_mode(parsed.subtab or "daily")
            return True

        if scheme == "dialogue":
            self.open_section("dialogue")
            tab_map = {
                "everyday": 0,
                "reactions": 1,
                "marriage": 2,
                "gift_reactions": self.gift_reactions_tab,
                "movies": self.movies_tab,
            }
            self.dialogue_tabs.setCurrentIndex(tab_map.get(parsed.subtab, 0))
            if parsed.subtab == "everyday":
                if hasattr(self.dialogue, "focus_anchor"):
                    return bool(self.dialogue.focus_anchor(parsed))
                if parsed.target_id:
                    self.dialogue.search.clear()
                    target_cf = parsed.target_id.casefold()
                    visible_rows = [r for r in self.dialogue.records if not is_gift_dialogue(r)]
                    for idx, rec in enumerate(visible_rows):
                        if str(rec.get("id", "")).casefold() == target_cf or str(rec.get("trigger", "")).casefold() == target_cf:
                            self.dialogue.list.setCurrentRow(idx)
                            break
                return True
            if parsed.subtab in ("reactions", "marriage"):
                if hasattr(self.life, "focus_anchor"):
                    return bool(self.life.focus_anchor(parsed))
                kind = "spouse_dialogue" if parsed.subtab == "marriage" else "dialogues"
                editor = self.life.editors.get(kind)
                if editor is not None and parsed.target_id:
                    for idx, rec in enumerate(editor.records):
                        if str(rec.get("id", "")) == parsed.target_id or str(rec.get("name", "")).casefold() == parsed.target_id.casefold():
                            editor.list.setCurrentRow(idx)
                            break
                return True
            if parsed.subtab == "gift_reactions":
                if hasattr(self.gift_reactions, "focus_anchor"):
                    return bool(self.gift_reactions.focus_anchor(parsed))
                if parsed.target_id in _TASTE_LABELS:
                    self.gift_reactions.select_taste(parsed.target_id)
                elif parsed.target_id:
                    self.gift_reactions.select_dialogue(parsed.target_id)
                return True
            return True

        if scheme == "movie":
            self.open_section("dialogue")
            self.dialogue_tabs.setCurrentIndex(self.movies_tab)
            self.movies.ensure_catalog_loaded()
            return bool(self.movies.focus_anchor(parsed))

        if scheme == "gifts":
            if parsed.action == "reaction":
                self.open_section("dialogue")
                self.dialogue_tabs.setCurrentIndex(self.gift_reactions_tab)
                if hasattr(self.gift_reactions, "focus_anchor"):
                    return bool(self.gift_reactions.focus_anchor(parsed))
                reply_idx = int(parsed.param("reply", "0") or 0) if parsed.param("reply", "0").isdigit() else 0
                if parsed.target_id in _TASTE_LABELS:
                    self.open_gift_reactions(taste=parsed.target_id, reply=reply_idx)
                elif parsed.target_id:
                    self.open_gift_reactions(record_id=parsed.target_id, reply=reply_idx)
                return True
            self.open_section("gifts")
            if hasattr(self.gifts, "focus_anchor"):
                return bool(self.gifts.focus_anchor(parsed))
            if hasattr(self.gifts, "set_active_subtab"):
                self.gifts.set_active_subtab("tastes")
            self.gifts.reset_view()
            taste = parsed.param("taste")
            if taste in self.gifts.lists:
                self.gifts.lists[taste].setFocus()
            return True

        if scheme == "item":
            self.open_section("gifts")
            if parsed.action == "gen" and parsed.target_id:
                if self.designer.is_artwork_enabled():
                    return self.request_custom_item_artwork_generation(parsed.target_id)
                fallback_uri = f"item:{parsed.target_id}:paint"
                if hasattr(self.gifts, "focus_anchor"):
                    return bool(self.gifts.focus_anchor(fallback_uri))
                return False
            if hasattr(self.gifts, "focus_anchor"):
                return bool(self.gifts.focus_anchor(parsed))
            if hasattr(self.gifts, "set_active_subtab"):
                self.gifts.set_active_subtab("custom_items")
            return True

        if scheme in ("mail", "quest"):
            self.open_section("letters")
            return bool(self.letters.focus_anchor(parsed))

        if scheme == "social":
            self.open_section("identity")
            if hasattr(self.identity, "focus_anchor"):
                return bool(self.identity.focus_anchor(parsed))
            if parsed.subtab == "profile" and parsed.target_id in self.identity.fields:
                self.identity.fields[parsed.target_id].setFocus()
            return True

        if scheme == "artwork":
            self.open_section("artwork")
            variant_param = parsed.param("variant") or parsed.subtab or "default"
            self.artwork.select_appearance(None if variant_param == "default" else variant_param)
            kind_param = parsed.param("kind") or parsed.target_id
            if kind_param in ("portrait", "sprite"):
                self.artwork.select_kind(kind_param)
            frame_param = parsed.param("frame")
            if frame_param.isdigit():
                studio = getattr(self.artwork, "studio", None)
                sheet = getattr(studio, "sheet", None) if studio is not None else None
                frame_idx = int(frame_param)
                if studio is not None and sheet is not None and 0 <= frame_idx < getattr(sheet, "frame_count", 0):
                    studio.select_frame(frame_idx)
            return True

        if scheme == "home":
            self.open_section("home")
            if hasattr(self.world, "focus_anchor"):
                return bool(self.world.focus_anchor(parsed))
            if parsed.subtab == "catalogue" and hasattr(self.world, "home_stack"):
                self.world.home_stack.setCurrentIndex(1)
                return True
            if parsed.action in ("residence", "spouse", "patio"):
                if hasattr(self.world, "home_stack"):
                    self.world.home_stack.setCurrentIndex(0)
                if hasattr(self.world, "room_switch"):
                    room_idx = {"residence": 0, "spouse": 1, "patio": 2}[parsed.action]
                    self.world.room_switch.setCurrentIndex(room_idx)
                return True
            if parsed.action == "location" and parsed.target_id:
                locations = self.document.get("world", {}).get("locations", [])
                loc_idx = int(parsed.target_id) if parsed.target_id.isdigit() else next(
                    (
                        idx
                        for idx, loc in enumerate(locations)
                        if isinstance(loc, dict)
                        and parsed.target_id in (str(loc.get("id", "")), str(loc.get("internal_name", "")))
                    ),
                    None,
                )
                if loc_idx is not None and 0 <= loc_idx < len(locations):
                    self.world.open_issue(f"world.locations.{loc_idx}")
                    return True
            if parsed.action == "dependency":
                self.world.open_issue("world.dependencies.0")
                return True
            return True

        return False

    def focus_receipt(self, anchor: str) -> bool:
        """Route canonical or legacy receipt anchors into the target studio section."""
        return self.open_studio_anchor(anchor)

    def apply_designer_change(self, document, receipt):
        """Land one AI designer change as exactly one Edit → Undo step."""
        self.project_history.close_group()
        self.restore_project_snapshot(document, receipt=receipt)
        self.dirty = True
        self.project_history.record_current(merge_key=None)
        self.project_history.close_group()
        self.refresh_progress()
        self.update_title()
        self.statusBar().showMessage(receipt.get("title", "Updated"), 6000)

    def open_life_editor(self, kind):
        if kind == "routines":
            self.open_section("schedule")
            self.routine.set_mode("daily")
        else:
            self.open_section("dialogue")
            self.dialogue_tabs.setCurrentIndex(2 if kind == "spouse_dialogue" else 1)
        self.life.refresh_context()

    def open_life_rule(self, kind: str, rule_id: str):
        if kind == "routines":
            self.open_section("schedule")
            self.routine.open_rule(rule_id)
            return
        target_kind = kind if kind in self.life.editors else "dialogues"
        self.open_life_editor(target_kind)
        editor = self.life.editors[target_kind]
        row = next((idx for idx, rec in enumerate(editor.records) if rec.get("id") == rule_id), -1)
        if row >= 0:
            editor.list.setCurrentRow(row)

    def add_life_rule(self, kind: str, event_id: str = ""):
        if kind == "routines":
            self.open_section("schedule")
            self.routine.add_after_event_routine(event_id)
            return
        target_kind = kind if kind in self.life.editors else "dialogues"
        self.open_life_editor(target_kind)
        editor = self.life.editors[target_kind]
        editor.add()
        if event_id and 0 <= editor.current < len(editor.records):
            editor.records[editor.current]["conditions"]["after_event_id"] = event_id
            editor.refresh_events(event_id)
            editor.edit()

    def open_gift_reactions(self, *, taste=None, record_id=None, reply=0):
        self.open_section("dialogue")
        self.dialogue_tabs.setCurrentIndex(self.gift_reactions_tab)
        if taste:
            self.gift_reactions.select_taste(taste)
        elif record_id:
            self.gift_reactions.select_dialogue(record_id)
        if 0 <= reply < self.gift_reactions.replies.count():
            self.gift_reactions.replies.setCurrentRow(reply)

    def _refresh_gift_preview(self, index):
        if not self.loading:
            if index == self.gift_reactions_tab:
                self.gift_reactions.update_preview()
            elif index == self.movies_tab:
                self.movies.ensure_catalog_loaded()

    def navigate(self, index):
        if index < 0:
            return
        self.project_history.close_group()
        if (not self.loading and self.stack.currentIndex() == SECTION_INDEX["home"]
                and index != SECTION_INDEX["home"] and not self.world.flush_editor()):
            self.navigation.blockSignals(True)
            self.navigation.setCurrentRow(SECTION_INDEX["home"])
            self.navigation.blockSignals(False)
            return
        self.stack.setCurrentIndex(index)
        key, name, title, subtitle = SECTIONS[index]
        self._update_breadcrumb(index)
        self.title_label.setText(title)
        self.subtitle.setText(subtitle)
        show_header = key not in UNTITLED_SECTIONS
        self.page_header.setVisible(show_header)
        self.title_label.setVisible(show_header)
        self.subtitle.setVisible(show_header)
        if self.loading:
            return
        if key == "overview":
            self.refresh_progress(validate=True)
        elif key == "export":
            self.export_page.refresh_tab(self.export_page.tabs.currentIndex())
        elif key == "story":
            self.story.refresh_context()
            if hasattr(self.story, "ensure_map_loaded"):
                self.story.ensure_map_loaded()
        elif key == "letters":
            self.letters.refresh_item_and_recipe_pickers(self.document)
        elif key == "artwork":
            self.artwork.refresh()
        elif key == "dialogue":
            self.dialogue.update_preview()
            self._refresh_gift_preview(self.dialogue_tabs.currentIndex())
            self.life.refresh_context()
            for editor in self.life.editors.values():
                if hasattr(editor, "box"):
                    editor.update_box()
        elif key == "schedule":
            self.life.refresh_context()
            self._refresh_routine_context(refresh_map=False, defer_map=False)
            if hasattr(self.routine, "ensure_map_loaded"):
                self.routine.ensure_map_loaded()
        elif key == "home":
            self.world.activate_workspace()

    def _letters_safe_document(self) -> dict:
        """Shallow view keeping live character/world refs while update_portrait pushes frames directly."""
        return {**self.document, "artwork": None}

    def _on_gifts_changed(self):
        if not self.loading:
            self.letters.refresh_item_and_recipe_pickers(self.document)
        self.content_changed()

    def _flush_pending_page_assets(self, project_root: Path, document: dict) -> int:
        written = 0
        if hasattr(self.story, "flush_pending_assets"):
            written += int(self.story.flush_pending_assets(project_root, document=document) or 0)
        if hasattr(self.gifts, "flush_pending_assets"):
            written += int(self.gifts.flush_pending_assets(project_root, document=document) or 0)
        return written

    def interior_draft_changed(self):
        if not self.loading:
            self.project_history.record_current()

    def _sync_catalog_cache(self):
        raw = self.gifts.custom_catalog
        if raw is None:
            self._cached_catalog_source = None
            self._cached_catalog_copy = None
            self._cached_catalog_shared = None
            return None
        if raw is not self._cached_catalog_source:
            plain = deepcopy(raw)
            self._cached_catalog_source = raw
            self._cached_catalog_copy = plain
            self._cached_catalog_shared = _SharedCatalog(plain)
        return self._cached_catalog_copy

    def _shared_catalog(self, catalog):
        if isinstance(catalog, _SharedCatalog):
            return catalog
        if self._cached_catalog_copy is not None and catalog is self._cached_catalog_copy:
            return self._cached_catalog_shared
        return _SharedCatalog(deepcopy(catalog))

    def collect(self):
        if hasattr(self, "playtest"):
            self.playtest.flush_notes()
        character = self.document["character"]
        if hasattr(self.identity, "apply_to_character"):
            self.identity.apply_to_character(character)
        else:
            character.update(self.identity.dump())
        gifts = self.gifts.dump()
        reactions = self.gift_reactions.dump_reactions()
        if reactions:
            gifts["reactions"] = reactions
        elif gifts.get("reactions"):
            gifts.pop("reactions", None)
        character.update(
            dialogues=self.dialogue.dump(), schedule=self.schedule.dump(), gifts=gifts,
            life=self.life.dump(),
        )
        if hasattr(self.life, "apply_engagement_dialogue"):
            self.life.apply_engagement_dialogue(character)
        if hasattr(self.gifts, "apply_custom_items_to_character"):
            self.gifts.apply_custom_items_to_character(character)
        if hasattr(self, "movies"):
            self.movies.apply_to_character(character)
        if hasattr(self, "letters") and getattr(self.letters, "_character", None) is character:
            self.letters._sync_character_mail_quests()
        had_assets = "event_assets" in self.document
        self.story.save_into_project(self.document)
        if getattr(self, "_routine_v2_active", False) or is_v2_routine(character.get("routine")):
            updates = self.routine.dump_character_updates()
            character["routine"] = updates["routine"]
            character["schedule"] = updates["schedule"]
            routine_assets = updates.get("event_assets")
            if isinstance(routine_assets, dict):
                self.document["event_assets"] = self._merge_event_assets(
                    self.document.get("event_assets"),
                    routine_assets,
                    prefer_overlay=getattr(self, "_routine_assets_dirty", False),
                )
        if not had_assets and not any(
            bool(v) for k, v in (self.document.get("event_assets") or {}).items() if k != "schema_version"
        ):
            self.document.pop("event_assets", None)
        self.document["world"] = self.world.dump()
        snapshot = self._sync_catalog_cache()
        if snapshot is None:
            self.document.pop("item_catalog", None)
        else:
            self.document["item_catalog"] = snapshot

    @staticmethod
    def _merge_event_assets(base, overlay, *, prefer_overlay: bool = False):
        if not isinstance(overlay, dict):
            return base
        if not isinstance(base, dict):
            return deepcopy(overlay)
        if prefer_overlay:
            merged = deepcopy(overlay)
            for key in ("clips", "outfits", "props", "temp_actors", "cutscene_maps"):
                seen = {item.get("id") for item in merged.get(key, []) if isinstance(item, dict)}
                if key in ("props", "cutscene_maps"):
                    for item in base.get(key, []):
                        if isinstance(item, dict) and item.get("id") not in seen:
                            merged.setdefault(key, []).append(deepcopy(item))
            return merged
        merged = deepcopy(base)
        for key in ("clips", "outfits", "props", "temp_actors", "cutscene_maps"):
            by_id = {
                item.get("id"): idx
                for idx, item in enumerate(merged.get(key, []))
                if isinstance(item, dict) and item.get("id")
            }
            for item in overlay.get(key, []):
                if not isinstance(item, dict):
                    continue
                iid = item.get("id")
                if iid in by_id:
                    merged[key][by_id[iid]] = deepcopy(item)
                else:
                    merged.setdefault(key, []).append(deepcopy(item))
        return merged

    def _open_artwork_from_routine(self, frame_index: int = 0, outfit: str = "default") -> None:
        del frame_index
        self.open_section("artwork")
        if outfit and outfit != "default" and hasattr(self.artwork, "select_appearance"):
            try:
                self.artwork.select_appearance(outfit)
            except TypeError:
                self.artwork.select_appearance()

    def _routine_media_kwargs(self) -> dict:
        portrait, sprite = self.artwork_paths()
        appearances = self.artwork_appearances()
        return {
            "event_assets": self.document.get("event_assets"),
            "appearances": appearances,
            "world": self.document.get("world", {}),
            "project_root": self.project_file.parent if self.project_file else None,
            "sprite_path": sprite,
            "portrait_path": portrait,
            "game_root": self._connected_game_root(),
        }

    def _load_routine_page(self, character: dict, *, defer_map: bool | None = None) -> None:
        self._routine_v2_active = is_v2_routine(character.get("routine"))
        self._routine_assets_dirty = False
        should_defer = (not self.routine.isVisible()) if defer_map is None else bool(defer_map)
        self.routine.load(character, defer_map=should_defer, **self._routine_media_kwargs())

    def _refresh_routine_context(self, *, refresh_map: bool = False, defer_map: bool | None = None) -> None:
        if self.loading:
            return
        should_defer = (not self.routine.isVisible()) if defer_map is None else bool(defer_map)
        self.routine.refresh_context(
            character=self.document.get("character"),
            refresh_map=refresh_map,
            defer_map=should_defer,
            **self._routine_media_kwargs(),
        )

    def _on_routine_changed(self) -> None:
        if self.loading:
            return
        self._routine_v2_active = True
        self._routine_assets_dirty = True
        updates = self.routine.dump_character_updates()
        prev_loading = self.loading
        self.loading = True
        try:
            self.schedule.load(updates["schedule"])
        finally:
            self.loading = prev_loading
        self.content_changed()
        self._routine_assets_dirty = False

    def _on_legacy_schedule_changed(self) -> None:
        if self.loading:
            return
        self._routine_v2_active = False
        self.content_changed()
        prev_loading = self.loading
        self.loading = True
        try:
            char = deepcopy(self.document["character"])
            char.pop("routine", None)
            self.routine.load(char, defer_map=not self.routine.isVisible(), **self._routine_media_kwargs())
        finally:
            self.loading = prev_loading

    def content_changed(self):
        if self.loading:
            return
        self._last_validation_issues = None
        self.collect()
        self.refresh_locations()
        self.world.refresh_home_actions()
        self.project_history.record(self.project_snapshot(collect=False))
        self._progress_timer.start()

    def history_record_editors(self):
        return (self.dialogue, *self.life.editors.values())

    def project_history_context(self):
        selected = []
        for editor in self.history_record_editors():
            index = editor.current
            selected.append(editor.records[index].get("id", index) if 0 <= index < len(editor.records) else None)
        story_ctx = (
            getattr(self.story, "_selected_event_id", ""),
            getattr(self.story, "_selection_kind", ""),
            getattr(self.story, "_selected_cut", 0),
            getattr(self.story, "_selected_beat", 0),
            getattr(self.story, "_selected_cue", None),
        )
        routine_mode = self.routine.mode() if hasattr(self.routine, "mode") else "daily"
        letters_tab = self.letters.active_subtab() if hasattr(self, "letters") else "mail"
        return (self.stack.currentIndex(), self.dialogue_tabs.currentIndex(), routine_mode, letters_tab,
                story_ctx, *selected, self.schedule.table.currentRow(),
                self.schedule.table.currentColumn(), self.playtest.current_test)

    def project_snapshot(self, *, collect=True):
        """Read all editors, including the uncommitted Home draft, without closing it."""
        if collect:
            self.collect()
        prepared = self.document
        if "item_catalog" in prepared:
            prepared = {**prepared, "item_catalog": self._shared_catalog(prepared["item_catalog"])}
        return self._history_form(self.world.history_snapshot(prepared))

    @staticmethod
    def _history_form(document):
        """A document as undo history compares it, without external bookkeeping."""
        snapshot = deepcopy(document)
        creator = snapshot.get("creator", {})
        for key in EXTERNAL_HISTORY_FIELDS:
            creator.pop(key, None)
        if not creator:
            snapshot.pop("creator", None)
        return snapshot

    @staticmethod
    def _artwork_valid_from_issues(issues):
        if issues is None:
            return None
        for issue in issues:
            if issue.get("level") != "error":
                continue
            field = str(issue.get("field", ""))
            if field in ("portrait", "sprite", "artwork") or field.startswith("appearances."):
                return False
        return True

    def _artwork_valid_quick(self):
        artwork = self.document.get("artwork", {})
        if not isinstance(artwork, dict) or (not artwork.get("portrait") and not artwork.get("sprite")):
            return None
        if not self.project_file:
            return False
        path_issues = []
        portrait, sprite = self.artwork_paths(issues=path_issues)
        from meetcute_core.library import valid_artwork_sheet
        appearances = self.artwork_appearances(issues=path_issues)
        if path_issues:
            return False
        romanceable = bool(self.document["character"].get("romanceable", True))
        appearances[None] = {"portrait": portrait, "sprite": sprite}
        kiss_index = self.document["character"].get("kiss_sprite_index", 28)
        return all(valid_artwork_sheet(path, kind, romanceable and variant != "beach", kiss_index)
                   for variant, sheets in appearances.items() for kind, path in sheets.items() if path)

    def project_edited(self):
        """Called by project history after each recorded change, undo or redo."""
        self.autosave.schedule()
        self.update_title()
        if not self.loading:
            self._progress_timer.start()

    def refresh_progress(self, *, validate=False, blockers=None):
        """Update the sidebar and Overview checklist from the current document."""
        self._progress_timer.stop()
        if blockers is None:
            if validate or (not self.loading and self.stack.currentIndex() == SECTION_INDEX["overview"]):
                blockers = self.validate_project()
            else:
                blockers = self._last_validation_issues
        artwork_valid = (
            self._artwork_valid_from_issues(blockers)
            if blockers is not None
            else self._artwork_valid_quick()
        )
        steps = project_progress(self.document, artwork_valid=artwork_valid)
        upcoming = next_step(steps)
        upcoming_key = upcoming["key"] if upcoming is not None else None
        overview_item = self.navigation.item(SECTION_INDEX["overview"])
        if overview_item is not None:
            overview_item.setData(NEXT_ROLE, False)
        for step in steps:
            item = self.navigation.item(SECTION_INDEX[step["key"]])
            item.setData(PROGRESS_ROLE, step["done"])
            item.setData(NEXT_ROLE, step["key"] == upcoming_key)
            item.setToolTip(f"{step['title']} · {step['status']}")
        name = self.document["character"].get("name") or "New character"
        self.sidebar_character_name.setText(name)
        self.sidebar_character_name.setToolTip(name)
        self.sidebar_progress.setText(f"{completed_steps(steps)}/{len(steps)} steps")
        self.overview.refresh(steps, blockers=blockers)
        return steps

    def external_project_changed(self):
        self._external_dirty = True
        self._progress_timer.start()
        self.project_history.close_group()
        self.project_history.sync()
        self.project_edited()

    def restore_project_snapshot(self, snapshot, *, receipt=None):
        """Restore authored content in place, retaining the user's workspace."""
        selections = []
        for editor in self.history_record_editors():
            index = editor.current
            identity = editor.records[index].get("id") if 0 <= index < len(editor.records) else None
            selections.append((editor, identity, index))
        tabs = [(widget, widget.currentIndex()) for widget in self.findChildren(QTabWidget)]
        scrolls = [(widget, widget.horizontalScrollBar().value(), widget.verticalScrollBar().value())
                   for widget in self.findChildren(QAbstractScrollArea)]
        schedules = []
        for editor in (self.schedule, self.life.editors["routines"].schedule):
            row, column = editor.table.currentRow(), editor.table.currentColumn()
            identity = editor.records[row].get("id") if 0 <= row < len(editor.records) else None
            schedules.append((editor, row, column, identity))
        focus = QApplication.focusWidget()
        if focus not in self.findChildren(QWidget):
            focus = None
        focus_owner = focus
        while focus_owner is not None and not focus_owner.accessibleName():
            focus_owner = focus_owner.parentWidget()
        focus_name = focus_owner.accessibleName() if focus_owner else ""
        cursor = focus.cursorPosition() if isinstance(focus, QLineEdit) else None
        text_position = focus.textCursor().position() if isinstance(focus, (QPlainTextEdit, QTextEdit)) else None
        external = {key: deepcopy(value) for key, value in self.document.get("creator", {}).items()
                    if key in EXTERNAL_HISTORY_FIELDS}
        self.loading = True
        self._last_validation_issues = None
        try:
            self.document = deepcopy(snapshot)
            restored_catalog = self.document.get("item_catalog")
            if restored_catalog is None:
                if self.gifts.custom_catalog is not None:
                    self.gifts.load_catalog_snapshot(None)
                self._cached_catalog_source = self._cached_catalog_copy = self._cached_catalog_shared = None
            elif restored_catalog is self._cached_catalog_shared and self._cached_catalog_copy is not None:
                self.document["item_catalog"] = self._cached_catalog_copy
            else:
                plain_catalog = deepcopy(dict(restored_catalog))
                self.gifts.load_catalog_snapshot(plain_catalog)
                self._sync_catalog_cache()
                self.document["item_catalog"] = self._cached_catalog_copy or plain_catalog
            if external:
                self.document.setdefault("creator", {}).update(external)
            character = self.document["character"]
            game_root = self._connected_game_root()
            self.refresh_locations()
            if hasattr(self.identity, "refresh_from_external_edit"):
                self.identity.refresh_from_external_edit(
                    self.document, project_file=self.project_file, game_root=game_root, receipt=receipt,
                )
            else:
                self.identity.load(character)
            if hasattr(self.world, "refresh_from_external_edit"):
                self.world.refresh_from_external_edit(
                    self.document, project_file=self.project_file, game_root=game_root, receipt=receipt,
                )
            else:
                self.world.load(self.document.get("world", {}), from_history=True)
            self.refresh_locations()
            self.schedule.load(character["schedule"])
            if hasattr(self.gifts, "refresh_from_external_edit"):
                self.gifts.refresh_from_external_edit(
                    self.document, project_file=self.project_file, game_root=game_root, receipt=receipt,
                )
            else:
                self.gifts.load(character["gifts"])
            if hasattr(self.dialogue, "refresh_from_external_edit"):
                self.dialogue.refresh_from_external_edit(
                    self.document, project_file=self.project_file, game_root=game_root, receipt=receipt,
                )
            else:
                self.dialogue.load(character["dialogues"], gifts=character["gifts"])
            if hasattr(self.gift_reactions, "refresh_from_external_edit"):
                self.gift_reactions.refresh_from_external_edit(
                    self.document, project_file=self.project_file, game_root=game_root, receipt=receipt,
                )
            if hasattr(self.life, "refresh_from_external_edit"):
                self.life.refresh_from_external_edit(
                    self.document, project_file=self.project_file, game_root=game_root, receipt=receipt,
                )
            else:
                self.life.load(character)
            self.movies.refresh_from_external_edit(
                self.document, project_file=self.project_file, game_root=game_root, receipt=receipt,
            )
            self.letters.refresh_from_external_edit(
                self._letters_safe_document(), project_file=self.project_file, game_root=game_root, receipt=receipt,
            )
            if hasattr(self.routine, "refresh_from_external_edit"):
                self._routine_v2_active = is_v2_routine(character.get("routine"))
                self._routine_assets_dirty = False
                self.routine.refresh_from_external_edit(
                    self.document, project_file=self.project_file, game_root=game_root, receipt=receipt,
                )
            else:
                self._load_routine_page(character)
            if hasattr(self.story, "refresh_from_external_edit"):
                self.story.refresh_from_external_edit(
                    self.document,
                    project_file=self.project_file,
                    game_root=game_root,
                    receipt=receipt,
                )
            else:
                self.story.set_project(
                    self.document,
                    project_file=self.project_file,
                    game_root=game_root,
                    from_history=True,
                )
                self.story.sync_workspace_presentation()
            for editor, identity, index in selections:
                if editor.records:
                    fallback = max(0, min(index, len(editor.records) - 1))
                else:
                    fallback = -1
                selected = next((row for row, record in enumerate(editor.records)
                                 if identity is not None and record.get("id") == identity),
                                fallback)
                editor.list.setCurrentRow(selected)
            cells = []
            for editor, row, column, identity in schedules:
                if identity is not None:
                    row = next((index for index, record in enumerate(editor.records)
                                if record.get("id") == identity), row)
                cells.append((editor.table, (row, column)))
            for table, cell in cells:
                if cell[0] >= 0 and table.rowCount():
                    table.setCurrentCell(min(cell[0], table.rowCount() - 1), max(0, cell[1]))
            receipt_anchor = parse_studio_anchor(str(receipt.get("anchor") or "")) if isinstance(receipt, dict) else None
            skip_tab_widgets: set[int] = set()
            if receipt_anchor is not None:
                if receipt_anchor.scheme in ("mail", "quest"):
                    skip_tab_widgets.add(id(self.letters.tabs))
                elif receipt_anchor.scheme == "item" and hasattr(self.gifts, "subtabs"):
                    skip_tab_widgets.add(id(self.gifts.subtabs))
                elif receipt_anchor.scheme == "social" and hasattr(self.identity, "subtabs"):
                    skip_tab_widgets.add(id(self.identity.subtabs))
            for widget, index in tabs:
                if isValid(widget) and id(widget) not in skip_tab_widgets:
                    widget.setCurrentIndex(index)
            self.artwork.refresh()
            self.update_portrait()
            if hasattr(self.playtest, "refresh_from_external_edit"):
                self.playtest.refresh_from_external_edit(
                    self.document, project_file=self.project_file, game_root=game_root, receipt=receipt,
                )
            else:
                self.playtest.refresh()
            for dialog in self.findChildren(QDialog):
                refresh = getattr(dialog, "refresh_project_history", None)
                if dialog.isVisible() and callable(refresh):
                    refresh()
        finally:
            self.loading = False
        if self.stack.currentIndex() == SECTION_INDEX["home"]:
            self.world.activate_workspace()
        elif self.stack.currentIndex() == SECTION_INDEX["export"] and self.export_page.tabs.currentIndex() == 0:
            self.export_page.refresh()
        self.refresh_progress()
        if hasattr(self, "designer") and isValid(self.designer):
            self.designer.refresh_workspace_context()
        for widget, horizontal, vertical in scrolls:
            if isValid(widget):
                widget.horizontalScrollBar().setValue(horizontal)
                widget.verticalScrollBar().setValue(vertical)
        if focus is not None:
            target = focus if isValid(focus) and focus in self.findChildren(QWidget) and focus.isVisible() else None
            if target is None and focus_name:
                owner = next((widget for widget in self.findChildren(QWidget)
                              if widget.accessibleName() == focus_name and widget.isVisible()), None)
                if owner is not None:
                    target = owner if isinstance(owner, type(focus)) else owner.findChild(type(focus))
            if target is not None:
                target.setFocus(Qt.FocusReason.OtherFocusReason)
                if cursor is not None and isinstance(target, QLineEdit):
                    target.setCursorPosition(min(cursor, len(target.text())))
                elif text_position is not None and isinstance(target, (QPlainTextEdit, QTextEdit)):
                    current = target.textCursor()
                    current.setPosition(min(text_position, target.document().characterCount() - 1))
                    target.setTextCursor(current)

    def clear_text_history(self):
        for widget in self.findChildren(QWidget):
            if isinstance(widget, QLineEdit):
                cursor = widget.cursorPosition()
                selection = widget.selectionStart()
                selected_length = len(widget.selectedText())
                blocked = widget.blockSignals(True)
                widget.setText(widget.text())
                if selection >= 0:
                    anchor = selection + selected_length if cursor == selection else selection
                    widget.setSelection(anchor, cursor - anchor)
                else:
                    widget.setCursorPosition(cursor)
                widget.blockSignals(blocked)
            elif isinstance(widget, (QPlainTextEdit, QTextEdit)):
                widget.document().clearUndoRedoStacks()

    def refresh_locations(self):
        locations = {location.get("internal_name", ""): location.get("name") or "Untitled place"
                     for location in self.document.get("world", {}).get("locations", [])
                     if location.get("internal_name") and not location.get("spouse_room")}
        for selector in self.findChildren(MapSelector):
            if type(selector) is MapSelector:
                selector.set_extra_locations(locations)
        if hasattr(self, "routine"):
            self.routine.refresh_locations(locations)

    def artwork_changed(self):
        self._last_validation_issues = None
        self.content_changed()
        self.update_portrait()
        self.story.refresh_context()
        self._refresh_routine_context(refresh_map=False)

    def update_title(self):
        if not self.workspace_active():
            self.setWindowTitle("MEETC#TE")
            self.setWindowModified(False)
            return
        name = self.document["character"].get("name") or "Untitled character"
        self.setWindowTitle(f"{name}[*] — MEETC#TE")
        self._update_breadcrumb(name=name)
        self.sidebar_character_name.setText(name)
        self.sidebar_character_name.setToolTip(name)
        self.setWindowModified(self.dirty)
        text, tip, action, state = self._save_status()
        self.save_state.setText(text)
        self.save_state.setToolTip(tip)
        _set_widget_property(self.save_state, "state", state)
        self.save_button.setText(action or "Save")
        self.save_button.setVisible(action is not None)

    def _save_status(self):
        """Status text, tooltip, save button text (None hides button), and semantic state."""
        if not self.project_file:
            return ("Unsaved changes" if self.dirty else "New project"), "Choose Save to pick a portable project folder.", "Save", ("saving" if self.dirty else "")
        where = str(self.project_file)
        if not self.autosave.enabled:
            return ("Unsaved changes" if self.dirty else "Saved locally"), where, "Save", ("saving" if self.dirty else "saved")
        if self.autosave_error:
            return "Couldn't save your changes", self.autosave_error, "Try again", "error"
        if self.dirty and self.room_save_issue and not self.autosave.pending():
            return ("Saved, except the room you're editing",
                    f"The room you're editing in Home isn't saved yet: {self.room_save_issue}", None, "error")
        if self.dirty:
            return "Saving…", where, None, "saving"
        if self._last_saved_at is not None:
            moment = self._last_saved_at
            where += f"\nLast saved at {moment.hour % 12 or 12}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"
        return "All changes saved", where, None, "saved"

    def toggle_autosave(self, enabled):
        self.autosave.set_enabled(enabled)
        self.update_title()

    def quiet_save(self):
        """Write the project without finalizing Home or starting a fresh undo history.

        An open Home room is saved as it is. If the project refuses it, the
        rest is saved with the room's last applied version, and the room's
        changes stay in the editor and in Undo.
        """
        if not self.project_file:
            return False
        self.collect()
        self._flush_pending_page_assets(self.project_file.parent, self.document)
        problem = self.world.copy_history_assets(self.project_file)
        if problem:
            return self._autosave_failed(problem)
        projected, room_issue = self.world.quiet_save_document(self.document, self.project_file)
        candidates = [projected]
        if room_issue is None and self.world.room_draft_open():
            candidates.append(deepcopy(self.document))
        stamp = datetime.now(timezone.utc).isoformat()
        error = None
        for index, candidate in enumerate(candidates):
            candidate["character"]["updated_at"] = stamp
            try:
                save_project(candidate, self.project_file)
            except (ValueError, OSError) as exc:
                error = str(exc)
                continue
            if index:
                room_issue = error
            break
        else:
            return self._autosave_failed(error)
        self._external_dirty = False
        self.autosave_error = None
        self.room_save_issue = room_issue
        self._last_saved_at = datetime.now()


        saved = self.project_snapshot() if room_issue is None else self._history_form(self.document)
        self.project_history.mark_clean(saved)
        return room_issue is None

    def _autosave_failed(self, message):
        self.autosave_error = message or "The project could not be written."
        self.update_title()
        return False

    def load_document(self, document, path=None):
        designer = getattr(self, "designer", None)
        if designer is not None:
            designer.reset_for_project()
        self.loading = True
        self._progress_timer.stop()
        self.autosave.timer.stop()
        self.autosave_error = self.room_save_issue = self._last_saved_at = None
        self._last_validation_issues = None
        self._cached_artwork_valid = None
        self._cached_catalog_source = self._cached_catalog_copy = self._cached_catalog_shared = None
        self.world.reset_workspace()
        self.document = deepcopy(document)
        self.project_file = project_path(path) if path else None
        self.dialogue.set_project_file(self.project_file)
        character = self.document["character"]
        game_root = self._connected_game_root()
        self.refresh_locations()
        if hasattr(self.identity, "load_document"):
            self.identity.load_document(self.document, project_file=self.project_file, game_root=game_root)
        else:
            self.identity.load(character)
        self.world.load(self.document.get("world", {}))
        self.refresh_locations()
        self.schedule.load(character["schedule"])
        self.gifts.load_catalog_snapshot(document.get("item_catalog"))
        self._sync_catalog_cache()
        if hasattr(self.gifts, "load_document"):
            self.gifts.load_document(self.document, project_file=self.project_file, game_root=game_root)
        else:
            self.gifts.load(character["gifts"])
        self.gifts.reset_view()
        self.dialogue.load(character["dialogues"], gifts=character["gifts"])
        self.gift_reactions.select_taste("love")
        self.gift_reactions.replies.setCurrentRow(0)
        self.life.load(character)
        self.movies.load_document(
            self.document,
            project_file=self.project_file,
            game_root=game_root,
            defer_catalog=not self.movies.isVisible(),
        )
        self.letters.load_document(self._letters_safe_document(), project_file=self.project_file, game_root=game_root)
        self._load_routine_page(character, defer_map=not self.routine.isVisible())
        self.story.set_project(
            self.document,
            project_file=self.project_file,
            game_root=game_root,
            from_history=False,
            defer_map=not self.story.isVisible(),
        )
        self.artwork.select_appearance()
        self.artwork.refresh()
        self.update_portrait()
        self.dirty = False
        self.loading = False
        self.update_title()
        self.dialogue_tabs.setCurrentIndex(0)
        self.export_page.tabs.setCurrentIndex(0)
        self.open_section("overview")
        self.navigate(SECTION_INDEX["overview"])
        self.playtest.refresh()
        self._external_dirty = False
        self.project_history.reset(self.project_snapshot())
        self.clear_text_history()
        if designer is not None and isValid(designer):
            self.sync_artwork_enabled()
            designer.refresh_workspace_context()
        if self.project_file:
            name = self.document["character"].get("name") or "your character"
            self.statusBar().showMessage(f"Welcome back to {name}'s story.", 12000)
        else:
            self.statusBar().clearMessage()

    def _connected_game_root(self):
        connection = game_connection()
        return connection.install().root if connection.state() == "connected" else None

    def route_pages(self):
        return (self.schedule, self.life.editors["routines"].schedule)

    def route_map(self, location):
        """A job that draws a routine stop's place, from the project or the connected game.

        The job runs off the UI thread, so it reads its own copy of the project.
        """
        game_root = self._connected_game_root()
        return partial(load_route_map, deepcopy(self.document), self.project_file, location, game_root=game_root)

    def update_portrait(self):
        try:
            path = resolve_artwork(self.document, self.project_file, "portrait") if self.project_file else None
            if path:
                inspect_artwork(path)
            self.identity.portrait.set_image(path, portrait=True)
        except (ProjectError, ArtworkValidationError):
            path = None
            self.identity.portrait.set_image()

        self.sidebar_portrait.set_portrait(path)
        self.dialogue.set_portrait(path)
        self.gift_reactions.set_portrait(path)
        for editor in self.life.editors.values():
            editor.set_portrait(path)
        frames = portrait_frames(path) if path else []
        if hasattr(self, "letters") and hasattr(self.letters, "quest_reaction_preview"):
            self.letters._portrait_frames = frames
            self.letters.quest_reaction_preview.set_portraits(frames)
        if hasattr(self, "movies") and hasattr(self.movies, "_sync_composer_contexts"):
            self.movies._portrait_frames = frames
            self.movies._sync_composer_contexts()

        try:
            sprite = resolve_artwork(self.document, self.project_file, "sprite") if self.project_file else None
        except ProjectError:
            sprite = None
        image = QImage(str(sprite)) if sprite else QImage()
        for page in self.route_pages():
            page.set_sprite(image)

    def confirm_discard(self):
        if hasattr(self, "playtest"):
            self.playtest.flush_notes()
        autosaving = bool(self.project_file) and self.autosave.enabled
        if self.dirty and autosaving:
            self.autosave.flush()
        if not self.dirty:
            return True
        message = "Your project has unsaved changes."
        if autosaving and self.room_save_issue:
            message = f"The room you're editing in Home isn't saved yet: {self.room_save_issue}"
        elif autosaving and self.autosave_error:
            message = f"MEETC#TE couldn't save your changes: {self.autosave_error}"
        answer = QMessageBox.warning(self, "Save your character?", message,
                                     QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                                     QMessageBox.StandardButton.Save)
        if answer == QMessageBox.StandardButton.Save:
            return self.save()
        return answer == QMessageBox.StandardButton.Discard

    RECENT_KEY = "projects/recent"

    def recent_projects(self):
        value = game_import.game_import_settings().value(self.RECENT_KEY, [])
        rows = value if isinstance(value, list) else [value] if isinstance(value, str) and value else []
        return [row for row in rows if isinstance(row, str) and row]

    def remember_project(self, path):
        settings = game_import.game_import_settings()
        settings.setValue(self.RECENT_KEY, remember_recent(self.recent_projects(), path))
        settings.sync()
        hidden = self.hidden_projects()
        if str(Path(path)) in hidden:
            self._set_hidden(hidden - {str(Path(path))})

    def forget_project(self, path):
        settings = game_import.game_import_settings()
        settings.setValue(self.RECENT_KEY, [row for row in self.recent_projects() if row != str(Path(path))])
        settings.sync()

    HIDDEN_KEY = "projects/hidden"

    def hidden_projects(self):
        value = game_import.game_import_settings().value(self.HIDDEN_KEY, [])
        rows = value if isinstance(value, list) else [value] if isinstance(value, str) and value else []
        return {str(Path(row)) for row in rows if isinstance(row, str) and row}

    def _set_hidden(self, rows):
        settings = game_import.game_import_settings()
        settings.setValue(self.HIDDEN_KEY, sorted(rows))
        settings.sync()

    def hide_project(self, path):
        """Take a character off the welcome list without touching its files."""
        self.forget_project(path)
        self._set_hidden(self.hidden_projects() | {str(Path(path))})

    def trash_project(self, path):
        """Move a library character's whole folder to the Trash (Recycle Bin). False when it stays put."""
        folder = character_folder(path)
        if folder is None:
            self.show_error(f"Couldn't move to the {TRASH_NAME}", f"Only characters in their own folder in the character library can be moved to the {TRASH_NAME}. Use Remove from list instead.")
            return False
        if self.project_file and Path(self.project_file).resolve().parent == folder.resolve():
            self.close_project()
        if not QFile.moveToTrash(str(folder)):
            self.show_error(f"Couldn't move to the {TRASH_NAME}", f"MEETC#TE couldn't move “{folder.name}” to the {TRASH_NAME}. It's still in {folder.parent}.")
            return False
        self.forget_project(path)
        self._set_hidden(self.hidden_projects() - {str(Path(path))})
        return True

    def close_project(self):
        """Put the window back on a blank, unsaved character without saving anything."""
        self.autosave.timer.stop()
        document = new_project()
        if self.preload_story:
            document["character"]["events"] = new_romance_events(document["character"])
        self.load_document(document)

    def start_new_character(self):
        """Ask for a name and optional starter archetype, then save straight into the character library."""
        if not self.confirm_discard():
            return False
        dialog = NewCharacterDialog(self)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            name, romanceable = dialog.values()
            starter_id = dialog.starter_id()
            open_designer = dialog.open_designer_after()
        finally:
            dialog.deleteLater()
        document = create_starter_project(name, starter_id=starter_id, romanceable=romanceable)
        if not self.preload_story:
            document["character"]["events"] = []
        self.load_document(document)
        try:
            destination = new_project_path(default_library_root(), name)
        except (OSError, ValueError):
            destination = None
        if destination is None or not self.save_to(destination):
            self.save_as()
        self.show_workspace()
        self.open_section("overview")
        if open_designer:
            self.open_designer()
        return True

    def show_workspace(self):
        self.root_stack.setCurrentWidget(self._workspace)
        self.designer.set_workspace_visible(True)
        self._sync_workspace_actions()
        self.update_title()
        if self._sidebar_visible:
            self.navigation.setFocus(Qt.FocusReason.OtherFocusReason)

    def show_home(self):
        """Return to the welcome screen, offering to save first."""
        if not self.confirm_discard():
            return False
        self._progress_timer.stop()
        self.autosave.timer.stop()
        designer = getattr(self, "designer", None)
        if designer is not None and isValid(designer) and getattr(designer, "turn", None) is not None:
            if getattr(designer, "session", None) is not None and hasattr(designer, "reset_for_project"):
                designer.reset_for_project()
            elif hasattr(designer, "_retire_active_turn"):
                designer._retire_active_turn()
        self._external_dirty = False
        self.dirty = False
        self.project_history.reset(self.project_snapshot())
        self.welcome.refresh()
        self.root_stack.setCurrentWidget(self.welcome)
        self.designer.set_workspace_visible(False)
        self._sync_workspace_actions()
        self.update_title()
        return True

    def _application_state_changed(self, state):
        if state == Qt.ApplicationState.ApplicationActive:
            game_connection().refresh()
        elif self.dirty:

            self.autosave.flush()

    def show_theme_notice(self):
        """Say once, quietly, when the look had to fall back on something."""
        notice = current_notice()
        if notice and notice not in self._theme_notices:
            self._theme_notices.add(notice)
            self.statusBar().showMessage(notice, 15000)

    def _sync_navigation_row_heights(self):
        row_height = 38 if easy_read_enabled() else 36
        for row in range(self.navigation.count()):
            item = self.navigation.item(row)
            if item is not None:
                item.setSizeHint(QSize(176, row_height))

    def _refresh_theme_icons(self):
        self.sidebar_toggle_button.setIcon(
            craft_icons.sidebar_toggle_icon(collapsed=not self._sidebar_visible, size=18)
        )
        self.designer_toggle_button.setIcon(craft_icons.sparkle_icon(16))
        self.section_jump_button.setIcon(navigation_icon(self._current_section()[0]))
        self.navigation.viewport().update()

    def _game_changed(self):
        apply_theme(QApplication.instance())
        self.show_theme_notice()
        self._refresh_theme_icons()
        self._refresh_game_indicator()
        self.export_page._sync_install_button()
        self.identity.birthday._refresh_icons()
        self.dialogue.set_project_file(self.project_file)
        for page in self.route_pages():
            page.set_map_source(self.route_map)
        if not self.loading:
            game_root = self._connected_game_root()
            self.story.set_game_root(game_root)
            self._refresh_routine_context(refresh_map=True)
            self.movies.refresh_from_external_edit(self.document, project_file=self.project_file, game_root=game_root)
            self.letters.refresh_from_external_edit(self._letters_safe_document(), project_file=self.project_file, game_root=game_root)
            if hasattr(self, "designer") and isValid(self.designer):
                self.designer.refresh_workspace_context()

    def toggle_easy_read(self, enabled):
        set_easy_read(enabled)
        apply_theme(QApplication.instance())
        self._sync_navigation_row_heights()
        self._refresh_theme_icons()
        self.show_theme_notice()

    def find_game(self):
        open_find_game(self)

    def getting_started(self):
        QMessageBox.information(self, "Getting started", (
            "1. MEETC#TE finds Stardew Valley for you. If it can't, choose View → Find Stardew Valley…\n"
            "2. Choose New character and give them a name.\n"
            "3. Follow the project checklist on Overview.\n"
            "4. Open Play in Stardew to put them in your game. You'll need SMAPI and Content Patcher.\n"
            "5. Start Stardew Valley through SMAPI and go say hello!"))

    def new_character(self):
        if self.confirm_discard():
            document = new_project()
            if self.preload_story:
                document["character"]["events"] = new_romance_events(document["character"])
            self.load_document(document)

    def open_dialog(self):
        if not self.confirm_discard():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open a MEETC#TE project", str(self.project_file.parent) if self.project_file else "", "MEETC#TE project (*.json)")
        if path:
            self.open_path(path)

    def open_path(self, path):
        try:
            document = load_project(path)
            self.load_document(document, path)
            self.remember_project(self.project_file)
            self.show_workspace()
            return True
        except (ProjectError, OSError) as exc:
            self.show_error("Could not open project", str(exc))
            return False

    def ensure_saved(self):
        return bool(self.project_file) or self.save_as()

    def save(self):
        if not self.project_file:
            return self.save_as()
        if self.autosave.enabled:
            saved = self.autosave.flush(force=True)
            if not saved:
                if self.autosave_error:
                    self.show_error("Could not save project", self.autosave_error)
                elif self.room_save_issue:
                    self.show_error("Could not save the room you're editing", self.room_save_issue)
                return False
            self.update_title()
            self.statusBar().showMessage("All changes saved", 5000)
            return True
        return self.save_to(self.project_file)

    def save_as(self):
        initial = str(self.project_file) if self.project_file else str(Path.cwd() / "projects" / self.document["character"]["id"] / "character.json")
        path, _ = QFileDialog.getSaveFileName(self, "Save a portable character project", initial, "MEETC#TE project (*.json)")
        if not path:
            return False
        if not path.lower().endswith(".json"):
            path += ".json"
        return self.save_to(path)

    def save_to(self, path):
        self.project_history.close_group()
        if not self.world.flush_editor():
            return False
        if not self.world.publish_history_assets():
            if self.navigation.currentRow() == SECTION_INDEX["home"]:
                self.world.activate_workspace()
            return False
        self.collect()
        document = deepcopy(self.document)
        document["character"]["updated_at"] = datetime.now(timezone.utc).isoformat()
        try:
            destination = project_path(path)
            source = self.project_file or self.world.draft_project_file
            if source and destination != source:
                saved = copy_project(document, source, destination)
                document = load_project(saved)
                if self._flush_pending_page_assets(saved.parent, document) > 0:
                    saved = save_project(document, saved)
            else:
                self._flush_pending_page_assets(destination.parent, document)
                saved = save_project(document, destination)
            self.project_file = saved
            self.dialogue.set_project_file(saved)
            self.document = document
            self.loading = True
            game_root = self._connected_game_root()
            self.world.load(document.get("world", {}))
            self.world.reset_history_resources()
            if hasattr(self.identity, "load_document"):
                self.identity.load_document(self.document, project_file=saved, game_root=game_root)
            if hasattr(self.gifts, "load_document"):
                self.gifts.load_document(self.document, project_file=saved, game_root=game_root)
            self.movies.refresh_from_external_edit(self.document, project_file=saved, game_root=game_root)
            self.letters.refresh_from_external_edit(self._letters_safe_document(), project_file=saved, game_root=game_root)
            self.story.set_project(
                self.document,
                project_file=saved,
                game_root=game_root,
                from_history=True,
            )
            self.loading = False
            self._external_dirty = False
            self.autosave.timer.stop()
            self.autosave_error = self.room_save_issue = None
            self._last_saved_at = datetime.now()
            self.project_history.reset(self.project_snapshot())
            self.clear_text_history()
            self.artwork.refresh()
            if self.navigation.currentRow() == SECTION_INDEX["home"]:
                self.world.activate_workspace()
            self.remember_project(saved)
            self.statusBar().showMessage(f"Saved · {saved}", 9000)
            return True
        except (ProjectError, OSError) as exc:
            self.show_error("Could not save project", str(exc))
            if self.navigation.currentRow() == SECTION_INDEX["home"]:
                self.world.activate_workspace()
            return False

    def resolved_artwork(self, kind, variant=None, issues=None):
        if not self.project_file:
            return None
        try:
            return resolve_artwork(self.document, self.project_file, kind, variant=variant)
        except ProjectError as exc:
            if issues is None:
                raise
            field = f"appearances.{variant}.{kind}" if variant else kind
            issues.append({"level": "error", "field": field, "message": str(exc)})
            return None

    def artwork_paths(self, issues=None):
        return tuple(self.resolved_artwork(kind, issues=issues) for kind in ("portrait", "sprite"))

    def artwork_appearances(self, issues=None):
        if not self.project_file:
            return {}
        return {
            variant: {kind: self.resolved_artwork(kind, variant=variant, issues=issues)
                      for kind in ("portrait", "sprite")}
            for variant in self.document["artwork"].get("variants", {})
        }

    def validate_project(self):
        if not self.world.flush_editor():
            return [{"level": "error", "field": "world", "message": "Finish the current interior edit in Home before reviewing the project."}]
        self.collect()
        path_issues = []
        portrait, sprite = self.artwork_paths(issues=path_issues)
        appearances = self.artwork_appearances(issues=path_issues)
        issues = validate_character(
            self.document["character"],
            portrait,
            sprite,
            appearances=appearances,
            world=self.document.get("world"),
            project_root=self.project_file.parent if self.project_file else None,
            event_assets=self.document.get("event_assets"),
        )
        if path_issues:
            invalid_paths = {issue["field"] for issue in path_issues}
            issues = [issue for issue in issues if issue["field"] not in invalid_paths and issue["level"] != "success"] + path_issues
        try:
            authored = deepcopy({key: val for key, val in self.document["character"].items() if key in EDITABLE_FIELDS})


            nested_fields = {
                "dialogues": {"id", "trigger", "text", "alternatives"},
                "schedule": {"id", "time", "location", "x", "y", "facing", "activity"},
                "relationships": {"id", "name", "relation", "description", "story", "game_relation", "export_to_game"},
            }
            for group, fields in nested_fields.items():
                authored[group] = [{key: val for key, val in entry.items()
                                    if key in fields and (key != "alternatives" or is_gift_dialogue(entry))}
                                   for entry in authored[group]]
            v1_event_fields = {"id", "name", "hearts", "location", "description", "story"}
            authored["events"] = [
                entry if (isinstance(entry, dict) and is_v2_event(entry))
                else {key: val for key, val in entry.items() if key in v1_event_fields}
                for entry in authored["events"]
            ]
            authored["gifts"] = {key: val for key, val in authored["gifts"].items() if key in {*_TASTE_LABELS, "reactions"}}
            validate_draft(authored)
        except DraftValidationError as exc:
            existing = {issue["field"] for issue in issues if issue["level"] == "error"}
            issues.extend({"level": "error", "field": field, "message": message} for field, message in exc.errors.items() if field not in existing)
        vanilla_ids = {item["id"] for item in self.gifts.base_catalog["items"]}
        own_custom_ids: set[str] = set()
        for ci in parse_custom_items(self.document["character"].get("custom_items")):
            for candidate in (
                ci.id,
                ci.slug,
                f"custom:{ci.slug}",
                unqualified_custom_item_id(ci.slug),
                qualified_custom_item_id(ci.slug),
            ):
                if candidate:
                    own_custom_ids.add(candidate)
                    own_custom_ids.add(self.gifts.key(candidate))
        nonvanilla = {self.gifts.key(value) for taste in _TASTE_LABELS
                     for value in self.document["character"]["gifts"].get(taste, [])
                     if self.gifts.key(value) not in vanilla_ids and value not in own_custom_ids and self.gifts.key(value) not in own_custom_ids}
        if nonvanilla:
            issues.append({"level": "warning", "field": "gifts", "message": "Some gift references are outside the bundled vanilla catalog. If they come from mods, players need those mods too. The item snapshot does not identify their owning mod; declare required dependencies before sharing the pack."})
        self._last_validation_issues = issues
        self._cached_artwork_valid = self._artwork_valid_from_issues(issues)
        if hasattr(self, "playtest") and hasattr(self.playtest, "set_export_issue_counts"):
            err_count = sum(1 for issue in issues if issue.get("level") == "error")
            warn_count = sum(1 for issue in issues if issue.get("level") == "warning")
            self.playtest.set_export_issue_counts(err_count, warn_count)
        return issues

    def _write_archive_payload(self, path, payload):
        output = QSaveFile(str(path))
        if not output.open(QIODevice.OpenModeFlag.WriteOnly):
            raise OSError(output.errorString())
        if output.write(payload) != len(payload) or not output.commit():
            raise OSError(output.errorString())

    def export_project(self, *, stay_on_current_tab=False):
        if not stay_on_current_tab:
            self.open_section("export")
            self.export_page.tabs.setCurrentIndex(0)
        issues = self.export_page.refresh()
        if any(issue["level"] == "error" for issue in issues):
            self.open_section("export")
            self.export_page.tabs.setCurrentIndex(0)
            return False
        name = self.document["character"]["internal_name"].strip()
        path, _ = QFileDialog.getSaveFileName(self, "Export NPC Content Patcher pack", str((self.project_file.parent if self.project_file else Path.cwd()) / f"[CP] {name}.zip"), "Mod archive (*.zip)")
        if not path:
            return False
        if not path.lower().endswith(".zip"):
            path += ".zip"
        try:
            portrait, sprite = self.artwork_paths()
            payload = build_mod_archive(self.document["character"], portrait, sprite, appearances=self.artwork_appearances(),
                                        world=self.document.get("world"), project_root=self.project_file.parent if self.project_file else None,
                                        project_document=self.document)
            self._write_archive_payload(path, payload)
            self.document = record_export(self.document, path, payload)
            self.playtest.refresh()
            self.external_project_changed()
            self.statusBar().showMessage(f"Exported · {path}", 15000)
            manifest = _extract_manifest_from_archive(payload, name)
            QMessageBox.information(self, "Exported for playtesting", _export_completion_message(Path(path).name, manifest))
            return True
        except (ExportValidationError, OSError, ProjectError) as exc:
            self.show_error("Could not export character", str(exc))
            return False

    def export_and_install_project(self, *, stay_on_current_tab=True) -> bool:
        """Validate, export a ZIP beside the project, and install directly into the connected Mods folder."""
        install = game_connection().install()
        mods_dir = Path(install.mods) if install is not None and getattr(install, "mods", None) else None
        if mods_dir is None:
            self.show_error(
                "Connect Stardew Valley first",
                "Connect your Stardew Valley folder under View → Find Stardew Valley… before installing directly into Mods.",
            )
            return False
        issues = self.export_page.refresh()
        if any(issue["level"] == "error" for issue in issues):
            self.open_section("export")
            self.export_page.tabs.setCurrentIndex(0)
            return False
        name = self.document["character"]["internal_name"].strip()
        base_dir = self.project_file.parent if self.project_file else default_library_root()
        zip_path = base_dir / f"[CP] {name}.zip"
        try:
            base_dir.mkdir(parents=True, exist_ok=True)
            mods_dir.mkdir(parents=True, exist_ok=True)
            portrait, sprite = self.artwork_paths()
            payload = build_mod_archive(
                self.document["character"], portrait, sprite,
                appearances=self.artwork_appearances(),
                world=self.document.get("world"),
                project_root=self.project_file.parent if self.project_file else None,
                project_document=self.document,
            )
            self._write_archive_payload(zip_path, payload)
            self.document = record_export(self.document, str(zip_path), payload)
            from meetcute_core.world import exported_mod_id, install_archive
            from meetcute_core.installation import dependency_report
            mod_id = exported_mod_id(self.document["character"])
            installed = install_archive(payload, str(mods_dir), mod_id)
            self.document = record_install(self.document, str(installed["installed_path"]), payload)
            manifest = _extract_manifest_from_archive(payload, name)
            self.document["creator"]["last_install"]["dependencies"] = dependency_report(str(mods_dir), manifest)
            self.external_project_changed()
            self.playtest.refresh()
            self.refresh_progress()
            if not stay_on_current_tab:
                self.open_section("export")
                self.export_page.tabs.setCurrentIndex(1)
            self.statusBar().showMessage(
                f"Exported & installed to {mods_dir} · Launch Stardew Valley through SMAPI to meet them!",
                15000,
            )
            return True
        except (ExportValidationError, OSError, ProjectError, ValueError) as exc:
            self.show_error("Could not export and install character", str(exc))
            return False

    def show_error(self, title, message):
        dialog = QMessageBox(QMessageBox.Icon.Warning, title, "", QMessageBox.StandardButton.Ok, self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(message)
        dialog.exec()

    def about(self):
        QMessageBox.about(self, "About MEETC#TE", f"MEETC#TE {__version__}\n\nA fan-made character studio for Stardew Valley.\n\nStardew Valley is by ConcernedApe. MEETC#TE is unofficial and not affiliated with or endorsed by ConcernedApe.\n\nFree for personal, noncommercial use under the MEETC#TE Source-Available License 1.1. No game artwork is bundled; the in-game look is read from your own copy of the game.")

    def _disconnect_global_signals(self):
        for conn in self._global_connections:
            if conn:
                QObject.disconnect(conn)
        self._global_connections.clear()
        welcome = getattr(self, "welcome", None)
        if welcome is not None and isValid(welcome) and hasattr(welcome, "disconnect_signals"):
            welcome.disconnect_signals()

    def closeEvent(self, event):
        if (not self._closing_after_download
                and not self._closing_after_designer
                and not self.confirm_discard()):
            event.ignore()
            return
        self._progress_timer.stop()
        self.autosave.timer.stop()
        self.gifts.cancel_wiki_download()
        if self.gifts.is_downloading_icons():
            self._closing_after_download = True
            self.setEnabled(False)
            self.statusBar().showMessage("Finishing the current icon download before closing…")
            event.ignore()
            return
        if self.designer.finish_then(self.close):
            self._closing_after_designer = True
            self.setEnabled(False)
            self.statusBar().showMessage("Finishing the AI designer's turn before closing…")
            event.ignore()
            return
        designer_setup.wait_for_checks()
        self._save_window_geometry()
        if hasattr(self, "story") and hasattr(self.story, "dispose"):
            self.story.dispose()
        self.project_history.detach()
        self._disconnect_global_signals()
        event.accept()
        self.world.reset_workspace()

    def _finish_icon_close(self):
        if self._closing_after_download:
            self.close()
