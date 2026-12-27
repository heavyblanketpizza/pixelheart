"""Stardew Valley 1.6 Social Circle (``Data/Characters`` ``FriendsAndFamily``) model.

Pure Python with zero Qt dependencies. Unifies existing ``character["relationships"]``
records (including full ``story`` arc outlines) with Stardew Valley 1.6's
``FriendsAndFamily`` gossip and ambient-greeting dictionary while enforcing
Stardew's verified ``"my {0}"`` grammar rule (``Strings/StringsFromCSFiles:NPC.cs.4079``).
"""
from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
import copy
from dataclasses import dataclass, field
import re
from types import MappingProxyType
from typing import Any


# === Verified Stardew Valley 1.6.15 Vanilla Relative Tokens ===

VANILLA_RELATIVE_PRESETS: MappingProxyType[str, str] = MappingProxyType({
    "aunt": r"[LocalizedText Strings\Characters:Relative_Aunt]",
    "dad": r"[LocalizedText Strings\Characters:Relative_Dad]",
    "daughter": r"[LocalizedText Strings\Characters:Relative_Daughter]",
    "eldest son": r"[LocalizedText Strings\Characters:Relative_EldestSon]",
    "grandma": r"[LocalizedText Strings\Characters:Relative_Grandma]",
    "grandpa": r"[LocalizedText Strings\Characters:Relative_Grandpa]",
    "grandson": r"[LocalizedText Strings\Characters:Relative_Grandson]",
    "half-brother": r"[LocalizedText Strings\Characters:Relative_HalfBrother]",
    "half-sister": r"[LocalizedText Strings\Characters:Relative_HalfSister]",
    "husband": r"[LocalizedText Strings\Characters:Relative_Husband]",
    "little baby-girl": r"[LocalizedText Strings\Characters:Relative_LittleBabyGirl]",
    "little brother": r"[LocalizedText Strings\Characters:Relative_LittleBrother]",
    "mom": r"[LocalizedText Strings\Characters:Relative_Mom]",
    "mother": r"[LocalizedText Strings\Characters:Relative_Mother]",
    "nephew": r"[LocalizedText Strings\Characters:Relative_Nephew]",
    "niece": r"[LocalizedText Strings\Characters:Relative_Niece]",
    "sister": r"[LocalizedText Strings\Characters:Relative_Sister]",
    "son": r"[LocalizedText Strings\Characters:Relative_Son]",
    "wife": r"[LocalizedText Strings\Characters:Relative_Wife]",
    "youngest boy": r"[LocalizedText Strings\Characters:Relative_YoungestBoy]",
    "youngest son": r"[LocalizedText Strings\Characters:Relative_YoungestSon]",
})

_RELATIVE_TOKEN_TO_LABEL: MappingProxyType[str, str] = MappingProxyType({
    token.casefold(): label for label, token in VANILLA_RELATIVE_PRESETS.items()
})

_LOCALIZED_TOKEN_RE = re.compile(r"^\[LocalizedText\s+[^\]]+\]$")
_LEADING_MY_RE = re.compile(r"^(?:my\s+)+", re.IGNORECASE)
_NPC_IDENTIFIER_RE = re.compile(r"(?:\{\{ModId\}\}_)?[A-Za-z][A-Za-z0-9_.-]{0,191}\Z")
_TRAILING_PUNCT_RE = re.compile(r"[.!?,;:]+\Z")
_FRIEND_ALIASES: frozenset[str] = frozenset({"friend", "friends", "none"})
_CANONICAL_LINK_KEYS: frozenset[str] = frozenset({
    "id",
    "name",
    "relation",
    "game_relation",
    "export_to_game",
    "description",
    "story",
})
_MAX_RELATION_LEN = 80
_MAX_DESCRIPTION_LEN = 2000


def _valid_text(value: Any, maximum: int) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= maximum
        and "\x00" not in value
        and not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)
    )


# === Frozen Domain Model ===

@dataclass(frozen=True)
class SocialLink:
    id: str = ""
    name: str = ""
    relation: str = "Friend"
    game_relation: str = ""
    export_to_game: bool = True
    description: str = ""
    story: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def npc_id(self) -> str:
        """Resolved target villager internal ID for Stardew's ``FriendsAndFamily``."""
        return resolve_social_npc_id(self)


