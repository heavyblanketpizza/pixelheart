"""Headless Qt desktop tests for Heart Events Studio Director's Stage workspace."""
from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, Qt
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
    HeartEventsStudioPage,
    build_story_starter,
)
from meetcute.vanilla_story import (
    adapt_vanilla_entry_to_v2,
    analyze_event_techniques,
)
from meetcute_core.event_assets import (
    AnimationClip,
    CutsceneMap,
    EventAssetPack,
    FrameStep,
    serialize_event_assets,
)
from meetcute_core.projects import new_project
from meetcute_core.story import (
    ActorFx,
    ActorPlacement,
    AmbientMood,
    Beat,
    BranchOption,
    ChoiceAnchor,
    ChoiceBranch,
    DialogueAnchor,
    EndBehavior,
    EventAftermath,
    EventTrigger,
    FriendshipDelta,
    MapRef,
    MoodAudioAction,
    PauseAnchor,
    RawCommand,
    SceneCut,
    SpriteAction,
    StoryEvent,
    WalkAction,
    Waypoint,
    new_beat,
    new_event,
    serialize_event,
)
from meetcute_core.story_compiler import FixAction, compile_event, validate_event


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _cleanup_page(page: HeartEventsStudioPage) -> None:
    page.dispose()
    page.close()
    page.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _app().processEvents()


def _sample_project_doc(*, events=None, assets: EventAssetPack | None = None) -> dict:
    doc = new_project()
    doc["character"]["name"] = "Luna"
    doc["character"]["internal_name"] = "Luna"
    doc["character"]["romanceable"] = True
    doc["character"]["home_map"] = "Town"
    doc["character"]["home_x"] = 20
    doc["character"]["home_y"] = 24
    doc["character"]["events"] = events if events is not None else []
    if assets is not None:
        doc["event_assets"] = serialize_event_assets(assets)
    return doc


