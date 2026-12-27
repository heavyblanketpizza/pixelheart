"""Artwork, artist notes, and game behaviors deliberately have separate identities."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, PngImagePlugin

from meetcute_core.artwork_context import (
    artwork_review_key, build_artwork_context, carry_artwork_context, frame_digests,
)
from meetcute_core.artwork_review import load_review_sheet
from meetcute_core.event_assets import AnimationClip, EventAssetPack, FrameStep
from meetcute_core.projects import copy_project, load_project, new_project, resolve_artwork, save_project


class ArtworkContextTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.project = self.folder / "character.json"
        self.doc = new_project()
        self.char = self.doc["character"]
        self.char.update(name="Robin Two", internal_name="RobinTwo", romanceable=True, gender="Male",
                         schedule=[], dialogues=[], events=[])
        self.art = self.doc["artwork"]
        self.path = self.folder / "sprite.png"
        self.art["sprite"] = self.path.name
        self.sheet = self.png(self.path)

    def png(self, path, kind="sprite", size=(64, 480), edited=False):
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("Private", "Never copy this field")
        with Image.new("RGBA", size, (13, 29, 40, 255)) as image:
            if edited:
                image.putpixel((0, 0), (255, 0, 0, 255))
            image.save(path, pnginfo=metadata)
        return load_review_sheet(path, kind)

    def manifest(self, data, subdir="sprites/default", name="frame-manifest.json"):
        folder = self.folder / "artwork" / subdir
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def context(self, sheet=None, **kwargs):
        return build_artwork_context(sheet or self.sheet, self.doc, self.project, **kwargs)

    def test_plain_sheet_distinguishes_roles_unknown_slots_and_numeric_facings(self):
        self.char["schedule"] = [{"facing": 0, "location": "Town", "time": "12:00"},
                                 {"facing": "right", "location": "Beach"}]
        ctx = self.context()
        self.assertEqual([c.frames[0] for c in ctx.clips], [0, 4, 8, 12])
        self.assertEqual(ctx.labels[37], "Pose")
        self.assertNotIn(37, ctx.uses)
        self.assertEqual(ctx.uses[8][0].target, "schedule.0")
        self.assertIn("Town", ctx.uses[8][0].label)
        self.assertEqual(ctx.uses[4][0].target, "schedule.1")
        self.assertIn("Kiss", ctx.uses[28][0].label)
        self.assertEqual(ctx.uses[28][0].target, "artwork.kiss")
        self.assertNotIn(35, ctx.uses)
        self.assertEqual(len(ctx.labels), 60)

    def test_subset_manifest_and_exact_extension_preserve_timing_and_pairs(self):
        digests = frame_digests(self.sheet)
        self.manifest({
            "sheet": {"sha256": "0" * 64},
            "frames": [{"index": i, "rgba_sha256": digests[i], "filename": f"{i}-profile-right-b.png"}
                       for i in range(52)],
            "character_data_fields": {"KissSpriteIndex": 35, "KissSpriteFacingRight": False},
            "composite_regions": [{"cells": [40, 41]}, {"cells": [43, 44]}],
            "preview_animations": {
                "fish": {"frames": [40, 42], "durations": [500, 700], "width": 32},
                "bad": {"frames": [55], "durations": [100]},
            },
        })
        timing = [900, 240, 350, 180, 650, 250, 500, 430]
        self.manifest({
            "extended_png_sha256": hashlib.sha256(self.path.read_bytes()).hexdigest(),
            "frames": [{"Frame": i+52, "Duration": ms, "Name": f"Beat {i}"} for i, ms in enumerate(timing)]
        }, "sprites/default/perfume-v3")
        self.manifest({"extended_png_sha256": "f"*64,
                       "frames": [{"Frame": 52, "Name": "Stale", "Duration": 420}]},
                      "sprites/default/perfume-v2")
        before = deepcopy(self.doc)
        ctx = self.context(variant="spring")
        self.assertEqual(self.doc, before)
        self.assertEqual(ctx.labels[37], "Right profile B")
        self.assertEqual(ctx.labels[52], "Beat 0")
        self.assertEqual(ctx.pairs, {40: 40, 41: 40})
        self.assertEqual(ctx.clips[-2].span, 2)
        self.assertEqual(ctx.clips[-1].name, "Perfume")
        self.assertEqual(ctx.clips[-1].durations, tuple(timing))
        self.assertEqual(sum(ctx.clips[-1].durations), 3500)
        self.assertEqual(len(ctx.clips), 6)
        self.assertEqual((ctx.artist_kiss_index, ctx.artist_kiss_facing_right), (35, False))
        self.assertEqual((ctx.kiss_index, ctx.kiss_facing_right), (28, True))
        self.assertTrue(ctx.notes)
        self.assertEqual(ctx.owner, "default")

    def test_verified_still_groups_survive_legacy_row_notes_and_existing_approvals(self):
        self.manifest({
            "sheet_sha256": self.sheet.source_sha256,
            "frames": [{"index": i, "group": "ceremony" if i < 51 else "sleep"}
                       for i in range(48, 52)],
        })
        context = self.context(event_assets=EventAssetPack(sprite_row_labels={12: "Old row"}))
        groups = {a.name: a.cells for a in context.actions}
        self.assertEqual(groups["Ceremony"], (48, 49, 50))
        self.assertEqual(groups["Sleep"], (51,))
        before = replace(context, groups={**context.groups, 51: "Old row"}, legacy_row_hints={})
        self.assertEqual(artwork_review_key(self.sheet, before, 51),
                         artwork_review_key(self.sheet, context, 51))

    def test_untrusted_or_stale_sidecars_never_load(self):
        digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
        data = {"sheet_sha256": digest, "frames": [{"index": 37, "label": "Misplaced"}]}
        self.manifest(data, "sprites/default/big").write_text(" "*600000 + json.dumps(data))
        self.manifest(data, "sprites/default/one/two")
        bad = self.manifest(data, "sprites/default/broken")
        bad.write_text("[[[")
        outside = self.manifest(data, "sprites/winter")
        try:
            (self.folder / "artwork/sprites/default/manifest.json").symlink_to(outside)
            (self.folder / "artwork/sprites/default/sibling").symlink_to(outside.parent, target_is_directory=True)
        except OSError:
            pass  # Some Windows installations require elevated symlink permissions.
        self.assertEqual(self.context().labels[37], "Pose")
        self.manifest(data)
        self.assertEqual(self.context().labels[37], "Misplaced")
        changed = self.png(self.folder / "other.png", edited=True)
        self.assertEqual(self.context(changed).labels[37], "Pose")

    def test_bad_artist_values_fail_closed(self):
        self.manifest({
            "sheet_sha256": hashlib.sha256(self.path.read_bytes()).hexdigest(),
            "frames": [{"index": True, "label": "False"}, None, {"index": 31, "label": "<b>Hi"}],
            "composite_regions": [{"cells": [40, True]}, {"cells": [59, 60]}],
            "preview_animations": {"long": {"frames": [20], "durations": [9999999]},
                                   "broken": {"frames": [23], "durations": [200], "width": 32},
                                   "zero": {"frames": [17], "durations": [False]},
                                   "foreign": {"frames": [700], "durations": [500]}},
        })
        ctx = self.context()
        self.assertEqual(len(ctx.clips), 4)
        self.assertFalse(ctx.pairs)
        self.assertNotIn("<", ctx.labels[31])

    def test_carry_on_paint_and_fork_binds_to_new_sheet_only(self):
        self.manifest({"sheet_sha256": hashlib.sha256(self.path.read_bytes()).hexdigest(),
                       "frames": [{"index": 27, "label": "Clap"}],
                       "preview_animations": {"clap": {"frames": [27, 31, 27], "durations": [400, 170, 550]}}})
        old = self.context()
        record = {"selected": "painted", "painted": "copy.png"}
        new = self.png(self.folder / "copy.png", edited=True)
        carry_artwork_context(record, old, new)
        self.art["variants"] = {"spring": {"sprite": json.loads(json.dumps(record))}}
        ctx = self.context(new, variant="spring")
        self.assertEqual(ctx.owner, "spring")
        self.assertEqual(ctx.labels[27], "Clap")
        self.assertEqual(ctx.clips[-1], old.clips[-1])
        self.assertEqual(self.context(variant="spring").labels[27], "Pose")
        self.assertNotIn("Private", json.dumps(record))
        self.assertNotIn("artwork_context", self.art)

    def test_save_as_retains_only_verified_metadata_across_versions_and_variants(self):
        prepared = self.folder / "prepared.png"
        self.png(prepared, edited=True)
        winter = self.folder / "winter.png"
        self.png(winter, "portrait", (256, 384))
        self.art.update(sprite={"original": self.path.name, "prepared": prepared.name, "selected": "prepared"},
                        variants={"winter": {"portrait": winter.name}, "spring": {"sprite": self.path.name}})
        self.manifest({"sheet_sha256": self.sheet.source_sha256, "paths": ["private.png"],
                       "frames": [{"index": 21, "label": "Cheers"}],
                       "preview_animations": {"cheer": {"frames": [21, 24, 21], "durations": [450, 280, 520]}}})
        self.manifest({"sheet_sha256": hashlib.sha256(prepared.read_bytes()).hexdigest(),
                       "composite_regions": [{"cells": [40, 41]}],
                       "character_data_fields": {"KissSpriteIndex": 35, "KissSpriteFacingRight": False},
                       "preview_animations": {"cast": {"frames": [40, 40], "width": 32, "durations": [70, 90]}}},
                      "sprites/default/prepared")
        self.manifest({"sheet_sha256": hashlib.sha256(winter.read_bytes()).hexdigest(),
                       "frames": [{"index": 3, "expression": "Frosty"}]}, "portraits/winter", "manifest.json")
        self.manifest({"sheet_sha256": "bad", "frames": [{"index": 35, "label": "Foreign"}]}, "sprites/spring")
        (self.folder / "artwork/sprites/default/private.png").write_bytes(b"unrelated")
        save_project(self.doc, self.project)
        before = deepcopy(self.doc)
        original = self.project.read_bytes()
        project = copy_project(self.doc, self.project, self.folder / "copy")
        copied = load_project(project)
        self.assertEqual(self.doc, before)
        self.assertEqual(self.project.read_bytes(), original)
        self.assertNotIn("private.png", project.read_text())
        self.assertFalse((project.parent / "artwork/sprites").exists())
        self.assertIsInstance(copied["artwork"]["variants"]["spring"]["sprite"], str)
        record = copied["artwork"]["sprite"]
        self.assertEqual(record["selected"], "prepared")
        for key in ("prepared", "original"):
            record["selected"] = key
            path = resolve_artwork(copied, project, "sprite")
            sheet = load_review_sheet(path, "sprite")
            ctx = build_artwork_context(sheet, copied, project)
            if key == "prepared":
                self.assertEqual(ctx.artist_kiss_index, 35)
                self.assertEqual(ctx.pairs, {40: 40, 41: 40})
                self.assertEqual(ctx.clips[-1].span, 2)
                self.assertEqual(ctx.clips[-1].durations, (70, 90))
            else:
                self.assertFalse(ctx.pairs)
                self.assertEqual(ctx.labels[21], "Cheers")
                self.assertEqual(ctx.clips[-1].durations, (450, 280, 520))
        sheet = load_review_sheet(resolve_artwork(copied, project, "portrait", variant="winter"), "portrait")
        self.assertEqual(build_artwork_context(sheet, copied, project, variant="winter").labels[3], "Frosty")

    def test_hd_labels_dialogue_aliases_overrides_and_other_characters(self):
        path = self.folder / "portrait.png"
        self.art["portrait"] = path.name
        sheet = self.png(path, "portrait", (1024, 2560))
        self.manifest({"sheet_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                       "frames": [{"index": 3, "expression": "sly"}, {"index": 7, "expression": "wry-amusement"}]},
                      "portraits/default", "manifest.json")
        self.char["dialogues"] = [{"trigger": "Sun", "text": "Hello, @.$u#$b#Another!$7"},
                                  {"trigger": "AcceptGift", "text": "Nice!$h", "alternatives": ["Oh.$s"]}]
        self.char["life"] = {"dialogues": [{"name": "Spring", "text": "A rose.$l", "enabled": True}]}
        self.char["gifts"] = {"reactions": {"hate": "No.$a"}}
        self.char["events"] = [{"name": "First", "story": {"stage": "ready", "beats": [
            {"kind": "dialogue", "actor": "$npc", "text": "Really?$7"},
            {"kind": "dialogue", "actor": "SomeoneElse", "text": "Wrong$8"}]}}]
        self.art["labels"] = {"default": {"portrait": {"7": "Grinning"}}}
        ctx = self.context(sheet)
        self.assertEqual(ctx.labels[3], "Sly")
        self.assertEqual(ctx.labels[7], "Grinning")
        self.assertEqual(ctx.uses[3][0].text, "Hello, Farmer.")
        self.assertEqual(ctx.uses[1][0].target, "dialogue.1")
        self.assertEqual(ctx.uses[2][0].text, "Oh.")
        self.assertEqual(ctx.uses[2][0].reply, 1)
        self.assertEqual(ctx.uses[4][0].text, "A rose.")
        self.assertEqual(ctx.uses[4][0].target, "life.dialogues.0")
        self.assertEqual(ctx.uses[5][0].target, "gifts.reactions.hate")
        self.assertEqual([u.target for u in ctx.uses[7]], ["dialogue.0", "story.0"])
        self.assertNotIn(8, ctx.uses)

    def test_event_packs_named_and_inline_clips_preserve_repeat_flip_and_outfits(self):
        assets = EventAssetPack(clips=(
            AnimationClip("hug", "Hug", steps=(FrameStep(24), FrameStep(26, 2), FrameStep(27)),
                          frame_ms=220, mode="ping_pong", flip=True),
            AnimationClip("other", "Foreign", target_actor="farmer", steps=(FrameStep(14),)),
            AnimationClip("short", "Unavailable", steps=(FrameStep(62),)),
            AnimationClip("tall", "Outfit", sheet_ref="special", steps=(FrameStep(12),)),
        ), sprite_row_labels={6: "Special"})
        self.char["events"] = [{"status": "ready", "name": "Hug", "scenes": [
            {"actors": [{"actor_id": "$npc", "initial_pose_frame": 32}], "beats": [
                {"cues": [{"kind": "sprite", "mode": "animate", "clip_id": "hug"},
                          {"kind": "sprite", "mode": "animate", "inline_steps": [{"frame": 18, "repeat": 2}],
                           "frame_ms": 100, "anim_mode": "hold_last"}]},
                {"cues": [{"kind": "outfit", "actor": "$npc", "outfit_id": "other"},
                          {"kind": "sprite", "mode": "pose", "actor": "$npc", "frame": 21}]},
            ]}]}]
        ctx = self.context(event_assets=assets)
        self.assertEqual(ctx.groups[25], "Special")
        self.assertEqual(len(ctx.clips), 6)
        self.assertEqual(ctx.clips[4].frames, (24, 26, 26, 27, 26, 26))
        self.assertTrue(ctx.clips[4].flip)
        self.assertEqual(ctx.clips[5].mode, "hold_last")
        self.assertEqual(ctx.clips[5].durations, (100, 100))
        self.assertEqual(ctx.uses[32][0].target, "story.0")
        self.assertEqual(ctx.uses[26][-1].target, "story.0")
        self.assertNotIn(21, ctx.uses)
        self.assertTrue(ctx.notes)

    def test_routine_links_and_missing_event_poses(self):
        self.char["life"] = {"routines": [{"enabled": True, "stops": [{"facing": "left"}]}]}
        self.char["events"] = [{"name": "Hike", "scenes": [
            {"actors": [{"actor_id": "$npc", "initial_pose_frame": 72}], "beats": []}]}]
        ctx = self.context()
        self.assertEqual(ctx.uses[12][0].target, "life.routines.0.stops.0.facing")
        self.assertIn("#72", ctx.notes[0])
        self.assertNotIn(72, ctx.uses)

    def test_route_animation_opening_loop_ending_and_dialogue(self):
        self.char["routine"] = {"version": 2, "rules": [{"name": "By the river", "stops": [
            {"behavior_kind": "animation", "animation_key": "read", "location": "Town",
             "time": 1430, "dialogue_text": "By the river.$h"}]}]}
        self.doc["event_assets"] = {"clips": [
            {"id": "book", "name": "Reading", "schedule_animation_key": "read",
             "intro_steps": [{"frame": 20}], "steps": [{"frame": 21, "repeat": 2}],
             "outro_steps": [{"frame": 22}], "frame_ms": 300,
             "schedule_dialogue_mode": "line", "schedule_dialogue_text": "This ending!$u"}]}
        ctx = self.context()
        self.assertEqual([c.name for c in ctx.clips[4:]], ["Reading · Opening", "Reading", "Reading · Ending"])
        self.assertEqual([c.mode for c in ctx.clips[4:]], ["once", "loop", "once"])
        self.assertEqual(ctx.clips[5].durations, (300, 300))
        for index in (20, 21, 22):
            self.assertIn("By the river", ctx.uses[index][-1].label)
        portrait = self.png(self.folder / "face.png", "portrait", (128, 320))
        faces = self.context(portrait)
        self.assertEqual(faces.uses[3][0].text, "This ending!")
        self.assertEqual(faces.uses[1][0].target, "schedule")

    def test_v2_branches_split_dialogue_and_expression(self):
        sheet = self.png(self.folder / "face.png", "portrait", (128, 320))
        self.char["events"] = [{"name": "First", "scenes": [{"beats": [
            {"anchor": {"kind": "dialogue", "actor": "$npc", "text": "Yay", "expression": "$h"}},
            {"anchor": {"kind": "dialogue", "actor": "$npc", "text": "Narration", "style": "message"}},
            {"anchor": {"kind": "choice", "quick_options": [{"beats": [
                {"anchor": {"kind": "dialogue", "actor": "$npc", "text": "Yes$8"}}]}]}},
        ]}], "branches": {"b": {"segments": [
            {"anchor": {"kind": "dialogue", "style": "split_speak", "actor": "$npc", "split_texts": ["One$u", "Two$6"]}}
        ]}}}]
        ctx = self.context(sheet)
        self.assertEqual(set(ctx.uses), {1, 3, 6, 8})
        self.assertEqual(ctx.uses[1][0].text, "Yay")
        self.assertEqual(ctx.uses[8][0].text, "Yes")

    def test_review_keys_track_only_affected_pixels_and_roles(self):
        def keys(sheet):
            ctx = self.context(sheet)
            return [artwork_review_key(sheet, ctx, i) for i in range(sheet.frame_count)]
        baseline = keys(self.sheet)
        self.assertEqual(baseline, keys(replace(self.sheet, label="Different name")))
        changed = keys(self.png(self.folder / "edited.png", edited=True))
        self.assertEqual([i for i in range(60) if changed[i] != baseline[i]], [0])
        self.char.update(kiss_sprite_index=35, kiss_sprite_facing_right=False)
        remapped = keys(self.sheet)
        self.assertEqual([i for i in range(60) if remapped[i] != baseline[i]], [28, 35])
        largest = self.png(self.folder / "long.png", size=(64, 4096))
        self.assertEqual(len(set(keys(largest))), 512)

    def test_explicit_game_reference_gets_independent_phases_only(self):
        descriptions = {"ada_paint": "16/17 18 18/17 16", "ada_beach_sit": "17/16/17",
                        "ada_unknown": "80/100/100", "another_paint": "2/3/4"}
        with (patch("meetcute_core.game_scene_assets.asset_path", return_value=self.path),
              patch("meetcute_core.game_scene_assets.content_root", return_value=self.folder),
              patch("meetcute_core.xnb_preview.string_dictionary", return_value=descriptions)):
            self.assertEqual(len(self.context(game_root=self.folder).clips), 4)
            ctx = self.context(reference_npc="Ada", game_root=self.folder)
            self.assertEqual(len(ctx.clips), 7)
            self.assertEqual(ctx.clips[-2].frames, (17, 18, 18))
            self.assertEqual(ctx.clips[-1].source, "Game reference")
            self.assertFalse(ctx.uses)
            beach = self.context(variant="beach", reference_npc="Ada", game_root=self.folder)
            self.assertEqual(beach.clips[-2].frames, (16,))
