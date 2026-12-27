"""Synthetic XNB tests for vanilla routine, animation, festival, and crowd sprite importing."""
from __future__ import annotations

import os
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from meetcute_core.vanilla_routine import (
    clone_vanilla_routine_as_template,
    import_vanilla_npc_routine,
    load_crowd_sprite_image,
    load_daily_crowd,
    load_festival_crowd,
)

STARDEW_CONTENT_DIR = Path(
    os.environ.get(
        "MEETCUTE_TEST_CONTENT",
        "/Volumes/Just for Fun/SteamLibrary/steamapps/common/Stardew Valley/Contents/Resources/Content",
    )
)


def _encode_7bit(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _encode_xnb_string(text: str) -> bytes:
    raw = text.encode("utf-8")
    return _encode_7bit(len(raw)) + raw


def _wrap_xnb(readers: list[str], body: bytes) -> bytes:
    payload = bytearray()
    payload.extend(_encode_7bit(len(readers)))
    for reader_name in readers:
        payload.extend(_encode_xnb_string(reader_name))
        payload.extend(struct.pack("<i", 0))
    payload.extend(_encode_7bit(0))
    payload.extend(_encode_7bit(1))
    payload.extend(body)
    total_size = 10 + len(payload)
    header = b"XNBw" + bytes([5, 0]) + struct.pack("<I", total_size)
    return header + bytes(payload)


def _make_string_dict_xnb(entries: dict[str, str]) -> bytes:
    readers = [
        "Microsoft.Xna.Framework.Content.DictionaryReader`2[[System.String, mscorlib],[System.String, mscorlib]]",
        "Microsoft.Xna.Framework.Content.StringReader",
    ]
    body = bytearray(struct.pack("<i", len(entries)))
    for key, val in entries.items():
        body.extend(_encode_7bit(2))
        body.extend(_encode_xnb_string(key))
        body.extend(_encode_7bit(2))
        body.extend(_encode_xnb_string(val))
    return _wrap_xnb(readers, bytes(body))


def _make_texture_xnb(width: int, height: int, rgba: tuple[int, int, int, int] = (200, 140, 90, 255)) -> bytes:
    readers = ["Microsoft.Xna.Framework.Content.Texture2DReader"]
    pixels = bytes(rgba) * (width * height)
    body = struct.pack("<5i", 0, width, height, 1, len(pixels)) + pixels
    return _wrap_xnb(readers, body)


def _write_xnb(root: Path, rel: str, content: dict[str, str] | bytes) -> Path:
    data = _make_string_dict_xnb(content) if isinstance(content, dict) else content
    p = root / (rel + ".xnb")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


class VanillaRoutineSyntheticTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory()))
        _write_xnb(self.root, "Maps/Town", b"marker")
        _write_xnb(self.root, "Characters/Haley", _make_texture_xnb(64, 416))
        _write_xnb(self.root, "Characters/Haley_Beach", _make_texture_xnb(64, 160))
        _write_xnb(self.root, "Characters/Alex", _make_texture_xnb(64, 384))
        _write_xnb(self.root, "Data/animationDescriptions", {
            "haley_photo": "28/28 28 29 30/28/Strings\\animationDescriptions:haley_photo/offset 0 4",
            "haley_sleep": "32/32/32/silent/laying_down",
        })
        _write_xnb(self.root, "Strings/animationDescriptions", {
            "haley_photo": "Hold still, the lighting is perfect!",
        })
        _write_xnb(self.root, "Strings/schedules/Haley", {
            "spring.000": "It's such a lovely morning!",
        })
        _write_xnb(self.root, "Characters/schedules/Haley", {
            "spring": '900 Town 23 22 2 haley_photo "Strings\\schedules\\Haley:spring.000"/1400 Town 26 24 0 square_3_3_0/2200 HaleyHouse 1 5 3 haley_sleep',
            "rain": "1000 HaleyHouse 6 5 0/2200 bed",
            "fall_Mon": "GOTO spring",
            "GreenRain": "0 Saloon 22 18 0",
        })
        _write_xnb(self.root, "Characters/schedules/Alex", {
            "spring": "900 Town 30 60 2",
        })
        _write_xnb(self.root, "Data/Festivals/spring13", {
            "set-up": "spring_day_ambient/-1000 -1000/farmer 12 54 1/changeToTemporaryMap Town-EggFestival/loadActors Set-Up/showFrame Haley 28/emote Haley 20/advancedMove Haley true 0 2 1 0 1 1500/viewport 27 67 true/end",
            "Set-Up_additionalCharacters": "Haley 35 76 1/Alex 36 76 3",
            "MainEvent_additionalCharacters": "Haley 30 70 2/Alex 32 70 2",
            "Set-Up_additionalCharacters_y2": "Haley 38 72 3/Alex 39 72 1",
            "Haley": "I love the Egg Festival!$h",
            "Haley_spouse": "Good luck honey!$l",
        })
        _write_xnb(self.root, "Data/Festivals/winter8", {
            "Set-Up_additionalCharacters": "Haley 70 32 2/Alex 72 32 2",
            "Main-Event_additionalCharacters": "Haley 71 34 0/Alex 73 34 0",
            "afterIceFishing": "pause 500/specificTemporarySprite iceFishingCatch/jump Haley/end",
            "Haley": "Too cold!",
        })

    def test_import_vanilla_npc_routine_and_template_clone(self):
        imp = import_vanilla_npc_routine("Haley", content_root=self.root)
        self.assertEqual(imp.npc_name, "Haley")
        self.assertEqual(imp.outfit_frame_counts.get("default"), 52)
        self.assertEqual(imp.outfit_frame_counts.get("beach"), 20)

        keys = {r.resolved_schedule_key() for r in imp.routine.rules}
        self.assertTrue({"spring", "rain", "fall_Mon", "GreenRain"}.issubset(keys))

        clip_keys = {c.schedule_animation_key for c in imp.event_assets.clips}
        self.assertEqual(clip_keys, {"haley_photo", "haley_sleep"})
        photo_clip = next(c for c in imp.event_assets.clips if c.schedule_animation_key == "haley_photo")
        self.assertEqual(photo_clip.pixel_offset, (0, 4))
        self.assertEqual(photo_clip.schedule_dialogue_mode, "line")

        egg = imp.routine.get_festival("spring13")
        self.assertTrue(egg.attends)
        self.assertEqual((egg.year1.setup.x, egg.year1.setup.y), (35, 76))
        self.assertTrue(egg.year2_override)
        self.assertEqual((egg.year2.setup.x, egg.year2.setup.y), (38, 72))
        staging_kinds = {a.kind for a in egg.year1.setup.staging}
        self.assertTrue({"show_frame", "emote", "advanced_move"}.issubset(staging_kinds))

        w8 = imp.routine.get_festival("winter8")
        self.assertTrue(w8.attends)
        self.assertIsNotNone(w8.year1.main_event)
        all_w8_staging = (w8.year1.setup.staging if w8.year1.setup else ()) + (w8.year1.main_event.staging if w8.year1.main_event else ())
        self.assertTrue(any(a.post_event_key == "afterIceFishing" for a in all_w8_staging))

        # Clone as safe copyright-free template (strips vanilla dialogue, keeps layout & structure)
        cloned = clone_vanilla_routine_as_template("Haley", "mira", content_root=self.root)
        for rule in cloned.routine.rules:
            for st in rule.stops:
                self.assertEqual(st.dialogue_text, "")
        self.assertTrue(all(c.schedule_animation_key.startswith("mira_") for c in cloned.event_assets.clips))

    def test_crowd_and_crowd_sprite_loading(self):
        fest_crowd = load_festival_crowd("spring13", year=1, phase="set_up", content_root=self.root)
        names = {a.npc_name for a in fest_crowd}
        self.assertEqual(names, {"Haley", "Alex"})

        daily_crowd = load_daily_crowd("Town", season="spring", weekday="Mon", time=1000, content_root=self.root)
        self.assertTrue(any(a.npc_name == "Alex" for a in daily_crowd))

        sprite = load_crowd_sprite_image("Alex", facing="down", season="spring", content_root=self.root)
        self.assertIsNotNone(sprite)
        self.assertEqual(sprite.size, (16, 32))


if __name__ == "__main__":
    unittest.main()
