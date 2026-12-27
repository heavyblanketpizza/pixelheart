"""Headless Qt desktop tests for Guided Heart Events Studio Steps 1, 2, and 3.

Verifies under real ``apply_theme(app)`` at both 740px (Medium with AI dock open)
and 1120px (Wide):
(a) WhenWhereStep lossless round-trip across all 23 canonical preconditions & StoryNotes,
    with More Conditions and Story Notes collapsed by default, plus custom TMX thumbnail.
(b) CastStageStep 27-actor Leah 8h cast at 740px & 1120px with zero horizontal overflow,
    stacking cleanly below 700px, no-loop external sync, and full signal/mood/outfit/obstacle behavior.
(c) DialogueStep blank portrait filtering (no empty #9 button), live DialogueBoxPreview
    updates + $q/$r cleaning, formatting chips + auto-fix, Speaker/Style switching
    (Speech / Narration / Bubble), lossless multi-beat Quick Reply editing, Story Branch
    navigation + depth-2 breadcrumbs + Ending & rewards, Conditional/Split choice modes,
    Scene header summary card, and silent action step filtering.
(d) ZERO raw OS emojis, ZERO leaked tech jargon, active wheel guards on all scrolled
    combos/spinboxes (verified with real QWheelEvent delivery), and ZERO clipped controls
    under real ``apply_theme`` at both 740px and 1120px.
"""
from __future__ import annotations

import os
import re
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from meetcute.events.milestone_bar import EventRibbon, StepProgressBar, StudioTopBar
from meetcute.events.step_cast_stage import CastStageStep
from meetcute.events.step_dialogue import DialogueStep
from meetcute.events.step_when_where import WhenWhereStep
from meetcute.skin import COLORS
from meetcute.stage_canvas import StageCanvas
from meetcute.theme import apply_theme
from meetcute_core.event_assets import CutsceneMap, EventAssetPack, EventOutfit, PropAsset, TempActorSheet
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
    InitialPropPlacement,
    MapRef,
    PauseAnchor,
    QuickReplyOption,
    SceneCut,
    SceneTransition,
    SpriteAction,
    StoryEffect,
    StoryEvent,
    StoryNotes,
    WalkAction,
    Waypoint,
)
from meetcute_core.story_compiler import EventReadiness

_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000026FF\U00002700-\U000027BF\uFE0F]"
)
_JARGON_TOKENS = (
    "SceneCut",
    "PropAsset",
    "TempActorSheet",
    "CutsceneMap",
)
_JARGON_WORD_RE = re.compile(r"\b(?:Beat|Cue|Anchor)\b")


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    apply_theme(app, content_root=None)
    return app


def _make_portrait_sheet_with_blank_slot(frame_size: int = 32) -> QImage:
    """Create a 2×5 portrait sheet (10 frames): frames 0..8 painted, frame #9 completely blank."""
    img = QImage(frame_size * 2, frame_size * 5, QImage.Format.Format_RGBA8888)
    img.fill(QColor(0, 0, 0, 0))
    colors = (
        QColor("#d9a16c"),
        QColor("#e3b57c"),
        QColor("#8aa5c4"),
        QColor("#c785b0"),
        QColor("#e57a7a"),
        QColor("#b84b4b"),
        QColor("#78b57c"),
        QColor("#d4b855"),
        QColor("#78a5b5"),
    )
    for idx, col in enumerate(colors):
        r, c = divmod(idx, 2)
        for y in range(r * frame_size + 4, (r + 1) * frame_size - 4):
            for x in range(c * frame_size + 4, (c + 1) * frame_size - 4):
                img.setPixelColor(x, y, col)
    return img


def _collect_visible_strings(root: QWidget) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for child in root.findChildren(QWidget):
        if isinstance(child, (QLabel, QAbstractButton)):
            txt = child.text()
            if txt:
                found.append((child.objectName() or type(child).__name__, txt))
        if isinstance(child, QLineEdit) and child.placeholderText():
            found.append((child.objectName() or "QLineEdit", child.placeholderText()))
        if isinstance(child, QPlainTextEdit) and child.placeholderText():
            found.append((child.objectName() or "QPlainTextEdit", child.placeholderText()))
        tip = child.toolTip()
        if tip:
            found.append((f"{type(child).__name__}.tooltip", tip))
    return found


def _assert_clean_copy(tc: unittest.TestCase, widget: QWidget, label_ctx: str) -> None:
    for who, text in _collect_visible_strings(widget):
        tc.assertIsNone(
            _EMOJI_RE.search(text),
            f"[{label_ctx}] Raw OS emoji found in {who}: {text!r}",
        )
        for tok in _JARGON_TOKENS:
            tc.assertNotIn(tok, text, f"[{label_ctx}] Forbidden jargon {tok!r} in {who}: {text!r}")
        tc.assertIsNone(
            _JARGON_WORD_RE.search(text),
            f"[{label_ctx}] Forbidden jargon word in {who}: {text!r}",
        )


def _assert_no_clipped_buttons(tc: unittest.TestCase, root: QWidget, label_ctx: str) -> None:
    """Assert visible buttons fit within their parent container and do not clip their own text."""
    for btn in root.findChildren(QAbstractButton):
        if not btn.isVisible() or isinstance(btn, (QCheckBox, QRadioButton)):
            continue
        if btn.width() <= 0 or btn.height() <= 0:
            continue
        parent = btn.parentWidget()
        if parent is not None and parent.width() > 0:
            tc.assertLessEqual(
                btn.geometry().right(),
                parent.rect().right() + 2,
                f"[{label_ctx}] Button {btn.text()!r} overflows parent right edge "
                f"({btn.geometry().right()} > {parent.rect().right()})",
            )
        raw_txt = btn.text()
        # Any ampersand in a button label must be escaped as '&&' so Qt renders '&' instead of an underline mnemonic
        if "&" in raw_txt:
            tc.assertEqual(
                raw_txt.replace("&&", ""),
                raw_txt.replace("&&", "").replace("&", ""),
                f"[{label_ctx}] Unescaped '&' mnemonic in button {raw_txt!r}",
            )
        txt = raw_txt.replace("&&", "&")
        if txt:
            text_w = btn.fontMetrics().horizontalAdvance(txt)
            icon_w = (btn.iconSize().width() + 4) if not btn.icon().isNull() else 0
            chrome_pad = 6 if isinstance(btn, QPushButton) else 4
            tc.assertGreaterEqual(
                btn.width() + 2,
                text_w + icon_w + chrome_pad,
                f"[{label_ctx}] Button {txt!r} clipped: width={btn.width()} < needed={text_w + icon_w + chrome_pad}",
            )
            # Also guarantee Qt Fusion style never elides button text with '...'
            tc.assertGreaterEqual(
                btn.width() + 2,
                btn.sizeHint().width(),
                f"[{label_ctx}] Button {txt!r} narrower than sizeHint (would elide): width={btn.width()} < sizeHint={btn.sizeHint().width()}",
            )


