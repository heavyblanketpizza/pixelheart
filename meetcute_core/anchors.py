"""Canonical 12-scheme StudioAnchor URI grammar and structured CP LogName tags.

Pure Python, zero Qt dependencies. Shared across ``meetcute_core`` (exporters,
SMAPI log parser), ``meetcute_designer`` (AI tool receipts & WorkspaceContext),
and desktop routing (``MainWindow.open_studio_anchor``).
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from types import MappingProxyType
from typing import Literal

__all__ = [
    "ANCHOR_SCHEMES",
    "AnchorScheme",
    "LOG_NAME_TAG_PREFIX",
    "LOG_NAME_TAG_SUFFIX",
    "StudioAnchor",
    "build_studio_anchor",
    "extract_log_name_anchor",
    "format_log_name",
    "format_patch_log_name",
    "parse_studio_anchor",
]

AnchorScheme = Literal[
    "story",
    "routine",
    "festival",
    "dialogue",
    "movie",
    "gifts",
    "item",
    "mail",
    "quest",
    "social",
    "artwork",
    "home",
]

ANCHOR_SCHEMES: tuple[AnchorScheme, ...] = (
    "story",
    "routine",
    "festival",
    "dialogue",
    "movie",
    "gifts",
    "item",
    "mail",
    "quest",
    "social",
    "artwork",
    "home",
)

LOG_NAME_TAG_PREFIX = "[MEETC#TE:"
LOG_NAME_TAG_SUFFIX = "]"

_LOG_NAME_TAG_RE = re.compile(r"\[MEETC#TE:([^\[\]\r\n]+)\]")

_STORY_ASSET_KINDS = frozenset({
    "clip",
    "outfit",
    "outfit_portrait",
    "prop",
    "temp_actor",
    "cutscene_map",
})
_STORY_ASSET_ACTIONS = frozenset({"asset", "asset-fix", "asset-gen"})
_ROUTINE_SPECIALS = frozenset({"green_rain", "resort", "homes"})
_FESTIVAL_YEARS = frozenset({"1", "2"})
_FESTIVAL_PHASES = frozenset({"set_up", "main_event", "dialogue", "special"})
_DIALOGUE_SUBTABS: MappingProxyType[str, str] = MappingProxyType({
    "everyday": "everyday",
    "reactions": "reactions",
    "marriage": "marriage",
    "gift": "gift_reactions",
    "engagement": "marriage",
})
_GIFT_TASTES = frozenset({"love", "like", "neutral", "dislike", "hate"})
_ITEM_ACTIONS = frozenset({"recipe", "paint", "gen"})
_ARTWORK_VARIANTS = frozenset({"default", "spring", "summer", "fall", "winter", "beach"})
_ARTWORK_KINDS = frozenset({"portrait", "sprite"})
_HOME_SUBTABS: MappingProxyType[str, str] = MappingProxyType({
    "residence": "home",
    "spouse": "spouse_room",
    "patio": "spouse_patio",
    "catalogue": "catalogue",
})


@dataclass(frozen=True)
class StudioAnchor:
    """Parsed canonical studio navigation target across all 12 locked schemes."""

    scheme: AnchorScheme
    section: str
    subtab: str = ""
    target_id: str = ""
    action: str = ""
    params: tuple[tuple[str, str], ...] = ()
    raw_uri: str = ""

    def param(self, key: str, default: str = "") -> str:
        for param_key, param_val in self.params:
            if param_key == key:
                return param_val
        return default

    def params_dict(self) -> dict[str, str]:
        return dict(self.params)


def _valid_token(value: str) -> bool:
    return bool(value) and not any(ch in value for ch in ("\x00", "\r", "\n", " ", "\t", ":"))


def _parse_nonneg_int(token: str) -> int | None:
    if not token or not token.isdigit():
        return None
    return int(token)


def _parse_story(parts: list[str], raw_uri: str) -> StudioAnchor | None:
    if len(parts) == 2 and parts[1] == "":
        return StudioAnchor(scheme="story", section="story", subtab="gallery", raw_uri=raw_uri)
    if len(parts) < 2 or not parts[1]:
        return None

    head = parts[1]

    # Canonical asset URIs: story:<asset|asset-fix|asset-gen>:<kind>:<asset_id>[:event:<event_id>]
    if head in _STORY_ASSET_ACTIONS:
        if len(parts) not in (4, 6):
            return None
        asset_kind, asset_id = parts[2], parts[3]
        if asset_kind not in _STORY_ASSET_KINDS or not _valid_token(asset_id):
            return None
        params: list[tuple[str, str]] = [("asset_kind", asset_kind)]
        if len(parts) == 6:
            if parts[4] != "event" or not _valid_token(parts[5]):
                return None
            params.append(("event", parts[5]))
        return StudioAnchor(
            scheme="story",
            section="story",
            subtab="studio",
            target_id=asset_id,
            action=head,
            params=tuple(params),
            raw_uri=raw_uri,
        )

    # Canonical event URI: story:event:<event_id>:step:<1-5>[:scene:<n>][:branch:<id>][:beat:<id>][:sub:<opt>:<sb>][:cue:<id>][:tab:<ending|test>]
    if head == "event":
        if len(parts) < 5 or not _valid_token(parts[2]):
            return None
        event_id = parts[2]
        seen_keys: set[str] = set()
        params = []
        has_step = False
        idx = 3
        while idx < len(parts):
            tag = parts[idx]
            if tag == "step" and idx + 1 < len(parts) and "step" not in seen_keys:
                step_val = _parse_nonneg_int(parts[idx + 1])
                if step_val is None or not 1 <= step_val <= 5:
                    return None
                seen_keys.add("step")
                has_step = True
                params.append(("step", str(step_val)))
                idx += 2
            elif tag == "scene" and idx + 1 < len(parts) and "scene" not in seen_keys:
                cut_val = _parse_nonneg_int(parts[idx + 1])
                if cut_val is None:
                    return None
                seen_keys.add("scene")
                params.append(("scene", str(cut_val)))
                idx += 2
            elif tag == "branch" and idx + 1 < len(parts) and "branch" not in seen_keys and _valid_token(parts[idx + 1]):
                seen_keys.add("branch")
                params.append(("branch", parts[idx + 1]))
                idx += 2
            elif tag == "beat" and idx + 1 < len(parts) and "beat" not in seen_keys and _valid_token(parts[idx + 1]):
                seen_keys.add("beat")
                params.append(("beat", parts[idx + 1]))
                idx += 2
            elif (
                tag == "sub"
                and idx + 2 < len(parts)
                and "sub" not in seen_keys
                and _valid_token(parts[idx + 1])
                and _valid_token(parts[idx + 2])
            ):
                seen_keys.add("sub")
                params.append(("sub_opt", parts[idx + 1]))
                params.append(("sub_beat", parts[idx + 2]))
                idx += 3
            elif tag == "cue" and idx + 1 < len(parts) and "cue" not in seen_keys and _valid_token(parts[idx + 1]):
                seen_keys.add("cue")
                params.append(("cue", parts[idx + 1]))
                idx += 2
            elif tag == "tab" and idx + 1 < len(parts) and "tab" not in seen_keys:
                tab_val = parts[idx + 1]
                if tab_val not in ("ending", "test"):
                    return None
                seen_keys.add("tab")
                params.append(("tab", tab_val))
                idx += 2
            else:
                return None

        if not has_step:
            return None
        return StudioAnchor(
            scheme="story",
            section="story",
            subtab="studio",
            target_id=event_id,
            action="event",
            params=tuple(params),
            raw_uri=raw_uri,
        )

    # Legacy fallback: story:<hearts>[:<event_id>[:<beat_id>]]
    hearts = _parse_nonneg_int(head)
    if hearts is not None:
        if len(parts) == 2:
            return StudioAnchor(
                scheme="story",
                section="story",
                subtab="gallery",
                action="milestone",
                params=(("hearts", str(hearts)),),
                raw_uri=raw_uri,
            )
        if len(parts) == 3 and _valid_token(parts[2]):
            return StudioAnchor(
                scheme="story",
                section="story",
                subtab="studio",
                target_id=parts[2],
                action="event",
                params=(("hearts", str(hearts)),),
                raw_uri=raw_uri,
            )
        if len(parts) == 4 and _valid_token(parts[2]) and _valid_token(parts[3]):
            return StudioAnchor(
                scheme="story",
                section="story",
                subtab="studio",
                target_id=parts[2],
                action="event",
                params=(("hearts", str(hearts)), ("beat", parts[3])),
                raw_uri=raw_uri,
            )

    return None


def _parse_routine(parts: list[str], raw_uri: str) -> StudioAnchor | None:
    if len(parts) == 2 and parts[1] in ("", "daily"):
        return StudioAnchor(scheme="routine", section="schedule", subtab="daily", raw_uri=raw_uri)

    head = parts[1]
    if head == "rule":
        if len(parts) == 3 and _valid_token(parts[2]):
            return StudioAnchor(
                scheme="routine",
                section="schedule",
                subtab="daily",
                target_id=parts[2],
                action="rule",
                raw_uri=raw_uri,
            )
        if len(parts) == 5 and _valid_token(parts[2]) and parts[3] == "stop":
            stop_idx = _parse_nonneg_int(parts[4])
            if stop_idx is None:
                return None
            return StudioAnchor(
                scheme="routine",
                section="schedule",
                subtab="daily",
                target_id=parts[2],
                action="rule",
                params=(("stop", str(stop_idx)),),
                raw_uri=raw_uri,
            )
        return None

    if head == "special" and len(parts) == 3 and parts[2] in _ROUTINE_SPECIALS:
        return StudioAnchor(
            scheme="routine",
            section="schedule",
            subtab="special",
            target_id=parts[2],
            action="special",
            raw_uri=raw_uri,
        )

    if head == "animation" and len(parts) == 3 and _valid_token(parts[2]):
        return StudioAnchor(
            scheme="routine",
            section="schedule",
            subtab="daily",
            target_id=parts[2],
            action="animation",
            raw_uri=raw_uri,
        )

    return None


def _parse_festival(parts: list[str], raw_uri: str) -> StudioAnchor | None:
    if len(parts) == 2 and parts[1] in ("", "list"):
        return StudioAnchor(scheme="festival", section="schedule", subtab="festivals", raw_uri=raw_uri)

    head = parts[1]
    if head == "vendor" and len(parts) == 2:
        return StudioAnchor(
            scheme="festival",
            section="schedule",
            subtab="festivals",
            target_id="vendor",
            action="vendor",
            raw_uri=raw_uri,
        )

    if head == "passive":
        if len(parts) == 3 and _valid_token(parts[2]):
            return StudioAnchor(
                scheme="festival",
                section="schedule",
                subtab="festivals",
                target_id=parts[2],
                action="passive",
                raw_uri=raw_uri,
            )
        return None

    if not _valid_token(head) or head in ("list", "vendor", "passive"):
        return None

    params: list[tuple[str, str]] = []
    seen_keys: set[str] = set()
    idx = 2
    while idx < len(parts):
        key = parts[idx]
        if idx + 1 >= len(parts) or key in seen_keys:
            return None
        val = parts[idx + 1]
        if key == "year" and val in _FESTIVAL_YEARS:
            seen_keys.add("year")
            params.append(("year", val))
        elif key == "phase" and val in _FESTIVAL_PHASES:
            seen_keys.add("phase")
            params.append(("phase", val))
        else:
            return None
        idx += 2

    return StudioAnchor(
        scheme="festival",
        section="schedule",
        subtab="festivals",
        target_id=head,
        params=tuple(params),
        raw_uri=raw_uri,
    )


def _parse_dialogue(parts: list[str], raw_uri: str) -> StudioAnchor | None:
    if len(parts) == 2 and parts[1] == "":
        return StudioAnchor(scheme="dialogue", section="dialogue", subtab="everyday", raw_uri=raw_uri)

    kind = parts[1]
    if kind not in _DIALOGUE_SUBTABS or len(parts) > 3:
        return None

    subtab = _DIALOGUE_SUBTABS[kind]
    target_id = ""
    if len(parts) == 3:
        if not _valid_token(parts[2]):
            return None
        if kind == "engagement" and parts[2] not in ("0", "1"):
            return None
        target_id = parts[2]

    return StudioAnchor(
        scheme="dialogue",
        section="dialogue",
        subtab=subtab,
        target_id=target_id,
        action="engagement" if kind == "engagement" else "",
        raw_uri=raw_uri,
    )


def _parse_movie(parts: list[str], raw_uri: str) -> StudioAnchor | None:
    if len(parts) == 2 and parts[1] in ("", "overview"):
        return StudioAnchor(scheme="movie", section="dialogue", subtab="movies", raw_uri=raw_uri)
    if len(parts) == 2 and parts[1] in ("concessions", "invites"):
        return StudioAnchor(
            scheme="movie",
            section="dialogue",
            subtab="movies",
            action=parts[1],
            raw_uri=raw_uri,
        )
    if len(parts) == 3 and parts[1] == "film" and _valid_token(parts[2]):
        return StudioAnchor(
            scheme="movie",
            section="dialogue",
            subtab="movies",
            target_id=parts[2],
            action="film",
            raw_uri=raw_uri,
        )
    if len(parts) == 2 and _valid_token(parts[1]):
        return StudioAnchor(
            scheme="movie",
            section="dialogue",
            subtab="movies",
            target_id=parts[1],
            raw_uri=raw_uri,
        )
    return None


def _parse_gifts(parts: list[str], raw_uri: str) -> StudioAnchor | None:
    if len(parts) == 2 and parts[1] == "":
        return StudioAnchor(scheme="gifts", section="gifts", subtab="tastes", raw_uri=raw_uri)

    head = parts[1]
    if head == "taste":
        if len(parts) not in (3, 4):
            return None
        taste = parts[2]
        if taste not in _GIFT_TASTES:
            return None
        item_id = ""
        if len(parts) == 4:
            if not _valid_token(parts[3]):
                return None
            item_id = parts[3]
        return StudioAnchor(
            scheme="gifts",
            section="gifts",
            subtab="tastes",
            target_id=item_id,
            action="taste",
            params=(("taste", taste),),
            raw_uri=raw_uri,
        )

    if head == "reaction":
        if len(parts) == 3 and _valid_token(parts[2]):
            return StudioAnchor(
                scheme="gifts",
                section="dialogue",
                subtab="gift_reactions",
                target_id=parts[2],
                action="reaction",
                raw_uri=raw_uri,
            )
        if len(parts) == 5 and _valid_token(parts[2]) and parts[3] == "reply":
            reply_idx = _parse_nonneg_int(parts[4])
            if reply_idx is None:
                return None
            return StudioAnchor(
                scheme="gifts",
                section="dialogue",
                subtab="gift_reactions",
                target_id=parts[2],
                action="reaction",
                params=(("reply", str(reply_idx)),),
                raw_uri=raw_uri,
            )
        return None

    return None


def _parse_item(parts: list[str], raw_uri: str) -> StudioAnchor | None:
    if len(parts) == 2 and parts[1] == "":
        return StudioAnchor(scheme="item", section="gifts", subtab="custom_items", raw_uri=raw_uri)
    if len(parts) == 2 and _valid_token(parts[1]):
        return StudioAnchor(
            scheme="item",
            section="gifts",
            subtab="custom_items",
            target_id=parts[1],
            raw_uri=raw_uri,
        )
    if len(parts) == 3 and _valid_token(parts[1]) and parts[2] in _ITEM_ACTIONS:
        return StudioAnchor(
            scheme="item",
            section="gifts",
            subtab="custom_items",
            target_id=parts[1],
            action=parts[2],
            raw_uri=raw_uri,
        )
    return None


def _parse_mail(parts: list[str], raw_uri: str) -> StudioAnchor | None:
    if len(parts) == 2 and parts[1] == "":
        return StudioAnchor(scheme="mail", section="letters", subtab="mail", raw_uri=raw_uri)
    if len(parts) == 2 and _valid_token(parts[1]):
        return StudioAnchor(
            scheme="mail",
            section="letters",
            subtab="mail",
            target_id=parts[1],
            raw_uri=raw_uri,
        )
    return None


def _parse_quest(parts: list[str], raw_uri: str) -> StudioAnchor | None:
    if len(parts) == 2 and parts[1] == "":
        return StudioAnchor(scheme="quest", section="letters", subtab="quests", raw_uri=raw_uri)
    if len(parts) == 2 and _valid_token(parts[1]):
        return StudioAnchor(
            scheme="quest",
            section="letters",
            subtab="quests",
            target_id=parts[1],
            raw_uri=raw_uri,
        )
    return None


def _parse_social(parts: list[str], raw_uri: str) -> StudioAnchor | None:
    if len(parts) == 1 or (len(parts) == 2 and parts[1] == ""):
        return StudioAnchor(scheme="social", section="identity", subtab="social", raw_uri=raw_uri)
    if parts[1] == "profile":
        if len(parts) == 2:
            return StudioAnchor(
                scheme="social",
                section="identity",
                subtab="profile",
                action="profile",
                raw_uri=raw_uri,
            )
        if len(parts) == 3 and _valid_token(parts[2]):
            return StudioAnchor(
                scheme="social",
                section="identity",
                subtab="profile",
                target_id=parts[2],
                action="profile",
                raw_uri=raw_uri,
            )
        return None
    if len(parts) == 2 and _valid_token(parts[1]):
        return StudioAnchor(
            scheme="social",
            section="identity",
            subtab="social",
            target_id=parts[1],
            raw_uri=raw_uri,
        )
    return None


def _parse_artwork(parts: list[str], raw_uri: str) -> StudioAnchor | None:
    if len(parts) == 2 and parts[1] == "":
        return StudioAnchor(scheme="artwork", section="artwork", subtab="default", raw_uri=raw_uri)
    if len(parts) not in (3, 5):
        return None
    variant, kind = parts[1], parts[2]
    if variant not in _ARTWORK_VARIANTS or kind not in _ARTWORK_KINDS:
        return None
    params: list[tuple[str, str]] = [("variant", variant), ("kind", kind)]
    if len(parts) == 5:
        if parts[3] != "frame":
            return None
        frame = _parse_nonneg_int(parts[4])
        if frame is None:
            return None
        params.append(("frame", str(frame)))
    return StudioAnchor(
        scheme="artwork",
        section="artwork",
        subtab=variant,
        target_id=kind,
        params=tuple(params),
        raw_uri=raw_uri,
    )


def _parse_home(parts: list[str], raw_uri: str) -> StudioAnchor | None:
    if len(parts) == 2 and parts[1] == "":
        return StudioAnchor(scheme="home", section="home", subtab="home", raw_uri=raw_uri)
    head = parts[1]
    if len(parts) == 2 and head in _HOME_SUBTABS:
        return StudioAnchor(
            scheme="home",
            section="home",
            subtab=_HOME_SUBTABS[head],
            action=head,
            raw_uri=raw_uri,
        )
    if len(parts) == 3 and head in ("location", "dependency") and _valid_token(parts[2]):
        return StudioAnchor(
            scheme="home",
            section="home",
            subtab="home",
            target_id=parts[2],
            action=head,
            raw_uri=raw_uri,
        )
    return None


_PARSERS = {
    "story": _parse_story,
    "routine": _parse_routine,
    "festival": _parse_festival,
    "dialogue": _parse_dialogue,
    "movie": _parse_movie,
    "gifts": _parse_gifts,
    "item": _parse_item,
    "mail": _parse_mail,
    "quest": _parse_quest,
    "social": _parse_social,
    "artwork": _parse_artwork,
    "home": _parse_home,
}


def parse_studio_anchor(uri: str | None) -> StudioAnchor | None:
    """Parse any canonical 12-scheme studio anchor URI (or legacy ``story:`` URI).

    Returns ``None`` on malformed or unknown URIs.
    """
    if not isinstance(uri, str):
        return None
    text = uri.strip()
    if not text or any(ch in text for ch in ("\x00", "\r", "\n")):
        return None
    if text == "social":
        return _parse_social(["social"], "social")
    if ":" not in text:
        return None
    parts = text.split(":")
    scheme = parts[0]
    parser = _PARSERS.get(scheme)
    if parser is None:
        return None
    return parser(parts, text)


def build_studio_anchor(scheme: AnchorScheme, *parts: str | int) -> str:
    """Build and validate a canonical studio anchor URI across all 12 schemes.

    Raises ``ValueError`` if ``scheme`` is unknown or the resulting URI does
    not conform to the locked 12-scheme grammar.
    """
    if scheme not in _PARSERS:
        raise ValueError(f"Unsupported anchor scheme: {scheme!r}.")

    cleaned_parts: list[str] = []
    for part in parts:
        if isinstance(part, bool):
            raise ValueError("Anchor parts must be strings or integers, not booleans.")
        text = str(part).strip() if isinstance(part, int) else (part.strip() if isinstance(part, str) else "")
        if not _valid_token(text):
            raise ValueError(f"Invalid anchor token: {part!r}.")
        cleaned_parts.append(text)

    if not cleaned_parts:
        uri = "social" if scheme == "social" else f"{scheme}:"
    else:
        uri = ":".join((scheme, *cleaned_parts))

    if parse_studio_anchor(uri) is None:
        raise ValueError(f"Invalid studio anchor URI: {uri!r}.")
    return uri


def format_patch_log_name(label: str, anchor: str) -> str:
    """Format a Content Patcher ``LogName`` with a structured ``[MEETC#TE:<anchor>]`` tag."""
    if not isinstance(label, str) or any(ch in label for ch in ("\x00", "\r", "\n")):
        raise ValueError("Patch label must be single-line text.")
    parsed = parse_studio_anchor(anchor)
    if parsed is None:
        raise ValueError(f"Invalid studio anchor for LogName tag: {anchor!r}.")
    clean_label = label.strip()
    tag = f"{LOG_NAME_TAG_PREFIX}{parsed.raw_uri}{LOG_NAME_TAG_SUFFIX}"
    return f"{clean_label} {tag}" if clean_label else tag


def format_log_name(npc_id: str, label: str, anchor: str) -> str:
    """Format ``'<npc_id>: <label> [MEETC#TE:<anchor>]'`` for Content Patcher patches."""
    if not isinstance(npc_id, str) or any(ch in npc_id for ch in ("\x00", "\r", "\n")):
        raise ValueError("npc_id must be single-line text.")
    if not isinstance(label, str) or any(ch in label for ch in ("\x00", "\r", "\n")):
        raise ValueError("label must be single-line text.")
    clean_npc = npc_id.strip()
    clean_label = label.strip()
    combined = f"{clean_npc}: {clean_label}" if (clean_npc and clean_label) else (clean_npc or clean_label)
    return format_patch_log_name(combined, anchor)


def extract_log_name_anchor(text: str | None) -> str | None:
    """Extract the first valid canonical anchor URI from ``[MEETC#TE:<anchor>]`` in ``text``."""
    if not isinstance(text, str) or LOG_NAME_TAG_PREFIX not in text:
        return None
    for match in _LOG_NAME_TAG_RE.finditer(text):
        candidate = match.group(1).strip()
        parsed = parse_studio_anchor(candidate)
        if parsed is not None:
            return parsed.raw_uri
    return None
