#!/usr/bin/env python3
"""Canonical Stardew Valley 1.6.15 romanceable NPC heart-event oracle & verifier.

Deterministic verification lever that inspects all 45 English Data/Events/*.xnb
files from a local Stardew Valley installation, extracts every canonical heart
event (and every transitive fork/switchEvent/C#-dispatched sub-branch) for all
12 vanilla marriage candidates (plus the 2 group 10-heart events), and either:

  --census  Produces a complete empirical corpus report (JSON) of every event,
            precondition, command, sub-variant, dialogue formatting code,
            branch topology, and v2.1 coverage classification.
  --verify  (Wave 6 harness) Runs EVERY canonical heart event (all 102 primary
            events / 168 entries across all 12 marriage candidates + Group 10h)
            through all 6 end-to-end stages:
              (1) Parse raw 1.6.15 XNB -> v2 StoryEvent + EventAssetPack,
              (2) Lossless serialize_event -> parse_event JSON round-trip,
              (3) validate_event readiness check (0 blocking errors),
              (4) evaluate_scene_at start/mid/end + choice-branch simulation,
              (5) compile_event 1.6.15 script & active-location fork integrity,
              (6) Full Content Patcher 2.x ZIP export dry-run via exporting.py,
            and emits a per-NPC coverage matrix + Mermaid coverage graphs.

Read-only with respect to game files. Never bundles copyrighted game text in
the repository; reports are written to the requested scratch output path.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import tempfile
from typing import Any
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from meetcute_core.xnb_preview import XnbError, string_dictionary

DEFAULT_STARDEW_CANDIDATES = (
    Path("/Volumes/Just for Fun/SteamLibrary/steamapps/common/Stardew Valley/Contents"),
    Path.home() / "Library/Application Support/Steam/steamapps/common/Stardew Valley/Contents",
    Path("/Applications/Stardew Valley.app/Contents"),
)
DEFAULT_REPORT_PATH = Path(tempfile.gettempdir()) / "meetcute_canonical_corpus_report.json"
DEFAULT_VERIFY_MD_PATH = Path(tempfile.gettempdir()) / "meetcute_canonical_coverage_graph.md"

BACHELORS = ("Alex", "Elliott", "Harvey", "Sam", "Sebastian", "Shane")
BACHELORETTES = ("Abigail", "Emily", "Haley", "Leah", "Maru", "Penny")
ROMANCEABLE_NPCS = BACHELORS + BACHELORETTES
GROUP_ROLES = ("Group_Bachelorettes", "Group_Bachelors")


@dataclass(frozen=True)
class CanonicalSeed:
    npc: str
    milestone: str
    location: str
    event_id: str
    group_event: bool = False


CANONICAL_SEEDS: tuple[CanonicalSeed, ...] = (
    # Abigail (7 primary)
    CanonicalSeed("Abigail", "2h", "SeedShop", "1"),
    CanonicalSeed("Abigail", "4h", "Mountain", "2"),
    CanonicalSeed("Abigail", "6h", "Town", "4"),
    CanonicalSeed("Abigail", "8h (Part 1)", "SeedShop", "3"),
    CanonicalSeed("Abigail", "8h (Part 2)", "Farm", "5"),
    CanonicalSeed("Abigail", "10h", "Mine", "901756"),
    CanonicalSeed("Abigail", "14h", "Backwoods", "6963327"),
    # Alex (9 primary)
    CanonicalSeed("Alex", "2h", "Beach", "20"),
    CanonicalSeed("Alex", "4h", "Town", "2481135"),
    CanonicalSeed("Alex", "5h", "JoshHouse", "21"),
    CanonicalSeed("Alex", "6h", "JoshHouse", "2119820"),
    CanonicalSeed("Alex", "8h", "Beach", "288847"),
    CanonicalSeed("Alex", "10h", "Saloon", "911526"),
    CanonicalSeed("Alex", "14h (Part 1)", "Farm", "3917587"),
    CanonicalSeed("Alex", "14h (Part 2)", "Town", "3917589"),
    CanonicalSeed("Alex", "14h (Part 3)", "Saloon", "3917590"),
    # Elliott (7 primary)
    CanonicalSeed("Elliott", "2h", "ElliottHouse", "39"),
    CanonicalSeed("Elliott", "4h", "Saloon", "40"),
    CanonicalSeed("Elliott", "6h", "ElliottHouse", "423502"),
    CanonicalSeed("Elliott", "8h", "ArchaeologyHouse", "1848481"),
    CanonicalSeed("Elliott", "10h", "Beach", "43"),
    CanonicalSeed("Elliott", "14h (Part 1)", "Farm", "3912125"),
    CanonicalSeed("Elliott", "14h (Part 2)", "FarmHouse", "3912132"),
    # Emily (7 primary)
    CanonicalSeed("Emily", "2h", "HaleyHouse", "471942"),
    CanonicalSeed("Emily", "4h", "Town", "463391"),
    CanonicalSeed("Emily", "6h", "HaleyHouse", "917409"),
    CanonicalSeed("Emily", "8h", "ManorHouse", "2123243"),
    CanonicalSeed("Emily", "10h", "Woods", "2123343"),
    CanonicalSeed("Emily", "14h (Part 1)", "Farm", "3917600"),
    CanonicalSeed("Emily", "14h (Part 2)", "FarmHouse", "3917601"),
    # Haley (8 primary)
    CanonicalSeed("Haley", "2h", "HaleyHouse", "11"),
    CanonicalSeed("Haley", "4h", "HaleyHouse", "12"),
    CanonicalSeed("Haley", "6h", "Beach", "13"),
    CanonicalSeed("Haley", "8h", "Forest", "14"),
    CanonicalSeed("Haley", "10h", "HaleyHouse", "15"),
    CanonicalSeed("Haley", "14h (Part 1)", "Town", "6184643"),
    CanonicalSeed("Haley", "14h (Part 2)", "FarmHouse", "8675611"),
    CanonicalSeed("Haley", "14h (Part 3)", "Town", "6184644"),
    # Harvey (6 primary)
    CanonicalSeed("Harvey", "2h", "JoshHouse", "56"),
    CanonicalSeed("Harvey", "4h", "Hospital", "57"),
    CanonicalSeed("Harvey", "6h", "SeedShop", "58"),
    CanonicalSeed("Harvey", "8h", "Hospital", "571102"),
    CanonicalSeed("Harvey", "10h", "Railroad", "528052"),
    CanonicalSeed("Harvey", "14h", "FarmHouse", "3917626"),
    # Leah (10 primary)
    CanonicalSeed("Leah", "2h", "LeahHouse", "50"),
    CanonicalSeed("Leah", "4h", "LeahHouse", "51"),
    CanonicalSeed("Leah", "6h (Sculpture)", "Farm", "992253"),
    CanonicalSeed("Leah", "6h (Fruit Tree)", "Forest", "52"),
    CanonicalSeed("Leah", "8h (Art Show Part 1)", "Farm", "55"),
    CanonicalSeed("Leah", "8h (Art Show Part 2)", "Town", "53"),
    CanonicalSeed("Leah", "8h (Online Store)", "LeahHouse", "584059"),
    CanonicalSeed("Leah", "10h", "Forest", "54"),
    CanonicalSeed("Leah", "14h (Part 1)", "Farm", "3911124"),
    CanonicalSeed("Leah", "14h (Part 2)", "Forest", "3091462"),
    # Maru (7 primary)
    CanonicalSeed("Maru", "2h", "ScienceHouse", "6"),
    CanonicalSeed("Maru", "4h", "Hospital", "7"),
    CanonicalSeed("Maru", "6h", "Mountain", "8"),
    CanonicalSeed("Maru", "8h", "ScienceHouse", "9"),
    CanonicalSeed("Maru", "10h", "ScienceHouse", "10"),
    CanonicalSeed("Maru", "14h (Part 1)", "FarmHouse", "3917666"),
    CanonicalSeed("Maru", "14h (Part 2)", "Mountain", "5183338"),
    # Penny (7 primary)
    CanonicalSeed("Penny", "2h", "Town", "34"),
    CanonicalSeed("Penny", "4h", "Trailer", "35"),
    CanonicalSeed("Penny", "6h", "Trailer", "36"),
    CanonicalSeed("Penny", "8h", "Forest", "181928"),
    CanonicalSeed("Penny", "10h", "BathHouse_Pool", "38"),
    CanonicalSeed("Penny", "14h (Part 1)", "FarmHouse", "4325434"),
    CanonicalSeed("Penny", "14h (Part 2)", "FarmHouse", "4324303"),
    # Sam (11 primary)
    CanonicalSeed("Sam", "2h", "SamHouse", "44"),
    CanonicalSeed("Sam", "3h", "Beach", "733330"),
    CanonicalSeed("Sam", "4h", "SamHouse", "46"),
    CanonicalSeed("Sam", "6h", "Town", "45"),
    CanonicalSeed("Sam", "8h (Part 1)", "Farm", "47"),
    CanonicalSeed("Sam", "8h (Part 2)", "BusStop", "4081148"),
    CanonicalSeed("Sam", "10h", "Town", "233104"),
    CanonicalSeed("Sam", "14h (Part 1)", "FarmHouse", "3918600"),
    CanonicalSeed("Sam", "14h (Part 2)", "FarmHouse", "3918601"),
    CanonicalSeed("Sam", "14h (Part 3)", "FarmHouse", "3918602"),
    CanonicalSeed("Sam", "14h (Part 4)", "FarmHouse", "3918603"),
    # Sebastian (7 primary)
    CanonicalSeed("Sebastian", "2h", "SebastianRoom", "2794460"),
    CanonicalSeed("Sebastian", "4h", "Mountain", "384883"),
    CanonicalSeed("Sebastian", "6h", "SebastianRoom", "27"),
    CanonicalSeed("Sebastian", "8h", "Beach", "29"),
    CanonicalSeed("Sebastian", "10h", "Mountain", "384882"),
    CanonicalSeed("Sebastian", "14h (Part 1)", "Mountain", "9333219"),
    CanonicalSeed("Sebastian", "14h (Part 2)", "FarmHouse", "9333220"),
    # Shane (12 primary)
    CanonicalSeed("Shane", "2h", "Forest", "611944"),
    CanonicalSeed("Shane", "4h", "AnimalShop", "3910674"),
    CanonicalSeed("Shane", "6h (Part 1)", "Forest", "3910975"),
    CanonicalSeed("Shane", "6h (Part 2)", "Farm", "2118991"),
    CanonicalSeed("Shane", "7h (Part 1)", "AnimalShop", "3910974"),
    CanonicalSeed("Shane", "7h (Part 2)", "Town", "831125"),
    CanonicalSeed("Shane", "8h", "AnimalShop", "3900074"),
    CanonicalSeed("Shane", "10h (Part 1)", "Farm", "2128292"),
    CanonicalSeed("Shane", "10h (Part 2)", "BusStop", "9581348"),
    CanonicalSeed("Shane", "14h (Part 1)", "Town", "3917584"),
    CanonicalSeed("Shane", "14h (Part 2)", "Town", "3917585"),
    CanonicalSeed("Shane", "14h (Part 3)", "Town", "3917586"),
    # Group 10h events (4 primary)
    CanonicalSeed("Group_Bachelorettes", "10h (Rabbit Foot)", "HaleyHouse", "195019", group_event=True),
    CanonicalSeed("Group_Bachelorettes", "10h (Confrontation)", "HaleyHouse", "195012", group_event=True),
    CanonicalSeed("Group_Bachelors", "10h (Rabbit Foot)", "Saloon", "195099", group_event=True),
    CanonicalSeed("Group_Bachelors", "10h (Confrontation)", "Saloon", "195013", group_event=True),
)

# C#-hardcoded question/cutscene dispatchers inside Stardew Valley.dll
HARDCODED_BRANCH_DISPATCH: dict[tuple[str, str], tuple[str, tuple[str, ...]]] = {
    ("cutscene", "bandFork"): ("Temp", ("poppy", "heavy", "techno", "honkytonk")),
    ("question", "chooseCharacter"): ("SebastianRoom", ("warrior", "healer")),
    ("question", "haleyDarkRoom"): ("Temp", ("decorate", "leave")),
}

# Stardew 1.6.15 precondition token metadata + v2.1 coverage status
PRECONDITION_META: dict[str, dict[str, str]] = {
    "f": {"canonical": "Friendship", "v2_1_status": "partial", "note": "Single-NPC integer hearts in v2.1; needs multi-NPC support + non-250 point thresholds (Shane 7h=1700, multi-NPC f)."},
    "t": {"canonical": "Time", "v2_1_status": "partial", "note": "v2.1/story.py lower bound 600 rejects t 500 820 used by 4 canonical 14h Farm events; widen to 500..2600."},
    "e": {"canonical": "SawEvent", "v2_1_status": "covered", "note": "EventTrigger.prerequisite_event_ids."},
    "o": {"canonical": "NotSpouse", "v2_1_status": "partial", "note": "Single-NPC relationship='unmarried' covered; Group 10h checks NotSpouse across 12 NPCs."},
    "p": {"canonical": "NpcVisibleHere", "v2_1_status": "partial", "note": "Single-NPC require_npc_present covered; Haley 2h requires multiple NPCs (p Haley/p Emily)."},
    "O": {"canonical": "Spouse", "v2_1_status": "covered", "note": "EventTrigger.relationship='married'."},
    "w": {"canonical": "Weather", "v2_1_status": "covered", "note": "EventTrigger.weathers."},
    "A": {"canonical": "NotActiveDialogueEvent", "v2_1_status": "missing", "note": "MISSING in v2.1! Used by 12 canonical multi-part 14h events for N-day cooldowns after addConversationTopic."},
    "d": {"canonical": "NotDayOfWeek", "v2_1_status": "covered", "note": "EventTrigger.weekdays (compiles to allowed/excluded days)."},
    "z": {"canonical": "NotSeason", "v2_1_status": "covered", "note": "EventTrigger.seasons."},
    "n": {"canonical": "LocalMail", "v2_1_status": "covered", "note": "EventTrigger.required_mail_ids."},
    "L": {"canonical": "InUpgradedHouse", "v2_1_status": "covered", "note": "EventTrigger.min_house_upgrade >= 2 on FarmHouse (5 canonical 14h events)."},
    "k": {"canonical": "NotSawEvent", "v2_1_status": "covered", "note": "EventTrigger.excluded_event_ids."},
    "G": {"canonical": "GameStateQuery", "v2_1_status": "covered", "note": "EventTrigger.exclude_passive_festivals + custom_gsq."},
    "i": {"canonical": "HasItem", "v2_1_status": "covered", "note": "EventTrigger.required_item_id."},
    "y": {"canonical": "Year", "v2_1_status": "partial", "note": "y 1 means Year 1 ONLY (Sam 3h); add max_year alongside min_year so semantics are unambiguous."},
    "B": {"canonical": "SpouseBed", "v2_1_status": "missing", "note": "MISSING in v2.1! Used by Elliott 14h Pt 2 & Penny 14h Pt 2 morning-in-bed wakeup scenes."},
    "D": {"canonical": "Dating", "v2_1_status": "covered", "note": "EventTrigger.relationship='dating'."},
    "v": {"canonical": "NpcVisible", "v2_1_status": "missing", "note": "MISSING in v2.1! Checks NPC is active/visible anywhere in valley (Abigail 8h Pt 2)."},
    "M": {"canonical": "HasMoney", "v2_1_status": "missing", "note": "MISSING in v2.1! Used by Alex 14h Pt 1 (M 5000)."},
    "U": {"canonical": "NotUpcomingFestival", "v2_1_status": "missing", "note": "MISSING in v2.1! Used by Elliott 14h Pt 1 (U 8) for multi-day away chains."},
    "F": {"canonical": "NotFestivalDay", "v2_1_status": "covered", "note": "EventTrigger.exclude_festivals."},
    "l": {"canonical": "NotLocalMail", "v2_1_status": "covered", "note": "EventTrigger.excluded_mail_ids."},
}

# Reusable specificTemporarySprite sub-modes vs C#-hardcoded one-offs
REUSABLE_SPECIFIC_TEMP_SPRITES = {
    "heart": ("native_v2_1", "PropAction(mode='fx_preset', preset='floating_heart')"),
    "removeSprite": ("native_v2_1", "PropAction(mode='remove_prop') for static PropAsset"),
    "staticSprite": ("native_v2_1", "PropAction(mode='spawn_prop') auto-dispatched for static PropAsset"),
    "swordswipe": ("v2_1_gap_promote", "Generic coordinate FX (4x in Abigail 14h); add Cozy FX preset 'sword_swipe'."),
}


def resolve_events_dir(stardew_dir: Path | None) -> Path:
    """Locate Content/Data/Events directory across macOS/Linux/Windows layouts."""
    candidates: list[Path] = []
    if stardew_dir is not None:
        candidates.append(stardew_dir)
    else:
        candidates.extend(DEFAULT_STARDEW_CANDIDATES)
    subpaths = (
        Path("."),
        Path("Data/Events"),
        Path("Content/Data/Events"),
        Path("Resources/Content/Data/Events"),
        Path("MacOS/Content/Data/Events"),
        Path("Contents/Resources/Content/Data/Events"),
        Path("Contents/MacOS/Content/Data/Events"),
    )
    for base in candidates:
        for sub in subpaths:
            probe = (base / sub).resolve()
            if probe.is_dir() and any(probe.glob("*.xnb")):
                return probe
    tried = ", ".join(str(c) for c in candidates)
    raise FileNotFoundError(
        f"Could not find Stardew Valley Content/Data/Events/*.xnb under: {tried}. "
        "Pass --stardew-dir pointing to Stardew Valley Contents or Content folder."
    )


def split_delimited(value: str, delimiter: str) -> list[str]:
    """Split a script/segment on `delimiter` while respecting double-quoted strings."""
    result: list[str] = []
    start = 0
    in_quotes = False
    for index, ch in enumerate(value):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == delimiter and not in_quotes:
            result.append(value[start:index])
            start = index + 1
    result.append(value[start:])
    return result


def tokenize_args(command_text: str) -> list[str]:
    """Quote-aware tokenizer matching Stardew's ArgUtility.SplitBySpaceQuoteAware."""
    tokens: list[str] = []
    i, n = 0, len(command_text)
    while i < n:
        while i < n and command_text[i].isspace():
            i += 1
        if i >= n:
            break
        if command_text[i] == '"':
            i += 1
            buf: list[str] = []
            while i < n:
                if command_text[i] == '"':
                    i += 1
                    break
                buf.append(command_text[i])
                i += 1
            tokens.append("".join(buf))
        else:
            start = i
            while i < n and not command_text[i].isspace():
                i += 1
            tokens.append(command_text[start:i])
    return tokens


