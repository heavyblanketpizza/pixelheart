"""Behavioral tests for export boundaries; no game installation is required."""

import copy
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image

from meetcute_core.exporting import ExportValidationError, build_mod_archive, validate_character
from meetcute_core.projects import load_project, resolve_artwork


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.portrait = Path(self.temporary.name) / "portraits.png"
        self.sprite = Path(self.temporary.name) / "sprites.png"
        Image.new("RGBA", (128, 192), (180, 90, 120, 255)).save(self.portrait)
        Image.new("RGBA", (64, 128), (90, 180, 120, 255)).save(self.sprite)
        self.data = {
            "id": "project-123", "name": "Mira", "internal_name": "Mira",
            "tagline": "A new beginning", "pronouns": "she/her", "age": "adult",
            "season": "spring", "day": 16, "romanceable": False,
            "manners": "polite", "social_anxiety": "outgoing", "optimism": "positive",
            "home_map": "Town", "home_x": 28, "home_y": 67,
            "dialogues": [{"id": "line1", "trigger": "Introduction", "text": "Hi, @! I'm Mira.$h"},
                          {"id": "line2", "trigger": "Mon", "text": "A new week.$h"}],
            "schedule": [{"id": "stop1", "time": "09:00", "location": "Town", "x": 28, "y": 67, "facing": "down", "activity": "Read a book"},
                         {"id": "stop2", "time": "1800", "location": "Town", "x": 29, "y": 67, "facing": 1}],
            "gifts": {"love": ["Sunflower", "66"], "like": ["Coffee"], "dislike": ["Clay"], "hate": ["Trash"]},
            "events": [{"id": "event1", "name": "By the river", "description": "A story idea."}],
            "relationships": [{"id": "rel1", "name": "Leah", "relation": "friend"}],
        }

    def errors(self, data=None, portrait=None, sprite=None):
        return [issue for issue in validate_character(data or self.data, portrait or self.portrait, sprite or self.sprite)
                if issue["level"] == "error"]

    def test_archive_contains_resolvable_assets_and_game_entries(self):
        original = copy.deepcopy(self.data)
        blob = build_mod_archive(self.data, self.portrait, self.sprite)
        self.assertEqual(self.data, original)
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            root = "[CP] Mira/"
            read = lambda name: json.loads(archive.read(root + name))
            manifest, content = read("manifest.json"), read("content.json")
            self.assertEqual(content["Format"], "2.9.0")
            self.assertEqual(manifest["ContentPackFor"]["UniqueID"], "Pathoschild.ContentPatcher")
            changes = content["Changes"]
            for patch in changes:
                if patch["Action"] == "Load":
                    self.assertIn(root + patch["FromFile"], archive.namelist())
            character_patch = next(patch for patch in changes if patch["Target"] == "Data/Characters")
            npc_id, npc = next(iter(character_patch["Entries"].items()))
            self.assertTrue(npc_id.startswith(manifest["UniqueID"] + "_"))
            self.assertEqual(npc["DisplayName"], "Mira")
            self.assertEqual(npc["Home"][0]["Tile"], {"X": 28, "Y": 67})
            self.assertEqual(npc["Gender"], "Female")
            self.assertEqual(npc["Age"], "Adult")
            self.assertFalse(npc["CanBeRomanced"])
            self.assertEqual(read("assets/dialogue.json")["Introduction"], "Hi, @! I'm Mira.$h")
            self.assertEqual(read("assets/schedule.json")["spring"], "900 Town 28 67 2/1800 Town 29 67 1")
            taste = next(patch for patch in changes if patch["Target"] == "Data/NPCGiftTastes")["Entries"][npc_id]
            fields = taste.split("/")
            self.assertEqual([fields[index] for index in (1, 3, 5, 7, 9)], ["421 66", "395", "330", "168", ""])
            self.assertEqual(archive.read(root + "assets/portraits.png"), self.portrait.read_bytes())
            self.assertEqual(archive.read(root + "assets/sprites.png"), self.sprite.read_bytes())
            self.assertEqual(read("project.json")["character"], original)
            self.assertFalse(any(patch["Target"].startswith("Data/Events") for patch in changes))

    def test_missing_artwork_is_a_blocker_even_with_preview_urls(self):
        self.data["portrait_url"] = "preview-portrait.png"
        issues = validate_character(self.data)
        self.assertEqual({issue["field"] for issue in issues if issue["level"] == "error"}, {"portrait", "sprite"})
        with self.assertRaisesRegex(ExportValidationError, "Provide a complete local"):
            build_mod_archive(self.data)

    def test_shared_birthday_blocks_export_without_changing_character(self):
        self.data.update(season="summer", day=26)
        original = copy.deepcopy(self.data)
        issues = validate_character(self.data, self.portrait, self.sprite)
        conflicts = [issue for issue in issues if issue["field"] == "day"]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["level"], "error")
        self.assertIn("Leo", conflicts[0]["message"])
        with self.assertRaisesRegex(ExportValidationError, "Shared birthdays are not allowed"):
            build_mod_archive(self.data, self.portrait, self.sprite)
        self.assertEqual(self.data, original)

    def test_open_birthday_has_no_overlap_error(self):
        self.assertFalse([issue for issue in validate_character(self.data) if issue["field"] == "day"])

    def test_invalid_birthday_reports_errors_without_catalog_lookup_failure(self):
        for season, day, expected in [("monsoon", 4, "season"), ("spring", 29, "day"), ("spring", True, "day")]:
            with self.subTest(season=season, day=day):
                self.data.update(season=season, day=day)
                issues = validate_character(self.data)
                self.assertTrue(any(issue["field"] == expected and issue["level"] == "error" for issue in issues))

    def test_archive_includes_output_permissions_and_unofficial_disclaimer(self):
        with zipfile.ZipFile(io.BytesIO(build_mod_archive(self.data, self.portrait, self.sprite))) as archive:
            readme = archive.read("[CP] Mira/README.txt").decode("utf-8")


        notice = " ".join(readme.split())
        for required in (
            "use, copy, modify, and distribute MEETC#TE-owned template material",
            "free Stardew Valley NPC packs",
            "Recipients receive the same permission",
            "Retain this output-permission notice with the pack",
            "may not be sold, paywalled, require payment or a subscription for access, or earn Donation Points",
            "gameplay videos, recordings, and livestreams, including monetized content",
            "MEETC#TE claims no ownership of uploaded artwork, authored dialogue, character data",
            "does not authorize distributing the MEETC#TE editor",
            "MEETC#TE is not affiliated with, sponsored by, or endorsed by ConcernedApe or ConcernedApe LLC",
            "MEETC#TE grants no rights in those third-party works or marks",
        ):
            with self.subTest(required=required):
                self.assertIn(required, notice)

    def test_each_missing_artwork_path_returns_a_validation_error(self):
        for portrait, sprite, fields in (
            (None, self.sprite, {"portrait"}),
            (self.portrait, None, {"sprite"}),
            (None, None, {"portrait", "sprite"}),
        ):
            with self.subTest(fields=fields):
                with self.assertRaises(ExportValidationError) as raised:
                    build_mod_archive(self.data, portrait, sprite)
                self.assertEqual(
                    {issue["field"] for issue in raised.exception.issues if issue["level"] == "error"},
                    fields,
                )

    def test_string_artwork_paths_export_original_image_bytes(self):
        blob = build_mod_archive(self.data, str(self.portrait), str(self.sprite))
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            self.assertEqual(archive.read("[CP] Mira/assets/portraits.png"), self.portrait.read_bytes())
            self.assertEqual(archive.read("[CP] Mira/assets/sprites.png"), self.sprite.read_bytes())

    def test_sources_survive_export_with_asset_specific_credits_and_portable_paths(self):
        source = {"provider": "local-content-patcher", "asset": "Characters/Dialogue/Abigail",
                  "sha256": "a" * 64, "source_name": "Local Content Patcher export",
                  "attribution": "Original game content © ConcernedApe",
                  "source_url": "https://github.com/Pathoschild/StardewMods", "modified_game_possible": True}
        self.data["dialogues"][0]["source"] = copy.deepcopy(source)
        portrait_source = {**source, "asset": "Portraits/Abigail"}
        sprite_source = {**source, "asset": "Characters/Elliott"}
        document = {"character": copy.deepcopy(self.data), "artwork": {
            "portrait": {"original": "artwork/private-original-name.png", "prepared": "artwork/private-prepared.png",
                         "selected": "prepared", "source": portrait_source},
            "sprite": {"original": "artwork/private-upload.png", "selected": "original", "source_history": [sprite_source]},
            "variants": {"winter": {"portrait": {"original": "artwork/private-winter.png", "source": portrait_source}}},
        }}
        before = copy.deepcopy(document)
        blob = build_mod_archive(self.data, self.portrait, self.sprite, project_document=document,
                                 appearances={"winter": {"portrait": self.portrait}})
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            backup = json.loads(archive.read("[CP] Mira/project.json"))
            credits = archive.read("[CP] Mira/CREDITS.txt").decode()
            self.assertEqual(backup["character"]["dialogues"][0]["source"], source)
            self.assertEqual(backup["artwork"]["portrait"], {
                "original": "assets/portraits.png", "selected": "original", "source": portrait_source})
            self.assertEqual(backup["artwork"]["sprite"]["source_history"], [sprite_source])
            self.assertNotIn("source", backup["artwork"]["sprite"])
            self.assertEqual(backup["artwork"]["variants"]["winter"]["portrait"]["source"], portrait_source)
            self.assertIn("Dialogue (1 imported entries)", credits)
            self.assertIn("Default sprite — previous-sheet source (history only)", credits)
            self.assertIn("not permission to redistribute", credits)
            self.assertIn("changes from installed mods", credits)
            for private in ("private-original-name", "private-prepared", "private-upload", "private-winter", str(self.temporary.name)):
                self.assertNotIn(private, json.dumps(backup))
                self.assertNotIn(private, credits)
            extracted = Path(self.temporary.name) / "credited-export"
            archive.extractall(extracted)
        project_file = extracted / "[CP] Mira" / "project.json"
        reopened = load_project(project_file)
        self.assertEqual(resolve_artwork(reopened, project_file, "portrait").read_bytes(), self.portrait.read_bytes())
        self.assertEqual(reopened["artwork"]["sprite"]["source_history"], [sprite_source])
        self.assertEqual(document, before)

    def test_export_rejects_private_source_metadata(self):
        for source in ({"source_name": "/Users/private/game"}, {"path": "C:\\private\\sheet.png"}):
            with self.subTest(source=source):
                self.data["dialogues"][0]["source"] = source
                with self.assertRaises(ExportValidationError):
                    build_mod_archive(self.data, self.portrait, self.sprite)
        self.data["dialogues"][0].pop("source")
        document = {"character": self.data, "artwork": {"portrait": {
            "original": "artwork/a.png", "source_history": [{"url": "file:///Users/private/game"}]}}}
        with self.assertRaises(ExportValidationError):
            build_mod_archive(self.data, self.portrait, self.sprite, project_document=document)

    def test_full_dialogue_over_250_exports_without_truncation_and_upper_bound_blocks(self):
        self.data["dialogues"] = [{"id": str(i), "trigger": f"custom_{i}", "text": f"Line {i}"} for i in range(350)]
        with zipfile.ZipFile(io.BytesIO(build_mod_archive(self.data, self.portrait, self.sprite))) as archive:
            self.assertEqual(len(json.loads(archive.read("[CP] Mira/assets/dialogue.json"))), 350)
        self.data["dialogues"] = [{"id": str(i), "trigger": f"custom_{i}", "text": "Line"} for i in range(2001)]
        with self.assertRaisesRegex(ExportValidationError, "up to 2000"):
            build_mod_archive(self.data, self.portrait, self.sprite)

    def test_beach_respects_author_dialogue_opt_out_and_missing_outfit(self):
        beach = {"beach": {"portrait": self.portrait}}
        for enabled, looks, authored, expected in [(True, beach, True, "TRUE"), (False, beach, False, "FALSE"),
                                                    (True, {}, False, "FALSE")]:
            data = copy.deepcopy(self.data)
            data["island_visits"] = enabled
            if authored:
                data["dialogues"].append({"id": "holiday", "trigger": "Resort", "text": "I like the waves."})
            with zipfile.ZipFile(io.BytesIO(build_mod_archive(data, self.portrait, self.sprite, appearances=looks))) as archive:
                changes = json.loads(archive.read("[CP] Mira/content.json"))["Changes"]
                entry = next(c for c in changes if c["Target"] == "Data/Characters")
                npc = next(iter(entry["Entries"].values()))
                self.assertEqual(npc["CanVisitIsland"], expected)
                lines = json.loads(archive.read("[CP] Mira/assets/dialogue.json"))
                self.assertEqual(lines.get("Resort"), "I like the waves." if authored else None)

    def test_qualified_beach_drink_key_survives_export_and_project_backup(self):
        from meetcute_core.routine import serialize_routine
        from meetcute_core.routine_migration import migrate_character_to_routine
        from meetcute_core.story import exported_npc_id

        self.data["routine"] = serialize_routine(migrate_character_to_routine(self.data))
        beach = Path(self.temporary.name) / "beach.png"
        Image.new("RGBA", (64, 160), "blue").save(beach)
        key = exported_npc_id(self.data).lower() + "_beach_drink"
        clip = {"id": "drink", "name": "Drink", "schedule_animation_key": key,
                "steps": [{"frame": i} for i in (16, 17, 18, 19, 18, 17)]}
        blob = build_mod_archive(
            self.data, self.portrait, self.sprite, appearances={"beach": {"sprite": beach}},
            project_document={"character": self.data, "event_assets": {"clips": [clip]}},
        )
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            changes = json.loads(archive.read("[CP] Mira/content.json"))["Changes"]
            backup = json.loads(archive.read("[CP] Mira/project.json"))
        animations = [p["Entries"][key] for p in changes
                      if p["Target"] == "Data/animationDescriptions" and key in p["Entries"]]
        self.assertEqual(animations, ["16/16 17 18 19 18 17/16"])
        self.assertEqual(backup["event_assets"]["clips"][0]["schedule_animation_key"], key)

    def test_romance_custom_mapping_does_not_require_a_kiss_on_beach(self):
        beach = Path(self.temporary.name) / "beach.png"
        Image.new("RGBA", (64, 160), "blue").save(beach)
        Image.new("RGBA", (64, 480), "green").save(self.sprite)
        self.data.update(romanceable=True, kiss_sprite_index=35, kiss_sprite_facing_right=False)
        variants = {"beach": {"sprite": beach}}
        blob = build_mod_archive(self.data, self.portrait, self.sprite, appearances=variants)
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            changes = json.loads(archive.read("[CP] Mira/content.json"))["Changes"]
            npc = next(iter(next(c for c in changes if c["Target"] == "Data/Characters")["Entries"].values()))
            self.assertEqual(npc["KissSpriteIndex"], 35)
            self.assertIs(npc["KissSpriteFacingRight"], False)
            self.assertEqual(npc["CanVisitIsland"], "TRUE")
        winter = Path(self.temporary.name) / "winter.png"
        Image.new("RGBA", (64, 416), "blue").save(winter)
        variants["winter"] = {"sprite": winter}
        self.data["kiss_sprite_index"] = 52
        issues = validate_character(self.data, self.portrait, self.sprite, appearances=variants)
        self.assertEqual([i["field"] for i in issues if i["level"] == "error"], ["appearances.winter.sprite"])

    def test_appearance_assets_preserve_bytes_and_have_resolvable_game_entries(self):
        winter_portrait = Path(self.temporary.name) / "winter-portrait.png"
        beach_sprite = Path(self.temporary.name) / "beach-sprite.png"
        Image.new("RGBA", (128, 256), (60, 90, 210, 255)).save(winter_portrait)
        Image.new("RGBA", (64, 128), (220, 170, 70, 255)).save(beach_sprite)
        appearances = {
            "winter": {"portrait": winter_portrait, "sprite": self.sprite},
            "beach": {"sprite": beach_sprite},
        }
        original = copy.deepcopy(appearances)
        blob = build_mod_archive(self.data, self.portrait, self.sprite, appearances=appearances)
        self.assertEqual(appearances, original)
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            root = "[CP] Mira/"
            content = json.loads(archive.read(root + "content.json"))
            changes = content["Changes"]
            npc_id, npc = next(iter(next(patch for patch in changes if patch["Target"] == "Data/Characters")["Entries"].items()))
            self.assertEqual(npc["TextureName"], npc_id)
            self.assertEqual(npc["CanVisitIsland"], "TRUE")
            self.assertIn("Resort", json.loads(archive.read(root + "assets/dialogue.json")))
            self.assertEqual(npc["Appearance"], [
                {"Id": "winter", "Season": "winter", "Portrait": f"Portraits/{npc_id}_winter", "Sprite": f"Characters/{npc_id}_winter"},
                {"Id": "beach", "IsIslandAttire": True, "Sprite": f"Characters/{npc_id}_beach"},
            ])
            loads = {patch["Target"]: patch["FromFile"] for patch in changes if patch["Action"] == "Load"}
            self.assertEqual(len(loads), sum(patch["Action"] == "Load" for patch in changes))
            for variant, sheets in appearances.items():
                appearance = next(entry for entry in npc["Appearance"] if entry["Id"] == variant)
                for kind, path in sheets.items():
                    filename = f"assets/appearances/{variant}/{kind}s.png"
                    self.assertEqual(loads[appearance[kind.title()]], filename)
                    self.assertEqual(archive.read(root + filename), path.read_bytes())
            issues = json.loads(archive.read(root + "validation.json"))
            self.assertTrue(any(issue["field"] == "appearances.beach" and "resort opens" in issue["message"] for issue in issues))
            project = json.loads(archive.read(root + "project.json"))
            self.assertEqual(project["character"], self.data)
            self.assertEqual(project["artwork"], {
                "portrait": "assets/portraits.png", "sprite": "assets/sprites.png",
                "variants": {
                    "winter": {"portrait": "assets/appearances/winter/portraits.png", "sprite": "assets/appearances/winter/sprites.png"},
                    "beach": {"sprite": "assets/appearances/beach/sprites.png"},
                },
            })
            extracted = Path(self.temporary.name) / "extracted"
            archive.extractall(extracted)
        project_file = extracted / "[CP] Mira" / "project.json"
        reopened = load_project(project_file)
        self.assertEqual(resolve_artwork(reopened, project_file, "portrait").read_bytes(), self.portrait.read_bytes())
        self.assertEqual(resolve_artwork(reopened, project_file, "portrait", variant="winter").read_bytes(), winter_portrait.read_bytes())
        self.assertEqual(resolve_artwork(reopened, project_file, "sprite", variant="beach").read_bytes(), beach_sprite.read_bytes())
        self.assertIsNone(resolve_artwork(reopened, project_file, "portrait", variant="beach"))

    def test_partial_seasonal_sheets_fall_back_to_default_artwork(self):
        appearances = {
            "spring": {"portrait": self.portrait},
            "summer": {"sprite": self.sprite},
            "fall": {"portrait": None, "sprite": self.sprite},
        }
        with zipfile.ZipFile(io.BytesIO(build_mod_archive(self.data, self.portrait, self.sprite, appearances=appearances))) as archive:
            content = json.loads(archive.read("[CP] Mira/content.json"))
            npc = next(iter(next(patch for patch in content["Changes"] if patch["Target"] == "Data/Characters")["Entries"].values()))
            for appearance in npc["Appearance"]:
                self.assertEqual(appearance["Id"], appearance["Season"])
                self.assertNotIn("IsIslandAttire", appearance)
            self.assertNotIn("Sprite", npc["Appearance"][0])
            self.assertNotIn("Portrait", npc["Appearance"][1])
            self.assertNotIn("Portrait", npc["Appearance"][2])
            self.assertNotIn("[CP] Mira/assets/appearances/spring/sprites.png", archive.namelist())

    def test_empty_appearance_sets_preserve_default_archive_data(self):
        def contents(appearances):
            blob = build_mod_archive(self.data, self.portrait, self.sprite, appearances=appearances)
            with zipfile.ZipFile(io.BytesIO(blob)) as archive:
                return {name: archive.read(name) for name in archive.namelist()}
        default = contents(None)
        for appearances in ({}, {"spring": None, "summer": {}, "winter": {"portrait": None, "sprite": None}}):
            with self.subTest(appearances=appearances):
                self.assertEqual(contents(appearances), default)

    def test_alternate_sheets_do_not_replace_required_default_sheets(self):
        appearances = {"winter": {"portrait": self.portrait, "sprite": self.sprite}}
        with self.assertRaises(ExportValidationError) as raised:
            build_mod_archive(self.data, appearances=appearances)
        self.assertEqual({issue["field"] for issue in raised.exception.issues if issue["level"] == "error"}, {"portrait", "sprite"})

    def test_appearance_validation_identifies_the_affected_sheet(self):
        invalid = Path(self.temporary.name) / "invalid.png"
        for kind, size in (("portrait", (64, 64)), ("sprite", (64, 96))):
            Image.new("RGBA", size).save(invalid)
            with self.subTest(kind=kind):
                appearances = {"winter": {kind: invalid}}
                with self.assertRaises(ExportValidationError) as raised:
                    build_mod_archive(self.data, self.portrait, self.sprite, appearances=appearances)
                self.assertEqual({issue["field"] for issue in raised.exception.issues if issue["level"] == "error"}, {f"appearances.winter.{kind}"})
        invalid.write_bytes(b"not an image")
        issues = validate_character(self.data, self.portrait, self.sprite, appearances={"beach": {"portrait": invalid}})
        self.assertTrue(any(issue["field"] == "appearances.beach.portrait" and issue["level"] == "error" for issue in issues))

    def test_appearance_sprite_requires_romance_frames_too(self):
        self.data["romanceable"] = True
        full_sprite = Path(self.temporary.name) / "full-sprite.png"
        Image.new("RGBA", (64, 416)).save(full_sprite)
        with self.assertRaises(ExportValidationError) as raised:
            build_mod_archive(self.data, self.portrait, full_sprite, appearances={"winter": {"sprite": self.sprite}})
        self.assertTrue(any(issue["field"] == "appearances.winter.sprite" and "416" in issue["message"] for issue in raised.exception.issues))

    def test_dialogue_portrait_indices_must_exist_in_each_appearance(self):
        tall_portrait = Path(self.temporary.name) / "tall-portrait.png"
        Image.new("RGBA", (128, 320)).save(tall_portrait)
        self.data["dialogues"][0]["text"] = "Hello.$9"
        issues = validate_character(self.data, tall_portrait, self.sprite, appearances={"winter": {"portrait": self.portrait}})
        errors = [issue for issue in issues if issue["level"] == "error"]
        self.assertEqual([issue["field"] for issue in errors], ["appearances.winter.portrait"])
        self.assertIn("Portrait $9", errors[0]["message"])
        self.assertIn("dialogue 1", errors[0]["message"])

    def test_malformed_appearances_block_export_without_creating_unsafe_paths(self):
        for appearances in (
            [], "winter", {"../outside": {"portrait": self.portrait}},
            {"winter": "winter.png"}, {"winter": {"other": self.portrait}},
            {"winter": {"portrait": []}}, {"winter": {"portrait": ""}},
        ):
            with self.subTest(appearances=appearances):
                with self.assertRaises(ExportValidationError) as raised:
                    build_mod_archive(self.data, self.portrait, self.sprite, appearances=appearances)
                self.assertTrue(any(issue["field"].startswith("appearances") and issue["level"] == "error" for issue in raised.exception.issues))

    def test_only_adult_characters_can_be_exported(self):
        Image.new("RGBA", (64, 416)).save(self.sprite)
        for romanceable in (True, False):
            for age in ("teen", "child", "unknown", "", None, True):
                with self.subTest(age=age, romanceable=romanceable):
                    data = {**self.data, "age": age, "romanceable": romanceable}
                    original = copy.deepcopy(data)
                    with self.assertRaisesRegex(ExportValidationError, "adult love-interest") as raised:
                        build_mod_archive(data, self.portrait, self.sprite)
                    self.assertEqual(
                        {issue["field"] for issue in raised.exception.issues if issue["level"] == "error"},
                        {"age"},
                    )
                    self.assertEqual(data, original)

    def test_missing_age_defaults_to_adult_without_mutating_project(self):
        del self.data["age"]
        blob = build_mod_archive(self.data, self.portrait, self.sprite)
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            content = json.loads(archive.read("[CP] Mira/content.json"))
            patch = next(patch for patch in content["Changes"] if patch["Target"] == "Data/Characters")
            self.assertEqual(next(iter(patch["Entries"].values()))["Age"], "Adult")
        self.assertNotIn("age", self.data)

    def test_corrupt_or_single_portrait_image_is_rejected(self):
        self.portrait.write_bytes(b"not an image")
        self.assertTrue(any(issue["field"] == "portrait" for issue in self.errors()))
        Image.new("RGB", (64, 64)).save(self.portrait)
        self.assertTrue(any("64×64" in issue["message"] for issue in self.errors()))

    def test_romance_requires_frames_and_warns_about_unimplemented_content(self):
        self.data["romanceable"] = True
        self.assertTrue(any("416" in issue["message"] for issue in self.errors()))
        Image.new("RGBA", (64, 416)).save(self.sprite)
        self.assertFalse(self.errors())
        issues = validate_character(self.data, self.portrait, self.sprite)
        self.assertTrue(any(issue["field"] == "romanceable" and "default spouse room" in issue["message"] for issue in issues))
        with zipfile.ZipFile(io.BytesIO(build_mod_archive(self.data, self.portrait, self.sprite))) as archive:
            content = json.loads(archive.read("[CP] Mira/content.json"))
            self.assertTrue(any(patch["Target"] == "Data/EngagementDialogue" for patch in content["Changes"]))

    def test_invalid_time_coordinate_and_direction_block_export(self):
        for field, value in [("time", "09:75"), ("time", "09:05"), ("time", "27:00"),
                             ("x", -1), ("x", 1.5), ("y", None), ("facing", 4), ("location", "Town/900 Beach 1 2")]:
            with self.subTest(field=field, value=value):
                invalid = copy.deepcopy(self.data)
                invalid["schedule"][0][field] = value
                self.assertTrue(any(issue["field"] == "schedule.0" for issue in self.errors(invalid)))
                with self.assertRaises(ExportValidationError):
                    build_mod_archive(invalid, self.portrait, self.sprite)

    def test_duplicate_times_and_dialogues_are_reported(self):
        self.data["schedule"][1]["time"] = "09:00"
        self.data["dialogues"].append(dict(self.data["dialogues"][0]))
        errors = self.errors()
        self.assertTrue(any("duplicate times" in issue["message"] for issue in errors))
        self.assertTrue(any("repeated" in issue["message"] for issue in errors))

    def test_unknown_gifts_are_not_silently_written_as_game_ids(self):
        self.data["gifts"]["love"] = ["imaginary cupcake"]
        self.assertTrue(any("Unknown gift" in issue["message"] for issue in self.errors()))
        self.data["gifts"]["love"] = ["id:Creator.Cupcake", "tag:category_fish", "-5", "(O)66"]
        self.assertFalse(self.errors())
        self.data["gifts"]["hate"].append("Amethyst")
        self.assertTrue(any("more than one taste" in issue["message"] for issue in self.errors()))

    def test_internal_name_cannot_create_unsafe_zip_paths(self):
        self.data["internal_name"] = "../../outside"
        with self.assertRaises(ExportValidationError):
            build_mod_archive(self.data, self.portrait, self.sprite)

    def test_custom_portrait_index_must_exist_in_sheet(self):
        self.data["dialogues"][0]["text"] = "Hello.$9"
        self.assertTrue(any("Portrait $9" in issue["message"] for issue in self.errors()))

    def test_oversized_portrait_indices_return_validation_errors_without_crashing(self):
        self.data["dialogues"][0]["text"] = "Hello.$" + "9" * 6000
        errors = self.errors()
        self.assertTrue(any("outside your 6-frame" in issue["message"] for issue in errors))
        self.assertTrue(all(len(issue["message"]) < 500 for issue in errors))
        with self.assertRaises(ExportValidationError):
            build_mod_archive(self.data, self.portrait, self.sprite)
        self.data["dialogues"][0]["text"] = "Hello.$" + "0" * 6000 + "1"
        self.assertFalse(self.errors())

    def test_malformed_nested_data_returns_actionable_issues(self):
        for field, value in [("dialogues", None), ("dialogues", [None]), ("schedule", None),
                             ("schedule", [None]), ("gifts", None), ("gifts", {"love": [None]})]:
            with self.subTest(field=field, value=value):
                invalid = copy.deepcopy(self.data)
                invalid[field] = value
                self.assertTrue(self.errors(invalid))

    def test_unserializable_author_notes_block_export_without_crashing(self):
        cyclic = []
        cyclic.append(cyclic)
        for notes in (b"bytes", {"not", "json"}, float("nan"), float("inf"), "\ud800", cyclic):
            with self.subTest(note_type=type(notes).__name__):
                invalid = {**self.data, "events": notes}
                errors = self.errors(invalid)
                self.assertTrue(any(issue["field"] == "project" and "JSON" in issue["message"] for issue in errors))
                with self.assertRaises(ExportValidationError):
                    build_mod_archive(invalid, self.portrait, self.sprite)

    def test_unicode_authoring_content_survives_archive_round_trip(self):
        self.data["name"] = "미라 🌻"
        self.data["bio"] = "春の花とカフェを愛する村人。"
        self.data["events"][0]["description"] = "Une rencontre au bord de l’eau."
        blob = build_mod_archive(self.data, self.portrait, self.sprite)
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            project = json.loads(archive.read("[CP] Mira/project.json"))
            self.assertEqual(project["character"], self.data)
            self.assertIn(self.data["name"], archive.read("[CP] Mira/README.txt").decode("utf-8"))

    def test_stable_project_id_produces_stable_mod_identity(self):
        def manifest(data):
            with zipfile.ZipFile(io.BytesIO(build_mod_archive(data, self.portrait, self.sprite))) as archive:
                return json.loads(archive.read("[CP] Mira/manifest.json"))
        first = manifest(self.data)
        self.data["name"] = "Mira's new display name"
        self.assertEqual(first["UniqueID"], manifest(self.data)["UniqueID"])
        self.data["id"] = "another-project"
        self.assertNotEqual(first["UniqueID"], manifest(self.data)["UniqueID"])


