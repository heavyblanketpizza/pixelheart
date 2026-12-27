"""Behavioral tests for scripts/verify_full_mod_export.py (all 10 gates)."""
from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from PIL import Image

from scripts.verify_full_mod_export import (
    DEFAULT_GAME_ROOT,
    build_synthetic_full_project,
    main as verifier_main,
    verify_mod_archive,
    verify_project_dir,
    verify_synthetic,
)


def _mutate_zip(archive_bytes: bytes, mutator) -> bytes:
    """Return a modified ZIP archive after applying ``mutator(files_dict)``."""
    with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as zin:
        files = {name: zin.read(name) for name in zin.namelist()}
    mutator(files)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for name, payload in files.items():
            zout.writestr(name, payload)
    return out.getvalue()


class FullModExportVerifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.built = build_synthetic_full_project(Path(cls._tmp.name))
        cls.project_dir = cls.built["project_root"]
        from scripts.verify_full_mod_export import _export_project_dir
        cls.baseline_zip = _export_project_dir(cls.project_dir)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_synthetic_passes_all_10_gates_live_and_offline(self):
        report_live = verify_synthetic(game_root=DEFAULT_GAME_ROOT)
        self.assertTrue(report_live.passed, report_live)
        self.assertEqual(len(report_live.gates), 10)
        self.assertEqual(report_live.total_errors, 0)
        self.assertEqual(report_live.total_warnings, 0)
        self.assertTrue(all(g.passed for g in report_live.gates))

        report_offline = verify_synthetic(game_root=None)
        self.assertTrue(report_offline.passed, report_offline)
        self.assertFalse(report_offline.live_game_root_used)
        self.assertEqual(report_offline.total_errors, 0)

    def test_project_dir_and_cli_json_return_zero(self):
        report = verify_project_dir(self.project_dir, game_root=None)
        self.assertTrue(report.passed)
        self.assertEqual(report.total_errors, 0)

        stdout = io.StringIO()
        from contextlib import redirect_stdout
        with redirect_stdout(stdout):
            code = verifier_main(["--project", str(self.project_dir), "--game-root", "/nonexistent", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload["passed"])
        self.assertEqual(len(payload["gates"]), 10)

    def test_gate2_catches_bad_objects_atlas_dimensions(self):
        def break_atlas(files):
            buf = io.BytesIO()
            Image.new("RGBA", (24, 16), (255, 0, 0, 255)).save(buf, format="PNG")
            files["[CP] Maren/assets/objects.png"] = buf.getvalue()

        report = verify_mod_archive(_mutate_zip(self.baseline_zip, break_atlas), game_root=None)
        self.assertFalse(report.passed)
        self.assertFalse(report.gates[1].passed)  # Gate 2

    def test_gate3_catches_movies_ordering_and_uppercase_id(self):
        def break_movies(files):
            content = json.loads(files["[CP] Maren/content.json"])
            for p in content["Changes"]:
                if p.get("Target") == "Data/MoviesReactions":
                    entry = next(iter(p["Entries"].values()))
                    entry["Reactions"].reverse()
                    entry["Reactions"][0]["ID"] = entry["Reactions"][0].pop("Id")
            files["[CP] Maren/content.json"] = json.dumps(content).encode("utf-8")

        report = verify_mod_archive(_mutate_zip(self.baseline_zip, break_movies), game_root=None)
        self.assertFalse(report.passed)
        self.assertFalse(report.gates[2].passed)  # Gate 3

    def test_gate4_catches_reversed_dependency_order(self):
        def break_order(files):
            content = json.loads(files["[CP] Maren/content.json"])
            obj_idx = next(i for i, p in enumerate(content["Changes"]) if p.get("Target") == "Data/Objects")
            patch = content["Changes"].pop(obj_idx)
            content["Changes"].append(patch)
            files["[CP] Maren/content.json"] = json.dumps(content).encode("utf-8")

        report = verify_mod_archive(_mutate_zip(self.baseline_zip, break_order), game_root=None)
        self.assertFalse(report.passed)
        self.assertFalse(report.gates[3].passed)  # Gate 4

    def test_gate5_catches_multi_item_mail_and_recipe_automail_trap(self):
        def break_mail(files):
            content = json.loads(files["[CP] Maren/content.json"])
            for p in content["Changes"]:
                if p.get("Target") == "Data/mail":
                    p["Entries"]["{{ModId}}_mail_tea_recipe"] += "%item money 100 %%"
                elif p.get("Target") == "Data/CookingRecipes":
                    for k, v in list(p["Entries"].items()):
                        parts = v.split("/")
                        parts[3] = "f Maren 4"
                        p["Entries"][k] = "/".join(parts)
            files["[CP] Maren/content.json"] = json.dumps(content).encode("utf-8")

        report = verify_mod_archive(_mutate_zip(self.baseline_zip, break_mail), game_root=None)
        self.assertFalse(report.passed)
        self.assertFalse(report.gates[4].passed)  # Gate 5
        self.assertGreaterEqual(len(report.gates[4].errors), 2)

    def test_gate6_catches_missing_itemdelivery_field9_and_fishing_quest(self):
        def break_quests(files):
            content = json.loads(files["[CP] Maren/content.json"])
            for p in content["Changes"]:
                if p.get("Target") == "Data/Quests":
                    q = p["Entries"]["{{ModId}}_quest_warm_cup"].split("/")
                    p["Entries"]["{{ModId}}_quest_warm_cup"] = "/".join(q[:9])
                    p["Entries"]["{{ModId}}_quest_bad"] = "Fishing/Catch/Desc/Obj/128/-1/0/-1/true"
            files["[CP] Maren/content.json"] = json.dumps(content).encode("utf-8")

        report = verify_mod_archive(_mutate_zip(self.baseline_zip, break_quests), game_root=None)
        self.assertFalse(report.passed)
        self.assertFalse(report.gates[5].passed)  # Gate 6

    def test_gate7_catches_my_prefix_and_blocked_flower_dance(self):
        def break_social(files):
            content = json.loads(files["[CP] Maren/content.json"])
            for p in content["Changes"]:
                if p.get("Target") == "Data/Characters":
                    npc = next(iter(p["Entries"].values()))
                    npc["FriendsAndFamily"]["Leah"] = "my friend"
                    npc["FlowerDanceCanDance"] = False
            files["[CP] Maren/content.json"] = json.dumps(content).encode("utf-8")

        report = verify_mod_archive(_mutate_zip(self.baseline_zip, break_social), game_root=None)
        self.assertFalse(report.passed)
        self.assertFalse(report.gates[6].passed)  # Gate 7

    def test_gate8_catches_missing_log_name_anchor_tag(self):
        def strip_tag(files):
            content = json.loads(files["[CP] Maren/content.json"])
            content["Changes"][0]["LogName"] = "Plain log name without tag"
            files["[CP] Maren/content.json"] = json.dumps(content).encode("utf-8")

        report = verify_mod_archive(_mutate_zip(self.baseline_zip, strip_tag), game_root=None)
        self.assertFalse(report.passed)
        self.assertFalse(report.gates[7].passed)  # Gate 8

    def test_gate9_catches_oob_schedule_and_winter_star_walkway(self):
        def break_tiles(files):
            sched = json.loads(files["[CP] Maren/assets/schedule.json"])
            sched["spring"] = "800 Town 999 999 2"
            files["[CP] Maren/assets/schedule.json"] = json.dumps(sched).encode("utf-8")
            content = json.loads(files["[CP] Maren/content.json"])
            for p in content["Changes"]:
                if p.get("Target") == "Data/Festivals/winter25":
                    for op in p.get("TextOperations", []):
                        if op.get("Target") == ["Entries", "Set-Up_additionalCharacters"]:
                            npc_tok = op["Value"].split()[0]
                            op["Value"] = f"{npc_tok} 30 72 2"
            files["[CP] Maren/content.json"] = json.dumps(content).encode("utf-8")

        report = verify_mod_archive(_mutate_zip(self.baseline_zip, break_tiles), game_root=None)
        self.assertFalse(report.passed)
        self.assertFalse(report.gates[8].passed)  # Gate 9

    def test_gate10_catches_broken_trigger_mail_reference(self):
        def break_ref(files):
            content = json.loads(files["[CP] Maren/content.json"])
            for p in content["Changes"]:
                if p.get("Target") == "Data/TriggerActions":
                    first_key = next(iter(p["Entries"]))
                    p["Entries"][first_key]["Action"] = "AddMail Current {{ModId}}_mail_nonexistent"
            files["[CP] Maren/content.json"] = json.dumps(content).encode("utf-8")

        report = verify_mod_archive(_mutate_zip(self.baseline_zip, break_ref), game_root=None)
        self.assertFalse(report.passed)
        self.assertFalse(report.gates[9].passed)  # Gate 10

    def test_gate9_catches_flower_dance_warp_farmers_y1_and_y2_and_reserved_festival_entries(self):
        # 1. Flower Dance spring24 Y1 & Y2 warpFarmers collision at (7, 31)
        def break_spring24_warp_farmers(files):
            content = json.loads(files["[CP] Maren/content.json"])
            for p in content["Changes"]:
                if p.get("Target") == "Data/Festivals/spring24":
                    for op in p.get("TextOperations", []):
                        if op.get("Target") in (
                            ["Entries", "MainEvent_additionalCharacters"],
                            ["Entries", "MainEvent_additionalCharacters_y2"],
                        ):
                            npc_tok = op["Value"].split()[0]
                            op["Value"] = f"{npc_tok} 7 31 0"
            files["[CP] Maren/content.json"] = json.dumps(content).encode("utf-8")

        report_fd = verify_mod_archive(_mutate_zip(self.baseline_zip, break_spring24_warp_farmers), game_root=None)
        self.assertFalse(report_fd.passed)
        self.assertFalse(report_fd.gates[8].passed)  # Gate 9
        fd_errs = [e for e in report_fd.gates[8].errors if "warpFarmers" in e]
        self.assertEqual(len(fd_errs), 2)
        self.assertTrue(any("MainEvent_additionalCharacters]" in e for e in fd_errs))
        self.assertTrue(any("MainEvent_additionalCharacters_y2]" in e for e in fd_errs))

        # 2. Reserved vanilla festival cutscene/control script overwrites in Entries
        def break_festival_scripts(files):
            content = json.loads(files["[CP] Maren/content.json"])
            for p in content["Changes"]:
                if p.get("Target") == "Data/Festivals/spring13":
                    p.setdefault("Entries", {})["afterEggHunt"] = "Soft-locked egg hunt!"
                    p["Entries"]["set-up_y2"] = "Soft-locked setup!"
                elif p.get("Target") == "Data/Festivals/winter8":
                    p.setdefault("Entries", {})["afterIceFishing"] = "Soft-locked ice fishing!"
                    p["Entries"]["mainEvent"] = "Soft-locked mainEvent!"
            files["[CP] Maren/content.json"] = json.dumps(content).encode("utf-8")

        report_res = verify_mod_archive(_mutate_zip(self.baseline_zip, break_festival_scripts), game_root=None)
        self.assertFalse(report_res.passed)
        self.assertFalse(report_res.gates[8].passed)  # Gate 9
        res_errs = [e for e in report_res.gates[8].errors if "reserved" in e]
        self.assertGreaterEqual(len(res_errs), 4)

    def test_gate7_and_gate8_catch_leaked_tokens_misrouted_patio_and_mistagged_event_assets(self):
        def break_dialogue_and_tags(files):
            dlg = json.loads(files["[CP] Maren/assets/dialogue.json"])
            dlg["AcceptGift_(O){{ModId}}_frost_tea"] = "Leaked token into Load JSON!"
            dlg["patio_Maren"] = "Misrouted patio line!"
            files["[CP] Maren/assets/dialogue.json"] = json.dumps(dlg).encode("utf-8")

            content = json.loads(files["[CP] Maren/content.json"])
            for p in content["Changes"]:
                if "EventProps/maren_lantern" in str(p.get("Target")):
                    p["LogName"] = "Maren: Lantern prop [MEETC#TE:home:residence]"
                elif "event_outfits/outfit-coat_sprite.png" in str(p.get("FromFile")):
                    p["LogName"] = "Maren: Outfit [MEETC#TE:artwork:default:sprite]"
            files["[CP] Maren/content.json"] = json.dumps(content).encode("utf-8")

        report = verify_mod_archive(_mutate_zip(self.baseline_zip, break_dialogue_and_tags), game_root=None)
        self.assertFalse(report.passed)
        self.assertFalse(report.gates[6].passed)  # Gate 7
        self.assertTrue(any("{{ModId}}" in e for e in report.gates[6].errors))
        self.assertTrue(any("patio_" in e for e in report.gates[6].errors))
        self.assertFalse(report.gates[7].passed)  # Gate 8
        self.assertGreaterEqual(len(report.gates[7].errors), 2)

    def test_synthetic_verifies_custom_gift_reaction_patio_and_story_tags(self):
        from meetcute_core.anchors import extract_log_name_anchor

        with zipfile.ZipFile(io.BytesIO(self.baseline_zip)) as zf:
            content = json.loads(zf.read("[CP] Maren/content.json"))
            dialogue_json = json.loads(zf.read("[CP] Maren/assets/dialogue.json"))
            changes = content["Changes"]
            npc_id = next(iter(next(p for p in changes if p["Target"] == "Data/Characters")["Entries"]))

            # Bug 2: AcceptGift_(O){{ModId}}_frost_tea is in EditData, NEVER in assets/dialogue.json
            self.assertFalse(any("{{" in k for k in dialogue_json))
            self.assertTrue(any(
                p.get("Action") == "EditData"
                and p.get("Target") == f"Characters/Dialogue/{npc_id}"
                and "AcceptGift_(O){{ModId}}_frost_tea" in (p.get("Entries") or {})
                for p in changes
            ))

            # Bug 4: patio_{npc_id} targets MarriageDialogue{npc_id}, NEVER assets/dialogue.json
            self.assertFalse(any(k.startswith("patio_") for k in dialogue_json))
            self.assertTrue(any(
                p.get("Action") == "EditData"
                and p.get("Target") == f"Characters/Dialogue/MarriageDialogue{npc_id}"
                and f"patio_{npc_id}" in (p.get("Entries") or {})
                for p in changes
            ))

            # Bugs 8 & 9: PropAsset, EventOutfit, and CutsceneMap Load patches all carry story: tag
            for needle in ("event_props/", "event_outfits/outfit-coat_sprite.png", "event_outfits/outfit-coat_portrait.png", "event_maps/"):
                matched = [p for p in changes if needle in str(p.get("FromFile") or "")]
                self.assertTrue(matched, f"Expected patch matching {needle}")
                for patch in matched:
                    self.assertEqual(extract_log_name_anchor(patch["LogName"]), "story:", patch)


if __name__ == "__main__":
    unittest.main()
