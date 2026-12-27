"""Small layout promises that keep the in-game look readable."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QLabel, QSizePolicy, QWidget

from meetcute.app import MainWindow
from meetcute.pixel_widgets import PortraitFrame
from meetcute.theme import apply_theme
from meetcute_core.projects import new_project, save_project
from tests.qt_support import QtTestCase


class ShellPolishTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app, content_root=None)

    def setUp(self):
        self.window = MainWindow()
        self.window.resize(1020, 700)
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()

    def test_a_blank_start_does_not_welcome_back_a_placeholder(self):
        self.assertNotIn("New character's story", self.window.statusBar().currentMessage())

    def test_version_label_is_readable_on_the_wooden_status_bar(self):
        self.assertIn("QStatusBar QLabel#hint", self.app.styleSheet())

    def test_every_sidebar_title_fits_beside_its_heart(self):
        navigation = self.window.navigation
        metrics = navigation.fontMetrics()
        room = navigation.viewport().width() - navigation.iconSize().width() - 24 - 34
        for row in range(navigation.count()):
            text = navigation.item(row).text()
            self.assertLessEqual(metrics.horizontalAdvance(text), room, text)

    def test_primary_actions_use_short_labels(self):
        self.assertEqual(self.window.save_button.text(), "Save")

    def test_sidebar_footer_wraps_instead_of_clipping(self):
        sidebar = self.window.findChild(QWidget, "sidebar")
        footer = [label for label in sidebar.findChildren(QLabel) if "stay on your computer" in label.text()]
        self.assertEqual(len(footer), 1)
        self.assertTrue(footer[0].wordWrap())

    def test_home_selection_buttons_keep_their_labels_at_minimum_size(self):
        self.window.open_section("home")
        for _ in range(5):
            self.app.processEvents()
        editor = self.window.world.interior_editor
        self.assertIsNotNone(editor)
        for widget in (editor.rotate_button, editor.duplicate_button, editor.remove_button,
                       editor.paint_button, editor.original_button):
            if widget.isVisible():
                self.assertGreaterEqual(widget.width(), widget.sizeHint().width(), widget.text())

    def test_dialogue_fits_the_minimum_window_without_sideways_scrolling(self):
        self.window.open_section("dialogue")
        for _ in range(5):
            self.app.processEvents()
        scroll = self.window.dialogue_tabs.widget(0)
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)

    def test_overview_fits_the_minimum_window_without_sideways_scrolling(self):
        self.window.open_section("overview")
        for _ in range(5):
            self.app.processEvents()
        self.assertEqual(self.window.section_pages["overview"].horizontalScrollBar().maximum(), 0)
        status = self.window.overview.step_status["identity"]
        self.assertGreaterEqual(status.width(), status.fontMetrics().horizontalAdvance("1 of 8 everyday lines"))

    def test_character_card_uses_new_section_names_and_wraps_its_badge(self):
        identity = self.window.identity
        self.assertIn("Portraits & sprites", identity.portrait.empty_text)
        self.assertTrue(identity.profile_romance.wordWrap())

    def test_portrait_frames_do_not_stretch(self):
        frame = PortraitFrame(64)
        self.addCleanup(frame.deleteLater)
        self.assertEqual(frame.sizePolicy().verticalPolicy(), QSizePolicy.Policy.Fixed)
        self.assertEqual(frame.sizePolicy().horizontalPolicy(), QSizePolicy.Policy.Fixed)

    def test_conversation_tabs_compact_mode_fits_without_overflow_at_1020_dock_open(self):
        self.window.set_sidebar_visible(True, remember=False)
        self.window.designer.setVisible(True)
        self.window.open_section("dialogue")
        self.window.resize(1020, 700)
        for _ in range(6):
            self.app.processEvents()

        tabs = self.window.dialogue_tabs
        tb = tabs.tabBar()
        self.assertEqual(tabs.objectName(), "conversationTabs")
        self.assertTrue(bool(tabs.property("compact")))
        self.assertEqual(
            [tb.tabText(i) for i in range(tb.count())],
            ["Daily", "Story", "Spouse", "Gifts", "Movies"],
        )
        total_w = max(tb.tabRect(i).right() + 1 for i in range(tb.count()))
        self.assertLessEqual(tb.sizeHint().width(), 340)
        self.assertLessEqual(total_w, 340)
        self.assertLessEqual(total_w, tabs.width())

        # Widening with dock closed restores full titles cleanly
        self.window.designer.setVisible(False)
        self.window.resize(1400, 800)
        for _ in range(6):
            self.app.processEvents()
        self.assertFalse(bool(tabs.property("compact")))
        self.assertEqual(tb.tabText(0), "Everyday dialogue")

    def test_startup_with_project_path_loads_once_and_defers_hidden_maps(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = new_project()
            doc["character"].update(id="maren", name="Maren", internal_name="Maren")
            proj_path = save_project(doc, Path(tmp) / "maren" / "character.json")

            with (
                patch.object(MainWindow, "load_document", wraps=MainWindow.load_document, autospec=True) as spy_load,
                patch("meetcute.routine.studio_page.load_route_map", return_value={"image": None, "note": ""}) as spy_route,
                patch("meetcute.events.studio_page.StageCanvas.load_map_async") as spy_story_map,
            ):
                win = MainWindow(path=proj_path, auto_download_icons=False, preload_story=True)
                try:
                    self.app.processEvents()
                    self.assertEqual(spy_load.call_count, 1)
                    self.assertEqual(win.document["character"]["name"], "Maren")
                    self.assertEqual(spy_route.call_count, 0)
                    self.assertEqual(spy_story_map.call_count, 0)

                    # Data APIs stay consistent before hidden maps flush
                    self.assertIn("events", win.story.dump())
                    self.assertIn("routine", win.routine.dump_character_updates())
                    self.assertEqual(win.routine.workspace_context_fragment()["routine_mode"], "daily")

                    # Opening Routine flushes its deferred map decode
                    win.open_section("schedule")
                    self.app.processEvents()
                    self.assertGreaterEqual(spy_route.call_count, 1)

                    # Opening Story flushes its deferred map & artwork cleanly
                    win.open_section("story")
                    self.app.processEvents()
                    self.assertIsNone(win.story._deferred_map_ref)
                    self.assertFalse(win.story._deferred_artwork_load)
                finally:
                    win.dirty = False
                    win.close()
                    win.deleteLater()
                    self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