# === Grammar Normalization & Gossip Preview ===

def normalize_game_relation(raw: str | None) -> str:
    """Enforce Stardew 1.6's ``"my {0}"`` ``FriendsAndFamily`` grammar rule.

    - Trims and collapses whitespace.
    - Preserves ``[LocalizedText ...]`` tokens verbatim.
    - Strips accidental leading ``"my "`` / ``"My "`` prefixes (repeatedly).
    - Converts ``"friend"``, ``"friends"``, ``"none"``, and blanks to ``""``
      so Stardew names the villager directly instead of saying ``"my friend"``.
    - Lowercases bare English relation nouns (e.g. ``"rival"``, ``"mentor"``,
      ``"neighbor"``, ``"sister"``, ``"colleague"``).
    """
    if not isinstance(raw, str):
        return ""
    cleaned = " ".join(raw.split())
    if not cleaned:
        return ""
    if _LOCALIZED_TOKEN_RE.fullmatch(cleaned):
        return cleaned
    cleaned = _LEADING_MY_RE.sub("", cleaned).strip()
    lowered = cleaned.lower()
    if lowered in _FRIEND_ALIASES:
        return ""
    return lowered


sanitize_game_relation = normalize_game_relation


def _display_relation_for_preview(game_relation: str) -> str:
    normalized = normalize_game_relation(game_relation)
    if not normalized:
        return ""
    preset = _RELATIVE_TOKEN_TO_LABEL.get(normalized.casefold())
    if preset is not None:
        return preset
    if _LOCALIZED_TOKEN_RE.fullmatch(normalized):
        if ":" in normalized:
            tail = normalized.rsplit(":", 1)[1].rstrip("]")
            tail = re.sub(r"^Relative_", "", tail)
            spaced = re.sub(r"(?<!^)([A-Z])", r" \1", tail).lower()
            return spaced
    return normalized


def preview_gossip_sentence(
    npc_name: str,
    other_npc: str,
    game_relation: str,
    *,
    sample_item: str = "Amethyst",
) -> str:
    """Return an authentic preview of Stardew's ``FriendsAndFamily`` gossip line.

    Matches ``Strings/StringsFromCSFiles`` ``NPC.cs.4079`` (``"my {0}"``) +
    ``NPC.cs.4083`` (``"Did you know that {0}"``) + ``NPC.cs.4084`` (``" loves '{0}'?"``):
    - Non-empty ``game_relation`` (e.g. ``"rival"``) -> ``"my rival"``
    - Empty / ``"friend"`` -> refers to ``other_npc`` directly by name.
    """
    speaker = (npc_name or "").strip()
    target = (other_npc or "").strip() or "someone"
    item = (sample_item or "").strip() or "Amethyst"
    relation_label = _display_relation_for_preview(game_relation)
    subject = f"my {relation_label}" if relation_label else target
    sentence = f"Did you know that {subject} loves '{item}'?"
    if speaker:
        return f'{speaker}: "{sentence}"'
    return sentence


# === NPC ID Resolution & Export Eligibility ===

def resolve_social_npc_id(link: SocialLink | Mapping[str, Any]) -> str:
    """Resolve the target villager internal ID for a ``SocialLink`` or relationship dict."""
    if isinstance(link, SocialLink):
        story = link.story
        name = link.name
        export_to_game = link.export_to_game
    elif isinstance(link, Mapping):
        raw_story = link.get("story")
        story = raw_story if isinstance(raw_story, Mapping) else {}
        name = str(link.get("name", "") or "")
        export_to_game = _infer_export_to_game(link, story)
    else:
        return ""

    if story.get("kind") == "personal":
        return ""
    raw_target = story.get("target")
    if isinstance(raw_target, str) and raw_target.strip():
        target = raw_target.strip()
        if target.casefold() != "farmer":
            return target
        if not export_to_game:
            return ""
    cleaned_name = name.strip()
    if cleaned_name.casefold() == "farmer":
        return ""
    return cleaned_name


def _infer_export_to_game(entry: Mapping[str, Any], story: Mapping[str, Any]) -> bool:
    if "export_to_game" in entry and type(entry["export_to_game"]) is bool:
        return entry["export_to_game"]
    if story.get("kind") == "personal":
        return False
    raw_target = story.get("target")
    if isinstance(raw_target, str) and raw_target.strip().casefold() == "farmer":
        return False
    return True


