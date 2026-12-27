"""Unit tests for Stardew 1.6 RoutinePack v2 model, migration, simulator, validator, and compiler."""
from __future__ import annotations

import io
import json
import unittest
import zipfile

from PIL import Image

from meetcute_core.event_assets import AnimationClip, EventAssetPack, EventOutfit, FrameStep, TempActorSheet
from meetcute_core.exporting import ExportValidationError, build_mod_archive, validate_character
from meetcute_core.projects import new_project
from meetcute_core.routine import (
    ACTIVE_FESTIVAL_DEFS,
    PASSIVE_FESTIVAL_DEFS,
    ActiveFestivalEntry,
    DesertVendorShopItem,
    FestivalSpot,
    FestivalStagingAction,
    FestivalYearPlan,
    FriendshipGate,
    LocationReplacement,
    PatrolStep,
    RoutinePack,
    ScheduleRule,
    ScheduleStop,
    SpecialDaysPlan,
    is_v2_routine,
    parse_routine,
    routine_structure_issues,
    serialize_routine,
)
from meetcute_core.routine_compiler import (
    compile_animation_description,
    compile_festival_staging_command,
    compile_routine_pack,
    compile_schedule_stop,
    festival_reserved_entry_issues,
    is_reserved_festival_entry_key,
)
from meetcute_core.routine_migration import migrate_character_to_routine, sync_legacy_schedule_fields
from meetcute_core.routine_sim import (
    DayQuery,
    WINTER_STAR_CUTSCENE_WALKWAY,
    find_tile_path,
    simulate_day,
    validate_routine_pack,
)


