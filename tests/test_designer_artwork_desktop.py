"""Offscreen artwork previews, inline settings, project storage and undo."""
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PIL import Image
from PySide6.QtCore import QSettings, QUrl
from PySide6.QtGui import QImage, QTextDocument
from PySide6.QtWidgets import QApplication, QDialog

from meetcute.app import MainWindow
from meetcute.artwork_changes import ChangeDialog
from meetcute.designer_artwork import build_custom_item_artwork_prompt, build_event_artwork_prompt
from meetcute.designer_config import load_designer_config, save_designer_config
from meetcute.theme import apply_theme
from meetcute_core.custom_items import (
    CustomItem,
    parse_custom_items,
    resolve_custom_item_path,
    serialize_custom_items,
)
from meetcute_core.event_assets import (
    EventAssetPack,
    EventOutfit,
    PropAsset,
    TempActorSheet,
    parse_event_assets,
    resolve_event_asset_path,
    serialize_event_assets,
)
from meetcute_core.exporting import _portable_artwork
from meetcute_core.interior_furniture import preview_frame
from meetcute_core.pixel_sheets import encode_png, open_png
from meetcute_core.projects import copy_project, load_project, new_project, resolve_artwork, save_project
from meetcute_designer.providers import ProviderError
from tests.designer_support import ScriptedProvider, text_reply, tool_reply
from tests.qt_support import QtTestCase
from tests.test_designer_artwork_session import art_call, scripted_images
from tests.test_designer_sheet_preparation import gradient, grid


class ArtworkChatTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        apply_theme(cls.application)

    def setUp(self):
        self.addCleanup(save_designer_config, load_designer_config().as_mapping())
        save_designer_config({"designer/provider": "off"})
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        settings = QSettings(str(Path(temporary.name) / "settings.ini"), QSettings.Format.IniFormat)
        settings_patch = patch("meetcute.game_import.game_import_settings", return_value=settings)
        settings_patch.start()
        self.addCleanup(settings_patch.stop)
        env_patch = patch.dict(os.environ, {
            "MEETCUTE_LIBRARY": str(Path(temporary.name) / "library"),
            "MEETCUTE_PROJECTS": str(Path(temporary.name) / "projects"),
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)
        self.path = Path(temporary.name) / "first" / "character.json"
        self.window = MainWindow()
        self.panel = self.window.designer
        self.panel.inline = True
        self.load(new_project())

    def load(self, document):
        save_project(document, self.path)
        self.window.load_document(document, self.path)

    def tearDown(self):
        self.wait_until(lambda: self.panel.turn is None)
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()
        self.application.processEvents()

    def action(self, key, name="apply"):
        self.panel._anchor_clicked(QUrl(f"artwork:{name}:{key}"))

    def test_chat_home_previews_apply_as_two_separate_undoable_edits(self):
        provider = scripted_images(tool_reply(art_call("residence"), art_call("furniture", call_id="c2")),
                                   text_reply("Choose the art you want."))
        provider.generate_image.side_effect = [encode_png(gradient(grid(4, 2, background="navy"))),
                                               encode_png(gradient(grid(2, 1)))]
        self.panel.set_provider(provider)
        self.panel.send("Generate wallpaper, flooring and a matching decoration")
        room, decor = self.panel._artwork_previews
        self.assertIn("Use finishes in Home", self.panel.transcript.toPlainText())
        self.assertIn("Add furniture to Home", self.panel.transcript.toPlainText())
        self.assertIn("Pixelated", self.panel.transcript.toPlainText())
        for key in (room, decor):
            preview = self.panel.transcript.document().resource(
                QTextDocument.ResourceType.ImageResource, QUrl(f"preview:{key}"))
            source = QImage.fromData(self.panel._artwork_previews[key].png, "PNG")
            self.assertEqual(preview.width(), 192)
            if key == room:
                # Four copies of the wallpaper at 3×, then a row of two floor swatches.
                for x in range(4):
                    self.assertEqual(preview.pixel(x * 48 + 2, 41), source.pixel(0, 13))
                self.assertEqual(preview.pixel(96, 144), source.pixel(16, 0))
            else:
                # Each pixel of this object fills one 6×6 square, with no smoothing.
                for x in range(48, 54):
                    for y in range(48, 54):
                        self.assertEqual(preview.pixel(x, y), source.pixel(8, 8))
            with patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Rejected) as dialog:
                self.action(key, "review")
                dialog.assert_called_once()
        self.assertEqual(self.window.project_snapshot()["world"]["locations"], [])
        before = self.window.project_history.history.undo_count
        self.action(room)
        editor = self.window.world.interior_editor
        self.assertEqual(len(editor.draft.data["surfaces"]), 2, self.panel.transcript.toPlainText())
        self.assertEqual(self.window.project_history.history.undo_count, before + 1)
        self.action(decor)
        self.assertEqual(self.window.project_history.history.undo_count, before + 2)
        piece = editor.draft.data["catalog"][-1]
        with preview_frame(piece, editor.stage_root) as image:
            self.assertEqual(encode_png(image), self.panel._artwork_previews[decor].png)
        self.assertTrue(self.window.project_history.undo())
        self.assertEqual(len(self.window.world.interior_editor.draft.data["surfaces"]), 2)
        self.assertNotIn(piece, self.window.world.interior_editor.draft.data["catalog"])
        self.assertTrue(self.window.project_history.undo())
        self.assertEqual(self.window.project_snapshot()["world"]["locations"], [])

    def test_worker_previews_before_apply_preserves_other_versions_and_supports_undo_and_copy(self):
        doc = new_project()
        for version in ("original", "painted"):
            (self.path.parent / f"{version}.png").write_bytes(encode_png(grid(2, 3, portrait=True)))
        source = {"provider": "local-content-patcher", "source_name": "Earlier template"}
        original = {"original": "original.png", "painted": "painted.png", "selected": "painted", "source": source}
        doc["artwork"]["portrait"] = original
        self.load(doc)
        provider = scripted_images(tool_reply(art_call()), text_reply("Check the result."))
        provider.stream = True
        self.panel.set_provider(provider)
        self.panel.inline = False
        self.panel.send("Draw a portrait sheet")
        self.assertFalse(self.panel.image_controls.isEnabled())
        self.wait_until(lambda: self.panel.turn is None)
        self.assertEqual(self.window.document["artwork"]["portrait"], original)
        self.assertFalse((self.path.parent / "artwork").exists())
        key, = self.panel._artwork_previews
        self.assertIn(f"artwork:apply:{key}", self.panel.transcript.toHtml())
        self.assertEqual(self.panel.transcript.toPlainText().count("Check the result."), 1)
        preview = self.panel.transcript.document().resource(
            QTextDocument.ResourceType.ImageResource, QUrl(f"preview:{key}"))
        self.assertFalse(preview.isNull())
        def read_only_review(dialog):
            self.assertEqual(dialog.apply_button.text(), "Done")
            studio = dialog.candidates["portrait"].studio
            self.assertEqual(studio.reference.label, "Current")
            self.assertEqual(studio.sheet.label, "Proposed")
            self.assertTrue(studio.paint_button.isHidden())
            return QDialog.DialogCode.Accepted

        with patch.object(ChangeDialog, "exec", read_only_review):
            self.action(key, "review")
        self.assertEqual(self.window.document["artwork"]["portrait"], original)
        self.assertFalse((self.path.parent / "artwork").exists())
        with patch.object(ChangeDialog, "exec", return_value=QDialog.DialogCode.Rejected) as declined:
            self.action(key)
            declined.assert_called_once()
        self.assertEqual(self.window.document["artwork"]["portrait"], original)
        self.assertFalse((self.path.parent / "artwork").exists())
        self.window.identity.fields["name"].setText("Latest name")
        before = self.window.project_history.history.undo_count
        with patch.object(ChangeDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            self.action(key)
        self.assertEqual(self.window.artwork.kind, "portrait")
        self.assertEqual(self.window.document["character"]["name"], "Latest name")
        record = self.window.document["artwork"]["portrait"]
        self.assertEqual(record["selected"], "generated")
        self.assertEqual(record["painted"], "painted.png")
        self.assertEqual(record["original"], "original.png")
        self.assertEqual(self.window.artwork.cards["portrait"]["select"].currentData(), "generated")
        path = resolve_artwork(self.window.document, self.path, "portrait")
        self.assertEqual(path.read_bytes(), self.panel._artwork_previews[key].png)
        self.assertEqual(self.window.project_history.history.undo_count, before + 1)
        portable = _portable_artwork(record, "portrait.png")
        self.assertEqual(portable["source"]["provider"], "ai-designer")
        self.assertEqual(portable["source_history"], [source])
        self.window.project_history.undo()
        self.assertEqual(self.window.document["artwork"]["portrait"], original)
        self.window.project_history.redo()
        copied = copy_project(self.window.document, self.path, self.path.parent.parent / "copy" / "character.json")
        self.assertEqual(resolve_artwork(load_project(copied), copied, "portrait").read_bytes(), path.read_bytes())
        self.assertNotIn("velvet coat", copied.read_text())
        self.assertNotIn("data:image", copied.read_text())

    def test_variant_edit_regenerate_and_retired_actions(self):
        provider = scripted_images(tool_reply(art_call("sprite", "beach")), text_reply("Check it."))
        provider.generate_image.return_value = encode_png(grid(4, 4))
        self.panel.set_provider(provider)
        self.window.open_section("artwork")
        self.window.artwork.select_appearance("beach")
        self.assertIn("beach", self.panel.input.placeholderText())
        self.panel.send("Beach sprites")
        key, = self.panel._artwork_previews
        self.action(key, "edit")
        self.assertIn("velvet coat", self.panel.input.toPlainText())
        self.action(key, "regenerate")
        self.assertEqual(len(self.panel._artwork_previews), 2)
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(provider.generate_image.call_count, 2)
        self.window.artwork.select_appearance("winter")
        self.window.artwork.select_kind("portrait")
        with patch("meetcute.designer_artwork.confirm_changes", return_value=True) as confirm:
            self.action(key)
            page, variant, paths, action = confirm.call_args.args
            self.assertIs(page, self.window.artwork)
            self.assertEqual((variant, list(paths), action), ("beach", ["sprite"], "Use generated sheet"))
            self.assertFalse(paths["sprite"].exists())
        self.assertEqual(self.window.artwork.kind, "sprite")
        self.assertEqual(self.window.artwork.variant, "beach")
        self.assertIsNone(self.window.document["artwork"]["sprite"])
        self.assertIsNotNone(resolve_artwork(self.window.document, self.path, "sprite", variant="beach"))
        self.load(new_project())
        self.assertEqual(self.panel.input.toPlainText(), "")
        self.assertFalse(self.panel._artwork_previews)
        self.action(key)
        self.action(key, "regenerate")
        self.assertEqual(provider.generate_image.call_count, 2)
        self.assertNotIn("variants", self.window.document["artwork"])

    def test_image_options_switch_in_place_without_resetting_chat_or_reasoning(self):
        for provider, model, option, level in (("google", "gemini-4-neon", "gemini-nano-banana-2.1", "MINIMAL"),
                                               ("openai", "gpt-6.3-astra", "gpt-image-2.6-flare", "MAX")):
            save_designer_config({"designer/provider": provider, f"designer/{provider}_api_key": "fake",
                                  f"designer/{provider}_model": model, f"designer/{provider}_thinking_level": "HIGH"})
            self.panel.refresh_from_settings()
            session = self.panel.session
            controls = self.panel.image_controls
            self.assertFalse(controls.isHidden())
            controls.model.setCurrentIndex(controls.model.findData(option))
            controls.effort.setCurrentIndex(controls.effort.findData(level))
            self.assertEqual(session.provider.image_effort, level)
            self.assertEqual(session.provider.image_model, option)
            config = load_designer_config()
            self.assertEqual((config.image_model, config.image_effort), (option, level))
            self.panel.refresh_from_settings()
            self.assertIs(self.panel.session, session)
            self.assertEqual(session.provider.thinking_level, "HIGH")
            controls.model.setCurrentIndex(controls.model.findData(""))
            self.assertTrue(controls.effort.isHidden())
            self.assertEqual(session.provider.image_model, "")
            self.assertEqual(load_designer_config().image_model, "")

    def test_cancelled_save_failure_and_failure_after_generation_never_replay_or_apply(self):
        provider = scripted_images(tool_reply(art_call()), ProviderError("offline", "No connection"))
        self.panel.set_provider(provider)
        self.panel.send("Please generate art")
        key, = self.panel._artwork_previews
        self.assertNotIn("action:retry", self.panel.transcript.toHtml())
        self.panel._anchor_clicked(QUrl("action:retry"))
        provider.generate_image.assert_called_once()
        with patch.object(ChangeDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            with patch.object(self.window, "ensure_saved", return_value=False):
                self.action(key)
            with patch("meetcute.designer_artwork.import_generated_artwork", side_effect=OSError("Read only")):
                self.action(key)
        self.assertIn("Read only", self.panel.transcript.toPlainText())
        self.assertIsNone(self.window.document["artwork"]["portrait"])
        self.assertFalse((self.path.parent / "artwork").exists())

    def test_event_asset_artwork_all_four_kinds_apply_clear_placeholder_and_undo_atomically(self):
        doc = new_project()
        doc["character"]["name"] = "Mira"
        doc["event_assets"] = serialize_event_assets(EventAssetPack(
            outfits=(EventOutfit(
                id="outfit_concert",
                name="Concert Coat",
                suffix="concert",
                placeholder=True,
                placeholder_description="Midnight blue velvet coat",
            ),),
            props=(PropAsset(
                id="prop_lantern",
                slug="golden_lantern",
                name="Golden Lantern",
                frame_width=16,
                frame_height=16,
                frame_count=1,
                placeholder=True,
                placeholder_description="Warm glowing brass lantern",
            ),),
            temp_actors=(TempActorSheet(
                id="actor_fox",
                slug="stray_fox",
                name="Stray Fox",
                actor_subtype="animal",
                frame_width=16,
                frame_height=32,
                placeholder=True,
                placeholder_description="Fluffy russet valley fox",
            ),),
        ))
        self.load(doc)

        prop_img = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        prop_img.paste((220, 170, 50, 255), (6, 4, 26, 28))

        provider = scripted_images(
            tool_reply(
                art_call("event_outfit_portrait", asset_id="outfit_concert", prompt="Mira in velvet coat", call_id="c1"),
                art_call("event_outfit_sprite", asset_id="outfit_concert", prompt="Mira walking in velvet coat", call_id="c2"),
                art_call("event_prop", asset_id="prop_lantern", prompt="Golden brass lantern", call_id="c3"),
                art_call("event_temp_actor", asset_id="actor_fox", prompt="Fluffy valley fox", call_id="c4"),
            ),
            text_reply("All four previews are ready."),
        )
        provider.generate_image.side_effect = [
            encode_png(grid(2, 3, portrait=True)),
            encode_png(grid(4, 4)),
            encode_png(prop_img),
            encode_png(grid(4, 4)),
        ]
        self.panel.set_provider(provider)
        self.panel.send("Generate all Heart Event assets")

        keys = list(self.panel._artwork_previews)
        self.assertEqual(len(keys), 4)
        k_portrait, k_sprite, k_prop, k_actor = keys
        transcript_text = self.panel.transcript.toPlainText()
        self.assertIn('Apply to "Concert Coat"', transcript_text)
        self.assertIn('Apply to "Golden Lantern"', transcript_text)
        self.assertIn('Apply to "Stray Fox"', transcript_text)

        # Cancelled review dialog writes nothing
        with patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Rejected) as rejected:
            self.action(k_prop, "review")
            rejected.assert_called_once()
        self.assertFalse((self.path.parent / "event_assets").exists())

        # 1. Apply event_outfit_portrait BEFORE sprite -> attaches portrait_ref, KEEPS placeholder=True
        before = self.window.project_history.history.undo_count
        self.action(k_portrait)
        self.assertEqual(self.window.project_history.history.undo_count, before + 1)
        pack = parse_event_assets(self.window.document["event_assets"])
        outfit = pack.get_outfit("outfit_concert")
        self.assertIsNotNone(outfit.portrait_ref)
        self.assertTrue(str(outfit.portrait_ref).startswith("event_assets/outfits/"))
        self.assertIsNone(outfit.sprite_ref)
        self.assertTrue(outfit.placeholder)
        p_file = resolve_event_asset_path(outfit.portrait_ref, self.path.parent)
        self.assertTrue(p_file.is_file())
        with open_png(p_file.read_bytes()) as img:
            self.assertEqual(img.size, (128, 192))

        # 2. Apply event_outfit_sprite -> attaches sprite_ref AND clears placeholder=False
        self.action(k_sprite)
        self.assertEqual(self.window.project_history.history.undo_count, before + 2)
        pack = parse_event_assets(self.window.document["event_assets"])
        outfit = pack.get_outfit("outfit_concert")
        self.assertIsNotNone(outfit.sprite_ref)
        self.assertIsNotNone(outfit.portrait_ref)
        self.assertFalse(outfit.placeholder)
        s_file = resolve_event_asset_path(outfit.sprite_ref, self.path.parent)
        self.assertTrue(s_file.is_file())
        with open_png(s_file.read_bytes()) as img:
            self.assertEqual(img.size, (64, 128))

        # 3. Apply event_prop -> saves event_assets/props/golden_lantern.png, clears placeholder
        self.action(k_prop)
        self.assertEqual(self.window.project_history.history.undo_count, before + 3)
        pack = parse_event_assets(self.window.document["event_assets"])
        prop = pack.get_prop("prop_lantern")
        self.assertEqual(prop.texture_ref, "event_assets/props/golden_lantern.png")
        self.assertFalse(prop.placeholder)
        prop_file = resolve_event_asset_path(prop.texture_ref, self.path.parent)
        self.assertTrue(prop_file.is_file())
        with open_png(prop_file.read_bytes()) as img:
            self.assertEqual(img.size, (16, 16))

        # 4. Apply event_temp_actor -> saves event_assets/actors/stray_fox.png, clears placeholder
        self.action(k_actor)
        self.assertEqual(self.window.project_history.history.undo_count, before + 4)
        pack = parse_event_assets(self.window.document["event_assets"])
        actor = pack.get_temp_actor("actor_fox")
        self.assertEqual(actor.sprite_ref, "event_assets/actors/stray_fox.png")
        self.assertFalse(actor.placeholder)
        actor_file = resolve_event_asset_path(actor.sprite_ref, self.path.parent)
        self.assertTrue(actor_file.is_file())
        with open_png(actor_file.read_bytes()) as img:
            self.assertEqual(img.size, (64, 128))

        # Canonical asset receipt anchors landed in chat
        html_out = self.panel.transcript.toHtml()
        self.assertIn("story:asset:outfit:outfit_concert", html_out)
        self.assertIn("story:asset:prop:prop_lantern", html_out)
        self.assertIn("story:asset:temp_actor:actor_fox", html_out)

        # Single atomic Undo reverts actor cleanly back to placeholder=True
        self.assertTrue(self.window.project_history.undo())
        undone_actor = parse_event_assets(self.window.document["event_assets"]).get_temp_actor("actor_fox")
        self.assertTrue(undone_actor.placeholder)
        self.assertIsNone(undone_actor.sprite_ref)

        # Redo brings it right back
        self.assertTrue(self.window.project_history.redo())
        redone_actor = parse_event_assets(self.window.document["event_assets"]).get_temp_actor("actor_fox")
        self.assertFalse(redone_actor.placeholder)
        self.assertEqual(redone_actor.sprite_ref, "event_assets/actors/stray_fox.png")

    def test_build_event_artwork_prompt_and_studio_generate_signal_with_fallback(self):
        doc = new_project()
        doc["character"]["name"] = "Mira"
        doc["character"]["occupation"] = "Violinist"
        doc["event_assets"] = serialize_event_assets(EventAssetPack(
            outfits=(EventOutfit(id="outfit_gala", name="Gala Dress", suffix="gala", placeholder=True,
                                 placeholder_description="Emerald silk evening gown"),),
            props=(PropAsset(id="prop_violin", slug="violin", name="Maple Violin", frame_width=16, frame_height=16,
                             placeholder=True, placeholder_description="Polished maple violin"),),
        ))
        self.load(doc)

        prompt = build_event_artwork_prompt(doc, "outfit", "outfit_gala")
        self.assertIn("event_outfit_sprite", prompt)
        self.assertIn("Mira", prompt)
        self.assertIn("Violinist", prompt)
        self.assertIn("Gala Dress", prompt)
        self.assertIn("outfit_gala", prompt)
        self.assertIn("Emerald silk evening gown", prompt)

        p_prompt = build_event_artwork_prompt(doc, "outfit_portrait", "outfit_gala")
        self.assertIn("event_outfit_portrait", p_prompt)

        # Studio signal with artwork enabled opens designer dock with tailored editable prompt
        self.panel.set_provider(scripted_images())
        self.window.story.generateEventArtworkRequested.emit("prop", "prop_violin", "Warm amber varnish")
        self.assertFalse(self.panel.isHidden())
        self.assertIn("event_prop", self.panel.input.toPlainText())
        self.assertIn("Maple Violin", self.panel.input.toPlainText())
        self.assertIn("Warm amber varnish", self.panel.input.toPlainText())

        # Studio signal with artwork disabled falls back to manual paint surface via focus_receipt
        self.panel.input.clear()
        self.panel.set_provider(ScriptedProvider([]))
        with patch.object(self.window.story, "focus_receipt", return_value=True) as focus_mock:
            self.window.story.generateEventArtworkRequested.emit("prop", "prop_violin", "")
            focus_mock.assert_called_once_with("story:asset-fix:prop:prop_violin")

        # AI-L3 part B: Non-generatable kinds ('clip', 'cutscene_map') raise ValueError in build_event_artwork_prompt
        # and route cleanly to story:asset-fix: even when AI artwork generation IS enabled!
        for unsupported in ("clip", "cutscene_map", "unknown_kind"):
            with self.assertRaises(ValueError):
                build_event_artwork_prompt(doc, unsupported, "asset_1")

        self.panel.set_provider(scripted_images())
        self.assertTrue(self.panel.is_artwork_enabled())
        for unsupported, aid in (("clip", "clip_toast"), ("cutscene_map", "map_cliff")):
            self.panel.input.clear()
            with patch.object(self.window.story, "focus_receipt", return_value=True) as focus_mock:
                ok = self.window.request_event_artwork_generation(unsupported, aid)
                self.assertTrue(ok)
                focus_mock.assert_called_once_with(f"story:asset-fix:{unsupported}:{aid}")
            self.assertEqual(self.panel.input.toPlainText(), "")

            with patch.object(self.window.story, "focus_receipt", return_value=True) as focus_mock:
                ok_uri = self.window.focus_receipt(f"story:asset-gen:{unsupported}:{aid}:event:ev_1")
                self.assertTrue(ok_uri)
                focus_mock.assert_called_once_with(f"story:asset-fix:{unsupported}:{aid}:event:ev_1")
            self.assertEqual(self.panel.input.toPlainText(), "")

    def test_custom_item_16x16_artwork_prompt_preview_apply_hash_collision_and_atomic_undo(self):
        doc = new_project()
        doc["character"]["name"] = "Maren"
        doc["character"]["custom_items"] = serialize_custom_items([
            CustomItem(
                id="item_tea",
                slug="silverleaf_tea",
                display_name="Silverleaf Tea",
                description="Steeped with crushed silverleaf needles and citrus peel.",
                placeholder=True,
                placeholder_description="Warm ceramic teacup with pale mint steam",
            ),
        ])
        self.load(doc)

        prompt = build_custom_item_artwork_prompt(doc, "item_tea")
        self.assertIn("custom_item", prompt)
        self.assertIn("Maren", prompt)
        self.assertIn("Silverleaf Tea", prompt)
        self.assertIn("silverleaf_tea", prompt)
        self.assertIn("Warm ceramic teacup", prompt)

        first_img = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        first_img.paste((90, 175, 130, 255), (6, 8, 26, 28))
        second_img = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        second_img.paste((215, 135, 65, 255), (6, 8, 26, 28))

        provider = scripted_images(
            tool_reply(art_call("custom_item", asset_id="silverleaf_tea", prompt="Ceramic teacup", call_id="c1")),
            text_reply("First icon ready."),
            tool_reply(art_call("custom_item", asset_id="silverleaf_tea", prompt="Amber ceramic teacup", call_id="c2")),
            text_reply("Second icon ready."),
        )
        provider.generate_image.side_effect = [encode_png(first_img), encode_png(second_img)]
        self.panel.set_provider(provider)
        self.panel.send("Generate a 16x16 icon for Silverleaf Tea")

        k1, = self.panel._artwork_previews
        self.assertIn('Apply to "Silverleaf Tea"', self.panel.transcript.toPlainText())
        self.assertIn("Review pixel art", self.panel.transcript.toPlainText())
        preview_img = self.panel.transcript.document().resource(
            QTextDocument.ResourceType.ImageResource, QUrl(f"preview:{k1}"),
        )
        self.assertFalse(preview_img.isNull())
        self.assertEqual(preview_img.width(), 16 * 8 + 24)

        # Cancelled review writes nothing
        with patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Rejected) as rejected:
            self.action(k1, "review")
            rejected.assert_called_once()
        self.assertFalse((self.path.parent / "custom_items").exists())

        # Apply saves custom_items/silverleaf_tea.png, clears placeholder, and records 1 Undo step
        before = self.window.project_history.history.undo_count
        self.action(k1)
        self.assertEqual(self.window.project_history.history.undo_count, before + 1)
        items = parse_custom_items(self.window.document["character"].get("custom_items"))
        self.assertEqual(items[0].sprite_ref, "custom_items/silverleaf_tea.png")
        self.assertFalse(items[0].placeholder)
        first_file = resolve_custom_item_path(self.path.parent, items[0].sprite_ref)
        self.assertTrue(first_file.is_file())
        with open_png(first_file.read_bytes()) as img:
            self.assertEqual(img.size, (16, 16))
        self.assertIn("item:silverleaf_tea", self.panel.transcript.toHtml())

        # Second distinct apply writes a content-hash filename so Undo history's original PNG stays intact
        self.panel.send("Try an amber ceramic teacup")
        k2 = [k for k in self.panel._artwork_previews if k != k1][0]
        self.action(k2)
        items2 = parse_custom_items(self.window.document["character"].get("custom_items"))
        self.assertNotEqual(items2[0].sprite_ref, "custom_items/silverleaf_tea.png")
        self.assertTrue(str(items2[0].sprite_ref).startswith("custom_items/silverleaf_tea_"))
        self.assertTrue(first_file.is_file())
        second_file = resolve_custom_item_path(self.path.parent, items2[0].sprite_ref)
        self.assertTrue(second_file.is_file())
        self.assertNotEqual(first_file.read_bytes(), second_file.read_bytes())

        # Undo restores first PNG ref; second Undo restores placeholder=True
        self.assertTrue(self.window.project_history.undo())
        self.assertEqual(
            parse_custom_items(self.window.document["character"].get("custom_items"))[0].sprite_ref,
            "custom_items/silverleaf_tea.png",
        )
        self.assertTrue(self.window.project_history.undo())
        reverted = parse_custom_items(self.window.document["character"].get("custom_items"))[0]
        self.assertTrue(reverted.placeholder)
        self.assertIsNone(reverted.sprite_ref)