def _self_ids_from_character(character: Mapping[str, Any] | None) -> set[str]:
    if not isinstance(character, Mapping):
        return set()
    ids: set[str] = set()
    internal = str(character.get("internal_name", "") or "").strip()
    if internal:
        ids.add(internal)
        try:
            from .story import exported_npc_id
            exported = exported_npc_id(character)
            if exported:
                ids.add(exported)
        except Exception:
            pass
    return ids


def exports_to_friends_and_family(
    link: SocialLink | Mapping[str, Any],
    character: Mapping[str, Any] | None = None,
) -> bool:
    """Return True if this relationship link exports cleanly into ``Data/Characters`` ``FriendsAndFamily``."""
    if isinstance(link, SocialLink):
        if not link.export_to_game or link.story.get("kind") == "personal":
            return False
    elif isinstance(link, Mapping):
        raw_story = link.get("story")
        story = raw_story if isinstance(raw_story, Mapping) else {}
        if not _infer_export_to_game(link, story) or story.get("kind") == "personal":
            return False
    else:
        return False

    npc_id = resolve_social_npc_id(link)
    if not npc_id or npc_id.casefold() == "farmer" or not _NPC_IDENTIFIER_RE.fullmatch(npc_id):
        return False
    self_ids = _self_ids_from_character(character)
    if npc_id in self_ids:
        return False
    return True


# === Lossless Parse & Serialize ===

def _extract_raw_list(
    raw_relationships: Sequence[Mapping[str, Any] | SocialLink] | Mapping[str, Any] | None,
) -> tuple[Sequence[Any], set[str]]:
    if raw_relationships is None:
        return (), set()
    if isinstance(raw_relationships, Mapping):
        self_ids = _self_ids_from_character(raw_relationships)
        rel_list = raw_relationships.get("relationships", ())
        if isinstance(rel_list, Sequence) and not isinstance(rel_list, (str, bytes)):
            return rel_list, self_ids
        return (), self_ids
    if isinstance(raw_relationships, Sequence) and not isinstance(raw_relationships, (str, bytes)):
        return raw_relationships, set()
    return (), set()


def parse_social_circle(
    raw_relationships: Sequence[Mapping[str, Any] | SocialLink] | Mapping[str, Any] | None,
) -> tuple[SocialLink, ...]:
    """Parse ``character['relationships']`` into frozen ``SocialLink`` tuples losslessly.

    Preserves 100% of existing relationship fields (including full ``story`` outlines
    and unknown extension keys) while populating ``game_relation`` and ``export_to_game``.
    """
    items, _ = _extract_raw_list(raw_relationships)
    links: list[SocialLink] = []
    for entry in items:
        if isinstance(entry, SocialLink):
            links.append(entry)
            continue
        if not isinstance(entry, Mapping):
            continue
        raw_story = entry.get("story")
        story = copy.deepcopy(dict(raw_story)) if isinstance(raw_story, Mapping) else {}
        relation = str(entry.get("relation", "Friend") if entry.get("relation") is not None else "Friend")
        if "game_relation" in entry and entry["game_relation"] is not None:
            game_relation = str(entry["game_relation"])
        else:
            game_relation = normalize_game_relation(relation)
        export_to_game = _infer_export_to_game(entry, story)
        extra = {
            k: copy.deepcopy(v)
            for k, v in entry.items()
            if k not in _CANONICAL_LINK_KEYS
        }
        links.append(
            SocialLink(
                id=str(entry.get("id", "") or ""),
                name=str(entry.get("name", "") or ""),
                relation=relation,
                game_relation=game_relation,
                export_to_game=export_to_game,
                description=str(entry.get("description", "") or ""),
                story=story,
                extra=extra,
            )
        )
    return tuple(links)


