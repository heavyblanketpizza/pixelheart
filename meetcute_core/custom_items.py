"""Pure-Python custom signature items, recipes, 16x16 atlas packing, and 1.6.15 compilers.

Zero Qt or network dependencies. All untrusted JSON and filesystem paths are
validated strictly at module boundaries (`parse_*`, `resolve_custom_item_path`,
`validate_custom_items_and_recipes`, `build_objects_atlas_png`), while internal
compilers operate purely on frozen domain dataclasses.

Verified Stardew Valley 1.6.15 / Content Patcher 2.x invariants encoded here:
- `Data/Objects` keys are UNQUALIFIED (`{{ModId}}_<slug>`), NEVER `(O)`-prefixed.
- `Load` of `Mods/{{ModId}}/Objects` (`assets/objects.png`) precedes `Data/Objects`.
- `Data/CookingRecipes` uses 5 slash-delimited fields and allows spaces in keys
  (matching `LetterViewerMenu.HandleItemCommand`'s `String.Join(" ", args)`).
- `Data/CraftingRecipes` uses 6 slash-delimited fields and safe underscore keys
  (matching `HandleItemCommand`'s single-token `args[0]` lookup).
- Recipes with `unlock_mode == "mail"` ALWAYS emit `"none"` as their unlock field
  (NEVER `f <Npc> <hearts>`, preventing `Stats.checkForFriendshipAchievements`
  from queuing a missing `<Npc>Cooking`/`<Npc>Crafting` auto-mail letter).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
import io
import math
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
from typing import Any, Literal
import uuid

from PIL import Image, UnidentifiedImageError

__all__ = [
    "ATLAS_ASSET_PATH",
    "ATLAS_TEXTURE_TARGET",
    "CRAFTING_STATIONS",
    "CUSTOM_ITEM_SIZE",
    "CustomItem",
    "CustomItemBuffs",
    "CustomItemError",
    "CustomRecipe",
    "GIFT_TASTE_CHOICES",
    "ItemBuff",
    "MAX_CUSTOM_ITEM_BYTES",
    "RECIPE_KINDS",
    "RECIPE_UNLOCK_MODES",
    "RecipeKind",
    "RecipeUnlockMode",
    "VALID_BUFF_ATTRIBUTES",
    "VALID_OBJECT_TYPES",
    "build_objects_atlas_png",
    "compile_custom_items_patches",
    "custom_item_asset_relpath",
    "parse_buff_attribute_token",
    "parse_custom_items",
    "parse_custom_recipes",
    "qualified_custom_item_id",
    "recipe_key_for",
    "resolve_custom_item_path",
    "resolve_item_ref",
    "serialize_custom_items",
    "serialize_custom_recipes",
    "unqualified_custom_item_id",
    "validate_custom_items_and_recipes",
]

RecipeKind = Literal["cooking", "crafting"]
RecipeUnlockMode = Literal["mail", "hearts", "default"]
CraftingStation = Literal["Home", "Field"]

VALID_OBJECT_TYPES: tuple[str, ...] = (
    "Basic",
    "Cooking",
    "Crafting",
    "Fish",
    "Minerals",
    "Arch",
    "Seeds",
    "Quest",
)
VALID_BUFF_ATTRIBUTES: tuple[str, ...] = (
    "CombatLevel",
    "FarmingLevel",
    "FishingLevel",
    "MiningLevel",
    "LuckLevel",
    "ForagingLevel",
    "MaxStamina",
    "MagneticRadius",
    "Speed",
    "Defense",
    "Attack",
    "AttackMultiplier",
    "Immunity",
    "KnockbackMultiplier",
    "WeaponSpeedMultiplier",
    "CriticalChanceMultiplier",
    "CriticalPowerMultiplier",
    "WeaponPrecisionMultiplier",
)
RECIPE_KINDS: tuple[RecipeKind, ...] = ("cooking", "crafting")
RECIPE_UNLOCK_MODES: tuple[RecipeUnlockMode, ...] = ("mail", "hearts", "default")
CRAFTING_STATIONS: tuple[CraftingStation, ...] = ("Home", "Field")
GIFT_TASTE_CHOICES: tuple[str, ...] = ("", "love", "like", "neutral", "dislike", "hate")

CUSTOM_ITEM_SIZE: tuple[int, int] = (16, 16)
MAX_CUSTOM_ITEM_BYTES: int = 256 * 1024
ATLAS_ASSET_PATH: str = "assets/objects.png"
ATLAS_TEXTURE_TARGET: str = "Mods/{{ModId}}/Objects"

_SLUG_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}\Z")
_ASSET_SLUG_RE = re.compile(r"[A-Za-z0-9_]{1,48}\Z")
_QUALIFIED_PREFIX_RE = re.compile(r"^\([A-Za-z]+\)")
_CATEGORY_INT_RE = re.compile(r"^-\d+\Z")
_ARTWORK_VERSIONS = ("original", "prepared", "painted", "generated")
_FORBIDDEN_COOKING_KEY_RE = re.compile(r"[/%\[\]\^\r\n\t\x00]+")
_NON_CRAFTING_KEY_RE = re.compile(r"[^A-Za-z0-9_]+")

_ITEM_KNOWN_KEYS = frozenset({
    "id",
    "slug",
    "display_name",
    "description",
    "category",
    "item_type",
    "price",
    "edibility",
    "is_drink",
    "buffs",
    "context_tags",
    "sprite_ref",
    "placeholder",
    "placeholder_description",
    "gift_taste",
    "gift_taste_override",
    "can_be_given_as_gift",
    "can_be_trashed",
    "exclude_from_shipping",
    "exclude_from_fishing",
    "exclude_from_random_sale",
})
_BUFF_KNOWN_KEYS = frozenset({
    "id",
    "Id",
    "duration",
    "Duration",
    "attributes",
    "CustomAttributes",
    "is_debuff",
    "IsDebuff",
    "glow_color",
    "GlowColor",
    "buff_id",
    "BuffId",
})
_RECIPE_KNOWN_KEYS = frozenset({
    "id",
    "item_id",
    "recipe_kind",
    "display_name",
    "ingredients",
    "yield_count",
    "unlock_mode",
    "unlock_hearts",
    "station",
    "is_big_craftable",
})


class CustomItemError(ValueError):
    """Raised when a custom item path, slug, or 16x16 sprite asset is invalid."""


def _valid_text(value: Any, maximum: int = 2000) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= maximum
        and "\x00" not in value
        and not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)
    )


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _require_slug(slug: str) -> str:
    if not isinstance(slug, str) or not _SLUG_RE.fullmatch(slug.strip()):
        raise CustomItemError(
            "Custom item slug must start with a letter and use 1-48 letters, digits, or underscores."
        )
    return slug.strip()


def custom_item_asset_relpath(slug: str) -> str:
    """Return canonical project-relative PNG path ``custom_items/<slug>.png``."""
    if not isinstance(slug, str) or not _ASSET_SLUG_RE.fullmatch(slug.strip()):
        raise CustomItemError(
            "Custom item asset slug must use 1-48 letters, digits, or underscores."
        )
    return f"custom_items/{slug.strip()}.png"


def _validate_relative_asset_path(reference: str) -> Path:
    if not isinstance(reference, str) or not reference or "\x00" in reference:
        raise CustomItemError("Custom item sprite paths must be nonempty relative text paths.")
    normalized = reference.replace("\\", "/")
    posix = PurePosixPath(normalized)
    win = PureWindowsPath(reference)
    if (
        posix.is_absolute()
        or win.drive
        or win.anchor
        or ".." in posix.parts
        or ":" in normalized
        or not posix.parts
    ):
        raise CustomItemError("Custom item sprite paths must stay inside the project folder.")
    return Path(*posix.parts)


def resolve_custom_item_path(
    project_root: str | os.PathLike[str] | None,
    sprite_ref: dict[str, Any] | str | None,
) -> Path | None:
    """Resolve a custom item sprite reference strictly inside ``project_root``.

    Blocks absolute paths, Windows drives, ``..`` traversal, colon paths,
    null bytes, and symlinks pointing outside ``project_root``.
    """
    if sprite_ref is None or project_root is None:
        return None
    if isinstance(sprite_ref, str):
        if not sprite_ref.strip():
            return None
        rel_str = sprite_ref
    elif isinstance(sprite_ref, Mapping):
        selected = sprite_ref.get("selected", "original")
        if not isinstance(selected, str) or selected not in _ARTWORK_VERSIONS:
            raise CustomItemError(
                "Custom item sprite selection must be original, prepared, painted, or generated."
            )
        rel_str = sprite_ref.get(selected)
        if not rel_str:
            for key in _ARTWORK_VERSIONS:
                candidate = sprite_ref.get(key)
                if candidate:
                    rel_str = candidate
                    break
        if not rel_str:
            return None
        if not isinstance(rel_str, str):
            raise CustomItemError("Custom item sprite reference path must be text.")
    else:
        raise CustomItemError("Custom item sprite reference must be a path string, dict, or None.")

    root = Path(project_root)
    rel_path = _validate_relative_asset_path(rel_str)
    candidate_path = root / rel_path
    try:
        resolved_root = root.resolve()
        resolved_candidate = candidate_path.resolve()
        if not resolved_candidate.is_relative_to(resolved_root):
            raise CustomItemError(
                "Custom item sprite paths cannot escape the project folder via symlinks."
            )
    except CustomItemError:
        raise
    except (OSError, RuntimeError) as exc:
        raise CustomItemError(f"Cannot resolve custom item sprite path: {exc}") from exc
    return candidate_path


def _iter_sprite_ref_strings(sprite_ref: dict[str, Any] | str | None) -> list[str]:
    if isinstance(sprite_ref, str):
        return [sprite_ref] if sprite_ref.strip() else []
    if isinstance(sprite_ref, Mapping):
        found: list[str] = []
        for key in _ARTWORK_VERSIONS:
            val = sprite_ref.get(key)
            if isinstance(val, str) and val.strip():
                found.append(val)
        return found
    return []


def unqualified_custom_item_id(slug: str, *, mod_id_token: str = "{{ModId}}") -> str:
    """Return ``{{ModId}}_<slug>`` (for Data/Objects keys, Recipes, NPCGiftTastes)."""
    return f"{mod_id_token}_{_require_slug(slug)}"


def qualified_custom_item_id(slug: str, *, mod_id_token: str = "{{ModId}}") -> str:
    """Return ``(O){{ModId}}_<slug>`` (for Data/mail %item id, Data/Quests, addItem)."""
    return f"(O){unqualified_custom_item_id(slug, mod_id_token=mod_id_token)}"


def parse_buff_attribute_token(token: str) -> tuple[str, float]:
    """Parse compact ``Attribute:value`` token (e.g. ``'Speed:1'``) into ``(name, float)``."""
    if not isinstance(token, str) or ":" not in token:
        raise CustomItemError("Buff attribute token must use 'Attribute:value' format.")
    name, raw_val = token.split(":", 1)
    attr = name.strip()
    if attr not in VALID_BUFF_ATTRIBUTES:
        raise CustomItemError(f"Unknown buff attribute '{attr}'.")
    try:
        numeric = float(raw_val.strip())
    except ValueError as exc:
        raise CustomItemError(f"Buff attribute '{attr}' value must be a number.") from exc
    if not math.isfinite(numeric):
        raise CustomItemError(f"Buff attribute '{attr}' value must be finite.")
    return (attr, numeric)


@dataclass(frozen=True)
class CustomItemBuffs:
    """One Stardew Valley 1.6.15 ``ObjectBuffData`` entry."""

    id: str = ""
    duration: int = 240
    attributes: tuple[tuple[str, float], ...] = ()
    is_debuff: bool = False
    glow_color: str = ""
    buff_id: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if isinstance(self.attributes, Mapping):
            pairs = tuple((str(k), float(v)) for k, v in self.attributes.items())
            object.__setattr__(self, "attributes", pairs)
        elif not isinstance(self.attributes, tuple):
            object.__setattr__(self, "attributes", tuple(self.attributes))

    def is_empty(self) -> bool:
        return not self.attributes and not self.buff_id

    def attributes_dict(self) -> dict[str, float]:
        return {name: float(val) for name, val in self.attributes}


ItemBuff = CustomItemBuffs


@dataclass(frozen=True)
class CustomItem:
    """One custom Stardew Valley 1.6.15 signature object authored in MEETC#TE."""

    id: str
    slug: str
    display_name: str
    description: str = ""
    category: int = -26
    item_type: str = "Basic"
    price: int = 100
    edibility: int = -300
    is_drink: bool = False
    buffs: tuple[CustomItemBuffs, ...] = ()
    context_tags: tuple[str, ...] = ()
    sprite_ref: dict[str, Any] | str | None = None
    placeholder: bool = False
    placeholder_description: str = ""
    gift_taste: str = ""
    exclude_from_shipping: bool = True
    exclude_from_random_sale: bool = True
    can_be_given_as_gift: bool = True
    can_be_trashed: bool = True
    exclude_from_fishing: bool = True
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.buffs is None:
            object.__setattr__(self, "buffs", ())
        elif isinstance(self.buffs, CustomItemBuffs):
            object.__setattr__(self, "buffs", (self.buffs,))
        elif not isinstance(self.buffs, tuple):
            object.__setattr__(self, "buffs", tuple(self.buffs))
        if not isinstance(self.context_tags, tuple):
            object.__setattr__(self, "context_tags", tuple(self.context_tags))

    @property
    def gift_taste_override(self) -> str:
        return self.gift_taste


