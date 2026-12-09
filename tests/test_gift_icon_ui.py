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
        self.assertEqual(self.page.library.count(), 637)
        self.assertTrue(all(not self.page.library.item(row).icon().isNull()
                            for row in range(self.page.library.count())))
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
        self.assertEqual(self.icon_color(self.page.library.item(0)), "#0000ff")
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

    def test_custom_gift_reactions_round_trip_and_omit_empty_dict(self):
        self.assertNotIn("reactions", self.page.dump())
        self.assertEqual(self.page.item_list_button.text(), "Item list")
        self.assertNotIn("▾", self.page.item_list_button.text())
        self.assertFalse(self.page.taste_buttons["love"].isEnabled())

        changed = QSignalSpy(self.page.changed)
        self.page.reactions_toggle.click()
        self.assertFalse(self.page.reactions_panel.isHidden())
        self.page.reaction_fields["love"].setText("Best gift ever!$l")
        self.page.reaction_fields["neutral"].setText("Oh, thank you.")
        self.assertEqual(changed.count(), 2)
        dumped = self.page.dump()
        self.assertEqual(dumped["reactions"], {"love": "Best gift ever!$l", "neutral": "Oh, thank you."})

        self.page.reaction_fields["hate"].setText("No/thanks")
        self.assertTrue(self.page.reaction_fields["hate"].property("error"))
        self.assertFalse(self.page.reactions_error.isHidden())
        self.page.reaction_fields["hate"].clear()
        self.assertFalse(self.page.reaction_fields["hate"].property("error"))

        reloaded = GiftsPage()
        self.addCleanup(reloaded.deleteLater)
        reload_spy = QSignalSpy(reloaded.changed)
        reloaded.load(dumped)
        self.assertEqual(reload_spy.count(), 0)
        self.assertEqual(reloaded.reaction_fields["love"].text(), "Best gift ever!$l")
        self.assertEqual(reloaded.reaction_fields["neutral"].text(), "Oh, thank you.")
        self.assertEqual(reloaded.dump()["reactions"], dumped["reactions"])

        reloaded.reaction_fields["love"].clear()
        reloaded.reaction_fields["neutral"].clear()
        self.assertNotIn("reactions", reloaded.dump())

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

    def test_neutral_pruning_shared_clear_disable_token_validation_debounce_zero_import_and_crisp_icons(self):
        import sys
        # 1. Reassigning items from original["neutral"] prunes neutral and drops empty neutral.
        self.page.load({
            "love": [], "like": [], "dislike": [], "hate": [],
            "neutral": ["(O)74", "(O)395"],
        })
        self.assertEqual(self.page.dump()["neutral"], ["(O)74", "(O)395"])
        self.assertTrue(self.page.assign_items(["(O)74"], "love"))
        self.assertEqual(self.page.dump()["neutral"], ["(O)395"])
        self.assertTrue(self.page.assign_items(["(O)395"], "like"))
        self.assertNotIn("neutral", self.page.dump())

        # Preset application also prunes neutral, and undo_preset restores it.
        self.page.load({
            "love": [], "like": [], "dislike": [], "hate": [],
            "neutral": ["(O)395"],
        })
        self.assertTrue(self.page.apply_preset())
        if "395" in self.page.memberships():
            self.assertNotIn("neutral", self.page.dump())
            self.assertTrue(self.page.undo_preset())
            self.assertEqual(self.page.dump()["neutral"], ["(O)395"])

        # 2. clear_buttons[taste] is disabled with tooltip when only shared defaults are selected.
        self.page.load({"love": [], "like": [], "dislike": [], "hate": []})
        self.page.show_game_defaults.setChecked(True)
        love_list = self.page.lists["love"]
        self.assertGreater(love_list.count(), 0)
        love_list.item(0).setSelected(True)
        self.assertFalse(self.page.clear_buttons["love"].isEnabled())
        self.assertIn("Shared", self.page.clear_buttons["love"].toolTip())
        self.assertTrue(self.page.assign_items(["(O)74"], "love"))
        love_list.clearSelection()
        love_list.item(0).setSelected(True)
        self.assertTrue(self.page.clear_buttons["love"].isEnabled())

        # 3. Gift reaction validation rejects Content Patcher {{ tokens alongside '/'.
        self.page.reaction_fields["love"].setText("Hi {{Player}}!")
        self.assertTrue(self.page.reaction_fields["love"].property("error"))
        self.assertFalse(self.page.reactions_error.isHidden())
        self.assertIn("{{", self.page.reactions_error.text())
        self.page.reaction_fields["love"].clear()
        self.assertFalse(self.page.reaction_fields["love"].property("error"))
        self.assertTrue(self.page.reactions_error.isHidden())

        # 4. ItemIconsDialog importing 0 textures skips _index_catalog.
        with patch.object(ItemIconsDialog, "exec", return_value=QDialog.DialogCode.Rejected), \
                patch.object(self.page, "_index_catalog") as index_mock:
            self.page.import_icons()
        index_mock.assert_not_called()

        # 5. Interactive search typing is debounced (~80ms) while setText remains immediate.
        with patch.object(self.page, "render_library", wraps=self.page.render_library) as render_lib:
            self.page.search.setFocus()
            QTest.keyClicks(self.page.search, "Cof")
            self.assertEqual(render_lib.call_count, 0)
            self.wait_until(lambda: render_lib.call_count == 1)
        self.page.search.clear()

        # 6. Crisp integer-scaled icons: 32px at 1x DPR, 64px at 2x DPR.
        with patch.object(self.page, "devicePixelRatioF", return_value=1.0), \
                patch.object(self.page.icon_store, "icon", wraps=self.page.icon_store.icon) as icon_call:
            self.page.item_icon("(O)74")
            self.assertEqual(icon_call.call_args.kwargs.get("size"), 32)
        with patch.object(self.page, "devicePixelRatioF", return_value=2.0), \
                patch.object(self.page.icon_store, "icon", wraps=self.page.icon_store.icon) as icon_call:
            self.page.item_icon("(O)74")
            self.assertEqual(icon_call.call_args.kwargs.get("size"), 64)

        # 7. Bottom breathing room and platform modifier hint.
        self.assertGreaterEqual(self.page.layout().contentsMargins().bottom(), 10)
        expected_mod = "Cmd-click" if sys.platform == "darwin" else "Ctrl-click"
        self.assertIn(expected_mod, self.page.keyboard_hint.text())


if __name__ == "__main__":
    unittest.main()
