"""Gift dialogue stays in its original project fields, even when edited together."""

from __future__ import annotations

from collections.abc import Mapping


def is_gift_dialogue(record):
    """Include imported item, tag, taste and birthday keys, not unrelated dialogue."""
    key = record.get("trigger") if isinstance(record, Mapping) else None
    if not isinstance(key, str):
        return False
    key = key.strip()
    return key in ("AcceptGift", "AcceptBirthdayGift") or key.startswith(("AcceptGift_", "AcceptBirthdayGift_"))


def reaction_lines(value):
    """A legacy taste string is one reply, including all of its dialogue boxes."""
    return value if isinstance(value, list) else [value]


def dialogue_lines(record):
    # Non-gift rows can contain arbitrary project extension metadata.
    alternatives = record.get("alternatives") if is_gift_dialogue(record) else None
    return [record.get("text"), *(alternatives if isinstance(alternatives, list) else [])]


def birthday_patches(npc_id, replies):
    """Cycle birthday replies by year, with reply one in the base dialogue asset.

    The native || rotation advances by *week*. Birthdays are 16 weeks apart,
    so using that directly could leave the same reply selected every year.
    The only tokens in these conditions are generated here, never user text.
    """
    patches = {}
    for trigger, lines in replies.items():
        for index, line in enumerate(lines[1:], 1):
            condition = f"Query: ({{{{Year}}}} - 1) % {len(lines)} = {index}"
            patches.setdefault(condition, {})[trigger] = line
    return [
        {"Action": "EditData", "Target": f"Characters/Dialogue/{npc_id}",
         "When": {condition: True}, "Entries": entries}
        for condition, entries in patches.items()
    ]
