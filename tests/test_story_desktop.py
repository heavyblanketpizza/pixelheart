"""Integration coverage for authoring, saving, exporting, and undoing Heart Events Studio v2 scenes."""

import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image
from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtWidgets import QApplication, QListWidgetItem

from meetcute.app import MainWindow, SECTION_INDEX
from meetcute.theme import apply_theme
from meetcute_core.projects import load_project
from meetcute_core.story import event_game_id
from tests.qt_support import QtTestCase


class StoryDesktopTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        apply_theme(cls.application)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="meetcute-story-test-")
        self.root = Path(self.temporary.name)
        self.file = self.root / "project" / "character.json"
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=settings))
        self.enterContext(patch("meetcute.interior_editor.game_import_settings", return_value=settings))
        self.windows = []
        self.error_patch = patch.object(MainWindow, "show_error")
        self.errors = self.error_patch.start()
        self.window = self.make_window()

    def tearDown(self):
        for window in reversed(self.windows):
            window.dirty = False
            window.close()
            window.deleteLater()
        self.application.processEvents()
        self.error_patch.stop()
        self.temporary.cleanup()

    def make_window(self):
        window = MainWindow(auto_download_icons=False, preload_story=False)
        self.windows.append(window)
        return window

    def load_story(self, events=(), relationships=()):
        document = deepcopy(self.window.document)
        document["character"]["events"] = deepcopy(list(events))
        document["character"]["relationships"] = deepcopy(list(relationships))
        self.window.load_document(document)
        self.window.open_section("story")
        if events:
            self.window.story.open_event(events[0]["id"])

    @staticmethod
    def legacy_event(entry_id="river", stage="scene", previous="", relationship=""):
        return {
            "id": entry_id,
            "name": "The river letter",
            "hearts": 4,
            "location": "Town",
            "description": "A quiet conversation by the river.",
            "story": {
                "stage": stage,
                "premise": "A letter arrives.",
                "conflict": "An old friend has stopped writing.",
                "outcome": "They choose to try again.",
                "relationship_id": relationship,
                "previous_event_id": previous,
                "season": "any",
                "weather": "any",
                "time_start": 600,
                "time_end": 1800,
                "music": "none",
                "actors": [
                    {"id": entry_id + "-npc", "name": "$npc", "x": 32, "y": 62, "facing": 2},
                    {"id": entry_id + "-farmer", "name": "farmer", "x": 32, "y": 64, "facing": 0},
                ],
                "beats": [
                    {
                        "id": entry_id + "-line",
                        "kind": "dialogue",
                        "actor": "$npc",
                        "text": "I'll write again tomorrow. 안녕, @.$h",
                    },
                ],
            },
        }

    @staticmethod
    def relationship(entry_id="friendship"):
        return {
            "id": entry_id,
            "name": "A friendship in letters",
            "relation": "Friend",
            "description": "Two people learning to stay in touch.",
            "story": {
                "stage": "idea",
                "target": "farmer",
                "desire": "To be understood.",
                "tension": "They struggle to trust another person.",
                "progression": "They trade letters and meet at the river.",
                "resolution": "They promise to keep writing.",
            },
        }

    def test_readiness_saves_reopens_and_returns_to_draft(self):
        self.load_story(events=[self.legacy_event()])
        story = self.window.story
        story._on_readiness_status_toggled("ready")
        ready = story.dump()["events"][0]
        self.assertEqual(ready["status"], "ready")
        self.assertTrue(self.window.dirty)
        self.assertTrue(self.window.save_to(self.file))

        reopened = self.make_window()
        self.assertTrue(reopened.open_path(self.file))
        self.assertEqual(reopened.story.dump()["events"], [ready])
        self.assertFalse(reopened.dirty)

        reopened.story.open_event(ready["id"])
        reopened.story._on_readiness_status_toggled("draft")
        self.assertEqual(reopened.story.current_event().status, "draft")
        self.assertEqual(reopened.story.current_event().id, ready["id"])
        self.assertTrue(reopened.dirty)
        self.assertTrue(reopened.save())
        self.assertEqual(load_project(self.file)["character"]["events"], reopened.story.dump()["events"])
        self.errors.assert_not_called()

    def test_blank_milestone_develops_into_ready_scene_and_roundtrips(self):
        window = self.window
        window.open_section("story")
        window.story.ribbon.milestone_buttons[6].click()
        ev = window.story.create_blank_event(6)
        self.assertIsNotNone(ev)
        window.story.top_bar.title_edit.setText("A letter at the river")
        window.story.top_bar.title_edit.editingFinished.emit()
        window.story.inspector.dlg_text_edit.setPlainText("I thought you might come back. 안녕, @.$h")
        window.story._on_readiness_status_toggled("ready")
        authored = window.story.dump()["events"][0]
        self.assertEqual(authored["status"], "ready")
        self.assertEqual(authored["hearts"], 6)
        self.assertEqual(authored["scenes"][0]["beats"][0]["anchor"]["text"], "I thought you might come back. 안녕, @.$h")
        self.assertEqual(window.document["character"]["events"][0], authored)
        self.assertTrue(window.save_to(self.file))
        reopened = self.make_window()
        self.assertTrue(reopened.open_path(self.file))
        self.assertEqual(reopened.story.dump()["events"][0], authored)
        self.errors.assert_not_called()

    def test_story_starter_syncs_event_assets_across_save_undo_and_redo(self):
        window = self.window
        window.open_section("story")
        window.story.ribbon.milestone_buttons[4].click()
        before = window.project_snapshot()
        window.story.create_from_starter("rainy_pier_duet")
        self.assertTrue(window.story.event_assets().clips)
        self.assertIn("event_assets", window.document)
        self.assertEqual(len(window.document["event_assets"]["clips"]), 1)
        self.assertTrue(window.save_to(self.file))
        reopened = self.make_window()
        self.assertTrue(reopened.open_path(self.file))
        self.assertEqual(len(reopened.story.event_assets().clips), 1)
        self.assertEqual(reopened.document["event_assets"]["clips"][0]["name"], "Acoustic Guitar")

        # Undo/redo on a fresh starter edit keeps document['event_assets'] in sync
        window.story.create_from_starter("saloon_ensemble_night")
        self.assertEqual(len(window.document["event_assets"]["outfits"]), 1)
        self.assertTrue(window.project_history.undo())
        self.assertEqual(len(window.document["event_assets"]["outfits"]), 0)
        self.assertTrue(window.project_history.redo())
        self.assertEqual(len(window.document["event_assets"]["outfits"]), 1)
        self.assertNotEqual(window.project_snapshot(), before)
        self.errors.assert_not_called()

    def test_legacy_notes_and_relationships_survive_v2_migration_and_edits(self):
        legacy = self.legacy_event(relationship="friendship")
        rel = self.relationship()
        self.load_story(events=[legacy], relationships=[rel])
        story = self.window.story
        story.top_bar.title_edit.setText("A promise beneath the trees")
        story.top_bar.title_edit.editingFinished.emit()
        dumped = story.dump()
        ev = dumped["events"][0]
        self.assertEqual(ev["name"], "A promise beneath the trees")
        self.assertEqual(ev["notes"]["premise"], "A letter arrives.")
        self.assertEqual(ev["notes"]["conflict"], "An old friend has stopped writing.")
        self.assertEqual(ev["notes"]["outcome"], "They choose to try again.")
        self.assertEqual(dumped["relationships"], [rel])

    def test_duplicate_event_creates_fresh_id_and_draft_copy(self):
        self.load_story(events=[self.legacy_event()])
        story = self.window.story
        story._on_readiness_status_toggled("ready")
        orig_id = story.current_event().id
        story.duplicate_current_event()
        self.assertEqual(len(story.events()), 2)
        dup = story.current_event()
        self.assertNotEqual(dup.id, orig_id)
        self.assertEqual(dup.status, "draft")

    def test_issue_navigation_opens_target_event_and_beat_without_modal_block(self):
        first = self.legacy_event(entry_id="first")
        second = self.legacy_event(entry_id="second")
        second["hearts"] = 6
        self.load_story(events=[first, second])
        self.window.open_section("export")
        item = QListWidgetItem("Check step 1")
        item.setData(Qt.ItemDataRole.UserRole, {"field": "events.1.scenes.0.beats.0.anchor.text"})
        self.window.export_page.open_issue(item)
        self.assertEqual(self.window.stack.currentIndex(), SECTION_INDEX["story"])
        self.assertEqual(self.window.story.current_event().id, "second")
        self.assertEqual(self.window.story._selected_cut, 0)
        self.assertEqual(self.window.story._selected_beat, 0)

    def test_ready_v2_scene_exports_from_desktop_while_draft_stays_in_project(self):
        ready_ev = self.legacy_event(entry_id="ready-ev")
        draft_ev = self.legacy_event(entry_id="draft-ev")
        draft_ev["hearts"] = 6
        draft_ev["name"] = "Still a draft"
        self.load_story(events=[ready_ev, draft_ev])
        self.window.story.open_event("ready-ev")
        self.window.story._on_readiness_status_toggled("ready")

        self.assertTrue(self.window.save_to(self.file))
        for kind, size in (("portrait", (128, 192)), ("sprite", (64, 416))):
            art = self.root / f"{kind}.png"
            Image.new("RGBA", size, (150, 90, 120, 255)).save(art)
            with patch("meetcute.artwork_page.QFileDialog.getOpenFileName", return_value=(str(art), "")):
                self.window.artwork.upload(kind)

        archive_path = self.root / "export.zip"
        with patch("meetcute.app.QFileDialog.getSaveFileName", return_value=(str(archive_path), "")), \
             patch("meetcute.app.QMessageBox.information"):
            self.assertTrue(self.window.export_project(), self.window.validate_project())

        with zipfile.ZipFile(archive_path) as zipped:
            content_name = next(name for name in zipped.namelist() if name.endswith("/content.json"))
            content = json.loads(zipped.read(content_name))
            project_name = next(name for name in zipped.namelist() if name.endswith("/project.json"))
            backup = json.loads(zipped.read(project_name))

        town_patches = [c for c in content["Changes"] if c.get("Target") == "Data/Events/Town"]
        self.assertEqual(sum(len(c["Entries"]) for c in town_patches), 1)
        self.assertEqual(len(backup["character"]["events"]), 2)
        expected_id = event_game_id(self.window.story.events()[0], self.window.document["character"])
        self.assertTrue(any(expected_id in k for c in town_patches for k in c["Entries"]))
        self.errors.assert_not_called()

    def test_designer_story_receipt_and_prompt_seeding_work_end_to_end(self):
        self.load_story(events=[self.legacy_event(entry_id="evt-1")])
        beat_id = self.window.story.events()[0].scenes[0].beats[0].id
        self.window.open_section("identity")
        self.window.designer._anchor_clicked(QUrl(f"story:4:evt-1:{beat_id}"))
        self.assertEqual(self.window.stack.currentIndex(), SECTION_INDEX["story"])
        self.assertEqual(self.window.story.current_event().id, "evt-1")
        self.assertEqual(self.window.story.beat_strip._highlighted_beat_id, beat_id)

        self.window.story.openDesignerRequested.emit("Add a rainy walk beat.")
        self.assertFalse(self.window.designer.isHidden())
        self.assertEqual(self.window.designer.input.toPlainText(), "Add a rainy walk beat.")


if __name__ == "__main__":
    unittest.main()
