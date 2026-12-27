"""Actual gift widgets keep local preview sprites separate from gift identity."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QDialog, QListWidget, QPushButton

from meetcute.gifts_page import GIFT_MIME, GiftsPage, ItemIconsDialog
from meetcute.item_icons import ItemIconStore, export_filename
from tests.qt_support import QtTestCase


class GiftIconUITests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.exports = self.root / "patch export"
        self.exports.mkdir()
        self.cache = self.root / "cache"
        self.store = ItemIconStore(self.cache)

        with patch("meetcute.gifts_page.ItemIconStore", return_value=self.store):
            self.page = GiftsPage()
        self.addCleanup(self.page.deleteLater)
        self.page.resize(1100, 760)
        self.page.show()
        self.app.processEvents()
        self.record = {"id": "Example.Mod_Coffee", "name": "Mod Coffee", "category": -7,
                       "category_name": "Cooking", "icon": {"texture": "Mods/Example/Objects", "index": 1}}

    def set_custom_catalog(self):
        self.page.load_catalog_snapshot({
            "format": "meetcute-item-catalog", "version": 1, "label": "Test mod objects",
            "source": "content-patcher-export", "imported_at": "2026-09-19T00:00:00Z",
            "items": [self.record], "warnings": [],
        })

    def write_test_atlas(self):

        image = QImage(32, 16, QImage.Format.Format_ARGB32)
        image.fill(QColor("red"))
        for x in range(16, 32):
            for y in range(16):
                image.setPixelColor(x, y, QColor("blue"))
        path = self.exports / export_filename(self.record["icon"]["texture"])
        self.assertTrue(image.save(str(path), "PNG"))
        return path

    @staticmethod
    def icon_color(item):
        return item.icon().pixmap(48, 48).toImage().pixelColor(24, 24).name()

    def dialog(self):
        dialog = ItemIconsDialog(self.store, [self.record], self.page)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_default_library_and_each_allocation_use_icon_mode_and_nonnull_icons(self):
        self.assertEqual(sum(group.count() for group in self.page.groups.values()), 636)
        self.assertTrue(all(not group.item(row).icon().isNull()
                            for group in self.page.groups.values() for row in range(group.count())))
        for taste, item_id in zip(self.page.lists, ("395", "421", "66", "24")):
            self.assertTrue(self.page.assign_items([item_id], taste))
            target = self.page.lists[taste]
            self.assertEqual(target.viewMode(), QListWidget.ViewMode.IconMode)
            self.assertFalse(target.item(0).icon().isNull())
            self.assertEqual(target.item(0).data(Qt.ItemDataRole.UserRole), "(O)" + item_id)
        self.assertEqual(self.page.library.viewMode(), QListWidget.ViewMode.IconMode)
        self.assertFalse(self.cache.exists())

    def test_assign_button_and_texture_import_keep_ids_and_refresh_both_views(self):
        self.set_custom_catalog()
        self.write_test_atlas()
        self.page.library.item(0).setSelected(True)
        QTest.mouseClick(self.page.taste_buttons["love"], Qt.MouseButton.LeftButton)
        self.assertEqual(self.page.dump()["love"], ["(O)Example.Mod_Coffee"])
        assignment_before = self.page.dump()
        changed = QSignalSpy(self.page.changed)

        def choose_and_close(dialog):
            with patch("meetcute.gifts_page.QFileDialog.getExistingDirectory", return_value=str(self.exports)):
                dialog.choose_folder()
            self.assertIn("1 textures imported; 1 item sprites available", dialog.status.text())
            dialog.reject()
            return QDialog.DialogCode.Rejected

        with patch.object(ItemIconsDialog, "exec", choose_and_close):
            self.page.import_icons()
        self.assertEqual(self.page.library.count(), 0)
        self.assertEqual(self.icon_color(self.page.lists["love"].item(0)), "#0000ff")
        self.assertEqual(self.page.dump(), assignment_before)
        self.assertEqual(changed.count(), 0)
        self.assertIn("Game sprites: 1 of 1", self.page.icon_status.text())
        self.assertNotIn(str(self.cache), json.dumps(self.page.catalog_snapshot()))

    def test_drag_uses_displayed_icon_and_qualified_id_payload(self):
        self.set_custom_catalog()
        self.write_test_atlas()
        self.store.import_folder(self.exports, [self.record])
        self.page.render()
        self.page.library.item(0).setSelected(True)
        captured = {}

        class Drag:
            def __init__(self, source):
                captured["source"] = source

            def setMimeData(self, mime):
                captured["mime"] = mime

            def setPixmap(self, pixmap):
                captured["pixmap"] = pixmap

            def setHotSpot(self, point):
                captured["hotspot"] = point

            def exec(self, *args):
                captured["actions"] = args

        with patch("meetcute.gifts_page.QDrag", Drag):
            self.page.library.startDrag(Qt.DropAction.MoveAction)
        self.assertIs(captured["source"], self.page.library)
        self.assertEqual(json.loads(bytes(captured["mime"].data(GIFT_MIME))), ["(O)Example.Mod_Coffee"])
        center = captured["pixmap"].rect().center()
        self.assertEqual(captured["pixmap"].toImage().pixelColor(center).name(), "#0000ff")
        self.assertEqual(captured["pixmap"].size(), self.page.library.iconSize())
        self.assertEqual((captured["hotspot"].x(), captured["hotspot"].y()),
                         (self.page.library.iconSize().width() // 2, self.page.library.iconSize().height() // 2))

    def test_dialog_copy_commands_uses_exact_readonly_texture_commands(self):
        dialog = self.dialog()
        self.assertTrue(dialog.commands.isReadOnly())
        copy_button = next(button for button in dialog.findChildren(QPushButton) if button.text() == "Copy commands")
        QTest.mouseClick(copy_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.app.clipboard().text(), 'patch export "Mods/Example/Objects" image')
        self.assertIn("Commands copied", dialog.status.text())
        self.assertFalse(self.cache.exists())

    def test_dialog_reports_missing_unreadable_and_failed_folder_imports(self):
        dialog = self.dialog()
        with patch("meetcute.gifts_page.QFileDialog.getExistingDirectory", return_value=str(self.exports)):
            dialog.choose_folder()
        self.assertIn("0 textures imported; 0 item sprites available", dialog.status.text())
        self.assertIn("1 textures were missing or unreadable", dialog.status.text())
        path = self.exports / export_filename(self.record["icon"]["texture"])
        path.write_text("not PNG")
        with patch("meetcute.gifts_page.QFileDialog.getExistingDirectory", return_value=str(self.exports)):
            dialog.choose_folder()
        self.assertIn("must be a PNG", dialog.status.text())
        with patch("meetcute.gifts_page.QFileDialog.getExistingDirectory", return_value=str(self.root / "missing")):
            dialog.choose_folder()
        self.assertIn("Could not load item icons", dialog.status.text())
        self.assertFalse(self.cache.exists())

    def test_cancel_does_not_import_or_write_and_legacy_metadata_is_explained(self):
        dialog = self.dialog()
        with patch("meetcute.gifts_page.QFileDialog.getExistingDirectory", return_value=""), \
                patch.object(self.store, "import_folder") as import_folder:
            dialog.choose_folder()
        import_folder.assert_not_called()
        dialog.reject()
        self.assertFalse(self.cache.exists())
        legacy = ItemIconsDialog(self.store, [{"id": "395", "name": "Coffee"}], self.page)
        self.addCleanup(legacy.deleteLater)
        self.assertEqual(legacy.commands.toPlainText(), "")
        self.assertIn("no sprite references", legacy.status.text())

    def test_conversations_owns_reactions_and_gift_edits_preserve_them(self):
        self.assertNotIn("reactions", self.page.dump())
        self.assertEqual(self.page.item_list_button.text(), "Item list")
        self.assertFalse(self.page.taste_buttons["love"].isEnabled())
        self.assertFalse(hasattr(self.page, "reaction_fields"))
        changes = QSignalSpy(self.page.changed)
        reactions = {"love": "Best gift ever!$l", "neutral": "Oh, thank you."}
        self.page.load({"reactions": reactions})
        self.assertEqual(changes.count(), 0)
        self.page.assign_items(["395"], "love")
        self.assertEqual(self.page.dump()["reactions"], reactions)
        self.assertEqual(changes.count(), 1)

    def test_keyboard_shortcuts_assign_and_clear_and_identical_loads_skip_rebuild(self):
        self.set_custom_catalog()
        self.page.library.item(0).setSelected(True)
        self.assertTrue(self.page.taste_buttons["love"].isEnabled())
        QTest.keyClick(self.page.library, Qt.Key.Key_1)
        self.assertEqual(self.page.dump()["love"], ["(O)Example.Mod_Coffee"])
        self.page.lists["love"].item(0).setSelected(True)
        QTest.keyClick(self.page.lists["love"], Qt.Key.Key_4)
        self.assertEqual(self.page.dump()["hate"], ["(O)Example.Mod_Coffee"])
        self.page.lists["hate"].item(0).setSelected(True)
        QTest.keyClick(self.page.lists["hate"], Qt.Key.Key_Delete)
        self.assertEqual(self.page.dump()["hate"], [])

        snapshot = self.page.catalog_snapshot()
        gifts = self.page.dump()
        with patch.object(self.page, "_index_catalog") as index_mock, patch.object(self.page, "render") as render_mock:
            self.page.load_catalog_snapshot(snapshot)
            self.page.load(gifts)
        index_mock.assert_not_called()
        render_mock.assert_not_called()

    def test_personal_neutral_is_editable_and_preserved_by_presets(self):
        # Reassigning items from original["neutral"] prunes neutral and drops empty neutral.
        self.page.load({
            "love": [], "like": [], "dislike": [], "hate": [],
            "neutral": ["(O)74", "(O)395"],
        })
        self.assertEqual(self.page.dump()["neutral"], ["(O)74", "(O)395"])
        self.assertTrue(self.page.assign_items(["(O)74"], "love"))
        self.assertEqual(self.page.dump()["neutral"], ["(O)395"])
        self.assertTrue(self.page.assign_items(["(O)395"], "like"))
        self.assertNotIn("neutral", self.page.dump())

        self.page.load({"neutral": ["(O)395"]})
        self.assertTrue(self.page.apply_preset())
        self.assertEqual(self.page.memberships()["395"], "neutral")
        self.page.undo()
        self.assertEqual(self.page.dump()["neutral"], ["(O)395"])

    def test_icon_import_search_debounce_and_crisp_icons(self):
        import sys
        # ItemIconsDialog importing 0 textures skips _index_catalog.
        with patch.object(ItemIconsDialog, "exec", return_value=QDialog.DialogCode.Rejected), \
                patch.object(self.page, "_index_catalog") as index_mock:
            self.page.import_icons()
        index_mock.assert_not_called()

        # Interactive search typing is debounced (~80ms) while setText remains immediate.
        with patch.object(self.page, "_filter_changed", wraps=self.page._filter_changed) as render_lib:
            self.page.search.setFocus()
            QTest.keyClicks(self.page.search, "Cof")
            self.assertEqual(render_lib.call_count, 0)
            self.wait_until(lambda: render_lib.call_count == 1)
        self.page.search.clear()

        # Crisp integer-scaled icons: 32px at 1x DPR, 64px at 2x DPR.
        with patch.object(self.page, "devicePixelRatioF", return_value=1.0), \
                patch.object(self.page.icon_store, "icon", wraps=self.page.icon_store.icon) as icon_call:
            self.page.item_icon("(O)74")
            self.assertEqual(icon_call.call_args.kwargs.get("size"), 32)
        with patch.object(self.page, "devicePixelRatioF", return_value=2.0), \
                patch.object(self.page.icon_store, "icon", wraps=self.page.icon_store.icon) as icon_call:
            self.page.item_icon("(O)74")
            self.assertEqual(icon_call.call_args.kwargs.get("size"), 64)

        # Bottom breathing room and platform modifier hint.
        self.assertGreaterEqual(self.page.layout().contentsMargins().bottom(), 10)
        expected_mod = "Cmd-click" if sys.platform == "darwin" else "Ctrl-click"
        self.assertIn(expected_mod, self.page.keyboard_hint.text())

    def test_signature_item_tile_subtitle_never_elides(self):
        from meetcute.gifts_page import SIGNATURE_ROLE, _tile_display_lines
        from meetcute_core.projects import new_project

        doc = new_project()
        doc["character"]["name"] = "Maren"
        doc["character"]["custom_items"] = [
            {
                "id": "ci-tea",
                "slug": "silverleaf_tea",
                "display_name": "Silverleaf Frost Tea",
                "description": "Steeped with winter pine.",
                "category": -7,
                "item_type": "Cooking",
                "price": 240,
                "edibility": 30,
                "is_drink": True,
                "placeholder": True,
                "gift_taste": "love",
            }
        ]
        doc["character"]["gifts"] = {
            "love": ["{{ModId}}_silverleaf_tea"],
            "like": [],
            "dislike": [],
            "hate": [],
        }
        self.page.load_document(doc)
        love_list = self.page.groups["love"]
        tile = next(
            love_list.item(i)
            for i in range(love_list.count())
            if self.page.key(love_list.item(i).data(Qt.ItemDataRole.UserRole)) == "{{ModId}}_silverleaf_tea"
        )
        self.assertTrue(bool(tile.data(SIGNATURE_ROLE)))
        metrics = love_list.fontMetrics()
        for tile_width in (74, 80, 84):
            text_w = tile_width - 6
            lines = _tile_display_lines(tile.text(), metrics, text_w, is_signature=True)
            self.assertEqual(len(lines), 2)
            self.assertEqual(lines[1], "Signature")
            self.assertNotIn("…", lines[1])
            self.assertNotIn("...", lines[1])
            self.assertLessEqual(metrics.horizontalAdvance(lines[1]), text_w)


if __name__ == "__main__":
    unittest.main()
