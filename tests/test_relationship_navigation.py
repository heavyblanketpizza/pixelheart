"""Legacy relationship checks route clearly without altering preserved data."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from types import SimpleNamespace
from copy import deepcopy
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QListWidgetItem

from meetcute.app import MainWindow, SECTION_INDEX
from meetcute.theme import apply_theme
from meetcute_core.projects import new_project
from meetcute_core.story import new_relationship
from tests.qt_support import QtTestCase


class RelationshipNavigationTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        apply_theme(cls.application)

    def test_legacy_issue_routes_to_visible_notice_without_changing_data_at_minimum_size(self):
        settings = SimpleNamespace(value=lambda *_: "")
        with patch("meetcute.game_import.game_import_settings", return_value=settings):
            window = MainWindow(preload_story=False)
            self.addCleanup(window.deleteLater)
            self.addCleanup(window.close)
            document = new_project()
            arc = new_relationship()
            arc["name"] = "A shared creative life"
            arc["description"] = "Existing relationship notes"
            arc["story"].update(desire="Keep their own ambitions", boundaries="Time alone", married="Shared daily rituals")
            arc["extension"] = {"keep": ["legacy relationship metadata"]}
            document["character"]["relationships"] = [arc]
            document["character"]["storyline"]["extension"] = {"keep": True}
            window.load_document(document)
            window.resize(1020, 700)
            window.show()
            window.open_section("story")
            self.application.processEvents()
            before = window.project_snapshot()
            preserved = deepcopy(before["character"]["relationships"])
            self.assertFalse(hasattr(window, "relationships"))
            for field in ("description", "desire", "boundaries", "married"):
                with self.subTest(field=field):
                    window.open_section("export")
                    path = f"relationships.0.{field}" if field == "description" else f"relationships.0.story.{field}"
                    item = QListWidgetItem("Review this preserved relationship setting")
                    item.setData(Qt.ItemDataRole.UserRole, {"field": path})
                    window.export_page.open_issue(item)
                    self.application.processEvents()
                    self.application.processEvents()
                    self.assertEqual(window.stack.currentIndex(), SECTION_INDEX["story"])
                    self.assertIn("preserved", window.statusBar().currentMessage())
                    self.assertEqual(window.story.dump()["relationships"], preserved)
            self.assertEqual(window.project_snapshot(), before)
            self.assertFalse(window.dirty)

    def test_social_circle_issues_route_to_identity_and_bare_story_anchor_opens_gallery(self):
        settings = SimpleNamespace(value=lambda *_: "")
        with patch("meetcute.game_import.game_import_settings", return_value=settings):
            window = MainWindow(preload_story=False, auto_download_icons=False)

            def _close_window():
                window.dirty = False
                window.close()
                window.deleteLater()

            self.addCleanup(_close_window)
            document = new_project()
            document["character"]["name"] = "Maren"
            document["character"]["relationships"] = [
                {
                    "id": "rel-gus",
                    "name": "Gus",
                    "relation": "Friend",
                    "game_relation": "my mentor",
                    "export_to_game": True,
                },
                {
                    "id": "rel-spaced",
                    "name": "A spaced label",
                    "relation": "Friend",
                    "game_relation": "mentor",
                    "export_to_game": True,
                },
            ]
            window.load_document(document)
            self.application.processEvents()

            for field in (
                "social_circle.0.game_relation",
                "relationships.0.game_relation",
                "relationships.0.export_to_game",
                "relationships.1.game_relation",
            ):
                with self.subTest(field=field):
                    window.open_section("export")
                    item = QListWidgetItem("Review social circle field")
                    item.setData(Qt.ItemDataRole.UserRole, {"field": field})
                    window.export_page.open_issue(item)
                    self.application.processEvents()
                    self.assertEqual(window.stack.currentIndex(), SECTION_INDEX["identity"])
                    self.assertEqual(window.identity.active_subtab(), "social")

            ev = window.story.create_blank_event(2)
            self.assertIsNotNone(ev)
            self.assertIs(window.story.main_stack.currentWidget(), window.story.workspace_stack)
            self.assertTrue(window.open_studio_anchor("story:"))
            self.application.processEvents()
            self.assertEqual(window.stack.currentIndex(), SECTION_INDEX["story"])
            self.assertIs(window.story.main_stack.currentWidget(), window.story.empty_gallery)
            self.assertTrue(window.story.step_bar.isHidden())
            self.assertEqual(window.story.workspace_context().view_mode, "gallery")
