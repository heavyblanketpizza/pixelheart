"""Headless Qt desktop tests for the Smart SMAPI Log Analyzer in PlaytestPage."""
from __future__ import annotations

import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QWidget

from meetcute.game_connection import reset_game_connection
from meetcute.playtest_page import PlaytestPage, SmapiDiagnosticCard
from meetcute.theme import apply_theme
from meetcute_core.projects import new_project
from meetcute_core.story import exported_mod_id, exported_npc_id
from tests.qt_support import QtTestCase

_RAW_EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")


class _FakeStatusBar:
    def __init__(self) -> None:
        self.messages: list[tuple[str, int]] = []

    def showMessage(self, text: str, timeout: int = 0) -> None:
        self.messages.append((text, timeout))


class _FakeHistory:
    def record_current(self) -> None:
        pass

    def close_group(self) -> None:
        pass


class _StubExportPage:
    def __init__(self, issues: list[dict[str, str]] | None = None) -> None:
        self.issues = list(issues or [])
        self.tabs = MagicMock()


class _StubWindow:
    def __init__(self, document: dict | None = None) -> None:
        self.document = document if document is not None else new_project()
        self.document["character"].update(id="maren-1", name="Maren", internal_name="Maren")
        self.project_history = _FakeHistory()
        self.export_page = _StubExportPage()
        self.world = MagicMock()
        self.story = MagicMock()
        self.errors: list[tuple[str, str]] = []
        self._status_bar = _FakeStatusBar()

    def statusBar(self) -> _FakeStatusBar:
        return self._status_bar

    def collect(self) -> None:
        pass

    def show_error(self, title: str, message: str) -> None:
        self.errors.append((title, message))

    def open_section(self, _key: str) -> None:
        pass

    def open_life_editor(self, _kind: str) -> None:
        pass

    def external_project_changed(self) -> None:
        pass

    def export_project(self, *, stay_on_current_tab: bool = False) -> bool:
        _ = stay_on_current_tab
        return True


