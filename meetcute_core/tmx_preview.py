"""Unified orthogonal Tiled (.tmx) previewer with two-tier tilesheet lookup.

Pure Python with zero Qt dependencies. Parses orthogonal finite ``.tmx`` maps
(CSV, base64, base64+zlib, base64+gzip, and plain XML tile data) with embedded
or external ``.tsx`` tilesets. Resolves tilesheets via two tiers:
1. Local relative PNGs contained inside the ``.tmx`` directory.
2. Installed Stardew Valley ``Content/Maps/<name>.xnb`` or
   ``Content/TileSheets/<name>.xnb`` via ``game_scene_assets`` (with automatic
   seasonal substitution when ``Outdoors`` is true).

Renders separate ``image`` (Back + Buildings) and ``foreground`` (Front +
AlwaysFront) RGBA layers and extracts a ``collision_grid`` matching
``game_scene_assets.extract_tbin_collision_grid`` (0=passable, 1=solid,
2=water).
"""
from __future__ import annotations

import base64
from collections import OrderedDict
from dataclasses import dataclass
import io
from pathlib import Path, PurePosixPath, PureWindowsPath
import struct
import warnings
import xml.etree.ElementTree as ET
import zlib

from PIL import Image

from .game_scene_assets import (
    COLLISION_PASSABLE,
    COLLISION_SOLID,
    COLLISION_WATER,
    asset_path as game_asset_path,
    content_root,
    load_texture,
)
from .xnb_preview import XnbError


MAX_TMX_BYTES = 16 * 1024 * 1024
MAX_MAP_TILES = 256
MAX_TILESHEETS = 64
MAX_TILESHEET_PIXELS = 16_777_216
_MAX_CACHED_TILES = 4096
_SEASONS = ("spring", "summer", "fall", "winter")
_VANILLA_PREFIXES = {"maps": "Maps", "tilesheets": "TileSheets", "loosesprites": "LooseSprites"}


class TmxPreviewError(ValueError):
    """A Tiled .tmx map cannot be parsed or previewed safely."""


@dataclass(frozen=True)
class TmxMapPreview:
    """Rendered two-layer preview and collision mask for a Tiled .tmx map."""
    width: int
    height: int
    tile_size: int
    image: Image.Image
    foreground: Image.Image
    collision_grid: bytes
    is_outdoors: bool
    missing_tilesheets: tuple[str, ...]
    layers: tuple[str, ...]


@dataclass(frozen=True)
class TmxTilesheetValidation:
    """Validation summary for the Import .tmx Check Card."""
    resolved_vanilla: tuple[str, ...]
    resolved_local: tuple[str, ...]
    missing: tuple[str, ...]
    layers: tuple[str, ...]
    is_outdoors: bool
    width: int
    height: int
    tile_size: int

    @property
    def has_back(self) -> bool:
        return any(name.lower() == "back" for name in self.layers)

    @property
    def has_buildings(self) -> bool:
        return any(name.lower() == "buildings" for name in self.layers)

    @property
    def has_front(self) -> bool:
        return any(name.lower().startswith(("front", "alwaysfront")) for name in self.layers)

    @property
    def ok(self) -> bool:
        return not self.missing and self.has_back


@dataclass(frozen=True)
class _ParsedTileset:
    first_gid: int
    source: str
    tileset_dir: Path
    tile_width: int
    tile_height: int
    columns: int | None
    margin: int
    spacing: int
    tile_props: dict[int, dict[str, str]]
    tsx_path: Path | None = None


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ("t", "true", "1", "yes")


def _falsy(value) -> bool:
    if isinstance(value, bool):
        return not value
    if value is None:
        return False
    return str(value).strip().lower() in ("f", "false", "0", "no")


def _read_bounded_file(path: Path, limit: int = MAX_TMX_BYTES) -> bytes:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise TmxPreviewError(f"Cannot read {path.name}: {exc}") from exc
    if size > limit:
        raise TmxPreviewError(f"{path.name} exceeds the {limit // (1024 * 1024)} MiB limit.")
    try:
        with path.open("rb") as stream:
            payload = stream.read(limit + 1)
    except OSError as exc:
        raise TmxPreviewError(f"Cannot read {path.name}: {exc}") from exc
    if len(payload) > limit:
        raise TmxPreviewError(f"{path.name} exceeds the {limit // (1024 * 1024)} MiB limit.")
    return payload


