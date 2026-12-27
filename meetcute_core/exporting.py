"""Standalone validation and Content Patcher export for authored NPCs.

The archive is a single-NPC content pack. Structural checks cannot verify map
pathfinding, visual frame content, or behavior inside Stardew Valley.
"""

from __future__ import annotations

import copy
import io
import json
import re
import warnings
import zipfile
from collections.abc import Mapping
from os import PathLike
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from .anchors import extract_log_name_anchor, format_log_name, format_patch_log_name
from .artwork import PORTRAIT_REQUIREMENTS, portrait_scale, sprite_dimensions_valid
from .birthdays import birthdays_on
from .custom_items import (
    CustomItemError,
    compile_custom_items_patches,
    parse_custom_items,
    parse_custom_recipes,
    unqualified_custom_item_id,
    validate_custom_items_and_recipes,
)
from .event_assets import parse_event_assets, serialize_event_assets
from .mail_quests import (
    MailQuestError,
    compile_mail_and_quest_patches,
    parse_mail_letters,
    parse_story_quests,
    validate_mail_and_quests,
)
from .movies_festivals import (
    MovieValidationError,
    compile_movie_patches,
    movies_issues,
    parse_movie_tastes,
)
from .social_circle import (
    compile_friends_and_family,
    exports_to_friends_and_family,
    parse_social_circle,
    validate_social_circle,
)
from .story import (
    compile_story,
    event_game_id,
    exported_mod_id,
    exported_npc_id,
    is_v2_event,
    normalize_event,
    story_issues,
    story_repeat_events,
)
from .story_compiler import compile_event_pack, validate_event_pack
from .routine import ACTIVE_FESTIVAL_BY_ID, is_v2_routine, parse_routine
from .routine_compiler import compile_routine_pack, festival_reserved_entry_issues
from .routine_sim import validate_routine_pack
from .life import compile_life, life_issues
from .world import WorldError, world_character, world_issues, compile_world, exported_location_id
from .validation import GENDERS
from .dialogue_templates import MAX_DIALOGUES
from .gift_reactions import birthday_patches, dialogue_lines, is_gift_dialogue, reaction_lines
from .hd_portraits import register_portraits, SCALE_UP_MIN_VERSION, SCALE_UP_TOKEN, SCALE_UP_URL
from .installation import _compare_semver, _parse_semver
from .provenance import artwork_source_metadata, source_metadata


CONTENT_PATCHER_FORMAT = "2.9.0"
EVENT_REPEATER_MIN_VERSION = "6.5.8"
_EVENT_REPEATER_MIN_SEMVER = _parse_semver(EVENT_REPEATER_MIN_VERSION)
MAX_ARTWORK_BYTES = 5 * 1024 * 1024
SEASONS = {"spring", "summer", "fall", "winter"}
APPEARANCE_VARIANTS = ("spring", "summer", "fall", "winter", "beach")
RESORT_GREETING = "It's a lovely day to be by the water."


def island_visits_enabled(character, appearances):
    """An assigned resort outfit opts into visits unless the author turned them off."""
    beach = appearances.get("beach") if isinstance(appearances, Mapping) else None
    return bool(isinstance(beach, Mapping) and (beach.get("portrait") or beach.get("sprite"))
                and character.get("island_visits", True) is True)


def _check_kiss(data, size, field, add):
    index = data.get("kiss_sprite_index", 28)
    if type(index) is not int or index < 0:
        if field == "sprite":
            add("error", field, "Choose a nonnegative kiss frame number.")
    elif size and index >= size[1] // 32 * 4:
        add("error", field, f"Kiss frame #{index} is outside this sprite sheet. Choose another frame or restore the missing row.")


ENUMS = {
    "age": {"adult"},
    "manners": {"polite", "neutral", "rude"},
    "social_anxiety": {"shy", "neutral", "outgoing"},
    "optimism": {"positive", "neutral", "negative"},
}
GIFT_IDS = {
    "sunflower": "421", "poppy": "376", "daffodil": "18", "leek": "20",
    "clay": "330", "trash": "168", "goat cheese": "426", "peach": "636",
    "wood": "388", "coffee": "395", "joja cola": "167", "amethyst": "66",
    "starfruit": "268", "quartz": "80",
}
TASTES = ("love", "like", "dislike", "hate")
ALL_GIFT_TASTES = (*TASTES, "neutral")
DEFAULT_GIFT_REACTIONS = {
    "love": "This is wonderful. Thank you!$h",
    "like": "Thank you, I like this.$h",
    "dislike": "Thank you, but this isn't really for me.",
    "hate": "Oh... I'd rather not have this.",
    "neutral": "Thank you for thinking of me.",
}
DEFAULT_ENGAGEMENT_DIALOGUE = (
    "I'm looking forward to our life together, @.$l",
    "A new beginning, together. That means so much to me.$h",
)
FACING = {"up": 0, "right": 1, "down": 2, "left": 3}
IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")
MAP_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,127}\Z")
DIALOGUE_KEY = re.compile(
    r"(?:[A-Za-z0-9_.*()+:-]{1,160}|Accept(?:Birthday)?Gift_(?:\([A-Za-z]+\))?\{\{ModId\}\}_[A-Za-z][A-Za-z0-9_]{0,63})\Z"
)


class ExportValidationError(ValueError):
    """Raised when known export blockers are present."""

    def __init__(self, issues):
        self.issues = issues
        super().__init__(" ".join(issue["message"] for issue in issues if issue["level"] == "error"))


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _normalize_dialogue(value):
    return _text(value).replace("\r\n", "\n").replace("\r", "\n").replace("\n", "#$b#")


def _integer(value):
    if isinstance(value, bool) or not re.fullmatch(r"-?\d+", str(value)):
        raise ValueError("Expected an integer")
    return int(value)


def _time(value):
    text = str(value)
    if re.fullmatch(r"\d{1,2}:\d{2}", text):
        hours, minutes = text.split(":")
        result = int(hours) * 100 + int(minutes)
    else:
        result = _integer(value)
    if not 600 <= result <= 2600 or result % 100 >= 60 or result % 10:
        raise ValueError("Use ten-minute times from 06:00 through 26:00")
    return result


def _facing(value):
    if isinstance(value, str) and value.lower() in FACING:
        return FACING[value.lower()]
    result = _integer(value)
    if result not in range(4):
        raise ValueError("Invalid direction")
    return result


_CUSTOM_SLUG_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}\Z")
_MOD_ITEM_ID_RE = re.compile(r"(?:\(O\))?\{\{ModId\}\}_([A-Za-z][A-Za-z0-9_]{0,47})\Z")


def _gift_id(value, custom_items=()):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("Enter an item name or ID")
    value = str(value).strip()
    if value.casefold() in GIFT_IDS:
        return GIFT_IDS[value.casefold()]
    if re.fullmatch(r"-?\d+", value):
        return str(int(value))

    if custom_items:
        candidate_slug = value
        if value.startswith("custom:"):
            candidate_slug = value[len("custom:") :].strip()
        else:
            mod_match = _MOD_ITEM_ID_RE.fullmatch(value)
            if mod_match:
                candidate_slug = mod_match.group(1)
        for item in custom_items:
            if value == item.id or value == item.slug or candidate_slug == item.slug:
                if _CUSTOM_SLUG_RE.fullmatch(item.slug):
                    return unqualified_custom_item_id(item.slug)

    mod_match = _MOD_ITEM_ID_RE.fullmatch(value)
    if mod_match:
        return f"{{{{ModId}}}}_{mod_match.group(1)}"

    if value.startswith("custom:"):
        slug = value[len("custom:") :].strip()
        if not _CUSTOM_SLUG_RE.fullmatch(slug):
            raise ValueError(f'Unknown custom gift "{value}".')
        raise ValueError(f'Unknown custom item "{value}". Define it in Signature items first.')

    if re.fullmatch(r"\(O\)[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}", value):
        return value[3:]

    if re.fullmatch(r"(?:id|tag):[A-Za-z_][A-Za-z0-9_.-]{0,99}", value):
        return value.split(":", 1)[1]
    raise ValueError(f'Unknown gift "{value}". Use an object ID, id:CustomItem, or tag:context_tag.')


