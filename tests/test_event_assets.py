"""Behavioral tests for v2 EventAssetPack, TMX Outdoors:T injection, and project storage."""
from __future__ import annotations

import copy
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from meetcute_core.event_assets import (
    AnimationClip,
    CutsceneMap,
    EventAssetError,
    EventAssetPack,
    EventOutfit,
    FrameStep,
    PropAsset,
    TempActorSheet,
    copy_event_assets,
    ensure_tmx_outdoors_property,
    event_asset_file_references,
    parse_event_assets,
    serialize_event_assets,
)
from meetcute_core.projects import ProjectError, copy_project, load_project, new_project, save_project


MINIMAL_TMX = b"""<?xml version="1.0" encoding="UTF-8"?>
<map version="1.10" orientation="orthogonal" renderorder="right-down" width="4" height="4" tilewidth="16" tileheight="16" infinite="0">
 <layer id="1" name="Back" width="4" height="4">
  <data encoding="csv">0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0</data>
 </layer>
</map>
"""


class EventAssetsTests(unittest.TestCase):
    def test_animation_clip_expands_repeat_steps_and_ping_pong(self):
        clip = AnimationClip(
            id="smoke",
            name="Smoking loop",
            steps=(FrameStep(16, repeat=3), FrameStep(17, repeat=1), FrameStep(21, repeat=2)),
            mode="loop",
        )
        self.assertEqual(clip.expanded_frames(), (16, 16, 16, 17, 21, 21))

        ping = AnimationClip(
            id="wave",
            name="Wave",
            steps=(FrameStep(20, 1), FrameStep(21, 1), FrameStep(22, 1)),
            mode="ping_pong",
        )
        self.assertEqual(ping.expanded_frames(), (20, 21, 22, 21))

    def test_schedule_animation_keys_roundtrip(self):
        for key in ("", "mira_sleep", "pixelheart.mira_1234567890_mira_beach_drink",
                    "Author.Mod_2.3_idle", "a." + "b" * 62):
            with self.subTest(key=key):
                pack = parse_event_assets({"clips": [{"id": "c1", "schedule_animation_key": key}]})
                self.assertEqual(pack.clips[0].schedule_animation_key, key)
                self.assertEqual(parse_event_assets(serialize_event_assets(pack)), pack)

    def test_schedule_animation_key_rejects_invalid_segments_and_total_length(self):
        for key in (None, False, ".", ".sip", "sip.", "mod..sip", "mod.s ip", "mod.síp",
                    "mod.sip\n", "mod/sip", r"mod\sip", "mod.{{token}}", "mod-sip", "a." + "b" * 63):
            with self.subTest(key=key):
                with self.assertRaisesRegex(EventAssetError, "schedule animation key"):
                    parse_event_assets({"clips": [{"id": "c1", "schedule_animation_key": key}]})

    def test_pack_serialize_parse_roundtrip_and_lookups(self):
        pack = EventAssetPack(
            clips=(
                AnimationClip(
                    id="clip-1",
                    name="Guitar strum",
                    target_actor="$npc",
                    steps=(FrameStep(24, 2), FrameStep(25, 2)),
                    frame_ms=200,
                    mode="loop",
                    pixel_offset=(2, -4),
                ),
            ),
            outfits=(
                EventOutfit(
                    id="outfit-1",
                    name="Raincoat",
                    actor_id="$npc",
                    suffix="Raincoat",
                    sprite_ref="event_assets/outfits/outfit-1/sprite.png",
                    portrait_ref={"original": "event_assets/outfits/outfit-1/portrait.png", "selected": "original"},
                ),
            ),
            props=(
                PropAsset(
                    id="prop-1",
                    slug="boombox",
                    name="Boombox",
                    texture_ref="event_assets/props/boombox.png",
                    frame_width=16,
                    frame_height=16,
                    frame_count=2,
                    scale=1,
                    default_depth="y_sort",
                ),
            ),
            temp_actors=(
                TempActorSheet(
                    id="ta-1",
                    slug="marcello",
                    name="Marcello",
                    display_name="Marcello",
                    actor_subtype="character",
                    frame_width=16,
                    frame_height=32,
                    is_breather=True,
                    sprite_ref="event_assets/actors/ta-1/sprite.png",
                    portrait_ref="event_assets/actors/ta-1/portrait.png",
                ),
            ),
            cutscene_maps=(
                CutsceneMap(
                    id="cm-1",
                    slug="cliffside",
                    name="Cliffside Overlook",
                    source_kind="tile_builder",
                    is_outdoors=True,
                    width=24,
                    height=18,
                    tmx_ref="event_assets/maps/cm-1/map.tmx",
                    seed_vanilla_map="Mountain",
                    seed_crop_rect=(10, 10, 24, 18),
                    custom_tilesheets=("event_assets/maps/cm-1/custom.png",),
                    placeholder=True,
                    placeholder_description="Needs moonlit cliff tiles",
                ),
            ),
            sprite_row_labels={4: "Guitar", 5: "Sitting"},
        )
        raw = serialize_event_assets(pack)
        restored = parse_event_assets(raw)
        self.assertEqual(restored, pack)
        self.assertEqual(restored.get_clip("clip-1"), pack.clips[0])
        self.assertEqual(restored.get_outfit("outfit-1"), pack.outfits[0])
        self.assertEqual(restored.get_prop("prop-1"), pack.props[0])
        self.assertEqual(restored.get_temp_actor("temp:ta-1"), pack.temp_actors[0])
        self.assertEqual(restored.get_cutscene_map("cliffside"), pack.cutscene_maps[0])
        self.assertEqual(len(restored.placeholders()), 1)
        self.assertEqual(restored.placeholders()[0][0], "cutscene_map")
        refs = set(event_asset_file_references(restored))
        self.assertIn("event_assets/props/boombox.png", refs)
        self.assertIn("event_assets/maps/cm-1/map.tmx", refs)
        self.assertIn("event_assets/maps/cm-1/custom.png", refs)

    def test_rejects_path_traversal_and_invalid_slugs(self):
        for bad in (
            {"props": [{"id": "p1", "slug": "bad/slug", "name": "Bad"}]},
            {"props": [{"id": "p1", "slug": "mod.prop"}]},
            {"cutscene_maps": [{"id": "m1", "slug": "mod.map"}]},
            {"outfits": [{"id": "o1", "suffix": "mod.outfit"}]},
            {"props": [{"id": "p1", "slug": "ok", "name": "Ok", "texture_ref": "../escape.png"}]},
            {"outfits": [{"id": "o1", "name": "Ok", "suffix": "bad space"}]},
            {"cutscene_maps": [{"id": "m1", "slug": "ok", "name": "Ok", "tmx_ref": "/abs/path.tmx"}]},
            {"clips": [{"id": "c1", "name": "Ok", "steps": [{"frame": 0, "repeat": 99}]}]},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(EventAssetError):
                    parse_event_assets(bad)

    def test_ensure_tmx_outdoors_property_sets_and_swaps_cleanly(self):
        outdoor_bytes = ensure_tmx_outdoors_property(MINIMAL_TMX, is_outdoors=True)
        root_out = ET.fromstring(outdoor_bytes)
        props_out = {p.get("name"): p.get("value") for p in root_out.findall("./properties/property")}
        self.assertEqual(props_out.get("Outdoors"), "T")
        self.assertNotIn("Indoors", props_out)

        indoor_bytes = ensure_tmx_outdoors_property(outdoor_bytes, is_outdoors=False)
        root_in = ET.fromstring(indoor_bytes)
        props_in = {p.get("name"): p.get("value") for p in root_in.findall("./properties/property")}
        self.assertEqual(props_in.get("Indoors"), "T")
        self.assertNotIn("Outdoors", props_in)

        with self.assertRaises(EventAssetError):
            ensure_tmx_outdoors_property(b"<!DOCTYPE foo><map/>", is_outdoors=True)

    def test_projects_save_load_and_copy_project_preserve_event_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "src"
            dst_dir = root / "dst"
            prop_file = src_dir / "event_assets" / "props" / "lantern.png"
            prop_file.parent.mkdir(parents=True, exist_ok=True)
            prop_file.write_bytes(b"\x89PNG\r\n\x1a\nfake-png-bytes")

            doc = new_project()
            pack = EventAssetPack(
                props=(PropAsset(id="p1", slug="lantern", name="Lantern", texture_ref="event_assets/props/lantern.png"),),
                sprite_row_labels={4: "Tea"},
            )
            doc["event_assets"] = serialize_event_assets(pack)
            before = copy.deepcopy(doc)

            src_json = save_project(doc, src_dir / "character.json")
            loaded = load_project(src_json)
            self.assertEqual(loaded["event_assets"], before["event_assets"])

            dst_json = copy_project(loaded, src_json, dst_dir / "character.json")
            self.assertTrue((dst_dir / "event_assets" / "props" / "lantern.png").exists())
            reopened = load_project(dst_json)
            self.assertEqual(parse_event_assets(reopened["event_assets"]), pack)

            # Reject path escape inside event_assets via projects boundary
            bad_doc = copy.deepcopy(doc)
            bad_doc["event_assets"]["props"][0]["texture_ref"] = "../../outside.png"
            with self.assertRaises(ProjectError):
                save_project(bad_doc, src_dir / "character.json")


if __name__ == "__main__":
    unittest.main()
