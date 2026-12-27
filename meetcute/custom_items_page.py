"""Signature 16x16 Custom Items & Recipes Studio (`CustomItemsPage`).

Mounted as Tab 2 (`Signature items & recipes`) inside `Gifts`. Lets creators
design custom 16x16 Stardew Valley 1.6.15 objects (`Data/Objects`), paint or
import 16x16 PNG icons via `PixelPainterDialog`, request AI icon generation
when artwork generation is enabled, mark 1-click gift taste overrides for the
character, and attach optional Cooking or Crafting recipes with safe default
mailbox-letter unlocks (`unlock_mode="mail"`).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from functools import lru_cache
import io
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any
import uuid

from PIL import Image, UnidentifiedImageError
from PySide6.QtCore import QEvent, QPoint, QRect, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.anchors import StudioAnchor, parse_studio_anchor
from meetcute_core.custom_items import (
    CUSTOM_ITEM_SIZE,
    CustomItem,
    CustomItemBuffs,
    CustomItemError,
    CustomRecipe,
    MAX_CUSTOM_ITEM_BYTES,
    custom_item_asset_relpath,
    parse_custom_items,
    parse_custom_recipes,
    recipe_key_for,
    resolve_custom_item_path,
    serialize_custom_items,
    serialize_custom_recipes,
    unqualified_custom_item_id,
)
from meetcute_core.pixel_document import PixelDocument
from meetcute_core.pixel_layers import LayerFileError, blank_painting, open_painting, save_layers
from meetcute_core.pixel_sheets import encode_png

from .craft_icons import sparkle_icon, taste_icon
from .events.icons import event_icon
from .pixel_painter import PixelPainterDialog
from .schedule_time import install_wheel_guard
from .skin import COLORS, ui_font
from .widgets import button, label

__all__ = [
    "BUFF_ATTRIBUTE_FIELDS",
    "CUSTOM_ITEM_CATEGORIES",
    "CustomItemsPage",
    "GIFT_TASTE_PILL_OPTIONS",
    "ItemSpritePreviewWidget",
]

_VANILLA_ITEMS_FILE = Path(__file__).resolve().parent.parent / "meetcute_core" / "data" / "vanilla_items.json"
_SLUG_SAFE_RE = re.compile(r"[^A-Za-z0-9_]+")
_MAX_IMPORT_SIDE = 1024

# Human-friendly category choices mapping to Stardew 1.6 (Category int, Object Type).
CUSTOM_ITEM_CATEGORIES: tuple[tuple[str, int, str], ...] = (
    ("Cooking", -7, "Cooking"),
    ("Artisan Goods", -26, "Basic"),
    ("Flower", -80, "Basic"),
    ("Gem", -2, "Minerals"),
    ("Forage", -81, "Basic"),
    ("Keepsake / Misc", 0, "Basic"),
)

# 9 user-facing Stardew 1.6 buff attributes.
BUFF_ATTRIBUTE_FIELDS: tuple[tuple[str, str, int, int], ...] = (
    ("FarmingLevel", "Farming", -5, 10),
    ("FishingLevel", "Fishing", -5, 10),
    ("MiningLevel", "Mining", -5, 10),
    ("LuckLevel", "Luck", -5, 10),
    ("ForagingLevel", "Foraging", -5, 10),
    ("MaxStamina", "Max Stamina", -50, 200),
    ("Speed", "Speed", -3, 5),
    ("Defense", "Defense", -5, 10),
    ("Attack", "Attack", -5, 10),
)
_KNOWN_BUFF_ATTR_SET = frozenset(attr for attr, _, _, _ in BUFF_ATTRIBUTE_FIELDS)

# 1-Click Gift Taste pill bar options.
GIFT_TASTE_PILL_OPTIONS: tuple[tuple[str, str], ...] = (
    ("love", "Loved"),
    ("like", "Liked"),
    ("neutral", "Neutral"),
    ("", "Default"),
)

RECIPE_UNLOCK_CHOICES: tuple[tuple[str, str], ...] = (
    ("mail", "Delivered by a mailbox letter (recommended)"),
    ("hearts", "Unlocked at N hearts"),
    ("default", "Known from start"),
)


@lru_cache(maxsize=1)
def _vanilla_items_list() -> tuple[tuple[str, str, str], ...]:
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
            ("245", "Sugar", "Cooking"),
            ("246", "Wheat Flour", "Cooking"),
            ("388", "Wood", "Resource"),
            ("390", "Stone", "Resource"),
            ("338", "Refined Quartz", "Minerals"),
        )


def _derive_unique_slug(name: str, existing_slugs: set[str], fallback: str = "item") -> str:
    raw = _SLUG_SAFE_RE.sub("_", (name or "").strip().lower()).strip("_")
    if not raw or not raw[0].isalpha():
        raw = f"{fallback}_{raw}" if raw else fallback
    base = raw[:42]
    candidate = base
    suffix = 2
    while candidate in existing_slugs:
        candidate = f"{base[:38]}_{suffix}"
        suffix += 1
    return candidate


def _category_label(category: int, item_type: str) -> str:
    for lbl, cat_int, _ in CUSTOM_ITEM_CATEGORIES:
        if cat_int == category:
            return lbl
    if item_type == "Cooking":
        return "Cooking"
    if item_type == "Minerals":
        return "Gem"
    return "Keepsake / Misc"


def _validate_16x16_png_bytes(payload: bytes) -> None:
    if not isinstance(payload, (bytes, bytearray)) or not payload:
        raise CustomItemError("Item artwork must be a nonempty 16x16 PNG.")
    if len(payload) > MAX_CUSTOM_ITEM_BYTES:
        raise CustomItemError(f"Item PNG exceeds {MAX_CUSTOM_ITEM_BYTES} bytes.")
    try:
        with Image.open(io.BytesIO(payload)) as img:
            if img.format != "PNG":
                raise CustomItemError("Item icon must be a PNG image.")
            if getattr(img, "n_frames", 1) != 1:
                raise CustomItemError("Item icon must be a static single-frame PNG.")
            if img.size != CUSTOM_ITEM_SIZE:
                raise CustomItemError(
                    f"Item icon must be strictly 16x16 pixels (got {img.size[0]}x{img.size[1]})."
                )
    except CustomItemError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise CustomItemError(f"Could not read PNG image: {exc}") from exc


def _normalize_imported_png(payload: bytes, *, allow_resize: bool = True) -> tuple[bytes, bool]:
    """Validate and optionally nearest-neighbor resize a square PNG to 16x16 RGBA."""
    if not isinstance(payload, (bytes, bytearray)) or not payload:
        raise CustomItemError("Selected file is empty.")
    try:
        with Image.open(io.BytesIO(payload)) as img:
            if img.format != "PNG":
                raise CustomItemError("Choose a PNG image.")
            if getattr(img, "n_frames", 1) != 1:
                raise CustomItemError("Choose a static single-frame PNG.")
            w, h = img.size
            if w < 1 or h < 1 or w > _MAX_IMPORT_SIDE or h > _MAX_IMPORT_SIDE:
                raise CustomItemError(f"Image must be at most {_MAX_IMPORT_SIDE}x{_MAX_IMPORT_SIDE} pixels.")
            rgba = img.convert("RGBA")
            resized = False
            if (w, h) != CUSTOM_ITEM_SIZE:
                if not allow_resize:
                    raise CustomItemError(f"Item icon must be strictly 16x16 pixels (got {w}x{h}).")
                rgba = rgba.resize(CUSTOM_ITEM_SIZE, Image.Resampling.NEAREST)
                resized = True
            encoded = encode_png(rgba, max_bytes=MAX_CUSTOM_ITEM_BYTES)
            _validate_16x16_png_bytes(encoded)
            return encoded, resized
    except CustomItemError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise CustomItemError(f"Could not decode PNG image: {exc}") from exc


def _write_atomic_bytes(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(suffix=".png", dir=dest.parent)
    os.close(fd)
    try:
        Path(tmp_name).write_bytes(data)
        os.replace(tmp_name, dest)
    finally:
        Path(tmp_name).unlink(missing_ok=True)


class _WrapFlowLayout(QLayout):
    """Lightweight wrapping flow layout so action bars and pills never clip at 636px."""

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


class _IngredientPicker(QComboBox):
    """Compact searchable ingredient dropdown mixing vanilla + custom items."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.setMinimumWidth(0)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(6)
        self.setMaxVisibleItems(14)
        self.setAccessibleName("Recipe ingredient item")
        completer = self.completer()
        if completer is not None:
            completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
            completer.setFilterMode(Qt.MatchFlag.MatchContains)
            completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        if self.lineEdit() is not None:
            self.lineEdit().setPlaceholderText("Search ingredient…")
            self.lineEdit().installEventFilter(self)
        install_wheel_guard(self)

    def populate(self, custom_items: Sequence[CustomItem], selected_ref: str) -> None:
        with QSignalBlocker(self):
            self.clear()
            for ci in custom_items:
                ref = f"custom:{ci.slug}" if ci.slug else ci.id
                self.addItem(f"{ci.display_name or ci.slug} (Signature item)", ref)
            for vid, vname, vcat in _vanilla_items_list():
                caption = f"{vname} · {vcat}" if vcat else vname
                self.addItem(caption, vid)

            token = (selected_ref or "").strip()
            stripped = token[3:] if token.startswith("(O)") else token
            target = token
            for ci in custom_items:
                if token in (ci.id, ci.slug, f"custom:{ci.slug}") or stripped == f"{{{{ModId}}}}_{ci.slug}":
                    target = f"custom:{ci.slug}" if ci.slug else ci.id
                    break
            else:
                if self.findData(stripped) >= 0:
                    target = stripped

            idx = self.findData(target) if target else -1
            if idx < 0 and target:
                self.addItem(f"{target} (Item ID)", target)
                idx = self.count() - 1
            if idx < 0 and self.count() > 0:
                idx = 0
            self.setCurrentIndex(idx)
            if idx >= 0:
                self.setEditText(self.itemText(idx))
            if self.lineEdit() is not None:
                self.lineEdit().setCursorPosition(0)

    def selected_item_id(self) -> str:
        idx = self.currentIndex()
        if idx >= 0:
            return str(self.itemData(idx) or "")
        return self.currentText().strip()

    def eventFilter(self, watched, event) -> bool:
        if watched is self.lineEdit() and event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            idx = self.currentIndex()
            self.setEditText(self.itemText(idx) if idx >= 0 else "")
            return True
        return super().eventFilter(watched, event)


