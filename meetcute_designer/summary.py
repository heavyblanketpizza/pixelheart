"""A compact plain-text picture of a character for the designer's context block."""
from __future__ import annotations

from meetcute_core.birthdays import SEASONS as BIRTHDAY_SEASONS, birthdays_on, festivals_on
from meetcute_core.life import COLLECTIONS, MOMENTS, new_conditions, normalize_life

from .catalog import item_names


MAX_DIALOGUE_LINES = 80
MIN_DIALOGUE_LINES = 8
MAX_STOPS = 40
MAX_EVENTS = 30
MAX_RULES = 30
RULE_CAPTIONS = {"dialogues": "conditional line", "routines": "routine", "spouse_dialogue": "married life"}
DETAIL_SECTIONS = ("full", "identity", "dialogue", "gifts", "routine", "events", "life")


def _cut(text, limit):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit] + "…"


def _plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def _rows(value):
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def condition_captions(conditions, events=()) -> list[str]:
    """A daily-life rule's conditions in plain words, in the core's order; empty when it always applies."""
    conditions = {**new_conditions(), **(conditions if isinstance(conditions, dict) else {})}
    parts = []
    for key in ("season", "weather", "weekday"):
        if conditions[key] != "any":
            parts.append(str(conditions[key]))
    if conditions["min_hearts"]:
        parts.append(f"{conditions['min_hearts']}+ hearts")
    if conditions["relationship"] != "any":
        parts.append(str(conditions["relationship"]))
    if conditions["after_event_id"]:
        event = next((row for row in events if isinstance(row, dict) and row.get("id") == conditions["after_event_id"]), None)
        parts.append(f"after {event.get('name') or 'an untitled event'} ({event.get('hearts', '?')} hearts)" if event else "after a missing event")
    if conditions["min_house_upgrade"]:
        parts.append(f"house upgrade {conditions['min_house_upgrade']}+")
    return parts


def _rule_line(kind, row, events):
    parts = []
    if kind == "spouse_dialogue":
        parts.append(MOMENTS.get(row.get("moment"), "Morning at home").lower())
    parts.extend(part for part in condition_captions(row.get("conditions"), events) if not (kind == "spouse_dialogue" and part == "married"))
    tail = _plural(len(_rows(row.get("stops"))), "stop") if kind == "routines" else _cut(row.get("text", ""), 80)
    return (f"  {RULE_CAPTIONS[kind]} · {row.get('name') or 'Untitled'} · {'in mod' if row.get('enabled') else 'draft'}"
            f" · {', '.join(parts) or 'always'} · {tail}")


