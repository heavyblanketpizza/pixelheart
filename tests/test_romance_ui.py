"""Heart Events Studio (RomancePage) keeps legacy projects intact while authoring v2 scenes."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from copy import deepcopy
from pathlib import Path
import tempfile
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QTabWidget

from meetcute.app import MainWindow, SECTION_INDEX
from meetcute_core.projects import new_project, save_project, load_project
from meetcute_core.romance import ROMANCE_HEARTS, new_romance_event
from meetcute_core.story import compile_story, new_relationship
from meetcute_core.story_planning import new_chapter
from tests.qt_support import QtTestCase


class RomanceUITests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=settings))
        self.enterContext(patch("meetcute.interior_editor.game_import_settings", return_value=settings))
        self.window = MainWindow(auto_download_icons=False)
        self.addCleanup(self.close_window)
        self.errors = self.enterContext(patch.object(self.window, "show_error"))
        self.window.open_section("story")
        self.page = self.window.story

    def close_window(self):
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def legacy_document(self):
        document = new_project()
        character = document["character"]
        character.update(name="Mira", internal_name="Mira")
        first = new_romance_event(character, 2)
        first.update(name="First part", extension={"source": ["keep", {"draft": True}]})
        first["story"].update(
            premise="An existing premise",
            aftermath_notes="Existing aftermath",
            before="Before",
            after="After",
            motif="Keep this motif",
        )
        second = new_romance_event(character, 2)
        second["name"] = "Second part"
        second["story"]["previous_event_id"] = first["id"]
        odd = new_romance_event(character, 4)
        odd.update(hearts=5, name="Legacy five-heart scene")
        six = new_romance_event(character, 6)
        arc = new_relationship()
        arc.update(name="An existing relationship", extension={"keep": "arc extension"})
        arc["story"].update(desire="Keep their independent story", motif="Old arc motif")
        first["story"]["arc_ids"] = [arc["id"]]
        chapter = new_chapter("An existing chapter")
        chapter.update(event_ids=[first["id"], second["id"]], arc_ids=[arc["id"]], purpose="Keep this chapter writing")
        character["events"] = [odd, first, six, second]
        character["relationships"] = [arc]
        character["storyline"]["chapters"] = [chapter]
        character["storyline"]["brief"]["desire"] = "Keep the character brief"
        character["storyline"]["extension"] = {"private": "existing planning metadata"}
        document["extension"] = {"unrelated": [1, 2, 3]}
        return document

    def test_new_desktop_project_mounts_studio_with_six_milestones_and_zero_legacy_tabs(self):
        character = self.window.project_snapshot()["character"]
        self.assertEqual(tuple(event["hearts"] for event in character["events"]), ROMANCE_HEARTS)
        self.assertTrue(all(event["schema_version"] == 2 for event in character["events"]))
        self.assertTrue(all(event["status"] == "draft" for event in character["events"]))
        self.assertEqual(character["relationships"], [])
        self.assertEqual(character["storyline"]["chapters"], [])
        self.assertEqual(self.page.selected_hearts, 2)
        self.assertTrue(self.window.page_header.isHidden())
        labels = [tabs.tabText(i) for tabs in self.page.findChildren(QTabWidget) for i in range(tabs.count())]
        self.assertFalse({"When", "Scene", "Preview", "Purpose", "Aftermath", "Storyline", "Relationships"}.intersection(labels))
        self.assertFalse(self.window.dirty)

    def test_minimum_window_keeps_stage_storyboard_and_inspector_visible(self):
        from meetcute.theme import apply_theme
        apply_theme(self.app)
        self.window.show()
        self.page.set_current_step(3)
        for width, height in ((1360, 900), (1020, 700)):
            with self.subTest(size=(width, height)):
                self.window.resize(width, height)
                for _ in range(4):
                    self.app.processEvents()
                self.assertTrue(self.page.step_bar.isVisible())
                self.assertTrue(self.page.canvas.isVisible())
                self.assertTrue(self.page.beat_strip.isVisible())
                self.assertTrue(self.page.inspector.isVisible())
                self.assertTrue(self.window.page_header.isHidden())

    def test_milestone_navigation_does_not_edit_and_targets_the_chosen_scene(self):
        before = self.window.project_snapshot()
        self.page.ribbon.milestone_buttons[6].click()
        event = self.page.current_event()
        self.assertEqual(self.page.selected_hearts, 6)
        self.assertEqual(event.hearts, 6)
        self.assertEqual(self.window.project_snapshot(), before)
        self.assertEqual(self.window.project_history.history.undo_count, 0)
        self.page.top_bar.title_edit.setText("A six-heart conversation")
        self.page.top_bar.title_edit.editingFinished.emit()
        edited = self.window.project_snapshot()["character"]["events"]
        self.assertEqual(next(row for row in edited if row["id"] == event.id)["name"], "A six-heart conversation")
        self.assertEqual(
            [row for row in edited if row["id"] != event.id],
            [row for row in before["character"]["events"] if row["id"] != event.id],
        )
        self.page.ribbon.milestone_buttons[10].click()
        self.assertEqual(self.page.current_event().trigger.relationship, "dating")
        self.page.ribbon.milestone_buttons[14].click()
        self.assertEqual(self.page.current_event().trigger.relationship, "married")

    def test_legacy_multipart_and_special_hearts_keep_all_data_and_flat_order(self):
        document = self.legacy_document()
        self.window.load_document(document)
        self.window.open_section("story")
        before = self.window.project_snapshot()
        self.page.ribbon.milestone_buttons[2].click()
        ids = [self.page.top_bar.part_combo.itemData(i) for i in range(self.page.top_bar.part_combo.count())]
        expected = [event["id"] for event in document["character"]["events"] if event["hearts"] == 2]
        self.assertEqual(ids, expected)
        self.page.top_bar.part_combo.setCurrentIndex(1)
        self.assertEqual(self.page.current_event().id, expected[1])
        odd = document["character"]["events"][0]
        self.assertTrue(self.page.open_event(odd["id"]))
        self.assertEqual(self.page.current_event().id, odd["id"])
        self.assertEqual(self.page.current_event().hearts, 5)
        self.assertEqual(self.window.project_snapshot(), before)
        self.assertEqual(before["character"]["relationships"], document["character"]["relationships"])
        self.assertEqual(before["character"]["storyline"], document["character"]["storyline"])
        self.assertEqual(before["extension"], document["extension"])

    def test_saved_empty_project_stays_empty_until_explicit_add_at_selected_hearts(self):
        document = new_project()
        path = self.root / "saved-empty" / "character.json"
        save_project(document, path)
        self.assertTrue(self.window.open_path(path))
        self.window.open_section("story")
        self.assertEqual(self.page.events(), [])
        before = self.window.project_snapshot()
        self.page.ribbon.milestone_buttons[14].click()
        self.assertEqual(self.page.events(), [])
        self.assertEqual(self.window.project_snapshot(), before)
        self.assertFalse(self.window.dirty)
        first = self.page.create_blank_event(14)
        self.assertIsNotNone(first)
        self.assertEqual(len(self.page.events()), 1)
        self.assertEqual(self.page.events()[0].hearts, 14)
        self.assertEqual(self.page.events()[0].trigger.relationship, "married")
        second = self.page.create_blank_event(14)
        self.assertIsNotNone(second)
        self.assertEqual([ev.hearts for ev in self.page.events()], [14, 14])
        self.assertEqual(self.page.top_bar.part_combo.count(), 2)
        self.window.project_history.undo()
        self.assertEqual([ev.id for ev in self.page.events()], [first.id])
        self.assertEqual(self.page.selected_hearts, 14)

    def test_blank_draft_becomes_ready_compiles_and_stays_ready_when_edited(self):
        self.page.ribbon.milestone_buttons[4].click()
        self.page.inspector.dlg_text_edit.setPlainText("I saved this moment for you, @.$h")
        self.page._on_readiness_status_toggled("ready")
        ready = self.page.current_event()
        self.assertEqual(ready.hearts, 4)
        self.assertEqual(ready.status, "ready")
        patches = compile_story(
            self.window.document["character"],
            event_assets=self.window.document.get("event_assets"),
        )
        self.assertEqual(len(patches), 1)
        self.assertIn("I saved this moment for you", str(patches))
        path = self.root / "ready-project" / "character.json"
        self.assertTrue(self.window.save_to(path))
        saved = load_project(path)
        saved_ev = next(ev for ev in saved["character"]["events"] if ev["id"] == ready.id)
        self.assertEqual(saved_ev["status"], "ready")
        self.assertTrue(self.window.open_path(path))
        self.window.open_section("story")
        self.assertTrue(self.page.open_event(ready.id))
        # Editing a Ready event in Studio NEVER silently demotes Ready -> Draft!
        self.page.top_bar.title_edit.setText("A revised title")
        self.page.top_bar.title_edit.editingFinished.emit()
        self.assertEqual(self.page.current_event().status, "ready")
        self.errors.assert_not_called()

    def test_project_undo_preserves_milestone_selection_and_legacy_story_metadata(self):
        self.window.load_document(self.legacy_document())
        self.window.open_section("story")
        self.page.ribbon.milestone_buttons[6].click()
        baseline = self.window.project_snapshot()
        event_id = self.page.current_event().id
        self.page.top_bar.title_edit.setText("Changed six-heart scene")
        self.page.top_bar.title_edit.editingFinished.emit()
        edited = self.window.project_snapshot()
        self.assertEqual(self.window.project_history.history.undo_count, 1)
        self.window.project_history.undo()
        self.assertEqual(self.window.project_snapshot(), baseline)
        self.assertEqual(self.window.stack.currentIndex(), SECTION_INDEX["story"])
        self.assertEqual(self.page.selected_hearts, 6)
        self.assertEqual(self.page.current_event().id, event_id)
        self.window.project_history.redo()
        self.assertEqual(self.window.project_snapshot(), edited)
        self.assertEqual(self.page.selected_hearts, 6)
        self.assertEqual(self.page.dump()["relationships"], baseline["character"]["relationships"])
        self.assertEqual(self.page.dump()["storyline"], baseline["character"]["storyline"])

    def test_non_romanceable_disables_empty_10_and_14_heart_pills(self):
        document = new_project()
        document["character"]["romanceable"] = True
        self.window.load_document(document)
        self.window.open_section("story")
        self.page.ribbon.milestone_buttons[10].click()
        self.assertEqual(self.page.selected_hearts, 10)
        self.window.identity.fields["romanceable"].setChecked(False)
        self.assertEqual(self.page.selected_hearts, 2)
        for hearts in (2, 4, 6, 8):
            self.assertTrue(self.page.ribbon.milestone_buttons[hearts].isEnabled())
        for hearts in (10, 14):
            self.assertFalse(self.page.ribbon.milestone_buttons[hearts].isEnabled())
        self.window.identity.fields["romanceable"].setChecked(True)
        self.page.refresh_context()
        for hearts in (10, 14):
            self.assertTrue(self.page.ribbon.milestone_buttons[hearts].isEnabled())

    def test_open_event_bool_and_malformed_companions_never_crash_refresh(self):
        first_id = self.page.events()[0].id
        self.assertTrue(self.page.open_event(first_id))
        self.assertFalse(self.page.open_event("missing-event-id"))
        self.window.document["world"]["characters"] = [
            {"id": "comp-1", "character": {"name": "Talia", "internal_name": "Talia"}},
            {"id": "", "character": {"name": "Broken", "internal_name": ""}},
        ]
        self.page.refresh_context()
        labels = [lbl for lbl, _aid in self.page._all_actor_options()]
        self.assertTrue(any("Talia" in lbl for lbl in labels))


if __name__ == "__main__":
    import unittest
    unittest.main()
