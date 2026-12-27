"""Actual scene assets read directly from an installed Stardew Valley game.

Only known installation locations and map-referenced assets are inspected. No
files are written, no code from the installation is loaded, and no game assets
are included in the application. Cached results are bounded and keyed by stat.
"""
from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
import re
from PIL import Image, ImageChops, ImageDraw

from .local_templates import _safe_path, _read_bounded
from .xnb_preview import Reader, XnbError, texture_image, map_payload, MAX_PACKED

COLLISION_PASSABLE = 0
COLLISION_SOLID = 1
COLLISION_WATER = 2
FARMER_MAX_FRAME = 125

# Curated Stardew Valley 1.6.15 FarmerSprite cutscene frames (canonical_gap_analysis.md #8).
# Each entry maps frame_index -> (label, facing, head_dx, head_dy).
# Facing: 0=up, 1=right, 2=down, 3=left.
CURATED_FARMER_POSES = {
    0: ("Idle (Down)", 2, 0, 0),
    6: ("Idle (Side)", 1, 0, 0),
    7: ("Side Step", 1, 0, 0),
    12: ("Idle (Up)", 0, 0, 0),
    15: ("Knocking / Punching", 0, 0, 0),
    35: ("Kneel / Inspect", 1, 0, 0),
    57: ("Arms Raised", 2, 0, 0),
    58: ("Reaching Low", 1, 0, 1),
    59: ("Reaching Up", 0, 0, 0),
    60: ("Lifting High", 1, 0, -2),
    61: ("Picking / Holding Up", 1, 0, -1),
    80: ("Working / Painting 1", 1, 0, -1),
    81: ("Working / Painting 2", 1, 0, -1),
    89: ("Side Lean", 1, 0, 0),
    90: ("Drinking", 2, 0, 0),
    94: ("Shocked (Arms Up)", 2, 0, -1),
    95: ("Crouching", 2, 0, 3),
    96: ("Nervous", 2, 0, 0),
    98: ("Sitting / Mini-Harp Ready", 2, 0, -1),
    99: ("Sitting / Mini-Harp Play 1", 2, 0, 0),
    100: ("Sitting / Mini-Harp Play 2", 2, 0, -1),
    101: ("Kiss / Lean-In", 1, 3, -1),
    102: ("Wave / Cheer", 2, 0, 0),
    103: ("Laugh", 2, 0, -1),
    104: ("Tasting / Eating 1", 2, 0, 0),
    105: ("Tasting / Eating 2", 2, 0, 1),
    111: ("Straining 1", 1, 0, 0),
    112: ("Straining 2", 1, 0, -1),
    117: ("Sleeping / Lying Down", 1, 1, -4),
}

_CACHE = OrderedDict()
_MAX_CACHE_PIXELS = 24_000_000
_MAX_MAP_TEXTURE_PIXELS = 16_777_216
_MAX_CACHED_TILES = 4096
_ASSET = re.compile(r'[A-Za-z0-9_. /-]{1,256}\Z')


def clear_game_cache():
    _CACHE.clear()


def _remember(key, record):
    _CACHE[key] = record
    _CACHE.move_to_end(key)
    while len(_CACHE) > 40 or sum(im.width * im.height for row in _CACHE.values()
                                for im in row.get('images', ())) > _MAX_CACHE_PIXELS:
        _CACHE.popitem(last=False)


def content_root(folder):
    """Find Content below one supplied installation or macOS bundle only."""
    if not folder:
        raise XnbError('Locate your Stardew Valley installation to show game artwork.')
    root = Path(folder).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise XnbError('Choose the Stardew Valley game folder.')
    candidates = ('', 'Content', 'Resources/Content', 'MacOS/Content',
                  'Contents/Resources/Content', 'Contents/MacOS/Content',
                  'Stardew Valley.app/Contents/Resources/Content', 'Stardew Valley.app/Contents/MacOS/Content')
    for relative in candidates:
        candidate = root if not relative else _safe_path(root, relative, directory=True)
        if candidate is not None and _safe_path(candidate, 'Maps/Town.xnb') is not None:
            return candidate
    raise XnbError('This folder does not contain Stardew Valley game Content.')


def discover_game_root():
    """Return the first installed game at a known location, or None.

    This opt-in helper does not inspect exports or recursively scan directories.
    Callers should save the chosen installation in their existing preferences.
    """
    from .game_install import find_games
    found = find_games(limit=1)
    return found[0].root if found else None


def asset_path(root, asset):
    asset = str(asset).replace('\\', '/')
    if not _ASSET.fullmatch(asset) or any(part in ('', '.', '..') for part in asset.split('/')):
        raise XnbError('The game asset reference is not a safe local path.')
    if asset.lower().endswith(('.png', '.xnb')):
        asset = asset[:-4]
    path = _safe_path(root, asset + '.xnb')
    if path is None:
        raise XnbError(f'Game asset {asset} is unavailable.')
    return path


