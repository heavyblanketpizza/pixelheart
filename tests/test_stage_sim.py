"""Behavioral & performance tests for pure-Python live Stage Simulator (stage_sim.py)."""
from __future__ import annotations

import subprocess
import sys
import time
import unittest

from meetcute_core.event_assets import (
    AnimationClip,
    CutsceneMap,
    EventAssetPack,
    EventOutfit,
    FrameStep,
    PropAsset,
    TempActorSheet,
)
from meetcute_core.stage_sim import (
    DEFAULT_VIEWPORT_TILES,
    RAINY_TWILIGHT_MULTIPLY_RGB,
    StageActorState,
    StageCameraState,
    StageDialogueOverlay,
    StageFrame,
    StageLightingState,
    StagePropState,
    StageWalkGhost,
    advance_playback_cursor,
    clear_stage_sim_cache,
    compute_beat_duration_ms,
    evaluate_scene_at,
    resolve_choice_cursor,
    rewind_choice_cursor,
    snap_camera_pan,
    step_cursor,
)
from meetcute_core.story import (
    ActorFx,
    ActorMotion,
    ActorPlacement,
    AmbientMood,
    Beat,
    BranchOption,
    CameraAction,
    CameraStart,
    ChoiceAnchor,
    ChoiceBranch,
    DialogueAnchor,
    EventTrigger,
    FadeAnchor,
    InitialPropPlacement,
    MapRef,
    MoodAudioAction,
    OutfitAction,
    PauseAnchor,
    PropAction,
    QuickReplyOption,
    SceneCut,
    SceneTransition,
    SpriteAction,
    StoryEffect,
    StoryEvent,
    TileAction,
    TileRect,
    WaitMotionAnchor,
    WalkAction,
    Waypoint,
    new_kiss_beat,
    serialize_event,
)
from meetcute_core.story_compiler import compile_event
from meetcute_core.vanilla_story import parse_vanilla_event_to_v2
import scripts.verify_canonical_heart_events as corpus_oracle


def _detect_stardew_events_dir():
    try:
        return corpus_oracle.resolve_events_dir(None)
    except FileNotFoundError:
        return None


