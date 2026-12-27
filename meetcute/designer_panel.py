"""A dock beside the workspace where the AI designer talks, and every change shows as a receipt."""
from __future__ import annotations

import html
from itertools import cycle
import re
import time
import uuid
from urllib.parse import quote

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSignalBlocker, QSize, Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDockWidget, QFrame, QHBoxLayout, QLabel, QLayout, QLineEdit,
    QPlainTextEdit, QPushButton, QSizePolicy, QStackedWidget, QTextBrowser,
    QVBoxLayout, QWidget,
)

from meetcute_core.pixel_sheets import SheetError
from meetcute_core.projects import ProjectError
from meetcute_designer.artwork import EVENT_ARTWORK_KINDS, HOME_SIZES, ITEM_ARTWORK_KINDS
from meetcute_designer.artwork_tool import ArtworkRequest, artwork_enabled
from meetcute_designer.config import make_provider
from meetcute_designer.context import (
    ANCHOR_SCHEMES,
    WorkspaceContext,
    build_asset_anchor,
    build_studio_anchor,
    parse_story_anchor,
    parse_studio_anchor,
)
from meetcute_designer.google_provider import (
    DEFAULT_MODEL as GOOGLE_DEFAULT_MODEL,
    DEFAULT_THINKING_LEVEL as GOOGLE_DEFAULT_THINKING_LEVEL,
    MISSING_KEY_MESSAGE as MISSING_GOOGLE_KEY,
    detected_google_env_var,
)
from meetcute_designer.providers import ProviderError, strip_think_tags
from meetcute_designer.session import DesignerSession, PortClosed
from meetcute_designer.thinking import AUTO, fallback_options, level_label

from . import craft_icons
from . import game_import
from .designer_artwork import (
    ImageControls,
    apply_preview,
    insert_preview,
    resolve_artwork_asset_name,
    review_preview,
)
from .designer_config import PANEL_VISIBLE_KEY, load_designer_config, save_designer_config
from .designer_setup import PROVIDER_TITLES, DesignerSetupDialog
from .skin import COLORS
from .widgets import button, label


PORT_CLOSED_MESSAGE = "The project changed while I was working, so this change wasn't applied."

TOOL_ACTIVITY = {
    "generate_artwork": "Generating artwork…",
    "read_character": "Reading character…",
    "check_character": "Checking character…",
    "set_identity": "Updating About them…",
    "set_storyline_brief": "Updating Storyline brief…",
    "write_dialogue": "Updating Conversations…",
    "search_items": "Searching Stardew items…",
    "set_gifts": "Updating Gifts…",
    "list_places": "Checking Stardew places…",
    "plan_routine": "Planning Daily routine…",
    "inspect_heart_event": "Inspecting Heart event…",
    "inspect_scene_map": "Checking map walkability…",
    "manage_heart_event": "Updating Heart event…",
    "edit_event_stage": "Staging Heart event scene…",
    "edit_event_script": "Editing Heart event script…",
    "direct_event_beat": "Directing Heart event action…",
    "manage_event_asset": "Updating Event assets…",
    "write_married_life": "Updating Marriage dialogue…",
    "write_conditional_lines": "Updating Story reactions…",
    "plan_conditional_routine": "Planning Conditional routine…",
    "manage_movies_and_social": "Updating Movies & Social Circle…",
    "manage_festivals": "Updating Festivals & Special Days…",
    "manage_mail_and_quests": "Updating Letters & Quests…",
    "manage_custom_items": "Updating Signature Items…",
    "audit_character_voice": "Checking character voice…",
}

_LIFE_TITLES = {
    "Updated Marriage dialogue": "spouse_dialogue",
    "Updated Story reactions": "dialogues",
    "Updated Conditional routines": "routines",
}

_STARTER_PROMPTS = {
    "overview": (
        "Help me build a new NPC from scratch. Start by asking me about them.",
        "Write a week of everyday dialogue for {name}.",
        "Plan a daily routine and a rainy day for {name}.",
        "What does {name} still need before I can export?",
    ),
    "identity": (
        "Give {name} a reason to move to the valley.",
        "Suggest a job and a surprising hobby for {name}.",
    ),
    "social": (
        "Suggest town relationships for {name} across Pelican Town.",
        "Map {name}'s FriendsAndFamily links with natural gossip labels.",
    ),
    "dialogue": (
        "Write a week of everyday dialogue for {name}.",
        "How would {name} greet the farmer for the first time?",
    ),
    "reactions": (
        "Write a line for {name} after a heart event.",
        "How could {name} bring up a shared memory?",
    ),
    "gift_reactions": (
        "Write two alternative replies for when someone gives {name} an Acorn.",
        "How would {name} react to a thoughtful birthday gift?",
    ),
    "marriage": (
        "Write a morning greeting for {name} after marriage.",
        "What would {name} say on a rainy day at the farm?",
    ),
    "movies": (
        "Set {name}'s tastes for all 8 Stardew Valley movies.",
        "Pick theater snacks and screening reactions for {name}.",
    ),
    "schedule": (
        "Plan a daily routine and a rainy day for {name}.",
        "Where could {name} go to unwind after work?",
    ),
    "festivals": (
        "Stage {name} at seasonal Stardew Valley festivals with Year 1 and Year 2 lines.",
        "Set {name}'s Flower Dance and Feast of the Winter Star dialogue.",
    ),
    "special": (
        "Write Green Rain and Ginger Island Resort lines for {name}.",
        "Write spouse patio dialogue for {name}.",
    ),
    "routines": (
        "Plan a winter routine for {name}.",
        "How would marriage change where {name} goes each day?",
    ),
    "gifts": (
        "Pick three gifts that {name} would love and tell me why.",
        "What gift would {name} secretly hate?",
    ),
    "custom_items": (
        "Design a signature 16x16 item and cozy cooking recipe for {name}.",
        "Wire {name}'s signature item into their Loved gifts.",
    ),
    "story": (
        "Plan a heart event where {name} shares a secret.",
        "Write a scene where {name} asks the farmer for help.",
    ),
    "letters": (
        "Draft a 3-heart friendship mailbox letter from {name}.",
        "Write a cozy delivery quest for {name} linked to a mailbox letter.",
    ),
    "mail": (
        "Draft a 3-heart recipe letter from {name}.",
        "Write a warm friendship letter from {name}.",
    ),
    "quests": (
        "Design a cozy delivery quest for {name}.",
        "Link {name}'s story quest to a mailbox letter.",
    ),
    "artwork": (
        "Suggest a color palette for {name}.",
        "Describe a winter outfit for {name}.",
    ),
    "home": (
        "What would {name} keep on a bedside table?",
        "Suggest three details that would make the room feel like home for {name}.",
    ),
    "export": (
        "What does {name} still need before I can export?",
        "How should I playtest a day in the life of {name}?",
    ),
}

_CODE_RE = re.compile(r"`([^`\n]+)`")
_BOLD_ITALIC_RE = re.compile(r"\*\*\*(?!\s)(.+?)(?<!\s)\*\*\*")
_BOLD_RE = re.compile(r"\*\*(?!\s)(.+?)(?<!\s)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)")
_HR_RE = re.compile(r"^\s*(?:-\s*){3,}$|^\s*(?:\*\s*){3,}$|^\s*(?:_\s*){3,}$")
_QUOTE_RE = re.compile(r"^\s*&gt;\s?(.*)$")
_BULLET_RE = re.compile(r"^\s*[-*]\s+(.*)$")
_ORDERED_RE = re.compile(r"^\s*(\d+)\.\s+(.*)$")
_HEADING_RE = re.compile(r"^\s*(#{1,4})\s+(.*)$")
_HEADING_SIZES = {1: 16, 2: 15, 3: 14, 4: 13}


def _inline_markdown(escaped_line: str) -> str:
    code_spans: list[str] = []

    def _stash_code(match):
        idx = len(code_spans)
        code_spans.append(
            f'<span style="font-family:Menlo,Consolas,\'Courier New\'; '
            f'background-color:{COLORS["highlight"]}; color:{COLORS["text"]};">'
            f'&nbsp;{match.group(1)}&nbsp;</span>'
        )
        return f"\x00CODE{idx}\x00"

    line = _CODE_RE.sub(_stash_code, escaped_line)
    line = _BOLD_ITALIC_RE.sub(r"<b><i>\1</i></b>", line)
    line = _BOLD_RE.sub(r"<b>\1</b>", line)
    line = _ITALIC_RE.sub(r"<i>\1</i>", line)
    for idx, snippet in enumerate(code_spans):
        line = line.replace(f"\x00CODE{idx}\x00", snippet)
    return line


def render_markdown(text: str) -> str:
    """Safe, lightweight Markdown -> HTML for assistant replies inside QTextBrowser."""
    escaped = html.escape(text)
    raw_lines = escaped.split("\n")
    rendered: list[str] = []
    in_code = False
    code_buf: list[str] = []
    quote_buf: list[str] = []

    def _flush_code():
        if not code_buf:
            return
        body = "<br>".join(code_buf)
        rendered.append(
            f'<table width="100%" cellspacing="0" cellpadding="6" '
            f'style="margin-top:4px; margin-bottom:4px; background-color:{COLORS["highlight"]}; '
            f'border:1px solid {COLORS["rule"]};">'
            f'<tr><td style="font-family:Menlo,Consolas,\'Courier New\'; font-size:12px; color:{COLORS["text"]};">'
            f'{body}</td></tr></table>'
        )
        code_buf.clear()

    def _flush_quote():
        if not quote_buf:
            return
        body = "<br>".join(_inline_markdown(q) for q in quote_buf)
        rendered.append(
            f'<table width="100%" cellspacing="0" cellpadding="6" '
            f'style="margin-top:4px; margin-bottom:4px; background-color:{COLORS["dialogue_paper"]}; '
            f'border-left:3px solid {COLORS["gold"]}; border-top:1px solid {COLORS["rule"]}; '
            f'border-right:1px solid {COLORS["rule"]}; border-bottom:1px solid {COLORS["rule"]};">'
            f'<tr><td style="color:{COLORS["muted"]}; line-height:140%;">{body}</td></tr></table>'
        )
        quote_buf.clear()

    for raw_line in raw_lines:
        if raw_line.strip().startswith("```"):
            _flush_quote()
            if in_code:
                _flush_code()
                in_code = False
            else:
                in_code = True
            continue
        if in_code:
            code_buf.append(raw_line.replace(" ", "&nbsp;"))
            continue
        quote = _QUOTE_RE.match(raw_line)
        if quote:
            quote_buf.append(quote.group(1))
            continue
        _flush_quote()
        heading = _HEADING_RE.match(raw_line)
        if heading:
            level = len(heading.group(1))
            px = _HEADING_SIZES.get(level, 13)
            color = COLORS["gold_ink"] if level == 4 else COLORS["text"]
            rendered.append(f'<b style="font-size:{px}px; color:{color};">{_inline_markdown(heading.group(2))}</b>')
            continue
        if _HR_RE.match(raw_line):
            rendered.append(f'<hr style="border:none; height:1px; background-color:{COLORS["rule"]};">')
            continue
        bullet = _BULLET_RE.match(raw_line)
        if bullet:
            rendered.append(f'&bull;&nbsp;{_inline_markdown(bullet.group(1))}')
            continue
        ordered = _ORDERED_RE.match(raw_line)
        if ordered:
            rendered.append(f'<b>{ordered.group(1)}.</b>&nbsp;{_inline_markdown(ordered.group(2))}')
            continue
        rendered.append(_inline_markdown(raw_line))
    _flush_quote()
    if in_code:
        _flush_code()
    return "<br>".join(rendered)


