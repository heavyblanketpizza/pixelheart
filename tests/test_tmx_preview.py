"""Unified orthogonal TMX previewer tests (synthetic + real Stardew Valley)."""
from __future__ import annotations

import base64
import gzip
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

from PIL import Image

from meetcute_core.game_scene_assets import (
    COLLISION_PASSABLE,
    COLLISION_SOLID,
    COLLISION_WATER,
    CURATED_FARMER_POSES,
    clear_game_cache,
    load_game_map,
    render_farmer_pose_preview,
)
from meetcute_core.tmx_preview import (
    TmxMapPreview,
    TmxPreviewError,
    TmxTilesheetValidation,
    render_tmx_preview,
    validate_tmx_tilesheets,
)
from tests.test_game_scene_assets import map_xnb, texture


REAL_STARDEW_CONTENTS = Path(
    "/Volumes/Just for Fun/SteamLibrary/steamapps/common/Stardew Valley/Contents"
)


def _encode_gids(gids: list[int], encoding: str) -> tuple[str, str]:
    if encoding == "csv":
        return 'encoding="csv"', ",".join(str(g) for g in gids)
    packed = struct.pack("<" + "I" * len(gids), *gids)
    if encoding == "base64":
        return 'encoding="base64"', base64.b64encode(packed).decode("ascii")
    if encoding == "zlib":
        return 'encoding="base64" compression="zlib"', base64.b64encode(zlib.compress(packed)).decode("ascii")
    if encoding == "gzip":
        return 'encoding="base64" compression="gzip"', base64.b64encode(gzip.compress(packed)).decode("ascii")
    if encoding == "xml":
        return "", "".join(f'<tile gid="{g}"/>' for g in gids)
    raise ValueError(encoding)


