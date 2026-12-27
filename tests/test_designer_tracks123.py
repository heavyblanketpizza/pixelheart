"""Comprehensive Wave 3B-2 tests for Tracks 1, 2 & 3 AI Designer tools, WorkspaceContext, and hard schema gates."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from meetcute_core.custom_items import compile_custom_items_patches, parse_custom_items, parse_custom_recipes
from meetcute_core.dialogue_keys import parse_trigger
from meetcute_core.game_scene_assets import discover_game_root
from meetcute_core.gift_reactions import is_gift_dialogue
from meetcute_core.interiors import ensure_doorway, new_interior
from meetcute_core.mail_quests import compile_mail_and_quest_patches, parse_mail_letters, parse_story_quests
from meetcute_core.movies_festivals import compile_movie_patches, parse_movie_tastes
from meetcute_core.pixel_sheets import encode_png, open_png
from meetcute_core.projects import import_artwork, new_project, save_project
from meetcute_core.routine import parse_routine
from meetcute_core.routine_compiler import compile_routine_pack
from meetcute_core.social_circle import compile_friends_and_family, parse_social_circle
from meetcute_core.story import exported_mod_id
from meetcute_core.world import exported_location_id, new_location, new_world
from meetcute_designer.anthropic_provider import anthropic_request
from meetcute_designer.artwork import ARTWORK_KINDS, ITEM_ARTWORK_KINDS, artwork_request, prepare_artwork
from meetcute_designer.artwork_tool import (
    ARTWORK_TOOL,
    ArtworkRequest,
    resolve_artwork_target,
    resolve_custom_item_artwork_target,
)
from meetcute_designer.context import (
    WORKSPACE_HEADING,
    StudioAnchor,
    WorkspaceContext,
    build_asset_anchor,
    build_story_anchor,
    build_studio_anchor,
    format_workspace_context,
    parse_story_anchor,
    parse_studio_anchor,
)
from meetcute_designer.google_provider import google_request_body
from meetcute_designer.mcp import INSTRUCTIONS
from meetcute_designer.openai_provider import openai_request_body
from meetcute_designer.prompts import ARTWORK_SYSTEM_PROMPT, SYSTEM_PROMPT
from meetcute_designer.providers import Text, Turn
from meetcute_designer.summary import DETAIL_SECTIONS, character_summary, summarize, summarize_detail
from meetcute_designer.tools import ToolContext, ToolError, run_tool, tool_specs
from meetcute_designer.tools.routine import known_places
from meetcute_designer.tools.events import TOOLS as EVENT_TOOLS
from tests.test_designer_events_v2 import _assert_all_objects_strict, _object_nesting, _semantic_schema_depth


TRACK23_TOOL_NAMES = (
    "manage_movies_and_social",
    "manage_festivals",
    "manage_mail_and_quests",
    "manage_custom_items",
    "audit_character_voice",
)


def _sample_character(name: str = "Maren", internal_name: str = "Maren") -> dict:
    doc = new_project()
    doc["character"]["name"] = name
    doc["character"]["internal_name"] = internal_name
    return doc


class HardSchemaBudgetAndStrictProviderGateTests(unittest.TestCase):
    """Hard gate: all 25 tools < 55,000 B std JSON, 7 Heart Event tools < 25,000 B, depth <= 6, obj <= 3, 0 $ref, strict OAI/Ant/Gem."""

    def test_all_25_tools_pass_budget_depth_ref_and_provider_strict_gates(self):
        all_tools = [*tool_specs(), ARTWORK_TOOL]
        self.assertEqual(len(all_tools), 25)
        names = [sp.name for sp in all_tools]
        for expected in TRACK23_TOOL_NAMES:
            self.assertIn(expected, names)
        self.assertIn("custom_item", ARTWORK_KINDS)
        self.assertIn("custom_item", ITEM_ARTWORK_KINDS)

        total_std_bytes = 0
        max_depth = 0
        max_obj = 0
        for spec in all_tools:
            serialized = json.dumps(spec.input_schema)
            total_std_bytes += len(serialized.encode("utf-8"))
            max_depth = max(max_depth, _semantic_schema_depth(spec.input_schema))
            max_obj = max(max_obj, _object_nesting(spec.input_schema))
            self.assertNotIn("$ref", serialized, f"{spec.name} contains $ref")
            _assert_all_objects_strict(self, spec.input_schema, spec.name)

        event_std_bytes = sum(len(json.dumps(sp.input_schema).encode("utf-8")) for sp, _ in EVENT_TOOLS)
        self.assertLess(total_std_bytes, 55_000, f"All 25 tools std JSON {total_std_bytes} >= 55,000 B")
        self.assertLess(event_std_bytes, 25_000, f"7 Heart Event tools std JSON {event_std_bytes} >= 25,000 B")
        self.assertLessEqual(max_depth, 6, f"Max semantic depth {max_depth} > 6")
        self.assertLessEqual(max_obj, 3, f"Max object nesting {max_obj} > 3")

        turns = [Turn("user", [Text("Build Maren's festivals, movies, mail, quests, and signature tea.")])]
        oai = openai_request_body("gpt-6.3-astra", SYSTEM_PROMPT, all_tools, turns)
        ant = anthropic_request("claude-opus-5-5", SYSTEM_PROMPT, all_tools, turns)
        gem = google_request_body("gemini-4-neon", SYSTEM_PROMPT, all_tools, turns)
        self.assertEqual(len(oai["tools"]), 25)
        self.assertTrue(all(t["strict"] is True for t in oai["tools"]))
        self.assertEqual(len(ant["tools"]), 25)
        self.assertTrue(all(t["strict"] is True for t in ant["tools"]))
        self.assertEqual(len(gem["tools"][0]["functionDeclarations"]), 25)

    def test_prompts_and_mcp_document_all_new_tools_and_1615_rules(self):
        for tool_name in TRACK23_TOOL_NAMES:
            self.assertIn(tool_name, SYSTEM_PROMPT)
            self.assertIn(tool_name, INSTRUCTIONS)
        self.assertIn("custom_item", ARTWORK_SYSTEM_PROMPT)
        self.assertIn("Fishing", SYSTEM_PROMPT)
        self.assertIn("Fishing", INSTRUCTIONS)
        self.assertIn("FriendsAndFamily", SYSTEM_PROMPT)
        self.assertIn("FriendsAndFamily", INSTRUCTIONS)


class ExtendedWorkspaceContextAndAnchorReExportTests(unittest.TestCase):
    def test_reexports_12_scheme_anchors_alongside_legacy_story_anchors(self):
        uri = build_studio_anchor("festival", "spring24", "year", 2, "phase", "main_event")
        self.assertEqual(uri, "festival:spring24:year:2:phase:main_event")
        parsed = parse_studio_anchor(uri)
        self.assertIsInstance(parsed, StudioAnchor)
        self.assertEqual((parsed.scheme, parsed.section, parsed.subtab, parsed.target_id), ("festival", "schedule", "festivals", "spring24"))
        self.assertEqual((parsed.param("year"), parsed.param("phase")), ("2", "main_event"))

        story_uri = build_story_anchor("ev-maren", step=3, beat_id="b-1")
        self.assertEqual(parse_story_anchor(story_uri).beat_id, "b-1")
        asset_uri = build_asset_anchor("asset-gen", "prop", "prop-lantern")
        self.assertEqual(parse_story_anchor(asset_uri).asset_id, "prop-lantern")

    def test_workspace_context_formats_all_ten_sections_concisely(self):
        cases = (
            (
                WorkspaceContext(section="identity", subtab="social", birthday_summary="Fall 12", social_circle_count=4, selected_social_npc="Gus"),
                ("Section: About them · social", "Birthday: Fall 12", "Social circle: 4", "Selected villager: Gus"),
            ),
            (
                WorkspaceContext(section="dialogue", subtab="movies", dialogue_coverage="8/8 everyday", selected_dialogue_key="Mon", selected_dialogue_label="Monday", selected_movie_id="fall_movie_0"),
                ("Section: Conversations · movies", "Coverage: 8/8 everyday", "Monday (Mon)", "Movie: fall_movie_0"),
            ),
            (
                WorkspaceContext(section="schedule", subtab="festivals", routine_mode="v2", selected_rule_key="rain", selected_rule_name="Rainy day", selected_stop_index=1, selected_festival_id="spring24", selected_festival_year=2, selected_festival_phase="main_event"),
                ("Section: Daily routine · festivals", "Mode: v2", "Rainy day [rain] · stop #2", "Festival: spring24 · Year 2 · main_event"),
            ),
            (
                WorkspaceContext(section="gifts", subtab="custom_items", gift_summary="6 loved", selected_custom_item_id="item-1", selected_custom_item_name="Herbal Tea", custom_item_count=2),
                ("Section: Gifts · custom_items", "6 loved · 2 signature items", "Selected item: Herbal Tea (id: item-1)"),
            ),
            (
                WorkspaceContext(section="letters", subtab="mail", selected_mail_id="tea_invite", selected_quest_id="herbs_q", mail_count=3, quest_count=2),
                ("Section: Letters & quests · mail", "3 letters · 2 quests", "Mail: tea_invite", "Quest: herbs_q"),
            ),
            (
                WorkspaceContext(section="artwork", subtab="winter", artwork_kind="sprite", artwork_frame_count=56),
                ("Section: Portraits & sprites · winter", "Sheet: sprite · 56 frames"),
            ),
            (
                WorkspaceContext(section="home", subtab="home", active_location_id="MarenHouse", active_room_name="Tea Parlor", placed_furniture_count=12),
                ("Section: Home · home", "Location: MarenHouse · Room: Tea Parlor · 12 placed items"),
            ),
            (
                WorkspaceContext(section="export", subtab="playtest", export_error_count=1, export_warning_count=2, smapi_error_count=3, selected_playtest_id="ev-2h"),
                ("Section: Play in Stardew · playtest", "1 error · 2 warnings · 3 SMAPI errors", "Playtest target: ev-2h"),
            ),
            (
                WorkspaceContext(section="overview"),
                ("Section: Overview",),
            ),
        )
        for ws, expected_tokens in cases:
            with self.subTest(section=ws.section):
                rendered = format_workspace_context(ws)
                self.assertTrue(rendered.startswith(WORKSPACE_HEADING))
                self.assertLessEqual(len(rendered.splitlines()), 12)
                for tok in expected_tokens:
                    self.assertIn(tok, rendered)


class RoutineV2AndMapGeometryWalkabilityTests(unittest.TestCase):
    def test_plan_routine_warns_on_oob_tile_with_nearest_walkable_and_stop_anchor(self):
        doc = _sample_character("Alder", "Alder")
        outcome = run_tool("plan_routine", doc, {
            "stops": [
                {"time": "900", "location": "Town", "x": 32, "y": 62, "facing": "down", "activity": "square", "dialogue": "Fresh air!$h"},
                {"time": "1400", "location": "FishShop", "x": 500, "y": 500, "facing": "left", "activity": "out of bounds", "dialogue": None},
            ],
        })
        self.assertIn("Walkability warning", outcome.message)
        self.assertIn("out_of_bounds", outcome.message)
        self.assertIn("nearest walkable", outcome.message)
        self.assertEqual(outcome.receipt["anchor"], "routine:rule:spring:stop:1")
        self.assertIsNotNone(parse_studio_anchor(outcome.receipt["anchor"]))
        pack = parse_routine(outcome.document["character"]["routine"])
        spring = pack.rule_by_key("spring")
        self.assertEqual(spring.stops[0].dialogue_text, "Fresh air!$h")

    def test_plan_conditional_routine_native_keys_green_rain_passive_festival_and_goto(self):
        doc = _sample_character("Clara", "Clara")
        green = run_tool("plan_conditional_routine", doc, {
            "when": {"weather": "green_rain"},
            "stops": [{"time": "800", "location": "Saloon", "x": None, "y": None, "facing": "up", "activity": "shelter", "dialogue": None}],
            "goto_key": None,
            "name": None,
            "remove": None,
        })
        self.assertEqual(green.receipt["anchor"], "routine:rule:GreenRain")
        df1 = run_tool("plan_conditional_routine", green.document, {
            "when": {"passive_festival": "DesertFestival", "passive_festival_day": 1},
            "stops": [{"time": "1000", "location": "Desert", "x": 26, "y": 26, "facing": "down", "activity": "browse", "dialogue": None}],
            "goto_key": None,
            "name": "Desert Day 1",
            "remove": None,
        })
        self.assertEqual(df1.receipt["anchor"], "routine:rule:DesertFestival_1")
        df2 = run_tool("plan_conditional_routine", df1.document, {
            "when": {"passive_festival": "DesertFestival", "passive_festival_day": 2},
            "stops": [],
            "goto_key": "DesertFestival_1",
            "name": "Desert Day 2",
            "remove": None,
        })
        self.assertEqual(df2.receipt["anchor"], "routine:rule:DesertFestival_2")
        self.assertIn("GOTO DesertFestival_1", df2.receipt["detail"])

        pack = parse_routine(df2.document["character"]["routine"])
        compiled = compile_routine_pack(df2.document["character"], pack, npc_id="Clara", mod_id="Test.Clara")
        self.assertIn("GreenRain", compiled.schedule_entries)
        self.assertIn("DesertFestival_1", compiled.schedule_entries)
        self.assertEqual(compiled.schedule_entries["DesertFestival_2"], "GOTO DesertFestival_1")

    def test_plan_routine_accepts_prefixed_custom_interior_ids_and_validates_tier3_geometry(self):
        doc = _sample_character("Maren", "Maren")
        doc["world"] = new_world()
        home = new_location()
        home["name"] = "Maren's Cottage"
        home["internal_name"] = "MarenHome"
        home["interior"] = ensure_doorway(new_interior("residence"))
        spouse = new_location()
        spouse["name"] = "Maren's Spouse Room"
        spouse["internal_name"] = "MarenSpouse"
        spouse["spouse_room"] = True
        doc["world"]["locations"] = [home, spouse]

        exported_id = exported_location_id(home, doc["character"])
        places = known_places(doc)
        self.assertIn("MarenHome", places)
        self.assertIn(exported_id, places)
        self.assertNotIn("MarenSpouse", places)

        for variant in (
            exported_id,
            "MeetCute_deadbeef01_MarenHome",
            "Pixelheart_cafebabe02_MarenHome",
            "Author.MarenMod_MarenHome",
        ):
            with self.subTest(location=variant):
                out = run_tool("plan_routine", doc, {
                    "stops": [
                        {"time": "700", "location": variant, "x": None, "y": None, "facing": "down", "activity": "morning tea", "dialogue": None},
                        {"time": "1200", "location": variant, "x": 500, "y": 500, "facing": "right", "activity": "oob check", "dialogue": None},
                    ],
                })
                self.assertIn("Walkability warning", out.message)
                self.assertIn("out_of_bounds", out.message)
                pack = parse_routine(out.document["character"]["routine"])
                spring = pack.rule_by_key("spring")
                self.assertIsNotNone(spring)
                self.assertEqual(spring.stops[0].location, variant)
                self.assertLess(spring.stops[0].x, home["interior"]["width"])
                self.assertLess(spring.stops[0].y, home["interior"]["height"])

        cond = run_tool("plan_conditional_routine", doc, {
            "when": {"weather": "rainy"},
            "stops": [
                {"time": "900", "location": "Pixelheart_cafebabe02_MarenHome", "x": None, "y": None, "facing": "up", "activity": "rainy reading", "dialogue": None},
            ],
            "goto_key": None,
            "name": "Rainy indoor day",
            "remove": None,
        })
        self.assertEqual(cond.receipt["anchor"], "routine:rule:rain")
        rain_pack = parse_routine(cond.document["character"]["routine"])
        self.assertEqual(rain_pack.rule_by_key("rain").stops[0].location, "Pixelheart_cafebabe02_MarenHome")

        for bad in ("MeetCute_deadbeef01_MarenSpouse", "MeetCute_deadbeef01_Nonexistent"):
            with self.subTest(bad_location=bad):
                with self.assertRaises(ToolError):
                    run_tool("plan_routine", doc, {
                        "stops": [
                            {"time": "900", "location": bad, "x": None, "y": None, "facing": "down", "activity": "bad", "dialogue": None},
                        ],
                    })


class SocialWorldFiveSlimToolsTests(unittest.TestCase):
    def test_manage_movies_and_social_normalizes_my_grammar_and_compiles(self):
        doc = _sample_character("Maren", "Maren")
        doc["character"]["relationships"] = [
            {"id": "rel-gus", "name": "Gus", "relation": "Friend", "description": "Old friend", "story": {"kind": "villager", "target": "Gus"}},
        ]
        outcome = run_tool("manage_movies_and_social", doc, {
            "invite_dialogue": "A movie sounds lovely, @!$h",
            "spouse_invite_dialogue": "Date night at the theater?$l",
            "reject_movie_dialogue": "Not really my kind of film.$s",
            "movie_reactions": [
                {
                    "tag": "fall_movie_0",
                    "response": "love",
                    "before_text": "I brought my sketchbook for Mysterium.",
                    "during_text": "Look at that shadow trick!$u",
                    "during_script": "emote $npc 16",
                    "during_response_point": "mysterium_shadow",
                    "after_text": "Pure theater magic.$h",
                    "whitelist": ["Elliott"],
                    "remove": None,
                },
                {
                    "tag": "love",
                    "response": "love",
                    "before_text": "I can tell I'll love this.",
                    "during_text": None,
                    "during_script": None,
                    "during_response_point": None,
                    "after_text": "Best afternoon all week!$h",
                    "whitelist": None,
                    "remove": None,
                },
            ],
            "concessions": {"loved": ["Jasmine Tea", "Gourmet"], "liked": ["Popcorn"], "disliked": ["Joja"]},
            "social_links": [
                {"npc_id": "Gus", "relation_label": "Tea Buddy", "game_relation": "my mentor", "notes": "Swaps recipes", "export_to_game": True, "remove": None},
                {"npc_id": "Willy", "relation_label": "Harbor Pal", "game_relation": "Friend", "notes": "Dock talks", "export_to_game": True, "remove": None},
            ],
        })
        self.assertIn("Normalized game_relation for Gus", outcome.message)
        self.assertIn("Normalized game_relation for Willy", outcome.message)
        self.assertEqual(outcome.receipt["anchor"], "movie:film:fall_movie_0")
        self.assertIsNotNone(parse_studio_anchor(outcome.receipt["anchor"]))

        movies = parse_movie_tastes(outcome.document["character"]["movies"])
        patches = compile_movie_patches(movies, "Maren")
        self.assertTrue(any(p["Target"] == "Data/MoviesReactions" for p in patches))
        self.assertTrue(any(p["Target"] == "Data/ConcessionTastes" for p in patches))
        self.assertTrue(any(p["Target"] == "Strings/Characters" for p in patches))

        links = parse_social_circle(outcome.document["character"]["relationships"])
        # Existing story outline on Gus preserved!
        gus = next(lk for lk in links if lk.name == "Gus")
        self.assertEqual(gus.story, {"kind": "villager", "target": "Gus"})
        ff = compile_friends_and_family(links, self_npc_ids={"Maren"})
        self.assertEqual(ff, {"Gus": "mentor", "Willy": ""})

        # Self or farmer export rejected cleanly
        with self.assertRaises(ToolError):
            run_tool("manage_movies_and_social", outcome.document, {
                "invite_dialogue": None, "spouse_invite_dialogue": None, "reject_movie_dialogue": None,
                "movie_reactions": None, "concessions": None,
                "social_links": [{"npc_id": "Maren", "relation_label": "Self", "game_relation": "", "notes": None, "export_to_game": True, "remove": None}],
            })

    def test_manage_festivals_checks_walkability_warp_farmers_winter_star_and_compiles(self):
        doc = _sample_character("Alder", "Alder")
        game_root = discover_game_root()
        ctx = ToolContext("test-model", game_root=game_root)
        outcome = run_tool("manage_festivals", doc, {
            "active_festivals": [
                {
                    "festival_id": "spring24",
                    "attends": True,
                    "year": 2,
                    "setup_x": 15,
                    "setup_y": 25,
                    "setup_facing": "down",
                    "main_x": 7,
                    "main_y": 31,
                    "main_facing": "up",
                    "dialogue": "The blossoms smell wonderful this year.$h",
                    "spouse_dialogue": "Save the dance for me, @.$l",
                    "roommate_dialogue": None,
                    "post_event_key": None,
                    "post_event_dialogue": None,
                    "staging_frame": 16,
                },
                {
                    "festival_id": "winter25",
                    "attends": True,
                    "year": 1,
                    "setup_x": 29,
                    "setup_y": 73,
                    "setup_facing": "down",
                    "main_x": None,
                    "main_y": None,
                    "main_facing": None,
                    "dialogue": "Happy Feast of the Winter Star!$h",
                    "spouse_dialogue": None,
                    "roommate_dialogue": None,
                    "post_event_key": "afterWinterStar_Alder",
                    "post_event_dialogue": "Hope you like it!",
                    "staging_frame": None,
                },
            ],
            "flower_dance_can_dance": "auto",
            "winter_star_participant": "TRUE",
            "winter_star_gifts": ["395", "614"],
            "can_visit_island": "TRUE",
            "special_dialogues": [
                {"key": "FlowerDance_Accept", "text": "I'd love to dance with you!$h"},
                {"key": "GreenRain", "text": "The whole valley turned emerald!$u"},
                {"key": "Resort", "text": "Salt air does wonders.$h"},
                {"key": "NightMarket_1", "text": "Look at those lanterns on the water.$h"},
            ],
        }, ctx)
        self.assertIn("Flower Dance warpFarmers warning", outcome.message)
        self.assertIn("Winter Star walkway warning", outcome.message)
        self.assertEqual(outcome.receipt["anchor"], "festival:spring24:year:2:phase:main_event")
        self.assertIsNotNone(parse_studio_anchor(outcome.receipt["anchor"]))

        pack = parse_routine(outcome.document["character"]["routine"])
        self.assertTrue(pack.festivals["spring24"].year2_override)
        self.assertEqual(pack.special_days.green_rain_dialogue_y1, "The whole valley turned emerald!$u")
        self.assertEqual(pack.special_days.resort_dialogues["Resort"], "Salt air does wonders.$h")
        self.assertEqual(pack.special_days.passive_festival_dialogues["NightMarket_1"], "Look at those lanterns on the water.$h")

        compiled = compile_routine_pack(outcome.document["character"], pack, npc_id="Alder", mod_id="Test.Alder")
        self.assertIn("GreenRain", compiled.dialogue_entries)
        self.assertIn("NightMarket_1", compiled.dialogue_entries)
        self.assertTrue(any(p["Target"] == "Data/Festivals/spring24" for p in compiled.patches))

    def test_manage_mail_and_quests_enforces_1615_invariants_and_creates_both_in_one_call(self):
        doc = _sample_character("Clara", "Clara")
        # Create quest + letter attaching that quest in ONE call!
        outcome = run_tool("manage_mail_and_quests", doc, {
            "quests": [
                {
                    "slug": "harbor_tea_leaf",
                    "quest_type": "ItemDelivery",
                    "title": "A Warm Steep",
                    "description": "Clara would love a fresh tea leaf for her evening blend.",
                    "objective": "Bring Clara a Tea Leaves.",
                    "target_npc": "$npc",
                    "target_item_id": "815",
                    "target_location": None,
                    "target_monster": None,
                    "target_building": None,
                    "target_x": None,
                    "target_y": None,
                    "count": 1,
                    "reaction_text": "Just in time for the kettle. Thank you, @!$h",
                    "money_reward": 250,
                    "next_quest_id": None,
                    "can_be_cancelled": True,
                    "start_mode": "mail",
                    "trigger_hearts": None,
                    "enabled": True,
                    "remove": None,
                },
            ],
            "letters": [
                {
                    "slug": "tea_request",
                    "title": "Evening Steep",
                    "body": "Dear {Farmer},\nCould you spare a tea leaf today?\n  - Clara",
                    "background": 0,
                    "text_color": "blue",
                    "attachment_kind": "quest",
                    "attachment_value": "harbor_tea_leaf",
                    "attachment_count": None,
                    "immediate_quest": False,
                    "trigger_kind": "hearts",
                    "trigger_hearts": 2,
                    "trigger_event_id": None,
                    "trigger_season": None,
                    "trigger_day": None,
                    "trigger_min_year": None,
                    "trigger_relationship": "any",
                    "send_same_day": False,
                    "enabled": True,
                    "remove": None,
                },
            ],
        })
        self.assertEqual(outcome.receipt["section"], "letters")
        self.assertEqual(outcome.receipt["anchor"], "mail:tea_request")
        self.assertIsNotNone(parse_studio_anchor(outcome.receipt["anchor"]))

        letters = parse_mail_letters(outcome.document["character"]["mail"])
        quests = parse_story_quests(outcome.document["character"]["quests"])
        patches = compile_mail_and_quest_patches(letters, quests, "Clara")
        targets = [p["Target"] for p in patches]
        self.assertEqual(targets, ["Data/Quests", "Data/mail", "Data/TriggerActions"])
        self.assertIn("%item quest {{ModId}}_quest_harbor_tea_leaf %%", patches[1]["Entries"]["{{ModId}}_mail_tea_request"])

        # Reject broken Fishing quest type
        with self.assertRaises(ToolError) as caught_fish:
            run_tool("manage_mail_and_quests", outcome.document, {
                "letters": None,
                "quests": [{
                    "slug": "bad_fish", "quest_type": "Fishing", "title": "Fish", "description": "Catch", "objective": "Fish",
                    "target_npc": "$npc", "target_item_id": "128", "target_location": None, "target_monster": None,
                    "target_building": None, "target_x": None, "target_y": None, "count": 1, "reaction_text": "",
                    "money_reward": 0, "next_quest_id": None, "can_be_cancelled": True, "start_mode": "manual",
                    "trigger_hearts": None, "enabled": True, "remove": None,
                }],
            })
        self.assertIn("Fishing", str(caught_fish.exception))

        # Reject missing reaction_text on ItemDelivery & raw %item in mail body
        with self.assertRaises(ToolError) as caught_rx:
            run_tool("manage_mail_and_quests", outcome.document, {
                "letters": None,
                "quests": [{
                    "slug": "no_rx", "quest_type": "ItemDelivery", "title": "Bring", "description": "Desc", "objective": "Obj",
                    "target_npc": "$npc", "target_item_id": "815", "target_location": None, "target_monster": None,
                    "target_building": None, "target_x": None, "target_y": None, "count": 1, "reaction_text": "",
                    "money_reward": 0, "next_quest_id": None, "can_be_cancelled": True, "start_mode": "manual",
                    "trigger_hearts": None, "enabled": True, "remove": None,
                }],
            })
        self.assertIn("reaction_text", str(caught_rx.exception))

        with self.assertRaises(ToolError) as caught_raw:
            run_tool("manage_mail_and_quests", outcome.document, {
                "quests": None,
                "letters": [{
                    "slug": "bad_body", "title": "Bad", "body": "Here %item money 50 %%", "background": 0,
                    "text_color": "black", "attachment_kind": "none", "attachment_value": None, "attachment_count": None,
                    "immediate_quest": None, "trigger_kind": "manual", "trigger_hearts": None, "trigger_event_id": None,
                    "trigger_season": None, "trigger_day": None, "trigger_min_year": None, "trigger_relationship": None,
                    "send_same_day": None, "enabled": True, "remove": None,
                }],
            })
        self.assertIn("%item", str(caught_raw.exception))

    def test_manage_custom_items_wires_gifts_recipes_receipt_and_delete_guard(self):
        doc = _sample_character("Maren", "Maren")
        outcome = run_tool("manage_custom_items", doc, {
            "items": [
                {
                    "slug": "frost_tea",
                    "display_name": "Herbal Frost Tea",
                    "description": "A cool mint infusion brewed by Maren.",
                    "category": -7,
                    "item_type": "Cooking",
                    "price": 180,
                    "edibility": 45,
                    "is_drink": True,
                    "buff_duration": 300,
                    "buffs": ["Speed:1", "LuckLevel:1"],
                    "context_tags": ["drink_item", "tea_item"],
                    "gift_taste": "love",
                    "gift_reaction": "You brewed my own frost tea! Perfect temperature.$l",
                    "placeholder_description": "Pale ice-blue porcelain teacup with mint sprig",
                    "remove": None,
                },
            ],
            "recipes": [
                {
                    "item_slug": "frost_tea",
                    "recipe_kind": "cooking",
                    "display_name": "Herbal Frost Tea",
                    "ingredients": ["815 1", "418 1"],
                    "yield_count": 1,
                    "unlock_mode": "mail",
                    "unlock_hearts": None,
                    "station": None,
                    "remove": None,
                },
            ],
        })
        receipt = outcome.receipt
        self.assertEqual(receipt["section"], "gifts")
        self.assertEqual(receipt["anchor"], "item:frost_tea")
        self.assertTrue(receipt["placeholder"])
        self.assertEqual(receipt["item_name"], "Herbal Frost Tea")
        self.assertEqual(receipt["placeholder_description"], "Pale ice-blue porcelain teacup with mint sprig")
        self.assertTrue(receipt["can_generate_art"])
        self.assertTrue(receipt["item_id"])
        self.assertIn("unlock_mode='mail'", outcome.message)

        # Gift taste and item-specific AcceptGift dialogue wired cleanly!
        self.assertIn("{{ModId}}_frost_tea", outcome.document["character"]["gifts"]["love"])
        triggers = {row["trigger"]: row["text"] for row in outcome.document["character"]["dialogues"]}
        self.assertEqual(triggers["AcceptGift_(O){{ModId}}_frost_tea"], "You brewed my own frost tea! Perfect temperature.$l")

        # Recipe exports unlock="none" (never 'f Maren ...' auto-mail trap!)
        items = parse_custom_items(outcome.document["character"]["custom_items"])
        ready_items = [type(it)(**{**it.__dict__, "placeholder": False}) for it in items]
        recipes = parse_custom_recipes(outcome.document["character"]["custom_recipes"])
        patches, _ = compile_custom_items_patches(ready_items, recipes, "Maren")
        cooking_patch = next(p for p in patches if p["Target"] == "Data/CookingRecipes")
        self.assertIn("/none/Herbal Frost Tea", cooking_patch["Entries"]["Herbal Frost Tea"])

        # Delete guard prevents deleting item while recipe still references it
        with self.assertRaises(ToolError) as caught_del:
            run_tool("manage_custom_items", outcome.document, {
                "items": [{"slug": "frost_tea", "display_name": None, "description": None, "category": None, "item_type": None,
                           "price": None, "edibility": None, "is_drink": None, "buff_duration": None, "buffs": None,
                           "context_tags": None, "gift_taste": None, "gift_reaction": None, "placeholder_description": None,
                           "remove": True}],
                "recipes": None,
            })
        self.assertIn("recipe still references it", str(caught_del.exception))

        # Pre-billing custom_item artwork target resolution works by slug AND by ID!
        req_slug = ArtworkRequest.from_input({"kind": "custom_item", "prompt": "Teacup", "variant": "default", "asset_id": "frost_tea"})
        req_id = ArtworkRequest.from_input({"kind": "custom_item", "prompt": "Teacup", "variant": "default", "asset_id": receipt["item_id"]})
        self.assertEqual(resolve_custom_item_artwork_target(outcome.document, req_slug), ("Herbal Frost Tea", (16, 16)))
        self.assertEqual(resolve_artwork_target(outcome.document, req_id), ("Herbal Frost Tea", (16, 16)))

        # artwork_request & prepare_artwork produce transparent 16x16 PNG
        prompt_text, ratio = artwork_request("custom_item", "Blue teacup")
        self.assertEqual(ratio, "1:1")
        self.assertIn("16×16", prompt_text)
        raw_img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        raw_img.paste((90, 170, 220, 255), (12, 12, 52, 52))
        prepared = prepare_artwork(encode_png(raw_img), "custom_item")
        with open_png(prepared) as out_im:
            self.assertEqual(out_im.size, (16, 16))
            self.assertEqual(set(out_im.getchannel("A").get_flattened_data()), {0, 255})

    def test_audit_character_voice_and_extended_read_character_and_summary(self):
        doc = _sample_character("Maren", "Maren")
        doc = run_tool("manage_movies_and_social", doc, {
            "invite_dialogue": "Let's catch a matinee!$h",
            "spouse_invite_dialogue": None,
            "reject_movie_dialogue": None,
            "movie_reactions": [{"tag": "spring_movie_0", "response": "love", "before_text": "Fun!", "during_text": None, "during_script": None, "during_response_point": None, "after_text": None, "whitelist": None, "remove": None}],
            "concessions": {"loved": ["Popcorn"], "liked": [], "disliked": []},
            "social_links": [{"npc_id": "Robin", "relation_label": "Craft Ally", "game_relation": "neighbor", "notes": "Woodwork", "export_to_game": True, "remove": None}],
        }).document
        doc = run_tool("manage_festivals", doc, {
            "active_festivals": [{"festival_id": "spring13", "attends": True, "year": 1, "setup_x": 32, "setup_y": 62, "setup_facing": "down", "main_x": None, "main_y": None, "main_facing": None, "dialogue": "", "spouse_dialogue": None, "roommate_dialogue": None, "post_event_key": None, "post_event_dialogue": None, "staging_frame": None}],
            "flower_dance_can_dance": None,
            "winter_star_participant": None,
            "winter_star_gifts": None,
            "can_visit_island": None,
            "special_dialogues": [{"key": "DesertFestival_2", "text": "Hot sand today!$h"}],
        }).document
        doc = run_tool("manage_custom_items", doc, {
            "items": [{"slug": "pine_charm", "display_name": "Pine Charm", "description": "Carved wood", "category": 0, "item_type": "Basic", "price": 50, "edibility": -300, "is_drink": False, "buff_duration": None, "buffs": None, "context_tags": None, "gift_taste": "", "gift_reaction": None, "placeholder_description": "Small wooden charm", "remove": None}],
            "recipes": [{"item_slug": "pine_charm", "recipe_kind": "crafting", "display_name": "Pine Charm", "ingredients": ["388 5"], "yield_count": 1, "unlock_mode": "mail", "unlock_hearts": None, "station": "Home", "remove": None}],
        }).document
        doc = run_tool("manage_mail_and_quests", doc, {
            "quests": [{"slug": "charm_errand", "quest_type": "Location", "title": "Visit Woods", "description": "Go to Secret Woods.", "objective": "Enter the Secret Woods.", "target_npc": "$npc", "target_item_id": None, "target_location": "Woods", "target_monster": None, "target_building": None, "target_x": None, "target_y": None, "count": 1, "reaction_text": None, "money_reward": 100, "next_quest_id": None, "can_be_cancelled": True, "start_mode": "mail", "trigger_hearts": None, "enabled": True, "remove": None}],
            "letters": [{"slug": "hello_note", "title": "Hello Note", "body": "Hi {Farmer}!", "background": 0, "text_color": "black", "attachment_kind": "none", "attachment_value": None, "attachment_count": None, "immediate_quest": None, "trigger_kind": "hearts", "trigger_hearts": 2, "trigger_event_id": None, "trigger_season": None, "trigger_day": None, "trigger_min_year": None, "trigger_relationship": None, "send_same_day": False, "enabled": True, "remove": None}],
        }).document

        # Summary includes compact Track 2 counts
        summary_text = character_summary(doc)
        self.assertEqual(summary_text, summarize(doc))
        for expected in (
            "Social circle: 1 villager in FriendsAndFamily (Robin)",
            "Movies: 1 reaction · concessions set · invite set",
            "Signature items: 1 item (1 placeholder) · 1 recipe",
            "Letters & quests: 1 letter · 1 quest",
        ):
            self.assertIn(expected, summary_text)

        # Extended read_character supports every new section
        for sec, needle in (
            ("movies", "spring_movie_0"),
            ("social", "Robin · Craft Ally (my neighbor)"),
            ("festivals", "Egg Festival (spring13)"),
            ("mail", "[hello_note] Hello Note"),
            ("quests", "[charm_errand] Visit Woods"),
            ("custom_items", "[pine_charm] Pine Charm"),
        ):
            self.assertIn(sec, DETAIL_SECTIONS)
            out = run_tool("read_character", doc, {"section": sec})
            self.assertIsNone(out.receipt)
            self.assertIn(needle, out.message)
        full_text = summarize_detail(doc, section="full")
        self.assertIn("Pine Charm", full_text)
        self.assertIn("Hello Note", full_text)

        # audit_character_voice catches missing everyday lines, unattached mail quest, unlinked item, missing festival dialogue, and unscheduled passive festival!
        audit = run_tool("audit_character_voice", doc, {"focus": "all", "include_examples": True})
        self.assertIsNone(audit.receipt)
        for expected in (
            "Character Voice & Coverage Audit (Maren)",
            "[dialogue:everyday]",
            "[festival:spring13]",
            "[festival:passive:DesertFestival]",
            "[quest:charm_errand]",
            "[item:pine_charm:gen]",
            "[item:pine_charm:recipe]",
            "Voice samples:",
        ):
            self.assertIn(expected, audit.message)

    def test_audit_character_voice_works_with_saved_standard_hd_and_missing_portraits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Standard 128x192 portrait (6 expressions: $0..$5 valid, $6 invalid)
            std_src = root / "maren_std.png"
            Image.new("RGBA", (128, 192), (120, 160, 200, 255)).save(std_src, format="PNG")
            std_project = root / "std_proj" / "character.json"
            doc = _sample_character("Maren", "Maren")
            doc["character"]["dialogues"] = [
                {"id": "d1", "trigger": "Introduction", "text": "Nice to meet you!$5"},
                {"id": "d2", "trigger": "Mon", "text": "Out of bounds face!$6"},
            ]
            save_project(doc, std_project)
            ref = import_artwork(std_src, std_project, "portrait")
            doc["artwork"]["portrait"] = {"original": ref, "selected": "original"}
            save_project(doc, std_project)

            ctx_std = ToolContext("test-model", project_file=std_project)
            audit_std = run_tool("audit_character_voice", doc, {"focus": "all", "include_examples": True}, ctx_std)
            self.assertIn("Portrait index '$6' exceeds 6-frame sheet", audit_std.message)
            self.assertNotIn("'$5'", audit_std.message)

            # 2. 2x HD 256x512 portrait (8 expressions: $0..$7 valid, $8 invalid)
            hd_src = root / "maren_hd.png"
            Image.new("RGBA", (256, 512), (200, 140, 120, 255)).save(hd_src, format="PNG")
            hd_project = root / "hd_proj" / "character.json"
            doc_hd = _sample_character("Clara", "Clara")
            doc_hd["character"]["dialogues"] = [
                {"id": "d1", "trigger": "Introduction", "text": "Hello!$7"},
                {"id": "d2", "trigger": "Mon", "text": "Too far!$8"},
            ]
            save_project(doc_hd, hd_project)
            hd_ref = import_artwork(hd_src, hd_project, "portrait")
            doc_hd["artwork"]["portrait"] = hd_ref
            save_project(doc_hd, hd_project)

            ctx_hd = ToolContext("test-model", project_file=hd_project)
            audit_hd = run_tool("audit_character_voice", doc_hd, {"focus": "all", "include_examples": False}, ctx_hd)
            self.assertIn("Portrait index '$8' exceeds 8-frame sheet", audit_hd.message)
            self.assertNotIn("'$7'", audit_hd.message)

            # 3. Saved project without a portrait and with a missing portrait file on disk
            no_art_project = root / "no_art" / "character.json"
            doc_plain = _sample_character("Alder", "Alder")
            save_project(doc_plain, no_art_project)
            audit_plain = run_tool("audit_character_voice", doc_plain, {"focus": "all", "include_examples": False}, ToolContext("test-model", project_file=no_art_project))
            self.assertIn("Character Voice & Coverage Audit (Alder)", audit_plain.message)

            doc_missing = _sample_character("Alder", "Alder")
            doc_missing["artwork"]["portrait"] = "artwork/originals/missing.png"
            audit_missing = run_tool("audit_character_voice", doc_missing, {"focus": "all", "include_examples": False}, ToolContext("test-model", project_file=no_art_project))
            self.assertIn("Character Voice & Coverage Audit (Alder)", audit_missing.message)

    def test_manage_festivals_rejects_reserved_vanilla_festival_script_keys(self):
        doc = _sample_character("Alder", "Alder")
        reserved_cases = (
            ("spring13", "afterEggHunt", "spring_14"),
            ("spring13", "afterEggHunt_y2", "spring_14"),
            ("spring13", "AfterEggHunt", "spring_14"),
            ("winter8", "afterIceFishing", "winter_9"),
            ("winter25", "secretSanta", "winter_26"),
            ("spring24", "mainEvent", "spring_25"),
            ("spring24", "mainEvent_y2", "spring_25"),
            ("spring13", "set-up", "spring_14"),
            ("spring13", "set-up_y2", "spring_14"),
            ("fall16", "conditions", "fall_17"),
            ("fall16", "name", "fall_17"),
            ("fall27", "shop", "fall_28"),
        )
        for fid, bad_key, expected_day_after in reserved_cases:
            with self.subTest(fid=fid, key=bad_key):
                with self.assertRaises(ToolError) as caught:
                    run_tool("manage_festivals", doc, {
                        "active_festivals": [{
                            "festival_id": fid, "attends": True, "year": 1,
                            "setup_x": None, "setup_y": None, "setup_facing": None,
                            "main_x": None, "main_y": None, "main_facing": None,
                            "dialogue": None, "spouse_dialogue": None, "roommate_dialogue": None,
                            "post_event_key": bad_key, "post_event_dialogue": "Good game!",
                            "staging_frame": None,
                        }],
                        "flower_dance_can_dance": None, "winter_star_participant": None,
                        "winter_star_gifts": None, "can_visit_island": None, "special_dialogues": None,
                    })
                msg = str(caught.exception)
                self.assertIn("reserved vanilla", msg)
                self.assertIn(expected_day_after, msg)

        # Safe NPC-scoped festival key is accepted
        ok = run_tool("manage_festivals", doc, {
            "active_festivals": [{
                "festival_id": "spring13", "attends": True, "year": 1,
                "setup_x": 32, "setup_y": 62, "setup_facing": "down",
                "main_x": None, "main_y": None, "main_facing": None,
                "dialogue": "Ready for the hunt!$h", "spouse_dialogue": None, "roommate_dialogue": None,
                "post_event_key": "afterEggHunt_Alder", "post_event_dialogue": "What a sprint!$h",
                "staging_frame": None,
            }],
            "flower_dance_can_dance": None, "winter_star_participant": None,
            "winter_star_gifts": None, "can_visit_island": None, "special_dialogues": None,
        })
        pack = parse_routine(ok.document["character"]["routine"])
        self.assertEqual(pack.festivals["spring13"].year1.extra_dialogue["afterEggHunt_Alder"], "What a sprint!$h")

        # Clearing a legacy corrupt reserved key already stored in a project is allowed
        doc_legacy = ok.document
        doc_legacy["character"]["routine"]["festivals"]["spring13"]["year1"]["extra_dialogue"]["afterEggHunt"] = "Stale"
        cleaned = run_tool("manage_festivals", doc_legacy, {
            "active_festivals": [{
                "festival_id": "spring13", "attends": True, "year": 1,
                "setup_x": None, "setup_y": None, "setup_facing": None,
                "main_x": None, "main_y": None, "main_facing": None,
                "dialogue": None, "spouse_dialogue": None, "roommate_dialogue": None,
                "post_event_key": "afterEggHunt", "post_event_dialogue": "",
                "staging_frame": None,
            }],
            "flower_dance_can_dance": None, "winter_star_participant": None,
            "winter_star_gifts": None, "can_visit_island": None, "special_dialogues": None,
        })
        cleaned_pack = parse_routine(cleaned.document["character"]["routine"])
        self.assertNotIn("afterEggHunt", cleaned_pack.festivals["spring13"].year1.extra_dialogue)

    def test_manage_custom_items_gift_reaction_key_validity_dedup_and_clear(self):
        doc = _sample_character("Maren", "Maren")
        mod_id = exported_mod_id(doc["character"])
        doc["character"]["dialogues"].append({
            "id": "legacy-gift",
            "trigger": f"AcceptGift_(O){mod_id}_meadow_tea",
            "text": "Legacy concrete trigger line.",
        })
        created = run_tool("manage_custom_items", doc, {
            "items": [{
                "slug": "meadow_tea", "display_name": "Meadow Tea", "description": "Steeped wildflowers.",
                "category": -7, "item_type": "Cooking", "price": 120, "edibility": 30, "is_drink": True,
                "buff_duration": None, "buffs": None, "context_tags": None, "gift_taste": "love",
                "gift_reaction": "You remembered my favorite blend!$h", "placeholder_description": None, "remove": None,
            }],
            "recipes": None,
        })
        gift_rows = [r for r in created.document["character"]["dialogues"] if is_gift_dialogue(r)]
        self.assertEqual(len(gift_rows), 1)
        self.assertEqual(gift_rows[0]["trigger"], "AcceptGift_(O){{ModId}}_meadow_tea")
        self.assertEqual(parse_trigger(gift_rows[0]["trigger"]), {"occasion": "gift", "item": "(O){{ModId}}_meadow_tea"})
        self.assertEqual(gift_rows[0]["text"], "You remembered my favorite blend!$h")

        # Updating by item UUID preserves real slug instead of writing a UUID trigger
        item_id = created.receipt["item_id"]
        updated = run_tool("manage_custom_items", created.document, {
            "items": [{
                "slug": item_id, "display_name": None, "description": None,
                "category": None, "item_type": None, "price": None, "edibility": None, "is_drink": None,
                "buff_duration": None, "buffs": None, "context_tags": None, "gift_taste": None,
                "gift_reaction": "Still warm!$l", "placeholder_description": None, "remove": None,
            }],
            "recipes": None,
        })
        gift_rows2 = [r for r in updated.document["character"]["dialogues"] if is_gift_dialogue(r)]
        self.assertEqual(len(gift_rows2), 1)
        self.assertEqual(gift_rows2[0]["trigger"], "AcceptGift_(O){{ModId}}_meadow_tea")
        self.assertEqual(gift_rows2[0]["text"], "Still warm!$l")

        # Invalid slug is rejected before producing any bad dialogue key
        with self.assertRaises(ToolError):
            run_tool("manage_custom_items", updated.document, {
                "items": [{
                    "slug": "bad slug!", "display_name": "Bad", "description": "Bad",
                    "category": 0, "item_type": "Basic", "price": 10, "edibility": -300, "is_drink": False,
                    "buff_duration": None, "buffs": None, "context_tags": None, "gift_taste": None,
                    "gift_reaction": "Hi!", "placeholder_description": None, "remove": None,
                }],
                "recipes": None,
            })

        # Empty gift_reaction clears cleanly
        cleared = run_tool("manage_custom_items", updated.document, {
            "items": [{
                "slug": "meadow_tea", "display_name": None, "description": None,
                "category": None, "item_type": None, "price": None, "edibility": None, "is_drink": None,
                "buff_duration": None, "buffs": None, "context_tags": None, "gift_taste": None,
                "gift_reaction": "", "placeholder_description": None, "remove": None,
            }],
            "recipes": None,
        })
        self.assertEqual([r for r in cleared.document["character"]["dialogues"] if is_gift_dialogue(r)], [])

    def test_audit_character_voice_counts_passive_and_resort_dialogues_from_both_stores(self):
        doc = _sample_character("Clara", "Clara")
        doc["character"]["dialogues"].extend([
            {"id": "p1", "trigger": "DesertFestival", "text": "Sun and sandstone!$h"},
            {"id": "p2", "trigger": "DesertFestival_1", "text": "Day one at the oasis."},
            {"id": "p3", "trigger": "NightMarket_1", "text": "Lanterns over the bay.$h"},
            {"id": "p4", "trigger": "TroutDerby_1", "text": "Good luck by the river!"},
            {"id": "p5", "trigger": "SquidFest_2", "text": "Cold spray off the dock."},
            {"id": "r1", "trigger": "Resort", "text": "Warm island breeze.$h"},
            {"id": "r2", "trigger": "Resort_Bar", "text": "Something citrus, please."},
            {"id": "r3", "trigger": "Resort_Shore", "text": "The tide is gentle today."},
            {"id": "r4", "trigger": "Resort_Towel", "text": "   "},
        ])
        # Legacy schedule (no v2 routine yet) still surfaces dialogue passive/resort counts
        legacy_audit = run_tool("audit_character_voice", doc, {"focus": "festivals", "include_examples": False})
        self.assertIn("5 passive lines · 3 resort lines", legacy_audit.message)

        # With v2 routine + overlapping Resort + extra NightMarket_2 & Resort_Entering in special_days:
        doc_v2 = run_tool("manage_festivals", doc, {
            "active_festivals": None,
            "flower_dance_can_dance": None,
            "winter_star_participant": None,
            "winter_star_gifts": None,
            "can_visit_island": "TRUE",
            "special_dialogues": [
                {"key": "Resort", "text": "Warm island breeze.$h"},
                {"key": "Resort_Entering", "text": "Finally made the ferry!$h"},
                {"key": "NightMarket_2", "text": "Back for the mermaid show."},
            ],
        }).document
        v2_audit = run_tool("audit_character_voice", doc_v2, {"focus": "festivals", "include_examples": False})
        self.assertIn("6 passive lines · 4 resort lines", v2_audit.message)


if __name__ == "__main__":
    unittest.main()
