"""Validate and normalize partial character drafts without a storage dependency."""
import re
import uuid

from .dialogue_templates import MAX_DIALOGUES
from .gift_reactions import is_gift_dialogue, reaction_lines
from .provenance import source_metadata


class DraftValidationError(ValueError):
    def __init__(self, errors):
        self.errors = errors
        super().__init__("Some character fields need attention.")


TEXT_FIELDS = {
    "name": 64, "internal_name": 64, "tagline": 160, "pronouns": 32,
    "occupation": 80, "bio": 12000, "home_map": 80,
}
GENDERS = ("Male", "Female", "Undefined")
ENUM_FIELDS = {
    "gender": set(GENDERS),
    "season": {"spring", "summer", "fall", "winter"},
    "age": {"adult"},
    "manners": {"polite", "neutral", "rude"},
    "social_anxiety": {"shy", "neutral", "outgoing"},
    "optimism": {"positive", "neutral", "negative"},
    "palette": {"peach", "lavender", "sage"},
    "portrait_key": {"mira", "elliott", "juniper"},
}
INT_FIELDS = {"day": (1, 28), "home_x": (0, 1000), "home_y": (0, 1000), "kiss_sprite_index": (0, 8191)}
NESTED_FIELDS = {"dialogues", "schedule", "gifts", "events", "relationships"}
BOOL_FIELDS = {"romanceable", "island_visits", "kiss_sprite_facing_right"}
EDITABLE_FIELDS = (set(TEXT_FIELDS) | set(ENUM_FIELDS) | set(INT_FIELDS) | NESTED_FIELDS | BOOL_FIELDS
                   | {"life", "storyline", "engagement_dialogue"})
READ_ONLY_FIELDS = {"id", "status", "created_at", "updated_at", "portrait_url", "sprite_url", "game_namespace"}
MAX_GIFTS_PER_TASTE = 5000


def infer_legacy_gender(pronouns):
    """Migrate exact legacy pronouns without guessing a new game identity."""
    if not isinstance(pronouns, str):
        return "Undefined"
    return {"he/him": "Male", "she/her": "Female"}.get(pronouns, "Undefined")


def validate_draft(data):
    if not isinstance(data, dict):
        raise DraftValidationError({"body": "Expected a JSON object."})
    errors = {}
    cleaned = {}
    for key in data:
        if key not in EDITABLE_FIELDS | READ_ONLY_FIELDS:
            errors[key] = "This field is not editable."
    for key, limit in TEXT_FIELDS.items():
        if key not in data:
            continue
        value = data[key]
        if not isinstance(value, str):
            errors[key] = "Enter text."
        elif len(value) > limit:
            errors[key] = f"Use {limit} characters or fewer."
        elif "\x00" in value:
            errors[key] = "Null characters are not allowed."
        elif key in {"name", "internal_name", "home_map"} and not value.strip():
            errors[key] = "This field is required."
        elif key == "internal_name" and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", value.strip()):
            errors[key] = "Start with a letter; use only letters, numbers, and underscores."
        elif key == "home_map" and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,79}", value.strip()):
            errors[key] = "Start the map ID with a letter; use letters, numbers, underscores, dots, or hyphens."
        else:
            cleaned[key] = value.strip() if key != "bio" else value
    for key, choices in ENUM_FIELDS.items():
        if key in data:
            value = data[key]
            if not isinstance(value, str) or value not in choices:
                if key == "age":
                    errors[key] = "Choose adult. MEETC#TE creates adult love-interest NPCs only."
                else:
                    errors[key] = "Choose one of: " + ", ".join(sorted(choices)) + "."
            else:
                cleaned[key] = value
    for key, (low, high) in INT_FIELDS.items():
        if key in data:
            value = data[key]
            if type(value) is not int or not low <= value <= high:
                errors[key] = f"Enter a whole number from {low} to {high}."
            else:
                cleaned[key] = value
    for key in BOOL_FIELDS:
        if key in data:
            if type(data[key]) is not bool:
                errors[key] = "Choose true or false."
            else:
                cleaned[key] = data[key]
    for key in NESTED_FIELDS:
        if key in data:
            try:
                cleaned[key] = validate_nested(key, data[key])
            except DraftValidationError as exc:
                errors.update(exc.errors)
    if "life" in data:
        from .life import life_structure_issues, normalize_life
        life_errors = life_structure_issues(data["life"])
        errors.update({issue["field"]: issue["message"] for issue in life_errors})
        if not life_errors:
            cleaned["life"] = normalize_life(data["life"])
    if "storyline" in data:
        from .story_planning import storyline_structure_issues, normalize_storyline
        planning_errors = storyline_structure_issues(data["storyline"])
        errors.update({issue["field"]: issue["message"] for issue in planning_errors})
        if not planning_errors:
            cleaned["storyline"] = normalize_storyline(data["storyline"])
    if "engagement_dialogue" in data:
        raw_eng = data["engagement_dialogue"]
        if isinstance(raw_eng, list):
            if len(raw_eng) > 2 or any(not isinstance(item, str) or len(item) > 2000 or "\x00" in item for item in raw_eng):
                errors["engagement_dialogue"] = "Use up to two engagement dialogue lines of at most 2000 characters."
            else:
                cleaned["engagement_dialogue"] = list(raw_eng)
        elif isinstance(raw_eng, dict):
            if set(raw_eng) - {"0", "1"} or any(not isinstance(item, str) or len(item) > 2000 or "\x00" in item for item in raw_eng.values()):
                errors["engagement_dialogue"] = "Use keys '0' and '1' with engagement dialogue text of at most 2000 characters."
            else:
                cleaned["engagement_dialogue"] = dict(raw_eng)
        else:
            errors["engagement_dialogue"] = "Use up to two engagement dialogue lines."
    if errors:
        raise DraftValidationError(errors)
    return cleaned