def _artwork_size(path, kind, romanceable, add):
    if not path:
        add("error", kind, f"Provide a complete local {kind} PNG sheet. Preview artwork is not a game sheet.")
        return None
    try:
        artwork = Path(path)
        if artwork.stat().st_size > MAX_ARTWORK_BYTES:
            raise ValueError("File must be 5 MB or smaller.")
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(artwork) as image:
                if image.format != "PNG":
                    raise ValueError("Only PNG artwork is supported.")
                size = image.size
                if size[0] * size[1] > 4_194_304:
                    raise ValueError("Image exceeds the supported pixel limit.")
                if getattr(image, "n_frames", 1) != 1:
                    raise ValueError("Use a static PNG sheet, not an animated PNG.")
                image.verify()

            with Image.open(artwork) as image:
                image.load()
    except (OSError, ValueError, TypeError, UnidentifiedImageError,
            Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        add("error", kind, f"The {kind} sheet cannot be read: {exc}")
        return None
    width, height = size
    if kind == "portrait":
        valid = portrait_scale(width, height)
        expected = PORTRAIT_REQUIREMENTS
        if valid > 1:
            add("success", kind, f"HD portraits · {width // 2} × {width // 2} per expression ({valid}×). "
                f"Full resolution retained. Requires Scale Up Unofficial {SCALE_UP_MIN_VERSION}+.")
            return size
    else:
        minimum = 416 if romanceable else 128
        valid = sprite_dimensions_valid(width, height, romanceable)
        expected = f"64 px wide and at least {minimum} px high, in rows of 32 px"
        if romanceable:
            expected += "; romance needs the kiss and wedding frames through frame 50"
    if not valid:
        add("error", kind, f"The {kind} sheet is {width}×{height}. It must be {expected}.")
        return None
    add("success", kind, f"{kind.title()} sheet dimensions are valid ({width}×{height}). Check the frame artwork in-game.")
    return size


def _appearance_sheets(appearances, add):
    """Normalize optional sheet sets without accepting arbitrary asset paths."""
    if appearances is None:
        return {}
    if not isinstance(appearances, Mapping):
        add("error", "appearances", "Appearances must map season or beach names to portrait and sprite sheets.")
        return {}
    result = {}
    for variant, sheets in appearances.items():
        field = f"appearances.{variant}"
        if sheets is None:
            continue
        if not isinstance(sheets, Mapping):
            add("error", field, "Each appearance must contain portrait and/or sprite sheet paths.")
            continue
        if not sheets or all(path is None for path in sheets.values()):
            continue
        if variant not in APPEARANCE_VARIANTS:
            add("error", field, "Choose spring, summer, fall, winter, or beach for an appearance.")
            continue
        if any(kind not in ("portrait", "sprite") for kind in sheets):
            add("error", field, "Appearance sheets must use portrait and sprite keys.")
            continue
        result[variant] = {kind: path for kind, path in sheets.items() if path is not None}
    return {variant: result[variant] for variant in APPEARANCE_VARIANTS if variant in result}


def _invalid_portrait_labels(text, frame_count):
    """Yield bounded labels for numeric portrait selections outside the sheet."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "#$b#")
    for number in re.findall(r"\$(\d+)(?=#|\|\||\Z)", normalized):
        significant = number.lstrip("0") or "0"

        if len(significant) > len(str(frame_count - 1)) or int(significant) >= frame_count:
            yield number if len(number) <= 16 else number[:12] + "…"


def _portrait_count(size):
    """A sheet has two expressions per row regardless of its scale."""
    width, height = size
    return 2 * (height // (width // 2))


def _validate_portrait_indices(dialogues, size, add, appearance=None):
    if not size:
        return
    frame_count = _portrait_count(size)
    for index, entry in enumerate(dialogues):
        if not isinstance(entry, dict):
            continue
        for reply, line in enumerate(dialogue_lines(entry)):
            for label in _invalid_portrait_labels(_text(line), frame_count):
                field = f"appearances.{appearance}.portrait" if appearance else f"dialogues.{index}"
                detail = f"{appearance.title()} appearance, dialogue {index + 1}: " if appearance else ""
                if reply:
                    detail += f"Reply {reply + 1} · "
                message = f"{detail}Portrait ${label} is outside your {frame_count}-frame portrait sheet."
                if reply and not appearance:
                    add("error", field, message, reply=reply)
                else:
                    add("error", field, message)


def _validate_story_portrait_indices(data, size, add, appearance=None):
    """Check only speech that will use the authored NPC's portrait in-game (v1 & v2)."""
    if not size or not isinstance(data.get("events"), list):
        return
    frame_count = _portrait_count(size)
    own_actors = {"$npc", _text(data.get("internal_name")), exported_npc_id(data)}
    detail = f"{appearance.title()} appearance: " if appearance else ""
    for index, event in enumerate(data["events"]):
        if not isinstance(event, dict):
            continue
        if is_v2_event(event):
            if event.get("status") != "ready":
                continue
            def _scan_v2_beats(beats, path_prefix):
                for b_idx, beat in enumerate(beats if isinstance(beats, list) else []):
                    if not isinstance(beat, dict):
                        continue
                    anchor = beat.get("anchor")
                    if not isinstance(anchor, dict):
                        continue
                    if anchor.get("kind") == "dialogue" and _text(anchor.get("actor")) in own_actors:
                        texts = [_text(anchor.get("text"))] + [
                            _text(t) for t in (anchor.get("split_texts") or []) if isinstance(t, str)
                        ]
                        joined = "#".join(texts).replace("\r\n", "\n").replace("\r", "\n").replace("\n", "#$b#")
                        for label in _invalid_portrait_labels(joined, frame_count):
                            add("error", f"{path_prefix}.{b_idx}", f"{detail}Scene dialogue portrait ${label} is outside your {frame_count}-frame portrait sheet.")
                    elif anchor.get("kind") == "choice":
                        for o_idx, opt in enumerate(anchor.get("quick_options") or []):
                            if isinstance(opt, dict):
                                _scan_v2_beats(opt.get("beats"), f"{path_prefix}.{b_idx}.quick_options.{o_idx}.beats")
            for s_idx, cut in enumerate(event.get("scenes") or []):
                if isinstance(cut, dict):
                    _scan_v2_beats(cut.get("beats"), f"events.{index}.scenes.{s_idx}.beats")
            for bid, br in (event.get("branches") or {}).items() if isinstance(event.get("branches"), dict) else []:
                if isinstance(br, dict):
                    segs = br.get("segments") or []
                    for seg_idx, seg in enumerate(segs):
                        if isinstance(seg, dict) and (seg.get("segment_kind") == "scene_cut" or "map_ref" in seg):
                            _scan_v2_beats(seg.get("beats"), f"events.{index}.branches.{bid}.segments.{seg_idx}.beats")
                        elif isinstance(seg, dict):
                            _scan_v2_beats([seg], f"events.{index}.branches.{bid}.segments")
            continue
        if not isinstance(event.get("story"), dict):
            continue
        story = normalize_event(event)["story"]
        if story.get("stage") != "ready" or not isinstance(story.get("beats"), list):
            continue
        for beat_index, beat in enumerate(story["beats"]):
            if not isinstance(beat, dict) or beat.get("kind") not in ("dialogue", "choice") or _text(beat.get("actor")) not in own_actors:
                continue

            choices = beat.get("choices", []) if isinstance(beat.get("choices", []), list) else []
            texts = [_text(beat.get("text"))] + [_text(option.get("text")) for option in choices if isinstance(option, dict)]
            text = "#".join(texts).replace("\r\n", "\n").replace("\r", "\n").replace("\n", "#$b#")
            for label in _invalid_portrait_labels(text, frame_count):
                field = f"events.{index}.story.beats.{beat_index}"
                add("error", field, f"{detail}Scene dialogue portrait ${label} is outside your {frame_count}-frame portrait sheet.")


def _validate_life_portrait_indices(data, size, add, appearance=None):
    life = data.get("life", {})
    if not isinstance(life, dict):
        return
    for kind in ("dialogues", "spouse_dialogue"):
        rows = life.get(kind, [])
        if not isinstance(rows, list):
            continue
        for index, row in enumerate(rows):
            if not isinstance(row, dict) or row.get("enabled") is not True:
                continue
            def report(level, _field, message):
                add(level, f"life.{kind}.{index}.text", message)
            _validate_portrait_indices([row], size, report, appearance)


def _engagement_lines(data, add=None):
    """Validate optional custom engagement dialogue and return two exported lines."""
    lines = list(DEFAULT_ENGAGEMENT_DIALOGUE)
    raw = data.get("engagement_dialogue")
    if raw is None:
        return lines
    if isinstance(raw, list):
        if len(raw) > 2:
            if add:
                add("error", "engagement_dialogue", "Provide at most two engagement dialogue lines.")
            return lines
        pairs = [(str(index), item) for index, item in enumerate(raw)]
    elif isinstance(raw, Mapping):
        unknown = [key for key in raw if key not in ("0", "1")]
        if unknown:
            if add:
                add("error", "engagement_dialogue", "Use keys '0' and '1' for engagement dialogue.")
            return lines
        pairs = list(raw.items())
    else:
        if add:
            add("error", "engagement_dialogue", "Engagement dialogue must be a list of up to two lines or an object with keys '0' and '1'.")
        return lines
    for slot, item in pairs:
        field = f"engagement_dialogue.{slot}"
        if not isinstance(item, str) or "\x00" in item:
            if add:
                add("error", field, "Engagement dialogue must be plain text.")
            continue
        if "{{" in item:
            if add:
                add("error", field, "Content Patcher {{tokens}} are not supported in engagement dialogue; use game dialogue commands instead.")
            continue
        normalized = _normalize_dialogue(item)
        if normalized:
            lines[int(slot)] = normalized
    return lines


def _validate_extra_portrait_indices(data, size, add, appearance=None):
    if not size:
        return
    frame_count = _portrait_count(size)
    detail = f"{appearance.title()} appearance: " if appearance else ""
    gifts = data.get("gifts", {})
    reactions = gifts.get("reactions") if isinstance(gifts, Mapping) else None
    if isinstance(reactions, Mapping):
        for taste, value in reactions.items():
            if taste not in DEFAULT_GIFT_REACTIONS:
                continue
            for reply, line in enumerate(reaction_lines(value)):
                for label in _invalid_portrait_labels(_text(line), frame_count):
                    prefix = f"Reply {reply + 1} · " if reply else ""
                    add("error", f"gifts.reactions.{taste}",
                        f"{detail}{prefix}Gift reaction portrait ${label} is outside your {frame_count}-frame portrait sheet.",
                        reply=reply)
    if data.get("romanceable") and data.get("engagement_dialogue") is not None:
        for slot, line in enumerate(_engagement_lines(data)):
            for label in _invalid_portrait_labels(line, frame_count):
                add("error", f"engagement_dialogue.{slot}",
                    f"{detail}Engagement dialogue portrait ${label} is outside your {frame_count}-frame portrait sheet.")
    # Quest hand-in reaction lines use the NPC's portrait sheet in-game.
    raw_quests = data.get("quests")
    if isinstance(raw_quests, list):
        for q_idx, quest in enumerate(parse_story_quests(raw_quests)):
            if not quest.enabled or not quest.reaction_text.strip():
                continue
            for label in _invalid_portrait_labels(quest.reaction_text, frame_count):
                add(
                    "error",
                    f"quests.{q_idx}.reaction_text",
                    f"{detail}Quest reaction portrait ${label} is outside your {frame_count}-frame portrait sheet.",
                )
    # Active festival & special-day dialogues use the NPC's portrait sheet.
    if is_v2_routine(data.get("routine")):
        rpack = parse_routine(data.get("routine"))
        for fid, entry in rpack.festivals.items():
            if not entry.attends:
                continue
            for year_tag, plan in (("year1", entry.year1), ("year2", entry.resolved_year2())):
                for slot_name, text_val in (
                    ("dialogue", plan.dialogue),
                    ("spouse_dialogue", plan.spouse_dialogue),
                    ("roommate_dialogue", plan.roommate_dialogue),
                ):
                    if not text_val.strip():
                        continue
                    for label in _invalid_portrait_labels(text_val, frame_count):
                        add(
                            "error",
                            f"routine.festivals.{fid}.{year_tag}.{slot_name}",
                            f"{detail}Festival dialogue portrait ${label} is outside your {frame_count}-frame portrait sheet.",
                        )
        sd = rpack.special_days
        for key_name, text_val in (
            ("flower_dance_accept", sd.flower_dance_accept),
            ("flower_dance_accept_spouse", sd.flower_dance_accept_spouse),
            ("flower_dance_accept_roommate", sd.flower_dance_accept_roommate),
            ("flower_dance_decline", sd.flower_dance_decline),
            ("winter_star_give_before", sd.winter_star_give_before),
            ("winter_star_give_after", sd.winter_star_give_after),
            ("winter_star_receive_gift", sd.winter_star_receive_gift),
            ("green_rain_dialogue_y1", sd.green_rain_dialogue_y1),
            ("green_rain_dialogue_y2", sd.green_rain_dialogue_y2),
            ("green_rain_finished_dialogue", sd.green_rain_finished_dialogue),
            ("patio_dialogue", sd.patio_dialogue),
        ):
            if text_val.strip():
                for label in _invalid_portrait_labels(text_val, frame_count):
                    add(
                        "error",
                        f"routine.special_days.{key_name}",
                        f"{detail}Special-day dialogue portrait ${label} is outside your {frame_count}-frame portrait sheet.",
                    )
        for rk, rv in sd.resort_dialogues.items():
            if rv.strip():
                for label in _invalid_portrait_labels(rv, frame_count):
                    add(
                        "error",
                        f"routine.special_days.resort_dialogues.{rk}",
                        f"{detail}Resort dialogue portrait ${label} is outside your {frame_count}-frame portrait sheet.",
                    )


def validate_character(data, portrait_path=None, sprite_path=None, *, appearances=None, world=None, project_root=None, event_assets=None):
    """Return issues for default and optional appearance sheets without mutation."""
    issues = []

    def add(level, field, message, *, reply=0):
        issue = {"level": level, "field": field, "message": message}
        if reply:
            issue["reply"] = reply
        issues.append(issue)

    if not isinstance(data, dict):
        add("error", "project", "Character data must be an object.")
        return issues


    try:
        json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        add("error", "project", "Character data must be serializable as JSON with valid Unicode and finite numbers; remove circular references or excessively nested notes.")
        return issues
    if world is not None:
        issues.extend(world_issues(world, data, project_root))
        try:
            data = world_character(data, world)
        except (WorldError, TypeError, ValueError) as exc:
            add("error", "world", str(exc))
    if not _text(data.get("name")):
        add("error", "name", "Give your character a display name.")
    elif "{{" in data["name"]:
        add("error", "name", "Use a plain display name without Content Patcher {{tokens}}.")
    if not IDENTIFIER.fullmatch(_text(data.get("internal_name"))):
        add("error", "internal_name", "Internal name must start with an ASCII letter and contain up to 64 letters, numbers, or underscores.")
    if _text(data.get("season")).lower() not in SEASONS:
        add("error", "season", "Choose spring, summer, fall, or winter for the birthday.")
    try:
        birthday_day = _integer(data.get("day"))
        if not 1 <= birthday_day <= 28:
            raise ValueError
    except ValueError:
        add("error", "day", "Birthday must be a day from 1 to 28.")
    else:
        birthday_season = _text(data.get("season")).lower()
        if birthday_season in SEASONS:
            shared_with = birthdays_on(birthday_season, birthday_day)
            if shared_with:
                add("error", "day", f"{birthday_season.title()} {birthday_day} is reserved for {', '.join(shared_with)}'s birthday. Shared birthdays are not allowed. Choose an open day in About them before exporting.")
    for field, choices in ENUMS.items():
        if _text(data.get(field, "adult" if field == "age" else "neutral")).lower() not in choices:
            if field == "age":
                add("error", field, "Choose adult. MEETC#TE creates adult love-interest NPCs only.")
            else:
                add("error", field, f"Choose a supported {field.replace('_', ' ')}: {', '.join(sorted(choices))}.")
    if "gender" in data and data["gender"] not in GENDERS:
        add("error", "gender", "Choose Male, Female, or Undefined for the game gender.")
    romanceable = data.get("romanceable", False)
    if not isinstance(romanceable, bool):
        add("error", "romanceable", "Romanceable must be true or false.")
    if not MAP_NAME.fullmatch(_text(data.get("home_map"))):
        add("error", "home_map", "Enter a home map's internal name, such as Town or BusStop.")
    for field in ("home_x", "home_y"):
        try:
            if not 0 <= _integer(data.get(field)) <= 4095:
                raise ValueError
        except ValueError:
            add("error", field, "Home tile coordinates must be whole numbers from 0 to 4095.")

    dialogues = data.get("dialogues", [])
    if not isinstance(dialogues, list) or not dialogues:
        add("error", "dialogues", "Add at least one dialogue line before exporting.")
        dialogues = []
    if len(dialogues) > MAX_DIALOGUES:
        add("error", "dialogues", f"A character can have up to {MAX_DIALOGUES} dialogue entries.")
    mod_id_for_dialogue = exported_mod_id(data) if IDENTIFIER.fullmatch(_text(data.get("internal_name"))) else ""
    seen = set()
    seen_resolved = set()
    for index, entry in enumerate(dialogues):
        field = f"dialogues.{index}"
        if not isinstance(entry, dict):
            add("error", field, "Each dialogue must have a trigger and text.")
            continue
        try:
            source_metadata(entry)
        except ValueError as exc:
            add("error", field + ".source", str(exc))
        key, line = _text(entry.get("trigger")), _text(entry.get("text"))
        if not DIALOGUE_KEY.fullmatch(key):
            add("error", field, "Use a game dialogue key such as Introduction, Mon, or spring_Mon2.")
        resolved_key = key.replace("{{ModId}}", mod_id_for_dialogue) if mod_id_for_dialogue and "{{ModId}}" in key else key
        if key in seen or resolved_key in seen_resolved:
            add("error", field, f'Dialogue key "{key}" is repeated. Each trigger must be unique.')
        seen.add(key)
        seen_resolved.add(resolved_key)
        if not line:
            add("error", field, "Dialogue text cannot be empty.")
        if "{{" in line:
            add("error", field, "Content Patcher {{tokens}} are not supported in authored dialogue; use game dialogue commands instead.")
        if is_gift_dialogue(entry) and "alternatives" in entry:
            if not isinstance(entry["alternatives"], list):
                add("error", field, "Alternatives must be a list of replies for a gift occasion.")
            else:
                for number, reply in enumerate(entry["alternatives"], 2):
                    if not _text(reply) or "\x00" in reply or len(reply) > 8000:
                        add("error", field, f"Gift reply {number} needs 1 to 8000 characters. Fill it in or remove it.",
                            reply=number - 1)
                    elif "{{" in reply:
                        add("error", field, f"Remove Content Patcher tokens from gift reply {number}.", reply=number - 1)
    if dialogues and "Introduction" not in seen:
        add("warning", "dialogues", "Add an Introduction dialogue for the first meeting.")
    if dialogues and any(day not in seen for day in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")):
        add("warning", "dialogues", "Some weekdays lack fallback dialogue; the game may use a generic greeting.")

    has_v2_routine = is_v2_routine(data.get("routine"))
    if has_v2_routine:
        rpack = parse_routine(data.get("routine"))
        has_any_stop = any(r.enabled and r.stops for r in rpack.rules)
        if not has_any_stop:
            add("error", "routine", "Add at least one stop to an enabled daily schedule.")
    else:
        schedule = data.get("schedule", [])
        if not isinstance(schedule, list) or not schedule:
            add("error", "schedule", "Add at least one stop for the default daily schedule.")
            schedule = []
        previous = -1
        for index, stop in enumerate(schedule):
            field = f"schedule.{index}"
            if not isinstance(stop, dict):
                add("error", field, "Each schedule stop must specify a time, map, and tile coordinates.")
                continue
            try:
                time = _time(stop.get("time"))
                if time <= previous:
                    add("error", field, "Schedule times must increase, with no duplicate times.")
                previous = time
            except ValueError:
                add("error", field, "Use a valid ten-minute time from 06:00 to 26:00, such as 09:30.")
            if not MAP_NAME.fullmatch(_text(stop.get("location"))):
                add("error", field, "Schedule locations must be internal map names, such as Town.")
            for axis in ("x", "y"):
                try:
                    if not 0 <= _integer(stop.get(axis)) <= 4095:
                        raise ValueError
                except ValueError:
                    add("error", field, f"Schedule {axis.upper()} must be a whole tile coordinate from 0 to 4095.")
            try:
                _facing(stop.get("facing", "down"))
            except ValueError:
                add("error", field, "Facing must be up, right, down, left, or 0–3.")
        if any(isinstance(stop, dict) and stop.get("activity") for stop in schedule):
            add("warning", "schedule", "Activity descriptions are saved as author notes. Exported stops set position and facing, without custom animations.")
        add("warning", "schedule", "Map names, walkable tiles, and routes require in-game testing. One daily route is used for all seasons and weather.")

    raw_custom_items = data.get("custom_items")
    raw_custom_recipes = data.get("custom_recipes")
    custom_items = ()
    custom_recipes = ()
    if raw_custom_items is not None and not isinstance(raw_custom_items, list):
        add("error", "custom_items", "Custom items must be a list.")
    elif isinstance(raw_custom_items, list):
        if any(not isinstance(entry, Mapping) for entry in raw_custom_items):
            for idx, entry in enumerate(raw_custom_items):
                if not isinstance(entry, Mapping):
                    add("error", f"custom_items.{idx}", "Each custom item must be an object.")
        else:
            custom_items = parse_custom_items(raw_custom_items)
    if raw_custom_recipes is not None and not isinstance(raw_custom_recipes, list):
        add("error", "custom_recipes", "Custom recipes must be a list.")
    elif isinstance(raw_custom_recipes, list):
        if any(not isinstance(entry, Mapping) for entry in raw_custom_recipes):
            for idx, entry in enumerate(raw_custom_recipes):
                if not isinstance(entry, Mapping):
                    add("error", f"custom_recipes.{idx}", "Each custom recipe must be an object.")
        else:
            custom_recipes = parse_custom_recipes(raw_custom_recipes)
    if custom_items or custom_recipes:
        issues.extend(validate_custom_items_and_recipes(custom_items, custom_recipes, project_root=project_root))

    gifts = data.get("gifts", {})
    if not isinstance(gifts, dict):
        add("error", "gifts", "Group gifts by love, like, neutral, dislike or hate.")
        gifts = {}
    gift_tastes = {}
    for taste in ALL_GIFT_TASTES:
        values = gifts.get(taste, [])
        if not isinstance(values, list):
            add("error", f"gifts.{taste}", "Gift entries must be a list of names or IDs.")
            continue
        for value in values:
            try:
                gift_id = _gift_id(value, custom_items=custom_items)
            except ValueError as exc:
                add("error", f"gifts.{taste}", str(exc))
                continue
            if gift_id in gift_tastes and gift_tastes[gift_id] != taste:
                add("error", f"gifts.{taste}", f"Gift {value} appears in more than one taste. Choose one preference.")
            gift_tastes[gift_id] = taste
    for idx, item in enumerate(custom_items):
        if item.placeholder or not item.gift_taste or item.gift_taste not in ALL_GIFT_TASTES:
            continue
        if _CUSTOM_SLUG_RE.fullmatch(item.slug):
            cid = unqualified_custom_item_id(item.slug)
            if cid in gift_tastes and gift_tastes[cid] != item.gift_taste:
                add(
                    "error",
                    f"custom_items.{idx}.gift_taste",
                    f"Custom item '{item.display_name or item.slug}' is set to '{item.gift_taste}' "
                    f"but also listed under gifts.{gift_tastes[cid]}. Choose one preference.",
                )
            else:
                gift_tastes[cid] = item.gift_taste
    if "reactions" in gifts and gifts["reactions"] is not None:
        reactions = gifts["reactions"]
        if not isinstance(reactions, Mapping):
            add("error", "gifts.reactions", "Gift reactions must map love, like, dislike, hate, or neutral to dialogue text.")
        else:
            for taste, value in reactions.items():
                field = f"gifts.reactions.{taste}"
                if taste not in DEFAULT_GIFT_REACTIONS:
                    add("error", field, "Use love, like, dislike, hate, or neutral for gift reactions.")
                    continue
                lines = reaction_lines(value)
                if not lines:
                    add("error", field, "Provide a gift reply or use the default.")
                for number, line in enumerate(lines, 1):
                    if not isinstance(line, str) or "\x00" in line or len(line) > 2000:
                        add("error", field, f"Gift reply {number} must be text of at most 2000 characters.", reply=number - 1)
                    elif len(lines) > 1 and not line.strip():
                        add("error", field, f"Gift reply {number} is empty. Fill it in or remove it.", reply=number - 1)
                    elif "/" in line:
                        add("error", field, f"Remove '/' from gift reply {number} (Stardew uses '/' to separate gift tastes).",
                            reply=number - 1)
                    elif "{{" in line:
                        add("error", field, f"Remove Content Patcher tokens from gift reply {number}.", reply=number - 1)
    if not gift_tastes:
        add("warning", "gifts", "No personal gift tastes are set; the game will use universal tastes.")
    if data.get("engagement_dialogue") is not None:
        _engagement_lines(data, add)

    life = data.get("life", {})
    if isinstance(life, dict):
        for kind in ("dialogues", "spouse_dialogue"):
            rows = life.get(kind, [])
            if isinstance(rows, list):
                for index, row in enumerate(rows):
                    if isinstance(row, dict) and (isinstance(row.get("source"), Mapping) or "source_history" in row):
                        filtered = {}
                        if isinstance(row.get("source"), Mapping):
                            filtered["source"] = row["source"]
                        if "source_history" in row:
                            filtered["source_history"] = row["source_history"]
                        try:
                            source_metadata(filtered)
                        except ValueError as exc:
                            add("error", f"life.{kind}.{index}.source", str(exc))

    portrait_size = _artwork_size(portrait_path, "portrait", romanceable, add)
    sprite_size = _artwork_size(sprite_path, "sprite", romanceable, add)
    if romanceable:
        _check_kiss(data, sprite_size, "sprite", add)
        if type(data.get("kiss_sprite_facing_right", True)) is not bool:
            add("error", "sprite", "Choose a left or right facing direction for the kiss.")
    _validate_portrait_indices(dialogues, portrait_size, add)
    _validate_story_portrait_indices(data, portrait_size, add)
    _validate_life_portrait_indices(data, portrait_size, add)
    _validate_extra_portrait_indices(data, portrait_size, add)
    if data.get("movies") is not None:
        issues.extend(movies_issues(data, portrait_frames=_portrait_count(portrait_size) if portrait_size else None))
    appearance_sheets = _appearance_sheets(appearances, add)
    for variant, sheets in appearance_sheets.items():
        def add_appearance(level, kind, message):
            add(level, f"appearances.{variant}.{kind}", f"{variant.title()} appearance: {message}")

        for kind, path in sheets.items():
            size = _artwork_size(path, kind, romanceable and variant != "beach", add_appearance)
            if kind == "sprite" and romanceable and variant != "beach":
                _check_kiss(data, size, f"appearances.{variant}.sprite", add)
            if kind == "portrait":
                _validate_portrait_indices(dialogues, size, add, variant)
                _validate_story_portrait_indices(data, size, add, variant)
                _validate_life_portrait_indices(data, size, add, variant)
                _validate_extra_portrait_indices(data, size, add, variant)
                if data.get("movies") is not None and size:
                    for movie_issue in movies_issues(data, portrait_frames=_portrait_count(size)):
                        if "Portrait expression" in movie_issue.get("message", ""):
                            add("error", movie_issue["field"], f"{variant.title()} appearance: {movie_issue['message']}")
    if "beach" in appearance_sheets:
        if type(data.get("island_visits", True)) is not bool:
            add("error", "appearances.beach", "Choose whether to enable visits to the island resort.")
        elif island_visits_enabled(data, appearance_sheets):
            note = "Beach art is island attire. Visits are eligible when the resort opens. Check the outfit and return route in game."
            has_resort_line = any(isinstance(row, dict) and _text(row.get("trigger")).strip() == "Resort" for row in dialogues)
            if not has_resort_line and has_v2_routine:
                sd_resort = parse_routine(data.get("routine")).special_days.resort_dialogues
                has_resort_line = bool(sd_resort.get("Resort", "").strip())
            if not has_resort_line:
                note += f" The pack includes a fallback Resort line “{RESORT_GREETING}” Write your own in Conversations → At the island resort."
            add("warning", "appearances.beach", note)
        else:
            add("warning", "appearances.beach", "Beach artwork is included. Island visits are switched off in Portraits & sprites.")
    if romanceable:
        life = data.get("life", {})
        has_spouse_lines = isinstance(life, dict) and any(
            isinstance(row, dict) and row.get("enabled")
            for kind in ("spouse_dialogue", "dialogues")
            for row in (life.get(kind, []) if isinstance(life.get(kind, []), list) else [])
            if kind == "spouse_dialogue" or isinstance(row, dict) and isinstance(row.get("conditions"), dict)
            and row["conditions"].get("relationship") == "married")
        has_spouse_room = isinstance(world, dict) and isinstance(world.get("locations", []), list) and any(
            isinstance(place, dict) and place.get("spouse_room") for place in world.get("locations", []))
        dialogue_note = "authored spouse dialogue with the game's fallback dialogue" if has_spouse_lines else "the game's generic spouse dialogue"
        room_note = "the supplied spouse-room section" if has_spouse_room else "the game's default spouse room"
        has_patio = isinstance(world, dict) and world.get("spouse_patio") is not None
        room_note += ", with their own patio" if has_patio else ", with no patio outside"
        fest_tail = "" if has_v2_routine else " Festival participation remains disabled."
        add("warning", "romanceable", f"Romance uses {dialogue_note} and {room_note}. Test courtship, marriage, home routines, and kiss frame {data.get('kiss_sprite_index', 28)} in-game.{fest_tail}")
    if has_v2_routine:
        outfit_counts: dict[str, int] = {}
        if sprite_size:
            outfit_counts["default"] = (sprite_size[1] // 32) * 4
        for variant, sheets in appearance_sheets.items():
            sp = sheets.get("sprite")
            if sp is not None:
                try:
                    with Image.open(sp) as im:
                        outfit_counts[variant] = (im.height // 32) * 4
                except (OSError, UnidentifiedImageError):
                    pass
        parsed_assets = parse_event_assets(event_assets) if event_assets is not None else None
        parsed_routine = parse_routine(data.get("routine"))
        issues.extend(
            validate_routine_pack(
                parsed_routine,
                event_assets=parsed_assets,
                character=data,
                outfit_frame_counts=outfit_counts or None,
            )
        )
        issues.extend(festival_reserved_entry_issues(parsed_routine))
    if event_assets is not None:
        issues.extend(
            validate_event_pack(data, event_assets, world=world, project_root=project_root)
        )
    raw_mail = data.get("mail")
    raw_quests = data.get("quests")
    mail_letters = ()
    story_quests = ()
    if raw_mail is not None and not isinstance(raw_mail, list):
        add("error", "mail", "Mail letters must be a list.")
    elif isinstance(raw_mail, list):
        if any(not isinstance(entry, Mapping) for entry in raw_mail):
            for idx, entry in enumerate(raw_mail):
                if not isinstance(entry, Mapping):
                    add("error", f"mail.{idx}", "Each mail letter must be an object.")
        else:
            mail_letters = parse_mail_letters(raw_mail)
    if raw_quests is not None and not isinstance(raw_quests, list):
        add("error", "quests", "Story quests must be a list.")
    elif isinstance(raw_quests, list):
        if any(not isinstance(entry, Mapping) for entry in raw_quests):
            for idx, entry in enumerate(raw_quests):
                if not isinstance(entry, Mapping):
                    add("error", f"quests.{idx}", "Each story quest must be an object.")
        else:
            story_quests = parse_story_quests(raw_quests)
    if mail_letters or story_quests:
        issues.extend(
            validate_mail_and_quests(
                mail_letters,
                story_quests,
                custom_items=custom_items,
                custom_recipes=custom_recipes,
                events=data.get("events") if isinstance(data.get("events"), list) else (),
            )
        )

    raw_story_issues = story_issues(data, event_assets=event_assets)
    raw_relationships = data.get("relationships") if isinstance(data.get("relationships"), list) else []
    for item in raw_story_issues:
        field_name = item.get("field", "")
        if (
            item.get("level") == "warning"
            and field_name.startswith("relationships.")
            and "Relationship notes stay in the project" in item.get("message", "")
        ):
            parts = field_name.split(".")
            if len(parts) == 2 and parts[1].isdigit():
                rel_idx = int(parts[1])
                if 0 <= rel_idx < len(raw_relationships) and exports_to_friends_and_family(raw_relationships[rel_idx], data):
                    continue
        issues.append(item)

    if raw_relationships:
        self_ids = {s for s in (_text(data.get("internal_name")), exported_npc_id(data)) if s}
        social_issues = validate_social_circle(raw_relationships, self_npc_ids=self_ids)
        issues.extend(social_issues)
        if not any(i.get("level") == "error" for i in social_issues):
            exported_social = compile_friends_and_family(parse_social_circle(raw_relationships), self_npc_ids=self_ids)
            if exported_social:
                noun = "villager" if len(exported_social) == 1 else "villagers"
                add("success", "relationships", f"Social circle exports {len(exported_social)} {noun} to Data/Characters (FriendsAndFamily).")

    if has_v2_routine and isinstance(data.get("life"), dict):
        life_only_data = {**data, "life": {**data["life"], "routines": []}}
        issues.extend(life_issues(life_only_data))
    else:
        issues.extend(life_issues(data))
    if not any(issue["level"] == "error" for issue in issues):
        add("success", "export", "Structural checks passed. This NPC pack still needs to be tested in Stardew Valley.")
    return issues


def _gender(pronouns):
    value = _text(pronouns).lower().replace(" ", "")
    return {"he/him": "Male", "she/her": "Female"}.get(value, "Undefined")


def _story_test_guide(data, patches, mod_id, npc_id):
    """Describe the exact compiled events, resolving CP tokens for game testing."""
    entries = {
        key.split("/", 1)[0]: (patch["Target"], key, script)
        for patch in patches
        if patch.get("Action") == "EditData" and isinstance(patch.get("Entries"), dict)
        for key, script in patch["Entries"].items()
    }
    events = [normalize_event(event) for event in data.get("events", [])
              if isinstance(event, dict) and event_game_id(event, data) in entries]
    by_id = {event["id"]: event for event in events}
    relationships = {entry["id"]: entry for entry in data.get("relationships", [])
                     if isinstance(entry, dict) and isinstance(entry.get("id"), str)}

    def _prev_id(ev):
        if is_v2_event(ev):
            prereqs = ev.get("trigger", {}).get("prerequisite_event_ids", [])
            return prereqs[0] if prereqs else ""
        return ev.get("story", {}).get("previous_event_id", "")

    ordered = []
    pending = list(events)
    while pending:
        completed = {event["id"] for event in ordered}
        available = [event for event in pending
                     if _prev_id(event) not in by_id or _prev_id(event) in completed]
        if not available:
            available = pending[:]
        ordered.extend(available)
        pending = [event for event in pending if event not in available]

    def resolve(value):
        return str(value).replace("{{ModId}}", mod_id)

    lines = [
        f"{data['name']} — Story playtest guide", "",
        f"NPC internal name: {npc_id}",
        f"Playable scenes in this pack: {len(ordered)}", "",
        "These are structured scenes with optional two-answer endings, friendship effects, and linked",
        "event prerequisites. Relationship descriptions are not custom NPC family data.",
        "All drafts and outlines remain in project.json. This guide records exported",
        "content, not proof of an in-game test. MEETC#TE has not tested this pack in-game.", "",
        "Before testing", "",
        "1. Install SMAPI, Content Patcher, and this pack on a backed-up test save.",
        "2. Install any other mods that supply referenced maps or NPC actors.",
        "3. Check SMAPI's log for missing assets, unknown actors, or invalid patches.",
        "4. Test scenes in the prerequisite order below. Enter their map under every",
        "   listed condition. Friendship preconditions use points (250 per heart).",
        "5. Check starting tiles, camera, movement, portraits, dialogue, and friendship",
        "   effects. Verify the scene ends and returns control to the player.",
        "6. A Once scene should stay complete after reentry and on the next day.",
        "   A Daily scene should repeat after sleeping with Event Repeater installed,",
        "   when its conditions still match. Reloading a save also resets repeatable",
        "   scenes, so test same-day reloads and their repeatable friendship effects.",
        "   Check that linked scenes stay locked before their prerequisite and unlock afterward.",
        "7. On separate test saves, skip before and after friendship beats; confirm",
        "   every intended friendship effect is applied once and the arc can continue.",
        "8. For each choice, test both answers on separate saves and verify the listed",
        "   response and effect. Skipping before choosing should award no answer effect.",
        "   Skip during each answer's closing response and check its effect applies once.",
        "9. Record findings alongside the scene outline, revise, export, and retest.", "",
        "Exported scenes (prerequisites first)", "",
    ]
    for number, event in enumerate(ordered, 1):
        story = event.get("story", {}) if not is_v2_event(event) else {}
        event_id = event_game_id(event, data)
        target, key, _ = entries[event_id]
        previous = by_id.get(_prev_id(event))
        rel_id = event.get("extra", {}).get("relationship_id") if is_v2_event(event) else story.get("relationship_id")
        relation = relationships.get(rel_id)
        is_daily = (event.get("trigger", {}).get("repeat") == "daily") if is_v2_event(event) else (story.get("repeat") == "daily")
        lines.extend([
            f"{number}. {_text(event.get('name')) or 'Untitled scene'}",
            f"   Event ID: {resolve(event_id)}",
            f"   Location: {target.removeprefix('Data/Events/')}",
            f"   Repeat: {'Daily (Event Repeater; resets after sleep or save reload)' if is_daily else 'Once'}",
        ])
        conditions = key.split("/")[1:]
        lines.append("   Conditions: " + ("; ".join(resolve(value) for value in conditions if value) or "No additional conditions"))
        if previous:
            lines.append(f"   Previous scene: {_text(previous.get('name')) or 'Untitled scene'} ({resolve(event_game_id(previous, data))})")
        if relation:
            lines.append(f"   Relationship arc: {_text(relation.get('name')) or 'Unnamed relationship'}")
        effects = [beat for beat in story.get("beats", []) if beat.get("kind") == "friendship"]
        for beat in effects:
            actor = beat.get("actor", "$npc")
            if actor in ("$npc", data.get("internal_name"), exported_npc_id(data)):
                actor = npc_id
            lines.append(f"   Friendship effect: {actor}, {int(beat['amount']):+d} player friendship points")
        for beat in story.get("beats", []):
            if beat.get("kind") != "choice":
                continue
            actor = beat.get("actor", "$npc")
            if actor in ("$npc", data.get("internal_name"), exported_npc_id(data)):
                actor = npc_id
            lines.append(f"   Choice question: {beat['text']}")
            for option in beat["choices"]:
                lines.append(f"   Answer: {option['label']}")
                lines.append(f"     Response from {actor}: {option['text']}")
                lines.append(f"     Effect: {int(option.get('friendship', 0)):+d} player friendship points with {actor}")
        lines.append(f"   Full event key: {resolve(key)}")
        if _text(story.get("test_notes")):
            lines.append(f"   Author's test notes: {story['test_notes'].strip()}")
        lines.append("")
    lines.extend([
        "Keep project, NPC, and event IDs stable after using this pack in a save.",
        "Changing an event's title or order does not create a new in-game event.",
        "Reference: https://stardewvalleywiki.com/Modding:Event_data", "",
    ])
    return "\n".join(lines)


def _portable_artwork(record, filename):
    """The ZIP contains the selected sheet, with its portable source notices."""
    try:
        metadata = artwork_source_metadata(record) if isinstance(record, dict) else {}
    except ValueError as exc:
        raise ExportValidationError([{"level": "error", "field": "artwork.source", "message": str(exc)}]) from exc
    return {"original": filename, "selected": "original", **metadata} if metadata else filename


def _asset_credits(document):
    """Describe source records without copying local filenames or claiming rights."""
    notices = []

    def add(label, record):
        if not isinstance(record, dict):
            return
        metadata = artwork_source_metadata(record)
        if "source" in metadata:
            notices.append((label, metadata["source"]))
        for source in metadata.get("source_history", []):
            notices.append((label + " — previous-sheet source (history only)", source))

    def dialogue_notices(character, label):
        groups = {}
        rows = list(character.get("dialogues", []) if isinstance(character.get("dialogues", []), list) else [])
        life = character.get("life")
        if isinstance(life, dict):
            for kind in ("dialogues", "spouse_dialogue"):
                life_rows = life.get(kind)
                if isinstance(life_rows, list):
                    for row in life_rows:
                        if not isinstance(row, dict):
                            continue
                        filtered = {}
                        if isinstance(row.get("source"), Mapping):
                            filtered["source"] = row["source"]
                        if "source_history" in row:
                            filtered["source_history"] = row["source_history"]
                        if filtered:
                            rows.append(filtered)
        for row in rows:
            if not isinstance(row, dict):
                continue
            metadata = source_metadata(row)
            if "source" in metadata:
                source = metadata["source"]
                key = json.dumps(source, sort_keys=True)
                groups.setdefault(key, [source, 0])[1] += 1
        for source, count in groups.values():
            notices.append((f"{label} ({count} imported entries)", source))

    dialogue_notices(document.get("character", {}), "Dialogue")
    world = document.get("world") or {}
    for index, companion in enumerate(world.get("characters", []), 1):
        dialogue_notices(companion.get("character", {}), f"Supporting character {index} dialogue")
    artwork = document.get("artwork", {})
    for kind in ("portrait", "sprite"):
        add(f"Default {kind}", artwork.get(kind))
    for variant, appearance in artwork.get("variants", {}).items():
        for kind in ("portrait", "sprite"):
            add(f"{variant.title()} {kind}", appearance.get(kind))
    if not notices:
        return None
    lines = ["Imported reference sources", "",
             "These notices record origins, not permission to redistribute or a claim",
             "that the imported material is unchanged. Game content remains owned by",
             "ConcernedApe; modifications may belong to their respective creators.", ""]
    for label, source in notices:
        lines.append(label)
        for field, title in (("asset", "Game asset"), ("source_name", "Source"),
                             ("attribution", "Attribution"), ("creator", "Creator"),
                             ("sha256", "Imported SHA-256")):
            if source.get(field):
                lines.append(f"  {title}: {source[field]}")
        if source.get("source_url") or source.get("url"):
            lines.append("  Reference: " + (source.get("source_url") or source["url"]))
        if source.get("modified_game_possible"):
            lines.append("  This game export may include changes from installed mods.")
        lines.append("")
    return "\n".join(lines)


def _infer_patch_log_name(patch: dict, *, npc_id: str, mod_id: str) -> str:
    """Return a deterministic Content Patcher ``LogName`` with ``[MEETC#TE:<anchor>]``."""
    existing = patch.get("LogName")
    if isinstance(existing, str) and extract_log_name_anchor(existing):
        return existing
    target = str(patch.get("Target") or "").replace("\\", "/")
    action = str(patch.get("Action") or "")
    from_file = str(patch.get("FromFile") or "").replace("\\", "/").lower()
    folded = target.casefold()
    entries = patch.get("Entries") if isinstance(patch.get("Entries"), Mapping) else {}
    when = patch.get("When") if isinstance(patch.get("When"), Mapping) else {}

    def _variant_from_tail(tail: str) -> str:
        tail_cf = tail.casefold()
        for variant in APPEARANCE_VARIANTS:
            if tail_cf.endswith(f"_{variant}") or f"_{variant}/" in tail_cf:
                return variant
        return "default"

    anchor = "home:residence"
    default_label = f"{action} {target}".strip()

    if target == SCALE_UP_TOKEN:
        anchor = "artwork:default:portrait"
        default_label = "HD portrait registration"
    elif "event_outfits/" in from_file or "event_assets/outfits/" in from_file:
        anchor = "story:"
        default_label = "Event outfit portrait" if folded.startswith("portraits/") else "Event outfit sprite"
    elif "event_props/" in from_file or "/eventprops/" in folded:
        anchor = "story:"
        default_label = "Heart event prop"
    elif "event_actors/" in from_file:
        anchor = "story:"
        default_label = "Heart event temporary actor"
    elif "event_maps/" in from_file:
        anchor = "story:"
        default_label = "Cutscene map"
    elif folded.startswith(f"mods/{mod_id.casefold()}/portraits/"):
        variant = _variant_from_tail(target)
        anchor = f"artwork:{variant}:portrait"
        default_label = f"HD portrait cell ({variant})"
    elif folded.startswith("portraits/"):
        variant = _variant_from_tail(target.split("/", 1)[1])
        anchor = f"artwork:{variant}:portrait"
        default_label = f"{variant.title()} portrait sheet" if variant != "default" else "Default portrait sheet"
    elif folded.startswith("characters/dialogue/marriagedialogue"):
        anchor = "dialogue:marriage"
        default_label = "Marriage dialogue"
    elif folded.startswith("characters/dialogue/"):
        if action == "Load":
            anchor = "dialogue:everyday"
            default_label = "Everyday dialogue"
        elif any("year" in str(k).casefold() for k in when):
            anchor = "dialogue:gift"
            default_label = "Birthday gift dialogue"
        elif any(k.startswith(("AcceptGift_", "AcceptBirthdayGift_")) for k in entries):
            anchor = "dialogue:gift"
            default_label = "Custom item gift dialogue"
        elif any(k.startswith(("FlowerDance_", "WinterStar_", "GreenRain", "Resort")) for k in entries):
            anchor = "routine:special:resort" if any(k.startswith("Resort") for k in entries) else "festival:list"
            default_label = "Special day & festival dialogue"
        else:
            anchor = "dialogue:reactions"
            default_label = "Conditional dialogue"
    elif folded.startswith("characters/schedules/") or folded.startswith("strings/schedules/"):
        anchor = "routine:daily"
        default_label = "Schedule dialogue strings" if folded.startswith("strings/") else "Daily schedule"
    elif folded in ("data/animationdescriptions", "strings/animationdescriptions"):
        anchor = "routine:daily"
        default_label = "Schedule animations"
    elif folded.startswith("characters/"):
        variant = _variant_from_tail(target.split("/", 1)[1])
        anchor = f"artwork:{variant}:sprite"
        default_label = f"{variant.title()} sprite sheet" if variant != "default" else "Default sprite sheet"
    elif folded == "data/characters":
        anchor = "social:profile"
        default_label = "Character definition"
    elif folded == "data/npcgifttastes":
        anchor = "gifts:taste:love"
        default_label = "Gift tastes"
    elif folded == "data/engagementdialogue":
        anchor = "dialogue:engagement"
        default_label = "Engagement dialogue"
    elif folded == "data/moviesreactions":
        anchor = "movie:"
        default_label = "Movie reactions"
    elif folded == "data/concessiontastes":
        anchor = "movie:concessions"
        default_label = "Movie concession tastes"
    elif folded == "strings/characters":
        anchor = "movie:invites"
        default_label = "Spouse movie invitation"
    elif folded.startswith("data/festivals/"):
        fid = target.split("/", 2)[2] if target.count("/") >= 2 else ""
        anchor = f"festival:{fid}" if fid and fid.casefold() != "festivaldates" else "festival:list"
        default_label = f"Festival {fid}" if fid else "Festivals"
    elif folded == "data/shops" and any(str(k).startswith("DesertFestival_") for k in entries):
        anchor = "festival:vendor"
        default_label = "Desert Festival vendor booth"
    elif folded == "data/quests":
        anchor = "quest:"
        default_label = "Story quests"
    elif folded == "data/mail":
        anchor = "mail:"
        default_label = "Mailbox letters"
    elif folded == "data/triggeractions":
        anchor = "mail:"
        default_label = "Mail and quest triggers"
    elif folded in ("data/objects", "data/cookingrecipes", "data/craftingrecipes") or (
        folded.startswith("mods/") and folded.endswith("/objects")
    ):
        anchor = "item:"
        default_label = "Custom items & recipes"
    elif folded.startswith("data/events/"):
        anchor = "story:"
        default_label = f"Heart events ({target.split('/', 2)[2]})" if target.count("/") >= 2 else "Heart events"
    elif folded == "data/furniture":
        anchor = "home:catalogue"
        default_label = "Custom home furniture"
    elif folded == "data/locations" or folded.startswith("maps/"):
        if "spouse" in folded or "spouse" in from_file:
            anchor = "home:patio" if "patio" in folded or "patio" in from_file else "home:spouse"
            default_label = "Spouse patio map" if anchor == "home:patio" else "Spouse room map"
        elif "events/" in from_file or "cutscene" in folded:
            anchor = "story:"
            default_label = "Cutscene map"
        else:
            anchor = "home:residence"
            default_label = "Custom home map"
    elif folded.startswith("mods/") and ("events/" in from_file or "/events/" in folded or "/props/" in folded or "/outfits/" in folded):
        anchor = "story:"
        default_label = "Heart event asset"
    elif "interiors" in folded or "interior" in from_file:
        anchor = "home:residence"
        default_label = "Home interior design"

    if isinstance(existing, str) and existing.strip():
        return format_patch_log_name(existing.strip(), anchor)
    return format_log_name(npc_id, default_label, anchor)


def _stamp_patch_log_names(changes: list[dict], *, npc_id: str, mod_id: str) -> list[dict]:
    """Return shallow-copied patches where every patch has a valid ``[MEETC#TE:<anchor>]`` LogName."""
    stamped: list[dict] = []
    for patch in changes:
        if not isinstance(patch, dict):
            continue
        log_name = _infer_patch_log_name(patch, npc_id=npc_id, mod_id=mod_id)
        stamped.append({"LogName": log_name, **{k: v for k, v in patch.items() if k != "LogName"}})
    return stamped


def build_mod_archive(
    data,
    portrait_path: str | PathLike[str] | None = None,
    sprite_path: str | PathLike[str] | None = None,
    *,
    appearances=None,
    world=None,
    project_root=None,
    project_document=None,
    event_assets=None,
) -> bytes:
    """Return a complete ZIP or raise ExportValidationError for known blockers."""
    if world is None and isinstance(project_document, dict):
        world = project_document.get("world")
    if event_assets is None and isinstance(project_document, dict):
        event_assets = project_document.get("event_assets")
    issues = validate_character(
        data, portrait_path, sprite_path,
        appearances=appearances, world=world, project_root=project_root, event_assets=event_assets,
    )
    if portrait_path is None or sprite_path is None or any(issue["level"] == "error" for issue in issues):
        raise ExportValidationError(issues)
    original_data = data
    if project_document is not None:
        try:
            if not isinstance(project_document, dict):
                raise ValueError("The project backup must be an object.")
            json.dumps(project_document, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (TypeError, ValueError, RecursionError):
            raise ExportValidationError([{"level": "error", "field": "project", "message": "The complete project backup must contain valid JSON values."}]) from None
    world_content = compile_world(world, data, project_root) if world is not None else None
    if world is not None:
        data = world_character(data, world)
    internal = data["internal_name"].strip()
    mod_id = exported_mod_id(data)
    npc_id = f"{mod_id}_{internal}"
    has_v2_routine = is_v2_routine(data.get("routine"))
    manifest = {
        "Name": f"{data['name'].strip()} — a MEETC#TE NPC",
        "Author": "MEETC#TE creator",
        "Version": "1.0.0",
        "Description": _text(data.get("tagline")) or f"Meet {data['name'].strip()}, a custom villager.",
        "UniqueID": mod_id,
        "MinimumApiVersion": "4.0.0",
        "ContentPackFor": {"UniqueID": "Pathoschild.ContentPatcher", "MinimumVersion": CONTENT_PATCHER_FORMAT},
        "UpdateKeys": [],
    }
    npc = {
        "DisplayName": data["name"].strip(),
        "BirthSeason": data["season"].strip().lower(), "BirthDay": _integer(data["day"]),
        "Gender": data["gender"] if "gender" in data else _gender(data.get("pronouns")),
        "Age": data.get("age", "adult").strip().title(),
        "Manner": data.get("manners", "neutral").strip().title(),
        "SocialAnxiety": data.get("social_anxiety", "neutral").strip().title(),
        "Optimism": data.get("optimism", "neutral").strip().title(),
        "HomeRegion": "Town", "CanSocialize": "TRUE", "CanReceiveGifts": True,
        "CanBeRomanced": data.get("romanceable", False), "TextureName": npc_id,
        "SpawnIfMissing": True, "CanVisitIsland": "FALSE", "IntroductionsQuest": False,
        "Home": [{"Id": "Default", "Location": data["home_map"].strip(),
                  "Tile": {"X": _integer(data["home_x"]), "Y": _integer(data["home_y"])}, "Direction": "down"}],
    }
    if not has_v2_routine:
        npc["WinterStarParticipant"] = "FALSE"
        npc["FlowerDanceCanDance"] = False
    social_links = parse_social_circle(data.get("relationships"))
    friends_and_family = compile_friends_and_family(social_links, self_npc_ids={internal, npc_id})
    if friends_and_family:
        npc["FriendsAndFamily"] = friends_and_family
    if world_content:
        npc.update(world_content["npc_fields"])
    if data.get("romanceable") and ("kiss_sprite_index" in data or "kiss_sprite_facing_right" in data):
        npc.update(KissSpriteIndex=data.get("kiss_sprite_index", 28),
                   KissSpriteFacingRight=data.get("kiss_sprite_facing_right", True))
    changes = [
        {"LogName": format_log_name(npc_id, "Default portrait sheet", "artwork:default:portrait"), "Action": "Load", "Target": f"Portraits/{npc_id}", "FromFile": "assets/portraits.png"},
        {"LogName": format_log_name(npc_id, "Default sprite sheet", "artwork:default:sprite"), "Action": "Load", "Target": f"Characters/{npc_id}", "FromFile": "assets/sprites.png"},
        {"LogName": format_log_name(npc_id, "Everyday dialogue", "dialogue:everyday"), "Action": "Load", "Target": f"Characters/Dialogue/{npc_id}", "FromFile": "assets/dialogue.json"},
        {"LogName": format_log_name(npc_id, "Daily schedule", "routine:daily"), "Action": "Load", "Target": f"Characters/schedules/{npc_id}", "FromFile": "assets/schedule.json"},
        {"LogName": format_log_name(npc_id, "Character definition", "social:profile"), "Action": "EditData", "Target": "Data/Characters", "Entries": {npc_id: npc}},
    ]
    appearance_files = {}
    appearance_backup = {}
    for variant, sheets in _appearance_sheets(appearances, lambda *_: None).items():
        appearance = {"Id": variant}
        if variant == "beach":
            appearance["IsIslandAttire"] = True
        else:
            appearance["Season"] = variant
        appearance_backup[variant] = {}
        for kind in ("portrait", "sprite"):
            if kind not in sheets:
                continue
            target = f"{'Portraits' if kind == 'portrait' else 'Characters'}/{npc_id}_{variant}"
            filename = f"assets/appearances/{variant}/{kind}s.png"
            appearance[kind.title()] = target
            appearance_files[filename] = sheets[kind]
            appearance_backup[variant][kind] = filename
            changes.append({
                "LogName": format_log_name(npc_id, f"{variant.title()} {kind} sheet", f"artwork:{variant}:{kind}"),
                "Action": "Load",
                "Target": target,
                "FromFile": filename,
            })
        npc.setdefault("Appearance", []).append(appearance)
    if island_visits_enabled(data, appearance_backup):
        npc["CanVisitIsland"] = "TRUE"

    # Track 2: Custom Signature Items & Recipes (MUST precede Gifts, Events, Quests, Mail!)
    custom_items = parse_custom_items(data.get("custom_items"))
    custom_recipes = parse_custom_recipes(data.get("custom_recipes"))
    ready_custom_items = [item for item in custom_items if not item.placeholder]
    if ready_custom_items and project_root is None:
        raise ExportValidationError([{
            "level": "error",
            "field": "custom_items",
            "message": "Custom signature items require a project folder (project_root) to pack assets/objects.png.",
        }])
    try:
        custom_item_patches, custom_item_files = compile_custom_items_patches(
            custom_items,
            custom_recipes,
            npc_id,
            project_root=project_root,
        )
    except CustomItemError as exc:
        raise ExportValidationError([{"level": "error", "field": "custom_items", "message": str(exc)}]) from exc
    changes.extend(custom_item_patches)

    raw_reactions = data.get("gifts", {}).get("reactions")
    custom_reactions = raw_reactions if isinstance(raw_reactions, Mapping) else {}
    custom_gift_overrides: dict[str, list[str]] = {taste: [] for taste in ALL_GIFT_TASTES}
    for item in ready_custom_items:
        if item.gift_taste in custom_gift_overrides:
            custom_gift_overrides[item.gift_taste].append(unqualified_custom_item_id(item.slug))
    tastes = []
    for taste in ALL_GIFT_TASTES:
        # Stardew chooses a whole || branch before processing its dialogue boxes.
        custom = "||".join(_normalize_dialogue(line) for line in reaction_lines(custom_reactions.get(taste, "")))
        reaction = custom or DEFAULT_GIFT_REACTIONS[taste]
        values = data.get("gifts", {}).get(taste, [])
        resolved_ids = [_gift_id(value, custom_items=custom_items) for value in values]
        resolved_ids.extend(custom_gift_overrides[taste])
        tastes.extend((reaction, " ".join(dict.fromkeys(resolved_ids))))
    changes.append({
        "LogName": format_log_name(npc_id, "Gift tastes", "gifts:taste:love"),
        "Action": "EditData",
        "Target": "Data/NPCGiftTastes",
        "Entries": {npc_id: "/".join(tastes) + "/"},
    })
    dialogue, token_dialogues, birthdays, marriage_dialogue = {}, {}, {}, {}
    for entry in data["dialogues"]:
        trigger = entry["trigger"].strip()
        lines = [_normalize_dialogue(line) for line in dialogue_lines(entry)]
        if trigger in (f"patio_{internal}", f"patio_{npc_id}"):
            marriage_dialogue[f"patio_{npc_id}"] = "||".join(lines)
        elif trigger.startswith("AcceptBirthdayGift") and len(lines) > 1:
            birthdays[trigger] = lines
            if "{{" in trigger:
                token_dialogues[trigger] = lines[0]
            else:
                dialogue[trigger] = lines[0]
        elif "{{" in trigger:
            token_dialogues[trigger] = "||".join(lines)
        else:
            dialogue[trigger] = "||".join(lines)
    explicit_dialogue_keys = set(dialogue.keys()) | set(token_dialogues.keys()) | {
        key.replace("{{ModId}}", mod_id) for key in token_dialogues
    }
    if token_dialogues:
        changes.append({
            "LogName": format_log_name(npc_id, "Custom item gift dialogue", "dialogue:gift"),
            "Action": "EditData",
            "Target": f"Characters/Dialogue/{npc_id}",
            "Entries": dict(token_dialogues),
        })
    changes.extend(birthday_patches(npc_id, birthdays))
    if data.get("romanceable"):
        eng0, eng1 = _engagement_lines(data)
        changes.append({
            "LogName": format_log_name(npc_id, "Engagement dialogue", "dialogue:engagement"),
            "Action": "EditData",
            "Target": "Data/EngagementDialogue",
            "Entries": {
                npc_id + "0": eng0,
                npc_id + "1": eng1,
            },
        })

    # Track 2: Movies & Concessions
    movie_tastes = parse_movie_tastes(data.get("movies")) if data.get("movies") is not None else None
    movie_patches: list[dict] = []
    if movie_tastes is not None and not movie_tastes.is_empty:
        try:
            movie_patches = compile_movie_patches(movie_tastes, npc_id, mod_id=mod_id)
        except MovieValidationError as exc:
            raise ExportValidationError(exc.issues) from exc
        changes.extend(movie_patches)

    # Strict Content Patcher 2.x dependency ordering (MF-13):
    # 1. Base character + appearance + custom signature items + custom event asset Load patches
    # 2. World custom location patches (Data/Locations, Maps/..., AddWarps, Load Data/Events/<CustomLoc>)
    # 3. Story EditData patches (Data/Events/<Loc> including Data/Events/Temp & custom locs)
    # 4. Routine/Festivals + Track 2 Quests/Mail/TriggerActions + Life + remaining world patches
    has_v2_ready = any(
        isinstance(ev, dict) and is_v2_event(ev) and ev.get("status") == "ready"
        for ev in (data.get("events") or [])
    )
    v2_pack = None
    if has_v2_ready or event_assets is not None:
        v2_pack = compile_event_pack(
            data,
            event_assets,
            world=world,
            project_root=project_root,
            npc_id=npc_id,
            mod_id=mod_id,
            v2_only=True,
        )
        changes.extend(v2_pack.asset_load_patches)

    if world_content:
        changes.extend(world_content.get("location_patches", world_content["patches"]))

    skipped_pre_files: set[str] = set()
    if v2_pack is not None and v2_pack.pre_story_patches:
        loaded_targets = {
            patch.get("Target")
            for patch in changes
            if isinstance(patch, dict) and patch.get("Action") == "Load"
        }
        for pre_patch in v2_pack.pre_story_patches:
            if pre_patch.get("Target") not in loaded_targets:
                changes.append(pre_patch)
                loaded_targets.add(pre_patch.get("Target"))
            elif isinstance(pre_patch.get("FromFile"), str):
                skipped_pre_files.add(pre_patch["FromFile"])

    merged_story_entries: dict[str, dict[str, str]] = {}
    if v2_pack is not None:
        for patch in v2_pack.event_patches:
            target = patch["Target"]
            merged_story_entries.setdefault(target, {}).update(patch["Entries"])
    has_v1_events = any(not is_v2_event(ev) for ev in (data.get("events") or []))
    if has_v1_events:
        for patch in compile_story(
            data,
            npc_id=npc_id,
            event_assets=event_assets,
            world=world,
            project_root=project_root,
            skip_v2=True,
        ):
            target = patch["Target"]
            merged_story_entries.setdefault(target, {}).update(patch["Entries"])
    story_patches = [
        {
            "LogName": format_log_name(npc_id, f"Heart events ({target.removeprefix('Data/Events/')})", "story:"),
            "Action": "EditData",
            "Target": target,
            "Entries": entries,
        }
        for target, entries in merged_story_entries.items()
    ]
    changes.extend(story_patches)
    compiled_routine = None
    routine_pack = parse_routine(data.get("routine")) if has_v2_routine else None
    if has_v2_routine and routine_pack is not None:
        compiled_routine = compile_routine_pack(
            data,
            routine_pack,
            npc_id=npc_id,
            mod_id=mod_id,
            event_assets=parse_event_assets(event_assets) if event_assets is not None else None,
            appearances=appearance_backup,
        )
        if compiled_routine.npc_fields:
            npc.update(compiled_routine.npc_fields)
        if compiled_routine.dialogue_entries:
            for dk, dv in compiled_routine.dialogue_entries.items():
                if dk not in explicit_dialogue_keys:
                    dialogue[dk] = dv
        changes.extend(compiled_routine.patches)
    if npc.get("CanVisitIsland") == "TRUE":
        dialogue.setdefault("Resort", RESORT_GREETING)

    # Track 2: Quests -> Mail -> TriggerActions
    mail_letters = parse_mail_letters(data.get("mail"))
    story_quests = parse_story_quests(data.get("quests"))
    mail_quest_patches: list[dict] = []
    if mail_letters or story_quests:
        try:
            mail_quest_patches = compile_mail_and_quest_patches(
                mail_letters,
                story_quests,
                npc_id,
                custom_items=custom_items,
                custom_recipes=custom_recipes,
                events=data.get("events") or (),
                character=data,
            )
        except MailQuestError as exc:
            raise ExportValidationError([{"level": "error", "field": "mail", "message": str(exc)}]) from exc
        changes.extend(mail_quest_patches)

    life_source = (
        {**data, "life": {**data["life"], "routines": []}}
        if (has_v2_routine and isinstance(data.get("life"), dict))
        else data
    )
    life_content = compile_life(life_source, npc_id=npc_id)
    changes.extend(life_content["patches"])
    marriage_target = f"Characters/Dialogue/MarriageDialogue{npc_id}"
    if marriage_dialogue:
        changes.append({
            "LogName": format_log_name(npc_id, "Spouse patio dialogue", "dialogue:marriage"),
            "Action": "EditData",
            "Target": marriage_target,
            "Entries": dict(marriage_dialogue),
        })
    marriage_edit_indices = [
        idx for idx, patch in enumerate(changes)
        if isinstance(patch, dict)
        and patch.get("Action") == "EditData"
        and patch.get("Target") == marriage_target
    ]
    if marriage_edit_indices:
        marriage_load_indices = [
            idx for idx, patch in enumerate(changes)
            if isinstance(patch, dict)
            and patch.get("Action") == "Load"
            and patch.get("Target") == marriage_target
        ]
        if marriage_load_indices:
            load_patch = changes.pop(marriage_load_indices[0])
            for extra_idx in reversed(marriage_load_indices[1:]):
                changes.pop(extra_idx)
        else:
            load_patch = {
                "LogName": format_log_name(npc_id, "Marriage dialogue", "dialogue:marriage"),
                "Action": "Load",
                "Target": marriage_target,
                "FromFile": "assets/marriage-dialogue.json",
            }
        first_edit_idx = next(
            idx for idx, patch in enumerate(changes)
            if isinstance(patch, dict)
            and patch.get("Action") == "EditData"
            and patch.get("Target") == marriage_target
        )
        changes.insert(first_edit_idx, load_patch)
        life_content["files"].setdefault("assets/marriage-dialogue.json", {})
    if world_content:
        if "other_patches" in world_content:
            changes.extend(world_content["other_patches"])
        if world_content["dependencies"]:
            manifest["Dependencies"] = world_content["dependencies"]
    if compiled_routine is not None:
        schedule_json = dict(compiled_routine.schedule_entries)
    else:
        route = "/".join(
            f"{_time(stop['time'])} bed"
            if stop["location"].strip().casefold() == "bed"
            else f"{_time(stop['time'])} {stop['location'].strip()} {_integer(stop['x'])} {_integer(stop['y'])} {_facing(stop.get('facing', 'down'))}"
            for stop in data["schedule"]
        )
        schedule_json = {"spring": route}
    files = {
        "manifest.json": manifest,
        "content.json": {"Format": CONTENT_PATCHER_FORMAT, "Changes": changes},
        "assets/dialogue.json": dialogue,
        "assets/schedule.json": schedule_json,
        "project.json": {"format": "meetcute-project", "version": 1, "character": original_data},
        "validation.json": issues,
    }
    if custom_item_files:
        files.update(custom_item_files)
    if compiled_routine is not None:
        files.update(compiled_routine.files)
    if event_assets is not None:
        files["project.json"]["event_assets"] = serialize_event_assets(parse_event_assets(event_assets))
    files.update(life_content["files"])
    if v2_pack is not None:
        for rel_name, payload in v2_pack.asset_files.items():
            if rel_name not in skipped_pre_files:
                files[rel_name] = payload
    if world_content:
        files.update(world_content["files"])
        files["project.json"]["world"] = world_content["world"]
    has_hd = register_portraits(manifest, changes, files, {"assets/portraits.png": portrait_path, **appearance_files})
    files["content.json"]["Changes"] = _stamp_patch_log_names(changes, npc_id=npc_id, mod_id=mod_id)
    repeat_events = story_repeat_events(data, npc_id=npc_id, mod_id=mod_id, event_assets=event_assets)
    if world_content:
        repeat_events.extend(world_content["repeat_events"])
    if repeat_events:
        files["content.json"]["RepeatEvents"] = list(dict.fromkeys(repeat_events))
        dependencies = manifest.setdefault("Dependencies", [])
        existing = next((entry for entry in dependencies if entry["UniqueID"].casefold() == "misscoriel.eventrepeater"), None)
        if existing:
            existing["IsRequired"] = True
            current = _parse_semver(existing.get("MinimumVersion", ""))
            if current is None or _compare_semver(current, _EVENT_REPEATER_MIN_SEMVER) < 0:
                existing["MinimumVersion"] = EVENT_REPEATER_MIN_VERSION
        else:
            dependencies.append({"UniqueID": "misscoriel.eventrepeater", "MinimumVersion": EVENT_REPEATER_MIN_VERSION, "IsRequired": True})
    if appearance_backup:
        files["project.json"]["artwork"] = {
            "portrait": "assets/portraits.png", "sprite": "assets/sprites.png",
            "variants": appearance_backup,
        }
    if project_document is not None:


        backup = copy.deepcopy(project_document)
        backup.update(files["project.json"])
        original_artwork = project_document.get("artwork", {})
        original_artwork = original_artwork if isinstance(original_artwork, dict) else {}
        backup["artwork"] = {
            kind: _portable_artwork(original_artwork.get(kind), filename)
            for kind, filename in (("portrait", "assets/portraits.png"), ("sprite", "assets/sprites.png"))
        }
        if appearance_backup:
            source_variants = original_artwork.get("variants", {})
            source_variants = source_variants if isinstance(source_variants, dict) else {}
            backup["artwork"]["variants"] = {}
            for variant, sheets in appearance_backup.items():
                source_set = source_variants.get(variant, {})
                source_set = source_set if isinstance(source_set, dict) else {}
                backup["artwork"]["variants"][variant] = {
                    kind: _portable_artwork(source_set.get(kind), filename) for kind, filename in sheets.items()
                }
        files["project.json"] = backup
    try:
        credits = _asset_credits(files["project.json"])
    except ValueError as exc:
        raise ExportValidationError([{"level": "error", "field": "source", "message": str(exc)}]) from exc
    world_guide = None
    if world_content and any(world_content["world"].get(key) for key in ("characters", "locations", "dependencies", "spouse_patio")):
        compiled_world = world_content["world"]
        lines = [f"{data['name']} — World playtest guide", "",
                 "This guide describes compiled content; it does not certify an in-game test.",
                 "Install every required dependency from manifest.json before testing.", ""]
        for entry in compiled_world["characters"]:
            companion = world_character(entry["character"], compiled_world, original_data)
            lines.extend([f"Supporting character: {companion['name']} ({exported_npc_id(companion)})",
                          f"  Home: {companion['home_map']} at {companion['home_x']}, {companion['home_y']}",
                          "  Meet them, test dialogue and gifts, then sleep and follow their daily route.", ""])
        for place in compiled_world["locations"]:
            identity = exported_location_id(place, original_data)
            lines.append(f"Place: {place['name']} ({identity})")
            if place["spouse_room"]:
                lines.extend([f"  Farmhouse spouse-room section: {place['room_x']}, {place['room_y']} (6×9)",
                              "  Marry the primary character on a test save; inspect the room and its boundaries."])
            else:
                entrance = place["entrance"]
                source = next((exported_location_id(item, original_data) for item in compiled_world["locations"]
                               if item["internal_name"] == entrance["map"]), entrance["map"])
                lines.extend([f"  Enter from {source} tile {entrance['x']}, {entrance['y']}.",
                              f"  Arrive inside at {place['entry_x']}, {place['entry_y']}.",
                              f"  Exit from {place['exit_x']}, {place['exit_y']} to {source} tile {entrance['arrival_x']}, {entrance['arrival_y']}.",
                              "  Test both warps, collision, tile actions, event staging, and NPC pathfinding."])
            lines.append("")
        if compiled_world.get("spouse_patio") is not None:
            lines.extend(["Spouse patio (4×4, behind the farmhouse)",
                          "  Marry the primary character on a test save and check the patio in each season,",
                          "  where they stand, and their patio animation.", ""])
        lines.extend(["For enabled daily-life content, test each matching season, weather, weekday,",
                      "relationship, house-upgrade, and completed-event condition. Check routines",
                      "after sleeping and compare overlapping rules in their displayed order.",
                      "Inspect SMAPI logs. Keep project, NPC, and map identities stable after release.", ""])
        world_guide = "\n".join(lines)
    hd_note = (
        f"HD portraits require Scale Up Unofficial {SCALE_UP_MIN_VERSION}+ by Arborsm.\n"
        f"Install it in Mods alongside Content Patcher before playing.\n{SCALE_UP_URL}\n\n"
        if has_hd else ""
    )
    anim_count = len(compiled_routine.animation_descriptions) if compiled_routine is not None else 0
    anim_sentence = (
        f"Includes {anim_count} schedule/sleep animation description{'s' if anim_count != 1 else ''} in Data/animationDescriptions."
        if anim_count
        else "Sleep animations require separate setup."
    )
    attending_festivals = [
        ACTIVE_FESTIVAL_BY_ID[fid].name if fid in ACTIVE_FESTIVAL_BY_ID else fid
        for fid, entry in (routine_pack.festivals.items() if routine_pack is not None else ())
        if entry.attends
    ]
    if attending_festivals:
        festival_sentence = (
            f"Active festival participation is enabled for {len(attending_festivals)} "
            f"festival{'s' if len(attending_festivals) != 1 else ''}: {', '.join(attending_festivals)}."
        )
    else:
        festival_sentence = "Festival participation is disabled."
    social_sentence = (
        f"Social circle exports {len(friends_and_family)} villager{'s' if len(friends_and_family) != 1 else ''} "
        f"to Data/Characters (FriendsAndFamily)."
        if friends_and_family
        else "Relationship arcs use linked events and player friendship effects, not custom NPC family data."
    )
    track2_clauses: list[str] = []
    if movie_patches and movie_tastes is not None:
        track2_clauses.append(
            f"Movies & concessions ({len(movie_tastes.reactions)} reaction rule{'s' if len(movie_tastes.reactions) != 1 else ''})"
        )
    enabled_mail_count = sum(1 for letter in mail_letters if letter.enabled)
    enabled_quest_count = sum(1 for quest in story_quests if quest.enabled)
    if enabled_mail_count or enabled_quest_count:
        track2_clauses.append(
            f"Mailbox & quests ({enabled_mail_count} letter{'s' if enabled_mail_count != 1 else ''}, "
            f"{enabled_quest_count} quest{'s' if enabled_quest_count != 1 else ''})"
        )
    exported_recipe_count = sum(
        1 for r in custom_recipes
        if not any(i.placeholder and r.item_id in (i.id, i.slug) for i in custom_items)
    )
    if ready_custom_items or exported_recipe_count:
        track2_clauses.append(
            f"Custom signature items & recipes ({len(ready_custom_items)} item{'s' if len(ready_custom_items) != 1 else ''}, "
            f"{exported_recipe_count} recipe{'s' if exported_recipe_count != 1 else ''})"
        )
    if friends_and_family:
        track2_clauses.append(
            f"Social circle ({len(friends_and_family)} FriendsAndFamily link{'s' if len(friends_and_family) != 1 else ''})"
        )
    track2_summary = (
        "Included valley systems: " + "; ".join(track2_clauses) + ".\n"
        if track2_clauses else ""
    )
    readme = f"""{data['name']} — MEETC#TE NPC pack

Target: Stardew Valley 1.6, SMAPI 4+, Content Patcher {CONTENT_PATCHER_FORMAT}+.
NPC internal name: {npc_id}

{hd_note}Install SMAPI, Content Patcher, and the required dependencies in manifest.json,
then extract this folder into your Mods folder.
Run the game through SMAPI. Test on a backed-up save, meet the NPC at the home
map and tile, and sleep once before checking the next day's full schedule.
Review SMAPI's log for warnings and test dialogue, gifts, birthday, pathfinding,
and (if enabled) romance in-game. This pack has not been tested in-game by MEETC#TE.

The supplied PNGs are included unchanged. Sheet dimensions do not verify frame
content. Portraits use six standard emotions first; sprites need the standard
walking frames and, for romance, kissing/wedding frames. No game art is bundled.

The default daily schedule covers every season and weather. Enabled daily-life
rules add conditional conversations, routes, and spouse dialogue. Ready story scenes are
exported as playable event scripts; if present, STORY_TESTING.txt lists their
triggers, event IDs, answer outcomes, repeat rules, and relationship arcs for
in-game verification. Daily scenes require Event Repeater 6.5.8 or later. Ideas,
outlines, relationship descriptions, biography, activity descriptions, and
appearance palette remain authoring notes in project.json. {social_sentence}
The game gender is the selected Male, Female, or Undefined value. Legacy data
without a gender field uses he/him for Male, she/her for Female, and Undefined
otherwise. Original pronouns are preserved in project.json. Unlisted gifts follow
the game's universal tastes. Gift replies rotate weekly and birthday replies
rotate yearly. Test alternatives in different weeks or on successive birthdays.

Romance uses the game's courtship and marriage systems, kiss frame {npc.get('KissSpriteIndex', 28)},
and generic spouse dialogue wherever authored lines do not apply. A supplied
spouse-room section replaces the default room. Supporting cast and supplied maps
are included when authored; WORLD_TESTING.txt records their identities and entrances.
{anim_sentence} {festival_sentence}
{track2_summary}Island resort visits are {'enabled once the resort opens' if npc['CanVisitIsland'] == 'TRUE' else 'disabled'}.
Beach artwork is specific to the resort. project.json is an authoring
backup. Desktop exports can reopen it after extracting the complete pack folder;
they retain the creator plan, test records, and selected artwork and map references.

Before publishing, edit manifest.json Author and Description and add UpdateKeys
if needed. Keep UniqueID and the NPC internal name stable for save compatibility.

MEETC#TE output permission notice
Copyright (c) 2026 the MEETC#TE copyright holder.

You may use, copy, modify, and distribute MEETC#TE-owned template material
intentionally included in this export as part of free Stardew Valley NPC packs
and modified versions of those packs, without separate permission. Recipients
receive the same permission subject to these terms. Retain this output-permission
notice with the pack. Credit to MEETC#TE is appreciated but optional;
third-party credit requirements still apply.

Packs containing MEETC#TE-owned material may not be sold, paywalled, require
payment or a subscription for access, or earn Donation Points. This permission
does not authorize distributing the MEETC#TE editor, its source code, its
executable, or a separate template library, or converting MEETC#TE-owned
material for use in other games.

NPC packs may appear in Stardew Valley gameplay videos, recordings, and
livestreams, including monetized content. Advertising revenue, channel
subscriptions, viewer tips, and sponsorship of that gameplay content are
permitted without separate MEETC#TE permission. This exception does not permit
charging for covered downloads or earning Donation Points from mod files.

MEETC#TE claims no ownership of uploaded artwork, authored dialogue,
character data, or other original user content merely because it was used.
These restrictions cover MEETC#TE and its material, not independent rights
in original user content used outside MEETC#TE. You must have the necessary
rights in artwork, music, mods, and other third-party material. Their own
licenses and credit requirements continue to apply.

MEETC#TE is a free, unofficial community tool for Stardew Valley, a game
developed by ConcernedApe (Eric Barone). MEETC#TE is not affiliated with, sponsored by,
or endorsed by ConcernedApe or ConcernedApe LLC. Stardew Valley, its original
content, and its trademarks remain the property of their respective rights
holders. MEETC#TE grants no rights in those third-party works or marks.
These are MEETC#TE's own terms, not a general policy on all Stardew Valley mods.

Full MEETC#TE Source-Available License 1.1:
See LICENSE accompanying the MEETC#TE source distribution.

References:
https://github.com/Pathoschild/StardewMods/blob/stable/ContentPatcher/docs/author-guide.md
https://stardewvalleywiki.com/Modding:NPC_data
https://stardewvalleywiki.com/Modding:Schedule_data
https://stardewvalleywiki.com/Modding:Gift_taste_data
https://stardewvalleywiki.com/Modding:Dialogue
https://stardewvalleywiki.com/Modding:Event_data
"""
    buffer = io.BytesIO()
    folder = f"[CP] {internal}"
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, value in files.items():
            archive.writestr(f"{folder}/{name}", value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False, indent=2) + "\n")
        archive.writestr(f"{folder}/README.txt", readme)
        if credits:
            archive.writestr(f"{folder}/CREDITS.txt", credits)
        story_guides = [_story_test_guide(data, story_patches, mod_id, npc_id)] if story_patches else []
        if world_content:
            story_guides.extend(world_content["story_guides"])
        if story_guides:
            archive.writestr(f"{folder}/STORY_TESTING.txt", "\n\n".join(story_guides))
        if world_guide:
            archive.writestr(f"{folder}/WORLD_TESTING.txt", world_guide)
        archive.write(portrait_path, f"{folder}/assets/portraits.png")
        archive.write(sprite_path, f"{folder}/assets/sprites.png")
        for filename, path in appearance_files.items():
            archive.write(path, f"{folder}/{filename}")
    return buffer.getvalue()
