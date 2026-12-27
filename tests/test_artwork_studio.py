"""Interactive art workspace tests use synthetic sheets. No project is required."""
from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QStyleOptionButton

from meetcute.artwork_studio import ArtworkStudio
from meetcute.artwork_stage import ExpandedStage, PreviewSequenceEditor
from meetcute.theme import apply_theme
from meetcute_core.artwork_context import ArtworkClip, ArtworkUse, build_artwork_context
from meetcute_core.artwork_review import load_review_sheet
from tests.qt_support import QtTestCase


class ArtworkStudioTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.sheet, self.context = self.sheet_for()
        self.studio = self.make_studio(self.sheet, self.context)
        self.grid = self.studio.grid

    def sheet_for(self, kind="sprite", rows=15, scale=1):
        sprite = kind == "sprite"
        cols = 4 if sprite else 2
        w, h = (16 * scale, 32 * scale) if sprite else (64 * scale, 64 * scale)
        path = self.root / f"{kind}-{rows}-{scale}.png"
        with Image.new("RGBA", (cols * w, rows * h)) as image:
            for i in range(rows * cols):
                if i == (23 if sprite else 9):
                    continue
                x, y = i % cols * w, i // cols * h
                image.paste((i % 256, 125, 28, 255), (x, y, x + w, y + h))
            # A one-pixel feature must survive at the source scale.
            image.putpixel((7, 7), (100, 200, 250, 255))
            image.save(path)
        sheet = load_review_sheet(path, kind, "Default")
        ctx = build_artwork_context(sheet)
        if sprite and rows >= 15:
            poses = ArtworkClip("Two poses", (40, 42), (400, 380), span=2)
            drink = ArtworkClip("Sip", (16, 17, 18, 17), (340, 140, 200, 300))
            vanity = ArtworkClip("Vanity", tuple(range(52, 60)), (900, 240, 350, 180, 650, 250, 500, 430))
            ctx = replace(ctx, clips=ctx.clips + (poses, drink, vanity),
                          labels={**ctx.labels, 37: "Right profile B"},
                          pairs={40: 40, 41: 40, 42: 42, 43: 42})
        return sheet, ctx

    def make_studio(self, sheet, ctx, w=866, h=525):
        view = ArtworkStudio(sheet.kind)
        view.resize(w, h)
        view.set_sheet(sheet, ctx)
        self.addCleanup(view.deleteLater)
        self.addCleanup(view.close)
        view.show()
        self.app.processEvents()
        return view

    def test_gallery_and_sheet_roundtrip(self):
        self.assertEqual(set(self.grid.rects), set(range(60)))
        self.assertTrue(self.grid.viewport().rect().contains(self.grid.frame_rect(15)))
        self.studio.select_frame(37)
        self.assertIn("Right profile B", self.studio.heading.text())
        self.assertIsNone(self.studio.clip)
        self.assertEqual(self.grid.selected_index, 37)
        anchor = self.grid.verticalScrollBar().value()
        self.studio.sheet_button.click()
        self.app.processEvents()
        self.assertEqual(self.studio.current_frame, 37)
        self.assertIn("Row 10 · Column 2", self.studio.source.text())
        self.assertGreaterEqual(self.grid.frame_rect(0).width(), 48)
        self.assertEqual(self.grid.frame_rect(0).right() + 1, self.grid.frame_rect(1).left())
        self.studio.gallery_button.click()
        self.assertEqual(self.grid.verticalScrollBar().value(), anchor)
        self.studio.sheet_button.click()
        self.studio.more.click()
        self.app.processEvents()
        target = self.grid.frame_rect(37)
        self.assertTrue(self.grid.viewport().rect().contains(target))
        QTest.mouseClick(self.grid.viewport(), Qt.MouseButton.LeftButton, pos=target.topRight())
        self.assertEqual(self.studio.current_frame, 37)
        QTest.mouseClick(self.grid.viewport(), Qt.MouseButton.LeftButton, pos=self.grid.frame_rect(38).topLeft())
        self.assertEqual(self.studio.current_frame, 38)
        self.studio.gallery_button.click()
        self.assertEqual(self.grid.selected_index, 38)

    def test_jump_to_number_group_or_source_row(self):
        for text, index in (("37", 37), ("row 10", 36), ("Vanity", 52), ("#34", 34)):
            self.studio.jump.setFocus()
            self.studio.jump.clearEditText()
            QTest.keyClicks(self.studio.jump.lineEdit(), text)
            QTest.keyClick(self.studio.jump.lineEdit(), Qt.Key.Key_Return)
            self.app.processEvents()
            self.assertEqual(self.studio.current_frame, index, text)
            self.assertTrue(self.grid.viewport().rect().contains(self.grid.frame_rect(index)))

    def test_keyboard_and_filter_preserve_physical_indices(self):
        self.studio.set_filter({23, 32, 37, 39, 41}, "Changes")
        self.assertEqual(list(self.grid.rects), [23, 32, 37, 39, 41])
        QTest.keyClick(self.grid, Qt.Key.Key_End)
        self.assertEqual(self.studio.current_frame, 41)
        QTest.keyClick(self.grid, Qt.Key.Key_Left)
        self.assertEqual(self.studio.current_frame, 39)
        QTest.keyClick(self.grid, Qt.Key.Key_Home)
        self.assertEqual(self.studio.current_frame, 23)
        self.assertIn("Transparent", self.grid.accessibleDescription())
        self.studio.set_sheet_view(True)
        self.studio.select_frame(6)
        self.studio.set_sheet_view(False)
        self.assertEqual(len(self.grid.rects), 60)
        self.assertEqual(self.studio.show_all.text(), "Restore filter")
        self.studio.show_all.click()
        self.assertEqual(len(self.grid.rects), 5)
        self.studio.set_sheet_view(True)
        self.studio.set_filter({52}, "Changed")
        self.assertEqual(list(self.grid.rects), [52])
        self.assertEqual(self.studio.current_frame, 52)

    def test_playback_keeps_repeated_occurrences_and_variable_timing(self):
        view = self.studio
        view.select_frame(17)
        view.toggle_play()
        self.assertEqual(view.timer.interval(), 140)
        view.advance_frame()
        view.advance_frame()
        self.assertEqual(view.timer.interval(), 300)
        self.assertEqual(view.step, 3)
        view.play_button.click()
        self.assertFalse(view.timer.isActive())
        view.select_frame(52)
        self.assertEqual(sum(view.clip.durations), 3500)
        view.play_button.click()
        self.assertEqual(view.timer.interval(), 900)
        view.advance_frame()
        self.assertEqual(view.timer.interval(), 240)
        view.rate.click()
        self.assertEqual(view.timer.interval(), 120)
        view.timeline.seek.emit(7)
        self.assertEqual(view.current_frame, 59)
        self.assertFalse(view.timer.isActive())
        view.toggle_play()
        view.hide()
        self.assertFalse(view.timer.isActive())

    def test_all_walks_and_unknown_pose_do_not_reuse_wrong_direction(self):
        view = self.studio
        play_all = next(r for r, index, title in self.grid.players if index == -1)
        QTest.mouseClick(self.grid.viewport(), Qt.MouseButton.LeftButton, pos=play_all.center())
        self.assertTrue(view.all_walks)
        view.advance_frame()
        self.assertEqual(view.current_frame, 1)
        view.select_frame(37)
        view.play_button.click()
        self.assertFalse(view.timer.isActive())
        self.assertFalse(view.all_walks)
        self.assertEqual(view.sequence, [(37, 150)])
        self.assertEqual(view.current_frame, 37)
        self.assertEqual(view.context, self.context)

    def test_joining_on_either_half_and_no_row_crossing(self):
        self.studio.select_frame(41)
        self.assertEqual(self.studio.join_start, 40)
        self.assertEqual(self.studio.current_frame, 41)
        self.studio.join.click()
        self.assertIsNone(self.studio.join_start)
        self.studio.join.click()
        self.assertEqual(self.studio.join_start, 40)
        self.studio.toggle_play()
        self.studio.advance_frame()
        self.assertEqual(self.studio.join_start, 42)
        self.studio.select_frame(47)
        self.studio.toggle_join()
        self.assertIsNone(self.studio.join_start)

    def test_visual_preview_timing_and_cancellation_are_local(self):
        view = self.studio
        view.select_frame(37)
        view.add_to_preview()

        def edit(dialog):
            dialog.duplicate_step()
            dialog.duration.setValue(680)
            dialog.frames.setCurrentIndex(42)
            dialog.up.click()
            dialog.play.click()
            self.assertEqual(dialog.timer.interval(), 680)
            dialog.advance()
            self.assertEqual(dialog.timer.interval(), 150)
            self.assertEqual(dialog.sequence, [(42, 680), (37, 150)])
            dialog.play.click()
            dialog.remove.click()
            self.assertEqual(dialog.sequence, [(42, 680)])
            self.assertFalse(dialog.remove.isEnabled())
            return QDialog.DialogCode.Rejected

        with patch.object(PreviewSequenceEditor, "exec", edit):
            view._edit_preview()
        self.assertEqual(view.sequence, [(37, 150)])

        def accept(dialog):
            dialog.duplicate_step()
            dialog.duration.setValue(740)
            dialog.frames.setCurrentIndex(28)
            return QDialog.DialogCode.Accepted

        with patch.object(PreviewSequenceEditor, "exec", accept):
            view._edit_preview()
        self.assertFalse(view.timer.isActive())
        self.assertEqual(view.sequence, [(37, 150), (28, 740)])
        self.assertEqual(view.clip.source, "Temporary")
        self.assertEqual(view.clip.durations, (150, 740))
        self.assertEqual(view.context, self.context)
        self.assertEqual(view.sheet, self.sheet)

    def test_short_sheet_and_short_reference_never_clamp(self):
        short, ctx = self.sheet_for(rows=5)
        self.studio.select_frame(37)
        self.studio.set_reference(short)
        self.assertEqual(self.studio.current_frame, 37)
        self.assertFalse(self.studio.grab().isNull())
        self.studio.set_sheet(short, ctx, 37)
        self.assertEqual(len(self.grid.rects), 20)
        self.assertTrue(self.studio.missing_row.isVisible())
        self.assertEqual(self.studio.current_frame, 37)
        self.assertTrue(self.studio.paint_button.isHidden() or not self.studio.paint_button.isVisible())
        self.studio.first.click()
        self.assertEqual(self.studio.current_frame, 0)

    def test_marks_and_paint_requests_target_current_index(self):
        seen = []
        view = self.studio
        view.mark_requested.connect(lambda status: seen.append((status, view.current_frame)))
        view.paint_requested.connect(lambda: seen.append(("paint", view.current_frame)))
        view.select_frame(37)
        view.good.click()
        view.paint_button.click()
        self.assertEqual(seen, [("good", 37), ("paint", 37)])
        view.set_marks({i: "good" if i != 57 else "flag" for i in range(60)})
        view.unresolved.click()
        self.assertEqual(view.current_frame, 57)
        self.assertTrue(view.flag.isChecked())
        view.set_read_only()
        self.assertFalse(view.paint_button.isVisible())
        self.assertFalse(view.good.isVisible())

    def test_hd_portraits_render_directly_from_full_source_and_pin_dialogue(self):
        sheet, ctx = self.sheet_for("portrait", rows=5, scale=8)
        uses = {0: (ArtworkUse("First chat", "dialogue", text="Nice to meet you."),)}
        view = self.make_studio(sheet, replace(ctx, uses=uses))
        self.assertEqual(view.pixmap.width(), 1024)
        self.assertEqual(view.pixmap.toImage().pixelColor(7, 7).getRgb(), (100, 200, 250, 255))
        self.assertIn("512 × 512", view.source.text())
        self.assertEqual(view.sample.text(), "Nice to meet you.")
        view.play_button.click()
        view.select_frame(3)
        self.assertEqual(view.sample.text(), "Nice to meet you.")
        self.assertIn("$u", view.info.text())
        dialog = ExpandedStage(view)
        self.addCleanup(dialog.deleteLater)
        dialog.original.click()
        self.assertGreaterEqual(dialog.stage.minimumSize().width(), 512)
        view.select_frame(9)
        self.assertIn("Transparent", view.grid.accessibleDescription())

    def test_small_and_wide_layouts(self):
        self.studio.paint_button.setText("Paint Summer copy")
        for width, height in ((320, 370), (445, 475), (735, 460), (866, 465), (1160, 540)):
            self.studio.resize(width, height)
            self.app.processEvents()
            self.assertEqual(self.studio.width(), width)
            self.assertTrue(self.studio.rect().contains(self.studio.inspector.geometry()))
            self.assertTrue(self.studio.rect().contains(self.studio.gallery.geometry()))
            self.assertGreaterEqual(self.grid.frame_rect(1).width(), 54)
            self.assertEqual(self.grid.horizontalScrollBar().maximum(), 0)
            option = QStyleOptionButton()
            self.studio.paint_button.initStyleOption(option)
            self.assertIn("copy", option.text)
            self.assertEqual(self.studio.paint_button.toolTip(), "Paint Summer copy")
            if width >= 866:
                self.assertTrue(self.grid.viewport().rect().contains(self.grid.frame_rect(15)))

    def test_512_slots_scroll_and_click_final_cell(self):
        sheet, ctx = self.sheet_for(rows=128)
        self.studio.set_sheet(sheet, ctx)
        self.assertEqual(len(self.grid.rects), 512)
        self.studio.set_sheet_view(True)
        QTest.keyClick(self.grid, Qt.Key.Key_End)
        rect = self.grid.frame_rect(511)
        self.assertTrue(self.grid.viewport().rect().contains(rect))
        QTest.mouseClick(self.grid.viewport(), Qt.MouseButton.LeftButton, pos=rect.bottomRight())
        self.assertEqual(self.studio.current_frame, 511)

    def test_automatic_density_and_escape_restore_context(self):
        self.studio.resize(1250, 675)
        self.app.processEvents()
        self.assertEqual(self.grid.gallery_zoom, 3)
        self.assertEqual(self.grid.rows[0], list(range(8)))
        self.studio.less.click()
        self.studio.resize(1290, 665)
        self.app.processEvents()
        self.assertEqual(self.grid.gallery_zoom, 2)
        self.studio.set_reference(self.sheet)
        self.studio.set_sheet_view(True)
        self.studio.toggle_play()
        QTest.keyClick(self.grid, Qt.Key.Key_Escape)
        self.assertFalse(self.studio.timer.isActive())
        self.assertTrue(self.grid.sheet_view)
        QTest.keyClick(self.grid, Qt.Key.Key_Escape)
        self.assertFalse(self.grid.sheet_view)
        self.assertIs(self.studio.reference, self.sheet)
        QTest.keyClick(self.grid, Qt.Key.Key_Escape)
        self.assertIsNone(self.studio.reference)
