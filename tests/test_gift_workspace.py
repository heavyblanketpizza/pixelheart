"""Gifts and Conversations share one lossless project and undo history."""
from copy import deepcopy
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtWidgets import QApplication, QListWidgetItem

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
        self.assertEqual(self.page.text.toPlainText(), self.legacy["character"]["gifts"]["reactions"]["love"])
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