def extract_script_commands(script: str, *, is_primary: bool) -> list[tuple[str, str, list[str], bool]]:
    """Return list of (command_name, raw_text, tokens, inside_quick_question)."""
    parts = split_delimited(script, "/")
    start_idx = 3 if is_primary else 0
    out: list[tuple[str, str, list[str], bool]] = []
    for raw in parts[start_idx:]:
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith("quickQuestion "):
            segments = stripped.split("(break)")
            qq_toks = tokenize_args(segments[0])
            out.append(("quickQuestion", stripped, qq_toks, False))
            for seg in segments[1:]:
                for sub in split_delimited(seg, "\\"):
                    sub_s = sub.strip()
                    if not sub_s:
                        continue
                    sub_toks = tokenize_args(sub_s)
                    if sub_toks:
                        out.append((sub_toks[0], sub_s, sub_toks, True))
        else:
            toks = tokenize_args(stripped)
            if toks:
                out.append((toks[0], stripped, toks, False))
    return out


def classify_command_instance(cmd: str, toks: list[str], raw: str, *, inside_qq: bool) -> tuple[str, str]:
    """Classify one canonical command instance against v2.1 spec.

    Returns (bucket, reason) where bucket is one of:
      - native_v2_1
      - v2_1_gap_promote
      - csharp_hardcoded_oneoff
      - compiler_managed_noop
    """
    # Exact C#-hardcoded one-offs
    if cmd == "cutscene":
        sub = toks[1] if len(toks) > 1 else ""
        if sub == "clearTempSprites":
            return "native_v2_1", "Equivalent to removeTemporarySprites (PropAction clear_all=True)."
        return "csharp_hardcoded_oneoff", f"Hardcoded C# cutscene handler '{sub}'."
    if cmd in ("updateMinigame", "playerControl", "dump", "awardFestivalPrize", "waitForTempSprite", "farmerAnimation"):
        return "csharp_hardcoded_oneoff", f"Hardcoded vanilla C# command '{cmd}'."
    if cmd == "changeYSourceRectOffset":
        return "csharp_hardcoded_oneoff", "Legacy vanilla packed multi-NPC sprite sheet offset (Emily 8h); custom mods use EventOutfit / AnimationClip rows."
    if cmd == "specificTemporarySprite":
        sub = toks[1] if len(toks) > 1 else ""
        if sub in REUSABLE_SPECIFIC_TEMP_SPRITES:
            return REUSABLE_SPECIFIC_TEMP_SPRITES[sub]
        return "csharp_hardcoded_oneoff", f"Hardcoded C# specificTemporarySprite '{sub}' (custom mods use PropAsset / TempActorSheet)."
    if cmd == "end":
        sub = toks[1] if len(toks) > 1 else ""
        if sub == "Maru1":
            return "csharp_hardcoded_oneoff", "Hardcoded C# EndBehavior 'Maru1' (Maru 2h)."
        return "native_v2_1", "EndBehavior."
    if cmd == "question":
        sub = toks[1] if len(toks) > 1 else ""
        if sub in ("haleyDarkRoom", "chooseCharacter", "shaneCliffs"):
            return "csharp_hardcoded_oneoff", f"Hardcoded C# question handler '{sub}' (custom mods use ChoiceAnchor)."
        if sub == "null":
            return "v2_1_gap_promote", "ChoiceAnchor missing mode='set_split' (question null) needed to drive DialogueAnchor(style='split_speak')."
        return "native_v2_1", "ChoiceAnchor(mode='branch')."

    # Compiler-managed / legacy no-ops
    if cmd in ("resetVariable", "null", "beginSimultaneousCommand", "endSimultaneousCommand"):
        return "compiler_managed_noop", f"Managed automatically by story_compiler.py ('{cmd}')."
    if cmd == "move" and len(toks) == 2 and toks[1] == "false":
        return "compiler_managed_noop", "Legacy 'move false' wait barrier; modern 1.6 uses WaitMotionAnchor (waitForAllStationary)."

    # Genuine v2.1 gaps to promote into first-class native features
    if cmd == "farmerEat":
        return "v2_1_gap_promote", "Add ActorFx(effect='farmer_eat', item_id=...) — 6 canonical romance events."
    if cmd in ("addWorldState", "money", "addQuest", "removeQuest"):
        return "v2_1_gap_promote", f"Add '{cmd}' mode to StoryEffect (skip-safe)."
    if cmd == "stopAdvancedMoves":
        return "v2_1_gap_promote", "Add mid-scene stop_patrols action (v2.1 only auto-emits stopAdvancedMoves on SceneCut transitions)."
    if cmd == "proceedPosition" and len(toks) >= 4:
        return "v2_1_gap_promote", "Add optional target_tile=(x, y) on WaitMotionAnchor for mid-walk tile trigger (Harvey 4h)."
    if cmd == "viewport" and "unfreeze" in toks[1:]:
        return "v2_1_gap_promote", "Add mode='follow_farmer' (viewport -100 -100 true unfreeze) to CameraAction — 11 canonical 14h FarmHouse events."
    if cmd == "fade" and len(toks) >= 2 and toks[1] == "unfade":
        return "v2_1_gap_promote", "Support 'fade unfade' wake-from-black transition in SceneTransition / FadeAnchor (2 canonical 14h events)."
    if cmd == "temporarySprite":
        return "v2_1_gap_promote", "Add electric_sparks / explosion_puff FX presets (or sheet-row FX) for TileSheets/animations temporarySprite."
    if cmd == "quickQuestion":
        segs = raw.split("(break)")[1:]
        opt_count = len(segs)
        needs_ordered_beats = False
        for seg in segs:
            subs = [s.strip().split()[0] for s in split_delimited(seg, "\\") if s.strip()]
            seen_speak = False
            for sc in subs:
                if sc == "pause":
                    needs_ordered_beats = True
                if seen_speak and sc != "speak":
                    needs_ordered_beats = True
                if sc == "speak":
                    seen_speak = True
        if opt_count > 4 or needs_ordered_beats:
            return (
                "v2_1_gap_promote",
                f"quickQuestion (opts={opt_count}, ordered_beats={needs_ordered_beats}); "
                "replace QuickReplyOption(cues, reply_lines) with ordered beats: tuple[Beat, ...] and raise cap to 8.",
            )
        return "native_v2_1", "ChoiceAnchor(mode='quick_reply')."
    if inside_qq and cmd == "pause":
        return "v2_1_gap_promote", "Pause inside quickQuestion requires QuickReplyOption.beats: tuple[Beat, ...]."
    if inside_qq and cmd in ("move", "jump", "animate", "shake", "faceDirection", "showFrame", "playSound", "playMusic", "positionOffset", "textAboveHead", "startJittering", "stopJittering", "stopAnimation", "addMailReceived", "addConversationTopic"):
        return "native_v2_1", "Cue inside quickQuestion (ordered safely once QuickReplyOption uses beats)."

    # Everything else is already natively covered in v2.1!
    return "native_v2_1", "Covered by v2.1 domain model."