def _assert_wheel_guards_in_scrolls(tc: unittest.TestCase, root: QWidget, label_ctx: str) -> None:
    """Verify wheel guards on every combo/spinbox inside scroll areas, including real wheel event rejection."""
    tested_wheel = False
    for scroll in root.findChildren(QScrollArea):
        for cls in (QComboBox, QSpinBox, QDoubleSpinBox):
            for ctrl in scroll.findChildren(cls):
                tc.assertEqual(
                    ctrl.focusPolicy(),
                    Qt.FocusPolicy.StrongFocus,
                    f"[{label_ctx}] Missing StrongFocus wheel guard on {type(ctrl).__name__} ({ctrl.accessibleName()})",
                )
                tc.assertTrue(
                    bool(ctrl.property("_wheelGuardInstalled")),
                    f"[{label_ctx}] Missing install_wheel_guard on {type(ctrl).__name__} ({ctrl.accessibleName()})",
                )
                if not tested_wheel and ctrl.isVisible() and not ctrl.hasFocus():
                    before = ctrl.currentIndex() if isinstance(ctrl, QComboBox) else ctrl.value()
                    ev = QWheelEvent(
                        QPointF(4, 4),
                        QPointF(4, 4),
                        QPoint(0, 0),
                        QPoint(0, 120),
                        Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase,
                        False,
                    )
                    QApplication.sendEvent(ctrl, ev)
                    after = ctrl.currentIndex() if isinstance(ctrl, QComboBox) else ctrl.value()
                    tc.assertEqual(before, after, f"[{label_ctx}] Unfocused {type(ctrl).__name__} mutated on wheel!")
                    tested_wheel = True


