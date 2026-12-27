"""The designer's tools: document in, new document plus a receipt out."""
import unittest

from meetcute_core.progress import STEP_KEYS
from meetcute_core.projects import new_project
from meetcute_core.story import exported_mod_id
from meetcute_designer.summary import summarize
from meetcute_designer.tools import ToolContext, ToolError, run_tool, tool_specs
from meetcute_designer.tools.dialogue import occasion_key, provenance_source
from meetcute_designer.tools.routine import known_places
from tests.designer_support import IDENTITY_FIELDS, NULL_IDENTITY, NULL_WHEN  # noqa: F401


class RegistryTests(unittest.TestCase):
    def test_read_character_returns_summary_and_no_receipt(self):
        document = new_project()
        outcome = run_tool("read_character", document, {})
        self.assertIsNone(outcome.receipt)
        self.assertEqual(outcome.message, summarize(document))
        self.assertEqual(outcome.document, document)

    def test_unknown_tool_is_an_error(self):
        with self.assertRaises(ToolError):
            run_tool("paint_portrait", new_project(), {})

    def test_every_spec_is_strict_shaped(self):
        for spec in tool_specs():
            schema = spec.input_schema
            self.assertEqual(schema["type"], "object")
            self.assertIs(schema["additionalProperties"], False)
            self.assertEqual(sorted(schema["required"]), sorted(schema["properties"]))

    def test_read_character_full_and_section_detail(self):
        document = new_project()
        long_line = "Honeyed breeze " * 15
        document["character"]["dialogues"][0]["text"] = long_line
        document["character"]["gifts"]["reactions"] = {"love": "My absolute favorite!$h"}
        full = run_tool("read_character", document, {"section": "full"}).message
        self.assertIn(long_line, full)
        self.assertIn("My absolute favorite!$h", full)
        dialogue_only = run_tool("read_character", document, {"section": "dialogue"}).message
        self.assertIn(long_line, dialogue_only)
        gifts_only = run_tool("read_character", document, {"section": "gifts"}).message
        self.assertIn("My absolute favorite!$h", gifts_only)

    def test_check_character_reports_project_steps_blockers_and_open_birthdays(self):
        document = new_project()
        document["character"]["season"] = "spring"
        document["character"]["day"] = 14  # Haley's birthday
        outcome = run_tool("check_character", document, {"birthday_season": None})
        self.assertIsNone(outcome.receipt)
        self.assertIn(f"Project checklist · 0 of {len(STEP_KEYS)} steps complete", outcome.message)
        self.assertIn("Next step:", outcome.message)
        self.assertIn("Export blockers", outcome.message)
        self.assertIn("Haley", outcome.message)
        self.assertIn("Open birthdays in Spring", outcome.message)
        self.assertNotIn(" 14,", outcome.message.split("Open birthdays in Spring")[1].splitlines()[0])



class IdentityToolTests(unittest.TestCase):
    def test_sets_fields_and_keeps_internal_name(self):
        document = new_project()
        outcome = run_tool("set_identity", document, {**NULL_IDENTITY, "name": "Mira", "birthday_season": "fall", "birthday_day": 3, "romanceable": False})
        character = outcome.document["character"]
        self.assertEqual((character["name"], character["internal_name"], character["season"], character["day"], character["romanceable"]),
                         ("Mira", "NewCharacter", "fall", 3, False))
        self.assertEqual(outcome.receipt["title"], "Updated About them")
        self.assertIn("Internal name stays NewCharacter", outcome.receipt["detail"])
        self.assertEqual(document["character"]["name"], "New character")

    def test_invalid_values_report_the_core_message(self):
        with self.assertRaises(ToolError) as caught:
            run_tool("set_identity", new_project(), {**NULL_IDENTITY, "home_map": "9 bad"})
        self.assertIn("Start the map ID with a letter", str(caught.exception))

    def test_all_null_is_an_error(self):
        with self.assertRaises(ToolError):
            run_tool("set_identity", new_project(), dict(NULL_IDENTITY))

    def test_reserved_vanilla_birthday_is_rejected_with_open_alternatives(self):
        with self.assertRaises(ToolError) as caught:
            run_tool("set_identity", new_project(), {**NULL_IDENTITY, "birthday_season": "spring", "birthday_day": 14})
        message = str(caught.exception)
        self.assertIn("Haley", message)
        self.assertIn("open day in Spring", message)
        self.assertIn("13", message)

    def test_unknown_home_map_is_rejected(self):
        with self.assertRaises(ToolError) as caught:
            run_tool("set_identity", new_project(), {**NULL_IDENTITY, "home_map": "MoonBase"})
        self.assertIn("Unknown place 'MoonBase'", str(caught.exception))

    def test_changing_home_map_updates_default_home_tile(self):
        outcome = run_tool("set_identity", new_project(), {**NULL_IDENTITY, "home_map": "Saloon"})
        char = outcome.document["character"]
        self.assertEqual((char["home_map"], char["home_x"], char["home_y"]), ("Saloon", 16, 18))

    def test_storyline_brief_merges(self):
        document = new_project()
        document["character"]["storyline"]["brief"]["motif"] = "bees"
        outcome = run_tool("set_storyline_brief", document, {"desire": "to be known", "question": None, "boundaries": None, "motif": None})
        brief = outcome.document["character"]["storyline"]["brief"]
        self.assertEqual((brief["desire"], brief["motif"]), ("to be known", "bees"))
        self.assertEqual(outcome.receipt["section"], "story")


