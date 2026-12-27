"""Five slim, flat, provider-safe Track 2/3 tools for MEETC#TE AI Designer.

Tools:
1. ``manage_movies_and_social``: Movie Theater reactions, concession tastes,
   invite/reject dialogue, and ``FriendsAndFamily`` social circle links.
2. ``manage_festivals``: Active festival Y1/Y2 spots & dialogue (with live
   ``map_geometry`` walkability, crowd, Flower Dance ``warpFarmers``, and Winter
   Star walkway checks) plus Flower Dance, Winter Star, Green Rain, Ginger
   Island Resort, and passive festival dialogue in v2 ``character["routine"]``.
3. ``manage_mail_and_quests``: ``MailLetter`` (``Data/mail`` + ``Data/TriggerActions``)
   and ``StoryQuest`` (``Data/Quests``, excluding broken ``Fishing``).
4. ``manage_custom_items``: 16×16 ``CustomItem`` signature objects, ``CustomRecipe``
   cooking/crafting recipes, gift taste & reaction wiring, and artwork handoff receipts.
5. ``audit_character_voice`` (read-only): Cross-tab voice, coverage, portrait, and
   link-integrity audit across all 8 authored domains.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import re
from types import SimpleNamespace
from typing import Any
import uuid

from meetcute_core.artwork import ArtworkValidationError, inspect_artwork, portrait_scale
from meetcute_core.custom_items import (
    CRAFTING_STATIONS,
    GIFT_TASTE_CHOICES,
    RECIPE_KINDS,
    RECIPE_UNLOCK_MODES,
    VALID_OBJECT_TYPES,
    CustomItem,
    CustomItemBuffs,
    CustomItemError,
    CustomRecipe,
    parse_buff_attribute_token,
    parse_custom_items,
    parse_custom_recipes,
    qualified_custom_item_id,
    recipe_key_for,
    serialize_custom_items,
    serialize_custom_recipes,
    unqualified_custom_item_id,
    validate_custom_items_and_recipes,
)
from meetcute_core.dialogue_keys import build_trigger
from meetcute_core.event_assets import EventAssetError, EventAssetPack, parse_event_assets
from meetcute_core.gift_reactions import dialogue_lines, reaction_lines
from meetcute_core.life import COLLECTIONS, normalize_life
from meetcute_core.mail_quests import (
    MAIL_ATTACHMENT_KINDS,
    MAIL_BACKGROUNDS,
    MAIL_RELATIONSHIPS,
    MAIL_SEASONS,
    MAIL_TEXT_COLORS,
    MAIL_TRIGGER_KINDS,
    QUEST_START_MODES,
    VALID_QUEST_TYPES,
    MailAttachment,
    MailLetter,
    MailTrigger,
    StoryQuest,
    parse_mail_letters,
    parse_story_quests,
    serialize_mail_letters,
    serialize_story_quests,
    validate_mail_and_quests,
)
from meetcute_core.map_geometry import MapGeometryError, resolve_map_geometry, validate_coordinates
from meetcute_core.movies_festivals import (
    MOVIE_RESPONSES,
    MOVIE_TIER_FALLBACK_TAGS,
    VANILLA_MOVIES,
    ConcessionTastes,
    MovieReactionRule,
    MovieResponseLine,
    MovieSpecialResponses,
    MovieTastes,
    load_movie_catalog,
    parse_movie_tastes,
    serialize_movie_tastes,
    validate_movie_tastes,
)
from meetcute_core.projects import ProjectError, project_path, resolve_artwork
from meetcute_core.routine import (
    ACTIVE_FESTIVAL_BY_ID,
    ACTIVE_FESTIVAL_DEFS,
    FACINGS,
    PASSIVE_FESTIVAL_DEFS,
    ActiveFestivalEntry,
    FestivalSpot,
    FestivalStagingAction,
    FestivalYearPlan,
    SpecialDaysPlan,
    is_v2_routine,
    parse_routine,
    serialize_routine,
)
from meetcute_core.routine_migration import migrate_character_to_routine
from meetcute_core.routine_sim import WINTER_STAR_CUTSCENE_WALKWAY
from meetcute_core.social_circle import (
    SocialLink,
    compile_friends_and_family,
    normalize_game_relation,
    parse_social_circle,
    resolve_social_npc_id,
    serialize_social_circle,
    validate_social_circle,
)
from meetcute_core.story import exported_mod_id, is_v2_event, parse_event
from meetcute_core.story_compiler import validate_event
from meetcute_core.story_migration import migrate_v1_event_to_v2
from meetcute_core.vanilla_routine import load_festival_crowd
from meetcute_core.xnb_preview import XnbError

from ..context import build_studio_anchor
from ..providers import ToolSpec
from . import ToolContext, ToolError, ToolOutcome
from .dialogue import check_text, provenance_source


# Verified live from Stardew Valley 1.6.15 Data/Festivals/spring24.xnb `mainEvent`:
# `warpFarmers 14 30 0 3 22 1 3 26 1 7 31 0 12 31 0 18 31 0 25 29 3 right 24 25 3`
FLOWER_DANCE_WARP_FARMERS_TILES: frozenset[tuple[int, int]] = frozenset({
    (14, 30),
    (3, 22),
    (3, 26),
    (7, 31),
    (12, 31),
    (18, 31),
    (25, 29),
    (24, 25),
})

_ACTIVE_FESTIVAL_IDS = tuple(item.id for item in ACTIVE_FESTIVAL_DEFS)
_PASSIVE_FESTIVAL_PREFIXES = tuple(item.id for item in PASSIVE_FESTIVAL_DEFS)
_GIFT_TASTE_BUCKETS = ("love", "like", "dislike", "hate", "neutral")
_PORTRAIT_IDX_RE = re.compile(r"\$(\d+)(?!\d)")
_CUSTOM_ITEM_SLUG_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}\Z")
_DEFAULT_INTRO = "Hello! It's lovely to meet you.$h"
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_AUDIT_FOCUS = ("all", "dialogue", "gifts", "events", "movies", "festivals", "mail_quests", "items_social")

# Reserved vanilla Stardew Valley 1.6.15 Data/Festivals/* cutscene script & control keys.
# Writing NPC dialogue into these keys overwrites vanilla scripts and soft-locks festivals.
RESERVED_FESTIVAL_SCRIPT_KEYS: frozenset[str] = frozenset({
    "name",
    "conditions",
    "shop",
    "shop_y2",
    "showmessage",
    "set-up",
    "set-up_y2",
    "set-up_additionalcharacters",
    "set-up_additionalcharacters_y2",
    "mainevent",
    "mainevent_y2",
    "main-event",
    "main-event_y2",
    "mainevent_additionalcharacters",
    "mainevent_additionalcharacters_y2",
    "main-event_additionalcharacters",
    "main-event_additionalcharacters_y2",
    "afteregghunt",
    "afteregghunt_y2",
    "abbywin",
    "abbywin_y2",
    "aftericefishing",
    "aftericefishing_y2",
    "dickwin",
    "dickwin_y2",
    "otherplayerwin",
    "otherplayerwin_y2",
    "afterluausoup",
    "afterluausoup_y2",
    "secretsanta",
    "secretsanta_y2",
    *(f"governorreaction{i}" for i in range(7)),
})

_FESTIVAL_DAY_AFTER_KEYS: dict[str, str] = {
    "spring13": "spring_14",
    "spring24": "spring_25",
    "summer11": "summer_12",
    "summer28": "fall_1",
    "fall16": "fall_17",
    "fall27": "fall_28",
    "winter8": "winter_9",
    "winter25": "winter_26",
}


# === Compact Strict Schema Builders ===

def _obj(properties: dict[str, Any], description: str = "") -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }
    if description:
        schema["description"] = description
    return schema


def _s(description: str = "") -> dict[str, Any]:
    d: dict[str, Any] = {"type": ["string", "null"]}
    if description:
        d["description"] = description
    return d


def _i(description: str = "") -> dict[str, Any]:
    d: dict[str, Any] = {"type": ["integer", "null"]}
    if description:
        d["description"] = description
    return d


def _b(description: str = "") -> dict[str, Any]:
    d: dict[str, Any] = {"type": ["boolean", "null"]}
    if description:
        d["description"] = description
    return d


def _en(choices, description: str = "", *, kind: str = "string") -> dict[str, Any]:
    d: dict[str, Any] = {"anyOf": [{"type": kind, "enum": list(choices)}, {"type": "null"}]}
    if description:
        d["description"] = description
    return d


def _arr(item_schema: dict[str, Any], description: str = "") -> dict[str, Any]:
    d: dict[str, Any] = {"anyOf": [{"type": "array", "items": item_schema}, {"type": "null"}]}
    if description:
        d["description"] = description
    return d


def _str_arr(description: str = "") -> dict[str, Any]:
    return _arr({"type": "string"}, description)


def _safe_anchor(scheme: str, *parts: str | int) -> str:
    try:
        return build_studio_anchor(scheme, *parts)  # type: ignore[arg-type]
    except ValueError:
        return build_studio_anchor(scheme)  # type: ignore[arg-type]


# === Tool 1: manage_movies_and_social ===

MOVIES_SOCIAL_SPEC = ToolSpec(
    "manage_movies_and_social",
    "Configure Movie Theater reactions (tag=movie ID/genre/'*'/tier love|like|dislike|seen_*, response, "
    "before/during/after lines, '/...' script, ResponsePoint cue, whitelist), concession tastes "
    "(loved/liked/disliked snack names or tags), invite/spouse/reject dialogue, and FriendsAndFamily "
    "social circle links (auto-normalizing Stardew's 'my {0}' grammar; '' means plain friend).",
    _obj({
        "invite_dialogue": _s(),
        "spouse_invite_dialogue": _s(),
        "reject_movie_dialogue": _s(),
        "movie_reactions": _arr(
            _obj({
                "tag": {"type": "string"},
                "response": _en(MOVIE_RESPONSES),
                "before_text": _s(),
                "during_text": _s(),
                "during_script": _s(),
                "during_response_point": _s(),
                "after_text": _s(),
                "whitelist": _str_arr(),
                "remove": _b(),
            }),
        ),
        "concessions": {
            "anyOf": [
                _obj({"loved": _str_arr(), "liked": _str_arr(), "disliked": _str_arr()}),
                {"type": "null"},
            ],
        },
        "social_links": _arr(
            _obj({
                "npc_id": {"type": "string"},
                "relation_label": _s(),
                "game_relation": _s(),
                "notes": _s(),
                "export_to_game": _b(),
                "remove": _b(),
            }),
        ),
    }),
)


def _line_or_none(text: str | None, script: str | None = None, rp: str | None = None) -> MovieResponseLine | None:
    t = (text or "").strip()
    s = (script or "").strip()
    r = (rp or "").strip()
    if s and not s.startswith("/"):
        s = "/" + s
    if not (t or s or r):
        return None
    return MovieResponseLine(text=t, script=s, response_point=r)


def _sync_movie_invite_dialogue(character: dict[str, Any], invite_text: str) -> None:
    rows = character.get("dialogues")
    if not isinstance(rows, list):
        return
    for row in rows:
        if isinstance(row, dict) and str(row.get("trigger", "")).strip() == "MovieInvitation":
            row["text"] = invite_text


def manage_movies_and_social(document: dict[str, Any], input: dict[str, Any], context: ToolContext) -> ToolOutcome:
    character = document["character"]
    has_movie_edit = any(
        input.get(k) is not None
        for k in ("invite_dialogue", "spouse_invite_dialogue", "reject_movie_dialogue", "movie_reactions", "concessions")
    )
    has_social_edit = input.get("social_links") is not None
    if not has_movie_edit and not has_social_edit:
        raise ToolError("Provide movie fields, concessions, or social_links to update.")

    notes: list[str] = []
    warnings: list[str] = []
    movie_anchor: str = ""
    social_anchor: str = ""
    detail_parts: list[str] = []

    if has_movie_edit:
        tastes = parse_movie_tastes(character.get("movies"))
        invite = tastes.invite_dialogue
        spouse_invite = tastes.spouse_invite_dialogue
        reject_dlg = tastes.reject_movie_dialogue

        invite_anchor = ""
        reaction_anchor = ""
        concessions_anchor = ""

        for field_name, attr_name in (
            ("invite_dialogue", "invite"),
            ("spouse_invite_dialogue", "spouse"),
            ("reject_movie_dialogue", "reject"),
        ):
            val = input.get(field_name)
            if val is not None:
                if not isinstance(val, str):
                    raise ToolError(f"{field_name} must be text or null.")
                cleaned = val.strip()
                if attr_name == "invite":
                    invite = cleaned
                    _sync_movie_invite_dialogue(character, cleaned)
                elif attr_name == "spouse":
                    spouse_invite = cleaned
                else:
                    reject_dlg = cleaned
                if not invite_anchor:
                    invite_anchor = _safe_anchor("movie", "invites")

        reactions = list(tastes.reactions)
        raw_rx = input.get("movie_reactions")
        rx_written = 0
        rx_removed = 0
        if raw_rx is not None:
            if not isinstance(raw_rx, list):
                raise ToolError("movie_reactions must be a list or null.")
            for idx, entry in enumerate(raw_rx, start=1):
                if not isinstance(entry, dict):
                    raise ToolError(f"movie_reactions[{idx}] must be an object.")
                tag = str(entry.get("tag") or "").strip()
                if not tag:
                    raise ToolError(f"movie_reactions[{idx}] needs a nonempty tag.")
                raw_wl = entry.get("whitelist")
                wl: tuple[str, ...] = ()
                if raw_wl is not None:
                    if not isinstance(raw_wl, list) or any(not isinstance(w, str) for w in raw_wl):
                        raise ToolError(f"movie_reactions[{idx}].whitelist must be a list of NPC IDs.")
                    wl = tuple(w.strip() for w in raw_wl if w.strip())
                dedupe_key = (tag, tuple(sorted(wl)))
                existing_idx = next(
                    (i for i, r in enumerate(reactions) if (r.tag.strip(), tuple(sorted(w.strip() for w in r.whitelist if w.strip()))) == dedupe_key),
                    None,
                )
                if entry.get("remove") is True:
                    if existing_idx is None:
                        raise ToolError(f"No movie reaction matches tag '{tag}' to remove.")
                    reactions.pop(existing_idx)
                    rx_removed += 1
                    continue

                raw_resp = entry.get("response")
                if tag in MOVIE_TIER_FALLBACK_TAGS:
                    resp = "like"
                    if raw_resp is not None and raw_resp != "like":
                        notes.append(f"Normalized fallback tier '{tag}' response to 'like' per Stardew 1.6.15 convention.")
                else:
                    resp = str(raw_resp or (reactions[existing_idx].response if existing_idx is not None else "like"))
                    if resp not in MOVIE_RESPONSES:
                        raise ToolError(f"movie_reactions[{idx}]: choose response from {', '.join(MOVIE_RESPONSES)}.")

                existing_rule = reactions[existing_idx] if existing_idx is not None else None
                before = (
                    _line_or_none(entry["before_text"])
                    if entry.get("before_text") is not None
                    else (existing_rule.before_movie if existing_rule else None)
                )
                if any(entry.get(k) is not None for k in ("during_text", "during_script", "during_response_point")):
                    prev_d = existing_rule.during_movie if existing_rule else None
                    during = _line_or_none(
                        entry["during_text"] if entry.get("during_text") is not None else (prev_d.text if prev_d else ""),
                        entry["during_script"] if entry.get("during_script") is not None else (prev_d.script if prev_d else ""),
                        entry["during_response_point"] if entry.get("during_response_point") is not None else (prev_d.response_point if prev_d else ""),
                    )
                else:
                    during = existing_rule.during_movie if existing_rule else None
                after = (
                    _line_or_none(entry["after_text"])
                    if entry.get("after_text") is not None
                    else (existing_rule.after_movie if existing_rule else None)
                )

                rule_id = existing_rule.id if (existing_rule and existing_rule.id) else f"reaction_{re.sub(r'[^A-Za-z0-9_]+', '_', tag).strip('_') or uuid.uuid4().hex[:8]}"
                updated_rule = MovieReactionRule(
                    id=rule_id,
                    tag=tag,
                    response=resp,  # type: ignore[arg-type]
                    whitelist=wl,
                    special_responses=MovieSpecialResponses(
                        before_movie=before,
                        during_movie=during,
                        after_movie=after,
                    ),
                    extra=existing_rule.extra if existing_rule else {},
                )
                if existing_idx is not None:
                    reactions[existing_idx] = updated_rule
                else:
                    reactions.append(updated_rule)
                rx_written += 1
                if not reaction_anchor:
                    reaction_anchor = _safe_anchor("movie", "film", tag)

        concessions = tastes.concessions
        raw_conc = input.get("concessions")
        if raw_conc is not None:
            if not isinstance(raw_conc, dict):
                raise ToolError("concessions must be an object or null.")
            def _clean_bucket(field_k: str, fallback: tuple[str, ...]) -> tuple[str, ...]:
                raw_val = raw_conc.get(field_k)
                if raw_val is None:
                    return fallback
                if not isinstance(raw_val, list) or any(not isinstance(x, str) for x in raw_val):
                    raise ToolError(f"concessions.{field_k} must be a list of strings.")
                return tuple(dict.fromkeys(x.strip() for x in raw_val if x.strip()))

            concessions = ConcessionTastes(
                loved=_clean_bucket("loved", concessions.loved),
                liked=_clean_bucket("liked", concessions.liked),
                disliked=_clean_bucket("disliked", concessions.disliked),
                extra=concessions.extra,
            )
            concessions_anchor = _safe_anchor("movie", "concessions")

        movie_anchor = reaction_anchor or concessions_anchor or invite_anchor or _safe_anchor("movie")

        updated_tastes = MovieTastes(
            version=1,
            invite_dialogue=invite,
            spouse_invite_dialogue=spouse_invite,
            reject_movie_dialogue=reject_dlg,
            reactions=tuple(reactions),
            concessions=concessions,
            reject_dialogues=dict(tastes.reject_dialogues),
            extra=dict(tastes.extra),
        )
        catalog = load_movie_catalog(context.game_root)
        movie_issues = validate_movie_tastes(updated_tastes, catalog=catalog)
        movie_errors = [i["message"] for i in movie_issues if i["level"] == "error"]
        if movie_errors:
            raise ToolError("; ".join(movie_errors))
        warnings.extend(i["message"] for i in movie_issues if i["level"] == "warning")
        character["movies"] = serialize_movie_tastes(updated_tastes)

        if rx_written:
            detail_parts.append(f"{rx_written} movie reaction{'' if rx_written == 1 else 's'}")
        if rx_removed:
            detail_parts.append(f"{rx_removed} removed")
        if raw_conc is not None:
            detail_parts.append("concessions updated")
        if any(input.get(k) is not None for k in ("invite_dialogue", "spouse_invite_dialogue", "reject_movie_dialogue")):
            detail_parts.append("movie dialogue updated")
        if not movie_anchor:
            movie_anchor = _safe_anchor("movie")

    if has_social_edit:
        raw_links = input.get("social_links")
        if not isinstance(raw_links, list) or not raw_links:
            raise ToolError("social_links must be a nonempty list when provided.")
        links = list(parse_social_circle(character.get("relationships")))
        self_ids = {str(character.get("internal_name") or "").strip()} - {""}
        s_written = 0
        s_removed = 0
        for idx, entry in enumerate(raw_links, start=1):
            if not isinstance(entry, dict):
                raise ToolError(f"social_links[{idx}] must be an object.")
            npc_id = str(entry.get("npc_id") or "").strip()
            if not npc_id:
                raise ToolError(f"social_links[{idx}] needs a nonempty npc_id.")
            existing_idx = next(
                (i for i, lk in enumerate(links) if resolve_social_npc_id(lk).casefold() == npc_id.casefold() or lk.name.strip().casefold() == npc_id.casefold()),
                None,
            )
            if entry.get("remove") is True:
                if existing_idx is None:
                    raise ToolError(f"No social link found for '{npc_id}' to remove.")
                links.pop(existing_idx)
                s_removed += 1
                continue

            export_flag = entry.get("export_to_game")
            existing_link = links[existing_idx] if existing_idx is not None else None
            effective_export = export_flag if type(export_flag) is bool else (existing_link.export_to_game if existing_link else True)

            if effective_export and (npc_id.casefold() == "farmer" or npc_id in self_ids):
                raise ToolError(f"Cannot export '{npc_id}' in Data/Characters FriendsAndFamily.")

            raw_rel = entry.get("game_relation")
            if raw_rel is not None:
                if not isinstance(raw_rel, str):
                    raise ToolError(f"social_links[{idx}].game_relation must be text or null.")
                norm_rel = normalize_game_relation(raw_rel)
                if raw_rel.strip().lower().startswith("my ") or raw_rel.strip().lower() in ("friend", "friends"):
                    notes.append(
                        f"Normalized game_relation for {npc_id} from {raw_rel!r} to {norm_rel!r} "
                        "(Stardew inserts 'my {0}' automatically; blank means plain friend)."
                    )
            elif existing_link is not None:
                norm_rel = normalize_game_relation(existing_link.game_relation)
            else:
                norm_rel = ""

            relation_label = (
                entry["relation_label"].strip()
                if isinstance(entry.get("relation_label"), str) and entry["relation_label"].strip()
                else (existing_link.relation if existing_link else (norm_rel.title() if norm_rel else "Friend"))
            )
            desc = (
                entry["notes"].strip()
                if isinstance(entry.get("notes"), str)
                else (existing_link.description if existing_link else "")
            )

            updated_link = SocialLink(
                id=existing_link.id if (existing_link and existing_link.id) else str(uuid.uuid4()),
                name=npc_id,
                relation=relation_label,
                game_relation=norm_rel,
                export_to_game=effective_export,
                description=desc,
                story=existing_link.story if existing_link else {},
                extra=existing_link.extra if existing_link else {},
            )
            if existing_idx is not None:
                links[existing_idx] = updated_link
            else:
                links.append(updated_link)
            s_written += 1
            if not social_anchor:
                social_anchor = _safe_anchor("social", npc_id)

        social_issues = validate_social_circle(links, self_npc_ids=self_ids)
        social_errors = [i["message"] for i in social_issues if i["level"] == "error"]
        if social_errors:
            raise ToolError("; ".join(social_errors))
        warnings.extend(i["message"] for i in social_issues if i["level"] == "warning")
        character["relationships"] = serialize_social_circle(links)

        if s_written:
            detail_parts.append(f"{s_written} social link{'' if s_written == 1 else 's'}")
        if s_removed:
            detail_parts.append(f"{s_removed} social link{'' if s_removed == 1 else 's'} removed")
        if not social_anchor:
            social_anchor = _safe_anchor("social")

    detail = " · ".join(detail_parts) or "Updated movies and social circle"
    if has_movie_edit:
        receipt = {
            "section": "dialogue",
            "title": "Updated Movies & social circle" if has_social_edit else "Updated Movie tastes",
            "detail": detail,
            "anchor": movie_anchor,
        }
    else:
        receipt = {
            "section": "identity",
            "title": "Updated Social circle",
            "detail": detail,
            "anchor": social_anchor,
        }

    msg_lines = [f"Done. {detail}."]
    msg_lines.extend(notes)
    msg_lines.extend(f"Warning: {w}" for w in warnings)
    return ToolOutcome(document, receipt, "\n".join(msg_lines))


# === Tool 2: manage_festivals ===

FESTIVALS_SPEC = ToolSpec(
    "manage_festivals",
    "Configure active festival Y1/Y2 spots (year 1 or 2, setup_x/y/facing, main_x/y/facing, staging_frame "
    "-1 clears, dialogue/spouse_dialogue/roommate_dialogue/post_event_key+post_event_dialogue) in v2 "
    "character.routine with live map_geometry walkability, vanilla crowd, Flower Dance warpFarmers, and "
    "Winter Star walkway checks; plus flower_dance_can_dance, winter_star_participant, winter_star_gifts, "
    "can_visit_island, and special_dialogues (FlowerDance_*, WinterStar_*, GreenRain*, Resort*, patio, "
    "NightMarket*, DesertFestival*, TroutDerby*, SquidFest*; null/'' clears).",
    _obj({
        "active_festivals": _arr(
            _obj({
                "festival_id": {"type": "string", "enum": list(_ACTIVE_FESTIVAL_IDS)},
                "attends": _b(),
                "year": _en([1, 2], kind="integer"),
                "setup_x": _i(),
                "setup_y": _i(),
                "setup_facing": _en(FACINGS),
                "main_x": _i(),
                "main_y": _i(),
                "main_facing": _en(FACINGS),
                "dialogue": _s(),
                "spouse_dialogue": _s(),
                "roommate_dialogue": _s(),
                "post_event_key": _s(),
                "post_event_dialogue": _s(),
                "staging_frame": _i(),
            }),
        ),
        "flower_dance_can_dance": _en(["auto", "true", "false"]),
        "winter_star_participant": _en(["auto", "TRUE", "FALSE"]),
        "winter_star_gifts": _str_arr(),
        "can_visit_island": _en(["auto", "TRUE", "FALSE"]),
        "special_dialogues": _arr(_obj({"key": {"type": "string"}, "text": _s()})),
    }),
)


def _check_festival_spot(
    document: dict[str, Any],
    context: ToolContext,
    *,
    fid: str,
    year_num: int,
    phase: str,
    spot: FestivalSpot,
) -> list[str]:
    fdef = ACTIVE_FESTIVAL_BY_ID[fid]
    map_id = fdef.y2_map if year_num == 2 else fdef.y1_map
    warnings: list[str] = []
    try:
        geom = resolve_map_geometry(
            map_id,
            document=document,
            project_file=context.project_file,
            game_root=context.game_root,
        )
    except MapGeometryError:
        geom = None

    if geom is not None:
        warnings.extend(
            validate_coordinates(
                geom,
                actors=[
                    SimpleNamespace(
                        actor_id=f"{fdef.name} Y{year_num} {phase}",
                        x=spot.x,
                        y=spot.y,
                        offstage=False,
                        swimming=False,
                    )
                ],
            )
        )

    if fid == "winter25" and (spot.x, spot.y) in WINTER_STAR_CUTSCENE_WALKWAY:
        warnings.append(
            f"Winter Star walkway warning: ({spot.x}, {spot.y}) on Y{year_num} {phase} overlaps the secretSanta cutscene walkway."
        )

    if fid == "spring24" and phase == "main_event" and (spot.x, spot.y) in FLOWER_DANCE_WARP_FARMERS_TILES:
        warnings.append(
            f"Flower Dance warpFarmers warning: ({spot.x}, {spot.y}) overlaps a player warp slot during MainEvent."
        )

    if context.game_root is not None:
        try:
            crowd = load_festival_crowd(fid, year=year_num, phase=phase, content_root=context.game_root)
        except (XnbError, OSError, ValueError):
            crowd = ()
        for actor in crowd:
            if (actor.x, actor.y) == (spot.x, spot.y):
                warnings.append(
                    f"Festival crowd collision: ({spot.x}, {spot.y}) overlaps {actor.npc_name} during {fdef.name} Y{year_num} {phase}."
                )
    return warnings


def _update_spot_frame(spot: FestivalSpot, staging_frame: int) -> FestivalSpot:
    kept = [act for act in spot.staging if act.kind != "show_frame"]
    if staging_frame >= 0:
        kept.append(
            FestivalStagingAction(
                id=str(uuid.uuid4()),
                kind="show_frame",
                phase="set_up",
                frame=staging_frame,
            )
        )
    return replace(spot, staging=tuple(kept))


def _apply_special_dialogue(sd: SpecialDaysPlan, key: str, text: str) -> tuple[SpecialDaysPlan, str]:
    """Route a special-day or passive-festival key into ``SpecialDaysPlan``, returning ``(plan, anchor)``."""
    direct_map = {
        "FlowerDance_Accept": ("flower_dance_accept", "festival:spring24"),
        "FlowerDance_Accept_Spouse": ("flower_dance_accept_spouse", "festival:spring24"),
        "FlowerDance_Accept_Roommate": ("flower_dance_accept_roommate", "festival:spring24"),
        "FlowerDance_Decline": ("flower_dance_decline", "festival:spring24"),
        "WinterStar_GiveGift_Before": ("winter_star_give_before", "festival:winter25"),
        "WinterStar_GiveGift_After": ("winter_star_give_after", "festival:winter25"),
        "WinterStar_GiveGift_Before_Spouse": ("winter_star_give_before_spouse", "festival:winter25"),
        "WinterStar_GiveGift_After_Spouse": ("winter_star_give_after_spouse", "festival:winter25"),
        "WinterStar_ReceiveGift": ("winter_star_receive_gift", "festival:winter25"),
        "GreenRain": ("green_rain_dialogue_y1", "routine:special:green_rain"),
        "GreenRain_2": ("green_rain_dialogue_y2", "routine:special:green_rain"),
        "GreenRainFinished": ("green_rain_finished_dialogue", "routine:special:green_rain"),
    }
    if key in direct_map:
        attr, anchor = direct_map[key]
        return replace(sd, **{attr: text}), anchor
    if key == "patio" or key.startswith("patio_"):
        return replace(sd, patio_dialogue=text), "routine:special:homes"
    if key == "WinterStar" or key.startswith("WinterStar_"):
        updated = dict(sd.winter_star_extra_dialogue)
        if text:
            updated[key] = text
        else:
            updated.pop(key, None)
        return replace(sd, winter_star_extra_dialogue=updated), "festival:winter25"
    if key == "Resort" or key.startswith("Resort_"):
        updated = dict(sd.resort_dialogues)
        if text:
            updated[key] = text
        else:
            updated.pop(key, None)
        return replace(sd, resort_dialogues=updated), "routine:special:resort"
    for prefix in _PASSIVE_FESTIVAL_PREFIXES:
        if key == prefix or key.startswith(prefix + "_"):
            updated = dict(sd.passive_festival_dialogues)
            if text:
                updated[key] = text
            else:
                updated.pop(key, None)
            return replace(sd, passive_festival_dialogues=updated), _safe_anchor("festival", "passive", prefix)
    raise ToolError(
        f"Unknown special dialogue key '{key}'. Use FlowerDance_*, WinterStar_*, GreenRain*, "
        "Resort*, patio, NightMarket*, DesertFestival*, TroutDerby*, or SquidFest*."
    )


def manage_festivals(document: dict[str, Any], input: dict[str, Any], context: ToolContext) -> ToolOutcome:
    character = document["character"]
    if not any(
        input.get(k) is not None
        for k in (
            "active_festivals",
            "flower_dance_can_dance",
            "winter_star_participant",
            "winter_star_gifts",
            "can_visit_island",
            "special_dialogues",
        )
    ):
        raise ToolError("Provide active_festivals, special_dialogues, or a festival setting to update.")

    pack = migrate_character_to_routine(character)
    festivals = dict(pack.festivals)
    sd = pack.special_days
    warnings: list[str] = []
    detail_parts: list[str] = []
    primary_anchor = ""

    raw_active = input.get("active_festivals")
    if raw_active is not None:
        if not isinstance(raw_active, list) or not raw_active:
            raise ToolError("active_festivals must be a nonempty list when provided.")
        touched_names: list[str] = []
        for idx, item in enumerate(raw_active, start=1):
            if not isinstance(item, dict):
                raise ToolError(f"active_festivals[{idx}] must be an object.")
            fid = str(item.get("festival_id") or "").strip()
            if fid not in ACTIVE_FESTIVAL_BY_ID:
                raise ToolError(f"Unknown festival_id '{fid}'. Choose from: {', '.join(_ACTIVE_FESTIVAL_IDS)}.")
            fdef = ACTIVE_FESTIVAL_BY_ID[fid]
            entry = festivals.get(fid, ActiveFestivalEntry(festival_id=fid))

            attends_raw = item.get("attends")
            attends = attends_raw if type(attends_raw) is bool else True
            year_raw = item.get("year")
            if year_raw is not None and year_raw not in (1, 2):
                raise ToolError(f"active_festivals[{idx}].year must be 1 or 2.")
            year_num = 2 if year_raw == 2 else 1

            plan = entry.year2 if (year_num == 2 and entry.year2_override) else entry.year1
            setup = plan.setup
            main_event = plan.main_event
            touched_phase = "set_up"

            sx, sy = item.get("setup_x"), item.get("setup_y")
            if (sx is None) != (sy is None):
                raise ToolError(f"{fdef.name}: provide both setup_x and setup_y.")
            if sx is not None and sy is not None:
                if type(sx) is not int or type(sy) is not int or not (0 <= sx <= 4095 and 0 <= sy <= 4095):
                    raise ToolError(f"{fdef.name}: setup_x and setup_y must be integers 0..4095.")
                sf = item.get("setup_facing") or (setup.facing if setup else "down")
                if sf not in FACINGS:
                    raise ToolError(f"{fdef.name}: invalid setup_facing.")
                setup = FestivalSpot(x=sx, y=sy, facing=sf, staging=setup.staging if setup else ())
            elif item.get("setup_facing") is not None and setup is not None:
                if item["setup_facing"] not in FACINGS:
                    raise ToolError(f"{fdef.name}: invalid setup_facing.")
                setup = replace(setup, facing=item["setup_facing"])

            staging_frame = item.get("staging_frame")
            if staging_frame is not None:
                if type(staging_frame) is not int or not (-1 <= staging_frame <= 4096):
                    raise ToolError(f"{fdef.name}: staging_frame must be -1..4096.")
                if setup is None:
                    raise ToolError(f"{fdef.name}: place setup_x/setup_y before setting staging_frame.")
                setup = _update_spot_frame(setup, staging_frame)

            mx, my = item.get("main_x"), item.get("main_y")
            if (mx is None) != (my is None):
                raise ToolError(f"{fdef.name}: provide both main_x and main_y.")
            if mx is not None and my is not None:
                if not fdef.has_main_event:
                    warnings.append(f"{fdef.name} has no MainEvent layer in Stardew 1.6; main_x/main_y ignored.")
                else:
                    if type(mx) is not int or type(my) is not int or not (0 <= mx <= 4095 and 0 <= my <= 4095):
                        raise ToolError(f"{fdef.name}: main_x and main_y must be integers 0..4095.")
                    mf = item.get("main_facing") or (main_event.facing if main_event else "down")
                    if mf not in FACINGS:
                        raise ToolError(f"{fdef.name}: invalid main_facing.")
                    main_event = FestivalSpot(x=mx, y=my, facing=mf, staging=main_event.staging if main_event else ())
                    touched_phase = "main_event"
            elif item.get("main_facing") is not None and main_event is not None:
                if item["main_facing"] not in FACINGS:
                    raise ToolError(f"{fdef.name}: invalid main_facing.")
                main_event = replace(main_event, facing=item["main_facing"])

            dialogue = plan.dialogue
            spouse_dialogue = plan.spouse_dialogue
            roommate_dialogue = plan.roommate_dialogue
            extra_dialogue = dict(plan.extra_dialogue)
            for fk, target in (
                ("dialogue", "dialogue"),
                ("spouse_dialogue", "spouse_dialogue"),
                ("roommate_dialogue", "roommate_dialogue"),
            ):
                val = item.get(fk)
                if val is not None:
                    if not isinstance(val, str) or len(val) > 4000 or "{{" in val or "\x00" in val:
                        raise ToolError(f"{fdef.name}: {fk} must be valid text without '{{{{' tokens.")
                    if target == "dialogue":
                        dialogue = val.strip()
                    elif target == "spouse_dialogue":
                        spouse_dialogue = val.strip()
                    else:
                        roommate_dialogue = val.strip()

            pk = item.get("post_event_key")
            pd = item.get("post_event_dialogue")
            if pk is not None or pd is not None:
                if not isinstance(pk, str) or not pk.strip():
                    raise ToolError(f"{fdef.name}: post_event_dialogue requires post_event_key.")
                pk_clean = pk.strip()
                if pd is not None and (not isinstance(pd, str) or len(pd) > 4000 or "{{" in pd or "\x00" in pd):
                    raise ToolError(f"{fdef.name}: post_event_dialogue must be valid text.")
                is_clearing_existing = (not pd or not pd.strip()) and pk_clean in extra_dialogue
                if pk_clean.lower() in RESERVED_FESTIVAL_SCRIPT_KEYS and not is_clearing_existing:
                    day_after = _FESTIVAL_DAY_AFTER_KEYS.get(fid, "spring_14")
                    raise ToolError(
                        f"{fdef.name}: '{pk_clean}' is a reserved vanilla Stardew 1.6.15 festival cutscene script/control key "
                        f"and cannot be overwritten with NPC dialogue (doing so soft-locks the festival). "
                        f"Use a day-after dialogue key in write_dialogue (e.g. '{day_after}') or an NPC-scoped festival key instead."
                    )
                if "{{" in pk_clean or "\x00" in pk_clean or any(ch.isspace() for ch in pk_clean):
                    raise ToolError(f"{fdef.name}: post_event_key '{pk_clean}' must be a single token without spaces or '{{{{'.")
                if pd and pd.strip():
                    extra_dialogue[pk_clean] = pd.strip()
                else:
                    extra_dialogue.pop(pk_clean, None)

            new_plan = FestivalYearPlan(
                setup=setup,
                main_event=main_event,
                dialogue=dialogue,
                spouse_dialogue=spouse_dialogue,
                roommate_dialogue=roommate_dialogue,
                extra_dialogue=extra_dialogue,
            )
            if year_num == 2:
                new_entry = replace(entry, attends=attends, year2_override=True, year2=new_plan)
            else:
                new_entry = replace(entry, attends=attends, year1=new_plan)
            festivals[fid] = new_entry
            touched_names.append(fdef.name)

            if attends:
                if setup is not None:
                    warnings.extend(_check_festival_spot(document, context, fid=fid, year_num=year_num, phase="set_up", spot=setup))
                elif year_num == 1:
                    warnings.append(f"{fdef.name}: marked attending but no Year 1 Set-Up tile placed yet.")
                if main_event is not None and fdef.has_main_event:
                    warnings.extend(_check_festival_spot(document, context, fid=fid, year_num=year_num, phase="main_event", spot=main_event))

            if not primary_anchor:
                primary_anchor = _safe_anchor("festival", fid, "year", year_num, "phase", touched_phase)

        detail_parts.append(", ".join(dict.fromkeys(touched_names)))

    fd_dance = input.get("flower_dance_can_dance")
    if fd_dance is not None:
        if fd_dance not in ("auto", "true", "false"):
            raise ToolError("flower_dance_can_dance must be 'auto', 'true', or 'false'.")
        sd = replace(sd, flower_dance_can_dance=None if fd_dance == "auto" else (fd_dance == "true"))
        detail_parts.append(f"Flower Dance={fd_dance}")
        if not primary_anchor:
            primary_anchor = _safe_anchor("festival", "spring24")

    ws_part = input.get("winter_star_participant")
    if ws_part is not None:
        if ws_part not in ("auto", "TRUE", "FALSE"):
            raise ToolError("winter_star_participant must be 'auto', 'TRUE', or 'FALSE'.")
        sd = replace(sd, winter_star_participant=ws_part)
        detail_parts.append(f"Winter Star={ws_part}")
        if not primary_anchor:
            primary_anchor = _safe_anchor("festival", "winter25")

    ws_gifts = input.get("winter_star_gifts")
    if ws_gifts is not None:
        if not isinstance(ws_gifts, list) or any(not isinstance(g, str) for g in ws_gifts):
            raise ToolError("winter_star_gifts must be a list of item IDs.")
        sd = replace(sd, winter_star_gifts=tuple(g.strip() for g in ws_gifts if g.strip()))
        detail_parts.append(f"{len(sd.winter_star_gifts)} Winter Star gifts")
        if not primary_anchor:
            primary_anchor = _safe_anchor("festival", "winter25")

    cvi = input.get("can_visit_island")
    if cvi is not None:
        if cvi not in ("auto", "TRUE", "FALSE"):
            raise ToolError("can_visit_island must be 'auto', 'TRUE', or 'FALSE'.")
        sd = replace(sd, can_visit_island=cvi)
        detail_parts.append(f"Resort={cvi}")
        if not primary_anchor:
            primary_anchor = _safe_anchor("routine", "special", "resort")

    raw_sdlg = input.get("special_dialogues")
    if raw_sdlg is not None:
        if not isinstance(raw_sdlg, list):
            raise ToolError("special_dialogues must be a list or null.")
        for idx, row in enumerate(raw_sdlg, start=1):
            if not isinstance(row, dict):
                raise ToolError(f"special_dialogues[{idx}] must be an object.")
            k = str(row.get("key") or "").strip()
            if not k:
                raise ToolError(f"special_dialogues[{idx}] needs a key.")
            raw_t = row.get("text")
            if raw_t is not None and (not isinstance(raw_t, str) or len(raw_t) > 4000 or "{{" in raw_t or "\x00" in raw_t):
                raise ToolError(f"special_dialogues[{idx}].text must be valid text without '{{{{' tokens.")
            sd, s_anchor = _apply_special_dialogue(sd, k, (raw_t or "").strip())
            if not primary_anchor:
                primary_anchor = s_anchor
        detail_parts.append(f"{len(raw_sdlg)} special line{'' if len(raw_sdlg) == 1 else 's'}")

    updated_pack = replace(pack, festivals=festivals, special_days=sd)
    character["routine"] = serialize_routine(updated_pack)

    detail = " · ".join(detail_parts) or "Updated festivals"
    receipt = {
        "section": "schedule",
        "title": "Updated Festivals & special days",
        "detail": detail,
        "anchor": primary_anchor or _safe_anchor("festival", "list"),
    }
    msg = f"Done. {detail}."
    if warnings:
        msg += "\n" + "\n".join(warnings)
    return ToolOutcome(document, receipt, msg)


# === Tool 3: manage_mail_and_quests ===

MAIL_QUESTS_SPEC = ToolSpec(
    "manage_mail_and_quests",
    "Create, update or delete mailbox letters (Data/mail + Data/TriggerActions; bg 0-4, 10 colors, single "
    "%item attachment via attachment_kind/value/count/immediate_quest, trigger_kind hearts|event|season_day|manual, "
    "send_same_day false=next morning / true=DayStarted Now, no raw %item or [#] in body) and story quests "
    "(Data/Quests; 10 valid 1.6 types excluding Fishing, no '/' in text, mandatory reaction_text on "
    "ItemDelivery/LostItem/SecretLostItem). Quests process before letters so one call can create both.",
    _obj({
        "letters": _arr(
            _obj({
                "slug": {"type": "string"},
                "title": _s(),
                "body": _s(),
                "background": _en(MAIL_BACKGROUNDS, kind="integer"),
                "text_color": _en(MAIL_TEXT_COLORS),
                "attachment_kind": _en(MAIL_ATTACHMENT_KINDS),
                "attachment_value": _s(),
                "attachment_count": _i(),
                "immediate_quest": _b(),
                "trigger_kind": _en(MAIL_TRIGGER_KINDS),
                "trigger_hearts": _i(),
                "trigger_event_id": _s(),
                "trigger_season": _en(MAIL_SEASONS),
                "trigger_day": _i(),
                "trigger_min_year": _i(),
                "trigger_relationship": _en(MAIL_RELATIONSHIPS),
                "send_same_day": _b(),
                "enabled": _b(),
                "remove": _b(),
            }),
        ),
        "quests": _arr(
            _obj({
                "slug": {"type": "string"},
                "quest_type": _en(VALID_QUEST_TYPES),
                "title": _s(),
                "description": _s(),
                "objective": _s(),
                "target_npc": _s(),
                "target_item_id": _s(),
                "target_location": _s(),
                "target_monster": _s(),
                "target_building": _s(),
                "target_x": _i(),
                "target_y": _i(),
                "count": _i(),
                "reaction_text": _s(),
                "money_reward": _i(),
                "next_quest_id": _s(),
                "can_be_cancelled": _b(),
                "start_mode": _en(QUEST_START_MODES),
                "trigger_hearts": _i(),
                "enabled": _b(),
                "remove": _b(),
            }),
        ),
    }),
)


def _build_attachment_from_input(entry: dict[str, Any], prev: MailAttachment) -> MailAttachment:
    kind = entry.get("attachment_kind")
    if kind is None and entry.get("attachment_value") is None and entry.get("attachment_count") is None and entry.get("immediate_quest") is None:
        return prev
    eff_kind = str(kind or prev.kind or "none")
    val = str(entry.get("attachment_value") or "").strip() if entry.get("attachment_value") is not None else ""
    cnt = entry.get("attachment_count")
    imm = entry.get("immediate_quest") if type(entry.get("immediate_quest")) is bool else prev.immediate_quest

    if eff_kind == "none":
        return MailAttachment(kind="none")
    if eff_kind == "item":
        return MailAttachment(
            kind="item",
            item_id=val or prev.item_id,
            count=cnt if type(cnt) is int else (prev.count if prev.kind == "item" else 1),
        )
    if eff_kind in ("cooking_recipe", "crafting_recipe"):
        return MailAttachment(
            kind=eff_kind,  # type: ignore[arg-type]
            recipe_name=val or prev.recipe_name,
        )
    if eff_kind == "money":
        money = prev.money
        money_max = prev.money_max
        if val:
            parts = [p for p in re.split(r"[\s.,-]+", val) if p.isdigit()]
            if len(parts) >= 2:
                money, money_max = int(parts[0]), int(parts[1])
            elif len(parts) == 1:
                money, money_max = int(parts[0]), 0
            else:
                raise ToolError(f"Money attachment value '{val}' must be a positive integer amount.")
        if type(cnt) is int:
            money = cnt
        return MailAttachment(kind="money", money=money, money_max=money_max)
    if eff_kind == "quest":
        return MailAttachment(kind="quest", quest_id=val or prev.quest_id, immediate_quest=imm)
    if eff_kind == "conversation_topic":
        return MailAttachment(
            kind="conversation_topic",
            topic_id=val or prev.topic_id,
            topic_days=cnt if type(cnt) is int else (prev.topic_days if prev.kind == "conversation_topic" else 4),
        )
    raise ToolError(f"Unsupported attachment_kind '{eff_kind}'.")


def manage_mail_and_quests(document: dict[str, Any], input: dict[str, Any], context: ToolContext) -> ToolOutcome:
    del context
    character = document["character"]
    raw_letters = input.get("letters")
    raw_quests = input.get("quests")
    if not raw_letters and not raw_quests:
        raise ToolError("Provide letters and/or quests to create, update, or remove.")

    quests = list(parse_story_quests(character.get("quests")))
    letters = list(parse_mail_letters(character.get("mail")))
    custom_items = parse_custom_items(character.get("custom_items"))
    custom_recipes = parse_custom_recipes(character.get("custom_recipes"))
    events = character.get("events") if isinstance(character.get("events"), list) else ()

    q_written = 0
    q_removed = 0
    m_written = 0
    m_removed = 0
    first_quest_slug = ""
    first_mail_slug = ""

    # 1. Process quests first so a letter in the same call can attach a newly created quest!
    if raw_quests is not None:
        if not isinstance(raw_quests, list):
            raise ToolError("quests must be a list or null.")
        for idx, entry in enumerate(raw_quests, start=1):
            if not isinstance(entry, dict):
                raise ToolError(f"quests[{idx}] must be an object.")
            slug = str(entry.get("slug") or "").strip()
            if not slug:
                raise ToolError(f"quests[{idx}] needs a nonempty slug.")
            existing_idx = next((i for i, q in enumerate(quests) if q.slug == slug or q.id == slug), None)
            if entry.get("remove") is True:
                if existing_idx is None:
                    raise ToolError(f"No quest found with slug '{slug}' to remove.")
                quests.pop(existing_idx)
                q_removed += 1
                continue

            prev = quests[existing_idx] if existing_idx is not None else StoryQuest(id=str(uuid.uuid4()), slug=slug)
            raw_sm = entry.get("start_mode")
            if raw_sm == "hearts":
                raw_sm = "trigger"
            updated_q = StoryQuest(
                id=prev.id,
                slug=slug,
                quest_type=str(entry["quest_type"]) if entry.get("quest_type") is not None else prev.quest_type,
                title=str(entry["title"]).strip() if entry.get("title") is not None else prev.title,
                description=str(entry["description"]).strip() if entry.get("description") is not None else prev.description,
                objective=str(entry["objective"]).strip() if entry.get("objective") is not None else prev.objective,
                target_npc=str(entry["target_npc"]).strip() if entry.get("target_npc") is not None else prev.target_npc,
                target_item_id=str(entry["target_item_id"]).strip() if entry.get("target_item_id") is not None else prev.target_item_id,
                target_location=str(entry["target_location"]).strip() if entry.get("target_location") is not None else prev.target_location,
                target_monster=str(entry["target_monster"]).strip() if entry.get("target_monster") is not None else prev.target_monster,
                target_building=str(entry["target_building"]).strip() if entry.get("target_building") is not None else prev.target_building,
                target_x=entry["target_x"] if type(entry.get("target_x")) is int else prev.target_x,
                target_y=entry["target_y"] if type(entry.get("target_y")) is int else prev.target_y,
                count=entry["count"] if type(entry.get("count")) is int else prev.count,
                reaction_text=str(entry["reaction_text"]).strip() if entry.get("reaction_text") is not None else prev.reaction_text,
                money_reward=entry["money_reward"] if type(entry.get("money_reward")) is int else prev.money_reward,
                reward_description=prev.reward_description,
                can_be_cancelled=entry["can_be_cancelled"] if type(entry.get("can_be_cancelled")) is bool else prev.can_be_cancelled,
                next_quest_id=str(entry["next_quest_id"]).strip() if entry.get("next_quest_id") is not None else prev.next_quest_id,
                start_mode=str(raw_sm) if raw_sm is not None else prev.start_mode,  # type: ignore[arg-type]
                trigger_hearts=entry["trigger_hearts"] if type(entry.get("trigger_hearts")) is int else prev.trigger_hearts,
                enabled=entry["enabled"] if type(entry.get("enabled")) is bool else prev.enabled,
                friendship_reward=prev.friendship_reward,
                start_event_id=prev.start_event_id,
                extra=prev.extra,
            )
            if existing_idx is not None:
                quests[existing_idx] = updated_q
            else:
                quests.append(updated_q)
            q_written += 1
            if not first_quest_slug:
                first_quest_slug = slug

    # 2. Process mailbox letters
    if raw_letters is not None:
        if not isinstance(raw_letters, list):
            raise ToolError("letters must be a list or null.")
        for idx, entry in enumerate(raw_letters, start=1):
            if not isinstance(entry, dict):
                raise ToolError(f"letters[{idx}] must be an object.")
            slug = str(entry.get("slug") or "").strip()
            if not slug:
                raise ToolError(f"letters[{idx}] needs a nonempty slug.")
            existing_idx = next((i for i, lt in enumerate(letters) if lt.slug == slug or lt.id == slug), None)
            if entry.get("remove") is True:
                if existing_idx is None:
                    raise ToolError(f"No letter found with slug '{slug}' to remove.")
                letters.pop(existing_idx)
                m_removed += 1
                continue

            prev = letters[existing_idx] if existing_idx is not None else MailLetter(id=str(uuid.uuid4()), slug=slug)
            att = _build_attachment_from_input(entry, prev.attachment)
            raw_tk = entry.get("trigger_kind")
            if raw_tk == "event_id":
                raw_tk = "event"
            trig = MailTrigger(
                kind=str(raw_tk) if raw_tk is not None else prev.trigger.kind,  # type: ignore[arg-type]
                hearts=entry["trigger_hearts"] if type(entry.get("trigger_hearts")) is int else prev.trigger.hearts,
                event_id=str(entry["trigger_event_id"]).strip() if entry.get("trigger_event_id") is not None else prev.trigger.event_id,
                season=str(entry["trigger_season"]).lower() if entry.get("trigger_season") is not None else prev.trigger.season,
                day=entry["trigger_day"] if type(entry.get("trigger_day")) is int else prev.trigger.day,
                min_year=entry["trigger_min_year"] if type(entry.get("trigger_min_year")) is int else prev.trigger.min_year,
                send_same_day=entry["send_same_day"] if type(entry.get("send_same_day")) is bool else prev.trigger.send_same_day,
                relationship=str(entry["trigger_relationship"]) if entry.get("trigger_relationship") is not None else prev.trigger.relationship,
                extra_condition=prev.trigger.extra_condition,
                extra=prev.trigger.extra,
            )
            updated_lt = MailLetter(
                id=prev.id,
                slug=slug,
                title=str(entry["title"]).strip() if entry.get("title") is not None else prev.title,
                body=str(entry["body"]) if entry.get("body") is not None else prev.body,
                background=entry["background"] if type(entry.get("background")) is int else prev.background,
                text_color=str(entry["text_color"]).lower() if entry.get("text_color") is not None else prev.text_color,
                attachment=att,
                trigger=trig,
                enabled=entry["enabled"] if type(entry.get("enabled")) is bool else prev.enabled,
                custom_background_texture=prev.custom_background_texture,
                extra=prev.extra,
            )
            if existing_idx is not None:
                letters[existing_idx] = updated_lt
            else:
                letters.append(updated_lt)
            m_written += 1
            if not first_mail_slug:
                first_mail_slug = slug

    issues = validate_mail_and_quests(
        letters,
        quests,
        custom_items=custom_items,
        custom_recipes=custom_recipes,
        events=events,
    )
    errors = [i["message"] for i in issues if i["level"] == "error"]
    if errors:
        raise ToolError("; ".join(errors))
    warnings = [i["message"] for i in issues if i["level"] == "warning"]

    character["mail"] = serialize_mail_letters(letters)
    character["quests"] = serialize_story_quests(quests)

    parts: list[str] = []
    if m_written:
        parts.append(f"{m_written} letter{'' if m_written == 1 else 's'}")
    if m_removed:
        parts.append(f"{m_removed} letter{'' if m_removed == 1 else 's'} removed")
    if q_written:
        parts.append(f"{q_written} quest{'' if q_written == 1 else 's'}")
    if q_removed:
        parts.append(f"{q_removed} quest{'' if q_removed == 1 else 's'} removed")
    detail = " · ".join(parts)

    if first_mail_slug:
        anchor = _safe_anchor("mail", first_mail_slug)
    elif first_quest_slug:
        anchor = _safe_anchor("quest", first_quest_slug)
    elif raw_letters:
        anchor = _safe_anchor("mail")
    else:
        anchor = _safe_anchor("quest")

    receipt = {
        "section": "letters",
        "title": "Updated Letters & quests",
        "detail": detail,
        "anchor": anchor,
    }
    msg = f"Done. {detail}."
    if warnings:
        msg += "\n" + "\n".join(f"Warning: {w}" for w in warnings)
    return ToolOutcome(document, receipt, msg)


# === Tool 4: manage_custom_items ===

CUSTOM_ITEMS_SPEC = ToolSpec(
    "manage_custom_items",
    "Create, update or delete custom 16x16 signature items (Data/Objects; category -7 Cooking/-26 Artisan/"
    "-80 Flower/-2 Mineral/0 General, edibility -300 inedible, buffs ['Speed:1'], gift_taste & gift_reaction "
    "wire into Gifts/Conversations, new items start placeholder=true ready for Pixel Painter or "
    "generate_artwork(kind='custom_item', asset_id=<id_or_slug>)) and cooking/crafting recipes (ingredients "
    "['815 1', '635 1'], unlock_mode='mail' emits 'none' to avoid auto-mail traps).",
    _obj({
        "items": _arr(
            _obj({
                "slug": {"type": "string"},
                "display_name": _s(),
                "description": _s(),
                "category": _i(),
                "item_type": _en(VALID_OBJECT_TYPES),
                "price": _i(),
                "edibility": _i(),
                "is_drink": _b(),
                "buff_duration": _i(),
                "buffs": _str_arr(),
                "context_tags": _str_arr(),
                "gift_taste": _en(GIFT_TASTE_CHOICES),
                "gift_reaction": _s(),
                "placeholder_description": _s(),
                "remove": _b(),
            }),
        ),
        "recipes": _arr(
            _obj({
                "item_slug": {"type": "string"},
                "recipe_kind": _en(RECIPE_KINDS),
                "display_name": _s(),
                "ingredients": _str_arr(),
                "yield_count": _i(),
                "unlock_mode": _en(RECIPE_UNLOCK_MODES),
                "unlock_hearts": _i(),
                "station": _en(CRAFTING_STATIONS),
                "remove": _b(),
            }),
        ),
    }),
)


def _wire_custom_item_gift_taste(character: dict[str, Any], slug: str, taste: str) -> None:
    gifts = character.get("gifts")
    if not isinstance(gifts, dict):
        gifts = {"love": [], "like": [], "dislike": [], "hate": []}
        character["gifts"] = gifts
    unqual = unqualified_custom_item_id(slug)
    aliases = {unqual, f"(O){unqual}", f"custom:{slug}"}
    for bucket in _GIFT_TASTE_BUCKETS:
        if isinstance(gifts.get(bucket), list):
            gifts[bucket] = [x for x in gifts[bucket] if x not in aliases]
    if taste in _GIFT_TASTE_BUCKETS:
        gifts.setdefault(taste, [])
        if unqual not in gifts[taste]:
            gifts[taste].append(unqual)


def _custom_item_gift_triggers(character: dict[str, Any], slug: str) -> tuple[str, set[str]]:
    if not _CUSTOM_ITEM_SLUG_RE.fullmatch(slug):
        raise ToolError(
            f"Custom item slug '{slug}' must start with a letter and use only letters, digits, and underscores (max 48 chars)."
        )
    try:
        canonical = build_trigger({"occasion": "gift", "item": qualified_custom_item_id(slug)})
    except ValueError as exc:
        raise ToolError(str(exc)) from None
    aliases = {canonical}
    if str(character.get("internal_name") or "").strip():
        aliases.add(f"AcceptGift_(O){exported_mod_id(character)}_{slug}")
    return canonical, aliases


def _clear_custom_item_gift_reaction(character: dict[str, Any], slug: str) -> None:
    if not _CUSTOM_ITEM_SLUG_RE.fullmatch(slug):
        return
    _, aliases = _custom_item_gift_triggers(character, slug)
    rows = character.get("dialogues")
    if isinstance(rows, list):
        character["dialogues"] = [
            row for row in rows
            if not (isinstance(row, dict) and str(row.get("trigger", "")).strip() in aliases)
        ]


def _wire_custom_item_gift_reaction(character: dict[str, Any], slug: str, reaction: str, model_label: str) -> None:
    trigger, aliases = _custom_item_gift_triggers(character, slug)
    cleaned = reaction.strip()
    if not cleaned:
        _clear_custom_item_gift_reaction(character, slug)
        return
    if "/" in cleaned:
        raise ToolError("gift_reaction cannot contain '/'.")
    if len(cleaned) > 8000 or "\x00" in cleaned:
        raise ToolError(f"custom item '{slug}' gift_reaction needs at most 8000 characters without null bytes.")
    check_text(cleaned, f"custom item '{slug}' gift_reaction")
    rows = character.get("dialogues")
    if not isinstance(rows, list):
        rows = []
        character["dialogues"] = rows
    source = provenance_source(model_label)
    updated_first = False
    deduped: list[Any] = []
    for row in rows:
        if isinstance(row, dict) and str(row.get("trigger", "")).strip() in aliases:
            if not updated_first:
                row["trigger"] = trigger
                row["text"] = cleaned
                row["source"] = source
                deduped.append(row)
                updated_first = True
            continue
        deduped.append(row)
    if updated_first:
        character["dialogues"] = deduped
        return
    rows.append({"id": str(uuid.uuid4()), "trigger": trigger, "text": cleaned, "source": source})


def _parse_recipe_ingredients(raw_list: Any, label: str) -> tuple[tuple[str, int], ...]:
    if not isinstance(raw_list, list) or not raw_list:
        raise ToolError(f"{label}: ingredients must be a nonempty list of '<item_id> <qty>' strings.")
    parsed: list[tuple[str, int]] = []
    for token in raw_list:
        if not isinstance(token, str) or not token.strip():
            raise ToolError(f"{label}: each ingredient must be '<item_id> <qty>'.")
        parts = token.strip().split()
        if len(parts) == 1:
            parsed.append((parts[0], 1))
        elif len(parts) == 2 and parts[1].isdigit() and int(parts[1]) >= 1:
            parsed.append((parts[0], int(parts[1])))
        else:
            raise ToolError(f"{label}: invalid ingredient '{token}'. Use '<item_id> <qty>' with qty >= 1.")
    return tuple(parsed)


def manage_custom_items(document: dict[str, Any], input: dict[str, Any], context: ToolContext) -> ToolOutcome:
    character = document["character"]
    raw_items = input.get("items")
    raw_recipes = input.get("recipes")
    if not raw_items and not raw_recipes:
        raise ToolError("Provide items and/or recipes to create, update, or remove.")

    items = list(parse_custom_items(character.get("custom_items")))
    recipes = list(parse_custom_recipes(character.get("custom_recipes")))

    # Collect slugs being removed in recipes in this call so deleting both together works cleanly.
    removing_recipe_keys: set[tuple[str, str]] = set()
    if isinstance(raw_recipes, list):
        for r in raw_recipes:
            if isinstance(r, dict) and r.get("remove") is True:
                removing_recipe_keys.add((str(r.get("item_slug") or "").strip(), str(r.get("recipe_kind") or "").strip()))

    i_written = 0
    i_removed = 0
    r_written = 0
    r_removed = 0
    primary_item: CustomItem | None = None
    first_recipe_slug = ""
    warnings: list[str] = []

    if raw_items is not None:
        if not isinstance(raw_items, list):
            raise ToolError("items must be a list or null.")
        for idx, entry in enumerate(raw_items, start=1):
            if not isinstance(entry, dict):
                raise ToolError(f"items[{idx}] must be an object.")
            slug = str(entry.get("slug") or "").strip()
            if not slug:
                raise ToolError(f"items[{idx}] needs a nonempty slug.")
            existing_idx = next((i for i, it in enumerate(items) if it.slug == slug or it.id == slug), None)
            if entry.get("remove") is True:
                if existing_idx is None:
                    raise ToolError(f"No custom item found with slug '{slug}' to remove.")
                victim = items[existing_idx]
                still_referenced = [
                    r for r in recipes
                    if r.item_id in (victim.id, victim.slug)
                    and (victim.slug, r.recipe_kind) not in removing_recipe_keys
                    and (victim.id, r.recipe_kind) not in removing_recipe_keys
                    and (victim.slug, "") not in removing_recipe_keys
                ]
                if still_referenced:
                    raise ToolError(
                        f"Cannot remove item '{victim.slug}' while a {still_referenced[0].recipe_kind} recipe still references it; remove the recipe too."
                    )
                items.pop(existing_idx)
                _wire_custom_item_gift_taste(character, victim.slug, "")
                _clear_custom_item_gift_reaction(character, victim.slug)
                i_removed += 1
                continue

            prev = items[existing_idx] if existing_idx is not None else None
            resolved_slug = prev.slug if (prev is not None and slug == prev.id) else slug
            if not _CUSTOM_ITEM_SLUG_RE.fullmatch(resolved_slug):
                raise ToolError(
                    f"items[{idx}].slug '{resolved_slug}' must start with a letter and use only letters, digits, and underscores (max 48 chars)."
                )
            is_drink = entry["is_drink"] if type(entry.get("is_drink")) is bool else (prev.is_drink if prev else False)

            buffs = prev.buffs if prev else ()
            if entry.get("buffs") is not None:
                raw_buffs = entry["buffs"]
                if not isinstance(raw_buffs, list) or any(not isinstance(b, str) for b in raw_buffs):
                    raise ToolError(f"items[{idx}].buffs must be a list of 'Attribute:value' strings.")
                if raw_buffs:
                    attrs = []
                    for tok in raw_buffs:
                        try:
                            attrs.append(parse_buff_attribute_token(tok))
                        except CustomItemError as exc:
                            raise ToolError(f"items[{idx}]: {exc}") from None
                    duration = entry["buff_duration"] if type(entry.get("buff_duration")) is int else (prev.buffs[0].duration if (prev and prev.buffs) else 240)
                    buffs = (
                        CustomItemBuffs(
                            id="Drink" if is_drink else "Food",
                            duration=duration,
                            attributes=tuple(attrs),
                        ),
                    )
                else:
                    buffs = ()
            elif type(entry.get("buff_duration")) is int and buffs:
                buffs = (replace(buffs[0], duration=entry["buff_duration"]), *buffs[1:])

            ctx_tags = prev.context_tags if prev else ()
            if entry.get("context_tags") is not None:
                raw_tags = entry["context_tags"]
                if not isinstance(raw_tags, list) or any(not isinstance(t, str) for t in raw_tags):
                    raise ToolError(f"items[{idx}].context_tags must be a list of strings.")
                ctx_tags = tuple(dict.fromkeys(t.strip() for t in raw_tags if t.strip()))

            gift_taste = str(entry["gift_taste"]) if entry.get("gift_taste") is not None else (prev.gift_taste if prev else "")
            if gift_taste not in GIFT_TASTE_CHOICES:
                raise ToolError(f"items[{idx}].gift_taste must be one of: {', '.join(GIFT_TASTE_CHOICES)}.")

            display_name = (
                str(entry["display_name"]).strip()
                if entry.get("display_name") is not None
                else (prev.display_name if prev else resolved_slug.replace("_", " ").title())
            )
            updated_item = CustomItem(
                id=prev.id if prev else str(uuid.uuid4()),
                slug=resolved_slug,
                display_name=display_name,
                description=str(entry["description"]).strip() if entry.get("description") is not None else (prev.description if prev else ""),
                category=entry["category"] if type(entry.get("category")) is int else (prev.category if prev else -26),
                item_type=str(entry["item_type"]) if entry.get("item_type") is not None else (prev.item_type if prev else "Basic"),
                price=entry["price"] if type(entry.get("price")) is int else (prev.price if prev else 100),
                edibility=entry["edibility"] if type(entry.get("edibility")) is int else (prev.edibility if prev else -300),
                is_drink=is_drink,
                buffs=buffs,
                context_tags=ctx_tags,
                sprite_ref=prev.sprite_ref if prev else None,
                placeholder=prev.placeholder if prev is not None else True,
                placeholder_description=(
                    str(entry["placeholder_description"]).strip()
                    if entry.get("placeholder_description") is not None
                    else (prev.placeholder_description if prev else "")
                ),
                gift_taste=gift_taste,
                exclude_from_shipping=prev.exclude_from_shipping if prev else True,
                exclude_from_random_sale=prev.exclude_from_random_sale if prev else True,
                can_be_given_as_gift=prev.can_be_given_as_gift if prev else True,
                can_be_trashed=prev.can_be_trashed if prev else True,
                exclude_from_fishing=prev.exclude_from_fishing if prev else True,
                extra=prev.extra if prev else {},
            )
            if existing_idx is not None:
                items[existing_idx] = updated_item
            else:
                items.append(updated_item)
            i_written += 1
            if primary_item is None:
                primary_item = updated_item

            if entry.get("gift_taste") is not None:
                _wire_custom_item_gift_taste(character, resolved_slug, gift_taste)
            if entry.get("gift_reaction") is not None:
                _wire_custom_item_gift_reaction(character, resolved_slug, str(entry["gift_reaction"]), context.model_label)

    if raw_recipes is not None:
        if not isinstance(raw_recipes, list):
            raise ToolError("recipes must be a list or null.")
        items_by_slug = {it.slug: it for it in items}
        items_by_id = {it.id: it for it in items}
        existing_letters = parse_mail_letters(character.get("mail"))
        for idx, entry in enumerate(raw_recipes, start=1):
            if not isinstance(entry, dict):
                raise ToolError(f"recipes[{idx}] must be an object.")
            ref = str(entry.get("item_slug") or "").strip()
            if not ref:
                raise ToolError(f"recipes[{idx}] needs item_slug.")
            matched_item = items_by_slug.get(ref) or items_by_id.get(ref)
            rkind_opt = entry.get("recipe_kind")
            existing_idx = next(
                (
                    i for i, r in enumerate(recipes)
                    if r.item_id in ({ref} | ({matched_item.id, matched_item.slug} if matched_item else set()))
                    and (rkind_opt is None or r.recipe_kind == rkind_opt)
                ),
                None,
            )
            if entry.get("remove") is True:
                if existing_idx is None:
                    raise ToolError(f"No recipe found for '{ref}' to remove.")
                recipes.pop(existing_idx)
                r_removed += 1
                continue

            if matched_item is None:
                raise ToolError(f"recipes[{idx}]: unknown custom item '{ref}'. Create it in items first.")

            prev_r = recipes[existing_idx] if existing_idx is not None else None
            rkind = str(rkind_opt or (prev_r.recipe_kind if prev_r else "cooking"))
            ingredients = (
                _parse_recipe_ingredients(entry["ingredients"], f"recipes[{idx}]")
                if entry.get("ingredients") is not None
                else (prev_r.ingredients if prev_r else ())
            )
            unlock_mode = str(entry["unlock_mode"]) if entry.get("unlock_mode") is not None else (prev_r.unlock_mode if prev_r else "mail")
            updated_r = CustomRecipe(
                id=prev_r.id if prev_r else str(uuid.uuid4()),
                item_id=matched_item.id,
                recipe_kind=rkind,  # type: ignore[arg-type]
                display_name=str(entry["display_name"]).strip() if entry.get("display_name") is not None else (prev_r.display_name if prev_r else matched_item.display_name),
                ingredients=ingredients,
                yield_count=entry["yield_count"] if type(entry.get("yield_count")) is int else (prev_r.yield_count if prev_r else 1),
                unlock_mode=unlock_mode,  # type: ignore[arg-type]
                unlock_hearts=entry["unlock_hearts"] if type(entry.get("unlock_hearts")) is int else (prev_r.unlock_hearts if prev_r else 3),
                station=str(entry["station"]) if entry.get("station") is not None else (prev_r.station if prev_r else "Home"),  # type: ignore[arg-type]
                is_big_craftable=prev_r.is_big_craftable if prev_r else False,
                extra=prev_r.extra if prev_r else {},
            )
            if existing_idx is not None:
                recipes[existing_idx] = updated_r
            else:
                recipes.append(updated_r)
            r_written += 1
            if not first_recipe_slug:
                first_recipe_slug = matched_item.slug

            if unlock_mode == "mail":
                rkey = recipe_key_for(updated_r, matched_item)
                expected_att = "cooking_recipe" if rkind == "cooking" else "crafting_recipe"
                attached = any(
                    lt.attachment.kind == expected_att
                    and lt.attachment.recipe_name.strip() in (rkey, updated_r.id, matched_item.slug, matched_item.display_name)
                    for lt in existing_letters
                )
                if not attached:
                    warnings.append(
                        f"Recipe '{rkey}' uses unlock_mode='mail' (exports as 'none'), but no mailbox letter attaches it yet; use manage_mail_and_quests."
                    )

    project_root = project_path(context.project_file).parent if context.project_file is not None else None
    issues = validate_custom_items_and_recipes(
        items,
        recipes,
        project_root=project_root,
        require_ready_art=False,
    )
    errors = [i["message"] for i in issues if i["level"] == "error"]
    if errors:
        raise ToolError("; ".join(errors))
    warnings.extend(i["message"] for i in issues if i["level"] == "warning")

    character["custom_items"] = serialize_custom_items(items)
    character["custom_recipes"] = serialize_custom_recipes(recipes)

    parts: list[str] = []
    if i_written:
        parts.append(f"{i_written} signature item{'' if i_written == 1 else 's'}")
    if i_removed:
        parts.append(f"{i_removed} item{'' if i_removed == 1 else 's'} removed")
    if r_written:
        parts.append(f"{r_written} recipe{'' if r_written == 1 else 's'}")
    if r_removed:
        parts.append(f"{r_removed} recipe{'' if r_removed == 1 else 's'} removed")
    detail = " · ".join(parts)

    receipt: dict[str, Any] = {
        "section": "gifts",
        "title": "Updated Signature items",
        "detail": detail,
    }
    if primary_item is not None:
        receipt.update({
            "anchor": _safe_anchor("item", primary_item.slug),
            "item_id": primary_item.id,
            "item_slug": primary_item.slug,
            "item_name": primary_item.display_name,
            "placeholder": primary_item.placeholder,
            "placeholder_description": primary_item.placeholder_description,
            "can_generate_art": True,
        })
    elif first_recipe_slug:
        receipt["anchor"] = _safe_anchor("item", first_recipe_slug, "recipe")
    else:
        receipt["anchor"] = _safe_anchor("item")

    msg = f"Done. {detail}."
    if primary_item is not None and primary_item.placeholder:
        msg += f" '{primary_item.display_name}' (slug: {primary_item.slug}) is a placeholder awaiting a 16x16 icon in Pixel Painter or generate_artwork(kind='custom_item', asset_id='{primary_item.slug}')."
    if warnings:
        msg += "\n" + "\n".join(f"Warning: {w}" for w in warnings)
    return ToolOutcome(document, receipt, msg)


# === Tool 5: audit_character_voice (Read-Only) ===

AUDIT_VOICE_SPEC = ToolSpec(
    "audit_character_voice",
    "Read-only cross-tab voice, coverage, portrait-bounds, and link-integrity audit across Conversations, "
    "Gift Reactions, Heart Events, Movies, Festivals, Mail, Quests, Custom Items, and Social Circle.",
    _obj({
        "focus": _en(_AUDIT_FOCUS),
        "include_examples": _b(),
    }),
    read_only=True,
)


def _portrait_frame_count(document: dict[str, Any], project_file: Path | None) -> int | None:
    if project_file is None:
        return None
    try:
        resolved = resolve_artwork(document, project_file, "portrait")
        if resolved is None or not resolved.is_file():
            return None
        info = inspect_artwork(resolved)
        width = int(info.get("width") or 0)
        height = int(info.get("height") or 0)
        scale = portrait_scale(width, height, minimum_rows=1)
        if scale:
            return 2 * (height // (64 * scale))
        if width >= 128 and width % 2 == 0:
            cell = width // 2
            if cell > 0 and height >= cell:
                return 2 * (height // cell)
        return None
    except (ArtworkValidationError, ProjectError, OSError, ValueError):
        return None


def _dialogue_passive_and_resort_keys(dialogues: list[dict[str, Any]]) -> tuple[set[str], set[str]]:
    passive: set[str] = set()
    resort: set[str] = set()
    for row in dialogues:
        trig = str(row.get("trigger", "")).strip()
        if not trig or not any(str(t or "").strip() for t in dialogue_lines(row)):
            continue
        if trig == "Resort" or trig.startswith("Resort_"):
            resort.add(trig)
        elif any(trig == pf or trig.startswith(pf + "_") for pf in _PASSIVE_FESTIVAL_PREFIXES):
            passive.add(trig)
    return passive, resort


def _check_voice_text(text: str, label: str, portrait_frames: int | None, findings: list[str]) -> None:
    if "{{" in text:
        findings.append(f"Raw '{{{{' token in {label}.")
    if portrait_frames is not None:
        for match in _PORTRAIT_IDX_RE.finditer(text):
            idx = int(match.group(1))
            if idx >= portrait_frames:
                findings.append(f"Portrait index '${idx}' exceeds {portrait_frames}-frame sheet in {label}.")


def audit_character_voice(document: dict[str, Any], input: dict[str, Any], context: ToolContext) -> ToolOutcome:
    focus = input.get("focus") or "all"
    if focus not in _AUDIT_FOCUS:
        raise ToolError("Choose focus from: " + ", ".join(_AUDIT_FOCUS) + ".")
    include_examples = input.get("include_examples") is not False

    character = document.get("character") if isinstance(document.get("character"), dict) else {}
    world = document.get("world") if isinstance(document.get("world"), dict) else None
    portrait_frames = _portrait_frame_count(document, context.project_file)

    dialogues = [r for r in (character.get("dialogues") or ()) if isinstance(r, dict)]
    gifts = character.get("gifts") if isinstance(character.get("gifts"), dict) else {}
    events_raw = [r for r in (character.get("events") or ()) if isinstance(r, dict)]
    life = normalize_life(character.get("life") if isinstance(character.get("life"), dict) else {})
    movies = parse_movie_tastes(character.get("movies"))
    letters = parse_mail_letters(character.get("mail"))
    quests = parse_story_quests(character.get("quests"))
    custom_items = parse_custom_items(character.get("custom_items"))
    custom_recipes = parse_custom_recipes(character.get("custom_recipes"))
    social_links = parse_social_circle(character.get("relationships"))
    routine_pack = parse_routine(character.get("routine")) if is_v2_routine(character.get("routine")) else None

    try:
        assets = parse_event_assets(document.get("event_assets")) if document.get("event_assets") is not None else EventAssetPack()
    except (EventAssetError, ValueError, TypeError):
        assets = EventAssetPack()

    lines: list[str] = [f"Character Voice & Coverage Audit ({character.get('name') or 'Untitled'})"]
    suggestions: list[str] = []
    voice_findings: list[str] = []
    samples: list[str] = []

    def want(section: str) -> bool:
        return focus in ("all", section)

    # 1. Conversations & Daily Life
    if want("dialogue"):
        by_trigger = {str(r.get("trigger", "")).strip(): dialogue_lines(r) for r in dialogues}
        missing_core = [k for k in ("Introduction", *_WEEKDAYS) if not any(t.strip() for t in by_trigger.get(k, []))]
        life_dlg = len(life.get("dialogues", []))
        spouse_dlg = len(life.get("spouse_dialogue", []))
        lines.append(
            f"- Conversations: {len(dialogues)} lines · {8 - len(missing_core)}/8 core everyday · "
            f"{life_dlg} story reactions · {spouse_dlg} marriage lines"
        )
        if missing_core:
            suggestions.append(f"[dialogue:everyday] Write missing everyday lines: {', '.join(missing_core)}.")
        intro_lines = by_trigger.get("Introduction", [])
        if intro_lines and intro_lines[0].strip() == _DEFAULT_INTRO:
            suggestions.append("[dialogue:everyday] Replace the starter default Introduction line with their own voice.")
        for trig, texts in by_trigger.items():
            for t in texts:
                _check_voice_text(t, f"dialogue '{trig}'", portrait_frames, voice_findings)
        for kind in COLLECTIONS:
            for row in life.get(kind, []):
                if isinstance(row, dict) and row.get("text"):
                    _check_voice_text(str(row["text"]), f"life.{kind} '{row.get('name') or ''}'", portrait_frames, voice_findings)
        if include_examples and intro_lines:
            samples.append(f"  Intro: {intro_lines[0][:90]}")

    # 2. Gift Reactions
    if want("gifts"):
        loved = len(gifts.get("love", []) or [])
        reactions = gifts.get("reactions") if isinstance(gifts.get("reactions"), dict) else {}
        custom_rx = [t for t in _GIFT_TASTE_BUCKETS if str(reactions.get(t, "")).strip()]
        lines.append(f"- Gifts: {loved} loved · {len(custom_rx)}/5 custom tier reactions")
        if loved == 0:
            suggestions.append("[gifts:taste:love] Add at least one loved gift.")
        if not custom_rx:
            suggestions.append("[gifts:reaction:love] Add custom gift reactions for a stronger voice.")
        for taste in custom_rx:
            for rline in reaction_lines(reactions[taste]):
                _check_voice_text(rline, f"gift reaction '{taste}'", portrait_frames, voice_findings)
            if include_examples and taste == "love":
                samples.append(f"  Loved gift: {reaction_lines(reactions[taste])[0][:90]}")

    # 3. Heart Events
    if want("events"):
        ready_cnt = 0
        draft_cnt = 0
        for raw_ev in events_raw:
            try:
                ev = parse_event(raw_ev, world=world, character=character) if is_v2_event(raw_ev) else migrate_v1_event_to_v2(raw_ev, world=world, character=character)
            except (ValueError, TypeError, KeyError):
                draft_cnt += 1
                continue
            if ev.status == "ready":
                ready_cnt += 1
            else:
                draft_cnt += 1
            readiness = validate_event(ev, assets, character=character, world=world)
            if readiness.level == "blocked":
                suggestions.append(f"[story:event:{ev.id}:step:5:tab:test] Fix blocked heart event '{ev.name or ev.id}'.")
            if include_examples and len(samples) < 4:
                for cut in ev.scenes:
                    for b in cut.beats:
                        if getattr(b.anchor, "text", None):
                            samples.append(f"  Event '{ev.name}': {str(b.anchor.text)[:90]}")
                            break
                    else:
                        continue
                    break
        lines.append(f"- Heart events: {len(events_raw)} total ({ready_cnt} ready, {draft_cnt} draft)")

    # 4. Movies
    if want("movies"):
        vanilla_ids = {m.id for m in VANILLA_MOVIES}
        covered_films = {r.tag.strip() for r in movies.reactions if r.tag.strip() in vanilla_ids}
        tier_rows = {r.tag.strip() for r in movies.reactions if r.tag.strip() in MOVIE_TIER_FALLBACK_TAGS}
        lines.append(
            f"- Movies: {len(covered_films)}/8 vanilla films · {len(tier_rows)} fallback tiers · "
            f"concessions {'set' if not movies.concessions.is_empty else 'none'} · "
            f"invite {'set' if movies.invite_dialogue.strip() else 'none'}"
        )
        for iss in validate_movie_tastes(movies, portrait_frames=portrait_frames):
            suggestions.append(f"[movie:] Movies ({iss['level']}): {iss['message']}")
        if include_examples and movies.invite_dialogue.strip():
            samples.append(f"  Movie invite: {movies.invite_dialogue.strip()[:90]}")

    # 5. Festivals & Special Days
    if want("festivals"):
        dlg_passive, dlg_resort = _dialogue_passive_and_resort_keys(dialogues)
        if routine_pack is None:
            extra_counts = (
                f" · {len(dlg_passive)} passive lines · {len(dlg_resort)} resort lines"
                if (dlg_passive or dlg_resort)
                else ""
            )
            lines.append(f"- Festivals: legacy schedule (no v2 festivals configured yet){extra_counts}")
            suggestions.append("[festival:list] Stage active festivals or special-day dialogue via manage_festivals.")
        else:
            attending = [fid for fid, fe in routine_pack.festivals.items() if fe.attends]
            missing_dlg = [fid for fid in attending if not routine_pack.festivals[fid].year1.dialogue.strip()]
            sd = routine_pack.special_days
            sd_passive = {k.strip() for k, v in sd.passive_festival_dialogues.items() if k.strip() and str(v or "").strip()}
            sd_resort = {k.strip() for k, v in sd.resort_dialogues.items() if k.strip() and str(v or "").strip()}
            all_passive = sd_passive | dlg_passive
            all_resort = sd_resort | dlg_resort
            lines.append(
                f"- Festivals: {len(attending)}/8 active attended · "
                f"{len(all_passive)} passive lines · "
                f"{len(all_resort)} resort lines"
            )
            for fid in missing_dlg:
                suggestions.append(f"[festival:{fid}] Add Year 1 festival dialogue for attended festival '{fid}'.")
            for fid in attending:
                fe = routine_pack.festivals[fid]
                for lbl, txt in (("Y1", fe.year1.dialogue), ("Y1 spouse", fe.year1.spouse_dialogue), ("Y2", fe.year2.dialogue if fe.year2_override else "")):
                    if txt:
                        _check_voice_text(txt, f"festival {fid} {lbl}", portrait_frames, voice_findings)
            for pkey, ptxt in sorted(sd.passive_festival_dialogues.items()):
                if str(ptxt or "").strip():
                    _check_voice_text(str(ptxt), f"passive festival '{pkey}'", portrait_frames, voice_findings)
            for rkey, rtxt in sorted(sd.resort_dialogues.items()):
                if str(rtxt or "").strip():
                    _check_voice_text(str(rtxt), f"resort '{rkey}'", portrait_frames, voice_findings)
            # Cross-check passive festival dialogues against matching schedule rules
            rule_keys = {r.resolved_schedule_key() for r in routine_pack.rules if r.enabled and r.resolved_schedule_key()}
            for pkey in sorted(sd.passive_festival_dialogues):
                for pf in _PASSIVE_FESTIVAL_PREFIXES:
                    if pkey.startswith(pf + "_") and pkey not in rule_keys and pf not in rule_keys:
                        suggestions.append(
                            f"[festival:passive:{pf}] Passive festival dialogue '{pkey}' has no matching schedule rule in Daily routine."
                        )

    # 6. Mail & Quests
    if want("mail_quests"):
        enabled_mail = [m for m in letters if m.enabled]
        enabled_quests = [q for q in quests if q.enabled]
        lines.append(f"- Mail & quests: {len(enabled_mail)}/{len(letters)} letters enabled · {len(enabled_quests)}/{len(quests)} quests enabled")
        for iss in validate_mail_and_quests(letters, quests, custom_items=custom_items, custom_recipes=custom_recipes, events=events_raw):
            anchor = "quest:" if iss["field"].startswith("quests.") else "mail:"
            suggestions.append(f"[{anchor}] ({iss['level']}) {iss['message']}")
        attached_quests = {lt.attachment.quest_id.strip() for lt in letters if lt.attachment.kind == "quest"}
        for q in enabled_quests:
            if q.start_mode == "mail" and q.slug not in attached_quests and q.id not in attached_quests:
                suggestions.append(f"[quest:{q.slug}] Quest '{q.slug}' uses start_mode='mail' but no letter attaches it.")
        if include_examples and enabled_mail:
            samples.append(f"  Letter '{enabled_mail[0].title or enabled_mail[0].slug}': {enabled_mail[0].body.strip()[:90]}")

    # 7. Custom Items & Social Circle
    if want("items_social"):
        ph_items = [it for it in custom_items if it.placeholder]
        ff = compile_friends_and_family(social_links, self_npc_ids={str(character.get("internal_name") or "").strip()})
        lines.append(
            f"- Signature items & social: {len(custom_items)} items ({len(ph_items)} placeholder) · "
            f"{len(custom_recipes)} recipes · {len(ff)} FriendsAndFamily links"
        )
        for it in ph_items:
            suggestions.append(f"[item:{it.slug}:gen] Signature item '{it.display_name or it.slug}' needs a 16x16 PNG icon.")
        # Unlinked custom items check
        referenced_slugs: set[str] = set()
        for r in custom_recipes:
            referenced_slugs.add(r.item_id)
        for lt in letters:
            if lt.attachment.kind == "item":
                referenced_slugs.add(lt.attachment.item_id.removeprefix("custom:"))
        for q in quests:
            if q.target_item_id:
                referenced_slugs.add(q.target_item_id.removeprefix("custom:"))
        for bucket in _GIFT_TASTE_BUCKETS:
            for gid in (gifts.get(bucket) or ()):
                if isinstance(gid, str):
                    referenced_slugs.add(gid)
        for it in custom_items:
            unqual = unqualified_custom_item_id(it.slug)
            if not (it.gift_taste or {it.id, it.slug, unqual, f"(O){unqual}"} & referenced_slugs):
                suggestions.append(f"[item:{it.slug}] Signature item '{it.slug}' is not wired into any gift, recipe, letter, or quest yet.")
        # Mail-unlocked recipes without a letter
        for r in custom_recipes:
            if r.unlock_mode == "mail":
                it = next((x for x in custom_items if x.id == r.item_id or x.slug == r.item_id), None)
                rkey = recipe_key_for(r, it)
                expected_att = "cooking_recipe" if r.recipe_kind == "cooking" else "crafting_recipe"
                if not any(
                    lt.attachment.kind == expected_att
                    and lt.attachment.recipe_name.strip() in (rkey, r.id, it.slug if it else "", it.display_name if it else "")
                    for lt in letters
                ):
                    suggestions.append(f"[item:{it.slug if it else r.item_id}:recipe] Recipe '{rkey}' has unlock_mode='mail' with no letter delivering it.")
        for iss in validate_social_circle(social_links, self_npc_ids={str(character.get("internal_name") or "").strip()}):
            suggestions.append(f"[social] Social circle ({iss['level']}): {iss['message']}")

    if voice_findings:
        lines.append("")
        lines.append(f"Voice/syntax findings ({len(voice_findings)}):")
        lines.extend(f"  - {f}" for f in voice_findings[:10])

    if include_examples and samples:
        lines.append("")
        lines.append("Voice samples:")
        lines.extend(samples[:6])

    if suggestions:
        lines.append("")
        lines.append(f"Top readiness suggestions ({len(suggestions)}):")
        lines.extend(f"  - {s}" for s in suggestions[:12])
    else:
        lines.append("")
        lines.append("Top readiness suggestions (0): all audited sections look consistent!")

    return ToolOutcome(document, None, "\n".join(lines))


TOOLS = (
    (MOVIES_SOCIAL_SPEC, manage_movies_and_social),
    (FESTIVALS_SPEC, manage_festivals),
    (MAIL_QUESTS_SPEC, manage_mail_and_quests),
    (CUSTOM_ITEMS_SPEC, manage_custom_items),
    (AUDIT_VOICE_SPEC, audit_character_voice),
)
