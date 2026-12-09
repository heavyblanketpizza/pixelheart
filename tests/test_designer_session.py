"""The designer's turn loop: context, tool calls, receipts, limits and cancel."""
from copy import deepcopy
import unittest

from meetcute_core.projects import new_project
from meetcute_designer.prompts import CONTEXT_HEADING, SYSTEM_PROMPT, context_block
from meetcute_designer.providers import STREAM_RESET, ProviderError, Reply, Text, ToolCall, ToolResult
from meetcute_designer.session import DesignerSession, EMPTY_REPLY_NOTICE, Limits, PROJECT_CHANGED, PortClosed
from meetcute_designer.tools import tool_specs
from tests.designer_support import NULL_IDENTITY, ScriptedProvider, text_reply, tool_reply


class MemoryPort:
    def __init__(self, document):
        self.document = document
        self.applied = []

    def snapshot(self):
        return deepcopy(self.document)

    def apply(self, document, receipt):
        self.document = document
        self.applied.append(receipt)


def events_of(session, text):
    events = []
    session.run_turn(text, lambda kind, payload: events.append((kind, payload)))
    return events


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.port = MemoryPort(new_project())

    def test_text_reply_finishes_with_context_block_first(self):
        provider = ScriptedProvider([text_reply("Tell me about them.")])
        session = DesignerSession(provider, self.port)
        self.assertEqual(events_of(session, "A beekeeper"), [("assistant", "Tell me about them."), ("done", None)])
        system, tools, turns = provider.calls[0]
        self.assertEqual(system, SYSTEM_PROMPT)
        self.assertEqual([spec.name for spec in tools], [spec.name for spec in tool_specs()])
        self.assertEqual(turns[0].content[0].text, context_block(self.port.document))
        self.assertEqual(turns[0].content[1].text, "A beekeeper")

    def test_prompt_teaches_only_portrait_codes_the_app_knows(self):
        for code in ("$h", "$s", "$l", "$a", "$u"):
            self.assertIn(code, SYSTEM_PROMPT)
        self.assertNotIn("$n", SYSTEM_PROMPT)

    def test_tool_call_applies_receipt_and_batches_results(self):
        call_a = ToolCall("1", "set_identity", {**NULL_IDENTITY, "name": "Mira"})
        call_b = ToolCall("2", "set_identity", {**NULL_IDENTITY, "home_map": "9 bad"})
        provider = ScriptedProvider([tool_reply(call_a, call_b, text="Working."), text_reply("Done.")])
        session = DesignerSession(provider, self.port)
        events = events_of(session, "go")
        self.assertEqual(events[0], ("assistant", "Working."))
        self.assertEqual(events[1], ("tool_start", "set_identity"))
        self.assertEqual(events[2][0], "receipt")
        self.assertEqual(events[2][1]["title"], "Updated About them")
        self.assertEqual(events[3], ("tool_start", "set_identity"))
        self.assertEqual(events[-2:], [("assistant", "Done."), ("done", None)])
        self.assertEqual(self.port.document["character"]["name"], "Mira")
        results = provider.calls[1][2][-1].content
        self.assertEqual([(r.id, r.is_error) for r in results], [("1", False), ("2", True)])
        self.assertIn("Start the map ID with a letter", results[1].content)
        self.assertEqual(provider.calls[1][2][-2].raw, None)

    def test_hand_edits_show_in_next_context_block(self):
        provider = ScriptedProvider([text_reply("ok"), text_reply("ok")])
        session = DesignerSession(provider, self.port)
        events_of(session, "one")
        self.port.document["character"]["name"] = "Edited"
        events_of(session, "two")
        self.assertIn("Name: Edited", provider.calls[1][2][-1].content[0].text)
        # Historical turn drops stale context snapshot instead of duplicating 10KB per turn.
        self.assertEqual([b.text for b in provider.calls[1][2][0].content], ["one"])
        self.assertFalse(any(isinstance(b, Text) and b.text.startswith(CONTEXT_HEADING) for b in provider.calls[1][2][0].content))

    def test_repeated_failures_stop_with_notice(self):
        bad = ToolCall("x", "set_identity", {**NULL_IDENTITY, "home_map": "9 bad"})
        provider = ScriptedProvider([tool_reply(bad), tool_reply(bad), tool_reply(bad), text_reply("never")])
        session = DesignerSession(provider, self.port)
        events = events_of(session, "go")
        self.assertEqual(events[-2][0], "notice")
        self.assertTrue(events[-2][1].startswith("I couldn't make that change. "))
        self.assertEqual(len(provider.calls), 3)
        self._assert_balanced(session.turns)

    def test_tool_budget_notice(self):
        call = ToolCall("x", "read_character", {})
        provider = ScriptedProvider([tool_reply(*[call] * 12), tool_reply(*[call] * 12), tool_reply(call), text_reply("Next turn ok.")])
        session = DesignerSession(provider, self.port)
        events = events_of(session, "go")
        self.assertIn(("notice", "That's a lot of changes for one turn. Tell me what to do next."), events)
        self.assertEqual(len(provider.calls), 2)
        self._assert_balanced(session.turns)
        # Next user turn remains valid alternating user/assistant history.
        provider.replies = [text_reply("Continuing!")]
        next_events = events_of(session, "continue")
        self.assertEqual(next_events, [("assistant", "Continuing!"), ("done", None)])
        self._assert_balanced(session.turns)

    def test_length_refusal_and_invalid_json(self):
        self.assertIn(("notice", "The reply was cut short. Ask me to continue."),
                      events_of(DesignerSession(ScriptedProvider([Reply([Text("partial")], "length")]), self.port), "go"))
        self.assertIn(("notice", "Declined: no."),
                      events_of(DesignerSession(ScriptedProvider([Reply([], "refusal", detail="Declined: no.")]), self.port), "go"))
        provider = ScriptedProvider([tool_reply(ToolCall("j", "set_gifts", {"_invalid_json": "{oops"})), text_reply("ok")])
        events_of(DesignerSession(provider, self.port), "go")
        result = provider.calls[1][2][-1].content[0]
        self.assertTrue(result.is_error)
        self.assertEqual(result.content, "The tool input wasn't valid JSON. Send it again.")

    def test_stop_drops_a_pending_replys_tool_calls(self):
        session = None
        call = ToolCall("x", "set_identity", {**NULL_IDENTITY, "name": "Mira"})
        provider = ScriptedProvider([tool_reply(call, text="Working."), text_reply("never")],
                                    on_call=lambda p: session.cancel() if len(p.calls) == 1 else None)
        session = DesignerSession(provider, self.port)
        events = events_of(session, "go")
        self.assertEqual(events, [("assistant", "Working."), ("notice", "Stopped"), ("done", None)])
        self.assertEqual(self.port.document["character"]["name"], "New character")
        self.assertEqual(session.turns[-1].content, [Text("Working.")])

    def test_apply_failure_becomes_an_error_event(self):
        class BrokenPort(MemoryPort):
            def apply(self, document, receipt):
                raise RuntimeError("boom")

        provider = ScriptedProvider([tool_reply(ToolCall("1", "set_identity", {**NULL_IDENTITY, "name": "Mira"})), text_reply("never")])
        session = DesignerSession(provider, BrokenPort(new_project()))
        events = events_of(session, "go")
        self.assertEqual(events[-2:], [("error", "Something went wrong in the designer (RuntimeError). Undo if anything looks off."), ("done", None)])
        self.assertEqual(session.turns, [])

    def test_cancel_between_calls_and_provider_error(self):
        session = None
        provider = ScriptedProvider([tool_reply(ToolCall("x", "read_character", {})), text_reply("never")],
                                    on_call=lambda p: session.cancel() if len(p.calls) == 1 else None)
        session = DesignerSession(provider, self.port)
        events = events_of(session, "go")
        self.assertEqual(events[-2:], [("notice", "Stopped"), ("done", None)])
        self.assertEqual(len(provider.calls), 1)
        failing = DesignerSession(ScriptedProvider([ProviderError("auth", "bad key")]), self.port)
        self.assertEqual(events_of(failing, "go"), [("error", "bad key"), ("done", None)])
        self.assertEqual(failing.turns, [])

    def test_words_arrive_before_the_full_reply(self):
        provider = ScriptedProvider([text_reply("Tell me about them.")], stream=True)
        events = events_of(DesignerSession(provider, self.port), "A beekeeper")
        self.assertEqual(events, [("assistant_delta", "Tell "), ("assistant_delta", "me "), ("assistant_delta", "about "),
                                  ("assistant_delta", "them."), ("assistant", "Tell me about them."), ("done", None)])

    def test_stop_mid_stream_keeps_the_words_so_far(self):
        session = None
        provider = ScriptedProvider([tool_reply(ToolCall("x", "read_character", {}), text="Tell me about them."), text_reply("never")],
                                    stream=True, on_fragment=lambda p, fragment: session.cancel() if fragment == "about " else None)
        session = DesignerSession(provider, self.port)
        events = events_of(session, "go")
        self.assertEqual(events, [("assistant_delta", "Tell "), ("assistant_delta", "me "), ("assistant", "Tell me "),
                                  ("notice", "Stopped"), ("done", None)])
        self.assertEqual((session.turns[-1].role, session.turns[-1].content), ("assistant", [Text("Tell me ")]))
        self.assertEqual(len(provider.calls), 1)

    def test_provider_error_mid_stream_clears_the_turn(self):
        def drop(provider, fragment):
            if fragment == "me":
                raise ProviderError("offline", "dropped")

        provider = ScriptedProvider([text_reply("Tell me")], stream=True, on_fragment=drop)
        session = DesignerSession(provider, self.port)
        self.assertEqual(events_of(session, "go"), [("assistant_delta", "Tell "), ("error", "dropped"), ("done", None)])
        self.assertEqual(session.turns, [])

    def _assert_balanced(self, turns):
        for idx, turn in enumerate(turns):
            expected_role = "user" if idx % 2 == 0 else "assistant"
            self.assertEqual(turn.role, expected_role, f"turn {idx} has role {turn.role!r}")
        if turns:
            self.assertEqual(turns[-1].role, "assistant")
        for idx, turn in enumerate(turns):
            if turn.role == "assistant":
                call_ids = [b.id for b in turn.content if isinstance(b, ToolCall)]
                if call_ids:
                    self.assertLess(idx + 1, len(turns))
                    result_ids = [b.id for b in turns[idx + 1].content if isinstance(b, ToolResult)]
                    self.assertEqual(result_ids, call_ids)

    def test_turns_stay_balanced_after_empty_cancel_refusal_length_and_mid_batch_cancel(self):
        # Empty refusal / empty length
        for reply in (Reply([], "refusal", detail="Nope"), Reply([], "length")):
            session = DesignerSession(ScriptedProvider([reply]), self.port)
            events_of(session, "go")
            self._assert_balanced(session.turns)

        # StreamCancelled before any text arrives
        session = None
        provider = ScriptedProvider([text_reply("Hello")], stream=True,
                                    on_fragment=lambda p, frag: session.cancel())
        session = DesignerSession(provider, self.port)
        events = events_of(session, "go")
        self.assertEqual(events, [("notice", "Stopped"), ("done", None)])
        self._assert_balanced(session.turns)

        # Mid-batch cancellation stops remaining tool calls and still pairs ToolResult ids
        class CancelAfterFirstPort(MemoryPort):
            def apply(self, document, receipt):
                super().apply(document, receipt)
                mid_session.cancel()

        port = CancelAfterFirstPort(new_project())
        call_1 = ToolCall("c1", "set_identity", {**NULL_IDENTITY, "name": "Mira"})
        call_2 = ToolCall("c2", "set_identity", {**NULL_IDENTITY, "tagline": "Should not run"})
        mid_session = DesignerSession(ScriptedProvider([tool_reply(call_1, call_2), text_reply("never")]), port)
        events = events_of(mid_session, "go")
        self.assertEqual(port.document["character"]["name"], "Mira")
        self.assertEqual(port.document["character"]["tagline"], "")
        self.assertIn(("notice", "Stopped"), events)
        self._assert_balanced(mid_session.turns)

    def test_port_closed_produces_clean_notice_not_crash_error(self):
        class ClosedOnSnapshotPort(MemoryPort):
            def snapshot(self):
                raise PortClosed("closed")

        session = DesignerSession(ScriptedProvider([text_reply("never")]), ClosedOnSnapshotPort(new_project()))
        events = events_of(session, "go")
        self.assertEqual(events, [("notice", PROJECT_CHANGED), ("done", None)])
        self._assert_balanced(session.turns)

        class ClosedOnApplyPort(MemoryPort):
            def apply(self, document, receipt):
                raise PortClosed("closed")

        call_1 = ToolCall("1", "set_identity", {**NULL_IDENTITY, "name": "Mira"})
        call_2 = ToolCall("2", "set_identity", {**NULL_IDENTITY, "tagline": "Skipped"})
        session2 = DesignerSession(ScriptedProvider([tool_reply(call_1, call_2), text_reply("never")]),
                                   ClosedOnApplyPort(new_project()))
        events2 = events_of(session2, "go")
        self.assertIn(("notice", PROJECT_CHANGED), events2)
        self.assertFalse(any(kind == "error" for kind, _ in events2))
        self._assert_balanced(session2.turns)

    def test_think_tags_never_commit_on_stream_cancel(self):
        session = None
        provider = ScriptedProvider([text_reply("<think>secret thought</think>Visible answer.")], stream=True,
                                    on_fragment=lambda p, frag: session.cancel() if "answer" in frag else None)
        session = DesignerSession(provider, self.port)
        events = events_of(session, "go")
        committed = [payload for kind, payload in events if kind == "assistant"]
        self.assertTrue(all("secret thought" not in text and "<think>" not in text for text in committed))
        for turn in session.turns:
            for block in turn.content:
                if isinstance(block, Text):
                    self.assertNotIn("secret thought", block.text)

    def test_tool_results_carry_call_name(self):
        call_ok = ToolCall("1", "set_identity", {**NULL_IDENTITY, "name": "Mira"})
        call_bad = ToolCall("2", "set_gifts", {"_invalid_json": "{oops"})
        provider = ScriptedProvider([tool_reply(call_ok, call_bad), text_reply("Done.")])
        session = DesignerSession(provider, self.port)
        events_of(session, "go")
        results = provider.calls[1][2][-1].content
        self.assertEqual([(r.id, r.name, r.is_error) for r in results], [("1", "set_identity", False), ("2", "set_gifts", True)])

    def test_pre_cancelled_turn_token_prevents_cancellation_race(self):
        provider = ScriptedProvider([text_reply("Should never run")])
        session = DesignerSession(provider, self.port)
        token = session.begin_turn()
        session.cancel()
        events = []
        session.run_turn("go", lambda kind, payload: events.append((kind, payload)), cancel_token=token)
        self.assertEqual(events, [("notice", "Stopped"), ("done", None)])
        self.assertEqual(provider.calls, [])
        self.assertEqual(session.turns, [])

    def test_provider_error_after_tool_calls_preserves_balanced_history(self):
        call_a = ToolCall("1", "set_identity", {**NULL_IDENTITY, "name": "Mira"})
        provider = ScriptedProvider([tool_reply(call_a, text="Working."), ProviderError("rate_limit", "Slow down.")])
        session = DesignerSession(provider, self.port)
        events = events_of(session, "go")
        self.assertEqual(self.port.document["character"]["name"], "Mira")
        self.assertEqual(events[-2:], [("error", "Slow down."), ("done", None)])
        self.assertEqual(session.last_error_kind, "rate_limit")
        self.assertEqual(len(session.turns), 4)
        self._assert_balanced(session.turns)
        self.assertEqual(session.turns[-1].content, [Text("Slow down.")])

    def test_silent_empty_reply_emits_notice_only_when_no_tools_ran(self):
        session = DesignerSession(ScriptedProvider([Reply([], "done")]), self.port)
        events = events_of(session, "hello")
        self.assertEqual(events, [("notice", EMPTY_REPLY_NOTICE), ("done", None)])
        self._assert_balanced(session.turns)

        call_a = ToolCall("1", "set_identity", {**NULL_IDENTITY, "name": "Mira"})
        session2 = DesignerSession(ScriptedProvider([tool_reply(call_a), Reply([], "done")]), self.port)
        events2 = events_of(session2, "rename")
        self.assertFalse(any(kind == "notice" and payload == EMPTY_REPLY_NOTICE for kind, payload in events2))
        self._assert_balanced(session2.turns)

    def test_cancel_invokes_provider_abort_and_stream_reset_clears_leaked_prefix(self):
        aborted = []

        class ResettingProvider:
            label = "local-test"

            def abort(self):
                aborted.append(True)

            def complete(self, *, system, tools, turns, on_text=None):
                on_text("Leaked reasoning")
                on_text(STREAM_RESET)
                on_text("Real answer ")
                session.cancel()
                on_text("cut")
                return text_reply("Real answer cut")

            def check(self):
                return "ok"

        session = DesignerSession(ResettingProvider(), self.port)
        events = events_of(session, "go")
        self.assertEqual(aborted, [True])
        self.assertIn(("assistant_reset", ""), events)
        committed = [payload for kind, payload in events if kind == "assistant"]
        self.assertEqual(committed, ["Real answer "])
        self.assertEqual(events[-2:], [("notice", "Stopped"), ("done", None)])


if __name__ == "__main__":
    unittest.main()
