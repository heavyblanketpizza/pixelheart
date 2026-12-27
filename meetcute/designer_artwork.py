"""In-memory designer previews and explicit, undoable artwork imports."""
from __future__ import annotations

import hashlib
import html
import os
from pathlib import Path
import re
import tempfile
from dataclasses import replace

from PySide6.QtCore import QRect, QSignalBlocker, Qt, QUrl, Signal
from PySide6.QtGui import QImage, QPainter, QPixmap, QTextDocument
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from meetcute_core.custom_items import (
    CustomItemError,
    MAX_CUSTOM_ITEM_BYTES,
    custom_item_asset_relpath,
    parse_custom_items,
    resolve_custom_item_path,
    serialize_custom_items,
)
from meetcute_core.event_assets import (
    EventAssetError,
    parse_event_assets,
    relative_asset_path,
    resolve_event_asset_path,
    serialize_event_assets,
)
from meetcute_core.pixel_sheets import SheetError, new_sheet_size, open_png
from meetcute_core.projects import import_generated_artwork
from meetcute_designer.artwork import EVENT_ARTWORK_KINDS, HOME_SIZES, ITEM_ARTWORK_KINDS
from meetcute_designer.artwork_tool import ArtworkRequest, GeneratedArtwork
from meetcute_designer.context import build_asset_anchor, build_studio_anchor
from meetcute_designer.image_models import image_efforts, image_models
from meetcute_designer.thinking import AUTO, level_label

from .artwork_browser import _checkerboard
from .artwork_changes import confirm_changes
from .skin import COLORS
from .widgets import label


def _short_model_name(model):
    if model.startswith("gpt-image-"):
        return model.removeprefix("gpt-image-").replace("-", " ").title()
    if model.startswith("gemini-"):
        return model.removeprefix("gemini-").removesuffix("-image").replace("-", " ").title()
    return model


class ImageControls(QWidget):
    """Quick changes to the next image without interrupting the chat."""

    changed = Signal(str, str)

    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(label("Images", "muted"))
        self.model = QComboBox()
        self.model.setAccessibleName("Image generation model")
        self.model.setProperty("projectHistoryTransient", True)
        self.model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.model.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.model.setMinimumWidth(96)
        self.model.currentIndexChanged.connect(self._model_changed)
        row.addWidget(self.model, 1)
        self.effort = QComboBox()
        self.effort.setProperty("projectHistoryTransient", True)
        self.effort.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.effort.currentIndexChanged.connect(self._effort_changed)
        row.addWidget(self.effort)
        self.hide()

    def _model_changed(self):
        self.changed.emit(self.model.currentData() or "", AUTO)

    def _effort_changed(self):
        self.changed.emit(self.model.currentData() or "", self.effort.currentData() or AUTO)

    def sync(self, provider):
        name = getattr(provider, "provider_id", "")
        choices = getattr(provider, "image_options", ()) or image_models(name)
        self.setVisible(bool(choices) and hasattr(provider, "image_model"))
        if self.isHidden():
            return
        selected = provider.image_model
        with QSignalBlocker(self.model):
            self.model.clear()
            for model in dict.fromkeys((*choices, selected)):
                if model:
                    self.model.addItem(_short_model_name(model), model)
                    self.model.setItemData(self.model.count() - 1, model, Qt.ItemDataRole.ToolTipRole)
            self.model.addItem("Off", "")
            self.model.setCurrentIndex(self.model.findData(selected))
        self.model.setToolTip(f"{selected or 'Images off'} · Image requests use your chat key and may cost extra.")
        caption = "Image quality" if name == "openai" else "Image thinking"
        self.effort.setAccessibleName(caption)
        self.effort.setToolTip(f"{caption} · Auto uses the image model’s default.")
        levels = image_efforts(name, selected)
        with QSignalBlocker(self.effort):
            self.effort.clear()
            for level in levels:
                self.effort.addItem(level_label(level), level)
            self.effort.setCurrentIndex(max(0, self.effort.findData(getattr(provider, "image_effort", AUTO))))
        self.effort.setVisible(len(levels) > 1)


GENERATABLE_EVENT_ARTWORK_KINDS = frozenset({
    "outfit",
    "outfit_portrait",
    "prop",
    "temp_actor",
})

