"""The picture of a place a routine stop or festival is at: a game map, a supplied map, or a Home room.

Nothing is substituted: a place without a map says why instead. Supports
seasonal tilesheets, Stardew 1.6 passive-festival map overlays (e.g.,
``Forest_FishingDerby``, ``Beach_SquidFest``, ``Island_Resort``), and returns
walkability ``collision_grid`` data when available.
"""
from __future__ import annotations

from collections.abc import Sequence
from types import MappingProxyType
from typing import Any

from .game_scene_assets import load_game_map
from .locations import location_name
from .map_geometry import VANILLA_MAP_ASSET_ALIASES
from .projects import project_path
from .scene_preview import load_scene_map
from .world import exported_location_id

# Stardew Valley 1.6.15 Maps/*.xnb filenames that differ from GameLocation IDs.
ROUTE_MAP_ASSET_ALIASES: MappingProxyType[str, str] = MappingProxyType({
    **VANILLA_MAP_ASSET_ALIASES,
    "Trailer_Big": "Trailer_big",
    "IslandSecret": "Island_Secret",
})


def resolve_route_map_asset(location: str) -> str:
    """Return the Stardew ``Maps/<asset>.xnb`` stem for a GameLocation ID."""
    return ROUTE_MAP_ASSET_ALIASES.get(location, location)


def _project_place(document, location):
    character = document.get("character", {}) if isinstance(document, dict) else {}
    for place in (document.get("world") or {}).get("locations", []) if isinstance(document, dict) else []:
        if isinstance(place, dict) and location in (place.get("internal_name"), exported_location_id(place, character)):
            return place
    return None


def load_route_map(
    document,
    project_file,
    location,
    *,
    game_root=None,
    export_root=None,
    max_map_size: int = 2048,
    season: str = "spring",
    overlay_maps: Sequence[Any] = (),
):
    """Return ``image``, ``foreground``, ``collision_grid``, ``map_size``, ``label``, and ``note``."""
    eff_season = season if season in ("spring", "summer", "fall", "winter") else "spring"
    result: dict[str, Any] = {
        "image": None,
        "foreground": None,
        "collision_grid": None,
        "map_size": None,
        "label": location or "",
        "note": "",
    }
    if not isinstance(location, str) or not location.strip():
        result["note"] = "Choose a place for this stop."
        return result

    place = _project_place(document, location)
    if place is not None and place.get("interior") and project_file:
        from .interiors import render_interior
        try:
            image = render_interior(place["interior"], project_path(project_file).parent)
        except (OSError, ValueError, TypeError) as exc:
            result.update(label=place.get("name") or location, note=f"This room can't be drawn yet: {exc}")
            return result
        result.update(
            image=image,
            map_size=(image.width // 16, image.height // 16),
            label=place.get("name") or location,
            note="Your Home design",
        )
        return result

    asset_location = resolve_route_map_asset(location) if place is None else location
    friendly_label = location_name(location) if place is None else (place.get("name") or location)

    # When passive-festival or resort map overlays are requested from a connected Stardew install,
    # load directly through load_game_map so tBIN tile-layer overlays merge cleanly before rasterization.
    if place is None and overlay_maps and game_root:
        try:
            loaded = load_game_map(
                game_root,
                asset_location,
                season=eff_season,
                maximum=max_map_size,
                overlay_maps=tuple(overlay_maps),
            )
            result.update(
                image=loaded.get("image"),
                foreground=loaded.get("foreground"),
                collision_grid=loaded.get("collision_grid"),
                map_size=loaded.get("map_size"),
                label=friendly_label,
                note=loaded.get("source") or "Stardew Valley game map",
            )
            return result
        except (OSError, ValueError, TypeError, RuntimeError):
            pass

    if place is None and asset_location != location and export_root:
        scene = load_scene_map(
            document,
            project_file,
            location,
            export_root=export_root,
            game_root=game_root,
            max_map_size=max_map_size,
            season=eff_season,
        )
        if scene["image"] is None:
            scene = load_scene_map(
                document,
                project_file,
                asset_location,
                export_root=export_root,
                game_root=game_root,
                max_map_size=max_map_size,
                season=eff_season,
            )
    else:
        scene = load_scene_map(
            document,
            project_file,
            asset_location,
            export_root=export_root,
            game_root=game_root,
            max_map_size=max_map_size,
            season=eff_season,
        )
    result.update(
        image=scene["image"],
        foreground=scene["foreground"],
        collision_grid=scene.get("collision_grid"),
        map_size=scene["map_size"],
        label=friendly_label if place is None else (scene["location_label"] or location),
    )
    if scene["image"] is not None:
        result["note"] = scene["source"]
    elif place is not None:
        result["note"] = "This place has no map to show yet."
    elif not (game_root or export_root):
        result["note"] = f"Connect your game to see {result['label']}."
    else:
        result["note"] = f"{result['label']} isn't in your game's maps. Mod places need their mod's map."
    return result
