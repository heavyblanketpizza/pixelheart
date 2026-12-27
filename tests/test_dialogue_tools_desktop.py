"""Dialogue tools: plain-language occasions, feeling buttons and the game-style box."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QSettings
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication, QPlainTextEdit

from meetcute.app import MainWindow
from meetcute.dialogue_tools import DialogueBoxPreview, EmotionBar, TriggerPicker, portrait_frames
from tests.qt_support import QtTestCase


class TriggerPickerTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.picker = TriggerPicker(items=lambda: [("(O)109", "Poppy"), ("(O)18", "Daffodil")])
        self.addCleanup(self.picker.deleteLater)
        self.changes = []
        self.picker.changed.connect(lambda: self.changes.append(self.picker.value()))

    def test_a_day_of_the_week_round_trips_and_edits(self):
        self.picker.set_value("summer_Thu4")
        self.assertEqual(self.picker.occasion.currentData(), "weekday")
        self.assertEqual((self.picker.day.currentData(), self.picker.season.currentData(), self.picker.hearts.currentData()),
                         ("Thu", "summer", 4))
        self.assertEqual(self.picker.value(), "summer_Thu4")
        self.assertIn("summer_Thu4", self.picker.key_label.text())
        self.assertEqual(self.changes, [])
        self.picker.hearts.setCurrentIndex(self.picker.hearts.findData(6))
        self.assertEqual(self.changes, ["summer_Thu6"])

    def test_changing_the_occasion_builds_its_key(self):
        self.picker.set_value("Mon")
        self.picker.occasion.setCurrentIndex(self.picker.occasion.findData("introduction"))
        self.assertEqual(self.picker.value(), "Introduction")
        self.picker.occasion.setCurrentIndex(self.picker.occasion.findData("date"))
        self.assertEqual(self.picker.value(), "spring_1")
        self.picker.occasion.setCurrentIndex(self.picker.occasion.findData("birthday_gift"))
        self.assertEqual(self.picker.value(), "AcceptBirthdayGift_Positive")

    def test_places_and_gifts(self):
        self.picker.set_value("Saloon_Tue")
        self.assertEqual((self.picker.place.value(), self.picker.place_day.currentData()), ("Saloon", "Tue"))
        self.assertEqual(self.picker.value(), "Saloon_Tue")
        self.picker.set_value("AcceptGift_(O)109")
        self.assertEqual(self.picker.gift.currentData(), "(O)109")
        self.assertEqual(self.picker.value(), "AcceptGift_(O)109")
        self.picker.gift.setCurrentIndex(self.picker.gift.findData("(O)18"))
        self.assertEqual(self.changes[-1], "AcceptGift_(O)18")

    def test_an_unchosen_gift_says_so_and_keeps_the_old_key(self):
        picker = TriggerPicker(items=lambda: [])
        self.addCleanup(picker.deleteLater)
        changes = []
        picker.changed.connect(lambda: changes.append(picker.value()))
        picker.set_value("Mon")
        picker.occasion.setCurrentIndex(picker.occasion.findData("gift"))
        self.assertIn("Choose the gift", picker.key_label.text())
        self.assertNotIn("Game key: Mon", picker.key_label.text())
        self.assertEqual((picker.value(), changes), ("Mon", []))
        picker.occasion.setCurrentIndex(picker.occasion.findData("weekday"))
        self.assertEqual(picker.key_label.text(), "Game key: Mon")
        picker.occasion.setCurrentIndex(picker.occasion.findData("gift"))
        picker.gift.setEditText("(O)20")
        picker.gift.lineEdit().editingFinished.emit()
        self.assertEqual(changes, ["AcceptGift_(O)20"])
        self.assertEqual(picker.key_label.text(), "Game key: AcceptGift_(O)20")

    def test_unknown_trigger_survives_selection(self):
        self.picker.set_value("Resort_Bar")
        self.assertEqual(self.picker.occasion.currentData(), "other")
        self.assertEqual(self.picker.value(), "Resort_Bar")
        self.picker.other.setText("eventSeen_3")
        self.assertEqual(self.changes, ["eventSeen_3"])

    def test_empty_gift_search_does_not_select_first_item_and_rejects_spaces(self):
        self.picker.set_value("Mon")
        self.picker.occasion.setCurrentIndex(self.picker.occasion.findData("gift"))
        self.assertEqual(self.picker.gift.currentIndex(), -1)
        self.assertEqual(self.picker.gift.currentText(), "")
        self.assertEqual(self.picker.value(), "Mon")
        self.picker.gift.setEditText("")
        self.picker.gift.lineEdit().editingFinished.emit()
        self.assertEqual(self.picker.gift.currentIndex(), -1)
        self.assertEqual(self.picker.value(), "Mon")
        self.picker.gift.setEditText("Goat Cheese")
        self.picker.gift.lineEdit().editingFinished.emit()
        self.assertEqual(self.picker.value(), "Mon")
        self.assertTrue(self.picker.gift.property("error"))
        self.assertIn("spaces", self.picker.key_label.text())
        self.picker.gift.setEditText("Poppy")
        self.picker.gift.lineEdit().editingFinished.emit()
        self.assertEqual(self.picker.value(), "AcceptGift_(O)109")
        self.assertFalse(self.picker.gift.property("error"))

    def test_trigger_picker_gift_clear_reset_other_validation_place_error_and_signal_block(self):
        # Clear button emits textChanged("") while not loading and clears gift selection cleanly.
        self.picker.set_value("AcceptGift_(O)109")
        self.picker.gift.lineEdit().setText("")
        self.assertEqual(self.picker.gift.currentIndex(), -1)
        self.assertTrue(self.picker.gift.property("error"))

        # Leaving/entering gift occasion resets self.gift so stale gift doesn't leak onto another line.
        self.picker.set_value("AcceptGift_(O)109")
        self.picker.set_value("Mon")
        self.picker.occasion.setCurrentIndex(self.picker.occasion.findData("gift"))
        self.assertEqual(self.picker.gift.currentIndex(), -1)
        self.assertEqual(self.picker.gift.currentText(), "")
        self.assertEqual(self.picker.value(), "Mon")

        # occasion == "other" validates dialogue key syntax and blocks double-firing on switch.
        self.picker.set_value("Mon")
        edited_calls = []
        original_edited = self.picker._edited
        with patch.object(self.picker, "_edited", side_effect=lambda *a: (edited_calls.append(1), original_edited(*a))):
            self.picker.occasion.setCurrentIndex(self.picker.occasion.findData("other"))
        self.assertEqual(len(edited_calls), 1)
        self.picker.other.setText("Invalid Key With Spaces")
        self.assertTrue(self.picker.other.property("error"))
        self.assertEqual(self.picker.value(), "Mon")
        self.picker.other.setText("   ")
        self.assertTrue(self.picker.other.property("error"))
        self.assertEqual(self.picker.value(), "Mon")
        self.picker.other.setText("Resort_Bar")
        self.assertFalse(self.picker.other.property("error"))
        self.assertEqual(self.picker.value(), "Resort_Bar")

        # Place failure sets error property on self.place (and its combo/custom inputs).
        self.picker.occasion.setCurrentIndex(self.picker.occasion.findData("place"))
        self.picker.place.combo.setCurrentIndex(self.picker.place.custom_index)
        self.picker.place.custom.setText("")
        self.assertTrue(self.picker.place.property("error"))
        self.assertTrue(self.picker.place.custom.property("error"))
        self.picker.place.custom.setText("CustomMap_1")
        self.assertFalse(self.picker.place.property("error"))
        self.assertEqual(self.picker.value(), "CustomMap_1")


class EmotionAndBoxTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.edit = QPlainTextEdit()
        self.addCleanup(self.edit.deleteLater)

    def put_cursor(self, position):
        cursor = self.edit.textCursor()
        cursor.setPosition(position)
        self.edit.setTextCursor(cursor)

    def test_feeling_buttons_set_the_box_expression(self):
        bar = EmotionBar(self.edit)
        self.addCleanup(bar.deleteLater)
        self.edit.setPlainText("Hi!#$b#Bye.")
        self.put_cursor(2)
        bar.buttons["happy"].click()
        self.assertEqual(self.edit.toPlainText(), "Hi!$h#$b#Bye.")
        self.put_cursor(len(self.edit.toPlainText()))
        bar.buttons["sad"].click()
        self.assertEqual(self.edit.toPlainText(), "Hi!$h#$b#Bye.$s")
        bar.new_box.click()
        bar.farmer.click()
        self.assertEqual(self.edit.toPlainText(), "Hi!$h#$b#Bye.$s#$b#@")

    def test_buttons_show_the_characters_portraits(self):
        sheet = self.root / "portraits.png"
        Image.new("RGBA", (128, 192), (200, 80, 80, 255)).save(sheet)
        frames = portrait_frames(sheet)
        self.assertEqual(len(frames), 6)
        self.assertEqual((frames[0].width(), frames[0].height()), (64, 64))
        bar = EmotionBar(self.edit)
        self.addCleanup(bar.deleteLater)
        bar.set_portraits(frames)
        self.assertFalse(bar.buttons["love"].icon().isNull())
        self.assertEqual(portrait_frames(None), [])

    def test_the_box_pages_through_the_dialogue(self):
        box = DialogueBoxPreview()
        self.addCleanup(box.deleteLater)
        box.set_dialogue("Hi, @!$h#$b#See you.#$e#Back again?", name="Mira")
        self.assertEqual(box.page_count(), 3)
        self.assertEqual((box.page, box.current().portrait), (0, 1))
        self.assertEqual(box.position.text(), "Box 1 of 3")
        self.assertFalse(box.previous.isEnabled())
        box.next.click()
        box.next.click()
        self.assertEqual(box.position.text(), "Box 3 of 3 · next time you talk")
        self.assertFalse(box.next.isEnabled())
        box.set_dialogue("Hi", name="Mira")
        self.assertEqual(box.page, 0)
        box.grab()

    def test_the_box_says_when_commands_are_shown_as_written(self):
        box = DialogueBoxPreview()
        self.addCleanup(box.deleteLater)
        box.set_dialogue("$q 1/2 q#Yes#$r 1 0 a", name="Mira")
        self.assertIn("as written", box.note.text())
        box.set_dialogue("", name="Mira")
        self.assertEqual(box.page_count(), 0)
        box.grab()

    def test_emotion_bar_highlights_active_frame_adds_custom_frames_and_removes_duplicate_chevron(self):
        sheet = self.root / "portraits8.png"
        Image.new("RGBA", (128, 256), (180, 90, 120, 255)).save(sheet)
        frames = portrait_frames(sheet)
        self.assertEqual(len(frames), 8)
        bar = EmotionBar(self.edit)
        self.addCleanup(bar.deleteLater)
        bar.set_portraits(frames)
        self.edit.setPlainText("Hi!$h#$b#Secret.$7")
        self.put_cursor(2)
        self.assertTrue(bar.buttons["happy"].isChecked())
        self.assertFalse(bar.buttons["neutral"].isChecked())
        self.put_cursor(len(self.edit.toPlainText()))
        self.assertFalse(bar.buttons["happy"].isChecked())
        self.assertTrue(bar._index_buttons[7].isChecked())
        bar.next_talk.click()
        self.assertTrue(self.edit.toPlainText().endswith("#$e#"))

        compact = EmotionBar(self.edit, compact=True)
        self.addCleanup(compact.deleteLater)
        self.assertEqual(compact.menu_button.text(), "Feeling")
        self.assertNotIn("▾", compact.menu_button.text())

    def test_dialogue_box_flags_missing_expression_and_paints_in_easy_read_mode(self):
        sheet = self.root / "portraits6.png"
        Image.new("RGBA", (128, 192), (180, 90, 120, 255)).save(sheet)
        box = DialogueBoxPreview()
        self.addCleanup(box.deleteLater)
        box.set_portraits(portrait_frames(sheet))
        box.set_dialogue("Whoa!$7", name="A Very Long Villager Name That Should Elide")
        self.assertIn("$7", box.note.text())
        self.assertIn("6-frame", box.note.text())
        with patch("meetcute.dialogue_tools.easy_read_enabled", return_value=True):
            self.assertFalse(box.grab().isNull())

    def test_emotion_bar_reflows_between_6_and_3_columns_on_resize(self):
        bar = EmotionBar(self.edit)
        self.addCleanup(bar.deleteLater)
        bar.resize(680, 90)
        bar.show()
        self.app.processEvents()
        self.assertEqual(bar._columns, 6)
        rows_wide = {
            bar.feelings_layout.getItemPosition(bar.feelings_layout.indexOf(w))[0]
            for w in bar._base_widgets
        }
        self.assertEqual(rows_wide, {0})

        bar.resize(420, 120)
        self.app.processEvents()
        self.assertEqual(bar._columns, 3)
        positions_narrow = [
            bar.feelings_layout.getItemPosition(bar.feelings_layout.indexOf(w))[:2]
            for w in bar._base_widgets
        ]
        self.assertEqual(positions_narrow, [(0, 0), (0, 1), (0, 2), (1, 0), (1, 1), (1, 2)])

    def test_box_canvas_hides_advance_triangle_when_empty_and_paints_narrow_easy_read(self):
        from meetcute.skin import COLORS
        from PySide6.QtGui import QColor

        box = DialogueBoxPreview()
        self.addCleanup(box.deleteLater)
        box.resize(560, 220)
        box.show()
        self.app.processEvents()
        accent = QColor(COLORS["accent"]).name()

        # Empty dialogue (page is None): no accent red triangle painted in bottom-right text corner.
        box.set_dialogue("", name="Mira")
        empty_img = box.canvas.grab().toImage()
        has_accent_empty = any(
            empty_img.pixelColor(x, y).name() == accent
            for x in range(200, 420) for y in range(110, empty_img.height())
        )
        self.assertFalse(has_accent_empty)

        # Non-empty dialogue: advance triangle IS painted.
        box.set_dialogue("Hello there, friend! Have a wonderful day in the valley.", name="Mira")
        filled_img = box.canvas.grab().toImage()
        has_accent_filled = any(
            filled_img.pixelColor(x, y).name() == accent
            for x in range(200, 420) for y in range(110, filled_img.height())
        )
        self.assertTrue(has_accent_filled)

        # Narrow width + Easy Read renders cleanly without error.
        box.resize(300, 200)
        self.app.processEvents()
        with patch("meetcute.dialogue_tools.easy_read_enabled", return_value=True):
            self.assertFalse(box.canvas.grab().isNull())


class DialoguePageWiringTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.interior_editor.game_import_settings", return_value=settings))
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=settings))
        self.window = MainWindow(auto_download_icons=False)
        self.page = self.window.dialogue

    def tearDown(self):
        self.window.autosave.timer.stop()
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_list_titles_are_plain_language(self):
        self.page.load([{"id": "a", "trigger": "Introduction", "text": "Hi"},
                        {"id": "b", "trigger": "summer_Thu4", "text": "Warm."}])
        titles = [self.page.list.item(i).text() for i in range(self.page.list.count())]
        self.assertEqual(titles, ["The first time they meet", "Summer Thursdays · 4+ hearts"])

    def test_picker_edits_the_record_and_the_title(self):
        self.page.load([{"id": "a", "trigger": "Mon", "text": "Hi"}])
        picker = self.page.fields["trigger"]
        picker.season.setCurrentIndex(picker.season.findData("fall"))
        self.assertEqual(self.page.dump()[0]["trigger"], "fall_Mon")
        self.assertEqual(self.page.list.item(0).text(), "Fall Mondays")

    def test_switching_records_keeps_triggers(self):
        records = [{"id": "a", "trigger": "Introduction", "text": "Hi"},
                   {"id": "b", "trigger": "Resort_Bar", "text": "Island!"},
                   {"id": "c", "trigger": "Sun4", "text": "Sunday."}]
        self.page.load(records)
        for row in (1, 2, 0, 1):
            self.page.list.setCurrentRow(row)
        self.assertEqual([record["trigger"] for record in self.page.dump()], ["Introduction", "Resort_Bar", "Sun4"])
        self.assertEqual(self.page.fields["trigger"].value(), "Resort_Bar")

    def test_feelings_and_box_follow_the_text(self):
        self.page.load([{"id": "a", "trigger": "Mon", "text": "Hello."}])
        edit = self.page.fields["text"]
        edit.moveCursor(QTextCursor.MoveOperation.End)
        self.page.emotion_bar.buttons["love"].click()
        self.assertEqual(self.page.dump()[0]["text"], "Hello.$l")
        self.assertEqual(self.page.box.current().portrait, 4)

    def test_life_dialogue_editors_have_the_tools(self):
        for kind in ("dialogues", "spouse_dialogue"):
            editor = self.window.life.editors[kind]
            self.assertIsInstance(editor.emotion_bar, EmotionBar)
            self.assertIsInstance(editor.box, DialogueBoxPreview)
        self.assertFalse(hasattr(self.window.life.editors["routines"], "emotion_bar"))

    def test_gift_triggers_belong_to_gift_reactions_and_keep_everyday_key_safe(self):
        picker = self.page.fields["trigger"]
        self.page.load([{"id": "a", "trigger": "Mon", "text": "Hi"}])
        self.assertEqual(picker.occasion.findData("gift"), -1)
        self.assertEqual(picker.occasion.findData("birthday_gift"), -1)
        picker.occasion.setCurrentIndex(picker.occasion.findData("other"))
        picker.other.setText("AcceptGift_(O)309")
        self.assertIn("Gift reactions", picker.key_label.text())
        self.assertEqual(picker.value(), "Mon")
        self.assertGreater(self.window.gift_reactions.subjects.count(), 100)
        self.assertTrue(self.window.gift_reactions.select_gift("(O)309"))
        self.assertIn("Acorn", self.window.gift_reactions.title.text())

    def test_dialogue_page_resets_box_on_row_switch_follows_cursor_filters_and_preserves_duplicate_occasion(self):
        self.page.load([
            {"id": "a", "trigger": "Introduction", "text": "Box one.#$b#Box two.#$e#Box three."},
            {"id": "b", "trigger": "summer_Mon4", "text": "First.#$b#Second."},
        ])
        self.page.box.show_page(2)
        self.assertEqual(self.page.box.page, 2)
        self.page.list.setCurrentRow(1)
        self.assertEqual(self.page.box.page, 0)

        edit = self.page.fields["text"]
        cursor = edit.textCursor()
        cursor.setPosition(len(edit.toPlainText()))
        edit.setTextCursor(cursor)
        self.assertEqual(self.page.box.page, 1)

        self.page.duplicate()
        self.assertEqual(self.page.fields["trigger"].occasion.currentData(), "weekday")
        self.assertEqual(self.page.dump()[-1]["trigger"], "summer_Tue4")
        self.assertIn("Intro ✓", self.page.coverage_label.text())
        self.assertIn("Weekdays 2/7", self.page.coverage_label.text())
        self.assertIn("Seasons 1/4", self.page.coverage_label.text())
        self.assertIn("Hearts 1/5", self.page.coverage_label.text())

        self.page.records.append({"id": "dup", "trigger": "summer_Tue4", "text": "Again."})
        self.page.refresh(len(self.page.records) - 1)
        self.assertFalse(self.page.duplicate_warning.isHidden())
        self.assertIn("summer_Tue4", self.page.duplicate_warning.text())

        self.page.search.setText("Box three")
        visible = [i for i in range(self.page.list.count()) if not self.page.list.item(i).isHidden()]
        self.assertEqual(visible, [0])

        self.page.search.clear()
        while self.page.records:
            self.page.remove()
        self.assertEqual(self.page.editor_stack.currentIndex(), 1)
        self.assertEqual(self.page.fields["trigger"].value(), "")

    def test_dialogue_page_filter_zero_matches_clears_selection_and_add_clears_search_and_respects_max(self):
        from meetcute_core.dialogue_templates import MAX_DIALOGUES

        self.page.load([
            {"id": "a", "trigger": "Introduction", "text": "Hello!"},
            {"id": "b", "trigger": "Mon", "text": "Monday."},
        ])
        self.page.search.setText("nonexistent-filter-text")
        self.assertFalse(self.page.no_matches.isHidden())
        self.assertEqual(self.page.current, -1)
        self.assertEqual(self.page.list.currentRow(), -1)
        self.assertFalse(self.page.editor.isEnabled())
        self.assertFalse(self.page.duplicate_button.isEnabled())
        self.assertFalse(self.page.remove_button.isEnabled())

        # Clearing search restores selection automatically.
        self.page.search.clear()
        self.assertEqual(self.page.current, 0)
        self.assertTrue(self.page.editor.isEnabled())

        # Adding or duplicating clears active search filter and selects the new line.
        self.page.search.setText("Monday")
        self.page.add()
        self.assertEqual(self.page.search.text(), "")
        self.assertEqual(self.page.current, len(self.page.records) - 1)
        self.page.search.setText("Introduction")
        self.page.duplicate()
        self.assertEqual(self.page.search.text(), "")
        self.assertEqual(self.page.current, len(self.page.records) - 1)

        # At MAX_DIALOGUES, add and duplicate are disabled.
        self.page.load([{"id": f"d{i}", "trigger": f"Key_{i}", "text": "Hi"} for i in range(MAX_DIALOGUES)])
        self.assertFalse(self.page.add_button.isEnabled())
        self.assertFalse(self.page.duplicate_button.isEnabled())
        self.assertLessEqual(self.page.fields["text"].height(), 124)

    def test_typed_gift_trigger_commits_on_save_without_focus_loss_and_huge_emotion_token_is_safe(self):
        from meetcute.dialogue_tools import active_emotion_index
        from meetcute_core.projects import load_project

        self.assertEqual(active_emotion_index("Hello $" + "9" * 4400, 10), -1)
        path = self.root / "character.json"
        self.assertTrue(self.window.save_to(path))
        self.window.open_gift_reactions()
        reactions = self.window.gift_reactions
        reactions.search.setText("Coffee")
        self.assertTrue(reactions.select_gift("(O)395"))
        reactions.text.setPlainText("Just the thing!$h")
        self.assertTrue(self.window.save())
        rows = load_project(path)["character"]["dialogues"]
        self.assertEqual(rows[0]["trigger"], "Introduction")
        self.assertEqual(rows[-1]["trigger"], "AcceptGift_(O)395")
        self.assertEqual(rows[-1]["text"], "Just the thing!$h")
