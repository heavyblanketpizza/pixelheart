"""The designer's tools for outside agents: an MCP server on stdio over one project file.

Run with ``python -m meetcute_designer.mcp --project <character.json or its folder>``.
Every call loads the character from disk, runs one of the designer's tools and, when
the tool changed something, saves the result through the core's atomic save. This is
the one module in the package that imports the ``mcp`` SDK and the one that writes
files; nothing else in the package imports it.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
from functools import lru_cache
import sys
from pathlib import Path

import mcp_types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from meetcute_core.game_scene_assets import discover_game_root
from meetcute_core.projects import ProjectError, load_project, project_path, save_project

from .tools import ToolContext, ToolError, run_tool, tool_specs


SERVER_NAME = "meetcute-designer"
SERVER_VERSION = "0.1.0"
CLOSE_WARNING = ("Close this character in MEETC#TE while another agent edits it: the app saves automatically "
                 "a moment after each edit and would overwrite the changes made here.")
UNEXPECTED = "The tool failed unexpectedly ({kind}). Nothing was changed."
INSTRUCTIONS = """These tools design the text and data side of one Stardew Valley villager in a MEETC#TE project: reading, auditing voice/coverage, and checking progress (read_character, audit_character_voice, check_character), who they are (set_identity, set_storyline_brief), what they say (write_dialogue), their gifts and custom reactions (search_items, set_gifts), their v2 daily routine and conditional/seasonal/rainy/passive-festival/married schedules with live map walkability checks (list_places, plan_routine, plan_conditional_routine), their Heart Events Studio scenes, walkability checks, choreography and custom event assets (inspect_heart_event, inspect_scene_map, manage_heart_event, edit_event_stage, edit_event_script, direct_event_beat, manage_event_asset), their married-life and conditional story-reaction lines (write_married_life, write_conditional_lines), Movie Theater reactions, concessions, and FriendsAndFamily social links (manage_movies_and_social), active/passive festivals and special days (manage_festivals), mailbox letters and story quests (manage_mail_and_quests), and 16x16 custom signature items & cooking/crafting recipes (manage_custom_items). Every mutating call edits that character's file directly and is saved at once. There is no undo here, so read first and write deliberately.

Start with read_character (or read_character with section='full', 'movies', 'social', 'festivals', 'mail', 'quests', 'custom_items', and inspect_heart_event for lossless detail on one event), audit_character_voice, and check_character to see progress, open birthdays and export blockers. Confirm item ids with search_items, place ids with list_places, and walkable tiles/paths with inspect_scene_map before using them. Write like a villager, not a form: short, specific lines with a distinct voice. Standard dialogue syntax (write_dialogue, write_married_life, write_conditional_lines): end a sentence with $h (happy), $s (sad), $l (love), $a (angry) or $u (unique) to change their portrait, or nothing for neutral; #$b# starts a new box; @ is the farmer's name. Heart Events dialogue (edit_event_script) also supports $0-$15 custom portraits, ${male^female}$ gender switches, and %farm/%pet/%spouse tokens.

