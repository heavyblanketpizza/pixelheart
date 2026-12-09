"""Every heart brings you closer: one heart event at a time, never marked ready by the model."""
from __future__ import annotations

import re

from meetcute_core.game_clock import game_minutes, game_time
from meetcute_core.story import EMOTES, event_issues, new_beat, new_event, normalize_event, structure_issues
from meetcute_core.story_planning import StoryPlanningError, remove_event

from ..providers import ToolSpec
from . import ToolError, ToolOutcome
from .routine import known_places


MAX_BEATS = 60
MAX_LINES = MAX_BEATS

FEELING_CODES = {"happy": "$h", "sad": "$s", "love": "$l", "angry": "$a", "unique": "$u", "neutral": ""}
_TRAILING_FEELING = re.compile(r"\s*\$[hslau]\s*\Z")
EMOTE_NAMES = {
    "empty": 4,
    "question": 8,
    "angry": 12,
    "exclamation": 16,
    "heart": 20,
    "sleep": 24,
    "sad": 28,
    "happy": 32,
    "x": 36,
    "pause": 40,
    "game": 52,
    "music": 56,
    "blush": 60,
}
BEAT_KINDS = ("dialogue", "choice", "emote", "pause", "friendship")
SEASONS = ("any", "spring", "summer", "fall", "winter")
WEATHERS = ("any", "sunny", "rainy")
RELATIONSHIPS = ("any", "unmarried", "dating", "married")


def _nullable_enum(choices, description):
    return {"anyOf": [{"type": "string", "enum": list(choices)}, {"type": "null"}], "description": description}


_CHOICE_OPTION_SCHEMA = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "description": "Plain player reply button text (no quotes, /, #, or $)."},
        "response": {"type": "string", "description": "What the NPC says in reply to this option."},
        "feeling": _nullable_enum(tuple(FEELING_CODES), "NPC portrait expression during the reply."),
        "friendship": {"type": ["integer", "null"], "description": "Friendship point change (-1000 to 1000, e.g. 50 or -25; null for 0)."},
    },
    "required": ["label", "response", "feeling", "friendship"],
    "additionalProperties": False,
}

_BEAT_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": _nullable_enum(BEAT_KINDS, "Beat type: dialogue (default when null), choice (must be last), emote, pause, or friendship."),
        "speaker": _nullable_enum(("npc", "farmer"), "Who speaks or emotes (npc or farmer; ignored for pause, must be npc for friendship/choice)."),
        "text": {"type": ["string", "null"], "description": "Spoken dialogue line (for dialogue) or plain question prompt (for choice)."},
        "feeling": _nullable_enum(tuple(FEELING_CODES), "NPC portrait expression for dialogue; ignored for farmer."),
        "emote": _nullable_enum(tuple(EMOTE_NAMES), "Emote bubble for emote beats: heart, happy, exclamation, question, angry, sad, blush, music, pause, sleep, x, game, or empty."),
        "duration": {"type": ["integer", "null"], "description": "Milliseconds for pause beats (1 to 60000, e.g. 600)."},
        "amount": {"type": ["integer", "null"], "description": "Friendship point delta for friendship beats (-1000 to 1000, 250 = 1 heart)."},
        "choices": {
            "anyOf": [{"type": "array", "items": _CHOICE_OPTION_SCHEMA}, {"type": "null"}],
            "description": "Exactly 2 player choices for a choice beat (must be the final beat of the scene).",
        },
    },
    "required": ["kind", "speaker", "text", "feeling", "emote", "duration", "amount", "choices"],
    "additionalProperties": False,
}

