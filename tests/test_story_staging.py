"""Verify interactive staging, choices, and world/cast references in Heart Events Studio."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from copy import deepcopy
from pathlib import Path
import tempfile

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from unittest.mock import patch

from meetcute.app import MainWindow
from meetcute_core.projects import load_project
from meetcute_core.story import ChoiceAnchor, new_event, new_beat, new_actor, new_relationship
from meetcute_core.story_compiler import compile_event
from meetcute_core.world import new_companion, new_location, cast_actor_id
from tests.qt_support import QtTestCase


class StagingTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=settings))
        self.enterContext(patch("meetcute.interior_editor.game_import_settings", return_value=settings))
        self.window = MainWindow(auto_download_icons=False)
        document = deepcopy(self.window.document)
        event = new_event(document["character"], "first_meeting")
        event["story"]["stage"] = "scene"
        event["story"]["beats"][0]["text"] = "It was good to meet you.$h"
        choice = new_beat("choice")
        choice["text"] = "Will you come back tomorrow?"
        choice["choices"][0].update(label="I'd like that.", text="Then I will save you a seat.$h", friendship=25)
        choice["choices"][1].update(label="I need some time.", text="Of course. There is no hurry.", friendship=0)
        event["story"]["beats"].append(choice)
        document["character"]["events"] = [event]
        self.window.load_document(document)
        self.window.open_section("story")

    def tearDown(self):
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_stage_actor_move_survives_project_roundtrip(self):
        story = self.window.story
        actor = story.current_event().scenes[0].actors[0]
        orig_x, orig_y = actor.x, actor.y
        story.canvas.actorMovedById.emit(actor.actor_id, orig_x + 1, orig_y)
        updated = story.current_event().scenes[0].actors[0]
        self.assertEqual((updated.x, updated.y), (orig_x + 1, orig_y))
        self.assertEqual(self.window.document["character"]["events"][0]["scenes"][0]["actors"][0]["x"], orig_x + 1)
        path = self.root / "project.json"
        self.assertTrue(self.window.save_to(path))
        saved_actor = load_project(path)["character"]["events"][0]["scenes"][0]["actors"][0]
        self.assertEqual((saved_actor["x"], saved_actor["y"]), (orig_x + 1, orig_y))

    def test_choice_migrates_compiles_and_plays_both_answers_live(self):
        from meetcute_core.story_compiler import validate_event
        story = self.window.story
        ev = story.current_event()
        self.assertIsInstance(ev.scenes[0].beats[-1].anchor, ChoiceAnchor)
        story._on_readiness_status_toggled("ready")
        readiness = validate_event(story.current_event(), story.event_assets(), character=self.window.document["character"])
        self.assertEqual(readiness.errors, ())
        compiled = compile_event(story.current_event(), story.event_assets(), character=self.window.document["character"])
        all_scripts = [script for entries in compiled.entries_by_location.values() for script in entries.values()]
        joined = " ".join(all_scripts)
        self.assertIn("question fork", joined)
        self.assertIn("Then I will save you a seat", joined)
        self.assertIn("Of course. There is no hurry", joined)

    def test_project_places_and_supporting_cast_appear_in_studio_context(self):
        document = deepcopy(self.window.document)
        location = new_location()
        location.update(name="The quiet refuge", internal_name="Refuge")
        companion = new_companion("Pip")
        document.setdefault("world", {})["locations"] = [location]
        document.setdefault("world", {})["characters"] = [companion]
        self.window.load_document(document)
        self.window.open_section("story")
        actor_ids = [aid for _lbl, aid in self.window.story._all_actor_options()]
        self.assertIn(cast_actor_id(companion), actor_ids)

    def test_switching_events_does_not_mark_project_dirty(self):
        document = deepcopy(self.window.document)
        second = new_event(document["character"], "first_meeting")
        second["story"]["actors"].append(new_actor("Robin"))
        document["character"]["events"].append(second)
        self.window.load_document(document)
        self.window.open_section("story")
        before = self.window.project_snapshot()
        ids = [ev.id for ev in self.window.story.events()]
        self.assertTrue(self.window.story.open_event(ids[1]))
        self.assertTrue(self.window.story.open_event(ids[0]))
        self.assertEqual(self.window.project_snapshot(), before)
        self.assertFalse(self.window.dirty)

    def test_legacy_relationship_target_is_preserved_while_editing_studio(self):
        document = deepcopy(self.window.document)
        relationship = new_relationship()
        relationship["story"]["target"] = "AnotherMod_QuietNeighbor"
        document["character"]["relationships"] = [relationship]
        self.window.load_document(document)
        self.window.open_section("story")
        before = deepcopy(self.window.story.dump()["relationships"])
        self.window.story.top_bar.title_edit.setText("They met by the river")
        self.window.story.top_bar.title_edit.editingFinished.emit()
        self.assertEqual(self.window.story.dump()["relationships"], before)
        self.assertEqual(before[0]["story"]["target"], "AnotherMod_QuietNeighbor")
        self.assertFalse(hasattr(self.window.story, "relationships"))
