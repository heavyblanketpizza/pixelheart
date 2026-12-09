"""Vanilla baselines preserve game exceptions without becoming assignments."""

import json
import unittest
from collections import Counter
from pathlib import Path

from meetcute_core.gift_defaults import vanilla_gift_tastes


class VanillaGiftDefaultsTests(unittest.TestCase):
    def setUp(self):
        self.tastes = vanilla_gift_tastes()

    def test_complete_bundled_scope_except_special_stardrop_tea(self):
        path = Path(__file__).resolve().parent.parent / "meetcute_core/data/vanilla_items.json"
        ids = {item["id"] for item in json.loads(path.read_text())["items"]}
        self.assertEqual(set(self.tastes), ids - {"StardropTea"})
        self.assertNotIn("StardropTea", self.tastes)
        self.assertNotIn("Example.ModObject", self.tastes)
        self.assertNotIn("(O)74", self.tastes)
        self.assertEqual(Counter(self.tastes.values()), {
            "love": 5, "like": 151, "dislike": 307, "hate": 91, "neutral": 82,
        })

    def test_universal_loves_and_specific_category_exceptions(self):
        self.assertEqual({key for key, value in self.tastes.items() if value == "love"},
                         {"74", "446", "797", "373", "279"})
        expected = {
            "24": "like",
            "591": "like",
            "376": "hate",
            "194": "neutral",
            "216": "neutral",
            "262": "neutral",
            "304": "neutral",
            "815": "neutral",
            "203": "hate",
            "265": "hate",
            "169": "dislike",
            "769": "dislike",
            "766": "hate",
        }
        for item_id, taste in expected.items():
            with self.subTest(item_id=item_id):
                self.assertEqual(self.tastes[item_id], taste)

    def test_category_zero_is_hated_before_explicit_item_overrides(self):
        expected = {
            "245": "hate", "SeaJelly": "hate", "791": "hate",
            "688": "hate", "874": "hate",
            "395": "like", "166": "like",
            "246": "dislike", "535": "dislike",
            "373": "love", "797": "love",
        }
        for item_id, taste in expected.items():
            with self.subTest(item_id=item_id):
                self.assertEqual(self.tastes[item_id], taste)

    def test_artifacts_override_even_specific_universal_hates(self):
        for item_id in ("96", "100", "105", "110", "111", "112", "579", "589"):
            with self.subTest(item_id=item_id):
                self.assertEqual(self.tastes[item_id], "dislike")

        self.assertEqual(self.tastes["820"], "hate")

    def test_price_and_edibility_fallbacks_and_ordinary_neutrals(self):
        self.assertEqual(self.tastes["283"], "hate")
        for item_id in ("296", "399", "889"):
            with self.subTest(item_id=item_id):
                self.assertEqual(self.tastes[item_id], "dislike")
        for item_id in ("16", "18", "176", "184", "410", "440"):
            with self.subTest(item_id=item_id):
                self.assertEqual(self.tastes[item_id], "neutral")

    def test_books_remain_neutral_except_price_catalogue(self):
        for item_id in ("PurpleBook", "SkillBook_0", "SkillBook_4", "Book_Horse", "Book_Void"):
            with self.subTest(item_id=item_id):
                self.assertEqual(self.tastes[item_id], "neutral")
        self.assertEqual(self.tastes["Book_PriceCatalogue"], "dislike")

    def test_caller_edits_cannot_mutate_shared_baseline(self):
        self.tastes["74"] = "hate"
        del self.tastes["24"]
        self.tastes["Example.ModObject"] = "love"
        fresh = vanilla_gift_tastes()
        self.assertEqual(fresh["74"], "love")
        self.assertEqual(fresh["24"], "like")
        self.assertNotIn("Example.ModObject", fresh)


if __name__ == "__main__":
    unittest.main()