def validate_nested(key, value):
    def fail(message, suffix=""):
        raise DraftValidationError({key + suffix: message})

    if key == "gifts":
        categories = ("love", "like", "dislike", "hate")
        all_tastes = (*categories, "neutral")
        allowed = set(all_tastes) | {"reactions"}
        if not isinstance(value, dict) or set(value) - allowed:
            fail("Use love, like, dislike, hate, neutral, and reactions gift fields.")
        result = {}
        for category in all_tastes:
            if category == "neutral" and category not in value:
                continue
            items = value.get(category, [])
            if not isinstance(items, list) or len(items) > MAX_GIFTS_PER_TASTE:
                fail(f"Use a list with up to {MAX_GIFTS_PER_TASTE} gifts.", "." + category)
            if any(not isinstance(item, str) or not item.strip() or len(item) > 120 or "\x00" in item for item in items):
                fail("Each gift must be nonempty text of at most 120 characters.", "." + category)
            result[category] = list(dict.fromkeys(item.strip() for item in items))
        if "reactions" in value:
            reactions = value["reactions"]
            if not isinstance(reactions, dict) or set(reactions) - set(all_tastes):
                fail("Gift reactions must map love, like, dislike, hate, or neutral to text.", ".reactions")
            cleaned_reactions = {}
            for taste, value_or_list in reactions.items():
                lines = reaction_lines(value_or_list)
                if not lines or any(not isinstance(line, str) or len(line) > 2000 or "\x00" in line for line in lines):
                    fail("Each gift reply must be text of at most 2000 characters.", f".reactions.{taste}")
                cleaned_reactions[taste] = list(lines) if isinstance(value_or_list, list) else value_or_list
            result["reactions"] = cleaned_reactions
        return result

    limits = {"dialogues": MAX_DIALOGUES, "schedule": 100, "events": 100, "relationships": 100}
    if not isinstance(value, list) or len(value) > limits[key]:
        fail(f"Use a list with up to {limits[key]} entries.")
    if key in {"events", "relationships"}:


        from .story import normalize_event, normalize_relationship, structure_issues
        normalize = normalize_event if key == "events" else normalize_relationship
        results = []
        seen = set()
        for index, entry in enumerate(value):
            issues = structure_issues(entry, key)
            if issues:
                raise DraftValidationError({f"{key}.{index}" + ("." + issue["field"] if issue["field"] else ""): issue["message"] for issue in issues})
            result = normalize(entry)
            if result["id"] in seen:
                fail("Each entry needs a unique text ID of at most 100 characters.", f".{index}.id")
            seen.add(result["id"])
            results.append(result)
        return results
    schemas = {
        "dialogues": {"trigger": ("text", 120, "Introduction"), "text": ("text", 8000, "")},
        "schedule": {"time": ("time", 0, "600"), "location": ("text", 80, "Town"), "x": ("int", 1000, 32), "y": ("int", 1000, 62), "facing": ("facing", 0, "down"), "activity": ("text", 300, "")},
        "events": {"name": ("text", 100, "New event"), "hearts": ("int", 14, 2), "location": ("text", 80, "Town"), "description": ("text", 8000, "")},
        "relationships": {"name": ("text", 80, ""), "relation": ("text", 80, "Friend"), "description": ("text", 2000, "")},
    }
    schema = schemas[key]
    results = []
    seen_ids = set()
    for index, entry in enumerate(value):
        suffix = f".{index}"
        metadata_fields = {"source", "source_history"} if key == "dialogues" else set()
        if key == "dialogues" and is_gift_dialogue(entry):
            metadata_fields.add("alternatives")
        if not isinstance(entry, dict) or set(entry) - (set(schema) | {"id"} | metadata_fields):
            fail("Each entry must be an object with the expected fields.", suffix)
        entry_id = entry.get("id", str(uuid.uuid4()))
        if not isinstance(entry_id, str) or len(entry_id) > 100 or not entry_id or entry_id in seen_ids:
            fail("Each entry needs a unique text ID of at most 100 characters.", suffix + ".id")
        seen_ids.add(entry_id)
        result = {"id": entry_id}
        if key == "dialogues":
            if "alternatives" in entry:
                lines = entry["alternatives"]
                if not isinstance(lines, list) or any(
                    not isinstance(line, str) or len(line) > 8000 or "\x00" in line for line in lines
                ):
                    fail("Use gift replies of at most 8000 characters each.", suffix + ".alternatives")
                result["alternatives"] = list(lines)
            try:
                result.update(source_metadata(entry))
            except ValueError as exc:
                fail(str(exc), suffix + ".source")
        for field, (kind, maximum, default) in schema.items():
            item = entry.get(field, default)
            if kind == "text":
                if not isinstance(item, str) or len(item) > maximum or "\x00" in item:
                    fail(f"Enter text of at most {maximum} characters.", suffix + "." + field)
            elif kind == "int":
                if type(item) is not int or not 0 <= item <= maximum:
                    fail(f"Enter a whole number from 0 to {maximum}.", suffix + "." + field)
            elif kind == "time":
                if type(item) is int:
                    item = str(item)
                if not isinstance(item, str) or not re.fullmatch(r"(?:[0-2]?\d:[0-5]\d|[0-2]?\d[0-5]\d)", item):
                    fail("Enter a time such as 06:00 or 600.", suffix + "." + field)
            elif kind == "facing":
                if type(item) is int:
                    item = str(item)
                if not isinstance(item, str) or item not in {"up", "right", "down", "left", "0", "1", "2", "3"}:
                    fail("Choose up, right, down, or left.", suffix + "." + field)
            result[field] = item
        results.append(result)
    return results


def validate_event_v2_readiness(event, assets=None, *, character=None, world=None):
    """Run v2 Heart Event readiness diagnostics (structured fix_actions + MF-2/4/5/8/14)."""
    from .story_compiler import validate_event
    return validate_event(event, assets, character=character, world=world)


def validate_event_dialogue_text(text, *, is_farmer_narration=False, allow_vanilla_commands=False):
    """Validate event dialogue text allowing Stardew 1.6 tags ($0..$15, ^, ${^}, %farm, etc.)."""
    from .story_compiler import validate_dialogue_text
    return validate_dialogue_text(
        text,
        is_farmer_narration=is_farmer_narration,
        allow_vanilla_commands=allow_vanilla_commands,
    )


def validate_event_pack_assets(character, assets=None, *, world=None, project_root=None):
    """Validate non-placeholder EventAssetPack files exist on disk before export."""
    from .story_compiler import validate_event_pack
    return validate_event_pack(character, assets, world=world, project_root=project_root)
