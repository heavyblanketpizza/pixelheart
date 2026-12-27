"""Aftermath Panel ("After the Curtain Falls") for Heart Events Studio.

Exposes:
- All 10 EndBehavior modes + optional Black-Screen Return Location (P-5).
- Skippable and skip_after_intro toggles for event-level aftermath, plus clean
  branch-level ending & reward editing via `load_branch_aftermath`.
- Split Guaranteed Rewards vs Branch-Only Note (MF-4) covering friendship,
  items, mail tomorrow/today, story flags, conversation topics, quests
  (add & remove), money/gold, cooking/crafting recipes (`MarkCookingRecipeKnown`
  / `MarkCraftingRecipeKnown`), and custom Stardew 1.6 trigger actions.
- Live Linked Daily Life Rules list showing conversations, routines, and
  spouse dialogue from LifePage that reference this event ID.
"""
from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPoint, QRect, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLayout,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.custom_items import (
    CustomItem,
    CustomItemError,
    parse_custom_items,
    qualified_custom_item_id,
    resolve_custom_item_path,
)
from meetcute_core.life import COLLECTIONS, normalize_life
from meetcute_core.locations import VANILLA_LOCATIONS
from meetcute_core.mail_quests import (
    MailQuestError,
    mail_key_for,
    parse_mail_letters,
    parse_story_quests,
    quest_key_for,
)
from meetcute_core.story import (
    ChoiceBranch,
    ConversationTopicGrant,
    EndBehavior,
    EventAftermath,
    FriendshipDelta,
    ItemGrant,
    StoryEvent,
)
from ..item_icons import ItemIconStore
from ..schedule_time import install_wheel_guard
from ..skin import COLORS
from ..widgets import button, label
from .icons import event_icon, event_icon_pixmap

_END_BEHAVIOR_CHOICES = (
    ("standard", "Standard exit"),
    ("dialogue", "Leave character with post-event line"),
    ("warp_out", "Warp player outside"),
    ("dialogue_warp_out", "Post-event line & warp player outside"),
    ("position", "Place player at specific tile"),
    ("invisible", "Character leaves for the day"),
    ("invisible_warp_out", "Character leaves & warp player outside"),
    ("new_day", "End the day"),
    ("bed", "Go to bed"),
    ("wedding", "Wedding finale"),
)

_QUALITY_CHOICES = (
    (0, "Normal"),
    (1, "Silver"),
    (2, "Gold"),
    (4, "Iridium"),
)

# Binary-verified Stardew 1.6.15 TriggerActions (no fake world-state MarkActionApplied or invalid removeWorldState).
_EXTENDED_EFFECT_KINDS = (
    ("money", "Money / Gold", "AddMoney"),
    ("remove_quest", "Remove Quest", "RemoveQuest"),
    ("cooking_recipe", "Cooking Recipe", "MarkCookingRecipeKnown Current"),
    ("crafting_recipe", "Crafting Recipe", "MarkCraftingRecipeKnown Current"),
    ("custom", "Custom Trigger Action", ""),
)

_LIFE_KIND_LABELS = {
    "dialogues": "Story Reaction",
    "routines": "Conditional Routine",
    "spouse_dialogue": "Marriage Dialogue",
}

_SHARED_ICON_STORE: ItemIconStore | None = None


@lru_cache(maxsize=1)
def _vanilla_item_records() -> tuple[dict[str, Any], ...]:
    path = Path(__file__).resolve().parents[2] / "meetcute_core" / "data" / "vanilla_items.json"
    if not path.is_file():
        return (
            {"id": "395", "name": "Coffee", "category": -7, "category_name": "Cooking"},
            {"id": "614", "name": "Green Tea", "category": -26, "category_name": "Artisan goods"},
            {"id": "346", "name": "Beer", "category": -26, "category_name": "Artisan goods"},
            {"id": "613", "name": "Apple", "category": -79, "category_name": "Fruit"},
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return tuple(raw.get("items", ()))
    except (OSError, ValueError):
        return ()


@lru_cache(maxsize=1)
def _vanilla_item_by_id() -> dict[str, dict[str, Any]]:
    return {str(rec["id"]): rec for rec in _vanilla_item_records() if "id" in rec}


@lru_cache(maxsize=1)
def _vanilla_item_by_name_lower() -> dict[str, dict[str, Any]]:
    return {str(rec["name"]).casefold(): rec for rec in _vanilla_item_records() if "name" in rec}


def _shared_icon_store() -> ItemIconStore:
    global _SHARED_ICON_STORE
    if _SHARED_ICON_STORE is None:
        _SHARED_ICON_STORE = ItemIconStore()
    return _SHARED_ICON_STORE


def _item_record_for_id(item_id: str) -> dict[str, Any] | None:
    clean = (item_id or "").strip()
    if not clean:
        return None
    bare = clean[3:] if clean.startswith("(") and ")" in clean[:5] else clean
    return _vanilla_item_by_id().get(bare)


def _friendly_item_name(item_id: str) -> str:
    rec = _item_record_for_id(item_id)
    if rec is not None and rec.get("name"):
        return str(rec["name"])
    return (item_id or "").strip() or "Gift item"


def _custom_item_icon(item: CustomItem, project_root: Path | None, size: int = 20) -> QIcon:
    if project_root is not None and item.sprite_ref:
        try:
            resolved = resolve_custom_item_path(project_root, item.sprite_ref)
        except CustomItemError:
            resolved = None
        if resolved is not None and resolved.is_file():
            pix = QPixmap(str(resolved))
            if not pix.isNull():
                scaled = pix.scaled(
                    size,
                    size,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.FastTransformation,
                )
                return QIcon(scaled)
    return event_icon("star", size)


def _custom_item_records(
    character: dict[str, Any] | None,
    project_root: Path | None = None,
) -> tuple[dict[str, Any], ...]:
    if not isinstance(character, dict):
        return ()
    items = parse_custom_items(character.get("custom_items"))
    records: list[dict[str, Any]] = []
    for ci in items:
        slug = (ci.slug or "").strip()
        if not slug:
            continue
        try:
            qid = qualified_custom_item_id(slug)
        except CustomItemError:
            continue
        display = (ci.display_name or "").strip() or slug
        records.append({
            "id": qid,
            "qualified_id": qid,
            "slug": slug,
            "item_id": ci.id,
            "display_name": display,
            "name": f"\u2605 {display} (Signature item)",
            "category_name": "Signature item",
            "is_custom": True,
            "custom_item": ci,
            "project_root": project_root,
        })
    return tuple(records)


def _authored_mail_choices(character: dict[str, Any] | None) -> list[tuple[str, str, str]]:
    """Return ``[(display_label, mail_key, title)]`` for authored mailbox letters."""
    if not isinstance(character, dict):
        return []
    out: list[tuple[str, str, str]] = []
    for letter in parse_mail_letters(character.get("mail")):
        slug = (letter.slug or "").strip()
        if not slug:
            continue
        try:
            key = mail_key_for(letter)
        except MailQuestError:
            continue
        title = (letter.title or "").strip() or slug
        out.append((f"{title} ({slug})", key, title))
    return out


def _authored_quest_choices(character: dict[str, Any] | None) -> list[tuple[str, str, str]]:
    """Return ``[(display_label, quest_key, title)]`` for authored story quests."""
    if not isinstance(character, dict):
        return []
    out: list[tuple[str, str, str]] = []
    for quest in parse_story_quests(character.get("quests")):
        slug = (quest.slug or "").strip()
        if not slug:
            continue
        try:
            key = quest_key_for(quest)
        except MailQuestError:
            continue
        title = (quest.title or "").strip() or slug
        out.append((f"{title} ({slug})", key, title))
    return out


class _ItemCatalogModel(QAbstractListModel):
    """Lazy-icon list model over custom signature items + Stardew's bundled item catalog."""

    def __init__(
        self,
        items: tuple[dict[str, Any], ...],
        parent=None,
        *,
        custom_items: tuple[dict[str, Any], ...] = (),
    ):
        super().__init__(parent)
        self._vanilla_items = items
        self._custom_items = custom_items
        self._items: tuple[dict[str, Any], ...] = (*custom_items, *items)
        self._icon_cache: dict[int, QIcon] = {}

    def set_custom_items(self, custom_items: tuple[dict[str, Any], ...]) -> None:
        if custom_items == self._custom_items:
            return
        self.beginResetModel()
        self._custom_items = custom_items
        self._items = (*custom_items, *self._vanilla_items)
        self._icon_cache.clear()
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._items)

    def data(self, index: QModelIndex, role: int = int(Qt.ItemDataRole.DisplayRole)) -> Any:
        if role not in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.EditRole,
            Qt.ItemDataRole.DecorationRole,
            Qt.ItemDataRole.UserRole,
            Qt.ItemDataRole.ToolTipRole,
        ):
            return None
        row = index.row()
        if not index.isValid() or not (0 <= row < len(self._items)):
            return None
        rec = self._items[row]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return str(rec.get("name") or rec.get("id") or "")
        if role == Qt.ItemDataRole.DecorationRole:
            cached = self._icon_cache.get(row)
            if cached is not None:
                return cached
            if rec.get("is_custom"):
                icon = _custom_item_icon(rec["custom_item"], rec.get("project_root"), size=20)
            else:
                icon = _shared_icon_store().icon(rec, size=20)
            self._icon_cache[row] = icon
            return icon
        if role == Qt.ItemDataRole.UserRole:
            if rec.get("is_custom"):
                return str(rec["qualified_id"])
            return f"(O){rec['id']}"
        if rec.get("is_custom"):
            return f"{rec['display_name']} ({rec['qualified_id']})"
        cat = rec.get("category_name") or ""
        return f"{rec.get('name')} ({cat})" if cat else str(rec.get("name") or "")


