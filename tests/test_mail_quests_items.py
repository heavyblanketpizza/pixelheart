"""Comprehensive unit tests for meetcute_core.custom_items and meetcute_core.mail_quests.

Covers:
- Frozen domain models & lossless parse/serialize round-trips (preserving extra keys)
- Path traversal & symlink escape blocking in custom_item_asset_relpath / resolve_custom_item_path
- Strict 16x16 horizontal RGBA atlas packing & non-16x16 / non-PNG rejection
- Stardew Valley 1.6.15 traps:
  * Data/Objects unqualified keys (`{{ModId}}_<slug>`, never `(O)`) & Load-before-EditData order
  * Data/CookingRecipes (5 fields, spaces preserved) vs Data/CraftingRecipes (6 fields, safe identifier)
  * `unlock_mode == "mail"` ALWAYS emits `"none"` (preventing `Stats.checkForFriendshipAchievements` auto-mail!)
  * `%item cookingRecipe <Space Name> %%` (NEVER underscores) vs `%item craftingRecipe <Under_Score_Name> %%`
  * Single `%item` per letter (raw `%item` in body rejected)
  * Exact 10 valid `[textcolor ...]` names & `[letterbg 0..4]`
  * Mandatory field 9 (`reaction_text`) on `ItemDelivery`, `LostItem`, `SecretLostItem` (10 fields vs 9 fields)
  * Broken `Fishing` quest type explicitly rejected; `/` forbidden in quest text fields
  * `Data/TriggerActions` `Id` == dict key verbatim; `DayEnding` (default tomorrow) vs `DayStarted` + `Now`
  * GSQ conditions (`PLAYER_FRIENDSHIP_POINTS`, `PLAYER_HAS_SEEN_EVENT`, `SEASON`/`DAY_OF_MONTH`/`YEAR`, relationship)
- Zero Qt imports verified via AST and runtime `sys.modules` check.
"""
from __future__ import annotations

import ast
from dataclasses import FrozenInstanceError
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

from meetcute_core import custom_items as ci
from meetcute_core import mail_quests as mq


