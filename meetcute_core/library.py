"""Where characters live by default, and small summaries for the welcome screen."""
from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import tempfile

LIBRARY_ENV = "MEETCUTE_LIBRARY"
PROJECTS_ENV = "MEETCUTE_PROJECTS"
CARD_CACHE_ENV = "MEETCUTE_CARD_CACHE"
MAX_RECENT = 12
TRASH_NAME = "Recycle Bin" if sys.platform.startswith("win") else "Trash"

_CARD_CACHE_VERSION = 1
_MAX_CARD_CACHE_ENTRIES = 256
_MAX_CARD_CACHE_BYTES = 2 * 1024 * 1024
_CARD_CACHE: OrderedDict[str, dict] = OrderedDict()
_CARD_CACHE_SOURCE: tuple[str, tuple[int, int] | None, tuple[str, ...]] | None = None


def clear_card_cache():
    """Clear the in-memory welcome card summary cache (keeps any disk cache intact)."""
    global _CARD_CACHE_SOURCE
    _CARD_CACHE.clear()
    _CARD_CACHE_SOURCE = None


def _card_cache_file() -> Path:
    override = os.environ.get(CARD_CACHE_ENV)
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_dir():
            return candidate / "welcome_cards.json"
        return candidate
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    elif sys.platform.startswith("win"):
        local = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        base = Path(local).expanduser() if local else Path.home() / "AppData" / "Local"
    else:
        xdg = os.environ.get("XDG_CACHE_HOME")
        base = Path(xdg).expanduser() if xdg else Path.home() / ".cache"
    return base / "MEETC#TE" / "welcome_cards.json"


def _canonical_project_key(path: Path) -> str:
    try:
        return str(path.expanduser().resolve(strict=False))
    except OSError:
        return str(path.expanduser().absolute())


def _safe_cache_relpath(rel: object) -> str | None:
    if not isinstance(rel, str) or not rel or "\x00" in rel or ":" in rel or "\\" in rel:
        return None
    posix = PurePosixPath(rel)
    if posix.is_absolute() or any(part in ("", ".", "..") for part in posix.parts):
        return None
    return rel


def _json_stat_tuple(target_file: Path) -> tuple[int, int] | None:
    try:
        st = target_file.stat()
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    return (st.st_size, st.st_mtime_ns)


def _artwork_stat_tuple(candidate: Path) -> tuple[bool, int, int] | None:
    """Return ``(exists, st_size, st_mtime_ns)`` for regular/missing files, or None for symlinks."""
    try:
        st = os.lstat(candidate)
    except OSError:
        return (False, 0, 0)
    if stat.S_ISLNK(st.st_mode):
        return None
    if not stat.S_ISREG(st.st_mode):
        return (False, 0, 0)
    return (True, st.st_size, st.st_mtime_ns)


def _parse_cache_entry(raw: object, step_keys: tuple[str, ...]) -> dict | None:
    if not isinstance(raw, dict):
        return None
    raw_json_stat = raw.get("json_stat")
    if (
        not isinstance(raw_json_stat, list)
        or len(raw_json_stat) != 2
        or type(raw_json_stat[0]) is not int
        or type(raw_json_stat[1]) is not int
    ):
        return None
    raw_deps = raw.get("artwork_deps")
    if not isinstance(raw_deps, list):
        return None
    artwork_deps = []
    for item in raw_deps:
        if (
            not isinstance(item, list)
            or len(item) != 4
            or type(item[1]) is not bool
            or type(item[2]) is not int
            or type(item[3]) is not int
        ):
            return None
        rel = _safe_cache_relpath(item[0])
        if rel is None:
            return None
        artwork_deps.append((rel, item[1], item[2], item[3]))
    raw_card = raw.get("card")
    if not isinstance(raw_card, dict):
        return None
    name = raw_card.get("name")
    tagline = raw_card.get("tagline")
    error = raw_card.get("error")
    portrait_rel = raw_card.get("portrait_rel")
    done = raw_card.get("completed_steps")
    total = raw_card.get("total")
    modified = raw_card.get("modified")
    if (
        not isinstance(name, str)
        or not isinstance(tagline, str)
        or (error is not None and not isinstance(error, str))
        or (portrait_rel is not None and _safe_cache_relpath(portrait_rel) is None)
        or type(done) is not int
        or type(total) is not int
        or (modified is not None and type(modified) not in (int, float))
    ):
        return None
    return {
        "step_keys": step_keys,
        "json_stat": (raw_json_stat[0], raw_json_stat[1]),
        "artwork_deps": tuple(artwork_deps),
        "card": {
            "name": name,
            "tagline": tagline,
            "error": error,
            "portrait_rel": portrait_rel,
            "completed_steps": done,
            "total": total,
            "modified": float(modified) if modified is not None else None,
        },
    }