def stat_key(root, path):
    checked = _safe_path(root, path.relative_to(root))
    if checked is None:
        raise XnbError('A game asset is unavailable.')
    s = checked.stat()
    return (str(checked), s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_ino)


def _dependency_key(root, path):
    try:
        return stat_key(root, path)
    except (OSError, ValueError, RuntimeError):
        return (str(path), 'unavailable')


def load_texture(root, asset):
    path = asset_path(root, asset)
    key = ('texture', stat_key(root, path))
    cached = _CACHE.get(key)
    if cached is not None:
        _CACHE.move_to_end(key)
        return cached['images'][0].copy(), path, key
    image = texture_image(_read_bounded(root, path, MAX_PACKED, None))
    if key[1] != stat_key(root, path):
        raise XnbError('The game asset changed while loading; please retry.')
    _remember(key, {'images': (image,)})
    return image.copy(), path, key


def _properties(reader):
    result = {}
    for _ in range(reader.count(8192)):
        name, kind = reader.string(tbin=True), reader.byte()
        if kind == 0:
            value = bool(reader.byte())
        elif kind == 1:
            value = reader.number('i')
        elif kind == 2:
            value = reader.number('f')
        elif kind == 3:
            value = reader.string(tbin=True)
        else:
            raise XnbError('The map has an unknown property type.')
        result[name] = value
    return result


def parse_tbin(payload):
    """Parse bounded tBIN10 layout data, preserving the first animation frame."""
    reader = Reader(payload)
    if reader.take(6) != b'tBIN10':
        raise XnbError('The game map has an unsupported tile format.')
    name, description = reader.string(tbin=True), reader.string(tbin=True)
    props = _properties(reader)
    sheets = {}
    for _ in range(reader.count(64)):
        sheet_id, description, image = [reader.string(tbin=True) for _ in range(3)]
        size, tile, margin, spacing = [tuple(reader.number('i') for _ in range(2)) for _ in range(4)]
        if (not all(0 < v <= 4096 for v in size) or tile != (16, 16)
                or not all(0 <= v <= 256 for v in margin + spacing) or sheet_id in sheets):
            raise XnbError('The map tilesheet has unsupported dimensions.')
        sheets[sheet_id] = dict(image=image, size=size, tile=tile, margin=margin, spacing=spacing,
                                properties=_properties(reader))
    layers = []
    budget = 0
    def static(sheet):
        index, blend = reader.number('i'), reader.byte()
        values = _properties(reader)
        if sheet not in sheets or not 0 <= index < sheets[sheet]['size'][0] * sheets[sheet]['size'][1] or blend not in (0, 1):
            raise XnbError('The game map has an invalid tile reference.')
        return sheet, index, blend, values
    for _ in range(reader.count(32)):
        layer_name, visible = reader.string(tbin=True), bool(reader.byte())
        reader.string(tbin=True)
        size = tuple(reader.number('i') for _ in range(2))
        tile = tuple(reader.number('i') for _ in range(2))
        if not all(0 < v <= 256 for v in size) or tile != (16, 16):
            raise XnbError('The game map is outside the preview dimensions.')
        budget += size[0] * size[1]
        if budget > 524288:
            raise XnbError('The game map contains too many tiles.')
        properties = _properties(reader)
        entries, sheet = [], ''
        for y in range(size[1]):
            x = 0
            while x < size[0]:
                command = reader.byte()
                if command == ord('T'):
                    sheet = reader.string(tbin=True)
                    if sheet not in sheets:
                        raise XnbError('The map refers to a missing tilesheet.')
                elif command == ord('N'):
                    skip = reader.count(size[0] - x)
                    if skip == 0:
                        raise XnbError('The map has an empty tile run.')
                    x += skip
                elif command in (ord('S'), ord('A')):
                    if command == ord('S'):
                        value = static(sheet)
                    else:
                        reader.count(86_400_000)
                        frames, frame_sheet = [], ''
                        count = reader.count(256)
                        if count == 0:
                            raise XnbError('The map has an empty animation.')
                        while len(frames) < count:
                            code = reader.byte()
                            if code == ord('T'):
                                frame_sheet = reader.string(tbin=True)
                            elif code == ord('S'):
                                frames.append(static(frame_sheet))
                            else:
                                raise XnbError('The map has an invalid animation frame.')
                        _properties(reader)
                        value = frames[0]
                    entries.append((x, y, value))
                    x += 1
                else:
                    raise XnbError('The map has an unsupported tile command.')
        layers.append(dict(name=layer_name, visible=visible, size=size, properties=properties, tiles=entries))
    if not layers or reader.pos != len(reader.data):
        raise XnbError('The game map has an incomplete or unexpected payload.')
    return dict(name=name, properties=props, sheets=sheets, layers=layers)


