"""Generated decorations use the Home draft, history and the pack's own furniture textures."""
import io
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from meetcute.designer_furniture import apply_furniture_artwork
from meetcute.interior_editor import InteriorEditor
from meetcute_core.interior_furniture import preview_frame
from meetcute_core.painted_furniture import (
    build_generated_decor, build_painted, is_generated, is_painted, local_hex, painting_canvas,
)
from meetcute_core.pixel_sheets import encode_png
from meetcute_core.projects import load_project, save_project
from meetcute_core.world import exported_location_id, exported_npc_id
from tests import test_interior_exporting as export_tests
from tests.qt_support import QtTestCase


def decoration():
    with Image.new("RGBA", (32, 32)) as image:
        image.paste("teal", (4, 4, 25, 32))
        return encode_png(image)


class DesignerFurnitureTests(QtTestCase):
    location = export_tests.InteriorExportTests.location
    compile = export_tests.InteriorExportTests.compile
    runtime = staticmethod(export_tests.InteriorExportTests.runtime)

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        export_tests.InteriorExportTests.setUp(self)
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.interior_editor.game_import_settings", return_value=settings))
        self.editor = InteriorEditor(self.project_file, self.residence["interior"], embedded=True)
        self.addCleanup(self.editor.deleteLater)
        self.addCleanup(self.editor.dispose)

    def test_add_selects_new_decoration_without_replacing_or_placing_anything(self):
        editor = self.editor
        before = editor.draft.snapshot()
        editor.tabs.setCurrentIndex(1)
        editor.search.setText("nothing matching")
        editor.category.setCurrentIndex(editor.category.findData("seating"))
        changed = []
        editor.draft_changed.connect(lambda: changed.append(True))
        message = apply_furniture_artwork(editor, decoration())
        self.assertIn("place", message)
        self.assertEqual(editor.tabs.currentIndex(), 0)
        self.assertEqual(editor.tool.currentData(), "place")
        piece = editor.draft.data["catalog"][-1]
        self.assertEqual(editor.selected_catalog, piece["id"])
        self.assertEqual(editor.draft.data["catalog"][:-1], before["catalog"])
        self.assertEqual(editor.draft.data["furniture"], before["furniture"])
        self.assertTrue(is_generated(piece))
        self.assertFalse(is_painted(piece))
        self.assertEqual(piece["footprint"], [2, 1])
        self.assertEqual(piece["rotations"], 1)
        with preview_frame(piece, editor.stage_root) as image:
            self.assertEqual(encode_png(image), decoration())
        apply_furniture_artwork(editor, decoration())
        self.assertEqual(changed, [True])
        editor.undo()
        self.assertEqual(editor.draft.data, before)
        editor.redo()
        self.assertEqual(editor.draft.data["catalog"][-1], piece)

    def test_placed_item_round_trips_as_a_pack_owned_decoration(self):
        editor = self.editor
        apply_furniture_artwork(editor, decoration())
        piece = editor.draft.data["catalog"][-1]
        self.assertTrue(editor.prepare_design(), editor.status.text())
        self.residence["interior"] = editor.result_design
        self.assertFalse(any(p["Target"] == "Data/Furniture" for p in self.compile()["patches"]))
        editor.click_tile(8, 8)
        self.assertEqual(editor.draft.data["furniture"][-1]["item_id"], piece["id"])
        self.assertTrue(editor.prepare_design(), editor.status.text())
        self.residence["interior"] = editor.result_design
        save_project(self.document, self.project_file)
        saved = load_project(self.project_file)
        self.assertEqual(saved["world"], self.document["world"])
        compiled = self.compile(saved["world"])
        digest = local_hex(piece)
        key = f"{exported_npc_id(self.character)}_Furniture_{digest}"
        where = exported_location_id(self.residence, self.character)
        self.assertIn("(F)" + key, [item["item_id"] for item in self.runtime(compiled)[where]["furniture"]])
        record = next(p["Entries"][key] for p in compiled["patches"] if p["Target"] == "Data/Furniture")
        self.assertIn("/decor/2 2/2 1/1/0/0/", record)
        self.assertEqual(compiled["files"][f"assets/furniture/{digest}.png"], decoration())
        with painting_canvas(piece, self.project_root) as canvas:
            canvas.putpixel((9, 9), (100, 10, 20, 255))
            painted = build_painted(piece, encode_png(canvas), self.project_root)
        self.assertEqual(painted["painted_from"]["id"], piece["id"])
        self.assertTrue(is_painted(painted))

    def test_a_new_room_does_not_need_a_game_library(self):
        room = InteriorEditor(self.project_file, kind="spouse", embedded=True, restore_draft=True)
        self.addCleanup(room.deleteLater)
        self.addCleanup(room.dispose)
        self.assertEqual(room.draft.data["catalog"], [])
        apply_furniture_artwork(room, decoration())
        self.assertEqual(room.catalog_list.count(), 1)
        self.assertEqual(room.selected_catalog, room.draft.data["catalog"][0]["id"])
        self.assertTrue(room.place_furniture_once(room.selected_catalog, 1, 6, 0))

    def test_invalid_images_and_closed_editor_leave_home_untouched(self):
        before = self.editor.draft.snapshot()
        with Image.open(io.BytesIO(decoration())) as antialiased:
            antialiased.putpixel((0, 0), (0, 0, 0, 125))
            invalid = [b"not an image", encode_png(Image.new("RGBA", (32, 32), "red")),
                       encode_png(Image.new("RGBA", (32, 32))), encode_png(antialiased),
                       encode_png(antialiased.resize((64, 64)))]
        for png in invalid:
            with self.assertRaises(ValueError):
                apply_furniture_artwork(self.editor, png)
        self.assertEqual(self.editor.draft.snapshot(), before)
        self.editor.dispose()
        with self.assertRaises(ValueError):
            apply_furniture_artwork(self.editor, decoration())

    def test_does_not_overwrite_a_renamed_item(self):
        piece = build_generated_decor(decoration(), self.editor.stage_root)
        candidate = self.editor.draft.snapshot()
        candidate["catalog"].append({**piece, "name": "My little shelf"})
        self.editor.draft.apply(candidate)
        with self.assertRaisesRegex(ValueError, "edited details"):
            apply_furniture_artwork(self.editor, decoration())
        self.assertEqual(self.editor.draft.data["catalog"][-1]["name"], "My little shelf")
