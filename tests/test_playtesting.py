"""Release evidence follows the authored NPC content and survives project saves."""
import copy
import tempfile
from pathlib import Path
import unittest

from meetcute_core.playtesting import (
    PlaytestError, SmapiLogReport, build_event_hot_reload_commands,
    build_event_natural_trigger_commands, content_fingerprint, export_is_current,
    locate_smapi_latest_log, playtest_cases, read_latest_smapi_log_for_mod,
    record_export, record_install, record_playtest,
)
from meetcute_core.projects import load_project, new_project, save_project
from meetcute_core.story import new_beat, new_event
from meetcute_core.world import exported_location_id, new_location, new_world


class PlaytestingTests(unittest.TestCase):
    def setUp(self):
        self.document = new_project()
        self.document['character'].update(id='playtest-project', name='Rowan', internal_name='Rowan')

    def test_existing_export_evidence_survives_format_label_migration(self):
        document = self.document
        document["format"] = "pixelheart-project"
        del document["character"]["game_namespace"]
        document["item_catalog"] = {"format": "pixelheart-item-catalog", "version": 1,
                                    "label": "Original", "source": "vanilla", "warnings": [],
                                    "items": [{"id": "395", "name": "Coffee", "category": -7, "category_name": "Cooking"}]}
        original = record_export(document, "Mira.zip", b"old archive")
        with tempfile.TemporaryDirectory() as root:
            path = save_project(original, root)
            migrated = load_project(path)
        self.assertEqual(migrated["item_catalog"]["format"], "meetcute-item-catalog")
        self.assertTrue(export_is_current(migrated, b"old archive"))

    def create(self):
        document = copy.deepcopy(self.document)
        character = document['character']
        previous = ''
        for index, hearts in enumerate((0, 2, 4, 6, 8, 10, 12, 14)):
            event = new_event(character)
            event.update(name=f'Chapter {index + 1}', hearts=hearts)
            event['story'].update(stage='scene', previous_event_id=previous,
                                  relationship='married' if hearts >= 12 else 'dating' if hearts == 10 else 'any',
                                  time_start=900, beats=[{**new_beat(), 'text': 'An authored scene.'}])
            character['events'].append(event)
            previous = event['id']

        document['creator'] = {'version': 1, 'brief': {'name': 'Rowan'}, 'chapters': []}
        return document

    def ready(self, document):
        result = copy.deepcopy(document)
        for event in result['character']['events']:
            event['story']['stage'] = 'ready'
        return result

    def evidence(self, document):
        return record_install(record_export(document, '/tmp/mod.zip', b'archive'), '/tmp/Mods/Rowan', b'archive')

    def test_revision_evidence_is_distinct_and_does_not_change_content_hash(self):
        result = self.ready(self.create())
        fingerprint = content_fingerprint(result)
        exported = record_export(result, '/tmp/mod.zip', b'archive')
        self.assertNotIn('last_export', result['creator'])
        self.assertEqual(content_fingerprint(exported), fingerprint)
        self.assertTrue(export_is_current(exported, b'archive'))
        self.assertFalse(export_is_current(exported, b'wrong archive'))
        with self.assertRaisesRegex(PlaytestError, 'Install'):
            record_playtest(exported, 'load', 'passed')
        installed = record_install(exported, '/tmp/Mods/Rowan', b'archive')
        self.assertEqual(content_fingerprint(installed), fingerprint)
        tested = record_playtest(installed, 'load', 'passed', 'No pack errors in SMAPI.')
        self.assertEqual(content_fingerprint(tested), fingerprint)
        self.assertEqual(next(case for case in playtest_cases(tested) if case['id'] == 'load')['status'], 'passed')
        self.assertNotIn('tests', installed['creator'])
        self.assertEqual(tested['creator']['last_export']['sha256'], tested['creator']['last_install']['sha256'])

    def test_artwork_review_annotations_do_not_stale_playtests_but_runtime_changes_do(self):
        art = self.document["artwork"]
        art["sprite"] = {"original": "artwork/a.png", "selected": "original"}
        fingerprint = content_fingerprint(self.document)
        art["sprite"]["artwork_context"] = {"original": {"frames": []}}
        art["review"] = {"a": "good"}
        art["labels"] = {"default": {"sprite": {"2": "Step"}}}
        self.assertEqual(content_fingerprint(self.document), fingerprint)
        self.document["character"]["kiss_sprite_index"] = 35
        self.assertNotEqual(content_fingerprint(self.document), fingerprint)

    def test_recording_an_export_on_an_existing_project_keeps_revision_current(self):
        self.assertNotIn('creator', self.document)
        exported = record_export(self.document, '/tmp/a.zip', b'archive')
        self.assertEqual(content_fingerprint(self.document), content_fingerprint(exported))
        self.assertTrue(export_is_current(exported, b'archive'))

    def test_content_edits_invalidate_export_install_and_old_test_results(self):
        result = record_playtest(self.evidence(self.ready(self.create())), 'load', 'passed', 'Works.')
        result['character']['events'][0]['story']['beats'][0]['text'] += ' Changed.'
        self.assertFalse(export_is_current(result))
        case = next(case for case in playtest_cases(result) if case['id'] == 'load')
        self.assertTrue(case['stale'])
        self.assertEqual(case['status'], 'untested')
        self.assertEqual(case['previous_status'], 'passed')
        self.assertEqual(case['notes'], 'Works.')
        with self.assertRaisesRegex(PlaytestError, 'Export the current'):
            record_install(result, '/tmp/Mods/Rowan')
        with self.assertRaisesRegex(PlaytestError, 'Install'):
            record_playtest(result, 'load', 'passed')

    def test_playtest_cases_follow_ready_content_and_include_actual_triggers(self):
        result = self.create()
        self.assertFalse(any(case['id'].startswith('event:') for case in playtest_cases(result)))
        ready = self.ready(result)
        cases = [case for case in playtest_cases(ready) if case['id'].startswith('event:')]
        self.assertEqual(len(cases), 8)
        self.assertIn('Town', cases[0]['instructions'])
        self.assertIn('09:00', cases[0]['instructions'])
        self.assertNotIn('{{ModId}}', cases[0]['instructions'])
        self.assertIn('married', cases[-1]['instructions'])
        self.assertIn(ready['character']['events'][-2]['name'], cases[-1]['instructions'])
        self.assertEqual(cases[0]['event_id'], ready['character']['events'][0]['id'])

    def test_playtest_instructions_include_house_and_unmarried_conditions_and_daily_reset(self):
        result = self.create()
        event = result['character']['events'][0]
        event['story'].update(stage='ready', relationship='unmarried', min_house_upgrade=2,
                              repeat='daily', season='fall', weather='rainy', time_start=1230, time_end=1740)
        instructions = next(case['instructions'] for case in playtest_cases(result) if case.get('event_id') == event['id'])
        for fragment in ('at least 0 hearts', '12:30', '17:40', 'Season: fall', 'Weather: rainy',
                         'must not be married to this character', 'marriage to someone else',
                         'upgrade level 2 or higher', 'Event Repeater 6.5.8', 'same day without reloading',
                         'Sleep to the next day', 'Reload a saved game', 'effects can be earned on every replay'):
            self.assertIn(fragment, instructions)
        self.assertNotIn('This scene is one-time', instructions)

    def test_one_time_playtest_remains_completed_after_sleep_and_saved_reload(self):
        result = self.ready(self.create())
        cases = [case for case in playtest_cases(result) if case.get('event_id')]
        self.assertIn('This scene is one-time', cases[0]['instructions'])
        self.assertIn('then sleep and re-enter: it should not play again', cases[0]['instructions'])
        self.assertIn('saved that completion, reload that save', cases[0]['instructions'])
        self.assertNotIn('Event Repeater', cases[0]['instructions'])
        self.assertIn('must be dating this character', cases[5]['instructions'])
        self.assertIn('must be married to this character', cases[6]['instructions'])

    def test_custom_map_playtests_show_the_exact_game_id_for_home_scene_and_entrance(self):
        result = self.ready(self.create())
        home = {**new_location(), 'name': 'The quiet studio', 'internal_name': 'Studio'}
        inner = {**new_location(), 'name': 'The back garden', 'internal_name': 'Garden',
                 'entrance': {'map': 'Studio', 'x': 4, 'y': 7, 'arrival_x': 4, 'arrival_y': 8}}
        result['world'] = {**new_world(), 'locations': [home, inner]}
        result['character']['home_map'] = 'Studio'
        result['character']['events'][0]['location'] = 'Studio'
        cases = {case['id']: case for case in playtest_cases(result)}
        home_id = exported_location_id(home, result['character'])
        garden_id = exported_location_id(inner, result['character'])
        expected = f'The quiet studio (game map: {home_id})'
        self.assertIn(expected, cases['meet']['instructions'])
        self.assertIn(expected, cases['event:' + result['character']['events'][0]['id']]['instructions'])
        self.assertIn(expected, cases['location:' + inner['id']]['instructions'])
        self.assertIn(garden_id, cases['location:' + inner['id']]['instructions'])
        result['character']['home_map'] = home_id
        self.assertIn(expected, next(case['instructions'] for case in playtest_cases(result) if case['id'] == 'meet'))

    def test_export_install_and_test_records_roundtrip_with_projects(self):
        result = record_playtest(self.evidence(self.ready(self.create())), 'load', 'passed', 'No errors.')
        with tempfile.TemporaryDirectory() as folder:
            target = save_project(result, Path(folder) / 'character.json')
            loaded = load_project(target)
        self.assertEqual(loaded['creator'], result['creator'])
        self.assertEqual(content_fingerprint(loaded), content_fingerprint(result))
        self.assertTrue(export_is_current(loaded, b'archive'))
        self.assertEqual(next(case for case in playtest_cases(loaded) if case['id'] == 'load')['status'], 'passed')

    def test_legacy_metadata_is_preserved_when_recording_release_evidence(self):
        document = self.create()
        legacy = copy.deepcopy(document['creator'])
        tested = record_playtest(self.evidence(document), 'load', 'passed', 'Looks right.')
        for key, value in legacy.items():
            self.assertEqual(tested['creator'][key], value)
        self.assertEqual(document['creator'], legacy)

    def test_invalid_evidence_fails_without_mutation(self):
        before = copy.deepcopy(self.document)
        operations = [
            lambda: record_export(self.document, '/tmp/a.zip', b''),
            lambda: record_export(self.document, '', b'archive'),
            lambda: record_install(record_export(self.document, '/tmp/a.zip', b'a'), '/tmp/Mods/A', b'b'),
            lambda: record_install(record_export(self.document, '/tmp/a.zip', b'a'), ''),
            lambda: record_playtest(self.document, 'nonexistent', 'passed'),
            lambda: record_playtest(self.document, 'load', 'invented'),
            lambda: record_playtest(self.document, 'load', 'untested', 'a' * 8001),
        ]
        for operation in operations:
            with self.subTest(operation=operation):
                with self.assertRaises(PlaytestError):
                    operation()
        self.assertEqual(self.document, before)

    def test_nonromance_project_has_no_marriage_check(self):
        self.document['character']['romanceable'] = False
        self.assertNotIn('marriage', {case['id'] for case in playtest_cases(self.document)})


