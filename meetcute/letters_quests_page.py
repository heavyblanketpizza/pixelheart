"""Mailbox Letters & Story Quests Studio (`LettersQuestsPage`).

Provides a two-tab desktop studio for authoring Stardew Valley 1.6.15 mailbox
letters (`Data/mail` + `Data/TriggerActions`) and story quests (`Data/Quests`)
with live hand-painted Stardew parchment letter and wooden journal card
previews, human-prose editing backed by ``meetcute_core.dialogue_codec``, and
responsive layouts verified at 636px, 758px, and 1068px.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any
import uuid

from PySide6.QtCore import QEvent, QPoint, QRect, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
    QTextCursor,
    QTextLayout,
    QTextOption,
)
from PySide6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QCompleter,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.anchors import StudioAnchor, parse_studio_anchor
from meetcute_core.custom_items import (
    CustomItem,
    CustomItemError,
    CustomRecipe,
    parse_custom_items,
    parse_custom_recipes,
    recipe_key_for,
    resolve_custom_item_path,
)
from meetcute_core.dialogue_codec import (
    FARMER_TOKEN,
    HEART_TOKEN,
    clean_story_snippet,
    decode_dialogue_for_editor,
    decode_mail_body,
    encode_dialogue_from_editor,
    encode_mail_body,
)
from meetcute_core.mail_quests import (
    MAIL_SEASONS,
    MailAttachment,
    MailLetter,
    MailTrigger,
    REACTION_REQUIRED_QUEST_TYPES,
    StoryQuest,
    mail_key_for,
    parse_mail_letters,
    parse_story_quests,
    quest_key_for,
    serialize_mail_letters,
    serialize_story_quests,
    validate_mail_and_quests,
)
from meetcute_core.projects import ProjectError, resolve_artwork
from meetcute_designer.context import WorkspaceContext

from .actor_picker import ActorSelector
from .craft_icons import sparkle_icon
from .dialogue_tools import DialogueBoxPreview, portrait_frames
from .events.icons import event_icon, event_icon_pixmap
from .location_picker import MapSelector
from .schedule_time import install_wheel_guard
from .skin import COLORS, display_font, ui_font
from .theme import heart_icon
from .widgets import button, label

__all__ = [
    "LettersQuestsPage",
    "MAIL_BACKGROUND_CHOICES",
    "MAIL_TEXT_COLOR_CHOICES",
    "MailLetterPreview",
    "QUEST_TYPE_CHOICES",
    "QuestCardPreview",
]

_VANILLA_ITEMS_FILE = Path(__file__).resolve().parent.parent / "meetcute_core" / "data" / "vanilla_items.json"
_SLUG_SAFE_RE = re.compile(r"[^A-Za-z0-9_]+")
_RAW_MAIL_FORBIDDEN_RE = re.compile(r"(%item\b.*?%%|\[#\]|\[(?:letterbg|textcolor)\b[^\]]*\])", re.IGNORECASE | re.DOTALL)
_GENDER_PREVIEW_RE = re.compile(r"\{([^{}/$\n]+?)\s*/\s*([^{}/$\n]+?)(?:\s*/\s*([^{}/$\n]+?))?\}")

# Authentic Stardew Valley 1.6 [letterbg 0..4] visual styles.
MAIL_BACKGROUND_CHOICES: tuple[tuple[int, str], ...] = (
    (0, "Classic parchment"),
    (1, "Sky / winter blue"),
    (2, "Dark wizard scroll"),
    (3, "Crimson festive"),
    (4, "Floral cream"),
)

_MAIL_BG_PALETTES: dict[int, dict[str, str]] = {
    0: {
        "name": "Classic parchment",
        "outer": "#6e3e1e",
        "mid": "#b87a3d",
        "lip": "#f2d699",
        "paper": "#f6e2b3",
        "inner_rule": "#cfb078",
        "corner": "#8a5228",
        "seal": "#b83b2d",
        "card_bg": "#edd49f",
        "card_border": "#9e6b38",
        "muted": "#6e5136",
        "suggested_ink": "black",
    },
    1: {
        "name": "Sky / winter blue",
        "outer": "#1b2c47",
        "mid": "#4a73ab",
        "lip": "#a8ccf0",
        "paper": "#284166",
        "inner_rule": "#5b85bf",
        "corner": "#9dc4eb",
        "seal": "#d49c3d",
        "card_bg": "#1f3454",
        "card_border": "#6892c7",
        "muted": "#c2d7f0",
        "suggested_ink": "white",
    },
    2: {
        "name": "Dark wizard scroll",
        "outer": "#231233",
        "mid": "#68428c",
        "lip": "#c7a3eb",
        "paper": "#37204d",
        "inner_rule": "#7f58a6",
        "corner": "#d9a94c",
        "seal": "#d4922a",
        "card_bg": "#2b173d",
        "card_border": "#926bba",
        "muted": "#d4c1e8",
        "suggested_ink": "white",
    },
    3: {
        "name": "Crimson festive",
        "outer": "#421115",
        "mid": "#9e3336",
        "lip": "#f0c878",
        "paper": "#6b1f24",
        "inner_rule": "#c78d3c",
        "corner": "#e8bf68",
        "seal": "#d9a441",
        "card_bg": "#54161a",
        "card_border": "#c9923e",
        "muted": "#f0d4c7",
        "suggested_ink": "white",
    },
    4: {
        "name": "Floral cream",
        "outer": "#7a4452",
        "mid": "#c97b89",
        "lip": "#f7d4db",
        "paper": "#fbf4e4",
        "inner_rule": "#d9a5ae",
        "corner": "#679460",
        "seal": "#c95d70",
        "card_bg": "#f3e7d4",
        "card_border": "#bf7e8a",
        "muted": "#755259",
        "suggested_ink": "black",
    },
}

# Exact 10 valid Stardew Valley 1.6.15 [textcolor] names.
MAIL_TEXT_COLOR_CHOICES: tuple[tuple[str, str, str], ...] = (
    ("black", "Classic ink (Black)", "#311f13"),
    ("blue", "Deep blue", "#1f4e8c"),
    ("red", "Crimson red", "#a82824"),
    ("purple", "Royal purple", "#6b328a"),
    ("white", "Parchment white", "#fffcf5"),
    ("orange", "Autumn orange", "#c25d15"),
    ("green", "Forest green", "#226634"),
    ("cyan", "Glacier cyan", "#17758a"),
    ("gray", "Slate gray", "#5c5854"),
    ("jojablue", "Joja blue", "#2869cc"),
)
_MAIL_INK_HEX: dict[str, str] = {key: hex_val for key, _, hex_val in MAIL_TEXT_COLOR_CHOICES}
_MAIL_INK_LABEL: dict[str, str] = {key: lbl for key, lbl, _ in MAIL_TEXT_COLOR_CHOICES}

MAIL_TRIGGER_CHOICES: tuple[tuple[str, str], ...] = (
    ("hearts", "At friendship hearts"),
    ("event", "After a heart event"),
    ("season_day", "On a season & day"),
    ("manual", "Manual / sent from Heart Event"),
)

MAIL_RELATIONSHIP_CHOICES: tuple[tuple[str, str], ...] = (
    ("any", "Any relationship"),
    ("unmarried", "Unmarried"),
    ("dating", "Dating"),
    ("married", "Married"),
)

MAIL_ATTACHMENT_CHOICES: tuple[tuple[str, str], ...] = (
    ("none", "None (letter only)"),
    ("item", "Item gift"),
    ("cooking_recipe", "Unlock cooking recipe"),
    ("crafting_recipe", "Unlock crafting recipe"),
    ("money", "Gold"),
    ("quest", "Start a quest"),
)

# Valid 1.6.15 runtime quest types (NEVER broken 'Fishing').
QUEST_TYPE_CHOICES: tuple[tuple[str, str], ...] = (
    ("ItemDelivery", "Deliver an item"),
    ("Location", "Visit a place"),
    ("Basic", "Simple note / custom"),
    ("Social", "Talk to townsfolk"),
    ("ItemHarvest", "Harvest an item"),
    ("Crafting", "Craft an item"),
    ("Monster", "Slay monsters"),
    ("Building", "Build on farm"),
)
_EXTRA_LEGACY_QUEST_TYPES: dict[str, str] = {
    "LostItem": "Find a lost item",
    "SecretLostItem": "Secret lost item",
}
_QUEST_TYPE_LABELS: dict[str, str] = {
    **dict(QUEST_TYPE_CHOICES),
    **_EXTRA_LEGACY_QUEST_TYPES,
}

QUEST_START_MODE_CHOICES: tuple[tuple[str, str], ...] = (
    ("mail", "Sent by mailbox letter"),
    ("trigger", "Unlock at N hearts"),
    ("event", "From Heart Event"),
    ("manual", "Manual"),
)

_VANILLA_MONSTERS: tuple[str, ...] = (
    "Green Slime",
    "Frost Jelly",
    "Sludge",
    "Bat",
    "Skeleton",
    "Dust Sprite",
    "Bug",
    "Grub",
    "Rock Crab",
    "Ghost",
    "Shadow Brute",
    "Shadow Shaman",
    "Serpent",
    "Mummy",
    "Pepper Rex",
)

_VANILLA_BUILDINGS: tuple[str, ...] = (
    "Coop",
    "Barn",
    "Silo",
    "Well",
    "Mill",
    "Shed",
    "Fish Pond",
    "Shipping Bin",
    "Stable",
    "Slime Hutch",
)


@lru_cache(maxsize=1)
def _vanilla_items_list() -> tuple[tuple[str, str, str], ...]:
    """Return cached ``(id, name, category_name)`` tuples from bundled vanilla catalog."""
    try:
        raw = json.loads(_VANILLA_ITEMS_FILE.read_text(encoding="utf-8"))
        items = raw.get("items", []) if isinstance(raw, dict) else []
        out = [
            (str(rec["id"]), str(rec["name"]), str(rec.get("category_name", "") or ""))
            for rec in items
            if isinstance(rec, Mapping) and rec.get("id") and rec.get("name")
        ]
        out.sort(key=lambda entry: entry[1].casefold())
        return tuple(out)
    except (OSError, ValueError, KeyError):
        return (
            ("338", "Refined Quartz", "Minerals"),
            ("388", "Wood", "Resource"),
            ("390", "Stone", "Resource"),
            ("245", "Sugar", "Cooking"),
            ("60", "Emerald", "Minerals"),
            ("72", "Diamond", "Minerals"),
        )


def _derive_unique_slug(title: str, existing_slugs: set[str], fallback: str) -> str:
    raw = _SLUG_SAFE_RE.sub("_", (title or "").strip().lower()).strip("_")
    if not raw or not raw[0].isalpha():
        raw = f"{fallback}_{raw}" if raw else fallback
    base = raw[:42]
    candidate = base
    suffix = 2
    while candidate in existing_slugs:
        candidate = f"{base[:38]}_{suffix}"
        suffix += 1
    return candidate


def _relative_luminance(hex_color: str) -> float:
    color = QColor(hex_color)
    channels: list[float] = []
    for raw in (color.redF(), color.greenF(), color.blueF()):
        channels.append(raw / 12.92 if raw <= 0.03928 else ((raw + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast_ratio(hex_a: str, hex_b: str) -> float:
    la = _relative_luminance(hex_a)
    lb = _relative_luminance(hex_b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _swatch_icon(hex_color: str, size: int = 12) -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.fillRect(1, 1, size - 2, size - 2, QColor(hex_color))
    painter.setPen(QPen(QColor(COLORS["cedar_dark"]), 1))
    painter.drawRect(0, 0, size - 1, size - 1)
    painter.end()
    return QIcon(pix)


def _coin_pixmap(size: int = 16) -> QPixmap:
    """Crisp pixel Stardew gold coin without raw emojis."""
    rows = (
        "....oooooo....",
        "..ooYYYYYYoo..",
        ".oYYyyyyyyYYo.",
        ".oYyYyyyyyyYo.",
        "oYyyYyyyyyyyYo",
        "oYyyYyyyyyyyYo",
        "oYyyYyyyyyyyYo",
        "oYyyYyyyyyyyYo",
        "oYyyYyyyyyyyYo",
        "oYyyYyyyyyyyYo",
        ".oYyyyyyyyyYo.",
        ".oYYyyyyyyYYo.",
        "..ooYYYYYYoo..",
        "....oooooo....",
    )
    palette = {
        "o": QColor("#6e4312"),
        "Y": QColor("#fae39b"),
        "y": QColor("#d99a26"),
    }
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    cell = max(1, size // 14)
    ox = (size - 14 * cell) // 2
    oy = (size - 14 * cell) // 2
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    for y, row in enumerate(rows):
        for x, code in enumerate(row):
            col = palette.get(code)
            if col is not None:
                painter.fillRect(ox + x * cell, oy + y * cell, cell, cell, col)
    painter.end()
    return pix


class _WrapFlowLayout(QLayout):
    """Lightweight wrapping flow layout so chips and action rows never clip at 636px."""

    def __init__(self, parent=None, *, h_spacing: int = 6, v_spacing: int = 5):
        super().__init__(parent)
        self._items: list = []
        self._h_spacing = h_spacing
        self._v_spacing = v_spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize(0, 0)
        for item in self._items:
            w = item.widget()
            if w is not None and not w.isVisibleTo(self.parentWidget()):
                continue
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        lines: list[tuple[int, list[tuple[Any, int, QSize]]]] = []
        x = effective.x()
        line_items: list[tuple[Any, int, QSize]] = []
        line_height = 0
        for item in self._items:
            w = item.widget()
            if w is not None and not w.isVisibleTo(self.parentWidget()):
                continue
            hint = item.sizeHint()
            next_x = x + hint.width() + self._h_spacing
            if next_x - self._h_spacing > effective.right() + 1 and line_items:
                lines.append((line_height, line_items))
                x = effective.x()
                line_items = []
                line_height = 0
                next_x = x + hint.width() + self._h_spacing
            line_items.append((item, x, hint))
            x = next_x
            line_height = max(line_height, hint.height())
        if line_items:
            lines.append((line_height, line_items))

        y = effective.y()
        for row_idx, (lh, entries) in enumerate(lines):
            if row_idx > 0:
                y += self._v_spacing
            if not test_only:
                for item, ix, hint in entries:
                    iy = y + max(0, (lh - hint.height()) // 2)
                    item.setGeometry(QRect(QPoint(ix, iy), hint))
            y += lh
        return y - rect.y() + margins.bottom()


class _SearchableItemPicker(QWidget):
    """Searchable picker combining custom signature items + vanilla Stardew items."""

    changed = Signal()

    def __init__(self, *, accessible_name: str = "Choose an item", parent: QWidget | None = None):
        super().__init__(parent)
        self._loading = False
        self._value = ""
        self._custom_items: tuple[CustomItem, ...] = ()
        self._project_root: Path | None = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.combo = QComboBox()
        self.combo.setEditable(True)
        self.combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.combo.setMinimumWidth(0)
        self.combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(6)
        self.combo.setMaxVisibleItems(14)
        self.combo.setAccessibleName(accessible_name)
        completer = self.combo.completer()
        if completer is not None:
            completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
            completer.setFilterMode(Qt.MatchFlag.MatchContains)
            completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        if self.combo.lineEdit() is not None:
            self.combo.lineEdit().setPlaceholderText("Search vanilla or signature items…")
            self.combo.lineEdit().installEventFilter(self)
        install_wheel_guard(self.combo)
        lay.addWidget(self.combo)
        self.combo.currentIndexChanged.connect(self._on_index_changed)
        if self.combo.lineEdit() is not None:
            self.combo.lineEdit().editingFinished.connect(self._commit_typed)
        self.set_custom_items((), project_root=None)

    def _custom_pixmap(self, item: CustomItem) -> QIcon:
        if self._project_root is not None and item.sprite_ref:
            try:
                path = resolve_custom_item_path(self._project_root, item.sprite_ref)
                if path is not None and path.is_file():
                    pix = QPixmap(str(path))
                    if not pix.isNull():
                        scaled = pix.scaled(16, 16, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
                        return QIcon(scaled)
            except CustomItemError:
                pass
        return event_icon("gift", 14)

    def set_custom_items(
        self,
        custom_items: Sequence[CustomItem],
        *,
        project_root: Path | None = None,
    ) -> None:
        self._custom_items = tuple(custom_items)
        self._project_root = project_root
        before = self._value
        self._loading = True
        try:
            with QSignalBlocker(self.combo):
                self.combo.clear()
                for ci in self._custom_items:
                    ref = f"custom:{ci.slug}" if ci.slug else ci.id
                    label_txt = f"{ci.display_name or ci.slug} (Signature item)"
                    self.combo.addItem(self._custom_pixmap(ci), label_txt, ref)
                for item_id, name, cat_name in _vanilla_items_list():
                    caption = f"{name} · {cat_name}" if cat_name else name
                    self.combo.addItem(caption, item_id)
        finally:
            self._loading = False
        self.set_value(before)

    def value(self) -> str:
        return self._value

    def display_label(self) -> str:
        idx = self.combo.currentIndex()
        if idx >= 0:
            raw = self.combo.itemText(idx)
            return raw.split(" · ", 1)[0].strip()
        return self._value

    def _canonicalize_existing_ref(self, item_ref: str) -> str:
        token = (item_ref or "").strip()
        if not token:
            return ""
        stripped = token[3:] if token.startswith("(O)") else token
        for ci in self._custom_items:
            candidates = {
                ci.id,
                ci.slug,
                f"custom:{ci.slug}",
                f"{{{{ModId}}}}_{ci.slug}",
                f"(O){{{{ModId}}}}_{ci.slug}",
            }
            if token in candidates or stripped in candidates:
                return f"custom:{ci.slug}" if ci.slug else ci.id
        if self.combo.findData(stripped) >= 0:
            return stripped
        return token

    def set_value(self, item_ref: str) -> None:
        self._loading = True
        try:
            canonical = self._canonicalize_existing_ref(item_ref)
            self._value = canonical
            with QSignalBlocker(self.combo):
                idx = self.combo.findData(canonical) if canonical else -1
                if idx < 0 and canonical:
                    self.combo.addItem(f"{canonical} (Custom / Mod ID)", canonical)
                    idx = self.combo.count() - 1
                self.combo.setCurrentIndex(idx)
                if idx >= 0:
                    self.combo.setEditText(self.combo.itemText(idx))
                else:
                    self.combo.setEditText("")
                if self.combo.lineEdit() is not None:
                    self.combo.lineEdit().setCursorPosition(0)
        finally:
            self._loading = False

    def _on_index_changed(self, index: int) -> None:
        if self._loading or index < 0:
            return
        chosen = str(self.combo.itemData(index) or "")
        if chosen != self._value:
            self._value = chosen
            self.changed.emit()

    def _commit_typed(self) -> None:
        if self._loading:
            return
        query = self.combo.currentText().strip().casefold()
        if not query:
            return
        for idx in range(self.combo.count()):
            data = str(self.combo.itemData(idx) or "")
            caption = self.combo.itemText(idx)
            short_name = caption.split(" · ", 1)[0].strip()
            if query in {data.casefold(), caption.casefold(), short_name.casefold()}:
                if idx != self.combo.currentIndex():
                    self.combo.setCurrentIndex(idx)
                return
        # Restore active label if partial search didn't match an item.
        idx = self.combo.currentIndex()
        with QSignalBlocker(self.combo):
            self.combo.setEditText(self.combo.itemText(idx) if idx >= 0 else "")

    def eventFilter(self, watched, event) -> bool:
        if watched is self.combo.lineEdit() and event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            idx = self.combo.currentIndex()
            self.combo.setEditText(self.combo.itemText(idx) if idx >= 0 else "")
            return True
        return super().eventFilter(watched, event)


class _LetterListDelegate(QStyledItemDelegate):
    """Crisp two-line letter card row with miniature parchment swatch."""

    def sizeHint(self, option, index) -> QSize:
        return QSize(164, 54)

    def paint(self, painter: QPainter, option, index) -> None:
        rect = option.rect.adjusted(2, 2, -2, -2)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        title = str(index.data(Qt.ItemDataRole.DisplayRole) or "Untitled letter")
        subtitle = str(index.data(Qt.ItemDataRole.UserRole + 1) or "")
        bg_idx = int(index.data(Qt.ItemDataRole.UserRole + 2) or 0)
        enabled = bool(index.data(Qt.ItemDataRole.UserRole + 3))
        pal = _MAIL_BG_PALETTES.get(bg_idx, _MAIL_BG_PALETTES[0])

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        bg = QColor(COLORS["selected"] if selected else (COLORS["hover"] if hovered else COLORS["paper"]))
        border = QColor(COLORS["cedar_dark"] if selected else COLORS["rule"])
        painter.fillRect(rect, bg)
        painter.setPen(QPen(border, 1.5 if selected else 1))
        painter.drawRect(rect.adjusted(0, 0, -1, -1))

        # Miniature parchment envelope swatch
        sw = QRect(rect.left() + 8, rect.top() + (rect.height() - 28) // 2, 24, 28)
        painter.fillRect(sw, QColor(pal["outer"]))
        painter.fillRect(sw.adjusted(2, 2, -2, -2), QColor(pal["paper"]))
        painter.fillRect(sw.left() + 4, sw.top() + 6, sw.width() - 8, 2, QColor(pal["inner_rule"]))
        painter.fillRect(sw.left() + 4, sw.top() + 11, sw.width() - 10, 2, QColor(pal["inner_rule"]))
        painter.fillRect(sw.center().x() - 2, sw.bottom() - 8, 5, 5, QColor(pal["seal"]))

        text_left = sw.right() + 9
        text_w = max(20, rect.right() - text_left - 8)

        title_font = ui_font(12, semibold=True)
        sub_font = ui_font(11)
        painter.setFont(title_font)
        painter.setPen(QColor(COLORS["text"] if enabled else COLORS["disabled"]))
        elided_title = QFontMetrics(title_font).elidedText(title, Qt.TextElideMode.ElideRight, text_w)
        painter.drawText(QRect(text_left, rect.top() + 7, text_w, 18), Qt.AlignmentFlag.AlignVCenter, elided_title)

        painter.setFont(sub_font)
        painter.setPen(QColor(COLORS["muted"] if enabled else COLORS["disabled"]))
        elided_sub = QFontMetrics(sub_font).elidedText(subtitle, Qt.TextElideMode.ElideRight, text_w)
        painter.drawText(QRect(text_left, rect.top() + 27, text_w, 18), Qt.AlignmentFlag.AlignVCenter, elided_sub)
        painter.restore()


class _QuestListDelegate(QStyledItemDelegate):
    """Crisp two-line quest card row with Stardew journal book emblem."""

    def sizeHint(self, option, index) -> QSize:
        return QSize(164, 54)

    def paint(self, painter: QPainter, option, index) -> None:
        rect = option.rect.adjusted(2, 2, -2, -2)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        title = str(index.data(Qt.ItemDataRole.DisplayRole) or "Untitled quest")
        subtitle = str(index.data(Qt.ItemDataRole.UserRole + 1) or "")
        enabled = bool(index.data(Qt.ItemDataRole.UserRole + 2))
        has_error = bool(index.data(Qt.ItemDataRole.UserRole + 3))

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        bg = QColor(COLORS["selected"] if selected else (COLORS["hover"] if hovered else COLORS["paper"]))
        border = QColor(COLORS["danger"] if has_error else (COLORS["cedar_dark"] if selected else COLORS["rule"]))
        painter.fillRect(rect, bg)
        painter.setPen(QPen(border, 1.5 if selected else 1))
        painter.drawRect(rect.adjusted(0, 0, -1, -1))

        # Journal emblem tile
        tile = QRect(rect.left() + 8, rect.top() + (rect.height() - 26) // 2, 26, 26)
        painter.fillRect(tile, QColor(COLORS["gold_soft"]))
        painter.setPen(QPen(QColor(COLORS["gold_rule"]), 1))
        painter.drawRect(tile.adjusted(0, 0, -1, -1))
        ico = event_icon_pixmap("book", 16)
        painter.drawPixmap(tile.left() + 5, tile.top() + 5, ico)

        text_left = tile.right() + 9
        text_w = max(20, rect.right() - text_left - 8)

        title_font = ui_font(12, semibold=True)
        sub_font = ui_font(11)
        painter.setFont(title_font)
        painter.setPen(QColor(COLORS["text"] if enabled else COLORS["disabled"]))
        elided_title = QFontMetrics(title_font).elidedText(title, Qt.TextElideMode.ElideRight, text_w)
        painter.drawText(QRect(text_left, rect.top() + 7, text_w, 18), Qt.AlignmentFlag.AlignVCenter, elided_title)

        painter.setFont(sub_font)
        painter.setPen(QColor(COLORS["danger"] if has_error else (COLORS["muted"] if enabled else COLORS["disabled"])))
        elided_sub = QFontMetrics(sub_font).elidedText(subtitle, Qt.TextElideMode.ElideRight, text_w)
        painter.drawText(QRect(text_left, rect.top() + 27, text_w, 18), Qt.AlignmentFlag.AlignVCenter, elided_sub)
        painter.restore()


def _layout_elided_lines(
    text: str,
    font: QFont,
    max_width: int,
    max_height: int,
) -> tuple[list[str], bool]:
    """Wrap ``text`` into whole visible lines that fit ``max_width x max_height``.

    Never emits partial-height overflow lines; when content overflows, elides
    the final visible line cleanly with ``…`` so ascenders/descenders never
    bleed outside the target box.
    """
    if not text or max_width <= 0 or max_height <= 0:
        return [], False
    fm = QFontMetrics(font)
    line_spacing = max(1, fm.lineSpacing())
    line_height = max(1, fm.height())
    if max_height < line_height:
        max_lines = 1
    else:
        max_lines = max(1, (max_height - line_height) // line_spacing + 1)

    option = QTextOption(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)

    all_lines: list[str] = []
    for paragraph in text.splitlines():
        if not paragraph:
            all_lines.append("")
            continue
        layout = QTextLayout(paragraph, font)
        layout.setTextOption(option)
        layout.beginLayout()
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(float(max_width))
            segment = paragraph[line.textStart() : line.textStart() + line.textLength()].rstrip()
            all_lines.append(segment)
        layout.endLayout()

    while all_lines and not all_lines[-1]:
        all_lines.pop()
    if not all_lines:
        return [], False
    if len(all_lines) <= max_lines:
        return all_lines, False

    visible = list(all_lines[:max_lines])
    while len(visible) > 1 and not visible[-1]:
        visible.pop()

    ellipsis = "\u2026"
    last = visible[-1].rstrip()
    if not last:
        visible[-1] = ellipsis
    elif not last.endswith(ellipsis):
        candidate = f"{last}{ellipsis}"
        if fm.horizontalAdvance(candidate) <= max_width:
            visible[-1] = candidate
        else:
            trimmed = last
            while trimmed and fm.horizontalAdvance(f"{trimmed.rstrip()}{ellipsis}") > max_width:
                trimmed = trimmed[:-1]
            visible[-1] = f"{trimmed.rstrip()}{ellipsis}" if trimmed.rstrip() else ellipsis
    return visible, True


def _draw_elided_wrapped_text(
    painter: QPainter,
    rect: QRect,
    font: QFont,
    color: QColor,
    text: str,
) -> tuple[list[str], bool]:
    """Paint wrapped whole lines clipped strictly inside ``rect``."""
    lines, truncated = _layout_elided_lines(text, font, rect.width(), rect.height())
    if not lines or rect.width() <= 0 or rect.height() <= 0:
        return lines, truncated
    fm = QFontMetrics(font)
    line_spacing = max(1, fm.lineSpacing())
    line_height = max(1, fm.height())
    painter.save()
    try:
        painter.setClipRect(rect)
        painter.setFont(font)
        painter.setPen(color)
        for idx, line_text in enumerate(lines):
            if not line_text:
                continue
            y = rect.top() + idx * line_spacing
            if y > rect.bottom():
                break
            painter.drawText(
                QRect(rect.left(), y, rect.width(), line_height),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                line_text,
            )
    finally:
        painter.restore()
    return lines, truncated


class MailLetterPreview(QWidget):
    """Live hand-painted Stardew Valley parchment mailbox letter preview."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._letter: MailLetter | None = None
        self._npc_name: str = "Villager"
        self._farmer_name: str = "Farmer"
        self._attachment_summary: str = ""
        self._attachment_badge_title: str = ""
        self._attachment_pixmap: QPixmap = QPixmap()
        self.setMinimumSize(240, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAccessibleName("Live Stardew parchment letter preview")

    def sizeHint(self) -> QSize:
        return QSize(360, 290)

    def set_letter(
        self,
        letter: MailLetter | None,
        *,
        npc_name: str = "Villager",
        farmer_name: str = "Farmer",
        attachment_badge_title: str = "",
        attachment_summary: str = "",
        attachment_pixmap: QPixmap | None = None,
    ) -> None:
        self._letter = letter
        self._npc_name = (npc_name or "Villager").strip() or "Villager"
        self._farmer_name = (farmer_name or "Farmer").strip() or "Farmer"
        self._attachment_badge_title = attachment_badge_title
        self._attachment_summary = attachment_summary
        self._attachment_pixmap = attachment_pixmap if attachment_pixmap is not None else QPixmap()
        self.update()

    def _resolved_body(self) -> str:
        if self._letter is None:
            return ""
        decoded = decode_mail_body(self._letter.body, strip_tags=True)
        decoded = decoded.replace(FARMER_TOKEN, self._farmer_name)
        decoded = _GENDER_PREVIEW_RE.sub(lambda m: m.group(1).strip(), decoded)
        return decoded

    def _has_attachment(self) -> bool:
        return bool(
            self._letter is not None
            and self._letter.attachment.kind != "none"
            and self._attachment_summary
        )

    def _layout_rects(self) -> tuple[QRect, QRect, QRect | None] | None:
        rect = self.rect().adjusted(2, 2, -2, -2)
        if rect.width() < 80 or rect.height() < 80:
            return None
        px = 2
        inner = QRect(rect.x() + 4 * px, rect.y() + 4 * px, rect.width() - 8 * px, rect.height() - 8 * px)
        inset = inner.adjusted(6, 6, -6, -6)
        content = inset.adjusted(12, 10, -12, -10)
        if content.width() < 40 or content.height() < 40:
            return None
        title_bottom = content.top() + 23
        div_y = title_bottom + 4
        body_top = div_y + 8
        has_attachment = self._has_attachment()
        card_h = 46 if has_attachment else 0
        card_gap = 10 if has_attachment else 0
        card_rect = (
            QRect(content.left(), content.bottom() - card_h, content.width(), card_h)
            if has_attachment
            else None
        )
        if card_rect is not None:
            body_h = max(0, card_rect.top() - card_gap - body_top)
        else:
            body_h = max(0, content.bottom() - body_top + 1)
        body_rect = QRect(content.left(), body_top, content.width(), body_h)
        return content, body_rect, card_rect

    def body_layout_metrics(self) -> tuple[list[str], bool, QRect, QRect | None]:
        """Return ``(visible_lines, truncated, body_rect, card_rect)`` for the current widget size."""
        rects = self._layout_rects()
        if rects is None:
            return [], False, QRect(), None
        _content, body_rect, card_rect = rects
        body_text = self._resolved_body()
        bg_idx = self._letter.background if self._letter is not None else 0
        pal = _MAIL_BG_PALETTES.get(bg_idx, _MAIL_BG_PALETTES[0])
        display_text = (
            body_text
            if body_text.strip()
            else f"Dear {self._farmer_name},\n\nWrite your letter message to see how it looks on {pal['name'].lower()} paper."
        )
        lines, truncated = _layout_elided_lines(display_text, ui_font(13), body_rect.width(), body_rect.height())
        return lines, truncated, body_rect, card_rect

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        try:
            self._paint_parchment(painter)
        finally:
            painter.end()

    def _paint_parchment(self, painter: QPainter) -> None:
        rect = self.rect().adjusted(2, 2, -2, -2)
        if rect.width() < 80 or rect.height() < 80:
            return
        bg_idx = self._letter.background if self._letter is not None else 0
        pal = _MAIL_BG_PALETTES.get(bg_idx, _MAIL_BG_PALETTES[0])
        ink_key = self._letter.text_color if self._letter is not None else "black"
        ink_color = QColor(_MAIL_INK_HEX.get(ink_key, _MAIL_INK_HEX["black"]))

        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)

        # Layered pixel-art parchment frame
        px = 2
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        painter.fillRect(x, y, w, h, QColor(pal["outer"]))
        painter.fillRect(x + px, y + px, w - 2 * px, h - 2 * px, QColor(pal["mid"]))
        painter.fillRect(x + px, y + px, w - 2 * px, px, QColor(pal["lip"]))
        painter.fillRect(x + px, y + px, px, h - 2 * px, QColor(pal["lip"]))
        painter.fillRect(x + 3 * px, y + 3 * px, w - 6 * px, h - 6 * px, QColor(pal["outer"]))
        inner = QRect(x + 4 * px, y + 4 * px, w - 8 * px, h - 8 * px)
        painter.fillRect(inner, QColor(pal["paper"]))

        # Inner filigree rule & corner flourishes
        inset = inner.adjusted(6, 6, -6, -6)
        painter.setPen(QPen(QColor(pal["inner_rule"]), 1))
        painter.drawRect(inset)
        corner_col = QColor(pal["corner"])
        for cx, cy in (
            (inset.left() + 3, inset.top() + 3),
            (inset.right() - 7, inset.top() + 3),
            (inset.left() + 3, inset.bottom() - 7),
            (inset.right() - 7, inset.bottom() - 7),
        ):
            painter.fillRect(cx, cy, 4, 4, corner_col)
            if bg_idx == 4:
                # Floral petal dots for floral cream parchment
                painter.fillRect(cx + 1, cy + 1, 2, 2, QColor("#f2b6c2"))

        content = inset.adjusted(12, 10, -12, -10)
        if content.width() < 40 or content.height() < 40:
            return

        # Wax seal stamp top-right
        seal_rect = QRect(content.right() - 24, content.top(), 22, 22)
        painter.fillRect(seal_rect.adjusted(2, 0, -2, 0), QColor(pal["seal"]))
        painter.fillRect(seal_rect.adjusted(0, 2, 0, -2), QColor(pal["seal"]))
        painter.fillRect(seal_rect.adjusted(4, 4, -4, -4), QColor(pal["lip"]))
        painter.fillRect(seal_rect.adjusted(6, 6, -6, -6), QColor(pal["seal"]))

        # Title header
        title_text = (self._letter.title.strip() if self._letter is not None else "") or f"Letter from {self._npc_name}"
        title_font = display_font(15, bold=True)
        painter.setFont(title_font)
        painter.setPen(ink_color)
        title_box = QRect(content.left(), content.top(), max(20, content.width() - 32), 24)
        elided_title = QFontMetrics(title_font).elidedText(title_text, Qt.TextElideMode.ElideRight, title_box.width())
        painter.drawText(title_box, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_title)

        # Header divider line
        div_y = title_box.bottom() + 4
        painter.fillRect(content.left(), div_y, content.width(), 1, QColor(pal["inner_rule"]))

        # Reserve space for bottom attachment seal card when present with >= 10px clearance.
        rects = self._layout_rects()
        if rects is None:
            return
        _content, body_rect, card_rect = rects

        body_text = self._resolved_body()
        body_font = ui_font(13)
        if body_text.strip():
            _draw_elided_wrapped_text(painter, body_rect, body_font, ink_color, body_text)
        else:
            _draw_elided_wrapped_text(
                painter,
                body_rect,
                body_font,
                QColor(pal["muted"]),
                f"Dear {self._farmer_name},\n\nWrite your letter message to see how it looks on {pal['name'].lower()} paper.",
            )

        # Bottom attachment seal card
        if card_rect is not None:
            painter.fillRect(card_rect, QColor(pal["card_bg"]))
            border_col = QColor(pal["card_border"])
            painter.fillRect(card_rect.left(), card_rect.top(), card_rect.width(), 2, border_col)
            painter.fillRect(card_rect.left(), card_rect.bottom() - 1, card_rect.width(), 2, border_col)
            painter.fillRect(card_rect.left(), card_rect.top(), 2, card_rect.height(), border_col)
            painter.fillRect(card_rect.right() - 1, card_rect.top(), 2, card_rect.height(), border_col)

            slot = QRect(card_rect.left() + 8, card_rect.top() + 7, 32, 32)
            painter.fillRect(slot, QColor(pal["paper"]))
            painter.setPen(QPen(QColor(pal["card_border"]), 1))
            painter.drawRect(slot.adjusted(0, 0, -1, -1))
            if not self._attachment_pixmap.isNull():
                scaled = self._attachment_pixmap.scaled(
                    24, 24, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation
                )
                painter.drawPixmap(
                    slot.left() + (slot.width() - scaled.width()) // 2,
                    slot.top() + (slot.height() - scaled.height()) // 2,
                    scaled,
                )

            tx = slot.right() + 10
            tw = max(20, card_rect.right() - tx - 8)
            eyebrow_font = ui_font(10, bold=True)
            val_font = ui_font(12, semibold=True)
            painter.setFont(eyebrow_font)
            painter.setPen(QColor(pal["muted"]))
            painter.drawText(
                QRect(tx, card_rect.top() + 6, tw, 14),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                QFontMetrics(eyebrow_font).elidedText(
                    (self._attachment_badge_title or "ENCLOSED").upper(),
                    Qt.TextElideMode.ElideRight,
                    tw,
                ),
            )
            painter.setFont(val_font)
            painter.setPen(ink_color)
            painter.drawText(
                QRect(tx, card_rect.top() + 21, tw, 18),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                QFontMetrics(val_font).elidedText(self._attachment_summary, Qt.TextElideMode.ElideRight, tw),
            )