_EVENT_ART_KIND_MAP = {
    "outfit": "event_outfit_sprite",
    "outfit_portrait": "event_outfit_portrait",
    "prop": "event_prop",
    "temp_actor": "event_temp_actor",
    "event_outfit_sprite": "event_outfit_sprite",
    "event_outfit_portrait": "event_outfit_portrait",
    "event_prop": "event_prop",
    "event_temp_actor": "event_temp_actor",
}

_EVENT_ANCHOR_KIND = {
    "event_outfit_sprite": "outfit",
    "event_outfit_portrait": "outfit",
    "event_prop": "prop",
    "event_temp_actor": "temp_actor",
}

_EVENT_REVIEW_CAPTIONS = {
    "event_outfit_sprite": (
        "4×4 walking sprite sheet for this Heart Event outfit. Applying saves the PNG into "
        "event_assets/outfits/ and marks the outfit ready."
    ),
    "event_outfit_portrait": (
        "2×3 expression portrait sheet for this Heart Event outfit. Applying attaches it to the "
        "outfit and clears its placeholder once the outfit sprite is also ready."
    ),
    "event_prop": (
        "Standalone cutscene prop sprite with a transparent background. Applying saves it into "
        "event_assets/props/ and marks the prop ready."
    ),
    "event_temp_actor": (
        "4×4 directional sheet for this cameo or creature. Applying saves it into "
        "event_assets/actors/ and marks it ready."
    ),
}


def _safe_asset_slug(raw: str, fallback: str = "asset") -> str:
    cleaned = re.sub(r"[^a-z0-9_]+", "_", (raw or "").strip().lower()).strip("_")
    return cleaned[:48] or fallback


def resolve_event_asset_name(document: dict | None, request: ArtworkRequest) -> str:
    """Return the human display name of the target EventAsset, falling back safely."""
    if request.kind not in EVENT_ARTWORK_KINDS or not request.asset_id:
        return ""
    if not isinstance(document, dict):
        return request.asset_id
    try:
        pack = parse_event_assets(document.get("event_assets"))
    except EventAssetError:
        return request.asset_id
    if request.kind in ("event_outfit_sprite", "event_outfit_portrait"):
        item = pack.get_outfit(request.asset_id)
    elif request.kind == "event_prop":
        item = pack.get_prop(request.asset_id)
    else:
        item = pack.get_temp_actor(request.asset_id)
    if item is not None and item.name.strip():
        return item.name.strip()
    return request.asset_id


def build_event_artwork_prompt(
    document: dict | None,
    kind: str,
    asset_id: str,
    description: str = "",
) -> str:
    """Build an editable, self-contained AI artwork prompt tailored to character + EventAsset."""
    raw_kind = str(kind or "").strip()
    art_kind = _EVENT_ART_KIND_MAP.get(raw_kind)
    if art_kind is None:
        raise ValueError(
            f"Event asset kind {raw_kind!r} does not support AI image generation; "
            f"supported kinds: {', '.join(sorted(GENERATABLE_EVENT_ARTWORK_KINDS))}."
        )
    clean_id = str(asset_id or "").strip()
    character = document.get("character", {}) if isinstance(document, dict) else {}
    char_name = str(character.get("name") or "").strip()
    if not char_name or char_name == "New character":
        char_name = "my NPC"
    appearance_bits = [
        bit
        for bit in (
            str(character.get("occupation") or "").strip(),
            str(character.get("tagline") or "").strip(),
        )
        if bit
    ]
    bio = str(character.get("bio") or "").strip()
    if bio:
        first_sentence = bio.split("\n", 1)[0].strip()
        if len(first_sentence) > 140:
            first_sentence = first_sentence[:137].rstrip() + "…"
        if first_sentence:
            appearance_bits.append(first_sentence)
    char_context = f" ({'; '.join(appearance_bits)})" if appearance_bits else ""

    asset_name = clean_id or "event asset"
    asset_brief = str(description or "").strip()
    extra_spec = ""
    if isinstance(document, dict) and clean_id:
        try:
            pack = parse_event_assets(document.get("event_assets"))
        except EventAssetError:
            pack = None
        if pack is not None:
            if art_kind in ("event_outfit_sprite", "event_outfit_portrait"):
                outfit = pack.get_outfit(clean_id)
                if outfit is not None:
                    asset_name = outfit.name.strip() or asset_name
                    if not asset_brief:
                        asset_brief = outfit.placeholder_description.strip()
            elif art_kind == "event_prop":
                prop = pack.get_prop(clean_id)
                if prop is not None:
                    asset_name = prop.name.strip() or asset_name
                    extra_spec = f", {prop.frame_width}×{prop.frame_height} px"
                    if not asset_brief:
                        asset_brief = prop.placeholder_description.strip()
            elif art_kind == "event_temp_actor":
                actor = pack.get_temp_actor(clean_id)
                if actor is not None:
                    asset_name = actor.name.strip() or asset_name
                    extra_spec = f", {actor.actor_subtype}, {actor.frame_width}×{actor.frame_height} px 4×4 sheet"
                    if not asset_brief:
                        asset_brief = actor.placeholder_description.strip()

    if art_kind == "event_outfit_sprite":
        lead = (
            f'Generate an {art_kind} for {char_name}\'s Heart Event outfit "{asset_name}" '
            f"(asset_id: {clean_id}). Keep {char_name}'s hair, face, and cozy Stardew pixel art style consistent{char_context}."
        )
    elif art_kind == "event_outfit_portrait":
        lead = (
            f'Generate an {art_kind} for {char_name}\'s Heart Event outfit "{asset_name}" '
            f"(asset_id: {clean_id}). Match {char_name}'s features and the \"{asset_name}\" outfit across all 6 expressions{char_context}."
        )
    elif art_kind == "event_prop":
        lead = (
            f'Generate an {art_kind} for Heart Event prop "{asset_name}" '
            f"(asset_id: {clean_id}{extra_spec}) in Stardew Valley pixel art style for {char_name}'s scene."
        )
    else:
        lead = (
            f'Generate an {art_kind} for Heart Event cameo "{asset_name}" '
            f"(asset_id: {clean_id}{extra_spec}) in Stardew Valley pixel art style for {char_name}'s scene."
        )

    if asset_brief:
        return f"{lead} Visual brief: {asset_brief}"
    return f"{lead} Use crisp square pixels, a warm cozy Stardew palette, and a clear transparent background."


