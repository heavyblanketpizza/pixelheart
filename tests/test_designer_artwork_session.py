"""Designer chat → image request → local preview, without network access."""
import base64
import json
import unittest
from unittest.mock import Mock, patch

from meetcute_core.pixel_sheets import encode_png, open_png
from meetcute_core.projects import new_project
from meetcute_designer.artwork_tool import ArtworkRequest
from meetcute_designer.config import DesignerConfig, make_provider
from meetcute_designer.providers import ProviderError, StreamCancelled, ToolCall
from meetcute_designer.session import DesignerSession
from tests.designer_support import ScriptedProvider, text_reply, tool_reply
from tests.test_designer_image_providers import GOOGLE, OPENAI, google_result, response
from tests.test_designer_openai import message
from tests.test_designer_providers import FakeResponse
from tests.test_designer_session import MemoryPort, events_of
from tests.test_designer_sheet_preparation import gradient, grid


def art_call(kind="portrait", variant="default", prompt="A tailor with a velvet coat.", call_id="c1", asset_id=None):
    return ToolCall(call_id, "generate_artwork", {"kind": kind, "variant": variant, "prompt": prompt, "asset_id": asset_id})


def scripted_images(*replies):
    provider = ScriptedProvider(replies)
    provider.provider_id = "google"
    provider.image_model = "gemini-nano-banana-3"
    provider.generate_image = Mock(return_value=encode_png(grid(2, 3, portrait=True)))
    return provider