def _crowd_event(actor_count: int = 27) -> StoryEvent:
    actors = [
        ActorPlacement(id=f"a-{i}", actor_id=("$npc" if i == 0 else "farmer" if i == 1 else f"Villager{i}"), x=4 + (i % 10), y=4 + (i // 10), facing=i % 4)
        for i in range(actor_count)
    ]
    return StoryEvent(
        id="ev-crowd-27",
        name="Town Exhibition Crowd",
        hearts=8,
        status="draft",
        trigger_location="Town",
        trigger=EventTrigger(min_hearts=8),
        scenes=(
            SceneCut(
                id="cut-crowd",
                name="Town Square",
                map_ref=MapRef(kind="vanilla", target_id="Town"),
                actors=tuple(actors),
                beats=(
                    Beat(id="b1", anchor=DialogueAnchor(actor="$npc", text="Look at everyone who came today!$h")),
                    Beat(id="b2", anchor=PauseAnchor(duration_ms=600)),
                ),
            ),
        ),
    )


class TestHeartEventsStudioResponsiveAndZeroOverflow(unittest.TestCase):
    """Gate (a): Wide (1100px), Medium (740px / ~430px stage w/ 27 actors), Compact (640px)."""

    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_responsive_reflow_and_27_actor_medium_zero_overflow(self) -> None:
        app = _app()
        page = HeartEventsStudioPage()
        try:
            ev = _crowd_event(27)
            doc = _sample_project_doc(events=[serialize_event(ev)])
            page.set_project(doc)
            page.show()

            # Default opens on Step 1 (When & where) and reparents shared StageCanvas cleanly across steps
            self.assertEqual(page.current_step(), 0)
            self.assertIs(page.step_stack.currentWidget(), page.when_where_step)
            page.set_current_step(1)
            self.assertIs(page.canvas.parentWidget(), page.cast_stage_step.stage_host)
            self.assertFalse(page.canvas.dialogue_overlay_visible)
            page.set_current_step(4)
            self.assertIs(page.canvas.parentWidget(), page.watch_finish_step.stage_host)
            self.assertTrue(page.canvas.dialogue_overlay_visible)

            # Switch to Step 4 (Action & poses) for 3-mode responsive reflow + 27-actor zero overflow
            page.set_current_step(3)
            self.assertIs(page.canvas.parentWidget(), page.action_poses_step.stage_host)

            # 1. Wide Mode (1120px — >= 1040px threshold)
            page.resize(1120, 820)
            app.processEvents()
            self.assertEqual(page.layout_mode, "wide")
            self.assertIs(page.action_poses_step._mode_stack.currentWidget(), page.action_poses_step.wide_host)
            self.assertEqual(len(page.action_poses_step._cast_items), 27)
            self.assertIsNot(page.script_drawer.parentWidget(), page.action_poses_step.stage_card)
            self.assertFalse(page.canvas.dialogue_overlay_visible)

            # 2. Medium Mode (740px — e.g. 1360px window with sidebar + AI Designer dock open)
            page.resize(740, 820)
            app.processEvents()
            self.assertEqual(page.layout_mode, "medium")
            self.assertIs(page.action_poses_step._mode_stack.currentWidget(), page.action_poses_step.medium_host)

            # Force stage column to exact 430px budget and assert ZERO overflow on single top & bottom bars!
            page.action_poses_step.medium_splitter.setSizes([430, 286])
            app.processEvents()
            self.assertLessEqual(page.action_poses_step.stage_header.minimumSizeHint().width(), 430)
            self.assertLessEqual(page.action_poses_step.stage_footer.minimumSizeHint().width(), 430)
            for bar in (page.action_poses_step.stage_header, page.action_poses_step.stage_footer):
                bar_rect = bar.rect()
                children = [*bar.findChildren(QPushButton), *bar.findChildren(QToolButton), *bar.findChildren(QComboBox)]
                for child in children:
                    if child.parentWidget() is bar and child.isVisible():
                        g = child.geometry()
                        self.assertLessEqual(
                            g.right(),
                            bar_rect.right() + 2,
                            f"Child {child.accessibleName() or child.text()} overflowed {bar.objectName()} "
                            f"({g.right()} > {bar_rect.right()}) at 430px stage width!",
                        )

            # 3. Compact Mode (640px) + Segmented Moments / Edit action toggle
            page.resize(640, 760)
            app.processEvents()
            self.assertEqual(page.layout_mode, "compact")
            self.assertIs(page.action_poses_step._mode_stack.currentWidget(), page.action_poses_step.compact_host)
            page.action_poses_step.compact_edit_btn.click()
            self.assertEqual(page.action_poses_step.compact_bottom_stack.currentIndex(), 1)
            page.action_poses_step.compact_moments_btn.click()
            self.assertEqual(page.action_poses_step.compact_bottom_stack.currentIndex(), 0)

            # Focus Stage toggle emits signal cleanly
            toggled: list[bool] = []
            page.focusStageToggled.connect(toggled.append)
            page.toggle_focus_stage()
            self.assertEqual(toggled, [True])
            page.toggle_focus_stage()
            self.assertEqual(toggled, [True, False])
        finally:
            _cleanup_page(page)


class TestFourStoryStartersValidity(unittest.TestCase):
    """Gate (b): All 4 Story Starters compile cleanly to Stardew 1.6.15 & pass validate_event."""

    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_all_four_starters_compile_and_validate_without_blocking_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj_root = Path(tmp)
            proj_file = proj_root / "project.json"
            page = HeartEventsStudioPage()
            try:
                doc = _sample_project_doc()
                page.set_project(doc, project_file=proj_file)
                char = {**doc["character"]}

                for key in (
                    "rainy_pier_duet",
                    "cliffside_confession",
                    "cozy_kitchen_cooking",
                    "saloon_ensemble_night",
                ):
                    ev = page.create_from_starter(key)
                    self.assertIsNotNone(ev, f"Starter {key} failed to create")
                    assert ev is not None
                    world = doc.get("world", {})
                    readiness = validate_event(ev, page.event_assets(), character=char, world=world)
                    self.assertEqual(
                        readiness.errors,
                        (),
                        f"Starter {key} had blocking errors: {[e.message for e in readiness.errors]}",
                    )
                    compiled = compile_event(ev, page.event_assets(), character=char, world=world)
                    self.assertTrue(compiled.entries_by_location, f"Starter {key} produced empty compiled entries")

                    flat_scripts = "\n".join(
                        script
                        for loc_map in compiled.entries_by_location.values()
                        for script in loc_map.values()
                    )
                    if key == "rainy_pier_duet":
                        self.assertIn("glow ", flat_scripts)
                        self.assertNotIn("ambientLight ", flat_scripts)
                        self.assertIn("quickQuestion", flat_scripts)
                        self.assertIn("showFrame 98", flat_scripts)
                    elif key == "cliffside_confession":
                        self.assertIn("Temp", compiled.entries_by_location)
                        self.assertIn("ambientLight 0 0 0", flat_scripts)
                        self.assertIn("showKissFrame", flat_scripts)
                        self.assertIn("changeLocation Mountain", flat_scripts)
                        self.assertIn("end position 18 26", flat_scripts)
                    elif key == "cozy_kitchen_cooking":
                        self.assertIn("addObject", flat_scripts)
                        self.assertIn("textAboveHead", flat_scripts)
                        self.assertIn("setSkipActions", flat_scripts)
                    elif key == "saloon_ensemble_night":
                        self.assertGreaterEqual(len(ev.scenes[0].actors), 6)
                        self.assertIn("doAction", flat_scripts)
                        self.assertIn("changeSprite", flat_scripts)
            finally:
                _cleanup_page(page)


class TestNonDemotingReadyStatusAndFixes(unittest.TestCase):
    """Gate (c): Editing a status='ready' event NEVER demotes it to 'draft'; 1-click fixes work."""

    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_editing_ready_event_never_demotes_status(self) -> None:
        page = HeartEventsStudioPage()
        try:
            ev = StoryEvent(
                id="ev-ready-1",
                name="Pier Coffee",
                hearts=2,
                status="ready",
                trigger_location="Beach",
                trigger=EventTrigger(min_hearts=2),
                scenes=(
                    SceneCut(
                        id="c1",
                        name="Beach",
                        map_ref=MapRef(kind="vanilla", target_id="Beach"),
                        actors=(
                            ActorPlacement(id="a1", actor_id="$npc", x=10, y=10, facing=2),
                            ActorPlacement(id="a2", actor_id="farmer", x=12, y=10, facing=3),
                        ),
                        beats=(
                            Beat(id="b1", anchor=DialogueAnchor(actor="$npc", text="Good morning, @!$h")),
                        ),
                    ),
                ),
            )
            page.set_project(_sample_project_doc(events=[serialize_event(ev)]))
            self.assertEqual(page.current_event().status, "ready")
            self.assertIn("Included in mod", page.top_bar.readiness_button.text())

            # Edit title, dialogue (even introducing a forbidden '/'), facing, and add step
            page.top_bar.title_edit.setText("Pier Coffee Edited")
            page.top_bar.titleChanged.emit("Pier Coffee Edited")
            self.assertEqual(page.current_event().status, "ready")

            page.inspector.dlg_text_edit.setPlainText("Bad slash / inside ready event!")
            self.assertEqual(page.current_event().status, "ready")
            self.assertIn("Included in mod", page.top_bar.readiness_button.text())
            self.assertIn("fix", page.top_bar.readiness_button.text().lower())

            # 1-click fix_dialogue resolves error while staying Included in mod!
            self.assertTrue(page.apply_fix_action(FixAction("fix_dialogue", "Fix Dialogue")))
            self.assertEqual(page.current_event().status, "ready")
            self.assertEqual(page.top_bar.readiness_button.text(), "Included in mod ▾")

            # Add step & rotate facing — still Ready!
            page.set_selected_actor_facing(1)
            page.quick_add_step("pause")
            self.assertEqual(page.current_event().status, "ready")
        finally:
            _cleanup_page(page)

    def test_one_click_readiness_fixes(self) -> None:
        page = HeartEventsStudioPage()
        try:
            ev = StoryEvent(
                id="ev-fix-1",
                name="Rainy Issue Test",
                hearts=4,
                status="ready",
                trigger_location="Beach",
                trigger=EventTrigger(min_hearts=4, weathers=("rainy",), require_npc_present=True),
                scenes=(
                    SceneCut(
                        id="c1",
                        name="Beach",
                        map_ref=MapRef(kind="vanilla", target_id="Beach"),
                        ambient_mood=AmbientMood(lighting_mode="custom", tint_hex="#334477", darkness=0.5),
                        actors=(ActorPlacement(id="a1", actor_id="$npc", x=10, y=10, facing=2),),
                        beats=(
                            Beat(
                                id="b1",
                                anchor=RawCommand(
                                    id="r1",
                                    blocking=True,
                                    commands=("attachCharacterToTempSprite Luna", "pause 400"),
                                ),
                            ),
                        ),
                    ),
                ),
            )
            page.set_project(_sample_project_doc(events=[serialize_event(ev)]))
            rd = validate_event(page.current_event(), page.event_assets(), character=page._character)
            self.assertEqual(rd.level, "blocked")

            # Execute every emitted FixAction
            for issue in rd.issues:
                if issue.fix_action is not None:
                    self.assertTrue(page.apply_fix_action(issue.fix_action))

            rd_after = validate_event(page.current_event(), page.event_assets(), character=page._character)
            self.assertEqual(rd_after.errors, ())
            self.assertFalse(page.current_event().trigger.require_npc_present)
            self.assertEqual(page.current_event().scenes[0].ambient_mood.lighting_mode, "natural")
        finally:
            _cleanup_page(page)


class TestPlaybackChoicesDirectManipulationAndReceipts(unittest.TestCase):
    """Gates (d) & (e): Live playback + choice click + Rewind to Choice, facing, walk L-path, placeholders, focus_receipt."""

    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_live_playback_interactive_choice_and_rewind(self) -> None:
        page = HeartEventsStudioPage()
        try:
            page.set_project(_sample_project_doc())
            ev = page.create_from_starter("cliffside_confession")
            assert ev is not None

            # Step 5 Screening Room: cinema dialogue overlay ON + interactive choice + Rewind to choice
            page.set_current_step(4)
            self.assertTrue(page.canvas.dialogue_overlay_visible)

            # Jump to Scene 2 Choice Step (cut 1, beat 1)
            page.playback.set_cursor(1, 1, 0)
            frame = page.playback.current_frame()
            self.assertIsNotNone(frame)
            assert frame is not None
            self.assertTrue(frame.waiting_for_choice)
            self.assertIsNotNone(frame.dialogue)
            self.assertEqual(len(frame.dialogue.choice_options), 2)

            # Click Option 0 via StageCanvas choiceSelected signal
            page.canvas.choiceSelected.emit(0)
            self.assertTrue(bool(page.playback.choice_path))
            self.assertFalse(page.watch_finish_step.branch_pill_host.isHidden())

            # Click Rewind to Choice -> returns cleanly to the choice prompt!
            page.watch_finish_step.rewind_choice_btn.click()
            self.assertEqual(page.playback.choice_path, ())
            self.assertTrue(page.watch_finish_step.branch_pill_host.isHidden())
            self.assertTrue(page.playback.current_frame().waiting_for_choice)

            # Step 4 Directing Workspace: camera view, editing dialogue overlay gating, and Pose jump
            page.set_current_step(3)
            page.act_cam_view.trigger()
            self.assertTrue(page.canvas.camera_view)

            # Dialogue overlay auto-shows while playing, stays hidden while editing unless toggled in View
            page.playback.set_cursor(0, 0, 0)
            page.playback.pause()
            page._playback_paused_on_choice = False
            page._sync_dialogue_overlay_visibility()
            self.assertFalse(page.canvas.dialogue_overlay_visible)
            page.playback.play()
            self.assertTrue(page.canvas.dialogue_overlay_visible)
            page.playback.pause()
            self.assertFalse(page.canvas.dialogue_overlay_visible)
            page.act_dialogue_overlay.setChecked(True)
            self.assertTrue(page.canvas.dialogue_overlay_visible)
            page.act_dialogue_overlay.setChecked(False)
            self.assertFalse(page.canvas.dialogue_overlay_visible)

            # Pose action palette tile jumps directly to Pose & animation inspector for selected character
            page._jump_to_selected_actor_pose()
            self.assertEqual(page.inspector.active_mode, "sprite")
        finally:
            _cleanup_page(page)

    def test_inline_facing_walk_l_path_placeholder_chip_and_focus_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj_root = Path(tmp)
            proj_file = proj_root / "character.json"
            sprite_file = proj_root / "artwork" / "sprite.png"
            sprite_file.parent.mkdir(parents=True, exist_ok=True)
            sprite_file.write_bytes(b"\x89PNG\r\n\x1a\n")
            page = HeartEventsStudioPage()
            try:
                clip = AnimationClip(
                    id="clip-guitar-ph",
                    name="Acoustic Guitar",
                    target_actor="$npc",
                    steps=(FrameStep(16, 1),),
                    placeholder=True,
                    placeholder_description="Draw 4 guitar frames",
                )
                ev = StoryEvent(
                    id="ev-pier-4",
                    name="Pier Rehearsal",
                    hearts=4,
                    status="draft",
                    trigger_location="Beach",
                    trigger=EventTrigger(min_hearts=4),
                    scenes=(
                        SceneCut(
                            id="c1",
                            name="Beach Pier",
                            map_ref=MapRef(kind="vanilla", target_id="Beach"),
                            actors=(
                                ActorPlacement(id="a1", actor_id="$npc", x=10, y=10, facing=2),
                                ActorPlacement(id="a2", actor_id="farmer", x=14, y=10, facing=3),
                            ),
                            beats=(
                                Beat(
                                    id="beat-walk-1",
                                    anchor=WalkAction(
                                        id="w1",
                                        blocking=True,
                                        actor="$npc",
                                        waypoints=(Waypoint(x=12, y=10),),
                                        final_facing=1,
                                    ),
                                ),
                                Beat(
                                    id="beat-target-2",
                                    cues=(SpriteAction(id="sp1", mode="animate", actor="$npc", clip_id=clip.id),),
                                    anchor=DialogueAnchor(actor="$npc", text="Listen to this melody!$h"),
                                ),
                            ),
                        ),
                    ),
                )
                doc = _sample_project_doc(events=[serialize_event(ev)], assets=EventAssetPack(clips=(clip,)))
                doc["artwork"]["sprite"] = "artwork/sprite.png"
                page.set_project(doc, project_file=proj_file)

                # 1. 1-click facing rotation on Step 2 (Right = 1) updates opening cast cleanly
                page.set_current_step(1)
                page.cast_stage_step.facing_buttons[1].click()
                self.assertEqual(page.current_event().scenes[0].actors[0].facing, 1)
                page.set_current_step(3)

                # 2. L-path walk update via canvas walkPathEdited signal
                l_path = [Waypoint(x=12, y=10), Waypoint(x=12, y=14)]
                page.canvas.walkPathEdited.emit("$npc", l_path, 2)
                walk_anc = page.current_event().scenes[0].beats[0].anchor
                self.assertIsInstance(walk_anc, WalkAction)
                assert isinstance(walk_anc, WalkAction)
                self.assertEqual([(w.x, w.y) for w in walk_anc.waypoints], [(12, 10), (12, 14)])
                self.assertEqual(walk_anc.final_facing, 2)

                # 3. AI placeholder chip click -> opens PixelPainterDialog, writes base sprite & clears placeholder=False
                with patch("meetcute.events.studio_page.PixelPainterDialog") as mock_painter:
                    inst = mock_painter.return_value
                    inst.exec.return_value = QDialog.DialogCode.Accepted
                    inst.result_png = b"\x89PNG\r\n\x1a\nCLIP"
                    page.beat_strip.placeholderFixRequested.emit("clip", "clip-guitar-ph")
                resolved_clip = page.event_assets().get_clip("clip-guitar-ph")
                self.assertIsNotNone(resolved_clip)
                self.assertFalse(resolved_clip.placeholder)
                self.assertEqual(sprite_file.read_bytes(), b"\x89PNG\r\n\x1a\nCLIP")

                # 4. focus_receipt("story:4:ev-pier-4:beat-target-2") routes dialogue beat to Step 3
                ok = page.focus_receipt("story:4:ev-pier-4:beat-target-2")
                self.assertTrue(ok)
                self.assertEqual(page.current_step(), 2)
                self.assertEqual(page._selected_beat, 1)
                self.assertEqual(page.inspector.active_mode, "dialogue")
                self.assertEqual(page.playback.beat_index, 1)
                self.assertEqual(page.beat_strip._highlighted_beat_id, "beat-target-2")

                # 5. Merge non-blocking step into 'At the same time' rail & split back out + Undo/Redo
                page.set_current_step(3)
                page.quick_add_step("pose")  # inserted at index 2 (non-blocking cue-only step)
                self.assertEqual(len(page.current_event().scenes[0].beats), 3)
                page.beat_strip.mergeStepWithPreviousRequested.emit(0, 2)
                self.assertEqual(len(page.current_event().scenes[0].beats), 2)
                self.assertEqual(len(page.current_event().scenes[0].beats[1].cues), 2)
                page.beat_strip.splitCueRequested.emit(0, 1, 1)
                self.assertEqual(len(page.current_event().scenes[0].beats), 3)
                self.assertTrue(page.undo())
                self.assertEqual(len(page.current_event().scenes[0].beats), 2)
                self.assertTrue(page.redo())
                self.assertEqual(len(page.current_event().scenes[0].beats), 3)
            finally:
                _cleanup_page(page)

    def test_v1_auto_migration_on_load_and_vanilla_dissector_v2_adaptation(self) -> None:
        page = HeartEventsStudioPage()
        try:
            v1_ev = new_event()
            v1_ev["name"] = "Legacy V1 Beach"
            v1_ev["hearts"] = 2
            v1_ev["location"] = "Beach"
            v1_ev["story"]["stage"] = "ready"
            v1_ev["story"]["beats"] = [
                {**new_beat("dialogue"), "actor": "$npc", "text": "Hello from v1!$h"},
            ]
            doc = _sample_project_doc(events=[v1_ev])
            page.set_project(doc)
            loaded = page.current_event()
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.schema_version, 2)
            self.assertEqual(loaded.status, "ready")
            self.assertEqual(loaded.name, "Legacy V1 Beach")

            # Dissector v2 adaptation & technique analysis
            sample_entry = {
                "key": "ab4h",
                "event_id": "4",
                "event_key": "4/f Abigail 1000/w rainy/t 1200 1900",
                "location": "Mountain",
                "hearts": 4,
                "script": (
                    'rain/10 10/Abigail 10 10 2 farmer 12 10 3/'
                    'animate Abigail false true 180 16 17 18 19/'
                    'glow 100 160 220 true/'
                    'viewport move 1 0 3000/'
                    'speak Abigail "Let us play a duet in the rain!$h"/'
                    'end'
                ),
            }
            adapted, _assets = adapt_vanilla_entry_to_v2(sample_entry, source_npc_name="Abigail")
            self.assertEqual(adapted.schema_version, 2)
            self.assertEqual(adapted.status, "draft")
            self.assertEqual(adapted.scenes[0].actors[0].actor_id, "$npc")
            tags = analyze_event_techniques(adapted, _assets)
            self.assertIn("Custom Animation", tags)
            self.assertIn("Camera Pan", tags)
            self.assertIn("Mood Lighting / Glow", tags)
        finally:
            _cleanup_page(page)

    def test_event_ribbon_multipart_special_nonromance_and_nested_branch_breadcrumb(self) -> None:
        page = HeartEventsStudioPage()
        try:
            b_lvl2 = ChoiceBranch(
                id="br_lvl2",
                name="Deep Confession",
                segments=(Beat(id="b-deep", anchor=DialogueAnchor(text="Really?$l")),),
                rejoin=False,
            )
            b_lvl1 = ChoiceBranch(
                id="br_lvl1",
                name="Get in Boat",
                segments=(
                    Beat(
                        id="b-choice2",
                        anchor=ChoiceAnchor(
                            mode="branch",
                            prompt="Confess?",
                            branch_options=(
                                BranchOption(id="o2a", label="Yes", branch_id="br_lvl2"),
                                BranchOption(id="o2b", label="Not yet", branch_id="br_lvl2"),
                            ),
                        ),
                    ),
                ),
                rejoin=False,
            )
            ev4a = StoryEvent(
                id="ev-4a",
                name="Part One",
                hearts=4,
                status="ready",
                trigger_location="Beach",
                trigger=EventTrigger(min_hearts=4),
                scenes=(
                    SceneCut(
                        id="c1",
                        name="Beach",
                        map_ref=MapRef(kind="vanilla", target_id="Beach"),
                        actors=(ActorPlacement(id="a1", actor_id="$npc", x=10, y=10),),
                        beats=(
                            Beat(
                                id="b-choice1",
                                anchor=ChoiceAnchor(
                                    mode="branch",
                                    prompt="Board the boat?",
                                    branch_options=(
                                        BranchOption(id="o1a", label="Get in Boat", branch_id="br_lvl1"),
                                        BranchOption(id="o1b", label="Stay on Pier", branch_id="br_lvl1"),
                                    ),
                                ),
                            ),
                        ),
                    ),
                ),
                branches={"br_lvl1": b_lvl1, "br_lvl2": b_lvl2},
            )
            ev4b = StoryEvent(
                id="ev-4b",
                name="Part Two",
                hearts=4,
                status="draft",
                trigger_location="Town",
                trigger=EventTrigger(min_hearts=4),
                scenes=(SceneCut(id="c2", name="Town", map_ref=MapRef(kind="vanilla", target_id="Town")),),
            )
            ev_intro = StoryEvent(
                id="ev-intro",
                name="Arrival Intro",
                category="intro",
                hearts=0,
                status="draft",
                trigger_location="Town",
                trigger=EventTrigger(min_hearts=0),
                scenes=(SceneCut(id="c3", name="Town", map_ref=MapRef(kind="vanilla", target_id="Town")),),
            )
            doc = _sample_project_doc(events=[serialize_event(ev4a), serialize_event(ev4b), serialize_event(ev_intro)])
            doc["character"]["romanceable"] = False
            page.set_project(doc)

            # Multi-part (2) badge & Part Switcher visible
            self.assertIn("(2)", page.ribbon.milestone_buttons[4].text())
            self.assertFalse(page.top_bar.part_combo.isHidden())
            self.assertEqual(page.top_bar.part_combo.count(), 2)
            # Special (1) dropdown populated (zero duplicate More label, zero raw star emoji)
            self.assertIn("Special (1)", page.ribbon.special_button.text())
            # 10 and 14 heart pills disabled when romanceable=False (zero raw lock emoji)
            self.assertFalse(page.ribbon.milestone_buttons[10].isEnabled())
            self.assertNotIn("\U0001f512", page.ribbon.milestone_buttons[10].text())
            self.assertFalse(page.ribbon.milestone_buttons[14].isEnabled())

            # Depth-2 nested branch breadcrumb navigation
            page.beat_strip.enterBranchRequested.emit("br_lvl1", "Get in Boat")
            self.assertEqual(len(page._branch_stack), 1)
            self.assertFalse(page.beat_strip.breadcrumb_bar.isHidden())
            page.beat_strip.enterBranchRequested.emit("br_lvl2", "Deep Confession")
            self.assertEqual(len(page._branch_stack), 2)
            page.beat_strip.breadcrumbPopped.emit(1)
            self.assertEqual(len(page._branch_stack), 1)
            page.beat_strip.breadcrumbPopped.emit(0)
            self.assertEqual(len(page._branch_stack), 0)
            self.assertTrue(page.beat_strip.breadcrumb_bar.isHidden())

            # Scene Setup obstacle clear (makeInvisible) + Step 5 Ending + Step 1 Story Notes
            page.set_current_step(3)
            page.beat_strip.sceneSelected.emit(0)
            self.assertEqual(page.inspector.active_mode, "scene")
            page.inspector._add_invisible_rect()
            self.assertEqual(len(page.current_event().scenes[0].invisible_rects), 1)

            page.beat_strip.aftermathSelected.emit()
            self.assertEqual(page.current_step(), 4)
            self.assertIs(page.step_stack.currentWidget(), page.watch_finish_step)

            page.top_bar.storyNotesRequested.emit()
            self.assertEqual(page.current_step(), 0)
            self.assertTrue(page.when_where_step.notes_toggle_btn.isChecked())
            page.when_where_step.premise_edit.setPlainText("A starlit boat ride.")
            self.assertEqual(page.current_event().notes.premise, "A starlit boat ride.")

            # save_into_project round-trip preserves v2 events and event_assets
            saved_doc = page.save_into_project(new_project())
            self.assertEqual(len(saved_doc["character"]["events"]), 3)
            self.assertEqual(saved_doc["character"]["events"][0]["schema_version"], 2)
            self.assertIn("event_assets", saved_doc)
        finally:
            _cleanup_page(page)


class TestStudioEverydayLabelsAndWheelGuards(unittest.TestCase):
    """Gate (f): S-6 everyday label audit & wheel guard audit on the complete Studio workspace."""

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

    def test_zero_internal_jargon_and_wheel_guards_everywhere(self) -> None:
        page = HeartEventsStudioPage()
        try:
            page.set_project(_sample_project_doc())
            page.create_from_starter("cliffside_confession")
            all_text = "\n".join(self._visible_texts(page))
            for pattern in self.FORBIDDEN_CLASS_NAMES:
                self.assertIsNone(
                    re.search(pattern, all_text),
                    f"Forbidden internal class name '{pattern}' leaked into HeartEventsStudioPage UI!",
                )
            for scroll in page.findChildren(QScrollArea):
                for ctrl in (
                    *scroll.findChildren(QComboBox),
                    *scroll.findChildren(QSpinBox),
                    *scroll.findChildren(QDoubleSpinBox),
                ):
                    self.assertTrue(
                        bool(ctrl.property("_wheelGuardInstalled")),
                        f"Missing install_wheel_guard on {type(ctrl).__name__} ({ctrl.accessibleName()})",
                    )
        finally:
            _cleanup_page(page)


class TestFixLoop1Regressions(unittest.TestCase):
    """Regression coverage for Fix Loop 1 defects across Stage, Ribbon, Storyboard, Inspector, and Studio."""

    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_themed_wide_and_medium_layout_zero_ellipsis_and_icon_sizes(self) -> None:
        from meetcute.theme import apply_theme
        from meetcute.events.beat_strip import _StepCard

        app = _app()
        prev_style = app.styleSheet()
        apply_theme(app, content_root=None)
        page = HeartEventsStudioPage()
        try:
            ev, assets = build_story_starter("rainy_pier_duet", hearts=4, character={"name": "Abigail"})
            doc = _sample_project_doc(events=[serialize_event(ev)])
            doc["event_assets"] = serialize_event_assets(assets)
            doc["character"]["name"] = "Abigail"
            page.set_project(doc)
            page.set_current_step(3)
            page.resize(1120, 720)
            page.show()
            app.processEvents()

            self.assertEqual(page.layout_mode, "wide")
            self.assertLessEqual(page.minimumSizeHint().width(), 640)
            # Step mode hides redundant When / Play / Test header buttons cleanly
            self.assertTrue(page.top_bar.when_button.isHidden())
            self.assertTrue(page.top_bar.play_button.isHidden())
            self.assertTrue(page.top_bar.test_button.isHidden())
            self.assertGreaterEqual(page.beat_strip.width(), 230)
            self.assertGreaterEqual(page.inspector.width(), 280)
            self.assertEqual(page.top_bar.title_edit.cursorPosition(), 0)
            self.assertGreaterEqual(page.top_bar.overflow_button.width(), 24)
            self.assertGreaterEqual(page.top_bar.art_clips_btn.width(), 60)
            self.assertGreaterEqual(page.action_poses_step.art_clips_btn.width(), 60)

            qbtns = list(page.beat_strip.quick_buttons.values())
            self.assertEqual(len(qbtns), 3)
            fm = qbtns[0].fontMetrics()
            for btn in qbtns:
                self.assertGreaterEqual(btn.width(), fm.horizontalAdvance(btn.text()) + 4, f"Collapsed button: {btn.text()}")

            # Verify real-portraits-only expression filter drops blank trailing portrait #9
            from PySide6.QtGui import QColor, QImage, QPainter
            sheet = QImage(128, 320, QImage.Format.Format_RGBA8888)
            sheet.fill(Qt.GlobalColor.transparent)
            p = QPainter(sheet)
            for idx in range(9):  # Paint frames 0..8, leave frame 9 completely blank!
                p.fillRect((idx % 2) * 64 + 8, (idx // 2) * 64 + 8, 48, 48, QColor("#cc6644"))
            p.end()
            page._portraits_qimg["$npc"] = sheet
            page._sync_inspector_context(page.current_event())
            page._refresh_inspector(page.current_event())
            custom_labels = [w.text() for w in page.inspector.dlg_emotion_bar._custom_widgets]
            self.assertEqual(custom_labels, ["#6", "#7", "#8"])
            self.assertNotIn("#9", custom_labels)

            pause_card = _StepCard(
                0,
                0,
                1,
                Beat(id="b_p", anchor=PauseAnchor(duration_ms=500)),
                event=ev,
                assets=EventAssetPack(),
                actor_names={},
            )
            pause_texts = " ".join(lbl.text() for lbl in pause_card.findChildren(QLabel))
            self.assertIn("0.5s", pause_texts)
            self.assertNotIn("ss", pause_texts)
            pause_card.deleteLater()

            page.resize(760, 720)
            app.processEvents()
            self.assertEqual(page.layout_mode, "medium")
            self.assertEqual(page.width(), 760)
            self.assertLessEqual(page.minimumSizeHint().width(), 640)
            for btn in qbtns:
                self.assertGreaterEqual(btn.width(), fm.horizontalAdvance(btn.text()) + 4, f"Medium collapsed button: {btn.text()}")
            cur_pg = page.inspector.stack.currentWidget()
            if isinstance(cur_pg, QScrollArea) and cur_pg.widget() is not None:
                self.assertLessEqual(cur_pg.widget().minimumSizeHint().width(), cur_pg.viewport().width())
        finally:
            _cleanup_page(page)
            app.setStyleSheet(prev_style)

    def test_facing_zero_and_mid_branch_scenecut_selection_and_editing(self) -> None:
        from meetcute.events.beat_strip import summarize_cue
        from meetcute_core.story import ActorMotion

        ev = StoryEvent(
            id="ev_mid_br",
            name="Mid Branch SceneCut",
            hearts=6,
            trigger_location="Beach",
            trigger=EventTrigger(min_hearts=6),
            scenes=(
                SceneCut(
                    id="c0",
                    name="Pier",
                    map_ref=MapRef(kind="vanilla", target_id="Beach"),
                    actors=(ActorPlacement(id="a1", actor_id="$npc", x=10, y=10),),
                    beats=(
                        Beat(
                            id="b_face",
                            cues=(
                                ActorMotion(id="m_up", mode="face", actor="$npc", facing=0),
                                ActorMotion(id="m_warp", mode="warp", actor="$npc", x=8, y=9, facing=None),
                            ),
                            anchor=DialogueAnchor(actor="$npc", text="Look north!"),
                        ),
                        Beat(
                            id="b_ch",
                            anchor=ChoiceAnchor(
                                mode="branch",
                                prompt="Take the boat?",
                                branch_options=(
                                    BranchOption(id="o1", label="Set sail", branch_id="br_sea"),
                                    BranchOption(id="o2", label="Stay", branch_id="br_sea"),
                                ),
                            ),
                        ),
                    ),
                ),
            ),
            branches={
                "br_sea": ChoiceBranch(
                    id="br_sea",
                    name="Set sail",
                    segments=(
                        Beat(id="br_b0", anchor=PauseAnchor(duration_ms=400)),
                        SceneCut(
                            id="br_cut1",
                            name="Out at Sea",
                            map_ref=MapRef(kind="vanilla", target_id="Beach"),
                            actors=(ActorPlacement(id="ba1", actor_id="$npc", x=15, y=15),),
                            beats=(
                                Beat(id="br_inner_0", anchor=DialogueAnchor(actor="$npc", text="Quiet waters.")),
                            ),
                        ),
                    ),
                ),
            },
        )
        self.assertIn("↑", summarize_cue(ev.scenes[0].beats[0].cues[0], EventAssetPack(), {"$npc": "Abigail"}))

        page = HeartEventsStudioPage()
        try:
            page.set_project(_sample_project_doc(events=[serialize_event(ev)]))
            page._select_cue(0, 0, 0)
            self.assertEqual(page.inspector.mot_facing_combo.currentData(), 0)
            page.inspector._on_motion_changed()
            self.assertEqual(page.current_event().scenes[0].beats[0].cues[0].facing, 0)

            page._select_cue(0, 0, 1)
            self.assertFalse(page.inspector.mot_facing_combo.isEnabled())
            page.inspector._on_motion_changed()
            self.assertIsNone(page.current_event().scenes[0].beats[0].cues[1].facing)

            page.beat_strip.enterBranchRequested.emit("br_sea", "Set sail")
            page.beat_strip.sceneSelected.emit(1)
            self.assertEqual(page.inspector.active_mode, "scene")
            self.assertEqual(page.inspector.sc_name_edit.text(), "Out at Sea")
            page.inspector.sc_name_edit.setText("Starlit Sea")
            page.inspector._on_scene_changed()
            br_seg = page.current_event().branches["br_sea"].segments[1]
            self.assertIsInstance(br_seg, SceneCut)
            self.assertEqual(br_seg.name, "Starlit Sea")

            page.beat_strip.stepSelected.emit(1, 0)
            self.assertEqual(page.inspector.active_mode, "dialogue")
            page.inspector.dlg_text_edit.setPlainText("Calm waves.")
            self.assertEqual(page.current_event().branches["br_sea"].segments[1].beats[0].anchor.text, "Calm waves.")
        finally:
            _cleanup_page(page)

    def test_inspector_canonical_preservation_and_branch_aftermath(self) -> None:
        from meetcute_core.story import (
            CameraAction,
            EndBehavior,
            EventAftermath,
            FadeAnchor,
            OutfitAction,
            PropAction,
            QuickReplyOption,
            RawCommand,
            StoryEffect,
            WaitMotionAnchor,
        )

        ev = StoryEvent(
            id="ev_canon",
            name="Canonical Inspector Audit",
            hearts=4,
            trigger_location="Town",
            trigger=EventTrigger(min_hearts=4),
            scenes=(
                SceneCut(
                    id="c0",
                    name="Town",
                    map_ref=MapRef(kind="vanilla", target_id="Town", season_override="fall"),
                    actors=(ActorPlacement(id="a1", actor_id="$npc", x=10, y=10),),
                    beats=(
                        Beat(
                            id="b_qr",
                            anchor=ChoiceAnchor(
                                mode="quick_reply",
                                prompt="Ready?",
                                quick_options=(
                                    QuickReplyOption(
                                        id="qo1",
                                        label="Yes!",
                                        beats=(
                                            Beat(
                                                id="qb1",
                                                cues=(
                                                    ActorFx(id="fx_keep", effect="emote", actor="Sam", emote_id=20, no_sound=True),
                                                    StoryEffect(id="ef_pts", mode="friendship", actor="$npc", amount=50),
                                                ),
                                                anchor=DialogueAnchor(actor="Sam", text="Awesome!"),
                                            ),
                                            Beat(
                                                id="qb2",
                                                anchor=DialogueAnchor(actor="$npc", text="Let's go!"),
                                            ),
                                        ),
                                    ),
                                ),
                            ),
                        ),
                        Beat(
                            id="b_wait",
                            cues=(
                                PropAction(id="pr1", mode="fx_preset", preset="lantern_glow", x=11.0, y=12.0, light_radius=5),
                                MoodAudioAction(id="ma_snd", mode="play_sound", track_or_cue="dwop"),
                                MoodAudioAction(id="ma_amb", mode="ambient", lighting_mode="custom", darkness=0.5, ambient_rgb=(120, 90, 60)),
                                ActorFx(id="afx_j", effect="jump", actor="$npc", velocity=9, duration_ms=19000),
                                OutfitAction(id="out1", actor="$npc", raw_suffix="Winter"),
                                CameraAction(id="cam1", mode="pan_to_tile", actor=None, x=14.0, y=12.0, pan_velocity=(2, 1)),
                                WalkAction(id="wk1", actor="$npc", waypoints=(Waypoint(11, 10),), speed=None, final_facing=None),
                            ),
                            anchor=WaitMotionAnchor(mode="actor", actor="$npc", target_tile=(5, 10)),
                        ),
                        Beat(
                            id="b_banner",
                            anchor=DialogueAnchor(style="banner", text="Grand Opening", banner_color=4),
                        ),
                        Beat(
                            id="b_raw",
                            anchor=RawCommand(id="rc1", commands=("cutscene AbigailGame",), csharp_oneoff=True),
                        ),
                        Beat(id="b_pause", anchor=PauseAnchor(duration_ms=31500)),
                        Beat(id="b_fade", anchor=FadeAnchor(direction="to_black")),
                    ),
                ),
            ),
            branches={
                "br1": ChoiceBranch(
                    id="br1",
                    name="Stay",
                    rejoin=False,
                    end_behavior=EndBehavior(kind="position", x=12, y=14),
                    aftermath=EventAftermath(mail_tomorrow=("branch_mail",)),
                )
            },
        )
        page = HeartEventsStudioPage()
        try:
            page.set_project(_sample_project_doc(events=[serialize_event(ev)]))
            # QuickReply preserves multi-beat sub-steps, non-$npc speaker, and non-friendship cues
            page._select_step(0, 0)
            page.inspector.quick_opt_label_edit.setText("Definitely!")
            page.inspector._on_quick_opt_edited()
            qo = page.current_event().scenes[0].beats[0].anchor.quick_options[0]
            self.assertEqual(qo.label, "Definitely!")
            self.assertEqual(len(qo.beats), 2)
            self.assertEqual(qo.beats[0].anchor.actor, "Sam")
            self.assertEqual(qo.beats[1].anchor.text, "Let's go!")
            self.assertTrue(any(isinstance(c, ActorFx) and c.id == "fx_keep" for c in qo.beats[0].cues))

            # WaitMotionAnchor target_tile round-trip + parallel actions section exists
            page._select_step(0, 1)
            self.assertTrue(page.inspector.wm_use_tile_check.isChecked())
            self.assertEqual((page.inspector.wm_x_spin.value(), page.inspector.wm_y_spin.value()), (5, 10))
            page.inspector.wm_x_spin.setValue(7)
            self.assertEqual(page.current_event().scenes[0].beats[1].anchor.target_tile, (7, 10))
            self.assertIsNotNone(page.inspector.wm_parallel)
            self.assertIsNotNone(page.inspector.fade_parallel)
            self.assertIsNotNone(page.inspector.choice_parallel)
            self.assertIsNotNone(page.inspector.raw_parallel)

            # PropAction calls load_prop_action & non-Cue object is ignored safely
            page._select_cue(0, 1, 0)
            self.assertFalse(page.inspector.prop_picker.loaded_action_card.isHidden())
            before_cues = len(page.current_event().scenes[0].beats[1].cues)
            page.inspector._on_prop_picker_action(Beat(id="bad_beat"))
            self.assertEqual(len(page.current_event().scenes[0].beats[1].cues), before_cues)

            # MoodAudioAction play_sound never leaks pulse_colors; ambient preserves ambient_rgb
            page._select_cue(0, 1, 1)
            page.inspector.ma_track_edit.setText("crystal")
            snd_cue = page.current_event().scenes[0].beats[1].cues[1]
            self.assertEqual(snd_cue.pulse_colors, ())
            page._select_cue(0, 1, 2)
            self.assertTrue(page.inspector.ma_use_rgb_check.isChecked())
            self.assertEqual(page.current_event().scenes[0].beats[1].cues[2].ambient_rgb, (120, 90, 60))

            # ActorFx velocity + wide duration_ms range, OutfitAction raw_suffix, Camera actor=None, Walk speed=None
            page._select_cue(0, 1, 3)
            self.assertEqual(page.inspector.afx_dur_spin.value(), 19000)
            self.assertEqual(page.inspector.afx_velocity_spin.value(), 9.0)
            page._select_cue(0, 1, 4)
            self.assertEqual(page.inspector.out_raw_suffix_edit.text(), "Winter")
            page._select_cue(0, 1, 5)
            page.inspector._on_camera_changed()
            cam_cue = page.current_event().scenes[0].beats[1].cues[5]
            self.assertIsNone(cam_cue.actor)
            self.assertEqual(cam_cue.pan_velocity, (2, 1))
            page._select_cue(0, 1, 6)
            page.inspector._on_walk_changed()
            wk_cue = page.current_event().scenes[0].beats[1].cues[6]
            self.assertIsNone(wk_cue.speed)
            self.assertIsNone(wk_cue.final_facing)

            # Banner dialogue, RawCommand csharp_oneoff, PauseAnchor 31500ms, Branch aftermath
            page._select_step(0, 2)
            self.assertEqual(page.inspector.dlg_style_combo.currentData(), "banner")
            page._select_step(0, 3)
            page.inspector._on_raw_applied(page.inspector.raw_editor.build_raw_command())
            self.assertTrue(page.current_event().scenes[0].beats[3].anchor.csharp_oneoff)
            page._select_step(0, 4)
            self.assertEqual(page.inspector.pause_ms_spin.value(), 31500)
            self.assertEqual(page.inspector.pause_ms_spin.minimum(), 1)
            self.assertEqual(page.inspector.pause_ms_spin.maximum(), 120000)

            page.inspector.inspect_branch_aftermath(page.current_event(), "br1")
            self.assertEqual(page.inspector.active_mode, "aftermath")
            self.assertEqual(page.inspector._aftermath_branch_id, "br1")
        finally:
            _cleanup_page(page)

    def test_studio_signals_starters_safe_assets_and_fixes(self) -> None:
        from meetcute.events.studio_page import (
            _build_starter_tmx_bytes,
            _safe_asset_slug,
            _sanitize_dialogue_str,
        )
        from meetcute_core.story import EventAftermath, StoryEffect
        from meetcute_core.story_compiler import FixAction

        outdoors_tmx = _build_starter_tmx_bytes(6, 4, is_outdoors=True).decode("utf-8")
        indoors_tmx = _build_starter_tmx_bytes(6, 4, is_outdoors=False).decode("utf-8")
        self.assertIn("176,176", outdoors_tmx)
        self.assertNotIn("1,1,1", outdoors_tmx)
        self.assertIn("607,607", indoors_tmx)
        self.assertEqual(_safe_asset_slug("../../etc/passwd"), "etc_passwd")
        self.assertEqual(_sanitize_dialogue_str('He said "hi" and "bye"'), "He said “hi” and “bye”")

        ev_cliff, pack_cliff = build_story_starter("cliffside_confession", hearts=10, project_root=None)
        self.assertTrue(pack_cliff.cutscene_maps[0].placeholder)
        self.assertIsNone(pack_cliff.cutscene_maps[0].tmx_ref)

        page = HeartEventsStudioPage()
        try:
            self.assertGreater(page.inspector.receivers("2pickEndTileRequested()"), 0)
            self.assertGreater(page.inspector.receivers("2jumpToBranchRequested()"), 0)
            self.assertGreater(page.inspector.receivers("2drawPoseRowRequested(int)"), 0)
            self.assertGreater(page.script_drawer.receivers("2stepLineClicked(int)"), 0)

            # convert_ambient_to_glow targets scene_index=1 (not always 0) and move_aftermath_to_branches keeps rejoin=True rewards
            ev_fix = StoryEvent(
                id="ev_fix_targets",
                name="Fix Targets",
                hearts=6,
                trigger_location="Town",
                trigger=EventTrigger(min_hearts=6),
                scenes=(
                    SceneCut(
                        id="c0",
                        name="Scene 0",
                        map_ref=MapRef(kind="vanilla", target_id="Town"),
                        ambient_mood=AmbientMood(lighting_mode="custom", tint_hex="#112233"),
                        beats=(Beat(id="b0", anchor=DialogueAnchor(actor="$npc", text="Zero")),),
                    ),
                    SceneCut(
                        id="c1",
                        name="Scene 1",
                        map_ref=MapRef(kind="vanilla", target_id="Beach"),
                        ambient_mood=AmbientMood(lighting_mode="custom", tint_hex="#445566"),
                        beats=(Beat(id="b1", anchor=DialogueAnchor(actor="$npc", text="One")),),
                    ),
                ),
                branches={
                    "br_rejoin": ChoiceBranch(id="br_rejoin", name="Rejoin", rejoin=True),
                    "br_end": ChoiceBranch(id="br_end", name="End", rejoin=False),
                },
                aftermath=EventAftermath(mail_tomorrow=("test_mail",)),
            )
            page.set_project(_sample_project_doc(events=[serialize_event(ev_fix)]))
            page.apply_fix_action(
                FixAction(
                    kind="convert_ambient_to_glow",
                    label="Convert",
                    params={"scene_index": 1},
                )
            )
            cur = page.current_event()
            self.assertEqual(cur.scenes[0].ambient_mood.lighting_mode, "custom")
            self.assertEqual(cur.scenes[1].ambient_mood.lighting_mode, "natural")
            self.assertTrue(any(isinstance(c, MoodAudioAction) and c.mode == "glow" for c in cur.scenes[1].beats[0].cues))

            page.apply_fix_action(FixAction(kind="move_aftermath_to_branches", label="Move"))
            cur = page.current_event()
            self.assertEqual(cur.aftermath.mail_tomorrow, ())
            self.assertEqual(cur.branches["br_rejoin"].aftermath.mail_tomorrow, ("test_mail",))
            self.assertEqual(cur.branches["br_end"].aftermath.mail_tomorrow, ("test_mail",))
        finally:
            _cleanup_page(page)

    def test_flush_pending_assets_on_save_and_offmap_spinbox_bounds(self) -> None:
        from meetcute_core.event_assets import PropAsset
        from meetcute_core.story import ActorMotion, CameraAction

        with tempfile.TemporaryDirectory() as tmp:
            proj_root = Path(tmp)
            proj_file = proj_root / "character.json"
            prop = PropAsset(id="prop_lantern", slug="lantern", name="Lantern", placeholder=True)
            clip = AnimationClip(
                id="clip_pose",
                name="Guitar Solo",
                target_actor="$npc",
                steps=(FrameStep(16, 1),),
                placeholder=True,
            )
            ev = StoryEvent(
                id="ev_offmap_flush",
                name="Offmap and Pending Flush",
                hearts=10,
                trigger_location="Mountain",
                trigger=EventTrigger(min_hearts=10),
                scenes=(
                    SceneCut(
                        id="c0",
                        name="Mountain",
                        map_ref=MapRef(kind="vanilla", target_id="Mountain"),
                        actors=(ActorPlacement(id="a1", actor_id="$npc", x=10, y=10),),
                        beats=(
                            Beat(
                                id="b0",
                                cues=(
                                    CameraAction(id="cam_off", mode="snap_tile", x=-6000.0, y=-4000.0),
                                    ActorMotion(id="mot_off", mode="warp", actor="$npc", x=-2000, y=-2000),
                                ),
                                anchor=DialogueAnchor(actor="$npc", text="Hidden stage setup."),
                            ),
                        ),
                    ),
                ),
            )
            doc = _sample_project_doc(
                events=[serialize_event(ev)],
                assets=EventAssetPack(clips=(clip,), props=(prop,)),
            )
            page = HeartEventsStudioPage()
            try:
                page.set_project(doc)

                # 1. Off-map camera & warp coordinates round-trip without clamping to -1000
                page._select_cue(0, 0, 0)
                self.assertEqual((page.inspector.cam_x_spin.value(), page.inspector.cam_y_spin.value()), (-6000.0, -4000.0))
                page.inspector._on_camera_changed()
                cam = page.current_event().scenes[0].beats[0].cues[0]
                self.assertEqual((cam.x, cam.y), (-6000.0, -4000.0))

                page._select_cue(0, 0, 1)
                self.assertEqual((page.inspector.mot_x_spin.value(), page.inspector.mot_y_spin.value()), (-2000, -2000))
                page.inspector._on_motion_changed()
                mot = page.current_event().scenes[0].beats[0].cues[1]
                self.assertEqual((mot.x, mot.y), (-2000, -2000))

                # 2. Unsaved project: painting placeholder prop and clip stages bytes and keeps placeholder=True
                with patch("meetcute.events.studio_page.PixelPainterDialog") as mock_painter:
                    inst = mock_painter.return_value
                    inst.exec.return_value = QDialog.DialogCode.Accepted
                    inst.result_png = b"\x89PNG\r\n\x1a\nPROP"
                    self.assertTrue(page._fix_placeholder_asset("prop", "prop_lantern"))
                    inst.result_png = b"\x89PNG\r\n\x1a\nCLIP"
                    self.assertTrue(page._fix_placeholder_asset("clip", "clip_pose"))

                self.assertTrue(page.event_assets().get_prop("prop_lantern").placeholder)
                self.assertTrue(page.event_assets().get_clip("clip_pose").placeholder)
                self.assertIn("event_assets/props/lantern.png", page._pending_asset_bytes)
                self.assertIn("event_assets/clips/guitar_solo.png", page._pending_asset_bytes)

                # 3. Transitioning project_file None -> saved path auto-flushes prop; clip stays staged until base sprite exists
                page.set_project(doc, project_file=proj_file)
                self.assertEqual((proj_root / "event_assets/props/lantern.png").read_bytes(), b"\x89PNG\r\n\x1a\nPROP")
                flushed_prop = page.event_assets().get_prop("prop_lantern")
                self.assertFalse(flushed_prop.placeholder)
                self.assertEqual(flushed_prop.texture_ref, "event_assets/props/lantern.png")
                self.assertTrue(page.event_assets().get_clip("clip_pose").placeholder)
                self.assertIn("event_assets/clips/guitar_solo.png", page._pending_asset_bytes)

                # 4. Once base sprite ref exists, save_into_project auto-flushes staged clip and any new staged bytes
                doc["artwork"]["sprite"] = "artwork/sprite.png"
                page._pending_asset_bytes["event_assets/props/extra.png"] = b"\x89PNG\r\n\x1a\nEXTRA"
                page.save_into_project(doc)
                self.assertEqual((proj_root / "artwork/sprite.png").read_bytes(), b"\x89PNG\r\n\x1a\nCLIP")
                self.assertEqual((proj_root / "event_assets/props/extra.png").read_bytes(), b"\x89PNG\r\n\x1a\nEXTRA")
                self.assertFalse(page.event_assets().get_clip("clip_pose").placeholder)
                self.assertEqual(page._pending_asset_bytes, {})
            finally:
                _cleanup_page(page)


class TestWave4AWiringAndPerfectionRegressions(unittest.TestCase):
    """Wave 4A regression suite covering B1, B3, B4, B5, B6, B8, H6/H8/H11, WorkspaceContext, Receipts, and Zero-Jank Refresh."""

    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_b1_branch_aftermath_dialog_and_step5_load_without_crash(self) -> None:
        ev = StoryEvent(
            id="ev_b1_branch",
            name="Moonlit Choice",
            hearts=6,
            trigger_location="Beach",
            trigger=EventTrigger(min_hearts=6),
            scenes=(
                SceneCut(
                    id="c0",
                    name="Beach",
                    map_ref=MapRef(kind="vanilla", target_id="Beach"),
                    actors=(ActorPlacement(id="a1", actor_id="$npc", x=10, y=10),),
                    beats=(
                        Beat(
                            id="b0",
                            anchor=ChoiceAnchor(
                                mode="branch",
                                prompt="Stay longer?",
                                branch_options=(
                                    BranchOption(id="o1", label="Stay", branch_id="br_stay"),
                                    BranchOption(id="o2", label="Leave", branch_id="br_leave"),
                                ),
                            ),
                        ),
                    ),
                ),
            ),
            branches={
                "br_stay": ChoiceBranch(
                    id="br_stay",
                    name="Stay together",
                    rejoin=False,
                    end_behavior=EndBehavior(kind="standard"),
                    aftermath=EventAftermath(),
                ),
                "br_leave": ChoiceBranch(
                    id="br_leave",
                    name="Head home",
                    rejoin=False,
                ),
            },
        )
        page = HeartEventsStudioPage()
        try:
            page.set_project(_sample_project_doc(events=[serialize_event(ev)]))
            page.set_current_step(2)

            # 1. Step 3 inline BranchAftermathDialog commits apply_to_branch cleanly without leaving Step 3!
            updated_br = ChoiceBranch(
                id="br_stay",
                name="Stay together",
                rejoin=False,
                end_behavior=EndBehavior(kind="warp_out"),
                aftermath=EventAftermath(friendship_deltas=(FriendshipDelta(actor="$npc", amount=125),)),
            )
            with patch("meetcute.events.studio_page.BranchAftermathDialog") as mock_dlg:
                inst = mock_dlg.return_value
                inst.exec.return_value = QDialog.DialogCode.Accepted
                inst.result_branch.return_value = updated_br
                page.dialogue_step.openBranchAftermathRequested.emit("br_stay", "Stay together")
            self.assertEqual(page.current_step(), 2)
            saved_br = page.current_event().branches["br_stay"]
            self.assertEqual(saved_br.end_behavior.kind, "warp_out")
            self.assertEqual(saved_br.aftermath.friendship_deltas[0].amount, 125)

            # 2. Real BranchAftermathDialog instantiation + Step 5 _select_branch_aftermath (fixed load_branch_aftermath signature!)
            from meetcute.events import BranchAftermathDialog

            real_dlg = BranchAftermathDialog(saved_br, event_id=ev.id, character=page._character, world=page._world, npc_name="Luna")
            try:
                real_dlg.panel.add_friendship_reward("$npc", 50)
                applied = real_dlg.result_branch()
                self.assertEqual(len(applied.aftermath.friendship_deltas), 2)
            finally:
                real_dlg.deleteLater()

            page._select_branch_aftermath("br_stay")
            self.assertEqual(page.current_step(), 4)
            self.assertEqual(page.watch_finish_step.active_tab(), "ending")
            self.assertTrue(page.aftermath_panel.is_branch_mode())
            self.assertFalse(page._branch_ending_bar.isHidden())
        finally:
            _cleanup_page(page)

    def test_b3_animation_studio_and_art_library_launch_and_placeholder_badge(self) -> None:
        clip_ph = AnimationClip(
            id="clip_ph",
            name="Goblet Toast",
            target_actor="$npc",
            steps=(FrameStep(16, 1),),
            placeholder=True,
            placeholder_description="Raise golden goblet slowly",
        )
        ev = StoryEvent(
            id="ev_b3",
            name="Parlor Toast",
            hearts=4,
            trigger_location="Town",
            trigger=EventTrigger(min_hearts=4),
            scenes=(
                SceneCut(
                    id="c0",
                    name="Town",
                    map_ref=MapRef(kind="vanilla", target_id="Town"),
                    actors=(ActorPlacement(id="a1", actor_id="$npc", x=10, y=10),),
                    beats=(Beat(id="b0", anchor=DialogueAnchor(actor="$npc", text="Cheers!$h")),),
                ),
            ),
        )
        page = HeartEventsStudioPage()
        try:
            page.set_project(_sample_project_doc(events=[serialize_event(ev)], assets=EventAssetPack(clips=(clip_ph,))))
            self.assertEqual(page.top_bar.placeholder_count(), 1)
            self.assertIn("1", page.top_bar.art_clips_btn.text())

            # 1. Top-bar and Step 4 Art & Clips buttons both launch EventArtLibraryDialog
            with patch("meetcute.events.studio_page.EventArtLibraryDialog") as mock_lib:
                mock_lib.return_value.exec.return_value = QDialog.DialogCode.Accepted
                page.top_bar.artClipsClicked.emit()
                page.action_poses_step.artClipsRequested.emit()
                self.assertEqual(mock_lib.call_count, 2)

            # 2. AnimationStudioDialog saves clip, applies SpriteAction to beat, and updates placeholder badge live!
            new_clip = AnimationClip(
                id="clip_ph",
                name="Goblet Toast",
                target_actor="$npc",
                steps=(FrameStep(16, 1), FrameStep(17, 2)),
                frame_ms=150,
                mode="loop",
                placeholder=False,
            )
            page.set_current_step(3)
            with patch("meetcute.events.studio_page.AnimationStudioDialog") as mock_studio:
                inst = mock_studio.return_value
                inst.exec.return_value = QDialog.DialogCode.Accepted
                inst.result_clip.return_value = new_clip
                inst.apply_requested.return_value = True
                inst.result_sprite_action.return_value = SpriteAction(
                    id="sp_applied",
                    mode="animate",
                    actor="$npc",
                    clip_id=new_clip.id,
                )
                page.inspector.openAnimationStudioRequested.emit("$npc")
            self.assertEqual(page.top_bar.placeholder_count(), 0)
            self.assertFalse(page.event_assets().get_clip("clip_ph").placeholder)
            cues = page.current_event().scenes[0].beats[0].cues
            self.assertTrue(any(isinstance(c, SpriteAction) and c.clip_id == "clip_ph" for c in cues))
        finally:
            _cleanup_page(page)

    def test_b4_prop_stamp_sync_and_zero_drag_cue_spam(self) -> None:
        from meetcute_core.story import InitialPropPlacement, PropAction

        ev = StoryEvent(
            id="ev_b4",
            name="Lantern Staging",
            hearts=4,
            trigger_location="Town",
            trigger=EventTrigger(min_hearts=4),
            scenes=(
                SceneCut(
                    id="c0",
                    name="Town",
                    map_ref=MapRef(kind="vanilla", target_id="Town"),
                    actors=(ActorPlacement(id="a1", actor_id="$npc", x=10, y=10),),
                    initial_props=(InitialPropPlacement(instance_id="init_lantern", lantern_radius=4, x=8.0, y=9.0),),
                    beats=(Beat(id="b0", anchor=DialogueAnchor(actor="$npc", text="Warm glow.")),),
                ),
            ),
        )
        page = HeartEventsStudioPage()
        try:
            page.set_project(_sample_project_doc(events=[serialize_event(ev)]))
            page.set_current_step(3)

            # 1. Prop stamp selection updates canvas stamp & activates contextual gold banner
            stamp = {"mode": "fx_preset", "preset": "lantern_glow", "light_radius": 5, "label": "Warm Lantern Glow"}
            page.inspector.propStampChanged.emit(stamp)
            self.assertEqual(page.canvas.active_prop_stamp()["preset"], "lantern_glow")
            self.assertEqual(page.canvas.active_tool, "prop")
            self.assertIn("Warm Lantern Glow", page.action_poses_step.active_tool_banner_text())

            # 2. Clicking map stamps the actual selected lantern_glow (never hardcoded sparkles!)
            page.canvas.propPlaced.emit(12.0, 14.0, dict(stamp))
            cues = page.current_event().scenes[0].beats[0].cues
            self.assertEqual(len(cues), 1)
            placed = cues[0]
            self.assertIsInstance(placed, PropAction)
            self.assertEqual(placed.preset, "lantern_glow")
            self.assertEqual((placed.x, placed.y), (12.0, 14.0))

            # 3. Dragging moved=True updates existing cue in-place (ZERO duplicate cues!)
            page.canvas.propPlaced.emit(15.0, 16.0, {"instance_id": placed.instance_id, "moved": True})
            cues_after = page.current_event().scenes[0].beats[0].cues
            self.assertEqual(len(cues_after), 1)
            self.assertEqual((cues_after[0].x, cues_after[0].y), (15.0, 16.0))

            # 4. Dragging an InitialPropPlacement updates it in-place (ZERO duplicate cues!)
            page.canvas.propPlaced.emit(11.0, 13.0, {"instance_id": "init_lantern", "moved": True})
            self.assertEqual(len(page.current_event().scenes[0].beats[0].cues), 1)
            init_p = page.current_event().scenes[0].initial_props[0]
            self.assertEqual((init_p.x, init_p.y), (11.0, 13.0))
        finally:
            _cleanup_page(page)

    def test_b5_complete_event_outfits_and_step4_outfit_selected(self) -> None:
        from meetcute_core.event_assets import EventOutfit
        from meetcute_core.story import OutfitAction

        with tempfile.TemporaryDirectory() as tmp:
            proj_root = Path(tmp)
            proj_file = proj_root / "character.json"
            ev = StoryEvent(
                id="ev_b5",
                name="Gala Entrance",
                hearts=8,
                trigger_location="Saloon",
                trigger=EventTrigger(min_hearts=8),
                scenes=(
                    SceneCut(
                        id="c0",
                        name="Saloon",
                        map_ref=MapRef(kind="vanilla", target_id="Saloon"),
                        actors=(ActorPlacement(id="a1", actor_id="$npc", x=10, y=10),),
                        beats=(
                            Beat(
                                id="b0",
                                cues=(SpriteAction(id="sp0", mode="pose", actor="$npc", frame=16),),
                                anchor=DialogueAnchor(actor="$npc", text="Like the coat?$h"),
                            ),
                        ),
                    ),
                ),
            )
            page = HeartEventsStudioPage()
            try:
                # Test unsaved staging of BOTH sprite and portrait bytes, then flushing on save!
                doc = _sample_project_doc(events=[serialize_event(ev)])
                page.set_project(doc)
                page.set_current_step(3)

                created_outfit = EventOutfit(
                    id="outfit_gala",
                    name="Starlit Gala Coat",
                    actor_id="$npc",
                    suffix="Gala",
                    sprite_ref="event_assets/outfits/outfit_gala.png",
                    portrait_ref="event_assets/outfits/outfit_gala_portrait.png",
                )
                with patch("meetcute.events.studio_page.CreateEventOutfitDialog") as mock_odlg:
                    inst = mock_odlg.return_value
                    inst.exec.return_value = QDialog.DialogCode.Accepted
                    inst.result_outfit.return_value = (created_outfit, b"\x89PNGSPRITE", b"\x89PNGPORTRAIT")
                    inst.apply_portrait_enabled.return_value = True
                    page.inspector.createOutfitRequested.emit("$npc")

                self.assertIn("event_assets/outfits/outfit_gala.png", page._pending_asset_bytes)
                self.assertIn("event_assets/outfits/outfit_gala_portrait.png", page._pending_asset_bytes)
                # OutfitAction was inserted right before SpriteAction!
                cues = page.current_event().scenes[0].beats[0].cues
                self.assertIsInstance(cues[0], OutfitAction)
                self.assertEqual(cues[0].outfit_id, "outfit_gala")
                self.assertTrue(cues[0].apply_portrait)

                # Flush staged sprite + portrait PNGs when project gains a file path
                page.set_project(doc, project_file=proj_file)
                self.assertEqual((proj_root / "event_assets/outfits/outfit_gala.png").read_bytes(), b"\x89PNGSPRITE")
                self.assertEqual((proj_root / "event_assets/outfits/outfit_gala_portrait.png").read_bytes(), b"\x89PNGPORTRAIT")
                flushed = page.event_assets().get_outfit("outfit_gala")
                self.assertFalse(flushed.placeholder)
                self.assertEqual(flushed.portrait_ref, "event_assets/outfits/outfit_gala_portrait.png")

                # Switching outfit via inspector.outfitSelected updates OutfitAction cleanly (or removes when empty)
                page.inspector.outfitSelected.emit("$npc", "")
                self.assertFalse(any(isinstance(c, OutfitAction) for c in page.current_event().scenes[0].beats[0].cues))
                page.inspector.outfitSelected.emit("$npc", "outfit_gala")
                cues2 = page.current_event().scenes[0].beats[0].cues
                self.assertTrue(any(isinstance(c, OutfitAction) and c.outfit_id == "outfit_gala" for c in cues2))
            finally:
                _cleanup_page(page)

    def test_b6_unified_step1_location_sync_and_b8_unsaved_cutscene_map_staging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj_root = Path(tmp)
            proj_file = proj_root / "character.json"
            ev = StoryEvent(
                id="ev_b6_b8",
                name="Location & Set",
                hearts=2,
                trigger_location="Town",
                trigger=EventTrigger(min_hearts=2),
                scenes=(
                    SceneCut(
                        id="c0",
                        name="Town",
                        map_ref=MapRef(kind="vanilla", target_id="Town"),
                        actors=(ActorPlacement(id="a1", actor_id="$npc", x=10, y=10),),
                        beats=(Beat(id="b0", anchor=DialogueAnchor(actor="$npc", text="Meet me here.")),),
                    ),
                ),
            )
            page = HeartEventsStudioPage()
            try:
                doc = _sample_project_doc(events=[serialize_event(ev)])
                page.set_project(doc)
                page.set_current_step(0)

                # 1. B6: Picking Beach as Scene 1 syncs ev.trigger_location automatically!
                beach_cut = replace(ev.scenes[0], name="Beach", map_ref=MapRef(kind="vanilla", target_id="Beach"))
                with patch("meetcute.events.studio_page.SceneCutDialog") as mock_sc:
                    inst = mock_sc.return_value
                    inst.exec.return_value = QDialog.DialogCode.Accepted
                    inst.created_cutscene_maps.return_value = []
                    inst.result_scene_cut.return_value = beach_cut
                    page.when_where_step.choosePlaceRequested.emit(0)

                self.assertEqual(page.current_event().scenes[0].map_ref.target_id, "Beach")
                self.assertEqual(page.current_event().trigger_location, "Beach")

                # 2. B8: Building a private CutsceneMap on an UNSAVED project stages BOTH .tmx and extra sheet bytes!
                cm = CutsceneMap(
                    id="cm_cliff",
                    slug="starlit_cliff",
                    name="Starlit Cliff",
                    is_outdoors=True,
                    width=20,
                    height=14,
                    seed_vanilla_map="Mountain",
                    tmx_ref="event_assets/maps/starlit_cliff/map.tmx",
                )
                with patch("meetcute.events.studio_page.SceneTileBuilderDialog") as mock_tb:
                    inst = mock_tb.return_value
                    inst.exec.return_value = QDialog.DialogCode.Accepted
                    inst.build_tmx_bytes.return_value = b"<map>TMXDATA</map>"
                    inst.build_cutscene_map.return_value = cm
                    inst.custom_tilesheet_files.return_value = {"custom_tiles.png": b"\x89PNGTILES"}
                    page.when_where_step.buildCutsceneSetRequested.emit()

                # Scene 1 switched to cutscene_map, trigger_location stayed valid Valley location ("Beach")!
                self.assertEqual(page.current_event().scenes[0].map_ref.kind, "cutscene_map")
                self.assertEqual(page.current_event().scenes[0].map_ref.target_id, "cm_cliff")
                self.assertEqual(page.current_event().trigger_location, "Beach")
                self.assertIn("event_assets/maps/starlit_cliff/map.tmx", page._pending_asset_bytes)
                self.assertIn("event_assets/maps/starlit_cliff/custom_tiles.png", page._pending_asset_bytes)

                # _effective_map_ref handles "cutscene_map" + seed_vanilla_map fallback when tmx_ref is None!
                eff = page._effective_map_ref(MapRef(kind="cutscene_map", target_id="cm_cliff"))
                self.assertEqual(eff.kind, "vanilla")
                self.assertEqual(eff.target_id, "Mountain")

                # Flushing on save writes BOTH .tmx and extra tilesheet to disk and clears placeholder!
                page.set_project(doc, project_file=proj_file)
                self.assertEqual((proj_root / "event_assets/maps/starlit_cliff/map.tmx").read_bytes(), b"<map>TMXDATA</map>")
                self.assertEqual((proj_root / "event_assets/maps/starlit_cliff/custom_tiles.png").read_bytes(), b"\x89PNGTILES")
                self.assertFalse(page.event_assets().get_cutscene_map("cm_cliff").placeholder)
            finally:
                _cleanup_page(page)

    def test_h6_h8_step2_props_step3_split_ask_ai_and_artwork_signals(self) -> None:
        from meetcute_core.story import InitialPropPlacement

        ev = StoryEvent(
            id="ev_ux_hooks",
            name="Hooks & Split",
            hearts=4,
            trigger_location="Town",
            trigger=EventTrigger(min_hearts=4),
            scenes=(
                SceneCut(
                    id="c0",
                    name="Town",
                    map_ref=MapRef(kind="vanilla", target_id="Town"),
                    actors=(ActorPlacement(id="a1", actor_id="$npc", x=10, y=10),),
                    beats=(
                        Beat(id="b0", anchor=DialogueAnchor(actor="$npc", text="First line.")),
                        Beat(id="b1", anchor=PauseAnchor(duration_ms=400)),
                        Beat(id="b2", anchor=DialogueAnchor(actor="$npc", text="Moved to scene 2.")),
                    ),
                ),
            ),
        )
        page = HeartEventsStudioPage()
        try:
            page.set_project(_sample_project_doc(events=[serialize_event(ev)]))

            # 1. Step 2 PropFxPickerDialog + removeStartingPropRequested
            page.set_current_step(1)
            with patch("meetcute.events.studio_page.PropFxPickerDialog") as mock_pdlg:
                inst = mock_pdlg.return_value
                inst.exec.return_value = QDialog.DialogCode.Accepted
                inst.created_prop_assets.return_value = []
                inst.created_temp_actors.return_value = []
                inst.result_initial_prop.return_value = InitialPropPlacement(instance_id="p_tea", item_id="614", x=11.0, y=10.0)
                inst.selected_action.return_value = None
                page.cast_stage_step.addStartingPropRequested.emit()
            self.assertEqual(len(page.current_event().scenes[0].initial_props), 1)
            page.cast_stage_step.removeStartingPropRequested.emit("p_tea")
            self.assertEqual(len(page.current_event().scenes[0].initial_props), 0)

            # 2. H8 VillagerPickerDialog (searchable, no temp: IDs)
            with patch("meetcute.events.studio_page.VillagerPickerDialog") as mock_vdlg:
                inst = mock_vdlg.return_value
                inst.exec.return_value = QDialog.DialogCode.Accepted
                inst.selected_actor_id.return_value = "Abigail"
                page.cast_stage_step.addVillagerRequested.emit()
            self.assertTrue(any(a.actor_id == "Abigail" for a in page.current_event().scenes[0].actors))

            # 3. Step 3 split_scene_after + editSilentStepRequested
            new_cut = SceneCut(id="c_new", name="Beach", map_ref=MapRef(kind="vanilla", target_id="Beach"))
            self.assertTrue(page.split_scene_after(0, 1, new_cut))
            self.assertEqual(len(page.current_event().scenes), 2)
            self.assertEqual(len(page.current_event().scenes[0].beats), 2)
            self.assertEqual([b.id for b in page.current_event().scenes[1].beats], ["b2"])

            page.set_current_step(2)
            page.dialogue_step.editSilentStepRequested.emit(0, 1)
            self.assertEqual(page.current_step(), 3)
            self.assertEqual((page._selected_cut, page._selected_beat), (0, 1))

            # 4. H6 Explicit Camera Pan + Gold Contextual Banner + Done resets cleanly
            page.inspector.pickCameraOnMapRequested.emit(True)
            self.assertEqual(page.canvas.active_tool, "camera")
            self.assertTrue(page.canvas.camera_pan_mode)
            self.assertIn("pan", page.action_poses_step.active_tool_banner_text().lower())
            page.action_poses_step.tool_banner_done_btn.click()
            self.assertEqual(page.canvas.active_tool, "select")
            self.assertFalse(page.canvas.camera_pan_mode)
            self.assertEqual(page.action_poses_step.active_tool_banner_text(), "")

            # 5. All in-step Ask AI hooks emit openDesignerRequested cleanly
            prompts: list[str] = []
            page.openDesignerRequested.connect(prompts.append)
            page.when_where_step.askAiNotesRequested.emit()
            page.dialogue_step.askAiDialogueRequested.emit()
            page.watch_finish_step.askAiFixRequested.emit()
            page.watch_finish_step.askAiEndingRequested.emit()
            self.assertEqual(len(prompts), 4)
            self.assertTrue(all(p.strip() for p in prompts))
        finally:
            _cleanup_page(page)

    def test_workspace_context_structured_receipts_and_zero_jank_external_refresh(self) -> None:
        from meetcute_core.event_assets import EventOutfit, PropAsset
        from meetcute_core.story import CameraAction
        from meetcute_designer.context import build_asset_anchor, build_story_anchor

        outfit_ph = EventOutfit(
            id="out_ph",
            name="Raincoat",
            actor_id="$npc",
            suffix="Raincoat",
            placeholder=True,
            placeholder_description="Yellow raincoat with wooden buttons",
        )
        prop_ph = PropAsset(
            id="prop_ph",
            slug="umbrella",
            name="Umbrella",
            placeholder=True,
            placeholder_description="Clear umbrella with droplets",
        )
        ev = StoryEvent(
            id="ev_ctx",
            name="Rainy Walk",
            hearts=4,
            trigger_location="Beach",
            trigger=EventTrigger(min_hearts=4),
            scenes=(
                SceneCut(
                    id="c0",
                    name="Beach Pier",
                    map_ref=MapRef(kind="vanilla", target_id="Beach"),
                    actors=(ActorPlacement(id="a1", actor_id="$npc", x=18, y=22),),
                    beats=(
                        Beat(
                            id="b_dlg",
                            cues=(CameraAction(id="cam_cue_1", mode="pan_to_tile", x=20.0, y=22.0),),
                            anchor=DialogueAnchor(actor="$npc", text="Watch the tide, @.$h"),
                        ),
                    ),
                ),
            ),
        )
        page = HeartEventsStudioPage()
        try:
            ctx_events: list[int] = []
            page.contextChanged.connect(lambda: ctx_events.append(1))

            # Empty gallery context
            page.set_project(_sample_project_doc())
            ctx_gal = page.workspace_context()
            self.assertEqual(ctx_gal.section, "story")
            self.assertEqual(ctx_gal.view_mode, "gallery")
            self.assertIsNone(ctx_gal.event_id)

            # Loaded studio context
            doc = _sample_project_doc(
                events=[serialize_event(ev)],
                assets=EventAssetPack(outfits=(outfit_ph,), props=(prop_ph,)),
            )
            page.set_project(doc)
            page.set_current_step(3)
            page._select_cue(0, 0, 0)
            ctx = page.workspace_context()
            self.assertEqual(ctx.view_mode, "studio")
            self.assertEqual(ctx.event_id, "ev_ctx")
            self.assertEqual(ctx.current_step, 4)
            self.assertEqual(ctx.current_step_label, "Action & animation")
            self.assertEqual(ctx.cut_map_id, "vanilla:Beach")
            self.assertEqual(ctx.selected_beat_id, "b_dlg")
            self.assertEqual(ctx.selected_cue_id, "cam_cue_1")
            self.assertEqual(len(ctx.placeholders), 2)
            self.assertGreater(len(ctx_events), 0)

            # Structured receipt routing: direct_event_beat (step:4) ALWAYS opens Step 4 + exact cue even on dialogue beat!
            page.set_current_step(0)
            anchor4 = build_story_anchor("ev_ctx", step=4, cut_index=0, beat_id="b_dlg", cue_id="cam_cue_1")
            self.assertTrue(page.focus_receipt(anchor4))
            self.assertEqual(page.current_step(), 3)
            self.assertEqual(page._selected_cue, 0)
            self.assertEqual(page.inspector.active_mode, "camera")
            self.assertEqual(page.dialogue_step.highlighted_beat_id(), "b_dlg")
            self.assertEqual(page.storyboard._highlighted_beat_id, "b_dlg")

            # Step 5 tab anchor routing (:tab:test & :tab:ending)
            self.assertTrue(page.focus_receipt(build_story_anchor("ev_ctx", step=5, watch_tab="test")))
            self.assertEqual(page.current_step(), 4)
            self.assertEqual(page.watch_finish_step.active_tab(), "test")
            self.assertEqual(page.workspace_context().watch_tab, "test")

            # Asset anchors: asset -> library, asset-fix -> CreateEventOutfitDialog with brief, asset-gen -> signal when enabled
            with patch("meetcute.events.studio_page.EventArtLibraryDialog") as mock_lib:
                mock_lib.return_value.exec.return_value = QDialog.DialogCode.Accepted
                self.assertTrue(page.focus_receipt(build_asset_anchor("asset", "outfit", "out_ph", event_id="ev_ctx")))
                self.assertEqual(mock_lib.call_count, 1)

            with patch("meetcute.events.studio_page.CreateEventOutfitDialog") as mock_odlg:
                mock_odlg.return_value.exec.return_value = QDialog.DialogCode.Rejected
                self.assertTrue(page.focus_receipt(build_asset_anchor("asset-fix", "outfit", "out_ph")))
                self.assertEqual(mock_odlg.call_args.kwargs["art_brief"], "Yellow raincoat with wooden buttons")

            gen_reqs: list[tuple[str, str, str]] = []
            page.generateEventArtworkRequested.connect(lambda k, aid, desc: gen_reqs.append((k, aid, desc)))
            page.set_artwork_enabled(True)
            self.assertTrue(page.focus_receipt(build_asset_anchor("asset-gen", "prop", "prop_ph")))
            self.assertEqual(gen_reqs, [("prop", "prop_ph", "Clear umbrella with droplets")])

            # Zero-jank refresh_from_external_edit: preserves step, beat_id (even after earlier beat inserted!), cue_id, and skips map reload + fit_to_frame!
            page.set_current_step(3)
            page._select_cue(0, 0, 0)
            # Simulate active map already cached on canvas
            page._loaded_map_key = page._map_cache_key(ev.scenes[0].map_ref, ev)

            ev_updated = replace(
                ev,
                scenes=(
                    replace(
                        ev.scenes[0],
                        beats=(
                            Beat(id="b_inserted_before", anchor=DialogueAnchor(actor="$npc", text="Wait a second!")),
                            ev.scenes[0].beats[0],
                        ),
                    ),
                ),
            )
            doc_updated = _sample_project_doc(
                events=[serialize_event(ev_updated)],
                assets=EventAssetPack(outfits=(outfit_ph,), props=(prop_ph,)),
            )
            with (
                patch.object(page.canvas, "load_map_async") as mock_load_map,
                patch.object(page.canvas, "fit_to_frame") as mock_fit,
            ):
                page.refresh_from_external_edit(
                    doc_updated,
                    receipt={"event_id": "ev_ctx", "beat_id": "b_inserted_before"},
                )
            self.assertEqual(mock_load_map.call_count, 0)
            self.assertEqual(mock_fit.call_count, 0)
            self.assertEqual(page.current_step(), 3)
            self.assertEqual(page._selected_beat, 1)  # followed b_dlg by beat_id!
            self.assertEqual(page._selected_cue, 0)   # preserved cam_cue_1 by cue_id!
            self.assertEqual(page.dialogue_step.highlighted_beat_id(), "b_inserted_before")
            self.assertEqual(page.storyboard._highlighted_beat_id, "b_inserted_before")
        finally:
            _cleanup_page(page)

    def test_mid_branch_scene_cut_and_quick_reply_sub_beat_cue_receipt_routing(self) -> None:
        from meetcute_core.story import QuickReplyOption
        from meetcute_designer.context import build_story_anchor

        sub_cue_a = ActorFx(id="cue_sub_a", actor="$npc", effect="emote", emote_id=20)
        sub_cue_b = ActorFx(id="cue_sub_b", actor="$npc", effect="emote", emote_id=32)
        ev = StoryEvent(
            id="ev_branch_sub",
            name="Pier Shelter & Reply",
            hearts=4,
            trigger_location="Beach",
            trigger=EventTrigger(min_hearts=4),
            scenes=(
                SceneCut(
                    id="cut_main_0",
                    name="Rainy Pier",
                    map_ref=MapRef(kind="vanilla", target_id="Beach"),
                    actors=(ActorPlacement(id="a1", actor_id="$npc", x=18, y=22),),
                    beats=(
                        Beat(
                            id="b_quick",
                            anchor=ChoiceAnchor(
                                mode="quick_reply",
                                prompt="Ready for the rain?",
                                quick_options=(
                                    QuickReplyOption(
                                        id="q_warm",
                                        label="Always.",
                                        beats=(Beat(id="sb_w0", anchor=DialogueAnchor(actor="$npc", text="Good!$h")),),
                                    ),
                                    QuickReplyOption(
                                        id="q_tease",
                                        label="Only with coffee.",
                                        beats=(
                                            Beat(id="sb_t0", anchor=DialogueAnchor(actor="$npc", text="Hah, fair.")),
                                            Beat(
                                                id="sb_t1",
                                                cues=(sub_cue_a, sub_cue_b),
                                                anchor=DialogueAnchor(actor="$npc", text="Wait till you see this!$h"),
                                            ),
                                        ),
                                    ),
                                ),
                            ),
                        ),
                    ),
                ),
            ),
            branches={
                "br_stay": ChoiceBranch(
                    id="br_stay",
                    name="Stay in the rain",
                    segments=(
                        Beat(id="b_br_0", anchor=DialogueAnchor(actor="$npc", text="Let's head inside.")),
                        SceneCut(
                            id="cut_br_shelter",
                            name="Pier Shelter",
                            map_ref=MapRef(kind="vanilla", target_id="Saloon"),
                            actors=(ActorPlacement(id="ab1", actor_id="$npc", x=10, y=14),),
                            beats=(Beat(id="b_br_cut_0", anchor=DialogueAnchor(actor="$npc", text="Warm in here.")),),
                        ),
                    ),
                ),
            },
        )
        page = HeartEventsStudioPage()
        try:
            page.set_project(_sample_project_doc(events=[serialize_event(ev)]))

            # AI-M1: Mid-branch SceneCut receipt (scene:0:branch:br_stay) maps to segments[1] ("Pier Shelter"), NOT segments[0] (Beat)!
            br_anchor_step2 = build_story_anchor("ev_branch_sub", step=2, cut_index=0, branch_id="br_stay")
            self.assertTrue(page.focus_receipt(br_anchor_step2))
            self.assertEqual(page.current_step(), 1)
            self.assertEqual(page._branch_stack, [("br_stay", "Stay in the rain")])
            self.assertEqual(page._selected_cut, 1)
            resolved = page._resolve_scene_at(page.current_event(), page._selected_cut)
            self.assertIsNotNone(resolved)
            assert resolved is not None
            self.assertEqual(resolved.name, "Pier Shelter")
            self.assertEqual(page._active_scene_cut().name, "Pier Shelter")
            self.assertIsNotNone(page.cast_stage_step._scene)
            self.assertEqual(page.cast_stage_step._scene.name, "Pier Shelter")
            self.assertEqual(page.workspace_context().cut_map_id, "vanilla:Saloon")

            # Also resolves cleanly on Step 4!
            br_anchor_step4 = build_story_anchor("ev_branch_sub", step=4, cut_index=0, branch_id="br_stay")
            self.assertTrue(page.focus_receipt(br_anchor_step4))
            self.assertEqual(page.current_step(), 3)
            self.assertEqual(page._selected_cut, 1)
            self.assertEqual(page._resolve_scene_at(page.current_event(), page._selected_cut).name, "Pier Shelter")

            # AI-L1 part B: Quick-reply sub-beat + cue receipt selects exact opt_idx=1, sub_idx=1, and cue_idx=1 inside sub_beat.cues!
            sub_anchor = build_story_anchor(
                "ev_branch_sub",
                step=4,
                cut_index=0,
                beat_id="b_quick",
                quick_option_id="q_tease",
                sub_beat_id="sb_t1",
                cue_id="cue_sub_b",
            )
            self.assertTrue(page.focus_receipt(sub_anchor))
            self.assertEqual(page.current_step(), 3)
            self.assertEqual(page._selected_cue, 1)
            self.assertEqual(page.inspector._active_quick_opt_idx, 1)
            self.assertEqual(page.inspector._active_quick_sub_idx, 1)
            self.assertEqual(page.workspace_context().selected_cue_id, "cue_sub_b")
        finally:
            _cleanup_page(page)

    def test_from_history_diff_gated_artwork_and_v_b4_step4_prop_and_step3_jump_wiring(self) -> None:
        from meetcute_core.event_assets import PropAsset
        from meetcute_core.story import CameraAction

        ev = StoryEvent(
            id="ev_wire",
            name="Wiring Check",
            hearts=4,
            status="draft",
            trigger_location="Beach",
            trigger=EventTrigger(min_hearts=4),
            scenes=(
                SceneCut(
                    id="c0",
                    name="Beach",
                    map_ref=MapRef(kind="vanilla", target_id="Beach"),
                    actors=(ActorPlacement(id="a1", actor_id="$npc", x=18, y=22),),
                    beats=(
                        Beat(
                            id="b0",
                            cues=(CameraAction(id="cam_0", mode="pan_to_tile", x=19.0, y=22.0),),
                            anchor=DialogueAnchor(actor="$npc", text="First line."),
                        ),
                        Beat(
                            id="b1",
                            anchor=DialogueAnchor(actor="$npc", text="Second line."),
                        ),
                    ),
                ),
            ),
        )
        page = HeartEventsStudioPage()
        try:
            doc = _sample_project_doc(events=[serialize_event(ev)])
            page.set_project(doc)

            # V-B4: Entering Step 4 on a Dialogue beat NEVER arms tool="prop" unsolicited!
            page.set_current_step(3)
            self.assertEqual(page.canvas.active_tool, "select")
            self.assertEqual(page.action_poses_step.active_tool_banner_text(), "")

            # Programmatic propStampChanged while NOT on Step 4 must NOT arm prop tool!
            page.set_current_step(1)
            page._on_inspector_prop_stamp_changed({"kind": "vanilla_prop", "item_id": "395"})
            self.assertEqual(page.canvas.active_tool, "select")

            # Returning to Step 4 stays on "select"; syncing guard prevents programmatic arming!
            page.set_current_step(3)
            self.assertEqual(page.canvas.active_tool, "select")
            page._syncing = True
            try:
                page._on_inspector_prop_stamp_changed({"kind": "vanilla_prop", "item_id": "395"})
                self.assertEqual(page.canvas.active_tool, "select")
            finally:
                page._syncing = False

            # Explicit user prop/FX choice on Step 4 DOES arm tool="prop"
            page.inspector.propStampChanged.emit({"kind": "vanilla_prop", "item_id": "395", "label": "Coffee"})
            self.assertEqual(page.canvas.active_tool, "prop")
            page.canvas.set_tool("select")

            # V-B4: Edit dialogue in Step 3 signal/handler jumps cleanly to Step 3 keeping active beat selected!
            page._select_step(0, 1)
            self.assertEqual((page.current_step(), page._selected_beat), (3, 1))
            if hasattr(page.step_inspector, "editDialogueInStep3Requested"):
                page.step_inspector.editDialogueInStep3Requested.emit()
            else:
                page._on_edit_dialogue_in_step3_requested()
            self.assertEqual(page.current_step(), 2)
            self.assertEqual((page._selected_cut, page._selected_beat), (0, 1))

            # Step 5 footer CTA stays synced live with WatchFinishStep publish toggle
            page.set_current_step(4)
            self.assertEqual(page.next_step_btn.text(), "Include in mod")
            page.watch_finish_step.statusToggled.emit("ready")
            self.assertEqual(page.current_event().status, "ready")
            self.assertEqual(page.next_step_btn.text(), "Export && install to Mods")
            page.watch_finish_step.statusToggled.emit("draft")
            self.assertEqual(page.current_event().status, "draft")
            self.assertEqual(page.next_step_btn.text(), "Include in mod")

            # AI-L2: set_project(..., from_history=True) delegates to refresh_from_external_edit,
            # preserves _selected_cue, skips load_map_async/fit_to_frame, and diff-gates _load_studio_artwork!
            page.set_current_step(3)
            page._select_cue(0, 0, 0)
            page._loaded_map_key = page._map_cache_key(ev.scenes[0].map_ref, ev)

            ev_text_only = replace(
                ev,
                scenes=(
                    replace(
                        ev.scenes[0],
                        beats=(
                            replace(ev.scenes[0].beats[0], anchor=DialogueAnchor(actor="$npc", text="Polished line.")),
                            ev.scenes[0].beats[1],
                        ),
                    ),
                ),
            )
            doc_text_only = _sample_project_doc(events=[serialize_event(ev_text_only)])
            with (
                patch.object(page, "_load_studio_artwork", wraps=page._load_studio_artwork) as spy_art,
                patch.object(page.canvas, "load_map_async") as spy_map,
                patch.object(page.canvas, "fit_to_frame") as spy_fit,
            ):
                page.set_project(doc_text_only, from_history=True)
            self.assertEqual(spy_art.call_count, 0)
            self.assertEqual(spy_map.call_count, 0)
            self.assertEqual(spy_fit.call_count, 0)
            self.assertEqual(page.current_step(), 3)
            self.assertEqual(page._selected_cue, 0)

            # Adding an EventAssetPack prop ref changes _artwork_signature() -> triggers _load_studio_artwork()!
            doc_new_asset = _sample_project_doc(
                events=[serialize_event(ev_text_only)],
                assets=EventAssetPack(
                    props=(PropAsset(id="prop_new", slug="mug", name="Mug", texture_ref="event_assets/props/mug.png"),),
                ),
            )
            with patch.object(page, "_load_studio_artwork", wraps=page._load_studio_artwork) as spy_art2:
                page.refresh_from_external_edit(doc_new_asset)
            self.assertEqual(spy_art2.call_count, 1)
        finally:
            _cleanup_page(page)


if __name__ == "__main__":
    unittest.main()
