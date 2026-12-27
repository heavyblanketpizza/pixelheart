"""OpenAI Responses requests and designer tool calls, without network access."""
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import URLError

from meetcute_core.projects import new_project
from meetcute_designer.openai_provider import (
    OpenAIProvider, openai_error, openai_reply, openai_request_body, resolve_openai_api_key,
)
from meetcute_designer.providers import ProviderError, StreamCancelled, Text, ToolCall, ToolResult, Turn
from meetcute_designer.session import DesignerSession
from meetcute_designer.tools import tool_specs
from tests.designer_support import NULL_IDENTITY
from tests.test_designer_providers import FakeResponse, FakeStream, http_error
from tests.test_designer_session import MemoryPort, events_of


OPEN = "meetcute_designer.openai_provider.urlopen"


def event(kind, **kwargs):
    return "data: " + json.dumps({"type": kind, **kwargs}) + "\n\n"


def message(text, phase="final_answer"):
    return {"type": "message", "role": "assistant", "phase": phase,
            "content": [{"type": "output_text", "text": text}]}


class OpenAIProviderTests(unittest.TestCase):
    def setUp(self):
        self.provider = OpenAIProvider(model="test-model", api_key="sk-test")

    def test_api_key_priority_and_non_generating_check(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": " from-env "}, clear=True):
            self.assertEqual(resolve_openai_api_key(" provided "), "provided")
            provider = OpenAIProvider(model="test/model")
        with patch(OPEN, return_value=FakeResponse({"id": "test/model"})) as opened:
            self.assertEqual(provider.check(), "Connected to OpenAI · test/model")
        request = opened.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.full_url, "https://api.openai.com/v1/models/test%2Fmodel")
        self.assertEqual(request.get_header("Authorization"), "Bearer from-env")
        self.assertEqual(opened.call_args.kwargs["timeout"], 10.0)

        with patch.dict(os.environ, {}, clear=True), patch(OPEN) as opened:
            for key in ("", "invalid\nheader"):
                with self.assertRaises(ProviderError) as caught:
                    OpenAIProvider(model="test", api_key=key).check()
                self.assertEqual(caught.exception.kind, "auth")
            opened.assert_not_called()

    def test_session_streams_and_replays_encrypted_reasoning_and_function_calls(self):
        output = [
            {"type": "reasoning", "encrypted_content": "opaque", "summary": []},
            message("Checking.", "commentary"),
            {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "set_identity",
             "arguments": json.dumps({**NULL_IDENTITY, "name": "Mira"})},
        ]
        stream = FakeStream([
            "event: response.output_item.added\n",
            event("response.output_item.added", item={"type": "reasoning"}),
            event("response.reasoning_summary_text.delta", delta="private"),
            event("response.output_text.delta", delta="Checking."),
            event("response.completed", response={"status": "completed", "output": output}),
        ])
        final = FakeResponse({"status": "completed", "output": [message("Done.")]})
        port = MemoryPort(new_project())
        with patch(OPEN, side_effect=[stream, final]) as opened:
            events = events_of(DesignerSession(self.provider, port), "Name her Mira")
        self.assertTrue(stream.closed and final.closed)
        self.assertEqual(events[:2], [("thinking", ""), ("assistant_delta", "Checking.")])
        self.assertEqual(events[-2:], [("assistant", "Done."), ("done", None)])
        self.assertEqual(port.document["character"]["name"], "Mira")

        first, second = [call.args[0] for call in opened.call_args_list]
        self.assertEqual(first.full_url, "https://api.openai.com/v1/responses")
        self.assertEqual(first.get_header("Authorization"), "Bearer sk-test")
        request = json.loads(first.data)
        self.assertIs(request["store"], False)
        self.assertIs(request["stream"], True)
        self.assertNotIn("reasoning", request)
        self.assertEqual(request["input"][-1], {"role": "user", "content": "Name her Mira"})
        self.assertEqual(request["tools"][0]["parameters"], tool_specs()[0].input_schema)
        following = json.loads(second.data)["input"]
        self.assertEqual(following[-4:-1], output)
        self.assertEqual(following[-1]["type"], "function_call_output")
        self.assertEqual(following[-1]["call_id"], "call_1")

    def test_effort_and_foreign_turn_translation(self):
        self.assertEqual(self.provider.label, "test-model")
        self.provider.thinking_level = "HIGH"
        self.assertEqual(self.provider.label, "test-model (High)")
        turns = [
            Turn("assistant", [Text("Looking."), ToolCall("t", "list_places", {})], raw={"provider": "google"}),
            Turn("user", [ToolResult("t", "Town")]),
        ]
        with patch(OPEN, return_value=FakeResponse({"status": "completed", "output": [message("OK")]})) as opened:
            self.provider.complete(system="S", tools=[], turns=turns)
        body = json.loads(opened.call_args.args[0].data)
        self.assertEqual(body["reasoning"], {"effort": "high"})
        self.assertEqual(body["input"][1], {"type": "function_call", "call_id": "t",
                                            "name": "list_places", "arguments": "{}"})
        self.assertEqual(body["input"][2], {"type": "function_call_output", "call_id": "t", "output": "Town"})
        self.assertEqual(openai_request_body("test", "S", [], [], thinking_level="NONE")["reasoning"],
                         {"effort": "none"})

    def test_invalid_arguments_and_incomplete_calls_cannot_be_applied(self):
        call = {"type": "function_call", "name": "set_identity", "call_id": "a", "arguments": "{bad"}
        reply = openai_reply({"status": "completed", "output": [call]}, "test")
        self.assertEqual(reply.content, [ToolCall("a", "set_identity", {"_invalid_json": "{bad"})])
        reply = openai_reply({"status": "incomplete", "output": [message("Part"), call]}, "test")
        self.assertEqual((reply.stop, reply.content), ("length", [Text("Part")]))
        refusal = {"type": "message", "content": [{"type": "refusal", "refusal": "Declined."}]}
        reply = openai_reply({"status": "completed", "output": [refusal]}, "test")
        self.assertEqual((reply.stop, reply.detail), ("refusal", "Declined."))

    def test_cancel_and_unfinished_streams_close_without_executing_tools(self):
        first = event("response.output_text.delta", delta="Checking")
        for cancel in (True, False):
            stream = FakeStream([first, event("response.output_item.done", item={"type": "function_call"})])
            with self.subTest(cancel=cancel), patch(OPEN, return_value=stream):
                with self.assertRaises(StreamCancelled if cancel else ProviderError):
                    self.provider.complete(system="S", tools=[], turns=[],
                                           on_text=lambda _: self.provider.abort() if cancel else None)
                self.assertTrue(stream.closed)

    def test_failures_are_actionable_and_hide_credentials(self):
        for exc, kind in (
            (http_error(401, b'{"error":{"message":"invalid key sk-test"}}'), "auth"),
            (http_error(400, b'{"error":{"param":"reasoning.effort"}}'), "model"),
            (http_error(400, b'{"error":{"param":"tools"}}'), "no_tools"),
            (http_error(404), "model"), (http_error(429), "rate_limit"),
            (URLError("offline"), "offline"), (TimeoutError(), "server"),
        ):
            error = openai_error(exc, "test")
            self.assertEqual(error.kind, kind)
            self.assertNotIn("sk-test", error.message)
        stream = FakeStream([event("response.failed", response={"error": {"code": "rate_limit_exceeded"}})])
        with patch(OPEN, return_value=stream), self.assertRaises(ProviderError) as caught:
            self.provider.complete(system="S", tools=[], turns=[])
        self.assertEqual(caught.exception.kind, "rate_limit")
