"""Designer settings: defaults, URL rules, the provider factory, and the app's settings round trip."""
import os
import unittest
from unittest.mock import patch

import tests  # noqa: F401  (isolates settings)
from meetcute.designer_config import load_designer_config, save_designer_config
from meetcute_designer.config import DEFAULTS, DesignerConfig, PROVIDERS, make_provider, url_is_loopback, validate_base_url
from meetcute_designer.google_provider import GoogleProvider
from meetcute_designer.providers import LocalServerProvider, ProviderError


class ConfigTests(unittest.TestCase):
    def test_defaults_and_mapping(self):
        config = DesignerConfig.from_mapping({})
        self.assertEqual(config.as_mapping(), DEFAULTS)
        self.assertEqual(PROVIDERS[0], "google")
        self.assertEqual(config.provider, "google")
        self.assertEqual(config.google_model, "gemini-4-neon")
        self.assertEqual(config.google_thinking_level, "XHIGH")
        self.assertEqual(DesignerConfig.from_mapping({"designer/provider": "bogus", "designer/local_model": " qwen "}).provider, "off")
        self.assertEqual(DesignerConfig.from_mapping({"designer/local_model": " qwen "}).local_model, "qwen")
        self.assertEqual(DesignerConfig.from_mapping({"designer/google_thinking_level": "medium"}).google_thinking_level, "MEDIUM")
        self.assertEqual(DesignerConfig.from_mapping({"designer/google_thinking_level": "bogus"}).google_thinking_level, "XHIGH")
        explicit = DesignerConfig.from_mapping({
            "designer/provider": "local",
            "designer/google_model": "gemini-2.5-pro",
            "designer/google_thinking_level": "LOW",
            "designer/google_api_key": "g-key",
            "designer/anthropic_model": "claude-sonnet",
            "designer/anthropic_api_key": "a-key",
            "designer/local_base_url": "http://localhost:9000/v1",
            "designer/local_model": "qwen-7b",
            "designer/local_api_key": "l-key",
        })
        self.assertEqual(
            (explicit.provider, explicit.google_model, explicit.google_thinking_level, explicit.google_api_key,
             explicit.anthropic_model, explicit.anthropic_api_key, explicit.local_base_url, explicit.local_model, explicit.local_api_key),
            ("local", "gemini-2.5-pro", "LOW", "g-key", "claude-sonnet", "a-key", "http://localhost:9000/v1", "qwen-7b", "l-key"),
        )
        self.assertEqual(DesignerConfig.from_mapping(explicit.as_mapping()), explicit)

    def test_api_providers_use_only_their_own_key_and_never_save_env_values(self):
        for name in ("openai", "openrouter"):
            with self.subTest(provider=name), patch.dict(os.environ, {}, clear=True):
                config = DesignerConfig.from_mapping({
                    "designer/provider": name, f"designer/{name}_model": "future",
                    "designer/google_api_key": "unrelated",
                    f"designer/{name}_thinking_options": "AUTO,new", f"designer/{name}_thinking_level": "new",
                })
                self.assertFalse(config.is_configured)
                with self.assertRaises(ProviderError):
                    make_provider(config)
                os.environ[f"{name.upper()}_API_KEY"] = "env-credential"
                self.assertTrue(config.is_configured)
                provider = make_provider(config)
                self.assertEqual(provider.provider_id, name)
                self.assertEqual(provider.api_key, "env-credential")
                self.assertEqual(provider.thinking_level, "NEW")
                self.assertNotIn("env-credential", config.as_mapping().values())

    def test_fallbacks_are_model_specific_and_auto_omits_gemini_thinking_config(self):
        from meetcute_designer.google_provider import google_request_body
        self.assertNotIn("thinkingConfig", google_request_body("model", "", [], [],
                                                              thinking_level="AUTO")["generationConfig"])
        body = google_request_body("model", "", [], [], thinking_level="FUTURE")
        self.assertEqual(body["generationConfig"]["thinkingConfig"]["thinkingLevel"], "FUTURE")
        for model, supported, unsupported in (("gpt-6.3-astra", "MAX", "NONE"), ("gpt-5.4", "NONE", "MINIMAL"),
                                               ("gpt-4.1", "AUTO", "HIGH")):
            config = DesignerConfig(provider="openai", openai_model=model)
            self.assertIn(supported, config.thinking_options)
            self.assertNotIn(unsupported, config.thinking_options)
        unsupported = DesignerConfig(google_model="gemini-2.5-pro", google_api_key="key")
        self.assertEqual(make_provider(unsupported).thinking_level, "AUTO")
        explicit = DesignerConfig(google_api_key="key", google_thinking_options="AUTO")
        self.assertEqual(make_provider(explicit).thinking_level, "AUTO")

    def test_default_address_is_where_llama_server_and_mlx_listen(self):
        self.assertEqual(DEFAULTS["designer/local_base_url"], "http://localhost:8080/v1")

    def test_url_rules(self):
        self.assertEqual(validate_base_url("http://localhost:8080/v1/"), "http://localhost:8080/v1")
        with self.assertRaises(ValueError):
            validate_base_url("ftp://x")
        with self.assertRaises(ValueError):
            validate_base_url("")
        self.assertTrue(url_is_loopback("http://127.0.0.1:1234/v1"))
        self.assertFalse(url_is_loopback("http://192.168.1.20:11434/v1"))

    def test_factory(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ProviderError) as unconfigured:
                make_provider(DesignerConfig.from_mapping({}))
            self.assertEqual(unconfigured.exception.kind, "not_configured")
            with self.assertRaises(ProviderError) as off:
                make_provider(DesignerConfig.from_mapping({"designer/provider": "off"}))
            self.assertEqual(off.exception.kind, "not_configured")

        with patch.dict(os.environ, {"GEMINI_API_KEY": "env-key"}, clear=True):
            default_provider = make_provider(DesignerConfig.from_mapping({}))
            self.assertIsInstance(default_provider, GoogleProvider)
            self.assertEqual(default_provider.model, "gemini-4-neon")
            self.assertEqual(default_provider.thinking_level, "XHIGH")

        explicit_google = make_provider(DesignerConfig.from_mapping({
            "designer/provider": "google",
            "designer/google_api_key": "AIza-123",
            "designer/google_thinking_level": "HIGH",
        }))
        self.assertIsInstance(explicit_google, GoogleProvider)
        self.assertEqual((explicit_google.model, explicit_google.thinking_level, explicit_google.api_key), ("gemini-4-neon", "HIGH", "AIza-123"))

        self.assertIsInstance(make_provider(DesignerConfig.from_mapping({"designer/provider": "local", "designer/local_model": "qwen"})), LocalServerProvider)
        with self.assertRaises(ProviderError) as blank:
            make_provider(DesignerConfig.from_mapping({"designer/provider": "local"}))
        self.assertEqual(blank.exception.kind, "model")
        with patch("meetcute_designer.config.AnthropicProvider") as anthropic_cls:
            make_provider(DesignerConfig.from_mapping({"designer/provider": "anthropic", "designer/anthropic_api_key": "k"}))
        anthropic_cls.assert_called_once_with(model="claude-opus-5-5", api_key="k", thinking_level="MEDIUM")


class AppConfigTests(unittest.TestCase):
    def test_round_trip_through_isolated_settings(self):
        save_designer_config({
            "designer/provider": "google",
            "designer/google_model": "gemini-4-neon",
            "designer/google_thinking_level": "XHIGH",
            "designer/google_api_key": "AIza-roundtrip",
        })
        config = load_designer_config()
        self.assertEqual(
            (config.provider, config.google_model, config.google_thinking_level, config.google_api_key, config.anthropic_model),
            ("google", "gemini-4-neon", "XHIGH", "AIza-roundtrip", "claude-opus-5-5"),
        )


if __name__ == "__main__":
    unittest.main()
