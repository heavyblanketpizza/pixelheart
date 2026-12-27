"""Preserve HD sheets and map dialogue expressions to their full-resolution cells."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
from struct import unpack

from PIL import Image

from .artwork import MAX_ARTWORK_BYTES, MAX_ARTWORK_PIXELS, portrait_scale
from .installation import _compare_semver, _parse_semver


SCALE_UP_ID = "Arborsm.ScaleUpUnofficial"
SCALE_UP_MIN_VERSION = "2.7.0"
SCALE_UP_URL = "https://www.nexusmods.com/stardewvalley/mods/36813"
SCALE_UP_TOKEN = "{{" + SCALE_UP_ID + "/Assets}}"


def require_scale_up(dependencies: list[dict]) -> None:
    """Merge the runtime requirement without weakening an author's higher minimum."""
    for entry in dependencies:
        if entry["UniqueID"].casefold() == SCALE_UP_ID.casefold():
            entry["IsRequired"] = True
            current = _parse_semver(entry.get("MinimumVersion", ""))
            if current is None or _compare_semver(current, _parse_semver(SCALE_UP_MIN_VERSION)) < 0:
                entry["MinimumVersion"] = SCALE_UP_MIN_VERSION
            return
    dependencies.append({"UniqueID": SCALE_UP_ID, "MinimumVersion": SCALE_UP_MIN_VERSION, "IsRequired": True})


def _layout(source) -> tuple[int, int]:
    """Read only the PNG header. Full validation belongs to the artwork importer."""
    if not source:
        return 0, 0
    try:
        if isinstance(source, bytes):
            if len(source) > MAX_ARTWORK_BYTES:
                return 0, 0
            header = source[:24]
        else:
            source = Path(source)
            if not source.is_file() or source.stat().st_size > MAX_ARTWORK_BYTES:
                return 0, 0
            with source.open("rb") as stream:
                header = stream.read(24)
        if len(header) != 24 or not header.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"):
            return 0, 0
        width, height = unpack(">II", header[16:])
        if width * height > MAX_ARTWORK_PIXELS:
            return 0, 0
        scale = portrait_scale(width, height, minimum_rows=1)
        return (scale, 2 * (height // (64 * scale))) if scale else (0, 0)
    except (TypeError, ValueError, OSError):
        return 0, 0


def _scale(source) -> int:
    return _layout(source)[0]


def _expression_assets(pack, target, filename, scale, count, files, patches):
    """Map each dialogue rectangle to one full-resolution expression.

    On Stardew 1.6.15, dialogue can use the physical texture width even with
    Scale Up's logical-width hook installed. At Scale 1 both paths agree on
    the same coordinates. PixelReplacements draws the HD cell at that slot.
    Content Patcher reads each cell directly from the unchanged sheet.
    """
    size = 64 * scale
    blank = f"assets/hd-portraits/cell-{size}.png"
    if blank not in files:
        output = BytesIO()
        with Image.new("RGBA", (size, size)) as canvas:
            canvas.save(output, format="PNG")
        files[blank] = output.getvalue()
    replacements = []
    for index in range(count):
        asset = f"Mods/{pack}/{target}/{index}"
        patches.append({"Action": "Load", "Target": asset, "FromFile": blank})
        patches.append({
            "Action": "EditImage", "Target": asset, "FromFile": filename,
            "FromArea": {"X": index % 2 * size, "Y": index // 2 * size, "Width": size, "Height": size},
            "ToArea": {"X": 0, "Y": 0, "Width": size, "Height": size},
            "PatchMode": "Replace",
        })
        row, column = divmod(index, 2 * scale)
        replacements.append({"X": column * 64, "Y": row * 64, "FromAsset": asset})
    return {"Asset": target, "Scale": 1, "PixelReplacements": replacements}


def register_portraits(manifest, changes, files, artwork_paths) -> bool:
    """Register the actual exported targets, including variant, event and cast art.

    Scale Up 2.7 reads a Dictionary<string, List<ScaleUpData>> at its Assets
    token. The key identifies the pack and each Asset must match its Load target.
    Flattened companion packs already bring their own registration patches.
    """
    registered = {
        row["Asset"]
        for patch in changes if patch.get("Target") == SCALE_UP_TOKEN
        for rows in patch["Entries"].values() for row in rows
    }
    entries, cells = [], []
    for patch in changes:
        target = patch.get("Target", "")
        if patch.get("Action") != "Load" or not target.startswith("Portraits/") or target in registered:
            continue
        filename = patch["FromFile"]
        scale, count = _layout(artwork_paths.get(filename, files.get(filename)))
        if scale > 1:
            entries.append(_expression_assets(manifest["UniqueID"], target, filename, scale, count, files, cells))
            registered.add(target)
    if entries:
        changes.extend(cells)
        changes.append({"Action": "EditData", "Target": SCALE_UP_TOKEN, "Entries": {manifest["UniqueID"]: entries}})
    if registered:
        require_scale_up(manifest.setdefault("Dependencies", []))
    return bool(registered)


def project_uses_hd_portraits(document, project_file) -> bool:
    """Detect the runtime before export, using selected project artwork only."""
    if not project_file:
        return False
    from .projects import APPEARANCE_VARIANTS, project_path, resolve_artwork
    from .world import asset_path

    for variant in (None, *APPEARANCE_VARIANTS):
        try:
            if _scale(resolve_artwork(document, project_file, "portrait", variant=variant)) > 1:
                return True
        except ValueError:
            continue
    for person in document.get("world", {}).get("characters", []):
        ref = person.get("artwork", {}).get("portrait")
        try:
            if ref and _scale(asset_path(ref, project_path(project_file).parent)) > 1:
                return True
        except ValueError:
            continue
    # Only outfits and temporary actors referenced by ready scenes are exported.
    # Compiling without a root resolves those IDs without reading any art files.
    if document.get("event_assets"):
        from .event_assets import parse_event_assets, resolve_event_asset_path
        from .story_compiler import compile_event_pack

        character = document.get("character", {})
        ready = [event for event in character.get("events", []) if isinstance(event, dict)
                 and event.get("schema_version") == 2 and event.get("status") == "ready"]
        if not ready:
            return False
        try:
            assets = parse_event_assets(document["event_assets"])
            if not any(item.portrait_ref for item in (*assets.outfits, *assets.temp_actors)):
                return False
            compiled = compile_event_pack({**character, "events": ready}, assets, world=document.get("world"))
            for event in compiled.compiled_events:
                items = [assets.get_outfit(key) for key in event.used_outfits]
                items.extend(assets.get_temp_actor(key) for key, _ in event.used_temp_actors)
                for item in items:
                    if item and item.portrait_ref and not getattr(item, "vanilla_texture", False):
                        path = resolve_event_asset_path(item.portrait_ref, project_path(project_file).parent)
                        if _scale(path) > 1:
                            return True
        except ValueError:
            # The editor can still have unfinished scenes during a preflight.
            return False
    return False
