"""It's the thought that counts: item search, gift taste lists, neutral overrides and custom reactions."""
from __future__ import annotations

from difflib import get_close_matches

from meetcute_core.catalog import CATEGORY_NAMES
from meetcute_core.exporting import GIFT_IDS
from meetcute_core.gift_defaults import SPECIAL_GIFT_IDS, vanilla_gift_tastes
from meetcute_core.gift_reactions import reaction_lines
from meetcute_core.validation import DraftValidationError, validate_nested

from ..catalog import catalog_items
from ..providers import ToolSpec
from . import ToolError, ToolOutcome
from .dialogue import REPLY_TYPES, check_text


TASTES = ("love", "like", "dislike", "hate")
ALL_TASTES = (*TASTES, "neutral")
MAX_PER_TASTE = 40
_REACTION_SCHEMA = {
    "anyOf": [
        {
            "type": "object",
            "properties": {
                taste: {"anyOf": REPLY_TYPES,
                        "description": f"For {taste} gifts, text edits the first reply. A nonempty list replaces all replies. "
                                       "An empty string resets to default and null keeps existing replies. Avoid '/' and '{{'."}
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
    "Change personal gift tastes or write gift reactions. Use null for every taste list when writing only replies. "
    "An array replaces that list with item ids from search_items. An empty array clears it. "
    "Items moved to a new list leave their previous list. Unlisted items inherit Stardew Valley's universal "
    "tastes (for example gems, flowers, artisan goods and cooking are universally liked, artifacts disliked, trash hated); "
    "put an item in neutral to override its universal taste back to neutral. Each list holds up to 40 ids and an item may "
    "appear in only one list. Stardrop Tea has special behavior and cannot be assigned a taste.",
    {
        "type": "object",
        "properties": {
            **{taste: {"anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "null"}],
                       "description": f"Item ids they {taste}. Use null to keep existing choices."}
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

    def item_key(value):
        value = value.strip()
        if value.startswith(("(O)", "id:")):
            return value[3:]
        return value

    def clean_list(taste, ids):
        if not isinstance(ids, list) or len(ids) > MAX_PER_TASTE or any(not isinstance(item, str) for item in ids):
            raise ToolError(f"The {taste} list must hold up to {MAX_PER_TASTE} item ids.")
        cleaned = []
        for item_id in ids:
            item_id = item_key(item_id)
            if item_id in SPECIAL_GIFT_IDS:
                raise ToolError("Stardrop Tea follows its own gift rules. Leave it out of all taste lists.")
            if item_id not in known:
                closest = closest_names(item_id, items)
                hint = f" Closest items: {', '.join(closest)}" if closest else " Use search_items to find ids."
                raise ToolError(f"'{item_id}' isn't an item id.{hint}")
            if owner.get(item_id, taste) != taste:
                raise ToolError(f"'{item_id}' appears in more than one list.")
            owner[item_id] = taste
            # The exporter accepts bare numeric IDs, but named objects need
            # their qualifier so they cannot be mistaken for a display name.
            stored = item_id if item_id.isdigit() else "(O)" + item_id
            if stored not in cleaned:
                cleaned.append(stored)
        return cleaned

    for taste in ALL_TASTES:
        if input.get(taste) is not None:
            lists[taste] = clean_list(taste, input[taste])
    retained = [taste for taste in ALL_TASTES if taste not in lists and taste in existing]
    if retained:
        names = {}
        for item in items:
            name = _name(item).casefold()
            names[name] = item["id"] if name not in names else None

        def saved_key(value):
            value = value.strip()
            if value.startswith("tag:"):
                return value[4:]
            if value.startswith(("(O)", "id:")) or value in known:
                return item_key(value)
            return GIFT_IDS.get(value.casefold()) or names.get(value.casefold()) or value

        for taste in retained:
            kept = [item for item in existing[taste] if saved_key(item) not in owner]
            if kept or taste != "neutral":
                lists[taste] = kept

    raw_reactions = input.get("reactions")
    if raw_reactions is not None:
        if not isinstance(raw_reactions, dict):
            raise ToolError("reactions must be an object mapping love, like, dislike, hate, or neutral to text.")
        unknown_keys = sorted(set(raw_reactions) - set(ALL_TASTES))
        if unknown_keys:
            raise ToolError("Unknown reaction keys: " + ", ".join(unknown_keys) + ".")
        merged_reactions = dict(existing.get("reactions")) if isinstance(existing.get("reactions"), dict) else {}
        for taste, value in raw_reactions.items():
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                merged_reactions.pop(taste, None)
                continue
            lines = reaction_lines(value)
            if not lines:
                raise ToolError(f"Add at least one {taste} reply or send an empty string to restore the default.")
            for number, line in enumerate(lines, 1):
                if not isinstance(line, str) or len(line) > 2000 or "\x00" in line:
                    raise ToolError(f"Reaction for {taste} must be text of at most 2000 characters.")
                if "/" in line:
                    raise ToolError(f"Reaction for {taste}: remove '/' (Stardew uses '/' to separate gift tastes).")
                check_text(line, f"reaction ({taste}, reply {number})")
            replies = [line.strip() for line in lines]
            if isinstance(value, str):
                replies.extend(reaction_lines(merged_reactions.get(taste, []))[1:])
            merged_reactions[taste] = replies[0] if len(replies) == 1 else replies
        if merged_reactions:
            lists["reactions"] = merged_reactions
    elif isinstance(existing.get("reactions"), dict) and existing["reactions"]:
        lists["reactions"] = dict(existing["reactions"])

    try:
        validated = validate_nested("gifts", lists)
    except DraftValidationError as exc:
        raise ToolError("; ".join(exc.errors.values())) from None
    extensions = {key: value for key, value in existing.items() if key not in (*ALL_TASTES, "reactions")}
    document["character"]["gifts"] = {**extensions, **validated}
    detail = (f"{len(validated['love'])} loved · {len(validated['like'])} liked · "
              f"{len(validated['dislike'])} disliked · {len(validated['hate'])} hated")
    if validated.get("neutral"):
        detail += f" · {len(validated['neutral'])} neutral"
    if validated.get("reactions"):
        detail += f" · {len(validated['reactions'])} reaction{'' if len(validated['reactions']) == 1 else 's'}"
    receipt = {"section": "gifts", "title": "Updated Gifts", "detail": detail}
    if raw_reactions and all(input.get(taste) is None for taste in ALL_TASTES):
        edited = [taste for taste, value in raw_reactions.items() if value is not None]
        if edited:
            receipt = {"section": "dialogue", "title": "Updated Gift reactions", "gift_taste": edited[0],
                       "detail": ", ".join(taste.title() for taste in edited)}
    return ToolOutcome(document, receipt, f"Done. {detail}.")


TOOLS = ((SEARCH_SPEC, search_items), (GIFTS_SPEC, set_gifts))
