"""Full-resolution portraits from selected PNG to the Content Patcher pack."""

import copy
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from meetcute_core.artwork import portrait_scale
from meetcute_core.artwork_review import load_review_sheet, render_artwork_review_html
from meetcute_core.exporting import build_mod_archive, validate_character
from meetcute_core.hd_portraits import (
    SCALE_UP_ID, SCALE_UP_MIN_VERSION, SCALE_UP_TOKEN, SCALE_UP_URL,
    project_uses_hd_portraits, register_portraits, require_scale_up,
)
from meetcute_core.projects import new_project
from meetcute_core.story import exported_npc_id
from meetcute_core.world import new_companion, new_world


class PortraitTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.document = new_project()
        self.character = self.document["character"]
        self.character.update(name="Mira", internal_name="Mira", romanceable=False)
        self.sprite = self.sheet("sprites.png", (64, 480))
        self.native = self.sheet("portrait.png", (128, 192))
        self.hd = self.sheet("hd.png", (256, 384))

    def sheet(self, filename, size):
        path = self.root / filename
        info = PngInfo()
        info.add_text("Description", filename + " · retain metadata")
        with Image.new("RGBA", size, "#668890") as image:
            image.putpixel((size[0]-1, size[1]-1), (210, 34, 89, 172))
            image.save(path, pnginfo=info)
        return path

    def archive(self, portrait, **kwargs):
        data = build_mod_archive(self.character, portrait, self.sprite, project_root=self.root, **kwargs)
        with ZipFile(io.BytesIO(data)) as archive:
            files = {name.removeprefix("[CP] Mira/"): archive.read(name) for name in archive.namelist()}
        return json.loads(files["manifest.json"]), json.loads(files["content.json"])["Changes"], files

    def assert_expression_map(self, row, target, path, changes, files):
        """Simulate the physical-width addressing used by Stardew's dialogue draw."""
        with Image.open(path) as sheet:
            width, height = sheet.size
        size = width // 2
        self.assertEqual((row["Asset"], row["Scale"]), (target, 1))
        replacements = row["PixelReplacements"]
        self.assertEqual(len(replacements), 2 * (height // size))
        for index, face in enumerate(replacements):
            self.assertEqual((face["X"], face["Y"]), (64 * index % width, 64 * (64 * index // width)))
            load, edit = [p for p in changes if p["Target"] == face["FromAsset"]]
            self.assertEqual((load["Action"], edit["Action"], edit["PatchMode"]), ("Load", "EditImage", "Replace"))
            with Image.open(io.BytesIO(files[load["FromFile"]])) as cell:
                self.assertEqual(cell.size, (size, size))
                self.assertIsNone(cell.getbbox())
            self.assertEqual(files[edit["FromFile"]], path.read_bytes())
            self.assertEqual(edit["FromArea"], {
                "X": index % 2 * size, "Y": index // 2 * size, "Width": size, "Height": size,
            })
            self.assertEqual(edit["ToArea"], {"X": 0, "Y": 0, "Width": size, "Height": size})

    def test_scale_requires_complete_square_cells_and_whole_number_ratio(self):
        for size, expected in [((128, 192), 1), ((384, 576), 3), ((1024, 2560), 8),
                               ((1024, 2559), 0), ((130, 325), 0), ((0, 0), 0), ((512, 512), 0)]:
            with self.subTest(size=size):
                self.assertEqual(portrait_scale(*size), expected)
        invalid = self.sheet("partial.png", (1024, 2559))
        issues = validate_character(self.character, invalid, self.sprite)
        self.assertTrue(any(issue["field"] == "portrait" and issue["level"] == "error" for issue in issues))

    def test_selected_pngs_remain_byte_identical_and_runtime_receives_exact_load_targets(self):
        main = self.sheet("main.png", (1024, 2560))
        winter = self.sheet("winter.png", (512, 768))
        appearances = {"winter": {"portrait": winter}, "spring": {"portrait": self.native},
                       "beach": {"portrait": self.hd, "sprite": self.sprite}}
        original = copy.deepcopy((self.document, appearances))
        manifest, changes, files = self.archive(main, appearances=appearances, project_document=self.document)
        self.assertEqual((self.document, appearances), original)
        self.assertEqual(manifest["Dependencies"], [{
            "UniqueID": "Arborsm.ScaleUpUnofficial", "MinimumVersion": "2.7.0", "IsRequired": True
        }])
        registration, = [p for p in changes if p["Target"] == "{{Arborsm.ScaleUpUnofficial/Assets}}"]
        self.assertEqual(registration["Action"], "EditData")
        target = "Portraits/" + exported_npc_id(self.character)
        rows = {row["Asset"]: row for row in registration["Entries"][manifest["UniqueID"]]}
        self.assertEqual(set(rows), {target, target + "_winter", target + "_beach"})
        for name, path in [(target, main), (target + "_winter", winter), (target + "_beach", self.hd)]:
            self.assert_expression_map(rows[name], name, path, changes, files)
        expected = {target: main, target + "_spring": self.native, target + "_winter": winter,
                    target + "_beach": self.hd}
        for patch_data in changes:
            if patch_data["Action"] == "Load" and patch_data["Target"] in expected:
                self.assertEqual(files[patch_data["FromFile"]], expected.pop(patch_data["Target"]).read_bytes())
        self.assertEqual(expected, {})
        self.assertEqual(files["assets/sprites.png"], self.sprite.read_bytes())
        self.assertEqual(files["assets/appearances/beach/sprites.png"], self.sprite.read_bytes())
        self.assertIn(SCALE_UP_URL, files["README.txt"].decode())

    def test_native_sheet_needs_no_runtime_but_one_hd_override_does(self):
        manifest, changes, files = self.archive(self.native)
        self.assertNotIn("Dependencies", manifest)
        self.assertNotIn(SCALE_UP_TOKEN, {p["Target"] for p in changes})
        self.assertNotIn(SCALE_UP_URL, files["README.txt"].decode())
        manifest, changes, files = self.archive(self.native, appearances={"winter": {"portrait": self.hd}})
        registration, = [p for p in changes if p["Target"] == SCALE_UP_TOKEN]
        row, = registration["Entries"][manifest["UniqueID"]]
        self.assert_expression_map(row, f"Portraits/{exported_npc_id(self.character)}_winter", self.hd, changes, files)

    def test_hd_dialogue_validation_counts_actual_expressions_in_each_variant(self):
        main = self.sheet("large.png", (1024, 2560))
        self.character["dialogues"][0]["text"] = "Test.$9"
        issues = validate_character(self.character, main, self.sprite, appearances={"winter": {"portrait": self.hd}})
        errors = [issue for issue in issues if issue["level"] == "error"]
        self.assertEqual([issue["field"] for issue in errors], ["appearances.winter.portrait"])
        self.assertIn("6-frame", errors[0]["message"])
        self.character["dialogues"][0]["text"] = "Test.$10"
        issues = validate_character(self.character, main, self.sprite)
        self.assertTrue(any("10-frame" in issue["message"] for issue in issues if issue["level"] == "error"))

    def test_companion_registration_survives_flattening_exactly_once(self):
        actor = new_companion("Patti")
        actor["artwork"] = {"portrait": self.hd.name, "sprite": self.sprite.name}
        world = {**new_world(), "characters": [actor]}
        self.assertTrue(project_uses_hd_portraits({**self.document, "world": world}, self.root / "character.json"))
        manifest, changes, files = self.archive(self.native, world=world)
        self.assertEqual([dep["UniqueID"] for dep in manifest["Dependencies"]], [SCALE_UP_ID])
        rows = [row for p in changes if p["Target"] == SCALE_UP_TOKEN for value in p["Entries"].values() for row in value]
        row, = rows
        self.assert_expression_map(row, f"Portraits/{exported_npc_id(actor['character'])}", self.hd, changes, files)

    def test_only_ready_events_bring_in_their_hd_outfits(self):
        from meetcute_core.event_assets import EventAssetPack, EventOutfit, serialize_event_assets
        from meetcute_core.story import (
            ActorPlacement, Beat, DialogueAnchor, OutfitAction, SceneCut, StoryEvent, serialize_event,
        )

        outfit = EventOutfit(id="fest", name="Festival", suffix="Fest",
                             sprite_ref=self.sprite.name, portrait_ref=self.hd.name)
        assets = serialize_event_assets(EventAssetPack(outfits=(outfit,)))
        self.document["event_assets"] = assets
        actor = ActorPlacement(id="a", actor_id="$npc", x=32, y=62, facing=2)
        player = ActorPlacement(id="b", actor_id="farmer", x=32, y=64, facing=0)
        beat = Beat(id="greeting", cues=(OutfitAction(id="swap", outfit_id="fest"),),
                    anchor=DialogueAnchor(text="Hello!"))
        cut = SceneCut(id="greet", actors=(actor, player), beats=(beat,))
        event = serialize_event(StoryEvent(id="festival", game_event_slug="fest", scenes=(cut,)))
        self.character["events"] = [event]
        self.assertFalse(project_uses_hd_portraits(self.document, self.root / "character.json"))
        event["status"] = "ready"
        self.assertTrue(project_uses_hd_portraits(self.document, self.root / "character.json"))
        manifest, changes, files = self.archive(self.native, event_assets=assets)
        registration, = [p for p in changes if p["Target"] == SCALE_UP_TOKEN]
        row, = registration["Entries"][manifest["UniqueID"]]
        self.assert_expression_map(row, f"Portraits/{exported_npc_id(self.character)}_Fest", self.hd, changes, files)
        self.assertEqual(files["assets/event_outfits/fest_portrait.png"], self.hd.read_bytes())

    def test_event_art_is_registered_from_bytes_and_existing_minimum_is_not_lowered(self):
        dep = {"UniqueID": SCALE_UP_ID.lower(), "IsRequired": False, "MinimumVersion": "3.0.0"}
        manifest = {"UniqueID": "Test.Story", "Dependencies": [dep]}
        changes = [{"Action": "Load", "Target": "Portraits/Actor_Fancy", "FromFile": "event.png"}]
        files = {"event.png": self.hd.read_bytes()}
        self.assertTrue(register_portraits(manifest, changes, files, {}))
        row, = changes[-1]["Entries"]["Test.Story"]
        self.assert_expression_map(row, "Portraits/Actor_Fancy", self.hd, changes, files)
        self.assertEqual(len(manifest["Dependencies"]), 1)
        self.assertTrue(dep["IsRequired"])
        self.assertEqual(dep["MinimumVersion"], "3.0.0")
        dep["MinimumVersion"] = "2.1.0"
        require_scale_up(manifest["Dependencies"])
        self.assertEqual(dep["MinimumVersion"], SCALE_UP_MIN_VERSION)

    def test_selected_version_and_variants_control_proactive_requirement(self):
        file = self.root / "character.json"
        self.document["artwork"]["portrait"] = {
            "original": self.hd.name, "prepared": self.native.name, "selected": "prepared",
        }
        self.assertFalse(project_uses_hd_portraits(self.document, file))
        self.document["artwork"]["portrait"]["selected"] = "original"
        self.assertTrue(project_uses_hd_portraits(self.document, file))
        self.document["artwork"]["portrait"] = self.native.name
        self.document["artwork"]["variants"] = {"beach": {"portrait": self.hd.name}}
        self.assertTrue(project_uses_hd_portraits(self.document, file))
        self.assertFalse(project_uses_hd_portraits(self.document, None))

    def test_html_review_retains_original_resolution_and_requires_opt_in_for_references(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from meetcute.artwork_review import ArtworkReviewDialog

        app = QApplication.instance() or QApplication([])
        sheet = load_review_sheet(self.hd, "portrait", "Current")
        report = render_artwork_review_html("Mira", {"portrait": sheet})
        self.assertIn("canvas.width=sheet.frameWidth", report)
        self.assertIn("Scale Up Unofficial", report)
        dialog = ArtworkReviewDialog("Mira", {"portrait": sheet})
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.load_reference("portrait", self.native, "Private reference"))
        path = self.root / "test.html"
        with patch("meetcute.artwork_review.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            dialog.save_html()
            self.assertNotIn("Private reference", path.read_text())
            dialog.include_references.setChecked(True)
            dialog.save_html()
            self.assertIn("Private reference", path.read_text())
            self.assertFalse(dialog.include_references.isChecked())
        dialog.close()
        app.processEvents()
