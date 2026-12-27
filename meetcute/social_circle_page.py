"""Social circle studio page (`About them` -> `Social circle`) backed by `meetcute_core.social_circle`.

Unifies ``character["relationships"]`` (preserving 100% of existing ``story`` arcs
and unknown extension keys) with Stardew Valley 1.6's ``FriendsAndFamily`` gossip
dictionary, teaching Stardew's ``"my {0}"`` grammar rule through a live in-game
gossip preview instead of raw syntax.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import re
from typing import Any
import uuid

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.anchors import StudioAnchor, parse_studio_anchor
from meetcute_core.birthdays import SEASONS as _BIRTHDAY_SEASONS, birthdays_for_season
from meetcute_core.game_scene_assets import content_root, load_texture
from meetcute_core.social_circle import (
    SocialLink,
    VANILLA_RELATIVE_PRESETS,
    exports_to_friends_and_family,
    normalize_game_relation,
    parse_social_circle,
    preview_gossip_sentence,
    resolve_social_npc_id,
    serialize_social_circle,
    validate_social_circle,
)
from meetcute_core.xnb_preview import XnbError
from .craft_icons import sparkle_icon
from .dialogue_composer import WrapFlowLayout
from .events.icons import event_icon
from .schedule_time import install_wheel_guard
from .skin import COLORS, ui_font
from .widgets import button, label

_COMMON_BARE_RELATIONS: tuple[str, ...] = (
    "mentor",
    "rival",
    "neighbor",
    "colleague",
    "old friend",
    "sister",
    "brother",
    "cousin",
)
_RELATIVE_TOKEN_TO_LABEL: dict[str, str] = {
    token.casefold(): lbl for lbl, token in VANILLA_RELATIVE_PRESETS.items()
}
_PORTRAIT_CACHE: dict[tuple[str, str], QPixmap] = {}
_MONOGRAM_CACHE: dict[tuple[str, int], QPixmap] = {}
_MONOGRAM_SWATCHES: tuple[tuple[str, str], ...] = (
    ("#e7f2e9", "#245f33"),
    ("#fdf3d9", "#7d4c0b"),
    ("#fae9e5", "#a23224"),
    ("#e8f0f6", "#2f5778"),
    ("#f1e9f5", "#614275"),
    ("#efe4cf", "#5f4835"),
)
_LEADING_MY_RE = re.compile(r"^(?:my\s+)+", re.IGNORECASE)
_TRAILING_PUNCT_RE = re.compile(r"[.!?,;:]+\Z")


def vanilla_villager_names() -> tuple[str, ...]:
    """Return all 34 vanilla Stardew Valley villager names in alphabetical order."""
    names: set[str] = set()
    for season in _BIRTHDAY_SEASONS:
        for group in birthdays_for_season(season).values():
            names.update(group)
    return tuple(sorted(names))


def _monogram_pixmap(name: str, size: int = 28) -> QPixmap:
    clean = (name or "?").strip()
    letter = clean[0].upper() if clean else "?"
    cache_key = (f"{clean.casefold()}:{letter}", int(size))
    cached = _MONOGRAM_CACHE.get(cache_key)
    if cached is not None:
        return cached
    swatch = _MONOGRAM_SWATCHES[sum(ord(ch) for ch in clean.casefold()) % len(_MONOGRAM_SWATCHES)]
    bg_hex, fg_hex = swatch
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.fillRect(0, 0, size, size, QColor(COLORS["cedar_button"]))
    painter.fillRect(1, 1, size - 2, size - 2, QColor(bg_hex))
    painter.fillRect(1, 1, size - 2, 1, QColor(COLORS["paper"]))
    painter.setPen(QColor(fg_hex))
    painter.setFont(ui_font(max(11, size // 2), bold=True))
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, letter)
    painter.end()
    if len(_MONOGRAM_CACHE) >= 256:
        _MONOGRAM_CACHE.clear()
    _MONOGRAM_CACHE[cache_key] = pix
    return pix


def _villager_portrait_pixmap(
    npc_name: str,
    game_root: Path | None,
    size: int = 28,
) -> QPixmap:
    """Load frame 0 of a vanilla villager portrait when Stardew is connected, else crisp monogram."""
    clean = (npc_name or "").strip()
    if not clean or game_root is None:
        return _monogram_pixmap(clean, size)
    key = (str(game_root), clean.casefold())
    base = _PORTRAIT_CACHE.get(key)
    if base is None:
        base = QPixmap()
        try:
            croot = content_root(game_root)
            pil_img, _, _ = load_texture(croot, f"Portraits/{clean}")
            if pil_img.width >= 64 and pil_img.height >= 64:
                frame = pil_img.crop((0, 0, 64, 64)).convert("RGBA")
                raw = frame.tobytes("raw", "RGBA")
                qimg = QImage(raw, frame.width, frame.height, frame.width * 4, QImage.Format.Format_RGBA8888)
                base = QPixmap.fromImage(qimg.copy())
        except (XnbError, OSError, ValueError, RuntimeError):
            base = QPixmap()
        if len(_PORTRAIT_CACHE) >= 128:
            _PORTRAIT_CACHE.clear()
        _PORTRAIT_CACHE[key] = base
    if base.isNull():
        return _monogram_pixmap(clean, size)
    return base.scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.FastTransformation,
    )


def _friendly_relation_badge(link: SocialLink) -> str:
    if not link.export_to_game or link.story.get("kind") == "personal":
        return "Notes only"
    norm = normalize_game_relation(link.game_relation)
    if not norm:
        return "Friend · In game"
    preset_lbl = _RELATIVE_TOKEN_TO_LABEL.get(norm.casefold())
    label_txt = preset_lbl if preset_lbl is not None else norm
    return f"my {label_txt} · In game"


class AddSocialConnectionDialog(QDialog):
    """Searchable villager picker supporting all 34 vanilla Stardew villagers plus custom NPCs."""

    def __init__(
        self,
        *,
        existing_names: set[str] | None = None,
        game_root: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add valley connection")
        self.setModal(True)
        self.resize(400, 470)
        self._existing = {name.casefold() for name in (existing_names or set())}
        self._game_root = game_root
        self._chosen_name: str = ""
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        root.addWidget(label("Choose a villager", "sectionTitle"))
        root.addWidget(
            label(
                "Pick someone from Pelican Town or enter another modded villager's internal name.",
                "muted",
                True,
            )
        )

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search 34 valley villagers...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setAccessibleName("Search villagers")
        self.search_edit.textChanged.connect(self._refilter)
        root.addWidget(self.search_edit)

        self.villager_list = QListWidget()
        self.villager_list.setIconSize(QSize(26, 26))
        self.villager_list.setAccessibleName("Vanilla villagers")
        self.villager_list.itemSelectionChanged.connect(self._on_list_selected)
        self.villager_list.itemDoubleClicked.connect(self._on_double_clicked)
        root.addWidget(self.villager_list, 1)

        custom_row = QHBoxLayout()
        custom_row.setSpacing(8)
        custom_row.addWidget(label("Or custom NPC ID:", "fieldLabel"))
        self.custom_edit = QLineEdit()
        self.custom_edit.setPlaceholderText("e.g. Alder or ModId_Clara")
        self.custom_edit.setMaxLength(120)
        self.custom_edit.setAccessibleName("Custom villager internal name")
        self.custom_edit.textChanged.connect(self._on_custom_edited)
        custom_row.addWidget(self.custom_edit, 1)
        root.addLayout(custom_row)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addStretch(1)
        self.cancel_btn = button("Cancel", self.reject)
        self.add_btn = button("Add connection", self._accept_current, "primary")
        self.add_btn.setEnabled(False)
        actions.addWidget(self.cancel_btn)
        actions.addWidget(self.add_btn)
        root.addLayout(actions)

        self._refilter("")

    def _refilter(self, query: str) -> None:
        needle = (query or "").strip().casefold()
        self.villager_list.clear()
        for name in vanilla_villager_names():
            if needle and needle not in name.casefold():
                continue
            already = name.casefold() in self._existing
            caption = f"{name} (already added)" if already else name
            item = QListWidgetItem(QIcon(_villager_portrait_pixmap(name, self._game_root, 26)), caption)
            item.setData(Qt.ItemDataRole.UserRole, name)
            if already:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self.villager_list.addItem(item)
        self._update_add_enabled()

    def _on_list_selected(self) -> None:
        item = self.villager_list.currentItem()
        if item is not None and (item.flags() & Qt.ItemFlag.ItemIsEnabled):
            with QSignalBlocker(self.custom_edit):
                self.custom_edit.clear()
        self._update_add_enabled()

    def _on_custom_edited(self, text: str) -> None:
        if text.strip():
            with QSignalBlocker(self.villager_list):
                self.villager_list.clearSelection()
        self._update_add_enabled()

    def _on_double_clicked(self, item: QListWidgetItem) -> None:
        if item is not None and (item.flags() & Qt.ItemFlag.ItemIsEnabled):
            self._accept_current()

    def _update_add_enabled(self) -> None:
        self.add_btn.setEnabled(bool(self._resolve_candidate()))

    def _resolve_candidate(self) -> str:
        custom = self.custom_edit.text().strip()
        if custom:
            return custom
        item = self.villager_list.currentItem()
        if item is not None and (item.flags() & Qt.ItemFlag.ItemIsEnabled):
            return str(item.data(Qt.ItemDataRole.UserRole) or "").strip()
        return ""

    def _accept_current(self) -> None:
        candidate = self._resolve_candidate()
        if not candidate:
            return
        self._chosen_name = candidate
        self.accept()

    def chosen_name(self) -> str:
        return self._chosen_name


class SocialCirclePage(QWidget):
    """Social circle editor mounted as Tab 2 (`Social circle`) inside `About them`."""

    changed = Signal()
    contextChanged = Signal()
    openDesignerRequested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._loading: bool = False
        self._document_ref: dict[str, Any] = {}
        self._character_ref: dict[str, Any] = {}
        self._project_file: Path | None = None
        self._game_root: Path | None = None
        self._links: list[SocialLink] = []
        self._selected_index: int = -1
        self._filter_text: str = ""
        self._last_context_key: tuple[int, str] = (0, "")

        self.setMinimumWidth(0)
        self.setAccessibleName("Social circle workspace")
        self._build_ui()
        self._refresh_list()
        self._refresh_detail()

    # === UI Construction ===

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # Header toolbar: Single primary green CTA (+ Add connection) + summary + quiet Ask AI
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)

        self.add_btn = button("+ Add connection", self._open_add_dialog, "primary")
        self.add_btn.setAccessibleName("Add valley connection")
        header.addWidget(self.add_btn, 0)

        self.summary_label = label("No valley connections yet", "muted", True)
        self.summary_label.setMinimumWidth(0)
        header.addWidget(self.summary_label, 1)

        self.ask_ai_btn = button("Ask AI", self._on_ask_ai_clicked, "quiet")
        self.ask_ai_btn.setIcon(sparkle_icon(14))
        self.ask_ai_btn.setIconSize(QSize(14, 14))
        self.ask_ai_btn.setToolTip("Ask the AI Designer to help map valley friendships and gossip lines")
        self.ask_ai_btn.setAccessibleName("Ask AI about social circle")
        header.addWidget(self.ask_ai_btn, 0)
        root.addLayout(header)

        # Master-detail splitter responsive from 636px up to 1120px+
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setMinimumWidth(0)
        root.addWidget(self.splitter, 1)

        # Left rail: filter + connections list
        self._left_pane = QWidget()
        self._left_pane.setMinimumWidth(172)
        self._left_pane.setMaximumWidth(276)
        left_lay = QVBoxLayout(self._left_pane)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(6)

        self.filter_edit = QLineEdit()
        self.filter_edit.setMinimumWidth(0)
        self.filter_edit.setPlaceholderText("Filter villagers...")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setAccessibleName("Filter social connections")
        self.filter_edit.textChanged.connect(self._on_filter_changed)
        left_lay.addWidget(self.filter_edit)

        self.connection_list = QListWidget()
        self.connection_list.setMinimumWidth(0)
        self.connection_list.setIconSize(QSize(26, 26))
        self.connection_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.connection_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.connection_list.setAccessibleName("Valley connections")
        self.connection_list.currentRowChanged.connect(self._on_list_row_changed)
        left_lay.addWidget(self.connection_list, 1)
        self.splitter.addWidget(self._left_pane)

        # Right pane: smooth vertical scroll with empty-state / detail stack
        self.detail_scroll = QScrollArea()
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.detail_scroll.setMinimumWidth(0)

        self.detail_stack = QStackedWidget()
        self.detail_stack.setMinimumWidth(0)
        self.detail_scroll.setWidget(self.detail_stack)
        self.splitter.addWidget(self.detail_scroll)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([196, 440])

        # Stack 0: Calm empty state
        empty_host = QWidget()
        empty_lay = QVBoxLayout(empty_host)
        empty_lay.setContentsMargins(4, 4, 4, 4)
        empty_lay.setSpacing(10)
        empty_card = QFrame()
        empty_card.setObjectName("card")
        ec_lay = QVBoxLayout(empty_card)
        ec_lay.setContentsMargins(18, 16, 18, 16)
        ec_lay.setSpacing(8)
        ec_lay.addWidget(label("Map who they know in Stardew Valley", "sectionTitle", True))
        self.empty_body = label(
            "Add friends, rivals, mentors, or family members from Pelican Town. "
            "Shared connections appear in Stardew Valley's villager gossip and ambient greetings.",
            "muted",
            True,
        )
        ec_lay.addWidget(self.empty_body)
        empty_lay.addWidget(empty_card)
        empty_lay.addStretch(1)
        self.detail_stack.addWidget(empty_host)

        # Stack 1: Selected connection editor
        detail_host = QWidget()
        detail_host.setMinimumWidth(0)
        detail_lay = QVBoxLayout(detail_host)
        detail_lay.setContentsMargins(2, 0, 4, 8)
        detail_lay.setSpacing(10)

        self.detail_card = QFrame()
        self.detail_card.setObjectName("card")
        self.detail_card.setMinimumWidth(0)
        card_lay = QVBoxLayout(self.detail_card)
        card_lay.setContentsMargins(16, 14, 16, 14)
        card_lay.setSpacing(10)

        # Top villager picker + portrait + delete button
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)

        self.portrait_badge = QLabel()
        self.portrait_badge.setFixedSize(36, 36)
        top_row.addWidget(self.portrait_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        villager_col = QVBoxLayout()
        villager_col.setContentsMargins(0, 0, 0, 0)
        villager_col.setSpacing(3)
        villager_col.addWidget(label("Villager", "fieldLabel"))
        self.villager_combo = QComboBox()
        self.villager_combo.setEditable(True)
        self.villager_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.villager_combo.setMinimumWidth(0)
        self.villager_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.villager_combo.setMinimumContentsLength(6)
        self.villager_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.villager_combo.setAccessibleName("Villager name")
        self.villager_combo.addItems(list(vanilla_villager_names()))
        completer = self.villager_combo.completer()
        if completer is not None:
            completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
            completer.setFilterMode(Qt.MatchFlag.MatchContains)
            completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.villager_combo.lineEdit().setPlaceholderText("Choose a villager or type a custom NPC ID")
        install_wheel_guard(self.villager_combo)
        self.villager_combo.currentTextChanged.connect(self._on_detail_edited)
        villager_col.addWidget(self.villager_combo)
        top_row.addLayout(villager_col, 1)

        self.delete_btn = button("Remove", self._remove_selected, "danger")
        self.delete_btn.setAccessibleName("Remove selected connection")
        top_row.addWidget(self.delete_btn, 0, Qt.AlignmentFlag.AlignBottom)
        card_lay.addLayout(top_row)

        # Inline validation / preserved story arc notices
        self.issue_notice = label("", "notice", True)
        self.issue_notice.setProperty("tone", "warning")
        self.issue_notice.setVisible(False)
        card_lay.addWidget(self.issue_notice)

        self.story_preserved_badge = label(
            "Story arc notes attached to this connection are preserved automatically.",
            "hint",
            True,
        )
        self.story_preserved_badge.setVisible(False)
        card_lay.addWidget(self.story_preserved_badge)

        # Include in game checkbox
        self.export_checkbox = QCheckBox("Include in game (FriendsAndFamily)")
        self.export_checkbox.setToolTip(
            "Share this connection in Stardew Valley's villager gossip and ambient greetings"
        )
        self.export_checkbox.setAccessibleName("Include in game FriendsAndFamily")
        self.export_checkbox.toggled.connect(self._on_detail_edited)
        card_lay.addWidget(self.export_checkbox)

        # Stardew "my {0}" relation mode & bare noun controls
        card_lay.addWidget(label("How they refer to this villager in Stardew gossip", "fieldLabel", True))

        self.mode_friend_radio = QRadioButton("Friend (blank — Stardew uses their name directly)")
        self.mode_named_radio = QRadioButton('Named relation (inserted after "my ...")')
        self._mode_group = QButtonGroup(self)
        self._mode_group.addButton(self.mode_friend_radio)
        self._mode_group.addButton(self.mode_named_radio)
        self.mode_friend_radio.toggled.connect(self._on_relation_mode_toggled)
        card_lay.addWidget(self.mode_friend_radio)
        card_lay.addWidget(self.mode_named_radio)

        # Named relation input + vanilla relative presets
        self.named_box = QWidget()
        self.named_box.setMinimumWidth(0)
        named_lay = QVBoxLayout(self.named_box)
        named_lay.setContentsMargins(18, 2, 0, 2)
        named_lay.setSpacing(6)

        rel_row = QHBoxLayout()
        rel_row.setContentsMargins(0, 0, 0, 0)
        rel_row.setSpacing(6)
        self.game_relation_edit = QLineEdit()
        self.game_relation_edit.setMinimumWidth(0)
        self.game_relation_edit.setMaxLength(80)
        self.game_relation_edit.setPlaceholderText("Bare noun, e.g. mentor, rival, sister")
        self.game_relation_edit.setAccessibleName("Stardew in-game relation tag")
        self.game_relation_edit.textChanged.connect(self._on_detail_edited)
        rel_row.addWidget(self.game_relation_edit, 1)

        self.relative_preset_combo = QComboBox()
        self.relative_preset_combo.setMinimumWidth(0)
        self.relative_preset_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.relative_preset_combo.setMinimumContentsLength(10)
        self.relative_preset_combo.setAccessibleName("Vanilla family presets")
        self.relative_preset_combo.addItem("Vanilla preset...", "")
        self.relative_preset_combo.addItem("Friend (blank)", "__friend__")
        for lbl, token in VANILLA_RELATIVE_PRESETS.items():
            self.relative_preset_combo.addItem(lbl.title(), token)
        install_wheel_guard(self.relative_preset_combo)
        self.relative_preset_combo.currentIndexChanged.connect(self._on_relative_preset_picked)
        rel_row.addWidget(self.relative_preset_combo, 0)
        named_lay.addLayout(rel_row)

        # Quick-pick bare noun chips
        chips_host = QWidget()
        chips_host.setMinimumWidth(0)
        chips_flow = WrapFlowLayout(chips_host, h_spacing=4, v_spacing=4)
        chip_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['page']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 4px; "
            f"padding: 2px 7px; min-height: 22px; min-width: 0px; "
            f"font-size: 11px; font-weight: 600; color: {COLORS['muted']}; }}"
            f"QToolButton:hover {{ background: {COLORS['highlight']}; border-color: {COLORS['cedar_button']}; color: {COLORS['text']}; }}"
        )
        chip_font = ui_font(11, semibold=True)
        friend_chip = QToolButton()
        friend_chip.setFont(chip_font)
        friend_chip.setText("Friend (blank)")
        friend_chip.setStyleSheet(chip_css)
        friend_chip.clicked.connect(lambda _=False: self._apply_quick_relation(""))
        chips_flow.addWidget(friend_chip)
        for preset in _COMMON_BARE_RELATIONS:
            btn = QToolButton()
            btn.setFont(chip_font)
            btn.setText(preset)
            btn.setStyleSheet(chip_css)
            btn.clicked.connect(lambda _=False, p=preset: self._apply_quick_relation(p))
            chips_flow.addWidget(btn)
        named_lay.addWidget(chips_host)

        # Grammar normalization hint pill ("my mentor" -> "mentor")
        self.grammar_bar = QFrame()
        self.grammar_bar.setObjectName("panel")
        self.grammar_bar.setProperty("tone", "warning")
        gb_lay = QHBoxLayout(self.grammar_bar)
        gb_lay.setContentsMargins(10, 6, 10, 6)
        gb_lay.setSpacing(8)
        self.grammar_hint = label("", "hint", True)
        self.grammar_hint.setStyleSheet(f"color: {COLORS['warning']}; font-size: 11px; font-weight: 600;")
        gb_lay.addWidget(self.grammar_hint, 1)
        self.grammar_fix_btn = button("Fix grammar", self._fix_relation_grammar, "quiet")
        gb_lay.addWidget(self.grammar_fix_btn, 0)
        self.grammar_bar.setVisible(False)
        named_lay.addWidget(self.grammar_bar)

        card_lay.addWidget(self.named_box)

        # Live In-game gossip preview panel
        self.preview_panel = QFrame()
        self.preview_panel.setObjectName("panel")
        self.preview_panel.setProperty("tone", "info")
        self.preview_panel.setMinimumWidth(0)
        prev_lay = QVBoxLayout(self.preview_panel)
        prev_lay.setContentsMargins(12, 10, 12, 10)
        prev_lay.setSpacing(4)
        prev_lay.addWidget(label("IN-GAME GOSSIP PREVIEW", "eyebrow"))
        self.gossip_preview_label = label("", None, True)
        self.gossip_preview_label.setFont(ui_font(13, semibold=True))
        self.gossip_preview_label.setMinimumWidth(0)
        prev_lay.addWidget(self.gossip_preview_label)
        self.gossip_rule_note = label("", "hint", True)
        self.gossip_rule_note.setMinimumWidth(0)
        prev_lay.addWidget(self.gossip_rule_note)
        card_lay.addWidget(self.preview_panel)

        # Friendly relation title (story notes / AI context)
        card_lay.addWidget(label("Friendly relation title (for your notes and AI)", "fieldLabel", True))
        self.relation_title_edit = QLineEdit()
        self.relation_title_edit.setMinimumWidth(0)
        self.relation_title_edit.setMaxLength(80)
        self.relation_title_edit.setPlaceholderText("e.g. Reluctant Mentor, Tea Companion, Old Rival")
        self.relation_title_edit.setAccessibleName("Friendly relation title")
        self.relation_title_edit.textChanged.connect(self._on_detail_edited)
        card_lay.addWidget(self.relation_title_edit)

        # Collapsible optional backstory notes
        notes_toggle_row = QHBoxLayout()
        notes_toggle_row.setContentsMargins(0, 2, 0, 0)
        notes_toggle_row.setSpacing(6)
        self.notes_toggle_btn = QToolButton()
        self.notes_toggle_btn.setCheckable(True)
        self.notes_toggle_btn.setFont(ui_font(12, semibold=True))
        self.notes_toggle_btn.setText("Optional backstory notes")
        self.notes_toggle_btn.setStyleSheet(
            f"QToolButton {{ border-image: none; background: transparent; border: none; "
            f"padding: 2px 4px; color: {COLORS['link']}; font-weight: 600; }}"
            f"QToolButton:hover {{ color: {COLORS['text']}; }}"
        )
        self.notes_toggle_btn.setIcon(event_icon("book", 14, tone="muted"))
        self.notes_toggle_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.notes_toggle_btn.setIconSize(QSize(14, 14))
        self.notes_toggle_btn.toggled.connect(self._on_notes_toggled)
        notes_toggle_row.addWidget(self.notes_toggle_btn, 0)
        notes_toggle_row.addStretch(1)
        card_lay.addLayout(notes_toggle_row)

        self.description_edit = QPlainTextEdit()
        self.description_edit.setMinimumWidth(0)
        self.description_edit.setFixedHeight(78)
        self.description_edit.setPlaceholderText(
            "Optional backstory on how they met, shared habits, or unfinished history..."
        )
        self.description_edit.setAccessibleName("Optional backstory notes")
        self.description_edit.textChanged.connect(self._on_detail_edited)
        self.description_edit.setVisible(False)
        card_lay.addWidget(self.description_edit)

        detail_lay.addWidget(self.detail_card)
        detail_lay.addStretch(1)
        self.detail_stack.addWidget(detail_host)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        w = self.width()
        if w > 0:
            left_target = 180 if w < 700 else (216 if w < 960 else 248)
            right_target = max(240, w - left_target - 12)
            self.splitter.setSizes([left_target, right_target])

    # === Public Document & Studio Contract ===

    def links(self) -> tuple[SocialLink, ...]:
        return tuple(self._links)

    def selected_npc_name(self) -> str:
        link = self._current_link()
        if link is None:
            return ""
        return resolve_social_npc_id(link) or link.name.strip()

    def load_document(
        self,
        document: dict[str, Any],
        *,
        project_file: Path | str | None = None,
        game_root: Path | str | None = None,
    ) -> None:
        """Load ``character['relationships']`` without emitting change signals."""
        self._loading = True
        try:
            self._document_ref = document if isinstance(document, dict) else {}
            if isinstance(self._document_ref.get("character"), dict):
                self._character_ref = self._document_ref["character"]
            else:
                self._character_ref = self._document_ref
            self._project_file = Path(project_file) if project_file else None
            self._game_root = Path(game_root) if game_root else None
            self._links = list(parse_social_circle(self._character_ref))
            self._selected_index = 0 if self._links else -1
            self._refresh_list()
            self._refresh_detail()
            self._emit_context_if_changed(force=False)
        finally:
            self._loading = False

    def apply_to_character(self, character: dict[str, Any]) -> None:
        """Write current links into ``character['relationships']`` preserving story dicts."""
        if isinstance(character, dict):
            character["relationships"] = serialize_social_circle(self._links)

    def workspace_context_fragment(self) -> dict[str, Any]:
        return {
            "social_circle_count": len(self._links),
            "selected_social_npc": self.selected_npc_name(),
        }

    def focus_anchor(self, anchor: StudioAnchor | str) -> bool:
        parsed = parse_studio_anchor(anchor) if isinstance(anchor, str) else anchor
        if parsed is None or parsed.scheme != "social":
            return False
        target = parsed.target_id.strip()
        if not target:
            return True
        folded = target.casefold()
        for idx, link in enumerate(self._links):
            candidates = {
                link.id.casefold(),
                link.name.strip().casefold(),
                resolve_social_npc_id(link).casefold(),
            }
            if folded in candidates:
                self._select_index(idx)
                return True
        return False

    def refresh_from_external_edit(
        self,
        document: dict[str, Any],
        *,
        project_file: Path | str | None = None,
        game_root: Path | str | None = None,
        receipt: dict[str, Any] | None = None,
    ) -> None:
        """Refresh after an external/AI edit while preserving selection and scroll position."""
        prev_link = self._current_link()
        prev_id = prev_link.id if prev_link is not None else ""
        prev_name = prev_link.name.strip().casefold() if prev_link is not None else ""
        prev_scroll = self.detail_scroll.verticalScrollBar().value()

        self._loading = True
        try:
            self._document_ref = document if isinstance(document, dict) else {}
            if isinstance(self._document_ref.get("character"), dict):
                self._character_ref = self._document_ref["character"]
            else:
                self._character_ref = self._document_ref
            if project_file is not None:
                self._project_file = Path(project_file)
            if game_root is not None:
                self._game_root = Path(game_root)
            self._links = list(parse_social_circle(self._character_ref))

            restored = -1
            if prev_id:
                restored = next((i for i, l in enumerate(self._links) if l.id == prev_id), -1)
            if restored < 0 and prev_name:
                restored = next(
                    (i for i, l in enumerate(self._links) if l.name.strip().casefold() == prev_name),
                    -1,
                )
            if restored < 0 and self._links:
                restored = min(max(0, self._selected_index), len(self._links) - 1)
            self._selected_index = restored

            self._refresh_list()
            self._refresh_detail()

            if isinstance(receipt, dict) and receipt.get("anchor"):
                self.focus_anchor(str(receipt["anchor"]))
            self.detail_scroll.verticalScrollBar().setValue(prev_scroll)
        finally:
            self._loading = False
        self._emit_context_if_changed(force=False)

    def add_connection(
        self,
        name: str,
        *,
        relation: str = "Friend",
        game_relation: str = "",
        export_to_game: bool = True,
        description: str = "",
    ) -> SocialLink:
        """Append a new connection, select it, sync the character dict, and emit ``changed``."""
        new_link = SocialLink(
            id=str(uuid.uuid4()),
            name=name.strip(),
            relation=relation.strip() or "Friend",
            game_relation=game_relation,
            export_to_game=bool(export_to_game),
            description=description,
        )
        self._links.append(new_link)
        self._selected_index = len(self._links) - 1
        self._filter_text = ""
        with QSignalBlocker(self.filter_edit):
            self.filter_edit.clear()
        self._sync_to_character()
        self._refresh_list()
        self._refresh_detail()
        self._emit_changed()
        return new_link

    # === Internal Helpers ===

    def _character_display_name(self) -> str:
        return str(self._character_ref.get("name") or "").strip() or "Your character"

    def _self_npc_ids(self) -> set[str]:
        ids: set[str] = set()
        internal = str(self._character_ref.get("internal_name") or "").strip()
        if internal:
            ids.add(internal)
        return ids

    def _current_link(self) -> SocialLink | None:
        if 0 <= self._selected_index < len(self._links):
            return self._links[self._selected_index]
        return None

    def _sync_to_character(self) -> None:
        if isinstance(self._character_ref, dict):
            self._character_ref["relationships"] = serialize_social_circle(self._links)

    def _emit_changed(self) -> None:
        if not self._loading:
            self.changed.emit()
            self._emit_context_if_changed(force=False)

    def _emit_context_if_changed(self, *, force: bool = False) -> None:
        key = (len(self._links), self.selected_npc_name())
        if force or key != self._last_context_key:
            self._last_context_key = key
            if not self._loading:
                self.contextChanged.emit()

    def _select_index(self, index: int) -> None:
        if not (0 <= index < len(self._links)):
            return
        self._selected_index = index
        self._refresh_list()
        self._refresh_detail()
        self._emit_context_if_changed(force=False)

    def _refresh_summary(self) -> None:
        total = len(self._links)
        if total == 0:
            self.summary_label.setText("No valley connections yet")
            return
        shared = sum(1 for link in self._links if exports_to_friends_and_family(link, self._character_ref))
        word = "connection" if total == 1 else "connections"
        self.summary_label.setText(f"{total} {word} · {shared} in Stardew gossip")

    def _refresh_list(self) -> None:
        self._refresh_summary()
        needle = self._filter_text.strip().casefold()
        with QSignalBlocker(self.connection_list):
            self.connection_list.clear()
            selected_row = -1
            for idx, link in enumerate(self._links):
                display_name = link.name.strip() or "(Unnamed villager)"
                badge = _friendly_relation_badge(link)
                haystack = f"{display_name} {link.relation} {badge}".casefold()
                if needle and needle not in haystack:
                    continue
                item = QListWidgetItem(
                    QIcon(_villager_portrait_pixmap(display_name, self._game_root, 26)),
                    f"{display_name}\n{badge}",
                )
                item.setData(Qt.ItemDataRole.UserRole, idx)
                self.connection_list.addItem(item)
                if idx == self._selected_index:
                    selected_row = self.connection_list.count() - 1
            if selected_row >= 0:
                self.connection_list.setCurrentRow(selected_row)

    def _refresh_detail(self) -> None:
        link = self._current_link()
        if link is None:
            self.detail_stack.setCurrentIndex(0)
            char_name = self._character_display_name()
            self.empty_body.setText(
                f"Add friends, rivals, mentors, or family members {char_name} knows around Pelican Town. "
                "Shared connections appear in Stardew Valley's villager gossip and ambient greetings."
            )
            return

        self.detail_stack.setCurrentIndex(1)
        prev_loading = self._loading
        self._loading = True
        try:
            display_name = link.name.strip()
            self.portrait_badge.setPixmap(_villager_portrait_pixmap(display_name or "?", self._game_root, 36))

            with QSignalBlocker(self.villager_combo), QSignalBlocker(self.villager_combo.lineEdit()):
                found = self.villager_combo.findText(display_name, Qt.MatchFlag.MatchFixedString)
                if found >= 0:
                    self.villager_combo.setCurrentIndex(found)
                else:
                    self.villager_combo.setCurrentIndex(-1)
                    self.villager_combo.setEditText(display_name)

            with QSignalBlocker(self.export_checkbox):
                self.export_checkbox.setChecked(bool(link.export_to_game))

            has_named = bool(link.game_relation.strip())
            with QSignalBlocker(self.mode_friend_radio), QSignalBlocker(self.mode_named_radio):
                self.mode_named_radio.setChecked(has_named)
                self.mode_friend_radio.setChecked(not has_named)
            self.named_box.setVisible(has_named)

            with QSignalBlocker(self.game_relation_edit):
                self.game_relation_edit.setText(link.game_relation)

            with QSignalBlocker(self.relative_preset_combo):
                preset_idx = self.relative_preset_combo.findData(link.game_relation.strip())
                self.relative_preset_combo.setCurrentIndex(preset_idx if preset_idx >= 0 else 0)

            with QSignalBlocker(self.relation_title_edit):
                self.relation_title_edit.setText(link.relation)

            has_notes = bool(link.description.strip())
            with QSignalBlocker(self.description_edit), QSignalBlocker(self.notes_toggle_btn):
                self.description_edit.setPlainText(link.description)
                self.notes_toggle_btn.setChecked(has_notes)
                self.description_edit.setVisible(has_notes)
                self.notes_toggle_btn.setText(
                    "Optional backstory notes (written)" if has_notes else "Optional backstory notes"
                )

            self.story_preserved_badge.setVisible(bool(link.story))
            self._refresh_preview_and_issues(link)
        finally:
            self._loading = prev_loading

    def _refresh_preview_and_issues(self, link: SocialLink) -> None:
        speaker = self._character_display_name()
        target = resolve_social_npc_id(link) or link.name.strip() or "villager"
        self.gossip_preview_label.setText(
            preview_gossip_sentence(speaker, target, link.game_relation, sample_item="Amethyst")
        )
        if not link.export_to_game:
            self.gossip_rule_note.setText(
                "Saved in character notes only — check 'Include in game' to share in Stardew gossip."
            )
        elif not normalize_game_relation(link.game_relation):
            self.gossip_rule_note.setText(
                f"Blank relation tag: Stardew names {target} directly instead of saying 'my friend'."
            )
        else:
            self.gossip_rule_note.setText(
                'Stardew places this word right after "my " in villager gift-hint gossip.'
            )

        # Grammar check on raw authored game_relation
        raw_rel = link.game_relation.strip()
        if raw_rel and not raw_rel.startswith("[LocalizedText "):
            if _LEADING_MY_RE.match(raw_rel):
                suggested = normalize_game_relation(raw_rel)
                target_desc = f"'{suggested}'" if suggested else "blank (Friend)"
                self.grammar_hint.setText(
                    f"Stardew adds 'my' automatically — save as {target_desc}."
                )
                self.grammar_bar.setVisible(True)
            elif raw_rel.casefold() in ("friend", "friends", "none"):
                self.grammar_hint.setText(
                    "Leave blank for friends so Stardew says their name instead of 'my friend'."
                )
                self.grammar_bar.setVisible(True)
            elif _TRAILING_PUNCT_RE.search(raw_rel):
                self.grammar_hint.setText("Remove trailing punctuation so it fits cleanly after 'my'.")
                self.grammar_bar.setVisible(True)
            else:
                self.grammar_bar.setVisible(False)
        else:
            self.grammar_bar.setVisible(False)

        # Surface any link-specific validation issue cleanly
        all_issues = validate_social_circle(self._links, self_npc_ids=self._self_npc_ids())
        prefix = f"relationships.{self._selected_index}."
        mine = [
            item for item in all_issues
            if item.get("field", "").startswith(prefix) and not item.get("field", "").endswith(".game_relation")
        ]
        if mine:
            first = mine[0]
            self.issue_notice.setText(first["message"])
            tone = "error" if first.get("level") == "error" else "warning"
            if self.issue_notice.property("tone") != tone:
                self.issue_notice.setProperty("tone", tone)
                self.issue_notice.style().unpolish(self.issue_notice)
                self.issue_notice.style().polish(self.issue_notice)
            self.issue_notice.setVisible(True)
        else:
            self.issue_notice.setVisible(False)

    # === Slots ===

    def _on_filter_changed(self, text: str) -> None:
        self._filter_text = text
        self._refresh_list()

    def _on_list_row_changed(self, row: int) -> None:
        if self._loading or row < 0:
            return
        item = self.connection_list.item(row)
        if item is None:
            return
        idx = int(item.data(Qt.ItemDataRole.UserRole))
        if idx != self._selected_index and 0 <= idx < len(self._links):
            self._selected_index = idx
            self._refresh_detail()
            self._emit_context_if_changed(force=False)

    def _on_relation_mode_toggled(self, friend_checked: bool) -> None:
        if self._loading:
            return
        self.named_box.setVisible(not friend_checked)
        if friend_checked:
            with QSignalBlocker(self.game_relation_edit):
                self.game_relation_edit.clear()
        self._on_detail_edited()

    def _on_relative_preset_picked(self, index: int) -> None:
        if self._loading or index <= 0:
            return
        token = str(self.relative_preset_combo.itemData(index) or "")
        if token == "__friend__":
            self._apply_quick_relation("")
        elif token:
            self._apply_quick_relation(token)

    def _apply_quick_relation(self, value: str) -> None:
        if self._current_link() is None:
            return
        if not value:
            self.mode_friend_radio.setChecked(True)
            with QSignalBlocker(self.game_relation_edit):
                self.game_relation_edit.clear()
            self.named_box.setVisible(False)
        else:
            with QSignalBlocker(self.mode_named_radio), QSignalBlocker(self.mode_friend_radio):
                self.mode_named_radio.setChecked(True)
            self.named_box.setVisible(True)
            with QSignalBlocker(self.game_relation_edit):
                self.game_relation_edit.setText(value)
        self._on_detail_edited()

    def _fix_relation_grammar(self) -> None:
        cleaned = normalize_game_relation(self.game_relation_edit.text())
        if not cleaned:
            self._apply_quick_relation("")
        else:
            with QSignalBlocker(self.game_relation_edit):
                self.game_relation_edit.setText(cleaned)
            self._on_detail_edited()

    def _on_notes_toggled(self, expanded: bool) -> None:
        self.description_edit.setVisible(bool(expanded))

    def _on_detail_edited(self, *_args) -> None:
        if self._loading:
            return
        link = self._current_link()
        if link is None:
            return
        new_name = self.villager_combo.currentText().strip()
        new_export = self.export_checkbox.isChecked()
        new_game_rel = "" if self.mode_friend_radio.isChecked() else self.game_relation_edit.text()
        new_relation = self.relation_title_edit.text().strip() or "Friend"
        new_desc = self.description_edit.toPlainText()

        updated = replace(
            link,
            name=new_name,
            relation=new_relation,
            game_relation=new_game_rel,
            export_to_game=new_export,
            description=new_desc,
        )
        if updated == link:
            return
        self._links[self._selected_index] = updated
        self.portrait_badge.setPixmap(_villager_portrait_pixmap(new_name or "?", self._game_root, 36))
        self.notes_toggle_btn.setText(
            "Optional backstory notes (written)" if new_desc.strip() else "Optional backstory notes"
        )
        self._sync_to_character()
        self._refresh_list()
        self._refresh_preview_and_issues(updated)
        self._emit_changed()

    def _open_add_dialog(self) -> None:
        existing = {
            (resolve_social_npc_id(link) or link.name.strip())
            for link in self._links
            if (resolve_social_npc_id(link) or link.name.strip())
        }
        dlg = AddSocialConnectionDialog(
            existing_names=existing,
            game_root=self._game_root,
            parent=self,
        )
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.chosen_name():
                self.add_connection(dlg.chosen_name())
        finally:
            dlg.deleteLater()

    def _remove_selected(self) -> None:
        if not (0 <= self._selected_index < len(self._links)):
            return
        self._links.pop(self._selected_index)
        if not self._links:
            self._selected_index = -1
        else:
            self._selected_index = min(self._selected_index, len(self._links) - 1)
        self._sync_to_character()
        self._refresh_list()
        self._refresh_detail()
        self._emit_changed()

    def _on_ask_ai_clicked(self) -> None:
        char_name = self._character_display_name()
        selected = self.selected_npc_name()
        if selected:
            prompt = (
                f"Help me flesh out {char_name}'s social circle connection with {selected}, "
                "including a natural Stardew gossip relation and brief backstory notes."
            )
        else:
            prompt = (
                f"Suggest 4 to 6 fitting Pelican Town friendships, mentors, or rivals for {char_name}'s "
                "social circle with natural Stardew gossip relations."
            )
        self.openDesignerRequested.emit(prompt)


__all__ = [
    "AddSocialConnectionDialog",
    "SocialCirclePage",
    "vanilla_villager_names",
]
