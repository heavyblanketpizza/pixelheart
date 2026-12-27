"""Behavioral verification for Wave 3A App Shell, Welcome, Overview, Launchpad, Export, Autosave & History upgrades."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QSpinBox

from meetcute.app import MainWindow, PROGRESS_ROLE, SECTION_INDEX, format_issue_field
from meetcute.autosave import AutosaveController
from meetcute.game_connection import game_connection, reset_game_connection
from meetcute.new_character import NewCharacterDialog
from meetcute.welcome_page import CharacterCard, MAX_CARDS
from meetcute_core.life import new_life_record
from meetcute_core.projects import new_project, save_project
from meetcute_core.story import DialogueAnchor
from meetcute_core.world import new_location
from meetcute_designer.context import WorkspaceContext, build_story_anchor
from tests.designer_support import ScriptedProvider, text_reply
from tests.qt_support import QtTestCase
from tests.test_game_install import fake_game


class ShellUpgradesTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = QSettings(str(self.folder / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=self.settings))
        self.enterContext(patch("meetcute.interior_editor.game_import_settings", return_value=self.settings))
        self.library = self.folder / "MEETC#TE"
        self.projects = self.folder / "projects"
        self.enterContext(patch.dict(os.environ, {
            "MEETCUTE_LIBRARY": str(self.library),
            "MEETCUTE_PROJECTS": str(self.projects),
        }))
        reset_game_connection()
        self.addCleanup(reset_game_connection)

    def make_window(self, **options):
        window = MainWindow(auto_download_icons=False, **options)

        def cleanup():
            window.autosave.timer.stop()
            window.dirty = False
            window.close()
            window.deleteLater()
            self.app.processEvents()

        self.addCleanup(cleanup)
        return window

    def write_character(self, name, *, tagline="", folder=None, mtime=None):
        document = new_project()
        document["character"]["name"] = name
        document["character"]["tagline"] = tagline
        path = save_project(document, (folder or self.library / name) / "character.json")
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def make_png(self, name, size, color=(150, 100, 120, 255)):
        path = self.folder / name
        with Image.new("RGBA", size, color) as image:
            image.save(path)
        return path

    def test_welcome_repeated_refresh_leaves_zero_orphaned_character_cards(self):
        self.write_character("Mira", tagline="Loves sourdough bread.")
        self.write_character("Theo", tagline="Sketches star charts.")
        window = self.make_window(show_welcome=True)
        for _ in range(5):
            window.welcome.refresh()
        self.app.processEvents()
        live_cards = window.welcome.findChildren(CharacterCard)
        self.assertEqual(len(live_cards), 2)
        self.assertEqual(set(live_cards), set(window.welcome.cards))
        self.assertTrue(all(card.parent() is not None and not card.isHidden() for card in live_cards))

    def test_welcome_card_click_tagline_error_card_duplicate_search_sort_and_show_all(self):
        now = time.time()
        paths = []
        for idx in range(MAX_CARDS + 2):
            paths.append(self.write_character(
                f"Villager {idx:02d}",
                tagline=f"Tagline number {idx}",
                mtime=now - (MAX_CARDS + 2 - idx) * 60,
            ))
        broken = self.folder / "outside-broken" / "character.json"
        broken.parent.mkdir(parents=True)
        broken.write_text("{broken")

        window = self.make_window(show_welcome=True)
        window.remember_project(broken)
        window.welcome.refresh()

        # Sorted newest edited first, capped at MAX_CARDS until Show all is clicked
        self.assertEqual(len(window.welcome.cards), MAX_CARDS)
        self.assertEqual(window.welcome.cards[0].name.text(), f"Villager {MAX_CARDS + 1:02d}")
        self.assertIn("Tagline number", window.welcome.cards[0].tagline.text())
        self.assertFalse(window.welcome.search.isHidden())
        self.assertFalse(window.welcome.show_all_button.isHidden())

        # Show all reveals every character including the broken card
        window.welcome.show_all_button.click()
        self.assertEqual(len(window.welcome.cards), MAX_CARDS + 3)
        error_card = next(card for card in window.welcome.cards if card.error)
        self.assertEqual(error_card.property("tone"), "error")
        self.assertTrue(error_card.more_button.isHidden())

        # Search filters across the entire library
        window.welcome.search.setText("Villager 00")
        self.assertEqual([card.name.text() for card in window.welcome.cards], ["Villager 00"])

        # Duplicate creates a portable copy
        window.welcome.cards[0].duplicate_action.trigger()
        window.welcome.search.clear()
        self.assertTrue(any(summary["name"] == "Villager 00 copy" for summary in window.welcome._all_summaries))

        # Clicking anywhere on a healthy card opens that character
        target_card = window.welcome.cards[0]
        target_path = target_card.path
        QTest.mouseClick(target_card, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
        self.assertEqual(window.project_file, target_path)
        self.assertTrue(window.workspace_active())

    def test_welcome_screen_disables_workspace_shortcuts_and_sets_brand_title(self):
        window = self.make_window(show_welcome=True)
        self.assertEqual(window.windowTitle(), "MEETC#TE")
        self.assertFalse(window.save_action.isEnabled())
        self.assertFalse(window.save_copy_action.isEnabled())
        self.assertFalse(window.play_action.isEnabled())
        self.assertFalse(window.designer_action.isEnabled())
        self.assertFalse(window.project_history.undo_action.isEnabled())
        self.assertFalse(window.project_history.redo_action.isEnabled())
        self.assertTrue(all(not shortcut.isEnabled() for shortcut in window._section_shortcuts))

        # Entering workspace re-enables controls and restores character title
        window.show_workspace()
        self.assertIn("MEETC#TE", window.windowTitle())
        self.assertNotEqual(window.windowTitle(), "MEETC#TE")
        self.assertTrue(window.save_action.isEnabled())
        self.assertTrue(window.save_copy_action.isEnabled())
        self.assertTrue(window.play_action.isEnabled())
        self.assertTrue(window.designer_action.isEnabled())
        self.assertTrue(all(shortcut.isEnabled() for shortcut in window._section_shortcuts))

        # Returning home via sidebar button disables them again
        window.home_button.click()
        self.assertFalse(window.workspace_active())
        self.assertEqual(window.windowTitle(), "MEETC#TE")
        self.assertFalse(window.save_action.isEnabled())

    def test_autosave_flush_is_noop_while_window_is_loading(self):
        from PySide6.QtCore import QObject

        class FakeWindow(QObject):
            project_file = Path("character.json")
            loading = True
            dirty = True
            saves = 0

            def quiet_save(self):
                self.saves += 1
                self.dirty = False
                return True

        fake = FakeWindow()
        controller = AutosaveController(fake)
        self.assertFalse(controller.flush(force=True))
        self.assertEqual(fake.saves, 0)
        self.assertTrue(fake.dirty)
        fake.loading = False
        self.assertTrue(controller.flush(force=True))
        self.assertEqual(fake.saves, 1)
        self.assertFalse(fake.dirty)

    def test_undo_redo_refreshes_overview_and_sidebar_steps_and_manual_save_keeps_history(self):
        window = self.make_window()
        path = self.folder / "Mira" / "character.json"
        self.assertTrue(window.save_to(path))
        self.assertEqual(window.save_state.property("state"), "saved")
        self.assertIs(window.navigation.item(SECTION_INDEX["identity"]).data(PROGRESS_ROLE), False)

        window.identity.fields["name"].setText("Mira")
        # Keystrokes debounce progress refresh via _progress_timer instead of synchronously refreshing
        self.assertTrue(window._progress_timer.isActive())
        self.assertEqual(window.save_state.property("state"), "saving")
        window._progress_timer.timeout.emit()
        self.assertIs(window.navigation.item(SECTION_INDEX["identity"]).data(PROGRESS_ROLE), True)
        self.assertIn("1 of 9 steps complete", window.overview.steps_text.text())
        self.assertEqual(window.sidebar_progress.text(), "1/9 steps")

        # Manual Ctrl+S with default autosave saves and preserves undo history + shows status feedback
        self.assertTrue(window.save())
        self.assertEqual(window.save_state.property("state"), "saved")
        self.assertIn("All changes saved", window.statusBar().currentMessage())
        self.assertTrue(window.project_history.history.can_undo)

        # Undo immediately updates Overview and sidebar steps back to 0
        self.assertTrue(window.project_history.undo())
        self.assertIs(window.navigation.item(SECTION_INDEX["identity"]).data(PROGRESS_ROLE), False)
        self.assertIn("0 of 9 steps complete", window.overview.steps_text.text())
        self.assertEqual(window.sidebar_progress.text(), "0/9 steps")

        # Redo brings them back immediately
        self.assertTrue(window.project_history.redo())
        self.assertIs(window.navigation.item(SECTION_INDEX["identity"]).data(PROGRESS_ROLE), True)
        self.assertIn("1 of 9 steps complete", window.overview.steps_text.text())
        self.assertEqual(window.sidebar_progress.text(), "1/9 steps")

    def test_broken_artwork_does_not_complete_a_step_and_overview_blockers_stay_visible(self):
        window = self.make_window()
        path = self.folder / "ArtCheck" / "character.json"
        self.assertTrue(window.save_to(path))
        bad_portrait = self.make_png("bad_portrait.png", (64, 64))
        bad_sprite = self.make_png("bad_sprite.png", (64, 128))
        with patch("meetcute.artwork_page.QFileDialog.getOpenFileName", return_value=(str(bad_portrait), "")):
            window.artwork.upload("portrait")
        with patch("meetcute.artwork_page.QFileDialog.getOpenFileName", return_value=(str(bad_sprite), "")):
            window.artwork.upload("sprite")
        window.open_section("overview")
        self.assertIs(window.navigation.item(SECTION_INDEX["artwork"]).data(PROGRESS_ROLE), False)
        self.assertFalse(window.overview.blockers.isHidden())
        self.assertEqual(window.overview.blockers.property("tone"), "error")

        # Refresh progress must keep blockers visible
        window.refresh_progress()
        self.assertFalse(window.overview.blockers.isHidden())

        # Clicking portrait opens artwork; clicking blockers opens export
        window.overview.portrait.clicked.emit()
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["artwork"])
        window.open_section("overview")
        window.overview.blockers.clicked.emit()
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["export"])

    def test_new_character_dialog_creates_baker_starter_and_optional_designer(self):
        dialog = NewCharacterDialog()
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.starter_id(), "blank")
        self.assertFalse(dialog.open_designer_after())
        dialog.select_starter("baker")
        self.assertEqual(dialog.starter_id(), "baker")
        self.assertIn("Village Baker", dialog.starter_highlights.text())

        window = self.make_window()

        def accept_baker(dlg):
            dlg.name_field.setText("Brioche")
            dlg.select_starter("baker")
            dlg.open_designer_checkbox.setChecked(True)
            return QDialog.DialogCode.Accepted

        with patch("meetcute.new_character.NewCharacterDialog.exec", new=accept_baker):
            self.assertTrue(window.start_new_character())

        character = window.document["character"]
        self.assertEqual(character["name"], "Brioche")
        self.assertEqual(character["occupation"], "Village Baker")
        self.assertEqual((character["season"], character["day"]), ("fall", 8))
        self.assertGreaterEqual(len(character["dialogues"]), 8)
        self.assertGreaterEqual(len(character["schedule"]), 4)
        self.assertTrue(character["gifts"]["love"])
        self.assertFalse(window.designer.isHidden())

    def test_export_page_human_labels_single_click_routing_and_direct_install(self):
        window = self.make_window()
        window.schedule.add()
        window.schedule.table.cellWidget(1, 0).setText("bad")
        window.life.editors["routines"].add()
        window.collect()

        self.assertEqual(format_issue_field("events.0.story.beats.2.text", window.document), "Heart event · 2-heart event · Beat #3")
        self.assertEqual(format_issue_field("life.routines.0.stops.0.time", window.document), "Conditional routine · New routine · Stop #1")
        self.assertEqual(format_issue_field("schedule.1.time", window.document), "Daily routine · Stop #2")

        window.open_section("export")
        # Single-click on failing schedule row 1 selects row 1 directly
        sched_item = next(
            window.export_page.list.item(i)
            for i in range(window.export_page.list.count())
            if window.export_page.list.item(i).data(Qt.ItemDataRole.UserRole)["field"].startswith("schedule.1")
        )
        self.assertIn("Daily routine · Stop #2", sched_item.text())
        window.export_page.list.itemClicked.emit(sched_item)
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["schedule"])
        self.assertEqual(window.routine.mode(), "daily")
        self.assertEqual(window.schedule.table.currentRow(), 1)

        # life.routines.<idx> goes straight to schedule without visiting dialogue
        visited = []
        original_open = window.open_section
        def track_open(key):
            visited.append(key)
            return original_open(key)
        with patch.object(window, "open_section", side_effect=track_open):
            from PySide6.QtWidgets import QListWidgetItem
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, {"field": "life.routines.0.name", "level": "error", "message": "Name needed"})
            window.export_page.open_issue(item)
        self.assertNotIn("dialogue", visited)
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["schedule"])
        self.assertEqual(window.routine.mode(), "daily")

        # One-click export & install to connected Stardew Mods folder
        game_dir = fake_game(self.folder / "Stardew Valley")
        game_connection().set_folder(game_dir)
        window.schedule.table.cellWidget(1, 0).setText("1200")
        window.identity.fields["name"].setText("Brioche")
        window.identity.fields["internal_name"].setText("Brioche")
        project_file = self.folder / "Brioche" / "character.json"
        self.assertTrue(window.save_to(project_file))
        portrait = self.make_png("ok_portrait.png", (128, 192))
        sprite = self.make_png("ok_sprite.png", (64, 416))
        with patch("meetcute.artwork_page.QFileDialog.getOpenFileName", return_value=(str(portrait), "")):
            window.artwork.upload("portrait")
        with patch("meetcute.artwork_page.QFileDialog.getOpenFileName", return_value=(str(sprite), "")):
            window.artwork.upload("sprite")
        window.export_page.refresh()
        self.assertFalse(window.export_page.export_install_button.isHidden())
        self.assertTrue(window.export_page.export_install_button.isEnabled())
        self.assertTrue(window.export_and_install_project(stay_on_current_tab=False))
        self.assertEqual(window.export_page.tabs.currentIndex(), 1)
        installed_manifest = Path(game_connection().install().mods) / "[CP] Brioche" / "manifest.json"
        self.assertTrue(installed_manifest.is_file())
        self.assertIn("Brioche", json.loads(installed_manifest.read_text())["Name"])

    def test_custom_home_place_dialogue_loads_as_place_and_first_ai_life_rule_selects_row_zero(self):
        window = self.make_window()
        document = new_project()
        place = new_location()
        place.update(name="Bakery", internal_name="Bakery")
        document.setdefault("world", {"locations": []})["locations"] = [place]
        document["character"]["dialogues"] = [
            {"id": "d1", "trigger": "Bakery", "text": "Fresh croissants!"},
        ]
        window.load_document(document)
        self.assertEqual(window.dialogue.fields["trigger"].occasion.currentData(), "place")

        # First AI-added life rule selects row 0 rather than staying on -1 empty state
        updated = deepcopy(window.document)
        rule = new_life_record("dialogues")
        rule.update(name="After rain", text="Smells like petrichor.")
        updated["character"].setdefault("life", {})["dialogues"] = [rule]
        self.assertEqual(window.life.editors["dialogues"].current, -1)
        window.apply_designer_change(updated, {"title": "Updated Story reactions", "section": "dialogue"})
        self.assertEqual(window.life.editors["dialogues"].current, 0)
        self.assertEqual(window.life.editors["dialogues"].fields["text"].toPlainText(), "Smells like petrichor.")

    def test_project_history_transient_controls_and_context_menu_lookup(self):
        window = self.make_window()
        controller = window.project_history
        # TriggerPicker gift search line edit is transient
        self.assertTrue(controller._transient_text(window.dialogue.fields["trigger"].gift.lineEdit()))

        # Uncommitted QSpinBox text is transient, committed value is not
        spin = QSpinBox(window)
        spin.setRange(10, 100)
        spin.setValue(25)
        self.assertFalse(controller._transient_text(spin.lineEdit()))
        spin.lineEdit().setText("9")
        spin.lineEdit().setModified(True)
        self.assertTrue(controller._transient_text(spin.lineEdit()))

        # Context menu lookup locates Undo/Redo by identity without clobbering other actions
        menu = QMenu(window)
        copy_act = QAction("Copy", menu)
        undo_act = QAction("&Undo\tCtrl+Z", menu)
        paste_act = QAction("Paste", menu)
        menu.addAction(copy_act)
        menu.addAction(undo_act)
        menu.addAction(paste_act)
        found_undo = controller._find_standard_action(menu.actions(), "undo", QKeySequence.StandardKey.Undo)
        found_redo = controller._find_standard_action(menu.actions(), "redo", QKeySequence.StandardKey.Redo)
        self.assertIs(found_undo, undo_act)
        self.assertIsNone(found_redo)

    def test_large_catalog_is_reused_across_keystroke_snapshots(self):
        window = self.make_window()
        large_catalog = {
            "format": "meetcute-item-catalog",
            "version": 1,
            "label": "Test catalog",
            "source": "vanilla",
            "items": [{"id": str(i), "name": f"Item {i}", "category": -75, "category_name": "Vegetable"} for i in range(2000)],
        }
        window.gifts.load_catalog_snapshot(large_catalog)
        window.collect()
        snap_before = window.project_snapshot()
        window.identity.fields["name"].setText("Mira")
        snap_after = window.project_snapshot()
        self.assertIs(snap_before["item_catalog"], snap_after["item_catalog"])
        self.assertIs(type(window.document["item_catalog"]), dict)

    def test_adversarial_review_fixes_reactions_expand_outdated_cp_and_long_duplicate(self):
        from PySide6.QtWidgets import QListWidgetItem
        window = self.make_window()

        self.assertFalse(hasattr(window.gifts, "reactions_toggle"))
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.UserRole, {"field": "gifts.reactions.love", "level": "error", "message": "Invalid slash"})
        window.export_page.open_issue(item)
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["dialogue"])
        self.assertEqual(window.dialogue_tabs.currentIndex(), window.gift_reactions_tab)
        self.assertIn("Love", window.gift_reactions.title.text())

        game_dir = fake_game(self.folder / "OldCPGame", smapi=True, cp_version="1.0.0")
        game_connection().set_folder(game_dir)
        window.welcome.refresh_game()
        self.assertEqual(window.welcome.status_card.property("tone"), "warning")

        long_name = "A" * 60
        long_path = self.write_character(long_name)
        self.assertTrue(window.welcome.duplicate(long_path, long_name))

    def test_zero_runtime_warnings_clean_show_home_and_close_lifecycle(self):
        import warnings
        from types import SimpleNamespace

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            window = MainWindow(auto_download_icons=False)
            path = self.folder / "Lifecycle" / "character.json"
            self.assertTrue(window.save_to(path))

            # Edit sets dirty, clears stale validation cache, and schedules debounced timers
            window.validate_project()
            self.assertIsNotNone(window._last_validation_issues)
            window.identity.fields["name"].setText("Clara")
            self.assertIsNone(window._last_validation_issues)
            self.assertTrue(window._progress_timer.isActive())
            self.assertTrue(window.autosave.timer.isActive())
            window._external_dirty = True

            # Simulate an active designer turn retired on show_home()
            retired = []
            fake_turn = SimpleNamespace(retired=False)
            fake_port = SimpleNamespace(retire=lambda: retired.append("port"))
            fake_session = SimpleNamespace(cancel=lambda: retired.append("cancel"), port=fake_port)
            window.designer.turn = fake_turn
            window.designer.session = fake_session
            with patch.object(window, "confirm_discard", return_value=True), \
                 patch.object(window.designer, "reset_for_project", side_effect=window.designer._retire_active_turn):
                self.assertTrue(window.show_home())
            self.assertFalse(window.dirty)
            self.assertFalse(window._external_dirty)
            self.assertFalse(window.project_history.history.is_dirty)
            self.assertFalse(window._progress_timer.isActive())
            self.assertFalse(window.autosave.timer.isActive())
            self.assertTrue(fake_turn.retired)
            self.assertEqual(retired, ["cancel", "port"])
            window.designer.turn = None
            window.designer.session = None

            # load_document stops _progress_timer
            window.show_workspace()
            window._progress_timer.start()
            window.load_document(new_project())
            self.assertFalse(window._progress_timer.isActive())

            # closeEvent disables window and sets _closing_after_designer while waiting on designer turn
            pending_callbacks = []
            def fake_finish_then(cb):
                if not pending_callbacks:
                    pending_callbacks.append(cb)
                    return True
                return False

            window._progress_timer.start()
            with patch.object(window.designer, "finish_then", side_effect=fake_finish_then), \
                 patch.object(window, "confirm_discard", return_value=True) as confirm:
                self.assertFalse(window.close())
                self.assertTrue(window._closing_after_designer)
                self.assertFalse(window.isEnabled())
                self.assertFalse(window._progress_timer.isActive())
                self.assertFalse(window.autosave.timer.isActive())
                # Callback finishes close without re-prompting confirm_discard
                pending_callbacks[0]()
                self.assertEqual(confirm.call_count, 1)
                self.assertTrue(window.project_history._detached)

            # Resetting game connection and closing again produces zero RuntimeWarnings
            reset_game_connection()
            window.close()
            window.project_history.detach()
            window.welcome.disconnect_signals()
            window.deleteLater()
            self.app.processEvents()

        runtime_warnings = [w for w in caught if issubclass(w.category, RuntimeWarning)]
        self.assertEqual(runtime_warnings, [], [str(w.message) for w in runtime_warnings])

    def test_new_character_dialog_size_season_emblem_and_stable_easy_read_preview(self):
        from meetcute import skin
        from meetcute.theme import apply_theme
        from meetcute_core.starters import STARTERS

        self.addCleanup(apply_theme, self.app, content_root=None)
        skin.set_easy_read(True)
        apply_theme(self.app, content_root=None)
        dialog = NewCharacterDialog()
        self.addCleanup(dialog.deleteLater)
        self.assertEqual((dialog.width(), dialog.height()), (540, 510))
        dialog.show()
        self.app.processEvents()

        preview_heights = set()
        for starter in STARTERS:
            dialog.select_starter(starter.id)
            self.app.processEvents()
            preview_heights.add(dialog.starter_preview.height())
            if starter.id == "blank":
                self.assertTrue(dialog.starter_birthday_row.isHidden())
            else:
                self.assertFalse(dialog.starter_birthday_row.isHidden())
                self.assertFalse(dialog.season_icon.pixmap().isNull())
                self.assertEqual(dialog.season_icon.property("season"), starter.season)
                self.assertIn(starter.season.title(), dialog.starter_birthday.text())
        self.assertEqual(len(preview_heights), 1, f"Preview height jumped across starters: {preview_heights}")

    def test_autosave_controller_caches_enabled_and_handles_stub_settings(self):
        from types import SimpleNamespace
        from PySide6.QtCore import QObject

        class StubWindow(QObject):
            project_file = Path("character.json")
            loading = False
            dirty = True

            def quiet_save(self):
                return True

        reads = []
        class CountingSettings:
            def value(self, key, default=None):
                reads.append(key)
                return True

            def setValue(self, key, val):
                pass

            def sync(self):
                pass

        with patch("meetcute.game_import.game_import_settings", return_value=CountingSettings()):
            win = StubWindow()
            ctrl = AutosaveController(win)
            self.assertEqual(len(reads), 1)
            self.assertTrue(ctrl.enabled)
            ctrl.schedule()
            self.assertEqual(len(reads), 1)
            ctrl.set_enabled(False)
            self.assertFalse(ctrl.enabled)
            self.assertEqual(len(reads), 1)

        with patch("meetcute.game_import.game_import_settings", return_value=SimpleNamespace()):
            win2 = StubWindow()
            ctrl2 = AutosaveController(win2)
            self.assertTrue(ctrl2.enabled)
            ctrl2.set_enabled(False)
            self.assertFalse(ctrl2.enabled)

    def test_workspace_context_tracks_story_steps_and_all_sibling_sections(self):
        window = self.make_window()

        window.open_section("overview")
        ctx = window.workspace_context()
        self.assertIsInstance(ctx, WorkspaceContext)
        self.assertEqual((ctx.section, ctx.subtab, ctx.game_connected), ("overview", "", False))

        window.open_section("dialogue")
        window.dialogue_tabs.setCurrentIndex(2)
        self.assertEqual((window.workspace_context().section, window.workspace_context().subtab), ("dialogue", "marriage"))

        window.open_section("schedule")
        window.routine.set_mode("festivals")
        self.assertEqual((window.workspace_context().section, window.workspace_context().subtab), ("schedule", "festivals"))
        window.routine.set_mode("special")
        self.assertEqual(window.workspace_context().subtab, "special")

        window.open_section("artwork")
        window.artwork.select_appearance("winter")
        self.assertEqual((window.workspace_context().section, window.workspace_context().subtab), ("artwork", "winter"))

        window.open_section("home")
        window.world.room_switch.setCurrentIndex(1)
        self.assertEqual((window.workspace_context().section, window.workspace_context().subtab), ("home", "spouse_room"))

        window.open_section("export")
        window.export_page.tabs.setCurrentIndex(1)
        self.assertEqual((window.workspace_context().section, window.workspace_context().subtab), ("export", "playtest"))

        # Story section delegates to HeartEventsStudioPage.workspace_context() and fills game_connected
        window.open_section("story")
        ev = window.story.events()[0]
        window.story.open_event(ev.id)
        for step_idx in range(5):
            window.story.set_current_step(step_idx)
            s_ctx = window.workspace_context()
            self.assertEqual(s_ctx.section, "story")
            self.assertEqual(s_ctx.view_mode, "studio")
            self.assertEqual(s_ctx.event_id, ev.id)
            self.assertEqual(s_ctx.current_step, step_idx + 1)
            self.assertFalse(s_ctx.game_connected)

        game_dir = fake_game(self.folder / "CtxGame")
        game_connection().set_folder(game_dir)
        self.assertTrue(window.workspace_context().game_connected)

    def test_open_designer_with_prompt_and_zero_jank_refresh_from_external_edit(self):
        window = self.make_window()
        window.designer.inline = True
        provider = ScriptedProvider([text_reply("Updated!")])
        window.designer.set_provider(provider)

        # open_designer_with_prompt(send=False) pre-fills without sending; send=True sends immediately
        window.open_designer_with_prompt("Draft a rainy pier scene.", send=False)
        self.assertFalse(window.designer.isHidden())
        self.assertEqual(window.designer.input.toPlainText(), "Draft a rainy pier scene.")
        self.assertEqual(len(provider.calls), 0)

        window.open_designer_with_prompt("Polish line one.", send=True)
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(window.designer.input.toPlainText(), "")

        # Zero-jank external edit preserves current step, selected beat, map key, and skips fit_to_frame
        window.open_section("story")
        ev = window.story.events()[0]
        window.story.open_event(ev.id)
        window.story.set_current_step(3)  # Step 4: Action & animation
        prev_map_key = window.story._loaded_map_key
        self.assertIsNotNone(prev_map_key)
        target_beat = ev.scenes[0].beats[0]

        updated = deepcopy(window.project_snapshot())
        edited_events = list(updated["character"]["events"])
        target_ev_dict = next(e for e in edited_events if e.get("id") == ev.id)
        target_ev_dict["scenes"][0]["beats"][0]["anchor"]["text"] = "Listen to the rain on the pier."
        receipt = {
            "section": "story",
            "title": "Updated Heart events",
            "detail": "Updated dialogue line",
            "event_id": ev.id,
            "beat_id": target_beat.id,
            "step": 3,
            "anchor": build_story_anchor(ev.id, step=3, cut_index=0, beat_id=target_beat.id),
        }

        before_undo = window.project_history.history.undo_count
        with patch.object(window.story, "refresh_from_external_edit", wraps=window.story.refresh_from_external_edit) as spy_refresh, \
             patch.object(window.story, "_load_studio_artwork", wraps=window.story._load_studio_artwork) as spy_art, \
             patch.object(window.story.stage_canvas, "load_map_async") as spy_load_map_async, \
             patch.object(window.story.stage_canvas, "fit_to_frame") as spy_fit:
            window.apply_designer_change(updated, receipt)
            spy_refresh.assert_called_once()
            self.assertEqual(spy_refresh.call_args.kwargs.get("receipt"), receipt)
            spy_art.assert_not_called()
            spy_load_map_async.assert_not_called()
            spy_fit.assert_not_called()

        self.assertEqual(window.story._loaded_map_key, prev_map_key)

        # Direct set_project(..., from_history=True) also skips disk artwork & map reloads on text-only edits
        with patch.object(window.story, "_load_studio_artwork", wraps=window.story._load_studio_artwork) as spy_art_hist, \
             patch.object(window.story.stage_canvas, "load_map_async") as spy_map_hist:
            window.story.set_project(updated, from_history=True)
            spy_art_hist.assert_not_called()
            spy_map_hist.assert_not_called()

        # Step was NOT yanked from Step 4, beat highlight pulsed, and Undo reverts in 1 step
        self.assertEqual(window.story._current_step, 3)
        self.assertEqual(window.story.storyboard._highlighted_beat_id, target_beat.id)
        self.assertEqual(window.project_history.history.undo_count, before_undo + 1)
        cur_ev = window.story.current_event()
        self.assertIsInstance(cur_ev.scenes[0].beats[0].anchor, DialogueAnchor)
        self.assertEqual(cur_ev.scenes[0].beats[0].anchor.text, "Listen to the rain on the pier.")

        self.assertTrue(window.project_history.undo())
        reverted_ev = window.story.current_event()
        self.assertNotEqual(reverted_ev.scenes[0].beats[0].anchor.text, "Listen to the rain on the pier.")

    def test_ten_section_shell_shortcuts_workspace_context_and_all_12_studio_anchors(self):
        from meetcute_core.custom_items import CustomItem, serialize_custom_items
        from meetcute_core.mail_quests import MailLetter, StoryQuest, serialize_mail_letters, serialize_story_quests
        from tests.test_designer_artwork_session import scripted_images

        window = self.make_window()
        self.assertFalse(hasattr(window, "schedule_tabs"))
        self.assertEqual(len(window._section_shortcuts), 10)
        self.assertEqual(window._section_shortcuts[-1].key().toString(), QKeySequence("Ctrl+0").toString())
        self.assertEqual(window.dialogue_tabs.count(), 5)
        self.assertEqual(window.dialogue_tabs.tabText(window.movies_tab), "Movies")

        doc = new_project()
        char = doc["character"]
        char["name"] = "Maren"
        char["mail"] = serialize_mail_letters([
            MailLetter(id="mail_tea", slug="silverleaf_tea", title="Silverleaf Tea", body="Dear {Farmer}, enjoy!"),
        ])
        char["quests"] = serialize_story_quests([
            StoryQuest(id="quest_quartz", slug="polish_compass", title="Polishing the Compass",
                       description="Bring quartz.", objective="Bring 1 Refined Quartz.",
                       reaction_text="Thank you, @!$h"),
        ])
        char["custom_items"] = serialize_custom_items([
            CustomItem(id="item_tea", slug="silverleaf_tea", display_name="Silverleaf Tea",
                       placeholder=True, placeholder_description="A steaming porcelain teacup"),
        ])
        window.load_document(doc)

        # WorkspaceContext covers all 10 sections including Movies and Letters & quests
        window.open_section("dialogue")
        window.dialogue_tabs.setCurrentIndex(window.movies_tab)
        m_ctx = window.workspace_context()
        self.assertEqual((m_ctx.section, m_ctx.subtab), ("dialogue", "movies"))

        window.open_section("letters")
        l_ctx = window.workspace_context()
        self.assertEqual((l_ctx.section, l_ctx.subtab), ("letters", "mail"))
        self.assertEqual((l_ctx.mail_count, l_ctx.quest_count), (1, 1))
        self.assertEqual(l_ctx.selected_mail_id, "mail_tea")
        window.letters.set_active_subtab("quests")
        q_ctx = window.workspace_context()
        self.assertEqual((q_ctx.section, q_ctx.subtab, q_ctx.selected_quest_id), ("letters", "quests", "quest_quartz"))

        # All 12 canonical studio anchor schemes route cleanly via open_studio_anchor
        ev = window.story.events()[0] if window.story.events() else None
        if ev is not None:
            self.assertTrue(window.open_studio_anchor(f"story:event:{ev.id}:step:2"))
            self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["story"])
        else:
            self.assertTrue(window.open_studio_anchor("story:"))
            self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["story"])

        self.assertTrue(window.open_studio_anchor("routine:daily"))
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["schedule"])
        self.assertEqual(window.routine.mode(), "daily")

        self.assertTrue(window.open_studio_anchor("festival:spring24:year:2:phase:set_up"))
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["schedule"])
        self.assertEqual(window.routine.mode(), "festivals")

        self.assertTrue(window.open_studio_anchor("dialogue:marriage"))
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["dialogue"])
        self.assertEqual(window.dialogue_tabs.currentIndex(), 2)

        self.assertTrue(window.open_studio_anchor("movie:concessions"))
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["dialogue"])
        self.assertEqual(window.dialogue_tabs.currentIndex(), window.movies_tab)
        self.assertEqual(window.movies.active_section(), "concessions")

        self.assertTrue(window.open_studio_anchor("gifts:taste:love"))
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["gifts"])

        self.assertTrue(window.open_studio_anchor("gifts:reaction:love"))
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["dialogue"])
        self.assertEqual(window.dialogue_tabs.currentIndex(), window.gift_reactions_tab)

        self.assertTrue(window.open_studio_anchor("item:silverleaf_tea"))
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["gifts"])

        # item:<id>:gen opens AI Designer pre-filled when artwork is enabled
        window.designer.set_provider(scripted_images())
        self.assertTrue(window.open_studio_anchor("item:silverleaf_tea:gen"))
        self.assertIn("custom_item", window.designer.input.toPlainText())
        self.assertIn("Silverleaf Tea", window.designer.input.toPlainText())

        self.assertTrue(window.open_studio_anchor("mail:silverleaf_tea"))
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["letters"])
        self.assertEqual(window.letters.active_subtab(), "mail")
        self.assertEqual(window.letters.selected_mail().id, "mail_tea")

        self.assertTrue(window.open_studio_anchor("quest:polish_compass"))
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["letters"])
        self.assertEqual(window.letters.active_subtab(), "quests")
        self.assertEqual(window.letters.selected_quest().id, "quest_quartz")

        self.assertTrue(window.open_studio_anchor("social"))
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["identity"])

        self.assertTrue(window.open_studio_anchor("artwork:winter:portrait"))
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["artwork"])
        self.assertEqual(window.artwork.variant, "winter")
        self.assertEqual(window.artwork.kind, "portrait")

        self.assertTrue(window.open_studio_anchor("home:spouse"))
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["home"])
        self.assertEqual(window.world.room_switch.currentIndex(), 1)

        # Malformed anchor returns False cleanly
        self.assertFalse(window.open_studio_anchor("unknown:foo"))

        # create_unlock_letter helper jumps to letters and creates a cooking recipe letter
        window._create_unlock_letter_for_recipe("Silverleaf Tea", "cooking")
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["letters"])
        self.assertEqual(window.letters.active_subtab(), "mail")
        self.assertEqual(len(window.letters._letters), 2)


if __name__ == "__main__":
    unittest.main()
