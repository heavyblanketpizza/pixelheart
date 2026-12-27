"""Model discovery through fake HTTP responses and an in-memory Claude SDK client."""
import io
import os
import unittest
from http.client import IncompleteRead
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from meetcute_designer.config import DesignerConfig
from meetcute_designer.model_discovery import discover_models
from meetcute_designer.providers import CHECK_TIMEOUT, ProviderError
from tests.test_designer_providers import FakeResponse


PUBLIC_MODELS = "https://openrouter.ai/api/v1/models"


class ModelDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.opened = self.enterContext(patch("meetcute_designer.model_discovery.urlopen"))

    def assert_requests(self, urls, auth=None, *, supplement=False):
        calls = self.opened.call_args_list
        if supplement:
            urls = [*urls, PUBLIC_MODELS]
        self.assertEqual([call.args[0].full_url for call in calls], urls)
        for call in calls:
            request = call.args[0]
            self.assertEqual(request.get_method(), "GET")
            self.assertIsNone(request.data)
            self.assertEqual(request.headers, {"Accept": "application/json"})
            if supplement and request.full_url == PUBLIC_MODELS:
                self.assertEqual(request.unredirected_hdrs, {})
                self.assertLessEqual(call.kwargs["timeout"], 3)
            else:
                self.assertEqual(request.unredirected_hdrs, auth or {})
            self.assertGreater(call.kwargs["timeout"], 0)
            self.assertLessEqual(call.kwargs["timeout"], CHECK_TIMEOUT)

    def assert_failure(self, config, kind):
        with self.assertRaises(ProviderError) as failure:
            discover_models(config)
        self.assertEqual(failure.exception.kind, kind)
        self.assertNotIn("secret", failure.exception.message)

    def test_openai_new_models_and_efforts_without_a_selected_model(self):
        os.environ["OPENAI_API_KEY"] = "secret"
        self.opened.side_effect = [
            FakeResponse({"data": [
                {"id": "new-family", "supported_reasoning_efforts": [
                    "high", "HIGH", "future_2", None, "", "not an enum", "auto", "none",
                ]},
                {"id": "text-embedding-3-large"}, {"id": "gpt-image-1"}, {"id": "whisper-1"},
                {"id": "gpt-realtime"}, {"id": "omni-moderation-latest"},
                {"id": " "}, {"id": 42}, None,
            ], "has_more": True, "last_id": "cursor/1+"}),
            FakeResponse({"data": [
                {"id": "new-family"}, {"id": " future-text "}, {"id": "plain", "reasoning": False},
            ], "has_more": False}),
            FakeResponse({"data": [
                {"id": "openai/new-family", "reasoning": {"supported_efforts": ["medium"]}},
                {"id": "openai/plain", "reasoning": {"supported_efforts": ["high"]}},
                {"id": "openai/future-text", "reasoning": {"supported_efforts": ["max", "low"]}},
                {"id": "openai/unavailable", "reasoning": {"supported_efforts": ["high"]}},
            ]}),
        ]
        self.assertEqual(discover_models(DesignerConfig(provider="openai")), {
            "new-family": ("AUTO", "HIGH", "FUTURE_2", "NONE"),
            "future-text": ("AUTO", "MAX", "LOW"),
            "plain": ("AUTO",),
        })
        url = "https://api.openai.com/v1/models"
        self.assert_requests([url, url + "?after=cursor%2F1%2B"], {"Authorization": "Bearer secret"}, supplement=True)

    def test_gemini_paginates_filters_and_distinguishes_unknown_levels_from_disabled(self):
        self.opened.side_effect = [
            FakeResponse({"models": [
                {"name": "models/new", "supportedGenerationMethods": ["generateContent"],
                 "supportedThinkingLevels": ["LOW", "EXTRA_HIGH"]},
                {"name": "models/no-chat", "supportedGenerationMethods": ["embedContent"]},
                {"name": "models/gemini-live-preview"}, {"name": "models/"},
            ], "nextPageToken": "next=&+"}),
            FakeResponse({"models": [
                {"name": "models/gemini-enabled", "thinking": True},
                {"name": "models/gemini-disabled", "thinking": False},
                {"name": "models/no-metadata"},
            ]}),
            FakeResponse({"data": [
                {"id": "google/gemini-enabled", "reasoning": {"supported_efforts": ["high", "minimal", "none"]}},
                {"id": "google/gemini-disabled", "reasoning": {"supported_efforts": ["high"]}},
            ]}),
        ]
        self.assertEqual(discover_models(DesignerConfig(google_api_key="secret")), {
            "new": ("AUTO", "LOW", "EXTRA_HIGH"),
            "gemini-enabled": ("AUTO", "HIGH", "MINIMAL"), "gemini-disabled": ("AUTO",), "no-metadata": None,
        })
        url = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000"
        self.assert_requests([url, url + "&pageToken=next%3D%26%2B"], {"X-goog-api-key": "secret"}, supplement=True)

    def test_no_public_request_if_native_levels_are_known_or_model_list_is_empty(self):
        for rows in ([], [{"id": "a", "reasoning": {"supported": False}},
                          {"id": "b", "supported_reasoning_efforts": ["future"]}]):
            self.opened.reset_mock()
            self.opened.return_value = FakeResponse({"data": rows})
            discover_models(DesignerConfig(provider="openai", openai_api_key="key"))
            self.assert_requests(["https://api.openai.com/v1/models"], {"Authorization": "Bearer key"})

    def test_exact_ids_and_dated_checkpoints_exclude_variants_other_vendors_and_unrelated_snapshots(self):
        self.opened.side_effect = [
            FakeResponse({"data": [{"id": name} for name in (
                "gpt-example", "gpt-example-2026-02-04", "gpt-example-2026-02-05", "gpt-example-2026-02-06",
                "gpt-example-mini", "private", "gpt-5.3-codex",
            )]}),
            FakeResponse({"data": [
                {"id": "openai/gpt-example-2026-02-04", "reasoning": {"supported_efforts": ["low"]}},
                {"id": "openai/gpt-example", "canonical_slug": "openai/gpt-example-20260204",
                 "reasoning": {"mandatory": True, "supported_efforts": ["medium", "none", "persistent"]}},
                {"id": "openai/gpt-example:batch", "canonical_slug": "openai/gpt-example-20260205",
                 "reasoning": {"supported_efforts": ["high"]}},
                {"id": "openai/gpt-example-mini:free", "reasoning": {"supported_efforts": ["low"]}},
                {"id": "google/private", "reasoning": {"supported_efforts": ["low"]}},
                {"id": "openai/gpt-5.3-codex", "reasoning": {"supported_efforts": ["xhigh", "none"]}},
            ]}),
        ]
        models = discover_models(DesignerConfig(provider="openai", openai_api_key="key"))
        self.assertEqual(models, {
            "gpt-example": ("AUTO", "MEDIUM"), "gpt-example-2026-02-04": ("AUTO", "LOW"),
            "gpt-example-2026-02-05": None, "gpt-example-2026-02-06": None, "gpt-example-mini": None,
            "private": None, "gpt-5.3-codex": ("AUTO", "XHIGH"),
        })

    def test_fresh_catalog_updates_dated_model_efforts_on_each_refresh(self):
        config = DesignerConfig(provider="openai", openai_api_key="key", openai_model="gpt-future-2026-03-05",
                                openai_thinking_options="AUTO,LOW")
        for effort in ("medium", "xhigh"):
            self.opened.side_effect = [
                FakeResponse({"data": [{"id": config.model}]}),
                FakeResponse({"data": [{"id": "openai/gpt-future", "canonical_slug": "openai/gpt-future-20260305",
                                        "reasoning": {"supported_efforts": [effort], "default_effort": "low"}}]}),
            ]
            self.assertEqual(discover_models(config), {config.model: ("AUTO", effort.upper())})

    def test_gateway_only_effort_values_and_legacy_gemini_models(self):
        levels = ["max", "xhigh", "medium", "none", "persistent", "MEDIUM", 12, None]
        signals = {"gemini-new": levels, "gemini-2.5-pro": levels, "gemini-2.5-flash-lite": levels,
                   "gemini-null": None, "gemini-unknown": ["max", "none"], "gemini-invalid": "high",
                   "gemini-empty": []}
        self.opened.side_effect = [
            FakeResponse({"models": [{"name": f"models/{name}"} for name in signals]}),
            FakeResponse({"data": [None, {"id": None}, *(
                {"id": f"google/{name}", "reasoning": {"supported_efforts": values}}
                for name, values in signals.items())]}),
        ]
        models = discover_models(DesignerConfig(google_api_key="key"))
        self.assertEqual(models.pop("gemini-new"), ("AUTO", "XHIGH", "MEDIUM"))
        self.assertEqual(models.pop("gemini-empty"), ("AUTO",))
        self.assertTrue(all(value is None for value in models.values()))
        self.assertEqual(DesignerConfig(google_model="gemini-2.5-flash-lite").thinking_options, ("AUTO",))

    def test_secondary_failure_preserves_native_models_and_cached_options_only_for_matching_model(self):
        config = DesignerConfig(provider="openai", openai_api_key="key", openai_model="selected",
                                openai_thinking_options="AUTO,LOW")
        for problem in (TimeoutError(), IncompleteRead(b"truncated"), URLError("offline"),
                        HTTPError(PUBLIC_MODELS, 429, "slow down", {}, io.BytesIO()),
                        io.BytesIO(b"not JSON"), FakeResponse({"data": "broken"}), FakeResponse({})):
            with self.subTest(problem=type(problem).__name__):
                self.opened.side_effect = [
                    FakeResponse({"data": [{"id": "selected"}, {"id": "other"}, {"id": "native", "reasoning": False}]}),
                    problem,
                ]
                self.assertEqual(discover_models(config), {
                    "selected": ("AUTO", "LOW"), "other": None, "native": ("AUTO",),
                })

    def test_no_time_left_for_supplement_still_returns_native_models(self):
        self.opened.return_value = FakeResponse({"data": [{"id": "native"}]})
        with patch("meetcute_designer.model_discovery.time") as clock:
            clock.monotonic.side_effect = [0, 1, CHECK_TIMEOUT + 1]
            self.assertEqual(discover_models(DesignerConfig(provider="openai", openai_api_key="k")), {"native": None})
        self.opened.assert_called_once()

    def test_openrouter_filters_tool_support_and_observes_mandatory_reasoning(self):
        self.opened.return_value = FakeResponse({"data": [
            {"id": "vendor/new", "supported_parameters": ["tools", "reasoning"],
             "reasoning": {"mandatory": True, "supported_efforts": ["none", "high", "future"]}},
            {"id": "vendor/no-tools", "supported_parameters": ["temperature"]},
            {"id": "vendor/disabled", "reasoning": {"supported_efforts": []}},
            {"id": "vendor/all", "reasoning": {"supported_efforts": None}},
        ]})
        config = DesignerConfig(provider="openrouter", openrouter_api_key="secret", openai_api_key="unused")
        models = discover_models(config)
        self.assertEqual(models["vendor/new"], ("AUTO", "HIGH", "FUTURE"))
        self.assertNotIn("vendor/no-tools", models)
        self.assertEqual(models["vendor/disabled"], ("AUTO",))
        self.assertIn("HIGH", models["vendor/all"])
        self.assertIn("NONE", models["vendor/all"])
        self.assert_requests(["https://openrouter.ai/api/v1/models"], {"Authorization": "Bearer secret"})

    def test_local_preserves_base_path_and_never_reuses_cloud_credentials(self):
        os.environ["OPENAI_API_KEY"] = "unused"
        for key in ("", "secret"):
            with self.subTest(key_configured=bool(key)):
                self.opened.reset_mock()
                self.opened.return_value = FakeResponse({"data": [
                    {"id": "local:model", "reasoning_efforts": ["custom-level"]},
                ]})
                config = DesignerConfig(provider="local", local_base_url="http://localhost:9000/server/v1/",
                                        local_api_key=key)
                self.assertEqual(discover_models(config), {"local:model": ("AUTO", "CUSTOM-LEVEL")})
                self.assert_requests(["http://localhost:9000/server/v1/models"],
                                     {"Authorization": "Bearer secret"} if key else None)

    def test_anthropic_sdk_iterator_includes_only_supported_efforts_and_new_levels(self):
        rows = [
            {"id": "new", "capabilities": {"effort": {
                "supported": True, "low": {"supported": True}, "xhigh": {"supported": True},
                "high": {"supported": False}, "future": {"supported": True},
            }}},
            {"id": "disabled", "capabilities": {"effort": {"supported": False, "low": {"supported": True}}}},
            {"id": "unknown", "capabilities": None},
        ]
        with patch("anthropic.Anthropic") as sdk:
            client = sdk.return_value.with_options.return_value
            client.models.list.return_value = (Mock(model_dump=Mock(return_value=row)) for row in rows)
            models = discover_models(DesignerConfig(provider="anthropic", anthropic_api_key="secret"))
        sdk.assert_called_once_with(api_key="secret")
        sdk.return_value.with_options.assert_called_once_with(timeout=CHECK_TIMEOUT, max_retries=0)
        client.models.list.assert_called_once_with(limit=1000)
        self.assertEqual(models, {"new": ("AUTO", "XHIGH", "LOW", "FUTURE"),
                                  "disabled": ("AUTO",), "unknown": None})
        self.opened.assert_not_called()

    def test_anthropic_sdk_auth_error_is_translated(self):
        with patch("anthropic.Anthropic") as sdk:
            sdk.return_value.with_options.return_value.models.list.side_effect = TypeError("authentication secret")
            self.assert_failure(DesignerConfig(provider="anthropic"), "auth")
        self.opened.assert_not_called()

    def test_disabled_and_invalid_settings_do_not_start_http_requests(self):
        self.assertEqual(discover_models(DesignerConfig(provider="off")), {})
        self.assertEqual(discover_models(DesignerConfig.from_mapping({"designer/provider": "unknown"})), {})
        for provider in ("google", "openai", "openrouter"):
            with self.subTest(provider=provider):
                self.assert_failure(DesignerConfig(provider=provider), "not_configured")
        self.assert_failure(DesignerConfig(provider="local", local_base_url="file:///secret"), "not_running")
        self.assert_failure(DesignerConfig(provider="openai", openai_api_key="secret\ninvalid"), "auth")
        self.opened.assert_not_called()

    def test_errors_are_classified_without_echoing_response_bodies_or_connection_details(self):
        config = DesignerConfig(provider="openai", openai_api_key="secret")
        for status, kind in ((401, "auth"), (403, "auth"), (429, "rate_limit"), (503, "server")):
            with self.subTest(status=status):
                body = io.BytesIO(b'{"message":"secret"}')
                self.opened.side_effect = HTTPError("https://example.invalid", status, "secret", {}, body)
                self.assert_failure(config, kind)
                self.assertTrue(body.closed)
        self.opened.side_effect = URLError("secret")
        self.assert_failure(config, "offline")

    def test_bad_json_or_invalid_model_list_is_not_an_empty_catalog(self):
        config = DesignerConfig(provider="local")
        for payload in (b"not json", b"[]", b"{}", b'{"data":{}}'):
            with self.subTest(payload=payload):
                self.opened.return_value = io.BytesIO(payload)
                self.assert_failure(config, "server")
        self.opened.return_value = FakeResponse({"data": []})
        self.assertEqual(discover_models(config), {})

    def test_missing_or_repeated_cursors_fail_instead_of_returning_partial_results(self):
        google = DesignerConfig(google_api_key="secret")
        local = DesignerConfig(provider="local")
        repeated = {"models": [{"name": "models/one"}], "nextPageToken": "stale"}
        page = {"data": [{"id": "one"}], "has_more": True}
        for config, pages in ((google, [repeated, repeated]), (local, [page]),
                              (local, [dict(page, last_id="stale")] * 2)):
            with self.subTest(provider=config.provider, pages=len(pages)):
                self.opened.reset_mock()
                self.opened.side_effect = [FakeResponse(data) for data in pages]
                self.assert_failure(config, "server")
                self.assertEqual(self.opened.call_count, len(pages))

    def test_pagination_shares_a_single_timeout(self):
        self.opened.return_value = FakeResponse({"models": [], "nextPageToken": "next"})
        with patch("meetcute_designer.model_discovery.time") as clock:
            clock.monotonic.side_effect = [0, 1, CHECK_TIMEOUT + 1]
            self.assert_failure(DesignerConfig(google_api_key="secret"), "offline")
        self.opened.assert_called_once()


if __name__ == "__main__":
    unittest.main()