def _sample_pack_and_assets() -> tuple[RoutinePack, EventAssetPack]:
    clip_photo = AnimationClip(
        id="clip_photo",
        name="Take Photo",
        intro_steps=(FrameStep(28, 1),),
        steps=(FrameStep(28, 2), FrameStep(29, 1), FrameStep(30, 1)),
        outro_steps=(FrameStep(28, 1),),
        frame_ms=160,
        mode="loop",
        schedule_animation_key="mira_photo",
        schedule_dialogue_mode="line",
        schedule_dialogue_text="Hold still for a second!$h",
        pixel_offset=(0, 4),
    )
    clip_sleep = AnimationClip(
        id="clip_sleep",
        name="Sleep",
        intro_steps=(FrameStep(32, 1),),
        steps=(FrameStep(32, 1),),
        outro_steps=(FrameStep(32, 1),),
        schedule_animation_key="mira_sleep",
        schedule_dialogue_mode="silent",
        laying_down=True,
    )
    clip_beach = AnimationClip(
        id="clip_beach",
        name="Beach Lounge",
        intro_steps=(FrameStep(16, 1),),
        steps=(FrameStep(17, 2), FrameStep(18, 2)),
        outro_steps=(FrameStep(16, 1),),
        schedule_animation_key="mira_beach_lounge",
        schedule_dialogue_mode="default",
        laying_down=True,
        pixel_offset=(0, 12),
    )
    outfit = EventOutfit(id="out_dress", name="Festival Dress", suffix="FestivalDress")
    temp = TempActorSheet(id="ta_camera", name="Tripod", slug="tripod", display_name="Tripod", frame_width=16, frame_height=32)
    assets = EventAssetPack(clips=(clip_photo, clip_sleep, clip_beach), outfits=(outfit,), temp_actors=(temp,))

    rule_spring = ScheduleRule(
        id="r_spring",
        name="Spring everyday",
        trigger_kind="season",
        season="spring",
        stops=(
            ScheduleStop(id="s1", time=800, location="Town", x=25, y=55, facing="down", behavior_kind="animation", animation_clip_id="clip_photo", animation_key="mira_photo", dialogue_text="Morning light is best!"),
            ScheduleStop(id="s2", time=1300, time_mode="arrive", location="Beach", x=20, y=15, facing="down", behavior_kind="island_attire", island_attire_action="change_beach"),
            ScheduleStop(id="s2b", time=1400, location="Beach", x=20, y=16, facing="down", behavior_kind="island_attire", island_attire_action="change_normal"),
            ScheduleStop(id="s3", time=1500, location="Town", x=30, y=50, facing="left", behavior_kind="square", square_w=3, square_h=3),
            ScheduleStop(id="s4", time=2200, location="HaleyHouse", x=2, y=5, facing="left", behavior_kind="animation", animation_clip_id="clip_sleep", animation_key="mira_sleep"),
        ),
    )
    rule_rain = ScheduleRule(
        id="r_rain",
        name="Rainy day",
        trigger_kind="rain",
        stops=(
            ScheduleStop(id="r1", time=900, location="Saloon", x=12, y=18, facing="up", dialogue_text="Staying dry!"),
            ScheduleStop(id="r2", time=2100, stop_kind="bed", location="bed", x=0, y=0, facing="down"),
        ),
    )
    rule_mon_goto = ScheduleRule(
        id="r_fall_mon",
        name="Fall Mondays",
        trigger_kind="season_weekday",
        season="fall",
        weekday="Mon",
        goto_target="spring",
    )
    rule_fri_6 = ScheduleRule(
        id="r_fri6",
        name="Friday 6 hearts",
        trigger_kind="weekday_hearts",
        weekday="Fri",
        hearts=6,
        not_friendship=(FriendshipGate(npc="Alex", hearts=6),),
        stops=(
            ScheduleStop(id="f1", time=1000, location="Forest", x=40, y=30, facing="right"),
        ),
    )
    rule_desert = ScheduleRule(
        id="r_desert1",
        name="Desert Festival Day 1",
        trigger_kind="passive_festival",
        passive_festival_id="DesertFestival",
        passive_festival_day=1,
        stops=(
            ScheduleStop(id="d1", time=900, location="Desert", x=18, y=50, facing="down"),
        ),
    )
    rule_green = ScheduleRule(
        id="r_green",
        name="Green Rain Y1",
        trigger_kind="green_rain_y1",
        stops=(
            ScheduleStop(id="g1", time=0, time_mode="start_of_day", location="Saloon", x=14, y=18, facing="down"),
        ),
    )
    rule_married_mon = ScheduleRule(
        id="r_mar_mon",
        name="Married Mondays",
        trigger_kind="marriage_weekday",
        weekday="Mon",
        stops=(
            ScheduleStop(id="m1", time=930, location="Town", x=22, y=60, facing="down"),
            ScheduleStop(id="m2", time=1700, stop_kind="bed", location="bed"),
        ),
    )

    fests = {
        "spring13": ActiveFestivalEntry(
            festival_id="spring13",
            attends=True,
            year1=FestivalYearPlan(
                setup=FestivalSpot(
                    x=34, y=72, facing="right",
                    staging=(
                        FestivalStagingAction(id="a1", kind="show_frame", frame=28, flip=True),
                        FestivalStagingAction(id="a2", kind="position_offset", offset_x=4, offset_y=-8),
                        FestivalStagingAction(id="a3", kind="emote", emote_id=20),
                        FestivalStagingAction(id="a4", kind="add_temp_actor", temp_actor_asset_id="ta_camera", x=35, y=72),
                        FestivalStagingAction(id="a5", kind="warp", x=36, y=74, post_event_key="afterEggHunt"),
                    ),
                ),
                main_event=FestivalSpot(
                    x=32, y=70, facing="down",
                    staging=(
                        FestivalStagingAction(id="m1", kind="animate", phase="main_event", frames=(28, 29, 30), frame_ms=150, loop=True),
                        FestivalStagingAction(
                            id="m2",
                            kind="advanced_move",
                            phase="main_event",
                            loop=True,
                            patrol_steps=(
                                PatrolStep(kind="move", dx=0, dy=2),
                                PatrolStep(kind="move", dx=1, dy=0),
                                PatrolStep(kind="pause", facing="right", duration_ms=2000),
                            ),
                        ),
                    ),
                ),
                dialogue="Ready for the egg hunt!$h",
                spouse_dialogue="Let's win the egg hunt together, @!$l",
            ),
            year2_override=True,
            year2=FestivalYearPlan(
                setup=FestivalSpot(x=38, y=70, facing="left"),
                main_event=FestivalSpot(x=38, y=68, facing="down"),
                dialogue="Year 2 egg hunt!",
            ),
        ),
        "spring24": ActiveFestivalEntry(
            festival_id="spring24",
            attends=True,
            year1=FestivalYearPlan(setup=FestivalSpot(x=13, y=23, facing="down")),
        ),
        "winter8": ActiveFestivalEntry(
            festival_id="winter8",
            attends=True,
            year1=FestivalYearPlan(
                setup=FestivalSpot(x=70, y=32, facing="down"),
                main_event=FestivalSpot(
                    x=72, y=35, facing="up",
                    staging=(FestivalStagingAction(id="w1", kind="jump", phase="main_event", post_event_key="afterIceFishing"),),
                ),
                dialogue="Brrr, it's chilly!",
            ),
        ),
        "winter25": ActiveFestivalEntry(
            festival_id="winter25",
            attends=True,
            year1=FestivalYearPlan(
                setup=FestivalSpot(x=34, y=72, facing="down"),
                dialogue="Happy Feast of the Winter Star!",
            ),
        ),
    }

    special = SpecialDaysPlan(
        flower_dance_can_dance=True,
        flower_dance_accept="I'd love to dance!$h",
        flower_dance_decline="Maybe next year.",
        winter_star_participant="TRUE",
        winter_star_gifts=("(O)395", "(O)220"),
        winter_star_give_before="I got you something special!",
        winter_star_receive_gift="Thank you so much!",
        green_rain_dialogue_y1="The sky turned emerald green!",
        green_rain_dialogue_y2="Green Rain again — at least we're ready this time.",
        can_visit_island="TRUE",
        resort_dialogues={"Resort": "The island breeze is amazing!"},
        desert_vendor_enabled=True,
        desert_vendor_items=(DesertVendorShopItem(item_id="(O)395", price=15, stock=3),),
    )

    pack = RoutinePack(
        rules=(rule_spring, rule_rain, rule_mon_goto, rule_fri_6, rule_desert, rule_green, rule_married_mon),
        festivals=fests,
        special_days=special,
        location_replacements=(LocationReplacement(source_location="CommunityCenter", target_location="Town", x=30, y=50, facing="down"),),
    )
    return pack, assets