class ArtworkSessionTests(unittest.TestCase):
    def setUp(self):
        self.port = MemoryPort(new_project())

    def test_native_chat_handoff_sends_only_the_prompt_to_the_image_model_and_text_back(self):
        self.port.document["character"]["bio"] = "PRIVATE_NOTES"
        for name, target, kind in (("openai", OPENAI, "portrait"), ("google", GOOGLE, "sprite")):
            with self.subTest(provider=name):
                call = art_call(kind=kind)
                provider = make_provider(DesignerConfig(provider=name, google_api_key="g-key",
                                                        openai_api_key="o-key", openai_model="gpt-6.3-astra"))
                if name == "openai":
                    encoded = base64.b64encode(encode_png(gradient(grid(2, 3, portrait=True)))).decode()
                    start = {"status": "completed", "output": [{"type": "function_call", "name": call.name,
                             "call_id": call.id, "arguments": json.dumps(call.input)}]}
                    image = {"data": [{"b64_json": encoded}]}
                    finish = {"status": "completed", "output": [message("Inspect the preview.")]}
                else:
                    encoded = base64.b64encode(encode_png(gradient(grid(8, 4)))).decode()
                    start = google_result({"functionCall": {"name": call.name, "args": call.input, "id": call.id},
                                           "thoughtSignature": "opaque"})
                    image = google_result({"inlineData": {"mimeType": "image/png", "data": encoded}})
                    finish = google_result({"text": "Inspect the preview."})
                session = DesignerSession(provider, self.port)
                with patch(target, side_effect=[FakeResponse(start), response(image), FakeResponse(finish)]) as opened:
                    events = events_of(session, "Please draw the " + kind)
                self.assertEqual([k for k, _ in events], ["tool_start", "artwork", "assistant", "done"], events)
                first, generation, last = [c.args[0] for c in opened.call_args_list]
                self.assertIn(b"generate_artwork", first.data)
                self.assertNotIn(b"cannot make portraits", first.data)
                self.assertIn(b"PRIVATE_NOTES", first.data)
                self.assertNotIn(b"PRIVATE_NOTES", generation.data)
                self.assertIn(call.input["prompt"].encode(), generation.data)
                header = "Authorization" if name == "openai" else "X-goog-api-key"
                self.assertTrue(first.get_header(header))
                self.assertEqual(first.get_header(header), generation.get_header(header))
                self.assertIn(b"preview shown", last.data)
                self.assertNotIn(encoded.encode(), last.data)
                self.assertNotIn(encoded, repr(session.turns))
                preview = events[1][1]
                self.assertEqual(preview.model, provider.image_model)
                with open_png(preview.png) as sheet:
                    self.assertEqual(sheet.size, (128, 192) if kind == "portrait" else (64, 416))
                    self.assertLessEqual(len(sheet.getcolors()), 65)
                    self.assertEqual(set(sheet.getchannel("A").get_flattened_data()), {0, 255})
                self.assertEqual(self.port.applied, [])

    def test_home_art_and_regeneration_use_the_same_pixel_pass_with_the_right_background(self):
        provider = scripted_images(tool_reply(art_call("residence"), art_call("furniture", call_id="c2")),
                                   text_reply("Review the previews."))
        room = encode_png(gradient(grid(4, 2, background="navy")))
        decor = encode_png(gradient(grid(2, 1)))
        provider.generate_image.side_effect = [room, decor, room, decor]
        session = DesignerSession(provider, self.port)
        events = events_of(session, "Generate wallpaper, flooring and a matching bookcase")
        previews = [payload for kind, payload in events if kind == "artwork"]
        self.assertEqual([p.request.kind for p in previews], ["residence", "furniture"])
        for preview in previews:
            repeat = events_of(session, preview.request)
            self.assertEqual(repeat[1], ("artwork", preview))
        calls = provider.generate_image.call_args_list
        self.assertEqual([c.kwargs for c in calls], [
            {"aspect_ratio": "1:1", "opaque": True}, {"aspect_ratio": "1:1", "opaque": False},
        ] * 2)
        self.assertEqual(self.port.applied, [])

    def test_off_and_other_providers_never_offer_or_execute_the_tool(self):
        for name, model in (("google", ""), ("openai", ""), ("local", "gpt-image-2")):
            provider = scripted_images(tool_reply(art_call()), text_reply("No artwork."))
            provider.provider_id, provider.image_model = name, model
            events_of(DesignerSession(provider, self.port), "Draw a portrait")
            system, tools, _ = provider.calls[0]
            self.assertIn("cannot make portraits", system)
            self.assertNotIn("generate_artwork", [t.name for t in tools])
            provider.generate_image.assert_not_called()
            self.assertTrue(provider.calls[1][2][-1].content[0].is_error)

    def test_both_sheets_in_one_turn_duplicate_calls_do_not_spend_twice(self):
        provider = scripted_images(tool_reply(art_call(), art_call("sprite", "beach", call_id="c2")),
                                   tool_reply(art_call(call_id="c3")), text_reply("Ready."))
        provider.generate_image.side_effect = [encode_png(grid(2, 3, portrait=True)), encode_png(grid(4, 4))]
        events = events_of(DesignerSession(provider, self.port), "Generate portraits and beach sprites")
        self.assertEqual([call.kwargs["aspect_ratio"] for call in provider.generate_image.call_args_list],
                         ["2:3", "1:2"])
        self.assertEqual([p.request.variant for k, p in events if k == "artwork"], [None, "beach"])
        self.assertIn("Beach appearance", provider.generate_image.call_args.args[0])
        self.assertTrue(provider.calls[-1][2][-1].content[0].is_error)

    def test_unusable_images_and_api_failures_never_land_or_retry(self):
        for response_value in (b"not a PNG", ProviderError("auth", "Check image access.")):
            provider = scripted_images(tool_reply(art_call()), tool_reply(art_call(call_id="c2")), text_reply("Oops"))
            provider.generate_image.side_effect = [response_value]
            events = events_of(DesignerSession(provider, self.port), "Draw a portrait")
            self.assertIn("notice", [k for k, _ in events])
            self.assertNotIn("artwork", [k for k, _ in events])
            provider.generate_image.assert_called_once()
            self.assertTrue(provider.calls[1][2][-1].content[0].is_error)
            self.assertFalse(self.port.applied)

    def test_bad_tool_input_cannot_trigger_a_paid_request(self):
        calls = [art_call(kind="other"), art_call(variant="../summer"), art_call(prompt=" "),
                 art_call("residence", "beach"), art_call("furniture", "winter")]
        provider = scripted_images(tool_reply(*calls))
        events_of(DesignerSession(provider, self.port), "draw")
        provider.generate_image.assert_not_called()

    def test_cancel_during_generation_discards_pixels_and_completes_call_history(self):
        for aborted in (True, False):
            provider = scripted_images(tool_reply(art_call(), art_call("sprite", call_id="c2")))
            session = DesignerSession(provider, self.port)

            def stop(*args, **kwargs):
                session.cancel()
                if aborted:
                    raise StreamCancelled()
                return encode_png(grid(2, 3, portrait=True))

            provider.generate_image.side_effect = stop
            events = events_of(session, "Draw both")
            self.assertEqual(events, [("tool_start", "generate_artwork"), ("notice", "Stopped"), ("done", None)])
            self.assertEqual([b.id for b in session.turns[-2].content], ["c1", "c2"])
            provider.generate_image.assert_called_once()
            self.assertFalse(self.port.applied)

    def test_regenerate_is_one_image_call_with_no_replay_of_chat_or_edits(self):
        provider = scripted_images()
        session = DesignerSession(provider, self.port)
        request = ArtworkRequest.from_input(art_call(variant="winter").input)
        events = events_of(session, request)
        self.assertEqual(events[1][1].request, request)
        provider.generate_image.assert_called_once()
        self.assertEqual(provider.calls, [])
        self.assertEqual(session.turns, [])

    def test_event_asset_artwork_targets_pixelate_and_validate_pre_billing(self):
        from meetcute_core.event_assets import EventAssetPack, EventOutfit, PropAsset, TempActorSheet, serialize_event_assets
        from PIL import Image

        pack = EventAssetPack(
            outfits=(EventOutfit(id="outfit_coat", name="Concert Coat", suffix="coat", placeholder=True, placeholder_description="Wool coat"),),
            props=(
                PropAsset(id="prop_cup", slug="tea_cup", name="Tea Cup", frame_width=16, frame_height=16, frame_count=1, placeholder=True, placeholder_description="Steaming cup"),
                PropAsset(id="prop_anim", slug="lantern_anim", name="Animated Lantern", frame_width=16, frame_height=16, frame_count=4, placeholder=True, placeholder_description="4 frames"),
            ),
            temp_actors=(
                TempActorSheet(id="ta_cat", slug="harbor_cat", name="Harbor Cat", frame_width=16, frame_height=16, placeholder=True, placeholder_description="Tuxedo cat"),
            ),
        )
        self.port.document["event_assets"] = serialize_event_assets(pack)

        # Pre-billing validation rejects missing asset_id, unknown asset_id, and animated multi-frame prop BEFORE calling provider!
        bad_calls = [
            art_call("event_outfit_sprite", prompt="Coat", asset_id=None, call_id="b1"),
            art_call("event_outfit_sprite", prompt="Coat", asset_id="missing_id", call_id="b2"),
            art_call("event_prop", prompt="Lantern", asset_id="prop_anim", call_id="b3"),
            art_call("portrait", prompt="Portrait", asset_id="outfit_coat", call_id="b4"),
        ]
        bad_provider = scripted_images(tool_reply(*bad_calls), text_reply("Fixed."))
        bad_session = DesignerSession(bad_provider, self.port)
        events_of(bad_session, "Generate bad event assets")
        bad_provider.generate_image.assert_not_called()
        results = bad_session.turns[-2].content
        self.assertTrue(all(r.is_error for r in results))
        self.assertIn("single-frame props only", results[2].content)

        # Valid outfit sprite + outfit portrait + single-frame prop + 16x16 temp actor all succeed!
        sq_cat = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        for i in range(16):
            c, r = i % 4, i // 4
            sq_cat.paste((80 + i * 5, 90, 120, 255), (c * 16 + 3, r * 16 + 3, c * 16 + 13, r * 16 + 14))
        good_calls = [
            art_call("event_outfit_sprite", prompt="Wool coat walking sheet", asset_id="outfit_coat", call_id="g1"),
            art_call("event_outfit_portrait", prompt="Wool coat portrait sheet", asset_id="outfit_coat", call_id="g2"),
            art_call("event_prop", prompt="Ceramic teacup", asset_id="prop_cup", call_id="g3"),
            art_call("event_temp_actor", prompt="Tuxedo cat 4x4", asset_id="ta_cat", call_id="g4"),
        ]
        good_provider = scripted_images(tool_reply(*good_calls), text_reply("All 4 previews ready."))
        good_provider.generate_image.side_effect = [
            encode_png(gradient(grid(4, 4))),
            encode_png(gradient(grid(2, 3, portrait=True))),
            encode_png(gradient(grid(2, 1))),
            encode_png(gradient(sq_cat)),
        ]
        events = events_of(DesignerSession(good_provider, self.port), "Draw all event assets")
        previews = [payload for kind, payload in events if kind == "artwork"]
        self.assertEqual([p.request.kind for p in previews], ["event_outfit_sprite", "event_outfit_portrait", "event_prop", "event_temp_actor"])
        self.assertEqual([p.request.asset_id for p in previews], ["outfit_coat", "outfit_coat", "prop_cup", "ta_cat"])
        sizes = []
        for p in previews:
            with open_png(p.png) as im:
                sizes.append(im.size)
        self.assertEqual(sizes, [(64, 128), (128, 192), (16, 16), (64, 64)])
        self.assertEqual(
            [c.kwargs["aspect_ratio"] for c in good_provider.generate_image.call_args_list],
            ["1:2", "2:3", "1:1", "1:1"],
        )

    def test_custom_item_16x16_artwork_validates_pre_billing_and_pixelates_cleanly(self):
        from meetcute_core.custom_items import CustomItem, serialize_custom_items

        self.port.document["character"]["custom_items"] = serialize_custom_items([
            CustomItem(
                id="item-frost-tea",
                slug="frost_tea",
                display_name="Herbal Frost Tea",
                placeholder=True,
                placeholder_description="Steaming pale blue teacup with mint leaf",
            )
        ])

        # Missing or unknown custom_item asset_id or non-default variant must fail BEFORE billing!
        bad_calls = [
            art_call("custom_item", prompt="Tea cup", asset_id=None, call_id="ci1"),
            art_call("custom_item", prompt="Tea cup", asset_id="unknown_slug", call_id="ci2"),
            art_call("custom_item", variant="winter", prompt="Tea cup", asset_id="frost_tea", call_id="ci3"),
        ]
        bad_provider = scripted_images(tool_reply(*bad_calls), text_reply("Fixed."))
        bad_session = DesignerSession(bad_provider, self.port)
        events_of(bad_session, "Draw bad custom item")
        bad_provider.generate_image.assert_not_called()
        results = bad_session.turns[-2].content
        self.assertTrue(all(r.is_error for r in results))
        self.assertIn("manage_custom_items", results[1].content)

        # Valid custom_item lookup by slug produces crisp transparent 16x16 RGBA PNG!
        good_provider = scripted_images(
            tool_reply(art_call("custom_item", prompt="Steaming pale blue ceramic teacup", asset_id="frost_tea", call_id="ci_ok")),
            text_reply("Icon ready."),
        )
        good_provider.generate_image.side_effect = [encode_png(gradient(grid(2, 1)))]
        events = events_of(DesignerSession(good_provider, self.port), "Draw frost tea icon")
        previews = [payload for kind, payload in events if kind == "artwork"]
        self.assertEqual(len(previews), 1)
        self.assertEqual((previews[0].request.kind, previews[0].request.asset_id, previews[0].request.title),
                         ("custom_item", "frost_tea", "Signature item icon"))
        self.assertEqual(good_provider.generate_image.call_args.kwargs, {"aspect_ratio": "1:1", "opaque": False})
        with open_png(previews[0].png) as im:
            self.assertEqual(im.size, (16, 16))
            self.assertEqual(set(im.getchannel("A").get_flattened_data()), {0, 255})
