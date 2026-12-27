"""Headless Qt desktop tests for Wave 3B creative studios, human dialogue codec, and StageCanvas upgrades."""
from __future__ import annotations

import ast
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

from meetcute.events.animation_studio import AnimationStudioDialog, EventArtLibraryDialog, _StudioFilmstripCell
from meetcute.events.dialogue_codec import (
    DecodedDialogue,
    HEART_TOKEN,
    box_index_at_cursor,
    clean_story_snippet,
    decode_dialogue_for_editor,
    emotion_code_to_index,
    emotion_index_to_code,
    encode_dialogue_from_editor,
)
from meetcute.events.outfit_dialog import CreateEventOutfitDialog
from meetcute.events.prop_fx_picker import PropFxPicker, PropFxPickerDialog
from meetcute.events.scene_cut_dialog import SceneTileBuilderDialog
from meetcute.events.sprite_frame_picker import SpriteFramePicker
from meetcute.pixel_painter import PixelPainterDialog
from meetcute.theme import apply_theme
from meetcute_core.event_assets import (
    AnimationClip,
    CutsceneMap,
    EventAssetPack,
    EventOutfit,
    FrameStep,
    PropAsset,
    TempActorSheet,
)
from meetcute_core.pixel_layers import blank_painting
from meetcute_core.pixel_sheets import encode_png
from meetcute_core.story import InitialPropPlacement, PropAction


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_colored_sprite(rows: int = 6, color: tuple[int, int, int, int] = (50, 140, 210, 255)) -> Image.Image:
    img = Image.new("RGBA", (64, rows * 32), (0, 0, 0, 0))
    px = img.load()
    for r in range(rows):
        for c in range(4):
            tint = (
                (color[0] + r * 20) % 255,
                (color[1] + c * 25) % 255,
                color[2],
                255,
            )
            for y in range(r * 32 + 4, (r + 1) * 32 - 4):
                for x in range(c * 16 + 3, (c + 1) * 16 - 3):
                    px[x, y] = tint
    return img


def _make_colored_portrait(color: tuple[int, int, int, int] = (200, 110, 90, 255)) -> Image.Image:
    img = Image.new("RGBA", (128, 192), (0, 0, 0, 0))
    px = img.load()
    for y in range(8, 56):
        for x in range(8, 56):
            px[x, y] = color
    return img