def resolve_custom_item_name(document: dict | None, request: ArtworkRequest) -> str:
    """Return the human display name of the target CustomItem, falling back safely."""
    if request.kind not in ITEM_ARTWORK_KINDS or not request.asset_id:
        return ""
    if not isinstance(document, dict):
        return request.asset_id
    character = document.get("character") if isinstance(document.get("character"), dict) else {}
    items = parse_custom_items(character.get("custom_items"))
    target = request.asset_id.strip()
    matched = next((it for it in items if it.id == target or it.slug == target), None)
    if matched is not None and (matched.display_name.strip() or matched.slug):
        return matched.display_name.strip() or matched.slug
    return request.asset_id


def resolve_artwork_asset_name(document: dict | None, request: ArtworkRequest) -> str:
    """Return the display name for either a Heart Event asset or custom signature item."""
    if request.kind in ITEM_ARTWORK_KINDS:
        return resolve_custom_item_name(document, request)
    if request.kind in EVENT_ARTWORK_KINDS:
        return resolve_event_asset_name(document, request)
    return ""


def build_custom_item_artwork_prompt(
    document: dict | None,
    item_id: str,
    description: str = "",
) -> str:
    """Build an editable, self-contained AI prompt for a 16×16 signature item icon."""
    clean_id = str(item_id or "").strip()
    if not clean_id:
        raise ValueError("item_id must be nonempty text.")
    character = document.get("character", {}) if isinstance(document, dict) else {}
    char_name = str(character.get("name") or "").strip()
    if not char_name or char_name == "New character":
        char_name = "my NPC"

    item_name = clean_id
    target_ref = clean_id
    item_brief = str(description or "").strip()
    item_desc = ""
    if isinstance(document, dict):
        items = parse_custom_items(character.get("custom_items"))
        matched = next((it for it in items if it.id == clean_id or it.slug == clean_id), None)
        if matched is not None:
            item_name = matched.display_name.strip() or matched.slug or item_name
            target_ref = matched.slug or matched.id
            if not item_brief:
                item_brief = matched.placeholder_description.strip()
            item_desc = matched.description.strip()

    lead = (
        f'Generate a custom_item (16×16 Stardew Valley inventory icon) for {char_name}\'s '
        f'signature item "{item_name}" (asset_id: {target_ref}).'
    )
    details = [bit for bit in (item_brief, item_desc) if bit]
    if details:
        joined = " ".join(dict.fromkeys(details))
        return (
            f"{lead} Visual brief: {joined} "
            "Keep a crisp centered 16×16 silhouette in cozy Stardew pixel art style with a clear transparent background."
        )
    return (
        f"{lead} Use crisp square pixels, a warm cozy Stardew Valley palette, "
        "a readable centered 16×16 silhouette, and a clear transparent background."
    )


