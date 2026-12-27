"""A compact plain-text picture of a character for the designer's context block."""
from __future__ import annotations

from meetcute_core.birthdays import SEASONS as BIRTHDAY_SEASONS, birthdays_on, festivals_on
from meetcute_core.custom_items import parse_custom_items, parse_custom_recipes, recipe_key_for
from meetcute_core.event_assets import EventAssetError, EventAssetPack, parse_event_assets
from meetcute_core.gift_reactions import dialogue_lines, reaction_lines
from meetcute_core.life import COLLECTIONS, MOMENTS, new_conditions, normalize_life
from meetcute_core.mail_quests import parse_mail_letters, parse_story_quests
from meetcute_core.movies_festivals import parse_movie_tastes
from meetcute_core.routine import ACTIVE_FESTIVAL_BY_ID, is_v2_routine, parse_routine, human_rule_summary
from meetcute_core.social_circle import compile_friends_and_family, parse_social_circle, resolve_social_npc_id
from meetcute_core.story import (
    ActorFx,
    ActorMotion,
    Beat,
    CameraAction,
    ChoiceAnchor,
    Cue,
    DialogueAnchor,
    FadeAnchor,
    MoodAudioAction,
    OutfitAction,
    PauseAnchor,
    PropAction,
    RawCommand,
    SceneCut,
    SpriteAction,
    StoryEffect,
    StoryEvent,
    TileAction,
    WaitMotionAnchor,
    WalkAction,
    is_v2_event,
    parse_event,
)
from meetcute_core.story_compiler import validate_event
from meetcute_core.story_migration import migrate_v1_event_to_v2

from .catalog import item_names


MAX_DIALOGUE_LINES = 80
MIN_DIALOGUE_LINES = 8
MAX_STOPS = 40
MAX_EVENTS = 30
MAX_RULES = 30
RULE_CAPTIONS = {"dialogues": "conditional line", "routines": "routine", "spouse_dialogue": "married life"}
DETAIL_SECTIONS = (
    "full",
    "identity",
    "dialogue",
    "gifts",
    "routine",
    "events",
    "life",
    "movies",
    "social",
    "festivals",
    "mail",
    "quests",
    "custom_items",
)


def _cut(text, limit):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit] + "…"


def _plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def _rows(value):
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _gift_name(names, item):
    return names.get(item[3:] if item.startswith(("(O)", "id:")) else item, item)


def _short_replies(replies):
    parts = [_cut(reply, 80) for reply in replies[:3]]
    if len(replies) > 3:
        parts.append(f"…and {len(replies) - 3} more replies")
    return " · or · ".join(parts)


def _reply_details(name, replies):
    if len(replies) == 1:
        return [f"  {name}: {replies[0]}"]
    return [f"  {name} ({len(replies)} replies)", *(f"    {i}. {text}" for i, text in enumerate(replies, 1))]


def _safe_event_assets(document: dict) -> EventAssetPack:
    raw = document.get("event_assets") if isinstance(document, dict) else None
    if raw is None:
        return EventAssetPack()
    try:
        return parse_event_assets(raw)
    except (EventAssetError, ValueError, TypeError, KeyError):
        return EventAssetPack()


def _coerce_v2_event(row: dict | StoryEvent, *, world: dict | None, character: dict) -> StoryEvent | None:
    try:
        if isinstance(row, StoryEvent):
            return row
        if is_v2_event(row):
            return parse_event(row, world=world, character=character)
        return migrate_v1_event_to_v2(row, world=world, character=character)
    except (ValueError, TypeError, KeyError):
        return None


def _hearts_label(hearts: int | None, category: str = "heart") -> str:
    if type(hearts) is int:
        return f"{hearts} hearts"
    return f"{category} event"


def condition_captions(conditions, events=()) -> list[str]:
    """A daily-life rule's conditions in plain words, in the core's order; empty when it always applies."""
    conditions = {**new_conditions(), **(conditions if isinstance(conditions, dict) else {})}
    parts = []
    for key in ("season", "weather", "weekday"):
        if conditions[key] != "any":
            parts.append(str(conditions[key]))
    if conditions["min_hearts"]:
        parts.append(f"{conditions['min_hearts']}+ hearts")
    if conditions["relationship"] != "any":
        parts.append(str(conditions["relationship"]))
    if conditions["after_event_id"]:
        event = next((row for row in events if isinstance(row, dict) and row.get("id") == conditions["after_event_id"]), None)
        if event:
            title = event.get("name") or "an untitled event"
            hearts = event.get("hearts")
            parts.append(f"after {title} ({hearts} hearts)" if type(hearts) is int else f"after {title}")
        else:
            parts.append("after a missing event")
    if conditions["min_house_upgrade"]:
        parts.append(f"house upgrade {conditions['min_house_upgrade']}+")
    return parts


def _rule_line(kind, row, events):
    parts = []
    if kind == "spouse_dialogue":
        parts.append(MOMENTS.get(row.get("moment"), "Morning at home").lower())
    parts.extend(part for part in condition_captions(row.get("conditions"), events) if not (kind == "spouse_dialogue" and part == "married"))
    tail = _plural(len(_rows(row.get("stops"))), "stop") if kind == "routines" else _cut(row.get("text", ""), 80)
    return (f"  {RULE_CAPTIONS[kind]} · {row.get('name') or 'Untitled'} · {'in mod' if row.get('enabled') else 'draft'}"
            f" · {', '.join(parts) or 'always'} · {tail}")


def _asset_summary_parts(pack: EventAssetPack) -> list[str]:
    parts: list[str] = []
    for label, coll in (
        ("clip", pack.clips),
        ("outfit", pack.outfits),
        ("prop", pack.props),
        ("temp_actor", pack.temp_actors),
        ("cutscene_map", pack.cutscene_maps),
    ):
        if coll:
            ph = sum(1 for item in coll if item.placeholder)
            ph_note = f" ({ph} placeholder)" if ph else ""
            parts.append(f"{_plural(len(coll), label)}{ph_note}")
    return parts


