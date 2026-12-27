"""Step 2 — Cast & Stage: spacious 2-column room setup for Heart Events Studio.

Left column (62%):
- One crisp 34px bar above the live map slot (conditional Scene switcher when
  the event has >1 scene + "Edit place..." | "Place cast" | "Frame camera" |
  quiet "Grid & walls" toggle).
- Huge unobstructed StageCanvas host (`self.stage_slot: QVBoxLayout`).
- Subtle 1-line drag hint underneath.

Right column (38%, smoothly stacking vertically below 700px):
- Card 1 — Who is in this scene: compact scrollable cast list (handles 1–40
  actors with zero horizontal overflow even at 740px), inline Facing buttons,
  Outfit picker (+ Paint event outfit...), "Starts offstage" toggle, Remove,
  and "+ Add villager" / "+ Add creature or cameo" actions.
- Card 2 — Mood, music & starting props: searchable Music dropdown, 3 clean
  Lighting pills (Natural time / Full bright / Custom tint with color swatch,
  darkness slider, and honest outdoor-rain note), Transition in selector,
  "+ Place starting prop or lantern", and conditional "Clear farm / house
  obstacles" (visible on Farm & FarmHouse).
"""
from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
import json
from pathlib import Path
from typing import Any, cast

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QBoxLayout,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QCompleter,
    QFrame,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.event_assets import EventAssetPack
from meetcute_core.locations import location_name
from meetcute_core.story import (
    AmbientMood,
    InitialPropPlacement,
    LightingMode,
    MAX_ACTORS_PER_CUT,
    SceneCut,
    SceneTransitionKind,
    StoryEvent,
)
from ..schedule_time import install_wheel_guard
from ..skin import COLORS, ui_font
from ..widgets import button, card, label
from .icons import event_icon


_OUTDOOR_VANILLA_MAPS = frozenset({
    "Town", "Beach", "Forest", "Mountain", "BusStop", "Railroad", "Backwoods",
    "Farm", "Woods", "Desert", "IslandSouth", "IslandNorth", "IslandWest",
    "IslandEast", "IslandSouthEast", "Summit",
})

_OBSTACLE_CLEAR_MAPS = frozenset({"Farm", "FarmHouse"})

_MUSIC_OPTIONS: tuple[tuple[str, str], ...] = (
    ("continue", "Keep current music"),
    ("none", "Silence"),
    ("sweet", "Warm & tender"),
    ("sadpiano", "Quiet piano"),
    ("distantBanjo", "Cozy banjo"),
    ("jaunty", "Playful & upbeat"),
    ("shimmeringBastion", "Mysterious"),
    ("nightTime", "Evening crickets"),
    ("CloudCountry", "Dreamy"),
    ("AbigailFlute", "Soft flute"),
    ("starlight", "Starlight"),
    ("honkytonk", "Saloon lively"),
    ("rain", "Rain ambiance"),
)

_TRANSITION_OPTIONS: tuple[tuple[str, str], ...] = (
    ("global_fade", "Slow fade"),
    ("fade", "Fast fade"),
    ("fade_unfade", "Fade & unfade"),
    ("instant", "Instant"),
    ("black_reveal", "Black screen reveal"),
    ("stay_black", "Stay dark"),
)

_FACING_BUTTONS: tuple[tuple[int, str, str], ...] = (
    (0, "↑", "Up"),
    (1, "→", "Right"),
    (2, "↓", "Down"),
    (3, "←", "Left"),
)


@lru_cache(maxsize=1)
def _vanilla_item_names() -> dict[str, str]:
    data_path = Path(__file__).resolve().parents[2] / "meetcute_core" / "data" / "vanilla_items.json"
    if not data_path.is_file():
        return {"395": "Coffee", "346": "Beer", "614": "Green Tea", "613": "Apple"}
    try:
        raw = json.loads(data_path.read_text(encoding="utf-8"))
        return {str(it["id"]): str(it["name"]) for it in raw.get("items", []) if "id" in it and "name" in it}
    except (OSError, ValueError, KeyError):
        return {}


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


def _friendly_item_label(item_id: str | None) -> str:
    if not item_id:
        return "Prop"
    clean = item_id.strip()
    bare = clean[3:] if clean.startswith("(") and ")" in clean[:5] else clean
    return _vanilla_item_names().get(bare, clean)


def _starting_prop_label(prop: InitialPropPlacement, assets: EventAssetPack) -> tuple[str, bool, str | None]:
    """Return ``(friendly_name, is_placeholder, prop_asset_id)`` for a starting prop."""
    if prop.prop_asset_id:
        asset = assets.get_prop(prop.prop_asset_id)
        if asset is not None:
            return (asset.name or asset.slug or "Custom prop", bool(asset.placeholder), asset.id)
        return (prop.prop_asset_id, False, None)
    if prop.item_id:
        return (_friendly_item_label(prop.item_id), False, None)
    if prop.big_craftable_id:
        return (f"Furniture ({prop.big_craftable_id})", False, None)
    if prop.lantern_radius is not None:
        return ("Warm Lantern Glow", False, None)
    return ("Starting prop", False, None)


def _compact_combo(combo: QComboBox, min_chars: int = 6) -> QComboBox:
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(min_chars)
    combo.setMinimumWidth(0)
    combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    return install_wheel_guard(combo)


def _amber_badge_btn_css() -> str:
    return (
        f"QPushButton {{ border-image: none; background: {COLORS['warning_soft']}; "
        f"border: 1px solid {COLORS['warning_rule']}; border-radius: 4px; "
        f"padding: 2px 7px; min-height: 20px; min-width: 0px; "
        f"font-size: 11px; font-weight: 600; color: {COLORS['warning']}; }}"
        f"QPushButton:hover {{ background: {COLORS['gold_soft']}; border-color: {COLORS['cedar_dark']}; }}"
    )


def _card_action_btn_css() -> str:
    return (
        f"QPushButton {{ border-image: none; background: {COLORS['paper']}; "
        f"border: 1px solid {COLORS['cedar_button']}; border-radius: 5px; "
        f"padding: 4px 6px; min-height: 24px; min-width: 0px; "
        f"font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
        f"QPushButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
        f"QPushButton:pressed {{ background: {COLORS['pressed']}; }}"
        f"QPushButton:disabled {{ background: {COLORS['page']}; border-color: {COLORS['rule']}; color: {COLORS['disabled']}; }}"
    )


