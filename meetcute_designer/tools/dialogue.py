"""What they say: everyday lines, with a provenance notice on every generated line."""
from __future__ import annotations

import copy
import re
import uuid

from meetcute_core.custom_items import parse_custom_items, qualified_custom_item_id
from meetcute_core.dialogue_keys import DAYS, HEARTS, SEASONS, build_trigger
from meetcute_core.dialogue_templates import (
    MAX_DIALOGUES,
    apply_dialogue_examples,
    dialogue_conflicts,
    overwrite_dialogue_examples,
)
from meetcute_core.gift_reactions import dialogue_lines, is_gift_dialogue
from meetcute_core.provenance import validate_source
from meetcute_core.story import exported_mod_id

from ..catalog import item_names
from ..providers import ToolSpec
from . import ToolError, ToolOutcome
from .routine import known_places


TEXT_RULE = ("Use only $h $s $l $a $u feelings (nothing for neutral), #$b# for a new box and @ for the farmer's name; "
             "no other $ or # commands, no % commands and no {{ tokens.")
_EXPRESSION = re.compile(r"\$(?:[hslau]\b|\d+(?=\s*(?:$|[#$])))")
_ADVANCED_MARKER = re.compile(r"[$#^|{}\[\]]|%(?:[A-Za-z]|%)")
_UNKNOWN_CODE = re.compile(r"\$n\b")
_CUSTOM_ITEM_SLUG = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}\Z")
_CUSTOM_GIFT_TRIGGER = re.compile(r"AcceptGift_\(O\)\{\{ModId\}\}_[A-Za-z][A-Za-z0-9_]{0,47}\Z")
ATTRIBUTION = "Written by an AI model from the creator's own description in MEETC#TE. Review before sharing."
OCCASIONS = ("introduction", "resort", "weekday", "date", "place", "gift", "birthday_gift")
REPLY_TYPES = [{"type": "string"}, {"type": "array", "items": {"type": "string"}}, {"type": "null"}]


def _nullable_enum(kind, choices, description):
    return {"anyOf": [{"type": kind, "enum": list(choices)}, {"type": "null"}], "description": description}


WHEN_SCHEMA = {
    "type": "object",
    "properties": {
        "occasion": {"type": "string", "enum": list(OCCASIONS),
                     "description": "introduction: first meeting. resort: Ginger Island resort visit. weekday: a day of the week (optionally one season and a minimum hearts). "
                                    "date: one calendar day. place: at a location (optionally on one weekday). gift: when given an item. "
                                    "birthday_gift: a birthday gift they like or dislike."},
        "day": _nullable_enum("string", DAYS, "Weekday, for weekday and place occasions."),
        "season": _nullable_enum("string", SEASONS, "Season, for weekday (optional) and date occasions."),
        "hearts": _nullable_enum("integer", HEARTS, "Minimum hearts for a weekday line: 0, 2, 4, 6, 8 or 10."),
        "date": {"type": ["integer", "null"], "description": "Day of the month, 1 to 28, for the date occasion."},
        "location": {"type": ["string", "null"], "description": "Place id from list_places, for the place occasion."},
        "item": {"type": ["string", "null"], "description": "Item id from search_items or a character custom item slug/id, for the gift occasion."},
        "liked": {"type": ["boolean", "null"], "description": "For birthday_gift: true when they like the gift."},
    },
    "required": ["occasion", "day", "season", "hearts", "date", "location", "item", "liked"],
    "additionalProperties": False,
}
SPEC = ToolSpec(
    "write_dialogue",
    "Write, replace or remove everyday dialogue lines, each for a plain-language occasion. Write a whole set at once "
    "(the introduction and all seven weekdays, for example). " + TEXT_RULE + " "
    "Mode fill keeps lines the creator already wrote; replace overwrites them; remove deletes the matching triggers.",
    {
        "type": "object",
        "properties": {
            "lines": {"type": "array", "description": "1 to 60 lines.",
                      "items": {"type": "object",
                                "properties": {"when": WHEN_SCHEMA,
                                               "text": {"anyOf": REPLY_TYPES,
                                                        "description": "Text edits the first reply only. For gift and birthday_gift, "
                                                                       "send a nonempty list to replace all replies in order. "
                                                                       "Use #$b# to continue one reply. Null is for remove."}},
                                "required": ["when", "text"], "additionalProperties": False}},
            "mode": {"type": "string", "enum": ["fill", "replace", "remove"]},
        },
        "required": ["lines", "mode"],
        "additionalProperties": False,
    },
)


