"""Install and playtest the authored NPC from Play in Stardew."""
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from meetcute.app import MainWindow
from meetcute.theme import apply_theme
from meetcute_core.playtesting import content_fingerprint, export_is_current, playtest_cases
from meetcute_core.projects import new_project
from meetcute_core.story import new_beat, new_event
from tests.qt_support import QtTestCase


class PlaytestDesktopTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        apply_theme(cls.application)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='meetcute-playtest-test-')
        self.root = Path(self.temporary.name)
        settings = QSettings(str(self.root / 'settings.ini'), QSettings.Format.IniFormat)
        self._settings_patch = patch('meetcute.game_import.game_import_settings', return_value=settings)
        self._settings_patch.start()
        self._env_patch = patch.dict(os.environ, {
            'MEETCUTE_LIBRARY': str(self.root / 'library'),
            'MEETCUTE_PROJECTS': str(self.root / 'projects'),
        })
        self._env_patch.start()
        self.project_file = self.root / 'project' / 'character.json'
        self.windows = []
        self.errors_patch = patch.object(MainWindow, 'show_error')
        self.errors = self.errors_patch.start()
        self.window = self.make_window()

    def make_window(self):
        window = MainWindow()
        self.windows.append(window)
        return window

    def tearDown(self):
        for window in reversed(self.windows):
            window.dirty = False
            window.close()
            window.deleteLater()
        self.application.processEvents()
        self.errors_patch.stop()
        self._env_patch.stop()
        self._settings_patch.stop()
        self.temporary.cleanup()

    def create(self):
        document = new_project()
        character = document['character']
        character.update(name='Rowan', internal_name='Rowan')
        for index in range(2):
            event = new_event(character, 'first_meeting')
            event.update(name=f'Chapter {index + 1}', hearts=index * 2)
            event['story'].update(stage='scene', beats=[{**new_beat(), 'text': 'Welcome to the valley.$h'}])
            if index:
                event['story']['previous_event_id'] = character['events'][0]['id']
            character['events'].append(event)
        self.window.load_document(document)
        return self.window.playtest

    def artwork(self):
        self.assertTrue(self.window.save_to(self.project_file))
        for kind, dimensions in [('portrait', (128, 192)), ('sprite', (64, 416))]:
            path = self.root / (kind + '.png')
            with Image.new('RGBA', dimensions, (150, 90, 130, 255)) as image:
                image.save(path)
            with patch('meetcute.artwork_page.QFileDialog.getOpenFileName', return_value=(str(path), '')):
                self.window.artwork.upload(kind)
        self.errors.assert_not_called()

    def export(self):
        path = self.root / 'Rowan.zip'
        with patch('meetcute.app.QFileDialog.getSaveFileName', return_value=(str(path), '')), \
             patch('meetcute.app.QMessageBox.information'):
            self.assertTrue(self.window.export_project(), self.window.validate_project())
        self.errors.assert_not_called()
        return path

    def test_first_chapter_exports_installs_and_records_actual_revision_without_later_drafts(self):
        playtest = self.create()
        first_id = self.window.story.events()[0].id
        self.window.story.open_event(first_id)
        self.window.story._on_readiness_status_toggled('ready')
        self.assertEqual(self.window.story.events()[0].status, 'ready')
        self.assertEqual(self.window.story.events()[1].status, 'draft')
        self.artwork()
        archive = self.export()
        self.assertTrue(export_is_current(self.window.document, archive.read_bytes()))
        with zipfile.ZipFile(archive) as zipped:
            content_name = next(name for name in zipped.namelist() if name.endswith('/content.json'))
            content = json.loads(zipped.read(content_name))
        scenes = [entry for entry in content['Changes'] if entry.get('Target') == 'Data/Events/Town']
        self.assertEqual(sum(len(entry['Entries']) for entry in scenes), 1)
        mods = self.root / 'Mods'
        mods.mkdir()
        with patch('meetcute.playtest_page.QFileDialog.getExistingDirectory', return_value=str(mods)):
            playtest.install_mod()
        self.errors.assert_not_called()
        installed = self.window.document['creator']['last_install']
        self.assertTrue(Path(installed['path']).is_dir())
        self.assertEqual(installed['fingerprint'], content_fingerprint(self.window.document))
        playtest.refresh_testing()
        playtest.tests.setCurrentRow(0)
        self.assertTrue(playtest.pass_button.isEnabled())
        playtest.test_notes.setPlainText('Observed clean startup in the test save.')
        playtest.save_test('passed')
        self.assertEqual(self.window.document['creator']['tests']['load']['status'], 'passed')
        self.assertTrue(self.window.save())
        reopened = self.make_window()
        self.assertTrue(reopened.open_path(self.project_file))
        self.assertTrue(export_is_current(reopened.document, archive.read_bytes()))
        self.assertEqual(reopened.document['creator']['tests']['load']['status'], 'passed')
        self.assertFalse(next(case for case in playtest_cases(reopened.document) if case['id'] == 'load')['stale'])
        reopened.dialogue.fields['text'].setPlainText('Changed for the next version.')
        reopened.playtest.refresh_testing()
        self.assertFalse(export_is_current(reopened.document))
        self.assertFalse(reopened.playtest.install_button.isEnabled())
        self.assertFalse(reopened.playtest.pass_button.isEnabled())
        self.assertTrue(next(case for case in playtest_cases(reopened.document) if case['id'] == 'load')['stale'])
        self.errors.assert_not_called()

    def test_observations_before_install_survive_navigation_and_save_without_passing_tests(self):
        playtest = self.create()
        playtest.tests.setCurrentRow(0)
        self.assertFalse(playtest.pass_button.isEnabled())
        playtest.test_notes.setPlainText('Need to ask a friend to check this on their save.')
        playtest.tests.setCurrentRow(1)
        playtest.tests.setCurrentRow(0)
        self.assertEqual(playtest.test_notes.toPlainText(), 'Need to ask a friend to check this on their save.')
        self.assertEqual(self.window.document['creator']['tests']['load']['status'], 'untested')
        self.assertTrue(self.window.save_to(self.project_file))
        reopened = self.make_window()
        self.assertTrue(reopened.open_path(self.project_file))
        reopened.playtest.tests.setCurrentRow(0)
        self.assertEqual(reopened.playtest.test_notes.toPlainText(), 'Need to ask a friend to check this on their save.')
        self.assertFalse(reopened.playtest.pass_button.isEnabled())
        self.errors.assert_not_called()

    def test_playtest_repairs_open_the_related_editor_by_key(self):
        page = self.create()
        first_id = self.window.story.events()[0].id
        self.window.story.open_event(first_id)
        self.window.story._on_readiness_status_toggled('ready')
        page.refresh()
        with patch.object(self.window, 'open_section', wraps=self.window.open_section) as open_section:
            page.tests.setCurrentRow(0)
            page.fix_test()
            open_section.assert_called_with('export')
            event_index = next(index for index, case in enumerate(page.cases) if case.get('event_id'))
            page.tests.setCurrentRow(event_index)
            page.fix_test()
            open_section.assert_called_with('story')
            self.assertEqual(self.window.story.current_event().id, first_id)
        marriage_index = next(index for index, case in enumerate(page.cases) if case['id'] == 'marriage')
        page.tests.setCurrentRow(marriage_index)
        with patch.object(self.window, 'open_life_editor', wraps=self.window.open_life_editor) as open_life:
            page.fix_test()
            open_life.assert_called_once_with('spouse_dialogue')
        self.errors.assert_not_called()

    def test_smapi_analyzer_jump_to_anchor_routes_via_open_studio_anchor(self):
        from meetcute.app import SECTION_INDEX
        from meetcute_core.mail_quests import MailLetter, serialize_mail_letters

        page = self.create()
        doc = self.window.project_snapshot()
        doc['character']['mail'] = serialize_mail_letters([
            MailLetter(id='mail_welcome', slug='welcome_tea', title='Welcome Tea', body='Dear {Farmer}, hello!'),
        ])
        self.window.load_document(doc)

        page.jumpToAnchorRequested.emit('mail:welcome_tea')
        self.assertEqual(self.window.navigation.currentRow(), SECTION_INDEX['letters'])
        self.assertEqual(self.window.letters.active_subtab(), 'mail')
        self.assertEqual(self.window.letters.selected_mail().id, 'mail_welcome')

        page.jumpToAnchorRequested.emit('festival:spring24')
        self.assertEqual(self.window.navigation.currentRow(), SECTION_INDEX['schedule'])
        self.assertEqual(self.window.routine.mode(), 'festivals')
        self.errors.assert_not_called()

    def test_playtest_page_zero_horizontal_overflow_and_single_primary_cta_in_mainwindow(self):
        from PySide6.QtWidgets import QPushButton, QScrollArea

        page = self.create()
        self.window.show_workspace()
        self.window.open_section('export')
        self.window.export_page.tabs.setCurrentIndex(1)
        self.window.designer.setVisible(True)
        self.window.resize(1280, 860)
        self.window.show()
        self.application.processEvents()

        self.assertLessEqual(page.minimumSizeHint().width(), 560)
        scroll = page.parentWidget().parentWidget()
        self.assertIsInstance(scroll, QScrollArea)
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
        self.assertNotEqual(page.pass_button.objectName(), 'primary')
        visible_primaries = [
            b.text() for b in page.findChildren(QPushButton)
            if b.isVisible() and b.objectName() == 'primary'
        ]
        self.assertLessEqual(len(visible_primaries), 1, visible_primaries)

        self.window.designer.setVisible(False)
        self.window.resize(1120, 860)
        self.application.processEvents()
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
        self.errors.assert_not_called()


if __name__ == '__main__':
    unittest.main()