def _message_html(kind: str, text: str, *, retry_id: str = "") -> str:
    if kind == "user":
        body = html.escape(text).replace("\n", "<br>")
        return (
            f'<table width="100%" cellspacing="0" cellpadding="8" '
            f'style="margin-top:6px; margin-bottom:4px; background-color:{COLORS["highlight"]}; '
            f'border:1px solid {COLORS["rule"]};">'
            f'<tr><td style="border:none; color:{COLORS["text"]}; line-height:140%;">'
            f'<span style="color:{COLORS["muted"]}; font-size:11px; font-weight:600;">You</span><br>{body}'
            f'</td></tr></table>'
        )
    if kind == "assistant":
        return (
            f'<p style="color:{COLORS["text"]}; line-height:142%; margin-top:6px; margin-bottom:8px;">'
            f'<span style="color:{COLORS["gold_ink"]}; font-size:11px; font-weight:600;">AI designer</span><br>'
            f'{render_markdown(text)}</p>'
        )
    if kind == "notice":
        body = html.escape(text).replace("\n", "<br>")
        return (
            f'<p style="color:{COLORS["muted"]}; font-size:12px; line-height:135%; '
            f'margin-top:4px; margin-bottom:6px;"><i>{body}</i></p>'
        )
    if kind == "error":
        body = html.escape(text).replace("\n", "<br>")
        retry = (
            f'<a href="action:retry:{retry_id}" style="color:{COLORS["link"]}; font-weight:600; text-decoration:none;">Retry</a>'
            f'&nbsp;&nbsp;&middot;&nbsp;&nbsp;'
        ) if retry_id else ""
        actions = (
            f'<div style="margin-top:6px;">{retry}'
            f'<a href="action:settings" style="color:{COLORS["link"]}; font-weight:600; text-decoration:none;">Settings</a>'
            f'</div>'
        )
        return (
            f'<table width="100%" cellspacing="0" cellpadding="8" '
            f'style="margin-top:6px; margin-bottom:6px; background-color:{COLORS["danger_soft"]}; '
            f'border:1px solid {COLORS["danger_rule"]};">'
            f'<tr><td style="color:{COLORS["danger"]}; line-height:140%;">{body}{actions}</td></tr></table>'
        )
    return f'<p style="line-height:140%;">{html.escape(text).replace(chr(10), "<br>")}</p>'


