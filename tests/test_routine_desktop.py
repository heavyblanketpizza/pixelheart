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
from meetcute_core.event_assets import AnimationClip, EventAssetPack, FrameStep
from meetcute_core.exporting import build_mod_archive
from meetcute_core.projects import load_project, new_project, save_project
from meetcute_core.routine import FestivalStagingAction, is_v2_routine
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


if __name__ == "__main__":
    unittest.main()
