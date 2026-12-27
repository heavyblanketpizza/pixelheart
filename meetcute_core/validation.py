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
EDITABLE_FIELDS = (
    set(TEXT_FIELDS) | set(ENUM_FIELDS) | set(INT_FIELDS) | NESTED_FIELDS | BOOL_FIELDS
    | {"life", "storyline", "engagement_dialogue", "routine", "movies", "mail", "quests", "custom_items", "custom_recipes"}
)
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
    if "routine" in data:
        raw_routine = data["routine"]
        if raw_routine is None:
            cleaned["routine"] = None
        else:
            from .routine import is_v2_routine, parse_routine, routine_structure_issues, serialize_routine
            routine_errors = [i for i in routine_structure_issues(raw_routine) if i.get("level") == "error"]
            if routine_errors:
                errors.update({issue["field"]: issue["message"] for issue in routine_errors})
            elif is_v2_routine(raw_routine):
                cleaned["routine"] = serialize_routine(parse_routine(raw_routine))
            else:
                cleaned["routine"] = dict(raw_routine)
    if "movies" in data:
        raw_movies = data["movies"]
        if raw_movies is None:
            cleaned["movies"] = None
        else:
            from .movies_festivals import movies_structure_issues, parse_movie_tastes, serialize_movie_tastes
            movie_errors = [i for i in movies_structure_issues(raw_movies) if i.get("level") == "error"]
            if movie_errors:
                errors.update({issue["field"]: issue["message"] for issue in movie_errors})
            else:
                cleaned["movies"] = serialize_movie_tastes(parse_movie_tastes(raw_movies))
    parsed_items = ()
    parsed_recipes = ()
    has_custom_items_field = "custom_items" in data
    has_custom_recipes_field = "custom_recipes" in data
    if has_custom_items_field or has_custom_recipes_field:
        from .custom_items import (
            parse_custom_items,
            parse_custom_recipes,
            serialize_custom_items,
            serialize_custom_recipes,
            validate_custom_items_and_recipes,
        )
        items_ok = True
        if has_custom_items_field:
            raw_items = data["custom_items"]
            if raw_items is None:
                cleaned["custom_items"] = []
            elif not isinstance(raw_items, list) or len(raw_items) > 100:
                errors["custom_items"] = "Use a list with up to 100 custom items."
                items_ok = False
            elif any(not isinstance(entry, dict) for entry in raw_items):
                for idx, entry in enumerate(raw_items):
                    if not isinstance(entry, dict):
                        errors[f"custom_items.{idx}"] = "Each custom item must be an object."
                items_ok = False
            else:
                parsed_items = parse_custom_items(raw_items)
        recipes_ok = True
        if has_custom_recipes_field:
            raw_recipes = data["custom_recipes"]
            if raw_recipes is None:
                cleaned["custom_recipes"] = []
            elif not isinstance(raw_recipes, list) or len(raw_recipes) > 100:
                errors["custom_recipes"] = "Use a list with up to 100 custom recipes."
                recipes_ok = False
            elif any(not isinstance(entry, dict) for entry in raw_recipes):
                for idx, entry in enumerate(raw_recipes):
                    if not isinstance(entry, dict):
                        errors[f"custom_recipes.{idx}"] = "Each custom recipe must be an object."
                recipes_ok = False
            else:
                parsed_recipes = parse_custom_recipes(raw_recipes)
        if items_ok or recipes_ok:
            ci_issues = validate_custom_items_and_recipes(
                parsed_items if items_ok else (),
                parsed_recipes if recipes_ok else (),
                project_root=None,
                require_ready_art=False,
            )
            ci_errors = []
            for issue in ci_issues:
                if issue.get("level") != "error":
                    continue
                # Partial draft updates may validate custom_recipes without custom_items in the same payload.
                if (
                    not has_custom_items_field
                    and issue.get("field", "").endswith(".item_id")
                    and "unknown custom item" in issue.get("message", "").lower()
                ):
                    continue
                ci_errors.append(issue)
            if ci_errors:
                errors.update({issue["field"]: issue["message"] for issue in ci_errors})
            else:
                if has_custom_items_field and data["custom_items"] is not None:
                    cleaned["custom_items"] = serialize_custom_items(parsed_items)
                if has_custom_recipes_field and data["custom_recipes"] is not None:
                    cleaned["custom_recipes"] = serialize_custom_recipes(parsed_recipes)
    has_mail_field = "mail" in data
    has_quests_field = "quests" in data
    if has_mail_field or has_quests_field:
        from .mail_quests import (
            parse_mail_letters,
            parse_story_quests,
            serialize_mail_letters,
            serialize_story_quests,
            validate_mail_and_quests,
        )
        mail_ok = True
        parsed_mail = ()
        if has_mail_field:
            raw_mail = data["mail"]
            if raw_mail is None:
                cleaned["mail"] = []
            elif not isinstance(raw_mail, list) or len(raw_mail) > 100:
                errors["mail"] = "Use a list with up to 100 mail letters."
                mail_ok = False
            elif any(not isinstance(entry, dict) for entry in raw_mail):
                for idx, entry in enumerate(raw_mail):
                    if not isinstance(entry, dict):
                        errors[f"mail.{idx}"] = "Each mail letter must be an object."
                mail_ok = False
            else:
                parsed_mail = parse_mail_letters(raw_mail)
        quests_ok = True
        parsed_quests = ()
        if has_quests_field:
            raw_quests = data["quests"]
            if raw_quests is None:
                cleaned["quests"] = []
            elif not isinstance(raw_quests, list) or len(raw_quests) > 100:
                errors["quests"] = "Use a list with up to 100 quests."
                quests_ok = False
            elif any(not isinstance(entry, dict) for entry in raw_quests):
                for idx, entry in enumerate(raw_quests):
                    if not isinstance(entry, dict):
                        errors[f"quests.{idx}"] = "Each quest must be an object."
                quests_ok = False
            else:
                parsed_quests = parse_story_quests(raw_quests)
        if mail_ok or quests_ok:
            mq_issues = validate_mail_and_quests(
                parsed_mail if mail_ok else (),
                parsed_quests if quests_ok else (),
                custom_items=parsed_items,
                custom_recipes=parsed_recipes,
                events=data.get("events", ()) if isinstance(data.get("events"), list) else (),
            )
            mq_errors = []
            for issue in mq_issues:
                if issue.get("level") != "error":
                    continue
                field_name = issue.get("field", "")
                msg_lower = issue.get("message", "").lower()
                if not has_quests_field and field_name.endswith(".attachment.quest_id") and "unknown quest" in msg_lower:
                    continue
                if not has_custom_items_field and (
                    field_name.endswith(".attachment.item_id") or field_name.endswith(".target_item_id")
                ) and "unknown custom item" in msg_lower:
                    continue
                if not has_custom_recipes_field and field_name.endswith(".attachment.recipe_name") and "unknown custom recipe" in msg_lower:
                    continue
                mq_errors.append(issue)
            if mq_errors:
                errors.update({issue["field"]: issue["message"] for issue in mq_errors})
            else:
                if has_mail_field and data["mail"] is not None:
                    cleaned["mail"] = serialize_mail_letters(parsed_mail)
                if has_quests_field and data["quests"] is not None:
                    cleaned["quests"] = serialize_story_quests(parsed_quests)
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
        from .social_circle import social_circle_structure_issues
        normalize = normalize_event if key == "events" else normalize_relationship
        results = []
        seen = set()
        for index, entry in enumerate(value):
            issues = structure_issues(entry, key)
            if key == "relationships" and not issues:
                social_issues = social_circle_structure_issues([entry])
                if social_issues:
                    issues = [
                        {
                            "level": item["level"],
                            "field": item["field"].removeprefix("relationships.0.").removeprefix("relationships.0"),
                            "message": item["message"],
                        }
                        for item in social_issues
                    ]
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
