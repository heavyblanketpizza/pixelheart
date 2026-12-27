"""Portable furniture comparison packs and local catalogue editing."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
import re
import stat
import tempfile
from pathlib import Path, PurePosixPath

from PIL import Image


# A piece may include both comparison views, rotations and lighting states.
MAX_CATALOGUE_PIECES = 2048
MAX_PREVIEW_IMAGES = 2048


class CataloguePackError(ValueError):
    """A local development pack cannot be opened or updated."""


def local_asset(root, reference):
    if not isinstance(reference, str) or not reference or "\\" in reference or ":" in reference:
        raise CataloguePackError("Use a relative asset path inside the development pack.")
    relative = PurePosixPath(reference)
    if relative.is_absolute() or any(p in ("", ".", "..") for p in reference.split("/")):
        raise CataloguePackError("Asset paths must stay inside the development pack.")
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise CataloguePackError(f"Missing or external pack asset: {reference}")
    return path


def _json(path, limit=4 * 1024 * 1024):
    try:
        if path.stat().st_size > limit:
            raise CataloguePackError("This development manifest is too large.")
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise CataloguePackError("A development manifest must contain an object.")
        return value
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise CataloguePackError(f"Cannot read the development pack: {exc}") from exc


def _text(value, label, limit=2048):
    if not isinstance(value, str) or not value or len(value) > limit:
        raise CataloguePackError(f"{label} needs text of at most {limit} characters.")
    return value


def _deletion_path(path):
    return path.with_name(f".{path.name}.deletions.json")


def _optional_bytes(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _deletion_state(path):
    if not path.exists():
        return {"format": "meetcute-catalogue-deletions", "version": 1, "deleted_item_ids": []}
    state = _json(path)
    if state.get("format") not in ("meetcute-catalogue-deletions", "pixelheart-catalogue-deletions") or state.get("version") != 1:
        raise CataloguePackError("This catalogue deletion list has an unsupported format.")
    identities = state.get("deleted_item_ids")
    if not isinstance(identities, list) or len(identities) > 4096:
        raise CataloguePackError("A catalogue deletion list needs at most 4096 piece identities.")
    for identity in identities:
        _text(identity, "Deleted piece identity", 256)
    if len(set(identities)) != len(identities):
        raise CataloguePackError("Deleted piece identities must be unique.")
    return state


@dataclass
class DevelopmentPack:
    path: Path
    data: dict
    actor: dict | None

    @property
    def root(self):
        return self.path.parent


def load_development_pack(path):
    path = Path(path).resolve()
    data = _json(path)
    if data.get("format") not in ("meetcute-catalogue-development", "pixelheart-catalogue-development") or data.get("version") != 1:
        raise CataloguePackError("Choose a version 1 furniture catalogue development pack.")
    _text(data.get("title"), "Catalogue title", 256)
    items = data.get("items")
    if not isinstance(items, list) or len(items) > MAX_CATALOGUE_PIECES:
        raise CataloguePackError(f"A catalogue needs a list of at most {MAX_CATALOGUE_PIECES} pieces.")
    seen, images = set(), {}
    total_bytes = 0

    def image(reference, root=None):
        nonlocal total_bytes
        file = local_asset(root or path.parent, reference)
        if not file.is_relative_to(path.parent):
            raise CataloguePackError("An actor image escapes the development pack.")
        if file not in images:
            total_bytes += file.stat().st_size
            if len(images) >= MAX_PREVIEW_IMAGES or total_bytes > 128 * 1024 * 1024:
                raise CataloguePackError("The preview assets exceed the pack size limit.")
            try:
                with Image.open(file) as source:
                    if source.format != "PNG" or source.width * source.height > 4_194_304:
                        raise CataloguePackError("Preview assets must be PNG images of at most 4 megapixels.")
                    source.verify()
                    images[file] = source.size
            except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
                raise CataloguePackError(f"Invalid preview image: {reference}") from exc
        return images[file]

    def animation(frames, size):
        if not isinstance(frames, list) or not 1 <= len(frames) <= 64:
            raise CataloguePackError("A furniture animation needs 1–64 frames.")
        for frame in frames:
            if not isinstance(frame, dict) or image(frame.get("image")) != size:
                raise CataloguePackError("Animation frames must match the furniture preview dimensions.")
            duration = frame.get("duration_ms")
            if type(duration) is not int or not 16 <= duration <= 60_000:
                raise CataloguePackError("Animation frame duration must be 16–60000 milliseconds.")

    def lighting(lights):
        if not isinstance(lights, list) or len(lights) > 16:
            raise CataloguePackError("Use at most 16 light effects per furniture view.")
        for light in lights:
            if not isinstance(light, dict):
                raise CataloguePackError("A light effect must contain its shape, color and position.")
            point = light.get("offset")
            if (not isinstance(point, list) or len(point) != 2
                    or any(type(n) not in (int, float) or not -512 <= n <= 512 for n in point)):
                raise CataloguePackError("Light offsets need bounded pixel positions.")
            for field, low, high in (("radius", .01, 1024), ("intensity", 0, 1)):
                value = light.get(field)
                if type(value) not in (int, float) or not low <= value <= high:
                    raise CataloguePackError(f"Light {field} must be from {low} to {high}.")
            if not isinstance(light.get("color"), str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", light["color"]):
                raise CataloguePackError("Light colors must use #RRGGBB.")
            if light.get("when") not in ("day", "night", "always"):
                raise CataloguePackError("Light timing must be day, night, or always.")
            if type(light.get("requires_power")) is not bool:
                raise CataloguePackError("Every light effect must declare whether it needs power.")
            if light.get("blend", "illuminate") not in ("illuminate", "overlay"):
                raise CataloguePackError("Light blending must be illuminate or overlay.")
            if light.get("mask_channel", "alpha") not in ("alpha", "luminance"):
                raise CataloguePackError("Light masks must use alpha or luminance.")
            if light.get("mask"):
                image(light["mask"])
            elif light.get("blend") == "overlay":
                raise CataloguePackError("A literal light overlay needs its image mask.")

    for item in items:
        if not isinstance(item, dict):
            raise CataloguePackError("Each catalogue piece must be an object.")
        identity = _text(item.get("id"), "Piece identity", 256)
        if identity in seen:
            raise CataloguePackError("Piece identities must be unique.")
        seen.add(identity)
        for key in ("name", "group", "slug"):
            _text(item.get(key), key, 256)
        for side_key in ("collection", "vanilla"):
            side = item.get(side_key)
            if (side_key == "vanilla" and side is None
                    and item.get("collection", {}).get("kind") in ("wall", "floor")):
                continue
            if not isinstance(side, dict):
                raise CataloguePackError("Furniture needs collection and vanilla previews; wall and floor patterns may omit vanilla.")
            for key in ("name", "id", "kind"):
                _text(side.get(key), key, 256)
            views = side.get("views")
            if not isinstance(views, list) or not 1 <= len(views) <= 32:
                raise CataloguePackError("Each comparison side needs 1–32 views.")
            for view in views:
                if not isinstance(view, dict):
                    raise CataloguePackError("A preview view must be an object.")
                _text(view.get("label"), "View label", 128)
                if type(view.get("rotation")) is not int or not 0 <= view["rotation"] <= 3:
                    raise CataloguePackError("A preview rotation must be from 0 to 3.")
                size = image(view.get("image"))
                if list(size) != [view.get("width"), view.get("height")]:
                    raise CataloguePackError("Preview dimensions do not match the supplied image.")
                footprint = view.get("footprint")
                if (not isinstance(footprint, list) or len(footprint) != 2
                        or any(type(n) is not int or not 1 <= n <= 16 for n in footprint)):
                    raise CataloguePackError("Footprints need width and height in tiles, from 1 to 16.")
                for field in ("seat", "sleep"):
                    point = view.get(field)
                    if point is not None and (not isinstance(point, list) or len(point) != 2
                            or any(type(n) not in (int, float) or not -256 <= n <= 512 for n in point)):
                        raise CataloguePackError(f"{field} needs a bounded pixel position.")
                if view.get("foreground") and image(view["foreground"]) != size:
                    raise CataloguePackError("The furniture foreground must match its preview dimensions.")
                if "animation_frames" in view:
                    animation(view["animation_frames"], size)
                states = view.get("states", {})
                if not isinstance(states, dict) or any(k not in ("day_off", "day_on", "night_off", "night_on") for k in states):
                    raise CataloguePackError("Furniture states must describe day/night and on/off combinations.")
                for state in states.values():
                    if not isinstance(state, dict) or image(state.get("image")) != size:
                        raise CataloguePackError("Lighting states must match the furniture preview dimensions.")
                    if "animation_frames" in state:
                        animation(state["animation_frames"], size)
                if "lights" in view:
                    lighting(view["lights"])
                if "window_light" in view:
                    daylight = view["window_light"]
                    if side["kind"].lower() != "window" or not isinstance(daylight, dict):
                        raise CataloguePackError("Window daylight needs a window view and a pane profile.")
                    pane = daylight.get("pane")
                    if (not isinstance(pane, list) or len(pane) != 4
                            or any(type(n) is not int for n in pane)
                            or min(pane[:2]) < 0 or min(pane[2:]) <= 0
                            or pane[0] + pane[2] > size[0] or pane[1] + pane[3] > size[1]):
                        raise CataloguePackError("The window light pane must fit inside its preview image.")
                    if (not isinstance(daylight.get("color"), str)
                            or not re.fullmatch(r"#[0-9a-fA-F]{6}", daylight["color"])):
                        raise CataloguePackError("Window light colors must use #RRGGBB.")
                    intensity = daylight.get("intensity")
                    if type(intensity) not in (int, float) or not 0 <= intensity <= 1:
                        raise CataloguePackError("Window light intensity must be from 0 to 1.")
                    opacity = daylight.get("night_opacity", 0)
                    if type(opacity) not in (int, float) or not 0 <= opacity <= 1:
                        raise CataloguePackError("Window night opacity must be from 0 to 1.")
    backgrounds = data.get("backgrounds", [])
    if not isinstance(backgrounds, list) or len(backgrounds) > 16:
        raise CataloguePackError("Use at most 16 room backgrounds.")
    for background in backgrounds:
        if not isinstance(background, dict):
            raise CataloguePackError("A room background must be an object.")
        _text(background.get("name"), "Background name", 128)
        _text(background.get("id"), "Background identity", 128)
        image(background.get("image"))
    actor = None
    if data.get("actor"):
        actor_path = local_asset(path.parent, data["actor"])
        actor = _json(actor_path, 128 * 1024)
        if actor.get("format") not in ("meetcute-preview-actor", "pixelheart-preview-actor"):
            raise CataloguePackError("This preview actor format is not supported.")
        for field in ("foot_anchor", "native_position_anchor", "native_sleeping_draw_offset"):
            point = actor.get(field)
            if point is not None and (not isinstance(point, list) or len(point) != 2
                    or any(type(n) not in (int, float) or not -256 <= n <= 256 for n in point)):
                raise CataloguePackError("Farmer anchors need bounded pixel positions.")
        offsets = actor.get("native_seated_draw_offset", {})
        if not isinstance(offsets, dict):
            raise CataloguePackError("Seated farmer offsets must map directions to pixel positions.")
        for direction, point in offsets.items():
            if (direction not in ("south", "east", "north", "west") or not isinstance(point, list)
                    or len(point) != 2 or any(type(n) not in (int, float) or not -256 <= n <= 256 for n in point)):
                raise CataloguePackError("Seated farmer offsets need bounded pixel positions.")
        frames = actor.get("frames")
        if not isinstance(frames, dict):
            raise CataloguePackError("The farmer preview needs walking frames.")
        for direction in ("south", "east", "north", "west"):
            entries = frames.get(direction)
            if not isinstance(entries, list) or not 1 <= len(entries) <= 32:
                raise CataloguePackError("The farmer preview needs frames for all four walking directions.")
            for reference in entries:
                image(reference, actor_path.parent)
        for state in ("idle", "seated"):
            poses = actor.get(state, {})
            if not isinstance(poses, dict) or any(k not in frames for k in poses):
                raise CataloguePackError("Actor poses must use the four walking directions.")
            for reference in poses.values():
                image(reference, actor_path.parent)
        for state in ("sleeping", "bed_awake"):
            if actor.get(state):
                image(actor[state], actor_path.parent)
        actor = {**actor, "root": actor_path.parent}
    deleted = set(_deletion_state(_deletion_path(path))["deleted_item_ids"])
    if deleted:
        data = {**data, "items": [item for item in items if item["id"] not in deleted]}
    return DevelopmentPack(path, data, actor)


def delete_development_item(path, item_id):
    """Persist one hidden item ID while preserving the source pack and artwork.

    The per-manifest sidecar survives regeneration of a development pack.
    Reload edits detected during preparation instead of overwriting them with
    a stale UI copy. Only the deletion sidecar is replaced atomically.
    """
    path = Path(path).resolve()
    state_path = _deletion_path(path)
    _text(item_id, "Piece identity", 256)
    for _attempt in range(3):
        temporary = None
        try:
            original = path.read_bytes()
            original_state = _optional_bytes(state_path)
            current = load_development_pack(path)
            state = _deletion_state(state_path)
            if path.read_bytes() != original or _optional_bytes(state_path) != original_state:
                continue
            if not any(item["id"] == item_id for item in current.data["items"]):
                raise CataloguePackError("This piece is no longer in the catalogue. Reload to see the current list.")
            candidate = {**state, "deleted_item_ids": [*state["deleted_item_ids"], item_id]}
            payload = json.dumps(candidate, ensure_ascii=False, indent=2) + "\n"
            mode = stat.S_IMODE(state_path.stat().st_mode) if state_path.exists() else 0o600
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix=f".{path.name}-deletion-", suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, mode)
            _deletion_state(temporary)
            if path.read_bytes() != original or _optional_bytes(state_path) != original_state:
                continue
            os.replace(temporary, state_path)
            temporary = None
            data = {**current.data, "items": [item for item in current.data["items"] if item["id"] != item_id]}
            return DevelopmentPack(path, data, current.actor)
        except OSError as exc:
            raise CataloguePackError(f"Cannot save the catalogue deletion: {exc}") from exc
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    raise CataloguePackError("The catalogue kept changing while deleting this piece. Reload and try again.")


def discover_development_packs(roots):
    """Search bounded local project trees without following linked folders."""
    found, visited, remaining = [], set(), 4096
    for base in roots:
        base = Path(base).resolve()
        if not base.is_dir():
            continue
        for directory, folders, files in os.walk(base, followlinks=False):
            here = Path(directory)
            remaining -= 1
            if remaining < 0:
                return found
            folders[:] = sorted(f for f in folders if not f.startswith(".") and not (here / f).is_symlink())
            if len(here.relative_to(base).parts) >= 5:
                folders[:] = []
            if "pack.json" not in files:
                continue
            file = here / "pack.json"
            if file.is_symlink() or file in visited:
                continue
            visited.add(file)
            try:
                data = _json(file)
                if data.get("format") in ("meetcute-catalogue-development", "pixelheart-catalogue-development") and data.get("version") == 1:
                    found.append((file, _text(data.get("title"), "Catalogue title", 256)))
            except CataloguePackError:
                continue
    return found
