"""Heart events speak plainly: feelings for dialogue steps, and one way to find the game."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication, QPushButton, QToolButton

from meetcute.app import MainWindow
from meetcute.dialogue_tools import EmotionBar
from tests.qt_support import QtTestCase


class HeartEventPolishTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.interior_editor.game_import_settings", return_value=settings))
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=settings))
        self.window = MainWindow(auto_download_icons=False)
        self.window.resize(1360, 900)
        self.window.show()
        self.window.open_section("story")
        self.app.processEvents()
        self.story = self.window.story

    def tearDown(self):
        self.window.autosave.timer.stop()
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_dialogue_steps_have_feeling_buttons(self):
        # Step 3 (DialogueStep) owns dialogue writing and feeling buttons in the 5-step studio.
        self.story.set_current_step(2)
        self.app.processEvents()
        dialogue_step = self.story.dialogue_step
        self.assertTrue(dialogue_step.expression_bar.isVisibleTo(dialogue_step))
        dialogue_step.dialogue_edit.setPlainText("Hello.")
        happy_buttons = [
            btn for btn in dialogue_step.expression_bar.findChildren(QToolButton) if btn.text() == "Happy"
        ]
        self.assertEqual(len(happy_buttons), 1)
        happy_buttons[0].click()
        self.app.processEvents()
        self.assertEqual(self.story.current_event().scenes[0].beats[0].anchor.text, "Hello.$h")

        # Step 4 (StepInspector) shows the clean Moment Summary Card with navigation back to Step 3.
        self.story.set_current_step(3)
        self.app.processEvents()
        inspector = self.story.inspector
        self.assertTrue(inspector.moment_first_mode())
        self.assertTrue(inspector.dlg_moment_card.isVisibleTo(inspector))
        self.assertFalse(inspector.dlg_legacy_host.isVisibleTo(inspector))

        step3_requests: list[bool] = []
        inspector.editDialogueInStep3Requested.connect(lambda: step3_requests.append(True))
        inspector.edit_dialogue_step3_btn.click()
        self.app.processEvents()
        self.assertEqual(step3_requests, [True])
        self.assertEqual(self.story.current_step(), 2)

        # Legacy inline mode keeps EmotionBar intact when moment_first_mode is toggled off.
        self.story.set_current_step(3)
        inspector.set_moment_first_mode(False)
        self.app.processEvents()
        self.assertIsInstance(inspector.dlg_emotion_bar, EmotionBar)
        self.assertTrue(inspector.dlg_emotion_bar.isVisibleTo(inspector))
        inspector.dlg_text_edit.setPlainText("Welcome.")
        inspector.dlg_text_edit.moveCursor(QTextCursor.MoveOperation.End)
        inspector.dlg_emotion_bar.buttons["happy"].click()
        self.app.processEvents()
        self.assertEqual(self.story.current_event().scenes[0].beats[0].anchor.text, "Welcome.$h")
        inspector.set_moment_first_mode(True)

    def test_their_words_ask_in_plain_words(self):
        self.assertIn("say", self.story.dialogue_step.dialogue_edit.placeholderText().lower())
        self.assertIn("say", self.story.inspector.dlg_text_edit.placeholderText().lower())

    def test_one_way_to_find_the_game(self):
        texts = {button.text() for button in self.story.findChildren(QPushButton)}
        self.assertNotIn("Locate Stardew Valley…", texts)
        self.assertTrue(self.window.page_header.isHidden())
