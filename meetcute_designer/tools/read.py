"""Re-read the character in summary or full detail, and check progress & export readiness."""
from __future__ import annotations

from meetcute_core.birthdays import SEASONS, birthdays_for_season, birthdays_on, festivals_for_season
from meetcute_core.exporting import validate_character
from meetcute_core.progress import completed_steps, next_step, project_progress

from ..providers import ToolSpec
from ..summary import DETAIL_SECTIONS, summarize, summarize_detail
from . import ToolError, ToolOutcome


READ_SECTIONS = ("summary", *DETAIL_SECTIONS)
SPEC = ToolSpec(
    "read_character",
    "Read the character. Pass null or 'summary' for the compact overview (already in your context at turn start), "
    "'full' for everything un-truncated, or one section ('identity', 'dialogue', 'gifts', 'routine', 'events', 'life') "
    "to inspect full lines, heart event overview, custom gift reactions and routines before revising. "
    "For lossless detail on a single Heart Event (all triggers, cues, sub-beats, sprite frames, readiness), use inspect_heart_event.",
    {
        "type": "object",
        "properties": {
            "section": {
                "anyOf": [{"type": "string", "enum": list(READ_SECTIONS)}, {"type": "null"}],
                "description": "null or 'summary' for overview; 'full' or one section name for un-truncated detail.",
            },
        },
        "required": ["section"],
        "additionalProperties": False,
    },
    read_only=True,
)
CHECK_SPEC = ToolSpec(
    "check_character",
    "Check project progress (completed steps and next step), export blockers and warnings, and available "
    "open (non-vanilla) birthdays in a season. Use this to verify everything is complete and export-ready.",
    {
        "type": "object",
        "properties": {
            "birthday_season": {
                "anyOf": [{"type": "string", "enum": list(SEASONS)}, {"type": "null"}],
                "description": "Season to list open birthdays for; null checks the character's current birthday season.",
            },
        },
        "required": ["birthday_season"],
        "additionalProperties": False,
    },
    read_only=True,
)


def read_character(document, input, context):
    section = input.get("section")
    if section is None or section == "summary":
        return ToolOutcome(document, None, summarize(document))
    if not isinstance(section, str) or section not in DETAIL_SECTIONS:
        raise ToolError("Choose section from: " + ", ".join(READ_SECTIONS) + ".")
    return ToolOutcome(document, None, summarize_detail(document, section=section))


def check_character(document, input, context):
    character = document.get("character") if isinstance(document.get("character"), dict) else {}
    artwork = document.get("artwork") if isinstance(document.get("artwork"), dict) else {}
    requested_season = input.get("birthday_season")
    if requested_season is not None and requested_season not in SEASONS:
        raise ToolError("Choose birthday_season from: " + ", ".join(SEASONS) + ".")
    season = requested_season or str(character.get("season", "spring")).lower()
    if season not in SEASONS:
        season = "spring"

    steps = project_progress(document)
    nxt = next_step(steps)
    lines = [f"Project checklist · {completed_steps(steps)} of {len(steps)} steps complete"]
    for step in steps:
        mark = "done" if step["done"] else ("optional" if step["optional"] else "todo")
        tail = "" if step["done"] else f" — {step['next_action']}"
        lines.append(f"  [{mark}] {step['title']}: {step['status']}{tail}")
    if nxt is not None:
        lines.append(f"Next step: {nxt['title']} — {nxt['next_action']}")
    else:
        lines.append("Next step: All core steps are complete!")

    issues = validate_character(character, world=document.get("world"))
    filtered = []
    for issue in issues:
        field = issue.get("field", "")
        if issue.get("level") == "error" and field in ("portrait", "sprite") and artwork.get(field):
            continue
        filtered.append(issue)
    blockers = [issue for issue in filtered if issue.get("level") == "error"]
    warnings = [issue for issue in filtered if issue.get("level") == "warning"]

    lines.append("")
    if blockers:
        lines.append(f"Export blockers ({len(blockers)}):")
        for issue in blockers:
            lines.append(f"  - {issue['field']}: {issue['message']}")
    else:
        lines.append("Export blockers (0): none!")
    if warnings:
        lines.append(f"Warnings ({len(warnings)}):")
        for issue in warnings:
            lines.append(f"  - {issue['field']}: {issue['message']}")

    taken = birthdays_for_season(season)
    festivals = festivals_for_season(season)
    open_days = [day for day in range(1, 29) if day not in taken]
    lines.append("")
    lines.append(f"Open birthdays in {season.title()} ({len(open_days)} days): " + ", ".join(map(str, open_days)))
    festival_open = [f"{day} ({', '.join(festivals[day])})" for day in open_days if day in festivals]
    if festival_open:
        lines.append("  Festival days (still allowed): " + ", ".join(festival_open))
    current_season = str(character.get("season", "spring")).lower()
    current_day = character.get("day", 1)
    if current_season in SEASONS and type(current_day) is int and 1 <= current_day <= 28:
        conflict = birthdays_on(current_season, current_day)
        if conflict:
            lines.append(f"  Current birthday conflict: {current_season.title()} {current_day} belongs to {', '.join(conflict)}.")
    return ToolOutcome(document, None, "\n".join(lines))


run = read_character
TOOLS = ((SPEC, read_character), (CHECK_SPEC, check_character))