class DialogueToolTests(unittest.TestCase):
    def test_occasions_become_game_keys(self):
        cases = [({"occasion": "introduction"}, "Introduction"), ({"occasion": "weekday", "day": "Mon"}, "Mon"),
                 ({"occasion": "weekday", "day": "Thu", "season": "summer", "hearts": 4}, "summer_Thu4"),
                 ({"occasion": "date", "season": "spring", "date": 1}, "spring_1"),
                 ({"occasion": "place", "location": "Saloon", "day": "Fri"}, "Saloon_Fri"),
                 ({"occasion": "gift", "item": "109"}, "AcceptGift_(O)109"),
                 ({"occasion": "gift", "item": "(O)109"}, "AcceptGift_(O)109"),
                 ({"occasion": "birthday_gift", "liked": False}, "AcceptBirthdayGift_Negative")]
        for when, key in cases:
            self.assertEqual(occasion_key({**NULL_WHEN, **when}, known_places(new_project())), key)

    def test_three_hearts_is_rejected_with_the_core_message(self):
        with self.assertRaises(ToolError) as caught:
            occasion_key({**NULL_WHEN, "occasion": "weekday", "day": "Mon", "hearts": 3}, {})
        self.assertIn("2, 4, 6, 8 or 10 hearts", str(caught.exception))

    def test_unknown_place_is_rejected(self):
        with self.assertRaises(ToolError) as caught:
            occasion_key({**NULL_WHEN, "occasion": "place", "location": "Moon"}, known_places(new_project()))
        self.assertEqual(str(caught.exception), "Unknown place 'Moon'. Use list_places to see the places you can choose.")

    def test_fill_keeps_written_lines_and_stamps_provenance(self):
        document = new_project()
        lines = [{"when": {**NULL_WHEN, "occasion": "introduction"}, "text": "Oh! Hi.$h"},
                 {"when": {**NULL_WHEN, "occasion": "weekday", "day": "Mon"}, "text": "Mondays.#$b#Ugh.$s"}]
        outcome = run_tool("write_dialogue", document, {"lines": lines, "mode": "fill"}, ToolContext("claude-opus-5-5"))
        records = {row["trigger"]: row for row in outcome.document["character"]["dialogues"]}
        self.assertEqual(records["Introduction"]["text"], "Hello! It's lovely to meet you.$h")
        self.assertEqual(records["Mon"]["text"], "Mondays.#$b#Ugh.$s")
        self.assertEqual(records["Mon"]["source"], {"provider": "ai-designer", "source_name": "AI designer · claude-opus-5-5",
            "attribution": "Written by an AI model from the creator's own description in MEETC#TE. Review before sharing."})
        self.assertEqual(outcome.receipt["detail"], "1 lines written · 1 kept")

    def test_fill_writes_over_blank_existing_lines(self):
        document = new_project()
        document["character"]["dialogues"].append({"id": "m", "trigger": "Mon", "text": ""})
        outcome = run_tool("write_dialogue", document, {"lines": [{"when": {**NULL_WHEN, "occasion": "weekday", "day": "Mon"}, "text": "Hi."}], "mode": "fill"})
        self.assertEqual([row["text"] for row in outcome.document["character"]["dialogues"] if row["trigger"] == "Mon"], ["Hi."])

    def test_replace_overwrites(self):
        document = new_project()
        outcome = run_tool("write_dialogue", document, {"lines": [{"when": {**NULL_WHEN, "occasion": "introduction"}, "text": "New."}], "mode": "replace"})
        self.assertEqual(outcome.document["character"]["dialogues"][0]["text"], "New.")
        self.assertEqual(outcome.receipt["detail"], "1 lines written · 0 kept")

    def test_advanced_syntax_and_tokens_are_rejected(self):
        for text in ("Quest time $q 1#yes", "Hello {{Token}}", ""):
            with self.assertRaises(ToolError):
                run_tool("write_dialogue", new_project(), {"lines": [{"when": {**NULL_WHEN, "occasion": "introduction"}, "text": text}], "mode": "replace"})

    def test_dollar_n_is_not_a_portrait_code_the_game_knows(self):
        with self.assertRaises(ToolError) as caught:
            run_tool("write_dialogue", new_project(), {"lines": [{"when": {**NULL_WHEN, "occasion": "introduction"}, "text": "Hi.$n"}], "mode": "replace"})
        self.assertIn("$h $s $l $a $u", str(caught.exception))
        self.assertNotIn("$n", str(caught.exception))

    def test_gift_occasion_needs_a_real_item_id(self):
        with self.assertRaises(ToolError) as caught:
            run_tool("write_dialogue", new_project(), {"lines": [{"when": {**NULL_WHEN, "occasion": "gift", "item": "Coffee"}, "text": "Thanks!"}], "mode": "replace"})
        self.assertEqual(str(caught.exception), "'Coffee' isn't an item id. Use search_items to find it.")
        outcome = run_tool("write_dialogue", new_project(), {"lines": [{"when": {**NULL_WHEN, "occasion": "gift", "item": "309"}, "text": "An acorn!$h"}], "mode": "replace"})
        self.assertEqual(outcome.document["character"]["dialogues"][-1]["trigger"], "AcceptGift_(O)309")

    def test_gift_occasion_supports_authored_custom_signature_items(self):
        doc = new_project()
        doc["character"]["name"] = "Maren"
        doc["character"]["internal_name"] = "Maren"
        doc["character"]["custom_items"] = [{
            "id": "ci-berry-tart",
            "slug": "berry_tart",
            "display_name": "Wild Berry Tart",
            "description": "Baked with forest berries.",
            "category": -7,
            "item_type": "Cooking",
            "price": 150,
            "edibility": 40,
            "placeholder": True,
        }]
        mod_id = exported_mod_id(doc["character"])
        for variant_ref in (
            "berry_tart",
            "ci-berry-tart",
            "custom:berry_tart",
            "{{ModId}}_berry_tart",
            "(O){{ModId}}_berry_tart",
            f"{mod_id}_berry_tart",
            f"(O){mod_id}_berry_tart",
        ):
            with self.subTest(ref=variant_ref):
                out = run_tool("write_dialogue", doc, {
                    "lines": [{"when": {**NULL_WHEN, "occasion": "gift", "item": variant_ref}, "text": ["Fresh from the oven!$h", "Still crisp!$l"]}],
                    "mode": "replace",
                })
                row = out.document["character"]["dialogues"][-1]
                self.assertEqual(row["trigger"], "AcceptGift_(O){{ModId}}_berry_tart")
                self.assertEqual(row["text"], "Fresh from the oven!$h")
                self.assertEqual(row["alternatives"], ["Still crisp!$l"])
                self.assertEqual(out.receipt["title"], "Updated Gift reactions")

        # Mode fill preserves existing custom gift reaction while writing new vanilla line in same batch
        seeded = run_tool("write_dialogue", doc, {
            "lines": [{"when": {**NULL_WHEN, "occasion": "gift", "item": "berry_tart"}, "text": "First reply!$h"}],
            "mode": "replace",
        }).document
        filled = run_tool("write_dialogue", seeded, {
            "lines": [
                {"when": {**NULL_WHEN, "occasion": "gift", "item": "custom:berry_tart"}, "text": "Should be kept."},
                {"when": {**NULL_WHEN, "occasion": "weekday", "day": "Mon"}, "text": "Monday morning."},
            ],
            "mode": "fill",
        })
        by_trig = {r["trigger"]: r["text"] for r in filled.document["character"]["dialogues"]}
        self.assertEqual(by_trig["AcceptGift_(O){{ModId}}_berry_tart"], "First reply!$h")
        self.assertEqual(by_trig["Mon"], "Monday morning.")
        self.assertEqual(filled.receipt["detail"], "1 lines written · 1 kept")

        # Mode remove deletes canonical (and legacy concrete) custom item gift triggers
        removed = run_tool("write_dialogue", filled.document, {
            "lines": [{"when": {**NULL_WHEN, "occasion": "gift", "item": "berry_tart"}, "text": None}],
            "mode": "remove",
        })
        self.assertNotIn("AcceptGift_(O){{ModId}}_berry_tart", {r["trigger"] for r in removed.document["character"]["dialogues"]})

        # Unauthored custom item ref is rejected with clear actionable message
        for bad_ref in ("custom:ghost_pie", "{{ModId}}_ghost_pie", "(O){{ModId}}_ghost_pie"):
            with self.assertRaises(ToolError) as caught:
                run_tool("write_dialogue", doc, {
                    "lines": [{"when": {**NULL_WHEN, "occasion": "gift", "item": bad_ref}, "text": "Hmm."}],
                    "mode": "replace",
                })
            self.assertIn("manage_custom_items", str(caught.exception))

    def test_model_label_is_made_portable(self):
        self.assertEqual(provenance_source("Qwen/qwen2.5:7b")["source_name"], "AI designer · Qwen-qwen2.5-7b")

    def test_safe_percent_is_allowed_and_percent_commands_rejected(self):
        outcome = run_tool("write_dialogue", new_project(), {
            "lines": [{"when": {**NULL_WHEN, "occasion": "introduction"}, "text": "I'm 100% ready for spring!$h"}],
            "mode": "replace",
        })
        self.assertEqual(outcome.document["character"]["dialogues"][0]["text"], "I'm 100% ready for spring!$h")
        for bad in ("Try %fork", "Look %revealtaste", "Oops %%"):
            with self.assertRaises(ToolError):
                run_tool("write_dialogue", new_project(), {
                    "lines": [{"when": {**NULL_WHEN, "occasion": "introduction"}, "text": bad}],
                    "mode": "replace",
                })

    def test_remove_mode_deletes_matching_dialogue_lines(self):
        doc = run_tool("write_dialogue", new_project(), {
            "lines": [{"when": {**NULL_WHEN, "occasion": "weekday", "day": "Mon"}, "text": "Monday."}],
            "mode": "fill",
        }).document
        removed = run_tool("write_dialogue", doc, {
            "lines": [{"when": {**NULL_WHEN, "occasion": "weekday", "day": "Mon"}, "text": None}],
            "mode": "remove",
        })
        triggers = [row["trigger"] for row in removed.document["character"]["dialogues"]]
        self.assertNotIn("Mon", triggers)
        self.assertIn("Introduction", triggers)
        self.assertEqual(removed.receipt["detail"], "1 line removed")