def contextual_prompt_chips(
    workspace: WorkspaceContext | None,
    character_name: str,
    *,
    beat_count: int | None = None,
    artwork_on: bool = False,
) -> tuple[str, list[tuple[str, str]]]:
    """Return ``(header_label, [(chip_label, prompt_text), ...])`` for the active workspace."""
    name = (character_name or "").strip()
    if not name or name == "New character":
        name = "my NPC"

    if workspace is not None and workspace.section == "story":
        if workspace.view_mode == "gallery" or not workspace.event_id:
            if workspace.milestone_hearts is not None:
                h_label = f"{workspace.milestone_hearts}-heart"
                header = f"Ideas · {h_label}"
            else:
                h_label = "special"
                header = "Ideas · Heart events"
            return header, [
                (
                    f"Design a {h_label} event",
                    f"Design a {h_label} heart event for {name} with triggers, cast staging, dialogue, and a memorable choice.",
                ),
                (
                    "Brainstorm 3 ideas",
                    f"Brainstorm 3 distinct {h_label} heart event ideas for {name} that fit their personality and valley life.",
                ),
                (
                    "Plan a 2–10 heart arc",
                    f"Plan a cohesive 2, 4, 6, 8, and 10 heart event arc for {name} that develops their story across milestones.",
                ),
            ]

        step = workspace.current_step or 1
        if step == 1:
            return "Ideas · Step 1", [
                (
                    "Draft from story notes",
                    f"Use this event's story notes to draft the scene, stage cast on walkable tiles, and write opening dialogue for {name}.",
                ),
                (
                    "Tune triggers & weather",
                    f"Suggest and update natural triggers, time window, season, and weather for this heart event with {name}.",
                ),
                (
                    "Add a private cutscene set",
                    f"Create a private cutscene map set for this heart event with {name} and assign it to the scene.",
                ),
            ]
        if step == 2:
            return "Ideas · Step 2", [
                (
                    "Stage cast on walkable tiles",
                    f"Check walkability with inspect_scene_map and stage {name} and the farmer on natural walkable tiles facing each other.",
                ),
                (
                    "Set music & lighting mood",
                    f"Set fitting Stardew Valley music, ambient lighting mood, and starting camera framing for this scene.",
                ),
                (
                    "Propose an event outfit",
                    f"Create a scene-specific event outfit for {name} and assign it to them on stage.",
                ),
            ]
        if step == 3:
            is_short = (
                beat_count <= 1
                if beat_count is not None
                else (workspace.selected_beat_index is None or workspace.selected_beat_index < 1)
            )
            if is_short:
                return "Ideas · Step 3", [
                    (
                        "Draft full dialogue & choice",
                        f"Draft natural dialogue for {name} in this scene with expressive portraits and a meaningful player choice.",
                    ),
                    (
                        "Add a 3-option quick reply",
                        f"Add a 3-option quick reply choice where {name} responds warmly, playfully, or thoughtfully to the farmer.",
                    ),
                ]
            return "Ideas · Step 3", [
                (
                    "Polish selected line",
                    f"Polish the currently selected dialogue line so {name}'s voice feels vivid and in-character.",
                ),
                (
                    "Add a branching choice here",
                    f"Add a branching choice right after the selected beat with two short, distinct story paths.",
                ),
                (
                    "Split into a new scene here",
                    f"Split this heart event into a new scene cut right after the selected beat to shift location or time.",
                ),
            ]
        if step == 4:
            return "Ideas · Step 4", [
                (
                    "Choreograph walks & emotes",
                    f"Check map walkability first, then choreograph walks, facings, and emotes across the beats in this scene.",
                ),
                (
                    "Create custom animation clip",
                    f"Create a reusable animation clip for {name} and attach it to the selected beat.",
                ),
                (
                    "Add camera pan",
                    f"Add a smooth camera pan or framing move to highlight the emotional peak of this scene.",
                ),
                (
                    "Add kiss moment",
                    f"Add a romantic kiss moment with proper facing and positioning for {name} and the farmer.",
                ),
            ]
        chips: list[tuple[str, str]] = []
        if workspace.readiness_count > 0:
            issue_word = "issue" if workspace.readiness_count == 1 else "issues"
            chips.append((
                f"Fix {workspace.readiness_count} readiness {issue_word}",
                f"Inspect this heart event's readiness issues and fix all {workspace.readiness_count} {issue_word} cleanly.",
            ))
        chips.extend([
            (
                "Write ending & rewards",
                f"Set a fitting ending behavior and aftermath rewards (friendship, mail, or item) for this heart event.",
            ),
            (
                "Draft post-event Story reaction",
                f"Write a follow-up Story reaction line for {name} to say after this heart event.",
            ),
            (
                "Review pacing before Ready",
                f"Inspect this full heart event and review its pacing, dialogue, and staging before I mark it ready.",
            ),
        ])
        return "Ideas · Step 5", chips

    section = workspace.section if workspace is not None else "overview"
    subtab = (workspace.subtab or "").strip() if workspace is not None else ""

    if section == "overview":
        return "Ideas · Overview", [
            (
                "Check what my NPC still needs",
                f"What does {name} still need before I can export?",
            ),
            (
                "Audit character voice",
                f"Run audit_character_voice for {name} and highlight voice gaps, missing coverage, or cross-tab links.",
            ),
            (
                "Plan a 2 to 10 heart arc",
                f"Plan a cohesive 2 to 10 heart story arc for {name} across heart events, mailbox letters, and valley life.",
            ),
        ]

    if section == "identity":
        if subtab == "social":
            return "Ideas · Social circle", [
                (
                    "Suggest town relationships",
                    f"Suggest fitting Stardew Valley town relationships for {name} based on their personality and daily life.",
                ),
                (
                    "Map FriendsAndFamily links",
                    f"Map {name}'s FriendsAndFamily links with natural Stardew gossip relation labels.",
                ),
                (
                    "Draft cross-NPC banter",
                    f"Draft dialogue lines where {name} mentions their friends and neighbors around the valley.",
                ),
            ]
        return "Ideas · About them", [
            (
                "Tighten bio & personality",
                f"Tighten {name}'s tagline, occupation, and bio so their personality shines clearly.",
            ),
            (
                "Suggest town relationships",
                f"Suggest fitting town relationships for {name}'s Social circle and FriendsAndFamily.",
            ),
            (
                "Check birthday & home tile",
                f"Review {name}'s birthday, home location, and romance settings for consistency.",
            ),
        ]

    if section == "dialogue":
        if subtab == "movies":
            return "Ideas · Movies", [
                (
                    "Set tastes for all 8 movies",
                    f"Set {name}'s tastes for all 8 Stardew Valley movies (love, like, dislike, or decline).",
                ),
                (
                    "Write movie reactions",
                    f"Write Before, During, and After movie screening reactions for {name} on their favorite and least favorite films.",
                ),
                (
                    "Pick theater snacks",
                    f"Pick loved, liked, and disliked movie theater concession snacks and flavor tags for {name}.",
                ),
            ]
        if subtab == "reactions":
            return "Ideas · Story reactions", [
                (
                    "Write post-event reactions",
                    f"Write Story reactions for {name} responding to their heart events and valley milestones.",
                ),
                (
                    "Add seasonal story chats",
                    f"Add seasonal or friendship-gated Story reaction lines for {name}.",
                ),
                (
                    "Audit character voice",
                    f"Run audit_character_voice focused on dialogue to check {name}'s voice consistency.",
                ),
            ]
        if subtab == "marriage":
            return "Ideas · Marriage", [
                (
                    "Write morning & evening lines",
                    f"Write warm morning and evening marriage dialogue lines for {name}.",
                ),
                (
                    "Add rainy-day spouse chats",
                    f"Write rainy-day and seasonal marriage dialogue lines for {name} at the farmhouse.",
                ),
                (
                    "Write engagement lines",
                    f"Draft {name}'s engagement dialogue after accepting the Mermaid's Pendant.",
                ),
            ]
        if subtab == "gift_reactions":
            return "Ideas · Gift reactions", [
                (
                    "Write all 5 gift taste replies",
                    f"Write in-character gift replies for all 5 tastes (Love, Like, Neutral, Dislike, Hate) for {name}.",
                ),
                (
                    "Add specific-item replies",
                    f"Write bespoke gift reactions for 3 items tied to {name}'s story or hobbies.",
                ),
                (
                    "Write birthday gift lines",
                    f"Write special birthday gift reactions for {name}.",
                ),
            ]
        return "Ideas · Everyday", [
            (
                "Write a week of everyday lines",
                f"Write an Introduction and everyday dialogue lines for Mon through Sun in {name}'s voice.",
            ),
            (
                "Add high-heart chats",
                f"Add warmer 6-heart and 8-heart everyday conversations for {name}.",
            ),
            (
                "Write rainy & seasonal lines",
                f"Write seasonal and rainy-day everyday dialogue lines for {name}.",
            ),
        ]

    if section == "schedule":
        if subtab == "festivals":
            return "Ideas · Festivals", [
                (
                    "Stage all seasonal festivals",
                    f"Check festival map walkability and stage {name} across seasonal Stardew Valley festivals.",
                ),
                (
                    "Write Year 1 & Year 2 festival lines",
                    f"Write distinct Year 1 and Year 2 festival dialogue lines (plus married lines) for {name}.",
                ),
                (
                    "Set Flower Dance & Winter Star",
                    f"Configure {name}'s Flower Dance and Feast of the Winter Star dialogue and preferences.",
                ),
            ]
        if subtab == "special":
            return "Ideas · Special days", [
                (
                    "Set Green Rain & Resort days",
                    f"Write Green Rain (Year 1, Year 2, day after) and Ginger Island Resort dialogue for {name}.",
                ),
                (
                    "Write spouse patio line",
                    f"Write {name}'s spouse patio dialogue for sunny mornings on the farm.",
                ),
                (
                    "Plan passive festival visits",
                    f"Plan {name}'s Night Market, Desert Festival, Trout Derby, or SquidFest schedule and lines.",
                ),
            ]
        return "Ideas · Daily routine", [
            (
                "Plan daily & rainy schedule",
                f"Plan a daily routine and a rainy-day schedule for {name} on walkable tiles.",
            ),
            (
                "Check stop walkability",
                f"Inspect {name}'s daily routine stops and verify every tile is walkable.",
            ),
            (
                "Add seasonal or marriage rules",
                f"Add a seasonal or post-marriage conditional schedule rule for {name}.",
            ),
        ]

    if section == "gifts":
        if subtab == "custom_items":
            third = (
                (
                    "Generate 16x16 item icon",
                    f"Generate a 16x16 custom_item icon for {name}'s signature item "
                    f'"{workspace.selected_custom_item_name}" (asset_id: {workspace.selected_custom_item_id}).',
                )
                if (
                    artwork_on
                    and workspace is not None
                    and workspace.selected_custom_item_id
                    and workspace.selected_custom_item_name
                )
                else (
                    "Wire item into Loved gifts",
                    f"Wire {name}'s signature item into their Loved gifts and write a bespoke gift reaction.",
                )
            )
            return "Ideas · Signature items", [
                (
                    "Design a signature 16x16 item",
                    f"Design a signature 16x16 custom item for {name} with tooltip description, price, and gift taste.",
                ),
                (
                    "Add a cozy cooking recipe",
                    f"Add a cozy cooking or crafting recipe for {name}'s signature item unlocked via mailbox letter.",
                ),
                third,
            ]
        return "Ideas · Gift tastes", [
            (
                "Assign balanced gift tastes",
                f"Assign balanced loved, liked, neutral, disliked, and hated Stardew gifts that fit {name}.",
            ),
            (
                "Write bespoke gift reactions",
                f"Write bespoke gift reactions for {name}'s favorite loved items.",
            ),
            (
                "Design a signature 16x16 item",
                f"Propose a custom 16x16 signature item that {name} would love.",
            ),
        ]

    if section == "letters":
        if subtab == "quests":
            return "Ideas · Quests", [
                (
                    "Design a cozy delivery quest",
                    f"Design a cozy ItemDelivery story quest for {name} with journal text, reward, and completion reply.",
                ),
                (
                    "Link quest to a mailbox letter",
                    f"Create a matching mailbox letter that starts {name}'s story quest cleanly.",
                ),
                (
                    "Polish quest thank-you line",
                    f"Polish the completion line {name} speaks when the farmer finishes their quest.",
                ),
            ]
        return "Ideas · Mailbox letters", [
            (
                "Draft a 3-heart recipe letter",
                f"Draft a warm 3-heart mailbox letter from {name} that encloses a recipe or cozy gift.",
            ),
            (
                "Write a warm friendship letter",
                f"Write an in-character friendship mailbox letter from {name} with fitting parchment and ink.",
            ),
            (
                "Write a married morning note",
                f"Write a sweet mailbox letter from {name} after marriage.",
            ),
        ]

    if section == "artwork":
        if artwork_on:
            appearance = subtab or "default"
            return "Ideas · Artwork", [
                (f"Generate {appearance} portrait", f"Generate a {appearance} portrait sheet for {name}."),
                (f"Generate {appearance} sprite", f"Generate a {appearance} sprite sheet for {name}."),
                ("Suggest seasonal outfits", f"Suggest cohesive seasonal and beach outfits for {name}."),
            ]
        return "Ideas · Artwork", [
            (
                "Review portrait & sprite prompts",
                f"Review {name}'s appearance and suggest detailed portrait and walking sprite art prompts.",
            ),
            (
                "Suggest seasonal outfits",
                f"Suggest cohesive seasonal and beach outfit palettes for {name}.",
            ),
        ]

    if section == "home":
        if artwork_on:
            return "Ideas · Home", [
                ("Generate room finishes", f"Generate matching pixel art wallpaper and flooring for {name}’s home."),
                ("Generate decorative furniture", f"Generate a decorative bookcase for {name}’s home."),
                ("Suggest room layout & decor", f"Suggest a cozy room layout and decor details for {name}’s home."),
            ]
        return "Ideas · Home", [
            (
                "Suggest room layout & decor",
                f"Suggest a cozy room layout and decor details for {name}'s home and spouse room.",
            ),
            (
                "Draft wallpaper & furniture ideas",
                f"Draft wallpaper, flooring, and decorative furniture ideas that fit {name}'s home.",
            ),
        ]

    if section == "export":
        if subtab == "playtest" and workspace is not None and workspace.smapi_error_count > 0:
            err_word = "error" if workspace.smapi_error_count == 1 else "errors"
            return "Ideas · Playtest", [
                (
                    f"Diagnose {workspace.smapi_error_count} SMAPI {err_word}",
                    f"Help me diagnose and fix the {workspace.smapi_error_count} SMAPI log {err_word} for {name}.",
                ),
                (
                    "Review readiness before playtest",
                    f"Run audit_character_voice and check_character to review {name}'s readiness before playtest.",
                ),
            ]
        return "Ideas · Play in Stardew", [
            (
                "Fix validation warnings",
                f"Run check_character for {name} and help fix any export blockers or warnings.",
            ),
            (
                "Review readiness before playtest",
                f"Run audit_character_voice and check_character to review {name}'s readiness before playtest.",
            ),
        ]

    prompts = _STARTER_PROMPTS.get(section, _STARTER_PROMPTS["overview"])
    chips = []
    for raw in prompts[:3]:
        full = raw.format(name=name)
        short = full.rstrip(".?!")
        if len(short) > 34:
            short = short[:31].rstrip() + "…"
        chips.append((short, full))
    return "Ideas", chips


def _receipt_href(receipt: dict) -> str:
    anchor = str(receipt.get("anchor") or "").strip()
    if anchor and parse_studio_anchor(anchor) is not None:
        return anchor
    if receipt.get("gift_record"):
        return "gift-record:" + quote(receipt["gift_record"], safe="")
    if receipt.get("gift_taste"):
        return "gift-taste:" + receipt["gift_taste"]
    if receipt.get("section") == "artwork":
        return f"appearance:{receipt.get('variant') or 'default'}"
    life_kind = receipt.get("life_kind") or _LIFE_TITLES.get(receipt.get("title", ""))
    if life_kind:
        return f"life:{life_kind}"
    if receipt.get("section") == "story" and receipt.get("hearts") is not None:
        event_id = receipt.get("event_id") or ""
        beat_id = receipt.get("beat_id") or ""
        if event_id and beat_id:
            return f"story:{receipt['hearts']}:{event_id}:{beat_id}"
        return f"story:{receipt['hearts']}:{event_id}" if event_id else f"story:{receipt['hearts']}"
    return f"section:{receipt['section']}"


def _receipt_action_link(href: str, text: str, *, primary: bool = False) -> str:
    color = COLORS["primary"] if primary else COLORS["gold_ink"]
    return (
        f'<a href="{html.escape(href, quote=True)}" '
        f'style="color:{color}; font-size:11px; font-weight:600; text-decoration:none;">'
        f'{html.escape(text)}</a>'
    )


