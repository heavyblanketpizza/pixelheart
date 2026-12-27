"""Tests for 4-tier pure-Python map geometry & walkability (meetcute_core/map_geometry.py)."""
from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
import unittest

from meetcute_core.event_assets import CutsceneMap, EventAssetPack, serialize_event_assets
from meetcute_core.interiors import new_interior
from meetcute_core.locations import VANILLA_LOCATIONS
from meetcute_core.map_geometry import (
    FESTIVAL_MAP_REFERENCES,
    MapGeometryError,
    VANILLA_MAP_REFERENCES,
    check_path,
    check_tile,
    clear_geometry_cache,
    render_ascii_slice,
    resolve_map_geometry,
    validate_coordinates,
)
from meetcute_core.projects import new_project, save_project
from meetcute_core.story import ActorPlacement, InitialPropPlacement


LIVE_STARDEW = Path("/Volumes/Just for Fun/SteamLibrary/steamapps/common/Stardew Valley/Contents")


def _sample_tmx() -> str:
    """10x8 orthogonal TMX with water row y=6, passable bridge at (4,6), solid building wall at (2,2), and warp."""
    # GID 1: plain ground, GID 2: water tile, GID 3: solid wall, GID 4: passable bridge
    back = [[1] * 10 for _ in range(8)]
    for x in range(10):
        back[6][x] = 2  # water row
        back[7][x] = 2
    bldg = [[0] * 10 for _ in range(8)]
    bldg[2][2] = 3  # solid obstacle
    bldg[2][3] = 3  # solid obstacle
    bldg[6][4] = 4  # passable bridge over water!

    def csv_rows(mat):
        return ",\n".join(",".join(str(v) for v in row) for row in mat)

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<map version="1.10" orientation="orthogonal" renderorder="right-down" width="10" height="8" tilewidth="16" tileheight="16" infinite="0">
 <properties>
  <property name="Outdoors" value="T"/>
  <property name="Warp" value="5 0 Town 10 10"/>
 </properties>
 <tileset firstgid="1" name="test" tilewidth="16" tileheight="16" tilecount="4" columns="4">
  <image source="missing_but_unneeded.png" width="64" height="16"/>
  <tile id="1"><properties><property name="Water" value="T"/></properties></tile>
  <tile id="3"><properties><property name="Passable" value="T"/></properties></tile>
 </tileset>
 <layer id="1" name="Back" width="10" height="8">
  <data encoding="csv">
{csv_rows(back)}
  </data>
 </layer>
 <layer id="2" name="Buildings" width="10" height="8">
  <data encoding="csv">
{csv_rows(bldg)}
  </data>
 </layer>
