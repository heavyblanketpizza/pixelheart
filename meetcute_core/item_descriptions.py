"""Read gift descriptions from the connected game's local Strings/Objects asset."""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
from types import MappingProxyType

from .catalog import MAX_DESCRIPTION_CHARS
from .game_scene_assets import asset_path, stat_key
from .local_templates import _read_bounded
from .xnb_preview import string_dictionary

# Include all base object IDs. Mods can make previously excluded items giftable.
_BASE_KEYS = json.loads((Path(__file__).parent / "data" / "object_description_keys.json").read_text(encoding="utf-8"))
# Inventory items include an ingredient. The gift catalog represents the whole type.
_INGREDIENTS = {"SpecificBait": "the target fish", "DriedFruit": "fruit", "SmokedFish": "fish"}


@lru_cache(maxsize=2)
def _read_strings(root, path, version):
    data = _read_bounded(root, path, 4 * 1024 * 1024, None)
    if stat_key(root, path) != version:
        raise ValueError("Item descriptions changed during loading.")
    return MappingProxyType({
        key: text.strip() for key, text in string_dictionary(data).items()
        if 0 < len(text) <= MAX_DESCRIPTION_CHARS and "\x00" not in text
    })


def game_item_strings(content_root):
    """Cache one bounded dictionary per asset revision. Never read files on hover."""
    if content_root:
        try:
            root = Path(content_root).resolve(strict=True)
            path = asset_path(root, "Strings/Objects")
            return _read_strings(root, path, stat_key(root, path))
        except (OSError, ValueError, RuntimeError):
            # A missing, disconnected or unsupported game shouldn't block the editor.
            pass
    return {}


def describe_item(item_id, record, strings):
    """Return an optional mod label and the best available description."""
    base_key = _BASE_KEYS.get(item_id)
    key = record.get("description_key", base_key)
    description = record.get("description") or strings.get(key, "")
    # Translations and personal taste choices don't establish a modded origin.
    texture = record.get("icon", {}).get("texture", "")
    origin = "Modded" if record and (not base_key or texture.casefold().startswith("mods/")) else ""
    if item_id in _INGREDIENTS:
        description = description.replace("{0}", _INGREDIENTS[item_id])
    if not description:
        if base_key and key == base_key:
            description = ("Connect Stardew Valley to see its description." if not strings
                           else "Description unavailable in this game version.")
        elif record:
            description = "No description in this item list."
        else:
            description = "Description unavailable."
    return origin, description