def _receipt_html(receipt: dict, *, artwork_on: bool = False) -> str:
    href = html.escape(_receipt_href(receipt), quote=True)
    title = html.escape(str(receipt["title"]))
    detail = html.escape(str(receipt["detail"]))

    asset_kind = str(receipt.get("asset_kind") or "").strip()
    asset_id = str(receipt.get("asset_id") or "").strip()
    if asset_kind and asset_id:
        event_id = str(receipt.get("event_id") or "").strip() or None
        try:
            view_href = build_asset_anchor("asset", asset_kind, asset_id, event_id=event_id)
        except ValueError:
            view_href = _receipt_href(receipt)
        escaped_view = html.escape(view_href, quote=True)
        is_placeholder = bool(receipt.get("placeholder", False))
        actions: list[str] = []
        if is_placeholder:
            try:
                fix_href = build_asset_anchor("asset-fix", asset_kind, asset_id, event_id=event_id)
            except ValueError:
                fix_href = ""
            if asset_kind == "cutscene_map" and fix_href:
                actions.append(_receipt_action_link(fix_href, "Build set", primary=True))
                actions.append(_receipt_action_link(view_href, "View"))
            elif asset_kind == "clip" and fix_href:
                actions.append(_receipt_action_link(fix_href, "Paint frames", primary=True))
                actions.append(_receipt_action_link(view_href, "View"))
            elif asset_kind in ("outfit", "prop", "temp_actor") and fix_href:
                actions.append(_receipt_action_link(fix_href, "Paint", primary=True))
                if artwork_on and receipt.get("can_generate_art", True):
                    try:
                        gen_href = build_asset_anchor("asset-gen", asset_kind, asset_id, event_id=event_id)
                    except ValueError:
                        gen_href = ""
                    if gen_href:
                        actions.append(_receipt_action_link(gen_href, "Generate with AI", primary=True))
                actions.append(_receipt_action_link(view_href, "View"))
            else:
                actions.append(_receipt_action_link(view_href, "View →"))
        else:
            actions.append(_receipt_action_link(view_href, "View →"))
        action_bar = "&nbsp;&nbsp;&middot;&nbsp;&nbsp;".join(actions)
        return (
            f'<table width="100%" cellspacing="0" cellpadding="8" '
            f'style="margin-top:5px; margin-bottom:7px; background-color:{COLORS["gold_soft"]}; '
            f'border:1px solid {COLORS["gold_rule"]}; line-height:140%;">'
            f'<tr><td style="border:none;">'
            f'<span style="color:{COLORS["accent"]};">&#9670;</span> '
            f'<a href="{escaped_view}" style="color:{COLORS["link"]}; font-weight:600; text-decoration:none;">{title}</a> '
            f'<span style="color:{COLORS["muted"]};">&middot; {detail}</span>'
            f'<div style="margin-top:4px;">{action_bar}</div>'
            f'</td></tr></table>'
        )

    item_ref = str(receipt.get("item_slug") or receipt.get("item_id") or "").strip()
    if item_ref:
        try:
            view_href = build_studio_anchor("item", item_ref)
        except ValueError:
            view_href = _receipt_href(receipt)
        escaped_view = html.escape(view_href, quote=True)
        is_placeholder = bool(receipt.get("placeholder", False))
        actions = []
        if is_placeholder:
            try:
                paint_href = build_studio_anchor("item", item_ref, "paint")
            except ValueError:
                paint_href = ""
            if paint_href:
                actions.append(_receipt_action_link(paint_href, "Paint 16×16", primary=True))
            if artwork_on and receipt.get("can_generate_art", True):
                try:
                    gen_href = build_studio_anchor("item", item_ref, "gen")
                except ValueError:
                    gen_href = ""
                if gen_href:
                    actions.append(_receipt_action_link(gen_href, "Generate with AI", primary=True))
            actions.append(_receipt_action_link(view_href, "View"))
        else:
            actions.append(_receipt_action_link(view_href, "View →"))
        action_bar = "&nbsp;&nbsp;&middot;&nbsp;&nbsp;".join(actions)
        return (
            f'<table width="100%" cellspacing="0" cellpadding="8" '
            f'style="margin-top:5px; margin-bottom:7px; background-color:{COLORS["gold_soft"]}; '
            f'border:1px solid {COLORS["gold_rule"]}; line-height:140%;">'
            f'<tr><td style="border:none;">'
            f'<span style="color:{COLORS["accent"]};">&#9670;</span> '
            f'<a href="{escaped_view}" style="color:{COLORS["link"]}; font-weight:600; text-decoration:none;">{title}</a> '
            f'<span style="color:{COLORS["muted"]};">&middot; {detail}</span>'
            f'<div style="margin-top:4px;">{action_bar}</div>'
            f'</td></tr></table>'
        )

    parsed_story = parse_story_anchor(str(receipt.get("anchor") or ""))
    step_num = parsed_story.step if (parsed_story is not None and parsed_story.kind == "event") else receipt.get("step")
    if isinstance(step_num, int) and 1 <= step_num <= 5 and receipt.get("section") == "story":
        view_label = f"Step {step_num} · View →"
    else:
        view_label = "View →"
    return (
        f'<table width="100%" cellspacing="0" cellpadding="8" '
        f'style="margin-top:5px; margin-bottom:7px; background-color:{COLORS["gold_soft"]}; '
        f'border:1px solid {COLORS["gold_rule"]}; line-height:140%;">'
        f'<tr><td style="border:none;">'
        f'<span style="color:{COLORS["accent"]};">&#9670;</span> '
        f'<a href="{href}" style="color:{COLORS["link"]}; font-weight:600; text-decoration:none;">{title}</a> '
        f'<span style="color:{COLORS["muted"]};">&middot; {detail}</span> '
        f'<a href="{href}" style="color:{COLORS["gold_ink"]}; font-size:11px; font-weight:600; text-decoration:none;">'
        f'&nbsp;{html.escape(view_label)}</a>'
        f'</td></tr></table>'
    )


