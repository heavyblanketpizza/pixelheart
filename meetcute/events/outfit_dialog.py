"""Event Outfit creation & editing dialog for Heart Events Studio.

Solves B5 completely: lets writers paint an event-only overworld outfit directly
on top of their character's existing base sprite (never a blank 64x128 void!),
import an existing PNG, optionally paint or import a matching dialogue portrait
(`EventOutfit.portrait_ref`), or hand off to AI artwork generation.
"""
from __future__ import annotations

from collections.abc import Sequence
import io
from pathlib import Path
import re
import uuid

from PIL import Image
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QSizePolicy,
    QVBoxLayout,
)

from meetcute_core.artwork import MAX_ARTWORK_BYTES
from meetcute_core.event_assets import EventOutfit, resolve_event_asset_path
from meetcute_core.pixel_document import PixelDocument
from meetcute_core.pixel_layers import blank_painting, mclayers_path, open_painting, save_layers
from meetcute_core.pixel_sheets import SheetError, encode_png, open_png
from meetcute_core.scene_preview import crop_sprite_frame_index
from ..pixel_painter import PixelPainterDialog
from ..schedule_time import install_wheel_guard
from ..skin import COLORS
from ..widgets import button, label
from .icons import event_icon, event_icon_pixmap

__all__ = ["CreateEventOutfitDialog"]


def _slugify(text: str, fallback: str = "event_outfit") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", (text or "").strip()).strip("_").lower()
    if not cleaned:
        return fallback
    if not cleaned[0].isalpha():
        cleaned = f"o_{cleaned}"
    return cleaned[:48]


def _default_suffix(name: str) -> str:
    cleaned = "".join(ch for ch in (name or "").title() if ch.isalnum() or ch == "_")
    cleaned = cleaned.strip("_")[:32]
    return cleaned or "EventOutfit"


def _sanitize_suffix(raw: str, fallback_name: str = "") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "", (raw or "").strip())[:40]
    return cleaned or _default_suffix(fallback_name)


def _pil_to_pixmap(image: Image.Image | None) -> QPixmap:
    if image is None:
        return QPixmap()
    rgba = image.convert("RGBA")
    raw = rgba.tobytes("raw", "RGBA")
    qimg = QImage(raw, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888).copy()
    return QPixmap.fromImage(qimg)


def _load_pil_from_bytes(payload: bytes | None) -> Image.Image | None:
    if not payload:
        return None
    try:
        with Image.open(io.BytesIO(payload)) as img:
            return img.convert("RGBA")
    except (OSError, ValueError):
        return None


def _load_pil_from_path(path: Path | str | None) -> Image.Image | None:
    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    try:
        with Image.open(p) as img:
            return img.convert("RGBA")
    except (OSError, ValueError):
        return None


def _sprite_idle_preview(image: Image.Image | None) -> QPixmap:
    if image is None or image.width < 4 or image.height < 8:
        return QPixmap()
    fw = image.width // 4 if (image.width >= 64 and image.width % 4 == 0) else max(1, image.width // 4)
    fh = fw * 2 if image.height >= fw * 2 else image.height
    cropped = crop_sprite_frame_index(image, 0, frame_w=fw, frame_h=fh)
    return _pil_to_pixmap(cropped if cropped is not None else image)


def _portrait_neutral_preview(image: Image.Image | None) -> QPixmap:
    if image is None or image.width < 2 or image.height < 2:
        return QPixmap()
    size = image.width // 2 if image.width >= 2 else image.width
    if size <= 0 or image.height < size:
        return _pil_to_pixmap(image)
    return _pil_to_pixmap(image.crop((0, 0, size, size)))


def _sprite_frame_size(image: Image.Image) -> tuple[int, int]:
    if image.width >= 64 and image.width % 4 == 0:
        fw = image.width // 4
        fh = fw * 2
        if image.height >= fh and image.height % fh == 0:
            return (fw, fh)
    return (16, 32)


def _portrait_frame_size(image: Image.Image) -> tuple[int, int]:
    if image.width >= 128 and image.width % 2 == 0:
        side = image.width // 2
        if image.height >= side and image.height % side == 0:
            return (side, side)
    return (64, 64)


