"""Image request/response contracts using in-memory HTTP responses."""
import base64
import io
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import URLError

from meetcute_designer.google_provider import GoogleProvider
from meetcute_designer.openai_provider import OpenAIProvider
from meetcute_designer.providers import ProviderError, StreamCancelled
from tests.test_designer_providers import http_error


OPENAI = "meetcute_designer.openai_provider.urlopen"
GOOGLE = "meetcute_designer.google_provider.urlopen"
IMAGE = base64.b64encode(b"sheet bytes").decode()
OPENAI_RESULT = {"data": [{"b64_json": IMAGE}]}
GOOGLE_IMAGE = {"inlineData": {"mimeType": "image/png", "data": IMAGE}}


def google_result(*parts, reason="STOP"):
    return {"candidates": [{"finishReason": reason, "content": {"parts": list(parts)}}]}


def response(payload):
    return io.BytesIO(json.dumps(payload).encode())


class ImageRequestTests(unittest.TestCase):
    def setUp(self):
        self.openai = OpenAIProvider(model="gpt-6.3-astra", api_key="sk-test", image_model="gpt-image-2.5-sunburst")
        self.google = GoogleProvider(api_key="google-test", image_model="gemini-nano-banana-3")

    def test_astra_requests_one_png_with_its_existing_key_and_independent_quality(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "env-key"}, clear=True):
            provider = OpenAIProvider(model="gpt-6.3-astra", thinking_level="low",
                                      image_model="gpt-image-2.5-sunburst", image_effort="XHIGH")
        reply = response(OPENAI_RESULT)
        with patch(OPENAI, return_value=reply) as opened:
            self.assertEqual(provider.generate_image("Six expressions", aspect_ratio="2:3"), b"sheet bytes")
        self.assertTrue(reply.closed)
        req = opened.call_args.args[0]
        self.assertEqual(req.full_url, "https://api.openai.com/v1/images/generations")
        self.assertEqual(req.get_header("Authorization"), "Bearer env-key")
        self.assertEqual(req.get_header("Accept"), "application/json")
        body = json.loads(req.data)
        self.assertIn("Six expressions", body.pop("prompt"))
        self.assertEqual(body, {"model": "gpt-image-2.5-sunburst", "quality": "xhigh", "size": "1024x1536",
                                "n": 1, "output_format": "png", "background": "transparent"})

    def test_neon_separates_thinking_and_ignores_intermediate_thought_images(self):
        reply = response(google_result({"text": "Here you go"}, {"thought": True,
                              "inlineData": {"mimeType": "image/png", "data": "bad"}}, GOOGLE_IMAGE))
        with patch.dict(os.environ, {"GOOGLE_API_KEY": "env-key"}, clear=True), patch(GOOGLE, return_value=reply) as opened:
            provider = GoogleProvider(image_model="models/gemini-nano-banana-3", image_effort="medium")
            self.assertEqual(provider.generate_image("Walking sheet", aspect_ratio="1:2"), b"sheet bytes")
        self.assertTrue(reply.closed)
        req = opened.call_args.args[0]
        self.assertEqual(req.full_url, "https://generativelanguage.googleapis.com/v1beta/models/"
                                       "gemini-nano-banana-3:generateContent")
        self.assertEqual(req.get_header("X-goog-api-key"), "env-key")
        self.assertEqual(req.get_header("Accept"), "application/json")
        body = json.loads(req.data)
        self.assertNotIn("env-key", str(body))
        self.assertIn("Walking sheet", body["contents"][0]["parts"][0]["text"])
        self.assertEqual(body["generationConfig"], {
            "imageConfig": {"aspectRatio": "9:16", "background": "TRANSPARENT"},
            "responseModalities": ["TEXT", "IMAGE"], "thinkingConfig": {"thinkingLevel": "MEDIUM"},
        })

    def test_default_effort_legacy_background_and_supported_aspect_ratios(self):
        self.openai.image_model = "gpt-image-2"
        with patch(OPENAI, return_value=response(OPENAI_RESULT)) as opened:
            self.openai.generate_image("Sprite", aspect_ratio="1:2")
        body = json.loads(opened.call_args.args[0].data)
        self.assertNotIn("quality", body)
        self.assertNotIn("background", body)
        self.assertIn("#ff00ff", body["prompt"])
        self.assertEqual(body["size"], "768x1536")
        self.google.image_model = "gemini-3-pro-image"
        self.google.image_effort = "XHIGH"
        with patch(GOOGLE, return_value=response(google_result(
                {"inlineData": {"mimeType": "image/jpeg", "data": IMAGE}}))) as opened:
            self.assertEqual(self.google.generate_image("Sprite", aspect_ratio="1:1"), b"sheet bytes")
        body = json.loads(opened.call_args.args[0].data)
        self.assertNotIn("thinkingConfig", body["generationConfig"])
        self.assertEqual(body["generationConfig"]["imageConfig"], {"aspectRatio": "1:1"})
        self.assertIn("#ff00ff", body["contents"][0]["parts"][0]["text"])

    def test_invalid_or_disabled_settings_do_not_send_requests(self):
        for target, provider in ((OPENAI, self.openai), (GOOGLE, self.google)):
            with self.subTest(target=target), patch(target) as opened, patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ProviderError):
                    provider.generate_image("Sprite", aspect_ratio="future")
                provider.api_key = ""
                with self.assertRaises(ProviderError) as error:
                    provider.generate_image("Sprite", aspect_ratio="1:2")
                self.assertEqual(error.exception.kind, "auth")
                provider.image_model = ""
                with self.assertRaises(ProviderError) as error:
                    provider.generate_image("Sprite", aspect_ratio="1:2")
                self.assertEqual(error.exception.kind, "not_configured")
                opened.assert_not_called()

    def test_residence_tiles_use_opaque_art_instead_of_character_backgrounds(self):
        for target, provider, payload, legacy in (
            (OPENAI, self.openai, OPENAI_RESULT, "gpt-image-2"),
            (GOOGLE, self.google, google_result(GOOGLE_IMAGE), "gemini-3-pro-image"),
        ):
            for model in (provider.image_model, legacy):
                provider.image_model = model
                with self.subTest(model=model), patch(target, return_value=response(payload)) as opened:
                    result = provider.generate_image("Oak and linen", aspect_ratio="1:1", opaque=True)
                    self.assertEqual(result, b"sheet bytes")
                    body = json.loads(opened.call_args.args[0].data)
                    if target == OPENAI:
                        prompt = body["prompt"]
                        self.assertNotIn("background", body)
                    else:
                        prompt = body["contents"][0]["parts"][0]["text"]
                        self.assertNotIn("background", body["generationConfig"]["imageConfig"])
                    self.assertIn("Oak and linen", prompt)
                    self.assertIn("opaque wallpaper and flooring", prompt)
                    self.assertIn("no gutters", prompt)
                    for forbidden in ("transparent", "magenta", "#ff00ff"):
                        self.assertNotIn(forbidden, prompt.lower())

    def test_safety_block_and_malformed_results_never_become_previews(self):
        for target, provider, payload in (
            (OPENAI, self.openai, {"error": {"code": "moderation_blocked", "message": "secret"}}),
            (OPENAI, self.openai, {"data": [{"url": "https://example.org/secret"}]}),
            (OPENAI, self.openai, {"data": [{"b64_json": "bad!secret"}]}),
            (GOOGLE, self.google, {"promptFeedback": {"blockReason": "SAFETY"}}),
            (GOOGLE, self.google, google_result(GOOGLE_IMAGE, reason="IMAGE_SAFETY")),
            (GOOGLE, self.google, google_result({"text": "secret"})),
            (GOOGLE, self.google, google_result({"thought": True, **GOOGLE_IMAGE})),
            (GOOGLE, self.google, google_result({"inlineData": {"mimeType": "audio/ogg", "data": IMAGE}})),
        ):
            with self.subTest(payload=payload), patch(target, return_value=response(payload)) as opened:
                with self.assertRaises(ProviderError) as error:
                    provider.generate_image("secret", aspect_ratio="2:3")
                self.assertNotIn("secret", str(error.exception))
                self.assertEqual(opened.call_count, 1)

    def test_failures_are_bounded_sanitized_and_never_retried(self):
        for target, provider in ((OPENAI, self.openai), (GOOGLE, self.google)):
            with patch("meetcute_designer.image_requests.MAX_RESPONSE_BYTES", 50), \
                    patch(target, return_value=io.BytesIO(b"x" * 51)):
                with self.assertRaisesRegex(ProviderError, "too large"):
                    provider.generate_image("Sprite", aspect_ratio="1:2")
            for exc, kind in ((http_error(401, b'{"error":{"message":"secret"}}'), "auth"),
                              (http_error(400), "model"), (http_error(429), "rate_limit"),
                              (URLError("secret"), "offline"), (TimeoutError("secret"), "server")):
                with self.subTest(target=target, exc=exc), patch(target, side_effect=exc) as opened:
                    with self.assertRaises(ProviderError) as error:
                        provider.generate_image("secret", aspect_ratio="2:3")
                    self.assertEqual(error.exception.kind, kind)
                    self.assertNotIn("secret", str(error.exception))
                    self.assertEqual(opened.call_count, 1)

    def test_stop_aborts_image_http_and_releases_handle(self):
        for target, provider in ((OPENAI, self.openai), (GOOGLE, self.google)):
            class StoppingResponse(io.BytesIO):
                def read(self, limit):
                    provider.abort()
                    return super().read(limit)

            reply = StoppingResponse(b"{}")
            with self.subTest(target=target), patch(target, return_value=reply):
                with self.assertRaises(StreamCancelled):
                    provider.generate_image("Sprite", aspect_ratio="1:2")
                self.assertTrue(reply.closed)
                self.assertIsNone(provider._active_handle)