SPEC = ToolSpec(
    "write_heart_event",
    "Write, rewrite or remove the heart event at one friendship level (2, 4, 6, 8, 10 or 14 hearts; 14 only when they "
    "can be romanced). Give it a name, a place, premise, conflict, outcome, and rich scene beats (dialogue, emotes, "
    "pauses, friendship changes, and a closing 2-option player choice), plus optional relationship, music, season, "
    "weather and time window. Set remove to true to delete the event at that heart level. The creator stages positions "
    "and marks the event ready in the app.",
    {
        "type": "object",
        "properties": {
            "hearts": {"type": "integer", "description": "Friendship level, 0 to 14."},
            "name": {"type": ["string", "null"], "description": "A short title, up to 100 characters (required unless remove is true)."},
            "location": {"type": ["string", "null"], "description": "A place id from list_places (required unless remove is true)."},
            "premise": {"type": ["string", "null"], "description": "What the scene is about (required unless remove is true)."},
            "conflict": {"type": ["string", "null"], "description": "What complicates it (required unless remove is true)."},
            "outcome": {"type": ["string", "null"], "description": "What changes by the end; may be empty or null."},
            "script": {
                "type": "array",
                "description": f"Up to {MAX_BEATS} scene beats in order. Empty keeps existing beats or outlines the event.",
                "items": _BEAT_SCHEMA,
            },
            "relationship": _nullable_enum(RELATIONSHIPS, "Relationship prerequisite: any, unmarried, dating or married. Null picks a safe default."),
            "music": {"type": ["string", "null"], "description": "Optional Stardew music cue ID, 'none', or 'continue'; null keeps current."},
            "season": _nullable_enum(SEASONS, "Optional season prerequisite; null keeps current."),
            "weather": _nullable_enum(WEATHERS, "Optional weather prerequisite (any, sunny, rainy); null keeps current."),
            "time_start": {"type": ["integer", "null"], "description": "Earliest trigger time (600 to 2600 in 10-minute steps, e.g. 900); null keeps current."},
            "time_end": {"type": ["integer", "null"], "description": "Latest trigger time (600 to 2600 in 10-minute steps, e.g. 2200); null keeps current."},
            "remove": {"type": ["boolean", "null"], "description": "Set true to delete the existing heart event at this heart level."},
        },
        "required": ["hearts", "name", "location", "premise", "conflict", "outcome", "script",
                     "relationship", "music", "season", "weather", "time_start", "time_end", "remove"],
        "additionalProperties": False,
    },
)


def _text(input, field, *, required=True, limit=8000):
    value = input.get(field)
    if value is None and not required:
        return ""
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ToolError(f"Give {field} as text" + ("" if required else " (it may be empty)") + f" of at most {limit} characters.")
    return value.strip()


def _curly(text):
    """Scene dialogue needs curly quotation marks; models type straight ones."""
    result, opening = [], True
    for char in text:
        if char == '"':
            result.append("\u201c" if opening else "\u201d")
            opening = not opening
        else:
            result.append(char)
    return "".join(result)


def _format_line(text: str, speaker: str, feeling: str | None) -> str:
    cleaned = _curly(text.strip())
    if speaker == "farmer":
        return _TRAILING_FEELING.sub("", cleaned).strip()
    if feeling is None:
        return cleaned
    if feeling not in FEELING_CODES:
        raise ToolError("Choose a feeling from " + ", ".join(FEELING_CODES) + ".")
    code = FEELING_CODES[feeling]
    stripped = _TRAILING_FEELING.sub("", cleaned).rstrip()
    return stripped + code


def _parse_time(value, field: str) -> int:
    if type(value) is int:
        minutes = game_minutes(str(value))
    elif isinstance(value, str):
        minutes = game_minutes(value)
    else:
        minutes = None
    if minutes is None:
        raise ToolError(f"Give {field} as a ten-minute game time from 600 to 2600 (such as 900 or 1800).")
    return int(game_time(minutes))


