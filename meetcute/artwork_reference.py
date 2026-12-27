"""Browse the local game's actual sprite sheets without importing into a project."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QSizePolicy, QVBoxLayout

from meetcute_core.artwork_context import build_artwork_context
from meetcute_core.artwork_review import load_review_sheet
from meetcute_core.game_scene_assets import content_root, load_texture
from meetcute_core.vanilla_artwork import reference_catalog
from .artwork_studio import ArtworkStudio
from .widgets import button, label


def _outfit_title(info):
    if info.owner in ("default", "winter", "beach", "spring", "summer", "fall"):
        return info.owner.capitalize()
    return info.asset.rsplit("_", 1)[-1]


def _snapshot(root, info):
    image, _, _ = load_texture(root, info.asset)
    try:
        with TemporaryDirectory(prefix="meetcute-reference-") as folder:
            path = Path(folder) / "sprite.png"
            image.save(path, "PNG")
            return load_review_sheet(path, "sprite", f"{info.npc} · {_outfit_title(info)}",
                                     cell_size=(info.frame_width, info.frame_height))
    finally:
        image.close()


class SpriteReferenceDialog(QDialog):
    """The selected ReviewSheet is the only value returned to the editor."""

    def __init__(self, game_root, parent=None, *, can_compare=True):
        super().__init__(parent)
        self.setWindowTitle("Vanilla sprite references")
        self.resize(1060, 740)
        self.setMinimumSize(402, 525)
        self.sheet = None
        self._catalog = defaultdict(list)
        self._selections = {}
        self._current = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(9)
        choices = QHBoxLayout()
        self.npc, self.outfit = QComboBox(), QComboBox()
        for picker, title in ((self.npc, "Character"), (self.outfit, "Outfit")):
            picker.setAccessibleName(title)
            picker.setMinimumContentsLength(8)
            picker.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            picker.setProperty("projectHistoryTransient", True)
            caption = label(title, "hint")
            caption.setBuddy(picker)
            choices.addWidget(caption)
            choices.addWidget(picker, 1)
        layout.addLayout(choices)
        self.studio = ArtworkStudio("sprite")
        self.studio.set_read_only()
        self.studio.compare_button.hide()
        layout.addWidget(self.studio, 1)
        self.details = label("", "hint", True)
        layout.addWidget(self.details)
        footer = QHBoxLayout()
        footer.addWidget(label("Read-only · Your project stays unchanged.", "hint", True), 1)
        close = button("Close", self.reject)
        self.compare = button("Compare", self.accept, "primary")
        self.compare.setToolTip("Compare this sheet with your project without importing it")
        self.compare.setVisible(can_compare)
        for item in (close, self.compare):
            item.setAutoDefault(False)
            footer.addWidget(item)
        layout.addLayout(footer)
        try:
            self._root = content_root(game_root)
            for info in reference_catalog(self._root):
                self._catalog[info.npc].append(info)
        except (OSError, ValueError, RuntimeError):
            self._catalog.clear()
        if not self._catalog:
            self._unavailable("No readable character sheets found. Check the connected game folder.")
            self.npc.setEnabled(False)
            self.outfit.setEnabled(False)
            return
        self.npc.addItems(list(self._catalog))
        self.npc.currentIndexChanged.connect(self._character_changed)
        self.outfit.currentIndexChanged.connect(self._load)
        self._character_changed()

    def _character_changed(self):
        with QSignalBlocker(self.outfit):
            self.outfit.clear()
            for info in self._catalog[self.npc.currentText()]:
                self.outfit.addItem(_outfit_title(info), info)
            self.outfit.setEnabled(self.outfit.count() > 1)
        self._load()

    def _unavailable(self, message):
        self.sheet = self._current = None
        self.studio.set_sheet(None)
        self.compare.setEnabled(False)
        self.details.setText(message)
        self.details.setToolTip(message)

    def _load(self):
        self.studio.stop_playback()
        if self._current:
            self._selections[self._current] = (self.studio.current_frame, self.studio.grid.action_id,
                                               self.studio.step, self.sheet.source_sha256)
        info = self.outfit.currentData()
        try:
            sheet = _snapshot(self._root, info)
            context = build_artwork_context(sheet, game_root=self._root,
                                            reference_npc=info.asset.split("/")[-1], variant=info.owner)
        except (OSError, ValueError, RuntimeError) as exc:
            self._unavailable(f"Could not open {info.asset}. {exc}")
            return
        self.sheet, self._current = sheet, info
        self.compare.setEnabled(True)
        frame, action_id, step, version = self._selections.get(info, (0, None, 0, None))
        if frame >= sheet.frame_count or version != sheet.source_sha256:
            frame, action_id, step = 0, None, 0
        self.studio.set_sheet(sheet, context, frame)
        if action_id:
            self.studio.select_frame(frame, action_id)
            clip = self.studio.clip
            if clip and self.studio.grid.action_id == action_id and step < len(clip.frames) and clip.frames[step] == frame:
                self.studio.seek(step)
        elif frame == 0:
            self.studio.grid.verticalScrollBar().setValue(0)
            self.studio.grid.horizontalScrollBar().setValue(0)
        unit = "slot" if sheet.frame_count == 1 else "slots"
        details = (f"{info.asset}  ·  {sheet.frame_width} × {sheet.frame_height} px per cell"
                   f"  ·  {sheet.frame_count} {unit}")
        estimate = next((a.phases[0].durations[0] for a in context.actions if a.estimated and a.phases), None)
        if estimate:
            details += f"  ·  Estimated steps use {estimate} ms"
        if any("missing" in note or "unknown" in note for note in context.notes):
            details += "  ·  Some uses are unknown"
        self.details.setText(details)
        self.details.setToolTip("\n".join((info.asset, *context.notes)))

    def done(self, result):
        self.studio.stop_playback()
        super().done(result)
