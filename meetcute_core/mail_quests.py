"""Pure-Python mailbox letters, trigger actions, and story quests for Stardew 1.6.15.

Zero Qt or network dependencies. Encodes every verified 1.6.15 runtime invariant
directly in immutable domain models and pure compilers:
- Single structured ``MailAttachment`` per letter (preventing multi-`%item` bugs).
- ``%item cookingRecipe <Space Name> %%`` preserves spaces (NEVER underscores);
  ``%item craftingRecipe <Under_Score_Name> %%`` converts spaces to underscores
  (matching `LetterViewerMenu.HandleItemCommand` bytecode).
- Exact 10 valid `[textcolor ...]` names and `[letterbg 0..4]`.
- Exact 10 runtime-supported `Data/Quests` types (strictly rejecting broken
  `"Fishing"`), enforcing mandatory field 9 `reaction_text` for `ItemDelivery`,
  `LostItem`, and `SecretLostItem`, and blocking `/` inside quest fields.
- `Data/TriggerActions` entries always set `"Id"` verbatim equal to the Content
  Patcher `Entries` dictionary key, using `Trigger: "DayEnding"` + `AddMail Current
  <key>` for next-morning delivery or `Trigger: "DayStarted"` + `AddMail Current
  <key> Now` when `send_same_day=True`.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
import re
from typing import Any, Literal
import uuid

from .custom_items import (
    CustomItem,
    CustomRecipe,
    recipe_key_for,
    resolve_item_ref,
)
from .story import StoryEvent, event_game_id

__all__ = [
    "MAIL_ATTACHMENT_KINDS",
    "MAIL_BACKGROUNDS",
    "MAIL_RELATIONSHIPS",
    "MAIL_SEASONS",
    "MAIL_TEXT_COLORS",
    "MAIL_TRIGGER_KINDS",
    "MailAttachment",
    "MailAttachmentKind",
    "MailLetter",
    "MailQuestError",
    "MailTrigger",
    "MailTriggerKind",
    "QUEST_START_MODES",
    "QuestStartMode",
    "REACTION_REQUIRED_QUEST_TYPES",
    "StoryQuest",
    "VALID_QUEST_TYPES",
    "compile_mail_and_quest_patches",
    "compile_mail_entry",
    "compile_quest_entry",
    "decode_mail_body",
    "encode_mail_body",
    "mail_key_for",
    "parse_mail_letters",
    "parse_story_quests",
    "quest_key_for",
    "serialize_mail_letters",
    "serialize_story_quests",
    "trigger_key_for_mail",
    "trigger_key_for_quest",
    "validate_mail_and_quests",
]

MAIL_BACKGROUNDS: tuple[int, ...] = (0, 1, 2, 3, 4)
MAIL_TEXT_COLORS: tuple[str, ...] = (
    "black",
    "blue",
    "red",
    "purple",
    "white",
    "orange",
    "green",
    "cyan",
    "gray",
    "jojablue",
)
MailAttachmentKind = Literal[
    "none",
    "item",
    "cooking_recipe",
    "crafting_recipe",
    "money",
    "quest",
    "conversation_topic",
]
MAIL_ATTACHMENT_KINDS: tuple[MailAttachmentKind, ...] = (
    "none",
    "item",
    "cooking_recipe",
    "crafting_recipe",
    "money",
    "quest",
    "conversation_topic",
)
MailTriggerKind = Literal["hearts", "event", "season_day", "manual"]
MAIL_TRIGGER_KINDS: tuple[MailTriggerKind, ...] = ("hearts", "event", "season_day", "manual")
MAIL_SEASONS: tuple[str, ...] = ("spring", "summer", "fall", "winter")
MAIL_RELATIONSHIPS: tuple[str, ...] = ("any", "unmarried", "dating", "married")

# Exact 10 runtime-supported types in Quest.getQuestFromId (broken 'Fishing' excluded).
VALID_QUEST_TYPES: tuple[str, ...] = (
    "ItemDelivery",
    "Location",
    "Basic",
    "Social",
    "ItemHarvest",
    "Crafting",
    "Monster",
    "Building",
    "LostItem",
    "SecretLostItem",
)
REACTION_REQUIRED_QUEST_TYPES: frozenset[str] = frozenset({
    "ItemDelivery",
    "LostItem",
    "SecretLostItem",
})
QuestStartMode = Literal["mail", "event", "trigger", "manual"]
QUEST_START_MODES: tuple[QuestStartMode, ...] = ("mail", "event", "trigger", "manual")

_SLUG_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}\Z")
_RAW_ITEM_CMD_RE = re.compile(r"%item\b", re.IGNORECASE)
_RAW_TITLE_TAG_RE = re.compile(r"\[#\]")
_RAW_FORMAT_TAG_RE = re.compile(r"\[(?:letterbg|textcolor)\b", re.IGNORECASE)
_GENDER_RAW_RE = re.compile(r"\$\{([^{}]+)\}\$")
_GENDER_HUMAN_RE = re.compile(
    r"\{([^{}/$\n]+?)\s*/\s*([^{}/$\n]+?)(?:\s*/\s*([^{}/$\n]+?))?\}"
)

_ATTACHMENT_KNOWN_KEYS = frozenset({
    "kind",
    "item_id",
    "count",
    "recipe_name",
    "recipe_id",
    "quest_id",
    "money",
    "money_max",
    "topic_id",
    "topic_days",
    "immediate_quest",
})
_TRIGGER_KNOWN_KEYS = frozenset({
    "kind",
    "hearts",
    "event_id",
    "season",
    "day",
    "min_year",
    "send_same_day",
    "relationship",
    "extra_condition",
})
_LETTER_KNOWN_KEYS = frozenset({
    "id",
    "slug",
    "title",
    "body",
    "background",
    "text_color",
    "attachment",
    "trigger",
    "enabled",
    "custom_background_texture",
})
_QUEST_KNOWN_KEYS = frozenset({
    "id",
    "slug",
    "quest_type",
    "title",
    "description",
    "objective",
    "target_npc",
    "target_item_id",
    "target_location",
    "count",
    "reaction_text",
    "money_reward",
    "reward_description",
    "can_be_cancelled",
    "next_quest_id",
    "start_mode",
    "trigger_hearts",
    "start_hearts",
    "enabled",
    "target_monster",
    "target_building",
    "target_x",
    "target_y",
    "friendship_reward",
    "start_event_id",
})


class MailQuestError(ValueError):
    """Raised when a mail letter or story quest violates Stardew 1.6.15 contracts."""


def _valid_text(value: Any, maximum: int = 8000) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= maximum
        and "\x00" not in value
        and not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)
    )


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_slug(value: str, label: str) -> str:
    if not isinstance(value, str) or not _SLUG_RE.fullmatch(value.strip()):
        raise MailQuestError(
            f"{label} slug must start with a letter and use 1-48 letters, digits, or underscores."
        )
    return value.strip()


def _decode_gender_match(match: re.Match[str]) -> str:
    inner = match.group(1)
    parts = [p.strip() for p in re.split(r"[\^\u00a6]", inner)]
    if len(parts) < 2 or any(not p for p in parts):
        return match.group(0)
    return "{" + " / ".join(parts) + "}"


def _encode_gender_match(match: re.Match[str]) -> str:
    parts = [p.strip() for p in match.groups() if p is not None]
    if len(parts) < 2:
        return match.group(0)
    return "${" + "^".join(parts) + "}$"


def encode_mail_body(human_body: str) -> str:
    """Encode editor prose into Stardew 1.6.15 ``Data/mail`` body text."""
    if not isinstance(human_body, str) or not human_body:
        return ""
    text = human_body.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("{Farmer}", "@")
    text = _GENDER_HUMAN_RE.sub(_encode_gender_match, text)
    return text.replace("\n", "^")


def decode_mail_body(raw_body: str) -> str:
    """Decode Stardew ``Data/mail`` body text into human-editable prose."""
    if not isinstance(raw_body, str) or not raw_body:
        return ""
    # Decode ${m^f}$ BEFORE converting `^` line breaks so gender-switch carets stay intact.
    text = _GENDER_RAW_RE.sub(_decode_gender_match, raw_body)
    text = text.replace("^", "\n")
    return text.replace("@", "{Farmer}")


@dataclass(frozen=True)
class MailAttachment:
    """Single structured ``%item ... %%`` command attached to a ``MailLetter``."""

    kind: MailAttachmentKind = "none"
    item_id: str = ""
    count: int = 1
    recipe_name: str = ""
    quest_id: str = ""
    money: int = 0
    money_max: int = 0
    topic_id: str = ""
    topic_days: int = 4
    immediate_quest: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def recipe_id(self) -> str:
        return self.recipe_name


@dataclass(frozen=True)
class MailTrigger:
    """Delivery condition compiled into ``Data/TriggerActions``."""

    kind: MailTriggerKind = "hearts"
    hearts: int = 2
    event_id: str = ""
    season: str = "spring"
    day: int = 1
    min_year: int = 1
    send_same_day: bool = False
    relationship: str = "any"
    extra_condition: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MailLetter:
    """One mailbox letter compiled to ``Data/mail`` and optionally ``Data/TriggerActions``."""

    id: str
    slug: str
    title: str = ""
    body: str = ""
    background: int = 0
    text_color: str = "black"
    attachment: MailAttachment = field(default_factory=MailAttachment)
    trigger: MailTrigger = field(default_factory=MailTrigger)
    enabled: bool = True
    custom_background_texture: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class StoryQuest:
    """One Stardew Valley 1.6.15 quest compiled to ``Data/Quests``."""

    id: str
    slug: str
    quest_type: str = "ItemDelivery"
    title: str = ""
    description: str = ""
    objective: str = ""
    target_npc: str = "$npc"
    target_item_id: str = ""
    target_location: str = ""
    count: int = 1
    reaction_text: str = ""
    money_reward: int = 0
    reward_description: str = "-1"
    can_be_cancelled: bool = True
    next_quest_id: str = ""
    start_mode: QuestStartMode = "mail"
    trigger_hearts: int = 0
    enabled: bool = True
    target_monster: str = ""
    target_building: str = ""
    target_x: int = 0
    target_y: int = 0
    friendship_reward: int = 0
    start_event_id: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def start_hearts(self) -> int:
        return self.trigger_hearts


def mail_key_for(letter: MailLetter | str, *, mod_id_token: str = "{{ModId}}") -> str:
    """Return canonical ``Data/mail`` entry key ``{{ModId}}_mail_<slug>``."""
    slug = letter.slug if isinstance(letter, MailLetter) else letter
    return f"{mod_id_token}_mail_{_require_slug(slug, 'Mail letter')}"


def quest_key_for(quest: StoryQuest | str, *, mod_id_token: str = "{{ModId}}") -> str:
    """Return canonical ``Data/Quests`` entry key ``{{ModId}}_quest_<slug>``."""
    slug = quest.slug if isinstance(quest, StoryQuest) else quest
    return f"{mod_id_token}_quest_{_require_slug(slug, 'Story quest')}"


def trigger_key_for_mail(letter: MailLetter | str, *, mod_id_token: str = "{{ModId}}") -> str:
    """Return canonical ``Data/TriggerActions`` ID ``{{ModId}}_trigger_mail_<slug>``."""
    slug = letter.slug if isinstance(letter, MailLetter) else letter
    return f"{mod_id_token}_trigger_mail_{_require_slug(slug, 'Mail letter')}"


def trigger_key_for_quest(quest: StoryQuest | str, *, mod_id_token: str = "{{ModId}}") -> str:
    """Return canonical ``Data/TriggerActions`` ID ``{{ModId}}_trigger_quest_<slug>``."""
    slug = quest.slug if isinstance(quest, StoryQuest) else quest
    return f"{mod_id_token}_trigger_quest_{_require_slug(slug, 'Story quest')}"


def _parse_attachment(raw: Any) -> MailAttachment:
    if isinstance(raw, MailAttachment):
        return raw
    if not isinstance(raw, Mapping):
        return MailAttachment()
    extra = {k: deepcopy(v) for k, v in raw.items() if k not in _ATTACHMENT_KNOWN_KEYS}
    kind: Any = str(raw.get("kind", "none") or "none")
    item_id = str(raw.get("item_id", "") or "")
    count = raw["count"] if _is_int(raw.get("count")) else 1
    recipe_name = str(raw.get("recipe_name", raw.get("recipe_id", "")) or "")
    quest_id = str(raw.get("quest_id", "") or "")
    money = raw["money"] if _is_int(raw.get("money")) else 0
    money_max = raw["money_max"] if _is_int(raw.get("money_max")) else 0
    topic_id = str(raw.get("topic_id", "") or "")
    topic_days = raw["topic_days"] if _is_int(raw.get("topic_days")) else 4
    immediate_quest = bool(raw.get("immediate_quest", False))
    return MailAttachment(
        kind=kind,
        item_id=item_id,
        count=count,
        recipe_name=recipe_name,
        quest_id=quest_id,
        money=money,
        money_max=money_max,
        topic_id=topic_id,
        topic_days=topic_days,
        immediate_quest=immediate_quest,
        extra=extra,
    )


def _serialize_attachment(attachment: MailAttachment) -> dict[str, Any]:
    out = deepcopy(attachment.extra)
    out.update({
        "kind": attachment.kind,
        "item_id": attachment.item_id,
        "count": attachment.count,
        "recipe_name": attachment.recipe_name,
        "quest_id": attachment.quest_id,
        "money": attachment.money,
        "money_max": attachment.money_max,
        "topic_id": attachment.topic_id,
        "topic_days": attachment.topic_days,
        "immediate_quest": attachment.immediate_quest,
    })
    return out


def _parse_trigger(raw: Any) -> MailTrigger:
    if isinstance(raw, MailTrigger):
        return raw
    if not isinstance(raw, Mapping):
        return MailTrigger()
    extra = {k: deepcopy(v) for k, v in raw.items() if k not in _TRIGGER_KNOWN_KEYS}
    raw_kind = str(raw.get("kind", "hearts") or "hearts")
    if raw_kind == "event_id":
        raw_kind = "event"
    kind: Any = raw_kind
    hearts = raw["hearts"] if _is_int(raw.get("hearts")) else 2
    event_id = str(raw.get("event_id", "") or "")
    season = str(raw.get("season", "spring") or "spring").lower()
    day = raw["day"] if _is_int(raw.get("day")) else 1
    min_year = raw["min_year"] if _is_int(raw.get("min_year")) else 1
    send_same_day = bool(raw.get("send_same_day", False))
    relationship = str(raw.get("relationship", "any") or "any")
    extra_condition = str(raw.get("extra_condition", "") or "")
    return MailTrigger(
        kind=kind,
        hearts=hearts,
        event_id=event_id,
        season=season,
        day=day,
        min_year=min_year,
        send_same_day=send_same_day,
        relationship=relationship,
        extra_condition=extra_condition,
        extra=extra,
    )


def _serialize_trigger(trigger: MailTrigger) -> dict[str, Any]:
    out = deepcopy(trigger.extra)
    out.update({
        "kind": trigger.kind,
        "hearts": trigger.hearts,
        "event_id": trigger.event_id,
        "season": trigger.season,
        "day": trigger.day,
        "min_year": trigger.min_year,
        "send_same_day": trigger.send_same_day,
        "relationship": trigger.relationship,
        "extra_condition": trigger.extra_condition,
    })
    return out


def parse_mail_letters(raw: Any) -> tuple[MailLetter, ...]:
    """Parse raw JSON list of mail letters into immutable ``MailLetter`` records."""
    if not raw or not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    parsed: list[MailLetter] = []
    for entry in raw:
        if isinstance(entry, MailLetter):
            parsed.append(entry)
            continue
        if not isinstance(entry, Mapping):
            continue
        extra = {k: deepcopy(v) for k, v in entry.items() if k not in _LETTER_KNOWN_KEYS}
        letter_id = str(entry.get("id") or uuid.uuid4())
        slug = str(entry.get("slug", "") or "")
        title = str(entry.get("title", "") or "")
        body = str(entry.get("body", "") or "")
        background = entry["background"] if _is_int(entry.get("background")) else 0
        text_color = str(entry.get("text_color", "black") or "black").lower()
        attachment = _parse_attachment(entry.get("attachment"))
        trigger = _parse_trigger(entry.get("trigger"))
        enabled = bool(entry.get("enabled", True))
        custom_bg = str(entry.get("custom_background_texture", "") or "")
        parsed.append(
            MailLetter(
                id=letter_id,
                slug=slug,
                title=title,
                body=body,
                background=background,
                text_color=text_color,
                attachment=attachment,
                trigger=trigger,
                enabled=enabled,
                custom_background_texture=custom_bg,
                extra=extra,
            )
        )
    return tuple(parsed)


def serialize_mail_letters(letters: Sequence[MailLetter]) -> list[dict[str, Any]]:
    """Serialize ``MailLetter`` records to JSON-compatible dicts losslessly."""
    result: list[dict[str, Any]] = []
    for letter in letters:
        out = deepcopy(letter.extra)
        out.update({
            "id": letter.id,
            "slug": letter.slug,
            "title": letter.title,
            "body": letter.body,
            "background": letter.background,
            "text_color": letter.text_color,
            "attachment": _serialize_attachment(letter.attachment),
            "trigger": _serialize_trigger(letter.trigger),
            "enabled": letter.enabled,
            "custom_background_texture": letter.custom_background_texture,
        })
        result.append(out)
    return result


def parse_story_quests(raw: Any) -> tuple[StoryQuest, ...]:
    """Parse raw JSON list of story quests into immutable ``StoryQuest`` records."""
    if not raw or not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    parsed: list[StoryQuest] = []
    for entry in raw:
        if isinstance(entry, StoryQuest):
            parsed.append(entry)
            continue
        if not isinstance(entry, Mapping):
            continue
        extra = {k: deepcopy(v) for k, v in entry.items() if k not in _QUEST_KNOWN_KEYS}
        quest_id = str(entry.get("id") or uuid.uuid4())
        slug = str(entry.get("slug", "") or "")
        quest_type = str(entry.get("quest_type", "ItemDelivery") or "ItemDelivery")
        title = str(entry.get("title", "") or "")
        description = str(entry.get("description", "") or "")
        objective = str(entry.get("objective", "") or "")
        target_npc = str(entry.get("target_npc", "$npc") or "$npc")
        target_item_id = str(entry.get("target_item_id", "") or "")
        target_location = str(entry.get("target_location", "") or "")
        count = entry["count"] if _is_int(entry.get("count")) else 1
        reaction_text = str(entry.get("reaction_text", "") or "")
        money_reward = entry["money_reward"] if _is_int(entry.get("money_reward")) else 0
        reward_description = str(entry.get("reward_description", "-1") or "-1")
        can_be_cancelled = bool(entry.get("can_be_cancelled", True))
        next_quest_id = str(entry.get("next_quest_id", "") or "")
        raw_start_mode = str(entry.get("start_mode", "mail") or "mail")
        if raw_start_mode == "hearts":
            raw_start_mode = "trigger"
        start_mode: Any = raw_start_mode
        raw_hearts = entry.get("trigger_hearts", entry.get("start_hearts", 0))
        trigger_hearts = raw_hearts if _is_int(raw_hearts) else 0
        enabled = bool(entry.get("enabled", True))
        target_monster = str(entry.get("target_monster", "") or "")
        target_building = str(entry.get("target_building", "") or "")
        target_x = entry["target_x"] if _is_int(entry.get("target_x")) else 0
        target_y = entry["target_y"] if _is_int(entry.get("target_y")) else 0
        friendship_reward = entry["friendship_reward"] if _is_int(entry.get("friendship_reward")) else 0
        start_event_id = str(entry.get("start_event_id", "") or "")
        parsed.append(
            StoryQuest(
                id=quest_id,
                slug=slug,
                quest_type=quest_type,
                title=title,
                description=description,
                objective=objective,
                target_npc=target_npc,
                target_item_id=target_item_id,
                target_location=target_location,
                count=count,
                reaction_text=reaction_text,
                money_reward=money_reward,
                reward_description=reward_description,
                can_be_cancelled=can_be_cancelled,
                next_quest_id=next_quest_id,
                start_mode=start_mode,
                trigger_hearts=trigger_hearts,
                enabled=enabled,
                target_monster=target_monster,
                target_building=target_building,
                target_x=target_x,
                target_y=target_y,
                friendship_reward=friendship_reward,
                start_event_id=start_event_id,
                extra=extra,
            )
        )
    return tuple(parsed)


def serialize_story_quests(quests: Sequence[StoryQuest]) -> list[dict[str, Any]]:
    """Serialize ``StoryQuest`` records to JSON-compatible dicts losslessly."""
    result: list[dict[str, Any]] = []
    for quest in quests:
        out = deepcopy(quest.extra)
        out.update({
            "id": quest.id,
            "slug": quest.slug,
            "quest_type": quest.quest_type,
            "title": quest.title,
            "description": quest.description,
            "objective": quest.objective,
            "target_npc": quest.target_npc,
            "target_item_id": quest.target_item_id,
            "target_location": quest.target_location,
            "count": quest.count,
            "reaction_text": quest.reaction_text,
            "money_reward": quest.money_reward,
            "reward_description": quest.reward_description,
            "can_be_cancelled": quest.can_be_cancelled,
            "next_quest_id": quest.next_quest_id,
            "start_mode": quest.start_mode,
            "trigger_hearts": quest.trigger_hearts,
            "enabled": quest.enabled,
            "target_monster": quest.target_monster,
            "target_building": quest.target_building,
            "target_x": quest.target_x,
            "target_y": quest.target_y,
            "friendship_reward": quest.friendship_reward,
            "start_event_id": quest.start_event_id,
        })
        result.append(out)
    return result


def _match_custom_recipe(
    recipe_ref: str,
    custom_recipes: Sequence[CustomRecipe],
    custom_items: Sequence[CustomItem],
) -> tuple[CustomRecipe, CustomItem | None] | None:
    token = recipe_ref.strip()
    if not token:
        return None
    items_by_id = {item.id: item for item in custom_items}
    items_by_slug = {item.slug: item for item in custom_items}
    token_underscored = re.sub(r"\s+", "_", token)
    token_spaced = token.replace("_", " ")
    for recipe in custom_recipes:
        item = items_by_id.get(recipe.item_id) or items_by_slug.get(recipe.item_id)
        rkey = recipe_key_for(recipe, item)
        candidates = {
            recipe.id,
            recipe.item_id,
            rkey,
            recipe.display_name.strip(),
        }
        if item is not None:
            candidates.add(item.slug)
            candidates.add(item.display_name.strip())
        if token in candidates or token_underscored in candidates or token_spaced in candidates:
            return (recipe, item)
    return None


def _match_quest(
    quest_ref: str,
    quests: Sequence[StoryQuest],
    *,
    mod_id_token: str = "{{ModId}}",
) -> StoryQuest | None:
    token = quest_ref.strip()
    if not token:
        return None
    for quest in quests:
        if token in (quest.id, quest.slug):
            return quest
        if _SLUG_RE.fullmatch(quest.slug):
            if token == quest_key_for(quest, mod_id_token=mod_id_token):
                return quest
            if token == quest_key_for(quest, mod_id_token="{{ModId}}"):
                return quest
    return None


def _match_event(event_ref: str, events: Sequence[Any]) -> Any | None:
    token = event_ref.strip()
    if not token:
        return None
    for ev in events:
        if isinstance(ev, str):
            if token == ev.strip():
                return ev
        elif isinstance(ev, StoryEvent):
            if token in (ev.id, ev.game_event_slug) or (
                ev.game_event_slug and token == f"{{{{ModId}}}}_{ev.game_event_slug}"
            ):
                return ev
        elif isinstance(ev, Mapping):
            ev_id = str(ev.get("id", "") or "")
            ev_slug = str(ev.get("game_event_slug", "") or "")
            ev_game_id = str(ev.get("game_id", "") or "")
            if token in (ev_id, ev_slug, ev_game_id) or (
                ev_slug and token == f"{{{{ModId}}}}_{ev_slug}"
            ):
                return ev
    return None


def _resolve_event_game_key(
    event_ref: str,
    events: Sequence[Any],
    *,
    character: Mapping[str, Any] | None = None,
    mod_id_token: str = "{{ModId}}",
) -> str:
    matched = _match_event(event_ref, events)
    if matched is not None:
        if isinstance(matched, str):
            return matched.strip()
        if character is not None:
            resolved = event_game_id(matched, character)
            return resolved.replace("{{ModId}}", mod_id_token)
        if isinstance(matched, StoryEvent):
            if matched.game_event_slug:
                return f"{mod_id_token}_{matched.game_event_slug}"
            return matched.id
        if isinstance(matched, Mapping):
            if matched.get("game_id"):
                return str(matched["game_id"]).replace("{{ModId}}", mod_id_token)
            if matched.get("game_event_slug"):
                return f"{mod_id_token}_{matched['game_event_slug']}"
            if matched.get("id"):
                return str(matched["id"])
    return event_ref.strip()


def validate_mail_and_quests(
    letters: Sequence[MailLetter],
    quests: Sequence[StoryQuest],
    *,
    custom_items: Sequence[CustomItem] = (),
    custom_recipes: Sequence[CustomRecipe] = (),
    events: Sequence[Any] = (),
) -> list[dict[str, str]]:
    """Validate mailbox letters and story quests against Stardew 1.6.15 constraints."""
    issues: list[dict[str, str]] = []

    def add(level: str, field_name: str, message: str) -> None:
        issues.append({"level": level, "field": field_name, "message": message})

    items_by_slug = {item.slug: item for item in custom_items}
    items_by_id = {item.id: item for item in custom_items}
    quests_by_id = {q.id: q for q in quests}
    quests_by_slug = {q.slug: q for q in quests}

    seen_quest_ids: set[str] = set()
    seen_quest_slugs: set[str] = set()

    for idx, quest in enumerate(quests):
        base = f"quests.{idx}"
        if not quest.id or not _valid_text(quest.id, 100):
            add("error", f"{base}.id", "Story quest needs a valid nonempty ID.")
        elif quest.id in seen_quest_ids:
            add("error", f"{base}.id", f"Duplicate story quest ID '{quest.id}'.")
        else:
            seen_quest_ids.add(quest.id)

        if not isinstance(quest.slug, str) or not _SLUG_RE.fullmatch(quest.slug):
            add(
                "error",
                f"{base}.slug",
                "Quest slug must start with a letter and use 1-48 letters, digits, or underscores.",
            )
        elif quest.slug in seen_quest_slugs:
            add("error", f"{base}.slug", f"Duplicate story quest slug '{quest.slug}'.")
        else:
            seen_quest_slugs.add(quest.slug)

        if quest.quest_type == "Fishing":
            add(
                "error",
                f"{base}.quest_type",
                "Stardew Valley 1.6 does not support 'Fishing' in Data/Quests; "
                "use 'ItemDelivery' or 'ItemHarvest' instead.",
            )
        elif quest.quest_type not in VALID_QUEST_TYPES:
            add(
                "error",
                f"{base}.quest_type",
                f"Quest type '{quest.quest_type}' must be one of: {', '.join(VALID_QUEST_TYPES)}.",
            )

        for fname, fval in (
            ("title", quest.title),
            ("description", quest.description),
            ("objective", quest.objective),
            ("reaction_text", quest.reaction_text),
            ("reward_description", quest.reward_description),
        ):
            if not _valid_text(fval, 2000):
                add("error", f"{base}.{fname}", f"Quest {fname} must be valid text (<= 2000 chars).")
            elif "/" in fval:
                add(
                    "error",
                    f"{base}.{fname}",
                    f"Quest {fname} cannot contain '/' because Stardew Valley uses '/' as the Data/Quests delimiter.",
                )

        if quest.enabled:
            if not quest.title.strip():
                add("error", f"{base}.title", "Enabled quest needs a title.")
            if not quest.description.strip():
                add("error", f"{base}.description", "Enabled quest needs a description.")
            if not quest.objective.strip():
                add("error", f"{base}.objective", "Enabled quest needs an objective.")

        if quest.quest_type in REACTION_REQUIRED_QUEST_TYPES and not quest.reaction_text.strip():
            add(
                "error",
                f"{base}.reaction_text",
                f"{quest.quest_type} quests require reaction_text (Data/Quests field 9 is mandatory in Stardew 1.6).",
            )

        if quest.quest_type in ("ItemDelivery", "ItemHarvest", "Crafting", "LostItem", "SecretLostItem"):
            if not quest.target_item_id.strip():
                add("error", f"{base}.target_item_id", f"{quest.quest_type} quest needs a target_item_id.")
            elif quest.target_item_id.strip().startswith("custom:"):
                cslug = quest.target_item_id.strip()[len("custom:") :].strip()
                if cslug not in items_by_slug:
                    add("error", f"{base}.target_item_id", f"Unknown custom item '{quest.target_item_id}'.")

        if quest.quest_type in ("Location", "LostItem") and not quest.target_location.strip():
            add("error", f"{base}.target_location", f"{quest.quest_type} quest needs a target_location.")
        if quest.quest_type == "Monster" and not quest.target_monster.strip():
            add("error", f"{base}.target_monster", "Monster quest needs a target_monster name.")
        if quest.quest_type == "Building" and not quest.target_building.strip():
            add("error", f"{base}.target_building", "Building quest needs a target_building type.")

        if not _is_int(quest.count) or quest.count < 1:
            add("error", f"{base}.count", "Quest count must be at least 1.")
        if not _is_int(quest.money_reward) or quest.money_reward < 0:
            add("error", f"{base}.money_reward", "Quest money reward must be a nonnegative integer.")
        if quest.start_mode not in QUEST_START_MODES:
            add("error", f"{base}.start_mode", f"Quest start_mode must be one of: {', '.join(QUEST_START_MODES)}.")
        elif quest.start_mode == "trigger":
            if not _is_int(quest.trigger_hearts) or not 0 <= quest.trigger_hearts <= 14:
                add("error", f"{base}.trigger_hearts", "Quest trigger_hearts must be between 0 and 14.")

        next_ref = quest.next_quest_id.strip()
        if next_ref and next_ref != "-1" and not next_ref.isdigit():
            matched_next = quests_by_id.get(next_ref) or quests_by_slug.get(next_ref)
            if matched_next is None:
                add("error", f"{base}.next_quest_id", f"Next quest '{next_ref}' was not found.")
            elif matched_next.id == quest.id:
                add("error", f"{base}.next_quest_id", "A quest cannot chain to itself.")

    seen_letter_ids: set[str] = set()
    seen_letter_slugs: set[str] = set()

    for idx, letter in enumerate(letters):
        base = f"mail.{idx}"
        if not letter.id or not _valid_text(letter.id, 100):
            add("error", f"{base}.id", "Mail letter needs a valid nonempty ID.")
        elif letter.id in seen_letter_ids:
            add("error", f"{base}.id", f"Duplicate mail letter ID '{letter.id}'.")
        else:
            seen_letter_ids.add(letter.id)

        if not isinstance(letter.slug, str) or not _SLUG_RE.fullmatch(letter.slug):
            add(
                "error",
                f"{base}.slug",
                "Mail slug must start with a letter and use 1-48 letters, digits, or underscores.",
            )
        elif letter.slug in seen_letter_slugs:
            add("error", f"{base}.slug", f"Duplicate mail letter slug '{letter.slug}'.")
        else:
            seen_letter_slugs.add(letter.slug)

        if not _valid_text(letter.title, 200):
            add("error", f"{base}.title", "Mail title must be valid text (<= 200 chars).")
        elif letter.enabled and not letter.title.strip():
            add("warning", f"{base}.title", "Adding a title populates the Collections -> Letters tab via '[#]Title'.")

        if not _valid_text(letter.body, 8000):
            add("error", f"{base}.body", "Mail body must be valid text (<= 8000 chars).")
        else:
            if letter.enabled and not letter.body.strip():
                add("error", f"{base}.body", "Enabled mail letter needs body text.")
            if _RAW_ITEM_CMD_RE.search(letter.body):
                add(
                    "error",
                    f"{base}.body",
                    "Do not embed raw '%item' commands in mail body; use the structured attachment "
                    "(Stardew Valley allows only one '%item' command per letter).",
                )
            if _RAW_TITLE_TAG_RE.search(letter.body):
                add(
                    "error",
                    f"{base}.body",
                    "Do not embed '[#]' in mail body; set the letter title field instead.",
                )
            if _RAW_FORMAT_TAG_RE.search(letter.body):
                add(
                    "error",
                    f"{base}.body",
                    "Do not embed '[letterbg]' or '[textcolor]' in mail body; use background and text_color fields.",
                )

        if not _is_int(letter.background) or letter.background not in MAIL_BACKGROUNDS:
            add("error", f"{base}.background", "Mail background must be an integer from 0 to 4.")
        if letter.custom_background_texture:
            if not _valid_text(letter.custom_background_texture, 200) or any(
                ch.isspace() or ch in "[]" for ch in letter.custom_background_texture
            ):
                add(
                    "error",
                    f"{base}.custom_background_texture",
                    "Custom background texture must be a single asset path token without spaces or brackets.",
                )
        if letter.text_color not in MAIL_TEXT_COLORS:
            add(
                "error",
                f"{base}.text_color",
                f"Mail text_color '{letter.text_color}' must be one of the 10 valid Stardew 1.6 colors: "
                f"{', '.join(MAIL_TEXT_COLORS)}.",
            )

        att = letter.attachment
        if att.kind not in MAIL_ATTACHMENT_KINDS:
            add("error", f"{base}.attachment.kind", f"Unknown attachment kind '{att.kind}'.")
        elif att.kind == "item":
            if not att.item_id.strip():
                add("error", f"{base}.attachment.item_id", "Item attachment needs an item_id.")
            elif att.item_id.strip().startswith("custom:"):
                cslug = att.item_id.strip()[len("custom:") :].strip()
                if cslug not in items_by_slug:
                    add("error", f"{base}.attachment.item_id", f"Unknown custom item '{att.item_id}'.")
            else:
                matched_ci = items_by_id.get(att.item_id.strip()) or items_by_slug.get(att.item_id.strip())
                if matched_ci is not None and matched_ci.placeholder:
                    add(
                        "warning",
                        f"{base}.attachment.item_id",
                        f"Attached custom item '{matched_ci.slug}' is still a placeholder without 16x16 art.",
                    )
            if not _is_int(att.count) or att.count < 1:
                add("error", f"{base}.attachment.count", "Item attachment count must be at least 1.")
        elif att.kind in ("cooking_recipe", "crafting_recipe"):
            expected_kind = "cooking" if att.kind == "cooking_recipe" else "crafting"
            if not att.recipe_name.strip():
                add("error", f"{base}.attachment.recipe_name", "Recipe attachment needs a recipe_name.")
            elif any(ch in att.recipe_name for ch in ("%", "^", "\n", "\r")):
                add("error", f"{base}.attachment.recipe_name", "Recipe name cannot contain '%', '^', or line breaks.")
            else:
                matched_rec = _match_custom_recipe(att.recipe_name, custom_recipes, custom_items)
                if matched_rec is None and att.recipe_name.strip().startswith("custom:"):
                    add(
                        "error",
                        f"{base}.attachment.recipe_name",
                        f"Unknown custom recipe '{att.recipe_name}'.",
                    )
                elif matched_rec is not None:
                    rec_obj, _ = matched_rec
                    if rec_obj.recipe_kind != expected_kind:
                        add(
                            "error",
                            f"{base}.attachment.recipe_name",
                            f"Attachment is '{att.kind}' but recipe '{att.recipe_name}' is a {rec_obj.recipe_kind} recipe.",
                        )
                    if rec_obj.unlock_mode == "hearts":
                        add(
                            "warning",
                            f"{base}.attachment.recipe_name",
                            "Custom recipe delivered via mail should use unlock_mode='mail' so Stardew does not "
                            "queue a duplicate <Npc>Cooking/<Npc>Crafting auto-mail.",
                        )
        elif att.kind == "money":
            if not _is_int(att.money) or att.money <= 0:
                add("error", f"{base}.attachment.money", "Money attachment amount must be greater than 0.")
            if not _is_int(att.money_max) or (att.money_max != 0 and att.money_max <= att.money):
                add("error", f"{base}.attachment.money_max", "money_max must be 0 (fixed amount) or greater than money.")
        elif att.kind == "quest":
            qref = att.quest_id.strip()
            if not qref:
                add("error", f"{base}.attachment.quest_id", "Quest attachment needs a quest_id.")
            elif not qref.isdigit():
                matched_q = _match_quest(qref, quests)
                if matched_q is None:
                    add("error", f"{base}.attachment.quest_id", f"Quest attachment references unknown quest '{qref}'.")
                elif letter.enabled and not matched_q.enabled:
                    add(
                        "error",
                        f"{base}.attachment.quest_id",
                        f"Enabled letter attaches disabled quest '{matched_q.slug}'.",
                    )
        elif att.kind == "conversation_topic":
            if not att.topic_id.strip() or any(ch.isspace() for ch in att.topic_id.strip()):
                add("error", f"{base}.attachment.topic_id", "Conversation topic ID must be a single token without spaces.")
            if not _is_int(att.topic_days) or att.topic_days < 1:
                add("error", f"{base}.attachment.topic_days", "Conversation topic duration must be at least 1 day.")

        trig = letter.trigger
        if trig.kind not in MAIL_TRIGGER_KINDS:
            add("error", f"{base}.trigger.kind", f"Mail trigger kind must be one of: {', '.join(MAIL_TRIGGER_KINDS)}.")
        elif trig.kind == "hearts":
            if not _is_int(trig.hearts) or not 0 <= trig.hearts <= 14:
                add("error", f"{base}.trigger.hearts", "Hearts trigger must be between 0 and 14.")
        elif trig.kind == "event":
            if not trig.event_id.strip():
                add("error", f"{base}.trigger.event_id", "Event mail trigger needs an event_id.")
            elif events:
                matched_ev = _match_event(trig.event_id, events)
                if matched_ev is None:
                    add("error", f"{base}.trigger.event_id", f"Mail trigger references unknown event '{trig.event_id}'.")
                else:
                    status = (
                        matched_ev.status
                        if isinstance(matched_ev, StoryEvent)
                        else (matched_ev.get("status") if isinstance(matched_ev, Mapping) else None)
                    )
                    if status == "draft":
                        add("warning", f"{base}.trigger.event_id", "Mail trigger points to an event that is still a draft.")
        elif trig.kind == "season_day":
            if trig.season.lower() not in MAIL_SEASONS:
                add("error", f"{base}.trigger.season", "Season must be spring, summer, fall, or winter.")
            if not _is_int(trig.day) or not 1 <= trig.day <= 28:
                add("error", f"{base}.trigger.day", "Day of month must be between 1 and 28.")
            if not _is_int(trig.min_year) or trig.min_year < 1:
                add("error", f"{base}.trigger.min_year", "Minimum year must be at least 1.")

        if trig.relationship not in MAIL_RELATIONSHIPS:
            add("error", f"{base}.trigger.relationship", "Relationship filter must be any, unmarried, dating, or married.")

    return issues


def _compile_attachment(
    attachment: MailAttachment,
    *,
    custom_items: Sequence[CustomItem] = (),
    custom_recipes: Sequence[CustomRecipe] = (),
    quests: Sequence[StoryQuest] = (),
    mod_id_token: str = "{{ModId}}",
) -> str:
    kind = attachment.kind
    if kind == "none":
        return ""
    if kind == "item":
        if not attachment.item_id.strip():
            raise MailQuestError("Item attachment requires a nonempty item_id.")
        resolved = resolve_item_ref(
            attachment.item_id,
            custom_items,
            mod_id_token=mod_id_token,
            qualified=True,
        )
        return f"%item id {resolved} {max(1, attachment.count)} %%"
    if kind == "cooking_recipe":
        if not attachment.recipe_name.strip():
            raise MailQuestError("Cooking recipe attachment requires a nonempty recipe_name.")
        matched = _match_custom_recipe(attachment.recipe_name, custom_recipes, custom_items)
        if matched is not None:
            rec, item = matched
            if rec.recipe_kind != "cooking":
                raise MailQuestError(f"Recipe '{attachment.recipe_name}' is not a cooking recipe.")
            key = recipe_key_for(rec, item)
        else:
            key = re.sub(r"\s+", " ", attachment.recipe_name.strip())
        # CRITICAL 1.6.15 RULE: cookingRecipe joins tokens with spaces and NEVER converts '_' -> ' '.
        return f"%item cookingRecipe {key} %%"
    if kind == "crafting_recipe":
        if not attachment.recipe_name.strip():
            raise MailQuestError("Crafting recipe attachment requires a nonempty recipe_name.")
        matched = _match_custom_recipe(attachment.recipe_name, custom_recipes, custom_items)
        if matched is not None:
            rec, item = matched
            if rec.recipe_kind != "crafting":
                raise MailQuestError(f"Recipe '{attachment.recipe_name}' is not a crafting recipe.")
            key = recipe_key_for(rec, item)
        else:
            key = attachment.recipe_name.strip()
        # CRITICAL 1.6.15 RULE: craftingRecipe reads ONLY args[0] and replaces '_' -> ' '.
        token = re.sub(r"\s+", "_", key)
        return f"%item craftingRecipe {token} %%"
    if kind == "money":
        if attachment.money <= 0:
            raise MailQuestError("Money attachment requires a positive amount.")
        if attachment.money_max > attachment.money:
            return f"%item money {attachment.money} {attachment.money_max} %%"
        return f"%item money {attachment.money} %%"
    if kind == "quest":
        qref = attachment.quest_id.strip()
        if not qref:
            raise MailQuestError("Quest attachment requires a nonempty quest_id.")
        matched_q = _match_quest(qref, quests, mod_id_token=mod_id_token)
        if matched_q is not None:
            qkey = quest_key_for(matched_q, mod_id_token=mod_id_token)
        elif qref.isdigit() or qref.startswith(f"{mod_id_token}_") or qref.startswith("{{ModId}}_"):
            qkey = qref
        else:
            qkey = quest_key_for(qref, mod_id_token=mod_id_token)
        return f"%item quest {qkey} true %%" if attachment.immediate_quest else f"%item quest {qkey} %%"
    if kind == "conversation_topic":
        topic = attachment.topic_id.strip()
        if not topic or any(ch.isspace() for ch in topic):
            raise MailQuestError("Conversation topic attachment requires a single-token topic_id.")
        return f"%item conversationTopic {topic} {max(1, attachment.topic_days)} %%"
    raise MailQuestError(f"Unsupported mail attachment kind '{kind}'.")


def compile_mail_entry(
    letter: MailLetter,
    *,
    custom_items: Sequence[CustomItem] = (),
    custom_recipes: Sequence[CustomRecipe] = (),
    quests: Sequence[StoryQuest] = (),
    mod_id_token: str = "{{ModId}}",
) -> str:
    """Compile a ``MailLetter`` into an exact Stardew Valley 1.6.15 ``Data/mail`` string."""
    if not _is_int(letter.background) or letter.background not in MAIL_BACKGROUNDS:
        raise MailQuestError("Mail background must be an integer from 0 to 4.")
    if letter.text_color not in MAIL_TEXT_COLORS:
        raise MailQuestError(f"Invalid Stardew 1.6 mail text color '{letter.text_color}'.")
    if _RAW_ITEM_CMD_RE.search(letter.body):
        raise MailQuestError("Mail body must not contain raw '%item'; use MailAttachment instead.")
    if _RAW_TITLE_TAG_RE.search(letter.body):
        raise MailQuestError("Mail body must not contain raw '[#]'; use letter.title instead.")
    if _RAW_FORMAT_TAG_RE.search(letter.body):
        raise MailQuestError(
            "Mail body must not contain raw '[letterbg]' or '[textcolor]'; use background and text_color fields."
        )

    prefix_parts: list[str] = []
    if letter.custom_background_texture.strip():
        prefix_parts.append(f"[letterbg {letter.custom_background_texture.strip()} {letter.background}]")
    elif letter.background != 0:
        prefix_parts.append(f"[letterbg {letter.background}]")
    if letter.text_color != "black":
        prefix_parts.append(f"[textcolor {letter.text_color}]")

    body = encode_mail_body(letter.body)
    attachment_cmd = _compile_attachment(
        letter.attachment,
        custom_items=custom_items,
        custom_recipes=custom_recipes,
        quests=quests,
        mod_id_token=mod_id_token,
    )
    title_suffix = f"[#]{letter.title.strip()}" if letter.title.strip() else ""
    return f"{''.join(prefix_parts)}{body}{attachment_cmd}{title_suffix}"


def compile_quest_entry(
    quest: StoryQuest,
    *,
    npc_internal_name: str,
    custom_items: Sequence[CustomItem] = (),
    quests: Sequence[StoryQuest] = (),
    mod_id_token: str = "{{ModId}}",
) -> str:
    """Compile a ``StoryQuest`` into an exact 9- or 10-field ``Data/Quests`` string."""
    if quest.quest_type == "Fishing":
        raise MailQuestError(
            "Stardew Valley 1.6 does not support 'Fishing' in Data/Quests; use 'ItemDelivery' or 'ItemHarvest'."
        )
    if quest.quest_type not in VALID_QUEST_TYPES:
        raise MailQuestError(f"Unsupported quest type '{quest.quest_type}'.")

    for label, text_val in (
        ("title", quest.title),
        ("description", quest.description),
        ("objective", quest.objective),
        ("reaction_text", quest.reaction_text),
        ("reward_description", quest.reward_description),
    ):
        if "/" in text_val:
            raise MailQuestError(f"Quest {label} cannot contain '/' (reserved Data/Quests delimiter).")

    if quest.quest_type in REACTION_REQUIRED_QUEST_TYPES and not quest.reaction_text.strip():
        raise MailQuestError(
            f"{quest.quest_type} quests require a nonempty reaction_text (Data/Quests field 9)."
        )

    resolved_npc = npc_internal_name if quest.target_npc.strip() in ("", "$npc") else quest.target_npc.strip()
    qtype = quest.quest_type

    if qtype == "ItemDelivery":
        item_tok = resolve_item_ref(quest.target_item_id, custom_items, mod_id_token=mod_id_token, qualified=True)
        if not item_tok:
            raise MailQuestError("ItemDelivery quest requires target_item_id.")
        trigger_target = f"{resolved_npc} {item_tok} {max(1, quest.count)}"
    elif qtype == "Location":
        if not quest.target_location.strip():
            raise MailQuestError("Location quest requires target_location.")
        trigger_target = quest.target_location.strip()
    elif qtype in ("Basic", "Social"):
        trigger_target = "null"
    elif qtype == "ItemHarvest":
        item_tok = resolve_item_ref(quest.target_item_id, custom_items, mod_id_token=mod_id_token, qualified=True)
        if not item_tok:
            raise MailQuestError("ItemHarvest quest requires target_item_id.")
        trigger_target = f"{item_tok} {quest.count}" if quest.count > 1 else item_tok
    elif qtype == "Crafting":
        item_tok = resolve_item_ref(quest.target_item_id, custom_items, mod_id_token=mod_id_token, qualified=True)
        if not item_tok:
            raise MailQuestError("Crafting quest requires target_item_id.")
        trigger_target = item_tok
    elif qtype == "Monster":
        monster_tok = re.sub(r"\s+", "_", quest.target_monster.strip())
        if not monster_tok:
            raise MailQuestError("Monster quest requires target_monster.")
        npc_or_null = "null" if quest.target_npc.strip().lower() == "null" else resolved_npc
        trigger_target = f"{monster_tok} {max(1, quest.count)} {npc_or_null} false"
    elif qtype == "Building":
        if not quest.target_building.strip():
            raise MailQuestError("Building quest requires target_building.")
        trigger_target = quest.target_building.strip()
    elif qtype == "LostItem":
        item_tok = resolve_item_ref(quest.target_item_id, custom_items, mod_id_token=mod_id_token, qualified=True)
        if not item_tok or not quest.target_location.strip():
            raise MailQuestError("LostItem quest requires target_item_id and target_location.")
        trigger_target = (
            f"{resolved_npc} {item_tok} {quest.target_location.strip()} {quest.target_x} {quest.target_y}"
        )
    elif qtype == "SecretLostItem":
        item_tok = resolve_item_ref(quest.target_item_id, custom_items, mod_id_token=mod_id_token, qualified=True)
        if not item_tok:
            raise MailQuestError("SecretLostItem quest requires target_item_id.")
        trigger_target = f"{resolved_npc} {item_tok} {quest.friendship_reward}"
    else:
        raise MailQuestError(f"Unsupported quest type '{qtype}'.")

    next_ref = quest.next_quest_id.strip()
    if not next_ref or next_ref == "-1":
        next_field = "-1"
    else:
        matched_next = _match_quest(next_ref, quests, mod_id_token=mod_id_token)
        if matched_next is not None:
            next_field = quest_key_for(matched_next, mod_id_token=mod_id_token)
        elif next_ref.isdigit() or next_ref.startswith(f"{mod_id_token}_") or next_ref.startswith("{{ModId}}_"):
            next_field = next_ref
        else:
            next_field = quest_key_for(next_ref, mod_id_token=mod_id_token)

    fields = [
        qtype,
        quest.title.strip(),
        quest.description.strip(),
        quest.objective.strip(),
        trigger_target,
        next_field,
        str(max(0, quest.money_reward)),
        quest.reward_description.strip() or "-1",
        "true" if quest.can_be_cancelled else "false",
    ]
    if qtype in REACTION_REQUIRED_QUEST_TYPES:
        fields.append(quest.reaction_text.strip())
    return "/".join(fields)


def _build_mail_gsq_condition(
    trigger: MailTrigger,
    npc_internal_name: str,
    *,
    events: Sequence[Any] = (),
    character: Mapping[str, Any] | None = None,
    mod_id_token: str = "{{ModId}}",
) -> str | None:
    parts: list[str] = []
    if trigger.kind == "hearts":
        if trigger.hearts > 0:
            parts.append(f"PLAYER_FRIENDSHIP_POINTS Current {npc_internal_name} {trigger.hearts * 250}")
    elif trigger.kind == "event":
        ev_key = _resolve_event_game_key(
            trigger.event_id,
            events,
            character=character,
            mod_id_token=mod_id_token,
        )
        if ev_key:
            parts.append(f"PLAYER_HAS_SEEN_EVENT Current {ev_key}")
    elif trigger.kind == "season_day":
        parts.append(f"SEASON {trigger.season.strip().capitalize()}")
        parts.append(f"DAY_OF_MONTH {trigger.day}")
        if trigger.min_year > 1:
            parts.append(f"YEAR {trigger.min_year}")

    if trigger.relationship == "married":
        parts.append(f"PLAYER_NPC_RELATIONSHIP Current {npc_internal_name} Married")
    elif trigger.relationship == "dating":
        parts.append(f"PLAYER_NPC_RELATIONSHIP Current {npc_internal_name} Dating")
    elif trigger.relationship == "unmarried":
        parts.append(f"!PLAYER_NPC_RELATIONSHIP Current {npc_internal_name} Married")

    if trigger.extra_condition.strip():
        parts.append(trigger.extra_condition.strip())

    return ", ".join(parts) if parts else None


def compile_mail_and_quest_patches(
    letters: Sequence[MailLetter],
    quests: Sequence[StoryQuest],
    npc_internal_name: str,
    *,
    custom_items: Sequence[CustomItem] = (),
    custom_recipes: Sequence[CustomRecipe] = (),
    events: Sequence[Any] = (),
    character: Mapping[str, Any] | None = None,
    mod_id_token: str = "{{ModId}}",
) -> list[dict[str, Any]]:
    """Compile enabled letters and quests to Content Patcher 2.x ``EditData`` patches.

    Emits in strict Stardew 1.6.15 dependency order:
    1. ``Data/Quests``
    2. ``Data/mail``
    3. ``Data/TriggerActions`` (with ``Entries[k]["Id"] == k`` verbatim!)
    """
    patches: list[dict[str, Any]] = []
    enabled_quests = [q for q in quests if q.enabled]
    enabled_letters = [letter for letter in letters if letter.enabled]

    if enabled_quests:
        quest_entries: dict[str, str] = {}
        for quest in enabled_quests:
            qkey = quest_key_for(quest, mod_id_token=mod_id_token)
            quest_entries[qkey] = compile_quest_entry(
                quest,
                npc_internal_name=npc_internal_name,
                custom_items=custom_items,
                quests=quests,
                mod_id_token=mod_id_token,
            )
        patches.append({
            "LogName": f"{npc_internal_name}: Story quests [MEETC#TE:quest:]",
            "Action": "EditData",
            "Target": "Data/Quests",
            "Entries": quest_entries,
        })

    if enabled_letters:
        mail_entries: dict[str, str] = {}
        for letter in enabled_letters:
            mkey = mail_key_for(letter, mod_id_token=mod_id_token)
            mail_entries[mkey] = compile_mail_entry(
                letter,
                custom_items=custom_items,
                custom_recipes=custom_recipes,
                quests=quests,
                mod_id_token=mod_id_token,
            )
        patches.append({
            "LogName": f"{npc_internal_name}: Mailbox letters [MEETC#TE:mail:]",
            "Action": "EditData",
            "Target": "Data/mail",
            "Entries": mail_entries,
        })

    trigger_entries: dict[str, dict[str, Any]] = {}
    for letter in enabled_letters:
        if letter.trigger.kind == "manual":
            continue
        action_id = trigger_key_for_mail(letter, mod_id_token=mod_id_token)
        mail_key = mail_key_for(letter, mod_id_token=mod_id_token)
        if letter.trigger.send_same_day:
            trigger_event = "DayStarted"
            action_cmd = f"AddMail Current {mail_key} Now"
        else:
            trigger_event = "DayEnding"
            action_cmd = f"AddMail Current {mail_key}"
        condition = _build_mail_gsq_condition(
            letter.trigger,
            npc_internal_name,
            events=events,
            character=character,
            mod_id_token=mod_id_token,
        )
        trigger_entries[action_id] = {
            "Id": action_id,
            "Trigger": trigger_event,
            "Condition": condition,
            "Action": action_cmd,
            "MarkActionApplied": True,
        }

    for quest in enabled_quests:
        if quest.start_mode != "trigger":
            continue
        action_id = trigger_key_for_quest(quest, mod_id_token=mod_id_token)
        qkey = quest_key_for(quest, mod_id_token=mod_id_token)
        condition = (
            f"PLAYER_FRIENDSHIP_POINTS Current {npc_internal_name} {quest.trigger_hearts * 250}"
            if quest.trigger_hearts > 0
            else None
        )
        trigger_entries[action_id] = {
            "Id": action_id,
            "Trigger": "DayStarted",
            "Condition": condition,
            "Action": f"AddQuest {qkey}",
            "MarkActionApplied": True,
        }

    if trigger_entries:
        patches.append({
            "LogName": f"{npc_internal_name}: Mail and quest triggers [MEETC#TE:mail:]",
            "Action": "EditData",
            "Target": "Data/TriggerActions",
            "Entries": trigger_entries,
        })

    return patches