class TestDialogueCodec(unittest.TestCase):
    def test_standard_dialogue_roundtrip_tokens_and_emotions(self) -> None:
        raw = "Ah, @ — right on time!${handsome^beautiful}$<$h"
        decoded = decode_dialogue_for_editor(raw)
        self.assertEqual(
            decoded,
            DecodedDialogue(
                human_text=f"Ah, {{Farmer}} — right on time!{{handsome / beautiful}}{HEART_TOKEN}",
                emotion_code="$h",
                is_raw_control_line=False,
                box_emotions=("$h",),
            ),
        )
        self.assertNotIn("$h", decoded.human_text)
        self.assertNotIn("@", decoded.human_text)
        self.assertEqual(encode_dialogue_from_editor(decoded.human_text, decoded.emotion_code), raw)
        self.assertEqual(
            encode_dialogue_from_editor("Ah, {Farmer} — right on time!{handsome / beautiful}{Heart}", "$h"),
            raw,
        )

        # Numeric custom portrait emotion ($0..$15)
        custom = decode_dialogue_for_editor("Look closely.$14")
        self.assertEqual(custom.human_text, "Look closely.")
        self.assertEqual(custom.emotion_code, "$14")
        self.assertEqual(encode_dialogue_from_editor(custom.human_text, "$14"), "Look closely.$14")
        self.assertEqual(encode_dialogue_from_editor("Neutral line", "$0"), "Neutral line")
        self.assertEqual(emotion_code_to_index("$l"), 4)
        self.assertEqual(emotion_index_to_code(4), "$l")
        self.assertEqual(emotion_index_to_code(12), "$12")

    def test_multi_box_dialogue_preserves_box_emotions_and_cursor_mapping(self) -> None:
        raw = "First box for @!$h#$b#Second box turns quiet.$s"
        decoded = decode_dialogue_for_editor(raw)
        self.assertFalse(decoded.is_raw_control_line)
        self.assertEqual(decoded.human_text, "First box for {Farmer}!\n--- Next box ---\nSecond box turns quiet.")
        self.assertEqual(decoded.box_emotions, ("$h", "$s"))
        self.assertEqual(decoded.emotion_code, "$s")
        self.assertEqual(box_index_at_cursor(decoded.human_text, 4), 0)
        self.assertEqual(box_index_at_cursor(decoded.human_text, len(decoded.human_text) - 2), 1)
        self.assertEqual(
            encode_dialogue_from_editor(
                decoded.human_text,
                decoded.emotion_code,
                box_emotions=decoded.box_emotions,
            ),
            raw,
        )

    def test_canonical_control_lines_stay_safe_in_raw_mode(self) -> None:
        samples = (
            "$q 123 null#Do you like rain?#$r 123 50 Yes#Yes!#$r 123 -10 No#No.",
            "$p 456#Glad you came back!|Nice to meet you.",
            "$y 'Do you play music?_Yes_Awesome!_No_Fair enough.'",
            "Secret line.#$e#Next time we meet.",
            "$c 0.5#Heads!#Tails!",
            "$d Bus#The bus is fixed!|The bus is broken.",
            "Remember this.$k",
        )
        for sample in samples:
            with self.subTest(sample=sample):
                decoded = decode_dialogue_for_editor(sample)
                self.assertTrue(decoded.is_raw_control_line)
                self.assertEqual(decoded.human_text, sample)
                self.assertEqual(encode_dialogue_from_editor(decoded.human_text, "$h", raw_mode=True), sample)

    def test_clean_story_snippet_strips_all_raw_syntax(self) -> None:
        self.assertEqual(
            clean_story_snippet("Ah, @ — right on time!$h#$b#Stay for tea, @.$12", farmer_name="Robin"),
            "Ah, Robin — right on time! / Stay for tea, Robin.",
        )
        self.assertEqual(
            clean_story_snippet("$q 12 null#Will you stay?#$r 12 20 Yes#Yes!#$r 12 -10 No#No."),
            "Will you stay?",
        )
        truncated = clean_story_snippet("This is a very long Stardew dialogue line for @!$h", max_len=24)
        self.assertEqual(len(truncated), 24)
        self.assertTrue(truncated.endswith("\u2026"))
        self.assertNotIn("@", truncated)
        self.assertNotIn("$h", truncated)


