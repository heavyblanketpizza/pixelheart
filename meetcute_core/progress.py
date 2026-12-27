"""What a character still needs before they feel alive in the valley."""
from __future__ import annotations

from .playtesting import _current_record

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
STEP_KEYS = ("identity", "dialogue", "schedule", "gifts", "story", "letters", "artwork", "home", "export")


def _plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def _step(key, title, done, status, next_action, optional=False):
    return {"key": key, "title": title, "done": bool(done), "status": status,
            "next_action": next_action, "optional": optional}


def project_progress(document, *, artwork_valid=None):
    """Nine steps in sidebar order (``letters`` and ``home`` are optional). ``artwork_valid`` is False when checks found sheet errors."""
    document = document if isinstance(document, dict) else {}
    character = document.get("character", {}) if isinstance(document.get("character"), dict) else {}
    steps = []

    name = str(character.get("name", "")).strip()
    named = bool(name) and name != "New character"
    steps.append(_step("identity", "About them", named, f"Meet {name}" if named else "Give them a name",
                       "Give them a name and a birthday"))

    lines = {str(row.get("trigger", "")): str(row.get("text", "")).strip()
             for row in character.get("dialogues", []) if isinstance(row, dict)}
    needed = ("Introduction", *WEEKDAYS)
    written = sum(1 for key in needed if lines.get(key))
    dialogue_status = f"{written} of {len(needed)} everyday lines"
    raw_movies = character.get("movies")
    if isinstance(raw_movies, dict):
        from .movies_festivals import parse_movie_tastes
        tastes = parse_movie_tastes(raw_movies)
        if tastes.reactions:
            dialogue_status = f"{written} of {len(needed)} everyday · {_plural(len(tastes.reactions), 'movie')}"
        elif not tastes.is_empty:
            dialogue_status = f"{written} of {len(needed)} everyday · movies set"
    steps.append(_step("dialogue", "Conversations", written == len(needed), dialogue_status,
                       "Write how they say hello, and a line for each day of the week"))

    raw_routine = character.get("routine")
    from .routine import is_v2_routine, parse_routine
    if is_v2_routine(raw_routine):
        pack = parse_routine(raw_routine)
        enabled_rules = [r for r in pack.rules if r.enabled]
        total_stops = sum(len(r.stops) for r in enabled_rules)
        attending = sum(1 for entry in pack.festivals.values() if entry.attends)
        if attending:
            status = f"{_plural(len(enabled_rules), 'schedule')} · {_plural(attending, 'festival')}"
        else:
            status = f"{_plural(total_stops, 'stop')} across {_plural(len(enabled_rules), 'schedule')}"
        steps.append(_step("schedule", "Daily routine", total_stops >= 2, status,
                           "Plan where they go each day and at festivals"))
    else:
        stops = [row for row in character.get("schedule", []) if isinstance(row, dict)]
        steps.append(_step("schedule", "Daily routine", len(stops) >= 2, f"{_plural(len(stops), 'stop')} so far",
                           "Plan where they go during the day"))

    gifts = character.get("gifts", {}) if isinstance(character.get("gifts"), dict) else {}
    loved = len(gifts.get("love", []) or [])
    raw_custom_items = character.get("custom_items")
    custom_item_count = len(raw_custom_items) if isinstance(raw_custom_items, list) else 0
    if loved and custom_item_count:
        gifts_status = f"{_plural(loved, 'loved gift')} · {_plural(custom_item_count, 'signature item')}"
    elif loved:
        gifts_status = _plural(loved, "loved gift")
    elif custom_item_count:
        gifts_status = _plural(custom_item_count, "signature item")
    else:
        gifts_status = "No favorites yet"
    steps.append(_step("gifts", "Gifts", loved >= 1, gifts_status,
                       "Choose the gifts they love"))

    events = [row for row in character.get("events", []) if isinstance(row, dict)]
    ready = sum(
        1 for row in events
        if (
            row.get("status") == "ready"
            if row.get("schema_version") == 2
            else isinstance(row.get("story"), dict) and row["story"].get("stage") == "ready"
        )
    )
    steps.append(_step("story", "Heart events", ready >= 1, f"{_plural(len(events) - ready, 'draft')}, {ready} ready",
                       "Finish a heart event and mark it ready"))

    from .mail_quests import parse_mail_letters, parse_story_quests
    enabled_letters = [letter for letter in parse_mail_letters(character.get("mail")) if letter.enabled]
    enabled_quests = [quest for quest in parse_story_quests(character.get("quests")) if quest.enabled]
    if enabled_letters and enabled_quests:
        letters_status = f"{_plural(len(enabled_letters), 'letter')} · {_plural(len(enabled_quests), 'quest')}"
    elif enabled_letters:
        letters_status = _plural(len(enabled_letters), "letter")
    elif enabled_quests:
        letters_status = _plural(len(enabled_quests), "quest")
    else:
        letters_status = "Optional · not started"
    steps.append(_step("letters", "Letters & quests", bool(enabled_letters or enabled_quests), letters_status,
                       "Write mailbox letters and story quests", optional=True))

    artwork = document.get("artwork", {}) if isinstance(document.get("artwork"), dict) else {}
    portrait, sprite = bool(artwork.get("portrait")), bool(artwork.get("sprite"))
    if artwork_valid is False and (portrait or sprite):
        status = "Artwork needs a fix"
    elif portrait and sprite:
        status = "Portrait and sprite added"
    elif portrait or sprite:
        status = "Portrait added, sprite missing" if portrait else "Sprite added, portrait missing"
    else:
        status = "No artwork yet"
    steps.append(_step("artwork", "Portraits & sprites", portrait and sprite and artwork_valid is not False, status,
                       "Add their portrait and walking sprite"))

    world = document.get("world", {}) if isinstance(document.get("world"), dict) else {}
    homes = [row for row in world.get("locations", []) if isinstance(row, dict) and "interior" in row]
    steps.append(_step("home", "Home", bool(homes), "Decorated" if homes else "Optional · not started",
                       "Decorate their home", optional=True))

    installed = bool(_current_record(document, "last_install"))
    exported = bool(_current_record(document, "last_export"))
    status = "In your game" if installed else "Exported, not installed yet" if exported else "Not in your game yet"
    steps.append(_step("export", "Play in Stardew", installed, status, "Put them in your game and say hello"))
    return steps


def completed_steps(steps):
    return sum(1 for step in steps if step["done"])


def next_step(steps):
    return next((step for step in steps if not step["done"] and not step["optional"]), None)