def _resolve_custom_gift_slug(raw_item: str, custom_items, *, mod_id: str = "") -> str | None:
    token = raw_item.strip()
    if not token or not custom_items:
        return None
    bare = token[3:] if token.startswith("(O)") else token
    if token.startswith("custom:"):
        slug_candidate = token[len("custom:"):].strip()
    elif bare.startswith("{{ModId}}_"):
        slug_candidate = bare[len("{{ModId}}_"):]
    elif mod_id and bare.startswith(f"{mod_id}_"):
        slug_candidate = bare[len(mod_id) + 1:]
    else:
        slug_candidate = bare
    for item in custom_items:
        item_id = item.id if hasattr(item, "id") else (item.get("id", "") if isinstance(item, dict) else "")
        item_slug = item.slug if hasattr(item, "slug") else (item.get("slug", "") if isinstance(item, dict) else "")
        if item_slug and (token in (item_id, item_slug) or slug_candidate == item_slug):
            return item_slug
    return None


def occasion_key(when: dict, places: dict, item_ids=None, *, custom_items=(), mod_id: str = "") -> str:
    """The game's dialogue key for an occasion, or a ToolError the model can act on."""
    if not isinstance(when, dict):
        raise ToolError("Each line needs a 'when' object.")
    occasion = when.get("occasion")
    spec = {"occasion": occasion}
    if occasion == "weekday":
        spec.update(day=when.get("day"), season=when.get("season") or "", hearts=when.get("hearts") or 0)
    elif occasion == "date":
        spec.update(season=when.get("season"), day=when.get("date"))
    elif occasion == "place":
        location = when.get("location")
        if location not in places:
            raise ToolError(f"Unknown place '{location}'. Use list_places to see the places you can choose.")
        spec.update(location=location, day=when.get("day") or "")
    elif occasion == "gift":
        item = str(when.get("item") or "").strip()
        bare = item[3:] if item.startswith("(O)") else item
        matched_slug = _resolve_custom_gift_slug(item, custom_items, mod_id=mod_id)
        if matched_slug is not None:
            if not _CUSTOM_ITEM_SLUG.fullmatch(matched_slug):
                raise ToolError(f"Custom item slug '{matched_slug}' isn't a valid custom item id.")
            item = qualified_custom_item_id(matched_slug)
        elif item_ids is not None and bare not in item_ids:
            if item.startswith("custom:") or bare.startswith("{{ModId}}_"):
                raise ToolError(
                    f"'{item}' isn't an authored custom item on this character. Create it with manage_custom_items first, or use search_items for vanilla items."
                )
            raise ToolError(f"'{item}' isn't an item id. Use search_items to find it.")
        elif item.startswith("custom:") and _CUSTOM_ITEM_SLUG.fullmatch(item[len("custom:"):].strip()):
            item = qualified_custom_item_id(item[len("custom:"):].strip())
        elif item and not item.startswith("("):
            item = "(O)" + item
        spec.update(item=item)
    elif occasion == "birthday_gift":
        spec.update(liked=when.get("liked") is not False)
    elif occasion not in ("introduction", "resort"):
        raise ToolError("Choose an occasion: " + ", ".join(OCCASIONS) + ".")
    try:
        return build_trigger(spec)
    except ValueError as exc:
        raise ToolError(str(exc)) from None


def _has_advanced_commands(text: str) -> bool:
    """Match ``dialogue_pages.py``: allow literal '%' (like '100%'), reject '%command' and '%%'."""
    remaining = _EXPRESSION.sub("", text)
    remaining = remaining.replace("#$b#", "").replace("#$e#", "")
    return _ADVANCED_MARKER.search(remaining) is not None


def check_text(text, index) -> None:
    """The everyday-dialogue text rules, as a ToolError naming the line."""
    if not isinstance(text, str) or not text.strip():
        raise ToolError(f"Line {index}: write some text.")
    if "{{" in text or _has_advanced_commands(text) or _UNKNOWN_CODE.search(text):
        raise ToolError(f"Line {index}: {TEXT_RULE}")


def provenance_source(model_label: str) -> dict:
    label = re.sub(r"[/\\:]", "-", str(model_label or "").strip())[:200] or "unknown model"
    try:
        return validate_source({"provider": "ai-designer", "source_name": f"AI designer · {label}", "attribution": ATTRIBUTION})
    except ValueError as exc:
        raise ToolError(str(exc)) from None


