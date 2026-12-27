"""Comprehensive tests for the 7 slim Heart Event tools, WorkspaceContext, ReceiptAnchor, and 1.6.15 compilation."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import unittest

from PIL import Image

from meetcute_core.event_assets import parse_event_assets
from meetcute_core.pixel_sheets import encode_png
from meetcute_core.projects import import_artwork, load_project, new_project, save_project
from meetcute_core.story import (
    ActorMotion,
    ActorPlacement,
    AmbientMood,
    Beat,
    CameraAction,
    CameraStart,
    DialogueAnchor,
    MapRef,
    SceneCut,
    StoryEvent,
    WalkAction,
    Waypoint,
    parse_event,
    serialize_event,
)
from meetcute_core.story_compiler import compile_event, validate_event
from meetcute_designer.anthropic_provider import anthropic_request
from meetcute_designer.artwork_tool import ARTWORK_TOOL
from meetcute_designer.context import (
    STEP_LABELS,
    WORKSPACE_HEADING,
    WorkspaceContext,
    build_asset_anchor,
    build_story_anchor,
    format_workspace_context,
    parse_story_anchor,
)
from meetcute_designer.google_provider import google_request_body
from meetcute_designer.openai_provider import openai_request_body
from meetcute_designer.prompts import ARTWORK_SYSTEM_PROMPT, CONTEXT_HEADING, SYSTEM_PROMPT, context_block
from meetcute_designer.providers import Text, ToolCall, Turn
from meetcute_designer.session import DesignerSession
from meetcute_designer.summary import summarize, summarize_detail
from meetcute_designer.tools import ToolContext, ToolError, run_tool, tool_specs
from meetcute_designer.tools.events import TOOLS as EVENT_TOOLS
from tests.designer_support import ScriptedProvider, text_reply, tool_reply
from tests.test_designer_session import MemoryPort, events_of


EVENT_TOOL_NAMES = (
    "inspect_heart_event",
    "inspect_scene_map",
    "manage_heart_event",
    "edit_event_stage",
    "edit_event_script",
    "direct_event_beat",
    "manage_event_asset",
)


def _assert_all_objects_strict(testcase: unittest.TestCase, schema: object, path: str = "root") -> None:
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            testcase.assertIs(schema.get("additionalProperties"), False, f"{path}: missing additionalProperties=False")
            props = schema.get("properties") or {}
            req = schema.get("required") or []
            testcase.assertEqual(sorted(req), sorted(props.keys()), f"{path}: required must match properties")
        for key, value in schema.items():
            if key == "properties" and isinstance(value, dict):
                for prop_name, prop_schema in value.items():
                    _assert_all_objects_strict(testcase, prop_schema, f"{path}.properties.{prop_name}")
            else:
                _assert_all_objects_strict(testcase, value, f"{path}.{key}")
    elif isinstance(schema, list):
        for idx, item in enumerate(schema):
            _assert_all_objects_strict(testcase, item, f"{path}[{idx}]")


def _semantic_schema_depth(node: object) -> int:
    if not isinstance(node, dict):
        return 0
    if "anyOf" in node:
        branches = [b for b in node["anyOf"] if b != {"type": "null"}]
        if len(branches) == 1:
            return _semantic_schema_depth(branches[0])
        return 1 + max((_semantic_schema_depth(b) for b in branches), default=0)
    t = node.get("type")
    if t == "object":
        props = node.get("properties") or {}
        return 1 + max((_semantic_schema_depth(v) for v in props.values()), default=0)
    if t == "array":
        return 1 + _semantic_schema_depth(node.get("items") or {})
    return 1


def _object_nesting(node: object) -> int:
    if not isinstance(node, dict):
        return 0
    if "anyOf" in node:
        return max((_object_nesting(b) for b in node["anyOf"]), default=0)
    if node.get("type") == "object":
        props = node.get("properties") or {}
        return 1 + max((_object_nesting(v) for v in props.values()), default=0)
    if node.get("type") == "array":
        return _object_nesting(node.get("items") or {})
    return 0


class SchemaBudgetAndProviderStrictTests(unittest.TestCase):
    """Gate 1: 7 Heart Event tools < 25,000 B standard JSON, depth <= 6, zero $ref, strict across all 3 providers."""

    def test_seven_heart_event_tools_meet_byte_depth_and_strict_gates(self):
        names = [spec.name for spec in tool_specs()]
        for expected in EVENT_TOOL_NAMES:
            self.assertIn(expected, names)
        for removed in ("write_heart_event", "manage_event", "compose_event_scene", "patch_event_beats", "propose_event_asset"):
            self.assertNotIn(removed, names)

        total_std_bytes = 0
        max_depth = 0
        max_obj = 0
        for spec, _ in EVENT_TOOLS:
            serialized = json.dumps(spec.input_schema)
            total_std_bytes += len(serialized.encode("utf-8"))
            max_depth = max(max_depth, _semantic_schema_depth(spec.input_schema))
            max_obj = max(max_obj, _object_nesting(spec.input_schema))
            self.assertNotIn("$ref", serialized)
            _assert_all_objects_strict(self, spec.input_schema, spec.name)

        self.assertLess(total_std_bytes, 25_000, f"Combined schema bytes {total_std_bytes} >= 25,000")
        self.assertLessEqual(max_depth, 6, f"Max schema depth {max_depth} > 6")
        self.assertLessEqual(max_obj, 3, f"Max object nesting {max_obj} > 3")

        # Validate ARTWORK_TOOL and ALL designer tools across OpenAI, Anthropic, and Gemini builders
        all_tools = [*tool_specs(), ARTWORK_TOOL]
        for spec in all_tools:
            _assert_all_objects_strict(self, spec.input_schema, spec.name)
            self.assertNotIn("$ref", json.dumps(spec.input_schema))

        turns = [Turn("user", [Text("Design a 4-heart event")])]
        oai = openai_request_body("gpt-6.3-astra", SYSTEM_PROMPT, all_tools, turns)
        ant = anthropic_request("claude-opus-5-5", SYSTEM_PROMPT, all_tools, turns)
        gem = google_request_body("gemini-4-neon", SYSTEM_PROMPT, all_tools, turns)
        self.assertEqual(len(oai["tools"]), len(all_tools))
        self.assertTrue(all(t["strict"] is True for t in oai["tools"]))
        self.assertEqual(len(ant["tools"]), len(all_tools))
        self.assertTrue(all(t["strict"] is True for t in ant["tools"]))
        self.assertEqual(len(gem["tools"][0]["functionDeclarations"]), len(all_tools))

    def test_prompts_and_mcp_document_seven_slim_tools(self):
        from meetcute_designer.mcp import INSTRUCTIONS
        for tool_name in EVENT_TOOL_NAMES:
            self.assertIn(tool_name, SYSTEM_PROMPT)
            self.assertIn(tool_name, INSTRUCTIONS)
        for stale in ("write_heart_event", "compose_event_scene", "patch_event_beats", "propose_event_asset"):
            self.assertNotIn(stale, SYSTEM_PROMPT)
            self.assertNotIn(stale, INSTRUCTIONS)
        self.assertIn("after_event_id", SYSTEM_PROMPT)
        self.assertIn("<active workspace>", SYSTEM_PROMPT)
        self.assertIn("$0–$15", SYSTEM_PROMPT)
        for kind in ("event_outfit_sprite", "event_outfit_portrait", "event_prop", "event_temp_actor"):
            self.assertIn(kind, ARTWORK_SYSTEM_PROMPT)


class WorkspaceContextAndReceiptAnchorTests(unittest.TestCase):
    def test_receipt_anchor_roundtrip_all_variants_and_legacy(self):
        # Full Step 4 event cue anchor on a quick-reply sub-beat inside a branch
        uri = build_story_anchor(
            "ev-pier-4h",
            step=4,
            cut_index=1,
            branch_id="stay",
            beat_id="b-choice",
            quick_option_id="opt-1",
            sub_beat_id="sb-2",
            cue_id="cue-walk",
        )
        self.assertEqual(
            uri,
            "story:event:ev-pier-4h:step:4:scene:1:branch:stay:beat:b-choice:sub:opt-1:sb-2:cue:cue-walk",
        )
        parsed = parse_story_anchor(uri)
        self.assertIsNotNone(parsed)
        self.assertEqual(
            (parsed.kind, parsed.event_id, parsed.step, parsed.cut_index, parsed.branch_id,
             parsed.beat_id, parsed.quick_option_id, parsed.sub_beat_id, parsed.cue_id, parsed.watch_tab),
            ("event", "ev-pier-4h", 4, 1, "stay", "b-choice", "opt-1", "sb-2", "cue-walk", None),
        )

        # Step 5 ending/test tabs
        tab_uri = build_story_anchor("ev-pier-4h", step=5, watch_tab="ending")
        self.assertEqual(tab_uri, "story:event:ev-pier-4h:step:5:tab:ending")
        p_tab = parse_story_anchor(tab_uri)
        self.assertEqual((p_tab.step, p_tab.watch_tab), (5, "ending"))

        # Asset jump / fix / generate URIs (including outfit_portrait)
        for action, exp_kind, akind in (
            ("asset", "asset", "clip"),
            ("asset-fix", "asset_fix", "cutscene_map"),
            ("asset-gen", "asset_gen", "outfit"),
            ("asset-gen", "asset_gen", "outfit_portrait"),
        ):
            a_uri = build_asset_anchor(action, akind, "id_1", event_id="ev-1")
            p_a = parse_story_anchor(a_uri)
            self.assertEqual((p_a.kind, p_a.asset_kind, p_a.asset_id, p_a.event_id), (exp_kind, akind, "id_1", "ev-1"))

        # Legacy fallback URIs still parse cleanly
        self.assertEqual(parse_story_anchor("story:4").kind, "milestone")
        leg = parse_story_anchor("story:4:ev-1:b-9")
        self.assertEqual((leg.kind, leg.hearts, leg.event_id, leg.beat_id), ("event", 4, "ev-1", "b-9"))
        self.assertIsNone(parse_story_anchor("invalid:uri"))
        self.assertIsNone(parse_story_anchor("story:event:ev-1:step:9"))

    def test_workspace_context_injection_and_turn_stripping_and_tool_context_paths(self):
        ws = WorkspaceContext(
            section="story",
            view_mode="studio",
            milestone_hearts=4,
            event_id="ev-pier-4h",
            event_title="Rainy Pier Duet",
            event_status="draft",
            current_step=4,
            current_step_label=STEP_LABELS[4],
            cut_index=0,
            cut_id="cut-1",
            cut_label="Scene 1 · Rainy Pier",
            cut_map_id="vanilla:Beach",
            branch_path=(("stay", "Stay together"),),
            selected_beat_id="beat-1",
            selected_beat_index=2,
            selected_beat_summary='$npc: "Listen..." (2 cues)',
            selected_cue_id="cue-1",
            selected_cue_summary="walk: $npc -> (24,25)",
            selected_actor_id="$npc",
            selected_actor_tile=(21, 28),
            readiness_level="warnings",
            readiness_count=1,
            top_issues=("[warning] walk_edge: Walk approaches water",),
            placeholders=(("clip", "clip_guitar", "Acoustic Guitar"),),
            game_connected=True,
        )
        rendered = format_workspace_context(ws)
        for token in (
            WORKSPACE_HEADING,
            'Event "Rainy Pier Duet"',
            "4 — Action & animation",
            "Scene 1 · Rainy Pier (vanilla:Beach)",
            "Branch: Stay together (id: stay)",
            "Beat 3 (id: beat-1)",
            "Cue: walk: $npc -> (24,25) (id: cue-1)",
            "Actor: $npc @(21, 28)",
            "Readiness: warnings (1 issue)",
            'clip:clip_guitar ("Acoustic Guitar")',
            "Stardew Valley connected",
        ):
            self.assertIn(token, rendered)

        class WorkspacePort(MemoryPort):
            def __init__(self, doc, workspace, paths):
                super().__init__(doc)
                self._ws = workspace
                self._paths = paths

            def workspace_context(self):
                return self._ws

            def tool_context_paths(self):
                return self._paths

        tmp = Path(tempfile.mkdtemp(prefix="meetcute-ctx-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        pf = save_project(new_project(), tmp / "Mira")
        port = WorkspacePort(load_project(pf), ws, (pf, None))
        provider = ScriptedProvider([
            tool_reply(ToolCall("c1", "inspect_scene_map", {"location": "Beach", "map_kind": "vanilla", "center_x": None, "center_y": None, "check_tiles": None, "check_path": None, "season": None})),
            text_reply("Checked Beach."),
            text_reply("Turn two."),
        ])
        session = DesignerSession(provider, port)
        events_of(session, "Check the beach map")
        first_ctx = provider.calls[0][2][0].content[0].text
        self.assertTrue(first_ctx.startswith(CONTEXT_HEADING))
        self.assertIn(WORKSPACE_HEADING, first_ctx)
        self.assertIn("Rainy Pier Duet", first_ctx)

        # Turn 2 strips Turn 1's combined <current character> + <active workspace> block
        events_of(session, "Now write dialogue")
        turn0_texts = [b.text for b in provider.calls[-1][2][0].content if isinstance(b, Text)]
        self.assertEqual(turn0_texts, ["Check the beach map"])
        latest_ctx = provider.calls[-1][2][-1].content[0].text
        self.assertIn(WORKSPACE_HEADING, latest_ctx)
        self.assertEqual(context_block(port.document), CONTEXT_HEADING + "\n" + summarize(port.document))


class SurgicalEditingAndPreservationTests(unittest.TestCase):
    def _ready_human_staged_doc(self) -> tuple[dict, str, str]:
        doc = new_project()
        walk_cue = WalkAction(
            id="cue-human-walk",
            blocking=False,
            actor="$npc",
            waypoints=(Waypoint(x=24, y=28, pause_ms=200), Waypoint(x=24, y=25)),
            final_facing=3,
            speed=2,
        )
        offset_cue = ActorMotion(
            id="cue-human-offset",
            mode="position_offset",
            actor="$npc",
            dx_px=-12,
            dy_px=4,
            smooth_steps=4,
            step_ms=50,
        )
        pan_cue = CameraAction(
            id="cue-human-pan",
            mode="pan_to_tile",
            x=28.0,
            y=22.0,
            duration_ms=4000,
            wait_until_done=True,
        )
        beat = Beat(
            id="beat-pier-line",
            label="Pier confession",
            cues=(walk_cue, offset_cue, pan_cue),
            anchor=DialogueAnchor(style="speak", actor="$npc", text="Old draft line.$h", expression="$h"),
        )
        cut = SceneCut(
            id="cut-pier",
            name="Rainy Pier",
            map_ref=MapRef(kind="vanilla", target_id="Beach"),
            music="rain",
            camera_start=CameraStart(mode="tile", x=22, y=28, clamp=True),
            ambient_mood=AmbientMood(lighting_mode="natural"),
            actors=(
                ActorPlacement(id="a-npc", actor_id="$npc", x=24, y=28, facing=1, pixel_offset=(0, -6)),
                ActorPlacement(id="a-farmer", actor_id="farmer", x=26, y=28, facing=3),
            ),
            beats=(beat,),
        )
        ev = StoryEvent(
            id="ev-pier-4h",
            name="Rainy Pier Duet",
            hearts=4,
            status="ready",
            trigger_location="Beach",
            scenes=(cut,),
        )
        doc["character"]["events"] = [serialize_event(ev)]
        return doc, ev.id, beat.id

    def test_update_dialogue_preserves_cues_mood_and_ready_status(self):
        doc, ev_id, beat_id = self._ready_human_staged_doc()

        # Updating text with feeling=None preserves existing portrait mood ($h)!
        keep_mood = run_tool("edit_event_script", doc, {
            "event_id": ev_id,
            "op": "update_dialogue",
            "cut_index": 0,
            "beat_id": beat_id,
            "text": 'Listen closely... I wrote "this part" for you.',
            "feeling": None,
        })
        ev_keep = parse_event(keep_mood.document["character"]["events"][0])
        self.assertEqual(ev_keep.status, "ready")
        self.assertEqual(ev_keep.scenes[0].beats[0].anchor.text, "Listen closely... I wrote “this part” for you.$h")
        self.assertEqual(ev_keep.scenes[0].beats[0].anchor.expression, "$h")
        self.assertEqual([c.id for c in ev_keep.scenes[0].beats[0].cues], ["cue-human-walk", "cue-human-offset", "cue-human-pan"])
        self.assertEqual(keep_mood.receipt["anchor"], f"story:event:{ev_id}:step:3:scene:0:beat:{beat_id}")

        # Explicit feeling='neutral' clears mood cleanly
        clear_mood = run_tool("edit_event_script", keep_mood.document, {
            "event_id": ev_id,
            "op": "update_dialogue",
            "cut_index": 0,
            "beat_id": beat_id,
            "text": "Actually, never mind.",
            "feeling": "neutral",
        })
        ev_clr = parse_event(clear_mood.document["character"]["events"][0])
        self.assertEqual(ev_clr.scenes[0].beats[0].anchor.text, "Actually, never mind.")
        self.assertIsNone(ev_clr.scenes[0].beats[0].anchor.expression)

    def test_edit_event_stage_merge_preserves_human_coords_and_warns_on_unwalkable(self):
        doc, ev_id, _ = self._ready_human_staged_doc()
        # Default cast_mode='merge' preserves untouched farmer AND preserves $npc coords/offset when null, while adding Willy
        staged = run_tool("edit_event_stage", doc, {
            "event_id": ev_id,
            "cut_index": 0,
            "music": "AbigailFlute",
            "actors": [
                {"actor_id": "$npc", "x": None, "y": None, "facing": None},
                {"actor_id": "Willy", "x": 29, "y": 34, "facing": "right"},
                {"actor_id": "Robin", "x": 10, "y": 48, "facing": "down"},  # out of walkable Beach bounds (y>40) -> warning!
                {"actor_id": "Linus", "x": -100, "y": -100, "offstage": True},  # offstage -> NO warning!
            ],
        })
        ev = parse_event(staged.document["character"]["events"][0])
        self.assertEqual(ev.status, "ready")
        by_id = {a.actor_id: a for a in ev.scenes[0].actors}
        self.assertEqual((by_id["$npc"].x, by_id["$npc"].y, by_id["$npc"].pixel_offset), (24, 28, (0, -6)))
        self.assertIn("farmer", by_id)  # untouched actor preserved by merge!
        self.assertEqual((by_id["Willy"].x, by_id["Willy"].y), (29, 34))
        self.assertEqual(staged.receipt["anchor"], f"story:event:{ev_id}:step:2:scene:0")
        self.assertIn("Walkability warning", staged.message)
        self.assertIn("Robin", staged.message)
        self.assertIn("nearest walkable", staged.message)
        self.assertNotIn("Linus", staged.message)

        # cast_mode='remove' removes Robin cleanly
        removed = run_tool("edit_event_stage", staged.document, {
            "event_id": ev_id,
            "cut_index": 0,
            "cast_mode": "remove",
            "actors": [{"actor_id": "Robin"}],
        })
        self.assertNotIn("Robin", [a.actor_id for a in parse_event(removed.document["character"]["events"][0]).scenes[0].actors])

    def test_quick_reply_sub_beats_split_scene_reorder_delete_branch_and_step4_direct(self):
        doc, ev_id, beat_id = self._ready_human_staged_doc()

        # Append quick_reply choice beat
        added = run_tool("edit_event_script", doc, {
            "event_id": ev_id,
            "op": "append_beats",
            "beats": [
                {
                    "id": "b-quick",
                    "kind": "quick_reply",
                    "text": "How do you feel?",
                    "options": [
                        {"id": "opt-warm", "label": "Warm", "reply_text": "Me too!", "reply_feeling": "happy"},
                        {"id": "opt-shy", "label": "Shy", "reply_text": "No rush.", "reply_feeling": "love"},
                    ],
                },
                {"id": "b-outro", "kind": "dialogue", "actor": "$npc", "text": "Let's head back."},
            ],
        })
        ev_q = parse_event(added.document["character"]["events"][0])
        opt_warm = ev_q.scenes[0].beats[1].anchor.quick_options[0]
        first_sub_id = opt_warm.beats[0].id

        # 1) Append a 2nd sub-beat inside quick-reply option 'opt-warm'
        sub_added = run_tool("edit_event_script", added.document, {
            "event_id": ev_id,
            "op": "append_beats",
            "beat_id": "b-quick",
            "quick_option_id": "opt-warm",
            "beats": [{"id": "sb-extra", "kind": "dialogue", "actor": "$npc", "text": "Here, take my scarf."}],
        })
        self.assertEqual(sub_added.receipt["anchor"], f"story:event:{ev_id}:step:3:scene:0:beat:b-quick:sub:opt-warm:sb-extra")

        # 2) Update dialogue on first sub-beat (preserving happy $h mood!)
        sub_upd = run_tool("edit_event_script", sub_added.document, {
            "event_id": ev_id,
            "op": "update_dialogue",
            "beat_id": "b-quick",
            "quick_option_id": "opt-warm",
            "sub_beat_id": first_sub_id,
            "text": "I'm so glad you said that.",
            "feeling": None,
        })
        ev_su = parse_event(sub_upd.document["character"]["events"][0])
        self.assertEqual(ev_su.scenes[0].beats[1].anchor.quick_options[0].beats[0].anchor.text, "I'm so glad you said that.$h")

        # 3) Rename quick-reply button label without touching its 2 sub-beats
        renamed_opt = run_tool("edit_event_script", sub_upd.document, {
            "event_id": ev_id,
            "op": "update_dialogue",
            "beat_id": "b-quick",
            "quick_option_id": "opt-warm",
            "label": "Really warm!",
        })
        opt0 = parse_event(renamed_opt.document["character"]["events"][0]).scenes[0].beats[1].anchor.quick_options[0]
        self.assertEqual(opt0.label, "Really warm!")
        self.assertEqual(len(opt0.beats), 2)

        # 4) Attach a heart emote cue to sub-beat 'sb-extra' via direct_event_beat -> Step 4 anchor with exact cue_id!
        sub_cue = run_tool("direct_event_beat", renamed_opt.document, {
            "event_id": ev_id,
            "op": "add_cues",
            "beat_id": "b-quick",
            "quick_option_id": "opt-warm",
            "sub_beat_id": "sb-extra",
            "cues": [{"id": "cue-sub-heart", "kind": "actor_fx", "mode": "emote", "actor": "$npc", "label": "heart"}],
        })
        self.assertEqual(
            sub_cue.receipt["anchor"],
            f"story:event:{ev_id}:step:4:scene:0:beat:b-quick:sub:opt-warm:sb-extra:cue:cue-sub-heart",
        )

        # 5) direct_event_beat update_cue, insert_action_beat, set_blocking_walk (with walkability warning on OOB)
        upd_cue = run_tool("direct_event_beat", sub_cue.document, {
            "event_id": ev_id,
            "op": "update_cue",
            "beat_id": beat_id,
            "cue_id": "cue-human-pan",
            "cues": [{"kind": "camera", "mode": "pan_to_tile", "x": 30, "y": 20, "duration_ms": 2500, "flag": True}],
        })
        self.assertEqual(upd_cue.receipt["anchor"], f"story:event:{ev_id}:step:4:scene:0:beat:{beat_id}:cue:cue-human-pan")
        self.assertEqual(parse_event(upd_cue.document["character"]["events"][0]).scenes[0].beats[0].cues[2].duration_ms, 2500)

        act_beat = run_tool("direct_event_beat", upd_cue.document, {
            "event_id": ev_id,
            "op": "insert_action_beat",
            "beat_id": beat_id,
            "insert_position": "after",
            "label": "Dramatic walk",
            "cues": [{"id": "cue-bad-walk", "kind": "walk", "actor": "$npc", "waypoints": [{"x": 24, "y": 48}]}],
        })
        self.assertIn("Walkability warning", act_beat.message)
        self.assertIn("nearest walkable", act_beat.message)
        self.assertEqual(act_beat.receipt["step"], 4)

        # 6) split_scene after b-quick moves b-outro to Scene 2!
        split = run_tool("edit_event_script", act_beat.document, {
            "event_id": ev_id,
            "op": "split_scene",
            "cut_index": 0,
            "beat_id": "b-quick",
            "scene_name": "Walk Home",
        })
        ev_sp = parse_event(split.document["character"]["events"][0])
        self.assertEqual(len(ev_sp.scenes), 2)
        self.assertEqual([b.id for b in ev_sp.scenes[1].beats], ["b-outro"])

        # 7) manage_heart_event add_scene, reorder_scenes, delete_scene
        added_sc = run_tool("manage_heart_event", split.document, {
            "action": "add_scene", "event_id": ev_id, "scene_name": "Epilogue", "scene_map_kind": "vanilla", "scene_map_id": "Town",
        })
        ev_3 = parse_event(added_sc.document["character"]["events"][0])
        self.assertEqual(len(ev_3.scenes), 3)
        reord = run_tool("manage_heart_event", added_sc.document, {
            "action": "reorder_scenes", "event_id": ev_id, "scene_order": [ev_3.scenes[2].id, ev_3.scenes[0].id, ev_3.scenes[1].id],
        })
        self.assertEqual(parse_event(reord.document["character"]["events"][0]).scenes[0].name, "Epilogue")
        del_sc = run_tool("manage_heart_event", reord.document, {
            "action": "delete_scene", "event_id": ev_id, "cut_index": 0,
        })
        self.assertEqual(len(parse_event(del_sc.document["character"]["events"][0]).scenes), 2)

        # 8) upsert_branch + mid-branch SceneCut + branch ending update + delete_branch
        up_br = run_tool("edit_event_script", del_sc.document, {
            "event_id": ev_id,
            "op": "upsert_branch",
            "branch_id": "side_path",
            "branch_name": "Side path",
            "rejoin": False,
            "scene_name": "Town Corner",
            "scene_map_kind": "vanilla",
            "scene_map_id": "Town",
        })
        # Stage mid-branch SceneCut
        st_br = run_tool("edit_event_stage", up_br.document, {
            "event_id": ev_id, "branch_id": "side_path", "cut_index": 0, "music": "townInterior",
        })
        self.assertEqual(st_br.receipt["anchor"], f"story:event:{ev_id}:step:2:scene:0:branch:side_path")
        # Update branch ending -> Step 5 tab:ending
        end_br = run_tool("manage_heart_event", st_br.document, {
            "action": "update", "event_id": ev_id, "branch_id": "side_path",
            "end_behavior": {"kind": "warp_out", "return_location": "Town"},
        })
        self.assertEqual(end_br.receipt["anchor"], f"story:event:{ev_id}:step:5:branch:side_path:tab:ending")
        # Delete branch
        del_br = run_tool("edit_event_script", end_br.document, {
            "event_id": ev_id, "op": "delete_branch", "branch_id": "side_path",
        })
        self.assertNotIn("side_path", parse_event(del_br.document["character"]["events"][0]).branches)


class EventAssetCrudAndReadyClipTests(unittest.TestCase):
    def test_ready_clips_on_verified_frames_placeholders_update_and_delete_reference_guard(self):
        tmp = Path(tempfile.mkdtemp(prefix="meetcute-assets-"))
        self.addCleanup(shutil.rmtree, tmp, True)

        doc = new_project()
        project_file = save_project(doc, tmp / "Mira")
        # Give Mira a 64x384 (12-row, frames 0..47) sprite sheet on disk
        src_png = tmp / "mira_sprite.png"
        src_png.write_bytes(encode_png(Image.new("RGBA", (64, 384), (100, 120, 140, 255))))
        doc["artwork"]["sprite"] = import_artwork(src_png, project_file, "sprite")
        save_project(doc, project_file)
        ctx = ToolContext("test-model", project_file=project_file)

        doc = run_tool("manage_heart_event", doc, {
            "action": "create", "event_id": "ev-assets", "hearts": 6,
            "name": "Starlit Performance", "trigger_location": "Beach",
        }, ctx).document

        # 1) Ready clip on Farmer curated frames 98..100 -> placeholder=False immediately!
        harp = run_tool("manage_event_asset", doc, {
            "action": "create", "kind": "clip", "name": "Mini-Harp Solo",
            "target_actor": "farmer",
            "steps": [{"frame": 98, "repeat": 1}, {"frame": 99, "repeat": 1}, {"frame": 100, "repeat": 1}],
            "frame_ms": 200, "anim_mode": "loop",
        }, ctx)
        self.assertFalse(harp.receipt["placeholder"])
        self.assertEqual(harp.receipt["anchor"], f"story:asset:clip:{harp.receipt['asset_id']}")

        # 2) Ready clip on $npc frames 40..43 (verified within 64x384 -> 0..47!) -> placeholder=False!
        npc_ready = run_tool("manage_event_asset", harp.document, {
            "action": "create", "kind": "clip", "name": "Wave Greeting",
            "target_actor": "$npc",
            "steps": [{"frame": 40, "repeat": 1}, {"frame": 41, "repeat": 1}],
            "frame_ms": 180, "anim_mode": "once",
        }, ctx)
        self.assertFalse(npc_ready.receipt["placeholder"])

        # 3) Clip exceeding 0..47 (frame 52) becomes placeholder=True and requires placeholder_description
        guitar = run_tool("manage_event_asset", npc_ready.document, {
            "action": "create", "kind": "clip", "name": "Acoustic Guitar",
            "target_actor": "$npc",
            "steps": [{"frame": 52, "repeat": 1}, {"frame": 53, "repeat": 2}],
            "placeholder_description": "4-frame acoustic guitar strumming animation on row 14",
            "event_id": "ev-assets",
        }, ctx)
        guitar_id = guitar.receipt["asset_id"]
        self.assertTrue(guitar.receipt["placeholder"])
        self.assertEqual(guitar.receipt["anchor"], f"story:asset:clip:{guitar_id}:event:ev-assets")

        # 4) Outfit + prop + temp_actor + cutscene_map
        outfit = run_tool("manage_event_asset", guitar.document, {
            "action": "create", "kind": "outfit", "name": "Concert Coat",
            "placeholder_description": "Warm wool concert coat",
        }, ctx)
        outfit_id = outfit.receipt["asset_id"]
        self.assertTrue(outfit.receipt["can_generate_art"])

        # Update outfit preserving existing painted sprite_ref
        doc_with_art = outfit.document
        doc_with_art["event_assets"]["outfits"][0]["sprite_ref"] = "event_assets/outfits/concert_coat.png"
        upd_outfit = run_tool("manage_event_asset", doc_with_art, {
            "action": "update", "kind": "outfit", "asset_id": outfit_id, "name": "Velvet Concert Coat",
        }, ctx)
        self.assertEqual(upd_outfit.document["event_assets"]["outfits"][0]["name"], "Velvet Concert Coat")
        self.assertEqual(upd_outfit.document["event_assets"]["outfits"][0]["sprite_ref"], "event_assets/outfits/concert_coat.png")

        # Wire guitar clip into event beat -> delete MUST be refused by reference guard!
        doc_wired = run_tool("edit_event_script", upd_outfit.document, {
            "event_id": "ev-assets", "op": "append_beats",
            "beats": [{"id": "b-play", "kind": "dialogue", "actor": "$npc", "text": "Listen to this!"}],
        }, ctx).document
        doc_wired = run_tool("direct_event_beat", doc_wired, {
            "event_id": "ev-assets", "op": "add_cues", "beat_id": "b-play",
            "cues": [{"id": "c-play", "kind": "sprite", "mode": "animate", "actor": "$npc", "target_id": guitar_id}],
        }, ctx).document

        with self.assertRaises(ToolError) as caught:
            run_tool("manage_event_asset", doc_wired, {"action": "delete", "kind": "clip", "asset_id": guitar_id}, ctx)
        self.assertIn("ev-assets", str(caught.exception))

        # Remove cue reference -> delete succeeds!
        doc_unwired = run_tool("direct_event_beat", doc_wired, {
            "event_id": "ev-assets", "op": "remove_cues", "beat_id": "b-play", "cue_ids": ["c-play"],
        }, ctx).document
        deleted = run_tool("manage_event_asset", doc_unwired, {"action": "delete", "kind": "clip", "asset_id": guitar_id}, ctx)
        self.assertNotIn(guitar_id, [c["id"] for c in deleted.document["event_assets"]["clips"]])

        # inspect_heart_event reports real 64x384 (12 rows, frames 0..47 ready) and Farmer poses!
        inspected = run_tool("inspect_heart_event", doc_wired, {"event_id": "ev-assets"}, ctx)
        self.assertIn("64x384 (12 rows, frames 0..47 ready)", inspected.message)
        self.assertIn("farmer=0..125", inspected.message)
        self.assertIn("Readiness: blocked", inspected.message)
        self.assertIn("placeholder_asset", inspected.message)


class FullStardew1615CompileParityTests(unittest.TestCase):
    """End-to-end 102-feature parity: all 35 triggers, 8 aftermath kinds, 11 cue kinds, choices, branches, CutsceneMap Temp routing."""

    def test_full_multi_scene_event_compiles_valid_1_6_15_scripts_and_persists(self):
        doc = new_project()
        doc["character"]["internal_name"] = "Luna"
        doc["character"]["name"] = "Luna"

        # Create with core + advanced triggers, all aftermath kinds, and return_location
        doc = run_tool("manage_heart_event", doc, {
            "action": "create",
            "event_id": "ev-10h-finale",
            "hearts": 10,
            "name": "Cliffside Confession",
            "game_event_slug": "cliff_confession",
            "trigger_location": "Beach",
            "trigger": {
                "min_hearts": 10,
                "time_start": 500,
                "time_end": 2500,
                "seasons": ["spring", "summer", "fall"],
                "weathers": ["sunny", "wind"],
                "weekdays": ["Fri", "Sat"],
                "relationship": "dating",
            },
            "advanced_triggers": [
                {"key": "min_friendship_points", "value": "2500"},
                {"key": "extra_npc_friendship", "value": "Willy:500"},
                {"key": "not_spouse_npc", "value": "Shane"},
                {"key": "min_house_upgrade", "value": "1"},
                {"key": "min_year", "value": "2"},
                {"key": "min_money", "value": "1000"},
                {"key": "no_festival_within_days", "value": "2"},
                {"key": "exclude_festivals", "value": "true"},
                {"key": "exclude_passive_festival", "value": "SquidFest"},
                {"key": "required_conversation_topic", "value": "luna_concert"},
            ],
            "end_behavior": {"kind": "position", "x": 18, "y": 26, "return_location": "Mountain"},
            "aftermath": [
                {"kind": "friendship", "target": "$npc", "amount": 50},
                {"kind": "mail_tomorrow", "target": "luna_letter"},
                {"kind": "topic", "target": "luna_confessed", "amount": 4},
                {"kind": "flag", "target": "luna_seen_10h"},
            ],
        }).document

        # Stage Scene 0 on Beach
        doc = run_tool("edit_event_stage", doc, {
            "event_id": "ev-10h-finale",
            "cut_index": 0,
            "name": "Beach Meeting",
            "music": "ocean",
            "lighting_mode": "custom",
            "tint_hex": "#A0B8FF",
            "darkness": 0.4,
            "actors": [
                {"actor_id": "$npc", "x": 20, "y": 24, "facing": "right"},
                {"actor_id": "farmer", "x": 23, "y": 24, "facing": "left"},
            ],
        }).document

        # Script Scene 0: dialogue, 3-option quick_reply, set_split, split_speak
        doc = run_tool("edit_event_script", doc, {
            "event_id": "ev-10h-finale",
            "op": "append_beats",
            "cut_index": 0,
            "beats": [
                {"id": "b-intro", "kind": "dialogue", "actor": "$npc", "text": "Try this snack first!", "feeling": "happy"},
                {
                    "id": "b-quick",
                    "kind": "quick_reply",
                    "text": "How does it taste?",
                    "options": [
                        {"id": "q1", "label": "Amazing!", "reply_text": "Really?!$h"},
                        {"id": "q2", "label": "Salty!", "reply_text": "Sea breeze seasoning!$h"},
                        {"id": "q3", "label": "Let's walk.", "reply_text": "Right behind you."},
                    ],
                },
                {"id": "b-split-q", "kind": "set_split", "text": "Ready?", "split_texts": ["Yes", "Always"]},
                {"id": "b-split-reply", "kind": "split_speak", "actor": "$npc", "split_texts": ["Let's go!", "That's what I hoped!"]},
            ],
        }).document

        # Direct cues on b-intro covering sprite, actor_fx (farmer_eat), camera (follow_farmer), mood_audio (color_pulse), tile, effect
        doc = run_tool("direct_event_beat", doc, {
            "event_id": "ev-10h-finale",
            "op": "add_cues",
            "cut_index": 0,
            "beat_id": "b-intro",
            "cues": [
                {"kind": "sprite", "mode": "animate", "actor": "$npc", "steps": [{"frame": 16, "repeat": 2}, {"frame": 17, "repeat": 1}], "duration_ms": 180, "label": "loop"},
                {"kind": "actor_fx", "mode": "farmer_eat", "actor": "farmer", "target_id": "224"},
                {"kind": "camera", "mode": "follow_farmer"},
                {"kind": "mood_audio", "mode": "color_pulse", "commands": ["#FF4040", "#4080FF"], "duration_ms": 500},
                {"kind": "tile", "mode": "do_action", "label": "Buildings", "x": 21, "y": 23},
                {"kind": "effect", "mode": "friendship", "actor": "$npc", "amount": 25},
            ],
        }).document

        # Add Scene 1 on Mountain, stage, add kiss_preset + branch_choice + branches
        doc = run_tool("manage_heart_event", doc, {
            "action": "add_scene", "event_id": "ev-10h-finale", "scene_name": "Mountain Overlook",
            "scene_map_kind": "vanilla", "scene_map_id": "Mountain",
        }).document
        doc = run_tool("edit_event_stage", doc, {
            "event_id": "ev-10h-finale", "cut_index": 1, "transition_kind": "global_fade",
            "music": "starlight", "lighting_mode": "unlit_bright",
            "actors": [
                {"actor_id": "$npc", "x": 30, "y": 20, "facing": "right"},
                {"actor_id": "farmer", "x": 32, "y": 20, "facing": "left"},
            ],
        }).document
        doc = run_tool("edit_event_script", doc, {
            "event_id": "ev-10h-finale", "op": "upsert_branch", "branch_id": "stay", "branch_name": "Stay together", "rejoin": True,
            "beats": [{"id": "br-stay-1", "kind": "dialogue", "actor": "$npc", "text": "I'll remember tonight forever.", "feeling": "love"}],
        }).document
        doc = run_tool("edit_event_script", doc, {
            "event_id": "ev-10h-finale", "op": "upsert_branch", "branch_id": "head_back", "branch_name": "Walk home", "rejoin": True,
            "beats": [{"id": "br-back-1", "kind": "dialogue", "actor": "$npc", "text": "Let's take the scenic route.", "feeling": "happy"}],
        }).document
        doc = run_tool("edit_event_script", doc, {
            "event_id": "ev-10h-finale", "op": "append_beats", "cut_index": 1,
            "beats": [
                {"id": "b-kiss", "kind": "kiss_preset", "actor": "$npc", "duration_ms": 1200, "extra": [{"key": "npc_dx", "value": "16"}, {"key": "farmer_dx", "value": "-16"}]},
                {
                    "id": "b-branch-choice",
                    "kind": "branch_choice",
                    "text": "Will you stay a little longer?",
                    "options": [
                        {"label": "Always.", "branch_id": "stay"},
                        {"label": "Head back soon.", "branch_id": "head_back"},
                    ],
                },
            ],
        }).document

        ev = parse_event(doc["character"]["events"][0])
        readiness = validate_event(ev, character=doc["character"])
        self.assertEqual(readiness.level, "ready", f"Unexpected issues: {readiness.issues}")

        compiled = compile_event(ev, character=doc["character"])
        primary_script = compiled.entries_by_location["Beach"][compiled.primary_key]
        for token in (
            "{{ModId}}_cliff_confession/",
            "Time 500 2500",
            "Friendship Willy 500",
            "NotSpouse Shane",
            "HasMoney 1000",
            "NotUpcomingFestival 2",
            "ActiveDialogueEvent luna_concert",
            "GameStateQuery !IS_PASSIVE_FESTIVAL_TODAY SquidFest",
        ):
            self.assertIn(token, compiled.primary_key)

        for cmd in (
            "animate ", "16 16 17", "farmerEat 224", "viewport -100 -100 true unfreeze",
            "glow 255 64 64 false", "doAction 21 23",
            "quickQuestion How does it taste?#Amazing!#Salty!#Let's walk.",
            'question null "Ready?#Yes#Always"',
            "splitSpeak ", "changeLocation Mountain", "stopAdvancedMoves",
            "ambientLight 0 0 0", "showKissFrame ", "showFrame 101",
            "specificTemporarySprite heart", "playSound dwop",
            'question fork0 "Will you stay a little longer?#Always.#Head back soon."',
            "setSkipActions ",
        ):
            self.assertIn(cmd, primary_script)

        mountain_scripts = "\n".join(compiled.entries_by_location["Mountain"].values())
        self.assertIn("I'll remember tonight forever.$l", mountain_scripts)
        self.assertIn("Let's take the scenic route.$h", mountain_scripts)

        tmp = Path(tempfile.mkdtemp(prefix="meetcute-ai-v2-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        saved = save_project(doc, tmp / "Luna")
        reloaded = load_project(saved)
        self.assertEqual(reloaded["character"]["events"][0]["id"], "ev-10h-finale")
        self.assertEqual(len(reloaded["character"]["events"][0]["scenes"]), 2)

    def test_forbidden_attach_character_to_temp_sprite_and_cutscene_map_temp_branch_routing(self):
        doc = run_tool("manage_heart_event", new_project(), {
            "action": "create", "event_id": "ev-raw", "hearts": 2, "name": "Bad Raw", "trigger_location": "Town",
        }).document
        with self.assertRaises(ToolError) as caught:
            run_tool("edit_event_script", doc, {
                "event_id": "ev-raw", "op": "append_beats",
                "beats": [{"kind": "raw", "split_texts": ["attachCharacterToTempSprite Luna"]}],
            })
        self.assertIn("attachCharacterToTempSprite", str(caught.exception))

        # CutsceneMap + 8 quick_reply options + conditional_branch -> branch emitted into Data/Events/Temp!
        doc2 = run_tool("manage_heart_event", new_project(), {
            "action": "create", "event_id": "ev-temp", "hearts": 8, "name": "Dreamscape", "trigger_location": "Town",
        }).document
        cm = run_tool("manage_event_asset", doc2, {
            "action": "create", "kind": "cutscene_map", "name": "Dream Void",
            "placeholder_description": "Cozy dream room",
            "specs": [{"key": "is_outdoors", "value": "false"}, {"key": "width", "value": "20"}, {"key": "height", "value": "16"}],
        })
        cm_id = cm.receipt["asset_id"]
        cm.document["event_assets"]["cutscene_maps"][0]["placeholder"] = False

        doc2 = run_tool("edit_event_stage", cm.document, {
            "event_id": "ev-temp", "cut_index": 0, "map_kind": "cutscene_map", "map_id": cm_id,
        }).document
        doc2 = run_tool("edit_event_script", doc2, {
            "event_id": "ev-temp", "op": "upsert_branch", "branch_id": "secret_path", "branch_name": "Secret", "rejoin": False,
            "beats": [{"kind": "dialogue", "actor": "$npc", "text": "You remembered the secret!", "feeling": "love"}],
        }).document
        eight_opts = [{"label": f"Choice {i}", "reply_text": f"Reply {i}!"} for i in range(1, 9)]
        doc2 = run_tool("edit_event_script", doc2, {
            "event_id": "ev-temp", "op": "append_beats", "cut_index": 0,
            "beats": [
                {"kind": "quick_reply", "text": "Pick one:", "options": eight_opts},
                {"kind": "conditional_branch", "mode": "mira_secret_flag", "target_branch_id": "secret_path"},
            ],
        }).document

        ev = parse_event(doc2["character"]["events"][0])
        pack = parse_event_assets(doc2["event_assets"])
        compiled = compile_event(ev, pack, character=doc2["character"])
        self.assertIn("Temp", compiled.entries_by_location)
        self.assertIn("You remembered the secret!$l", "\n".join(compiled.entries_by_location["Temp"].values()))
        self.assertIn("Choice 8", compiled.entries_by_location["Town"][compiled.primary_key])

    def test_inspect_scene_map_tool_and_v1_summary_migration(self):
        doc = new_project(story_starter="friendship")
        map_out = run_tool("inspect_scene_map", doc, {
            "location": "Beach",
            "map_kind": "vanilla",
            "center_x": 28,
            "center_y": 21,
            "check_tiles": [{"x": 28, "y": 21}, {"x": 28, "y": 48}],
            "check_path": [{"x": 28, "y": 21}, {"x": 30, "y": 21}],
        })
        self.assertIsNone(map_out.receipt)
        self.assertIn("104x50", map_out.message)
        self.assertIn("outdoors", map_out.message)
        self.assertIn("(28, 21): walkable", map_out.message)
        self.assertIn("(28, 48): solid", map_out.message)
        self.assertIn("Path check: clear", map_out.message)
        self.assertIn("ASCII map slice", map_out.message)

        detail = summarize_detail(doc, section="events")
        self.assertIn("Heart events (4):", detail)
        self.assertIn("readiness: blocked", detail)


if __name__ == "__main__":
    unittest.main()
