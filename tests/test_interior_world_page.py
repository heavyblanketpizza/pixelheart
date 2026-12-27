"""World integration applies interior edits to the selected place atomically."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QDialog

from meetcute.editors import IdentityPage, SchedulePage
from meetcute.life_page import LifePage
from meetcute.romance_page import RomancePage
from meetcute.world_page import WorldPage
from meetcute_core.interiors import new_interior, floor_cells
from meetcute_core.projects import new_project, save_project, load_project
from meetcute_core.world import new_location, new_companion, exported_location_id
from meetcute_core.life import new_life_record
from meetcute_core.story import new_event, new_actor, new_beat
from tests.qt_support import QtTestCase

try:
    from .test_world import make_map
except ImportError:
    from test_world import make_map


class InteriorWorldPageTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.directory)
        test = self

        class Window:
            def __init__(self):
                self.document = new_project()
                self.project_file = None
                self.errors = []
                self.identity = IdentityPage()
                self.identity.load(self.document["character"])

            def ensure_saved(self):
                if self.project_file is None:
                    self.project_file = test.root / "project" / "character.json"
                    self.document["world"] = test.page.dump()
                    save_project(self.document, self.project_file)
                    test.page.load(load_project(self.project_file)["world"])
                return True

            def show_error(self, title, message):
                self.errors.append((title, message))

        self.window = Window()
        self.extra_widgets = []
        self.page = WorldPage(self.window)
        self.page.load()

    def tearDown(self):
        for widget in self.extra_widgets:
            widget.close()
            widget.deleteLater()
        self.page.close()
        self.page.deleteLater()
        self.window.identity.close()
        self.window.identity.deleteLater()
        self.app.processEvents()

    def two_locations(self):
        self.page.add_location()
        self.page.add_location()
        self.page.world["locations"][0].update(name="First", internal_name="First")
        self.page.world["locations"][1].update(name="Second", internal_name="Second")
        self.page.select_location(1)
        return self.page.world["locations"][1]["id"]

    def test_first_save_keeps_selected_place_and_applies_residence_design(self):
        identity = self.two_locations()
        design = new_interior()
        spy = QSignalSpy(self.page.changed)
        with patch("meetcute.interior_editor.InteriorEditor") as constructor:
            dialog = constructor.return_value
            dialog.exec.return_value = QDialog.DialogCode.Accepted
            dialog.result_design = deepcopy(design)
            self.page.design_interior()
            constructor.assert_called_once_with(self.window.project_file, None, "residence", self.page,
                                                resident_name=self.window.document["character"]["name"], allow_rebase=False)
        self.assertFalse(self.window.errors)
        self.assertEqual(self.page.world["locations"][self.page.location_index]["id"], identity)
        self.assertNotIn("interior", self.page.world["locations"][0])
        record = self.page.world["locations"][1]
        self.assertEqual(record["interior"], design)
        self.assertIsNone(record["map"])
        self.assertEqual([record["entry_x"], record["entry_y"]], design["entry"])
        self.assertIn((record["exit_x"], record["exit_y"]), floor_cells(design))
        self.assertNotEqual((record["exit_x"], record["exit_y"]), tuple(design["entry"]))
        self.assertEqual(spy.count(), 1)

    def test_cancelled_first_design_preserves_place_records(self):
        identity = self.two_locations()
        before = self.page.dump()
        spy = QSignalSpy(self.page.changed)
        with patch("meetcute.interior_editor.InteriorEditor") as constructor:
            constructor.return_value.exec.return_value = QDialog.DialogCode.Rejected
            constructor.return_value.result_design = new_interior()
            self.page.design_interior()
        self.assertEqual(self.page.dump(), before)
        self.assertEqual(self.page.world["locations"][self.page.location_index]["id"], identity)
        self.assertEqual(spy.count(), 0)

    def test_assign_home_updates_document_and_identity_form_together(self):
        self.page.add_location()
        record = self.page.world["locations"][0]
        record.update(internal_name="CustomResidence", entry_x=4, entry_y=10, interior=new_interior())
        self.page.select_location(0)
        spy = QSignalSpy(self.page.changed)
        self.page.assign_home()
        expected = {"home_map": "CustomResidence", "home_x": 4, "home_y": 10}
        for key, value in expected.items():
            self.assertEqual(self.window.document["character"][key], value)
            self.assertEqual(self.window.identity.dump()[key], value)
        self.assertEqual(spy.count(), 1)

    def test_spouse_design_uses_fixed_section_and_cannot_assign_separate_home(self):
        self.page.add_location()
        record = self.page.world["locations"][0]
        record.update(spouse_room=True, room_x=4, room_y=7)
        self.page.select_location(0)
        before_home = self.window.document["character"]["home_map"]
        design = new_interior("spouse")
        with patch("meetcute.interior_editor.InteriorEditor") as constructor:
            constructor.return_value.exec.return_value = QDialog.DialogCode.Accepted
            constructor.return_value.result_design = design
            self.page.design_interior()
            constructor.assert_called_once_with(self.window.project_file, None, "spouse", self.page,
                                                resident_name=self.window.document["character"]["name"], allow_rebase=False)
        record = self.page.world["locations"][0]
        self.assertEqual(record["interior"]["kind"], "spouse")
        self.assertEqual((record["interior"]["width"], record["interior"]["height"]), (6, 9))
        self.assertEqual((record["room_x"], record["room_y"]), (0, 0))
        self.assertTrue(self.page.assign_home_button.isHidden())
        self.assertFalse(self.page.location_fields["spouse_room"].isEnabled())
        self.page.assign_home()
        self.assertEqual(self.window.document["character"]["home_map"], before_home)

    def test_importing_tmx_replaces_design_and_reenables_generic_map_editor(self):
        self.page.add_location()
        self.page.world["locations"][0]["interior"] = new_interior()
        self.page.select_location(0)
        source = make_map(self.root / "source")
        with patch("meetcute.world_page.QFileDialog.getOpenFileName", return_value=(str(source), "")):
            self.page.import_location()
        self.assertFalse(self.window.errors)
        record = self.page.world["locations"][0]
        self.assertNotIn("interior", record)
        self.assertTrue(record["map"])
        self.assertTrue(self.page.edit_map_button.isEnabled())
        self.assertTrue(self.page.location_fields["spouse_room"].isEnabled())

    def test_reopening_design_and_error_preserve_existing_state(self):
        self.page.add_location()
        self.page.world["locations"][0]["interior"] = new_interior()
        self.page.select_location(0)
        self.window.ensure_saved()
        before = self.page.dump()
        with patch("meetcute.interior_editor.InteriorEditor", side_effect=ValueError("Invalid texture reference")):
            self.page.design_interior()
        self.assertEqual(self.page.dump(), before)
        self.assertIn("Invalid texture reference", self.window.errors[-1][1])

    def test_empty_home_has_three_roles_and_keeps_place_management_in_settings(self):
        self.assertEqual(self.page.build_home_button.text(), "Build residence…")
        self.assertEqual(self.page.design_spouse_button.text(), "Design spouse room…")
        self.assertEqual(self.page.room_switch.count(), 3)
        self.assertEqual(self.page.room_switch.tabText(0), "Their home")
        self.assertEqual(self.page.room_switch.tabText(1), "Spouse room (after marriage)")
        self.assertEqual(self.page.room_switch.tabText(2), "Spouse patio (after marriage)")
        self.assertTrue(self.page.story_place_button.isHidden())
        self.assertTrue(self.page.settings_dialog.isHidden())
        self.assertTrue(self.page.location_advanced.isHidden())
        self.assertFalse(self.page.tabs.isTabVisible(1))
        self.assertTrue(self.page.location_list.isHidden())
        self.assertFalse(self.page.remove_buttons[self.page.location_panel].isEnabled())
        self.page.place_advanced_toggle.click()
        self.assertTrue(self.page.story_place_button.isHidden())
        self.assertFalse(self.page.location_advanced.isHidden())
        self.assertTrue(self.page.tabs.isTabVisible(1))
        self.page.place_advanced_toggle.click()
        self.assertTrue(self.page.location_advanced.isHidden())
        self.assertFalse(self.page.tabs.isTabVisible(1))

    def test_build_home_opens_designer_and_assigns_accepted_home_without_map_setup(self):
        self.window.document["character"].update(name="TestNPC", internal_name="TestNPC")
        self.window.identity.load(self.window.document["character"])
        before_home = self.window.document["character"]["home_map"]
        with patch("meetcute.interior_editor.InteriorEditor") as constructor:
            dialog = constructor.return_value
            dialog.result_design = new_interior()
            def accept():
                self.assertEqual(self.window.document["character"]["home_map"], before_home)
                self.assertEqual(len(self.page.world["locations"]), 1)
                self.assertEqual(load_project(self.window.project_file)["world"]["locations"], [])
                return QDialog.DialogCode.Accepted
            dialog.exec.side_effect = accept
            self.page.build_home_button.click()
        self.assertFalse(self.window.errors)
        record = self.page.world["locations"][0]
        self.assertEqual((record["name"], record["internal_name"]), ("TestNPC's home", "TestNPCHome"))
        self.assertEqual(record["interior"], new_interior())
        self.assertEqual(self.window.document["character"]["home_map"], "TestNPCHome")
        self.assertEqual(self.window.identity.dump()["home_map"], "TestNPCHome")
        self.assertTrue(self.page.location_advanced.isHidden())
        self.assertEqual(self.page.build_home_button.text(), "Edit residence…")
        self.assertTrue(self.page.assign_home_button.isHidden())

    def test_residence_action_reopens_current_npcs_home_and_updates_entry(self):
        self.page.add_location()
        self.page.world["locations"][0].update(internal_name="TheirHome", interior=new_interior())
        self.page.assign_home()
        identity = self.page.world["locations"][0]["id"]
        self.page.add_location()
        design = new_interior()
        design["entry"] = [5, 10]
        with patch("meetcute.interior_editor.InteriorEditor") as constructor:
            constructor.return_value.exec.return_value = QDialog.DialogCode.Accepted
            constructor.return_value.result_design = design
            self.page.build_home()
        self.assertEqual(len(self.page.world["locations"]), 2)
        self.assertFalse(self.window.errors)
        self.assertEqual(self.page.world["locations"][self.page.location_index]["id"], identity)
        self.assertEqual(self.window.document["character"]["home_map"], "TheirHome")
        self.assertEqual(self.window.identity.dump()["home_x"], 5)
        self.assertEqual(self.window.identity.dump()["home_y"], 10)

    def test_residence_map_rename_keeps_assignment_and_protects_designed_entry(self):
        self.page.add_location()
        self.page.world["locations"][0]["interior"] = new_interior()
        self.page.assign_home()
        self.window.identity.fields["tagline"].setText("Unsaved character detail")
        self.page.location_fields["internal_name"].setText("RenamedHome")
        self.page.location_fields["entry_x"].setValue(5)
        self.page.location_fields["entry_y"].setValue(6)
        for character in (self.window.document["character"], self.window.identity.dump()):
            self.assertEqual(character["home_map"], "RenamedHome")
            self.assertEqual((character["home_x"], character["home_y"]), (2, 2))
        self.assertFalse(self.page.location_fields["entry_x"].isEnabled())
        for character in (self.window.document["character"], self.window.identity.dump()):
            self.assertEqual(character["tagline"], "Unsaved character detail")

    def test_removing_residence_restores_valid_base_game_home(self):
        self.page.add_location()
        self.page.assign_home()
        self.page.remove_location()
        defaults = new_project()["character"]
        for key in ("home_map", "home_x", "home_y"):
            self.assertEqual(self.window.identity.dump()[key], defaults[key])
            self.assertEqual(self.window.document["character"][key], defaults[key])
        self.assertEqual(self.page.build_home_button.text(), "Build residence…")

    def test_residence_edits_preserve_explicit_npc_standing_tile(self):
        self.page.add_location()
        self.page.assign_home()
        character = self.window.identity.dump()
        character.update(home_x=7, home_y=8)
        self.window.identity.load(character)
        self.page.location_fields["name"].setText("Cozy cottage")
        self.page.location_fields["internal_name"].setText("Cottage")
        self.page.location_fields["entry_x"].setValue(3)
        self.page.location_fields["entry_y"].setValue(6)
        with patch("meetcute.interior_editor.InteriorEditor") as constructor:
            constructor.return_value.exec.return_value = QDialog.DialogCode.Accepted
            constructor.return_value.result_design = new_interior()
            self.page.build_home()
        self.assertFalse(self.window.errors)
        for character in (self.window.document["character"], self.window.identity.dump()):
            self.assertEqual(character["home_map"], "Cottage")
            self.assertEqual((character["home_x"], character["home_y"]), (7, 8))

    def moving_home(self):
        self.page.add_location()
        record = self.page.world["locations"][0]
        record.update(internal_name="TheirHome", interior=new_interior(), entry_x=4, entry_y=10,
                      exit_x=8, exit_y=11)
        self.page.assign_home()
        self.page._update_home("TheirHome", 7, 8)
        self.window.ensure_saved()
        record = self.page.world["locations"][0]
        design = deepcopy(record["interior"])
        design["rooms"][0]["x"] += 2
        design["entry"][0] += 2
        return record, design

    def accept_design(self, design):
        with patch("meetcute.interior_editor.InteriorEditor") as constructor:
            constructor.return_value.exec.return_value = QDialog.DialogCode.Accepted
            constructor.return_value.result_design = design
            self.assertTrue(self.page.design_interior())
        self.assertFalse(self.window.errors)

    def test_room_move_keeps_explicit_home_and_exit_with_room_even_when_old_tiles_remain_valid(self):
        record, design = self.moving_home()
        self.assertIn((7, 8), floor_cells(design))
        self.assertIn((8, 11), floor_cells(design))
        self.accept_design(design)
        self.assertEqual((record["exit_x"], record["exit_y"]), (10, 11))
        self.assertEqual((record["entry_x"], record["entry_y"]), (6, 10))
        for character in (self.window.document["character"], self.window.identity.dump()):
            self.assertEqual((character["home_x"], character["home_y"]), (9, 8))
        self.assertIn("Save project", self.page.interior_notice.text())
        self.window.document["world"] = self.page.dump()
        save_project(self.window.document, self.window.project_file)
        reopened = load_project(self.window.project_file)
        self.assertEqual((reopened["character"]["home_x"], reopened["character"]["home_y"]), (9, 8))
        saved_home = reopened["world"]["locations"][0]
        self.assertEqual((saved_home["exit_x"], saved_home["exit_y"]), (10, 11))

    def test_room_move_updates_live_routes_and_scene_starts_without_rewriting_relative_moves(self):
        record, design = self.moving_home()
        character = deepcopy(self.window.document["character"])
        exported_map = exported_location_id(record, character)
        character["schedule"] = [
            {"time": "600", "location": "TheirHome", "x": 7, "y": 8, "facing": "down", "activity": "Read", "custom": "keep"},
            {"time": "900", "location": "Town", "x": 7, "y": 8, "facing": "down", "activity": "Walk"},
        ]
        routine = new_life_record("routines")
        routine.update(stops=[dict(character["schedule"][0], location=exported_map)], custom="keep")
        character.setdefault("life", {})["routines"] = [routine]
        event = new_event(character)
        event.update(location=exported_map, custom="keep")
        actor = new_actor()
        actor.update(x=8, y=9, custom="keep")
        beat = new_beat("move")
        beat.update(x=-1, y=1)
        event["story"].update(stage="ready", actors=[actor], beats=[beat])
        character["events"] = [event]
        self.window.schedule = SchedulePage()
        self.extra_widgets.append(self.window.schedule)
        self.window.schedule.load(character["schedule"])
        self.window.life = LifePage()
        self.window.life.window = self.window
        self.extra_widgets.extend(self.window.life.editors.values())
        self.window.life.load(character)
        self.window.story = RomancePage(self.window)
        self.extra_widgets.append(self.window.story)
        self.window.story.load(character)

        self.assertNotEqual(self.window.document["character"]["events"], self.window.story.dump()["events"])
        self.accept_design(design)
        for snapshot in (self.window.document["character"], {
                "schedule": self.window.schedule.dump(), "life": self.window.life.dump(),
                "events": self.window.story.dump()["events"]}):
            self.assertEqual((snapshot["schedule"][0]["x"], snapshot["schedule"][0]["y"]), (9, 8))
            self.assertEqual(snapshot["schedule"][0]["custom"], "keep")
            self.assertEqual(snapshot["schedule"][1], character["schedule"][1])
            stop = snapshot["life"]["routines"][0]["stops"][0]
            self.assertEqual((stop["x"], stop["y"]), (9, 8))
            self.assertEqual(snapshot["life"]["routines"][0]["custom"], "keep")
            scene = snapshot["events"][0]
            self.assertEqual(scene["schema_version"], 2)
            self.assertEqual((scene["scenes"][0]["actors"][0]["x"], scene["scenes"][0]["actors"][0]["y"]), (10, 9))
            self.assertEqual(scene["status"], "ready")
            self.assertEqual(scene["extra"]["top_extensions"]["custom"], "keep")
        self.assertIn("Room moved: review scene blocking and walking routes.", self.page.interior_notice.text())
        self.assertFalse(self.page.interior_notice.isHidden())

    def test_translated_explicit_home_is_not_mistaken_for_old_entry(self):
        record, design = self.moving_home()
        self.page._update_home("TheirHome", 2, 10)
        self.accept_design(design)
        self.assertEqual((self.window.identity.dump()["home_x"], self.window.identity.dump()["home_y"]), (4, 10))
        self.assertEqual((record["entry_x"], record["entry_y"]), (6, 10))

    def test_room_move_updates_legacy_bundled_characters_and_keeps_unrelated_points(self):
        record, design = self.moving_home()
        bundled = new_companion("Archived character")
        character = bundled["character"]
        character.update(home_map=exported_location_id(record, self.window.document["character"]), home_x=7, home_y=8)
        character["schedule"] = [{"location": "TheirHome", "x": "8", "y": "9", "custom": "keep"},
                                 {"location": "TheirHome", "x": 20, "y": 9}]
        self.page.world["characters"].append(bundled)
        self.accept_design(design)
        self.assertEqual((character["home_x"], character["home_y"]), (9, 8))
        self.assertEqual(character["schedule"][0], {"location": "TheirHome", "x": 10, "y": 9, "custom": "keep"})
        self.assertEqual(character["schedule"][1], {"location": "TheirHome", "x": 20, "y": 9})

    def test_cancelled_room_move_preserves_home_exit_and_authored_destinations(self):
        record, design = self.moving_home()
        self.window.document["character"]["schedule"] = [{"location": "TheirHome", "x": 7, "y": 8}]
        before_world, before_character = self.page.dump(), deepcopy(self.window.document["character"])
        with patch("meetcute.interior_editor.InteriorEditor") as constructor:
            constructor.return_value.exec.return_value = QDialog.DialogCode.Rejected
            constructor.return_value.result_design = design
            self.assertFalse(self.page.design_interior())
        self.assertEqual(self.page.dump(), before_world)
        self.assertEqual(self.window.document["character"], before_character)

    def test_room_move_keeps_other_places_entrances_and_return_arrivals_with_room(self):
        record, design = self.moving_home()
        entrances = []
        for alias in ("TheirHome", exported_location_id(record, self.window.document["character"]), "Town"):
            self.page.add_location()
            entrance = self.page.world["locations"][-1]["entrance"]
            entrance.update(map=alias, x=7, y=8, arrival_x=8, arrival_y=9)
            entrances.append(entrance)
        self.page.select_location(0)
        self.accept_design(design)
        for entrance in entrances[:2]:
            self.assertEqual((entrance["x"], entrance["y"], entrance["arrival_x"], entrance["arrival_y"]), (9, 8, 10, 9))
        self.assertEqual(entrances[2], {"map": "Town", "x": 7, "y": 8, "arrival_x": 8, "arrival_y": 9, "confirmed": False})

    def test_cancelled_new_home_leaves_no_pending_record_on_disk_or_in_memory(self):
        before = self.page.dump()
        home = self.window.document["character"]["home_map"]
        spy = QSignalSpy(self.page.changed)
        with patch("meetcute.interior_editor.InteriorEditor") as constructor:
            constructor.return_value.exec.return_value = QDialog.DialogCode.Rejected
            self.page.build_home()
        self.assertEqual(self.page.dump(), before)
        self.assertEqual(load_project(self.window.project_file)["world"], before)
        self.assertEqual(self.window.document["character"]["home_map"], home)
        self.assertEqual(self.page.location_index, -1)
        self.assertEqual(spy.count(), 0)

    def test_cancel_or_error_creating_another_home_restores_previous_selection(self):
        identity = self.two_locations()
        before = self.page.dump()
        with patch("meetcute.interior_editor.InteriorEditor", side_effect=ValueError("Missing library")):
            self.page.build_home()
        self.assertEqual(self.page.dump(), before)
        self.assertEqual(self.page.world["locations"][self.page.location_index]["id"], identity)
        self.assertEqual(load_project(self.window.project_file)["world"], before)
        self.assertIn("Missing library", self.window.errors[-1][1])

    def test_cancelling_project_save_never_creates_a_place_or_opens_designer(self):
        with patch.object(self.window, "ensure_saved", return_value=False), patch("meetcute.interior_editor.InteriorEditor") as constructor:
            self.page.build_home()
            constructor.assert_not_called()
        self.assertEqual(self.page.world["locations"], [])

    def test_spouse_action_creates_once_and_reopens_existing_room(self):
        self.window.document["character"].update(name="TestNPC", internal_name="TestNPC")
        self.window.identity.load(self.window.document["character"])
        before_home = self.window.document["character"]["home_map"]
        with patch("meetcute.interior_editor.InteriorEditor") as constructor:
            constructor.return_value.exec.return_value = QDialog.DialogCode.Accepted
            constructor.return_value.result_design = new_interior("spouse")
            self.page.design_spouse_room()
        record = self.page.world["locations"][0]
        self.assertEqual(record["name"], "TestNPC's spouse room")
        self.assertEqual(record["internal_name"], "TestNPCSpouseRoom")
        self.assertTrue(record["spouse_room"])
        self.assertEqual(self.window.document["character"]["home_map"], before_home)
        identity = record["id"]
        with patch("meetcute.interior_editor.InteriorEditor") as constructor:
            constructor.return_value.exec.return_value = QDialog.DialogCode.Rejected
            self.page.design_spouse_room()
            self.assertEqual(constructor.call_args.args[1], new_interior("spouse"))
        self.assertEqual(len(self.page.world["locations"]), 1)
        self.assertEqual(self.page.world["locations"][0]["id"], identity)

    def test_advanced_tools_cannot_create_a_second_spouse_room(self):
        self.page.add_location()
        self.page.world["locations"][0].update(spouse_room=True, interior=new_interior("spouse"))
        self.page.add_location()
        self.assertFalse(self.page.location_fields["spouse_room"].isEnabled())
        self.page.location_fields["spouse_room"].setChecked(True)
        self.assertFalse(self.page.world["locations"][1]["spouse_room"])
        self.window.ensure_saved()
        before = self.page.dump()
        with patch("meetcute.map_workshop.MapWorkshop") as constructor:
            dialog = constructor.return_value
            dialog.exec.return_value = QDialog.DialogCode.Accepted
            dialog.result_reference = "assets/maps/unused/map.tmx"
            dialog.result_is_spouse_room = True
            self.page.create_map()
        self.assertEqual(self.page.dump(), before)
        self.assertEqual(self.window.errors[-1][0], "Spouse room already exists")

    def test_issue_navigation_reveals_advanced_dependency_editor(self):
        self.page.add_dependency()
        self.page.open_issue("world.dependencies.0.minimum_version")
        self.assertTrue(self.page.tabs.isTabVisible(1))
        self.assertEqual(self.page.tabs.currentIndex(), 1)
        self.assertEqual(self.page.dependency_list.currentRow(), 0)

    def test_build_home_creates_unique_safe_identity_and_preserves_existing_place(self):
        self.window.document["character"].update(name="TestNPC", internal_name="TestNPC")
        self.window.identity.load(self.window.document["character"])
        self.page.add_location()
        existing = self.page.world["locations"][0]
        existing.update(name="Existing home", internal_name="testnpchome")
        before = deepcopy(existing)
        with patch("meetcute.interior_editor.InteriorEditor") as constructor:
            constructor.return_value.exec.return_value = QDialog.DialogCode.Accepted
            constructor.return_value.result_design = new_interior()
            self.page.build_home()
        self.assertEqual(self.page.world["locations"][0], before)
        self.assertEqual(self.page.world["locations"][1]["internal_name"], "TestNPCHome2")

    def test_place_limit_blocks_new_home_but_existing_spouse_room_can_be_edited(self):
        records = []
        for index in range(32):
            record = new_location()
            record.update(name=f"Place {index}", internal_name=f"Place{index}")
            records.append(record)
        records[3].update(spouse_room=True, interior=new_interior("spouse"))
        self.page.load({**self.page.dump(), "locations": records})
        with patch("meetcute.interior_editor.InteriorEditor") as constructor:
            self.page.build_home()
            constructor.assert_not_called()
            self.assertIn("32 places", self.window.errors[-1][1])
            constructor.return_value.exec.return_value = QDialog.DialogCode.Rejected
            self.page.design_spouse_room()
            constructor.assert_called_once()
        self.assertEqual(len(self.page.world["locations"]), 32)
        self.assertEqual(self.page.location_index, 3)

    def test_copy_history_assets_preserves_ora_layer_files_before_cleanup(self):
        from PIL import Image
        from meetcute_core.interiors import import_atlas
        from meetcute_core.pixel_layers import blank_painting, load_layers, save_layers
        from meetcute_core.pixel_raster import brush_mask
        draft_file = self.page._history_project_file()
        draft_root = draft_file.parent
        doc = blank_painting("tilesheet", 32, 16)
        doc.add_layer("Detail")
        doc.begin_edit("Pencil")
        doc.paint(brush_mask([(2, 2)], 1, (32, 16)), (200, 40, 40, 255))
        doc.commit_edit()
        png_path = self.root / "painted-tiles.png"
        doc.flatten().save(png_path)
        png_bytes = png_path.read_bytes()
        atlas = import_atlas(png_path, draft_root)
        save_layers(draft_root, doc, png_bytes)
        self.assertIsNotNone(load_layers(draft_root, png_bytes))
        self.page.add_location()
        design = new_interior()
        design["atlas"] = atlas
        self.page.world["locations"][0]["interior"] = design
        target = self.root / "saved_project" / "character.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        self.assertIsNone(self.page.copy_history_assets(target))
        self.page.reset_history_resources()
        restored = load_layers(target.parent, png_bytes)
        self.assertIsNotNone(restored)
        self.assertEqual([layer.name for layer in restored.layers], ["Layer 1", "Detail"])

    def test_open_settings_on_untouched_residence_draft_materializes_and_opens_entrance_form(self):
        from PySide6.QtCore import QSettings
        self.addCleanup(self.page.reset_workspace)
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        with patch("meetcute.interior_editor.game_import_settings", return_value=settings):
            self.page.activate_workspace()
        self.assertIsNotNone(self.page.interior_editor)
        self.assertEqual(self.page.world["locations"], [])
        self.page.open_settings(connection=True)
        self.assertTrue(self.page.settings_dialog.isVisible())
        self.assertEqual(len(self.page.world["locations"]), 1)
        self.assertEqual(self.page.detail_stacks[self.page.location_panel].currentIndex(), 0)
        self.assertTrue(self.page.connection_button.isChecked())
        self.assertFalse(self.page.warps_card.isHidden())
        self.assertEqual(self.page.readiness.property("tone"), "warning")
        self.assertFalse(self.window.errors)
        self.page.settings_dialog.close()

    def test_world_page_flush_disposes_patio_and_open_issue_and_doorway_switch_workspace(self):
        from PySide6.QtCore import QSettings
        from meetcute.game_connection import game_connection
        self.addCleanup(self.page.reset_workspace)
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.interior_editor.game_import_settings", return_value=settings))
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=settings))
        # Activate patio tab, then verify flush_editor disposes it and disconnects game_connection.changed
        self.page.room_switch.setCurrentIndex(2)
        patio = self.page.patio_editor
        self.assertIsNotNone(patio)
        self.assertTrue(self.page.flush_editor())
        self.assertIsNone(self.page.patio_editor)
        self.assertTrue(patio._disposed)
        with patch("meetcute.patio_editor.game_folder", side_effect=AssertionError("disposed patio must not refresh")):
            game_connection().changed.emit()
        # Add a residence, switch to catalogue workspace (index 1), verify open_issue switches back to rooms (0)
        self.page.add_location()
        record = self.page.world["locations"][0]
        record.update(name="Home", internal_name="Home", interior=new_interior())
        self.page.select_location(0)
        self.page.assign_home()
        self.page.home_switch.setCurrentIndex(1)
        self.assertEqual(self.page.home_stack.currentIndex(), 1)
        self.page.open_issue("world.locations.0.interior")
        self.assertEqual(self.page.home_switch.currentIndex(), 0)
        self.assertEqual(self.page.home_stack.currentIndex(), 0)
        self.assertIsNotNone(self.page.interior_editor)
        # Switch to patio and catalogue, then call edit_doorway -> must switch to rooms (0), dispose patio, open residence entry tool
        self.page.room_switch.setCurrentIndex(2)
        self.assertIsNotNone(self.page.patio_editor)
        self.page.home_switch.blockSignals(True)
        self.page.home_switch.setCurrentIndex(1)
        self.page.home_switch.blockSignals(False)
        self.page.home_stack.setCurrentIndex(1)
        self.page.select_location(0)
        self.page.edit_doorway()
        self.assertEqual(self.page.home_switch.currentIndex(), 0)
        self.assertEqual(self.page.home_stack.currentIndex(), 0)
        self.assertIsNone(self.page.patio_editor)
        self.assertIsNotNone(self.page.interior_editor)
        self.assertEqual(self.page.interior_editor.tool.currentData(), "entry")

    def test_patio_editor_lifecycle_confirmation_and_animation_controls(self):
        from PIL import Image
        from PySide6.QtWidgets import QMessageBox
        from meetcute.patio_editor import PatioEditor
        project = save_project(new_project(), self.root / "patio_ux" / "character.json")
        sprite = self.root / "patio-sprite.png"
        Image.new("RGBA", (64, 128), (180, 100, 90, 255)).save(sprite)
        editor = PatioEditor(None, project, self.window.document["character"], sprite_path=sprite)
        self.extra_widgets.append(editor)
        editor.start_empty()
        editor.activity.setCurrentIndex(editor.activity.findData("animate"))
        editor.add_frame(1)
        editor.add_frame(2)
        editor.add_frame(3)
        # Frame reorder moves selected frame left/right cleanly
        editor.frame_list.setCurrentRow(1)
        editor.move_frame_left_button.click()
        self.assertEqual([f[0] for f in editor.patio["animation"]["frames"]], [2, 1, 3])
        self.assertEqual(editor.frame_list.currentRow(), 0)
        editor.move_frame_right_button.click()
        self.assertEqual([f[0] for f in editor.patio["animation"]["frames"]], [1, 2, 3])
        self.assertEqual(editor.frame_list.currentRow(), 1)
        # Offset nudge + reset button
        editor.offset_x.setValue(6)
        editor.offset_y.setValue(-4)
        self.assertTrue(editor.reset_offset_button.isEnabled())
        editor.reset_offset_button.click()
        self.assertEqual(editor.patio["animation"]["offset"], [0, 0])
        self.assertFalse(editor.reset_offset_button.isEnabled())
        # Timer runs when visible, pauses on hideEvent, resumes on showEvent if playing, stays stopped when paused
        editor.show()
        self.app.processEvents()
        self.assertTrue(editor.preview_timer.isActive())
        editor.hide()
        self.assertFalse(editor.preview_timer.isActive())
        editor.show()
        self.app.processEvents()
        self.assertTrue(editor.preview_timer.isActive())
        editor.play_preview_button.click()
        self.assertEqual(editor.play_preview_button.text(), "Play")
        self.assertFalse(editor.preview_timer.isActive())
        editor.hide()
        editor.show()
        self.app.processEvents()
        self.assertFalse(editor.preview_timer.isActive())
        # Non-empty patio asks confirmation before wiping
        with patch("meetcute.patio_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.No) as ask:
            editor.remove_patio()
        ask.assert_called_once()
        self.assertIsNotNone(editor.patio)
        with patch("meetcute.patio_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes) as ask:
            editor.remove_patio()
        ask.assert_called_once()
        self.assertIsNone(editor.patio)

    def test_location_picker_custom_selection_clears_value_and_emits_changed_and_readiness_tones(self):
        from meetcute.location_picker import MapSelector
        selector = MapSelector("Town")
        self.extra_widgets.append(selector)
        spy = QSignalSpy(selector.changed)
        selector.combo.setCurrentIndex(selector.custom_index)
        self.assertEqual(selector.value(), "")
        self.assertEqual(spy.count(), 1)
        self.assertNotIn("Pelican Town", selector.hint.text())
        # Readiness and connection_error semantic tones
        from meetcute_core.interiors import doorway_exit, ensure_doorway
        self.page.add_location()
        design = ensure_doorway(new_interior())
        sheet = self.root / "tone-tiles.png"
        from PIL import Image
        Image.new("RGBA", (16, 16), (90, 80, 70, 255)).save(sheet)
        design["atlas"] = {"asset": "tone-tiles.png", "columns": 1, "tile_count": 1}
        record = self.page.world["locations"][0]
        record.update(name="House", internal_name="House", interior=design,
                      entry_x=design["entry"][0], entry_y=design["entry"][1],
                      exit_x=doorway_exit(design)[0], exit_y=doorway_exit(design)[1])
        self.window.project_file = self.root / "character.json"
        record["entrance"]["confirmed"] = False
        self.page.select_location(0)
        self.assertEqual(self.page.readiness.property("tone"), "warning")
        # Invalid entrance (same trigger and return) -> connection_error has tone="error"
        self.page.entrance_fields["arrival_x"].setValue(self.page.entrance_fields["x"].value())
        self.page.entrance_fields["arrival_y"].setValue(self.page.entrance_fields["y"].value())
        self.page.confirm_entrance()
        self.assertFalse(self.page.connection_error.isHidden())
        self.assertEqual(self.page.connection_error.property("tone"), "error")
        # Valid entrance -> readiness transitions to tone="success"
        self.page.entrance_fields["arrival_y"].setValue(self.page.entrance_fields["y"].value() + 1)
        self.page.confirm_entrance()
        self.assertEqual(self.page.readiness.property("tone"), "success", self.page.readiness.text())

    def test_patio_editor_palette_exits_erase_start_over_resets_activity_and_source_restores(self):
        from PIL import Image
        from meetcute.patio_editor import PatioEditor
        project = save_project(new_project(), self.root / "patio_proj" / "character.json")
        sheet = self.root / "patio-sheet.png"
        Image.new("RGBA", (32, 16), (80, 140, 90, 255)).save(sheet)
        sprite = self.root / "npc-sprite.png"
        Image.new("RGBA", (64, 128), (220, 120, 80, 255)).save(sprite)
        editor = PatioEditor(None, project, self.window.document["character"], sprite_path=sprite)
        self.extra_widgets.append(editor)
        editor.start_empty()
        self.assertTrue(editor.open_own_sheet(str(sheet)))
        # Picking a tile exits Erase or Standing spot mode back to Paint
        editor.set_tool("erase")
        self.assertEqual(editor.tool, "erase")
        editor.palette.select(1, 0)
        self.assertEqual(editor.tool, "paint")
        self.assertTrue(editor.tool_buttons["paint"].isChecked())
        editor.set_tool("stand")
        editor.palette.select(0, 0)
        self.assertEqual(editor.tool, "paint")
        # Start over resets activity from animate back to stand when frames are empty
        editor.activity.setCurrentIndex(editor.activity.findData("animate"))
        editor.add_frame(0)
        self.assertEqual(editor.activity.currentData(), "animate")
        editor.start_empty()
        self.assertEqual(editor.activity.currentData(), "stand")
        self.assertTrue(editor.animation_panel.isHidden())
        # Canvas area height stays compact so controls remain visible
        self.assertLessEqual(editor.canvas_area.minimumHeight(), 340)
        # Sprite loaded onto PatioCanvas renders cleanly
        self.assertFalse(editor.canvas.sprite.isNull())
        editor.canvas.grab()
        # view_state preserves source on restoration
        saved_view = editor.view_state()
        self.assertEqual(saved_view["source"], "Your tilesheet")
        reopened = PatioEditor(editor.patio, project, self.window.document["character"], view=saved_view)
        self.extra_widgets.append(reopened)
        self.assertEqual(reopened.source.currentText(), "Your tilesheet")

    def test_map_workshop_palette_exits_erase_checks_release_button_and_supports_redo(self):
        from PIL import Image
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from meetcute.map_workshop import MapWorkshop
        project = save_project(new_project(), self.root / "map_proj" / "character.json")
        sheet = self.root / "map-sheet.png"
        Image.new("RGBA", (32, 16), (110, 150, 95, 255)).save(sheet)
        dialog = MapWorkshop(project)
        self.extra_widgets.append(dialog)
        dialog.set_preset("spouse_room")
        dialog.load_tilesheet(sheet)
        # Picking a tile from TilesetPalette exits Erase mode back to Paint
        dialog.tool.setCurrentIndex(dialog.tool.findData("erase"))
        self.assertEqual(dialog.canvas.tool, "erase")
        press = QMouseEvent(
            QMouseEvent.Type.MouseButtonPress,
            QPointF(42, 8),
            QPointF(42, 8),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        dialog.palette.mousePressEvent(press)
        self.assertEqual(dialog.tool.currentData(), "paint")
        self.assertEqual(dialog.canvas.tool, "paint")
        self.assertEqual(dialog.canvas.tile, 2)
        # Releasing RightButton during a LeftButton drag must not end the stroke prematurely
        history_before = len(dialog.draft.history)
        cell = 16 * dialog.canvas.scale
        p0 = QPointF(cell + 4, cell + 4)
        p1 = QPointF(2 * cell + 4, cell + 4)
        dialog.canvas.mousePressEvent(QMouseEvent(
            QMouseEvent.Type.MouseButtonPress, p0, p0,
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        ))
        dialog.canvas.mouseReleaseEvent(QMouseEvent(
            QMouseEvent.Type.MouseButtonRelease, p0, p0,
            Qt.MouseButton.RightButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        ))
        dialog.canvas.mouseMoveEvent(QMouseEvent(
            QMouseEvent.Type.MouseMove, p1, p1,
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        ))
        dialog.canvas.mouseReleaseEvent(QMouseEvent(
            QMouseEvent.Type.MouseButtonRelease, p1, p1,
            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        ))
        # Both tiles should be in a single undo entry
        self.assertEqual(len(dialog.draft.history), history_before + 1)
        self.assertEqual(dialog.draft.layers["Back"][1 * 6 + 1], 2)
        self.assertEqual(dialog.draft.layers["Back"][1 * 6 + 2], 2)
        self.assertTrue(dialog.undo_button.isEnabled())
        self.assertFalse(dialog.redo_button.isEnabled())
        # Undo + Redo restores tiles and updates button states
        dialog.undo()
        self.assertEqual(dialog.draft.layers["Back"][1 * 6 + 1], 0)
        self.assertEqual(dialog.draft.layers["Back"][1 * 6 + 2], 0)
        self.assertTrue(dialog.redo_button.isEnabled())
        dialog.redo()
        self.assertEqual(dialog.draft.layers["Back"][1 * 6 + 1], 2)
        self.assertEqual(dialog.draft.layers["Back"][1 * 6 + 2], 2)
        self.assertFalse(dialog.redo_button.isEnabled())
        # New edit clears redo history
        dialog.undo()
        self.assertTrue(dialog.redo_button.isEnabled())
        dialog.fill_layer()
        self.assertFalse(dialog.redo_button.isEnabled())

    def test_map_workshop_uses_natural_columns_resets_coords_on_leave_and_fits_768p(self):
        from PIL import Image
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from meetcute.map_workshop import MapWorkshop, TilesetPalette
        project = save_project(new_project(), self.root / "map_cols" / "character.json")
        # 12 columns × 2 rows tilesheet (192×32 px)
        wide_sheet = self.root / "wide-sheet.png"
        Image.new("RGBA", (192, 32), (100, 140, 120, 255)).save(wide_sheet)
        dialog = MapWorkshop(project)
        self.extra_widgets.append(dialog)
        # Initial height fits comfortably on 1366x768 displays (<= 720px)
        self.assertLessEqual(dialog.height(), 720)
        dialog.load_tilesheet(wide_sheet)
        # Palette preserves natural 12-column sheet layout with scrolling
        self.assertEqual(dialog.palette.columns, 12)
        self.assertEqual(dialog.palette.width(), 12 * TilesetPalette.CELL)
        self.assertEqual(dialog.palette.height(), 2 * TilesetPalette.CELL)
        # Clicking column 10, row 0 selects tile 11
        click = QMouseEvent(
            QMouseEvent.Type.MouseButtonPress,
            QPointF(10 * TilesetPalette.CELL + 5, 5),
            QPointF(10 * TilesetPalette.CELL + 5, 5),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        dialog.palette.mousePressEvent(click)
        self.assertEqual(dialog.canvas.tile, 11)
        # Hover updates coordinates; leaveEvent resets coordinate readout
        cell = 16 * dialog.canvas.scale
        move = QMouseEvent(
            QMouseEvent.Type.MouseMove,
            QPointF(2 * cell + 4, 3 * cell + 4),
            QPointF(2 * cell + 4, 3 * cell + 4),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        dialog.canvas.mouseMoveEvent(move)
        self.assertIn("Tile X 2", dialog.position.text())
        dialog.canvas.leaveEvent(QEvent(QEvent.Type.Leave))
        self.assertEqual(dialog.position.text(), dialog._DEFAULT_POSITION_TEXT)

    def test_world_page_context_fragment_focus_anchors_and_external_refresh(self):
        from PySide6.QtCore import QSettings

        self.addCleanup(self.page.reset_workspace)
        settings = QSettings(str(self.root / "settings_ctx.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.interior_editor.game_import_settings", return_value=settings))
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=settings))

        ctx_spy = QSignalSpy(self.page.contextChanged)
        changed_spy = QSignalSpy(self.page.changed)

        # Set up a residence with furniture, a spouse room, a story place, and a dependency
        rug_def = {
            "id": "rug-1",
            "name": "Cozy Rug",
            "kind": "rug",
            "width": 1,
            "height": 1,
            "tiles": [[0]],
        }
        res_design = new_interior("residence")
        res_design["catalog"] = [deepcopy(rug_def)]
        res_design["furniture"] = [{"id": "f1", "item_id": "rug-1", "x": 3, "y": 5}]
        spouse_design = new_interior("spouse")
        spouse_design["catalog"] = [deepcopy(rug_def)]
        spouse_design["furniture"] = [
            {"id": "s1", "item_id": "rug-1", "x": 2, "y": 5},
            {"id": "s2", "item_id": "rug-1", "x": 3, "y": 5},
        ]

        self.page.add_location()
        self.page.world["locations"][0].update(
            id="loc-res", name="Maren's Cottage", internal_name="MarenHome", interior=res_design
        )
        self.page.select_location(0)
        self.page.assign_home()

        self.page.add_location()
        self.page.world["locations"][1].update(
            id="loc-spouse", name="Maren's Spouse Room", internal_name="MarenSpouse",
            spouse_room=True, interior=spouse_design,
        )

        self.page.add_location()
        self.page.world["locations"][2].update(
            id="loc-atelier", name="Old Atelier", internal_name="MarenAtelier",
        )

        self.page.add_dependency()
        self.page.world["dependencies"][0]["id"] = "Author.CozyTiles"

        # 1. home:residence
        self.assertTrue(self.page.focus_anchor("home:residence"))
        frag = self.page.workspace_context_fragment()
        self.assertEqual(frag["subtab"], "home")
        self.assertEqual(frag["active_location_id"], "MarenHome")
        self.assertEqual(frag["active_room_name"], "Maren's Cottage")
        self.assertEqual(frag["placed_furniture_count"], 1)

        # 2. home:spouse
        self.assertTrue(self.page.focus_anchor("home:spouse"))
        frag = self.page.workspace_context_fragment()
        self.assertEqual(frag["subtab"], "spouse_room")
        self.assertEqual(frag["active_location_id"], "MarenSpouse")
        self.assertEqual(frag["active_room_name"], "Maren's Spouse Room")
        self.assertEqual(frag["placed_furniture_count"], 2)

        # 3. home:patio
        self.assertTrue(self.page.focus_anchor("home:patio"))
        frag = self.page.workspace_context_fragment()
        self.assertEqual(frag["subtab"], "spouse_patio")
        self.assertEqual(frag["active_location_id"], "spouse_patio")
        self.assertEqual(frag["active_room_name"], "Spouse patio")

        # 4. home:catalogue
        self.assertTrue(self.page.focus_anchor("home:catalogue"))
        frag = self.page.workspace_context_fragment()
        self.assertEqual(frag["subtab"], "catalogue")
        self.assertEqual(frag["active_room_name"], "Furniture catalogue")
        self.assertIsNone(frag["placed_furniture_count"])

        # 5. home:location:<id_or_idx> (story place opens settings dialog)
        self.assertTrue(self.page.focus_anchor("home:location:MarenAtelier"))
        self.assertTrue(self.page.settings_dialog.isVisible())
        self.assertEqual(self.page.location_index, 2)
        self.page.settings_dialog.hide()

        # 6. home:dependency:<id>
        self.assertTrue(self.page.focus_anchor("home:dependency:Author.CozyTiles"))
        self.assertTrue(self.page.settings_dialog.isVisible())
        self.assertEqual(self.page.tabs.currentIndex(), 1)
        self.assertEqual(self.page.dependency_index, 0)
        self.page.settings_dialog.hide()

        # Unknown location/dependency returns False cleanly
        self.assertFalse(self.page.focus_anchor("home:location:DoesNotExist"))
        self.assertFalse(self.page.focus_anchor("home:dependency:DoesNotExist"))
        self.assertGreater(ctx_spy.count(), 0)

        # refresh_from_external_edit preserves active room without emitting changed
        self.assertTrue(self.page.focus_anchor("home:spouse"))
        before_changes = changed_spy.count()
        updated_doc = {"world": deepcopy(self.page.dump()), "character": deepcopy(self.window.document["character"])}
        updated_doc["world"]["locations"][1]["name"] = "Clara's Spouse Room"
        self.page.refresh_from_external_edit(updated_doc)
        self.assertEqual(changed_spy.count(), before_changes)
        self.assertEqual(self.page._room_kind, "spouse")
        self.assertEqual(self.page.workspace_context_fragment()["active_room_name"], "Clara's Spouse Room")


if __name__ == "__main__":
    unittest.main()
