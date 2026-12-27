"""Behavioral tests for PlaytestPage, GameConnection, FindGameDialog, and LegacyCharactersDialog."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import zipfile

from PIL import Image
from PySide6.QtCore import QSettings, QUrl
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QMessageBox

from meetcute.game_connection import (
    SETTINGS_KEY, FindGameDialog, GameConnection, game_connection, reset_game_connection,
)
from meetcute.legacy_characters import LegacyCharactersDialog
from meetcute.playtest_page import (
    PlaytestPage, default_smapi_log_dir, read_log_tail,
)
from meetcute.skin import COLORS
from meetcute.world_page import WorldPage
from meetcute_core.game_install import inspect_game
from meetcute_core.playtesting import (
    content_fingerprint, playtest_cases, record_export, record_install,
)
from meetcute_core.projects import load_project, new_project, save_project
from meetcute_core.story import exported_mod_id, new_actor, new_beat, new_event
from meetcute_core.world import cast_actor_id, new_companion, new_location, new_world
from tests.qt_support import QtTestCase
from tests.test_game_install import fake_game


class _FakeStatusBar:
    def __init__(self):
        self.messages = []

    def showMessage(self, text, timeout=0):
        self.messages.append((text, timeout))


class _FakeHistory:
    def __init__(self):
        self.recorded = 0
        self.closed = 0

    def record_current(self):
        self.recorded += 1

    def close_group(self):
        self.closed += 1


class _FakeEvents:
    SCENE = 2

    def __init__(self):
        self.records = []
        self.phases = MagicMock()


class _FakeWorld:
    def __init__(self, world_data=None):
        self.world = world_data if world_data is not None else new_world()
        self.opened_issues = []
        self.opened_legacy = []
        self.location_list = MagicMock()

    def open_issue(self, field):
        self.opened_issues.append(field)

    def edit_legacy_characters(self, checked=False, *, index=0):
        self.opened_legacy.append(index)


class _StubPlaytestWindow:
    """Minimal MainWindow double exposing only the public contracts PlaytestPage uses."""

    def __init__(self, document=None):
        self.document = document if document is not None else new_project()
        self.document["character"].update(id="rowan-1", name="Rowan", internal_name="Rowan")
        self.project_history = _FakeHistory()
        self.events = _FakeEvents()
        self.story = MagicMock()
        self.world = _FakeWorld(self.document.get("world"))
        self.export_page = MagicMock()
        self.errors = []
        self.opened_sections = []
        self.opened_life = []
        self.external_changes = 0
        self._status_bar = _FakeStatusBar()

    def statusBar(self):
        return self._status_bar

    def collect(self):
        pass

    def show_error(self, title, message):
        self.errors.append((title, message))

    def open_section(self, key):
        self.opened_sections.append(key)

    def open_life_editor(self, kind):
        self.opened_life.append(kind)

    def external_project_changed(self):
        self.external_changes += 1

    def export_project(self, *, stay_on_current_tab=False):
        self.last_export_kwargs = {"stay_on_current_tab": stay_on_current_tab}
        return True

    def export_and_install_project(self, *, stay_on_current_tab=True):
        self.last_export_install_kwargs = {"stay_on_current_tab": stay_on_current_tab}
        return True


def _make_pack_bytes(folder_name, mod_id, *, include_manifest=True, extra_deps=()):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        if include_manifest:
            manifest = {
                "Name": "Rowan",
                "Author": "Creator",
                "Version": "1.0.0",
                "UniqueID": mod_id,
                "ContentPackFor": {"UniqueID": "Pathoschild.ContentPatcher", "MinimumVersion": "2.9.0"},
                "Dependencies": list(extra_deps),
            }
            archive.writestr(f"{folder_name}/manifest.json", json.dumps(manifest))
        archive.writestr(f"{folder_name}/content.json", json.dumps({"Format": "2.9.0", "Changes": []}))
    return buf.getvalue()


class PlaytestPageBehaviorTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="meetcute-pt-")))
        self.settings = QSettings(str(self.folder / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=self.settings))
        reset_game_connection()
        self.window = _StubPlaytestWindow()
        self.page = PlaytestPage(self.window)
        self.addCleanup(self.page.deleteLater)
        self.page.refresh()

    def _install_current(self, payload=b"zip-bytes"):
        archive_path = self.folder / "Rowan.zip"
        archive_path.write_bytes(payload)
        doc = record_export(self.window.document, archive_path, payload)
        doc = record_install(doc, self.folder / "Mods" / "[CP] Rowan", payload)
        self.window.document = doc
        self.page.refresh()
        return archive_path

    def test_editing_notes_on_out_of_date_check_preserves_stale_and_previous_status(self):
        self._install_current()
        self.page.tests.setCurrentRow(0)
        self.page.test_notes.setPlainText("Clean load on v1.")
        self.page.save_test("passed")

        # Edit character content so the check becomes out of date.
        self.window.document["character"]["name"] = "Rowan Revised"
        self.page.refresh_testing()

        first_item = self.page.tests.item(0)
        self.assertTrue(first_item.text().startswith("Out of date · "))
        self.assertEqual(first_item.foreground().color(), QColor(COLORS["warning"]))
        self.assertIn("Out of date", self.page.test_state_badge.text())
        self.assertIn("previously passed", self.page.test_state_badge.text())

        # Edit notes on the stale check and flush via row change.
        self.page.test_notes.setPlainText("Re-test after name tweak.")
        self.page.tests.setCurrentRow(1)

        case = next(c for c in playtest_cases(self.window.document) if c["id"] == "load")
        self.assertTrue(case["stale"])
        self.assertEqual(case["previous_status"], "passed")
        self.assertEqual(case["notes"], "Re-test after name tweak.")

        # Refreshing the page still displays it as Out of date with updated notes.
        self.page.refresh_testing()
        self.page.tests.setCurrentRow(0)
        self.assertTrue(self.page.tests.item(0).text().startswith("Out of date · "))
        self.assertEqual(self.page.test_notes.toPlainText(), "Re-test after name tweak.")
        self.assertIn("previously passed", self.page.test_state_badge.text())

    def test_note_edits_are_debounced_without_hashing_every_keystroke(self):
        self.page.tests.setCurrentRow(0)
        with patch("meetcute.playtest_page.content_fingerprint", wraps=content_fingerprint) as hashed:
            for step in ("a", "ab", "abc", "abcd", "Final note"):
                self.page.test_notes.setPlainText(step)
            self.assertEqual(hashed.call_count, 0)
            self.assertEqual(self.window.document.get("creator", {}).get("tests", {}), {})
            self.page.flush_notes()
            self.assertEqual(hashed.call_count, 1)
            self.assertEqual(self.window.document["creator"]["tests"]["load"]["notes"], "Final note")
            # Editing the already-created record does not rehash the project at all.
            self.page.test_notes.setPlainText("Final note revised")
            self.page.flush_notes()
            self.assertEqual(hashed.call_count, 1)
            self.assertEqual(self.window.document["creator"]["tests"]["load"]["notes"], "Final note revised")

    def test_playtest_notes_flush_immediately_on_manual_save_and_autosave(self):
        from meetcute.app import MainWindow
        from meetcute_core.projects import load_project

        path = self.folder / "character.json"
        window = MainWindow(show_welcome=False, auto_download_icons=False)
        try:
            self.assertTrue(window.save_to(path))
            window.open_section("export")
            window.export_page.tabs.setCurrentIndex(1)
            window.playtest.refresh_testing()
            window.playtest.tests.setCurrentRow(0)
            tid = window.playtest.current_test
            window.playtest.test_notes.setPlainText("Walked through the fence!")
            window.toggle_autosave(False)
            self.assertTrue(window.save())
            self.assertEqual(load_project(path)["creator"]["tests"][tid]["notes"], "Walked through the fence!")
            window.toggle_autosave(True)
            window.playtest.test_notes.setPlainText("Second note!")
            self.assertTrue(window.save())
            self.assertEqual(load_project(path)["creator"]["tests"][tid]["notes"], "Second note!")
        finally:
            window.autosave.timer.stop()
            window.dirty = False
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_open_mods_falls_back_to_connected_game_mods_folder_before_first_install(self):
        game = fake_game(self.folder / "Stardew Valley", smapi=True, cp_version="2.9.0")
        game_connection().set_folder(game)
        self.page.refresh_testing()
        self.assertNotIn("last_install", self.window.document.get("creator", {}))
        with patch("meetcute.playtest_page.QDesktopServices.openUrl") as opener:
            self.page.open_mods()
        opener.assert_called_once_with(QUrl.fromLocalFile(str((game / "Contents/MacOS/Mods").resolve())))

    def test_install_button_tooltips_explain_every_disabled_state(self):
        # 1. No export yet.
        self.assertFalse(self.page.install_button.isEnabled())
        self.assertIn("Export", self.page.install_button.toolTip())

        # 2. Exported and current -> enabled.
        archive = self.folder / "Rowan.zip"
        archive.write_bytes(b"zip")
        self.window.document = record_export(self.window.document, archive, b"zip")
        self.page.refresh_testing()
        self.assertTrue(self.page.install_button.isEnabled())
        self.assertIn("Rowan.zip", self.page.install_button.toolTip())

        # 3. Exported file moved/deleted -> disabled with moved/deleted tooltip.
        archive.unlink()
        self.page.refresh_testing()
        self.assertFalse(self.page.install_button.isEnabled())
        self.assertIn("moved or deleted", self.page.install_button.toolTip())

        # 4. Project edited since export -> disabled with changes tooltip.
        archive.write_bytes(b"zip")
        self.window.document["character"]["name"] = "Changed"
        self.page.refresh_testing()
        self.assertFalse(self.page.install_button.isEnabled())
        self.assertIn("changes", self.page.install_button.toolTip().lower())

    def test_connected_game_offers_export_and_install_and_respects_stay_on_tab_contract(self):
        self.assertTrue(self.page.export_install_button.isHidden())
        self.assertEqual(self.page.export_button.objectName(), "primary")

        game = fake_game(self.folder / "Stardew Valley", smapi=True, cp_version="2.9.0")
        game_connection().set_folder(game)
        self.page.refresh_testing()

        self.assertFalse(self.page.export_install_button.isHidden())
        self.assertEqual(self.page.export_button.text(), "Export ZIP…")

        self.page.export_and_install()
        self.assertEqual(self.window.last_export_install_kwargs, {"stay_on_current_tab": True})

        self.page.export_mod()
        self.assertEqual(self.window.last_export_kwargs, {"stay_on_current_tab": True})

        # Fallback when window.export_project accepts no keyword arguments.
        called = []
        self.window.export_project = lambda: (called.append(True) or True)
        self.assertTrue(self.page.export_mod())
        self.assertEqual(called, [True])

    def test_install_strips_internal_name_whitespace_and_guards_missing_manifest(self):
        self.window.document["character"]["internal_name"] = " Rowan "
        mod_id = exported_mod_id(self.window.document["character"])
        payload = _make_pack_bytes("[CP] Rowan", mod_id)
        archive = self.folder / "[CP] Rowan.zip"
        archive.write_bytes(payload)
        self.window.document = record_export(self.window.document, archive, payload)
        mods = self.folder / "Mods"
        mods.mkdir()

        with patch("meetcute.playtest_page.QFileDialog.getExistingDirectory", return_value=str(mods)):
            self.page.install_mod()
        self.assertEqual(self.window.errors, [])
        self.assertTrue((mods / "[CP] Rowan").is_dir())

        # Missing manifest in archive is handled via show_error, not uncaught KeyError.
        bad_payload = _make_pack_bytes("[CP] Rowan", mod_id, include_manifest=False)
        archive.write_bytes(bad_payload)
        self.window.document = record_export(self.window.document, archive, bad_payload)
        with patch("meetcute.playtest_page.QFileDialog.getExistingDirectory", return_value=str(mods)):
            self.page.install_mod()
        self.assertEqual(len(self.window.errors), 1)
        self.assertEqual(self.window.errors[0][0], "Could not install this version")

    def test_duplicate_ghost_npc_warning_after_internal_name_rename(self):
        mods = self.folder / "Mods"
        old_folder = mods / "[CP] OldRowan"
        old_folder.mkdir(parents=True)
        old_mod_id = exported_mod_id({**self.window.document["character"], "internal_name": "OldRowan"})
        (old_folder / ".meetcute-install.json").write_text(json.dumps({"mod_id": old_mod_id, "version": 1}))

        archive = self.folder / "OldRowan.zip"
        archive.write_bytes(b"old")
        doc = record_export(self.window.document, archive, b"old")
        doc = record_install(doc, old_folder, b"old")
        doc["character"]["internal_name"] = "NewRowan"
        self.window.document = doc
        self.page.refresh_testing()

        self.assertFalse(self.page.duplicate_warning.isHidden())
        self.assertIn("[CP] OldRowan", self.page.duplicate_warning.text())
        self.assertIn("[CP] NewRowan", self.page.duplicate_warning.text())

        # Removing the leftover folder clears the warning.
        (old_folder / ".meetcute-install.json").unlink()
        old_folder.rmdir()
        self.page.refresh_testing()
        self.assertTrue(self.page.duplicate_warning.isHidden())

    def test_fix_test_opens_exact_location_and_companions_dialog(self):
        loc_a = {**new_location(), "id": "loc-a", "name": "Cottage", "internal_name": "Cottage", "interior": {"kind": "residence"}}
        loc_b = {**new_location(), "id": "loc-b", "name": "Workshop", "internal_name": "Workshop"}
        world = {**new_world(), "locations": [loc_a, loc_b], "characters": [new_companion("Pip")]}
        self.window.document["world"] = world
        self.window.world = _FakeWorld(world)
        self.page.refresh_testing()

        loc_a_idx = next(i for i, c in enumerate(self.page.cases) if c["id"] == "location:loc-a")
        self.page.tests.setCurrentRow(loc_a_idx)
        self.page.fix_test()
        self.assertEqual(self.window.opened_sections[-1], "home")
        self.assertEqual(self.window.world.opened_issues[-1], "world.locations.0.interior")

        loc_b_idx = next(i for i, c in enumerate(self.page.cases) if c["id"] == "location:loc-b")
        self.page.tests.setCurrentRow(loc_b_idx)
        self.page.fix_test()
        self.assertEqual(self.window.world.opened_issues[-1], "world.locations.1")

        comp_idx = next(i for i, c in enumerate(self.page.cases) if c["id"] == "companions")
        self.page.tests.setCurrentRow(comp_idx)
        self.page.fix_test()
        self.assertEqual(self.window.world.opened_legacy, [0])

    def test_read_log_reads_tail_and_filters_accurately_without_unrelated_noise(self):
        mod_id = exported_mod_id(self.window.document["character"])
        log_path = self.folder / "SMAPI-latest.txt"
        early_error = "[09:00:00 ERROR SMAPI] EARLY_STALE_ERROR_OUTSIDE_TAIL\n"
        filler = "[09:01:00 TRACE SMAPI] " + ("x" * 100) + "\n"
        # Exceed 2 MB so early_error falls outside the tail window.
        tail_lines = [
            "[12:00:01 WARN  SpaceCore] Unrelated warning from another mod",
            "[12:00:02 WARN  FarmTypeManager] Another unrelated warning",
            "[12:00:03 INFO  SMAPI] Loaded 45 mods with 0 errors",
            f"[12:00:04 INFO  Content Patcher] Loaded {mod_id}",
            "[12:00:05 WARN  Content Patcher] Skipped patch for [CP] Rowan",
            "[12:00:06 ERROR SMAPI] Failed to draw NPC sprite",
            "   at StardewValley.NPC.draw(SpriteBatch b)",
        ]
        with log_path.open("w", encoding="utf-8") as stream:
            stream.write(early_error)
            stream.write(filler * 22000)
            stream.write("\n".join(tail_lines) + "\n")

        self.assertGreater(log_path.stat().st_size, 2 * 1024 * 1024)
        self.assertNotIn("EARLY_STALE_ERROR_OUTSIDE_TAIL", read_log_tail(log_path))

        fake_home = self.folder / "home"
        error_logs = fake_home / ".config" / "StardewValley" / "ErrorLogs"
        error_logs.mkdir(parents=True)
        with patch("meetcute.playtest_page.Path.home", return_value=fake_home), \
             patch("meetcute.playtest_page.sys.platform", "darwin"), \
             patch("meetcute.playtest_page.os.name", "posix"), \
             patch("meetcute.playtest_page.QFileDialog.getOpenFileName", return_value=(str(log_path), "")) as picker:
            self.assertEqual(default_smapi_log_dir(), str(error_logs))
            self.page.read_log()
            self.assertEqual(picker.call_args.args[2], str(error_logs))

        summary = self.page.log_summary.toPlainText()
        self.assertNotIn("EARLY_STALE_ERROR_OUTSIDE_TAIL", summary)
        self.assertNotIn("SpaceCore", summary)
        self.assertNotIn("FarmTypeManager", summary)
        self.assertNotIn("Loaded 45 mods", summary)
        self.assertIn(mod_id, summary)
        self.assertIn("[CP] Rowan", summary)
        self.assertIn("Failed to draw NPC sprite", summary)
        self.assertIn("at StardewValley.NPC.draw", summary)

    def test_checklist_visual_labels_progress_and_proactive_dependencies(self):
        game = fake_game(self.folder / "Stardew Valley", smapi=True, cp_version="2.0.0")
        game_connection().set_folder(game)
        loc = {**new_location(), "id": "home-1", "name": "Studio", "interior": {"kind": "residence"}}
        self.window.document["world"] = {**new_world(), "locations": [loc]}
        self._install_current()

        # Readable labels (no ALL-CAPS) + semantic colors.
        self.assertTrue(self.page.tests.item(0).text().startswith("Not tested · "))
        self.assertEqual(self.page.tests.item(0).foreground().color(), QColor(COLORS["muted"]))

        self.page.tests.setCurrentRow(0)
        self.page.save_test("passed")
        self.assertTrue(self.page.tests.item(0).text().startswith("Passed · "))
        self.assertEqual(self.page.tests.item(0).foreground().color(), QColor(COLORS["success"]))

        self.page.tests.setCurrentRow(1)
        self.page.save_test("failed")
        self.assertTrue(self.page.tests.item(1).text().startswith("Needs fix · "))
        self.assertEqual(self.page.tests.item(1).foreground().color(), QColor(COLORS["danger"]))

        self.assertEqual(self.page.progress_summary.text(), f"1 of {len(self.page.cases)} checks passed")

        # Proactive dependency notice flags Content Patcher 2.0.0 (< 2.9.0) AND missing MEETC#TE Interiors.
        self.assertFalse(self.page.dependency_status.isHidden())
        dep_text = self.page.dependency_status.text()
        self.assertIn("2.0.0", dep_text)
        self.assertIn("2.9.0+", dep_text)
        self.assertIn("MEETC#TE Interiors", dep_text)
        self.assertEqual(self.page.dependency_status.property("tone"), "warning")

    def test_hd_portrait_dependency_tracks_selected_art_and_installed_version(self):
        game = fake_game(self.folder / "Stardew Valley", smapi=True, cp_version="2.9.0")
        mods = game / "Contents/MacOS/Mods"
        game_connection().set_folder(game)
        self.window.project_file = self.folder / "character.json"
        Image.new("RGBA", (256, 384)).save(self.folder / "winter.png")
        self.window.document["artwork"]["variants"] = {"winter": {"portrait": "winter.png"}}
        self.page.refresh_testing()
        self.assertEqual(self.page.dependency_status.property("tone"), "warning")
        self.assertIn("Scale Up Unofficial", self.page.dependency_status.text())
        self.assertFalse(self.page.get_scale_up.isHidden())
        with patch("meetcute.playtest_page.QDesktopServices.openUrl") as open_url:
            self.page.get_scale_up.click()
            self.assertEqual(open_url.call_args.args[0].toString(), "https://www.nexusmods.com/stardewvalley/mods/36813")
        manifest = mods / "ScaleUp" / "manifest.json"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        for version, tone in (("2.6.0", "warning"), ("2.7.0", "success")):
            manifest.write_text(json.dumps({"UniqueID": "Arborsm.ScaleUpUnofficial", "Version": version}))
            self.page.refresh_testing()
            self.assertEqual(self.page.dependency_status.property("tone"), tone)
            self.assertEqual(self.page.get_scale_up.isHidden(), tone == "success")
        self.window.document["artwork"].pop("variants")
        self.page.refresh_testing()
        self.assertNotIn("Scale Up Unofficial", self.page.dependency_status.text())

    def test_proactive_checks_event_repeater_and_world_dependencies_before_first_install(self):
        game = fake_game(self.folder / "Stardew Valley", smapi=True, cp_version="2.9.0")
        mods = game / "Contents/MacOS/Mods"
        game_connection().set_folder(game)

        # Ready daily repeatable event requires Event Repeater 6.5.8+ before first install.
        event = new_event(self.window.document["character"])
        event["name"] = "Morning Coffee"
        event["story"]["stage"] = "ready"
        event["story"]["repeat"] = "daily"
        event["story"]["beats"] = [{**new_beat("dialogue"), "text": "Fresh roast!"}]
        self.window.document["character"]["events"] = [event]
        self.window.document["world"] = {
            **new_world(),
            "dependencies": [
                {"id": "Author.CustomFramework", "minimum_version": "1.2.0", "required": True},
                {"id": "Author.OptionalBonus", "minimum_version": "", "required": False},
            ],
        }
        self.assertNotIn("last_install", self.window.document.get("creator", {}))
        self.page.refresh_testing()

        self.assertEqual(self.page.dependency_status.property("tone"), "warning")
        text = self.page.dependency_status.text()
        self.assertIn("misscoriel.eventrepeater", text)
        self.assertIn("6.5.8+", text)
        self.assertIn("Author.CustomFramework", text)
        self.assertIn("1.2.0+", text)
        self.assertNotIn("Author.OptionalBonus", text)

        # Outdated Event Repeater 6.5.0 still warns instead of green ready.
        repeater_manifest = mods / "EventRepeater" / "manifest.json"
        repeater_manifest.parent.mkdir(parents=True, exist_ok=True)
        repeater_manifest.write_text(json.dumps({"UniqueID": "misscoriel.eventrepeater", "Version": "6.5.0"}))
        self.page.refresh_testing()
        self.assertEqual(self.page.dependency_status.property("tone"), "warning")
        self.assertIn("6.5.0", self.page.dependency_status.text())
        self.assertIn("6.5.8+", self.page.dependency_status.text())

        # Satisfying Event Repeater 6.5.8 and Author.CustomFramework 1.2.0 turns notice green.
        repeater_manifest.write_text(json.dumps({"UniqueID": "misscoriel.eventrepeater", "Version": "6.5.8"}))
        extra_manifest = mods / "CustomFramework" / "manifest.json"
        extra_manifest.parent.mkdir(parents=True, exist_ok=True)
        extra_manifest.write_text(json.dumps({"UniqueID": "Author.CustomFramework", "Version": "1.2.0"}))
        self.page.refresh_testing()
        self.assertEqual(self.page.dependency_status.property("tone"), "success")
        self.assertIn("ready", self.page.dependency_status.text().lower())

    def test_copy_log_summary_load_check_setup_routing_and_comfortable_layout(self):
        # 1. Copy log summary button stays disabled while empty, copies when populated.
        self.assertFalse(self.page.copy_log_button.isEnabled())
        self.page.log_summary.setPlainText("[12:00:00 ERROR SMAPI] Sample error")
        self.assertTrue(self.page.copy_log_button.isEnabled())
        self.page.copy_log_button.click()
        self.assertEqual(QApplication.clipboard().text(), "[12:00:00 ERROR SMAPI] Sample error")
        self.assertTrue(any("Copied" in msg for msg, _ in self.window.statusBar().messages))

        # 2. Load check routes to Game setup panel when tools are missing / game not connected.
        self.page.tests.setCurrentRow(0)
        self.assertEqual(self.page.current_test, "load")
        self.assertTrue(self.page.setup_panel.isHidden())
        self.page.fix_test()
        self.assertEqual(self.window.opened_sections[-1], "export")
        self.assertFalse(self.page.setup_panel.isHidden())
        self.assertTrue(self.page.setup_toggle.isChecked())
        self.window.export_page.tabs.setCurrentIndex.assert_called_with(1)

        # 3. Once game tools are ready, load check routes to Check & export tab (index 0).
        game = fake_game(self.folder / "ReadyGame", smapi=True, cp_version="2.9.0")
        game_connection().set_folder(game)
        self.page.refresh_testing()
        self.page.tests.setCurrentRow(0)
        self.page.fix_test()
        self.window.export_page.tabs.setCurrentIndex.assert_called_with(0)

        # 4. Comfortable bottom margin and unclipped checklist height for all cards.
        margins = self.page.layout().contentsMargins()
        self.assertGreaterEqual(margins.bottom(), 24)
        row_h = self.page.tests.sizeHintForRow(0)
        self.assertGreaterEqual(self.page.tests.minimumHeight(), len(self.page.cases) * row_h)


class GameConnectionEnhancedTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="meetcute-gc-")))
        self.settings = QSettings(str(self.folder / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=self.settings))
        reset_game_connection()

    def test_content_patcher_minimum_version_and_short_status(self):
        conn = GameConnection(self.settings)
        self.assertEqual(conn.short_status(), "Stardew not connected")

        no_smapi = fake_game(self.folder / "NoSmapi", smapi=False)
        conn.set_folder(no_smapi)
        self.assertEqual(conn.short_status(), "Stardew 1.6.15 · Install SMAPI")

        old_cp = fake_game(self.folder / "OldCP", smapi=True, cp_version="2.0.0")
        conn.set_folder(old_cp)
        self.assertEqual(conn.short_status(), "Stardew 1.6.15 · Update Content Patcher")
        self.assertIn("2.0.0", conn.tools_message())
        self.assertIn("2.9.0+", conn.tools_message())
        self.assertIn("Update Content Patcher", conn.tools_message())

        prerelease_cp = fake_game(self.folder / "PreCP", smapi=True, cp_version="2.9.0-alpha.1")
        conn.set_folder(prerelease_cp)
        self.assertEqual(conn.short_status(), "Stardew 1.6.15 · Update Content Patcher")

        ready = fake_game(self.folder / "Ready", smapi=True, cp_version="2.9.0")
        conn.set_folder(ready)
        self.assertEqual(conn.short_status(), "Stardew 1.6.15 · Ready")
        self.assertIn("Content Patcher 2.9.0 is installed.", conn.tools_message())

    def test_distinguishes_deleted_local_folder_vs_unplugged_external_volume(self):
        # Deleted folder on main internal drive must NOT say external drive is unplugged.
        deleted_local = self.folder / "DeletedStardew"
        self.settings.setValue(SETTINGS_KEY, str(deleted_local))
        conn = GameConnection(self.settings)
        self.assertEqual(conn.state(), "missing")
        self.assertEqual(
            conn.message(),
            "That Stardew Valley folder isn't there anymore. Choose Find Stardew Valley… to pick it again.",
        )
        self.assertNotIn("drive isn't connected", conn.message())

        # Missing external volume mount root reports unplugged drive.
        self.settings.setValue(SETTINGS_KEY, "/Volumes/NonExistentExternalDriveXYZ/Stardew Valley")
        conn2 = GameConnection(self.settings)
        self.assertEqual(conn2.state(), "unplugged")
        self.assertIn("drive isn't connected right now", conn2.message())

    def test_detects_interiors_runtime_for_pixelheart_and_meetcute_ids(self):
        game = fake_game(self.folder / "Game", smapi=True, cp_version="2.9.0")
        conn = GameConnection(self.settings)
        conn.set_folder(game)
        self.assertFalse(conn.has_interiors_runtime())

        # JSON5 manifest with comments for Pixelheart.Interiors.
        manifest = game / "Contents/MacOS/Mods/MeetCute.Interiors/manifest.json"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(
            '{\n  // SMAPI JSON5 comment\n  "UniqueID": "Pixelheart.Interiors",\n  "Version": "0.2.0",\n}\n',
            encoding="utf-8",
        )
        self.assertTrue(conn.refresh())
        self.assertTrue(conn.has_interiors_runtime())
        self.assertEqual(conn.interiors_runtime_version(), "0.2.0")

        # Also recognizes MeetCute.Interiors.
        manifest.write_text(json.dumps({"UniqueID": "MeetCute.Interiors", "Version": "0.3.0"}), encoding="utf-8")
        conn.refresh()
        self.assertTrue(conn.has_interiors_runtime())
        self.assertEqual(conn.interiors_runtime_version(), "0.3.0")

    def test_find_game_dialog_item_activated_and_error_clears_stale_fields(self):
        game = fake_game(self.folder / "Stardew Valley", smapi=True, cp_version="2.9.0")
        bad_dir = self.folder / "NotAGame"
        bad_dir.mkdir()
        dialog = FindGameDialog()
        self.addCleanup(dialog.deleteLater)

        # Connect via double-click / Enter (itemActivated).
        with patch("meetcute.game_connection.find_games", return_value=[inspect_game(game)]):
            dialog.search_button.click()
        self.assertEqual(dialog.results.count(), 1)
        dialog.results.itemActivated.emit(dialog.results.item(0))
        self.assertEqual(game_connection().state(), "connected")
        self.assertEqual(dialog.folder_label.text(), str(game.resolve()))
        self.assertIn("SMAPI", dialog.tools.text())

        # Choosing a bad folder shows error and clears stale connected folder & tools.
        with patch("meetcute.game_connection.QFileDialog.getExistingDirectory", return_value=str(bad_dir)):
            dialog.choose_button.click()
        self.assertIn("doesn't look like Stardew Valley", dialog.status.text())
        self.assertEqual(dialog.folder_label.text(), "")
        self.assertTrue(dialog.folder_label.isHidden())
        self.assertEqual(dialog.tools.text(), "")
        self.assertTrue(dialog.tools.isHidden())

    def test_interiors_review_branch_open_find_game_detection_and_bottom_anchored_actions(self):
        from meetcute.game_connection import open_find_game
        game = fake_game(self.folder / "ReviewGame", smapi=True, cp_version="2.9.0")
        conn = game_connection()
        conn.set_folder(game)

        # Unparseable MEETC#TE Interiors version triggers explicit 'review' warning branch.
        manifest = game / "Contents/MacOS/Mods/MeetCute.Interiors/manifest.json"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(json.dumps({"UniqueID": "MeetCute.Interiors", "Version": "dev-build"}), encoding="utf-8")

        def refresh_during_dialog(dialog):
            conn.refresh()
            return 0

        with patch.object(FindGameDialog, "exec", refresh_during_dialog):
            changed = open_find_game()
        self.assertTrue(changed)
        self.assertIn("could not be checked", conn.tools_message())

        # Dialog renders warning tone for review-state Interiors and anchors actions at the bottom.
        dialog = FindGameDialog()
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog.panel.property("tone"), "warning")
        layout = dialog.layout()
        # Last item in root layout must be the actions layout, NOT a trailing stretch.
        self.assertIsNotNone(layout.itemAt(layout.count() - 1).layout())
        self.assertGreater(dialog.search_button.y(), dialog.height() // 2)


class LegacyCharactersDialogTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="meetcute-legacy-")))
        self.root = self.folder

        class StubWindow:
            def __init__(inner):
                inner.document = new_project()
                inner.project_file = None
                inner.errors = []

            def ensure_saved(inner):
                if inner.project_file is None:
                    inner.project_file = self.root / "project" / "character.json"
                    inner.document["world"] = self.page.dump()
                    save_project(inner.document, inner.project_file)
                    self.page.load(load_project(inner.project_file)["world"])
                return True

            def show_error(inner, title, message):
                inner.errors.append((title, message))

        self.window = StubWindow()
        self.page = WorldPage(self.window)
        self.page.load()
        self.addCleanup(self.page.deleteLater)

    def test_rejects_wrong_dimension_replacement_portrait_and_sprite(self):
        companion = new_companion("Old Friend")
        self.page.load({**new_world(), "characters": [companion]})
        dialog = LegacyCharactersDialog(self.page, index=0)
        self.addCleanup(dialog.deleteLater)

        # Too small portrait (64x64 instead of 128x192+).
        bad_portrait = self.root / "bad_portrait.png"
        Image.new("RGBA", (64, 64)).save(bad_portrait)
        with patch("meetcute.legacy_characters.QFileDialog.getOpenFileName", return_value=(str(bad_portrait), "")):
            dialog.import_artwork("portrait")
        self.assertEqual(len(self.window.errors), 1)
        self.assertIn("128 px wide", self.window.errors[0][1])
        self.assertIsNone(self.page.world["characters"][0]["artwork"]["portrait"])

        # Too small sprite (64x64 instead of 64x128+).
        bad_sprite = self.root / "bad_sprite.png"
        Image.new("RGBA", (64, 64)).save(bad_sprite)
        with patch("meetcute.legacy_characters.QFileDialog.getOpenFileName", return_value=(str(bad_sprite), "")):
            dialog.import_artwork("sprite")
        self.assertEqual(len(self.window.errors), 2)
        self.assertIn("64 px wide", self.window.errors[1][1])
        self.assertIsNone(self.page.world["characters"][0]["artwork"]["sprite"])

        # Valid sprite (64x128 for non-romanceable) is accepted.
        good_sprite = self.root / "good_sprite.png"
        Image.new("RGBA", (64, 128)).save(good_sprite)
        with patch("meetcute.legacy_characters.QFileDialog.getOpenFileName", return_value=(str(good_sprite), "")):
            dialog.import_artwork("sprite")
        self.assertEqual(len(self.window.errors), 2)
        self.assertTrue(self.page.world["characters"][0]["artwork"]["sprite"])

    def test_import_artwork_guards_missing_record_after_ensure_saved(self):
        companion = new_companion("Vanishing")
        self.page.load({**new_world(), "characters": [companion]})
        dialog = LegacyCharactersDialog(self.page, index=0)
        self.addCleanup(dialog.deleteLater)

        good_portrait = self.root / "portrait.png"
        Image.new("RGBA", (128, 192)).save(good_portrait)

        def drop_and_save():
            self.page.world["characters"].clear()
            return True

        self.window.ensure_saved = drop_and_save
        with patch("meetcute.legacy_characters.QFileDialog.getOpenFileName", return_value=(str(good_portrait), "")):
            dialog.import_artwork("portrait")
        self.assertEqual(self.window.errors, [])
        self.assertEqual(dialog.listing.count(), 0)

    def test_removing_legacy_character_warns_when_referenced_by_heart_event(self):
        first = new_companion("Alder")
        second = new_companion("Birch")
        self.page.load({**new_world(), "characters": [first, second]})

        # Reference `first` via PixelheartCast.<hash> in an event actor, and `second` via cast:<id> in a beat.
        event1 = new_event(self.window.document["character"])
        event1["name"] = "Lantern Festival"
        event1["story"]["actors"].append(new_actor(cast_actor_id(first)))

        event2 = new_event(self.window.document["character"])
        event2["name"] = "Rainy Tea"
        beat = new_beat("dialogue")
        beat["actor"] = f"cast:{second['id']}"
        event2["story"]["beats"].append(beat)

        self.window.document["character"]["events"] = [event1, event2]

        dialog = LegacyCharactersDialog(self.page, index=0)
        self.addCleanup(dialog.deleteLater)
        with patch("meetcute.legacy_characters.QMessageBox.question", return_value=QMessageBox.StandardButton.No) as ask:
            dialog.remove_character()
        ask.assert_called_once()
        prompt = ask.call_args.args[2]
        self.assertIn("Lantern Festival", prompt)
        self.assertIn("broken cast references", prompt)
        self.assertEqual(len(self.page.world["characters"]), 2)

        dialog.listing.setCurrentRow(1)
        with patch("meetcute.legacy_characters.QMessageBox.question", return_value=QMessageBox.StandardButton.No) as ask:
            dialog.remove_character()
        prompt2 = ask.call_args.args[2]
        self.assertIn("Rainy Tea", prompt2)
        self.assertIn("broken cast references", prompt2)


if __name__ == "__main__":
    unittest.main()
