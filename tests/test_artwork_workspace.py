"""Integration checks for the studio and its commit boundaries."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QSpinBox

from meetcute.app import MainWindow
from meetcute.artwork_changes import ChangeDialog, confirm_changes
from meetcute.artwork_confirmation import ArtworkConfirmation
from meetcute.artwork_library import review_marks
from meetcute.pixel_painter import PixelPainterDialog
from meetcute.theme import apply_theme
from meetcute_core.projects import load_project, resolve_artwork
from tests.qt_support import QtTestCase
from tests.test_artwork_painting import dot


class WorkspaceTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.project = self.folder / "test" / "character.json"
        self.window = MainWindow()
        self.addCleanup(self.dispose)
        self.errors = self.enterContext(patch.object(self.window, "show_error"))
        self.assertTrue(self.window.save_to(self.project))
        self.page = self.window.artwork
        self.window.show_workspace()
        self.window.open_section("artwork")
        self.window.resize(1512, 949)
        self.window.show()
        self.sprite = self.png("base", (64, 480))
        self.assertTrue(self.page.import_sheet_file("sprite", self.sprite))
        self.base = self.window.document["artwork"]["sprite"]
        self.app.processEvents()

    def dispose(self):
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()

    def png(self, stem, size):
        path = self.folder / (stem + ".png")
        with Image.new("RGBA", size, (93, 110, 122, 255)) as image:
            image.save(path)
        return path

    def test_gallery_sheet_and_outfit_changes_have_no_project_side_effects(self):
        page = self.page
        page.select_appearance("beach")
        page.import_sheet_file("sprite", self.png("short", (64, 160)))
        page.select_appearance()
        before = deepcopy(self.window.document)
        page.studio.select_frame(37)
        for layout in (True, False):
            page.studio.set_sheet_view(layout)
            self.assertEqual(page.studio.current_frame, 37)
        page.select_appearance("beach")
        self.assertEqual(page.studio.sheet.frame_count, 20)
        self.assertFalse(page.studio.missing_row.isHidden())
        page.studio.back.click()
        self.assertIsNone(page.variant)
        self.assertEqual(page.studio.current_frame, 37)
        page.select_appearance("spring")
        self.assertEqual(page.appearance_tabs.entries[1].detail, "Uses Default")
        self.assertEqual(page.studio.sheet.frame_count, 60)
        page.toggle_focus()
        self.assertFalse(self.window.sidebar_visible())
        page.toggle_focus()
        self.assertEqual(self.window.document, before)

    def test_island_eligibility_is_visible_and_opt_out_persists_without_altering_art(self):
        page = self.page
        page.select_appearance("beach")
        self.assertTrue(page.visits.isHidden())
        page.import_sheet_file("sprite", self.png("beach", (64, 160)))
        self.assertFalse(page.visits.isHidden())
        self.assertTrue(page.visits.isChecked())
        before = deepcopy(self.window.document["artwork"])
        page.visits.click()
        self.assertFalse(page.visits.isChecked())
        self.assertTrue(self.window.save())
        saved = load_project(self.project)
        self.assertFalse(saved["character"]["island_visits"])
        self.assertEqual(saved["artwork"], before)

    def test_proposed_shorter_version_requires_explicit_acknowledgment_and_undo(self):
        page = self.page
        short = self.project.parent / "old.png"
        self.png("old", (64, 416)).replace(short)
        self.base["prepared"] = short.name
        page.refresh()
        self.window.content_changed()
        self.app.processEvents()
        select = page.cards["sprite"]["select"]
        self.assertTrue(select.isVisible())
        self.assertFalse(select.geometry().intersects(page.cards["sprite"]["options"].geometry()))
        d = ChangeDialog(page, None, {"sprite": short}, "Use Prepared")
        self.addCleanup(d.deleteLater)
        diff = d.candidates["sprite"].diff
        self.assertEqual(diff.unchanged, 52)
        self.assertEqual(diff.removed, tuple(range(52, 60)))
        self.assertFalse(d.apply_button.isEnabled())
        d.ack.setChecked(True)
        self.assertTrue(d.apply_button.isEnabled())
        for decision, version in [(QDialog.DialogCode.Rejected, "original"), (QDialog.DialogCode.Accepted, "prepared")]:
            with patch.object(ChangeDialog, "exec", return_value=decision):
                select.setCurrentIndex(select.findData("prepared"))
                select.activated.emit(select.currentIndex())
            self.assertEqual(select.currentData(), version)
            self.assertEqual(self.base["selected"], version)
        self.window.project_history.undo()
        self.assertEqual(page.studio.sheet.frame_count, 60)

    def test_reject_changed_file_during_review(self):
        proposal = self.png("new", (64, 480))
        before = deepcopy(self.window.document)
        def swap(dialog):
            self.png("new", (64, 128))
            return QDialog.DialogCode.Accepted
        with patch.object(ChangeDialog, "exec", swap):
            self.assertFalse(confirm_changes(self.page, None, {"sprite": proposal}, "Use PNG"))
        self.assertIn("changed", self.errors.call_args.args[1])
        self.assertEqual(before, self.window.document)

    def test_exact_painter_target_and_cancel_review_preserve_live_painting(self):
        page = self.page
        page.select_appearance("spring")
        page.studio.select_frame(37)
        before = deepcopy(self.window.document)
        def paint(dialog):
            self.assertEqual(dialog.canvas.active_frame, 37)
            dot(dialog.document, 18, 292)
            with patch.object(ChangeDialog, "exec", return_value=QDialog.DialogCode.Rejected):
                self.assertFalse(dialog.save())
            self.assertTrue(dialog.document.modified)
            self.assertEqual(before, self.window.document)
            with patch.object(ChangeDialog, "exec", return_value=QDialog.DialogCode.Accepted):
                self.assertTrue(dialog.save())
            return QDialog.DialogCode.Accepted
        with patch.object(PixelPainterDialog, "exec", paint):
            page.studio.paint_button.click()
        self.assertEqual(page.artwork_set()["sprite"]["selected"], "painted")
        self.assertEqual(self.base, before["artwork"]["sprite"])
        self.assertEqual(self.sprite.read_bytes(), resolve_artwork(self.window.document, self.project, "sprite").read_bytes())
        self.window.project_history.undo()
        self.assertFalse(page.artwork_set().get("sprite"))

    def test_independent_copy_and_reset_keep_source_and_marks(self):
        page = self.page
        page.studio.select_frame(37)
        page.mark_current("flag")
        page.select_appearance("winter")
        with patch("meetcute.artwork_page.choose_outfit", return_value={"sprite": page.library.get(None, "sprite")}), \
                patch.object(ChangeDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            page.create_outfit()
        self.assertIsNot(self.base, page.artwork_set()["sprite"])
        self.assertEqual(page.appearance_tabs.entries[4].detail, "Sprites only")
        self.assertFalse(page.studio.marks)
        page.remove("sprite")
        self.assertEqual(page.studio.marks[37], "flag")
        self.assertTrue(self.window.save())
        reloaded = load_project(self.project)
        self.assertEqual(review_marks(reloaded, page.library.get(None, "sprite"), page.studio.context), {37: "flag"})

    def test_beach_blank_and_portrait_editor_use_actual_sizes(self):
        page = self.page
        page.import_sheet_file("portrait", self.png("hd", (1024, 2560)))
        page.select_kind("portrait")
        page.studio.select_frame(8)
        self.assertFalse(page.cards["portrait"]["prepare"].isVisible())
        targets = []
        def inspect(dialog):
            targets.append((dialog.canvas.active_frame, dialog.document.frame_size, dialog.document.height))
            return QDialog.DialogCode.Rejected
        with patch.object(PixelPainterDialog, "exec", inspect):
            page.paint("portrait", review=True)
            page.select_appearance("beach")
            page.paint("sprite", review=True, blank=True)
        self.assertEqual(targets, [(8, (512, 512), 2560), (0, (16, 32), 128)])
        self.assertFalse(page.artwork_set())

    def test_group_review_retains_flags_mapping_and_playtest_are_explicit(self):
        page = self.page
        page.mark_current("flag")
        with patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            page.confirm_group(True)
        self.assertEqual(len(page.studio.marks), 60)
        self.assertEqual(page.studio.marks[0], "flag")
        self.assertEqual(page.studio.marks[1], "good")
        def configure(d):
            d.findChild(QSpinBox).setValue(35)
            return QDialog.DialogCode.Accepted
        with patch.object(QDialog, "exec", configure):
            page.kiss_settings()
        self.assertEqual(self.window.document["character"]["kiss_sprite_index"], 35)
        def playtest(d):
            d.finish_action = ("test",)
            return QDialog.DialogCode.Accepted
        with patch.object(ArtworkConfirmation, "exec", playtest):
            page.review_all()
        self.assertEqual(self.window.playtest.current_test, "artwork")
        self.assertTrue(self.window.save())
        self.assertEqual(load_project(self.project)["character"]["kiss_sprite_index"], 35)
        self.errors.assert_not_called()

    def test_single_primary_cta_across_partial_and_complete_artwork_states(self):
        page = self.page
        # 1. Partial state (sprite loaded, portrait missing): at most 1 visible primary CTA on either tab
        for kind in ("sprite", "portrait"):
            page.select_kind(kind)
            self.app.processEvents()
            visible_primaries = [
                b.text() for b in page.findChildren(QPushButton)
                if b.isVisible() and b.objectName() == "primary"
            ]
            self.assertEqual(len(visible_primaries), 1, f"kind={kind}: {visible_primaries}")

        # 2. Complete state (both sprite and portrait loaded): ONLY review_button is primary
        self.assertTrue(page.import_sheet_file("portrait", self.png("portrait-primary", (128, 192))))
        for kind in ("sprite", "portrait"):
            page.select_kind(kind)
            self.app.processEvents()
            visible_primaries = [
                b.text() for b in page.findChildren(QPushButton)
                if b.isVisible() and b.objectName() == "primary"
            ]
            self.assertEqual(page.review_button.objectName(), "primary")
            self.assertNotEqual(page.studio.paint_button.objectName(), "primary")
            self.assertEqual(len(visible_primaries), 1, f"complete kind={kind}: {visible_primaries}")
        self.errors.assert_not_called()