def _prop_truthy(value):
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ('t', 'true', '1', 'yes')


def _prop_falsy(value):
    if isinstance(value, bool):
        return not value
    if value is None:
        return False
    return str(value).strip().lower() in ('f', 'false', '0', 'no')


def extract_tbin_collision_grid(data):
    """Extract a collision grid (0=passable, 1=solid, 2=water) from parsed tBIN10 data.

    Matches ``tmx_preview.py``'s exact byte layout: length ``width * height``
    in row-major order. ``Back*`` layers mark water and impassable properties;
    ``Buildings*`` layers mark solid unless ``Passable`` is truthy (e.g. piers
    and bridges over water become passable 0).
    """
    layers = data['layers']
    width = max(layer['size'][0] for layer in layers)
    height = max(layer['size'][1] for layer in layers)
    sheet_tile_props = {}
    for sheet_id, sheet in data['sheets'].items():
        by_index = {}
        for raw_key, value in sheet.get('properties', {}).items():
            if raw_key.startswith('@TileIndex@'):
                parts = raw_key.split('@')
                if len(parts) >= 4:
                    try:
                        tile_index = int(parts[2])
                    except ValueError:
                        continue
                    by_index.setdefault(tile_index, {})[parts[3].strip().lower()] = value
        sheet_tile_props[sheet_id] = by_index

    grid = bytearray(width * height)
    back_layers = [layer for layer in layers if layer['name'].lower().startswith('back')]
    building_layers = [layer for layer in layers if layer['name'].lower().startswith('buildings')]

    for layer in back_layers:
        for x, y, (sheet_id, index, _blend, tile_props) in layer['tiles']:
            if not (0 <= x < width and 0 <= y < height):
                continue
            merged = dict(sheet_tile_props.get(sheet_id, {}).get(index, {}))
            for key, value in tile_props.items():
                merged[key.strip().lower()] = value
            cell = y * width + x
            if 'water' in merged and _prop_truthy(merged['water']):
                grid[cell] = COLLISION_WATER
            elif (
                ('passable' in merged and _prop_falsy(merged['passable']))
                or ('impassable' in merged and _prop_truthy(merged['impassable']))
                or ('npcbarrier' in merged and _prop_truthy(merged['npcbarrier']))
                or ('nopath' in merged and _prop_truthy(merged['nopath']))
            ):
                grid[cell] = COLLISION_SOLID

    for layer in building_layers:
        for x, y, (sheet_id, index, _blend, tile_props) in layer['tiles']:
            if not (0 <= x < width and 0 <= y < height):
                continue
            merged = dict(sheet_tile_props.get(sheet_id, {}).get(index, {}))
            for key, value in tile_props.items():
                merged[key.strip().lower()] = value
            cell = y * width + x
            if 'water' in merged and _prop_truthy(merged['water']):
                grid[cell] = COLLISION_WATER
            elif 'passable' in merged and _prop_truthy(merged['passable']):
                grid[cell] = COLLISION_PASSABLE
            elif str(merged.get('action') or '').strip().lower().startswith('door'):
                grid[cell] = COLLISION_PASSABLE
            else:
                grid[cell] = COLLISION_SOLID

    return bytes(grid)


def _resolve_tilesheet_asset(root, raw_image, season, dependencies):
    """Resolve a map tilesheet reference safely within Content/ (or Content/Maps/)."""
    image = str(raw_image).replace('\\', '/')
    if image.lower().endswith(('.png', '.xnb')):
        image = image[:-4]
    if not _ASSET.fullmatch(image) or any(part in ('', '.', '..') for part in image.split('/')):
        raise XnbError('The game map has an unsupported tilesheet path.')
    if image.startswith('Maps/'):
        base_candidates = (image,)
    elif '/' in image:
        base_candidates = ('Maps/' + image, image)
    else:
        base_candidates = ('Maps/' + image,)

    for index, base in enumerate(base_candidates):
        parent, sep, basename = base.rpartition('/')
        if season in ('summer', 'fall', 'winter') and basename.startswith('spring_'):
            seasonal = f'{parent}{sep}{season}{basename[6:]}'
            dependencies.append(_dependency_key(root, root / (seasonal + '.xnb')))
            try:
                asset_path(root, seasonal)
                return seasonal
            except XnbError:
                pass
        try:
            asset_path(root, base)
            return base
        except XnbError:
            if index + 1 < len(base_candidates):
                dependencies.append(_dependency_key(root, root / (base + '.xnb')))
    asset_path(root, base_candidates[0])
    return base_candidates[0]