def _parse_xml(path: Path) -> ET.Element:
    payload = _read_bounded_file(path)
    upper = payload.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise TmxPreviewError("Tiled XML cannot contain document types or external entities.")
    try:
        return ET.fromstring(payload)
    except ET.ParseError as exc:
        raise TmxPreviewError(f"Invalid Tiled XML in {path.name}: {exc}") from exc


def _parse_properties(element: ET.Element | None) -> dict[str, str]:
    props: dict[str, str] = {}
    if element is None:
        return props
    container = element.find("properties")
    if container is None:
        return props
    for prop in container.findall("property"):
        name = prop.get("name")
        if not name:
            continue
        value = prop.get("value")
        if value is None:
            value = prop.text or ""
        props[name.strip().lower()] = value
    return props


def _parse_tileset_tile_props(tileset_el: ET.Element) -> dict[int, dict[str, str]]:
    """Collect per-tile properties from <tile id> nodes and @TileIndex@ entries."""
    result: dict[int, dict[str, str]] = {}
    container = tileset_el.find("properties")
    if container is not None:
        for prop in container.findall("property"):
            raw_name = prop.get("name") or ""
            if raw_name.startswith("@TileIndex@"):
                parts = raw_name.split("@")
                if len(parts) >= 4:
                    try:
                        tile_id = int(parts[2])
                    except ValueError:
                        continue
                    val = prop.get("value")
                    if val is None:
                        val = prop.text or ""
                    result.setdefault(tile_id, {})[parts[3].strip().lower()] = val
    for tile_el in tileset_el.findall("tile"):
        raw_id = tile_el.get("id")
        if raw_id is None:
            continue
        try:
            tile_id = int(raw_id)
        except ValueError:
            continue
        tile_props = _parse_properties(tile_el)
        if tile_props:
            result.setdefault(tile_id, {}).update(tile_props)
    return result


def _safe_local_path(root: Path, base_dir: Path, reference: str) -> Path | None:
    """Resolve a local relative path contained inside ``root``.

    Returns None if ``reference`` is outside ``root`` (e.g. parent traversal or
    absolute path) so callers can still attempt vanilla Content lookup. Raises
    ``TmxPreviewError`` if an in-tree path is a symlink escaping ``root``.
    """
    if not isinstance(reference, str) or not reference or "\x00" in reference:
        return None
    normalized = reference.replace("\\", "/")
    posix = PurePosixPath(normalized)
    if posix.is_absolute() or PureWindowsPath(reference).drive or ":" in normalized:
        return None
    if not posix.parts or ".." in posix.parts:
        return None
    candidate = base_dir / Path(*posix.parts)
    try:
        resolved_root = root.resolve()
        # Check every existing prefix for symlink escape before resolving.
        if candidate.is_symlink():
            target = candidate.resolve()
            if not target.is_relative_to(resolved_root):
                raise TmxPreviewError(f"Tilesheet path {reference!r} links outside the map directory.")
        resolved = candidate.resolve()
        if not resolved.is_relative_to(resolved_root):
            raise TmxPreviewError(f"Tilesheet path {reference!r} escapes the map directory.")
    except TmxPreviewError:
        raise
    except (OSError, RuntimeError):
        return None
    return candidate