@dataclass(frozen=True)
class CustomRecipe:
    """One custom cooking or crafting recipe for a ``CustomItem``."""

    id: str
    item_id: str
    recipe_kind: RecipeKind = "cooking"
    display_name: str = ""
    ingredients: tuple[tuple[str, int], ...] = ()
    yield_count: int = 1
    unlock_mode: RecipeUnlockMode = "mail"
    unlock_hearts: int = 3
    station: CraftingStation = "Home"
    is_big_craftable: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.ingredients, tuple):
            object.__setattr__(self, "ingredients", tuple(self.ingredients))


def _find_custom_item(
    ref: str,
    custom_items: Sequence[CustomItem],
    *,
    mod_id_token: str = "{{ModId}}",
) -> CustomItem | None:
    token = ref.strip()
    if not token:
        return None
    slug_candidate = token
    if token.startswith("custom:"):
        slug_candidate = token[len("custom:") :].strip()
    else:
        unqual = token[3:] if token.startswith("(O)") else token
        prefix = f"{mod_id_token}_"
        if unqual.startswith(prefix):
            slug_candidate = unqual[len(prefix) :]
        elif unqual.startswith("{{ModId}}_"):
            slug_candidate = unqual[len("{{ModId}}_") :]

    for item in custom_items:
        if token == item.id or token == item.slug or slug_candidate == item.slug:
            return item
    return None


