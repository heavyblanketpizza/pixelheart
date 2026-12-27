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


class UnifiedCodecAndAboutThemTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.widgets = []

    def tearDown(self):
        for w in reversed(self.widgets):
            w.close()
            w.deleteLater()
        self.app.processEvents()

    def keep(self, widget):
        self.widgets.append(widget)
        return widget

    def test_emotion_bar_human_mode_tokens_tooltips_and_blank_frame_filtering(self):
        from meetcute.dialogue_tools import DialogueToolsBar
        from meetcute_core.dialogue_codec import FARMER_TOKEN, HEART_TOKEN, NEXT_TALK_MARKER, PAGE_BREAK_MARKER

        self.assertIs(DialogueToolsBar, EmotionBar)
        edit = self.keep(QPlainTextEdit())
        bar = self.keep(EmotionBar(edit, human_mode=True, allow_next_talk=True))

        bar.farmer.click()
        bar.heart.click()
        bar.new_box.click()
        bar.next_talk.click()
        self.assertEqual(
            edit.toPlainText(),
            f"{FARMER_TOKEN}{HEART_TOKEN}{PAGE_BREAK_MARKER}{NEXT_TALK_MARKER}",
        )
        # No raw Stardew codes leak into human-mode tooltips
        for btn in (bar.new_box, bar.next_talk, bar.farmer, bar.heart, *bar.buttons.values()):
            tip = btn.toolTip()
            self.assertNotIn("#$b#", tip)
            self.assertNotIn("#$e#", tip)
            self.assertNotIn("$h", tip)

        # Switching to raw mode restores raw Stardew insertion tokens
        edit.clear()
        bar.set_human_mode(False)
        bar.farmer.click()
        bar.heart.click()
        bar.new_box.click()
        bar.next_talk.click()
        self.assertEqual(edit.toPlainText(), "@<#$b##$e#")

        # Portrait sheet with blank trailing slot #7 hides frame #7 while keeping painted #6
        sheet = self.root / "portraits_blank_tail.png"
        img = Image.new("RGBA", (128, 256), (0, 0, 0, 0))
        for idx in range(7):
            row, col = divmod(idx, 2)
            for y in range(row * 64 + 8, (row + 1) * 64 - 8):
                for x in range(col * 64 + 8, (col + 1) * 64 - 8):
                    img.putpixel((x, y), (180, 110, 90, 255))
        img.save(sheet)
        bar.set_human_mode(True)
        bar.set_portraits(portrait_frames(sheet))
        self.assertIn(6, bar._index_buttons)
        self.assertNotIn(7, bar._index_buttons)

    def test_identity_page_social_circle_subtabs_context_anchors_and_external_refresh(self):
        from PySide6.QtTest import QSignalSpy
        from meetcute.editors import IdentityPage
        from meetcute_core.projects import new_project

        page = self.keep(IdentityPage())
        doc = new_project()
        doc["character"].update(name="Maren", internal_name="Maren", season="fall", day=14)
        doc["character"]["relationships"] = [
            {"id": "rel-1", "name": "Wizard", "relation": "Mentor", "game_relation": "mentor", "export_to_game": True},
            {"id": "rel-2", "name": "Elliott", "relation": "Friend", "game_relation": "", "export_to_game": True},
        ]
        changed_spy = QSignalSpy(page.changed)
        ctx_spy = QSignalSpy(page.contextChanged)
        designer_prompts = []
        page.openDesignerRequested.connect(designer_prompts.append)

        page.load_document(doc)
        self.assertEqual(changed_spy.count(), 0)
        self.assertEqual(page.subtabs.count(), 2)
        self.assertEqual(page.subtabs.tabText(0), "Profile")
        self.assertEqual(page.subtabs.tabText(1), "Social circle")
        self.assertEqual(page.active_subtab(), "profile")

        frag = page.workspace_context_fragment()
        self.assertEqual(frag["birthday_summary"], "Fall 14")
        self.assertEqual(frag["social_circle_count"], 2)
        self.assertEqual(frag["selected_social_npc"], "Wizard")

        # Anchor navigation: social:<npc> and social:profile:<field>
        self.assertTrue(page.focus_anchor("social:Elliott"))
        self.assertEqual(page.active_subtab(), "social")
        self.assertEqual(page.workspace_context_fragment()["selected_social_npc"], "Elliott")
        self.assertGreater(ctx_spy.count(), 0)

        self.assertTrue(page.focus_anchor("social:profile:tagline"))
        self.assertEqual(page.active_subtab(), "profile")

        # Untouched social circle preserves legacy relationships without mutating dump()
        self.assertNotIn("relationships", page.read_character())

        # Adding a connection in Social circle marks dirty and includes relationships in dump()
        page.set_active_subtab("social")
        page.social_circle.add_connection("Gus", relation="Friend", game_relation="", export_to_game=True)
        self.assertEqual(changed_spy.count(), 1)
        dumped = page.read_character()
        self.assertIn("relationships", dumped)
        self.assertEqual(len(dumped["relationships"]), 3)

        # Forwarded Ask AI signal
        page.social_circle.ask_ai_btn.click()
        self.assertEqual(len(designer_prompts), 1)

        # refresh_from_external_edit preserves subtab & selection without emitting changed
        before_changes = changed_spy.count()
        updated_doc = {
            "character": {
                **doc["character"],
                "name": "Alder",
                "season": "winter",
                "day": 8,
                "relationships": [
                    *doc["character"]["relationships"],
                    {"id": "rel-3", "name": "Caroline", "relation": "Tea partner", "game_relation": "neighbor", "export_to_game": True},
                ],
            }
        }
        page.refresh_from_external_edit(updated_doc, receipt={"anchor": "social:Caroline"})
        self.assertEqual(changed_spy.count(), before_changes)
        self.assertEqual(page.active_subtab(), "social")
        self.assertEqual(page.fields["name"].text(), "Alder")
        self.assertEqual(page.workspace_context_fragment()["birthday_summary"], "Winter 8")
        self.assertEqual(page.workspace_context_fragment()["selected_social_npc"], "Caroline")
        self.assertEqual(page.workspace_context_fragment()["social_circle_count"], 4)

    def test_dialogue_page_human_codec_context_anchors_and_external_refresh(self):
        from PySide6.QtTest import QSignalSpy
        from meetcute.editors import DialoguePage

        page = self.keep(DialoguePage())
        changed_spy = QSignalSpy(page.changed)
        records = [
            {"id": "d1", "trigger": "Introduction", "text": "Hello, @!<$h#$b#Nice to meet you.#$e#Still here?$l"},
            {"id": "d2", "trigger": "Mon", "text": "Quiet Monday, @."},
            {"id": "d3", "trigger": "Tue", "text": "$q 10/11 q#Coffee?#$r 10 20 a#Yes!"},
        ]
        page.load_dialogues(records)
        self.assertEqual(changed_spy.count(), 0)

        # Row 0 renders clean human prose with {Farmer}, heart glyph, Next box, and Next talk
        human = page.fields["text"].toPlainText()
        self.assertIn("{Farmer}", human)
        self.assertIn("\u2665", human)
        self.assertIn("--- Next box ---", human)
        self.assertIn("--- Next talk ---", human)
        self.assertNotIn("@", human)
        self.assertNotIn("#$b#", human)
        self.assertNotIn("#$e#", human)
        self.assertNotIn("$h", human)
        # Canonical storage remains 100% lossless
        self.assertEqual(page.read_dialogues()[0]["text"], records[0]["text"])

        # Toggling Show Stardew codes shows raw text without emitting changed
        page.raw_code_toggle.setChecked(True)
        self.assertEqual(page.fields["text"].toPlainText(), records[0]["text"])
        page.raw_code_toggle.setChecked(False)
        self.assertEqual(page.fields["text"].toPlainText(), human)
        self.assertEqual(changed_spy.count(), 0)

        # Branching $q/$r line automatically locks raw mode so nothing is corrupted
        page.list.setCurrentRow(2)
        self.assertTrue(page.raw_code_toggle.isChecked())
        self.assertFalse(page.raw_code_toggle.isEnabled())
        self.assertEqual(page.read_dialogues()[2]["text"], records[2]["text"])

        # Context & anchor navigation
        self.assertTrue(page.focus_anchor("dialogue:everyday:Mon"))
        frag = page.workspace_context_fragment()
        self.assertEqual(frag["selected_dialogue_key"], "Mon")
        self.assertIn("Mondays", frag["selected_dialogue_label"])
        self.assertIn("Weekdays 2/7", frag["dialogue_coverage"])

        # External refresh preserves current record and focuses receipt anchor silently
        page.refresh_from_external_edit(
            {"character": {"dialogues": [
                *records,
                {"id": "d4", "trigger": "Fri", "text": "Happy Friday, @!$h"},
            ]}},
            receipt={"anchor": "dialogue:everyday:Fri"},
        )
        self.assertEqual(changed_spy.count(), 0)
        self.assertEqual(page.workspace_context_fragment()["selected_dialogue_key"], "Fri")
        self.assertEqual(page.fields["text"].toPlainText(), "Happy Friday, {Farmer}!")
        self.assertEqual(page.canonical_text(), "Happy Friday, @!$h")

    def test_codec_mood_summary_formats_custom_portraits_and_dialogue_list_elides_cleanly(self):
        from PySide6.QtCore import Qt
        from meetcute.editors import DialoguePage

        page = self.keep(DialoguePage())
        page.load_dialogues([
            {"id": "c1", "trigger": "Introduction", "text": "Look up at the lantern.$7#$b#Stay warm, @."},
            {"id": "c2", "trigger": "Wed2", "text": "Tea is ready.$8#$b#Have a cup!<$l#$e#See you tomorrow.$12"},
        ])
        page.list.setCurrentRow(0)
        summary0 = page.dialogue_codec.box_mood_summary.text()
        self.assertEqual(summary0, "Box 1: #7 · Box 2: Neutral")
        self.assertNotIn("$7", summary0)

        page.list.setCurrentRow(1)
        summary1 = page.dialogue_codec.box_mood_summary.text()
        self.assertEqual(summary1, "Box 1: #8 · Box 2: Love · Box 3: #12")
        self.assertNotIn("$8", summary1)
        self.assertNotIn("$12", summary1)
        self.assertEqual(page.canonical_text(), "Tea is ready.$8#$b#Have a cup!<$l#$e#See you tomorrow.$12")

        # Left trigger list elides long labels cleanly before the vertical scrollbar with full tooltips
        self.assertEqual(page.list.textElideMode(), Qt.TextElideMode.ElideRight)
        self.assertEqual(page.list.horizontalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.assertFalse(page.list.wordWrap())
        self.assertEqual(page.list.item(0).toolTip(), "The first time they meet")
        self.assertEqual(page.list.item(1).toolTip(), "Wednesdays · 2+ hearts")

        # Every feeling and helper button on EmotionBar is parented to EmotionBar (zero orphan leaks)
        for btn in (*page.emotion_bar._base_widgets, page.emotion_bar.new_box, page.emotion_bar.next_talk,
                    page.emotion_bar.farmer, page.emotion_bar.heart):
            self.assertIs(btn.parent(), page.emotion_bar)

    def test_life_page_codec_engagement_dialogue_anchors_and_external_refresh(self):
        from PySide6.QtTest import QSignalSpy
        from meetcute.life_page import LifePage
        from meetcute_core.life import new_life_record, normalize_life
        from meetcute_core.projects import new_project

        life = LifePage()
        self.addCleanup(life.deleteLater)
        for editor in life.editors.values():
            self.keep(editor)

        doc = new_project()
        char = doc["character"]
        char["name"] = "Clara"
        char["life"] = normalize_life()
        react = new_life_record("dialogues", char)
        react.update(id="r1", name="Rainy morning", text="Stay dry, @!<$h#$b#Here is a towel.")
        spouse_rec = new_life_record("spouse_dialogue", char)
        spouse_rec.update(id="m1", name="Cozy breakfast", text="Good morning, @.$l")
        char["life"]["dialogues"] = [react]
        char["life"]["spouse_dialogue"] = [spouse_rec]
        char["engagement_dialogue"] = ["Can't wait for the wedding, @!$l", "Counting down the days.<$h"]

        changed_spy = QSignalSpy(life.changed)
        life.load(char)
        self.assertEqual(changed_spy.count(), 0)

        # Story reactions uses human prose and clean list snippet without raw codes
        reactions = life.editors["dialogues"]
        self.assertEqual(reactions.fields["text"].toPlainText(), "Stay dry, {Farmer}!\u2665\n--- Next box ---\nHere is a towel.")
        self.assertEqual(reactions.canonical_text(), react["text"])
        self.assertNotIn("@", reactions.list.item(0).text())
        self.assertNotIn("$h", reactions.list.item(0).text())
        self.assertNotIn("#$b#", reactions.list.item(0).text())

        # Marriage engagement dialogue loads losslessly & focuses via dialogue:engagement[:0|1]
        marriage = life.editors["spouse_dialogue"]
        self.assertTrue(life.focus_anchor("dialogue:engagement:1"))
        self.assertFalse(marriage.engagement_card.isHidden())
        self.assertEqual(marriage.engagement_composer.text_edit.toPlainText(), "Counting down the days.\u2665")
        self.assertEqual(marriage.engagement_composer.canonical_text(), "Counting down the days.<$h")

        # Editing engagement line updates canonical list & emits changed
        marriage.engagement_composer.text_edit.setPlainText("Three mornings left, {Farmer}!\u2665")
        self.assertGreater(changed_spy.count(), 0)
        self.assertEqual(life.dump_engagement_dialogue()[1], "Three mornings left, @!<$h")

        # Anchor jumps & context fragments for reactions and marriage
        self.assertTrue(life.focus_anchor("dialogue:reactions:r1"))
        self.assertEqual(life.workspace_context_fragment("dialogues")["selected_dialogue_key"], "r1")
        self.assertTrue(life.focus_anchor("dialogue:marriage:m1"))
        self.assertEqual(life.workspace_context_fragment("spouse_dialogue")["selected_dialogue_key"], "m1")

        # External refresh preserves state silently
        before = changed_spy.count()
        updated = {
            "character": {
                **char,
                "engagement_dialogue": ["See you at the square, @!$l", "Almost married.<$h"],
            }
        }
        life.refresh_from_external_edit(updated, receipt={"anchor": "dialogue:engagement:0"})
        self.assertEqual(changed_spy.count(), before)
        self.assertEqual(marriage.engagement_composer.canonical_text(), "See you at the square, @!$l")

    def test_responsive_layout_no_unescaped_ampersands_and_zero_raw_emojis_under_theme(self):
        import re
        from PySide6.QtWidgets import QAbstractButton, QLabel, QTabBar
        from meetcute.editors import DialoguePage, IdentityPage
        from meetcute.gift_reactions import GiftReactionsPage
        from meetcute.gifts_page import GiftsPage
        from meetcute.life_page import LifePage
        from meetcute.theme import apply_theme
        from meetcute_core.projects import new_project

        prev_sheet = self.app.styleSheet()
        prev_font = self.app.font()
        self.addCleanup(lambda: (self.app.setStyleSheet(prev_sheet), self.app.setFont(prev_font)))
        apply_theme(self.app, content_root=None)
        emoji_re = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000026FF\U00002700-\U000027BF\uFE0F]")
        allowed_ui_glyphs = {"\u2665", "\u2713", "\u25b6", "\u25c0", "\u25b8", "\u25be", "\u2605"}
        single_amp_re = re.compile(r"(?<!&)&(?!&)")

        doc = new_project()
        doc["character"].update(name="Maren", internal_name="Maren")
        doc["character"]["dialogues"] = [
            {"id": "d1", "trigger": "Introduction", "text": "Hello, @!<$h#$b#Nice to meet you."}
        ]

        identity = self.keep(IdentityPage())
        identity.load_document(doc)
        dialogue = self.keep(DialoguePage())
        dialogue.load(doc["character"]["dialogues"])
        life = LifePage()
        self.addCleanup(life.deleteLater)
        for ed in life.editors.values():
            self.keep(ed)
        life.load(doc["character"])
        gifts = self.keep(GiftsPage())
        gifts.load_document(doc)
        reactions = self.keep(GiftReactionsPage())
        reactions.load({"reactions": {"love": "Wonderful, @!<$h"}}, [])

        pages = [
            ("identity", identity),
            ("dialogue", dialogue),
            ("life_dialogues", life.editors["dialogues"]),
            ("life_marriage", life.editors["spouse_dialogue"]),
            ("gifts", gifts),
            ("gift_reactions", reactions),
        ]
        for label_name, widget in pages:
            for width in (636, 758, 1068):
                widget.resize(width, 680)
                widget.show()
                self.app.processEvents()
                # Check tab bars for unescaped '&'
                for bar in widget.findChildren(QTabBar):
                    for idx in range(bar.count()):
                        txt = bar.tabText(idx)
                        self.assertIsNone(
                            single_amp_re.search(txt),
                            f"Unescaped & in {label_name} tab: {txt!r}",
                        )
                # Check visible buttons & labels for raw OS emojis
                from PySide6.QtWidgets import QWidget
                for child in widget.findChildren(QWidget):
                    if not isinstance(child, (QLabel, QAbstractButton)) or not child.isVisible():
                        continue
                    txt = child.text() or ""
                    bad = [ch for ch in emoji_re.findall(txt) if ch not in allowed_ui_glyphs]
                    self.assertEqual(bad, [], f"Raw OS emoji {bad!r} in {label_name}: {txt!r}")
