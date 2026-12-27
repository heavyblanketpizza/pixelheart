"""Gift tooltips use local strings, preserve modded items and never edit a taste."""
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QHelpEvent
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QToolTip

from meetcute.gift_reactions import GiftReactionsPage
from meetcute.gifts_page import GiftsPage, vanilla_catalog
from meetcute_core.catalog import load_catalog
from meetcute_core.item_descriptions import _BASE_KEYS, describe_item, game_item_strings
from meetcute_core.projects import load_project, new_project, save_project
from tests.qt_support import QtTestCase
from tests.test_vanilla_story import dictionary_xnb


class _Connection(QObject):
    changed = Signal()

    def content_root(self):
        return self.root


class GiftDescriptionTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.xnb = self.root / "Strings" / "Objects.xnb"
        self.xnb.parent.mkdir()
        self.xnb.write_bytes(dictionary_xnb({
            "Acorn_Description": "Test acorn text.",
            "Aquamarine_Description": "Test crystal text.",
            "StardropTea_Description": "Test tea text.",
            "DriedFruit_Description": "Preserved {0}.",
        }))
        self.connection = _Connection()
        self.connection.root = self.root
        self.enterContext(patch("meetcute.gifts_page.game_connection", return_value=self.connection))

    def make_page(self):
        self.page = GiftsPage()
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.page.close)
        self.addCleanup(QToolTip.hideText)
        self.page.resize(850, 710)
        self.page.show()
        self.app.processEvents()
        return self.page

    def item(self, taste, key):
        group = self.page.groups[taste]
        for i in range(group.count()):
            item = group.item(i)
            if self.page.key(item.data(Qt.ItemDataRole.UserRole)) == key:
                return item
        self.fail(f"Missing {key} in {taste}")

    def test_all_gifts_have_localization_keys_and_flavored_items_use_generic_ingredients(self):
        self.assertEqual(len(_BASE_KEYS), 807)
        for item in vanilla_catalog()["items"]:
            self.assertTrue(_BASE_KEYS[item["id"]].endswith("_Description"))
        self.assertEqual(_BASE_KEYS["MysteryBox"], _BASE_KEYS["GoldenMysteryBox"])
        strings = game_item_strings(self.root)
        self.assertEqual(describe_item("DriedFruit", {}, strings)[1], "Preserved fruit.")
        self.assertIs(strings, game_item_strings(self.root))
        self.assertNotIn("Modded", describe_item("930", {"name": "Other"}, strings)[0])

    def test_real_viewport_help_event_shows_game_description_without_selection_or_edits(self):
        page = self.make_page()
        changed = QSignalSpy(page.changed)
        group = page.groups["dislike"]
        item = self.item("dislike", "309")
        pt = group.visualItemRect(item).center()
        self.assertIs(group.itemAt(pt), item)
        viewport = group.viewport()
        self.app.sendEvent(viewport, QHelpEvent(QEvent.Type.ToolTip, pt, viewport.mapToGlobal(pt)))
        self.assertEqual(QToolTip.text(), item.toolTip())
        self.assertIn("Test acorn text.", item.toolTip())
        self.assertNotIn("Game default", item.toolTip())
        self.assertNotIn("<small>", item.toolTip())
        self.assertNotIn("Base game item", item.toolTip())
        self.assertNotIn("(O)309", item.toolTip())
        self.assertNotIn("Dislike", item.toolTip())
        self.assertIn("Dislike", item.data(Qt.ItemDataRole.AccessibleTextRole))
        self.assertIn("Test acorn text.", item.data(Qt.ItemDataRole.AccessibleDescriptionRole))
        self.assertFalse(group.selectedItems())
        self.assertEqual(changed.count(), 0)
        self.assertIsNone(page.catalog_snapshot())
        page.assign_items(["(O)309"], "love")
        tip = self.item("love", "309").toolTip()
        self.assertIn("Test acorn text.", tip)
        self.assertNotIn("Your choice", tip)
        self.assertNotIn("<small>", tip)
        self.assertNotIn("Love", tip)
        self.assertEqual(page.selected_name.toolTip(), tip)
        self.assertNotIn("Modded", tip)
        page.search.setText("Stardrop Tea")
        self.assertIn("Test tea text.", page.special_notice.toolTip())

    def test_imported_descriptions_override_the_base_by_id_and_survive_reopen(self):
        page = self.make_page()
        path = self.root / "Data_Objects.json"
        path.write_text(json.dumps({
            "62": {"Name": "Aquamarine", "Category": -2, "Description": "Different in this export."},
            "309": {"Name": "Acorn", "Category": -74},
            "Example.Seed": {"Name": "Acorn", "Category": -74, "Description": "<img src='bad'> & seeds"},
            "Example.Flower": {"Name": "Bloom", "Category": -80,
                               "Description": "[LocalizedText Strings\\Objects:Example_Bloom]"},
            "Example.Missing": {"Name": "Unknown", "Category": -79},
        }))
        (self.root / "Strings_Objects.json").write_text(json.dumps({"Example_Bloom": "A midnight bloom."}))
        doc = new_project()
        doc["item_catalog"] = load_catalog(path)
        self.assertNotIn("Test acorn text.", json.dumps(doc))
        saved = save_project(doc, self.root / "copy" / "character.json")
        page.load_catalog_snapshot(load_project(saved)["item_catalog"])
        original = self.item("dislike", "309").toolTip()
        self.assertNotIn("<small>", original)
        self.assertIn("Test acorn text.", original)
        gem = self.item("like", "62").toolTip()
        self.assertNotIn("<small>", gem)
        self.assertIn("Different in this export.", gem)
        self.assertNotIn("Test crystal text.", gem)
        mod = self.item("neutral", "Example.Seed").toolTip()
        self.assertIn("<small>Modded</small>", mod)
        self.assertIn("&lt;img", mod)
        self.assertNotIn("<img", mod)
        self.assertNotIn("Test acorn text.", mod)
        page.assign_items(["(O)Example.Seed"], "love")
        self.assertEqual(mod, self.item("love", "Example.Seed").toolTip())
        self.assertIn("No description", self.item("neutral", "Example.Missing").toolTip())
        self.assertIn("A midnight bloom.", self.item("neutral", "Example.Flower").toolTip())
        reactions = GiftReactionsPage(type("Window", (), {"gifts": page})())
        self.addCleanup(reactions.deleteLater)
        reactions.select_gift("Example.Flower")
        self.assertIn("A midnight bloom.", reactions.subjects.currentItem().toolTip())
        page.load_catalog_snapshot(None)
        self.assertIn("Test crystal text.", self.item("like", "62").toolTip())
        self.assertNotIn("Modded", self.item("love", "Example.Seed").toolTip())

    def test_connection_refresh_keeps_selection_and_does_not_mutate_the_project(self):
        page = self.make_page()
        self.item("like", "62").setSelected(True)
        before = page.dump()
        changed = QSignalSpy(page.changed)
        for root in (None, self.root):
            self.connection.root = root
            self.connection.changed.emit()
            item = self.item("like", "62")
            self.assertTrue(item.isSelected())
            self.assertIn("Test crystal text." if root else "Connect Stardew Valley", item.toolTip())
        self.xnb.write_bytes(b"invalid XNB")
        self.connection.changed.emit()
        self.assertNotIn("Test crystal text.", self.item("like", "62").toolTip())
        self.assertEqual(page.dump(), before)
        self.assertEqual(changed.count(), 0)