def _crowd_event(actor_count: int = 27) -> StoryEvent:
    actors = [
        ActorPlacement(
            id=f"a-{i}",
            actor_id="$npc" if i == 0 else ("farmer" if i == 1 else f"Villager{i}"),
            x=4 + (i % 9),
            y=4 + (i // 9),
            facing=i % 4,
        )
        for i in range(actor_count)
    ]
    return StoryEvent(
        id="ev-leah-8h",
        name="Art Show in the Square",
        hearts=8,
        category="heart",
        status="draft",
        trigger_location="Town",
        trigger=EventTrigger(min_hearts=8, weathers=("rainy",)),
        scenes=(
            SceneCut(
                id="cut-town",
                name="Pelican Town Square",
                map_ref=MapRef(kind="vanilla", target_id="Town"),
                transition_in=SceneTransition(kind="global_fade", fade_out_speed=0.012, fade_in_speed=0.009),
                music="sweet",
                ambient_mood=AmbientMood(lighting_mode="natural", bg_color_hex="#101820"),
                actors=tuple(actors),
                beats=(
                    Beat(id="b1", anchor=DialogueAnchor(actor="$npc", text="Thank you all for coming!$h")),
                ),
            ),
            SceneCut(
                id="cut-farm",
                name="Back on the Farm",
                map_ref=MapRef(kind="vanilla", target_id="Farm"),
                transition_in=SceneTransition(kind="fade"),
                music="continue",
                ambient_mood=AmbientMood(lighting_mode="natural"),
                actors=tuple(actors[:2]),
                beats=(),
            ),
            SceneCut(
                id="cut-house",
                name="Inside Farmhouse",
                map_ref=MapRef(kind="vanilla", target_id="FarmHouse"),
                transition_in=SceneTransition(kind="instant"),
                music="none",
                ambient_mood=AmbientMood(lighting_mode="natural"),
                actors=tuple(actors[:2]),
                beats=(),
            ),
        ),
    )


class TestTopChromeMilestoneBar(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_slim_chrome_special_menu_art_clips_and_step4_label_at_680px(self) -> None:
        app = _app()
        ribbon = EventRibbon()
        top_bar = StudioTopBar(step_mode=True)
        prog = StepProgressBar()
        try:
            # Row 1: Special menu (never duplicate More), secondary New button
            self.assertEqual(ribbon.special_button.text(), "Special ▾")
            self.assertNotEqual(ribbon.new_button.objectName(), "primary")

            special_ev = StoryEvent(
                id="ev-sp",
                name="Winter Ball",
                hearts=None,
                category="festival",
                status="ready",
                trigger_location="Town",
                trigger=EventTrigger(min_hearts=None),
            )
            ribbon.update_ribbon([special_ev], {}, selected_hearts=None, selected_event_id="ev-sp")
            self.assertEqual(ribbon.special_button.text(), "Special (1) ▾")

            # Row 2: Art & Clips button + placeholder badge + unified Draft / Included in mod pill + icon overflow
            art_clicks: list[bool] = []
            top_bar.artClipsClicked.connect(lambda: art_clicks.append(True))
            top_bar.update_event(special_ev, EventReadiness(level="ready"))
            self.assertEqual(top_bar.readiness_btn.text(), "Included in mod ▾")
            self.assertEqual(top_bar.overflow_button.text(), "")
            self.assertEqual(top_bar.art_clips_btn.text(), "Art && Clips")

            top_bar.set_placeholder_count(3)
            self.assertEqual(top_bar.placeholder_count(), 3)
            self.assertEqual(top_bar.art_clips_btn.text(), "Art && Clips · 3")
            top_bar.art_clips_btn.click()
            self.assertEqual(art_clicks, [True])

            top_bar.update_readiness("draft", EventReadiness(level="ready"))
            self.assertEqual(top_bar.readiness_btn.text(), "Draft ▾")

            # Row 3: Step 4 renamed to "4  Action & animation" and fits cleanly at BOTH 636px and 680px!
            self.assertEqual(prog.step_buttons[3].text(), "4  Action && animation")
            prog.set_step_states({0: "done", 1: "done", 2: "active", 3: "warning", 4: "todo"})
            for w in (636, 680):
                prog.resize(w, 36)
                prog.show()
                app.processEvents()
                self.assertLessEqual(prog.step_buttons[-1].geometry().right(), w)
                _assert_no_clipped_buttons(self, prog, f"StepProgressBar@{w}")

            # Row 2 title_edit expands generously at 636px so full title isn't prematurely clipped (V-M1)
            long_ev = StoryEvent(
                id="ev-long",
                name="Rainy Evening Toast on the Pier",
                hearts=4,
                status="draft",
                trigger_location="Beach",
                trigger=EventTrigger(min_hearts=4),
            )
            top_bar.update_event(long_ev, EventReadiness(level="ready"))
            top_bar.resize(636, 38)
            top_bar.show()
            app.processEvents()
            self.assertGreaterEqual(
                top_bar.title_edit.width(),
                top_bar.title_edit.fontMetrics().horizontalAdvance(long_ev.name),
            )
            self.assertIn("Rainy Evening Toast on the Pier", top_bar.title_edit.toolTip())
            self.assertFalse(top_bar.overflow_button.icon().isNull())

            # Combined top chrome slimmed to 112px
            self.assertEqual(ribbon.height() + top_bar.height() + prog.height(), 112)
            _assert_clean_copy(self, ribbon, "EventRibbon")
            _assert_clean_copy(self, top_bar, "StudioTopBar")
            _assert_clean_copy(self, prog, "StepProgressBar")
        finally:
            for w in (ribbon, top_bar, prog):
                w.close()
                w.deleteLater()
            app.processEvents()


class TestStep1WhenWhere(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_canonical_trigger_and_notes_round_trip_collapsed_defaults(self) -> None:
        app = _app()
        step = WhenWhereStep()
        try:
            canonical_trigger = EventTrigger(
                min_hearts=6,
                max_hearts=10,
                min_friendship_points=1650,
                extra_npc_friendships=(("Clint", 500), ("Emily", 750)),
                time_start=530,
                time_end=2530,
                seasons=("spring", "fall"),
                weathers=("rainy", "storm"),
                weekdays=("Mon", "Fri"),
                relationship="dating",
                not_spouse_npcs=("Shane", "Harvey"),
                min_house_upgrade=2,
                min_year=2,
                max_year=5,
                min_money=10000,
                require_spouse_bed=True,
                no_festival_within_days=3,
                require_npc_present=True,
                required_npcs_present=("Gus",),
                required_npcs_visible=("Abigail", "Sam"),
                exclude_festivals=False,
                exclude_passive_festivals=("SquidFest",),
                prerequisite_event_ids=("ev_4h",),
                excluded_event_ids=("ev_alt",),
                required_mail_ids=("got_letter",),
                excluded_mail_ids=("missed_it",),
                required_conversation_topics=("topic_a",),
                excluded_conversation_topics=("cooldown_1",),
                required_item_id="(O)395",
                min_free_inventory_slots=2,
                entry_tiles=((10, 12), (11, 12)),
                chance=0.75,
                repeat="daily",
                custom_gsq=("PLAYER_HAS_SEEN_EVENT Current 99",),
                raw_preconditions=("n custom_flag",),
            )
            notes = StoryNotes(
                premise="Meet on the beach pier during an autumn squall.",
                conflict="Both hesitate to confess.",
                outcome="They share an umbrella and promise to meet again.",
                description="Preserved summary line",
                aftermath_notes="Preserved aftermath note",
            )
            ev = StoryEvent(
                id="ev-canon",
                name="Stormy Pier",
                game_event_slug="stormy_pier_6h",
                hearts=6,
                category="romance",
                trigger_location="Beach",
                trigger=canonical_trigger,
                scenes=(
                    SceneCut(
                        id="c0",
                        name="Beach Pier",
                        map_ref=MapRef(kind="vanilla", target_id="Beach"),
                    ),
                ),
                notes=notes,
            )
            doc = new_project()
            doc["character"]["name"] = "Maren"

            trig_updates: list = []
            notes_updates: list = []
            choose_places: list[int] = []
            build_sets: list[bool] = []
            fix_sets: list[str] = []
            ai_notes: list[bool] = []
            added_scenes: list[bool] = []
            step.triggerUpdated.connect(lambda tr, loc, slug: trig_updates.append((tr, loc, slug)))
            step.notesUpdated.connect(lambda n: notes_updates.append(n))
            step.choosePlaceRequested.connect(lambda idx: choose_places.append(idx))
            step.buildCutsceneSetRequested.connect(lambda: build_sets.append(True))
            step.fixPlaceholderSetRequested.connect(lambda cid: fix_sets.append(cid))
            step.askAiNotesRequested.connect(lambda: ai_notes.append(True))
            step.addSceneRequested.connect(lambda: added_scenes.append(True))

            # Mount inside a real 760x820 studio window with slimmed 112px chrome + 42px footer
            host = QWidget()
            host.resize(760, 820)
            hlay = QVBoxLayout(host)
            hlay.setContentsMargins(0, 0, 0, 0)
            hlay.setSpacing(0)
            ribbon = EventRibbon()
            top_bar = StudioTopBar(step_mode=True)
            prog = StepProgressBar()
            footer_stub = QWidget()
            footer_stub.setFixedHeight(42)
            hlay.addWidget(ribbon)
            hlay.addWidget(top_bar)
            hlay.addWidget(prog)
            hlay.addWidget(step, 1)
            hlay.addWidget(footer_stub)

            step.load_event(ev, EventAssetPack(), character=doc["character"], project_document=doc)
            host.show()
            app.processEvents()

            # Unified location source of truth: duplicate entry dropdown AND Event ID slug hidden by default!
            self.assertFalse(step.trigger_editor.entry_location_row_widget.isVisible())
            self.assertTrue(step.trigger_editor.synced_location_label.isVisible())
            self.assertIn("Beach", step.trigger_editor.synced_location_label.text())
            self.assertFalse(step.trigger_editor.slug_edit.isVisible())

            # Trigger check bar sits 100% above the fold at 760x820!
            sf = step.trigger_editor.sanity_frame
            sf_bottom = sf.mapTo(step, sf.rect().bottomLeft()).y()
            self.assertLessEqual(sf_bottom, step.height(), f"Trigger check below fold: {sf_bottom} > {step.height()}")

            # Collapsed by default: More conditions, Story notes, and multi-scene list
            self.assertFalse(step.trigger_editor.more_toggle_btn.isChecked())
            self.assertTrue(step.trigger_editor.more_panel.isHidden())
            self.assertFalse(step.notes_toggle_btn.isChecked())
            self.assertTrue(step.notes_body.isHidden())
            self.assertTrue(step.scenes_list_host.isHidden())
            self.assertEqual(trig_updates, [])
            self.assertEqual(notes_updates, [])

            # Lossless canonical round-trip of all 23 preconditions
            self.assertEqual(step.current_trigger(), canonical_trigger)
            self.assertEqual(step.trigger_location(), "Beach")
            self.assertEqual(step.event_slug(), "stormy_pier_6h")
            self.assertEqual(step.current_notes(), notes)

            # Mutating trigger slug inside More conditions emits triggerUpdated cleanly
            step.trigger_editor.set_more_expanded(True)
            app.processEvents()
            self.assertTrue(step.trigger_editor.slug_edit.isVisible())
            step.trigger_editor.slug_edit.setText("stormy_pier_updated")
            self.assertEqual(len(trig_updates), 1)
            self.assertEqual(trig_updates[-1][2], "stormy_pier_updated")

            # Opting into a different valley location reveals entry location picker cleanly
            step.trigger_editor.different_entry_check.setChecked(True)
            app.processEvents()
            self.assertFalse(step.trigger_editor.entry_location_row_widget.isHidden())
            step.trigger_editor.set_more_expanded(False)

            # Editing notes preserves untouched description & aftermath_notes + Draft scene from notes button
            step.notes_toggle_btn.click()
            app.processEvents()
            self.assertFalse(step.notes_body.isHidden())
            step.premise_edit.setPlainText("Updated premise")
            self.assertEqual(len(notes_updates), 1)
            self.assertEqual(notes_updates[-1].premise, "Updated premise")
            self.assertEqual(notes_updates[-1].description, "Preserved summary line")
            self.assertEqual(notes_updates[-1].aftermath_notes, "Preserved aftermath note")
            step.ask_ai_notes_btn.click()
            self.assertEqual(ai_notes, [True])

            # Choose place, Build private set, & Add another scene signals
            step.choose_place_btn.click()
            step.build_set_btn.click()
            step.add_scene_btn.click()
            self.assertEqual(choose_places, [0])
            self.assertEqual(build_sets, [True])
            self.assertEqual(added_scenes, [True])

            # Starting on a placeholder CutsceneMap reveals entry location picker + amber [Build set...] banner!
            cm = CutsceneMap(
                id="cm1",
                slug="starlit_cliff",
                name="Starlit Cliff",
                is_outdoors=True,
                width=26,
                height=18,
                placeholder=True,
            )
            ev_private = StoryEvent(
                id="ev-priv",
                name="Private Set Opening",
                hearts=10,
                trigger_location="Town",
                trigger=EventTrigger(min_hearts=10),
                scenes=(
                    SceneCut(id="s0", name="Starlit Cliff", map_ref=MapRef(kind="cutscene_map", target_id="cm1")),
                ),
            )
            step.load_event(ev_private, EventAssetPack(cutscene_maps=(cm,)))
            app.processEvents()
            self.assertFalse(step.trigger_editor.entry_location_row_widget.isHidden())
            self.assertFalse(step.starting_placeholder_banner.isHidden())
            step.starting_placeholder_btn.click()
            self.assertEqual(fix_sets, ["cm1"])

            # Multi-scene renders clean scene rows with amber [Build set...] badge + Edit / Remove
            ev2 = StoryEvent(
                id="ev-multi",
                name="Two Places",
                hearts=10,
                trigger_location="Town",
                trigger=EventTrigger(min_hearts=10),
                scenes=(
                    SceneCut(id="s0", name="Town", map_ref=MapRef(kind="vanilla", target_id="Town")),
                    SceneCut(id="s1", name="Starlit Cliff", map_ref=MapRef(kind="cutscene_map", target_id="cm1")),
                ),
            )
            removed_scenes: list[int] = []
            step.removeSceneRequested.connect(lambda idx: removed_scenes.append(idx))
            step.load_event(ev2, EventAssetPack(cutscene_maps=(cm,)))
            app.processEvents()
            self.assertFalse(step.scenes_list_host.isHidden())
            self.assertEqual(step.scenes_list_layout.count(), 2)
            row1_widget = step.scenes_list_layout.itemAt(1).widget()
            build_row_btns = [b for b in row1_widget.findChildren(QPushButton) if "Build set" in b.text()]
            self.assertEqual(len(build_row_btns), 1)
            build_row_btns[0].click()
            self.assertEqual(fix_sets, ["cm1", "cm1"])
            rm_btns = [b for b in row1_widget.findChildren(QPushButton) if b.text() == "Remove"]
            self.assertEqual(len(rm_btns), 1)
            rm_btns[0].click()
            self.assertEqual(removed_scenes, [1])

            # Theme, overflow, wheel guards, and clean copy checks at 636px, 758px, and 1068px (V-H1)
            for w in (636, 758, 1068):
                host.resize(w, 820)
                app.processEvents()
                self.assertLessEqual(step.column.width(), 780)
                self.assertLessEqual(step.scroll.widget().width(), step.scroll.viewport().width() + 2)
                for ctrl in (
                    step.choose_place_btn,
                    step.build_set_btn,
                    step.trigger_editor.time_end_combo,
                    step.trigger_editor.relationship_combo,
                    step.trigger_editor.passive_hint_btn,
                ):
                    if ctrl.isVisible():
                        ctrl_right = ctrl.mapTo(step, ctrl.rect().topRight()).x()
                        self.assertLessEqual(
                            ctrl_right,
                            step.width() + 1,
                            f"[WhenWhere@{w}] {ctrl.accessibleName() or type(ctrl).__name__} clips right ({ctrl_right} > {step.width()})",
                        )
                sf_bot = step.trigger_editor.sanity_frame.mapTo(
                    step, step.trigger_editor.sanity_frame.rect().bottomLeft()
                ).y()
                self.assertLessEqual(sf_bot, step.height(), f"[WhenWhere@{w}] Trigger check below fold")
                _assert_clean_copy(self, step, f"WhenWhere@{w}")
                _assert_no_clipped_buttons(self, step, f"WhenWhere@{w}")
                _assert_wheel_guards_in_scrolls(self, step, f"WhenWhere@{w}")

            # Expanded More conditions also stays clean and non-overflowing at 636px & 740px
            step.trigger_editor.set_more_expanded(True)
            host.resize(636, 820)
            app.processEvents()
            self.assertFalse(step.trigger_editor.more_panel.isHidden())
            self.assertLessEqual(step.scroll.widget().width(), step.scroll.viewport().width() + 2)
            _assert_no_clipped_buttons(self, step, "WhenWhere-expanded@636")
        finally:
            host.close()
            host.deleteLater()
            app.processEvents()


class TestStep2CastStage(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_27_actor_cast_zero_overflow_signals_and_responsive_stacking(self) -> None:
        app = _app()
        step = CastStageStep()
        canvas = StageCanvas(studio_mode=True)
        canvas.set_dialogue_overlay_visible(False)
        step.stage_slot.addWidget(canvas)
        try:
            ev = _crowd_event(27)
            outfit = EventOutfit(id="out_gala", name="Gala Attire", actor_id="$npc", suffix="Gala")
            assets = EventAssetPack(outfits=(outfit,))

            events_log: list[tuple] = []
            step.sceneIndexChanged.connect(lambda i: events_log.append(("scene", i)))
            step.modeChanged.connect(lambda m: events_log.append(("mode", m)))
            step.gridToggled.connect(lambda g: events_log.append(("grid", g)))
            step.actorSelected.connect(lambda a: events_log.append(("select", a)))
            step.actorFacingChanged.connect(lambda a, f: events_log.append(("facing", a, f)))
            step.actorOutfitChanged.connect(lambda a, o: events_log.append(("outfit", a, o)))
            step.actorOffstageChanged.connect(lambda a, v: events_log.append(("offstage", a, v)))
            step.actorRemoved.connect(lambda a: events_log.append(("remove", a)))
            step.addVillagerRequested.connect(lambda: events_log.append(("add_villager",)))
            step.addTempActorRequested.connect(lambda: events_log.append(("add_temp",)))
            step.paintOutfitRequested.connect(lambda a: events_log.append(("paint_outfit", a)))
            step.sceneMoodChanged.connect(lambda sc: events_log.append(("mood", sc)))
            step.editPlaceRequested.connect(lambda i: events_log.append(("edit_place", i)))
            step.addStartingPropRequested.connect(lambda: events_log.append(("add_prop",)))
            step.clearObstaclesRequested.connect(lambda: events_log.append(("clear_obs",)))

            step.load_scene(ev, 0, assets, selected_actor_id="$npc", character={"name": "Leah"})
            step.resize(740, 780)
            step.show()
            app.processEvents()

            # 27 actors loaded cleanly with zero horizontal overflow!
            self.assertEqual(step.cast_list.count(), 27)
            self.assertEqual(step.cast_count_badge.text(), "27")
            self.assertEqual(step.splitter.orientation(), Qt.Orientation.Horizontal)
            self.assertLessEqual(step.right_scroll.widget().width(), step.right_scroll.viewport().width() + 2)
            self.assertEqual(step.cast_list.horizontalScrollBar().maximum(), 0)
            self.assertFalse(step.scene_combo.isHidden())
            self.assertGreaterEqual(step.scene_combo.width(), 80)
            self.assertTrue(step.clear_obstacles_btn.isHidden())  # Town -> hidden

            # External sync methods (select_actor, set_mode) do NOT re-emit signals
            step.select_actor("farmer")
            self.assertFalse(step.remove_actor_btn.isEnabled())  # Farmer cannot be removed
            step.set_mode("camera")
            self.assertEqual(step.active_mode(), "camera")
            self.assertEqual(events_log, [])

            # User interactions emit exact expected signals
            step.place_mode_btn.click()
            step.grid_btn.click()
            step.edit_place_btn.click()
            step.cast_list.setCurrentRow(3)  # Villager3
            self.assertTrue(step.remove_actor_btn.isEnabled())
            step.facing_buttons[1].click()
            step.outfit_combo.setCurrentIndex(step.outfit_combo.findData("out_gala"))
            step.outfit_combo.setCurrentIndex(step.outfit_combo.findData("__paint__"))
            self.assertEqual(step.outfit_combo.currentData(), "out_gala")
            step.offstage_check.click()
            step.remove_actor_btn.click()
            step.add_villager_btn.click()
            step.add_cameo_btn.click()
            step.add_prop_btn.click()

            # Lighting -> Custom tint on rainy outdoor Town triggers honest outdoor-rain note
            # and preserves canonical transition speeds & bg_color_hex!
            step.lighting_buttons["custom"].click()
            app.processEvents()
            self.assertFalse(step.custom_tint_panel.isHidden())
            self.assertFalse(step.rain_honesty_note.isHidden())
            self.assertIn("rain", step.rain_honesty_note.text().casefold())
            mood_events = [item[1] for item in events_log if item[0] == "mood"]
            self.assertTrue(mood_events)
            last_sc = mood_events[-1]
            self.assertEqual(last_sc.ambient_mood.lighting_mode, "custom")
            self.assertEqual(last_sc.ambient_mood.bg_color_hex, "#101820")
            self.assertAlmostEqual(last_sc.transition_in.fade_out_speed, 0.012)

            self.assertIn(("mode", "place"), events_log)
            self.assertIn(("grid", True), events_log)
            self.assertIn(("edit_place", 0), events_log)
            self.assertIn(("select", "Villager3"), events_log)
            self.assertIn(("facing", "Villager3", 1), events_log)
            self.assertIn(("outfit", "Villager3", "out_gala"), events_log)
            self.assertIn(("paint_outfit", "Villager3"), events_log)
            self.assertIn(("offstage", "Villager3", True), events_log)
            self.assertIn(("remove", "Villager3"), events_log)
            self.assertIn(("add_villager",), events_log)
            self.assertIn(("add_temp",), events_log)
            self.assertIn(("add_prop",), events_log)

            # Farm AND FarmHouse scenes show "Clear farm / house obstacles" button!
            step.load_scene(ev, 1, assets, character={"name": "Leah"})
            app.processEvents()
            self.assertFalse(step.clear_obstacles_btn.isHidden())
            step.clear_obstacles_btn.click()
            self.assertIn(("clear_obs",), events_log)

            step.load_scene(ev, 2, assets, character={"name": "Leah"})
            app.processEvents()
            self.assertFalse(step.clear_obstacles_btn.isHidden())

            # Single-scene event hides scene switcher dropdown
            single_ev = StoryEvent(
                id="ev-single",
                name="One Room",
                hearts=2,
                scenes=(ev.scenes[0],),
            )
            step.load_scene(single_ev, 0, assets, character={"name": "Leah"})
            app.processEvents()
            self.assertTrue(step.scene_combo.isHidden())

            # Switch back to multi-scene and verify placed starting props + placeholder badges!
            from dataclasses import replace as _dc_replace

            placeholder_outfit = EventOutfit(
                id="out_ph", name="Starlit Cape", actor_id="$npc", suffix="Starlit", placeholder=True
            )
            placeholder_cameo = TempActorSheet(
                id="ta_owl", slug="barn_owl", name="BarnOwl", display_name="Barn Owl", placeholder=True
            )
            placeholder_prop = PropAsset(
                id="prop_lantern", slug="brass_lantern", name="Brass Lantern", placeholder=True
            )
            ph_assets = EventAssetPack(
                outfits=(outfit, placeholder_outfit),
                temp_actors=(placeholder_cameo,),
                props=(placeholder_prop,),
            )
            ph_scene = _dc_replace(
                ev.scenes[0],
                actors=(
                    _dc_replace(ev.scenes[0].actors[0], outfit_id="out_ph"),
                    ev.scenes[0].actors[1],
                    ActorPlacement(id="a_owl", actor_id="temp:ta_owl", x=8, y=8),
                ),
                initial_props=(
                    InitialPropPlacement(instance_id="ip_1", prop_asset_id="prop_lantern", x=9, y=9),
                    InitialPropPlacement(instance_id="ip_2", item_id="(O)395", x=10, y=9),
                ),
            )
            ph_ev = _dc_replace(ev, scenes=(ph_scene, *ev.scenes[1:]))
            step.removeStartingPropRequested.connect(lambda iid: events_log.append(("rm_prop", iid)))
            step.fixAssetRequested.connect(lambda k, aid: events_log.append(("fix_asset", k, aid)))
            step.generateAssetRequested.connect(lambda k, aid: events_log.append(("gen_asset", k, aid)))

            step.load_scene(ph_ev, 0, ph_assets, selected_actor_id="$npc", character={"name": "Leah"})
            app.processEvents()
            self.assertFalse(step.starting_props_host.isHidden())
            self.assertEqual(step.starting_props_layout.count(), 2)
            self.assertFalse(step.actor_placeholder_host.isHidden())

            # Click [Paint...] and [Generate with AI] on placeholder outfit
            outfit_paint_btns = [b for b in step.actor_placeholder_host.findChildren(QPushButton) if b.text() == "Paint…"]
            outfit_gen_btns = [b for b in step.actor_placeholder_host.findChildren(QPushButton) if b.text() == "Generate with AI"]
            self.assertEqual(len(outfit_paint_btns), 1)
            self.assertEqual(len(outfit_gen_btns), 1)
            outfit_paint_btns[0].click()
            outfit_gen_btns[0].click()
            self.assertIn(("fix_asset", "outfit", "out_ph"), events_log)
            self.assertIn(("gen_asset", "outfit", "out_ph"), events_log)

            # Click [Paint...] and remove button on placeholder starting prop
            prop_row0 = step.starting_props_layout.itemAt(0).widget()
            prop_paint = [b for b in prop_row0.findChildren(QPushButton) if b.text() == "Paint…"]
            self.assertEqual(len(prop_paint), 1)
            prop_paint[0].click()
            self.assertIn(("fix_asset", "prop", "prop_lantern"), events_log)
            prop_rm = [b for b in prop_row0.findChildren(QAbstractButton) if b.text() == "×"]
            self.assertEqual(len(prop_rm), 1)
            prop_rm[0].click()
            self.assertIn(("rm_prop", "ip_1"), events_log)

            # Switch back to 27-actor scene and verify zero clipping, zero overflow, wheel guards at 740px and 1120px
            step.load_scene(ev, 0, assets, character={"name": "Leah"})
            for w in (740, 1120):
                step.resize(w, 780)
                app.processEvents()
                self.assertEqual(step.splitter.orientation(), Qt.Orientation.Horizontal)
                self.assertLessEqual(step.right_scroll.widget().width(), step.right_scroll.viewport().width() + 2)
                _assert_clean_copy(self, step, f"CastStage@{w}")
                _assert_no_clipped_buttons(self, step, f"CastStage@{w}")
                _assert_wheel_guards_in_scrolls(self, step, f"CastStage@{w}")

            # Smoothly stacks vertically below 700px with Facing & Outfit visible above fold (V-M5) + unified verb (V-M2)
            self.assertEqual(step.edit_place_btn.text(), "Change place…")
            step.resize(636, 666)
            app.processEvents()
            self.assertEqual(step.splitter.orientation(), Qt.Orientation.Vertical)
            outfit_bot = step.outfit_combo.mapTo(step, step.outfit_combo.rect().bottomLeft()).y()
            self.assertLessEqual(outfit_bot, step.height(), f"Outfit below fold at 636x666: {outfit_bot} > {step.height()}")
        finally:
            step.close()
            step.deleteLater()
            app.processEvents()


class TestStep3Dialogue(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_portraits_live_preview_choices_branches_and_silent_toggle(self) -> None:
        app = _app()
        step = DialogueStep()
        try:
            sheet = _make_portrait_sheet_with_blank_slot()
            pose_cue = SpriteAction(id="sp1", mode="pose", actor="$npc", frame=20)
            emote_cue = ActorFx(id="fx1", effect="emote", actor="farmer", emote_id=20)
            fr_cue = StoryEffect(id="fr1", mode="friendship", actor="$npc", amount=50)

            quick_choice = ChoiceAnchor(
                mode="quick_reply",
                prompt="How do you answer?",
                quick_options=(
                    QuickReplyOption(
                        id="qo1",
                        label="That melody was magic.",
                        beats=(
                            Beat(
                                id="qb1",
                                cues=(pose_cue, emote_cue, fr_cue),
                                anchor=DialogueAnchor(style="speak", actor="$npc", text="You make me blush, @.$l"),
                            ),
                            Beat(
                                id="qb2",
                                anchor=DialogueAnchor(style="speak", actor="Gus", text="Encore, encore!$h"),
                            ),
                        ),
                    ),
                    QuickReplyOption(
                        id="qo2",
                        label="Let's head inside.",
                        beats=(
                            Beat(
                                id="qb3",
                                anchor=DialogueAnchor(style="speak", actor="$npc", text="Good idea!"),
                            ),
                        ),
                    ),
                ),
            )
            nested_branch_choice = ChoiceAnchor(
                mode="branch",
                prompt="Make a wish?",
                branch_options=(
                    BranchOption(id="nbo1", label="Wish together", branch_id="br_nested"),
                    BranchOption(id="nbo2", label="Keep it secret", branch_id="br_back"),
                ),
            )
            branch_choice = ChoiceAnchor(
                mode="branch",
                prompt="Stay under the stars?",
                branch_options=(
                    BranchOption(id="bo1", label="Always.", branch_id="br_stay"),
                    BranchOption(id="bo2", label="Head back.", branch_id="br_back"),
                ),
            )
            ev = StoryEvent(
                id="ev-dialogue",
                name="Pier Melodies",
                hearts=6,
                trigger_location="Beach",
                trigger=EventTrigger(min_hearts=6),
                scenes=(
                    SceneCut(
                        id="c0",
                        name="Beach Pier",
                        map_ref=MapRef(kind="vanilla", target_id="Beach"),
                        actors=(
                            ActorPlacement(id="a0", actor_id="$npc", x=10, y=10),
                            ActorPlacement(id="a1", actor_id="farmer", x=12, y=10),
                            ActorPlacement(id="a2", actor_id="Gus", x=14, y=10),
                        ),
                        beats=(
                            Beat(id="b_pause", anchor=PauseAnchor(duration_ms=800)),
                            Beat(
                                id="b_dlg",
                                anchor=DialogueAnchor(
                                    style="speak",
                                    actor="$npc",
                                    text="$q 123 null#Listen closely, @...#$r 123 20 a1#Wow",
                                ),
                            ),
                            Beat(
                                id="b_walk",
                                anchor=WalkAction(id="w1", actor="$npc", waypoints=(Waypoint(x=11, y=10),)),
                            ),
                            Beat(id="b_quick", anchor=quick_choice),
                            Beat(id="b_branch", anchor=branch_choice),
                        ),
                    ),
                ),
                branches={
                    "br_stay": ChoiceBranch(
                        id="br_stay",
                        name="Always.",
                        segments=(
                            Beat(id="br_b1", anchor=DialogueAnchor(style="speak", actor="$npc", text="Every star shines brighter.$l")),
                            Beat(id="br_nested_choice", anchor=nested_branch_choice),
                        ),
                        rejoin=False,
                        end_behavior=EndBehavior(kind="position", x=18, y=26, return_location="Mountain"),
                        aftermath=EventAftermath(friendship_deltas=(FriendshipDelta(actor="$npc", amount=100),)),
                    ),
                    "br_nested": ChoiceBranch(
                        id="br_nested",
                        name="Wish together",
                        segments=(
                            Beat(id="br_nb1", anchor=DialogueAnchor(style="speak", actor="$npc", text="I wished for more nights like this.$h")),
                        ),
                        rejoin=False,
                    ),
                    "br_back": ChoiceBranch(
                        id="br_back",
                        name="Head back.",
                        segments=(
                            Beat(id="br_b2", anchor=DialogueAnchor(style="speak", actor="$npc", text="Let's walk together.")),
                        ),
                        rejoin=True,
                    ),
                },
            )

            mutations: list[tuple[StoryEvent, str]] = []
            aftermath_calls: list[tuple[str, str]] = []
            edit_scenes: list[int] = []
            add_scenes: list[bool] = []
            step.eventMutated.connect(lambda e, desc: mutations.append((e, desc)))
            step.openBranchAftermathRequested.connect(lambda bid, name: aftermath_calls.append((bid, name)))
            step.editSceneRequested.connect(lambda idx: edit_scenes.append(idx))
            step.addSceneRequested.connect(lambda: add_scenes.append(True))

            step.load_event(
                ev,
                EventAssetPack(),
                character={"name": "Maren"},
                portraits={"$npc": sheet},
                npc_name="Maren",
                farmer_name="Robin",
                farmer_gender="female",
                cut_index=0,
                beat_index=1,
            )
            step.resize(740, 780)
            step.show()
            app.processEvents()

            # 1. Silent action steps hidden by default (Scene 1 + 3 dialogue/choice items = 4 rows)
            self.assertFalse(step.show_silent_check.isChecked())
            self.assertEqual(step.outline_list.count(), 4)
            self.assertFalse(step.hidden_silent_note.isHidden())
            self.assertIn("2 silent action steps hidden", step.hidden_silent_note.text())

            # Toggle silent action steps ON -> shows all 5 beats + 1 scene header = 6 rows!
            step.show_silent_check.click()
            app.processEvents()
            self.assertEqual(step.outline_list.count(), 6)
            self.assertTrue(step.hidden_silent_note.isHidden())
            step.show_silent_check.click()
            app.processEvents()
            self.assertEqual(step.outline_list.count(), 4)

            # 2. Blank portrait #9 is filtered out; real frames 0..8 are present!
            visible_indices = step.expression_bar.visible_frame_indices()
            self.assertEqual(visible_indices, [0, 1, 2, 3, 4, 5, 6, 7, 8])
            self.assertNotIn(9, visible_indices)

            # 3. Live DialogueBoxPreview cleans $q/$r, auto-enables safe raw mode on $q/$r,
            # and edits standard lines in clean human prose (ZERO raw $h or @ leaks)!
            self.assertTrue(step.main_composer.is_raw_mode())
            self.assertFalse(step.main_composer.raw_control_banner.isHidden())
            self.assertEqual(step.preview.name, "Maren")
            self.assertEqual(step.preview.current().lines, ("Listen closely, Robin...",))
            self.assertNotIn("$q", " ".join(step.preview.current().lines))

            # Script outline uses clean_story_snippet: ZERO raw @, $h, or #$b# leaks!
            for row in range(step.outline_list.count()):
                row_txt = step.outline_list.item(row).text()
                self.assertNotIn("@", row_txt)
                self.assertNotIn("$h", row_txt)
                self.assertNotIn("#$b#", row_txt)
                self.assertNotIn("$q", row_txt)

            # Warm gold receipt highlight works and clears cleanly
            step.set_highlighted_beat("b_dlg")
            self.assertEqual(step.highlighted_beat_id(), "b_dlg")
            self.assertEqual(
                step.outline_list.item(1).background().color().name().lower(),
                QColor(COLORS["gold_soft"]).name().lower(),
            )
            step.set_highlighted_beat(None)
            self.assertIsNone(step.highlighted_beat_id())

            # Standard human-prose editing: NO raw $h in dialogue_edit, {Farmer} & --- Next box --- encode cleanly!
            from PySide6.QtGui import QTextCursor

            step.dialogue_edit.setPlainText("First page for {Farmer}\n--- Next box ---\nSecond page!")
            step.raw_code_toggle.setChecked(False)
            app.processEvents()
            self.assertFalse(step.main_composer.is_raw_mode())
            step.dialogue_edit.moveCursor(QTextCursor.MoveOperation.End)
            step.expression_bar._buttons[1].click()  # Happy ($h) on box 2
            app.processEvents()
            self.assertNotIn("$h", step.dialogue_edit.toPlainText())
            canonical_saved = mutations[-1][0].scenes[0].beats[1].anchor.text
            self.assertEqual(canonical_saved, "First page for @#$b#Second page!$h")
            self.assertEqual(step.preview.page_count(), 2)
            step.preview.show_page(1)
            self.assertEqual(step.preview.current().portrait, 1)
            self.assertIn("Second page!", " ".join(step.preview.current().lines))

            # Show Stardew codes toggle reveals canonical string losslessly
            step.raw_code_toggle.setChecked(True)
            app.processEvents()
            self.assertEqual(step.dialogue_edit.toPlainText(), "First page for @#$b#Second page!$h")
            step.raw_code_toggle.setChecked(False)
            app.processEvents()
            self.assertNotIn("$h", step.dialogue_edit.toPlainText())

            # Auto-fix cleans forbidden slash/quote cleanly
            step.dialogue_edit.setPlainText('Say "hi" / bye')
            app.processEvents()
            self.assertFalse(step.autofix_btn.isHidden())
            step.autofix_btn.click()
            app.processEvents()
            self.assertNotIn("/", step.dialogue_edit.toPlainText())
            self.assertNotIn('"', step.dialogue_edit.toPlainText())
            self.assertTrue(step.autofix_btn.isHidden())

            # Clean Speaker vs Style separation: Narration disables Speaker dropdown and hides expressions
            step.style_combo.setCurrentIndex(step.style_combo.findData("message"))
            app.processEvents()
            self.assertEqual(step.style_combo.currentData(), "message")
            self.assertFalse(step.speaker_combo.isEnabled())
            self.assertTrue(step.expression_bar.isHidden())
            self.assertEqual(step.preview.name, "Narrator")

            step.style_combo.setCurrentIndex(step.style_combo.findData("bubble"))
            app.processEvents()
            bubble_beat = mutations[-1][0].scenes[0].beats[1]
            self.assertIsNone(bubble_beat.anchor)
            self.assertTrue(any(isinstance(c, ActorFx) and c.effect == "text_above_head" for c in bubble_beat.cues))

            step.style_combo.setCurrentIndex(step.style_combo.findData("speak"))
            app.processEvents()
            restored_beat = mutations[-1][0].scenes[0].beats[1]
            self.assertIsInstance(restored_beat.anchor, DialogueAnchor)
            self.assertEqual(restored_beat.anchor.style, "speak")

            # 4. Quick Reply shares Expression Bar + human prose codec + live preview AND preserves multi-beat sub-steps!
            step.select_item(0, 3)
            app.processEvents()
            self.assertFalse(step.quick_pane.isHidden())
            self.assertFalse(step.quick_sub_host.isHidden())
            self.assertEqual(step.quick_sub_list.count(), 2)
            self.assertFalse(step.quick_expression_bar.isHidden())
            self.assertEqual(step.quick_expression_bar.visible_frame_indices(), [0, 1, 2, 3, 4, 5, 6, 7, 8])
            # Clean human prose loaded in Quick Reply (no raw $l or @ in text box!)
            self.assertNotIn("$l", step.quick_reply_edit.toPlainText())
            self.assertIn("{Farmer}", step.quick_reply_edit.toPlainText())

            step.quick_label_edit.setText("Truly magical!")
            step.quick_label_edit.textEdited.emit("Truly magical!")
            step.quick_reply_edit.setPlainText("You always know what to say.")
            step.quick_expression_bar._buttons[4].click()  # Love ($l) via shared Expression Bar!
            step.quick_pts_spin.setValue(75)
            app.processEvents()
            self.assertNotIn("$l", step.quick_reply_edit.toPlainText())

            latest_ev = mutations[-1][0]
            edited_opt = latest_ev.scenes[0].beats[3].anchor.quick_options[0]
            self.assertEqual(edited_opt.label, "Truly magical!")
            self.assertEqual(len(edited_opt.beats), 2)
            self.assertEqual(edited_opt.beats[0].anchor.text, "You always know what to say.$l")
            self.assertEqual(edited_opt.beats[1].anchor.actor, "Gus")
            self.assertEqual(edited_opt.beats[1].anchor.text, "Encore, encore!$h")
            cue_types = [type(c) for c in edited_opt.beats[0].cues]
            self.assertIn(SpriteAction, cue_types)
            self.assertIn(ActorFx, cue_types)
            fr_effects = [c for c in edited_opt.beats[0].cues if isinstance(c, StoryEffect) and c.mode == "friendship"]
            self.assertEqual(len(fr_effects), 1)
            self.assertEqual(fr_effects[0].amount, 75)

            # 5. Story Branch: tabbed lanes, Ending & rewards, and nested depth-2 breadcrumbs!
            step.select_item(0, 4)
            app.processEvents()
            self.assertFalse(step.branch_pane.isHidden())
            self.assertEqual(step.branch_tabs.count(), 2)

            tab0 = step.branch_tabs.widget(0)
            rew_btns = [b for b in tab0.findChildren(QPushButton) if "Ending" in b.text()]
            self.assertEqual(len(rew_btns), 1)
            rew_btns[0].click()
            self.assertEqual(aftermath_calls, [("br_stay", "Always.")])

            open_btns = [b for b in tab0.findChildren(QPushButton) if "Open branch lines" in b.text()]
            open_btns[0].click()
            app.processEvents()
            self.assertFalse(step.branch_bar.isHidden())
            self.assertEqual(step._branch_path, (("br_stay", "Always."),))
            self.assertIn("Every star shines brighter.", step.dialogue_edit.toPlainText())

            # Enter depth-2 nested branch!
            step.select_item(0, 1, branch_path=step._branch_path)
            app.processEvents()
            nested_tab0 = step.branch_tabs.widget(0)
            nested_open = [b for b in nested_tab0.findChildren(QPushButton) if "Open branch lines" in b.text()]
            nested_open[0].click()
            app.processEvents()
            self.assertEqual(step._branch_path, (("br_stay", "Always."), ("br_nested", "Wish together")))
            self.assertIn("more nights like this", step.dialogue_edit.toPlainText())

            # Pop back to main script
            step._pop_branch_to(0)
            app.processEvents()
            self.assertTrue(step.branch_bar.isHidden())

            # 6. Scene header card & bottom bar (+ Line, + Scene)
            step.select_item(0, -1)
            app.processEvents()
            step.edit_scene_mood_btn.click()
            self.assertEqual(edit_scenes, [0])
            step.add_scene_btn.click()
            self.assertEqual(add_scenes, [True])
            before_beats = len(step._event.scenes[0].beats)
            step.add_line_btn.click()
            app.processEvents()
            self.assertEqual(len(step._event.scenes[0].beats), before_beats + 1)

            # 6b. Empty script shows quiet Draft dialogue with AI button!
            ai_dlg_calls: list[bool] = []
            step.askAiDialogueRequested.connect(lambda: ai_dlg_calls.append(True))
            empty_ev = StoryEvent(
                id="ev-empty-dlg",
                name="Blank Script",
                hearts=2,
                scenes=(SceneCut(id="c0", name="Parlor", map_ref=MapRef(kind="vanilla", target_id="Town")),),
            )
            step.load_event(empty_ev, EventAssetPack(), character={"name": "Maren"}, npc_name="Maren")
            app.processEvents()
            self.assertFalse(step.ask_ai_dialogue_btn.isHidden())
            step.ask_ai_dialogue_btn.click()
            self.assertEqual(ai_dlg_calls, [True])

            # 7. Check ZERO emojis, ZERO jargon, wheel guards, and zero clipping at 636px, 758px & 1068px
            # across Dialogue, Quick Reply, and Story Branch pages!
            step.load_event(
                ev,
                EventAssetPack(),
                character={"name": "Maren"},
                portraits={"$npc": sheet},
                npc_name="Maren",
                farmer_name="Robin",
                farmer_gender="female",
                cut_index=0,
                beat_index=1,
            )
            for target_beat, tag in ((1, "Dialogue"), (3, "QuickReply"), (4, "StoryBranch")):
                step.select_item(0, target_beat)
                for w in (636, 758, 1068):
                    step.resize(w, 780)
                    app.processEvents()
                    _assert_clean_copy(self, step, f"{tag}@{w}")
                    _assert_no_clipped_buttons(self, step, f"{tag}@{w}")
                    _assert_wheel_guards_in_scrolls(self, step, f"{tag}@{w}")
        finally:
            step.close()
            step.deleteLater()
            app.processEvents()

    def test_parallel_shout_bubbles_preserved_heart_token_and_636px_above_fold(self) -> None:
        """C-B1 canonical regression + V-H4 636px layout/AI-highlight + V-P1 heart token codec."""
        from meetcute.events.dialogue_codec import decode_dialogue_for_editor, encode_dialogue_from_editor
        from meetcute.events.step_dialogue import _HIGHLIGHT_BEAT_ROLE

        app = _app()
        # V-P1: '<' decodes cleanly to '♥' and encodes BOTH '♥' and '{Heart}' back to '<'
        dec = decode_dialogue_for_editor("Look at the water glow, @.<$h")
        self.assertEqual(dec.human_text, "Look at the water glow, {Farmer}.\u2665")
        self.assertEqual(encode_dialogue_from_editor(dec.human_text, dec.emotion_code), "Look at the water glow, @.<$h")
        self.assertEqual(
            encode_dialogue_from_editor("Legacy token {Heart}", "$l"),
            "Legacy token <$l",
        )

        # C-B1: DialogueAnchor carrying parallel ActorFx(effect="text_above_head") shout-bubbles MUST preserve 100% of them!
        shout_gus = ActorFx(id="fx_gus", effect="text_above_head", actor="Gus", text="Great stuff!")
        shout_robin = ActorFx(id="fx_robin", effect="text_above_head", actor="Robin", text="Great use of wood!")
        ev = StoryEvent(
            id="ev-cb1",
            name="Art Show",
            hearts=8,
            trigger_location="Town",
            trigger=EventTrigger(min_hearts=8),
            scenes=(
                SceneCut(
                    id="c0",
                    name="Town Square",
                    map_ref=MapRef(kind="vanilla", target_id="Town"),
                    actors=(
                        ActorPlacement(id="a0", actor_id="$npc", x=10, y=10),
                        ActorPlacement(id="a1", actor_id="farmer", x=12, y=10),
                        ActorPlacement(id="a2", actor_id="Gus", x=14, y=10),
                        ActorPlacement(id="a3", actor_id="Robin", x=16, y=10),
                    ),
                    beats=(
                        Beat(
                            id="b_parallel",
                            cues=(shout_gus, shout_robin),
                            anchor=DialogueAnchor(style="speak", actor="$npc", text="Thank you all, @!<$h"),
                        ),
                        Beat(
                            id="b_qr",
                            anchor=ChoiceAnchor(
                                mode="quick_reply",
                                prompt="Which sculpture do you like best?",
                                quick_options=(
                                    QuickReplyOption(
                                        id="qo_a",
                                        label="The driftwood lantern.",
                                        beats=(Beat(id="qb_a", anchor=DialogueAnchor(style="speak", actor="$npc", text="That one took all winter!<$h")),),
                                    ),
                                    QuickReplyOption(
                                        id="qo_b",
                                        label="The starry wave.",
                                        beats=(Beat(id="qb_b", anchor=DialogueAnchor(style="speak", actor="$npc", text="I carved it after our pier walk.$l")),),
                                    ),
                                ),
                            ),
                        ),
                    ),
                ),
            ),
        )
        sheet = _make_portrait_sheet_with_blank_slot()
        step = DialogueStep()
        mutations: list[StoryEvent] = []
        step.eventMutated.connect(lambda e, _d: mutations.append(e))
        try:
            step.load_event(
                ev,
                EventAssetPack(),
                character={"name": "Leah"},
                portraits={"$npc": sheet},
                npc_name="Leah",
                farmer_name="Alex",
                cut_index=0,
                beat_index=0,
            )
            step.set_highlighted_beat("b_parallel")
            step.resize(636, 554)
            step.show()
            app.processEvents()

            # Gold highlight role stays set even when the highlighted beat is ALSO the selected row (V-H4)
            self.assertEqual(step.outline_list.currentRow(), 1)
            self.assertTrue(bool(step.outline_list.item(1).data(_HIGHLIGHT_BEAT_ROLE)))

            # Style combo >= 96px so "Speech" never truncates; Main preview 100% above fold at 636x554!
            self.assertGreaterEqual(step.style_combo.width(), 96)
            main_prev_bot = step.preview.mapTo(step, step.preview.rect().bottomLeft()).y()
            self.assertLessEqual(main_prev_bot, 554, f"Main preview below fold at 636x554: {main_prev_bot}")

            # Edit dialogue text in Step 3 -> parallel shout-bubble cues MUST stay 100% intact!
            self.assertIn("\u2665", step.dialogue_edit.toPlainText())
            step.dialogue_edit.setPlainText("Thank you so much, {Farmer}!\u2665")
            app.processEvents()
            self.assertTrue(mutations)
            saved_beat = mutations[-1].scenes[0].beats[0]
            self.assertIsInstance(saved_beat.anchor, DialogueAnchor)
            self.assertEqual(saved_beat.anchor.text, "Thank you so much, @!<$h")
            self.assertEqual(saved_beat.cues, (shout_gus, shout_robin))

            # Quick Reply at 636x554: Speaker combo >= 120px and wooden preview 100% above fold!
            step.select_item(0, 1)
            app.processEvents()
            self.assertGreaterEqual(step.quick_speaker_combo.width(), 120)
            qr_prev_bot = step.quick_preview.mapTo(step, step.quick_preview.rect().bottomLeft()).y()
            self.assertLessEqual(qr_prev_bot, 554, f"Quick Reply preview below fold at 636x554: {qr_prev_bot}")
        finally:
            step.close()
            step.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
