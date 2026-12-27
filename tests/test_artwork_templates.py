"""Local reference browsing and safe import, without network or real art."""

import os
import hashlib

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import tempfile
import threading
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QSettings, QThread, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox

from meetcute.app import MainWindow
from meetcute.artwork_templates import ArtworkTemplateDialog
from meetcute.theme import apply_theme
from meetcute_core.projects import ProjectError, import_artwork, load_project, resolve_artwork
from tests.qt_support import QtTestCase


class ArtworkTemplateTests(QtTestCase):
    gui_timeout_seconds = 2.5

    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        apply_theme(cls.application)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="meetcute-template-test-")
        self.root = Path(self.temporary.name)
        self.file = self.root / "project" / "character.json"
        self.dialogs = []
        self.release_events = []
        self.window = MainWindow()
        self.errors = self.enterContext(patch.object(MainWindow, "show_error"))
        self.load = self.enterContext(patch("meetcute.artwork_templates.load_local_artwork"))
        self.load.side_effect = AssertionError("Test must explicitly provide a synthetic import")
        self.exports = self.root / "patch export"
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=self.settings))
        self.template = {
            "id": "abigail",
            "name": "Abigail",
            "portrait": self.make_png("reference-portraits.png", (128, 320)),
            "sprite": self.make_png("reference-sprites.png", (64, 448)),
            "provider": "local-content-patcher",
            "source_name": "Content Patcher export",
            "source_url": "https://github.com/Pathoschild/StardewMods/blob/develop/ContentPatcher/docs/author-guide/troubleshooting.md#export",
            "attribution": "Game artwork © ConcernedApe; active mods may include other creators' artwork.",
            "source": {"modified_game_possible": True},
        }
        for kind, asset in (("portrait", "Portraits/Abigail"), ("sprite", "Characters/Abigail")):
            self.template[kind + "_source"] = {"asset": asset, "sha256": hashlib.sha256(self.template[kind].read_bytes()).hexdigest()}

    def tearDown(self):

        for release in self.release_events:
            release.set()
        for dialog in reversed(self.dialogs):
            if dialog.worker is not None:
                dialog.reject()
                self.wait_until(lambda d=dialog: d.worker is None)
            dialog.close()
            dialog.deleteLater()
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()
        self.application.processEvents()
        self.temporary.cleanup()

    def make_png(self, name, dimensions, color=(160, 90, 140, 255)):
        path = self.root / name
        with Image.new("RGBA", dimensions, color) as image:
            image.save(path)
        return path

    def make_dialog(self):
        dialog = ArtworkTemplateDialog("Winter", self.window.artwork)
        dialog.game_source.folder.setText(str(self.exports))
        self.dialogs.append(dialog)
        return dialog

    def click_load(self, dialog):
        QTest.mouseClick(dialog.load_button, Qt.MouseButton.LeftButton)
        self.wait_until(lambda: dialog.worker is None)

    def add_original_artwork(self):
        self.assertTrue(self.window.save_to(self.file))
        for kind, dimensions in (("portrait", (128, 192)), ("sprite", (64, 416))):
            path = self.make_png(f"original-{kind}.png", dimensions, (30, 80, 130, 255))
            relative = import_artwork(path, self.file, kind)
            self.window.document["artwork"][kind] = {
                "original": relative, "prepared": None, "selected": "original",
            }
        self.window.artwork.refresh()
        self.window.dirty = False

    def test_opening_reference_dialog_does_not_read_exports(self):
        before = deepcopy(self.window.document)
        dialog = self.make_dialog()
        self.application.processEvents()
        self.load.assert_not_called()
        self.assertIsNone(dialog.loaded)
        self.assertIsNone(dialog.worker)
        self.assertFalse(dialog.use_button.isEnabled())
        self.assertIn("ConcernedApe", dialog.credit.text())
        self.assertEqual(self.window.document, before)
        self.assertFalse(self.exports.exists())

    def test_explicit_load_runs_off_gui_thread_and_preview_does_not_change_project(self):
        before = deepcopy(self.window.document)
        before_dirty = self.window.dirty
        threads = []

        def load(*args, **kwargs):
            threads.append(QThread.currentThread())
            return self.template

        self.load.side_effect = load
        dialog = self.make_dialog()
        self.click_load(dialog)
        self.load.assert_called_once()
        self.assertEqual(self.load.call_args.args[1], str(self.exports))
        self.assertIsNot(threads[0], self.application.thread())
        self.assertTrue(callable(self.load.call_args.kwargs["cancelled"]))
        self.assertEqual(dialog.browsers["portrait"].frame_count, 10)
        self.assertEqual(dialog.browsers["sprite"].frame_count, 56)
        self.assertTrue(dialog.use_button.isEnabled())
        self.assertIn(self.template["source_url"], dialog.sources.text())
        self.assertTrue(dialog.sources.openExternalLinks())
        self.assertIn("ConcernedApe", dialog.credit.text())
        dialog.browsers["portrait"].select_frame(7)
        dialog.browsers["sprite"].select_frame(35)
        dialog.reject()
        self.assertEqual(self.window.document, before)
        self.assertEqual(self.window.dirty, before_dirty)
        self.assertIsNone(self.window.project_file)
        self.errors.assert_not_called()

    def test_switching_character_requires_load_and_only_imports_artwork(self):
        self.add_original_artwork()
        self.window.document["character"].update({"name": "Juniper", "gender": "Female", "pronouns": "she/her"})
        self.window.load_document(self.window.document, self.file)
        before = deepcopy(self.window.document)
        elliott = {
            "id": "elliott", "name": "Elliott",
            "portrait": self.make_png("elliott-reference-portraits.png", (128, 256), (60, 120, 170, 255)),
            "sprite": self.make_png("elliott-reference-sprites.png", (64, 416), (60, 120, 170, 255)),
            "provider": "local-content-patcher", "source_name": "Content Patcher export",
            "source_url": self.template["source_url"],
            "attribution": self.template["attribution"],
            "source": {"modified_game_possible": True},
        }
        for kind, asset in (("portrait", "Portraits/Elliott"), ("sprite", "Characters/Elliott")):
            elliott[kind + "_source"] = {"asset": asset, "sha256": hashlib.sha256(elliott[kind].read_bytes()).hexdigest()}
        self.enterContext(patch("meetcute.artwork_templates.LOCAL_TEMPLATES", {
            "abigail": self.template, "elliott": elliott,
        }))
        self.load.side_effect = [self.template, elliott]
        dialog = self.make_dialog()
        self.assertEqual(dialog.load_button.text(), "Load template")
        self.assertIn("Content Patcher export", dialog.source_info.text())
        self.click_load(dialog)
        self.assertTrue(dialog.use_button.isEnabled())

        dialog.character.setCurrentIndex(dialog.character.findData("elliott"))
        self.assertEqual(self.load.call_count, 1)
        self.assertIsNone(dialog.loaded)
        self.assertFalse(dialog.use_button.isEnabled())
        self.assertEqual(dialog.browsers["portrait"].frame_count, 0)
        self.assertEqual(dialog.browsers["sprite"].frame_count, 0)
        self.assertIn("Source: Content Patcher export", dialog.source_info.text())
        self.assertIn("ConcernedApe", dialog.credit.text())
        self.assertIn(elliott["source_url"], dialog.sources.text())
        self.assertNotIn("Wiki", dialog.sources.text())
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertEqual(self.window.document, before)

        self.click_load(dialog)
        self.assertEqual(self.load.call_count, 2)
        self.assertEqual(self.load.call_args.args[0], "elliott")
        self.assertIs(dialog.loaded, elliott)
        self.assertTrue(dialog.use_button.isEnabled())
        self.assertEqual(dialog.browsers["portrait"].frame_count, 8)
        self.assertEqual(dialog.browsers["sprite"].frame_count, 52)
        self.assertEqual(self.window.document, before)
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertTrue(self.window.artwork.apply_template(dialog.loaded))
        self.assertEqual(self.window.document["character"], before["character"])
        for kind in ("portrait", "sprite"):
            record = self.window.document["artwork"][kind]
            self.assertEqual(record["source"]["provider"], "local-content-patcher")
            self.assertEqual(record["source"]["source_name"], "Content Patcher export")
            self.assertEqual(record["source"]["attribution"], elliott["attribution"])
            self.assertEqual(record["source"]["template"], "elliott")
            self.assertEqual(resolve_artwork(self.window.document, self.file, kind).read_bytes(), elliott[kind].read_bytes())
            caption = self.window.artwork.cards[kind]["info"].text()
            self.assertIn("ConcernedApe", caption)
            self.assertNotIn("Wiki", caption)
        self.errors.assert_not_called()

    def test_failed_local_load_can_retry_and_cannot_be_used_until_loaded(self):
        self.load.side_effect = [OSError("Export folder unavailable"), self.template]
        dialog = self.make_dialog()
        self.click_load(dialog)
        self.assertIsNone(dialog.loaded)
        self.assertFalse(dialog.use_button.isEnabled())
        self.assertTrue(dialog.load_button.isEnabled())
        self.assertTrue(dialog.character.isEnabled())
        self.assertIn("Export folder unavailable", dialog.status.text())
        self.assertIn("retry", dialog.status.text())
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.click_load(dialog)
        self.assertEqual(self.load.call_count, 2)
        self.assertIs(dialog.loaded, self.template)
        self.assertTrue(dialog.use_button.isEnabled())

    def test_changing_export_folder_clears_the_old_preview(self):
        self.load.side_effect = lambda *args, **kwargs: self.template
        dialog = self.make_dialog()
        self.click_load(dialog)
        self.assertTrue(dialog.use_button.isEnabled())
        dialog.game_source.folder.setText(str(self.root / "another export"))
        self.assertIsNone(dialog.loaded)
        self.assertFalse(dialog.use_button.isEnabled())
        self.assertEqual(dialog.browsers["portrait"].frame_count, 0)
        self.assertEqual(dialog.browsers["sprite"].frame_count, 0)
        self.assertEqual(self.load.call_count, 1)
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)

    def test_cancel_during_load_waits_for_worker_and_ignores_late_result(self):
        entered = threading.Event()
        release = threading.Event()
        self.release_events.append(release)
        cancellations = []

        def load(*args, **kwargs):
            entered.set()
            if not release.wait(timeout=2):
                raise RuntimeError("Synthetic worker was not released")
            cancellations.append(kwargs["cancelled"]())
            return self.template

        self.load.side_effect = load
        dialog = self.make_dialog()
        dialog.show()
        QTest.mouseClick(dialog.load_button, Qt.MouseButton.LeftButton)
        self.wait_until(entered.is_set)
        self.assertFalse(dialog.use_button.isEnabled())
        self.assertFalse(dialog.game_source.isEnabled())
        cancel = dialog.buttons.button(QDialogButtonBox.StandardButton.Cancel)
        QTest.mouseClick(cancel, Qt.MouseButton.LeftButton)
        self.assertTrue(dialog.closing)
        self.assertIsNotNone(dialog.worker)
        self.assertFalse(dialog.buttons.isEnabled())
        dialog.accept()
        self.assertNotEqual(dialog.result(), QDialog.DialogCode.Accepted)
        release.set()
        self.wait_until(lambda: dialog.worker is None)
        self.assertEqual(cancellations, [True])
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertFalse(dialog.isVisible())
        self.assertIsNone(dialog.loaded)
        self.assertEqual(dialog.browsers["portrait"].frame_count, 0)
        self.assertEqual(dialog.browsers["sprite"].frame_count, 0)

    def test_use_imports_both_sheets_into_selected_appearance_and_retains_credit(self):
        self.add_original_artwork()
        original = deepcopy(self.window.document)
        source_bytes = {kind: self.template[kind].read_bytes() for kind in ("portrait", "sprite")}
        self.window.artwork.select_appearance("winter")
        self.assertTrue(self.window.artwork.apply_template(self.template))
        self.assertEqual(self.window.document["character"], original["character"])
        for kind in ("portrait", "sprite"):
            self.assertEqual(self.window.document["artwork"][kind], original["artwork"][kind])
            record = self.window.document["artwork"]["variants"]["winter"][kind]
            self.assertEqual(record["selected"], "original")
            self.assertEqual(record["source"], {
                "provider": "local-content-patcher", "template": "abigail",
                "url": self.template["source_url"],
                "source_name": "Content Patcher export", "attribution": self.template["attribution"],
                "modified_game_possible": True,
                **self.template[kind + "_source"],
            })
            imported = resolve_artwork(self.window.document, self.file, kind, variant="winter")
            self.assertEqual(imported.read_bytes(), source_bytes[kind])
            self.assertNotEqual(imported.resolve(), self.template[kind].resolve())
            self.assertEqual(self.template[kind].read_bytes(), source_bytes[kind])
            self.assertIn("ConcernedApe", self.window.artwork.cards[kind]["info"].text())
        self.assertTrue(self.window.dirty)
        self.assertTrue(self.window.save())
        saved = load_project(self.file)
        self.assertEqual(saved["artwork"], self.window.document["artwork"])
        self.errors.assert_not_called()

    def test_second_import_failure_keeps_both_existing_records_and_originals(self):
        self.add_original_artwork()
        before = deepcopy(self.window.document)
        originals = {
            kind: resolve_artwork(before, self.file, kind).read_bytes()
            for kind in ("portrait", "sprite")
        }

        def fail_sprite(source, project_file, kind):
            if kind == "sprite":
                raise ProjectError("Synthetic second import failure")
            return import_artwork(source, project_file, kind)

        with patch("meetcute.artwork_page.import_artwork", side_effect=fail_sprite) as imports:
            self.assertFalse(self.window.artwork.apply_template(self.template))
        self.assertEqual(imports.call_count, 2)
        self.assertEqual(self.window.document, before)
        self.assertFalse(self.window.dirty)
        for kind, payload in originals.items():
            self.assertEqual(resolve_artwork(self.window.document, self.file, kind).read_bytes(), payload)
        self.errors.assert_called_once_with("Could not use template", "Synthetic second import failure")

    def test_reexported_artwork_requires_reload_before_use(self):
        self.add_original_artwork()
        before = deepcopy(self.window.document)
        with Image.new("RGBA", (128, 320), (20, 50, 190, 255)) as changed:
            changed.save(self.template["portrait"])
        self.assertFalse(self.window.artwork.apply_template(self.template))
        self.assertEqual(self.window.document, before)
        self.assertFalse(self.window.dirty)
        self.errors.assert_called_once()
        self.assertIn("changed after preview", self.errors.call_args.args[1])

    def test_replacement_upload_retains_previous_source_without_claiming_its_authorship(self):
        self.add_original_artwork()
        self.assertTrue(self.window.artwork.apply_template(self.template))
        previous_source = deepcopy(self.window.document["artwork"]["portrait"]["source"])
        replacement = self.make_png("replacement.png", (128, 192), (40, 160, 70, 255))
        with patch("meetcute.artwork_page.QFileDialog.getOpenFileName", return_value=(str(replacement), "PNG artwork (*.png)")):
            self.window.artwork.upload("portrait")
        record = self.window.document["artwork"]["portrait"]
        self.assertNotIn("source", record)
        self.assertEqual(record["source_history"], [previous_source])
        self.assertIn("Previous sheet's source", self.window.artwork.cards["portrait"]["info"].text())
        self.assertEqual(resolve_artwork(self.window.document, self.file, "portrait").read_bytes(), replacement.read_bytes())
        self.assertTrue(self.window.save())
        self.assertEqual(load_project(self.file)["artwork"]["portrait"], record)
        with patch("meetcute.artwork_page.QFileDialog.getOpenFileName", return_value=(str(replacement), "PNG artwork (*.png)")):
            self.window.artwork.upload("portrait")
        self.assertEqual(self.window.document["artwork"]["portrait"]["source_history"], [previous_source])
        self.errors.assert_not_called()

    def test_cancelling_project_save_does_not_import_or_change_project(self):
        before = deepcopy(self.window.document)
        with patch.object(self.window, "ensure_saved", return_value=False), \
                patch("meetcute.artwork_page.import_artwork") as imports:
            self.assertFalse(self.window.artwork.apply_template(self.template))
        imports.assert_not_called()
        self.assertEqual(self.window.document, before)
        self.errors.assert_not_called()

    def test_save_png_copy_preserves_source_and_project(self):
        self.add_original_artwork()
        before = deepcopy(self.window.document)
        source = resolve_artwork(before, self.file, "portrait")
        payload = source.read_bytes()
        destination = self.root / "editable portrait"
        with patch("meetcute.artwork_page.QFileDialog.getSaveFileName", return_value=(str(destination), "PNG artwork (*.png)")):
            self.window.artwork.save_png_copy("portrait")
        self.assertEqual(destination.with_suffix(".png").read_bytes(), payload)
        self.assertEqual(source.read_bytes(), payload)
        self.assertEqual(self.window.document, before)
        self.assertFalse(self.window.dirty)
        self.errors.assert_not_called()

    def test_save_png_copy_refuses_to_overwrite_imported_source(self):
        self.add_original_artwork()
        source = resolve_artwork(self.window.document, self.file, "portrait")
        payload = source.read_bytes()
        with patch("meetcute.artwork_page.QFileDialog.getSaveFileName", return_value=(str(source), "PNG artwork (*.png)")):
            self.window.artwork.save_png_copy("portrait")
        self.assertEqual(source.read_bytes(), payload)
        self.errors.assert_called_once()
        self.assertIn("separate file", self.errors.call_args.args[1])

    def test_save_png_copy_protects_other_kinds_and_appearance_sources(self):
        self.add_original_artwork()
        self.window.artwork.select_appearance("winter")
        self.assertTrue(self.window.artwork.apply_template(self.template))
        self.window.artwork.select_appearance()
        for variant, kind in ((None, "sprite"), ("winter", "portrait"), ("winter", "sprite")):
            with self.subTest(variant=variant, kind=kind):
                source = resolve_artwork(self.window.document, self.file, kind, variant=variant)
                payload = source.read_bytes()
                with patch("meetcute.artwork_page.QFileDialog.getSaveFileName", return_value=(str(source), "PNG artwork (*.png)")):
                    self.window.artwork.save_png_copy("portrait")
                self.assertEqual(source.read_bytes(), payload)
                self.assertIn("separate file", self.errors.call_args.args[1])

    def test_artwork_page_primary_cta_tab_markers_source_history_paint_warning_and_drop(self):
        from PySide6.QtCore import QMimeData, QPoint, QPointF, QUrl, Qt
        from PySide6.QtGui import QDragEnterEvent, QDropEvent
        from PySide6.QtWidgets import QMessageBox
        from meetcute.pixel_painter import PixelPainterDialog
        self.assertTrue(self.window.save_to(self.file))
        page = self.window.artwork
        page.refresh()
        self.assertFalse(page.review_button.isEnabled())
        self.assertEqual(page.cards["portrait"]["upload"].objectName(), "primary")
        self.assertEqual(page.cards["sprite"]["upload"].objectName(), "primary")
        self.assertEqual(page.review_button.objectName(), "")
        # Drag-and-drop PNG onto portrait card
        portrait = self.make_png("drop-portrait.png", (128, 192), (50, 90, 140, 255))
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(portrait))])
        frame = page.cards["portrait"]["frame"]
        enter = QDragEnterEvent(QPoint(10, 10), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(frame, enter)
        self.assertTrue(enter.isAccepted())
        drop = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(frame, drop)
        self.assertTrue(page.review_button.isEnabled())
        self.assertEqual(page.cards["portrait"]["upload"].objectName(), "")
        self.assertEqual(page.cards["sprite"]["upload"].objectName(), "primary")
        # Seasonal tab marker updates when override is applied and source_history is preserved on apply_template
        page.select_appearance("spring")
        self.assertTrue(page.apply_template(self.template))
        spring_index = next(i for i in range(page.appearance_tabs.count()) if page.appearance_tabs.tabData(i) == "spring")
        winter_index = next(i for i in range(page.appearance_tabs.count()) if page.appearance_tabs.tabData(i) == "winter")
        self.assertEqual(page.appearance_tabs.tabText(spring_index), "Spring")
        self.assertEqual(page.appearance_tabs.entries[spring_index].detail, "Both custom")
        self.assertEqual(page.appearance_tabs.tabText(winter_index), "Winter")
        previous_source = deepcopy(self.window.document["artwork"]["variants"]["spring"]["portrait"]["source"])
        second = deepcopy(self.template)
        second["id"] = "haley"
        second["portrait_source"] = {**second["portrait_source"], "asset": "Portraits/Haley"}
        second["sprite_source"] = {**second["sprite_source"], "asset": "Characters/Haley"}
        self.assertTrue(page.apply_template(second))
        self.assertEqual(self.window.document["artwork"]["variants"]["spring"]["portrait"]["source_history"], [previous_source])
        # Painting while Original is selected when a painted version already exists warns first
        record = self.window.document["artwork"]["variants"]["spring"]["portrait"]
        record["painted"] = record["original"]
        record["selected"] = "original"
        page.refresh()
        with patch("meetcute.artwork_page.QMessageBox.question", return_value=QMessageBox.StandardButton.Cancel) as warned, \
                patch.object(PixelPainterDialog, "exec") as painter:
            page.paint("portrait")
        warned.assert_called_once()
        painter.assert_not_called()

    def test_template_dialog_reenables_load_from_empty_game_mode_and_auto_previews_villagers(self):
        with patch("meetcute.artwork_templates.game_connection") as conn, \
                patch("meetcute.artwork_templates.game_villagers", return_value=[]):
            conn.return_value.content_root.return_value = self.root
            dialog = ArtworkTemplateDialog("Default", self.window.artwork)
            self.dialogs.append(dialog)
            self.assertTrue(dialog.game_mode())
            self.assertFalse(dialog.load_button.isEnabled())
            dialog.source_choice.setCurrentIndex(dialog.source_choice.findData("export"))
            self.assertFalse(dialog.game_mode())
            self.assertTrue(dialog.load_button.isEnabled())
        # Auto-preview in game mode cancels in-flight worker cleanly on dropdown switch
        started = threading.Event()
        release = threading.Event()
        self.release_events.append(release)
        second_template = {**self.template, "id": "haley", "name": "Haley"}

        def load_game(content_root, name, destination, *, cancelled=None):
            if name == "Abigail":
                started.set()
                release.wait(timeout=2)
                return self.template
            return second_template

        with patch("meetcute.artwork_templates.game_connection") as conn, \
                patch("meetcute.artwork_templates.game_villagers", return_value=["Abigail", "Haley"]), \
                patch("meetcute.artwork_templates.load_game_artwork", side_effect=load_game):
            conn.return_value.content_root.return_value = self.root
            dialog = ArtworkTemplateDialog("Default", self.window.artwork)
            self.dialogs.append(dialog)
            self.wait_until(started.is_set)
            dialog.character.setCurrentIndex(1)
            self.wait_until(lambda: dialog.worker is None and dialog.loaded is not None)
            self.assertEqual(dialog.loaded["name"], "Haley")
            release.set()
            self.wait_until(lambda: not dialog._has_running_workers())

    def test_template_dialog_unique_subdirs_retiring_accept_guard_find_game_and_single_primary_cta(self):
        # When content_root is None: inline Find Stardew Valley button is visible and only use_button is primary.
        with patch("meetcute.artwork_templates.game_connection") as conn:
            conn.return_value.content_root.return_value = None
            dialog = ArtworkTemplateDialog("Default", self.window.artwork)
            self.dialogs.append(dialog)
            self.assertFalse(dialog.find_game_button.isHidden())
            self.assertEqual(dialog.find_game_button.text(), "Find Stardew Valley…")
            self.assertEqual(dialog.use_button.objectName(), "primary")
            self.assertNotEqual(dialog.load_button.objectName(), "primary")

        # Each GameArtworkLoad request uses a unique subdirectory under temporary.name,
        # and accept() refuses while a retiring worker is still running.
        destinations = []
        started = threading.Event()
        release = threading.Event()
        self.release_events.append(release)
        second_template = {**self.template, "id": "haley", "name": "Haley"}

        def load_game(content_root, name, destination, *, cancelled=None):
            destinations.append(Path(destination))
            if name == "Abigail":
                started.set()
                release.wait(timeout=2)
                return self.template
            return second_template

        with patch("meetcute.artwork_templates.game_connection") as conn, \
                patch("meetcute.artwork_templates.game_villagers", return_value=["Abigail", "Haley"]), \
                patch("meetcute.artwork_templates.load_game_artwork", side_effect=load_game):
            conn.return_value.content_root.return_value = self.root
            dialog = ArtworkTemplateDialog("Default", self.window.artwork)
            self.dialogs.append(dialog)
            self.assertTrue(dialog.find_game_button.isHidden())
            self.wait_until(started.is_set)
            dialog.character.setCurrentIndex(1)
            self.wait_until(lambda: dialog.worker is None and dialog.loaded is not None)
            self.assertTrue(dialog._has_running_workers())
            # accept() must refuse while the retiring worker is still active.
            dialog.accept()
            self.assertNotEqual(dialog.result(), QDialog.DialogCode.Accepted)
            release.set()
            self.wait_until(lambda: not dialog._has_running_workers())
            self.assertEqual(len(destinations), 2)
            self.assertNotEqual(destinations[0], destinations[1])
            self.assertEqual(destinations[0].parent, Path(dialog.temporary.name))
            self.assertEqual(destinations[1].parent, Path(dialog.temporary.name))
            dialog.accept()
            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_artwork_page_painter_reference_parent_oserror_import_and_sheet_options_style(self):
        from meetcute.pixel_painter import PixelPainterDialog
        self.assertTrue(self.window.save_to(self.file))
        page = self.window.artwork
        # Sheet options uses tactile sheetOptions button instead of borderless quiet text.
        self.assertEqual(page.cards["portrait"]["options"].objectName(), "sheetOptions")
        # import_sheet_file catches OSError cleanly and reports via show_error.
        portrait = self.make_png("oserr-portrait.png", (128, 192), (50, 90, 140, 255))
        with patch("meetcute.artwork_page.import_artwork", side_effect=OSError("disk full")):
            self.assertFalse(page.import_sheet_file("portrait", str(portrait)))
        self.errors.assert_called_once_with("Artwork needs attention", "disk full")
        # Painter reference callback parents ArtworkTemplateDialog to the active PixelPainterDialog with comparison=True.
        captured = {}

        def fake_painter_exec(painter_dialog):
            # Find the "A villager from my game…" action and invoke it while painter_dialog is active.
            with patch("meetcute.artwork_page.ArtworkTemplateDialog") as tpl_cls:
                tpl_inst = tpl_cls.return_value
                tpl_inst.exec.return_value = QDialog.DialogCode.Rejected
                tpl_inst.loaded = None
                for action in painter_dialog.reference_actions:
                    if "villager" in action.text().lower():
                        action.trigger()
                        break
                captured["args"] = tpl_cls.call_args.args
                captured["kwargs"] = tpl_cls.call_args.kwargs
                captured["painter"] = painter_dialog
            return QDialog.DialogCode.Rejected

        with patch.object(PixelPainterDialog, "exec", new=fake_painter_exec):
            page.paint("portrait")
        self.assertIs(captured["args"][1], captured["painter"])
        self.assertTrue(captured["kwargs"].get("comparison"))


if __name__ == "__main__":
    unittest.main()
