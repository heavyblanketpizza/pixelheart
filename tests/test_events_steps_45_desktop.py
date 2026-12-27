"""Headless Qt desktop tests for Step 4 (ActionPosesStep), Step 5 (WatchFinishStep),
and BeatStrip / StepInspector polish with real apply_theme geometry & lossless canonical round-trip."""
from __future__ import annotations

import os
import re
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QRect, Qt
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QWidget,
)

from meetcute.events.beat_strip import StoryboardStrip, _step_placeholders
from meetcute.events.smapi_bridge import SmapiTestCard
from meetcute.events.step_action_poses import ActionPosesStep
from meetcute.events.step_inspector import StepInspector
from meetcute.events.step_watch_finish import WatchFinishStep
from meetcute.stage_canvas import StageCanvas
from meetcute.theme import apply_theme
from meetcute_core.event_assets import AnimationClip, EventAssetPack, EventOutfit, PropAsset
from meetcute_core.projects import new_project
from meetcute_core.story import (
    ActorFx,
    ActorMotion,
    ActorPlacement,
    AmbientMood,
    Beat,
    CameraAction,
    ChoiceAnchor,
    DialogueAnchor,
    EndBehavior,
    EventAftermath,
    EventTrigger,
    FriendshipDelta,
    ItemGrant,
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
    WalkAction,
    Waypoint,
)
from meetcute_core.story_compiler import EventReadiness, FixAction, ReadinessIssue


_EMOJI_RE = re.compile(
    "["
    "\U0001F000-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0000FE0F"
    "\U0000200D"
    "\U0000231A-\U0000231B"
    "\U000023E9-\U000023F3"
    "\U000023F8-\U000023FA"
    "\U00002B50\U00002B55"
    "]"
)

_FORBIDDEN_JARGON_RE = re.compile(
    r"\b(?:SceneCut|PropAsset|TempActorSheet|CutsceneMap|changeLocation)\b"
)


_THEMED = False


def _app() -> QApplication:
    global _THEMED
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    if not _THEMED:
        apply_theme(app, content_root=None)
        _THEMED = True
    return app


def _pump(ms: int = 20) -> None:
    app = _app()
    for _ in range(3):
        app.processEvents()


def _sample_project() -> dict:
    doc = new_project()
    doc["character"]["name"] = "Abigail"
    doc["character"]["internal_name"] = "Abigail"
    doc["character"]["romanceable"] = True
    doc["character"]["life"] = {
        "dialogues": [
            {
                "id": "life-dlg-1",
                "name": "Remembering the rain",
                "enabled": True,
                "conditions": {"after_event_id": "ev-pier-4h"},
            }
        ],
        "routines": [],
        "spouse_dialogue": [],
    }
    return doc


def _sample_event() -> StoryEvent:
    return StoryEvent(
        id="ev-pier-4h",
        name="Rainy Pier Duet",
        game_event_slug="rainy_pier_duet",
        hearts=4,
        status="draft",
        trigger_location="Beach",
        trigger=EventTrigger(min_hearts=4, time_start=1700, time_end=2200, weathers=("rainy",)),
        scenes=(
            SceneCut(
                id="sc-1",
                name="Beach Pier",
                map_ref=MapRef(kind="vanilla", target_id="Beach", season_override="fall"),
                transition_in=SceneTransition(kind="black_reveal", fade_out_speed=0.015, fade_in_speed=0.012),
                music="rain",
                ambient_mood=AmbientMood(lighting_mode="natural"),
                actors=(
                    ActorPlacement(id="a1", actor_id="$npc", x=21, y=28, facing=1),
                    ActorPlacement(id="a2", actor_id="farmer", x=24, y=28, facing=3),
                ),
                beats=(
                    Beat(
                        id="b1",
                        anchor=DialogueAnchor(actor="$npc", text="Listen closely, @.$h"),
                    ),
                    Beat(
                        id="b2",
                        cues=(ActorFx(id="fx1", effect="emote", actor="$npc", emote_id=20),),
                        anchor=PauseAnchor(duration_ms=800),
                    ),
                ),
            ),
            SceneCut(
                id="sc-2",
                name="Cliff Overlook",
                map_ref=MapRef(kind="vanilla", target_id="Mountain"),
                actors=(
                    ActorPlacement(id="a3", actor_id="$npc", x=12, y=10, facing=2),
                    ActorPlacement(id="a4", actor_id="farmer", x=14, y=10, facing=0),
                ),
                beats=(
                    Beat(
                        id="b3",
                        anchor=DialogueAnchor(actor="$npc", text="The whole valley is glowing.$l"),
                    ),
                ),
            ),
        ),
        end_behavior=EndBehavior(kind="position", x=18, y=26, return_location="Mountain"),
        aftermath=EventAftermath(
            friendship_deltas=(FriendshipDelta(actor="$npc", amount=50),),
            mail_tomorrow=("pier_duet_note",),
        ),
    )


def _scan_visible_strings(root: QWidget) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for w in [root, *root.findChildren(QWidget)]:
        if isinstance(w, (QPlainTextEdit, QLineEdit)):
            continue
        for attr in ("text", "toolTip", "accessibleName"):
            fn = getattr(w, attr, None)
            if callable(fn):
                val = fn()
                if isinstance(val, str) and val:
                    found.append((f"{type(w).__name__}({w.objectName()}).{attr}", val))
    return found