def _custom_item_preview(sheet: QImage, *, enlarged: bool = False) -> QImage:
    """Render a crisp nearest-neighbor integer-scaled checkerboard preview for a 16×16 item icon."""
    sw, sh = max(1, sheet.width()), max(1, sheet.height())
    scale = 12 if enlarged else 8
    w, h = sw * scale, sh * scale
    pad = 16 if enlarged else 12
    sample = QImage(w + pad * 2, h + pad * 2, QImage.Format.Format_RGB32)
    with QPainter(sample) as painter:
        _checkerboard(painter, sample.rect())
        painter.drawImage(QRect(pad, pad, w, h), sheet)
    return sample


def _home_preview(sheet: QImage, kind: str, *, enlarged=False) -> QImage:
    """Show the actual repeated tiles or the transparent object at integer zoom."""
    width = 320 if enlarged else 192
    if kind == "residence":
        sample = QImage(64, 80, QImage.Format.Format_RGB32)
        with QPainter(sample) as painter:
            for x in range(0, 64, 16):
                painter.drawImage(x, 0, sheet, 0, 0, 16, 48)
            for x in (0, 32):
                painter.drawImage(x, 48, sheet, 16, 0, 32, 32)
        return sample.scaledToWidth(width, Qt.TransformationMode.FastTransformation)
    sample = QImage(width, width, QImage.Format.Format_RGB32)
    with QPainter(sample) as painter:
        _checkerboard(painter, sample.rect())
        painter.drawImage(sample.rect(), sheet)
    return sample