class Track2ExportValidationAndStorageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.portrait = self.root / "portraits.png"
        self.sprite = self.root / "sprites.png"
        Image.new("RGBA", (128, 192), (180, 90, 120, 255)).save(self.portrait)
        Image.new("RGBA", (64, 480), (90, 180, 120, 255)).save(self.sprite)
        self.tea_png = self.root / "custom_items" / "frost_tea.png"
        self.charm_png = self.root / "custom_items" / "lantern_charm.png"
        self.tea_png.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (16, 16), (90, 190, 175, 255)).save(self.tea_png)
        Image.new("RGBA", (16, 16), (235, 195, 90, 255)).save(self.charm_png)

        from meetcute_core.routine import (
            ActiveFestivalEntry,
            FestivalSpot,
            FestivalYearPlan,
            RoutinePack,
            ScheduleRule,
            ScheduleStop,
            SpecialDaysPlan,
            serialize_routine,
        )

        self.rpack = RoutinePack(
            rules=(
                ScheduleRule(
                    id="r-spring",
                    name="Spring daily",
                    trigger_kind="season",
                    season="spring",
                    stops=(
                        ScheduleStop(id="s1", time=800, location="Town", x=32, y=62, facing="down"),
                        ScheduleStop(id="s2", time=1800, stop_kind="bed", location="bed"),
                    ),
                ),
            ),
            festivals={
                "spring24": ActiveFestivalEntry(
                    festival_id="spring24",
                    attends=True,
                    year1=FestivalYearPlan(setup=FestivalSpot(x=15, y=25, facing="down"), dialogue="Lovely dance!$h"),
                ),
            },
            special_days=SpecialDaysPlan(
                flower_dance_can_dance=None,
                winter_star_participant="auto",
                can_visit_island="TRUE",
                resort_dialogues={"Resort": "My custom island line!$h", "Resort_Bar": "Cold cider by the sea."},
            ),
        )
        self.data = {
            "id": "maren-track2",
            "name": "Maren",
            "internal_name": "Maren",
            "tagline": "Botanist and lantern-maker",
            "pronouns": "she/her",
            "gender": "Female",
            "age": "adult",
            "season": "fall",
            "day": 8,
            "romanceable": True,
            "manners": "polite",
            "social_anxiety": "neutral",
            "optimism": "positive",
            "home_map": "Town",
            "home_x": 32,
            "home_y": 62,
            "dialogues": [
                {"id": "d1", "trigger": "Introduction", "text": "Hello, @! I'm Maren.$h"},
                {"id": "d2", "trigger": "Mon", "text": "Fresh mint by the river."},
            ],
            "schedule": [
                {"id": "st1", "time": "08:00", "location": "Town", "x": 32, "y": 62, "facing": "down", "activity": ""},
            ],
            "routine": serialize_routine(self.rpack),
            "gifts": {
                "love": ["(O)421", "(O){{ModId}}_lantern_charm"],
                "like": ["(O)395"],
                "dislike": ["(O)330"],
                "hate": ["(O)168"],
            },
            "events": [],
            "relationships": [
                {"id": "rel-leah", "name": "Leah", "relation": "Friend", "game_relation": "", "export_to_game": True},
                {"id": "rel-alder", "name": "Elliott", "relation": "Colleague", "game_relation": "colleague", "export_to_game": True},
                {"id": "rel-farmer", "name": "Lantern Arc", "relation": "Farmer bond", "export_to_game": False, "story": {"stage": "outline", "target": "farmer"}},
            ],
            "movies": {
                "version": 1,
                "invite_dialogue": "Let's go to the theater, @!$h",
                "spouse_invite_dialogue": "Date night at the movies!$l",
                "reject_movie_dialogue": "Not that film today, @.$s",
                "reactions": [
                    {"id": "rx-fb", "tag": "love", "response": "like", "special_responses": {"after_movie": {"text": "Loved it!$h", "script": "", "response_point": ""}}},
                    {"id": "rx-myst", "tag": "fall_movie_0", "response": "love", "special_responses": {"during_movie": {"text": "Great lighting!", "script": "/emote $npc 20", "response_point": "mysterium_shadow"}}},
                    {"id": "rx-rej", "tag": "summer_movie_0", "response": "reject"},
                ],
                "concessions": {"loved": ["Jasmine Tea"], "liked": ["Gourmet"], "disliked": ["Joja"]},
            },
            "custom_items": [
                {
                    "id": "ci-tea",
                    "slug": "frost_tea",
                    "display_name": "Herbal Frost Tea",
                    "description": "Winter mint tea.",
                    "category": -7,
                    "item_type": "Cooking",
                    "price": 180,
                    "edibility": 24,
                    "is_drink": True,
                    "sprite_ref": "custom_items/frost_tea.png",
                    "placeholder": False,
                    "gift_taste": "love",
                },
                {
                    "id": "ci-charm",
                    "slug": "lantern_charm",
                    "display_name": "Lantern Charm",
                    "description": "Warm brass lantern charm.",
                    "category": -26,
                    "item_type": "Crafting",
                    "price": 240,
                    "edibility": -300,
                    "is_drink": False,
                    "sprite_ref": "custom_items/lantern_charm.png",
                    "placeholder": False,
                    "gift_taste": "",
                },
            ],
            "custom_recipes": [
                {
                    "id": "cr-tea",
                    "item_id": "ci-tea",
                    "recipe_kind": "cooking",
                    "display_name": "Herbal Frost Tea",
                    "ingredients": [["815", 1], ["418", 1]],
                    "yield_count": 1,
                    "unlock_mode": "mail",
                },
                {
                    "id": "cr-charm",
                    "item_id": "ci-charm",
                    "recipe_kind": "crafting",
                    "display_name": "Lantern Charm",
                    "ingredients": [["335", 1], ["338", 2]],
                    "yield_count": 1,
                    "unlock_mode": "mail",
                    "station": "Home",
                },
            ],
            "mail": [
                {
                    "id": "m-tea",
                    "slug": "tea_recipe",
                    "title": "Maren's Tea Recipe",
                    "body": "Dear {Farmer},\n\nTry this tea!\n\n-Maren",
                    "background": 1,
                    "text_color": "white",
                    "attachment": {"kind": "cooking_recipe", "recipe_name": "Herbal Frost Tea"},
                    "trigger": {"kind": "hearts", "hearts": 2, "send_same_day": False},
                    "enabled": True,
                },
                {
                    "id": "m-charm",
                    "slug": "charm_recipe",
                    "title": "Lantern Charm Blueprint",
                    "body": "Dear {Farmer},\n\nCraft one anytime!\n\n-Maren",
                    "background": 0,
                    "text_color": "black",
                    "attachment": {"kind": "crafting_recipe", "recipe_name": "Lantern Charm"},
                    "trigger": {"kind": "hearts", "hearts": 4, "send_same_day": True},
                    "enabled": True,
                },
                {
                    "id": "m-quest",
                    "slug": "tea_favor",
                    "title": "A Warm Cup",
                    "body": "Could you bring a cup of tea, {Farmer}?",
                    "background": 2,
                    "text_color": "white",
                    "attachment": {"kind": "quest", "quest_id": "q-tea"},
                    "trigger": {"kind": "hearts", "hearts": 6, "send_same_day": False},
                    "enabled": True,
                },
            ],
            "quests": [
                {
                    "id": "q-tea",
                    "slug": "warm_cup",
                    "quest_type": "ItemDelivery",
                    "title": "A Warm Cup",
                    "description": "Bring Maren Herbal Frost Tea.",
                    "objective": "Bring Maren 1 Herbal Frost Tea.",
                    "target_npc": "$npc",
                    "target_item_id": "custom:frost_tea",
                    "count": 1,
                    "reaction_text": "Warm and fragrant! Thank you, @.$h",
                    "money_reward": 300,
                    "can_be_cancelled": True,
                    "start_mode": "mail",
                    "enabled": True,
                },
            ],
        }

    def test_full_track2_export_fixes_all_base_bugs_and_stamps_log_names(self):
        from meetcute_core.anchors import extract_log_name_anchor, parse_studio_anchor
        from meetcute_core.smapi_log_parser import parse_smapi_log_for_mod

        beach_sprite = self.root / "beach.png"
        Image.new("RGBA", (64, 128), (220, 170, 90, 255)).save(beach_sprite)

        issues = validate_character(
            self.data, self.portrait, self.sprite,
            appearances={"beach": {"sprite": beach_sprite}},
            project_root=self.root,
        )
        self.assertEqual([i for i in issues if i["level"] == "error"], [])
        # Exported social links MUST NOT trigger stale "Relationship notes stay in the project" warnings
        stale_rel_warnings = [
            i for i in issues
            if i["level"] == "warning" and i["field"] in ("relationships.0", "relationships.1")
            and "Relationship notes stay in the project" in i["message"]
        ]
        self.assertEqual(stale_rel_warnings, [])
        # Non-exported farmer arc retains its helpful warning
        self.assertTrue(any(i["field"] == "relationships.2" and i["level"] == "warning" for i in issues))

        blob = build_mod_archive(
            self.data, self.portrait, self.sprite,
            appearances={"beach": {"sprite": beach_sprite}},
            project_root=self.root,
        )
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            prefix = "[CP] Maren/"
            manifest = json.loads(zf.read(prefix + "manifest.json"))
            content = json.loads(zf.read(prefix + "content.json"))
            dialogue = json.loads(zf.read(prefix + "assets/dialogue.json"))
            readme = zf.read(prefix + "README.txt").decode("utf-8")
            changes = content["Changes"]

            # 1. FriendsAndFamily exported & FlowerDanceCanDance/WinterStarParticipant omitted (auto)
            char_patch = next(p for p in changes if p["Target"] == "Data/Characters")
            npc_id, npc = next(iter(char_patch["Entries"].items()))
            self.assertEqual(npc["FriendsAndFamily"], {"Leah": "", "Elliott": "colleague"})
            self.assertNotIn("FlowerDanceCanDance", npc)
            self.assertNotIn("WinterStarParticipant", npc)

            # 2. Custom items atlas (32x16 RGBA) + Data/Objects + Cooking/Crafting + NPCGiftTastes override
            with Image.open(io.BytesIO(zf.read(prefix + "assets/objects.png"))) as atlas:
                self.assertEqual(atlas.size, (32, 16))
                self.assertEqual(atlas.mode, "RGBA")
            obj_patch = next(p for p in changes if p["Target"] == "Data/Objects")
            self.assertIn("{{ModId}}_frost_tea", obj_patch["Entries"])
            self.assertIn("{{ModId}}_lantern_charm", obj_patch["Entries"])
            gift_entry = next(p for p in changes if p["Target"] == "Data/NPCGiftTastes")["Entries"][npc_id]
            love_ids = gift_entry.split("/")[1].split()
            self.assertIn("{{ModId}}_frost_tea", love_ids)
            self.assertIn("{{ModId}}_lantern_charm", love_ids)

            # 3. Movies & Concessions
            movie_patch = next(p for p in changes if p["Target"] == "Data/MoviesReactions")
            self.assertEqual(movie_patch["Entries"][npc_id]["NPCName"], npc_id)
            tags = [r["Tag"] for r in movie_patch["Entries"][npc_id]["Reactions"]]
            self.assertLess(tags.index("fall_movie_0"), tags.index("love"))
            conc_patch = next(p for p in changes if p["Target"] == "Data/ConcessionTastes")
            self.assertEqual(conc_patch["Entries"][npc_id]["Name"], npc_id)
            strings_patch = next(p for p in changes if p["Target"] == "Strings/Characters")
            self.assertIn(f"MovieInvite_Spouse_{npc_id}", strings_patch["Entries"])

            # 4. Mail, Quests & TriggerActions
            mail_patch = next(p for p in changes if p["Target"] == "Data/mail")
            self.assertIn("%item cookingRecipe Herbal Frost Tea %%", mail_patch["Entries"]["{{ModId}}_mail_tea_recipe"])
            self.assertIn("%item craftingRecipe Lantern_Charm %%", mail_patch["Entries"]["{{ModId}}_mail_charm_recipe"])
            self.assertIn("%item quest {{ModId}}_quest_warm_cup %%", mail_patch["Entries"]["{{ModId}}_mail_tea_favor"])
            quest_patch = next(p for p in changes if p["Target"] == "Data/Quests")
            self.assertEqual(len(quest_patch["Entries"]["{{ModId}}_quest_warm_cup"].split("/")), 10)
            trig_patch = next(p for p in changes if p["Target"] == "Data/TriggerActions")
            for tk, tv in trig_patch["Entries"].items():
                self.assertEqual(tv["Id"], tk)
            self.assertEqual(trig_patch["Entries"]["{{ModId}}_trigger_mail_charm_recipe"]["Trigger"], "DayStarted")
            self.assertTrue(trig_patch["Entries"]["{{ModId}}_trigger_mail_charm_recipe"]["Action"].endswith(" Now"))

            # 5. Resort dialogue merge preserves authored Resort + Resort_Bar (never shadowed by RESORT_GREETING)
            self.assertEqual(dialogue["Resort"], "My custom island line!$h")
            self.assertEqual(dialogue["Resort_Bar"], "Cold cider by the sea.")

            # 6. Dynamic README reports actual authored festivals & Track 2 features
            self.assertNotIn("Festival participation is disabled.", readme)
            self.assertIn("Flower Dance", readme)
            self.assertIn("Movies & concessions", readme)
            self.assertIn("Mailbox & quests", readme)
            self.assertIn("Custom signature items", readme)
            self.assertIn("FriendsAndFamily", readme)

            # 7. Every patch carries a valid [MEETC#TE:<anchor>] LogName round-tripping through smapi_log_parser
            for patch in changes:
                log_name = patch.get("LogName", "")
                anchor = extract_log_name_anchor(log_name)
                self.assertIsNotNone(anchor, patch)
                self.assertIsNotNone(parse_studio_anchor(anchor), anchor)
            sample_patch = mail_patch
            sim_log = f'[12:00:00 ERROR Content Patcher] Can\'t apply data patch "{sample_patch["LogName"]}" to Data/mail: test.'
            diags = parse_smapi_log_for_mod(sim_log, mod_id=manifest["UniqueID"], npc_internal_name="Maren", npc_id=npc_id)
            self.assertEqual(len(diags), 1)
            self.assertEqual(diags[0].studio_anchor, "mail:")

    def test_explicit_flower_dance_and_winter_star_flags_remain_honored(self):
        explicit = copy.deepcopy(self.data)
        explicit["routine"]["special_days"]["flower_dance_can_dance"] = False
        explicit["routine"]["special_days"]["winter_star_participant"] = "FALSE"
        blob = build_mod_archive(explicit, self.portrait, self.sprite, project_root=self.root)
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            changes = json.loads(zf.read("[CP] Maren/content.json"))["Changes"]
            npc = next(iter(next(p for p in changes if p["Target"] == "Data/Characters")["Entries"].values()))
            self.assertIs(npc["FlowerDanceCanDance"], False)
            self.assertEqual(npc["WinterStarParticipant"], "FALSE")

        explicit["routine"]["special_days"]["flower_dance_can_dance"] = True
        explicit["routine"]["special_days"]["winter_star_participant"] = "TRUE"
        blob2 = build_mod_archive(explicit, self.portrait, self.sprite, project_root=self.root)
        with zipfile.ZipFile(io.BytesIO(blob2)) as zf:
            changes2 = json.loads(zf.read("[CP] Maren/content.json"))["Changes"]
            npc2 = next(iter(next(p for p in changes2 if p["Target"] == "Data/Characters")["Entries"].values()))
            self.assertIs(npc2["FlowerDanceCanDance"], True)
            self.assertEqual(npc2["WinterStarParticipant"], "TRUE")

    def test_validate_draft_accepts_v2_routine_and_all_track2_keys_and_projects_copy_custom_items(self):
        from meetcute_core.projects import ProjectError, copy_project, save_project
        from meetcute_core.validation import DraftValidationError, validate_draft

        # Base bug fixed: validate_draft no longer raises {"routine": "This field is not editable."}
        cleaned = validate_draft(self.data)
        for key in ("routine", "movies", "mail", "quests", "custom_items", "custom_recipes", "relationships"):
            self.assertIn(key, cleaned)

        # Invalid game_relation type is caught by validate_draft
        bad_rel = copy.deepcopy(self.data)
        bad_rel["relationships"][0]["export_to_game"] = "yes"
        with self.assertRaises(DraftValidationError) as raised:
            validate_draft(bad_rel)
        self.assertIn("relationships.0.export_to_game", raised.exception.errors)

        # projects.py saves & atomically copies custom_items/*.png while blocking path traversal
        doc = {"format": "meetcute-project", "version": 1, "character": copy.deepcopy(self.data), "artwork": {"portrait": None, "sprite": None}}
        src_file = save_project(doc, self.root / "character.json")
        dst_dir = self.root / "copied_proj"
        dst_file = copy_project(load_project(src_file), src_file, dst_dir / "character.json")
        self.assertTrue((dst_dir / "custom_items" / "frost_tea.png").is_file())
        self.assertEqual((dst_dir / "custom_items" / "frost_tea.png").read_bytes(), self.tea_png.read_bytes())
        self.assertEqual(load_project(dst_file)["character"]["custom_items"][0]["slug"], "frost_tea")

        bad_doc = copy.deepcopy(doc)
        bad_doc["character"]["custom_items"][0]["sprite_ref"] = "../outside.png"
        with self.assertRaises(ProjectError):
            save_project(bad_doc, self.root / "bad_proj" / "character.json")

    def test_custom_item_gift_reaction_tokens_export_via_editdata_and_pass_verifier(self):
        from meetcute_core.anchors import extract_log_name_anchor
        from meetcute_core.story import exported_mod_id
        from scripts.verify_full_mod_export import verify_mod_archive

        data = copy.deepcopy(self.data)
        mod_id = exported_mod_id(data)
        data["dialogues"].extend([
            {
                "id": "d-gift-token",
                "trigger": "AcceptGift_(O){{ModId}}_frost_tea",
                "text": "Fresh Herbal Frost Tea?! You remembered my favorite blend!$l",
            },
            {
                "id": "d-gift-resolved",
                "trigger": f"AcceptGift_(O){mod_id}_lantern_charm",
                "text": "A Lantern Charm! I'll hang it right beside my desk.$h",
            },
            {
                "id": "d-bday-token",
                "trigger": "AcceptBirthdayGift_(O){{ModId}}_frost_tea",
                "text": "Birthday frost tea! Best morning of the year!$l",
                "alternatives": ["Another year, another steaming cup of frost tea!$h"],
            },
        ])
        issues = validate_character(data, self.portrait, self.sprite, project_root=self.root)
        self.assertEqual([i for i in issues if i["level"] == "error"], [])

        # Arbitrary CP tokens in dialogue keys remain rejected
        bad_token = copy.deepcopy(data)
        bad_token["dialogues"].append({"id": "d-evil", "trigger": "Mon_{{Evil}}", "text": "Nope"})
        bad_errors = [i for i in validate_character(bad_token, self.portrait, self.sprite, project_root=self.root) if i["level"] == "error"]
        self.assertTrue(any(i["field"].startswith("dialogues.") for i in bad_errors))

        # Duplicate token vs concrete resolved key is caught
        dup_token = copy.deepcopy(data)
        dup_token["dialogues"].append({
            "id": "d-dup",
            "trigger": f"AcceptGift_(O){mod_id}_frost_tea",
            "text": "Duplicate resolved trigger",
        })
        dup_errors = [i for i in validate_character(dup_token, self.portrait, self.sprite, project_root=self.root) if i["level"] == "error"]
        self.assertTrue(any("repeated" in i["message"] for i in dup_errors))

        blob = build_mod_archive(data, self.portrait, self.sprite, project_root=self.root)
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            content = json.loads(zf.read("[CP] Maren/content.json"))
            dialogue_json = json.loads(zf.read("[CP] Maren/assets/dialogue.json"))
            changes = content["Changes"]
            npc_id = next(iter(next(p for p in changes if p["Target"] == "Data/Characters")["Entries"]))

            # Load JSON must NEVER contain un-substituted {{ModId}} keys
            self.assertFalse(any("{{" in k for k in dialogue_json))
            self.assertIn(f"AcceptGift_(O){mod_id}_lantern_charm", dialogue_json)

            # {{ModId}} gift reactions are emitted via EditData in content.json with dialogue:gift LogName
            gift_edits = [
                p for p in changes
                if p.get("Action") == "EditData"
                and p.get("Target") == f"Characters/Dialogue/{npc_id}"
                and isinstance(p.get("Entries"), dict)
                and "AcceptGift_(O){{ModId}}_frost_tea" in p["Entries"]
            ]
            self.assertEqual(len(gift_edits), 1)
            self.assertEqual(extract_log_name_anchor(gift_edits[0]["LogName"]), "dialogue:gift")
            self.assertIn("AcceptBirthdayGift_(O){{ModId}}_frost_tea", gift_edits[0]["Entries"])

        report = verify_mod_archive(blob, game_root=None)
        self.assertTrue(report.passed, report)
        self.assertEqual(report.total_errors, 0)
        self.assertEqual(report.total_warnings, 0)

    def test_patio_dialogue_routes_to_marriage_dialogue_with_load_before_editdata(self):
        from scripts.verify_full_mod_export import verify_mod_archive

        # Case A: patio_dialogue in routine.special_days WITHOUT life.spouse_dialogue
        data_a = copy.deepcopy(self.data)
        data_a["routine"]["special_days"]["patio_dialogue"] = "Morning breeze on the patio feels wonderful, @.$h"
        blob_a = build_mod_archive(data_a, self.portrait, self.sprite, project_root=self.root)
        with zipfile.ZipFile(io.BytesIO(blob_a)) as zf:
            content = json.loads(zf.read("[CP] Maren/content.json"))
            dialogue_json = json.loads(zf.read("[CP] Maren/assets/dialogue.json"))
            changes = content["Changes"]
            npc_id = next(iter(next(p for p in changes if p["Target"] == "Data/Characters")["Entries"]))
            marriage_target = f"Characters/Dialogue/MarriageDialogue{npc_id}"

            self.assertFalse(any(k.startswith("patio_") for k in dialogue_json))
            reg_edits = [
                p for p in changes
                if p.get("Action") == "EditData" and p.get("Target") == f"Characters/Dialogue/{npc_id}"
            ]
            self.assertFalse(any(k.startswith("patio_") for p in reg_edits for k in (p.get("Entries") or {})))

            load_indices = [i for i, p in enumerate(changes) if p.get("Action") == "Load" and p.get("Target") == marriage_target]
            edit_indices = [i for i, p in enumerate(changes) if p.get("Action") == "EditData" and p.get("Target") == marriage_target]
            self.assertEqual(len(load_indices), 1)
            self.assertGreaterEqual(len(edit_indices), 1)
            self.assertLess(load_indices[0], edit_indices[0])
            self.assertIn("[CP] Maren/assets/marriage-dialogue.json", zf.namelist())
            patio_entries = {k: v for i in edit_indices for k, v in changes[i]["Entries"].items()}
            self.assertEqual(patio_entries[f"patio_{npc_id}"], "Morning breeze on the patio feels wonderful, @.$h")

        report_a = verify_mod_archive(blob_a, game_root=None)
        self.assertTrue(report_a.passed, report_a)

        # Case B: patio_dialogue WITH enabled life.spouse_dialogue keeps single Load before ALL EditData
        from meetcute_core.life import new_life_record, normalize_life

        data_b = copy.deepcopy(data_a)
        life = normalize_life()
        sp_line = new_life_record("spouse_dialogue", data_b)
        sp_line.update(enabled=True, name="Morning tea", moment="morning", text="Fresh mint tea on the stove, @.$l")
        life["spouse_dialogue"].append(sp_line)
        data_b["life"] = life
        blob_b = build_mod_archive(data_b, self.portrait, self.sprite, project_root=self.root)
        with zipfile.ZipFile(io.BytesIO(blob_b)) as zf:
            changes_b = json.loads(zf.read("[CP] Maren/content.json"))["Changes"]
            npc_id = next(iter(next(p for p in changes_b if p["Target"] == "Data/Characters")["Entries"]))
            marriage_target = f"Characters/Dialogue/MarriageDialogue{npc_id}"
            load_indices_b = [i for i, p in enumerate(changes_b) if p.get("Action") == "Load" and p.get("Target") == marriage_target]
            edit_indices_b = [i for i, p in enumerate(changes_b) if p.get("Action") == "EditData" and p.get("Target") == marriage_target]
            self.assertEqual(len(load_indices_b), 1)
            self.assertGreaterEqual(len(edit_indices_b), 2)
            self.assertLess(load_indices_b[0], min(edit_indices_b))

        report_b = verify_mod_archive(blob_b, game_root=None)
        self.assertTrue(report_b.passed, report_b)

        # Case C: direct patio_Maren in dialogues[] routes cleanly to MarriageDialogue{npc_id}
        data_c = copy.deepcopy(self.data)
        data_c["dialogues"].append({"id": "d-patio", "trigger": "patio_Maren", "text": "Direct patio line.$h"})
        blob_c = build_mod_archive(data_c, self.portrait, self.sprite, project_root=self.root)
        with zipfile.ZipFile(io.BytesIO(blob_c)) as zf:
            dialogue_c = json.loads(zf.read("[CP] Maren/assets/dialogue.json"))
            self.assertFalse(any(k.startswith("patio_") for k in dialogue_c))
            changes_c = json.loads(zf.read("[CP] Maren/content.json"))["Changes"]
            npc_id = next(iter(next(p for p in changes_c if p["Target"] == "Data/Characters")["Entries"]))
            m_edits = [
                p for p in changes_c
                if p.get("Action") == "EditData" and p.get("Target") == f"Characters/Dialogue/MarriageDialogue{npc_id}"
            ]
            self.assertTrue(any(p["Entries"].get(f"patio_{npc_id}") == "Direct patio line.$h" for p in m_edits))
        report_c = verify_mod_archive(blob_c, game_root=None)
        self.assertTrue(report_c.passed, report_c)

    def test_heart_event_props_outfits_and_cutscene_maps_tag_with_story_log_name(self):
        from meetcute_core.anchors import extract_log_name_anchor
        from meetcute_core.event_assets import CutsceneMap, EventAssetPack, EventOutfit, PropAsset, serialize_event_assets
        from meetcute_core.story import (
            ActorPlacement,
            AmbientMood,
            Beat,
            CameraStart,
            DialogueAnchor,
            EndBehavior,
            EventTrigger,
            MapRef,
            OutfitAction,
            PropAction,
            SceneCut,
            SceneTransition,
            StoryEvent,
            serialize_event,
        )
        from scripts.verify_full_mod_export import _SYNTHETIC_CUTSCENE_TMX, verify_mod_archive

        outfit_sp = self.root / "event_assets" / "outfits" / "alder_coat_sprite.png"
        outfit_pt = self.root / "event_assets" / "outfits" / "alder_coat_portrait.png"
        prop_png = self.root / "event_assets" / "props" / "star_lantern.png"
        cmap_tmx = self.root / "event_assets" / "maps" / "alder_pier.tmx"
        for p in (outfit_sp, outfit_pt, prop_png, cmap_tmx):
            p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (64, 128), (120, 140, 180, 255)).save(outfit_sp)
        Image.new("RGBA", (128, 192), (120, 140, 180, 255)).save(outfit_pt)
        Image.new("RGBA", (16, 16), (250, 220, 110, 255)).save(prop_png)
        cmap_tmx.write_bytes(_SYNTHETIC_CUTSCENE_TMX)

        assets = EventAssetPack(
            outfits=(EventOutfit(id="out-coat", name="Evening Coat", suffix="EveningCoat", sprite_ref="event_assets/outfits/alder_coat_sprite.png", portrait_ref="event_assets/outfits/alder_coat_portrait.png"),),
            props=(PropAsset(id="prop-star", slug="star_lantern", name="Star Lantern", texture_ref="event_assets/props/star_lantern.png", frame_width=16, frame_height=16, frame_count=1, scale=1),),
            cutscene_maps=(CutsceneMap(id="cmap-pier", slug="alder_pier", name="Alder Pier", tmx_ref="event_assets/maps/alder_pier.tmx", is_outdoors=True),),
        )
        ev = StoryEvent(
            id="ev-lantern",
            name="Lantern Walk",
            game_event_slug="maren_lantern_walk",
            status="ready",
            trigger_location="Town",
            trigger=EventTrigger(min_hearts=2, time_start=1700, time_end=2200),
            scenes=(
                SceneCut(
                    id="cut-1",
                    name="Square",
                    map_ref=MapRef(kind="vanilla", target_id="Town"),
                    transition_in=SceneTransition(kind="black_reveal"),
                    music="continue",
                    camera_start=CameraStart(mode="actor", x=32, y=62, actor="$npc"),
                    ambient_mood=AmbientMood(lighting_mode="sunset"),
                    actors=(
                        ActorPlacement(id="a1", actor_id="$npc", x=32, y=62, facing=2),
                        ActorPlacement(id="a2", actor_id="farmer", x=32, y=64, facing=0),
                    ),
                    beats=(
                        Beat(
                            id="b1",
                            cues=(
                                OutfitAction(id="of1", actor="$npc", outfit_id="out-coat"),
                                PropAction(id="pr1", mode="spawn_prop", instance_id="p1", prop_asset_id="prop-star", x=33, y=62),
                            ),
                            anchor=DialogueAnchor(actor="$npc", text="Let's head to the pier!$h"),
                        ),
                    ),
                ),
                SceneCut(
                    id="cut-2",
                    name="Pier",
                    map_ref=MapRef(kind="cutscene_map", target_id="cmap-pier"),
                    transition_in=SceneTransition(kind="black_reveal"),
                    music="continue",
                    camera_start=CameraStart(mode="tile", x=6, y=5),
                    ambient_mood=AmbientMood(lighting_mode="night"),
                    actors=(
                        ActorPlacement(id="a3", actor_id="$npc", x=5, y=5, facing=1, outfit_id="out-coat"),
                        ActorPlacement(id="a4", actor_id="farmer", x=7, y=5, facing=3),
                    ),
                    beats=(Beat(id="b2", anchor=DialogueAnchor(actor="$npc", text="Look at the water.$l")),),
                ),
            ),
            end_behavior=EndBehavior(kind="position", x=32, y=62, return_location="Town"),
        )
        data = copy.deepcopy(self.data)
        data["events"] = [serialize_event(ev)]
        blob = build_mod_archive(
            data,
            self.portrait,
            self.sprite,
            project_root=self.root,
            event_assets=serialize_event_assets(assets),
        )
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            changes = json.loads(zf.read("[CP] Maren/content.json"))["Changes"]
            prop_patch = next(p for p in changes if "EventProps/star_lantern" in str(p.get("Target")))
            outfit_sprite_patch = next(p for p in changes if "event_outfits/out-coat_sprite.png" in str(p.get("FromFile")))
            outfit_portrait_patch = next(p for p in changes if "event_outfits/out-coat_portrait.png" in str(p.get("FromFile")))
            cmap_patch = next(p for p in changes if "event_maps/alder_pier/map.tmx" in str(p.get("FromFile")))
            for label, patch in (
                ("prop", prop_patch),
                ("outfit_sprite", outfit_sprite_patch),
                ("outfit_portrait", outfit_portrait_patch),
                ("cutscene_map", cmap_patch),
            ):
                with self.subTest(label=label):
                    self.assertEqual(extract_log_name_anchor(patch["LogName"]), "story:", patch)

        report = verify_mod_archive(blob, game_root=None)
        self.assertTrue(report.passed, report)
        self.assertTrue(report.gates[7].passed, report.gates[7])

    def test_macos_contents_root_detects_macos_mods_smapi_and_content_patcher(self):
        from meetcute_core.game_install import inspect_game

        game_root = self.root / "Stardew Valley"
        contents = game_root / "Contents"
        (contents / "Resources/Content/Maps").mkdir(parents=True)
        (contents / "Resources/Content/Maps/Town.xnb").write_bytes(b"stub")
        macos = contents / "MacOS"
        macos.mkdir(parents=True)
        (macos / "Stardew Valley.dll").write_bytes(b"")
        (macos / "Stardew Valley.deps.json").write_text(
            json.dumps({"libraries": {"Stardew Valley/1.6.15.24356": {}}}),
            encoding="utf-8",
        )
        (macos / "StardewModdingAPI").write_bytes(b"")
        cp_manifest = macos / "Mods/ContentPatcher/manifest.json"
        cp_manifest.parent.mkdir(parents=True)
        cp_manifest.write_text(
            json.dumps({"UniqueID": "Pathoschild.ContentPatcher", "Version": "2.9.1"}),
            encoding="utf-8",
        )

        # Pointing directly at Stardew Valley/Contents/ must detect Contents/MacOS/Mods
        install = inspect_game(contents)
        self.assertEqual(install.executable_dir, macos.resolve())
        self.assertEqual(install.mods, (macos / "Mods").resolve())
        self.assertTrue(install.smapi)
        self.assertEqual(install.version, "1.6.15")
        self.assertEqual(install.content_patcher, "2.9.1")


if __name__ == "__main__":
    unittest.main()
