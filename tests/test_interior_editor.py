"""Interior authoring keeps edits and imported artwork transactional."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QTableWidgetItem

from meetcute.interior_editor import InteriorEditor, FurnitureDetails
from meetcute_core.interiors import new_interior
from meetcute_core.interior_furniture import validate_definition, attach_texture
from tests.qt_support import QtTestCase


class InteriorEditorTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.directory)
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.interior_editor.game_import_settings", return_value=settings))
        self.project = self.root / "project" / "character.json"
        self.sheet = self.root / "sheet.png"
        image = Image.new("RGBA", (64, 16), "#556677")
        image.paste("#aabbcc", (16, 0, 32, 16))
        image.save(self.sheet)
        image.close()
        self.dialogs = []

    def tearDown(self):
        for dialog in self.dialogs:

            dialog.reject()
            dialog.deleteLater()
        self.app.processEvents()

    def dialog(self, design=None, kind="residence"):
        result = InteriorEditor(self.project, design, kind)
        self.dialogs.append(result)
        return result

    def furniture_design(self):
        design = new_interior()
        design["catalog"] = [validate_definition({"id": "(F)Author.Chair", "name": "Blue chair", "kind": "chair",
                                                   "footprint": [1, 2], "rotations": 4})]
        return design

    def test_cancel_discards_edits_and_does_not_commit_imported_assets(self):
        original = new_interior()
        before = deepcopy(original)
        dialog = self.dialog(original)
        dialog.load_atlas(self.sheet)
        self.assertTrue(dialog.draft.data["atlas"]["asset"])
        self.assertTrue(any(dialog.stage_root.rglob("*.png")))
        dialog.apply_tile(1)
        dialog.reject()
        self.assertEqual(original, before)
        self.assertIsNone(dialog.result_design)
        self.assertFalse(self.project.parent.exists())
        self.assertFalse(dialog.stage_root.exists())

    def test_accept_copies_only_referenced_assets_and_returns_detached_design(self):
        original = new_interior()
        dialog = self.dialog(original)
        dialog.load_atlas(self.sheet)
        dialog.apply_tile(1)
        unrelated = dialog.stage_root / "unused.png"
        unrelated.write_bytes(b"unused staged file")
        dialog.save_design()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.result_design["style"]["floor"], 1)
        reference = dialog.result_design["atlas"]["asset"]
        self.assertEqual((self.project.parent / reference).read_bytes(), self.sheet.read_bytes())
        self.assertFalse((self.project.parent / "unused.png").exists())
        self.assertEqual(original["atlas"]["asset"], "")

    def test_spouse_mode_has_fixed_room_and_standing_tool(self):
        dialog = self.dialog(kind="spouse")
        self.assertEqual((dialog.draft.data["width"], dialog.draft.data["height"]), (6, 9))
        self.assertTrue(dialog.room_controls.isHidden())
        self.assertTrue(dialog.canvas_size_controls.isHidden())
        self.assertEqual(dialog.tool.findData("entry"), -1)
        self.assertGreaterEqual(dialog.tool.findData("spouse_stand"), 0)
        dialog.tool.setCurrentIndex(dialog.tool.findData("spouse_stand"))
        dialog.click_tile(2, 6)
        self.assertEqual(dialog.draft.data["spouse_stand"], [2, 6])
        dialog.undo()
        self.assertEqual(dialog.draft.data["spouse_stand"], [3, 5])

    def test_missing_preview_prevents_partial_asset_commit(self):
        design = self.furniture_design()
        design["catalog"][0]["preview_asset"] = "world_assets/interiors/textures/missing.png"
        dialog = self.dialog(design)
        dialog.load_atlas(self.sheet)
        dialog.save_design()
        self.assertIsNone(dialog.result_design)
        self.assertFalse(self.project.parent.exists())
        self.assertIn("missing", dialog.status.text())

    def test_furniture_click_place_drag_rotation_remove_and_history(self):
        dialog = self.dialog(self.furniture_design())
        dialog.catalog_list.setCurrentRow(0)
        dialog.tool.setCurrentIndex(dialog.tool.findData("place"))
        dialog.click_tile(6, 7)
        self.assertEqual(len(dialog.draft.data["furniture"]), 1)
        identity = dialog.selected_furniture
        dialog.rotate_selected()
        self.assertEqual(dialog.draft.data["furniture"][0]["rotation"], 1)
        dialog.tool.setCurrentIndex(dialog.tool.findData("select"))
        cell = 16 * dialog.canvas.scale
        QTest.mousePress(dialog.canvas, Qt.MouseButton.LeftButton, pos=QPoint(6 * cell + 4, 7 * cell + 4))
        QTest.mouseRelease(dialog.canvas, Qt.MouseButton.LeftButton, pos=QPoint(8 * cell + 4, 9 * cell + 4))
        placed = dialog.draft.data["furniture"][0]
        self.assertEqual((placed["x"], placed["y"]), (8, 9))
        self.assertEqual(placed["id"], identity)
        dialog.remove_selected()
        self.assertEqual(dialog.draft.data["furniture"], [])
        dialog.undo()
        self.assertEqual(dialog.draft.data["furniture"][0]["id"], identity)
        dialog.redo()
        self.assertEqual(dialog.draft.data["furniture"], [])

    def test_invalid_move_keeps_placement_and_shows_error(self):
        dialog = self.dialog(self.furniture_design())
        dialog.catalog_list.setCurrentRow(0)
        dialog.tool.setCurrentIndex(dialog.tool.findData("place"))
        dialog.click_tile(6, 7)
        before = dialog.draft.snapshot()
        dialog.move_furniture(dialog.selected_furniture, 23, 19)
        self.assertEqual(dialog.draft.snapshot(), before)
        self.assertIn("floor", dialog.status.text())

    def test_room_add_remove_uses_core_validation(self):
        dialog = self.dialog()
        dialog.add_room()
        self.assertEqual(len(dialog.draft.data["rooms"]), 2)
        dialog.room_list.setCurrentRow(0)
        before = dialog.draft.snapshot()
        dialog.remove_room()
        self.assertEqual(dialog.draft.snapshot(), before)
        self.assertIn("entry", dialog.status.text().casefold())
        dialog.room_list.setCurrentRow(1)
        dialog.remove_room()
        self.assertEqual(len(dialog.draft.data["rooms"]), 1)

    def test_enlarging_canvas_keeps_furniture_and_rooms_and_can_be_undone(self):
        dialog = self.dialog(self.furniture_design())
        dialog.catalog_list.setCurrentRow(0)
        dialog.tool.setCurrentIndex(dialog.tool.findData("place"))
        dialog.click_tile(6, 7)
        before = dialog.draft.snapshot()
        dialog.canvas_width.setValue(48)
        dialog.canvas_height.setValue(32)
        dialog.resize_canvas()
        self.assertEqual((dialog.draft.data["width"], dialog.draft.data["height"]), (48, 32))
        self.assertEqual(dialog.draft.data["rooms"], before["rooms"])
        self.assertEqual(dialog.draft.data["furniture"], before["furniture"])
        self.assertEqual(dialog.canvas.width(), 48 * 16 * dialog.canvas.scale)
        dialog.undo()
        self.assertEqual(dialog.draft.snapshot(), before)
        self.assertEqual((dialog.canvas_width.value(), dialog.canvas_height.value()), (24, 20))

    def test_shrinking_canvas_cannot_crop_existing_rooms(self):
        dialog = self.dialog()
        before = dialog.draft.snapshot()
        dialog.canvas_width.setValue(10)
        dialog.resize_canvas()
        self.assertEqual(dialog.draft.snapshot(), before)
        self.assertIn("inside the canvas", dialog.status.text())
        self.assertEqual(dialog.canvas.width(), 24 * 16 * dialog.canvas.scale)

    def test_tile_animation_plays_pauses_and_undo_restores_definition(self):
        dialog = self.dialog()
        dialog.load_atlas(self.sheet)
        dialog.animation_tile.setValue(0)
        dialog.animation_frames.setText("0, 1")
        dialog.animation_duration.setValue(100)
        dialog.apply_animation()
        self.assertEqual(len(dialog.draft.data["animations"]), 1)
        with patch("meetcute.interior_editor.time.monotonic", side_effect=[10.0, 10.125]):
            dialog.play.setChecked(True)
            dialog.advance_animation()
        self.assertEqual(dialog.elapsed_ms, 125)
        self.assertTrue(dialog.timer.isActive())
        dialog.play.setChecked(False)
        self.assertFalse(dialog.timer.isActive())
        self.assertEqual(dialog.elapsed_ms, 125)
        dialog.undo()
        self.assertEqual(dialog.draft.data["animations"], [])

    def test_native_catalog_import_and_search_do_not_create_placements(self):
        source = self.root / "Data_Furniture.json"
        source.write_text(json.dumps({"0": "Oak chair/chair/1 2/1 1/4/350/2/Oak chair"}))
        dialog = self.dialog()
        dialog.load_catalog(source)
        self.assertEqual(len(dialog.draft.data["catalog"]), 1)
        self.assertEqual(dialog.draft.data["furniture"], [])
        self.assertEqual(dialog.catalog_list.count(), 1)
        dialog.search.setText("does not exist")
        self.assertEqual(dialog.catalog_list.count(), 0)
        dialog.search.setText("oak")
        self.assertEqual(dialog.catalog_list.count(), 1)

    def test_existing_preview_assets_stage_for_reopening_and_preserve_source(self):
        design = self.furniture_design()
        design["catalog"][0] = attach_texture(design["catalog"][0], self.sheet, self.project.parent)
        reference = design["catalog"][0]["preview_asset"]
        before = (self.project.parent / reference).read_bytes()
        dialog = self.dialog(design)
        self.assertEqual((dialog.stage_root / reference).read_bytes(), before)
        dialog.reject()
        self.assertEqual((self.project.parent / reference).read_bytes(), before)

    def test_manual_details_records_explicit_frame_rectangles(self):
        dialog = FurnitureDetails()
        self.dialogs.append(dialog)
        dialog.item_id.setText("Author.Lamp")
        dialog.name.setText("Animated lamp")
        dialog.kind.setText("lamp")
        dialog.rotations.setCurrentIndex(dialog.rotations.findData(2))
        dialog.rotation_bounds.setItem(1, 1, QTableWidgetItem("2"))
        dialog.rotation_bounds.setItem(1, 2, QTableWidgetItem("1"))
        dialog.add_frame([0, 0, 0, 16, 32, 180])
        dialog.add_frame([0, 16, 0, 16, 32, 220])
        dialog.save_details()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.result_definition["id"], "(F)Author.Lamp")
        self.assertEqual(dialog.result_definition["rotation_footprints"], {"1": [2, 1]})
        self.assertEqual([frame["duration_ms"] for frame in dialog.result_definition["frames"]], [180, 220])

    def test_selection_bar_height_stays_constant_and_tool_buttons_reflect_active_mode(self):
        dialog = self.dialog(self.furniture_design())
        dialog.show()
        self.app.processEvents()
        bar_height_before = dialog.selection_bar.height()
        self.assertTrue(dialog.move_tool.isChecked())
        self.assertFalse(dialog.draw_room_button.isChecked())
        # Place and select furniture -> selection_bar must not jump vertically
        dialog.catalog_list.setCurrentRow(0)
        dialog.tool.setCurrentIndex(dialog.tool.findData("place"))
        self.assertFalse(dialog.move_tool.isChecked())
        dialog.click_tile(6, 7)
        self.app.processEvents()
        self.assertTrue(bool(dialog.selected_furniture))
        self.assertEqual(dialog.selection_bar.height(), bar_height_before)
        # Switch through structural tools -> checkable state stays in sync
        dialog.draw_room_button.click()
        self.assertTrue(dialog.draw_room_button.isChecked())
        self.assertFalse(dialog.move_tool.isChecked())
        dialog.draw_hallway_button.click()
        self.assertTrue(dialog.draw_hallway_button.isChecked())
        self.assertFalse(dialog.draw_room_button.isChecked())
        dialog.draw_wall_button.click()
        self.assertTrue(dialog.draw_wall_button.isChecked())
        self.assertFalse(dialog.draw_hallway_button.isChecked())
        dialog.start_opening()
        self.assertTrue(dialog.opening_button.isChecked())
        self.assertFalse(dialog.draw_wall_button.isChecked())
        dialog.entrance_button.click()
        self.assertTrue(dialog.entrance_button.isChecked())
        self.assertFalse(dialog.opening_button.isChecked())
        # Deselect furniture -> selection_bar stays same fixed height
        dialog.select_furniture("")
        self.app.processEvents()
        self.assertEqual(dialog.selection_bar.height(), bar_height_before)

    def test_escape_closes_modal_editor_only_when_idle_and_empty_surfaces_show_onboarding(self):
        dialog = self.dialog()
        dialog.show()
        self.app.processEvents()
        # No surfaces loaded -> onboarding card visible, empty list hidden
        self.assertFalse(dialog.surface_welcome.isHidden())
        self.assertTrue(dialog.surface_list.isHidden())
        # First Escape cancels active tool instead of closing
        dialog.draw_room_button.click()
        dialog._handle_escape()
        self.assertEqual(dialog.tool.currentData(), "select")
        self.assertTrue(dialog.isVisible())
        # Second Escape while completely idle closes modal editor
        dialog._handle_escape()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)

    def test_canvas_resident_sprite_ghost_cache_opening_hover_key_and_palette_cache(self):
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        # 1. Spouse room renders resident walking sprite cleanly
        spouse_dialog = self.dialog(kind="spouse")
        sprite = self.root / "resident-sprite.png"
        Image.new("RGBA", (64, 128), (190, 95, 70, 255)).save(sprite)
        spouse_dialog.set_resident_sprite(sprite)
        self.assertFalse(spouse_dialog.canvas.resident_sprite.isNull())
        spouse_dialog.canvas.grab()
        # 2. Ghost preview pixmap is cached across repeated repaints
        from meetcute_core.interior_furniture import preview_frame
        design = self.furniture_design()
        design["catalog"][0]["frames"] = [{"rotation": 0, "rect": [0, 0, 16, 16], "duration_ms": 100}]
        design["catalog"][0] = attach_texture(design["catalog"][0], self.sheet, self.project.parent)
        dialog = self.dialog(design)
        item = dialog.draft.data["catalog"][0]
        with patch("meetcute.interior_canvas.preview_frame", wraps=preview_frame) as spy:
            first, _ = dialog.canvas._cached_ghost_sprite(item, 0)
            second, _ = dialog.canvas._cached_ghost_sprite(item, 0)
            self.assertFalse(first.isNull())
            self.assertFalse(second.isNull())
            self.assertEqual(spy.call_count, 1)
        # 3. Sub-tile mouse moves in opening mode do not re-render the interior map from disk
        from meetcute_core.interior_layout import partition_candidate
        from meetcute_core.interiors import render_interior
        room = dialog.draft.data["rooms"][0]
        dialog.draft.apply(partition_candidate(dialog.draft.data, room["id"], "horizontal", room["x"], room["y"] + 4, room["width"]))
        dialog.canvas.selected_partition_id = dialog.draft.data["partitions"][0]["id"]
        dialog.start_opening()
        scale = dialog.canvas.scale * 16
        with patch("meetcute.interior_canvas.render_interior", wraps=render_interior) as render_spy:
            for dx in (2, 5, 9):
                pos = QPointF((room["x"] + 3) * scale + dx, (room["y"] + 4) * scale + 3)
                event = QMouseEvent(
                    QMouseEvent.Type.MouseMove,
                    pos,
                    pos,
                    Qt.MouseButton.NoButton,
                    Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier,
                )
                dialog.canvas.mouseMoveEvent(event)
        self.assertEqual(render_spy.call_count, 1)
        # 4. InteriorPalette skips reloading unchanged atlas PNG on refresh
        dialog.load_atlas(self.sheet)
        with patch("meetcute.interior_editor.QPixmap", side_effect=AssertionError("should not reload unchanged atlas")):
            dialog.refresh()
        # 5. load_atlas rejects non-16px atlas dimensions cleanly
        invalid = self.root / "bad-atlas.png"
        Image.new("RGBA", (18, 18), (200, 100, 100, 255)).save(invalid)
        ok = dialog.load_atlas(invalid)
        self.assertFalse(ok)
        self.assertIn("16", dialog.status.text())
        self.assertEqual(dialog.status.property("tone"), "error")

    def test_architecture_panel_guards_missing_definition_and_refreshes_restored_atlas(self):
        from meetcute.architecture_panel import ArchitecturePanel
        from meetcute_core.interior_architecture import validate_architecture_definition
        atlas_path = self.root / "restored-atlas.png"
        piece = validate_architecture_definition({
            "id": "counter", "name": "Oak Counter", "category": "Kitchen",
            "placement": "floor", "width": 1, "height": 1,
            "layers": {"Buildings": [0]},
        }, 4)
        data = {
            "atlas": {"asset": "restored-atlas.png", "columns": 4, "tile_count": 4},
            "architecture_catalog": [piece],
            "architecture": [],
        }
        panel = ArchitecturePanel(self.root, InteriorEditor._configure_gallery)
        self.addCleanup(panel.deleteLater)
        # Missing atlas -> item rendered without icon
        with patch("meetcute.architecture_panel.architecture_rule_issues",
                   return_value=[{"placement_id": "p-orphan", "piece_id": "missing-piece", "message": "Missing piece"}]):
            panel.refresh(data)
        self.assertEqual(panel.catalog.count(), 1)
        self.assertTrue(panel.catalog.item(0).icon().isNull())
        # Guarded missing catalog lookup in issues list must not crash with StopIteration
        self.assertEqual(panel.issues_list.count(), 1)
        self.assertEqual(panel.issues_list.item(0).text(), "missing-piece")
        # Restoring atlas PNG refreshes icon via signature (root + atlas availability/mtime)
        Image.new("RGBA", (64, 16), (120, 160, 200, 255)).save(atlas_path)
        with patch("meetcute.architecture_panel.architecture_rule_issues", return_value=[]):
            panel.refresh(data)
        self.assertFalse(panel.catalog.item(0).icon().isNull())

    def test_interior_editor_polish_animation_hide_elide_cache_cap_dialog_height_and_tones(self):
        from PySide6.QtWidgets import QLabel
        from meetcute.interior_editor import _MAX_ICON_CACHE, _cache_put
        # 1. FurnitureDetails initial height fits 768px displays (<= 700px)
        details = FurnitureDetails()
        self.dialogs.append(details)
        self.assertLessEqual(details.size().height(), 700)
        # 2. Animation tab hint matches "Animate" toggle and timer pauses on hide / resumes on show
        dialog = self.dialog(self.furniture_design())
        anim_labels = [w.text() for w in dialog.advanced.findChildren(QLabel)]
        self.assertTrue(any("Use Animate above" in text for text in anim_labels))
        self.assertFalse(any("Play animation" in text for text in anim_labels))
        dialog.show()
        self.app.processEvents()
        dialog.play.setChecked(True)
        self.assertTrue(dialog.timer.isActive())
        dialog.hide()
        self.assertFalse(dialog.timer.isActive())
        dialog.show()
        self.app.processEvents()
        self.assertTrue(dialog.timer.isActive())
        dialog.play.setChecked(False)
        self.assertFalse(dialog.timer.isActive())
        dialog.hide()
        dialog.show()
        self.app.processEvents()
        self.assertFalse(dialog.timer.isActive())
        # 3. selection_bar is not fixed-height-clamped and selection_label elides with tooltip mirror
        self.assertGreater(dialog.selection_bar.maximumHeight(), dialog.selection_bar.minimumHeight())
        long_name = "An Extraordinarily Long Ornate Vintage Mahogany Reading Armchair With Velvet Cushions"
        dialog.selection_label.setFixedWidth(120)
        dialog.selection_label.setText(long_name)
        self.assertEqual(dialog.selection_label.text(), long_name)
        self.assertEqual(dialog.selection_label.toolTip(), long_name)
        self.assertNotEqual(dialog.selection_label.elided_text(), long_name)
        self.assertTrue(dialog.selection_label.elided_text().endswith("…"))
        # 4. review_architecture_placement guards missing piece definition cleanly
        dialog.draft.data["architecture"] = [{"id": "arch-1", "piece_id": "nonexistent", "room_id": "main", "x": 4, "y": 6}]
        with patch("meetcute.interior_editor.architecture_rule_issues", return_value=[]):
            dialog.review_architecture_placement("arch-1")
        # 5. Icon cache eviction caps at _MAX_ICON_CACHE (512)
        cache = {}
        for idx in range(_MAX_ICON_CACHE + 25):
            _cache_put(cache, f"k-{idx}", idx)
        self.assertEqual(len(cache), _MAX_ICON_CACHE)
        self.assertNotIn("k-0", cache)
        self.assertIn(f"k-{_MAX_ICON_CACHE + 24}", cache)
        # 6. Notice and access_notice semantic tones
        dialog.notice("Minor note", tone="warning")
        self.assertEqual(dialog.status.property("tone"), "warning")
        dialog.notice("Broken placement")
        self.assertEqual(dialog.status.property("tone"), "error")
        dialog.notice("")
        self.assertEqual(dialog.status.property("tone"), "")
        spouse = self.dialog(kind="spouse")
        with patch("meetcute.interior_editor.spouse_access_issues",
                   return_value=[{"level": "error", "field": "interior.spouse_stand", "message": "Blocked path"}]):
            spouse.refresh()
        self.assertFalse(spouse.access_notice.isHidden())
        self.assertEqual(spouse.access_notice.property("tone"), "error")


if __name__ == "__main__":
    unittest.main()
