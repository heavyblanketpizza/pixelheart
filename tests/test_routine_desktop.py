"""Desktop Qt tests for the redesigned Daily Routine & Festivals Studio and MainWindow integration."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication

from meetcute.app import MainWindow, SECTION_INDEX
from meetcute.routine import (
    CascadeExplainerDialog,
    ExportPreviewDrawer,
    RoutineAnimationDialog,
    RoutineAssetsDialog,
    RoutineStageCanvas,
    RoutineStudioPage,
    format_clock_time,
    parse_clock_input,
)
from meetcute_core.event_assets import EventAssetPack, EventOutfit, TempActorSheet, serialize_event_assets
from meetcute_core.exporting import build_mod_archive
from meetcute_core.projects import load_project, new_project, save_project
from meetcute_core.routine import is_v2_routine
from meetcute_core.routine_sim import DayQuery
from tests.qt_support import QtTestCase


class RoutineDesktopTests(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _make_sprite_and_portrait(self, folder: Path) -> tuple[Path, Path]:
        sp = folder / "sprite.png"
        pp = folder / "portrait.png"
        Image.new("RGBA", (64, 416), (110, 165, 220, 255)).save(sp)
        Image.new("RGBA", (128, 192), (220, 145, 130, 255)).save(pp)
        return sp, pp

    def test_clock_parsing_and_formatting(self):
        self.assertEqual(parse_clock_input("9:30 AM"), 930)
        self.assertEqual(parse_clock_input("10:00 PM"), 2200)
        self.assertEqual(parse_clock_input("14:30"), 1430)
        self.assertEqual(parse_clock_input("600"), 600)
        self.assertEqual(parse_clock_input("bad"), None)
        self.assertEqual(format_clock_time(930), "9:30 AM")
        self.assertEqual(format_clock_time(930, time_mode="arrive"), "Arrive 9:30 AM")

    def test_studio_page_modes_daily_animations_festivals_special_and_responsive(self):
        with TemporaryDirectory() as tmp:
            sp, pp = self._make_sprite_and_portrait(Path(tmp))
            char = new_project()["character"]
            char["name"] = "Clara"
            char["internal_name"] = "Clara"

            page = RoutineStudioPage()
            self.assertIsInstance(page.canvas, RoutineStageCanvas)
            page.load(char, sprite_path=sp, portrait_path=pp)
            page.resize(1440, 900)
            page.show()
            self.app.processEvents()

            # 1. Responsive layouts (Wide / Medium / Compact) & Focus Stage
            page.update_responsive_layout(1440)
            self.assertEqual(page.layout_mode, "wide")
            page.update_responsive_layout(900)
            self.assertEqual(page.layout_mode, "medium")
            page.update_responsive_layout(640)
            self.assertEqual(page.layout_mode, "compact")
            page.update_responsive_layout(1440)
            page.toggle_focus_stage()
            self.assertTrue(page._focus_stage_active)
            page.toggle_focus_stage()
            self.assertFalse(page._focus_stage_active)

            # 2. Daily & Rules: add rule, add stop, select quick pose (auto-creates animation clip!)
            before_rules = len(page.dump_routine().rules)
            page._on_add_rule("rain")
            self.assertEqual(len(page.dump_routine().rules), before_rules + 1)

            page._on_add_stop()
            page.daily_inspector.select_tab("stop")
            page.daily_inspector._on_quick_pose_chosen(20)
            self.app.processEvents()
            assets_after = page._assets
            self.assertTrue(any(c.max_frame_index() == 20 for c in assets_after.clips))

            # DaySimBar: jump to winning rule & open CascadeExplainerDialog
            page.day_sim_bar.set_query(DayQuery(season="spring", day=2, weather="rainy"))
            self.app.processEvents()
            why_dlg = CascadeExplainerDialog(page._sim_result, npc_name="Clara")
            self.assertIsNotNone(why_dlg)
            why_dlg.close()

            # 3. Festivals: Active Festival attendance, Y2 customize, staging actions, post-event key, Passive Vendor
            page.set_mode("festivals")
            page._on_active_festival_selected("spring13")
            page.festival_inspector.attends_chk.setChecked(True)
            self.app.processEvents()
            self.assertTrue(page.dump_routine().get_festival("spring13").attends)

            page.festival_inspector.add_staging_action("show_frame")
            page.festival_inspector.add_staging_action("emote")
            page.festival_inspector.add_staging_action("advanced_move")
            self.app.processEvents()
            egg = page.dump_routine().get_festival("spring13")
            kinds = {a.kind for a in egg.year1.setup.staging}
            self.assertTrue({"show_frame", "emote", "advanced_move"}.issubset(kinds))

            # Patrol canvas click appends waypoint
            page._on_patrol_pick_toggled(True)
            page._on_canvas_patrol_tile_clicked(36, 75)
            page._on_patrol_pick_toggled(False)

            # Passive Festival: Desert Festival vendor booth
            page._on_passive_festival_selected("DesertFestival")
            page.festival_inspector.desert_vendor_chk.setChecked(True)
            page.festival_inspector._add_vendor_item()
            self.app.processEvents()
            self.assertTrue(page.dump_routine().special_days.desert_vendor_enabled)
            self.assertGreaterEqual(len(page.dump_routine().special_days.desert_vendor_items), 1)

            # 4. Special Days: Green Rain, Island Resort, Homes & Patio
            page.set_mode("special")
            page.special_days_panel.gr_y1_edit.setPlainText("What a strange emerald storm!")
            self.app.processEvents()
            self.assertEqual(page.dump_routine().special_days.green_rain_dialogue_y1, "What a strange emerald storm!")

            # 5. RoutineAnimationDialog: click frame, toggle laying_down & silent, accept
            sp_pil = Image.open(sp).convert("RGBA")
            anim_dlg = RoutineAnimationDialog(
                context_mode="schedule",
                assets=page._assets,
                sprite_image=sp_pil,
                outfit_frame_counts={"default": 52},
                npc_slug="clara",
            )
            anim_dlg.name_edit.setText("Sketching")
            anim_dlg._append_frame(24)
            anim_dlg.laying_check.setChecked(True)
            anim_dlg.off_y_spin.setValue(6)
            anim_dlg._on_accept()
            built = anim_dlg.result_clip()
            self.assertIsNotNone(built)
            self.assertEqual(built.name, "Sketching")
            self.assertTrue(built.laying_down)
            self.assertEqual(built.pixel_offset, (0, 6))
            anim_dlg.close()

            # 6. RoutineAssetsDialog & ExportPreviewDrawer
            lib_dlg = RoutineAssetsDialog(
                pack=page.dump_routine(),
                assets=page._assets,
                sprite_image=sp_pil,
                outfit_frame_counts={"default": 52},
                npc_slug="clara",
            )
            lib_dlg.close()

            exp_dlg = ExportPreviewDrawer(
                page._character,
                page.dump_routine(),
                event_assets=page._assets,
                outfit_frame_counts={"default": 52},
            )
            self.assertIn("spring", exp_dlg.schedule_view.toPlainText())
            exp_dlg.close()

            page.close()
            page.deleteLater()

    def test_workspace_context_focus_anchor_external_refresh_and_dialogue_codec(self):
        with TemporaryDirectory() as tmp:
            sp, pp = self._make_sprite_and_portrait(Path(tmp))
            doc = new_project()
            char = doc["character"]
            char["name"] = "Maren"
            char["internal_name"] = "Maren"

            page = RoutineStudioPage()
            self.addCleanup(page.deleteLater)
            page.load(char, sprite_path=sp, portrait_path=pp)

            # Add a rainy rule with 2 stops so we can target exact rule + stop indices
            page._on_add_rule("rain")
            page._on_add_stop()
            rain_rule = next(r for r in page.dump_routine().rules if r.trigger_kind == "rain")
            self.assertGreaterEqual(len(rain_rule.stops), 2)

            # 1. Context tracking & signal emission
            contexts: list[dict] = []
            page.contextChanged.connect(lambda: contexts.append(page.workspace_context_fragment()))

            # 2. focus_anchor across routine:* and festival:* schemes
            self.assertTrue(page.focus_anchor("routine:rule:rain:stop:0"))
            self.assertEqual(page.workspace_context_fragment()["selected_stop_index"], 0)
            self.assertTrue(page.focus_anchor("routine:daily"))
            self.assertEqual(page.mode(), "daily")

            self.assertTrue(page.focus_anchor("routine:rule:rain:stop:1"))
            frag = page.workspace_context_fragment()
            self.assertEqual(frag["routine_mode"], "daily")
            self.assertEqual(frag["selected_rule_key"], "rain")
            self.assertEqual(frag["selected_stop_index"], 1)
            self.assertEqual(frag["selected_festival_id"], "")
            self.assertIsNone(frag["selected_festival_year"])
            self.assertEqual(frag["selected_festival_phase"], "")

            self.assertTrue(page.focus_anchor("routine:special:resort"))
            self.assertEqual(page.mode(), "special")
            self.assertEqual(page.special_days_panel.current_tab_key(), "resort")
            self.assertEqual(page.workspace_context_fragment()["routine_mode"], "special")

            self.assertTrue(page.focus_anchor("routine:special:green_rain"))
            self.assertEqual(page.special_days_panel.current_tab_key(), "green_rain")

            self.assertTrue(page.focus_anchor("routine:special:homes"))
            self.assertEqual(page.special_days_panel.current_tab_key(), "homes")

            self.assertTrue(page.focus_anchor("festival:spring24:year:2:phase:main_event"))
            frag_fest = page.workspace_context_fragment()
            self.assertEqual(frag_fest["routine_mode"], "festivals")
            self.assertEqual(frag_fest["selected_festival_id"], "spring24")
            self.assertEqual(frag_fest["selected_festival_year"], 2)
            self.assertEqual(frag_fest["selected_festival_phase"], "main_event")

            self.assertTrue(page.focus_anchor("festival:passive:DesertFestival"))
            frag_pf = page.workspace_context_fragment()
            self.assertEqual(frag_pf["routine_mode"], "festivals")
            self.assertEqual(frag_pf["selected_festival_id"], "DesertFestival")
            self.assertIsNone(frag_pf["selected_festival_year"])

            self.assertTrue(page.focus_anchor("festival:vendor"))
            self.assertEqual(page.workspace_context_fragment()["selected_festival_id"], "DesertFestival")

            self.assertFalse(page.focus_anchor("routine:rule:nonexistent_rule_xyz"))
            self.assertFalse(page.focus_anchor("mail:not_a_routine_anchor"))
            self.assertGreaterEqual(len(contexts), 4)

            # 3. Codec dialogue editing (human mode -> lossless canonical Stardew strings)
            # 3a. Daily stop dialogue
            self.assertTrue(page.focus_anchor("routine:rule:rain:stop:1"))
            page.daily_inspector.stop_dialogue_composer.set_canonical_text(
                "Good morning, @!#$b#Bring tea!<$h"
            )
            self.assertEqual(
                page.daily_inspector.stop_dialogue_edit.toPlainText(),
                "Good morning, {Farmer}!\n--- Next box ---\nBring tea!\u2665",
            )
            # Toggle Show Stardew codes on/off cleanly without losing canonical data
            page.daily_inspector.stop_dialogue_composer.set_raw_mode(True)
            self.assertEqual(
                page.daily_inspector.stop_dialogue_edit.toPlainText(),
                "Good morning, @!#$b#Bring tea!<$h",
            )
            page.daily_inspector.stop_dialogue_composer.set_raw_mode(False)
            page.daily_inspector.stop_dialogue_edit.setPlainText(
                "Hello, {Farmer}.\n--- Next box ---\nWarm fire! \u2665"
            )
            # Cursor starts at pos 0 (Box 1) -> sets Box 1 to Love ($l) while keeping Box 2 Happy ($h)
            page.daily_inspector.stop_dialogue_composer.set_emotion("$l")
            self.app.processEvents()
            updated_rain = next(r for r in page.dump_routine().rules if r.trigger_kind == "rain")
            self.assertEqual(
                updated_rain.stops[1].dialogue_text,
                "Hello, @.$l#$b#Warm fire! <$h",
            )
            # Moving cursor to end (Box 2) sets Box 2 independently to Sad ($s)
            page.daily_inspector.stop_dialogue_edit.moveCursor(QTextCursor.MoveOperation.End)
            page.daily_inspector.stop_dialogue_composer.set_emotion("$s")
            self.app.processEvents()
            updated_rain = next(r for r in page.dump_routine().rules if r.trigger_kind == "rain")
            self.assertEqual(
                updated_rain.stops[1].dialogue_text,
                "Hello, @.$l#$b#Warm fire! <$s",
            )
            # Branching Stardew control line stays 100% lossless in forced raw code mode
            raw_branch = "$q 123 null#Ready?#$r 123 20 Yes#Sure!#$r 123 -10 No#Later."
            page.daily_inspector.stop_dialogue_composer.set_canonical_text(raw_branch)
            self.assertTrue(page.daily_inspector.stop_dialogue_composer.is_raw_mode())
            self.assertEqual(page.daily_inspector.stop_dialogue_composer.canonical_text(), raw_branch)

            # 3b. Festival dialogue (Year 1 + Flower Dance accept)
            self.assertTrue(page.focus_anchor("festival:spring24:year:1:phase:dialogue"))
            page.festival_inspector.attends_chk.setChecked(True)
            page.festival_inspector.dlg_y1_edit.setPlainText("Dance with me, {Farmer}! \u2665")
            page.festival_inspector.dlg_y1_composer.set_emotion("$h")
            page.festival_inspector.fd_accept_edit.setPlainText("Yes, {Farmer}!")
            self.app.processEvents()
            self.assertEqual(
                page.dump_routine().get_festival("spring24").year1.dialogue,
                "Dance with me, @! <$h",
            )
            self.assertEqual(page.dump_routine().special_days.flower_dance_accept, "Yes, @!")

            # 3c. Special days (Green Rain, Island Resort occasion list, Spouse Patio)
            self.assertTrue(page.focus_anchor("routine:special:resort"))
            page.special_days_panel.resort_dialogue_edit.setPlainText("Sunny beach, {Farmer}!\n--- Next box ---\nRelax. \u2665")
            page.special_days_panel.patio_dialogue_edit.setPlainText("Nice morning on the patio, {Farmer}!")
            self.app.processEvents()
            self.assertEqual(
                page.dump_routine().special_days.resort_dialogues["Resort"],
                "Sunny beach, @!#$b#Relax. <",
            )
            self.assertEqual(
                page.dump_routine().special_days.patio_dialogue,
                "Nice morning on the patio, @!",
            )

            # 4. Diff-aware refresh_from_external_edit preserves mode/selection without emitting changed
            self.assertTrue(page.focus_anchor("festival:spring24:year:2:phase:main_event"))
            changed_emissions: list[bool] = []
            page.changed.connect(lambda: changed_emissions.append(True))

            ext_doc = new_project()
            ext_doc["character"]["name"] = "Maren"
            ext_doc["character"]["internal_name"] = "Maren"
            ext_updates = page.dump_character_updates()
            ext_doc["character"]["routine"] = ext_updates["routine"]
            ext_doc["event_assets"] = ext_updates["event_assets"]

            page.refresh_from_external_edit(ext_doc)
            self.assertEqual(changed_emissions, [])
            frag_after = page.workspace_context_fragment()
            self.assertEqual(frag_after["routine_mode"], "festivals")
            self.assertEqual(frag_after["selected_festival_id"], "spring24")
            self.assertEqual(frag_after["selected_festival_year"], 2)
            self.assertEqual(frag_after["selected_festival_phase"], "main_event")

            # Receipt anchor focuses cleanly on refresh
            page.refresh_from_external_edit(ext_doc, receipt={"anchor": "festival:winter25:year:2"})
            self.assertEqual(changed_emissions, [])
            self.assertEqual(page.workspace_context_fragment()["selected_festival_id"], "winter25")
            self.assertEqual(page.workspace_context_fragment()["selected_festival_year"], 2)

            page.close()

    def test_mainwindow_integration_save_undo_and_export(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            sp, pp = self._make_sprite_and_portrait(folder)
            window = MainWindow()
            try:
                # Live schedule section is our redesigned RoutineStudioPage!
                self.assertIs(window.section_pages["schedule"], window.routine)
                window.open_section("schedule")
                self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["schedule"])

                # Edit in RoutineStudioPage -> marks v2 active, records undo, syncs legacy schedule
                window.identity.fields["name"].setText("Nora")
                window.identity.fields["internal_name"].setText("Nora")
                window.routine.set_mode("festivals")
                window.routine._on_active_festival_selected("spring13")
                window.routine.festival_inspector.attends_chk.setChecked(True)
                self.app.processEvents()

                window.collect()
                self.assertTrue(is_v2_routine(window.document["character"].get("routine")))
                self.assertTrue(window.routine.dump_routine().get_festival("spring13").attends)

                # Save & reload project cleanly
                pfile = folder / "character.json"
                save_project(window.document, pfile)
                reloaded = load_project(pfile)
                self.assertTrue(is_v2_routine(reloaded["character"].get("routine")))

                # Undo reverts festival attendance cleanly
                window.project_history.undo()
                self.app.processEvents()
                self.assertFalse(window.routine.dump_routine().get_festival("spring13").attends)

                # Redo restores festival attendance cleanly
                window.project_history.redo()
                self.app.processEvents()
                self.assertTrue(window.routine.dump_routine().get_festival("spring13").attends)

                # Full Content Patcher zip export includes Data/Festivals/spring13!
                window.collect()
                archive_bytes = build_mod_archive(
                    window.document["character"],
                    pp,
                    sp,
                    event_assets=window.document.get("event_assets"),
                )
                with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
                    prefix = next(n.split("/")[0] for n in zf.namelist() if n.endswith("content.json"))
                    content = json.loads(zf.read(f"{prefix}/content.json"))
                    targets = {c.get("Target") for c in content["Changes"]}
                    self.assertIn("Data/Festivals/spring13", targets)
            finally:
                window.dirty = False
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def test_resolve_artwork_on_external_refresh_variants_outfits_and_temp_actors(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            pfile = folder / "character.json"
            orig_dir = folder / "artwork" / "originals"
            var_dir = folder / "artwork" / "variants"
            outfit_dir = folder / "event_assets" / "outfits"
            temp_dir = folder / "event_assets" / "temp_actors"
            for directory in (orig_dir, var_dir, outfit_dir, temp_dir):
                directory.mkdir(parents=True, exist_ok=True)

            spr_file = orig_dir / "sprite.png"
            por_file = orig_dir / "portrait.png"
            winter_file = var_dir / "winter_sprite.png"
            outfit_file = outfit_dir / "lantern_cloak.png"
            temp_file = temp_dir / "owl_cameo.png"

            Image.new("RGBA", (64, 416), (110, 165, 220, 255)).save(spr_file)
            Image.new("RGBA", (128, 192), (220, 145, 130, 255)).save(por_file)
            Image.new("RGBA", (64, 416), (90, 140, 210, 255)).save(winter_file)
            Image.new("RGBA", (64, 128), (60, 90, 150, 255)).save(outfit_file)
            Image.new("RGBA", (32, 32), (180, 150, 90, 255)).save(temp_file)

            assets = EventAssetPack(
                outfits=(
                    EventOutfit(
                        id="outfit-lantern",
                        name="Lantern Cloak",
                        suffix="LanternCloak",
                        sprite_ref="event_assets/outfits/lantern_cloak.png",
                    ),
                ),
                temp_actors=(
                    TempActorSheet(
                        id="ta-owl",
                        slug="owl_cameo",
                        name="Barn Owl",
                        sprite_ref="event_assets/temp_actors/owl_cameo.png",
                    ),
                ),
            )

            doc = new_project()
            doc["character"]["name"] = "Clara"
            doc["character"]["internal_name"] = "Clara"
            doc["artwork"] = {
                "sprite": "artwork/originals/sprite.png",
                "portrait": "artwork/originals/portrait.png",
                "variants": {
                    "winter": {"sprite": "artwork/variants/winter_sprite.png"},
                    "unknown_variant": {"sprite": "artwork/variants/winter_sprite.png"},
                },
            }
            doc["event_assets"] = serialize_event_assets(assets)

            page = RoutineStudioPage()
            self.addCleanup(page.deleteLater)
            page.refresh_from_external_edit(doc, project_file=pfile)
            self.app.processEvents()

            self.assertIsNotNone(page._sprite_path)
            self.assertIsNotNone(page._portrait_path)
            self.assertEqual(page._sprite_path.resolve(), spr_file.resolve())
            self.assertEqual(page._portrait_path.resolve(), por_file.resolve())
            self.assertGreater(len(page._portrait_frames), 0)
            self.assertEqual(page._outfit_frame_counts.get("default"), 52)
            self.assertEqual(page._outfit_frame_counts.get("winter"), 52)
            self.assertNotIn("unknown_variant", page._outfit_frame_counts)

            outfit_img = page._load_event_outfit_qimg("LanternCloak")
            self.assertIsNotNone(outfit_img)
            self.assertFalse(outfit_img.isNull())
            self.assertEqual((outfit_img.width(), outfit_img.height()), (64, 128))

            temp_img = page._load_temp_actor_qimg("owl_cameo", 16, 32)
            self.assertIsNotNone(temp_img)
            self.assertFalse(temp_img.isNull())
            self.assertEqual((temp_img.width(), temp_img.height()), (16, 32))

            # Unsafe paths in in-memory outfit / temp-actor refs return None safely
            page._assets = EventAssetPack(
                outfits=(
                    EventOutfit(
                        id="outfit-bad",
                        name="Unsafe Cloak",
                        suffix="UnsafeCloak",
                        sprite_ref="../escape.png",
                    ),
                ),
                temp_actors=(
                    TempActorSheet(
                        id="ta-bad",
                        slug="bad_cameo",
                        name="Bad Actor",
                        sprite_ref="../escape.png",
                    ),
                ),
            )
            self.assertIsNone(page._load_event_outfit_qimg("UnsafeCloak"))
            self.assertIsNone(page._load_temp_actor_qimg("bad_cameo", 16, 32))

            # Malformed artwork paths in external edits fail safely without crashing
            bad_doc = new_project()
            bad_doc["character"]["name"] = "Clara"
            bad_doc["artwork"] = {
                "sprite": "../escape_sprite.png",
                "portrait": "../escape_portrait.png",
            }
            page.refresh_from_external_edit(bad_doc, project_file=pfile)
            self.app.processEvents()
            page.close()

    def test_day_sim_bar_responsive_zero_overlap_friendly_custom_map_names_and_zero_orphan_leaks(self):
        from PySide6.QtCore import QCoreApplication, QEvent, QRect
        from meetcute.routine.day_sim_bar import DaySimBar
        from meetcute_core.routine import RoutinePack, ScheduleRule, ScheduleStop, serialize_routine
        from meetcute_core.world import new_location, new_world

        # 1. DaySimBar responsive 2-row (< 740px) / 1-row (>= 740px) with 0px sibling overlap
        bar = DaySimBar()
        self.addCleanup(bar.deleteLater)
        bar.show()
        controls = (
            ("season_combo", bar.season_combo),
            ("day_spin", bar.day_spin),
            ("weekday_label", bar.weekday_label),
            ("year_btn", bar.year_btn),
            ("weather_combo", bar.weather_combo),
            ("married_btn", bar.married_btn),
            ("hearts_spin", bar.hearts_spin),
            ("play_day_btn", bar.play_day_btn),
            ("time_slider", bar.time_slider),
            ("clock_readout", bar.clock_readout),
            ("winner_pill", bar.winner_pill),
            ("why_btn", bar.why_btn),
        )
        for width, expect_two_row in ((580, True), (610, True), (760, False), (1120, False)):
            bar.resize(width, bar.height())
            self.app.processEvents()
            bar.resize(width, bar.height())
            self.app.processEvents()
            self.assertEqual(bool(bar._compact_two_row), expect_two_row, f"width={width}")
            self.assertEqual(bar.height(), 70 if expect_two_row else 38, f"width={width}")
            visible = [
                (name, QRect(w.mapTo(bar, w.rect().topLeft()), w.size()))
                for name, w in controls
                if w.isVisible()
            ]
            for i, (n1, r1) in enumerate(visible):
                self.assertGreaterEqual(r1.left(), 0, f"{n1} clipped left at {width}")
                self.assertLess(r1.right(), width, f"{n1} clipped right at {width}")
                for n2, r2 in visible[i + 1 :]:
                    inter = r1.intersected(r2)
                    self.assertTrue(
                        inter.isEmpty(),
                        f"Overlap between {n1} and {n2} at width={width}: {inter}",
                    )
        bar.close()

        # 2. Friendly custom location display names (map header, stop pills, Special Days)
        doc = new_project()
        doc["character"].update(
            id="maren-home-1",
            name="Maren",
            internal_name="Maren",
            home_map="Pixelheart_6358ff26b0_MarenHome",
        )
        world = new_world()
        home_loc = new_location()
        home_loc.update(id="loc-home", name="Maren's Cottage", internal_name="MarenHome")
        world["locations"] = [home_loc]
        pack = RoutinePack(
            rules=(
                ScheduleRule(
                    id="r-spring",
                    name="Spring everyday",
                    trigger_kind="season",
                    season="spring",
                    stops=(
                        ScheduleStop(id="s1", time=930, location="Pixelheart_6358ff26b0_MarenHome", x=10, y=10),
                        ScheduleStop(id="s2", time=1800, location="MeetCute_abcdef1234_MarenHome", x=10, y=10),
                    ),
                ),
            )
        )
        doc["character"]["routine"] = serialize_routine(pack)

        page = RoutineStudioPage()
        self.addCleanup(page.deleteLater)
        page.load(doc["character"], world=world)
        self.app.processEvents()

        self.assertIn("Maren's Cottage", page.map_title_lbl.text())
        self.assertNotIn("Pixelheart_", page.map_title_lbl.text())
        pill_texts = [b.text() for b in page.stop_strip._buttons]
        self.assertEqual(len(pill_texts), 2)
        for text in pill_texts:
            self.assertIn("Maren's Cottage", text)
            self.assertNotIn("Pixelheart_", text)
            self.assertNotIn("MeetCute_", text)

        page.set_mode("special")
        self.app.processEvents()
        self.assertIn("Maren's Cottage", page.map_title_lbl.text())
        self.assertNotIn("Pixelheart_", page.map_title_lbl.text())
        page.close()

        # 3. Zero orphan widget leaks across wide/medium/compact RoutineStudioPage lifecycles
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        baseline = set(self.app.allWidgets())
        for w_px in (1280, 900, 600):
            studio = RoutineStudioPage()
            studio.update_responsive_layout(w_px)
            studio.show()
            self.app.processEvents()
            studio.close()
            studio.deleteLater()
            self.app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()
            self.assertEqual(set(self.app.allWidgets()), baseline, f"Leaked widgets at width={w_px}")

    def test_flower_dance_header_elides_with_clearance_and_deferred_map_flushes_on_show(self):
        from unittest.mock import patch
        from PySide6.QtGui import QFontMetrics

        doc = new_project()
        doc["character"].update(id="alder-1", name="Alder", internal_name="Alder")

        with patch("meetcute.routine.studio_page.load_route_map", return_value={"image": None, "note": ""}) as spy_route:
            page = RoutineStudioPage()
            self.addCleanup(page.deleteLater)
            page.load(doc["character"], defer_map=True)
            self.app.processEvents()
            self.assertEqual(spy_route.call_count, 0)
            self.assertIn("Pelican Town", page.map_title_lbl.text())
            self.assertIn("routine", page.dump_character_updates())

            # Showing the page flushes the deferred map decode once
            page.resize(620, 740)
            page.show()
            self.app.processEvents()
            self.assertEqual(spy_route.call_count, 1)

            # Switch to Festivals -> Flower Dance Year 2 and verify >= 8px clearance before Fit
            page.set_mode("festivals")
            page._on_active_festival_selected("spring24")
            page._on_festival_view_changed("spring24", 2, "set_up")
            for _ in range(4):
                self.app.processEvents()

            expected_full = "Flower Dance · Year 2 (Forest-FlowerFestival2)"
            self.assertEqual(page.map_title_lbl.toolTip(), expected_full)
            lbl = page.map_title_lbl
            fit = page.fit_btn
            text_right = lbl.x() + lbl.contentsMargins().left() + QFontMetrics(lbl.font()).horizontalAdvance(lbl.text())
            self.assertGreaterEqual(fit.x() - text_right, 8)
            page.close()


if __name__ == "__main__":
    unittest.main()
