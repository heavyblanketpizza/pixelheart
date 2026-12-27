"""Add a reviewed designer decoration to the active Home draft."""
from __future__ import annotations

from PySide6.QtCore import QSignalBlocker

from meetcute_core.painted_furniture import build_generated_decor


def apply_furniture_artwork(editor, png: bytes) -> str:
    """Stage the piece once and let the creator choose its position on the floor."""
    if editor is None or editor._disposed or editor.draft.data["kind"] not in ("residence", "spouse"):
        raise ValueError("Open a residence or spouse room in Home to add furniture.")

    def add():
        piece = build_generated_decor(png, editor.stage_root)
        existing = next((d for d in editor.draft.data["catalog"] if d["id"] == piece["id"]), None)
        if existing is None:
            candidate = editor.draft.snapshot()
            candidate["catalog"].append(piece)
            editor.draft.apply(candidate)
        elif existing != piece:
            raise ValueError("This decoration already has edited details in the catalogue. Choose it in Furnish.")

        # Reveal the new piece even when the previous search or category hid it.
        with QSignalBlocker(editor.search), QSignalBlocker(editor.category), QSignalBlocker(editor.collection):
            editor.search.clear()
            editor.category.setCurrentIndex(0)
            editor.collection.setCurrentIndex(0)
        editor.selected_catalog = piece["id"]
        editor._catalog_revision += 1
        return True

    if not editor.run_change(add):
        raise ValueError(editor.status.text() or "Couldn’t add this decoration to the furniture catalogue.")
    editor.tabs.setCurrentIndex(0)
    item = editor.catalog_list.currentItem()
    editor.catalog_list.scrollToItem(item)
    editor.begin_catalog_placement(item)
    return "Click a clear 2 × 1 spot in Home to place the decoration."