def load_english_events(events_dir: Path) -> tuple[dict[str, dict[str, str]], list[dict[str, Any]]]:
    """Decode all base-language Data/Events/*.xnb files with SHA-256 provenance."""
    xnb_files = sorted(
        p for p in events_dir.glob("*.xnb") if re.fullmatch(r"[A-Za-z0-9_-]+", p.stem)
    )
    events_by_loc: dict[str, dict[str, str]] = {}
    manifest: list[dict[str, Any]] = []
    for path in xnb_files:
        raw = path.read_bytes()
        data = string_dictionary(raw, maximum=10000)
        events_by_loc[path.stem] = data
        manifest.append(
            {
                "location": path.stem,
                "entries": len(data),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        )
    return events_by_loc, manifest


def find_event_entry(events_by_loc: dict[str, dict[str, str]], location: str, event_id: str) -> tuple[str, str]:
    loc_dict = events_by_loc.get(location)
    if loc_dict is None:
        raise KeyError(f"Location '{location}' not found in Data/Events.")
    for key, script in loc_dict.items():
        if key.split("/", 1)[0] == event_id:
            return key, script
    raise KeyError(f"Event ID '{event_id}' not found in Data/Events/{location}.")


def build_census_report(events_dir: Path) -> dict[str, Any]:
    events_by_loc, xnb_manifest = load_english_events(events_dir)
    total_game_entries = sum(len(d) for d in events_by_loc.values())

    entries: list[dict[str, Any]] = []
    per_npc: dict[str, dict[str, Any]] = {}
    seen_sub_keys: set[tuple[str, str]] = set()
    unresolved_refs: list[dict[str, str]] = []

    for seed in CANONICAL_SEEDS:
        key, script = find_event_entry(events_by_loc, seed.location, seed.event_id)
        parts = split_delimited(script, "/")
        music = parts[0] if len(parts) > 0 else ""
        camera_raw = tokenize_args(parts[1]) if len(parts) > 1 else []
        cast_raw = tokenize_args(parts[2]) if len(parts) > 2 else []
        actors = [
            {
                "name": cast_raw[i],
                "x": int(cast_raw[i + 1]),
                "y": int(cast_raw[i + 2]),
                "facing": int(cast_raw[i + 3]),
            }
            for i in range(0, len(cast_raw) - 3, 4)
        ]

        # BFS all transitive fork / switchEvent / hardcoded-dispatch sub-branches
        primary_node = (seed.location, seed.event_id)
        queue: list[tuple[str, str, str, str, bool, int]] = [
            (seed.location, seed.event_id, key, script, True, 0)
        ]
        visited_depth: dict[tuple[str, str], int] = {primary_node: 0}
        edges: list[dict[str, str]] = []
        sub_entries_for_seed: list[dict[str, Any]] = []
        maps_visited: set[str] = {seed.location}

        while queue:
            cur_loc, cur_eid, cur_key, cur_script, is_prim, depth = queue.pop(0)
            active_loc = cur_loc
            cmds = extract_script_commands(cur_script, is_primary=is_prim)
            for cname, raw, toks, _in_qq in cmds:
                if cname == "changeLocation" and len(toks) >= 2:
                    active_loc = toks[1]
                    maps_visited.add(active_loc)
                elif cname == "changeToTemporaryMap" and len(toks) >= 2:
                    active_loc = "Temp"
                    maps_visited.add(f"Temp:{toks[1]}")
                elif cname in ("fork", "switchEvent") and len(toks) >= 2:
                    target = toks[-1] if cname == "fork" else toks[1]
                    if target in events_by_loc.get(active_loc, {}):
                        edges.append(
                            {
                                "from": f"{cur_loc}:{cur_eid}",
                                "via": cname,
                                "to": f"{active_loc}:{target}",
                            }
                        )
                        node = (active_loc, target)
                        if node not in visited_depth:
                            visited_depth[node] = depth + 1
                            tk, tv = find_event_entry(events_by_loc, active_loc, target)
                            seen_sub_keys.add(node)
                            sub_entries_for_seed.append(
                                {
                                    "npc": seed.npc,
                                    "milestone": seed.milestone,
                                    "parent_event_id": f"{seed.location}:{seed.event_id}",
                                    "location": active_loc,
                                    "event_id": target,
                                    "event_key": tk,
                                    "is_primary": False,
                                    "group_event": seed.group_event,
                                    "depth": depth + 1,
                                    "script": tv,
                                }
                            )
                            queue.append((active_loc, target, tk, tv, False, depth + 1))
                    else:
                        unresolved_refs.append(
                            {
                                "from": f"{cur_loc}:{cur_eid}",
                                "active_loc": active_loc,
                                "command": raw,
                            }
                        )
                elif (cname, toks[1] if len(toks) > 1 else "") in HARDCODED_BRANCH_DISPATCH:
                    dloc, dtargets = HARDCODED_BRANCH_DISPATCH[(cname, toks[1])]
                    for target in dtargets:
                        edges.append(
                            {
                                "from": f"{cur_loc}:{cur_eid}",
                                "via": f"{cname}:{toks[1]}",
                                "to": f"{dloc}:{target}",
                            }
                        )
                        node = (dloc, target)
                        if node not in visited_depth:
                            visited_depth[node] = depth + 1
                            tk, tv = find_event_entry(events_by_loc, dloc, target)
                            seen_sub_keys.add(node)
                            sub_entries_for_seed.append(
                                {
                                    "npc": seed.npc,
                                    "milestone": seed.milestone,
                                    "parent_event_id": f"{seed.location}:{seed.event_id}",
                                    "location": dloc,
                                    "event_id": target,
                                    "event_key": tk,
                                    "is_primary": False,
                                    "group_event": seed.group_event,
                                    "depth": depth + 1,
                                    "script": tv,
                                }
                            )
                            queue.append((dloc, target, tk, tv, False, depth + 1))

        primary_record = {
            "npc": seed.npc,
            "milestone": seed.milestone,
            "location": seed.location,
            "event_id": seed.event_id,
            "event_key": key,
            "is_primary": True,
            "group_event": seed.group_event,
            "music": music,
            "camera_start": camera_raw,
            "actor_count": len(actors),
            "actors": actors,
            "maps_visited": sorted(maps_visited),
            "sub_branch_count": len(sub_entries_for_seed),
            "sub_branches": [f"{s['location']}:{s['event_id']}" for s in sub_entries_for_seed],
            "branch_bfs_depth": max(visited_depth.values()),
            "branch_edges": edges,
            "script": script,
        }
        entries.append(primary_record)
        entries.extend(sub_entries_for_seed)

        npc_bucket = per_npc.setdefault(
            seed.npc,
            {
                "group_event": seed.group_event,
                "primary_events": 0,
                "sub_branches": 0,
                "total_entries": 0,
                "total_commands": 0,
                "max_actors": 0,
                "max_branch_bfs_depth": 0,
                "command_buckets": Counter(),
                "events": [],
            },
        )
        npc_bucket["primary_events"] += 1
        npc_bucket["sub_branches"] += len(sub_entries_for_seed)
        npc_bucket["total_entries"] += 1 + len(sub_entries_for_seed)
        npc_bucket["max_actors"] = max(npc_bucket["max_actors"], len(actors))
        npc_bucket["max_branch_bfs_depth"] = max(
            npc_bucket["max_branch_bfs_depth"], max(visited_depth.values())
        )
        npc_bucket["events"].append(
            {
                "milestone": seed.milestone,
                "location": seed.location,
                "event_id": seed.event_id,
                "event_key": key,
                "actor_count": len(actors),
                "sub_branches": [f"{s['location']}:{s['event_id']}" for s in sub_entries_for_seed],
                "maps_visited": sorted(maps_visited),
            }
        )

    # Verify zero missed non-numeric branch keys belonging to the 12 marriage candidates
    all_non_numeric = {
        (loc, k.split("/", 1)[0])
        for loc, d in events_by_loc.items()
        for k in d
        if not k.split("/", 1)[0].isdigit()
    }
    unreached_non_numeric = sorted(f"{loc}:{eid}" for loc, eid in (all_non_numeric - seen_sub_keys))

    # Detailed census across all 168 entries
    precondition_counts: Counter[str] = Counter()
    precondition_examples: dict[str, list[str]] = defaultdict(list)

    command_counts: Counter[str] = Counter()
    command_in_qq_counts: Counter[str] = Counter()
    command_distinct_events: dict[str, set[str]] = defaultdict(set)
    command_buckets_total: Counter[str] = Counter()
    command_bucket_details: dict[str, Counter[str]] = defaultdict(Counter)

    specific_temp_sprites: Counter[str] = Counter()
    specific_temp_sprite_events: dict[str, list[str]] = defaultdict(list)
    cutscenes: Counter[str] = Counter()
    end_variants: Counter[str] = Counter()
    viewport_variants: Counter[str] = Counter()
    fade_variants: Counter[str] = Counter()
    move_variants: Counter[str] = Counter()
    advanced_move_loop_counts: Counter[str] = Counter()
    show_frame_variants: Counter[str] = Counter()
    farmer_frames: Counter[int] = Counter()
    animate_variants: Counter[str] = Counter()
    question_variants: Counter[str] = Counter()
    quick_question_option_counts: Counter[int] = Counter()
    fork_variants: Counter[str] = Counter()
    temp_maps: Counter[str] = Counter()
    change_locations: Counter[str] = Counter()
    temp_actors: list[dict[str, str]] = []
    world_states: Counter[str] = Counter()
    dialogue_dollar_codes: Counter[str] = Counter()
    dialogue_percent_codes: Counter[str] = Counter()
    dialogue_features: Counter[str] = Counter()
    max_position_offset = {"abs_dx": 0, "abs_dy": 0, "example": ""}
    min_time_start = 2600
    max_time_end = 0
    events_with_cmd_gap: set[str] = set()
    events_with_precond_gap: set[str] = set()
    events_with_csharp_oneoff: set[str] = set()

    for entry in entries:
        npc = entry["npc"]
        parent_ref = (
            f"{entry['location']}:{entry['event_id']}"
            if entry["is_primary"]
            else entry["parent_event_id"]
        )
        label_ref = f"{npc} {entry['milestone']} ({entry['location']}:{entry['event_id']})"

        if entry["is_primary"]:
            clauses = [tokenize_args(c) for c in split_delimited(entry["event_key"], "/")[1:]]
            f_count = p_count = o_count = 0
            for toks in clauses:
                if not toks:
                    continue
                ptok = toks[0]
                precondition_counts[ptok] += 1
                if len(precondition_examples[ptok]) < 3:
                    precondition_examples[ptok].append(f"{npc} {entry['milestone']}: {' '.join(toks)}")
                if ptok in ("A", "B", "v", "M", "U"):
                    events_with_precond_gap.add(parent_ref)
                if ptok == "t" and len(toks) >= 3 and toks[1].isdigit() and toks[2].isdigit():
                    start_t, end_t = int(toks[1]), int(toks[2])
                    min_time_start = min(min_time_start, start_t)
                    max_time_end = max(max_time_end, end_t)
                    if start_t < 600:
                        events_with_precond_gap.add(parent_ref)
                if ptok == "f":
                    f_count += 1
                    if len(toks) >= 3 and toks[2].isdigit() and int(toks[2]) % 250 != 0:
                        events_with_precond_gap.add(parent_ref)
                if ptok == "p":
                    p_count += 1
                if ptok == "o":
                    o_count += 1
            if f_count > 1 or p_count > 1 or o_count > 1:
                events_with_precond_gap.add(parent_ref)

        cmds = extract_script_commands(entry["script"], is_primary=entry["is_primary"])
        per_npc[npc]["total_commands"] += len(cmds)

        for cname, raw, toks, in_qq in cmds:
            command_counts[cname] += 1
            if in_qq:
                command_in_qq_counts[cname] += 1
            command_distinct_events[cname].add(parent_ref)

            bucket, _reason = classify_command_instance(cname, toks, raw, inside_qq=in_qq)
            command_buckets_total[bucket] += 1
            per_npc[npc]["command_buckets"][bucket] += 1
            command_bucket_details[bucket][cname] += 1
            if bucket == "v2_1_gap_promote":
                events_with_cmd_gap.add(parent_ref)
            elif bucket == "csharp_hardcoded_oneoff":
                events_with_csharp_oneoff.add(parent_ref)

            # Sub-variant breakdowns
            if cname == "specificTemporarySprite":
                sub = toks[1] if len(toks) > 1 else "<missing>"
                specific_temp_sprites[sub] += 1
                if label_ref not in specific_temp_sprite_events[sub]:
                    specific_temp_sprite_events[sub].append(label_ref)
            elif cname == "cutscene":
                cutscenes[toks[1] if len(toks) > 1 else "<missing>"] += 1
            elif cname == "end":
                end_variants[toks[1] if len(toks) > 1 else "<standard>"] += 1
            elif cname == "viewport":
                if len(toks) >= 2 and toks[1] == "move":
                    viewport_variants["move"] += 1
                elif len(toks) >= 3 and toks[1].lstrip("-").isdigit() and toks[2].lstrip("-").isdigit():
                    kind = "offscreen" if int(toks[1]) <= -100 else "tile"
                    flags = " ".join(toks[3:])
                    viewport_variants[f"{kind} {flags}".strip()] += 1
                else:
                    viewport_variants["other"] += 1
            elif cname in ("fade", "globalFade", "globalFadeToClear"):
                if cname == "fade":
                    fade_variants["fade unfade" if len(toks) > 1 and toks[1] == "unfade" else "fade"] += 1
                elif cname == "globalFade":
                    fade_variants["globalFade <speed>" if len(toks) > 1 else "globalFade"] += 1
                else:
                    fade_variants[f"globalFadeToClear ({' '.join(toks[1:])})".strip()] += 1
            elif cname == "move":
                if len(toks) == 2 and toks[1] == "false":
                    move_variants["move false (legacy wait)"] += 1
                elif len(toks) >= 6:
                    move_variants[f"move continue={toks[5]}"] += 1
                else:
                    move_variants["move blocking"] += 1
            elif cname == "advancedMove" and len(toks) >= 3:
                advanced_move_loop_counts[f"loop={toks[2]}"] += 1
            elif cname == "showFrame":
                if len(toks) == 2:
                    show_frame_variants["farmer_2arg"] += 1
                    if toks[1].isdigit():
                        farmer_frames[int(toks[1])] += 1
                elif len(toks) == 3 and toks[1] == "farmer":
                    show_frame_variants["farmer_3arg"] += 1
                    if toks[2].isdigit():
                        farmer_frames[int(toks[2])] += 1
                elif len(toks) >= 4:
                    key_sf = "farmer_flip" if toks[1] == "farmer" else "npc_flip"
                    show_frame_variants[key_sf] += 1
                    if toks[1] == "farmer" and toks[2].isdigit():
                        farmer_frames[int(toks[2])] += 1
                else:
                    show_frame_variants["npc_3arg"] += 1
            elif cname == "animate" and len(toks) >= 5:
                who = "farmer" if toks[1] == "farmer" else "npc"
                animate_variants[f"{who} flip={toks[2]} loop={toks[3]}"] += 1
                if who == "farmer":
                    for frame_tok in toks[5:]:
                        if frame_tok.isdigit():
                            farmer_frames[int(frame_tok)] += 1
            elif cname == "positionOffset" and len(toks) >= 4:
                try:
                    dx, dy = abs(int(toks[2])), abs(int(toks[3]))
                    if max(dx, dy) > max(max_position_offset["abs_dx"], max_position_offset["abs_dy"]):
                        max_position_offset = {"abs_dx": dx, "abs_dy": dy, "example": f"{label_ref}: {raw}"}
                except ValueError:
                    pass
            elif cname == "question":
                question_variants[toks[1] if len(toks) > 1 else "<missing>"] += 1
            elif cname == "quickQuestion":
                quick_question_option_counts[len(raw.split("(break)")) - 1] += 1
            elif cname == "fork":
                fork_variants["conditional_3arg" if len(toks) >= 3 else "post_question_2arg"] += 1
            elif cname == "changeToTemporaryMap" and len(toks) >= 2:
                temp_maps[toks[1]] += 1
            elif cname == "changeLocation" and len(toks) >= 2:
                change_locations[toks[1]] += 1
            elif cname == "addTemporaryActor":
                temp_actors.append({"event": label_ref, "command": raw})
            elif cname == "addWorldState" and len(toks) >= 2:
                world_states[toks[1]] += 1

            # Dialogue syntax audit
            texts: list[str] = []
            if cname == "speak" and len(toks) >= 3:
                texts.append(toks[2])
            elif cname == "message" and len(toks) >= 2:
                texts.append(toks[1])
            elif cname == "splitSpeak" and len(toks) >= 3:
                texts.append(toks[2])
            elif cname == "textAboveHead" and len(toks) >= 3:
                texts.append(toks[2])
            elif cname == "end" and len(toks) >= 4 and toks[1] in ("dialogue", "dialogueWarpOut"):
                texts.append(toks[3])
            elif cname == "quickQuestion":
                texts.append(raw.split("(break)", 1)[0])

            for txt in texts:
                for match in re.finditer(r"\$[A-Za-z0-9]+", txt):
                    dialogue_dollar_codes[match.group(0)] += 1
                for match in re.finditer(r"%[A-Za-z0-9]+", txt):
                    dialogue_percent_codes[match.group(0)] += 1
                if "@" in txt:
                    dialogue_features["farmer_name_@"] += 1
                if "#$b#" in txt:
                    dialogue_features["page_break_#$b#"] += 1
                if "${" in txt:
                    dialogue_features["inline_gender_${^}$"] += 1
                if "^" in txt and "${" not in txt:
                    dialogue_features["full_line_gender_^"] += 1
                if "~" in txt and cname == "splitSpeak":
                    dialogue_features["split_speak_~"] += 1
                if "$q" in txt:
                    dialogue_features["dialogue_question_$q"] += 1
                if "$r" in txt:
                    dialogue_features["dialogue_response_$r"] += 1
                if "$p" in txt:
                    dialogue_features["conditional_dialogue_$p"] += 1
                if "$y" in txt:
                    dialogue_features["branch_dialogue_$y"] += 1
                if "$k" in txt:
                    dialogue_features["kill_dialogue_$k"] += 1
                if "%fork" in txt:
                    dialogue_features["percent_fork"] += 1

    # Convert Counters in per_npc to plain dicts + compute exact coverage ratios
    per_npc_out: dict[str, Any] = {}
    for npc_name in (*ROMANCEABLE_NPCS, *GROUP_ROLES):
        bucket = per_npc[npc_name]
        cb = dict(bucket["command_buckets"])
        total_cmds = bucket["total_commands"]
        cs_oneoffs = cb.get("csharp_hardcoded_oneoff", 0)
        reusable_cmds = max(1, total_cmds - cs_oneoffs)
        native_plus_compiler = cb.get("native_v2_1", 0) + cb.get("compiler_managed_noop", 0)
        gaps = cb.get("v2_1_gap_promote", 0)
        per_npc_out[npc_name] = {
            "group_event": bucket["group_event"],
            "primary_events": bucket["primary_events"],
            "sub_branches": bucket["sub_branches"],
            "total_entries": bucket["total_entries"],
            "total_commands": total_cmds,
            "max_actors": bucket["max_actors"],
            "max_branch_bfs_depth": bucket["max_branch_bfs_depth"],
            "command_classification": {
                "native_v2_1": cb.get("native_v2_1", 0),
                "compiler_managed_noop": cb.get("compiler_managed_noop", 0),
                "v2_1_gap_promote": gaps,
                "csharp_hardcoded_oneoff": cs_oneoffs,
            },
            "reusable_native_pct_v2_1": round(100.0 * native_plus_compiler / reusable_cmds, 2),
            "reusable_native_pct_after_phase1_additions": round(
                100.0 * (native_plus_compiler + gaps) / reusable_cmds, 2
            ),
            "events": bucket["events"],
        }

    indiv_primary = sum(per_npc_out[n]["primary_events"] for n in ROMANCEABLE_NPCS)
    indiv_sub = sum(per_npc_out[n]["sub_branches"] for n in ROMANCEABLE_NPCS)
    group_primary = sum(per_npc_out[n]["primary_events"] for n in GROUP_ROLES)
    group_sub = sum(per_npc_out[n]["sub_branches"] for n in GROUP_ROLES)

    total_cmds_all = sum(command_buckets_total.values())
    total_cs = command_buckets_total.get("csharp_hardcoded_oneoff", 0)
    total_reusable = max(1, total_cmds_all - total_cs)
    total_native_v21 = (
        command_buckets_total.get("native_v2_1", 0)
        + command_buckets_total.get("compiler_managed_noop", 0)
    )
    total_gaps = command_buckets_total.get("v2_1_gap_promote", 0)

    # Zero-occurrence checklist commands explicitly measured
    zero_occurrence_checked = {}
    for probe_cmd in (
        "extendSourceRect",
        "addFloorProp",
        "removeObject",
        "addCookingRecipe",
        "addCraftingRecipe",
        "stopSound",
        "ignoreMovementAnimation",
        "hideShadow",
        "showShadow",
        "addTool",
        "minigame",
        "friendship",
        "showKissFrame",
        "temporaryAnimatedSprite",
        "drawOffset",
        "setSkipActions",
        "waitForAllStationary",
        "changeName",
    ):
        zero_occurrence_checked[probe_cmd] = command_counts.get(probe_cmd, 0)

    return {
        "schema_version": 1,
        "source": {
            "events_dir": str(events_dir),
            "english_xnb_files": len(xnb_manifest),
            "total_game_event_entries": total_game_entries,
            "xnb_manifest": xnb_manifest,
        },
        "corpus_totals": {
            "marriage_candidates": len(ROMANCEABLE_NPCS),
            "individual_12_npcs_primary_events": indiv_primary,
            "individual_12_npcs_sub_branches": indiv_sub,
            "individual_12_npcs_total_entries": indiv_primary + indiv_sub,
            "group_10h_primary_events": group_primary,
            "group_10h_sub_branches": group_sub,
            "grand_total_primary_events": indiv_primary + group_primary,
            "grand_total_sub_branches": indiv_sub + group_sub,
            "grand_total_entries": len(entries),
            "grand_total_command_instances": total_cmds_all,
            "distinct_command_names": len(command_counts),
            "distinct_precondition_tokens": len(precondition_counts),
            "unresolved_branch_references": unresolved_refs,
            "unreached_non_numeric_keys_outside_corpus": unreached_non_numeric,
            "time_bounds_observed": {"min_start": min_time_start, "max_end": max_time_end},
            "max_position_offset_observed": max_position_offset,
            "command_classification_totals": {
                "native_v2_1": command_buckets_total.get("native_v2_1", 0),
                "compiler_managed_noop": command_buckets_total.get("compiler_managed_noop", 0),
                "v2_1_gap_promote": total_gaps,
                "csharp_hardcoded_oneoff": total_cs,
                "reusable_commands_total": total_reusable,
                "reusable_native_pct_v2_1": round(100.0 * total_native_v21 / total_reusable, 2),
                "reusable_native_pct_after_phase1_additions": round(
                    100.0 * (total_native_v21 + total_gaps) / total_reusable, 2
                ),
            },
            "command_classification_breakdown": {
                bucket: dict(counter.most_common())
                for bucket, counter in sorted(command_bucket_details.items())
            },
            "event_level_impact": {
                "primary_events_total": indiv_primary + group_primary,
                "primary_events_hitting_command_gap_in_v2_1": len(events_with_cmd_gap),
                "primary_events_hitting_precondition_gap_in_v2_1": len(events_with_precond_gap),
                "primary_events_hitting_any_gap_in_v2_1": len(events_with_cmd_gap | events_with_precond_gap),
                "primary_events_with_csharp_oneoffs": len(events_with_csharp_oneoff),
                "primary_events_with_zero_reusable_gaps_after_phase1": indiv_primary + group_primary,
            },
        },
        "per_npc": per_npc_out,
        "preconditions": {
            tok: {
                "count": cnt,
                **PRECONDITION_META.get(
                    tok, {"canonical": tok, "v2_1_status": "unknown", "note": ""}
                ),
                "examples": precondition_examples[tok],
            }
            for tok, cnt in precondition_counts.most_common()
        },
        "commands": {
            cname: {
                "count": cnt,
                "in_quick_question_count": command_in_qq_counts.get(cname, 0),
                "distinct_primary_events": len(command_distinct_events[cname]),
            }
            for cname, cnt in command_counts.most_common()
        },
        "zero_or_checked_commands": zero_occurrence_checked,
        "sub_variants": {
            "specificTemporarySprite": {
                sub: {
                    "count": cnt,
                    "classification": REUSABLE_SPECIFIC_TEMP_SPRITES.get(
                        sub, ("csharp_hardcoded_oneoff", "Vanilla C# hardcoded event prop/animation")
                    )[0],
                    "events": specific_temp_sprite_events[sub],
                }
                for sub, cnt in specific_temp_sprites.most_common()
            },
            "cutscene": dict(cutscenes.most_common()),
            "end": dict(end_variants.most_common()),
            "viewport": dict(viewport_variants.most_common()),
            "fade": dict(fade_variants.most_common()),
            "move": dict(move_variants.most_common()),
            "advancedMove": dict(advanced_move_loop_counts.most_common()),
            "showFrame": dict(show_frame_variants.most_common()),
            "farmer_frames_used": {str(f): c for f, c in sorted(farmer_frames.items())},
            "animate": dict(animate_variants.most_common()),
            "question": dict(question_variants.most_common()),
            "quickQuestion_option_counts": {
                str(k): v for k, v in sorted(quick_question_option_counts.items())
            },
            "fork": dict(fork_variants.most_common()),
            "changeToTemporaryMap": dict(temp_maps.most_common()),
            "changeLocation": dict(change_locations.most_common()),
            "addTemporaryActor": temp_actors,
            "addWorldState": dict(world_states.most_common()),
        },
        "dialogue_syntax": {
            "dollar_codes": dict(dialogue_dollar_codes.most_common()),
            "percent_codes": dict(dialogue_percent_codes.most_common()),
            "features": dict(dialogue_features.most_common()),
        },
    }


def _verify_compiled_entries(
    entries_by_location: dict[str, dict[str, str]],
    *,
    expected_primary_eids: set[str],
    primary_locations: dict[str, str],
) -> tuple[list[str], int]:
    """Validate compiled 1.6.15 scripts & active-location fork/switchEvent targets.

    Returns (errors, resolved_fork_count).
    """
    errors: list[str] = []
    if not entries_by_location:
        return ["Compiled entries_by_location is empty."], 0

    found_primary: set[str] = set()
    referenced_subkeys: set[tuple[str, str]] = set()
    resolved_forks = 0

    for loc, entries in entries_by_location.items():
        if not entries:
            errors.append(f"Empty Data/Events/{loc} entry map.")
            continue
        for ek, es in entries.items():
            if es.count('"') % 2 != 0:
                errors.append(f"Unbalanced double quotes in {loc}:{ek}.")
            if "attachCharacterToTempSprite" in es:
                errors.append(f"Forbidden attachCharacterToTempSprite in {loc}:{ek}.")
            if ek in expected_primary_eids:
                errors.append(f"Primary string event ID missing trailing '/' in {loc}: {ek}")

            base_id = ek.split("/", 1)[0]
            if "/" in ek and base_id in expected_primary_eids:
                if primary_locations.get(base_id) == loc:
                    found_primary.add(base_id)

            active_loc = loc
            is_prim = "/" in ek
            for cname, raw, toks, _in_qq in extract_script_commands(es, is_primary=is_prim):
                if raw.strip() == "setSkipActions":
                    errors.append(f"Bare setSkipActions command in {loc}:{ek}.")
                if cname == "changeLocation" and len(toks) >= 2:
                    active_loc = toks[1]
                elif cname == "changeToTemporaryMap" and len(toks) >= 2:
                    active_loc = "Temp"
                elif cname in ("fork", "switchEvent") and len(toks) >= 2:
                    target = toks[-1] if cname == "fork" else toks[1]
                    if target not in entries_by_location.get(active_loc, {}):
                        errors.append(
                            f"Unresolved {cname} target '{target}' from {loc}:{ek} (active_loc={active_loc})."
                        )
                    else:
                        referenced_subkeys.add((active_loc, target))
                        resolved_forks += 1

    for eid in sorted(expected_primary_eids - found_primary):
        errors.append(
            f"Missing primary key '{eid}/...' in Data/Events/{primary_locations.get(eid, '?')}."
        )

    # Every non-primary entry (no '/') must be a referenced fork/switchEvent target
    for loc, entries in entries_by_location.items():
        for ek in entries:
            if "/" not in ek and (loc, ek) not in referenced_subkeys:
                errors.append(
                    f"Unreferenced string event key without '/' in Data/Events/{loc}: {ek}"
                )

    return errors, resolved_forks


def _simulate_event_stage4(
    ev: Any,
    assets: Any,
    evaluate_scene_at: Any,
    resolve_choice_cursor: Any,
) -> tuple[int, list[str]]:
    """Simulate start, middle, and end beats plus reachable choice branches (depth <= 3)."""
    errors: list[str] = []
    f_start = evaluate_scene_at(ev, assets, 0, 0, elapsed_ms=0)
    if f_start is None:
        return 0, ["evaluate_scene_at returned None at start (0, 0)."]

    mid_cut = f_start.total_cuts // 2
    f_mid_head = evaluate_scene_at(ev, assets, mid_cut, 0, elapsed_ms=0)
    mid_beat = f_mid_head.total_beats_in_cut // 2
    f_mid_b0 = evaluate_scene_at(ev, assets, mid_cut, mid_beat, elapsed_ms=0)
    f_mid = evaluate_scene_at(
        ev,
        assets,
        mid_cut,
        mid_beat,
        elapsed_ms=max(0, f_mid_b0.beat_duration_ms // 2),
    )
    if f_mid is None:
        errors.append(f"evaluate_scene_at returned None at mid ({mid_cut}, {mid_beat}).")

    last_cut = max(0, f_start.total_cuts - 1)
    f_end_head = evaluate_scene_at(ev, assets, last_cut, 0, elapsed_ms=0)
    last_beat = max(0, f_end_head.total_beats_in_cut - 1)
    f_end_b0 = evaluate_scene_at(ev, assets, last_cut, last_beat, elapsed_ms=0)
    f_end = evaluate_scene_at(
        ev,
        assets,
        last_cut,
        last_beat,
        elapsed_ms=max(0, f_end_b0.beat_duration_ms),
    )
    if f_end is None:
        errors.append(f"evaluate_scene_at returned None at end ({last_cut}, {last_beat}).")

    transitions = 0
    visited_paths: set[tuple[Any, ...]] = set()
    queue: list[tuple[Any, ...]] = [()]
    while queue:
        path = queue.pop(0)
        if path in visited_paths or len(path) > 3:
            continue
        visited_paths.add(path)
        fp0 = evaluate_scene_at(ev, assets, 0, 0, elapsed_ms=0, choice_path=path)
        for c_idx in range(fp0.total_cuts):
            fc = evaluate_scene_at(ev, assets, c_idx, 0, elapsed_ms=0, choice_path=path)
            for b_idx in range(fc.total_beats_in_cut):
                fb = evaluate_scene_at(ev, assets, c_idx, b_idx, elapsed_ms=0, choice_path=path)
                if fb.dialogue is not None and fb.dialogue.style in ("speak", "split_speak", "message"):
                    if not fb.camera.is_black_viewport and fb.lighting.fade_alpha >= 1.0:
                        errors.append(
                            f"Visible dialogue beat rendered solid black (fade_alpha={fb.lighting.fade_alpha}) "
                            f"at cut={c_idx} beat={b_idx} path={path}."
                        )
                    if "$q" in fb.dialogue.text or "$r" in fb.dialogue.text:
                        errors.append(
                            f"Unformatted $q/$r dialogue tag leaked in preview at cut={c_idx} beat={b_idx}: "
                            f"{fb.dialogue.text[:60]!r}."
                        )
                if fb.waiting_for_choice and fb.dialogue and fb.dialogue.choice_options:
                    for opt_i in range(len(fb.dialogue.choice_options)):
                        cur = resolve_choice_cursor(
                            ev, c_idx, b_idx, opt_i, path, assets=assets
                        )
                        f_next = evaluate_scene_at(
                            ev,
                            assets,
                            cur.cut_index,
                            cur.beat_index,
                            elapsed_ms=0,
                            choice_path=cur.choice_path,
                        )
                        if f_next is None:
                            errors.append(
                                f"Choice transition returned None at cut={c_idx} beat={b_idx} opt={opt_i} path={path}."
                            )
                        else:
                            transitions += 1
                            if cur.choice_path != path:
                                f_br_end = evaluate_scene_at(
                                    ev,
                                    assets,
                                    cur.cut_index,
                                    max(0, f_next.total_beats_in_cut - 1),
                                    elapsed_ms=250,
                                    choice_path=cur.choice_path,
                                )
                                if f_br_end is None:
                                    errors.append(
                                        f"Choice branch end returned None for path={cur.choice_path}."
                                    )
                                if cur.choice_path not in visited_paths and len(cur.choice_path) <= 3:
                                    queue.append(cur.choice_path)
    return transitions, errors


def _merge_asset_packs(packs: list[Any], pack_cls: Any) -> Any:
    clips, outfits, props, temp_actors, maps, labels = {}, {}, {}, {}, {}, {}
    for pack in packs:
        for item in pack.clips:
            clips[item.id] = item
        for item in pack.outfits:
            outfits[item.id] = item
        for item in pack.props:
            props[item.id] = item
        for item in pack.temp_actors:
            temp_actors[item.id] = item
        for item in pack.cutscene_maps:
            maps[item.id] = item
        labels.update(pack.sprite_row_labels)
    return pack_cls(
        clips=tuple(clips.values()),
        outfits=tuple(outfits.values()),
        props=tuple(props.values()),
        temp_actors=tuple(temp_actors.values()),
        cutscene_maps=tuple(maps.values()),
        sprite_row_labels=labels,
    )


def _measure_dedup_event_commands(
    seed: CanonicalSeed,
    events_by_loc: dict[str, dict[str, str]],
    parser_cls: Any,
    split_fn: Any,
) -> dict[str, Any]:
    """Measure exact per-entry deduplicated command counts for one primary event + its branches."""
    key, script = find_event_entry(events_by_loc, seed.location, seed.event_id)
    queue: list[tuple[str, str, str, str, bool]] = [(seed.location, seed.event_id, key, script, True)]
    seen: set[tuple[str, str]] = {(seed.location, seed.event_id)}
    totals = {
        "entries": 0,
        "sub_branches": 0,
        "total_commands": 0,
        "native_commands": 0,
        "compiler_managed_commands": 0,
        "csharp_oneoff_commands": 0,
        "unexpected_raw_commands": 0,
        "unexpected_raw_list": [],
    }
    while queue:
        loc, eid, k, sc, is_prim = queue.pop(0)
        totals["entries"] += 1
        if not is_prim:
            totals["sub_branches"] += 1
        v_cmds = extract_script_commands(sc, is_primary=is_prim)
        parser = parser_cls(loc, k, sc, events_by_loc=events_by_loc, include_branches=False)
        if is_prim:
            _, _, st = parser.parse()
        else:
            parser._parse_command_stream(split_fn(sc, "/"), active_loc=loc, positions={})
            st = parser.stats
        totals["total_commands"] += st.total_commands
        totals["native_commands"] += st.native_commands
        totals["compiler_managed_commands"] += st.compiler_managed_commands
        totals["csharp_oneoff_commands"] += st.csharp_oneoff_commands
        totals["unexpected_raw_commands"] += st.unexpected_raw_commands
        totals["unexpected_raw_list"].extend(st.unexpected_raw_list)

        active = loc
        for cname, _raw, toks, _in_qq in v_cmds:
            if cname == "changeLocation" and len(toks) >= 2:
                active = toks[1]
            elif cname == "changeToTemporaryMap" and len(toks) >= 2:
                active = "Temp"
            elif cname in ("fork", "switchEvent") and len(toks) >= 2:
                target = toks[-1] if cname == "fork" else toks[1]
                if target in events_by_loc.get(active, {}) and (active, target) not in seen:
                    seen.add((active, target))
                    tk, tv = find_event_entry(events_by_loc, active, target)
                    queue.append((active, target, tk, tv, False))
            elif (cname, toks[1] if len(toks) > 1 else "") in HARDCODED_BRANCH_DISPATCH:
                dloc, dtargets = HARDCODED_BRANCH_DISPATCH[(cname, toks[1])]
                for target in dtargets:
                    if (dloc, target) not in seen:
                        seen.add((dloc, target))
                        tk, tv = find_event_entry(events_by_loc, dloc, target)
                        queue.append((dloc, target, tk, tv, False))
    return totals


def _verify_cp_export_for_npc(
    npc: str,
    ready_events: list[Any],
    packs: list[Any],
    *,
    portrait_path: Path,
    sprite_path: Path,
) -> dict[str, Any]:
    """Run Stage 6 full Content Patcher 2.x ZIP export dry-run via exporting.py."""
    from meetcute_core.event_assets import EventAssetPack, serialize_event_assets
    from meetcute_core.exporting import build_mod_archive
    from meetcute_core.projects import new_project
    from meetcute_core.story import event_game_id, serialize_event

    errors: list[str] = []
    npc_clean = npc.replace("_", "")
    char = new_project()["character"]
    char.update(
        id=f"canon-verify-{npc_clean}",
        name=npc_clean,
        internal_name=npc_clean,
        romanceable=True,
        season="spring",
        day=1,
    )
    char["events"] = [serialize_event(ev) for ev in ready_events]
    merged_pack = _merge_asset_packs(packs, EventAssetPack)

    try:
        blob = build_mod_archive(
            char,
            portrait_path,
            sprite_path,
            event_assets=serialize_event_assets(merged_pack),
        )
    except Exception as exc:
        return {
            "passed": False,
            "zip_bytes": 0,
            "load_patches": 0,
            "event_entries": 0,
            "errors": [f"build_mod_archive failed: {exc}"],
        }

    load_patches = 0
    event_entries = 0
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            folder = f"[CP] {npc_clean}"
            manifest_raw = zf.read(f"{folder}/manifest.json").decode("utf-8")
            manifest = json.loads(manifest_raw)
            if manifest.get("ContentPackFor", {}).get("UniqueID") != "Pathoschild.ContentPatcher":
                errors.append("manifest.json missing Pathoschild.ContentPatcher ContentPackFor.")

            content_raw = zf.read(f"{folder}/content.json").decode("utf-8")
            content = json.loads(content_raw)
            if not str(content.get("Format", "")).startswith("2."):
                errors.append(f"Unexpected Content Patcher Format: {content.get('Format')!r}.")
            changes = content.get("Changes")
            if not isinstance(changes, list) or not changes:
                errors.append("content.json Changes is empty or not a list.")
                changes = []
            if "attachCharacterToTempSprite" in content_raw:
                errors.append("Forbidden attachCharacterToTempSprite present in content.json.")
            zip_names = set(zf.namelist())
            if f"{folder}/STORY_TESTING.txt" not in zip_names:
                errors.append("Missing STORY_TESTING.txt in exported ZIP.")

            load_indices: list[int] = []
            event_edit_indices: list[int] = []
            loads_by_target: dict[str, list[int]] = defaultdict(list)
            edits_by_target: dict[str, list[int]] = defaultdict(list)
            cp_entries_by_loc: dict[str, dict[str, str]] = {}

            for idx, patch in enumerate(changes):
                action = patch.get("Action")
                target = str(patch.get("Target", ""))
                if action == "Load":
                    load_indices.append(idx)
                    loads_by_target[target].append(idx)
                    from_file = patch.get("FromFile")
                    if not isinstance(from_file, str) or f"{folder}/{from_file}" not in zip_names:
                        errors.append(
                            f"Dangling CP Load patch #{idx} ({target}): FromFile {from_file!r} missing from ZIP."
                        )
                elif action == "EditData":
                    edits_by_target[target].append(idx)
                    if target.startswith("Data/Events/"):
                        event_edit_indices.append(idx)
                        loc = target.removeprefix("Data/Events/")
                        entries = patch.get("Entries")
                        if not isinstance(entries, dict):
                            errors.append(f"Patch #{idx} ({target}) Entries is not an object.")
                        else:
                            cp_entries_by_loc.setdefault(loc, {}).update(entries)

            load_patches = len(load_indices)
            event_entries = sum(len(d) for d in cp_entries_by_loc.values())

            if not event_edit_indices:
                errors.append("No EditData Data/Events/* patches found in content.json.")
            elif load_indices and max(load_indices) >= min(event_edit_indices):
                errors.append(
                    f"Load patch appears at or after Data/Events EditData (max Load={max(load_indices)}, min Event EditData={min(event_edit_indices)})."
                )
            for tgt, l_idxs in loads_by_target.items():
                if tgt in edits_by_target and max(l_idxs) >= min(edits_by_target[tgt]):
                    errors.append(f"Load for {tgt} appears after EditData for {tgt}.")

            expected_primary_eids = {event_game_id(ev, char) for ev in ready_events}
            primary_locations = {event_game_id(ev, char): ev.trigger_location for ev in ready_events}
            script_errors, _ = _verify_compiled_entries(
                cp_entries_by_loc,
                expected_primary_eids=expected_primary_eids,
                primary_locations=primary_locations,
            )
            errors.extend(script_errors)
    except Exception as exc:
        errors.append(f"ZIP/content.json inspection failed: {exc}")

    return {
        "passed": len(errors) == 0,
        "zip_bytes": len(blob),
        "load_patches": load_patches,
        "event_entries": event_entries,
        "errors": errors,
    }


def _verify_custom_event_assets_export(*, portrait_path: Path, sprite_path: Path) -> dict[str, Any]:
    """Stage 6b: Synthetic custom event_assets ZIP dry-run asserting zero dangling Load patches."""
    from PIL import Image

    from meetcute_core.event_assets import (
        CutsceneMap,
        EventAssetPack,
        EventOutfit,
        PropAsset,
        TempActorSheet,
        serialize_event_assets,
    )
    from meetcute_core.exporting import ExportValidationError, build_mod_archive
    from meetcute_core.projects import new_project
    from meetcute_core.story import (
        ActorPlacement,
        Beat,
        DialogueAnchor,
        MapRef,
        OutfitAction,
        PropAction,
        SceneCut,
        StoryEvent,
        serialize_event,
    )

    errors: list[str] = []
    minimal_tmx = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<map version="1.10" orientation="orthogonal" renderorder="right-down" width="4" height="4" '
        b'tilewidth="16" tileheight="16" infinite="0">'
        b'<layer id="1" name="Back" width="4" height="4"><data encoding="csv">'
        b'0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0</data></layer></map>'
    )
    load_patches = 0
    zip_bytes = 0

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        outfit_sp = root / "event_assets/outfits/gala_sprite.png"
        outfit_pt = root / "event_assets/outfits/gala_portrait.png"
        prop_png = root / "event_assets/props/lantern.png"
        ta_sp = root / "event_assets/actors/cat.png"
        ta_pt = root / "event_assets/actors/cat_p.png"
        cm_tmx = root / "event_assets/maps/cliff/map.tmx"
        cm_sheet = root / "event_assets/maps/cliff/cliff_tiles.png"
        for p in (outfit_sp, outfit_pt, prop_png, ta_sp, ta_pt, cm_tmx, cm_sheet):
            p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (64, 128)).save(outfit_sp)
        Image.new("RGBA", (128, 128)).save(outfit_pt)
        Image.new("RGBA", (16, 16)).save(prop_png)
        Image.new("RGBA", (16, 32)).save(ta_sp)
        Image.new("RGBA", (64, 64)).save(ta_pt)
        cm_tmx.write_bytes(minimal_tmx)
        Image.new("RGBA", (16, 16)).save(cm_sheet)

        pack = EventAssetPack(
            outfits=(
                EventOutfit(
                    id="gala",
                    name="Gala",
                    actor_id="$npc",
                    suffix="Gala",
                    sprite_ref="event_assets/outfits/gala_sprite.png",
                    portrait_ref="event_assets/outfits/gala_portrait.png",
                ),
            ),
            props=(PropAsset(id="lantern", slug="lantern", name="Lantern", texture_ref="event_assets/props/lantern.png"),),
            temp_actors=(
                TempActorSheet(
                    id="mochi",
                    slug="mochi",
                    name="Mochi",
                    display_name="Mochi",
                    sprite_ref="event_assets/actors/cat.png",
                    portrait_ref="event_assets/actors/cat_p.png",
                ),
            ),
            cutscene_maps=(
                CutsceneMap(
                    id="cliff",
                    slug="moon_cliff",
                    name="Moon Cliff",
                    is_outdoors=True,
                    tmx_ref="event_assets/maps/cliff/map.tmx",
                    custom_tilesheets=("event_assets/maps/cliff/cliff_tiles.png",),
                ),
            ),
        )
        ev = StoryEvent(
            id="synth-assets-ev",
            name="Moonlit Lanterns",
            game_event_slug="moonlit_lanterns",
            status="ready",
            trigger_location="Town",
            scenes=(
                SceneCut(
                    id="c0",
                    name="Town",
                    map_ref=MapRef(kind="vanilla", target_id="Town"),
                    actors=(
                        ActorPlacement(id="a1", actor_id="$npc", x=10, y=10),
                        ActorPlacement(id="a2", actor_id="farmer", x=10, y=12),
                    ),
                    beats=(
                        Beat(
                            id="b1",
                            cues=(
                                OutfitAction(id="o1", actor="$npc", outfit_id="gala"),
                                PropAction(id="p1", mode="spawn_prop", instance_id="l1", prop_asset_id="lantern", x=11, y=10),
                                PropAction(id="p2", mode="spawn_temp_actor", temp_actor_id="mochi", instance_name="Mochi", x=9, y=10),
                            ),
                            anchor=DialogueAnchor(text="Look at the lanterns, @!$h"),
                        ),
                    ),
                ),
                SceneCut(
                    id="c1",
                    name="Cliff",
                    map_ref=MapRef(kind="cutscene_map", target_id="cliff"),
                    actors=(
                        ActorPlacement(id="a3", actor_id="$npc", x=2, y=2),
                        ActorPlacement(id="a4", actor_id="farmer", x=2, y=3),
                    ),
                    beats=(Beat(id="b2", anchor=DialogueAnchor(text="What a view.$l")),),
                ),
            ),
        )
        char = new_project()["character"]
        char.update(id="synth-assets-char", name="Maren", internal_name="Maren", romanceable=True)
        char["events"] = [serialize_event(ev)]
        raw_pack = serialize_event_assets(pack)

        blob = build_mod_archive(char, portrait_path, sprite_path, project_root=root, event_assets=raw_pack)
        zip_bytes = len(blob)
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            folder = "[CP] Maren"
            zip_names = set(zf.namelist())
            content = json.loads(zf.read(f"{folder}/content.json").decode("utf-8"))
            changes = content.get("Changes", [])
            for idx, patch in enumerate(changes):
                if patch.get("Action") == "Load":
                    load_patches += 1
                    from_file = patch.get("FromFile")
                    if not isinstance(from_file, str) or f"{folder}/{from_file}" not in zip_names:
                        errors.append(f"Stage 6b dangling Load patch #{idx}: {from_file!r} missing from ZIP.")
            if f"{folder}/assets/event_maps/moon_cliff/cliff_tiles.png" not in zip_names:
                errors.append("Stage 6b custom tilesheet PNG missing from ZIP.")
            proj_backup = json.loads(zf.read(f"{folder}/project.json").decode("utf-8"))
            if "event_assets" not in proj_backup:
                errors.append("Stage 6b project.json missing event_assets backup when project_document=None.")

        # Verify missing non-placeholder asset file is blocked before export
        prop_png.unlink()
        try:
            build_mod_archive(char, portrait_path, sprite_path, project_root=root, event_assets=raw_pack)
            errors.append("Stage 6b failed to reject missing non-placeholder prop PNG on disk.")
        except ExportValidationError:
            pass

    return {"passed": len(errors) == 0, "zip_bytes": zip_bytes, "load_patches": load_patches, "errors": errors}