</map>
"""


class PurePythonAndTier4OfflineTests(unittest.TestCase):
    def test_map_geometry_is_pure_python_without_qt(self):
        import meetcute_core.map_geometry as mod
        self.assertNotIn("PySide6", mod.__dict__)
        # Ensure module itself did not import Qt
        src = Path(mod.__file__).read_text(encoding="utf-8")
        self.assertNotIn("PySide6", src)
        self.assertNotIn("QtWidgets", src)
        self.assertNotIn("QtGui", src)

    def test_all_73_vanilla_locations_resolve_offline_with_walkable_defaults(self):
        self.assertEqual(len(VANILLA_LOCATIONS), 73)
        self.assertEqual(len(VANILLA_MAP_REFERENCES), 73)
        for loc in VANILLA_LOCATIONS:
            geom = resolve_map_geometry(loc.id)
            self.assertEqual(geom.source_tier, 4)
            self.assertEqual(geom.source, "Offline reference")
            self.assertGreater(geom.width, 0)
            self.assertGreater(geom.height, 0)
            dx, dy = geom.default_tile
            self.assertTrue(geom.in_bounds(dx, dy), f"{loc.id}: default_tile {(dx, dy)} out of bounds")
            self.assertEqual(geom.tile_status(dx, dy), "walkable", f"{loc.id}: default_tile {(dx, dy)} not walkable")

        # Previously missing 27 locations now have accurate dimensions & defaults instead of (8, 8)
        for loc_id, expected_size in (
            ("AbandonedJojaMart", (18, 17)),
            ("BoatTunnel", (16, 14)),
            ("Caldera", (48, 48)),
            ("Club", (34, 14)),
            ("CaptainRoom", (6, 8)),
            ("LeoTreeHouse", (7, 9)),
            ("Summit", (20, 30)),
            ("WitchHut", (15, 16)),
            ("WizardHouseBasement", (20, 8)),
        ):
            geom = resolve_map_geometry(loc_id)
            self.assertEqual((geom.width, geom.height), expected_size)

    def test_major_locations_include_named_landmarks_and_out_of_bounds_checks(self):
        beach = resolve_map_geometry("Beach")
        self.assertTrue(beach.is_outdoors)
        self.assertGreaterEqual(len(beach.landmarks), 4)
        for lm in beach.landmarks:
            self.assertEqual(beach.tile_status(lm.x, lm.y), "walkable")
        oob = check_tile(beach, 999, 999)
        self.assertEqual(oob.status, "out_of_bounds")
        self.assertFalse(oob.walkable)

        with self.assertRaises(MapGeometryError):
            resolve_map_geometry("NonexistentMoonMap")

    def test_all_18_festival_maps_and_aliases_resolve_offline_with_walkable_defaults(self):
        expected_festivals = (
            ("Town-EggFestival", (130, 110)),
            ("Town-EggFestival2", (130, 110)),
            ("Forest-FlowerFestival", (100, 50)),
            ("Forest-FlowerFestival2", (100, 50)),
            ("Beach-Luau", (104, 50)),
            ("Beach-Luau2", (104, 50)),
            ("Beach-Jellies", (104, 50)),
            ("Beach-Jellies2", (104, 50)),
            ("Town-Fair", (130, 110)),
            ("Town-Fair2", (130, 110)),
            ("Town-Halloween", (130, 110)),
            ("Town-Halloween2", (130, 110)),
            ("Forest-IceFestival", (120, 120)),
            ("Forest-IceFestival2", (120, 120)),
            ("Town-Christmas", (130, 110)),
            ("Town-Christmas2", (130, 110)),
            ("Beach-NightMarket", (104, 50)),
            ("BeachNightMarket", (104, 50)),
            ("DesertFestival", (50, 72)),
            ("Desert-Festival", (50, 72)),
        )
        self.assertEqual(len(FESTIVAL_MAP_REFERENCES), 18)
        for map_id, expected_size in expected_festivals:
            with self.subTest(map_id=map_id):
                geom = resolve_map_geometry(map_id)
                self.assertEqual(geom.source_tier, 4)
                self.assertEqual(geom.location_id, map_id)
                self.assertEqual((geom.width, geom.height), expected_size)
                self.assertTrue(geom.is_outdoors)
                self.assertEqual(geom.tile_status(*geom.default_tile), "walkable")


class Tier2TmxAndTier3InteriorTests(unittest.TestCase):
    def setUp(self):
        clear_geometry_cache()
        self.tmp = Path(tempfile.mkdtemp(prefix="meetcute-mapgeo-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_tier2_tmx_cutscene_map_collision_grid_without_loading_pngs(self):
        doc = new_project()
        cm = CutsceneMap(
            id="cm_pier",
            slug="starlit_pier",
            name="Starlit Pier",
            is_outdoors=True,
            width=10,
            height=8,
            tmx_ref="event_assets/maps/starlit_pier.tmx",
            placeholder=False,
        )
        doc["event_assets"] = serialize_event_assets(EventAssetPack(cutscene_maps=(cm,)))
        project_file = save_project(doc, self.tmp / "Mira")
        tmx_file = project_file.parent / "event_assets" / "maps" / "starlit_pier.tmx"
        tmx_file.parent.mkdir(parents=True, exist_ok=True)
        tmx_file.write_text(_sample_tmx(), encoding="utf-8")

        geom = resolve_map_geometry("cm_pier", document=doc, project_file=project_file)
        self.assertEqual(geom.source_tier, 2)
        self.assertEqual(geom.source, "Project TMX")
        self.assertEqual((geom.width, geom.height), (10, 8))
        self.assertTrue(geom.is_outdoors)
        self.assertIsNotNone(geom.collision_grid)
        self.assertEqual(geom.tile_status(1, 1), "walkable")
        self.assertEqual(geom.tile_status(2, 2), "solid")
        self.assertEqual(geom.tile_status(2, 6), "water")
        # Bridge on Buildings with Passable=T overrides Back water!
        self.assertEqual(geom.tile_status(4, 6), "walkable")
        self.assertIn((5, 0), geom.door_tiles)

        # Nearest walkable from solid (2, 2)
        solid_res = check_tile(geom, 2, 2)
        self.assertFalse(solid_res.walkable)
        self.assertIsNotNone(solid_res.nearest_walkable)
        self.assertEqual(geom.tile_status(*solid_res.nearest_walkable), "walkable")

        # Straight path through solid (1,2) -> (4,2) is blocked at (2,2) and (3,2)
        blocked_path = check_path(geom, [(1, 2), (4, 2)])
        self.assertFalse(blocked_path.ok)
        self.assertEqual([(c.x, c.y) for c in blocked_path.blocked_cells], [(2, 2), (3, 2)])
        self.assertTrue(blocked_path.suggested_waypoints)

        # Clear path crossing the bridge at x=4, y=6
        bridge_path = check_path(geom, [(4, 4), (4, 6)])
        self.assertTrue(bridge_path.ok)

        # ASCII slice renders '.', '#', '~', and 'D'
        ascii_map = render_ascii_slice(geom, 4, 4)
        self.assertIn(".", ascii_map)
        self.assertIn("#", ascii_map)
        self.assertIn("~", ascii_map)
        self.assertIn("D", ascii_map)

        # validate_coordinates warns on solid/water/oob, ignores offstage & swimming on water
        warnings = validate_coordinates(
            geom,
            actors=[
                ActorPlacement(id="a1", actor_id="$npc", x=2, y=2),
                ActorPlacement(id="a2", actor_id="farmer", x=-100, y=-100, offstage=True),
                ActorPlacement(id="a3", actor_id="Willy", x=2, y=6, swimming=True),
                ActorPlacement(id="a4", actor_id="Robin", x=2, y=6, swimming=False),
            ],
            props=[InitialPropPlacement(instance_id="p1", item_id="100", x=99, y=99)],
            walks=[("$npc", [(1, 2), (4, 2)], False)],
            warps=[("farmer", 2, 6, False)],
        )
        self.assertTrue(any("$npc" in w and "solid" in w for w in warnings))
        self.assertTrue(any("Robin" in w and "water" in w for w in warnings))
        self.assertFalse(any("Willy" in w for w in warnings))
        self.assertFalse(any("(-100, -100)" in w for w in warnings))
        self.assertTrue(any("p1" in w and "out_of_bounds" in w for w in warnings))
        self.assertTrue(any("walk for '$npc'" in w for w in warnings))
        self.assertTrue(any("warp for 'farmer'" in w for w in warnings))

    def test_tier3_custom_world_interior_uses_shell_floor_cells_and_furniture_footprints(self):
        doc = new_project()
        interior = new_interior("residence")
        # Add one solid 2x1 table at (5, 7) and one walkable 2x2 rug at (7, 7)
        interior["catalog"] = [
            {"id": "(F)table", "name": "Oak Table", "kind": "table", "footprint": [2, 1]},
            {"id": "(F)rug", "name": "Cozy Rug", "kind": "rug", "footprint": [2, 2]},
        ]
        interior["furniture"] = [
            {"id": "f1", "item_id": "(F)table", "x": 5, "y": 7, "rotation": 0},
            {"id": "f2", "item_id": "(F)rug", "x": 7, "y": 7, "rotation": 0},
        ]
        doc["world"] = {
            "locations": [{
                "id": "loc1",
                "internal_name": "MiraCottage",
                "name": "Mira's Cottage",
                "interior": interior,
            }]
        }

        geom = resolve_map_geometry("MiraCottage", document=doc)
        self.assertEqual(geom.source_tier, 3)
        self.assertEqual(geom.source, "Home interior")
        self.assertFalse(geom.is_outdoors)
        self.assertEqual((geom.width, geom.height), (24, 20))
        # Outside room bounds (0, 0) is solid wall
        self.assertEqual(geom.tile_status(0, 0), "solid")
        # Open floor cell (4, 10) is walkable
        self.assertEqual(geom.tile_status(4, 10), "walkable")
        # Solid table footprint (5, 7) & (6, 7) blocked; rug (7, 7) stays walkable
        self.assertEqual(geom.tile_status(5, 7), "solid")
        self.assertEqual(geom.tile_status(6, 7), "solid")
        self.assertEqual(geom.tile_status(7, 7), "walkable")
        self.assertTrue(geom.landmarks)

    def test_tier3_resolves_prefixed_exported_custom_location_ids_without_hijacking_vanilla(self):
        from meetcute_core.world import exported_location_id

        doc = new_project()
        doc["character"].update(id="char-maren-99", name="Maren", internal_name="Maren")
        interior = new_interior("residence")
        maren_home = {
            "id": "loc-maren-home",
            "internal_name": "MarenHome",
            "name": "Maren's Home",
            "interior": interior,
        }
        alder_studio = {
            "id": "loc-alder-studio",
            "internal_name": "Alder_Studio",
            "name": "Alder's Studio",
            "interior": interior,
        }
        # Deliberately create a location whose internal_name matches a vanilla suffix ("Pool" in "BathHouse_Pool")
        custom_pool = {
            "id": "loc-pool",
            "internal_name": "Pool",
            "name": "Private Pool",
            "interior": interior,
        }
        doc["world"] = {"locations": [maren_home, alder_studio, custom_pool]}

        exact_exported = exported_location_id(maren_home, doc["character"])
        for loc_ref in (
            exact_exported,
            "MeetCute_abc123_MarenHome",
            "Pixelheart_abc123_MarenHome",
            "Pixelheart_6358ff26b0_MarenHome",
            "Creator.MyPack_MarenHome",
            "loc-maren-home",
            "Pixelheart_6358ff26b0_Alder_Studio",
        ):
            with self.subTest(loc_ref=loc_ref):
                geom = resolve_map_geometry(loc_ref, document=doc)
                self.assertEqual(geom.source_tier, 3)
                self.assertEqual(geom.map_kind, "world_location")
                self.assertEqual(geom.source, "Home interior")
                self.assertEqual(geom.location_id, loc_ref)
                self.assertEqual((geom.width, geom.height), (24, 20))
                self.assertEqual(geom.tile_status(4, 10), "walkable")

        # Explicit map_kind="world_location" also resolves prefixed IDs
        explicit_geom = resolve_map_geometry("MeetCute_abc123_MarenHome", map_kind="world_location", document=doc)
        self.assertEqual(explicit_geom.source_tier, 3)
        self.assertEqual(explicit_geom.map_kind, "world_location")

        # Vanilla BathHouse_Pool MUST NEVER be hijacked by custom location named "Pool"
        bath_geom = resolve_map_geometry("BathHouse_Pool", document=doc)
        self.assertEqual(bath_geom.map_kind, "vanilla")
        self.assertEqual((bath_geom.width, bath_geom.height), (28, 34))


@unittest.skipUnless(LIVE_STARDEW.is_dir(), "Local Stardew Valley installation not mounted (CI skip)")
class Tier1LiveStardewTbinTests(unittest.TestCase):
    def setUp(self):
        clear_geometry_cache()

    def test_live_tbin_beach_town_saloon_and_aliases_resolve_at_tier_1(self):
        beach = resolve_map_geometry("Beach", game_root=LIVE_STARDEW)
        self.assertEqual(beach.source_tier, 1)
        self.assertEqual(beach.source, "Stardew Valley game map")
        self.assertEqual((beach.width, beach.height), (104, 50))
        self.assertTrue(beach.is_outdoors)
        self.assertIsNotNone(beach.collision_grid)
        # Ocean tile far south is water
        self.assertEqual(beach.tile_status(10, 45), "water")
        # Sand beach is walkable
        self.assertEqual(beach.tile_status(30, 18), "walkable")
        # Willy's dock over water is walkable
        self.assertEqual(beach.tile_status(29, 34), "walkable")

        # Aliased maps resolve at Tier 1 too
        for aliased in ("CommunityCenter", "IslandSouth", "IslandWest"):
            geom = resolve_map_geometry(aliased, game_root=LIVE_STARDEW)
            self.assertEqual(geom.source_tier, 1, aliased)
            self.assertEqual(geom.tile_status(*geom.default_tile), "walkable", aliased)

    def test_all_73_vanilla_maps_resolve_live_at_tier_1_with_walkable_defaults(self):
        for loc in VANILLA_LOCATIONS:
            geom = resolve_map_geometry(loc.id, game_root=LIVE_STARDEW)
            self.assertEqual(geom.source_tier, 1, f"{loc.id} fell back to tier {geom.source_tier}")
            self.assertEqual(geom.tile_status(*geom.default_tile), "walkable", f"{loc.id}: {geom.default_tile}")
            for lm in geom.landmarks:
                self.assertEqual(geom.tile_status(lm.x, lm.y), "walkable", f"{loc.id} landmark {lm.name} ({lm.x},{lm.y})")

    def test_all_18_festival_maps_and_aliases_resolve_live_at_tier_1(self):
        festival_ids = (
            "Town-EggFestival",
            "Town-EggFestival2",
            "Forest-FlowerFestival",
            "Forest-FlowerFestival2",
            "Beach-Luau",
            "Beach-Luau2",
            "Beach-Jellies",
            "Beach-Jellies2",
            "Town-Fair",
            "Town-Fair2",
            "Town-Halloween",
            "Town-Halloween2",
            "Forest-IceFestival",
            "Forest-IceFestival2",
            "Town-Christmas",
            "Town-Christmas2",
            "Beach-NightMarket",
            "BeachNightMarket",
            "DesertFestival",
            "Desert-Festival",
        )
        for map_id in festival_ids:
            with self.subTest(map_id=map_id):
                geom = resolve_map_geometry(map_id, game_root=LIVE_STARDEW)
                self.assertEqual(geom.source_tier, 1, f"{map_id} fell back to tier {geom.source_tier}")
                self.assertIsNotNone(geom.collision_grid, map_id)
                self.assertTrue(geom.is_outdoors, map_id)
                self.assertEqual(geom.tile_status(*geom.default_tile), "walkable", f"{map_id}: {geom.default_tile}")


if __name__ == "__main__":
    unittest.main()