def _beats(script):
    if script is None:
        return []
    if not isinstance(script, list) or len(script) > MAX_BEATS:
        raise ToolError(f"The script holds up to {MAX_BEATS} beats.")
    beats = []
    for index, line in enumerate(script, start=1):
        if not isinstance(line, dict):
            raise ToolError(f"Beat {index}: each beat must be an object.")
        kind = line.get("kind") or "dialogue"
        if kind not in BEAT_KINDS:
            raise ToolError(f"Beat {index}: choose kind from " + ", ".join(BEAT_KINDS) + ".")
        if kind == "dialogue":
            speaker = line.get("speaker")
            if speaker not in ("npc", "farmer"):
                raise ToolError(f"Line {index}: choose speaker npc or farmer.")
            text = line.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > 8000:
                raise ToolError(f"Line {index}: write some text.")
            feeling = line.get("feeling")
            if feeling is not None and feeling not in FEELING_CODES:
                raise ToolError(f"Line {index}: choose a feeling from " + ", ".join(FEELING_CODES) + ".")
            beat = new_beat("dialogue")
            beat.update(actor="$npc" if speaker == "npc" else "farmer",
                        text=_format_line(text, speaker, feeling))
            beats.append(beat)
        elif kind == "emote":
            speaker = line.get("speaker") or "npc"
            if speaker not in ("npc", "farmer"):
                raise ToolError(f"Beat {index}: choose speaker npc or farmer for emote.")
            raw_emote = line.get("emote")
            if isinstance(raw_emote, str) and raw_emote.lower() in EMOTE_NAMES:
                emote_id = EMOTE_NAMES[raw_emote.lower()]
            elif type(raw_emote) is int and raw_emote in EMOTES:
                emote_id = raw_emote
            else:
                raise ToolError(f"Beat {index}: choose emote from " + ", ".join(EMOTE_NAMES) + ".")
            beat = new_beat("emote")
            beat.update(actor="$npc" if speaker == "npc" else "farmer", emote=emote_id)
            beats.append(beat)
        elif kind == "pause":
            duration = line.get("duration")
            duration = 500 if duration is None else duration
            if type(duration) is not int or not 1 <= duration <= 60000:
                raise ToolError(f"Beat {index}: pause duration must be a whole number of milliseconds from 1 to 60000.")
            beat = new_beat("pause")
            beat.update(duration=duration)
            beats.append(beat)
        elif kind == "friendship":
            amount = line.get("amount")
            if type(amount) is not int or not -1000 <= amount <= 1000:
                raise ToolError(f"Beat {index}: friendship amount must be a whole number from -1000 to 1000.")
            beat = new_beat("friendship")
            beat.update(actor="$npc", amount=amount)
            beats.append(beat)
        elif kind == "choice":
            if index != len(script):
                raise ToolError(f"Beat {index}: place the choice beat last in the script.")
            question = line.get("text")
            if not isinstance(question, str) or not question.strip() or len(question) > 8000:
                raise ToolError(f"Beat {index}: write a plain question in text for the choice.")
            raw_options = line.get("choices")
            if not isinstance(raw_options, list) or len(raw_options) != 2:
                raise ToolError(f"Beat {index}: a choice beat needs exactly 2 options in choices.")
            beat = new_beat("choice")
            beat.update(actor="$npc", text=question.strip())
            built_options = []
            for opt_idx, opt in enumerate(raw_options, start=1):
                if not isinstance(opt, dict):
                    raise ToolError(f"Beat {index}, choice {opt_idx}: must be an object.")
                opt_label = opt.get("label")
                if not isinstance(opt_label, str) or not opt_label.strip() or len(opt_label) > 200:
                    raise ToolError(f"Beat {index}, choice {opt_idx}: write a plain label up to 200 characters.")
                opt_response = opt.get("response") if opt.get("response") is not None else opt.get("text")
                if not isinstance(opt_response, str) or not opt_response.strip() or len(opt_response) > 8000:
                    raise ToolError(f"Beat {index}, choice {opt_idx}: write the NPC's response.")
                opt_feeling = opt.get("feeling")
                if opt_feeling is not None and opt_feeling not in FEELING_CODES:
                    raise ToolError(f"Beat {index}, choice {opt_idx}: choose feeling from " + ", ".join(FEELING_CODES) + ".")
                opt_delta = opt.get("friendship")
                opt_delta = 0 if opt_delta is None else opt_delta
                if type(opt_delta) is not int or not -1000 <= opt_delta <= 1000:
                    raise ToolError(f"Beat {index}, choice {opt_idx}: friendship must be a whole number from -1000 to 1000.")
                template_opt = beat["choices"][opt_idx - 1]
                built_options.append({
                    "id": template_opt["id"],
                    "label": opt_label.strip(),
                    "text": _format_line(opt_response, "npc", opt_feeling),
                    "friendship": opt_delta,
                })
            beat["choices"] = built_options
            beats.append(beat)
    return beats


def _owned_by_tool(field, wrote_beats):
    """Readiness issues about what the model just wrote; the creator's drafts are notes."""
    owned = ("hearts", "name", "location", "story.relationship", "story.music",
             "story.season", "story.weather", "story.time_start", "story.time_end")
    return field in owned or (wrote_beats and field.startswith("story.beats."))