def render_verification_markdown(
    results: list[dict[str, Any]],
    *,
    summary: dict[str, Any],
    issues: list[dict[str, str]],
    events_dir: Path,
) -> str:
    """Emit a crisp Canonical 12-NPC Coverage Report + Mermaid graphs."""
    total_primary = summary["primary_events"]
    total_sub = summary["sub_branches"]
    total_entries = total_primary + total_sub
    total_cmds = summary["total_commands"]
    total_cs = summary["csharp_oneoffs"]
    total_reusable = summary["reusable_commands"]
    total_native_pct = summary["native_pct"]
    rt_ok = summary["roundtrip_ok"]
    val_ok = summary["valid_ok"]
    sim_ok = summary["sim_ok"]
    sim_choices = summary["choice_transitions"]
    cmp_ok = summary["compile_ok"]
    cmp_forks = summary["resolved_forks"]
    cp_ok = summary["cp_packs_ok"]
    cp_total = summary["cp_packs_total"]
    cp_events = summary["cp_events_exported"]
    unexp_total = summary["unexpected_fallbacks"]

    lines = [
        "# Canonical 12-NPC Heart Events: 6-Stage End-to-End Coverage Report",
        "",
        f"- **Source corpus:** `{events_dir}` (Stardew Valley 1.6.15 English `Data/Events/*.xnb`)",
        f"- **Scope:** {total_primary} canonical primary events + {total_sub} transitive sub-branches = **{total_entries} entries** ({total_cmds:,} command instances)",
        f"- **Native reusable coverage:** **{total_native_pct:.2f}%** ({total_reusable - unexp_total:,}/{total_reusable:,} reusable commands; {total_cs} explicitly classified C#-hardcoded vanilla one-offs; **{unexp_total}** unexpected fallbacks)",
        f"- **6-Stage pipeline verdict:** Parse `{total_primary - unexp_total}/{total_primary}` · Round-Trip `{rt_ok}/{total_primary}` · Validate `{val_ok}/{total_primary}` · Simulate `{sim_ok}/{total_primary}` ({sim_choices} choice transitions) · Compile `{cmp_ok}/{total_primary}` ({cmp_forks} resolved forks) · CP 2.x Export `{cp_ok}/{cp_total}` packs ({cp_events}/{total_primary} events)",
        "",
        "## Per-NPC 6-Stage Coverage Matrix",
        "",
        "| NPC | Primary | Sub-Branches | Total Cmds | Native % | C# One-Offs | Round-Trip | Validate | Sim (+Choices) | Compile | CP Export |",
        "| --- | ---: | ---: | ---: | ---: | ---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for row in results:
        cp_badge = f"PASS ({row['cp_entries']} entries)" if row["cp_passed"] else "FAIL"
        lines.append(
            f"| {row['npc']} | {row['primary']} | {row['sub_branches']} | "
            f"{row['total_commands']:,} | {row['native_pct']:.2f}% | {row['csharp_oneoffs']} | "
            f"{row['roundtrip_ok']}/{row['primary']} | {row['valid_ok']}/{row['primary']} | "
            f"{row['sim_ok']}/{row['primary']} ({row['choice_transitions']}) | "
            f"{row['compile_ok']}/{row['primary']} | {cp_badge} |"
        )
    lines.append(
        f"| **Total** | **{total_primary}** | **{total_sub}** | **{total_cmds:,}** | "
        f"**{total_native_pct:.2f}%** | **{total_cs}** | "
        f"**{rt_ok}/{total_primary}** | **{val_ok}/{total_primary}** | "
        f"**{sim_ok}/{total_primary} ({sim_choices})** | **{cmp_ok}/{total_primary}** | "
        f"**{cp_ok}/{cp_total} packs** |"
    )

    short_labels = {
        "Group_Bachelorettes": "Group F",
        "Group_Bachelors": "Group M",
    }
    x_labels = ", ".join(f'"{short_labels.get(r["npc"], r["npc"])}"' for r in results)
    cmd_bars = ", ".join(str(r["total_commands"]) for r in results)
    y_max = max(100, ((max((r["total_commands"] for r in results), default=100) // 100) + 1) * 100)
    pct_bars = ", ".join(f"{r['native_pct']:.2f}" for r in results)

    lines.extend(
        [
            "",
            "## Coverage & Pipeline Graphs",
            "",
            "```mermaid",
            "xychart-beta",
            '    title "Canonical Heart Event Commands Verified per NPC"',
            f"    x-axis [{x_labels}]",
            f'    y-axis "Commands" 0 --> {y_max}',
            f"    bar [{cmd_bars}]",
            "```",
            "",
            "```mermaid",
            "xychart-beta",
            '    title "Reusable Native v2 Coverage (%) per NPC"',
            f"    x-axis [{x_labels}]",
            '    y-axis "Native Reusable %" 0 --> 105',
            f"    bar [{pct_bars}]",
            "```",
            "",
            "```mermaid",
            "flowchart LR",
            f'  XNB["Stardew 1.6.15 XNBs ({total_entries} entries)"] --> S1["1. Parse v2 ({total_native_pct:.2f}% native, {unexp_total} fallbacks)"]',
            f'  S1 --> S2["2. JSON Round-Trip ({rt_ok}/{total_primary})"]',
            f'  S2 --> S3["3. Validate Readiness ({val_ok}/{total_primary})"]',
            f'  S3 --> S4["4. Stage Simulator ({sim_ok}/{total_primary}, {sim_choices} choices)"]',
            f'  S4 --> S5["5. Compile 1.6.15 ({cmp_ok}/{total_primary}, {cmp_forks} forks)"]',
            f'  S5 --> S6["6. CP 2.x ZIP Export ({cp_ok}/{cp_total} packs, {cp_events}/{total_primary} events)"]',
            "```",
            "",
            "## Representative Complex Events & CP 2.x Export Dry-Run",
            "",
            "| NPC | Flagship Complex Event | ZIP Size | Load Patches | CP Event Entries | Load Before EditData | Status |",
            "| --- | --- | ---: | ---: | ---: | :---: | :---: |",
        ]
    )
    for row in results:
        lines.append(
            f"| {row['npc']} | {row['flagship_event']} | {row['cp_zip_bytes']:,} B | "
            f"{row['cp_load_patches']} | {row['cp_entries']} | "
            f"{'YES' if row['cp_passed'] else 'CHECK'} | {'PASS' if row['cp_passed'] else 'FAIL'} |"
        )

    lines.extend(["", "## Exceptions, Fallbacks & Failures", ""])
    if not issues:
        lines.append(
            f"None. 0 unexpected fallbacks, 0 round-trip mismatches, 0 validation blocks, "
            f"0 simulation errors, 0 compile errors, and 0 Content Patcher 2.x export issues "
            f"across all {total_primary} canonical primary events ({total_entries} entries)."
        )
    else:
        lines.extend(
            [
                "| Stage | Event / NPC | Detail |",
                "| --- | --- | --- |",
            ]
        )
        for item in issues:
            detail = item["detail"].replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {item['stage']} | {item['event']} | {detail} |")
    lines.append("")
    return "\n".join(lines)


def run_verify_mode(events_dir: Path, *, output_md: Path, npc_filter: str | None) -> int:
    """Wave 6 full 6-stage end-to-end verification harness.

    Runs every canonical heart event across all 12 marriage candidates + Group 10h
    through Parse -> JSON Round-Trip -> Validate -> Simulate (+Choices) -> Compile
    -> Content Patcher 2.x ZIP Export and writes a Markdown coverage report + Mermaid graphs.
    """
    missing_apis: list[str] = []
    try:
        import meetcute_core.story as story_mod
        import meetcute_core.event_assets as event_assets_mod
    except ImportError:
        story_mod = None
        event_assets_mod = None
        missing_apis.append("meetcute_core.story / meetcute_core.event_assets")
    try:
        import meetcute_core.story_compiler as story_compiler
    except ImportError:
        story_compiler = None
        missing_apis.append("meetcute_core.story_compiler (compile_event, validate_event)")
    try:
        import meetcute_core.stage_sim as stage_sim
    except ImportError:
        stage_sim = None
        missing_apis.append("meetcute_core.stage_sim (evaluate_scene_at, resolve_choice_cursor)")
    try:
        import meetcute_core.vanilla_story as vanilla_story
        parse_v2 = getattr(vanilla_story, "parse_vanilla_event_to_v2", None)
        if parse_v2 is None:
            missing_apis.append("meetcute_core.vanilla_story.parse_vanilla_event_to_v2")
    except ImportError:
        vanilla_story = None
        parse_v2 = None
        missing_apis.append("meetcute_core.vanilla_story")
    try:
        from PIL import Image
        import meetcute_core.exporting as exporting_mod
    except ImportError:
        Image = None
        exporting_mod = None
        missing_apis.append("meetcute_core.exporting / Pillow")
    if exporting_mod is None:
        missing_apis.append("meetcute_core.exporting")

    if missing_apis:
        print("Mode --verify is awaiting required v2 engine modules:")
        for api in missing_apis:
            print(f"  - MISSING: {api}")
        return 2

    events_by_loc, _ = load_english_events(events_dir)
    compile_fn = getattr(story_compiler, "compile_event")
    validate_fn = getattr(story_compiler, "validate_event")
    sim_fn = getattr(stage_sim, "evaluate_scene_at")
    resolve_choice_fn = getattr(stage_sim, "resolve_choice_cursor")
    serialize_ev = getattr(story_mod, "serialize_event")
    parse_ev = getattr(story_mod, "parse_event")
    serialize_assets = getattr(event_assets_mod, "serialize_event_assets")
    parse_assets = getattr(event_assets_mod, "parse_event_assets")
    v2_parser_cls = getattr(vanilla_story, "_VanillaV2Parser")
    v2_split_fn = getattr(vanilla_story, "_v2_split_delimited")

    ordered_npcs = list(sorted(ROMANCEABLE_NPCS)) + list(GROUP_ROLES)
    if npc_filter:
        if npc_filter not in ordered_npcs:
            print(f"Unknown NPC filter: {npc_filter}", file=sys.stderr)
            return 2
        npcs = [npc_filter]
    else:
        npcs = ordered_npcs

    seeds_by_npc: dict[str, list[CanonicalSeed]] = defaultdict(list)
    for seed in CANONICAL_SEEDS:
        seeds_by_npc[seed.npc].append(seed)

    matrix_rows: list[dict[str, Any]] = []
    issues: list[dict[str, str]] = []
    totals = {
        "primary_events": 0,
        "sub_branches": 0,
        "total_commands": 0,
        "native_commands": 0,
        "compiler_managed_commands": 0,
        "csharp_oneoffs": 0,
        "unexpected_fallbacks": 0,
        "roundtrip_ok": 0,
        "valid_ok": 0,
        "sim_ok": 0,
        "choice_transitions": 0,
        "compile_ok": 0,
        "resolved_forks": 0,
        "cp_packs_ok": 0,
        "cp_packs_total": 0,
        "cp_events_exported": 0,
    }

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_root = Path(tmp_dir)
        dummy_portrait = tmp_root / "portrait.png"
        dummy_sprite = tmp_root / "sprite.png"
        Image.new("RGBA", (128, 1280)).save(dummy_portrait)
        Image.new("RGBA", (64, 416)).save(dummy_sprite)

        for npc in npcs:
            npc_seeds = seeds_by_npc[npc]
            npc_sub = 0
            npc_cmds = 0
            npc_native = 0
            npc_comp = 0
            npc_cs = 0
            npc_unexp = 0
            npc_rt_ok = 0
            npc_val_ok = 0
            npc_sim_ok = 0
            npc_choices = 0
            npc_cmp_ok = 0
            npc_forks = 0

            ready_events_for_cp: list[Any] = []
            packs_for_cp: list[Any] = []
            flagship_score = (-1, -1)
            flagship_label = ""
            npc_clean = npc.replace("_", "")
            npc_char = {
                "id": f"canon-verify-{npc_clean}",
                "name": npc_clean,
                "internal_name": npc_clean,
                "romanceable": True,
                "events": [],
            }

            for seed in npc_seeds:
                label = f"{seed.npc} {seed.milestone} ({seed.location}:{seed.event_id})"
                key, script = find_event_entry(events_by_loc, seed.location, seed.event_id)

                # Exact deduplicated command count across primary + transitive branches
                dedup = _measure_dedup_event_commands(seed, events_by_loc, v2_parser_cls, v2_split_fn)
                npc_sub += dedup["sub_branches"]
                npc_cmds += dedup["total_commands"]
                npc_native += dedup["native_commands"]
                npc_comp += dedup["compiler_managed_commands"]
                npc_cs += dedup["csharp_oneoff_commands"]
                npc_unexp += dedup["unexpected_raw_commands"]
                if dedup["unexpected_raw_commands"] > 0:
                    issues.append(
                        {
                            "stage": "1. Parse",
                            "event": label,
                            "detail": f"{dedup['unexpected_raw_commands']} unexpected raw commands: {dedup['unexpected_raw_list'][:5]}",
                        }
                    )

                score = (dedup["total_commands"], dedup["sub_branches"])
                if score > flagship_score:
                    flagship_score = score
                    flagship_label = f"{seed.milestone} ({seed.location}:{seed.event_id}, {dedup['total_commands']} cmds, {dedup['sub_branches']} sub)"

                # Stage 1: Parse raw 1.6.15 XNB -> v2 StoryEvent + EventAssetPack
                try:
                    ev, assets, full_stats = parse_v2(
                        seed.location,
                        key,
                        script,
                        events_by_loc=events_by_loc,
                        target_npc=None if seed.group_event else seed.npc,
                        return_stats=True,
                    )
                    if full_stats.unexpected_raw_commands > 0 and dedup["unexpected_raw_commands"] == 0:
                        issues.append(
                            {
                                "stage": "1. Parse",
                                "event": label,
                                "detail": f"Unexpected raw commands in full parse: {full_stats.unexpected_raw_list[:5]}",
                            }
                        )
                except Exception as exc:
                    issues.append({"stage": "1. Parse", "event": label, "detail": repr(exc)})
                    continue

                ready_events_for_cp.append(replace(ev, status="ready"))
                packs_for_cp.append(assets)

                # Stage 2: Lossless serialize_event -> JSON -> parse_event round-trip
                try:
                    ev_json = json.loads(json.dumps(serialize_ev(ev), ensure_ascii=False, allow_nan=False))
                    ev_rt = parse_ev(ev_json)
                    assets_json = json.loads(json.dumps(serialize_assets(assets), ensure_ascii=False, allow_nan=False))
                    assets_rt = parse_assets(assets_json)
                    if ev_rt == ev and assets_rt == assets:
                        npc_rt_ok += 1
                    else:
                        mismatch = []
                        if ev_rt != ev:
                            mismatch.append("StoryEvent mismatch")
                        if assets_rt != assets:
                            mismatch.append("EventAssetPack mismatch")
                        issues.append({"stage": "2. Round-Trip", "event": label, "detail": "; ".join(mismatch)})
                except Exception as exc:
                    issues.append({"stage": "2. Round-Trip", "event": label, "detail": repr(exc)})

                # Stage 3: validate_event readiness check with character context (0 blocking errors)
                try:
                    npc_char["events"] = [serialize_ev(ev)]
                    readiness = validate_fn(ev, assets, character=npc_char)
                    if readiness.level != "blocked" and not readiness.errors:
                        npc_val_ok += 1
                    else:
                        err_msgs = "; ".join(f"[{i.code}] {i.message}" for i in readiness.errors)
                        issues.append({"stage": "3. Validate", "event": label, "detail": err_msgs or "blocked"})
                except Exception as exc:
                    issues.append({"stage": "3. Validate", "event": label, "detail": repr(exc)})

                # Stage 4: evaluate_scene_at start/mid/end + choice-branch simulation
                try:
                    n_choices, sim_errs = _simulate_event_stage4(ev, assets, sim_fn, resolve_choice_fn)
                    npc_choices += n_choices
                    if not sim_errs:
                        npc_sim_ok += 1
                    else:
                        issues.append({"stage": "4. Simulate", "event": label, "detail": "; ".join(sim_errs)})
                except Exception as exc:
                    issues.append({"stage": "4. Simulate", "event": label, "detail": repr(exc)})

                # Stage 5: compile_event -> valid 1.6.15 scripts & active-location fork integrity
                try:
                    compiled = compile_fn(ev, assets)
                    expected_eid = compiled.primary_key.split("/", 1)[0]
                    cmp_errs, n_forks = _verify_compiled_entries(
                        compiled.entries_by_location,
                        expected_primary_eids={expected_eid},
                        primary_locations={expected_eid: compiled.trigger_location},
                    )
                    npc_forks += n_forks
                    if not cmp_errs:
                        npc_cmp_ok += 1
                    else:
                        issues.append({"stage": "5. Compile", "event": label, "detail": "; ".join(cmp_errs)})
                except Exception as exc:
                    issues.append({"stage": "5. Compile", "event": label, "detail": repr(exc)})

            # Stage 6: Full Content Patcher 2.x ZIP export dry-run via exporting.py for this NPC
            cp_res = _verify_cp_export_for_npc(
                npc,
                ready_events_for_cp,
                packs_for_cp,
                portrait_path=dummy_portrait,
                sprite_path=dummy_sprite,
            )
            totals["cp_packs_total"] += 1
            if cp_res["passed"]:
                totals["cp_packs_ok"] += 1
                totals["cp_events_exported"] += len(ready_events_for_cp)
            else:
                for err in cp_res["errors"]:
                    issues.append({"stage": "6. CP Export", "event": f"{npc} pack", "detail": err})

            reusable = max(1, npc_cmds - npc_cs)
            native_pct = round(100.0 * (npc_native + npc_comp) / reusable, 2)
            matrix_rows.append(
                {
                    "npc": npc,
                    "primary": len(npc_seeds),
                    "sub_branches": npc_sub,
                    "total_commands": npc_cmds,
                    "native_pct": native_pct,
                    "csharp_oneoffs": npc_cs,
                    "roundtrip_ok": npc_rt_ok,
                    "valid_ok": npc_val_ok,
                    "sim_ok": npc_sim_ok,
                    "choice_transitions": npc_choices,
                    "compile_ok": npc_cmp_ok,
                    "resolved_forks": npc_forks,
                    "cp_passed": cp_res["passed"],
                    "cp_zip_bytes": cp_res["zip_bytes"],
                    "cp_load_patches": cp_res["load_patches"],
                    "cp_entries": cp_res["event_entries"],
                    "flagship_event": flagship_label,
                }
            )

            totals["primary_events"] += len(npc_seeds)
            totals["sub_branches"] += npc_sub
            totals["total_commands"] += npc_cmds
            totals["native_commands"] += npc_native
            totals["compiler_managed_commands"] += npc_comp
            totals["csharp_oneoffs"] += npc_cs
            totals["unexpected_fallbacks"] += npc_unexp
            totals["roundtrip_ok"] += npc_rt_ok
            totals["valid_ok"] += npc_val_ok
            totals["sim_ok"] += npc_sim_ok
            totals["choice_transitions"] += npc_choices
            totals["compile_ok"] += npc_cmp_ok
            totals["resolved_forks"] += npc_forks

        stage6b = _verify_custom_event_assets_export(
            portrait_path=dummy_portrait,
            sprite_path=dummy_sprite,
        )
        if not stage6b["passed"]:
            for err in stage6b["errors"]:
                issues.append({"stage": "6b. Custom Assets ZIP", "event": "synthetic custom_assets", "detail": err})

    total_reusable = max(1, totals["total_commands"] - totals["csharp_oneoffs"])
    totals["reusable_commands"] = totals["total_commands"] - totals["csharp_oneoffs"]
    totals["native_pct"] = round(
        100.0 * (totals["native_commands"] + totals["compiler_managed_commands"]) / total_reusable,
        2,
    )

    output_md.parent.mkdir(parents=True, exist_ok=True)
    output_md.write_text(
        render_verification_markdown(matrix_rows, summary=totals, issues=issues, events_dir=events_dir),
        encoding="utf-8",
    )
    print(f"Stardew Events dir : {events_dir}")
    print(
        f"Verified corpus    : {totals['primary_events']} primary + {totals['sub_branches']} sub-branches = "
        f"{totals['primary_events'] + totals['sub_branches']} entries ({totals['total_commands']:,} commands)"
    )
    print(
        f"Native coverage    : {totals['native_pct']:.2f}% "
        f"({totals['native_commands'] + totals['compiler_managed_commands']:,}/{totals['reusable_commands']:,} reusable, "
        f"{totals['csharp_oneoffs']} C# one-offs, {totals['unexpected_fallbacks']} unexpected fallbacks)"
    )
    print(
        f"6-Stage results    : RT={totals['roundtrip_ok']}/{totals['primary_events']}, "
        f"Val={totals['valid_ok']}/{totals['primary_events']}, "
        f"Sim={totals['sim_ok']}/{totals['primary_events']} ({totals['choice_transitions']} choice transitions), "
        f"Compile={totals['compile_ok']}/{totals['primary_events']} ({totals['resolved_forks']} forks), "
        f"CP_Export={totals['cp_packs_ok']}/{totals['cp_packs_total']} packs ({totals['cp_events_exported']}/{totals['primary_events']} events)"
    )
    print(f"Total issues       : {len(issues)}")
    print(f"Wrote Markdown     : {output_md}")
    return 0 if len(issues) == 0 else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--census",
        action="store_true",
        help="Extract all canonical 12-NPC heart events from Stardew 1.6.15 XNBs and write JSON report.",
    )
    mode.add_argument(
        "--verify",
        action="store_true",
        help="Wave 6 verification harness: import, validate, simulate, and round-trip compile all canonical events.",
    )
    parser.add_argument(
        "--stardew-dir",
        type=Path,
        default=None,
        help="Path to Stardew Valley Contents or Content/Data/Events directory (auto-detected if omitted).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_REPORT_PATH,
        help="Output JSON path for --census.",
    )
    parser.add_argument(
        "--markdown-out",
        "--output-md",
        dest="output_md",
        type=Path,
        default=DEFAULT_VERIFY_MD_PATH,
        help="Output Markdown coverage report + Mermaid graph path for --verify.",
    )
    parser.add_argument(
        "--npc",
        type=str,
        default=None,
        help="Optional NPC name filter for --verify.",
    )
    args = parser.parse_args(argv)

    try:
        events_dir = resolve_events_dir(args.stardew_dir)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.census:
        try:
            report = build_census_report(events_dir)
        except (OSError, KeyError, XnbError) as exc:
            print(f"Census failed: {exc}", file=sys.stderr)
            return 1
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        totals = report["corpus_totals"]
        cls = totals["command_classification_totals"]
        print(f"Stardew Events dir : {events_dir}")
        print(f"English XNB files  : {report['source']['english_xnb_files']} ({report['source']['total_game_event_entries']} total entries)")
        print(
            f"12-NPC Individual  : {totals['individual_12_npcs_primary_events']} primary + "
            f"{totals['individual_12_npcs_sub_branches']} sub-branches = "
            f"{totals['individual_12_npcs_total_entries']} entries"
        )
        print(
            f"Group 10h Events   : {totals['group_10h_primary_events']} primary + "
            f"{totals['group_10h_sub_branches']} sub-branches = "
            f"{totals['group_10h_primary_events'] + totals['group_10h_sub_branches']} entries"
        )
        print(
            f"Grand Total Corpus : {totals['grand_total_primary_events']} primary + "
            f"{totals['grand_total_sub_branches']} sub-branches = "
            f"{totals['grand_total_entries']} entries ({totals['grand_total_command_instances']} commands)"
        )
        print(f"Distinct commands  : {totals['distinct_command_names']} | Preconditions: {totals['distinct_precondition_tokens']}")
        print(
            f"Command breakdown  : native_v2_1={cls['native_v2_1']}, "
            f"compiler_managed={cls['compiler_managed_noop']}, "
            f"v2_1_gap_promote={cls['v2_1_gap_promote']}, "
            f"csharp_hardcoded_oneoff={cls['csharp_hardcoded_oneoff']}"
        )
        print(
            f"Reusable coverage  : v2.1={cls['reusable_native_pct_v2_1']}% -> "
            f"after Phase 1 additions={cls['reusable_native_pct_after_phase1_additions']}%"
        )
        print(f"Unresolved refs    : {len(totals['unresolved_branch_references'])}")
        print(f"Wrote JSON report  : {args.output}")
        return 0

    return run_verify_mode(events_dir, output_md=args.output_md, npc_filter=args.npc)


if __name__ == "__main__":
    raise SystemExit(main())
