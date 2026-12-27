"""Behavioral regression tests for Wave 1B core fixes and starter archetypes."""
from __future__ import annotations

import copy
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image

from meetcute_core.birthdays import birthdays_on, festivals_on
from meetcute_core.dialogue_keys import build_trigger, parse_trigger
from meetcute_core.dialogue_pages import BOX_LINES, LINE_CHARS, dialogue_pages
from meetcute_core.exporting import ExportValidationError, build_mod_archive, validate_character
from meetcute_core.game_install import inspect_game
from meetcute_core.installation import dependency_report, format_smapi_version, loads_smapi_json
from meetcute_core.interior_furniture import discover_furniture_libraries, validate_definition
from meetcute_core.interiors import InteriorDraft, compile_interior, import_atlas, new_interior
from meetcute_core.library import project_card
from meetcute_core.life import LifeValidationError, compile_life, compile_route, life_issues, new_life_record, normalize_life
from meetcute_core.locations import LOCATIONS_BY_ID
from meetcute_core.pixel_document import PixelDocument
from meetcute_core.pixel_raster import rectangle_mask
from meetcute_core.place_references import place_references, place_removal_blockers, rename_place
from meetcute_core.playtesting import playtest_cases, record_export, record_install, record_playtest
from meetcute_core.progress import completed_steps, project_progress
from meetcute_core.projects import load_project, new_project, save_project
from meetcute_core.romance import FRIENDSHIP_HEARTS, ROMANCE_HEARTS, new_romance_events
from meetcute_core.scene_preview import clear_preview_cache, load_scene_map, resolve_scene_preview
from meetcute_core.starters import STARTERS, STARTERS_BY_ID, create_starter_project
from meetcute_core.story import StoryValidationError, compile_story, event_issues, new_beat, new_event
from meetcute_core.validation import DraftValidationError, validate_draft
from meetcute_core.world import compile_world, exported_location_id, install_archive, new_companion, new_location, new_world, world_character
from tests.test_game_install import fake_game


def _make_sheets(root: Path, *, romanceable: bool = True) -> tuple[Path, Path]:
    root.mkdir(parents=True, exist_ok=True)
    portrait = root / "portrait.png"
    sprite = root / "sprite.png"
    Image.new("RGBA", (128, 192), (180, 120, 140, 255)).save(portrait)
    Image.new("RGBA", (64, 416 if romanceable else 128), (120, 180, 140, 255)).save(sprite)
    return portrait, sprite


class StoryAndRomanceFixesTests(unittest.TestCase):
    def setUp(self):
        self.character = new_project()["character"]
        self.character.update(id="story-fix-id", name="Clover", internal_name="Clover", season="fall", day=8)

    def _ready_event(self, **changes):
        event = new_event(self.character)
        event.update(changes)
        event["story"].update(stage="ready", beats=[{**new_beat("dialogue"), "text": "Hello, @.$h"}])
        self.character["events"].append(event)
        return event

    def test_slash_rejected_in_dialogue_and_all_choice_fields(self):
        event = self._ready_event()
        event["story"]["beats"][0]["text"] = "Coffee/tea?"
        errors = [i for i in event_issues(event, self.character) if i["level"] == "error"]
        self.assertTrue(any(i["field"] == "story.beats.0.text" and "/" in i["message"] for i in errors))
        with self.assertRaises(StoryValidationError):
            compile_story(self.character)

        for target_field, mutate, expected_field in (
            ("question", lambda c: c.update(text="Stay/go?"), "story.beats.0.text"),
            ("label", lambda c: c["choices"][0].update(label="Yes/no"), "story.beats.0.choices.0.label"),
            ("response", lambda c: c["choices"][1].update(text="Morning/night!$h"), "story.beats.0.choices.1.text"),
        ):
            with self.subTest(target_field=target_field):
                choice = new_beat("choice")
                choice["text"] = "Will you stay?"
                choice["choices"][0].update(label="Yes", text="Wonderful.$h")
                choice["choices"][1].update(label="Later", text="See you soon.")
                mutate(choice)
                event["story"]["beats"] = [choice]
                errors = [i for i in event_issues(event, self.character) if i["level"] == "error"]
                self.assertTrue(any(i["field"] == expected_field and "/" in i["message"] for i in errors), errors)
                with self.assertRaises(StoryValidationError):
                    compile_story(self.character)

    def test_zero_length_time_window_is_rejected(self):
        event = self._ready_event()
        event["story"].update(time_start=1200, time_end=1200)
        errors = [i for i in event_issues(event, self.character) if i["level"] == "error"]
        self.assertTrue(any(i["field"] == "story.time_end" for i in errors))
        with self.assertRaises(StoryValidationError):
            compile_story(self.character)

        event["story"]["time_end"] = 1210
        self.assertEqual([i for i in event_issues(event, self.character) if i["level"] == "error"], [])

    def test_zero_heart_event_omits_friendship_precondition(self):
        intro = self._ready_event(id="intro-0", hearts=0)
        two_heart = self._ready_event(id="heart-2", hearts=2)
        patches = compile_story(self.character)
        keys = list(patches[0]["Entries"].keys())
        intro_key = next(k for k in keys if "Time 600 2400" in k and "Friendship" not in k)
        two_key = next(k for k in keys if "Friendship" in k)
        self.assertNotIn("Friendship", intro_key)
        self.assertIn("Friendship ", two_key)
        self.assertIn(" 500", two_key)
        self.assertEqual(len(keys), 2)
        self.assertNotEqual(intro["id"], two_heart["id"])

    def test_farmer_narration_rejects_portrait_expressions_but_allows_line_breaks(self):
        event = self._ready_event()
        for bad in ("I feel great!$h", "Oh no.$s", "Wait.$a", "Hmm.$u", "Love it.$l", "Plain.$0", "Custom.$3", "Odd$b"):
            with self.subTest(bad=bad):
                event["story"]["beats"] = [{**new_beat("dialogue"), "actor": "farmer", "text": bad}]
                errors = [i for i in event_issues(event, self.character) if i["level"] == "error"]
                self.assertTrue(any(i["field"] == "story.beats.0.text" for i in errors), errors)
                with self.assertRaises(StoryValidationError):
                    compile_story(self.character)

        event["story"]["beats"] = [{**new_beat("dialogue"), "actor": "farmer", "text": "A quiet breeze.#$b#Something smells like cinnamon."}]
        self.assertEqual([i for i in event_issues(event, self.character) if i["level"] == "error"], [])
        script = next(iter(compile_story(self.character)[0]["Entries"].values()))
        self.assertIn('message "A quiet breeze.#$b#Something smells like cinnamon."', script)

    def test_non_romanceable_character_seeds_only_friendship_milestones(self):
        friend = {**self.character, "romanceable": False}
        events = new_romance_events(friend)
        self.assertEqual(tuple(e["hearts"] for e in events), FRIENDSHIP_HEARTS)
        self.assertTrue(all(e["story"]["relationship"] == "any" for e in events))

        partner = {**self.character, "romanceable": True}
        romance_events = new_romance_events(partner)
        self.assertEqual(tuple(e["hearts"] for e in romance_events), ROMANCE_HEARTS)
        self.assertEqual(romance_events[-2]["story"]["relationship"], "dating")
        self.assertEqual(romance_events[-1]["story"]["relationship"], "married")


class DialogueLifeAndWorldFixesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.portrait, self.sprite = _make_sheets(self.root, romanceable=True)
        self.character = new_project()["character"]
        self.character.update(id="life-fix-id", name="Sol", internal_name="Sol", season="fall", day=8, romanceable=True)

    def test_gift_trigger_rejects_spaces_and_accepts_qualified_ids(self):
        self.assertEqual(build_trigger({"occasion": "gift", "item": "  (O)74  "}), "AcceptGift_(O)74")
        for bad in ("(O) 74", "Goat Cheese", "74\t1", "   "):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                build_trigger({"occasion": "gift", "item": bad})
        self.assertEqual(parse_trigger("AcceptGift_Goat Cheese")["occasion"], "other")
        self.assertEqual(parse_trigger("AcceptGift_(O)74"), {"occasion": "gift", "item": "(O)74"})

    def test_preview_wrapping_allows_ordinary_percent_and_wraps_long_raw_lines(self):
        pages = dialogue_pages("Everything at the bakery is 20% off today! I'm 100% sure you'll love it.")
        self.assertFalse(any(p.raw for p in pages))
        self.assertTrue(all(len(line) <= LINE_CHARS for p in pages for line in p.lines))

        farm_pages = dialogue_pages("Welcome to %farm! We have so much work to do together in the valley today.")
        self.assertTrue(all(p.raw for p in farm_pages))
        self.assertTrue(all(len(line) <= LINE_CHARS for p in farm_pages for line in p.lines))
        self.assertTrue(all(len(p.lines) <= BOX_LINES for p in farm_pages))
        self.assertGreater(len(farm_pages[0].lines), 1)

    def test_custom_place_triggers_are_rewritten_on_export(self):
        cottage = {**new_location(), "name": "Cozy Cottage", "internal_name": "CozyCottage"}
        back = {**new_location(), "name": "Cozy Cottage Back", "internal_name": "CozyCottage_Back"}
        spouse = {**new_location(), "name": "Spouse Room", "internal_name": "Spouse", "spouse_room": True}
        world = {**new_world(), "locations": [cottage, back, spouse]}
        self.character["dialogues"] = [
            {"id": "1", "trigger": "Introduction", "text": "Hi!"},
            {"id": "2", "trigger": "CozyCottage", "text": "Welcome home!"},
            {"id": "3", "trigger": "CozyCottage_Mon", "text": "Monday at home."},
            {"id": "4", "trigger": "CozyCottage_Back", "text": "The back room."},
            {"id": "5", "trigger": "CozyCottage_Back_Fri", "text": "Friday in back."},
            {"id": "6", "trigger": "Spouse_Mon", "text": "Unchanged spouse key."},
        ]
        before = copy.deepcopy(self.character)
        resolved = world_character(self.character, world)
        self.assertEqual(self.character, before)
        cottage_id = exported_location_id(cottage, self.character)
        back_id = exported_location_id(back, self.character)
        triggers = [row["trigger"] for row in resolved["dialogues"]]
        self.assertEqual(triggers, [
            "Introduction",
            cottage_id,
            f"{cottage_id}_Mon",
            back_id,
            f"{back_id}_Fri",
            "Spouse_Mon",
        ])

        # Verify through actual build_mod_archive with a real map bundle
        from tests.test_world import make_map
        from meetcute_core.world import import_map
        map_ref = import_map(make_map(self.root / "mapsrc"), self.root / "proj" / "character.json")
        cottage["map"] = map_ref
        world_export = {**new_world(), "locations": [cottage]}
        export_char = copy.deepcopy(self.character)
        export_char["dialogues"] = [
            {"id": "1", "trigger": "Introduction", "text": "Hi!"},
            {"id": "2", "trigger": "CozyCottage", "text": "Welcome home!"},
            {"id": "3", "trigger": "CozyCottage_Mon", "text": "Monday at home."},
        ]
        blob = build_mod_archive(export_char, self.portrait, self.sprite, world=world_export, project_root=self.root / "proj")
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            exported_dialogue = json.loads(archive.read("[CP] Sol/assets/dialogue.json"))
            self.assertEqual(exported_dialogue[cottage_id], "Welcome home!")
            self.assertEqual(exported_dialogue[f"{cottage_id}_Mon"], "Monday at home.")
            self.assertNotIn("CozyCottage", exported_dialogue)
            self.assertNotIn("CozyCottage_Mon", exported_dialogue)

    def test_newlines_normalize_to_breaks_and_portrait_bounds_checked_before_newline(self):
        self.character["dialogues"] = [
            {"id": "d1", "trigger": "Introduction", "text": "Line one.$h\nLine two.\r\nLine three."},
            {"id": "d2", "trigger": "Mon", "text": "That loaf costs $50 today."},
        ]
        life = normalize_life()
        cond = new_life_record("dialogues", self.character)
        cond.update(enabled=True, name="Rainy chat", text="Rainy day.\nIt costs $50!#$e#Stay dry.$h")
        cond["conditions"]["weather"] = "rainy"
        spouse = new_life_record("spouse_dialogue", self.character)
        spouse.update(enabled=True, name="Morning", moment="morning", text="Good morning!\nCoffee is $50?$h#$e#Just kidding.$l")
        life["dialogues"].append(cond)
        life["spouse_dialogue"].append(spouse)
        self.character["life"] = life

        blob = build_mod_archive(self.character, self.portrait, self.sprite)
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            dialogue = json.loads(archive.read("[CP] Sol/assets/dialogue.json"))
            self.assertEqual(dialogue["Introduction"], "Line one.$h#$b#Line two.#$b#Line three.")
            self.assertEqual(dialogue["Mon"], "That loaf costs $50 today.")
            content = json.loads(archive.read("[CP] Sol/content.json"))
            npc_id = next(iter(next(c for c in content["Changes"] if c["Target"] == "Data/Characters")["Entries"]))
            rainy_patch = next(p for p in content["Changes"] if p["Target"] == f"Characters/Dialogue/{npc_id}" and p["Action"] == "EditData")
            self.assertEqual(rainy_patch["Entries"]["Mon"], "Rainy day.#$b#It costs $50!#$e#Stay dry.$h")
            spouse_patch = next(p for p in content["Changes"] if p["Target"].startswith("Characters/Dialogue/MarriageDialogue") and p["Action"] == "EditData")
            self.assertEqual(spouse_patch["Entries"]["Indoor_Day_0"], "Good morning!#$b#Coffee is $50?$h#$e#Just kidding.$l")

        bad_everyday = copy.deepcopy(self.character)
        bad_everyday["dialogues"][0]["text"] = "Oops.$9\nSecond line."
        errors = [i for i in validate_character(bad_everyday, self.portrait, self.sprite) if i["level"] == "error"]
        self.assertTrue(any(i["field"] == "dialogues.0" and "$9" in i["message"] for i in errors), errors)

        bad_life = copy.deepcopy(self.character)
        bad_life["life"]["dialogues"][0]["text"] = "Oops.$9\nSecond line."
        errors = [i for i in validate_character(bad_life, self.portrait, self.sprite) if i["level"] == "error"]
        self.assertTrue(any(i["field"] == "life.dialogues.0.text" and "$9" in i["message"] for i in errors), errors)

        bad_mail = copy.deepcopy(self.character)
        bad_mail["life"]["dialogues"][0]["text"] = "$1 hiddenMail#grant"
        self.assertTrue([i for i in life_issues(bad_mail) if i["level"] == "error"])

    def test_married_story_reaction_overrides_general_spouse_dialogue(self):
        life = normalize_life()
        reaction = new_life_record("dialogues", self.character)
        reaction.update(enabled=True, name="Married winter", text="Snowy mornings together.$l")
        reaction["conditions"].update(relationship="married", season="winter")
        life["dialogues"].append(reaction)

        general = new_life_record("spouse_dialogue", self.character)
        general.update(enabled=True, name="General morning", moment="morning", text="Good morning!$h")
        life["spouse_dialogue"].append(general)
        self.character["life"] = life

        compiled = compile_life(self.character, "MeetCute.Sol_abc_Sol")
        edit_patches = [p for p in compiled["patches"] if p["Action"] == "EditData"]
        self.assertEqual(len(edit_patches), 2)
        self.assertEqual(edit_patches[0]["Entries"]["Indoor_Day_0"], "Good morning!$h")
        self.assertEqual(edit_patches[1]["Entries"]["Indoor_Day_0"], "Snowy mornings together.$l")

    def test_bed_schedule_exports_without_coordinates(self):
        route = compile_route([
            {"time": "900", "location": "Town", "x": 10, "y": 20, "facing": "down"},
            {"time": "2200", "location": "bed", "x": 0, "y": 0, "facing": "down"},
        ])
        self.assertEqual(route, "900 Town 10 20 2/2200 bed")
        self.assertEqual(compile_route([{"time": "2300", "location": "Bed", "x": 4, "y": 5, "facing": 1}]), "2300 bed")

        self.character["schedule"] = [
            {"id": "s1", "time": "900", "location": "Town", "x": 28, "y": 67, "facing": "down", "activity": ""},
            {"id": "s2", "time": "2200", "location": "bed", "x": 0, "y": 0, "facing": "down", "activity": ""},
        ]
        blob = build_mod_archive(self.character, self.portrait, self.sprite)
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            sched = json.loads(archive.read("[CP] Sol/assets/schedule.json"))
            self.assertEqual(sched["spring"], "900 Town 28 67 2/2200 bed")


class GiftsSchemaAndExportFixesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.portrait, self.sprite = _make_sheets(self.root, romanceable=True)

    def test_custom_gift_reactions_neutral_overrides_and_engagement_dialogue(self):
        doc = new_project()
        char = doc["character"]
        char.update(id="gifts-fix", name="Milo", internal_name="Milo", season="fall", day=8, romanceable=True)
        char["gifts"] = {
            "love": ["(O)395"],
            "like": ["(O)216"],
            "dislike": ["(O)330"],
            "hate": ["(O)168"],
            "neutral": ["(O)18", "(O)20"],
            "reactions": {
                "love": "Best coffee in the valley!$l",
                "neutral": "Oh, thanks for dropping by.\nReally!",
            },
        }
        char["engagement_dialogue"] = ["Can't wait for the big day, @!$l", ""]

        validate_draft(char)
        path = save_project(doc, self.root / "milo" / "character.json")
        reloaded = load_project(path)
        self.assertEqual(reloaded["character"]["gifts"], char["gifts"])
        self.assertEqual(reloaded["character"]["engagement_dialogue"], char["engagement_dialogue"])

        blob = build_mod_archive(char, self.portrait, self.sprite)
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            content = json.loads(archive.read("[CP] Milo/content.json"))
            changes = content["Changes"]
            gift_entry = next(iter(next(p for p in changes if p["Target"] == "Data/NPCGiftTastes")["Entries"].values()))
            fields = gift_entry.split("/")
            self.assertEqual(fields[0], "Best coffee in the valley!$l")
            self.assertEqual(fields[1], "395")
            self.assertEqual(fields[2], "Thank you, I like this.$h")
            self.assertEqual(fields[8], "Oh, thanks for dropping by.#$b#Really!")
            self.assertEqual(fields[9], "18 20")

            eng_entries = next(p for p in changes if p["Target"] == "Data/EngagementDialogue")["Entries"]
            npc_id = next(iter(next(p for p in changes if p["Target"] == "Data/Characters")["Entries"]))
            self.assertEqual(eng_entries[npc_id + "0"], "Can't wait for the big day, @!$l")
            self.assertEqual(eng_entries[npc_id + "1"], "A new beginning, together. That means so much to me.$h")

        bad_slash = copy.deepcopy(char)
        bad_slash["gifts"]["reactions"]["love"] = "Yes/no thank you!"
        errors = [i for i in validate_character(bad_slash, self.portrait, self.sprite) if i["level"] == "error"]
        self.assertTrue(any(i["field"] == "gifts.reactions.love" and "/" in i["message"] for i in errors), errors)
        with self.assertRaises(ExportValidationError):
            build_mod_archive(bad_slash, self.portrait, self.sprite)

        dup = copy.deepcopy(char)
        dup["gifts"]["neutral"].append("(O)395")
        errors = [i for i in validate_character(dup, self.portrait, self.sprite) if i["level"] == "error"]
        self.assertTrue(any(i["field"] == "gifts.neutral" and "more than one taste" in i["message"] for i in errors))

        # Dict form engagement_dialogue and portrait-bound checks on gift reactions and engagement lines
        dict_eng = copy.deepcopy(char)
        dict_eng["engagement_dialogue"] = {"0": "First line.\nSecond box.$h", "1": "Second line.$l"}
        validate_draft(dict_eng)
        blob = build_mod_archive(dict_eng, self.portrait, self.sprite)
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            content = json.loads(archive.read("[CP] Milo/content.json"))
            npc_id = next(iter(next(p for p in content["Changes"] if p["Target"] == "Data/Characters")["Entries"]))
            eng = next(p for p in content["Changes"] if p["Target"] == "Data/EngagementDialogue")["Entries"]
            self.assertEqual(eng[npc_id + "0"], "First line.#$b#Second box.$h")
            self.assertEqual(eng[npc_id + "1"], "Second line.$l")

        bad_rxn_portrait = copy.deepcopy(char)
        bad_rxn_portrait["gifts"]["reactions"]["like"] = "Whoa!$9"
        with self.assertRaises(ExportValidationError):
            build_mod_archive(bad_rxn_portrait, self.portrait, self.sprite)

        bad_eng_portrait = copy.deepcopy(char)
        bad_eng_portrait["engagement_dialogue"] = ["Soon!$9"]
        with self.assertRaises(ExportValidationError):
            build_mod_archive(bad_eng_portrait, self.portrait, self.sprite)

    def test_schedule_normalization_keeps_normalized_strings_and_extension(self):
        legacy = {
            "id": "sched-norm", "name": "Ada", "internal_name": "Ada",
            "schedule": [{"id": "s1", "time": 900, "location": "Town", "x": 10, "y": 20, "facing": 2, "extension": {"note": "keep"}}],
        }
        raw_path = self.root / "legacy" / "character.json"
        raw_path.parent.mkdir(parents=True)
        raw_path.write_text(json.dumps(legacy), encoding="utf-8")
        loaded = load_project(raw_path)
        stop = loaded["character"]["schedule"][0]
        self.assertEqual(stop["time"], "900")
        self.assertEqual(stop["facing"], "2")
        self.assertEqual(stop["extension"], {"note": "keep"})

    def test_validation_strips_whitespace_and_accepts_new_project_character(self):
        cleaned = validate_draft({"internal_name": "  Mira  ", "home_map": "  Town  "})
        self.assertEqual(cleaned, {"internal_name": "Mira", "home_map": "Town"})
        fresh = new_project()["character"]
        validated = validate_draft(fresh)
        self.assertEqual(validated["internal_name"], "NewCharacter")

    def test_beach_sprite_128_valid_for_romanceable_and_life_credits_and_about_them_copy(self):
        doc = new_project()
        char = doc["character"]
        char.update(id="beach-fix", name="Iris", internal_name="Iris", season="fall", day=8, romanceable=True)
        life = normalize_life()
        row = new_life_record("spouse_dialogue", char)
        row.update(enabled=True, name="Morning", moment="morning", text="Morning, love.$l", source={
            "provider": "ai-designer",
            "source_name": "AI designer · test-model",
            "attribution": "Written by an AI model in MEETC#TE.",
        })
        life["spouse_dialogue"].append(row)
        draft_note = new_life_record("dialogues", char)
        draft_note["source"] = "author"
        life["dialogues"].append(draft_note)
        char["life"] = life

        beach_sprite = self.root / "beach.png"
        Image.new("RGBA", (64, 128), (60, 140, 200, 255)).save(beach_sprite)
        blob = build_mod_archive(
            char, self.portrait, self.sprite,
            appearances={"beach": {"sprite": beach_sprite}},
            project_document=doc,
        )
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            credits = archive.read("[CP] Iris/CREDITS.txt").decode("utf-8")
            self.assertIn("AI designer · test-model", credits)
            self.assertIn("Written by an AI model", credits)

        char.update(season="spring", day=14)
        issues = validate_character(char, self.portrait, self.sprite)
        day_errors = [i["message"] for i in issues if i["field"] == "day" and i["level"] == "error"]
        self.assertEqual(len(day_errors), 1)
        self.assertIn("About them", day_errors[0])
        self.assertNotIn("Identity", day_errors[0])


class InstallationBackupsAndInteriorsFixesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_json5_smapi_manifests_semver_prerelease_and_object_version(self):
        raw = """
        // Leading line comment
        {
            "UniqueID": "Pathoschild.ContentPatcher", /* inline block comment */
            "Version": { "MajorVersion": 2, "MinorVersion": 9, "PatchVersion": 0, },
            "UpdateKeys": [ "Nexus:1915", ],
            "Url": "https://smapi.io/json", // keep // inside string
        }
        """
        parsed = loads_smapi_json(raw)
        self.assertEqual(parsed["Url"], "https://smapi.io/json")
        self.assertEqual(format_smapi_version(parsed["Version"]), "2.9.0")
        self.assertEqual(format_smapi_version({"MajorVersion": 2, "MinorVersion": 9, "PatchVersion": 0, "PrereleaseTag": "beta.1"}), "2.9.0-beta.1")

        mods = self.root / "Mods"
        (mods / "CP").mkdir(parents=True)
        (mods / "CP/manifest.json").write_text(raw, encoding="utf-8")
        (mods / "Pre").mkdir(parents=True)
        (mods / "Pre/manifest.json").write_text('{"UniqueID": "Mod.Pre", "Version": "2.9.0-beta.1", /* trailing */ }', encoding="utf-8")
        (mods / "Pre10").mkdir(parents=True)
        (mods / "Pre10/manifest.json").write_text('{"UniqueID": "Mod.Pre10", "Version": "2.9.0-beta.10"}', encoding="utf-8")

        report = dependency_report(mods, {
            "ContentPackFor": {"UniqueID": "Pathoschild.ContentPatcher", "MinimumVersion": "2.9.0"},
            "Dependencies": [
                {"UniqueID": "Mod.Pre", "MinimumVersion": "2.9.0"},
                {"UniqueID": "Mod.Pre10", "MinimumVersion": "2.9.0-beta.2"},
            ],
        })
        self.assertEqual([(r["id"], r["version"], r["status"]) for r in report], [
            ("Pathoschild.ContentPatcher", "2.9.0", "found"),
            ("Mod.Pre", "2.9.0-beta.1", "old"),
            ("Mod.Pre10", "2.9.0-beta.10", "found"),
        ])

    def test_directory_walk_prunes_inside_mod_folders_for_large_mod_lists(self):
        game = fake_game(self.root / "Stardew Valley", mac=False, smapi=True)
        mods = game / "Mods"
        mod_a = mods / "000_HugeMod"
        mod_a.mkdir(parents=True)
        (mod_a / "manifest.json").write_text('{"UniqueID": "Huge.Mod", "Version": "1.0.0"}', encoding="utf-8")
        for i in range(600):
            (mod_a / "assets" / f"dir_{i:04d}").mkdir(parents=True)
        cp = mods / "ZZZ_ContentPatcher"
        cp.mkdir(parents=True)
        (cp / "manifest.json").write_text(
            '// CP manifest\n{"UniqueID": "Pathoschild.ContentPatcher", "Version": {"MajorVersion": 2, "MinorVersion": 9, "PatchVersion": 1,},}\n',
            encoding="utf-8",
        )
        install = inspect_game(game)
        self.assertEqual(install.content_patcher, "2.9.1")
        report = dependency_report(mods, {"ContentPackFor": {"UniqueID": "Pathoschild.ContentPatcher", "MinimumVersion": "2.9.0"}})
        self.assertEqual(report[0]["status"], "found")

    def test_install_archive_avoids_mutating_app_bundle_and_readonly_parent(self):
        identity = "MeetCute.Mira_abc123"
        def make_zip(label):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("[CP] Mira/manifest.json", json.dumps({"UniqueID": identity}))
                zf.writestr("[CP] Mira/content.json", json.dumps({"Changes": [], "label": label}))
            return buf.getvalue()

        app_mods = self.root / "Stardew Valley.app" / "Contents" / "MacOS" / "Mods"
        app_mods.mkdir(parents=True)
        safe_lib = self.root / "safe_library"
        with patch.dict(os.environ, {"MEETCUTE_LIBRARY": str(safe_lib)}):
            install_archive(make_zip("v1"), app_mods, identity)
            updated = install_archive(make_zip("v2"), app_mods, identity)
        self.assertFalse((app_mods.parent / "MEETC#TE backups").exists())
        self.assertTrue(updated["backup_path"].is_relative_to(safe_lib))
        self.assertEqual(json.loads((updated["backup_path"] / "content.json").read_text())["label"], "v1")
        self.assertEqual(json.loads((updated["installed_path"] / "content.json").read_text())["label"], "v2")

        if os.geteuid() != 0:
            ro_parent = self.root / "readonly_parent"
            ro_mods = ro_parent / "Mods"
            ro_mods.mkdir(parents=True)
            with patch.dict(os.environ, {"MEETCUTE_LIBRARY": str(safe_lib)}):
                install_archive(make_zip("first"), ro_mods, identity)
                ro_parent.chmod(stat.S_IRUSR | stat.S_IXUSR)
                try:
                    updated = install_archive(make_zip("second"), ro_mods, identity)
                finally:
                    ro_parent.chmod(stat.S_IRWXU)
            self.assertFalse((ro_parent / "MEETC#TE backups").exists())
            self.assertTrue(updated["backup_path"].is_relative_to(safe_lib))
            self.assertEqual(json.loads((updated["backup_path"] / "content.json").read_text())["label"], "first")

    def test_rugs_exported_before_non_rug_furniture(self):
        atlas = self.root / "tiles.png"
        Image.new("RGBA", (64, 16), (120, 120, 120, 255)).save(atlas)
        data = new_interior("residence")
        data["atlas"] = import_atlas(atlas, self.root)
        data["style"].update(floor=0, wall_top=1, wall_middle=2, wall_bottom=3)
        data["catalog"] = [
            validate_definition({"id": "(F)Example.Table", "name": "Table", "kind": "table", "footprint": [1, 1], "sprite_size": [1, 1], "rotations": 1}),
            validate_definition({"id": "(F)Example.Chair", "name": "Chair", "kind": "chair", "footprint": [1, 1], "sprite_size": [1, 1], "rotations": 1}),
            validate_definition({"id": "(F)Example.Rug", "name": "Rug", "kind": "rug", "footprint": [3, 3], "sprite_size": [3, 3], "rotations": 1}),
        ]
        draft = InteriorDraft(data)
        table_id = draft.place_furniture("(F)Example.Table", 6, 7)
        chair_id = draft.place_furniture("(F)Example.Chair", 9, 7)
        rug_id = draft.place_furniture("(F)Example.Rug", 5, 6)
        compiled = compile_interior(draft.data, "Example_Home", "Example_NPC", self.root, "assets/interior/")
        exported_ids = [item["id"] for item in compiled["runtime"]["furniture"]]
        self.assertEqual(exported_ids, [rug_id, table_id, chair_id])


class StarterArchetypesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        catalog_path = Path(__file__).resolve().parent.parent / "meetcute_core/data/vanilla_items.json"
        self.vanilla_ids = {item["id"] for item in json.loads(catalog_path.read_text(encoding="utf-8"))["items"]}

    def test_all_six_starters_exist_with_open_birthdays_valid_catalog_items_and_locations(self):
        self.assertEqual([s.id for s in STARTERS], ["blank", "baker", "botanist", "angler", "artisan", "tinkerer"])
        self.assertEqual(len(STARTERS_BY_ID), 6)
        for starter in STARTERS:
            with self.subTest(starter=starter.id):
                self.assertEqual(birthdays_on(starter.season, starter.day), (), f"{starter.id} has birthday conflict")
                self.assertEqual(festivals_on(starter.season, starter.day), (), f"{starter.id} has festival conflict")
                self.assertIn(starter.home_map, LOCATIONS_BY_ID)
                seen_gifts = set()
                for taste, items in starter.gifts.items():
                    for ref in items:
                        self.assertTrue(ref.startswith("(O)"), ref)
                        item_id = ref[3:]
                        self.assertIn(item_id, self.vanilla_ids, f"{starter.id} {taste} item {ref} not in vanilla catalog")
                        self.assertNotIn(item_id, seen_gifts)
                        seen_gifts.add(item_id)
                for _time, location, _x, _y, _facing, _activity in starter.schedule:
                    self.assertIn(location, LOCATIONS_BY_ID)

    def test_every_starter_validates_roundtrips_and_exports_for_both_romance_modes(self):
        for starter in STARTERS:
            for romanceable in (True, False):
                with self.subTest(starter=starter.id, romanceable=romanceable):
                    doc = create_starter_project("Clover Meadow", starter_id=starter.id, romanceable=romanceable)
                    char = doc["character"]
                    self.assertEqual(char["name"], "Clover Meadow")
                    self.assertEqual(char["internal_name"], "CloverMeadow")
                    self.assertEqual(char["romanceable"], romanceable)
                    validate_draft(char)

                    expected_hearts = ROMANCE_HEARTS if romanceable else FRIENDSHIP_HEARTS
                    self.assertEqual(tuple(e["hearts"] for e in char["events"]), expected_hearts)

                    issues = validate_character(char)
                    error_fields = {i["field"] for i in issues if i["level"] == "error"}
                    self.assertEqual(error_fields, {"portrait", "sprite"}, [i for i in issues if i["level"] == "error"])

                    if starter.id != "blank":
                        triggers = [row["trigger"] for row in char["dialogues"]]
                        self.assertEqual(triggers, ["Introduction", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"])
                        self.assertEqual(len(char["schedule"]), 4)
                        self.assertEqual(set(char["gifts"]["reactions"]), {"love", "like", "dislike", "hate", "neutral"})

                    saved = save_project(doc, self.root / f"{starter.id}-{romanceable}" / "character.json")
                    self.assertEqual(load_project(saved), doc)

                    portrait, sprite = _make_sheets(self.root / f"art-{starter.id}-{romanceable}", romanceable=romanceable)
                    blob = build_mod_archive(char, portrait, sprite)
                    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
                        content = json.loads(archive.read("[CP] CloverMeadow/content.json"))
                        changes = content["Changes"]
                        if starter.id != "blank":
                            gift_val = next(iter(next(p for p in changes if p["Target"] == "Data/NPCGiftTastes")["Entries"].values()))
                            self.assertIn(starter.gift_reactions["love"], gift_val)
                            self.assertEqual(char["engagement_dialogue"], list(starter.engagement_dialogue))
                            if romanceable:
                                npc_id = next(iter(next(p for p in changes if p["Target"] == "Data/Characters")["Entries"]))
                                eng_entries = next(p for p in changes if p["Target"] == "Data/EngagementDialogue")["Entries"]
                                self.assertEqual(eng_entries[npc_id + "0"], starter.engagement_dialogue[0])
                                self.assertEqual(eng_entries[npc_id + "1"], starter.engagement_dialogue[1])
                        else:
                            self.assertNotIn("engagement_dialogue", char)

    def test_unknown_starter_raises_value_error(self):
        with self.assertRaises(ValueError):
            create_starter_project("Ada", starter_id="pirate")
        blank_name = create_starter_project("   ", starter_id="baker")
        self.assertEqual(blank_name["character"]["name"], "New character")
        self.assertEqual(blank_name["character"]["internal_name"], "NewCharacter")


class Wave2BCoreFixesTests(unittest.TestCase):
    def setUp(self):
        clear_preview_cache()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def _make_interior_place(self, project_root: Path, *, name: str = "Cozy Studio", internal_name: str = "CozyStudio") -> dict:
        atlas = project_root / "atlas_source.png"
        atlas.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (64, 16), (130, 150, 170, 255)).save(atlas)
        interior = new_interior("residence")
        interior["atlas"] = import_atlas(atlas, project_root)
        interior["style"].update(floor=0, wall_top=1, wall_middle=2, wall_bottom=3)
        place = new_location()
        place.update(
            name=name,
            internal_name=internal_name,
            map=None,
            interior=interior,
            entry_x=interior["entry"][0],
            entry_y=interior["entry"][1],
            exit_x=interior["entry"][0],
            exit_y=interior["entry"][1] + 1,
        )
        return place

    def test_project_card_validates_artwork_sheets_matching_overview(self):
        proj = self.root / "Mira"
        proj.mkdir()
        portrait = proj / "portrait.png"
        short_sprite = proj / "sprite_128.png"
        romance_sprite = proj / "sprite_416.png"
        Image.new("RGBA", (128, 192), (180, 110, 120, 255)).save(portrait)
        Image.new("RGBA", (64, 128), (110, 180, 120, 255)).save(short_sprite)
        Image.new("RGBA", (64, 416), (110, 180, 120, 255)).save(romance_sprite)

        doc = create_starter_project("Mira", starter_id="baker", romanceable=True)
        doc["artwork"] = {"portrait": "portrait.png", "sprite": "sprite_128.png"}
        path = save_project(doc, proj / "character.json")

        # Romanceable NPC with 64x128 sprite: fails artwork check on both Welcome and Overview.
        card = project_card(path)
        self.assertIsNone(card["error"])
        self.assertEqual(card["portrait"], portrait)
        self.assertEqual(card["completed_steps"], completed_steps(project_progress(doc, artwork_valid=False)))
        self.assertLess(card["completed_steps"], completed_steps(project_progress(doc, artwork_valid=True)))

        # Non-romanceable NPC with the same 64x128 sprite completes the artwork step.
        doc["character"]["romanceable"] = False
        save_project(doc, path)
        self.assertEqual(project_card(path)["completed_steps"], completed_steps(project_progress(doc, artwork_valid=True)))

        # Romanceable NPC with full 64x416 sprite completes the artwork step.
        doc["character"]["romanceable"] = True
        doc["artwork"]["sprite"] = "sprite_416.png"
        save_project(doc, path)
        self.assertEqual(project_card(path)["completed_steps"], completed_steps(project_progress(doc, artwork_valid=True)))

        # Beach 64x128 sprite variant stays valid for romanceable NPC; winter 64x128 invalidates artwork.
        doc["artwork"]["variants"] = {"beach": {"sprite": "sprite_128.png"}}
        save_project(doc, path)
        self.assertEqual(project_card(path)["completed_steps"], completed_steps(project_progress(doc, artwork_valid=True)))

        doc["artwork"]["variants"] = {"winter": {"sprite": "sprite_128.png"}}
        save_project(doc, path)
        self.assertEqual(project_card(path)["completed_steps"], completed_steps(project_progress(doc, artwork_valid=False)))

        # Corrupted or missing files never raise and do not complete the artwork step.
        doc["artwork"].pop("variants")
        (proj / "corrupt.png").write_bytes(b"not a png")
        doc["artwork"]["sprite"] = "corrupt.png"
        save_project(doc, path)
        corrupt_card = project_card(path)
        self.assertIsNone(corrupt_card["error"])
        self.assertEqual(corrupt_card["completed_steps"], completed_steps(project_progress(doc, artwork_valid=False)))

        doc["artwork"]["portrait"] = "missing.png"
        save_project(doc, path)
        missing_card = project_card(path)
        self.assertIsNone(missing_card["error"])
        self.assertEqual(missing_card["completed_steps"], completed_steps(project_progress(doc, artwork_valid=False)))

    def test_compile_world_filters_enabled_routines_matches_exported_ids_and_parses_coords_safely(self):
        proj = self.root / "world_proj"
        place = self._make_interior_place(proj, name="Cozy Studio", internal_name="CozyStudio")
        char = new_project()["character"]
        char.update(id="world-protect-id", name="Clover", internal_name="Clover", season="fall", day=8)
        identity = exported_location_id(place, char)

        # Primary character uses exported location ID for home_map and schedule stop.
        char.update(home_map=identity, home_x=5, home_y=6)
        char["schedule"] = [
            {"id": "s1", "time": "600", "location": identity, "x": "6", "y": "7", "facing": "down", "activity": ""},
            {"id": "s2", "time": "2200", "location": "bed", "x": "", "y": "", "facing": "down", "activity": ""},
        ]

        # Enabled routine protects its tiles (both short and exported IDs); disabled draft routine is ignored even with malformed coords.
        enabled_routine = new_life_record("routines", char)
        enabled_routine.update(
            enabled=True,
            name="Rainy indoor day",
            stops=[
                {"id": "r1", "time": "900", "location": "CozyStudio", "x": 7, "y": 6, "facing": "down", "activity": ""},
                {"id": "r2", "time": "1400", "location": identity, "x": "8", "y": "6", "facing": "left", "activity": ""},
            ],
        )
        enabled_routine["conditions"]["weather"] = "rainy"

        disabled_routine = new_life_record("routines", char)
        disabled_routine.update(
            enabled=False,
            name="Broken draft routine",
            stops=[
                {"id": "d1", "time": "900", "location": "CozyStudio", "x": "", "y": "not-a-number", "facing": "down", "activity": ""},
                {"id": "d2", "time": "1200", "location": "CozyStudio", "x": 3, "y": 5, "facing": "down", "activity": ""},
            ],
        )
        char["life"] = {**normalize_life(), "routines": [enabled_routine, disabled_routine]}

        # Companion also references exported ID in schedule.
        comp_portrait, comp_sprite = _make_sheets(proj / "world_assets" / "cast", romanceable=False)
        companion = new_companion("Pip")
        companion["character"].update(id="comp-pip", season="spring", day=11, home_map="Town", home_x=20, home_y=20)
        companion["character"]["schedule"] = [
            {"id": "cs1", "time": "1000", "location": identity, "x": 9, "y": 7, "facing": "up", "activity": ""},
        ]
        companion["artwork"] = {
            "portrait": comp_portrait.relative_to(proj).as_posix(),
            "sprite": comp_sprite.relative_to(proj).as_posix(),
        }

        world = {**new_world(), "locations": [place], "characters": [companion]}
        compiled = compile_world(world, char, proj)
        designs_patch = next(p for p in compiled["patches"] if p["Target"].endswith("/Designs"))
        protected = designs_patch["Entries"][identity]["protected_tiles"]

        self.assertIn([5, 6], protected)
        self.assertIn([6, 7], protected)
        self.assertIn([7, 6], protected)
        self.assertIn([8, 6], protected)
        self.assertIn([9, 7], protected)
        self.assertNotIn([3, 5], protected)

    def test_scene_preview_renders_home_designed_interior_and_thumbnails_to_max_map_size(self):
        proj = self.root / "scene_home"
        place = self._make_interior_place(proj, name="Sunlit Loft", internal_name="SunlitLoft")
        doc = new_project()
        doc["character"].update(id="scene-home-id", name="Mira", internal_name="Mira")
        doc["world"] = {**new_world(), "locations": [place]}
        project_file = save_project(doc, proj / "character.json")
        exported_id = exported_location_id(place, doc["character"])

        full = load_scene_map(doc, project_file, "SunlitLoft", max_map_size=4096)
        self.assertIsNotNone(full["image"])
        self.assertEqual(full["warning"], "")
        self.assertEqual(full["source"], "Your Home design")
        self.assertEqual(full["location_label"], "Sunlit Loft")
        self.assertEqual(full["map_size"], (place["interior"]["width"], place["interior"]["height"]))
        self.assertEqual(full["image"].size, (place["interior"]["width"] * 16, place["interior"]["height"] * 16))

        thumb = load_scene_map(doc, project_file, exported_id, max_map_size=96)
        self.assertIsNotNone(thumb["image"])
        self.assertEqual(thumb["warning"], "")
        self.assertEqual(thumb["map_size"], full["map_size"])
        self.assertLessEqual(max(thumb["image"].size), 96)
        self.assertNotEqual(full["cache_key"], thumb["cache_key"])

        # Heart Event staged in the Home-designed room renders via resolve_scene_preview.
        event = new_event(doc["character"])
        event["location"] = "SunlitLoft"
        facade = resolve_scene_preview(doc, project_file, event)
        self.assertIsNotNone(facade["background"])
        self.assertEqual(facade["map_size"], full["map_size"])
        self.assertIn("Your Home design", facade["source_note"])

        # Unsaved project without project_file returns a clean warning instead of crashing.
        unsaved = load_scene_map(doc, None, "SunlitLoft")
        self.assertIsNone(unsaved["image"])
        self.assertTrue(unsaved["warning"])

    def test_place_references_and_rename_include_primary_and_companion_dialogue_triggers(self):
        char = new_project()["character"]
        char.update(id="place-dlg-id", name="Mira", internal_name="Mira")
        cottage = {**new_location(), "name": "Cottage", "internal_name": "Cottage"}
        back = {**new_location(), "name": "Cottage Back", "internal_name": "Cottage_Back"}
        spouse = {**new_location(), "name": "Spouse Room", "internal_name": "Spouse", "spouse_room": True}
        world = {**new_world(), "locations": [cottage, back, spouse]}
        game_id = exported_location_id(cottage, char)

        char["dialogues"] = [
            {"id": "1", "trigger": "Introduction", "text": "Visit Cottage sometime!"},
            {"id": "2", "trigger": "Cottage", "text": "Welcome to Cottage."},
            {"id": "3", "trigger": "Cottage_Mon", "text": "Monday at Cottage."},
            {"id": "4", "trigger": game_id, "text": "Exported exact."},
            {"id": "5", "trigger": f"{game_id}_spring_Fri", "text": "Exported prefix."},
            {"id": "6", "trigger": "Cottage_Back", "text": "Back room exact."},
            {"id": "7", "trigger": "Cottage_Back_Fri", "text": "Back room Friday."},
            {"id": "8", "trigger": "CottageAnnex_Mon", "text": "Unrelated place."},
            {"id": "9", "trigger": "Spouse_Mon", "text": "Spouse room key."},
        ]
        companion = new_companion("Sol")
        companion["character"]["dialogues"] = [
            {"id": "c1", "trigger": "Introduction", "text": "Hi!"},
            {"id": "c2", "trigger": "Cottage_Tue", "text": "Visiting Mira."},
            {"id": "c3", "trigger": f"{game_id}_Wed", "text": "Midweek visit."},
            {"id": "c4", "trigger": "Cottage_Back_Thu", "text": "In the back room."},
        ]
        world["characters"] = [companion]
        before = copy.deepcopy((char, world))

        refs = place_references(cottage, char, world)
        self.assertEqual(
            {ref["field"] for ref in refs},
            {
                "dialogues.1.trigger",
                "dialogues.2.trigger",
                "dialogues.3.trigger",
                "dialogues.4.trigger",
                "world.characters.0.character.dialogues.1.trigger",
                "world.characters.0.character.dialogues.2.trigger",
            },
        )
        self.assertEqual(
            {ref["field"] for ref in place_removal_blockers(cottage, char, world)},
            {ref["field"] for ref in refs},
        )
        self.assertEqual(place_references(spouse, char, world), [])

        updated_char, updated_world = rename_place(char, world, cottage["id"], "Cabin")
        self.assertEqual((char, world), before)
        new_game_id = exported_location_id(updated_world["locations"][0], updated_char)

        self.assertEqual(
            [row["trigger"] for row in updated_char["dialogues"]],
            [
                "Introduction",
                "Cabin",
                "Cabin_Mon",
                new_game_id,
                f"{new_game_id}_spring_Fri",
                "Cottage_Back",
                "Cottage_Back_Fri",
                "CottageAnnex_Mon",
                "Spouse_Mon",
            ],
        )
        self.assertEqual(updated_char["dialogues"][0]["text"], "Visit Cottage sometime!")
        self.assertEqual(updated_char["dialogues"][1]["text"], "Welcome to Cottage.")
        self.assertEqual(
            [row["trigger"] for row in updated_world["characters"][0]["character"]["dialogues"]],
            ["Introduction", "Cabin_Tue", f"{new_game_id}_Wed", "Cottage_Back_Thu"],
        )
        self.assertEqual(place_references(cottage, updated_char, updated_world), [])

    def test_playtest_untested_notes_never_become_stale_after_edits(self):
        doc = new_project()
        doc["character"].update(id="stale-fix-id", name="Rowan", internal_name="Rowan")

        noted = record_playtest(doc, "load", "untested", "Remember to check SMAPI log.")
        noted["character"]["tagline"] = "Edited after saving note."
        load_case = next(c for c in playtest_cases(noted) if c["id"] == "load")
        self.assertFalse(load_case["stale"])
        self.assertEqual(load_case["status"], "untested")
        self.assertEqual(load_case["notes"], "Remember to check SMAPI log.")

        # Passed and failed cases still become stale when content changes.
        for status in ("passed", "failed"):
            with self.subTest(status=status):
                installed = record_install(
                    record_export(doc, "/tmp/mod.zip", b"archive"),
                    "/tmp/Mods/[CP] Rowan",
                    b"archive",
                )
                tested = record_playtest(installed, "load", status, f"Marked {status}.")
                tested["character"]["tagline"] = f"Changed after {status}."
                case = next(c for c in playtest_cases(tested) if c["id"] == "load")
                self.assertTrue(case["stale"])
                self.assertEqual(case["status"], "untested")
                self.assertEqual(case["previous_status"], status)

    def test_interior_furniture_discovery_parses_smapi_json_case_insensitive_ids_and_depth_two(self):
        game = self.root / "Game"
        mods = game / "Mods"

        def write_lib(directory: Path) -> Path:
            lib_dir = directory / "cache" / "library"
            lib_dir.mkdir(parents=True, exist_ok=True)
            path = lib_dir / "library.json"
            path.write_text(json.dumps({"format": "meetcute-interior-library", "version": 1, "definitions": []}), encoding="utf-8")
            return path.resolve()

        # Depth 1 with BOM, JSON5 comments, trailing commas, and case-insensitive meetcute.interiors
        d1 = mods / "MeetCuteCompanion"
        d1.mkdir(parents=True)
        (d1 / "manifest.json").write_text(
            '\ufeff// SMAPI comment\n{\n  "UniqueID": "MEETCUTE.INTERIORS", /* inline */\n  "Version": "0.2.0",\n}\n',
            encoding="utf-8",
        )
        lib_d1 = write_lib(d1)

        # Depth 2 inside a Mods category folder with lowercase pixelheart.interiors
        d2 = mods / "[Interiors]" / "LegacyCompanion"
        d2.mkdir(parents=True)
        (d2 / "manifest.json").write_text(
            '/* block */\n{"UniqueID": "pixelheart.interiors", "Version": "0.2.0",}\n',
            encoding="utf-8",
        )
        lib_d2 = write_lib(d2)

        # Depth 3 should not be discovered (bounded at depth 2)
        d3 = mods / "Cat" / "Sub" / "TooDeep"
        d3.mkdir(parents=True)
        (d3 / "manifest.json").write_text('{"UniqueID": "MeetCute.Interiors"}', encoding="utf-8")
        write_lib(d3)

        # Unrelated mod with its own manifest.json should prune nested directories
        unrelated = mods / "OtherMod"
        unrelated.mkdir(parents=True)
        (unrelated / "manifest.json").write_text('{"UniqueID": "Other.Mod"}', encoding="utf-8")
        nested_in_unrelated = unrelated / "FakeCompanion"
        nested_in_unrelated.mkdir(parents=True)
        (nested_in_unrelated / "manifest.json").write_text('{"UniqueID": "MeetCute.Interiors"}', encoding="utf-8")
        write_lib(nested_in_unrelated)

        found = set(discover_furniture_libraries([game], include_standard_paths=False))
        self.assertEqual(found, {lib_d1, lib_d2})

    def test_event_repeater_minimum_version_uses_semver_comparison(self):
        portrait, sprite = _make_sheets(self.root / "repeater_art", romanceable=True)
        char = new_project()["character"]
        char.update(id="repeater-semver", name="Vera", internal_name="Vera", season="fall", day=8, romanceable=True)
        event = new_event(char)
        event["story"].update(
            stage="ready",
            repeat="daily",
            beats=[{**new_beat("dialogue"), "text": "Good morning, @.$h"}],
        )
        char["events"] = [event]

        cases = [
            ("6.5.8-beta.1", "6.5.8"),
            ("6.5.8-rc.2", "6.5.8"),
            ("6.5.7", "6.5.8"),
            ("", "6.5.8"),
            ("6.5.8", "6.5.8"),
            ("6.5.9-beta.1", "6.5.9-beta.1"),
            ("7.0.0", "7.0.0"),
        ]
        for authored_version, expected_version in cases:
            with self.subTest(authored_version=authored_version):
                world = {
                    **new_world(),
                    "dependencies": [
                        {"id": "misscoriel.eventrepeater", "minimum_version": authored_version, "required": False},
                    ],
                }
                blob = build_mod_archive(char, portrait, sprite, world=world, project_root=self.root)
                with zipfile.ZipFile(io.BytesIO(blob)) as archive:
                    manifest = json.loads(archive.read("[CP] Vera/manifest.json"))
                entry = next(d for d in manifest["Dependencies"] if d["UniqueID"].casefold() == "misscoriel.eventrepeater")
                self.assertTrue(entry["IsRequired"])
                self.assertEqual(entry["MinimumVersion"], expected_version)

    def test_pixel_document_undo_label_tracks_open_edits_and_clamps_floating_moves(self):
        red = (220, 40, 40, 255)
        blue = (40, 80, 220, 255)
        doc = PixelDocument.blank(6, 6)
        self.assertIsNone(doc.undo_label)

        # Open paste on empty undo stack exposes "Paste" undo_label.
        doc.paste(Image.new("RGBA", (2, 2), blue), 0, 0)
        self.assertTrue(doc.can_undo)
        self.assertEqual(doc.undo_label, "Paste")
        doc.cancel_floating()
        self.assertIsNone(doc.undo_label)

        # Commit a Fill, then start an open Pencil edit and a floating Move.
        doc.begin_edit("Fill")
        doc.paint(rectangle_mask(0, 0, 1, 1, filled=True, bounds=(6, 6)), red)
        doc.commit_edit()
        self.assertEqual(doc.undo_label, "Fill")

        doc.begin_edit("Pencil")
        self.assertEqual(doc.undo_label, "Pencil")
        doc.cancel_edit()
        self.assertEqual(doc.undo_label, "Fill")

        doc.set_selection((0, 0, 2, 2))
        doc.lift_selection()
        self.assertEqual(doc.undo_label, "Move")

        # Dragging far off-canvas in every direction keeps at least 1 pixel on-canvas and selection non-None.
        doc.move_floating(50, 50)
        self.assertTrue(doc.floating)
        self.assertEqual(doc.selection, (5, 5, 6, 6))
        self.assertEqual(doc.flatten().getpixel((5, 5)), red)

        doc.move_floating(-100, -100)
        self.assertTrue(doc.floating)
        self.assertEqual(doc.selection, (0, 0, 1, 1))
        self.assertEqual(doc.flatten().getpixel((0, 0)), red)

        # Moving back inward recovers smoothly and undo cancels the active Move.
        doc.move_floating(2, 2)
        self.assertEqual(doc.selection, (1, 1, 3, 3))
        self.assertTrue(doc.undo())
        self.assertFalse(doc.floating)
        self.assertEqual(doc.undo_label, "Fill")
        self.assertEqual(doc.flatten().getpixel((0, 0)), red)

        # Pasting completely off-canvas also clamps so at least 1 pixel stays on-canvas.
        doc.paste(Image.new("RGBA", (2, 2), blue), 40, 40)
        self.assertTrue(doc.floating)
        self.assertEqual(doc.selection, (5, 5, 6, 6))
        doc.cancel_floating()

        doc.paste(Image.new("RGBA", (2, 2), blue), -40, -40)
        self.assertTrue(doc.floating)
        self.assertEqual(doc.selection, (0, 0, 1, 1))
        doc.cancel_floating()

    def test_reserved_season_place_names_rejected_and_orphan_life_source_history_validated(self):
        from meetcute_core.projects import new_project
        from meetcute_core.world import new_location, new_world, world_character, world_issues

        doc = new_project()
        ch = doc["character"]
        ch.update(
            name="Ada",
            internal_name="Ada",
            dialogues=[
                {"id": "d1", "trigger": "spring_Mon", "text": "Hi"},
                {"id": "d2", "trigger": "spring_12", "text": "Day 12"},
            ],
            schedule=[{"id": "1", "time": "06:00", "location": "Town", "x": 10, "y": 10, "facing": "down", "activity": ""}],
        )
        world = new_world()
        loc = new_location()
        loc["name"] = "Hot Spring"
        loc["internal_name"] = "spring"
        loc["entrance"]["confirmed"] = True
        world["locations"].append(loc)
        self.assertTrue(any(i["level"] == "error" and "internal_name" in i["field"] for i in world_issues(world, ch)))
        self.assertEqual([d["trigger"] for d in world_character(ch, world)["dialogues"]], ["spring_Mon", "spring_12"])

        with tempfile.TemporaryDirectory() as tmp:
            portrait = Path(tmp) / "p.png"
            sprite = Path(tmp) / "s.png"
            Image.new("RGBA", (128, 192), (255, 0, 0, 255)).save(portrait)
            Image.new("RGBA", (64, 416), (0, 255, 0, 255)).save(sprite)
            bad = copy.deepcopy(ch)
            bad["life"] = {
                "dialogues": [{
                    "id": "r1", "name": "T", "text": "Hi", "enabled": True,
                    "conditions": {"season": "spring"}, "source_history": ["bad"],
                }],
                "spouse_dialogue": [],
                "routines": [],
            }
            self.assertTrue(any(i["level"] == "error" and "source" in i["field"] for i in validate_character(bad, portrait, sprite)))


if __name__ == "__main__":
    unittest.main()
