"""Unit tests for meetcute_core.dialogue_codec, shim compatibility, and dialogue_pages heart fix."""
from __future__ import annotations

from pathlib import Path
import unittest

import meetcute.events.dialogue_codec as events_shim
import meetcute_core.dialogue_codec as core_codec
from meetcute_core.dialogue_codec import (
    DecodedDialogue,
    FARMER_TOKEN,
    HEART_TOKEN,
    NEXT_TALK_LINE,
    NEXT_TALK_MARKER,
    PAGE_BREAK_MARKER,
    box_index_at_cursor,
    clean_story_snippet,
    decode_dialogue_for_editor,
    decode_mail_body,
    encode_dialogue_from_editor,
    encode_mail_body,
    has_raw_control_tags,
    split_human_boxes,
)
from meetcute_core.dialogue_pages import dialogue_pages


class DialogueCodecCoreAndShimTests(unittest.TestCase):
    def test_pure_python_and_exact_reexport_shim(self) -> None:
        src = Path(core_codec.__file__).read_text(encoding="utf-8")
        self.assertNotIn("PySide6", src)
        self.assertNotIn("QtWidgets", src)
        self.assertNotIn("QtGui", src)
        self.assertEqual(events_shim.__all__, list(core_codec.__all__))
        for symbol in core_codec.__all__:
            self.assertIs(getattr(events_shim, symbol), getattr(core_codec, symbol))

    def test_allow_next_talk_roundtrip_and_safe_raw_mode(self) -> None:
        raw = "Morning, @!<$h#$b#Busy day ahead.#$e#Back already, ${lad^lass}$?$s"

        # Default (allow_next_talk=False) keeps #$e# in safe raw mode for Heart Events.
        self.assertTrue(has_raw_control_tags(raw))
        dec_default = decode_dialogue_for_editor(raw)
        self.assertTrue(dec_default.is_raw_control_line)
        self.assertEqual(dec_default.human_text, raw)

        # allow_next_talk=True decodes both #$b# and #$e# cleanly and encodes losslessly.
        self.assertFalse(has_raw_control_tags(raw, allow_next_talk=True))
        dec = decode_dialogue_for_editor(raw, allow_next_talk=True)
        self.assertFalse(dec.is_raw_control_line)
        self.assertEqual(
            dec.human_text,
            (
                f"Morning, {FARMER_TOKEN}!{HEART_TOKEN}"
                f"{PAGE_BREAK_MARKER}Busy day ahead."
                f"{NEXT_TALK_MARKER}Back already, {{lad / lass}}?"
            ),
        )
        self.assertEqual(dec.box_emotions, ("$h", "", "$s"))
        self.assertEqual(dec.break_kinds, ("box", "talk"))
        self.assertEqual(
            split_human_boxes(dec.human_text, allow_next_talk=True),
            [f"Morning, {FARMER_TOKEN}!{HEART_TOKEN}", "Busy day ahead.", "Back already, {lad / lass}?"],
        )
        self.assertEqual(box_index_at_cursor(dec.human_text, 2, allow_next_talk=True), 0)
        self.assertEqual(box_index_at_cursor(dec.human_text, dec.human_text.index("Busy"), allow_next_talk=True), 1)
        self.assertEqual(box_index_at_cursor(dec.human_text, len(dec.human_text) - 1, allow_next_talk=True), 2)
        self.assertEqual(
            encode_dialogue_from_editor(
                dec.human_text,
                dec.emotion_code,
                box_emotions=dec.box_emotions,
                allow_next_talk=True,
            ),
            raw,
        )

        # Branching control tags ($q/$r/$p/$y/$k/$c/$d) ALWAYS stay in raw mode even with allow_next_talk=True.
        for ctrl in (
            "$q 10 null#Tea or coffee?#$r 10 20 Tea#Tea!#$r 10 10 Coffee#Coffee.",
            "$p 10#Glad you chose tea!|Coffee works too.",
            "$y 'Rainy day?_Yes_Cozy!_No_Fair.'",
            "$c 0.5#Heads!#Tails!",
            "$d Bus#Bus runs!|Bus broke.",
            "Remember this.$k",
        ):
            with self.subTest(ctrl=ctrl):
                self.assertTrue(has_raw_control_tags(ctrl, allow_next_talk=True))
                dec_ctrl = decode_dialogue_for_editor(ctrl, allow_next_talk=True)
                self.assertTrue(dec_ctrl.is_raw_control_line)
                self.assertEqual(dec_ctrl.human_text, ctrl)

    def test_clean_story_snippet_strips_next_talk_and_preserves_numeric_comparison(self) -> None:
        self.assertEqual(
            clean_story_snippet(f"Part one, @!$h\n{NEXT_TALK_LINE}\n3 < 5 and sweet!<", farmer_name="Clara"),
            "Part one, Clara! / 3 < 5 and sweet!",
        )

    def test_mail_body_codec_roundtrip_and_tag_isolation(self) -> None:
        raw_mail = (
            "[letterbg 1][textcolor white]"
            "Dear @,^^You're a fine ${lad^lass}$!<^^3 < 5 stars is too few.^^-Maren"
            "%item cookingRecipe Herbal Frost Tea %%[#]Maren's Tea Recipe"
        )
        # Editable body strips tags cleanly and converts ^, @, gender switches, and heart glyphs.
        human = decode_mail_body(raw_mail)
        self.assertNotIn("[letterbg", human)
        self.assertNotIn("[textcolor", human)
        self.assertNotIn("%item", human)
        self.assertNotIn("[#]", human)
        self.assertEqual(
            human,
            f"Dear {FARMER_TOKEN},\n\nYou're a fine {{lad / lass}}!{HEART_TOKEN}\n\n3 < 5 stars is too few.\n\n-Maren",
        )

        # Plain body encoding for structured MailLetter.body.
        plain_encoded = encode_mail_body(human)
        self.assertEqual(
            plain_encoded,
            "Dear @,^^You're a fine ${lad^lass}$!<^^3 < 5 stars is too few.^^-Maren",
        )

        # Round-trip preserving original tags losslessly without leaking them into editable text.
        preserved = encode_mail_body(human, original_raw=raw_mail)
        self.assertEqual(preserved, raw_mail)

        # Inline tags passed directly are preserved verbatim while prose encodes cleanly.
        self.assertEqual(
            encode_mail_body("[letterbg 2]Hi {Farmer},\nSee you!%item money 500 %%[#]Bonus"),
            "[letterbg 2]Hi @,^See you!%item money 500 %%[#]Bonus",
        )
        # strip_tags=False retains tags while decoding prose.
        self.assertIn("[letterbg 1]", decode_mail_body(raw_mail, strip_tags=False))
        self.assertIn("Dear {Farmer},", decode_mail_body(raw_mail, strip_tags=False))

    def test_dialogue_pages_heart_rendering_preserves_numeric_comparisons(self) -> None:
        pages = dialogue_pages("Thank you, @!<$h#$b#3 < 5 and 10<20, still love you!<$l", farmer="Clara")
        self.assertEqual(len(pages), 2)
        self.assertEqual(pages[0].lines, (f"Thank you, Clara!{HEART_TOKEN}",))
        self.assertEqual(pages[0].portrait, 1)
        self.assertEqual(pages[1].lines, (f"3 < 5 and 10<20, still love you!{HEART_TOKEN}",))
        self.assertEqual(pages[1].portrait, 4)

        # Editor codec also preserves numeric comparison while decoding heart '<'.
        dec = decode_dialogue_for_editor("3 < 5 is true!<$h")
        self.assertEqual(dec, DecodedDialogue(f"3 < 5 is true!{HEART_TOKEN}", "$h", False, ("$h",), ()))
        self.assertEqual(encode_dialogue_from_editor(dec.human_text, dec.emotion_code), "3 < 5 is true!<$h")


if __name__ == "__main__":
    unittest.main()
