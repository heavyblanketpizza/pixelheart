"""Two-stage SMAPI & Content Patcher 2.9+ log diagnostic parser.

Pure Python, zero Qt dependencies. Converts raw ``SMAPI-latest.txt`` lines into
plain-English ``SmapiDiagnostic`` entries with deterministic 12-scheme
``studio_anchor`` URIs for one-click navigation in MEETC#TE.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any, Literal

from .anchors import extract_log_name_anchor, parse_studio_anchor
from .playtesting import read_latest_smapi_log_for_mod

__all__ = [
    "DiagnosticSeverity",
    "ParsedSmapiLog",
    "SmapiDiagnostic",
    "analyze_latest_smapi_log",
    "parse_smapi_log_for_mod",
]

DiagnosticSeverity = Literal["error", "warning", "info"]

_SMAPI_HEADER_RE = re.compile(
    r"^\[\d{2}:\d{2}:\d{2}\s+(TRACE|DEBUG|INFO|WARN|ERROR|ALERT)\s+([^\]]+)\]\s*(.*)$"
)
_STANDALONE_DIAG_RE = re.compile(
    r"^(?:ERROR\b|WARN\b|Unhandled exception\b|Can't apply\b|Can't move records\b|"
    r"Patch error:|Failed loading asset\b|Mod crashed when\b|SMAPI blocked\b|"
    r"Event '|Letter '|Trigger action '|Quest '|'[A-Za-z0-9_-]+' festival field\b|"
    r"quest type ')",
    re.IGNORECASE,
)

# Stage 2 verbatim Content Patcher 2.9.1 & SMAPI templates (DLL-verified).
_CP_APPLY_PATCH_RE = re.compile(
    r"Can't apply (data|load|image|map) patch \"([^\"]+)\" to ([^:]+):\s*(.+)",
    re.IGNORECASE,
)
_CP_APPLY_LOAD_RE = re.compile(
    r"Can't apply load \"([^\"]+)\" to ([^:]+):\s*(.+)",
    re.IGNORECASE,
)
_CP_MOVE_ENTRIES_RE = re.compile(
    r"Can't move records for \"([^\"]+)\" > MoveEntries: target asset '([^']+)'\s*(.+)",
    re.IGNORECASE,
)
_CP_CONTEXT_ERROR_RE = re.compile(
    r"Patch error:\s*(.+?)\s+failed on context update(.*)",
    re.IGNORECASE,
)
_CP_PATCH_ENTRY_RE = re.compile(r"^(.*?)\s*>\s*entry\s+#(.+?)\s*$")
_CP_PATCH_TEXTOP_RE = re.compile(r"^(.*?)\s*>\s*text operation\s+#(\d+)\s*$")
_LOG_TAG_STRIP_RE = re.compile(r"\s*\[MEETC#TE:[^\[\]\r\n]+\]")

_FROM_FILE_MISSING_RE = re.compile(
    r"(?:the\s+)?FromFile(?:\s+file)?\s+'([^']+)'\s+doesn't exist|"
    r"FileNotFoundException[^'\n]*'([^']+)'",
    re.IGNORECASE,
)
_JSON_PARSE_RE = re.compile(
    r"couldn't be parsed|JsonReaderException|JsonSerializationException|"
    r"Error parsing JSON|invalid JSON|Error (?:loading|preloading) (?:content pack|configuration)",
    re.IGNORECASE,
)
_SMAPI_ASSET_LOAD_RE = re.compile(
    r"(?:Failed loading asset|Mod crashed when (?:loading|editing) asset|"
    r"SMAPI blocked asset replacement for)\s+'([^']+)'(.*)",
    re.IGNORECASE,
)
_GAME_EVENT_RE = re.compile(r"Event '([^']+)'\s+(.+)")
_GAME_FESTIVAL_RE = re.compile(
    r"'([^']+)' festival field has invalid additional character entry '([^']+)':\s*(.+)",
    re.IGNORECASE,
)
_GAME_LETTER_RECIPE_RE = re.compile(
    r"Letter '([^']+)' has unknown (cooking|crafting) recipe '([^']+)'",
    re.IGNORECASE,
)
_GAME_LETTER_RE = re.compile(r"Letter '([^']+)'\s+(.+)")
_GAME_TRIGGER_RE = re.compile(
    r"Trigger action '([^']+)' (?:has action string|will skip invalid action) '([^']+)'(.*)",
    re.IGNORECASE,
)
_GAME_QUEST_TYPE_RE = re.compile(
    r"quest type '([^']+)' doesn't match a known type",
    re.IGNORECASE,
)
_GAME_QUEST_RE = re.compile(r"Quest '([^']+)'\s*(.+)")

_KNOWN_FESTIVAL_IDS = (
    "spring13",
    "spring24",
    "summer11",
    "summer28",
    "fall16",
    "fall27",
    "winter8",
    "winter25",
)
_FESTIVAL_ID_RE = re.compile(
    r"\b(" + "|".join(_KNOWN_FESTIVAL_IDS) + r")\b",
    re.IGNORECASE,
)
_ASSET_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_/-])("
    r"Data/(?:Events(?:/[A-Za-z0-9_.-]+)?|Festivals/[A-Za-z0-9_.-]+|MoviesReactions|"
    r"ConcessionTastes|mail|TriggerActions|Quests|Objects|CookingRecipes|CraftingRecipes|"
    r"Characters|NPCGiftTastes|EngagementDialogue|Locations|Furniture|Shops|animationDescriptions)|"
    r"Characters/(?:Dialogue|schedules)/[A-Za-z0-9_.-]+|"
    r"Strings/(?:schedules|Characters)(?:/[A-Za-z0-9_.-]+)?|"
    r"Portraits/[A-Za-z0-9_.-]+|"
    r"Characters/[A-Za-z0-9_.-]+|"
    r"Maps/[A-Za-z0-9_.-]+|"
    r"Mods/[A-Za-z0-9_.{}-]+/Objects"
    r")(?:\.xnb)?(?![A-Za-z0-9_/-])",
    re.IGNORECASE,
)
_ARTWORK_VARIANTS = ("spring", "summer", "fall", "winter", "beach")
_SAFE_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


@dataclass(frozen=True)
class SmapiDiagnostic:
    """One structured diagnostic parsed from a SMAPI log."""

    severity: DiagnosticSeverity
    category: str
    summary: str
    explanation: str
    raw_line: str
    studio_anchor: str
    patch_name: str = ""
    source: str = ""
    target_asset: str = ""
    entry_key: str = ""


@dataclass(frozen=True)
class ParsedSmapiLog:
    """Result of reading and diagnosing the latest SMAPI log for a mod."""

    log_path: Path | None
    found: bool
    diagnostics: tuple[SmapiDiagnostic, ...] = ()
    error_count: int = 0
    warning_count: int = 0
    raw_lines: tuple[str, ...] = ()


def _truncate(text: str, limit: int = 110) -> str:
    clean = " ".join(text.split())
    if len(clean) <= limit:
        return clean
    return clean[: max(1, limit - 1)].rstrip() + "\u2026"


def _clean_patch_name(raw_name: str) -> str:
    return _LOG_TAG_STRIP_RE.sub("", raw_name).strip()


def _split_cp_patch_descriptor(raw_descriptor: str) -> tuple[str, str]:
    """Return ``(base_patch_name, entry_key)`` from a CP LogName descriptor."""
    entry_match = _CP_PATCH_ENTRY_RE.match(raw_descriptor)
    if entry_match is not None:
        return entry_match.group(1).strip(), entry_match.group(2).strip()
    op_match = _CP_PATCH_TEXTOP_RE.match(raw_descriptor)
    if op_match is not None:
        return op_match.group(1).strip(), f"text_op:{op_match.group(2)}"
    return raw_descriptor.strip(), ""


def _extract_slug(token: str, marker: str) -> str:
    folded = token.casefold()
    idx = folded.find(marker.casefold())
    if idx < 0:
        return ""
    slug = token[idx + len(marker) :].strip()
    return slug if _SAFE_SLUG_RE.match(slug) else ""


def _extract_item_slug(entry_key: str, mod_id: str) -> str:
    clean = entry_key.strip()
    if clean.startswith("(O)"):
        clean = clean[3:]
    if mod_id:
        prefix = f"{mod_id}_"
        if clean.casefold().startswith(prefix.casefold()):
            slug = clean[len(prefix) :]
            if _SAFE_SLUG_RE.match(slug):
                return slug
    if clean.startswith("{{ModId}}_"):
        slug = clean[len("{{ModId}}_") :]
        if _SAFE_SLUG_RE.match(slug):
            return slug
    return ""


def _lookup_event_id(
    game_event_id: str,
    character: Mapping[str, Any] | None,
    mod_id: str,
) -> str:
    if not isinstance(character, Mapping) or not game_event_id:
        return ""
    target = game_event_id.split("/", 1)[0].strip().casefold()
    for ev in character.get("events") or ():
        if not isinstance(ev, Mapping):
            continue
        ev_id = str(ev.get("id") or "").strip()
        if not ev_id:
            continue
        if ev_id.casefold() == target or target.endswith(f"_{ev_id.casefold()}"):
            return ev_id
        if mod_id and target == f"{mod_id}_{ev_id}".casefold():
            return ev_id
    return ""


def _artwork_variant_from_asset(asset_tail: str) -> str:
    folded = asset_tail.casefold()
    for variant in _ARTWORK_VARIANTS:
        if folded.endswith(f"_{variant}") or f"_{variant}_" in folded:
            return variant
    return "default"


def _anchor_from_from_file(from_file: str) -> tuple[str, str]:
    """Return ``(category, studio_anchor)`` for a missing ``FromFile`` asset path."""
    norm = from_file.replace("\\", "/").strip().casefold()
    if "objects.png" in norm or "custom_items/" in norm:
        return "item", "item:"
    if "dialogue" in norm and norm.endswith(".json"):
        return "dialogue", "dialogue:everyday"
    if "schedule" in norm and norm.endswith(".json"):
        return "schedule", "routine:daily"
    if "portrait" in norm:
        variant = _artwork_variant_from_asset(norm.rsplit(".", 1)[0])
        return "artwork", f"artwork:{variant}:portrait"
    if "sprite" in norm or "character" in norm:
        variant = _artwork_variant_from_asset(norm.rsplit(".", 1)[0])
        return "artwork", f"artwork:{variant}:sprite"
    if norm.endswith((".tmx", ".tbin")):
        return "home", "home:residence"
    return "asset", ""


def _anchor_from_target_asset(
    target_asset: str,
    *,
    entry_key: str = "",
    context_text: str = "",
    mod_id: str = "",
    character: Mapping[str, Any] | None = None,
) -> tuple[str, str]:
    """Map a Stardew Valley asset path to ``(category, canonical_12_scheme_anchor)``."""
    norm = target_asset.replace("\\", "/").strip().lstrip("/")
    if norm.casefold().endswith(".xnb"):
        norm = norm[:-4]
    folded = norm.casefold()
    ctx_folded = context_text.casefold()

    if folded == "data/events" or folded.startswith("data/events/"):
        ev_id = _lookup_event_id(entry_key, character, mod_id)
        if ev_id:
            candidate = f"story:event:{ev_id}:step:5:tab:test"
            if parse_studio_anchor(candidate) is not None:
                return "event", candidate
        return "event", "story:"

    if folded.startswith("characters/schedules/") or folded.startswith("strings/schedules/"):
        if entry_key and _SAFE_SLUG_RE.match(entry_key):
            candidate = f"routine:rule:{entry_key}"
            if parse_studio_anchor(candidate) is not None:
                return "schedule", candidate
        return "schedule", "routine:daily"

    if folded == "data/animationdescriptions":
        if entry_key and _SAFE_SLUG_RE.match(entry_key):
            candidate = f"routine:animation:{entry_key}"
            if parse_studio_anchor(candidate) is not None:
                return "schedule", candidate
        return "schedule", "routine:daily"

    if folded == "data/festivals" or folded.startswith("data/festivals/"):
        tail = norm.split("/", 2)[2] if norm.count("/") >= 2 else ""
        if tail and tail.casefold() != "festivaldates" and _SAFE_SLUG_RE.match(tail):
            candidate = f"festival:{tail}"
            if parse_studio_anchor(candidate) is not None:
                return "festival", candidate
        return "festival", "festival:list"

    if folded == "data/shops" and "desertfestival" in (ctx_folded + " " + entry_key.casefold()):
        return "festival", "festival:vendor"

    if folded == "data/moviesreactions":
        return "movie", "movie:"

    if folded == "data/concessiontastes":
        return "movie", "movie:concessions"

    if folded == "strings/characters" and "movieinvite_spouse_" in (ctx_folded + " " + entry_key.casefold()):
        return "movie", "movie:invites"

    if folded == "data/mail":
        slug = _extract_slug(entry_key, "_mail_")
        if slug and parse_studio_anchor(f"mail:{slug}") is not None:
            return "mail", f"mail:{slug}"
        return "mail", "mail:"

    if folded == "data/triggeractions":
        q_slug = _extract_slug(entry_key, "_trigger_quest_") or _extract_slug(entry_key, "_quest_")
        if q_slug and parse_studio_anchor(f"quest:{q_slug}") is not None:
            return "quest", f"quest:{q_slug}"
        m_slug = _extract_slug(entry_key, "_trigger_mail_") or _extract_slug(entry_key, "_mail_")
        if m_slug and parse_studio_anchor(f"mail:{m_slug}") is not None:
            return "mail", f"mail:{m_slug}"
        if "addquest" in ctx_folded:
            return "quest", "quest:"
        return "mail", "mail:"

    if folded == "data/quests":
        slug = _extract_slug(entry_key, "_quest_")
        if slug and parse_studio_anchor(f"quest:{slug}") is not None:
            return "quest", f"quest:{slug}"
        return "quest", "quest:"

    if folded == "data/objects" or (folded.startswith("mods/") and folded.endswith("/objects")):
        slug = _extract_item_slug(entry_key, mod_id)
        if slug and parse_studio_anchor(f"item:{slug}") is not None:
            return "item", f"item:{slug}"
        return "item", "item:"

    if folded in ("data/cookingrecipes", "data/craftingrecipes"):
        slug = _extract_item_slug(entry_key, mod_id)
        if slug and parse_studio_anchor(f"item:{slug}:recipe") is not None:
            return "item", f"item:{slug}:recipe"
        return "item", "item:"

    if folded == "data/npcgiftastes" or folded == "data/npcgifttastes":
        return "gifts", "gifts:taste:love"

    if folded.startswith("characters/dialogue/marriagedialogue"):
        if entry_key and _SAFE_SLUG_RE.match(entry_key):
            candidate = f"dialogue:marriage:{entry_key}"
            if parse_studio_anchor(candidate) is not None:
                return "dialogue", candidate
        return "dialogue", "dialogue:marriage"

    if folded.startswith("characters/dialogue/"):
        if entry_key and _SAFE_SLUG_RE.match(entry_key):
            candidate = f"dialogue:everyday:{entry_key}"
            if parse_studio_anchor(candidate) is not None:
                return "dialogue", candidate
        return "dialogue", "dialogue:everyday"

    if folded == "data/engagementdialogue":
        return "dialogue", "dialogue:engagement"

    if folded == "data/characters":
        if "friendsandfamily" in ctx_folded or "friendsandfamily" in entry_key.casefold():
            return "social", "social"
        return "social", "social:profile"

    if folded.startswith("portraits/"):
        tail = norm.split("/", 1)[1]
        variant = _artwork_variant_from_asset(tail)
        return "artwork", f"artwork:{variant}:portrait"

    if folded.startswith("characters/"):
        tail = norm.split("/", 1)[1]
        variant = _artwork_variant_from_asset(tail)
        return "artwork", f"artwork:{variant}:sprite"

    if folded == "data/furniture":
        return "home", "home:catalogue"

    if folded == "data/locations" or folded.startswith("maps/"):
        if "spouseroom" in ctx_folded:
            return "home", "home:spouse"
        if "spousepatio" in ctx_folded:
            return "home", "home:patio"
        return "home", "home:residence"

    return "content_patcher", ""


def _refine_anchor(
    anchor: str,
    *,
    target_asset: str = "",
    entry_key: str = "",
    mod_id: str = "",
    character: Mapping[str, Any] | None = None,
) -> str:
    """Refine a container anchor from Stage 1 when an entry key or festival asset narrows it."""
    if not anchor:
        return ""
    if anchor == "mail:" and entry_key:
        slug = _extract_slug(entry_key, "_trigger_mail_") or _extract_slug(entry_key, "_mail_")
        if slug and parse_studio_anchor(f"mail:{slug}") is not None:
            return f"mail:{slug}"
        q_slug = _extract_slug(entry_key, "_trigger_quest_") or _extract_slug(entry_key, "_quest_")
        if q_slug and parse_studio_anchor(f"quest:{q_slug}") is not None:
            return f"quest:{q_slug}"
    elif anchor == "quest:" and entry_key:
        slug = _extract_slug(entry_key, "_trigger_quest_") or _extract_slug(entry_key, "_quest_")
        if slug and parse_studio_anchor(f"quest:{slug}") is not None:
            return f"quest:{slug}"
    elif anchor == "item:" and entry_key:
        slug = _extract_item_slug(entry_key, mod_id)
        if slug:
            folded = target_asset.replace("\\", "/").casefold()
            candidate = (
                f"item:{slug}:recipe"
                if folded in ("data/cookingrecipes", "data/craftingrecipes")
                else f"item:{slug}"
            )
            if parse_studio_anchor(candidate) is not None:
                return candidate
    elif anchor == "story:" and entry_key:
        ev_id = _lookup_event_id(entry_key, character, mod_id)
        if ev_id:
            candidate = f"story:event:{ev_id}:step:5:tab:test"
            if parse_studio_anchor(candidate) is not None:
                return candidate
    elif anchor in ("festival:", "festival:list") and target_asset:
        norm = target_asset.replace("\\", "/").strip()
        if norm.casefold().startswith("data/festivals/"):
            fid = norm.split("/", 2)[2]
            if fid and fid.casefold() != "festivaldates" and parse_studio_anchor(f"festival:{fid}") is not None:
                return f"festival:{fid}"
    return anchor


def _category_from_anchor(anchor: str, fallback: str) -> str:
    parsed = parse_studio_anchor(anchor)
    if parsed is None:
        return fallback
    return {
        "story": "event",
        "routine": "schedule",
        "festival": "festival",
        "dialogue": "dialogue",
        "movie": "movie",
        "gifts": "gifts",
        "item": "item",
        "mail": "mail",
        "quest": "quest",
        "social": "social",
        "artwork": "artwork",
        "home": "home",
    }.get(parsed.scheme, fallback)


def _explain_cp_reason(target_asset: str, reason: str) -> tuple[str, str]:
    """Return ``(summary_prefix, explanation)`` tailored to a CP 2.9.1 patch reason."""
    missing = _FROM_FILE_MISSING_RE.search(reason)
    if missing is not None:
        file_ref = missing.group(1) or missing.group(2) or "asset"
        return (
            f"Missing asset '{file_ref}' for {target_asset}",
            (
                f"Content Patcher could not find FromFile '{file_ref}' while patching "
                f"'{target_asset}'. Make sure the file is included in your exported pack "
                "or re-export the character mod."
            ),
        )
    if _JSON_PARSE_RE.search(reason):
        return (
            f"JSON parse error in patch for {target_asset}",
            (
                f"Content Patcher could not parse JSON while applying the patch to "
                f"'{target_asset}': {reason.strip()}. Check formatting or re-export the mod."
            ),
        )
    folded = reason.casefold()
    if "invalid target" in folded or "unknown target" in folded or "not a valid" in folded:
        return (
            f"Invalid target '{target_asset}'",
            (
                f"Content Patcher rejected target asset '{target_asset}': {reason.strip()}. "
                "Verify the target asset path matches a valid Stardew Valley 1.6 asset."
            ),
        )
    if "ordered list" in folded:
        return (
            f"MoveEntries unsupported on '{target_asset}'",
            (
                f"Content Patcher cannot move entries on '{target_asset}' because it is not "
                "an ordered list asset."
            ),
        )
    return (
        f"Patch failed on {target_asset}",
        f"Content Patcher failed to apply your patch to '{target_asset}': {reason.strip()}",
    )


def _group_log_records(log_text: str) -> list[tuple[DiagnosticSeverity, str, str, str]]:
    """Group raw SMAPI log text into ``(severity, source, first_line, full_block)`` records."""
    records: list[tuple[DiagnosticSeverity, str, str, str]] = []
    cur_sev: DiagnosticSeverity | None = None
    cur_src = ""
    cur_first = ""
    cur_lines: list[str] = []

    def flush() -> None:
        nonlocal cur_sev, cur_src, cur_first, cur_lines
        if cur_sev is not None and cur_lines:
            records.append((cur_sev, cur_src, cur_first, "\n".join(cur_lines)))
        cur_sev = None
        cur_src = ""
        cur_first = ""
        cur_lines = []

    for raw_line in log_text.splitlines():
        if not raw_line.strip():
            continue
        header = _SMAPI_HEADER_RE.match(raw_line)
        if header is not None:
            flush()
            level = header.group(1).upper()
            source = header.group(2).strip()
            body = header.group(3)
            if level in ("ERROR", "ALERT"):
                cur_sev = "error"
                cur_src = source
                cur_first = raw_line
                cur_lines = [body]
            elif level == "WARN":
                cur_sev = "warning"
                cur_src = source
                cur_first = raw_line
                cur_lines = [body]
            else:
                cur_sev = None
        elif cur_sev is not None:
            # Attach indented stack/detail line to the current diagnostic entry.
            if raw_line[0].isspace() or _JSON_PARSE_RE.search(raw_line):
                cur_lines.append(raw_line.strip())
            elif _STANDALONE_DIAG_RE.match(raw_line.lstrip()):
                flush()
                cur_sev = "warning" if raw_line.lstrip().upper().startswith("WARN") else "error"
                cur_src = "SMAPI"
                cur_first = raw_line
                cur_lines = [raw_line.strip()]
            else:
                cur_lines.append(raw_line.strip())
        else:
            if _STANDALONE_DIAG_RE.match(raw_line.lstrip()) or extract_log_name_anchor(raw_line):
                sev: DiagnosticSeverity = (
                    "warning" if raw_line.lstrip().upper().startswith("WARN") else "error"
                )
                records.append((sev, "SMAPI", raw_line, raw_line.strip()))

    flush()
    return records


def _record_matches_mod(
    first_line: str,
    block: str,
    *,
    mod_id: str,
    npc_internal_name: str,
    npc_id: str,
) -> bool:
    if not mod_id and not npc_internal_name and not npc_id:
        return True
    combined = first_line + "\n" + block
    if extract_log_name_anchor(combined) is not None:
        return True
    folded = combined.casefold()
    if mod_id and mod_id.casefold() in folded:
        return True
    if npc_id and npc_id.casefold() in folded:
        return True
    if npc_internal_name:
        name_folded = npc_internal_name.casefold()
        if f"[cp] {name_folded}" in folded:
            return True
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(npc_internal_name)}(?![A-Za-z0-9])", combined, re.IGNORECASE):
            return True
    return False


def _diagnose_record(
    severity: DiagnosticSeverity,
    source: str,
    raw_line: str,
    block: str,
    *,
    mod_id: str,
    character: Mapping[str, Any] | None,
) -> SmapiDiagnostic | None:
    first_body = block.splitlines()[0].strip() if block else raw_line.strip()
    if not first_body or set(first_body) <= {"-", "="}:
        return None
    if first_body in ("Skipped mods", "These mods could not be added to your game."):
        return None

    # Stage 1: Direct structured [MEETC#TE:<anchor>] tag match.
    stage1_anchor = extract_log_name_anchor(block) or extract_log_name_anchor(raw_line) or ""

    # Stage 2A: Content Patcher 2.9.1 patch failures.
    cp_match = _CP_APPLY_PATCH_RE.search(block)
    if cp_match is not None:
        _patch_kind, raw_desc, target_asset, reason = (
            cp_match.group(1).lower(),
            cp_match.group(2),
            cp_match.group(3).strip(),
            cp_match.group(4).strip(),
        )
        base_desc, entry_key = _split_cp_patch_descriptor(raw_desc)
        patch_name = _clean_patch_name(base_desc)
        summary_head, explanation = _explain_cp_reason(target_asset, reason)
        if stage1_anchor:
            anchor = _refine_anchor(
                stage1_anchor,
                target_asset=target_asset,
                entry_key=entry_key,
                mod_id=mod_id,
                character=character,
            )
            category = _category_from_anchor(anchor, "content_patcher")
        else:
            category, anchor = _anchor_from_target_asset(
                target_asset,
                entry_key=entry_key,
                context_text=block,
                mod_id=mod_id,
                character=character,
            )
            missing = _FROM_FILE_MISSING_RE.search(reason)
            if not anchor and missing is not None:
                category, anchor = _anchor_from_from_file(missing.group(1) or missing.group(2) or "")
        return SmapiDiagnostic(
            severity=severity,
            category=category,
            summary=_truncate(summary_head),
            explanation=explanation,
            raw_line=raw_line,
            studio_anchor=anchor,
            patch_name=patch_name,
            source=source or "Content Patcher",
            target_asset=target_asset,
            entry_key=entry_key,
        )

    cp_load_match = _CP_APPLY_LOAD_RE.search(block)
    if cp_load_match is not None:
        raw_desc, target_asset, reason = (
            cp_load_match.group(1),
            cp_load_match.group(2).strip(),
            cp_load_match.group(3).strip(),
        )
        base_desc, entry_key = _split_cp_patch_descriptor(raw_desc)
        patch_name = _clean_patch_name(base_desc)
        summary_head, explanation = _explain_cp_reason(target_asset, reason)
        if stage1_anchor:
            anchor = _refine_anchor(
                stage1_anchor,
                target_asset=target_asset,
                entry_key=entry_key,
                mod_id=mod_id,
                character=character,
            )
            category = _category_from_anchor(anchor, "content_patcher")
        else:
            category, anchor = _anchor_from_target_asset(
                target_asset,
                entry_key=entry_key,
                context_text=block,
                mod_id=mod_id,
                character=character,
            )
            missing = _FROM_FILE_MISSING_RE.search(reason)
            if not anchor and missing is not None:
                category, anchor = _anchor_from_from_file(missing.group(1) or missing.group(2) or "")
        return SmapiDiagnostic(
            severity=severity,
            category=category,
            summary=_truncate(summary_head),
            explanation=explanation,
            raw_line=raw_line,
            studio_anchor=anchor,
            patch_name=patch_name,
            source=source or "Content Patcher",
            target_asset=target_asset,
            entry_key=entry_key,
        )

    cp_move_match = _CP_MOVE_ENTRIES_RE.search(block)
    if cp_move_match is not None:
        raw_desc, target_asset, reason = (
            cp_move_match.group(1),
            cp_move_match.group(2).strip(),
            cp_move_match.group(3).strip(),
        )
        patch_name = _clean_patch_name(raw_desc)
        summary_head, explanation = _explain_cp_reason(target_asset, reason)
        category, fallback_anchor = _anchor_from_target_asset(
            target_asset,
            context_text=block,
            mod_id=mod_id,
            character=character,
        )
        anchor = stage1_anchor or fallback_anchor
        return SmapiDiagnostic(
            severity=severity,
            category=_category_from_anchor(anchor, category),
            summary=_truncate(summary_head),
            explanation=explanation,
            raw_line=raw_line,
            studio_anchor=anchor,
            patch_name=patch_name,
            source=source or "Content Patcher",
            target_asset=target_asset,
        )

    cp_ctx_match = _CP_CONTEXT_ERROR_RE.search(block)
    if cp_ctx_match is not None:
        raw_desc = cp_ctx_match.group(1).strip().strip('"')
        patch_name = _clean_patch_name(raw_desc)
        anchor = stage1_anchor
        category = _category_from_anchor(anchor, "content_patcher")
        return SmapiDiagnostic(
            severity=severity,
            category=category,
            summary=_truncate(f"Patch condition failed: {patch_name or 'context update'}"),
            explanation=(
                f"Content Patcher patch '{patch_name or raw_desc}' failed while evaluating its "
                "When conditions during context update. Check event, season, heart, or token conditions."
            ),
            raw_line=raw_line,
            studio_anchor=anchor,
            patch_name=patch_name,
            source=source or "Content Patcher",
        )

    # Stage 2B: Stardew Valley runtime game errors (events, festivals, mail, triggers, quests).
    ev_match = _GAME_EVENT_RE.search(block)
    if ev_match is not None:
        game_ev_id, reason = ev_match.group(1).strip(), ev_match.group(2).strip()
        ev_id = _lookup_event_id(game_ev_id, character, mod_id)
        anchor = stage1_anchor or (f"story:event:{ev_id}:step:5:tab:test" if ev_id else "story:")
        return SmapiDiagnostic(
            severity=severity,
            category="event",
            summary=_truncate(f"Heart event '{game_ev_id}' failed at runtime"),
            explanation=(
                f"Stardew Valley rejected Heart Event '{game_ev_id}': {reason}. "
                "Check event commands, actor IDs, and tile positions in Heart Events Studio."
            ),
            raw_line=raw_line,
            studio_anchor=anchor,
            source=source or "game",
            target_asset="Data/Events",
            entry_key=game_ev_id,
        )

    fest_match = _GAME_FESTIVAL_RE.search(block)
    if fest_match is not None:
        field_name, entry_val, reason = (
            fest_match.group(1).strip(),
            fest_match.group(2).strip(),
            fest_match.group(3).strip(),
        )
        fid_match = _FESTIVAL_ID_RE.search(block)
        fid = fid_match.group(1).lower() if fid_match is not None else ""
        anchor = stage1_anchor or (f"festival:{fid}" if fid else "festival:list")
        return SmapiDiagnostic(
            severity=severity,
            category="festival",
            summary=_truncate(f"Invalid festival placement on '{field_name}'"),
            explanation=(
                f"Stardew Valley rejected festival actor entry '{entry_val}' in '{field_name}': "
                f"{reason}. Check tile coordinates and facing direction in Festivals."
            ),
            raw_line=raw_line,
            studio_anchor=anchor,
            source=source or "game",
            target_asset=f"Data/Festivals/{fid}" if fid else "Data/Festivals",
            entry_key=field_name,
        )

    letter_recipe_match = _GAME_LETTER_RECIPE_RE.search(block)
    if letter_recipe_match is not None:
        mail_id, recipe_kind, recipe_key = (
            letter_recipe_match.group(1).strip(),
            letter_recipe_match.group(2).lower(),
            letter_recipe_match.group(3).strip(),
        )
        slug = _extract_slug(mail_id, "_mail_")
        anchor = stage1_anchor or (f"mail:{slug}" if slug and parse_studio_anchor(f"mail:{slug}") else "mail:")
        spacing_hint = (
            "Cooking recipe keys keep spaces intact in %item cookingRecipe."
            if recipe_kind == "cooking"
            else "Multi-word crafting recipe keys must use underscores in %item craftingRecipe."
        )
        return SmapiDiagnostic(
            severity=severity,
            category="mail",
            summary=_truncate(f"Letter '{mail_id}' references unknown {recipe_kind} recipe '{recipe_key}'"),
            explanation=(
                f"Mailbox letter '{mail_id}' points to an unknown {recipe_kind} recipe '{recipe_key}'. "
                f"{spacing_hint}"
            ),
            raw_line=raw_line,
            studio_anchor=anchor,
            source=source or "game",
            target_asset="Data/mail",
            entry_key=mail_id,
        )

    letter_match = _GAME_LETTER_RE.search(block)
    if letter_match is not None:
        mail_id, reason = letter_match.group(1).strip(), letter_match.group(2).strip()
        slug = _extract_slug(mail_id, "_mail_")
        anchor = stage1_anchor or (f"mail:{slug}" if slug and parse_studio_anchor(f"mail:{slug}") else "mail:")
        return SmapiDiagnostic(
            severity=severity,
            category="mail",
            summary=_truncate(f"Mailbox letter '{mail_id}' could not be parsed"),
            explanation=(
                f"Stardew Valley could not parse letter '{mail_id}': {reason}. "
                "Check formatting tags ([letterbg], [textcolor]), %item syntax, and [#] title."
            ),
            raw_line=raw_line,
            studio_anchor=anchor,
            source=source or "game",
            target_asset="Data/mail",
            entry_key=mail_id,
        )

    trigger_match = _GAME_TRIGGER_RE.search(block)
    if trigger_match is not None:
        action_id, action_str, tail = (
            trigger_match.group(1).strip(),
            trigger_match.group(2).strip(),
            trigger_match.group(3).strip(),
        )
        q_slug = _extract_slug(action_id, "_trigger_quest_") or _extract_slug(action_id, "_quest_")
        m_slug = _extract_slug(action_id, "_trigger_mail_") or _extract_slug(action_id, "_mail_")
        if stage1_anchor:
            anchor = stage1_anchor
        elif q_slug and parse_studio_anchor(f"quest:{q_slug}"):
            anchor = f"quest:{q_slug}"
        elif m_slug and parse_studio_anchor(f"mail:{m_slug}"):
            anchor = f"mail:{m_slug}"
        elif "addquest" in action_str.casefold():
            anchor = "quest:"
        else:
            anchor = "mail:"
        return SmapiDiagnostic(
            severity=severity,
            category="quest" if anchor.startswith("quest:") else "mail",
            summary=_truncate(f"Trigger action '{action_id}' failed"),
            explanation=(
                f"Delivery trigger '{action_id}' could not run '{action_str}'{(' ' + tail) if tail else ''}. "
                "Verify the target mail/quest ID and Game State Query conditions."
            ),
            raw_line=raw_line,
            studio_anchor=anchor,
            source=source or "game",
            target_asset="Data/TriggerActions",
            entry_key=action_id,
        )

    quest_type_match = _GAME_QUEST_TYPE_RE.search(block)
    if quest_type_match is not None:
        bad_type = quest_type_match.group(1).strip()
        q_match = _GAME_QUEST_RE.search(block)
        quest_id = q_match.group(1).strip() if q_match is not None else ""
        slug = _extract_slug(quest_id, "_quest_")
        anchor = stage1_anchor or (f"quest:{slug}" if slug and parse_studio_anchor(f"quest:{slug}") else "quest:")
        return SmapiDiagnostic(
            severity=severity,
            category="quest",
            summary=_truncate(f"Unsupported quest type '{bad_type}'"),
            explanation=(
                f"Stardew Valley 1.6 does not support quest type '{bad_type}' in Data/Quests "
                "(use ItemDelivery, ItemHarvest, Location, Crafting, Monster, Building, LostItem, "
                "SecretLostItem, Basic, or Social)."
            ),
            raw_line=raw_line,
            studio_anchor=anchor,
            source=source or "game",
            target_asset="Data/Quests",
            entry_key=quest_id,
        )

    quest_match = _GAME_QUEST_RE.search(block)
    if quest_match is not None:
        quest_id, reason = quest_match.group(1).strip(), quest_match.group(2).strip()
        slug = _extract_slug(quest_id, "_quest_")
        anchor = stage1_anchor or (f"quest:{slug}" if slug and parse_studio_anchor(f"quest:{slug}") else "quest:")
        return SmapiDiagnostic(
            severity=severity,
            category="quest",
            summary=_truncate(f"Quest '{quest_id}' failed to parse"),
            explanation=(
                f"Stardew Valley rejected quest '{quest_id}': {reason}. "
                "Check for '/' characters inside text fields and confirm ItemDelivery/LostItem/"
                "SecretLostItem quests include a non-empty reaction line."
            ),
            raw_line=raw_line,
            studio_anchor=anchor,
            source=source or "game",
            target_asset="Data/Quests",
            entry_key=quest_id,
        )

    # Stage 2C: SMAPI asset load/edit crash or blocked asset replacement.
    asset_crash = _SMAPI_ASSET_LOAD_RE.search(block)
    if asset_crash is not None:
        target_asset = asset_crash.group(1).strip()
        detail = asset_crash.group(2).strip().lstrip(".")
        category, fallback_anchor = _anchor_from_target_asset(
            target_asset,
            context_text=block,
            mod_id=mod_id,
            character=character,
        )
        anchor = stage1_anchor or fallback_anchor
        return SmapiDiagnostic(
            severity=severity,
            category=_category_from_anchor(anchor, category),
            summary=_truncate(f"SMAPI failed loading/editing '{target_asset}'"),
            explanation=(
                f"SMAPI encountered an error on asset '{target_asset}'"
                f"{(': ' + detail) if detail else '.'} "
                "Check that the exported file exists and uses valid PNG dimensions or Stardew 1.6 JSON."
            ),
            raw_line=raw_line,
            studio_anchor=anchor,
            source=source or "SMAPI",
            target_asset=target_asset,
        )

    # Stage 2D: Missing FromFile / file not found outside a matched CP apply template.
    missing_file = _FROM_FILE_MISSING_RE.search(block)
    if missing_file is not None:
        file_ref = missing_file.group(1) or missing_file.group(2) or "asset"
        category, fallback_anchor = _anchor_from_from_file(file_ref)
        anchor = stage1_anchor or fallback_anchor
        return SmapiDiagnostic(
            severity=severity,
            category=_category_from_anchor(anchor, category),
            summary=_truncate(f"Missing asset file '{file_ref}'"),
            explanation=(
                f"Your content pack references missing file '{file_ref}'. "
                "Check the file path or re-export the mod archive."
            ),
            raw_line=raw_line,
            studio_anchor=anchor,
            source=source or "Content Patcher",
        )

    # Stage 2E: JSON parse / pack preload / configuration errors.
    if _JSON_PARSE_RE.search(block):
        asset_match = _ASSET_TOKEN_RE.search(block)
        target_asset = asset_match.group(1) if asset_match is not None else ""
        anchor = stage1_anchor
        if not anchor and target_asset:
            _, anchor = _anchor_from_target_asset(
                target_asset,
                context_text=block,
                mod_id=mod_id,
                character=character,
            )
        if not anchor:
            folded = block.casefold()
            if "dialogue.json" in folded:
                anchor = "dialogue:everyday"
            elif "schedule.json" in folded:
                anchor = "routine:daily"
        return SmapiDiagnostic(
            severity=severity,
            category="json",
            summary=_truncate(first_body),
            explanation=(
                "SMAPI or Content Patcher failed to parse a JSON file in your content pack "
                "(such as content.json, manifest.json, or an asset JSON file). "
                "Check for syntax errors or re-export the mod cleanly."
            ),
            raw_line=raw_line,
            studio_anchor=anchor,
            source=source or "SMAPI",
            target_asset=target_asset,
        )

    # Stage 2F: Fallback asset-token scan for any remaining mod-relevant warning/error.
    asset_match = _ASSET_TOKEN_RE.search(block)
    target_asset = asset_match.group(1) if asset_match is not None else ""
    if stage1_anchor:
        anchor = _refine_anchor(stage1_anchor, target_asset=target_asset, mod_id=mod_id, character=character)
        category = _category_from_anchor(anchor, "smapi")
    elif target_asset:
        category, anchor = _anchor_from_target_asset(
            target_asset,
            context_text=block,
            mod_id=mod_id,
            character=character,
        )
    else:
        category = "content_patcher" if "content patcher" in source.casefold() else "smapi"
        anchor = ""

    return SmapiDiagnostic(
        severity=severity,
        category=category,
        summary=_truncate(first_body),
        explanation=(
            f"SMAPI reported a {severity} affecting '{target_asset}': {first_body}"
            if target_asset
            else f"SMAPI reported a {severity} for this mod: {first_body}"
        ),
        raw_line=raw_line,
        studio_anchor=anchor,
        source=source or "SMAPI",
        target_asset=target_asset,
    )


def parse_smapi_log_for_mod(
    log_text: str,
    *,
    mod_id: str = "",
    npc_internal_name: str = "",
    npc_id: str = "",
    character: Mapping[str, Any] | None = None,
) -> tuple[SmapiDiagnostic, ...]:
    """Parse SMAPI log text into deduplicated ``SmapiDiagnostic`` tuples.

    Stage 1 matches structured ``[MEETC#TE:<anchor>]`` tags directly.
    Stage 2 matches verbatim Content Patcher 2.9.1 & SMAPI error/warning
    patterns and maps them to plain-English explanations and 12-scheme anchors.
    """
    if not isinstance(log_text, str) or not log_text.strip():
        return ()

    clean_mod = str(mod_id or "").strip()
    clean_npc_name = str(npc_internal_name or "").strip()
    clean_npc_id = str(npc_id or "").strip()

    diagnostics: list[SmapiDiagnostic] = []
    seen: set[tuple[str, str, str, str, str]] = set()

    for severity, source, raw_line, block in _group_log_records(log_text):
        if not _record_matches_mod(
            raw_line,
            block,
            mod_id=clean_mod,
            npc_internal_name=clean_npc_name,
            npc_id=clean_npc_id,
        ):
            continue
        diag = _diagnose_record(
            severity,
            source,
            raw_line,
            block,
            mod_id=clean_mod,
            character=character,
        )
        if diag is None:
            continue
        dedupe_key = (diag.severity, diag.category, diag.summary, diag.studio_anchor, diag.raw_line)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        diagnostics.append(diag)

    return tuple(diagnostics)


def analyze_latest_smapi_log(
    game_root: str | Path | None,
    mod_id: str,
    *,
    npc_internal_name: str = "",
    npc_id: str | None = None,
    log_path: str | Path | None = None,
    character: Mapping[str, Any] | None = None,
    limit: int = 200,
    include_all_errors: bool = True,
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | Path | None = None,
) -> ParsedSmapiLog:
    """Read the latest SMAPI log via ``playtesting.read_latest_smapi_log_for_mod`` and diagnose it."""
    _ = game_root  # Kept in signature for caller symmetry; SMAPI logs live in OS ErrorLogs.
    resolved_log_path = log_path
    if resolved_log_path is None and isinstance(game_root, (str, Path)):
        candidate = Path(game_root)
        if candidate.is_file() and candidate.name.lower().endswith(".txt"):
            resolved_log_path = candidate

    report = read_latest_smapi_log_for_mod(
        mod_id,
        npc_id=npc_id,
        internal_name=npc_internal_name or None,
        log_path=resolved_log_path,
        limit=limit,
        include_all_errors=include_all_errors,
        platform=platform,
        env=env,
        home=home,
    )
    if not report.found:
        return ParsedSmapiLog(log_path=report.log_path, found=False)

    diagnostics = parse_smapi_log_for_mod(
        "\n".join(report.lines),
        mod_id=mod_id,
        npc_internal_name=npc_internal_name,
        npc_id=npc_id or "",
        character=character,
    )
    error_count = sum(1 for item in diagnostics if item.severity == "error")
    warning_count = sum(1 for item in diagnostics if item.severity == "warning")
    return ParsedSmapiLog(
        log_path=report.log_path,
        found=True,
        diagnostics=diagnostics,
        error_count=error_count,
        warning_count=warning_count,
        raw_lines=report.lines,
    )