def _quote_recipe(value: str) -> str:
    cleaned = value.strip().strip('"').replace('"', "").strip()
    return f'"{cleaned}"' if cleaned else ""


def _unquote_recipe(value: str) -> str:
    cleaned = value.strip()
    if len(cleaned) >= 2 and cleaned[0] == '"' and cleaned[-1] == '"':
        return cleaned[1:-1].strip()
    return cleaned


def _encode_extended_action(kind: str, value: str) -> str:
    val = value.strip()
    if not val:
        return ""
    if kind == "money":
        return f"AddMoney {val}"
    if kind == "remove_quest":
        return f"RemoveQuest {val}"
    if kind == "cooking_recipe":
        quoted = _quote_recipe(val)
        return f"MarkCookingRecipeKnown Current {quoted}" if quoted else ""
    if kind == "crafting_recipe":
        quoted = _quote_recipe(val)
        return f"MarkCraftingRecipeKnown Current {quoted}" if quoted else ""
    return val


def _decode_extended_action(action: str) -> tuple[str, str]:
    text = action.strip()
    if text.startswith("AddMoney "):
        return ("money", text[len("AddMoney "):].strip())
    if text.startswith("RemoveQuest "):
        return ("remove_quest", text[len("RemoveQuest "):].strip())
    if text.startswith("MarkCookingRecipeKnown Current "):
        return ("cooking_recipe", _unquote_recipe(text[len("MarkCookingRecipeKnown Current "):]))
    if text.startswith("AddCookingRecipe "):
        return ("cooking_recipe", _unquote_recipe(text[len("AddCookingRecipe "):]))
    if text.startswith("MarkCraftingRecipeKnown Current "):
        return ("crafting_recipe", _unquote_recipe(text[len("MarkCraftingRecipeKnown Current "):]))
    if text.startswith("AddCraftingRecipe "):
        return ("crafting_recipe", _unquote_recipe(text[len("AddCraftingRecipe "):]))
    return ("custom", text)


_COMPACT_BTN_CSS = (
    f"QPushButton {{ border-image: none; background: {COLORS['paper']}; "
    f"border: 1px solid {COLORS['cedar_button']}; border-radius: 5px; "
    f"padding: 3px 7px; min-height: 24px; min-width: 0px; "
    f"font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
    f"QPushButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
    f"QPushButton:pressed {{ border-image: none; background: {COLORS['pressed']}; }}"
)


def _compact_combo(combo: QComboBox, min_chars: int = 6) -> QComboBox:
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(min_chars)
    combo.setMinimumWidth(0)
    combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    install_wheel_guard(combo)
    return combo


def _compact_btn(text: str, handler) -> QWidget:
    btn = button(text, handler)
    btn.setStyleSheet(_COMPACT_BTN_CSS)
    btn.setMinimumWidth(0)
    return btn


class _WrapFlowLayout(QLayout):
    """Lightweight wrapping flow layout so embedded checkbox rows stay single-line when wide and wrap when narrow."""

    def __init__(self, parent=None, *, h_spacing: int = 8, v_spacing: int = 3):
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
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, max(1, width), 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = effective.x()
        y = effective.y()
        line_h = 0
        for item in self._items:
            w = item.widget()
            if w is not None and w.isHidden():
                continue
            hint = item.sizeHint()
            next_x = x + hint.width() + self._h_spacing
            if next_x - self._h_spacing > effective.right() + 1 and line_h > 0:
                x = effective.x()
                y += line_h + self._v_spacing
                next_x = x + hint.width() + self._h_spacing
                line_h = 0
            if not test_only:
                max_w = max(24, effective.right() - x + 1)
                item.setGeometry(QRect(QPoint(x, y), QSize(min(hint.width(), max_w), hint.height())))
            x = next_x
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y() + m.bottom()


