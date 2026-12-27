"""Embed observed wall/floor patterns into a design's own immutable atlas.

The source library contains actual PNG crops resolved by the game. This module
only assembles those crops and applies their tile references; it supplies no
game artwork and does not guess texture coordinates from item IDs.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import io
from pathlib import Path

from PIL import Image

from .interior_furniture import FurnitureValidationError, _read_texture, validate_surface
from .interiors import InteriorError, normalize_interior
from .world import WorldError, _write_new_file, asset_path


MAX_SURFACES = 2048
MAX_ATLAS_PIXELS = 4096


def _cached_surfaces(value, tile_count):
    if not isinstance(value, list) or len(value) > MAX_SURFACES:
        raise InteriorError("Use a library with up to 2048 wall and floor patterns.")
    result, identities = [], set()
    for surface in value:
        if not isinstance(surface, dict):
            raise InteriorError("Each wall or floor pattern needs its tile references.")
        identity, kind = surface.get("id"), surface.get("kind")
        expected = (1, 3) if kind == "wall" else (2, 2) if kind == "floor" else None
        if (not isinstance(identity, str) or not identity or len(identity) > 260
                or identity in identities or expected is None
                or not identity.startswith("(WP)" if kind == "wall" else "(FL)")):
            raise InteriorError("Wall and floor patterns need unique installed item IDs.")
        identities.add(identity)
        if (type(surface.get("width")) is not int or type(surface.get("height")) is not int
                or (surface["width"], surface["height"]) != expected):
            raise InteriorError("Wallpaper patterns are 1 × 3 tiles; floors are 2 × 2 tiles.")
        tiles = surface.get("tiles")
        if (not isinstance(tiles, list) or len(tiles) != expected[0] * expected[1]
                or any(type(tile) is not int or not 0 <= tile < tile_count for tile in tiles)):
            raise InteriorError("A pattern tile is outside the design's tilesheet.")
        name, dependency = surface.get("name"), surface.get("dependency", "")
        if (not isinstance(name, str) or not name or len(name) > 256
                or not isinstance(dependency, str) or len(dependency) > 256):
            raise InteriorError("Patterns need a short name and an optional mod dependency.")
        result.append(deepcopy(surface))
    return result


def _pattern(surface):
    return {"width": surface["width"], "height": surface["height"],
            "tiles": list(surface["tiles"]), "surface_id": surface["id"]}


def _set_style(style, surface):
    kind, tiles = surface["kind"], surface["tiles"]
    style[kind + "_pattern"] = _pattern(surface)
    if kind == "wall":
        style.update(wall_top=tiles[0], wall_middle=tiles[1], wall_bottom=tiles[2])
    else:
        style["floor"] = tiles[0]


def stage_surface_library(data, surfaces, root):
    """Return a detached design with validated patterns embedded in its atlas.

    Existing tile indexes never change. New, distinct 16-pixel tiles append
    in row-major order. Home library atlases widen only when they would
    exceed the height limit. Custom sheets keep their original columns.
    Refreshing a surface ID preserves other library entries and the current
    appearance of applied patterns until the user picks the refreshed swatch.

    All validation and PNG generation finish before one content-addressed
    asset is written. Callers should pass their staging directory while a
    designer is open, and only accept the resulting design on Save.
    """
    candidate = normalize_interior(data)
    if not isinstance(surfaces, list) or len(surfaces) > MAX_SURFACES:
        raise InteriorError("Use a library with up to 2048 wall and floor patterns.")
    try:
        incoming = [validate_surface(surface) for surface in surfaces]
    except FurnitureValidationError as exc:
        raise InteriorError(str(exc)) from exc
    if len({surface["id"] for surface in incoming}) != len(incoming):
        raise InteriorError("The imported wall and floor patterns contain duplicate IDs.")
    atlas = candidate["atlas"]
    existing = _cached_surfaces(candidate.get("surfaces", []), atlas["tile_count"])
    merged = {surface["id"]: surface for surface in existing}
    if len(set(merged) | {surface["id"] for surface in incoming}) > MAX_SURFACES:
        raise InteriorError("Use a library with up to 2048 wall and floor patterns.")
    if not incoming:
        return candidate

    old_image = None
    columns = atlas["columns"] if atlas["asset"] else 8
    old_count = atlas["tile_count"] if atlas["asset"] else 0
    fingerprints, additions = {}, []
    try:
        if atlas["asset"]:
            _, old_image = _read_texture(asset_path(atlas["asset"], root))
            if (old_image.width != columns * 16 or old_image.height % 16
                    or old_image.width > MAX_ATLAS_PIXELS or old_image.height > MAX_ATLAS_PIXELS
                    or old_image.width * old_image.height // 256 != old_count):
                raise InteriorError("The design's tilesheet dimensions no longer match its tile references.")
            for tile in range(old_count):
                x, y = tile % columns * 16, tile // columns * 16
                with old_image.crop((x, y, x + 16, y + 16)) as image:
                    fingerprints.setdefault(hashlib.sha256(image.tobytes()).digest(), tile)

        from .interior_furniture import preview_surface
        for surface in incoming:
            indexes = []
            with preview_surface(surface, root) as image:
                width, height = image.width // 16, image.height // 16
                for y in range(height):
                    for x in range(width):
                        with image.crop((x * 16, y * 16, x * 16 + 16, y * 16 + 16)) as tile:
                            pixels = tile.tobytes()
                        digest = hashlib.sha256(pixels).digest()
                        index = fingerprints.get(digest)
                        if index is None:
                            index = old_count + len(additions)
                            fingerprints[digest] = index
                            additions.append(pixels)
                        indexes.append(index)
            merged[surface["id"]] = {
                "id": surface["id"], "name": surface["name"], "kind": surface["kind"],
                "width": width, "height": height, "tiles": indexes,
                "dependency": surface.get("dependency", ""),
            }
        candidate["surfaces"] = list(merged.values())
        if not additions:
            return normalize_interior(candidate)

        count = old_count + len(additions)
        limit = MAX_ATLAS_PIXELS // 16
        if count > columns * limit:
            library_art = existing or candidate.get("room_frame") or candidate.get("architecture_catalog")
            if old_image is not None and not library_art:
                raise InteriorError("These patterns would make the tilesheet taller than 4096 pixels. Import fewer patterns.")
            if count > limit * limit:
                raise InteriorError(f"These patterns exceed the {MAX_ATLAS_PIXELS} × {MAX_ATLAS_PIXELS} tilesheet limit. Import fewer patterns.")
            while count > columns * limit:
                columns = min(columns * 2, limit)
        rows = (count + columns - 1) // columns
        with Image.new("RGBA", (columns * 16, rows * 16)) as output:
            if old_image is not None and columns == atlas["columns"]:
                output.paste(old_image, (0, 0))
            elif old_image is not None:
                # Keep the same linear IDs for animations, trim and built-ins.
                for tile in range(old_count):
                    x, y = tile % atlas["columns"] * 16, tile // atlas["columns"] * 16
                    with old_image.crop((x, y, x + 16, y + 16)) as image:
                        output.paste(image, (tile % columns * 16, tile // columns * 16))
            for offset, pixels in enumerate(additions):
                tile = old_count + offset
                with Image.frombytes("RGBA", (16, 16), pixels) as image:
                    output.paste(image, (tile % columns * 16, tile // columns * 16))
            payload = io.BytesIO()
            output.save(payload, format="PNG")
        raw = payload.getvalue()
        reference = "world_assets/interior_surfaces/" + hashlib.sha256(raw).hexdigest() + ".png"
        candidate["atlas"] = {"asset": reference, "columns": columns, "tile_count": columns * rows}
        candidate = normalize_interior(candidate)
        _write_new_file(asset_path(reference, Path(root)), raw)
        return candidate
    except (FurnitureValidationError, WorldError, OSError, ValueError) as exc:
        if isinstance(exc, InteriorError):
            raise
        raise InteriorError(str(exc)) from exc
    finally:
        if old_image is not None:
            old_image.close()


def stage_room_frame(data, frame, root):
    """Append supplied structural edge art without changing any room finishes.

    Source rectangles come from the selected local library, independently of
    wallpaper IDs. Existing atlas indexes and applied patterns stay stable.
    The resulting frame is part of the same portable atlas as the surfaces.
    """
    from .interior_furniture import validate_room_frame
    candidate = normalize_interior(data)
    old_image = source = None
    try:
        frame = validate_room_frame(frame)
        _, source = _read_texture(asset_path(frame["preview_asset"], root))
        atlas = candidate["atlas"]
        columns = atlas["columns"] if atlas["asset"] else 8
        old_count = atlas["tile_count"] if atlas["asset"] else 0
        pixels, additions, indexes = {}, [], {}
        if atlas["asset"]:
            _, old_image = _read_texture(asset_path(atlas["asset"], root))
            if (old_image.width != columns * 16 or old_image.height % 16
                    or old_image.width > MAX_ATLAS_PIXELS or old_image.height > MAX_ATLAS_PIXELS
                    or old_image.width * old_image.height // 256 != old_count):
                raise InteriorError("The design's tilesheet dimensions no longer match its tile references.")
            for index in range(old_count):
                x, y = index % columns * 16, index // columns * 16
                with old_image.crop((x, y, x+16, y+16)) as tile:
                    pixels.setdefault(tile.tobytes(), index)
        for role, (x, y, width, height) in frame["tiles"].items():
            if x + width > source.width or y + height > source.height:
                raise InteriorError("A room frame tile extends beyond its PNG atlas.")
            with source.crop((x, y, x+width, y+height)) as tile:
                raw = tile.tobytes()
            index = pixels.get(raw)
            if index is None:
                index = old_count + len(additions)
                if (index // columns + 1) * 16 > MAX_ATLAS_PIXELS:
                    raise InteriorError("The room frame would make the tilesheet taller than 4096 pixels.")
                pixels[raw] = index
                additions.append(raw)
            indexes[role] = index
        candidate["room_frame"] = indexes
        if not additions:
            return normalize_interior(candidate)
        rows = (old_count + len(additions) + columns - 1) // columns
        with Image.new("RGBA", (columns * 16, rows * 16)) as output:
            if old_image is not None:
                output.paste(old_image, (0, 0))
            for offset, raw in enumerate(additions):
                index = old_count + offset
                with Image.frombytes("RGBA", (16, 16), raw) as tile:
                    output.paste(tile, (index % columns * 16, index // columns * 16))
            payload = io.BytesIO()
            output.save(payload, format="PNG")
        raw = payload.getvalue()
        reference = "world_assets/interior_surfaces/" + hashlib.sha256(raw).hexdigest() + ".png"
        candidate["atlas"] = {"asset": reference, "columns": columns, "tile_count": columns * rows}
        candidate = normalize_interior(candidate)
        _write_new_file(asset_path(reference, Path(root)), raw)
        return candidate
    except (FurnitureValidationError, WorldError, OSError, ValueError) as exc:
        if isinstance(exc, InteriorError):
            raise
        raise InteriorError(str(exc)) from exc
    finally:
        if old_image is not None:
            old_image.close()
        if source is not None:
            source.close()


def stage_partition_frame(data, root):
    """Keep portable timber artwork for older, one-tile slim dividers.

    Exterior frame tiles include a black outside half. A freestanding divider
    instead joins their two wood-facing halves. The resulting portable atlas
    is shared by previews and game maps; source frame and finish IDs stay fixed.
    Explicit divider art supplied by a library always takes precedence. Room
    walls use the unmodified exterior frame around a cutaway cavity instead.
    """
    from .interior_furniture import ROOM_FRAME_PARTITIONS
    candidate = normalize_interior(data)
    frame = candidate.get("room_frame", {})
    if (candidate["kind"] != "residence" or not frame
            or set(ROOM_FRAME_PARTITIONS) <= frame.keys()):
        return candidate
    atlas = candidate["atlas"]
    _, source = _read_texture(asset_path(atlas["asset"], root))
    try:
        columns, count = atlas["columns"], atlas["tile_count"]
        if source.width != columns * 16 or source.height * source.width // 256 != count:
            raise InteriorError("The design's tilesheet no longer matches its tile references.")
        def crop(role):
            tile = frame[role]
            x, y = tile % columns * 16, tile // columns * 16
            return source.crop((x, y, x+16, y+16))
        with crop("right") as right, crop("left") as left, Image.new("RGBA", (16, 16)) as beam:
            with right.crop((0, 0, 8, 16)) as half:
                beam.paste(half, (0, 0))
            with left.crop((8, 0, 16, 16)) as half:
                beam.paste(half, (8, 0))
            with beam.transpose(Image.Transpose.ROTATE_90) as cap:
                additions = {"partition_vertical": beam.tobytes(), "partition_cap": cap.tobytes()}
        existing = {}
        for index in range(count):
            x, y = index % columns * 16, index // columns * 16
            with source.crop((x, y, x+16, y+16)) as tile:
                existing.setdefault(tile.tobytes(), index)
        pixels = []
        for role, raw in additions.items():
            if role in frame:
                continue
            index = existing.get(raw)
            if index is None:
                index = count + len(pixels)
                existing[raw] = index
                pixels.append(raw)
            frame[role] = index
        if not pixels:
            return normalize_interior(candidate)
        rows = (count + len(pixels) + columns - 1) // columns
        if rows * 16 > MAX_ATLAS_PIXELS:
            raise InteriorError("The partition trim would make the tilesheet taller than 4096 pixels.")
        with Image.new("RGBA", (columns*16, rows*16)) as output:
            output.paste(source, (0, 0))
            for offset, raw in enumerate(pixels):
                tile = count + offset
                with Image.frombytes("RGBA", (16, 16), raw) as image:
                    output.paste(image, (tile % columns*16, tile // columns*16))
            stream = io.BytesIO()
            output.save(stream, format="PNG")
        raw = stream.getvalue()
        reference = "world_assets/interior_surfaces/" + hashlib.sha256(raw).hexdigest() + ".png"
        candidate["atlas"] = {"asset": reference, "columns": columns, "tile_count": columns*rows}
        candidate = normalize_interior(candidate)
        _write_new_file(asset_path(reference, Path(root)), raw)
        return candidate
    finally:
        source.close()


def apply_surface(data, surface_id, room_id=None):
    """Apply a stored swatch to one room, or all rooms, without mutating data."""
    candidate = normalize_interior(data)
    surfaces = _cached_surfaces(candidate.get("surfaces", []), candidate["atlas"]["tile_count"])
    surface = next((entry for entry in surfaces if entry["id"] == surface_id), None)
    if surface is None:
        raise InteriorError("Choose a wallpaper or floor pattern from the library.")
    if room_id is not None and room_id not in {room["id"] for room in candidate["rooms"]}:
        raise InteriorError("Choose an existing room to decorate.")
    overrides = candidate.setdefault("room_styles", {})
    if not isinstance(overrides, dict):
        raise InteriorError("Room finishes must be stored by room.")
    if room_id is None:
        _set_style(candidate["style"], surface)
        clear = ("wall_pattern", "wall_top", "wall_middle", "wall_bottom") if surface["kind"] == "wall" else ("floor_pattern", "floor")
        for identity in list(overrides):
            if not isinstance(overrides[identity], dict):
                raise InteriorError("Room finishes must contain wallpaper or floor choices.")
            for key in clear:
                overrides[identity].pop(key, None)
            if not overrides[identity]:
                del overrides[identity]
    else:
        style = overrides.setdefault(room_id, {})
        if not isinstance(style, dict):
            raise InteriorError("Room finishes must contain wallpaper or floor choices.")
        _set_style(style, surface)
    return normalize_interior(candidate)
