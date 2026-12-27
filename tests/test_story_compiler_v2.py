"""Behavioral tests for Stardew 1.6.15 v2 compiler, readiness diagnostics, and CP 2.x export.

Verifies every binary-checked rule MF-1..MF-16, P-1..P-5, S-2, and all 10
canonical marriage-candidate additions through observable compiled scripts,
readiness reports, and exported Content Patcher 2.x ZIP archives.
"""
from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image

from meetcute_core.event_assets import (
    AnimationClip,
    CutsceneMap,
    EventAssetPack,
    EventOutfit,
    FrameStep,
    PropAsset,
    TempActorSheet,
    serialize_event_assets,
)
from meetcute_core.exporting import ExportValidationError, build_mod_archive, validate_character
from meetcute_core.projects import new_project
from meetcute_core.story import (
    ActorFx,
    ActorMotion,
    ActorPlacement,
    AmbientMood,
    Beat,
    BranchOption,
    CURATED_FARMER_POSES,
    CameraAction,
    CameraStart,
    ChoiceAnchor,
    ChoiceBranch,
    ConversationTopicGrant,
    DialogueAnchor,
    EndBehavior,
    EventAftermath,
    EventTrigger,
    FadeAnchor,
    FriendshipDelta,
    ItemGrant,
    MapRef,
    MoodAudioAction,
    OutfitAction,
    PauseAnchor,
    PropAction,
    QuickReplyOption,
    RawCommand,
    SceneCut,
    SceneTransition,
    SpriteAction,
    StoryEffect,
    StoryEvent,
    TileAction,
    WaitMotionAnchor,
    WalkAction,
    Waypoint,
    exported_npc_id,
    new_kiss_beat,
    serialize_event,
)
from meetcute_core.story_compiler import (
    compile_event,
    compile_event_pack,
    mood_to_stardew_ambient,
    validate_choice_text,
    validate_dialogue_text,
    validate_event,
    validate_event_pack,
)
from meetcute_core.world import exported_location_id, import_map, new_location, new_world
from tests.test_world import make_map


MINIMAL_TMX = b"""<?xml version="1.0" encoding="UTF-8"?>
<map version="1.10" orientation="orthogonal" renderorder="right-down" width="4" height="4" tilewidth="16" tileheight="16" infinite="0">
 <layer id="1" name="Back" width="4" height="4"><data encoding="csv">0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0</data></layer>
 <layer id="2" name="Buildings" width="4" height="4"><data encoding="csv">0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0</data></layer>
 <layer id="3" name="Front" width="4" height="4"><data encoding="csv">0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0</data></layer>
</map>
"""


def _base_cut(beats=(), *, location="Town", map_kind="vanilla", actors=None, mood=None, transition=None):
    return SceneCut(
        id="cut-0",
        name="Opening",
        map_ref=MapRef(kind=map_kind, target_id=location),
        transition_in=transition or SceneTransition(kind="black_reveal"),
        music="continue",
        camera_start=CameraStart(mode="actor", x=10, y=12, actor="$npc"),
        ambient_mood=mood or AmbientMood(lighting_mode="natural"),
        actors=actors or (
            ActorPlacement(id="a1", actor_id="$npc", x=10, y=12, facing=2),
            ActorPlacement(id="a2", actor_id="farmer", x=10, y=14, facing=0),
        ),
        beats=tuple(beats),
    )