class GiftToolTests(unittest.TestCase):
    def test_search_lists_matches_with_ids(self):
        message = run_tool("search_items", new_project(), {"query": "acorn", "category": None}).message
        self.assertIn("309 · Acorn · Seeds", message)

    def test_search_needs_a_word_and_reports_no_matches(self):
        with self.assertRaises(ToolError):
            run_tool("search_items", new_project(), {"query": "  ", "category": None})
        self.assertEqual(run_tool("search_items", new_project(), {"query": "zzzz", "category": None}).message,
                         "No items match 'zzzz'. Try a shorter word.")

    def test_search_caps_at_twenty(self):
        message = run_tool("search_items", new_project(), {"query": "e", "category": None}).message
        self.assertEqual(len([line for line in message.splitlines() if " · " in line]), 20)
        self.assertIn("more", message.splitlines()[-1])

    def test_set_gifts_replaces_all_lists(self):
        document = new_project()
        outcome = run_tool("set_gifts", document, {"love": ["309"], "like": [], "dislike": [], "hate": []})
        self.assertEqual(outcome.document["character"]["gifts"], {"love": ["309"], "like": [], "dislike": [], "hate": []})
        self.assertEqual(outcome.receipt["detail"], "1 loved · 0 liked · 0 disliked · 0 hated")

    def test_unknown_and_duplicate_ids_fail_whole_call(self):
        with self.assertRaises(ToolError) as caught:
            run_tool("set_gifts", new_project(), {"love": ["Acorn"], "like": [], "dislike": [], "hate": []})
        self.assertIn("'Acorn' isn't an item id", str(caught.exception))
        self.assertIn("309 · Acorn", str(caught.exception))
        with self.assertRaises(ToolError):
            run_tool("set_gifts", new_project(), {"love": ["309"], "like": ["309"], "dislike": [], "hate": []})

    def test_search_browses_category_supports_multi_query_and_shows_universal_taste(self):
        by_cat = run_tool("search_items", new_project(), {"query": None, "category": "Flowers"}).message
        self.assertIn("· Flowers · universal:", by_cat)
        by_singular = run_tool("search_items", new_project(), {"query": "", "category": "Flower"}).message
        self.assertIn("· Flowers · universal:", by_singular)
        multi = run_tool("search_items", new_project(), {"query": "acorn, diamond", "category": None}).message
        self.assertIn("309 · Acorn · Seeds · universal: dislike", multi)
        self.assertIn("72 · Diamond · Gems · universal: like", multi)

    def test_set_gifts_supports_neutral_overrides_and_custom_reactions(self):
        outcome = run_tool("set_gifts", new_project(), {
            "love": ["309"],
            "like": [],
            "dislike": [],
            "hate": [],
            "neutral": ["72"],
            "reactions": {"love": "An acorn just for me!$h", "like": None, "dislike": None, "hate": "No thanks.$a", "neutral": None},
        })
        gifts = outcome.document["character"]["gifts"]
        self.assertEqual(gifts["neutral"], ["72"])
        self.assertEqual(gifts["reactions"], {"love": "An acorn just for me!$h", "hate": "No thanks.$a"})
        self.assertIn("1 neutral", outcome.receipt["detail"])
        self.assertIn("2 reactions", outcome.receipt["detail"])
        with self.assertRaises(ToolError):
            run_tool("set_gifts", new_project(), {
                "love": ["309"], "like": [], "dislike": [], "hate": [], "neutral": None,
                "reactions": {"love": "Bad / slash", "like": None, "dislike": None, "hate": None, "neutral": None},
            })


