"""Headless coverage for the AI designer's setup dialog, dock panel and window wiring."""
import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, Qt, QUrl
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QDialog, QGridLayout, QLabel, QLineEdit

from meetcute.app import MainWindow, SECTION_INDEX
from meetcute.designer_config import PANEL_VISIBLE_KEY, load_designer_config, save_designer_config
from meetcute.designer_panel import WindowDocumentPort, render_markdown
from meetcute.game_import import game_import_settings
from meetcute import designer_setup
from meetcute.designer_setup import DesignerSetupDialog
from meetcute_core.projects import new_project
from meetcute.skin import set_easy_read
from meetcute.theme import apply_theme
from meetcute_designer.config import DesignerConfig
from meetcute_designer.google_provider import GoogleProvider
from meetcute_designer.providers import STREAM_RESET, ProviderError, Reply, ToolCall
from meetcute_designer.session import PortClosed
from tests.designer_support import NULL_IDENTITY, ScriptedProvider, text_reply, tool_reply
from tests.qt_support import QtTestCase


class SetupDialogTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def test_values_follow_fields_and_url_rules(self):
        dialog = DesignerSetupDialog(None, DesignerConfig.from_mapping({}), inline=True)
        dialog.provider_buttons["local"].setChecked(True)
        dialog.local_model.setText("qwen")
        dialog.local_url.setText("http://192.168.1.5:11434/v1/")
        self.assertEqual(dialog.values()["designer/provider"], "local")
        self.assertEqual(dialog.values()["designer/local_base_url"], "http://192.168.1.5:11434/v1")
        self.assertFalse(dialog.url_notice.isHidden())
        self.assertIn("isn't encrypted", dialog.url_notice.text())
        dialog.local_url.setText("ftp://x")
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertEqual(dialog.anthropic_key.echoMode(), QLineEdit.EchoMode.Password)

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

        def slow_check():
            time.sleep(0.4)
            return "ok"

        with patch("meetcute.designer_setup.make_provider", return_value=SimpleNamespace(check=slow_check)):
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
        with patch("meetcute.designer_setup.make_provider", return_value=SimpleNamespace(check=lambda: "Connected · 2 models available")):
            dialog.run_check()
        self.assertEqual(dialog.check_result.text(), "Connected · 2 models available")
        self.assertEqual(dialog.check_result.property("tone"), "success")
        with patch("meetcute.designer_setup.make_provider", side_effect=ProviderError("not_running", "Nothing is answering")):
            dialog.run_check()
        self.assertEqual(dialog.check_result.text(), "Nothing is answering")
        self.assertEqual(dialog.check_result.property("tone"), "error")

    def test_setup_off_hides_notice_and_check_local_blank_model_discovery_and_save_guard(self):
        with patch.dict(os.environ, {}, clear=True):
            dialog = DesignerSetupDialog(None, DesignerConfig.from_mapping({}), inline=True)
            # Google Gemini 4 Neon (XHIGH) is selected by default
            self.assertEqual(dialog.selected_provider(), "google")
            self.assertEqual(dialog.google_model.currentText(), "gemini-4-neon")
            self.assertEqual(dialog.google_thinking.currentData(), "XHIGH")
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

            # Local with blank model refuses Save, but allows Test connection to discover & populate models
            dialog.provider_buttons["local"].setChecked(True)
            self.assertFalse(dialog.notice.isHidden())
            self.assertFalse(dialog.check_row.isHidden())
            self.assertGreater(dialog.sizeHint().height(), off_height)
            dialog.accept()
            self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
            self.assertFalse(dialog.url_notice.isHidden())

            with patch("meetcute.designer_setup.LocalServerProvider.check_details",
                       return_value=("Connected · 2 models available", ["qwen-7b", "llama-8b"])):
                dialog.run_check()
            self.assertEqual(dialog.check_result.property("tone"), "success")
            self.assertEqual(dialog.local_model.text(), "qwen-7b")
            self.assertFalse(dialog.discovered_models.isHidden())
            self.assertEqual([dialog.discovered_models.itemText(i) for i in range(dialog.discovered_models.count())],
                             ["qwen-7b", "llama-8b"])
            dialog.discovered_models.setCurrentIndex(1)
            self.assertEqual(dialog.local_model.text(), "llama-8b")

            # Stale check result from earlier provider is ignored
            stale_gen = dialog._check_generation
            dialog.provider_buttons["anthropic"].setChecked(True)
            dialog._on_check_result(stale_gen, "Stale local result", True, ["qwen-7b"])
            self.assertEqual(dialog.check_result.text(), "")

            # Show/Hide toggle reveals and hides API key
            self.assertEqual(dialog.anthropic_key.echoMode(), QLineEdit.EchoMode.Password)
            dialog.anthropic_key_toggle.click()
            self.assertEqual(dialog.anthropic_key.echoMode(), QLineEdit.EchoMode.Normal)
            dialog.anthropic_key_toggle.click()
            self.assertEqual(dialog.anthropic_key.echoMode(), QLineEdit.EchoMode.Password)

    def test_google_env_var_detection_and_default_accept(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "AIza-env-test"}, clear=True):
            dialog = DesignerSetupDialog(None, DesignerConfig.from_mapping({}), inline=True)
            self.assertEqual(dialog.selected_provider(), "google")
            self.assertIn("GEMINI_API_KEY", dialog.google_env_hint.text())
            self.assertEqual(dialog.google_env_hint.property("tone"), "success")
            self.assertEqual(dialog.values()["designer/google_model"], "gemini-4-neon")
            self.assertEqual(dialog.values()["designer/google_thinking_level"], "XHIGH")
            dialog.accept()
            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_anthropic_env_var_detection(self):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-test-key"}):
            dialog = DesignerSetupDialog(None, DesignerConfig.from_mapping({"designer/provider": "anthropic"}), inline=True)
            self.assertIn("detected", dialog.anthropic_env_hint.text().lower())
            self.assertEqual(dialog.anthropic_env_hint.property("tone"), "success")

    def test_provider_radios_use_2x2_grid_and_page_dict_without_easy_read_overflow(self):
        set_easy_read(True)
        apply_theme(self.application)
        try:
            dialog = DesignerSetupDialog(None, DesignerConfig.from_mapping({}), inline=True)
            dialog.show()
            self.application.processEvents()
            grids = [item.layout() for i in range(dialog.layout().count())
                     if (item := dialog.layout().itemAt(i)) is not None and isinstance(item.layout(), QGridLayout)]
            self.assertTrue(grids, "expected 2x2 QGridLayout for provider radios")
            grid = grids[0]
            self.assertIs(grid.itemAtPosition(0, 0).widget(), dialog.provider_buttons["google"])
            self.assertIs(grid.itemAtPosition(0, 1).widget(), dialog.provider_buttons["anthropic"])
            self.assertIs(grid.itemAtPosition(1, 0).widget(), dialog.provider_buttons["local"])
            self.assertIs(grid.itemAtPosition(1, 1).widget(), dialog.provider_buttons["off"])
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

        def slow_check():
            time.sleep(0.55)
            return "ok"

        with patch("meetcute.designer_setup.make_provider", return_value=SimpleNamespace(check=slow_check)):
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

    def test_starters_onboarding_stack_receipt_navigation_and_closing_latch(self):
        # Onboarding view is active when off
        self.assertIs(self.panel.pages.currentWidget(), self.panel.onboarding_page)
        self.panel.set_provider(ScriptedProvider([text_reply("Let's build them!")]))
        self.assertIs(self.panel.pages.currentWidget(), self.panel.chat_page)
        self.assertFalse(self.panel.starter_bar.isHidden())
        self.panel.starter_buttons[0].click()
        self.assertTrue(self.panel.starter_bar.isHidden())

        # Life receipt routes to open_life_editor exact tab
        self.panel._anchor_clicked(QUrl("life:spouse_dialogue"))
        self.assertEqual(self.window.navigation.currentRow(), SECTION_INDEX["dialogue"])
        self.assertEqual(self.window.dialogue_tabs.currentIndex(), 2)
        self.panel._anchor_clicked(QUrl("life:routines"))
        self.assertEqual(self.window.navigation.currentRow(), SECTION_INDEX["schedule"])
        self.assertEqual(self.window.schedule_tabs.currentIndex(), 1)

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
            ["XHigh", "High", "Medium", "Low"],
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

    def test_story_receipt_anchor_falls_back_to_select_heart_when_open_event_returns_false(self):
        with patch.object(self.window.story, "open_event", return_value=False) as open_ev, \
             patch.object(self.window.story, "select_heart") as select_heart:
            self.panel._anchor_clicked(QUrl("story:6:missing-id"))
            open_ev.assert_called_once_with("missing-id")
            select_heart.assert_called_once_with(6)

        with patch.object(self.window.story, "open_event", return_value=True) as open_ev, \
             patch.object(self.window.story, "select_heart") as select_heart:
            self.panel._anchor_clicked(QUrl("story:6:existing-id"))
            open_ev.assert_called_once_with("existing-id")
            select_heart.assert_not_called()


class IntegrationTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        apply_theme(cls.application)

    def setUp(self):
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