def _sync_card_cache(step_keys: tuple[str, ...]) -> Path:
    global _CARD_CACHE_SOURCE
    cache_file = _card_cache_file()
    file_stat = _json_stat_tuple(cache_file)
    source_key = (str(cache_file), file_stat, step_keys)
    if _CARD_CACHE_SOURCE == source_key:
        return cache_file
    _CARD_CACHE.clear()
    _CARD_CACHE_SOURCE = source_key
    if file_stat is None or file_stat[0] > _MAX_CARD_CACHE_BYTES:
        return cache_file
    try:
        if cache_file.is_symlink():
            return cache_file
        raw = json.loads(cache_file.read_text(encoding="utf-8"))
        if (
            not isinstance(raw, dict)
            or raw.get("version") != _CARD_CACHE_VERSION
            or raw.get("step_keys") != list(step_keys)
            or not isinstance(raw.get("entries"), dict)
        ):
            return cache_file
        for key, item in raw["entries"].items():
            if not isinstance(key, str):
                continue
            parsed = _parse_cache_entry(item, step_keys)
            if parsed is not None:
                _CARD_CACHE[key] = parsed
                if len(_CARD_CACHE) >= _MAX_CARD_CACHE_ENTRIES:
                    break
    except (OSError, UnicodeError, ValueError, TypeError):
        pass
    return cache_file


def _persist_card_cache(cache_file: Path, step_keys: tuple[str, ...]) -> None:
    global _CARD_CACHE_SOURCE
    while len(_CARD_CACHE) > _MAX_CARD_CACHE_ENTRIES:
        _CARD_CACHE.popitem(last=False)
    payload = {
        "version": _CARD_CACHE_VERSION,
        "step_keys": list(step_keys),
        "entries": {
            key: {
                "json_stat": list(entry["json_stat"]),
                "artwork_deps": [
                    [rel, exists, size, mtime_ns]
                    for rel, exists, size, mtime_ns in entry["artwork_deps"]
                ],
                "card": dict(entry["card"]),
            }
            for key, entry in _CARD_CACHE.items()
            if entry.get("step_keys") == step_keys
        },
    }
    temporary = None
    try:
        if cache_file.is_symlink():
            return
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=cache_file.parent, prefix=".cards-", suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
        os.replace(temporary, cache_file)
        temporary = None
        _CARD_CACHE_SOURCE = (str(cache_file), _json_stat_tuple(cache_file), step_keys)
    except (OSError, TypeError, ValueError):
        pass
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def library_roots():
    """Writable default first, followed by any previous library to show on Home."""
    override = os.environ.get(LIBRARY_ENV) or os.environ.get("PIXELHEART_LIBRARY")
    if override:
        return (Path(override).expanduser(),)
    documents = Path.home() / "Documents"
    current, previous = documents / "MEETC#TE", documents / "Pixelheart"
    if previous.is_dir():
        return (current, previous) if current.is_dir() else (previous,)
    return (current,)


def default_library_root():
    return library_roots()[0]


def workspace_projects_root():
    """The projects folder beside MEETC#TE's own files, where characters were saved before the library."""
    override = os.environ.get(PROJECTS_ENV) or os.environ.get("PIXELHEART_PROJECTS")
    return Path(override).expanduser() if override else Path(__file__).resolve().parent.parent / "projects"