def serialize_social_circle(
    links: Sequence[SocialLink | Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Serialize ``SocialLink`` objects back to ``character['relationships']`` dicts losslessly."""
    parsed = parse_social_circle(links)
    result: list[dict[str, Any]] = []
    for link in parsed:
        record: dict[str, Any] = copy.deepcopy(link.extra) if link.extra else {}
        record["id"] = link.id
        record["name"] = link.name
        record["relation"] = link.relation
        record["game_relation"] = link.game_relation
        record["export_to_game"] = link.export_to_game
        record["description"] = link.description
        if link.story:
            record["story"] = copy.deepcopy(link.story)
        result.append(record)
    return result


# === Compiler & Validator ===

def compile_friends_and_family(
    links: Sequence[SocialLink | Mapping[str, Any]] | Mapping[str, Any] | None,
    *,
    self_npc_ids: Collection[str] = (),
) -> dict[str, str]:
    """Compile Stardew 1.6 ``Data/Characters`` ``FriendsAndFamily`` dict.

    Returns ``{npc_internal_name: normalized_game_relation}`` for every link with
    ``export_to_game=True`` targeting a valid non-farmer, non-self NPC.
    """
    raw_items, inferred_self = _extract_raw_list(links)
    excluded_self = {s.strip() for s in (*inferred_self, *self_npc_ids) if isinstance(s, str) and s.strip()}
    parsed = parse_social_circle(raw_items)

    compiled: dict[str, str] = {}
    for link in parsed:
        if not link.export_to_game or link.story.get("kind") == "personal":
            continue
        npc_id = resolve_social_npc_id(link)
        if not npc_id or npc_id.casefold() == "farmer":
            continue
        if npc_id in excluded_self or not _NPC_IDENTIFIER_RE.fullmatch(npc_id):
            continue
        compiled[npc_id] = normalize_game_relation(link.game_relation)
    return compiled


def social_circle_structure_issues(raw: Any) -> list[dict[str, str]]:
    """Validate structural bounds on raw relationship ``game_relation`` / ``export_to_game`` fields."""
    issues: list[dict[str, str]] = []
    if raw is None:
        return issues
    items = raw.get("relationships", []) if isinstance(raw, Mapping) else raw
    if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
        issues.append({"level": "error", "field": "relationships", "message": "Relationships must be a list."})
        return issues
    for idx, entry in enumerate(items):
        prefix = f"relationships.{idx}"
        if not isinstance(entry, Mapping):
            issues.append({"level": "error", "field": prefix, "message": "Each social link must be an object."})
            continue
        if "game_relation" in entry and entry["game_relation"] is not None:
            if not _valid_text(entry["game_relation"], _MAX_RELATION_LEN):
                issues.append({
                    "level": "error",
                    "field": f"{prefix}.game_relation",
                    "message": f"Game relation must be valid text of at most {_MAX_RELATION_LEN} characters.",
                })
        if "export_to_game" in entry and entry["export_to_game"] is not None:
            if type(entry["export_to_game"]) is not bool:
                issues.append({
                    "level": "error",
                    "field": f"{prefix}.export_to_game",
                    "message": "Choose true or false for export_to_game.",
                })
    return issues


def validate_social_circle(
    links: Sequence[SocialLink | Mapping[str, Any]] | Mapping[str, Any] | None,
    *,
    self_npc_ids: Collection[str] = (),
) -> list[dict[str, str]]:
    """Validate social circle links for Stardew 1.6 ``FriendsAndFamily`` issues.

    Catches blank names, invalid NPC identifiers, self/farmer targets marked for
    export, duplicate NPC targets, invalid ``"my "`` prefixes, literal ``"friend"``,
    and trailing punctuation in ``game_relation``.
    """
    issues: list[dict[str, str]] = []
    if links is None:
        return issues

    raw_items, inferred_self = _extract_raw_list(links)
    excluded_self = {s.strip() for s in (*inferred_self, *self_npc_ids) if isinstance(s, str) and s.strip()}

    # Structural check on raw dict items first
    for idx, entry in enumerate(raw_items):
        if isinstance(entry, Mapping):
            issues.extend(
                {**item, "field": item["field"].replace("relationships.0", f"relationships.{idx}", 1)}
                for item in social_circle_structure_issues([entry])
            )

    parsed = parse_social_circle(raw_items)
    seen_targets: dict[str, int] = {}

    for idx, link in enumerate(parsed):
        prefix = f"relationships.{idx}"

        if not _valid_text(link.name, _MAX_RELATION_LEN):
            issues.append({
                "level": "error",
                "field": f"{prefix}.name",
                "message": f"Name must be valid text of at most {_MAX_RELATION_LEN} characters.",
            })
        if not _valid_text(link.relation, _MAX_RELATION_LEN):
            issues.append({
                "level": "error",
                "field": f"{prefix}.relation",
                "message": f"Relation label must be valid text of at most {_MAX_RELATION_LEN} characters.",
            })
        if not _valid_text(link.game_relation, _MAX_RELATION_LEN):
            issues.append({
                "level": "error",
                "field": f"{prefix}.game_relation",
                "message": f"Game relation must be valid text of at most {_MAX_RELATION_LEN} characters.",
            })
        if not _valid_text(link.description, _MAX_DESCRIPTION_LEN):
            issues.append({
                "level": "error",
                "field": f"{prefix}.description",
                "message": f"Description must be valid text of at most {_MAX_DESCRIPTION_LEN} characters.",
            })

        if not link.export_to_game:
            continue

        if link.story.get("kind") == "personal":
            issues.append({
                "level": "warning",
                "field": f"{prefix}.export_to_game",
                "message": "Personal arcs do not export to FriendsAndFamily; turn off export_to_game.",
            })
            continue

        raw_name = link.name.strip()
        raw_target = str(link.story.get("target", "") or "").strip() if isinstance(link.story, Mapping) else ""
        if raw_name.casefold() == "farmer" or (raw_target.casefold() == "farmer" and not raw_name):
            issues.append({
                "level": "error",
                "field": f"{prefix}.name",
                "message": "The farmer cannot be exported in Data/Characters FriendsAndFamily; turn off export_to_game.",
            })
            continue

        npc_id = resolve_social_npc_id(link)
        if not npc_id:
            issues.append({
                "level": "error",
                "field": f"{prefix}.name",
                "message": "Enter a villager's internal name before exporting this social link.",
            })
            continue

        if npc_id in excluded_self:
            issues.append({
                "level": "error",
                "field": f"{prefix}.name",
                "message": f"A character cannot list themselves ('{npc_id}') in FriendsAndFamily.",
            })
            continue

        if not _NPC_IDENTIFIER_RE.fullmatch(npc_id):
            issues.append({
                "level": "error",
                "field": f"{prefix}.name",
                "message": f"'{npc_id}' is not a valid Stardew NPC internal name (avoid spaces or special characters).",
            })
            continue

        folded = npc_id.casefold()
        if folded in seen_targets:
            issues.append({
                "level": "error",
                "field": f"{prefix}.name",
                "message": f"Duplicate social link for '{npc_id}' (already defined at entry #{seen_targets[folded] + 1}).",
            })
        else:
            seen_targets[folded] = idx

        # Grammar checks on authored game_relation
        raw_rel = link.game_relation.strip()
        if raw_rel and not _LOCALIZED_TOKEN_RE.fullmatch(raw_rel):
            if _LEADING_MY_RE.match(raw_rel):
                suggested = normalize_game_relation(raw_rel)
                hint = f'"{suggested}"' if suggested else '"" (blank for friend)'
                issues.append({
                    "level": "warning",
                    "field": f"{prefix}.game_relation",
                    "message": (
                        f'"{raw_rel}" starts with "my ". Stardew Valley already inserts "my " '
                        f'("my {{0}}") in gossip dialogue; use {hint} instead.'
                    ),
                })
            elif raw_rel.casefold() in _FRIEND_ALIASES:
                issues.append({
                    "level": "warning",
                    "field": f"{prefix}.game_relation",
                    "message": (
                        f'"{raw_rel}" should be left blank ("") so Stardew names {npc_id} directly '
                        'instead of saying "my friend".'
                    ),
                })
            elif _TRAILING_PUNCT_RE.search(raw_rel):
                issues.append({
                    "level": "warning",
                    "field": f"{prefix}.game_relation",
                    "message": f'Remove trailing punctuation from "{raw_rel}" so Stardew inserts it cleanly into "my {{0}}".',
                })

    return issues


social_circle_issues = validate_social_circle


__all__ = [
    "SocialLink",
    "VANILLA_RELATIVE_PRESETS",
    "compile_friends_and_family",
    "exports_to_friends_and_family",
    "normalize_game_relation",
    "parse_social_circle",
    "preview_gossip_sentence",
    "resolve_social_npc_id",
    "sanitize_game_relation",
    "serialize_social_circle",
    "social_circle_issues",
    "social_circle_structure_issues",
    "validate_social_circle",
]