def load_game_map(folder, location, *, season='spring', maximum=2048):
    """Render actual map Back/Buildings and Front/AlwaysFront into two images."""
    if not isinstance(location, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]{0,191}', location):
        raise XnbError('Choose a supported game location.')
    if type(maximum) is not int or not 1 <= maximum <= 4096 or season not in ('spring', 'summer', 'fall', 'winter'):
        raise XnbError('Choose a supported map season and preview size.')
    root = content_root(folder)
    path = asset_path(root, 'Maps/' + location)
    identity = ('map', str(root), location, season, maximum)
    old = _CACHE.get(identity)
    if old is not None and all(_dependency_key(root, Path(key[0])) == key for key in old['dependencies']):
        _CACHE.move_to_end(identity)
        back, front = old['images']
        return dict(image=back.copy(), foreground=front.copy(), map_size=old['size'],
                    collision_grid=old['collision_grid'], path=path,
                    cache_key=(identity, old['dependencies']), source='Stardew Valley game map')
    map_key = stat_key(root, path)
    data = parse_tbin(map_payload(_read_bounded(root, path, MAX_PACKED, None)))
    collision_grid = extract_tbin_collision_grid(data)
    dependencies, textures, unique_textures = [map_key], {}, {}
    texture_pixels = 0
    for sheet_id, sheet in data['sheets'].items():
        asset_name = _resolve_tilesheet_asset(root, sheet['image'], season, dependencies)
        if asset_name in unique_textures:
            texture = unique_textures[asset_name]
        else:
            texture, texture_path, key = load_texture(root, asset_name)
            texture_pixels += texture.width * texture.height
            if texture_pixels > _MAX_MAP_TEXTURE_PIXELS:
                texture.close()
                raise XnbError('The map tilesheets exceed the combined preview image limit.')
            unique_textures[asset_name] = texture
            dependencies.append(key[1])
        textures[sheet_id] = texture
    width = max(layer['size'][0] for layer in data['layers'])
    height = max(layer['size'][1] for layer in data['layers'])
    back = Image.new('RGBA', (width * 16, height * 16))
    front = Image.new('RGBA', back.size)
    tiles = OrderedDict()
    for layer in data['layers']:
        if not layer['visible'] or layer['name'].lower() in ('paths', 'paths2', 'set-up', 'mainevent', 'main-event'):
            continue
        target = front if layer['name'].lower().startswith(('front', 'alwaysfront')) else back
        for x, y, (sheet_id, index, blend, properties) in layer['tiles']:
            tile_key = (sheet_id, index)
            tile = tiles.get(tile_key)
            if tile is None:
                sheet, texture = data['sheets'][sheet_id], textures[sheet_id]
                sx = sheet['margin'][0] + index % sheet['size'][0] * (16 + sheet['spacing'][0])
                sy = sheet['margin'][1] + index // sheet['size'][0] * (16 + sheet['spacing'][1])
                if sx + 16 > texture.width or sy + 16 > texture.height:
                    raise XnbError('A game map tile falls outside its tilesheet image.')
                tile = texture.crop((sx, sy, sx + 16, sy + 16))
                tiles[tile_key] = tile
                if len(tiles) > _MAX_CACHED_TILES:
                    tiles.popitem(last=False)
            else:
                tiles.move_to_end(tile_key)
            if blend == 1:
                region = target.crop((x * 16, y * 16, x * 16 + 16, y * 16 + 16))
                target.paste(ImageChops.add(region, tile), (x * 16, y * 16))
            else:
                target.alpha_composite(tile, (x * 16, y * 16))
    if max(back.size) > maximum:
        back.thumbnail((maximum, maximum), Image.Resampling.NEAREST)
        front = front.resize(back.size, Image.Resampling.NEAREST)
    dependencies = tuple(dependencies)
    if any(_dependency_key(root, Path(key[0])) != key for key in dependencies):
        raise XnbError('The game map changed while loading; please retry.')
    _remember(identity, {'images': (back, front), 'dependencies': dependencies,
                         'size': (width, height), 'collision_grid': collision_grid})
    return dict(image=back.copy(), foreground=front.copy(), map_size=(width, height),
                collision_grid=collision_grid, path=path,
                cache_key=(identity, dependencies), source='Stardew Valley game map')


