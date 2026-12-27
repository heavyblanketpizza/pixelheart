"""Four-tier pure-Python map geometry and walkability resolver for Heart Events.

Zero Qt dependencies. Resolves map bounds, outdoors flag, landmarks, doors/warps,
and exact walkability collision grids across four tiers:
1. Live installed Stardew Valley ``tBIN`` map data (no PNG rasterization), LRU-cached.
2. Project ``CutsceneMap`` ``.tmx`` XML collision extraction (no texture rasterization).
3. Custom world interior ``shell_floor_cells`` minus partitions and solid furniture.
4. Complete 73-map curated offline fallback table covering every ``VANILLA_LOCATIONS`` entry.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
import re
from types import MappingProxyType
from typing import Any, Literal, Sequence

from .event_assets import EventAssetError, parse_event_assets, resolve_event_asset_path
from .game_scene_assets import (
    COLLISION_PASSABLE,
    COLLISION_SOLID,
    COLLISION_WATER,
    asset_path,
    content_root,
    extract_tbin_collision_grid,
    parse_tbin,
    stat_key,
)
from .interior_layout import partition_cells, shell_floor_cells
from .interiors import WALL_FURNITURE, footprint as interior_footprint, placement_cells
from .local_templates import _read_bounded
from .locations import LOCATIONS_BY_ID
from .projects import project_path
from .tmx_preview import (
    TmxPreviewError,
    _decode_layer_gids,
    _extract_tmx_collision_grid,
    _parse_properties,
    _parse_tmx_document,
)
from .xnb_preview import MAX_PACKED, XnbError, map_payload
from .world import exported_location_id


MapKind = Literal["vanilla", "world_location", "cutscene_map"]
TileStatus = Literal["walkable", "solid", "water", "out_of_bounds"]

_PREFIXED_WORLD_LOC_RE = re.compile(
    r"^(?:(?:MeetCute|Pixelheart)_[A-Za-z0-9]{4,24}|[A-Za-z][A-Za-z0-9.-]*_[0-9a-fA-F]{6,16})_(.+)\Z"
)
_MOD_PREFIX_RE = re.compile(
    r"^[A-Za-z][A-Za-z0-9_.-]*(?:\.[A-Za-z0-9_-]+|_[0-9a-fA-F]{6,16})\Z"
)

_CACHE_LIMIT = 64
_TBIN_CACHE: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
_TMX_CACHE: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()

# Vanilla GameLocation & passive festival IDs whose Stardew 1.6 Content/Maps/*.xnb asset name differs.
VANILLA_MAP_ASSET_ALIASES: MappingProxyType[str, str] = MappingProxyType({
    "CommunityCenter": "CommunityCenter_Refurbished",
    "IslandSouth": "Island_S",
    "IslandFarmCave": "Island_FarmCave",
    "IslandEast": "Island_E",
    "IslandHut": "Island_Hut",
    "IslandNorth": "Island_N",
    "IslandFieldOffice": "Island_FieldOffice",
    "CaptainRoom": "Island_CaptainRoom",
    "IslandShrine": "Island_Shrine",
    "IslandSouthEast": "Island_SE",
    "IslandWest": "Island_W",
    "DesertFestival": "Desert-Festival",
    "BeachNightMarket": "Beach-NightMarket",
})


class MapGeometryError(ValueError):
    """Raised when a requested scene location cannot be resolved."""


@dataclass(frozen=True)
class MapLandmark:
    name: str
    x: int
    y: int
    note: str = ""


@dataclass(frozen=True)
class MapRegion:
    name: str
    x1: int
    y1: int
    x2: int
    y2: int

    def contains(self, x: int, y: int) -> bool:
        return self.x1 <= x <= self.x2 and self.y1 <= y <= self.y2


@dataclass(frozen=True)
class MapReference:
    id: str
    width: int
    height: int
    is_outdoors: bool
    default_tile: tuple[int, int]
    walkable_regions: tuple[MapRegion, ...] = ()
    landmarks: tuple[MapLandmark, ...] = ()


@dataclass(frozen=True)
class TileCheckResult:
    x: int
    y: int
    status: TileStatus
    walkable: bool
    nearest_walkable: tuple[int, int] | None = None


@dataclass(frozen=True)
class PathCheckResult:
    ok: bool
    cells_checked: int
    blocked_cells: tuple[TileCheckResult, ...] = ()
    suggested_waypoints: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class MapGeometry:
    location_id: str
    map_kind: MapKind
    width: int
    height: int
    is_outdoors: bool
    source: str
    source_tier: int
    default_tile: tuple[int, int]
    collision_grid: bytes | None = None
    door_tiles: frozenset[tuple[int, int]] = frozenset()
    landmarks: tuple[MapLandmark, ...] = ()
    walkable_regions: tuple[MapRegion, ...] = ()

    def in_bounds(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def tile_status(self, x: int, y: int) -> TileStatus:
        if not self.in_bounds(x, y):
            return "out_of_bounds"
        if self.collision_grid is not None:
            val = self.collision_grid[y * self.width + x]
            if val == COLLISION_PASSABLE:
                return "walkable"
            if val == COLLISION_WATER:
                return "water"
            return "solid"
        if self.walkable_regions:
            if any(region.contains(x, y) for region in self.walkable_regions):
                return "walkable"
            return "solid"
        return "walkable"

    def is_walkable(self, x: int, y: int, *, allow_water: bool = False) -> bool:
        st = self.tile_status(x, y)
        return st == "walkable" or (allow_water and st == "water")

    def nearest_walkable(
        self,
        x: int,
        y: int,
        *,
        max_radius: int = 5,
        allow_water: bool = False,
    ) -> tuple[int, int] | None:
        if self.is_walkable(x, y, allow_water=allow_water):
            return (x, y)
        cx = max(0, min(self.width - 1, x))
        cy = max(0, min(self.height - 1, y))
        best: tuple[int, int] | None = None
        best_score: tuple[int, int, int, int] | None = None
        x_lo = max(0, cx - max_radius)
        x_hi = min(self.width - 1, cx + max_radius)
        y_lo = max(0, cy - max_radius)
        y_hi = min(self.height - 1, cy + max_radius)
        for ny in range(y_lo, y_hi + 1):
            for nx in range(x_lo, x_hi + 1):
                if abs(nx - x) > max_radius or abs(ny - y) > max_radius:
                    continue
                if self.is_walkable(nx, ny, allow_water=allow_water):
                    dist_sq = (nx - x) ** 2 + (ny - y) ** 2
                    manhattan = abs(nx - x) + abs(ny - y)
                    score = (dist_sq, manhattan, ny, nx)
                    if best_score is None or score < best_score:
                        best_score = score
                        best = (nx, ny)
        return best


# Complete 73-map curated offline reference table verified against Stardew Valley 1.6.15.
# Format: location_id -> (width, height, is_outdoors, default_tile, walkable_bbox)
_RAW_VANILLA_SPECS: dict[str, tuple[int, int, bool, tuple[int, int], tuple[int, int, int, int]]] = {
    "AbandonedJojaMart": (18, 17, False, (8, 8), (0, 0, 17, 16)),
    "AdventureGuild": (14, 20, False, (6, 14), (1, 0, 13, 19)),
    "AnimalShop": (35, 20, False, (13, 16), (1, 0, 34, 19)),
    "ArchaeologyHouse": (50, 20, False, (14, 11), (0, 0, 49, 19)),
    "Backwoods": (50, 40, True, (24, 16), (11, 8, 49, 39)),
    "BathHouse_Entry": (10, 10, False, (5, 7), (1, 4, 8, 9)),
    "BathHouse_MensLocker": (18, 28, False, (8, 14), (1, 0, 17, 27)),
    "BathHouse_Pool": (28, 34, False, (11, 24), (0, 0, 27, 33)),
    "BathHouse_WomensLocker": (18, 28, False, (9, 12), (1, 0, 17, 27)),
    "Beach": (104, 50, True, (28, 21), (0, 0, 93, 40)),
    "Blacksmith": (15, 20, False, (6, 15), (2, 0, 14, 19)),
    "BoatTunnel": (16, 14, False, (6, 11), (0, 10, 15, 13)),
    "BugLand": (60, 60, False, (33, 28), (11, 3, 54, 56)),
    "BusStop": (65, 30, True, (14, 18), (9, 1, 44, 25)),
    "Caldera": (48, 48, False, (23, 16), (0, 0, 47, 45)),
    "CaptainRoom": (6, 8, False, (2, 2), (0, 0, 5, 6)),
    "Club": (34, 14, False, (18, 7), (0, 0, 33, 13)),
    "CommunityCenter": (70, 30, False, (32, 16), (1, 0, 69, 29)),
    "Desert": (50, 60, True, (26, 26), (1, 4, 49, 59)),
    "ElliottHouse": (16, 10, False, (6, 7), (1, 1, 14, 9)),
    "Farm": (80, 65, True, (64, 15), (3, 0, 79, 64)),
    "FarmCave": (12, 14, False, (5, 8), (0, 0, 11, 13)),
    "FarmHouse": (12, 12, False, (6, 7), (1, 1, 10, 11)),
    "FishShop": (12, 10, False, (5, 7), (1, 0, 10, 9)),
    "Forest": (120, 120, True, (68, 20), (0, 0, 119, 109)),
    "Greenhouse": (20, 24, False, (10, 18), (0, 0, 19, 23)),
    "HaleyHouse": (25, 30, False, (9, 18), (0, 0, 24, 29)),
    "HarveyRoom": (24, 13, False, (5, 7), (1, 0, 23, 12)),
    "Hospital": (24, 20, False, (10, 15), (0, 0, 23, 19)),
    "IslandEast": (43, 60, True, (22, 28), (0, 0, 42, 59)),
    "IslandFarmCave": (10, 14, False, (4, 8), (0, 0, 9, 13)),
    "IslandFarmHouse": (30, 18, False, (13, 8), (1, 0, 28, 17)),
    "IslandFieldOffice": (10, 11, False, (4, 2), (0, 0, 9, 10)),
    "IslandHut": (16, 16, False, (7, 7), (0, 0, 15, 15)),
    "IslandNorth": (70, 90, True, (36, 58), (0, 0, 69, 89)),
    "IslandNorthCave1": (12, 12, False, (5, 7), (2, 3, 10, 11)),
    "IslandShrine": (48, 48, True, (24, 23), (0, 0, 47, 47)),
    "IslandSouth": (43, 60, True, (18, 22), (0, 0, 42, 44)),
    "IslandSouthEast": (43, 60, True, (20, 13), (0, 0, 42, 30)),
    "IslandSouthEastCave": (40, 41, False, (20, 13), (0, 5, 36, 29)),
    "IslandWest": (110, 110, True, (76, 40), (13, 0, 109, 95)),
    "IslandWestCave1": (12, 12, False, (6, 6), (2, 3, 10, 11)),
    "JojaMart": (30, 30, False, (14, 22), (1, 1, 28, 29)),
    "JoshHouse": (25, 25, False, (10, 18), (0, 0, 24, 24)),
    "LeahHouse": (16, 16, False, (6, 7), (0, 0, 15, 15)),
    "LeoTreeHouse": (7, 9, False, (3, 4), (0, 0, 6, 8)),
    "ManorHouse": (25, 12, False, (5, 8), (1, 1, 22, 11)),
    "Mine": (77, 20, False, (18, 10), (0, 0, 76, 19)),
    "Mountain": (135, 41, True, (31, 20), (0, 0, 130, 40)),
    "MovieTheater": (23, 17, False, (13, 12), (1, 4, 22, 16)),
    "QiNutRoom": (15, 10, False, (7, 6), (0, 4, 14, 9)),
    "Railroad": (70, 62, True, (28, 42), (1, 0, 68, 61)),
    "Saloon": (46, 25, False, (16, 18), (0, 0, 44, 24)),
    "SamHouse": (25, 25, False, (8, 18), (0, 0, 24, 24)),
    "SandyHouse": (20, 10, False, (6, 6), (0, 0, 19, 9)),
    "ScienceHouse": (32, 25, False, (8, 20), (0, 0, 31, 24)),
    "SebastianRoom": (13, 13, False, (5, 7), (1, 0, 11, 11)),
    "SeedShop": (48, 32, False, (10, 20), (0, 0, 47, 31)),
    "Sewer": (40, 50, False, (16, 18), (0, 0, 39, 49)),
    "SkullCave": (16, 10, False, (7, 5), (2, 4, 13, 9)),
    "Summit": (20, 30, True, (9, 14), (0, 0, 19, 29)),
    "Sunroom": (12, 15, False, (4, 6), (0, 0, 11, 14)),
    "Tent": (6, 6, False, (2, 3), (1, 2, 4, 5)),
    "Town": (130, 110, True, (32, 62), (0, 0, 126, 109)),
    "Trailer": (20, 12, False, (12, 7), (1, 1, 19, 11)),
    "Trailer_Big": (30, 26, False, (13, 15), (0, 0, 29, 25)),
    "Tunnel": (40, 15, False, (19, 9), (0, 7, 39, 12)),
    "WitchHut": (15, 16, False, (7, 7), (1, 1, 13, 15)),
    "WitchSwamp": (40, 50, False, (20, 29), (17, 17, 23, 43)),
    "WitchWarpCave": (10, 10, False, (4, 6), (1, 4, 8, 9)),
    "WizardHouse": (14, 25, False, (8, 17), (0, 0, 13, 24)),
    "WizardHouseBasement": (20, 8, False, (8, 2), (0, 0, 19, 6)),
    "Woods": (60, 32, True, (28, 16), (1, 3, 59, 30)),
}

_CURATED_LANDMARKS: dict[str, tuple[MapLandmark, ...]] = {
    "Beach": (
        MapLandmark("Bridge entrance", 38, 6, "North boardwalk from Pelican Town"),
        MapLandmark("Main sand beach", 30, 18, "Open central shoreline"),
        MapLandmark("West pier", 24, 28, "Pier plank overlooking ocean"),
        MapLandmark("Willy's dock", 29, 34, "Long wooden fishing dock"),
        MapLandmark("Tide pools bridge", 57, 13, "East footbridge approach"),
    ),
    "Town": (
        MapLandmark("Town square", 32, 62, "Central brick plaza near Pierre's"),
        MapLandmark("Saloon plaza", 45, 72, "Outside the Stardrop Saloon"),
        MapLandmark("River bridge", 86, 67, "East bridge toward Museum & Blacksmith"),
        MapLandmark("Community Center path", 53, 24, "Upper path below Community Center"),
        MapLandmark("Graveyard entrance", 47, 88, "South town near graveyard & manor"),
    ),
    "Forest": (
        MapLandmark("North farm path", 68, 20, "Clear path below Farm exit"),
        MapLandmark("Marnie's ranch yard", 90, 20, "Open yard outside ranch"),
        MapLandmark("Lake shore", 70, 50, "Central Cindersap lake bank"),
        MapLandmark("Wizard tower clearing", 6, 28, "West clearing below Wizard's tower"),
        MapLandmark("Hat mouse clearing", 34, 96, "South forest meadow"),
    ),
    "Mountain": (
        MapLandmark("Carpenter's shop yard", 16, 28, "Outside Robin's shop"),
        MapLandmark("Mountain lake shore", 55, 31, "Lakeside clearing"),
        MapLandmark("Mines bridge", 48, 24, "Path toward Mines entrance"),
        MapLandmark("Quarry bridge", 89, 26, "East stone bridge"),
        MapLandmark("Linus's campfire", 29, 8, "Upper ridge beside Linus's tent"),
    ),
    "Saloon": (
        MapLandmark("Main bar floor", 16, 18, "In front of Gus's bar counter"),
        MapLandmark("Dining tables", 24, 18, "Central seating hall"),
        MapLandmark("Arcade corner", 35, 19, "East game & jukebox lounge"),
        MapLandmark("Back lounge", 11, 10, "Quiet northwest room"),
    ),
    "SeedShop": (
        MapLandmark("Shop floor", 10, 20, "Main store aisles"),
        MapLandmark("Counter front", 6, 19, "In front of Pierre's counter"),
        MapLandmark("Living room", 26, 17, "Family living area"),
        MapLandmark("Shrine room", 37, 20, "East shrine alcove"),
    ),
    "BusStop": (
        MapLandmark("Bus platform", 14, 18, "Beside Pam's bus stop"),
        MapLandmark("Road to town", 35, 23, "East road toward Pelican Town"),
        MapLandmark("Farm entrance", 10, 23, "West path from Farm"),
    ),
    "Backwoods": (
        MapLandmark("Central path", 24, 16, "Wooded path clearing"),
        MapLandmark("North path to Mountain", 42, 14, "Eastward exit to Mountain"),
        MapLandmark("South path to Farm", 14, 30, "Lower approach toward Farm"),
    ),
    "Railroad": (
        MapLandmark("Train platform", 28, 42, "South platform beside tracks"),
        MapLandmark("Spa courtyard", 10, 57, "Outside BathHouse entrance"),
        MapLandmark("Summit path", 33, 11, "North path toward Summit"),
    ),
    "Woods": (
        MapLandmark("Forest clearing", 28, 16, "Central Secret Woods grove"),
        MapLandmark("Old Master Cannoli statue", 10, 8, "Northwest mossy shrine"),
        MapLandmark("Pond bank", 23, 23, "Southern pond edge"),
    ),
    "Desert": (
        MapLandmark("Bus dropoff", 18, 28, "Arrival road in Calico Desert"),
        MapLandmark("Oasis plaza", 8, 44, "Outside Sandy's Oasis"),
        MapLandmark("Trader booth", 42, 26, "Desert Trader awning"),
        MapLandmark("Three pillars", 38, 12, "Northeast ancient pillars"),
    ),
    "Farm": (
        MapLandmark("Farmhouse porch", 64, 15, "Directly outside farmhouse door"),
        MapLandmark("Shipping bin area", 71, 15, "East yard beside shipping bin"),
        MapLandmark("Bus stop exit", 77, 16, "East road toward Bus Stop"),
        MapLandmark("South forest path", 41, 60, "South exit to Cindersap Forest"),
    ),
    "FarmHouse": (
        MapLandmark("Entry floor", 6, 7, "Inside front doorway"),
        MapLandmark("Center room", 5, 5, "Middle of starter farmhouse"),
        MapLandmark("Bedside", 9, 8, "Near starter bed"),
    ),
    "IslandSouth": (
        MapLandmark("Beach docks", 20, 35, "Boat arrival dock"),
        MapLandmark("Resort plaza", 20, 20, "Central Ginger Island beach"),
        MapLandmark("North path", 17, 6, "Path toward Island North"),
    ),
    "IslandWest": (
        MapLandmark("Farmhouse yard", 76, 40, "Outside Ginger Island farmhouse"),
        MapLandmark("South beach", 65, 80, "Tidepool shoreline"),
        MapLandmark("Tiger slime grove", 40, 25, "Northwest clearing"),
    ),
    "IslandNorth": (
        MapLandmark("Dig site bridge", 36, 47, "Central island canyon"),
        MapLandmark("Volcano entrance", 40, 24, "Approach to Volcano Dungeon"),
        MapLandmark("Island Trader", 36, 72, "Southern trade hut"),
    ),
    "IslandEast": (
        MapLandmark("Jungle center", 21, 29, "Tropical jungle clearing"),
        MapLandmark("Leo's hut path", 22, 14, "North path to Leo's hut"),
    ),
    "CommunityCenter": (
        MapLandmark("Main hall", 32, 16, "Central Community Center foyer"),
        MapLandmark("Crafts room", 14, 20, "Southwest crafts area"),
        MapLandmark("Pantry", 14, 7, "Northwest kitchen/pantry"),
        MapLandmark("Bulletin board", 45, 14, "East hall"),
    ),
    "ArchaeologyHouse": (
        MapLandmark("Library entrance", 14, 11, "Front lobby near Gunther"),
        MapLandmark("Reading tables", 27, 10, "Quiet bookshelf aisles"),
        MapLandmark("Gallery floor", 39, 14, "East exhibit wing"),
    ),
    "ScienceHouse": (
        MapLandmark("Shop entrance", 8, 20, "Robin's carpenter counter"),
        MapLandmark("Demetrius's lab", 22, 20, "East research workbench"),
        MapLandmark("Kitchen", 29, 10, "Upper living room"),
    ),
    "WizardHouse": (
        MapLandmark("Tower main floor", 8, 17, "Center of Wizard's tower"),
        MapLandmark("Cauldron area", 4, 17, "West alchemy nook"),
        MapLandmark("Study alcove", 8, 11, "North bookshelves"),
    ),
    "Sewer": (
        MapLandmark("Krobus's shop", 31, 18, "East alcove near Krobus"),
        MapLandmark("Central grate", 16, 18, "Main sewer walkway"),
        MapLandmark("Statue of Uncertainty", 8, 21, "West statue nook"),
    ),
    "Mine": (
        MapLandmark("Cavern entrance", 18, 10, "Main foyer near ladder"),
        MapLandmark("Dwarf tunnel", 43, 8, "East alcove"),
        MapLandmark("Elevator platform", 23, 6, "North elevator landing"),
    ),
    "Summit": (
        MapLandmark("Overlook bench", 10, 13, "Scenic cliffside vista"),
        MapLandmark("Path entrance", 10, 25, "Southern path up from Railroad"),
    ),
}

# Complete 18-map Stardew Valley 1.6.15 festival offline reference table (verified against live tBINs).
# Format: map_id -> (width, height, is_outdoors, default_tile, walkable_bbox)
_RAW_FESTIVAL_SPECS: dict[str, tuple[int, int, bool, tuple[int, int], tuple[int, int, int, int]]] = {
    "Town-EggFestival": (130, 110, True, (32, 62), (0, 0, 129, 109)),
    "Town-EggFestival2": (130, 110, True, (32, 62), (0, 0, 129, 109)),
    "Forest-FlowerFestival": (100, 50, True, (15, 25), (0, 0, 99, 43)),
    "Forest-FlowerFestival2": (100, 50, True, (15, 25), (0, 0, 99, 43)),
    "Beach-Luau": (104, 50, True, (30, 18), (0, 0, 93, 40)),
    "Beach-Luau2": (104, 50, True, (30, 18), (0, 0, 93, 40)),
    "Beach-Jellies": (104, 50, True, (30, 18), (0, 0, 93, 40)),
    "Beach-Jellies2": (104, 50, True, (30, 18), (0, 0, 93, 40)),
    "Town-Fair": (130, 110, True, (32, 62), (0, 0, 129, 109)),
    "Town-Fair2": (130, 110, True, (32, 62), (0, 0, 129, 109)),
    "Town-Halloween": (130, 110, True, (32, 62), (0, 0, 129, 109)),
    "Town-Halloween2": (130, 110, True, (32, 62), (0, 0, 129, 109)),
    "Forest-IceFestival": (120, 120, True, (68, 20), (0, 0, 119, 109)),
    "Forest-IceFestival2": (120, 120, True, (68, 20), (0, 0, 119, 109)),
    "Town-Christmas": (130, 110, True, (32, 62), (0, 0, 129, 109)),
    "Town-Christmas2": (130, 110, True, (32, 62), (0, 0, 129, 109)),
    "Beach-NightMarket": (104, 50, True, (30, 18), (0, 0, 93, 41)),
    "Desert-Festival": (50, 72, True, (26, 26), (0, 4, 49, 71)),
}

VANILLA_MAP_REFERENCES: MappingProxyType[str, MapReference] = MappingProxyType({
    loc_id: MapReference(
        id=loc_id,
        width=w,
        height=h,
        is_outdoors=is_outdoors,
        default_tile=default_tile,
        walkable_regions=(MapRegion("Walkable bounds", bbox[0], bbox[1], bbox[2], bbox[3]),),
        landmarks=_CURATED_LANDMARKS.get(loc_id, ()),
    )
    for loc_id, (w, h, is_outdoors, default_tile, bbox) in _RAW_VANILLA_SPECS.items()
})

FESTIVAL_MAP_REFERENCES: MappingProxyType[str, MapReference] = MappingProxyType({
    map_id: MapReference(
        id=map_id,
        width=w,
        height=h,
        is_outdoors=is_outdoors,
        default_tile=default_tile,
        walkable_regions=(MapRegion("Walkable bounds", bbox[0], bbox[1], bbox[2], bbox[3]),),
    )
    for map_id, (w, h, is_outdoors, default_tile, bbox) in _RAW_FESTIVAL_SPECS.items()
})

DEFAULT_VANILLA_TILES: MappingProxyType[str, tuple[int, int]] = MappingProxyType({
    loc_id: ref.default_tile for loc_id, ref in VANILLA_MAP_REFERENCES.items()
})


def _lookup_offline_reference(location: str) -> MapReference | None:
    ref = VANILLA_MAP_REFERENCES.get(location) or FESTIVAL_MAP_REFERENCES.get(location)
    if ref is not None:
        return ref
    alias = VANILLA_MAP_ASSET_ALIASES.get(location)
    if alias is not None:
        return VANILLA_MAP_REFERENCES.get(alias) or FESTIVAL_MAP_REFERENCES.get(alias)
    return None


def clear_geometry_cache() -> None:
    _TBIN_CACHE.clear()
    _TMX_CACHE.clear()


def _remember_lru(cache: OrderedDict[tuple[Any, ...], dict[str, Any]], key: tuple[Any, ...], value: dict[str, Any]) -> None:
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > _CACHE_LIMIT:
        cache.popitem(last=False)


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ("t", "true", "1", "yes")


def _extract_warp_doors(warp_prop: Any, width: int, height: int) -> set[tuple[int, int]]:
    doors: set[tuple[int, int]] = set()
    if not warp_prop:
        return doors
    tokens = str(warp_prop).split()
    for i in range(0, len(tokens) - 4, 5):
        try:
            wx, wy = int(tokens[i]), int(tokens[i + 1])
        except ValueError:
            continue
        if 0 <= wx < width and 0 <= wy < height:
            doors.add((wx, wy))
        elif 0 <= wx < width and wy in (-1, height):
            doors.add((wx, 0 if wy < 0 else height - 1))
        elif 0 <= wy < height and wx in (-1, width):
            doors.add((0 if wx < 0 else width - 1, wy))
    return doors


def _load_tbin_geometry(location: str, game_root: str | Path) -> MapGeometry | None:
    try:
        root = content_root(game_root)
        asset_name = VANILLA_MAP_ASSET_ALIASES.get(location, location)
        path = asset_path(root, "Maps/" + asset_name)
        key = stat_key(root, path)
    except (XnbError, OSError, ValueError):
        return None

    cached = _TBIN_CACHE.get(key)
    if cached is not None:
        _TBIN_CACHE.move_to_end(key)
    else:
        try:
            data = parse_tbin(map_payload(_read_bounded(root, path, MAX_PACKED, None)))
            grid = extract_tbin_collision_grid(data)
        except (XnbError, OSError, ValueError):
            return None
        layers = data["layers"]
        width = max(layer["size"][0] for layer in layers)
        height = max(layer["size"][1] for layer in layers)
        props = {str(k).strip().lower(): v for k, v in data.get("properties", {}).items()}
        is_outdoors = _truthy(props.get("outdoors"))
        doors = _extract_warp_doors(props.get("warp"), width, height)
        for layer in layers:
            if not layer["name"].lower().startswith("buildings"):
                continue
            for x, y, (_sheet_id, _index, _blend, tile_props) in layer["tiles"]:
                if not (0 <= x < width and 0 <= y < height):
                    continue
                for k, v in tile_props.items():
                    if str(k).strip().lower() == "action":
                        action_val = str(v or "").strip().lower()
                        if action_val.startswith(("door", "warp", "lockeddoorwarp", "enter")):
                            doors.add((x, y))
        cached = {
            "width": width,
            "height": height,
            "is_outdoors": is_outdoors,
            "collision_grid": grid,
            "door_tiles": frozenset(doors),
        }
        _remember_lru(_TBIN_CACHE, key, cached)

    ref = _lookup_offline_reference(location)
    width = cached["width"]
    height = cached["height"]
    grid = cached["collision_grid"]
    geom = MapGeometry(
        location_id=location,
        map_kind="vanilla",
        width=width,
        height=height,
        is_outdoors=cached["is_outdoors"],
        source="Stardew Valley game map",
        source_tier=1,
        default_tile=ref.default_tile if ref is not None else (width // 2, height // 2),
        collision_grid=grid,
        door_tiles=cached["door_tiles"],
        landmarks=ref.landmarks if ref is not None else (),
        walkable_regions=ref.walkable_regions if ref is not None else (),
    )
    # Guarantee default_tile is walkable on the live map
    dx, dy = geom.default_tile
    if not geom.is_walkable(dx, dy):
        near = geom.nearest_walkable(dx, dy, max_radius=max(width, height))
        if near is not None:
            geom = MapGeometry(
                location_id=geom.location_id,
                map_kind=geom.map_kind,
                width=geom.width,
                height=geom.height,
                is_outdoors=geom.is_outdoors,
                source=geom.source,
                source_tier=geom.source_tier,
                default_tile=near,
                collision_grid=geom.collision_grid,
                door_tiles=geom.door_tiles,
                landmarks=geom.landmarks,
                walkable_regions=geom.walkable_regions,
            )
    return geom


def _load_tmx_geometry(tmx_path: Path, location_id: str, map_kind: MapKind) -> MapGeometry | None:
    try:
        resolved = tmx_path.expanduser().resolve()
        st = resolved.stat()
        key = (str(resolved), st.st_size, st.st_mtime_ns)
    except OSError:
        return None

    cached = _TMX_CACHE.get(key)
    if cached is not None:
        _TMX_CACHE.move_to_end(key)
    else:
        try:
            _tmx_root, width, height, _tile_w, is_outdoors, tilesets, layer_nodes, layer_names = _parse_tmx_document(resolved)
            decoded_layers = [
                (name, layer_el, _decode_layer_gids(layer_el, width, height))
                for name, layer_el in zip(layer_names, layer_nodes)
            ]
            grid = _extract_tmx_collision_grid(width, height, tilesets, decoded_layers)
            # Extract map Warp property from root element without re-reading XML
            import xml.etree.ElementTree as ET
            map_root = ET.fromstring(resolved.read_bytes())
            map_props = _parse_properties(map_root)
            doors = _extract_warp_doors(map_props.get("warp"), width, height)
        except (TmxPreviewError, OSError, ValueError):
            return None
        cached = {
            "width": width,
            "height": height,
            "is_outdoors": is_outdoors,
            "collision_grid": grid,
            "door_tiles": frozenset(doors),
        }
        _remember_lru(_TMX_CACHE, key, cached)

    width = cached["width"]
    height = cached["height"]
    center = (max(0, width // 2), max(0, height // 2))
    geom = MapGeometry(
        location_id=location_id,
        map_kind=map_kind,
        width=width,
        height=height,
        is_outdoors=cached["is_outdoors"],
        source="Project TMX",
        source_tier=2,
        default_tile=center,
        collision_grid=cached["collision_grid"],
        door_tiles=cached["door_tiles"],
    )
    if not geom.is_walkable(*center):
        near = geom.nearest_walkable(*center, max_radius=max(width, height))
        if near is not None:
            geom = MapGeometry(
                location_id=geom.location_id,
                map_kind=geom.map_kind,
                width=geom.width,
                height=geom.height,
                is_outdoors=geom.is_outdoors,
                source=geom.source,
                source_tier=geom.source_tier,
                default_tile=near,
                collision_grid=geom.collision_grid,
                door_tiles=geom.door_tiles,
            )
    return geom


def _load_interior_geometry(location_id: str, row: dict[str, Any]) -> MapGeometry:
    interior = row.get("interior")
    if isinstance(interior, dict) and isinstance(interior.get("rooms"), list) and interior["rooms"]:
        width = int(interior.get("width") or 24)
        height = int(interior.get("height") or 20)
        floor = shell_floor_cells(interior) - partition_cells(interior)

        # Subtract solid floor furniture footprints (keep rugs & wall decorations walkable)
        catalog_by_id = {
            item["id"]: item
            for item in (interior.get("catalog") or ())
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        }
        blocked: set[tuple[int, int]] = set()
        for placed in interior.get("furniture") or ():
            if not isinstance(placed, dict):
                continue
            defn = catalog_by_id.get(placed.get("item_id", ""))
            if defn is None:
                continue
            kind = str(defn.get("kind") or "").strip().lower()
            if kind == "rug" or kind in WALL_FURNITURE:
                continue
            try:
                _ = interior_footprint(defn, int(placed.get("rotation", 0)))
                blocked.update(placement_cells(placed, defn))
            except (ValueError, KeyError, TypeError):
                continue

        walkable = floor - blocked
        grid = bytearray([COLLISION_SOLID] * (width * height))
        for x, y in walkable:
            if 0 <= x < width and 0 <= y < height:
                grid[y * width + x] = COLLISION_PASSABLE

        doors: set[tuple[int, int]] = set()
        doorway = interior.get("doorway")
        if isinstance(doorway, (list, tuple)) and len(doorway) == 2:
            doors.add((int(doorway[0]), int(doorway[1])))
        entry = interior.get("entry")
        default_tile = (max(1, width // 2), max(1, height // 2))
        if isinstance(entry, (list, tuple)) and len(entry) == 2:
            ex, ey = int(entry[0]), int(entry[1])
            doors.add((ex, ey))
            if (ex, ey) in walkable:
                default_tile = (ex, ey)
        if default_tile not in walkable and walkable:
            cx, cy = default_tile
            default_tile = min(walkable, key=lambda pt: (pt[0] - cx) ** 2 + (pt[1] - cy) ** 2)

        landmarks: list[MapLandmark] = []
        regions: list[MapRegion] = []
        for room in interior.get("rooms", []):
            if not isinstance(room, dict) or not room.get("enabled", True):
                continue
            rx, ry = int(room.get("x", 0)), int(room.get("y", 0))
            rw, rh = int(room.get("width", 1)), int(room.get("height", 1))
            rname = str(room.get("name") or room.get("id") or "Room")
            regions.append(MapRegion(rname, rx, ry, rx + rw - 1, ry + rh - 1))
            rcx, rcy = rx + rw // 2, ry + rh // 2
            if (rcx, rcy) in walkable:
                landmarks.append(MapLandmark(rname, rcx, rcy, "Interior room center"))
            else:
                room_walk = [pt for pt in walkable if rx <= pt[0] < rx + rw and ry <= pt[1] < ry + rh]
                if room_walk:
                    best_pt = min(room_walk, key=lambda pt: (pt[0] - rcx) ** 2 + (pt[1] - rcy) ** 2)
                    landmarks.append(MapLandmark(rname, best_pt[0], best_pt[1], "Interior room"))

        return MapGeometry(
            location_id=location_id,
            map_kind="world_location",
            width=width,
            height=height,
            is_outdoors=False,
            source="Home interior",
            source_tier=3,
            default_tile=default_tile,
            collision_grid=bytes(grid),
            door_tiles=frozenset(doors),
            landmarks=tuple(landmarks),
            walkable_regions=tuple(regions),
        )

    width = int(interior.get("width", 24)) if isinstance(interior, dict) else 24
    height = int(interior.get("height", 20)) if isinstance(interior, dict) else 20
    return MapGeometry(
        location_id=location_id,
        map_kind="world_location",
        width=max(2, width),
        height=max(2, height),
        is_outdoors=False,
        source="Offline reference",
        source_tier=4,
        default_tile=(max(1, width // 2), max(1, height // 2)),
        walkable_regions=(MapRegion("Interior bounds", 1, 1, max(1, width - 2), max(1, height - 2)),),
    )


def _find_world_location(document: dict[str, Any] | None, target: str) -> dict[str, Any] | None:
    if not isinstance(document, dict):
        return None
    world = document.get("world")
    if not isinstance(world, dict):
        return None
    rows = [row for row in (world.get("locations") or ()) if isinstance(row, dict)]
    if not rows:
        return None

    # 1. Exact internal_name match
    for row in rows:
        if row.get("internal_name") == target:
            return row

    # 2. Exact exported_location_id match when character metadata is present
    character = document.get("character")
    if isinstance(character, dict):
        for row in rows:
            if row.get("internal_name"):
                try:
                    if exported_location_id(row, character) == target:
                        return row
                except (KeyError, TypeError, ValueError):
                    continue

    # 3. Exact record id match
    for row in rows:
        if row.get("id") == target:
            return row

    # 4. Prefixed exported location ID suffix match (e.g. MeetCute_<hash>_<name>, Pixelheart_<hash>_<name>)
    # Never hijack known vanilla/festival location IDs (e.g. BathHouse_Pool).
    if (
        target in VANILLA_MAP_REFERENCES
        or target in FESTIVAL_MAP_REFERENCES
        or target in VANILLA_MAP_ASSET_ALIASES
        or target in LOCATIONS_BY_ID
    ):
        return None

    prefixed_match = _PREFIXED_WORLD_LOC_RE.fullmatch(target)
    if prefixed_match:
        suffix = prefixed_match.group(1)
        for row in rows:
            if row.get("internal_name") == suffix:
                return row

    named_rows = sorted(
        (row for row in rows if isinstance(row.get("internal_name"), str) and row["internal_name"]),
        key=lambda r: len(r["internal_name"]),
        reverse=True,
    )
    for row in named_rows:
        iname = row["internal_name"]
        needle = f"_{iname}"
        if target.endswith(needle):
            prefix = target[: -len(needle)]
            if _MOD_PREFIX_RE.fullmatch(prefix):
                return row
    return None


def _find_cutscene_map(document: dict[str, Any] | None, target: str):
    if not isinstance(document, dict) or document.get("event_assets") is None:
        return None
    try:
        pack = parse_event_assets(document.get("event_assets"))
    except (EventAssetError, ValueError, TypeError):
        return None
    return pack.get_cutscene_map(target)


def resolve_map_geometry(
    location: str,
    *,
    map_kind: MapKind | None = None,
    document: dict[str, Any] | None = None,
    project_file: str | Path | None = None,
    game_root: str | Path | None = None,
    season: str = "spring",
) -> MapGeometry:
    """Resolve map geometry across Tiers 1–4 without touching Qt or PNG textures."""
    _ = season  # Reserved for seasonal context metadata; tBIN collision is season-invariant.
    if not isinstance(location, str) or not location.strip():
        raise MapGeometryError("Give a nonempty location ID to inspect.")
    target = location.strip()

    effective_kind: MapKind
    if map_kind is not None:
        if map_kind not in ("vanilla", "world_location", "cutscene_map"):
            raise MapGeometryError("Choose map_kind from vanilla, world_location, or cutscene_map.")
        effective_kind = map_kind
    else:
        if _find_cutscene_map(document, target) is not None:
            effective_kind = "cutscene_map"
        elif _find_world_location(document, target) is not None:
            effective_kind = "world_location"
        else:
            effective_kind = "vanilla"

    # Tier 2 (or offline CutsceneMap bounds)
    if effective_kind == "cutscene_map":
        cm = _find_cutscene_map(document, target)
        if cm is None:
            raise MapGeometryError(f"Unknown cutscene_map '{target}'.")
        if cm.tmx_ref and project_file is not None:
            try:
                tmx_path = resolve_event_asset_path(cm.tmx_ref, project_path(project_file).parent)
            except EventAssetError:
                tmx_path = None
            if tmx_path is not None and tmx_path.is_file():
                tmx_geom = _load_tmx_geometry(tmx_path, cm.id, "cutscene_map")
                if tmx_geom is not None:
                    return tmx_geom
        w, h = max(1, cm.width), max(1, cm.height)
        x1 = 1 if w >= 3 else 0
        y1 = 1 if h >= 3 else 0
        x2 = w - 2 if w >= 3 else w - 1
        y2 = h - 2 if h >= 3 else h - 1
        return MapGeometry(
            location_id=cm.id,
            map_kind="cutscene_map",
            width=w,
            height=h,
            is_outdoors=cm.is_outdoors,
            source="Offline reference",
            source_tier=4,
            default_tile=(max(0, w // 2), max(0, h // 2)),
            walkable_regions=(MapRegion(f"{cm.name or cm.slug} bounds", x1, y1, x2, y2),),
        )

    # Tier 3: Custom world interior (or custom TMX if supplied on world location)
    if effective_kind == "world_location":
        row = _find_world_location(document, target)
        if row is None:
            raise MapGeometryError(f"Unknown world_location '{target}'.")
        if row.get("interior") is None and row.get("map_asset") and project_file is not None:
            candidate = project_path(project_file).parent / str(row["map_asset"])
            if candidate.is_file() and candidate.suffix.lower() == ".tmx":
                tmx_geom = _load_tmx_geometry(candidate, target, "world_location")
                if tmx_geom is not None:
                    return tmx_geom
        return _load_interior_geometry(target, row)

    # Tier 1: Live Stardew Valley tBIN
    if game_root:
        live = _load_tbin_geometry(target, game_root)
        if live is not None:
            return live

    # Tier 4: Complete 73-map vanilla + 18-map festival offline reference tables
    ref = _lookup_offline_reference(target)
    if ref is not None:
        return MapGeometry(
            location_id=target,
            map_kind="vanilla",
            width=ref.width,
            height=ref.height,
            is_outdoors=ref.is_outdoors,
            source="Offline reference",
            source_tier=4,
            default_tile=ref.default_tile,
            collision_grid=None,
            landmarks=ref.landmarks,
            walkable_regions=ref.walkable_regions,
        )

    if target in LOCATIONS_BY_ID:
        return MapGeometry(
            location_id=target,
            map_kind="vanilla",
            width=30,
            height=24,
            is_outdoors=False,
            source="Offline reference",
            source_tier=4,
            default_tile=(10, 10),
        )
    raise MapGeometryError(f"Unknown place '{target}'. Use list_places to see valid Stardew locations.")


def check_tile(
    geometry: MapGeometry,
    x: int,
    y: int,
    *,
    allow_water: bool = False,
    search_radius: int = 5,
) -> TileCheckResult:
    status = geometry.tile_status(x, y)
    walkable = status == "walkable" or (allow_water and status == "water")
    nearest = None if walkable else geometry.nearest_walkable(x, y, max_radius=search_radius, allow_water=allow_water)
    return TileCheckResult(x=x, y=y, status=status, walkable=walkable, nearest_walkable=nearest)


def _orthogonal_segment_cells(x0: int, y0: int, x1: int, y1: int, *, horizontal_first: bool = True) -> list[tuple[int, int]]:
    cells: list[tuple[int, int]] = [(x0, y0)]
    cx, cy = x0, y0

    def step_x() -> None:
        nonlocal cx
        if cx != x1:
            dx = 1 if x1 > cx else -1
            while cx != x1:
                cx += dx
                cells.append((cx, cy))

    def step_y() -> None:
        nonlocal cy
        if cy != y1:
            dy = 1 if y1 > cy else -1
            while cy != y1:
                cy += dy
                cells.append((cx, cy))

    if horizontal_first:
        step_x()
        step_y()
    else:
        step_y()
        step_x()
    return cells


def check_path(
    geometry: MapGeometry,
    points: Sequence[tuple[int, int]],
    *,
    allow_water: bool = False,
) -> PathCheckResult:
    """Validate ordered waypoints cell-by-cell along straight & L-shaped orthogonal legs."""
    if not points:
        return PathCheckResult(ok=True, cells_checked=0)
    if len(points) == 1:
        res = check_tile(geometry, points[0][0], points[0][1], allow_water=allow_water)
        suggestions = (res.nearest_walkable,) if (not res.walkable and res.nearest_walkable) else ()
        return PathCheckResult(
            ok=res.walkable,
            cells_checked=1,
            blocked_cells=() if res.walkable else (res,),
            suggested_waypoints=suggestions,
        )

    blocked: list[TileCheckResult] = []
    seen_blocked: set[tuple[int, int]] = set()
    suggestions: list[tuple[int, int]] = []
    total_checked = 0

    for idx in range(len(points) - 1):
        (x0, y0), (x1, y1) = points[idx], points[idx + 1]
        leg_hv = _orthogonal_segment_cells(x0, y0, x1, y1, horizontal_first=True)
        hv_bad = [pt for pt in leg_hv if not geometry.is_walkable(pt[0], pt[1], allow_water=allow_water)]
        chosen_leg = leg_hv
        chosen_bad = hv_bad
        # If an L-shaped leg is blocked going horizontal-first, check vertical-first too.
        if hv_bad and x0 != x1 and y0 != y1:
            leg_vh = _orthogonal_segment_cells(x0, y0, x1, y1, horizontal_first=False)
            vh_bad = [pt for pt in leg_vh if not geometry.is_walkable(pt[0], pt[1], allow_water=allow_water)]
            if len(vh_bad) < len(hv_bad):
                chosen_leg = leg_vh
                chosen_bad = vh_bad
        total_checked += len(chosen_leg)
        for bx, by in chosen_bad:
            if (bx, by) in seen_blocked:
                continue
            seen_blocked.add((bx, by))
            res = check_tile(geometry, bx, by, allow_water=allow_water)
            blocked.append(res)
            if res.nearest_walkable and res.nearest_walkable not in suggestions:
                suggestions.append(res.nearest_walkable)

    return PathCheckResult(
        ok=not blocked,
        cells_checked=total_checked,
        blocked_cells=tuple(blocked),
        suggested_waypoints=tuple(suggestions[:6]),
    )


def render_ascii_slice(
    geometry: MapGeometry,
    center_x: int | None = None,
    center_y: int | None = None,
    *,
    width: int = 25,
    height: int = 15,
    markers: dict[tuple[int, int], str] | None = None,
) -> str:
    """Render a compact ASCII walkability grid (`.` passable, `#` solid, `~` water, `D` door)."""
    cx = geometry.default_tile[0] if center_x is None else center_x
    cy = geometry.default_tile[1] if center_y is None else center_y
    cx = max(0, min(geometry.width - 1, cx))
    cy = max(0, min(geometry.height - 1, cy))

    slice_w = min(width, geometry.width)
    slice_h = min(height, geometry.height)
    x0 = max(0, min(geometry.width - slice_w, cx - slice_w // 2))
    y0 = max(0, min(geometry.height - slice_h, cy - slice_h // 2))
    x1 = x0 + slice_w - 1
    y1 = y0 + slice_h - 1

    lines = [
        f"ASCII map slice x={x0}..{x1}, y={y0}..{y1} (. walkable, # solid, ~ water, D door/warp):"
    ]
    marker_map = markers or {}
    for y in range(y0, y1 + 1):
        row_chars: list[str] = []
        for x in range(x0, x1 + 1):
            if (x, y) in marker_map:
                row_chars.append(marker_map[(x, y)][0])
            elif (x, y) in geometry.door_tiles:
                row_chars.append("D")
            else:
                st = geometry.tile_status(x, y)
                if st == "walkable":
                    row_chars.append(".")
                elif st == "water":
                    row_chars.append("~")
                else:
                    row_chars.append("#")
        lines.append(f"y={y:3d} | {''.join(row_chars)}")
    return "\n".join(lines)


def _format_suggestion(geometry: MapGeometry, res: TileCheckResult) -> str:
    suggestion = res.nearest_walkable or geometry.default_tile
    return f"nearest walkable: ({suggestion[0]}, {suggestion[1]})"


def validate_coordinates(
    geometry: MapGeometry,
    *,
    actors: Sequence[Any] = (),
    props: Sequence[Any] = (),
    walks: Sequence[tuple[str, Sequence[tuple[int, int]], bool]] = (),
    warps: Sequence[tuple[str, int, int, bool]] = (),
) -> list[str]:
    """Return advisory walkability warnings with nearest walkable tile suggestions.

    Never warns on offstage actors (`offstage=True` or `(-100, -100)`) or
    swimming actors placed on water.
    """
    warnings: list[str] = []

    for actor in actors:
        offstage = bool(getattr(actor, "offstage", False))
        x, y = int(getattr(actor, "x", 0)), int(getattr(actor, "y", 0))
        if offstage or (x <= -100 and y <= -100):
            continue
        swimming = bool(getattr(actor, "swimming", False))
        aid = str(getattr(actor, "actor_id", "$npc"))
        res = check_tile(geometry, x, y, allow_water=swimming)
        if not res.walkable:
            warnings.append(
                f"Walkability warning: actor '{aid}' at ({x}, {y}) on {geometry.location_id} is {res.status} "
                f"({_format_suggestion(geometry, res)})."
            )

    for prop in props:
        px = int(round(float(getattr(prop, "x", 0))))
        py = int(round(float(getattr(prop, "y", 0))))
        pid = str(getattr(prop, "instance_id", "") or getattr(prop, "prop_asset_id", "") or "prop")
        res = check_tile(geometry, px, py)
        if not res.walkable:
            note = " (OK if resting on a table/counter)" if res.status == "solid" else ""
            warnings.append(
                f"Walkability warning: initial prop '{pid}' at ({px}, {py}) on {geometry.location_id} is {res.status}{note} "
                f"({_format_suggestion(geometry, res)})."
            )

    for actor_id, wx, wy, swimming in warps:
        if wx <= -100 and wy <= -100:
            continue
        res = check_tile(geometry, wx, wy, allow_water=swimming)
        if not res.walkable:
            warnings.append(
                f"Walkability warning: warp for '{actor_id}' to ({wx}, {wy}) on {geometry.location_id} is {res.status} "
                f"({_format_suggestion(geometry, res)})."
            )

    for actor_id, pts, swimming in walks:
        if not pts:
            continue
        p_res = check_path(geometry, pts, allow_water=swimming)
        if not p_res.ok:
            sample = p_res.blocked_cells[:3]
            details = ", ".join(f"({c.x},{c.y})={c.status}" for c in sample)
            more = f" (+{len(p_res.blocked_cells) - 3} more)" if len(p_res.blocked_cells) > 3 else ""
            sug = p_res.suggested_waypoints[0] if p_res.suggested_waypoints else geometry.default_tile
            warnings.append(
                f"Walkability warning: walk for '{actor_id}' on {geometry.location_id} crosses {details}{more} "
                f"(nearest walkable: ({sug[0]}, {sug[1]}))."
            )

    return warnings
