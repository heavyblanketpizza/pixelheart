"""Behavioral tests for the Google Gemini REST provider (Gemini 4 Neon · XHIGH thinking)."""
import io
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from meetcute_designer.google_provider import (
    DEFAULT_MODEL,
    DEFAULT_THINKING_LEVEL,
    SKIP_THOUGHT_SIGNATURE,
    GoogleProvider,
    detected_google_env_var,
    google_error,
    google_reply,
    google_request_body,
    normalize_thinking_level,
    resolve_google_api_key,
)
from meetcute_designer.providers import ProviderError, StreamCancelled, Text, ToolCall, ToolResult, Turn
from meetcute_designer.tools import tool_specs
from tests.test_designer_providers import FakeResponse, FakeStream


def sse_chunk(payload: dict) -> str:
    return "data: " + json.dumps(payload) + "\n\n"


def google_http_error(code: int, message: str = "", status: str = "") -> HTTPError:
    body = json.dumps({"error": {"code": code, "message": message, "status": status}}).encode("utf-8")
    return HTTPError(
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-4-neon:streamGenerateContent?alt=sse",
        code,
        "err",
        {},
        io.BytesIO(body),
    )


class GoogleProviderTests(unittest.TestCase):
    def setUp(self):
        self.provider = GoogleProvider(model=DEFAULT_MODEL, api_key="AIza-test-key", thinking_level=DEFAULT_THINKING_LEVEL)

    def test_defaults_and_thinking_level_normalization(self):
        self.assertEqual(DEFAULT_MODEL, "gemini-4-neon")
        self.assertEqual(DEFAULT_THINKING_LEVEL, "XHIGH")
        self.assertEqual(self.provider.label, "gemini-4-neon (XHigh)")
        self.assertEqual(normalize_thinking_level("xhigh"), "XHIGH")
        self.assertEqual(normalize_thinking_level("highest"), "XHIGH")
        self.assertEqual(normalize_thinking_level("high"), "HIGH")
        self.assertEqual(normalize_thinking_level("medium"), "MEDIUM")
        self.assertEqual(normalize_thinking_level("low"), "LOW")
        self.assertEqual(normalize_thinking_level("nonsense"), "XHIGH")
        self.assertEqual(GoogleProvider(model="models/gemini-4-neon", api_key="k").model, "gemini-4-neon")

    def test_api_key_resolution_priority(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_google_api_key(""), ("", ""))
            self.assertEqual(detected_google_env_var(), "")
            self.assertEqual(resolve_google_api_key(" direct "), ("direct", "settings"))
        with patch.dict(os.environ, {"GOOGLE_API_KEY": "from-google"}, clear=True):
            self.assertEqual(resolve_google_api_key(""), ("from-google", "GOOGLE_API_KEY"))
            self.assertEqual(detected_google_env_var(), "GOOGLE_API_KEY")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "from-gemini", "GOOGLE_API_KEY": "from-google"}, clear=True):
            self.assertEqual(resolve_google_api_key(""), ("from-gemini", "GEMINI_API_KEY"))
            self.assertEqual(detected_google_env_var(), "GEMINI_API_KEY")
            self.assertEqual(resolve_google_api_key("explicit"), ("explicit", "settings"))

    def test_request_body_uses_xhigh_thinking_and_parameters_json_schema(self):
        turns = [
            Turn("user", [Text("<current character>\nName: Mira"), Text("Design her gifts")]),
            Turn(
                "assistant",
                [ToolCall("fc_1", "search_items", {"query": "honey", "category": None})],
                raw={
                    "provider": "google",
                    "parts": [
                        {
                            "functionCall": {"id": "fc_1", "name": "search_items", "args": {"query": "honey", "category": None}},
                            "thoughtSignature": "OPAQUE_SIG_1",
                        }
                    ],
                    "native_call_ids": ["fc_1"],
                },
            ),
            Turn("user", [ToolResult("fc_1", "340 · Honey · Artisan Goods", False)]),
        ]
        body = google_request_body("gemini-4-neon", "SYSTEM_PROMPT", tool_specs(), turns, thinking_level="XHIGH")
        self.assertEqual(body["systemInstruction"], {"parts": [{"text": "SYSTEM_PROMPT"}]})
        thinking = body["generationConfig"]["thinkingConfig"]
        self.assertEqual(thinking["thinkingLevel"], "XHIGH")
        self.assertIs(thinking["includeThoughts"], True)
        self.assertNotIn("thinkingBudget", thinking)
        declarations = body["tools"][0]["functionDeclarations"]
        self.assertEqual(len(declarations), len(tool_specs()))
        self.assertEqual(declarations[0]["parametersJsonSchema"], tool_specs()[0].input_schema)
        self.assertEqual(body["toolConfig"], {"functionCallingConfig": {"mode": "AUTO"}})

        # Verify contents preserve thoughtSignature verbatim and map functionResponse id+name
        self.assertEqual(body["contents"][0]["role"], "user")
        self.assertEqual(body["contents"][1]["role"], "model")
        self.assertEqual(body["contents"][1]["parts"][0]["thoughtSignature"], "OPAQUE_SIG_1")
        self.assertEqual(body["contents"][2]["role"], "user")
        self.assertEqual(
            body["contents"][2]["parts"][0],
            {
                "functionResponse": {
                    "id": "fc_1",
                    "name": "search_items",
                    "response": {"output": "340 · Honey · Artisan Goods"},
                }
            },
        )

    def test_foreign_provider_turn_gets_migration_signature_and_error_tool_response(self):
        turns = [
            Turn("user", [Text("Hi")]),
            Turn(
                "assistant",
                [Text("Checking."), ToolCall("a1", "read_character", {"section": "full"}), ToolCall("a2", "list_places", {})],
                raw={"provider": "anthropic", "content": []},
            ),
            Turn("user", [ToolResult("a1", "bad input", True), ToolResult("a2", "Town", False)]),
        ]
        body = google_request_body("gemini-4-neon", "S", [], turns)
        model_parts = body["contents"][1]["parts"]
        self.assertEqual(model_parts[0], {"text": "Checking."})
        # Parallel function calls: first functionCall gets skip sentinel, second does not
        self.assertEqual(model_parts[1]["thoughtSignature"], SKIP_THOUGHT_SIGNATURE)
        self.assertNotIn("thoughtSignature", model_parts[2])
        fn_responses = body["contents"][2]["parts"]
        self.assertEqual(fn_responses[0]["functionResponse"]["response"], {"error": "bad input"})
        self.assertEqual(fn_responses[1]["functionResponse"]["response"], {"output": "Town"})

    def test_complete_streams_answer_hides_thoughts_and_preserves_parallel_tool_signatures(self):
        stream = FakeStream([
            sse_chunk({"candidates": [{"content": {"role": "model", "parts": [{"thought": True, "text": "Plan gifts..."}]}}]}),
            sse_chunk({"candidates": [{"content": {"role": "model", "parts": [{"text": "Let me "}]}}]}),
            sse_chunk({"candidates": [{"content": {"role": "model", "parts": [{"text": "check."}]}}]}),
            sse_chunk({
                "candidates": [{
                    "content": {
                        "role": "model",
                        "parts": [
                            {
                                "functionCall": {"id": "g1", "name": "search_items", "args": {"query": "tea", "category": None}},
                                "thoughtSignature": "SIG_PARALLEL_FIRST",
                            },
                            {
                                "functionCall": {"id": "g2", "name": "list_places", "args": {}},
                            },
                        ],
                    },
                    "finishReason": "STOP",
                }],
                "usageMetadata": {
                    "promptTokenCount": 120,
                    "candidatesTokenCount": 40,
                    "thoughtsTokenCount": 850,
                    "totalTokenCount": 1010,
                },
            }),
        ])
        heard_text = []
        heard_thoughts = []
        with patch("meetcute_designer.google_provider.urlopen", return_value=stream) as opened:
            reply = self.provider.complete(
                system="SYS",
                tools=tool_specs(),
                turns=[Turn("user", [Text("Plan tea gifts")])],
                on_text=heard_text.append,
                on_thinking=heard_thoughts.append,
            )

        req = opened.call_args.args[0]
        self.assertEqual(
            req.full_url,
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-4-neon:streamGenerateContent?alt=sse",
        )
        # API key stays in header, never in URL
        self.assertEqual(req.headers.get("X-goog-api-key"), "AIza-test-key")
        self.assertNotIn("AIza-test-key", req.full_url)
        self.assertEqual([p for p in heard_text if p], ["Let me ", "check."])
        self.assertEqual(heard_thoughts, ["Plan gifts..."])
        self.assertEqual(
            reply.content,
            [
                Text("Let me check."),
                ToolCall("g1", "search_items", {"query": "tea", "category": None}),
                ToolCall("g2", "list_places", {}),
            ],
        )
        self.assertEqual(reply.stop, "tool_use")
        self.assertEqual(reply.usage, {"input_tokens": 120, "output_tokens": 40, "thought_tokens": 850, "total_tokens": 1010})
        self.assertTrue(stream.closed)

        # Replay preserves thoughtSignature on first parallel function call
        raw_parts = reply.raw["parts"]
        self.assertEqual(raw_parts[1]["thoughtSignature"], "SIG_PARALLEL_FIRST")
        self.assertNotIn("thoughtSignature", raw_parts[2])
        self.assertEqual(reply.raw["native_call_ids"], ["g1", "g2"])

    def test_multiline_sse_json_and_synthetic_call_id_omits_id_in_function_response(self):
        pretty = json.dumps({
            "candidates": [{
                "content": {
                    "role": "model",
                    "parts": [{"functionCall": {"name": "list_places", "args": {}}, "thoughtSignature": "SIG_NO_ID"}],
                },
                "finishReason": "STOP",
            }]
        }, indent=2)
        sse_lines = [f"data: {line}\n" for line in pretty.splitlines()] + ["\n"]
        with patch("meetcute_designer.google_provider.urlopen", return_value=FakeStream(sse_lines)):
            reply = self.provider.complete(system="S", tools=tool_specs(), turns=[Turn("user", [Text("hi")])])
        self.assertEqual(reply.content, [ToolCall("call_0", "list_places", {})])
        self.assertEqual(reply.raw["native_call_ids"], [])
        next_body = google_request_body(
            "gemini-4-neon",
            "S",
            tool_specs(),
            [
                Turn("user", [Text("hi")]),
                Turn("assistant", reply.content, raw=reply.raw),
                Turn("user", [ToolResult("call_0", "Town · Pelican Town")]),
            ],
        )
        self.assertNotIn("id", next_body["contents"][2]["parts"][0]["functionResponse"])
        self.assertEqual(next_body["contents"][1]["parts"][0]["thoughtSignature"], "SIG_NO_ID")

    def test_cancel_mid_thinking_closes_stream_immediately(self):
        stream = FakeStream([
            sse_chunk({"candidates": [{"content": {"role": "model", "parts": [{"thought": True, "text": "deep reasoning"}]}}]}),
            sse_chunk({"candidates": [{"content": {"role": "model", "parts": [{"text": "Answer"}]}}]}),
        ])

        def cancel_on_any(piece):
            raise StreamCancelled()

        with patch("meetcute_designer.google_provider.urlopen", return_value=stream):
            with self.assertRaises(StreamCancelled):
                self.provider.complete(system="S", tools=[], turns=[Turn("user", [Text("hi")])], on_text=cancel_on_any)
        self.assertTrue(stream.closed)

    def test_length_and_refusal_reasons(self):
        cut = google_reply({"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "Half"}]}}]}, "gemini-4-neon")
        self.assertEqual((cut.stop, cut.content), ("length", [Text("Half")]))

        blocked = google_reply({"promptFeedback": {"blockReason": "SAFETY"}}, "gemini-4-neon")
        self.assertEqual(blocked.stop, "refusal")
        self.assertIn("safety", blocked.detail.lower())

        malformed = google_reply({"candidates": [{"finishReason": "MALFORMED_FUNCTION_CALL", "content": {"parts": []}}]}, "gemini-4-neon")
        self.assertEqual(malformed.stop, "refusal")
        self.assertIn("tool call", malformed.detail.lower())

    def test_check_uses_get_model_and_reports_thinking_level(self):
        with patch("meetcute_designer.google_provider.urlopen", return_value=FakeResponse({"displayName": "Gemini 4 Neon"})) as opened:
            msg = self.provider.check()
        req = opened.call_args.args[0]
        self.assertEqual(req.get_method(), "GET")
        self.assertEqual(req.full_url, "https://generativelanguage.googleapis.com/v1beta/models/gemini-4-neon")
        self.assertEqual(opened.call_args.kwargs["timeout"], 10.0)
        self.assertEqual(msg, "Connected to Google Gemini · Gemini 4 Neon · Highest (XHigh) thinking")

    def test_error_classification_and_missing_key(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ProviderError) as missing:
                GoogleProvider(model="gemini-4-neon", api_key="").check()
        self.assertEqual(missing.exception.kind, "auth")

        cases = [
            (google_http_error(400, "API key not valid.", "INVALID_ARGUMENT"), "auth"),
            (google_http_error(400, "Unsupported thinkingLevel", "INVALID_ARGUMENT"), "model"),
            (google_http_error(403, "This model requires billing enabled.", "PERMISSION_DENIED"), "auth"),
            (google_http_error(404, "models/foo is not found", "NOT_FOUND"), "model"),
            (google_http_error(429, "Quota exceeded", "RESOURCE_EXHAUSTED"), "rate_limit"),
            (google_http_error(500, "Internal error", "INTERNAL"), "server"),
            (URLError("offline"), "offline"),
            (TimeoutError(), "server"),
        ]
        for exc, expected_kind in cases:
            err = google_error(exc, "gemini-4-neon", timeout=10.0)
            self.assertEqual(err.kind, expected_kind, f"{exc} -> {err.kind} ({err.message})")
            if hasattr(exc, "close"):
                exc.close()

        billing_exc = google_http_error(403, "Requires paid billing account.", "PERMISSION_DENIED")
        billing_err = google_error(billing_exc, "gemini-4-neon")
        billing_exc.close()
        self.assertIn("billing", billing_err.message.lower())

    def test_tool_result_name_fallback_when_call_meta_lacks_id(self):
        body = google_request_body(
            "gemini-4-neon",
            "S",
            tool_specs(),
            [Turn("user", [ToolResult("orphan_1", "340 · Honey", False, name="search_items")])],
        )
        fn_resp = body["contents"][0]["parts"][0]["functionResponse"]
        self.assertEqual(fn_resp["name"], "search_items")
        self.assertEqual(fn_resp["response"], {"output": "340 · Honey"})
        self.assertNotIn("id", fn_resp)

    def test_abort_closes_active_http_response_and_raises_stream_cancelled(self):
        class AbortableStream(FakeStream):
            def __init__(self, lines, provider):
                super().__init__(lines)
                self._provider = provider
                self.close_calls = 0

            def close(self):
                self.close_calls += 1
                self.closed = True

            def __iter__(self):
                yield self._lines.pop(0)
                self._provider.abort()
                if self.closed:
                    raise OSError("closed by abort")
                yield from self._lines

        stream = AbortableStream([
            sse_chunk({"candidates": [{"content": {"role": "model", "parts": [{"thought": True, "text": "thinking"}]}}]}),
            sse_chunk({"candidates": [{"content": {"role": "model", "parts": [{"text": "never"}]}}]}),
        ], self.provider)

        with patch("meetcute_designer.google_provider.urlopen", return_value=stream):
            with self.assertRaises(StreamCancelled):
                self.provider.complete(system="S", tools=[], turns=[Turn("user", [Text("hi")])])
        self.assertGreaterEqual(stream.close_calls, 1)
        self.assertTrue(stream.closed)

    def test_live_abort_unblocks_mid_stream_and_pre_header_without_blocking_caller(self):
        import threading
        import time
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        gate = threading.Event()
        got_first = threading.Event()
        pre_received = threading.Event()

        class SlowHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                if "preheader" in self.path:
                    pre_received.set()
                    gate.wait(5)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b'data: {"candidates":[{"content":{"parts":[{"text":"hi"}]}}]}\n\n')
                self.wfile.flush()
                gate.wait(5)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            provider = GoogleProvider(api_key="AIzaTest", base_url=base, timeout=3.0)
            outcomes: list[str] = []

            def run_stream():
                try:
                    provider.complete(
                        system="", tools=[], turns=[],
                        on_text=lambda chunk: got_first.set() if chunk else None,
                    )
                except Exception as exc:
                    outcomes.append(type(exc).__name__)

            worker = threading.Thread(target=run_stream)
            worker.start()
            self.assertTrue(got_first.wait(2.0))
            time.sleep(0.05)
            started = time.monotonic()
            provider.abort()
            abort_elapsed = time.monotonic() - started
            worker.join(1.5)
            self.assertLess(abort_elapsed, 0.5)
            self.assertEqual(outcomes, ["StreamCancelled"])

            pre_provider = GoogleProvider(api_key="AIzaTest", model="preheader", base_url=base, timeout=3.0)
            pre_outcomes: list[str] = []

            def run_pre():
                try:
                    pre_provider.complete(system="", tools=[], turns=[])
                except Exception as exc:
                    pre_outcomes.append(type(exc).__name__)

            pre_worker = threading.Thread(target=run_pre)
            pre_worker.start()
            self.assertTrue(pre_received.wait(2.0))
            time.sleep(0.05)
            started = time.monotonic()
            pre_provider.abort()
            pre_abort_elapsed = time.monotonic() - started
            pre_worker.join(1.5)
            self.assertLess(pre_abort_elapsed, 0.5)
            self.assertEqual(pre_outcomes, ["StreamCancelled"])
        finally:
            gate.set()
            server.shutdown()
            server.server_close()

    def test_invalid_api_key_characters_rejected_without_leaking_secret(self):
        for bad_key, secret in (
            ("AIzaSECRET_KEY_12345\nEvil: header", "AIzaSECRET"),
            ("AIza🔑NonLatin", "AIza"),
        ):
            provider = GoogleProvider(api_key=bad_key, base_url="http://127.0.0.1:1")
            with self.assertRaises(ProviderError) as ctx:
                provider.check()
            self.assertEqual(ctx.exception.kind, "auth")
            self.assertNotIn(secret, ctx.exception.message)

    def test_array_wrapped_http_error_and_sse_prompt_refusal_and_html_check(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import threading
        from meetcute_designer.google_provider import _join_google_stream, google_error

        for body, expected_kind in (
            (b'[{"error":{"code":400,"message":"API key not valid.","status":"INVALID_ARGUMENT"}}]', "auth"),
            (b'[{"error":{"code":400,"message":"Thinking level XHIGH is not supported.","status":"INVALID_ARGUMENT"}}]', "model"),
        ):
            err = HTTPError("https://example.invalid", 400, "Bad Request", {}, io.BytesIO(body))
            try:
                pe = google_error(err, "gemini-4-neon")
            finally:
                err.close()
            self.assertEqual(pe.kind, expected_kind)

        sse = [b'data: {"promptFeedback":{"blockReason":"SAFETY"},"usageMetadata":{"promptTokenCount":10}}\n', b"\n"]
        reply = google_reply(_join_google_stream(sse, on_text=lambda _x: None), "gemini-4-neon")
        self.assertEqual(reply.stop, "refusal")
        self.assertIn("safety", reply.detail.lower())

        class HtmlHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html><body>Captive Portal</body></html>")

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), HtmlHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            provider = GoogleProvider(api_key="AIzaTest", base_url=f"http://127.0.0.1:{server.server_address[1]}")
            with self.assertRaises(ProviderError) as ctx:
                provider.check()
            self.assertEqual(ctx.exception.kind, "server")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
