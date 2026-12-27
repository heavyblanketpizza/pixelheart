"""Behavioral tests for lossless v1 -> v2 story event and project migration."""
from __future__ import annotations

import copy
from pathlib import Path
import tempfile
import unittest

from meetcute_core.projects import load_project, new_project, save_project
from meetcute_core.story import (
    ActorFx,
    ChoiceAnchor,
    DialogueAnchor,
    PauseAnchor,
    StoryEffect,
    WalkAction,
    event_game_id,
    new_beat,
    new_event,
    parse_event,
    serialize_event,
)
from meetcute_core.story_migration import migrate_project_to_v2, migrate_v1_event_to_v2


class StoryMigrationTests(unittest.TestCase):
    def setUp(self):
        self.project = new_project()
        self.character = self.project["character"]
        self.character.update(id="proj-stable-id", name="Luna", internal_name="Luna")

    def test_v1_event_migrates_losslessly_preserving_game_id_coordinates_and_extensions(self):
        ev = new_event(self.character, "first_meeting")
        ev["id"] = "v1-event-001"
        ev["location"] = "Workshop"
        ev["hearts"] = 4
        ev["description"] = "Keep every word."
        ev["custom_top_ext"] = {"author_tag": "cozy"}
        choice = new_beat("choice")
        choice.update(id="beat-choice-1", text="Stay for tea?", actor="$npc")
        choice["choices"][0].update(id="opt-a", label="Yes", text="Wonderful!$h", friendship=50)
        choice["choices"][1].update(id="opt-b", label="No", text="Maybe later.", friendship=-10)

        ev["story"].update(
            stage="ready",
            music="spring1",
            season="spring",
            weather="rainy",
            time_start=900,
            time_end=1800,
            relationship="dating",
            min_house_upgrade=1,
            repeat="daily",
            previous_event_id="prior-event",
            relationship_id="rel-1",
            arc_ids=["rel-1"],
            test_notes="Test rain audio.",
            custom_story_ext=["preserved"],
            actors=[
                {"id": "a1", "name": "$npc", "x": 10, "y": 15, "facing": 2},
                {"id": "a2", "name": "farmer", "x": 10, "y": 18, "facing": 0},
            ],
            beats=[
                {"id": "b1", "kind": "dialogue", "actor": "$npc", "text": "Hello, @.$h"},
                {"id": "b2", "kind": "emote", "actor": "farmer", "emote": 20},
                {"id": "b3", "kind": "move", "actor": "$npc", "x": 3, "y": 0, "facing": 1},
                {"id": "b4", "kind": "move", "actor": "$npc", "x": 0, "y": -2, "facing": 0},
                {"id": "b5", "kind": "pause", "duration": 750},
                {"id": "b6", "kind": "friendship", "actor": "$npc", "amount": 25},
                choice,
            ],
        )
        original = copy.deepcopy(ev)
        world = {"locations": [{"id": "loc-1", "internal_name": "Workshop"}]}

        v2 = migrate_v1_event_to_v2(ev, world=world, character=self.character)
        # Never mutates input
        self.assertEqual(ev, original)

        # Stable legacy game ID hash preserved verbatim!
        self.assertEqual(v2.id, "v1-event-001")
        self.assertEqual(v2.game_event_slug, "")
        self.assertEqual(event_game_id(v2, self.character), event_game_id(ev, self.character))

        # Status, trigger, and map_ref lifted accurately
        self.assertEqual(v2.status, "ready")
        self.assertEqual(v2.trigger_location, "Workshop")
        self.assertEqual(v2.scenes[0].map_ref.kind, "world_location")
        self.assertEqual(v2.scenes[0].map_ref.target_id, "Workshop")
        self.assertEqual(v2.scenes[0].ambient_mood.lighting_mode, "natural")
        self.assertEqual(v2.scenes[0].transition_in.kind, "instant")
        self.assertEqual(v2.trigger.seasons, ("spring",))
        self.assertEqual(v2.trigger.weathers, ("rainy",))
        self.assertEqual(v2.trigger.relationship, "dating")
        self.assertEqual(v2.trigger.repeat, "daily")
        self.assertEqual(v2.trigger.prerequisite_event_ids, ("prior-event",))

        # Beats lifted 1-to-1 with running (x, y) converted to absolute Waypoints
        beats = v2.scenes[0].beats
        self.assertEqual(len(beats), 7)
        self.assertIsInstance(beats[0].anchor, DialogueAnchor)
        self.assertIsInstance(beats[1].cues[0], ActorFx)
        self.assertIsInstance(beats[2].anchor, WalkAction)
        self.assertEqual(beats[2].anchor.waypoints[0].x, 13)
        self.assertEqual(beats[2].anchor.waypoints[0].y, 15)
        self.assertIsInstance(beats[3].anchor, WalkAction)
        self.assertEqual(beats[3].anchor.waypoints[0].x, 13)
        self.assertEqual(beats[3].anchor.waypoints[0].y, 13)
        self.assertIsInstance(beats[4].anchor, PauseAnchor)
        self.assertEqual(beats[4].anchor.duration_ms, 750)
        self.assertIsInstance(beats[5].cues[0], StoryEffect)
        self.assertIsInstance(beats[6].anchor, ChoiceAnchor)
        self.assertEqual(beats[6].anchor.mode, "branch")
        self.assertEqual(len(beats[6].anchor.branch_options), 2)
        self.assertEqual(len(v2.branches), 2)

        # Extensions & notes preserved verbatim
        self.assertEqual(v2.notes.description, "Keep every word.")
        self.assertEqual(v2.extra["top_extensions"], {"custom_top_ext": {"author_tag": "cozy"}})
        self.assertEqual(v2.extra["story_extensions"], {"custom_story_ext": ["preserved"]})
        self.assertEqual(v2.extra["test_notes"], "Test rain audio.")
        self.assertEqual(v2.extra["arc_ids"], ["rel-1"])

        # Serialize -> parse round-trip is identical
        self.assertEqual(parse_event(serialize_event(v2)), v2)

    def test_draft_stages_map_to_draft_and_project_roundtrips_through_save_load(self):
        for stage in ("idea", "outline", "scene"):
            ev = new_event(self.character)
            ev["story"]["stage"] = stage
            v2 = migrate_v1_event_to_v2(ev)
            self.assertEqual(v2.status, "draft")
            self.assertEqual(v2.extra["legacy_stage"], stage)

        ev = new_event(self.character)
        ev["story"].update(stage="ready", beats=[{**new_beat(), "text": "Hello, @.$h"}])
        self.project["character"]["events"] = [ev]
        v2_doc = migrate_project_to_v2(self.project)
        self.assertEqual(v2_doc["character"]["events"][0]["schema_version"], 2)
        self.assertIn("event_assets", v2_doc)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "character.json"
            save_project(v2_doc, path)
            reopened = load_project(path)
            self.assertEqual(reopened["character"]["events"][0]["schema_version"], 2)
            self.assertEqual(parse_event(reopened["character"]["events"][0]), parse_event(v2_doc["character"]["events"][0]))


if __name__ == "__main__":
    unittest.main()