def _event_preview(sheet: QImage, kind: str, *, enlarged: bool = False) -> QImage:
    """Render an integer-scaled checkerboard preview for any Heart Event artwork kind."""
    if kind == "event_prop":
        sw, sh = max(1, sheet.width()), max(1, sheet.height())
        max_dim = 256 if enlarged else 160
        scale = max(1, min(max_dim // sw, max_dim // sh, 8 if enlarged else 6))
        w, h = sw * scale, sh * scale
        pad = 12 if enlarged else 8
        sample = QImage(w + pad * 2, h + pad * 2, QImage.Format.Format_RGB32)
        with QPainter(sample) as painter:
            _checkerboard(painter, sample.rect())
            painter.drawImage(QRect(pad, pad, w, h), sheet)
        return sample
    if kind == "event_outfit_portrait":
        width, height, columns, rows = 64, 64, 3, 2
        scale = 2 if enlarged else 1
    elif kind == "event_temp_actor":
        width = max(1, sheet.width() // 4)
        height = max(1, sheet.height() // 4)
        columns, rows = 4, 4
        if enlarged:
            scale = max(1, min(3, 288 // max(1, columns * width), 288 // max(1, rows * height)))
        else:
            scale = max(1, min(2, 180 // max(1, columns * width), 180 // max(1, rows * height)))
    else:
        width, height, columns, rows = 16, 32, 4, 4
        scale = 3 if enlarged else 2
    cell_width, cell_height = width * scale + 4, height * scale + 4
    preview = QImage(columns * cell_width, rows * cell_height, QImage.Format.Format_RGB32)
    source_cols = max(1, sheet.width() // width)
    with QPainter(preview) as painter:
        _checkerboard(painter, preview.rect())
        for index in range(columns * rows):
            y, x = divmod(index, columns)
            sy, sx = divmod(index, source_cols)
            painter.drawImage(
                QRect(x * cell_width + 2, y * cell_height + 2, width * scale, height * scale),
                sheet,
                QRect(sx * width, sy * height, width, height),
            )
    return preview


def _thumbnail(sheet: QImage, kind: str) -> QImage:
    """Show character frames, event asset frames, custom items, or a Home sample at an integer scale."""
    if kind in HOME_SIZES:
        return _home_preview(sheet, kind)
    if kind in ITEM_ARTWORK_KINDS:
        return _custom_item_preview(sheet, enlarged=False)
    if kind in EVENT_ARTWORK_KINDS:
        return _event_preview(sheet, kind, enlarged=False)
    if kind == "portrait":
        width, height, columns, rows, scale = 64, 64, 3, 2, 1
    else:
        width, height, columns, rows, scale = 16, 32, 4, 4, 2
    cell_width, cell_height = width * scale + 4, height * scale + 4
    preview = QImage(columns * cell_width, rows * cell_height, QImage.Format.Format_RGB32)
    source_cols = max(1, sheet.width() // width)
    with QPainter(preview) as painter:
        _checkerboard(painter, preview.rect())
        for index in range(columns * rows):
            y, x = divmod(index, columns)
            sy, sx = divmod(index, source_cols)
            painter.drawImage(QRect(x * cell_width + 2, y * cell_height + 2, width * scale, height * scale),
                              sheet, QRect(sx * width, sy * height, width, height))
    return preview


def _apply_text(kind: str, *, asset_name: str = "") -> str:
    if kind == "residence":
        return "Use finishes in Home"
    if kind == "furniture":
        return "Add furniture to Home"
    if kind in ITEM_ARTWORK_KINDS:
        return f'Apply to "{asset_name}"' if asset_name else "Apply to signature item"
    if kind in EVENT_ARTWORK_KINDS:
        return f'Apply to "{asset_name}"' if asset_name else "Apply to event asset"
    return "Apply to character…"


def insert_preview(transcript, key: str, preview: GeneratedArtwork, *, asset_name: str = "") -> None:
    sheet = QImage.fromData(preview.png, "PNG")
    kind = preview.request.kind
    has_named_asset = kind in EVENT_ARTWORK_KINDS or kind in ITEM_ARTWORK_KINDS
    display_title = f"{preview.request.title} · {asset_name}" if (has_named_asset and asset_name) else preview.request.title
    title = html.escape(display_title)
    resource = QUrl(f"preview:{key}")
    transcript.document().addResource(QTextDocument.ResourceType.ImageResource, resource,
                                      _thumbnail(sheet, kind))

    def link(action, text):
        color = COLORS["primary"] if action == "apply" else COLORS["link"]
        return (f'<a href="artwork:{action}:{key}" style="color:{color}; '
                f'font-weight:600; text-decoration:underline;">{html.escape(text)}</a>')

    review_label = (
        "Review pixel art"
        if (kind in HOME_SIZES or kind == "event_prop" or kind in ITEM_ARTWORK_KINDS)
        else "Review all frames"
    )
    review = link("review", review_label)
    transcript.append(
        f'<table width="100%" cellspacing="0" cellpadding="8" bgcolor="{COLORS["gold_soft"]}">'
        f'<tr><td align="center"><b>{title}</b> · {sheet.width()} × {sheet.height()}<br>'
        f'<span style="font-size:11px; color:{COLORS["muted"]};">Pixelated · {html.escape(preview.model)}</span><br>'
        f'<a href="artwork:review:{key}"><img src="{resource.toString()}" alt="{title}"></a><br>'
        f'{review}<br>{link("apply", _apply_text(kind, asset_name=asset_name))}<br>'
        f'{link("regenerate", "Regenerate")} &nbsp;·&nbsp; {link("edit", "Edit prompt")}'
        f'</td></tr></table>'
    )


def review_preview(parent, preview: GeneratedArtwork, *, apply=False, asset_name: str = "") -> bool:
    """Inspect generated pixels with no project writes, even when reviewing an import."""
    kind = preview.request.kind
    if kind not in HOME_SIZES and kind not in EVENT_ARTWORK_KINDS and kind not in ITEM_ARTWORK_KINDS:
        with tempfile.TemporaryDirectory(prefix="meetcute-preview-") as directory:
            path = Path(directory) / "preview.png"
            path.write_bytes(preview.png)
            return confirm_changes(parent.window.artwork, preview.request.variant, {kind: path},
                                   "Use generated sheet" if apply else "Done")

    has_named_asset = kind in EVENT_ARTWORK_KINDS or kind in ITEM_ARTWORK_KINDS
    heading_text = f"{preview.request.title} — {asset_name}" if (has_named_asset and asset_name) else preview.request.title
    dialog = QDialog(parent)
    dialog.setWindowTitle(heading_text)
    dialog.resize(520, 460)
    layout = QVBoxLayout(dialog)
    layout.addWidget(label(heading_text, "sectionTitle"))
    if kind in ITEM_ARTWORK_KINDS:
        note = (
            "16×16 Stardew Valley inventory icon with a transparent background. "
            "Applying saves the PNG into custom_items/ and marks the signature item ready."
        )
        pixels = _custom_item_preview(QImage.fromData(preview.png, "PNG"), enlarged=True)
    elif kind in EVENT_ARTWORK_KINDS:
        note = _EVENT_REVIEW_CAPTIONS[kind]
        pixels = _event_preview(QImage.fromData(preview.png, "PNG"), kind, enlarged=True)
    else:
        note = ("Check how the tiles repeat. A blank residence starts with both finishes. "
                "If you already have a finish library, choose the new swatches in Walls & floors."
                if kind == "residence" else
                "This decoration takes up two floor tiles side by side. After adding it, click in the room to place it.")
        pixels = _home_preview(QImage.fromData(preview.png, "PNG"), kind, enlarged=True)
    layout.addWidget(label(note, "muted", True))
    sample = label("")
    sample.setPixmap(QPixmap.fromImage(pixels))
    sample.setFixedSize(pixels.size())
    layout.addWidget(sample, 1, Qt.AlignmentFlag.AlignCenter)
    layout.addSpacing(12)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Apply)
    apply_button = buttons.button(QDialogButtonBox.StandardButton.Apply)
    apply_button.setText(_apply_text(kind, asset_name=asset_name))
    apply_button.setObjectName("primary")
    apply_button.clicked.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    try:
        dialog.ensurePolished()
        dialog.setMinimumHeight(layout.totalHeightForWidth(dialog.width()) + 12)
        return dialog.exec() == QDialog.DialogCode.Accepted
    finally:
        dialog.deleteLater()


def _write_event_asset_png(project_root: Path, subdir: str, slug: str, payload: bytes) -> str:
    """Safely write validated event asset PNG bytes inside project_root without clobbering Undo history."""
    base_rel = f"event_assets/{subdir}/{slug}.png"
    relative_asset_path(base_rel)
    destination = resolve_event_asset_path(base_rel, project_root)
    if destination is None:
        raise SheetError("Could not resolve project folder for event asset.")
    rel_to_use = base_rel
    if destination.is_symlink():
        raise SheetError("Refusing to write an event asset through a symlink.")
    if destination.exists():
        if destination.read_bytes() == payload:
            return base_rel
        digest = hashlib.sha256(payload).hexdigest()[:8]
        rel_to_use = f"event_assets/{subdir}/{slug}_{digest}.png"
        relative_asset_path(rel_to_use)
        destination = resolve_event_asset_path(rel_to_use, project_root)
        if destination is None or destination.is_symlink():
            raise SheetError("Refusing to write an event asset through a symlink.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".meetcute-art-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return rel_to_use


def apply_event_asset_artwork(window, preview: GeneratedArtwork) -> dict | None:
    """Approve generated pixel art for a Heart Event asset as 1 atomic Undo step."""
    request = preview.request
    if request.kind not in EVENT_ARTWORK_KINDS or not request.asset_id:
        raise SheetError("This preview is not a Heart Event asset.")
    if not window.ensure_saved():
        return None
    document = window.project_snapshot()
    character = document["character"]
    if character["id"] != preview.character_id:
        raise SheetError("This preview belongs to another character.")
    try:
        pack = parse_event_assets(document.get("event_assets"))
    except EventAssetError as exc:
        raise SheetError(str(exc)) from exc

    project_root = Path(window.project_file).parent
    asset_id = request.asset_id

    with open_png(preview.png) as sheet:
        width, height = sheet.size

    if request.kind == "event_outfit_sprite":
        outfit = pack.get_outfit(asset_id)
        if outfit is None:
            raise SheetError(f"Event outfit '{asset_id}' no longer exists in this project.")
        if width != 64 or height < 128:
            raise SheetError("Event outfit sprite must be 64×128 pixels. Regenerate this preview.")
        slug = _safe_asset_slug(outfit.suffix or outfit.id, "outfit")
        rel_path = _write_event_asset_png(project_root, "outfits", slug, preview.png)
        next_placeholder = False
        updated_outfits = tuple(
            replace(o, sprite_ref=rel_path, placeholder=False) if o.id == outfit.id else o
            for o in pack.outfits
        )
        updated_pack = replace(pack, outfits=updated_outfits)
        asset_name = outfit.name.strip() or outfit.id
    elif request.kind == "event_outfit_portrait":
        outfit = pack.get_outfit(asset_id)
        if outfit is None:
            raise SheetError(f"Event outfit '{asset_id}' no longer exists in this project.")
        if width != 128 or height < 192:
            raise SheetError("Event outfit portrait must be 128×192 pixels. Regenerate this preview.")
        slug = _safe_asset_slug(outfit.suffix or outfit.id, "outfit") + "_portrait"
        rel_path = _write_event_asset_png(project_root, "outfits", slug, preview.png)
        # Clear placeholder only when sprite_ref is also present.
        next_placeholder = False if bool(outfit.sprite_ref) else outfit.placeholder
        updated_outfits = tuple(
            replace(o, portrait_ref=rel_path, placeholder=next_placeholder) if o.id == outfit.id else o
            for o in pack.outfits
        )
        updated_pack = replace(pack, outfits=updated_outfits)
        asset_name = outfit.name.strip() or outfit.id
    elif request.kind == "event_prop":
        prop = pack.get_prop(asset_id)
        if prop is None:
            raise SheetError(f"Event prop '{asset_id}' no longer exists in this project.")
        if (width, height) != (prop.frame_width, prop.frame_height):
            raise SheetError(
                f"Event prop '{prop.name}' expects {prop.frame_width}×{prop.frame_height} pixels. Regenerate this preview."
            )
        slug = _safe_asset_slug(prop.slug or prop.id, "prop")
        rel_path = _write_event_asset_png(project_root, "props", slug, preview.png)
        next_placeholder = False
        updated_props = tuple(
            replace(p, texture_ref=rel_path, placeholder=False) if p.id == prop.id else p
            for p in pack.props
        )
        updated_pack = replace(pack, props=updated_props)
        asset_name = prop.name.strip() or prop.id
    else:
        actor = pack.get_temp_actor(asset_id)
        if actor is None:
            raise SheetError(f"Event cameo '{asset_id}' no longer exists in this project.")
        expected = (actor.frame_width * 4, actor.frame_height * 4)
        if (width, height) != expected:
            raise SheetError(
                f"Event cameo '{actor.name}' expects {expected[0]}×{expected[1]} pixels. Regenerate this preview."
            )
        slug = _safe_asset_slug(actor.slug or actor.id, "actor")
        rel_path = _write_event_asset_png(project_root, "actors", slug, preview.png)
        next_placeholder = False
        updated_actors = tuple(
            replace(t, sprite_ref=rel_path, placeholder=False) if t.id == actor.id else t
            for t in pack.temp_actors
        )
        updated_pack = replace(pack, temp_actors=updated_actors)
        asset_name = actor.name.strip() or actor.id

    document["event_assets"] = serialize_event_assets(updated_pack)
    anchor_kind = _EVENT_ANCHOR_KIND[request.kind]
    receipt = {
        "section": "story",
        "title": f"Applied {request.title.lower()}",
        "detail": f"{asset_name} · AI-generated",
        "asset_kind": anchor_kind,
        "asset_id": asset_id,
        "asset_name": asset_name,
        "placeholder": next_placeholder,
        "can_generate_art": True,
        "anchor": build_asset_anchor("asset", anchor_kind, asset_id),
    }
    window.apply_designer_change(document, receipt)
    return receipt


def _write_custom_item_png(project_root: Path, slug: str, payload: bytes) -> str:
    """Atomically write validated 16×16 custom item PNG inside project_root without clobbering Undo history."""
    safe_slug = _safe_asset_slug(slug, "item")
    try:
        base_rel = custom_item_asset_relpath(safe_slug)
        destination = resolve_custom_item_path(project_root, base_rel)
    except CustomItemError as exc:
        raise SheetError(str(exc)) from exc
    if destination is None:
        raise SheetError("Could not resolve project folder for signature item sprite.")
    if destination.is_symlink():
        raise SheetError("Refusing to write a signature item sprite through a symlink.")
    rel_to_use = base_rel
    if destination.exists():
        if destination.read_bytes() == payload:
            return base_rel
        digest = hashlib.sha256(payload).hexdigest()[:8]
        hashed_slug = f"{safe_slug[:39]}_{digest}"
        try:
            rel_to_use = custom_item_asset_relpath(hashed_slug)
            destination = resolve_custom_item_path(project_root, rel_to_use)
        except CustomItemError as exc:
            raise SheetError(str(exc)) from exc
        if destination is None or destination.is_symlink():
            raise SheetError("Refusing to write a signature item sprite through a symlink.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".meetcute-item-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return rel_to_use


def apply_custom_item_artwork(window, preview: GeneratedArtwork) -> dict | None:
    """Approve generated 16×16 pixel art for a signature item as 1 atomic Undo step."""
    request = preview.request
    if request.kind not in ITEM_ARTWORK_KINDS or not request.asset_id:
        raise SheetError("This preview is not a signature item icon.")
    if not window.ensure_saved():
        return None
    document = window.project_snapshot()
    character = document["character"]
    if character["id"] != preview.character_id:
        raise SheetError("This preview belongs to another character.")
    if len(preview.png) > MAX_CUSTOM_ITEM_BYTES:
        raise SheetError("Signature item icon exceeds the 256 KB size limit.")
    with open_png(preview.png) as sheet:
        width, height = sheet.size
        n_frames = getattr(sheet, "n_frames", 1)
    if (width, height) != (16, 16) or n_frames != 1:
        raise SheetError("Signature item icon must be a single 16×16 transparent PNG. Regenerate this preview.")

    items = list(parse_custom_items(character.get("custom_items")))
    target = request.asset_id.strip()
    matched_idx = next(
        (idx for idx, it in enumerate(items) if it.id == target or it.slug == target),
        -1,
    )
    if matched_idx < 0:
        raise SheetError(f"Signature item '{target}' no longer exists in this project.")
    item = items[matched_idx]
    project_root = Path(window.project_file).parent
    rel_path = _write_custom_item_png(project_root, item.slug, preview.png)
    items[matched_idx] = replace(item, sprite_ref=rel_path, placeholder=False)
    character["custom_items"] = serialize_custom_items(items)
    item_name = item.display_name.strip() or item.slug
    receipt = {
        "section": "gifts",
        "title": f"Applied {request.title.lower()}",
        "detail": f"{item_name} · 16×16 AI-generated",
        "item_id": item.id,
        "item_slug": item.slug,
        "item_name": item_name,
        "placeholder": False,
        "can_generate_art": True,
        "anchor": build_studio_anchor("item", item.slug),
    }
    window.apply_designer_change(document, receipt)
    return receipt


def apply_preview(window, preview: GeneratedArtwork) -> dict | None:
    """Merge with today's edits, preserving uploads, paintings, and other appearances."""
    request = preview.request
    if request.kind in ITEM_ARTWORK_KINDS:
        return apply_custom_item_artwork(window, preview)
    if request.kind in EVENT_ARTWORK_KINDS:
        return apply_event_asset_artwork(window, preview)
    if not window.ensure_saved():
        return None
    document = window.project_snapshot()
    character = document["character"]
    if character["id"] != preview.character_id:
        raise SheetError("This preview belongs to another character.")
    if request.kind in HOME_SIZES:
        from .designer_furniture import apply_furniture_artwork
        from .designer_residence import apply_residence_artwork

        window.open_section("home")
        editor = window.world.interior_editor
        if window.world.home_stack.currentIndex() != 0 or editor is None:
            raise SheetError("Open an editable room under Home → Rooms, then use this preview again.")
        apply = apply_residence_artwork if request.kind == "residence" else apply_furniture_artwork
        try:
            detail = apply(editor, preview.png)
        except ValueError as exc:
            raise SheetError(str(exc)) from exc
        return {"title": request.title, "section": "home", "detail": detail}
    expected = new_sheet_size(request.kind, romanceable=request.needs_romance_frames(character))
    with open_png(preview.png) as sheet:
        if sheet.width != expected[0] or sheet.height < expected[1]:
            raise SheetError("The current character needs a different sheet layout. Regenerate this preview.")
    target = document["artwork"]
    if request.variant:
        target = target.setdefault("variants", {}).setdefault(request.variant, {})
    previous = target.get(request.kind)
    record = {"original": previous} if isinstance(previous, str) else previous or {}
    relative = import_generated_artwork(preview.png, window.project_file, request.kind)
    target[request.kind] = {**record, "generated": relative, "selected": "generated"}
    receipt = {"title": f"Applied {request.title.lower()}", "section": "artwork", "detail": "AI-generated",
               "variant": request.variant}
    window.apply_designer_change(document, receipt)
    window.artwork.select_appearance(request.variant)
    window.artwork.select_kind(request.kind)
    return receipt
