"""Where characters live by default, and their welcome-screen summaries."""
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from meetcute_core.interiors import new_interior
from meetcute_core.library import (
    character_folder, clear_card_cache, default_library_root, edited_ago, folder_name, internal_name_for,
    library_projects, library_roots, new_project_path, project_card, remember_recent, workspace_projects_root,
)
from meetcute_core.projects import load_project, new_project, save_project
from meetcute_core.world import asset_path as world_asset_path, new_location, new_world, normalize_world, world_asset_references


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.card_cache = self.root / "cache" / "welcome_cards.json"
        self.enterContext(patch.dict(os.environ, {"MEETCUTE_CARD_CACHE": str(self.card_cache)}))
        clear_card_cache()

    def test_default_root_is_documents_unless_overridden(self):
        with patch.dict(os.environ, {"MEETCUTE_LIBRARY": str(self.root)}):
            self.assertEqual(default_library_root(), self.root)
        with patch.dict(os.environ, {}, clear=True), \
             patch("meetcute_core.library.Path.home", return_value=Path("/home/me")):
            self.assertEqual(default_library_root(), Path("/home/me/Documents/MEETC#TE"))

    def test_existing_library_is_visible_before_and_after_creating_a_new_one(self):
        legacy = self.root / "Documents" / "Pixelheart"
        current = legacy.with_name("MEETC#TE")
        legacy.mkdir(parents=True)
        with patch.dict(os.environ, {}, clear=True), patch("meetcute_core.library.Path.home", return_value=self.root):
            self.assertEqual(default_library_root(), legacy)
            current.mkdir()
            self.assertEqual(library_roots(), (current, legacy))
            with patch.dict(os.environ, {"PIXELHEART_LIBRARY": str(self.root)}):
                self.assertEqual(library_roots(), (self.root,))

    def test_workspace_projects_are_beside_meetcute_unless_overridden(self):
        with patch.dict(os.environ, {"MEETCUTE_PROJECTS": str(self.root)}):
            self.assertEqual(workspace_projects_root(), self.root)
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(workspace_projects_root(), Path(__file__).resolve().parents[1] / "projects")

    def test_unsafe_and_duplicate_names_get_safe_unique_folders(self):
        self.assertEqual(folder_name('Mira/"The Brave"?'), "MiraThe Brave")
        self.assertEqual(folder_name("   ...  "), "New character")
        self.assertEqual(folder_name("Rosé ✿"), "Rosé ✿")
        first = new_project_path(self.root, "Mira")
        self.assertEqual(first, self.root / "Mira" / "character.json")
        first.parent.mkdir()
        self.assertEqual(new_project_path(self.root, "Mira"), self.root / "Mira 2" / "character.json")

    def test_internal_name_from_unusual_names(self):
        self.assertEqual(internal_name_for("Mira Rose"), "MiraRose")
        self.assertEqual(internal_name_for("7 Stars"), "NPC7Stars")
        self.assertEqual(internal_name_for("✿✿"), "NPC")

    def test_recent_list_is_deduplicated_and_capped(self):
        a = str(self.root / "a" / "character.json")
        b = str(self.root / "b" / "character.json")
        rows = remember_recent([a, b], b, limit=2)
        self.assertEqual(rows, [b, a])
        self.assertEqual(len(remember_recent([f"/{n}" for n in range(20)], "/new")), 12)

    def test_library_projects_and_cards(self):
        document = new_project()
        document["character"]["name"] = "Mira"
        path = save_project(document, self.root / "Mira" / "character.json")
        (self.root / "Empty").mkdir()
        self.assertEqual(library_projects(self.root), [path])
        self.assertEqual(library_projects(self.root / "missing"), [])
        card = project_card(path)
        self.assertEqual((card["name"], card["completed_steps"], card["total"], card["error"]), ("Mira", 1, 9, None))
        (self.root / "Broken").mkdir()
        (self.root / "Broken/character.json").write_text("{nope")
        self.assertIsNotNone(project_card(self.root / "Broken/character.json")["error"])
        self.assertIsNotNone(project_card(self.root / "Gone/character.json")["error"])

    def test_only_a_characters_own_library_folder_can_be_trashed(self):
        library, projects = self.root / "MEETC#TE", self.root / "projects"
        own = save_project(new_project(), library / "Mira" / "character.json")
        old = save_project(new_project(), projects / "iris" / "character.json")
        loose = save_project(new_project(), library / "character.json")
        elsewhere = save_project(new_project(), self.root / "elsewhere" / "Theo" / "character.json")
        renamed = own.parent / "backup.json"
        renamed.write_text(own.read_text())
        try:
            (library / "Linked").symlink_to(own.parent, target_is_directory=True)
            linked = True
        except OSError:
            linked = False
        with patch.dict(os.environ, {"MEETCUTE_LIBRARY": str(library), "MEETCUTE_PROJECTS": str(projects)}):
            self.assertEqual(character_folder(own), own.parent)
            self.assertEqual(character_folder(str(old)), old.parent)
            self.assertIsNone(character_folder(loose))
            self.assertIsNone(character_folder(elsewhere))
            self.assertIsNone(character_folder(renamed))
            if linked:
                self.assertIsNone(character_folder(library / "Linked" / "character.json"))
            self.assertIsNone(character_folder(library / "Gone" / "character.json"))

    def test_edited_ago_reads_naturally(self):
        now = datetime(2026, 9, 29, 12, tzinfo=timezone.utc)
        self.assertEqual(edited_ago((now - timedelta(seconds=20)).timestamp(), now), "Edited just now")
        self.assertEqual(edited_ago((now - timedelta(minutes=5)).timestamp(), now), "Edited 5 minutes ago")
        self.assertEqual(edited_ago((now - timedelta(hours=1)).timestamp(), now), "Edited 1 hour ago")
        self.assertEqual(edited_ago((now - timedelta(days=1, hours=1)).timestamp(), now), "Edited yesterday")
        self.assertEqual(edited_ago((now - timedelta(days=3)).timestamp(), now), "Edited 3 days ago")
        self.assertEqual(edited_ago((now - timedelta(days=40)).timestamp(), now), "Edited Aug 20")

    def test_project_card_cache_hits_in_memory_and_from_disk_with_fresh_copies(self):
        proj = self.root / "Maren"
        proj.mkdir()
        portrait = proj / "portrait.png"
        sprite = proj / "sprite.png"
        Image.new("RGBA", (128, 192), (180, 110, 120, 255)).save(portrait)
        Image.new("RGBA", (64, 416), (110, 180, 120, 255)).save(sprite)
        doc = new_project()
        doc["character"]["name"] = "Maren"
        doc["character"]["tagline"] = "Bakes warm rye loaves at dawn."
        doc["artwork"] = {"portrait": "portrait.png", "sprite": "sprite.png"}
        path = save_project(doc, proj / "character.json")

        first = project_card(path)
        self.assertEqual((first["name"], first["error"], first["portrait"]), ("Maren", None, portrait))
        self.assertTrue(self.card_cache.is_file())

        # In-memory cache hit must skip load_project and return an isolated fresh dict copy
        first["name"] = "Mutated"
        with patch("meetcute_core.projects.load_project", side_effect=AssertionError("expected memory cache hit")):
            second = project_card(path)
        self.assertEqual(second["name"], "Maren")
        self.assertEqual(second["portrait"], portrait)
        self.assertIsNot(first, second)

        # Persistent disk cache hit after clearing memory cache must also skip load_project
        clear_card_cache()
        with patch("meetcute_core.projects.load_project", side_effect=AssertionError("expected disk cache hit")):
            third = project_card(path)
        self.assertEqual(third, second)
        self.assertIsNot(third, second)

    def test_project_card_cache_invalidates_on_json_edit_and_artwork_edit(self):
        proj = self.root / "Alder"
        proj.mkdir()
        portrait = proj / "portrait.png"
        sprite = proj / "sprite.png"
        winter_sprite = proj / "winter.png"
        # Invalid portrait dimensions initially (50x50)
        Image.new("RGBA", (50, 50), (180, 110, 120, 255)).save(portrait)
        Image.new("RGBA", (64, 416), (110, 180, 120, 255)).save(sprite)
        Image.new("RGBA", (64, 416), (100, 150, 220, 255)).save(winter_sprite)

        doc = new_project()
        doc["character"]["name"] = "Alder"
        doc["artwork"] = {
            "portrait": "portrait.png",
            "sprite": "sprite.png",
            "variants": {"winter": {"sprite": "winter.png"}},
        }
        path = save_project(doc, proj / "character.json")

        initial = project_card(path)
        self.assertEqual(initial["name"], "Alder")

        # Editing portrait PNG in-place to valid 128x192 invalidates cached card immediately
        Image.new("RGBA", (128, 192), (180, 110, 120, 255)).save(portrait)
        after_portrait_fix = project_card(path)
        self.assertEqual(after_portrait_fix["completed_steps"], initial["completed_steps"] + 1)

        # Breaking a variant sprite PNG invalidates cached card immediately
        Image.new("RGBA", (64, 128), (100, 150, 220, 255)).save(winter_sprite)
        after_variant_break = project_card(path)
        self.assertEqual(after_variant_break["completed_steps"], initial["completed_steps"])

        # Editing character.json invalidates cached card immediately
        doc["character"]["name"] = "Alder Vale"
        doc["character"]["tagline"] = "Tends the pine nursery."
        save_project(doc, path)
        after_json_edit = project_card(path)
        self.assertEqual(after_json_edit["name"], "Alder Vale")
        self.assertEqual(after_json_edit["tagline"], "Tends the pine nursery.")

    def test_project_card_cache_recovers_from_corrupt_json_and_unwritable_cache(self):
        broken_dir = self.root / "Mira"
        broken_dir.mkdir()
        path = broken_dir / "character.json"
        path.write_text("{corrupt", encoding="utf-8")

        failed = project_card(path)
        self.assertIsNotNone(failed["error"])
        # Unchanged corrupt file hits cache without re-invoking load_project
        with patch("meetcute_core.projects.load_project", side_effect=AssertionError("expected cached error hit")):
            failed_again = project_card(path)
        self.assertEqual(failed_again["error"], failed["error"])

        # Fixing the JSON immediately invalidates the cached error
        doc = new_project()
        doc["character"]["name"] = "Mira"
        save_project(doc, path)
        fixed = project_card(path)
        self.assertIsNone(fixed["error"])
        self.assertEqual(fixed["name"], "Mira")

        # Corrupt cache file on disk and unwritable cache path never raise
        self.card_cache.write_text("{broken cache json", encoding="utf-8")
        clear_card_cache()
        self.assertEqual(project_card(path)["name"], "Mira")

        blocker = self.root / "not-a-dir"
        blocker.write_text("file", encoding="utf-8")
        with patch.dict(os.environ, {"MEETCUTE_CARD_CACHE": str(blocker / "sub" / "cards.json")}):
            clear_card_cache()
            card = project_card(path)
        self.assertEqual(card["name"], "Mira")
        self.assertIsNone(card["error"])

    def test_load_project_normalizes_world_once_and_deduplicates_asset_checks(self):
        proj = self.root / "MarenHome"
        atlas_rel = "world_assets/furniture/atlas.png"
        (proj / "world_assets" / "furniture").mkdir(parents=True)
        Image.new("RGBA", (64, 64), (100, 120, 140, 255)).save(proj / atlas_rel)

        doc = new_project()
        doc["character"]["name"] = "Maren"
        world = new_world()
        loc = new_location()
        loc.update(name="Cottage", internal_name="Cottage", map=None)
        interior = new_interior("residence")
        interior["catalog"] = [
            {
                "id": f"(F){idx}",
                "name": f"Seat {idx}",
                "kind": "chair",
                "footprint": [1, 1],
                "sprite_size": [1, 2],
                "rotations": 1,
                "texture": "TileSheets/furniture",
                "preview_asset": atlas_rel,
                "front_asset": atlas_rel,
            }
            for idx in range(50)
        ]
        loc["interior"] = interior
        world["locations"].append(loc)
        doc["world"] = world
        path = save_project(doc, proj / "character.json")

        # Direct normalized=True skips normalize_world
        normalized_world = normalize_world(world)
        with patch("meetcute_core.world.normalize_world", side_effect=AssertionError("must skip normalize_world")):
            refs = list(world_asset_references(normalized_world, normalized=True))
        self.assertEqual(len(refs), 100)

        # load_project runs normalize_world once and resolves the shared atlas once instead of 100 times
        with patch("meetcute_core.projects.normalize_world", wraps=normalize_world) as norm_spy, \
             patch("meetcute_core.world.normalize_world", wraps=normalize_world) as world_norm_spy, \
             patch("meetcute_core.projects.world_asset_path", wraps=world_asset_path) as path_spy:
            loaded = load_project(path)
        self.assertEqual(loaded["character"]["name"], "Maren")
        self.assertEqual(norm_spy.call_count, 1)
        self.assertEqual(world_norm_spy.call_count, 0)
        self.assertEqual(path_spy.call_count, 1)


if __name__ == "__main__":
    unittest.main()
