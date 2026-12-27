"""Home accepts generated finishes without replacing existing rooms or assets."""
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PIL import Image
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from meetcute.designer_residence import apply_residence_artwork
from meetcute.interior_editor import InteriorEditor, custom_tilesheet
from meetcute_core.interior_surface_design import apply_surface, stage_surface_library
from meetcute_core.interiors import ensure_doorway, import_atlas, interior_export_issues, new_interior
from meetcute_core.pixel_sheets import encode_png
from meetcute_core.world import asset_path
from tests.qt_support import QtTestCase


def finishes(unused="black"):
    with Image.new("RGBA", (48, 48), unused) as image:
        for index, (x, y) in enumerate(((0, 0), (0, 16), (0, 32), (16, 0), (32, 0), (16, 16), (32, 16))):
            image.paste((index, 128, 200, 255), (x, y, x + 16, y + 16))
        return encode_png(image)


class ResidenceArtworkTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        settings = QSettings(str(self.root / "preferences.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.interior_editor.game_import_settings", return_value=settings))

    def editor(self, design=None):
        data = ensure_doorway(design or new_interior())
        editor = InteriorEditor(self.root / "character.json", data, data["kind"], restore_draft=True)
        self.addCleanup(editor.deleteLater)
        self.addCleanup(editor.dispose)
        return editor

    def test_blank_home_gets_both_finishes_in_one_undoable_edit(self):
        editor = self.editor()
        before = editor.draft.snapshot()
        changes = []
        editor.draft_changed.connect(lambda: changes.append(editor.draft.snapshot()))
        self.assertIn("blank home", apply_residence_artwork(editor, finishes()))
        after, = changes
        self.assertEqual(editor.tabs.currentIndex(), 1)
        wall, floor = after["surfaces"]
        self.assertEqual(after["style"]["wall_pattern"]["surface_id"], wall["id"])
        self.assertEqual(after["style"]["floor_pattern"]["surface_id"], floor["id"])
        self.assertEqual(after["rooms"], before["rooms"])
        self.assertEqual(after["doorway"], before["doorway"])
        self.assertEqual(wall["tiles"], [0, 1, 2])
        self.assertEqual(floor["tiles"], [3, 4, 5, 6])
        ref = after["atlas"]["asset"]
        self.assertFalse(asset_path(ref, self.root).exists())
        with Image.open(asset_path(ref, editor.stage_root)) as atlas:
            for index in range(7):
                self.assertEqual(atlas.getpixel((16 * index, 0)), (index, 128, 200, 255))
        for surface in (wall, floor):
            editor.surface_kind.setCurrentIndex(editor.surface_kind.findData(surface["kind"]))
            self.assertEqual(editor.surface_list.item(0).text(), surface["name"])
        self.assertIn("already", apply_residence_artwork(editor, finishes(unused="red")))
        self.assertEqual(len(changes), 1)
        editor.undo()
        self.assertEqual(editor.draft.data, before)
        editor.redo()
        self.assertEqual(editor.draft.data, after)
        self.assertTrue(editor.prepare_design())
        self.assertEqual(interior_export_issues(editor.result_design, self.root), [])

    def test_library_home_keeps_existing_tiles_and_room_choices(self):
        with Image.new("RGBA", (32, 32), "orange") as image:
            image.save(self.root / "floor.png")
        design = stage_surface_library(new_interior(), [
            {"id": "(FL)Oak", "kind": "floor", "name": "Oak", "rect": [0, 0, 32, 32],
             "preview_asset": "floor.png", "texture": "Example/Floors"}
        ], self.root)
        design = apply_surface(design, "(FL)Oak", "main")
        design["animations"] = [{"tile_id": 0, "frames": [{"tile_id": 0, "duration_ms": 100}]}]
        editor = self.editor(design)
        before = editor.draft.snapshot()
        self.assertIn("pick a swatch", apply_residence_artwork(editor, finishes()))
        after = editor.draft.data
        self.assertEqual(after["surfaces"][:-2], before["surfaces"])
        self.assertEqual({**after, "surfaces": before["surfaces"], "atlas": before["atlas"]}, before)
        self.assertEqual(after["atlas"]["columns"], before["atlas"]["columns"])
        with Image.open(asset_path(before["atlas"]["asset"], self.root)) as old, \
                Image.open(asset_path(after["atlas"]["asset"], editor.stage_root)) as new:
            self.assertEqual(new.crop((0, 0, *old.size)).tobytes(), old.tobytes())
        editor.undo()
        self.assertEqual(editor.draft.data, before)

    def test_custom_tilesheet_remains_paintable(self):
        with Image.new("RGBA", (32, 32), "red") as image:
            image.save(self.root / "painted.png")
        design = new_interior()
        design["atlas"] = import_atlas(self.root / "painted.png", self.root)
        editor = self.editor(design)
        before = editor.draft.snapshot()
        with self.assertRaisesRegex(ValueError, "custom tilesheet"):
            apply_residence_artwork(editor, finishes())
        self.assertEqual(editor.draft.data, before)
        self.assertTrue(custom_tilesheet(editor.draft.data))
        self.assertFalse(editor.draft.undo())

    def test_rejects_invalid_payloads_and_wrong_workspace(self):
        editor = self.editor()
        for payload in (b"bad", encode_png(Image.new("RGBA", (48, 48))),
                        encode_png(Image.new("RGB", (49, 48)))):
            with self.assertRaises(ValueError):
                apply_residence_artwork(editor, payload)
        self.assertFalse(editor.draft.undo())
        self.assertFalse(list(editor.stage_root.rglob("*.png")))
        editor.dispose()
        for wrong in (None, editor, self.editor(new_interior("spouse"))):
            with self.assertRaisesRegex(ValueError, "residence"):
                apply_residence_artwork(wrong, finishes())
