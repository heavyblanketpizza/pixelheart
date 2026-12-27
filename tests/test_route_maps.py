"""The place a routine stop is at, as a picture with its tile size."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from meetcute_core.game_scene_assets import clear_game_cache, discover_game_root, load_game_map
from meetcute_core.interiors import ensure_doorway, new_interior
from meetcute_core.projects import new_project
from meetcute_core.route_maps import ROUTE_MAP_ASSET_ALIASES, load_route_map
from meetcute_core.world import new_location, new_world
from meetcute_core.xnb_preview import XnbError
from tests.test_game_scene_assets import map_xnb, texture

LIVE_STARDEW = discover_game_root()


class RouteMapTests(unittest.TestCase):
    def setUp(self):
        clear_game_cache()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.project_file = self.root / "character.json"
        self.document = new_project()
        self.document["world"] = new_world()

    def _write_game_asset(self, game_dir: Path, relative: str, payload: bytes) -> Path:
        path = game_dir / "Contents/Resources/Content" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        return path

    def place(self, **fields):
        record = new_location()
        record.update(name="Bookshop", internal_name="Bookshop", **fields)
        self.document["world"]["locations"].append(record)
        return record

    def test_a_supplied_project_map(self):
        (self.root / "maps").mkdir()
        Image.new("RGBA", (64, 48), (90, 140, 90, 255)).save(self.root / "maps" / "bookshop.png")
        self.place(map="maps/bookshop.png")
        result = load_route_map(self.document, self.project_file, "Bookshop")
        self.assertEqual(result["map_size"], (4, 3))
        self.assertEqual(result["image"].size, (64, 48))
        self.assertEqual(result["label"], "Bookshop")
        self.assertEqual(result["note"], "Your supplied map")

    def test_a_designed_home_room_is_drawn(self):
        design = ensure_doorway(new_interior("residence"))
        self.place(map=None, interior=design)
        result = load_route_map(self.document, self.project_file, "Bookshop")
        self.assertEqual(result["map_size"], (design["width"], design["height"]))
        self.assertEqual(result["image"].size, (design["width"] * 16, design["height"] * 16))
        self.assertEqual(result["note"], "Your Home design")

    def test_a_game_map(self):
        game = {"image": Image.new("RGBA", (32, 32)), "foreground": Image.new("RGBA", (32, 32)),
                "map_size": (2, 2), "path": self.root / "Town.xnb", "cache_key": (), "source": "Stardew Valley game map"}
        with patch("meetcute_core.scene_preview.load_game_map", return_value=game) as loader:
            result = load_route_map(self.document, self.project_file, "Town", game_root=self.root)
        loader.assert_called_once()
        self.assertEqual(result["map_size"], (2, 2))
        self.assertIsNotNone(result["foreground"])
        self.assertEqual(result["note"], "Stardew Valley game map")

    def test_missing_maps_say_why(self):
        result = load_route_map(self.document, self.project_file, "Town")
        self.assertIsNone(result["image"])
        self.assertIn("Connect your game", result["note"])
        self.place(map=None)
        result = load_route_map(self.document, self.project_file, "Bookshop")
        self.assertIsNone(result["image"])
        self.assertEqual(result["note"], "This place has no map to show yet.")
        with patch("meetcute_core.scene_preview.load_game_map", side_effect=ValueError("Game asset Maps/Nowhere is unavailable.")):
            result = load_route_map(self.document, self.project_file, "Nowhere", game_root=self.root)
        self.assertIn("isn't in your game", result["note"])
        self.assertEqual(load_route_map(self.document, self.project_file, "")["note"], "Choose a place for this stop.")

    def test_mines_subfolder_tilesheet_and_content_fallback_render_safely(self):
        game = self.root / "game"
        self._write_game_asset(game, "Maps/Town.xnb", map_xnb(image="spring_tiles"))
        self._write_game_asset(game, "Maps/spring_tiles.xnb", texture(color=(30, 120, 40, 255)))
        # Vanilla Stardew cave layout: Maps/Island_FarmCave.xnb references Mines\mine -> Content/Maps/Mines/mine.xnb
        self._write_game_asset(game, "Maps/Island_FarmCave.xnb", map_xnb(image=r"Mines\mine"))
        self._write_game_asset(game, "Maps/Mines/mine.xnb", texture(color=(90, 75, 110, 255)))
        # Content-root relative tilesheet fallback: TileSheets/furniture -> Content/TileSheets/furniture.xnb
        self._write_game_asset(game, "Maps/FurnTest.xnb", map_xnb(image="TileSheets/furniture.png"))
        self._write_game_asset(game, "TileSheets/furniture.xnb", texture(color=(180, 140, 60, 255)))

        cave = load_route_map(self.document, self.project_file, "IslandFarmCave", game_root=game)
        self.assertIsNotNone(cave["image"])
        self.assertEqual(cave["map_size"], (2, 1))
        self.assertEqual(cave["image"].getpixel((0, 0)), (90, 75, 110, 255))
        self.assertEqual(len(cave["collision_grid"]), 2)

        furn = load_game_map(game, "FurnTest")
        self.assertEqual(furn["image"].getpixel((0, 0)), (180, 140, 60, 255))

    def test_traversal_and_absolute_tilesheet_paths_are_rejected(self):
        game = self.root / "game"
        self._write_game_asset(game, "Maps/Town.xnb", map_xnb(image="spring_tiles"))
        self._write_game_asset(game, "Maps/spring_tiles.xnb", texture())
        for bad_sheet in ("../secret", r"..\secret", "/etc/passwd", "Maps/../../secret", "Mines//mine", "Mines/./mine"):
            with self.subTest(bad_sheet=bad_sheet):
                clear_game_cache()
                self._write_game_asset(game, "Maps/BadMap.xnb", map_xnb(image=bad_sheet))
                with self.assertRaises(XnbError):
                    load_game_map(game, "BadMap")

    @unittest.skipUnless(LIVE_STARDEW is not None, "Installed Stardew Valley 1.6.15 Content not present")
    def test_live_stardew_aliases_and_cave_maps_render_with_collision_grids(self):
        locations = [
            *ROUTE_MAP_ASSET_ALIASES.keys(),
            "FarmCave",
            "Mine",
            "SkullCave",
            "SkullCaveAltar",
            "WitchWarpCave",
            "Caldera",
            "IslandSouthEastCave",
            "IslandSouthEastCave_pirates",
        ]
        for loc in locations:
            with self.subTest(location=loc):
                result = load_route_map(self.document, self.project_file, loc, game_root=LIVE_STARDEW)
                self.assertIsNotNone(result["image"], f"{loc} returned no image ({result['note']})")
                self.assertIsNotNone(result["image"].getbbox(), f"{loc} rendered blank")
                self.assertIsNotNone(result["map_size"])
                width, height = result["map_size"]
                self.assertIsNotNone(result["collision_grid"])
                self.assertEqual(len(result["collision_grid"]), width * height)


if __name__ == "__main__":
    unittest.main()
