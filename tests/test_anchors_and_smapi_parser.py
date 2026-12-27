"""Unit tests for meetcute_core.anchors and meetcute_core.smapi_log_parser."""
from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
import unittest

from meetcute_core import anchors as anchors_mod
from meetcute_core import smapi_log_parser as parser_mod
from meetcute_core.anchors import (
    ANCHOR_SCHEMES,
    StudioAnchor,
    build_studio_anchor,
    extract_log_name_anchor,
    format_log_name,
    format_patch_log_name,
    parse_studio_anchor,
)
from meetcute_core.smapi_log_parser import (
    ParsedSmapiLog,
    SmapiDiagnostic,
    analyze_latest_smapi_log,
    parse_smapi_log_for_mod,
)


class AnchorGrammarTests(unittest.TestCase):
    def test_pure_python_zero_qt_imports(self) -> None:
        for mod in (anchors_mod, parser_mod):
            src = Path(mod.__file__).read_text(encoding="utf-8")
            self.assertNotIn("PySide6", src)
            self.assertNotIn("QtWidgets", src)
            self.assertNotIn("QtGui", src)

    def test_all_12_canonical_schemes_and_additive_subtargets_parse(self) -> None:
        self.assertEqual(len(ANCHOR_SCHEMES), 12)
        cases = (
            ("story:", "story", "story", "gallery", "", "", ()),
            (
                "story:event:ev_4h:step:4:scene:1:branch:stay:beat:b2:sub:opt1:sb3:cue:c4:tab:test",
                "story",
                "story",
                "studio",
                "ev_4h",
                "event",
                (
                    ("step", "4"),
                    ("scene", "1"),
                    ("branch", "stay"),
                    ("beat", "b2"),
                    ("sub_opt", "opt1"),
                    ("sub_beat", "sb3"),
                    ("cue", "c4"),
                    ("tab", "test"),
                ),
            ),
            (
                "story:asset-gen:outfit_portrait:coat_1:event:ev_4h",
                "story",
                "story",
                "studio",
                "coat_1",
                "asset-gen",
                (("asset_kind", "outfit_portrait"), ("event", "ev_4h")),
            ),
            ("story:4", "story", "story", "gallery", "", "milestone", (("hearts", "4"),)),
            ("story:4:ev_pier", "story", "story", "studio", "ev_pier", "event", (("hearts", "4"),)),
            (
                "story:6:ev_pier:beat_3",
                "story",
                "story",
                "studio",
                "ev_pier",
                "event",
                (("hearts", "6"), ("beat", "beat_3")),
            ),
            ("routine:", "routine", "schedule", "daily", "", "", ()),
            ("routine:daily", "routine", "schedule", "daily", "", "", ()),
            ("routine:rule:spring_Mon:stop:2", "routine", "schedule", "daily", "spring_Mon", "rule", (("stop", "2"),)),
            ("routine:special:green_rain", "routine", "schedule", "special", "green_rain", "special", ()),
            ("routine:special:resort", "routine", "schedule", "special", "resort", "special", ()),
            ("routine:special:homes", "routine", "schedule", "special", "homes", "special", ()),
            ("routine:animation:maren_read", "routine", "schedule", "daily", "maren_read", "animation", ()),
            ("festival:list", "festival", "schedule", "festivals", "", "", ()),
            (
                "festival:spring24:year:2:phase:main_event",
                "festival",
                "schedule",
                "festivals",
                "spring24",
                "",
                (("year", "2"), ("phase", "main_event")),
            ),
            ("festival:passive:DesertFestival", "festival", "schedule", "festivals", "DesertFestival", "passive", ()),
            ("festival:vendor", "festival", "schedule", "festivals", "vendor", "vendor", ()),
            ("dialogue:everyday:Mon", "dialogue", "dialogue", "everyday", "Mon", "", ()),
            ("dialogue:reactions:r_rain", "dialogue", "dialogue", "reactions", "r_rain", "", ()),
            ("dialogue:marriage:Indoor_Day_0", "dialogue", "dialogue", "marriage", "Indoor_Day_0", "", ()),
            ("dialogue:gift:AcceptGift_(O)109", "dialogue", "dialogue", "gift_reactions", "AcceptGift_(O)109", "", ()),
            ("dialogue:engagement:1", "dialogue", "dialogue", "marriage", "1", "engagement", ()),
            ("movie:", "movie", "dialogue", "movies", "", "", ()),
            ("movie:fall_movie_0", "movie", "dialogue", "movies", "fall_movie_0", "", ()),
            ("movie:film:horror", "movie", "dialogue", "movies", "horror", "film", ()),
            ("movie:concessions", "movie", "dialogue", "movies", "", "concessions", ()),
            ("movie:invites", "movie", "dialogue", "movies", "", "invites", ()),
            ("gifts:taste:love:74", "gifts", "gifts", "tastes", "74", "taste", (("taste", "love"),)),
            ("gifts:taste:dislike", "gifts", "gifts", "tastes", "", "taste", (("taste", "dislike"),)),
            ("gifts:reaction:love:reply:1", "gifts", "dialogue", "gift_reactions", "love", "reaction", (("reply", "1"),)),
            ("item:", "item", "gifts", "custom_items", "", "", ()),
            ("item:frost_tea", "item", "gifts", "custom_items", "frost_tea", "", ()),
            ("item:frost_tea:recipe", "item", "gifts", "custom_items", "frost_tea", "recipe", ()),
            ("item:frost_tea:paint", "item", "gifts", "custom_items", "frost_tea", "paint", ()),
            ("item:frost_tea:gen", "item", "gifts", "custom_items", "frost_tea", "gen", ()),
            ("mail:", "mail", "letters", "mail", "", "", ()),
            ("mail:tea_letter", "mail", "letters", "mail", "tea_letter", "", ()),
            ("quest:", "quest", "letters", "quests", "", "", ()),
            ("quest:missing_compass", "quest", "letters", "quests", "missing_compass", "", ()),
            ("social", "social", "identity", "social", "", "", ()),
            ("social:", "social", "identity", "social", "", "", ()),
            ("social:Wizard", "social", "identity", "social", "Wizard", "", ()),
            ("social:profile", "social", "identity", "profile", "", "profile", ()),
            ("social:profile:Birthday", "social", "identity", "profile", "Birthday", "profile", ()),
            (
                "artwork:winter:portrait:frame:3",
                "artwork",
                "artwork",
                "winter",
                "portrait",
                "",
                (("variant", "winter"), ("kind", "portrait"), ("frame", "3")),
            ),
            (
                "artwork:beach:sprite",
                "artwork",
                "artwork",
                "beach",
                "sprite",
                "",
                (("variant", "beach"), ("kind", "sprite")),
            ),
            ("home:residence", "home", "home", "home", "", "residence", ()),
            ("home:spouse", "home", "home", "spouse_room", "", "spouse", ()),
            ("home:patio", "home", "home", "spouse_patio", "", "patio", ()),
            ("home:catalogue", "home", "home", "catalogue", "", "catalogue", ()),
            ("home:location:MarenCottage", "home", "home", "home", "MarenCottage", "location", ()),
            ("home:dependency:dep_1", "home", "home", "home", "dep_1", "dependency", ()),
        )
        for uri, scheme, section, subtab, target_id, action, params in cases:
            with self.subTest(uri=uri):
                parsed = parse_studio_anchor(uri)
                self.assertIsInstance(parsed, StudioAnchor)
                self.assertEqual(parsed.scheme, scheme)
                self.assertEqual(parsed.section, section)
                self.assertEqual(parsed.subtab, subtab)
                self.assertEqual(parsed.target_id, target_id)
                self.assertEqual(parsed.action, action)
                self.assertEqual(parsed.params, params)
                self.assertEqual(parsed.raw_uri, uri)
                if params:
                    self.assertEqual(parsed.param(params[0][0]), params[0][1])

    def test_invalid_anchors_return_none(self) -> None:
        bad_uris = (
            None,
            "",
            "   ",
            "unknown:abc",
            "story:event:ev_1",
            "story:event:ev_1:step:0",
            "story:event:ev_1:step:9",
            "story:event:ev_1:step:3:tab:bogus",
            "story:asset:bogus_kind:id_1",
            "routine:special:winter",
            "routine:rule:Mon:stop:-1",
            "festival:spring24:year:3",
            "festival:spring24:phase:after",
            "festival:passive",
            "dialogue:bogus:Mon",
            "dialogue:engagement:2",
            "gifts:taste:adore",
            "gifts:reaction:love:reply:abc",
            "item:frost_tea:delete",
            "mail:a:b",
            "quest:a:b",
            "social:Wizard:extra",
            "artwork:autumn:portrait",
            "artwork:default:icon",
            "artwork:default:portrait:frame:-2",
            "home:garage",
            "home:location",
        )
        for bad in bad_uris:
            with self.subTest(bad=bad):
                self.assertIsNone(parse_studio_anchor(bad))

    def test_build_studio_anchor_and_log_name_tagging(self) -> None:
        self.assertEqual(build_studio_anchor("social"), "social")
        self.assertEqual(build_studio_anchor("mail"), "mail:")
        self.assertEqual(build_studio_anchor("festival", "spring24", "year", 1, "phase", "set_up"),
                         "festival:spring24:year:1:phase:set_up")
        self.assertEqual(build_studio_anchor("item", "frost_tea", "recipe"), "item:frost_tea:recipe")
        self.assertEqual(build_studio_anchor("artwork", "winter", "portrait", "frame", 2),
                         "artwork:winter:portrait:frame:2")

        with self.assertRaises(ValueError):
            build_studio_anchor("unknown")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            build_studio_anchor("item", "frost_tea", "bad_action")
        with self.assertRaises(ValueError):
            build_studio_anchor("festival", "spring24", "year", True)  # type: ignore[arg-type]

        log_name = format_patch_log_name("Maren: Movie reactions", "movie:fall_movie_0")
        self.assertEqual(log_name, "Maren: Movie reactions [MEETC#TE:movie:fall_movie_0]")
        self.assertEqual(extract_log_name_anchor(log_name), "movie:fall_movie_0")

        npc_log_name = format_log_name("MeetCute.Maren_Maren", "Social circle", "social")
        self.assertEqual(npc_log_name, "MeetCute.Maren_Maren: Social circle [MEETC#TE:social]")
        self.assertEqual(extract_log_name_anchor(npc_log_name), "social")

        # Invalid tag followed by valid tag extracts only the valid tag.
        mixed = 'Patch [MEETC#TE:bogus:123] fallback [MEETC#TE:quest:tea_delivery] failed'
        self.assertEqual(extract_log_name_anchor(mixed), "quest:tea_delivery")
        self.assertIsNone(extract_log_name_anchor("No structured tag here"))


