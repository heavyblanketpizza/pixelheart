"""Exercise deterministic fields through their real authoring pages."""

import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from copy import deepcopy
import unittest

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QComboBox, QGridLayout, QSpinBox

from meetcute.editors import IdentityPage, SchedulePage, combo, number, set_value
from meetcute.life_page import LifePage, _choices
from meetcute.location_picker import MapSelector
from meetcute.route_map import RouteMapPanel
from meetcute.schedule_time import ScheduleTime, game_minutes
from meetcute_core.projects import new_project
from tests.qt_support import QtTestCase


def stop(time="600", location="Town"):
    return {"id": "stable-stop", "time": time, "location": location,
            "x": 32, "y": 62, "facing": "down", "activity": "Read a book"}


class DeterministicEditorTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.widgets = []

    def tearDown(self):
        for widget in self.widgets:
            widget.close()
            widget.deleteLater()
        self.app.processEvents()

    def keep(self, widget):
        self.widgets.append(widget)
        return widget

    def identity(self):
        page = self.keep(IdentityPage())
        page.load(new_project()["character"])
        return page

    def schedule(self, records=None):
        page = self.keep(SchedulePage())
        page.load([stop()] if records is None else records)
        return page

    def test_identity_exposes_only_explicit_game_gender_choices(self):
        page = self.identity()
        picker = page.fields["gender"]
        self.assertFalse(picker.isEditable())
        self.assertEqual([(picker.itemText(i), picker.itemData(i)) for i in range(picker.count())],
                         [("Woman", "Female"), ("Man", "Male"), ("Unspecified", "Undefined")])
        self.assertNotIn("pronouns", page.fields)
        self.assertEqual(page.dump()["gender"], "Undefined")
        spy = QSignalSpy(page.changed)
        picker.setCurrentIndex(picker.findData("Female"))
        self.assertEqual(page.dump()["gender"], "Female")
        self.assertEqual(spy.count(), 1)

    def test_legacy_identity_load_uses_exact_pronoun_migration_without_editing(self):
        page = self.identity()
        spy = QSignalSpy(page.changed)
        for pronouns, expected in (("she/her", "Female"), ("he/him", "Male"),
                                   ("they/them", "Undefined"), ("she/they", "Undefined")):
            with self.subTest(pronouns=pronouns):
                source = new_project()["character"]
                source.pop("gender")
                source["pronouns"] = pronouns
                saved = deepcopy(source)
                page.load(source)
                self.assertEqual(page.dump()["gender"], expected)
                self.assertEqual(source, saved)
        self.assertEqual(spy.count(), 0)

    def test_explicit_gender_takes_precedence_over_legacy_pronouns(self):
        page = self.identity()
        source = new_project()["character"]
        source.update(gender="Male", pronouns="she/her")
        page.load(source)
        self.assertEqual(page.dump()["gender"], "Male")

    def test_identity_stores_game_id_after_friendly_location_selection(self):
        page = self.identity()
        picker = page.fields["home_map"]
        self.assertIsInstance(picker, MapSelector)
        spy = QSignalSpy(page.changed)
        picker.combo.setCurrentIndex(picker.combo.findData("SeedShop"))
        self.assertEqual(page.dump()["home_map"], "SeedShop")
        self.assertEqual(spy.count(), 1)
        picker.combo.setEditText("Whatever the user searches")
        self.assertEqual(page.dump()["home_map"], "SeedShop")
        self.assertEqual(spy.count(), 1)

    def test_identity_custom_home_round_trips_without_name_guessing(self):
        page = self.identity()
        source = new_project()["character"]
        source["home_map"] = "Author.Mod_Cottage-West"
        page.load(source)
        picker = page.fields["home_map"]
        self.assertEqual(picker.combo.currentIndex(), picker.custom_index)
        self.assertEqual(page.dump()["home_map"], "Author.Mod_Cottage-West")
        picker.custom.setText("AnotherAuthor.Cottage_2")
        self.assertEqual(page.dump()["home_map"], "AnotherAuthor.Cottage_2")

    def test_time_picker_contains_only_ten_minute_game_clock_choices(self):
        picker = self.keep(ScheduleTime())
        values = [picker.itemData(i) for i in range(picker.count())]
        self.assertFalse(picker.isEditable())
        self.assertEqual(len(values), 121)
        self.assertEqual([game_minutes(value) for value in values], list(range(360, 1561, 10)))
        self.assertEqual(picker.itemText(picker.findData("2400")), "12:00 AM (next day)")
        self.assertEqual(picker.itemText(picker.findData("2600")), "2:00 AM (next day)")

    def test_time_choices_update_actual_stop_and_keep_other_record_fields(self):
        page = self.schedule()
        original = page.dump()[0]
        picker = page.table.cellWidget(0, 0)
        self.assertIsInstance(picker, ScheduleTime)
        spy = QSignalSpy(page.changed)
        picker.setCurrentIndex(picker.findData("2410"))
        self.assertEqual(page.dump()[0], {**original, "time": "2410"})
        self.assertEqual(spy.count(), 1)

    def test_valid_legacy_clock_text_is_displayed_as_a_known_choice(self):
        page = self.schedule([stop("06:10")])
        picker = page.table.cellWidget(0, 0)
        self.assertEqual(picker.currentData(), "610")
        self.assertEqual(picker.currentText(), "6:10 AM")

        self.assertEqual(page.dump()[0]["time"], "06:10")
        picker.setCurrentIndex(picker.findData("620"))
        self.assertEqual(page.dump()[0]["time"], "620")

    def test_invalid_legacy_clock_is_retained_until_user_chooses_valid_time(self):
        page = self.schedule([stop("645")])
        picker = page.table.cellWidget(0, 0)
        self.assertEqual(picker.currentData(), "645")
        self.assertIn("review", picker.currentText())
        self.assertEqual(page.dump()[0]["time"], "645")
        picker.setCurrentIndex(picker.findData("650"))
        self.assertEqual(page.dump()[0]["time"], "650")

    def test_add_stop_uses_increasing_time_and_copies_exact_location(self):
        page = self.schedule([stop("2310", "Author.Home")])
        page.add()
        page.add()
        rows = page.dump()
        self.assertEqual([row["time"] for row in rows], ["2310", "2410", "2510"])
        self.assertEqual([row["location"] for row in rows], ["Author.Home"] * 3)
        self.assertEqual(len({row["id"] for row in rows}), 3)
        self.assertEqual(rows[0]["activity"], "Read a book")
        self.assertEqual(rows[1]["activity"], "")

    def test_empty_schedule_starts_at_six_and_keeps_add_enabled_at_two_am(self):
        page = self.schedule([])
        self.assertFalse(page.move_up_button.isEnabled())
        self.assertFalse(page.move_down_button.isEnabled())
        self.assertFalse(page.remove_button.isEnabled())
        self.assertFalse(page.sort_button.isEnabled())
        page.add()
        self.assertEqual(page.dump()[0]["time"], "600")
        page.load([stop("2550")])
        page.add()
        self.assertEqual([row["time"] for row in page.dump()], ["2550", "2600"])
        self.assertTrue(page.add_button.isEnabled())
        spy = QSignalSpy(page.changed)
        page.add()
        times = [game_minutes(row["time"]) for row in page.dump()]
        self.assertEqual(len(times), 3)
        self.assertEqual(times, sorted(times))
        self.assertEqual(len(set(times)), 3)
        self.assertEqual(spy.count(), 1)

    def test_add_button_stays_enabled_at_two_am_until_max_stops(self):
        page = self.schedule([stop("600"), stop("2600")])
        self.assertTrue(page.add_button.isEnabled())
        page.add()
        self.assertEqual([row["time"] for row in page.dump()], ["600", "700", "2600"])
        page.load([stop("600") for _ in range(100)])
        self.assertFalse(page.add_button.isEnabled())

    def test_schedule_auto_selects_row_zero_sorts_by_time_warns_and_handles_bed_stops(self):
        stops = [
            {**stop("1400", "Saloon"), "id": "afternoon"},
            {**stop("800", "Town"), "id": "morning"},
            {**stop("2200", "bed"), "id": "night", "x": 0, "y": 0},
        ]
        page = self.schedule(stops)
        self.assertEqual(page.table.currentRow(), 0)
        self.assertEqual(page.map_panel._selected_row, 0)
        self.assertFalse(page.order_warning.isHidden())
        self.assertTrue(page.table.cellWidget(1, 0).property("error"))
        self.assertFalse(page.table.cellWidget(2, 2).isEnabled())
        self.assertFalse(page.table.cellWidget(2, 3).isEnabled())
        self.assertFalse(page.table.cellWidget(2, 4).isEnabled())

        page.table.selectRow(2)
        self.assertIn("Farmhouse bed", page.map_panel.place_label.text())

        page.table.selectRow(0)
        spy = QSignalSpy(page.changed)
        page.sort_button.click()
        self.assertEqual([row["id"] for row in page.dump()], ["morning", "afternoon", "night"])
        self.assertEqual(page.table.currentRow(), 1)
        self.assertTrue(page.order_warning.isHidden())
        self.assertEqual(spy.count(), 1)

        page.show()
        self.app.processEvents()
        page.table.cellWidget(0, 2).setFocus()
        self.app.processEvents()
        self.assertEqual(page.table.currentRow(), 0)
        self.assertEqual(page.map_panel._selected_row, 0)

    def test_identity_inline_validation_accessible_names_and_portrait_click(self):
        page = self.identity()
        self.assertEqual(page.fields["name"].accessibleName(), "Display name")
        self.assertEqual(page.fields["gender"].accessibleName(), "Gender in game")
        self.assertTrue(page.fields["manners"].toolTip())
        self.assertTrue(page.fields["social_anxiety"].toolTip())
        self.assertTrue(page.fields["optimism"].toolTip())
        self.assertTrue(page.portrait.is_clickable())

        page.fields["internal_name"].setText("Has Space!")
        self.assertTrue(page.fields["internal_name"].property("error"))
        self.assertFalse(page.internal_name_error.isHidden())
        page.fields["internal_name"].setText("Valid_Name1")
        self.assertFalse(page.fields["internal_name"].property("error"))
        self.assertTrue(page.internal_name_error.isHidden())

        picker = page.fields["home_map"]
        picker.combo.setCurrentIndex(picker.custom_index)
        picker.custom.setText("99 bad map")
        self.assertTrue(picker.custom.property("error"))
        self.assertFalse(page.home_map_error.isHidden())
        picker.custom.setText("Author.Valid_Map")
        self.assertFalse(picker.custom.property("error"))
        self.assertTrue(page.home_map_error.isHidden())

    def test_life_marriage_tab_excludes_invalid_relationships_and_contradictory_weather(self):
        life = LifePage()
        self.addCleanup(life.deleteLater)
        for editor in life.editors.values():
            self.keep(editor)
        character = new_project()["character"]
        life.load(character)

        spouse = life.editors["spouse_dialogue"]
        rel_combo = spouse.conditions["relationship"]
        rel_values = [rel_combo.itemData(i) for i in range(rel_combo.count())]
        self.assertEqual(rel_values, ["married"])
        self.assertNotIn("unmarried", rel_values)
        self.assertNotIn("dating", rel_values)
        self.assertFalse(spouse.move_up_button.isEnabled())
        self.assertFalse(spouse.move_down_button.isEnabled())
        self.assertFalse(spouse.remove_button.isEnabled())

        spouse.add()
        self.assertEqual(spouse.checks.property("tone"), "info")
        self.assertTrue(spouse.remove_button.isEnabled())
        weather_combo = spouse.conditions["weather"]
        moment_combo = spouse.fields["moment"]
        weather_combo.setCurrentIndex(weather_combo.findData("sunny"))
        moment_combo.setCurrentIndex(moment_combo.findData("rainy_morning"))
        self.assertEqual(weather_combo.currentData(), "any")
        self.assertFalse(weather_combo.model().item(weather_combo.findData("sunny")).isEnabled())
        self.assertFalse(weather_combo.model().item(weather_combo.findData("snowy")).isEnabled())
        self.assertTrue(weather_combo.model().item(weather_combo.findData("rainy")).isEnabled())

        spouse.fields["enabled"].setChecked(True)
        self.assertEqual(spouse.checks.property("tone"), "error")
        spouse.fields["text"].setPlainText("Good rainy morning, @.$l")
        self.assertEqual(spouse.checks.property("tone"), "success")
        self.assertIn("Rainy morning at home", spouse.list.item(0).text())
        self.assertIn("Good rainy morning", spouse.list.item(0).text())

        routines = life.editors["routines"]
        self.assertEqual(routines.fields["name"].placeholderText(), "What changes for this routine?")
        self.assertIn("This route applies", routines.schedule.intro_notice.text())

    def test_custom_schedule_location_expands_row_and_updates_exact_saved_id(self):
        page = self.schedule()
        picker = page.table.cellWidget(0, 1)
        self.assertIsInstance(picker, MapSelector)
        known_height = page.table.rowHeight(0)
        picker.combo.setCurrentIndex(picker.custom_index)
        self.app.processEvents()
        self.assertFalse(picker.custom.isHidden())
        self.assertGreater(page.table.rowHeight(0), known_height)
        picker.custom.setText("Author.Mod_Loft-2")
        self.assertEqual(page.dump()[0]["location"], "Author.Mod_Loft-2")
        self.assertEqual(page.dump()[0]["id"], "stable-stop")
        picker.combo.setCurrentIndex(picker.combo.findData("IslandSouth"))
        self.assertEqual(page.dump()[0]["location"], "IslandSouth")
        self.assertEqual(page.table.rowHeight(0), known_height)

    def test_custom_schedule_load_preserves_exact_value_and_is_silent(self):
        page = self.schedule()
        spy = QSignalSpy(page.changed)
        source = [stop("600", "Author.Preserved_CASE")]
        page.load(source)
        self.assertEqual(page.dump(), source)
        self.assertEqual(spy.count(), 0)
        picker = page.table.cellWidget(0, 1)
        self.assertEqual(picker.custom.text(), "Author.Preserved_CASE")
        self.assertGreaterEqual(page.table.rowHeight(0), picker.sizeHint().height())

    def test_wheel_guard_ignores_unfocused_combo_spin_schedule_time_and_life_choices(self):
        def wheel_down(widget):
            center = QPointF(widget.width() / 2 or 8, widget.height() / 2 or 8)
            event = QWheelEvent(
                center, center, QPoint(), QPoint(0, -120),
                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase, False,
            )
            self.app.sendEvent(widget, event)
            return event

        controls = [
            self.keep(combo(["polite", "neutral", "rude"])),
            self.keep(number(0, 100)),
            self.keep(ScheduleTime()),
            self.keep(_choices([("Any", "any"), ("Spring", "spring"), ("Summer", "summer")])),
        ]
        for widget in controls:
            widget.clearFocus()
            before = widget.value() if isinstance(widget, QSpinBox) else widget.currentIndex()
            event = wheel_down(widget)
            after = widget.value() if isinstance(widget, QSpinBox) else widget.currentIndex()
            self.assertEqual(after, before, type(widget).__name__)
            self.assertFalse(event.isAccepted(), type(widget).__name__)

    def test_identity_load_resets_missing_fields_validates_name_and_strips_preview(self):
        page = self.identity()
        rich = new_project()["character"]
        rich.update(
            name="  Milo  ", internal_name="Milo", tagline="   ",
            occupation="  Baker  ", bio="Loves sourdough",
            romanceable=False, manners="polite", social_anxiety="shy",
            optimism="positive", home_map="Saloon", home_x=11, home_y=22,
            season="fall", day=12,
        )
        page.load(rich)
        self.assertEqual(page.profile_name.text(), "Milo")
        self.assertEqual(page.profile_tagline.text(), "Baker")

        # Partial load resets every missing field back to explicit schema defaults.
        page.load({"name": "Fresh", "internal_name": "Fresh"})
        dumped = page.dump()
        self.assertEqual(dumped["occupation"], "")
        self.assertEqual(dumped["tagline"], "")
        self.assertEqual(dumped["bio"], "")
        self.assertTrue(dumped["romanceable"])
        self.assertEqual(dumped["manners"], "neutral")
        self.assertEqual(dumped["social_anxiety"], "neutral")
        self.assertEqual(dumped["optimism"], "neutral")
        self.assertEqual(dumped["home_map"], "Town")
        self.assertEqual((dumped["home_x"], dumped["home_y"]), (32, 62))
        self.assertEqual((dumped["season"], dumped["day"]), ("spring", 1))

        # Inline name validation flags empty/whitespace and Content Patcher {{ tokens.
        page.fields["name"].setText("   ")
        self.assertTrue(page.fields["name"].property("error"))
        self.assertFalse(page.name_error.isHidden())
        self.assertEqual(page.profile_name.text(), "Your character")
        page.fields["name"].setText("{{ModId}}_Name")
        self.assertTrue(page.fields["name"].property("error"))
        self.assertIn("{{", page.name_error.text())
        page.fields["name"].setText("Sage")
        self.assertFalse(page.fields["name"].property("error"))
        self.assertTrue(page.name_error.isHidden())

    def test_schedule_guards_non_int_coords_checks_invalid_and_max_minutes_and_prunes_legacy_time(self):
        spin = self.keep(number(0, 100))
        spin.setValue(42)
        for bad in ("", None, "not-a-num", True):
            set_value(spin, bad)
            self.assertEqual(spin.value(), 0)

        page = self.schedule([
            {**stop("1200", "Town"), "id": "s0", "x": "", "y": None},
            {**stop("900", "Town"), "id": "s1", "x": "oops", "y": 5},
            {**stop("1000", "Town"), "id": "s2", "x": 3, "y": 4},
        ])
        self.assertEqual(page.table.cellWidget(0, 2).value(), 0)
        self.assertEqual(page.table.cellWidget(1, 2).value(), 0)
        # Both row 1 (9:00) AND row 2 (10:00) are earlier than max_minutes (12:00).
        self.assertTrue(page.table.cellWidget(1, 0).property("error"))
        self.assertTrue(page.table.cellWidget(2, 0).property("error"))
        self.assertFalse(page.order_warning.isHidden())

        # Invalid time displays order_warning and legacy 122nd entry is pruned once a valid time is picked.
        page.load([stop("645")])
        picker = page.table.cellWidget(0, 0)
        self.assertEqual(picker.count(), 122)
        self.assertTrue(picker.property("error"))
        self.assertFalse(page.order_warning.isHidden())
        self.assertIn("invalid time", page.order_warning.text().lower())
        picker.setCurrentIndex(picker.findData("650"))
        self.assertEqual(picker.count(), 121)
        self.assertFalse(picker.property("error"))
        self.assertTrue(page.order_warning.isHidden())

        # Column widths keep next-day times, full store names, and 3-digit spinboxes unclipped.
        self.assertGreaterEqual(page.table.columnWidth(0), 156)
        self.assertEqual(page.table.columnWidth(1), 284)
        self.assertEqual(page.table.columnWidth(2), 78)
        self.assertEqual(page.table.columnWidth(3), 78)

    def test_route_map_bed_notice_source_invalidation_and_eliding_header(self):
        page = self.schedule([
            {**stop("800", "Town"), "id": "a"},
            {**stop("2200", "bed"), "id": "b", "x": 0, "y": 0},
        ])
        page.table.selectRow(1)
        self.assertIn("Farmhouse bed", page.map_panel.place_label.text())
        self.assertNotIn("Choose a stop", page.map_panel.canvas.location_label)
        self.assertIn("Farmhouse bed", page.map_panel.canvas._canvas_notice(
            page.map_panel.canvas.map_rect(), page.map_panel.canvas.scene_rect()
        ))
        self.assertFalse(page.map_panel.canvas.grab().isNull())

        # Updating map_source invalidates _location so the same location reloads from the new source.
        calls = []
        panel = self.keep(RouteMapPanel())
        panel.resize(360, 320)
        panel.show()
        self.app.processEvents()
        panel.set_map_source(lambda loc: (calls.append(("first", loc)), lambda: {
            "image": None, "foreground": None, "map_size": None,
            "label": "Author.VeryLongModdedLocationName_SecretConservatoryWing", "note": "First",
        })[1])
        panel.show_route([stop("800", "Town")], 0)
        self.wait_until(lambda: not panel.loading)
        self.assertEqual(calls, [("first", "Town")])
        # Long place label elides without pushing zoom/fit buttons outside the panel width.
        self.assertTrue(panel.place_label.displayed_text().endswith("…"))
        for btn in (panel.zoom_out_button, panel.zoom_in_button, panel.fit_stops_button, panel.fit_button):
            self.assertLessEqual(btn.geometry().right(), panel.width())
        panel.set_map_source(lambda loc: (calls.append(("second", loc)), lambda: {
            "image": None, "foreground": None, "map_size": None, "label": "Pelican Town", "note": "Second",
        })[1])
        self.assertIsNone(panel._location)
        panel.show_route([stop("800", "Town")], 0)
        self.wait_until(lambda: not panel.loading)
        self.assertEqual(calls, [("first", "Town"), ("second", "Town")])

    def test_life_rules_polish_home_button_and_open_issue_nested_stops(self):
        life = LifePage()
        self.addCleanup(life.deleteLater)
        for editor in life.editors.values():
            self.keep(editor)
        character = new_project()["character"]
        life.load(character)

        routines = life.editors["routines"]
        self.assertTrue(routines.fields["name"].accessibleName())
        self.assertIn("Rules lower in the list take priority.",
                      " ".join(lbl.text() for lbl in routines.findChildren(type(routines.checks))))
        for combo_key in ("season", "weather", "weekday", "relationship", "after_event_id", "min_house_upgrade"):
            widget = routines.conditions[combo_key]
            self.assertEqual(widget.sizeAdjustPolicy(), QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            self.assertGreaterEqual(widget.minimumContentsLength(), 12)
        # Empty state primary CTA adds a routine cleanly.
        self.assertEqual(routines.detail_stack.currentIndex(), 1)
        routines.empty_add_button.click()
        self.assertEqual(len(routines.records), 1)
        self.assertEqual(routines.detail_stack.currentIndex(), 0)
        # Return to farmhouse lives in the schedule toolbar right after + Add stop.
        self.assertEqual(routines.schedule.toolbar.indexOf(routines.add_home_button), 1)
        self.assertTrue(routines.add_home_button.isEnabled())
        routines.add_home()
        # Appended bed stop is selected and button disables with tooltip since final stop is now bed.
        self.assertEqual(routines.schedule.table.currentRow(), len(routines.schedule.records) - 1)
        self.assertEqual(routines.schedule.records[-1]["location"], "bed")
        self.assertFalse(routines.add_home_button.isEnabled())
        self.assertIn("bed", routines.add_home_button.toolTip().lower())

        # Out-of-bounds rule index does not crash; nested stop field selects row and focuses cell.
        life.open_issue("life.routines.99.name")
        routines.show()
        self.app.processEvents()
        routines.schedule.table.selectRow(0)
        life.open_issue("life.routines.0.stops.1.location")
        self.assertEqual(routines.schedule.table.currentRow(), 1)
        self.assertEqual(routines.schedule.table.currentColumn(), 1)


if __name__ == "__main__":
    unittest.main()