class _DesignerTitleBar(QFrame):

    def __init__(self, dock: QDockWidget):
        super().__init__(dock)
        self.setObjectName("designerTitleBar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 7, 8, 7)
        layout.setSpacing(7)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(craft_icons.sparkle_icon(15).pixmap(15, 15))
        icon_lbl.setFixedSize(16, 16)
        layout.addWidget(icon_lbl)
        layout.addWidget(label("AI designer", "sidebarName"))
        layout.addStretch(1)
        self.close_button = button("×", dock.close, "quiet")
        self.close_button.setFixedSize(26, 26)
        self.close_button.setToolTip("Close AI designer")
        self.close_button.setAccessibleName("Close AI designer")
        layout.addWidget(self.close_button)


class WindowDocumentPort(QObject):
    """Snapshot, workspace context, paths and apply on the GUI thread, whichever thread the session runs on."""

    _snapshot_requested = Signal(object)
    _apply_requested = Signal(object, object, object)
    _workspace_context_requested = Signal(object)
    _tool_context_paths_requested = Signal(object)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.retired = False
        self._snapshot_requested.connect(self._do_snapshot, Qt.ConnectionType.BlockingQueuedConnection)
        self._apply_requested.connect(self._do_apply, Qt.ConnectionType.BlockingQueuedConnection)
        self._workspace_context_requested.connect(self._do_workspace_context, Qt.ConnectionType.BlockingQueuedConnection)
        self._tool_context_paths_requested.connect(self._do_tool_context_paths, Qt.ConnectionType.BlockingQueuedConnection)

    def _on_gui_thread(self):
        return QThread.currentThread() == self.thread()

    def retire(self):
        """Another project is open now; whatever the running turn still wants to do must not land."""
        self.retired = True

    def _check_open(self):
        if self.retired:
            raise PortClosed(PORT_CLOSED_MESSAGE)

    def snapshot(self):
        self._check_open()
        if self._on_gui_thread():
            return self.window.project_snapshot()
        holder: dict = {}
        self._snapshot_requested.emit(holder)
        if holder.get("closed"):
            raise PortClosed(PORT_CLOSED_MESSAGE)
        if "error" in holder:
            raise holder["error"]
        return holder["document"]

    def workspace_context(self) -> WorkspaceContext | None:
        self._check_open()
        if self._on_gui_thread():
            getter = getattr(self.window, "workspace_context", None)
            return getter() if callable(getter) else None
        holder: dict = {}
        self._workspace_context_requested.emit(holder)
        if holder.get("closed"):
            raise PortClosed(PORT_CLOSED_MESSAGE)
        if "error" in holder:
            raise holder["error"]
        return holder.get("workspace")

    def tool_context_paths(self):
        self._check_open()
        if self._on_gui_thread():
            game_root_fn = getattr(self.window, "_connected_game_root", None)
            return (
                getattr(self.window, "project_file", None),
                game_root_fn() if callable(game_root_fn) else None,
            )
        holder: dict = {}
        self._tool_context_paths_requested.emit(holder)
        if holder.get("closed"):
            raise PortClosed(PORT_CLOSED_MESSAGE)
        if "error" in holder:
            raise holder["error"]
        return holder.get("paths", (None, None))

    def apply(self, document, receipt):
        self._check_open()
        if self._on_gui_thread():
            self.window.apply_designer_change(document, receipt)
            return
        holder: dict = {}
        self._apply_requested.emit(document, receipt, holder)
        if holder.get("closed"):
            raise PortClosed(PORT_CLOSED_MESSAGE)
        if "error" in holder:
            raise holder["error"]

    @Slot(object)
    def _do_snapshot(self, holder):
        if self.retired:
            holder["closed"] = True
            return
        try:
            holder["document"] = self.window.project_snapshot()
        except Exception as exc:
            holder["error"] = exc

    @Slot(object)
    def _do_workspace_context(self, holder):
        if self.retired:
            holder["closed"] = True
            return
        try:
            getter = getattr(self.window, "workspace_context", None)
            holder["workspace"] = getter() if callable(getter) else None
        except Exception as exc:
            holder["error"] = exc

    @Slot(object)
    def _do_tool_context_paths(self, holder):
        if self.retired:
            holder["closed"] = True
            return
        try:
            game_root_fn = getattr(self.window, "_connected_game_root", None)
            holder["paths"] = (
                getattr(self.window, "project_file", None),
                game_root_fn() if callable(game_root_fn) else None,
            )
        except Exception as exc:
            holder["error"] = exc

    @Slot(object, object, object)
    def _do_apply(self, document, receipt, holder=None):
        if self.retired:
            if holder is not None:
                holder["closed"] = True
                return
            raise PortClosed(PORT_CLOSED_MESSAGE)
        try:
            self.window.apply_designer_change(document, receipt)
        except Exception as exc:
            if holder is not None:
                holder["error"] = exc
                return
            raise


class DesignerTurn(QThread):
    """One conversation turn off the GUI thread; events come back as signals."""

    thinking = Signal(str)
    assistant_delta = Signal(str)
    assistant_reset = Signal()
    assistant_text = Signal(str)
    tool_start = Signal(str)
    artwork = Signal(object)
    receipt = Signal(object)
    notice = Signal(str)
    failed = Signal(str)

    def __init__(self, session, text, parent=None, *, cancel_token=None):
        super().__init__(parent)
        self.session = session
        self.text = text
        self.cancel_token = cancel_token

    def run(self):
        self.session.run_turn(self.text, self._relay, cancel_token=self.cancel_token)

    def _relay(self, kind, payload):
        if kind == "thinking":
            self.thinking.emit(str(payload or ""))
        elif kind == "assistant_delta":
            self.assistant_delta.emit(payload)
        elif kind == "assistant_reset":
            self.assistant_reset.emit()
        elif kind == "assistant":
            self.assistant_text.emit(payload)
        elif kind == "tool_start":
            self.tool_start.emit(payload)
        elif kind == "artwork":
            self.artwork.emit(payload)
        elif kind == "receipt":
            self.receipt.emit(payload)
        elif kind == "notice":
            self.notice.emit(payload)
        elif kind == "error":
            self.failed.emit(payload)


_STYLES = ("user", "assistant", "notice", "error")


class _ElidingBadgeLabel(QLabel):
    """Single-line provider badge that elides long model names cleanly while keeping full text accessible."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full_text = text
        self.setObjectName("badge")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(False)
        self.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        super().setText(text)

    def text(self) -> str:
        return self._full_text

    def displayed_text(self) -> str:
        return super().text()

    def setText(self, text: str) -> None:
        self._full_text = str(text or "")
        self._apply_elided()
        self.updateGeometry()

    def _apply_elided(self) -> None:
        avail = self.width()
        text_width = max(16, avail - 18) if avail > 0 else 0
        if text_width > 0:
            elided = self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight, text_width)
        else:
            elided = self._full_text
        super().setText(elided)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_elided()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_elided()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange, QEvent.Type.Polish):
            self._apply_elided()
            self.updateGeometry()

    def minimumSizeHint(self) -> QSize:
        fm = self.fontMetrics()
        min_w = min(fm.horizontalAdvance(self._full_text) + 24, 88)
        return QSize(max(44, min_w), max(22, fm.height() + 6))

    def sizeHint(self) -> QSize:
        fm = self.fontMetrics()
        return QSize(fm.horizontalAdvance(self._full_text) + 24, max(22, fm.height() + 6))


class _DesignerBody(QWidget):
    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(max(344, self.minimumSizeHint().width()), hint.height())


class _ChipFlowLayout(QLayout):
    """Scrollbar-free wrapping flow layout for compact AI quick prompt chips."""

    def __init__(self, parent=None, *, h_spacing: int = 6, v_spacing: int = 5):
        super().__init__(parent)
        self._items: list = []
        self._h_spacing = h_spacing
        self._v_spacing = v_spacing
        self.setContentsMargins(0, 2, 0, 2)

    def addItem(self, item):
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, max(1, width), 0), test_only=True)

    def setGeometry(self, rect: QRect):
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize(0, 0)
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x = effective.x()
        y = effective.y()
        line_height = 0
        avail_w = max(1, effective.width())

        for item in self._items:
            hint = item.sizeHint()
            item_w = min(hint.width(), avail_w) if effective.width() > 0 else hint.width()
            item_h = hint.height()
            next_x = x + item_w + self._h_spacing
            if x > effective.x() and next_x - self._h_spacing > effective.right() + 1:
                x = effective.x()
                y = y + line_height + self._v_spacing
                next_x = x + item_w + self._h_spacing
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), QSize(item_w, item_h)))
            x = next_x
            line_height = max(line_height, item_h)
        return y + line_height - rect.y() + margins.bottom()


class DesignerPanel(QDockWidget):
    def __init__(self, window, *, inline: bool = False):
        super().__init__("AI designer", window)
        self.window = window
        self.inline = inline
        self.session = None
        self.turn = None
        self.entries = []
        self._artwork_previews = {}
        self._preview = None
        self._was_visible = False
        self._welcome_hidden = False
        self._closing = False
        self._stopping = False
        self._last_prompt = ""
        self._retry_id = ""
        self._turn_had_progress = False
        self._chips_collapsed = False
        self._chip_buttons: list[QPushButton] = []
        self._chip_header_base = "Ideas"
        self._last_chip_signature: object = None
        self._thinking_started_at = 0.0
        self._thinking_seconds = 0
        self._thinking_timer = QTimer(self)
        self._thinking_timer.setInterval(1000)
        self._thinking_timer.timeout.connect(self._on_thinking_tick)
        self.setObjectName("designerPanel")
        self.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable | QDockWidget.DockWidgetFeature.DockWidgetMovable)
        self.setMinimumWidth(304)
        self.setTitleBarWidget(_DesignerTitleBar(self))

        body = _DesignerBody()
        body.setProperty("projectHistoryTransient", True)
        root = QVBoxLayout(body)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(0)

        self.pages = QStackedWidget()
        root.addWidget(self.pages, 1)

        self.onboarding_page = QWidget()
        onboarding = QVBoxLayout(self.onboarding_page)
        onboarding.setContentsMargins(0, 2, 0, 0)
        onboarding.setSpacing(12)

        self.setup_card = QFrame()
        self.setup_card.setObjectName("spotlightCard")
        card = QVBoxLayout(self.setup_card)
        card.setContentsMargins(14, 14, 14, 16)
        card.setSpacing(10)
        card.addWidget(label("Design a character together", "sectionTitle", True))
        self.default_model_badge = _ElidingBadgeLabel("")
        self.default_model_badge.setProperty("tone", "info")
        card.addWidget(self.default_model_badge, 0, Qt.AlignmentFlag.AlignLeft)
        card.addWidget(label(
            "Talk through who your character is, and the designer fills in their words, routine, gifts and "
            "heart events as ordinary edits you can undo. Choose Gemini, Claude, OpenAI, OpenRouter "
            "or a local server (llama.cpp / MLX). Gemini and OpenAI can also generate pixel art for "
            "characters and homes using the same key. Images may cost extra.",
            "muted", True,
        ))

        key_section = QVBoxLayout()
        key_section.setContentsMargins(0, 2, 0, 0)
        key_section.setSpacing(6)
        key_section.addWidget(label("Google Gemini API key", "fieldLabel"))
        quick_row = QHBoxLayout()
        quick_row.setContentsMargins(0, 0, 0, 0)
        quick_row.setSpacing(6)
        self.quick_google_key = QLineEdit()
        self.quick_google_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.quick_google_key.setPlaceholderText("AIza… or GEMINI_API_KEY")
        self.quick_google_key.setAccessibleName("Google Gemini API key")
        self.quick_google_key.setProperty("projectHistoryTransient", True)
        self.quick_google_key.returnPressed.connect(self._quick_connect_google)
        self.quick_google_key_toggle = button("Show", lambda: None, "quiet")
        self.quick_google_key_toggle.setCheckable(True)
        self.quick_google_key_toggle.setAccessibleName("Show or hide Google Gemini API key")
        self.quick_google_key_toggle.toggled.connect(self._toggle_quick_key)
        quick_row.addWidget(self.quick_google_key, 1)
        quick_row.addWidget(self.quick_google_key_toggle)
        key_section.addLayout(quick_row)
        card.addLayout(key_section)

        self.setup_error = label("", "notice", True)
        self.setup_error.setProperty("tone", "error")
        self.setup_error.hide()
        card.addWidget(self.setup_error)

        self.quick_connect_button = button("Connect Gemini", self._quick_connect_google, "primary")
        card.addWidget(self.quick_connect_button)
        self.setup_button = button("Set up AI designer…", self.open_setup)
        card.addWidget(self.setup_button)
        onboarding.addWidget(self.setup_card)
        onboarding.addStretch(1)
        self.pages.addWidget(self.onboarding_page)

        self.chat_page = QWidget()
        chat = QVBoxLayout(self.chat_page)
        chat.setContentsMargins(0, 0, 0, 0)
        chat.setSpacing(8)

        header_box = QVBoxLayout()
        header_box.setContentsMargins(0, 0, 0, 0)
        header_box.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
        self.provider_badge = _ElidingBadgeLabel("")
        self.provider_badge.setProperty("tone", "info")
        header.addWidget(self.provider_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addStretch(1)
        self.settings_button = button("Settings", self.open_setup, "quiet")
        self.settings_button.setAccessibleName("AI designer settings")
        header.addWidget(self.settings_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.new_button = button("New chat", self.new_conversation, "quiet")
        self.new_button.setAccessibleName("New conversation")
        header.addWidget(self.new_button, 0, Qt.AlignmentFlag.AlignVCenter)
        header_box.addLayout(header)

        self.thinking_bar = QWidget()
        thinking_row = QHBoxLayout(self.thinking_bar)
        thinking_row.setContentsMargins(0, 0, 0, 0)
        thinking_row.setSpacing(6)
        self.thinking_caption = label("Thinking", "muted")
        thinking_row.addWidget(self.thinking_caption, 0, Qt.AlignmentFlag.AlignVCenter)
        self.thinking_combo = QComboBox()
        self.thinking_combo.setToolTip("Auto lets the model choose. Switching effort keeps the chat history.")
        self.thinking_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.thinking_combo.setProperty("projectHistoryTransient", True)
        self.thinking_combo.currentIndexChanged.connect(self._thinking_level_changed)
        thinking_row.addWidget(self.thinking_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        thinking_row.addStretch(1)
        self.thinking_bar.hide()
        header_box.addWidget(self.thinking_bar)
        self.image_controls = ImageControls()
        self.image_controls.changed.connect(self._image_settings_changed)
        header_box.addWidget(self.image_controls)
        chat.addLayout(header_box)

        self.transcript = QTextBrowser()
        self.transcript.setOpenLinks(False)
        self.transcript.setOpenExternalLinks(False)
        self.transcript.setAccessibleName("AI designer conversation")
        self.transcript.document().setDocumentMargin(10)
        self.transcript.document().setDefaultStyleSheet(
            f"body {{ color: {COLORS['text']}; line-height: 140%; }}"
            f"p {{ line-height: 140%; }}"
            f"a {{ color: {COLORS['link']}; font-weight: 600; text-decoration: none; }}"
        )
        self.transcript.anchorClicked.connect(self._anchor_clicked)
        chat.addWidget(self.transcript, 1)

        self.status = label("", "muted")
        chat.addWidget(self.status)

        self.chip_strip = QWidget()
        self.chip_strip.setObjectName("quickPromptStrip")
        self.chip_strip.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        chip_strip_layout = QVBoxLayout(self.chip_strip)
        chip_strip_layout.setContentsMargins(0, 0, 0, 0)
        chip_strip_layout.setSpacing(4)

        chip_header_row = QHBoxLayout()
        chip_header_row.setContentsMargins(0, 0, 0, 0)
        chip_header_row.setSpacing(4)
        self.chip_toggle = button("Ideas ▾", self._toggle_chips, "quiet")
        self.chip_toggle.setAccessibleName("Toggle quick prompt ideas")
        self.chip_toggle.setToolTip("Show or collapse contextual quick prompt ideas")
        self.chip_toggle.setStyleSheet(
            f"QPushButton {{ border-image: none; color: {COLORS['muted']}; font-size: 11px; font-weight: 600; "
            f"padding: 1px 4px; min-height: 18px; min-width: 0px; border: none; background: transparent; }}"
            f"QPushButton:hover {{ color: {COLORS['text']}; }}"
        )
        chip_header_row.addWidget(self.chip_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        chip_header_row.addStretch(1)
        chip_strip_layout.addLayout(chip_header_row)

        self.chip_container = QWidget()
        self.chip_container.setObjectName("quickPromptChipWrap")
        self.chip_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.chip_container.setStyleSheet("QWidget#quickPromptChipWrap { background: transparent; border: none; }")
        self.chip_layout = _ChipFlowLayout(self.chip_container, h_spacing=5, v_spacing=4)
        self.chip_scroll = self.chip_container
        chip_strip_layout.addWidget(self.chip_container)
        self.chip_strip.hide()
        chat.addWidget(self.chip_strip)

        self.input = QPlainTextEdit()
        self.input.setAccessibleName("Message to the AI designer")
        self.input.setToolTip("Enter to send · Shift+Enter for a new line")
        self.input.setAccessibleDescription(self.input.toolTip())
        self.input.setFixedHeight(84)
        self.input.setProperty("projectHistoryTransient", True)
        self.input.installEventFilter(self)
        chat.addWidget(self.input)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        self.use_idea_button = button("Use idea · Tab", self._use_starter, "quiet")
        self.use_idea_button.setToolTip("Insert this idea to edit before sending")
        actions.addWidget(self.use_idea_button)
        actions.addStretch(1)
        self.stop_button = button("Stop", self.stop, "danger")
        self.stop_button.setEnabled(False)
        self.stop_button.hide()
        actions.addWidget(self.stop_button)
        self.send_button = button("Send", self.send, "primary")
        actions.addWidget(self.send_button)
        chat.addLayout(actions)
        self.pages.addWidget(self.chat_page)

        self._starter_timer = QTimer(self)
        self._starter_timer.setInterval(8000)
        self._starter_timer.timeout.connect(self._advance_starter)
        self.visibilityChanged.connect(self._starter_visibility_changed)
        self.input.textChanged.connect(self._sync_starters)
        self.window.identity.fields["name"].textChanged.connect(self._sync_starters)
        for pages in (
            getattr(self.window, "stack", None),
            getattr(self.window, "dialogue_tabs", None),
            getattr(getattr(self.window, "letters", None), "tabs", None),
            getattr(getattr(self.window, "artwork", None), "appearance_tabs", None),
        ):
            if pages is not None and hasattr(pages, "currentChanged"):
                pages.currentChanged.connect(self.refresh_workspace_context)

        self.setWidget(body)
        self.refresh_from_settings()

    def _toggle_quick_key(self, checked: bool):
        self.quick_google_key.setEchoMode(
            QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        )
        self.quick_google_key_toggle.setText("Hide" if checked else "Show")

    def _quick_connect_google(self):
        entered = self.quick_google_key.text().strip()
        if not entered and not detected_google_env_var():
            self.setup_error.setText(MISSING_GOOGLE_KEY)
            self.setup_error.show()
            self.quick_google_key.setFocus()
            return
        values = load_designer_config().as_mapping()
        values.update({
            "designer/provider": "google",
            "designer/google_model": values.get("designer/google_model") or GOOGLE_DEFAULT_MODEL,
            "designer/google_thinking_level": values.get("designer/google_thinking_level") or GOOGLE_DEFAULT_THINKING_LEVEL,
            "designer/google_api_key": entered,
        })
        save_designer_config(values)
        self.quick_google_key.clear()
        self.refresh_from_settings()

    def _sync_thinking_combo_width(self):
        fm = self.thinking_combo.fontMetrics()
        widest = max((fm.horizontalAdvance(self.thinking_combo.itemText(i))
                      for i in range(self.thinking_combo.count())), default=0)
        self.thinking_combo.setMinimumWidth(max(102, widest + 48))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange, QEvent.Type.ApplicationFontChange):
            if hasattr(self, "thinking_combo"):
                self._sync_thinking_combo_width()

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(max(self.minimumWidth(), min(360, max(344, hint.width()))), hint.height())

    def _start_thinking_timer(self):
        if not self._thinking_timer.isActive():
            self._thinking_started_at = time.monotonic()
            self._thinking_seconds = 0
            self._thinking_timer.start()

    def _stop_thinking_timer(self):
        if self._thinking_timer.isActive():
            self._thinking_timer.stop()
        self._thinking_seconds = 0

    def _on_thinking_tick(self):
        if self._stopping or self.session is None:
            self._stop_thinking_timer()
            return
        elapsed = max(self._thinking_seconds + 1, int(time.monotonic() - self._thinking_started_at))
        self._thinking_seconds = elapsed
        self.status.setText(self._thinking_status_text(elapsed))

    def _retire_active_turn(self):
        self._retry_id = ""
        self._stop_thinking_timer()
        if self._preview is not None:
            self._preview_settle(keep=False)
        if self.turn is not None:
            self.turn.retired = True
        if self.session is not None:
            self.session.cancel()
            self.session.port.retire()
        self._stopping = False
        self.stop_button.setEnabled(False)

    def _starter_visibility_changed(self, visible):
        if visible:
            self._sync_starters()
        else:
            self._starter_timer.stop()

    def is_artwork_enabled(self) -> bool:
        return bool(self.session is not None and artwork_enabled(self.session.provider))

    def _sync_story_artwork_enabled(self) -> None:
        sync_fn = getattr(self.window, "sync_artwork_enabled", None)
        if callable(sync_fn):
            sync_fn()
            return
        enabled = self.is_artwork_enabled()
        story = getattr(self.window, "story", None)
        if story is not None and hasattr(story, "set_artwork_enabled"):
            story.set_artwork_enabled(enabled)
        gifts = getattr(self.window, "gifts", None)
        if gifts is not None and hasattr(gifts, "set_artwork_enabled"):
            gifts.set_artwork_enabled(enabled)

    def _toggle_chips(self):
        self._chips_collapsed = not self._chips_collapsed
        self._update_chip_toggle_text()
        self.chip_scroll.setVisible(not self._chips_collapsed)

    def _update_chip_toggle_text(self):
        arrow = "▸" if self._chips_collapsed else "▾"
        self.chip_toggle.setText(f"{self._chip_header_base.replace('&', '&&')} {arrow}")
        self.chip_toggle.setAccessibleName(f"{self._chip_header_base} {arrow}")

    def _on_chip_clicked(self, prompt_text: str):
        shift_held = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
        if shift_held and self.session is not None and self.turn is None:
            self.send(prompt_text)
        else:
            self.seed_prompt(prompt_text)

    def _active_story_beat_count(self) -> int | None:
        story = getattr(self.window, "story", None)
        if story is None or not hasattr(story, "current_event"):
            return None
        ev = story.current_event()
        if ev is None or not getattr(ev, "scenes", None):
            return None
        cut_idx = getattr(story, "_selected_cut", 0)
        if not isinstance(cut_idx, int) or not 0 <= cut_idx < len(ev.scenes):
            cut_idx = 0
        return len(ev.scenes[cut_idx].beats)

    def _sync_quick_chips(self):
        can_show = (
            self.session is not None
            and self.turn is None
            and self.input.document().isEmpty()
        )
        if not can_show:
            self.chip_strip.hide()
            return

        workspace = self.window.workspace_context() if hasattr(self.window, "workspace_context") else None
        name = self.window.identity.fields["name"].text().strip()
        beat_count = self._active_story_beat_count() if (workspace is not None and workspace.section == "story") else None
        header, chips = contextual_prompt_chips(
            workspace,
            name,
            beat_count=beat_count,
            artwork_on=self.is_artwork_enabled(),
        )
        if not chips:
            self.chip_strip.hide()
            return

        signature = (header, tuple(chips))
        if signature != self._last_chip_signature:
            self._last_chip_signature = signature
            self._chip_header_base = header
            for btn in self._chip_buttons:
                self.chip_layout.removeWidget(btn)
                btn.hide()
                btn.setParent(None)
                btn.deleteLater()
            self._chip_buttons.clear()
            pill_style = (
                f"QPushButton#quickPromptChip {{ border-image: none; background: {COLORS['highlight']}; "
                f"color: {COLORS['text']}; border: 1px solid {COLORS['rule']}; border-radius: 11px; "
                f"padding: 2px 9px; font-size: 11px; font-weight: 500; min-height: 18px; min-width: 0px; }}"
                f"QPushButton#quickPromptChip:hover {{ border-image: none; background: {COLORS['hover']}; "
                f"border-color: {COLORS['gold_rule']}; }}"
                f"QPushButton#quickPromptChip:pressed {{ border-image: none; background: {COLORS['pressed']}; }}"
            )
            for chip_label, prompt_text in chips:
                btn = QPushButton(chip_label.replace("&", "&&"))
                btn.setObjectName("quickPromptChip")
                btn.setAccessibleName(chip_label)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setProperty("projectHistoryTransient", True)
                btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
                btn.setToolTip(f"{prompt_text}\n\nClick to insert · Shift+Click to send immediately")
                btn.setStyleSheet(pill_style)
                btn.clicked.connect(lambda _checked=False, text=prompt_text: self._on_chip_clicked(text))
                self.chip_layout.addWidget(btn)
                self._chip_buttons.append(btn)
            self.chip_layout.invalidate()
            self.chip_container.updateGeometry()
            self.chip_strip.updateGeometry()

        self._update_chip_toggle_text()
        self.chip_scroll.setVisible(not self._chips_collapsed)
        self.chip_strip.show()

    def refresh_workspace_context(self, *_args):
        """Sync step-aware quick prompt chips and placeholder starters with live workspace state."""
        self._sync_starters()

    def _sync_starters(self):
        self._starter_timer.stop()
        self._sync_quick_chips()
        if not self.input.document().isEmpty():
            self.use_idea_button.hide()
            return
        if self.session is None or self.turn is not None or self._last_prompt:
            self.use_idea_button.hide()
            self.input.setPlaceholderText("Ask a follow-up…")
            return

        page = self.window.stack.currentWidget()
        section = next((key for key, widget in self.window.section_pages.items() if widget is page), "overview")
        if section == "identity":
            identity = getattr(self.window, "identity", None)
            if identity is not None and hasattr(identity, "active_subtab") and identity.active_subtab() == "social":
                section = "social"
        elif section == "dialogue":
            section = {
                1: "reactions",
                2: "marriage",
                3: "gift_reactions",
                4: "movies",
            }.get(self.window.dialogue_tabs.currentIndex(), section)
        elif section == "schedule":
            routine = getattr(self.window, "routine", None)
            routine_mode = routine.mode() if (routine is not None and hasattr(routine, "mode")) else "daily"
            if routine_mode in ("festivals", "special"):
                section = routine_mode
        elif section == "gifts":
            gifts = getattr(self.window, "gifts", None)
            if gifts is not None and hasattr(gifts, "active_subtab") and gifts.active_subtab() == "custom_items":
                section = "custom_items"
        elif section == "letters":
            letters = getattr(self.window, "letters", None)
            if letters is not None and hasattr(letters, "active_subtab"):
                section = letters.active_subtab() or "mail"
        name = self.window.identity.fields["name"].text().strip()
        if name == "New character":
            name = ""
        prompts = _STARTER_PROMPTS.get(section, _STARTER_PROMPTS["overview"])
        if section == "artwork" and artwork_enabled(self.session.provider):
            appearance = self.window.artwork.variant or "default"
            prompts = (f"Generate a {appearance} portrait sheet for {{name}}.",
                       f"Generate a {appearance} sprite sheet for {{name}}.", *prompts)
        elif section == "home" and artwork_enabled(self.session.provider):
            prompts = ("Generate matching pixel art wallpaper and flooring for {name}’s home.",
                       "Generate a decorative bookcase for {name}’s home.", *prompts)
        if name and section == "overview":
            prompts = prompts[1:]
        self._starters = cycle(prompt.format(name=name or "my NPC") for prompt in prompts)
        self.use_idea_button.show()
        self._advance_starter()
        if self.input.isVisible():
            self._starter_timer.start()

    def _advance_starter(self):
        self.input.setPlaceholderText(next(self._starters))

    def _use_starter(self):
        if self.use_idea_button.isHidden() or not self.input.document().isEmpty():
            return
        self.input.insertPlainText(self.input.placeholderText())
        self.input.setFocus()

    def _set_running(self, running: bool):
        self.image_controls.setEnabled(not running and self.turn is None)
        self.status.setVisible(running)
        self.send_button.setVisible(not running)
        self.stop_button.setVisible(running)
        self.stop_button.setEnabled(running)
        self.send_button.setEnabled(not running and self.session is not None and self.turn is None)

    def _thinking_status_text(self, elapsed: int = 0) -> str:
        provider = self.session.provider if self.session is not None else None
        level = getattr(provider, "thinking_level", "")
        short = level_label(level) if level and level != AUTO else ""
        base = f"Thinking deeply ({short})" if short else "Thinking"
        if elapsed >= 1:
            return f"{base} · {elapsed}s…"
        return f"{base}…"

    def _sync_provider_header(self):
        provider = self.session.provider if self.session is not None else None
        self.image_controls.sync(provider)
        self._sync_story_artwork_enabled()
        name = getattr(provider, "provider_id", "")
        title = PROVIDER_TITLES.get(name, "")
        badge = provider.label if provider else ""
        self.provider_badge.setText(badge)
        self.provider_badge.setToolTip(f"{title} · {badge}" if title else badge)
        levels = getattr(provider, "thinking_options", None) or fallback_options(name, getattr(provider, "model", ""))
        self.thinking_bar.setVisible(len(levels) > 1)
        if len(levels) <= 1:
            return
        caption = "Thinking" if name == "google" else "Reasoning"
        self.thinking_caption.setText(caption)
        self.thinking_combo.setAccessibleName(f"{title} {caption.lower()} level")
        with QSignalBlocker(self.thinking_combo):
            self.thinking_combo.clear()
            for level in levels:
                self.thinking_combo.addItem(level_label(level), level)
            self.thinking_combo.setCurrentIndex(max(0, self.thinking_combo.findData(provider.thinking_level)))
        self._sync_thinking_combo_width()
        self.thinking_combo.setEnabled(self.turn is None)

    def _image_settings_changed(self, model: str, effort: str):
        if self.session is None or self.turn is not None:
            return
        provider = self.session.provider
        provider.image_model = model
        provider.image_effort = effort
        values = load_designer_config().as_mapping()
        prefix = f"designer/{provider.provider_id}_image_"
        values[prefix + "model"] = model or "off"
        values[prefix + "effort"] = effort
        save_designer_config(values)
        self.image_controls.sync(provider)
        self._sync_story_artwork_enabled()
        self._sync_starters()

    def _thinking_level_changed(self, _index: int):
        if self.session is None or self.turn is not None or self.thinking_bar.isHidden():
            return
        provider = self.session.provider
        level = self.thinking_combo.currentData()
        if not level or level == provider.thinking_level:
            return
        provider.thinking_level = level
        values = load_designer_config().as_mapping()
        values[f"designer/{provider.provider_id}_thinking_level"] = level
        save_designer_config(values)
        self._sync_provider_header()
        self.status.setText(provider.label)
        self._append("notice", f"{self.thinking_caption.text()} set to {level_label(level)}")

    def _attach_provider(self, provider):
        self.session = DesignerSession(provider, WindowDocumentPort(self.window))
        self.setup_card.hide()
        self.setup_error.hide()
        self.pages.setCurrentWidget(self.chat_page)
        self._sync_provider_header()
        self._set_chat_enabled(self.turn is None)
        self._set_running(False)
        self.status.setText(provider.label)
        self._append("notice", f"Now chatting with {provider.label}", force_scroll=True)
        self._sync_starters()

    def refresh_from_settings(self):
        config = load_designer_config()
        try:
            provider = make_provider(config)
        except ProviderError as exc:
            self._retire_active_turn()
            self.session = None
            self.pages.setCurrentWidget(self.onboarding_page)
            self.setup_card.show()
            model = "Gemini 4 Neon" if config.google_model == GOOGLE_DEFAULT_MODEL else config.google_model
            self.default_model_badge.setText(f"Quick start · {model}")
            self.default_model_badge.setToolTip(config.google_model)
            env_var = detected_google_env_var()
            self.quick_connect_button.setText(f"Enable Gemini ({env_var})" if env_var else "Connect Gemini")
            message = "" if exc.kind == "not_configured" else exc.message
            self.setup_error.setText(message)
            self.setup_error.setVisible(bool(message))
            self.status.setText(message)
            self._set_chat_enabled(False)
            self._set_running(False)
            self._sync_story_artwork_enabled()
            self._sync_starters()
            return
        # A catalog refresh or effort change alone must not discard the conversation.
        current = self.session.provider if self.session else None
        if (self.turn is None and type(current) is type(provider)
                and current.model == provider.model and current.api_key == provider.api_key
                and getattr(current, "base_url", None) == getattr(provider, "base_url", None)):
            self.session.provider = provider
            self._sync_provider_header()
            self._sync_starters()
            self.status.setText(provider.label)
            return
        self.set_provider(provider)

    def set_provider(self, provider):
        self._retire_active_turn()
        self._attach_provider(provider)

    def _set_chat_enabled(self, enabled):
        self.input.setEnabled(enabled)
        self.send_button.setEnabled(enabled)
        self.new_button.setEnabled(enabled)
        self.thinking_combo.setEnabled(enabled and not self.thinking_bar.isHidden())

    def open_setup(self):
        dialog = DesignerSetupDialog(self.window, load_designer_config())
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                save_designer_config(dialog.values())
                self.refresh_from_settings()
        finally:
            dialog.deleteLater()

    def send(self, text=None):
        if self.session is None or self.turn is not None:
            return
        if isinstance(text, ArtworkRequest):
            message = f"Regenerate the {text.title.lower()}."
        else:
            text = (text if isinstance(text, str) else self.input.toPlainText()).strip()
            if not text:
                return
            self.input.clear()
            self._last_prompt = text
            message = text
        self._retry_id = ""
        self._turn_had_progress = False
        self._stopping = False
        self._append("user", message, force_scroll=True)
        self._sync_starters()
        self._set_running(True)
        self.thinking_combo.setEnabled(False)
        if getattr(self.session.provider, "supports_thinking_events", False):
            self._start_thinking_timer()
            self.status.setText(self._thinking_status_text(0))
        else:
            self._stop_thinking_timer()
            self.status.setText("Writing…")
        if self.inline:
            try:
                self.session.run_turn(text, self._event)
            finally:
                self._finished()
            return
        cancel_token = self.session.begin_turn()
        turn = DesignerTurn(self.session, text, self, cancel_token=cancel_token)
        turn.retired = False
        turn.thinking.connect(lambda text, turn=turn: self._turn_event(turn, "thinking", text))
        turn.assistant_delta.connect(lambda text, turn=turn: self._turn_event(turn, "assistant_delta", text))
        turn.assistant_reset.connect(lambda turn=turn: self._turn_event(turn, "assistant_reset", ""))
        turn.assistant_text.connect(lambda text, turn=turn: self._turn_event(turn, "assistant", text))
        turn.tool_start.connect(lambda name, turn=turn: self._turn_event(turn, "tool_start", name))
        turn.artwork.connect(lambda preview, turn=turn: self._turn_event(turn, "artwork", preview))
        turn.receipt.connect(lambda receipt, turn=turn: self._turn_event(turn, "receipt", receipt))
        turn.notice.connect(lambda text, turn=turn: self._turn_event(turn, "notice", text))
        turn.failed.connect(lambda text, turn=turn: self._turn_event(turn, "error", text))
        turn.finished.connect(lambda turn=turn: self._finished(turn))
        self.turn = turn
        turn.start()

    def _turn_event(self, turn, kind, payload):
        if not getattr(turn, "retired", False):
            self._event(kind, payload)

    def _event(self, kind, payload):
        if kind == "thinking":
            if not self._stopping:
                self._start_thinking_timer()
                self.status.setText(self._thinking_status_text(self._thinking_seconds))
            return
        if kind == "assistant_reset":
            if self._preview is not None:
                self._preview_settle(keep=False)
            return
        if kind == "assistant_delta":
            self._turn_had_progress = True
            self._stop_thinking_timer()
            if not self._stopping:
                self.status.setText("Writing…")
            self._preview_grow(payload)
            return
        if kind == "tool_start":
            self._turn_had_progress = True
            self._stop_thinking_timer()
            if self._preview is not None:
                self._preview_settle(keep=False)
            if not self._stopping:
                self.status.setText(TOOL_ACTIVITY.get(payload, "Working…"))
            return
        self._stop_thinking_timer()
        if self._preview is not None:
            self._preview_settle(keep=kind == "error")
        if kind == "artwork":
            if not self._stopping and payload.character_id == self.window.document["character"]["id"]:
                key = uuid.uuid4().hex
                follow = self._is_near_bottom()
                self._artwork_previews[key] = payload
                asset_name = resolve_artwork_asset_name(self.window.document, payload.request)
                self.entries.append(("artwork", payload.request.title))
                insert_preview(self.transcript, key, payload, asset_name=asset_name)
                if follow:
                    self._scroll_to_bottom(force=True)
        elif kind == "receipt":
            self._turn_had_progress = True
            self._append_receipt(payload)
        elif kind in _STYLES:
            if kind == "assistant":
                self._turn_had_progress = True
            self._append(kind, payload)
            if kind == "error":
                err_kind = getattr(self.session, "last_error_kind", "") if self.session is not None else ""
                if (
                    not self._turn_had_progress
                    and err_kind in ("auth", "offline", "not_running")
                    and self._last_prompt
                    and not self.input.toPlainText().strip()
                ):
                    self.input.setPlainText(self._last_prompt)

    def _finished(self, turn=None):
        is_current = turn is None or turn is self.turn
        was_retired = getattr(turn, "retired", False) if turn is not None else False
        if turn is not None:
            turn.deleteLater()
            if turn is self.turn:
                self.turn = None
        elif self.turn is not None:
            self.turn.deleteLater()
            self.turn = None
        if not is_current:
            return
        self._stop_thinking_timer()
        self._closing = False
        self._stopping = False
        if not was_retired and self._preview is not None:
            self._preview_settle(keep=False)
        self._set_chat_enabled(self.session is not None)
        self._set_running(False)
        self.status.setText(self.session.provider.label if self.session is not None else "")
        self._sync_starters()

    def stop(self):
        self._stop_thinking_timer()
        if self.session is not None:
            self.session.cancel()
        if self.turn is not None:
            self._stopping = True
            self.status.setText("Stopping…")
        self.stop_button.setEnabled(False)

    def new_conversation(self):
        """Forget the conversation so far and start afresh with the same provider; a running turn is stopped first."""
        if self.session is None:
            return
        provider = self.session.provider
        self._retire_active_turn()
        self.transcript.clear()
        self._artwork_previews.clear()
        self.entries = []
        self._preview = None
        self._last_prompt = ""
        self.input.clear()
        self._attach_provider(provider)
        if self.turn is not None:
            self._set_chat_enabled(False)

    def reset_for_project(self):
        self.input.clear()
        if self.session is None and self._artwork_previews:
            self._artwork_previews.clear()
            self.transcript.clear()
            self.entries = []
            self._last_prompt = ""
        if self.session is None or (self.turn is None and len(self.entries) <= 1):
            return
        self.new_conversation()

    def finish_then(self, callback) -> bool:
        """Stop the running turn and call back once its worker has ended. False when nothing is running."""
        if self.turn is None:
            self._closing = False
            return False
        self.stop()
        if not self._closing:
            self._closing = True

            def _after_turn():
                self._closing = False
                callback()

            self.turn.finished.connect(_after_turn)
        return True

    def eventFilter(self, watched, event):
        if watched is self.input and event.type() == QEvent.Type.KeyPress:
            if (event.key() == Qt.Key.Key_Tab and not event.modifiers()
                    and not self.use_idea_button.isHidden()):
                self._use_starter()
                return True
            if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                    and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                if self.session is not None and self.turn is None:
                    self.send()
                    return True
            elif event.key() == Qt.Key.Key_Escape and self.turn is not None:
                self.stop()
                return True
        return super().eventFilter(watched, event)

    def _is_near_bottom(self, threshold: int = 48) -> bool:
        bar = self.transcript.verticalScrollBar()
        return (bar.maximum() - bar.value()) <= threshold

    def _scroll_to_bottom(self, force: bool = False):
        bar = self.transcript.verticalScrollBar()
        if force or (bar.maximum() - bar.value()) <= 48:
            bar.setValue(bar.maximum())

    def _append(self, kind, text, *, force_scroll: bool = False):
        if kind == "assistant":
            text = strip_think_tags(text)
            if not text.strip():
                return
        follow = force_scroll or self._is_near_bottom()
        self.entries.append((kind, text))
        # A later failure must never offer to repeat paid calls or project edits.
        if kind == "error" and not self._turn_had_progress:
            self._retry_id = uuid.uuid4().hex
        self.transcript.append(_message_html(kind, text, retry_id=self._retry_id))
        if follow:
            self._scroll_to_bottom(force=True)

    def _preview_grow(self, fragment):
        """Show the designer's words as they arrive, in a paragraph that only exists until the reply settles."""
        follow = self._is_near_bottom()
        if self._preview is None:
            if not fragment.strip():
                return
            self.transcript.append(
                f'<p style="color:{COLORS["text"]}; line-height:140%; margin-top:6px; margin-bottom:10px;">'
                f'{html.escape(fragment).replace(chr(10), "<br>")}</p>'
            )
            self._preview = [self.transcript.document().lastBlock().position(), [fragment]]
        else:
            self._preview[1].append(fragment)
            cursor = QTextCursor(self.transcript.document())
            cursor.movePosition(QTextCursor.MoveOperation.End)
            cursor.insertText(fragment)
        if follow:
            self._scroll_to_bottom(force=True)

    def _preview_settle(self, keep):
        """Take the live paragraph down; with ``keep`` its words stay as an ordinary entry."""
        if self._preview is None:
            return
        start, fragments = self._preview
        self._preview = None
        cursor = QTextCursor(self.transcript.document())
        cursor.setPosition(max(start - 1, 0))
        cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        if keep:
            cleaned = strip_think_tags("".join(fragments))
            if cleaned.strip():
                self._append("assistant", cleaned)

    def _append_receipt(self, receipt):
        follow = self._is_near_bottom()
        self.entries.append(("receipt", f"{receipt['title']} · {receipt['detail']}"))
        self.transcript.append(_receipt_html(receipt, artwork_on=self.is_artwork_enabled()))
        if follow:
            self._scroll_to_bottom(force=True)

    def _artwork_action(self, target: str):
        action, _, key = target.partition(":")
        preview = self._artwork_previews.get(key)
        if not preview or preview.character_id != self.window.document["character"]["id"]:
            return
        if self.turn is not None:
            self.status.setText("Finish or stop this reply to use the preview.")
            return
        if action == "edit":
            request = preview.request
            if self.input.toPlainText().strip():
                self._append("notice", "Send or clear the current draft before editing this prompt.")
                return
            if (request.kind in EVENT_ARTWORK_KINDS or request.kind in ITEM_ARTWORK_KINDS) and request.asset_id:
                self.input.setPlainText(
                    f"Generate {request.kind} for asset_id '{request.asset_id}' using this description.\n{request.prompt}"
                )
            else:
                self.input.setPlainText(f"Generate {request.title.lower()} using this description.\n{request.prompt}")
            self.input.setFocus()
            self.input.moveCursor(QTextCursor.MoveOperation.End)
        elif action == "regenerate":
            provider = self.session.provider if self.session else None
            if not artwork_enabled(provider) or provider.provider_id != preview.provider:
                self._append("notice", f"Choose an image model for {PROVIDER_TITLES[preview.provider]} to regenerate this artwork.")
                return
            self.send(preview.request)
        elif action in ("review", "apply"):
            try:
                kind = preview.request.kind
                asset_name = resolve_artwork_asset_name(self.window.document, preview.request)
                if kind not in HOME_SIZES and kind not in EVENT_ARTWORK_KINDS and kind not in ITEM_ARTWORK_KINDS:
                    accepted = review_preview(self, preview, apply=action == "apply")
                    if action == "review" or not accepted:
                        return
                elif action == "review" and not review_preview(self, preview, asset_name=asset_name):
                    return
                receipt = apply_preview(self.window, preview)
                if receipt:
                    self._append_receipt(receipt)
            except (SheetError, ProjectError, OSError) as exc:
                self._append("notice", f"Couldn’t use the preview. {exc}")

    def _anchor_clicked(self, url: QUrl):
        raw_uri = url.toString().strip()
        scheme = url.scheme()
        target = url.path()
        if scheme == "gift-record":
            self.window.open_gift_reactions(record_id=url.path(QUrl.ComponentFormattingOption.FullyDecoded))
            return
        if scheme == "gift-taste":
            self.window.open_gift_reactions(taste=target)
            return
        if scheme == "artwork":
            if target.startswith(("review:", "apply:", "regenerate:", "edit:")):
                self._artwork_action(target)
                return
            if hasattr(self.window, "open_studio_anchor"):
                self.window.open_studio_anchor(raw_uri)
                return
        if scheme == "appearance":
            self.window.artwork.select_appearance(None if target == "default" else target)
            self.window.open_section("artwork")
            return
        if scheme == "action":
            if target == "retry" or target.startswith("retry:"):
                if (self._retry_id and target in ("retry", f"retry:{self._retry_id}")
                        and self.session is not None and self.turn is None and self._last_prompt):
                    self.send(self._last_prompt)
                return
            if target == "settings":
                self.open_setup()
                return
            return
        if scheme == "life":
            if hasattr(self.window, "open_life_editor"):
                self.window.open_life_editor(target)
            else:
                self.window.open_section("schedule" if target == "routines" else "dialogue")
            return
        if (scheme in ANCHOR_SCHEMES or raw_uri == "social") and hasattr(self.window, "open_studio_anchor"):
            if self.window.open_studio_anchor(raw_uri):
                return
        if scheme == "story":
            anchor = f"story:{target}"
            if hasattr(self.window, "focus_receipt"):
                self.window.focus_receipt(anchor)
                return
            self.window.open_section("story")
            story = getattr(self.window, "story", None)
            if story is not None and hasattr(story, "focus_receipt") and story.focus_receipt(anchor):
                return
            parts = target.split(":")
            event_id = parts[1] if len(parts) > 1 else ""
            if (event_id and story is not None
                    and hasattr(story, "open_event")
                    and story.open_event(event_id)):
                return
            if parts and parts[0].isdigit() and story is not None and hasattr(story, "select_heart"):
                story.select_heart(int(parts[0]))
            return
        if scheme == "section":
            self.window.open_section(target)
            if target == "dialogue" and hasattr(self.window, "dialogue_tabs"):
                self.window.dialogue_tabs.setCurrentIndex(0)
            elif target == "schedule" and hasattr(self.window, "routine") and hasattr(self.window.routine, "set_mode"):
                self.window.routine.set_mode("daily")

    def seed_prompt(self, prompt: str):
        """Pre-fill the AI designer input with a suggested prompt and focus it."""
        text = str(prompt or "").strip()
        if not text:
            return
        self.input.setPlainText(text)
        cursor = self.input.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.input.setTextCursor(cursor)
        self.input.setFocus()

    @staticmethod
    def remembered_visible() -> bool:
        value = game_import.game_import_settings().value(PANEL_VISIBLE_KEY, False)
        return str(value).lower() in ("true", "1")

    def remember_visible(self, visible):
        if not self._welcome_hidden:
            settings = game_import.game_import_settings()
            settings.setValue(PANEL_VISIBLE_KEY, bool(visible))
            settings.sync()

    def closeEvent(self, event):
        self.remember_visible(False)
        super().closeEvent(event)

    def set_workspace_visible(self, visible):
        if not visible:
            if not self._welcome_hidden:
                self._was_visible = not self.isHidden()
                self._welcome_hidden = True
                self.hide()
        elif self._welcome_hidden:
            self._welcome_hidden = False
            if self._was_visible:
                self.show()