class RoutineCoreTests(unittest.TestCase):
    def test_catalog_completeness(self):
        self.assertEqual(len(ACTIVE_FESTIVAL_DEFS), 8)
        self.assertEqual(len(PASSIVE_FESTIVAL_DEFS), 4)
        ids = [f.id for f in ACTIVE_FESTIVAL_DEFS]
        self.assertEqual(ids, ["spring13", "spring24", "summer11", "summer28", "fall16", "fall27", "winter8", "winter25"])
        winter8 = next(f for f in ACTIVE_FESTIVAL_DEFS if f.id == "winter8")
        self.assertEqual(winter8.main_event_layer, "Main-Event")
        self.assertIn("afterIceFishing", winter8.post_event_keys)

    def test_parse_serialize_roundtrip_and_structure_validation(self):
        pack, _ = _sample_pack_and_assets()
        raw = serialize_routine(pack)
        self.assertTrue(is_v2_routine(raw))
        issues = routine_structure_issues(raw)
        self.assertEqual([i for i in issues if i["level"] == "error"], [])

        reparsed = parse_routine(raw)
        self.assertEqual(len(reparsed.rules), len(pack.rules))
        self.assertEqual(reparsed.get_festival("spring13").year1.setup.x, 34)
        self.assertEqual(reparsed.get_festival("spring13").year1.setup.staging[4].post_event_key, "afterEggHunt")
        self.assertTrue(reparsed.special_days.desert_vendor_enabled)
        self.assertEqual(reparsed.special_days.desert_vendor_items[0].price, 15)

        # Invalid structure caught at boundary
        bad_issues = routine_structure_issues({"schema_version": 2, "rules": [{"id": "", "stops": [{"time": 9999}]}]})
        self.assertTrue(any(i["level"] == "error" for i in bad_issues))

    def test_migration_and_legacy_sync(self):
        char = new_project()["character"]
        char["schedule"] = [
            {"id": "st1", "time": "09:00", "location": "Town", "x": 20, "y": 40, "facing": "down", "activity": "Coffee"},
            {"id": "st2", "time": "22:00", "location": "bed", "x": 0, "y": 0, "facing": "down", "activity": ""},
        ]
        char["life"] = {
            "routines": [
                {
                    "id": "lr1",
                    "name": "Rainy hangout",
                    "enabled": True,
                    "conditions": {"weather": "rainy", "season": "any", "weekday": "any", "relationship": "any", "min_hearts": 0},
                    "stops": [{"id": "rs1", "time": "1000", "location": "Saloon", "x": 12, "y": 18, "facing": "up", "activity": ""}],
                }
            ]
        }
        pack = migrate_character_to_routine(char)
        self.assertGreaterEqual(len(pack.rules), 2)
        self.assertEqual(pack.rules[0].stops[0].time, 900)
        self.assertEqual(pack.rules[0].stops[1].stop_kind, "bed")

        synced = sync_legacy_schedule_fields(char, pack)
        self.assertTrue(is_v2_routine(synced["routine"]))
        self.assertEqual(len(synced["schedule"]), 2)
        self.assertEqual(synced["schedule"][0]["location"], "Town")

    def test_15_tier_day_simulator(self):
        pack, _ = _sample_pack_and_assets()

        # 1. Active festival beats everything (Spring 13)
        sim_egg = simulate_day(pack, DayQuery(season="spring", day=13, year=1))
        self.assertEqual(sim_egg.active_festival_id, "spring13")
        self.assertTrue(sim_egg.active_festival_attends)
        self.assertEqual(sim_egg.active_festival_map, "Town-EggFestival")

        # Year 2 parity switches to Town-EggFestival2
        sim_egg_y2 = simulate_day(pack, DayQuery(season="spring", day=13, year=2))
        self.assertEqual(sim_egg_y2.active_festival_year, 2)
        self.assertEqual(sim_egg_y2.active_festival_map, "Town-EggFestival2")

        # 2. Passive Festival (Desert Festival Day 1 = Spring 15)
        sim_desert = simulate_day(pack, DayQuery(season="spring", day=15, year=1))
        self.assertEqual(sim_desert.passive_festival_id, "DesertFestival")
        self.assertEqual(sim_desert.winning_key, "DesertFestival_1")

        # 3. Rain beats seasonal everyday
        sim_rain = simulate_day(pack, DayQuery(season="spring", day=2, weather="rainy"))
        self.assertEqual(sim_rain.winning_key, "rain")

        # 4. Green Rain Year 1
        sim_gr = simulate_day(pack, DayQuery(season="summer", day=5, year=1, weather="green_rain"))
        self.assertEqual(sim_gr.winning_key, "GreenRain")

        # 5. GOTO chain resolution (Fall Monday -> spring)
        sim_goto = simulate_day(pack, DayQuery(season="fall", day=1, year=1))
        self.assertEqual(sim_goto.winning_key, "spring")
        self.assertTrue(sim_goto.goto_trace)

        # 6. Married weekday beats single schedule; Married sunny Sat without rule activates Spouse Patio
        sim_mar_mon = simulate_day(pack, DayQuery(season="spring", day=1, married=True))
        self.assertEqual(sim_mar_mon.winning_key, "marriage_Mon")
        sim_patio = simulate_day(pack, DayQuery(season="spring", day=6, married=True, weather="sunny"))
        self.assertTrue(sim_patio.spouse_patio_active)

    def test_astar_pathfinding(self):
        # 5x5 grid with a vertical wall at x=2 except doorway at (2, 4)
        w, h = 5, 5
        grid = bytearray(w * h)
        for y in range(4):
            grid[y * w + 2] = 1
        path = find_tile_path(bytes(grid), w, h, (0, 0), (4, 0))
        self.assertIsNotNone(path)
        self.assertEqual(path[0], (0, 0))
        self.assertEqual(path[-1], (4, 0))
        self.assertIn((2, 4), path)
        for x, y in path[1:-1]:
            self.assertEqual(grid[y * w + x], 0)

    def test_validation_catches_walkway_sleep_and_outfit_bounds(self):
        pack, assets = _sample_pack_and_assets()
        # Clean pack has 0 errors when default/spring/winter sheets have 52 frames and beach has 20 frames
        ok_issues = validate_routine_pack(
            pack,
            event_assets=assets,
            character={"romanceable": True},
            outfit_frame_counts={"default": 52, "spring": 52, "beach": 20},
        )
        self.assertEqual([i for i in ok_issues if i["level"] == "error"], [])

        # Blocking Winter Star walkway triggers warning
        wx, wy = next(iter(WINTER_STAR_CUTSCENE_WALKWAY))
        bad_ws = ActiveFestivalEntry(
            festival_id="winter25",
            attends=True,
            year1=FestivalYearPlan(setup=FestivalSpot(x=wx, y=wy, facing="down")),
        )
        bad_pack = RoutinePack(rules=pack.rules, festivals={**pack.festivals, "winter25": bad_ws})
        ws_issues = validate_routine_pack(bad_pack, event_assets=assets, outfit_frame_counts={"default": 52})
        self.assertTrue(any("walkway" in i["message"].lower() for i in ws_issues))

        # Out-of-bounds frame on default sheet triggers error
        small_issues = validate_routine_pack(pack, event_assets=assets, outfit_frame_counts={"default": 16})
        self.assertTrue(any(i["level"] == "error" for i in small_issues))

    def test_compiler_formats_and_full_export_archive(self):
        pack, assets = _sample_pack_and_assets()

        # 1. Animation descriptions compilation (3/4/5/6-part + silent + laying_down + offset + empty Part 3 //)
        k1, v1, d1 = compile_animation_description(assets.clips[0])
        self.assertEqual(k1, "mira_photo")
        self.assertEqual(v1, "28/28 28 29 30/28/Strings\\animationDescriptions:mira_photo/offset 0 4")
        self.assertEqual(d1, "Hold still for a second!$h")

        k2, v2, _ = compile_animation_description(assets.clips[1])
        self.assertEqual(k2, "mira_sleep")
        self.assertEqual(v2, "32/32/32/silent/laying_down")

        k3, v3, _ = compile_animation_description(assets.clips[2])
        self.assertEqual(k3, "mira_beach_lounge")
        # Empty Part 3 ("") MUST preserve `//` before laying_down/offset!
        self.assertEqual(v3, "16/17 17 18 18/16//laying_down/offset 0 12")

        # 2. Schedule stop compilation (`a<time>`, `change_beach`, `square_3_3`, `bed`)
        clip_lookup = {c.id: c for c in assets.clips}
        sched_strings: dict[str, str] = {}
        s_beach = compile_schedule_stop(
            pack.rules[0].stops[1],
            npc_id="Mod_Mira",
            rule_key="spring",
            stop_index=1,
            clip_lookup=clip_lookup,
            schedule_strings=sched_strings,
        )
        self.assertEqual(s_beach, "a1300 Beach 20 15 2 change_beach")
        s_sq = compile_schedule_stop(
            pack.rules[0].stops[3],
            npc_id="Mod_Mira",
            rule_key="spring",
            stop_index=3,
            clip_lookup=clip_lookup,
            schedule_strings=sched_strings,
        )
        self.assertEqual(s_sq, "1500 Town 30 50 3 square_3_3")

        # 3. Festival staging commands
        cmd_adv = compile_festival_staging_command(
            FestivalStagingAction(
                id="am",
                kind="advanced_move",
                loop=True,
                patrol_steps=(
                    PatrolStep(kind="move", dx=0, dy=2),
                    PatrolStep(kind="move", dx=1, dy=0),
                    PatrolStep(kind="pause", facing="right", duration_ms=2000),
                ),
            ),
            actor_token="Mod_Mira",
            clip_lookup=clip_lookup,
        )
        self.assertIn("advancedMove Mod_Mira true 0 2 1 0 1 2000", cmd_adv)

        # 4. Full RoutinePack compilation
        char = new_project()["character"]
        char["name"] = "Mira"
        char["internal_name"] = "Mira"
        char["routine"] = serialize_routine(pack)
        compiled = compile_routine_pack(char, pack, npc_id="MeetCute.Mira_Mira", mod_id="MeetCute.Mira", event_assets=assets)
        self.assertIn("spring", compiled.schedule_entries)
        self.assertIn("rain", compiled.schedule_entries)
        self.assertIn("GreenRain", compiled.schedule_entries)
        self.assertIn("DesertFestival_1", compiled.schedule_entries)
        self.assertIn("CommunityCenter_Replacement", compiled.schedule_entries)
        self.assertEqual(compiled.schedule_entries["fall_Mon"], "GOTO spring")

        targets = [p.get("Target") for p in compiled.patches]
        self.assertIn("Data/animationDescriptions", targets)
        self.assertIn("Strings/animationDescriptions", targets)
        self.assertIn("Data/Festivals/spring13", targets)
        self.assertIn("Data/Festivals/winter8", targets)
        self.assertIn("Data/Festivals/winter25", targets)
        self.assertIn("Data/Shops", targets)

        # Check winter8 Main-Event hyphenation & post-event anchor injection via TextOperations
        w8_ops = [op for p in compiled.patches if p.get("Target") == "Data/Festivals/winter8" for op in p.get("TextOperations", [])]
        w8_targets = {tuple(op.get("Target", ())) for op in w8_ops}
        self.assertIn(("Entries", "Main-Event_additionalCharacters"), w8_targets)
        self.assertIn(("Entries", "afterIceFishing"), w8_targets)

        # Check spring13 Y2 override & afterEggHunt post-event anchor via TextOperations
        s13_ops = [op for p in compiled.patches if p.get("Target") == "Data/Festivals/spring13" for op in p.get("TextOperations", [])]
        s13_targets = {tuple(op.get("Target", ())) for op in s13_ops}
        self.assertIn(("Entries", "Set-Up_additionalCharacters_y2"), s13_targets)
        self.assertIn(("Entries", "afterEggHunt"), s13_targets)

        # 5. Full Content Patcher zip archive via exporting.build_mod_archive
        p_buf = io.BytesIO()
        Image.new("RGBA", (128, 192), (200, 120, 120, 255)).save(p_buf, format="PNG")
        s_buf = io.BytesIO()
        Image.new("RGBA", (64, 416), (120, 180, 220, 255)).save(s_buf, format="PNG")
        p_buf.seek(0)
        s_buf.seek(0)

        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as tmp:
            pp = Path(tmp) / "p.png"
            sp = Path(tmp) / "s.png"
            pp.write_bytes(p_buf.getvalue())
            sp.write_bytes(s_buf.getvalue())
            issues = validate_character(char, pp, sp, event_assets=assets)
            self.assertEqual([i for i in issues if i["level"] == "error"], [])
            archive_bytes = build_mod_archive(char, pp, sp, event_assets=assets)
            with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
                names = set(zf.namelist())
                prefix = next(n.split("/")[0] for n in names if n.endswith("content.json"))
                content = json.loads(zf.read(f"{prefix}/content.json"))
                sched = json.loads(zf.read(f"{prefix}/assets/schedule.json"))
                self.assertIn("spring", sched)
                self.assertIn("DesertFestival_1", sched)
                cp_targets = {c.get("Target") for c in content["Changes"]}
                self.assertIn("Data/animationDescriptions", cp_targets)
                self.assertIn("Data/Festivals/spring13", cp_targets)
                self.assertIn("Data/Shops", cp_targets)

    def test_reserved_festival_script_keys_are_blocked_while_npc_scoped_keys_survive(self):
        # Reserved vanilla 1.6.15 cutscene/control keys MUST be rejected
        for reserved in (
            "afterEggHunt",
            "afterEggHunt_y2",
            "afterIceFishing",
            "afterIceFishing_y2",
            "mainEvent",
            "mainEvent_y2",
            "set-up",
            "set-up_y2",
            "Set-Up_additionalCharacters",
            "Set-Up_additionalCharacters_y2",
            "MainEvent_additionalCharacters",
            "MainEvent_additionalCharacters_y2",
            "Main-Event_additionalCharacters",
            "Main-Event_additionalCharacters_y2",
            "conditions",
            "name",
            "shop",
            "shop_y2",
            "secretSanta",
            "secretSanta_y2",
            "afterLuauSoup",
            "governorReaction0",
            "AbbyWin",
            "DickWin",
            "OtherPlayerWin",
        ):
            with self.subTest(reserved=reserved):
                self.assertTrue(is_reserved_festival_entry_key(reserved))

        # Safe NPC-scoped festival dialogue keys MUST remain allowed
        for safe in (
            "MeetCute.Clara_Clara",
            "MeetCute.Clara_Clara_y2",
            "MeetCute.Clara_Clara_spouse",
            "MeetCute.Clara_Clara_roommate",
            "afterEggHunt_MeetCute.Clara_Clara",
            "afterIceFishing_MeetCute.Clara_Clara",
        ):
            with self.subTest(safe=safe):
                self.assertFalse(is_reserved_festival_entry_key(safe))

        npc_id = "MeetCute.Clara_Clara"
        pack = RoutinePack(
            rules=(
                ScheduleRule(
                    id="r_sp",
                    name="Spring",
                    trigger_kind="season",
                    season="spring",
                    stops=(ScheduleStop(id="s1", time=800, location="Town", x=32, y=62, facing="down"),),
                ),
            ),
            festivals={
                "spring13": ActiveFestivalEntry(
                    festival_id="spring13",
                    attends=True,
                    year1=FestivalYearPlan(
                        setup=FestivalSpot(x=32, y=62, facing="down"),
                        dialogue="Egg hunt time!",
                        extra_dialogue={
                            "afterEggHunt": "Would overwrite award cutscene!",
                            "mainEvent": "Would overwrite mainEvent!",
                            f"afterEggHunt_{npc_id}": "Safe NPC-scoped post-hunt line!",
                        },
                    ),
                    year2_override=True,
                    year2=FestivalYearPlan(
                        setup=FestivalSpot(x=33, y=62, facing="down"),
                        dialogue="Year 2 egg hunt!",
                        extra_dialogue={
                            "set-up": "Would overwrite set-up_y2!",
                            "Set-Up_additionalCharacters": "Would wipe vanilla actors!",
                        },
                    ),
                ),
                "winter8": ActiveFestivalEntry(
                    festival_id="winter8",
                    attends=True,
                    year1=FestivalYearPlan(
                        setup=FestivalSpot(x=68, y=20, facing="down"),
                        extra_dialogue={"afterIceFishing": "Would soft-lock ice fishing!"},
                    ),
                ),
            },
        )

        # Direct compile_routine_pack MUST strip reserved keys from Entries and emit warnings
        char = new_project()["character"]
        char.update(name="Clara", internal_name="Clara", routine=serialize_routine(pack))
        compiled = compile_routine_pack(char, pack, npc_id=npc_id, mod_id="MeetCute.Clara")
        s13 = next(p for p in compiled.patches if p.get("Target") == "Data/Festivals/spring13")
        w8 = next(p for p in compiled.patches if p.get("Target") == "Data/Festivals/winter8")
        for forbidden in ("afterEggHunt", "mainEvent", "set-up_y2", "Set-Up_additionalCharacters_y2"):
            self.assertNotIn(forbidden, s13.get("Entries", {}))
        self.assertNotIn("afterIceFishing", w8.get("Entries", {}))
        self.assertEqual(s13["Entries"][f"afterEggHunt_{npc_id}"], "Safe NPC-scoped post-hunt line!")
        self.assertGreaterEqual(len(compiled.warnings), 5)

        # Validator MUST flag reserved keys as errors and block export
        reserved_issues = festival_reserved_entry_issues(pack)
        self.assertEqual(len(reserved_issues), 5)
        self.assertTrue(all(i["level"] == "error" for i in reserved_issues))

        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            pp = Path(tmp) / "p.png"
            sp = Path(tmp) / "s.png"
            Image.new("RGBA", (128, 192), (200, 120, 120, 255)).save(pp)
            Image.new("RGBA", (64, 416), (120, 180, 220, 255)).save(sp)
            issues = validate_character(char, pp, sp)
            self.assertTrue(any(i["level"] == "error" and "afterEggHunt" in i["message"] for i in issues))
            self.assertTrue(any(i["level"] == "error" and "afterIceFishing" in i["message"] for i in issues))
            with self.assertRaises(ExportValidationError):
                build_mod_archive(char, pp, sp)

    def test_patio_dialogue_compiles_to_marriage_dialogue_target(self):
        npc_id = "MeetCute.Alder_Alder"
        pack = RoutinePack(
            rules=(
                ScheduleRule(
                    id="r_sp",
                    name="Spring",
                    trigger_kind="season",
                    season="spring",
                    stops=(ScheduleStop(id="s1", time=800, location="Town", x=32, y=62, facing="down"),),
                ),
            ),
            special_days=SpecialDaysPlan(
                patio_dialogue="A quiet morning on the patio, @.$h",
                green_rain_dialogue_y1="Look at the green sky!",
            ),
        )
        char = new_project()["character"]
        char.update(name="Alder", internal_name="Alder", routine=serialize_routine(pack))
        compiled = compile_routine_pack(char, pack, npc_id=npc_id, mod_id="MeetCute.Alder")

        self.assertNotIn(f"patio_{npc_id}", compiled.dialogue_entries)
        self.assertEqual(compiled.marriage_dialogue_entries[f"patio_{npc_id}"], "A quiet morning on the patio, @.$h")

        reg_patch = next(p for p in compiled.patches if p.get("Target") == f"Characters/Dialogue/{npc_id}")
        self.assertNotIn(f"patio_{npc_id}", reg_patch["Entries"])
        self.assertEqual(reg_patch["Entries"]["GreenRain"], "Look at the green sky!")

        marriage_patch = next(p for p in compiled.patches if p.get("Target") == f"Characters/Dialogue/MarriageDialogue{npc_id}")
        self.assertEqual(marriage_patch["Entries"][f"patio_{npc_id}"], "A quiet morning on the patio, @.$h")


if __name__ == "__main__":
    unittest.main()
