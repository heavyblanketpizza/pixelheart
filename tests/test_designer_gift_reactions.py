"""Designer edits must respect the same gift preferences and replies as the desktop."""
from copy import deepcopy
import unittest

from meetcute_core.projects import new_project
from meetcute_core.validation import validate_nested
from meetcute_designer.summary import summarize, summarize_detail
from meetcute_designer.tools import ToolError, run_tool
from tests.designer_support import NULL_WHEN


def set_gifts(document, **values):
    args = {"love": [], "like": [], "dislike": [], "hate": [], "neutral": None, "reactions": None}
    return run_tool("set_gifts", document, {**args, **values}).document


def write(document, text, *, mode="replace", **occasion):
    line = {"when": {**NULL_WHEN, **occasion}, "text": text}
    return run_tool("write_dialogue", document, {"mode": mode, "lines": [line]}).document


class DesignerGiftTests(unittest.TestCase):
    def test_explicit_neutral_is_preserved_until_reassigned_or_removed(self):
        doc = new_project()
        doc["character"]["gifts"].update(
            neutral=["(O)309", "id:395", "tag:Broccoli", "tag:fish", "Coffee", "Amethyst", "id:Unknown"],
            extension={"notes": ["untouched"]},
        )
        before = deepcopy(doc)
        result = set_gifts(doc, love=["309", "(O)309"], like=["id:395", "Broccoli"])
        gifts = result["character"]["gifts"]
        self.assertEqual(gifts["love"], ["309"])
        self.assertEqual(gifts["like"], ["395", "(O)Broccoli"])
        self.assertEqual(gifts["neutral"], ["tag:fish", "Amethyst", "id:Unknown"])
        self.assertEqual(gifts["extension"], {"notes": ["untouched"]})
        gifts["extension"]["notes"].clear()
        self.assertEqual(doc, before)
        self.assertEqual(set_gifts(doc, neutral=[])["character"]["gifts"].get("neutral", []), [])

    def test_special_gift_and_cross_category_aliases_are_rejected(self):
        for values in ({"love": ["StardropTea"]}, {"neutral": ["(O)StardropTea"]}, {"hate": ["id:StardropTea"]}):
            with self.subTest(values=values), self.assertRaisesRegex(ToolError, "Stardrop Tea"):
                set_gifts(new_project(), **values)
        with self.assertRaisesRegex(ToolError, "more than one list"):
            set_gifts(new_project(), love=["(O)309"], neutral=["309"])

    def test_taste_replies_support_primary_edit_full_replacement_and_reset(self):
        doc = set_gifts(new_project(), reactions={"love": ["First.$h", "Second.#$b#More!"], "like": "Cute."})
        changed = set_gifts(doc, reactions={"love": "Updated.", "like": None})
        self.assertEqual(changed["character"]["gifts"]["reactions"],
                         {"love": ["Updated.", "Second.#$b#More!"], "like": "Cute."})
        single = set_gifts(changed, reactions={"love": ["Just one."], "like": ""})
        self.assertEqual(single["character"]["gifts"]["reactions"], {"love": "Just one."})
        self.assertNotIn("reactions", set_gifts(single, reactions={"love": ""})["character"]["gifts"])
        self.assertEqual(doc["character"]["gifts"]["reactions"]["love"][0], "First.$h")

    def test_item_and_birthday_alternatives_keep_id_and_source_on_primary_edit(self):
        for when in ({"occasion": "gift", "item": "(O)309"}, {"occasion": "birthday_gift", "liked": False}):
            with self.subTest(when=when):
                doc = write(new_project(), ["First.", "Second.", "Third."], **when)
                previous = doc["character"]["dialogues"][-1]
                previous["source"] = {"provider": "local template"}
                skipped = write(doc, ["Should", "skip"], mode="fill", **when)
                self.assertEqual(skipped, doc)
                changed = write(doc, "Changed.", **when)
                row = changed["character"]["dialogues"][-1]
                self.assertEqual(row["id"], previous["id"])
                self.assertEqual(row["text"], "Changed.")
                self.assertEqual(row["alternatives"], ["Second.", "Third."])
                self.assertEqual(row["source_history"], [previous["source"]])
                self.assertEqual(validate_nested("dialogues", [row]), [row])
                only = write(changed, ["Only."], **when)
                self.assertNotIn("alternatives", only["character"]["dialogues"][-1])
                self.assertEqual(len(write(only, None, mode="remove", **when)["character"]["dialogues"]), 1)

    def test_reject_bad_alternatives_before_mutating_input(self):
        doc = new_project()
        before = deepcopy(doc)
        for bad in ([], ["OK", ""], ["OK", None], ["OK", "{{Bad}}"], ["OK", "x" * 8001], ["OK", "a\x00"]):
            with self.subTest(bad=str(bad)[:30]), self.assertRaises(ToolError):
                write(doc, bad, occasion="gift", item="309")
            with self.assertRaises(ToolError):
                set_gifts(doc, reactions={"like": bad})
        with self.assertRaises(ToolError):
            set_gifts(doc, reactions={"neutral": ["Fine", "bad/slash"]})
        with self.assertRaises(ToolError):
            write(doc, ["One", "Two"], occasion="introduction")
        self.assertEqual(doc, before)

    def test_summaries_include_readable_alternatives_and_qualified_item_names(self):
        doc = new_project()
        doc["character"]["gifts"].update(neutral=["(O)309"], reactions={"love": ["Wonderful.", "A favorite!"]})
        doc = write(doc, ["On my birthday?", "For me?"], occasion="birthday_gift", liked=True)
        for summary in (summarize(doc), summarize_detail(doc)):
            for phrase in ("Acorn", "Wonderful.", "A favorite!", "On my birthday?", "For me?"):
                self.assertIn(phrase, summary)
            self.assertNotIn("['Wonderful.'", summary)