def _assert_bar_children_fit(test: unittest.TestCase, bar: QWidget, *, label: str) -> None:
    """Assert every visible direct child button/widget inside a single-row bar stays inside bar bounds without overlapping."""
    bar_rect = QRect(0, 0, bar.width(), bar.height())
    rects: list[tuple[str, QRect]] = []
    for child in bar.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
        if not child.isVisible():
            continue
        r = child.geometry()
        test.assertGreater(r.width(), 0, f"{label}: child {child.objectName() or type(child).__name__} collapsed to 0px")
        test.assertLessEqual(
            r.right(),
            bar_rect.right() + 2,
            f"{label}: child {child.objectName() or type(child).__name__} overflows right ({r.right()} > {bar_rect.right()})",
        )
        test.assertGreaterEqual(r.left(), -1, f"{label}: child starts left of bar ({r.left()})")
        for prev_name, prev_r in rects:
            inter = r.intersected(prev_r)
            test.assertTrue(
                inter.isEmpty() or inter.width() <= 1 or inter.height() <= 1,
                f"{label}: {prev_name} {prev_r} overlaps {child.objectName() or type(child).__name__} {r}",
            )
        rects.append((child.objectName() or type(child).__name__, r))


class TestActionPosesStepDesktop(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_responsive_modes_and_clean_fit_at_740_and_1120(self) -> None:
        step = ActionPosesStep()
        canvas = StageCanvas(studio_mode=True)
        canvas.set_header_visible(False)
        step.stage_slot.addWidget(canvas)

        ev = _sample_event()
        assets = EventAssetPack()
        actor_names = {"$npc": "Abigail", "farmer": "Farmer"}
        step.storyboard.rebuild(
            ev,
            assets,
            actor_names=actor_names,
            selection_kind="step",
            selected_cut=0,
            selected_beat=0,
        )
        step.inspector.set_context(
            event=ev,
            assets=assets,
            actor_options=[("Abigail", "$npc"), ("Farmer", "farmer")],
        )
        step.inspector.inspect_step(ev.scenes[0].beats[0])
        step.set_scene_label("Scene 1 · Beach", [(0, "Scene 1 · Beach"), (1, "Scene 2 · Mountain")], current_index=0)
        step.set_cast([("$npc", "Abigail"), ("farmer", "Farmer")], "$npc", facing=1)
        step.set_playback_state(False, 0, 3, 1.0)

        # ZERO duplicate 4-mode toolbar above map, ZERO duplicate Pose or Scene-0 facing arrows below map!
        self.assertFalse(hasattr(step, "tool_buttons"))
        self.assertFalse(hasattr(step, "pose_btn"))
        self.assertFalse(hasattr(step, "facing_buttons"))
        self.assertTrue(step.tool_banner.isHidden())

        # Contextual gold active-tool banner appears ONLY when a stage tool is active
        step.set_active_tool_banner("Click walkable tiles to add stops", done_visible=True)
        _pump()
        self.assertFalse(step.tool_banner.isHidden())
        self.assertEqual(step.active_tool_banner_text(), "Click walkable tiles to add stops")
        step.set_active_tool_banner("")
        _pump()
        self.assertTrue(step.tool_banner.isHidden())

        # No After event footer in Step 4's storyboard!
        self.assertFalse(step.storyboard.show_aftermath_footer)
        self.assertIsNone(step.storyboard.findChild(QFrame, "aftermathSummaryCard"))

        # Storyboard footer uses moment-focused 3 buttons ONLY (+ Action moment | + Line | + Scene cut)
        self.assertEqual(set(step.storyboard.quick_buttons.keys()), {"action_moment", "dialogue", "switch_scene"})
        self.assertFalse(hasattr(step.storyboard, "more_btn"))

        # Storyboard cards strip raw Stardew syntax (@, $h, #$b#) cleanly!
        card_texts = [lbl.text() for lbl in step.storyboard.findChildren(QLabel)]
        for txt in card_texts:
            self.assertNotIn("@", txt)
            self.assertNotIn("$h", txt)
            self.assertNotIn("$l", txt)
            self.assertNotIn("#$b#", txt)

        # Wide (1068px / 1120px)
        step.resize(1068, 666)
        step.show()
        _pump()
        self.assertEqual(step.layout_mode(), "wide")
        self.assertTrue(step.stage_card.isVisible())
        self.assertTrue(step.storyboard.isVisible())
        self.assertTrue(step.inspector.isVisible())
        self.assertFalse(step.art_clips_btn.isVisible())  # Duplicate Art & Clips button removed from Step 4 footer (V-H6)
        # Step 4 Moment Summary Card hides raw legacy dialogue editor & puts 6-Tile Palette 100% above fold (V-B4)!
        self.assertTrue(step.inspector.dlg_moment_card.isVisible())
        self.assertFalse(step.inspector.dlg_legacy_host.isVisible())
        self.assertIn("Moment 1", step.inspector.dlg_moment_title.text())
        self.assertNotIn("@", step.inspector.dlg_moment_snippet.text())
        self.assertNotIn("$h", step.inspector.dlg_moment_snippet.text())
        pal_bot_wide = step.inspector.dlg_parallel.palette.mapTo(
            step.inspector, step.inspector.dlg_parallel.palette.rect().bottomLeft()
        ).y()
        self.assertLessEqual(pal_bot_wide, step.inspector.height())

        self.assertEqual(step.stage_header.height(), 34)
        self.assertEqual(step.stage_footer.height(), 36)
        _assert_bar_children_fit(self, step.stage_header, label="ActionPosesStep header @1068")
        _assert_bar_children_fit(self, step.stage_footer, label="ActionPosesStep footer @1068")

        # Medium (758px with AI dock open)
        step.resize(758, 666)
        _pump()
        self.assertEqual(step.layout_mode(), "medium")
        self.assertTrue(step.stage_card.isVisible())
        self.assertTrue(step.storyboard.isVisible())
        self.assertTrue(step.inspector.isVisible())
        pal_bot_med = step.inspector.dlg_parallel.palette.mapTo(
            step.inspector, step.inspector.dlg_parallel.palette.rect().bottomLeft()
        ).y()
        self.assertLessEqual(pal_bot_med, step.inspector.height())
        _assert_bar_children_fit(self, step.stage_header, label="ActionPosesStep header @758")
        _assert_bar_children_fit(self, step.stage_footer, label="ActionPosesStep footer @758")

        # Compact (636px) — 6-Tile Palette STILL fits 100% above fold when viewing Edit action tab!
        step.resize(636, 666)
        _pump()
        self.assertEqual(step.layout_mode(), "compact")
        self.assertTrue(step.compact_moments_btn.isChecked())
        step.compact_edit_btn.click()
        _pump()
        self.assertEqual(step.compact_bottom_stack.currentIndex(), 1)
        pal_bot_cmp = step.inspector.dlg_parallel.palette.mapTo(
            step.inspector, step.inspector.dlg_parallel.palette.rect().bottomLeft()
        ).y()
        self.assertLessEqual(pal_bot_cmp, step.inspector.height())

        # Single scene shows quiet label (no dropdown chrome); >1 scene shows dropdown switcher
        step.set_scene_label("Scene 1 · Beach", [(0, "Scene 1 · Beach")])
        _pump()
        self.assertTrue(step.scene_quiet_label.isVisible())
        self.assertFalse(step.scene_switch_btn.isVisible())

        step.set_scene_label("Scene 1 · Beach", [(0, "Scene 1 · Beach"), (1, "Scene 2 · Cliff")], current_index=0)
        _pump()
        self.assertFalse(step.scene_quiet_label.isVisible())
        self.assertTrue(step.scene_switch_btn.isVisible())

        # Zero raw OS emojis and zero leaked tech jargon
        for where, txt in _scan_visible_strings(step):
            self.assertEqual(_EMOJI_RE.findall(txt), [], f"Emoji found in {where}: {txt!r}")
            self.assertEqual(_FORBIDDEN_JARGON_RE.findall(txt), [], f"Jargon found in {where}: {txt!r}")

        step.close()
        step.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        _pump()

    def test_signals_contextual_banner_and_playback(self) -> None:
        step = ActionPosesStep()
        step.set_scene_label("Scene 1 · Beach", [(0, "Scene 1 · Beach"), (1, "Scene 2 · Mountain")], current_index=0)
        step.set_cast([("$npc", "Abigail"), ("farmer", "Farmer")], "$npc", facing=2)
        step.set_playback_state(False, 3, 12, 1.0)

        events_seen: list[tuple] = []
        step.toolSelected.connect(lambda t: events_seen.append(("tool", t)))
        step.toolBannerDoneRequested.connect(lambda: events_seen.append(("banner_done",)))
        step.artClipsRequested.connect(lambda: events_seen.append(("art_clips",)))
        step.sceneSwitchRequested.connect(lambda i: events_seen.append(("scene", i)))
        step.addSceneRequested.connect(lambda: events_seen.append(("add_scene",)))
        step.playToggled.connect(lambda: events_seen.append(("play",)))
        step.playFromHereRequested.connect(lambda: events_seen.append(("play_here",)))
        step.prevStepRequested.connect(lambda: events_seen.append(("prev",)))
        step.nextStepRequested.connect(lambda: events_seen.append(("next",)))
        step.speedSelected.connect(lambda s: events_seen.append(("speed", s)))
        step.cameraViewToggled.connect(lambda v: events_seen.append(("cam_view", v)))
        step.dialogueOverlayToggled.connect(lambda v: events_seen.append(("dlg_ov", v)))
        step.gridToggled.connect(lambda v: events_seen.append(("grid", v)))
        step.focusStageRequested.connect(lambda: events_seen.append(("focus",)))

        step.set_active_tool("walk")
        self.assertFalse(step.tool_banner.isHidden())
        self.assertTrue(step.inspector.is_walk_editing_active())
        self.assertEqual(step.inspector.edit_walk_stage_btn.text(), "Done editing on stage")
        step.tool_banner_done_btn.click()
        self.assertTrue(step.tool_banner.isHidden())
        self.assertFalse(step.inspector.is_walk_editing_active())
        self.assertEqual(step.inspector.edit_walk_stage_btn.text(), "Edit on stage")

        step.prev_btn.click()
        step.play_btn.click()
        step.next_btn.click()
        step.art_clips_btn.click()
        step.act_dialogue_overlay.trigger()
        step.act_walkable_tiles.trigger()
        step.act_expand_stage.trigger()
        step.act_camera_view.trigger()
        step._speed_actions[2.0].trigger()
        step.pb_menu.actions()[0].trigger()  # Play from here
        step.scene_menu.actions()[1].trigger()  # Scene 2
        step.scene_menu.actions()[-1].trigger()  # Add another scene

        self.assertIn(("banner_done",), events_seen)
        self.assertIn(("tool", "select"), events_seen)
        self.assertIn(("art_clips",), events_seen)
        self.assertIn(("prev",), events_seen)
        self.assertIn(("play",), events_seen)
        self.assertIn(("next",), events_seen)
        self.assertIn(("dlg_ov", True), events_seen)
        self.assertIn(("grid", True), events_seen)
        self.assertIn(("focus",), events_seen)
        self.assertIn(("cam_view", True), events_seen)
        self.assertIn(("speed", 2.0), events_seen)
        self.assertIn(("play_here",), events_seen)
        self.assertIn(("scene", 1), events_seen)
        self.assertIn(("add_scene",), events_seen)
        self.assertEqual(step.step_menu_btn.text(), "4 / 12 ▾")


class TestWatchFinishStepDesktop(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_cinema_aftermath_readiness_and_inline_smapi_at_740_and_1120(self) -> None:
        step = WatchFinishStep()
        canvas = StageCanvas(studio_mode=True)
        canvas.set_header_visible(False)
        canvas.set_dialogue_overlay_visible(True)
        step.stage_slot.addWidget(canvas)

        doc = _sample_project()
        ev = _sample_event()
        from dataclasses import replace as _dc_replace

        ev = _dc_replace(
            ev,
            aftermath=EventAftermath(
                friendship_deltas=(FriendshipDelta(actor="$npc", amount=50),),
                items=(ItemGrant(item_id="(O)395", count=1, quality=0, hold_above_head=True),),
                mail_tomorrow=("pier_duet_note",),
            ),
        )
        ready_state = EventReadiness(level="ready")
        step.load_event(
            ev,
            ready_state,
            mod_id="MeetCute.Abigail",
            event_game_id="MeetCute.Abigail_rainy_pier_duet",
            project_document=doc,
            project_file=None,
            game_root=None,
            life_rules=None,
        )
        step.set_playback_state(False, 0, 12, 1.0, False, branch_label=None)

        self.assertIsInstance(step.smapi_card, SmapiTestCard)
        self.assertEqual(
            step.smapi_card.hot_reload_commands(),
            ("patch reload MeetCute.Abigail", "debug ebi MeetCute.Abigail_rainy_pier_duet"),
        )
        self.assertFalse(step.branch_pill_host.isVisible())

        # SMAPI hot_reload_box uses NoWrap + ScrollBarAsNeeded horizontal + 66px height so scrollbar never overlaps line 2 (V-H3!)
        self.assertEqual(step.smapi_card.hot_reload_box.lineWrapMode(), QPlainTextEdit.LineWrapMode.NoWrap)
        self.assertEqual(
            step.smapi_card.hot_reload_box.horizontalScrollBarPolicy(),
            Qt.ScrollBarPolicy.ScrollBarAsNeeded,
        )
        self.assertEqual(step.smapi_card.hot_reload_box.height(), 66)

        # Wide (1120px)
        step.resize(1120, 760)
        step.show()
        _pump()
        self.assertEqual(step.transport_bar.height(), 40)
        self.assertEqual(step.play_start_btn.text(), "Play from start")
        self.assertEqual(step.step_label.text(), "Step 1 / 12")
        self.assertEqual(step.camera_view_btn.text(), "View through Stardew camera")
        self.assertEqual(step.active_tab(), "ending")
        self.assertGreaterEqual(step.aftermath_panel.end_kind_combo.width(), 100)
        self.assertGreaterEqual(step.camera_view_btn.width(), step.camera_view_btn.sizeHint().width() - 2)
        self.assertGreaterEqual(step.speed_btn.width(), step.speed_btn.sizeHint().width() - 2)
        _assert_bar_children_fit(self, step.transport_bar, label="WatchFinishStep transport @1120")

        # ONE unambiguous Publish State: Health check says "All checks passed" (NEVER "Ready"!)
        health_texts = [lbl.text() for lbl in step.readiness_card.findChildren(QLabel)]
        self.assertIn("All checks passed", health_texts)
        for t in health_texts:
            self.assertNotIn("Ready", t)
        self.assertTrue(step.draft_status_btn.isChecked())
        self.assertFalse(step.included_status_btn.isChecked())

        # Strictly ZERO primary green CTA buttons inside WatchFinishStep (studio footer is the 1 green CTA, V-H3!)
        primary_btns = [b for b in step.findChildren(QPushButton) if b.objectName() == "primary" and b.isVisible()]
        self.assertEqual(primary_btns, [])
        self.assertIsNone(step.primary_finish_btn)

        # Already-attached rewards display ABOVE add-reward inputs (V-M4)!
        self.assertTrue(step.aftermath_panel.rewards_list.isVisible())
        rew_top = step.aftermath_panel.rewards_list.mapTo(step.aftermath_panel, step.aftermath_panel.rewards_list.rect().topLeft()).y()
        add_top = step.aftermath_panel.friend_actor_combo.mapTo(step.aftermath_panel, step.aftermath_panel.friend_actor_combo.rect().topLeft()).y()
        self.assertLess(rew_top, add_top, "Attached rewards must appear above add-reward inputs")

        # AftermathPanel shows real NPC name ("Abigail", NEVER "$npc"), real item ("Coffee", NEVER "(O)395"),
        # and "Story world flag" (NEVER "addWorldState")!
        self.assertEqual(step.aftermath_panel.friend_actor_combo.currentText(), "Abigail")
        reward_rows = [
            step.aftermath_panel.rewards_list.item(i).text()
            for i in range(step.aftermath_panel.rewards_list.count())
        ]
        self.assertTrue(any("Abigail" in r for r in reward_rows))
        self.assertTrue(any("Coffee" in r for r in reward_rows))
        for r in reward_rows:
            self.assertNotIn("$npc", r)
            self.assertNotIn("(O)395", r)
        for where, txt in _scan_visible_strings(step.aftermath_panel):
            self.assertNotIn("$npc", txt, f"Raw $npc leak in {where}: {txt!r}")
            self.assertNotIn("(O)395", txt, f"Raw (O)395 leak in {where}: {txt!r}")
            self.assertNotIn("addWorldState", txt, f"Raw addWorldState leak in {where}: {txt!r}")

        # Enter a choice branch & switch to Playing
        step.set_playback_state(
            True,
            5,
            12,
            2.0,
            True,
            branch_label="Always.",
            branch_options=[(0, "Always."), (1, "We should head back soon.")],
        )
        _pump()
        self.assertEqual(step.play_start_btn.text(), "Pause")
        self.assertTrue(step.branch_pill_host.isVisible())
        self.assertIn("Always.", step.branch_pill_label.toolTip())
        _assert_bar_children_fit(self, step.branch_pill, label="WatchFinishStep branch pill @1120")

        # Load readiness issues with 1-click Fix buttons + quiet Ask AI to fix link
        fix1 = FixAction(kind="sanitize_dialogue", label="Clean dialogue punctuation")
        blocked = EventReadiness(
            level="blocked",
            issues=(
                ReadinessIssue(
                    level="error",
                    code="bad_slash",
                    field="scenes[0].beats[0]",
                    message="Dialogue text cannot contain raw forward slashes.",
                    fix_action=fix1,
                ),
            ),
        )
        step.set_readiness(blocked, status="draft")
        step.set_active_tab("test")
        _pump()
        self.assertEqual(len(step.fix_buttons()), 1)
        self.assertFalse(step.ask_ai_fix_btn.isHidden())

        # Both tabs fit cleanly above the fold at 636px, 758px, and 1068px with >= 250px tab height (V-H3)!
        for w in (636, 758, 1068):
            step.resize(w, 666)
            step.set_active_tab("ending")
            _pump()
            self.assertGreaterEqual(step.tab_stack.height(), 250, f"Step5@{w} Ending tab peephole: {step.tab_stack.height()}")
            self.assertLessEqual(
                step.aftermath_panel.rewards_list.mapTo(step, step.aftermath_panel.rewards_list.rect().bottomLeft()).y(),
                step.height(),
                f"Step5@{w} rewards list below fold",
            )
            step.set_active_tab("test")
            _pump()
            self.assertGreaterEqual(step.tab_stack.height(), 250, f"Step5@{w} Test tab peephole: {step.tab_stack.height()}")
            self.assertLessEqual(
                step.smapi_card.copy_hot_reload_btn.mapTo(step, step.smapi_card.copy_hot_reload_btn.rect().bottomLeft()).y(),
                step.height(),
                f"Step5@{w} Copy reload & play button below fold",
            )
            self.assertLessEqual(
                step.smapi_card.copy_natural_btn.mapTo(step, step.smapi_card.copy_natural_btn.rect().bottomLeft()).y(),
                step.height(),
                f"Step5@{w} Copy trigger test button below fold",
            )
            self.assertGreaterEqual(
                step.smapi_card.copy_hot_reload_btn.width() + 2,
                step.smapi_card.copy_hot_reload_btn.sizeHint().width(),
                f"Step5@{w} Copy reload & play button clipped",
            )
            self.assertGreaterEqual(
                step.smapi_card.copy_natural_btn.width() + 2,
                step.smapi_card.copy_natural_btn.sizeHint().width(),
                f"Step5@{w} Copy trigger test button clipped",
            )

        # Verify Medium (740px) has zero clipping or overlap in Cinema Transport & Branch Pill & Cards
        step.resize(740, 680)
        _pump()
        _assert_bar_children_fit(self, step.transport_bar, label="WatchFinishStep transport @740")
        _assert_bar_children_fit(self, step.branch_pill, label="WatchFinishStep branch pill @740")
        self.assertEqual(
            step.finish_scroll.horizontalScrollBarPolicy(),
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff,
        )
        self.assertLessEqual(
            step.finish_scroll.widget().width(),
            step.finish_scroll.viewport().width() + 2,
            "Finish column overflows viewport horizontally at 740px",
        )

        # Signals fire cleanly
        seen: list[tuple] = []
        step.playFromStartRequested.connect(lambda: seen.append(("play_start",)))
        step.playPauseRequested.connect(lambda: seen.append(("play_pause",)))
        step.prevStepRequested.connect(lambda: seen.append(("prev",)))
        step.nextStepRequested.connect(lambda: seen.append(("next",)))
        step.speedSelected.connect(lambda s: seen.append(("speed", s)))
        step.cameraViewToggled.connect(lambda v: seen.append(("cam", v)))
        step.rewindChoiceRequested.connect(lambda: seen.append(("rewind",)))
        step.switchBranchRequested.connect(lambda i: seen.append(("switch", i)))
        step.statusToggled.connect(lambda s: seen.append(("status", s)))
        step.fixRequested.connect(lambda fa: seen.append(("fix", fa.kind)))
        step.exportAndInstallRequested.connect(lambda: seen.append(("export",)))
        step.openModsFolderRequested.connect(lambda: seen.append(("mods",)))
        step.askAiFixRequested.connect(lambda: seen.append(("ask_ai_fix",)))
        step.askAiEndingRequested.connect(lambda: seen.append(("ask_ai_ending",)))

        step.play_start_btn.click()  # currently playing -> Pause
        step.set_playback_state(False, 0, 12, 1.0, False, branch_label="Always.", branch_options=[(0, "Always."), (1, "Back")])
        step.play_start_btn.click()  # stopped -> Play from start
        step.prev_btn.click()
        step.next_btn.click()
        step._speed_actions[0.5].trigger()
        step.camera_view_btn.click()
        step.rewind_choice_btn.click()
        step.switch_branch_menu.actions()[1].trigger()
        step.included_status_btn.click()
        step.ask_ai_fix_btn.click()
        step.aftermath_panel.ask_ai_ending_btn.click()
        step.fix_buttons()[0].click()
        step.smapi_card.export_install_btn.click()
        step.smapi_card.open_mods_btn.click()

        self.assertIn(("play_pause",), seen)
        self.assertIn(("play_start",), seen)
        self.assertIn(("prev",), seen)
        self.assertIn(("next",), seen)
        self.assertIn(("speed", 0.5), seen)
        self.assertIn(("cam", True), seen)
        self.assertIn(("rewind",), seen)
        self.assertIn(("switch", 1), seen)
        self.assertIn(("status", "ready"), seen)
        self.assertIn(("ask_ai_fix",), seen)
        self.assertIn(("ask_ai_ending",), seen)
        self.assertIn(("fix", "sanitize_dialogue"), seen)
        self.assertIn(("export",), seen)
        self.assertIn(("mods",), seen)

        # Zero raw OS emojis and zero leaked tech jargon
        for where, txt in _scan_visible_strings(step):
            self.assertEqual(_EMOJI_RE.findall(txt), [], f"Emoji found in {where}: {txt!r}")
            self.assertEqual(_FORBIDDEN_JARGON_RE.findall(txt), [], f"Jargon found in {where}: {txt!r}")

        step.close()
        step.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        _pump()


class TestBeatStripAndStepInspectorCanonicalPolish(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_beat_strip_show_aftermath_footer_toggle(self) -> None:
        ev = _sample_event()
        assets = EventAssetPack()
        strip_hidden = StoryboardStrip(show_aftermath_footer=False)
        strip_hidden.rebuild(ev, assets, actor_names={"$npc": "Abigail", "farmer": "Farmer"})
        self.assertIsNone(strip_hidden.findChild(QFrame, "aftermathSummaryCard"))

        strip_shown = StoryboardStrip(show_aftermath_footer=True)
        strip_shown.rebuild(ev, assets, actor_names={"$npc": "Abigail", "farmer": "Farmer"})
        self.assertIsNotNone(strip_shown.findChild(QFrame, "aftermathSummaryCard"))

        # V-M2: Scene header uses unified "Change place…" verb (not bare "Edit")
        scene_hdr = strip_hidden.findChild(QFrame, "sceneDividerCard")
        self.assertIsNotNone(scene_hdr)
        hdr_btns = [b.text() for b in scene_hdr.findChildren(QWidget) if hasattr(b, "text") and callable(b.text)]
        self.assertIn("Change place…", hdr_btns)

        # AI-L3 part A: _step_placeholders scans ChoiceAnchor.quick_options[*].beats[*].cues too!
        ph_clip = AnimationClip(id="clip_ph", name="Pier Flourish", target_actor="$npc", placeholder=True)
        ph_prop = PropAsset(id="prop_ph", slug="lantern", name="Pier Lantern", placeholder=True)
        ph_assets = EventAssetPack(clips=(ph_clip,), props=(ph_prop,))
        qr_step = Beat(
            id="b-qr-ph",
            anchor=ChoiceAnchor(
                mode="quick_reply",
                prompt="Toast?",
                quick_options=(
                    QuickReplyOption(
                        id="qo1",
                        label="Yes!",
                        beats=(
                            Beat(
                                id="qsb1",
                                cues=(
                                    SpriteAction(id="sp_ph", actor="$npc", mode="animate", clip_id="clip_ph"),
                                    PropAction(id="pr_ph", mode="spawn_prop", prop_asset_id="prop_ph", x=5, y=5),
                                ),
                                anchor=DialogueAnchor(text="Cheers!"),
                            ),
                        ),
                    ),
                ),
            ),
        )
        found_ph = _step_placeholders(qr_step, ph_assets)
        self.assertEqual({(k, aid) for k, aid, _ in found_ph}, {("clip", "clip_ph"), ("prop", "prop_ph")})

    def test_step_inspector_collapsed_advanced_drawers_and_lossless_canonical_round_trip(self) -> None:
        insp = StepInspector()
        ev = _sample_event()
        assets = EventAssetPack(
            outfits=(EventOutfit(id="out-eve", name="Evening", actor_id="$npc", suffix="Evening"),)
        )
        insp.set_context(
            event=ev,
            assets=assets,
            actor_options=[("Abigail", "$npc"), ("Farmer", "farmer"), ("Maru", "Maru")],
        )

        # 0. 6-Tile Visual Action Palette + Animation Studio + Create Outfit + Camera Snap/Pan Pick on map!
        self.assertEqual(
            set(insp.palette_buttons.keys()),
            {"walk", "sprite", "outfit", "prop", "camera", "mood_audio"},
        )
        palette_clicks: list[str] = []
        anim_studio_calls: list[str] = []
        create_outfit_calls: list[str] = []
        cam_pick_calls: list[bool] = []
        insp.addParallelActionRequested.connect(palette_clicks.append)
        insp.openAnimationStudioRequested.connect(anim_studio_calls.append)
        insp.createOutfitRequested.connect(create_outfit_calls.append)
        insp.pickCameraOnMapRequested.connect(cam_pick_calls.append)

        insp.palette_buttons["sprite"].click()
        insp.palette_buttons["outfit"].click()
        insp.palette_buttons["prop"].click()
        self.assertEqual(palette_clicks, ["sprite", "outfit", "prop"])

        insp.inspect_cue(Beat(id="b-sp", cues=(SpriteAction(id="sp1", actor="$npc", mode="pose", frame=16),)), 0)
        insp.open_anim_studio_btn.click()
        self.assertEqual(anim_studio_calls, ["$npc"])

        # 1. CameraAction: explicit Snap vs Pan toggle + Pick on map + off-map -6000..-4000 bounds + collapsed pan_velocity!
        cam_cue = CameraAction(
            id="cam-offmap",
            mode="pan_to_tile",
            x=-6000.0,
            y=-4000.0,
            duration_ms=2500,
            pan_velocity=(-2, 3),
            clamp=False,
            wait_until_done=True,
        )
        cam_beat = Beat(id="b-cam", cues=(cam_cue,))
        emitted_cues: list[object] = []
        insp.cueUpdated.connect(lambda _idx, c: emitted_cues.append(c))
        insp.inspect_cue(cam_beat, 0)
        self.assertTrue(insp.cam_pan_btn.isChecked())
        self.assertFalse(insp.cam_snap_btn.isChecked())
        insp.cam_pick_map_btn.click()
        self.assertEqual(cam_pick_calls, [True])
        self.assertFalse(insp.cam_advanced.is_expanded())
        self.assertEqual(insp.cam_x_spin.value(), -6000.0)
        self.assertEqual(insp.cam_y_spin.value(), -4000.0)
        self.assertEqual((insp.cam_vx_spin.value(), insp.cam_vy_spin.value()), (-2, 3))
        # Edit duration while Advanced stays collapsed -> pan_velocity & off-map coords preserved!
        insp.cam_dur_spin.setValue(3000)
        out_cam = emitted_cues[-1]
        self.assertIsInstance(out_cam, CameraAction)
        assert isinstance(out_cam, CameraAction)
        self.assertEqual((out_cam.x, out_cam.y), (-6000.0, -4000.0))
        self.assertEqual(out_cam.pan_velocity, (-2, 3))
        self.assertEqual(out_cam.duration_ms, 3000)

        # Toggle Snap camera -> switches mode cleanly without secret Shift+Click
        insp.cam_snap_btn.click()
        self.assertEqual(insp.cam_mode_combo.currentData(), "snap_tile")
        insp.cam_pick_map_btn.click()
        self.assertEqual(cam_pick_calls, [True, False])

        # 2. ActorMotion: -2000 off-map warp + facing=0 (Up) preserved losslessly
        warp_cue = ActorMotion(id="m-warp", mode="warp", actor="Maru", x=-2000, y=-2000, facing=None)
        insp.inspect_cue(Beat(id="b-warp", cues=(warp_cue,)), 0)
        self.assertEqual((insp.mot_x_spin.value(), insp.mot_y_spin.value()), (-2000, -2000))
        insp._on_motion_changed()
        out_warp = emitted_cues[-1]
        assert isinstance(out_warp, ActorMotion)
        self.assertEqual((out_warp.x, out_warp.y), (-2000, -2000))
        self.assertIsNone(out_warp.facing)

        face_up = ActorMotion(id="m-up", mode="face", actor="$npc", facing=0)
        insp.inspect_cue(Beat(id="b-up", cues=(face_up,)), 0)
        self.assertEqual(insp.mot_facing_combo.currentData(), 0)
        insp._on_motion_changed()
        out_up = emitted_cues[-1]
        assert isinstance(out_up, ActorMotion)
        self.assertEqual(out_up.facing, 0)

        # 3. OutfitAction: + Create Event Outfit button + collapsed raw_suffix preserved losslessly
        out_cue = OutfitAction(id="o1", actor="$npc", outfit_id=None, raw_suffix="Hospital")
        insp.inspect_cue(Beat(id="b-out", cues=(out_cue,)), 0)
        insp.create_outfit_btn.click()
        self.assertEqual(create_outfit_calls, ["$npc"])
        self.assertFalse(insp.out_advanced.is_expanded())
        self.assertEqual(insp.out_raw_suffix_edit.text(), "Hospital")
        insp.out_portrait_check.setChecked(False)
        out_o = emitted_cues[-1]
        assert isinstance(out_o, OutfitAction)
        self.assertEqual(out_o.raw_suffix, "Hospital")
        self.assertFalse(out_o.apply_portrait)

        # 4. DialogueAnchor banner: collapsed banner_color preserved losslessly
        emitted_steps: list[Beat] = []
        insp.stepUpdated.connect(emitted_steps.append)
        banner_beat = Beat(id="b-ban", anchor=DialogueAnchor(style="banner", actor="farmer", text="Festival!", banner_color=7))
        insp.inspect_step(banner_beat)
        self.assertFalse(insp.dlg_advanced.is_expanded())
        self.assertEqual(insp.dlg_banner_color_spin.value(), 7)
        insp.dlg_text_edit.setPlainText("Autumn Festival!")
        out_ban = emitted_steps[-1].anchor
        assert isinstance(out_ban, DialogueAnchor)
        self.assertEqual(out_ban.banner_color, 7)
        self.assertEqual(out_ban.text, "Autumn Festival!")

        # 5. SceneCut: collapsed season_override + fade_out_speed preserved losslessly
        emitted_scenes: list[SceneCut] = []
        insp.sceneUpdated.connect(emitted_scenes.append)
        insp.inspect_scene(ev.scenes[0], cut_index=0)
        self.assertFalse(insp.sc_advanced.is_expanded())
        self.assertEqual(insp.sc_season_combo.currentData(), "fall")
        self.assertAlmostEqual(insp.sc_fade_out_spin.value(), 0.015, places=3)
        insp.sc_name_edit.setText("Stormy Beach Pier")
        insp._on_scene_changed()
        out_sc = emitted_scenes[-1]
        self.assertEqual(out_sc.map_ref.season_override, "fall")
        self.assertAlmostEqual(out_sc.transition_in.fade_out_speed, 0.015, places=3)
        self.assertAlmostEqual(out_sc.transition_in.fade_in_speed, 0.012, places=3)

        # 6. Multi-beat QuickReply with non-friendship cue + non-$npc speaker preserved losslessly
        qr_beat = Beat(
            id="b-qr",
            anchor=ChoiceAnchor(
                mode="quick_reply",
                prompt="What do you say?",
                quick_options=(
                    QuickReplyOption(
                        id="qo1",
                        label="Play together",
                        beats=(
                            Beat(
                                id="qsb1",
                                cues=(
                                    ActorFx(id="qfx1", effect="jump", actor="Maru"),
                                    StoryEffect(id="qfr1", mode="friendship", actor="$npc", amount=50),
                                ),
                                anchor=DialogueAnchor(style="speak", actor="Maru", text="Sounds great!"),
                            ),
                            Beat(
                                id="qsb2",
                                anchor=DialogueAnchor(style="speak", actor="$npc", text="Let's begin!$h"),
                            ),
                        ),
                    ),
                ),
            ),
        )
        insp.inspect_step(qr_beat)
        insp.quick_opt_reply_edit.setPlainText("Sounds awesome!")
        out_qr = emitted_steps[-1].anchor
        assert isinstance(out_qr, ChoiceAnchor)
        opt0 = out_qr.quick_options[0]
        self.assertEqual(len(opt0.beats), 2)
        self.assertEqual(opt0.beats[0].anchor.actor, "Maru")
        self.assertEqual(opt0.beats[0].anchor.text, "Sounds awesome!")
        self.assertEqual(opt0.beats[1].anchor.text, "Let's begin!$h")
        self.assertTrue(any(isinstance(c, ActorFx) and c.effect == "jump" for c in opt0.beats[0].cues))

        # 6b. AI-L1 part A: select_quick_reply_sub_beat targets exact sub-beat without resetting to 0!
        self.assertTrue(insp.select_quick_reply_sub_beat(0, 1))
        self.assertEqual(insp._active_quick_opt_idx, 0)
        self.assertEqual(insp._active_quick_sub_idx, 1)
        self.assertEqual(insp.quick_opt_reply_edit.toPlainText(), "Let's begin!$h")

        # 6c. V-B4 + V-H6: editDialogueInStep3Requested fires from Moment Summary Card & Walk uses human "Path stops" + secondary cedar button!
        step3_jumps: list[bool] = []
        insp.editDialogueInStep3Requested.connect(lambda: step3_jumps.append(True))
        insp.inspect_step(ev.scenes[0].beats[0])
        insp.edit_dialogue_step3_btn.click()
        self.assertEqual(step3_jumps, [True])

        walk_beat = Beat(id="b-w", anchor=WalkAction(id="w1", actor="$npc", waypoints=(Waypoint(x=10, y=10),)))
        insp.inspect_step(walk_beat)
        walk_labels = [lbl.text() for lbl in insp.findChildren(QLabel)]
        self.assertIn("Path stops", walk_labels)
        self.assertNotIn("Waypoints", walk_labels)
        self.assertEqual(insp.add_walk_stop_btn.text(), "+ Add stop")
        self.assertNotEqual(insp.edit_walk_stage_btn.objectName(), "primary")
        insp.set_walk_editing_active(True)
        self.assertEqual(insp.edit_walk_stage_btn.text(), "Done editing on stage")
        insp.set_walk_editing_active(False)
        self.assertEqual(insp.edit_walk_stage_btn.text(), "Edit on stage")

        # 7. MoodAudioAction: collapsed ambient_rgb + fade_speed preserved losslessly
        ma_cue = MoodAudioAction(
            id="ma1",
            mode="ambient",
            lighting_mode="custom",
            ambient_rgb=(120, 80, 40),
            speed=0.014,
        )
        insp.inspect_cue(Beat(id="b-ma", cues=(ma_cue,)), 0)
        self.assertFalse(insp.ma_advanced.is_expanded())
        self.assertEqual((insp.ma_r_spin.value(), insp.ma_g_spin.value(), insp.ma_b_spin.value()), (120, 80, 40))
        insp.ma_darkness_spin.setValue(0.35)
        out_ma = emitted_cues[-1]
        assert isinstance(out_ma, MoodAudioAction)
        self.assertEqual(out_ma.ambient_rgb, (120, 80, 40))
        self.assertAlmostEqual(out_ma.speed, 0.014, places=3)

        # Zero raw OS emojis anywhere in StepInspector
        for where, txt in _scan_visible_strings(insp):
            self.assertEqual(_EMOJI_RE.findall(txt), [], f"Emoji found in {where}: {txt!r}")


if __name__ == "__main__":
    unittest.main()
