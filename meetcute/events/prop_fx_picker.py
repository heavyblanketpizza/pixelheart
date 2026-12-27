"""3-tab Props, Cozy Effects & Creatures/Vehicles/Cameos picker.

Tab 1 (FX): Built-in Stardew 1.6.15 romantic, actor, and visual FX, including
       Farmer Eat Item, Farmer Nervous Tremble / Eyes, Electric Sparks,
       Explosion Puff, Sword Swipe, Lantern Glow, Thunder Flash, Dreamy Color Glow,
       and multi-color Color Pulse Sequence.
Tab 2 (Props): Searchable vanilla items / big props + unified custom Props & Effects
       library with 1×..4× scale, Behind/Normal/In Front depth pill, honest MF-8
       Drift/Motion guard replacing stationary removal with finite loops / Clear All FX,
       and + Draw / Import launching PixelPainterDialog.
Tab 3 (Creatures): Vanilla creatures + custom W×H sprites with human Display Name,
       optional Portrait picker, and + Draw / Import launching PixelPainterDialog.
"""
from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any, cast
import uuid

from PIL import Image
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.event_assets import (
    DepthLayer,
    EventAssetPack,
    PropAsset,
    TempActorSheet,
    TempActorSubtype,
)
from meetcute_core.pixel_layers import blank_painting, mclayers_path, save_layers
from meetcute_core.pixel_sheets import encode_png, new_sheet_size, open_png
from meetcute_core.story import (
    ActorFx,
    InitialPropPlacement,
    MoodAudioAction,
    PROP_PRESETS,
    PropAction,
    PropPresetKind,
)
from ..pixel_painter import PixelPainterDialog
from ..schedule_time import install_wheel_guard
from ..skin import COLORS
from ..widgets import button, label
from .icons import event_icon, event_icon_pixmap

_NAMED_EMOTES = (
    (20, "Heart"),
    (32, "Happy"),
    (16, "Exclamation (!)"),
    (8, "Question (?)"),
    (12, "Angry"),
    (28, "Sad"),
    (56, "Music Note"),
    (24, "Sleep (Zzz)"),
    (40, "Pause (…)"),
    (36, "X / No"),
    (4, "Sweat / Water"),
    (52, "Game"),
    (60, "Uh / Awkward"),
)

_CURATED_BIG_PROPS = (
    ("146", "Campfire"),
    ("143", "Wooden Brazier"),
    ("144", "Stone Brazier"),
    ("145", "Gold Brazier"),
    ("12", "Keg"),
    ("15", "Preserves Jar"),
    ("130", "Chest"),
    ("209", "Mini-Jukebox"),
    ("8", "Scarecrow"),
    ("165", "Auto-Grabber"),
    ("211", "Workbench"),
)

_VANILLA_CREATURES = (
    ("Bear", "Bear", "animal", 32, 32),
    ("Dog", "Dog", "animal", 32, 32),
    ("Cat", "Cat", "animal", 32, 32),
    ("Blue Chicken", "Blue Chicken", "animal", 16, 16),
    ("White Chicken", "White Chicken", "animal", 16, 16),
    ("Horse", "Horse", "animal", 32, 32),
    ("Junimo", "Junimo", "character", 16, 16),
    ("TrashBear", "Trash Bear", "character", 32, 32),
)

_PROP_SIZE_PRESETS = (
    ("16×16 Prop / Effect", 16, 16),
    ("16×32 Tall Prop", 16, 32),
    ("32×32 Large Prop / Decor", 32, 32),
    ("48×32 Vehicle / Furniture", 48, 32),
    ("Custom W×H…", 0, 0),
)

_TEMP_ACTOR_SIZE_PRESETS = (
    ("16×32 Character / Cameo", 16, 32),
    ("32×32 Pet / Animal", 32, 32),
    ("48×32 Boat / Motorcycle", 48, 32),
    ("35×42 Custom Creature", 35, 42),
    ("Custom W×H…", 0, 0),
)

_PRESET_LABELS = {
    "floating_heart": "Floating Heart",
    "sparkles": "Sparkles",
    "smoke": "Smoke Puff",
    "splash": "Water Splash",
    "lantern_glow": "Lantern Glow",
    "thunder_flash": "Thunder Flash",
    "screen_flash": "Screen Flash",
    "electric_sparks": "Electric Sparks",
    "explosion_puff": "Explosion Puff",
    "sword_swipe": "Sword Swipe",
}

_FACING_CHOICES = (
    (0, "↑ Up"),
    (1, "→ Right"),
    (2, "↓ Down"),
    (3, "← Left"),
)

_DEFAULT_PULSE_COLORS = ("#ff6b8b", "#ffd166", "#7ae582", "#6ec6ff", "#c77dff")

_COMPACT_BTN_CSS = (
    f"QPushButton {{ border-image: none; background: {COLORS['paper']}; "
    f"border: 1px solid {COLORS['cedar_button']}; border-radius: 4px; "
    f"padding: 3px 6px; min-height: 24px; color: {COLORS['text']}; font-weight: 600; font-size: 12px; }}"
    f"QPushButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
    f"QPushButton:pressed {{ background: {COLORS['pressed']}; border-color: {COLORS['wood_outer']}; }}"
)

_SMALL_ICON_BTN_CSS = (
    f"QToolButton {{ border-image: none; padding: 2px 4px; min-height: 0; min-width: 22px; "
    f"background: {COLORS['paper']}; border: 1px solid {COLORS['cedar_button']}; "
    f"border-radius: 4px; color: {COLORS['text']}; font-weight: 700; }}"
    f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
)

_COMPACT_TOGGLE_CSS = (
    f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
    f"border: 1px solid {COLORS['cedar_button']}; border-radius: 4px; "
    f"padding: 3px 6px; min-height: 22px; color: {COLORS['text']}; font-size: 12px; font-weight: 500; }}"
    f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
    f"QToolButton:checked {{ background: {COLORS['gold_soft']}; border-color: {COLORS['gold']}; font-weight: 600; }}"
)


def _compact_combo(combo: QComboBox, min_chars: int = 8) -> QComboBox:
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(min_chars)
    combo.setMinimumWidth(0)
    combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    return combo


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()


@lru_cache(maxsize=1)
def _vanilla_items() -> tuple[tuple[str, str, str], ...]:
    """Return cached (id, name, category_name) tuples from bundled vanilla_items.json."""
    data_path = Path(__file__).resolve().parents[2] / "meetcute_core" / "data" / "vanilla_items.json"
    if not data_path.is_file():
        return (
            ("346", "Beer", "Artisan goods"),
            ("613", "Apple", "Fruit"),
            ("200", "Vegetable Medley", "Cooking"),
            ("395", "Coffee", "Cooking"),
            ("614", "Green Tea", "Artisan goods"),
        )
    raw = json.loads(data_path.read_text(encoding="utf-8"))
    items = raw.get("items", [])
    return tuple((str(it["id"]), str(it["name"]), str(it.get("category_name", ""))) for it in items)


def _slugify(text: str, fallback: str = "custom_asset") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", (text or "").strip()).strip("_").lower()
    if not cleaned:
        return fallback
    if not cleaned[0].isalpha():
        cleaned = f"a_{cleaned}"
    return cleaned[:48]


