"""Contract between the desktop's separate replies and Stardew's gift lookups."""
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from PIL import Image

from meetcute_core.exporting import build_mod_archive, validate_character, ExportValidationError
from meetcute_core.projects import load_project, new_project, save_project
from meetcute_core.validation import DraftValidationError, validate_draft


class GiftReplyExportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.portrait = self.root / "portrait.png"
        self.sprite = self.root / "sprite.png"
        Image.new("RGBA", (128, 192), "teal").save(self.portrait)
        Image.new("RGBA", (64, 416), "teal").save(self.sprite)
        self.doc = new_project()
        self.character = self.doc["character"]
        self.character.update(name="Aster", internal_name="Aster")
        self.character["gifts"] = {
            "love": ["(O)395"], "like": ["(O)216"], "dislike": ["(O)330"], "hate": ["(O)168"],
            "neutral": ["(O)309"],
            "reactions": {"love": ["For me?$h", "Yes!\nThank you, @.$l", "You remembered!"],
                          "neutral": ["Oh.", "Thanks."], "like": "A nice surprise!"},
        }
        self.character["dialogues"].extend([
            {"id": "a", "trigger": "AcceptGift_(O)309", "text": "An acorn?", "alternatives": ["A seed!#$b#Thanks, @."]},
            {"id": "b", "trigger": "AcceptBirthdayGift_Positive", "text": "You remembered!$h",
             "alternatives": ["Birthday cake!\nThanks!", "Best birthday!"]},
            {"id": "c", "trigger": "AcceptBirthdayGift_Negative", "text": "Oh…", "alternatives": ["Really?$s"]},
        ])

    def export(self):
        blob = build_mod_archive(self.character, self.portrait, self.sprite, project_document=self.doc)
        with ZipFile(io.BytesIO(blob)) as pack:
            return [json.loads(pack.read("[CP] Aster/" + path)) for path in
                    ("content.json", "assets/dialogue.json", "project.json")]

    def test_weekly_alternatives_keep_taste_pairs_and_dialogue_boxes_intact(self):
        before = deepcopy(self.doc)
        content, dialogue, backup = self.export()
        gift = next(c for c in content["Changes"] if c["Target"] == "Data/NPCGiftTastes")
        fields = next(iter(gift["Entries"].values())).split("/")
        self.assertEqual(len(fields), 11)
        self.assertEqual(fields[1::2], ["395", "216", "330", "168", "309"])
        self.assertEqual(fields[0], "For me?$h||Yes!#$b#Thank you, @.$l||You remembered!")
        self.assertEqual(fields[2], "A nice surprise!")
        self.assertEqual(fields[8], "Oh.||Thanks.")
        self.assertEqual(dialogue["AcceptGift_(O)309"], "An acorn?||A seed!#$b#Thanks, @.")
        self.assertEqual(dialogue["Introduction"], self.character["dialogues"][0]["text"])
        self.assertEqual(self.doc, before)
        saved = load_project(save_project(backup, self.root / "restored" / "character.json"))
        for key in ("gifts", "dialogues"):
            self.assertEqual(backup["character"][key], before["character"][key])
            self.assertEqual(saved["character"][key], before["character"][key])

    def test_birthday_alternatives_use_year_conditions_over_the_first_reply(self):
        content, dialogue, _ = self.export()
        changes = content["Changes"]
        target = next(c["Target"] for c in changes if c.get("FromFile") == "assets/dialogue.json")
        patches = [c for c in changes if c["Target"] == target and c["Action"] == "EditData"]
        positive, negative = "AcceptBirthdayGift_Positive", "AcceptBirthdayGift_Negative"
        self.assertEqual((dialogue[positive], dialogue[negative]), ("You remembered!$h", "Oh…"))
        self.assertEqual([(c["When"], c["Entries"]) for c in patches], [
            ({"Query: ({{Year}} - 1) % 3 = 1": True}, {positive: "Birthday cake!#$b#Thanks!"}),
            ({"Query: ({{Year}} - 1) % 3 = 2": True}, {positive: "Best birthday!"}),
            ({"Query: ({{Year}} - 1) % 2 = 1": True}, {negative: "Really?$s"}),
        ])

    def test_each_variant_checked_including_portraits_and_input_types(self):
        for location, invalid in [("taste", "Yes/no"), ("taste", "Oh!$9"), ("item", "Try $7"),
                                  ("taste", "{{Year}}"), ("item", "{{Season}}"), ("item", ""), ("taste", " ")]:
            with self.subTest(location=location, invalid=invalid):
                draft = deepcopy(self.character)
                if location == "taste":
                    draft["gifts"]["reactions"]["love"][1] = invalid
                    field = "gifts.reactions.love"
                else:
                    draft["dialogues"][1]["alternatives"][0] = invalid
                    field = "dialogues.1"
                errors = [issue["field"] for issue in validate_character(draft, self.portrait, self.sprite)
                          if issue["level"] == "error"]
                self.assertIn(field, errors)
                with self.assertRaises(ExportValidationError):
                    build_mod_archive(draft, self.portrait, self.sprite)
        for invalid in ([], ["ok", 1], [["nested"]], ["x" * 2001], ["bad\x00line"]):
            with self.subTest(value=invalid), self.assertRaises(DraftValidationError):
                validate_draft({"gifts": {"reactions": {"love": invalid}}})
        for invalid in (None, "bad", [1], ["x" * 8001], ["bad\x00line"]):
            with self.subTest(value=invalid), self.assertRaises(DraftValidationError):
                validate_draft({"dialogues": [{"trigger": "AcceptGift_(O)309", "text": "Thanks!", "alternatives": invalid}]})

    def test_legacy_single_strings_keep_advanced_dialogue_and_no_extra_patches(self):
        self.character["gifts"]["reactions"] = {"love": "A$h||B$s", "neutral": "Aw!#$b#Thank you."}
        for row in self.character["dialogues"]:
            row.pop("alternatives", None)
        content, dialogue, _ = self.export()
        patches = [c for c in content["Changes"] if c["Target"].startswith("Characters/Dialogue/")]
        self.assertEqual([p["Action"] for p in patches], ["Load"])
        gift = next(c for c in content["Changes"] if c["Target"] == "Data/NPCGiftTastes")
        self.assertTrue(next(iter(gift["Entries"].values())).startswith("A$h||B$s/395/"))
        self.assertEqual(dialogue["AcceptGift_(O)309"], "An acorn?")