class QuestCardPreview(QWidget):
    """Live hand-painted Stardew Valley wooden Journal Quest Card preview."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._quest: StoryQuest | None = None
        self._npc_name: str = "Villager"
        self._start_caption: str = ""
        self.setMinimumSize(240, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAccessibleName("Live Stardew journal quest card preview")

    def sizeHint(self) -> QSize:
        return QSize(360, 280)

    def set_quest(
        self,
        quest: StoryQuest | None,
        *,
        npc_name: str = "Villager",
        start_caption: str = "",
    ) -> None:
        self._quest = quest
        self._npc_name = (npc_name or "Villager").strip() or "Villager"
        self._start_caption = start_caption
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        try:
            self._paint_journal_card(painter)
        finally:
            painter.end()

    def _paint_journal_card(self, painter: QPainter) -> None:
        rect = self.rect().adjusted(2, 2, -2, -2)
        if rect.width() < 80 or rect.height() < 80:
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)

        # Authentic Stardew carved wooden Journal border
        px = 2
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        painter.fillRect(x, y, w, h, QColor(COLORS["wood_outer"]))
        painter.fillRect(x + px, y + px, w - 2 * px, h - 2 * px, QColor(COLORS["wood_mid"]))
        painter.fillRect(x + px, y + px, w - 2 * px, px, QColor(COLORS["wood_lip"]))
        painter.fillRect(x + px, y + px, px, h - 2 * px, QColor(COLORS["wood_lip"]))
        painter.fillRect(x + 3 * px, y + 3 * px, w - 6 * px, h - 6 * px, QColor(COLORS["wood_outer"]))
        inner = QRect(x + 4 * px, y + 4 * px, w - 8 * px, h - 8 * px)
        painter.fillRect(inner, QColor(COLORS["dialogue_paper"]))

        # Corner wooden pegs
        for rx, ry in (
            (x + 2 * px, y + 2 * px),
            (x + w - 3 * px, y + 2 * px),
            (x + 2 * px, y + h - 3 * px),
            (x + w - 3 * px, y + h - 3 * px),
        ):
            painter.fillRect(rx, ry, px, px, QColor("#8e4c21"))

        pad = inner.adjusted(12, 10, -12, -10)
        if pad.width() < 40 or pad.height() < 40:
            return

        # Journal Header Bar
        book_pix = event_icon_pixmap("book", 18)
        painter.drawPixmap(pad.left(), pad.top() + 2, book_pix)

        quest = self._quest
        title_txt = (quest.title.strip() if quest is not None else "") or "Untitled quest"
        qtype_txt = _QUEST_TYPE_LABELS.get(quest.quest_type, quest.quest_type) if quest is not None else "Deliver an item"

        # Top-right type pill
        pill_font = ui_font(10, bold=True)
        pill_w = min(pad.width() // 2, QFontMetrics(pill_font).horizontalAdvance(qtype_txt) + 14)
        pill_rect = QRect(pad.right() - pill_w, pad.top() + 1, pill_w, 20)
        painter.fillRect(pill_rect, QColor(COLORS["highlight"]))
        painter.setPen(QPen(QColor(COLORS["rule_strong"]), 1))
        painter.drawRect(pill_rect.adjusted(0, 0, -1, -1))
        painter.setFont(pill_font)
        painter.setPen(QColor(COLORS["muted"]))
        painter.drawText(
            pill_rect,
            Qt.AlignmentFlag.AlignCenter,
            QFontMetrics(pill_font).elidedText(qtype_txt, Qt.TextElideMode.ElideRight, pill_w - 6),
        )

        # Quest title
        title_font = display_font(16, bold=True)
        painter.setFont(title_font)
        painter.setPen(QColor(COLORS["text"]))
        title_x = pad.left() + 24
        title_w = max(20, pill_rect.left() - title_x - 8)
        painter.drawText(
            QRect(title_x, pad.top(), title_w, 24),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            QFontMetrics(title_font).elidedText(title_txt, Qt.TextElideMode.ElideRight, title_w),
        )

        # Journal divider
        div_y = pad.top() + 28
        painter.fillRect(pad.left(), div_y, pad.width(), 1, QColor(COLORS["rule"]))

        # Reserve bottom reward + optional reaction area
        reaction_clean = ""
        if quest is not None and quest.quest_type in REACTION_REQUIRED_QUEST_TYPES and quest.reaction_text.strip():
            reaction_clean = clean_story_snippet(quest.reaction_text, farmer_name="Farmer", max_len=90)
        footer_h = 34
        reaction_h = 24 if reaction_clean else 0
        obj_h = 44

        obj_top = pad.bottom() - footer_h - reaction_h - obj_h - 6
        desc_top = div_y + 8
        desc_h = max(0, obj_top - 8 - desc_top)
        desc_rect = QRect(pad.left(), desc_top, pad.width(), desc_h)

        desc_font = ui_font(12)
        desc_text = quest.description.strip() if quest is not None else ""
        if desc_text:
            _draw_elided_wrapped_text(painter, desc_rect, desc_font, QColor(COLORS["text"]), desc_text)
        else:
            _draw_elided_wrapped_text(
                painter,
                desc_rect,
                desc_font,
                QColor(COLORS["muted"]),
                "Describe the request players see when they open their Journal.",
            )

        # Golden Objective Banner
        obj_rect = QRect(pad.left(), obj_top, pad.width(), obj_h)
        painter.fillRect(obj_rect, QColor(COLORS["gold_soft"]))
        painter.fillRect(obj_rect.left(), obj_rect.top(), 4, obj_rect.height(), QColor(COLORS["gold"]))
        painter.setPen(QPen(QColor(COLORS["gold_rule"]), 1))
        painter.drawRect(obj_rect.adjusted(0, 0, -1, -1))

        obj_eyebrow = ui_font(10, bold=True)
        painter.setFont(obj_eyebrow)
        painter.setPen(QColor(COLORS["gold_ink"]))
        painter.drawText(
            QRect(obj_rect.left() + 10, obj_rect.top() + 4, obj_rect.width() - 16, 14),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "OBJECTIVE",
        )
        obj_text = (quest.objective.strip() if quest is not None else "") or "Write a clear one-line goal."
        obj_font = ui_font(12, semibold=True)
        painter.setFont(obj_font)
        painter.setPen(QColor(COLORS["text"]))
        painter.drawText(
            QRect(obj_rect.left() + 10, obj_rect.top() + 19, obj_rect.width() - 16, 20),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            QFontMetrics(obj_font).elidedText(obj_text, Qt.TextElideMode.ElideRight, obj_rect.width() - 16),
        )

        # Optional completion reaction preview line
        if reaction_clean:
            react_y = obj_rect.bottom() + 4
            react_font = ui_font(11)
            painter.setFont(react_font)
            painter.setPen(QColor(COLORS["muted"]))
            line = f'{self._npc_name}: "{reaction_clean}"'
            painter.drawText(
                QRect(pad.left(), react_y, pad.width(), 20),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                QFontMetrics(react_font).elidedText(line, Qt.TextElideMode.ElideRight, pad.width()),
            )

        # Bottom Reward Badge + Start/Cancel info
        reward_y = pad.bottom() - footer_h + 4
        reward_h = 28
        gold_amt = quest.money_reward if quest is not None else 0
        reward_label = f"Reward: {gold_amt:,}g" if gold_amt > 0 else "Reward: Story progress"
        reward_font = ui_font(12, semibold=True)
        reward_w = min(pad.width(), QFontMetrics(reward_font).horizontalAdvance(reward_label) + 34)
        reward_rect = QRect(pad.left(), reward_y, reward_w, reward_h)
        painter.fillRect(reward_rect, QColor(COLORS["success_soft"] if gold_amt > 0 else COLORS["highlight"]))
        painter.setPen(QPen(QColor(COLORS["success_rule"] if gold_amt > 0 else COLORS["rule"]), 1))
        painter.drawRect(reward_rect.adjusted(0, 0, -1, -1))
        coin = _coin_pixmap(16)
        painter.drawPixmap(reward_rect.left() + 7, reward_rect.top() + 6, coin)
        painter.setFont(reward_font)
        painter.setPen(QColor(COLORS["success"] if gold_amt > 0 else COLORS["muted"]))
        painter.drawText(
            QRect(reward_rect.left() + 27, reward_rect.top(), reward_rect.width() - 32, reward_rect.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            reward_label,
        )

        meta_x = reward_rect.right() + 8
        meta_w = pad.right() - meta_x
        if meta_w > 40:
            meta_bits: list[str] = []
            if self._start_caption:
                meta_bits.append(self._start_caption)
            if quest is not None and not quest.can_be_cancelled:
                meta_bits.append("Cannot cancel")
            meta_font = ui_font(11)
            painter.setFont(meta_font)
            painter.setPen(QColor(COLORS["muted"]))
            painter.drawText(
                QRect(meta_x, reward_y, meta_w, reward_h),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                QFontMetrics(meta_font).elidedText(" · ".join(meta_bits), Qt.TextElideMode.ElideRight, meta_w),
            )


class LettersQuestsPage(QWidget):
    """Unified Mailbox Letters & Story Quests desktop studio."""

    changed = Signal()
    contextChanged = Signal()
    openDesignerRequested = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAccessibleName("Letters and quests studio")
        self._loading: bool = False
        self._document: dict[str, Any] = {}
        self._character: dict[str, Any] = {}
        self._project_file: Path | None = None
        self._project_root: Path | None = None
        self._game_root: Path | None = None
        self._portrait_frames: list[QPixmap] = []

        self._letters: list[MailLetter] = []
        self._quests: list[StoryQuest] = []
        self._custom_items: tuple[CustomItem, ...] = ()
        self._custom_recipes: tuple[CustomRecipe, ...] = ()
        self._events_catalog: list[tuple[str, str]] = []  # (event_id, display_label)

        self._selected_mail_id: str = ""
        self._selected_quest_id: str = ""
        self._mail_slug_manual: set[str] = set()
        self._quest_slug_manual: set[str] = set()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("lettersQuestsTabs")
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self._build_mail_tab(), "Mailbox letters")
        self.tabs.addTab(self._build_quests_tab(), "Quests")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.tabs, 1)

        self._apply_responsive_layout()

    # ------------------------------------------------------------------
    # Tab 1: Mailbox letters UI
    # ------------------------------------------------------------------
    def _build_mail_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(8)

        # Full-width top action bar (zero clipping at 636px)
        top_bar = QWidget()
        top_flow = _WrapFlowLayout(top_bar, h_spacing=6, v_spacing=4)
        self.new_letter_btn = button("+ New letter", self.add_new_letter, "primary")
        self.new_letter_btn.setAccessibleName("Add a new mailbox letter")
        self.duplicate_letter_btn = button("Duplicate", self.duplicate_selected_letter)
        self.delete_letter_btn = button("Delete", self.delete_selected_letter, "danger")
        self.mail_ask_ai_btn = button("Ask AI", self._ask_ai_mail, "quiet")
        self.mail_ask_ai_btn.setIcon(sparkle_icon(14))
        self.mail_ask_ai_btn.setToolTip("Open AI Designer to draft or polish mailbox letters.")
        self.mail_summary_label = label("No letters yet", "hint")
        top_flow.addWidget(self.new_letter_btn)
        top_flow.addWidget(self.duplicate_letter_btn)
        top_flow.addWidget(self.delete_letter_btn)
        top_flow.addWidget(self.mail_ask_ai_btn)
        top_flow.addWidget(self.mail_summary_label)
        lay.addWidget(top_bar)

        self.mail_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.mail_splitter.setChildrenCollapsible(False)

        # Left slim list
        left = QWidget()
        left.setMinimumWidth(168)
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 4, 0)
        left_lay.setSpacing(6)
        self.mail_list = QListWidget()
        self.mail_list.setItemDelegate(_LetterListDelegate(self.mail_list))
        self.mail_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.mail_list.setAccessibleName("Mailbox letters list")
        self.mail_list.currentRowChanged.connect(self._on_mail_row_changed)
        left_lay.addWidget(self.mail_list, 1)
        self.mail_splitter.addWidget(left)

        # Right detail stack (empty card vs editor+preview desk)
        self.mail_right_stack = QStackedWidget()
        self.mail_right_stack.setMinimumWidth(0)
        self.mail_right_stack.addWidget(self._build_empty_mail_state())
        self.mail_right_stack.addWidget(self._build_mail_desk())
        self.mail_splitter.addWidget(self.mail_right_stack)
        self.mail_splitter.setStretchFactor(0, 0)
        self.mail_splitter.setStretchFactor(1, 1)
        lay.addWidget(self.mail_splitter, 1)
        return page

    def _build_empty_mail_state(self) -> QWidget:
        box = QFrame()
        box.setObjectName("card")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(10)
        lay.addWidget(label("No mailbox letters yet", "sectionTitle"))
        lay.addWidget(
            label(
                "Send handwritten letters when friendship grows, after a Heart Event, or on a special day. "
                "Attach a signature gift, cooking or crafting recipe, gold, or a story quest.",
                "muted",
                True,
            )
        )
        lay.addStretch(1)
        return box

    def _build_mail_desk(self) -> QWidget:
        desk = QWidget()
        desk.setMinimumWidth(0)
        self.mail_desk_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom, desk)
        self.mail_desk_layout.setContentsMargins(4, 0, 0, 0)
        self.mail_desk_layout.setSpacing(10)

        # Form scroll pane
        self.mail_scroll = QScrollArea()
        self.mail_scroll.setWidgetResizable(True)
        self.mail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.mail_scroll.setFrameShape(QFrame.Shape.NoFrame)

        form_host = QWidget()
        form_host.setMinimumWidth(0)
        self.mail_form_layout = QVBoxLayout(form_host)
        self.mail_form_layout.setContentsMargins(0, 0, 6, 8)
        self.mail_form_layout.setSpacing(10)

        # Stacked preview slot (populated when narrow; moved right when wide)
        self.mail_preview_holder = QFrame()
        self.mail_preview_holder.setObjectName("card")
        preview_lay = QVBoxLayout(self.mail_preview_holder)
        preview_lay.setContentsMargins(12, 10, 12, 12)
        preview_lay.setSpacing(6)
        preview_hdr = QWidget()
        preview_hdr_flow = _WrapFlowLayout(preview_hdr, h_spacing=8, v_spacing=2)
        preview_hdr_flow.addWidget(label("LIVE PARCHMENT PREVIEW", "eyebrow"))
        self.mail_preview_style_tag = label("Classic parchment", "hint")
        preview_hdr_flow.addWidget(self.mail_preview_style_tag)
        preview_lay.addWidget(preview_hdr)
        self.mail_preview = MailLetterPreview()
        self.mail_preview.setMinimumHeight(250)
        self.mail_preview.setMaximumHeight(360)
        preview_lay.addWidget(self.mail_preview)

        # Card A: Title, Parchment & Ink
        id_card = QFrame()
        id_card.setObjectName("card")
        id_lay = QVBoxLayout(id_card)
        id_lay.setContentsMargins(12, 10, 12, 10)
        id_lay.setSpacing(8)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        title_col.addWidget(label("Letter title (Collections tab)", "fieldLabel"))
        self.mail_title_edit = QLineEdit()
        self.mail_title_edit.setMinimumWidth(0)
        self.mail_title_edit.setPlaceholderText("e.g. Steeping Silverleaf Tea")
        self.mail_title_edit.setAccessibleName("Mailbox letter title")
        self.mail_title_edit.textChanged.connect(self._on_mail_title_changed)
        title_col.addWidget(self.mail_title_edit)
        title_row.addLayout(title_col, 1)

        self.mail_enabled_check = QCheckBox("Enabled")
        self.mail_enabled_check.setChecked(True)
        self.mail_enabled_check.toggled.connect(self._on_mail_field_changed)
        title_row.addWidget(self.mail_enabled_check, 0, Qt.AlignmentFlag.AlignBottom)
        id_lay.addLayout(title_row)

        # Subtle collapsible slug row
        slug_bar = QHBoxLayout()
        slug_bar.setSpacing(6)
        self.mail_slug_toggle = QToolButton()
        self.mail_slug_toggle.setObjectName("painterToggle")
        self.mail_slug_toggle.setCheckable(True)
        self.mail_slug_toggle.setText("Mail ID")
        self.mail_slug_toggle.toggled.connect(self._toggle_mail_slug_editor)
        self.mail_slug_summary = label("", "hint")
        slug_bar.addWidget(self.mail_slug_toggle)
        slug_bar.addWidget(self.mail_slug_summary, 1)
        id_lay.addLayout(slug_bar)

        self.mail_slug_edit = QLineEdit()
        self.mail_slug_edit.setMinimumWidth(0)
        self.mail_slug_edit.setPlaceholderText("Internal letter slug (letters, digits, underscores)")
        self.mail_slug_edit.setAccessibleName("Mailbox letter slug")
        self.mail_slug_edit.textEdited.connect(self._on_mail_slug_edited)
        self.mail_slug_edit.setVisible(False)
        id_lay.addWidget(self.mail_slug_edit)

        # Paper & ink grid
        look_grid = QGridLayout()
        look_grid.setContentsMargins(0, 2, 0, 0)
        look_grid.setHorizontalSpacing(10)
        look_grid.setVerticalSpacing(4)
        look_grid.addWidget(label("Parchment background", "fieldLabel"), 0, 0)
        look_grid.addWidget(label("Ink color", "fieldLabel"), 0, 1)

        self.mail_bg_combo = QComboBox()
        self.mail_bg_combo.setMinimumWidth(0)
        self.mail_bg_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mail_bg_combo.setMinimumContentsLength(6)
        self.mail_bg_combo.setAccessibleName("Letter parchment background")
        for bg_id, bg_name in MAIL_BACKGROUND_CHOICES:
            pal = _MAIL_BG_PALETTES[bg_id]
            self.mail_bg_combo.addItem(_swatch_icon(pal["paper"]), bg_name, bg_id)
        install_wheel_guard(self.mail_bg_combo)
        self.mail_bg_combo.currentIndexChanged.connect(self._on_mail_field_changed)
        look_grid.addWidget(self.mail_bg_combo, 1, 0)

        self.mail_color_combo = QComboBox()
        self.mail_color_combo.setMinimumWidth(0)
        self.mail_color_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mail_color_combo.setMinimumContentsLength(6)
        self.mail_color_combo.setAccessibleName("Letter ink color")
        for color_key, color_name, color_hex in MAIL_TEXT_COLOR_CHOICES:
            self.mail_color_combo.addItem(_swatch_icon(color_hex), color_name, color_key)
        install_wheel_guard(self.mail_color_combo)
        self.mail_color_combo.currentIndexChanged.connect(self._on_mail_field_changed)
        look_grid.addWidget(self.mail_color_combo, 1, 1)
        look_grid.setColumnStretch(0, 1)
        look_grid.setColumnStretch(1, 1)
        id_lay.addLayout(look_grid)

        # Low-contrast warning row
        self.mail_contrast_bar = QFrame()
        self.mail_contrast_bar.setObjectName("card")
        self.mail_contrast_bar.setProperty("tone", "warning")
        contrast_lay = QHBoxLayout(self.mail_contrast_bar)
        contrast_lay.setContentsMargins(10, 6, 10, 6)
        contrast_lay.setSpacing(8)
        self.mail_contrast_label = label("", "hint", True)
        self.mail_contrast_fix_btn = button("Switch ink", self._apply_suggested_mail_ink)
        contrast_lay.addWidget(self.mail_contrast_label, 1)
        contrast_lay.addWidget(self.mail_contrast_fix_btn)
        self.mail_contrast_bar.setVisible(False)
        id_lay.addWidget(self.mail_contrast_bar)

        self.mail_form_layout.addWidget(id_card)

        # Card B: Letter Body
        body_card = QFrame()
        body_card.setObjectName("card")
        body_lay = QVBoxLayout(body_card)
        body_lay.setContentsMargins(12, 10, 12, 10)
        body_lay.setSpacing(6)
        body_lay.addWidget(label("Letter message", "fieldLabel"))

        self.mail_body_edit = QPlainTextEdit()
        self.mail_body_edit.setMinimumWidth(0)
        self.mail_body_edit.setMinimumHeight(112)
        self.mail_body_edit.setMaximumHeight(180)
        self.mail_body_edit.setPlaceholderText(
            "Dear {Farmer},\n\nWrite in plain English — line breaks are converted for Stardew automatically."
        )
        self.mail_body_edit.setAccessibleName("Mailbox letter message")
        self.mail_body_edit.textChanged.connect(self._on_mail_field_changed)
        body_lay.addWidget(self.mail_body_edit)

        chip_bar = QWidget()
        chip_flow = _WrapFlowLayout(chip_bar, h_spacing=6, v_spacing=4)
        self.mail_chip_farmer = QToolButton()
        self.mail_chip_farmer.setObjectName("painterToggle")
        self.mail_chip_farmer.setText("{Farmer}")
        self.mail_chip_farmer.setToolTip("Insert the player's name")
        self.mail_chip_farmer.clicked.connect(lambda: self._insert_mail_token(FARMER_TOKEN))

        self.mail_chip_heart = QToolButton()
        self.mail_chip_heart.setObjectName("painterToggle")
        self.mail_chip_heart.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.mail_chip_heart.setIcon(heart_icon(14))
        self.mail_chip_heart.setIconSize(QSize(14, 14))
        self.mail_chip_heart.setText("Heart")
        self.mail_chip_heart.setToolTip("Insert a Stardew heart glyph")
        self.mail_chip_heart.clicked.connect(lambda: self._insert_mail_token(HEART_TOKEN))

        self.mail_chip_gendered = QToolButton()
        self.mail_chip_gendered.setObjectName("painterToggle")
        self.mail_chip_gendered.setText("Gendered")
        self.mail_chip_gendered.setToolTip("Insert a male / female wording choice")
        self.mail_chip_gendered.clicked.connect(self._insert_mail_gendered)

        chip_flow.addWidget(self.mail_chip_farmer)
        chip_flow.addWidget(self.mail_chip_heart)
        chip_flow.addWidget(self.mail_chip_gendered)
        body_lay.addWidget(chip_bar)

        self.mail_raw_guard_bar = QFrame()
        self.mail_raw_guard_bar.setObjectName("card")
        self.mail_raw_guard_bar.setProperty("tone", "error")
        guard_lay = QHBoxLayout(self.mail_raw_guard_bar)
        guard_lay.setContentsMargins(10, 6, 10, 6)
        guard_lay.setSpacing(8)
        self.mail_raw_guard_label = label(
            "Use the structured background, ink, title, and attachment fields instead of raw mail tags.",
            "hint",
            True,
        )
        self.mail_raw_fix_btn = button("Clean tags", self._strip_raw_mail_tags)
        guard_lay.addWidget(self.mail_raw_guard_label, 1)
        guard_lay.addWidget(self.mail_raw_fix_btn)
        self.mail_raw_guard_bar.setVisible(False)
        body_lay.addWidget(self.mail_raw_guard_bar)

        self.mail_form_layout.addWidget(body_card)

        # Card C: Delivery Trigger
        trig_card = QFrame()
        trig_card.setObjectName("card")
        trig_lay = QVBoxLayout(trig_card)
        trig_lay.setContentsMargins(12, 10, 12, 10)
        trig_lay.setSpacing(8)
        trig_lay.addWidget(label("When this letter arrives", "fieldLabel"))

        self.mail_trigger_combo = QComboBox()
        self.mail_trigger_combo.setMinimumWidth(0)
        self.mail_trigger_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mail_trigger_combo.setMinimumContentsLength(6)
        self.mail_trigger_combo.setAccessibleName("Letter delivery trigger")
        for trig_key, trig_label in MAIL_TRIGGER_CHOICES:
            self.mail_trigger_combo.addItem(trig_label, trig_key)
        install_wheel_guard(self.mail_trigger_combo)
        self.mail_trigger_combo.currentIndexChanged.connect(self._on_mail_trigger_kind_changed)
        trig_lay.addWidget(self.mail_trigger_combo)

        self.mail_trigger_stack = QStackedWidget()
        self.mail_trigger_stack.setMinimumWidth(0)

        # 0: Hearts
        w_hearts = QWidget()
        h_lay = QHBoxLayout(w_hearts)
        h_lay.setContentsMargins(0, 0, 0, 0)
        h_lay.setSpacing(8)
        h_lay.addWidget(label("Hearts required:", "hint"))
        self.mail_hearts_spin = QSpinBox()
        self.mail_hearts_spin.setRange(0, 14)
        self.mail_hearts_spin.setSuffix(" hearts")
        self.mail_hearts_spin.setAccessibleName("Friendship hearts required")
        install_wheel_guard(self.mail_hearts_spin)
        self.mail_hearts_spin.valueChanged.connect(self._on_mail_field_changed)
        h_lay.addWidget(self.mail_hearts_spin)
        h_lay.addStretch(1)
        self.mail_trigger_stack.addWidget(w_hearts)

        # 1: After a heart event
        w_event = QWidget()
        e_lay = QVBoxLayout(w_event)
        e_lay.setContentsMargins(0, 0, 0, 0)
        e_lay.setSpacing(4)
        self.mail_event_combo = QComboBox()
        self.mail_event_combo.setMinimumWidth(0)
        self.mail_event_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mail_event_combo.setMinimumContentsLength(6)
        self.mail_event_combo.setAccessibleName("Heart event required")
        install_wheel_guard(self.mail_event_combo)
        self.mail_event_combo.currentIndexChanged.connect(self._on_mail_field_changed)
        e_lay.addWidget(self.mail_event_combo)
        self.mail_trigger_stack.addWidget(w_event)

        # 2: Season & day
        w_season = QWidget()
        s_flow = _WrapFlowLayout(w_season, h_spacing=6, v_spacing=4)
        self.mail_season_combo = QComboBox()
        self.mail_season_combo.setMinimumWidth(0)
        self.mail_season_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mail_season_combo.setMinimumContentsLength(6)
        self.mail_season_combo.setAccessibleName("Delivery season")
        for season in MAIL_SEASONS:
            self.mail_season_combo.addItem(season.capitalize(), season)
        install_wheel_guard(self.mail_season_combo)
        self.mail_season_combo.currentIndexChanged.connect(self._on_mail_field_changed)
        self.mail_day_spin = QSpinBox()
        self.mail_day_spin.setRange(1, 28)
        self.mail_day_spin.setPrefix("Day ")
        self.mail_day_spin.setAccessibleName("Delivery day of month")
        install_wheel_guard(self.mail_day_spin)
        self.mail_day_spin.valueChanged.connect(self._on_mail_field_changed)
        self.mail_year_spin = QSpinBox()
        self.mail_year_spin.setRange(1, 10)
        self.mail_year_spin.setPrefix("Year ")
        self.mail_year_spin.setSuffix("+")
        self.mail_year_spin.setAccessibleName("Minimum year")
        install_wheel_guard(self.mail_year_spin)
        self.mail_year_spin.valueChanged.connect(self._on_mail_field_changed)
        s_flow.addWidget(self.mail_season_combo)
        s_flow.addWidget(self.mail_day_spin)
        s_flow.addWidget(self.mail_year_spin)
        self.mail_trigger_stack.addWidget(w_season)

        # 3: Manual
        w_manual = QWidget()
        m_lay = QVBoxLayout(w_manual)
        m_lay.setContentsMargins(0, 0, 0, 0)
        m_lay.addWidget(
            label(
                "No automatic trigger is added. Send this letter from a Heart Event's Ending step.",
                "hint",
                True,
            )
        )
        self.mail_trigger_stack.addWidget(w_manual)

        trig_lay.addWidget(self.mail_trigger_stack)

        # Relationship filter + Arrive same morning toggle
        trig_opts = QWidget()
        trig_opts_flow = _WrapFlowLayout(trig_opts, h_spacing=10, v_spacing=4)
        self.mail_rel_combo = QComboBox()
        self.mail_rel_combo.setMinimumWidth(0)
        self.mail_rel_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mail_rel_combo.setMinimumContentsLength(6)
        self.mail_rel_combo.setAccessibleName("Relationship filter")
        for rkey, rlabel in MAIL_RELATIONSHIP_CHOICES:
            self.mail_rel_combo.addItem(rlabel, rkey)
        install_wheel_guard(self.mail_rel_combo)
        self.mail_rel_combo.currentIndexChanged.connect(self._on_mail_field_changed)
        self.mail_same_day_check = QCheckBox("Arrive same morning")
        self.mail_same_day_check.setToolTip(
            "Checked: arrives immediately that morning. Unchecked: arrives the next morning (standard Stardew timing)."
        )
        self.mail_same_day_check.toggled.connect(self._on_mail_field_changed)
        trig_opts_flow.addWidget(self.mail_rel_combo)
        trig_opts_flow.addWidget(self.mail_same_day_check)
        trig_lay.addWidget(trig_opts)

        self.mail_form_layout.addWidget(trig_card)

        # Card D: Single Structured Attachment
        att_card = QFrame()
        att_card.setObjectName("card")
        att_lay = QVBoxLayout(att_card)
        att_lay.setContentsMargins(12, 10, 12, 10)
        att_lay.setSpacing(8)
        att_lay.addWidget(label("Attachment (Stardew allows 1 per letter)", "fieldLabel"))

        self.mail_att_kind_combo = QComboBox()
        self.mail_att_kind_combo.setMinimumWidth(0)
        self.mail_att_kind_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mail_att_kind_combo.setMinimumContentsLength(6)
        self.mail_att_kind_combo.setAccessibleName("Letter attachment type")
        for akey, alabel in MAIL_ATTACHMENT_CHOICES:
            self.mail_att_kind_combo.addItem(alabel, akey)
        install_wheel_guard(self.mail_att_kind_combo)
        self.mail_att_kind_combo.currentIndexChanged.connect(self._on_mail_attachment_kind_changed)
        att_lay.addWidget(self.mail_att_kind_combo)

        self.mail_att_stack = QStackedWidget()
        self.mail_att_stack.setMinimumWidth(0)

        # 0: None
        att_none = QWidget()
        att_none_lay = QVBoxLayout(att_none)
        att_none_lay.setContentsMargins(0, 0, 0, 0)
        att_none_lay.addWidget(label("No item, recipe, gold, or quest enclosed.", "hint", True))
        self.mail_att_stack.addWidget(att_none)

        # 1: Item gift
        att_item = QWidget()
        ai_lay = QHBoxLayout(att_item)
        ai_lay.setContentsMargins(0, 0, 0, 0)
        ai_lay.setSpacing(8)
        self.mail_att_item_picker = _SearchableItemPicker(accessible_name="Enclosed item")
        self.mail_att_item_picker.changed.connect(self._on_mail_field_changed)
        self.mail_att_count_spin = QSpinBox()
        self.mail_att_count_spin.setRange(1, 999)
        self.mail_att_count_spin.setPrefix("x")
        self.mail_att_count_spin.setAccessibleName("Enclosed item count")
        install_wheel_guard(self.mail_att_count_spin)
        self.mail_att_count_spin.valueChanged.connect(self._on_mail_field_changed)
        ai_lay.addWidget(self.mail_att_item_picker, 1)
        ai_lay.addWidget(self.mail_att_count_spin)
        self.mail_att_stack.addWidget(att_item)

        # 2: Cooking recipe
        att_cook = QWidget()
        ac_lay = QVBoxLayout(att_cook)
        ac_lay.setContentsMargins(0, 0, 0, 0)
        ac_lay.setSpacing(4)
        self.mail_att_cook_combo = QComboBox()
        self.mail_att_cook_combo.setMinimumWidth(0)
        self.mail_att_cook_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mail_att_cook_combo.setMinimumContentsLength(6)
        self.mail_att_cook_combo.setAccessibleName("Cooking recipe to unlock")
        install_wheel_guard(self.mail_att_cook_combo)
        self.mail_att_cook_combo.currentIndexChanged.connect(self._on_mail_field_changed)
        ac_lay.addWidget(self.mail_att_cook_combo)
        self.mail_att_cook_hint = label("", "hint", True)
        ac_lay.addWidget(self.mail_att_cook_hint)
        self.mail_att_stack.addWidget(att_cook)

        # 3: Crafting recipe
        att_craft = QWidget()
        acr_lay = QVBoxLayout(att_craft)
        acr_lay.setContentsMargins(0, 0, 0, 0)
        acr_lay.setSpacing(4)
        self.mail_att_craft_combo = QComboBox()
        self.mail_att_craft_combo.setMinimumWidth(0)
        self.mail_att_craft_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mail_att_craft_combo.setMinimumContentsLength(6)
        self.mail_att_craft_combo.setAccessibleName("Crafting recipe to unlock")
        install_wheel_guard(self.mail_att_craft_combo)
        self.mail_att_craft_combo.currentIndexChanged.connect(self._on_mail_field_changed)
        acr_lay.addWidget(self.mail_att_craft_combo)
        self.mail_att_craft_hint = label("", "hint", True)
        acr_lay.addWidget(self.mail_att_craft_hint)
        self.mail_att_stack.addWidget(att_craft)

        # 4: Gold
        att_gold = QWidget()
        ag_lay = QHBoxLayout(att_gold)
        ag_lay.setContentsMargins(0, 0, 0, 0)
        ag_lay.setSpacing(8)
        ag_lay.addWidget(label("Gold:", "hint"))
        self.mail_att_money_spin = QSpinBox()
        self.mail_att_money_spin.setRange(1, 100000)
        self.mail_att_money_spin.setValue(250)
        self.mail_att_money_spin.setSuffix(" g")
        self.mail_att_money_spin.setAccessibleName("Gold enclosed")
        install_wheel_guard(self.mail_att_money_spin)
        self.mail_att_money_spin.valueChanged.connect(self._on_mail_field_changed)
        ag_lay.addWidget(self.mail_att_money_spin)
        ag_lay.addStretch(1)
        self.mail_att_stack.addWidget(att_gold)

        # 5: Start a quest
        att_quest = QWidget()
        aq_lay = QVBoxLayout(att_quest)
        aq_lay.setContentsMargins(0, 0, 0, 0)
        aq_lay.setSpacing(6)
        self.mail_att_quest_combo = QComboBox()
        self.mail_att_quest_combo.setMinimumWidth(0)
        self.mail_att_quest_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mail_att_quest_combo.setMinimumContentsLength(6)
        self.mail_att_quest_combo.setAccessibleName("Quest started by letter")
        install_wheel_guard(self.mail_att_quest_combo)
        self.mail_att_quest_combo.currentIndexChanged.connect(self._on_mail_field_changed)
        aq_lay.addWidget(self.mail_att_quest_combo)
        self.mail_att_immediate_quest = QCheckBox("Add directly to journal")
        self.mail_att_immediate_quest.setToolTip(
            "Skips the Accept button and adds the quest straight to the player's journal."
        )
        self.mail_att_immediate_quest.toggled.connect(self._on_mail_field_changed)
        aq_lay.addWidget(self.mail_att_immediate_quest)
        self.mail_att_stack.addWidget(att_quest)

        # 6: Conversation topic (preserved when authored via AI/JSON)
        att_topic = QWidget()
        at_lay = QHBoxLayout(att_topic)
        at_lay.setContentsMargins(0, 0, 0, 0)
        at_lay.setSpacing(8)
        self.mail_att_topic_edit = QLineEdit()
        self.mail_att_topic_edit.setMinimumWidth(0)
        self.mail_att_topic_edit.setPlaceholderText("Topic ID (no spaces)")
        self.mail_att_topic_edit.textChanged.connect(self._on_mail_field_changed)
        self.mail_att_topic_days = QSpinBox()
        self.mail_att_topic_days.setRange(1, 28)
        self.mail_att_topic_days.setSuffix(" days")
        install_wheel_guard(self.mail_att_topic_days)
        self.mail_att_topic_days.valueChanged.connect(self._on_mail_field_changed)
        at_lay.addWidget(self.mail_att_topic_edit, 1)
        at_lay.addWidget(self.mail_att_topic_days)
        self.mail_att_stack.addWidget(att_topic)

        att_lay.addWidget(self.mail_att_stack)
        self.mail_form_layout.addWidget(att_card)
        self.mail_form_layout.addStretch(1)

        self.mail_scroll.setWidget(form_host)
        self.mail_desk_layout.addWidget(self.mail_scroll, 1)
        self.mail_form_layout.insertWidget(0, self.mail_preview_holder)
        self._mail_preview_in_scroll = True
        return desk

    # ------------------------------------------------------------------
    # Tab 2: Quests UI
    # ------------------------------------------------------------------
    def _build_quests_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(8)

        top_bar = QWidget()
        top_flow = _WrapFlowLayout(top_bar, h_spacing=6, v_spacing=4)
        self.new_quest_btn = button("+ New quest", self.add_new_quest, "primary")
        self.new_quest_btn.setAccessibleName("Add a new story quest")
        self.delete_quest_btn = button("Delete", self.delete_selected_quest, "danger")
        self.quest_ask_ai_btn = button("Ask AI", self._ask_ai_quests, "quiet")
        self.quest_ask_ai_btn.setIcon(sparkle_icon(14))
        self.quest_ask_ai_btn.setToolTip("Open AI Designer to plan or polish story quests.")
        self.quest_summary_label = label("No quests yet", "hint")
        top_flow.addWidget(self.new_quest_btn)
        top_flow.addWidget(self.delete_quest_btn)
        top_flow.addWidget(self.quest_ask_ai_btn)
        top_flow.addWidget(self.quest_summary_label)
        lay.addWidget(top_bar)

        self.quest_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.quest_splitter.setChildrenCollapsible(False)

        left = QWidget()
        left.setMinimumWidth(168)
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 4, 0)
        left_lay.setSpacing(6)
        self.quest_list = QListWidget()
        self.quest_list.setItemDelegate(_QuestListDelegate(self.quest_list))
        self.quest_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.quest_list.setAccessibleName("Story quests list")
        self.quest_list.currentRowChanged.connect(self._on_quest_row_changed)
        left_lay.addWidget(self.quest_list, 1)
        self.quest_splitter.addWidget(left)

        self.quest_right_stack = QStackedWidget()
        self.quest_right_stack.setMinimumWidth(0)
        self.quest_right_stack.addWidget(self._build_empty_quest_state())
        self.quest_right_stack.addWidget(self._build_quest_desk())
        self.quest_splitter.addWidget(self.quest_right_stack)
        self.quest_splitter.setStretchFactor(0, 0)
        self.quest_splitter.setStretchFactor(1, 1)
        lay.addWidget(self.quest_splitter, 1)
        return page

    def _build_empty_quest_state(self) -> QWidget:
        box = QFrame()
        box.setObjectName("card")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(10)
        lay.addWidget(label("No story quests yet", "sectionTitle"))
        lay.addWidget(
            label(
                "Create personal item deliveries, place visits, crafting goals, or story milestones. "
                "Pair a quest with a mailbox letter or unlock it directly at a friendship milestone.",
                "muted",
                True,
            )
        )
        lay.addStretch(1)
        return box

    def _build_quest_desk(self) -> QWidget:
        desk = QWidget()
        desk.setMinimumWidth(0)
        self.quest_desk_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom, desk)
        self.quest_desk_layout.setContentsMargins(4, 0, 0, 0)
        self.quest_desk_layout.setSpacing(10)

        self.quest_scroll = QScrollArea()
        self.quest_scroll.setWidgetResizable(True)
        self.quest_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.quest_scroll.setFrameShape(QFrame.Shape.NoFrame)

        form_host = QWidget()
        form_host.setMinimumWidth(0)
        self.quest_form_layout = QVBoxLayout(form_host)
        self.quest_form_layout.setContentsMargins(0, 0, 6, 8)
        self.quest_form_layout.setSpacing(10)

        # Live Journal Card Preview holder
        self.quest_preview_holder = QFrame()
        self.quest_preview_holder.setObjectName("card")
        qprev_lay = QVBoxLayout(self.quest_preview_holder)
        qprev_lay.setContentsMargins(12, 10, 12, 12)
        qprev_lay.setSpacing(6)
        qprev_lay.addWidget(label("LIVE JOURNAL CARD PREVIEW", "eyebrow"))
        self.quest_preview = QuestCardPreview()
        self.quest_preview.setMinimumHeight(230)
        self.quest_preview.setMaximumHeight(320)
        qprev_lay.addWidget(self.quest_preview)

        # Slash warning banner
        self.quest_slash_bar = QFrame()
        self.quest_slash_bar.setObjectName("card")
        self.quest_slash_bar.setProperty("tone", "error")
        slash_lay = QHBoxLayout(self.quest_slash_bar)
        slash_lay.setContentsMargins(10, 6, 10, 6)
        slash_lay.setSpacing(8)
        self.quest_slash_label = label(
            "Stardew uses '/' to separate quest fields, so '/' cannot appear in quest text.",
            "hint",
            True,
        )
        self.quest_slash_fix_btn = button("Auto-fix '/'", self._autofix_quest_slashes)
        slash_lay.addWidget(self.quest_slash_label, 1)
        slash_lay.addWidget(self.quest_slash_fix_btn)
        self.quest_slash_bar.setVisible(False)
        self.quest_form_layout.addWidget(self.quest_slash_bar)

        # Card 1: Core Quest Info
        q_card = QFrame()
        q_card.setObjectName("card")
        qlay = QVBoxLayout(q_card)
        qlay.setContentsMargins(14, 12, 14, 12)
        qlay.setSpacing(8)

        qt_row = QHBoxLayout()
        qt_row.setSpacing(8)
        qt_col = QVBoxLayout()
        qt_col.setSpacing(3)
        qt_col.addWidget(label("Quest title", "fieldLabel"))
        self.quest_title_edit = QLineEdit()
        self.quest_title_edit.setMinimumWidth(0)
        self.quest_title_edit.setPlaceholderText("e.g. Polishing the Brass Compass")
        self.quest_title_edit.setAccessibleName("Quest title")
        self.quest_title_edit.textChanged.connect(self._on_quest_title_changed)
        qt_col.addWidget(self.quest_title_edit)
        qt_row.addLayout(qt_col, 1)

        self.quest_enabled_check = QCheckBox("Enabled")
        self.quest_enabled_check.setChecked(True)
        self.quest_enabled_check.toggled.connect(self._on_quest_field_changed)
        qt_row.addWidget(self.quest_enabled_check, 0, Qt.AlignmentFlag.AlignBottom)
        qlay.addLayout(qt_row)

        # Subtle collapsible quest slug
        qslug_bar = QHBoxLayout()
        qslug_bar.setSpacing(6)
        self.quest_slug_toggle = QToolButton()
        self.quest_slug_toggle.setObjectName("painterToggle")
        self.quest_slug_toggle.setCheckable(True)
        self.quest_slug_toggle.setText("Quest ID")
        self.quest_slug_toggle.toggled.connect(self._toggle_quest_slug_editor)
        self.quest_slug_summary = label("", "hint")
        qslug_bar.addWidget(self.quest_slug_toggle)
        qslug_bar.addWidget(self.quest_slug_summary, 1)
        qlay.addLayout(qslug_bar)

        self.quest_slug_edit = QLineEdit()
        self.quest_slug_edit.setMinimumWidth(0)
        self.quest_slug_edit.setPlaceholderText("Internal quest slug (letters, digits, underscores)")
        self.quest_slug_edit.setAccessibleName("Story quest slug")
        self.quest_slug_edit.textEdited.connect(self._on_quest_slug_edited)
        self.quest_slug_edit.setVisible(False)
        qlay.addWidget(self.quest_slug_edit)

        qlay.addWidget(label("Quest type", "fieldLabel"))
        self.quest_type_combo = QComboBox()
        self.quest_type_combo.setMinimumWidth(0)
        self.quest_type_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.quest_type_combo.setMinimumContentsLength(6)
        self.quest_type_combo.setAccessibleName("Quest type")
        for qt_key, qt_label in QUEST_TYPE_CHOICES:
            self.quest_type_combo.addItem(qt_label, qt_key)
        install_wheel_guard(self.quest_type_combo)
        self.quest_type_combo.currentIndexChanged.connect(self._on_quest_type_changed)
        qlay.addWidget(self.quest_type_combo)

        qlay.addWidget(label("Journal description", "fieldLabel"))
        self.quest_desc_edit = QPlainTextEdit()
        self.quest_desc_edit.setMinimumWidth(0)
        self.quest_desc_edit.setMinimumHeight(74)
        self.quest_desc_edit.setMaximumHeight(120)
        self.quest_desc_edit.setPlaceholderText("Explain why the character needs help.")
        self.quest_desc_edit.setAccessibleName("Quest description")
        self.quest_desc_edit.textChanged.connect(self._on_quest_field_changed)
        qlay.addWidget(self.quest_desc_edit)

        qlay.addWidget(label("Short objective line", "fieldLabel"))
        self.quest_objective_edit = QLineEdit()
        self.quest_objective_edit.setMinimumWidth(0)
        self.quest_objective_edit.setPlaceholderText("e.g. Bring 1 Refined Quartz to Maren.")
        self.quest_objective_edit.setAccessibleName("Quest objective")
        self.quest_objective_edit.textChanged.connect(self._on_quest_field_changed)
        qlay.addWidget(self.quest_objective_edit)

        self.quest_form_layout.addWidget(q_card)

        # Card 2: Target Details (dynamically shown per quest type)
        self.quest_target_card = QFrame()
        self.quest_target_card.setObjectName("card")
        t_lay = QVBoxLayout(self.quest_target_card)
        t_lay.setContentsMargins(14, 12, 14, 12)
        t_lay.setSpacing(8)
        t_lay.addWidget(label("Quest target", "fieldLabel"))

        self.quest_npc_row = QWidget()
        npc_l = QVBoxLayout(self.quest_npc_row)
        npc_l.setContentsMargins(0, 0, 0, 0)
        npc_l.setSpacing(3)
        npc_l.addWidget(label("Target character", "hint"))
        self.quest_npc_picker = ActorSelector(default="$npc")
        self.quest_npc_picker.combo.setMinimumWidth(0)
        install_wheel_guard(self.quest_npc_picker.combo)
        self.quest_npc_picker.changed.connect(self._on_quest_field_changed)
        npc_l.addWidget(self.quest_npc_picker)
        t_lay.addWidget(self.quest_npc_row)

        self.quest_item_row = QWidget()
        item_l = QHBoxLayout(self.quest_item_row)
        item_l.setContentsMargins(0, 0, 0, 0)
        item_l.setSpacing(8)
        self.quest_item_picker = _SearchableItemPicker(accessible_name="Target item")
        self.quest_item_picker.changed.connect(self._on_quest_field_changed)
        self.quest_count_spin = QSpinBox()
        self.quest_count_spin.setRange(1, 99)
        self.quest_count_spin.setPrefix("Qty ")
        self.quest_count_spin.setAccessibleName("Target count")
        install_wheel_guard(self.quest_count_spin)
        self.quest_count_spin.valueChanged.connect(self._on_quest_field_changed)
        item_l.addWidget(self.quest_item_picker, 1)
        item_l.addWidget(self.quest_count_spin)
        t_lay.addWidget(self.quest_item_row)

        self.quest_location_row = QWidget()
        loc_l = QVBoxLayout(self.quest_location_row)
        loc_l.setContentsMargins(0, 0, 0, 0)
        loc_l.setSpacing(3)
        loc_l.addWidget(label("Target place", "hint"))
        self.quest_location_picker = MapSelector(default="Town", compact=True)
        self.quest_location_picker.combo.setMinimumWidth(0)
        install_wheel_guard(self.quest_location_picker.combo)
        self.quest_location_picker.changed.connect(self._on_quest_field_changed)
        loc_l.addWidget(self.quest_location_picker)
        t_lay.addWidget(self.quest_location_row)

        self.quest_monster_row = QWidget()
        mon_l = QHBoxLayout(self.quest_monster_row)
        mon_l.setContentsMargins(0, 0, 0, 0)
        mon_l.setSpacing(8)
        self.quest_monster_combo = QComboBox()
        self.quest_monster_combo.setEditable(True)
        self.quest_monster_combo.setMinimumWidth(0)
        self.quest_monster_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.quest_monster_combo.setAccessibleName("Target monster")
        for monster in _VANILLA_MONSTERS:
            self.quest_monster_combo.addItem(monster, monster)
        install_wheel_guard(self.quest_monster_combo)
        self.quest_monster_combo.currentTextChanged.connect(self._on_quest_field_changed)
        mon_l.addWidget(self.quest_monster_combo, 1)
        t_lay.addWidget(self.quest_monster_row)

        self.quest_building_row = QWidget()
        bld_l = QVBoxLayout(self.quest_building_row)
        bld_l.setContentsMargins(0, 0, 0, 0)
        bld_l.setSpacing(3)
        bld_l.addWidget(label("Farm building", "hint"))
        self.quest_building_combo = QComboBox()
        self.quest_building_combo.setEditable(True)
        self.quest_building_combo.setMinimumWidth(0)
        self.quest_building_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.quest_building_combo.setAccessibleName("Target farm building")
        for bld in _VANILLA_BUILDINGS:
            self.quest_building_combo.addItem(bld, bld)
        install_wheel_guard(self.quest_building_combo)
        self.quest_building_combo.currentTextChanged.connect(self._on_quest_field_changed)
        bld_l.addWidget(self.quest_building_combo)
        t_lay.addWidget(self.quest_building_row)

        self.quest_basic_hint = label(
            "Tracked directly in the player's journal without a specific item or map target.",
            "hint",
            True,
        )
        t_lay.addWidget(self.quest_basic_hint)
        self.quest_form_layout.addWidget(self.quest_target_card)

        # Card 3: Mandatory Completion Reaction (shown for ItemDelivery / LostItem / SecretLostItem)
        self.quest_reaction_card = QFrame()
        self.quest_reaction_card.setObjectName("card")
        r_lay = QVBoxLayout(self.quest_reaction_card)
        r_lay.setContentsMargins(14, 12, 14, 12)
        r_lay.setSpacing(6)
        r_hdr = QHBoxLayout()
        r_hdr.setSpacing(6)
        r_hdr.addWidget(label("Completion reaction (required)", "fieldLabel"))
        r_hdr.addStretch(1)
        self.quest_reaction_badge = label("Required", "badge")
        r_hdr.addWidget(self.quest_reaction_badge)
        r_lay.addLayout(r_hdr)
        r_lay.addWidget(
            label(
                "Spoken when the player hands in the requested item. Plain text — do not use '/'.",
                "hint",
                True,
            )
        )
        self.quest_reaction_edit = QPlainTextEdit()
        self.quest_reaction_edit.setMinimumWidth(0)
        self.quest_reaction_edit.setMinimumHeight(72)
        self.quest_reaction_edit.setMaximumHeight(115)
        self.quest_reaction_edit.setPlaceholderText("Thank you, {Farmer}! This is exactly what I needed.")
        self.quest_reaction_edit.setAccessibleName("Quest completion reaction")
        self.quest_reaction_edit.textChanged.connect(self._on_quest_field_changed)
        r_lay.addWidget(self.quest_reaction_edit)

        r_chips = QWidget()
        r_flow = _WrapFlowLayout(r_chips, h_spacing=6, v_spacing=4)
        self.quest_chip_farmer = QToolButton()
        self.quest_chip_farmer.setObjectName("painterToggle")
        self.quest_chip_farmer.setText("{Farmer}")
        self.quest_chip_farmer.clicked.connect(lambda: self._insert_quest_reaction_token(FARMER_TOKEN))
        self.quest_chip_heart = QToolButton()
        self.quest_chip_heart.setObjectName("painterToggle")
        self.quest_chip_heart.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.quest_chip_heart.setIcon(heart_icon(14))
        self.quest_chip_heart.setIconSize(QSize(14, 14))
        self.quest_chip_heart.setText("Heart")
        self.quest_chip_heart.clicked.connect(lambda: self._insert_quest_reaction_token(HEART_TOKEN))
        self.quest_chip_gendered = QToolButton()
        self.quest_chip_gendered.setObjectName("painterToggle")
        self.quest_chip_gendered.setText("Gendered")
        self.quest_chip_gendered.clicked.connect(self._insert_quest_reaction_gendered)
        r_flow.addWidget(self.quest_chip_farmer)
        r_flow.addWidget(self.quest_chip_heart)
        r_flow.addWidget(self.quest_chip_gendered)
        r_lay.addWidget(r_chips)

        self.quest_reaction_preview = DialogueBoxPreview()
        self.quest_reaction_preview.note.hide()
        r_lay.addWidget(self.quest_reaction_preview)
        self.quest_form_layout.addWidget(self.quest_reaction_card)

        # Card 4: Reward & How It Starts
        rw_card = QFrame()
        rw_card.setObjectName("card")
        rw_lay = QVBoxLayout(rw_card)
        rw_lay.setContentsMargins(14, 12, 14, 12)
        rw_lay.setSpacing(8)
        rw_lay.addWidget(label("Reward & start condition", "fieldLabel"))

        rw_row = QWidget()
        rw_flow = _WrapFlowLayout(rw_row, h_spacing=10, v_spacing=6)
        self.quest_gold_spin = QSpinBox()
        self.quest_gold_spin.setRange(0, 100000)
        self.quest_gold_spin.setPrefix("Gold: ")
        self.quest_gold_spin.setSuffix(" g")
        self.quest_gold_spin.setAccessibleName("Quest gold reward")
        install_wheel_guard(self.quest_gold_spin)
        self.quest_gold_spin.valueChanged.connect(self._on_quest_field_changed)
        self.quest_cancel_check = QCheckBox("Player can cancel quest")
        self.quest_cancel_check.setChecked(True)
        self.quest_cancel_check.toggled.connect(self._on_quest_field_changed)
        rw_flow.addWidget(self.quest_gold_spin)
        rw_flow.addWidget(self.quest_cancel_check)
        rw_lay.addWidget(rw_row)

        rw_lay.addWidget(label("How this quest starts", "hint"))
        self.quest_start_combo = QComboBox()
        self.quest_start_combo.setMinimumWidth(0)
        self.quest_start_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.quest_start_combo.setMinimumContentsLength(6)
        self.quest_start_combo.setAccessibleName("How this quest starts")
        for sm_key, sm_label in QUEST_START_MODE_CHOICES:
            self.quest_start_combo.addItem(sm_label, sm_key)
        install_wheel_guard(self.quest_start_combo)
        self.quest_start_combo.currentIndexChanged.connect(self._on_quest_start_mode_changed)
        rw_lay.addWidget(self.quest_start_combo)

        self.quest_start_stack = QStackedWidget()
        self.quest_start_stack.setMinimumWidth(0)

        # 0: Sent by mailbox letter
        st_mail = QWidget()
        stm_lay = QVBoxLayout(st_mail)
        stm_lay.setContentsMargins(0, 0, 0, 0)
        stm_lay.setSpacing(6)
        self.quest_mail_link_label = label("", "hint", True)
        self.quest_mail_link_btn = button("Create starting letter", self._open_or_create_letter_for_quest)
        stm_lay.addWidget(self.quest_mail_link_label)
        stm_lay.addWidget(self.quest_mail_link_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.quest_start_stack.addWidget(st_mail)

        # 1: Unlock at N hearts
        st_hearts = QWidget()
        sth_lay = QHBoxLayout(st_hearts)
        sth_lay.setContentsMargins(0, 0, 0, 0)
        sth_lay.setSpacing(8)
        sth_lay.addWidget(label("Unlock at:", "hint"))
        self.quest_hearts_spin = QSpinBox()
        self.quest_hearts_spin.setRange(0, 14)
        self.quest_hearts_spin.setSuffix(" hearts")
        self.quest_hearts_spin.setAccessibleName("Quest unlock hearts")
        install_wheel_guard(self.quest_hearts_spin)
        self.quest_hearts_spin.valueChanged.connect(self._on_quest_field_changed)
        sth_lay.addWidget(self.quest_hearts_spin)
        sth_lay.addStretch(1)
        self.quest_start_stack.addWidget(st_hearts)

        # 2: From Heart Event
        st_event = QWidget()
        ste_lay = QVBoxLayout(st_event)
        ste_lay.setContentsMargins(0, 0, 0, 0)
        ste_lay.setSpacing(4)
        self.quest_event_combo = QComboBox()
        self.quest_event_combo.setMinimumWidth(0)
        self.quest_event_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.quest_event_combo.setAccessibleName("Heart event starting this quest")
        install_wheel_guard(self.quest_event_combo)
        self.quest_event_combo.currentIndexChanged.connect(self._on_quest_field_changed)
        ste_lay.addWidget(self.quest_event_combo)
        self.quest_start_stack.addWidget(st_event)

        # 3: Manual
        st_manual = QWidget()
        stman_lay = QVBoxLayout(st_manual)
        stman_lay.setContentsMargins(0, 0, 0, 0)
        stman_lay.addWidget(label("Started manually via a custom trigger or script.", "hint", True))
        self.quest_start_stack.addWidget(st_manual)

        rw_lay.addWidget(self.quest_start_stack)

        # Follow-up quest chain
        next_row = QHBoxLayout()
        next_row.setSpacing(8)
        next_row.addWidget(label("Follow-up quest:", "hint"))
        self.quest_next_combo = QComboBox()
        self.quest_next_combo.setMinimumWidth(0)
        self.quest_next_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.quest_next_combo.setAccessibleName("Follow-up quest")
        install_wheel_guard(self.quest_next_combo)
        self.quest_next_combo.currentIndexChanged.connect(self._on_quest_field_changed)
        next_row.addWidget(self.quest_next_combo, 1)
        rw_lay.addLayout(next_row)

        self.quest_form_layout.addWidget(rw_card)
        self.quest_form_layout.addStretch(1)

        self.quest_scroll.setWidget(form_host)
        self.quest_desk_layout.addWidget(self.quest_scroll, 1)
        self.quest_form_layout.insertWidget(0, self.quest_preview_holder)
        self._quest_preview_in_scroll = True
        return desk

    # ------------------------------------------------------------------
    # Responsive geometry (636px / 758px / 1068px)
    # ------------------------------------------------------------------
    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_responsive_layout()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_responsive_layout()

    def _apply_responsive_layout(self) -> None:
        w = max(self.width(), 600)
        if w < 700:
            left_w = 178
        elif w < 960:
            left_w = 206
        else:
            left_w = 228
        right_w = max(360, w - left_w - 14)

        self.mail_splitter.setSizes([left_w, right_w])
        self.quest_splitter.setSizes([left_w, right_w])

        # Wide desk (>= 740px right pane, i.e., ~980px+ window): side-by-side editor + live preview
        want_side_by_side = right_w >= 740
        self._place_mail_preview(side_by_side=want_side_by_side)
        self._place_quest_preview(side_by_side=want_side_by_side)

    def _place_mail_preview(self, *, side_by_side: bool) -> None:
        if side_by_side and self._mail_preview_in_scroll:
            self.mail_form_layout.removeWidget(self.mail_preview_holder)
            self.mail_desk_layout.setDirection(QBoxLayout.Direction.LeftToRight)
            self.mail_preview_holder.setMinimumWidth(300)
            self.mail_preview_holder.setMaximumWidth(420)
            self.mail_desk_layout.addWidget(self.mail_preview_holder, 0, Qt.AlignmentFlag.AlignTop)
            self.mail_desk_layout.setStretchFactor(self.mail_scroll, 56)
            self.mail_desk_layout.setStretchFactor(self.mail_preview_holder, 44)
            self._mail_preview_in_scroll = False
        elif not side_by_side and not self._mail_preview_in_scroll:
            self.mail_desk_layout.removeWidget(self.mail_preview_holder)
            self.mail_desk_layout.setDirection(QBoxLayout.Direction.TopToBottom)
            self.mail_preview_holder.setMinimumWidth(0)
            self.mail_preview_holder.setMaximumWidth(16777215)
            self.mail_form_layout.insertWidget(0, self.mail_preview_holder)
            self._mail_preview_in_scroll = True

    def _place_quest_preview(self, *, side_by_side: bool) -> None:
        if side_by_side and self._quest_preview_in_scroll:
            self.quest_form_layout.removeWidget(self.quest_preview_holder)
            self.quest_desk_layout.setDirection(QBoxLayout.Direction.LeftToRight)
            self.quest_preview_holder.setMinimumWidth(300)
            self.quest_preview_holder.setMaximumWidth(420)
            self.quest_desk_layout.addWidget(self.quest_preview_holder, 0, Qt.AlignmentFlag.AlignTop)
            self.quest_desk_layout.setStretchFactor(self.quest_scroll, 56)
            self.quest_desk_layout.setStretchFactor(self.quest_preview_holder, 44)
            self._quest_preview_in_scroll = False
        elif not side_by_side and not self._quest_preview_in_scroll:
            self.quest_desk_layout.removeWidget(self.quest_preview_holder)
            self.quest_desk_layout.setDirection(QBoxLayout.Direction.TopToBottom)
            self.quest_preview_holder.setMinimumWidth(0)
            self.quest_preview_holder.setMaximumWidth(16777215)
            self.quest_form_layout.insertWidget(0, self.quest_preview_holder)
            self._quest_preview_in_scroll = True

    # ------------------------------------------------------------------
    # Document Bridge & Lifecycle API
    # ------------------------------------------------------------------
    def _npc_display_name(self) -> str:
        return str(self._character.get("name") or self._character.get("internal_name") or "Villager").strip() or "Villager"

    def _extract_events_catalog(self, character: Mapping[str, Any]) -> list[tuple[str, str]]:
        raw_events = character.get("events", ())
        catalog: list[tuple[str, str]] = []
        if not isinstance(raw_events, Sequence) or isinstance(raw_events, (str, bytes)):
            return catalog
        for ev in raw_events:
            if isinstance(ev, Mapping):
                ev_id = str(ev.get("id", "") or "").strip()
                ev_name = str(ev.get("name", "") or "").strip() or "Untitled event"
                hearts = ev.get("hearts")
            else:
                ev_id = str(getattr(ev, "id", "") or "").strip()
                ev_name = str(getattr(ev, "name", "") or "").strip() or "Untitled event"
                hearts = getattr(ev, "hearts", None)
            if not ev_id:
                continue
            caption = f"{ev_name} ({hearts} hearts)" if isinstance(hearts, int) and not isinstance(hearts, bool) else ev_name
            catalog.append((ev_id, caption))
        return catalog

    def load_document(
        self,
        document: Mapping[str, Any],
        *,
        project_file: str | Path | None = None,
        game_root: str | Path | None = None,
    ) -> None:
        """Load mailbox letters, story quests, events, and custom items/recipes silently."""
        self._loading = True
        try:
            self._document = document if isinstance(document, dict) else dict(document)
            char = self._document.get("character")
            if isinstance(char, dict):
                self._character = char
            else:
                self._character = self._document
            self._project_file = Path(project_file) if project_file is not None else None
            self._project_root = self._project_file.parent if self._project_file is not None else None
            self._game_root = Path(game_root) if game_root is not None else None

            self._letters = list(parse_mail_letters(self._character.get("mail")))
            self._quests = list(parse_story_quests(self._character.get("quests")))
            self._custom_items = parse_custom_items(self._character.get("custom_items"))
            self._custom_recipes = parse_custom_recipes(self._character.get("custom_recipes"))
            self._events_catalog = self._extract_events_catalog(self._character)

            # Portraits for quest completion DialogueBoxPreview
            self._portrait_frames = []
            artwork = self._document.get("artwork")
            if self._project_file is not None and isinstance(artwork, Mapping):
                art_doc = self._document if isinstance(artwork, dict) else {**self._document, "artwork": dict(artwork)}
                try:
                    p_path = resolve_artwork(art_doc, self._project_file, "portrait")
                except (ProjectError, ValueError, OSError):
                    p_path = None
                if p_path is not None and p_path.is_file():
                    self._portrait_frames = portrait_frames(p_path)
            self.quest_reaction_preview.set_portraits(self._portrait_frames)

            # Sync pickers
            self._refresh_shared_pickers()

            # Preserve or initialize selections
            if not any(letter.id == self._selected_mail_id for letter in self._letters):
                self._selected_mail_id = self._letters[0].id if self._letters else ""
            if not any(q.id == self._selected_quest_id for q in self._quests):
                self._selected_quest_id = self._quests[0].id if self._quests else ""

            self._rebuild_mail_list()
            self._populate_mail_editor()
            self._rebuild_quest_list()
            self._populate_quest_editor()
            self._refresh_tab_titles()
        finally:
            self._loading = False
        self.contextChanged.emit()

    def refresh_item_and_recipe_pickers(self, document: Mapping[str, Any] | None = None) -> None:
        """Refresh item & recipe dropdowns after CustomItemsPage modifies signature items."""
        if document is not None:
            char = document.get("character") if isinstance(document.get("character"), Mapping) else document
            if isinstance(char, Mapping):
                self._custom_items = parse_custom_items(char.get("custom_items"))
                self._custom_recipes = parse_custom_recipes(char.get("custom_recipes"))
        else:
            self._custom_items = parse_custom_items(self._character.get("custom_items"))
            self._custom_recipes = parse_custom_recipes(self._character.get("custom_recipes"))
        was_loading = self._loading
        self._loading = True
        try:
            self._refresh_shared_pickers()
            self._populate_mail_editor()
            self._populate_quest_editor()
        finally:
            self._loading = was_loading

    def _refresh_shared_pickers(self) -> None:
        self.mail_att_item_picker.set_custom_items(self._custom_items, project_root=self._project_root)
        self.quest_item_picker.set_custom_items(self._custom_items, project_root=self._project_root)
        self._refresh_event_combos()
        self._refresh_recipe_combos()
        self._refresh_quest_combos()

        # Custom home locations for Location quests
        extra_locs: dict[str, str] = {}
        world = self._document.get("world")
        if isinstance(world, Mapping):
            locations = world.get("locations")
            if isinstance(locations, Sequence) and not isinstance(locations, (str, bytes)):
                for loc in locations:
                    if isinstance(loc, Mapping) and loc.get("id"):
                        extra_locs[str(loc["id"])] = str(loc.get("name") or loc["id"])
        self.quest_location_picker.set_extra_locations(extra_locs)

    def _refresh_event_combos(self) -> None:
        for combo in (self.mail_event_combo, self.quest_event_combo):
            with QSignalBlocker(combo):
                current = str(combo.currentData() or "")
                combo.clear()
                if not self._events_catalog:
                    combo.addItem("(No heart events authored yet)", "")
                else:
                    for ev_id, ev_label in self._events_catalog:
                        combo.addItem(ev_label, ev_id)
                if current:
                    idx = combo.findData(current)
                    if idx >= 0:
                        combo.setCurrentIndex(idx)

    def _refresh_recipe_combos(self) -> None:
        items_by_id = {ci.id: ci for ci in self._custom_items}
        items_by_slug = {ci.slug: ci for ci in self._custom_items}
        cooking_recipes = [r for r in self._custom_recipes if r.recipe_kind == "cooking"]
        crafting_recipes = [r for r in self._custom_recipes if r.recipe_kind == "crafting"]

        with QSignalBlocker(self.mail_att_cook_combo):
            self.mail_att_cook_combo.clear()
            if not cooking_recipes:
                self.mail_att_cook_combo.addItem("(No custom cooking recipes yet)", "")
                self.mail_att_cook_hint.setText(
                    "Create a cooking recipe in Gifts -> Signature items & recipes to unlock it here."
                )
            else:
                for rec in cooking_recipes:
                    ci = items_by_id.get(rec.item_id) or items_by_slug.get(rec.item_id)
                    rkey = recipe_key_for(rec, ci)
                    rlabel = rec.display_name.strip() or (ci.display_name if ci else rkey)
                    self.mail_att_cook_combo.addItem(f"{rlabel} (Cooking)", rkey)
                self.mail_att_cook_hint.setText(
                    "Players learn this cooking recipe automatically when they open the letter."
                )

        with QSignalBlocker(self.mail_att_craft_combo):
            self.mail_att_craft_combo.clear()
            if not crafting_recipes:
                self.mail_att_craft_combo.addItem("(No custom crafting recipes yet)", "")
                self.mail_att_craft_hint.setText(
                    "Create a crafting recipe in Gifts -> Signature items & recipes to unlock it here."
                )
            else:
                for rec in crafting_recipes:
                    ci = items_by_id.get(rec.item_id) or items_by_slug.get(rec.item_id)
                    rkey = recipe_key_for(rec, ci)
                    rlabel = rec.display_name.strip() or (ci.display_name if ci else rkey)
                    self.mail_att_craft_combo.addItem(f"{rlabel} (Crafting)", rkey)
                self.mail_att_craft_hint.setText(
                    "Players learn this crafting recipe automatically when they open the letter."
                )

    def _refresh_quest_combos(self) -> None:
        with QSignalBlocker(self.mail_att_quest_combo):
            self.mail_att_quest_combo.clear()
            if not self._quests:
                self.mail_att_quest_combo.addItem("(No story quests authored yet)", "")
            else:
                for q in self._quests:
                    self.mail_att_quest_combo.addItem(q.title.strip() or q.slug or "Untitled quest", q.id)

        with QSignalBlocker(self.quest_next_combo):
            self.quest_next_combo.clear()
            self.quest_next_combo.addItem("None", "")
            for q in self._quests:
                if q.id != self._selected_quest_id:
                    self.quest_next_combo.addItem(q.title.strip() or q.slug or "Untitled quest", q.id)

    def active_subtab(self) -> str:
        return "quests" if self.tabs.currentIndex() == 1 else "mail"

    def set_active_subtab(self, tab: str) -> None:
        norm = (tab or "mail").strip().lower()
        target = 1 if norm in ("quests", "quest") else 0
        if self.tabs.currentIndex() != target:
            self.tabs.setCurrentIndex(target)

    def workspace_context(self) -> WorkspaceContext:
        issues = validate_mail_and_quests(
            self._letters,
            self._quests,
            custom_items=self._custom_items,
            custom_recipes=self._custom_recipes,
            events=self._character.get("events", ()),
        )
        errors = [i for i in issues if i.get("level") == "error"]
        warnings = [i for i in issues if i.get("level") == "warning"]
        if errors:
            readiness_level = "blocked"
        elif warnings:
            readiness_level = "warnings"
        elif self._letters or self._quests:
            readiness_level = "ready"
        else:
            readiness_level = ""
        return WorkspaceContext(
            section="letters",
            subtab=self.active_subtab(),
            selected_mail_id=self._selected_mail_id,
            selected_quest_id=self._selected_quest_id,
            mail_count=len(self._letters),
            quest_count=len(self._quests),
            readiness_level=readiness_level,
            readiness_count=len(issues),
            top_issues=tuple(str(i.get("message", "")) for i in (errors + warnings)[:3]),
            game_connected=self._game_root is not None,
        )

    def workspace_context_fragment(self) -> dict[str, Any]:
        return {
            "subtab": self.active_subtab(),
            "selected_mail_id": self._selected_mail_id,
            "selected_quest_id": self._selected_quest_id,
            "mail_count": len(self._letters),
            "quest_count": len(self._quests),
        }

    def focus_anchor(self, anchor: str | StudioAnchor) -> bool:
        parsed = anchor if isinstance(anchor, StudioAnchor) else parse_studio_anchor(anchor)
        if parsed is None:
            return False
        if parsed.scheme == "mail":
            self.set_active_subtab("mail")
            if not parsed.target_id:
                return True
            target = parsed.target_id
            for idx, letter in enumerate(self._letters):
                candidates = {letter.id, letter.slug}
                try:
                    candidates.add(mail_key_for(letter))
                except ValueError:
                    pass
                if target in candidates or (letter.slug and target.endswith(f"_mail_{letter.slug}")):
                    self._selected_mail_id = letter.id
                    self.mail_list.setCurrentRow(idx)
                    self._populate_mail_editor()
                    self.contextChanged.emit()
                    return True
            return False
        if parsed.scheme == "quest":
            self.set_active_subtab("quests")
            if not parsed.target_id:
                return True
            target = parsed.target_id
            for idx, quest in enumerate(self._quests):
                candidates = {quest.id, quest.slug}
                try:
                    candidates.add(quest_key_for(quest))
                except ValueError:
                    pass
                if target in candidates or (quest.slug and target.endswith(f"_quest_{quest.slug}")):
                    self._selected_quest_id = quest.id
                    self.quest_list.setCurrentRow(idx)
                    self._populate_quest_editor()
                    self.contextChanged.emit()
                    return True
            return False
        return False

    def refresh_from_external_edit(
        self,
        document: Mapping[str, Any],
        *,
        project_file: str | Path | None = None,
        game_root: str | Path | None = None,
        receipt: Mapping[str, Any] | None = None,
    ) -> None:
        prev_tab = self.active_subtab()
        prev_mail = self._selected_mail_id
        prev_quest = self._selected_quest_id
        mail_vscroll = self.mail_scroll.verticalScrollBar().value()
        quest_vscroll = self.quest_scroll.verticalScrollBar().value()

        self.load_document(
            document,
            project_file=project_file if project_file is not None else self._project_file,
            game_root=game_root if game_root is not None else self._game_root,
        )

        focused = False
        if isinstance(receipt, Mapping):
            anchor = receipt.get("anchor")
            if isinstance(anchor, str) and anchor.strip():
                focused = self.focus_anchor(anchor)
        if not focused:
            self.set_active_subtab(prev_tab)
            if any(l.id == prev_mail for l in self._letters):
                self._selected_mail_id = prev_mail
                self._select_mail_row_by_id(prev_mail)
            if any(q.id == prev_quest for q in self._quests):
                self._selected_quest_id = prev_quest
                self._select_quest_row_by_id(prev_quest)
            self.mail_scroll.verticalScrollBar().setValue(mail_vscroll)
            self.quest_scroll.verticalScrollBar().setValue(quest_vscroll)

    def selected_mail(self) -> MailLetter | None:
        for letter in self._letters:
            if letter.id == self._selected_mail_id:
                return letter
        return None

    def selected_quest(self) -> StoryQuest | None:
        for quest in self._quests:
            if quest.id == self._selected_quest_id:
                return quest
        return None

    # ------------------------------------------------------------------
    # Mail CRUD & Editing
    # ------------------------------------------------------------------
    def _sync_character_mail_quests(self) -> None:
        self._character["mail"] = serialize_mail_letters(self._letters)
        self._character["quests"] = serialize_story_quests(self._quests)

    def _refresh_tab_titles(self) -> None:
        m_title = f"Mailbox letters ({len(self._letters)})" if self._letters else "Mailbox letters"
        q_title = f"Quests ({len(self._quests)})" if self._quests else "Quests"
        self.tabs.setTabText(0, m_title)
        self.tabs.setTabText(1, q_title)

        m_enabled = sum(1 for l in self._letters if l.enabled)
        self.mail_summary_label.setText(
            f"{len(self._letters)} letter{'s' if len(self._letters) != 1 else ''} · {m_enabled} active"
            if self._letters
            else "No letters yet"
        )
        q_enabled = sum(1 for q in self._quests if q.enabled)
        self.quest_summary_label.setText(
            f"{len(self._quests)} quest{'s' if len(self._quests) != 1 else ''} · {q_enabled} active"
            if self._quests
            else "No quests yet"
        )

    def _mail_row_subtitle(self, letter: MailLetter) -> str:
        trig = letter.trigger
        if trig.kind == "hearts":
            when = f"{trig.hearts} hearts"
        elif trig.kind == "event":
            when = "After event"
        elif trig.kind == "season_day":
            when = f"{trig.season.capitalize()} {trig.day}"
        else:
            when = "Manual"
        att_map = {
            "none": "Note",
            "item": "Item gift",
            "cooking_recipe": "Cooking recipe",
            "crafting_recipe": "Crafting recipe",
            "money": f"{letter.attachment.money}g",
            "quest": "Quest",
            "conversation_topic": "Topic",
        }
        att_txt = att_map.get(letter.attachment.kind, "Note")
        status = "" if letter.enabled else " · Paused"
        return f"{when} · {att_txt}{status}"

    def _rebuild_mail_list(self) -> None:
        with QSignalBlocker(self.mail_list):
            self.mail_list.clear()
            selected_row = -1
            for idx, letter in enumerate(self._letters):
                item = QListWidgetItem(letter.title.strip() or letter.slug or "Untitled letter")
                item.setData(Qt.ItemDataRole.UserRole, letter.id)
                item.setData(Qt.ItemDataRole.UserRole + 1, self._mail_row_subtitle(letter))
                item.setData(Qt.ItemDataRole.UserRole + 2, letter.background)
                item.setData(Qt.ItemDataRole.UserRole + 3, letter.enabled)
                self.mail_list.addItem(item)
                if letter.id == self._selected_mail_id:
                    selected_row = idx
            if selected_row >= 0:
                self.mail_list.setCurrentRow(selected_row)
            elif self._letters:
                self._selected_mail_id = self._letters[0].id
                self.mail_list.setCurrentRow(0)
        has_sel = self.selected_mail() is not None
        self.duplicate_letter_btn.setEnabled(has_sel)
        self.delete_letter_btn.setEnabled(has_sel)
        self.mail_right_stack.setCurrentIndex(1 if has_sel else 0)

    def _select_mail_row_by_id(self, letter_id: str) -> None:
        with QSignalBlocker(self.mail_list):
            for idx, letter in enumerate(self._letters):
                if letter.id == letter_id:
                    self.mail_list.setCurrentRow(idx)
                    break

    def _populate_mail_editor(self) -> None:
        letter = self.selected_mail()
        if letter is None:
            self.mail_right_stack.setCurrentIndex(0)
            self.mail_preview.set_letter(None, npc_name=self._npc_display_name())
            return
        self.mail_right_stack.setCurrentIndex(1)
        was_loading = self._loading
        self._loading = True
        try:
            self.mail_title_edit.setText(letter.title)
            self.mail_enabled_check.setChecked(letter.enabled)
            self.mail_slug_edit.setText(letter.slug)
            self.mail_slug_summary.setText(f"ID: {letter.slug}")

            bg_idx = self.mail_bg_combo.findData(letter.background)
            self.mail_bg_combo.setCurrentIndex(bg_idx if bg_idx >= 0 else 0)
            col_idx = self.mail_color_combo.findData(letter.text_color)
            self.mail_color_combo.setCurrentIndex(col_idx if col_idx >= 0 else 0)

            human_body = decode_mail_body(letter.body, strip_tags=True)
            if self.mail_body_edit.toPlainText() != human_body:
                self.mail_body_edit.setPlainText(human_body)

            trig = letter.trigger
            tk_idx = self.mail_trigger_combo.findData(trig.kind)
            self.mail_trigger_combo.setCurrentIndex(tk_idx if tk_idx >= 0 else 0)
            self._sync_mail_trigger_stack(trig.kind)
            self.mail_hearts_spin.setValue(max(0, min(14, trig.hearts)))

            # Event picker
            ev_idx = self.mail_event_combo.findData(trig.event_id)
            if ev_idx < 0 and trig.event_id:
                self.mail_event_combo.addItem(f"{trig.event_id} (saved event)", trig.event_id)
                ev_idx = self.mail_event_combo.count() - 1
            if ev_idx >= 0:
                self.mail_event_combo.setCurrentIndex(ev_idx)

            s_idx = self.mail_season_combo.findData(trig.season.lower())
            self.mail_season_combo.setCurrentIndex(s_idx if s_idx >= 0 else 0)
            self.mail_day_spin.setValue(max(1, min(28, trig.day)))
            self.mail_year_spin.setValue(max(1, min(10, trig.min_year)))

            rel_idx = self.mail_rel_combo.findData(trig.relationship)
            self.mail_rel_combo.setCurrentIndex(rel_idx if rel_idx >= 0 else 0)
            self.mail_same_day_check.setChecked(trig.send_same_day)
            self.mail_same_day_check.setEnabled(trig.kind != "manual")

            # Attachment
            att = letter.attachment
            ak_idx = self.mail_att_kind_combo.findData(att.kind)
            if ak_idx < 0 and att.kind == "conversation_topic":
                self.mail_att_kind_combo.addItem("Conversation topic", "conversation_topic")
                ak_idx = self.mail_att_kind_combo.count() - 1
            self.mail_att_kind_combo.setCurrentIndex(ak_idx if ak_idx >= 0 else 0)
            self._sync_mail_attachment_stack(att.kind)

            self.mail_att_item_picker.set_value(att.item_id)
            self.mail_att_count_spin.setValue(max(1, min(999, att.count)))

            if att.kind == "cooking_recipe":
                c_idx = self.mail_att_cook_combo.findData(att.recipe_name)
                if c_idx < 0 and att.recipe_name:
                    self.mail_att_cook_combo.addItem(f"{att.recipe_name} (Saved recipe)", att.recipe_name)
                    c_idx = self.mail_att_cook_combo.count() - 1
                if c_idx >= 0:
                    self.mail_att_cook_combo.setCurrentIndex(c_idx)
            elif att.kind == "crafting_recipe":
                cr_idx = self.mail_att_craft_combo.findData(att.recipe_name)
                if cr_idx < 0 and att.recipe_name:
                    self.mail_att_craft_combo.addItem(f"{att.recipe_name} (Saved recipe)", att.recipe_name)
                    cr_idx = self.mail_att_craft_combo.count() - 1
                if cr_idx >= 0:
                    self.mail_att_craft_combo.setCurrentIndex(cr_idx)
            self.mail_att_money_spin.setValue(max(1, att.money or 250))

            q_idx = self.mail_att_quest_combo.findData(att.quest_id)
            if q_idx < 0 and att.quest_id:
                for q in self._quests:
                    if att.quest_id in (q.id, q.slug):
                        q_idx = self.mail_att_quest_combo.findData(q.id)
                        break
            if q_idx >= 0:
                self.mail_att_quest_combo.setCurrentIndex(q_idx)
            self.mail_att_immediate_quest.setChecked(att.immediate_quest)
            self.mail_att_topic_edit.setText(att.topic_id)
            self.mail_att_topic_days.setValue(max(1, min(28, att.topic_days)))
        finally:
            self._loading = was_loading

        self._update_mail_live_preview(letter)

    def _sync_mail_trigger_stack(self, trig_kind: str) -> None:
        idx_map = {"hearts": 0, "event": 1, "season_day": 2, "manual": 3}
        self.mail_trigger_stack.setCurrentIndex(idx_map.get(trig_kind, 0))
        self.mail_same_day_check.setEnabled(trig_kind != "manual")

    def _sync_mail_attachment_stack(self, att_kind: str) -> None:
        idx_map = {
            "none": 0,
            "item": 1,
            "cooking_recipe": 2,
            "crafting_recipe": 3,
            "money": 4,
            "quest": 5,
            "conversation_topic": 6,
        }
        self.mail_att_stack.setCurrentIndex(idx_map.get(att_kind, 0))

    def _resolve_attachment_preview(self, att: MailAttachment) -> tuple[str, str, QPixmap]:
        if att.kind == "none":
            return ("", "", QPixmap())
        if att.kind == "item":
            item_name = self._item_label_for_ref(att.item_id) or "Choose an item"
            qty_txt = f" x{att.count}" if att.count > 1 else ""
            pix = self._item_pixmap_for_ref(att.item_id)
            return ("Enclosed Gift", f"{item_name}{qty_txt}", pix)
        if att.kind == "cooking_recipe":
            rname = att.recipe_name.strip() or "Choose a cooking recipe"
            return ("Cooking Recipe", rname, event_icon_pixmap("cooking", 24))
        if att.kind == "crafting_recipe":
            rname = att.recipe_name.strip().replace("_", " ") or "Choose a crafting recipe"
            return ("Crafting Recipe", rname, event_icon_pixmap("wrench", 24))
        if att.kind == "money":
            amt = max(1, att.money or 0)
            return ("Enclosed Gold", f"{amt:,}g", _coin_pixmap(24))
        if att.kind == "quest":
            q_title = att.quest_id
            for q in self._quests:
                if att.quest_id in (q.id, q.slug):
                    q_title = q.title.strip() or q.slug
                    break
            heading = "Added to Journal" if att.immediate_quest else "Accept Quest"
            return (heading, q_title or "Choose a quest", event_icon_pixmap("book", 24))
        if att.kind == "conversation_topic":
            return ("Town Chatter", f"{att.topic_id or 'topic'} ({att.topic_days} days)", event_icon_pixmap("dialogue", 24))
        return ("", "", QPixmap())

    def _item_label_for_ref(self, item_ref: str) -> str:
        token = (item_ref or "").strip()
        if not token:
            return ""
        stripped = token[3:] if token.startswith("(O)") else token
        for ci in self._custom_items:
            if token in (ci.id, ci.slug, f"custom:{ci.slug}") or stripped == f"{{{{ModId}}}}_{ci.slug}":
                return ci.display_name or ci.slug
        for vid, vname, _ in _vanilla_items_list():
            if stripped == vid:
                return vname
        return stripped

    def _item_pixmap_for_ref(self, item_ref: str) -> QPixmap:
        token = (item_ref or "").strip()
        stripped = token[3:] if token.startswith("(O)") else token
        for ci in self._custom_items:
            if token in (ci.id, ci.slug, f"custom:{ci.slug}") or stripped == f"{{{{ModId}}}}_{ci.slug}":
                if self._project_root is not None and ci.sprite_ref:
                    try:
                        path = resolve_custom_item_path(self._project_root, ci.sprite_ref)
                        if path is not None and path.is_file():
                            pix = QPixmap(str(path))
                            if not pix.isNull():
                                return pix
                    except CustomItemError:
                        pass
                break
        return event_icon_pixmap("gift", 24)

    def _update_mail_live_preview(self, letter: MailLetter) -> None:
        pal = _MAIL_BG_PALETTES.get(letter.background, _MAIL_BG_PALETTES[0])
        ink_hex = _MAIL_INK_HEX.get(letter.text_color, _MAIL_INK_HEX["black"])
        self.mail_preview_style_tag.setText(f"{pal['name']} · {_MAIL_INK_LABEL.get(letter.text_color, letter.text_color)}")

        ratio = _contrast_ratio(pal["paper"], ink_hex)
        low_contrast = ratio < 3.2
        self.mail_contrast_bar.setVisible(low_contrast)
        if low_contrast:
            suggested = pal["suggested_ink"]
            self.mail_contrast_label.setText(
                f"Low readability on {pal['name'].lower()} paper. Try {_MAIL_INK_LABEL.get(suggested, suggested)}."
            )

        has_raw = bool(_RAW_MAIL_FORBIDDEN_RE.search(self.mail_body_edit.toPlainText()))
        self.mail_raw_guard_bar.setVisible(has_raw)

        badge_title, summary, att_pix = self._resolve_attachment_preview(letter.attachment)
        self.mail_preview.set_letter(
            letter,
            npc_name=self._npc_display_name(),
            farmer_name="Farmer",
            attachment_badge_title=badge_title,
            attachment_summary=summary,
            attachment_pixmap=att_pix,
        )

    def _on_mail_row_changed(self, row: int) -> None:
        if self._loading or row < 0 or row >= len(self._letters):
            return
        self._selected_mail_id = self._letters[row].id
        self._populate_mail_editor()
        self.contextChanged.emit()

    def _toggle_mail_slug_editor(self, checked: bool) -> None:
        self.mail_slug_edit.setVisible(checked)

    def _on_mail_title_changed(self, text: str) -> None:
        if self._loading:
            return
        letter = self.selected_mail()
        if letter is not None and letter.id not in self._mail_slug_manual:
            existing = {l.slug for l in self._letters if l.id != letter.id}
            derived = _derive_unique_slug(text, existing, "letter")
            with QSignalBlocker(self.mail_slug_edit):
                self.mail_slug_edit.setText(derived)
            self.mail_slug_summary.setText(f"ID: {derived}")
        self._on_mail_field_changed()

    def _on_mail_slug_edited(self, text: str) -> None:
        if self._loading:
            return
        letter = self.selected_mail()
        if letter is not None:
            self._mail_slug_manual.add(letter.id)
        self.mail_slug_summary.setText(f"ID: {text.strip()}")
        self._on_mail_field_changed()

    def _on_mail_trigger_kind_changed(self, _index: int) -> None:
        if self._loading:
            return
        trig_kind = str(self.mail_trigger_combo.currentData() or "hearts")
        self._sync_mail_trigger_stack(trig_kind)
        self._on_mail_field_changed()

    def _on_mail_attachment_kind_changed(self, _index: int) -> None:
        if self._loading:
            return
        att_kind = str(self.mail_att_kind_combo.currentData() or "none")
        self._sync_mail_attachment_stack(att_kind)
        self._on_mail_field_changed()

    def _on_mail_field_changed(self, *_args) -> None:
        if self._loading:
            return
        letter = self.selected_mail()
        if letter is None:
            return
        idx = next((i for i, l in enumerate(self._letters) if l.id == letter.id), -1)
        if idx < 0:
            return

        att_kind: Any = str(self.mail_att_kind_combo.currentData() or "none")
        recipe_name = ""
        if att_kind == "cooking_recipe":
            recipe_name = str(self.mail_att_cook_combo.currentData() or "")
        elif att_kind == "crafting_recipe":
            recipe_name = str(self.mail_att_craft_combo.currentData() or "")

        new_att = replace(
            letter.attachment,
            kind=att_kind,
            item_id=self.mail_att_item_picker.value() if att_kind == "item" else "",
            count=self.mail_att_count_spin.value() if att_kind == "item" else 1,
            recipe_name=recipe_name,
            money=self.mail_att_money_spin.value() if att_kind == "money" else 0,
            quest_id=str(self.mail_att_quest_combo.currentData() or "") if att_kind == "quest" else "",
            immediate_quest=self.mail_att_immediate_quest.isChecked() if att_kind == "quest" else False,
            topic_id=self.mail_att_topic_edit.text().strip() if att_kind == "conversation_topic" else "",
            topic_days=self.mail_att_topic_days.value() if att_kind == "conversation_topic" else 4,
        )

        trig_kind: Any = str(self.mail_trigger_combo.currentData() or "hearts")
        new_trig = replace(
            letter.trigger,
            kind=trig_kind,
            hearts=self.mail_hearts_spin.value(),
            event_id=str(self.mail_event_combo.currentData() or ""),
            season=str(self.mail_season_combo.currentData() or "spring"),
            day=self.mail_day_spin.value(),
            min_year=self.mail_year_spin.value(),
            relationship=str(self.mail_rel_combo.currentData() or "any"),
            send_same_day=self.mail_same_day_check.isChecked(),
        )

        slug_val = self.mail_slug_edit.text().strip() or letter.slug
        raw_body = encode_mail_body(self.mail_body_edit.toPlainText())
        updated = replace(
            letter,
            slug=slug_val,
            title=self.mail_title_edit.text(),
            body=raw_body,
            background=int(self.mail_bg_combo.currentData() or 0),
            text_color=str(self.mail_color_combo.currentData() or "black"),
            attachment=new_att,
            trigger=new_trig,
            enabled=self.mail_enabled_check.isChecked(),
        )
        self._letters[idx] = updated
        self._sync_character_mail_quests()
        self._update_mail_list_row(idx, updated)
        self._update_mail_live_preview(updated)
        self._refresh_quest_mail_link_note()
        self._refresh_tab_titles()
        self.changed.emit()

    def _update_mail_list_row(self, row: int, letter: MailLetter) -> None:
        item = self.mail_list.item(row)
        if item is None:
            return
        item.setText(letter.title.strip() or letter.slug or "Untitled letter")
        item.setData(Qt.ItemDataRole.UserRole + 1, self._mail_row_subtitle(letter))
        item.setData(Qt.ItemDataRole.UserRole + 2, letter.background)
        item.setData(Qt.ItemDataRole.UserRole + 3, letter.enabled)

    def _apply_suggested_mail_ink(self) -> None:
        bg_id = int(self.mail_bg_combo.currentData() or 0)
        suggested = _MAIL_BG_PALETTES.get(bg_id, _MAIL_BG_PALETTES[0])["suggested_ink"]
        idx = self.mail_color_combo.findData(suggested)
        if idx >= 0:
            self.mail_color_combo.setCurrentIndex(idx)

    def _strip_raw_mail_tags(self) -> None:
        cleaned = _RAW_MAIL_FORBIDDEN_RE.sub("", self.mail_body_edit.toPlainText()).strip()
        self.mail_body_edit.setPlainText(cleaned)

    def _insert_mail_token(self, token: str) -> None:
        cursor = self.mail_body_edit.textCursor()
        cursor.insertText(token)
        self.mail_body_edit.setTextCursor(cursor)
        self.mail_body_edit.setFocus()

    def _insert_mail_gendered(self) -> None:
        cursor = self.mail_body_edit.textCursor()
        start = cursor.position()
        cursor.insertText("{him / her}")
        cursor.setPosition(start + 1)
        cursor.setPosition(start + 4, QTextCursor.MoveMode.KeepAnchor)
        self.mail_body_edit.setTextCursor(cursor)
        self.mail_body_edit.setFocus()

    def add_new_letter(self) -> MailLetter:
        existing = {l.slug for l in self._letters}
        num = len(self._letters) + 1
        title = f"Letter {num}"
        slug = _derive_unique_slug(title, existing, "letter")
        npc = self._npc_display_name()
        letter = MailLetter(
            id=f"mail-{uuid.uuid4().hex[:8]}",
            slug=slug,
            title=title,
            body=encode_mail_body(f"Dear {FARMER_TOKEN},\n\nThinking of you today.\n\n-- {npc}"),
            background=0,
            text_color="black",
            attachment=MailAttachment(kind="none"),
            trigger=MailTrigger(kind="hearts", hearts=2, send_same_day=False),
            enabled=True,
        )
        self._letters.append(letter)
        self._selected_mail_id = letter.id
        self._sync_character_mail_quests()
        self._rebuild_mail_list()
        self._populate_mail_editor()
        self._refresh_tab_titles()
        self.changed.emit()
        self.contextChanged.emit()
        return letter

    def duplicate_selected_letter(self) -> MailLetter | None:
        src = self.selected_mail()
        if src is None:
            return None
        existing = {l.slug for l in self._letters}
        new_title = f"{src.title.strip() or 'Letter'} (Copy)"
        new_slug = _derive_unique_slug(f"{src.slug}_copy", existing, "letter")
        copy_letter = replace(
            src,
            id=f"mail-{uuid.uuid4().hex[:8]}",
            slug=new_slug,
            title=new_title,
        )
        self._letters.append(copy_letter)
        self._selected_mail_id = copy_letter.id
        self._sync_character_mail_quests()
        self._rebuild_mail_list()
        self._populate_mail_editor()
        self._refresh_tab_titles()
        self.changed.emit()
        self.contextChanged.emit()
        return copy_letter

    def delete_selected_letter(self) -> None:
        letter = self.selected_mail()
        if letter is None:
            return
        idx = next((i for i, l in enumerate(self._letters) if l.id == letter.id), -1)
        if idx < 0:
            return
        self._letters.pop(idx)
        self._mail_slug_manual.discard(letter.id)
        if self._letters:
            self._selected_mail_id = self._letters[min(idx, len(self._letters) - 1)].id
        else:
            self._selected_mail_id = ""
        self._sync_character_mail_quests()
        self._rebuild_mail_list()
        self._populate_mail_editor()
        self._refresh_quest_mail_link_note()
        self._refresh_tab_titles()
        self.changed.emit()
        self.contextChanged.emit()

    def create_letter_for_recipe(self, recipe_name: str, recipe_kind: str = "cooking") -> MailLetter:
        """Create and select a ready mailbox letter unlocking ``recipe_name``."""
        existing = {l.slug for l in self._letters}
        clean_title = f"Recipe: {recipe_name.replace('_', ' ').strip() or 'Signature Recipe'}"
        slug = _derive_unique_slug(f"recipe_{recipe_name}", existing, "recipe_letter")
        npc = self._npc_display_name()
        att_kind: Any = "crafting_recipe" if recipe_kind == "crafting" else "cooking_recipe"
        letter = MailLetter(
            id=f"mail-{uuid.uuid4().hex[:8]}",
            slug=slug,
            title=clean_title,
            body=encode_mail_body(
                f"Dear {FARMER_TOKEN},\n\nI wanted to share my recipe for {recipe_name.replace('_', ' ')} with you.\n\n-- {npc}"
            ),
            background=0,
            text_color="black",
            attachment=MailAttachment(kind=att_kind, recipe_name=recipe_name),
            trigger=MailTrigger(kind="hearts", hearts=3, send_same_day=False),
            enabled=True,
        )
        self._letters.append(letter)
        self._selected_mail_id = letter.id
        self._sync_character_mail_quests()
        self.set_active_subtab("mail")
        self._rebuild_mail_list()
        self._populate_mail_editor()
        self._refresh_tab_titles()
        self.changed.emit()
        self.contextChanged.emit()
        return letter

    def create_letter_for_quest(self, quest_id: str) -> MailLetter:
        """Create and select a mailbox letter starting ``quest_id``."""
        quest = next((q for q in self._quests if q.id == quest_id), None)
        q_title = (quest.title.strip() if quest is not None else "") or "A Small Favor"
        existing = {l.slug for l in self._letters}
        slug = _derive_unique_slug(f"quest_{q_title}", existing, "quest_letter")
        npc = self._npc_display_name()
        letter = MailLetter(
            id=f"mail-{uuid.uuid4().hex[:8]}",
            slug=slug,
            title=q_title,
            body=encode_mail_body(
                f"Dear {FARMER_TOKEN},\n\nCould you lend me a hand? {quest.description if quest and quest.description else 'Stop by when you have a moment.'}\n\n-- {npc}"
            ),
            background=0,
            text_color="black",
            attachment=MailAttachment(kind="quest", quest_id=quest_id),
            trigger=MailTrigger(kind="hearts", hearts=3, send_same_day=False),
            enabled=True,
        )
        self._letters.append(letter)
        self._selected_mail_id = letter.id
        self._sync_character_mail_quests()
        self.set_active_subtab("mail")
        self._rebuild_mail_list()
        self._populate_mail_editor()
        self._refresh_tab_titles()
        self.changed.emit()
        self.contextChanged.emit()
        return letter

    # ------------------------------------------------------------------
    # Quests CRUD & Editing
    # ------------------------------------------------------------------
    def _quest_row_subtitle(self, quest: StoryQuest) -> str:
        type_lbl = _QUEST_TYPE_LABELS.get(quest.quest_type, quest.quest_type)
        reward = f" · {quest.money_reward}g" if quest.money_reward > 0 else ""
        if quest.quest_type in REACTION_REQUIRED_QUEST_TYPES and not quest.reaction_text.strip():
            return f"{type_lbl} · Needs reaction"
        status = "" if quest.enabled else " · Paused"
        return f"{type_lbl}{reward}{status}"

    def _quest_has_error(self, quest: StoryQuest) -> bool:
        if any("/" in val for val in (quest.title, quest.description, quest.objective, quest.reaction_text)):
            return True
        if quest.quest_type in REACTION_REQUIRED_QUEST_TYPES and not quest.reaction_text.strip():
            return True
        return False

    def _rebuild_quest_list(self) -> None:
        with QSignalBlocker(self.quest_list):
            self.quest_list.clear()
            selected_row = -1
            for idx, quest in enumerate(self._quests):
                item = QListWidgetItem(quest.title.strip() or quest.slug or "Untitled quest")
                item.setData(Qt.ItemDataRole.UserRole, quest.id)
                item.setData(Qt.ItemDataRole.UserRole + 1, self._quest_row_subtitle(quest))
                item.setData(Qt.ItemDataRole.UserRole + 2, quest.enabled)
                item.setData(Qt.ItemDataRole.UserRole + 3, self._quest_has_error(quest))
                self.quest_list.addItem(item)
                if quest.id == self._selected_quest_id:
                    selected_row = idx
            if selected_row >= 0:
                self.quest_list.setCurrentRow(selected_row)
            elif self._quests:
                self._selected_quest_id = self._quests[0].id
                self.quest_list.setCurrentRow(0)
        has_sel = self.selected_quest() is not None
        self.delete_quest_btn.setEnabled(has_sel)
        self.quest_right_stack.setCurrentIndex(1 if has_sel else 0)

    def _select_quest_row_by_id(self, quest_id: str) -> None:
        with QSignalBlocker(self.quest_list):
            for idx, q in enumerate(self._quests):
                if q.id == quest_id:
                    self.quest_list.setCurrentRow(idx)
                    break

    def _linked_letter_for_quest(self, quest: StoryQuest) -> MailLetter | None:
        for letter in self._letters:
            if letter.attachment.kind == "quest" and letter.attachment.quest_id in (quest.id, quest.slug):
                return letter
        return None

    def _quest_start_caption(self, quest: StoryQuest) -> str:
        if quest.start_mode == "mail":
            linked = self._linked_letter_for_quest(quest)
            return f"Via: {linked.title.strip() or linked.slug}" if linked is not None else "Needs starting letter"
        if quest.start_mode == "trigger":
            return f"At {quest.trigger_hearts} hearts"
        if quest.start_mode == "event":
            return "From Heart Event"
        return "Manual start"

    def _populate_quest_editor(self) -> None:
        quest = self.selected_quest()
        if quest is None:
            self.quest_right_stack.setCurrentIndex(0)
            self.quest_preview.set_quest(None, npc_name=self._npc_display_name())
            return
        self.quest_right_stack.setCurrentIndex(1)
        was_loading = self._loading
        self._loading = True
        try:
            self._refresh_quest_combos()
            self.quest_title_edit.setText(quest.title)
            self.quest_enabled_check.setChecked(quest.enabled)
            self.quest_slug_edit.setText(quest.slug)
            self.quest_slug_summary.setText(f"ID: {quest.slug}")

            qt_idx = self.quest_type_combo.findData(quest.quest_type)
            if qt_idx < 0 and quest.quest_type in _EXTRA_LEGACY_QUEST_TYPES:
                self.quest_type_combo.addItem(_EXTRA_LEGACY_QUEST_TYPES[quest.quest_type], quest.quest_type)
                qt_idx = self.quest_type_combo.count() - 1
            self.quest_type_combo.setCurrentIndex(qt_idx if qt_idx >= 0 else 0)
            self._sync_quest_type_fields(quest.quest_type)

            if self.quest_desc_edit.toPlainText() != quest.description:
                self.quest_desc_edit.setPlainText(quest.description)
            self.quest_objective_edit.setText(quest.objective)

            self.quest_npc_picker.set_value(quest.target_npc or "$npc")
            self.quest_item_picker.set_value(quest.target_item_id)
            self.quest_count_spin.setValue(max(1, min(99, quest.count)))
            self.quest_location_picker.set_value(quest.target_location or "Town")
            self.quest_monster_combo.setCurrentText(quest.target_monster or "Green Slime")
            self.quest_building_combo.setCurrentText(quest.target_building or "Coop")

            decoded_react = decode_dialogue_for_editor(quest.reaction_text)
            if self.quest_reaction_edit.toPlainText() != decoded_react.human_text:
                self.quest_reaction_edit.setPlainText(decoded_react.human_text)
            self._quest_reaction_emotion = decoded_react.emotion_code

            self.quest_gold_spin.setValue(max(0, quest.money_reward))
            self.quest_cancel_check.setChecked(quest.can_be_cancelled)

            sm_idx = self.quest_start_combo.findData(quest.start_mode)
            self.quest_start_combo.setCurrentIndex(sm_idx if sm_idx >= 0 else 0)
            self._sync_quest_start_stack(quest.start_mode)
            self.quest_hearts_spin.setValue(max(0, min(14, quest.trigger_hearts)))

            ev_idx = self.quest_event_combo.findData(quest.start_event_id)
            if ev_idx < 0 and quest.start_event_id:
                self.quest_event_combo.addItem(f"{quest.start_event_id} (saved event)", quest.start_event_id)
                ev_idx = self.quest_event_combo.count() - 1
            if ev_idx >= 0:
                self.quest_event_combo.setCurrentIndex(ev_idx)

            nxt_idx = self.quest_next_combo.findData(quest.next_quest_id)
            self.quest_next_combo.setCurrentIndex(nxt_idx if nxt_idx >= 0 else 0)
        finally:
            self._loading = was_loading

        self._update_quest_live_preview(quest)

    def _sync_quest_type_fields(self, qtype: str) -> None:
        needs_npc = qtype in ("ItemDelivery", "Monster", "LostItem", "SecretLostItem")
        needs_item = qtype in ("ItemDelivery", "ItemHarvest", "Crafting", "LostItem", "SecretLostItem")
        needs_count = qtype in ("ItemDelivery", "ItemHarvest", "Monster")
        needs_loc = qtype in ("Location", "LostItem")
        needs_monster = qtype == "Monster"
        needs_building = qtype == "Building"
        is_basic = qtype in ("Basic", "Social")

        self.quest_npc_row.setVisible(needs_npc)
        self.quest_item_row.setVisible(needs_item)
        self.quest_count_spin.setVisible(needs_count)
        self.quest_location_row.setVisible(needs_loc)
        self.quest_monster_row.setVisible(needs_monster)
        self.quest_building_row.setVisible(needs_building)
        self.quest_basic_hint.setVisible(is_basic)
        self.quest_reaction_card.setVisible(qtype in REACTION_REQUIRED_QUEST_TYPES)

    def _sync_quest_start_stack(self, start_mode: str) -> None:
        idx_map = {"mail": 0, "trigger": 1, "event": 2, "manual": 3}
        self.quest_start_stack.setCurrentIndex(idx_map.get(start_mode, 0))
        self._refresh_quest_mail_link_note()

    def _refresh_quest_mail_link_note(self) -> None:
        quest = self.selected_quest()
        if quest is None:
            return
        linked = self._linked_letter_for_quest(quest)
        if linked is not None:
            self.quest_mail_link_label.setText(f'Started by letter: "{linked.title.strip() or linked.slug}"')
            self.quest_mail_link_btn.setText("Open letter")
        else:
            self.quest_mail_link_label.setText("No mailbox letter starts this quest yet.")
            self.quest_mail_link_btn.setText("Create starting letter")

    def _open_or_create_letter_for_quest(self) -> None:
        quest = self.selected_quest()
        if quest is None:
            return
        linked = self._linked_letter_for_quest(quest)
        if linked is not None:
            self.focus_anchor(f"mail:{linked.id}")
        else:
            self.create_letter_for_quest(quest.id)

    def _update_quest_live_preview(self, quest: StoryQuest) -> None:
        has_slash = any(
            "/" in val for val in (quest.title, quest.description, quest.objective, quest.reaction_text)
        )
        self.quest_slash_bar.setVisible(has_slash)

        if quest.quest_type in REACTION_REQUIRED_QUEST_TYPES:
            if not quest.reaction_text.strip():
                self.quest_reaction_badge.setText("Required")
                self.quest_reaction_badge.setProperty("tone", "error")
            elif "/" in quest.reaction_text:
                self.quest_reaction_badge.setText("Remove '/'")
                self.quest_reaction_badge.setProperty("tone", "error")
            else:
                self.quest_reaction_badge.setText("Ready")
                self.quest_reaction_badge.setProperty("tone", "success")
            style = self.quest_reaction_badge.style()
            if style is not None:
                style.unpolish(self.quest_reaction_badge)
                style.polish(self.quest_reaction_badge)
            self.quest_reaction_preview.set_dialogue(quest.reaction_text, name=self._npc_display_name())

        self._refresh_quest_mail_link_note()
        self.quest_preview.set_quest(
            quest,
            npc_name=self._npc_display_name(),
            start_caption=self._quest_start_caption(quest),
        )

    def _on_quest_row_changed(self, row: int) -> None:
        if self._loading or row < 0 or row >= len(self._quests):
            return
        self._selected_quest_id = self._quests[row].id
        self._populate_quest_editor()
        self.contextChanged.emit()

    def _toggle_quest_slug_editor(self, checked: bool) -> None:
        self.quest_slug_edit.setVisible(checked)

    def _on_quest_title_changed(self, text: str) -> None:
        if self._loading:
            return
        quest = self.selected_quest()
        if quest is not None and quest.id not in self._quest_slug_manual:
            existing = {q.slug for q in self._quests if q.id != quest.id}
            derived = _derive_unique_slug(text, existing, "quest")
            with QSignalBlocker(self.quest_slug_edit):
                self.quest_slug_edit.setText(derived)
            self.quest_slug_summary.setText(f"ID: {derived}")
        self._on_quest_field_changed()

    def _on_quest_slug_edited(self, text: str) -> None:
        if self._loading:
            return
        quest = self.selected_quest()
        if quest is not None:
            self._quest_slug_manual.add(quest.id)
        self.quest_slug_summary.setText(f"ID: {text.strip()}")
        self._on_quest_field_changed()

    def _on_quest_type_changed(self, _index: int) -> None:
        if self._loading:
            return
        qtype = str(self.quest_type_combo.currentData() or "ItemDelivery")
        self._sync_quest_type_fields(qtype)
        self._on_quest_field_changed()

    def _on_quest_start_mode_changed(self, _index: int) -> None:
        if self._loading:
            return
        sm = str(self.quest_start_combo.currentData() or "mail")
        self._sync_quest_start_stack(sm)
        self._on_quest_field_changed()

    def _on_quest_field_changed(self, *_args) -> None:
        if self._loading:
            return
        quest = self.selected_quest()
        if quest is None:
            return
        idx = next((i for i, q in enumerate(self._quests) if q.id == quest.id), -1)
        if idx < 0:
            return

        qtype = str(self.quest_type_combo.currentData() or "ItemDelivery")
        reaction_canonical = encode_dialogue_from_editor(
            self.quest_reaction_edit.toPlainText(),
            getattr(self, "_quest_reaction_emotion", ""),
        )
        start_mode: Any = str(self.quest_start_combo.currentData() or "mail")
        slug_val = self.quest_slug_edit.text().strip() or quest.slug
        updated = replace(
            quest,
            slug=slug_val,
            quest_type=qtype,
            title=self.quest_title_edit.text(),
            description=self.quest_desc_edit.toPlainText(),
            objective=self.quest_objective_edit.text(),
            target_npc=self.quest_npc_picker.value() or "$npc",
            target_item_id=self.quest_item_picker.value(),
            target_location=self.quest_location_picker.value(),
            count=self.quest_count_spin.value(),
            reaction_text=reaction_canonical,
            money_reward=self.quest_gold_spin.value(),
            can_be_cancelled=self.quest_cancel_check.isChecked(),
            next_quest_id=str(self.quest_next_combo.currentData() or ""),
            start_mode=start_mode,
            trigger_hearts=self.quest_hearts_spin.value(),
            start_event_id=str(self.quest_event_combo.currentData() or ""),
            target_monster=self.quest_monster_combo.currentText().strip(),
            target_building=self.quest_building_combo.currentText().strip(),
            enabled=self.quest_enabled_check.isChecked(),
        )
        self._quests[idx] = updated
        self._sync_character_mail_quests()
        self._update_quest_list_row(idx, updated)
        self._refresh_quest_combos()
        self._update_quest_live_preview(updated)
        self._refresh_tab_titles()
        self.changed.emit()

    def _update_quest_list_row(self, row: int, quest: StoryQuest) -> None:
        item = self.quest_list.item(row)
        if item is None:
            return
        item.setText(quest.title.strip() or quest.slug or "Untitled quest")
        item.setData(Qt.ItemDataRole.UserRole + 1, self._quest_row_subtitle(quest))
        item.setData(Qt.ItemDataRole.UserRole + 2, quest.enabled)
        item.setData(Qt.ItemDataRole.UserRole + 3, self._quest_has_error(quest))

    def _autofix_quest_slashes(self) -> None:
        self.quest_title_edit.setText(self.quest_title_edit.text().replace("/", " - "))
        self.quest_desc_edit.setPlainText(self.quest_desc_edit.toPlainText().replace("/", " - "))
        self.quest_objective_edit.setText(self.quest_objective_edit.text().replace("/", " - "))
        self.quest_reaction_edit.setPlainText(self.quest_reaction_edit.toPlainText().replace("/", " - "))

    def _insert_quest_reaction_token(self, token: str) -> None:
        cursor = self.quest_reaction_edit.textCursor()
        cursor.insertText(token)
        self.quest_reaction_edit.setTextCursor(cursor)
        self.quest_reaction_edit.setFocus()

    def _insert_quest_reaction_gendered(self) -> None:
        cursor = self.quest_reaction_edit.textCursor()
        start = cursor.position()
        cursor.insertText("{him / her}")
        cursor.setPosition(start + 1)
        cursor.setPosition(start + 4, QTextCursor.MoveMode.KeepAnchor)
        self.quest_reaction_edit.setTextCursor(cursor)
        self.quest_reaction_edit.setFocus()

    def add_new_quest(self) -> StoryQuest:
        existing = {q.slug for q in self._quests}
        num = len(self._quests) + 1
        npc = self._npc_display_name()
        title = f"Quest {num}"
        slug = _derive_unique_slug(title, existing, "quest")
        quest = StoryQuest(
            id=f"quest-{uuid.uuid4().hex[:8]}",
            slug=slug,
            quest_type="ItemDelivery",
            title=title,
            description=f"{npc} is looking for a Refined Quartz for a small project.",
            objective=f"Bring 1 Refined Quartz to {npc}.",
            target_npc="$npc",
            target_item_id="338",
            count=1,
            reaction_text="Thank you, @! This is exactly what I needed.$h",
            money_reward=500,
            can_be_cancelled=True,
            start_mode="mail",
            trigger_hearts=3,
            enabled=True,
        )
        self._quests.append(quest)
        self._selected_quest_id = quest.id
        self._sync_character_mail_quests()
        self._refresh_quest_combos()
        self._rebuild_quest_list()
        self._populate_quest_editor()
        self._refresh_tab_titles()
        self.changed.emit()
        self.contextChanged.emit()
        return quest

    def delete_selected_quest(self) -> None:
        quest = self.selected_quest()
        if quest is None:
            return
        idx = next((i for i, q in enumerate(self._quests) if q.id == quest.id), -1)
        if idx < 0:
            return
        self._quests.pop(idx)
        self._quest_slug_manual.discard(quest.id)
        if self._quests:
            self._selected_quest_id = self._quests[min(idx, len(self._quests) - 1)].id
        else:
            self._selected_quest_id = ""
        self._sync_character_mail_quests()
        self._refresh_quest_combos()
        self._rebuild_quest_list()
        self._populate_quest_editor()
        self._refresh_tab_titles()
        self.changed.emit()
        self.contextChanged.emit()

    # ------------------------------------------------------------------
    # Tab & AI Designer Hooks
    # ------------------------------------------------------------------
    def _on_tab_changed(self, _index: int) -> None:
        self.contextChanged.emit()

    def _ask_ai_mail(self) -> None:
        npc = self._npc_display_name()
        letter = self.selected_mail()
        if letter is not None:
            prompt = (
                f"Polish {npc}'s mailbox letter \"{letter.title or letter.slug}\" "
                "or suggest a fitting follow-up friendship letter."
            )
        else:
            prompt = f"Write 3 in-character mailbox letters for {npc} across friendship milestones."
        self.openDesignerRequested.emit(prompt)

    def _ask_ai_quests(self) -> None:
        npc = self._npc_display_name()
        quest = self.selected_quest()
        if quest is not None:
            prompt = (
                f"Polish {npc}'s story quest \"{quest.title or quest.slug}\", "
                "including the completion reaction line and starting letter."
            )
        else:
            prompt = f"Design a personal item delivery story quest for {npc} linked to a mailbox letter."
        self.openDesignerRequested.emit(prompt)
