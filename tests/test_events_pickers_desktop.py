"""Headless Qt widget tests for the 7 modular Heart Events Studio pickers & dialogs."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QLabel,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QToolButton,
)

from meetcute.events import (
    AftermathPanel,
    AnimationStudioDialog,
    CreateEventOutfitDialog,
    CreatePropAssetDialog,
    CreateTempActorDialog,
    EVENT_ICON_NAMES,
    EventArtLibraryDialog,
    EventRibbon,
    ImportTmxDialog,
    PropFxPicker,
    PropFxPickerDialog,
    RawCommandEditor,
    ReadinessPopover,
    SceneCutDialog,
    SceneTileBuilderDialog,
    ScriptDrawer,
    ScriptInspectorDialog,
    SmapiTestPopover,
    SpriteFramePicker,
    StudioTopBar,
    TriggerPopover,
    TriggerPopoverDialog,
    event_icon,
    status_dot_icon,
)
from meetcute.events.milestone_bar import StepProgressBar, summarize_trigger_pill
from meetcute.events.smapi_bridge import SmapiTestCard
from meetcute.events.trigger_popover import format_event_clock, format_event_clock_short
from meetcute_core.event_assets import (
    AnimationClip,
    CutsceneMap,
    EventAssetPack,
    EventOutfit,
    FrameStep,
    PropAsset,
    TempActorSheet,
)
from meetcute_core.pixel_sheets import encode_png
from meetcute_core.story import (
    ActorPlacement,
    AmbientMood,
    Beat,
    BranchOption,
    ChoiceAnchor,
    ChoiceBranch,
    ConversationTopicGrant,
    DialogueAnchor,
    EndBehavior,
    EventAftermath,
    EventTrigger,
    FriendshipDelta,
    ItemGrant,
    MapRef,
    MoodAudioAction,
    PropAction,
    RawCommand,
    SceneCut,
    SpriteAction,
    StoryEvent,
    event_game_id,
    exported_mod_id,
)
from meetcute_core.story_compiler import (
    FixAction,
    build_precondition_key,
    validate_event,
)
from meetcute_core.tmx_preview import render_tmx_preview, validate_tmx_tilesheets


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _sample_character() -> dict:
    return {
        "id": "char-luna-01",
        "name": "Luna",
        "internal_name": "Luna",
        "game_namespace": "MeetCute",
        "romanceable": True,
        "home_map": "Town",
        "home_x": 20,
        "home_y": 24,
        "schedule": [
            {"time": "0600", "location": "Town", "x": 20, "y": 24, "facing": "down"},
            {"time": "1700", "location": "Saloon", "x": 12, "y": 18, "facing": "left"},
        ],
        "life": {
            "dialogues": [
                {
                    "id": "life-dlg-1",
                    "name": "After Pier Duet Chat",
                    "enabled": True,
                    "text": "I can still hear the rain on the pier.$h",
                    "conditions": {"after_event_id": "ev-pier-4h"},
                },
                {
                    "id": "life-dlg-other",
                    "name": "Unrelated Chat",
                    "enabled": True,
                    "text": "Nice weather today.",
                    "conditions": {"after_event_id": "other-ev"},
                },
            ],
            "routines": [
                {
                    "id": "life-rt-1",
                    "name": "Evening Pier Routine",
                    "enabled": False,
                    "stops": [{"time": "1700", "location": "Beach", "x": 21, "y": 28, "facing": "down"}],
                    "conditions": {"after_event_id": "ev-pier-4h"},
                }
            ],
            "spouse_dialogue": [],
        },
        "events": [],
    }


def _sample_assets() -> EventAssetPack:
    return EventAssetPack(
        clips=(
            AnimationClip(
                id="clip-guitar",
                name="Acoustic Guitar",
                target_actor="$npc",
                steps=(FrameStep(16, 1), FrameStep(17, 2), FrameStep(18, 1)),
                frame_ms=180,
                mode="loop",
            ),
        ),
        outfits=(
            EventOutfit(
                id="outfit-gala",
                name="Starlight Gala",
                actor_id="$npc",
                suffix="Gala",
                sprite_ref="event_assets/outfits/gala.png",
            ),
        ),
        props=(
            PropAsset(
                id="prop-lantern",
                slug="pier_lantern",
                name="Pier Lantern",
                texture_ref="event_assets/props/pier_lantern.png",
                frame_width=16,
                frame_height=16,
                frame_count=1,
            ),
        ),
        temp_actors=(
            TempActorSheet(
                id="ta-marcello",
                slug="marcello",
                name="Marcello",
                display_name="Marcello the Bard",
                actor_subtype="character",
                frame_width=16,
                frame_height=32,
                sprite_ref="event_assets/actors/marcello.png",
            ),
        ),
        cutscene_maps=(
            CutsceneMap(
                id="cm-cliff",
                slug="starlit_cliff",
                name="Starlit Cliff",
                source_kind="tile_builder",
                is_outdoors=True,
                width=24,
                height=18,
                tmx_ref="event_assets/maps/starlit_cliff/map.tmx",
            ),
        ),
        sprite_row_labels={4: "Guitar", 5: "Tea"},
    )


def _make_sprite_sheet(rows: int = 6) -> Image.Image:
    img = Image.new("RGBA", (64, rows * 32), (0, 0, 0, 0))
    px = img.load()
    for r in range(rows):
        for c in range(4):
            color = ((r * 40 + 50) % 255, (c * 55 + 60) % 255, 140, 255)
            for y in range(r * 32 + 4, (r + 1) * 32 - 4):
                for x in range(c * 16 + 3, (c + 1) * 16 - 3):
                    px[x, y] = color
    return img


class TestSpriteFramePicker(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_npc_lightbox_filmstrip_repeat_and_reusable_clip(self) -> None:
        picker = SpriteFramePicker()
        assets = _sample_assets()
        sheet = _make_sprite_sheet(rows=6)
        picker.set_context("$npc", assets=assets, sprite_image=sheet)

        # Standard walk rows collapsed by default; custom rows 5+ expanded
        self.assertFalse(picker.walk_grid.isVisible())
        picker.walk_toggle_btn.setChecked(True)
        self.assertFalse(picker.walk_grid.isHidden())
        self.assertEqual(picker.custom_grid.row_start, 4)
        self.assertEqual(picker.custom_grid.row_end, 6)

        # Hover emits previewRequested
        previews: list[dict] = []
        picker.previewRequested.connect(previews.append)
        picker.custom_grid.frameHovered.emit(17)
        self.assertEqual(previews[-1]["frame"], 17)

        # Static Pose + Flip horizontally builds SpriteAction(mode="pose", flip=True)
        picker.custom_grid.frameClicked.emit(18)
        picker.flip_check.setChecked(True)
        pose_action = picker.current_sprite_action("act-1")
        self.assertEqual(pose_action.mode, "pose")
        self.assertEqual(pose_action.frame, 18)
        self.assertTrue(pose_action.flip)

        # Filmstrip Builder with per-frame ×N repeat stepper, speed preset, ping_pong & save clip
        picker.set_mode("animate")
        picker.add_filmstrip_frame(16, 1)
        picker.add_filmstrip_frame(17, 4)
        picker.add_filmstrip_frame(18, 1)
        picker.speed_buttons[120].click()
        self.assertEqual(picker.frame_ms_spin.value(), 120)
        pp_idx = picker.playback_mode_combo.findData("ping_pong")
        picker.playback_mode_combo.setCurrentIndex(pp_idx)

        anim_action = picker.current_sprite_action("act-2")
        self.assertEqual(anim_action.mode, "animate")
        self.assertEqual(anim_action.inline_steps, (FrameStep(16, 1), FrameStep(17, 4), FrameStep(18, 1)))
        self.assertEqual(anim_action.frame_ms, 120)
        self.assertEqual(anim_action.anim_mode, "ping_pong")

        saved_clips: list[AnimationClip] = []
        picker.clipSaved.connect(saved_clips.append)
        picker.clip_name_edit.setText("Guitar Strum")
        picker.save_clip_btn.click()
        self.assertEqual(len(saved_clips), 1)
        self.assertEqual(saved_clips[0].name, "Guitar Strum")
        self.assertEqual(saved_clips[0].expanded_frames(), (16, 17, 17, 17, 17, 18, 17, 17, 17, 17))

        # Live QTimer runs and cleans up on dispose
        self.assertTrue(picker._preview_timer.isActive())
        picker.dispose()
        self.assertFalse(picker._preview_timer.isActive())

    def test_farmer_poses_shelf_kiss_preset_outfit_and_offset(self) -> None:
        picker = SpriteFramePicker()
        picker.set_context("farmer", assets=_sample_assets())

        self.assertTrue(picker.npc_lightbox_frame.isHidden())
        self.assertFalse(picker.farmer_shelf_frame.isHidden())
        # Verify canonical farmer poses are all represented on shelf
        for canonical_frame in (0, 15, 35, 58, 59, 60, 61, 80, 81, 90, 94, 96, 98, 99, 100, 101, 102, 103, 104, 105, 111, 112, 117):
            self.assertIn(canonical_frame, picker._farmer_pose_cards)

        # Click Kiss pose (101) and check advanced spinbox 0..125
        picker._farmer_pose_cards[101].click()
        self.assertEqual(picker.selected_frame(), 101)
        self.assertEqual(picker.farmer_frame_spin.maximum(), 125)
        picker.farmer_frame_spin.setValue(122)
        self.assertEqual(picker.current_sprite_action().frame, 122)

        # 1-click Kiss Moment button
        kiss_hits: list[bool] = []
        picker.kissMomentRequested.connect(lambda: kiss_hits.append(True))
        picker.kiss_btn.click()
        self.assertEqual(len(kiss_hits), 1)
        kiss_beat = picker.build_kiss_beat()
        self.assertIsInstance(kiss_beat, Beat)
        self.assertTrue(any(isinstance(c, SpriteAction) and c.mode == "kiss_frame" for c in kiss_beat.cues))

        # Event Outfit paint trigger
        paint_requests: list[str] = []
        picker.paintOutfitRequested.connect(paint_requests.append)
        paint_idx = picker.outfit_combo.findData("__paint_outfit__")
        picker.outfit_combo.setCurrentIndex(paint_idx)
        self.assertEqual(paint_requests, ["farmer"])

        # Instant offset ±800px AND smooth slide
        picker.offset_dx_spin.setValue(-558)
        picker.offset_dy_spin.setValue(60)
        instant = picker.current_motion_action()
        self.assertEqual((instant.dx_px, instant.dy_px, instant.smooth_steps), (-558, 60, 1))

        picker.offset_kind_combo.setCurrentIndex(picker.offset_kind_combo.findData("slide"))
        picker.slide_dir_combo.setCurrentIndex(picker.slide_dir_combo.findData("right"))
        picker.slide_dist_spin.setValue(24)
        picker.slide_steps_spin.setValue(6)
        picker.slide_step_ms_spin.setValue(50)
        slide = picker.current_motion_action()
        self.assertEqual((slide.dx_px, slide.dy_px, slide.smooth_steps, slide.step_ms), (24, 0, 6, 50))
        picker.dispose()

    def test_draw_new_pose_row_passes_focus_row_and_reference_frame_zero(self) -> None:
        picker = SpriteFramePicker()
        sheet = _make_sprite_sheet(rows=5)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sprite_path = root / "sprite.png"
            sprite_path.write_bytes(encode_png(sheet))
            picker.set_context("$npc", assets=_sample_assets(), sprite_path=sprite_path, project_root=root)

            captured: dict = {}

            class _FakePainter:
                def __init__(self, doc, **kwargs):
                    captured["doc"] = doc
                    captured["kwargs"] = kwargs
                    self.result_png = encode_png(doc.flatten())

                def exec(self):
                    return QDialog.DialogCode.Accepted

            with patch("meetcute.events.sprite_frame_picker.PixelPainterDialog", _FakePainter):
                result = picker.open_draw_pose_row_dialog()
            self.assertIsNotNone(result)
            self.assertEqual(captured["kwargs"]["focus_row"], 5)
            self.assertEqual(captured["kwargs"]["reference_frame"], 0)
            self.assertEqual(captured["doc"].height, 6 * 32)
        picker.dispose()

    def test_sprite_action_four_modes_end_frame_and_abigail_9999ms_roundtrip(self) -> None:
        picker = SpriteFramePicker()
        picker.set_context("$npc", assets=_sample_assets(), sprite_image=_make_sprite_sheet(rows=6))

        kiss = SpriteAction(id="sa-kiss", mode="kiss_frame", actor="$npc", flip=True)
        picker.load_sprite_action(kiss)
        self.assertEqual(picker.mode(), "kiss_frame")
        self.assertEqual(picker.current_sprite_action("sa-kiss"), kiss)

        stop_zero = SpriteAction(id="sa-stop-0", mode="stop", actor="$npc", end_frame=0)
        picker.load_sprite_action(stop_zero)
        self.assertEqual(picker.mode(), "stop")
        self.assertEqual(picker.stop_end_frame_spin.value(), 0)
        self.assertEqual(picker.current_sprite_action("sa-stop-0"), stop_zero)

        stop_default = SpriteAction(id="sa-stop-neg", mode="stop", actor="$npc", end_frame=-1)
        picker.load_sprite_action(stop_default)
        self.assertEqual(picker.current_sprite_action("sa-stop-neg"), stop_default)

        slow_anim = SpriteAction(
            id="sa-slow",
            mode="animate",
            actor="$npc",
            inline_steps=(FrameStep(16, 1), FrameStep(17, 1)),
            frame_ms=9999,
            anim_mode="once",
            end_frame=16,
        )
        picker.load_sprite_action(slow_anim)
        self.assertEqual(picker.frame_ms_spin.maximum(), 60000)
        self.assertEqual(picker.frame_ms_spin.value(), 9999)
        self.assertEqual(picker.current_sprite_action("sa-slow"), slow_anim)

        picker.set_context("farmer", assets=_sample_assets())
        visible_clip_cards = [
            w for w in picker.clips_host.findChildren(QToolButton) if not w.isHidden() and w.parent() is picker.clips_host
        ]
        self.assertEqual(visible_clip_cards, [])
        picker.dispose()

    def test_clean_default_view_speed_presets_and_collapsed_more_options(self) -> None:
        picker = SpriteFramePicker()
        picker.set_context("$npc", assets=_sample_assets(), sprite_image=_make_sprite_sheet(rows=6))

        self.assertEqual(picker.static_mode_btn.text(), "Single pose")
        self.assertEqual(picker.anim_mode_btn.text(), "Animation clip")
        self.assertEqual(picker.draw_pose_row_btn.text(), "+ Draw new pose")
        self.assertEqual(picker.kiss_btn.text(), "Insert kiss moment")

        # More pose options starts collapsed by default; Single pose hides clip builder
        self.assertFalse(picker.is_more_options_expanded())
        self.assertTrue(picker.more_options_panel.isHidden())
        self.assertTrue(picker.clips_section.isHidden())
        self.assertTrue(picker.filmstrip_frame.isHidden())

        # Animation clip shows plain speed presets without ms jargon on labels
        picker.set_mode("animate")
        self.assertFalse(picker.clips_section.isHidden())
        self.assertFalse(picker.filmstrip_frame.isHidden())
        self.assertEqual(
            [picker.speed_buttons[ms].text() for ms in (300, 180, 120, 80)],
            ["Slow", "Cozy", "Normal", "Fast"],
        )

        # Advanced modes stay tucked inside More pose options and still round-trip while collapsed
        stop_act = SpriteAction(id="sa-stop-collapsed", mode="stop", actor="$npc", end_frame=12)
        picker.load_sprite_action(stop_act)
        self.assertFalse(picker.is_more_options_expanded())
        self.assertEqual(picker.current_sprite_action("sa-stop-collapsed"), stop_act)

        picker.set_more_options_expanded(True)
        self.assertFalse(picker.more_options_panel.isHidden())
        picker.set_more_options_expanded(False)
        self.assertTrue(picker.more_options_panel.isHidden())
        picker.dispose()


class TestPropFxPicker(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_cozy_fx_farmer_locks_and_color_pulse(self) -> None:
        picker = PropFxPicker()
        picker.set_actor("$npc")
        picker.set_assets(_sample_assets())

        emitted: list[object] = []
        picker.actionSelected.connect(emitted.append)

        # Check all key Cozy Effects emit correct v2 primitives
        picker.preset_buttons["Electric Sparks"].click()
        picker.preset_buttons["Explosion Puff"].click()
        picker.preset_buttons["Sword Swipe"].click()
        picker.preset_buttons["Thunder Flash"].click()
        self.assertEqual([e.preset for e in emitted[-4:]], ["electric_sparks", "explosion_puff", "sword_swipe", "thunder_flash"])

        # Farmer-only effects MUST lock actor="farmer" even when picker actor is "$npc"
        picker.tremble_start_btn.click()
        self.assertEqual(emitted[-1].effect, "jitter_start")
        self.assertEqual(emitted[-1].actor, "farmer")

        picker.eye_state_combo.setCurrentIndex(picker.eye_state_combo.findData(5))
        picker.eye_ms_spin.setValue(4000)
        picker.add_eyes_btn.click()
        self.assertEqual(emitted[-1].effect, "eyes")
        self.assertEqual(emitted[-1].actor, "farmer")
        self.assertEqual(emitted[-1].eye_state, 5)
        self.assertEqual(emitted[-1].blink_timer_ms, -4000)

        picker.add_eat_btn.click()
        self.assertEqual(emitted[-1].effect, "farmer_eat")
        self.assertEqual(emitted[-1].actor, "farmer")
        self.assertTrue(bool(emitted[-1].item_id))

        # Emily 6h multi-color pulse sequence
        picker.set_pulse_colors(["#ff0044", "#00ccff", "#ffee33"])
        picker.pulse_interval_spin.setValue(1500)
        picker.add_pulse_btn.click()
        pulse = emitted[-1]
        self.assertIsInstance(pulse, MoodAudioAction)
        self.assertEqual(pulse.mode, "color_pulse")
        self.assertEqual(pulse.pulse_colors, ("#ff0044", "#00ccff", "#ffee33"))
        self.assertEqual(pulse.pulse_interval_ms, 1500)

        self.assertNotIn("Kiss Moment", picker.preset_buttons)
        self.assertNotEqual(picker.add_pulse_btn.objectName(), "primary")

    def test_props_tab_mf8_drift_guard_and_creatures_tab(self) -> None:
        picker = PropFxPicker()
        picker.set_assets(_sample_assets())
        emitted: list[object] = []
        picker.actionSelected.connect(emitted.append)

        # Tab 2: Vanilla item search & Big Craftable toggle
        picker.item_search.setText("Coffee")
        self.assertGreater(picker.vanilla_item_list.count(), 0)
        picker.place_vanilla_item_btn.click()
        self.assertEqual(emitted[-1].mode, "spawn_item")
        self.assertTrue(bool(emitted[-1].item_id))

        picker.big_prop_btn.click()
        picker.item_search.setText("Campfire")
        picker.place_vanilla_item_btn.click()
        self.assertEqual(emitted[-1].big_craftable_id, "146")

        # MF-8 Drift Guard: toggling drift ON replaces stationary removal with finite loops + Clear all FX
        self.assertFalse(picker.stationary_removal_widget.isHidden())
        self.assertTrue(picker.drift_controls_widget.isHidden())
        picker.prop_instance_edit.setText("lantern_tag")
        picker.depth_buttons["front"].click()
        stationary = picker.build_custom_prop_action()
        self.assertEqual(stationary.depth_mode, "front")
        self.assertEqual(stationary.instance_id, "lantern_tag")
        self.assertIsNone(stationary.motion)

        picker.drift_check.setChecked(True)
        self.assertTrue(picker.stationary_removal_widget.isHidden())
        self.assertFalse(picker.drift_controls_widget.isHidden())
        picker.prop_scale_spin.setValue(3)
        picker.drift_loops_spin.setValue(7)
        updated_assets: list[PropAsset] = []
        picker.propAssetUpdated.connect(updated_assets.append)
        drifting = picker.build_custom_prop_action()
        self.assertEqual(drifting.instance_id, "")
        self.assertIsNotNone(drifting.motion)
        updated_prop = picker.assets().get_prop(drifting.prop_asset_id)
        self.assertIsNotNone(updated_prop)
        self.assertEqual(updated_prop.scale, 3)
        self.assertEqual(updated_prop.loops, 7)
        self.assertTrue(any(p.id == drifting.prop_asset_id and p.scale == 3 and p.loops == 7 for p in updated_assets))

        picker.clear_all_fx_btn.click()
        self.assertTrue(emitted[-1].clear_all)

        # Tab 3: Creatures, Vehicles & Cameos
        self.assertEqual(picker.creatures_list.count(), 1)
        self.assertEqual(picker.creature_display_name.text(), "Marcello the Bard")
        picker.spawn_creature_btn.click()
        self.assertEqual(emitted[-1].mode, "spawn_temp_actor")
        self.assertEqual(emitted[-1].temp_actor_id, "ta-marcello")

        # Creation dialogs produce valid assets offline
        with tempfile.TemporaryDirectory() as tmp:
            prop_dlg = CreatePropAssetDialog(project_root=Path(tmp))
            prop_dlg.name_edit.setText("Magic Fireflies")
            prop_dlg.fw_spin.setValue(32)
            prop_dlg.fh_spin.setValue(32)
            prop_dlg.frames_spin.setValue(4)
            prop_dlg._on_accept()
            prop_asset, png_bytes = prop_dlg.result_asset()
            self.assertIsNotNone(prop_asset)
            self.assertEqual((prop_asset.frame_width, prop_asset.frame_height, prop_asset.frame_count), (32, 32, 4))
            self.assertTrue(len(png_bytes) > 0)

            ta_dlg = CreateTempActorDialog(project_root=Path(tmp))
            ta_dlg.name_edit.setText("Sailboat")
            ta_dlg.display_name_edit.setText("Elliott's Boat")
            ta_dlg.fw_spin.setValue(48)
            ta_dlg.fh_spin.setValue(32)
            ta_dlg._on_accept()
            ta_asset, sp_bytes, _p = ta_dlg.result_actor()
            self.assertIsNotNone(ta_asset)
            self.assertEqual(ta_asset.display_name, "Elliott's Boat")
            self.assertEqual((ta_asset.frame_width, ta_asset.frame_height), (48, 32))
            self.assertTrue(len(sp_bytes) > 0)

    def test_load_prop_action_roundtrips_all_five_modes(self) -> None:
        picker = PropFxPicker()
        picker.set_assets(_sample_assets())

        cases = (
            PropAction(
                id="p-fx",
                mode="fx_preset",
                preset="electric_sparks",
                x=14.5,
                y=22.0,
                actor="$npc",
                flip=True,
                preset_row=27,
                preset_frames=8,
                preset_frame_ms=50,
            ),
            PropAction(
                id="p-lantern",
                mode="fx_preset",
                preset="lantern_glow",
                x=10.0,
                y=12.0,
                light_radius=6,
            ),
            PropAction(
                id="p-item",
                mode="spawn_item",
                item_id="346",
                x=8.0,
                y=9.0,
            ),
            PropAction(
                id="p-big",
                mode="spawn_item",
                big_craftable_id="146",
                x=7.0,
                y=11.0,
            ),
            PropAction(
                id="p-custom",
                mode="spawn_prop",
                prop_asset_id="prop-lantern",
                x=11.0,
                y=15.0,
                depth_mode="front",
                flip=True,
                color_hex="#ffaa44",
                motion=(1.5, -0.5),
                acceleration=(0.2, 0.1),
            ),
            PropAction(
                id="p-ta",
                mode="spawn_temp_actor",
                temp_actor_id="ta-marcello",
                instance_name="bard_1",
                facing=0,
                x=18.0,
                y=19.0,
            ),
            PropAction(
                id="p-rm-tag",
                mode="remove_prop",
                instance_id="table_lantern",
                clear_all=False,
                x=11.0,
                y=15.0,
            ),
            PropAction(
                id="p-rm-all",
                mode="remove_prop",
                clear_all=True,
            ),
        )
        for action in cases:
            picker.load_prop_action(action)
            self.assertEqual(picker.current_prop_action(), action)

    def test_tabs_collapsed_advanced_drawer_and_summary_chip(self) -> None:
        picker = PropFxPicker()
        picker.set_assets(_sample_assets())

        self.assertEqual(
            [picker.tabs.tabText(i) for i in range(picker.tabs.count())],
            ["Effects", "Props", "Creatures"],
        )
        self.assertFalse(picker.is_advanced_expanded())
        self.assertTrue(picker.advanced_panel.isHidden())
        self.assertTrue(picker.loaded_action_card.isHidden())

        sparkles = PropAction(id="p-sp", mode="fx_preset", preset="sparkles", x=22.0, y=28.0)
        picker.load_prop_action(sparkles)
        self.assertFalse(picker.loaded_action_card.isHidden())
        self.assertEqual(picker.loaded_summary_label.text(), "Selected: Sparkles at (22, 28)")
        # Remains collapsed after load while holding exact values for lossless round-trip
        self.assertFalse(picker.is_advanced_expanded())
        self.assertTrue(picker.advanced_panel.isHidden())
        self.assertEqual(picker.current_prop_action(), sparkles)

        picker.set_advanced_expanded(True)
        self.assertFalse(picker.advanced_panel.isHidden())
        picker.set_advanced_expanded(False)
        self.assertTrue(picker.advanced_panel.isHidden())


class TestSceneCutAndTileBuilder(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_scene_cut_dialog_three_tabs_and_honest_mood_lighting(self) -> None:
        world = {
            "locations": [
                {"id": "loc-1", "name": "Luna's Attic", "internal_name": "LunaAttic", "spouse_room": False}
            ]
        }
        dlg = SceneCutDialog(assets=_sample_assets(), world=world, weathers=("rainy",))
        self.assertEqual(dlg.location_tabs.count(), 3)
        self.assertEqual(dlg.location_tabs.tabText(0), "Valley Locations")
        self.assertEqual(dlg.location_tabs.tabText(1), "My Custom Places")
        self.assertEqual(dlg.location_tabs.tabText(2), "Cutscene-Only Sets")

        # Select Beach + Custom Tint in Rain -> outdoor-rain honesty warning MUST appear!
        dlg.valley_search.setText("Beach")
        dlg.light_buttons["custom"].click()
        self.assertTrue(dlg.is_lighting_warning_visible())
        self.assertIn("rain", dlg.lighting_warning.text().lower())

        # Switch to Cutscene-Only Set + Full Bright + Fade & Unfade
        dlg.location_tabs.setCurrentIndex(2)
        dlg.light_buttons["unlit_bright"].click()
        self.assertFalse(dlg.is_lighting_warning_visible())
        dlg.transition_combo.setCurrentIndex(dlg.transition_combo.findData("fade_unfade"))
        dlg.scene_name_edit.setText("Midnight Cliff")

        cut = dlg.result_scene_cut()
        self.assertEqual(cut.name, "Midnight Cliff")
        self.assertEqual(cut.map_ref.kind, "cutscene_map")
        self.assertEqual(cut.map_ref.target_id, "cm-cliff")
        self.assertEqual(cut.transition_in.kind, "fade_unfade")
        self.assertEqual(cut.ambient_mood.lighting_mode, "unlit_bright")

    def test_scene_cut_dialog_preserves_transition_mood_and_season_override_and_hides_jargon(self) -> None:
        from meetcute_core.story import SceneTransition

        existing = SceneCut(
            id="cut-existing",
            name="Winter Pier",
            map_ref=MapRef(kind="vanilla", target_id="Beach", season_override="winter"),
            transition_in=SceneTransition(
                kind="global_fade",
                fade_out_speed=0.012,
                fade_in_speed=0.015,
                pan_during_fade_in=(1, 0, 2000),
            ),
            music="sweet",
            ambient_mood=AmbientMood(
                lighting_mode="custom",
                tint_hex="#334466",
                darkness=0.45,
                bg_color_hex="#081018",
                ambient_rgb=(120, 110, 90),
            ),
        )
        dlg = SceneCutDialog(scene_cut=existing, assets=_sample_assets())
        all_labels = "\n".join(w.text() for w in dlg.findChildren(QLabel))
        self.assertNotIn("changeLocation", all_labels)
        rebuilt = dlg.result_scene_cut()
        self.assertEqual(rebuilt.map_ref.season_override, "winter")
        self.assertEqual(rebuilt.transition_in.fade_out_speed, 0.012)
        self.assertEqual(rebuilt.transition_in.fade_in_speed, 0.015)
        self.assertEqual(rebuilt.transition_in.pan_during_fade_in, (1, 0, 2000))
        self.assertEqual(rebuilt.ambient_mood.bg_color_hex, "#081018")
        self.assertEqual(rebuilt.ambient_mood.ambient_rgb, (120, 110, 90))

    def test_scene_tile_builder_writes_outdoors_and_indoors_tmx_and_furniture_stamps(self) -> None:
        builder = SceneTileBuilderDialog(initial_name="Cliff Overlook")
        self.assertIn("furniture_stamps", builder._sheets)
        self.assertEqual(builder._sheets["furniture_stamps"]["image"], "TileSheets/furniture")

        # Add a custom 32×32 tilesheet PNG, paint Back + Buildings + Front
        custom_png = encode_png(Image.new("RGBA", (32, 32), (80, 140, 95, 255)))
        custom_key = builder.add_custom_tilesheet("moss_tiles", custom_png)
        builder.fill_layer("Back", custom_key, 0)
        builder.paint_tile("Buildings", 4, 4, "furniture_stamps", 2)
        builder.paint_tile("Front", 4, 3, custom_key, 1)

        # Outdoor toggle writes <property name="Outdoors" value="T"/>
        builder.set_outdoors(True)
        outdoor_tmx = builder.build_tmx_bytes()
        root = ET.fromstring(outdoor_tmx)
        props = {p.get("name"): p.get("value") for p in root.findall("./properties/property")}
        self.assertEqual(props.get("Outdoors"), "T")
        self.assertNotIn("Indoors", props)

        # Verify TMX parses and renders cleanly through tmx_preview.py!
        with tempfile.TemporaryDirectory() as tmp:
            tmx_path = Path(tmp) / "cliff.tmx"
            tmx_path.write_bytes(outdoor_tmx)
            for fname, payload in builder.custom_tilesheet_files().items():
                (Path(tmp) / fname).write_bytes(payload)
            val = validate_tmx_tilesheets(tmx_path)
            self.assertTrue(val.is_outdoors)
            self.assertTrue(val.has_back and val.has_buildings and val.has_front)
            self.assertIn("moss_tiles.png", val.resolved_local)
            preview = render_tmx_preview(tmx_path)
            self.assertEqual((preview.width, preview.height), (24, 18))

        # Indoor toggle writes <property name="Indoors" value="T"/>
        builder.set_outdoors(False)
        indoor_tmx = builder.build_tmx_bytes()
        iroot = ET.fromstring(indoor_tmx)
        iprops = {p.get("name"): p.get("value") for p in iroot.findall("./properties/property")}
        self.assertEqual(iprops.get("Indoors"), "T")
        self.assertNotIn("Outdoors", iprops)

        # Vanilla crop seed metadata preserved (Saloon -> Indoor, Mountain -> Outdoor)
        builder.seed_map_combo.setCurrentIndex(builder.seed_map_combo.findData("Saloon"))
        builder._seed_from_vanilla_crop()
        cm_in = builder.build_cutscene_map()
        self.assertFalse(cm_in.is_outdoors)
        self.assertEqual(cm_in.seed_vanilla_map, "Saloon")
        self.assertIsNotNone(cm_in.seed_crop_rect)

        builder.seed_map_combo.setCurrentIndex(builder.seed_map_combo.findData("Mountain"))
        builder._seed_from_vanilla_crop()
        cm_out = builder.build_cutscene_map()
        self.assertTrue(cm_out.is_outdoors)
        self.assertEqual(cm_out.seed_vanilla_map, "Mountain")

    def test_import_tmx_dialog_check_card_and_missing_png_resolution(self) -> None:
        tmx_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<map version="1.10" orientation="orthogonal" renderorder="right-down" '
            'width="4" height="4" tilewidth="16" tileheight="16" infinite="0">'
            '<tileset firstgid="1" name="custom" tilewidth="16" tileheight="16" tilecount="4" columns="2">'
            '<image source="missing_sheet.png" width="32" height="32"/>'
            '</tileset>'
            '<layer id="1" name="Back" width="4" height="4"><data encoding="csv">'
            '1,1,1,1,1,1,1,1,1,1,1,1,1,1,1,1</data></layer>'
            '</map>'
        )
        with tempfile.TemporaryDirectory() as tmp:
            tmx_path = Path(tmp) / "custom_room.tmx"
            tmx_path.write_text(tmx_xml, encoding="utf-8")
            png_path = Path(tmp) / "supplied.png"
            png_path.write_bytes(encode_png(Image.new("RGBA", (32, 32), (120, 180, 110, 255))))

            dlg = ImportTmxDialog()
            dlg.load_tmx(tmx_path)
            self.assertIsNotNone(dlg.validation())
            self.assertIn("missing_sheet.png", dlg.validation().missing)
            self.assertFalse(dlg.validation().has_front)

            # Attach missing PNG -> Check Card resolves cleanly!
            dlg.attach_missing_png("missing_sheet.png", png_path)
            self.assertTrue(dlg.validation().ok)
            self.assertEqual(dlg.validation().missing, ())

            # Result TMX adds Front layer & Outdoors property
            dlg.outdoor_check.setChecked(True)
            dlg.add_front_check.setChecked(True)
            out_tmx = dlg.result_tmx_bytes()
            root = ET.fromstring(out_tmx)
            layer_names = [el.get("name") for el in root.findall("layer")]
            self.assertIn("Front", layer_names)
            props = {p.get("name"): p.get("value") for p in root.findall("./properties/property")}
            self.assertEqual(props.get("Outdoors"), "T")
            dlg.close()


class TestTriggerPopover(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_roundtrip_all_23_canonical_preconditions_and_sanity_checks(self) -> None:
        full_trigger = EventTrigger(
            min_hearts=6,
            max_hearts=10,
            min_friendship_points=1700,
            extra_npc_friendships=(("Clint", 500), ("Emily", 500)),
            time_start=500,
            time_end=2540,
            seasons=("spring", "fall"),
            weathers=("rainy", "storm"),
            weekdays=("Mon", "Fri"),
            relationship="dating",
            not_spouse_npcs=("Shane", "Harvey"),
            min_house_upgrade=2,
            min_year=2,
            max_year=4,
            min_money=5000,
            require_spouse_bed=True,
            no_festival_within_days=8,
            require_npc_present=True,
            required_npcs_present=("Emily",),
            required_npcs_visible=("Abigail",),
            exclude_festivals=True,
            exclude_passive_festivals=("SquidFest",),
            prerequisite_event_ids=("ev_part1",),
            excluded_event_ids=("ev_rival",),
            required_mail_ids=("got_letter",),
            excluded_mail_ids=("saw_alt",),
            required_conversation_topics=("topic_active",),
            excluded_conversation_topics=("part1_cooldown",),
            required_item_id="(O)346",
            min_free_inventory_slots=2,
            entry_tiles=((10, 12), (11, 12)),
            chance=0.5,
            repeat="daily",
            custom_gsq=("DAY_OF_MONTH 14",),
            raw_preconditions=("Random 0.75",),
        )

        pop = TriggerPopover()
        char = _sample_character()
        pop.load_trigger(full_trigger, location="Beach", slug="rainy_pier_duet", character=char)
        rebuilt = pop.build_trigger()

        self.assertEqual(rebuilt, full_trigger)
        self.assertEqual(pop.trigger_location(), "Beach")
        self.assertEqual(pop.event_slug(), "rainy_pier_duet")

        # Compiles cleanly into a valid Stardew 1.6.15 precondition key!
        ev = StoryEvent(
            id="ev-test",
            name="Test",
            game_event_slug="rainy_pier_duet",
            trigger_location="Beach",
            trigger=rebuilt,
            scenes=(SceneCut(id="s1"),),
        )
        key = build_precondition_key(ev, character=char)
        for expected_tok in (
            "Time 500 2540",
            "HasMoney 5000",
            "SpouseBed",
            "NotUpcomingFestival 8",
            "NotActiveDialogueEvent part1_cooldown",
            "NpcVisible Abigail",
            "NotSpouse Shane",
        ):
            self.assertIn(expected_tok, key)

        # Sanity check: schedule conflict when require_npc_present=True and Luna is in Saloon, not Beach!
        pop.load_trigger(
            EventTrigger(time_start=1700, time_end=2200, require_npc_present=True, seasons=("winter",), weathers=("rainy",)),
            location="Beach",
            character=char,
        )
        warns = " ".join(pop.sanity_warnings()).lower()
        self.assertIn("schedule conflict", warns)
        self.assertIn("winter", warns)
        self.assertIn("squidfest", warns)

        # Clicking 1-click Skip SquidFest adds SquidFest to exclude_passive_festivals
        pop.passive_hint_btn.click()
        self.assertIn("SquidFest", pop.build_trigger().exclude_passive_festivals)

        # Wrapper dialog constructs cleanly
        dlg = TriggerPopoverDialog()
        self.assertIsInstance(dlg.popover, TriggerPopover)


class TestAftermathPanel(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_roundtrip_end_behavior_return_location_all_rewards_and_linked_life(self) -> None:
        end = EndBehavior(kind="position", x=18, y=26, return_location="Mountain")
        aftermath = EventAftermath(
            friendship_deltas=(FriendshipDelta(actor="$npc", amount=100),),
            items=(ItemGrant(item_id="(O)395", count=2, quality=2, hold_above_head=True),),
            mail_tomorrow=("luna_note_tomorrow",),
            mail_today=("luna_note_today",),
            flags_to_set=("luna_pier_done",),
            conversation_topics=(ConversationTopicGrant(topic_id="pier_duet", days=5),),
            quests=("126",),
            custom_trigger_actions=(
                "AddMoney -5000",
                "RemoveQuest 127",
                'MarkCookingRecipeKnown Current "Fried Egg"',
                'MarkCraftingRecipeKnown Current "Torch"',
                "AddSpecialOrder SpecialOrder_Luna",
            ),
        )
        char = _sample_character()
        panel = AftermathPanel()
        panel.load_aftermath(
            end,
            aftermath,
            skippable=True,
            skip_after_intro=True,
            event_id="ev-pier-4h",
            has_non_rejoining_branches=True,
            character=char,
        )

        # Exact round-trip of EndBehavior + return_location + all reward types
        self.assertEqual(panel.build_end_behavior(), end)
        self.assertEqual(panel.build_aftermath(), aftermath)
        self.assertTrue(panel.is_skippable())
        self.assertTrue(panel.is_skip_after_intro())
        self.assertFalse(panel.jump_branch_btn.isHidden())

        # Legacy AddCookingRecipe / AddCraftingRecipe upgrade cleanly to Stardew 1.6.15 TriggerActions
        legacy_aftermath = EventAftermath(
            custom_trigger_actions=("AddCookingRecipe Fried Egg", "AddCraftingRecipe Garden Pot")
        )
        panel.load_aftermath(end, legacy_aftermath, event_id="ev-pier-4h", character=char)
        self.assertEqual(
            panel.build_aftermath().custom_trigger_actions,
            ('MarkCookingRecipeKnown Current "Fried Egg"', 'MarkCraftingRecipeKnown Current "Garden Pot"'),
        )
        self.assertNotIn("world_state", [panel.ext_kind_combo.itemData(i) for i in range(panel.ext_kind_combo.count())])

        # Branch-level aftermath loading and saving
        branch = ChoiceBranch(
            id="br-stay",
            name="Stay on the Pier",
            rejoin=False,
            end_behavior=EndBehavior(kind="dialogue", actor="$npc", dialogue="See you tomorrow!$h"),
            aftermath=EventAftermath(
                friendship_deltas=(FriendshipDelta(actor="$npc", amount=50),),
                custom_trigger_actions=('MarkCookingRecipeKnown Current "Chowder"',),
            ),
        )
        panel.load_branch_aftermath(branch, event_id="ev-pier-4h", character=char)
        self.assertTrue(panel.is_branch_mode())
        self.assertTrue(panel.life_card.isHidden())
        self.assertEqual(panel.apply_to_branch(branch), branch)

        # Reload event-level aftermath before testing linked life rules
        panel.load_aftermath(
            end,
            aftermath,
            skippable=True,
            skip_after_intro=True,
            event_id="ev-pier-4h",
            has_non_rejoining_branches=True,
            character=char,
        )

        # Linked Daily Life rules filtered to ev-pier-4h (2 rules: 1 dialogue + 1 routine)
        linked = panel.linked_life_rules()
        self.assertEqual(len(linked), 2)
        self.assertEqual({r["id"] for r in linked}, {"life-dlg-1", "life-rt-1"})

        opened: list[tuple[str, str]] = []
        panel.openLifeRuleRequested.connect(lambda k, rid: opened.append((k, rid)))
        panel.life_list.itemDoubleClicked.emit(panel.life_list.item(0))
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0][1], "life-dlg-1")

        # Interactive UI add & remove rewards + all 10 EndBehavior kinds
        panel.mail_kind_combo.setCurrentIndex(panel.mail_kind_combo.findData("flag"))
        panel.mail_id_edit.setText("extra_story_flag")
        panel._add_mail_flag_quest()
        self.assertIn("extra_story_flag", panel.build_aftermath().flags_to_set)

        before_count = panel.rewards_list.count()
        panel.rewards_list.setCurrentRow(0)
        panel.remove_reward_btn.click()
        self.assertEqual(panel.rewards_list.count(), before_count - 1)

        for kind in (
            "standard", "dialogue", "warp_out", "dialogue_warp_out",
            "position", "invisible", "invisible_warp_out", "new_day", "bed", "wedding",
        ):
            idx = panel.end_kind_combo.findData(kind)
            self.assertGreaterEqual(idx, 0)
            panel.end_kind_combo.setCurrentIndex(idx)
            self.assertEqual(panel.build_end_behavior().kind, kind)

    def test_custom_signature_items_mail_letters_and_quests_pickers_and_embedded_width(self) -> None:
        from PIL import Image as _PilImage

        char = _sample_character()
        char["name"] = "Maren"
        char["internal_name"] = "Maren"
        char["custom_items"] = [
            {
                "id": "ci-tea",
                "slug": "silverleaf_tea",
                "display_name": "Silverleaf Tea",
                "description": "Steeped with silverleaf needles.",
                "sprite_ref": "custom_items/silverleaf_tea.png",
            },
            {
                "id": "ci-compass",
                "slug": "brass_star_compass",
                "display_name": "Brass Star Compass",
                "description": "A pocket brass compass.",
            },
        ]
        char["mail"] = [
            {
                "id": "mail-1",
                "slug": "steeping_tea",
                "title": "Steeping Silverleaf Tea",
                "body": "Dear {Farmer},^Enjoy this blend.",
            },
        ]
        char["quests"] = [
            {
                "id": "quest-1",
                "slug": "polish_compass",
                "quest_type": "ItemDelivery",
                "title": "Polishing the Compass",
                "description": "Bring Refined Quartz.",
                "objective": "Bring 1 Refined Quartz to Maren.",
                "reaction_text": "Thank you!",
            },
        ]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            icon_path = root / "custom_items" / "silverleaf_tea.png"
            icon_path.parent.mkdir(parents=True, exist_ok=True)
            _PilImage.new("RGBA", (16, 16), (90, 175, 130, 255)).save(icon_path)

            panel = AftermathPanel()
            embedded_after = AftermathPanel(embedded=True)
            try:
                ev = StoryEvent(id="ev-maren-4h", name="Tea at Dusk", hearts=4, scenes=(SceneCut(id="s1"),))
                panel.load_event_aftermath(ev, character=char, project_root=root)
                embedded_after.load_event_aftermath(ev, character=char, project_root=root)

                # 1. Authored custom signature items appear at the top of item_picker_combo with exact format & (O){{ModId}}_<slug>
                self.assertEqual(panel.item_picker_combo.itemText(0), "\u2605 Silverleaf Tea (Signature item)")
                self.assertEqual(panel.item_picker_combo.itemData(0), "(O){{ModId}}_silverleaf_tea")
                self.assertEqual(panel.item_picker_combo.itemText(1), "\u2605 Brass Star Compass (Signature item)")
                self.assertEqual(panel.item_picker_combo.itemData(1), "(O){{ModId}}_brass_star_compass")
                self.assertFalse(panel.item_picker_combo.itemIcon(0).isNull())
                self.assertFalse(panel.item_picker_combo.itemIcon(1).isNull())

                panel.item_picker_combo.setCurrentIndex(0)
                panel._add_item()
                added_items = panel.build_aftermath().items
                self.assertEqual(len(added_items), 1)
                self.assertEqual(added_items[0].item_id, "(O){{ModId}}_silverleaf_tea")
                self.assertIn("Silverleaf Tea", panel.rewards_list.item(0).text())

                # 2. Mail tomorrow & Mail today surface authored letters storing {{ModId}}_mail_<slug> AND allow manual custom IDs
                panel.mail_kind_combo.setCurrentIndex(panel.mail_kind_combo.findData("mail_tomorrow"))
                self.assertEqual(panel.mail_id_combo.count(), 1)
                self.assertEqual(panel.mail_id_combo.itemData(0), "{{ModId}}_mail_steeping_tea")
                panel.mail_id_combo.setCurrentIndex(0)
                panel._add_mail_flag_quest()
                self.assertEqual(panel.build_aftermath().mail_tomorrow, ("{{ModId}}_mail_steeping_tea",))

                panel.mail_kind_combo.setCurrentIndex(panel.mail_kind_combo.findData("mail_today"))
                self.assertEqual(panel.mail_id_combo.count(), 1)
                panel.mail_id_edit.setText("manual_custom_letter")
                panel._add_mail_flag_quest()
                self.assertEqual(panel.build_aftermath().mail_today, ("manual_custom_letter",))

                # 3. Add quest surfaces authored quests storing {{ModId}}_quest_<slug> AND allows manual custom IDs
                panel.mail_kind_combo.setCurrentIndex(panel.mail_kind_combo.findData("quest"))
                self.assertEqual(panel.mail_id_combo.count(), 1)
                self.assertEqual(panel.mail_id_combo.itemData(0), "{{ModId}}_quest_polish_compass")
                panel.mail_id_combo.setCurrentIndex(0)
                panel._add_mail_flag_quest()
                panel.mail_id_edit.setText("126")
                panel._add_mail_flag_quest()
                self.assertEqual(panel.build_aftermath().quests, ("{{ModId}}_quest_polish_compass", "126"))

                # 4. Embedded width and friend_actor_combo constraints stay strictly preserved
                embedded_after.resize(290, 760)
                embedded_after.show()
                _app().processEvents()
                self.assertLessEqual(embedded_after.minimumSizeHint().width(), 265)
                self.assertGreaterEqual(embedded_after.friend_actor_combo.minimumWidth(), 84)
            finally:
                panel.close()
                embedded_after.close()


class TestScriptDrawerAndRawCommandEditor(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_script_drawer_compiles_temp_branches_and_syncs_step_highlight(self) -> None:
        assets = _sample_assets()
        char = _sample_character()
        ev = StoryEvent(
            id="ev-cliff-8h",
            name="Cliffside Confession",
            game_event_slug="cliffside_confession",
            status="draft",
            trigger_location="Town",
            scenes=(
                SceneCut(
                    id="cut-1",
                    name="Town Start",
                    map_ref=MapRef(kind="vanilla", target_id="Town"),
                    actors=(ActorPlacement(id="a1", actor_id="$npc", x=20, y=24), ActorPlacement(id="a2", actor_id="farmer", x=20, y=26)),
                    beats=(Beat(id="b1", anchor=DialogueAnchor(actor="$npc", text="Come with me to the cliff.")),),
                ),
                SceneCut(
                    id="cut-2",
                    name="Starlit Cliff",
                    map_ref=MapRef(kind="cutscene_map", target_id="cm-cliff"),
                    actors=(ActorPlacement(id="a3", actor_id="$npc", x=10, y=10), ActorPlacement(id="a4", actor_id="farmer", x=12, y=10)),
                    beats=(
                        Beat(
                            id="b2",
                            anchor=ChoiceAnchor(
                                mode="branch",
                                prompt="Stay a little longer?",
                                branch_options=(
                                    BranchOption(id="o1", label="Always.", branch_id="br_yes"),
                                    BranchOption(id="o2", label="Head back.", branch_id="br_no"),
                                ),
                            ),
                        ),
                    ),
                ),
            ),
            branches={
                "br_yes": ChoiceBranch(id="br_yes", name="Always", segments=(Beat(id="by1", anchor=DialogueAnchor(text="You stayed!")),)),
                "br_no": ChoiceBranch(id="br_no", name="Head back", segments=(Beat(id="bn1", anchor=DialogueAnchor(text="Goodnight.")),)),
            },
        )

        drawer = ScriptDrawer()
        self.assertFalse(drawer.is_expanded())
        drawer.set_expanded(True)
        self.assertTrue(drawer.is_expanded())

        with tempfile.TemporaryDirectory() as tmp:
            tmx_file = Path(tmp) / "event_assets" / "maps" / "starlit_cliff" / "map.tmx"
            tmx_file.parent.mkdir(parents=True, exist_ok=True)
            tmx_file.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<map version="1.10" orientation="orthogonal" renderorder="right-down" '
                'width="24" height="18" tilewidth="16" tileheight="16" infinite="0">'
                '<properties><property name="Outdoors" value="T"/></properties></map>',
                encoding="utf-8",
            )
            drawer.update_event(ev, assets, character=char, project_root=tmp)
        script_text = drawer.compiled_script_text()
        self.assertIn("=== Data/Events/Town ===", script_text)
        self.assertIn("=== Data/Events/Temp ===", script_text)
        self.assertIn("changeToTemporaryMap {{ModId}}_starlit_cliff false", script_text)

        patches = json.loads(drawer.patches_json_text())
        targets = [ch["Target"] for ch in patches["Changes"]]
        self.assertIn("Data/Events/Town", targets)
        self.assertIn("Data/Events/Temp", targets)
        self.assertIn("Maps/{{ModId}}_starlit_cliff", targets)

        # Syncing to Step 0 in Scene 0 highlights the compiled dialogue line
        highlighted = drawer.highlight_step(0, scene_index=0, beat=ev.scenes[0].beats[0])
        self.assertTrue(len(highlighted) >= 1)
        self.assertEqual(len(drawer.script_view.extraSelections()), len(highlighted))

    def test_raw_command_editor_blocks_attach_character_to_temp_sprite(self) -> None:
        editor = RawCommandEditor()
        editor.insert_hint_btn.click()
        self.assertTrue(editor.is_valid())
        cmd = editor.build_raw_command("raw-1")
        self.assertIsInstance(cmd, RawCommand)
        self.assertTrue(len(cmd.commands) >= 1)

        # Hard block on attachCharacterToTempSprite (case-insensitive)
        editor.set_commands(["pause 500", "attachCharacterToTempSprite $npc 12 10"])
        self.assertFalse(editor.is_valid())
        self.assertFalse(editor.error_banner.isHidden())
        self.assertFalse(editor.apply_btn.isEnabled())
        with self.assertRaises(ValueError):
            editor.build_raw_command()


class TestReadinessAndSmapiBridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_readiness_popover_emits_fix_action(self) -> None:
        char = _sample_character()
        bad_ev = StoryEvent(
            id="ev-bad",
            name="Broken Event",
            trigger_location="Beach",
            trigger=EventTrigger(seasons=("winter",), weathers=("rainy",), require_npc_present=True),
            scenes=(
                SceneCut(
                    id="c1",
                    beats=(Beat(id="b1", anchor=RawCommand(id="r1", commands=("attachCharacterToTempSprite $npc 1 1",))),),
                ),
            ),
        )
        readiness = validate_event(bad_ev, character=char)
        pop = ReadinessPopover()
        pop.set_readiness(readiness, status="ready", event_name=bad_ev.name)
        self.assertGreaterEqual(pop.issue_count(), 2)
        self.assertGreaterEqual(len(pop.fix_buttons()), 2)

        clicked_fixes: list[FixAction] = []
        pop.fixRequested.connect(clicked_fixes.append)
        pop.fix_buttons()[0].click()
        self.assertEqual(len(clicked_fixes), 1)
        self.assertIsInstance(clicked_fixes[0], FixAction)

        toggled: list[str] = []
        pop.statusToggled.connect(toggled.append)
        pop.ready_toggle.setChecked(False)
        self.assertEqual(toggled, ["draft"])

    def test_smapi_test_popover_exact_2_line_copy_natural_setup_and_auto_log(self) -> None:
        char = _sample_character()
        ev = StoryEvent(
            id="ev-pier-4h",
            name="Rainy Pier Duet",
            game_event_slug="rainy_pier_duet",
            status="ready",
            trigger_location="Beach",
            trigger=EventTrigger(min_hearts=4, time_start=1700, time_end=2200, weathers=("rainy",), seasons=("spring",)),
            scenes=(SceneCut(id="s1", map_ref=MapRef(kind="vanilla", target_id="Beach")),),
        )
        installed_called: list[bool] = []
        pop = SmapiTestPopover(export_install_callback=lambda: (installed_called.append(True), True)[1])

        with tempfile.TemporaryDirectory() as tmp:
            mod_id = exported_mod_id(char)
            expected_ev_id = event_game_id(ev, char).replace("{{ModId}}", mod_id)
            log_file = Path(tmp) / "SMAPI-latest.txt"
            log_file.write_text(
                f"[12:00:01 INFO  SMAPI] Loaded {mod_id}\n"
                f"[12:00:02 WARN  Content Patcher] {mod_id} minor warning\n"
                f"[12:00:03 ERROR SMAPI] {mod_id} test error line\n",
                encoding="utf-8",
            )
            pop.set_event_context(ev, character=char, log_path=log_file)

            # Exact verified 2-line hot-reload commands
            line1, line2 = pop.hot_reload_commands()
            self.assertEqual(line1, f"patch reload {mod_id}")
            self.assertEqual(line2, f"debug ebi {expected_ev_id}")

            copied_text = pop.copy_hot_reload_commands()
            self.assertEqual(copied_text, f"patch reload {mod_id}\ndebug ebi {expected_ev_id}")
            self.assertEqual(QApplication.clipboard().text(), copied_text)

            # Natural trigger setup uses verified 1.6.15 debug handlers only
            nat_text = pop.copy_natural_trigger_commands()
            self.assertIn(f"debug seenevent {expected_ev_id} false", nat_text)
            self.assertIn("debug rain", nat_text)
            self.assertIn("debug warp Beach", nat_text)
            self.assertNotIn("debug weather", nat_text)

            # 1-click Export & Install
            pop.export_install_btn.click()
            self.assertEqual(installed_called, [True])
            self.assertIn("Installed", pop.install_status_label.text())

            # 1-click Auto SMAPI log read
            report = pop.read_latest_log()
            self.assertTrue(report.found)
            self.assertEqual(len(report.errors), 1)
            self.assertEqual(len(report.warnings), 1)
            self.assertIn("test error line", pop.log_output.toPlainText())


class TestEverydayLabelsAndWheelGuards(unittest.TestCase):
    """S-6 automated check: zero leaked internal class names + wheel guards installed."""

    FORBIDDEN_CLASS_NAMES = (
        r"\bSceneCut\b",
        r"\bBeat\b",
        r"\bCue\b",
        r"\bPropAsset\b",
        r"\bTempActorSheet\b",
        r"\bCutsceneMap\b",
        r"\bEventOutfit\b",
    )

    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def _visible_texts(self, root_widget) -> list[str]:
        texts: list[str] = []
        if root_widget.windowTitle():
            texts.append(root_widget.windowTitle())
        for cls in (QLabel, QPushButton, QToolButton, QCheckBox):
            for w in root_widget.findChildren(cls):
                if w.text():
                    texts.append(w.text())
        for tab_w in root_widget.findChildren(QTabWidget):
            for i in range(tab_w.count()):
                texts.append(tab_w.tabText(i))
        return texts

    def test_no_internal_class_names_leak_and_wheel_guards_installed(self) -> None:
        widgets = [
            EventRibbon(),
            StepProgressBar(),
            StudioTopBar(),
            StudioTopBar(step_mode=True),
            SpriteFramePicker(),
            PropFxPicker(),
            PropFxPickerDialog(assets=_sample_assets()),
            AnimationStudioDialog(assets=_sample_assets()),
            EventArtLibraryDialog(assets=_sample_assets()),
            CreateEventOutfitDialog(),
            SceneCutDialog(assets=_sample_assets()),
            SceneTileBuilderDialog(),
            ImportTmxDialog(),
            TriggerPopover(),
            AftermathPanel(),
            AftermathPanel(embedded=True),
            ScriptDrawer(),
            ScriptInspectorDialog(),
            RawCommandEditor(),
            ReadinessPopover(),
            SmapiTestCard(),
            SmapiTestPopover(),
        ]
        try:
            for w in widgets:
                all_text = "\n".join(self._visible_texts(w))
                for pattern in self.FORBIDDEN_CLASS_NAMES:
                    self.assertIsNone(
                        re.search(pattern, all_text),
                        f"Internal class name matching '{pattern}' leaked into visible UI of {type(w).__name__}",
                    )
                # Every QComboBox, QSpinBox, and QDoubleSpinBox inside a QScrollArea must have wheel guard installed
                for scroll in w.findChildren(QScrollArea):
                    for ctrl in (*scroll.findChildren(QComboBox), *scroll.findChildren(QSpinBox), *scroll.findChildren(QDoubleSpinBox)):
                        self.assertTrue(
                            bool(ctrl.property("_wheelGuardInstalled")),
                            f"Missing install_wheel_guard on {type(ctrl).__name__} ({ctrl.accessibleName()}) in {type(w).__name__}",
                        )
        finally:
            for w in widgets:
                if hasattr(w, "dispose"):
                    w.dispose()
                w.close()


class TestSkinnedLayoutAndMnemonics(unittest.TestCase):
    """Real apply_theme geometry, overlap, clipping, and escaped-ampersand regression checks."""

    @classmethod
    def setUpClass(cls) -> None:
        from meetcute.theme import apply_theme

        app = _app()
        apply_theme(app, content_root=None)

    def _pump(self) -> None:
        app = _app()
        for _ in range(5):
            app.processEvents()

    def test_no_unescaped_ampersands_in_buttons_checkboxes_or_tabs(self) -> None:
        widgets = [
            EventRibbon(),
            StepProgressBar(),
            StudioTopBar(),
            StudioTopBar(step_mode=True),
            SpriteFramePicker(),
            PropFxPicker(),
            PropFxPickerDialog(assets=_sample_assets()),
            AnimationStudioDialog(assets=_sample_assets()),
            EventArtLibraryDialog(assets=_sample_assets()),
            CreateEventOutfitDialog(),
            SceneCutDialog(assets=_sample_assets()),
            SceneTileBuilderDialog(),
            ImportTmxDialog(),
            TriggerPopover(),
            AftermathPanel(),
            AftermathPanel(embedded=True),
            ScriptDrawer(),
            ScriptInspectorDialog(),
            RawCommandEditor(),
            ReadinessPopover(),
            SmapiTestCard(),
            SmapiTestPopover(),
        ]
        try:
            for root in widgets:
                for cls in (QPushButton, QToolButton, QCheckBox):
                    for child in root.findChildren(cls):
                        self.assertIsNone(
                            re.search(r"(?<!&)&(?!&)", child.text()),
                            f"Unescaped '&' in {type(child).__name__} ({child.text()!r}) inside {type(root).__name__}",
                        )
                for tab_w in root.findChildren(QTabWidget):
                    for i in range(tab_w.count()):
                        self.assertIsNone(
                            re.search(r"(?<!&)&(?!&)", tab_w.tabText(i)),
                            f"Unescaped '&' in tab {tab_w.tabText(i)!r} inside {type(root).__name__}",
                        )
        finally:
            for w in widgets:
                if hasattr(w, "dispose"):
                    w.dispose()
                w.close()

    def test_event_icons_zero_emojis_and_human_clock_formatting(self) -> None:
        required_icons = (
            "play", "pause", "prev", "next", "camera", "dialogue", "walk", "pose", "prop",
            "choice", "scene", "music", "gift", "clock", "calendar", "sparkle", "wrench",
            "warning", "check", "plus", "more", "eye", "expand", "kiss", "book", "palette", "code",
        )
        for name in required_icons:
            self.assertIn(name, EVENT_ICON_NAMES)
            icon = event_icon(name, 16)
            self.assertFalse(icon.isNull(), f"Icon {name!r} rendered null")
        for state in ("ready", "draft", "blocked"):
            self.assertFalse(status_dot_icon(state, 8).isNull())
        self.assertTrue(status_dot_icon("empty", 8).isNull())

        self.assertEqual(format_event_clock(600), "6:00 AM")
        self.assertEqual(format_event_clock(2400), "Midnight")
        self.assertEqual(format_event_clock(2500), "1:00 AM")
        self.assertEqual(format_event_clock(2600), "2:00 AM")
        self.assertEqual(format_event_clock_short(600), "6 AM")
        self.assertEqual(format_event_clock_short(2400), "Midnight")
        self.assertEqual(format_event_clock_short(2500), "1 AM")
        for t in (600, 1200, 1700, 2400, 2500, 2600):
            self.assertNotIn("+1d", format_event_clock(t))

        root_dir = Path(__file__).resolve().parents[1]
        owned_files = (
            "meetcute/events/icons.py",
            "meetcute/events/dialogue_codec.py",
            "meetcute/events/animation_studio.py",
            "meetcute/events/outfit_dialog.py",
            "meetcute/events/milestone_bar.py",
            "meetcute/events/trigger_popover.py",
            "meetcute/events/smapi_bridge.py",
            "meetcute/events/scene_cut_dialog.py",
            "meetcute/events/prop_fx_picker.py",
            "meetcute/events/sprite_frame_picker.py",
            "meetcute/events/aftermath_panel.py",
            "meetcute/events/script_drawer.py",
            "meetcute/events/__init__.py",
        )
        emoji_re = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
        for rel in owned_files:
            content = (root_dir / rel).read_text(encoding="utf-8")
            found = emoji_re.findall(content)
            self.assertEqual(found, [], f"Raw emoji/symbol codepoints {found!r} found in {rel}")

    def test_event_ribbon_and_top_bar_fit_660px_zero_clipping_and_script_inspector_dialog(self) -> None:
        from meetcute_core.story_compiler import EventReadiness, ReadinessIssue

        ev_2 = StoryEvent(
            id="ev-2",
            name="2-heart event",
            hearts=2,
            status="draft",
            trigger_location="MarenHome",
            trigger=EventTrigger(min_hearts=2, time_start=600, time_end=2400),
            scenes=(SceneCut(id="s1", beats=(Beat(id="b1", anchor=DialogueAnchor(text="Hello!")),)),),
        )
        ev_4a = StoryEvent(id="ev-4a", name="Part One", hearts=4, status="ready", scenes=(SceneCut(id="s2"),))
        ev_4b = StoryEvent(id="ev-4b", name="Part Two", hearts=4, status="ready", scenes=(SceneCut(id="s3"),))
        ev_sp = StoryEvent(id="ev-sp", name="Intro", hearts=0, category="intro", status="ready", scenes=(SceneCut(id="s4"),))
        rd_map = {
            "ev-2": EventReadiness(
                level="warnings",
                issues=(ReadinessIssue(level="warning", code="w", field="dialogue", message="Check line"),),
            ),
            "ev-4a": EventReadiness(level="ready"),
            "ev-4b": EventReadiness(level="ready"),
            "ev-sp": EventReadiness(level="ready"),
        }

        self.assertEqual(summarize_trigger_pill(ev_2), "2 hearts · MarenHome · 6 AM–Midnight")

        ribbon = EventRibbon()
        top_bar = StudioTopBar()
        try:
            self.assertIs(ribbon.heart_buttons, ribbon.milestone_buttons)
            self.assertIs(ribbon.special_btn, ribbon.special_button)
            self.assertIs(ribbon.new_btn, ribbon.new_button)
            self.assertIs(top_bar.when_btn, top_bar.when_button)
            self.assertIs(top_bar.readiness_btn, top_bar.readiness_button)
            self.assertIs(top_bar.play_btn, top_bar.play_button)
            self.assertIs(top_bar.test_btn, top_bar.test_button)

            ribbon.update_ribbon(
                [ev_2, ev_4a, ev_4b, ev_sp],
                rd_map,
                selected_hearts=14,
                romanceable=True,
            )
            self.assertEqual(ribbon.milestone_buttons[4].text(), "4 (2)")
            self.assertEqual(ribbon.milestone_buttons[4].dot_state(), "ready")
            self.assertEqual(ribbon.milestone_buttons[2].dot_state(), "draft")
            self.assertEqual(ribbon.milestone_buttons[6].dot_state(), "empty")
            self.assertEqual(ribbon.special_button.text(), "Special (1) ▾")

            ribbon.resize(660, 42)
            ribbon.show()
            self._pump()
            ordered = [*ribbon.milestone_buttons.values(), ribbon.special_button, ribbon.new_button]
            prev_right = -1
            for btn in ordered:
                left = btn.mapTo(ribbon, btn.rect().topLeft()).x()
                right = btn.mapTo(ribbon, btn.rect().bottomRight()).x()
                self.assertGreater(left, prev_right, f"Overlap on {btn.text()!r}")
                self.assertLessEqual(right, 660, f"Clipped {btn.text()!r} at x={right} > 660")
                prev_right = right

            # Non-romanceable disables 10 and 14 cleanly without raw emojis
            ribbon.update_ribbon([ev_2], rd_map, selected_hearts=2, romanceable=False)
            self.assertFalse(ribbon.milestone_buttons[10].isEnabled())
            self.assertFalse(ribbon.milestone_buttons[14].isEnabled())
            self.assertEqual(ribbon.milestone_buttons[10].text(), "10")

            top_bar.update_event(ev_4a, rd_map["ev-4a"], sibling_parts=[ev_4a, ev_4b])
            self.assertFalse(top_bar.part_combo.isHidden())
            self.assertIn("Part 1 of 2", top_bar.part_combo.itemText(0))
            self.assertEqual(top_bar.readiness_button.text(), "Included in mod ▾")
            top_bar.set_playing(True)
            self.assertEqual(top_bar.play_button.text(), "Pause")
            top_bar.set_playing(False)
            self.assertEqual(top_bar.play_button.text(), "Play")
            self.assertEqual(top_bar.test_button.text(), "Test")

            top_bar.resize(660, 42)
            top_bar.show()
            self._pump()
            for child in (
                top_bar.title_edit,
                top_bar.part_combo,
                top_bar.when_button,
                top_bar.readiness_button,
                top_bar.play_button,
                top_bar.test_button,
                top_bar.overflow_button,
            ):
                if child.isVisible():
                    right = child.mapTo(top_bar, child.rect().bottomRight()).x()
                    self.assertLessEqual(right, 660, f"TopBar child {child.accessibleName()!r} clipped at {right}")
        finally:
            ribbon.close()
            top_bar.close()

        dlg = ScriptInspectorDialog()
        try:
            self.assertTrue(dlg.drawer.is_expanded())
            self.assertTrue(dlg.drawer.toggle_btn.isHidden())
            self.assertEqual((dlg.width(), dlg.height()), (760, 540))
            dlg.update_event(ev_2, character=_sample_character())
            self.assertIn("=== Data/Events/MarenHome ===", dlg.drawer.compiled_script_text())
            self.assertIn('"Changes"', dlg.drawer.patches_json_text())
        finally:
            dlg.close()

    def test_trigger_popover_fits_within_680px_with_zero_clipped_children(self) -> None:
        dlg = TriggerPopoverDialog()
        try:
            dlg.popover.load_trigger(
                EventTrigger(min_hearts=4, time_start=1700, time_end=2200, weathers=("rainy",)),
                location="Beach",
                slug="rainy_pier_duet",
            )
            dlg.resize(640, 480)
            dlg.show()
            self._pump()
            self.assertLessEqual(dlg.width(), 680)
            for cls in (QPushButton, QToolButton, QCheckBox, QComboBox):
                for child in dlg.findChildren(cls):
                    if not child.isVisible():
                        continue
                    right = child.mapTo(dlg, child.rect().bottomRight()).x()
                    self.assertLessEqual(
                        right,
                        dlg.width() + 2,
                        f"Clipped {type(child).__name__} ({child.accessibleName()}) at x={right} > {dlg.width()}",
                    )

            dlg.popover.set_more_expanded(True)
            dlg.resize(640, 720)
            self._pump()
            self.assertLessEqual(dlg.width(), 680)
            self.assertLessEqual(dlg.popover.more_panel.minimumSizeHint().width(), 620)
            for cls in (QPushButton, QToolButton, QCheckBox, QComboBox):
                for child in dlg.findChildren(cls):
                    if not child.isVisible():
                        continue
                    right = child.mapTo(dlg, child.rect().bottomRight()).x()
                    self.assertLessEqual(
                        right,
                        dlg.width() + 2,
                        f"Expanded clipped {type(child).__name__} ({child.accessibleName()}) at x={right} > {dlg.width()}",
                    )
        finally:
            dlg.close()

    def test_smapi_popover_and_readiness_and_tile_builder_zero_overlap(self) -> None:
        char = _sample_character()
        ev = StoryEvent(
            id="ev-pier-4h",
            name="Rainy Pier Duet",
            game_event_slug="rainy_pier_duet",
            status="ready",
            trigger_location="Beach",
            trigger=EventTrigger(min_hearts=4, time_start=1700, time_end=2200, weathers=("rainy",)),
            scenes=(SceneCut(id="s1", map_ref=MapRef(kind="vanilla", target_id="Beach")),),
        )
        spop = SmapiTestPopover()
        try:
            spop.set_event_context(
                ev,
                character=char,
                last_installed_text="Installed 2 minutes ago to Mods/MeetCute.Luna_12345678",
            )
            spop.resize(580, 620)
            spop.show()
            self._pump()
            self.assertFalse(spop.hot_reload_box.geometry().intersects(spop.copy_hot_reload_btn.geometry()))
            self.assertFalse(spop.hot_reload_box.geometry().intersects(spop.copy_natural_btn.geometry()))
            self.assertTrue(spop.log_card.contentsRect().contains(spop.log_output.geometry()))
        finally:
            spop.close()

        bad_ev = StoryEvent(
            id="ev-bad",
            name="Broken Event",
            trigger_location="Beach",
            trigger=EventTrigger(seasons=("winter",), weathers=("rainy",), require_npc_present=True),
            scenes=(
                SceneCut(
                    id="c1",
                    beats=(Beat(id="b1", anchor=RawCommand(id="r1", commands=("attachCharacterToTempSprite $npc 1 1",))),),
                ),
            ),
        )
        rpop = ReadinessPopover()
        try:
            rpop.set_readiness(validate_event(bad_ev, character=char), status="ready", event_name=bad_ev.name)
            rpop.resize(500, 440)
            rpop.show()
            self._pump()
            for btn in rpop.fix_buttons():
                right = btn.mapTo(rpop, btn.rect().bottomRight()).x()
                self.assertLessEqual(right, rpop.width() + 2)
        finally:
            rpop.close()

        sb = SceneTileBuilderDialog(initial_name="Starlit Cliff")
        try:
            sb.resize(960, 700)
            sb.show()
            self._pump()
            self.assertFalse(sb.live_preview_label.geometry().intersects(sb.preview_status.geometry()))
            self.assertLess(sb.live_preview_label.geometry().bottom(), sb.preview_status.geometry().top())
        finally:
            sb.close()

    def test_step_progress_bar_fits_680px_and_top_bar_step_mode_and_inline_cards(self) -> None:
        bar = StepProgressBar()
        top_bar = StudioTopBar(step_mode=True)
        card = SmapiTestCard()
        embedded_after = AftermathPanel(embedded=True)
        try:
            self.assertLessEqual(bar.height(), 40)
            self.assertEqual(len(bar.step_buttons), 5)
            self.assertEqual(bar.current_step(), 0)

            clicked: list[int] = []
            bar.stepSelected.connect(clicked.append)
            bar.set_step_states({0: "done", 1: "done", 2: "active", 3: "warning", 4: "done"})
            self.assertEqual(bar.current_step(), 2)
            bar.step_buttons[3].click()
            self.assertEqual(clicked, [3])
            self.assertEqual(bar.current_step(), 3)

            bar.resize(680, bar.height())
            bar.show()
            self._pump()
            self.assertLessEqual(bar.sizeHint().width(), 680)
            prev_right = -1
            for pill in bar.step_buttons:
                left = pill.mapTo(bar, pill.rect().topLeft()).x()
                right = pill.mapTo(bar, pill.rect().bottomRight()).x()
                self.assertGreater(left, prev_right, f"Overlap on step {pill.text()!r}")
                self.assertLessEqual(right, 680, f"Step {pill.text()!r} clipped at x={right} > 680")
                prev_right = right

            # Step-mode StudioTopBar hides redundant When/Play/Test and uses icon-only overflow menu
            ev_a = StoryEvent(id="ev-a", name="Rainy Pier Duet", hearts=4, status="ready", scenes=(SceneCut(id="s1"),))
            ev_b = StoryEvent(id="ev-b", name="After the Rain", hearts=4, status="draft", scenes=(SceneCut(id="s2"),))
            top_bar.update_event(ev_a, None, sibling_parts=[ev_a, ev_b])
            self.assertTrue(top_bar.step_mode())
            self.assertTrue(top_bar.when_btn.isHidden())
            self.assertTrue(top_bar.play_btn.isHidden())
            self.assertTrue(top_bar.test_btn.isHidden())
            self.assertEqual(top_bar.overflow_button.text(), "")
            top_bar.resize(680, 42)
            top_bar.show()
            self._pump()
            for child in (top_bar.title_edit, top_bar.part_combo, top_bar.art_clips_btn, top_bar.readiness_btn, top_bar.overflow_button):
                self.assertTrue(child.isVisible())
                right = child.mapTo(top_bar, child.rect().bottomRight()).x()
                self.assertLessEqual(right, 680, f"Step-mode TopBar child clipped at x={right}")

            # Inline SmapiTestCard fits narrow Step 5 right column (310px) with zero clipping/overlap
            char = _sample_character()
            card.set_event_context(ev_a, character=char)
            card.resize(310, 520)
            card.show()
            self._pump()
            self.assertFalse(card.hot_reload_box.geometry().intersects(card.copy_hot_reload_btn.geometry()))
            self.assertFalse(card.hot_reload_box.geometry().intersects(card.copy_natural_btn.geometry()))
            for btn in (card.export_install_btn, card.open_mods_btn, card.copy_hot_reload_btn, card.copy_natural_btn, card.read_log_btn):
                right = btn.mapTo(card, btn.rect().bottomRight()).x()
                self.assertLessEqual(right, 310, f"SmapiTestCard button {btn.text()!r} clipped at x={right} > 310")

            # Embedded AftermathPanel has zero nested QScrollArea, visible end_kind_combo, and fits <=265px min width
            self.assertEqual(embedded_after.findChildren(QScrollArea), [])
            self.assertTrue(embedded_after.more_rewards_panel.isHidden())
            embedded_after.load_event_aftermath(ev_a, character=char)
            embedded_after.resize(290, 760)
            embedded_after.show()
            self._pump()
            self.assertLessEqual(embedded_after.minimumSizeHint().width(), 265)
            self.assertGreater(embedded_after.end_kind_combo.width(), 60)
        finally:
            bar.close()
            top_bar.close()
            card.close()
            embedded_after.close()


if __name__ == "__main__":
    unittest.main()