def _load_local_png(root: Path, path: Path) -> Image.Image:
    payload = _read_bounded_file(path)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(payload)) as img:
                if (
                    img.format != "PNG"
                    or img.width * img.height > MAX_TILESHEET_PIXELS
                    or getattr(img, "n_frames", 1) != 1
                    or getattr(img, "is_animated", False)
                ):
                    raise TmxPreviewError(f"Tilesheet {path.name} must be a bounded static PNG.")
                img.verify()
            with Image.open(io.BytesIO(payload)) as img:
                return img.convert("RGBA")
    except TmxPreviewError:
        raise
    except (OSError, ValueError, Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise TmxPreviewError(f"Invalid PNG tilesheet {path.name}: {exc}") from exc


def _vanilla_asset_candidates(source: str, *, is_outdoors: bool, season: str) -> list[str]:
    """Map a TMX tileset image source to ordered Stardew Content asset names."""
    normalized = str(source).replace("\\", "/").strip()
    if not normalized or "\x00" in normalized or ":" in normalized:
        return []
    parts = [part for part in normalized.split("/") if part and part != "."]
    while parts and parts[0] == "..":
        parts.pop(0)
    if not parts or ".." in parts:
        return []
    last = parts[-1]
    if last.lower().endswith((".png", ".xnb")):
        parts[-1] = last[:-4]
    if not parts[-1]:
        return []

    base_candidates: list[str] = []
    head = parts[0].lower()
    if head in _VANILLA_PREFIXES and len(parts) >= 2:
        canonical = _VANILLA_PREFIXES[head] + "/" + "/".join(parts[1:])
        base_candidates.append(canonical)
    elif len(parts) == 1:
        name = parts[0]
        base_candidates.append("Maps/" + name)
        base_candidates.append("TileSheets/" + name)
    else:
        # Handle paths like "Content/Maps/spring_town" or "Content/TileSheets/furniture"
        if head == "content" and len(parts) >= 3 and parts[1].lower() in _VANILLA_PREFIXES:
            canonical = _VANILLA_PREFIXES[parts[1].lower()] + "/" + "/".join(parts[2:])
            base_candidates.append(canonical)
        else:
            base_candidates.append("/".join(parts))

    if not (is_outdoors and season in ("summer", "fall", "winter")):
        return base_candidates

    expanded: list[str] = []
    seen: set[str] = set()
    for cand in base_candidates:
        prefix, _, leaf = cand.rpartition("/")
        if leaf.lower().startswith("spring_"):
            seasonal = f"{prefix}/{season}_{leaf[7:]}" if prefix else f"{season}_{leaf[7:]}"
            if seasonal not in seen:
                seen.add(seasonal)
                expanded.append(seasonal)
        if cand not in seen:
            seen.add(cand)
            expanded.append(cand)
    return expanded


def _resolve_game_content(game_dir) -> Path | None:
    if not game_dir:
        return None
    try:
        return content_root(game_dir)
    except (XnbError, OSError, ValueError):
        return None


def _resolve_tilesheet(
    tmx_root: Path,
    tileset: _ParsedTileset,
    *,
    content_dir: Path | None,
    is_outdoors: bool,
    season: str,
    load_pixels: bool,
) -> tuple[str, str, Image.Image | None, Path | None]:
    """Resolve one tileset image using Tier (a) local PNG, then Tier (b) Stardew XNB.

    Returns ``(tier, identifier, image_or_none, resolved_path_or_none)`` where
    ``tier`` is ``"local"``, ``"vanilla"``, or ``"missing"``.
    """
    source = tileset.source
    # Tier (a): Local relative PNG inside the .tmx directory
    candidates = [source]
    if not source.lower().endswith(".png"):
        candidates.append(source + ".png")
    for raw in candidates:
        local = _safe_local_path(tmx_root, tileset.tileset_dir, raw)
        if local is not None and local.is_file():
            rel = local.resolve().relative_to(tmx_root.resolve()).as_posix()
            if load_pixels:
                return "local", rel, _load_local_png(tmx_root, local), local
            return "local", rel, None, local

    # Tier (b): Installed Stardew Valley XNB (Content/Maps or Content/TileSheets)
    if content_dir is not None:
        for asset in _vanilla_asset_candidates(source, is_outdoors=is_outdoors, season=season):
            try:
                if load_pixels:
                    image, path, _ = load_texture(content_dir, asset)
                    return "vanilla", asset, image, path
                path = game_asset_path(content_dir, asset)
                return "vanilla", asset, None, path
            except (XnbError, OSError, ValueError):
                continue

    return "missing", source, None, None


def _decode_layer_gids(layer: ET.Element, width: int, height: int) -> list[int]:
    data = layer.find("data")
    if data is None:
        raise TmxPreviewError(f"Layer {layer.get('name', '?')!r} is missing tile data.")
    count = width * height
    encoding = data.get("encoding")
    try:
        if encoding == "csv":
            tokens = [item.strip() for item in (data.text or "").replace("\n", ",").split(",") if item.strip()]
            gids = [int(token) for token in tokens]
        elif encoding == "base64":
            raw = base64.b64decode("".join((data.text or "").split()), validate=True)
            compression = (data.get("compression") or "").strip().lower()
            if compression:
                if compression not in ("zlib", "gzip"):
                    raise TmxPreviewError(
                        f"Unsupported TMX compression {compression!r}; use zlib, gzip, or uncompressed base64."
                    )
                wbits = 31 if compression == "gzip" else 15
                decoder = zlib.decompressobj(wbits)
                raw = decoder.decompress(raw, count * 4 + 1)
                if decoder.unconsumed_tail or len(raw) != count * 4:
                    raise TmxPreviewError("Map tile data exceeds its declared dimensions.")
            if len(raw) != count * 4:
                raise TmxPreviewError("Map tile data does not match its declared dimensions.")
            gids = list(struct.unpack("<" + "I" * count, raw))
        elif encoding is None:
            gids = [int(tile.get("gid", "0")) for tile in data.findall("tile")]
        else:
            raise TmxPreviewError(f"Unsupported TMX tile encoding {encoding!r}.")
    except TmxPreviewError:
        raise
    except (ValueError, struct.error, zlib.error) as exc:
        raise TmxPreviewError(f"Invalid TMX tile data: {exc}") from exc

    if len(gids) != count or any(not 0 <= value <= 0xFFFFFFFF for value in gids):
        raise TmxPreviewError("Map tile data does not match its declared dimensions.")
    return gids


def _parse_tmx_document(tmx_path: Path):
    path = Path(tmx_path).expanduser()
    if not path.is_file():
        raise TmxPreviewError(f"TMX map file does not exist: {path}")
    if path.suffix.lower() != ".tmx":
        raise TmxPreviewError("Choose a Tiled .tmx map file.")

    tmx_root = path.parent.resolve()
    root = _parse_xml(path)
    if root.tag != "map":
        raise TmxPreviewError("Expected a Tiled <map> root element.")

    if root.get("orientation", "orthogonal") != "orthogonal":
        raise TmxPreviewError("Only orthogonal Tiled maps are supported.")
    if root.get("infinite", "0") != "0":
        raise TmxPreviewError("Infinite Tiled maps are not supported; export a finite map.")

    try:
        width = int(root.attrib["width"])
        height = int(root.attrib["height"])
        tile_w = int(root.get("tilewidth", "16"))
        tile_h = int(root.get("tileheight", "16"))
    except (KeyError, ValueError) as exc:
        raise TmxPreviewError("TMX map must declare integer width, height, tilewidth, and tileheight.") from exc

    if not (1 <= width <= MAX_MAP_TILES and 1 <= height <= MAX_MAP_TILES):
        raise TmxPreviewError(f"TMX map dimensions must be between 1 and {MAX_MAP_TILES} tiles.")
    if tile_w != tile_h or not (1 <= tile_w <= 128):
        raise TmxPreviewError("TMX map must use square tiles between 1×1 and 128×128 pixels.")

    map_props = _parse_properties(root)
    is_outdoors = _truthy(map_props.get("outdoors"))

    tileset_nodes = root.findall("tileset")
    if len(tileset_nodes) > MAX_TILESHEETS:
        raise TmxPreviewError(f"TMX map can reference up to {MAX_TILESHEETS} tilesets.")

    tilesets: list[_ParsedTileset] = []
    for node in tileset_nodes:
        try:
            first_gid = int(node.get("firstgid", "1"))
        except ValueError as exc:
            raise TmxPreviewError("Tileset firstgid must be an integer.") from exc
        if first_gid < 1:
            raise TmxPreviewError("Tileset firstgid must be at least 1.")

        ts_el = node
        ts_dir = path.parent
        tsx_path: Path | None = None
        external_source = node.get("source")
        if external_source:
            resolved_tsx = _safe_local_path(tmx_root, path.parent, external_source)
            if resolved_tsx is None or resolved_tsx.suffix.lower() != ".tsx":
                raise TmxPreviewError(f"External tileset {external_source!r} must be a local .tsx file.")
            if not resolved_tsx.is_file():
                raise TmxPreviewError(f"External tileset file is missing: {external_source}")
            ts_el = _parse_xml(resolved_tsx)
            if ts_el.tag != "tileset":
                raise TmxPreviewError(f"Expected <tileset> root in {resolved_tsx.name}.")
            ts_dir = resolved_tsx.parent
            tsx_path = resolved_tsx

        image_el = ts_el.find("image")
        if image_el is None or not image_el.get("source"):
            continue
        try:
            ts_tw = int(ts_el.get("tilewidth", str(tile_w)))
            ts_th = int(ts_el.get("tileheight", str(tile_h)))
            margin = int(ts_el.get("margin", "0"))
            spacing = int(ts_el.get("spacing", "0"))
            raw_columns = ts_el.get("columns")
            columns = int(raw_columns) if raw_columns is not None else None
        except ValueError as exc:
            raise TmxPreviewError("Tileset geometry attributes must be integers.") from exc
        if ts_tw != tile_w or ts_th != tile_h:
            raise TmxPreviewError(f"Tileset tile size ({ts_tw}×{ts_th}) must match map tile size ({tile_w}×{tile_h}).")
        if margin < 0 or spacing < 0 or (columns is not None and columns < 0):
            raise TmxPreviewError("Tileset margin, spacing, and columns cannot be negative.")

        tilesets.append(
            _ParsedTileset(
                first_gid=first_gid,
                source=image_el.attrib["source"],
                tileset_dir=ts_dir,
                tile_width=ts_tw,
                tile_height=ts_th,
                columns=columns or None,
                margin=margin,
                spacing=spacing,
                tile_props=_parse_tileset_tile_props(ts_el),
                tsx_path=tsx_path,
            )
        )

    tilesets.sort(key=lambda item: item.first_gid)
    layer_nodes = root.findall("layer")
    layer_names = tuple(layer.get("name") or f"Layer {idx}" for idx, layer in enumerate(layer_nodes, 1))
    return tmx_root, width, height, tile_w, is_outdoors, tilesets, layer_nodes, layer_names


def _find_tileset(tilesets: list[_ParsedTileset], gid: int) -> tuple[int, _ParsedTileset] | None:
    for idx in range(len(tilesets) - 1, -1, -1):
        if tilesets[idx].first_gid <= gid:
            return idx, tilesets[idx]
    return None


def _extract_tmx_collision_grid(
    width: int,
    height: int,
    tilesets: list[_ParsedTileset],
    decoded_layers: list[tuple[str, ET.Element, list[int]]],
) -> bytes:
    """Extract Stardew collision grid (0=passable, 1=solid, 2=water).

    Matches ``game_scene_assets.extract_tbin_collision_grid``:
    - Back* layers: ``Water`` truthy -> 2; ``Passable`` falsy, ``Impassable``
      truthy, ``NPCBarrier`` truthy, or ``NoPath`` truthy -> 1. (Note: Stardew's
      ``NoSpawn`` property controls debris/forage spawning on walkable paths and
      does not block actor movement.)
    - Buildings* layers: ``Water`` truthy -> 2; ``Passable`` truthy -> 0
      (clearing water underneath, e.g. bridges and piers); otherwise -> 1.
    """
    grid = bytearray(width * height)
    back_layers = [(n, el, g) for n, el, g in decoded_layers if n.lower().startswith("back")]
    building_layers = [(n, el, g) for n, el, g in decoded_layers if n.lower().startswith("buildings")]

    for _, layer_el, gids in back_layers:
        layer_props = _parse_properties(layer_el)
        for index, raw_gid in enumerate(gids):
            gid = raw_gid & 0x0FFFFFFF
            if not gid:
                continue
            match = _find_tileset(tilesets, gid)
            if match is None:
                continue
            _, ts = match
            props = dict(layer_props)
            props.update(ts.tile_props.get(gid - ts.first_gid, {}))
            if "water" in props and _truthy(props["water"]):
                grid[index] = COLLISION_WATER
            elif (
                ("passable" in props and _falsy(props["passable"]))
                or ("impassable" in props and _truthy(props["impassable"]))
                or ("npcbarrier" in props and _truthy(props["npcbarrier"]))
                or ("nopath" in props and _truthy(props["nopath"]))
            ):
                grid[index] = COLLISION_SOLID

    for _, layer_el, gids in building_layers:
        layer_props = _parse_properties(layer_el)
        for index, raw_gid in enumerate(gids):
            gid = raw_gid & 0x0FFFFFFF
            if not gid:
                continue
            match = _find_tileset(tilesets, gid)
            props = dict(layer_props)
            if match is not None:
                _, ts = match
                props.update(ts.tile_props.get(gid - ts.first_gid, {}))
            if "water" in props and _truthy(props["water"]):
                grid[index] = COLLISION_WATER
            elif "passable" in props and _truthy(props["passable"]):
                grid[index] = COLLISION_PASSABLE
            else:
                grid[index] = COLLISION_SOLID

    return bytes(grid)


def validate_tmx_tilesheets(
    tmx_path: str | Path,
    game_dir: str | Path | None = None,
    *,
    season: str = "spring",
) -> TmxTilesheetValidation:
    """Inspect a .tmx map's tilesheets, layers, and Outdoors flag for import UI."""
    if season not in _SEASONS:
        raise TmxPreviewError(f"Unsupported season {season!r}; choose spring, summer, fall, or winter.")
    tmx_root, width, height, tile_size, is_outdoors, tilesets, _, layer_names = _parse_tmx_document(Path(tmx_path))
    content_dir = _resolve_game_content(game_dir)

    resolved_vanilla: list[str] = []
    resolved_local: list[str] = []
    missing: list[str] = []

    for ts in tilesets:
        tier, ident, _, _ = _resolve_tilesheet(
            tmx_root,
            ts,
            content_dir=content_dir,
            is_outdoors=is_outdoors,
            season=season,
            load_pixels=False,
        )
        if tier == "vanilla" and ident not in resolved_vanilla:
            resolved_vanilla.append(ident)
        elif tier == "local" and ident not in resolved_local:
            resolved_local.append(ident)
        elif tier == "missing" and ident not in missing:
            missing.append(ident)

    return TmxTilesheetValidation(
        resolved_vanilla=tuple(resolved_vanilla),
        resolved_local=tuple(resolved_local),
        missing=tuple(missing),
        layers=layer_names,
        is_outdoors=is_outdoors,
        width=width,
        height=height,
        tile_size=tile_size,
    )


def render_tmx_preview(
    tmx_path: str | Path,
    *,
    game_dir: str | Path | None = None,
    season: str = "spring",
    max_size: int | None = 4096,
) -> TmxMapPreview:
    """Render an orthogonal .tmx map into Back+Buildings, Front+AlwaysFront, and collision grid."""
    if season not in _SEASONS:
        raise TmxPreviewError(f"Unsupported season {season!r}; choose spring, summer, fall, or winter.")
    if max_size is not None and (type(max_size) is not int or not 1 <= max_size <= 4096):
        raise TmxPreviewError("Preview size must be an integer from 1 to 4096 pixels.")

    tmx_root, width, height, tile_size, is_outdoors, tilesets, layer_nodes, layer_names = _parse_tmx_document(
        Path(tmx_path)
    )
    content_dir = _resolve_game_content(game_dir)

    resolved_sheets: list[tuple[Image.Image | None, int]] = []
    missing: list[str] = []
    loaded_images: dict[tuple[str, str], Image.Image] = {}
    total_pixels = 0

    for ts in tilesets:
        tier, ident, image, _ = _resolve_tilesheet(
            tmx_root,
            ts,
            content_dir=content_dir,
            is_outdoors=is_outdoors,
            season=season,
            load_pixels=True,
        )
        if tier == "missing" or image is None:
            if ident not in missing:
                missing.append(ident)
            resolved_sheets.append((None, ts.columns or 1))
            continue

        cache_key = (tier, ident)
        if cache_key in loaded_images:
            image.close()
            sheet = loaded_images[cache_key]
        else:
            total_pixels += image.width * image.height
            if total_pixels > MAX_TILESHEET_PIXELS * 4:
                image.close()
                raise TmxPreviewError("Combined map tilesheets exceed the preview pixel limit.")
            loaded_images[cache_key] = image
            sheet = image

        computed_cols = max(1, (sheet.width - ts.margin + ts.spacing) // (tile_size + ts.spacing))
        cols = ts.columns if ts.columns and ts.columns <= computed_cols else computed_cols
        resolved_sheets.append((sheet, cols))

    decoded_layers: list[tuple[str, ET.Element, list[int]]] = []
    for name, layer_el in zip(layer_names, layer_nodes):
        gids = _decode_layer_gids(layer_el, width, height)
        decoded_layers.append((name, layer_el, gids))

    collision_grid = _extract_tmx_collision_grid(width, height, tilesets, decoded_layers)

    back_img = Image.new("RGBA", (width * tile_size, height * tile_size), (0, 0, 0, 0))
    front_img = Image.new("RGBA", (width * tile_size, height * tile_size), (0, 0, 0, 0))
    tile_cache: OrderedDict[tuple[int, int], Image.Image] = OrderedDict()

    for name, layer_el, gids in decoded_layers:
        lower = name.strip().lower()
        if lower in ("paths", "paths2") or layer_el.get("visible", "1") == "0":
            continue
        if any(float(layer_el.get(attr, "0")) != 0 for attr in ("offsetx", "offsety", "x", "y")):
            raise TmxPreviewError("Offset map layers are not supported by the local preview.")
        try:
            opacity = float(layer_el.get("opacity", "1"))
        except ValueError as exc:
            raise TmxPreviewError("Layer opacity must be a number from 0 to 1.") from exc
        if not 0.0 <= opacity <= 1.0:
            raise TmxPreviewError("Layer opacity must be from 0 to 1.")

        target = front_img if lower.startswith(("front", "alwaysfront")) else back_img

        for index, raw_gid in enumerate(gids):
            gid = raw_gid & 0x0FFFFFFF
            if not gid:
                continue
            match = _find_tileset(tilesets, gid)
            if match is None:
                continue
            ts_idx, ts = match
            sheet, cols = resolved_sheets[ts_idx]
            if sheet is None:
                continue
            local_id = gid - ts.first_gid
            tile_key = (ts_idx, local_id)
            tile = tile_cache.get(tile_key)
            if tile is None:
                sx = ts.margin + (local_id % cols) * (tile_size + ts.spacing)
                sy = ts.margin + (local_id // cols) * (tile_size + ts.spacing)
                if sx + tile_size > sheet.width or sy + tile_size > sheet.height:
                    raise TmxPreviewError(f"Tile {local_id} lies outside tilesheet {ts.source!r}.")
                tile = sheet.crop((sx, sy, sx + tile_size, sy + tile_size))
                tile_cache[tile_key] = tile
                if len(tile_cache) > _MAX_CACHED_TILES:
                    tile_cache.popitem(last=False)
            else:
                tile_cache.move_to_end(tile_key)

            pixels = tile
            if raw_gid & 0x20000000:
                pixels = pixels.transpose(Image.Transpose.TRANSPOSE)
            if raw_gid & 0x80000000:
                pixels = pixels.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            if raw_gid & 0x40000000:
                pixels = pixels.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            if opacity < 1.0:
                pixels = pixels.copy()
                pixels.putalpha(pixels.getchannel("A").point(lambda alpha: round(alpha * opacity)))

            target.alpha_composite(pixels, ((index % width) * tile_size, (index // width) * tile_size))

    for image in loaded_images.values():
        image.close()

    if max_size is not None and max(back_img.size) > max_size:
        back_img.thumbnail((max_size, max_size), Image.Resampling.NEAREST)
        front_img = front_img.resize(back_img.size, Image.Resampling.NEAREST)

    return TmxMapPreview(
        width=width,
        height=height,
        tile_size=tile_size,
        image=back_img,
        foreground=front_img,
        collision_grid=collision_grid,
        is_outdoors=is_outdoors,
        missing_tilesheets=tuple(missing),
        layers=layer_names,
    )


def inspect_tmx_dependencies(
    tmx_path: str | Path,
    *,
    game_dir: str | Path | None = None,
    season: str = "spring",
) -> tuple[list[Path], list[Path], list[str]]:
    """Return ``(local_files, game_files, missing_sources)`` for cache invalidation."""
    path = Path(tmx_path).expanduser()
    tmx_root, _, _, _, is_outdoors, tilesets, _, _ = _parse_tmx_document(path)
    content_dir = _resolve_game_content(game_dir)
    local_files: list[Path] = [path]
    game_files: list[Path] = []
    missing_sources: list[str] = []

    for ts in tilesets:
        if ts.tsx_path is not None and ts.tsx_path not in local_files:
            local_files.append(ts.tsx_path)
        tier, ident, _, resolved = _resolve_tilesheet(
            tmx_root,
            ts,
            content_dir=content_dir,
            is_outdoors=is_outdoors,
            season=season,
            load_pixels=False,
        )
        if tier == "local" and resolved is not None:
            if resolved not in local_files:
                local_files.append(resolved)
        elif tier == "vanilla" and resolved is not None:
            if resolved not in game_files:
                game_files.append(resolved)
        else:
            if ident not in missing_sources:
                missing_sources.append(ident)

    return local_files, game_files, missing_sources