def summarize(document: dict, *, limit: int = 10000) -> str:
    document = document if isinstance(document, dict) else {}
    character = document.get("character") if isinstance(document.get("character"), dict) else {}
    get = character.get
    lines = [
        f"Name: {get('name', '')} (internal {get('internal_name', '')}) · {get('pronouns', '')} · {get('gender', '')}",
        f"Tagline: {get('tagline', '')}",
        f"Occupation: {get('occupation', '')}",
        f"Birthday: {str(get('season', 'spring')).title()} {get('day', 1)}",
        f"Personality: manners {get('manners', 'neutral')} · social anxiety {get('social_anxiety', 'neutral')}"
        f" · optimism {get('optimism', 'neutral')} · romance {'open' if get('romanceable', True) else 'not open'}",
        f"Home: {get('home_map', '')} ({get('home_x', '')}, {get('home_y', '')})",
        f"Bio: {_cut(get('bio', ''), 400)}",
        "Storyline brief:",
    ]
    storyline = get("storyline") if isinstance(get("storyline"), dict) else {}
    brief = storyline.get("brief") if isinstance(storyline.get("brief"), dict) else {}
    brief_lines = [f"  {field}: {_cut(brief[field], 400)}" for field in ("desire", "question", "boundaries", "motif")
                   if str(brief.get(field, "")).strip()]
    lines.extend(brief_lines or ["  (empty)"])

    dialogues = _rows(get("dialogues"))
    head = lines
    dialogue_lines = [f"  {row.get('trigger', '')}: {_cut(row.get('text', ''), 80)}" for row in dialogues]
    lines = []

    names = item_names(document)
    gifts = get("gifts") if isinstance(get("gifts"), dict) else {}
    tastes = []
    for taste in ("love", "like", "dislike", "hate"):
        ids = [item for item in gifts.get(taste, []) if isinstance(item, str)] if isinstance(gifts.get(taste), list) else []
        tastes.append(f"{taste}: {', '.join(names.get(item, item) for item in ids) if ids else 'none'}")
    neutral_ids = [item for item in gifts.get("neutral", []) if isinstance(item, str)] if isinstance(gifts.get("neutral"), list) else []
    if neutral_ids:
        tastes.append(f"neutral: {', '.join(names.get(item, item) for item in neutral_ids)}")
    reactions = gifts.get("reactions") if isinstance(gifts.get("reactions"), dict) else {}
    custom_reactions = [taste for taste in ("love", "like", "dislike", "hate", "neutral") if str(reactions.get(taste, "")).strip()]
    if custom_reactions:
        tastes.append(f"custom reactions: {', '.join(custom_reactions)}")
    lines.append("Gifts: " + " · ".join(tastes))

    stops = _rows(get("schedule"))
    lines.append(f"Daily routine ({_plural(len(stops), 'stop')}):")
    lines.extend(f"  {row.get('time', '')} {row.get('location', '')} {_cut(row.get('activity', ''), 80)}".rstrip()
                 for row in stops[:MAX_STOPS])
    if len(stops) > MAX_STOPS:
        lines.append(f"  …and {len(stops) - MAX_STOPS} more stops")

    events = _rows(get("events"))
    lines.append(f"Heart events ({len(events)}):")
    if len(events) > MAX_EVENTS:
        lines.append(f"  (first {MAX_EVENTS} shown)")
    for event in events[:MAX_EVENTS]:
        story = event.get("story") if isinstance(event.get("story"), dict) else {}
        lines.append(f"  {event.get('hearts', '')} hearts · {event.get('name', '')} · {story.get('stage', 'idea')}"
                     f" · {event.get('location', '')} · {_cut(story.get('premise', ''), 120)}")

    life = normalize_life(get("life") if isinstance(get("life"), dict) else {})
    rules = [(kind, row) for kind in COLLECTIONS for row in _rows(life.get(kind))]
    lines.append(f"Daily life ({_plural(len(rules), 'rule')}):")
    lines.extend(_rule_line(kind, row, events) for kind, row in rules[:MAX_RULES])
    if len(rules) > MAX_RULES:
        lines.append(f"  …and {len(rules) - MAX_RULES} more rules")

    world = document.get("world") if isinstance(document.get("world"), dict) else {}
    world_locations = _rows(world.get("locations"))
    places = [row for row in world_locations if row.get("internal_name") and not row.get("spouse_room")]
    spouse_rooms = [row for row in world_locations if row.get("spouse_room")]
    places_line = f"Places you designed: {len(places)}"
    if spouse_rooms:
        places_line += " · spouse room designed"
    lines.append(places_line)

    artwork = document.get("artwork") if isinstance(document.get("artwork"), dict) else {}
    art_line = f"Artwork: portrait {'yes' if artwork.get('portrait') else 'no'} · sprite {'yes' if artwork.get('sprite') else 'no'}"
    variants = artwork.get("variants") if isinstance(artwork.get("variants"), dict) else {}
    active_variants = [key for key, value in variants.items()
                       if isinstance(value, dict) and (value.get("portrait") or value.get("sprite"))]
    if active_variants:
        art_line += f" · variants: {', '.join(active_variants)}"
    lines.append(art_line)

    tail = lines

    def assemble(shown):
        conversation = [f"Conversations ({_plural(len(dialogues), 'line')}):", *dialogue_lines[:shown]]
        if len(dialogue_lines) > shown:
            conversation.append(f"  …and {len(dialogue_lines) - shown} more lines")
        return "\n".join([*head, *conversation, *tail])

    shown = min(len(dialogue_lines), MAX_DIALOGUE_LINES)
    text = assemble(shown)

    while len(text) > limit and shown > MIN_DIALOGUE_LINES:
        shown = max(MIN_DIALOGUE_LINES, shown // 2)
        text = assemble(shown)
    if len(text) > limit:
        text = text[:max(0, limit - 7)] + "…(more)"
    return text


def _beat_lines(beat: dict) -> list[str]:
    kind = beat.get("kind", "dialogue")
    actor = beat.get("actor", "$npc")
    if kind == "dialogue":
        return [f"    [{actor}] {beat.get('text', '')}"]
    if kind == "choice":
        lines = [f"    [choice · {actor}] {beat.get('text', '')}"]
        for idx, opt in enumerate(beat.get("choices") or [], start=1):
            if isinstance(opt, dict):
                delta = opt.get("friendship", 0)
                delta_str = f" ({delta:+d} pts)" if delta else ""
                lines.append(f"      Option {idx}: {opt.get('label', '')}{delta_str} -> {opt.get('text', '')}")
        return lines
    if kind == "emote":
        return [f"    [emote · {actor}] #{beat.get('emote', '')}"]
    if kind == "pause":
        return [f"    [pause] {beat.get('duration', 500)} ms"]
    if kind == "friendship":
        return [f"    [friendship · {actor}] {beat.get('amount', 0):+d} pts"]
    if kind == "move":
        return [f"    [move · {actor}] dx={beat.get('x', 0)}, dy={beat.get('y', 0)}, facing={beat.get('facing', 2)}"]
    return [f"    [{kind}]"]


def _detail_identity(document: dict, character: dict) -> list[str]:
    get = character.get
    season = str(get("season", "spring")).lower()
    day = get("day", 1)
    birthday_note = ""
    if season in BIRTHDAY_SEASONS and type(day) is int and 1 <= day <= 28:
        taken = birthdays_on(season, day)
        fest = festivals_on(season, day)
        notes = []
        if taken:
            notes.append(f"CONFLICT with {', '.join(taken)}'s birthday")
        if fest:
            notes.append(f"festival: {', '.join(fest)}")
        if notes:
            birthday_note = " (" + "; ".join(notes) + ")"
    lines = [
        f"Name: {get('name', '')} (internal {get('internal_name', '')}) · {get('pronouns', '')} · {get('gender', '')}",
        f"Tagline: {get('tagline', '')}",
        f"Occupation: {get('occupation', '')}",
        f"Birthday: {season.title()} {day}{birthday_note}",
        f"Personality: manners {get('manners', 'neutral')} · social anxiety {get('social_anxiety', 'neutral')}"
        f" · optimism {get('optimism', 'neutral')} · romance {'open' if get('romanceable', True) else 'not open'}",
        f"Home: {get('home_map', '')} ({get('home_x', '')}, {get('home_y', '')})",
        "Bio:",
        f"  {get('bio', '') or '(empty)'}",
        "Storyline brief:",
    ]
    storyline = get("storyline") if isinstance(get("storyline"), dict) else {}
    brief = storyline.get("brief") if isinstance(storyline.get("brief"), dict) else {}
    brief_lines = [f"  {field}: {brief[field]}" for field in ("desire", "question", "boundaries", "motif")
                   if str(brief.get(field, "")).strip()]
    lines.extend(brief_lines or ["  (empty)"])
    engagement = get("engagement_dialogue")
    if engagement:
        lines.append("Engagement dialogue:")
        if isinstance(engagement, list):
            for idx, entry in enumerate(engagement):
                lines.append(f"  [{idx}] {entry}")
        elif isinstance(engagement, dict):
            for key in sorted(engagement):
                lines.append(f"  [{key}] {engagement[key]}")
    world = document.get("world") if isinstance(document.get("world"), dict) else {}
    world_locations = _rows(world.get("locations"))
    places = [row for row in world_locations if row.get("internal_name") and not row.get("spouse_room")]
    spouse_rooms = [row for row in world_locations if row.get("spouse_room")]
    if places:
        lines.append("Places you designed: " + ", ".join(f"{r.get('internal_name')} ({r.get('name') or 'Untitled'})" for r in places))
    else:
        lines.append("Places you designed: none")
    if spouse_rooms:
        lines.append("Spouse room: designed")
    artwork = document.get("artwork") if isinstance(document.get("artwork"), dict) else {}
    lines.append(f"Artwork: portrait {'yes' if artwork.get('portrait') else 'no'} · sprite {'yes' if artwork.get('sprite') else 'no'}")
    variants = artwork.get("variants") if isinstance(artwork.get("variants"), dict) else {}
    for key, value in variants.items():
        if isinstance(value, dict) and (value.get("portrait") or value.get("sprite")):
            lines.append(f"  variant {key}: portrait {'yes' if value.get('portrait') else 'no'} · sprite {'yes' if value.get('sprite') else 'no'}")
    return lines


def _detail_dialogue(character: dict) -> list[str]:
    dialogues = _rows(character.get("dialogues"))
    lines = [f"Conversations ({_plural(len(dialogues), 'line')}):"]
    if not dialogues:
        lines.append("  (none)")
        return lines
    for row in dialogues:
        lines.append(f"  {row.get('trigger', '')}: {row.get('text', '')}")
    return lines


def _detail_gifts(document: dict, character: dict) -> list[str]:
    names = item_names(document)
    gifts = character.get("gifts") if isinstance(character.get("gifts"), dict) else {}
    lines = ["Gifts:"]
    for taste in ("love", "like", "dislike", "hate", "neutral"):
        ids = [item for item in gifts.get(taste, []) if isinstance(item, str)] if isinstance(gifts.get(taste), list) else []
        if ids:
            formatted = ", ".join(f"{item} ({names.get(item, item)})" for item in ids)
        else:
            formatted = "none"
        lines.append(f"  {taste}: {formatted}")
    reactions = gifts.get("reactions") if isinstance(gifts.get("reactions"), dict) else {}
    custom = [(taste, str(reactions.get(taste, ""))) for taste in ("love", "like", "dislike", "hate", "neutral")
              if str(reactions.get(taste, "")).strip()]
    lines.append("Custom gift reactions:")
    if custom:
        for taste, line in custom:
            lines.append(f"  {taste}: {line}")
    else:
        lines.append("  (defaults)")
    return lines


def _detail_routine(character: dict) -> list[str]:
    stops = _rows(character.get("schedule"))
    lines = [f"Daily routine ({_plural(len(stops), 'stop')}):"]
    if not stops:
        lines.append("  (none)")
        return lines
    for row in stops:
        activity = f" · {row.get('activity', '')}" if str(row.get("activity", "")).strip() else ""
        lines.append(f"  {row.get('time', '')} {row.get('location', '')} ({row.get('x', '')}, {row.get('y', '')}) "
                     f"facing {row.get('facing', 'down')}{activity}")
    return lines


def _detail_events(character: dict) -> list[str]:
    events = _rows(character.get("events"))
    lines = [f"Heart events ({len(events)}):"]
    if not events:
        lines.append("  (none)")
        return lines
    for event in events:
        story = event.get("story") if isinstance(event.get("story"), dict) else {}
        meta = [
            f"{event.get('hearts', '')} hearts",
            str(event.get("name", "") or "Untitled"),
            f"stage: {story.get('stage', 'idea')}",
            f"place: {event.get('location', '')}",
            f"relationship: {story.get('relationship', 'any')}",
        ]
        if story.get("season", "any") != "any":
            meta.append(f"season: {story['season']}")
        if story.get("weather", "any") != "any":
            meta.append(f"weather: {story['weather']}")
        meta.append(f"time: {story.get('time_start', 600)}-{story.get('time_end', 2400)}")
        if story.get("music", "none") != "none":
            meta.append(f"music: {story['music']}")
        lines.append("  " + " · ".join(meta))
        if str(story.get("premise", "")).strip():
            lines.append(f"    premise: {story['premise']}")
        if str(story.get("conflict", "")).strip():
            lines.append(f"    conflict: {story['conflict']}")
        if str(story.get("outcome", "")).strip():
            lines.append(f"    outcome: {story['outcome']}")
        beats = _rows(story.get("beats"))
        if beats:
            lines.append(f"    script ({_plural(len(beats), 'beat')}):")
            for beat in beats:
                lines.extend(_beat_lines(beat))
        else:
            lines.append("    script: (empty)")
    return lines


def _detail_life(character: dict) -> list[str]:
    events = _rows(character.get("events"))
    life = normalize_life(character.get("life") if isinstance(character.get("life"), dict) else {})
    rules = [(kind, row) for kind in COLLECTIONS for row in _rows(life.get(kind))]
    lines = [f"Daily life ({_plural(len(rules), 'rule')}):"]
    if not rules:
        lines.append("  (none)")
        return lines
    for kind, row in rules:
        parts = []
        if kind == "spouse_dialogue":
            parts.append(MOMENTS.get(row.get("moment"), "Morning at home").lower())
        parts.extend(part for part in condition_captions(row.get("conditions"), events)
                     if not (kind == "spouse_dialogue" and part == "married"))
        status = "in mod" if row.get("enabled") else "draft"
        cond_text = ", ".join(parts) or "always"
        if kind == "routines":
            stops = _rows(row.get("stops"))
            lines.append(f"  routine · {row.get('name') or 'Untitled'} · {status} · {cond_text} ({_plural(len(stops), 'stop')}):")
            for stop in stops:
                activity = f" · {stop.get('activity', '')}" if str(stop.get("activity", "")).strip() else ""
                lines.append(f"    {stop.get('time', '')} {stop.get('location', '')} ({stop.get('x', '')}, {stop.get('y', '')}){activity}")
        else:
            lines.append(f"  {RULE_CAPTIONS[kind]} · {row.get('name') or 'Untitled'} · {status} · {cond_text}: {row.get('text', '')}")
    return lines


def summarize_detail(document: dict, *, section: str = "full", limit: int = 40000) -> str:
    """Full, un-truncated character details for one section or the whole character."""
    document = document if isinstance(document, dict) else {}
    character = document.get("character") if isinstance(document.get("character"), dict) else {}
    builders = {
        "identity": lambda: _detail_identity(document, character),
        "dialogue": lambda: _detail_dialogue(character),
        "gifts": lambda: _detail_gifts(document, character),
        "routine": lambda: _detail_routine(character),
        "events": lambda: _detail_events(character),
        "life": lambda: _detail_life(character),
    }
    if section == "full":
        blocks = ["\n".join(builders[key]()) for key in ("identity", "dialogue", "gifts", "routine", "events", "life")]
        text = "\n\n".join(blocks)
    elif section in builders:
        text = "\n".join(builders[section]())
    else:
        raise ValueError(f"Unknown section: {section!r}")
    if len(text) > limit:
        text = text[:max(0, limit - 7)] + "…(more)"
    return text
