"""The focused Romance editor keeps old projects intact while authoring scenes."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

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
        settings = QSettings(str(self.root / 'settings.ini'), QSettings.Format.IniFormat)
        self.enterContext(patch('meetcute.game_import.game_import_settings', return_value=settings))
        self.enterContext(patch('meetcute.interior_editor.game_import_settings', return_value=settings))
        self.preview_patch = patch('meetcute.story_page.EventsPage.update_scene_preview')
        self.preview_patch.start()
        self.addCleanup(self.preview_patch.stop)
        self.window = MainWindow(auto_download_icons=False)
        self.addCleanup(self.close_window)
        self.errors = self.enterContext(patch.object(self.window, 'show_error'))
        self.window.open_section('story')
        self.page = self.window.story

    def close_window(self):
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def legacy_document(self):
        document = new_project()
        character = document['character']
        character.update(name='Mira', internal_name='Mira')
        first = new_romance_event(character, 2)
        first.update(name='First part', extension={'source': ['keep', {'draft': True}]})
        first['story'].update(premise='An existing premise', aftermath_notes='Existing aftermath',
                              before='Before', after='After', motif='Keep this motif')
        first['story']['beats'][0]['annotation'] = {'color': 'blue'}
        second = new_romance_event(character, 2)
        second['name'] = 'Second part'
        second['story']['previous_event_id'] = first['id']
        odd = new_romance_event(character, 4)
        odd.update(hearts=5, name='Legacy five-heart scene')
        six = new_romance_event(character, 6)
        arc = new_relationship()
        arc.update(name='An existing relationship', extension={'keep': 'arc extension'})
        arc['story'].update(desire='Keep their independent story', motif='Old arc motif')
        first['story']['arc_ids'] = [arc['id']]
        chapter = new_chapter('An existing chapter')
        chapter.update(event_ids=[first['id'], second['id']], arc_ids=[arc['id']], purpose='Keep this chapter writing')
        character['events'] = [odd, first, six, second]
        character['relationships'] = [arc]
        character['storyline']['chapters'] = [chapter]
        character['storyline']['brief']['desire'] = 'Keep the character brief'
        character['storyline']['extension'] = {'private': 'existing planning metadata'}
        document['extension'] = {'unrelated': [1, 2, 3]}
        return document

    def test_new_desktop_project_has_six_blank_events_and_only_three_scene_tabs(self):
        character = self.window.project_snapshot()['character']
        self.assertEqual(tuple(event['hearts'] for event in character['events']), ROMANCE_HEARTS)
        self.assertEqual(character['relationships'], [])
        self.assertEqual(character['storyline']['chapters'], [])
        self.assertTrue(all(event['story']['stage'] == 'outline' for event in character['events']))
        self.assertTrue(all(not event['story']['premise'] for event in character['events']))
        self.assertEqual(self.page.selected_hearts, 2)
        self.assertEqual([self.page.events.phases.tabText(i) for i in range(self.page.events.phases.count())],
                         ['When', 'Scene', 'Preview'])
        labels = [tabs.tabText(i) for tabs in self.page.findChildren(QTabWidget) for i in range(tabs.count())]
        self.assertFalse({'Purpose', 'Aftermath', 'Storyline', 'Relationships'}.intersection(labels))
        for old_ui in ('arc_links', 'aftermath'):
            self.assertFalse(hasattr(self.page.events, old_ui), old_ui)
        for key in ('premise', 'conflict', 'outcome', 'before', 'after', 'motif', 'relationship_id'):
            self.assertNotIn(key, self.page.events.story_fields)
        self.assertFalse(self.window.dirty)

    def test_minimum_window_keeps_dialogue_input_and_stage_in_view(self):
        from meetcute.theme import apply_theme
        apply_theme(self.app)
        self.window.show()
        for width, height in ((1360, 900), (1020, 700)):
            with self.subTest(size=(width, height)):
                self.window.resize(width, height)
                for _ in range(6):
                    self.app.processEvents()
                events = self.page.events
                scroll = events.phases.currentWidget()
                self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
                self.assertEqual(scroll.verticalScrollBar().maximum(), 0)
                words = events.beats.fields['text']
                viewport = events.beats.details_scroll.viewport()
                self.assertTrue(viewport.rect().contains(words.mapTo(viewport, words.rect().topLeft())))
                self.assertTrue(viewport.rect().contains(words.mapTo(viewport, words.rect().bottomRight())))
                self.assertTrue(events.actors.canvas.isVisible())

    def test_milestone_navigation_does_not_edit_and_targets_the_chosen_scene(self):
        before = self.window.project_snapshot()
        self.page.milestones.buttons[6].click()
        event = self.page.events.records[self.page.events.current]
        self.assertEqual(self.page.selected_hearts, 6)
        self.assertEqual(event['hearts'], 6)
        self.assertEqual(self.window.project_snapshot(), before)
        self.assertEqual(self.window.project_history.history.undo_count, 0)
        self.page.events.fields['name'].setText('A six-heart conversation')
        edited = self.window.project_snapshot()['character']['events']
        self.assertEqual(next(row for row in edited if row['id'] == event['id'])['name'], 'A six-heart conversation')
        self.assertEqual([row for row in edited if row['id'] != event['id']],
                         [row for row in before['character']['events'] if row['id'] != event['id']])
        self.page.milestones.buttons[10].click()
        self.assertEqual(self.page.events.records[self.page.events.current]['story']['relationship'], 'dating')
        self.page.milestones.buttons[14].click()
        self.assertEqual(self.page.events.records[self.page.events.current]['story']['relationship'], 'married')

    def test_legacy_multipart_and_other_hearts_keep_all_data_and_flat_order(self):
        document = self.legacy_document()
        self.window.load_document(document)
        before = self.window.project_snapshot()
        self.page.milestones.buttons[2].click()
        ids = [self.page.parts.itemData(i) for i in range(self.page.parts.count())]
        expected = [event['id'] for event in document['character']['events'] if event['hearts'] == 2]
        self.assertEqual(ids, expected)
        self.page.parts.setCurrentIndex(1)
        self.assertEqual(self.page.events.records[self.page.events.current]['id'], expected[1])
        odd = document['character']['events'][0]
        self.page.open_event(odd['id'])
        self.assertEqual(self.page.events.records[self.page.events.current]['id'], odd['id'])
        self.assertEqual(self.page.events.records[self.page.events.current]['hearts'], 5)
        self.assertEqual(self.window.project_snapshot(), before)
        self.assertEqual(before['character']['events'], document['character']['events'])
        self.assertEqual(before['character']['relationships'], document['character']['relationships'])
        self.assertEqual(before['character']['storyline'], document['character']['storyline'])
        self.assertEqual(before['extension'], document['extension'])

    def test_saved_empty_project_stays_empty_until_explicit_add_at_selected_hearts(self):
        document = new_project()
        path = self.root / 'saved-empty' / 'character.json'
        save_project(document, path)
        self.assertTrue(self.window.open_path(path))
        self.assertEqual(self.page.events.records, [])
        before = self.window.project_snapshot()
        self.page.milestones.buttons[14].click()
        self.assertEqual(self.page.events.records, [])
        self.assertEqual(self.window.project_snapshot(), before)
        self.assertFalse(self.window.dirty)
        self.page.create_scene_button.click()
        self.assertEqual(len(self.page.events.records), 1)
        self.assertEqual(self.page.events.records[0]['hearts'], 14)
        self.assertEqual(self.page.events.records[0]['story']['relationship'], 'married')
        self.assertEqual(self.window.project_snapshot()['character']['storyline']['chapters'], [])
        self.assertEqual(self.window.project_snapshot()['character']['relationships'], [])
        first_id = self.page.events.records[0]['id']
        self.page.add_scene_button.click()
        self.assertEqual([event['hearts'] for event in self.page.events.records], [14, 14])
        self.assertEqual(self.page.events.records[0]['id'], first_id)
        self.assertNotEqual(self.page.events.records[1]['id'], first_id)
        self.assertEqual(self.page.parts.count(), 2)
        self.window.project_history.undo()
        self.assertEqual([event['id'] for event in self.page.events.records], [first_id])
        self.assertEqual(self.page.selected_hearts, 14)

    def test_blank_draft_becomes_ready_through_editor_and_round_trips(self):
        events = self.page.events
        self.assertFalse(events.mark_ready())
        self.page.milestones.buttons[4].click()
        events.phases.setCurrentIndex(events.SCENE)
        events.beats.fields['text'].setPlainText('I saved this moment for you, @.$h')
        self.assertTrue(events.mark_ready())
        ready = deepcopy(events.records[events.current])
        self.assertEqual(ready['hearts'], 4)
        self.assertEqual(ready['story']['stage'], 'ready')
        patches = compile_story(self.page.character())
        self.assertEqual(len(patches), 1)
        self.assertIn('I saved this moment for you', str(patches))
        path = self.root / 'ready-project' / 'character.json'
        self.assertTrue(self.window.save_to(path))
        saved = load_project(path)
        self.assertEqual(next(event for event in saved['character']['events'] if event['id'] == ready['id']), ready)
        self.assertTrue(self.window.open_path(path))
        self.page.open_event(ready['id'])
        events.fields['name'].setText('A revised title')
        self.assertEqual(events.records[events.current]['story']['stage'], 'scene')
        self.assertEqual(compile_story(self.page.character()), [])
        self.errors.assert_not_called()

    def test_project_undo_preserves_milestone_selection_and_legacy_story_metadata(self):
        self.window.load_document(self.legacy_document())
        self.window.open_section('story')
        self.page.milestones.buttons[6].click()
        baseline = self.window.project_snapshot()
        event_id = self.page.events.records[self.page.events.current]['id']
        self.page.events.fields['name'].setText('Changed six-heart scene')
        edited = self.window.project_snapshot()
        self.assertEqual(self.window.project_history.history.undo_count, 1)
        self.window.project_history.undo()
        self.assertEqual(self.window.project_snapshot(), baseline)
        self.assertEqual(self.window.stack.currentIndex(), SECTION_INDEX['story'])
        self.assertEqual(self.page.selected_hearts, 6)
        self.assertEqual(self.page.events.records[self.page.events.current]['id'], event_id)
        self.window.project_history.redo()
        self.assertEqual(self.window.project_snapshot(), edited)
        self.assertEqual(self.page.selected_hearts, 6)
        self.assertEqual(self.page.character()['relationships'], baseline['character']['relationships'])
        self.assertEqual(self.page.character()['storyline'], baseline['character']['storyline'])

    def test_non_romanceable_disables_10_and_14_heart_tiles_with_tooltip(self):
        expected_tip = "Enable 'Open to romance' in About them to add dating and marriage scenes"
        # When 10/14-heart scenes already exist (count > 0), tiles stay clickable so users can edit/remove them,
        # while adding new scenes is blocked with a clear tooltip on both buttons.
        self.window.identity.fields['romanceable'].setChecked(False)
        self.page.refresh_context()
        for hearts in (2, 4, 6, 8, 10, 14):
            self.assertTrue(self.page.milestones.buttons[hearts].isEnabled())
        self.page.milestones.buttons[10].click()
        self.assertEqual(self.page.selected_hearts, 10)
        self.assertFalse(self.page.add_scene_button.isEnabled())
        self.assertFalse(self.page.create_scene_button.isEnabled())
        self.assertIn("Open to romance", self.page.add_scene_button.toolTip())
        self.assertEqual(self.page.create_scene_button.toolTip(), self.page.add_scene_button.toolTip())

        # When 10/14-heart slots are empty (count == 0), tiles disable with tooltip and empty 10/14 resets to 2.
        document = new_project()
        document['character']['romanceable'] = True
        self.window.load_document(document)
        self.window.open_section('story')
        self.page.milestones.buttons[10].click()
        self.assertEqual(self.page.selected_hearts, 10)
        self.window.identity.fields['romanceable'].setChecked(False)
        self.assertEqual(self.page.selected_hearts, 2)
        for hearts in (2, 4, 6, 8):
            self.assertTrue(self.page.milestones.buttons[hearts].isEnabled())
        for hearts in (10, 14):
            btn = self.page.milestones.buttons[hearts]
            self.assertFalse(btn.isEnabled())
            self.assertEqual(btn.toolTip(), expected_tip)
        self.window.identity.fields['romanceable'].setChecked(True)
        self.page.refresh_context()
        for hearts in (10, 14):
            self.assertTrue(self.page.milestones.buttons[hearts].isEnabled())

    def test_emotion_bar_hidden_and_disabled_on_choice_and_farmer_beats(self):
        beats = self.page.events.beats
        beats.load([
            {'id': 'npc-line', 'kind': 'dialogue', 'actor': '$npc', 'text': 'Hello.'},
            {'id': 'farmer-line', 'kind': 'dialogue', 'actor': 'farmer', 'text': 'You look around.'},
            {'id': 'choice-end', 'kind': 'choice', 'actor': '$npc', 'text': 'Stay for tea?',
             'choices': [{'id': 'c1', 'label': 'Yes', 'text': 'Lovely!$h', 'friendship': 25},
                         {'id': 'c2', 'label': 'No', 'text': 'Next time.$s', 'friendship': 0}]},
        ])
        beats.list.setCurrentRow(0)
        self.assertTrue(beats.emotion_bar.isEnabled())
        self.assertTrue(beats.emotion_bar.isVisibleTo(beats))
        beats.list.setCurrentRow(1)
        self.assertFalse(beats.emotion_bar.isEnabled())
        self.assertFalse(beats.emotion_bar.isVisibleTo(beats))
        beats.list.setCurrentRow(2)
        self.assertFalse(beats.emotion_bar.isEnabled())
        self.assertFalse(beats.emotion_bar.isVisibleTo(beats))

    def test_named_emotes_intuitive_move_music_presets_and_duplicate_beat(self):
        events = self.page.events
        beats = events.beats
        # Named emote picker backed by exact integer IDs.
        beats.add('emote')
        emote_field = beats.fields['emote']
        self.assertEqual(emote_field.value(), 20)
        happy_idx = emote_field.findData(32)
        self.assertGreaterEqual(happy_idx, 0)
        self.assertIn('Happy', emote_field.itemText(happy_idx))
        emote_field.setCurrentIndex(happy_idx)
        self.assertEqual(beats.records[-1]['emote'], 32)
        self.assertIn('Happy emote', beats.list.item(beats.current).text())
        # Intuitive movement beat defaults valid (non-zero) and syncs with dx/dy.
        beats.add('move')
        self.assertEqual((beats.records[-1]['x'], beats.records[-1]['y']), (2, 0))
        self.assertIn('Move Right 2 tiles', beats.list.item(beats.current).text())
        beats.move_direction.setCurrentIndex(beats.move_direction.findData('left'))
        beats.move_steps.setValue(3)
        self.assertEqual((beats.records[-1]['x'], beats.records[-1]['y']), (-3, 0))
        self.assertIn('Move Left 3 tiles', beats.list.item(beats.current).text())
        # Duplicate beat creates a copy with fresh ID right after current beat.
        count_before = len(beats.records)
        orig_id = beats.records[beats.current]['id']
        beats.duplicate()
        self.assertEqual(len(beats.records), count_before + 1)
        self.assertNotEqual(beats.records[beats.current]['id'], orig_id)
        self.assertEqual((beats.records[beats.current]['x'], beats.records[beats.current]['y']), (-3, 0))
        # Music mood presets + custom Stardew cue ID.
        music = events.story_fields['music']
        sweet_idx = music.findData('sweet')
        self.assertGreaterEqual(sweet_idx, 0)
        music.setCurrentIndex(sweet_idx)
        self.assertEqual(events.records[events.current]['story']['music'], 'sweet')
        music.setEditText('customTrack_99')
        self.assertEqual(events.records[events.current]['story']['music'], 'customTrack_99')

    def test_pending_effects_inline_clear_preview_choices_and_cast_names(self):
        from PIL import Image, ImageDraw
        from meetcute_core.story import new_planned_effect, new_beat
        from meetcute.vanilla_story import VanillaStoryDialog

        document = deepcopy(self.window.project_snapshot())
        event = document['character']['events'][0]
        choice = new_beat('choice')
        choice['text'] = 'Walk by the river?'
        choice['choices'][0].update(label='Lead the way', text='Wonderful!$h', friendship=50)
        choice['choices'][1].update(label='Maybe later', text='Oh, okay...$s', friendship=-10)
        event['story']['beats'] = [choice]
        event['story']['planned_effects'] = [new_planned_effect('Adapted vanilla side effect')]
        document['world']['characters'] = [
            {'id': 'comp-1', 'character': {'name': 'Talia', 'internal_name': 'Talia'}},
        ]
        self.window.load_document(document)
        # Also verify malformed companion entries never crash RomancePage.refresh_context.
        self.window.document['world']['characters'].append({'id': '', 'character': {'name': 'Broken', 'internal_name': ''}})
        self.window.open_section('story')
        self.page.refresh_context()
        events = self.page.events
        # Supporting cast display names are preserved across milestone switches (and broken companion doesn't crash).
        self.page.milestones.buttons[4].click()
        self.page.milestones.buttons[2].click()
        self.assertIn('Talia · your cast', events.actors.canvas.names.values())
        # Pending effect blocks ready until inline Clear pending note is clicked.
        self.assertFalse(events.mark_ready())
        self.assertFalse(events.pending_effects_panel.isHidden())
        events.acknowledge_effects_button.click()
        self.assertTrue(events.pending_effects_panel.isHidden())
        self.assertEqual(events.records[events.current]['story']['planned_effects'][0]['resolution'], 'omitted')
        self.assertTrue(events.mark_ready())
        # Choice preview renders DialogueBoxPreview and updates portrait from selected answer reaction ($h vs $s).
        portrait = Image.new('RGBA', (128, 192), '#112233')
        draw = ImageDraw.Draw(portrait)
        draw.rectangle((64, 0, 127, 63), fill='#22aa44')    # $h (index 1)
        draw.rectangle((0, 64, 63, 127), fill='#3344cc')    # $s (index 2)
        events._scene_assets = {'portraits': {'$npc': portrait}}
        events.rehearse()
        self.assertFalse(events.rehearsal_box.isHidden())
        self.assertEqual(events.rehearsal_portrait.pixmap().toImage().pixelColor(10, 10).name(), '#22aa44')
        events.rehearsal_choice_buttons[1].click()
        self.assertEqual(events.rehearsal_choice.currentIndex(), 1)
        self.assertEqual(events.rehearsal_portrait.pixmap().toImage().pixelColor(10, 10).name(), '#3344cc')
        # VanillaStoryDialog hides camera fit buttons alongside stage_panel.
        dialog = VanillaStoryDialog(self.page.character(), self.page)
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.stage_panel.isHidden())
        self.assertTrue(dialog.fit_cast_button.parentWidget() is dialog.stage_panel)
        self.assertTrue(dialog.fit_map_button.parentWidget() is dialog.stage_panel)
        dialog.reject()

    def test_dialogue_keystrokes_memoize_scene_preview(self):
        events = self.page.events
        calls = []
        fake_result = {
            'background': None, 'foreground': None, 'map_size': None,
            'sprites': {}, 'portraits': {}, 'location_label': 'Pelican Town',
            'source_note': 'Map preview unavailable', 'warnings': [], 'key': ('Town', 'female'),
        }

        def fake_resolve(*args, **kwargs):
            calls.append((args, kwargs))
            return fake_result

        # Unpatch update_scene_preview and mock only the core resolver.
        self.preview_patch.stop()
        record = events.records[events.current]
        character = self.page.character()
        events._scene_input_signature = None
        events._scene_assets = {}
        with patch('meetcute_core.scene_preview.resolve_scene_preview', side_effect=fake_resolve):
            events.update_scene_preview(record, character)
            self.assertEqual(len(calls), 1)
            # Editing dialogue text must not re-run resolve_scene_preview.
            record['story']['beats'][0]['text'] = 'Hello!'
            events.update_scene_preview(record, character)
            record['story']['beats'][0]['text'] = 'Hello there, @!'
            events.update_scene_preview(record, character)
            self.assertEqual(len(calls), 1)
            # Changing location DOES re-run resolve_scene_preview.
            record['location'] = 'Saloon'
            events.update_scene_preview(record, character)
            self.assertEqual(len(calls), 2)

    def test_romance_open_event_bool_full_load_reset_examples_menu_and_draft_ready_milestones(self):
        # open_event returns True when found, False when absent.
        first_id = self.page.events.records[0]['id']
        self.assertTrue(self.page.open_event(first_id))
        self.assertFalse(self.page.open_event('missing-event-id'))

        # Browse vanilla examples remains discoverable in both scene header and record menu when scenes exist.
        self.assertEqual(self.page.header_examples_button.text(), 'Browse vanilla examples…')
        self.assertIn('Browse vanilla examples…', [a.text() for a in self.page.events.record_menu.actions()])

        # Milestones distinguish draft vs ready cleanly and paint without bleeding at narrow width / Easy Read.
        self.assertEqual(self.page.milestones.buttons[2].status, '1 draft')
        self.page.milestones.buttons[2].click()
        self.page.events.beats.fields['text'].setPlainText('Ready line, @.$h')
        self.assertTrue(self.page.events.mark_ready())
        self.assertEqual(self.page.milestones.buttons[2].status, '1 ready')
        self.page.add_scene_button.click()
        self.assertEqual(self.page.milestones.buttons[2].status, '1 ready · 1 draft')
        with patch('meetcute.skin.easy_read_enabled', return_value=True):
            for btn in self.page.milestones.buttons.values():
                btn.resize(80, 76)
                self.assertFalse(btn.grab().isNull())

        # Full project load resets _last_parts and selected_hearts back to 2.
        self.page.milestones.buttons[8].click()
        self.assertEqual(self.page.selected_hearts, 8)
        self.assertTrue(self.page._last_parts)
        fresh = new_project()
        self.window.load_document(fresh)
        self.assertEqual(self.page.selected_hearts, 2)
        self.assertEqual(self.page._last_parts, {})


if __name__ == '__main__':
    import unittest
    unittest.main()