class RoutineToolTests(unittest.TestCase):
    def test_list_places_has_vanilla_and_project_places(self):
        document = new_project()
        document["world"] = {"locations": [{"internal_name": "MiraShop", "name": "Mira's shop"}, {"internal_name": "Spouse", "name": "x", "spouse_room": True}]}
        message = run_tool("list_places", document, {}).message
        self.assertIn("Saloon · Stardrop Saloon", message)
        self.assertIn("Places you designed:", message)
        self.assertIn("MiraShop · Mira's shop", message)
        self.assertNotIn("Spouse ·", message)

    def test_plan_routine_replaces_schedule_and_reuses_tiles(self):
        document = new_project()
        document["character"]["schedule"] = [{"id": "a", "time": "600", "location": "Saloon", "x": 10, "y": 20, "facing": "left", "activity": ""}]
        outcome = run_tool("plan_routine", document, {"stops": [{"time": "9:00", "location": "Town", "activity": "errands"}, {"time": "1700", "location": "Saloon", "activity": None}]})
        stops = outcome.document["character"]["schedule"]
        self.assertEqual([(s["time"], s["location"], s["x"], s["y"], s["facing"], s["activity"]) for s in stops],
                         [("900", "Town", 32, 62, "down", "errands"), ("1700", "Saloon", 10, 20, "left", "")])
        self.assertEqual(outcome.receipt["detail"], "2 stops · place them on the map")
        self.assertEqual(outcome.receipt["anchor"], "routine:rule:spring")

    def test_bad_time_order_and_place_are_rejected(self):
        for stops, fragment in (([{"time": "905", "location": "Town", "activity": None}], "ten-minute steps"),
                                ([{"time": "900", "location": "Town", "activity": None}, {"time": "800", "location": "Town", "activity": None}], "time order"),
                                ([{"time": "900", "location": "Moon", "activity": None}], "Unknown place 'Moon'")):
            with self.assertRaises(ToolError) as caught:
                run_tool("plan_routine", new_project(), {"stops": stops})
            self.assertIn(fragment, str(caught.exception))