def _make_tilesheet_png(path: Path, colors: list[tuple[int, int, int, int]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet = Image.new("RGBA", (len(colors) * 16, 16), (0, 0, 0, 0))
    for idx, color in enumerate(colors):
        sheet.paste(color, (idx * 16, 0, (idx + 1) * 16, 16))
    sheet.save(path)
    return path


class SyntheticTmxPreviewTests(unittest.TestCase):
    def setUp(self):
        clear_game_cache()
        self.tmp = tempfile.TemporaryDirectory(prefix="meetcute-tmx-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def _write_fake_game(self) -> Path:
        game = self.root / "Stardew"
        content = game / "Contents/Resources/Content"
        (content / "Maps").mkdir(parents=True, exist_ok=True)
        (content / "TileSheets").mkdir(parents=True, exist_ok=True)
        (content / "Maps/Town.xnb").write_bytes(map_xnb())
        (content / "Maps/spring_outdoorsTileSheet.xnb").write_bytes(texture((32, 16), (40, 180, 60, 255)))
        (content / "Maps/summer_outdoorsTileSheet.xnb").write_bytes(texture((32, 16), (220, 190, 40, 255)))
        (content / "Maps/fall_outdoorsTileSheet.xnb").write_bytes(texture((32, 16), (200, 100, 30, 255)))
        (content / "Maps/winter_outdoorsTileSheet.xnb").write_bytes(texture((32, 16), (235, 245, 255, 255)))
        (content / "TileSheets/furniture.xnb").write_bytes(texture((32, 16), (130, 80, 40, 255)))
        return game / "Contents"

    def test_encodings_front_occlusion_and_collision_grid(self):
        # Tiles: 1=grass (passable), 2=water (Water=T), 3=wall (Buildings solid),
        # 4=pier (Buildings Passable=T), 5=cliff (Back Passable=F), 6=canopy (Front)
        colors = [
            (30, 160, 40, 255),
            (20, 90, 220, 255),
            (110, 110, 110, 255),
            (160, 110, 60, 255),
            (70, 50, 40, 255),
            (10, 90, 20, 255),
        ]
        _make_tilesheet_png(self.root / "tiles.png", colors)

        back = [1, 2, 2, 5, 1, 1]
        buildings = [0, 0, 4, 0, 3, 0]
        front = [0, 0, 0, 0, 0, 6]

        for encoding in ("csv", "base64", "zlib", "gzip", "xml"):
            with self.subTest(encoding=encoding):
                b_attr, b_body = _encode_gids(back, encoding)
                bld_attr, bld_body = _encode_gids(buildings, encoding)
                f_attr, f_body = _encode_gids(front, encoding)
                tmx = self.root / f"map_{encoding}.tmx"
                tmx.write_text(
                    f"""<?xml version="1.0" encoding="UTF-8"?>
<map orientation="orthogonal" width="3" height="2" tilewidth="16" tileheight="16" infinite="0">
 <tileset firstgid="1" name="local" tilewidth="16" tileheight="16" columns="6">
  <image source="tiles.png" width="96" height="16"/>
  <tile id="1"><properties><property name="Water" value="T"/></properties></tile>
  <tile id="3"><properties><property name="Passable" value="T"/></properties></tile>
  <tile id="4"><properties><property name="Passable" value="F"/></properties></tile>
 </tileset>
 <layer name="Back" width="3" height="2"><data {b_attr}>{b_body}</data></layer>
 <layer name="Buildings" width="3" height="2"><data {bld_attr}>{bld_body}</data></layer>
 <layer name="Front" width="3" height="2"><data {f_attr}>{f_body}</data></layer>
</map>""",
                    encoding="utf-8",
                )
                preview = render_tmx_preview(tmx)
                self.assertIsInstance(preview, TmxMapPreview)
                self.assertEqual((preview.width, preview.height, preview.tile_size), (3, 2, 16))
                self.assertEqual(preview.image.size, (48, 32))
                self.assertEqual(preview.foreground.size, (48, 32))
                self.assertEqual(preview.missing_tilesheets, ())
                self.assertEqual(preview.layers, ("Back", "Buildings", "Front"))
                self.assertFalse(preview.is_outdoors)

                # Back+Buildings stay in image; Front stays exclusively in foreground
                self.assertEqual(preview.image.getpixel((0, 0)), colors[0])
                self.assertEqual(preview.image.getpixel((16, 16)), colors[2])
                self.assertEqual(preview.image.getpixel((32, 16)), colors[0])
                self.assertEqual(preview.foreground.getpixel((0, 0))[3], 0)
                self.assertEqual(preview.foreground.getpixel((32, 16)), colors[5])

                # Exact collision grid (row-major 3x2):
                # (0,0)=passable, (1,0)=water, (2,0)=pier over water -> passable
                # (0,1)=Back Passable=F -> solid, (1,1)=Buildings wall -> solid, (2,1)=Front only -> passable
                self.assertEqual(
                    preview.collision_grid,
                    bytes([
                        COLLISION_PASSABLE, COLLISION_WATER, COLLISION_PASSABLE,
                        COLLISION_SOLID, COLLISION_SOLID, COLLISION_PASSABLE,
                    ]),
                )

    def test_external_tsx_and_alwaysfront_and_flips(self):
        # Asymmetric tile: left half red, right half blue
        sheet = Image.new("RGBA", (16, 16), (0, 0, 255, 255))
        sheet.paste((255, 0, 0, 255), (0, 0, 8, 16))
        sheet.save(self.root / "asym.png")
        (self.root / "ext.tsx").write_text(
            """<?xml version="1.0" encoding="UTF-8"?>
<tileset name="ext" tilewidth="16" tileheight="16" tilecount="1" columns="1">
 <image source="asym.png" width="16" height="16"/>
 <tile id="0"><properties><property name="Impassable" value="T"/></properties></tile>
</tileset>""",
            encoding="utf-8",
        )
        flipped_gid = 1 | 0x80000000  # horizontal flip
        tmx = self.root / "ext_map.tmx"
        tmx.write_text(
            f"""<map orientation="orthogonal" width="2" height="1" tilewidth="16" tileheight="16" infinite="0">
 <tileset firstgid="1" source="ext.tsx"/>
 <layer name="Back" width="2" height="1"><data encoding="csv">1,0</data></layer>
 <layer name="AlwaysFront" width="2" height="1"><data encoding="csv">0,{flipped_gid}</data></layer>
</map>""",
            encoding="utf-8",
        )
        preview = render_tmx_preview(tmx)
        # Unflipped on Back: left=red, right=blue
        self.assertEqual(preview.image.getpixel((1, 8)), (255, 0, 0, 255))
        self.assertEqual(preview.image.getpixel((14, 8)), (0, 0, 255, 255))
        # Flipped horizontally on AlwaysFront: left=blue, right=red
        self.assertEqual(preview.foreground.getpixel((17, 8)), (0, 0, 255, 255))
        self.assertEqual(preview.foreground.getpixel((30, 8)), (255, 0, 0, 255))
        # External .tsx tile property Impassable=T sets Back cell solid
        self.assertEqual(preview.collision_grid, bytes([COLLISION_SOLID, COLLISION_PASSABLE]))

    def test_two_tier_lookup_seasonal_outdoors_and_validation_card(self):
        game_dir = self._write_fake_game()
        _make_tilesheet_png(self.root / "custom.png", [(200, 40, 200, 255)])
        tmx = self.root / "cliff.tmx"
        tmx.write_text(
            """<map orientation="orthogonal" width="3" height="1" tilewidth="16" tileheight="16" infinite="0">
 <properties><property name="Outdoors" value="T"/></properties>
 <tileset firstgid="1" name="outdoors" tilewidth="16" tileheight="16" columns="2">
  <image source="spring_outdoorsTileSheet"/>
 </tileset>
 <tileset firstgid="10" name="furn" tilewidth="16" tileheight="16" columns="2">
  <image source="TileSheets/furniture"/>
 </tileset>
 <tileset firstgid="20" name="custom" tilewidth="16" tileheight="16" columns="1">
  <image source="custom.png"/>
 </tileset>
 <tileset firstgid="30" name="gone" tilewidth="16" tileheight="16" columns="1">
  <image source="missing_sheet.png"/>
 </tileset>
 <layer name="Back" width="3" height="1"><data encoding="csv">1,20,30</data></layer>
 <layer name="Buildings" width="3" height="1"><data encoding="csv">0,10,0</data></layer>
 <layer name="Front" width="3" height="1"><data encoding="csv">0,0,0</data></layer>
</map>""",
            encoding="utf-8",
        )

        # Validation with game_dir reports vanilla, local, and missing cleanly
        val = validate_tmx_tilesheets(tmx, game_dir=game_dir, season="winter")
        self.assertIsInstance(val, TmxTilesheetValidation)
        self.assertTrue(val.is_outdoors)
        self.assertEqual(val.resolved_vanilla, ("Maps/winter_outdoorsTileSheet", "TileSheets/furniture"))
        self.assertEqual(val.resolved_local, ("custom.png",))
        self.assertEqual(val.missing, ("missing_sheet.png",))
        self.assertEqual(val.layers, ("Back", "Buildings", "Front"))
        self.assertTrue(val.has_back and val.has_buildings and val.has_front)
        self.assertFalse(val.ok)

        spring = render_tmx_preview(tmx, game_dir=game_dir, season="spring")
        winter = render_tmx_preview(tmx, game_dir=game_dir, season="winter")
        self.assertEqual(spring.image.getpixel((0, 0)), (40, 180, 60, 255))
        self.assertEqual(winter.image.getpixel((0, 0)), (235, 245, 255, 255))
        # TileSheets/furniture rendered onto Buildings tile (1, 0)
        self.assertEqual(spring.image.getpixel((16, 0)), (130, 80, 40, 255))
        # Missing tilesheet recorded without crashing
        self.assertEqual(spring.missing_tilesheets, ("missing_sheet.png",))

        # Indoor map does NOT substitute seasonal tilesheets
        indoor = self.root / "indoor.tmx"
        indoor.write_text(tmx.read_text(encoding="utf-8").replace('name="Outdoors" value="T"', 'name="Indoors" value="T"'), encoding="utf-8")
        indoor_winter = render_tmx_preview(indoor, game_dir=game_dir, season="winter")
        self.assertFalse(indoor_winter.is_outdoors)
        self.assertEqual(indoor_winter.image.getpixel((0, 0)), (40, 180, 60, 255))

    def test_security_and_boundary_rejections(self):
        outside = self.root / "outside.png"
        _make_tilesheet_png(outside, [(1, 2, 3, 255)])
        sub = self.root / "sub"
        sub.mkdir()
        (sub / "linked.png").symlink_to(outside)

        symlink_tmx = sub / "sym.tmx"
        symlink_tmx.write_text(
            """<map orientation="orthogonal" width="1" height="1" tilewidth="16" tileheight="16" infinite="0">
 <tileset firstgid="1" tilewidth="16" tileheight="16" columns="1"><image source="linked.png"/></tileset>
 <layer name="Back" width="1" height="1"><data encoding="csv">1</data></layer>
</map>""",
            encoding="utf-8",
        )
        with self.assertRaises(TmxPreviewError):
            render_tmx_preview(symlink_tmx)

        xxe = self.root / "xxe.tmx"
        xxe.write_text('<!DOCTYPE map [<!ENTITY a "b">]><map width="1" height="1"/>', encoding="utf-8")
        with self.assertRaisesRegex(TmxPreviewError, "entities"):
            render_tmx_preview(xxe)

        infinite = self.root / "inf.tmx"
        infinite.write_text('<map orientation="orthogonal" infinite="1" width="1" height="1" tilewidth="16" tileheight="16"/>', encoding="utf-8")
        with self.assertRaises(TmxPreviewError):
            render_tmx_preview(infinite)

        bad_zlib = self.root / "bad_zlib.tmx"
        bad_zlib.write_text(
            '<map orientation="orthogonal" width="1" height="1" tilewidth="16" tileheight="16">'
            '<layer name="Back" width="1" height="1"><data encoding="base64" compression="zlib">AAAA</data></layer>'
            "</map>",
            encoding="utf-8",
        )
        with self.assertRaises(TmxPreviewError):
            render_tmx_preview(bad_zlib)


@unittest.skipUnless(
    REAL_STARDEW_CONTENTS.is_dir(),
    "Local Stardew Valley installation not present at verification path",
)
class RealStardewTmxAndCollisionTests(unittest.TestCase):
    def setUp(self):
        clear_game_cache()
        self.tmp = tempfile.TemporaryDirectory(prefix="meetcute-real-tmx-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def test_real_stardew_tilesheets_seasonal_swap_and_furniture_stamps(self):
        tmx = self.root / "real_cutscene.tmx"
        tmx.write_text(
            """<?xml version="1.0" encoding="UTF-8"?>
<map version="1.10" orientation="orthogonal" width="4" height="2" tilewidth="16" tileheight="16" infinite="0">
 <properties><property name="Outdoors" value="T"/></properties>
 <tileset firstgid="1" name="outdoors" tilewidth="16" tileheight="16" columns="25">
  <image source="spring_outdoorsTileSheet"/>
  <tile id="1186"><properties><property name="Water" value="T"/></properties></tile>
 </tileset>
 <tileset firstgid="2000" name="furniture" tilewidth="16" tileheight="16" columns="32">
  <image source="TileSheets/furniture"/>
 </tileset>
 <layer name="Back" width="4" height="2">
  <data encoding="csv">1,1,1,1187,1,1,1,1</data>
 </layer>
 <layer name="Buildings" width="4" height="2">
  <data encoding="csv">0,2001,0,0,0,0,0,0</data>
 </layer>
 <layer name="Front" width="4" height="2">
  <data encoding="csv">0,0,2002,0,0,0,0,0</data>
 </layer>
</map>""",
            encoding="utf-8",
        )
        val_fall = validate_tmx_tilesheets(tmx, game_dir=REAL_STARDEW_CONTENTS, season="fall")
        self.assertTrue(val_fall.ok)
        self.assertEqual(val_fall.missing, ())
        self.assertIn("Maps/fall_outdoorsTileSheet", val_fall.resolved_vanilla)
        self.assertIn("TileSheets/furniture", val_fall.resolved_vanilla)

        spring = render_tmx_preview(tmx, game_dir=REAL_STARDEW_CONTENTS, season="spring")
        winter = render_tmx_preview(tmx, game_dir=REAL_STARDEW_CONTENTS, season="winter")
        self.assertEqual(spring.missing_tilesheets, ())
        self.assertEqual(winter.missing_tilesheets, ())
        self.assertNotEqual(spring.image.tobytes(), winter.image.tobytes())
        self.assertIsNotNone(spring.foreground.getbbox())
        self.assertEqual(spring.collision_grid[0], COLLISION_PASSABLE)
        self.assertEqual(spring.collision_grid[1], COLLISION_SOLID)
        self.assertEqual(spring.collision_grid[3], COLLISION_WATER)

    def test_real_tbin_collision_grids_match_beach_and_town_walkability(self):
        beach = load_game_map(REAL_STARDEW_CONTENTS, "Beach", season="spring")
        bw, bh = beach["map_size"]
        grid = beach["collision_grid"]
        self.assertEqual(len(grid), bw * bh)
        self.assertGreater(grid.count(COLLISION_PASSABLE), 1000)
        self.assertGreater(grid.count(COLLISION_SOLID), 500)
        self.assertGreater(grid.count(COLLISION_WATER), 2000)

        town = load_game_map(REAL_STARDEW_CONTENTS, "Town", season="spring")
        tw, th = town["map_size"]
        self.assertEqual(len(town["collision_grid"]), tw * th)
        self.assertGreater(town["collision_grid"].count(COLLISION_WATER), 500)

    def test_real_curated_farmer_poses_render_distinct_previews(self):
        renders = {}
        for frame_index in CURATED_FARMER_POSES:
            image = render_farmer_pose_preview(frame_index, "female", game_root=REAL_STARDEW_CONTENTS)
            self.assertEqual(image.size, (16, 32))
            self.assertIsNotNone(image.getbbox(), f"Farmer frame {frame_index} should not be blank")
            renders[frame_index] = image.tobytes()
        # Iconic cutscene poses must be visually distinct from idle frame 0
        for frame_index in (15, 35, 58, 80, 90, 94, 98, 101, 102, 111, 117):
            self.assertNotEqual(renders[frame_index], renders[0], f"Frame {frame_index} should differ from idle 0")
        # Any 0..125 fallback also succeeds
        self.assertEqual(render_farmer_pose_preview(125, "male", game_root=REAL_STARDEW_CONTENTS).size, (16, 32))


if __name__ == "__main__":
    unittest.main()