def _actor_display_name(
    actor_id: str,
    *,
    assets: EventAssetPack,
    character: dict[str, Any] | None = None,
) -> str:
    if actor_id == "$npc":
        name = (character or {}).get("name")
        return str(name) if name else "Your character"
    if actor_id == "farmer":
        return "Farmer"
    if actor_id.startswith("temp:"):
        ta = assets.get_temp_actor(actor_id)
        if ta is not None:
            return ta.display_name or ta.name or ta.slug
        return actor_id.removeprefix("temp:")
    return actor_id


class CastStageStep(QWidget):
    """Step 2 of Heart Events Studio: live map stage host + Cast & Mood panel."""

    sceneIndexChanged = Signal(int)
    modeChanged = Signal(str)
    gridToggled = Signal(bool)
    actorSelected = Signal(str)
    actorFacingChanged = Signal(str, int)
    actorOutfitChanged = Signal(str, str)
    actorOffstageChanged = Signal(str, bool)
    actorRemoved = Signal(str)
    addVillagerRequested = Signal()
    addTempActorRequested = Signal()
    paintOutfitRequested = Signal(str)
    sceneMoodChanged = Signal(object)
    editPlaceRequested = Signal(int)
    addStartingPropRequested = Signal()
    removeStartingPropRequested = Signal(str)
    fixAssetRequested = Signal(str, str)
    generateAssetRequested = Signal(str, str)
    clearObstaclesRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("castStageStep")
        self.setAccessibleName("Step 2: Cast and stage setup")

        self._loading = False
        self._event: StoryEvent | None = None
        self._cut_index: int = 0
        self._scene: SceneCut | None = None
        self._assets: EventAssetPack = EventAssetPack()
        self._character: dict[str, Any] = {}
        self._selected_actor_id: str = ""
        self._previous_outfit_id: str = ""
        self._mode: str = "place"
        self._tint_hex: str = "#607090"
        self._stacked: bool = False
        self._artwork_enabled: bool = True

        self._build_ui()

    def set_artwork_enabled(self, enabled: bool) -> None:
        self._artwork_enabled = bool(enabled)
        if self._scene is not None:
            self._sync_selected_actor_controls()
            self._rebuild_starting_props_list()

    def _build_ui(self) -> None:
        self.setStyleSheet(f"QWidget#castStageStep {{ background: {COLORS['page']}; }}")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 10, 8, 10)
        outer.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(8)

        self.left_col = self._build_stage_column()
        self.right_scroll = self._build_right_panel()

        self.splitter.addWidget(self.left_col)
        self.splitter.addWidget(self.right_scroll)
        self.splitter.setStretchFactor(0, 62)
        self.splitter.setStretchFactor(1, 38)
        outer.addWidget(self.splitter, 1)

    def _build_stage_column(self) -> QWidget:
        col = QWidget()
        col.setMinimumWidth(0)
        lay = QVBoxLayout(col)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        # Single crisp 34px bar above the live map
        self.stage_bar = QFrame()
        self.stage_bar.setObjectName("castStageBar")
        self.stage_bar.setFixedHeight(34)
        self.stage_bar.setStyleSheet(
            f"QFrame#castStageBar {{ border-image: none; background: {COLORS['highlight']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 6px; }}"
        )
        bar = QHBoxLayout(self.stage_bar)
        bar.setContentsMargins(4, 3, 4, 3)
        bar.setSpacing(2)

        bar_font = ui_font(11, semibold=True)
        self.scene_combo = QComboBox()
        self.scene_combo.setFont(bar_font)
        self.scene_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.scene_combo.setMinimumContentsLength(3)
        self.scene_combo.setMinimumWidth(80)
        self.scene_combo.setMaximumWidth(120)
        self.scene_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        install_wheel_guard(self.scene_combo)
        self.scene_combo.setAccessibleName("Active scene in this event")
        self.scene_combo.setStyleSheet(
            f"QComboBox {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['cedar_button']}; border-radius: 4px; "
            f"padding: 1px 16px 1px 5px; min-height: 22px; max-height: 24px; "
            f"font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
            "QComboBox::drop-down { width: 15px; border: none; }"
        )
        self.scene_combo.currentIndexChanged.connect(self._on_scene_combo_changed)
        self.scene_combo.setVisible(False)
        bar.addWidget(self.scene_combo, 1)

        bar_pill_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['cedar_button']}; border-radius: 5px; "
            f"padding: 2px 3px; min-height: 22px; min-width: 0px; "
            f"font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
            f"QToolButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
            f"QToolButton:checked {{ border-image: none; background: {COLORS['gold_soft']}; "
            f"border: 1.5px solid {COLORS['cedar_dark']}; color: {COLORS['text']}; }}"
        )

        self.edit_place_btn = QToolButton()
        self.edit_place_btn.setFont(bar_font)
        self.edit_place_btn.setText("Change place…")
        self.edit_place_btn.setAccessibleName("Change this scene's place or set")
        self.edit_place_btn.setStyleSheet(bar_pill_css)
        self.edit_place_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.edit_place_btn.clicked.connect(lambda: self.editPlaceRequested.emit(self._cut_index))
        bar.addWidget(self.edit_place_btn)

        bar.addStretch(1)

        self.mode_group = QButtonGroup(self)
        self.place_mode_btn = QToolButton()
        self.place_mode_btn.setFont(bar_font)
        self.place_mode_btn.setText("Place cast")
        self.place_mode_btn.setCheckable(True)
        self.place_mode_btn.setChecked(True)
        self.place_mode_btn.setStyleSheet(bar_pill_css)
        self.place_mode_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.place_mode_btn.setAccessibleName("Place and drag cast members on the map")
        self.place_mode_btn.clicked.connect(lambda: self._select_mode("place", emit=True))

        self.camera_mode_btn = QToolButton()
        self.camera_mode_btn.setFont(bar_font)
        self.camera_mode_btn.setText("Frame camera")
        self.camera_mode_btn.setCheckable(True)
        self.camera_mode_btn.setStyleSheet(bar_pill_css)
        self.camera_mode_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.camera_mode_btn.setAccessibleName("Frame the starting camera viewport")
        self.camera_mode_btn.clicked.connect(lambda: self._select_mode("camera", emit=True))

        self.mode_group.addButton(self.place_mode_btn)
        self.mode_group.addButton(self.camera_mode_btn)
        bar.addWidget(self.place_mode_btn)
        bar.addWidget(self.camera_mode_btn)

        self.grid_btn = QToolButton()
        self.grid_btn.setFont(bar_font)
        self.grid_btn.setText("Grid && walls")
        self.grid_btn.setCheckable(True)
        self.grid_btn.setChecked(False)
        self.grid_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.grid_btn.setAccessibleName("Toggle tile grid and walkable wall highlights")
        self.grid_btn.setStyleSheet(
            f"QToolButton {{ border-image: none; background: transparent; "
            f"border: 1px solid transparent; border-radius: 5px; "
            f"padding: 2px 4px; min-height: 22px; min-width: 0px; "
            f"font-size: 11px; font-weight: 600; color: {COLORS['muted']}; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['rule']}; color: {COLORS['text']}; }}"
            f"QToolButton:checked {{ background: {COLORS['selected']}; border-color: {COLORS['cedar_button']}; color: {COLORS['text']}; }}"
        )
        self.grid_btn.toggled.connect(self._on_grid_toggled)
        bar.addWidget(self.grid_btn)

        lay.addWidget(self.stage_bar)

        # Unobstructed StageCanvas mount slot
        self.stage_host = QFrame()
        self.stage_host.setObjectName("castStageHost")
        self.stage_host.setMinimumHeight(260)
        self.stage_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.stage_host.setStyleSheet(
            f"QFrame#castStageHost {{ border-image: none; background: {COLORS['stage_dark']}; "
            f"border: 1.5px solid {COLORS['canvas_frame']}; border-radius: 6px; }}"
        )
        self.stage_slot = QVBoxLayout(self.stage_host)
        self.stage_slot.setContentsMargins(0, 0, 0, 0)
        self.stage_slot.setSpacing(0)
        lay.addWidget(self.stage_host, 1)

        self.stage_hint = label(
            "Drag anyone to place them. Hold Shift while dragging to nudge by pixels.",
            "hint",
            True,
        )
        lay.addWidget(self.stage_hint)
        return col

    def _build_right_panel(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(240)
        scroll.setStyleSheet(f"QScrollArea {{ background: {COLORS['page']}; border: none; }}")

        body = QWidget()
        body.setObjectName("castStageRightBody")
        body.setStyleSheet(f"QWidget#castStageRightBody {{ background: {COLORS['page']}; }}")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 4, 4)
        lay.setSpacing(12)

        self._build_cast_card(lay)
        self._build_mood_card(lay)
        lay.addStretch()

        scroll.setWidget(body)
        return scroll

    def _build_cast_card(self, parent_lay: QVBoxLayout) -> None:
        cast_card, cl = card()
        cl.setContentsMargins(10, 10, 10, 12)
        cl.setSpacing(9)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        head.addWidget(label("Who is in this scene", "sectionTitle", True), 1)
        self.cast_count_badge = label("0", "badge")
        head.addWidget(self.cast_count_badge)
        cl.addLayout(head)

        self.cast_list = QListWidget()
        self.cast_list.setObjectName("castStageActorList")
        self.cast_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.cast_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.cast_list.setMinimumHeight(64)
        self.cast_list.setMaximumHeight(156)
        self.cast_list.setAccessibleName("Cast members in this scene")
        self.cast_list.currentRowChanged.connect(self._on_cast_row_changed)
        cl.addWidget(self.cast_list)

        # Highlighted inline controls for the selected cast member
        self.actor_detail_box = QFrame()
        self.actor_detail_box.setObjectName("selectedActorBox")
        self.actor_detail_box.setStyleSheet(
            f"QFrame#selectedActorBox {{ border-image: none; background: {COLORS['highlight']}; "
            f"border: 1px solid {COLORS['gold_rule']}; border-radius: 6px; }}"
        )
        dl = QVBoxLayout(self.actor_detail_box)
        dl.setContentsMargins(10, 8, 10, 10)
        dl.setSpacing(8)

        dhead = QHBoxLayout()
        dhead.setContentsMargins(0, 0, 0, 0)
        dhead.setSpacing(6)
        self.selected_actor_name_lbl = label("No one selected", "fieldLabel")
        dhead.addWidget(self.selected_actor_name_lbl, 1)
        self.remove_actor_btn = button("Remove", self._on_remove_actor_clicked, "quiet")
        self.remove_actor_btn.setAccessibleName("Remove selected cast member from this scene")
        dhead.addWidget(self.remove_actor_btn)
        dl.addLayout(dhead)

        face_row = QHBoxLayout()
        face_row.setContentsMargins(0, 0, 0, 0)
        face_row.setSpacing(4)
        face_row.addWidget(label("Facing", "muted"))
        face_row.addSpacing(4)
        self.facing_group = QButtonGroup(self)
        self.facing_buttons: dict[int, QToolButton] = {}
        arrow_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['cedar_button']}; border-radius: 4px; "
            f"padding: 0px; min-height: 0px; min-width: 0px; font-weight: 700; color: {COLORS['text']}; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
            f"QToolButton:checked {{ background: {COLORS['gold_soft']}; border: 1.5px solid {COLORS['cedar_dark']}; }}"
        )
        for fval, arrow, fname in _FACING_BUTTONS:
            btn = QToolButton()
            btn.setText(arrow)
            btn.setCheckable(True)
            btn.setFixedSize(28, 26)
            btn.setStyleSheet(arrow_css)
            btn.setToolTip(f"Face {fname.lower()}")
            btn.setAccessibleName(f"Face {fname}")
            btn.clicked.connect(lambda _=False, v=fval: self._on_facing_clicked(v))
            self.facing_group.addButton(btn, fval)
            self.facing_buttons[fval] = btn
            face_row.addWidget(btn)
        face_row.addStretch()
        dl.addLayout(face_row)

        outfit_row = QHBoxLayout()
        outfit_row.setContentsMargins(0, 0, 0, 0)
        outfit_row.setSpacing(6)
        outfit_row.addWidget(label("Outfit", "muted"))
        self.outfit_combo = _compact_combo(QComboBox(), 6)
        self.outfit_combo.setAccessibleName("Selected cast member's outfit")
        self.outfit_combo.currentIndexChanged.connect(self._on_outfit_changed)
        outfit_row.addWidget(self.outfit_combo, 1)
        dl.addLayout(outfit_row)

        self.offstage_check = QCheckBox("Starts offstage")
        self.offstage_check.setAccessibleName("Selected cast member starts offstage")
        self.offstage_check.toggled.connect(self._on_offstage_toggled)
        dl.addWidget(self.offstage_check)

        # Placeholder asset badges (Paint... / Generate with AI) for selected cameo or outfit
        self.actor_placeholder_host = QWidget()
        self.actor_placeholder_layout = QVBoxLayout(self.actor_placeholder_host)
        self.actor_placeholder_layout.setContentsMargins(0, 2, 0, 0)
        self.actor_placeholder_layout.setSpacing(5)
        self.actor_placeholder_host.setVisible(False)
        dl.addWidget(self.actor_placeholder_host)

        cl.addWidget(self.actor_detail_box)

        # Bottom add cast buttons (responsive direction so zero clipping at 740px!)
        self.add_cast_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self.add_cast_layout.setContentsMargins(0, 2, 0, 0)
        self.add_cast_layout.setSpacing(6)
        action_css = _card_action_btn_css()

        action_font = ui_font(11, semibold=True)
        self.add_villager_btn = button("+ Add villager…", self.addVillagerRequested.emit)
        self.add_villager_btn.setFont(action_font)
        self.add_villager_btn.setStyleSheet(action_css)
        self.add_villager_btn.setAccessibleName("Add a villager to this scene")
        self.add_cast_layout.addWidget(self.add_villager_btn)

        self.add_cameo_btn = button("+ Add creature, pet or vehicle", self.addTempActorRequested.emit)
        self.add_cameo_btn.setFont(action_font)
        self.add_cameo_btn.setStyleSheet(action_css)
        self.add_cameo_btn.setIcon(event_icon("sparkle", 13))
        self.add_cameo_btn.setIconSize(QSize(13, 13))
        self.add_cameo_btn.setAccessibleName("Add a creature, pet, or vehicle to this scene")
        self.add_cast_layout.addWidget(self.add_cameo_btn)

        cl.addLayout(self.add_cast_layout)
        parent_lay.addWidget(cast_card)

    def _build_mood_card(self, parent_lay: QVBoxLayout) -> None:
        mood_card, ml = card()
        ml.setContentsMargins(10, 10, 10, 12)
        ml.setSpacing(9)

        ml.addWidget(label("Mood, music & starting props", "sectionTitle", True))

        # Searchable music dropdown (setEditable before wheel guard so StrongFocus sticks)
        ml.addWidget(label("Music", "fieldLabel"))
        music_box = QComboBox()
        music_box.setEditable(True)
        music_box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.music_combo = _compact_combo(music_box, 8)
        self.music_combo.setAccessibleName("Scene background music")
        for key, caption in _MUSIC_OPTIONS:
            self.music_combo.addItem(caption, key)
            self.music_combo.setItemData(
                self.music_combo.count() - 1,
                f"{caption} ({key})",
                Qt.ItemDataRole.ToolTipRole,
            )
        completer = self.music_combo.completer()
        if completer is not None:
            completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
            completer.setFilterMode(Qt.MatchFlag.MatchContains)
            completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.music_combo.currentIndexChanged.connect(self._on_mood_edited)
        self.music_combo.lineEdit().editingFinished.connect(self._on_mood_edited)
        ml.addWidget(self.music_combo)

        # Equal-width 3-segment Lighting bar that fits cleanly on ONE row at 740px and 1120px!
        ml.addWidget(label("Lighting", "fieldLabel"))
        light_row = QHBoxLayout()
        light_row.setContentsMargins(0, 0, 0, 0)
        light_row.setSpacing(4)
        self.lighting_group = QButtonGroup(self)
        self.lighting_buttons: dict[str, QToolButton] = {}
        light_font = ui_font(11, semibold=True)
        light_pill_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['cedar_button']}; border-radius: 5px; "
            f"padding: 3px 4px; min-height: 24px; min-width: 0px; "
            f"font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
            f"QToolButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
            f"QToolButton:checked {{ border-image: none; background: {COLORS['gold_soft']}; "
            f"border: 1.5px solid {COLORS['cedar_dark']}; color: {COLORS['text']}; }}"
        )
        for key, caption, tip, stretch in (
            ("natural", "Natural", "Uses Stardew Valley's natural lighting for the scene's hour and weather.", 5),
            ("unlit_bright", "Full bright", "Keeps night scenes and dream sets crisp and evenly lit.", 7),
            ("custom", "Tint", "Applies a custom mood tint and darkness level.", 4),
        ):
            btn = QToolButton()
            btn.setFont(light_font)
            btn.setText(caption)
            btn.setCheckable(True)
            btn.setChecked(key == "natural")
            btn.setStyleSheet(light_pill_css)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setToolTip(tip)
            btn.setAccessibleName(f"Scene lighting: {caption}")
            btn.clicked.connect(lambda _=False, k=key: self._on_lighting_clicked(k))
            self.lighting_group.addButton(btn)
            self.lighting_buttons[key] = btn
            light_row.addWidget(btn, stretch)
        ml.addLayout(light_row)

        # Custom tint sub-drawer
        self.custom_tint_panel = QWidget()
        self.custom_tint_panel.setVisible(False)
        ctl = QVBoxLayout(self.custom_tint_panel)
        ctl.setContentsMargins(0, 2, 0, 0)
        ctl.setSpacing(6)

        swatch_row = QHBoxLayout()
        swatch_row.setContentsMargins(0, 0, 0, 0)
        swatch_row.setSpacing(8)
        self.tint_color_btn = QPushButton(self._tint_hex)
        self.tint_color_btn.setAccessibleName("Choose custom lighting tint color")
        self.tint_color_btn.clicked.connect(self._pick_tint_color)
        swatch_row.addWidget(self.tint_color_btn)

        self.darkness_slider = QSlider(Qt.Orientation.Horizontal)
        self.darkness_slider.setRange(0, 100)
        self.darkness_slider.setValue(45)
        self.darkness_slider.setAccessibleName("Custom tint darkness percentage")
        self.darkness_slider.valueChanged.connect(self._on_darkness_changed)
        swatch_row.addWidget(self.darkness_slider, 1)

        self.darkness_value_lbl = label("45%", "muted")
        swatch_row.addWidget(self.darkness_value_lbl)
        ctl.addLayout(swatch_row)

        self.rain_honesty_note = label("", "notice", True)
        self.rain_honesty_note.setProperty("tone", "warning")
        self.rain_honesty_note.setVisible(False)
        ctl.addWidget(self.rain_honesty_note)
        ml.addWidget(self.custom_tint_panel)

        # Transition in
        ml.addWidget(label("Transition in", "fieldLabel"))
        self.transition_combo = _compact_combo(QComboBox(), 8)
        self.transition_combo.setAccessibleName("Scene entrance transition")
        for key, caption in _TRANSITION_OPTIONS:
            self.transition_combo.addItem(caption, key)
        self.transition_combo.currentIndexChanged.connect(self._on_mood_edited)
        ml.addWidget(self.transition_combo)

        # Starting props list + PropFxPickerDialog trigger & obstacle clearing
        props_col = QVBoxLayout()
        props_col.setContentsMargins(0, 4, 0, 0)
        props_col.setSpacing(6)

        self.starting_props_host = QWidget()
        sp_outer = QVBoxLayout(self.starting_props_host)
        sp_outer.setContentsMargins(0, 0, 0, 0)
        sp_outer.setSpacing(4)
        sp_outer.addWidget(label("Starting props & effects", "fieldLabel"))
        self.starting_props_layout = QVBoxLayout()
        self.starting_props_layout.setContentsMargins(0, 0, 0, 0)
        self.starting_props_layout.setSpacing(4)
        sp_outer.addLayout(self.starting_props_layout)
        self.starting_props_host.setVisible(False)
        props_col.addWidget(self.starting_props_host)

        self.add_prop_btn = button("+ Add starting prop or effect…", self.addStartingPropRequested.emit)
        self.add_prop_btn.setFont(ui_font(11, semibold=True))
        self.add_prop_btn.setStyleSheet(_card_action_btn_css())
        self.add_prop_btn.setIcon(event_icon("prop", 13))
        self.add_prop_btn.setIconSize(QSize(13, 13))
        self.add_prop_btn.setAccessibleName("Add a starting prop or effect to this scene")
        props_col.addWidget(self.add_prop_btn)

        self.clear_obstacles_btn = button("Clear farm / house obstacles", self.clearObstaclesRequested.emit, "quiet")
        self.clear_obstacles_btn.setIcon(event_icon("wrench", 13))
        self.clear_obstacles_btn.setIconSize(QSize(13, 13))
        self.clear_obstacles_btn.setAccessibleName("Clear farm crops or farmhouse furniture obstacles")
        self.clear_obstacles_btn.setVisible(False)
        props_col.addWidget(self.clear_obstacles_btn)

        ml.addLayout(props_col)
        self._style_tint_swatch()
        parent_lay.addWidget(mood_card)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_responsive_layout()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_responsive_layout()

    def _sync_responsive_layout(self) -> None:
        w = max(1, self.width())
        h = max(1, self.height())
        should_stack = w < 700
        if should_stack != self._stacked:
            self._stacked = should_stack
            if should_stack:
                self.splitter.setOrientation(Qt.Orientation.Vertical)
                self.right_scroll.setMinimumWidth(0)
                self.stage_host.setMinimumHeight(140)
                self.left_col.setMaximumHeight(260)
            else:
                self.splitter.setOrientation(Qt.Orientation.Horizontal)
                self.right_scroll.setMinimumWidth(240)
                self.stage_host.setMinimumHeight(260)
                self.left_col.setMaximumHeight(16777215)
        if should_stack:
            avail_h = max(360, h - 20)
            stage_h = min(256, max(205, int(avail_h * 0.39)))
            self.splitter.setSizes([stage_h, max(240, avail_h - stage_h)])
            self._sync_cast_list_height()
        elif w >= 700:
            avail = max(400, w - 24)
            right_w = max(254, int(avail * 0.36))
            left_w = max(462, avail - right_w)
            self.splitter.setSizes([left_w, max(240, avail - left_w)])
            self._sync_cast_list_height()

        # Side-by-side add cast buttons only when the right card has ample width; stacked when narrow
        right_w_actual = self.right_scroll.width() if not should_stack else w
        btn_dir = QBoxLayout.Direction.LeftToRight if right_w_actual >= 360 else QBoxLayout.Direction.TopToBottom
        if self.add_cast_layout.direction() != btn_dir:
            self.add_cast_layout.setDirection(btn_dir)

    def _sync_cast_list_height(self) -> None:
        count = max(1, self.cast_list.count())
        max_cap = 88 if self._stacked else 152
        list_h = max(56, min(max_cap, count * 26 + 10))
        self.cast_list.setMinimumHeight(min(56, list_h))
        self.cast_list.setMaximumHeight(list_h)

    def active_mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        """Select ``"place"`` or ``"camera"`` tool mode without re-emitting."""
        normalized = "camera" if mode == "camera" else "place"
        self._select_mode(normalized, emit=False)

    def set_grid_visible(self, visible: bool) -> None:
        with QSignalBlocker(self.grid_btn):
            self.grid_btn.setChecked(bool(visible))

    def _select_mode(self, mode: str, *, emit: bool) -> None:
        self._mode = "camera" if mode == "camera" else "place"
        with QSignalBlocker(self.place_mode_btn), QSignalBlocker(self.camera_mode_btn):
            self.place_mode_btn.setChecked(self._mode == "place")
            self.camera_mode_btn.setChecked(self._mode == "camera")
        if self._mode == "camera":
            self.stage_hint.setText("Drag the golden camera frame to set where the screen opens.")
        else:
            self.stage_hint.setText("Drag anyone to place them. Hold Shift while dragging to nudge by pixels.")
        if emit and not self._loading:
            self.modeChanged.emit(self._mode)

    def load_scene(
        self,
        event: StoryEvent,
        cut_index: int,
        assets: EventAssetPack,
        *,
        selected_actor_id: str | None = None,
        character: dict[str, Any] | None = None,
    ) -> None:
        """Populate Stage Bar, Cast list, and Mood panel for ``event.scenes[cut_index]``."""
        self._loading = True
        try:
            self._event = event
            self._assets = assets or EventAssetPack()
            if character is not None:
                self._character = character

            scenes = event.scenes
            self._cut_index = max(0, min(int(cut_index), max(0, len(scenes) - 1)))
            self._scene = scenes[self._cut_index] if scenes else None

            # Conditional scene switcher (hidden when single-scene)
            with QSignalBlocker(self.scene_combo):
                self.scene_combo.clear()
                for idx, sc in enumerate(scenes):
                    pname = self._scene_short_place(sc)
                    self.scene_combo.addItem(f"Scene {idx + 1} · {pname}", idx)
                if scenes:
                    self.scene_combo.setCurrentIndex(self._cut_index)
            self.scene_combo.setVisible(len(scenes) > 1)

            self._populate_cast_list(selected_actor_id)
            self._populate_mood_fields()
        finally:
            self._loading = False
        self._sync_responsive_layout()

    def select_actor(self, actor_id: str) -> None:
        """Highlight ``actor_id`` in the cast list and sync its inline controls."""
        if not actor_id:
            return
        self._loading = True
        try:
            self._selected_actor_id = actor_id
            for row in range(self.cast_list.count()):
                item = self.cast_list.item(row)
                if item is not None and item.data(Qt.ItemDataRole.UserRole) == actor_id:
                    with QSignalBlocker(self.cast_list):
                        self.cast_list.setCurrentRow(row)
                    break
            self._sync_selected_actor_controls()
        finally:
            self._loading = False

    def _scene_short_place(self, sc: SceneCut) -> str:
        if sc.map_ref.kind == "cutscene_map":
            cm = self._assets.get_cutscene_map(sc.map_ref.target_id)
            if cm is not None and (cm.name or cm.slug):
                return cm.name or cm.slug
        return location_name(sc.map_ref.target_id) or sc.map_ref.target_id or "Place"

    def _populate_cast_list(self, preferred_actor_id: str | None) -> None:
        scene = self._scene
        actors = scene.actors if scene is not None else ()
        self.cast_count_badge.setText(str(len(actors)))
        self.add_villager_btn.setEnabled(len(actors) < MAX_ACTORS_PER_CUT)
        self.add_cameo_btn.setEnabled(len(actors) < MAX_ACTORS_PER_CUT)

        with QSignalBlocker(self.cast_list):
            self.cast_list.clear()
            for actor in actors:
                display = _actor_display_name(actor.actor_id, assets=self._assets, character=self._character)
                needs_art = False
                if actor.actor_id.startswith("temp:"):
                    ta = self._assets.get_temp_actor(actor.actor_id)
                    if ta is not None and ta.placeholder:
                        needs_art = True
                if actor.outfit_id:
                    out = self._assets.get_outfit(actor.outfit_id)
                    if out is not None and out.placeholder:
                        needs_art = True
                pos_txt = "offstage" if actor.offstage else f"({actor.x}, {actor.y})"
                tag = " · needs art" if needs_art else ""
                item = QListWidgetItem(f"{display}{tag} · {pos_txt}")
                item.setData(Qt.ItemDataRole.UserRole, actor.actor_id)
                item.setToolTip(f"{display} at {pos_txt}")
                self.cast_list.addItem(item)

        self._sync_cast_list_height()

        actor_ids = [a.actor_id for a in actors]
        target_id = preferred_actor_id or self._selected_actor_id
        if target_id not in actor_ids:
            target_id = actor_ids[0] if actor_ids else ""
        self._selected_actor_id = target_id

        with QSignalBlocker(self.cast_list):
            if target_id and target_id in actor_ids:
                self.cast_list.setCurrentRow(actor_ids.index(target_id))
            else:
                self.cast_list.setCurrentRow(-1)

        self._sync_selected_actor_controls()

    def _find_selected_actor(self):
        if self._scene is None or not self._selected_actor_id:
            return None
        return next((a for a in self._scene.actors if a.actor_id == self._selected_actor_id), None)

    def _sync_selected_actor_controls(self) -> None:
        actor = self._find_selected_actor()
        has_actor = actor is not None
        self.actor_detail_box.setVisible(has_actor)
        if actor is None:
            self.selected_actor_name_lbl.setText("No one selected")
            return

        display = _actor_display_name(actor.actor_id, assets=self._assets, character=self._character)
        self.selected_actor_name_lbl.setText(display)

        facing = actor.facing if actor.facing in (0, 1, 2, 3) else 2
        for fval, btn in self.facing_buttons.items():
            with QSignalBlocker(btn):
                btn.setChecked(fval == facing)

        with QSignalBlocker(self.outfit_combo):
            self.outfit_combo.clear()
            self.outfit_combo.addItem("Default sprite", "")
            for out in self._assets.outfits:
                out_name = out.name or out.suffix or "Event outfit"
                if out.placeholder:
                    out_name = f"{out_name} (needs art)"
                self.outfit_combo.addItem(out_name, out.id)
            self.outfit_combo.addItem("+ Create event outfit…", "__paint__")
            current_out = actor.outfit_id or ""
            idx = self.outfit_combo.findData(current_out)
            if idx < 0 and current_out:
                self.outfit_combo.insertItem(1, current_out, current_out)
                idx = 1
            self.outfit_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self._previous_outfit_id = current_out

        with QSignalBlocker(self.offstage_check):
            self.offstage_check.setChecked(bool(actor.offstage))

        # Farmer cannot be removed from a Stardew event scene
        self.remove_actor_btn.setEnabled(actor.actor_id != "farmer")

        # Surface placeholder badges ([Paint...] / [Generate with AI]) for cameo or outfit
        _clear_layout(self.actor_placeholder_layout)
        has_placeholders = False
        if actor.actor_id.startswith("temp:"):
            ta = self._assets.get_temp_actor(actor.actor_id)
            if ta is not None and ta.placeholder:
                has_placeholders = True
                self.actor_placeholder_layout.addWidget(
                    self._make_placeholder_badge_row(
                        "temp_actor",
                        ta.id,
                        f'Cameo "{ta.display_name or ta.name or ta.slug}" needs art',
                    )
                )
        if actor.outfit_id:
            out = self._assets.get_outfit(actor.outfit_id)
            if out is not None and out.placeholder:
                has_placeholders = True
                self.actor_placeholder_layout.addWidget(
                    self._make_placeholder_badge_row(
                        "outfit",
                        out.id,
                        f'Outfit "{out.name or out.suffix}" needs art',
                    )
                )
        self.actor_placeholder_host.setVisible(has_placeholders)

    def _make_placeholder_badge_row(self, kind: str, asset_id: str, caption: str) -> QFrame:
        box = QFrame()
        box.setObjectName("castPlaceholderBadgeRow")
        box.setStyleSheet(
            f"QFrame#castPlaceholderBadgeRow {{ background: {COLORS['warning_soft']}; "
            f"border: 1px solid {COLORS['warning_rule']}; border-radius: 5px; }}"
        )
        bl = QVBoxLayout(box)
        bl.setContentsMargins(7, 5, 7, 5)
        bl.setSpacing(4)
        cap = label(caption, "hint", True)
        cap.setStyleSheet(f"color: {COLORS['warning']}; font-size: 11px; font-weight: 600;")
        bl.addWidget(cap)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(5)
        paint_btn = button("Paint…", lambda _=False, k=kind, aid=asset_id: self.fixAssetRequested.emit(k, aid))
        paint_btn.setStyleSheet(_amber_badge_btn_css())
        paint_btn.setAccessibleName(f"Paint placeholder {kind} {asset_id}")
        btn_row.addWidget(paint_btn)

        if self._artwork_enabled:
            gen_btn = button(
                "Generate with AI",
                lambda _=False, k=kind, aid=asset_id: self.generateAssetRequested.emit(k, aid),
            )
            gen_btn.setStyleSheet(_amber_badge_btn_css())
            gen_btn.setAccessibleName(f"Generate placeholder {kind} {asset_id} with AI")
            btn_row.addWidget(gen_btn)
        btn_row.addStretch(1)
        bl.addLayout(btn_row)
        return box

    def _rebuild_starting_props_list(self) -> None:
        _clear_layout(self.starting_props_layout)
        props = self._scene.initial_props if self._scene is not None else ()
        self.starting_props_host.setVisible(bool(props))
        if not props:
            return

        rm_css = (
            f"QToolButton {{ border-image: none; background: transparent; border: 1px solid transparent; "
            f"border-radius: 4px; padding: 0px; min-height: 0px; min-width: 0px; "
            f"color: {COLORS['muted']}; font-size: 12px; font-weight: 700; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['rule']}; color: {COLORS['accent']}; }}"
        )
        for prop in props:
            pname, is_placeholder, prop_asset_id = _starting_prop_label(prop, self._assets)
            row_card = QFrame()
            row_card.setObjectName("startingPropRow")
            row_card.setStyleSheet(
                f"QFrame#startingPropRow {{ background: {COLORS['highlight']}; "
                f"border: 1px solid {COLORS['warning_rule'] if is_placeholder else COLORS['rule']}; border-radius: 5px; }}"
            )
            outer = QVBoxLayout(row_card)
            outer.setContentsMargins(7, 4, 5, 4)
            outer.setSpacing(4)

            top = QHBoxLayout()
            top.setContentsMargins(0, 0, 0, 0)
            top.setSpacing(5)
            txt = label(f"{pname} · ({int(prop.x)}, {int(prop.y)})", "fieldLabel", True)
            txt.setStyleSheet(f"font-size: 11px; font-weight: 600; color: {COLORS['text']};")
            top.addWidget(txt, 1)

            rm = QToolButton()
            rm.setText("×")
            rm.setFixedSize(20, 20)
            rm.setStyleSheet(rm_css)
            rm.setToolTip(f"Remove {pname}")
            rm.setAccessibleName(f"Remove starting prop {pname}")
            rm.clicked.connect(lambda _=False, iid=prop.instance_id: self.removeStartingPropRequested.emit(iid))
            top.addWidget(rm)
            outer.addLayout(top)

            if is_placeholder and prop_asset_id:
                badge_row = QHBoxLayout()
                badge_row.setContentsMargins(0, 0, 0, 0)
                badge_row.setSpacing(5)
                paint_btn = button(
                    "Paint…",
                    lambda _=False, pid=prop_asset_id: self.fixAssetRequested.emit("prop", pid),
                )
                paint_btn.setStyleSheet(_amber_badge_btn_css())
                paint_btn.setAccessibleName(f"Paint placeholder prop {pname}")
                badge_row.addWidget(paint_btn)

                if self._artwork_enabled:
                    gen_btn = button(
                        "Generate with AI",
                        lambda _=False, pid=prop_asset_id: self.generateAssetRequested.emit("prop", pid),
                    )
                    gen_btn.setStyleSheet(_amber_badge_btn_css())
                    gen_btn.setAccessibleName(f"Generate placeholder prop {pname} with AI")
                    badge_row.addWidget(gen_btn)
                badge_row.addStretch(1)
                outer.addLayout(badge_row)

            self.starting_props_layout.addWidget(row_card)

    def _populate_mood_fields(self) -> None:
        scene = self._scene
        if scene is None:
            self.clear_obstacles_btn.setVisible(False)
            self.starting_props_host.setVisible(False)
            return

        self._rebuild_starting_props_list()

        with QSignalBlocker(self.music_combo):
            m_idx = self.music_combo.findData(scene.music)
            if m_idx >= 0:
                self.music_combo.setCurrentIndex(m_idx)
            else:
                self.music_combo.setCurrentText(scene.music or "continue")

        mood = scene.ambient_mood
        lmode = mood.lighting_mode
        for key, btn in self.lighting_buttons.items():
            with QSignalBlocker(btn):
                btn.setChecked(key == lmode)

        self._tint_hex = mood.tint_hex or "#607090"
        self.tint_color_btn.setText(self._tint_hex)
        self._style_tint_swatch()

        pct = max(0, min(100, int(round(mood.darkness * 100))))
        with QSignalBlocker(self.darkness_slider):
            self.darkness_slider.setValue(pct)
        self.darkness_value_lbl.setText(f"{pct}%")
        self.custom_tint_panel.setVisible(lmode == "custom")
        self._refresh_rain_honesty_note(lmode)

        with QSignalBlocker(self.transition_combo):
            t_idx = self.transition_combo.findData(scene.transition_in.kind)
            self.transition_combo.setCurrentIndex(t_idx if t_idx >= 0 else 0)

        is_farm_or_house = (
            scene.map_ref.kind == "vanilla"
            and scene.map_ref.target_id in _OBSTACLE_CLEAR_MAPS
        )
        self.clear_obstacles_btn.setVisible(is_farm_or_house)

    def _is_scene_outdoors(self) -> bool:
        if self._scene is None:
            return False
        ref = self._scene.map_ref
        if ref.kind == "vanilla":
            return ref.target_id in _OUTDOOR_VANILLA_MAPS
        if ref.kind == "cutscene_map":
            cm = self._assets.get_cutscene_map(ref.target_id)
            return cm.is_outdoors if cm is not None else True
        return False

    def _refresh_rain_honesty_note(self, lighting_mode: str) -> None:
        is_custom = lighting_mode == "custom"
        is_outdoor = self._is_scene_outdoors()
        has_rain = bool(
            self._event is not None
            and any(w in ("rainy", "storm") for w in self._event.trigger.weathers)
        )
        if is_custom and is_outdoor and has_rain:
            self.rain_honesty_note.setText(
                "Stardew Valley overrides custom ambient tint outdoors during rain — "
                "use a dreamy color glow in Step 4 for rainy lighting."
            )
            self.rain_honesty_note.setVisible(True)
        elif is_custom and is_outdoor:
            self.rain_honesty_note.setText(
                "Tip: Outdoor custom tint works on clear days, while rain overrides ambient lighting in Stardew Valley."
            )
            self.rain_honesty_note.setVisible(True)
        else:
            self.rain_honesty_note.setVisible(False)

    def _style_tint_swatch(self) -> None:
        col = QColor(self._tint_hex)
        ink = "#ffffff" if col.lightness() < 128 else COLORS["text"]
        self.tint_color_btn.setStyleSheet(
            f"QPushButton {{ border-image: none; background: {self._tint_hex}; color: {ink}; "
            f"border: 1px solid {COLORS['rule_strong']}; border-radius: 4px; "
            f"padding: 3px 10px; min-height: 22px; font-weight: 600; }}"
        )

    def _on_scene_combo_changed(self, idx: int) -> None:
        if self._loading or idx < 0:
            return
        data = self.scene_combo.itemData(idx)
        target = int(data) if data is not None else idx
        self.sceneIndexChanged.emit(target)

    def _on_grid_toggled(self, checked: bool) -> None:
        if not self._loading:
            self.gridToggled.emit(bool(checked))

    def _on_cast_row_changed(self, row: int) -> None:
        if self._loading or row < 0:
            return
        item = self.cast_list.item(row)
        if item is None:
            return
        actor_id = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if not actor_id:
            return
        self._selected_actor_id = actor_id
        self._sync_selected_actor_controls()
        self.actorSelected.emit(actor_id)

    def _on_facing_clicked(self, facing: int) -> None:
        if self._loading or not self._selected_actor_id:
            return
        for fval, btn in self.facing_buttons.items():
            with QSignalBlocker(btn):
                btn.setChecked(fval == facing)
        self.actorFacingChanged.emit(self._selected_actor_id, int(facing))

    def _on_outfit_changed(self, idx: int) -> None:
        if self._loading or not self._selected_actor_id or idx < 0:
            return
        val = str(self.outfit_combo.itemData(idx) or "")
        if val == "__paint__":
            with QSignalBlocker(self.outfit_combo):
                prev_idx = self.outfit_combo.findData(self._previous_outfit_id)
                self.outfit_combo.setCurrentIndex(prev_idx if prev_idx >= 0 else 0)
            self.paintOutfitRequested.emit(self._selected_actor_id)
            return
        self._previous_outfit_id = val
        self.actorOutfitChanged.emit(self._selected_actor_id, val)

    def _on_offstage_toggled(self, checked: bool) -> None:
        if self._loading or not self._selected_actor_id:
            return
        self.actorOffstageChanged.emit(self._selected_actor_id, bool(checked))

    def _on_remove_actor_clicked(self) -> None:
        if self._loading or not self._selected_actor_id or self._selected_actor_id == "farmer":
            return
        self.actorRemoved.emit(self._selected_actor_id)

    def _on_lighting_clicked(self, mode: str) -> None:
        for key, btn in self.lighting_buttons.items():
            with QSignalBlocker(btn):
                btn.setChecked(key == mode)
        self.custom_tint_panel.setVisible(mode == "custom")
        self._refresh_rain_honesty_note(mode)
        self._on_mood_edited()

    def _pick_tint_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._tint_hex), self, "Choose Scene Mood Tint")
        if chosen.isValid():
            self._tint_hex = chosen.name()
            self.tint_color_btn.setText(self._tint_hex)
            self._style_tint_swatch()
            self._on_mood_edited()

    def _on_darkness_changed(self, value: int) -> None:
        self.darkness_value_lbl.setText(f"{int(value)}%")
        self._on_mood_edited()

    def _current_lighting_mode(self) -> LightingMode:
        for key, btn in self.lighting_buttons.items():
            if btn.isChecked():
                return cast(LightingMode, key)
        return "natural"

    def _current_music_value(self) -> str:
        idx = self.music_combo.currentIndex()
        text = self.music_combo.currentText().strip()
        if idx >= 0 and self.music_combo.itemText(idx) == text:
            data = self.music_combo.itemData(idx)
            if data:
                return str(data)
        return text or "continue"

    def _on_mood_edited(self, *_args) -> None:
        if self._loading or self._scene is None:
            return
        lmode = self._current_lighting_mode()
        darkness = round(self.darkness_slider.value() / 100.0, 2) if lmode == "custom" else 0.0
        prev_mood = self._scene.ambient_mood
        unchanged_lighting = (
            lmode == prev_mood.lighting_mode
            and self._tint_hex == (prev_mood.tint_hex or "#607090")
            and abs(darkness - prev_mood.darkness) < 0.015
        )
        new_mood = AmbientMood(
            lighting_mode=lmode,
            tint_hex=self._tint_hex,
            darkness=darkness,
            bg_color_hex=prev_mood.bg_color_hex,
            ambient_rgb=prev_mood.ambient_rgb if unchanged_lighting else None,
        )
        trans_kind = cast(SceneTransitionKind, str(self.transition_combo.currentData() or self._scene.transition_in.kind))
        updated = replace(
            self._scene,
            music=self._current_music_value(),
            transition_in=replace(self._scene.transition_in, kind=trans_kind),
            ambient_mood=new_mood,
        )
        self._scene = updated
        self._refresh_rain_honesty_note(lmode)
        self.sceneMoodChanged.emit(updated)
