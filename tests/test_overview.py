"""The Overview page and sidebar show what's done and what's next."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QLabel

from meetcute.app import MainWindow, PROGRESS_ROLE, SECTION_INDEX, SECTIONS
from meetcute.pixel_widgets import HeartMeter, StepMedallion
from meetcute_core.progress import STEP_KEYS
from tests.qt_support import QtTestCase


class OverviewTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._lib_tmp = tempfile.TemporaryDirectory(prefix="meetcute-overview-lib-")
        self.addCleanup(self._lib_tmp.cleanup)
        settings = QSettings(str(Path(self._lib_tmp.name) / "settings.ini"), QSettings.Format.IniFormat)
        settings_patch = patch("meetcute.game_import.game_import_settings", return_value=settings)
        settings_patch.start()
        self.addCleanup(settings_patch.stop)
        lib_patch = patch.dict(os.environ, {
            "MEETCUTE_LIBRARY": str(Path(self._lib_tmp.name) / "lib"),
            "MEETCUTE_PROJECTS": str(Path(self._lib_tmp.name) / "projects"),
        })
        lib_patch.start()
        self.addCleanup(lib_patch.stop)
        self.window = MainWindow()

    def tearDown(self):
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()

    def test_sidebar_uses_player_language_with_overview_first(self):
        titles = [self.window.navigation.item(row).text() for row in range(self.window.navigation.count())]
        self.assertEqual(titles, ["Overview", "About them", "Conversations", "Daily routine", "Gifts",
                                  "Heart events", "Letters & quests", "Portraits & sprites", "Home", "Play in Stardew"])
        self.assertEqual(SECTIONS[0][0], "overview")
        self.assertEqual(self.window.navigation.currentRow(), SECTION_INDEX["overview"])

    def test_nav_seals_follow_progress(self):
        row = SECTION_INDEX["identity"]
        self.assertIs(self.window.navigation.item(row).data(PROGRESS_ROLE), False)
        self.assertIsNone(self.window.navigation.item(SECTION_INDEX["overview"]).data(PROGRESS_ROLE))
        self.window.identity.fields["name"].setText("Mira")
        self.window.refresh_progress()
        self.assertIs(self.window.navigation.item(row).data(PROGRESS_ROLE), True)
        self.assertIn("Meet Mira", self.window.navigation.item(row).toolTip())

    def test_typing_refreshes_progress_after_a_pause(self):
        self.window.identity.fields["name"].setText("Theo")
        self.assertTrue(self.window._progress_timer.isActive())

    def test_overview_lists_steps_and_opens_them(self):
        overview = self.window.overview
        self.assertIn("0 of 9 steps complete", overview.steps_text.text())
        self.assertIn("Letters & quests and Home are optional", overview.steps_text.text())
        self.assertEqual(len(overview.step_buttons), 9)
        self.assertIn("name", overview.next_title.text().lower())
        overview.step_buttons["gifts"].click()
        self.assertEqual(self.window.navigation.currentRow(), SECTION_INDEX["gifts"])
        overview.step_buttons["letters"].click()
        self.assertEqual(self.window.navigation.currentRow(), SECTION_INDEX["letters"])
        self.window.open_section("overview")
        overview.next_button.click()
        self.assertEqual(self.window.navigation.currentRow(), SECTION_INDEX["identity"])

    def test_romance_badge_and_project_checklist_without_friendship_counter(self):
        from copy import deepcopy

        document = deepcopy(self.window.document)
        character = document["character"]
        character.update(name="Maren", romanceable=True)
        character["gifts"]["love"] = ["(O)72"]
        self.window.load_document(document)
        before = deepcopy(self.window.document)
        self.window.refresh_progress()
        overview = self.window.overview
        self.assertEqual(overview.romance_chip.text(), "Romanceable")
        self.assertFalse(any("hearts" in label.text().lower() for label in overview.profile_card.findChildren(QLabel)))
        self.assertFalse(overview.findChildren(HeartMeter))
        self.assertIn("2 of 9 steps complete", overview.steps_text.text())
        self.assertEqual(self.window.sidebar_progress.text(), "2/9 steps")
        self.assertEqual(self.window.document, before)

    def test_overview_shows_blockers_from_checks(self):
        self.window.open_section("gifts")
        self.window.open_section("overview")
        self.assertIn("to fix", self.window.overview.blockers.text())
        self.window.overview.review_button.click()
        self.assertEqual(self.window.navigation.currentRow(), SECTION_INDEX["export"])

    def test_journey_rows_use_bespoke_medallions_and_transition_states(self):
        overview = self.window.overview
        self.assertEqual(tuple(overview.step_rows.keys()), STEP_KEYS)
        medallion_keys = []
        for key in STEP_KEYS:
            row = overview.step_rows[key]
            self.assertEqual(row.objectName(), "journeyRow")
            self.assertIsInstance(row.medallion, StepMedallion)
            self.assertEqual(row.medallion.section_key(), key)
            medallion_keys.append(row.medallion.section_key())
        self.assertEqual(len(set(medallion_keys)), len(STEP_KEYS))

        identity_row = overview.step_rows["identity"]
        dialogue_row = overview.step_rows["dialogue"]
        letters_row = overview.step_rows["letters"]
        home_row = overview.step_rows["home"]

        self.assertEqual(letters_row.property("state"), "optional")
        self.assertEqual(letters_row.medallion.state(), "optional")
        self.assertEqual(letters_row.state_badge.text(), "Optional")
        self.assertFalse(letters_row.state_badge.isHidden())

        self.assertEqual(identity_row.property("state"), "next")
        self.assertEqual(identity_row.medallion.state(), "next")
        self.assertEqual(identity_row.medallion.filled(), 0)
        self.assertEqual(identity_row.state_badge.text(), "Next up")
        self.assertEqual(identity_row.state_badge.property("tone"), "info")
        self.assertFalse(identity_row.state_badge.isHidden())
        self.assertEqual(identity_row.open_button.text(), "Open →")
        self.assertEqual(identity_row.open_button.objectName(), "")

        self.assertEqual(dialogue_row.property("state"), "todo")
        self.assertEqual(dialogue_row.medallion.state(), "todo")
        self.assertTrue(dialogue_row.state_badge.isHidden())
        self.assertEqual(dialogue_row.open_button.text(), "Open")
        self.assertEqual(dialogue_row.open_button.objectName(), "quiet")

        self.assertEqual(home_row.property("state"), "optional")
        self.assertEqual(home_row.medallion.state(), "optional")
        self.assertEqual(home_row.state_badge.text(), "Optional")
        self.assertFalse(home_row.state_badge.isHidden())
        self.assertEqual(home_row.open_button.text(), "Open")
        self.assertEqual(home_row.open_button.objectName(), "quiet")

        self.window.identity.fields["name"].setText("Mira")
        self.window.refresh_progress()

        self.assertEqual(identity_row.property("state"), "done")
        self.assertEqual(identity_row.medallion.state(), "done")
        self.assertEqual(identity_row.medallion.filled(), 1)
        self.assertEqual(identity_row.state_badge.text(), "Done")
        self.assertEqual(identity_row.state_badge.property("tone"), "success")
        self.assertFalse(identity_row.state_badge.isHidden())
        self.assertEqual(identity_row.open_button.text(), "Edit")
        self.assertEqual(identity_row.open_button.objectName(), "quiet")

        self.assertEqual(dialogue_row.property("state"), "next")
        self.assertEqual(dialogue_row.medallion.state(), "next")
        self.assertEqual(dialogue_row.open_button.text(), "Open →")
        self.assertEqual(dialogue_row.open_button.objectName(), "")

        # Repeated refresh preserves next/optional medallion states without resetting to todo.
        self.window.refresh_progress()
        self.assertEqual(dialogue_row.medallion.state(), "next")
        self.assertEqual(home_row.medallion.state(), "optional")

    def test_profile_stat_tiles_and_season_emblem_update_on_refresh(self):
        overview = self.window.overview
        self.assertEqual(set(overview.stat_tiles.keys()), {"lines", "stops", "gifts", "events"})
        for tile in overview.stat_tiles.values():
            self.assertEqual(tile.objectName(), "statTile")
        self.assertEqual((overview.season_icon.width(), overview.season_icon.height()), (16, 16))
        self.assertFalse(overview.season_icon.pixmap().isNull())

        from copy import deepcopy
        doc_spring = deepcopy(self.window.document)
        doc_spring["character"]["season"] = "spring"
        doc_spring["character"]["day"] = 14
        self.window.load_document(doc_spring)
        self.window.refresh_progress()
        spring_image = overview.season_icon.pixmap().toImage()
        self.assertEqual(overview.birthday.text(), "Birthday · Spring 14")
        self.assertEqual(overview.season_icon.property("season"), "spring")

        doc_fall = deepcopy(self.window.document)
        character = doc_fall["character"]
        character["season"] = "fall"
        character["day"] = 8
        character["dialogues"] = [
            {"id": "d1", "trigger": "Introduction", "text": "Hello!"},
            {"id": "d2", "trigger": "Mon", "text": "Fresh bread."},
            {"id": "d3", "trigger": "Tue", "text": "Warm oven."},
        ]
        character["schedule"] = [
            {"time": "0800", "location": "Town", "x": 10, "y": 10, "facing": 2},
            {"time": "1400", "location": "Saloon", "x": 12, "y": 18, "facing": 2},
        ]
        character["gifts"] = {
            "love": ["216", "221"],
            "like": ["246"],
            "dislike": ["168"],
            "hate": ["167"],
            "reactions": {},
        }
        character["events"] = [
            {"id": "ev1", "hearts": 2, "title": "Oven trouble"},
            {"id": "ev2", "hearts": 6, "title": "Harvest loaf"},
        ]
        self.window.load_document(doc_fall)
        self.window.refresh_progress()

        self.assertEqual(overview.birthday.text(), "Birthday · Fall 8")
        self.assertEqual(overview.season_icon.property("season"), "fall")
        self.assertNotEqual(overview.season_icon.pixmap().toImage(), spring_image)
        self.assertEqual(overview.stat_values["lines"].text(), "3")
        self.assertEqual(overview.stat_values["stops"].text(), "2")
        self.assertEqual(overview.stat_values["gifts"].text(), "3")
        self.assertEqual(overview.stat_values["events"].text(), "2")

    def test_overview_uses_128px_portrait_compact_stacked_header_and_keyboard_notice(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QBoxLayout

        overview = self.window.overview
        self.assertEqual(overview.portrait.image.width(), 128)
        self.assertEqual(overview.portrait.image.height(), 128)
        self.assertTrue(overview.portrait.is_clickable())
        self.assertEqual(overview._root_layout.contentsMargins().bottom(), 16)

        # _ClickableNotice supports StrongFocus and Enter/Space activation
        self.assertEqual(overview.blockers.focusPolicy(), Qt.FocusPolicy.StrongFocus)
        overview.blockers.setFocus()
        QTest.keyClick(overview.blockers, Qt.Key.Key_Return)
        self.assertEqual(self.window.navigation.currentRow(), SECTION_INDEX["export"])

        # Stacked narrow mode switches profile_card into compact horizontal header
        self.window.open_section("overview")
        self.window.resize(1024, 720)
        self.window.show()
        self.window.designer.show()
        for _ in range(4):
            self.app.processEvents()
        self.assertTrue(overview._stacked)
        self.assertEqual(overview._profile_header.direction(), QBoxLayout.Direction.LeftToRight)
        self.assertEqual(overview._stats_grid.getItemPosition(3)[:2], (0, 3))
        self.assertLess(overview.profile_card.height(), 300)
        self.assertLess(overview.next_card.geometry().top(), 320)

        # _watch_viewport tolerates a previously deleted viewport cleanly
        from PySide6.QtWidgets import QWidget
        stale = QWidget()
        overview._watched_viewport = stale
        stale.deleteLater()
        self.app.processEvents()
        overview._watch_viewport()


if __name__ == "__main__":
    unittest.main()
