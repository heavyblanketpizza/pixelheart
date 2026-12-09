"""It's the thought that counts: item search, gift taste lists, neutral overrides and custom reactions."""
from __future__ import annotations

from difflib import get_close_matches

from meetcute_core.catalog import CATEGORY_NAMES
from meetcute_core.gift_defaults import SPECIAL_GIFT_IDS, vanilla_gift_tastes
from meetcute_core.validation import DraftValidationError, validate_nested

from ..catalog import catalog_items
from ..providers import ToolSpec
from . import ToolError, ToolOutcome
from .dialogue import check_text


TASTES = ("love", "like", "dislike", "hate")
ALL_TASTES = (*TASTES, "neutral")
MAX_PER_TASTE = 40
_REACTION_SCHEMA = {
    "anyOf": [
        {
            "type": "object",
            "properties": {
                taste: {"type": ["string", "null"],
                        "description": f"Custom line said when receiving a {taste} gift (no '/' or '{{{{' tokens; empty string resets to default, null keeps existing)."}
                for taste in ALL_TASTES
            },
            "required": list(ALL_TASTES),
            "additionalProperties": False,
        },
        {"type": "null"},
    ],
    "description": "Optional custom spoken reactions for love, like, dislike, hate and neutral gifts; null keeps existing reactions.",
}
SEARCH_SPEC = ToolSpec(
    "search_items",
    "Find items the character could be given, by name (supports comma-separated words) or by category alone. "
    "Returns up to 20 matches as 'id · name · category · universal: <taste>' showing Stardew's universal default taste. "
    "Use the ids with set_gifts and the gift occasion of write_dialogue.",
    {
        "type": "object",
        "properties": {
            "query": {"type": ["string", "null"],
                      "description": "Part of an item name (or comma-separated words like 'coffee, honey, tea'); may be empty or null when browsing by category."},
            "category": {"type": ["string", "null"],
                         "description": "Optional category to filter or browse, such as Fruit, Flowers, Cooking, Gems, Minerals, Fish, Vegetables or Artisan goods."},
        },
        "required": ["query", "category"],
        "additionalProperties": False,
    },
    read_only=True,
)
GIFTS_SPEC = ToolSpec(
    "set_gifts",
    "Replace the character's personal gift taste lists with item ids from search_items: love, like, dislike, hate, "
    "plus optional neutral overrides and custom spoken gift reactions. Unlisted items inherit Stardew Valley's universal "
    "tastes (for example gems, flowers, artisan goods and cooking are universally liked, artifacts disliked, trash hated); "
    "put an item in neutral to override its universal taste back to neutral. Each list holds up to 40 ids and an item may "
    "appear in only one list.",
    {
        "type": "object",
        "properties": {
            **{taste: {"type": "array", "items": {"type": "string"}, "description": f"Item ids they {taste}."}
               for taste in TASTES},
            "neutral": {"anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "null"}],
                        "description": "Optional item ids forced to neutral, overriding universal tastes; null keeps existing overrides."},
            "reactions": _REACTION_SCHEMA,
        },
        "required": [*TASTES, "neutral", "reactions"],
        "additionalProperties": False,
    },
)


def _name(item):
    return str(item.get("name", ""))


def _category(item):
    return str(item.get("category_name") or CATEGORY_NAMES.get(item.get("category"), "Other"))


def _universal_label(item_id: str, defaults: dict[str, str]) -> str:
    if item_id in SPECIAL_GIFT_IDS:
        return "special"
    return defaults.get(item_id, "unknown")


def closest_names(query, items, n=3) -> list[str]:
    """Up to ``n`` '<id> · <name>' hints for a word that is not an item id."""
    by_name = {}
    for item in items:
        by_name.setdefault(_name(item), item)
    names = get_close_matches(str(query), list(by_name), n=n, cutoff=0.5)
    if not names:
        needle = str(query).casefold()
        names = [name for name in by_name if needle and needle in name.casefold()][:n]
    return [f"{by_name[name]['id']} · {name}" for name in names]


def _category_matches(item_category: str, wanted: str) -> bool:
    cat = item_category.casefold()
    return cat == wanted or cat == wanted + "s" or wanted == cat + "s"