class EventToolTests(unittest.TestCase):
    def test_v2_event_tools_create_stage_and_compile_cleanly(self):
        document = new_project()
        created = run_tool("manage_heart_event", document, {
            "action": "create", "hearts": 2, "name": "Honey", "trigger_location": "Town",
            "notes": {"premise": "Sharing honey", "conflict": "Shyness", "outcome": ""},
        })
        event = created.document["character"]["events"][0]
        self.assertEqual((event["schema_version"], event["hearts"], event["name"], event["trigger_location"], event["status"]),
                         (2, 2, "Honey", "Town", "draft"))
        self.assertEqual(created.receipt["anchor"], f"story:event:{event['id']}:step:1:scene:0")

        staged = run_tool("edit_event_script", created.document, {
            "event_id": event["id"],
            "op": "append_beats",
            "cut_index": 0,
            "beats": [
                {"kind": "dialogue", "actor": "npc", "text": 'She said "hi" and "bye".', "feeling": "happy"},
                {"kind": "dialogue", "actor": "npc", "text": "Listen closely!$h", "feeling": "happy"},
                {"kind": "dialogue", "actor": "npc", "text": "Hello!$h", "feeling": "neutral"},
                {"kind": "dialogue", "actor": "farmer", "text": "Hi!", "feeling": None},
            ],
        })
        beats = staged.document["character"]["events"][0]["scenes"][0]["beats"]
        self.assertEqual(beats[0]["anchor"]["text"], "She said “hi” and “bye”.$h")
        self.assertEqual(beats[1]["anchor"]["text"], "Listen closely!$h")
        self.assertEqual(beats[2]["anchor"]["text"], "Hello!")
        self.assertEqual((beats[3]["anchor"]["actor"], beats[3]["anchor"]["style"]), ("farmer", "message"))

    def test_updating_ready_event_preserves_ready_status_and_nonromanceable_guards(self):
        document = new_project(story_starter="friendship")
        document["character"]["events"][0]["story"]["stage"] = "ready"
        ev_id = document["character"]["events"][0]["id"]
        updated = run_tool("manage_heart_event", document, {
            "action": "update", "event_id": ev_id, "name": "Renamed", "trigger_location": "Beach",
        })
        events = updated.document["character"]["events"]
        self.assertEqual(len(events), 4)
        self.assertEqual((events[0]["name"], events[0]["status"], events[0]["trigger_location"]), ("Renamed", "ready", "Beach"))

        non_rom = new_project()
        non_rom["character"]["romanceable"] = False
        with self.assertRaises(ToolError) as caught:
            run_tool("manage_heart_event", non_rom, {"action": "create", "hearts": 14, "name": "Too high", "trigger_location": "Town"})
        self.assertIn("10 hearts", str(caught.exception))

        ten = run_tool("manage_heart_event", non_rom, {"action": "create", "hearts": 10, "name": "True Friends", "trigger_location": "Saloon"})
        self.assertEqual(ten.document["character"]["events"][0]["trigger"]["relationship"], "any")

        removed = run_tool("manage_heart_event", ten.document, {"action": "remove", "event_id": ten.document["character"]["events"][0]["id"]})
        self.assertEqual(removed.document["character"]["events"], [])
        self.assertIn("Removed 10-heart event", removed.receipt["detail"])

    def test_plan_routine_uses_safe_indoor_default_tiles(self):
        outcome = run_tool("plan_routine", new_project(), {
            "stops": [
                {"time": "9:00", "location": "Blacksmith", "activity": "browse"},
                {"time": "12:00", "location": "SeedShop", "activity": "shop"},
                {"time": "17:00", "location": "Saloon", "activity": "dinner"},
            ]
        })
        coords = [(s["location"], s["x"], s["y"]) for s in outcome.document["character"]["schedule"]]
        self.assertEqual(coords, [("Blacksmith", 6, 15), ("SeedShop", 10, 20), ("Saloon", 16, 18)])


if __name__ == "__main__":
    unittest.main()
