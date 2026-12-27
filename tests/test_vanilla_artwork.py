"""Synthetic stock-content fixtures, plus opt-in verification from a local install."""
import hashlib
import os
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

from meetcute.artwork_grid import draw_cell
from meetcute.artwork_reference import SpriteReferenceDialog
from meetcute.artwork_stage import FrameStage
from meetcute.theme import apply_theme
from meetcute_core.artwork_context import ArtworkClip
from meetcute_core.vanilla_artwork import discover, reference_catalog, reference_info
from meetcute_core.vanilla_story import VANILLA_NPCS
from meetcute_core.xnb_preview import XnbError, string_dictionary
from tests.qt_support import QtTestCase


CANONICAL_ROMANCEABLE_NPCS = tuple(npc["name"] for npc in VANILLA_NPCS.values())
CONTENT = Path(os.environ.get("MEETCUTE_TEST_CONTENT",
                              "/Volumes/Just for Fun/SteamLibrary/steamapps/common/Stardew Valley/Contents/Resources/Content"))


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
    payload.extend(_encode_7bit(0))  # shared resources = 0
    payload.extend(_encode_7bit(1))  # primary reader index = 1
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


def _make_texture_xnb(width: int, height: int) -> bytes:
    readers = ["Microsoft.Xna.Framework.Content.Texture2DReader"]
    pixels = bytes(width * height * 4)
    body = struct.pack("<5i", 0, width, height, 1, len(pixels)) + pixels
    return _wrap_xnb(readers, body)


def _fixture(root, relative, content):
    data = _make_string_dict_xnb(content) if isinstance(content, dict) else content
    path = root / (relative + ".xnb")
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(data)
    return path


class ActionDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        _fixture(self.root, "Maps/Town", b"marker")
        _fixture(self.root, "Data/animationDescriptions", {
            "staff_fish": "27 20/24 24 4 27/20 27/silent/laying_down/offset -1 3",
            "mira_read": "19/19/19",
            "mira_beach_hat": "16/16 17/16",
            "someone_else": "16/18 19/20",
        })
        _fixture(self.root, "Characters/schedules/Mira", {
            "spring": '900 Beach 2 4 0 staff_fish/1810 Town 1 3 1 "someone_else"/1900 Town 4 2 1 missing_clip'
        })

    def test_alias_phase_order_holds_offsets_and_outfit(self):
        data = discover(self.root, "Mira", "default", 36)
        actions = {a.id: a for a in data.actions}
        self.assertEqual(set(actions), {"game:Mira:staff_fish", "game:Mira:mira_read"})
        fish = actions["game:Mira:staff_fish"]
        self.assertEqual(fish.cells, (27, 20, 24, 4))
        self.assertEqual(fish.preview.frames, (27, 20, 24, 24, 4, 27, 20, 27))
        self.assertEqual([c.phase for c in fish.phases], ["Opening", "Loop", "Ending"])
        self.assertTrue(fish.estimated)
        self.assertEqual(fish.offset, (-1, 3))
        self.assertIn("Lying down", fish.flags)
        self.assertIn("Beach 900", fish.uses[0].label)
        self.assertFalse(actions["game:Mira:mira_read"].playable)
        self.assertIn("missing_clip", " ".join(data.notes))
        self.assertFalse(data.kiss_index)
        self.assertEqual([a.cells for a in discover(self.root, "Mira_Beach", None, 20).actions], [(16, 17)])

    def test_event_calls_group_by_sequence_timing_and_texture(self):
        _fixture(self.root, "Data/Events/Town", {
            "3/t 900 1200": 'showFrame Mira 22/showFrame Mira 19/animate Mira true false 130 20 4 20/'
                            'speak Mira "ignore/animate Mira true true 33 8 10"/changeSprite Mira Work/'
                            'animate Mira true false 500 7 8/showFrame Mira 9',
            "4": "animate Mira true false 130 20 4 20/animate Mira false true 500 20 4 20",
        })
        groups = [a for a in discover(self.root, "Mira", "default", 36).actions if a.section == "Events"]
        self.assertEqual(len(groups), 3)
        stills, first, second = groups
        self.assertFalse(stills.playable)
        self.assertEqual(stills.cells, (22, 19))
        self.assertEqual(len(first.uses), 2)
        self.assertEqual(first.preview.frames, (20, 4, 20))
        self.assertTrue(first.preview.flip)
        self.assertEqual(first.preview.mode, "once")
        self.assertEqual(first.preview.durations, (130,) * 3)
        self.assertNotEqual(first.id, second.id)
        self.assertEqual(second.preview.durations, (500,) * 3)
        self.assertFalse(second.preview.flip)
        self.assertEqual(second.preview.mode, "loop")
        special = discover(self.root, "Mira", "work", 20)
        self.assertEqual([a.cells for a in special.actions], [(7, 8), (9,)])

    def test_malformed_data_and_partial_sheet_leave_usable_references(self):
        _fixture(self.root, "Data/Characters", b"Invalid data")
        _fixture(self.root, "Data/Events/Town", b"Invalid data")
        data = discover(self.root, "Mira", None, 20)
        self.assertTrue(any("Character data" in s for s in data.notes))
        self.assertTrue(any("Events/Town" in s for s in data.notes))
        self.assertTrue(all(i < 20 for i in data.labels))
        self.assertIn(27, data.actions[0].cells)
        self.assertFalse(discover(None, "Mira", "default", 20).actions)
        with self.assertRaises(XnbError):
            reference_info(self.root, "../Mira", "default")
        self.assertFalse(discover(self.root, "../Mira", "default", 20).actions)
        self.assertFalse(reference_catalog(None))

    def test_incomplete_sequence_never_becomes_an_inaccurate_preview(self):
        _fixture(self.root, "Data/animationDescriptions", {"mira_turn": "17/18 ? 19/17"})
        action, = discover(self.root, "Mira", "default", 20).actions
        self.assertEqual(action.cells, (17, 18, 19))
        self.assertFalse(action.playable)
        self.assertTrue(action.issues)


class ReferenceBrowseTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def _dialog(self, root, **kwargs):
        dialog = SpriteReferenceDialog(root, **kwargs)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        return dialog

    def test_empty_and_disappearing_game_files_clear_comparison(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        empty = self._dialog(root)
        self.assertFalse(empty.compare.isEnabled())
        self.assertIsNone(empty.sheet)
        _fixture(root, "Maps/Town", b"marker")
        _fixture(root, "Characters/Abigail", _make_texture_xnb(64, 128))
        beach = _fixture(root, "Characters/Abigail_Beach", _make_texture_xnb(64, 160))
        dialog = self._dialog(root)
        self.assertTrue(dialog.compare.isEnabled())
        self.assertEqual(dialog.sheet.frame_count, 16)
        beach.unlink()
        dialog.outfit.setCurrentText("Beach")
        self.assertFalse(dialog.compare.isEnabled())
        self.assertIsNone(dialog.sheet)
        self.assertIsNone(dialog.studio.sheet)
        dialog.outfit.setCurrentText("Default")
        self.assertTrue(dialog.compare.isEnabled())
        self.assertTrue(self._dialog(root, can_compare=False).compare.isHidden())

    def test_floor_alignment_and_offsets_keep_mixed_compare_geometry(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        _fixture(root, "Maps/Town", b"marker")
        _fixture(root, "Characters/Abigail", _make_texture_xnb(64, 128))
        view = self._dialog(root).studio
        other = SimpleNamespace(display_size=(16, 24))
        bear = SimpleNamespace(display_size=(32, 32))
        samples = [(view.sheet,), (other,), (bear,)]
        one = ArtworkClip("Open", (3,), (100,), offset=(16, 40))
        two = ArtworkClip("Loop", (9,), (200,), offset=(-8, -16), flip=True)
        action = SimpleNamespace(phases=(one, two), offset=(0, 0))
        with patch.object(view, "action", action):
            zoom, poses = view.stage._placements(samples, 220, 260, 1, one)
            second_zoom, shifted = view.stage._placements(samples, 220, 260, 1, two)
            self.assertEqual(zoom, second_zoom)
            self.assertEqual(len({floor for box, target, floor in poses + shifted}), 1)
            for box, target, floor in poses + shifted:
                self.assertTrue(box.contains(target))
            self.assertEqual(poses[0][1].bottom() + 1 - poses[0][2], 10 * zoom)
            self.assertEqual(poses[0][1].center().x() - poses[0][0].center().x(), 4 * zoom)
            self.assertEqual(shifted[0][1].bottom() + 1 - shifted[0][2], -4 * zoom)
            self.assertEqual(poses[1][1].height(), 24 * zoom)
            self.assertEqual(poses[2][1].width(), 32 * zoom)
            for _, target, floor in poses[1:]:
                self.assertEqual(target.bottom() + 1, floor)

    def test_flip_uses_current_phase_and_supports_minimal_studio(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        _fixture(root, "Maps/Town", b"marker")
        _fixture(root, "Characters/Abigail", _make_texture_xnb(64, 128))
        active = self._dialog(root).studio
        view = SimpleNamespace(sheet=active.sheet, pixmap=active.pixmap, clip=active.clip,
                               current_frame=0, join_start=None, all_walks=False,
                               reference=None, preview_zoom=2, background="checker",
                               pixel_grid=False, baseline=True)
        stage = FrameStage(view)
        self.addCleanup(stage.deleteLater)
        flips = []

        def record_flip(*args):
            flips.append(args[6])
            return draw_cell(*args)

        with patch("meetcute.artwork_stage.draw_cell", record_flip):
            stage.grab()
            self.assertIs(flips[-1], False)
            view.current_phase = ArtworkClip("Loop", (0,), (100,), flip=True)
            stage.grab()
            self.assertIs(flips[-1], True)

    @unittest.skipUnless((CONTENT / "Data/Characters.xnb").is_file(), "Set MEETCUTE_TEST_CONTENT for local validation")
    def test_installed_reference_browser_all_sheets_and_repeated_occurrences(self):
        catalog = reference_catalog(CONTENT)
        assets = {CONTENT / (info.asset + ".xnb") for info in catalog}
        original = {file: hashlib.sha256(file.read_bytes()).digest() for file in assets}
        dialog = self._dialog(CONTENT)
        studio = dialog.studio
        self.assertTrue(studio.paint_button.isHidden())
        self.assertTrue(studio.organize.isHidden())
        self.assertFalse(studio.grid.allow_review)
        self.assertTrue(studio.mark_row.isHidden())
        inspected, kisses, sleeps, descriptions = set(), set(), set(), set()
        for i in range(dialog.npc.count()):
            dialog.npc.setCurrentIndex(i)
            for j in range(dialog.outfit.count()):
                dialog.outfit.setCurrentIndex(j)
                self.app.processEvents()
                info = dialog.outfit.currentData()
                inspected.add(info)
                with self.subTest(asset=info.asset):
                    sheet, ctx = dialog.sheet, studio.context
                    self.assertIsNotNone(sheet, dialog.details.text())
                    self.assertEqual((sheet.frame_width, sheet.frame_height), (info.frame_width, info.frame_height))
                    self.assertEqual(set(ctx.by_cell), set(range(sheet.frame_count)))
                    self.assertEqual(len(ctx.by_id), len(ctx.actions))
                    for a in ctx.reference_actions:
                        if a.id.count(":") == 2:
                            descriptions.add(a.id.split(":")[-1])
                        self.assertTrue(all(0 <= n < sheet.frame_count for n in a.cells), a)
                        if a.playable:
                            studio.play_group(a.id)
                            self.assertEqual(studio.action.id, a.id)
                            self.assertEqual(studio.clip.frames, a.preview.frames)
                            self.assertEqual(studio.timer.interval(), a.preview.durations[0])
                            studio.stop_playback()
                    if info.npc in CANONICAL_ROMANCEABLE_NPCS:
                        names = {a.name: a for a in ctx.reference_actions}
                        if info.owner == "default":
                            self.assertIn("Flower dance", names)
                            kisses.add(names["Kiss"].cells)
                            sleeps.add(names["Sleep"].cells)
                        elif info.owner == "beach":
                            self.assertNotIn("Kiss", names)
                            self.assertNotIn("Sleep", names)
        self.assertEqual(inspected, set(catalog))
        definitions = string_dictionary((CONTENT / "Data/animationDescriptions.xnb").read_bytes())
        self.assertEqual(descriptions, set(definitions))
        expected = {(person, owner) for person in CANONICAL_ROMANCEABLE_NPCS
                    for owner in ("default", "winter", "beach")}
        self.assertTrue(expected.issubset({(sheet.npc, sheet.owner) for sheet in catalog}))
        self.assertEqual((len(kisses), len(sleeps)), (9, 8))
        dialog.npc.setCurrentText("Shane")
        for key in ("shane_work", "shane_drink"):
            uid = "game:Shane:" + key
            studio.select_frame(20, uid)
            self.assertEqual(studio.action.id, uid)
            studio.play_group(uid)
            self.assertEqual(studio.action.id, uid)
        studio.seek(8)
        self.assertEqual(studio.current_frame, 20)
        dialog.outfit.setCurrentText("Beach")
        self.assertFalse(studio.timer.isActive())
        self.assertNotIn(uid, studio.context.by_id)
        dialog.outfit.setCurrentText("Default")
        self.assertEqual(studio.action.id, uid)
        self.assertEqual(studio.step, 8)
        dialog.compare.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.sheet.label, "Shane · Default")
        self.assertEqual(original, {file: hashlib.sha256(file.read_bytes()).digest() for file in assets})


@unittest.skipUnless((CONTENT / "Data/Characters.xnb").is_file(), "Set MEETCUTE_TEST_CONTENT for local validation")
class InstalledActionsTests(unittest.TestCase):
    def test_stock_shapes_aliases_and_specific_timelines(self):
        def actions(name, owner="default"):
            return {a.name: a for a in discover(CONTENT, name, owner, 60).actions}
        self.assertEqual(reference_info(CONTENT, "Leo").asset, "Characters/ParrotBoy")
        self.assertEqual(reference_info(CONTENT, "ParrotBoy_Winter").npc, "Leo")
        self.assertEqual(reference_info(CONTENT, "Krobus_Trenchcoat").frame_height, 24)
        self.assertEqual(reference_info(CONTENT, "Dwarf").frame_height, 24)
        self.assertEqual(reference_info(CONTENT, "Bear").frame_width, 32)
        self.assertEqual(actions("Maru_Hospital")["Hospital · 7 · Stills"].cells, (18, 17, 0, 16))
        self.assertIn("Fishing", actions("Willy"))
        self.assertIn("Beach", actions("Vincent"))
        self.assertEqual(actions("Emily")["Kiss"].cells, actions("Emily")["Sleep"].cells)
        self.assertEqual(actions("Emily_Beach")["Beach dance"].cells, (17, 16, 18, 20, 21))
        self.assertEqual(actions("Sam")["Pool"].cells, (4, 34, 38))
        self.assertEqual(len(actions("Sam")["Pool"].phases[1].frames), 32)
        self.assertEqual(actions("Penny")["Read"].preview.frames, (16, 17, 19, 18, 19, 17, 16))
        self.assertEqual(actions("Haley")["Photo"].steps, 91)
        self.assertEqual(actions("Haley_Beach")["Beach towel"].offset, (0, 16))
        self.assertEqual(actions("Sebastian")["Spouse patio"].offset, (16, 40))
        self.assertEqual(actions("Alex")["Profile emote"].preview.durations, (170,) * 8)
        self.assertEqual(actions("Alex")["Flower dance"].phases[1].durations, (300, 300))
        self.assertEqual(actions("Abigail")["Flower dance"].phases[1].durations, (600, 600))
        tempi = {a.preview.durations[0] for a in actions("Elliott").values()
                 if a.section == "Events" and a.playable and a.preview.frames == (36, 37)}
        self.assertEqual(tempi, {236, 250, 316, 208})
