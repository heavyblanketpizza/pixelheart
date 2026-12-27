"""Gifts and Conversations share one lossless project and undo history."""
from copy import deepcopy
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QSettings, QSize, Qt, QUrl
from PySide6.QtWidgets import QApplication, QListWidgetItem
from PIL import Image

from meetcute.app import MainWindow
from meetcute.designer_panel import _receipt_href
from meetcute_core.projects import load_project, new_project, save_project
from meetcute_designer.tools import run_tool
from tests.designer_support import NULL_WHEN
from tests.qt_support import QtTestCase


class GiftWorkspaceTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
        for module in ("meetcute.interior_editor", "meetcute.game_import"):
            self.enterContext(patch(f"{module}.game_import_settings", return_value=settings))
        self.window = MainWindow(auto_download_icons=False, preload_story=False)
        self.path = root / "project" / "character.json"
        self.legacy = new_project()
        char = self.legacy["character"]
        char["gifts"] = {
            "love": ["Coffee", "(O)74"], "like": ["216"], "dislike": ["(O)330"],
            "hate": ["(O)178"], "neutral": ["(O)309"], "extension": {"note": "keep me"},
            "reactions": {"love": "For me?$h#$b#Thank you, @.", "like": "Nice!", "dislike": "Oh.",
                          "hate": "Ugh!$a", "neutral": "Thanks."},
        }
        char["dialogues"].extend([
            {"id": "oak", "trigger": "AcceptGift_(O)309", "text": "An oak!$h", "note": "Imported"},
            {"id": "monday", "trigger": "Mon", "text": "Monday morning.", "alternatives": {"note": "legacy data"}},
            {"id": "birthday", "trigger": "AcceptBirthdayGift_Positive", "text": "You remembered!"},
            {"id": "mod", "trigger": "AcceptGift_(O)Example.Mod_Seed", "text": "A seed!#$b#Thanks."},
            {"id": "tag", "trigger": "AcceptGift_category_fruit", "text": "I love fruit."},
            {"id": "tuesday", "trigger": "Tue", "text": "Good afternoon."},
        ])
        self.window.load_document(load_project(save_project(self.legacy, self.path)))
        self.page = self.window.gift_reactions

    def tearDown(self):
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def assert_matches(self, expected):
        self.window.collect()
        for key in ("gifts", "dialogues"):
            self.assertEqual(self.window.document["character"][key], expected["character"][key])

    def reopen(self):
        self.window.collect()
        saved = save_project(self.window.document, self.path)
        self.window.load_document(load_project(saved))

    def test_open_browse_and_resave_keep_legacy_choices_ids_order_and_commands(self):
        self.assertEqual([row["trigger"] for row in self.window.dialogue.records], ["Introduction", "Mon", "Tue"])
        self.assertEqual(self.page.dialogue_count, 4)
        for record in ("oak", "birthday", "mod", "tag"):
            self.window.open_gift_reactions(record_id=record)
            self.page.add()
        self.window.open_gift_reactions(taste="love")
        self.page.add()
        self.assertFalse(self.window.dirty)
        self.assert_matches(self.legacy)
        self.reopen()
        self.assert_matches(self.legacy)
        self.assertMatches_love = self.legacy["character"]["gifts"]["reactions"]["love"]
        self.assertEqual(self.page.text.toPlainText(), "For me?\n--- Next box ---\nThank you, {Farmer}.")
        self.assertEqual(self.page.canonical_text(), self.assertMatches_love)
        self.page.raw_code_toggle.setChecked(True)
        self.assertEqual(self.page.text.toPlainText(), self.assertMatches_love)
        self.page.raw_code_toggle.setChecked(False)
        self.assertFalse(self.window.dirty)

    def test_preferences_and_new_alternatives_survive_undo_and_save_independently(self):
        expected = deepcopy(self.legacy)
        char = expected["character"]
        self.window.open_gift_reactions(record_id="oak")
        self.page.add()
        self.page.text.setPlainText("I'll plant it.")
        char["dialogues"][1]["alternatives"] = ["I'll plant it."]
        self.window.open_section("gifts")
        self.window.gifts.assign_items(["(O)309"], "love")
        self.window.project_history.undo()
        self.assert_matches(expected)
        self.window.project_history.redo()
        char["gifts"].pop("neutral")
        char["gifts"]["love"].append("(O)309")
        self.assert_matches(expected)
        self.window.open_gift_reactions(taste="love")
        self.page.add()
        self.page.text.setPlainText("My favorite!")
        reactions = char["gifts"]["reactions"]
        reactions["love"] = [reactions["love"], "My favorite!"]
        self.window.open_gift_reactions(record_id="birthday")
        self.page.add()
        self.page.text.setPlainText("What a birthday!")
        char["dialogues"][3]["alternatives"] = ["What a birthday!"]
        self.reopen()
        self.assert_matches(expected)
        self.assertEqual(self.window.gifts.effective_memberships()["309"], "love")
        self.window.gifts.show_presets()
        self.window.gifts.apply_preset()
        self.window.project_history.undo()
        self.assert_matches(expected)

    def test_validation_jumps_to_the_exact_alternative_and_everyday_row(self):
        self.window.open_gift_reactions(taste="love")
        self.page.add()
        self.page.text.setPlainText("A/B")
        self.window.open_gift_reactions(record_id="oak")
        self.page.add()
        self.page.text.setPlainText("{{Year}}")
        self.page.select_taste("hate")
        issues = self.window.validate_project()
        for field, text in [("gifts.reactions.love", "A/B"), ("dialogues.1", "{{Year}}")]:
            item = QListWidgetItem()
            issue = next(issue for issue in issues if issue["field"] == field)
            item.setData(Qt.ItemDataRole.UserRole, issue)
            self.window.export_page.open_issue(item)
            self.assertEqual(self.window.dialogue_tabs.currentIndex(), self.window.gift_reactions_tab)
            self.assertEqual(self.page.replies.currentRow(), 1)
            self.assertEqual(self.page.text.toPlainText(), text)
        item.setData(Qt.ItemDataRole.UserRole, {"field": "dialogues.6"})
        self.window.export_page.open_issue(item)
        self.assertEqual(self.window.dialogue_tabs.currentIndex(), 0)
        self.assertEqual(self.window.dialogue.fields["text"].toPlainText(), "Good afternoon.")

    def test_designer_reply_only_edits_keep_tastes_and_link_to_the_correct_editor(self):
        w = self.window
        outcome = run_tool("set_gifts", w.document, {
            "love": None, "like": None, "neutral": None, "dislike": None, "hate": None,
            "reactions": {"like": ["Lovely.", "Thank you!"]},
        })
        w.apply_designer_change(outcome.document, outcome.receipt)
        w.designer._anchor_clicked(QUrl(_receipt_href(outcome.receipt)))
        self.assertEqual(w.dialogue_tabs.currentIndex(), w.gift_reactions_tab)
        self.assertEqual(self.page.text.toPlainText(), "Lovely.")
        expected = deepcopy(self.legacy)
        expected["character"]["gifts"]["reactions"]["like"] = ["Lovely.", "Thank you!"]
        self.assert_matches(expected)
        outcome = run_tool("write_dialogue", w.document, {"mode": "replace", "lines": [{
            "when": {**NULL_WHEN, "occasion": "gift", "item": "309"}, "text": ["An oak!", "A seed!"],
        }]})
        w.apply_designer_change(outcome.document, outcome.receipt)
        w.designer._anchor_clicked(QUrl(_receipt_href(outcome.receipt)))
        self.assertEqual(w.dialogue_tabs.currentIndex(), w.gift_reactions_tab)
        self.assertEqual(self.page.text.toPlainText(), "An oak!")
        self.assertEqual(self.page.replies.count(), 2)
        w.project_history.undo()
        self.assert_matches(expected)

    def test_reaction_editor_reflows_with_designer_without_horizontal_scroll(self):
        self.window.show()
        self.window.designer.show()
        self.window.open_gift_reactions(record_id="oak")
        self.page.add()
        self.page.text.setPlainText("Growing a forest?")
        for width in (1020, 1150, 1400):
            with self.subTest(width=width):
                self.window.resize(width, 740)
                for _ in range(4):
                    self.app.processEvents()
                scroll = self.window.dialogue_tabs.currentWidget()
                self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
                tabs = self.window.dialogue_tabs.tabBar()
                self.assertGreaterEqual(tabs.tabRect(0).left(), 0)
                self.assertLess(tabs.tabRect(self.window.gift_reactions_tab).right(), tabs.width())
                self.assertGreater(self.page.text.width(), 210)
                self.assertEqual(self.page.text.toPlainText(), "Growing a forest?")

    def test_gifts_page_hosts_custom_items_subtab_syncs_conflicts_and_routes_anchors(self):
        from PySide6.QtTest import QSignalSpy
        from meetcute.gifts_page import GiftsPage

        gifts_page = GiftsPage(auto_download=False)
        self.addCleanup(gifts_page.deleteLater)
        self.assertEqual(gifts_page.subtabs.count(), 2)
        self.assertEqual(gifts_page.subtabs.tabText(0), "Gift tastes")
        # Remember && escaping for Qt tab titles
        self.assertIn("&&", gifts_page.subtabs.tabText(1))
        self.assertEqual(gifts_page.active_subtab(), "tastes")

        designer_prompts = []
        gen_requests = []
        unlock_requests = []
        gifts_page.openDesignerRequested.connect(designer_prompts.append)
        gifts_page.generateItemArtworkRequested.connect(lambda iid, desc: gen_requests.append((iid, desc)))
        gifts_page.createUnlockLetterRequested.connect(lambda key, kind: unlock_requests.append((key, kind)))
        ctx_spy = QSignalSpy(gifts_page.contextChanged)

        doc = new_project()
        doc["character"]["name"] = "Maren"
        doc["character"]["gifts"] = {
            "love": ["(O)74"],
            "like": ["(O)395", "custom:silverleaf_tea"],
            "dislike": [],
            "hate": [],
        }
        doc["character"]["custom_items"] = [
            {
                "id": "item-tea",
                "slug": "silverleaf_tea",
                "display_name": "Silverleaf Tea",
                "description": "Steeped with winter citrus.",
                "category": -7,
                "item_type": "Cooking",
                "price": 240,
                "edibility": 30,
                "is_drink": True,
                "placeholder": True,
                "gift_taste": "love",
            }
        ]
        doc["character"]["custom_recipes"] = [
            {
                "id": "rec-tea",
                "item_id": "item-tea",
                "recipe_kind": "cooking",
                "display_name": "Silverleaf Tea",
                "ingredients": [["815", 1]],
                "yield_count": 1,
                "unlock_mode": "mail",
                "unlock_hearts": 3,
                "station": "Home",
            }
        ]
        gifts_page.load_document(doc, project_file=self.path)
        frag = gifts_page.workspace_context_fragment()
        self.assertEqual(frag["subtab"], "tastes")
        self.assertEqual(frag["custom_item_count"], 1)
        self.assertEqual(frag["selected_custom_item_id"], "item-tea")
        self.assertEqual(frag["selected_custom_item_name"], "Silverleaf Tea")
        self.assertIn("1 loved", frag["gift_summary"])

        # Anchor jump to item: switches to custom_items tab; gifts:taste: switches back to tastes
        self.assertTrue(gifts_page.focus_anchor("item:item-tea:recipe"))
        self.assertEqual(gifts_page.active_subtab(), "custom_items")
        self.assertTrue(gifts_page.focus_anchor("gifts:taste:love:(O)74"))
        self.assertEqual(gifts_page.active_subtab(), "tastes")
        self.assertGreater(ctx_spy.count(), 0)

        # Changing 1-click gift taste on custom item clears conflicting entry from Gift tastes
        gifts_page.set_active_subtab("custom_items")
        gifts_page.custom_items.gift_taste_buttons["love"].click()
        self.assertNotIn("custom:silverleaf_tea", gifts_page.assignments["like"])
        self.assertNotIn("custom:silverleaf_tea", doc["character"]["gifts"]["like"])

        # Signal forwarding + artwork toggle
        gifts_page.set_artwork_enabled(False)
        self.assertTrue(gifts_page.custom_items.generate_art_btn.isHidden())
        gifts_page.set_artwork_enabled(True)
        gifts_page.custom_items.generate_art_btn.click()
        self.assertEqual(len(gen_requests), 1)
        self.assertEqual(gen_requests[0][0], "item-tea")
        gifts_page.custom_items.create_unlock_letter_btn.click()
        self.assertEqual(len(unlock_requests), 1)
        gifts_page.custom_items.ask_ai_btn.click()
        self.assertEqual(len(designer_prompts), 1)

        # External refresh preserves active subtab silently
        changed_spy = QSignalSpy(gifts_page.changed)
        gifts_page.refresh_from_external_edit(doc, project_file=self.path)
        self.assertEqual(changed_spy.count(), 0)
        self.assertEqual(gifts_page.active_subtab(), "custom_items")

    def test_custom_signature_items_render_display_name_16x16_icon_and_badge_in_gift_tastes(self):
        from meetcute.gifts_page import GiftsPage

        project_dir = self.path.parent
        sprite_rel = "custom_items/silverleaf_tea.png"
        sprite_file = project_dir / sprite_rel
        sprite_file.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (16, 16), (40, 180, 120, 255)).save(sprite_file)

        doc = new_project()
        doc["character"]["name"] = "Maren"
        doc["character"]["gifts"] = {
            "love": ["{{ModId}}_silverleaf_tea", "(O){{ModId}}_starlight_brooch"],
            "like": ["custom:cedar_honey"],
            "dislike": [],
            "hate": [],
        }
        doc["character"]["custom_items"] = [
            {
                "id": "item-tea",
                "slug": "silverleaf_tea",
                "display_name": "Silverleaf Tea",
                "description": "Steeped with winter citrus.",
                "category": -7,
                "item_type": "Cooking",
                "price": 240,
                "edibility": 30,
                "is_drink": True,
                "sprite_ref": sprite_rel,
                "placeholder": False,
                "gift_taste": "love",
            },
            {
                "id": "item-brooch",
                "slug": "starlight_brooch",
                "display_name": "Starlight Brooch",
                "description": "A silver clasp shaped like a lantern star.",
                "category": 0,
                "item_type": "Basic",
                "price": 320,
                "edibility": -300,
                "placeholder": True,
                "gift_taste": "love",
            },
            {
                "id": "item-honey",
                "slug": "cedar_honey",
                "display_name": "Cedar Honey",
                "description": "Amber wildflower honey.",
                "category": -26,
                "item_type": "Basic",
                "price": 180,
                "edibility": 20,
                "placeholder": True,
                "gift_taste": "like",
            },
        ]

        gifts_page = GiftsPage(auto_download=False)
        self.addCleanup(gifts_page.deleteLater)
        gifts_page.load_document(doc, project_file=self.path)

        # Zero 'outside this catalog' warning banner for authored signature items
        self.assertFalse(gifts_page.feedback.isVisible())
        self.assertEqual(gifts_page.feedback.text(), "")

        def _find_tile(group, raw_value):
            target_key = gifts_page.key(raw_value)
            for row in range(group.count()):
                entry = group.item(row)
                if gifts_page.key(entry.data(Qt.ItemDataRole.UserRole)) == target_key:
                    return entry
            return None

        tea_tile = _find_tile(gifts_page.groups["love"], "{{ModId}}_silverleaf_tea")
        brooch_tile = _find_tile(gifts_page.groups["love"], "(O){{ModId}}_starlight_brooch")
        honey_tile = _find_tile(gifts_page.groups["like"], "custom:cedar_honey")
        self.assertIsNotNone(tea_tile)
        self.assertIsNotNone(brooch_tile)
        self.assertIsNotNone(honey_tile)

        for tile, expected_name in (
            (tea_tile, "Silverleaf Tea"),
            (brooch_tile, "Starlight Brooch"),
            (honey_tile, "Cedar Honey"),
        ):
            self.assertIn(expected_name, tile.text())
            self.assertIn("Signature item", tile.text())
            self.assertNotIn("not in catalog", tile.text())
            self.assertNotIn("{{ModId}}", tile.text())
            self.assertIn(expected_name, tile.toolTip())
            self.assertIn("Signature item", tile.toolTip())

        # Crisp 16x16 pixel sprite icon loaded directly from disk sprite_ref
        pix16 = tea_tile.icon().pixmap(QSize(16, 16))
        self.assertFalse(pix16.isNull())
        self.assertEqual(pix16.width(), 16)
        self.assertEqual(pix16.height(), 16)
        sample = pix16.toImage().pixelColor(8, 8)
        self.assertEqual((sample.red(), sample.green(), sample.blue(), sample.alpha()), (40, 180, 120, 255))

        # Selecting the signature item shows real name + Signature item badge
        gifts_page.groups["love"].setCurrentItem(tea_tile)
        tea_tile.setSelected(True)
        self.assertEqual(gifts_page.selected_name.text(), "Silverleaf Tea")
        self.assertIn("Signature item", gifts_page.selected_taste.text())

        # Search finds the signature item by display name
        gifts_page.search.setText("Silverleaf")
        gifts_page.render(filtering=True)
        self.assertIsNotNone(_find_tile(gifts_page.groups["love"], "{{ModId}}_silverleaf_tea"))
        gifts_page.search.clear()

        # External edit renaming the custom item refreshes Gift tastes cleanly
        renamed = deepcopy(doc)
        renamed["character"]["custom_items"][0]["display_name"] = "Winter Mint Tea"
        gifts_page.refresh_from_external_edit(renamed, project_file=self.path)
        updated_tile = _find_tile(gifts_page.groups["love"], "{{ModId}}_silverleaf_tea")
        self.assertIsNotNone(updated_tile)
        self.assertIn("Winter Mint Tea", updated_tile.text())
        self.assertIn("Signature item", updated_tile.text())