class StoryCompilerV2Tests(unittest.TestCase):
    def setUp(self):
        self.character = new_project()["character"]
        self.character.update(id="v2-test-char", name="Luna", internal_name="Luna", romanceable=True)
        self.npc_id = exported_npc_id(self.character)

    def test_mf1_active_location_routes_cutscene_branches_to_temp_and_rejoin_to_end_locs(self):
        """Elliott 10h pattern: Choice #1 on Beach -> Cut into CutsceneMap (Temp) -> Nested Choice #2 in Temp!"""
        assets = EventAssetPack(
            cutscene_maps=(CutsceneMap(id="boat_sea", slug="boat_sea", name="Boat at Sea", is_outdoors=True),)
        )
        ev = StoryEvent(
            id="elliott-pattern",
            game_event_slug="boat_confession",
            status="ready",
            trigger_location="Beach",
            trigger=EventTrigger(min_hearts=10, exclude_passive_festivals=("SquidFest",)),
            scenes=(
                _base_cut(
                    location="Beach",
                    beats=(
                        Beat(
                            id="b-choice1",
                            anchor=ChoiceAnchor(
                                mode="branch",
                                prompt="Get in the boat?",
                                question_key="fork0",
                                branch_options=(
                                    BranchOption(id="o1", label="Yes", branch_id="br-yes"),
                                    BranchOption(id="o2", label="No", branch_id="br-no"),
                                ),
                            ),
                        ),
                    ),
                ),
            ),
            branches={
                "br-yes": ChoiceBranch(
                    id="br-yes",
                    name="Boat Ride",
                    segments=(
                        SceneCut(
                            id="cut-sea",
                            name="At Sea",
                            map_ref=MapRef(kind="cutscene_map", target_id="boat_sea"),
                            actors=(
                                ActorPlacement(id="s1", actor_id="$npc", x=26, y=20, facing=3, pixel_offset=(24, 8)),
                                ActorPlacement(id="s2", actor_id="farmer", x=26, y=20, facing=1, pixel_offset=(-20, 16)),
                            ),
                            beats=(
                                Beat(
                                    id="b-choice2",
                                    anchor=ChoiceAnchor(
                                        mode="branch",
                                        prompt="Was that too bold?",
                                        branch_options=(
                                            BranchOption(id="c1", label="I'm happy!", branch_id="br-happy"),
                                            BranchOption(id="c2", label="You make me uncomfortable.", branch_id="br-uncomf"),
                                        ),
                                    ),
                                ),
                            ),
                        ),
                    ),
                ),
                "br-no": ChoiceBranch(
                    id="br-no",
                    name="Decline",
                    segments=(Beat(id="b-no", anchor=DialogueAnchor(text="Maybe another time.$s")),),
                ),
                "br-happy": ChoiceBranch(
                    id="br-happy",
                    name="Happy",
                    segments=(new_kiss_beat(),),
                    end_behavior=EndBehavior(kind="position", x=30, y=35, return_location="Beach"),
                ),
                "br-uncomf": ChoiceBranch(
                    id="br-uncomf",
                    name="Sorry",
                    segments=(Beat(id="b-sry", anchor=DialogueAnchor(text="I'm so sorry.$s")),),
                ),
            },
        )
        readiness = validate_event(ev, assets, character=self.character)
        self.assertNotEqual(readiness.level, "blocked", readiness.issues)

        compiled = compile_event(ev, assets, character=self.character)
        # MF-1: Choice #1 branches live in Beach; Nested Choice #2 branches live in Temp!
        self.assertIn("Beach", compiled.entries_by_location)
        self.assertIn("Temp", compiled.entries_by_location)
        self.assertEqual(len(compiled.entries_by_location["Beach"]), 3)  # primary + br-yes + br-no
        self.assertEqual(len(compiled.entries_by_location["Temp"]), 2)   # br-happy + br-uncomf
        self.assertIn("GameStateQuery !IS_PASSIVE_FESTIVAL_TODAY SquidFest", compiled.primary_key)
        # P-5: br-happy emits black-screen return to Beach without fading back in!
        happy_script = next(v for v in compiled.entries_by_location["Temp"].values() if "showKissFrame" in v)
        self.assertIn("globalFade 0.007/viewport -1000 -1000/changeLocation Beach/end position 30 35", happy_script)
        # MF-7: Cut 1 inside branch emits stopAdvancedMoves!
        yes_script = next(v for v in compiled.entries_by_location["Beach"].values() if "changeToTemporaryMap" in v)
        self.assertIn("stopAdvancedMoves", yes_script)

    def test_mf2_blocks_hanging_attach_character_to_temp_sprite(self):
        ev = StoryEvent(
            id="mf2-ev",
            status="ready",
            scenes=(_base_cut(beats=(Beat(id="b1", anchor=RawCommand(id="r1", commands=("attachCharacterToTempSprite farmer",))),)),),
        )
        readiness = validate_event(ev)
        self.assertEqual(readiness.level, "blocked")
        self.assertTrue(any(i.code == "forbidden_attach_temp_sprite" and i.fix_action is not None for i in readiness.errors))

    def test_mf3_mf8_s2_prop_auto_dispatch_scale_depth_and_moving_removal_guard(self):
        assets = EventAssetPack(
            props=(
                PropAsset(id="static_p", slug="sculpture", name="Sculpture", frame_count=1, scale=1),
                PropAsset(id="anim_p", slug="boombox", name="Boombox", frame_width=16, frame_height=16, frame_count=2, frame_ms=150, scale=1),
            )
        )
        ev = StoryEvent(
            id="mf3-ev",
            status="ready",
            scenes=(
                _base_cut(
                    beats=(
                        Beat(
                            id="b1",
                            cues=(
                                PropAction(id="p1", mode="spawn_prop", instance_id="sc1", prop_asset_id="static_p", x=10, y=12, depth_mode="y_sort"),
                                PropAction(id="p2", mode="spawn_prop", instance_id="bb1", prop_asset_id="anim_p", x=14, y=6, depth_mode="front"),
                            ),
                        ),
                        Beat(
                            id="b2",
                            cues=(
                                PropAction(id="r1", mode="remove_prop", instance_id="sc1"),
                                PropAction(id="r2", mode="remove_prop", instance_id="bb1"),
                            ),
                        ),
                    )
                ),
            ),
        )
        readiness = validate_event(ev, assets)
        self.assertEqual(readiness.level, "ready")
        compiled = compile_event(ev, assets, character=self.character)
        script = compiled.entries_by_location["Town"][compiled.primary_key]
        # Static prop -> specificTemporarySprite staticSprite with raw depth + matching deterministic ID (700000..899999) removal
        import re as _re
        m = _re.search(
            r"specificTemporarySprite staticSprite Mods/\{\{ModId\}\}/EventProps/sculpture 0 0 16 16 10 12 (\d+) (0\.\d+)",
            script,
        )
        self.assertIsNotNone(m, script)
        static_id = int(m.group(1))
        self.assertTrue(700000 <= static_id <= 899999, static_id)
        self.assertAlmostEqual(float(m.group(2)), 0.08, places=4)
        self.assertIn(f"specificTemporarySprite removeSprite {static_id}", script)
        # Animated prop -> temporaryAnimatedSprite with scale=1, tile-space front depth=155, NO `id <int>`!
        self.assertIn("temporaryAnimatedSprite Mods/{{ModId}}/EventProps/boombox 0 0 16 16 150 2 999 14 6 false false 155 0 1 0 0 0", script)
        self.assertNotIn(" id ", script)
        self.assertIn("removeSprite 14 6", script)

        # MF-8: Moving prop per-instance remove_prop is BLOCKED with fix_action!
        bad_ev = StoryEvent(
            id="mf8-ev",
            status="ready",
            scenes=(
                _base_cut(
                    beats=(
                        Beat(id="b1", cues=(PropAction(id="p1", mode="spawn_prop", instance_id="bird1", prop_asset_id="anim_p", x=5, y=5, motion=(2.0, -1.0)),)),
                        Beat(id="b2", cues=(PropAction(id="r1", mode="remove_prop", instance_id="bird1"),)),
                    )
                ),
            ),
        )
        bad_r = validate_event(bad_ev, assets)
        self.assertEqual(bad_r.level, "blocked")
        self.assertTrue(any(i.code == "remove_moving_prop" and i.fix_action is not None for i in bad_r.errors))

    def test_mf4_set_skip_actions_null_and_branch_safe_accounting(self):
        ev = StoryEvent(
            id="mf4-ev",
            status="ready",
            scenes=(
                _base_cut(
                    beats=(
                        Beat(id="b1", cues=(StoryEffect(id="e1", mode="friendship", actor="$npc", amount=50),)),
                        Beat(
                            id="b2",
                            anchor=ChoiceAnchor(
                                mode="branch",
                                prompt="Stay?",
                                branch_options=(
                                    BranchOption(id="o1", label="Yes", branch_id="b-yes"),
                                    BranchOption(id="o2", label="No", branch_id="b-no"),
                                ),
                            ),
                        ),
                    )
                ),
            ),
            branches={
                "b-yes": ChoiceBranch(
                    id="b-yes",
                    name="Yes",
                    segments=(Beat(id="y1", cues=(StoryEffect(id="e2", mode="money", amount=-500),)),),
                ),
                "b-no": ChoiceBranch(
                    id="b-no",
                    name="No",
                    segments=(Beat(id="n1", anchor=DialogueAnchor(text="Okay.")),),
                ),
            },
            aftermath=EventAftermath(mail_tomorrow=("SharedMail",)),
        )
        # Warns about shared aftermath with non-rejoining branch
        readiness = validate_event(ev, character=self.character)
        self.assertTrue(any(i.code == "shared_aftermath_with_non_rejoining_branch" for i in readiness.warnings))

        compiled = compile_event(ev, character=self.character)
        entries = compiled.entries_by_location["Town"]
        primary = entries[compiled.primary_key]
        # Initial skip actions only include guaranteed pre-choice friendship (+50), NOT branch money (-500) or unguaranteed aftermath!
        self.assertIn(f"setSkipActions AddFriendshipPoints {self.npc_id} 50/skippable", primary)
        self.assertNotIn("AddMoney -500", primary)
        # Clearing pending emits `setSkipActions Null`, NEVER bare `setSkipActions`!
        self.assertIn("setSkipActions Null", primary)
        for script in entries.values():
            for seg in script.split("/"):
                self.assertNotEqual(seg.strip(), "setSkipActions")

    def test_mf5_ambient_light_254_clamp_unlit_bright_and_rainy_outdoor_warning(self):
        self.assertIsNone(mood_to_stardew_ambient(AmbientMood(lighting_mode="natural")))
        self.assertEqual(mood_to_stardew_ambient(AmbientMood(lighting_mode="unlit_bright")), (0, 0, 0))
        # Pitch black (#000000, darkness=1.0) MUST clamp to (254, 254, 254), NEVER Color.White (255, 255, 255)!
        self.assertEqual(mood_to_stardew_ambient(AmbientMood(lighting_mode="custom", tint_hex="#000000", darkness=1.0)), (254, 254, 254))

        ev = StoryEvent(
            id="mf5-ev",
            status="ready",
            trigger_location="Beach",
            trigger=EventTrigger(weathers=("rainy",)),
            scenes=(_base_cut(location="Beach", mood=AmbientMood(lighting_mode="custom", tint_hex="#203050", darkness=0.6)),),
        )
        readiness = validate_event(ev)
        self.assertTrue(any(i.code == "rainy_outdoor_ambient_light" and i.fix_action is not None for i in readiness.warnings))

    def test_mf7_temp_actor_display_name_and_portrait_wiring(self):
        assets = EventAssetPack(
            temp_actors=(
                TempActorSheet(
                    id="ta-marcello",
                    slug="marcello",
                    name="Marcello",
                    display_name="Marcello",
                    actor_subtype="character",
                    frame_width=16,
                    frame_height=32,
                    is_breather=True,
                    sprite_ref="event_assets/actors/marcello.png",
                    portrait_ref="event_assets/actors/marcello_p.png",
                ),
            )
        )
        ev = StoryEvent(
            id="mf7-ev",
            status="ready",
            scenes=(
                _base_cut(
                    beats=(
                        Beat(
                            id="b1",
                            cues=(PropAction(id="sp1", mode="spawn_temp_actor", temp_actor_id="ta-marcello", instance_name="Marcello", x=25, y=19, facing=2),),
                            anchor=DialogueAnchor(actor="Marcello", text="Ready for takeoff!"),
                        ),
                    )
                ),
            ),
        )
        compiled = compile_event(ev, assets, character=self.character)
        script = compiled.entries_by_location["Town"][compiled.primary_key]
        self.assertIn('addTemporaryActor {{ModId}}_marcello 16 32 25 19 2 true "Marcello" Marcello', script)
        self.assertIn("changePortrait Marcello p", script)

    def test_mf10_farm_guard_advanced_move_facing_interleaved_slides_and_color_pulse(self):
        ev = StoryEvent(
            id="mf10-ev",
            status="ready",
            trigger_location="Farm",
            scenes=(
                _base_cut(
                    location="Farm",
                    beats=(
                        Beat(
                            id="b1",
                            cues=(
                                WalkAction(id="w1", blocking=False, actor="$npc", waypoints=(Waypoint(14, 12),), final_facing=0),
                                ActorMotion(id="m1", mode="position_offset", actor="$npc", dx_px=-8, dy_px=0, smooth_steps=2, step_ms=50),
                                ActorMotion(id="m2", mode="position_offset", actor="farmer", dx_px=8, dy_px=0, smooth_steps=2, step_ms=50),
                                MoodAudioAction(id="cp1", mode="color_pulse", pulse_colors=("#FF0000", "#0000FF"), pulse_interval_ms=1760),
                                CameraAction(id="cam1", mode="pan_to_tile", x=18, y=12, duration_ms=1000, wait_until_done=True),
                            ),
                        ),
                    ),
                ),
            ),
        )
        compiled = compile_event(ev, character=self.character)
        script = compiled.entries_by_location["Farm"][compiled.primary_key]
        # Farm front-door guard
        self.assertIn("warp farmer 10 14 true", script)
        # advancedMove preserves final_facing=0 as trailing `4 0`
        self.assertIn(f"advancedMove {self.npc_id} false 4 0 4 0", script)
        # Interleaved dual-actor smooth slide
        self.assertIn(f"positionOffset {self.npc_id} -4 0/positionOffset farmer 4 0/pause 50/positionOffset {self.npc_id} -4 0/positionOffset farmer 4 0/pause 50", script)
        # Color pulse expansion
        self.assertIn("glow 255 0 0 false/pause 1760/glow 0 0 255 false/pause 1760", script)
        # Camera pan + wait_until_done pause
        self.assertIn("viewport move ", script)
        self.assertIn("/pause 1000/", script)

    def test_all_10_canonical_gap_features_compile_and_validate_cleanly(self):
        # Gap #8 curated farmer poses check
        for req_frame in (0, 15, 35, 58, 59, 60, 61, 80, 81, 90, 94, 96, 98, 99, 100, 101, 102, 103, 104, 105, 111, 112, 117):
            self.assertIn(req_frame, CURATED_FARMER_POSES)

        # Gap #10 dialogue tags check
        self.assertIsNone(validate_dialogue_text("Hey %firstnameletter from %farm! ${Sir^Ma'am}$ %book %pet %spouse %kid1 %kid2$12"))
        self.assertIsNone(validate_dialogue_text("Good morning.^Good evening.$8"))

        # Gap #1..#9 combined event
        opts_7 = tuple(
            QuickReplyOption(
                id=f"q{i}",
                label=f"Answer {i}",
                beats=(
                    Beat(id=f"qb{i}a", anchor=PauseAnchor(duration_ms=250)),
                    Beat(id=f"qb{i}b", anchor=DialogueAnchor(text=f"Reply {i}.$11")),
                    Beat(id=f"qb{i}c", cues=(StoryEffect(id=f"qe{i}", mode="add_world_state", target_id=f"state_{i}"),)),
                ),
            )
            for i in range(7)
        )
        ev = StoryEvent(
            id="gaps-all-10",
            status="ready",
            trigger_location="FarmHouse",
            trigger=EventTrigger(
                min_hearts=None,
                min_friendship_points=1700,
                extra_npc_friendships=(("Clint", 500), ("Emily", 500)),
                time_start=500,
                time_end=820,
                min_year=1,
                max_year=1,
                min_money=5000,
                require_spouse_bed=True,
                no_festival_within_days=8,
                required_npcs_present=("Haley", "Emily"),
                required_npcs_visible=("Abigail",),
                not_spouse_npcs=("Alex", "Sam"),
                excluded_conversation_topics=("elliottGone",),
                required_conversation_topics=("partyReady",),
            ),
            scenes=(
                _base_cut(
                    location="FarmHouse",
                    transition=SceneTransition(kind="fade_unfade"),
                    beats=(
                        Beat(
                            id="g1",
                            cues=(
                                CameraAction(id="c1", mode="follow_farmer"),
                                ActorFx(id="fx1", effect="farmer_eat", actor="farmer", item_id="346"),
                                ActorFx(id="fx2", effect="jitter_start", actor="farmer"),
                                ActorFx(id="fx3", effect="eyes", actor="farmer", eye_state=5, blink_timer_ms=-5000),
                                SpriteAction(id="s1", mode="pose", actor="farmer", frame=81, flip=True),
                                PropAction(id="p1", mode="fx_preset", preset="electric_sparks", x=4, y=5),
                                PropAction(id="p2", mode="fx_preset", preset="explosion_puff", x=6, y=5),
                                PropAction(id="p3", mode="fx_preset", preset="sword_swipe", x=7, y=5),
                                ActorMotion(id="m1", mode="stop_patrols", wait_next_tile=True),
                                StoryEffect(id="e1", mode="add_world_state", target_id="golemGrave"),
                                StoryEffect(id="e3", mode="money", amount=-5000),
                                StoryEffect(id="e4", mode="add_quest", target_id="126"),
                                StoryEffect(id="e5", mode="remove_quest", target_id="127"),
                                StoryEffect(id="e6", mode="add_cooking_recipe", target_id="Fried Egg"),
                                StoryEffect(id="e7", mode="add_crafting_recipe", target_id="Torch"),
                            ),
                            anchor=WaitMotionAnchor(mode="actor", actor="$npc", target_tile=(5, 10)),
                        ),
                        Beat(id="g2", anchor=ChoiceAnchor(mode="quick_reply", prompt="How is it?", quick_options=opts_7)),
                        Beat(id="g3", anchor=ChoiceAnchor(mode="set_split", prompt="", split_options=("Honest", "Gentle"))),
                        Beat(id="g4", anchor=DialogueAnchor(style="split_speak", split_texts=("Line A", "Line B"))),
                        Beat(id="g5", anchor=ChoiceAnchor(mode="set_split", prompt="", split_options=("Second A", "Second B"))),
                    ),
                ),
            ),
        )
        readiness = validate_event(ev, character=self.character)
        self.assertNotEqual(readiness.level, "blocked", readiness.issues)

        compiled = compile_event(ev, character=self.character)
        key = compiled.primary_key
        script = compiled.entries_by_location["FarmHouse"][key]
        # Preconditions
        self.assertIn(f"Friendship {self.npc_id} 1700", key)
        self.assertIn("Friendship Clint 500", key)
        self.assertIn("Time 500 820", key)
        self.assertIn("GameStateQuery YEAR 1 1", key)
        self.assertIn("HasMoney 5000", key)
        self.assertIn("SpouseBed", key)
        self.assertIn("NotUpcomingFestival 8", key)
        self.assertIn("NpcVisibleHere Haley", key)
        self.assertIn("NpcVisible Abigail", key)
        self.assertIn("NotSpouse Alex", key)
        self.assertIn("NotActiveDialogueEvent elliottGone", key)
        self.assertIn("ActiveDialogueEvent partyReady", key)
        # Script commands
        self.assertIn("fade unfade", script)
        self.assertIn("viewport -100 -100 true unfreeze", script)
        self.assertIn("farmerEat 346", script)
        self.assertIn("startJittering", script)
        self.assertIn("eyes 5 -5000", script)
        self.assertIn("showFrame farmer 81 true", script)
        self.assertIn("temporarySprite 4 5 27 8 50", script)
        self.assertIn("temporarySprite 6 5 4 8 50", script)
        self.assertIn("specificTemporarySprite swordswipe 7 5", script)
        self.assertIn("stopAdvancedMoves next", script)
        self.assertIn(f"proceedPosition {self.npc_id} 5 10", script)
        self.assertIn("addWorldState golemGrave", script)
        self.assertNotIn("MarkActionApplied", script)
        self.assertNotIn("removeWorldState", script)
        self.assertIn("money -5000", script)
        self.assertIn("addQuest 126", script)
        self.assertIn("removeQuest 127", script)
        self.assertIn('addCookingRecipe "Fried Egg"', script)
        self.assertIn("addCraftingRecipe Torch", script)
        self.assertIn(r'MarkCookingRecipeKnown Current \"Fried Egg\"', script)
        self.assertIn(r'MarkCraftingRecipeKnown Current \"Torch\"', script)
        self.assertEqual(script.count("(break)"), 7)
        self.assertIn('question null "#Honest#Gentle"', script)
        self.assertIn(f'splitSpeak {self.npc_id} "Line A~Line B"', script)
        # Auto resetVariable before 2nd question!
        self.assertIn('resetVariable/question null "#Second A#Second B"', script)

        # Farmer-only effect lock check
        bad_jitter = StoryEvent(
            id="bad-jit",
            scenes=(_base_cut(beats=(Beat(id="b1", cues=(ActorFx(id="f1", effect="jitter_start", actor="$npc"),)),)),),
        )
        r_jit = validate_event(bad_jitter)
        self.assertEqual(r_jit.level, "blocked")
        self.assertTrue(any(i.code == "farmer_only_effect" for i in r_jit.errors))

    def test_mf13_and_mf6_export_archive_orders_custom_loc_event_load_before_editdata_and_bundles_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            portrait = root / "portrait.png"
            sprite = root / "sprite.png"
            Image.new("RGBA", (128, 192)).save(portrait)
            Image.new("RGBA", (64, 416)).save(sprite)

            # Custom world location
            world = new_world()
            loc = new_location()
            loc.update(name="Tea House", internal_name="TeaHouse")
            loc["map"] = import_map(make_map(root / "map-src"), root / "character.json")
            world["locations"].append(loc)

            # EventAssetPack with CutsceneMap + PropAsset + EventOutfit + TempActorSheet
            cm_path = root / "event_assets" / "maps" / "cliff" / "map.tmx"
            cm_path.parent.mkdir(parents=True, exist_ok=True)
            cm_path.write_bytes(MINIMAL_TMX)
            prop_path = root / "event_assets" / "props" / "cup.png"
            prop_path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGBA", (16, 16)).save(prop_path)
            ta_sprite = root / "event_assets" / "actors" / "cat.png"
            ta_portrait = root / "event_assets" / "actors" / "cat_p.png"
            ta_sprite.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGBA", (16, 32)).save(ta_sprite)
            Image.new("RGBA", (64, 64)).save(ta_portrait)

            pack = EventAssetPack(
                props=(PropAsset(id="p-cup", slug="teacup", name="Teacup", texture_ref="event_assets/props/cup.png"),),
                temp_actors=(
                    TempActorSheet(
                        id="ta-cat",
                        slug="shopcat",
                        name="Shop Cat",
                        display_name="Mochi",
                        sprite_ref="event_assets/actors/cat.png",
                        portrait_ref="event_assets/actors/cat_p.png",
                    ),
                ),
                cutscene_maps=(
                    CutsceneMap(
                        id="cm-cliff",
                        slug="moon_cliff",
                        name="Moon Cliff",
                        is_outdoors=True,
                        tmx_ref="event_assets/maps/cliff/map.tmx",
                    ),
                ),
            )

            ev = StoryEvent(
                id="ev-custom-loc",
                game_event_slug="tea_night",
                status="ready",
                trigger_location="TeaHouse",
                scenes=(
                    _base_cut(
                        location="TeaHouse",
                        map_kind="world_location",
                        beats=(
                            Beat(
                                id="b1",
                                cues=(
                                    PropAction(id="pr1", mode="spawn_prop", instance_id="c1", prop_asset_id="p-cup", x=2, y=2),
                                    PropAction(id="pr2", mode="spawn_temp_actor", temp_actor_id="ta-cat", instance_name="Mochi", x=3, y=2),
                                ),
                                anchor=DialogueAnchor(text="Welcome to the tea house, @!$h"),
                            ),
                        ),
                    ),
                    SceneCut(
                        id="cut-2",
                        name="Moon Cliff",
                        map_ref=MapRef(kind="cutscene_map", target_id="cm-cliff"),
                        actors=(
                            ActorPlacement(id="a1", actor_id="$npc", x=2, y=2),
                            ActorPlacement(id="a2", actor_id="farmer", x=2, y=3),
                        ),
                        beats=(
                            Beat(
                                id="b2",
                                anchor=ChoiceAnchor(
                                    mode="branch",
                                    prompt="Look at the moon?",
                                    branch_options=(
                                        BranchOption(id="o1", label="Yes", branch_id="br1"),
                                        BranchOption(id="o2", label="No", branch_id="br2"),
                                    ),
                                ),
                            ),
                        ),
                    ),
                ),
                branches={
                    "br1": ChoiceBranch(id="br1", name="Yes", segments=(Beat(id="x1", anchor=DialogueAnchor(text="So bright.$h")),)),
                    "br2": ChoiceBranch(id="br2", name="No", segments=(Beat(id="x2", anchor=DialogueAnchor(text="Let's head back.")),)),
                },
            )

            self.character["events"] = [serialize_event(ev)]
            blob = build_mod_archive(
                self.character,
                portrait,
                sprite,
                world=world,
                project_root=root,
                event_assets=serialize_event_assets(pack),
            )
            loc_id = exported_location_id(loc, self.character)
            with zipfile.ZipFile(io.BytesIO(blob)) as zf:
                content = json.loads(zf.read("[CP] Luna/content.json"))
                changes = content["Changes"]

                # MF-13: Load Data/Events/<CustomLoc> MUST appear STRICTLY BEFORE EditData Data/Events/<CustomLoc>!
                load_idx = next(
                    i for i, p in enumerate(changes)
                    if p["Action"] == "Load" and p["Target"] == f"Data/Events/{loc_id}"
                )
                edit_idx = next(
                    i for i, p in enumerate(changes)
                    if p["Action"] == "EditData" and p["Target"] == f"Data/Events/{loc_id}"
                )
                self.assertLess(load_idx, edit_idx)
                self.assertIn(f"[CP] Luna/assets/events/{loc_id}.json", zf.namelist())

                # MF-1: Temp branch patch present in content.json!
                self.assertTrue(any(p["Action"] == "EditData" and p["Target"] == "Data/Events/Temp" for p in changes))

                # MF-6: Bundled CutsceneMap TMX has `<property name="Outdoors" value="T"/>`!
                tmx_data = zf.read("[CP] Luna/assets/event_maps/moon_cliff/map.tmx")
                tmx_root = ET.fromstring(tmx_data)
                tmx_props = {p.get("name"): p.get("value") for p in tmx_root.findall("./properties/property")}
                self.assertEqual(tmx_props.get("Outdoors"), "T")

                # MF-7: TempActor portrait Load patch & PNG bundled!
                self.assertTrue(any(p["Action"] == "Load" and p["Target"] == "Portraits/Mochi_p" for p in changes))
                self.assertIn("[CP] Luna/assets/event_actors/shopcat_portrait.png", zf.namelist())
                self.assertIn("[CP] Luna/assets/event_props/teacup.png", zf.namelist())
                # Standalone build_mod_archive backs up event_assets in project.json even with project_document=None
                proj_backup = json.loads(zf.read("[CP] Luna/project.json"))
                self.assertIn("event_assets", proj_backup)
                self.assertEqual(proj_backup["event_assets"]["props"][0]["slug"], "teacup")

    def test_stardew_1615_recipe_trigger_actions_world_state_and_remove_world_state_block(self):
        ev = StoryEvent(
            id="recipes-and-state",
            status="ready",
            scenes=(
                _base_cut(
                    beats=(
                        Beat(
                            id="b1",
                            cues=(
                                StoryEffect(id="e1", mode="add_cooking_recipe", target_id="Fried Egg"),
                                StoryEffect(id="e2", mode="add_crafting_recipe", target_id="Garden Pot"),
                                StoryEffect(id="e3", mode="add_world_state", target_id="lunaGazebo"),
                            ),
                        ),
                    ),
                ),
            ),
        )
        readiness = validate_event(ev, character=self.character)
        self.assertEqual(readiness.level, "ready")
        compiled = compile_event(ev, character=self.character)
        script = compiled.entries_by_location["Town"][compiled.primary_key]
        self.assertNotIn("AddCookingRecipe", script)
        self.assertNotIn("AddCraftingRecipe", script)
        self.assertNotIn("MarkActionApplied", script)
        self.assertIn(r'MarkCookingRecipeKnown Current \"Fried Egg\"', script)
        self.assertIn(r'MarkCraftingRecipeKnown Current \"Garden Pot\"', script)
        self.assertIn('addCookingRecipe "Fried Egg"', script)
        self.assertIn('addCraftingRecipe "Garden Pot"', script)
        self.assertIn("addWorldState lunaGazebo", script)

        bad_remove = StoryEvent(
            id="bad-remove-ws",
            status="ready",
            scenes=(
                _base_cut(
                    beats=(Beat(id="b1", cues=(StoryEffect(id="e1", mode="remove_world_state", target_id="oldState"),)),),
                ),
            ),
        )
        r_bad = validate_event(bad_remove, character=self.character)
        self.assertEqual(r_bad.level, "blocked")
        self.assertTrue(any(i.code == "unsupported_remove_world_state" for i in r_bad.errors))
        bad_script = compile_event(bad_remove, character=self.character).entries_by_location["Town"]
        self.assertNotIn("removeWorldState", next(iter(bad_script.values())))

    def test_skip_after_intro_emits_skippable_after_opening_reveal(self):
        ev_after = StoryEvent(
            id="skip-after",
            status="ready",
            skippable=True,
            skip_after_intro=True,
            scenes=(
                _base_cut(
                    transition=SceneTransition(kind="black_reveal"),
                    beats=(Beat(id="b1", anchor=DialogueAnchor(text="Hello!$h")),),
                ),
            ),
        )
        cmds_after = compile_event(ev_after, character=self.character).entries_by_location["Town"][
            compile_event(ev_after, character=self.character).primary_key
        ].split("/")
        skip_idx = cmds_after.index("skippable")
        reveal_idx = next(i for i, c in enumerate(cmds_after) if c.startswith("viewport 10 12"))
        speak_idx = next(i for i, c in enumerate(cmds_after) if c.startswith("speak "))
        self.assertGreater(skip_idx, reveal_idx)
        self.assertLess(skip_idx, speak_idx)

        ev_stay_black = StoryEvent(
            id="skip-after-stay-black",
            status="ready",
            skippable=True,
            skip_after_intro=True,
            scenes=(
                _base_cut(
                    transition=SceneTransition(kind="stay_black"),
                    beats=(
                        Beat(id="b0", anchor=FadeAnchor(direction="to_clear", speed=0.007)),
                        Beat(id="b1", anchor=DialogueAnchor(text="Now visible!")),
                    ),
                ),
            ),
        )
        ce_sb = compile_event(ev_stay_black, character=self.character)
        cmds_sb = ce_sb.entries_by_location["Town"][ce_sb.primary_key].split("/")
        self.assertGreater(cmds_sb.index("skippable"), cmds_sb.index("globalFadeToClear 0.007"))
        self.assertLess(cmds_sb.index("skippable"), next(i for i, c in enumerate(cmds_sb) if c.startswith("speak ")))

    def test_validates_choice_delimiters_and_end_behavior_dialogue(self):
        for bad in ('Say "hi"', "A/B", "Opt#1", "One(break)Two", "Back\\slash", "{{ModId}}"):
            self.assertIsNotNone(validate_choice_text(bad), bad)
        self.assertIsNone(validate_choice_text("Sounds lovely, @!", allow_empty=False))
        self.assertIsNone(validate_choice_text("", allow_empty=True))

        bad_choice_ev = StoryEvent(
            id="bad-choices",
            status="ready",
            scenes=(
                _base_cut(
                    beats=(
                        Beat(
                            id="b1",
                            anchor=ChoiceAnchor(
                                mode="quick_reply",
                                prompt='Pick "one"?',
                                quick_options=(QuickReplyOption(id="q1", label="Yes(break)No"),),
                            ),
                        ),
                        Beat(
                            id="b2",
                            anchor=ChoiceAnchor(
                                mode="set_split",
                                prompt="",
                                split_options=("Fine#1", "Okay/2"),
                            ),
                        ),
                        Beat(
                            id="b3",
                            anchor=ChoiceAnchor(
                                mode="branch",
                                prompt="Stay?",
                                branch_options=(
                                    BranchOption(id="o1", label="Yes\\now", branch_id="br1"),
                                    BranchOption(id="o2", label="No{{x}}", branch_id="br2"),
                                ),
                            ),
                        ),
                    ),
                ),
            ),
            branches={
                "br1": ChoiceBranch(
                    id="br1",
                    name="Yes",
                    segments=(Beat(id="x1", anchor=DialogueAnchor(text="Great.")),),
                    end_behavior=EndBehavior(kind="dialogue", actor="$npc", dialogue='See you "later"!'),
                ),
                "br2": ChoiceBranch(
                    id="br2",
                    name="No",
                    segments=(Beat(id="x2", anchor=DialogueAnchor(text="Bye.")),),
                ),
            },
            end_behavior=EndBehavior(kind="dialogue_warp_out", actor="$npc", dialogue="Good/bye"),
        )
        r = validate_event(bad_choice_ev, character=self.character)
        self.assertEqual(r.level, "blocked")
        fields = {i.field for i in r.errors}
        self.assertIn("scenes.0.beats.0.anchor.prompt", fields)
        self.assertIn("scenes.0.beats.0.anchor.quick_options.0.label", fields)
        self.assertIn("scenes.0.beats.1.anchor.split_options.0", fields)
        self.assertIn("scenes.0.beats.1.anchor.split_options.1", fields)
        self.assertIn("scenes.0.beats.2.anchor.branch_options.0.label", fields)
        self.assertIn("scenes.0.beats.2.anchor.branch_options.1.label", fields)
        self.assertIn("end_behavior.dialogue", fields)
        self.assertIn("branches.br1.end_behavior.dialogue", fields)

    def test_prevents_dangling_load_patches_for_missing_event_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            portrait = root / "portrait.png"
            sprite = root / "sprite.png"
            Image.new("RGBA", (128, 192)).save(portrait)
            Image.new("RGBA", (64, 416)).save(sprite)

            pack = EventAssetPack(
                props=(PropAsset(id="p-miss", slug="missing_cup", name="Missing Cup", texture_ref="event_assets/props/missing.png"),),
                cutscene_maps=(CutsceneMap(id="cm-none", slug="unsaved_cliff", name="Unsaved Cliff", tmx_ref=None, placeholder=False),),
            )
            ev = StoryEvent(
                id="ev-dangling",
                status="ready",
                trigger_location="Town",
                scenes=(
                    _base_cut(
                        beats=(
                            Beat(
                                id="b1",
                                cues=(PropAction(id="pr1", mode="spawn_prop", instance_id="c1", prop_asset_id="p-miss", x=2, y=2),),
                                anchor=DialogueAnchor(text="Hi!"),
                            ),
                        ),
                    ),
                    SceneCut(
                        id="cut-2",
                        name="Cliff",
                        map_ref=MapRef(kind="cutscene_map", target_id="cm-none"),
                        actors=(ActorPlacement(id="a1", actor_id="$npc", x=2, y=2),),
                    ),
                ),
            )
            char = dict(self.character)
            char["events"] = [serialize_event(ev)]
            raw_pack = serialize_event_assets(pack)

            pack_issues = validate_event_pack(char, raw_pack, project_root=root)
            self.assertGreaterEqual(sum(1 for i in pack_issues if i["level"] == "error"), 2)

            val_issues = validate_character(char, portrait, sprite, project_root=root, event_assets=raw_pack)
            self.assertTrue(any(i["level"] == "error" and i["field"].startswith("event_assets.") for i in val_issues))
            with self.assertRaises(ExportValidationError):
                build_mod_archive(char, portrait, sprite, project_root=root, event_assets=raw_pack)

            # Even direct compile_event_pack MUST NEVER emit a Load patch whose FromFile is absent from asset_files
            compiled_pack = compile_event_pack(char, raw_pack, project_root=root)
            for patch in compiled_pack.asset_load_patches:
                self.assertIn(patch["FromFile"], compiled_pack.asset_files)
            self.assertEqual(compiled_pack.asset_load_patches, [])

    def test_allows_canonical_stardew_dialogue_control_tags_and_rejects_bogus_tags(self):
        from meetcute_core.validation import validate_event_dialogue_text

        abigail_4h = "$q 32 null#@! Why are you out here in the rain?$7#$r 32 0 Event_Rain_1#Just doing some work"
        self.assertIsNone(validate_dialogue_text(abigail_4h))
        self.assertIsNone(validate_event_dialogue_text(abigail_4h))

        valid_control_lines = (
            "$p 84#Thanks for your help, @.$h|Better luck next time.",
            "$y 'Want some tea?_Yes_Here you go!$h'",
            "That's all for today.$k",
            "First box.#$e#Second conversation box.",
            "$c 0.5#Lucky line!#Other line.",
            "$d Bus#The bus is running!|Still broken.",
            "Page one.#$b#Page two.",
        )
        for line in valid_control_lines:
            with self.subTest(line=line):
                self.assertIsNone(validate_dialogue_text(line))

        bogus_err = validate_dialogue_text("What is this?$z")
        self.assertIsNotNone(bogus_err)
        self.assertIn("Unsupported dialogue tag '$z'", bogus_err)

        oob_err = validate_dialogue_text("Too high portrait$99")
        self.assertIsNotNone(oob_err)
        self.assertIn("$99", oob_err)


if __name__ == "__main__":
    unittest.main()