def _write_png(path: Path, size: tuple[int, int], color: tuple[int, int, int, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", size, color)
    img.save(path, format="PNG")


class TestZeroQtImports(unittest.TestCase):
    def test_no_qt_imports_in_source_or_runtime(self) -> None:
        core_dir = Path(__file__).resolve().parent.parent / "meetcute_core"
        for filename in ("custom_items.py", "mail_quests.py"):
            source = (core_dir / filename).read_text(encoding="utf-8")
            tree = ast.parse(source, filename=filename)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(
                            alias.name.startswith(("PySide", "PyQt", "qtpy")),
                            f"{filename} imports Qt module {alias.name}",
                        )
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertFalse(
                        node.module.startswith(("PySide", "PyQt", "qtpy")),
                        f"{filename} imports from Qt module {node.module}",
                    )
        probe = (
            "import sys; "
            "import meetcute_core.custom_items, meetcute_core.mail_quests; "
            "qt = [m for m in sys.modules if m.startswith(('PySide6', 'PyQt5', 'PyQt6'))]; "
            "assert not qt, f'Qt modules loaded: {qt}'"
        )
        proc = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=str(core_dir.parent),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"Clean subprocess runtime Qt import check failed:\n{proc.stdout}\n{proc.stderr}",
        )


class TestCustomItemsModelsAndPaths(unittest.TestCase):
    def test_id_and_relpath_helpers(self) -> None:
        self.assertEqual(ci.custom_item_asset_relpath("meadow_tea"), "custom_items/meadow_tea.png")
        self.assertEqual(ci.unqualified_custom_item_id("meadow_tea"), "{{ModId}}_meadow_tea")
        self.assertEqual(ci.qualified_custom_item_id("meadow_tea"), "(O){{ModId}}_meadow_tea")
        self.assertEqual(
            ci.qualified_custom_item_id("meadow_tea", mod_id_token="MeetCute.Maren"),
            "(O)MeetCute.Maren_meadow_tea",
        )

        for bad_slug in ("", "../evil", "a/b", "a\\b", "bad slug", "item:1", "has.dot"):
            with self.assertRaises(ci.CustomItemError):
                ci.custom_item_asset_relpath(bad_slug)
            with self.assertRaises(ci.CustomItemError):
                ci.unqualified_custom_item_id(bad_slug)

    def test_resolve_custom_item_path_blocks_traversal_and_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, tempfile.TemporaryDirectory() as outside_dir:
            root = Path(tmpdir)
            valid = root / "custom_items" / "meadow_tea.png"
            _write_png(valid, (16, 16), (40, 180, 120, 255))

            resolved = ci.resolve_custom_item_path(root, "custom_items/meadow_tea.png")
            self.assertEqual(resolved, valid)

            resolved_dict = ci.resolve_custom_item_path(
                root,
                {"selected": "painted", "original": "custom_items/raw.png", "painted": "custom_items/meadow_tea.png"},
            )
            self.assertEqual(resolved_dict, valid)

            self.assertIsNone(ci.resolve_custom_item_path(root, None))
            self.assertIsNone(ci.resolve_custom_item_path(None, "custom_items/meadow_tea.png"))

            for evil in (
                "../secret.png",
                "custom_items/../../secret.png",
                "/etc/passwd",
                "C:\\Windows\\win.ini",
                "custom_items/bad\x00.png",
                "custom_items/bad:stream.png",
                ".",
            ):
                with self.assertRaises(ci.CustomItemError, msg=f"Should reject {evil!r}"):
                    ci.resolve_custom_item_path(root, evil)

            with self.assertRaises(ci.CustomItemError):
                ci.resolve_custom_item_path(root, {"selected": "invalid_key", "original": "custom_items/meadow_tea.png"})

            outside_file = Path(outside_dir) / "secret.png"
            _write_png(outside_file, (16, 16), (255, 0, 0, 255))
            symlink_path = root / "custom_items" / "escape_link.png"
            os.symlink(outside_file, symlink_path)
            with self.assertRaises(ci.CustomItemError):
                ci.resolve_custom_item_path(root, "custom_items/escape_link.png")

    def test_lossless_round_trip_items_and_recipes(self) -> None:
        raw_items = [
            {
                "id": "item-1",
                "slug": "meadow_tea",
                "display_name": "Meadow Frost Tea",
                "description": "Steeped by Maren with wild mint.",
                "category": -7,
                "item_type": "Cooking",
                "price": 180,
                "edibility": 24,
                "is_drink": True,
                "buffs": [
                    {
                        "id": "Drink",
                        "duration": 360,
                        "attributes": {"Speed": 1.0, "LuckLevel": 1.5},
                        "future_buff_meta": "keep-me",
                    }
                ],
                "context_tags": ["color_cyan", "tea_item"],
                "sprite_ref": {"selected": "painted", "painted": "custom_items/meadow_tea.png"},
                "placeholder": False,
                "placeholder_description": "",
                "gift_taste": "love",
                "exclude_from_shipping": True,
                "exclude_from_random_sale": True,
                "custom_future_field": {"author_note": "preserved"},
            }
        ]
        parsed_items = ci.parse_custom_items(raw_items)
        self.assertEqual(len(parsed_items), 1)
        item = parsed_items[0]
        self.assertEqual(item.slug, "meadow_tea")
        self.assertEqual(item.gift_taste, "love")
        self.assertEqual(item.gift_taste_override, "love")
        self.assertEqual(len(item.buffs), 1)
        self.assertEqual(item.buffs[0].attributes, (("Speed", 1.0), ("LuckLevel", 1.5)))

        serialized_items = ci.serialize_custom_items(parsed_items)
        self.assertEqual(serialized_items[0]["custom_future_field"], {"author_note": "preserved"})
        self.assertEqual(serialized_items[0]["buffs"][0]["future_buff_meta"], "keep-me")
        self.assertEqual(ci.parse_custom_items(serialized_items), parsed_items)

        raw_recipes = [
            {
                "id": "rec-1",
                "item_id": "item-1",
                "recipe_kind": "cooking",
                "display_name": "Meadow Frost Tea",
                "ingredients": [["815", 1], ["-5", 1]],
                "yield_count": 2,
                "unlock_mode": "mail",
                "unlock_hearts": 4,
                "future_recipe_flag": True,
            }
        ]
        parsed_recipes = ci.parse_custom_recipes(raw_recipes)
        self.assertEqual(len(parsed_recipes), 1)
        self.assertEqual(parsed_recipes[0].ingredients, (("815", 1), ("-5", 1)))
        serialized_recipes = ci.serialize_custom_recipes(parsed_recipes)
        self.assertTrue(serialized_recipes[0]["future_recipe_flag"])
        self.assertEqual(ci.parse_custom_recipes(serialized_recipes), parsed_recipes)

    def test_resolve_item_ref_matrix(self) -> None:
        item = ci.CustomItem(id="item-1", slug="meadow_tea", display_name="Meadow Frost Tea")
        self.assertEqual(ci.resolve_item_ref("item-1", (item,), qualified=True), "(O){{ModId}}_meadow_tea")
        self.assertEqual(ci.resolve_item_ref("item-1", (item,), qualified=False), "{{ModId}}_meadow_tea")
        self.assertEqual(ci.resolve_item_ref("custom:meadow_tea", (item,), qualified=True), "(O){{ModId}}_meadow_tea")
        self.assertEqual(ci.resolve_item_ref("meadow_tea", (item,), qualified=False), "{{ModId}}_meadow_tea")
        self.assertEqual(ci.resolve_item_ref("815", (item,), qualified=True), "(O)815")
        self.assertEqual(ci.resolve_item_ref("(O)815", (item,), qualified=False), "815")
        self.assertEqual(ci.resolve_item_ref("(BC)8", (item,), qualified=False), "(BC)8")
        # Category integers stay bare negative integers regardless of qualified flag!
        self.assertEqual(ci.resolve_item_ref("-5", (item,), qualified=True), "-5")
        self.assertEqual(ci.resolve_item_ref("-6", (item,), qualified=False), "-6")


class TestCustomItemsAtlasAndCompilation(unittest.TestCase):
    def test_build_objects_atlas_png_packs_16x16_horizontally_and_skips_placeholders(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write_png(root / "custom_items" / "tea.png", (16, 16), (10, 200, 150, 255))
            _write_png(root / "custom_items" / "charm.png", (16, 16), (220, 180, 40, 255))

            items = (
                ci.CustomItem(id="i1", slug="tea", display_name="Meadow Tea", sprite_ref="custom_items/tea.png"),
                ci.CustomItem(id="i2", slug="wip", display_name="WIP Locket", placeholder=True),
                ci.CustomItem(id="i3", slug="charm", display_name="Lantern Charm", sprite_ref="custom_items/charm.png"),
            )
            atlas_bytes, index_map = ci.build_objects_atlas_png(items, root)
            self.assertEqual(index_map, {"i1": 0, "i3": 1})
            with Image.open(io.BytesIO(atlas_bytes)) as img:
                self.assertEqual(img.format, "PNG")
                self.assertEqual(img.mode, "RGBA")
                self.assertEqual(img.size, (32, 16))
                self.assertEqual(img.getpixel((0, 0)), (10, 200, 150, 255))
                self.assertEqual(img.getpixel((15, 15)), (10, 200, 150, 255))
                self.assertEqual(img.getpixel((16, 0)), (220, 180, 40, 255))
                self.assertEqual(img.getpixel((31, 15)), (220, 180, 40, 255))

    def test_build_objects_atlas_rejects_wrong_dimensions_and_non_png(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write_png(root / "custom_items" / "too_big.png", (32, 32), (255, 0, 0, 255))
            bad_item = ci.CustomItem(
                id="i-big", slug="too_big", display_name="Too Big", sprite_ref="custom_items/too_big.png"
            )
            with self.assertRaises(ci.CustomItemError):
                ci.build_objects_atlas_png((bad_item,), root)

            jpg_as_png = root / "custom_items" / "fake.png"
            jpg_as_png.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (16, 16), (50, 50, 50)).save(jpg_as_png, format="JPEG")
            fake_item = ci.CustomItem(
                id="i-jpg", slug="fake", display_name="Fake PNG", sprite_ref="custom_items/fake.png"
            )
            with self.assertRaises(ci.CustomItemError):
                ci.build_objects_atlas_png((fake_item,), root)

    def test_compile_custom_items_and_recipes_enforces_1615_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write_png(root / "custom_items" / "meadow_tea.png", (16, 16), (20, 190, 160, 255))
            _write_png(root / "custom_items" / "brass_charm.png", (16, 16), (210, 170, 60, 255))

            tea = ci.CustomItem(
                id="i-tea",
                slug="meadow_tea",
                display_name="Meadow Frost Tea",
                description="Crisp mint and citrus leaves.",
                category=-7,
                item_type="Cooking",
                price=180,
                edibility=24,
                is_drink=True,
                buffs=(ci.CustomItemBuffs(duration=360, attributes=(("Speed", 1.0), ("LuckLevel", 1.0))),),
                context_tags=("color_cyan", "tea_item"),
                sprite_ref="custom_items/meadow_tea.png",
                gift_taste="love",
            )
            charm = ci.CustomItem(
                id="i-charm",
                slug="brass_charm",
                display_name="Brass Lantern Charm",
                description="Hand-cast by Alder.",
                category=0,
                item_type="Crafting",
                price=250,
                edibility=-300,
                sprite_ref="custom_items/brass_charm.png",
            )
            cook_rec = ci.CustomRecipe(
                id="r-tea",
                item_id="i-tea",
                recipe_kind="cooking",
                display_name="Meadow Frost Tea",
                ingredients=(("815", 1), ("635", 1)),
                yield_count=1,
                unlock_mode="mail",
                unlock_hearts=4,
            )
            craft_rec = ci.CustomRecipe(
                id="r-charm",
                item_id="i-charm",
                recipe_kind="crafting",
                display_name="Brass Lantern Charm",
                ingredients=(("338", 2), ("335", 1)),
                yield_count=2,
                unlock_mode="mail",
                unlock_hearts=6,
            )
            default_rec = ci.CustomRecipe(
                id="r-tea-def",
                item_id="i-tea",
                recipe_kind="cooking",
                display_name="Warm Tea Batch",
                ingredients=(("custom:meadow_tea", 1), ("-6", 1)),
                yield_count=1,
                unlock_mode="default",
            )

            patches, extra_files = ci.compile_custom_items_patches(
                (tea, charm),
                (cook_rec, craft_rec, default_rec),
                "MeetCute.Maren_Maren",
                project_root=root,
            )
            self.assertIn("assets/objects.png", extra_files)
            self.assertEqual([p["Action"] for p in patches], ["Load", "EditData", "EditData", "EditData"])
            self.assertEqual(
                [p["Target"] for p in patches],
                ["Mods/{{ModId}}/Objects", "Data/Objects", "Data/CookingRecipes", "Data/CraftingRecipes"],
            )

            # Data/Objects keys must be UNQUALIFIED (`{{ModId}}_<slug>`, never `(O)`)
            objects = patches[1]["Entries"]
            self.assertIn("{{ModId}}_meadow_tea", objects)
            self.assertNotIn("(O){{ModId}}_meadow_tea", objects)
            tea_data = objects["{{ModId}}_meadow_tea"]
            self.assertEqual(tea_data["Texture"], "Mods/{{ModId}}/Objects")
            self.assertEqual(tea_data["SpriteIndex"], 0)
            self.assertEqual(objects["{{ModId}}_brass_charm"]["SpriteIndex"], 1)
            self.assertTrue(tea_data["CanBeGivenAsGift"])
            self.assertTrue(tea_data["ExcludeFromShippingCollection"])
            self.assertTrue(tea_data["ExcludeFromRandomSale"])
            self.assertEqual(tea_data["Buffs"][0]["Id"], "Drink")
            self.assertEqual(tea_data["Buffs"][0]["Duration"], 360)
            self.assertEqual(tea_data["Buffs"][0]["CustomAttributes"], {"Speed": 1.0, "LuckLevel": 1.0})

            # Cooking recipe: 5 fields, spaces preserved in key, unlock_mode="mail" -> "none" (NOT `f <Npc> <hearts>`)!
            cooking = patches[2]["Entries"]
            self.assertIn("Meadow Frost Tea", cooking)
            cook_fields = cooking["Meadow Frost Tea"].split("/")
            self.assertEqual(len(cook_fields), 5)
            self.assertEqual(cook_fields[0], "815 1 635 1")
            self.assertEqual(cook_fields[1], "1 10")
            self.assertEqual(cook_fields[2], "{{ModId}}_meadow_tea")
            self.assertEqual(cook_fields[3], "none")
            self.assertEqual(cook_fields[4], "Meadow Frost Tea")

            # Custom item as ingredient + category ingredient in cooking recipe
            batch_fields = cooking["Warm Tea Batch"].split("/")
            self.assertEqual(batch_fields[0], "{{ModId}}_meadow_tea 1 -6 1")
            self.assertEqual(batch_fields[3], "default")

            # Crafting recipe: 6 fields, safe underscore key, yield count preserved, unlock_mode="mail" -> "none"
            crafting = patches[3]["Entries"]
            self.assertEqual(ci.recipe_key_for(craft_rec, charm), "Brass_Lantern_Charm")
            self.assertIn("Brass_Lantern_Charm", crafting)
            craft_fields = crafting["Brass_Lantern_Charm"].split("/")
            self.assertEqual(len(craft_fields), 6)
            self.assertEqual(craft_fields[0], "338 2 335 1")
            self.assertEqual(craft_fields[1], "Home")
            self.assertEqual(craft_fields[2], "{{ModId}}_brass_charm 2")
            self.assertEqual(craft_fields[3], "false")
            self.assertEqual(craft_fields[4], "none")
            self.assertEqual(craft_fields[5], "Brass Lantern Charm")

    def test_validate_custom_items_and_recipes_catches_errors_and_hearts_warning(self) -> None:
        bad_item = ci.CustomItem(
            id="i1",
            slug="123-bad",
            display_name="",
            item_type="InvalidType",
            price=-10,
            edibility=-500,
            gift_taste="obsidian",
            buffs=(ci.CustomItemBuffs(duration=0, attributes=(("NotARealStat", 1.0),)),),
            sprite_ref="../escape.png",
            placeholder=True,
        )
        bad_rec = ci.CustomRecipe(
            id="r1",
            item_id="missing-item",
            recipe_kind="cooking",
            display_name="Bad/Name",
            ingredients=(),
            yield_count=0,
            unlock_mode="hearts",
            unlock_hearts=4,
        )
        issues = ci.validate_custom_items_and_recipes((bad_item,), (bad_rec,), require_ready_art=True)
        fields = {issue["field"]: issue["level"] for issue in issues}
        self.assertEqual(fields["custom_items.0.slug"], "error")
        self.assertEqual(fields["custom_items.0.display_name"], "error")
        self.assertEqual(fields["custom_items.0.item_type"], "error")
        self.assertEqual(fields["custom_items.0.price"], "error")
        self.assertEqual(fields["custom_items.0.edibility"], "error")
        self.assertEqual(fields["custom_items.0.gift_taste"], "error")
        self.assertEqual(fields["custom_items.0.buffs.0.duration"], "error")
        self.assertEqual(fields["custom_items.0.buffs.0.attributes"], "error")
        self.assertEqual(fields["custom_items.0.sprite_ref"], "error")
        self.assertEqual(fields["custom_items.0.placeholder"], "error")
        self.assertEqual(fields["custom_recipes.0.item_id"], "error")
        self.assertEqual(fields["custom_recipes.0.display_name"], "error")
        self.assertEqual(fields["custom_recipes.0.ingredients"], "error")
        self.assertEqual(fields["custom_recipes.0.yield_count"], "error")
        self.assertEqual(fields["custom_recipes.0.unlock_mode"], "warning")


class TestMailAndQuests(unittest.TestCase):
    def test_mail_body_codec_preserves_gender_switch_carets(self) -> None:
        human = "Dear {Farmer},\n\nTell {him / her} Clara says hello.\n-Maren"
        encoded = mq.encode_mail_body(human)
        self.assertEqual(encoded, "Dear @,^^Tell ${him^her}$ Clara says hello.^-Maren")
        self.assertEqual(mq.decode_mail_body(encoded), human)

    def test_lossless_round_trip_mail_and_quests(self) -> None:
        raw_letters = [
            {
                "id": "m-1",
                "slug": "tea_recipe",
                "title": "Maren's Tea Recipe",
                "body": "Dear {Farmer},\n\nTry this blend.\n-Maren",
                "background": 1,
                "text_color": "white",
                "attachment": {
                    "kind": "cooking_recipe",
                    "recipe_name": "Meadow Frost Tea",
                    "future_att_meta": 42,
                },
                "trigger": {
                    "kind": "hearts",
                    "hearts": 3,
                    "send_same_day": False,
                    "future_trig_meta": "ok",
                },
                "enabled": True,
                "future_letter_key": "keep",
            }
        ]
        letters = mq.parse_mail_letters(raw_letters)
        self.assertEqual(len(letters), 1)
        ser_letters = mq.serialize_mail_letters(letters)
        self.assertEqual(ser_letters[0]["future_letter_key"], "keep")
        self.assertEqual(ser_letters[0]["attachment"]["future_att_meta"], 42)
        self.assertEqual(ser_letters[0]["trigger"]["future_trig_meta"], "ok")
        self.assertEqual(mq.parse_mail_letters(ser_letters), letters)

        raw_quests = [
            {
                "id": "q-1",
                "slug": "deliver_tea",
                "quest_type": "ItemDelivery",
                "title": "A Warm Cup",
                "description": "Maren would love a fresh cup of Meadow Frost Tea.",
                "objective": "Bring Maren a Meadow Frost Tea.",
                "target_npc": "$npc",
                "target_item_id": "custom:meadow_tea",
                "count": 1,
                "reaction_text": "You actually brewed it! Thank you, @.$h",
                "money_reward": 350,
                "reward_description": "-1",
                "can_be_cancelled": True,
                "next_quest_id": "",
                "start_mode": "mail",
                "trigger_hearts": 0,
                "enabled": True,
                "future_quest_meta": "saved",
            }
        ]
        quests = mq.parse_story_quests(raw_quests)
        self.assertEqual(len(quests), 1)
        ser_quests = mq.serialize_story_quests(quests)
        self.assertEqual(ser_quests[0]["future_quest_meta"], "saved")
        self.assertEqual(mq.parse_story_quests(ser_quests), quests)

    def test_cooking_space_vs_crafting_underscore_mail_trap(self) -> None:
        tea = ci.CustomItem(id="i-tea", slug="meadow_tea", display_name="Meadow Frost Tea")
        charm = ci.CustomItem(id="i-charm", slug="brass_charm", display_name="Brass Lantern Charm")
        cook_rec = ci.CustomRecipe(
            id="r-tea",
            item_id="i-tea",
            recipe_kind="cooking",
            display_name="Meadow Frost Tea",
            ingredients=(("815", 1),),
            unlock_mode="mail",
        )
        craft_rec = ci.CustomRecipe(
            id="r-charm",
            item_id="i-charm",
            recipe_kind="crafting",
            display_name="Brass Lantern Charm",
            ingredients=(("338", 2),),
            unlock_mode="mail",
        )

        # Cooking recipe: MUST preserve spaces, NEVER underscores!
        cook_letter = mq.MailLetter(
            id="m-cook",
            slug="tea_blend",
            title="Maren's Tea",
            body="Dear {Farmer},\n\nBrew this slowly.",
            background=1,
            text_color="white",
            attachment=mq.MailAttachment(kind="cooking_recipe", recipe_name="r-tea"),
        )
        cook_out = mq.compile_mail_entry(
            cook_letter,
            custom_items=(tea, charm),
            custom_recipes=(cook_rec, craft_rec),
        )
        self.assertEqual(
            cook_out,
            "[letterbg 1][textcolor white]Dear @,^^Brew this slowly.%item cookingRecipe Meadow Frost Tea %%[#]Maren's Tea",
        )
        self.assertNotIn("Meadow_Frost_Tea", cook_out)
        self.assertEqual(cook_out.count("%item"), 1)

        # Crafting recipe (custom): MUST be single-token underscore-joined!
        craft_letter = mq.MailLetter(
            id="m-craft",
            slug="charm_plan",
            title="Alder's Blueprint",
            body="Dear {Farmer},\n\nTry forging this.",
            background=0,
            text_color="black",
            attachment=mq.MailAttachment(kind="crafting_recipe", recipe_name="Brass Lantern Charm"),
        )
        craft_out = mq.compile_mail_entry(
            craft_letter,
            custom_items=(tea, charm),
            custom_recipes=(cook_rec, craft_rec),
        )
        self.assertEqual(
            craft_out,
            "Dear @,^^Try forging this.%item craftingRecipe Brass_Lantern_Charm %%[#]Alder's Blueprint",
        )
        self.assertNotIn("%item craftingRecipe Brass Lantern Charm", craft_out)

        # Crafting recipe (vanilla multi-word name passed directly): spaces -> underscores!
        vanilla_craft_letter = mq.MailLetter(
            id="m-van-craft",
            slug="sapling_note",
            title="Tea Sapling",
            body="Plant this near the fence.",
            attachment=mq.MailAttachment(kind="crafting_recipe", recipe_name="Tea Sapling"),
        )
        self.assertIn(
            "%item craftingRecipe Tea_Sapling %%",
            mq.compile_mail_entry(vanilla_craft_letter),
        )

    def test_all_mail_attachment_kinds_and_all_10_text_colors(self) -> None:
        tea = ci.CustomItem(id="i-tea", slug="meadow_tea", display_name="Meadow Frost Tea")
        quest = mq.StoryQuest(
            id="q-1",
            slug="warm_cup",
            quest_type="ItemDelivery",
            title="A Warm Cup",
            description="Bring tea.",
            objective="Deliver tea.",
            target_item_id="custom:meadow_tea",
            reaction_text="Wonderful!$h",
        )

        # Item attachment (custom item -> qualified (O){{ModId}}_meadow_tea)
        item_letter = mq.MailLetter(
            id="m-item",
            slug="gift_tea",
            title="A Small Gift",
            body="For chilly mornings.",
            attachment=mq.MailAttachment(kind="item", item_id="custom:meadow_tea", count=2),
        )
        self.assertEqual(
            mq.compile_mail_entry(item_letter, custom_items=(tea,)),
            "For chilly mornings.%item id (O){{ModId}}_meadow_tea 2 %%[#]A Small Gift",
        )

        # Money attachment (fixed and ranged)
        money_letter = mq.MailLetter(
            id="m-money",
            slug="stipend",
            title="Herbarium Stipend",
            body="Thanks for helping.",
            attachment=mq.MailAttachment(kind="money", money=500),
        )
        self.assertIn("%item money 500 %%", mq.compile_mail_entry(money_letter))

        # Quest attachment (standard button vs immediate)
        q_letter = mq.MailLetter(
            id="m-q",
            slug="ask_tea",
            title="Could You Stop By?",
            body="I ran out of mint.",
            attachment=mq.MailAttachment(kind="quest", quest_id="q-1", immediate_quest=False),
        )
        self.assertIn("%item quest {{ModId}}_quest_warm_cup %%", mq.compile_mail_entry(q_letter, quests=(quest,)))

        q_imm_letter = mq.MailLetter(
            id="m-q2",
            slug="ask_tea_now",
            title="Urgent Note",
            body="Come quickly!",
            attachment=mq.MailAttachment(kind="quest", quest_id="warm_cup", immediate_quest=True),
        )
        self.assertIn("%item quest {{ModId}}_quest_warm_cup true %%", mq.compile_mail_entry(q_imm_letter, quests=(quest,)))

        # Exact 10 valid 1.6 colors succeed; hex color fails
        self.assertEqual(len(mq.MAIL_TEXT_COLORS), 10)
        for color in mq.MAIL_TEXT_COLORS:
            letter = mq.MailLetter(id=f"c-{color}", slug=f"col_{color}", title="T", body="Hello", text_color=color)
            compiled = mq.compile_mail_entry(letter)
            if color == "black":
                self.assertNotIn("[textcolor", compiled)
            else:
                self.assertIn(f"[textcolor {color}]", compiled)

        bad_color = mq.MailLetter(id="c-hex", slug="bad_col", title="T", body="Hello", text_color="#ff00aa")
        with self.assertRaises(mq.MailQuestError):
            mq.compile_mail_entry(bad_color)

        bad_bg = mq.MailLetter(id="b-5", slug="bad_bg", title="T", body="Hello", background=5)
        with self.assertRaises(mq.MailQuestError):
            mq.compile_mail_entry(bad_bg)

        raw_item_body = mq.MailLetter(
            id="m-dup",
            slug="dup_item",
            title="Nope",
            body="Here %item money 100 %%",
            attachment=mq.MailAttachment(kind="money", money=50),
        )
        with self.assertRaises(mq.MailQuestError):
            mq.compile_mail_entry(raw_item_body)

    def test_quest_compilation_mandatory_field_9_and_fishing_rejection(self) -> None:
        tea = ci.CustomItem(id="i-tea", slug="meadow_tea", display_name="Meadow Frost Tea")
        followup = mq.StoryQuest(
            id="q-2",
            slug="visit_clara",
            quest_type="Location",
            title="Visit the Greenhouse",
            description="Clara left a notebook at the forest pond.",
            objective="Visit the Forest.",
            target_location="Forest",
            money_reward=0,
            can_be_cancelled=False,
        )
        delivery = mq.StoryQuest(
            id="q-1",
            slug="deliver_tea",
            quest_type="ItemDelivery",
            title="A Warm Cup",
            description="Bring Maren a cup of Meadow Frost Tea.",
            objective="Deliver Meadow Frost Tea to Maren.",
            target_npc="$npc",
            target_item_id="custom:meadow_tea",
            count=1,
            reaction_text="That smells heavenly, @!$h",
            money_reward=400,
            can_be_cancelled=True,
            next_quest_id="q-2",
        )

        # ItemDelivery -> EXACTLY 10 fields with mandatory field 9 reaction_text
        del_str = mq.compile_quest_entry(
            delivery,
            npc_internal_name="MeetCute.Maren_Maren",
            custom_items=(tea,),
            quests=(delivery, followup),
        )
        del_fields = del_str.split("/")
        self.assertEqual(len(del_fields), 10)
        self.assertEqual(del_fields[0], "ItemDelivery")
        self.assertEqual(del_fields[4], "MeetCute.Maren_Maren (O){{ModId}}_meadow_tea 1")
        self.assertEqual(del_fields[5], "{{ModId}}_quest_visit_clara")
        self.assertEqual(del_fields[6], "400")
        self.assertEqual(del_fields[7], "-1")
        self.assertEqual(del_fields[8], "true")
        self.assertEqual(del_fields[9], "That smells heavenly, @!$h")

        # Location -> EXACTLY 9 fields (no trailing reaction_text)
        loc_str = mq.compile_quest_entry(followup, npc_internal_name="MeetCute.Maren_Maren")
        loc_fields = loc_str.split("/")
        self.assertEqual(len(loc_fields), 9)
        self.assertEqual(loc_fields[4], "Forest")
        self.assertEqual(loc_fields[8], "false")

        # Missing reaction_text on ItemDelivery -> MUST fail!
        missing_reaction = mq.StoryQuest(
            id="q-bad-r",
            slug="no_react",
            quest_type="ItemDelivery",
            title="No React",
            description="Desc",
            objective="Obj",
            target_item_id="815",
            reaction_text="",
        )
        with self.assertRaises(mq.MailQuestError):
            mq.compile_quest_entry(missing_reaction, npc_internal_name="MeetCute.Maren_Maren")

        # Broken Fishing quest type -> MUST be rejected!
        fishing = mq.StoryQuest(
            id="q-fish",
            slug="catch_carp",
            quest_type="Fishing",
            title="Catch a Carp",
            description="Desc",
            objective="Obj",
        )
        with self.assertRaises(mq.MailQuestError):
            mq.compile_quest_entry(fishing, npc_internal_name="MeetCute.Maren_Maren")

        # Slash inside quest text field -> MUST be rejected!
        slash_quest = mq.StoryQuest(
            id="q-slash",
            slug="slash_title",
            quest_type="Basic",
            title="Spring / Summer Note",
            description="Desc",
            objective="Obj",
        )
        with self.assertRaises(mq.MailQuestError):
            mq.compile_quest_entry(slash_quest, npc_internal_name="MeetCute.Maren_Maren")

        # Monster quest converts spaces to underscores
        monster_q = mq.StoryQuest(
            id="q-mon",
            slug="slimes",
            quest_type="Monster",
            title="Clear the Path",
            description="Green Slimes blocked the trail.",
            objective="Defeat 5 Green Slimes.",
            target_monster="Green Slime",
            count=5,
            target_npc="null",
        )
        mon_fields = mq.compile_quest_entry(monster_q, npc_internal_name="MeetCute.Maren_Maren").split("/")
        self.assertEqual(len(mon_fields), 9)
        self.assertEqual(mon_fields[4], "Green_Slime 5 null false")

    def test_trigger_actions_id_keying_day_ending_vs_day_started_now_and_gsq(self) -> None:
        tea = ci.CustomItem(id="i-tea", slug="meadow_tea", display_name="Meadow Frost Tea")
        cook_rec = ci.CustomRecipe(
            id="r-tea",
            item_id="i-tea",
            recipe_kind="cooking",
            display_name="Meadow Frost Tea",
            ingredients=(("815", 1),),
            unlock_mode="mail",
        )
        events = [{"id": "ev-4h", "game_event_slug": "maren_rain_4h", "status": "ready"}]

        letter_tomorrow = mq.MailLetter(
            id="m-1",
            slug="hearts_tea",
            title="Maren's Tea",
            body="For you, {Farmer}.",
            attachment=mq.MailAttachment(kind="cooking_recipe", recipe_name="r-tea"),
            trigger=mq.MailTrigger(kind="hearts", hearts=3, send_same_day=False),
        )
        letter_same_day = mq.MailLetter(
            id="m-2",
            slug="after_rain",
            title="After the Rain",
            body="Thank you for listening yesterday.",
            trigger=mq.MailTrigger(kind="event", event_id="ev-4h", send_same_day=True),
        )
        letter_season = mq.MailLetter(
            id="m-3",
            slug="autumn_note",
            title="First Frost",
            body="Bundle up!",
            trigger=mq.MailTrigger(kind="season_day", season="fall", day=14, min_year=2, send_same_day=False),
        )
        letter_manual = mq.MailLetter(
            id="m-4",
            slug="event_sent",
            title="Event Mail",
            body="Sent directly by event command.",
            trigger=mq.MailTrigger(kind="manual"),
        )
        letter_disabled = mq.MailLetter(
            id="m-5",
            slug="draft_letter",
            title="Draft",
            body="Not ready yet.",
            enabled=False,
        )
        direct_quest = mq.StoryQuest(
            id="q-direct",
            slug="forest_walk",
            quest_type="Location",
            title="Meet by the River",
            description="Alder mentioned a scenic bend.",
            objective="Visit the Forest.",
            target_location="Forest",
            start_mode="trigger",
            trigger_hearts=4,
            enabled=True,
        )

        patches = mq.compile_mail_and_quest_patches(
            (letter_tomorrow, letter_same_day, letter_season, letter_manual, letter_disabled),
            (direct_quest,),
            "MeetCute.Maren_Maren",
            custom_items=(tea,),
            custom_recipes=(cook_rec,),
            events=events,
        )
        # Strict dependency order: Data/Quests -> Data/mail -> Data/TriggerActions
        self.assertEqual([p["Target"] for p in patches], ["Data/Quests", "Data/mail", "Data/TriggerActions"])

        # Disabled letter omitted from Data/mail
        mail_entries = patches[1]["Entries"]
        self.assertNotIn("{{ModId}}_mail_draft_letter", mail_entries)
        self.assertIn("{{ModId}}_mail_event_sent", mail_entries)

        # Data/TriggerActions: EVERY entry key MUST equal entry["Id"] verbatim!
        triggers = patches[2]["Entries"]
        for key, value in triggers.items():
            self.assertEqual(value["Id"], key)
            self.assertTrue(value["MarkActionApplied"])

        # Manual letter has NO TriggerAction
        self.assertNotIn("{{ModId}}_trigger_mail_event_sent", triggers)

        # Default send_same_day=False -> DayEnding + AddMail Current <key> (Tomorrow)
        t_hearts = triggers["{{ModId}}_trigger_mail_hearts_tea"]
        self.assertEqual(t_hearts["Trigger"], "DayEnding")
        self.assertEqual(t_hearts["Action"], "AddMail Current {{ModId}}_mail_hearts_tea")
        self.assertEqual(t_hearts["Condition"], "PLAYER_FRIENDSHIP_POINTS Current MeetCute.Maren_Maren 750")

        # send_same_day=True -> DayStarted + AddMail Current <key> Now
        t_ev = triggers["{{ModId}}_trigger_mail_after_rain"]
        self.assertEqual(t_ev["Trigger"], "DayStarted")
        self.assertEqual(t_ev["Action"], "AddMail Current {{ModId}}_mail_after_rain Now")
        self.assertEqual(t_ev["Condition"], "PLAYER_HAS_SEEN_EVENT Current {{ModId}}_maren_rain_4h")

        # Season/day + Year 2
        t_season = triggers["{{ModId}}_trigger_mail_autumn_note"]
        self.assertEqual(t_season["Trigger"], "DayEnding")
        self.assertEqual(t_season["Condition"], "SEASON Fall, DAY_OF_MONTH 14, YEAR 2")

        # Direct trigger quest -> DayStarted + AddQuest <quest_key>
        t_quest = triggers["{{ModId}}_trigger_quest_forest_walk"]
        self.assertEqual(t_quest["Trigger"], "DayStarted")
        self.assertEqual(t_quest["Action"], "AddQuest {{ModId}}_quest_forest_walk")
        self.assertEqual(t_quest["Condition"], "PLAYER_FRIENDSHIP_POINTS Current MeetCute.Maren_Maren 1000")

    def test_validate_mail_and_quests_reports_all_1615_violations(self) -> None:
        tea = ci.CustomItem(id="i-tea", slug="meadow_tea", display_name="Meadow Frost Tea")
        cook_rec = ci.CustomRecipe(
            id="r-tea",
            item_id="i-tea",
            recipe_kind="cooking",
            display_name="Meadow Frost Tea",
            ingredients=(("815", 1),),
            unlock_mode="hearts",
            unlock_hearts=3,
        )
        bad_quest = mq.StoryQuest(
            id="q-bad",
            slug="bad_q",
            quest_type="Fishing",
            title="Bad / Title",
            description="Desc",
            objective="Obj",
            next_quest_id="missing_next",
        )
        no_react_quest = mq.StoryQuest(
            id="q-noreact",
            slug="noreact_q",
            quest_type="ItemDelivery",
            title="Bring Tea",
            description="Desc",
            objective="Obj",
            target_item_id="custom:nonexistent",
            reaction_text="",
        )
        bad_letter = mq.MailLetter(
            id="m-bad",
            slug="bad_mail",
            title="Bad Mail",
            body="Hello %item money 10 %% [#]Title [letterbg 2]",
            background=9,
            text_color="magenta",
            attachment=mq.MailAttachment(kind="crafting_recipe", recipe_name="r-tea"),
            trigger=mq.MailTrigger(kind="event", event_id="missing_event"),
        )
        issues = mq.validate_mail_and_quests(
            (bad_letter,),
            (bad_quest, no_react_quest),
            custom_items=(tea,),
            custom_recipes=(cook_rec,),
            events=({"id": "ev-real", "status": "ready"},),
        )
        by_field = [(i["field"], i["level"], i["message"]) for i in issues]
        fields_map = {f: lvl for f, lvl, _ in by_field}
        self.assertEqual(fields_map["quests.0.quest_type"], "error")
        self.assertEqual(fields_map["quests.0.title"], "error")
        self.assertEqual(fields_map["quests.0.next_quest_id"], "error")
        self.assertEqual(fields_map["quests.1.reaction_text"], "error")
        self.assertEqual(fields_map["quests.1.target_item_id"], "error")
        self.assertEqual(fields_map["mail.0.background"], "error")
        self.assertEqual(fields_map["mail.0.text_color"], "error")
        self.assertEqual(fields_map["mail.0.body"], "error")
        self.assertEqual(fields_map["mail.0.attachment.recipe_name"], "warning")  # plus error for kind mismatch!
        self.assertTrue(
            any(f == "mail.0.attachment.recipe_name" and lvl == "error" for f, lvl, _ in by_field),
            "Mismatched crafting_recipe attachment referencing a cooking recipe must be an error",
        )
        self.assertEqual(fields_map["mail.0.trigger.event_id"], "error")

    def test_frozen_dataclasses_and_all_10_valid_quest_types(self) -> None:
        tea = ci.CustomItem(id="i-tea", slug="meadow_tea", display_name="Meadow Frost Tea")
        buff = ci.CustomItemBuffs(duration=180, attributes=(("Speed", 1.0),))
        recipe = ci.CustomRecipe(id="r1", item_id="i-tea", ingredients=(("815", 1),))
        letter = mq.MailLetter(id="m1", slug="note", title="Hi", body="Hello")
        quest = mq.StoryQuest(
            id="q1",
            slug="basic_q",
            quest_type="Basic",
            title="Stargazing",
            description="Meet Alder.",
            objective="Meet Alder at night.",
        )
        with self.assertRaises(FrozenInstanceError):
            tea.price = 999  # type: ignore[misc]
        with self.assertRaises(FrozenInstanceError):
            buff.duration = 999  # type: ignore[misc]
        with self.assertRaises(FrozenInstanceError):
            recipe.yield_count = 9  # type: ignore[misc]
        with self.assertRaises(FrozenInstanceError):
            letter.title = "Mutated"  # type: ignore[misc]
        with self.assertRaises(FrozenInstanceError):
            quest.title = "Mutated"  # type: ignore[misc]

        self.assertEqual(ci.parse_buff_attribute_token("Speed:1.5"), ("Speed", 1.5))
        with self.assertRaises(ci.CustomItemError):
            ci.parse_buff_attribute_token("BogusStat:2")

        # Exercise every remaining runtime-supported 1.6.15 quest type
        cases = (
            (mq.StoryQuest(id="qb", slug="q_basic", quest_type="Basic", title="T", description="D", objective="O"), 9, "null"),
            (mq.StoryQuest(id="qs", slug="q_social", quest_type="Social", title="T", description="D", objective="O"), 9, "null"),
            (
                mq.StoryQuest(
                    id="qh",
                    slug="q_harv",
                    quest_type="ItemHarvest",
                    title="T",
                    description="D",
                    objective="O",
                    target_item_id="-5",
                    count=3,
                ),
                9,
                "-5 3",
            ),
            (
                mq.StoryQuest(
                    id="qc",
                    slug="q_craft",
                    quest_type="Crafting",
                    title="T",
                    description="D",
                    objective="O",
                    target_item_id="custom:meadow_tea",
                ),
                9,
                "(O){{ModId}}_meadow_tea",
            ),
            (
                mq.StoryQuest(
                    id="qbl",
                    slug="q_build",
                    quest_type="Building",
                    title="T",
                    description="D",
                    objective="O",
                    target_building="Coop",
                ),
                9,
                "Coop",
            ),
            (
                mq.StoryQuest(
                    id="ql",
                    slug="q_lost",
                    quest_type="LostItem",
                    title="T",
                    description="D",
                    objective="O",
                    target_npc="$npc",
                    target_item_id="custom:meadow_tea",
                    target_location="Forest",
                    target_x=42,
                    target_y=19,
                    reaction_text="You found it!$h",
                ),
                10,
                "MeetCute.Clara_Clara (O){{ModId}}_meadow_tea Forest 42 19",
            ),
            (
                mq.StoryQuest(
                    id="qsl",
                    slug="q_seclost",
                    quest_type="SecretLostItem",
                    title="T",
                    description="D",
                    objective="O",
                    target_npc="$npc",
                    target_item_id="788",
                    friendship_reward=150,
                    reaction_text="Keep this between us.$l",
                ),
                10,
                "MeetCute.Clara_Clara (O)788 150",
            ),
        )
        for q_obj, expected_len, expected_target in cases:
            compiled = mq.compile_quest_entry(
                q_obj,
                npc_internal_name="MeetCute.Clara_Clara",
                custom_items=(tea,),
            )
            parts = compiled.split("/")
            self.assertEqual(len(parts), expected_len, msg=f"{q_obj.quest_type}: {compiled}")
            self.assertEqual(parts[4], expected_target)

    def test_atlas_empty_project_root_none_and_validation_on_disk(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            placeholder_only = (ci.CustomItem(id="p1", slug="wip", display_name="WIP", placeholder=True),)
            self.assertEqual(ci.build_objects_atlas_png(placeholder_only, root), (b"", {}))
            self.assertEqual(ci.compile_custom_items_patches(placeholder_only, (), "MeetCute.Maren_Maren", root), ([], {}))

            _write_png(root / "custom_items" / "tea.png", (16, 16), (30, 150, 110, 255))
            ready_item = ci.CustomItem(
                id="i1",
                slug="tea",
                display_name="Meadow Tea",
                sprite_ref="custom_items/tea.png",
            )
            self.assertEqual(ci.validate_custom_items_and_recipes((ready_item,), (), project_root=root), [])

            # project_root=None compiles Load + EditData patches cleanly with sequential SpriteIndex and no extra bytes
            patches, extra = ci.compile_custom_items_patches((ready_item,), (), "MeetCute.Maren_Maren", project_root=None)
            self.assertEqual(extra, {})
            self.assertEqual([p["Target"] for p in patches], ["Mods/{{ModId}}/Objects", "Data/Objects"])
            self.assertEqual(patches[1]["Entries"]["{{ModId}}_tea"]["SpriteIndex"], 0)

    def test_mail_extras_custom_bg_topic_relationship_and_event_hash(self) -> None:
        self.assertEqual(mq.mail_key_for("welcome"), "{{ModId}}_mail_welcome")
        self.assertEqual(mq.quest_key_for("errand", mod_id_token="MeetCute.Alder"), "MeetCute.Alder_quest_errand")

        # Backward-compat parse aliases (`event_id` -> `event`, `recipe_id` -> `recipe_name`, `hearts` -> `trigger`)
        parsed_l = mq.parse_mail_letters([{
            "id": "m-compat",
            "slug": "compat_mail",
            "title": "Compat",
            "body": "Hello {Farmer}",
            "custom_background_texture": "Mods/{{ModId}}/MailBg",
            "background": 2,
            "attachment": {"kind": "conversation_topic", "topic_id": "maren_tea_talk", "topic_days": 5},
            "trigger": {"kind": "event_id", "event_id": "ev-no-slug", "relationship": "married"},
        }])[0]
        self.assertEqual(parsed_l.trigger.kind, "event")
        self.assertIn(
            "[letterbg Mods/{{ModId}}/MailBg 2]Hello @%item conversationTopic maren_tea_talk 5 %%[#]Compat",
            mq.compile_mail_entry(parsed_l),
        )

        character = {"id": "char-maren-1", "internal_name": "Maren"}
        patches = mq.compile_mail_and_quest_patches(
            (parsed_l,),
            (),
            "MeetCute.Maren_Maren",
            events=({"id": "ev-no-slug", "status": "ready"},),
            character=character,
        )
        trig = patches[1]["Entries"]["{{ModId}}_trigger_mail_compat_mail"]
        self.assertIn("PLAYER_HAS_SEEN_EVENT Current {{ModId}}_story_", trig["Condition"])
        self.assertIn("PLAYER_NPC_RELATIONSHIP Current MeetCute.Maren_Maren Married", trig["Condition"])

        parsed_q = mq.parse_story_quests([{
            "id": "q-compat",
            "slug": "compat_q",
            "quest_type": "Basic",
            "title": "Walk",
            "description": "Walk with Clara.",
            "objective": "Walk.",
            "start_mode": "hearts",
            "start_hearts": 5,
        }])[0]
        self.assertEqual(parsed_q.start_mode, "trigger")
        self.assertEqual(parsed_q.trigger_hearts, 5)


if __name__ == "__main__":
    unittest.main()