class StageSimZeroQtTests(unittest.TestCase):
    def test_stage_sim_imports_zero_qt_modules(self):
        code = (
            "import sys; import meetcute_core.stage_sim; "
            "qt = [m for m in sys.modules if m.startswith(('PySide', 'PyQt'))]; "
            "assert not qt, f'Unexpected Qt imports: {qt}'; print('OK')"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(proc.stdout.strip(), "OK")


class StageSimCoreBehaviorTests(unittest.TestCase):
    def setUp(self):
        clear_stage_sim_cache()

    def test_multi_cut_actors_outfits_animations_kiss_slides_and_fx(self):
        clip = AnimationClip(
            id="clip_guitar",
            name="Guitar",
            target_actor="$npc",
            steps=(FrameStep(16, repeat=2), FrameStep(17, repeat=1), FrameStep(18, repeat=1)),
            frame_ms=100,
            mode="ping_pong",
            flip=True,
        )
        clip_once = AnimationClip(
            id="clip_bow",
            name="Bow",
            target_actor="$npc",
            steps=(FrameStep(20, 1), FrameStep(21, 1)),
            frame_ms=100,
            mode="once",
        )
        clip_hold = AnimationClip(
            id="clip_sit",
            name="Sit",
            target_actor="$npc",
            steps=(FrameStep(24, 1), FrameStep(25, 1)),
            frame_ms=100,
            mode="hold_last",
        )
        outfit = EventOutfit(
            id="outfit_gala",
            name="Gala",
            actor_id="$npc",
            suffix="Gala",
            sprite_ref="event_assets/outfits/gala/sprite.png",
            portrait_ref="event_assets/outfits/gala/portrait.png",
        )
        prop_drift = PropAsset(
            id="prop_petal",
            slug="petal",
            name="Drifting Petal",
            frame_width=16,
            frame_height=16,
            frame_count=4,
            frame_ms=100,
            mode="loop",
            loops=10,
            scale=1,
        )
        temp_actor = TempActorSheet(
            id="ta_boat",
            slug="boat_npc",
            name="Marcello",
            display_name="Captain Marcello",
            frame_width=32,
            frame_height=32,
        )
        cutscene_map = CutsceneMap(
            id="cm_cliff",
            slug="starlit_cliff",
            name="Starlit Cliff",
            is_outdoors=True,
        )
        assets = EventAssetPack(
            clips=(clip, clip_once, clip_hold),
            outfits=(outfit,),
            props=(prop_drift,),
            temp_actors=(temp_actor,),
            cutscene_maps=(cutscene_map,),
        )

        kiss_beat = new_kiss_beat("$npc", npc_dx=-20, farmer_dx=20, steps=4, step_ms=50, pause_ms=800)

        cut0 = SceneCut(
            id="cut0",
            name="Beach Pier",
            map_ref=MapRef(kind="vanilla", target_id="Beach"),
            music="ocean",
            camera_start=CameraStart(mode="actor", actor="$npc", x=20, y=15, clamp=True),
            ambient_mood=AmbientMood(lighting_mode="natural"),
            actors=(
                ActorPlacement(id="a1", actor_id="$npc", x=10, y=10, facing=2),
                ActorPlacement(id="a2", actor_id="farmer", x=10, y=12, facing=0),
                ActorPlacement(id="a3", actor_id="Abigail", x=-100, y=-100, facing=2, offstage=True),
            ),
            initial_props=(
                InitialPropPlacement(instance_id="lantern0", lantern_radius=4, x=9, y=10),
            ),
            invisible_rects=(TileRect(x=8, y=8, width=2, height=2),),
            beats=(
                # Beat 0: Outfit + ping_pong clip + emote + jump + shake + jitter + eyes + swim + hide_shadow + textAboveHead + farmer_eat + itemAboveHead + drifting prop + fx_preset + tile action
                Beat(
                    id="b0",
                    cues=(
                        OutfitAction(id="c_out", actor="$npc", outfit_id="outfit_gala"),
                        SpriteAction(id="c_anim", mode="animate", actor="$npc", clip_id="clip_guitar"),
                        ActorFx(id="c_em", effect="emote", actor="$npc", emote_id=20),
                        ActorFx(id="c_jmp", effect="jump", actor="$npc", velocity=8.0),
                        ActorFx(id="c_shk", effect="shake", actor="$npc", duration_ms=500),
                        ActorFx(id="c_jit", effect="jitter_start", actor="farmer"),
                        ActorFx(id="c_eye", effect="eyes", actor="farmer", eye_state=5),
                        ActorFx(id="c_swm", effect="swim_start", actor="$npc"),
                        ActorFx(id="c_shd", effect="hide_shadow", actor="$npc"),
                        ActorFx(id="c_txt", effect="text_above_head", actor="$npc", text="Look!"),
                        ActorFx(id="c_eat", effect="farmer_eat", actor="farmer", item_id="346"),
                        StoryEffect(id="c_itm", mode="item_above_head", target_id="74"),
                        PropAction(
                            id="c_prp",
                            mode="spawn_prop",
                            instance_id="petal1",
                            prop_asset_id="prop_petal",
                            x=10.0,
                            y=9.0,
                            motion=(2.0, 0.0),
                            acceleration=(0.0, 0.5),
                        ),
                        PropAction(id="c_fx1", mode="fx_preset", preset="electric_sparks", x=11.0, y=10.0),
                        PropAction(id="c_fx2", mode="fx_preset", preset="sword_swipe", x=12.0, y=10.0),
                        PropAction(id="c_ta", mode="spawn_temp_actor", temp_actor_id="ta_boat", instance_name="marcello", x=14.0, y=10.0, facing=3),
                        TileAction(id="c_tl", mode="change_tile", layer="Buildings", x=5, y=5, tile_index=42),
                    ),
                    anchor=PauseAnchor(duration_ms=1000),
                ),
                # Beat 1: Uncapped large pixel offset (Harvey +558px!) + clip_once + stop jitter
                Beat(
                    id="b1",
                    cues=(
                        ActorMotion(id="c_off", mode="position_offset", actor="farmer", dx_px=0, dy_px=-558, smooth_steps=1),
                        ActorFx(id="c_jstop", effect="jitter_stop", actor="farmer"),
                        SpriteAction(id="c_once", mode="animate", actor="$npc", clip_id="clip_bow"),
                        PropAction(id="c_rem", mode="remove_prop", instance_id="lantern0"),
                    ),
                    anchor=PauseAnchor(duration_ms=400),
                ),
                # Beat 2: Kiss beat (smooth interleaved dual positionOffset + kiss_frame + farmer 101 + floating_heart + dwop)
                kiss_beat,
                # Beat 3: hold_last clip + dialogue with #$b# pages and $h expression
                Beat(
                    id="b3",
                    cues=(SpriteAction(id="c_hl", mode="animate", actor="$npc", clip_id="clip_sit"),),
                    anchor=DialogueAnchor(style="speak", actor="$npc", text="First page!$h#$b#Second page!$l"),
                ),
            ),
        )

        cut1 = SceneCut(
            id="cut1",
            name="Starlit Cliff",
            map_ref=MapRef(kind="cutscene_map", target_id="cm_cliff"),
            transition_in=SceneTransition(kind="fade_unfade"),
            music="starlight",
            camera_start=CameraStart(mode="follow"),
            ambient_mood=AmbientMood(lighting_mode="unlit_bright"),
            actors=(
                ActorPlacement(id="c1_a1", actor_id="$npc", x=6, y=6, facing=1),
                ActorPlacement(id="c1_a2", actor_id="farmer", x=8, y=6, facing=3),
            ),
            beats=(
                Beat(
                    id="c1_b0",
                    anchor=FadeAnchor(direction="to_black", speed=0.01),
                ),
            ),
        )

        ev = StoryEvent(
            id="ev_full",
            name="Full Feature Test",
            trigger_location="Beach",
            trigger=EventTrigger(min_hearts=4, weathers=("rainy",)),
            scenes=(cut0, cut1),
        )

        # Beat 0 at elapsed_ms=260ms
        f0 = evaluate_scene_at(ev, assets, 0, 0, elapsed_ms=260, farmer_name="Robin")
        self.assertIsInstance(f0, StageFrame)
        self.assertEqual(f0.active_location, "Beach")
        self.assertTrue(f0.is_outdoors)
        # Honest outdoor rain lighting (MF-5)!
        self.assertTrue(f0.lighting.rain_overrides_ambient)
        self.assertEqual(f0.lighting.multiply_rgb, RAINY_TWILIGHT_MULTIPLY_RGB)
        npc = f0.actor("$npc")
        self.assertIsNotNone(npc)
        self.assertEqual(npc.outfit_id, "outfit_gala")
        self.assertEqual(npc.outfit_suffix, "Gala")
        self.assertEqual(npc.portrait_outfit_id, "outfit_gala")
        # ping_pong steps (16, 16, 17, 18) -> expanded (16, 16, 17, 18, 17, 16): at 260ms // 100 = step 2 -> frame 17!
        self.assertEqual(npc.frame_index, 17)
        self.assertTrue(npc.flip)
        self.assertEqual(npc.emote_id, 20)
        self.assertLess(npc.jump_offset_px, 0.0)
        self.assertNotEqual(npc.shake_offset_px, (0.0, 0.0))
        self.assertTrue(npc.swimming)
        self.assertTrue(npc.hide_shadow)
        self.assertEqual(npc.text_above_head, "Look!")
        farmer = f0.actor("farmer")
        self.assertEqual(farmer.display_name, "Robin")
        self.assertEqual(farmer.eyes_state, 5)
        self.assertEqual(farmer.eating_item_id, "346")
        self.assertEqual(farmer.item_above_head, "74")
        self.assertNotEqual(farmer.shake_offset_px, (0.0, 0.0))  # jittering!
        abi = f0.actor("Abigail")
        self.assertTrue(abi.offstage)
        marcello = f0.actor("marcello")
        self.assertIsNotNone(marcello)
        self.assertTrue(marcello.is_temp_actor)
        self.assertEqual(marcello.display_name, "Captain Marcello")
        self.assertEqual(marcello.frame_size, (32, 32))
        # Drifting prop moved rightward & downward under motion+acceleration
        petal = next(p for p in f0.props if p.instance_id == "petal1")
        self.assertGreater(petal.x, 10.0)
        self.assertGreater(petal.y, 9.0)
        self.assertEqual(petal.frame_index, 2)
        self.assertTrue(any(t.mode == "change_tile" and t.tile_index == 42 for t in f0.tile_overlays))
        self.assertTrue(any(t.mode == "make_invisible" and t.x == 8 for t in f0.tile_overlays))

        # Beat 1: uncapped -558px offset + once animation finishes by 300ms + lantern removed
        f1 = evaluate_scene_at(ev, assets, 0, 1, elapsed_ms=300)
        self.assertEqual(f1.actor("farmer").pixel_offset, (0.0, -558.0))
        self.assertIsNone(f1.actor("$npc").frame_index)  # once clip (2*100ms) completed -> reverted to idle
        self.assertFalse(any(p.instance_id == "lantern0" for p in f1.props))

        # Beat 2 (kiss beat): mid-slide at 100ms (half of 4*50=200ms)
        f2_mid = evaluate_scene_at(ev, assets, 0, 2, elapsed_ms=100)
        self.assertAlmostEqual(f2_mid.actor("$npc").pixel_offset[0], -10.0, places=2)
        self.assertAlmostEqual(f2_mid.actor("farmer").pixel_offset[0], 10.0, places=2)
        self.assertTrue(f2_mid.actor("$npc").kiss_frame)
        self.assertEqual(f2_mid.actor("farmer").frame_index, 101)
        self.assertTrue(any(p.preset == "floating_heart" for p in f2_mid.props))
        self.assertIn("dwop", f2_mid.active_sounds)

        # Beat 3: dialogue pages advance over elapsed_ms; hold_last holds frame 25
        f3_p0 = evaluate_scene_at(ev, assets, 0, 3, elapsed_ms=250)
        self.assertEqual(f3_p0.actor("$npc").frame_index, 25)
        self.assertIsNotNone(f3_p0.dialogue)
        self.assertEqual(f3_p0.dialogue.current_page, 0)
        self.assertEqual(f3_p0.dialogue.emotion_index, 1)  # $h = Happy = 1
        self.assertEqual(f3_p0.dialogue.portrait_outfit_id, "outfit_gala")
        f3_p1 = evaluate_scene_at(ev, assets, 0, 3, elapsed_ms=2500)
        self.assertEqual(f3_p1.dialogue.current_page, 1)
        self.assertEqual(f3_p1.dialogue.emotion_index, 4)  # $l = Love = 4

        # Cut 1: CutsceneMap -> active_location == "Temp", unlit_bright -> full bright, follow_farmer camera
        f_cut1 = evaluate_scene_at(ev, assets, 1, 0, elapsed_ms=800)
        self.assertEqual(f_cut1.active_location, "Temp")
        self.assertEqual(f_cut1.music, "starlight")
        self.assertEqual(f_cut1.lighting.lighting_mode, "unlit_bright")
        self.assertFalse(f_cut1.lighting.rain_overrides_ambient)
        self.assertEqual(f_cut1.lighting.multiply_rgb, (255, 255, 255))
        self.assertGreater(f_cut1.lighting.fade_alpha, 0.3)
        self.assertEqual(f_cut1.camera.mode, "follow")
        self.assertEqual((f_cut1.camera.x, f_cut1.camera.y), (8.0, 6.0))

    def test_walk_interpolation_speed_cycle_final_facing_and_ghosts(self):
        ev = StoryEvent(
            id="ev_walk",
            name="Walk Test",
            trigger_location="Town",
            scenes=(
                SceneCut(
                    id="c0",
                    map_ref=MapRef(kind="vanilla", target_id="Town"),
                    actors=(ActorPlacement(id="a1", actor_id="$npc", x=10, y=10, facing=2),),
                    beats=(
                        Beat(
                            id="w1",
                            anchor=WalkAction(
                                id="wa1",
                                blocking=True,
                                actor="$npc",
                                waypoints=(Waypoint(x=13, y=12),),  # 3 right + 2 down = 5 tiles
                                final_facing=0,  # Turn UP after reaching (13, 12)!
                                speed=2,
                            ),
                        ),
                        Beat(id="after", anchor=PauseAnchor(duration_ms=200)),
                    ),
                ),
            ),
        )
        # 5 tiles at 1.875 tiles/s = 2666.67 ms
        dur = compute_beat_duration_ms(ev.scenes[0].beats[0], evaluate_scene_at(ev, None, 0, -1, 0))
        self.assertAlmostEqual(dur, round(5000.0 / 1.875), delta=2)

        # At 800ms -> 1.5 tiles right -> x=11.5, y=10.0, facing=1 (right), walk cycle active
        f_mid1 = evaluate_scene_at(ev, None, 0, 0, elapsed_ms=800)
        npc_mid1 = f_mid1.actor("$npc")
        self.assertAlmostEqual(npc_mid1.x, 11.5, places=2)
        self.assertAlmostEqual(npc_mid1.y, 10.0, places=2)
        self.assertEqual(npc_mid1.facing, 1)
        self.assertTrue(npc_mid1.is_walking)
        self.assertEqual(npc_mid1.walk_cycle_frame, (800 // 150) % 4)
        self.assertEqual(len(f_mid1.walk_ghosts), 1)
        self.assertEqual(f_mid1.walk_ghosts[0].points, ((10.0, 10.0), (13.0, 10.0), (13.0, 12.0)))
        self.assertEqual(f_mid1.walk_ghosts[0].final_facing, 0)

        # At end of walk & next beat: arrived at (13, 12) preserving final_facing=0!
        f_next = evaluate_scene_at(ev, None, 0, 1, elapsed_ms=0)
        npc_end = f_next.actor("$npc")
        self.assertEqual((npc_end.x, npc_end.y), (13.0, 12.0))
        self.assertEqual(npc_end.facing, 0)
        self.assertFalse(npc_end.is_walking)

    def test_camera_integer_slope_matches_compiler_and_custom_lighting_clamped_254(self):
        ev = StoryEvent(
            id="ev_cam",
            name="Camera & Lighting",
            trigger_location="Saloon",
            scenes=(
                SceneCut(
                    id="c0",
                    map_ref=MapRef(kind="vanilla", target_id="Saloon"),
                    camera_start=CameraStart(mode="tile", x=10, y=10, clamp=True),
                    ambient_mood=AmbientMood(lighting_mode="custom", tint_hex="#000000", darkness=1.0),
                    actors=(ActorPlacement(id="a1", actor_id="$npc", x=10, y=10),),
                    beats=(
                        Beat(
                            id="b_pan",
                            cues=(
                                CameraAction(
                                    id="cam1",
                                    mode="pan_to_tile",
                                    x=16,
                                    y=12,
                                    duration_ms=2000,
                                    wait_until_done=True,
                                ),
                                MoodAudioAction(
                                    id="pulse",
                                    mode="color_pulse",
                                    pulse_colors=("#FF4040", "#4080FF"),
                                    pulse_interval_ms=1000,
                                ),
                            ),
                        ),
                    ),
                ),
            ),
        )
        compiled = compile_event(ev)
        script = next(iter(compiled.entries_by_location["Saloon"].values()))
        vx, vy, ex, ey = snap_camera_pan(10.0, 10.0, 16.0, 12.0, 2000)
        self.assertIn(f"viewport move {vx} {vy} 2000", script)
        self.assertIn("ambientLight 254 254 254", script)

        f_mid = evaluate_scene_at(ev, None, 0, 0, elapsed_ms=1000)
        self.assertEqual(f_mid.camera.viewport_tiles, DEFAULT_VIEWPORT_TILES)
        self.assertEqual(f_mid.camera.pan_velocity, (vx, vy))
        self.assertAlmostEqual(f_mid.camera.x, (10.0 + ex) / 2.0, places=2)
        self.assertAlmostEqual(f_mid.camera.y, (10.0 + ey) / 2.0, places=2)
        self.assertEqual(f_mid.lighting.ambient_rgb, (254, 254, 254))
        self.assertEqual(f_mid.lighting.multiply_rgb, (1, 1, 1))
        # Second color pulse (#4080FF) active at 1000ms
        self.assertEqual(f_mid.lighting.glow_rgb, (0x40, 0x80, 0xFF))
        self.assertGreater(f_mid.lighting.glow_alpha, 0.3)

    def test_choices_quick_reply_set_split_nested_depth2_branches_and_cursor_advance(self):
        ev = StoryEvent(
            id="ev_choices",
            name="Choices & Nested Branches",
            trigger_location="Beach",
            scenes=(
                SceneCut(
                    id="c0",
                    name="Pier",
                    map_ref=MapRef(kind="vanilla", target_id="Beach"),
                    actors=(ActorPlacement(id="a1", actor_id="$npc", x=10, y=10),),
                    beats=(
                        # Beat 0: set_split
                        Beat(
                            id="b_split_q",
                            anchor=ChoiceAnchor(mode="set_split", prompt="Mood?", split_options=("Warm", "Cool")),
                        ),
                        # Beat 1: split_speak using chosen split index
                        Beat(
                            id="b_split_s",
                            anchor=DialogueAnchor(style="split_speak", actor="$npc", split_texts=("Warm reply!", "Cool reply!")),
                        ),
                        # Beat 2: quick_reply with sub-beats
                        Beat(
                            id="b_qq",
                            anchor=ChoiceAnchor(
                                mode="quick_reply",
                                prompt="Pick a snack",
                                quick_options=(
                                    QuickReplyOption(
                                        id="q0",
                                        label="Tea",
                                        beats=(Beat(id="q0_b0", anchor=DialogueAnchor(actor="$npc", text="Lovely tea!")),),
                                    ),
                                    QuickReplyOption(
                                        id="q1",
                                        label="Cake",
                                        beats=(Beat(id="q1_b0", anchor=DialogueAnchor(actor="$npc", text="Sweet cake!")),),
                                    ),
                                ),
                            ),
                        ),
                        # Beat 3: Branch Choice (depth 1 -> SceneCut -> depth 2 choice!)
                        Beat(
                            id="b_br",
                            anchor=ChoiceAnchor(
                                mode="branch",
                                prompt="Board the boat?",
                                branch_options=(
                                    BranchOption(id="bo0", label="Sail away", branch_id="br_sail"),
                                    BranchOption(id="bo1", label="Stay on pier", branch_id="br_stay"),
                                ),
                            ),
                        ),
                    ),
                ),
            ),
            branches={
                "br_sail": ChoiceBranch(
                    id="br_sail",
                    name="Sail",
                    segments=(
                        SceneCut(
                            id="cut_sea",
                            name="Open Sea",
                            map_ref=MapRef(kind="cutscene_map", target_id="ElliottSea"),
                            actors=(ActorPlacement(id="s1", actor_id="$npc", x=5, y=5),),
                            beats=(
                                Beat(id="sea_b0", anchor=DialogueAnchor(actor="$npc", text="Out at sea!")),
                                Beat(
                                    id="sea_choice",
                                    anchor=ChoiceAnchor(
                                        mode="branch",
                                        prompt="Happy?",
                                        branch_options=(
                                            BranchOption(id="d2_0", label="Very!", branch_id="br_happy"),
                                            BranchOption(id="d2_1", label="Nervous", branch_id="br_nervous"),
                                        ),
                                    ),
                                ),
                            ),
                        ),
                    ),
                ),
                "br_stay": ChoiceBranch(
                    id="br_stay",
                    name="Stay",
                    segments=(Beat(id="stay_b0", anchor=DialogueAnchor(actor="$npc", text="Another time.")),),
                ),
                "br_happy": ChoiceBranch(
                    id="br_happy",
                    name="Happy",
                    segments=(Beat(id="hap_b0", anchor=DialogueAnchor(actor="$npc", text="Wonderful!")),),
                ),
                "br_nervous": ChoiceBranch(
                    id="br_nervous",
                    name="Nervous",
                    segments=(Beat(id="nerv_b0", anchor=DialogueAnchor(actor="$npc", text="We can head back.")),),
                ),
            },
        )

        # Starts waiting on set_split (beat 0)
        cur = advance_playback_cursor(ev, 0, 0, 0, 100, ())
        self.assertTrue(cur.waiting_for_choice)
        f_wait = evaluate_scene_at(ev, None, cur.cut_index, cur.beat_index, 0, cur.choice_path)
        self.assertEqual(f_wait.dialogue.style, "choice")
        self.assertEqual(f_wait.dialogue.choice_options, ("Warm", "Cool"))

        # Choose option 1 ("Cool") -> advances to split_speak beat 1 -> renders "Cool reply!"
        cur = resolve_choice_cursor(ev, cur.cut_index, cur.beat_index, 1, cur.choice_path)
        f_split = evaluate_scene_at(ev, None, cur.cut_index, cur.beat_index, 0, cur.choice_path)
        self.assertEqual(f_split.dialogue.raw_text, "Cool reply!")
        self.assertEqual(f_split.split_choice_index, 1)

        # Advance past split_speak -> stops waiting at quick_reply beat 2
        cur = advance_playback_cursor(ev, cur.cut_index, cur.beat_index, 0, 5000, cur.choice_path)
        self.assertTrue(cur.waiting_for_choice)
        self.assertEqual(cur.beat_index, 2)

        # Choose quick_reply option 1 ("Cake") -> enters spliced sub-beat "Sweet cake!"
        cur = resolve_choice_cursor(ev, cur.cut_index, cur.beat_index, 1, cur.choice_path)
        f_qq = evaluate_scene_at(ev, None, cur.cut_index, cur.beat_index, 0, cur.choice_path)
        self.assertEqual(f_qq.dialogue.raw_text, "Sweet cake!")

        # Advance past quick_reply sub-beat -> stops waiting at branch choice
        cur = advance_playback_cursor(ev, cur.cut_index, cur.beat_index, 0, 5000, cur.choice_path)
        self.assertTrue(cur.waiting_for_choice)

        # Choose branch 0 ("Sail away") -> enters Cut 1 ("ElliottSea", Temp)!
        cur = resolve_choice_cursor(ev, cur.cut_index, cur.beat_index, 0, cur.choice_path)
        self.assertEqual(cur.cut_index, 1)
        f_sea = evaluate_scene_at(ev, None, cur.cut_index, cur.beat_index, 0, cur.choice_path)
        self.assertEqual(f_sea.active_location, "Temp")
        self.assertEqual(f_sea.dialogue.raw_text, "Out at sea!")
        self.assertEqual(f_sea.branch_stack, ("br_sail",))

        # Advance to depth-2 choice inside ElliottSea -> choose option 1 ("Nervous")!
        cur = advance_playback_cursor(ev, cur.cut_index, cur.beat_index, 0, 5000, cur.choice_path)
        self.assertTrue(cur.waiting_for_choice)
        cur = resolve_choice_cursor(ev, cur.cut_index, cur.beat_index, 1, cur.choice_path)
        f_d2 = evaluate_scene_at(ev, None, cur.cut_index, cur.beat_index, 0, cur.choice_path)
        self.assertEqual(f_d2.dialogue.raw_text, "We can head back.")
        self.assertEqual(f_d2.branch_stack, ("br_sail", "br_nervous"))

        # Rewind pops depth-2 choice cleanly back to sea_choice
        rew = rewind_choice_cursor(ev, cur.choice_path)
        self.assertTrue(rew.waiting_for_choice)
        self.assertEqual(rew.cut_index, 1)
        self.assertEqual(len(rew.choice_path), 3)

        # Step backward and forward
        prev_c = step_cursor(ev, 1, 1, -1, rew.choice_path)
        self.assertEqual((prev_c.cut_index, prev_c.beat_index), (1, 0))

    def test_100_beat_scrubbing_cache_is_sub_millisecond(self):
        beats = tuple(
            Beat(
                id=f"b_{i}",
                cues=(
                    ActorMotion(id=f"m_{i}", mode="position_offset", actor="$npc", dx_px=1, dy_px=0),
                ),
                anchor=DialogueAnchor(actor="$npc", text=f"Line number {i} for scrubbing benchmark.$h"),
            )
            for i in range(100)
        )
        ev = StoryEvent(
            id="ev_100",
            name="100 Beat Scrub",
            trigger_location="Town",
            scenes=(
                SceneCut(
                    id="c0",
                    map_ref=MapRef(kind="vanilla", target_id="Town"),
                    actors=(ActorPlacement(id="a1", actor_id="$npc", x=10, y=10),),
                    beats=beats,
                ),
            ),
        )
        # Warm cache by evaluating the final beat once
        f_last = evaluate_scene_at(ev, None, 0, 99, elapsed_ms=0)
        self.assertEqual(f_last.actor("$npc").pixel_offset, (100.0, 0.0))

        # Scrub 100 random/reverse beats and verify average < 1ms per evaluation
        t0 = time.perf_counter()
        for i in range(99, -1, -1):
            f = evaluate_scene_at(ev, None, 0, i, elapsed_ms=100)
            self.assertEqual(f.beat_index, i)
        avg_ms = (time.perf_counter() - t0) * 1000.0 / 100.0
        self.assertLess(avg_ms, 1.0, f"Scrubbing 100-beat event took {avg_ms:.3f} ms/eval (limit <1.0 ms)")

        # Dict input also hits digest cache cleanly
        raw = serialize_event(ev)
        f_dict = evaluate_scene_at(raw, None, 0, 50, elapsed_ms=0)
        self.assertEqual(f_dict.actor("$npc").pixel_offset, (51.0, 0.0))


class StageSimCanonicalEventsTests(unittest.TestCase):
    """Proves evaluate_scene_at simulates real canonical Stardew 1.6.15 parsed events with zero crashes."""

    @classmethod
    def setUpClass(cls):
        cls.events_dir = _detect_stardew_events_dir()
        if cls.events_dir is not None:
            cls.events_by_loc, _ = corpus_oracle.load_english_events(cls.events_dir)
        else:
            cls.events_by_loc = {}

    def test_six_iconic_canonical_parsed_events_simulate_cleanly(self):
        if self.events_dir is None:
            self.skipTest("Local Stardew Valley 1.6.15 installation not found.")

        iconic = (
            ("Abigail", "4h", "Mountain", "2"),
            ("Sebastian", "10h", "Mountain", "384882"),
            ("Emily", "6h", "HaleyHouse", "917409"),
            ("Harvey", "10h", "Railroad", "528052"),
            ("Leah", "8h", "Town", "53"),
            ("Elliott", "10h", "Beach", "43"),
        )
        for npc, milestone, loc, eid in iconic:
            with self.subTest(event=f"{npc} {milestone}"):
                key, script = corpus_oracle.find_event_entry(self.events_by_loc, loc, eid)
                ev, assets = parse_vanilla_event_to_v2(
                    loc, key, script, events_by_loc=self.events_by_loc, target_npc=npc
                )
                # Simulate EVERY cut & beat along main timeline (at t=0 and mid-beat)
                f0 = evaluate_scene_at(ev, assets, 0, 0, elapsed_ms=0)
                self.assertIsInstance(f0, StageFrame)
                for c_idx in range(f0.total_cuts):
                    fc = evaluate_scene_at(ev, assets, c_idx, 0, elapsed_ms=0)
                    for b_idx in range(fc.total_beats_in_cut):
                        fb0 = evaluate_scene_at(ev, assets, c_idx, b_idx, elapsed_ms=0)
                        fbm = evaluate_scene_at(ev, assets, c_idx, b_idx, elapsed_ms=max(0, fb0.beat_duration_ms // 2))
                        self.assertIsInstance(fbm, StageFrame)

                if npc == "Abigail" and milestone == "4h":
                    f_open = evaluate_scene_at(ev, assets, 0, -1, elapsed_ms=0)
                    self.assertTrue(f_open.is_outdoors)
                    self.assertTrue(f_open.lighting.rain_overrides_ambient)
                    self.assertEqual(f_open.lighting.multiply_rgb, RAINY_TWILIGHT_MULTIPLY_RGB)
                    self.assertTrue(f0.lighting.rain_overrides_ambient)
                    self.assertEqual(f0.lighting.ambient_rgb, (160, 140, 10))
                    # Verified fix for #54-1, #54-3, #54-P2 on Abigail 4h
                    self.assertEqual(f0.actor("Abigail").display_name, "Abigail")
                    visible_dialogues = [
                        evaluate_scene_at(ev, assets, 0, b_idx, elapsed_ms=0)
                        for b_idx in range(f0.total_beats_in_cut)
                    ]
                    visible_dialogues = [f for f in visible_dialogues if f.dialogue is not None and not f.camera.is_black_viewport]
                    self.assertTrue(visible_dialogues)
                    for fd in visible_dialogues:
                        self.assertLess(fd.lighting.fade_alpha, 1.0)
                        self.assertNotIn("$q", fd.dialogue.text)
                        self.assertNotIn("$r", fd.dialogue.text)
                elif npc == "Leah" and milestone == "8h":
                    f_open = evaluate_scene_at(ev, assets, 0, -1, elapsed_ms=0)
                    self.assertEqual(len(f_open.actors), 27)
                    self.assertGreaterEqual(len(f0.actors), 27)
                    self.assertEqual(f0.actor("Leah").display_name, "Leah")
                elif npc == "Sebastian" and milestone == "10h":
                    self.assertGreaterEqual(f0.total_cuts, 2)
                    self.assertEqual(f0.actor("Sebastian").display_name, "Sebastian")
                elif npc == "Elliott" and milestone == "10h":
                    # Take choice 0 -> enters ElliottSea Temp map, then simulate inside Temp!
                    f_br = evaluate_scene_at(ev, assets, 1, 0, elapsed_ms=0, choice_path=(0,))
                    self.assertEqual(f_br.active_location, "Temp")

    def test_stay_black_unblacks_on_camera_and_fade_in_plus_npc_name_and_qr_cleaning(self):
        clear_stage_sim_cache()
        ev = StoryEvent(
            id="ev_black_and_qr",
            name="Rainy Encounter",
            trigger_location="Mountain",
            scenes=(
                SceneCut(
                    id="c0",
                    map_ref=MapRef(kind="vanilla", target_id="Mountain"),
                    transition_in=SceneTransition(kind="stay_black"),
                    camera_start=CameraStart(mode="tile", x=-1000, y=-1000),
                    actors=(
                        ActorPlacement(id="a1", actor_id="$npc", x=12, y=10, facing=2),
                        ActorPlacement(id="a2", actor_id="farmer", x=12, y=12, facing=0),
                    ),
                    beats=(
                        Beat(
                            id="b0",
                            cues=(CameraAction(id="cam0", mode="snap_tile", x=12, y=10),),
                            anchor=DialogueAnchor(
                                actor="$npc",
                                text="$q 32 null#@! Why are you out here in the rain?$7#$r 32 0 Event_Rain_1#Just doing some work#$r 32 50 Event_Rain_2#Enjoying the weather",
                            ),
                        ),
                        Beat(
                            id="b1",
                            anchor=DialogueAnchor(
                                actor="$npc",
                                text="$q 84 null#@, what do you think?$1#$r 84 40 event_george1 friend_George_-20#Follow advice.#$r 84 40 event_george2#Decide yourself.",
                            ),
                        ),
                        Beat(
                            id="b2",
                            anchor=DialogueAnchor(
                                actor="$npc",
                                text="$q -1 null#  #$r -1 10 event_apologize1#Glad to help.#$r -1 -10 event_apologize2#Wake-up call.",
                            ),
                        ),
                    ),
                ),
            ),
        )
        # Opening snapshot starts black
        f_open = evaluate_scene_at(ev, None, 0, -1, elapsed_ms=0, npc_name="Maren")
        self.assertEqual(f_open.lighting.fade_alpha, 1.0)
        self.assertTrue(f_open.camera.is_black_viewport)

        # Beat 0 visible CameraAction resets fade_alpha=0.0, resolves npc_name="Maren", cleans $q/$r, keeps $7 emotion!
        f0 = evaluate_scene_at(ev, None, 0, 0, elapsed_ms=0, farmer_name="Alex", npc_name="Maren")
        self.assertEqual(f0.lighting.fade_alpha, 0.0)
        self.assertFalse(f0.camera.is_black_viewport)
        self.assertEqual(f0.actor("$npc").display_name, "Maren")
        self.assertEqual(f0.dialogue.display_name, "Maren")
        self.assertEqual(f0.dialogue.emotion_index, 7)
        self.assertNotIn("$q", f0.dialogue.text)
        self.assertNotIn("$r", f0.dialogue.text)
        self.assertIn("Alex! Why are you out here in the rain?", " ".join(f0.dialogue.text.split()))

        # Distinct npc_name does not collide in cache; None falls back to "Character"
        f0_default = evaluate_scene_at(ev, None, 0, 0, elapsed_ms=0, farmer_name="Alex")
        self.assertEqual(f0_default.actor("$npc").display_name, "Character")
        self.assertEqual(f0_default.dialogue.display_name, "Character")

        # Adapted vanilla event with "$npc" infers NPC name from vanilla_source/event.name when npc_name is omitted
        ev_vanilla_npc = StoryEvent(
            id="ev_vn",
            name="Abigail · 2",
            trigger_location="Mountain",
            scenes=(ev.scenes[0],),
            vanilla_source={"game": "Stardew Valley", "location": "Mountain", "event_id": "2"},
        )
        f_vn = evaluate_scene_at(ev_vanilla_npc, None, 0, 0, elapsed_ms=0)
        self.assertEqual(f_vn.actor("$npc").display_name, "Abigail")
        self.assertEqual(f_vn.dialogue.display_name, "Abigail")

        # Multi-token $r tag cleaned cleanly (Harvey 2h pattern)
        f1 = evaluate_scene_at(ev, None, 0, 1, elapsed_ms=0, farmer_name="Alex", npc_name="Harvey")
        self.assertNotIn("$q", f1.dialogue.text)
        self.assertNotIn("$r", f1.dialogue.text)
        self.assertNotIn("friend_George", f1.dialogue.text)
        self.assertIn("Alex, what do you think?", " ".join(f1.dialogue.text.split()))

        # Blank-prompt $q formats choices cleanly (Shane 6h pattern)
        f2 = evaluate_scene_at(ev, None, 0, 2, elapsed_ms=0, npc_name="Shane")
        self.assertNotIn("$q", f2.dialogue.text)
        self.assertNotIn("$r", f2.dialogue.text)
        self.assertIn("Glad to help.", f2.dialogue.text)

        # FadeAnchor(to_clear) and fade_in_async clear fade_alpha to 0.0
        ev_fade = StoryEvent(
            id="ev_fade_clear",
            name="Fade Clear",
            trigger_location="Town",
            scenes=(
                SceneCut(
                    id="c0",
                    map_ref=MapRef(kind="vanilla", target_id="Town"),
                    transition_in=SceneTransition(kind="stay_black"),
                    camera_start=CameraStart(mode="tile", x=10, y=10),
                    actors=(ActorPlacement(id="a1", actor_id="$npc", x=10, y=10),),
                    beats=(
                        Beat(id="b0", anchor=FadeAnchor(direction="to_clear", speed=0.05)),
                        Beat(id="b1", anchor=DialogueAnchor(actor="$npc", text="Clear now!")),
                        Beat(id="b2", anchor=FadeAnchor(direction="to_black", speed=0.05)),
                        Beat(id="b3", cues=(MoodAudioAction(id="m1", mode="fade_in_async", speed=0.05),)),
                        Beat(id="b4", anchor=DialogueAnchor(actor="$npc", text="Clear again!")),
                    ),
                ),
            ),
        )
        fb1 = evaluate_scene_at(ev_fade, None, 0, 1, elapsed_ms=0)
        self.assertEqual(fb1.lighting.fade_alpha, 0.0)
        self.assertFalse(fb1.camera.is_black_viewport)
        fb4 = evaluate_scene_at(ev_fade, None, 0, 4, elapsed_ms=0)
        self.assertEqual(fb4.lighting.fade_alpha, 0.0)

    def test_all_102_canonical_events_simulate_start_mid_end_without_error(self):
        if self.events_dir is None:
            self.skipTest("Local Stardew Valley 1.6.15 installation not found.")

        for seed in corpus_oracle.CANONICAL_SEEDS:
            key, script = corpus_oracle.find_event_entry(self.events_by_loc, seed.location, seed.event_id)
            ev, assets = parse_vanilla_event_to_v2(
                seed.location,
                key,
                script,
                events_by_loc=self.events_by_loc,
                target_npc=None if seed.group_event else seed.npc,
            )
            f_start = evaluate_scene_at(ev, assets, 0, 0, elapsed_ms=0)
            self.assertIsInstance(f_start, StageFrame)
            last_cut = max(0, f_start.total_cuts - 1)
            f_cut = evaluate_scene_at(ev, assets, last_cut, 0, elapsed_ms=0)
            last_beat = max(0, f_cut.total_beats_in_cut - 1)
            f_end = evaluate_scene_at(ev, assets, last_cut, last_beat, elapsed_ms=250)
            self.assertIsInstance(f_end, StageFrame)


if __name__ == "__main__":
    unittest.main()
