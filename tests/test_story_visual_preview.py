"""Director's Stage artwork loading, overlays, and non-destructive preview behavior."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from pathlib import Path
import tempfile
from unittest.mock import patch

from PIL import Image, ImageDraw
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from meetcute.app import MainWindow
from meetcute.theme import apply_theme
from meetcute_core.projects import new_project
from meetcute_core.romance import new_romance_events
from meetcute_core.story import new_event
from tests.qt_support import QtTestCase


class StoryVisualPreviewTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=settings))
        self.enterContext(patch("meetcute.interior_editor.game_import_settings", return_value=settings))
        self.window = MainWindow(auto_download_icons=False, preload_story=False)
        self.document = new_project()
        self.event = new_event(self.document["character"], "first_meeting")
        self.event["story"]["beats"][0]["text"] = "Welcome, ${sir^ma'am}$ @!$h"
        self.document["character"]["events"] = [self.event]

    def tearDown(self):
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def load(self):
        self.window.load_document(self.document, self.root / "character.json")
        self.window.open_section("story")
        return self.window.story

    def test_project_sprites_and_portrait_load_automatically_into_studio(self):
        art = self.root / "artwork"
        art.mkdir()
        Image.new("RGBA", (64, 416), "#449966").save(art / "sprite.png")
        portrait = Image.new("RGBA", (128, 192), "#113355")
        ImageDraw.Draw(portrait).rectangle((64, 0, 127, 63), fill="#cc6633")
        portrait.save(art / "portrait.png")
        self.document["artwork"] = {"sprite": "artwork/sprite.png", "portrait": "artwork/portrait.png"}
        story = self.load()
        self.assertIn("$npc", story._sprites_qimg)
        self.assertIn("$npc", story._portraits_qimg)
        self.assertEqual(story._sprites_qimg["$npc"].pixelColor(5, 5).name(), "#449966")
        self.assertEqual(story._portraits_qimg["$npc"].pixelColor(70, 10).name(), "#cc6633")
        self.assertFalse(self.window.dirty)

    def test_overlay_and_camera_view_toggles_do_not_dirty_project(self):
        story = self.load()
        story.set_current_step(3)
        before = self.window.project_snapshot()
        story.action_poses_step.act_walkable_tiles.setChecked(True)
        story.act_dialogue_overlay.setChecked(True)
        story.act_cam_view.setChecked(True)
        self.assertTrue(story.canvas.grid_visible)
        self.assertTrue(story.canvas.collision_overlay_visible)
        self.assertTrue(story.canvas.dialogue_overlay_visible)
        self.assertTrue(story.canvas.camera_view)
        story.set_current_step(1)
        story.cast_stage_step.grid_btn.setChecked(True)
        self.assertTrue(story.canvas.grid_visible)
        self.assertFalse(story.canvas.dialogue_overlay_visible)
        self.assertEqual(self.window.project_snapshot(), before)
        self.assertFalse(self.window.dirty)

    def test_minimum_window_hides_redundant_page_header_and_fits_studio(self):
        story = self.load()
        self.window.resize(1020, 700)
        self.window.show()
        self.app.processEvents()
        self.app.processEvents()
        self.assertTrue(self.window.page_header.isHidden())
        self.assertTrue(self.window.title_label.isHidden())
        self.assertTrue(self.window.subtitle.isHidden())
        self.assertTrue(story.step_bar.isVisible())
        self.assertTrue(story.when_where_step.isVisible())
        story.set_current_step(3)
        self.app.processEvents()
        self.assertTrue(story.canvas.isVisible())
        self.assertTrue(story.beat_strip.isVisible())
        self.assertTrue(story.inspector.isVisible())

    def test_preloaded_scenes_can_be_removed_and_restored_with_undo(self):
        document = new_project()
        document["character"]["events"] = new_romance_events(document["character"])
        self.window.load_document(document)
        self.window.open_section("story")
        before = self.window.project_snapshot()
        self.assertEqual(len(self.window.story.events()), 6)
        self.assertEqual(self.window.story.dump()["storyline"]["chapters"], [])
        self.window.story.delete_current_event()
        self.assertEqual(len(self.window.story.events()), 5)
        self.window.project_history.undo()
        self.assertEqual(self.window.project_snapshot(), before)