A character needs an Introduction line and one line per weekday to have a voice, gifts need at least one loved item (unlisted items inherit Stardew's universal tastes unless listed in neutral), and Heart Events support 0-14 hearts (>10 requires romance open) with multiple events per heart count, multi-scene cuts, rich choreography (emote, pause, walks, outfits, props, camera pans, animations, friendship effects), quick-reply and branching choices, and reusable event assets (manage_event_asset). Entries can also be deleted via remove mode (mode='remove' on write_dialogue, action='remove' on manage_heart_event, action='delete' on manage_event_asset, or remove=true on write_married_life, write_conditional_lines, plan_conditional_routine, manage_movies_and_social, manage_mail_and_quests, and manage_custom_items).

Conditional lines get a short name for Conversations → Story reactions (later rules win); married-life lines need romance open and cover morning, rainy morning, evening and rainy evening. Conditional routines write directly into v2 character.routine with live map_geometry walkability checks; married routines end with the game's return to the farmhouse automatically. Any conditional line, married-life line or conditional routine that waits on an unfinished heart event stays a draft until the creator marks that event ready in the app. For Stardew 1.6.15 world life: FriendsAndFamily uses bare nouns for "my {0}" (blank for plain friends), letters allow one structured %item attachment (no raw %item/[#] in body), Data/Quests forbids 'Fishing' and '/' and requires reaction_text on ItemDelivery/LostItem/SecretLostItem, and mail-unlocked custom recipes use unlock_mode='mail' (exporting 'none'). These tools are the whole set: anything without one here, such as portraits, sprites, custom item PNG art, homes and exports, is made by the creator in the app."""


def open_project(path) -> tuple[Path, dict]:
    """The resolved character.json and its document, or a ProjectError worded for the terminal."""
    file = project_path(path)
    if not file.is_file():
        raise ProjectError(f"No MEETC#TE project at {file}.")
    return file, load_project(file)


def banner(file: Path, document: dict) -> str:
    character = document.get("character") if isinstance(document.get("character"), dict) else {}
    name = str(character.get("name") or "").strip() or "this character"
    return f"MEETC#TE AI designer · MCP on stdio · {name} · {file}\n{CLOSE_WARNING}"


def text_result(text: str, *, is_error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=is_error)


@lru_cache(maxsize=1)
def _discovered_game_root() -> Path | None:
    try:
        return discover_game_root()
    except Exception:
        return None


def call_tool(file, name: str, arguments: dict | None, client_label: str) -> types.CallToolResult:
    """One call over the file: load, run the tool, save when it changed something, answer with its message."""
    try:
        document = load_project(file)
        ctx = ToolContext(client_label, project_file=Path(file), game_root=_discovered_game_root())
        outcome = run_tool(name, document, {} if arguments is None else arguments, ctx)
        if outcome.receipt is not None:
            if isinstance(outcome.document.get("character"), dict):
                outcome.document["character"]["updated_at"] = datetime.now(timezone.utc).isoformat()
            save_project(outcome.document, file)
    except (ToolError, ProjectError) as exc:
        return text_result(str(exc), is_error=True)
    except Exception as exc:
        return text_result(UNEXPECTED.format(kind=type(exc).__name__), is_error=True)
    return text_result(outcome.message)


def client_label(ctx) -> str:
    """"mcp:<client name>" from the handshake, or plain "mcp" when the client did not say."""
    params = getattr(getattr(ctx, "session", None), "client_params", None)
    info = getattr(params, "client_info", None)
    name = " ".join(str(getattr(info, "name", "") or "").split())[:60]
    return f"mcp:{name}" if name else "mcp"


def build_server(file: Path) -> Server:
    async def on_list_tools(ctx, params):
        tools = [
            types.Tool(
                name=spec.name,
                description=spec.description,
                input_schema=spec.input_schema,
                annotations=types.ToolAnnotations(
                    read_only_hint=spec.read_only,
                    destructive_hint=not spec.read_only,
                    idempotent_hint=spec.read_only,
                    open_world_hint=False,
                ),
            )
            for spec in tool_specs()
        ]
        return types.ListToolsResult(tools=tools)

    async def on_call_tool(ctx, params):
        return call_tool(file, params.name, params.arguments, client_label(ctx))

    return Server(SERVER_NAME, version=SERVER_VERSION, instructions=INSTRUCTIONS,
                  on_list_tools=on_list_tools, on_call_tool=on_call_tool)


async def serve(file: Path) -> None:
    server = build_server(file)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m meetcute_designer.mcp",
        description="Serve the AI designer's tools to an MCP client over stdio, editing one MEETC#TE character. "
                    "Close that character in MEETC#TE first; the app saves automatically and would overwrite the agent's changes.")
    parser.add_argument("--project", required=True, metavar="PATH",
                        help="A character.json file, or the project folder that holds it.")
    args = parser.parse_args(argv)
    try:
        file, document = open_project(args.project)
    except ProjectError as exc:
        print(exc, file=sys.stderr)
        return 2
    print(banner(file, document), file=sys.stderr, flush=True)
    asyncio.run(serve(file))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