class SmapiBridgeCommandTests(unittest.TestCase):
    def test_hot_reload_commands_return_exact_verified_pair(self):
        self.assertEqual(
            build_event_hot_reload_commands("Author.Luna", "Author.Luna_rainy_pier"),
            ("patch reload Author.Luna", "debug ebi Author.Luna_rainy_pier"),
        )
        self.assertEqual(
            build_event_hot_reload_commands("Author.Luna", "{{ModId}}_rainy_pier"),
            ("patch reload Author.Luna", "debug ebi Author.Luna_rainy_pier"),
        )
        for bad_mod, bad_ev in (("", "ev"), ("mod", ""), ("mod id", "ev"), ("mod\nx", "ev")):
            with self.subTest(bad_mod=bad_mod, bad_ev=bad_ev), self.assertRaises(PlaytestError):
                build_event_hot_reload_commands(bad_mod, bad_ev)

    def test_natural_trigger_commands_emit_only_verified_stardew_1615_handlers(self):
        cmds = build_event_natural_trigger_commands(
            event_id="{{ModId}}_pier_duet",
            mod_id="Author.Luna",
            npc_id="Author.Luna_Luna",
            location="Beach",
            warp_x=20,
            warp_y=5,
            min_hearts=4,
            relationship="dating",
            season="fall",
            weekday="Fri",
            time=1700,
            weather="rainy",
            prerequisite_event_ids=("{{ModId}}_intro",),
        )
        self.assertEqual(
            cmds,
            [
                "debug seenevent Author.Luna_pier_duet false",
                "debug seenevent Author.Luna_intro true",
                "debug friendship Author.Luna_Luna 1000",
                "debug dating Author.Luna_Luna",
                "debug season fall",
                "debug day 5",
                "debug time 1700",
                "debug rain",
                "debug warp Beach 20 5",
            ],
        )
        joined = "\n".join(cmds)
        self.assertNotIn("debug weather", joined)
        self.assertNotIn("eventseen", joined)

    def test_natural_trigger_weather_and_relationship_variants(self):
        green = build_event_natural_trigger_commands(weather="green_rain", npc_id="Luna", relationship="married", day=14)
        self.assertIn("debug greenrain", green)
        self.assertIn("debug marry Luna", green)
        self.assertIn("debug day 14", green)

        wind = build_event_natural_trigger_commands(weather="wind")
        self.assertEqual(wind, ["debug debrisweather"])

    def test_playtest_cases_read_v2_ready_events_and_two_line_smapi_commands(self):
        from meetcute_core.story import (
            Beat, DialogueAnchor, EventTrigger, MapRef, SceneCut, StoryEvent, serialize_event,
        )
        doc = new_project()
        doc["character"].update(id="rowan-v2", name="Rowan", internal_name="Rowan")
        ready_ev = StoryEvent(
            id="ev-v2-ready",
            name="Pier Rain Duet",
            game_event_slug="pier_rain_duet",
            hearts=4,
            status="ready",
            trigger_location="Beach",
            trigger=EventTrigger(
                min_hearts=4,
                time_start=1700,
                time_end=2200,
                seasons=("fall",),
                weathers=("rainy",),
                relationship="dating",
                repeat="daily",
            ),
            scenes=(
                SceneCut(
                    id="cut-1",
                    map_ref=MapRef(kind="vanilla", target_id="Beach"),
                    beats=(Beat(id="b1", anchor=DialogueAnchor(text="Listen to the rain, @.$h")),),
                ),
            ),
        )
        draft_ev = StoryEvent(id="ev-v2-draft", name="Unfinished Draft", hearts=6, status="draft")
        doc["character"]["events"] = [serialize_event(ready_ev), serialize_event(draft_ev)]
        cases = [c for c in playtest_cases(doc) if c["id"].startswith("event:")]
        self.assertEqual(len(cases), 1)
        case = cases[0]
        self.assertEqual(case["event_id"], "ev-v2-ready")
        self.assertIn("Pier Rain Duet", case["title"])
        self.assertIn("Beach", case["instructions"])
        self.assertIn("17:00", case["instructions"])
        self.assertIn("Season: fall", case["instructions"])
        self.assertIn("Weather: rainy", case["instructions"])
        self.assertIn("Event Repeater 6.5.8", case["instructions"])
        self.assertEqual(len(case["commands"]), 2)
        self.assertTrue(case["commands"][0].startswith("patch reload "))
        self.assertTrue(case["commands"][1].startswith("debug ebi "))
        self.assertIn("pier_rain_duet", case["commands"][1])

        sunny = build_event_natural_trigger_commands(weather="sunny", season="any")
        self.assertEqual(sunny, [])

        with self.assertRaises(PlaytestError):
            build_event_natural_trigger_commands(weather="tornado")
        with self.assertRaises(PlaytestError):
            build_event_natural_trigger_commands(day=29)

    def test_locate_and_filter_smapi_latest_log_cross_platform(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            unix_log = root / ".config/StardewValley/ErrorLogs/SMAPI-latest.txt"
            unix_log.parent.mkdir(parents=True, exist_ok=True)
            unix_log.write_text(
                "\n".join([
                    "[12:00:01 INFO  SMAPI] Starting Stardew Valley",
                    "[12:00:02 INFO  Content Patcher] Loaded Author.Luna successfully",
                    "[12:00:03 WARN  Content Patcher] Author.Luna: Missing portrait row",
                    "    at PatchLoader.Apply()",
                    "[12:00:04 INFO  OtherMod] Unrelated noise",
                    "[12:00:05 ERROR Content Patcher] Author.Luna failed to load Maps/Author.Luna_cliff",
                    "    System.IO.FileNotFoundException: cliff.tmx",
                    "[12:00:06 ERROR OtherMod] Unrelated mod error",
                ]),
                encoding="utf-8",
            )
            self.assertEqual(locate_smapi_latest_log(platform="darwin", home=root), unix_log)
            self.assertEqual(locate_smapi_latest_log(platform="linux", home=root), unix_log)

            win_appdata = root / "Roaming"
            win_log = win_appdata / "StardewValley/ErrorLogs/SMAPI-latest.txt"
            win_log.parent.mkdir(parents=True, exist_ok=True)
            win_log.write_text("[12:00:01 WARN  SMAPI] Author.Luna warning\n", encoding="utf-8")
            self.assertEqual(
                locate_smapi_latest_log(platform="win32", env={"APPDATA": str(win_appdata)}, home=root),
                win_log,
            )
            self.assertIsNone(locate_smapi_latest_log(platform="darwin", home=root / "empty"))

            report = read_latest_smapi_log_for_mod("Author.Luna", platform="darwin", home=root)
            self.assertIsInstance(report, SmapiLogReport)
            self.assertTrue(report.found)
            self.assertEqual(report.log_path, unix_log)
            self.assertTrue(any("Missing portrait row" in line for line in report.warnings))
            self.assertTrue(any("PatchLoader.Apply()" in line for line in report.warnings))
            self.assertTrue(any("FileNotFoundException" in line for line in report.errors))
            self.assertFalse(any("Unrelated noise" in line for line in report.lines))

            strict = read_latest_smapi_log_for_mod(
                "Author.Luna", platform="darwin", home=root, include_all_errors=False
            )
            self.assertFalse(any("Unrelated mod error" in line for line in strict.errors))
            self.assertTrue(any("cliff.tmx" in line for line in strict.errors))

            missing = read_latest_smapi_log_for_mod("Author.Luna", platform="darwin", home=root / "empty")
            self.assertFalse(missing.found)
            self.assertIsNone(missing.log_path)
            self.assertEqual(missing.lines, ())


if __name__ == '__main__':
    unittest.main()