def _apply_mixed_dialogue_examples(
    records: list[dict],
    examples: list[dict],
    mode: str,
    *,
    mod_id: str = "",
) -> tuple[list[dict], set[str]]:
    """Atomic merge matching ``dialogue_templates`` semantics while also accepting custom-item ``{{ModId}}`` triggers."""
    if not isinstance(records, (list, tuple)) or any(not isinstance(row, dict) for row in records):
        raise ToolError("Existing dialogue must be a list of dialogue records.")

    seen: set[str] = set()
    standard_examples: list[dict] = []
    for ex in examples:
        trigger = ex["trigger"].strip()
        if trigger in seen:
            raise ToolError(f'Dialogue trigger "{trigger}" is selected more than once.')
        seen.add(trigger)
        text = ex["text"]
        if not isinstance(text, str) or not text.strip() or len(text) > 8000 or "\x00" in text:
            raise ToolError(f'Dialogue example "{trigger}" needs nonempty text of at most 8000 characters.')
        if "{{" in text:
            raise ToolError(f'Dialogue example "{trigger}" cannot contain Content Patcher tokens.')
        if _CUSTOM_GIFT_TRIGGER.fullmatch(trigger):
            if len(trigger) > 160:
                raise ToolError("Each example needs a valid dialogue trigger of at most 160 characters.")
        else:
            standard_examples.append(ex)

    if standard_examples:
        try:
            dialogue_conflicts([], standard_examples)
        except ValueError as exc:
            raise ToolError(str(exc)) from None

    indexed: dict[str, list[int]] = {}
    for idx, row in enumerate(records):
        trig = row.get("trigger")
        if isinstance(trig, str) and trig.strip():
            indexed.setdefault(trig.strip(), []).append(idx)

    def _matches_for(trigger: str) -> list[int]:
        found = list(indexed.get(trigger, ()))
        if mod_id and _CUSTOM_GIFT_TRIGGER.fullmatch(trigger):
            legacy = trigger.replace("{{ModId}}", mod_id)
            for idx in indexed.get(legacy, ()):
                if idx not in found:
                    found.append(idx)
        return found

    additions = sum(not _matches_for(ex["trigger"].strip()) for ex in examples)
    if len(records) + additions > MAX_DIALOGUES:
        raise ToolError(f"A character can have up to {MAX_DIALOGUES} dialogue entries. Remove entries or select fewer examples.")

    skipped: set[str] = set()
    if mode == "fill":
        for ex in examples:
            trigger = ex["trigger"].strip()
            matches = _matches_for(trigger)
            if not matches:
                continue
            rows_hit = [records[i] for i in matches]
            if all(not str(reply or "").strip() for row in rows_hit for reply in dialogue_lines(row)):
                if len(matches) > 1:
                    raise ToolError(
                        f'Dialogue trigger "{trigger}" matches multiple existing entries. Resolve the duplicate triggers before replacing it.'
                    )
            else:
                skipped.add(trigger)

    result = copy.deepcopy(list(records))
    drop_indices: set[int] = set()
    used_ids = {row.get("id") for row in records if isinstance(row.get("id"), str)}
    for ex in examples:
        trigger = ex["trigger"].strip()
        if trigger in skipped:
            continue
        matches = _matches_for(trigger)
        if matches:
            if _CUSTOM_GIFT_TRIGGER.fullmatch(trigger):
                primary_idx = matches[0]
                row = result[primary_idx]
                row["trigger"] = trigger
                row["text"] = ex["text"]
                row.pop("source", None)
                row.pop("source_history", None)
                if "source" in ex:
                    row["source"] = copy.deepcopy(ex["source"])
                drop_indices.update(matches[1:])
            else:
                target_indices = matches[:1] if mode == "fill" else matches
                for idx in target_indices:
                    row = result[idx]
                    row["trigger"] = trigger
                    row["text"] = ex["text"]
                    row.pop("source", None)
                    row.pop("source_history", None)
                    if "source" in ex:
                        row["source"] = copy.deepcopy(ex["source"])
        else:
            entry_id = str(uuid.uuid4())
            while entry_id in used_ids:
                entry_id = str(uuid.uuid4())
            used_ids.add(entry_id)
            result.append({"id": entry_id, **copy.deepcopy(ex)})
    if drop_indices:
        result = [row for idx, row in enumerate(result) if idx not in drop_indices]
    return result, skipped