def summarize(document: dict, *, limit: int = 10000) -> str:
    document = document if isinstance(document, dict) else {}
    character = document.get("character") if isinstance(document.get("character"), dict) else {}
    world = document.get("world") if isinstance(document.get("world"), dict) else None
    assets = _safe_event_assets(document)
    get = character.get
    lines = [
        f"Name: {get('name', '')} (internal {get('internal_name', '')}) · {get('pronouns', '')} · {get('gender', '')}",
        f"Tagline: {get('tagline', '')}",
        f"Occupation: {get('occupation', '')}",
        f"Birthday: {str(get('season', 'spring')).title()} {get('day', 1)}",
        f"Personality: manners {get('manners', 'neutral')} · social anxiety {get('social_anxiety', 'neutral')}"
        f" · optimism {get('optimism', 'neutral')} · romance {'open' if get('romanceable', True) else 'not open'}",
        f"Home: {get('home_map', '')} ({get('home_x', '')}, {get('home_y', '')})",
        f"Bio: {_cut(get('bio', ''), 400)}",
        "Storyline brief:",
    ]
    storyline = get("storyline") if isinstance(get("storyline"), dict) else {}
    brief = storyline.get("brief") if isinstance(storyline.get("brief"), dict) else {}
    brief_lines = [f"  {field}: {_cut(brief[field], 400)}" for field in ("desire", "question", "boundaries", "motif")
                   if str(brief.get(field, "")).strip()]
    lines.extend(brief_lines or ["  (empty)"])

    dialogues = _rows(get("dialogues"))
    head = lines
    previews = [f"  {row.get('trigger', '')}: {_short_replies(dialogue_lines(row))}"
                for row in dialogues[:MAX_DIALOGUE_LINES]]
    lines = []

    names = item_names(document)
    gifts = get("gifts") if isinstance(get("gifts"), dict) else {}
    tastes = []
    for taste in ("love", "like", "dislike", "hate"):
        ids = [item for item in gifts.get(taste, []) if isinstance(item, str)] if isinstance(gifts.get(taste), list) else []
        tastes.append(f"{taste}: {', '.join(_gift_name(names, item) for item in ids) if ids else 'none'}")
    neutral_ids = [item for item in gifts.get("neutral", []) if isinstance(item, str)] if isinstance(gifts.get("neutral"), list) else []
    if neutral_ids:
        tastes.append(f"neutral: {', '.join(_gift_name(names, item) for item in neutral_ids)}")
    reactions = gifts.get("reactions") if isinstance(gifts.get("reactions"), dict) else {}
    custom_reactions = [taste for taste in ("love", "like", "dislike", "hate", "neutral") if str(reactions.get(taste, "")).strip()]
    if custom_reactions:
        tastes.append(f"custom reactions: {', '.join(custom_reactions)}")
    lines.append("Gifts: " + " · ".join(tastes))
    for taste in custom_reactions:
        replies = reaction_lines(reactions[taste])
        if len(replies) > 1:
            lines.append(f"  {taste} replies · {_short_replies(replies)}")

    if is_v2_routine(get("routine")):
        rpack = parse_routine(get("routine"))
        enabled_rules = [r for r in rpack.rules if r.enabled]
        attending = [fid for fid, fe in rpack.festivals.items() if fe.attends]
        lines.append(f"Daily routine v2 ({_plural(len(enabled_rules), 'schedule')}, {_plural(len(attending), 'active festival')}):")
        for rule in enabled_rules[:8]:
            anim_cnt = sum(1 for st in rule.stops if st.behavior_kind == "animation")
            anim_note = f", {anim_cnt} anim" if anim_cnt else ""
            lines.append(f"  [{rule.resolved_schedule_key() or rule.id}] {rule.name or human_rule_summary(rule)} · {_plural(len(rule.stops), 'stop')}{anim_note}")
        if len(enabled_rules) > 8:
            lines.append(f"  …and {len(enabled_rules) - 8} more schedules")
        if attending:
            lines.append("  Festivals attending: " + ", ".join(attending))
        sd = rpack.special_days
        sd_bits = []
        if sd.passive_festival_dialogues:
            sd_bits.append(f"{len(sd.passive_festival_dialogues)} passive festival lines")
        if sd.resort_dialogues:
            sd_bits.append(f"{len(sd.resort_dialogues)} resort lines")
        if sd.green_rain_dialogue_y1 or sd.green_rain_dialogue_y2 or sd.green_rain_finished_dialogue:
            sd_bits.append("Green Rain set")
        if sd_bits:
            lines.append("  Special days: " + " · ".join(sd_bits))
    else:
        stops = _rows(get("schedule"))
        lines.append(f"Daily routine ({_plural(len(stops), 'stop')}):")
        lines.extend(f"  {row.get('time', '')} {row.get('location', '')} {_cut(row.get('activity', ''), 80)}".rstrip()
                     for row in stops[:MAX_STOPS])
        if len(stops) > MAX_STOPS:
            lines.append(f"  …and {len(stops) - MAX_STOPS} more stops")

    events = _rows(get("events"))
    lines.append(f"Heart events ({len(events)}):")
    if len(events) > MAX_EVENTS:
        lines.append(f"  (first {MAX_EVENTS} shown)")
    for raw_event in events[:MAX_EVENTS]:
        ev = _coerce_v2_event(raw_event, world=world, character=character)
        if ev is None:
            lines.append(f"  {raw_event.get('hearts', '')} hearts · {raw_event.get('name', '')} · (invalid event record)")
            continue
        readiness = validate_event(ev, assets, character=character, world=world)
        parts = [
            _hearts_label(ev.hearts, ev.category),
            ev.name or "Untitled",
            ev.category,
            f"{ev.status} (readiness: {readiness.level})",
            ev.trigger_location,
            f"id: {ev.id}",
        ]
        if len(ev.scenes) > 1:
            parts.append(f"{len(ev.scenes)} scenes")
        if ev.notes.premise.strip():
            parts.append(_cut(ev.notes.premise, 120))
        lines.append("  " + " · ".join(parts))

    asset_parts = _asset_summary_parts(assets)
    if asset_parts:
        lines.append("Event assets: " + " · ".join(asset_parts))

    life = normalize_life(get("life") if isinstance(get("life"), dict) else {})
    rules = [(kind, row) for kind in COLLECTIONS for row in _rows(life.get(kind))]
    lines.append(f"Daily life ({_plural(len(rules), 'rule')}):")
    lines.extend(_rule_line(kind, row, events) for kind, row in rules[:MAX_RULES])
    if len(rules) > MAX_RULES:
        lines.append(f"  …and {len(rules) - MAX_RULES} more rules")

    social_links = parse_social_circle(get("relationships"))
    ff = compile_friends_and_family(social_links, self_npc_ids={str(get("internal_name") or "").strip()})
    if social_links:
        sample_npcs = ", ".join(list(ff.keys())[:5])
        suffix = f" ({sample_npcs}{'…' if len(ff) > 5 else ''})" if sample_npcs else ""
        lines.append(f"Social circle: {_plural(len(ff), 'villager')} in FriendsAndFamily{suffix}")

    movies = parse_movie_tastes(get("movies"))
    if not movies.is_empty:
        m_bits = [_plural(len(movies.reactions), "reaction")]
        if not movies.concessions.is_empty:
            m_bits.append("concessions set")
        if movies.invite_dialogue.strip():
            m_bits.append("invite set")
        lines.append("Movies: " + " · ".join(m_bits))

    custom_items = parse_custom_items(get("custom_items"))
    custom_recipes = parse_custom_recipes(get("custom_recipes"))
    if custom_items or custom_recipes:
        ph_cnt = sum(1 for item in custom_items if item.placeholder)
        ph_note = f" ({ph_cnt} placeholder)" if ph_cnt else ""
        lines.append(f"Signature items: {_plural(len(custom_items), 'item')}{ph_note} · {_plural(len(custom_recipes), 'recipe')}")

    mail_letters = parse_mail_letters(get("mail"))
    story_quests = parse_story_quests(get("quests"))
    if mail_letters or story_quests:
        lines.append(f"Letters & quests: {_plural(len(mail_letters), 'letter')} · {_plural(len(story_quests), 'quest')}")

    world_dict = world or {}
    world_locations = _rows(world_dict.get("locations"))
    places = [row for row in world_locations if row.get("internal_name") and not row.get("spouse_room")]
    spouse_rooms = [row for row in world_locations if row.get("spouse_room")]
    places_line = f"Places you designed: {len(places)}"
    if spouse_rooms:
        places_line += " · spouse room designed"
    lines.append(places_line)

    artwork = document.get("artwork") if isinstance(document.get("artwork"), dict) else {}
    art_line = f"Artwork: portrait {'yes' if artwork.get('portrait') else 'no'} · sprite {'yes' if artwork.get('sprite') else 'no'}"
    variants = artwork.get("variants") if isinstance(artwork.get("variants"), dict) else {}
    active_variants = [key for key, value in variants.items()
                       if isinstance(value, dict) and (value.get("portrait") or value.get("sprite"))]
    if active_variants:
        art_line += f" · variants: {', '.join(active_variants)}"
    lines.append(art_line)

    tail = lines

    def assemble(shown):
        conversation = [f"Conversations ({_plural(len(dialogues), 'line')}):", *previews[:shown]]
        if len(dialogues) > shown:
            conversation.append(f"  …and {len(dialogues) - shown} more lines")
        return "\n".join([*head, *conversation, *tail])

    shown = len(previews)
    text = assemble(shown)

    while len(text) > limit and shown > MIN_DIALOGUE_LINES:
        shown = max(MIN_DIALOGUE_LINES, shown // 2)
        text = assemble(shown)
    if len(text) > limit:
        text = text[:max(0, limit - 7)] + "…(more)"
    return text


character_summary = summarize


def _cue_summary(cue: Cue) -> str:
    if isinstance(cue, SpriteAction):
        if cue.mode == "animate":
            ref = f"clip={cue.clip_id}" if cue.clip_id else f"inline={len(cue.inline_steps)} steps"
            return f"sprite:animate {cue.actor} ({ref}, {cue.frame_ms}ms, {cue.anim_mode})"
        if cue.mode == "pose":
            return f"sprite:pose {cue.actor} frame={cue.frame}{' flip' if cue.flip else ''}"
        if cue.mode == "kiss_frame":
            return f"sprite:kiss_frame {cue.actor}"
        return f"sprite:stop {cue.actor}"
    if isinstance(cue, ActorMotion):
        if cue.mode == "face":
            return f"motion:face {cue.actor} dir={cue.facing}"
        if cue.mode == "warp":
            dest = "offstage" if cue.offstage else f"({cue.x},{cue.y})"
            return f"motion:warp {cue.actor} -> {dest}"
        if cue.mode in ("position_offset", "draw_offset"):
            slide = f" x{cue.smooth_steps}@{cue.step_ms}ms" if cue.smooth_steps > 1 else ""
            return f"motion:{cue.mode} {cue.actor} ({cue.dx_px:+d},{cue.dy_px:+d}px{slide})"
        if cue.mode == "set_speed":
            return f"motion:set_speed {cue.actor} {cue.speed}"
        return "motion:stop_patrols"
    if isinstance(cue, WalkAction):
        pts = " -> ".join(f"({w.x},{w.y})" for w in cue.waypoints)
        mode = "loop" if cue.loop else ("blocking" if cue.blocking else "async")
        return f"walk({mode}) {cue.actor} {pts}"
    if isinstance(cue, ActorFx):
        if cue.effect == "emote":
            return f"fx:emote {cue.actor} #{cue.emote_id}"
        if cue.effect == "text_above_head":
            return f"fx:text_above_head {cue.actor} '{_cut(cue.text, 60)}'"
        if cue.effect == "farmer_eat":
            return f"fx:farmer_eat {cue.item_id}"
        return f"fx:{cue.effect} {cue.actor}"
    if isinstance(cue, OutfitAction):
        target = cue.outfit_id or cue.raw_suffix or "restore"
        return f"outfit {cue.actor} -> {target}"
    if isinstance(cue, PropAction):
        if cue.mode == "spawn_prop":
            return f"prop:spawn {cue.prop_asset_id} at ({cue.x},{cue.y})"
        if cue.mode == "spawn_item":
            return f"prop:item {cue.item_id or cue.big_craftable_id} at ({cue.x},{cue.y})"
        if cue.mode == "spawn_temp_actor":
            return f"prop:temp_actor {cue.temp_actor_id} ({cue.instance_name or 'default'})"
        if cue.mode == "remove_prop":
            return "prop:clear_all" if cue.clear_all else f"prop:remove {cue.instance_id or f'({cue.x},{cue.y})'}"
        return f"prop:fx_preset {cue.preset}"
    if isinstance(cue, CameraAction):
        if cue.mode == "follow_farmer":
            return "camera:follow_farmer"
        if cue.mode in ("pan_to_tile", "pan_to_actor"):
            target = cue.actor or f"({cue.x},{cue.y})"
            return f"camera:{cue.mode} -> {target} ({cue.duration_ms}ms{' wait' if cue.wait_until_done else ''})"
        return f"camera:{cue.mode} {cue.actor or f'({cue.x},{cue.y})'}"
    if isinstance(cue, MoodAudioAction):
        if cue.mode == "color_pulse":
            return f"mood:color_pulse {len(cue.pulse_colors)} colors @{cue.pulse_interval_ms}ms"
        if cue.mode in ("play_music", "play_sound", "stop_sound"):
            return f"audio:{cue.mode} {cue.track_or_cue}"
        return f"mood:{cue.mode}"
    if isinstance(cue, TileAction):
        return f"tile:{cue.mode} {cue.layer} ({cue.x},{cue.y})"
    if isinstance(cue, StoryEffect):
        if cue.mode == "friendship":
            return f"effect:friendship {cue.actor} {cue.amount:+d}"
        return f"effect:{cue.mode} {cue.target_id or cue.amount}"
    if isinstance(cue, RawCommand):
        return f"raw({len(cue.commands)} cmds): {_cut(' / '.join(cue.commands), 80)}"
    return str(type(cue).__name__)


def _beat_detail_lines(beat: Beat, index: int, indent: str = "      ") -> list[str]:
    label_part = f" ({beat.label})" if beat.label else ""
    header = f"{indent}beat[{index}] [id: {beat.id}]{label_part}:"
    anchor = beat.anchor
    lines: list[str] = []
    if anchor is None:
        lines.append(f"{header} (cues only)")
    elif isinstance(anchor, DialogueAnchor):
        if anchor.style == "split_speak":
            lines.append(f"{header} [split_speak · {anchor.actor}] " + " ~ ".join(anchor.split_texts))
        else:
            lines.append(f"{header} [{anchor.style} · {anchor.actor}] {anchor.text}")
    elif isinstance(anchor, PauseAnchor):
        lines.append(f"{header} [pause] {anchor.duration_ms}ms")
    elif isinstance(anchor, WalkAction):
        lines.append(f"{header} [{_cue_summary(anchor)}]")
    elif isinstance(anchor, WaitMotionAnchor):
        target = anchor.actor or "all"
        lines.append(f"{header} [wait_motion] {anchor.mode} ({target})")
    elif isinstance(anchor, FadeAnchor):
        lines.append(f"{header} [fade] {anchor.direction} (speed={anchor.speed})")
    elif isinstance(anchor, RawCommand):
        lines.append(f"{header} [raw] {' / '.join(anchor.commands)}")
    elif isinstance(anchor, ChoiceAnchor):
        lines.append(f"{header} [choice:{anchor.mode}] {anchor.prompt}")
        if anchor.mode == "quick_reply":
            for o_idx, opt in enumerate(anchor.quick_options, start=1):
                lines.append(f"{indent}  option {o_idx} [id: {opt.id}]: {opt.label} ({_plural(len(opt.beats), 'sub-beat')})")
                for sb_idx, sb in enumerate(opt.beats):
                    lines.extend(_beat_detail_lines(sb, sb_idx, indent=indent + "    "))
        elif anchor.mode == "branch":
            for o_idx, opt in enumerate(anchor.branch_options, start=1):
                lines.append(f"{indent}  option {o_idx}: {opt.label} -> branch '{opt.branch_id}'")
        elif anchor.mode == "conditional_branch":
            false_part = f" else -> branch '{anchor.if_false_branch_id}'" if anchor.if_false_branch_id else ""
            lines.append(f"{indent}  if '{anchor.condition_flag_or_answer}' -> branch '{anchor.if_true_branch_id}'{false_part}")
        elif anchor.mode == "set_split":
            lines.append(f"{indent}  split options: " + " | ".join(anchor.split_options))
    else:
        lines.append(header)

    for cue in beat.cues:
        lines.append(f"{indent}  + cue [id: {cue.id}] {_cue_summary(cue)}")
    return lines


def _scene_detail_lines(cut: SceneCut, title_prefix: str, indent: str = "    ") -> list[str]:
    lines = [
        f"{indent}{title_prefix} [id: {cut.id}] · {cut.name} · map: {cut.map_ref.kind}:{cut.map_ref.target_id}"
        f" · music: {cut.music} · mood: {cut.ambient_mood.lighting_mode} · transition: {cut.transition_in.kind}"
    ]
    if cut.actors:
        actor_bits = []
        for a in cut.actors:
            pos = "offstage" if a.offstage else f"({a.x},{a.y})"
            extras = []
            if a.outfit_id:
                extras.append(f"outfit={a.outfit_id}")
            if a.initial_clip_id:
                extras.append(f"clip={a.initial_clip_id}")
            if a.pixel_offset != (0, 0):
                extras.append(f"offset={a.pixel_offset}")
            extra_s = f"[{','.join(extras)}]" if extras else ""
            actor_bits.append(f"{a.actor_id}@{pos} f={a.facing}{extra_s}")
        lines.append(f"{indent}  cast ({len(cut.actors)}): " + ", ".join(actor_bits))
    if cut.initial_props:
        lines.append(f"{indent}  initial_props ({len(cut.initial_props)})")
    if cut.beats:
        lines.append(f"{indent}  beats ({len(cut.beats)}):")
        for b_idx, beat in enumerate(cut.beats):
            lines.extend(_beat_detail_lines(beat, b_idx, indent=indent + "    "))
    else:
        lines.append(f"{indent}  beats: (empty)")
    return lines


def _detail_identity(document: dict, character: dict) -> list[str]:
    get = character.get
    season = str(get("season", "spring")).lower()
    day = get("day", 1)
    birthday_note = ""
    if season in BIRTHDAY_SEASONS and type(day) is int and 1 <= day <= 28:
        taken = birthdays_on(season, day)
        fest = festivals_on(season, day)
        notes = []
        if taken:
            notes.append(f"CONFLICT with {', '.join(taken)}'s birthday")
        if fest:
            notes.append(f"festival: {', '.join(fest)}")
        if notes:
            birthday_note = " (" + "; ".join(notes) + ")"
    lines = [
        f"Name: {get('name', '')} (internal {get('internal_name', '')}) · {get('pronouns', '')} · {get('gender', '')}",
        f"Tagline: {get('tagline', '')}",
        f"Occupation: {get('occupation', '')}",
        f"Birthday: {season.title()} {day}{birthday_note}",
        f"Personality: manners {get('manners', 'neutral')} · social anxiety {get('social_anxiety', 'neutral')}"
        f" · optimism {get('optimism', 'neutral')} · romance {'open' if get('romanceable', True) else 'not open'}",
        f"Home: {get('home_map', '')} ({get('home_x', '')}, {get('home_y', '')})",
        "Bio:",
        f"  {get('bio', '') or '(empty)'}",
        "Storyline brief:",
    ]
    storyline = get("storyline") if isinstance(get("storyline"), dict) else {}
    brief = storyline.get("brief") if isinstance(storyline.get("brief"), dict) else {}
    brief_lines = [f"  {field}: {brief[field]}" for field in ("desire", "question", "boundaries", "motif")
                   if str(brief.get(field, "")).strip()]
    lines.extend(brief_lines or ["  (empty)"])
    engagement = get("engagement_dialogue")
    if engagement:
        lines.append("Engagement dialogue:")
        if isinstance(engagement, list):
            for idx, entry in enumerate(engagement):
                lines.append(f"  [{idx}] {entry}")
        elif isinstance(engagement, dict):
            for key in sorted(engagement):
                lines.append(f"  [{key}] {engagement[key]}")
    world = document.get("world") if isinstance(document.get("world"), dict) else {}
    world_locations = _rows(world.get("locations"))
    places = [row for row in world_locations if row.get("internal_name") and not row.get("spouse_room")]
    spouse_rooms = [row for row in world_locations if row.get("spouse_room")]
    if places:
        lines.append("Places you designed: " + ", ".join(f"{r.get('internal_name')} ({r.get('name') or 'Untitled'})" for r in places))
    else:
        lines.append("Places you designed: none")
    if spouse_rooms:
        lines.append("Spouse room: designed")
    social_links = parse_social_circle(character.get("relationships"))
    if social_links:
        ff = compile_friends_and_family(social_links, self_npc_ids={str(get("internal_name") or "").strip()})
        lines.append(f"Social circle ({len(social_links)} links, {len(ff)} exported to FriendsAndFamily):")
        for lk in social_links:
            nid = resolve_social_npc_id(lk) or lk.name
            rel_txt = f"my {lk.game_relation}" if lk.game_relation else "plain friend"
            exp_txt = "exported" if lk.export_to_game else "notes only"
            lines.append(f"  {nid} · {lk.relation} ({rel_txt}) · {exp_txt}")
    artwork = document.get("artwork") if isinstance(document.get("artwork"), dict) else {}
    lines.append(f"Artwork: portrait {'yes' if artwork.get('portrait') else 'no'} · sprite {'yes' if artwork.get('sprite') else 'no'}")
    variants = artwork.get("variants") if isinstance(artwork.get("variants"), dict) else {}
    for key, value in variants.items():
        if isinstance(value, dict) and (value.get("portrait") or value.get("sprite")):
            lines.append(f"  variant {key}: portrait {'yes' if value.get('portrait') else 'no'} · sprite {'yes' if value.get('sprite') else 'no'}")
    return lines


def _detail_dialogue(character: dict) -> list[str]:
    dialogues = _rows(character.get("dialogues"))
    lines = [f"Conversations ({_plural(len(dialogues), 'line')}):"]
    if not dialogues:
        lines.append("  (none)")
        return lines
    for row in dialogues:
        lines.extend(_reply_details(row.get("trigger", ""), dialogue_lines(row)))
    return lines


def _detail_gifts(document: dict, character: dict) -> list[str]:
    names = item_names(document)
    gifts = character.get("gifts") if isinstance(character.get("gifts"), dict) else {}
    lines = ["Gifts:"]
    for taste in ("love", "like", "dislike", "hate", "neutral"):
        ids = [item for item in gifts.get(taste, []) if isinstance(item, str)] if isinstance(gifts.get(taste), list) else []
        if ids:
            formatted = ", ".join(f"{item} ({_gift_name(names, item)})" for item in ids)
        else:
            formatted = "none"
        lines.append(f"  {taste}: {formatted}")
    reactions = gifts.get("reactions") if isinstance(gifts.get("reactions"), dict) else {}
    custom = [(taste, reaction_lines(reactions[taste])) for taste in ("love", "like", "dislike", "hate", "neutral")
              if str(reactions.get(taste, "")).strip()]
    lines.append("Custom gift reactions:")
    if custom:
        for taste, replies in custom:
            lines.extend(_reply_details(taste, replies))
    else:
        lines.append("  (defaults)")
    return lines


def _detail_routine(character: dict) -> list[str]:
    if is_v2_routine(character.get("routine")):
        rpack = parse_routine(character.get("routine"))
        lines = [f"Daily routine v2 ({_plural(len(rpack.rules), 'schedule')}):"]
        for rule in rpack.rules:
            status = "enabled" if rule.enabled else "disabled"
            rkey = rule.resolved_schedule_key() or rule.id
            goto_note = f" · GOTO {rule.goto_target}" if rule.goto_target else ""
            lines.append(f"  [{rkey}] {rule.name or human_rule_summary(rule)} · {status} ({_plural(len(rule.stops), 'stop')}{goto_note}):")
            for st in rule.stops:
                extra = []
                if st.behavior_kind == "animation" and (st.animation_key or st.animation_clip_id):
                    extra.append(f"anim:{st.animation_key or st.animation_clip_id}")
                elif st.behavior_kind == "square":
                    extra.append(f"square_{st.square_w}_{st.square_h}")
                elif st.behavior_kind == "change_beach":
                    extra.append("change_beach")
                elif st.behavior_kind == "change_normal":
                    extra.append("change_normal")
                if st.dialogue_text:
                    extra.append(f'"{_cut(st.dialogue_text, 48)}"')
                tail = " · " + ", ".join(extra) if extra else ""
                lines.append(f"    {st.time} {st.location} ({st.x}, {st.y}) facing {st.facing}{tail}")
        attending = [(fid, fe) for fid, fe in rpack.festivals.items() if fe.attends]
        lines.append(f"Active festivals attending ({len(attending)}/8):")
        for fid, fe in attending:
            y2 = " + Y2 override" if fe.year2_override else ""
            s_cnt = len(fe.year1.setup.staging if fe.year1.setup else ()) + len(fe.year1.main_event.staging if fe.year1.main_event else ())
            lines.append(f"  {fid}{y2} · {s_cnt} staging actions")
        if rpack.special_days.desert_vendor_enabled:
            lines.append(f"Desert Festival Vendor Booth: enabled ({len(rpack.special_days.desert_vendor_items)} items)")
        return lines

    stops = _rows(character.get("schedule"))
    lines = [f"Daily routine ({_plural(len(stops), 'stop')}):"]
    if not stops:
        lines.append("  (none)")
        return lines
    for row in stops:
        activity = f" · {row.get('activity', '')}" if str(row.get("activity", "")).strip() else ""
        lines.append(f"  {row.get('time', '')} {row.get('location', '')} ({row.get('x', '')}, {row.get('y', '')}) "
                     f"facing {row.get('facing', 'down')}{activity}")
    return lines


def _detail_event_assets(pack: EventAssetPack) -> list[str]:
    lines: list[str] = []
    entries: list[str] = []
    for c in pack.clips:
        ph = f" [placeholder: {c.placeholder_description}]" if c.placeholder else ""
        entries.append(f"  clip [id: {c.id}] {c.name} · actor: {c.target_actor} · {c.frame_ms}ms · {c.mode}{ph}")
    for o in pack.outfits:
        ph = f" [placeholder: {o.placeholder_description}]" if o.placeholder else ""
        entries.append(f"  outfit [id: {o.id}] {o.name} · actor: {o.actor_id} · suffix: {o.suffix}{ph}")
    for p in pack.props:
        ph = f" [placeholder: {p.placeholder_description}]" if p.placeholder else ""
        entries.append(f"  prop [id: {p.id}] {p.name} · slug: {p.slug} · {p.frame_width}x{p.frame_height} ({p.frame_count}f){ph}")
    for t in pack.temp_actors:
        ph = f" [placeholder: {t.placeholder_description}]" if t.placeholder else ""
        entries.append(f"  temp_actor [id: {t.id}] {t.name} (display: {t.display_name or t.name}) · {t.actor_subtype} · {t.frame_width}x{t.frame_height}{ph}")
    for m in pack.cutscene_maps:
        ph = f" [placeholder: {m.placeholder_description}]" if m.placeholder else ""
        env = "outdoors" if m.is_outdoors else "indoors"
        entries.append(f"  cutscene_map [id: {m.id}] {m.name} · slug: {m.slug} · {m.width}x{m.height} · {env}{ph}")
    if entries:
        lines.append(f"Event assets ({len(entries)}):")
        lines.extend(entries)
    return lines


def _trigger_detail_line(ev: StoryEvent) -> str:
    tr = ev.trigger
    bits = [f"time: {tr.time_start}-{tr.time_end}", f"relationship: {tr.relationship}"]
    if tr.min_hearts is not None:
        bits.append(f"min_hearts: {tr.min_hearts}")
    if tr.max_hearts is not None:
        bits.append(f"max_hearts: {tr.max_hearts}")
    if tr.min_friendship_points is not None:
        bits.append(f"min_pts: {tr.min_friendship_points}")
    if tr.seasons:
        bits.append("seasons: " + ",".join(tr.seasons))
    if tr.weathers and tr.weathers != ("any",):
        bits.append("weathers: " + ",".join(tr.weathers))
    if tr.weekdays:
        bits.append("weekdays: " + ",".join(tr.weekdays))
    if tr.min_house_upgrade:
        bits.append(f"house: {tr.min_house_upgrade}+")
    if tr.min_year is not None or tr.max_year is not None:
        bits.append(f"year: {tr.min_year or 1}-{tr.max_year or '+'}")
    if tr.min_money:
        bits.append(f"money: {tr.min_money}+")
    if tr.require_spouse_bed:
        bits.append("spouse_bed")
    if tr.require_npc_present:
        bits.append("require_npc_present")
    if tr.prerequisite_event_ids:
        bits.append("after: " + ",".join(tr.prerequisite_event_ids))
    if tr.excluded_event_ids:
        bits.append("not_after: " + ",".join(tr.excluded_event_ids))
    if tr.required_mail_ids:
        bits.append("mail: " + ",".join(tr.required_mail_ids))
    if tr.required_conversation_topics:
        bits.append("topics: " + ",".join(tr.required_conversation_topics))
    if tr.required_item_id:
        bits.append(f"item: {tr.required_item_id}")
    if tr.repeat != "once":
        bits.append(f"repeat: {tr.repeat}")
    return " · ".join(bits)


def _detail_events(document: dict, character: dict) -> list[str]:
    world = document.get("world") if isinstance(document.get("world"), dict) else None
    assets = _safe_event_assets(document)
    lines: list[str] = []
    asset_lines = _detail_event_assets(assets)
    if asset_lines:
        lines.extend(asset_lines)

    events = _rows(character.get("events"))
    lines.append(f"Heart events ({len(events)}):")
    if not events:
        lines.append("  (none)")
        return lines

    for raw_event in events:
        ev = _coerce_v2_event(raw_event, world=world, character=character)
        if ev is None:
            lines.append(f"  [id: {raw_event.get('id', '?')}] {raw_event.get('name', 'Untitled')} · (invalid event record)")
            continue
        readiness = validate_event(ev, assets, character=character, world=world)
        header = [
            f"id: {ev.id}",
            _hearts_label(ev.hearts, ev.category),
            ev.name or "Untitled",
            f"category: {ev.category}",
            f"status: {ev.status}",
            f"readiness: {readiness.level}",
            f"place: {ev.trigger_location}",
        ]
        if ev.game_event_slug:
            header.append(f"slug: {ev.game_event_slug}")
        lines.append("  " + " · ".join(header))
        lines.append("    trigger: " + _trigger_detail_line(ev))
        for field_name in ("premise", "conflict", "outcome", "description", "aftermath_notes"):
            val = getattr(ev.notes, field_name, "")
            if str(val).strip():
                lines.append(f"    {field_name}: {val}")
        if ev.end_behavior.kind != "standard" or ev.end_behavior.return_location:
            ret = f", return_location={ev.end_behavior.return_location}" if ev.end_behavior.return_location else ""
            lines.append(f"    end: {ev.end_behavior.kind}{ret}")
        af = ev.aftermath
        af_bits = []
        if af.friendship_deltas:
            af_bits.append("friendship: " + ", ".join(f"{f.actor} {f.amount:+d}" for f in af.friendship_deltas))
        if af.items:
            af_bits.append("items: " + ", ".join(f"{i.item_id}x{i.count}" for i in af.items))
        if af.mail_tomorrow:
            af_bits.append("mail_tomorrow: " + ",".join(af.mail_tomorrow))
        if af.mail_today:
            af_bits.append("mail_today: " + ",".join(af.mail_today))
        if af.flags_to_set:
            af_bits.append("flags: " + ",".join(af.flags_to_set))
        if af.conversation_topics:
            af_bits.append("topics: " + ",".join(t.topic_id for t in af.conversation_topics))
        if af.quests:
            af_bits.append("quests: " + ",".join(af.quests))
        if af_bits:
            lines.append("    aftermath: " + " · ".join(af_bits))

        for s_idx, cut in enumerate(ev.scenes):
            lines.extend(_scene_detail_lines(cut, f"Scene {s_idx}", indent="    "))

        if ev.branches:
            lines.append(f"    branches ({len(ev.branches)}):")
            for bid, branch in ev.branches.items():
                ending = "rejoins main scene" if branch.rejoin else f"ends ({branch.end_behavior.kind})"
                lines.append(f"      Branch [id: {bid}] · {branch.name} · {ending}")
                beat_pos = 0
                for seg in branch.segments:
                    if isinstance(seg, SceneCut):
                        lines.extend(_scene_detail_lines(seg, "Mid-branch Scene", indent="        "))
                    else:
                        lines.extend(_beat_detail_lines(seg, beat_pos, indent="        "))
                        beat_pos += 1

        if readiness.issues:
            lines.append(f"    diagnostics ({len(readiness.issues)}):")
            for issue in readiness.issues:
                fix_s = f" [fix: {issue.fix_action.label}]" if issue.fix_action else ""
                lines.append(f"      [{issue.level}] {issue.code} ({issue.field}): {issue.message}{fix_s}")
    return lines


def _detail_life(character: dict) -> list[str]:
    events = _rows(character.get("events"))
    life = normalize_life(character.get("life") if isinstance(character.get("life"), dict) else {})
    rules = [(kind, row) for kind in COLLECTIONS for row in _rows(life.get(kind))]
    lines = [f"Daily life ({_plural(len(rules), 'rule')}):"]
    if not rules:
        lines.append("  (none)")
        return lines
    for kind, row in rules:
        parts = []
        if kind == "spouse_dialogue":
            parts.append(MOMENTS.get(row.get("moment"), "Morning at home").lower())
        parts.extend(part for part in condition_captions(row.get("conditions"), events)
                     if not (kind == "spouse_dialogue" and part == "married"))
        status = "in mod" if row.get("enabled") else "draft"
        cond_text = ", ".join(parts) or "always"
        if kind == "routines":
            stops = _rows(row.get("stops"))
            lines.append(f"  routine · {row.get('name') or 'Untitled'} · {status} · {cond_text} ({_plural(len(stops), 'stop')}):")
            for stop in stops:
                activity = f" · {stop.get('activity', '')}" if str(stop.get("activity", "")).strip() else ""
                lines.append(f"    {stop.get('time', '')} {stop.get('location', '')} ({stop.get('x', '')}, {stop.get('y', '')}){activity}")
        else:
            lines.append(f"  {RULE_CAPTIONS[kind]} · {row.get('name') or 'Untitled'} · {status} · {cond_text}: {row.get('text', '')}")
    return lines


def _detail_movies(character: dict) -> list[str]:
    movies = parse_movie_tastes(character.get("movies"))
    if movies.is_empty:
        return ["Movies & concessions: (none)"]
    lines = ["Movies & concessions:"]
    if movies.invite_dialogue.strip():
        lines.append(f"  Invite: {movies.invite_dialogue}")
    if movies.spouse_invite_dialogue.strip():
        lines.append(f"  Spouse invite: {movies.spouse_invite_dialogue}")
    if movies.reject_movie_dialogue.strip():
        lines.append(f"  Reject movie: {movies.reject_movie_dialogue}")
    c = movies.concessions
    if not c.is_empty:
        lines.append(
            f"  Concessions: loved={', '.join(c.loved) or 'none'} · "
            f"liked={', '.join(c.liked) or 'none'} · disliked={', '.join(c.disliked) or 'none'}"
        )
    lines.append(f"  Reactions ({len(movies.reactions)}):")
    for r in movies.reactions:
        wl = f" [with {', '.join(r.whitelist)}]" if r.whitelist else ""
        lines.append(f"    [{r.tag}] {r.response}{wl}")
        if r.before_movie and r.before_movie.text:
            lines.append(f"      before: {r.before_movie.text}")
        if r.during_movie:
            d_bits = []
            if r.during_movie.text:
                d_bits.append(r.during_movie.text)
            if r.during_movie.script:
                d_bits.append(f"script={r.during_movie.script}")
            if r.during_movie.response_point:
                d_bits.append(f"cue={r.during_movie.response_point}")
            if d_bits:
                lines.append("      during: " + " · ".join(d_bits))
        if r.after_movie and r.after_movie.text:
            lines.append(f"      after: {r.after_movie.text}")
    return lines


def _detail_social(character: dict) -> list[str]:
    links = parse_social_circle(character.get("relationships"))
    if not links:
        return ["Social circle (FriendsAndFamily): (none)"]
    lines = [f"Social circle ({_plural(len(links), 'link')}):"]
    for lk in links:
        nid = resolve_social_npc_id(lk) or lk.name
        rel_txt = f"my {lk.game_relation}" if lk.game_relation else "plain friend"
        exp_txt = "exported" if lk.export_to_game else "notes only"
        note = f" — {lk.description}" if lk.description.strip() else ""
        lines.append(f"  {nid} · {lk.relation} ({rel_txt}) · {exp_txt}{note}")
    return lines


def _detail_festivals(character: dict) -> list[str]:
    if not is_v2_routine(character.get("routine")):
        return ["Festivals & special days: (none configured; routine is still v1)"]
    rpack = parse_routine(character.get("routine"))
    attending = [(fid, fe) for fid, fe in rpack.festivals.items() if fe.attends]
    lines = [f"Festivals & special days ({len(attending)}/8 active festivals attended):"]
    for fid, fe in attending:
        fdef = ACTIVE_FESTIVAL_BY_ID.get(fid)
        fname = f"{fdef.name} ({fid})" if fdef else fid
        lines.append(f"  {fname}{' [Y2 override]' if fe.year2_override else ''}:")
        year_plans = (("Y1", fe.year1), ("Y2", fe.year2)) if fe.year2_override else (("Y1", fe.year1),)
        for y_label, plan in year_plans:
            if plan.setup is not None:
                lines.append(f"    {y_label} Set-Up: ({plan.setup.x}, {plan.setup.y}) facing {plan.setup.facing} ({len(plan.setup.staging)} staging)")
            if plan.main_event is not None:
                lines.append(f"    {y_label} MainEvent: ({plan.main_event.x}, {plan.main_event.y}) facing {plan.main_event.facing}")
            if plan.dialogue:
                lines.append(f"    {y_label} dialogue: {plan.dialogue}")
            if plan.spouse_dialogue:
                lines.append(f"    {y_label} spouse: {plan.spouse_dialogue}")
            if plan.roommate_dialogue:
                lines.append(f"    {y_label} roommate: {plan.roommate_dialogue}")
            for ek, ev in sorted(plan.extra_dialogue.items()):
                lines.append(f"    {y_label} {ek}: {ev}")
    sd = rpack.special_days
    lines.append(
        f"  Settings: FlowerDanceCanDance={sd.flower_dance_can_dance if sd.flower_dance_can_dance is not None else 'auto'} · "
        f"WinterStarParticipant={sd.winter_star_participant} · CanVisitIsland={sd.can_visit_island}"
    )
    if sd.winter_star_gifts:
        lines.append("  Winter Star gifts: " + ", ".join(sd.winter_star_gifts))
    for lbl, val in (
        ("FlowerDance_Accept", sd.flower_dance_accept),
        ("FlowerDance_Accept_Spouse", sd.flower_dance_accept_spouse),
        ("FlowerDance_Decline", sd.flower_dance_decline),
        ("WinterStar_GiveGift_Before", sd.winter_star_give_before),
        ("WinterStar_GiveGift_After", sd.winter_star_give_after),
        ("WinterStar_ReceiveGift", sd.winter_star_receive_gift),
        ("GreenRain", sd.green_rain_dialogue_y1),
        ("GreenRain_2", sd.green_rain_dialogue_y2),
        ("GreenRainFinished", sd.green_rain_finished_dialogue),
        ("Patio", sd.patio_dialogue),
    ):
        if val:
            lines.append(f"  {lbl}: {val}")
    for k, v in sorted(sd.resort_dialogues.items()):
        lines.append(f"  {k}: {v}")
    for k, v in sorted(sd.passive_festival_dialogues.items()):
        lines.append(f"  {k}: {v}")
    return lines


def _detail_mail(character: dict) -> list[str]:
    letters = parse_mail_letters(character.get("mail"))
    if not letters:
        return ["Mailbox letters: (none)"]
    lines = [f"Mailbox letters ({len(letters)}):"]
    for lt in letters:
        att = lt.attachment
        att_s = att.kind
        if att.kind == "item":
            att_s = f"item:{att.item_id}x{att.count}"
        elif att.kind in ("cooking_recipe", "crafting_recipe"):
            att_s = f"{att.kind}:{att.recipe_name}"
        elif att.kind == "money":
            att_s = f"money:{att.money}" + (f"-{att.money_max}" if att.money_max > att.money else "")
        elif att.kind == "quest":
            att_s = f"quest:{att.quest_id}{' (immediate)' if att.immediate_quest else ''}"
        elif att.kind == "conversation_topic":
            att_s = f"topic:{att.topic_id} ({att.topic_days}d)"
        tr = lt.trigger
        tr_s = tr.kind
        if tr.kind == "hearts":
            tr_s = f"{tr.hearts}+ hearts"
        elif tr.kind == "event":
            tr_s = f"after event {tr.event_id}"
        elif tr.kind == "season_day":
            tr_s = f"{tr.season} {tr.day} (Y{tr.min_year}+)"
        delivery = "same-day" if tr.send_same_day else "next-morning"
        lines.append(
            f"  [{lt.slug}] {lt.title or '(untitled)'} · {'enabled' if lt.enabled else 'disabled'} · "
            f"bg={lt.background} · color={lt.text_color} · att={att_s} · trigger={tr_s} ({delivery})"
        )
        lines.append(f"    body: {lt.body}")
    return lines


def _detail_quests(character: dict) -> list[str]:
    quests = parse_story_quests(character.get("quests"))
    if not quests:
        return ["Story quests: (none)"]
    lines = [f"Story quests ({len(quests)}):"]
    for q in quests:
        lines.append(
            f"  [{q.slug}] {q.title or '(untitled)'} · {q.quest_type} · {'enabled' if q.enabled else 'disabled'} · "
            f"start={q.start_mode} · reward={q.money_reward}g"
        )
        lines.append(f"    objective: {q.objective}")
        if q.description:
            lines.append(f"    description: {q.description}")
        if q.target_item_id:
            lines.append(f"    target: npc={q.target_npc} · item={q.target_item_id} x{q.count}")
        elif q.target_location:
            lines.append(f"    target: location={q.target_location}")
        elif q.target_monster:
            lines.append(f"    target: monster={q.target_monster} x{q.count}")
        elif q.target_building:
            lines.append(f"    target: building={q.target_building}")
        if q.reaction_text:
            lines.append(f"    reaction: {q.reaction_text}")
    return lines


def _detail_custom_items(character: dict) -> list[str]:
    items = parse_custom_items(character.get("custom_items"))
    recipes = parse_custom_recipes(character.get("custom_recipes"))
    if not items and not recipes:
        return ["Signature items & recipes: (none)"]
    lines = [f"Signature items ({len(items)}):"]
    items_by_id = {it.id: it for it in items}
    items_by_slug = {it.slug: it for it in items}
    for it in items:
        art = f"placeholder ({it.placeholder_description or 'needs 16x16 PNG'})" if it.placeholder else "ready 16x16"
        taste = f" · gift={it.gift_taste}" if it.gift_taste else ""
        buff_s = ""
        if it.buffs:
            attrs = ", ".join(f"{k}:{v:g}" for b in it.buffs for k, v in b.attributes)
            if attrs:
                buff_s = f" · buffs=[{attrs}]"
        lines.append(
            f"  [{it.slug}] {it.display_name} (id: {it.id}) · {it.item_type} cat={it.category} · "
            f"{it.price}g · edibility={it.edibility} · {art}{taste}{buff_s}"
        )
        if it.description:
            lines.append(f"    desc: {it.description}")
    if recipes:
        lines.append(f"Custom recipes ({len(recipes)}):")
        for r in recipes:
            it = items_by_id.get(r.item_id) or items_by_slug.get(r.item_id)
            rkey = recipe_key_for(r, it)
            ings = ", ".join(f"{iid}x{qty}" for iid, qty in r.ingredients)
            lines.append(
                f"  [{r.recipe_kind}] {rkey} -> {it.slug if it else r.item_id} x{r.yield_count} · "
                f"unlock={r.unlock_mode} · ingredients: {ings}"
            )
    return lines


def summarize_detail(document: dict, *, section: str = "full", limit: int = 40000) -> str:
    """Full, un-truncated character details for one section or the whole character."""
    document = document if isinstance(document, dict) else {}
    character = document.get("character") if isinstance(document.get("character"), dict) else {}
    builders = {
        "identity": lambda: _detail_identity(document, character),
        "dialogue": lambda: _detail_dialogue(character),
        "gifts": lambda: _detail_gifts(document, character),
        "routine": lambda: _detail_routine(character),
        "events": lambda: _detail_events(document, character),
        "life": lambda: _detail_life(character),
        "movies": lambda: _detail_movies(character),
        "social": lambda: _detail_social(character),
        "festivals": lambda: _detail_festivals(character),
        "mail": lambda: _detail_mail(character),
        "quests": lambda: _detail_quests(character),
        "custom_items": lambda: _detail_custom_items(character),
    }
    if section == "full":
        full_order = (
            "identity", "dialogue", "gifts", "routine", "events", "life",
            "movies", "social", "festivals", "mail", "quests", "custom_items",
        )
        blocks = ["\n".join(builders[key]()) for key in full_order]
        text = "\n\n".join(blocks)
    elif section in builders:
        text = "\n".join(builders[section]())
    else:
        raise ValueError(f"Unknown section: {section!r}")
    if len(text) > limit:
        text = text[:max(0, limit - 7)] + "…(more)"
    return text
