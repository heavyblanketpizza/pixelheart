"""Desktop gift dialogue editing, including legacy saves and imported game keys."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from copy import deepcopy
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from meetcute.gift_reactions import GiftReactionsPage
from meetcute_core.dialogue_templates import MAX_DIALOGUES
from tests.qt_support import QtTestCase


class GiftReactionsDesktopTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.names = {"309": "Acorn", "395": "Coffee"}
        self.tastes = {"309": "dislike", "395": "like"}
        self.window = SimpleNamespace(
            gifts=SimpleNamespace(item_names=lambda: self.names, effective_memberships=lambda: self.tastes),
            dialogue=SimpleNamespace(records=[]),
            document={"character": {"name": "Kai"}},
        )
        self.page = GiftReactionsPage(self.window)
        self.addCleanup(self.page.deleteLater)
        self.changes = []
        self.page.changed.connect(lambda: self.changes.append(True))

    def test_browsing_and_preview_keep_legacy_text_commands_and_metadata(self):
        gifts = {"reactions": {"neutral": "Oh.\nThanks!$h", "love": "$1 seen#One#Two||$u", "hate": ""}}
        records = [
            {"id": "intro", "trigger": "Introduction", "text": "Hello!"},
            {"id": "a", "trigger": "AcceptGift_(O)309", "text": "Acorn!$h", "source": {"name": "Test"}},
            {"id": "b", "trigger": "AcceptBirthdayGift_Negative", "text": "Oh…", "alternatives": ["Thanks."]},
            {"id": "c", "trigger": " AcceptGift_Loved ", "text": "Condition#$b#Box."},
            {"id": "d", "trigger": "AcceptGift", "text": "Fallback"},
            {"id": "e", "trigger": "AcceptBirthdayGift", "text": "Birthday"},
            {"id": "f", "trigger": "AcceptBirthdayGift_(O)999", "text": "Special"},
        ]
        originals = deepcopy((gifts, records))
        self.page.load(gifts, records)
        expected_human = {"neutral": "Oh.\nThanks!", "love": "$1 seen#One#Two||$u", "hate": ""}
        for taste, text in gifts["reactions"].items():
            self.assertTrue(self.page.select_taste(taste))
            self.assertEqual(self.page.text.toPlainText(), expected_human[taste])
            self.assertEqual(self.page.canonical_text(), text)
            if taste == "neutral":
                self.assertEqual(self.page.box.page_count(), 2)
                self.page.raw_code_toggle.setChecked(True)
                self.assertEqual(self.page.text.toPlainText(), text)
                self.page.raw_code_toggle.setChecked(False)
                self.assertEqual(self.page.text.toPlainText(), "Oh.\nThanks!")
            elif taste == "hate":
                self.assertTrue(self.page.problem.isHidden())
                self.assertIsNotNone(self.page.box.current())
        self.assertFalse(self.page.select_dialogue("intro"))
        for row in records[1:]:
            self.assertTrue(self.page.select_dialogue(row["id"]))
            self.assertEqual(self.page.canonical_text(), row["text"])
            self.page.raw_code_toggle.setChecked(True)
            self.assertEqual(self.page.text.toPlainText(), row["text"])
            self.page.raw_code_toggle.setChecked(False)
        self.page.refresh_catalog()
        self.assertEqual(self.changes, [])
        self.assertEqual(self.page.dump_reactions(), gifts["reactions"])
        self.assertEqual(self.page.dump_dialogues(), records[1:])
        self.page.dump_dialogues()[0]["source"]["name"] = "Other"
        self.page.dump_reactions()["hate"] = "Other"
        self.assertEqual(self.page.dump_reactions(), gifts["reactions"])
        self.assertEqual(self.page.dump_dialogues(), records[1:])
        self.assertEqual((gifts, records), originals)

    def test_taste_replies_are_distinct_from_continuation_boxes(self):
        page = self.page
        page.select_taste("neutral")
        self.assertEqual(page.box.name, "Kai")
        self.assertEqual(page.box.current().lines, ("Thank you for thinking of me.",))
        self.assertEqual(page.dump_reactions(), {})
        page.text.insertPlainText("For me?")
        page.emotion_bar.new_box.click()
        page.text.insertPlainText("Thank you!")
        page.emotion_bar.buttons["happy"].click()
        first = "For me?#$b#Thank you!$h"
        self.assertEqual(page.dump_reactions(), {"neutral": first})
        self.assertEqual(page.box.page_count(), 2)
        self.assertEqual(page.box.current().portrait, 1)
        page.add_button.click()
        self.assertEqual(page.dump_reactions(), {"neutral": first})
        page.text.insertPlainText("How kind.")
        self.assertEqual(page.dump_reactions(), {"neutral": [first, "How kind."]})
        page.up_button.click()
        self.assertEqual(page.dump_reactions(), {"neutral": ["How kind.", first]})
        self.assertEqual(page.text.toPlainText(), "How kind.")
        page.remove_button.click()
        self.assertEqual(page.dump_reactions(), {"neutral": first})
        page.remove_button.click()
        self.assertEqual(page.dump_reactions(), {})
        self.assertEqual(page.box.current().lines, ("Thank you for thinking of me.",))
        self.assertEqual(page.dump_dialogues(), [])

    def test_unwritten_alternative_never_enters_save_or_replaces_existing_reply(self):
        page = self.page
        page.load({"reactions": {"like": "Thanks."}}, [])
        page.select_taste("like")
        page.add_button.click()
        page.replies.setCurrentRow(0)
        page.text.insertPlainText("Hey! ")
        self.assertEqual(page.dump_reactions(), {"like": "Hey! Thanks."})
        page.add_button.click()
        page.remove_button.click()
        self.assertEqual(page.text.toPlainText(), "Hey! Thanks.")
        page.add_button.click()
        page.select_taste("love")
        self.assertEqual(page.dump_reactions(), {"like": "Hey! Thanks."})
        self.assertEqual(len(self.changes), 1)

    def test_new_specific_gift_preview_follows_taste_and_retains_its_own_line(self):
        page = self.page
        page.load({"reactions": {"dislike": "Oops.", "love": ["Lovely!", "Adorable."]}}, [])
        self.assertTrue(page.select_gift("(O)309"))
        self.assertEqual(page.box.current().lines, ("Oops.",))
        self.tastes["309"] = "love"
        page.update_preview()
        self.assertEqual(page.box.current().lines, ("Lovely!",))
        self.assertEqual(page.dump_dialogues(), [])
        page.text.insertPlainText("I'll grow an oak.")
        record, = page.dump_dialogues()
        self.assertEqual(record["trigger"], "AcceptGift_(O)309")
        self.tastes["309"] = "dislike"
        page.update_preview()
        self.assertEqual(page.box.current().lines, ("I'll grow an oak.",))
        page.add_button.click()
        page.text.setPlainText("Plant this.")
        page.select_taste("love")
        self.assertTrue(page.select_gift("309"))
        self.assertEqual(page.dump_dialogues(), [{**record, "alternatives": ["Plant this."]}])
        page.remove_button.click()
        self.assertEqual(page.dump_dialogues(), [{**record, "text": "Plant this."}])
        page.remove_button.click()
        self.assertEqual(page.dump_dialogues(), [])
        self.assertEqual(page.box.current().lines, ("Oops.",))

    def test_catalogue_search_unknown_items_and_changed_names(self):
        page = self.page
        page.search.setText("Coff")
        self.assertIn("Coffee", page.title.text())
        page.text.setPlainText("Yes!")
        self.assertEqual(page.dump_dialogues()[0]["trigger"], "AcceptGift_(O)395")
        page.search.setText("Not a gift")
        self.assertFalse(page.editor.isEnabled())
        page.search.setText("(O)My.NewItem")
        page.text.setPlainText("Where did you find this?")
        self.assertEqual(page.dump_dialogues()[1]["trigger"], "AcceptGift_(O)My.NewItem")
        self.names["My.NewItem"] = "Pine cones"
        page.refresh_catalog()
        self.assertIn("Pine cones", page.title.text())
        self.assertEqual(page.text.toPlainText(), "Where did you find this?")
        page.load({}, page.dump_dialogues())
        self.assertEqual(page.search.text(), "(O)My.NewItem")
        self.assertIn("Pine cones", page.title.text())

    def test_special_tea_accepts_its_own_reply_with_a_love_fallback(self):
        self.names["StardropTea"] = "Stardrop Tea"
        page = self.page
        page.load({"reactions": {"love": "Wonderful!"}}, [])
        self.assertTrue(page.select_gift("StardropTea"))
        self.assertEqual(page.box.current().lines, ("Wonderful!",))
        page.text.setPlainText("Time for tea!")
        page.add()
        page.text.setPlainText("A cup for two?")
        row, = page.dump_dialogues()
        self.assertEqual(row["trigger"], "AcceptGift_(O)StardropTea")
        self.assertEqual(row["alternatives"], ["A cup for two?"])

    def test_imported_overrides_take_precedence_and_remain_editable(self):
        page = self.page
        generic = {"id": "g", "trigger": "AcceptGift", "text": "Thanks."}
        override = {"id": "d", "trigger": "AcceptGift_Disliked", "text": "Oh dear!"}
        page.load({"reactions": {"dislike": "A fallback."}}, [generic, override])
        page.select_gift("309")
        self.assertEqual(page.box.current().lines, ("Oh dear!",))
        page.select_taste("dislike")
        self.assertIn("AcceptGift_Disliked", page.status.text())
        page.override_button.click()
        self.assertEqual(page.text.toPlainText(), "Oh dear!")
        page.remove()
        page.select_gift("309")
        self.assertEqual(page.box.current().lines, ("Thanks.",))
        self.assertEqual(page.dump_reactions(), {"dislike": "A fallback."})
        page.search.setText("AcceptGift_category_fruit")
        page.text.setPlainText("I love fruit!")
        self.assertEqual(page.dump_dialogues()[1]["trigger"], "AcceptGift_category_fruit")

    def test_duplicate_rows_and_alternatives_remain_individually_editable(self):
        page = self.page
        first = {"id": "a", "trigger": "AcceptBirthdayGift_Positive", "text": "Cheers!"}
        second = {**first, "id": "b", "text": "Thank you!", "source_history": [{"name": "Original"}]}
        page.load({}, [first, second])
        self.assertTrue(page.select_dialogue("b"))
        self.assertIn("Duplicate", page.problem.text())
        page.add_button.click()
        page.text.setPlainText("You remembered!")
        self.assertEqual(page.dump_dialogues(), [first, {**second, "alternatives": ["You remembered!"]}])
        page.load({}, page.dump_dialogues())
        self.assertEqual(page.text.toPlainText(), "You remembered!")
        page.select_dialogue("a")
        page.remove_button.click()
        self.assertTrue(page.select_dialogue("b"))
        self.assertTrue(page.problem.isHidden())
        self.assertEqual(page.dump_dialogues(), [{**second, "alternatives": ["You remembered!"]}])

    def test_inline_validation_and_live_dialogue_limit(self):
        page = self.page
        self.window.dialogue.records = [None] * MAX_DIALOGUES
        page.select_gift("309")
        self.assertFalse(page.text.isEnabled())
        self.window.dialogue.records.pop()
        page.select_taste("love")
        self.assertTrue(page.text.isEnabled())
        page.text.setPlainText("One/two")
        self.assertIn("Remove '/'", page.problem.text())
        page.text.setPlainText("{{Player}}")
        self.assertIn("Content Patcher", page.problem.text())
        page.text.setPlainText("Hello")
        self.assertTrue(page.problem.isHidden())
        page.select_gift("309")
        self.assertTrue(page.text.isEnabled())
        page.text.setPlainText("One/two")
        self.assertTrue(page.problem.isHidden())
        page.select_gift("395")
        self.assertFalse(page.text.isEnabled())
        page.select_gift("309")
        self.assertTrue(page.text.isEnabled())

    def test_context_anchors_human_snippets_and_external_refresh(self):
        from PySide6.QtTest import QSignalSpy

        page = self.page
        ctx_spy = QSignalSpy(page.contextChanged)
        page.load(
            {"reactions": {"love": ["For me, @?<#$b#Thank you!$h", "You remembered, @!$l"]}},
            [{"id": "oak-gift", "trigger": "AcceptGift_(O)309", "text": "An acorn, @?$u"}],
        )
        self.assertTrue(page.focus_anchor("gifts:reaction:love:reply:1"))
        self.assertEqual(page.replies.currentRow(), 1)
        self.assertEqual(page.text.toPlainText(), "You remembered, {Farmer}!")
        self.assertEqual(page.canonical_text(), "You remembered, @!$l")
        # Replies list snippets have zero raw Stardew codes
        for row in range(page.replies.count()):
            txt = page.replies.item(row).text()
            self.assertNotIn("@", txt)
            self.assertNotIn("$h", txt)
            self.assertNotIn("$l", txt)
            self.assertNotIn("#$b#", txt)

        frag = page.workspace_context_fragment()
        self.assertEqual(frag["selected_dialogue_key"], "love")
        self.assertIn("Love", frag["selected_dialogue_label"])
        self.assertIn("1/5 tastes", frag["dialogue_coverage"])
        self.assertGreater(ctx_spy.count(), 0)

        self.assertTrue(page.focus_anchor("dialogue:gift:(O)309"))
        self.assertEqual(page.workspace_context_fragment()["selected_dialogue_key"], "AcceptGift_(O)309")
        self.assertEqual(page.text.toPlainText(), "An acorn, {Farmer}?")

        # External refresh preserves active selection & emits zero changed
        before_changes = len(self.changes)
        page.refresh_from_external_edit(
            {
                "character": {
                    "name": "Maren",
                    "gifts": {"reactions": {"love": "Wonderful, @!<$h"}},
                    "dialogues": [{"id": "oak-gift", "trigger": "AcceptGift_(O)309", "text": "Fresh acorn, @!$h"}],
                }
            }
        )
        self.assertEqual(len(self.changes), before_changes)
        self.assertEqual(page.workspace_context_fragment()["selected_dialogue_key"], "AcceptGift_(O)309")
        self.assertEqual(page.text.toPlainText(), "Fresh acorn, {Farmer}!")
        self.assertEqual(page.canonical_text(), "Fresh acorn, @!$h")
