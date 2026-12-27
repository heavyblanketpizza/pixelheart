"""Image choices stay separate from chat and use its provider's existing credentials."""
import os
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication

from meetcute.designer_config import load_designer_config, save_designer_config
from meetcute.designer_setup import DesignerSetupDialog
from meetcute_designer.config import DesignerConfig, make_provider
from meetcute_designer.image_models import image_efforts, image_models
from meetcute_designer.model_discovery import discover_models
from tests.qt_support import QtTestCase
from tests.test_designer_providers import FakeResponse


class ImageSettingsTests(unittest.TestCase):
    def test_existing_settings_pick_up_defaults_without_copying_environment_keys(self):
        for name, model, image, key in (
            ("openai", "gpt-6.3-astra", "gpt-image-2.5-sunburst", "OPENAI_API_KEY"),
            ("google", "gemini-4-neon", "gemini-nano-banana-3", "GEMINI_API_KEY"),
        ):
            with self.subTest(provider=name), patch.dict(os.environ, {key: "credential"}, clear=True):
                config = DesignerConfig.from_mapping({"designer/provider": name, f"designer/{name}_model": model})
                provider = make_provider(config)
                self.assertEqual((provider.model, provider.image_model, provider.image_effort), (model, image, "AUTO"))
                self.assertEqual(config.api_key, "credential")
                self.assertNotIn("credential", config.as_mapping().values())

    def test_settings_round_trip_normalizes_per_model_efforts(self):
        self.addCleanup(save_designer_config, load_designer_config().as_mapping())
        save_designer_config({
            "designer/provider": "openai", "designer/openai_model": "gpt-6.3-astra",
            "designer/openai_image_model": "gpt-image-2.6-flare", "designer/openai_image_effort": "xhigh",
            "designer/openai_image_options": "gpt-image-2,gpt-image-2,gpt-image-unsafe\nid,gemini-3-pro-image",
            "designer/google_image_model": "models/gemini-3.1-flash-image", "designer/google_image_effort": "medium",
            "designer/google_image_options": "gemini-3-pro-image,gemini-nano-banana-3,gpt-image-2,gemini-4-neon",
        })
        config = load_designer_config()
        self.assertEqual((config.image_model, config.image_effort), ("gpt-image-2.6-flare", "XHIGH"))
        self.assertEqual((config.google_image_model, config.google_image_effort), ("gemini-3.1-flash-image", "AUTO"))
        self.assertEqual(config.openai_image_options, "gpt-image-2")
        self.assertEqual(config.image_options, ("gpt-image-2", "gpt-image-2.6-flare"))
        self.assertEqual(config.google_image_options, "gemini-3-pro-image,gemini-nano-banana-3")
        self.assertEqual(config.google_thinking_level, "XHIGH")
        self.assertEqual(config.openai_thinking_level, "AUTO")
        self.assertNotIn("MAX", image_efforts("openai", "gpt-image-2"))
        self.assertEqual(image_efforts("google", "gemini-3-pro-image"), ("AUTO",))
        self.assertEqual(image_efforts("google", "gemini-nano-banana-3"), ("AUTO", "HIGH", "MEDIUM", "MINIMAL"))
        self.assertEqual(image_efforts("google", "gemini-3.1-flash-lite-image"), ("AUTO", "HIGH", "MINIMAL"))

    def test_off_and_unsupported_providers_never_fall_back_to_another_service(self):
        config = DesignerConfig.from_mapping({"designer/google_image_model": "Off", "designer/google_api_key": "k"})
        self.assertEqual(make_provider(config).image_model, "")
        for name in ("off", "openrouter", "anthropic", "local"):
            self.assertEqual(DesignerConfig(provider=name).image_model, "")
            self.assertEqual(DesignerConfig(provider=name).image_options, ())
            self.assertEqual(image_models(name), ())

    def test_paginated_discovery_never_offers_image_ids_for_chat(self):
        config = DesignerConfig(google_api_key="existing")
        with patch("meetcute_designer.model_discovery.urlopen", side_effect=[
            FakeResponse({"models": [
                {"name": "models/gemini-4-neon", "supportedThinkingLevels": ["HIGH"]},
                {"name": "models/gemini-nano-banana-3", "supported_parameters": ["responseModalities"]},
                {"name": "models/imagen-5"},
            ], "nextPageToken": "more"}),
            FakeResponse({"models": [
                {"name": "models/gemini-nano-banana-3"},
                {"name": "models/gemini-4-flash-image", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-unsupported-image", "supportedGenerationMethods": ["predict"]},
            ]}),
        ]) as opened:
            models = discover_models(config)
        self.assertEqual(models, {"gemini-4-neon": ("AUTO", "HIGH")})
        self.assertEqual(models.image_models, ["gemini-nano-banana-3", "gemini-4-flash-image"])
        self.assertEqual(opened.call_count, 2)


class ImageSetupTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def test_provider_changes_keep_image_effort_independent_of_chat(self):
        dialog = DesignerSetupDialog(None, DesignerConfig(), inline=True)
        self.addCleanup(dialog.close)
        google = dialog.forms["google"]
        self.assertIn("may cost extra", dialog.notice.text())
        self.assertEqual(google.image_model.currentText(), "gemini-nano-banana-3")
        google.image_effort.setCurrentIndex(google.image_effort.findData("MEDIUM"))
        google.image_model.setCurrentText("Off")
        self.assertTrue(google.image_effort.isHidden())
        self.assertEqual(dialog.values()["designer/google_image_model"], "off")
        self.assertEqual(google.thinking.currentData(), "XHIGH")
        google.image_model.setCurrentText("gemini-nano-banana-3")
        self.assertEqual(google.image_effort.currentData(), "MEDIUM")
        dialog.provider_buttons["openai"].setChecked(True)
        openai = dialog.forms["openai"]
        openai.image_effort.setCurrentIndex(openai.image_effort.findData("MAX"))
        self.assertEqual(dialog.values()["designer/openai_image_effort"], "MAX")
        self.assertEqual(dialog.values()["designer/google_image_effort"], "MEDIUM")
        self.assertIsNone(dialog.forms["local"].image_model)

    def test_real_refresh_routes_each_list_and_preserves_manual_image_id(self):
        config = DesignerConfig(provider="openai", openai_api_key="test", openai_model="gpt-6.3-astra",
                                openai_image_model="custom-image")
        dialog = DesignerSetupDialog(None, config)
        self.addCleanup(dialog.close)
        form = dialog.forms["openai"]
        with patch("meetcute_designer.model_discovery.urlopen", return_value=FakeResponse({"data": [
            {"id": "gpt-6.3-astra", "reasoning_efforts": ["high"]}, {"id": "dall-e-3"},
            {"id": "gpt-image-2.6-sunburst"}, {"id": "gpt-image-future"},
        ]})) as opened:
            dialog.run_check()
            self.wait_until(lambda: dialog.check_button.isEnabled())
        opened.assert_called_once()
        self.assertEqual([form.model.itemText(i) for i in range(form.model.count())], ["gpt-6.3-astra"])
        self.assertEqual([form.image_model.itemText(i) for i in range(form.image_model.count())],
                         ["gpt-image-2.6-sunburst", "gpt-image-future", "custom-image", "Off"])
        self.assertEqual(form.image_model.currentText(), "custom-image")
        self.assertIn("image ID isn’t listed", dialog.check_result.text())
        self.assertTrue(form.image_effort.isHidden())
        saved = DesignerConfig.from_mapping(dialog.values())
        self.assertEqual(saved.openai_image_options, "gpt-image-2.6-sunburst,gpt-image-future")
        self.assertEqual(make_provider(saved).image_options,
                         ("gpt-image-2.6-sunburst", "gpt-image-future", "custom-image"))
        reopened = DesignerSetupDialog(None, saved)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.forms["openai"].image_model.findText("gpt-image-future"), 1)
        form.image_model.setCurrentIndex(0)
        self.assertFalse(form.image_effort.isHidden())
        self.assertEqual(dialog.check_result.property("tone"), "success")
        form.key.setText("replacement")
        self.assertEqual(dialog.values()["designer/openai_image_options"], "")
        self.assertEqual(form.image_model.findText("gpt-image-future"), -1)
        self.assertEqual(form.image_model.currentText(), "gpt-image-2.6-sunburst")


if __name__ == "__main__":
    unittest.main()