def _tint(image, color):
    """Apply XNA's component-wise clothing/hair tint, preserving alpha."""
    channels = image.split()
    return Image.merge('RGBA', tuple(channels[i].point([v * color[i] // 255 for v in range(256)])
                                    for i in range(3)) + (channels[3],))


def compose_farmer(layers, gender='female'):
    """Compose a simple clothed preview from real farmer layers, in NPC layout.

    Uses shirt/pants 0, skin palette 0, brown boots/hair (style 0 or 16), and
    blue trousers. This is a preview appearance, not a save-file character.
    Animation is limited to the four standard walking/idle directions.
    """
    female = gender == 'female'
    body, pants, shirts, hair = (layers[n] for n in ('body', 'pants', 'shirts', 'hair'))
    skin, shoes = layers['skin'], layers['shoes']
    minimums = ((body, (278, 96)), (pants, (192, 96)), (shirts, (256, 32)),
                (hair, (128, 288 if female else 96)), (skin, (3, 1)), (shoes, (4, 3)))
    if any(im.width < size[0] or im.height < size[1] for im, size in minimums):
        raise XnbError('The local farmer layers have unsupported dimensions.')
    palette = {body.getpixel((260 + i, 0)): skin.getpixel((i, 0)) for i in range(3)}
    palette.update({body.getpixel((268 + i, 0)): shoes.getpixel((i, 2)) for i in range(4)})
    for i in range(3):
        shade = shirts.getpixel((128, 4 - i))
        if shade[3] != 255:
            shade = shirts.getpixel((0, 4 - i))
        palette[body.getpixel((256 + i, 0))] = shade
    palette[body.getpixel((276, 0))] = (70, 105, 145, 255)
    palette[body.getpixel((277, 0))] = (40, 65, 105, 255)


    source = body.crop((0, 0, 192, 96))
    source.putdata([palette.get(pixel, pixel) if pixel[3] else pixel for pixel in source.get_flattened_data()])
    result = Image.new('RGBA', (64, 128))
    hair_index = 16 if female else 0
    hx = hair_index * 16 % hair.width
    hy = hair_index * 16 // hair.width * 96
    for row in range(4):
        source_row = row if row < 3 else 1
        facing = (2, 1, 0, 3)[row]
        for column, frame in enumerate((0, 1, 0, 2)):
            y = source_row * 32
            x = frame * 16
            feature_y = (0 if source_row == 2 else 1) + (1 if frame else 0)
            flip = row == 3
            torso = source.crop((x, y, x + 16, y + 32))
            arms = source.crop((96 + x, y, 112 + x, y + 32))
            px = (96 if female else 0) + x
            trousers = _tint(pants.crop((px, y, px + 16, y + 32)), (60, 90, 150))
            if flip:
                torso = torso.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                arms = arms.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                trousers = trousers.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            target = Image.new('RGBA', (16, 32))
            if facing == 0:
                target.alpha_composite(arms)
            target.alpha_composite(torso)
            target.alpha_composite(trousers)
            sy = {2: 0, 1: 8, 3: 16, 0: 24}[facing]
            shirt = shirts.crop((0, sy, 8, sy + 8))
            shirt.alpha_composite(shirts.crop((128, sy, 136, sy + 8)))
            target.alpha_composite(shirt, (4, 14 + feature_y))
            hairstyle = _tint(hair.crop((hx, hy + source_row * 32, hx + 16, hy + source_row * 32 + 32)), (120, 80, 45))
            if flip:
                hairstyle = hairstyle.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            target.alpha_composite(hairstyle, (0, feature_y + (1 if facing == 0 else 0)))
            if facing != 0:
                target.alpha_composite(arms)
            result.alpha_composite(target, (column * 16, row * 32))
    return result


def _farmer_palette(body, skin, shoes, shirts):
    palette = {body.getpixel((260 + i, 0)): skin.getpixel((i, 0)) for i in range(3)}
    palette.update({body.getpixel((268 + i, 0)): shoes.getpixel((i, 2)) for i in range(4)})
    for i in range(3):
        shade = shirts.getpixel((128, 4 - i))
        if shade[3] != 255:
            shade = shirts.getpixel((0, 4 - i))
        palette[body.getpixel((256 + i, 0))] = shade
    palette[body.getpixel((276, 0))] = (70, 105, 145, 255)
    palette[body.getpixel((277, 0))] = (40, 65, 105, 255)
    return palette


def _remap_body_crop(crop, palette):
    remapped = crop.copy()
    remapped.putdata([palette.get(pixel, pixel) if pixel[3] else pixel for pixel in remapped.get_flattened_data()])
    return remapped


def _pose_meta(frame_index, body=None, col=0, row=0):
    if frame_index in CURATED_FARMER_POSES:
        _, facing, dx, dy = CURATED_FARMER_POSES[frame_index]
        return facing, dx, dy
    if row == 0:
        return 2, 0, 0
    if row == 1:
        return 1, 0, 0
    if row == 2:
        return 0, 0, 0
    if body is not None and (row + 1) * 32 <= body.height:
        eye1, eye2 = body.getpixel((276, 0)), body.getpixel((277, 0))
        cell = body.crop((col * 16, row * 32, (col + 1) * 16, (row + 1) * 32))
        eye_xs = {x for y in range(20) for x in range(16) if cell.getpixel((x, y)) in (eye1, eye2)}
        if len(eye_xs) == 1:
            return 1, 0, 0
        if len(eye_xs) >= 2:
            return 2, 0, 0
    return 2, 0, 0


def _apply_pose_adjustment(base_frame, frame_index, *, flip=False):
    """Apply recognizable posture cues onto a 16×32 walk frame when full 126-frame body art is unavailable."""
    out = Image.new('RGBA', (16, 32))
    frame = base_frame.convert('RGBA')
    if frame_index == 117:
        # Sleeping / lying horizontally across the lower tile
        reclined = frame.rotate(90, expand=True)
        reclined.thumbnail((16, 16), Image.Resampling.NEAREST)
        out.alpha_composite(reclined, (0, 14))
    elif frame_index == 101:
        # Kiss lean-in: shift upper body slightly forward + warm heart accent
        out.alpha_composite(frame.crop((0, 0, 16, 20)), (2, 0))
        out.alpha_composite(frame.crop((0, 20, 16, 32)), (1, 20))
    elif frame_index in (35, 95):
        # Kneel / crouch: lower posture by 3px
        out.alpha_composite(frame.crop((0, 0, 16, 29)), (0, 3))
    elif frame_index in (94, 57, 60, 61, 102, 103):
        # Arms raised / cheering / shocked: subtle lift
        out.alpha_composite(frame.crop((0, 2, 16, 32)), (0, 0))
    elif frame_index in (98, 99, 100):
        # Sitting / harp play: compact seated posture
        out.alpha_composite(frame.crop((0, 0, 16, 28)), (0, 2))
    else:
        out.alpha_composite(frame)
    if flip:
        out = out.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    return out


def _stylized_farmer_pose(frame_index, gender='female', *, flip=False):
    """Render a recognizable 16×32 stylized farmer pose preview when game files are unavailable."""
    female = gender == 'female'
    img = Image.new('RGBA', (16, 32), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    facing, dx, dy = _pose_meta(frame_index)

    skin = (242, 198, 160, 255)
    hair = (138, 86, 46, 255) if female else (104, 68, 38, 255)
    shirt = (196, 86, 98, 255) if female else (78, 128, 184, 255)
    pants = (62, 92, 148, 255)
    boots = (88, 56, 34, 255)
    eye = (45, 62, 92, 255)

    if frame_index == 117:
        # Lying down / sleeping
        draw.rectangle((1, 18, 5, 24), fill=hair)
        draw.rectangle((2, 19, 6, 24), fill=skin)
        draw.rectangle((6, 19, 11, 24), fill=shirt)
        draw.rectangle((11, 19, 14, 24), fill=pants)
        draw.rectangle((14, 19, 15, 24), fill=boots)
        return img.transpose(Image.Transpose.FLIP_LEFT_RIGHT) if flip else img

    hx = max(0, min(5, 4 + dx))
    hy = max(1, min(10, 5 + dy))
    if frame_index in (35, 95):
        hy += 3
    elif frame_index in (98, 99, 100):
        hy += 2

    # Head & hair
    draw.rectangle((hx, hy, hx + 7, hy + 8), fill=skin)
    draw.rectangle((hx, hy, hx + 7, hy + 3), fill=hair)
    if female:
        draw.rectangle((hx, hy + 2, hx + 1, hy + 9), fill=hair)
        if facing != 1:
            draw.rectangle((hx + 6, hy + 2, hx + 7, hy + 9), fill=hair)
    if facing == 0:
        draw.rectangle((hx, hy, hx + 7, hy + 7), fill=hair)
    elif facing == 1:
        if frame_index not in (101, 111, 112):
            draw.point((hx + 5, hy + 5), fill=eye)
            draw.point((hx + 5, hy + 6), fill=eye)
    else:
        if frame_index not in (98, 99, 100, 102, 103, 104, 105):
            draw.rectangle((hx + 2, hy + 5, hx + 2, hy + 6), fill=eye)
            draw.rectangle((hx + 5, hy + 5, hx + 5, hy + 6), fill=eye)

    # Torso
    ty = hy + 9
    draw.rectangle((hx + 1, ty, hx + 6, min(25, ty + 7)), fill=shirt)

    # Pose-distinctive arms
    if frame_index in (94, 57, 60, 61, 102, 103):
        # Arms raised high
        draw.rectangle((max(0, hx - 1), max(0, ty - 5), hx, ty + 1), fill=skin)
        draw.rectangle((min(15, hx + 7), max(0, ty - 5), min(15, hx + 8), ty + 1), fill=skin)
    elif frame_index in (80, 81, 58, 59, 89, 111, 112):
        # Extended forward working/reaching arm
        draw.rectangle((min(15, hx + 6), ty + 1, min(15, hx + 10), ty + 3), fill=skin)
    elif frame_index == 15:
        # Knocking / punching upward
        draw.rectangle((min(15, hx + 6), max(0, ty - 4), min(15, hx + 8), ty + 2), fill=skin)
    elif frame_index in (90, 104, 105):
        # Hand near mouth (drinking / tasting)
        draw.rectangle((hx + 2, ty - 1, hx + 5, ty + 2), fill=skin)
    elif frame_index == 96:
        # Nervous sweat drop beside head
        draw.rectangle((max(0, hx - 1), ty + 1, hx, ty + 6), fill=skin)
        draw.rectangle((min(15, hx + 7), ty + 1, min(15, hx + 8), ty + 6), fill=skin)
        draw.rectangle((min(15, hx + 8), hy + 2, min(15, hx + 9), hy + 4), fill=(110, 190, 245, 255))
    elif frame_index in (98, 99, 100):
        # Hands forward on lap / harp
        draw.rectangle((hx + 1, ty + 2, hx + 6, ty + 4), fill=skin)
    else:
        draw.rectangle((max(0, hx - 1), ty + 1, hx, min(25, ty + 6)), fill=skin)
        draw.rectangle((min(15, hx + 7), ty + 1, min(15, hx + 8), min(25, ty + 6)), fill=skin)

    # Legs / boots
    ly = min(26, ty + 8)
    if frame_index in (35, 95, 98, 99, 100):
        draw.rectangle((hx + 1, ly, hx + 6, min(29, ly + 3)), fill=pants)
        draw.rectangle((hx + 1, min(30, ly + 3), hx + 6, 31), fill=boots)
    else:
        draw.rectangle((hx + 1, ly, hx + 3, min(29, ly + 4)), fill=pants)
        draw.rectangle((hx + 4, ly, hx + 6, min(29, ly + 4)), fill=pants)
        draw.rectangle((hx + 1, 29, hx + 3, 31), fill=boots)
        draw.rectangle((hx + 4, 29, hx + 6, 31), fill=boots)

    if flip:
        img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    return img


def compose_farmer_frame(layers, frame_index, gender='female', *, flip=False):
    """Compose one 16×32 farmer cutscene frame (0..125) from real farmer layers.

    Uses Stardew's 6-column × 21-row FarmerSprite layout when the full 288×672
    body/pants textures are present, and falls back gracefully when given short
    3-row synthetic sheets.
    """
    if type(frame_index) is not int or not 0 <= frame_index <= FARMER_MAX_FRAME:
        raise XnbError(f'Farmer frame index must be between 0 and {FARMER_MAX_FRAME}.')
    gender = str(gender).lower()
    if gender not in ('female', 'male'):
        raise XnbError('Choose Woman or Man for the farmer preview.')

    female = gender == 'female'
    body, pants, shirts, hair = (layers[n] for n in ('body', 'pants', 'shirts', 'hair'))
    skin, shoes = layers['skin'], layers['shoes']
    minimums = ((body, (278, 96)), (pants, (192, 96)), (shirts, (256, 32)),
                (hair, (128, 288 if female else 96)), (skin, (3, 1)), (shoes, (4, 3)))
    if any(im.width < size[0] or im.height < size[1] for im, size in minimums):
        raise XnbError('The local farmer layers have unsupported dimensions.')

    row, col = divmod(frame_index, 6)
    facing, dx, dy = _pose_meta(frame_index, body=body, col=col, row=row)

    # Short synthetic sheets (e.g. 288×96 in unit tests) only contain rows 0..2.
    if (row + 1) * 32 > body.height or (row + 1) * 32 > pants.height:
        sheet = compose_farmer(layers, gender)
        walk_row = {2: 0, 1: 1, 0: 2, 3: 3}[facing]
        base = sheet.crop((0, walk_row * 32, 16, (walk_row + 1) * 32))
        return _apply_pose_adjustment(base, frame_index, flip=flip)

    palette = _farmer_palette(body, skin, shoes, shirts)
    x, y = col * 16, row * 32
    torso = _remap_body_crop(body.crop((x, y, x + 16, y + 32)), palette)
    arms = _remap_body_crop(body.crop((96 + x, y, 112 + x, y + 32)), palette)
    px = (96 if female else 0) + x
    trousers = _tint(pants.crop((px, y, px + 16, y + 32)), (60, 90, 150))

    target = Image.new('RGBA', (16, 32))
    if facing == 0:
        target.alpha_composite(arms)
    target.alpha_composite(torso)
    target.alpha_composite(trousers)

    if frame_index != 117:
        sy = {2: 0, 1: 8, 3: 16, 0: 24}[facing]
        shirt = shirts.crop((0, sy, 8, sy + 8))
        shirt.alpha_composite(shirts.crop((128, sy, 136, sy + 8)))
        shirt_x = max(0, min(8, 4 + dx))
        shirt_y = max(0, min(24, 15 + dy))
        target.alpha_composite(shirt, (shirt_x, shirt_y))

    hair_index = 16 if female else 0
    hx = hair_index * 16 % hair.width
    hy = hair_index * 16 // hair.width * 96
    hair_row = {2: 0, 1: 1, 3: 1, 0: 2}[facing]
    hairstyle = _tint(hair.crop((hx, hy + hair_row * 32, hx + 16, hy + hair_row * 32 + 32)), (120, 80, 45))
    hair_x = max(-4, min(4, dx))
    hair_y = max(-4, min(6, (1 if facing == 0 else 1) + dy))
    # Composite hairstyle clipped cleanly inside the 16×32 frame
    hair_canvas = Image.new('RGBA', (16, 32))
    hair_canvas.paste(hairstyle, (hair_x, hair_y))
    target.alpha_composite(hair_canvas)

    if facing != 0:
        target.alpha_composite(arms)

    if flip:
        target = target.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    return target


def render_farmer_pose_preview(frame_index, gender='female', *, game_root=None, layers=None, farmer_sheet=None, flip=False):
    """Render a recognizable 16×32 visual preview for any FarmerSprite frame (0..125).

    Uses real installed Stardew farmer layers when ``layers`` or ``game_root``
    is supplied, derives an adjusted preview from a composed 64×128
    ``farmer_sheet`` if provided, or renders a stylized recognizable fallback
    pose so Stage previews never fail or lock to walk frames 0..15.
    """
    if type(frame_index) is not int or not 0 <= frame_index <= FARMER_MAX_FRAME:
        raise XnbError(f'Farmer frame index must be between 0 and {FARMER_MAX_FRAME}.')
    gender = str(gender).lower()
    if gender not in ('female', 'male'):
        raise XnbError('Choose Woman or Man for the farmer preview.')
    flip = bool(flip)

    if layers is not None:
        return compose_farmer_frame(layers, frame_index, gender, flip=flip)

    if game_root:
        try:
            root = content_root(game_root)
            names = {'body': 'farmer_girl_base' if gender == 'female' else 'farmer_base',
                     'pants': 'pants', 'shirts': 'shirts', 'hair': 'hairstyles',
                     'skin': 'skinColors', 'shoes': 'shoeColors'}
            paths = {kind: asset_path(root, 'Characters/Farmer/' + name) for kind, name in names.items()}
            dependencies = tuple(stat_key(root, path) for path in paths.values())
            cache_key = ('farmer_pose', gender, frame_index, flip, dependencies)
            cached = _CACHE.get(cache_key)
            if cached is not None:
                _CACHE.move_to_end(cache_key)
                return cached['images'][0].copy()
            loaded_layers = {kind: load_texture(root, 'Characters/Farmer/' + name)[0] for kind, name in names.items()}
            if dependencies != tuple(stat_key(root, path) for path in paths.values()):
                raise XnbError('The farmer artwork changed while loading; please retry.')
            rendered = compose_farmer_frame(loaded_layers, frame_index, gender, flip=flip)
            _remember(cache_key, {'images': (rendered,)})
            return rendered.copy()
        except (XnbError, OSError, ValueError):
            pass

    if isinstance(farmer_sheet, Image.Image) and farmer_sheet.width >= 64 and farmer_sheet.height >= 128:
        fw = farmer_sheet.width // 4
        fh = fw * 2
        if farmer_sheet.height >= 4 * fh:
            facing, _, _ = _pose_meta(frame_index)
            walk_row = {2: 0, 1: 1, 0: 2, 3: 3}[facing]
            base = farmer_sheet.crop((0, walk_row * fh, fw, (walk_row + 1) * fh))
            if (fw, fh) != (16, 32):
                base = base.resize((16, 32), Image.Resampling.NEAREST)
            return _apply_pose_adjustment(base, frame_index, flip=flip)

    return _stylized_farmer_pose(frame_index, gender, flip=flip)


def load_farmer(folder, gender='female'):
    """Return a clothed standard sprite sheet made only from local game layers."""
    gender = str(gender).lower()
    if gender not in ('female', 'male'):
        raise XnbError('Choose Woman or Man for the farmer preview.')
    root = content_root(folder)
    names = {'body': 'farmer_girl_base' if gender == 'female' else 'farmer_base',
             'pants': 'pants', 'shirts': 'shirts', 'hair': 'hairstyles',
             'skin': 'skinColors', 'shoes': 'shoeColors'}
    paths = {kind: asset_path(root, 'Characters/Farmer/' + name) for kind, name in names.items()}
    dependencies = tuple(stat_key(root, path) for path in paths.values())
    key = ('farmer', gender, dependencies)
    cached = _CACHE.get(key)
    if cached is not None:
        _CACHE.move_to_end(key)
        return cached['images'][0].copy(), paths['body'], key
    layers = {kind: load_texture(root, 'Characters/Farmer/' + name)[0] for kind, name in names.items()}
    sheet = compose_farmer(layers, gender)
    if dependencies != tuple(stat_key(root, path) for path in paths.values()):
        raise XnbError('The farmer artwork changed while loading; please retry.')
    _remember(key, {'images': (sheet,)})
    return sheet.copy(), paths['body'], key
