"""Heart Events Studio workspace layout, Focus Stage, and life/designer wiring."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from copy import deepcopy
from pathlib import Path
import tempfile
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from meetcute.app import MainWindow, SECTION_INDEX
from meetcute.theme import apply_theme
from meetcute_core.projects import new_project
from meetcute_core.story import new_relationship
from tests.qt_support import QtTestCase


class StoryWorkspaceTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=settings))
        self.enterContext(patch("meetcute.interior_editor.game_import_settings", return_value=settings))
        self.window = MainWindow(auto_download_icons=False)
        self.window.resize(1440, 900)
        self.window.show()
        self.window.open_section("story")
        self.story = self.window.story
        self.settle()

    def settle(self):
        for _ in range(4):
            self.app.processEvents()

    def tearDown(self):
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_responsive_modes_and_focus_stage_toggle_sidebar_cleanly(self):
        self.assertEqual(self.story.layout_mode, "wide")
        self.assertTrue(self.window.sidebar_visible())
        self.story.toggle_focus_stage()
        self.settle()
        self.assertFalse(self.window.sidebar_visible())
        self.assertTrue(self.story.focus_stage_btn.isChecked())
        self.window._toggle_focus_stage_shortcut()
        self.settle()
        self.assertTrue(self.window.sidebar_visible())
        self.assertFalse(self.story.focus_stage_btn.isChecked())

        self.window.resize(1020, 700)
        self.story.set_current_step(3)
        self.settle()
        self.assertIn(self.story.layout_mode, ("medium", "compact", "wide"))
        self.assertTrue(self.story.canvas.isVisible())
        self.assertTrue(self.window.page_header.isHidden())

    def test_open_designer_and_life_signals_wire_cleanly_in_main_window(self):
        self.story.openDesignerRequested.emit("Draft a cozy 4-heart event.")
        self.assertFalse(self.window.designer.isHidden())
        self.assertEqual(self.window.designer.input.toPlainText(), "Draft a cozy 4-heart event.")

        ev_id = self.story.current_event().id
        self.story.addLifeRuleRequested.emit("dialogues", ev_id)
        self.assertEqual(self.window.stack.currentIndex(), SECTION_INDEX["dialogue"])
        self.assertEqual(self.window.dialogue_tabs.currentIndex(), 1)
        rule = self.window.life.editors["dialogues"].records[-1]
        self.assertEqual(rule["conditions"]["after_event_id"], ev_id)

        self.window.open_section("story")
        self.story.openLifeRuleRequested.emit("dialogues", rule["id"])
        self.assertEqual(self.window.stack.currentIndex(), SECTION_INDEX["dialogue"])
        self.assertEqual(self.window.life.editors["dialogues"].records[self.window.life.editors["dialogues"].current]["id"], rule["id"])

    def test_saved_relationship_issue_preserves_data_and_shows_status_message(self):
        document = self.window.project_snapshot()
        relationship = new_relationship()
        relationship["story"]["boundaries"] = "An authored boundary."
        document["character"]["relationships"] = [relationship]
        self.window.load_document(document)
        self.window.open_section("story")
        before = deepcopy(self.window.project_snapshot())
        self.window.story.open_issue("relationships.0.story.boundaries")
        self.settle()
        self.assertIn("preserved", self.window.statusBar().currentMessage())
        self.assertEqual(self.window.project_snapshot(), before)

    def test_empty_milestone_gallery_creates_scene_only_on_explicit_action(self):
        self.window.load_document(new_project())
        self.window.open_section("story")
        self.story.ribbon.milestone_buttons[8].click()
        self.settle()
        self.assertEqual(self.story.events(), [])
        self.assertIs(self.story.main_stack.currentWidget(), self.story.empty_gallery)
        created = self.story.create_blank_event(8)
        self.assertIsNotNone(created)
        self.assertEqual(len(self.story.events()), 1)
        self.assertEqual(self.story.events()[0].hearts, 8)
        self.assertIs(self.story.main_stack.currentWidget(), self.story.workspace_stack)
