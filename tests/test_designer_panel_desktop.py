"""Headless coverage for the AI designer's setup dialog, dock panel and window wiring."""
import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QSettings, Qt, QUrl
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QGridLayout, QLabel, QLineEdit

from meetcute.app import MainWindow, SECTION_INDEX
from meetcute.designer_config import PANEL_VISIBLE_KEY, load_designer_config, save_designer_config
from meetcute.designer_panel import (
    TOOL_ACTIVITY,
    WindowDocumentPort,
    _receipt_html,
    contextual_prompt_chips,
    render_markdown,
)
from meetcute.game_import import game_import_settings
from meetcute import designer_setup
from meetcute.designer_setup import DesignerSetupDialog
from meetcute_core.event_assets import EventAssetPack, EventOutfit, serialize_event_assets
from meetcute_core.projects import new_project
from meetcute.skin import set_easy_read
from meetcute.theme import apply_theme
from meetcute_designer.config import DesignerConfig
from meetcute_designer.context import WorkspaceContext
from meetcute_designer.google_provider import GoogleProvider
from meetcute_designer.providers import STREAM_RESET, ProviderError, Reply, ToolCall
from meetcute_designer.session import PortClosed
from tests.designer_support import NULL_IDENTITY, ScriptedProvider, text_reply, tool_reply
from tests.test_designer_artwork_session import scripted_images
from tests.qt_support import QtTestCase


class SetupDialogTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def test_values_follow_fields_and_url_rules(self):
        dialog = DesignerSetupDialog(None, DesignerConfig.from_mapping({}), inline=True)
        dialog.provider_buttons["local"].setChecked(True)
        dialog.forms["local"].model.setCurrentText("qwen")
        dialog.local_url.setText("http://192.168.1.5:11434/v1/")
        self.assertEqual(dialog.values()["designer/provider"], "local")
        self.assertEqual(dialog.values()["designer/local_base_url"], "http://192.168.1.5:11434/v1")
        self.assertFalse(dialog.url_notice.isHidden())
        self.assertIn("isn't encrypted", dialog.url_notice.text())
        dialog.local_url.setText("ftp://x")
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertEqual(dialog.forms["anthropic"].key.echoMode(), QLineEdit.EchoMode.Password)

    def test_local_copy_points_at_llama_cpp_and_mlx(self):
        dialog = DesignerSetupDialog(None, DesignerConfig.from_mapping({}), inline=True)
        self.assertEqual(dialog.local_url.text(), "http://localhost:8080/v1")
        texts = " ".join(widget.text() for widget in dialog.findChildren(QLabel))
        self.assertIn("llama-server", texts)
        self.assertIn("mlx_lm.server", texts)
        self.assertIn("--jinja", texts)
        self.assertNotIn("Ollama", texts)

    def test_closing_the_dialog_mid_check_lets_the_check_finish(self):
        dialog = DesignerSetupDialog(None, DesignerConfig.from_mapping({"designer/provider": "local", "designer/local_model": "qwen"}))

        def slow_check(_config):
            time.sleep(0.4)
            return {"qwen": None}

        with patch("meetcute.designer_setup.discover_models", side_effect=slow_check):
            dialog.run_check()
            dialog.done(0)
            dialog.deleteLater()
            self.application.processEvents()
            self.assertTrue(designer_setup.pending_checks())
            designer_setup.wait_for_checks(5000)
            self.application.processEvents()
        self.assertFalse(designer_setup.pending_checks())

    def test_check_reports_provider_result(self):
        dialog = DesignerSetupDialog(None, DesignerConfig.from_mapping({"designer/provider": "local", "designer/local_model": "qwen"}), inline=True)
        with patch("meetcute.designer_setup.discover_models", return_value={"qwen": None, "llama": None}):
            dialog.run_check()
        self.assertEqual(dialog.check_result.text(), "2 models available")
        self.assertEqual(dialog.check_result.property("tone"), "success")
        with patch("meetcute.designer_setup.discover_models", side_effect=ProviderError("not_running", "Nothing is answering")):
            dialog.run_check()
        self.assertEqual(dialog.check_result.text(), "Nothing is answering")
        self.assertEqual(dialog.check_result.property("tone"), "error")

    def test_setup_off_hides_notice_and_check_local_blank_model_discovery_and_save_guard(self):
        with patch.dict(os.environ, {}, clear=True):
            dialog = DesignerSetupDialog(None, DesignerConfig.from_mapping({}), inline=True)
            # Google Gemini 4 Neon (XHIGH) is selected by default
            self.assertEqual(dialog.selected_provider(), "google")
            self.assertEqual(dialog.forms["google"].model.currentText(), "gemini-4-neon")
            self.assertEqual(dialog.forms["google"].thinking.currentData(), "XHIGH")
            self.assertFalse(dialog.notice.isHidden())
            self.assertFalse(dialog.check_row.isHidden())
            # Blank Google key refuses Save with a clear error when env var is absent
            dialog.accept()
            self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
            self.assertFalse(dialog.url_notice.isHidden())

            dialog.provider_buttons["off"].setChecked(True)
            self.assertTrue(dialog.notice.isHidden())
            self.assertTrue(dialog.check_row.isHidden())
            off_height = dialog.sizeHint().height()

            # Local with blank model refuses Save, but Refresh models can populate it.
            dialog.provider_buttons["local"].setChecked(True)
            self.assertFalse(dialog.notice.isHidden())
            self.assertFalse(dialog.check_row.isHidden())
            self.assertGreater(dialog.sizeHint().height(), off_height)
            dialog.accept()
            self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
            self.assertFalse(dialog.url_notice.isHidden())

            with patch("meetcute.designer_setup.discover_models",
                       return_value={"qwen-7b": None, "llama-8b": None}):
                dialog.run_check()
            self.assertEqual(dialog.check_result.property("tone"), "success")
            self.assertEqual(dialog.forms["local"].model.currentText(), "qwen-7b")
            self.assertFalse(dialog.forms["local"].model.isHidden())
            self.assertEqual([dialog.forms["local"].model.itemText(i) for i in range(dialog.forms["local"].model.count())],
                             ["qwen-7b", "llama-8b"])
            dialog.forms["local"].model.setCurrentIndex(1)
            self.assertEqual(dialog.forms["local"].model.currentText(), "llama-8b")

            # Stale check result from earlier provider is ignored
            stale_gen = dialog._check_generation
            dialog.provider_buttons["anthropic"].setChecked(True)
            dialog._on_check_result(stale_gen, "Stale local result", True, ["qwen-7b"])
            self.assertEqual(dialog.check_result.text(), "")

            # Show/Hide toggle reveals and hides API key
            self.assertEqual(dialog.forms["anthropic"].key.echoMode(), QLineEdit.EchoMode.Password)
            dialog.forms["anthropic"].toggle.click()
            self.assertEqual(dialog.forms["anthropic"].key.echoMode(), QLineEdit.EchoMode.Normal)
            dialog.forms["anthropic"].toggle.click()
            self.assertEqual(dialog.forms["anthropic"].key.echoMode(), QLineEdit.EchoMode.Password)

    def test_google_env_var_detection_and_default_accept(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "AIza-env-test"}, clear=True):
            dialog = DesignerSetupDialog(None, DesignerConfig.from_mapping({}), inline=True)
            self.assertEqual(dialog.selected_provider(), "google")
            self.assertIn("GEMINI_API_KEY", dialog.forms["google"].env_hint.text())
            self.assertEqual(dialog.forms["google"].env_hint.property("tone"), "success")
            self.assertEqual(dialog.values()["designer/google_model"], "gemini-4-neon")
            self.assertEqual(dialog.values()["designer/google_thinking_level"], "XHIGH")
            dialog.accept()
            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_anthropic_env_var_detection(self):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-test-key"}):
            dialog = DesignerSetupDialog(None, DesignerConfig.from_mapping({"designer/provider": "anthropic"}), inline=True)
            self.assertIn("detected", dialog.forms["anthropic"].env_hint.text().lower())
            self.assertEqual(dialog.forms["anthropic"].env_hint.property("tone"), "success")

    def test_model_refresh_on_show_and_key_change_preserves_selection_and_rejects_old_results(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "from-env"}, clear=True), patch(
            "meetcute.designer_setup.discover_models", return_value={"new-model": ("AUTO", "NEW"), "plain": ("AUTO",)}
        ) as discover:
            dialog = DesignerSetupDialog(None, DesignerConfig(provider="openai", openai_model="private-id"))
            self.addCleanup(dialog.close)
            self.assertIn("OPENAI_API_KEY", dialog.forms["openai"].env_hint.text())
            self.assertEqual(dialog.values()["designer/openai_api_key"], "")
            dialog.show()
            form = dialog.forms["openai"]
            self.wait_until(lambda: form.model.count() == 2 and dialog.check_button.isEnabled())
            self.assertEqual(discover.call_count, 1)
            self.assertEqual(form.model.currentText(), "private-id")
            self.assertIn("isn’t listed", dialog.check_result.text())
            form.model.setCurrentIndex(0)
            self.assertNotIn("isn’t listed", dialog.check_result.text())
            self.assertEqual(form.thinking.currentData(), "AUTO")
            self.assertEqual(form.thinking.itemData(1), "NEW")
            form.thinking.setCurrentIndex(1)
            form.model.setCurrentIndex(1)
            self.assertTrue(form.thinking.isHidden())
            self.assertEqual(dialog.values()["designer/openai_thinking_level"], "AUTO")
            form.model.setCurrentIndex(0)
            self.assertEqual(form.thinking.currentData(), "NEW")

            old = dialog._check_generation
            form.key.setText("key-part")
            form.key.setText("key-replacement")
            dialog._on_check_result(old, "Old models", True, {"wrong-account": ("AUTO",)})
            self.assertEqual(form.model.count(), 0)
            discover.return_value = {"new-model": ("AUTO", "OTHER")}
            self.wait_until(lambda: form.model.count() == 1 and dialog.check_button.isEnabled())
            self.assertEqual(discover.call_count, 2)
            self.assertEqual(discover.call_args.args[0].api_key, "key-replacement")
            self.assertEqual(form.model.currentText(), "new-model")
            self.assertEqual(form.thinking.currentData(), "AUTO")
            self.assertEqual(form.thinking.itemData(1), "OTHER")
            dialog.close()

    def test_new_cloud_providers_require_their_own_keys_and_keep_manual_ids_on_failure(self):
        with patch.dict(os.environ, {}, clear=True), patch(
            "meetcute.designer_setup.discover_models", side_effect=ProviderError("offline", "Offline")
        ):
            dialog = DesignerSetupDialog(None, DesignerConfig(google_api_key="unrelated"), inline=True)
            for provider in ("openai", "openrouter"):
                dialog.provider_buttons[provider].setChecked(True)
                form = dialog.forms[provider]
                self.assertFalse(form.key.text())
                self.assertEqual(form.key.echoMode(), QLineEdit.EchoMode.Password)
                dialog.accept()
                self.assertIn("API key", dialog.url_notice.text())
                form.key.setText(provider + "-key")
                dialog.accept()
                self.assertIn("model", dialog.url_notice.text())
                form.model.setCurrentText("private/name")
                dialog.run_check()
                self.assertEqual(dialog.check_result.text(), "Offline")
                self.assertEqual(dialog.values()[f"designer/{provider}_model"], "private/name")
            dialog.accept()
            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
            self.assertEqual(dialog.values()["designer/openai_api_key"], "openai-key")
            self.assertEqual(dialog.values()["designer/openrouter_api_key"], "openrouter-key")

    def test_model_metadata_takes_precedence_and_round_trips_only_for_the_selected_id(self):
        dialog = DesignerSetupDialog(None, DesignerConfig(google_api_key="fake"), inline=True)
        google = dialog.forms["google"]
        with patch("meetcute.designer_setup.discover_models", return_value={
                "gemini-4-neon": ("AUTO", "FUTURE"), "gemini-new": ("AUTO",)}):
            dialog.run_check()
        self.assertEqual(google.thinking.currentData(), "AUTO")
        google.thinking.setCurrentIndex(1)
        saved = DesignerConfig.from_mapping(dialog.values())
        self.assertEqual(saved.google_thinking_level, "FUTURE")
        self.assertEqual(saved.thinking_options, ("AUTO", "FUTURE"))
        google.model.setCurrentText("gemini-new")
        self.assertTrue(google.thinking.isHidden())
        google.model.setCurrentText("manual")
        self.assertEqual(dialog.values()["designer/google_thinking_options"], "")
        self.assertEqual(dialog.values()["designer/google_thinking_level"], "AUTO")
        dialog.reject()

    def test_no_automatic_lookup_for_off_missing_key_or_changed_server_address(self):
        with patch.dict(os.environ, {}, clear=True):
            dialog = DesignerSetupDialog(None, DesignerConfig(provider="off", local_api_key="saved"))
            dialog.show()
            self.assertFalse(dialog._refresh_timer.isActive())
            dialog.provider_buttons["openai"].setChecked(True)
            self.assertFalse(dialog._refresh_timer.isActive())
            dialog.provider_buttons["local"].setChecked(True)
            self.assertTrue(dialog._refresh_timer.isActive())
            dialog.local_url.setText("https://new-host.example/v1")
            self.assertFalse(dialog._refresh_timer.isActive())
            dialog.close()

    def test_provider_radios_use_3x2_grid_and_page_dict_without_easy_read_overflow(self):
        set_easy_read(True)
        apply_theme(self.application)
        try:
            dialog = DesignerSetupDialog(None, DesignerConfig.from_mapping({}), inline=True)
            dialog.show()
            self.application.processEvents()
            grids = [item.layout() for i in range(dialog.layout().count())
                     if (item := dialog.layout().itemAt(i)) is not None and isinstance(item.layout(), QGridLayout)]
            self.assertTrue(grids, "expected 3x2 QGridLayout for provider radios")
            grid = grids[0]
            self.assertIs(grid.itemAtPosition(0, 0).widget(), dialog.provider_buttons["google"])
            self.assertIs(grid.itemAtPosition(0, 1).widget(), dialog.provider_buttons["anthropic"])
            self.assertIs(grid.itemAtPosition(1, 0).widget(), dialog.provider_buttons["openai"])
            self.assertIs(grid.itemAtPosition(1, 1).widget(), dialog.provider_buttons["openrouter"])
            self.assertIs(grid.itemAtPosition(2, 0).widget(), dialog.provider_buttons["local"])
            self.assertIs(grid.itemAtPosition(2, 1).widget(), dialog.provider_buttons["off"])
            for key, radio in dialog.provider_buttons.items():
                radio.setChecked(True)
                self.application.processEvents()
                self.assertIs(dialog.pages.currentWidget(), dialog._provider_pages[key])
                self.assertLessEqual(radio.geometry().right(), dialog.rect().right(), f"{key} radio overflowed in Easy Read")
            dialog.close()
        finally:
            set_easy_read(False)
            apply_theme(self.application)

    def test_wait_for_checks_uses_single_shared_deadline_and_deleted_dialog_slots_are_safe(self):
        dialog = DesignerSetupDialog(None, DesignerConfig.from_mapping({"designer/provider": "local", "designer/local_model": "qwen"}))

        def slow_check(_config):
            time.sleep(0.55)
            return {"qwen": None}

        with patch("meetcute.designer_setup.discover_models", side_effect=slow_check):
            dialog.run_check()
            dialog.run_check()
            dialog.done(0)
            dialog.deleteLater()
            self.application.processEvents()
            # Guarded slots must safely ignore calls on a deleted C++ dialog
            dialog._on_check_result(0, "late", True, [])
            dialog._check_done(0)
            t0 = time.monotonic()
            designer_setup.wait_for_checks(180)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 0.42, f"wait_for_checks exceeded shared deadline: {elapsed:.2f}s")
            designer_setup.wait_for_checks(5000)
            self.application.processEvents()
        self.assertFalse(designer_setup.pending_checks())


class PanelTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        apply_theme(cls.application)

    def setUp(self):
        self._lib_tmp = tempfile.TemporaryDirectory(prefix="meetcute-panel-lib-")
        self.addCleanup(self._lib_tmp.cleanup)
        settings = QSettings(str(Path(self._lib_tmp.name) / "settings.ini"), QSettings.Format.IniFormat)
        settings_patch = patch("meetcute.game_import.game_import_settings", return_value=settings)
        settings_patch.start()
        self.addCleanup(settings_patch.stop)
        env_patch = patch.dict(os.environ, {
            "MEETCUTE_LIBRARY": str(Path(self._lib_tmp.name) / "library"),
            "MEETCUTE_PROJECTS": str(Path(self._lib_tmp.name) / "projects"),
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)
        save_designer_config({"designer/provider": "off"})
        self.window = MainWindow()
        self.panel = self.window.designer
        self.panel.inline = True

    def tearDown(self):
        if self.panel.turn is not None:
            self.panel.turn.wait(5000)
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()
        self.application.processEvents()

    def test_setup_card_when_off(self):
        self.assertFalse(self.panel.setup_card.isHidden())
        self.assertIsNone(self.panel.session)
        self.assertFalse(self.panel.new_button.isEnabled())
        card_text = " ".join(widget.text() for widget in self.panel.setup_card.findChildren(QLabel))
        self.assertIn("Gemini 4 Neon", card_text)
        self.assertIn("llama.cpp", card_text)
        self.assertNotIn("Ollama", card_text)

    def test_quick_connect_google_neon_xhigh_from_onboarding_card(self):
        with patch.dict(os.environ, {}, clear=True):
            self.panel.quick_google_key.setText("AIza-quick-key")
            self.panel.quick_connect_button.click()
            self.assertIsNotNone(self.panel.session)
            self.assertEqual(self.panel.session.provider.model, "gemini-4-neon")
            self.assertEqual(self.panel.session.provider.thinking_level, "XHIGH")
            self.assertIs(self.panel.pages.currentWidget(), self.panel.chat_page)
            self.assertEqual(self.panel.provider_badge.text(), "gemini-4-neon (XHigh)")

    def test_thinking_event_updates_live_status_and_markdown_code_fence_renders(self):
        class ThinkingProvider(ScriptedProvider):
            supports_thinking_events = True
            thinking_level = "XHIGH"

            def complete(self, *, system, tools, turns, on_text=None, on_thinking=None):
                if on_thinking is not None:
                    on_thinking("planning...")
                    seen_status.append(self.panel.status.text())
                return super().complete(system=system, tools=tools, turns=turns, on_text=on_text)

        seen_status = []
        provider = ThinkingProvider([text_reply("Try:\n```\nHello!$h\n```")], label="gemini-4-neon (XHigh)")
        provider.panel = self.panel
        self.panel.set_provider(provider)
        self.panel.send("Help me write a greeting")
        self.assertEqual(seen_status, ["Thinking deeply (XHigh)…"])
        self.assertIn("Hello!$h", self.panel.transcript.toPlainText())
        self.assertNotIn("```", self.panel.transcript.toPlainText())

    def test_turn_updates_document_one_undo_step_per_receipt(self):
        provider = ScriptedProvider([tool_reply(ToolCall("1", "set_identity", {**NULL_IDENTITY, "name": "Mira"}),
                                                ToolCall("2", "set_identity", {**NULL_IDENTITY, "tagline": "Bees"}), text="On it."),
                                     text_reply("Done.")])
        self.panel.set_provider(provider)
        before = self.window.project_history.history.undo_count
        self.panel.send("make her")
        self.assertEqual(self.window.document["character"]["name"], "Mira")
        self.assertEqual(self.window.identity.fields["name"].text(), "Mira")
        self.assertEqual(self.window.project_history.history.undo_count, before + 2)
        self.assertEqual([kind for kind, _ in self.panel.entries], ["notice", "user", "assistant", "receipt", "receipt", "assistant"])
        self.assertTrue(self.window.project_history.undo())
        self.assertEqual(self.window.document["character"]["tagline"], "")
        self.assertTrue(self.window.dirty)

    def test_receipt_link_opens_section(self):
        self.panel._anchor_clicked(QUrl("section:dialogue"))
        self.assertEqual(self.window.navigation.currentRow(), SECTION_INDEX["dialogue"])

    def test_provider_error_shows_message_and_reenables_send(self):
        self.panel.set_provider(ScriptedProvider([ProviderError("auth", "bad key")]))
        self.panel.send("hi")
        self.assertEqual(self.panel.entries[-1], ("error", "bad key"))
        self.assertTrue(self.panel.send_button.isEnabled())

    def test_stop_cancels_between_calls(self):
        holder = {}
        provider = ScriptedProvider([tool_reply(ToolCall("1", "read_character", {})), text_reply("never")],
                                    on_call=lambda p: holder["panel"].stop() if len(p.calls) == 1 else None)
        holder["panel"] = self.panel
        self.panel.set_provider(provider)
        self.panel.send("go")
        self.assertEqual(self.panel.entries[-1], ("notice", "Stopped"))

    def test_threaded_turn_round_trips_through_the_gui_thread(self):
        self.panel.inline = False
        provider = ScriptedProvider([tool_reply(ToolCall("1", "set_identity", {**NULL_IDENTITY, "name": "Mira"}), text="On it."),
                                     text_reply("Done.")])
        self.panel.set_provider(provider)
        self.panel.send("go")
        self.assertIsNotNone(self.panel.turn)
        self.assertFalse(self.panel.send_button.isEnabled())
        deadline = time.monotonic() + 15
        while self.panel.turn is not None and time.monotonic() < deadline:
            self.application.processEvents()
            time.sleep(0.01)
        self.assertIsNone(self.panel.turn, "the worker turn did not finish")
        self.assertEqual(self.window.document["character"]["name"], "Mira")
        self.assertEqual(self.window.identity.fields["name"].text(), "Mira")
        self.assertEqual([kind for kind, _ in self.panel.entries], ["notice", "user", "assistant", "receipt", "assistant"])
        self.assertTrue(self.panel.send_button.isEnabled())
        self.assertEqual(self.panel.status.text(), "test-model")

    def test_chat_box_keeps_its_own_undo_instead_of_the_projects(self):
        self.assertTrue(self.panel.input.property("projectHistoryTransient"))
        self.assertFalse(self.window.project_history._routes_undo(self.panel.input))

    def test_closing_the_window_mid_turn_finishes_the_worker_first(self):
        self.panel.inline = False
        provider = ScriptedProvider([text_reply("Slow hello.")], on_call=lambda p: time.sleep(0.4))
        self.panel.set_provider(provider)
        self.panel.send("hi")
        self.assertIsNotNone(self.panel.turn)
        deadline = time.monotonic() + 5
        while not provider.calls and time.monotonic() < deadline:
            self.application.processEvents()
            time.sleep(0.01)
        self.assertEqual(len(provider.calls), 1)
        self.window.dirty = False
        self.window.close()
        deadline = time.monotonic() + 15
        while self.panel.turn is not None and time.monotonic() < deadline:
            self.application.processEvents()
            time.sleep(0.01)
        self.assertIsNone(self.panel.turn, "the window closed while the worker was still running")
        self.assertIn(("assistant", "Slow hello."), self.panel.entries)

    def _drain(self, seconds=15):
        deadline = time.monotonic() + seconds
        while self.panel.turn is not None and time.monotonic() < deadline:
            self.application.processEvents()
            time.sleep(0.01)

    def test_stop_shows_stopping_until_the_worker_ends(self):
        self.panel.inline = False
        provider = ScriptedProvider([text_reply("Late.")], on_call=lambda p: time.sleep(0.4))
        self.panel.set_provider(provider)
        self.panel.send("go")
        self.panel.stop()
        self.assertEqual(self.panel.status.text(), "Stopping…")
        self._drain()
        self.assertEqual(self.panel.status.text(), "test-model")

    def test_opening_another_project_retires_the_running_turn(self):
        self.panel.inline = False
        provider = ScriptedProvider([tool_reply(ToolCall("1", "set_identity", {**NULL_IDENTITY, "name": "Mira"}), text="Late."), text_reply("never")],
                                    on_call=lambda p: time.sleep(0.4) if len(p.calls) == 1 else None)
        self.panel.set_provider(provider)
        self.panel.send("go")
        deadline = time.monotonic() + 5
        while not provider.calls and time.monotonic() < deadline:
            self.application.processEvents()
            time.sleep(0.01)
        self.assertEqual(len(provider.calls), 1)
        self.window.load_document(new_project())
        self._drain()
        self.assertEqual(self.window.document["character"]["name"], "New character")
        self.assertEqual([kind for kind, _ in self.panel.entries], ["notice"])
        self.assertTrue(self.panel.send_button.isEnabled())
        self.assertEqual(len(provider.calls), 1)

    def test_welcome_hides_dock_and_workspace_restores_it(self):
        self.panel.show()
        self.window.show_home()
        self.assertTrue(self.panel.isHidden())
        self.window.show_workspace()
        self.assertFalse(self.panel.isHidden())

    def test_words_show_as_they_arrive_and_settle_once(self):
        seen = []
        provider = ScriptedProvider([text_reply("Tell me\nabout them.")], stream=True,
                                    on_fragment=lambda p, fragment: seen.append(self.panel.transcript.toPlainText()))
        self.panel.set_provider(provider)
        self.panel.send("A beekeeper")
        self.assertTrue(seen[2].endswith("Tell me\n"), seen[2])
        self.assertEqual([kind for kind, _ in self.panel.entries], ["notice", "user", "assistant"])
        shown = self.panel.transcript.toPlainText()
        self.assertEqual(shown.count("Tell me"), 1, shown)
        self.assertTrue(shown.endswith("Tell me\nabout them."), shown)
        self.assertNotIn("\n\n\n", shown)

    def test_an_error_mid_stream_keeps_the_words_shown(self):
        def drop(provider, fragment):
            if fragment == "me":
                raise ProviderError("offline", "dropped")

        self.panel.set_provider(ScriptedProvider([text_reply("Tell me")], stream=True, on_fragment=drop))
        self.panel.send("go")
        self.assertEqual(self.panel.entries[-2:], [("assistant", "Tell "), ("error", "dropped")])
        self.assertEqual(self.panel.transcript.toPlainText().count("Tell "), 1)
        self.assertTrue(self.panel.send_button.isEnabled())

    def test_new_conversation_starts_afresh_with_the_same_provider(self):
        provider = ScriptedProvider([text_reply("Hello."), text_reply("Again.")])
        self.panel.set_provider(provider)
        self.panel.send("hi")
        first = self.panel.session
        self.assertTrue(self.panel.new_button.isEnabled())
        self.panel.new_button.click()
        self.assertEqual(self.panel.entries, [("notice", "Now chatting with test-model")])
        self.assertNotIn("Hello.", self.panel.transcript.toPlainText())
        self.assertIsNot(self.panel.session, first)
        self.assertIs(self.panel.session.provider, provider)
        self.panel.send("again")
        self.assertEqual(len(provider.calls[1][2]), 1)
        self.assertEqual(provider.calls[1][2][0].content[1].text, "again")

    def test_new_conversation_mid_turn_stops_it(self):
        self.panel.inline = False
        provider = ScriptedProvider([tool_reply(ToolCall("1", "set_identity", {**NULL_IDENTITY, "name": "Mira"}), text="Late."), text_reply("never")],
                                    on_call=lambda p: time.sleep(0.4) if len(p.calls) == 1 else None)
        self.panel.set_provider(provider)
        self.panel.send("go")
        deadline = time.monotonic() + 5
        while not provider.calls and time.monotonic() < deadline:
            self.application.processEvents()
            time.sleep(0.01)
        self.panel.new_button.click()
        self.assertFalse(self.panel.input.isEnabled())
        self._drain()
        self.assertEqual(self.window.document["character"]["name"], "New character")
        self.assertEqual([kind for kind, _ in self.panel.entries], ["notice"])
        self.assertTrue(self.panel.send_button.isEnabled())
        self.assertTrue(self.panel.input.isEnabled())
        self.assertEqual(len(provider.calls), 1)

    def test_window_document_port_rejects_stale_do_apply_and_do_snapshot_after_retire(self):
        port = WindowDocumentPort(self.window)
        original_name = self.window.document["character"]["name"]
        mutated = new_project()
        mutated["character"]["name"] = "StaleOverwrite"
        port.retire()
        holder = {}
        port._do_apply(mutated, {"section": "identity", "title": "Updated About them", "detail": "Set name"}, holder)
        self.assertTrue(holder.get("closed"))
        self.assertEqual(self.window.document["character"]["name"], original_name)
        with self.assertRaises(PortClosed):
            port._do_apply(mutated, {"section": "identity", "title": "Updated About them", "detail": "Set name"})
        snap_holder = {}
        port._do_snapshot(snap_holder)
        self.assertTrue(snap_holder.get("closed"))
        self.assertNotIn("document", snap_holder)

    def test_think_tags_never_commit_into_panel_transcript(self):
        self.panel.set_provider(ScriptedProvider([text_reply("<think>Hidden chain</think>\n\nHello **Mira**!")], stream=True))
        self.panel.send("hi")
        self.assertEqual(self.panel.entries[-1], ("assistant", "Hello **Mira**!"))
        html_text = self.panel.transcript.toHtml()
        self.assertNotIn("Hidden chain", html_text)
        self.assertIn("Mira", self.panel.transcript.toPlainText())
        self.assertNotIn("**Mira**", self.panel.transcript.toPlainText())
        self.assertIn("<b>Mira</b>", render_markdown("Hello **Mira**!"))

    def test_starters_rotate_in_empty_composer_and_follow_the_active_editor(self):
        provider = ScriptedProvider([])
        self.panel.set_provider(provider)
        self.window.show()
        self.panel.show()
        self.application.processEvents()
        composer = self.panel.input
        self.assertTrue(self.panel._starter_timer.isActive())
        self.assertIn("from scratch", composer.placeholderText())
        self.panel._starter_timer.timeout.emit()
        self.assertIn("dialogue", composer.placeholderText())
        self.assertEqual(composer.toPlainText(), "")
        QTest.keyClick(composer, Qt.Key.Key_Return)
        self.assertFalse(provider.calls)

        self.window.identity.fields["name"].setText("Mira")
        self.window.open_section("gifts")
        self.assertIn("Mira", composer.placeholderText())
        self.assertIn("gifts", composer.placeholderText())
        self.window.open_life_editor("spouse_dialogue")
        self.assertIn("marriage", composer.placeholderText())
        self.window.dialogue_tabs.setCurrentIndex(1)
        self.assertIn("heart event", composer.placeholderText())
        self.window.identity.fields["name"].setText("Jules")
        self.assertIn("Jules", composer.placeholderText())
        self.panel.hide()
        self.assertFalse(self.panel._starter_timer.isActive())

    def test_accepting_a_starter_is_editable_and_never_overwrites_a_draft(self):
        provider = ScriptedProvider([text_reply("Let's build them!")])
        self.panel.set_provider(provider)
        composer = self.panel.input
        idea = composer.placeholderText()
        QTest.keyClick(composer, Qt.Key.Key_Tab)
        self.assertEqual(composer.toPlainText(), idea)
        self.assertFalse(provider.calls)
        self.assertTrue(self.panel.use_idea_button.isHidden())
        self.assertFalse(self.panel._starter_timer.isActive())
        QTest.keyClick(composer, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        composer.insertPlainText("Make them a beekeeper.")
        self.window.open_section("schedule")
        self.panel._use_starter()
        self.assertEqual(composer.toPlainText(), idea + "\nMake them a beekeeper.")
        self.assertFalse(provider.calls)
        composer.clear()
        self.assertIn("routine", composer.placeholderText())
        self.panel.use_idea_button.click()
        self.assertIn("routine", composer.toPlainText())
        self.assertFalse(provider.calls)
        QTest.keyClick(composer, Qt.Key.Key_Return)
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(composer.toPlainText(), "")
        self.assertIn("follow-up", composer.placeholderText())
        self.assertTrue(self.panel.use_idea_button.isHidden())
        self.panel.new_conversation()
        self.assertIn("routine", composer.placeholderText())
        self.assertFalse(self.panel.use_idea_button.isHidden())

    def test_onboarding_stack_receipt_navigation_and_closing_latch(self):
        # Onboarding view is active when off
        self.assertIs(self.panel.pages.currentWidget(), self.panel.onboarding_page)
        self.panel.set_provider(ScriptedProvider([text_reply("Let's build them!")]))
        self.assertIs(self.panel.pages.currentWidget(), self.panel.chat_page)
        self.panel.send("Help me design a new NPC.")

        # Life receipt routes to open_life_editor exact tab
        self.panel._anchor_clicked(QUrl("life:spouse_dialogue"))
        self.assertEqual(self.window.navigation.currentRow(), SECTION_INDEX["dialogue"])
        self.assertEqual(self.window.dialogue_tabs.currentIndex(), 2)
        self.panel._anchor_clicked(QUrl("life:routines"))
        self.assertEqual(self.window.navigation.currentRow(), SECTION_INDEX["schedule"])
        self.assertEqual(self.window.routine.mode(), "daily")

        # Heart event receipt selects the target heart milestone
        self.panel._anchor_clicked(QUrl("story:8"))
        self.assertEqual(self.window.navigation.currentRow(), SECTION_INDEX["story"])
        self.assertEqual(self.window.story.selected_hearts, 8)

        # Enter during an active turn is not silently swallowed
        self.panel.inline = False
        self.panel.set_provider(ScriptedProvider([text_reply("Slow")], on_call=lambda p: time.sleep(0.3)))
        self.panel.send("go")
        event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
        self.assertFalse(self.panel.eventFilter(self.panel.input, event))
        # _closing resets after finish_then completes
        called = []
        self.assertTrue(self.panel.finish_then(lambda: called.append(True)))
        self._drain()
        self.assertEqual(called, [True])
        self.assertFalse(self.panel._closing)

    def test_refresh_from_settings_retires_running_turn(self):
        self.panel.inline = False
        provider = ScriptedProvider([tool_reply(ToolCall("1", "set_identity", {**NULL_IDENTITY, "name": "Stale"}), text="Late."),
                                     text_reply("never")],
                                    on_call=lambda p: time.sleep(0.4) if len(p.calls) == 1 else None)
        self.panel.set_provider(provider)
        self.panel.send("go")
        deadline = time.monotonic() + 5
        while not provider.calls and time.monotonic() < deadline:
            self.application.processEvents()
            time.sleep(0.01)
        save_designer_config({"designer/provider": "off"})
        self.panel.refresh_from_settings()
        self._drain()
        self.assertEqual(self.window.document["character"]["name"], "New character")
        self.assertIsNone(self.panel.session)
        self.assertIs(self.panel.pages.currentWidget(), self.panel.onboarding_page)

    def test_mid_stream_provider_switch_preserves_notice_and_retired_turn_never_clobbers_newer(self):
        self.panel.inline = False
        provider1 = ScriptedProvider(
            [text_reply("Streaming words here.")],
            label="first-model",
            stream=True,
            on_fragment=lambda p, frag: time.sleep(0.15) if frag == "words " else None,
        )
        provider2 = ScriptedProvider([text_reply("Second answer.")], label="second-model")
        self.panel.set_provider(provider1)
        self.panel.send("go")
        deadline = time.monotonic() + 5
        while self.panel._preview is None and time.monotonic() < deadline:
            self.application.processEvents()
            time.sleep(0.01)
        self.assertIsNotNone(self.panel._preview)
        self.panel.set_provider(provider2)
        self.assertIsNone(self.panel._preview)
        self._drain()
        self.assertIn("Now chatting with second-model", self.panel.transcript.toPlainText())
        self.assertEqual(self.panel.entries[-1], ("notice", "Now chatting with second-model"))

        # A stale retired turn finishing never clears a newer turn or its preview
        fake_stale = SimpleNamespace(retired=True, deleteLater=lambda: None)
        fake_current = SimpleNamespace(retired=False, deleteLater=lambda: None)
        self.panel.turn = fake_current
        self.panel._preview_grow("Active reply")
        self.panel._finished(fake_stale)
        self.assertIs(self.panel.turn, fake_current)
        self.assertIsNotNone(self.panel._preview)
        self.panel._preview_settle(keep=False)
        self.panel.turn = None

    def test_bare_think_close_never_leaks_on_tool_start_finished_or_stream_reset(self):
        class BareThinkToolProvider:
            label = "local-think"

            def complete(self, *, system, tools, turns, on_text=None):
                if len(turns) == 1:
                    on_text("Leaked reasoning before tool")
                    return Reply([ToolCall("c1", "read_character", {})], "tool_use")
                on_text("Leaked second reasoning")
                on_text(STREAM_RESET)
                on_text("Clean reply")
                return text_reply("Clean reply")

            def check(self):
                return "ok"

        self.panel.set_provider(BareThinkToolProvider())
        self.panel.send("check character")
        plain = self.panel.transcript.toPlainText()
        self.assertNotIn("Leaked reasoning", plain)
        self.assertNotIn("Leaked second reasoning", plain)
        self.assertIn("Clean reply", plain)

        # Unsettled preview on _finished is dropped (keep=False)
        self.panel._preview_grow("Orphan reasoning")
        self.panel._finished()
        self.assertNotIn("Orphan reasoning", self.panel.transcript.toPlainText())
        self.assertFalse(any("Orphan reasoning" in text for _, text in self.panel.entries))

    def test_dock_width_badge_eliding_tooltip_and_inline_thinking_switcher(self):
        self.assertEqual(self.panel.minimumWidth(), 304)
        self.assertGreaterEqual(self.panel.sizeHint().width(), 344)

        google = GoogleProvider(model="gemini-4-neon", api_key="AIza-test-key", thinking_level="XHIGH")
        self.panel.set_provider(google)
        self.assertFalse(self.panel.thinking_bar.isHidden())
        self.assertEqual(
            [self.panel.thinking_combo.itemText(i) for i in range(self.panel.thinking_combo.count())],
            ["Auto", "XHigh", "High", "Medium", "Low"],
        )
        self.assertEqual(self.panel.thinking_combo.currentData(), "XHIGH")
        self.assertIn("gemini-4-neon", self.panel.provider_badge.toolTip())
        self.assertIn("XHigh", self.panel.provider_badge.toolTip())

        # Seed existing chat history and switch thinking depth in place without losing session or turns
        original_session = self.panel.session
        original_session.turns.append(SimpleNamespace(role="user", content=[]))
        low_idx = self.panel.thinking_combo.findData("LOW")
        self.panel.thinking_combo.setCurrentIndex(low_idx)
        self.assertIs(self.panel.session, original_session)
        self.assertEqual(len(self.panel.session.turns), 1)
        self.assertEqual(google.thinking_level, "LOW")
        self.assertEqual(self.panel.provider_badge.text(), "gemini-4-neon (Low)")
        self.assertEqual(load_designer_config().google_thinking_level, "LOW")
        self.assertEqual(self.panel.status.text(), "gemini-4-neon (Low)")

        # Non-Google provider hides thinking switcher and long model name elides cleanly with full tooltip
        long_name = "mlx-community/Qwen2.5-32B-Instruct-4bit-DWQ-super-long-model-name"
        self.panel.set_provider(ScriptedProvider([text_reply("hi")], label=long_name))
        self.assertTrue(self.panel.thinking_bar.isHidden())
        self.panel.provider_badge.resize(110, 24)
        self.application.processEvents()
        self.assertEqual(self.panel.provider_badge.text(), long_name)
        self.assertEqual(self.panel.provider_badge.toolTip(), long_name)
        self.assertTrue(self.panel.provider_badge.displayed_text().endswith("…"))

    def test_discovered_efforts_switch_in_place_in_chat_and_survive_restart(self):
        for name in ("openai", "openrouter", "anthropic", "local"):
            with self.subTest(provider=name):
                save_designer_config({
                    "designer/provider": name, f"designer/{name}_model": "test-model",
                    f"designer/{name}_api_key": "key", f"designer/{name}_thinking_options": "AUTO,LOW,FUTURE",
                })
                self.panel.refresh_from_settings()
                session = self.panel.session
                self.assertFalse(self.panel.thinking_bar.isHidden())
                self.assertTrue(self.panel.thinking_combo.isEnabled())
                self.assertEqual(self.panel.thinking_combo.currentData(), "AUTO")
                self.panel.thinking_combo.setCurrentIndex(2)
                self.assertIs(self.panel.session, session)
                self.assertEqual(session.provider.thinking_level, "FUTURE")
                self.assertEqual(self.panel.provider_badge.text(), "test-model (Future)")
                self.assertEqual(load_designer_config().google_thinking_level, "XHIGH")
                self.panel.refresh_from_settings()
                self.assertIs(self.panel.session, session)
                self.assertEqual(self.panel.thinking_combo.currentData(), "FUTURE")
                self.assertEqual(self.panel.session.provider.thinking_level, "FUTURE")
                self.assertTrue(self.panel.status.isHidden())

    def test_thinking_elapsed_timer_ticks_and_stops_cleanly(self):
        provider = ScriptedProvider([text_reply("Done.")], label="gemini-4-neon (XHigh)")
        provider.supports_thinking_events = True
        provider.thinking_level = "XHIGH"
        self.panel.set_provider(provider)
        self.panel._event("thinking", "")
        self.assertTrue(self.panel._thinking_timer.isActive())
        self.assertEqual(self.panel.status.text(), "Thinking deeply (XHigh)…")
        self.panel._on_thinking_tick()
        self.assertEqual(self.panel.status.text(), "Thinking deeply (XHigh) · 1s…")
        self.panel._on_thinking_tick()
        self.assertEqual(self.panel.status.text(), "Thinking deeply (XHigh) · 2s…")

        self.panel._event("assistant_delta", "Hi")
        self.assertFalse(self.panel._thinking_timer.isActive())
        self.assertEqual(self.panel.status.text(), "Writing…")

        self.panel._event("thinking", "")
        self.assertTrue(self.panel._thinking_timer.isActive())
        self.panel._event("tool_start", "set_gifts")
        self.assertFalse(self.panel._thinking_timer.isActive())
        self.assertEqual(self.panel.status.text(), "Updating Gifts…")

        self.panel._finished()
        self.assertFalse(self.panel._thinking_timer.isActive())
        self.assertEqual(self.panel.status.text(), "gemini-4-neon (XHigh)")

    def test_render_markdown_supports_bold_italic_headings_hr_blockquotes_and_lists(self):
        sample = (
            "# Title\n"
            "## Section\n"
            "### Sub\n"
            "#### Note\n"
            "This is ***bold italic*** and **bold** and *italic* and `***raw***`.\n"
            "---\n"
            "> Warm parchment quote\n"
            "> Second quoted line\n"
            "- First bullet\n"
            "1. Numbered step\n"
            "```\ncode line\n```"
        )
        rendered = render_markdown(sample)
        self.assertIn("<b><i>bold italic</i></b>", rendered)
        self.assertNotIn("<b><i>bold italic</b></i>", rendered)
        self.assertIn("<b>bold</b>", rendered)
        self.assertIn("<i>italic</i>", rendered)
        self.assertIn("***raw***", rendered)
        self.assertIn("font-size:16px", rendered)
        self.assertIn("font-size:15px", rendered)
        self.assertIn("font-size:14px", rendered)
        self.assertIn("font-size:13px", rendered)
        self.assertIn("<hr ", rendered)
        self.assertIn("Warm parchment quote<br>Second quoted line", rendered)
        self.assertIn("&bull;&nbsp;First bullet", rendered)
        self.assertIn("<b>1.</b>&nbsp;Numbered step", rendered)
        self.assertIn("code&nbsp;line", rendered)

    def test_error_card_retry_settings_links_and_prompt_restore(self):
        provider = ScriptedProvider([ProviderError("auth", "Bad API key"), text_reply("Recovered!")])
        self.panel.set_provider(provider)
        self.panel.send("Write her intro")
        self.assertEqual(self.panel.entries[-1], ("error", "Bad API key"))
        html_out = self.panel.transcript.toHtml()
        self.assertIn("action:retry", html_out)
        self.assertIn("action:settings", html_out)
        # Immediate first-call auth error restores prompt into empty composer
        self.assertEqual(self.panel.input.toPlainText(), "Write her intro")

        # Clicking Settings opens setup dialog
        with patch.object(self.panel, "open_setup") as open_setup:
            self.panel._anchor_clicked(QUrl("action:settings"))
            open_setup.assert_called_once()

        # Clicking Retry resends the last prompt cleanly
        self.panel._anchor_clicked(QUrl("action:retry"))
        self.assertEqual(self.panel.entries[-1], ("assistant", "Recovered!"))
        self.assertEqual(self.panel.input.toPlainText(), "")

        # Mid-stream error does not overwrite composer
        def drop_mid(prov, frag):
            if frag == "world":
                raise ProviderError("offline", "Dropped")

        self.panel.set_provider(ScriptedProvider([text_reply("Hello world")], stream=True, on_fragment=drop_mid))
        self.panel.send("Try streaming")
        self.assertEqual(self.panel.input.toPlainText(), "")

    def test_smart_auto_scroll_respects_user_scroll_and_forces_on_send(self):
        self.window.resize(1100, 560)
        self.window.show()
        self.panel.show()
        self.panel.set_provider(ScriptedProvider([text_reply("Ok")]))
        for i in range(30):
            self.panel._append("assistant", f"Line {i} of conversation history to create a long scrollbar.")
        self.application.processEvents()
        bar = self.panel.transcript.verticalScrollBar()
        self.assertGreater(bar.maximum(), 80)

        # User scrolled up: streaming deltas and _scroll_to_bottom(force=False) do not yank to bottom
        bar.setValue(0)
        self.panel._preview_grow("New streamed line\nwith more text")
        self.application.processEvents()
        self.assertEqual(bar.value(), 0)
        self.panel._scroll_to_bottom(force=False)
        self.assertEqual(bar.value(), 0)

        # Within 48px of bottom: _scroll_to_bottom(force=False) jumps to bottom
        bar.setValue(max(0, bar.maximum() - 20))
        self.panel._scroll_to_bottom(force=False)
        self.assertEqual(bar.value(), bar.maximum())

        # Sending a new user message always forces scroll to bottom
        bar.setValue(0)
        self.panel.send("Back to bottom")
        self.application.processEvents()
        self.assertEqual(bar.value(), bar.maximum())

    def test_escape_in_composer_stops_running_turn(self):
        self.panel.inline = False
        provider = ScriptedProvider([text_reply("Slow")], on_call=lambda p: time.sleep(0.35))
        self.panel.set_provider(provider)
        esc = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        # Idle: Escape is not consumed
        self.assertFalse(self.panel.eventFilter(self.panel.input, esc))
        self.panel.send("go")
        self.assertTrue(self.panel.eventFilter(self.panel.input, esc))
        self.assertEqual(self.panel.status.text(), "Stopping…")
        self._drain()
        self.assertEqual(self.panel.status.text(), "test-model")

    def test_story_receipt_anchor_routes_to_focus_receipt_and_beat_highlight(self):
        ev = self.window.story.events()[2]  # 6-heart preloaded event
        beat_id = ev.scenes[0].beats[0].id
        self.panel._anchor_clicked(QUrl(f"story:6:{ev.id}:{beat_id}"))
        self.assertEqual(self.window.navigation.currentRow(), SECTION_INDEX["story"])
        self.assertEqual(self.window.story.current_event().id, ev.id)
        self.assertEqual(self.window.story.selected_hearts, 6)
        self.assertEqual(self.window.story.beat_strip._highlighted_beat_id, beat_id)

        with patch.object(self.window.story, "focus_receipt", return_value=False) as focus_rcpt, \
             patch.object(self.window.story, "open_event", return_value=False) as open_ev, \
             patch.object(self.window.story, "select_heart") as select_heart:
            self.panel._anchor_clicked(QUrl("story:6:missing-id"))
            focus_rcpt.assert_called_once_with("story:6:missing-id")
            open_ev.assert_called_once_with("missing-id")
            select_heart.assert_called_once_with(6)

    def test_window_document_port_workspace_context_paths_and_retire_guards(self):
        port = WindowDocumentPort(self.window)
        self.window.open_section("story")
        ev = self.window.story.events()[0]
        self.window.story.open_event(ev.id)
        self.window.story.set_current_step(2)

        ctx = port.workspace_context()
        self.assertIsInstance(ctx, WorkspaceContext)
        self.assertEqual(ctx.section, "story")
        self.assertEqual(ctx.event_id, ev.id)
        self.assertEqual(ctx.current_step, 3)

        paths = port.tool_context_paths()
        self.assertEqual(paths, (self.window.project_file, self.window._connected_game_root()))

        # Threaded turn reads workspace_context safely on the GUI thread and injects <active workspace>
        self.panel.inline = False
        provider = ScriptedProvider([text_reply("Saw Step 3.")])
        self.panel.set_provider(provider)
        self.panel.send("Check my scene")
        self._drain()
        self.assertEqual(len(provider.calls), 1)
        sent_context = provider.calls[0][2][0].content[0].text
        self.assertIn("<active workspace>", sent_context)
        self.assertIn(f"id: {ev.id}", sent_context)
        self.assertIn("Step: 3", sent_context)

        # Retired port rejects both workspace_context and tool_context_paths
        port.retire()
        with self.assertRaises(PortClosed):
            port.workspace_context()
        with self.assertRaises(PortClosed):
            port.tool_context_paths()
        ctx_holder = {}
        port._do_workspace_context(ctx_holder)
        self.assertTrue(ctx_holder.get("closed"))
        path_holder = {}
        port._do_tool_context_paths(path_holder)
        self.assertTrue(path_holder.get("closed"))

    def test_tool_activity_labels_cover_all_seven_heart_event_tools(self):
        expected = {
            "inspect_heart_event": "Inspecting Heart event…",
            "inspect_scene_map": "Checking map walkability…",
            "manage_heart_event": "Updating Heart event…",
            "edit_event_stage": "Staging Heart event scene…",
            "edit_event_script": "Editing Heart event script…",
            "direct_event_beat": "Directing Heart event action…",
            "manage_event_asset": "Updating Event assets…",
        }
        self.panel.set_provider(ScriptedProvider([text_reply("Ok")]))
        for tool_name, label_text in expected.items():
            self.assertEqual(TOOL_ACTIVITY.get(tool_name), label_text)
            self.panel._event("tool_start", tool_name)
            self.assertEqual(self.panel.status.text(), label_text)

    def test_step_aware_collapsible_quick_prompt_chips_update_and_persist_after_first_message(self):
        provider = ScriptedProvider([text_reply("First reply."), text_reply("Shift reply.")])
        self.panel.set_provider(provider)
        self.window.identity.fields["name"].setText("Mira")
        self.window.open_section("story")
        ev = self.window.story.events()[0]

        # Gallery mode chips (pure + UI)
        gallery_header, gallery_chips = contextual_prompt_chips(
            WorkspaceContext(section="story", view_mode="gallery", milestone_hearts=4),
            "Mira",
        )
        self.assertIn("4-heart", gallery_header)
        self.assertEqual(
            [lbl for lbl, _ in gallery_chips],
            ["Design a 4-heart event", "Brainstorm 3 ideas", "Plan a 2–10 heart arc"],
        )

        # Open event and walk Steps 1 -> 5 checking live chip strip updates (escaped && prevents Qt mnemonics!)
        self.window.story.open_event(ev.id)
        self.window.story.set_current_step(0)
        self.assertFalse(self.panel.chip_strip.isHidden())
        self.assertEqual(self.panel.chip_toggle.text(), "Ideas · Step 1 ▾")
        self.assertEqual(
            [btn.text() for btn in self.panel._chip_buttons],
            ["Draft from story notes", "Tune triggers && weather", "Add a private cutscene set"],
        )
        self.assertEqual(
            [btn.accessibleName() for btn in self.panel._chip_buttons],
            ["Draft from story notes", "Tune triggers & weather", "Add a private cutscene set"],
        )

        self.window.story.set_current_step(1)
        self.assertEqual(self.panel.chip_toggle.text(), "Ideas · Step 2 ▾")
        self.assertEqual(
            [btn.text() for btn in self.panel._chip_buttons],
            ["Stage cast on walkable tiles", "Set music && lighting mood", "Propose an event outfit"],
        )

        # Step 3 short (0-1 beats) vs long (>=2 beats)
        _, s3_short = contextual_prompt_chips(
            WorkspaceContext(section="story", view_mode="studio", event_id=ev.id, current_step=3),
            "Mira",
            beat_count=1,
        )
        self.assertEqual(
            [lbl for lbl, _ in s3_short],
            ["Draft full dialogue & choice", "Add a 3-option quick reply"],
        )
        _, s3_long = contextual_prompt_chips(
            WorkspaceContext(section="story", view_mode="studio", event_id=ev.id, current_step=3),
            "Mira",
            beat_count=4,
        )
        self.assertEqual(
            [lbl for lbl, _ in s3_long],
            ["Polish selected line", "Add a branching choice here", "Split into a new scene here"],
        )

        self.window.story.set_current_step(3)
        self.assertEqual(self.panel.chip_toggle.text(), "Ideas · Step 4 ▾")
        self.assertEqual(
            [btn.text() for btn in self.panel._chip_buttons],
            ["Choreograph walks && emotes", "Create custom animation clip", "Add camera pan", "Add kiss moment"],
        )

        # Step 5 readiness chip shows exact issue count when readiness_count > 0
        _, s5_issues = contextual_prompt_chips(
            WorkspaceContext(section="story", view_mode="studio", event_id=ev.id, current_step=5, readiness_count=2),
            "Mira",
        )
        self.assertEqual(s5_issues[0][0], "Fix 2 readiness issues")
        _, s5_clean = contextual_prompt_chips(
            WorkspaceContext(section="story", view_mode="studio", event_id=ev.id, current_step=5, readiness_count=0),
            "Mira",
        )
        self.assertEqual(s5_clean[0][0], "Write ending & rewards")

        # Chips persist AFTER message #1 (unlike use_idea_button) when composer is empty and idle
        self.panel.send("First turn message")
        self.assertTrue(self.panel.use_idea_button.isHidden())
        self.assertFalse(self.panel.chip_strip.isHidden())

        # Clicking a chip pre-fills composer (hiding strip while typing) without sending
        self.panel._chip_buttons[0].click()
        self.assertTrue(self.panel.input.toPlainText().strip())
        self.assertEqual(len(provider.calls), 1)
        self.assertTrue(self.panel.chip_strip.isHidden())

        # Clearing composer restores chip strip; collapse toggle hides/shows scroll row
        self.panel.input.clear()
        self.assertFalse(self.panel.chip_strip.isHidden())
        self.panel.chip_toggle.click()
        self.assertTrue(self.panel.chip_scroll.isHidden())
        self.assertTrue(self.panel.chip_toggle.text().endswith("▸"))
        self.panel.chip_toggle.click()
        self.assertFalse(self.panel.chip_scroll.isHidden())
        self.assertTrue(self.panel.chip_toggle.text().endswith("▾"))

        # Shift+Click sends immediately
        with patch.object(QApplication, "keyboardModifiers", return_value=Qt.KeyboardModifier.ShiftModifier):
            self.panel._chip_buttons[0].click()
        self.assertEqual(len(provider.calls), 2)

    def test_quick_prompt_chips_escape_ampersands_wrap_without_scrollbars_at_340px(self):
        import re
        from PySide6.QtWidgets import QPushButton, QScrollBar

        self.panel.set_provider(ScriptedProvider([]))
        self.window.identity.fields["name"].setText("Maren")
        self.window.resize(1280, 860)
        self.window.show()
        self.window.open_designer()
        self.window.open_section("story")
        ev = self.window.story.events()[0]
        self.window.story.open_event(ev.id)
        self.application.processEvents()

        # Verify across all 5 steps at ~340px dock width: 0 unescaped '&', 0 scrollbars, 0 ghost pills, 0 clipping/overlap
        for step_idx in range(5):
            self.window.story.set_current_step(step_idx)
            self.application.processEvents()
            self.assertFalse(self.panel.chip_strip.isHidden())
            self.assertEqual(self.panel.chip_strip.findChildren(QScrollBar), [])
            btns = self.panel._chip_buttons
            self.assertGreaterEqual(len(btns), 2)
            self.assertEqual(len(self.panel.chip_container.findChildren(QPushButton)), len(btns))
            wrap_rect = self.panel.chip_container.rect()
            for i, btn in enumerate(btns):
                self.assertIsNone(
                    re.search(r"(?<!&)&(?!&)", btn.text()),
                    f"Unescaped ampersand mnemonic on Step {step_idx + 1} chip: {btn.text()!r}",
                )
                geom = btn.geometry()
                self.assertGreaterEqual(geom.height(), 22)
                self.assertLessEqual(geom.right(), wrap_rect.right() + 2)
                self.assertLessEqual(geom.bottom(), wrap_rect.bottom() + 2)
                for other in btns[i + 1:]:
                    self.assertFalse(
                        geom.intersects(other.geometry()),
                        f"Overlapping chips on Step {step_idx + 1}: {btn.text()!r} vs {other.text()!r}",
                    )

    def test_rich_receipt_html_and_canonical_story_anchor_dispatch(self):
        # Event edit receipt shows Step N · View ->
        ev_receipt = {
            "section": "story",
            "title": "Updated Heart events",
            "detail": "Added 3 dialogue beats",
            "step": 3,
            "anchor": "story:event:ev-pier:step:3:scene:0:beat:b1",
        }
        ev_html = _receipt_html(ev_receipt)
        self.assertIn("Step 3 · View →", ev_html)
        self.assertIn("story:event:ev-pier:step:3:scene:0:beat:b1", ev_html)

        # Placeholder cutscene_map -> Build set + View
        map_html = _receipt_html({
            "section": "story",
            "title": "Updated Event assets",
            "detail": "Created placeholder cutscene_map · Starlit Cliff",
            "asset_kind": "cutscene_map",
            "asset_id": "map_cliff",
            "placeholder": True,
            "can_generate_art": False,
            "anchor": "story:asset:cutscene_map:map_cliff",
        }, artwork_on=True)
        self.assertIn("story:asset-fix:cutscene_map:map_cliff", map_html)
        self.assertIn("Build set", map_html)
        self.assertIn("story:asset:cutscene_map:map_cliff", map_html)
        self.assertNotIn("Generate with AI", map_html)

        # Placeholder clip -> Paint frames + View
        clip_html = _receipt_html({
            "section": "story",
            "title": "Updated Event assets",
            "detail": "Created placeholder clip · Acoustic Guitar",
            "asset_kind": "clip",
            "asset_id": "clip_guitar",
            "placeholder": True,
            "can_generate_art": False,
            "anchor": "story:asset:clip:clip_guitar",
        }, artwork_on=True)
        self.assertIn("story:asset-fix:clip:clip_guitar", clip_html)
        self.assertIn("Paint frames", clip_html)
        self.assertNotIn("Generate with AI", clip_html)

        # Placeholder outfit -> Paint + Generate with AI (ONLY when artwork_on=True) + View
        outfit_receipt = {
            "section": "story",
            "title": "Updated Event assets",
            "detail": "Created placeholder outfit · Concert Coat",
            "asset_kind": "outfit",
            "asset_id": "outfit_coat",
            "placeholder": True,
            "can_generate_art": True,
            "anchor": "story:asset:outfit:outfit_coat",
        }
        outfit_with_ai = _receipt_html(outfit_receipt, artwork_on=True)
        self.assertIn("story:asset-fix:outfit:outfit_coat", outfit_with_ai)
        self.assertIn("story:asset-gen:outfit:outfit_coat", outfit_with_ai)
        self.assertIn("Generate with AI", outfit_with_ai)
        self.assertIn("story:asset:outfit:outfit_coat", outfit_with_ai)

        outfit_no_ai = _receipt_html(outfit_receipt, artwork_on=False)
        self.assertIn("story:asset-fix:outfit:outfit_coat", outfit_no_ai)
        self.assertNotIn("story:asset-gen:", outfit_no_ai)
        self.assertNotIn("Generate with AI", outfit_no_ai)

        # Ready asset -> View -> only
        ready_html = _receipt_html({
            "section": "story",
            "title": "Updated Event assets",
            "detail": "Created ready clip · Harp Solo",
            "asset_kind": "clip",
            "asset_id": "clip_harp",
            "placeholder": False,
            "can_generate_art": False,
            "anchor": "story:asset:clip:clip_harp",
        }, artwork_on=True)
        self.assertIn("View →", ready_html)
        self.assertNotIn("Paint frames", ready_html)

        # Clicking story:asset-gen:... with artwork enabled pre-fills designer composer
        doc = new_project()
        doc["character"]["name"] = "Mira"
        doc["event_assets"] = serialize_event_assets(EventAssetPack(
            outfits=(EventOutfit(id="outfit_coat", name="Concert Coat", suffix="coat", placeholder=True,
                                 placeholder_description="Dark velvet coat with brass buttons"),),
        ))
        self.window.load_document(doc)
        self.panel.set_provider(scripted_images())
        self.panel._anchor_clicked(QUrl("story:asset-gen:outfit:outfit_coat"))
        self.assertEqual(self.window.navigation.currentRow(), SECTION_INDEX["story"])
        self.assertIn("event_outfit_sprite", self.panel.input.toPlainText())
        self.assertIn("outfit_coat", self.panel.input.toPlainText())
        self.assertIn("Dark velvet coat", self.panel.input.toPlainText())

        # Clicking story:asset-gen:... with artwork OFF falls back to story:asset-fix:...
        self.panel.input.clear()
        self.panel.set_provider(ScriptedProvider([]))
        with patch.object(self.window.story, "focus_receipt", return_value=True) as focus_mock:
            self.panel._anchor_clicked(QUrl("story:asset-gen:outfit:outfit_coat"))
            focus_mock.assert_called_once_with("story:asset-fix:outfit:outfit_coat")

    def test_story_artwork_enabled_syncs_when_provider_or_image_model_changes(self):
        self.assertFalse(self.window.story._artwork_enabled)
        provider = scripted_images()
        self.panel.set_provider(provider)
        self.assertTrue(self.window.story._artwork_enabled)
        if hasattr(self.window.gifts, "custom_items"):
            self.assertTrue(self.window.gifts.custom_items.is_artwork_enabled())
        self.panel._image_settings_changed("", "AUTO")
        self.assertFalse(self.window.story._artwork_enabled)
        if hasattr(self.window.gifts, "custom_items"):
            self.assertFalse(self.window.gifts.custom_items.is_artwork_enabled())
        self.panel._image_settings_changed("gemini-nano-banana-3", "AUTO")
        self.assertTrue(self.window.story._artwork_enabled)
        self.panel.set_provider(ScriptedProvider([]))
        self.assertFalse(self.window.story._artwork_enabled)

    def test_new_tool_activity_labels_all_section_chips_and_custom_item_receipts(self):
        import re

        self.panel.set_provider(ScriptedProvider([text_reply("Ok")]))
        expected_new_tools = {
            "manage_movies_and_social": "Updating Movies & Social Circle…",
            "manage_festivals": "Updating Festivals & Special Days…",
            "manage_mail_and_quests": "Updating Letters & Quests…",
            "manage_custom_items": "Updating Signature Items…",
            "audit_character_voice": "Checking character voice…",
        }
        for tool_name, expected_label in expected_new_tools.items():
            self.assertEqual(TOOL_ACTIVITY.get(tool_name), expected_label)
            self.panel._event("tool_start", tool_name)
            self.assertEqual(self.panel.status.text(), expected_label)

        # Verify contextual_prompt_chips across all 10 sections & subtabs
        cases = [
            WorkspaceContext(section="overview"),
            WorkspaceContext(section="identity", subtab="profile"),
            WorkspaceContext(section="identity", subtab="social"),
            WorkspaceContext(section="dialogue", subtab="everyday"),
            WorkspaceContext(section="dialogue", subtab="reactions"),
            WorkspaceContext(section="dialogue", subtab="marriage"),
            WorkspaceContext(section="dialogue", subtab="gift_reactions"),
            WorkspaceContext(section="dialogue", subtab="movies"),
            WorkspaceContext(section="schedule", subtab="daily"),
            WorkspaceContext(section="schedule", subtab="festivals"),
            WorkspaceContext(section="schedule", subtab="special"),
            WorkspaceContext(section="gifts", subtab="tastes"),
            WorkspaceContext(section="gifts", subtab="custom_items"),
            WorkspaceContext(section="letters", subtab="mail"),
            WorkspaceContext(section="letters", subtab="quests"),
            WorkspaceContext(section="artwork", subtab="winter"),
            WorkspaceContext(section="home", subtab="home"),
            WorkspaceContext(section="export", subtab="check"),
            WorkspaceContext(section="export", subtab="playtest", smapi_error_count=2),
        ]
        for ctx in cases:
            header, chips = contextual_prompt_chips(ctx, "Maren", artwork_on=False)
            self.assertTrue(header.startswith("Ideas"), f"{ctx.section}/{ctx.subtab}")
            self.assertGreaterEqual(len(chips), 2, f"{ctx.section}/{ctx.subtab}")

        # Verify button ampersands are escaped across sections inside live DesignerPanel
        self.window.identity.fields["name"].setText("Maren")
        for sec in ("overview", "identity", "dialogue", "schedule", "gifts", "letters", "artwork", "home", "export"):
            self.window.open_section(sec)
            self.panel.refresh_workspace_context()
            self.assertTrue(self.panel._chip_buttons, f"No chips rendered on {sec}")
            for btn in self.panel._chip_buttons:
                self.assertIsNone(
                    re.search(r"(?<!&)&(?!&)", btn.text()),
                    f"Unescaped & in chip on {sec}: {btn.text()!r}",
                )

        # Custom item placeholder receipt renders Paint 16×16 + Generate with AI (only if artwork_on) + View
        item_receipt = {
            "section": "gifts",
            "title": "Updated Signature items",
            "detail": "1 signature item",
            "item_id": "item_tea",
            "item_slug": "silverleaf_tea",
            "item_name": "Silverleaf Tea",
            "placeholder": True,
            "can_generate_art": True,
            "anchor": "item:silverleaf_tea",
        }
        html_ai = _receipt_html(item_receipt, artwork_on=True)
        self.assertIn("item:silverleaf_tea:paint", html_ai)
        self.assertIn("Paint 16×16", html_ai)
        self.assertIn("item:silverleaf_tea:gen", html_ai)
        self.assertIn("Generate with AI", html_ai)
        self.assertIn("item:silverleaf_tea", html_ai)

        html_no_ai = _receipt_html(item_receipt, artwork_on=False)
        self.assertIn("item:silverleaf_tea:paint", html_no_ai)
        self.assertNotIn("item:silverleaf_tea:gen", html_no_ai)
        self.assertNotIn("Generate with AI", html_no_ai)

        # Ready item renders View → only
        ready_item_html = _receipt_html({**item_receipt, "placeholder": False}, artwork_on=True)
        self.assertIn("View →", ready_item_html)
        self.assertNotIn("Paint 16×16", ready_item_html)

        # Clicking canonical 12-scheme anchor URIs dispatches to MainWindow.open_studio_anchor
        for uri in (
            "routine:daily",
            "festival:spring24",
            "dialogue:marriage",
            "movie:concessions",
            "gifts:taste:love",
            "item:silverleaf_tea",
            "mail:welcome_note",
            "quest:delivery_1",
            "social",
            "artwork:winter:portrait",
            "home:spouse",
        ):
            with patch.object(self.window, "open_studio_anchor", return_value=True) as spy:
                self.panel._anchor_clicked(QUrl(uri))
                spy.assert_called_once_with(uri)


class IntegrationTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        apply_theme(cls.application)

    def setUp(self):
        self._lib_tmp = tempfile.TemporaryDirectory(prefix="meetcute-panel-int-")
        self.addCleanup(self._lib_tmp.cleanup)
        settings = QSettings(str(Path(self._lib_tmp.name) / "settings.ini"), QSettings.Format.IniFormat)
        settings_patch = patch("meetcute.game_import.game_import_settings", return_value=settings)
        settings_patch.start()
        self.addCleanup(settings_patch.stop)
        env_patch = patch.dict(os.environ, {
            "MEETCUTE_LIBRARY": str(Path(self._lib_tmp.name) / "library"),
            "MEETCUTE_PROJECTS": str(Path(self._lib_tmp.name) / "projects"),
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)
        save_designer_config({"designer/provider": "off"})

    def tearDown(self):


        settings = game_import_settings()
        settings.remove(PANEL_VISIBLE_KEY)
        settings.sync()

    def test_menu_overview_and_remembered_visibility(self):
        window = MainWindow()
        self.assertEqual(window.designer_action.text(), "&AI designer")
        self.assertTrue(window.designer_action.isCheckable())
        self.assertEqual(window.designer_setup_action.text(), "Set up AI designer…")
        self.assertEqual(window.overview.designer_button.text(), "Design with AI")
        window.overview.designer_button.click()
        self.assertFalse(window.designer.isHidden())
        window.close()
        window.deleteLater()
        QApplication.instance().processEvents()
        reopened = MainWindow()
        self.assertFalse(reopened.designer.isHidden())
        reopened.close()
        reopened.deleteLater()
        QApplication.instance().processEvents()


if __name__ == "__main__":
    unittest.main()