class AftermathPanel(QWidget):
    """After the Curtain Falls: endings, black-screen return, skip-safe rewards, and linked daily life."""

    changed = Signal()
    pickEndTileRequested = Signal()
    openLifeRuleRequested = Signal(str, str)
    addLifeRuleRequested = Signal(str, str)
    openLifeSectionRequested = Signal()
    jumpToBranchRequested = Signal()
    askAiEndingRequested = Signal()

    def __init__(self, parent=None, *, embedded: bool = False):
        super().__init__(parent)
        self._embedded = bool(embedded)
        self._event_id = ""
        self._branch_name: str | None = None
        self._character: dict[str, Any] = {}
        self._world: dict[str, Any] = {}
        self._project_root: Path | None = None
        self._custom_item_records: tuple[dict[str, Any], ...] = ()
        self._mail_choices: list[tuple[str, str, str]] = []
        self._quest_choices: list[tuple[str, str, str]] = []
        self._npc_name: str = "Your character"
        self._cast_actor_ids: list[str] = []
        self._loading = False

        self._friendships: list[FriendshipDelta] = []
        self._items: list[ItemGrant] = []
        self._mail_tomorrow: list[str] = []
        self._mail_today: list[str] = []
        self._flags: list[str] = []
        self._topics: list[ConversationTopicGrant] = []
        self._quests: list[str] = []
        self._extended: list[tuple[str, str]] = []
        self._linked_rules: list[dict[str, Any]] = []

        self.setAccessibleName("After the Curtain Falls aftermath panel")
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        page = QWidget()
        layout = QVBoxLayout(page)
        if self._embedded:
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(5)
        else:
            layout.setContentsMargins(6, 6, 8, 10)
            layout.setSpacing(10)

        head_row = QHBoxLayout()
        head_row.setContentsMargins(0, 0, 0, 0)
        head_row.setSpacing(8)
        self.heading_icon = label("", None)
        self.heading_icon.setFixedSize(16, 16)
        self.heading_icon.setPixmap(event_icon_pixmap("gift", 16))
        head_row.addWidget(self.heading_icon)
        self.heading_label = label("After the Curtain Falls", "sectionTitle")
        head_row.addWidget(self.heading_label, 1)
        layout.addLayout(head_row)

        end_card = QFrame()
        end_card.setObjectName("panel")
        ef = QFormLayout(end_card)
        if self._embedded:
            ef.setContentsMargins(8, 5, 8, 5)
            ef.setHorizontalSpacing(6)
            ef.setVerticalSpacing(3)
        else:
            ef.setContentsMargins(10, 10, 10, 10)
            ef.setSpacing(8)
        ef.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        ef.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        self.end_kind_combo = _compact_combo(QComboBox(), 6)
        self.end_kind_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.end_kind_combo.setAccessibleName("How the scene ends")
        for key, caption in _END_BEHAVIOR_CHOICES:
            self.end_kind_combo.addItem(caption, key)
        self.end_kind_combo.currentIndexChanged.connect(self._on_end_kind_changed)
        ef.addRow(label("Ends", "fieldLabel"), self.end_kind_combo)

        self.end_actor_combo = _compact_combo(QComboBox(), 8)
        self.end_actor_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.end_actor_combo.setAccessibleName("Character for post-event line or departure")
        self.end_actor_combo.currentIndexChanged.connect(self._emit_changed)
        self.end_actor_label = label("Character", "fieldLabel")
        ef.addRow(self.end_actor_label, self.end_actor_combo)

        self.end_dialogue_edit = QLineEdit()
        self.end_dialogue_edit.setMinimumWidth(0)
        self.end_dialogue_edit.setPlaceholderText("Line after the event ends…")
        self.end_dialogue_edit.setAccessibleName("Post-event character dialogue line")
        self.end_dialogue_edit.textChanged.connect(self._emit_changed)
        self.end_dialogue_label = label("Post-Event", "fieldLabel")
        ef.addRow(self.end_dialogue_label, self.end_dialogue_edit)

        self.end_pos_widget = QWidget()
        pos_lay = QHBoxLayout(self.end_pos_widget)
        pos_lay.setContentsMargins(0, 0, 0, 0)
        pos_lay.setSpacing(4)
        self.end_x_spin = QSpinBox()
        self.end_x_spin.setRange(0, 256)
        self.end_x_spin.setPrefix("X ")
        self.end_x_spin.setMinimumWidth(52)
        self.end_x_spin.setAccessibleName("Ending tile X coordinate")
        install_wheel_guard(self.end_x_spin)
        self.end_x_spin.valueChanged.connect(self._emit_changed)
        self.end_y_spin = QSpinBox()
        self.end_y_spin.setRange(0, 256)
        self.end_y_spin.setPrefix("Y ")
        self.end_y_spin.setMinimumWidth(52)
        self.end_y_spin.setAccessibleName("Ending tile Y coordinate")
        install_wheel_guard(self.end_y_spin)
        self.end_y_spin.valueChanged.connect(self._emit_changed)
        pos_lay.addWidget(self.end_x_spin, 1)
        pos_lay.addWidget(self.end_y_spin, 1)
        self.pick_tile_btn = _compact_btn("Pick on Stage", self.pickEndTileRequested.emit)
        pos_lay.addWidget(self.pick_tile_btn)
        self.end_pos_label = label("Player Tile", "fieldLabel")
        ef.addRow(self.end_pos_label, self.end_pos_widget)

        ret_box = QHBoxLayout()
        ret_box.setContentsMargins(0, 0, 0, 0)
        ret_box.setSpacing(6)
        self.use_return_loc_check = QCheckBox("Return behind black screen")
        self.use_return_loc_check.setToolTip(
            "Ideal when ending on a Cutscene Set: quietly returns the player to a Valley map before placing them."
        )
        self.use_return_loc_check.toggled.connect(self._on_return_loc_toggled)
        ret_box.addWidget(self.use_return_loc_check)
        self.return_loc_combo = _compact_combo(QComboBox(), 6)
        self.return_loc_combo.setEditable(True)
        self.return_loc_combo.setEnabled(False)
        self.return_loc_combo.setVisible(False)
        self.return_loc_combo.setAccessibleName("Black-screen return location")
        self._populate_return_locations()
        self.return_loc_combo.currentIndexChanged.connect(self._emit_changed)
        self.return_loc_combo.editTextChanged.connect(self._emit_changed)
        ret_box.addWidget(self.return_loc_combo, 1)
        ef.addRow(label("Return Map", "fieldLabel"), ret_box)

        self.skip_row_widget = QWidget()
        self.skip_row_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        if self._embedded:
            skip_lay = _WrapFlowLayout(self.skip_row_widget, h_spacing=8, v_spacing=3)
        else:
            skip_lay = QHBoxLayout(self.skip_row_widget)
            skip_lay.setContentsMargins(0, 0, 0, 0)
            skip_lay.setSpacing(8)
        self.skippable_check = QCheckBox("Allow skipping")
        self.skippable_check.setChecked(True)
        self.skippable_check.toggled.connect(self._emit_changed)
        self.skip_after_intro_check = QCheckBox("After intro fade")
        self.skip_after_intro_check.toggled.connect(self._emit_changed)
        skip_lay.addWidget(self.skippable_check)
        skip_lay.addWidget(self.skip_after_intro_check)
        if not self._embedded:
            skip_lay.addStretch(1)
        self.skip_row_label = label("Skipping", "fieldLabel")
        ef.addRow(self.skip_row_label, self.skip_row_widget)
        layout.addWidget(end_card)

        self.branch_note_frame = QFrame()
        self.branch_note_frame.setObjectName("panel")
        self.branch_note_frame.setProperty("tone", "info")
        bn_lay = QVBoxLayout(self.branch_note_frame)
        bn_lay.setContentsMargins(8, 4 if self._embedded else 8, 8, 4 if self._embedded else 8)
        bn_lay.setSpacing(3 if self._embedded else 6)
        self.branch_note_label = label(
            "Skip-safe rewards apply on every ending.",
            "hint",
            True,
        )
        bn_lay.addWidget(self.branch_note_label)
        self.jump_branch_btn = _compact_btn("Edit Branch Rewards →", self.jumpToBranchRequested.emit)
        self.jump_branch_btn.setVisible(False)
        bn_lay.addWidget(self.jump_branch_btn, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.branch_note_frame)

        rew_card = QFrame()
        rew_card.setObjectName("panel")
        rl = QVBoxLayout(rew_card)
        rl.setContentsMargins(8 if self._embedded else 10, 6 if self._embedded else 8, 8 if self._embedded else 10, 6 if self._embedded else 8)
        rl.setSpacing(4 if self._embedded else 6)
        self.rewards_heading = label("Guaranteed Rewards & Story Effects (Skip-Safe)", "fieldLabel", True)
        rl.addWidget(self.rewards_heading)

        # Already-attached rewards appear FIRST so creators immediately see granted rewards above the fold!
        self.rewards_empty_label = label("No rewards added yet — add friendship, gifts, or mail below.", "hint", True)
        rl.addWidget(self.rewards_empty_label)

        self.rewards_list = QListWidget()
        self.rewards_list.setIconSize(QSize(18, 18))
        self.rewards_list.setMaximumHeight(92 if self._embedded else 110)
        self.rewards_list.setAccessibleName("Configured aftermath rewards")
        self.rewards_list.setVisible(False)
        rl.addWidget(self.rewards_list)

        rm_row = QHBoxLayout()
        rm_row.setContentsMargins(0, 0, 0, 0)
        rm_row.setSpacing(6)
        self.ask_ai_ending_btn = _compact_btn("Suggest ending with AI", self.askAiEndingRequested.emit)
        self.ask_ai_ending_btn.setIcon(event_icon("sparkle", 12))
        self.ask_ai_ending_btn.setIconSize(QSize(12, 12))
        self.ask_ai_ending_btn.setAccessibleName("Ask AI Designer to suggest an ending and rewards")
        rm_row.addWidget(self.ask_ai_ending_btn)
        rm_row.addStretch()
        self.remove_reward_btn = _compact_btn("Remove", self._remove_selected_reward)
        self.remove_reward_btn.setAccessibleName("Remove selected reward")
        self.remove_reward_btn.setVisible(False)
        rm_row.addWidget(self.remove_reward_btn)
        rl.addLayout(rm_row)

        f_row = QHBoxLayout()
        f_row.setSpacing(4)
        self.friend_actor_combo = _compact_combo(QComboBox(), 7)
        self.friend_actor_combo.setMinimumWidth(84)
        self.friend_actor_combo.setAccessibleName("Friendship reward character")
        self.friend_amt_spin = QSpinBox()
        self.friend_amt_spin.setRange(-2500, 2500)
        self.friend_amt_spin.setSingleStep(25)
        self.friend_amt_spin.setValue(50)
        self.friend_amt_spin.setSuffix(" pts")
        self.friend_amt_spin.setMinimumWidth(68)
        if self._embedded:
            self.friend_amt_spin.setMaximumWidth(96)
        self.friend_amt_spin.setAccessibleName("Friendship points change")
        install_wheel_guard(self.friend_amt_spin)
        f_row.addWidget(label("Hearts:", "muted"))
        f_row.addWidget(self.friend_actor_combo, 1)
        f_row.addWidget(self.friend_amt_spin)
        f_row.addWidget(_compact_btn("+ Add", self._add_friendship))
        rl.addLayout(f_row)

        i_row1 = QHBoxLayout()
        i_row1.setSpacing(4)
        self._item_model = _ItemCatalogModel(_vanilla_item_records(), self)
        item_box = _compact_combo(QComboBox(), 8)
        item_box.setEditable(True)
        item_box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        item_box.setIconSize(QSize(18, 18))
        item_view = item_box.view()
        if item_view is not None and hasattr(item_view, "setUniformItemSizes"):
            item_view.setUniformItemSizes(True)
        item_box.setModel(self._item_model)
        item_box.setCurrentIndex(-1)
        self.item_picker_combo = item_box
        self.item_picker_combo.setAccessibleName("Search gift item")
        if self.item_picker_combo.lineEdit() is not None:
            self.item_picker_combo.lineEdit().setPlaceholderText("Search gift item (e.g. Coffee)…")
        item_completer = QCompleter(self._item_model, self.item_picker_combo)
        item_completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        item_completer.setFilterMode(Qt.MatchFlag.MatchContains)
        item_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer_popup = QListView(self.item_picker_combo)
        completer_popup.setUniformItemSizes(True)
        item_completer.setPopup(completer_popup)
        self.item_picker_combo.setCompleter(item_completer)

        self.item_count_spin = QSpinBox()
        self.item_count_spin.setRange(1, 999)
        self.item_count_spin.setValue(1)
        self.item_count_spin.setPrefix("×")
        self.item_count_spin.setMinimumWidth(52)
        self.item_count_spin.setAccessibleName("Reward item quantity")
        install_wheel_guard(self.item_count_spin)
        i_row1.addWidget(label("Gift:", "muted"))
        i_row1.addWidget(self.item_picker_combo, 1)
        i_row1.addWidget(self.item_count_spin)
        rl.addLayout(i_row1)

        i_row2 = QHBoxLayout()
        i_row2.setSpacing(4)
        self.item_quality_combo = _compact_combo(QComboBox(), 5)
        self.item_quality_combo.setAccessibleName("Reward item quality")
        for qval, qlabel in _QUALITY_CHOICES:
            self.item_quality_combo.addItem(qlabel, qval)
        self.item_hold_check = QCheckBox("Hold up")
        self.item_hold_check.setChecked(True)
        i_row2.addWidget(self.item_quality_combo, 1)
        i_row2.addWidget(self.item_hold_check)
        i_row2.addWidget(_compact_btn("+ Add", self._add_item))
        rl.addLayout(i_row2)

        m_row1 = QHBoxLayout()
        m_row1.setSpacing(4)
        self.mail_kind_combo = _compact_combo(QComboBox(), 6)
        self.mail_kind_combo.setAccessibleName("Mail, story world flag, or quest type")
        self.mail_kind_combo.addItem("Mail tomorrow", "mail_tomorrow")
        self.mail_kind_combo.addItem("Mail today", "mail_today")
        self.mail_kind_combo.addItem("Story world flag", "flag")
        self.mail_kind_combo.addItem("Add quest", "quest")
        self.mail_kind_combo.currentIndexChanged.connect(self._refresh_mail_quest_suggestions)
        m_row1.addWidget(self.mail_kind_combo, 1)
        rl.addLayout(m_row1)

        m_row2 = QHBoxLayout()
        m_row2.setSpacing(4)
        mail_box = _compact_combo(QComboBox(), 6)
        mail_box.setEditable(True)
        mail_box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        mail_view = mail_box.view()
        if mail_view is not None and hasattr(mail_view, "setUniformItemSizes"):
            mail_view.setUniformItemSizes(True)
        mail_box.setCurrentIndex(-1)
        self.mail_id_combo = mail_box
        self.mail_id_combo.setAccessibleName("Letter, story world flag, or quest ID")
        self.mail_id_edit = self.mail_id_combo.lineEdit()
        assert self.mail_id_edit is not None
        self.mail_id_edit.setMinimumWidth(0)
        self.mail_id_edit.setPlaceholderText("Letter, story world flag, or quest name")
        self.mail_id_edit.setAccessibleName("Letter, story world flag, or quest ID")
        mail_completer = QCompleter(self.mail_id_combo.model(), self.mail_id_combo)
        mail_completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        mail_completer.setFilterMode(Qt.MatchFlag.MatchContains)
        mail_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        mail_popup = QListView(self.mail_id_combo)
        mail_popup.setUniformItemSizes(True)
        mail_completer.setPopup(mail_popup)
        self.mail_id_combo.setCompleter(mail_completer)
        m_row2.addWidget(self.mail_id_combo, 1)
        m_row2.addWidget(_compact_btn("+ Add", self._add_mail_flag_quest))
        rl.addLayout(m_row2)

        self.more_rewards_btn = QToolButton()
        self.more_rewards_btn.setText("▸ More reward types")
        self.more_rewards_btn.setToolTip("Conversation topics, gold, recipes, and custom trigger actions")
        self.more_rewards_btn.setCheckable(True)
        self.more_rewards_btn.setChecked(False)
        self.more_rewards_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.more_rewards_btn.setMinimumWidth(0)
        self.more_rewards_btn.setAccessibleName("Toggle more reward types")
        self.more_rewards_btn.setStyleSheet(
            f"QToolButton {{ border-image: none; background: transparent; border: none; "
            f"padding: 3px 2px; min-width: 0px; color: {COLORS['muted']}; font-size: 12px; font-weight: 600; text-align: left; }}"
            f"QToolButton:hover {{ color: {COLORS['text']}; }}"
        )
        self.more_rewards_btn.toggled.connect(self._on_more_rewards_toggled)
        rl.addWidget(self.more_rewards_btn)

        self.more_rewards_panel = QWidget()
        self.more_rewards_panel.setVisible(False)
        mrl = QVBoxLayout(self.more_rewards_panel)
        mrl.setContentsMargins(0, 2, 0, 2)
        mrl.setSpacing(6)

        t_row = QHBoxLayout()
        t_row.setSpacing(4)
        self.topic_id_edit = QLineEdit()
        self.topic_id_edit.setMinimumWidth(0)
        self.topic_id_edit.setPlaceholderText("Topic ID (e.g. pier_duet)")
        self.topic_id_edit.setAccessibleName("Conversation topic ID")
        self.topic_days_spin = QSpinBox()
        self.topic_days_spin.setRange(0, 28)
        self.topic_days_spin.setValue(4)
        self.topic_days_spin.setSuffix("d")
        self.topic_days_spin.setMinimumWidth(48)
        self.topic_days_spin.setAccessibleName("Conversation topic active days")
        install_wheel_guard(self.topic_days_spin)
        t_row.addWidget(self.topic_id_edit, 1)
        t_row.addWidget(self.topic_days_spin)
        t_row.addWidget(_compact_btn("+ Add", self._add_topic))
        mrl.addLayout(t_row)

        ext_row1 = QHBoxLayout()
        ext_row1.setSpacing(4)
        self.ext_kind_combo = _compact_combo(QComboBox(), 6)
        self.ext_kind_combo.setAccessibleName("Extended reward or story effect type")
        for key, caption, _ in _EXTENDED_EFFECT_KINDS:
            self.ext_kind_combo.addItem(caption, key)
        ext_row1.addWidget(self.ext_kind_combo, 1)
        mrl.addLayout(ext_row1)

        ext_row2 = QHBoxLayout()
        ext_row2.setSpacing(4)
        self.ext_val_edit = QLineEdit()
        self.ext_val_edit.setMinimumWidth(0)
        self.ext_val_edit.setPlaceholderText("e.g. -5000, 127, Fried Egg")
        self.ext_val_edit.setAccessibleName("Extended reward value or ID")
        ext_row2.addWidget(self.ext_val_edit, 1)
        ext_row2.addWidget(_compact_btn("+ Add", self._add_extended))
        mrl.addLayout(ext_row2)

        mrl.addWidget(
            label(
                "Story world flags that change the valley live run on a moment — add a Story world flag action on a moment in Step 4.",
                "hint",
                True,
            )
        )
        rl.addWidget(self.more_rewards_panel)
        layout.addWidget(rew_card)

        self.life_card = QFrame()
        self.life_card.setObjectName("panel")
        ll = QVBoxLayout(self.life_card)
        ll.setContentsMargins(10, 10, 10, 10)
        ll.setSpacing(8)

        lh = QHBoxLayout()
        lh.setSpacing(6)
        lh.addWidget(label("Linked Daily Life Rules", "fieldLabel", True), 1)
        self.open_life_btn = _compact_btn("Daily Life →", self.openLifeSectionRequested.emit)
        lh.addWidget(self.open_life_btn)
        ll.addLayout(lh)

        self.life_list = QListWidget()
        self.life_list.setMaximumHeight(110)
        self.life_list.setAccessibleName("Linked daily life rules referencing this event")
        self.life_list.itemDoubleClicked.connect(self._on_life_rule_activated)
        ll.addWidget(self.life_list)

        life_btns = QVBoxLayout()
        life_btns.setSpacing(6)
        self.add_reaction_btn = _compact_btn(
            "+ Add Story Reaction",
            lambda: self.addLifeRuleRequested.emit("dialogues", self._event_id),
        )
        self.add_reaction_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.add_routine_btn = _compact_btn(
            "+ Add Conditional Routine",
            lambda: self.addLifeRuleRequested.emit("routines", self._event_id),
        )
        self.add_routine_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        life_btns.addWidget(self.add_reaction_btn)
        life_btns.addWidget(self.add_routine_btn)
        ll.addLayout(life_btns)
        layout.addWidget(self.life_card)

        if self._embedded:
            outer.addWidget(page)
        else:
            layout.addStretch()
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidget(page)
            outer.addWidget(scroll, 1)
        self._populate_actor_combos()
        self._refresh_end_visibility()

    def _display_actor(self, actor_id: str) -> str:
        raw = (actor_id or "").strip()
        if not raw or raw == "$npc":
            return self._npc_name or "Your character"
        if raw == "farmer":
            return "Farmer"
        return raw.removeprefix("temp:")

    def _populate_actor_combos(self, *, end_actor: str = "$npc", friend_actor: str = "$npc") -> None:
        base_actors: list[tuple[str, str]] = [(self._npc_name or "Your character", "$npc")]
        seen = {"$npc"}
        for aid in self._cast_actor_ids:
            if aid and aid != "farmer" and not aid.startswith("temp:") and aid not in seen:
                base_actors.append((self._display_actor(aid), aid))
                seen.add(aid)

        for combo, selected in ((self.end_actor_combo, end_actor), (self.friend_actor_combo, friend_actor)):
            with QSignalBlocker(combo):
                combo.clear()
                for caption, aid in base_actors:
                    combo.addItem(caption, aid)
                target = (selected or "$npc").strip()
                idx = combo.findData(target)
                if idx < 0 and target:
                    combo.addItem(self._display_actor(target), target)
                    idx = combo.count() - 1
                combo.setCurrentIndex(idx if idx >= 0 else 0)

    def _on_more_rewards_toggled(self, checked: bool) -> None:
        self.more_rewards_btn.setText(("▾ " if checked else "▸ ") + "More reward types")
        self.more_rewards_panel.setVisible(checked)

    def refresh_custom_catalog(
        self,
        character: dict[str, Any] | None = None,
        *,
        project_root: Path | str | None = None,
    ) -> None:
        """Refresh authored Signature Items, Mailbox Letters, and Quests pickers."""
        if character is not None:
            self._character = character
        if project_root is not None:
            self._project_root = Path(project_root)

        self._custom_item_records = _custom_item_records(self._character, self._project_root)
        self._mail_choices = _authored_mail_choices(self._character)
        self._quest_choices = _authored_quest_choices(self._character)

        prev_item_text = self.item_picker_combo.currentText()
        with QSignalBlocker(self.item_picker_combo):
            self._item_model.set_custom_items(self._custom_item_records)
            if prev_item_text:
                self.item_picker_combo.setCurrentText(prev_item_text)
            else:
                self.item_picker_combo.setCurrentIndex(-1)
                if self.item_picker_combo.lineEdit() is not None:
                    self.item_picker_combo.lineEdit().clear()

        self._refresh_mail_quest_suggestions()

    def _refresh_mail_quest_suggestions(self, *_args) -> None:
        kind = self.mail_kind_combo.currentData()
        prev_text = self.mail_id_edit.text() if self.mail_id_edit is not None else ""
        if kind in ("mail_tomorrow", "mail_today"):
            choices = self._mail_choices
            placeholder = (
                "Choose authored letter or type custom ID…"
                if choices
                else "Letter ID (e.g. pier_note)"
            )
        elif kind == "quest":
            choices = self._quest_choices
            placeholder = (
                "Choose authored quest or type custom ID…"
                if choices
                else "Quest ID (e.g. 126)"
            )
        else:
            choices = []
            placeholder = "Story world flag name"

        with QSignalBlocker(self.mail_id_combo):
            self.mail_id_combo.clear()
            for label_text, canonical_key, _title in choices:
                self.mail_id_combo.addItem(label_text, canonical_key)
                self.mail_id_combo.setItemData(
                    self.mail_id_combo.count() - 1,
                    f"{label_text} — {canonical_key}",
                    Qt.ItemDataRole.ToolTipRole,
                )
            self.mail_id_combo.setCurrentIndex(-1)
            if self.mail_id_edit is not None:
                self.mail_id_edit.setPlaceholderText(placeholder)
                self.mail_id_edit.setText(prev_text)

    def load_event_aftermath(
        self,
        event: StoryEvent,
        *,
        character: dict[str, Any] | None = None,
        world: dict[str, Any] | None = None,
        npc_name: str = "",
        project_root: Path | str | None = None,
    ) -> None:
        has_non_rejoining = any(not b.rejoin for b in event.branches.values())
        cast_ids: list[str] = []
        for sc in event.scenes:
            for act in sc.actors:
                if act.actor_id not in cast_ids:
                    cast_ids.append(act.actor_id)
        self._cast_actor_ids = cast_ids
        self.load_aftermath(
            event.end_behavior,
            event.aftermath,
            skippable=event.skippable,
            skip_after_intro=event.skip_after_intro,
            event_id=event.id,
            has_non_rejoining_branches=has_non_rejoining,
            character=character,
            world=world,
            branch_name=None,
            npc_name=npc_name,
            project_root=project_root,
        )

    def load_branch_aftermath(
        self,
        branch: ChoiceBranch,
        *,
        event_id: str = "",
        character: dict[str, Any] | None = None,
        world: dict[str, Any] | None = None,
        npc_name: str = "",
        project_root: Path | str | None = None,
    ) -> None:
        self.load_aftermath(
            branch.end_behavior,
            branch.aftermath,
            skippable=True,
            skip_after_intro=False,
            event_id=event_id,
            has_non_rejoining_branches=False,
            character=character,
            world=world,
            branch_name=branch.name or branch.id,
            npc_name=npc_name,
            project_root=project_root,
        )

    def load_aftermath(
        self,
        end_behavior: EndBehavior,
        aftermath: EventAftermath,
        *,
        skippable: bool = True,
        skip_after_intro: bool = False,
        event_id: str = "",
        has_non_rejoining_branches: bool = False,
        character: dict[str, Any] | None = None,
        world: dict[str, Any] | None = None,
        branch_name: str | None = None,
        npc_name: str = "",
        project_root: Path | str | None = None,
    ) -> None:
        self._loading = True
        try:
            self._event_id = event_id
            self._branch_name = branch_name
            if character is not None:
                self._character = character
            if project_root is not None:
                self._project_root = Path(project_root)
            self.refresh_custom_catalog()
            resolved_npc = (
                npc_name.strip()
                or str(self._character.get("name") or "").strip()
                or self._npc_name
                or "Your character"
            )
            self._npc_name = resolved_npc
            if world is not None:
                self._world = world
                self._populate_return_locations()

            is_branch = branch_name is not None
            self.heading_label.setText(f"Branch Ending · {branch_name}" if is_branch else "After the Curtain Falls")
            self.rewards_heading.setText(
                "Branch Rewards & Story Effects (Skip-Safe)" if is_branch else "Guaranteed Rewards & Story Effects (Skip-Safe)"
            )
            self.skip_row_label.setVisible(not is_branch)
            self.skip_row_widget.setVisible(not is_branch)
            self.life_card.setVisible(not is_branch)

            ek_idx = self.end_kind_combo.findData(end_behavior.kind)
            self.end_kind_combo.setCurrentIndex(ek_idx if ek_idx >= 0 else 0)
            self._populate_actor_combos(end_actor=end_behavior.actor or "$npc", friend_actor="$npc")
            self.end_dialogue_edit.setText(end_behavior.dialogue or "")
            self.end_x_spin.setValue(max(0, int(end_behavior.x)))
            self.end_y_spin.setValue(max(0, int(end_behavior.y)))

            has_ret = bool(end_behavior.return_location)
            self.use_return_loc_check.setChecked(has_ret)
            self.return_loc_combo.setEnabled(has_ret)
            self.return_loc_combo.setVisible(has_ret)
            if end_behavior.return_location:
                ridx = self.return_loc_combo.findData(end_behavior.return_location)
                if ridx >= 0:
                    self.return_loc_combo.setCurrentIndex(ridx)
                else:
                    self.return_loc_combo.setCurrentText(end_behavior.return_location)
            if self.return_loc_combo.lineEdit() is not None:
                self.return_loc_combo.lineEdit().setCursorPosition(0)

            self.skippable_check.setChecked(bool(skippable))
            self.skip_after_intro_check.setChecked(bool(skip_after_intro))

            self._friendships = list(aftermath.friendship_deltas)
            self._items = list(aftermath.items)
            self._mail_tomorrow = list(aftermath.mail_tomorrow)
            self._mail_today = list(aftermath.mail_today)
            self._flags = list(aftermath.flags_to_set)
            self._topics = list(aftermath.conversation_topics)
            self._quests = list(aftermath.quests)
            self._extended = [_decode_extended_action(a) for a in aftermath.custom_trigger_actions if a.strip()]

            if is_branch:
                self.branch_note_frame.setProperty("tone", "info")
                self.branch_note_label.setText(
                    "Branch-Only Rewards run only on this choice branch and stay safe if the player skips."
                )
                self.jump_branch_btn.setVisible(False)
            elif has_non_rejoining_branches:
                self.branch_note_frame.setProperty("tone", "warning")
                self.branch_note_label.setText(
                    "Branch-Only Note: Some choices exit early without rejoining. Rewards below only fire on paths "
                    "that finish the main scene — put branch-specific rewards inside each branch!"
                )
                self.jump_branch_btn.setVisible(True)
            else:
                self.branch_note_frame.setProperty("tone", "info")
                self.branch_note_label.setText(
                    "Skip-safe rewards apply on every ending."
                    if self._embedded
                    else "Guaranteed Rewards apply on every ending and stay safe even if the player clicks Skip."
                )
                self.jump_branch_btn.setVisible(False)
            self.branch_note_frame.style().unpolish(self.branch_note_frame)
            self.branch_note_frame.style().polish(self.branch_note_frame)

            self._refresh_end_visibility()
            self._rebuild_rewards_list()
            if not is_branch:
                self._refresh_linked_life_rules()
        finally:
            self._loading = False

    def apply_to_event(self, event: StoryEvent) -> StoryEvent:
        return replace(
            event,
            end_behavior=self.build_end_behavior(),
            aftermath=self.build_aftermath(),
            skippable=self.is_skippable(),
            skip_after_intro=self.is_skip_after_intro(),
        )

    def apply_to_branch(self, branch: ChoiceBranch) -> ChoiceBranch:
        return replace(
            branch,
            end_behavior=self.build_end_behavior(),
            aftermath=self.build_aftermath(),
        )

    def is_branch_mode(self) -> bool:
        return self._branch_name is not None

    def build_end_behavior(self) -> EndBehavior:
        ret_loc: str | None = None
        if self.use_return_loc_check.isChecked():
            idx = self.return_loc_combo.currentIndex()
            if idx >= 0 and self.return_loc_combo.itemText(idx) == self.return_loc_combo.currentText():
                ret_loc = str(self.return_loc_combo.itemData(idx) or "").strip() or None
            else:
                ret_loc = self.return_loc_combo.currentText().strip() or None
        return EndBehavior(
            kind=self.end_kind_combo.currentData() or "standard",
            actor=str(self.end_actor_combo.currentData() or "$npc"),
            dialogue=self.end_dialogue_edit.text(),
            x=self.end_x_spin.value(),
            y=self.end_y_spin.value(),
            return_location=ret_loc,
        )

    def build_aftermath(self) -> EventAftermath:
        encoded_ext = tuple(
            cmd for kind, val in self._extended if (cmd := _encode_extended_action(kind, val))
        )
        return EventAftermath(
            friendship_deltas=tuple(self._friendships),
            items=tuple(self._items),
            mail_tomorrow=tuple(self._mail_tomorrow),
            mail_today=tuple(self._mail_today),
            flags_to_set=tuple(self._flags),
            conversation_topics=tuple(self._topics),
            quests=tuple(self._quests),
            custom_trigger_actions=encoded_ext,
        )

    def is_skippable(self) -> bool:
        return self.skippable_check.isChecked()

    def is_skip_after_intro(self) -> bool:
        return self.skip_after_intro_check.isChecked()

    def linked_life_rules(self) -> list[dict[str, Any]]:
        return list(self._linked_rules)

    def add_friendship_reward(self, actor: str, amount: int) -> None:
        self._friendships.append(FriendshipDelta(actor=actor.strip() or "$npc", amount=int(amount)))
        self._rebuild_rewards_list()
        self._emit_changed()

    def add_item_reward(self, item_id: str, count: int = 1, quality: int = 0, hold_above_head: bool = True) -> None:
        if not item_id.strip():
            return
        self._items.append(ItemGrant(item_id=item_id.strip(), count=count, quality=quality, hold_above_head=hold_above_head))
        self._rebuild_rewards_list()
        self._emit_changed()

    def add_extended_reward(self, kind: str, value: str) -> None:
        if not value.strip():
            return
        self._extended.append((kind, value.strip()))
        self._rebuild_rewards_list()
        self._emit_changed()

    def _populate_return_locations(self) -> None:
        self.return_loc_combo.clear()
        for loc in VANILLA_LOCATIONS:
            self.return_loc_combo.addItem(loc.name, loc.id)
            self.return_loc_combo.setItemData(
                self.return_loc_combo.count() - 1,
                f"{loc.name} ({loc.id})",
                Qt.ItemDataRole.ToolTipRole,
            )
        for loc in self._world.get("locations", []):
            if isinstance(loc, dict) and not loc.get("spouse_room") and loc.get("internal_name"):
                iname = str(loc["internal_name"])
                title = str(loc.get("name") or iname)
                self.return_loc_combo.addItem(title, iname)
                self.return_loc_combo.setItemData(
                    self.return_loc_combo.count() - 1,
                    f"{title} ({iname})",
                    Qt.ItemDataRole.ToolTipRole,
                )
        if self.return_loc_combo.lineEdit() is not None:
            self.return_loc_combo.lineEdit().setCursorPosition(0)

    def _on_end_kind_changed(self) -> None:
        self._refresh_end_visibility()
        self._emit_changed()

    def _on_return_loc_toggled(self, checked: bool) -> None:
        self.return_loc_combo.setEnabled(checked)
        self.return_loc_combo.setVisible(checked)
        if checked and self.return_loc_combo.lineEdit() is not None:
            self.return_loc_combo.lineEdit().setCursorPosition(0)
        self._emit_changed()

    def _refresh_end_visibility(self) -> None:
        kind = self.end_kind_combo.currentData() or "standard"
        needs_dialogue = kind in ("dialogue", "dialogue_warp_out")
        needs_actor = kind in ("dialogue", "dialogue_warp_out", "invisible", "invisible_warp_out")
        needs_pos = kind == "position"
        self.end_actor_label.setVisible(needs_actor)
        self.end_actor_combo.setVisible(needs_actor)
        self.end_dialogue_label.setVisible(needs_dialogue)
        self.end_dialogue_edit.setVisible(needs_dialogue)
        self.end_pos_label.setVisible(needs_pos)
        self.end_pos_widget.setVisible(needs_pos)

    def _emit_changed(self, *_args) -> None:
        if not self._loading:
            self.changed.emit()

    def _add_friendship(self) -> None:
        actor = str(self.friend_actor_combo.currentData() or "$npc")
        self.add_friendship_reward(actor, self.friend_amt_spin.value())

    def _custom_item_for_id(self, item_id: str) -> dict[str, Any] | None:
        clean = (item_id or "").strip()
        if not clean:
            return None
        folded = clean.casefold()
        for rec in self._custom_item_records:
            qid = str(rec["qualified_id"]).casefold()
            slug = str(rec["slug"]).casefold()
            if folded in (qid, qid.removeprefix("(o)"), f"custom:{slug}", str(rec["item_id"]).casefold()):
                return rec
        return None

    def _selected_gift_item_id(self) -> str:
        text = self.item_picker_combo.currentText().strip()
        idx = self.item_picker_combo.currentIndex()
        if idx >= 0 and self.item_picker_combo.itemText(idx) == text:
            data = self.item_picker_combo.itemData(idx)
            if data:
                return str(data)
        if text:
            folded = text.casefold()
            for rec in self._custom_item_records:
                if folded in (
                    str(rec["name"]).casefold(),
                    str(rec["display_name"]).casefold(),
                    str(rec["qualified_id"]).casefold(),
                    str(rec["slug"]).casefold(),
                ):
                    return str(rec["qualified_id"])
            rec = _vanilla_item_by_name_lower().get(folded)
            if rec is not None:
                return f"(O){rec['id']}"
            return text
        return ""

    def _add_item(self) -> None:
        item_id = self._selected_gift_item_id()
        if not item_id:
            return
        self.add_item_reward(
            item_id,
            self.item_count_spin.value(),
            int(self.item_quality_combo.currentData() or 0),
            self.item_hold_check.isChecked(),
        )
        with QSignalBlocker(self.item_picker_combo):
            self.item_picker_combo.setCurrentIndex(-1)
            if self.item_picker_combo.lineEdit() is not None:
                self.item_picker_combo.lineEdit().clear()

    def _selected_mail_flag_quest_id(self) -> str:
        text = self.mail_id_edit.text().strip()
        if not text:
            return ""
        idx = self.mail_id_combo.currentIndex()
        if idx >= 0 and self.mail_id_combo.itemText(idx) == text:
            data = self.mail_id_combo.itemData(idx)
            if data:
                return str(data)
        folded = text.casefold()
        for row in range(self.mail_id_combo.count()):
            item_text = self.mail_id_combo.itemText(row)
            item_data = str(self.mail_id_combo.itemData(row) or "")
            if folded in (item_text.casefold(), item_data.casefold()):
                return item_data or text
        return text

    def _add_mail_flag_quest(self) -> None:
        val = self._selected_mail_flag_quest_id()
        if not val:
            return
        kind = self.mail_kind_combo.currentData()
        if kind == "mail_tomorrow":
            self._mail_tomorrow.append(val)
        elif kind == "mail_today":
            self._mail_today.append(val)
        elif kind == "flag":
            self._flags.append(val)
        elif kind == "quest":
            self._quests.append(val)
        with QSignalBlocker(self.mail_id_combo):
            self.mail_id_combo.setCurrentIndex(-1)
            self.mail_id_edit.clear()
        self._rebuild_rewards_list()
        self._emit_changed()

    def _add_topic(self) -> None:
        tid = self.topic_id_edit.text().strip()
        if not tid:
            return
        self._topics.append(ConversationTopicGrant(topic_id=tid, days=self.topic_days_spin.value()))
        self.topic_id_edit.clear()
        self._rebuild_rewards_list()
        self._emit_changed()

    def _add_extended(self) -> None:
        kind = self.ext_kind_combo.currentData() or "custom"
        val = self.ext_val_edit.text().strip()
        if not val:
            return
        self.add_extended_reward(kind, val)
        self.ext_val_edit.clear()

    def _rebuild_rewards_list(self) -> None:
        self.rewards_list.clear()
        for idx, fd in enumerate(self._friendships):
            sign = "+" if fd.amount >= 0 else ""
            item = QListWidgetItem(f"Friendship: {self._display_actor(fd.actor)} {sign}{fd.amount} pts")
            item.setData(Qt.ItemDataRole.UserRole, ("friendship", idx))
            self.rewards_list.addItem(item)
        mail_title_by_key = {key.casefold(): title for _lbl, key, title in self._mail_choices}
        quest_title_by_key = {key.casefold(): title for _lbl, key, title in self._quest_choices}

        for idx, it in enumerate(self._items):
            hold = " (hold up)" if it.hold_above_head else ""
            custom_rec = self._custom_item_for_id(it.item_id)
            if custom_rec is not None:
                friendly = str(custom_rec["display_name"])
                item = QListWidgetItem(f"Gift: {friendly} ×{it.count}{hold}")
                item.setIcon(_custom_item_icon(custom_rec["custom_item"], custom_rec.get("project_root"), size=18))
            else:
                friendly = _friendly_item_name(it.item_id)
                rec = _item_record_for_id(it.item_id)
                item = QListWidgetItem(f"Gift: {friendly} ×{it.count}{hold}")
                if rec is not None:
                    item.setIcon(_shared_icon_store().icon(rec, size=18))
            item.setToolTip(f"{friendly} ({it.item_id})")
            item.setData(Qt.ItemDataRole.UserRole, ("item", idx))
            self.rewards_list.addItem(item)
        for idx, m in enumerate(self._mail_tomorrow):
            display_m = mail_title_by_key.get(m.casefold(), m)
            item = QListWidgetItem(f"Mail tomorrow: {display_m}")
            item.setToolTip(f"Mail tomorrow: {m}")
            item.setData(Qt.ItemDataRole.UserRole, ("mail_tomorrow", idx))
            self.rewards_list.addItem(item)
        for idx, m in enumerate(self._mail_today):
            display_m = mail_title_by_key.get(m.casefold(), m)
            item = QListWidgetItem(f"Mail today: {display_m}")
            item.setToolTip(f"Mail today: {m}")
            item.setData(Qt.ItemDataRole.UserRole, ("mail_today", idx))
            self.rewards_list.addItem(item)
        for idx, fl in enumerate(self._flags):
            item = QListWidgetItem(f"Story world flag: {fl}")
            item.setData(Qt.ItemDataRole.UserRole, ("flag", idx))
            self.rewards_list.addItem(item)
        for idx, ct in enumerate(self._topics):
            item = QListWidgetItem(f"Conversation Topic: {ct.topic_id} ({ct.days} days)")
            item.setData(Qt.ItemDataRole.UserRole, ("topic", idx))
            self.rewards_list.addItem(item)
        for idx, q in enumerate(self._quests):
            display_q = quest_title_by_key.get(q.casefold(), q)
            item = QListWidgetItem(f"Add Quest: {display_q}")
            item.setToolTip(f"Add Quest: {q}")
            item.setData(Qt.ItemDataRole.UserRole, ("quest", idx))
            self.rewards_list.addItem(item)
        label_map = {k: cap for k, cap, _ in _EXTENDED_EFFECT_KINDS}
        for idx, (ekind, val) in enumerate(self._extended):
            item = QListWidgetItem(f"{label_map.get(ekind, 'Effect')}: {val}")
            item.setData(Qt.ItemDataRole.UserRole, ("extended", idx))
            self.rewards_list.addItem(item)

        count = self.rewards_list.count()
        has_any = count > 0
        self.rewards_empty_label.setVisible(not has_any)
        self.rewards_list.setVisible(has_any)
        self.remove_reward_btn.setVisible(has_any)
        if has_any:
            cap = 76 if self._embedded else 112
            target_h = max(34, min(cap, count * 24 + 8))
            self.rewards_list.setMinimumHeight(min(34, target_h))
            self.rewards_list.setMaximumHeight(target_h)

    def _remove_selected_reward(self) -> None:
        item = self.rewards_list.currentItem()
        if item is None:
            return
        kind, idx = item.data(Qt.ItemDataRole.UserRole)
        mapping = {
            "friendship": self._friendships,
            "item": self._items,
            "mail_tomorrow": self._mail_tomorrow,
            "mail_today": self._mail_today,
            "flag": self._flags,
            "topic": self._topics,
            "quest": self._quests,
            "extended": self._extended,
        }
        target = mapping.get(kind)
        if target is not None and 0 <= idx < len(target):
            target.pop(idx)
            self._rebuild_rewards_list()
            self._emit_changed()

    def _refresh_linked_life_rules(self) -> None:
        self.life_list.clear()
        self._linked_rules.clear()
        if not self._event_id:
            item = QListWidgetItem("Save this event to link Daily Life reactions and routines.")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.life_list.addItem(item)
            return
        life = normalize_life(self._character.get("life", {}))
        for kind in COLLECTIONS:
            for row in life.get(kind, []):
                cond = row.get("conditions", {})
                if isinstance(cond, dict) and cond.get("after_event_id") == self._event_id:
                    entry = {
                        "kind": kind,
                        "id": row.get("id", ""),
                        "name": row.get("name", "Untitled"),
                        "enabled": bool(row.get("enabled")),
                    }
                    self._linked_rules.append(entry)
                    state = "Active" if entry["enabled"] else "Draft"
                    item = QListWidgetItem(f"[{_LIFE_KIND_LABELS.get(kind, kind)}] {entry['name']} · {state}")
                    item.setData(Qt.ItemDataRole.UserRole, (kind, entry["id"]))
                    self.life_list.addItem(item)
        if not self._linked_rules:
            item = QListWidgetItem("No Daily Life rules react to this event yet — add one below.")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.life_list.addItem(item)

    def _on_life_rule_activated(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if data:
            self.openLifeRuleRequested.emit(data[0], data[1])