def write_heart_event(document, input, context):
    hearts = input.get("hearts")
    if type(hearts) is not int or not 0 <= hearts <= 14:
        raise ToolError("Give hearts as a whole number from 0 to 14.")
    character = document["character"]
    events = character.setdefault("events", [])
    index = next((i for i, row in enumerate(events) if isinstance(row, dict) and row.get("hearts") == hearts), None)

    if input.get("remove") is True:
        if index is None:
            raise ToolError(f"There is no {hearts}-heart event to remove.")
        target = events[index]
        removed_name = target.get("name") or "Untitled event"
        try:
            document["character"] = remove_event(character, target.get("id", ""))
        except StoryPlanningError as exc:
            raise ToolError("; ".join(issue["message"] for issue in exc.issues)) from None
        detail = f"Removed {hearts}-heart event · {removed_name}"
        receipt = {"section": "story", "title": "Updated Heart events", "detail": detail}
        return ToolOutcome(document, receipt, f"Done. {detail}.")

    name = _text(input, "name", limit=100)
    premise, conflict = _text(input, "premise"), _text(input, "conflict")
    outcome = _text(input, "outcome", required=False)
    location = input.get("location")
    if location not in known_places(document):
        raise ToolError(f"Unknown place '{location}'. Use list_places to see the places you can choose.")
    beats = _beats(input.get("script"))

    event = normalize_event(events[index]) if index is not None else new_event(character)
    was_ready = event["story"].get("stage") == "ready"
    event.update(name=name, location=location, hearts=hearts)
    event["story"].update(premise=premise, conflict=conflict, outcome=outcome)

    romanceable = character.get("romanceable", True)
    relationship = input.get("relationship")
    if relationship is not None:
        if relationship not in RELATIONSHIPS:
            raise ToolError("Choose relationship from " + ", ".join(RELATIONSHIPS) + ".")
        event["story"]["relationship"] = relationship
    elif romanceable is False:
        if event["story"].get("relationship") in ("dating", "married") or index is None:
            event["story"]["relationship"] = "any"
    elif index is None:
        if hearts >= 14:
            event["story"]["relationship"] = "married"
        elif hearts >= 10:
            event["story"]["relationship"] = "dating"

    if input.get("music") is not None:
        music = str(input["music"]).strip()
        if not music:
            raise ToolError("Give music as a Stardew music cue ID, 'none', or 'continue'.")
        event["story"]["music"] = music
    if input.get("season") is not None:
        if input["season"] not in SEASONS:
            raise ToolError("Choose season from " + ", ".join(SEASONS) + ".")
        event["story"]["season"] = input["season"]
    if input.get("weather") is not None:
        if input["weather"] not in WEATHERS:
            raise ToolError("Choose weather from " + ", ".join(WEATHERS) + ".")
        event["story"]["weather"] = input["weather"]
    if input.get("time_start") is not None:
        event["story"]["time_start"] = _parse_time(input["time_start"], "time_start")
    if input.get("time_end") is not None:
        event["story"]["time_end"] = _parse_time(input["time_end"], "time_end")

    if beats:
        event["story"]["beats"] = beats
        stage = "scene"
    elif was_ready or event["story"].get("stage") == "scene":
        stage = "scene"
    else:
        stage = "outline"
    event["story"]["stage"] = stage

    errors = [issue["message"] for issue in structure_issues(event, "events")]
    warnings = []
    if not errors:
        for issue in event_issues(event, character):
            if issue["level"] == "error" and _owned_by_tool(issue["field"], bool(beats)):
                errors.append(issue["message"])
            elif stage == "scene":
                warnings.append(issue["message"])
    if errors:
        raise ToolError("; ".join(errors))
    if index is not None:
        events[index] = event
    else:
        events.append(event)

    stored_beats = event["story"]["beats"]
    beat_count = len(stored_beats)
    has_rich_beats = any(isinstance(b, dict) and b.get("kind", "dialogue") != "dialogue" for b in stored_beats)
    unit = ("beat" if beat_count == 1 else "beats") if has_rich_beats else ("lines" if beat_count != 1 else "line")
    detail = f"{hearts}-heart event · {name} · {beat_count} {unit}"
    if was_ready:
        detail += " · staged positions need another look"
    message = f"Done. {detail}."
    if warnings:
        message += " Notes for the creator before marking it ready: " + " ".join(warnings)
    receipt = {"section": "story", "title": "Updated Heart events", "detail": detail,
               "hearts": hearts, "event_id": event["id"]}
    return ToolOutcome(document, receipt, message)


TOOLS = ((SPEC, write_heart_event),)