class CreatePropAssetDialog(QDialog):
    """Draw in Pixel Painter or import a PNG to create a custom Prop / Effect."""

    def __init__(self, *, project_root: Path | None = None, art_brief: str = "", parent=None):
        super().__init__(parent)
        self.project_root = Path(project_root) if project_root else None
        self._art_brief = (art_brief or "").strip()
        self._png_bytes: bytes | None = None
        self._created_asset: PropAsset | None = None
        self.setWindowTitle("New Prop or Effect — MEETC#TE")
        self.setMinimumWidth(440)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)
        if self._art_brief:
            brief_card = QFrame()
            brief_card.setObjectName("artBriefBanner")
            brief_card.setStyleSheet(
                f"QFrame#artBriefBanner {{ background: {COLORS['gold_soft']}; "
                f"border: 1px solid {COLORS['gold']}; border-radius: 6px; }}"
                "QFrame#artBriefBanner QLabel { background: transparent; }"
            )
            bl = QHBoxLayout(brief_card)
            bl.setContentsMargins(9, 5, 9, 5)
            bl.setSpacing(6)
            ic = QLabel()
            ic.setFixedSize(14, 14)
            ic.setPixmap(event_icon_pixmap("sparkle", 14, tone="warning"))
            bl.addWidget(ic)
            bl.addWidget(label(f"AI Art Brief: {self._art_brief}", "fieldLabel", True), 1)
            root.addWidget(brief_card)
        root.addWidget(label("Create a custom prop or animated effect sheet.", "muted", True))

        form = QFormLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. Campfire Sparks or Acoustic Guitar")
        self.name_edit.setAccessibleName("Prop or effect name")
        form.addRow("Name", self.name_edit)

        self.preset_combo = QComboBox()
        self.preset_combo.setAccessibleName("Frame size preset")
        for caption, fw, fh in _PROP_SIZE_PRESETS:
            self.preset_combo.addItem(caption, (fw, fh))
        install_wheel_guard(self.preset_combo)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        form.addRow("Frame Size", self.preset_combo)

        size_row = QHBoxLayout()
        self.fw_spin = QSpinBox()
        self.fw_spin.setRange(1, 512)
        self.fw_spin.setValue(16)
        self.fw_spin.setSuffix(" px")
        self.fw_spin.setAccessibleName("Frame width")
        install_wheel_guard(self.fw_spin)
        self.fh_spin = QSpinBox()
        self.fh_spin.setRange(1, 512)
        self.fh_spin.setValue(16)
        self.fh_spin.setSuffix(" px")
        self.fh_spin.setAccessibleName("Frame height")
        install_wheel_guard(self.fh_spin)
        size_row.addWidget(label("W:", "muted"))
        size_row.addWidget(self.fw_spin)
        size_row.addWidget(label("H:", "muted"))
        size_row.addWidget(self.fh_spin)
        form.addRow("Dimensions", size_row)

        self.frames_spin = QSpinBox()
        self.frames_spin.setRange(1, 32)
        self.frames_spin.setValue(1)
        self.frames_spin.setAccessibleName("Number of animation frames")
        install_wheel_guard(self.frames_spin)
        form.addRow("Frames", self.frames_spin)

        self.frame_ms_spin = QSpinBox()
        self.frame_ms_spin.setRange(16, 5000)
        self.frame_ms_spin.setValue(150)
        self.frame_ms_spin.setSuffix(" ms")
        self.frame_ms_spin.setAccessibleName("Milliseconds per frame")
        install_wheel_guard(self.frame_ms_spin)
        form.addRow("Frame Speed", self.frame_ms_spin)

        root.addLayout(form)

        art_row = QHBoxLayout()
        self.paint_btn = button("Paint in Pixel Painter…", self._paint_in_painter, "primary")
        self.paint_btn.setAccessibleName("Paint prop or effect in Pixel Painter")
        self.import_btn = button("Import PNG…", self._import_png)
        self.import_btn.setAccessibleName("Import PNG image for prop or effect")
        art_row.addWidget(self.paint_btn)
        art_row.addWidget(self.import_btn)
        root.addLayout(art_row)

        self.status_label = label("Paint a new sheet or import an existing PNG.", "hint", True)
        root.addWidget(self.status_label)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Add Prop / Effect")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _on_preset_changed(self, _idx: int) -> None:
        fw, fh = self.preset_combo.currentData() or (16, 16)
        if fw > 0 and fh > 0:
            self.fw_spin.setValue(fw)
            self.fh_spin.setValue(fh)

    def _paint_in_painter(self) -> None:
        fw, fh = self.fw_spin.value(), self.fh_spin.value()
        cols = self.frames_spin.value()
        width, height = new_sheet_size("prop", columns=cols, rows=1, frame_size=(fw, fh))
        doc = blank_painting("prop", width, height, frame_size=(fw, fh))
        title = self.name_edit.text().strip() or "Prop / Effect"
        dlg = PixelPainterDialog(
            doc,
            kind="prop",
            title=f"Paint {title}",
            context=f"{fw}×{fh} · {cols} frame(s)",
            save_text="Use painted sheet",
            art_brief=self._art_brief,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_png is not None:
            self._png_bytes = dlg.result_png
            if self.project_root is not None:
                slug = _slugify(title, "custom_prop")
                rel = f"event_assets/props/{slug}.png"
                target = self.project_root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(dlg.result_png)
                save_layers(self.project_root, doc, dlg.result_png, metadata_path=mclayers_path(rel), kind="prop")
            self.status_label.setText(f"Painted {width}×{height} sheet ({cols} frame(s)).")

    def _import_png(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Choose a PNG image", "", "PNG images (*.png)")
        if not filename:
            return
        try:
            payload = Path(filename).read_bytes()
            img = open_png(payload)
            self._png_bytes = encode_png(img)
            self.fw_spin.setValue(min(512, max(1, img.width // max(1, self.frames_spin.value()))))
            self.fh_spin.setValue(min(512, img.height))
            if not self.name_edit.text().strip():
                self.name_edit.setText(Path(filename).stem.replace("_", " ").title())
            self.status_label.setText(f"Loaded {Path(filename).name} ({img.width}×{img.height}).")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not load PNG", str(exc))

    def _on_accept(self) -> None:
        name = self.name_edit.text().strip() or "Custom Prop"
        slug = _slugify(name, f"prop_{uuid.uuid4().hex[:6]}")
        fw, fh = self.fw_spin.value(), self.fh_spin.value()
        frames = self.frames_spin.value()
        rel = f"event_assets/props/{slug}.png"
        if self._png_bytes is None:
            img = Image.new("RGBA", (fw * frames, fh), (0, 0, 0, 0))
            self._png_bytes = encode_png(img)
            placeholder = True
        else:
            placeholder = False
        if self.project_root is not None:
            target = self.project_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self._png_bytes)
        self._created_asset = PropAsset(
            id=str(uuid.uuid4()),
            slug=slug,
            name=name,
            texture_ref=rel,
            frame_width=fw,
            frame_height=fh,
            frame_count=frames,
            frame_ms=self.frame_ms_spin.value(),
            placeholder=placeholder,
            placeholder_description="" if not placeholder else f"Paint {name} ({fw}×{fh})",
        )
        self.accept()

    def result_asset(self) -> tuple[PropAsset | None, bytes]:
        return self._created_asset, self._png_bytes or b""


class CreateTempActorDialog(QDialog):
    """Draw in Pixel Painter or import a PNG to create a Creature, Vehicle, or Cameo."""

    def __init__(self, *, project_root: Path | None = None, art_brief: str = "", parent=None):
        super().__init__(parent)
        self.project_root = Path(project_root) if project_root else None
        self._art_brief = (art_brief or "").strip()
        self._sprite_bytes: bytes | None = None
        self._portrait_bytes: bytes | None = None
        self._created_actor: TempActorSheet | None = None
        self.setWindowTitle("New Creature, Vehicle, or Cameo — MEETC#TE")
        self.setMinimumWidth(460)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)
        if self._art_brief:
            brief_card = QFrame()
            brief_card.setObjectName("artBriefBanner")
            brief_card.setStyleSheet(
                f"QFrame#artBriefBanner {{ background: {COLORS['gold_soft']}; "
                f"border: 1px solid {COLORS['gold']}; border-radius: 6px; }}"
                "QFrame#artBriefBanner QLabel { background: transparent; }"
            )
            bl = QHBoxLayout(brief_card)
            bl.setContentsMargins(9, 5, 9, 5)
            bl.setSpacing(6)
            ic = QLabel()
            ic.setFixedSize(14, 14)
            ic.setPixmap(event_icon_pixmap("sparkle", 14, tone="warning"))
            bl.addWidget(ic)
            bl.addWidget(label(f"AI Art Brief: {self._art_brief}", "fieldLabel", True), 1)
            root.addWidget(brief_card)
        root.addWidget(
            label(
                "Add a custom-sized creature, vehicle (boat, bike, balloon), or one-off speaking character.",
                "muted",
                True,
            )
        )

        form = QFormLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. Old Fisherman or Sailboat")
        self.name_edit.setAccessibleName("Creature or cameo title")
        form.addRow("Title", self.name_edit)

        self.display_name_edit = QLineEdit()
        self.display_name_edit.setPlaceholderText("Friendly name shown in dialogue (e.g. Marcello)")
        self.display_name_edit.setAccessibleName("Dialogue display name")
        form.addRow("Display Name", self.display_name_edit)

        self.subtype_combo = QComboBox()
        self.subtype_combo.setAccessibleName("Type of character or creature")
        self.subtype_combo.addItem("Speaking Cameo / Character", "character")
        self.subtype_combo.addItem("Animal / Pet", "animal")
        self.subtype_combo.addItem("Creature / Monster", "monster")
        install_wheel_guard(self.subtype_combo)
        form.addRow("Kind", self.subtype_combo)

        self.preset_combo = QComboBox()
        self.preset_combo.setAccessibleName("Sprite frame size preset")
        for caption, fw, fh in _TEMP_ACTOR_SIZE_PRESETS:
            self.preset_combo.addItem(caption, (fw, fh))
        install_wheel_guard(self.preset_combo)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        form.addRow("Size Preset", self.preset_combo)

        size_row = QHBoxLayout()
        self.fw_spin = QSpinBox()
        self.fw_spin.setRange(1, 512)
        self.fw_spin.setValue(16)
        self.fw_spin.setSuffix(" px")
        self.fw_spin.setAccessibleName("Sprite frame width")
        install_wheel_guard(self.fw_spin)
        self.fh_spin = QSpinBox()
        self.fh_spin.setRange(1, 512)
        self.fh_spin.setValue(32)
        self.fh_spin.setSuffix(" px")
        self.fh_spin.setAccessibleName("Sprite frame height")
        install_wheel_guard(self.fh_spin)
        size_row.addWidget(label("W:", "muted"))
        size_row.addWidget(self.fw_spin)
        size_row.addWidget(label("H:", "muted"))
        size_row.addWidget(self.fh_spin)
        form.addRow("Frame Size", size_row)

        self.breather_check = QCheckBox("Gentle idle breathing animation")
        self.breather_check.setAccessibleName("Enable gentle breathing animation")
        form.addRow("", self.breather_check)

        root.addLayout(form)

        sprite_row = QHBoxLayout()
        self.paint_sprite_btn = button("Paint Sprite in Pixel Painter…", self._paint_sprite, "primary")
        self.import_sprite_btn = button("Import Sprite PNG…", self._import_sprite_png)
        sprite_row.addWidget(self.paint_sprite_btn)
        sprite_row.addWidget(self.import_sprite_btn)
        root.addLayout(sprite_row)

        portrait_row = QHBoxLayout()
        self.portrait_btn = button("Choose Optional Portrait PNG…", self._import_portrait_png)
        self.portrait_status = label("No portrait (dialogue uses clean narration box)", "hint", True)
        portrait_row.addWidget(self.portrait_btn)
        portrait_row.addWidget(self.portrait_status, 1)
        root.addLayout(portrait_row)

        self.status_label = label("Paint a new sprite sheet or import a PNG.", "hint", True)
        root.addWidget(self.status_label)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Add to Event")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _on_preset_changed(self, _idx: int) -> None:
        fw, fh = self.preset_combo.currentData() or (16, 32)
        if fw > 0 and fh > 0:
            self.fw_spin.setValue(fw)
            self.fh_spin.setValue(fh)

    def _paint_sprite(self) -> None:
        fw, fh = self.fw_spin.value(), self.fh_spin.value()
        width, height = new_sheet_size("temp_actor", columns=4, rows=4, frame_size=(fw, fh))
        doc = blank_painting("temp_actor", width, height, frame_size=(fw, fh))
        title = self.name_edit.text().strip() or "Creature or Vehicle"
        dlg = PixelPainterDialog(
            doc,
            kind="temp_actor",
            title=f"Paint {title}",
            context=f"{fw}×{fh} frame grid",
            save_text="Use painted sheet",
            art_brief=self._art_brief,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_png is not None:
            self._sprite_bytes = dlg.result_png
            if self.project_root is not None:
                slug = _slugify(title, "cameo")
                rel = f"event_assets/actors/{slug}.png"
                target = self.project_root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(dlg.result_png)
                save_layers(self.project_root, doc, dlg.result_png, metadata_path=mclayers_path(rel), kind="temp_actor")
            self.status_label.setText(f"Painted {width}×{height} sprite sheet.")

    def _import_sprite_png(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Choose Sprite PNG", "", "PNG images (*.png)")
        if not filename:
            return
        try:
            img = open_png(Path(filename).read_bytes())
            self._sprite_bytes = encode_png(img)
            if not self.name_edit.text().strip():
                self.name_edit.setText(Path(filename).stem.replace("_", " ").title())
            self.status_label.setText(f"Loaded sprite {Path(filename).name} ({img.width}×{img.height}).")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not load sprite PNG", str(exc))

    def _import_portrait_png(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Choose Optional Portrait PNG", "", "PNG images (*.png)")
        if not filename:
            return
        try:
            img = open_png(Path(filename).read_bytes())
            self._portrait_bytes = encode_png(img)
            self.portrait_status.setText(f"Portrait attached: {Path(filename).name}")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not load portrait PNG", str(exc))

    def _on_accept(self) -> None:
        name = self.name_edit.text().strip() or "Cameo"
        display_name = self.display_name_edit.text().strip() or name
        slug = _slugify(name, f"cameo_{uuid.uuid4().hex[:6]}")
        fw, fh = self.fw_spin.value(), self.fh_spin.value()
        sprite_rel = f"event_assets/actors/{slug}.png"
        portrait_rel: str | None = None
        if self._sprite_bytes is None:
            self._sprite_bytes = encode_png(Image.new("RGBA", (fw * 4, fh * 4), (0, 0, 0, 0)))
            placeholder = True
        else:
            placeholder = False
        if self.project_root is not None:
            target = self.project_root / sprite_rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self._sprite_bytes)
        if self._portrait_bytes is not None:
            portrait_rel = f"event_assets/actors/{slug}_portrait.png"
            if self.project_root is not None:
                ptarget = self.project_root / portrait_rel
                ptarget.parent.mkdir(parents=True, exist_ok=True)
                ptarget.write_bytes(self._portrait_bytes)
        subtype = cast(TempActorSubtype, str(self.subtype_combo.currentData() or "character"))
        self._created_actor = TempActorSheet(
            id=str(uuid.uuid4()),
            slug=slug,
            name=name,
            display_name=display_name,
            actor_subtype=subtype,
            frame_width=fw,
            frame_height=fh,
            is_breather=self.breather_check.isChecked(),
            sprite_ref=sprite_rel,
            portrait_ref=portrait_rel,
            placeholder=placeholder,
            placeholder_description="" if not placeholder else f"Paint {name} ({fw}×{fh})",
        )
        self.accept()

    def result_actor(self) -> tuple[TempActorSheet | None, bytes, bytes | None]:
        return self._created_actor, self._sprite_bytes or b"", self._portrait_bytes


def _format_coord(val: float | None) -> str:
    if val is None:
        return "0"
    if float(val).is_integer():
        return str(int(val))
    return f"{float(val):.1f}"


def _format_xy_suffix(x: float | None, y: float | None) -> str:
    if x is None and y is None:
        return ""
    return f" at ({_format_coord(x)}, {_format_coord(y)})"


_DRAWER_TOGGLE_CSS = (
    f"QToolButton {{ border-image: none; background: {COLORS['highlight']}; "
    f"border: 1px solid {COLORS['rule']}; border-radius: 6px; "
    f"padding: 5px 9px; min-height: 24px; color: {COLORS['muted']}; "
    f"font-size: 12px; font-weight: 600; text-align: left; }}"
    f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['rule_strong']}; color: {COLORS['text']}; }}"
    f"QToolButton:checked {{ background: {COLORS['paper']}; border-color: {COLORS['cedar_button']}; color: {COLORS['text']}; }}"
)


class PropFxPicker(QWidget):
    """Clean 3-tab picker for Effects, Props, and Creatures with collapsed advanced options."""

    actionSelected = Signal(object)
    activeStampChanged = Signal(object)
    kissMomentRequested = Signal()
    propAssetCreated = Signal(object, bytes)
    propAssetUpdated = Signal(object)
    tempActorCreated = Signal(object, bytes, object)
    clearAllFxRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._actor = "$npc"
        self._assets = EventAssetPack()
        self._project_root: Path | None = None
        self._game_root: Path | None = None
        self._glow_color = "#6ec6ff"
        self._pulse_colors: list[str] = list(_DEFAULT_PULSE_COLORS)
        self._selected_depth: DepthLayer = "y_sort"
        self._prop_color_hex: str | None = None
        self._loaded_action: PropAction | None = None
        self._active_stamp: dict[str, Any] = {"mode": "fx_preset", "preset": "sparkles", "label": "Sparkles"}
        self._loading = False
        self._syncing = False
        self.setAccessibleName("Props, effects, and creatures picker")
        self._syncing = True
        try:
            self._build_ui()
        finally:
            self._syncing = False

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        self.tabs = QTabWidget()
        self.tabs.setAccessibleName("Props and effects categories")
        self.tabs.setUsesScrollButtons(False)
        self.tabs.setIconSize(QSize(12, 12))
        self.tabs.tabBar().setExpanding(True)
        self.tabs.setStyleSheet(
            "QTabBar::tab { padding: 5px 4px; font-size: 11px; font-weight: 600; min-width: 0px; }"
        )
        self.tabs.addTab(self._build_cozy_fx_tab(), event_icon("sparkle", 12), "Effects")
        self.tabs.addTab(self._build_props_tab(), event_icon("prop", 12), "Props")
        self.tabs.addTab(self._build_creatures_tab(), event_icon("pose", 12), "Creatures")
        root.addWidget(self.tabs, 1)

        self.loaded_action_card = QFrame()
        self.loaded_action_card.setObjectName("propSummaryChip")
        self.loaded_action_card.setStyleSheet(
            f"QFrame#propSummaryChip {{ background: {COLORS['gold_soft']}; "
            f"border: 1px solid {COLORS['gold_rule']}; border-radius: 6px; }}"
        )
        chip_lay = QHBoxLayout(self.loaded_action_card)
        chip_lay.setContentsMargins(9, 5, 9, 5)
        chip_lay.setSpacing(6)
        self.loaded_summary_label = label("Selected: None", "fieldLabel", True)
        self.loaded_summary_label.setStyleSheet(
            f"background: transparent; color: {COLORS['text']}; font-size: 12px; font-weight: 600;"
        )
        chip_lay.addWidget(self.loaded_summary_label, 1)
        self.loaded_action_card.setVisible(False)
        root.addWidget(self.loaded_action_card)

        self.advanced_toggle_btn = QToolButton()
        self.advanced_toggle_btn.setText("▸ Position && advanced options")
        self.advanced_toggle_btn.setCheckable(True)
        self.advanced_toggle_btn.setChecked(False)
        self.advanced_toggle_btn.setStyleSheet(_DRAWER_TOGGLE_CSS)
        self.advanced_toggle_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.advanced_toggle_btn.setAccessibleName("Toggle position and advanced options")
        self.advanced_toggle_btn.toggled.connect(self._on_advanced_toggled)
        root.addWidget(self.advanced_toggle_btn)

        self.advanced_panel = self._build_advanced_panel()
        self.advanced_panel.setVisible(False)
        root.addWidget(self.advanced_panel)

    def is_advanced_expanded(self) -> bool:
        return self.advanced_toggle_btn.isChecked()

    def set_advanced_expanded(self, expanded: bool) -> None:
        self.advanced_toggle_btn.setChecked(bool(expanded))

    def _on_advanced_toggled(self, checked: bool) -> None:
        self.advanced_toggle_btn.setText(("▾ " if checked else "▸ ") + "Position && advanced options")
        self.advanced_panel.setVisible(checked)

    def _build_advanced_panel(self) -> QFrame:
        card = QFrame()
        card.setObjectName("panel")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        self.use_xy_check = QCheckBox("Explicit tile X / Y")
        self.use_xy_check.setAccessibleName("Use explicit tile coordinates")
        self.use_xy_check.toggled.connect(self._on_loaded_xy_toggled)
        lay.addWidget(self.use_xy_check)

        pos_row = QHBoxLayout()
        pos_row.setSpacing(4)
        self.prop_x_spin = QDoubleSpinBox()
        self.prop_x_spin.setRange(-100.0, 500.0)
        self.prop_x_spin.setDecimals(1)
        self.prop_x_spin.setSingleStep(1.0)
        self.prop_x_spin.setPrefix("X ")
        self.prop_x_spin.setMinimumWidth(56)
        self.prop_x_spin.setEnabled(False)
        self.prop_x_spin.setAccessibleName("Prop or effect tile X")
        install_wheel_guard(self.prop_x_spin)
        self.prop_x_spin.valueChanged.connect(self._on_loaded_action_edited)
        pos_row.addWidget(self.prop_x_spin, 1)

        self.prop_y_spin = QDoubleSpinBox()
        self.prop_y_spin.setRange(-100.0, 500.0)
        self.prop_y_spin.setDecimals(1)
        self.prop_y_spin.setSingleStep(1.0)
        self.prop_y_spin.setPrefix("Y ")
        self.prop_y_spin.setMinimumWidth(56)
        self.prop_y_spin.setEnabled(False)
        self.prop_y_spin.setAccessibleName("Prop or effect tile Y")
        install_wheel_guard(self.prop_y_spin)
        self.prop_y_spin.valueChanged.connect(self._on_loaded_action_edited)
        pos_row.addWidget(self.prop_y_spin, 1)
        lay.addLayout(pos_row)

        self.fx_edit_group = QWidget()
        fxl = QVBoxLayout(self.fx_edit_group)
        fxl.setContentsMargins(0, 0, 0, 0)
        fxl.setSpacing(4)
        fx_top = QHBoxLayout()
        fx_top.setSpacing(4)
        self.edit_preset_combo = _compact_combo(QComboBox(), 8)
        self.edit_preset_combo.setAccessibleName("Cozy effect preset")
        for key in PROP_PRESETS:
            self.edit_preset_combo.addItem(_PRESET_LABELS.get(key, key), key)
        install_wheel_guard(self.edit_preset_combo)
        self.edit_preset_combo.currentIndexChanged.connect(self._on_loaded_action_edited)
        fx_top.addWidget(self.edit_preset_combo, 1)

        self.edit_fx_flip_check = QCheckBox("Flip")
        self.edit_fx_flip_check.setAccessibleName("Flip effect horizontally")
        self.edit_fx_flip_check.toggled.connect(self._on_loaded_action_edited)
        fx_top.addWidget(self.edit_fx_flip_check)
        fxl.addLayout(fx_top)

        fx_extra = QHBoxLayout()
        fx_extra.setSpacing(4)
        self.edit_fx_radius_spin = QSpinBox()
        self.edit_fx_radius_spin.setRange(1, 16)
        self.edit_fx_radius_spin.setPrefix("Rad ")
        self.edit_fx_radius_spin.setMinimumWidth(56)
        self.edit_fx_radius_spin.setAccessibleName("Lantern light radius")
        install_wheel_guard(self.edit_fx_radius_spin)
        self.edit_fx_radius_spin.valueChanged.connect(self._on_loaded_action_edited)
        fx_extra.addWidget(self.edit_fx_radius_spin, 1)

        self.edit_fx_intensity_spin = QDoubleSpinBox()
        self.edit_fx_intensity_spin.setRange(0.05, 2.0)
        self.edit_fx_intensity_spin.setSingleStep(0.1)
        self.edit_fx_intensity_spin.setDecimals(2)
        self.edit_fx_intensity_spin.setPrefix("Int ")
        self.edit_fx_intensity_spin.setMinimumWidth(56)
        self.edit_fx_intensity_spin.setAccessibleName("Flash intensity")
        install_wheel_guard(self.edit_fx_intensity_spin)
        self.edit_fx_intensity_spin.valueChanged.connect(self._on_loaded_action_edited)
        fx_extra.addWidget(self.edit_fx_intensity_spin, 1)
        fxl.addLayout(fx_extra)

        fx_sheet = QGridLayout()
        fx_sheet.setContentsMargins(0, 0, 0, 0)
        fx_sheet.setSpacing(4)
        self.edit_preset_row_spin = QSpinBox()
        self.edit_preset_row_spin.setRange(-1, 256)
        self.edit_preset_row_spin.setSpecialValueText("Row auto")
        self.edit_preset_row_spin.setPrefix("R ")
        self.edit_preset_row_spin.setMinimumWidth(56)
        self.edit_preset_row_spin.setValue(-1)
        self.edit_preset_row_spin.setAccessibleName("Preset sprite sheet row")
        install_wheel_guard(self.edit_preset_row_spin)
        self.edit_preset_row_spin.valueChanged.connect(self._on_loaded_action_edited)
        fx_sheet.addWidget(self.edit_preset_row_spin, 0, 0)

        self.edit_preset_frames_spin = QSpinBox()
        self.edit_preset_frames_spin.setRange(0, 64)
        self.edit_preset_frames_spin.setSpecialValueText("Auto f")
        self.edit_preset_frames_spin.setSuffix("f")
        self.edit_preset_frames_spin.setMinimumWidth(56)
        self.edit_preset_frames_spin.setValue(0)
        self.edit_preset_frames_spin.setAccessibleName("Preset frame count")
        install_wheel_guard(self.edit_preset_frames_spin)
        self.edit_preset_frames_spin.valueChanged.connect(self._on_loaded_action_edited)
        fx_sheet.addWidget(self.edit_preset_frames_spin, 0, 1)

        self.edit_preset_ms_spin = QSpinBox()
        self.edit_preset_ms_spin.setRange(0, 10000)
        self.edit_preset_ms_spin.setSpecialValueText("Auto ms")
        self.edit_preset_ms_spin.setSuffix("ms")
        self.edit_preset_ms_spin.setMinimumWidth(56)
        self.edit_preset_ms_spin.setValue(0)
        self.edit_preset_ms_spin.setAccessibleName("Preset milliseconds per frame")
        install_wheel_guard(self.edit_preset_ms_spin)
        self.edit_preset_ms_spin.valueChanged.connect(self._on_loaded_action_edited)
        fx_sheet.addWidget(self.edit_preset_ms_spin, 1, 0, 1, 2)
        fxl.addLayout(fx_sheet)
        lay.addWidget(self.fx_edit_group)

        self.item_edit_group = QWidget()
        itl = QHBoxLayout(self.item_edit_group)
        itl.setContentsMargins(0, 0, 0, 0)
        itl.setSpacing(4)
        self.edit_item_kind_combo = _compact_combo(QComboBox(), 8)
        self.edit_item_kind_combo.setAccessibleName("Vanilla item kind")
        self.edit_item_kind_combo.addItem("Small Item", "obj")
        self.edit_item_kind_combo.addItem("Big Prop", "big")
        install_wheel_guard(self.edit_item_kind_combo)
        self.edit_item_kind_combo.currentIndexChanged.connect(self._on_loaded_action_edited)
        itl.addWidget(self.edit_item_kind_combo)

        self.edit_item_id_edit = QLineEdit()
        self.edit_item_id_edit.setPlaceholderText("Item ID (e.g. 346)")
        self.edit_item_id_edit.setAccessibleName("Vanilla item or craftable ID")
        self.edit_item_id_edit.textChanged.connect(self._on_loaded_action_edited)
        itl.addWidget(self.edit_item_id_edit, 1)
        lay.addWidget(self.item_edit_group)

        self.prop_edit_group = QWidget()
        pel = QVBoxLayout(self.prop_edit_group)
        pel.setContentsMargins(0, 0, 0, 0)
        pel.setSpacing(4)
        color_row = QHBoxLayout()
        color_row.setSpacing(4)
        color_row.addWidget(label("Tint:", "muted"))
        self.prop_color_btn = QPushButton("None")
        self.prop_color_btn.setStyleSheet(_COMPACT_BTN_CSS)
        self.prop_color_btn.setAccessibleName("Custom prop tint color")
        self.prop_color_btn.clicked.connect(self._pick_prop_color)
        color_row.addWidget(self.prop_color_btn, 1)
        self.clear_prop_color_btn = QPushButton("Clear")
        self.clear_prop_color_btn.setStyleSheet(_COMPACT_BTN_CSS)
        self.clear_prop_color_btn.setAccessibleName("Clear custom prop tint color")
        self.clear_prop_color_btn.clicked.connect(self._clear_prop_color)
        color_row.addWidget(self.clear_prop_color_btn)
        pel.addLayout(color_row)

        self.use_accel_check = QCheckBox("Acceleration (AX / AY)")
        self.use_accel_check.setAccessibleName("Enable prop acceleration")
        self.use_accel_check.toggled.connect(self._on_loaded_accel_toggled)
        pel.addWidget(self.use_accel_check)
        accel_row = QHBoxLayout()
        accel_row.setSpacing(4)
        self.accel_vx_spin = QDoubleSpinBox()
        self.accel_vx_spin.setRange(-20.0, 20.0)
        self.accel_vx_spin.setSingleStep(0.1)
        self.accel_vx_spin.setPrefix("AX ")
        self.accel_vx_spin.setMinimumWidth(56)
        self.accel_vx_spin.setEnabled(False)
        self.accel_vx_spin.setAccessibleName("Horizontal acceleration")
        install_wheel_guard(self.accel_vx_spin)
        self.accel_vx_spin.valueChanged.connect(self._on_loaded_action_edited)
        accel_row.addWidget(self.accel_vx_spin, 1)
        self.accel_vy_spin = QDoubleSpinBox()
        self.accel_vy_spin.setRange(-20.0, 20.0)
        self.accel_vy_spin.setSingleStep(0.1)
        self.accel_vy_spin.setPrefix("AY ")
        self.accel_vy_spin.setMinimumWidth(56)
        self.accel_vy_spin.setEnabled(False)
        self.accel_vy_spin.setAccessibleName("Vertical acceleration")
        install_wheel_guard(self.accel_vy_spin)
        self.accel_vy_spin.valueChanged.connect(self._on_loaded_action_edited)
        accel_row.addWidget(self.accel_vy_spin, 1)
        pel.addLayout(accel_row)
        lay.addWidget(self.prop_edit_group)

        self.ta_edit_group = QWidget()
        tal = QHBoxLayout(self.ta_edit_group)
        tal.setContentsMargins(0, 0, 0, 0)
        tal.setSpacing(4)
        self.edit_ta_name_edit = QLineEdit()
        self.edit_ta_name_edit.setPlaceholderText("Instance name")
        self.edit_ta_name_edit.setAccessibleName("Temporary actor instance name")
        self.edit_ta_name_edit.textChanged.connect(self._on_loaded_action_edited)
        tal.addWidget(self.edit_ta_name_edit, 1)
        self.edit_ta_facing_combo = _compact_combo(QComboBox(), 6)
        self.edit_ta_facing_combo.setAccessibleName("Temporary actor facing direction")
        for fval, flbl in _FACING_CHOICES:
            self.edit_ta_facing_combo.addItem(flbl, fval)
        install_wheel_guard(self.edit_ta_facing_combo)
        self.edit_ta_facing_combo.currentIndexChanged.connect(self._on_loaded_action_edited)
        tal.addWidget(self.edit_ta_facing_combo)
        lay.addWidget(self.ta_edit_group)

        self.remove_edit_group = QWidget()
        rml = QVBoxLayout(self.remove_edit_group)
        rml.setContentsMargins(0, 0, 0, 0)
        rml.setSpacing(4)
        self.edit_remove_clear_all_check = QCheckBox("Clear all temporary FX")
        self.edit_remove_clear_all_check.setAccessibleName("Clear all temporary effects")
        self.edit_remove_clear_all_check.toggled.connect(self._on_loaded_action_edited)
        rml.addWidget(self.edit_remove_clear_all_check)
        self.edit_remove_instance_edit = QLineEdit()
        self.edit_remove_instance_edit.setPlaceholderText("Prop tag / ID to remove")
        self.edit_remove_instance_edit.setAccessibleName("Prop tag to remove")
        self.edit_remove_instance_edit.textChanged.connect(self._on_loaded_action_edited)
        rml.addWidget(self.edit_remove_instance_edit)
        lay.addWidget(self.remove_edit_group)

        prop_sep = QFrame()
        prop_sep.setFrameShape(QFrame.Shape.HLine)
        prop_sep.setFixedHeight(1)
        prop_sep.setStyleSheet(f"background: {COLORS['rule']}; border: none;")
        lay.addWidget(prop_sep)

        self.custom_prop_adv_group = QWidget()
        cp_lay = QVBoxLayout(self.custom_prop_adv_group)
        cp_lay.setContentsMargins(0, 0, 0, 0)
        cp_lay.setSpacing(6)
        cp_lay.addWidget(label("Custom prop scale, depth & drift", "fieldLabel", True))

        scale_row = QHBoxLayout()
        scale_row.setSpacing(6)
        scale_row.addWidget(label("Scale:", "muted"))
        self.prop_scale_spin = QSpinBox()
        self.prop_scale_spin.setRange(1, 4)
        self.prop_scale_spin.setValue(1)
        self.prop_scale_spin.setSuffix("×")
        self.prop_scale_spin.setAccessibleName("Prop scale multiplier")
        install_wheel_guard(self.prop_scale_spin)
        self.prop_scale_spin.valueChanged.connect(self._on_custom_prop_controls_changed)
        scale_row.addWidget(self.prop_scale_spin)

        self.prop_flip_check = QCheckBox("Flip")
        self.prop_flip_check.setToolTip("Flip horizontally")
        self.prop_flip_check.toggled.connect(self._on_custom_prop_controls_changed)
        scale_row.addWidget(self.prop_flip_check)
        scale_row.addStretch()
        cp_lay.addLayout(scale_row)

        depth_row = QHBoxLayout()
        depth_row.setSpacing(4)
        self.depth_group = QButtonGroup(self)
        self.depth_buttons: dict[str, QToolButton] = {}
        for key, caption in (("behind", "Behind"), ("y_sort", "Normal"), ("front", "In Front")):
            btn = QToolButton()
            btn.setText(caption)
            btn.setCheckable(True)
            btn.setChecked(key == "y_sort")
            btn.setStyleSheet(_COMPACT_TOGGLE_CSS)
            btn.setAccessibleName(f"Depth {caption}")
            btn.clicked.connect(lambda _=False, k=key: self._set_depth(k))
            self.depth_group.addButton(btn)
            self.depth_buttons[key] = btn
            depth_row.addWidget(btn, 1)
        cp_lay.addLayout(depth_row)

        self.drift_check = QCheckBox("Add drift / movement motion")
        self.drift_check.setAccessibleName("Add drift movement to prop or effect")
        self.drift_check.toggled.connect(self._on_drift_toggled)
        cp_lay.addWidget(self.drift_check)

        self.stationary_removal_widget = QWidget()
        sr_lay = QVBoxLayout(self.stationary_removal_widget)
        sr_lay.setContentsMargins(0, 0, 0, 0)
        sr_lay.setSpacing(3)
        sr_lay.addWidget(label("Tag (for later removal):", "muted"))
        self.prop_instance_edit = QLineEdit()
        self.prop_instance_edit.setPlaceholderText("e.g. table_lantern")
        self.prop_instance_edit.setAccessibleName("Prop tag name for later removal")
        self.prop_instance_edit.textChanged.connect(self._on_custom_prop_controls_changed)
        sr_lay.addWidget(self.prop_instance_edit)
        cp_lay.addWidget(self.stationary_removal_widget)

        self.drift_controls_widget = QWidget()
        self.drift_controls_widget.setVisible(False)
        dr_lay = QVBoxLayout(self.drift_controls_widget)
        dr_lay.setContentsMargins(0, 0, 0, 0)
        dr_lay.setSpacing(4)

        vec_row = QHBoxLayout()
        vec_row.setSpacing(4)
        self.drift_vx_spin = QDoubleSpinBox()
        self.drift_vx_spin.setRange(-20.0, 20.0)
        self.drift_vx_spin.setSingleStep(0.5)
        self.drift_vx_spin.setValue(1.0)
        self.drift_vx_spin.setPrefix("VX ")
        self.drift_vx_spin.setAccessibleName("Horizontal drift speed")
        install_wheel_guard(self.drift_vx_spin)
        self.drift_vx_spin.valueChanged.connect(self._on_custom_prop_controls_changed)
        vec_row.addWidget(self.drift_vx_spin, 1)

        self.drift_vy_spin = QDoubleSpinBox()
        self.drift_vy_spin.setRange(-20.0, 20.0)
        self.drift_vy_spin.setSingleStep(0.5)
        self.drift_vy_spin.setValue(-0.5)
        self.drift_vy_spin.setPrefix("VY ")
        self.drift_vy_spin.setAccessibleName("Vertical drift speed")
        install_wheel_guard(self.drift_vy_spin)
        self.drift_vy_spin.valueChanged.connect(self._on_custom_prop_controls_changed)
        vec_row.addWidget(self.drift_vy_spin, 1)
        dr_lay.addLayout(vec_row)

        loops_row = QHBoxLayout()
        loops_row.setSpacing(4)
        self.drift_loops_spin = QSpinBox()
        self.drift_loops_spin.setRange(1, 999)
        self.drift_loops_spin.setValue(3)
        self.drift_loops_spin.setPrefix("Loops ")
        self.drift_loops_spin.setAccessibleName("Finite animation loops for drifting effect")
        install_wheel_guard(self.drift_loops_spin)
        self.drift_loops_spin.valueChanged.connect(self._on_custom_prop_controls_changed)
        loops_row.addWidget(self.drift_loops_spin, 1)

        self.clear_all_fx_btn = button("Clear all FX", self._emit_clear_all_fx)
        self.clear_all_fx_btn.setStyleSheet(_COMPACT_BTN_CSS)
        self.clear_all_fx_btn.setAccessibleName("Clear all temporary effects")
        loops_row.addWidget(self.clear_all_fx_btn)
        dr_lay.addLayout(loops_row)

        dr_lay.addWidget(
            label(
                "Moving effects cannot be removed individually by tile in Stardew Valley — use finite Loops or Clear all FX.",
                "hint",
                True,
            )
        )
        cp_lay.addWidget(self.drift_controls_widget)
        lay.addWidget(self.custom_prop_adv_group)

        return card

    def _build_cozy_fx_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.fx_scroll = scroll
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 6, 8, 12)
        layout.setSpacing(8)

        layout.addWidget(label("Instant Cozy Effects", "eyebrow"))
        grid = QGridLayout()
        grid.setSpacing(5)

        self.preset_buttons: dict[str, QPushButton] = {}

        presets = [
            ("Floating Kiss Heart", "Floating Heart", lambda: self._emit_fx_preset("floating_heart"), "Float a cozy heart above the character."),
            ("Jump", "Jump", self._emit_jump, "Make the active character hop in surprise or excitement."),
            ("Shake", "Shake", self._emit_shake, "Shake the active character briefly."),
            ("Sparkles", "Sparkles", lambda: self._emit_fx_preset("sparkles"), "Burst of golden sparkles."),
            ("Smoke Puff", "Smoke Puff", lambda: self._emit_fx_preset("smoke"), "Cartoon puff of smoke."),
            ("Water Splash", "Water Splash", lambda: self._emit_fx_preset("splash"), "Splashing water droplets."),
            ("Electric Sparks", "Electric Sparks", lambda: self._emit_fx_preset("electric_sparks"), "Crackling electric sparks."),
            ("Explosion Puff", "Explosion Puff", lambda: self._emit_fx_preset("explosion_puff"), "Dramatic puff explosion."),
            ("Sword Swipe", "Sword Swipe", lambda: self._emit_fx_preset("sword_swipe"), "Quick sword swipe arc."),
            ("Thunder Flash", "Thunder Flash", self._emit_thunder_flash, "White screen flash paired with thunder."),
        ]
        for idx, (key_name, caption, handler, tip) in enumerate(presets):
            btn = QPushButton(caption)
            btn.setStyleSheet(_COMPACT_BTN_CSS)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            btn.setToolTip(tip)
            btn.setAccessibleName(key_name)
            btn.clicked.connect(handler)
            self.preset_buttons[key_name] = btn
            grid.addWidget(btn, idx // 2, idx % 2)
        layout.addLayout(grid)

        emote_box = QFrame()
        emote_box.setObjectName("panel")
        em_lay = QVBoxLayout(emote_box)
        em_lay.setContentsMargins(8, 8, 8, 8)
        em_lay.setSpacing(6)
        em_lay.addWidget(label("Emote Bubble", "fieldLabel"))
        em_row = QHBoxLayout()
        em_row.setSpacing(6)
        self.emote_combo = _compact_combo(QComboBox(), 8)
        self.emote_combo.setAccessibleName("Emote bubble choice")
        for code, caption in _NAMED_EMOTES:
            self.emote_combo.addItem(caption, code)
        install_wheel_guard(self.emote_combo)
        em_row.addWidget(self.emote_combo, 1)
        self.add_emote_btn = button("Add", self._emit_emote)
        self.add_emote_btn.setStyleSheet(_COMPACT_BTN_CSS)
        self.add_emote_btn.setAccessibleName("Add Emote")
        em_row.addWidget(self.add_emote_btn)
        em_lay.addLayout(em_row)
        layout.addWidget(emote_box)

        self.lantern_box = QFrame()
        self.lantern_box.setObjectName("panel")
        self.lantern_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        lan_lay = QVBoxLayout(self.lantern_box)
        lan_lay.setContentsMargins(10, 8, 10, 10)
        lan_lay.setSpacing(6)
        lan_lay.addWidget(label("Warm Lantern Glow", "fieldLabel", True))
        lan_row = QHBoxLayout()
        lan_row.setSpacing(6)
        lan_row.addWidget(label("Radius:", "muted"))
        self.lantern_radius_spin = QSpinBox()
        self.lantern_radius_spin.setRange(1, 8)
        self.lantern_radius_spin.setValue(4)
        self.lantern_radius_spin.setAccessibleName("Warm lantern glow radius")
        install_wheel_guard(self.lantern_radius_spin)
        lan_row.addWidget(self.lantern_radius_spin, 1)
        self.add_lantern_btn = button("Add Glow", self._emit_lantern)
        self.add_lantern_btn.setStyleSheet(_COMPACT_BTN_CSS)
        self.add_lantern_btn.setAccessibleName("Add Lantern Glow")
        lan_row.addWidget(self.add_lantern_btn)
        lan_lay.addLayout(lan_row)
        layout.addWidget(self.lantern_box)

        farmer_box = QFrame()
        farmer_box.setObjectName("panel")
        f_lay = QVBoxLayout(farmer_box)
        f_lay.setContentsMargins(8, 8, 8, 8)
        f_lay.setSpacing(6)
        f_lay.addWidget(label("Farmer-Only Expressions & Reactions", "fieldLabel", True))
        f_lay.addWidget(label("Always targets the Farmer (use Shake for villagers).", "hint", True))

        tremble_row = QHBoxLayout()
        tremble_row.setSpacing(4)
        self.tremble_start_btn = button("Tremble", lambda: self._emit_farmer_jitter(True))
        self.tremble_start_btn.setStyleSheet(_COMPACT_BTN_CSS)
        self.tremble_start_btn.setToolTip("Nervous Tremble (Start)")
        self.tremble_stop_btn = button("Stop Tremble", lambda: self._emit_farmer_jitter(False))
        self.tremble_stop_btn.setStyleSheet(_COMPACT_BTN_CSS)
        tremble_row.addWidget(self.tremble_start_btn, 1)
        tremble_row.addWidget(self.tremble_stop_btn, 1)
        f_lay.addLayout(tremble_row)

        f_lay.addWidget(label("Blink / Eyes:", "muted"))
        self.eye_state_combo = _compact_combo(QComboBox(), 8)
        self.eye_state_combo.setAccessibleName("Farmer eye state")
        self.eye_state_combo.addItem("Close eyes", 1)
        self.eye_state_combo.addItem("Wide / surprised", 5)
        self.eye_state_combo.addItem("Reopen eyes", -1)
        install_wheel_guard(self.eye_state_combo)
        f_lay.addWidget(self.eye_state_combo)

        eyes_row = QHBoxLayout()
        eyes_row.setSpacing(4)
        self.eye_ms_spin = QSpinBox()
        self.eye_ms_spin.setRange(10, 10000)
        self.eye_ms_spin.setValue(2000)
        self.eye_ms_spin.setSuffix(" ms")
        self.eye_ms_spin.setAccessibleName("Farmer eye hold duration in milliseconds")
        install_wheel_guard(self.eye_ms_spin)
        eyes_row.addWidget(self.eye_ms_spin, 1)
        self.add_eyes_btn = button("Add Eyes", self._emit_farmer_eyes)
        self.add_eyes_btn.setStyleSheet(_COMPACT_BTN_CSS)
        eyes_row.addWidget(self.add_eyes_btn)
        f_lay.addLayout(eyes_row)

        f_lay.addWidget(label("Farmer Eat Item:", "muted"))
        eat_row = QHBoxLayout()
        eat_row.setSpacing(4)
        self.eat_item_combo = _compact_combo(QComboBox(), 8)
        self.eat_item_combo.setEditable(True)
        self.eat_item_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.eat_item_combo.setAccessibleName("Item for Farmer to eat or drink")
        self.eat_item_combo.lineEdit().setPlaceholderText("Food/drink (e.g. Beer)…")
        for item_id, name, _cat in _vanilla_items():
            self.eat_item_combo.addItem(f"{name} ({item_id})", item_id)
        beer_idx = self.eat_item_combo.findData("346")
        if beer_idx >= 0:
            self.eat_item_combo.setCurrentIndex(beer_idx)
        install_wheel_guard(self.eat_item_combo)
        eat_row.addWidget(self.eat_item_combo, 1)
        self.add_eat_btn = button("Eat", self._emit_farmer_eat)
        self.add_eat_btn.setStyleSheet(_COMPACT_BTN_CSS)
        self.add_eat_btn.setAccessibleName("Farmer Eat")
        eat_row.addWidget(self.add_eat_btn)
        f_lay.addLayout(eat_row)
        layout.addWidget(farmer_box)

        glow_box = QFrame()
        glow_box.setObjectName("panel")
        g_lay = QVBoxLayout(glow_box)
        g_lay.setContentsMargins(8, 8, 8, 8)
        g_lay.setSpacing(6)
        g_lay.addWidget(label("Dreamy Color Glow", "fieldLabel"))
        g_row1 = QHBoxLayout()
        g_row1.setSpacing(6)
        self.glow_swatch_btn = QPushButton(self._glow_color)
        self.glow_swatch_btn.setAccessibleName("Choose dreamy color glow tint")
        self._style_swatch(self.glow_swatch_btn, self._glow_color)
        self.glow_swatch_btn.clicked.connect(self._pick_glow_color)
        g_row1.addWidget(self.glow_swatch_btn)
        self.glow_hold_check = QCheckBox("Hold wash")
        self.glow_hold_check.setChecked(True)
        self.glow_hold_check.setToolTip("Keep the tint active until stopped — works even outdoors in rain!")
        g_row1.addWidget(self.glow_hold_check, 1)
        g_lay.addLayout(g_row1)

        g_row2 = QHBoxLayout()
        g_row2.setSpacing(4)
        self.add_glow_btn = button("Add Glow", self._emit_glow)
        self.add_glow_btn.setStyleSheet(_COMPACT_BTN_CSS)
        self.stop_glow_btn = button("Stop Glow", self._emit_stop_glow)
        self.stop_glow_btn.setStyleSheet(_COMPACT_BTN_CSS)
        g_row2.addWidget(self.add_glow_btn, 1)
        g_row2.addWidget(self.stop_glow_btn, 1)
        g_lay.addLayout(g_row2)
        layout.addWidget(glow_box)

        pulse_box = QFrame()
        pulse_box.setObjectName("panel")
        p_lay = QVBoxLayout(pulse_box)
        p_lay.setContentsMargins(8, 8, 8, 8)
        p_lay.setSpacing(6)
        p_head = QHBoxLayout()
        p_head.addWidget(label("Color Pulse", "fieldLabel"))
        p_head.addStretch()
        self.pulse_add_color_btn = button("+ Color", self._add_pulse_color)
        self.pulse_add_color_btn.setStyleSheet(_COMPACT_BTN_CSS)
        self.pulse_add_color_btn.setAccessibleName("Add Color")
        p_head.addWidget(self.pulse_add_color_btn)
        p_lay.addLayout(p_head)
        p_lay.addWidget(label("Cycle dreamy colors in one step (dances or magical scenes).", "hint", True))

        self.pulse_swatches_grid = QGridLayout()
        self.pulse_swatches_grid.setSpacing(4)
        p_lay.addLayout(self.pulse_swatches_grid)
        self._rebuild_pulse_swatches()

        p_ctrl = QHBoxLayout()
        p_ctrl.setSpacing(4)
        p_ctrl.addWidget(label("Interval:", "muted"))
        self.pulse_interval_spin = QSpinBox()
        self.pulse_interval_spin.setRange(100, 10000)
        self.pulse_interval_spin.setSingleStep(100)
        self.pulse_interval_spin.setValue(1760)
        self.pulse_interval_spin.setSuffix(" ms")
        self.pulse_interval_spin.setAccessibleName("Color pulse interval in milliseconds")
        install_wheel_guard(self.pulse_interval_spin)
        p_ctrl.addWidget(self.pulse_interval_spin, 1)
        p_lay.addLayout(p_ctrl)

        self.add_pulse_btn = button("Add Color Pulse Sequence", self._emit_color_pulse)
        self.add_pulse_btn.setStyleSheet(_COMPACT_BTN_CSS)
        p_lay.addWidget(self.add_pulse_btn)
        layout.addWidget(pulse_box)

        layout.addStretch()
        scroll.setWidget(page)
        return scroll

    def _build_props_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 6, 4, 6)
        layout.setSpacing(8)

        van_box = QFrame()
        van_box.setObjectName("panel")
        v_lay = QVBoxLayout(van_box)
        v_lay.setContentsMargins(8, 8, 8, 8)
        v_lay.setSpacing(6)
        v_lay.addWidget(label("Stardew Items & Craftable Props", "fieldLabel", True))

        kind_row = QHBoxLayout()
        kind_row.setSpacing(4)
        self.item_kind_group = QButtonGroup(self)
        self.small_item_btn = QToolButton()
        self.small_item_btn.setText("Small Item")
        self.small_item_btn.setCheckable(True)
        self.small_item_btn.setChecked(True)
        self.small_item_btn.setStyleSheet(_COMPACT_TOGGLE_CSS)
        self.small_item_btn.clicked.connect(self._refresh_vanilla_items)

        self.big_prop_btn = QToolButton()
        self.big_prop_btn.setText("Big Prop")
        self.big_prop_btn.setToolTip("Large Craftable Prop")
        self.big_prop_btn.setAccessibleName("Large Craftable Prop")
        self.big_prop_btn.setCheckable(True)
        self.big_prop_btn.setStyleSheet(_COMPACT_TOGGLE_CSS)
        self.big_prop_btn.clicked.connect(self._refresh_vanilla_items)

        self.item_kind_group.addButton(self.small_item_btn)
        self.item_kind_group.addButton(self.big_prop_btn)
        kind_row.addWidget(self.small_item_btn, 1)
        kind_row.addWidget(self.big_prop_btn, 1)
        v_lay.addLayout(kind_row)

        self.item_search = QLineEdit()
        self.item_search.setPlaceholderText("Search Coffee, Bouquet, Campfire…")
        self.item_search.setAccessibleName("Search Stardew items and props")
        self.item_search.textChanged.connect(self._refresh_vanilla_items)
        v_lay.addWidget(self.item_search)

        self.vanilla_item_list = QListWidget()
        self.vanilla_item_list.setMaximumHeight(120)
        self.vanilla_item_list.setAccessibleName("Matching Stardew items and props")
        self.vanilla_item_list.currentRowChanged.connect(self._on_vanilla_item_selected)
        v_lay.addWidget(self.vanilla_item_list)

        self.place_vanilla_item_btn = button("Place Selected Item / Prop", self._emit_vanilla_item)
        self.place_vanilla_item_btn.setStyleSheet(_COMPACT_BTN_CSS)
        v_lay.addWidget(self.place_vanilla_item_btn)
        layout.addWidget(van_box)

        custom_box = QFrame()
        custom_box.setObjectName("panel")
        c_lay = QVBoxLayout(custom_box)
        c_lay.setContentsMargins(8, 8, 8, 8)
        c_lay.setSpacing(6)

        c_lay.addWidget(label("My Custom Props & FX", "fieldLabel", True))
        self.new_prop_btn = button("+ Draw / Import Prop", self._open_new_prop_dialog)
        self.new_prop_btn.setAccessibleName("Draw or import custom prop or effect")
        c_lay.addWidget(self.new_prop_btn)

        self.custom_props_list = QListWidget()
        self.custom_props_list.setMaximumHeight(110)
        self.custom_props_list.setAccessibleName("My custom props and effects")
        self.custom_props_list.currentRowChanged.connect(self._on_custom_prop_selected)
        c_lay.addWidget(self.custom_props_list)

        self.place_custom_prop_btn = button("Place Custom Prop / Effect", self._emit_custom_prop)
        c_lay.addWidget(self.place_custom_prop_btn)

        c_lay.addWidget(
            label(
                "Need scale, depth, or drift? Expand Position & advanced options below. For boats or vehicles, use Creatures.",
                "hint",
                True,
            )
        )
        layout.addWidget(custom_box)

        layout.addStretch()
        scroll.setWidget(page)
        self._refresh_vanilla_items()
        self._refresh_custom_props()
        return scroll

    def _build_creatures_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 6, 4, 6)
        layout.setSpacing(8)

        layout.addWidget(
            label(
                "Add pets, wildlife, vehicles (boats, bikes, balloons), or one-off speaking characters.",
                "muted",
                True,
            )
        )

        van_box = QFrame()
        van_box.setObjectName("panel")
        vl = QVBoxLayout(van_box)
        vl.setContentsMargins(8, 8, 8, 8)
        vl.setSpacing(6)
        vl.addWidget(label("Stardew Valley Creatures", "fieldLabel"))
        grid = QGridLayout()
        grid.setSpacing(5)
        for idx, (slug, disp, subtype, fw, fh) in enumerate(_VANILLA_CREATURES):
            btn = QPushButton(disp)
            btn.setStyleSheet(_COMPACT_BTN_CSS)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            btn.setAccessibleName(f"Add vanilla creature {disp}")
            btn.setToolTip(f"{disp} ({fw}×{fh} {subtype})")
            btn.clicked.connect(
                lambda _=False, s=slug, d=disp, st=subtype, w=fw, h=fh: self._emit_vanilla_creature(s, d, st, w, h)
            )
            grid.addWidget(btn, idx // 2, idx % 2)
        vl.addLayout(grid)
        layout.addWidget(van_box)

        cust_box = QFrame()
        cust_box.setObjectName("panel")
        cl = QVBoxLayout(cust_box)
        cl.setContentsMargins(8, 8, 8, 8)
        cl.setSpacing(6)

        cl.addWidget(label("My Creatures, Vehicles & Cameos", "fieldLabel", True))
        self.new_creature_btn = button("+ Draw / Import Creature", self._open_new_creature_dialog)
        self.new_creature_btn.setAccessibleName("Draw or import creature, vehicle, or cameo")
        cl.addWidget(self.new_creature_btn)

        self.creatures_list = QListWidget()
        self.creatures_list.setMaximumHeight(120)
        self.creatures_list.setAccessibleName("My custom creatures, vehicles, and cameos")
        self.creatures_list.currentRowChanged.connect(self._on_creature_selected)
        cl.addWidget(self.creatures_list)

        cl.addWidget(label("Display Name:", "muted"))
        self.creature_display_name = QLineEdit()
        self.creature_display_name.setPlaceholderText("Friendly name for dialogue box")
        self.creature_display_name.setAccessibleName("Creature or cameo dialogue display name")
        cl.addWidget(self.creature_display_name)

        self.creature_portrait_label = label("No portrait attached", "hint", True)
        cl.addWidget(self.creature_portrait_label)
        self.pick_creature_portrait_btn = button("Choose Portrait…", self._pick_selected_creature_portrait)
        self.pick_creature_portrait_btn.setStyleSheet(_COMPACT_BTN_CSS)
        cl.addWidget(self.pick_creature_portrait_btn)

        self.spawn_creature_btn = button("Add Selected to Scene", self._emit_selected_creature)
        cl.addWidget(self.spawn_creature_btn)
        layout.addWidget(cust_box)

        layout.addStretch()
        scroll.setWidget(page)
        self._refresh_creatures_list()
        return scroll

    def assets(self) -> EventAssetPack:
        return self._assets

    def set_assets(
        self,
        assets: EventAssetPack,
        *,
        project_root: Path | str | None = None,
        game_root: Path | str | None = None,
    ) -> None:
        self._assets = assets
        self._project_root = Path(project_root) if project_root else None
        self._game_root = Path(game_root) if game_root else None
        prev_sync = self._syncing
        self._syncing = True
        try:
            self._refresh_custom_props()
            self._refresh_creatures_list()
        finally:
            self._syncing = prev_sync

    def set_actor(self, actor: str) -> None:
        self._actor = str(actor or "$npc")

    def active_stamp_payload(self) -> dict[str, Any]:
        """Return the currently selected map-stamp payload for StageCanvas.set_active_prop_stamp."""
        return dict(self._active_stamp)

    def _set_active_stamp(self, payload: dict[str, Any], *, emit_signal: bool = True) -> None:
        cleaned = dict(payload)
        self._active_stamp = cleaned
        if emit_signal and not self._syncing and not self._loading:
            self.activeStampChanged.emit(dict(cleaned))

    def _stamp_from_action(self, action: PropAction) -> dict[str, Any] | None:
        if action.mode == "fx_preset":
            return {
                "mode": "fx_preset",
                "preset": action.preset,
                "light_radius": action.light_radius,
                "intensity": action.intensity,
                "flip": action.flip,
                "label": _PRESET_LABELS.get(action.preset, action.preset),
            }
        if action.mode == "spawn_item":
            is_big = bool(action.big_craftable_id)
            target_id = str(action.big_craftable_id or action.item_id or "")
            item_name = target_id
            if is_big:
                for cid, cname in _CURATED_BIG_PROPS:
                    if cid == target_id:
                        item_name = cname
                        break
            else:
                for iid, iname, _ in _vanilla_items():
                    if iid == target_id:
                        item_name = iname
                        break
            return {
                "mode": "spawn_item",
                "item_id": None if is_big else (target_id or None),
                "big_craftable_id": target_id if is_big else None,
                "label": item_name or "Item",
            }
        if action.mode == "spawn_prop":
            prop = self._assets.get_prop(action.prop_asset_id)
            return {
                "mode": "spawn_prop",
                "prop_asset_id": action.prop_asset_id,
                "depth_mode": action.depth_mode,
                "flip": action.flip,
                "label": (prop.name or prop.slug) if prop is not None else "Custom prop",
            }
        if action.mode == "spawn_temp_actor":
            ta = self._assets.get_temp_actor(action.temp_actor_id)
            return {
                "mode": "spawn_temp_actor",
                "temp_actor_id": action.temp_actor_id,
                "instance_name": action.instance_name or (ta.slug if ta else ""),
                "label": (ta.display_name or ta.name) if ta is not None else (action.instance_name or "Creature"),
            }
        return None

    def load_prop_action(self, action: PropAction, *, emit_stamp: bool = False) -> None:
        """Populate every PropAction field (preset, vanilla item, custom prop, temp actor, removal) cleanly."""
        self._loading = True
        try:
            self._loaded_action = action
            if action.actor:
                self._actor = action.actor

            self.loaded_action_card.setVisible(True)
            has_xy = action.x is not None or action.y is not None
            self.use_xy_check.setChecked(has_xy)
            self.prop_x_spin.setEnabled(has_xy)
            self.prop_y_spin.setEnabled(has_xy)
            self.prop_x_spin.setValue(float(action.x) if action.x is not None else 0.0)
            self.prop_y_spin.setValue(float(action.y) if action.y is not None else 0.0)

            self.fx_edit_group.setVisible(action.mode == "fx_preset")
            self.item_edit_group.setVisible(action.mode == "spawn_item")
            self.prop_edit_group.setVisible(action.mode == "spawn_prop")
            self.ta_edit_group.setVisible(action.mode == "spawn_temp_actor")
            self.remove_edit_group.setVisible(action.mode == "remove_prop")

            if action.mode == "fx_preset":
                self.tabs.setCurrentIndex(0)
                idx = self.edit_preset_combo.findData(action.preset)
                self.edit_preset_combo.setCurrentIndex(idx if idx >= 0 else 0)
                self.edit_fx_flip_check.setChecked(bool(action.flip))
                self.edit_fx_radius_spin.setValue(max(1, min(16, int(action.light_radius))))
                self.lantern_radius_spin.setValue(max(1, min(8, int(action.light_radius))))
                self.edit_fx_intensity_spin.setValue(float(action.intensity))
                self.edit_preset_row_spin.setValue(action.preset_row if action.preset_row is not None else -1)
                self.edit_preset_frames_spin.setValue(action.preset_frames if action.preset_frames is not None else 0)
                self.edit_preset_ms_spin.setValue(action.preset_frame_ms if action.preset_frame_ms is not None else 0)
                self._sync_fx_edit_visibility(action.preset)

            elif action.mode == "spawn_item":
                self.tabs.setCurrentIndex(1)
                is_big = bool(action.big_craftable_id)
                self.edit_item_kind_combo.setCurrentIndex(1 if is_big else 0)
                target_id = str(action.big_craftable_id or action.item_id or "")
                self.edit_item_id_edit.setText(target_id)
                self.big_prop_btn.setChecked(is_big)
                self.small_item_btn.setChecked(not is_big)
                self._refresh_vanilla_items()
                self._select_vanilla_item(target_id, is_big)

            elif action.mode == "spawn_prop":
                self.tabs.setCurrentIndex(1)
                self._select_list_data(self.custom_props_list, action.prop_asset_id)
                self._set_depth(action.depth_mode)
                self.prop_flip_check.setChecked(bool(action.flip))
                self._prop_color_hex = action.color_hex
                self._refresh_prop_color_btn()

                drifting = action.motion is not None
                self.drift_check.setChecked(drifting)
                self.stationary_removal_widget.setVisible(not drifting)
                self.drift_controls_widget.setVisible(drifting)
                self.prop_instance_edit.setText(action.instance_id)
                if action.motion is not None:
                    self.drift_vx_spin.setValue(float(action.motion[0]))
                    self.drift_vy_spin.setValue(float(action.motion[1]))

                has_acc = action.acceleration is not None
                self.use_accel_check.setChecked(has_acc)
                self.accel_vx_spin.setEnabled(has_acc)
                self.accel_vy_spin.setEnabled(has_acc)
                if action.acceleration is not None:
                    self.accel_vx_spin.setValue(float(action.acceleration[0]))
                    self.accel_vy_spin.setValue(float(action.acceleration[1]))

                prop = self._assets.get_prop(action.prop_asset_id)
                if prop is not None:
                    self.prop_scale_spin.setValue(max(1, min(4, int(prop.scale))))
                    self.drift_loops_spin.setValue(max(1, min(999, int(prop.loops))))

            elif action.mode == "spawn_temp_actor":
                self.tabs.setCurrentIndex(2)
                self._select_list_data(self.creatures_list, action.temp_actor_id)
                self.edit_ta_name_edit.setText(action.instance_name)
                f_idx = self.edit_ta_facing_combo.findData(int(action.facing))
                self.edit_ta_facing_combo.setCurrentIndex(f_idx if f_idx >= 0 else 2)

            elif action.mode == "remove_prop":
                self.tabs.setCurrentIndex(1)
                self.edit_remove_clear_all_check.setChecked(bool(action.clear_all))
                self.edit_remove_instance_edit.setText(action.instance_id)
                self.edit_remove_instance_edit.setEnabled(not action.clear_all)

            self._update_loaded_summary(action)
        finally:
            self._loading = False
        stamp = self._stamp_from_action(action)
        if stamp is not None:
            self._set_active_stamp(stamp, emit_signal=emit_stamp)

    def _update_loaded_summary(self, action: PropAction) -> None:
        xy = _format_xy_suffix(action.x, action.y)
        if action.mode == "fx_preset":
            name = _PRESET_LABELS.get(action.preset, action.preset)
            self.loaded_summary_label.setText(f"Selected: {name}{xy}")
        elif action.mode == "spawn_item":
            is_big = bool(action.big_craftable_id)
            target_id = str(action.big_craftable_id or action.item_id or "")
            item_name = ""
            if is_big:
                for cid, cname in _CURATED_BIG_PROPS:
                    if cid == target_id:
                        item_name = cname
                        break
            else:
                for iid, iname, _ in _vanilla_items():
                    if iid == target_id:
                        item_name = iname
                        break
            label_part = item_name or (f"Big Prop #{target_id}" if is_big else f"Item #{target_id or '?'}")
            self.loaded_summary_label.setText(f"Selected: {label_part}{xy}")
        elif action.mode == "spawn_prop":
            prop = self._assets.get_prop(action.prop_asset_id)
            name = (prop.name or prop.slug) if prop is not None else (action.prop_asset_id or "Custom prop")
            self.loaded_summary_label.setText(f"Selected: {name}{xy}")
        elif action.mode == "spawn_temp_actor":
            ta = self._assets.get_temp_actor(action.temp_actor_id)
            name = (ta.name or ta.slug) if ta is not None else (action.instance_name or action.temp_actor_id or "Creature")
            self.loaded_summary_label.setText(f"Selected: {name}{xy}")
        elif action.mode == "remove_prop":
            if action.clear_all:
                self.loaded_summary_label.setText("Selected: Clear all FX")
            else:
                target = action.instance_id or "prop"
                self.loaded_summary_label.setText(f"Selected: Remove {target}{xy}")
        else:
            self.loaded_summary_label.setText(f"Selected: Prop / Effect{xy}")

    def current_prop_action(self) -> PropAction | None:
        """Rebuild the currently loaded PropAction with all edited fields preserved."""
        base = self._loaded_action
        if base is None:
            return None
        x_val = self.prop_x_spin.value() if self.use_xy_check.isChecked() else None
        y_val = self.prop_y_spin.value() if self.use_xy_check.isChecked() else None

        if base.mode == "fx_preset":
            preset = cast(PropPresetKind, str(self.edit_preset_combo.currentData() or base.preset))
            row_val = self.edit_preset_row_spin.value()
            frames_val = self.edit_preset_frames_spin.value()
            ms_val = self.edit_preset_ms_spin.value()
            return replace(
                base,
                preset=preset,
                x=x_val,
                y=y_val,
                flip=self.edit_fx_flip_check.isChecked(),
                light_radius=self.edit_fx_radius_spin.value(),
                intensity=round(self.edit_fx_intensity_spin.value(), 4),
                preset_row=row_val if row_val >= 0 else None,
                preset_frames=frames_val if frames_val > 0 else None,
                preset_frame_ms=ms_val if ms_val > 0 else None,
            )

        if base.mode == "spawn_item":
            is_big = self.edit_item_kind_combo.currentData() == "big"
            item_str = self.edit_item_id_edit.text().strip() or None
            return replace(
                base,
                item_id=None if is_big else item_str,
                big_craftable_id=item_str if is_big else None,
                x=x_val,
                y=y_val,
            )

        if base.mode == "spawn_prop":
            item = self.custom_props_list.currentItem()
            pid = item.data(Qt.ItemDataRole.UserRole) if item is not None else base.prop_asset_id
            built = self.build_custom_prop_action(pid)
            accel = (
                (self.accel_vx_spin.value(), self.accel_vy_spin.value())
                if self.use_accel_check.isChecked()
                else None
            )
            return replace(
                built,
                id=base.id,
                actor=base.actor,
                x=x_val,
                y=y_val,
                color_hex=self._prop_color_hex,
                acceleration=accel,
            )

        if base.mode == "spawn_temp_actor":
            item = self.creatures_list.currentItem()
            ta_id = item.data(Qt.ItemDataRole.UserRole) if item is not None else base.temp_actor_id
            facing_data = self.edit_ta_facing_combo.currentData()
            facing_val = int(facing_data) if facing_data is not None else 2
            return replace(
                base,
                temp_actor_id=ta_id,
                instance_name=self.edit_ta_name_edit.text().strip(),
                facing=facing_val,
                x=x_val,
                y=y_val,
            )

        if base.mode == "remove_prop":
            clear_all = self.edit_remove_clear_all_check.isChecked()
            return replace(
                base,
                clear_all=clear_all,
                instance_id="" if clear_all else self.edit_remove_instance_edit.text().strip(),
                x=x_val,
                y=y_val,
            )
        return base

    def set_pulse_colors(self, colors: list[str] | tuple[str, ...]) -> None:
        self._pulse_colors = [str(c) for c in colors if str(c).strip()] or list(_DEFAULT_PULSE_COLORS)
        self._rebuild_pulse_swatches()

    def pulse_colors(self) -> tuple[str, ...]:
        return tuple(self._pulse_colors)

    def build_color_pulse_action(self) -> MoodAudioAction:
        return MoodAudioAction(
            id=str(uuid.uuid4()),
            mode="color_pulse",
            pulse_colors=tuple(self._pulse_colors),
            pulse_interval_ms=self.pulse_interval_spin.value(),
        )

    def build_farmer_eat_action(self) -> ActorFx:
        item_id = self.eat_item_combo.currentData() or self.eat_item_combo.currentText().strip()
        return ActorFx(
            id=str(uuid.uuid4()),
            effect="farmer_eat",
            actor="farmer",
            item_id=str(item_id),
        )

    def build_farmer_eyes_action(self) -> ActorFx:
        state = int(self.eye_state_combo.currentData() or 1)
        dur = self.eye_ms_spin.value()
        blink_timer = dur if state == -1 else -dur
        return ActorFx(
            id=str(uuid.uuid4()),
            effect="eyes",
            actor="farmer",
            eye_state=state,
            blink_timer_ms=blink_timer,
        )

    def build_custom_prop_action(self, prop_asset_id: str | None = None) -> PropAction:
        pid = prop_asset_id
        if pid is None:
            item = self.custom_props_list.currentItem()
            pid = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        drifting = self.drift_check.isChecked()
        scale = self.prop_scale_spin.value()
        loops = self.drift_loops_spin.value()

        if pid is not None:
            existing = self._assets.get_prop(pid)
            if existing is not None:
                target_loops = loops if drifting else existing.loops
                if (
                    existing.scale != scale
                    or existing.loops != target_loops
                    or existing.default_depth != self._selected_depth
                ):
                    updated = replace(
                        existing,
                        scale=scale,
                        loops=target_loops,
                        default_depth=self._selected_depth,
                    )
                    self._assets = replace(
                        self._assets,
                        props=tuple(updated if p.id == pid else p for p in self._assets.props),
                    )
                    self._update_custom_prop_row_text(updated)
                    self.propAssetUpdated.emit(updated)

        motion = (self.drift_vx_spin.value(), self.drift_vy_spin.value()) if drifting else None
        return PropAction(
            id=str(uuid.uuid4()),
            mode="spawn_prop",
            instance_id="" if drifting else self.prop_instance_edit.text().strip(),
            prop_asset_id=pid,
            depth_mode=self._selected_depth,
            flip=self.prop_flip_check.isChecked(),
            color_hex=self._prop_color_hex,
            motion=motion,
        )

    def _sync_fx_edit_visibility(self, preset: str) -> None:
        self.edit_fx_radius_spin.setVisible(preset == "lantern_glow")
        self.edit_fx_intensity_spin.setVisible(preset in ("screen_flash", "thunder_flash"))
        sheet_preset = preset in ("sparkles", "smoke", "splash", "electric_sparks", "explosion_puff")
        has_sheet_overrides = (
            self.edit_preset_row_spin.value() >= 0
            or self.edit_preset_frames_spin.value() > 0
            or self.edit_preset_ms_spin.value() > 0
        )
        show_sheet = sheet_preset or has_sheet_overrides
        self.edit_preset_row_spin.setVisible(show_sheet)
        self.edit_preset_frames_spin.setVisible(show_sheet)
        self.edit_preset_ms_spin.setVisible(show_sheet)

    def _on_loaded_xy_toggled(self, checked: bool) -> None:
        self.prop_x_spin.setEnabled(checked)
        self.prop_y_spin.setEnabled(checked)
        self._on_loaded_action_edited()

    def _on_loaded_accel_toggled(self, checked: bool) -> None:
        self.accel_vx_spin.setEnabled(checked)
        self.accel_vy_spin.setEnabled(checked)
        self._on_loaded_action_edited()

    def _on_loaded_action_edited(self, *_args) -> None:
        if self._loading or self._loaded_action is None:
            return
        if self._loaded_action.mode == "fx_preset":
            preset = str(self.edit_preset_combo.currentData() or self._loaded_action.preset)
            self._sync_fx_edit_visibility(preset)
        elif self._loaded_action.mode == "remove_prop":
            self.edit_remove_instance_edit.setEnabled(not self.edit_remove_clear_all_check.isChecked())
        updated = self.current_prop_action()
        if updated is not None:
            self._loaded_action = updated
            self._update_loaded_summary(updated)
            self.actionSelected.emit(updated)

    def _on_custom_prop_controls_changed(self, *_args) -> None:
        if self._loading:
            return
        if self._loaded_action is not None and self._loaded_action.mode == "spawn_prop":
            self._on_loaded_action_edited()

    def _refresh_prop_color_btn(self) -> None:
        if self._prop_color_hex:
            self.prop_color_btn.setText(self._prop_color_hex)
            self._style_swatch(self.prop_color_btn, self._prop_color_hex)
        else:
            self.prop_color_btn.setText("None")
            self.prop_color_btn.setStyleSheet(_COMPACT_BTN_CSS)

    def _pick_prop_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._prop_color_hex or "#ffffff"), self, "Choose Prop Tint")
        if chosen.isValid():
            self._prop_color_hex = chosen.name()
            self._refresh_prop_color_btn()
            self._on_custom_prop_controls_changed()

    def _clear_prop_color(self) -> None:
        self._prop_color_hex = None
        self._refresh_prop_color_btn()
        self._on_custom_prop_controls_changed()

    def _select_list_data(self, lst: QListWidget, target_id: str | None) -> None:
        if target_id is None:
            return
        for i in range(lst.count()):
            if lst.item(i).data(Qt.ItemDataRole.UserRole) == target_id:
                lst.setCurrentRow(i)
                return

    def _select_vanilla_item(self, target_id: str, is_big: bool) -> None:
        kind = "big" if is_big else "obj"
        for i in range(self.vanilla_item_list.count()):
            if self.vanilla_item_list.item(i).data(Qt.ItemDataRole.UserRole) == (kind, target_id):
                self.vanilla_item_list.setCurrentRow(i)
                return

    def _style_swatch(self, btn: QPushButton, hex_color: str) -> None:
        c = QColor(hex_color)
        ink = "#ffffff" if c.lightness() < 128 else COLORS["text"]
        btn.setStyleSheet(
            f"border-image: none; background: {hex_color}; color: {ink}; "
            f"border: 1px solid {COLORS['rule_strong']}; border-radius: 4px; "
            "padding: 2px 6px; min-height: 22px; font-size: 11px; font-weight: 600;"
        )

    def _rebuild_pulse_swatches(self) -> None:
        _clear_layout(self.pulse_swatches_grid)
        cols = 3
        for idx, hex_color in enumerate(self._pulse_colors):
            chip = QPushButton(hex_color)
            chip.setAccessibleName(f"Pulse color {idx + 1}: {hex_color}")
            chip.setToolTip("Click to edit color; use − to remove last color.")
            self._style_swatch(chip, hex_color)
            chip.clicked.connect(lambda _=False, i=idx: self._edit_pulse_color(i))
            self.pulse_swatches_grid.addWidget(chip, idx // cols, idx % cols)
        if len(self._pulse_colors) > 1:
            rem = QToolButton()
            rem.setText("−")
            rem.setStyleSheet(_SMALL_ICON_BTN_CSS)
            rem.setFixedSize(26, 24)
            rem.setAccessibleName("Remove last pulse color")
            rem.setToolTip("Remove the last color from the pulse sequence")
            rem.clicked.connect(self._remove_last_pulse_color)
            n = len(self._pulse_colors)
            self.pulse_swatches_grid.addWidget(rem, n // cols, n % cols)

    def _pick_glow_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._glow_color), self, "Choose Glow Color")
        if chosen.isValid():
            self._glow_color = chosen.name()
            self.glow_swatch_btn.setText(self._glow_color)
            self._style_swatch(self.glow_swatch_btn, self._glow_color)

    def _add_pulse_color(self) -> None:
        chosen = QColorDialog.getColor(QColor("#ffd166"), self, "Add Pulse Color")
        if chosen.isValid():
            self._pulse_colors.append(chosen.name())
            self._rebuild_pulse_swatches()

    def _edit_pulse_color(self, idx: int) -> None:
        if 0 <= idx < len(self._pulse_colors):
            chosen = QColorDialog.getColor(QColor(self._pulse_colors[idx]), self, "Edit Pulse Color")
            if chosen.isValid():
                self._pulse_colors[idx] = chosen.name()
                self._rebuild_pulse_swatches()

    def _remove_last_pulse_color(self) -> None:
        if len(self._pulse_colors) > 1:
            self._pulse_colors.pop()
            self._rebuild_pulse_swatches()

    def _emit_fx_preset(self, preset: str) -> None:
        action = PropAction(
            id=str(uuid.uuid4()),
            mode="fx_preset",
            preset=cast(PropPresetKind, preset),
            actor=self._actor,
        )
        self.load_prop_action(action, emit_stamp=True)
        self.actionSelected.emit(action)

    def _emit_jump(self) -> None:
        self.actionSelected.emit(ActorFx(id=str(uuid.uuid4()), effect="jump", actor=self._actor, velocity=8.0))

    def _emit_shake(self) -> None:
        self.actionSelected.emit(ActorFx(id=str(uuid.uuid4()), effect="shake", actor=self._actor, duration_ms=1000))

    def _emit_emote(self) -> None:
        code = int(self.emote_combo.currentData() or 20)
        self.actionSelected.emit(ActorFx(id=str(uuid.uuid4()), effect="emote", actor=self._actor, emote_id=code))

    def _emit_lantern(self) -> None:
        action = PropAction(
            id=str(uuid.uuid4()),
            mode="fx_preset",
            preset="lantern_glow",
            light_radius=self.lantern_radius_spin.value(),
            actor=self._actor,
        )
        self.load_prop_action(action, emit_stamp=True)
        self.actionSelected.emit(action)

    def _emit_thunder_flash(self) -> None:
        action = PropAction(id=str(uuid.uuid4()), mode="fx_preset", preset="thunder_flash", intensity=0.8)
        self.load_prop_action(action, emit_stamp=True)
        self.actionSelected.emit(action)

    def _emit_farmer_jitter(self, start: bool) -> None:
        self.actionSelected.emit(
            ActorFx(
                id=str(uuid.uuid4()),
                effect="jitter_start" if start else "jitter_stop",
                actor="farmer",
            )
        )

    def _emit_farmer_eyes(self) -> None:
        self.actionSelected.emit(self.build_farmer_eyes_action())

    def _emit_farmer_eat(self) -> None:
        self.actionSelected.emit(self.build_farmer_eat_action())

    def _emit_glow(self) -> None:
        self.actionSelected.emit(
            MoodAudioAction(
                id=str(uuid.uuid4()),
                mode="glow",
                tint_hex=self._glow_color,
                hold=self.glow_hold_check.isChecked(),
            )
        )

    def _emit_stop_glow(self) -> None:
        self.actionSelected.emit(MoodAudioAction(id=str(uuid.uuid4()), mode="stop_glow"))

    def _emit_color_pulse(self) -> None:
        self.actionSelected.emit(self.build_color_pulse_action())

    def _refresh_vanilla_items(self) -> None:
        query = self.item_search.text().strip().casefold()
        self.vanilla_item_list.clear()
        if self.big_prop_btn.isChecked():
            for item_id, name in _CURATED_BIG_PROPS:
                if query and query not in name.casefold() and query not in item_id:
                    continue
                item = QListWidgetItem(f"{name} · Big Prop #{item_id}")
                item.setData(Qt.ItemDataRole.UserRole, ("big", item_id))
                self.vanilla_item_list.addItem(item)
        else:
            count = 0
            for item_id, name, cat in _vanilla_items():
                if query and query not in name.casefold() and query not in item_id and query not in cat.casefold():
                    continue
                item = QListWidgetItem(f"{name} ({cat}) · #{item_id}")
                item.setData(Qt.ItemDataRole.UserRole, ("obj", item_id))
                self.vanilla_item_list.addItem(item)
                count += 1
                if count >= 120:
                    break
        if self.vanilla_item_list.count() > 0:
            self.vanilla_item_list.setCurrentRow(0)

    def _on_vanilla_item_selected(self, row: int) -> None:
        if self._loading or self._syncing:
            return
        item = self.vanilla_item_list.item(row)
        if item is None:
            return
        kind, item_id = item.data(Qt.ItemDataRole.UserRole)
        label_name = item.text().split(" · ", 1)[0].split(" (", 1)[0].strip()
        self._set_active_stamp({
            "mode": "spawn_item",
            "item_id": None if kind == "big" else item_id,
            "big_craftable_id": item_id if kind == "big" else None,
            "label": label_name or str(item_id),
        })

    def _emit_vanilla_item(self) -> None:
        item = self.vanilla_item_list.currentItem()
        if item is None:
            return
        kind, item_id = item.data(Qt.ItemDataRole.UserRole)
        if kind == "big":
            action = PropAction(id=str(uuid.uuid4()), mode="spawn_item", big_craftable_id=item_id)
        else:
            action = PropAction(id=str(uuid.uuid4()), mode="spawn_item", item_id=item_id)
        self.load_prop_action(action, emit_stamp=True)
        self.actionSelected.emit(action)

    def _set_depth(self, depth: str) -> None:
        self._selected_depth = cast(DepthLayer, depth if depth in ("behind", "y_sort", "front") else "y_sort")
        for key, btn in self.depth_buttons.items():
            btn.setChecked(key == self._selected_depth)
        self._on_custom_prop_controls_changed()

    def _on_drift_toggled(self, drifting: bool) -> None:
        self.stationary_removal_widget.setVisible(not drifting)
        self.drift_controls_widget.setVisible(drifting)
        self._on_custom_prop_controls_changed()

    def _emit_clear_all_fx(self) -> None:
        self.clearAllFxRequested.emit()
        action = PropAction(id=str(uuid.uuid4()), mode="remove_prop", clear_all=True)
        self.load_prop_action(action)
        self.actionSelected.emit(action)

    def _format_prop_row(self, prop: PropAsset) -> str:
        badge = " [Needs Art]" if prop.placeholder else ""
        anim = f"{prop.frame_count}f" if prop.frame_count > 1 else "still"
        scale_tag = f" {prop.scale}×" if prop.scale != 1 else ""
        return f"{prop.name or prop.slug} ({prop.frame_width}×{prop.frame_height}, {anim}{scale_tag}){badge}"

    def _update_custom_prop_row_text(self, prop: PropAsset) -> None:
        for i in range(self.custom_props_list.count()):
            item = self.custom_props_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == prop.id:
                item.setText(self._format_prop_row(prop))
                return

    def _refresh_custom_props(self) -> None:
        prev_item = self.custom_props_list.currentItem()
        prev_id = prev_item.data(Qt.ItemDataRole.UserRole) if prev_item is not None else None
        blocked = self.custom_props_list.blockSignals(True)
        try:
            self.custom_props_list.clear()
            for prop in self._assets.props:
                item = QListWidgetItem(self._format_prop_row(prop))
                item.setData(Qt.ItemDataRole.UserRole, prop.id)
                self.custom_props_list.addItem(item)
            if prev_id is not None:
                self._select_list_data(self.custom_props_list, prev_id)
            elif self.custom_props_list.count() > 0:
                self.custom_props_list.setCurrentRow(0)
        finally:
            self.custom_props_list.blockSignals(blocked)

    def _on_custom_prop_selected(self, row: int) -> None:
        if self._loading or self._syncing:
            return
        item = self.custom_props_list.item(row)
        if item is None:
            return
        prop = self._assets.get_prop(item.data(Qt.ItemDataRole.UserRole))
        if prop is None:
            return
        prev_loading = self._loading
        self._loading = True
        try:
            self.prop_scale_spin.setValue(max(1, min(4, int(prop.scale))))
            self.drift_loops_spin.setValue(max(1, min(999, int(prop.loops))))
            self._selected_depth = prop.default_depth
            for key, btn in self.depth_buttons.items():
                btn.setChecked(key == self._selected_depth)
        finally:
            self._loading = prev_loading
        self._set_active_stamp({
            "mode": "spawn_prop",
            "prop_asset_id": prop.id,
            "depth_mode": self._selected_depth,
            "flip": self.prop_flip_check.isChecked(),
            "label": prop.name or prop.slug,
        })
        if self._loaded_action is not None and self._loaded_action.mode == "spawn_prop":
            self._on_loaded_action_edited()

    def _open_new_prop_dialog(self) -> None:
        dlg = CreatePropAssetDialog(project_root=self._project_root, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            asset, payload = dlg.result_asset()
            if asset is not None:
                self._assets = EventAssetPack(
                    clips=self._assets.clips,
                    outfits=self._assets.outfits,
                    props=(*self._assets.props, asset),
                    temp_actors=self._assets.temp_actors,
                    cutscene_maps=self._assets.cutscene_maps,
                    sprite_row_labels=dict(self._assets.sprite_row_labels),
                )
                self._refresh_custom_props()
                self._select_list_data(self.custom_props_list, asset.id)
                self.propAssetCreated.emit(asset, payload)

    def _emit_custom_prop(self) -> None:
        item = self.custom_props_list.currentItem()
        if item is None:
            return
        prop_id = item.data(Qt.ItemDataRole.UserRole)
        action = self.build_custom_prop_action(prop_id)
        self.load_prop_action(action, emit_stamp=True)
        self.actionSelected.emit(action)

    def _sync_creature_fields(self, row: int) -> TempActorSheet | None:
        item = self.creatures_list.item(row)
        if item is None:
            self.creature_display_name.setText("")
            self.creature_portrait_label.setText("No portrait attached")
            return None
        ta = self._assets.get_temp_actor(item.data(Qt.ItemDataRole.UserRole))
        if ta is None:
            return None
        self.creature_display_name.setText(ta.display_name or ta.name)
        self.creature_portrait_label.setText("Portrait attached" if ta.portrait_ref else "No portrait (uses narration box)")
        return ta

    def _refresh_creatures_list(self) -> None:
        prev_item = self.creatures_list.currentItem()
        prev_id = prev_item.data(Qt.ItemDataRole.UserRole) if prev_item is not None else None
        blocked = self.creatures_list.blockSignals(True)
        try:
            self.creatures_list.clear()
            for ta in self._assets.temp_actors:
                badge = " [Needs Art]" if ta.placeholder else ""
                disp = f" · “{ta.display_name}”" if ta.display_name else ""
                item = QListWidgetItem(f"{ta.name or ta.slug}{disp} ({ta.frame_width}×{ta.frame_height}){badge}")
                item.setData(Qt.ItemDataRole.UserRole, ta.id)
                self.creatures_list.addItem(item)
            if prev_id is not None:
                self._select_list_data(self.creatures_list, prev_id)
            elif self.creatures_list.count() > 0:
                self.creatures_list.setCurrentRow(0)
        finally:
            self.creatures_list.blockSignals(blocked)
        self._sync_creature_fields(self.creatures_list.currentRow())

    def _on_creature_selected(self, row: int) -> None:
        ta = self._sync_creature_fields(row)
        if ta is None:
            return
        if not self._loading and not self._syncing:
            self._set_active_stamp({
                "mode": "spawn_temp_actor",
                "temp_actor_id": ta.id,
                "instance_name": ta.slug,
                "label": ta.display_name or ta.name or ta.slug,
            })

    def _pick_selected_creature_portrait(self) -> None:
        item = self.creatures_list.currentItem()
        if item is None:
            return
        ta = self._assets.get_temp_actor(item.data(Qt.ItemDataRole.UserRole))
        if ta is None:
            return
        filename, _ = QFileDialog.getOpenFileName(self, "Choose Portrait PNG", "", "PNG images (*.png)")
        if not filename:
            return
        try:
            img = open_png(Path(filename).read_bytes())
            payload = encode_png(img)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not load portrait PNG", str(exc))
            return
        portrait_rel = f"event_assets/actors/{ta.slug}_portrait.png"
        if self._project_root is not None:
            ptarget = self._project_root / portrait_rel
            ptarget.parent.mkdir(parents=True, exist_ok=True)
            ptarget.write_bytes(payload)
        updated = TempActorSheet(
            id=ta.id,
            slug=ta.slug,
            name=ta.name,
            display_name=self.creature_display_name.text().strip() or ta.display_name,
            actor_subtype=ta.actor_subtype,
            frame_width=ta.frame_width,
            frame_height=ta.frame_height,
            is_breather=ta.is_breather,
            sprite_ref=ta.sprite_ref,
            portrait_ref=portrait_rel,
            placeholder=ta.placeholder,
            placeholder_description=ta.placeholder_description,
            vanilla_texture=ta.vanilla_texture,
        )
        self._assets = EventAssetPack(
            clips=self._assets.clips,
            outfits=self._assets.outfits,
            props=self._assets.props,
            temp_actors=tuple(updated if x.id == ta.id else x for x in self._assets.temp_actors),
            cutscene_maps=self._assets.cutscene_maps,
            sprite_row_labels=dict(self._assets.sprite_row_labels),
        )
        self.creature_portrait_label.setText(f"Portrait attached: {Path(filename).name}")
        self.tempActorCreated.emit(updated, b"", payload)

    def _open_new_creature_dialog(self) -> None:
        dlg = CreateTempActorDialog(project_root=self._project_root, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            ta, sprite_bytes, portrait_bytes = dlg.result_actor()
            if ta is not None:
                self._assets = EventAssetPack(
                    clips=self._assets.clips,
                    outfits=self._assets.outfits,
                    props=self._assets.props,
                    temp_actors=(*self._assets.temp_actors, ta),
                    cutscene_maps=self._assets.cutscene_maps,
                    sprite_row_labels=dict(self._assets.sprite_row_labels),
                )
                self._refresh_creatures_list()
                self.tempActorCreated.emit(ta, sprite_bytes, portrait_bytes)

    def _emit_vanilla_creature(self, slug: str, display_name: str, subtype: str, fw: int, fh: int) -> None:
        existing = self._assets.get_temp_actor(slug)
        if existing is None:
            existing = TempActorSheet(
                id=str(uuid.uuid4()),
                slug=slug,
                name=display_name,
                display_name=display_name,
                actor_subtype=cast(TempActorSubtype, subtype),
                frame_width=fw,
                frame_height=fh,
                vanilla_texture=True,
            )
            self._assets = EventAssetPack(
                clips=self._assets.clips,
                outfits=self._assets.outfits,
                props=self._assets.props,
                temp_actors=(*self._assets.temp_actors, existing),
                cutscene_maps=self._assets.cutscene_maps,
                sprite_row_labels=dict(self._assets.sprite_row_labels),
            )
            self._refresh_creatures_list()
            self.tempActorCreated.emit(existing, b"", None)
        action = PropAction(
            id=str(uuid.uuid4()),
            mode="spawn_temp_actor",
            temp_actor_id=existing.id,
            instance_name=existing.slug,
        )
        self.load_prop_action(action, emit_stamp=True)
        self.actionSelected.emit(action)

    def _emit_selected_creature(self) -> None:
        item = self.creatures_list.currentItem()
        if item is None:
            return
        ta_id = item.data(Qt.ItemDataRole.UserRole)
        ta = self._assets.get_temp_actor(ta_id)
        if ta is None:
            return
        action = PropAction(
            id=str(uuid.uuid4()),
            mode="spawn_temp_actor",
            temp_actor_id=ta.id,
            instance_name=ta.slug,
        )
        self.load_prop_action(action, emit_stamp=True)
        self.actionSelected.emit(action)


class PropFxPickerDialog(QDialog):
    """Modal picker wrapping PropFxPicker for Step 2 starting props, FX, and creatures."""

    def __init__(
        self,
        *,
        assets: EventAssetPack | None = None,
        project_root: Path | str | None = None,
        game_root: Path | str | None = None,
        actor: str = "$npc",
        initial_tab: int = 1,
        title: str = "Place Starting Prop or Effect — MEETC#TE",
        parent=None,
    ):
        super().__init__(parent)
        self._selected_action: PropAction | ActorFx | MoodAudioAction | None = None
        self._selected_stamp: dict[str, Any] = {}
        self._created_props: list[tuple[PropAsset, bytes]] = []
        self._created_temp_actors: list[tuple[TempActorSheet, bytes, bytes | None]] = []

        self.setWindowTitle(title)
        self.setMinimumSize(460, 560)
        self.resize(500, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        root.addWidget(
            label(
                "Pick a Stardew item, lantern glow, custom prop, or creature to place in this scene.",
                "muted",
                True,
            )
        )

        self.picker = PropFxPicker(self)
        self.picker.set_actor(actor)
        self.picker.set_assets(assets or EventAssetPack(), project_root=project_root, game_root=game_root)
        if 0 <= initial_tab < self.picker.tabs.count():
            self.picker.tabs.setCurrentIndex(initial_tab)
        self.picker.actionSelected.connect(self._on_action_selected)
        self.picker.activeStampChanged.connect(self._on_stamp_changed)
        self.picker.propAssetCreated.connect(lambda asset, data: self._created_props.append((asset, data)))
        self.picker.tempActorCreated.connect(
            lambda ta, sp, pt: self._created_temp_actors.append((ta, sp, pt if isinstance(pt, bytes) else None))
        )
        root.addWidget(self.picker, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.selection_hint = label("Choose an item or effect, then click Place selected.", "hint", True)
        footer.addWidget(self.selection_hint, 1)
        self.cancel_btn = button("Cancel", self.reject)
        footer.addWidget(self.cancel_btn)
        self.accept_btn = button("Place selected", self._on_place_selected, "primary")
        self.accept_btn.setAccessibleName("Place selected prop or effect")
        footer.addWidget(self.accept_btn)
        root.addLayout(footer)

    def _on_action_selected(self, action: Any) -> None:
        self._selected_action = action
        self._selected_stamp = self.picker.active_stamp_payload()
        lbl = self._selected_stamp.get("label") or getattr(action, "preset", "") or "Selected"
        self.selection_hint.setText(f"Ready to place: {lbl}")

    def _on_stamp_changed(self, stamp: dict[str, Any]) -> None:
        self._selected_stamp = dict(stamp) if isinstance(stamp, dict) else {}
        lbl = self._selected_stamp.get("label")
        if lbl:
            self.selection_hint.setText(f"Selected: {lbl}")

    def _on_place_selected(self) -> None:
        if self._selected_action is None:
            tab_idx = self.picker.tabs.currentIndex()
            if tab_idx == 1:
                if self.picker.custom_props_list.hasFocus() and self.picker.custom_props_list.currentItem() is not None:
                    self._selected_action = self.picker.build_custom_prop_action()
                elif self.picker.vanilla_item_list.currentItem() is not None:
                    kind, item_id = self.picker.vanilla_item_list.currentItem().data(Qt.ItemDataRole.UserRole)
                    self._selected_action = PropAction(
                        id=str(uuid.uuid4()),
                        mode="spawn_item",
                        item_id=None if kind == "big" else item_id,
                        big_craftable_id=item_id if kind == "big" else None,
                    )
                elif self.picker.custom_props_list.currentItem() is not None:
                    self._selected_action = self.picker.build_custom_prop_action()
            elif tab_idx == 2 and self.picker.creatures_list.currentItem() is not None:
                ta_id = self.picker.creatures_list.currentItem().data(Qt.ItemDataRole.UserRole)
                ta = self.picker.assets().get_temp_actor(ta_id)
                if ta is not None:
                    self._selected_action = PropAction(
                        id=str(uuid.uuid4()),
                        mode="spawn_temp_actor",
                        temp_actor_id=ta.id,
                        instance_name=ta.slug,
                    )
            else:
                self._selected_action = PropAction(
                    id=str(uuid.uuid4()),
                    mode="fx_preset",
                    preset="lantern_glow",
                    light_radius=self.picker.lantern_radius_spin.value(),
                )
        self._selected_stamp = self.picker.active_stamp_payload()
        self.accept()

    def selected_action(self) -> PropAction | ActorFx | MoodAudioAction | None:
        return self._selected_action

    def selected_stamp(self) -> dict[str, Any]:
        return dict(self._selected_stamp)

    def assets(self) -> EventAssetPack:
        return self.picker.assets()

    def created_prop_assets(self) -> list[tuple[PropAsset, bytes]]:
        return list(self._created_props)

    def created_temp_actors(self) -> list[tuple[TempActorSheet, bytes, bytes | None]]:
        return list(self._created_temp_actors)

    def result_initial_prop(self, *, x: float = 0.0, y: float = 0.0) -> InitialPropPlacement | None:
        """Convert the chosen PropAction into a Step 2 InitialPropPlacement."""
        act = self._selected_action
        if not isinstance(act, PropAction):
            return None
        iid = act.instance_id or f"prop_{uuid.uuid4().hex[:6]}"
        if act.mode == "fx_preset" and act.preset == "lantern_glow":
            return InitialPropPlacement(instance_id=iid, lantern_radius=max(1, int(act.light_radius or 4)), x=x, y=y)
        if act.mode == "spawn_item":
            return InitialPropPlacement(
                instance_id=iid,
                item_id=act.item_id,
                big_craftable_id=act.big_craftable_id,
                x=x,
                y=y,
            )
        if act.mode == "spawn_prop" and act.prop_asset_id:
            return InitialPropPlacement(
                instance_id=iid,
                prop_asset_id=act.prop_asset_id,
                depth_mode=act.depth_mode,
                flip=act.flip,
                x=x,
                y=y,
            )
        return None
