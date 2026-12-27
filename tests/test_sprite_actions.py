"""Actions, review scope and selection are independent from physical scanlines."""
from copy import deepcopy
from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QWidget

from meetcute.artwork_changes import review_group
from meetcute.artwork_library import Asset, checked_actions, mark_key, record_marks, review_marks
from meetcute.artwork_studio import ArtworkStudio
from meetcute.theme import apply_theme
from meetcute_core.artwork_context import ArtworkClip, build_artwork_context
from meetcute_core.artwork_review import load_review_sheet
from meetcute_core.event_assets import parse_event_assets, serialize_event_assets
from meetcute_core.sprite_actions import animation_key, store_groups
from tests.qt_support import QtTestCase


class SpriteActionTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "sprite.png"
        with Image.new("RGBA", (64, 480), "#28564d") as image:
            image.paste((0, 0, 0, 0), (48, 160, 64, 192))
            image.save(self.path)
        sheet = self.sheet = load_review_sheet(self.path, "sprite")
        self.view = ArtworkStudio("sprite")
        self.view.resize(866, 630)
        self.addCleanup(self.view.deleteLater)
        self.addCleanup(self.view.close)
        self.base = build_artwork_context(sheet)
        self.ctx = replace(self.base, clips=self.base.clips + (
            ArtworkClip("Make tea", (40, 42, 40), (260, 170, 350), span=2),
            ArtworkClip("Paint", (16, 17, 18, 17), (220, 140, 100, 200)),
            ArtworkClip("Print", (17, 19, 17), (140, 360, 210)),
            ArtworkClip("Dress", tuple(range(52, 60)), (200,) * 8),
        ), groups={**self.base.groups, 48: "Wedding", 49: "Wedding", 50: "Wedding", 51: "Sleep"})
        self.view.set_sheet(self.sheet, self.ctx)
        self.view.show()
        self.app.processEvents()
        self.doc = {"artwork": {}}
        self.asset = Asset(None, "sprite", "sprite.png", self.path, sheet)
        self.page = QWidget()
        self.addCleanup(self.page.deleteLater)
        self.page.studio = self.view
        self.page.kind = "sprite"
        self.page._asset = {"sprite": self.asset}
        self.page.window = SimpleNamespace(document=self.doc, content_changed=Mock())
        self.page._sync_marks = Mock()

    def group(self, title):
        matches = [a for a in self.ctx.actions if a.name == title]
        self.assertEqual(len(matches), 1, title)
        return matches[0]

    def test_actions_own_exact_stills_and_footprints(self):
        self.assertEqual(self.group("Dress").cells, tuple(range(52, 60)))
        self.assertEqual(self.group("Make tea").poses, ((40, 41), (42, 43)))
        self.assertEqual(self.group("Wedding").cells, (48, 49, 50))
        self.assertFalse(self.group("Wedding").playable)
        self.assertEqual(self.group("Sleep").cells, (51,))
        self.assertEqual(self.group("Transparent").cells, (23,))
        self.assertEqual(set(self.ctx.by_cell), set(range(60)))
        self.assertEqual(self.group("Paint").steps, 4)
        self.assertEqual(self.group("Paint").cells, (16, 17, 18))
        self.assertEqual([a.name for a in self.ctx.by_cell[17]], ["Paint", "Print"])

    def test_shared_occurrence_jump_then_back_restores_iteration_and_filter(self):
        a = self.group("Paint")
        view = self.view
        view.set_filter({17}, "Selected")
        view.play_group(a.id)
        view.seek(3)
        self.assertEqual(view.active_filter, "Selected")
        self.assertEqual(view.current_frame, 17)
        self.assertIn("Paint", view.heading.text())
        view._show_source(17)
        view.set_sheet_view(False)
        self.assertEqual(view.step, 3)
        view.jump.setEditText("Print")
        view._jump_text()
        self.assertEqual(view.action.name, "Print")
        self.assertEqual(view.clip.frames, (17, 19, 17))
        view.jump_back.click()
        self.assertEqual((view.action.id, view.step, view.active_filter), (a.id, 3, "Selected"))
        view.set_sheet_view(True)
        view.select_frame(17, self.group("Print").id)
        view.set_sheet_view(False)
        self.assertTrue(view.grid.viewport().rect().contains(view.grid.frame_rect(17)))
        self.assertEqual(view.action.name, "Print")

    def test_enter_in_dialog_jumps_once_without_triggering_other_controls(self):
        from PySide6.QtWidgets import QVBoxLayout
        dialog = QDialog()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        view = ArtworkStudio("sprite")
        QVBoxLayout(dialog).addWidget(view)
        view.set_sheet(self.sheet, self.ctx)
        dialog.resize(900, 660)
        dialog.show()
        self.app.processEvents()
        view.set_sheet_view(True)
        view.jump.setFocus()
        with patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Rejected) as opened:
            QTest.keyClicks(view.jump.lineEdit(), "Print")
            QTest.keyClick(view.jump.lineEdit(), Qt.Key.Key_Return)
            self.app.processEvents()
            opened.assert_not_called()
        self.assertTrue(view.grid.sheet_view)
        self.assertEqual(view.action.name, "Print")
        self.assertEqual(len(view._history), 1)

    def test_shared_walk_drawing_returns_to_selected_folded_event(self):
        from meetcute_core.sprite_actions import SpriteAction
        event = SpriteAction("scene", "Wave", "Events", ((0,), (2,)))
        view = self.view
        view.set_sheet(self.sheet, replace(self.ctx, reference_actions=(event,)))
        self.assertNotIn(("scene", 0), view.grid.occurrences)
        view.set_sheet_view(True)
        view.select_frame(0, "scene")
        view.set_sheet_view(False)
        self.assertIn(("scene", 0), view.grid.occurrences)
        self.assertTrue(view.grid.viewport().rect().contains(view.grid.frame_rect(0)))

    def test_preview_repeats_only_middle_then_finishes(self):
        asset = {"clips":[{"id":"tea", "name":"Tea", "intro_steps":[{"frame":24},{"frame":25}],
                           "steps":[{"frame":16,"repeat":2},{"frame":4}],
                           "outro_steps":[{"frame":19}], "frame_ms":220,
                           "pixel_offset":[0,3], "laying_down":True}]}
        ctx = build_artwork_context(self.sheet, event_assets=asset)
        self.view.set_sheet(self.sheet,ctx)
        a = ctx.by_id["project:tea"]
        self.assertEqual(a.offset, (0, 3))
        self.assertIn("Lying down",a.flags)
        self.assertEqual(a.cells, (24,25,16,4,19))
        self.assertEqual(a.preview.frames, (24,25,16,16,4,19))
        self.view.play_group(a.id, continuous=True)
        for i in (24,25,16,16,4,16,16,4):
            self.assertEqual(self.view.current_frame, i)
            self.view.advance_frame()
        self.view._finish()
        for i in (16,16,4,19):
            self.assertEqual(self.view.current_frame,i)
            self.view.advance_frame()
        self.assertFalse(self.view.timer.isActive())

    def test_missing_phase_never_plays_a_partial_action(self):
        assets = {"clips":[{"id":"example", "name":"Read", "intro_steps":[{"frame":15}],
                            "steps":[{"frame":17}],"outro_steps":[{"frame":70}]}]}
        ctx = build_artwork_context(self.sheet,event_assets=assets)
        action = ctx.by_id["project:example"]
        self.assertFalse(action.playable)
        self.assertEqual(action.cells,(15,17))
        self.assertIn("#70",action.issues[0])
        self.assertTrue(ctx.by_cell[15][0].playable)

    def test_project_clip_retains_all_phases_on_serialization(self):
        data = {"clips": [{"id": "paint", "name": "Paint", "flip": True, "frame_ms": 275,
                           "intro_steps": [{"frame": 24}], "steps": [{"frame": 17, "repeat": 3}],
                           "outro_steps": [{"frame": 19}], "pixel_offset": [-4, 8],
                           "extend_source_rect": [0, 2], "laying_down": True,
                           "schedule_animation_key": "portrait_paint"}]}
        pack = parse_event_assets(data)
        saved = serialize_event_assets(pack)
        self.assertEqual(pack, parse_event_assets(saved))
        action = build_artwork_context(self.sheet, event_assets=saved).by_id["project:paint"]
        self.assertEqual(action.preview.frames, (24, 17, 17, 17, 19))
        self.assertEqual(action.preview.durations, (275,) * 5)
        self.assertTrue(all(c.flip for c in action.phases))
        self.assertEqual(action.offset, (-4, 8))
        self.assertIn("Lying down", action.flags)

    def test_filtered_composite_review_and_cancel(self):
        view = self.view
        action = self.group("Make tea")
        view.set_filter({41}, "Changes")
        def examine(dialog):
            review = dialog.findChild(ArtworkStudio)
            self.assertIs(review.action, action)
            self.assertTrue(review.show_all.isHidden())
            self.assertEqual(set(review.grid.rects), {40,41,42,43})
            for box in dialog.findChildren(QCheckBox):
                box.setChecked(True)
            return result
        with patch.object(QDialog, "exec", examine):
            result = QDialog.DialogCode.Rejected
            self.assertFalse(review_group(self.page, False, action.id))
            self.assertEqual(self.doc, {"artwork":{}})
            result = QDialog.DialogCode.Accepted
            self.assertEqual(review_group(self.page, False, action.id),[41])
        self.assertEqual(checked_actions(self.doc,self.asset,self.ctx),{action.id})
        self.assertFalse(review_marks(self.doc,self.asset,self.ctx))
        self.assertEqual(view.active_filter, "Changes")

    def test_town_animation_does_not_leak_into_resort_outfit(self):
        assets = {"clips": [{"id": "town", "name": "Read",
                             "steps": [{"frame": 16}, {"frame": 17}]}]}
        doc = {"artwork": {"variants": {"beach": {"sprite": "island.png"}}}}
        town = build_artwork_context(self.sheet, doc, event_assets=assets)
        island = build_artwork_context(self.sheet, doc, event_assets=assets, variant="beach")
        self.assertIn("project:town", town.by_id)
        self.assertNotIn("project:town", island.by_id)
        self.assertEqual(island.by_cell[16][0].name, "Unassigned")

    def test_filtered_neighbor_stays_in_context_and_walks_reset_the_inspector(self):
        view = self.view
        view.set_filter({18}, "Needs review")
        view.play_group(self.group("Paint").id)
        view.set_sheet_view(True)
        view.set_sheet_view(False)
        self.assertEqual(view.active_filter, "Needs review")
        self.assertTrue(view.grid.viewport().rect().contains(view.grid.frame_rect(16)))
        view.play_group(-1)
        self.assertIsNone(view.action)
        self.assertIn("All four walks", view.heading.toolTip())
        view.stop_playback()
        self.assertEqual(view.action.name, "Walk down")

    def test_review_does_not_approve_shared_action_or_adjacent_stills(self):
        record_marks(self.doc,self.asset,self.ctx,[50], "flag")
        self.view.select_frame(52)
        with patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            self.assertEqual(review_group(self.page, False, self.group("Wedding").id),[48,49])
            self.assertEqual(review_group(self.page, False, self.group("Print").id),[17,19])
        self.assertFalse(checked_actions(self.doc,self.asset,self.ctx))

    def test_approval_lifetime_and_previous_ledger(self):
        self.doc["artwork"]["review"]={mark_key(self.asset,self.ctx,30):"flag"}
        record_marks(self.doc,self.asset,self.ctx,[17], "good")
        action = self.group("Print")
        old = animation_key(self.sheet,"default",action)
        new = replace(action,phases=(replace(action.preview,durations=(200,120,120)),))
        self.assertNotEqual(old,animation_key(self.sheet,"default",new))
        self.assertEqual(old,animation_key(self.sheet,"default",replace(action,name="New name")))
        ctx = replace(self.ctx, clips=tuple(new.preview if c is action.preview else c for c in self.ctx.clips))
        self.assertEqual(review_marks(self.doc,self.asset,ctx),{30:"flag",17:"good"})

    def test_stale_metadata_and_name_collisions(self):
        record = store_groups("sprite.png",self.sheet,[{"id":"mine","name":"Print","poses":[[16],[19]]}])
        doc = {"artwork":{"sprite":record}}
        original = deepcopy(doc)
        ctx = replace(build_artwork_context(self.sheet,doc),clips=self.ctx.clips)
        self.assertEqual(len([a for a in ctx.actions if a.name=="Print"]),2)
        self.assertEqual(ctx.by_id["manual:mine"].cells,(16,19))
        self.assertFalse(build_artwork_context(replace(self.sheet,source_sha256="new"),doc).manual_groups)
        self.assertEqual(original,doc)