class ItemSpritePreviewWidget(QWidget):
    """Crisp integer 4x scaled (64x64) 16x16 sprite preview over checkerboard."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._pixmap: QPixmap = QPixmap()
        self._placeholder: bool = True
        self.setFixedSize(112, 84)
        self.setAccessibleName("16 by 16 item sprite preview")

    def set_sprite(self, pixmap: QPixmap | None, *, placeholder: bool = False) -> None:
        self._pixmap = pixmap if pixmap is not None else QPixmap()
        self._placeholder = bool(placeholder) or self._pixmap.isNull()
        self.update()

    def has_sprite(self) -> bool:
        return not self._placeholder and not self._pixmap.isNull()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        try:
            self._paint_preview(painter)
        finally:
            painter.end()

    def _paint_preview(self, painter: QPainter) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)

        # Primary 4x box: 64x64 pixel canvas inside 72x72 frame
        big_frame = QRect(4, 6, 72, 72)
        inner = big_frame.adjusted(4, 4, -4, -4)  # exact 64x64!
        checker_a = QColor(COLORS["checker_a"])
        checker_b = QColor(COLORS["checker_b"])
        step = 8
        for cy in range(inner.top(), inner.bottom() + 1, step):
            for cx in range(inner.left(), inner.right() + 1, step):
                even = ((cx - inner.left()) // step + (cy - inner.top()) // step) % 2 == 0
                painter.fillRect(cx, cy, step, step, checker_a if even else checker_b)

        if not self._placeholder and not self._pixmap.isNull():
            scaled4x = self._pixmap.scaled(
                64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation
            )
            painter.drawPixmap(
                inner.left() + (64 - scaled4x.width()) // 2,
                inner.top() + (64 - scaled4x.height()) // 2,
                scaled4x,
            )
            border_col = QColor(COLORS["cedar_button"])
        else:
            # Subtle 16x16 silhouette glyph for placeholder items
            glyph = event_icon("gift", 32).pixmap(32, 32)
            painter.setOpacity(0.45)
            painter.drawPixmap(inner.left() + 16, inner.top() + 16, glyph)
            painter.setOpacity(1.0)
            border_col = QColor(COLORS["warning_rule"])

        painter.setPen(QPen(border_col, 2))
        painter.drawRect(big_frame.adjusted(1, 1, -1, -1))

        # Miniature true-scale 1x (16x16) badge to the right
        mini_box = QRect(84, 24, 24, 24)
        painter.fillRect(mini_box, checker_a)
        painter.fillRect(mini_box.left() + 12, mini_box.top(), 12, 12, checker_b)
        painter.fillRect(mini_box.left(), mini_box.top() + 12, 12, 12, checker_b)
        if not self._placeholder and not self._pixmap.isNull():
            scaled1x = self._pixmap.scaled(
                16, 16, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation
            )
            painter.drawPixmap(mini_box.left() + 4, mini_box.top() + 4, scaled1x)
        painter.setPen(QPen(QColor(COLORS["rule_strong"]), 1))
        painter.drawRect(mini_box.adjusted(0, 0, -1, -1))

        caption_font = ui_font(10)
        painter.setFont(caption_font)
        painter.setPen(QColor(COLORS["muted"]))
        painter.drawText(QRect(82, 50, 28, 14), Qt.AlignmentFlag.AlignHCenter, "1x")


class _CustomItemCardDelegate(QStyledItemDelegate):
    """Crisp left-rail item card with 3x zoomed 16x16 thumbnail and amber Needs art badge."""

    def sizeHint(self, option, index) -> QSize:
        return QSize(172, 68)

    def paint(self, painter: QPainter, option, index) -> None:
        rect = option.rect.adjusted(2, 2, -2, -2)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        name = str(index.data(Qt.ItemDataRole.DisplayRole) or "Signature item")
        subtitle = str(index.data(Qt.ItemDataRole.UserRole + 1) or "")
        is_placeholder = bool(index.data(Qt.ItemDataRole.UserRole + 2))
        gift_taste = str(index.data(Qt.ItemDataRole.UserRole + 3) or "")
        pixmap = index.data(Qt.ItemDataRole.UserRole + 4)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)

        bg = QColor(COLORS["selected"] if selected else (COLORS["hover"] if hovered else COLORS["paper"]))
        border = QColor(COLORS["cedar_dark"] if selected else COLORS["rule"])
        painter.fillRect(rect, bg)
        painter.setPen(QPen(border, 1.5 if selected else 1))
        painter.drawRect(rect.adjusted(0, 0, -1, -1))

        # Exact 3x zoomed 16x16 sprite thumbnail (48x48) on checkerboard
        thumb = QRect(rect.left() + 7, rect.top() + (rect.height() - 48) // 2, 48, 48)
        ca, cb = QColor(COLORS["checker_a"]), QColor(COLORS["checker_b"])
        for ty in range(thumb.top(), thumb.bottom() + 1, 8):
            for tx in range(thumb.left(), thumb.right() + 1, 8):
                even = ((tx - thumb.left()) // 8 + (ty - thumb.top()) // 8) % 2 == 0
                painter.fillRect(tx, ty, 8, 8, ca if even else cb)
        if isinstance(pixmap, QPixmap) and not pixmap.isNull() and not is_placeholder:
            scaled3x = pixmap.scaled(
                48, 48, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation
            )
            painter.drawPixmap(thumb.left(), thumb.top(), scaled3x)
        else:
            painter.setOpacity(0.45)
            painter.drawPixmap(thumb.left() + 12, thumb.top() + 12, event_icon("gift", 24).pixmap(24, 24))
            painter.setOpacity(1.0)
        painter.setPen(QPen(QColor(COLORS["warning_rule"] if is_placeholder else COLORS["rule_strong"]), 1))
        painter.drawRect(thumb.adjusted(0, 0, -1, -1))

        tx = thumb.right() + 8
        tw = max(20, rect.right() - tx - 6)

        title_font = ui_font(12, semibold=True)
        sub_font = ui_font(11)
        badge_font = ui_font(10, bold=True)

        painter.setFont(title_font)
        painter.setPen(QColor(COLORS["text"]))
        painter.drawText(
            QRect(tx, rect.top() + 6, tw, 17),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            QFontMetrics(title_font).elidedText(name, Qt.TextElideMode.ElideRight, tw),
        )

        painter.setFont(sub_font)
        painter.setPen(QColor(COLORS["muted"]))
        painter.drawText(
            QRect(tx, rect.top() + 24, tw, 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            QFontMetrics(sub_font).elidedText(subtitle, Qt.TextElideMode.ElideRight, tw),
        )

        # Badges row (Needs art / Loved / Liked / Neutral)
        bx = tx
        by = rect.top() + 43
        if is_placeholder:
            btxt = "Needs art"
            bw = min(tw, QFontMetrics(badge_font).horizontalAdvance(btxt) + 10)
            brect = QRect(bx, by, bw, 16)
            painter.fillRect(brect, QColor(COLORS["warning_soft"]))
            painter.setPen(QPen(QColor(COLORS["warning_rule"]), 1))
            painter.drawRect(brect.adjusted(0, 0, -1, -1))
            painter.setFont(badge_font)
            painter.setPen(QColor(COLORS["warning"]))
            painter.drawText(brect, Qt.AlignmentFlag.AlignCenter, btxt)
            bx = brect.right() + 5

        if gift_taste in ("love", "like", "neutral") and rect.right() - bx > 36:
            t_labels = {"love": "Loved", "like": "Liked", "neutral": "Neutral"}
            t_bgs = {"love": COLORS["accent_soft"], "like": COLORS["success_soft"], "neutral": COLORS["highlight"]}
            t_rules = {"love": COLORS["accent_rule"], "like": COLORS["success_rule"], "neutral": COLORS["rule"]}
            t_inks = {"love": COLORS["accent_text"], "like": COLORS["success"], "neutral": COLORS["muted"]}
            ttxt = t_labels[gift_taste]
            bw = min(rect.right() - bx - 4, QFontMetrics(badge_font).horizontalAdvance(ttxt) + 10)
            if bw >= 30:
                brect = QRect(bx, by, bw, 16)
                painter.fillRect(brect, QColor(t_bgs[gift_taste]))
                painter.setPen(QPen(QColor(t_rules[gift_taste]), 1))
                painter.drawRect(brect.adjusted(0, 0, -1, -1))
                painter.setFont(badge_font)
                painter.setPen(QColor(t_inks[gift_taste]))
                painter.drawText(
                    brect,
                    Qt.AlignmentFlag.AlignCenter,
                    QFontMetrics(badge_font).elidedText(ttxt, Qt.TextElideMode.ElideRight, bw - 4),
                )
        painter.restore()


class CustomItemsPage(QWidget):
    """Signature 16x16 Custom Items & Recipes Studio (Tab 2 inside `Gifts`)."""

    changed = Signal()
    contextChanged = Signal()
    openDesignerRequested = Signal(str)
    generateItemArtworkRequested = Signal(str, str)  # (item_id, description)
    createUnlockLetterRequested = Signal(str, str)  # (recipe_key, recipe_kind)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAccessibleName("Signature items and recipes studio")
        self._loading: bool = False
        self._artwork_enabled: bool = True
        self._document: dict[str, Any] = {}
        self._character: dict[str, Any] = {}
        self._project_file: Path | None = None
        self._project_root: Path | None = None
        self._game_root: Path | None = None

        self._items: list[CustomItem] = []
        self._recipes: list[CustomRecipe] = []
        self._selected_item_id: str = ""
        self._slug_manual: set[str] = set()
        self._pending_sprite_bytes: dict[str, bytes] = {}
        self._pending_layer_docs: dict[str, PixelDocument] = {}
        self._ingredient_rows: list[tuple[QWidget, _IngredientPicker, QSpinBox]] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 4, 0, 0)
        root.setSpacing(8)

        # Full-width top header bar (single primary green CTA)
        top_bar = QWidget()
        top_flow = _WrapFlowLayout(top_bar, h_spacing=6, v_spacing=4)
        self.new_item_btn = button("+ New signature item", self.add_new_item, "primary")
        self.new_item_btn.setAccessibleName("Create a new signature item")
        self.delete_item_btn = button("Delete", self.delete_selected_item, "danger")
        self.ask_ai_btn = button("Ask AI", self._ask_ai_items, "quiet")
        self.ask_ai_btn.setIcon(sparkle_icon(14))
        self.ask_ai_btn.setToolTip("Ask AI Designer to design custom signature items and recipes.")
        self.summary_label = label("No signature items yet", "hint")
        top_flow.addWidget(self.new_item_btn)
        top_flow.addWidget(self.delete_item_btn)
        top_flow.addWidget(self.ask_ai_btn)
        top_flow.addWidget(self.summary_label)
        root.addWidget(top_bar)

        # Status notice banner (for import / painter errors)
        self.notice_label = label("", "notice", True)
        self.notice_label.setVisible(False)
        root.addWidget(self.notice_label)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)

        # Left card list
        left = QWidget()
        left.setMinimumWidth(174)
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 4, 0)
        left_lay.setSpacing(6)
        self.item_list = QListWidget()
        self.item_list.setItemDelegate(_CustomItemCardDelegate(self.item_list))
        self.item_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.item_list.setAccessibleName("Signature items list")
        self.item_list.currentRowChanged.connect(self._on_item_row_changed)
        left_lay.addWidget(self.item_list, 1)
        self.splitter.addWidget(left)

        # Right editor stack
        self.right_stack = QStackedWidget()
        self.right_stack.setMinimumWidth(0)
        self.right_stack.addWidget(self._build_empty_state())
        self.right_stack.addWidget(self._build_editor_scroll())
        self.splitter.addWidget(self.right_stack)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        root.addWidget(self.splitter, 1)

        self._apply_responsive_layout()

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_empty_state(self) -> QWidget:
        box = QFrame()
        box.setObjectName("card")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(10)
        lay.addWidget(label("No signature items yet", "sectionTitle"))
        lay.addWidget(
            label(
                "Create bespoke 16x16 Stardew Valley keepsakes, teas, dishes, or crafts. "
                "Paint icons right here, mark them as Loved gifts in one click, and attach optional recipes.",
                "muted",
                True,
            )
        )
        lay.addStretch(1)
        return box

    def _build_editor_scroll(self) -> QWidget:
        self.detail_scroll = QScrollArea()
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.detail_scroll.setFrameShape(QFrame.Shape.NoFrame)

        host = QWidget()
        host.setMinimumWidth(0)
        form = QVBoxLayout(host)
        form.setContentsMargins(4, 0, 6, 10)
        form.setSpacing(10)

        # Card 1: 16x16 Sprite Preview & Identity
        self.sprite_card = QFrame()
        self.sprite_card.setObjectName("card")
        s_lay = QVBoxLayout(self.sprite_card)
        s_lay.setContentsMargins(12, 10, 12, 10)
        s_lay.setSpacing(8)

        art_hdr = QHBoxLayout()
        art_hdr.setSpacing(6)
        art_hdr.addWidget(label("16×16 item sprite & identity", "fieldLabel"))
        art_hdr.addStretch(1)
        self.needs_art_badge = label("Needs art", "badge")
        self.needs_art_badge.setProperty("tone", "warning")
        art_hdr.addWidget(self.needs_art_badge)
        s_lay.addLayout(art_hdr)

        art_row = QHBoxLayout()
        art_row.setSpacing(10)
        self.sprite_preview = ItemSpritePreviewWidget()
        art_row.addWidget(self.sprite_preview, 0, Qt.AlignmentFlag.AlignTop)

        art_right = QVBoxLayout()
        art_right.setSpacing(6)
        self.art_brief_note = label("", "hint", True)
        self.art_brief_note.setVisible(False)
        art_right.addWidget(self.art_brief_note)

        art_btns = QWidget()
        art_flow = _WrapFlowLayout(art_btns, h_spacing=6, v_spacing=5)
        self.paint_btn = button("Paint 16×16…", self.open_pixel_painter)
        self.paint_btn.setIcon(event_icon("palette", 14))
        self.paint_btn.setAccessibleName("Paint 16 by 16 pixel sprite")
        self.import_png_btn = button("Import PNG…", self._choose_and_import_png)
        self.import_png_btn.setIcon(event_icon("folder", 14))
        self.import_png_btn.setAccessibleName("Import 16 by 16 PNG sprite")
        self.generate_art_btn = button("Generate with AI", self._request_ai_artwork)
        self.generate_art_btn.setIcon(sparkle_icon(14))
        self.generate_art_btn.setAccessibleName("Generate 16 by 16 sprite with AI")
        art_flow.addWidget(self.paint_btn)
        art_flow.addWidget(self.import_png_btn)
        art_flow.addWidget(self.generate_art_btn)
        art_right.addWidget(art_btns)
        art_right.addStretch(1)
        art_row.addLayout(art_right, 1)
        s_lay.addLayout(art_row)

        s_lay.addWidget(label("Display name", "fieldLabel"))
        self.name_edit = QLineEdit()
        self.name_edit.setMinimumWidth(0)
        self.name_edit.setPlaceholderText("e.g. Silverleaf Tea")
        self.name_edit.setAccessibleName("Custom item display name")
        self.name_edit.textChanged.connect(self._on_name_changed)
        s_lay.addWidget(self.name_edit)

        slug_bar = QHBoxLayout()
        slug_bar.setSpacing(6)
        self.slug_toggle_btn = QToolButton()
        self.slug_toggle_btn.setObjectName("painterToggle")
        self.slug_toggle_btn.setCheckable(True)
        self.slug_toggle_btn.setText("Item ID")
        self.slug_toggle_btn.toggled.connect(self._toggle_slug_editor)
        self.slug_summary = label("", "hint")
        slug_bar.addWidget(self.slug_toggle_btn)
        slug_bar.addWidget(self.slug_summary, 1)
        s_lay.addLayout(slug_bar)

        self.slug_edit = QLineEdit()
        self.slug_edit.setMinimumWidth(0)
        self.slug_edit.setPlaceholderText("Auto-derived slug (letters, digits, underscores)")
        self.slug_edit.setAccessibleName("Custom item slug")
        self.slug_edit.textEdited.connect(self._on_slug_edited)
        self.slug_edit.setVisible(False)
        s_lay.addWidget(self.slug_edit)

        s_lay.addWidget(label("Tooltip description", "fieldLabel"))
        self.desc_edit = QPlainTextEdit()
        self.desc_edit.setMinimumWidth(0)
        self.desc_edit.setMinimumHeight(64)
        self.desc_edit.setMaximumHeight(104)
        self.desc_edit.setPlaceholderText("Shown in Stardew's inventory hover card.")
        self.desc_edit.setAccessibleName("Custom item description")
        self.desc_edit.textChanged.connect(self._on_item_field_changed)
        s_lay.addWidget(self.desc_edit)
        form.addWidget(self.sprite_card)

        # Card 2: Properties, Edibility & Optional Collapsible Buffs
        prop_card = QFrame()
        prop_card.setObjectName("card")
        p_lay = QVBoxLayout(prop_card)
        p_lay.setContentsMargins(12, 10, 12, 10)
        p_lay.setSpacing(8)
        p_lay.addWidget(label("Category, price & edibility", "fieldLabel"))

        cat_grid = QGridLayout()
        cat_grid.setContentsMargins(0, 0, 0, 0)
        cat_grid.setHorizontalSpacing(10)
        cat_grid.setVerticalSpacing(4)
        cat_grid.addWidget(label("Category", "hint"), 0, 0)
        cat_grid.addWidget(label("Sell price", "hint"), 0, 1)

        self.category_combo = QComboBox()
        self.category_combo.setMinimumWidth(0)
        self.category_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.category_combo.setMinimumContentsLength(6)
        self.category_combo.setAccessibleName("Custom item category")
        for cname, cat_int, obj_type in CUSTOM_ITEM_CATEGORIES:
            self.category_combo.addItem(cname, (cat_int, obj_type))
        install_wheel_guard(self.category_combo)
        self.category_combo.currentIndexChanged.connect(self._on_item_field_changed)
        cat_grid.addWidget(self.category_combo, 1, 0)

        self.price_spin = QSpinBox()
        self.price_spin.setRange(0, 100000)
        self.price_spin.setSuffix(" g")
        self.price_spin.setAccessibleName("Custom item sell price")
        install_wheel_guard(self.price_spin)
        self.price_spin.valueChanged.connect(self._on_item_field_changed)
        cat_grid.addWidget(self.price_spin, 1, 1)
        cat_grid.setColumnStretch(0, 3)
        cat_grid.setColumnStretch(1, 2)
        p_lay.addLayout(cat_grid)

        # Inedible / Food / Drink segmented toggle
        consume_wrap = QWidget()
        consume_flow = _WrapFlowLayout(consume_wrap, h_spacing=6, v_spacing=4)
        self.consume_group = QButtonGroup(self)
        self.consume_group.setExclusive(True)
        self.consume_buttons: dict[str, QPushButton] = {}
        for mode_key, mode_label in (("inedible", "Inedible"), ("food", "Edible food"), ("drink", "Drink")):
            btn = QPushButton(mode_label)
            btn.setCheckable(True)
            btn.setAutoDefault(False)
            btn.setDefault(False)
            btn.clicked.connect(lambda _=False, mk=mode_key: self._on_consume_mode_clicked(mk))
            self.consume_group.addButton(btn)
            self.consume_buttons[mode_key] = btn
            consume_flow.addWidget(btn)
        p_lay.addWidget(consume_wrap)

        # Edibility + Energy/Health readout + collapsible Buffs
        self.edible_panel = QWidget()
        ed_lay = QVBoxLayout(self.edible_panel)
        ed_lay.setContentsMargins(0, 2, 0, 0)
        ed_lay.setSpacing(6)

        ed_row = QHBoxLayout()
        ed_row.setSpacing(8)
        ed_row.addWidget(label("Edibility:", "hint"))
        self.edibility_spin = QSpinBox()
        self.edibility_spin.setRange(0, 500)
        self.edibility_spin.setValue(30)
        self.edibility_spin.setAccessibleName("Item edibility value")
        install_wheel_guard(self.edibility_spin)
        self.edibility_spin.valueChanged.connect(self._on_item_field_changed)
        ed_row.addWidget(self.edibility_spin)
        self.energy_health_label = label("Restores +75 Energy, +33 Health", "hint", True)
        ed_row.addWidget(self.energy_health_label, 1)
        ed_lay.addLayout(ed_row)

        self.buffs_toggle_btn = QToolButton()
        self.buffs_toggle_btn.setObjectName("painterToggle")
        self.buffs_toggle_btn.setCheckable(True)
        self.buffs_toggle_btn.setText("Food / drink buffs (None)")
        self.buffs_toggle_btn.toggled.connect(self._toggle_buffs_drawer)
        ed_lay.addWidget(self.buffs_toggle_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self.buffs_drawer = QFrame()
        self.buffs_drawer.setObjectName("panel")
        b_lay = QVBoxLayout(self.buffs_drawer)
        b_lay.setContentsMargins(8, 8, 8, 8)
        b_lay.setSpacing(6)
        b_grid = QGridLayout()
        b_grid.setContentsMargins(0, 0, 0, 0)
        b_grid.setHorizontalSpacing(8)
        b_grid.setVerticalSpacing(5)
        self.buff_spins: dict[str, QSpinBox] = {}
        for idx, (attr_key, attr_label, lo, hi) in enumerate(BUFF_ATTRIBUTE_FIELDS):
            r, c = divmod(idx, 2)
            cell_w = QWidget()
            cell_l = QHBoxLayout(cell_w)
            cell_l.setContentsMargins(0, 0, 0, 0)
            cell_l.setSpacing(4)
            cell_l.addWidget(label(attr_label, "hint"))
            sp = QSpinBox()
            sp.setRange(lo, hi)
            sp.setValue(0)
            sp.setFixedWidth(78)
            sp.setAccessibleName(f"{attr_label} buff bonus")
            install_wheel_guard(sp)
            sp.valueChanged.connect(self._on_item_field_changed)
            cell_l.addWidget(sp)
            self.buff_spins[attr_key] = sp
            b_grid.addWidget(cell_w, r, c)
        b_lay.addLayout(b_grid)

        dur_row = QHBoxLayout()
        dur_row.setSpacing(8)
        dur_row.addWidget(label("Buff duration:", "hint"))
        self.buff_duration_spin = QSpinBox()
        self.buff_duration_spin.setRange(10, 3600)
        self.buff_duration_spin.setSingleStep(30)
        self.buff_duration_spin.setValue(240)
        self.buff_duration_spin.setSuffix(" sec")
        self.buff_duration_spin.setAccessibleName("Buff duration in seconds")
        install_wheel_guard(self.buff_duration_spin)
        self.buff_duration_spin.valueChanged.connect(self._on_item_field_changed)
        dur_row.addWidget(self.buff_duration_spin)
        self.buff_duration_hint = label("4m 0s", "hint")
        dur_row.addWidget(self.buff_duration_hint)
        dur_row.addStretch(1)
        b_lay.addLayout(dur_row)
        self.buffs_drawer.setVisible(False)
        ed_lay.addWidget(self.buffs_drawer)
        p_lay.addWidget(self.edible_panel)

        self.exclude_perfection_check = QCheckBox("Exclude from Perfection && Cart")
        self.exclude_perfection_check.setToolTip(
            "Keeps this signature item out of Stardew Valley's Perfection shipping requirement and random Traveling Cart stock."
        )
        self.exclude_perfection_check.setChecked(True)
        self.exclude_perfection_check.toggled.connect(self._on_item_field_changed)
        p_lay.addWidget(self.exclude_perfection_check)
        form.addWidget(prop_card)

        # Card 3: 1-Click Gift Integration
        gift_card = QFrame()
        gift_card.setObjectName("card")
        g_lay = QVBoxLayout(gift_card)
        g_lay.setContentsMargins(12, 10, 12, 10)
        g_lay.setSpacing(6)
        self.gift_taste_heading = label("Gift taste for this character", "fieldLabel")
        g_lay.addWidget(self.gift_taste_heading)
        g_lay.addWidget(
            label("Pick how this character reacts when gifted this signature item (1-click sync).", "hint", True)
        )
        pill_wrap = QWidget()
        pill_flow = _WrapFlowLayout(pill_wrap, h_spacing=6, v_spacing=5)
        self.gift_taste_group = QButtonGroup(self)
        self.gift_taste_group.setExclusive(True)
        self.gift_taste_buttons: dict[str, QPushButton] = {}
        for taste_key, taste_label in GIFT_TASTE_PILL_OPTIONS:
            pill = QPushButton(taste_label)
            pill.setCheckable(True)
            pill.setAutoDefault(False)
            pill.setDefault(False)
            if taste_key in ("love", "like", "neutral"):
                pill.setIcon(taste_icon(taste_key, 14))
            pill.setAccessibleName(f"Set gift taste to {taste_label}")
            pill.clicked.connect(lambda _=False, tk=taste_key: self._on_gift_taste_clicked(tk))
            self.gift_taste_group.addButton(pill)
            self.gift_taste_buttons[taste_key] = pill
            pill_flow.addWidget(pill)
        g_lay.addWidget(pill_wrap)
        form.addWidget(gift_card)

        # Card 4: Optional Recipe Card
        self.recipe_card = QFrame()
        self.recipe_card.setObjectName("card")
        rc_lay = QVBoxLayout(self.recipe_card)
        rc_lay.setContentsMargins(12, 10, 12, 10)
        rc_lay.setSpacing(8)

        self.include_recipe_check = QCheckBox("Include a recipe for this item")
        self.include_recipe_check.toggled.connect(self._on_include_recipe_toggled)
        rc_lay.addWidget(self.include_recipe_check)

        self.recipe_body = QWidget()
        rb_lay = QVBoxLayout(self.recipe_body)
        rb_lay.setContentsMargins(0, 2, 0, 0)
        rb_lay.setSpacing(8)

        kind_wrap = QWidget()
        kind_flow = _WrapFlowLayout(kind_wrap, h_spacing=6, v_spacing=4)
        self.recipe_kind_group = QButtonGroup(self)
        self.recipe_kind_group.setExclusive(True)
        self.recipe_kind_buttons: dict[str, QPushButton] = {}
        for rk, rlabel in (("cooking", "Cooking recipe"), ("crafting", "Crafting recipe")):
            btn = QPushButton(rlabel)
            btn.setCheckable(True)
            btn.setAutoDefault(False)
            btn.setDefault(False)
            btn.clicked.connect(lambda _=False, k=rk: self._on_recipe_kind_clicked(k))
            self.recipe_kind_group.addButton(btn)
            self.recipe_kind_buttons[rk] = btn
            kind_flow.addWidget(btn)
        rb_lay.addWidget(kind_wrap)

        # Ingredients list
        ing_hdr = QHBoxLayout()
        ing_hdr.setSpacing(8)
        ing_hdr.addWidget(label("Ingredients", "fieldLabel"))
        ing_hdr.addStretch(1)
        self.add_ingredient_btn = button("+ Add ingredient", self._add_ingredient_row)
        ing_hdr.addWidget(self.add_ingredient_btn)
        rb_lay.addLayout(ing_hdr)

        self.ingredients_container = QWidget()
        self.ingredients_layout = QVBoxLayout(self.ingredients_container)
        self.ingredients_layout.setContentsMargins(0, 0, 0, 0)
        self.ingredients_layout.setSpacing(6)
        rb_lay.addWidget(self.ingredients_container)

        # Yield + Station row
        ys_row = QWidget()
        ys_flow = _WrapFlowLayout(ys_row, h_spacing=10, v_spacing=5)
        self.recipe_yield_spin = QSpinBox()
        self.recipe_yield_spin.setRange(1, 99)
        self.recipe_yield_spin.setPrefix("Yield: ")
        self.recipe_yield_spin.setAccessibleName("Recipe yield count")
        install_wheel_guard(self.recipe_yield_spin)
        self.recipe_yield_spin.valueChanged.connect(self._on_recipe_field_changed)
        ys_flow.addWidget(self.recipe_yield_spin)

        self.recipe_station_combo = QComboBox()
        self.recipe_station_combo.setMinimumWidth(0)
        self.recipe_station_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.recipe_station_combo.setAccessibleName("Crafting station")
        self.recipe_station_combo.addItem("Craft anywhere (Field)", "Field")
        self.recipe_station_combo.addItem("Craft at Home", "Home")
        install_wheel_guard(self.recipe_station_combo)
        self.recipe_station_combo.currentIndexChanged.connect(self._on_recipe_field_changed)
        ys_flow.addWidget(self.recipe_station_combo)
        rb_lay.addWidget(ys_row)

        # Unlock mode (Default = mail to avoid 1.6 auto-mail trap!)
        rb_lay.addWidget(label("How players learn this recipe", "hint"))
        self.recipe_unlock_combo = QComboBox()
        self.recipe_unlock_combo.setMinimumWidth(0)
        self.recipe_unlock_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.recipe_unlock_combo.setMinimumContentsLength(6)
        self.recipe_unlock_combo.setAccessibleName("Recipe unlock mode")
        for ukey, ulabel in RECIPE_UNLOCK_CHOICES:
            self.recipe_unlock_combo.addItem(ulabel, ukey)
        install_wheel_guard(self.recipe_unlock_combo)
        self.recipe_unlock_combo.currentIndexChanged.connect(self._on_recipe_field_changed)
        rb_lay.addWidget(self.recipe_unlock_combo)

        unlock_extra = QHBoxLayout()
        unlock_extra.setSpacing(8)
        self.recipe_hearts_spin = QSpinBox()
        self.recipe_hearts_spin.setRange(1, 14)
        self.recipe_hearts_spin.setPrefix("At ")
        self.recipe_hearts_spin.setSuffix(" hearts")
        self.recipe_hearts_spin.setAccessibleName("Recipe unlock hearts")
        install_wheel_guard(self.recipe_hearts_spin)
        self.recipe_hearts_spin.valueChanged.connect(self._on_recipe_field_changed)
        unlock_extra.addWidget(self.recipe_hearts_spin)

        self.create_unlock_letter_btn = button("Create unlock letter", self._emit_create_unlock_letter, "quiet")
        unlock_extra.addWidget(self.create_unlock_letter_btn)
        unlock_extra.addStretch(1)
        rb_lay.addLayout(unlock_extra)

        self.recipe_unlock_hint = label("", "hint", True)
        rb_lay.addWidget(self.recipe_unlock_hint)

        self.recipe_body.setVisible(False)
        rc_lay.addWidget(self.recipe_body)
        form.addWidget(self.recipe_card)

        form.addStretch(1)
        self.detail_scroll.setWidget(host)
        return self.detail_scroll

    # ------------------------------------------------------------------
    # Responsive Width Handling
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
            left_w = 180
        elif w < 960:
            left_w = 212
        else:
            left_w = 248
        self.splitter.setSizes([left_w, max(360, w - left_w - 14)])

    # ------------------------------------------------------------------
    # Public Bridge API
    # ------------------------------------------------------------------
    def set_artwork_enabled(self, enabled: bool) -> None:
        self._artwork_enabled = bool(enabled)
        self.generate_art_btn.setVisible(self._artwork_enabled)

    def is_artwork_enabled(self) -> bool:
        return self._artwork_enabled

    def _npc_display_name(self) -> str:
        return str(self._character.get("name") or self._character.get("internal_name") or "this character").strip() or "this character"

    def _set_notice(self, text: str = "", *, tone: str = "warning") -> None:
        self.notice_label.setText(text)
        if self.notice_label.property("tone") != tone:
            self.notice_label.setProperty("tone", tone)
            style = self.notice_label.style()
            if style is not None:
                style.unpolish(self.notice_label)
                style.polish(self.notice_label)
        self.notice_label.setVisible(bool(text))

    def load_document(
        self,
        document: Mapping[str, Any],
        *,
        project_file: str | Path | None = None,
        game_root: str | Path | None = None,
    ) -> None:
        """Load custom signature items and recipes cleanly without emitting ``changed``."""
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

            self._items = list(parse_custom_items(self._character.get("custom_items")))
            self._recipes = list(parse_custom_recipes(self._character.get("custom_recipes")))

            if self._project_root is not None and self._pending_sprite_bytes:
                self.flush_pending_assets(self._project_root)

            if not any(it.id == self._selected_item_id for it in self._items):
                self._selected_item_id = self._items[0].id if self._items else ""

            self.gift_taste_heading.setText(f"Gift taste for {self._npc_display_name()}")
            self.generate_art_btn.setVisible(self._artwork_enabled)
            self._set_notice("")
            self._rebuild_item_list()
            self._populate_editor()
        finally:
            self._loading = False
        self.contextChanged.emit()

    def flush_pending_assets(
        self,
        project_root: str | Path | None = None,
        *,
        document: dict[str, Any] | None = None,
    ) -> int:
        """Write staged in-memory 16x16 item PNGs to ``project_root/custom_items/<slug>.png``."""
        root = Path(project_root) if project_root is not None else self._project_root
        if root is None or not self._pending_sprite_bytes:
            return 0
        self._project_root = root
        written = 0
        for relpath, png_bytes in list(self._pending_sprite_bytes.items()):
            try:
                _validate_16x16_png_bytes(png_bytes)
                dest = resolve_custom_item_path(root, relpath)
            except CustomItemError:
                continue
            if dest is None:
                continue
            _write_atomic_bytes(dest, png_bytes)
            layer_doc = self._pending_layer_docs.pop(relpath, None)
            if layer_doc is not None:
                try:
                    save_layers(root, layer_doc, png_bytes)
                except LayerFileError:
                    pass
            self._pending_sprite_bytes.pop(relpath, None)
            written += 1
        if written > 0 and isinstance(document, dict):
            char = document.get("character") if isinstance(document.get("character"), dict) else document
            char["custom_items"] = serialize_custom_items(self._items)
        return written

    def workspace_context_fragment(self) -> dict[str, Any]:
        selected = self.selected_item()
        placeholders = tuple(
            ("custom_item", it.id, it.display_name or it.slug)
            for it in self._items
            if it.placeholder
        )[:5]
        return {
            "subtab": "custom_items",
            "selected_custom_item_id": selected.id if selected is not None else "",
            "selected_custom_item_name": (selected.display_name or selected.slug) if selected is not None else "",
            "custom_item_count": len(self._items),
            "placeholders": placeholders,
        }

    def focus_anchor(self, anchor: str | StudioAnchor) -> bool:
        parsed = anchor if isinstance(anchor, StudioAnchor) else parse_studio_anchor(anchor)
        if parsed is None or parsed.scheme != "item":
            return False
        if not parsed.target_id:
            return True
        target = parsed.target_id
        matched_idx = -1
        for idx, item in enumerate(self._items):
            if target in (item.id, item.slug, f"custom:{item.slug}") or (
                item.slug and target.endswith(f"_{item.slug}")
            ):
                matched_idx = idx
                break
        if matched_idx < 0:
            return False
        self._selected_item_id = self._items[matched_idx].id
        self.item_list.setCurrentRow(matched_idx)
        self._populate_editor()
        self.contextChanged.emit()

        if parsed.action == "recipe":
            self.detail_scroll.ensureWidgetVisible(self.recipe_card)
            self.include_recipe_check.setFocus()
            return True
        if parsed.action == "paint":
            self.open_pixel_painter()
            return True
        if parsed.action == "gen":
            if self._artwork_enabled:
                self._request_ai_artwork()
            else:
                self.open_pixel_painter()
            return True
        self.detail_scroll.verticalScrollBar().setValue(0)
        return True

    def refresh_from_external_edit(
        self,
        document: Mapping[str, Any],
        *,
        project_file: str | Path | None = None,
        game_root: str | Path | None = None,
        receipt: Mapping[str, Any] | None = None,
    ) -> None:
        prev_id = self._selected_item_id
        prev_scroll = self.detail_scroll.verticalScrollBar().value()
        self.load_document(
            document,
            project_file=project_file if project_file is not None else self._project_file,
            game_root=game_root if game_root is not None else self._game_root,
        )
        focused = False
        if isinstance(receipt, Mapping):
            anchor = receipt.get("anchor")
            if isinstance(anchor, str) and anchor.strip():
                parsed = parse_studio_anchor(anchor)
                # Avoid launching modal painter dialogs on passive external refresh receipts
                if parsed is not None and parsed.scheme == "item" and parsed.action not in ("paint", "gen"):
                    focused = self.focus_anchor(parsed)
                elif parsed is not None and parsed.scheme == "item" and parsed.target_id:
                    focused = self.focus_anchor(f"item:{parsed.target_id}")
            if not focused and receipt.get("item_id"):
                focused = self.focus_anchor(f"item:{receipt['item_id']}")
        if not focused and any(it.id == prev_id for it in self._items):
            self._selected_item_id = prev_id
            for idx, it in enumerate(self._items):
                if it.id == prev_id:
                    with QSignalBlocker(self.item_list):
                        self.item_list.setCurrentRow(idx)
                    break
            self._populate_editor()
            self.detail_scroll.verticalScrollBar().setValue(prev_scroll)

    def selected_item(self) -> CustomItem | None:
        for it in self._items:
            if it.id == self._selected_item_id:
                return it
        return None

    def recipe_for_item(self, item: CustomItem | None) -> CustomRecipe | None:
        if item is None:
            return None
        for rec in self._recipes:
            if rec.item_id in (item.id, item.slug):
                return rec
        return None

    # ------------------------------------------------------------------
    # Sprite Resolution, Painting & Import
    # ------------------------------------------------------------------
    def _sprite_bytes_for(self, item: CustomItem) -> bytes | None:
        rel = item.sprite_ref if isinstance(item.sprite_ref, str) else None
        if isinstance(item.sprite_ref, Mapping):
            sel = str(item.sprite_ref.get("selected", "original") or "original")
            rel = item.sprite_ref.get(sel) or next(
                (item.sprite_ref.get(k) for k in ("painted", "generated", "prepared", "original") if item.sprite_ref.get(k)),
                None,
            )
        if rel and rel in self._pending_sprite_bytes:
            return self._pending_sprite_bytes[rel]
        if self._project_root is not None and item.sprite_ref:
            try:
                path = resolve_custom_item_path(self._project_root, item.sprite_ref)
                if path is not None and path.is_file():
                    return path.read_bytes()
            except (CustomItemError, OSError):
                return None
        return None

    def _sprite_pixmap_for(self, item: CustomItem) -> QPixmap:
        raw = self._sprite_bytes_for(item)
        if not raw:
            return QPixmap()
        pix = QPixmap()
        pix.loadFromData(raw, "PNG")
        return pix

    def _build_pixel_painter_dialog(self, item: CustomItem) -> tuple[PixelPainterDialog, PixelDocument]:
        raw_bytes = self._sprite_bytes_for(item)
        if raw_bytes:
            try:
                doc, _ = open_painting(raw_bytes, "furniture", project_root=self._project_root)
            except (ValueError, OSError):
                doc = blank_painting("furniture", 16, 16)
        else:
            doc = blank_painting("furniture", 16, 16)
        title = item.display_name.strip() or item.slug or "Signature item"
        dlg = PixelPainterDialog(
            doc,
            kind="furniture",
            title=f"Paint {title}",
            context="16 × 16 inventory icon",
            save_text="Save 16x16 sprite",
            max_bytes=MAX_CUSTOM_ITEM_BYTES,
            validate=_validate_16x16_png_bytes,
            art_brief=item.placeholder_description,
            parent=self,
        )
        return dlg, doc

    def open_pixel_painter(self) -> bool:
        """Open ``PixelPainterDialog`` on a fixed 16x16 canvas and save the painted PNG."""
        item = self.selected_item()
        if item is None:
            return False
        dlg, doc = self._build_pixel_painter_dialog(item)
        try:
            accepted = dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_png is not None
            if not accepted:
                return False
            return self._store_item_sprite_bytes(item, dlg.result_png, layer_doc=doc)
        finally:
            dlg.deleteLater()

    def _choose_and_import_png(self) -> None:
        item = self.selected_item()
        if item is None:
            return
        start_dir = str(self._project_root) if self._project_root is not None else ""
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "Choose a 16x16 PNG sprite",
            start_dir,
            "PNG images (*.png)",
        )
        if not filename:
            return
        self.import_sprite_from_path(Path(filename))

    def import_sprite_from_path(self, path: str | Path, *, allow_resize: bool = True) -> bool:
        """Validate and import a PNG from ``path`` into the selected item's 16x16 sprite."""
        item = self.selected_item()
        if item is None:
            return False
        try:
            raw = Path(path).read_bytes()
            png_bytes, resized = _normalize_imported_png(raw, allow_resize=allow_resize)
        except (OSError, CustomItemError) as exc:
            self._set_notice(f"Could not import PNG: {exc}", tone="error")
            return False
        ok = self._store_item_sprite_bytes(item, png_bytes)
        if ok:
            if resized:
                self._set_notice("Resized imported PNG to crisp 16x16 pixels.", tone="info")
            else:
                self._set_notice("")
        return ok

    def _store_item_sprite_bytes(
        self,
        item: CustomItem,
        png_bytes: bytes,
        *,
        layer_doc: PixelDocument | None = None,
    ) -> bool:
        try:
            _validate_16x16_png_bytes(png_bytes)
            relpath = custom_item_asset_relpath(item.slug)
        except CustomItemError as exc:
            self._set_notice(str(exc), tone="error")
            return False

        if self._project_root is not None:
            try:
                dest = resolve_custom_item_path(self._project_root, relpath)
                if dest is None:
                    raise CustomItemError("Could not resolve target sprite path inside project.")
                _write_atomic_bytes(dest, png_bytes)
                if layer_doc is not None:
                    try:
                        save_layers(self._project_root, layer_doc, png_bytes)
                    except LayerFileError:
                        pass
                self._pending_sprite_bytes.pop(relpath, None)
                self._pending_layer_docs.pop(relpath, None)
            except (CustomItemError, OSError) as exc:
                self._set_notice(str(exc), tone="error")
                return False
        else:
            # Stage cleanly in memory until the project is saved to disk.
            self._pending_sprite_bytes[relpath] = bytes(png_bytes)
            if layer_doc is not None:
                self._pending_layer_docs[relpath] = layer_doc

        idx = next((i for i, it in enumerate(self._items) if it.id == item.id), -1)
        if idx < 0:
            return False
        updated = replace(item, sprite_ref=relpath, placeholder=False)
        self._slug_manual.add(item.id)
        self._items[idx] = updated
        self._sync_character_data()
        self._update_item_list_row(idx, updated)
        self._refresh_sprite_preview(updated)
        self._refresh_summary()
        self.changed.emit()
        self.contextChanged.emit()
        return True

    def _request_ai_artwork(self) -> None:
        item = self.selected_item()
        if item is None or not self._artwork_enabled:
            return
        desc = (
            item.placeholder_description.strip()
            or item.description.strip()
            or item.display_name.strip()
            or item.slug
        )
        self.generateItemArtworkRequested.emit(item.id, desc)

    # ------------------------------------------------------------------
    # Item & Recipe CRUD + Serialization
    # ------------------------------------------------------------------
    def _sync_character_data(self) -> None:
        self._character["custom_items"] = serialize_custom_items(self._items)
        self._character["custom_recipes"] = serialize_custom_recipes(self._recipes)

    def _clear_conflicting_gift_entries(self, item: CustomItem, chosen_taste: str) -> None:
        gifts = self._character.get("gifts")
        if not isinstance(gifts, dict):
            return
        tokens = {
            item.id,
            item.slug,
            f"custom:{item.slug}",
            f"{{{{ModId}}}}_{item.slug}",
            f"(O){{{{ModId}}}}_{item.slug}",
        }
        try:
            tokens.add(unqualified_custom_item_id(item.slug))
        except CustomItemError:
            pass
        for taste_key, bucket in list(gifts.items()):
            if taste_key == chosen_taste or not isinstance(bucket, list):
                continue
            filtered = [val for val in bucket if str(val).strip() not in tokens]
            if len(filtered) != len(bucket):
                gifts[taste_key] = filtered

    def _refresh_summary(self) -> None:
        total = len(self._items)
        if total == 0:
            self.summary_label.setText("No signature items yet")
            return
        needs_art = sum(1 for it in self._items if it.placeholder)
        ready = total - needs_art
        parts = [f"{total} item{'s' if total != 1 else ''}", f"{ready} ready"]
        if needs_art:
            parts.append(f"{needs_art} needs art")
        self.summary_label.setText(" · ".join(parts))

    def _rebuild_item_list(self) -> None:
        with QSignalBlocker(self.item_list):
            self.item_list.clear()
            selected_row = -1
            for idx, item in enumerate(self._items):
                row = QListWidgetItem(item.display_name or item.slug or "Signature item")
                self._apply_row_data(row, item)
                self.item_list.addItem(row)
                if item.id == self._selected_item_id:
                    selected_row = idx
            if selected_row >= 0:
                self.item_list.setCurrentRow(selected_row)
            elif self._items:
                self._selected_item_id = self._items[0].id
                self.item_list.setCurrentRow(0)
        has_sel = self.selected_item() is not None
        self.delete_item_btn.setEnabled(has_sel)
        self.right_stack.setCurrentIndex(1 if has_sel else 0)
        self._refresh_summary()

    def _apply_row_data(self, row: QListWidgetItem, item: CustomItem) -> None:
        cat_lbl = _category_label(item.category, item.item_type)
        row.setText(item.display_name or item.slug or "Signature item")
        row.setData(Qt.ItemDataRole.UserRole, item.id)
        row.setData(Qt.ItemDataRole.UserRole + 1, f"{cat_lbl} · {item.price}g")
        row.setData(Qt.ItemDataRole.UserRole + 2, item.placeholder)
        row.setData(Qt.ItemDataRole.UserRole + 3, item.gift_taste)
        row.setData(Qt.ItemDataRole.UserRole + 4, self._sprite_pixmap_for(item))

    def _update_item_list_row(self, idx: int, item: CustomItem) -> None:
        row = self.item_list.item(idx)
        if row is not None:
            self._apply_row_data(row, item)

    def _refresh_sprite_preview(self, item: CustomItem) -> None:
        pix = self._sprite_pixmap_for(item)
        self.sprite_preview.set_sprite(pix, placeholder=item.placeholder)
        self.needs_art_badge.setVisible(item.placeholder or pix.isNull())
        brief = item.placeholder_description.strip()
        if brief:
            self.art_brief_note.setText(f"Art brief: {brief}")
            self.art_brief_note.setVisible(True)
        else:
            self.art_brief_note.setVisible(False)
        self.generate_art_btn.setVisible(self._artwork_enabled)

    def _populate_editor(self) -> None:
        item = self.selected_item()
        if item is None:
            self.right_stack.setCurrentIndex(0)
            return
        self.right_stack.setCurrentIndex(1)
        was_loading = self._loading
        self._loading = True
        try:
            self._refresh_sprite_preview(item)
            self.name_edit.setText(item.display_name)
            self.slug_edit.setText(item.slug)
            self.slug_summary.setText(f"ID: {item.slug}")
            if self.desc_edit.toPlainText() != item.description:
                self.desc_edit.setPlainText(item.description)

            # Category combo
            cat_idx = -1
            for i in range(self.category_combo.count()):
                c_int, _ = self.category_combo.itemData(i)
                if c_int == item.category:
                    cat_idx = i
                    break
            if cat_idx < 0:
                cat_idx = self.category_combo.count() - 1
            self.category_combo.setCurrentIndex(cat_idx)
            self.price_spin.setValue(max(0, item.price))

            # Consume mode
            if item.edibility < 0:
                mode = "inedible"
            elif item.is_drink:
                mode = "drink"
            else:
                mode = "food"
            self.consume_buttons[mode].setChecked(True)
            self.edible_panel.setVisible(mode != "inedible")
            self.edibility_spin.setValue(max(0, item.edibility if item.edibility >= 0 else 30))
            self._update_energy_health_readout(self.edibility_spin.value())

            # Buffs
            first_buff = item.buffs[0] if item.buffs else CustomItemBuffs()
            attr_map = first_buff.attributes_dict()
            for attr_key, spin in self.buff_spins.items():
                spin.setValue(int(round(attr_map.get(attr_key, 0.0))))
            self.buff_duration_spin.setValue(max(10, first_buff.duration if first_buff.duration > 0 else 240))
            self._update_buffs_summary(first_buff)

            self.exclude_perfection_check.setChecked(item.exclude_from_shipping and item.exclude_from_random_sale)

            # 1-Click gift taste pill
            taste_key = item.gift_taste if item.gift_taste in self.gift_taste_buttons else ""
            self.gift_taste_buttons[taste_key].setChecked(True)

            # Recipe card
            rec = self.recipe_for_item(item)
            self.include_recipe_check.setChecked(rec is not None)
            self.recipe_body.setVisible(rec is not None)
            if rec is not None:
                self._populate_recipe_controls(rec)
            else:
                self._clear_ingredient_rows()
        finally:
            self._loading = was_loading

    def _update_energy_health_readout(self, edibility: int) -> None:
        energy = round(edibility * 2.5)
        health = round(energy * 0.45)
        self.energy_health_label.setText(f"Restores +{energy} Energy, +{health} Health")

    def _update_buffs_summary(self, buff: CustomItemBuffs) -> None:
        active = [
            f"{lbl} {'+' if val > 0 else ''}{int(round(val))}"
            for attr_key, lbl, _, _ in BUFF_ATTRIBUTE_FIELDS
            if (val := buff.attributes_dict().get(attr_key, 0.0)) != 0
        ]
        dur = self.buff_duration_spin.value()
        mins, secs = divmod(dur, 60)
        self.buff_duration_hint.setText(f"{mins}m {secs}s")
        if active:
            self.buffs_toggle_btn.setText(f"Buffs: {', '.join(active[:3])} ({mins}m)")
        else:
            self.buffs_toggle_btn.setText("Food / drink buffs (None)")

    def _populate_recipe_controls(self, rec: CustomRecipe) -> None:
        rk = "crafting" if rec.recipe_kind == "crafting" else "cooking"
        self.recipe_kind_buttons[rk].setChecked(True)
        self.recipe_station_combo.setVisible(rk == "crafting")
        st_idx = self.recipe_station_combo.findData(rec.station)
        self.recipe_station_combo.setCurrentIndex(st_idx if st_idx >= 0 else 0)
        self.recipe_yield_spin.setValue(max(1, rec.yield_count))

        ul_idx = self.recipe_unlock_combo.findData(rec.unlock_mode)
        self.recipe_unlock_combo.setCurrentIndex(ul_idx if ul_idx >= 0 else 0)
        self.recipe_hearts_spin.setValue(max(1, min(14, rec.unlock_hearts)))
        self._sync_recipe_unlock_ui(rec.unlock_mode)

        self._rebuild_ingredient_rows(rec.ingredients)

    def _sync_recipe_unlock_ui(self, unlock_mode: str) -> None:
        self.recipe_hearts_spin.setVisible(unlock_mode == "hearts")
        self.create_unlock_letter_btn.setVisible(unlock_mode == "mail")
        if unlock_mode == "mail":
            self.recipe_unlock_hint.setText(
                "Safe Stardew 1.6 default: waits cleanly for a mailbox letter without triggering missing auto-mail."
            )
        elif unlock_mode == "hearts":
            self.recipe_unlock_hint.setText(
                "Note: Friendship-hearts recipes use Stardew's built-in auto-mail. Mailbox letter delivery gives full control."
            )
        else:
            self.recipe_unlock_hint.setText("Players know this recipe from Day 1.")

    def _clear_ingredient_rows(self) -> None:
        for row_w, _, _ in self._ingredient_rows:
            self.ingredients_layout.removeWidget(row_w)
            row_w.hide()
            row_w.setParent(None)
            row_w.deleteLater()
        self._ingredient_rows.clear()

    def _rebuild_ingredient_rows(self, ingredients: Sequence[tuple[str, int]]) -> None:
        self._clear_ingredient_rows()
        rows_data = list(ingredients) if ingredients else [("245", 1)]
        for ing_id, qty in rows_data:
            self._append_ingredient_row_widget(ing_id, qty)

    def _append_ingredient_row_widget(self, item_id: str, qty: int) -> None:
        row_w = QWidget()
        row_l = QHBoxLayout(row_w)
        row_l.setContentsMargins(0, 0, 0, 0)
        row_l.setSpacing(6)

        picker = _IngredientPicker()
        picker.populate(self._items, item_id)
        picker.currentIndexChanged.connect(self._on_recipe_field_changed)

        qty_spin = QSpinBox()
        qty_spin.setRange(1, 99)
        qty_spin.setValue(max(1, qty))
        qty_spin.setPrefix("x")
        qty_spin.setAccessibleName("Ingredient quantity")
        install_wheel_guard(qty_spin)
        qty_spin.valueChanged.connect(self._on_recipe_field_changed)

        rm_btn = button("Remove", lambda _=False, rw=row_w: self._remove_ingredient_row(rw), "quiet")
        rm_btn.setAccessibleName("Remove ingredient")

        row_l.addWidget(picker, 1)
        row_l.addWidget(qty_spin)
        row_l.addWidget(rm_btn)
        self.ingredients_layout.addWidget(row_w)
        self._ingredient_rows.append((row_w, picker, qty_spin))

    def _add_ingredient_row(self) -> None:
        if self._loading:
            return
        item = self.selected_item()
        rec = self.recipe_for_item(item)
        default_ing = "388" if (rec is not None and rec.recipe_kind == "crafting") else "245"
        self._append_ingredient_row_widget(default_ing, 1)
        self._on_recipe_field_changed()

    def _remove_ingredient_row(self, row_widget: QWidget) -> None:
        if len(self._ingredient_rows) <= 1:
            return
        for idx, (rw, _, _) in enumerate(self._ingredient_rows):
            if rw is row_widget:
                self._ingredient_rows.pop(idx)
                self.ingredients_layout.removeWidget(rw)
                rw.hide()
                rw.setParent(None)
                rw.deleteLater()
                break
        self._on_recipe_field_changed()

    # ------------------------------------------------------------------
    # Event Handlers
    # ------------------------------------------------------------------
    def _on_item_row_changed(self, row: int) -> None:
        if self._loading or row < 0 or row >= len(self._items):
            return
        self._selected_item_id = self._items[row].id
        self._populate_editor()
        self.contextChanged.emit()

    def _toggle_slug_editor(self, checked: bool) -> None:
        self.slug_edit.setVisible(checked)

    def _toggle_buffs_drawer(self, checked: bool) -> None:
        self.buffs_drawer.setVisible(checked)

    def _on_name_changed(self, text: str) -> None:
        if self._loading:
            return
        item = self.selected_item()
        if item is not None and item.id not in self._slug_manual:
            existing = {it.slug for it in self._items if it.id != item.id}
            derived = _derive_unique_slug(text, existing, "item")
            with QSignalBlocker(self.slug_edit):
                self.slug_edit.setText(derived)
            self.slug_summary.setText(f"ID: {derived}")
        self._on_item_field_changed()

    def _on_slug_edited(self, text: str) -> None:
        if self._loading:
            return
        item = self.selected_item()
        if item is not None:
            self._slug_manual.add(item.id)
        self.slug_summary.setText(f"ID: {text.strip()}")
        self._on_item_field_changed()

    def _on_consume_mode_clicked(self, mode: str) -> None:
        if self._loading:
            return
        self.edible_panel.setVisible(mode != "inedible")
        self._on_item_field_changed()

    def _on_gift_taste_clicked(self, taste_key: str) -> None:
        if self._loading:
            return
        item = self.selected_item()
        if item is None:
            return
        idx = next((i for i, it in enumerate(self._items) if it.id == item.id), -1)
        if idx < 0:
            return
        updated = replace(item, gift_taste=taste_key)
        self._items[idx] = updated
        self._clear_conflicting_gift_entries(updated, taste_key)
        self._sync_character_data()
        self._update_item_list_row(idx, updated)
        self.changed.emit()

    def _on_item_field_changed(self, *_args) -> None:
        if self._loading:
            return
        item = self.selected_item()
        if item is None:
            return
        idx = next((i for i, it in enumerate(self._items) if it.id == item.id), -1)
        if idx < 0:
            return

        cat_data = self.category_combo.currentData()
        cat_int, obj_type = cat_data if isinstance(cat_data, tuple) else (item.category, item.item_type)

        if self.consume_buttons["inedible"].isChecked():
            edibility = -300
            is_drink = False
        elif self.consume_buttons["drink"].isChecked():
            edibility = self.edibility_spin.value()
            is_drink = True
        else:
            edibility = self.edibility_spin.value()
            is_drink = False
        self._update_energy_health_readout(self.edibility_spin.value())

        # Collect buff attributes preserving any unknown extra attributes on buff[0]
        extra_attrs: list[tuple[str, float]] = []
        base_buff = item.buffs[0] if item.buffs else CustomItemBuffs()
        for attr_k, attr_v in base_buff.attributes:
            if attr_k not in _KNOWN_BUFF_ATTR_SET:
                extra_attrs.append((attr_k, attr_v))
        edited_attrs = [
            (attr_k, float(spin.value()))
            for attr_k, spin in self.buff_spins.items()
            if spin.value() != 0
        ]
        all_attrs = tuple(edited_attrs + extra_attrs)
        new_buff = replace(
            base_buff,
            id=base_buff.id or ("Drink" if is_drink else "Food"),
            duration=self.buff_duration_spin.value(),
            attributes=all_attrs,
        )
        if edibility >= 0 and not new_buff.is_empty():
            buffs_tuple: tuple[CustomItemBuffs, ...] = (new_buff, *item.buffs[1:])
        else:
            buffs_tuple = ()
        self._update_buffs_summary(new_buff)

        exclude = self.exclude_perfection_check.isChecked()
        new_slug = self.slug_edit.text().strip() or item.slug
        updated = replace(
            item,
            slug=new_slug,
            display_name=self.name_edit.text(),
            description=self.desc_edit.toPlainText(),
            category=cat_int,
            item_type=obj_type,
            price=self.price_spin.value(),
            edibility=edibility,
            is_drink=is_drink,
            buffs=buffs_tuple,
            exclude_from_shipping=exclude,
            exclude_from_random_sale=exclude,
        )
        self._items[idx] = updated
        self._sync_character_data()
        self._update_item_list_row(idx, updated)
        self._refresh_summary()
        self.changed.emit()

    def _on_include_recipe_toggled(self, checked: bool) -> None:
        if self._loading:
            return
        item = self.selected_item()
        if item is None:
            return
        existing_idx = next((i for i, r in enumerate(self._recipes) if r.item_id in (item.id, item.slug)), -1)
        if checked:
            if existing_idx < 0:
                default_kind: Any = "cooking" if item.category in (-7, -26) or item.edibility >= 0 else "crafting"
                default_ing = ("245", 1) if default_kind == "cooking" else ("388", 5)
                rec = CustomRecipe(
                    id=f"recipe-{uuid.uuid4().hex[:8]}",
                    item_id=item.id,
                    recipe_kind=default_kind,
                    display_name=item.display_name or item.slug,
                    ingredients=(default_ing,),
                    yield_count=1,
                    unlock_mode="mail",
                    unlock_hearts=3,
                    station="Home",
                )
                self._recipes.append(rec)
            else:
                rec = self._recipes[existing_idx]
            was_loading = self._loading
            self._loading = True
            try:
                self.recipe_body.setVisible(True)
                self._populate_recipe_controls(rec)
            finally:
                self._loading = was_loading
        else:
            if existing_idx >= 0:
                self._recipes.pop(existing_idx)
            self.recipe_body.setVisible(False)
            self._clear_ingredient_rows()
        self._sync_character_data()
        self.changed.emit()

    def _on_recipe_kind_clicked(self, kind: str) -> None:
        if self._loading:
            return
        self.recipe_station_combo.setVisible(kind == "crafting")
        self._on_recipe_field_changed()

    def _on_recipe_field_changed(self, *_args) -> None:
        if self._loading:
            return
        item = self.selected_item()
        if item is None or not self.include_recipe_check.isChecked():
            return
        idx = next((i for i, r in enumerate(self._recipes) if r.item_id in (item.id, item.slug)), -1)
        if idx < 0:
            return
        rec = self._recipes[idx]
        rk: Any = "crafting" if self.recipe_kind_buttons["crafting"].isChecked() else "cooking"
        ul_mode: Any = str(self.recipe_unlock_combo.currentData() or "mail")
        self._sync_recipe_unlock_ui(ul_mode)
        station: Any = str(self.recipe_station_combo.currentData() or "Home")
        ingredients = tuple(
            (picker.selected_item_id() or "245", max(1, qty_spin.value()))
            for _, picker, qty_spin in self._ingredient_rows
        ) or (("245", 1),)
        updated = replace(
            rec,
            item_id=item.id,
            recipe_kind=rk,
            display_name=item.display_name.strip() or item.slug,
            ingredients=ingredients,
            yield_count=max(1, self.recipe_yield_spin.value()),
            unlock_mode=ul_mode,
            unlock_hearts=max(1, min(14, self.recipe_hearts_spin.value())),
            station=station,
        )
        self._recipes[idx] = updated
        self._sync_character_data()
        self.changed.emit()

    def _emit_create_unlock_letter(self) -> None:
        item = self.selected_item()
        rec = self.recipe_for_item(item)
        if item is None or rec is None:
            return
        rkey = recipe_key_for(rec, item)
        self.createUnlockLetterRequested.emit(rkey, rec.recipe_kind)

    def add_new_item(self) -> CustomItem:
        existing = {it.slug for it in self._items}
        num = len(self._items) + 1
        name = f"Signature Item {num}"
        slug = _derive_unique_slug(name, existing, "item")
        item = CustomItem(
            id=f"item-{uuid.uuid4().hex[:8]}",
            slug=slug,
            display_name=name,
            description="A handcrafted keepsake made with care.",
            category=-26,
            item_type="Basic",
            price=180,
            edibility=-300,
            is_drink=False,
            placeholder=True,
            placeholder_description="",
            gift_taste="love",
            exclude_from_shipping=True,
            exclude_from_random_sale=True,
        )
        self._items.append(item)
        self._selected_item_id = item.id
        self._sync_character_data()
        self._rebuild_item_list()
        self._populate_editor()
        self.changed.emit()
        self.contextChanged.emit()
        return item

    def delete_selected_item(self) -> None:
        item = self.selected_item()
        if item is None:
            return
        idx = next((i for i, it in enumerate(self._items) if it.id == item.id), -1)
        if idx < 0:
            return
        self._items.pop(idx)
        self._recipes = [r for r in self._recipes if r.item_id not in (item.id, item.slug)]
        self._slug_manual.discard(item.id)
        if self._items:
            self._selected_item_id = self._items[min(idx, len(self._items) - 1)].id
        else:
            self._selected_item_id = ""
        self._sync_character_data()
        self._rebuild_item_list()
        self._populate_editor()
        self.changed.emit()
        self.contextChanged.emit()

    def _ask_ai_items(self) -> None:
        npc = self._npc_display_name()
        item = self.selected_item()
        if item is not None:
            prompt = (
                f"Refine {npc}'s signature item \"{item.display_name or item.slug}\" "
                "and suggest fitting recipe ingredients and a mailbox unlock letter."
            )
        else:
            prompt = f"Design 3 thematic 16x16 signature items and recipes for {npc} and mark them as loved gifts."
        self.openDesignerRequested.emit(prompt)
