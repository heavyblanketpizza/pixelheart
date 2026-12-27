"""Portable JSON projects and local artwork, independent of the desktop UI.

Artwork references are relative to the JSON file. A reference is either a string
or ``{"original": path, "prepared": path | None, "selected": "original"}``.
The selected value may be ``prepared`` when a prepared file is available, or
``painted`` for a version saved from the pixel painter, or ``generated`` for an
approved AI designer preview. A sheet drawn from
scratch has a ``painted`` path and no original. Optional
``artwork.variants`` contains seasonal and beach sets with their own portrait and
sprite references. Unknown JSON metadata is retained throughout; storage does
not require an export-ready character. None of the public functions mutate the
supplied document.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import tempfile
from datetime import datetime, timezone
from copy import deepcopy
import uuid

from .validation import EDITABLE_FIELDS, NESTED_FIELDS, DraftValidationError, infer_legacy_gender, validate_draft
from .catalog import validate_catalog, CatalogValidationError
from .gift_reactions import is_gift_dialogue
from .provenance import source_metadata
from .story_planning import normalize_storyline
from .world import WorldError, normalize_world, world_asset_references, asset_path as world_asset_path, copy_world_assets
from .pixel_layers import LayerFileError, copy_layer_files
from .event_assets import (
    EventAssetError,
    copy_event_assets,
    event_asset_file_references,
    parse_event_assets,
    resolve_event_asset_path,
    serialize_event_assets,
)
from .custom_items import (
    CustomItemError,
    MAX_CUSTOM_ITEM_BYTES,
    resolve_custom_item_path,
)


PROJECT_FORMAT = "meetcute-project"
PROJECT_VERSION = 1
PROJECT_FILENAME = "character.json"
MAX_PROJECT_BYTES = 64 * 1024 * 1024
ARTWORK_KINDS = {"portrait", "sprite"}
_ARTWORK_FOLDERS = {"original": "originals", "prepared": "prepared", "painted": "painted", "generated": "generated"}
ARTWORK_VERSIONS = tuple(_ARTWORK_FOLDERS)
APPEARANCE_VARIANTS = {
    "spring": "Spring",
    "summer": "Summer",
    "fall": "Fall",
    "winter": "Winter",
    "beach": "Beach",
}
_NESTED_KEYS = {
    "dialogues": {"id", "trigger", "text", "source", "source_history", "alternatives"},
    "schedule": {"id", "time", "location", "x", "y", "facing", "activity"},
    "events": {"id", "name", "hearts", "location", "description", "story"},
    "relationships": {"id", "name", "relation", "game_relation", "export_to_game", "description", "story"},
}


class ProjectError(ValueError):
    """A project or artwork file could not be safely read or saved."""


def new_project(*, story_starter=None) -> dict:
    """Return a fresh character; explicitly opt in to a removable story outline.

    Storage and migration call this without an option. Never seed authored
    chapters into an imported project merely because its storyline is absent.
    """
    now = datetime.now(timezone.utc).isoformat()
    document = {
        "format": PROJECT_FORMAT,
        "version": PROJECT_VERSION,
        "character": {
            "id": str(uuid.uuid4()),
            "game_namespace": "MeetCute",
            "name": "New character",
            "internal_name": "NewCharacter",
            "tagline": "",
            "pronouns": "they/them",
            "gender": "Undefined",
            "occupation": "",
            "bio": "",
            "age": "adult",
            "romanceable": True,
            "season": "spring",
            "day": 1,
            "manners": "neutral",
            "social_anxiety": "neutral",
            "optimism": "neutral",
            "home_map": "Town",
            "home_x": 32,
            "home_y": 62,
            "dialogues": [{"id": str(uuid.uuid4()), "trigger": "Introduction", "text": "Hello! It's lovely to meet you.$h"}],
            "schedule": [{"id": str(uuid.uuid4()), "time": "600", "location": "Town", "x": 32, "y": 62, "facing": "down", "activity": ""}],
            "gifts": {"love": [], "like": [], "dislike": [], "hate": []},
            "events": [],
            "relationships": [],
            "storyline": normalize_storyline(),
            "created_at": now,
            "updated_at": now,
        },
        "artwork": {"portrait": None, "sprite": None},
    }
    if story_starter is not None:
        from .story_planning import preview_story_starter, apply_story_starter
        character = document["character"]
        character = apply_story_starter(character, preview_story_starter(character, starter=story_starter))
        character["storyline"]["starter_origin"] = {
            "version": 1, "starter": story_starter, "sha256": _story_starter_digest(character),
        }
        document["character"] = character
    return document


def _story_starter_digest(character):
    storyline = deepcopy(character.get("storyline", {}))
    if isinstance(storyline, dict):
        storyline.pop("starter_origin", None)
    payload = {"storyline": storyline, "events": character.get("events", []),
               "relationships": character.get("relationships", [])}
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def untouched_story_starter(character):
    """Whether bulk removal can discard only the exact preloaded story drafts."""
    if not isinstance(character, dict) or not isinstance(character.get("storyline"), dict):
        return False
    origin = character["storyline"].get("starter_origin")
    if not isinstance(origin, dict) or origin.get("version") != 1 or not isinstance(origin.get("sha256"), str):
        return False
    try:
        if _story_starter_digest(character) != origin["sha256"]:
            return False
    except (TypeError, ValueError, RecursionError):
        return False
    events = character.get("events", [])
    if not isinstance(events, list) or any(not isinstance(event, dict) or not isinstance(event.get("id"), str) for event in events):
        return False
    event_ids = {event["id"] for event in events}
    life = character.get("life", {})
    if not isinstance(life, dict):
        return False
    for kind in ("dialogues", "routines", "spouse_dialogue"):
        rows = life.get(kind, [])
        if not isinstance(rows, list):
            return False
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("conditions", {}), dict):
                return False
            conditions = row.get("conditions", {})
            previous = conditions.get("after_event_id", "")
            if not isinstance(previous, str) or previous in event_ids:
                return False
    return True


def clear_story_starter(character):
    """Return a blank story only while the removable preload is untouched."""
    if not untouched_story_starter(character):
        raise ProjectError("This starter has authored changes or linked daily-life rules. Remove individual chapters or events, or use Undo to review your changes.")
    result = deepcopy(character)
    result["storyline"] = normalize_storyline()
    result["events"] = []
    return result


def project_path(path: str | os.PathLike) -> Path:
    """Resolve a JSON filename or a project folder (including a new folder)."""
    candidate = Path(path).expanduser()
    if candidate.is_dir() or not candidate.suffix:
        candidate = candidate / PROJECT_FILENAME
    return candidate.absolute()


def _check_json(value, ancestors=None):
    """Reject lossy JSON conversion, nonfinite numbers and circular structures."""
    if type(value) is str:
        value.encode("utf-8")
        return
    if value is None or type(value) in (int, bool):
        return
    if type(value) is float and math.isfinite(value):
        return
    if type(value) not in (dict, list):
        raise ProjectError("Project values must be JSON objects, lists, text, or finite numbers.")
    ancestors = set() if ancestors is None else ancestors
    if id(value) in ancestors:
        raise ProjectError("Project data contains a circular reference.")
    ancestors.add(id(value))
    try:
        if isinstance(value, dict) and any(not isinstance(key, str) for key in value):
            raise ProjectError("Project object keys must be text.")
        if isinstance(value, dict):
            for key in value:
                key.encode("utf-8")
        for item in value.values() if isinstance(value, dict) else value:
            _check_json(item, ancestors)
    finally:
        ancestors.remove(id(value))


def _json_copy(value):
    try:
        _check_json(value)
        return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError, RecursionError) as exc:
        if isinstance(exc, ProjectError):
            raise
        raise ProjectError(f"Project data cannot be serialized: {exc}") from exc


def _relative_path(reference: str) -> Path:
    if not isinstance(reference, str) or not reference or "\x00" in reference:
        raise ProjectError("Artwork paths must be nonempty relative text paths.")

    normalized = reference.replace("\\", "/")
    path = Path(normalized)
    if (PureWindowsPath(reference).anchor or
            ".." in path.parts or ":" in normalized or not path.parts):
        raise ProjectError("Artwork paths must stay inside the project folder.")
    return path


def _asset_path(reference: str, root: Path) -> Path:
    path = root / _relative_path(reference)
    try:
        if not path.resolve().is_relative_to(root.resolve()):
            raise ProjectError("Artwork paths must stay inside the project folder; external symlinks are not allowed.")
    except (OSError, RuntimeError) as exc:
        raise ProjectError(f"Cannot resolve artwork path: {exc}") from exc
    return path


def _validate_artwork(record):
    if record is None:
        return
    if isinstance(record, str):
        _relative_path(record)
        return
    if not isinstance(record, dict):
        raise ProjectError("Artwork must be a relative path, a preparation record, or null.")
    for key in ARTWORK_VERSIONS:
        if record.get(key) is not None:
            _relative_path(record[key])
    selected = record.get("selected", "original")
    if not isinstance(selected, str) or selected not in ARTWORK_VERSIONS:
        raise ProjectError("Artwork selection must be 'original', 'prepared', 'painted' or 'generated'.")
    if record.get(selected) is None:
        raise ProjectError(f"Artwork selection '{selected}' needs a relative file path.")
    if not any(record.get(key) for key in ("original", "painted", "generated")):
        raise ProjectError("An artwork preparation record must preserve its original file path.")
    try:
        record.update(source_metadata(record))
    except ValueError as exc:
        raise ProjectError(str(exc)) from exc


def _validate_variants(artwork):
    variants = artwork.get("variants", {})
    if not isinstance(variants, dict):
        raise ProjectError("Artwork appearance variants must be a JSON object.")
    for variant, appearance in variants.items():
        if variant not in APPEARANCE_VARIANTS:
            raise ProjectError(f"Unknown artwork appearance variant: {variant!r}.")
        if not isinstance(appearance, dict):
            raise ProjectError(f"The {APPEARANCE_VARIANTS[variant]} artwork set must be a JSON object.")
        for kind in ARTWORK_KINDS:
            _validate_artwork(appearance.get(kind))
    return variants


def _artwork_sets(artwork):
    """Iterate the default and optional sets in an already validated document."""
    yield artwork
    yield from artwork.get("variants", {}).values()


def _validate_character(character):
    if not isinstance(character, dict):
        raise ProjectError("The project's character must be a JSON object.")
    for entry in character.get("dialogues", []) if isinstance(character.get("dialogues", []), list) else []:
        if isinstance(entry, dict):
            try:
                entry.update(source_metadata(entry))
            except ValueError as exc:
                raise ProjectError(str(exc)) from exc
    if character.get("age", "adult") != "adult":
        raise ProjectError("MEETC#TE creates adult love-interest NPCs only. Choose adult.")
    for key in ("id", "created_at", "updated_at"):
        if key in character and (not isinstance(character[key], str) or not character[key] or "\x00" in character[key]):
            raise ProjectError(f"Character {key} must be nonempty text.")


    if character.get("routine") is not None:
        from .routine import routine_structure_issues
        r_issues = [i for i in routine_structure_issues(character["routine"]) if i.get("level") == "error"]
        if r_issues:
            details = "; ".join(f"{i.get('field', 'routine')}: {i.get('message', '')}" for i in r_issues[:6])
            raise ProjectError(f"Invalid routine data: {details}")

    authored = {key: value for key, value in character.items() if key in EDITABLE_FIELDS}
    for key in ("name", "internal_name", "home_map"):
        if isinstance(authored.get(key), str) and not authored[key].strip():
            authored.pop(key)
    for key, known in _NESTED_KEYS.items():
        if isinstance(authored.get(key), list) and key not in {"events", "relationships"}:
            authored[key] = [{field: item for field, item in entry.items()
                              if field in known and (field != "alternatives" or is_gift_dialogue(entry))}
                             if isinstance(entry, dict) else entry for entry in authored[key]]
    if isinstance(authored.get("gifts"), dict):
        authored["gifts"] = {key: value for key, value in authored["gifts"].items()
                             if key in {"love", "like", "dislike", "hate", "neutral", "reactions"}}
    try:
        return validate_draft(authored)
    except DraftValidationError as exc:
        details = "; ".join(f"{key}: {message}" for key, message in exc.errors.items())
        raise ProjectError(f"Invalid character data: {details}") from exc


def _document(value) -> dict:
    document = _json_copy(value)
    if not isinstance(document, dict):
        raise ProjectError("A project must contain a JSON object.")
    if "character" not in document:
        if "format" in document or "version" in document or not {"id", "name", "internal_name"}.intersection(document):
            raise ProjectError("This file does not contain a MEETC#TE character project.")

        artwork = document.pop("artwork", {"portrait": None, "sprite": None})
        document = {"character": document, "artwork": artwork}
    if document.get("format", PROJECT_FORMAT) not in (PROJECT_FORMAT, "pixelheart-project"):
        raise ProjectError("This file is not a MEETC#TE project.")
    version = document.get("version", 0)
    if type(version) is not int or version not in (0, PROJECT_VERSION):
        raise ProjectError(f"Unsupported MEETC#TE project version: {version!r}.")
    validated = _validate_character(document["character"])
    defaults = new_project()["character"]

    defaults.pop("game_namespace")


    if "gender" not in document["character"]:
        defaults["gender"] = infer_legacy_gender(document["character"].get("pronouns"))

    defaults.update({key: [] for key in NESTED_FIELDS - {"gifts"}})
    if "internal_name" not in document["character"]:
        name = document["character"].get("name", "NewCharacter")
        internal = re.sub(r"[^A-Za-z0-9_]", "", name)
        defaults["internal_name"] = (internal if internal and internal[0].isalpha() else "NPC" + internal)[:64]
    character = {**defaults, **document["character"]}
    if "life" in validated:
        character["life"] = validated["life"]
    if "storyline" in validated:
        character["storyline"] = validated["storyline"]
    for key in _NESTED_KEYS:
        if key in {"events", "relationships"}:


            character[key] = validated.get(key, [])
        else:
            character[key] = [{**entry, **normalized}
                              for entry, normalized in zip(character[key], validated.get(key, []))]
    artwork = document.get("artwork", {})
    if not isinstance(artwork, dict):
        raise ProjectError("The project's artwork must be a JSON object.")
    for kind in ARTWORK_KINDS:
        artwork.setdefault(kind, None)
        _validate_artwork(artwork[kind])
    _validate_variants(artwork)
    document.update(format=PROJECT_FORMAT, version=PROJECT_VERSION, character=character, artwork=artwork)
    if "world" in document:
        try:
            world = normalize_world(document["world"])
            for companion in world["characters"]:
                authored = companion["character"]
                age = authored.get("age", "adult")
                if age not in ("adult", "teen", "child") or (age != "adult" and authored.get("romanceable", False)):
                    raise WorldError("Supporting cast may be Adult, Teen, or Child; romance is adult only.")
                prepared = {**authored, "age": "adult", "id": authored.get("id", companion["id"])}
                companion["character"] = _document({"character": prepared, "artwork": {}})["character"]
                companion["character"]["age"] = age
            document["world"] = world
        except WorldError as exc:
            raise ProjectError(str(exc)) from exc
    if "item_catalog" in document:
        try:
            document["item_catalog"] = validate_catalog(document["item_catalog"])
        except CatalogValidationError as exc:
            raise ProjectError(f"Invalid saved item catalog: {exc}") from exc
    if "event_assets" in document:
        try:
            document["event_assets"] = serialize_event_assets(parse_event_assets(document["event_assets"]))
        except EventAssetError as exc:
            raise ProjectError(f"Invalid saved event assets: {exc}") from exc
    return document


def _custom_item_sprite_refs(character: dict) -> list[str]:
    """Return every relative sprite path referenced by ``character['custom_items']``."""
    raw_items = character.get("custom_items") if isinstance(character, dict) else None
    if not isinstance(raw_items, list):
        return []
    refs: list[str] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        sprite_ref = item.get("sprite_ref")
        if isinstance(sprite_ref, str) and sprite_ref.strip():
            refs.append(sprite_ref)
        elif isinstance(sprite_ref, dict):
            for version in ARTWORK_VERSIONS:
                val = sprite_ref.get(version)
                if isinstance(val, str) and val.strip():
                    refs.append(val)
    return refs


def _copy_custom_item_assets(character: dict, source_root: Path, destination_root: Path) -> None:
    """Safely and atomically copy referenced custom item PNGs during Save As / backup."""
    for reference in _custom_item_sprite_refs(character):
        try:
            source = resolve_custom_item_path(source_root, reference)
            destination = resolve_custom_item_path(destination_root, reference)
        except CustomItemError as exc:
            raise ProjectError(str(exc)) from exc
        if source is None or destination is None or not source.exists():
            continue
        if source.is_symlink():
            try:
                if not source.resolve().is_relative_to(source_root.resolve()):
                    raise ProjectError("Custom item sprite paths cannot escape the project folder via symlinks.")
            except (OSError, RuntimeError) as exc:
                raise ProjectError(f"Cannot resolve custom item sprite path: {exc}") from exc
        try:
            if source.stat().st_size > MAX_CUSTOM_ITEM_BYTES:
                raise ProjectError(f"Custom item sprite {source.name} exceeds the {MAX_CUSTOM_ITEM_BYTES}-byte size limit.")
            payload = source.read_bytes()
        except OSError as exc:
            raise ProjectError(f"Could not read custom item sprite '{source.name}': {exc}") from exc
        if destination.is_symlink():
            raise ProjectError("Refusing to copy a custom item sprite through a symlink.")
        if destination.exists():
            try:
                if destination.read_bytes() != payload:
                    raise ProjectError(f"Destination custom item sprite '{destination.name}' has conflicting contents.")
            except OSError as exc:
                raise ProjectError(f"Could not inspect destination custom item sprite '{destination.name}': {exc}") from exc
            continue
        temporary = None
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="wb", dir=destination.parent, prefix=".meetcute-", suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, destination)
        except OSError as exc:
            raise ProjectError(f"Could not copy custom item sprite '{source.name}': {exc}") from exc
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def _check_asset_locations(document: dict, file: Path):
    seen_artwork: set[str] = set()
    for appearance in _artwork_sets(document["artwork"]):
        for kind in ARTWORK_KINDS:
            record = appearance.get(kind)
            references = [record] if isinstance(record, str) else [record.get(key) for key in ARTWORK_VERSIONS] if record else []
            for reference in references:
                if reference is None:
                    continue
                if isinstance(reference, str):
                    if reference in seen_artwork:
                        continue
                    seen_artwork.add(reference)
                _asset_path(reference, file.parent)
    if "world" in document:
        try:
            seen_world: set[str] = set()
            for reference in world_asset_references(document["world"], normalized=True):
                if isinstance(reference, str):
                    if reference in seen_world:
                        continue
                    seen_world.add(reference)
                world_asset_path(reference, file.parent)
        except WorldError as exc:
            raise ProjectError(str(exc)) from exc
    if "event_assets" in document:
        try:
            seen_events: set[str] = set()
            for reference in event_asset_file_references(document["event_assets"]):
                if isinstance(reference, str):
                    if reference in seen_events:
                        continue
                    seen_events.add(reference)
                resolve_event_asset_path(reference, file.parent)
        except EventAssetError as exc:
            raise ProjectError(str(exc)) from exc
    character = document.get("character")
    if isinstance(character, dict) and isinstance(character.get("custom_items"), list):
        try:
            seen_custom: set[str] = set()
            for item in character["custom_items"]:
                if isinstance(item, dict) and item.get("sprite_ref") is not None:
                    sprite_ref = item["sprite_ref"]
                    if isinstance(sprite_ref, str):
                        if sprite_ref in seen_custom:
                            continue
                        seen_custom.add(sprite_ref)
                    resolve_custom_item_path(file.parent, sprite_ref)
            for reference in _custom_item_sprite_refs(character):
                if reference in seen_custom:
                    continue
                seen_custom.add(reference)
                resolve_custom_item_path(file.parent, reference)
        except CustomItemError as exc:
            raise ProjectError(str(exc)) from exc


def load_project(path: str | os.PathLike) -> dict:
    """Load a current or legacy JSON project, retaining identity and metadata."""
    file = project_path(path)
    try:
        with file.open("rb") as stream:
            data = stream.read(MAX_PROJECT_BYTES + 1)
        if len(data) > MAX_PROJECT_BYTES:
            raise ProjectError("Project JSON exceeds the 64 MiB size limit.")
        document = _document(json.loads(data.decode("utf-8-sig")))
        _check_asset_locations(document, file)
        return document
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ProjectError(f"Could not open project '{file.name}': {exc}") from exc


def save_project(document: dict, path: str | os.PathLike) -> Path:
    """Atomically save JSON. Existing files survive validation and write failures."""
    file = project_path(path)
    normalized = _document(document)
    _check_asset_locations(normalized, file)
    temporary = None
    try:
        payload = (json.dumps(normalized, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
        if len(payload) > MAX_PROJECT_BYTES:
            raise ProjectError("Project JSON exceeds the 64 MiB size limit.")
        if file.is_symlink():
            raise ProjectError("Refusing to overwrite a project file through a symlink.")
        file.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="wb", dir=file.parent, prefix=".meetcute-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, file)
        return file
    except (OSError, UnicodeError) as exc:
        raise ProjectError(f"Could not save project '{file.name}': {exc}") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def resolve_artwork(document: dict, project_file: str | os.PathLike, kind: str, *, variant: str | None = None) -> Path | None:
    """Resolve a set's selected image; an unset variant has no default fallback.

    Missing files remain editable references. Omit ``variant`` for default art.
    """
    if kind not in ARTWORK_KINDS:
        raise ProjectError("Artwork kind must be 'portrait' or 'sprite'.")
    if not isinstance(document, dict) or not isinstance(document.get("artwork", {}), dict):
        raise ProjectError("The project's artwork must be a JSON object.")
    artwork = document.get("artwork", {})
    if variant is not None:
        if not isinstance(variant, str) or variant not in APPEARANCE_VARIANTS:
            raise ProjectError(f"Unknown artwork appearance variant: {variant!r}.")
        artwork = _validate_variants(artwork).get(variant, {})
    record = artwork.get(kind)
    _validate_artwork(record)
    if record is None:
        return None
    reference = record if isinstance(record, str) else record[record.get("selected", "original")]
    return _asset_path(reference, project_path(project_file).parent)


def _copy_artwork(source, project_file, kind, category, *, payload=None):
    if kind not in ARTWORK_KINDS:
        raise ProjectError("Artwork kind must be 'portrait' or 'sprite'.")
    root = project_path(project_file).parent
    source = Path(source).expanduser()
    temporary = None
    try:
        directory = _asset_path(f"artwork/{category}", root)
        directory.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        opened = io.BytesIO(payload) if payload is not None else source.open("rb")
        with opened as incoming, tempfile.NamedTemporaryFile(mode="wb", dir=directory, prefix=".import-", suffix=".tmp", delete=False) as outgoing:
            temporary = Path(outgoing.name)
            while chunk := incoming.read(1024 * 1024):
                digest.update(chunk)
                outgoing.write(chunk)
            outgoing.flush()
            os.fsync(outgoing.fileno())
        extension = source.suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,10}", extension):
            extension = ".bin"
        reference = f"artwork/{category}/{kind}-{digest.hexdigest()}{extension}"
        destination = _asset_path(reference, root)
        if destination.is_symlink():
            raise ProjectError("Refusing to import artwork through a symlink.")
        if destination.exists():
            with destination.open("rb") as existing:
                if hashlib.file_digest(existing, "sha256").hexdigest() != digest.hexdigest():
                    raise ProjectError("An existing artwork file has conflicting contents; it was not overwritten.")
        else:
            os.replace(temporary, destination)
        return reference
    except (OSError, ValueError) as exc:
        if isinstance(exc, ProjectError):
            raise
        raise ProjectError(f"Could not import artwork '{source.name}': {exc}") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def import_artwork(source: str | os.PathLike, project_file: str | os.PathLike, kind: str) -> str:
    """Copy original bytes into a content-addressed file and return its relative path."""
    return _copy_artwork(source, project_file, kind, "originals")


def import_painted_artwork(payload: bytes, project_file: str | os.PathLike, kind: str) -> str:
    """Store a flattened PNG from the painter under a content-addressed name."""
    return _copy_artwork("painted.png", project_file, kind, "painted", payload=bytes(payload))


def import_generated_artwork(payload: bytes, project_file: str | os.PathLike, kind: str) -> str:
    """Store an approved, game-sized sheet separately from uploads and paintings."""
    return _copy_artwork("generated.png", project_file, kind, "generated", payload=bytes(payload))


def copy_project(document: dict, source_project_file: str | os.PathLike, destination_project_file: str | os.PathLike) -> Path:
    """Save As with every artwork version, its layers and verified artist metadata.

    The source project is left untouched.

    Load the returned path to obtain the copied document's new artwork references.
    The destination JSON is replaced only after all required images are copied.
    """
    copied = _document(document)
    source_file = project_path(source_project_file)
    destination_file = project_path(destination_project_file)
    _check_asset_locations(copied, source_file)
    if destination_file.is_symlink():
        raise ProjectError("Refusing to overwrite a project file through a symlink.")
    if source_file.resolve() == destination_file.resolve():
        if source_file != destination_file:
            raise ProjectError("Refusing to overwrite the source project through a symlink or alternate path.")
        return save_project(copied, destination_file)
    from .artwork_context import copy_artist_context
    source_root = source_file.parent.resolve()
    art = copied["artwork"]
    for variant, appearance in ((None, art), *art.get("variants", {}).items()):
        for kind in ARTWORK_KINDS:
            record = appearance.get(kind)
            if not record:
                continue
            if isinstance(record, str):
                record = import_artwork(_asset_path(record, source_file.parent), destination_file, kind)
                paths = {"original": destination_file.parent / record}
            else:
                paths = {}
                for key, category in _ARTWORK_FOLDERS.items():
                    if record.get(key) is not None:
                        record[key] = _copy_artwork(_asset_path(record[key], source_file.parent), destination_file, kind, category)
                        paths[key] = destination_file.parent / record[key]
            appearance[kind] = copy_artist_context(source_root, variant, kind, record, paths)
    if "world" in copied:
        try:
            copy_world_assets(copied["world"], source_file.parent, destination_file.parent)
        except WorldError as exc:
            raise ProjectError(str(exc)) from exc
    if "event_assets" in copied:
        try:
            copy_event_assets(copied["event_assets"], source_file.parent, destination_file.parent)
        except EventAssetError as exc:
            raise ProjectError(str(exc)) from exc
    _copy_custom_item_assets(copied["character"], source_file.parent, destination_file.parent)
    try:
        copy_layer_files(source_file.parent, destination_file.parent)
    except LayerFileError as exc:
        raise ProjectError(str(exc)) from exc
    return save_project(copied, destination_file)