def search_items(document, input, context):
    raw_query = input.get("query")
    query = str(raw_query or "").strip() if raw_query is not None else ""
    raw_category = input.get("category")
    category_display = raw_category.strip() if isinstance(raw_category, str) and raw_category.strip() else None
    category = category_display.casefold() if category_display else None
    if not query and category is None:
        raise ToolError("Give a word to search for or a category.")
    needles = [part.strip().casefold() for part in query.split(",") if part.strip()] if query else []
    items = catalog_items(document)
    matches = sorted(
        (
            item for item in items
            if (not needles or any(needle in _name(item).casefold() for needle in needles))
            and (category is None or _category_matches(_category(item), category))
        ),
        key=_name,
    )
    if not matches:
        if category is not None:
            available = sorted({_category(item) for item in items})
            if not any(_category_matches(cat, category) for cat in available):
                return ToolOutcome(document, None,
                                   f"No category called '{category_display}'. Available categories: {', '.join(available)}.")
            if query:
                return ToolOutcome(document, None, f"No items in '{category_display}' match '{query}'. Try a shorter word.")
            return ToolOutcome(document, None, f"No items in '{category_display}'.")
        return ToolOutcome(document, None, f"No items match '{query}'. Try a shorter word.")
    defaults = vanilla_gift_tastes()
    lines = [
        f"{item['id']} · {_name(item)} · {_category(item)} · universal: {_universal_label(item['id'], defaults)}"
        for item in matches[:20]
    ]
    if len(matches) > 20:
        lines.append(f"…and {len(matches) - 20} more. Narrow the search.")
    return ToolOutcome(document, None, "\n".join(lines))


def set_gifts(document, input, context):
    items = catalog_items(document)
    known = {item["id"] for item in items}
    existing = document["character"].get("gifts") if isinstance(document["character"].get("gifts"), dict) else {}
    lists, owner = {}, {}

    def clean_list(taste, ids):
        if not isinstance(ids, list) or len(ids) > MAX_PER_TASTE or any(not isinstance(item, str) for item in ids):
            raise ToolError(f"The {taste} list must hold up to {MAX_PER_TASTE} item ids.")
        cleaned = []
        for item_id in ids:
            item_id = item_id.strip()
            if item_id not in known:
                closest = closest_names(item_id, items)
                hint = f" Closest items: {', '.join(closest)}" if closest else " Use search_items to find ids."
                raise ToolError(f"'{item_id}' isn't an item id.{hint}")
            if owner.get(item_id, taste) != taste:
                raise ToolError(f"'{item_id}' appears in more than one list.")
            owner[item_id] = taste
            if item_id not in cleaned:
                cleaned.append(item_id)
        return cleaned

    for taste in TASTES:
        lists[taste] = clean_list(taste, input.get(taste))
    if input.get("neutral") is not None:
        lists["neutral"] = clean_list("neutral", input.get("neutral"))
    elif isinstance(existing.get("neutral"), list) and existing["neutral"]:
        kept_neutral = [item for item in existing["neutral"] if isinstance(item, str) and item.strip() and item.strip() not in owner]
        if kept_neutral:
            lists["neutral"] = kept_neutral

    raw_reactions = input.get("reactions")
    if raw_reactions is not None:
        if not isinstance(raw_reactions, dict):
            raise ToolError("reactions must be an object mapping love, like, dislike, hate, or neutral to text.")
        unknown_keys = sorted(set(raw_reactions) - set(ALL_TASTES))
        if unknown_keys:
            raise ToolError("Unknown reaction keys: " + ", ".join(unknown_keys) + ".")
        merged_reactions = dict(existing.get("reactions")) if isinstance(existing.get("reactions"), dict) else {}
        for taste, line in raw_reactions.items():
            if line is None:
                continue
            if not isinstance(line, str) or len(line) > 2000 or "\x00" in line:
                raise ToolError(f"Reaction for {taste} must be text of at most 2000 characters.")
            if "/" in line:
                raise ToolError(f"Reaction for {taste}: remove '/' (Stardew uses '/' to separate gift tastes).")
            if line.strip():
                check_text(line, f"reaction ({taste})")
                merged_reactions[taste] = line.strip()
            else:
                merged_reactions.pop(taste, None)
        if merged_reactions:
            lists["reactions"] = merged_reactions
    elif isinstance(existing.get("reactions"), dict) and existing["reactions"]:
        lists["reactions"] = dict(existing["reactions"])

    try:
        validated = validate_nested("gifts", lists)
    except DraftValidationError as exc:
        raise ToolError("; ".join(exc.errors.values())) from None
    document["character"]["gifts"] = validated
    detail = (f"{len(validated['love'])} loved · {len(validated['like'])} liked · "
              f"{len(validated['dislike'])} disliked · {len(validated['hate'])} hated")
    if validated.get("neutral"):
        detail += f" · {len(validated['neutral'])} neutral"
    if validated.get("reactions"):
        detail += f" · {len(validated['reactions'])} reaction{'' if len(validated['reactions']) == 1 else 's'}"
    receipt = {"section": "gifts", "title": "Updated Gifts", "detail": detail}
    return ToolOutcome(document, receipt, f"Done. {detail}.")


TOOLS = ((SEARCH_SPEC, search_items), (GIFTS_SPEC, set_gifts))