class CreateEventOutfitDialog(QDialog):
    """Create or edit an event-only overworld outfit + optional matching dialogue portrait."""

    generateWithAiRequested = Signal(str, str)

    def __init__(
        self,
        *,
        actor_id: str = "$npc",
        actor_name: str = "Character",
        actor_choices: Sequence[tuple[str, str]] | None = None,
        existing_outfit: EventOutfit | None = None,
        base_sprite_image: Image.Image | None = None,
        base_sprite_path: Path | str | None = None,
        base_portrait_image: Image.Image | None = None,
        base_portrait_path: Path | str | None = None,
        existing_sprite_bytes: bytes | None = None,
        existing_portrait_bytes: bytes | None = None,
        project_root: Path | str | None = None,
        art_brief: str = "",
        artwork_ai_enabled: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self._actor_id = (existing_outfit.actor_id if existing_outfit else actor_id) or "$npc"
        self._actor_name = (actor_name or "Character").strip() or "Character"
        self._actor_choices = list(actor_choices) if actor_choices else [(self._actor_name, self._actor_id)]
        self._existing_outfit = existing_outfit
        self._outfit_id = existing_outfit.id if existing_outfit else f"outfit_{uuid.uuid4().hex[:6]}"
        self._project_root = Path(project_root) if project_root else None
        self._artwork_ai_enabled = bool(artwork_ai_enabled)
        self._art_brief = (
            (art_brief or "").strip()
            or (existing_outfit.placeholder_description.strip() if existing_outfit else "")
        )
        self._suffix_touched = bool(existing_outfit and existing_outfit.suffix)

        self._base_sprite_path = Path(base_sprite_path) if base_sprite_path else None
        self._base_portrait_path = Path(base_portrait_path) if base_portrait_path else None
        self._base_sprite_image = (
            base_sprite_image.convert("RGBA")
            if base_sprite_image is not None
            else _load_pil_from_path(self._base_sprite_path)
        )
        self._base_portrait_image = (
            base_portrait_image.convert("RGBA")
            if base_portrait_image is not None
            else _load_pil_from_path(self._base_portrait_path)
        )

        self._sprite_png_bytes: bytes | None = existing_sprite_bytes
        self._portrait_png_bytes: bytes | None = existing_portrait_bytes
        if self._sprite_png_bytes is None and existing_outfit and existing_outfit.sprite_ref and self._project_root:
            resolved = resolve_event_asset_path(existing_outfit.sprite_ref, self._project_root)
            if resolved is not None and resolved.is_file():
                try:
                    self._sprite_png_bytes = resolved.read_bytes()
                except OSError:
                    self._sprite_png_bytes = None
        if self._portrait_png_bytes is None and existing_outfit and existing_outfit.portrait_ref and self._project_root:
            resolved = resolve_event_asset_path(existing_outfit.portrait_ref, self._project_root)
            if resolved is not None and resolved.is_file():
                try:
                    self._portrait_png_bytes = resolved.read_bytes()
                except OSError:
                    self._portrait_png_bytes = None

        self._result_outfit: EventOutfit | None = None

        verb = "Edit" if existing_outfit else "Create"
        self.setWindowTitle(f"{verb} Event Outfit — {self._actor_name}")
        self.setMinimumSize(700, 560)
        self.resize(740, 600)
        self._build_ui()
        self._refresh_previews()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        self.art_brief_banner = QFrame()
        self.art_brief_banner.setObjectName("artBriefBanner")
        self.art_brief_banner.setStyleSheet(
            f"QFrame#artBriefBanner {{ background: {COLORS['gold_soft']}; "
            f"border: 1px solid {COLORS['gold']}; border-radius: 6px; }}"
            "QFrame#artBriefBanner QLabel { background: transparent; }"
        )
        brief_lay = QHBoxLayout(self.art_brief_banner)
        brief_lay.setContentsMargins(10, 6, 10, 6)
        brief_lay.setSpacing(6)
        brief_icon = QLabel()
        brief_icon.setFixedSize(14, 14)
        brief_icon.setPixmap(event_icon_pixmap("sparkle", 14, tone="warning"))
        brief_lay.addWidget(brief_icon)
        self.art_brief_label = label("", "fieldLabel", True)
        self.art_brief_label.setStyleSheet(f"color: {COLORS['text']}; font-size: 12px;")
        self.art_brief_label.setAccessibleName("AI Art Brief")
        brief_lay.addWidget(self.art_brief_label, 1)
        root.addWidget(self.art_brief_banner)
        self.set_art_brief(self._art_brief)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(8)
        meta_row.addWidget(label("Outfit name:", "fieldLabel"))
        self.name_edit = QLineEdit(self._existing_outfit.name if self._existing_outfit else "")
        self.name_edit.setPlaceholderText("e.g. Starlit Gala Coat")
        self.name_edit.setMinimumWidth(170)
        self.name_edit.setAccessibleName("Event outfit name")
        self.name_edit.textChanged.connect(self._on_name_changed)
        meta_row.addWidget(self.name_edit, 2)

        meta_row.addWidget(label("Suffix:", "muted"))
        self.suffix_edit = QLineEdit(self._existing_outfit.suffix if self._existing_outfit else "")
        self.suffix_edit.setPlaceholderText("e.g. Gala")
        self.suffix_edit.setMinimumWidth(150)
        self.suffix_edit.setMaximumWidth(200)
        self.suffix_edit.setAccessibleName("Event outfit file suffix")
        self.suffix_edit.setToolTip("Used in Characters/<NPC>_<suffix> when exporting to Stardew Valley.")
        self.suffix_edit.textEdited.connect(self._on_suffix_edited)
        meta_row.addWidget(self.suffix_edit, 1)

        meta_row.addWidget(label("Character:", "muted"))
        self.actor_combo = QComboBox()
        self.actor_combo.setAccessibleName("Character wearing this outfit")
        self.actor_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.actor_combo.setMinimumContentsLength(8)
        self.actor_combo.setMinimumWidth(110)
        for display_name, aid in self._actor_choices:
            self.actor_combo.addItem(display_name, aid)
        idx = self.actor_combo.findData(self._actor_id)
        if idx < 0:
            self.actor_combo.addItem(self._actor_name, self._actor_id)
            idx = self.actor_combo.count() - 1
        self.actor_combo.setCurrentIndex(idx)
        install_wheel_guard(self.actor_combo)
        self.actor_combo.currentIndexChanged.connect(self._on_actor_changed)
        meta_row.addWidget(self.actor_combo, 1)
        root.addLayout(meta_row)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)
        cards_row.addWidget(self._build_sprite_card(), 1)
        cards_row.addWidget(self._build_portrait_card(), 1)
        root.addLayout(cards_row, 1)

        self.apply_portrait_check = QCheckBox(
            "Automatically swap dialogue portrait when wearing this outfit"
        )
        self.apply_portrait_check.setChecked(True)
        self.apply_portrait_check.setAccessibleName("Automatically swap dialogue portrait with outfit")
        root.addWidget(self.apply_portrait_check)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.asset_path_hint = label("", "hint", True)
        footer.addWidget(self.asset_path_hint, 1)

        self.cancel_btn = button("Cancel", self.reject)
        footer.addWidget(self.cancel_btn)
        self.save_btn = button("Save outfit", self._on_save, "primary")
        self.save_btn.setAccessibleName("Save event outfit")
        footer.addWidget(self.save_btn)
        root.addLayout(footer)

        self._update_asset_path_hint()

    def _build_sprite_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("panel")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 10, 12, 12)
        lay.setSpacing(8)

        lay.addWidget(label("OVERWORLD SPRITE", "eyebrow"))
        self.sprite_subtitle = label("Characters/<NPC>_<suffix>", "hint", True)
        lay.addWidget(self.sprite_subtitle)

        self.sprite_preview_box = QFrame()
        self.sprite_preview_box.setObjectName("statTile")
        self.sprite_preview_box.setFixedHeight(104)
        self.sprite_preview_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        pv_lay = QVBoxLayout(self.sprite_preview_box)
        pv_lay.setContentsMargins(6, 6, 6, 6)
        self.sprite_preview_label = QLabel()
        self.sprite_preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sprite_preview_label.setFixedHeight(88)
        self.sprite_preview_label.setAccessibleName("Event outfit sprite preview")
        pv_lay.addWidget(self.sprite_preview_label, 1)
        lay.addWidget(self.sprite_preview_box)

        self.sprite_status_label = label("", "hint", True)
        self.sprite_status_label.setMinimumHeight(34)
        self.sprite_status_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.sprite_status_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        lay.addWidget(self.sprite_status_label)

        self.paint_sprite_btn = button(
            f"Paint from {self._actor_name}'s sprite…",
            self._paint_sprite,
            "primary",
        )
        self.paint_sprite_btn.setIcon(event_icon("palette", 14, tone="light"))
        self.paint_sprite_btn.setIconSize(QSize(14, 14))
        self.paint_sprite_btn.setAccessibleName("Paint outfit from character base sprite")
        lay.addWidget(self.paint_sprite_btn)

        self.import_sprite_btn = button("Import Sprite PNG…", self._import_sprite_png)
        self.import_sprite_btn.setIcon(event_icon("folder", 14))
        self.import_sprite_btn.setIconSize(QSize(14, 14))
        self.import_sprite_btn.setAccessibleName("Import outfit sprite PNG")
        lay.addWidget(self.import_sprite_btn)

        self.generate_sprite_btn = button("Generate with AI", self._request_ai_sprite)
        self.generate_sprite_btn.setIcon(event_icon("sparkle", 14))
        self.generate_sprite_btn.setIconSize(QSize(14, 14))
        self.generate_sprite_btn.setAccessibleName("Generate outfit sprite with AI")
        self.generate_sprite_btn.setVisible(self._artwork_ai_enabled)
        lay.addWidget(self.generate_sprite_btn)

        lay.addStretch()
        return card

    def _build_portrait_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("panel")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 10, 12, 12)
        lay.setSpacing(8)

        lay.addWidget(label("MATCHING EVENT PORTRAIT (OPTIONAL)", "eyebrow"))
        self.portrait_subtitle = label("Portraits/<NPC>_<suffix>", "hint", True)
        lay.addWidget(self.portrait_subtitle)

        self.portrait_preview_box = QFrame()
        self.portrait_preview_box.setObjectName("statTile")
        self.portrait_preview_box.setFixedHeight(104)
        self.portrait_preview_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        pv_lay = QVBoxLayout(self.portrait_preview_box)
        pv_lay.setContentsMargins(6, 6, 6, 6)
        self.portrait_preview_label = QLabel()
        self.portrait_preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.portrait_preview_label.setFixedHeight(88)
        self.portrait_preview_label.setAccessibleName("Event outfit portrait preview")
        pv_lay.addWidget(self.portrait_preview_label, 1)
        lay.addWidget(self.portrait_preview_box)

        self.portrait_status_label = label("", "hint", True)
        self.portrait_status_label.setMinimumHeight(34)
        self.portrait_status_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.portrait_status_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        lay.addWidget(self.portrait_status_label)

        self.paint_portrait_btn = button(
            f"Paint from {self._actor_name}'s portrait…",
            self._paint_portrait,
        )
        self.paint_portrait_btn.setIcon(event_icon("palette", 14))
        self.paint_portrait_btn.setIconSize(QSize(14, 14))
        self.paint_portrait_btn.setAccessibleName("Paint outfit portrait from character base portrait")
        lay.addWidget(self.paint_portrait_btn)

        self.import_portrait_btn = button("Import Portrait PNG…", self._import_portrait_png)
        self.import_portrait_btn.setIcon(event_icon("folder", 14))
        self.import_portrait_btn.setIconSize(QSize(14, 14))
        self.import_portrait_btn.setAccessibleName("Import outfit portrait PNG")
        lay.addWidget(self.import_portrait_btn)

        ai_clear_row = QHBoxLayout()
        ai_clear_row.setSpacing(6)
        self.generate_portrait_btn = button("Generate with AI", self._request_ai_portrait)
        self.generate_portrait_btn.setIcon(event_icon("sparkle", 14))
        self.generate_portrait_btn.setIconSize(QSize(14, 14))
        self.generate_portrait_btn.setAccessibleName("Generate outfit portrait with AI")
        self.generate_portrait_btn.setVisible(self._artwork_ai_enabled)
        ai_clear_row.addWidget(self.generate_portrait_btn, 1)

        self.clear_portrait_btn = button("Clear portrait", self._clear_portrait, "quiet")
        self.clear_portrait_btn.setAccessibleName("Clear matching event portrait")
        ai_clear_row.addWidget(self.clear_portrait_btn)
        lay.addLayout(ai_clear_row)

        lay.addStretch()
        return card

    def set_art_brief(self, text: str) -> None:
        cleaned = (text or "").strip()
        self._art_brief = cleaned
        self.art_brief_label.setText(f"AI Art Brief: {cleaned}" if cleaned else "")
        self.art_brief_banner.setVisible(bool(cleaned))

    def art_brief(self) -> str:
        return self._art_brief

    def set_sprite_png(self, png_bytes: bytes | None) -> None:
        self._sprite_png_bytes = png_bytes
        self._refresh_previews()

    def set_portrait_png(self, png_bytes: bytes | None) -> None:
        self._portrait_png_bytes = png_bytes
        self._refresh_previews()

    def sprite_png_bytes(self) -> bytes | None:
        return self._sprite_png_bytes

    def portrait_png_bytes(self) -> bytes | None:
        return self._portrait_png_bytes

    def apply_portrait_enabled(self) -> bool:
        return self.apply_portrait_check.isChecked() and self._portrait_png_bytes is not None

    def clone_base_sprite_document(self) -> PixelDocument:
        """Build a PixelDocument preloaded with the current outfit sprite or cloned from the NPC base sprite."""
        if self._sprite_png_bytes is not None:
            doc, _restored = open_painting(self._sprite_png_bytes, "sprite", project_root=self._project_root)
            return doc
        if self._base_sprite_path is not None and self._base_sprite_path.is_file():
            try:
                raw = self._base_sprite_path.read_bytes()
                doc, _restored = open_painting(raw, "sprite", project_root=self._project_root)
                return doc
            except (OSError, ValueError):
                pass
        if self._base_sprite_image is not None:
            fw, fh = _sprite_frame_size(self._base_sprite_image)
            return PixelDocument.from_image(
                self._base_sprite_image.copy(),
                frame=(fw, fh),
                name=f"{self._actor_name} sprite",
            )
        return blank_painting("sprite", 64, 128)

    def clone_base_portrait_document(self) -> PixelDocument:
        """Build a PixelDocument preloaded with the outfit portrait or cloned from the NPC base portrait."""
        if self._portrait_png_bytes is not None:
            doc, _restored = open_painting(self._portrait_png_bytes, "portrait", project_root=self._project_root)
            return doc
        if self._base_portrait_path is not None and self._base_portrait_path.is_file():
            try:
                raw = self._base_portrait_path.read_bytes()
                doc, _restored = open_painting(raw, "portrait", project_root=self._project_root)
                return doc
            except (OSError, ValueError):
                pass
        if self._base_portrait_image is not None:
            fw, fh = _portrait_frame_size(self._base_portrait_image)
            return PixelDocument.from_image(
                self._base_portrait_image.copy(),
                frame=(fw, fh),
                name=f"{self._actor_name} portrait",
            )
        return blank_painting("portrait", 128, 192)

    def build_outfit(self) -> EventOutfit:
        name = self.name_edit.text().strip() or "Event Outfit"
        suffix = _sanitize_suffix(self.suffix_edit.text(), name)
        actor_id = str(self.actor_combo.currentData() or self._actor_id or "$npc")
        slug = _slugify(f"{self._outfit_id}_{suffix}", self._outfit_id)
        existing_sprite_ref = (
            self._existing_outfit.sprite_ref
            if (self._existing_outfit and isinstance(self._existing_outfit.sprite_ref, str))
            else None
        )
        existing_portrait_ref = (
            self._existing_outfit.portrait_ref
            if (self._existing_outfit and isinstance(self._existing_outfit.portrait_ref, str))
            else None
        )
        sprite_ref = (
            existing_sprite_ref or f"event_assets/outfits/{slug}.png"
            if self._sprite_png_bytes is not None
            else existing_sprite_ref
        )
        portrait_ref = (
            existing_portrait_ref or f"event_assets/outfits/{slug}_portrait.png"
            if self._portrait_png_bytes is not None
            else None
        )
        placeholder = self._sprite_png_bytes is None and not bool(sprite_ref)
        return EventOutfit(
            id=self._outfit_id,
            name=name,
            actor_id=actor_id,
            suffix=suffix,
            sprite_ref=sprite_ref,
            portrait_ref=portrait_ref,
            placeholder=placeholder,
            placeholder_description=self._art_brief if placeholder else "",
        )

    def result_outfit(self) -> tuple[EventOutfit, bytes | None, bytes | None]:
        outfit = self._result_outfit or self.build_outfit()
        return outfit, self._sprite_png_bytes, self._portrait_png_bytes

    def _on_name_changed(self, text: str) -> None:
        if not self._suffix_touched:
            blocked = self.suffix_edit.blockSignals(True)
            self.suffix_edit.setText(_default_suffix(text) if text.strip() else "")
            self.suffix_edit.blockSignals(blocked)
        self._update_asset_path_hint()

    def _on_suffix_edited(self, text: str) -> None:
        self._suffix_touched = bool(text.strip())
        self._update_asset_path_hint()

    def _on_actor_changed(self, _index: int) -> None:
        self._actor_id = str(self.actor_combo.currentData() or "$npc")
        self._actor_name = self.actor_combo.currentText() or "Character"
        self.paint_sprite_btn.setText(f"Paint from {self._actor_name}'s sprite…")
        self.paint_portrait_btn.setText(f"Paint from {self._actor_name}'s portrait…")
        self._update_asset_path_hint()

    def _update_asset_path_hint(self) -> None:
        suffix = _sanitize_suffix(self.suffix_edit.text(), self.name_edit.text() or "Outfit")
        npc_label = self._actor_name.replace(" ", "") or "NPC"
        self.sprite_subtitle.setText(f"Characters/{npc_label}_{suffix}")
        self.portrait_subtitle.setText(f"Portraits/{npc_label}_{suffix}")
        self.asset_path_hint.setText(
            f"Saves as Characters/{npc_label}_{suffix} (plus optional matching portrait)."
        )

    def _refresh_previews(self) -> None:
        sprite_img = _load_pil_from_bytes(self._sprite_png_bytes)
        if sprite_img is not None:
            pix = _sprite_idle_preview(sprite_img)
            self.sprite_preview_label.setPixmap(
                pix.scaled(44, 84, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
            )
            self.sprite_preview_label.setText("")
            self.sprite_status_label.setText(f"Outfit sprite ready ({sprite_img.width}×{sprite_img.height})")
        elif self._base_sprite_image is not None:
            pix = _sprite_idle_preview(self._base_sprite_image)
            self.sprite_preview_label.setPixmap(
                pix.scaled(44, 84, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
            )
            self.sprite_preview_label.setText("")
            self.sprite_status_label.setText(f"Base sprite ready to paint over ({self._base_sprite_image.width}×{self._base_sprite_image.height})")
        else:
            self.sprite_preview_label.setPixmap(QPixmap())
            self.sprite_preview_label.setText("No sprite yet")
            self.sprite_status_label.setText("Paint or import a 64×128+ Stardew sprite sheet.")

        portrait_img = _load_pil_from_bytes(self._portrait_png_bytes)
        if portrait_img is not None:
            pix = _portrait_neutral_preview(portrait_img)
            self.portrait_preview_label.setPixmap(
                pix.scaled(84, 84, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
            )
            self.portrait_preview_label.setText("")
            self.portrait_status_label.setText(f"Event portrait attached ({portrait_img.width}×{portrait_img.height})")
            self.clear_portrait_btn.setEnabled(True)
        elif self._base_portrait_image is not None:
            pix = _portrait_neutral_preview(self._base_portrait_image)
            self.portrait_preview_label.setPixmap(
                pix.scaled(84, 84, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
            )
            self.portrait_preview_label.setText("")
            self.portrait_status_label.setText("Optional — keeps default portrait unless painted or imported.")
            self.clear_portrait_btn.setEnabled(False)
        else:
            self.portrait_preview_label.setPixmap(QPixmap())
            self.portrait_preview_label.setText("Default portrait")
            self.portrait_status_label.setText("Optional — keeps default dialogue portrait.")
            self.clear_portrait_btn.setEnabled(False)

    def _paint_sprite(self) -> None:
        doc = self.clone_base_sprite_document()
        outfit_title = self.name_edit.text().strip() or "Event Outfit"
        dlg = PixelPainterDialog(
            doc,
            kind="sprite",
            title=f"Paint Event Outfit — {outfit_title}",
            context=f"{self._actor_name} · Cloned from base sprite" if self._base_sprite_image is not None else "64×128 sprite sheet",
            save_text="Use outfit sprite",
            max_bytes=MAX_ARTWORK_BYTES,
            art_brief=self._art_brief,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_png is not None:
            self._sprite_png_bytes = dlg.result_png
            if self._project_root is not None:
                outfit = self.build_outfit()
                if isinstance(outfit.sprite_ref, str):
                    target = self._project_root / outfit.sprite_ref
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(dlg.result_png)
                    save_layers(
                        self._project_root,
                        doc,
                        dlg.result_png,
                        metadata_path=mclayers_path(outfit.sprite_ref),
                        kind="sprite",
                    )
            self._refresh_previews()
        dlg.deleteLater()

    def _import_sprite_png(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Choose Event Outfit Sprite PNG", "", "PNG images (*.png)")
        if not filename:
            return
        try:
            img = open_png(Path(filename).read_bytes())
            self._sprite_png_bytes = encode_png(img, max_bytes=MAX_ARTWORK_BYTES)
            if not self.name_edit.text().strip():
                self.name_edit.setText(Path(filename).stem.replace("_", " ").title())
            self._refresh_previews()
        except (OSError, ValueError, SheetError) as exc:
            QMessageBox.warning(self, "Could not load sprite PNG", str(exc))

    def _paint_portrait(self) -> None:
        doc = self.clone_base_portrait_document()
        outfit_title = self.name_edit.text().strip() or "Event Outfit"
        dlg = PixelPainterDialog(
            doc,
            kind="portrait",
            title=f"Paint Event Portrait — {outfit_title}",
            context=f"{self._actor_name} · Cloned from base portrait" if self._base_portrait_image is not None else "128×192 portrait sheet",
            save_text="Use outfit portrait",
            max_bytes=MAX_ARTWORK_BYTES,
            art_brief=self._art_brief,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_png is not None:
            self._portrait_png_bytes = dlg.result_png
            if self._project_root is not None:
                outfit = self.build_outfit()
                if isinstance(outfit.portrait_ref, str):
                    target = self._project_root / outfit.portrait_ref
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(dlg.result_png)
                    save_layers(
                        self._project_root,
                        doc,
                        dlg.result_png,
                        metadata_path=mclayers_path(outfit.portrait_ref),
                        kind="portrait",
                    )
            self._refresh_previews()
        dlg.deleteLater()

    def _import_portrait_png(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Choose Event Outfit Portrait PNG", "", "PNG images (*.png)")
        if not filename:
            return
        try:
            img = open_png(Path(filename).read_bytes())
            self._portrait_png_bytes = encode_png(img, max_bytes=MAX_ARTWORK_BYTES)
            self._refresh_previews()
        except (OSError, ValueError, SheetError) as exc:
            QMessageBox.warning(self, "Could not load portrait PNG", str(exc))

    def _clear_portrait(self) -> None:
        self._portrait_png_bytes = None
        self._refresh_previews()

    def _request_ai_sprite(self) -> None:
        self.generateWithAiRequested.emit("outfit", self._outfit_id)

    def _request_ai_portrait(self) -> None:
        self.generateWithAiRequested.emit("outfit_portrait", self._outfit_id)

    def _on_save(self) -> None:
        outfit = self.build_outfit()
        if self._project_root is not None:
            if self._sprite_png_bytes is not None and isinstance(outfit.sprite_ref, str):
                target = self._project_root / outfit.sprite_ref
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(self._sprite_png_bytes)
            if self._portrait_png_bytes is not None and isinstance(outfit.portrait_ref, str):
                ptarget = self._project_root / outfit.portrait_ref
                ptarget.parent.mkdir(parents=True, exist_ok=True)
                ptarget.write_bytes(self._portrait_png_bytes)
        self._result_outfit = outfit
        self.accept()
