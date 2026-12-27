"""Add reviewed wallpaper and flooring through the active Home draft."""
from __future__ import annotations

import hashlib
from pathlib import Path
import tempfile

from PySide6.QtCore import Qt

from meetcute_core.interior_surface_design import apply_surface, stage_surface_library
from meetcute_core.pixel_sheets import open_png

from .interior_editor import InteriorEditor, custom_tilesheet


def _show_swatches(editor, wall, floor):
    editor.tabs.setCurrentIndex(1)  # Walls & floors
    for row in range(editor.surface_list.count()):
        item = editor.surface_list.item(row)
        if item.data(Qt.ItemDataRole.UserRole) in (wall, floor):
            editor.surface_list.scrollToItem(item)
            break


def apply_residence_artwork(editor: InteriorEditor, png: bytes) -> str:
    """Add both swatches in one undo step. Only an untextured home gets initial finishes."""
    if editor is None or editor._disposed or editor.draft.data["kind"] != "residence":
        raise ValueError("Open the residence in Home to add these finishes.")
    current = editor.draft.data
    if custom_tilesheet(current):
        # Adding a library to a custom sheet would disable its layered painter.
        raise ValueError("This home uses a custom tilesheet. Adding swatches would prevent editing it in Paint.")
    blank = not current["atlas"]["asset"]
    existing = current.get("surfaces", [])
    if blank and (existing or current["atlas"]["tile_count"] or current.get("room_styles")
                  or current["animations"] or current.get("room_frame")
                  or "floor_pattern" in current["style"] or "wall_pattern" in current["style"]):
        raise ValueError("Restore the home's missing tilesheet before adding new finishes.")

    if not isinstance(png, bytes):
        raise ValueError("Choose a wallpaper and floor preview.")
    with open_png(png) as sheet:
        if sheet.size != (48, 48) or sheet.getchannel("A").getextrema()[0] != 255:
            raise ValueError("Home finishes need an opaque 48 × 48 PNG.")
        # Ignore the unused lower-right area and any encoding differences.
        pixels = sheet.crop((0, 0, 16, 48)).tobytes() + sheet.crop((16, 0, 48, 32)).tobytes()
    key = "MeetCute.Generated." + hashlib.sha256(pixels).hexdigest()[:16]
    wall, floor = "(WP)" + key, "(FL)" + key
    present = {item["id"] for item in existing} & {wall, floor}
    if len(present) == 2:
        _show_swatches(editor, wall, floor)
        return "These finishes are already in Walls & floors. Pick a swatch, then click a room."
    if present:
        raise ValueError("One of these finishes is already in this home. Choose a different pair.")

    number = 1 + sum(item["id"].startswith("(WP)MeetCute.Generated.") for item in existing)
    # Only the combined atlas should remain in the draft's staging directory.
    try:
        with tempfile.TemporaryDirectory(dir=editor.stage_root) as folder:
            source = Path(folder) / "finishes.png"
            source.write_bytes(png)
            common = {"texture": key, "preview_asset": source.relative_to(editor.stage_root).as_posix()}
            candidate = stage_surface_library(current, [
                {**common, "id": wall, "kind": "wall", "name": f"AI wallpaper {number}", "rect": [0, 0, 16, 48]},
                {**common, "id": floor, "kind": "floor", "name": f"AI flooring {number}", "rect": [16, 0, 32, 32]},
            ], editor.stage_root)
    except OSError as exc:
        raise ValueError("Couldn't stage the finishes. Check the available disk space.") from exc
    if blank:
        candidate = apply_surface(apply_surface(candidate, wall), floor)
    if not editor.run_change(lambda: editor.draft.apply(candidate)):
        raise ValueError(editor.status.text() or "Couldn't add these finishes to Home.")
    _show_swatches(editor, wall, floor)
    if blank:
        return "Applied the first wallpaper and flooring to the blank home. Review them in Walls & floors."
    return f"Added AI wallpaper {number} and AI flooring {number}. In Walls & floors, pick a swatch, then click a room."
