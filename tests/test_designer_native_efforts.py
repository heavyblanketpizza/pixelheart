"""OpenRouter can supply effort choices while the designer talks directly to native APIs."""
import json
import os
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication

from meetcute.designer_setup import DesignerSetupDialog
from meetcute_designer.config import DesignerConfig, make_provider
from meetcute_designer.providers import Text, Turn
from tests.qt_support import QtTestCase
from tests.test_designer_providers import FakeResponse


class NativeEffortTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def _send_with_discovered_effort(self, name, model, native_catalog, reply):
        config = DesignerConfig(provider=name, openai_api_key="openai-secret", google_api_key="google-secret",
                                openrouter_api_key="router-secret")
        dialog = DesignerSetupDialog(None, config, inline=True)
        self.addCleanup(dialog.deleteLater)
        public_catalog = {"data": [
            {"id": f"{name}/{model}", "reasoning": {"supported_efforts": ["xhigh", "low"]}},
            {"id": f"{name}/unavailable", "reasoning": {"supported_efforts": ["high"]}},
        ]}
        with patch("meetcute_designer.model_discovery.urlopen",
                   side_effect=[FakeResponse(native_catalog), FakeResponse(public_catalog)]) as lookup:
            dialog.run_check()
        self.assertEqual(lookup.call_count, 2, "Expected a native model list and a public metadata lookup")
        native, public = [call.args[0] for call in lookup.call_args_list]
        self.assertEqual(native.get_method(), "GET")
        self.assertEqual(public.full_url, "https://openrouter.ai/api/v1/models")
        self.assertEqual(public.get_method(), "GET")
        self.assertIsNone(public.data)
        self.assertIsNone(public.get_header("Authorization"))
        self.assertIsNone(public.get_header("X-goog-api-key"))

        form = dialog.forms[name]
        self.assertEqual([form.model.itemText(i) for i in range(form.model.count())], [model])
        form.model.setCurrentIndex(0)
        self.assertEqual([form.thinking.itemData(i) for i in range(form.thinking.count())],
                         ["AUTO", "XHIGH", "LOW"])
        form.thinking.setCurrentIndex(form.thinking.findData("XHIGH"))
        dialog.accept()
        self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)
        provider = make_provider(DesignerConfig.from_mapping(dialog.values()))
        self.assertEqual(provider.provider_id, name)
        self.assertEqual(provider.model, model)
        with patch(f"meetcute_designer.{name}_provider.urlopen", return_value=FakeResponse(reply)) as chat:
            provider.complete(system="Design", tools=[], turns=[Turn("user", [Text("Help Mira")])])
        chat.assert_called_once()
        request = chat.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertIn(b"Help Mira", request.data)
        self.assertNotIn(b"router-secret", request.data)
        return native, request, json.loads(request.data)

    def test_openai_uses_responses_api(self):
        model = "gpt-9-aurora"
        catalog = {"data": [{"id": model}]}
        reply = {"status": "completed", "output": []}
        native, chat, body = self._send_with_discovered_effort("openai", model, catalog, reply)
        self.assertEqual(native.full_url, "https://api.openai.com/v1/models")
        self.assertEqual(chat.full_url, "https://api.openai.com/v1/responses")
        for request in (native, chat):
            self.assertEqual(request.get_header("Authorization"), "Bearer openai-secret")
            self.assertIsNone(request.get_header("X-goog-api-key"))
        self.assertEqual(body["model"], model)
        self.assertEqual(body["reasoning"], {"effort": "xhigh"})

    def test_gemini_uses_stream_generate_content(self):
        model = "gemini-9-aurora"
        catalog = {"models": [{"name": f"models/{model}", "thinking": True}]}
        reply = {"candidates": [{"content": {"parts": [{"text": "OK"}]}, "finishReason": "STOP"}]}
        native, chat, body = self._send_with_discovered_effort("google", model, catalog, reply)
        base = "https://generativelanguage.googleapis.com/v1beta/models"
        self.assertEqual(native.full_url.split("?")[0], base)
        self.assertEqual(chat.full_url, f"{base}/{model}:streamGenerateContent?alt=sse")
        for request in (native, chat):
            self.assertEqual(request.get_header("X-goog-api-key"), "google-secret")
            self.assertIsNone(request.get_header("Authorization"))
        self.assertEqual(body["generationConfig"]["thinkingConfig"]["thinkingLevel"], "XHIGH")
        self.assertNotIn("reasoning", body)

    def test_refresh_keeps_the_last_good_setting_during_outage_then_retires_removed_efforts(self):
        model = "gpt-example"
        config = DesignerConfig(provider="openai", openai_model=model, openai_api_key="fake")
        dialog = DesignerSetupDialog(None, config, inline=True)
        self.addCleanup(dialog.close)
        self.assertIn("OpenRouter", dialog.notice.text())
        form = dialog.forms["openai"]
        native = {"data": [{"id": model}, {"id": "another-model"}]}

        def public(level):
            return FakeResponse({"data": [{"id": f"openai/{model}", "reasoning": {"supported_efforts": [level]}}]})

        with patch("meetcute_designer.model_discovery.urlopen", side_effect=[
            FakeResponse(native), public("low"), FakeResponse(native), TimeoutError(),
            FakeResponse(native), public("high"),
        ]) as requests:
            dialog.show()
            dialog.run_check()
            form.thinking.setCurrentIndex(form.thinking.findData("LOW"))
            dialog.run_check()
            self.assertEqual(form.thinking.currentData(), "LOW")
            self.assertEqual(form.model.count(), 2)
            provider = make_provider(DesignerConfig.from_mapping(dialog.values()))
            self.assertEqual((provider.provider_id, provider.thinking_level), ("openai", "LOW"))
            dialog.run_check()
            self.application.processEvents()
            self.assertEqual(form.model.currentText(), model)
            self.assertEqual(form.thinking.currentData(), "AUTO")
            self.assertEqual(form.thinking.findData("LOW"), -1)
            self.assertEqual(form.thinking.itemData(1), "HIGH")
            self.assertEqual(form.width(), dialog.pages.contentsRect().width())
            self.assertEqual(requests.call_count, 6)
