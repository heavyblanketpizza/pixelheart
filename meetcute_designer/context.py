"""Live WorkspaceContext and canonical StudioAnchor / Story ReceiptAnchor grammar.

Pure Python, zero Qt dependencies. Shared between the AI Designer runtime
(``meetcute_designer``) and the desktop studio bridge (``meetcute``).
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from meetcute_core.anchors import (
    ANCHOR_SCHEMES,
    AnchorScheme,
    StudioAnchor,
    build_studio_anchor,
    parse_studio_anchor,
)


WORKSPACE_HEADING = "<active workspace>"

STEP_LABELS: MappingProxyType[int, str] = MappingProxyType({
    1: "When & where",
    2: "Cast & stage",
    3: "Dialogue",
    4: "Action & animation",
    5: "Watch & finish",
})

_VALID_ASSET_KINDS = frozenset({
    "clip",
    "outfit",
    "outfit_portrait",
    "prop",
    "temp_actor",
    "cutscene_map",
})

_SECTION_TITLES: MappingProxyType[str, str] = MappingProxyType({
    "overview": "Overview",
    "identity": "About them",
    "dialogue": "Conversations",
    "schedule": "Daily routine",
    "gifts": "Gifts",
    "story": "Heart Events Studio",
    "letters": "Letters & quests",
    "artwork": "Portraits & sprites",
    "home": "Home",
    "export": "Play in Stardew",
})


@dataclass(frozen=True)
class WorkspaceContext:
    section: str                                     # overview|identity|dialogue|schedule|gifts|story|letters|artwork|home|export
    subtab: str = ""                                 # profile|social|everyday|reactions|marriage|gift_reactions|movies|daily|festivals|special|tastes|custom_items|gallery|studio|mail|quests|default|...
    view_mode: Literal["gallery", "studio"] | None = None
    milestone_hearts: int | None = None              # 2, 4, 6, 8, 10, 14, or None
    event_id: str | None = None
    event_title: str = ""
    event_status: str = ""                           # "draft" | "ready" | ""
    current_step: int | None = None                  # 1..5
    current_step_label: str = ""                     # 1: When & where | 2: Cast & stage | 3: Dialogue | 4: Action & animation | 5: Watch & finish
    watch_tab: Literal["ending", "test"] | None = None
    cut_index: int | None = None
    cut_id: str | None = None
    cut_label: str = ""                              # e.g. "Scene 1 · Rainy Pier"
    cut_map_id: str = ""                             # e.g. "vanilla:Beach"
    branch_path: tuple[tuple[str, str], ...] = ()    # ((branch_id, branch_name), ...)
    selected_beat_id: str | None = None
    selected_beat_index: int | None = None
    selected_beat_summary: str = ""                  # e.g. '$npc: "Listen closely..." (2 cues)'
    selected_cue_id: str | None = None
    selected_cue_summary: str = ""                   # e.g. 'walk: $npc -> (24,25)'
    selected_actor_id: str | None = None             # e.g. "$npc"
    selected_actor_tile: tuple[int, int] | None = None
    selected_asset_kind: str | None = None           # clip|outfit|prop|temp_actor|cutscene_map
    selected_asset_id: str | None = None
    readiness_level: str = ""                        # ready|warnings|blocked|""
    readiness_count: int = 0
    top_issues: tuple[str, ...] = ()                 # up to 3 compact issue lines
    placeholders: tuple[tuple[str, str, str], ...] = ()  # up to 5 (kind, id, name)
    game_connected: bool = False
    # Identity / Social (identity · profile|social)
    birthday_summary: str = ""
    social_circle_count: int = 0
    selected_social_npc: str = ""
    # Conversations & Movies (dialogue · everyday|reactions|marriage|gift_reactions|movies)
    selected_dialogue_key: str = ""
    selected_dialogue_label: str = ""
    dialogue_coverage: str = ""
    selected_movie_id: str = ""
    # Daily routine & Festivals (schedule · daily|festivals|special)
    routine_mode: str = ""
    selected_rule_key: str = ""
    selected_rule_name: str = ""
    selected_stop_index: int | None = None
    selected_festival_id: str = ""
    selected_festival_year: int | None = None
    selected_festival_phase: str = ""
    # Gifts & Signature Items (gifts · tastes|custom_items)
    gift_summary: str = ""
    selected_custom_item_id: str = ""
    selected_custom_item_name: str = ""
    custom_item_count: int = 0
    # Letters & Quests (letters · mail|quests)
    selected_mail_id: str = ""
    selected_quest_id: str = ""
    mail_count: int = 0
    quest_count: int = 0
    # Artwork (artwork · default|spring|summer|fall|winter|beach)
    artwork_kind: str = ""
    artwork_frame_count: int | None = 0
    # Home (home · home|spouse_room|spouse_patio|catalogue)
    active_location_id: str = ""
    active_room_name: str = ""
    placed_furniture_count: int | None = 0
    # Play in Stardew (export · check|playtest)
    export_error_count: int = 0
    export_warning_count: int = 0
    smapi_error_count: int = 0
    selected_playtest_id: str = ""


@dataclass(frozen=True)
class StoryReceiptTarget:
    kind: Literal["event", "asset", "asset_fix", "asset_gen", "milestone"]
    event_id: str | None = None
    hearts: int | None = None
    step: int | None = None
    cut_index: int | None = None
    branch_id: str | None = None
    beat_id: str | None = None
    quick_option_id: str | None = None
    sub_beat_id: str | None = None
    cue_id: str | None = None
    watch_tab: Literal["ending", "test"] | None = None
    asset_kind: str | None = None
    asset_id: str | None = None


ReceiptAnchor = StoryReceiptTarget


def build_story_anchor(
    event_id: str,
    *,
    step: int,
    cut_index: int | None = None,
    branch_id: str | None = None,
    beat_id: str | None = None,
    quick_option_id: str | None = None,
    sub_beat_id: str | None = None,
    cue_id: str | None = None,
    watch_tab: Literal["ending", "test"] | None = None,
) -> str:
    """Build canonical event receipt URI:
    ``story:event:<event_id>:step:<1-5>[:scene:<cut_index>][:branch:<branch_id>][:beat:<beat_id>][:sub:<opt_id>:<sub_beat_id>][:cue:<cue_id>][:tab:<ending|test>]``.
    """
    if not isinstance(event_id, str) or not event_id.strip():
        raise ValueError("event_id must be nonempty text.")
    if type(step) is not int or not 1 <= step <= 5:
        raise ValueError("step must be an integer from 1 to 5.")
    parts = ["story", "event", event_id.strip(), "step", str(step)]
    if cut_index is not None:
        if type(cut_index) is not int or cut_index < 0:
            raise ValueError("cut_index must be a non-negative integer.")
        parts.extend(["scene", str(cut_index)])
    if branch_id:
        parts.extend(["branch", branch_id.strip()])
    if beat_id:
        parts.extend(["beat", beat_id.strip()])
    if quick_option_id and sub_beat_id:
        parts.extend(["sub", quick_option_id.strip(), sub_beat_id.strip()])
    if cue_id:
        parts.extend(["cue", cue_id.strip()])
    if watch_tab is not None:
        if watch_tab not in ("ending", "test"):
            raise ValueError("watch_tab must be 'ending' or 'test'.")
        parts.extend(["tab", watch_tab])
    return ":".join(parts)


def build_asset_anchor(
    action: Literal["asset", "asset-fix", "asset-gen"],
    asset_kind: str,
    asset_id: str,
    *,
    event_id: str | None = None,
) -> str:
    """Build canonical asset jump/handoff URI:
    ``story:<asset|asset-fix|asset-gen>:<kind>:<asset_id>[:event:<event_id>]``.
    """
    if action not in ("asset", "asset-fix", "asset-gen"):
        raise ValueError("action must be 'asset', 'asset-fix', or 'asset-gen'.")
    if asset_kind not in _VALID_ASSET_KINDS:
        raise ValueError(f"Unsupported asset_kind: {asset_kind!r}.")
    if not isinstance(asset_id, str) or not asset_id.strip():
        raise ValueError("asset_id must be nonempty text.")
    parts = ["story", action, asset_kind, asset_id.strip()]
    if event_id and event_id.strip():
        parts.extend(["event", event_id.strip()])
    return ":".join(parts)


def parse_story_anchor(uri: str | None) -> StoryReceiptTarget | None:
    """Parse canonical or legacy ``story:...`` receipt anchor URIs safely."""
    if not isinstance(uri, str) or not uri.startswith("story:"):
        return None
    parts = uri.split(":")
    if len(parts) < 2:
        return None

    head = parts[1]

    # Canonical asset URIs: story:asset|asset-fix|asset-gen:<kind>:<asset_id>[:event:<event_id>]
    if head in ("asset", "asset-fix", "asset-gen"):
        if len(parts) < 4:
            return None
        asset_kind, asset_id = parts[2], parts[3]
        if asset_kind not in _VALID_ASSET_KINDS or not asset_id:
            return None
        event_id: str | None = None
        if len(parts) == 6 and parts[4] == "event" and parts[5]:
            event_id = parts[5]
        elif len(parts) != 4:
            return None
        kind_map: dict[str, Literal["asset", "asset_fix", "asset_gen"]] = {
            "asset": "asset",
            "asset-fix": "asset_fix",
            "asset-gen": "asset_gen",
        }
        return StoryReceiptTarget(
            kind=kind_map[head],
            asset_kind=asset_kind,
            asset_id=asset_id,
            event_id=event_id,
        )

    # Canonical event URI: story:event:<event_id>:step:<1-5>[...]
    if head == "event":
        if len(parts) < 5 or not parts[2]:
            return None
        event_id = parts[2]
        step: int | None = None
        cut_index: int | None = None
        branch_id: str | None = None
        beat_id: str | None = None
        quick_option_id: str | None = None
        sub_beat_id: str | None = None
        cue_id: str | None = None
        watch_tab: Literal["ending", "test"] | None = None

        idx = 3
        while idx < len(parts):
            tag = parts[idx]
            if tag == "step" and idx + 1 < len(parts):
                try:
                    val = int(parts[idx + 1])
                except ValueError:
                    return None
                if not 1 <= val <= 5:
                    return None
                step = val
                idx += 2
            elif tag == "scene" and idx + 1 < len(parts):
                try:
                    val = int(parts[idx + 1])
                except ValueError:
                    return None
                if val < 0:
                    return None
                cut_index = val
                idx += 2
            elif tag == "branch" and idx + 1 < len(parts) and parts[idx + 1]:
                branch_id = parts[idx + 1]
                idx += 2
            elif tag == "beat" and idx + 1 < len(parts) and parts[idx + 1]:
                beat_id = parts[idx + 1]
                idx += 2
            elif tag == "sub" and idx + 2 < len(parts) and parts[idx + 1] and parts[idx + 2]:
                quick_option_id = parts[idx + 1]
                sub_beat_id = parts[idx + 2]
                idx += 3
            elif tag == "cue" and idx + 1 < len(parts) and parts[idx + 1]:
                cue_id = parts[idx + 1]
                idx += 2
            elif tag == "tab" and idx + 1 < len(parts):
                raw_tab = parts[idx + 1]
                if raw_tab not in ("ending", "test"):
                    return None
                watch_tab = raw_tab  # type: ignore[assignment]
                idx += 2
            else:
                return None

        if step is None:
            return None
        return StoryReceiptTarget(
            kind="event",
            event_id=event_id,
            step=step,
            cut_index=cut_index,
            branch_id=branch_id,
            beat_id=beat_id,
            quick_option_id=quick_option_id,
            sub_beat_id=sub_beat_id,
            cue_id=cue_id,
            watch_tab=watch_tab,
        )

    # Legacy fallback: story:<hearts>[:<event_id>[:<beat_id>]]
    if head.isdigit():
        hearts = int(head)
        if len(parts) == 2:
            return StoryReceiptTarget(kind="milestone", hearts=hearts)
        if len(parts) == 3 and parts[2]:
            return StoryReceiptTarget(kind="event", hearts=hearts, event_id=parts[2])
        if len(parts) == 4 and parts[2] and parts[3]:
            return StoryReceiptTarget(kind="event", hearts=hearts, event_id=parts[2], beat_id=parts[3])
    return None


def format_workspace_context(workspace: WorkspaceContext) -> str:
    """Render a compact, high-signal ``<active workspace>`` block (~4–14 lines)."""
    section_title = _SECTION_TITLES.get(workspace.section, workspace.section or "Workspace")
    lines = [WORKSPACE_HEADING]

    if workspace.section == "story":
        header_bits = [section_title]
        if workspace.view_mode == "gallery":
            milestone = (
                f"{workspace.milestone_hearts}-heart milestone"
                if workspace.milestone_hearts is not None
                else "Special / all milestones"
            )
            header_bits.append(f"Gallery ({milestone})")
        elif workspace.event_id:
            ev_meta: list[str] = [f"id: {workspace.event_id}"]
            if workspace.milestone_hearts is not None:
                ev_meta.append(f"{workspace.milestone_hearts} hearts")
            if workspace.event_status:
                ev_meta.append(workspace.event_status)
            title = workspace.event_title or "Untitled"
            header_bits.append(f'Event "{title}" ({", ".join(ev_meta)})')
        lines.append("Section: " + " · ".join(header_bits))

        step_bits: list[str] = []
        if workspace.current_step is not None:
            label = workspace.current_step_label or STEP_LABELS.get(workspace.current_step, "")
            step_txt = f"{workspace.current_step} — {label}" if label else str(workspace.current_step)
            if workspace.current_step == 5 and workspace.watch_tab:
                step_txt += f" ({workspace.watch_tab} tab)"
            step_bits.append(f"Step: {step_txt}")
        if workspace.cut_label or workspace.cut_index is not None:
            scene_txt = workspace.cut_label or f"Scene {(workspace.cut_index or 0) + 1}"
            if workspace.cut_map_id:
                scene_txt += f" ({workspace.cut_map_id})"
            step_bits.append(scene_txt)
        if step_bits:
            lines.append(" · ".join(step_bits))

        if workspace.branch_path:
            trail = " -> ".join(f"{bname or bid} (id: {bid})" for bid, bname in workspace.branch_path)
            lines.append(f"Branch: {trail}")

        sel_bits: list[str] = []
        if workspace.selected_beat_id or workspace.selected_beat_index is not None:
            b_idx = f"Beat {workspace.selected_beat_index + 1}" if workspace.selected_beat_index is not None else "Beat"
            b_id = f" (id: {workspace.selected_beat_id})" if workspace.selected_beat_id else ""
            b_sum = f": {workspace.selected_beat_summary}" if workspace.selected_beat_summary else ""
            sel_bits.append(f"{b_idx}{b_id}{b_sum}")
        if workspace.selected_cue_id or workspace.selected_cue_summary:
            c_sum = workspace.selected_cue_summary or "selected cue"
            c_id = f" (id: {workspace.selected_cue_id})" if workspace.selected_cue_id else ""
            sel_bits.append(f"Cue: {c_sum}{c_id}")
        if workspace.selected_actor_id:
            tile_s = (
                f" @({workspace.selected_actor_tile[0]}, {workspace.selected_actor_tile[1]})"
                if workspace.selected_actor_tile is not None
                else ""
            )
            sel_bits.append(f"Actor: {workspace.selected_actor_id}{tile_s}")
        if workspace.selected_asset_kind and workspace.selected_asset_id:
            sel_bits.append(f"Asset: {workspace.selected_asset_kind}:{workspace.selected_asset_id}")
        if sel_bits:
            lines.append("Selection: " + " · ".join(sel_bits))

        if workspace.readiness_level:
            count_note = f" ({workspace.readiness_count} issue{'' if workspace.readiness_count == 1 else 's'})" if workspace.readiness_count else ""
            lines.append(f"Readiness: {workspace.readiness_level}{count_note}")
            for issue in workspace.top_issues[:3]:
                lines.append(f"  - {issue}")

        if workspace.placeholders:
            ph_text = ", ".join(f'{kind}:{aid} ("{aname}")' for kind, aid, aname in workspace.placeholders[:5])
            lines.append(f"Placeholders: {ph_text}")
    else:
        sub = f" · {workspace.subtab}" if workspace.subtab else ""
        lines.append(f"Section: {section_title}{sub}")

        if workspace.section == "identity":
            id_bits: list[str] = []
            if workspace.birthday_summary:
                id_bits.append(f"Birthday: {workspace.birthday_summary}")
            if workspace.social_circle_count:
                id_bits.append(f"Social circle: {workspace.social_circle_count}")
            if id_bits:
                lines.append(" · ".join(id_bits))
            if workspace.selected_social_npc:
                lines.append(f"Selected villager: {workspace.selected_social_npc}")

        elif workspace.section == "dialogue":
            if workspace.dialogue_coverage:
                lines.append(f"Coverage: {workspace.dialogue_coverage}")
            sel_bits = []
            if workspace.selected_dialogue_key or workspace.selected_dialogue_label:
                lbl = workspace.selected_dialogue_label or workspace.selected_dialogue_key
                key_note = (
                    f" ({workspace.selected_dialogue_key})"
                    if workspace.selected_dialogue_key and workspace.selected_dialogue_key != lbl
                    else ""
                )
                sel_bits.append(f"Line: {lbl}{key_note}")
            if workspace.selected_movie_id:
                sel_bits.append(f"Movie: {workspace.selected_movie_id}")
            if sel_bits:
                lines.append("Selection: " + " · ".join(sel_bits))

        elif workspace.section == "schedule":
            sched_bits: list[str] = []
            if workspace.routine_mode:
                sched_bits.append(f"Mode: {workspace.routine_mode}")
            if workspace.selected_rule_key or workspace.selected_rule_name:
                rlabel = workspace.selected_rule_name or workspace.selected_rule_key
                rkey = (
                    f" [{workspace.selected_rule_key}]"
                    if workspace.selected_rule_key and workspace.selected_rule_key != rlabel
                    else ""
                )
                stop_note = (
                    f" · stop #{workspace.selected_stop_index + 1}"
                    if workspace.selected_stop_index is not None
                    else ""
                )
                sched_bits.append(f"Rule: {rlabel}{rkey}{stop_note}")
            if sched_bits:
                lines.append(" · ".join(sched_bits))
            if workspace.selected_festival_id:
                fest_bits = [f"Festival: {workspace.selected_festival_id}"]
                if workspace.selected_festival_year is not None:
                    fest_bits.append(f"Year {workspace.selected_festival_year}")
                if workspace.selected_festival_phase:
                    fest_bits.append(workspace.selected_festival_phase)
                lines.append(" · ".join(fest_bits))

        elif workspace.section == "gifts":
            gift_bits: list[str] = []
            if workspace.gift_summary:
                gift_bits.append(workspace.gift_summary)
            if workspace.custom_item_count:
                gift_bits.append(f"{workspace.custom_item_count} signature item{'' if workspace.custom_item_count == 1 else 's'}")
            if gift_bits:
                lines.append("Summary: " + " · ".join(gift_bits))
            if workspace.selected_custom_item_id or workspace.selected_custom_item_name:
                iname = workspace.selected_custom_item_name or workspace.selected_custom_item_id
                iid = (
                    f" (id: {workspace.selected_custom_item_id})"
                    if workspace.selected_custom_item_id and workspace.selected_custom_item_id != iname
                    else ""
                )
                lines.append(f"Selected item: {iname}{iid}")

        elif workspace.section == "letters":
            lines.append(
                f"Inventory: {workspace.mail_count} letter{'' if workspace.mail_count == 1 else 's'} · "
                f"{workspace.quest_count} quest{'' if workspace.quest_count == 1 else 's'}"
            )
            sel_bits = []
            if workspace.selected_mail_id:
                sel_bits.append(f"Mail: {workspace.selected_mail_id}")
            if workspace.selected_quest_id:
                sel_bits.append(f"Quest: {workspace.selected_quest_id}")
            if sel_bits:
                lines.append("Selection: " + " · ".join(sel_bits))

        elif workspace.section == "artwork":
            art_bits: list[str] = []
            if workspace.artwork_kind:
                art_bits.append(f"Sheet: {workspace.artwork_kind}")
            if workspace.artwork_frame_count:
                art_bits.append(f"{workspace.artwork_frame_count} frames")
            if art_bits:
                lines.append(" · ".join(art_bits))

        elif workspace.section == "home":
            home_bits: list[str] = []
            if workspace.active_location_id:
                home_bits.append(f"Location: {workspace.active_location_id}")
            if workspace.active_room_name:
                home_bits.append(f"Room: {workspace.active_room_name}")
            if workspace.placed_furniture_count:
                home_bits.append(f"{workspace.placed_furniture_count} placed items")
            if home_bits:
                lines.append(" · ".join(home_bits))

        elif workspace.section == "export":
            exp_bits = [
                f"{workspace.export_error_count} error{'' if workspace.export_error_count == 1 else 's'}",
                f"{workspace.export_warning_count} warning{'' if workspace.export_warning_count == 1 else 's'}",
            ]
            if workspace.smapi_error_count:
                exp_bits.append(f"{workspace.smapi_error_count} SMAPI error{'' if workspace.smapi_error_count == 1 else 's'}")
            lines.append("Checks: " + " · ".join(exp_bits))
            if workspace.selected_playtest_id:
                lines.append(f"Playtest target: {workspace.selected_playtest_id}")

        if workspace.readiness_level:
            count_note = f" ({workspace.readiness_count} issue{'' if workspace.readiness_count == 1 else 's'})" if workspace.readiness_count else ""
            lines.append(f"Readiness: {workspace.readiness_level}{count_note}")
            for issue in workspace.top_issues[:3]:
                lines.append(f"  - {issue}")

        if workspace.placeholders:
            ph_text = ", ".join(f'{kind}:{aid} ("{aname}")' for kind, aid, aname in workspace.placeholders[:5])
            lines.append(f"Placeholders: {ph_text}")

    if workspace.game_connected:
        lines.append("Game maps: Stardew Valley connected (exact collision grids available via inspect_scene_map)")
    else:
        lines.append("Game maps: offline reference mode (73 vanilla map bounds available via inspect_scene_map)")

    return "\n".join(lines)


__all__ = [
    "ANCHOR_SCHEMES",
    "AnchorScheme",
    "ReceiptAnchor",
    "STEP_LABELS",
    "StoryReceiptTarget",
    "StudioAnchor",
    "WORKSPACE_HEADING",
    "WorkspaceContext",
    "build_asset_anchor",
    "build_story_anchor",
    "build_studio_anchor",
    "format_workspace_context",
    "parse_story_anchor",
    "parse_studio_anchor",
]