def folder_name(name):
    """A folder name that works on every desktop, keeping the name recognizable."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(name))
    cleaned = re.sub(r"\s+", " ", cleaned).strip().strip(".").strip()
    return cleaned[:48].strip() or "New character"


def new_project_path(root, name):
    root, base = Path(root), folder_name(name)
    for index in range(1, 1000):
        folder = root / (base if index == 1 else f"{base} {index}")
        if not folder.exists():
            return folder / "character.json"
    raise ValueError("Too many characters share this name. Choose a different name.")


def internal_name_for(name):
    """The game-facing ID, using the same rule older projects were migrated with."""
    internal = re.sub(r"[^A-Za-z0-9_]", "", str(name))
    return (internal if internal and internal[0].isalpha() else "NPC" + internal)[:64]


def remember_recent(recent, path, limit=MAX_RECENT):
    path = str(Path(path))
    rows = [path] + [str(Path(row)) for row in recent
                     if isinstance(row, str) and row and str(Path(row)) != path]
    return rows[:limit]


def library_projects(root, limit=50):
    """Character projects directly inside the library folder."""
    root = Path(root)
    try:
        children = sorted(root.iterdir())[:500] if root.is_dir() else []
    except OSError:
        return []
    found = []
    for child in children:
        candidate = child / "character.json"
        if child.is_dir() and not child.is_symlink() and candidate.is_file():
            found.append(candidate)
            if len(found) >= limit:
                break
    return found


def character_folder(path):
    """The character's own folder when it sits directly in the library or projects folder.

    Only such a folder is safe to move to the Trash as a whole; a character.json
    opened from anywhere else may share its folder with unrelated files.
    """
    path = Path(path)
    folder = path.parent
    if path.name != "character.json" or folder.is_symlink() or not path.is_file():
        return None
    try:
        parent = folder.parent.resolve()
        roots = {root.resolve() for root in (*library_roots(), workspace_projects_root())}
    except OSError:
        return None
    return folder if parent in roots and folder.resolve().parent == parent else None


def valid_artwork_sheet(sheet_path, kind, romanceable, kiss_index=28):
    from .artwork import ArtworkValidationError, inspect_artwork, portrait_scale, sprite_dimensions_valid
    try:
        info = inspect_artwork(sheet_path)
    except (ArtworkValidationError, OSError, ValueError):
        return False
    if kind == "portrait":
        return bool(portrait_scale(info["width"], info["height"]))
    return sprite_dimensions_valid(info["width"], info["height"], romanceable, kiss_index)


def _cached_card_if_fresh(
    entry: dict | None,
    *,
    path: Path,
    project_root: Path,
    json_stat: tuple[int, int],
    step_keys: tuple[str, ...],
) -> dict | None:
    if entry is None:
        return None
    if entry.get("step_keys") != step_keys or entry.get("json_stat") != json_stat:
        return None
    for rel, exists, size, mtime_ns in entry["artwork_deps"]:
        if _artwork_stat_tuple(project_root / rel) != (exists, size, mtime_ns):
            return None
    cached_card = entry["card"]
    portrait_rel = cached_card["portrait_rel"]
    portrait_path = (project_root / portrait_rel) if portrait_rel is not None else None
    name = (path.parent.name or "Character") if cached_card["error"] is not None else cached_card["name"]
    return {
        "path": path,
        "name": name,
        "tagline": cached_card["tagline"],
        "error": cached_card["error"],
        "portrait": portrait_path,
        "completed_steps": cached_card["completed_steps"],
        "total": cached_card["total"],
        "modified": cached_card["modified"],
    }


def _artwork_deps_for(paths: list[Path], project_root: Path) -> tuple[tuple[tuple[str, bool, int, int], ...], bool]:
    deps: list[tuple[str, bool, int, int]] = []
    seen: set[str] = set()
    for art_path in paths:
        try:
            rel = art_path.relative_to(project_root).as_posix()
        except ValueError:
            return (), False
        if _safe_cache_relpath(rel) is None:
            return (), False
        if rel in seen:
            continue
        seen.add(rel)
        art_stat = _artwork_stat_tuple(art_path)
        if art_stat is None:
            return (), False
        deps.append((rel, art_stat[0], art_stat[1], art_stat[2]))
    return tuple(deps), True


def project_card(path):
    """A read-only summary for the welcome screen; never raises."""
    from .progress import STEP_KEYS, completed_steps, project_progress
    from .projects import ProjectError, load_project, project_path, resolve_artwork

    step_keys = tuple(STEP_KEYS)
    path = Path(path)
    target_file = project_path(path)
    project_root = target_file.parent
    cache_key = _canonical_project_key(target_file)
    cache_file = _sync_card_cache(step_keys)
    json_stat = _json_stat_tuple(target_file)

    if json_stat is None:
        if cache_key in _CARD_CACHE:
            _CARD_CACHE.pop(cache_key, None)
            _persist_card_cache(cache_file, step_keys)
        return {
            "path": path,
            "name": path.parent.name or "Character",
            "tagline": "",
            "error": "This character couldn't be opened.",
            "portrait": None,
            "completed_steps": 0,
            "total": len(step_keys),
            "modified": None,
        }

    cached = _cached_card_if_fresh(
        _CARD_CACHE.get(cache_key),
        path=path,
        project_root=project_root,
        json_stat=json_stat,
        step_keys=step_keys,
    )
    if cached is not None:
        _CARD_CACHE.move_to_end(cache_key)
        return cached

    try:
        document = load_project(path)
        modified = target_file.stat().st_mtime
    except (ProjectError, OSError, ValueError):
        error_card = {
            "path": path,
            "name": path.parent.name or "Character",
            "tagline": "",
            "error": "This character couldn't be opened.",
            "portrait": None,
            "completed_steps": 0,
            "total": len(step_keys),
            "modified": None,
        }
        if _json_stat_tuple(target_file) == json_stat:
            _CARD_CACHE[cache_key] = {
                "step_keys": step_keys,
                "json_stat": json_stat,
                "artwork_deps": (),
                "card": {
                    "name": error_card["name"],
                    "tagline": "",
                    "error": error_card["error"],
                    "portrait_rel": None,
                    "completed_steps": 0,
                    "total": len(step_keys),
                    "modified": None,
                },
            }
            _CARD_CACHE.move_to_end(cache_key)
            _persist_card_cache(cache_file, step_keys)
        return error_card

    artwork = document.get("artwork", {})
    character = document["character"]
    romanceable = bool(character.get("romanceable", True))
    kiss_index = character.get("kiss_sprite_index", 28)
    portrait = None
    sprite = None
    resolve_failed = False
    artwork_paths: list[Path] = []
    try:
        portrait = resolve_artwork(document, path, "portrait")
        if portrait is not None:
            artwork_paths.append(portrait)
    except (ProjectError, OSError, ValueError):
        resolve_failed = True
    try:
        sprite = resolve_artwork(document, path, "sprite")
        if sprite is not None:
            artwork_paths.append(sprite)
    except (ProjectError, OSError, ValueError):
        resolve_failed = True

    variant_targets: list[tuple[str, str, Path | None]] = []
    variants = artwork.get("variants", {}) if isinstance(artwork, dict) else {}
    if isinstance(variants, dict):
        for variant, sheets in variants.items():
            if not isinstance(sheets, dict):
                continue
            for kind in ("portrait", "sprite"):
                if not sheets.get(kind):
                    continue
                try:
                    variant_path = resolve_artwork(document, path, kind, variant=variant)
                    if variant_path is not None:
                        artwork_paths.append(variant_path)
                    variant_targets.append((variant, kind, variant_path))
                except (ProjectError, OSError, ValueError):
                    resolve_failed = True
                    variant_targets.append((variant, kind, None))

    artwork_deps_before, deps_ok_before = _artwork_deps_for(artwork_paths, project_root)

    if not isinstance(artwork, dict) or (not artwork.get("portrait") and not artwork.get("sprite")):
        artwork_valid = None
    elif resolve_failed:
        artwork_valid = False
    else:
        artwork_valid = True
        if portrait is not None and not valid_artwork_sheet(portrait, "portrait", romanceable):
            artwork_valid = False
        if artwork_valid and sprite is not None and not valid_artwork_sheet(sprite, "sprite", romanceable, kiss_index):
            artwork_valid = False
        if artwork_valid:
            for variant, kind, variant_path in variant_targets:
                if variant_path is not None and not valid_artwork_sheet(
                    variant_path, kind, romanceable and variant != "beach", kiss_index
                ):
                    artwork_valid = False
                    break

    steps = project_progress(document, artwork_valid=artwork_valid)
    card = {
        "path": path,
        "name": character.get("name") or "Unnamed",
        "tagline": character.get("tagline", ""),
        "error": None,
        "portrait": portrait,
        "completed_steps": completed_steps(steps),
        "total": len(steps),
        "modified": modified,
    }

    cacheable = not resolve_failed and deps_ok_before and _json_stat_tuple(target_file) == json_stat
    portrait_rel: str | None = None
    if cacheable and portrait is not None:
        try:
            portrait_rel = _safe_cache_relpath(portrait.relative_to(project_root).as_posix())
        except ValueError:
            portrait_rel = None
        if portrait_rel is None:
            cacheable = False
    artwork_deps: tuple[tuple[str, bool, int, int], ...] = ()
    if cacheable:
        artwork_deps, deps_ok_after = _artwork_deps_for(artwork_paths, project_root)
        cacheable = deps_ok_after and artwork_deps == artwork_deps_before

    if cacheable:
        _CARD_CACHE[cache_key] = {
            "step_keys": step_keys,
            "json_stat": json_stat,
            "artwork_deps": artwork_deps,
            "card": {
                "name": card["name"],
                "tagline": card["tagline"],
                "error": None,
                "portrait_rel": portrait_rel,
                "completed_steps": card["completed_steps"],
                "total": card["total"],
                "modified": card["modified"],
            },
        }
        _CARD_CACHE.move_to_end(cache_key)
        _persist_card_cache(cache_file, step_keys)
    elif cache_key in _CARD_CACHE:
        _CARD_CACHE.pop(cache_key, None)
        _persist_card_cache(cache_file, step_keys)

    return card


def edited_ago(timestamp, now=None):
    now = now or datetime.now(timezone.utc)
    then = datetime.fromtimestamp(timestamp, timezone.utc)
    seconds = max(0, (now - then).total_seconds())
    if seconds < 60:
        return "Edited just now"
    if seconds < 3600:
        minutes = int(seconds // 60)
        return f"Edited {minutes} minute{'s' if minutes != 1 else ''} ago"
    if seconds < 86400:
        hours = int(seconds // 3600)
        return f"Edited {hours} hour{'s' if hours != 1 else ''} ago"
    days = int(seconds // 86400)
    if days == 1:
        return "Edited yesterday"
    if days < 14:
        return f"Edited {days} days ago"
    return f"Edited {then.strftime('%b')} {then.day}"