class SmapiLogParserTests(unittest.TestCase):
    def test_stage1_structured_log_name_tags_and_entry_refinement(self) -> None:
        log = "\n".join([
            '[12:00:01 INFO SMAPI] Loaded 1 content packs: [CP] Maren',
            '[12:00:05 ERROR Content Patcher] Can\'t apply data patch "Maren: Mailbox letters [MEETC#TE:mail:] > entry #MeetCute.Maren_mail_tea_invite" to Data/mail: invalid format.',
            '[12:00:06 ERROR Content Patcher] Can\'t apply data patch "Maren: Quests [MEETC#TE:quest:] > entry #MeetCute.Maren_quest_compass" to Data/Quests: missing field.',
            '[12:00:07 ERROR Content Patcher] Can\'t apply data patch "Maren: Items [MEETC#TE:item:] > entry #MeetCute.Maren_frost_tea" to Data/Objects: bad sprite index.',
            '[12:00:08 ERROR Content Patcher] Can\'t apply data patch "Maren: Events [MEETC#TE:story:] > entry #MeetCute.Maren_ev_pier/f Maren 1000" to Data/Events/Beach: syntax error.',
            '[12:00:09 WARN Content Patcher] Can\'t apply data patch "Maren: Social [MEETC#TE:social]" to Data/Characters: duplicate entry.',
            '[12:00:10 ERROR Content Patcher] Can\'t apply data patch "OtherMod: Unrelated" to Data/Objects: boom.',
        ])
        character = {"events": [{"id": "ev_pier", "name": "Rainy Pier"}]}
        diags = parse_smapi_log_for_mod(
            log,
            mod_id="MeetCute.Maren",
            npc_internal_name="Maren",
            character=character,
        )
        self.assertEqual(len(diags), 5)
        self.assertIsInstance(diags[0], SmapiDiagnostic)
        self.assertEqual(diags[0].studio_anchor, "mail:tea_invite")
        self.assertEqual(diags[0].patch_name, "Maren: Mailbox letters")
        self.assertEqual(diags[1].studio_anchor, "quest:compass")
        self.assertEqual(diags[2].studio_anchor, "item:frost_tea")
        self.assertEqual(diags[3].studio_anchor, "story:event:ev_pier:step:5:tab:test")
        self.assertEqual(diags[4].studio_anchor, "social")
        self.assertEqual(diags[4].severity, "warning")

    def test_stage2_verbatim_cp_and_smapi_patterns_map_all_target_assets(self) -> None:
        samples = [
            (
                '[12:01:00 ERROR Content Patcher] Can\'t apply load "Maren: Object atlas" to Mods/MeetCute.Maren/Objects: the FromFile file \'assets/objects.png\' doesn\'t exist.',
                "item:",
                "objects.png",
            ),
            (
                '[12:01:01 ERROR Content Patcher] Can\'t apply data patch "Maren: Events" to Data/Events/Town: invalid target.',
                "story:",
                "Data/Events/Town",
            ),
            (
                '[12:01:02 ERROR Content Patcher] Can\'t apply data patch "Maren: Flower Dance" to Data/Festivals/spring24: invalid entry.',
                "festival:spring24",
                "Data/Festivals/spring24",
            ),
            (
                '[12:01:03 ERROR Content Patcher] Can\'t apply data patch "Maren: Movies" to Data/MoviesReactions: bad reaction.',
                "movie:",
                "Data/MoviesReactions",
            ),
            (
                '[12:01:04 ERROR Content Patcher] Can\'t apply data patch "Maren: Snacks" to Data/ConcessionTastes: bad tag.',
                "movie:concessions",
                "Data/ConcessionTastes",
            ),
            (
                '[12:01:05 ERROR Content Patcher] Can\'t apply data patch "Maren: Cooking" to Data/CookingRecipes: invalid recipe.',
                "item:",
                "Data/CookingRecipes",
            ),
            (
                '[12:01:06 ERROR Content Patcher] Can\'t apply data patch "Maren: Crafting" to Data/CraftingRecipes: invalid recipe.',
                "item:",
                "Data/CraftingRecipes",
            ),
            (
                '[12:01:07 ERROR Content Patcher] Can\'t apply data patch "Maren: Gifts" to Data/NPCGiftTastes: invalid item.',
                "gifts:taste:love",
                "Data/NPCGiftTastes",
            ),
            (
                '[12:01:08 ERROR Content Patcher] Can\'t apply data patch "Maren: Profile" to Data/Characters: invalid field FriendsAndFamily.',
                "social",
                "Data/Characters",
            ),
            (
                '[12:01:09 ERROR Content Patcher] Can\'t apply data patch "Maren: Profile" to Data/Characters: invalid BirthSeason.',
                "social:profile",
                "Data/Characters",
            ),
            (
                '[12:01:10 ERROR Content Patcher] Can\'t apply load "Maren: Dialogue" to Characters/Dialogue/MeetCute.Maren_Maren: invalid JSON.',
                "dialogue:everyday",
                "JSON",
            ),
            (
                '[12:01:11 ERROR Content Patcher] Can\'t apply load "Maren: Schedule" to Characters/schedules/MeetCute.Maren_Maren: invalid target.',
                "routine:daily",
                "Characters/schedules/MeetCute.Maren_Maren",
            ),
            (
                '[12:01:12 ERROR SMAPI] Failed loading asset \'Portraits/MeetCute.Maren_Maren_Winter\' for [CP] Maren.',
                "artwork:winter:portrait",
                "Portraits/MeetCute.Maren_Maren_Winter",
            ),
            (
                '[12:01:13 ERROR SMAPI] Mod crashed when loading asset \'Characters/MeetCute.Maren_Maren_Beach\'.',
                "artwork:beach:sprite",
                "Characters/MeetCute.Maren_Maren_Beach",
            ),
            (
                '[12:01:14 ERROR Content Patcher] Can\'t apply map patch "Maren: Home" to Maps/MeetCute.Maren_Cottage: missing tilesheet.',
                "home:residence",
                "Maps/MeetCute.Maren_Cottage",
            ),
            (
                '[12:01:15 ERROR game] Letter \'MeetCute.Maren_mail_tea_recipe\' has unknown cooking recipe \'Herbal_Tea\'.',
                "mail:tea_recipe",
                "spaces",
            ),
            (
                '[12:01:16 ERROR game] Trigger action \'MeetCute.Maren_trigger_mail_tea_recipe\' has action string \'AddMail Current MeetCute.Maren_mail_tea_recipe\' which couldn\'t be applied.',
                "mail:tea_recipe",
                "Delivery trigger",
            ),
            (
                '[12:01:17 ERROR game] Quest \'MeetCute.Maren_quest_brook\' could not be parsed: quest type \'Fishing\' doesn\'t match a known type.',
                "quest:brook",
                "Fishing",
            ),
            (
                '[12:01:18 ERROR game] \'Set-Up_additionalCharacters\' festival field has invalid additional character entry \'MeetCute.Maren_Maren 999 999 2\': out of bounds (spring13).',
                "festival:spring13",
                "tile coordinates",
            ),
            (
                '[12:01:19 ERROR game] Event \'MeetCute.Maren_ev_harbor\' has invalid command \'badCmd\'.',
                "story:",
                "Heart Event",
            ),
            (
                '[12:01:20 ERROR SMAPI]    - [CP] Maren 1.0.0 because its content.json couldn\'t be parsed:\n   Newtonsoft.Json.JsonReaderException: Unexpected token at line 12.',
                "",
                "parse a JSON file",
            ),
        ]
        for line, expected_anchor, expected_phrase in samples:
            with self.subTest(expected_anchor=expected_anchor, line=line[:65]):
                diags = parse_smapi_log_for_mod(line, mod_id="MeetCute.Maren", npc_internal_name="Maren")
                self.assertEqual(len(diags), 1, f"Expected 1 diagnostic for: {line}")
                self.assertEqual(diags[0].studio_anchor, expected_anchor)
                self.assertIn(expected_phrase.lower(), diags[0].explanation.lower())
                if expected_anchor:
                    self.assertIsNotNone(parse_studio_anchor(expected_anchor))

    def test_analyze_latest_smapi_log_delegates_to_playtesting(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="meetcute-smapi-parser-"))
        self.addCleanup(shutil.rmtree, tmp, True)

        # Missing log returns found=False cleanly.
        missing = analyze_latest_smapi_log(None, "MeetCute.Alder", home=tmp)
        self.assertIsInstance(missing, ParsedSmapiLog)
        self.assertFalse(missing.found)
        self.assertEqual(missing.diagnostics, ())

        # Standard macOS/Linux ErrorLogs path read via playtesting.read_latest_smapi_log_for_mod.
        err_dir = tmp / ".config" / "StardewValley" / "ErrorLogs"
        err_dir.mkdir(parents=True)
        log_file = err_dir / "SMAPI-latest.txt"
        log_file.write_text(
            "\n".join([
                '[10:00:00 INFO SMAPI] Loaded [CP] Alder',
                '[10:00:01 ERROR Content Patcher] Can\'t apply data patch "Alder: Movies [MEETC#TE:movie:concessions]" to Data/ConcessionTastes: invalid tag.',
                '[10:00:02 WARN Content Patcher] Patch error: Alder: Rain rule [MEETC#TE:routine:rule:rain] failed on context update.',
            ]),
            encoding="utf-8",
        )
        parsed = analyze_latest_smapi_log(None, "MeetCute.Alder", npc_internal_name="Alder", home=tmp, platform="darwin")
        self.assertTrue(parsed.found)
        self.assertEqual(parsed.log_path, log_file)
        self.assertEqual(parsed.error_count, 1)
        self.assertEqual(parsed.warning_count, 1)
        self.assertEqual([d.studio_anchor for d in parsed.diagnostics], ["movie:concessions", "routine:rule:rain"])


if __name__ == "__main__":
    unittest.main()