def write_dialogue(document, input, context):
    lines, mode = input.get("lines"), input.get("mode")
    if not isinstance(lines, list) or not 1 <= len(lines) <= 60:
        raise ToolError("Give between 1 and 60 lines.")
    if mode not in ("fill", "replace", "remove"):
        raise ToolError("Choose mode fill, replace or remove.")
    places = known_places(document)
    item_ids = set(item_names(document))
    character = document["character"]
    custom_items = parse_custom_items(character.get("custom_items"))
    mod_id = exported_mod_id(character) if str(character.get("internal_name") or "").strip() else ""
    records = character.get("dialogues", [])
    if mode == "remove":
        targets = set()
        for index, line in enumerate(lines, start=1):
            if not isinstance(line, dict):
                raise ToolError(f"Line {index} must be an object with when.")
            trig = occasion_key(line.get("when"), places, item_ids, custom_items=custom_items, mod_id=mod_id)
            targets.add(trig)
            if mod_id and _CUSTOM_GIFT_TRIGGER.fullmatch(trig):
                targets.add(trig.replace("{{ModId}}", mod_id))
        remaining = [row for row in records if not (isinstance(row, dict) and str(row.get("trigger", "")).strip() in targets)]
        removed = len(records) - len(remaining)
        if removed == 0:
            raise ToolError("None of those dialogue occasions exist on this character.")
        character["dialogues"] = remaining
        detail = f"{removed} line{'' if removed == 1 else 's'} removed"
        receipt = {"section": "dialogue", "title": "Updated Conversations", "detail": detail}
        return ToolOutcome(document, receipt, f"Done. {detail}.")
    source = provenance_source(context.model_label)
    examples, alternatives = [], {}
    for index, line in enumerate(lines, start=1):
        if not isinstance(line, dict):
            raise ToolError(f"Line {index} must be an object with when and text.")
        trigger = occasion_key(line.get("when"), places, item_ids, custom_items=custom_items, mod_id=mod_id)
        text = line.get("text")
        if isinstance(text, list):
            if line["when"]["occasion"] not in ("gift", "birthday_gift") or not text:
                raise ToolError(f"Line {index} needs a single string or a nonempty list for a gift occasion.")
            for number, reply in enumerate(text, 1):
                check_text(reply, f"{index}, reply {number}")
                if len(reply) > 8000 or "\x00" in reply:
                    raise ToolError(f"Line {index}, reply {number} needs at most 8000 characters without null bytes.")
            alternatives[trigger] = text[1:]
            text = text[0]
        else:
            check_text(text, index)
        examples.append({"trigger": trigger, "text": text, "source": source})
    skipped = set()
    if any(_CUSTOM_GIFT_TRIGGER.fullmatch(ex["trigger"]) for ex in examples):
        updated, skipped = _apply_mixed_dialogue_examples(records, examples, mode, mod_id=mod_id)
    else:
        try:
            if mode == "fill":
                conflicts = dialogue_conflicts(records, examples)
                decisions = {trigger: "replace" for trigger, rows in conflicts.items()
                             if all(not str(reply or "").strip() for row in rows for reply in dialogue_lines(row))}
                skipped = conflicts.keys() - decisions.keys()
                updated = apply_dialogue_examples(records, examples, decisions)
            else:
                updated = overwrite_dialogue_examples(records, examples)
        except ValueError as exc:
            raise ToolError(str(exc)) from None
    previous_by_id = {row["id"]: row for row in records if isinstance(row, dict) and isinstance(row.get("id"), str)}
    written = {example["trigger"] for example in examples} - skipped
    for index, row in enumerate(updated):
        trigger = row.get("trigger", "").strip()
        if trigger not in written:
            continue
        if trigger in alternatives:
            if alternatives[trigger]:
                row["alternatives"] = list(alternatives[trigger])
            else:
                row.pop("alternatives", None)
        elif row.get("alternatives"):
            # Replacing only the primary reply leaves the other author's
            # alternatives in place, so their attribution still applies.
            previous = previous_by_id.get(row.get("id")) if isinstance(row.get("id"), str) else None
            if previous is None and index < len(records):
                previous = records[index]
            if previous is None:
                continue
            history = list(previous.get("source_history", []))
            credit = previous.get("source")
            if credit and credit != source and credit not in history:
                history.append(credit)
            if len(history) > 100:
                raise ToolError(f"Can't retain all source credits for {trigger}. Review its source history.")
            if history:
                row["source_history"] = history
    character["dialogues"] = updated
    kept = len(skipped)
    detail = f"{len(examples) - kept} lines written · {kept} kept"
    receipt = {"section": "dialogue", "title": "Updated Conversations", "detail": detail}
    if written and all(is_gift_dialogue({"trigger": key}) for key in written):
        first = next(row for row in updated if row["trigger"].strip() in written)
        receipt.update(title="Updated Gift reactions", gift_record=first["id"])
    message = f"Done. {detail}."
    if kept:
        message += " Kept lines already had text; use mode replace to overwrite them."
    return ToolOutcome(document, receipt, message)


TOOLS = ((SPEC, write_dialogue),)