def resolve_item_ref(
    raw: str,
    custom_items: Sequence[CustomItem] = (),
    *,
    mod_id_token: str = "{{ModId}}",
    qualified: bool = True,
) -> str:
    """Resolve a vanilla ID, category int, or custom item ref into 1.6.15 format."""
    token = raw.strip() if isinstance(raw, str) else ""
    if not token:
        return ""
    if _CATEGORY_INT_RE.fullmatch(token):
        return token

    matched = _find_custom_item(token, custom_items, mod_id_token=mod_id_token)
    if matched is not None:
        return (
            qualified_custom_item_id(matched.slug, mod_id_token=mod_id_token)
            if qualified
            else unqualified_custom_item_id(matched.slug, mod_id_token=mod_id_token)
        )

    if token.startswith("custom:"):
        slug = token[len("custom:") :].strip()
        if _SLUG_RE.fullmatch(slug):
            return (
                qualified_custom_item_id(slug, mod_id_token=mod_id_token)
                if qualified
                else unqualified_custom_item_id(slug, mod_id_token=mod_id_token)
            )

    if _QUALIFIED_PREFIX_RE.match(token):
        if not qualified and token.startswith("(O)"):
            return token[3:]
        return token

    return f"(O){token}" if qualified else token


def recipe_key_for(recipe: CustomRecipe, item: CustomItem | None = None) -> str:
    """Return the sanitized Stardew dictionary key for a custom recipe.

    - Cooking recipes preserve single spaces (matching `%item cookingRecipe`
      which joins arguments with `' '` and does NOT replace `'_'` with `' '`).
    - Crafting recipes emit a safe space-free identifier (matching
      `%item craftingRecipe` which reads only `args[0]`).
    """
    raw_name = (
        recipe.display_name.strip()
        or (item.display_name.strip() if item is not None else "")
        or (item.slug.strip() if item is not None else "")
        or recipe.item_id.strip()
        or recipe.id.strip()
    )
    if recipe.recipe_kind == "crafting":
        cleaned = _NON_CRAFTING_KEY_RE.sub("_", raw_name).strip("_")
        if not cleaned:
            fallback = (item.slug if item is not None else recipe.id) or "custom_recipe"
            cleaned = _NON_CRAFTING_KEY_RE.sub("_", fallback).strip("_") or "custom_recipe"
        return cleaned

    cleaned = _FORBIDDEN_COOKING_KEY_RE.sub(" ", raw_name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        cleaned = (item.slug if item is not None else recipe.id) or "Custom Recipe"
    return cleaned


def _parse_single_buff(raw: Any) -> CustomItemBuffs:
    if isinstance(raw, CustomItemBuffs):
        return raw
    if not isinstance(raw, Mapping):
        return CustomItemBuffs()
    extra = {k: deepcopy(v) for k, v in raw.items() if k not in _BUFF_KNOWN_KEYS}
    buff_id_name = str(raw.get("id", raw.get("Id", "")) or "")
    raw_duration = raw.get("duration", raw.get("Duration", 240))
    duration = raw_duration if _is_int(raw_duration) else 240
    raw_attrs = raw.get("attributes", raw.get("CustomAttributes", ()))
    attrs: list[tuple[str, float]] = []
    if isinstance(raw_attrs, Mapping):
        for attr_name, attr_val in raw_attrs.items():
            if isinstance(attr_name, str) and _is_finite_number(attr_val):
                attrs.append((attr_name, float(attr_val)))
    elif isinstance(raw_attrs, Sequence) and not isinstance(raw_attrs, (str, bytes)):
        for pair in raw_attrs:
            if (
                isinstance(pair, Sequence)
                and not isinstance(pair, (str, bytes))
                and len(pair) == 2
                and isinstance(pair[0], str)
                and _is_finite_number(pair[1])
            ):
                attrs.append((pair[0], float(pair[1])))
            elif isinstance(pair, str) and ":" in pair:
                name_part, val_part = pair.split(":", 1)
                try:
                    numeric = float(val_part.strip())
                except ValueError:
                    continue
                if math.isfinite(numeric):
                    attrs.append((name_part.strip(), numeric))
    is_debuff = bool(raw.get("is_debuff", raw.get("IsDebuff", False)))
    glow_color = str(raw.get("glow_color", raw.get("GlowColor", "")) or "")
    ref_buff_id = str(raw.get("buff_id", raw.get("BuffId", "")) or "")
    return CustomItemBuffs(
        id=buff_id_name,
        duration=duration,
        attributes=tuple(attrs),
        is_debuff=is_debuff,
        glow_color=glow_color,
        buff_id=ref_buff_id,
        extra=extra,
    )


def _serialize_single_buff(buff: CustomItemBuffs) -> dict[str, Any]:
    out = deepcopy(buff.extra)
    out.update({
        "id": buff.id,
        "duration": buff.duration,
        "attributes": {k: float(v) for k, v in buff.attributes},
        "is_debuff": buff.is_debuff,
        "glow_color": buff.glow_color,
        "buff_id": buff.buff_id,
    })
    return out


def parse_custom_items(raw: Any) -> tuple[CustomItem, ...]:
    """Parse raw JSON list of custom items into immutable ``CustomItem`` records."""
    if not raw or not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    parsed: list[CustomItem] = []
    for entry in raw:
        if isinstance(entry, CustomItem):
            parsed.append(entry)
            continue
        if not isinstance(entry, Mapping):
            continue
        extra = {k: deepcopy(v) for k, v in entry.items() if k not in _ITEM_KNOWN_KEYS}
        raw_buffs = entry.get("buffs", ())
        buffs: tuple[CustomItemBuffs, ...]
        if isinstance(raw_buffs, CustomItemBuffs):
            buffs = (raw_buffs,)
        elif isinstance(raw_buffs, Mapping):
            buffs = (_parse_single_buff(raw_buffs),)
        elif isinstance(raw_buffs, Sequence) and not isinstance(raw_buffs, (str, bytes)):
            buffs = tuple(_parse_single_buff(b) for b in raw_buffs if isinstance(b, (Mapping, CustomItemBuffs)))
        else:
            buffs = ()

        raw_tags = entry.get("context_tags", ())
        if isinstance(raw_tags, Sequence) and not isinstance(raw_tags, (str, bytes)):
            context_tags = tuple(str(t).strip() for t in raw_tags if isinstance(t, str) and t.strip())
        else:
            context_tags = ()

        raw_sprite = entry.get("sprite_ref")
        sprite_ref: dict[str, Any] | str | None
        if isinstance(raw_sprite, Mapping):
            sprite_ref = deepcopy(dict(raw_sprite))
        elif isinstance(raw_sprite, str):
            sprite_ref = raw_sprite
        else:
            sprite_ref = None

        gift_taste = str(entry.get("gift_taste", entry.get("gift_taste_override", "")) or "")
        item_id = str(entry.get("id") or uuid.uuid4())
        slug = str(entry.get("slug", "") or "")
        display_name = str(entry.get("display_name", "") or "")
        description = str(entry.get("description", "") or "")
        category = entry["category"] if _is_int(entry.get("category")) else -26
        item_type = str(entry.get("item_type", "Basic") or "Basic")
        price = entry["price"] if _is_int(entry.get("price")) else 100
        edibility = entry["edibility"] if _is_int(entry.get("edibility")) else -300
        is_drink = bool(entry.get("is_drink", False))
        placeholder = bool(entry.get("placeholder", False))
        placeholder_description = str(entry.get("placeholder_description", "") or "")
        exclude_from_shipping = bool(entry.get("exclude_from_shipping", True))
        exclude_from_random_sale = bool(entry.get("exclude_from_random_sale", True))
        can_be_given_as_gift = bool(entry.get("can_be_given_as_gift", True))
        can_be_trashed = bool(entry.get("can_be_trashed", True))
        exclude_from_fishing = bool(entry.get("exclude_from_fishing", True))

        parsed.append(
            CustomItem(
                id=item_id,
                slug=slug,
                display_name=display_name,
                description=description,
                category=category,
                item_type=item_type,
                price=price,
                edibility=edibility,
                is_drink=is_drink,
                buffs=buffs,
                context_tags=context_tags,
                sprite_ref=sprite_ref,
                placeholder=placeholder,
                placeholder_description=placeholder_description,
                gift_taste=gift_taste,
                exclude_from_shipping=exclude_from_shipping,
                exclude_from_random_sale=exclude_from_random_sale,
                can_be_given_as_gift=can_be_given_as_gift,
                can_be_trashed=can_be_trashed,
                exclude_from_fishing=exclude_from_fishing,
                extra=extra,
            )
        )
    return tuple(parsed)


def serialize_custom_items(items: Sequence[CustomItem]) -> list[dict[str, Any]]:
    """Serialize ``CustomItem`` records to JSON-compatible dicts losslessly."""
    result: list[dict[str, Any]] = []
    for item in items:
        out = deepcopy(item.extra)
        out.update({
            "id": item.id,
            "slug": item.slug,
            "display_name": item.display_name,
            "description": item.description,
            "category": item.category,
            "item_type": item.item_type,
            "price": item.price,
            "edibility": item.edibility,
            "is_drink": item.is_drink,
            "buffs": [_serialize_single_buff(b) for b in item.buffs],
            "context_tags": list(item.context_tags),
            "sprite_ref": deepcopy(item.sprite_ref),
            "placeholder": item.placeholder,
            "placeholder_description": item.placeholder_description,
            "gift_taste": item.gift_taste,
            "exclude_from_shipping": item.exclude_from_shipping,
            "exclude_from_random_sale": item.exclude_from_random_sale,
            "can_be_given_as_gift": item.can_be_given_as_gift,
            "can_be_trashed": item.can_be_trashed,
            "exclude_from_fishing": item.exclude_from_fishing,
        })
        result.append(out)
    return result


def _parse_ingredients(raw: Any) -> tuple[tuple[str, int], ...]:
    if not raw or not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    pairs: list[tuple[str, int]] = []
    for elem in raw:
        if isinstance(elem, Sequence) and not isinstance(elem, (str, bytes)) and len(elem) == 2:
            ing_id = str(elem[0]).strip()
            qty = elem[1] if _is_int(elem[1]) else 1
            pairs.append((ing_id, qty))
        elif isinstance(elem, Mapping):
            ing_id = str(elem.get("item_id", elem.get("id", "")) or "").strip()
            raw_qty = elem.get("count", elem.get("qty", 1))
            qty = raw_qty if _is_int(raw_qty) else 1
            pairs.append((ing_id, qty))
        elif isinstance(elem, str) and elem.strip():
            parts = elem.strip().split()
            if len(parts) == 2 and parts[1].lstrip("-").isdigit():
                pairs.append((parts[0], int(parts[1])))
            else:
                pairs.append((parts[0], 1))
    return tuple(pairs)


def parse_custom_recipes(raw: Any) -> tuple[CustomRecipe, ...]:
    """Parse raw JSON list of custom recipes into immutable ``CustomRecipe`` records."""
    if not raw or not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    parsed: list[CustomRecipe] = []
    for entry in raw:
        if isinstance(entry, CustomRecipe):
            parsed.append(entry)
            continue
        if not isinstance(entry, Mapping):
            continue
        extra = {k: deepcopy(v) for k, v in entry.items() if k not in _RECIPE_KNOWN_KEYS}
        recipe_id = str(entry.get("id") or uuid.uuid4())
        item_id = str(entry.get("item_id", "") or "")
        recipe_kind_raw = str(entry.get("recipe_kind", "cooking") or "cooking")
        recipe_kind: Any = recipe_kind_raw
        display_name = str(entry.get("display_name", "") or "")
        ingredients = _parse_ingredients(entry.get("ingredients", ()))
        yield_count = entry["yield_count"] if _is_int(entry.get("yield_count")) else 1
        unlock_mode: Any = str(entry.get("unlock_mode", "mail") or "mail")
        unlock_hearts = entry["unlock_hearts"] if _is_int(entry.get("unlock_hearts")) else 3
        station: Any = str(entry.get("station", "Home") or "Home")
        is_big_craftable = bool(entry.get("is_big_craftable", False))
        parsed.append(
            CustomRecipe(
                id=recipe_id,
                item_id=item_id,
                recipe_kind=recipe_kind,
                display_name=display_name,
                ingredients=ingredients,
                yield_count=yield_count,
                unlock_mode=unlock_mode,
                unlock_hearts=unlock_hearts,
                station=station,
                is_big_craftable=is_big_craftable,
                extra=extra,
            )
        )
    return tuple(parsed)


def serialize_custom_recipes(recipes: Sequence[CustomRecipe]) -> list[dict[str, Any]]:
    """Serialize ``CustomRecipe`` records to JSON-compatible dicts losslessly."""
    result: list[dict[str, Any]] = []
    for recipe in recipes:
        out = deepcopy(recipe.extra)
        out.update({
            "id": recipe.id,
            "item_id": recipe.item_id,
            "recipe_kind": recipe.recipe_kind,
            "display_name": recipe.display_name,
            "ingredients": [[ing_id, qty] for ing_id, qty in recipe.ingredients],
            "yield_count": recipe.yield_count,
            "unlock_mode": recipe.unlock_mode,
            "unlock_hearts": recipe.unlock_hearts,
            "station": recipe.station,
            "is_big_craftable": recipe.is_big_craftable,
        })
        result.append(out)
    return result


def _inspect_item_png(path: Path, slug: str) -> Image.Image:
    if not path.is_file():
        raise CustomItemError(f"Custom item '{slug}' sprite file does not exist: {path.name}.")
    size_bytes = path.stat().st_size
    if size_bytes <= 0 or size_bytes > MAX_CUSTOM_ITEM_BYTES:
        raise CustomItemError(
            f"Custom item '{slug}' sprite file must be between 1 byte and {MAX_CUSTOM_ITEM_BYTES} bytes."
        )
    try:
        with Image.open(path) as opened:
            if opened.format != "PNG":
                raise CustomItemError(f"Custom item '{slug}' sprite must be a PNG image.")
            if getattr(opened, "n_frames", 1) != 1:
                raise CustomItemError(f"Custom item '{slug}' sprite must be a static single-frame PNG.")
            if opened.size != CUSTOM_ITEM_SIZE:
                raise CustomItemError(
                    f"Custom item '{slug}' sprite must be strictly 16x16 pixels "
                    f"(got {opened.size[0]}x{opened.size[1]})."
                )
            return opened.convert("RGBA")
    except CustomItemError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise CustomItemError(f"Custom item '{slug}' sprite is not a readable PNG: {exc}") from exc


def build_objects_atlas_png(
    items: Sequence[CustomItem],
    project_root: str | os.PathLike[str],
) -> tuple[bytes, dict[str, int]]:
    """Pack all ready 16x16 custom item PNGs horizontally into one ``(16*N, 16)`` RGBA PNG.

    Placeholder items (``item.placeholder is True``) are skipped. Non-placeholder
    items must resolve cleanly inside ``project_root`` to strict 16x16 PNG files.
    Returns ``(png_bytes, {item.id: sprite_index})``.
    """
    ready_images: list[tuple[CustomItem, Image.Image]] = []
    for item in items:
        if item.placeholder:
            continue
        resolved = resolve_custom_item_path(project_root, item.sprite_ref)
        if resolved is None:
            raise CustomItemError(f"Custom item '{item.slug}' is marked ready but has no sprite_ref.")
        img = _inspect_item_png(resolved, item.slug)
        ready_images.append((item, img))

    if not ready_images:
        return (b"", {})

    atlas = Image.new("RGBA", (16 * len(ready_images), 16), (0, 0, 0, 0))
    index_map: dict[str, int] = {}
    for idx, (item, img) in enumerate(ready_images):
        atlas.paste(img, (idx * 16, 0))
        index_map[item.id] = idx

    buf = io.BytesIO()
    atlas.save(buf, format="PNG")
    return (buf.getvalue(), index_map)


def validate_custom_items_and_recipes(
    items: Sequence[CustomItem],
    recipes: Sequence[CustomRecipe] = (),
    *,
    project_root: str | os.PathLike[str] | None = None,
    require_ready_art: bool = False,
) -> list[dict[str, str]]:
    """Validate custom items and recipes, returning structured MEETC#TE issue dicts."""
    issues: list[dict[str, str]] = []

    def add(level: str, field_name: str, message: str) -> None:
        issues.append({"level": level, "field": field_name, "message": message})

    seen_item_ids: set[str] = set()
    seen_slugs: set[str] = set()
    items_by_id: dict[str, CustomItem] = {}
    items_by_slug: dict[str, CustomItem] = {}

    for idx, item in enumerate(items):
        base = f"custom_items.{idx}"
        if not item.id or not _valid_text(item.id, 100):
            add("error", f"{base}.id", "Custom item needs a valid nonempty ID.")
        elif item.id in seen_item_ids:
            add("error", f"{base}.id", f"Duplicate custom item ID '{item.id}'.")
        else:
            seen_item_ids.add(item.id)
            items_by_id[item.id] = item

        if not isinstance(item.slug, str) or not _SLUG_RE.fullmatch(item.slug):
            add(
                "error",
                f"{base}.slug",
                "Custom item slug must start with a letter and use 1-48 letters, digits, or underscores.",
            )
        elif item.slug in seen_slugs:
            add("error", f"{base}.slug", f"Duplicate custom item slug '{item.slug}'.")
        else:
            seen_slugs.add(item.slug)
            items_by_slug[item.slug] = item

        if not _valid_text(item.display_name, 120) or not item.display_name.strip():
            add("error", f"{base}.display_name", "Custom item needs a nonempty display name.")
        if not _valid_text(item.description, 1000):
            add("error", f"{base}.description", "Custom item description must be valid text (<= 1000 chars).")
        if item.item_type not in VALID_OBJECT_TYPES:
            add(
                "error",
                f"{base}.item_type",
                f"Object type '{item.item_type}' must be one of: {', '.join(VALID_OBJECT_TYPES)}.",
            )
        if not _is_int(item.category):
            add("error", f"{base}.category", "Category must be a whole integer.")
        if not _is_int(item.price) or item.price < 0:
            add("error", f"{base}.price", "Price must be a nonnegative integer.")
        if not _is_int(item.edibility) or item.edibility < -300:
            add("error", f"{base}.edibility", "Edibility must be -300 (inedible) or higher.")
        if item.gift_taste not in GIFT_TASTE_CHOICES:
            add(
                "error",
                f"{base}.gift_taste",
                "Gift taste override must be blank, love, like, neutral, dislike, or hate.",
            )

        for b_idx, buff in enumerate(item.buffs):
            b_base = f"{base}.buffs.{b_idx}"
            if not _is_int(buff.duration) or (buff.duration <= 0 and buff.duration != -2):
                add("error", f"{b_base}.duration", "Buff duration must be a positive number of seconds (or -2 for all day).")
            for attr_name, attr_val in buff.attributes:
                if attr_name not in VALID_BUFF_ATTRIBUTES:
                    add("error", f"{b_base}.attributes", f"Unknown Stardew buff attribute '{attr_name}'.")
                elif not _is_finite_number(attr_val):
                    add("error", f"{b_base}.attributes", f"Buff attribute '{attr_name}' must be a finite number.")

        if isinstance(item.sprite_ref, Mapping):
            selected = item.sprite_ref.get("selected", "original")
            if not isinstance(selected, str) or selected not in _ARTWORK_VERSIONS:
                add(
                    "error",
                    f"{base}.sprite_ref",
                    "Custom item sprite selection must be original, prepared, painted, or generated.",
                )

        for ref_str in _iter_sprite_ref_strings(item.sprite_ref):
            try:
                _validate_relative_asset_path(ref_str)
                if project_root is not None:
                    resolve_custom_item_path(project_root, ref_str)
            except CustomItemError as exc:
                add("error", f"{base}.sprite_ref", str(exc))

        if item.placeholder:
            level = "error" if require_ready_art else "warning"
            add(
                level,
                f"{base}.placeholder",
                f"Custom item '{item.display_name or item.slug}' is a placeholder and needs a 16x16 PNG icon.",
            )
        elif project_root is not None:
            try:
                resolved = resolve_custom_item_path(project_root, item.sprite_ref)
                if resolved is None:
                    add("error", f"{base}.sprite_ref", f"Custom item '{item.slug}' needs a 16x16 PNG sprite_ref.")
                else:
                    _inspect_item_png(resolved, item.slug)
            except CustomItemError as exc:
                add("error", f"{base}.sprite_ref", str(exc))

    seen_recipe_ids: set[str] = set()
    seen_recipe_keys: dict[str, set[str]] = {"cooking": set(), "crafting": set()}

    for idx, recipe in enumerate(recipes):
        base = f"custom_recipes.{idx}"
        if not recipe.id or not _valid_text(recipe.id, 100):
            add("error", f"{base}.id", "Custom recipe needs a valid nonempty ID.")
        elif recipe.id in seen_recipe_ids:
            add("error", f"{base}.id", f"Duplicate custom recipe ID '{recipe.id}'.")
        else:
            seen_recipe_ids.add(recipe.id)

        if recipe.recipe_kind not in RECIPE_KINDS:
            add("error", f"{base}.recipe_kind", "Recipe kind must be 'cooking' or 'crafting'.")

        matched_item = items_by_id.get(recipe.item_id) or items_by_slug.get(recipe.item_id)
        if matched_item is None:
            add("error", f"{base}.item_id", f"Recipe references unknown custom item '{recipe.item_id}'.")

        if recipe.display_name:
            if not _valid_text(recipe.display_name, 120):
                add("error", f"{base}.display_name", "Recipe display name must be valid text (<= 120 chars).")
            elif any(ch in recipe.display_name for ch in ("/", "%", "^")):
                add("error", f"{base}.display_name", "Recipe display name cannot contain '/', '%', or '^'.")

        if not recipe.ingredients:
            add("error", f"{base}.ingredients", "Recipe must list at least one ingredient.")
        else:
            for ing_idx, (ing_id, qty) in enumerate(recipe.ingredients):
                if not isinstance(ing_id, str) or not ing_id.strip() or any(ch.isspace() or ch == "/" for ch in ing_id.strip()):
                    add("error", f"{base}.ingredients.{ing_idx}", "Ingredient ID must be a nonempty token without spaces or '/'.")
                if not _is_int(qty) or qty < 1:
                    add("error", f"{base}.ingredients.{ing_idx}", "Ingredient quantity must be at least 1.")

        if not _is_int(recipe.yield_count) or recipe.yield_count < 1:
            add("error", f"{base}.yield_count", "Recipe yield count must be at least 1.")

        if recipe.unlock_mode not in RECIPE_UNLOCK_MODES:
            add("error", f"{base}.unlock_mode", "Unlock mode must be 'mail', 'hearts', or 'default'.")
        elif recipe.unlock_mode == "hearts":
            if not _is_int(recipe.unlock_hearts) or not 1 <= recipe.unlock_hearts <= 14:
                add("error", f"{base}.unlock_hearts", "Hearts unlock threshold must be between 1 and 14.")
            else:
                add(
                    "warning",
                    f"{base}.unlock_mode",
                    "Using unlock_mode='hearts' emits 'f <Npc> <hearts>', which triggers Stardew's built-in "
                    "<Npc>Cooking/<Npc>Crafting auto-mail. Prefer unlock_mode='mail' with a custom letter.",
                )

        if recipe.recipe_kind == "crafting" and recipe.station not in CRAFTING_STATIONS:
            add("error", f"{base}.station", "Crafting station must be 'Home' or 'Field'.")

        if recipe.recipe_kind in seen_recipe_keys:
            rkey = recipe_key_for(recipe, matched_item)
            if rkey in seen_recipe_keys[recipe.recipe_kind]:
                add("error", f"{base}.display_name", f"Duplicate {recipe.recipe_kind} recipe key '{rkey}'.")
            else:
                seen_recipe_keys[recipe.recipe_kind].add(rkey)

    return issues


def _compile_item_buffs(item: CustomItem) -> list[dict[str, Any]] | None:
    compiled: list[dict[str, Any]] = []
    default_id = "Drink" if item.is_drink else "Food"
    for buff in item.buffs:
        if buff.is_empty():
            continue
        entry: dict[str, Any] = {
            "Id": buff.id.strip() or default_id,
            "Duration": buff.duration,
        }
        if buff.buff_id.strip():
            entry["BuffId"] = buff.buff_id.strip()
        if buff.is_debuff:
            entry["IsDebuff"] = True
        if buff.glow_color.strip():
            entry["GlowColor"] = buff.glow_color.strip()
        if buff.attributes:
            entry["CustomAttributes"] = {attr: float(val) for attr, val in buff.attributes}
        compiled.append(entry)
    return compiled if compiled else None


def _recipe_unlock_field(recipe: CustomRecipe, npc_internal_name: str) -> str:
    if recipe.unlock_mode == "mail":
        # CRITICAL 1.6.15 TRAP: NEVER emit `f <Npc> <hearts>` for mail-unlocked
        # recipes, or Stats.checkForFriendshipAchievements queues missing auto-mail!
        return "none"
    if recipe.unlock_mode == "default":
        return "default"
    return f"f {npc_internal_name} {recipe.unlock_hearts}"


def compile_custom_items_patches(
    items: Sequence[CustomItem],
    recipes: Sequence[CustomRecipe],
    npc_internal_name: str,
    project_root: str | os.PathLike[str] | None = None,
    *,
    mod_id_token: str = "{{ModId}}",
) -> tuple[list[dict[str, Any]], dict[str, bytes]]:
    """Compile custom items & recipes into Content Patcher 2.x patches and atlas bytes.

    Patch emission order respects 1.6.15 dependencies strictly:
    1. ``Load`` ``Mods/{{ModId}}/Objects`` -> ``assets/objects.png``
    2. ``EditData`` ``Data/Objects``
    3. ``EditData`` ``Data/CookingRecipes``
    4. ``EditData`` ``Data/CraftingRecipes``
    """
    ready_items = [item for item in items if not item.placeholder]
    if not ready_items and not recipes:
        return ([], {})

    patches: list[dict[str, Any]] = []
    extra_files: dict[str, bytes] = {}
    sprite_indices: dict[str, int] = {}

    if ready_items:
        if project_root is not None:
            atlas_bytes, sprite_indices = build_objects_atlas_png(ready_items, project_root)
            if atlas_bytes:
                extra_files[ATLAS_ASSET_PATH] = atlas_bytes
        else:
            sprite_indices = {item.id: idx for idx, item in enumerate(ready_items)}

        texture_target = f"Mods/{mod_id_token}/Objects"
        patches.append({
            "LogName": f"{npc_internal_name}: Custom signature item atlas [MEETC#TE:item:]",
            "Action": "Load",
            "Target": texture_target,
            "FromFile": ATLAS_ASSET_PATH,
        })

        object_entries: dict[str, dict[str, Any]] = {}
        for item in ready_items:
            obj_key = unqualified_custom_item_id(item.slug, mod_id_token=mod_id_token)
            object_entries[obj_key] = {
                "Name": obj_key,
                "DisplayName": item.display_name,
                "Description": item.description,
                "Type": item.item_type,
                "Category": item.category,
                "Price": item.price,
                "Texture": texture_target,
                "SpriteIndex": sprite_indices[item.id],
                "Edibility": item.edibility,
                "IsDrink": item.is_drink,
                "Buffs": _compile_item_buffs(item),
                "CanBeGivenAsGift": item.can_be_given_as_gift,
                "CanBeTrashed": item.can_be_trashed,
                "ExcludeFromShippingCollection": item.exclude_from_shipping,
                "ExcludeFromFishingCollection": item.exclude_from_fishing,
                "ExcludeFromRandomSale": item.exclude_from_random_sale,
                "ContextTags": list(item.context_tags) if item.context_tags else None,
            }

        patches.append({
            "LogName": f"{npc_internal_name}: Custom signature objects [MEETC#TE:item:]",
            "Action": "EditData",
            "Target": "Data/Objects",
            "Entries": object_entries,
        })

    items_by_id = {item.id: item for item in items}
    items_by_slug = {item.slug: item for item in items}
    cooking_entries: dict[str, str] = {}
    crafting_entries: dict[str, str] = {}

    for recipe in recipes:
        matched_item = items_by_id.get(recipe.item_id) or items_by_slug.get(recipe.item_id)
        if matched_item is not None and matched_item.placeholder:
            continue
        if matched_item is not None:
            out_id = unqualified_custom_item_id(matched_item.slug, mod_id_token=mod_id_token)
        else:
            out_id = resolve_item_ref(recipe.item_id, items, mod_id_token=mod_id_token, qualified=False)
        output_field = f"{out_id} {recipe.yield_count}" if recipe.yield_count > 1 else out_id

        ing_tokens: list[str] = []
        for ing_id, qty in recipe.ingredients:
            resolved_ing = resolve_item_ref(ing_id, items, mod_id_token=mod_id_token, qualified=False)
            ing_tokens.append(f"{resolved_ing} {qty}")
        ingredients_field = " ".join(ing_tokens)

        unlock_field = _recipe_unlock_field(recipe, npc_internal_name)
        key = recipe_key_for(recipe, matched_item)
        display_name = (
            recipe.display_name.strip()
            or (matched_item.display_name.strip() if matched_item is not None else "")
            or key.replace("_", " ")
        ).replace("/", " ")

        if recipe.recipe_kind == "cooking":
            # Exact 5-field Data/CookingRecipes format:
            # <ingredients>/1 10/<output_id>[ count]/<unlock>/<display_name>
            cooking_entries[key] = f"{ingredients_field}/1 10/{output_field}/{unlock_field}/{display_name}"
        else:
            # Exact 6-field Data/CraftingRecipes format:
            # <ingredients>/<Home|Field>/<output_id>[ count]/<is_big>/<unlock>/<display_name>
            station = recipe.station if recipe.station in CRAFTING_STATIONS else "Home"
            big_flag = "true" if recipe.is_big_craftable else "false"
            crafting_entries[key] = (
                f"{ingredients_field}/{station}/{output_field}/{big_flag}/{unlock_field}/{display_name}"
            )

    if cooking_entries:
        patches.append({
            "LogName": f"{npc_internal_name}: Custom cooking recipes [MEETC#TE:item:]",
            "Action": "EditData",
            "Target": "Data/CookingRecipes",
            "Entries": cooking_entries,
        })

    if crafting_entries:
        patches.append({
            "LogName": f"{npc_internal_name}: Custom crafting recipes [MEETC#TE:item:]",
            "Action": "EditData",
            "Target": "Data/CraftingRecipes",
            "Entries": crafting_entries,
        })

    return (patches, extra_files)
