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
import sys
from pathlib import Path

import mcp_types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from meetcute_core.projects import ProjectError, load_project, project_path, save_project

from .tools import ToolContext, ToolError, run_tool, tool_specs


SERVER_NAME = "meetcute-designer"
SERVER_VERSION = "0.1.0"
CLOSE_WARNING = ("Close this character in MEETC#TE while another agent edits it: the app saves automatically "
                 "a moment after each edit and would overwrite the changes made here.")
UNEXPECTED = "The tool failed unexpectedly ({kind}). Nothing was changed."
INSTRUCTIONS = """These tools design the text side of one Stardew Valley villager in a MEETC#TE project: reading and checking progress (read_character, check_character), who they are (set_identity, set_storyline_brief), what they say (write_dialogue), their gifts and custom reactions (search_items, set_gifts), their daily routine (list_places, plan_routine), their heart events with rich scene beats (write_heart_event), and their daily life beyond the first meeting (write_married_life, write_conditional_lines, plan_conditional_routine). Every mutating call edits that character's file directly and is saved at once. There is no undo here, so read first and write deliberately.

Start with read_character (or read_character with section='full' to inspect full lines and event scripts) and check_character to see progress, open birthdays and export blockers. Confirm item ids with search_items and place ids with list_places before using them. Write like a villager, not a form: short, specific lines with a distinct voice. Dialogue syntax: end a sentence with $h (happy), $s (sad), $l (love), $a (angry) or $u (unique) to change their portrait, or nothing for neutral; #$b# starts a new box; @ is the farmer's name. Use nothing else.

A character needs an Introduction line and one line per weekday to have a voice, gifts need at least one loved item (unlisted items inherit Stardew's universal tastes unless listed in neutral), and heart events sit at 2, 4, 6, 8, 10 and 14 hearts, 14 only when they can be romanced. Heart events support rich beat kinds (dialogue, emote, pause, friendship, and a closing 2-option choice) plus optional relationship, music, season, weather and time prerequisites; the creator stages positions and marks events ready in the app. Entries can also be deleted via remove mode (mode='remove' on write_dialogue, or remove=true on write_heart_event, write_married_life, write_conditional_lines and plan_conditional_routine).

Conditional lines get a short name for Conversations → Story reactions (later rules win); married-life lines need romance open and cover morning, rainy morning, evening and rainy evening. A conditional routine replaces the whole day while its conditions hold, so give it a full day of stops with the same times and place ids as plan_routine; a married routine ends with the game's return to the farmhouse automatically, and the creator places every stop on the map afterwards. Any conditional line, married-life line or conditional routine that waits on an unfinished heart event stays a draft until the creator marks that event ready in the app. These tools are the whole set: anything without one here, such as portraits, sprites, homes and exports, is made by the creator in the app."""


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


def call_tool(file, name: str, arguments: dict | None, client_label: str) -> types.CallToolResult:
    """One call over the file: load, run the tool, save when it changed something, answer with its message."""
    try:
        document = load_project(file)
        outcome = run_tool(name, document, {} if arguments is None else arguments, ToolContext(client_label))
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