class TestAnimationStudioAndArtLibrary(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _app()
        apply_theme(cls.app, content_root=None)

    def _pump(self) -> None:
        self.app.processEvents()
        self.app.processEvents()

    def test_animation_studio_840x580_all_controls_visible_above_fold_zero_clipping(self) -> None:
        sheet = _make_colored_sprite(rows=6)
        clip = AnimationClip(
            id="clip-toast",
            name="Golden Goblet Toast",
            target_actor="$npc",
            steps=(FrameStep(16, 1), FrameStep(17, 2), FrameStep(18, 1), FrameStep(19, 1)),
            frame_ms=180,
            mode="loop",
        )
        assets = EventAssetPack(
            clips=(clip,),
            outfits=(EventOutfit(id="o1", name="Gala Coat", actor_id="$npc", suffix="Gala"),),
            sprite_row_labels={4: "Goblet", 5: "Toast"},
        )
        dlg = AnimationStudioDialog(
            actor="$npc",
            actor_name="Maren",
            assets=assets,
            sprite_image=sheet,
            initial_clip=clip,
            art_brief="Maren raises a golden goblet and takes a slow sip, 4 frames.",
        )
        try:
            dlg.resize(840, 580)
            dlg.show()
            self._pump()

            self.assertEqual((dlg.width(), dlg.height()), (840, 580))
            self.assertTrue(dlg.art_brief_banner.isVisible())
            self.assertIn("golden goblet", dlg.art_brief_label.text())

            must_fit = (
                ("art_brief_banner", dlg.art_brief_banner),
                ("custom_grid", dlg.custom_grid),
                ("custom_scroll", dlg.custom_scroll),
                ("draw_pose_row_btn", dlg.draw_pose_row_btn),
                ("walk_toggle_btn", dlg.walk_toggle_btn),
                ("mini_preview_label", dlg.mini_preview_label),
                ("frame_ms_spin", dlg.frame_ms_spin),
                ("speed_300", dlg.speed_buttons[300]),
                ("speed_180", dlg.speed_buttons[180]),
                ("speed_120", dlg.speed_buttons[120]),
                ("speed_80", dlg.speed_buttons[80]),
                ("playback_mode_combo", dlg.playback_mode_combo),
                ("strip_scroll", dlg.strip_scroll),
                ("clip_name_edit", dlg.clip_name_edit),
                ("save_only_btn", dlg.save_only_btn),
                ("save_clip_btn", dlg.save_clip_btn),
            )
            for name, widget in must_fit:
                self.assertTrue(widget.isVisible(), f"{name} must be visible above fold at 840x580")
                tl = widget.mapTo(dlg, QPoint(0, 0))
                br = widget.mapTo(dlg, widget.rect().bottomRight())
                self.assertGreaterEqual(tl.x(), 0, f"{name} clipped left at x={tl.x()}")
                self.assertGreaterEqual(tl.y(), 0, f"{name} clipped top at y={tl.y()}")
                self.assertLessEqual(br.x(), dlg.width(), f"{name} clipped right at x={br.x()} > {dlg.width()}")
                self.assertLessEqual(br.y(), dlg.height(), f"{name} clipped bottom at y={br.y()} > {dlg.height()}")

            # Speed pills, playback mode, QTimer preview, and Save & apply clip work end-to-end
            # V-B2 + V-M3: Zero top-bar overlap, unclipped spinboxes >=26px, full-width sprite grid
            top_widgets = (
                dlg.actor_label,
                dlg.actor_combo,
                dlg.outfit_label,
                dlg.outfit_combo,
                dlg.flip_check,
                dlg.label_row_btn,
            )
            prev_right = -1
            for w in top_widgets:
                left = w.mapTo(dlg, QPoint(0, 0)).x()
                right = w.mapTo(dlg, w.rect().bottomRight()).x()
                self.assertGreater(left, prev_right, f"Top-bar overlap near {w.accessibleName() or w.text()!r}")
                prev_right = right
            self.assertGreaterEqual(dlg.frame_ms_spin.height(), 26)
            cells = dlg.strip_host.findChildren(_StudioFilmstripCell)
            self.assertEqual(len(cells), 4)
            for cell in cells:
                self.assertGreaterEqual(cell.width(), 86)
                self.assertGreaterEqual(cell.repeat_spin.height(), 26)
            self.assertGreaterEqual(dlg.custom_grid.width(), dlg.custom_scroll.viewport().width() - 4)
            self.assertGreaterEqual(dlg.custom_grid.width(), 300)

            self.assertTrue(dlg._preview_timer.isActive())
            dlg.speed_buttons[120].click()
            self.assertEqual(dlg.frame_ms_spin.value(), 120)
            dlg.playback_mode_combo.setCurrentIndex(dlg.playback_mode_combo.findData("ping_pong"))
            dlg.add_filmstrip_frame(20, 3)

            saved: list[AnimationClip] = []
            dlg.clipSaved.connect(saved.append)
            dlg.save_clip_btn.click()
            self.assertEqual(len(saved), 1)
            self.assertTrue(dlg.apply_requested())
            self.assertEqual(saved[0].frame_ms, 120)
            self.assertEqual(saved[0].mode, "ping_pong")
            self.assertEqual(saved[0].steps[-1], FrameStep(20, 3))
            action = dlg.result_sprite_action("sa-1")
            self.assertEqual(action.mode, "animate")
            self.assertEqual(action.clip_id, saved[0].id)
            self.assertFalse(dlg._preview_timer.isActive())
        finally:
            dlg.dispose()
            dlg.close()

    def test_animation_studio_farmer_poses_and_paint_new_pose_row_brief(self) -> None:
        dlg = AnimationStudioDialog(actor="farmer", actor_name="Farmer")
        try:
            self.assertTrue(dlg.npc_sheet_host.isHidden())
            self.assertFalse(dlg.farmer_shelf_host.isHidden())
            dlg._farmer_pose_cards[101].click()
            self.assertEqual(dlg.filmstrip_steps(), (FrameStep(101, 1),))
        finally:
            dlg.dispose()
            dlg.close()

        # Paint new pose row forwards focus_row, reference_frame=0, and art_brief to PixelPainterDialog
        sheet = _make_colored_sprite(rows=5)
        npc_dlg = AnimationStudioDialog(
            actor="$npc",
            actor_name="Maren",
            sprite_image=sheet,
            art_brief="Raise wine goblet cleanly",
        )
        captured: dict = {}

        class _FakePainter:
            def __init__(self, doc, **kwargs):
                captured["doc"] = doc
                captured["kwargs"] = kwargs
                self.result_png = encode_png(doc.flatten())

            def exec(self):
                return QDialog.DialogCode.Accepted

            def deleteLater(self):
                pass

        try:
            with patch("meetcute.events.animation_studio.PixelPainterDialog", _FakePainter):
                res = npc_dlg.open_paint_pose_row()
            self.assertIsNotNone(res)
            self.assertEqual(captured["kwargs"]["focus_row"], 5)
            self.assertEqual(captured["kwargs"]["reference_frame"], 0)
            self.assertEqual(captured["kwargs"]["art_brief"], "Raise wine goblet cleanly")
        finally:
            npc_dlg.dispose()
            npc_dlg.close()

    def test_event_art_library_five_tabs_placeholders_and_ai_buttons(self) -> None:
        assets = EventAssetPack(
            clips=(
                AnimationClip(
                    id="clip-1",
                    name="Guitar Solo",
                    steps=(FrameStep(16, 1),),
                    placeholder=True,
                    placeholder_description="Strumming acoustic guitar on pier",
                ),
            ),
            outfits=(
                EventOutfit(
                    id="outfit-1",
                    name="Starlit Gala",
                    suffix="Gala",
                    placeholder=True,
                    placeholder_description="Deep emerald velvet evening coat",
                ),
            ),
            props=(
                PropAsset(
                    id="prop-1",
                    slug="lantern",
                    name="Brass Lantern",
                    placeholder=True,
                    placeholder_description="Warm hanging brass lantern",
                ),
            ),
            temp_actors=(
                TempActorSheet(
                    id="ta-1",
                    slug="sailboat",
                    name="Sailboat",
                    display_name="Moonlit Skiff",
                    frame_width=48,
                    frame_height=32,
                ),
            ),
            cutscene_maps=(
                CutsceneMap(
                    id="cm-1",
                    slug="starlit_cliff",
                    name="Starlit Cliff",
                    placeholder=True,
                    placeholder_description="Moonlit cliffside overlooking ocean",
                ),
            ),
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            painted_dir = root / "artwork" / "painted"
            painted_dir.mkdir(parents=True, exist_ok=True)
            winter_rel = "artwork/painted/winter_sprite.png"
            beach_rel = "artwork/painted/beach_portrait.png"
            (root / winter_rel).write_bytes(encode_png(_make_colored_sprite(rows=4)))
            (root / beach_rel).write_bytes(encode_png(_make_colored_portrait()))
            artwork = {
                "variants": {
                    "winter": {
                        "sprite": {"original": winter_rel, "painted": winter_rel, "selected": "painted"},
                        "portrait": None,
                    },
                    "beach": {
                        "sprite": None,
                        "portrait": beach_rel,
                    },
                }
            }
            dlg = EventArtLibraryDialog(
                assets,
                character={"name": "Maren"},
                artwork=artwork,
                project_root=root,
                artwork_enabled=True,
                initial_tab="outfit",
                selected_asset_id="outfit-1",
            )
            try:
                dlg.show()
                self._pump()
                self.assertEqual(dlg.tabs.count(), 5)
                self.assertEqual(
                    [dlg.tabs.tabText(i) for i in range(5)],
                    ["Animations", "Outfits", "Props && FX", "Cameos", "Private sets"],
                )
                # V-H2: Zero unescaped '&', all 5 tabs fit inside 820px with no scroll overflow, zero '+ +' New buttons
                tab_bar = dlg.tabs.tabBar()
                for i in range(dlg.tabs.count()):
                    self.assertIsNone(re.search(r"(?<!&)&(?!&)", dlg.tabs.tabText(i)))
                self.assertLessEqual(tab_bar.tabRect(dlg.tabs.count() - 1).right(), dlg.tabs.width())
                for kind in ("clip", "outfit", "prop", "temp_actor", "cutscene_map"):
                    nbtn = dlg.new_button_for_kind(kind)
                    self.assertIsNotNone(nbtn)
                    self.assertFalse(nbtn.icon().isNull())
                    self.assertFalse(nbtn.text().lstrip().startswith("+"), f"Double plus on {nbtn.text()!r}")

                self.assertEqual(dlg.active_tab_kind(), "outfit")
                self.assertTrue(dlg.placeholder_summary.isVisible())
                self.assertIn("4 placeholders", dlg.placeholder_summary.text())

                # V-B1: Outfits tab includes EventOutfit + read-only synced Winter & Beach variants without TypeError
                outfit_cards = dlg.cards_for_kind("outfit")
                self.assertEqual(len(outfit_cards), 3)

                fixes: list[tuple[str, str]] = []
                gens: list[tuple[str, str]] = []
                deletes: list[tuple[str, str]] = []
                new_reqs: list[str] = []
                dlg.fixAssetRequested.connect(lambda k, i: fixes.append((k, i)))
                dlg.generateAssetRequested.connect(lambda k, i: gens.append((k, i)))
                dlg.deleteAssetRequested.connect(lambda k, i: deletes.append((k, i)))
                dlg.newAssetRequested.connect(new_reqs.append)

                # Click Paint…, Generate with AI, Delete on placeholder outfit card
                for btn in outfit_cards[0].findChildren(QPushButton):
                    if btn.text() == "Paint…":
                        btn.click()
                    elif btn.text() == "Generate with AI":
                        btn.click()
                    elif btn.text() == "Delete":
                        btn.click()
                self.assertEqual(fixes, [("outfit", "outfit-1")])
                self.assertEqual(gens, [("outfit", "outfit-1")])
                self.assertEqual(deletes, [("outfit", "outfit-1")])

                # Cutscene sets placeholder shows "Build set…"
                dlg.focus_asset("cutscene_map", "cm-1")
                self.assertEqual(dlg.active_tab_kind(), "cutscene_map")
                map_btns = [b.text() for b in dlg.cards_for_kind("cutscene_map")[0].findChildren(QPushButton)]
                self.assertIn("Build set…", map_btns)

                # New button emits newAssetRequested
                dlg.new_button_for_kind("prop").click()
                self.assertEqual(new_reqs, ["prop"])
            finally:
                dlg.close()

        # When artwork_enabled=False, Generate with AI buttons are omitted
        dlg_no_ai = EventArtLibraryDialog(assets, artwork_enabled=False)
        try:
            outfit_btn_texts = [b.text() for b in dlg_no_ai.cards_for_kind("outfit")[0].findChildren(QPushButton)]
            self.assertNotIn("Generate with AI", outfit_btn_texts)
        finally:
            dlg_no_ai.close()


class TestCreateEventOutfitAndBanners(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _app()
        apply_theme(cls.app, content_root=None)

    def test_outfit_dialog_clones_npc_base_sprite_and_portrait_into_pixel_painter(self) -> None:
        base_sprite = _make_colored_sprite(rows=4, color=(40, 160, 90, 255))
        base_portrait = _make_colored_portrait(color=(210, 95, 80, 255))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dlg = CreateEventOutfitDialog(
                actor_id="$npc",
                actor_name="Maren",
                base_sprite_image=base_sprite,
                base_portrait_image=base_portrait,
                project_root=root,
                art_brief="Emerald velvet evening coat with gold lapel.",
                artwork_ai_enabled=True,
            )
            try:
                dlg.show()
                self.app.processEvents()
                self.app.processEvents()
                self.assertTrue(dlg.art_brief_banner.isVisible())
                self.assertIn("Emerald velvet", dlg.art_brief_label.text())
                self.assertTrue(dlg.generate_sprite_btn.isVisible())
                self.assertTrue(dlg.generate_portrait_btn.isVisible())

                # V-B3: Zero preview/status/button overlap & wide enough suffix_edit
                self.assertGreaterEqual(dlg.suffix_edit.width(), 140)
                self.assertLess(
                    dlg.sprite_preview_box.geometry().bottom(),
                    dlg.sprite_status_label.geometry().top(),
                )
                self.assertLess(
                    dlg.sprite_status_label.geometry().bottom(),
                    dlg.paint_sprite_btn.geometry().top(),
                )
                self.assertLess(
                    dlg.portrait_preview_box.geometry().bottom(),
                    dlg.portrait_status_label.geometry().top(),
                )
                self.assertLess(
                    dlg.portrait_status_label.geometry().bottom(),
                    dlg.paint_portrait_btn.geometry().top(),
                )

                dlg.name_edit.setText("Starlit Gala Coat")
                self.assertEqual(dlg.suffix_edit.text(), "StarlitGalaCoat")

                captured_docs: list[tuple[str, object, dict]] = []

                class _FakePainter:
                    def __init__(self, doc, **kwargs):
                        captured_docs.append((kwargs["kind"], doc, kwargs))
                        self.result_png = encode_png(doc.flatten())

                    def exec(self):
                        return QDialog.DialogCode.Accepted

                    def deleteLater(self):
                        pass

                with patch("meetcute.events.outfit_dialog.PixelPainterDialog", _FakePainter):
                    dlg.paint_sprite_btn.click()
                    dlg.paint_portrait_btn.click()

                self.assertEqual([k for k, _, _ in captured_docs], ["sprite", "portrait"])
                # Cloned base sprite is NOT blank (B5 killed!)
                cloned_sprite_flat = captured_docs[0][1].flatten()
                self.assertEqual(cloned_sprite_flat.size, (64, 128))
                self.assertNotEqual(cloned_sprite_flat.getpixel((5, 8))[3], 0)
                self.assertEqual(captured_docs[0][2]["art_brief"], "Emerald velvet evening coat with gold lapel.")

                # Cloned base portrait is NOT blank either!
                cloned_portrait_flat = captured_docs[1][1].flatten()
                self.assertEqual(cloned_portrait_flat.size, (128, 192))
                self.assertNotEqual(cloned_portrait_flat.getpixel((20, 20))[3], 0)

                ai_hits: list[tuple[str, str]] = []
                dlg.generateWithAiRequested.connect(lambda k, aid: ai_hits.append((k, aid)))
                dlg.generate_sprite_btn.click()
                dlg.generate_portrait_btn.click()
                self.assertEqual([k for k, _ in ai_hits], ["outfit", "outfit_portrait"])

                dlg.save_btn.click()
                outfit, sp_bytes, pt_bytes = dlg.result_outfit()
                self.assertEqual(outfit.name, "Starlit Gala Coat")
                self.assertEqual(outfit.suffix, "StarlitGalaCoat")
                self.assertFalse(outfit.placeholder)
                self.assertIsNotNone(outfit.sprite_ref)
                self.assertIsNotNone(outfit.portrait_ref)
                self.assertIsNotNone(sp_bytes)
                self.assertIsNotNone(pt_bytes)
                self.assertTrue((root / outfit.sprite_ref).is_file())
                self.assertTrue((root / outfit.portrait_ref).is_file())
            finally:
                dlg.close()

    def test_prop_fx_picker_stamp_sync_and_modal_dialog(self) -> None:
        assets = EventAssetPack(
            props=(PropAsset(id="p1", slug="goblet", name="Golden Goblet"),),
            temp_actors=(TempActorSheet(id="ta1", slug="owl", name="Barn Owl", display_name="Barn Owl"),),
        )
        picker = PropFxPicker()
        stamps: list[dict] = []
        picker.activeStampChanged.connect(stamps.append)

        # V-B4: Programmatic set_assets and load_prop_action NEVER emit activeStampChanged unsolicited
        picker.set_assets(assets)
        picker.load_prop_action(PropAction(id="p-load", mode="fx_preset", preset="sparkles"))
        self.assertEqual(stamps, [], "Programmatic set_assets/load_prop_action must not arm prop tool")

        # V-H7: No duplicated Kiss Moment inside Effects tab; Add Color Pulse Sequence is secondary
        self.assertNotIn("Kiss Moment", picker.preset_buttons)
        self.assertNotEqual(picker.add_pulse_btn.objectName(), "primary")

        picker.add_lantern_btn.click()
        self.assertEqual(stamps[-1]["preset"], "lantern_glow")
        self.assertEqual(picker.active_stamp_payload()["preset"], "lantern_glow")

        picker.item_search.setText("Coffee")
        picker.vanilla_item_list.setCurrentRow(0)
        self.assertEqual(stamps[-1]["mode"], "spawn_item")
        self.assertIsNotNone(stamps[-1]["item_id"])

        picker.custom_props_list.setCurrentRow(0)
        picker.place_custom_prop_btn.click()
        self.assertEqual(stamps[-1]["mode"], "spawn_prop")
        self.assertEqual(stamps[-1]["prop_asset_id"], "p1")

        # Modal PropFxPickerDialog: 1 primary CTA, no Kiss Moment, Warm Lantern Glow unclipped, converts to Step 2 prop
        dlg = PropFxPickerDialog(assets=assets, initial_tab=0)
        try:
            dlg.show()
            self.app.processEvents()
            self.app.processEvents()
            primary_btns = [b for b in dlg.findChildren(QPushButton) if b.objectName() == "primary"]
            self.assertEqual([b.text() for b in primary_btns], ["Place selected"])
            all_btn_texts = [b.text() for b in dlg.findChildren(QPushButton)]
            self.assertNotIn("Kiss Moment", all_btn_texts)
            self.assertLessEqual(
                dlg.picker.lantern_box.geometry().bottom(),
                dlg.picker.fx_scroll.viewport().height(),
            )

            dlg.picker.lantern_radius_spin.setValue(6)
            dlg.picker.add_lantern_btn.click()
            dlg.accept_btn.click()
            act = dlg.selected_action()
            self.assertIsInstance(act, PropAction)
            placed = dlg.result_initial_prop(x=19.0, y=27.0)
            self.assertIsInstance(placed, InitialPropPlacement)
            self.assertEqual((placed.lantern_radius, placed.x, placed.y), (6, 19.0, 27.0))
        finally:
            dlg.close()

    def test_sprite_frame_picker_studio_launch_outfit_and_art_brief_banners(self) -> None:
        picker = SpriteFramePicker()
        try:
            self.assertFalse(picker.art_brief_banner.isVisible())
            picker.set_art_brief("Raise toast in parlor")
            self.assertFalse(picker.art_brief_banner.isHidden())
            self.assertIn("Raise toast", picker.art_brief_label.text())

            launched: list[str] = []
            picker.openAnimationStudioRequested.connect(launched.append)
            picker.set_context(
                "$npc",
                assets=EventAssetPack(outfits=(EventOutfit(id="o1", name="Gala", suffix="Gala"),)),
            )
            picker.open_studio_btn.click()
            self.assertEqual(launched, ["$npc"])

            outfits: list[object] = []
            picker.outfitSelected.connect(outfits.append)
            picker.outfit_combo.setCurrentIndex(picker.outfit_combo.findData("o1"))
            self.assertEqual(outfits, ["o1"])
            self.assertEqual(picker.selected_outfit_id(), "o1")
        finally:
            picker.dispose()

        # PixelPainterDialog & SceneTileBuilderDialog AI Art Brief banners
        doc = blank_painting("sprite", 64, 128)
        painter_with = PixelPainterDialog(doc, kind="sprite", title="Test", art_brief="Emerald velvet trim")
        painter_without = PixelPainterDialog(doc, kind="sprite", title="Test")
        builder_with = SceneTileBuilderDialog(initial_name="Starlit Cliff", art_brief="Cliff overlooking moonlit sea")
        builder_without = SceneTileBuilderDialog(initial_name="Plain Set")
        try:
            self.assertFalse(painter_with.art_brief_banner.isHidden())
            self.assertIn("Emerald velvet trim", painter_with.art_brief_label.text())
            self.assertTrue(painter_without.art_brief_banner.isHidden())
            self.assertFalse(builder_with.art_brief_banner.isHidden())
            self.assertIn("moonlit sea", builder_with.art_brief_label.text())
            self.assertTrue(builder_without.art_brief_banner.isHidden())

            # V-H8: Save Cutscene Set is primary green to the right of Cancel, no Mountain (Mountain), no .tmx leak
            builder_with.show()
            self.app.processEvents()
            self.app.processEvents()
            self.assertEqual(builder_with.save_btn.text(), "Save Cutscene Set")
            self.assertEqual(builder_with.save_btn.objectName(), "primary")
            self.assertLess(builder_with.cancel_btn.geometry().right(), builder_with.save_btn.geometry().left())
            self.assertEqual(builder_with.seed_map_combo.itemText(builder_with.seed_map_combo.findData("Mountain")), "Mountain")
            self.assertNotIn("(Mountain)", builder_with.seed_map_combo.itemText(0))
            self.assertNotIn(".tmx", builder_with.preview_status.text().lower())
            custom_key = builder_with.add_custom_tilesheet(
                "local_grass", encode_png(Image.new("RGBA", (16, 16), (90, 150, 90, 255)))
            )
            builder_with.paint_tile("Back", 0, 0, custom_key, 0)
            self.assertEqual(
                builder_with.preview_status.text(),
                "Live map preview (ground, objects, and foreground layers)",
            )
            self.assertNotIn(".tmx", builder_with.preview_status.text().lower())
        finally:
            painter_with.close()
            painter_without.close()
            builder_with.close()
            builder_without.close()

    def test_owned_wave3b_files_have_zero_emojis_and_zero_unused_imports(self) -> None:
        root_dir = Path(__file__).resolve().parents[1]
        owned = (
            "meetcute/events/dialogue_codec.py",
            "meetcute/events/animation_studio.py",
            "meetcute/events/outfit_dialog.py",
            "meetcute/events/sprite_frame_picker.py",
            "meetcute/events/prop_fx_picker.py",
            "meetcute/events/scene_cut_dialog.py",
            "meetcute/pixel_painter.py",
            "meetcute/stage_canvas.py",
        )
        emoji_re = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
        for rel in owned:
            source = (root_dir / rel).read_text(encoding="utf-8")
            self.assertEqual(emoji_re.findall(source), [], f"Raw emoji codepoint found in {rel}")

            tree = ast.parse(source, filename=rel)
            imported: dict[str, int] = {}
            for node in tree.body:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        imported[alias.asname or alias.name.split(".")[0]] = node.lineno
                elif isinstance(node, ast.ImportFrom) and node.module != "__future__":
                    for alias in node.names:
                        if alias.name != "*":
                            imported[alias.asname or alias.name] = node.lineno
            used: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Name):
                    used.add(node.id)
                elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                    used.add(node.value.id)
            unused = sorted(name for name in imported if name not in used)
            self.assertEqual(unused, [], f"Unused top-level imports in {rel}: {unused}")


if __name__ == "__main__":
    unittest.main()