class SmartSmapiAnalyzerDesktopTests(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app, content_root=None)

    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="meetcute-smapi-ui-")))
        self.settings = QSettings(str(self.folder / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=self.settings))
        reset_game_connection()
        self.window = _StubWindow()
        self.page = PlaytestPage(self.window)
        self.addCleanup(self.page.deleteLater)

    def test_neutral_clean_warning_and_anchored_error_cards_with_studio_jumps(self) -> None:
        mod_id = exported_mod_id(self.window.document["character"])
        npc_id = exported_npc_id(self.window.document["character"])

        # 1. Initial neutral state before any log exists
        self.assertEqual(self.page.smapi_status_badge.text(), "No SMAPI log yet")
        self.assertEqual(self.page.smapi_error_count, 0)
        self.assertEqual(self.page.smapi_warning_count, 0)
        self.assertEqual(self.page.diagnostic_cards(), [])
        self.assertFalse(self.page.copy_log_button.isEnabled())

        missing_log = self.folder / "missing-SMAPI-latest.txt"
        res_missing = self.page.scan_latest_smapi_log(log_path=missing_log)
        self.assertFalse(res_missing.found)
        self.assertEqual(self.page.smapi_status_badge.text(), "No SMAPI log yet")
        self.assertEqual(self.page.smapi_status_badge.property("tone"), "info")

        # 2. Clean log (unrelated mods' warnings/errors ignored -> green 0 mod issues)
        clean_log = self.folder / "SMAPI-clean.txt"
        clean_log.write_text(
            "[12:00:01 INFO  SMAPI] Loaded 20 mods\n"
            f"[12:00:02 INFO  Content Patcher] Loaded {mod_id}\n"
            "[12:00:03 ERROR SpaceCore] Unrelated error from another mod\n"
            "[12:00:04 WARN  FarmTypeManager] Unrelated warning\n",
            encoding="utf-8",
        )
        res_clean = self.page.scan_latest_smapi_log(log_path=clean_log)
        self.assertTrue(res_clean.found)
        self.assertEqual(res_clean.error_count, 0)
        self.assertEqual(res_clean.warning_count, 0)
        self.assertEqual(self.page.smapi_status_badge.text(), "0 mod issues")
        self.assertEqual(self.page.smapi_status_badge.property("tone"), "success")
        self.assertEqual(self.page.diagnostic_cards(), [])

        # 3. Warnings-only log -> amber badge + collapsible raw line + Fix in studio jump
        warn_log = self.folder / "SMAPI-warn.txt"
        warn_log.write_text(
            f"[12:05:00 WARN  Content Patcher] Can't apply data patch \"Maren: Flower Dance Y2 "
            f"[MEETC#TE:festival:spring24:year:2:phase:main_event]\" to Data/Festivals/spring24: "
            "the target entry could not be merged cleanly.\n",
            encoding="utf-8",
        )
        res_warn = self.page.scan_latest_smapi_log(log_path=warn_log)
        self.assertTrue(res_warn.found)
        self.assertEqual(res_warn.error_count, 0)
        self.assertEqual(res_warn.warning_count, 1)
        self.assertEqual(self.page.smapi_status_badge.text(), "1 warning")
        self.assertEqual(self.page.smapi_status_badge.property("tone"), "warning")
        self.assertEqual(len(self.page.diagnostic_cards()), 1)

        # 4. Mixed errors & warnings with Stage 1 anchors + one unanchored error
        mixed_log = self.folder / "SMAPI-mixed.txt"
        mixed_log.write_text(
            "\n".join([
                f"[12:10:01 ERROR Content Patcher] Can't apply data patch \"Maren: Mail "
                f"[MEETC#TE:mail:silverleaf_tea]\" to Data/mail: invalid JSON in patch.",
                f"[12:10:02 ERROR Content Patcher] Can't apply data patch \"Maren: Recipe "
                f"[MEETC#TE:item:silverleaf_tea:recipe]\" to Data/CookingRecipes: "
                "the FromFile 'assets/objects.png' doesn't exist.",
                f"[12:10:03 WARN  Content Patcher] Can't apply data patch \"Maren: Rainy "
                f"[MEETC#TE:routine:rule:rain]\" to Characters/schedules/{npc_id}: minor overlap.",
                f"[12:10:04 ERROR SMAPI] {mod_id} encountered an unexpected runtime error with no asset path.",
            ]) + "\n",
            encoding="utf-8",
        )
        jumps: list[str] = []
        context_pings: list[dict] = []
        self.page.jumpToAnchorRequested.connect(jumps.append)
        self.page.contextChanged.connect(lambda: context_pings.append(self.page.workspace_context_fragment()))

        res_mixed = self.page.scan_latest_smapi_log(log_path=mixed_log)
        self.assertEqual(res_mixed.error_count, 3)
        self.assertEqual(res_mixed.warning_count, 1)
        self.assertEqual(self.page.smapi_error_count, 3)
        self.assertEqual(self.page.smapi_status_badge.text(), "3 errors · 1 warning")
        self.assertEqual(self.page.smapi_status_badge.property("tone"), "error")
        self.assertTrue(self.page.copy_log_button.isEnabled())

        cards = self.page.diagnostic_cards()
        self.assertEqual(len(cards), 4)
        self.assertTrue(all(isinstance(c, SmapiDiagnosticCard) for c in cards))

        # Raw log line starts hidden and toggles open cleanly
        first_card = cards[0]
        self.assertTrue(first_card.raw_line_view.isHidden())
        first_card.raw_toggle_button.click()
        self.assertFalse(first_card.raw_line_view.isHidden())
        self.assertIn("silverleaf_tea", first_card.raw_line_view.toPlainText())
        first_card.raw_toggle_button.click()
        self.assertTrue(first_card.raw_line_view.isHidden())

        # Fix in studio buttons appear ONLY when studio_anchor is non-empty and emit exact anchor URIs
        anchored_cards = [c for c in cards if c.diagnostic.studio_anchor]
        unanchored_cards = [c for c in cards if not c.diagnostic.studio_anchor]
        self.assertEqual(len(anchored_cards), 3)
        self.assertEqual(len(unanchored_cards), 1)
        self.assertIsNone(unanchored_cards[0].fix_button)

        for card_widget in anchored_cards:
            self.assertIsNotNone(card_widget.fix_button)
            self.assertEqual(card_widget.fix_button.text(), "Fix in studio →")
            self.assertNotEqual(card_widget.fix_button.objectName(), "primary")
            card_widget.fix_button.click()

        self.assertEqual(
            jumps,
            [
                "mail:silverleaf_tea",
                "item:silverleaf_tea:recipe",
                "routine:rule:rain",
            ],
        )

        # Workspace context fragment exposes exact locked #181/#182 fields and updates live
        self.window.export_page.issues = [
            {"level": "error", "field": "portrait", "message": "Missing portrait"},
            {"level": "warning", "field": "gifts", "message": "Add more liked gifts"},
            {"level": "warning", "field": "dialogue", "message": "Write rainy dialogue"},
        ]
        self.page.refresh_testing()
        self.page.tests.setCurrentRow(1)
        frag = self.page.workspace_context_fragment()
        self.assertEqual(frag["export_error_count"], 1)
        self.assertEqual(frag["export_warning_count"], 2)
        self.assertEqual(frag["smapi_error_count"], 3)
        self.assertEqual(frag["selected_playtest_id"], self.page.cases[1]["id"])
        self.assertGreaterEqual(len(context_pings), 2)

        # Zero raw OS emojis in analyzer buttons/labels and analyzer actions are not primary green
        self.assertNotEqual(self.page.check_smapi_log_button.objectName(), "primary")
        self.assertNotEqual(self.page.open_log_file_button.objectName(), "primary")
        for w in self.page.findChildren(QWidget):
            if isinstance(w, (QPlainTextEdit, QLineEdit)):
                continue
            if isinstance(w, (QLabel, QPushButton)):
                self.assertEqual(_RAW_EMOJI_RE.findall(w.text()), [], f"Raw emoji in {w.text()!r}")

        # Showing at 636px / 758px / 1068px preserves scanned cards and clips zero Fix buttons
        for width in (636, 758, 1068):
            self.page.resize(width, 900)
            self.page.show()
            self.app.processEvents()
            self.assertEqual(len(self.page.diagnostic_cards()), 4)
            for card_widget in self.page.diagnostic_cards():
                if card_widget.fix_button is not None:
                    right = card_widget.fix_button.mapTo(
                        self.page,
                        card_widget.fix_button.rect().bottomRight(),
                    ).x()
                    self.assertLessEqual(
                        right,
                        width + 2,
                        f"Fix in studio button clipped at width={width}: right={right}",
                    )

    def test_open_log_file_fallback_and_refresh_from_external_edit(self) -> None:
        mod_id = exported_mod_id(self.window.document["character"])
        log_file = self.folder / "manual-log.txt"
        log_file.write_text(
            f"[14:00:00 ERROR Content Patcher] Can't apply data patch \"Maren: Quests "
            f"[MEETC#TE:quest:compass_glass]\" to Data/Quests: invalid quest format for {mod_id}.\n",
            encoding="utf-8",
        )
        jumps: list[str] = []
        self.page.jumpToAnchorRequested.connect(jumps.append)

        with patch("meetcute.playtest_page.QFileDialog.getOpenFileName", return_value=(str(log_file), "")):
            self.page.read_log()

        self.assertIn("compass_glass", self.page.log_summary.toPlainText())
        self.assertEqual(self.page.smapi_error_count, 1)
        self.assertEqual(len(self.page.diagnostic_cards()), 1)
        self.page.diagnostic_cards()[0].fix_button.click()
        self.assertEqual(jumps, ["quest:compass_glass"])

        # refresh_from_external_edit preserves selected playtest ID
        self.page.refresh_testing()
        self.page.tests.setCurrentRow(2)
        selected_id = self.page.current_test
        updated_doc = new_project()
        updated_doc["character"].update(id="maren-1", name="Maren Updated", internal_name="Maren")
        self.page.refresh_from_external_edit(updated_doc)
        self.assertEqual(self.page.current_test, selected_id)

    def test_narrow_reflow_zero_horizontal_overflow_and_single_primary_cta(self) -> None:
        from meetcute.game_connection import game_connection
        from tests.test_game_install import fake_game

        game = fake_game(
            self.folder / "SteamLibrary" / "steamapps" / "common" / "Stardew Valley",
            smapi=True,
            cp_version="2.9.1",
        )
        game_connection().set_folder(game)
        self.window.document.setdefault("world", {})["dependencies"] = [
            {"id": "Maren.CustomFurniture", "minimum_version": "0.5.0", "required": True}
        ]
        self.page.refresh_testing()

        npc_id = exported_npc_id(self.window.document["character"])
        self.page.analyze_log_text(
            f"[12:10:01 ERROR Content Patcher] Can't apply data patch \"Maren: Mail "
            f"[MEETC#TE:mail:welcome_tea]\" to Data/mail: invalid attachment syntax.\n"
            f"[12:10:02 WARN  Content Patcher] Can't apply data patch \"Maren: Rainy "
            f"[MEETC#TE:routine:rule:rain]\" to Characters/schedules/{npc_id}: tile overlap.\n"
        )

        scroll = QScrollArea()
        self.addCleanup(scroll.deleteLater)
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.page)
        scroll.show()

        for width in (626, 814):
            scroll.resize(width + 10, 620)
            self.app.processEvents()
            self.assertLessEqual(self.page.minimumSizeHint().width(), 560)
            self.assertEqual(scroll.horizontalScrollBar().maximum(), 0, f"Overflow at width={width}")
            vp_w = scroll.viewport().width()
            mods_right = self.page.open_mods_button.mapTo(
                scroll.viewport(), self.page.open_mods_button.rect().bottomRight()
            ).x()
            self.assertLessEqual(mods_right, vp_w, f"Open Mods folder clipped at width={width}")
            for card_widget in self.page.diagnostic_cards():
                if card_widget.fix_button is not None:
                    fix_right = card_widget.fix_button.mapTo(
                        scroll.viewport(), card_widget.fix_button.rect().bottomRight()
                    ).x()
                    self.assertLessEqual(fix_right, vp_w, f"Fix in studio clipped at width={width}")

        self.assertNotEqual(self.page.pass_button.objectName(), "primary")
        visible_primaries = [
            b.text() for b in self.page.findChildren(QPushButton)
            if b.isVisible() and b.objectName() == "primary"
        ]
        self.assertEqual(visible_primaries, ["Export && install to Stardew"])
        scroll.takeWidget()
        self.page.setParent(None)


if __name__ == "__main__":
    unittest.main()
